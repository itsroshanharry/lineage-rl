"""Assemble one task: plant a fault (or a real data shift), derive the answer key, write the symptom.

generate_task(task_seed, settings) is a pure function of its arguments. The returned dict is
JSON-serialisable:
- spec: what is needed to regenerate the files (template, seeds, settings, attempt);
- files: the agent-visible project (faulty SQL, visible-seed CSVs, tests, configs, git_log.txt);
- symptom: the only description of the problem the agent gets;
- answer: the hidden answer key (root cause, derived faulty columns, minimal patch, depth,
  reference hashes on the visible and held-out data seeds, original file digest, lineage).
"""
from __future__ import annotations

import difflib
import random
from collections import deque
from dataclasses import asdict, dataclass

from lineagerl.generator import executor as ex
from lineagerl.generator.distractors import add_code_distractors, git_log
from lineagerl.generator.domains import TEMPLATES
from lineagerl.generator.filler import grow, prune
from lineagerl.generator.ir import refs_in
from lineagerl.generator.project import files_digest, render_files

GENERATOR_VERSION = "g3.0"
FAULT_TYPES = [
    "wrong_join_key", "off_by_one_filter", "dropped_coalesce", "truncating_cast", "wrong_fallback_after_rename",
    "fanout_double_count", "timezone_date_boundary", "dedup_wrong_key", "unit_currency_mixup",
    "schema_change_mishandled", "wrong_aggregation_grain", "reversed_case_branch",
]
SYMPTOM_STYLES = ["test_fail", "wrong_value", "vague_report"]
MAX_ATTEMPTS = 6
MAX_SITE_TRIES = 40
DEPTH_SLACK = 2  # depth error accepted in exchange for placing the fault in the drawn region (core or filler)


@dataclass
class Settings:
    template: str = "ecommerce"
    n_models: int | None = None        # None = the template's core size
    fault_type: str | None = None      # None = any (seeded choice)
    fault_depth: int | None = None     # target edges from root cause to the symptom's model
    fanout: int = 1                    # 0-3
    n_distractors: int = 0             # 0-10, code edits + git-log entries
    n_suspects: int = 0                # harmless touches of money columns in branches
    symptom_style: str = "wrong_value"
    false_alarm: bool = False
    # v2 options (NOTES.md, 2026-12-13). The defaults leave every v1 task byte-identical.
    n_faults: int = 1                  # 2 = compound: two faults in the root-cause model, both needed
    misleading: bool = False           # git log blames an innocent model on the path; culprit omitted
    false_alarm_style: str = "vague_report"  # or "wrong_value": a precise report of a real data change


class NoValidFault(Exception):
    pass


# ---------------------------------------------------------------------- helpers
def _csvs(tpl, data) -> dict[str, str]:
    return {s.name: ex.rows_to_csv([c for c, _ in s.cols], data[s.name]) for s in tpl.SEEDS}


def seed_files(template: str, data_seed: int) -> dict[str, str]:
    """The seed CSVs of `template` for one data seed, keyed by project path (used by the grader for
    the held-out seed; the data never depends on the project structure)."""
    tpl = TEMPLATES[template]
    return {s.path: csv for s, csv in zip(tpl.SEEDS, _csvs(tpl, tpl.make_data(random.Random(data_seed))).values())}


def patch_context(clean: str, old: str, new: str) -> tuple[str, str]:
    """Whole lines around the planted swap, widened until they occur exactly once in the faulty SQL.
    Replacing the first with the second in the faulty file restores the clean file exactly."""
    i = clean.index(old)
    bad = clean[:i] + new + clean[i + len(old):]
    lo, hi = bad.rfind("\n", 0, i) + 1, bad.find("\n", i + len(new))
    hi = len(bad) if hi < 0 else hi
    while bad.count(bad[lo:hi]) > 1:
        lo = bad.rfind("\n", 0, max(0, lo - 1)) + 1 if lo > 0 else 0
        nxt = bad.find("\n", hi + 1)
        hi = len(bad) if nxt < 0 else nxt
    faulty_ctx = bad[lo:hi]
    fixed_ctx = clean[lo:hi + len(old) - len(new)]
    assert bad.replace(faulty_ctx, fixed_ctx, 1) == clean
    return faulty_ctx, fixed_ctx


def _dist_from(spec, start: str) -> dict[str, int]:
    ch, dist, q = spec.children(), {start: 0}, deque([start])
    while q:
        n = q.popleft()
        for c in ch[n]:
            if c not in dist:
                dist[c] = dist[n] + 1
                q.append(c)
    return dist


def _diff_size(old_sql: str, new_sql: str) -> int:
    return sum(1 for line in difflib.unified_diff(old_sql.splitlines(), new_sql.splitlines(), lineterm="", n=0)
               if line[:1] in "+-" and not line.startswith(("+++", "---")))


def _fmt(v) -> str:
    return ex.canon(v).removeprefix("s:")


def _test_models(spec) -> dict[str, list[str]]:
    out = {ex.test_id(t): [t.model] for t in spec.schema_tests}
    out.update({t.name: refs_in(t.sql) for t in spec.singular_tests})
    return out


def _numeric(t) -> bool:
    return any(x in str(t).upper() for x in ("DECIMAL", "DOUBLE", "INTEGER", "BIGINT", "HUGEINT"))


def _wrong_value(ca, ra, cb, rb, model, rng) -> str | None:
    desc = ca.execute(f"select * from {ex.q(ra)} limit 0").description
    cols = [d[0] for d in desc]
    keys = [k for k in model.grain if k in cols] or [c for c, d in zip(cols, desc) if not _numeric(d[1])][:2] or cols[:1]
    vals = [c for c in cols if c not in keys]
    sel = ", ".join(keys + vals)
    A = {tuple(r[:len(keys)]): r[len(keys):] for r in ca.execute(f"select {sel} from {ex.q(ra)}").fetchall()}
    B = {tuple(r[:len(keys)]): r[len(keys):] for r in cb.execute(f"select {sel} from {ex.q(rb)}").fetchall()}
    where = lambda k: " and ".join(f"{kc} = {_fmt(kv)}" for kc, kv in zip(keys, k))  # noqa: E731
    order = lambda t: tuple(_fmt(x) for x in t)  # noqa: E731
    diffs = [(k, c, a, b) for k in sorted(set(A) & set(B), key=order)
             for c, a, b in zip(vals, A[k], B[k]) if ex.canon(a) != ex.canon(b)]
    if diffs:
        k, c, a, b = rng.choice(diffs)
        return (f"In mart `{model.name}`, the row where {where(k)} shows {c} = {_fmt(b)}. The finance team is "
                f"confident the correct value is {_fmt(a)}.")
    missing, extra = sorted(set(A) - set(B), key=order), sorted(set(B) - set(A), key=order)
    if missing:
        return f"In mart `{model.name}`, the row where {where(missing[0])} is missing, but it should be there."
    if extra:
        return f"In mart `{model.name}`, there is an unexpected row where {where(extra[0])}."
    return None


def _vague(ca, ra, cb, rb, model, rng) -> str | None:
    desc = ca.execute(f"select * from {ex.q(ra)} limit 0").description
    nums = [d[0] for d in desc if _numeric(d[1]) and not d[0].endswith("_id") and not d[0].startswith("avg_")
            and d[0] not in model.grain]
    rng.shuffle(nums)
    for c in nums:
        a = ca.execute(f'select sum("{c}") from {ex.q(ra)}').fetchone()[0]
        b = cb.execute(f'select sum("{c}") from {ex.q(rb)}').fetchone()[0]
        if a in (None, 0) or b is None or a == b:
            continue
        pct = float(b - a) / float(abs(a)) * 100
        if abs(pct) < 0.5:
            continue
        approx = round(abs(pct)) if abs(pct) < 10 else 5 * round(abs(pct) / 5)
        label = (f"number of {c[2:]}" if c.startswith("n_") else c.replace("_", " ") if c.startswith("total_")
                 else f"total {c}").replace("_", " ")
        return (f"A stakeholder reports: \"the {label} in `{model.name}` looks about "
                f"{max(approx, 1)}% too {'low' if pct < 0 else 'high'} compared with what we expected.\" "
                f"Nobody has said which part of the pipeline is responsible.")
    return None


def _make_spec(tpl, s: Settings, rng: random.Random):
    spec = tpl.build_core(rng)
    spec.core = set(spec.models)
    target = s.n_models or len(spec.models)
    info = {"core_models": len(spec.models)}
    if target < len(spec.models):
        prune(spec, target, rng)
    elif target > len(spec.models):
        info.update(grow(spec, tpl.filler_config(spec), target, rng, fanout=s.fanout, n_suspects=s.n_suspects))
    return spec, info


# ---------------------------------------------------------------------- main
def generate_task(task_seed: int, settings: Settings) -> dict:
    last = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            return _generate(task_seed, settings, attempt)
        except NoValidFault as e:
            last = e
    raise NoValidFault(f"{settings.template}-{task_seed}: no valid task in {MAX_ATTEMPTS} attempts ({last})")


def _generate(task_seed: int, s: Settings, attempt: int) -> dict:
    rng = random.Random(f"{GENERATOR_VERSION}:{task_seed}:{attempt}")
    tpl = TEMPLATES[s.template]
    structure_seed, visible_seed, heldout_seed = rng.randrange(2**31), rng.randrange(2**31), rng.randrange(2**31)
    spec, build_info = _make_spec(tpl, s, random.Random(structure_seed))
    marts = spec.marts()
    shift = tpl.make_shift(random.Random(visible_seed)) if s.false_alarm else None
    vis_csv = _csvs(tpl, tpl.make_data(random.Random(visible_seed), shift))
    held_csv = _csvs(tpl, tpl.make_data(random.Random(heldout_seed)))
    con_vis, con_held = ex.build(spec, vis_csv), ex.build(spec, held_csv)
    if ex.run_tests(spec, con_vis) or ex.run_tests(spec, con_held):
        raise NoValidFault("clean project fails its tests")

    # ---- code distractors: kept only if the edited model's table is unchanged on both seeds
    edits: list[dict] = []
    if s.n_distractors:
        accepted = {n: m.sql for n, m in spec.models.items()}

        def is_harmless(sp) -> bool:
            changed = [n for n, m in sp.models.items() if accepted.get(n) != m.sql]
            ok = True
            for con in (con_vis, con_held):
                rel = ex.build_variant(con, sp, {n: sp.models[n].sql for n in changed}, "d")
                ok = ok and all(ex.table_hash(con, rel[n]) == ex.table_hash(con, n) for n in changed)
                ok = ok and not ex.run_tests(sp, con, rel)
            if ok:
                accepted.update({n: sp.models[n].sql for n in changed})
            return ok

        edits = add_code_distractors(spec, (s.n_distractors + 1) // 2, rng, is_harmless)

    test_models = _test_models(spec)
    if s.false_alarm:
        con_base = ex.build(spec, _csvs(tpl, tpl.make_data(random.Random(visible_seed))))
        changed = [m for m in marts if ex.table_hash(con_base, m) != ex.table_hash(con_vis, m)]
        symptom, sym_model = None, None
        fa_fn = _wrong_value if s.false_alarm_style == "wrong_value" else _vague
        for m in rng.sample(changed, len(changed)):
            symptom = fa_fn(con_base, m, con_vis, m, spec.models[m], rng)
            if symptom:
                sym_model = m
                break
        if not symptom:
            raise NoValidFault("data shift not visible in any mart")
        files = render_files(spec, vis_csv)
        answer = dict(verdict="no_fault", root_cause_model=None, faulty_columns=[], fault_type=None, patch=None,
                      minimal_patch_lines=0, changed_marts=changed, failing_tests=[], depth=None, shift=shift,
                      symptom_model=sym_model, symptom_style_used=s.false_alarm_style, suspects=[])
        culprit = None
    else:
        answer, symptom, bad_sql = _plant(spec, s, rng, con_vis, con_held, marts, test_models)
        culprit = dict(model=answer["root_cause_model"], col=(answer["faulty_columns"] or ["x"])[0])
        if s.misleading:
            answer["red_herring"] = _red_herring(spec, answer, test_models, rng)
        files = render_files(spec, vis_csv, {answer["root_cause_model"]: bad_sql})

    # Phase 1 exit criterion: the final clean project also builds and passes its tests on a third seed.
    third_seed = rng.randrange(2**31)
    if ex.run_tests(spec, ex.build(spec, _csvs(tpl, tpl.make_data(random.Random(third_seed))))):
        raise NoValidFault("clean project fails its tests on the third data seed")
    if s.misleading and not s.false_alarm:
        # the culprit commit is left out; the newest entry blames the red herring
        log, included = git_log(spec, rng, max(1, s.n_distractors - len(edits)), None, herring=answer["red_herring"])
        files["git_log.txt"] = log
        answer["git_log_has_culprit"] = included
    elif s.n_distractors:
        log, included = git_log(spec, rng, max(1, s.n_distractors - len(edits)), culprit)
        files["git_log.txt"] = log
        answer["git_log_has_culprit"] = included
    answer["distractors"] = edits
    graded = marts + ([answer["root_cause_model"]] if answer["root_cause_model"] else [])
    answer["reference_hashes"] = {"visible": ex.hashes(con_vis, graded), "heldout": ex.hashes(con_held, graded)}
    answer["hash_version"] = ex.HASH_VERSION
    answer["original_digest"] = files_digest(files)
    answer["lineage"] = {n: {c.name: [f"{p}.{pc}" for p, pc in c.lineage] for c in m.cols} for n, m in spec.models.items()}
    return dict(
        id=f"{s.template}-{task_seed}",
        generator_version=GENERATOR_VERSION,
        spec=dict(task_seed=task_seed, attempt=attempt, settings=asdict(s), structure_seed=structure_seed,
                  visible_seed=visible_seed, heldout_seed=heldout_seed, third_seed=third_seed, n_models=len(spec.models), marts=marts,
                  build=build_info),
        files=files,
        symptom=symptom,
        answer=answer,
    )


def _plant(spec, s: Settings, rng, con_vis, con_held, marts, test_models):
    """Choose a fault site (honouring fault_type and fault_depth), verify it, write the symptom."""
    sites = [(n, st) for n, m in spec.models.items() for st in m.sites if s.fault_type in (None, st.fault_type)]
    if s.n_faults == 2:  # compound: the root-cause model needs a second, separate site
        sites = [(n, st) for n, st in sites if _partners(spec.models[n], st)]
    if not sites:
        raise NoValidFault(f"no site for {s.fault_type}")
    dists = {n: _dist_from(spec, n) for n in {n for n, _ in sites}}
    rng.shuffle(sites)
    # Where the fault lives: the padded part of a project with probability equal to its share of the
    # models, so "the bug is in the hand-written core" is not a shortcut in large projects.
    filler = {n for n in spec.models if n not in spec.core}
    prefer_filler = rng.random() < len(filler) / len(spec.models)
    region_miss = {n: int((n in filler) != prefer_filler) for n, _ in sites}

    def depth_miss(x):
        return min((abs(d - s.fault_depth) for t, d in dists[x[0]].items() if t in marts), default=99) \
            if s.fault_depth else 0

    # region first among sites within one layer of the target depth, then depth
    sites.sort(key=lambda x: (0 if depth_miss(x) <= DEPTH_SLACK else depth_miss(x), region_miss[x[0]], depth_miss(x)))
    best = None
    for name, st in sites[:MAX_SITE_TRIES]:
        m = spec.models[name]
        if ex.table_hash(con_vis, name) == ex.table_hash(con_held, name):
            continue  # same clean table on both seeds: the held-out check could not catch a hard-coded table
        bad_sql = m.sql.replace(st.old, st.new)
        second = None
        if s.n_faults == 2:
            found = _second_fault(spec, m, st, bad_sql, con_vis, con_held, rng)
            if found is None:
                continue
            second, bad_sql = found
        try:
            rel_v = ex.build_variant(con_vis, spec, {name: bad_sql}, "f")
            rel_h = ex.build_variant(con_held, spec, {name: bad_sql}, "f")
        except ex.BuildError:
            continue  # a fault must never be a compile error
        rc_vis = ex.table_hash(con_vis, rel_v[name]) != ex.table_hash(con_vis, name)
        rc_held = ex.table_hash(con_held, rel_h[name]) != ex.table_hash(con_held, name)
        changed = [x for x in marts if ex.table_hash(con_vis, rel_v[x]) != ex.table_hash(con_vis, x)]
        failing = ex.run_tests(spec, con_vis, rel_v)
        if not (rc_vis and rc_held and (changed or failing)):
            continue
        dist = dists[name]
        # where the symptom can be shown, and at what depth
        options = [("mart", x, dist[x]) for x in changed] + \
                  [("test", t, min(dist.get(mm, 99) for mm in test_models[t])) for t in failing]
        if s.symptom_style == "test_fail" and failing:
            pool = [o for o in options if o[0] == "test"]
        else:
            pool = [o for o in options if o[0] == "mart"] or options
        if s.fault_depth:
            pool.sort(key=lambda o: (abs(o[2] - s.fault_depth), rng.random()))
        else:
            rng.shuffle(pool)
        symptom = None
        styles = [s.symptom_style] + [x for x in ("wrong_value", "test_fail", "vague_report") if x != s.symptom_style]
        for want in styles:  # requested style first; others only as a lower-scored fallback
            for kind, where, depth in ([o for o in pool if o[0] == "test"] if want == "test_fail"
                                       else [o for o in options if o[0] == "mart"] if want != s.symptom_style
                                       else pool)[:4]:
                if want == "test_fail" or kind == "test":
                    if not failing:
                        break
                    symptom = (f"After the latest change, `dbt test` reports failing data test(s): "
                               f"{', '.join(f'`{t}`' for t in failing)}. Nothing errors at compile time.")
                    style = "test_fail"
                    where, depth = min(((t, min(dist.get(mm, 99) for mm in test_models[t])) for t in failing),
                                       key=lambda x: x[1])
                else:
                    fn = _vague if want == "vague_report" else _wrong_value
                    symptom = fn(con_vis, where, con_vis, rel_v[where], spec.models[where], rng)
                    style = want
                if symptom:
                    break
            if symptom:
                break
        if symptom is None:
            continue
        cc = ex.column_value_hashes(con_vis, name)
        fc = ex.column_value_hashes(con_vis, rel_v[name])
        cand = dict(verdict="fault", root_cause_model=name, root_cause_region="filler" if name in filler else "core",
                    faulty_columns=sorted(c for c in cc if cc[c] != fc.get(c)),
                    fault_type=st.fault_type, fault_note=st.note,
                    patch=dict(path=m.path, faulty=st.new, fixed=st.old,
                               **dict(zip(("faulty_context", "fixed_context"), patch_context(m.sql, st.old, st.new)))),
                    minimal_patch_lines=_diff_size(bad_sql, m.sql), changed_marts=changed, failing_tests=failing,
                    depth=depth, symptom_model=where, symptom_style_used=style,
                    suspects=_suspects(spec, name, where))
        if second is not None:
            # Applied in order, these restore the clean SQL: the second fault first, then the first.
            one = m.sql.replace(st.old, st.new)
            outer = dict(path=m.path, faulty=second.new, fixed=second.old,
                         **dict(zip(("faulty_context", "fixed_context"), patch_context(one, second.old, second.new))))
            cand["patches"] = [outer, cand["patch"]]
            cand["second_fault_type"], cand["second_fault_note"] = second.fault_type, second.note
        # score: requested style honoured, depth within one layer, the drawn region, then exact depth
        dd = abs(depth - s.fault_depth) if s.fault_depth else 0
        score = (style != s.symptom_style, 0 if dd <= DEPTH_SLACK else dd, region_miss[name], dd)
        if score == (False, 0, 0, 0):
            return cand, symptom, bad_sql
        if best is None or score < best[0]:
            best = (score, (cand, symptom, bad_sql))
    if best:
        return best[1]
    raise NoValidFault(f"no detectable site for {s.fault_type}")


def _partners(m, st) -> list:
    """Other sites of the same model whose text is separate from `st`'s, so both can be planted."""
    return [p for p in m.sites if p is not st and p.old != st.old and p.old not in st.old and st.old not in p.old
            and m.sql.count(p.old) == 1 and m.sql.replace(st.old, st.new).count(p.old) == 1
            and p.new not in st.old and st.new not in p.old]


def _second_fault(spec, m, st, bad_sql, con_vis, con_held, rng):
    """A second site in the root-cause model such that EACH fault alone changes the model's table on both
    data seeds (so fixing one of them is never enough). Returns (site, sql with both faults) or None."""
    alone1 = _changes_table(spec, m.name, bad_sql, con_vis, con_held)
    if not alone1:
        return None
    partners = _partners(m, st)
    rng.shuffle(partners)
    for p in partners[:6]:
        if not _changes_table(spec, m.name, m.sql.replace(p.old, p.new), con_vis, con_held):
            continue
        both = bad_sql.replace(p.old, p.new)
        if both.replace(p.new, p.old, 1) != bad_sql:
            continue
        return p, both
    return None


def _changes_table(spec, name: str, sql: str, con_vis, con_held) -> bool:
    try:
        rv = ex.build_variant(con_vis, spec, {name: sql}, "g")
        rh = ex.build_variant(con_held, spec, {name: sql}, "g")
    except ex.BuildError:
        return False
    return (ex.table_hash(con_vis, rv[name]) != ex.table_hash(con_vis, name)
            and ex.table_hash(con_held, rh[name]) != ex.table_hash(con_held, name))


HERRING_TODO = "-- TODO(data-eng): {col} numbers looked wrong after last week's change here; needs a second look"


def _red_herring(spec, answer: dict, test_models: dict, rng) -> dict:
    """An innocent model that feeds the symptom, to be blamed by the git log and a TODO comment (a comment
    changes no table). First choice: a suspect on the path from the root cause to the symptom; then any
    model on that path; then any other upstream model of the symptom."""
    rc, sym = answer["root_cause_model"], answer["symptom_model"]
    targets = [sym] if sym in spec.models else list(test_models.get(sym, []))
    feeds = [n for n in spec.models if n != rc and spec.models[n].layer != "marts"
             and any(t in _dist_from(spec, n) for t in targets)]
    down = _dist_from(spec, rc)
    path = [n for n in feeds if n in down]
    pool = [n for n in answer["suspects"] if n in path] or path or feeds
    if not pool:
        raise NoValidFault("no innocent model between the root cause and the symptom for a red herring")
    name = rng.choice(sorted(pool))
    m = spec.models[name]
    names = m.colnames
    col = next((c for c in answer["faulty_columns"] if c in names), None) or \
        next((c.name for c in m.cols if c.role == "money"), None) or rng.choice(names)
    m.sql = HERRING_TODO.format(col=col) + "\n" + m.sql
    return dict(model=name, col=col)


def _suspects(spec, rc: str, symptom_model: str) -> list[str]:
    """Models strictly between the root cause and the symptom's model that transform (not just
    pass through) a column: plausible places to look that are innocent."""
    down = _dist_from(spec, rc)
    targets = [symptom_model] if symptom_model in spec.models else []
    out = []
    for n, m in spec.models.items():
        if n in (rc, symptom_model) or n not in down:
            continue
        if not any(t in _dist_from(spec, n) for t in targets):
            continue
        if m.sites:  # it has patterns where a bug could live
            out.append(n)
    return sorted(out)
