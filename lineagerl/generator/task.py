"""Assemble one task: plant a fault (or a real data shift), derive the answer key, write the symptom.

generate_task(task_seed, settings) is a pure function of its arguments. The returned dict is
JSON-serialisable and holds:
- spec: everything needed to regenerate the agent-visible files (template, seeds, settings);
- files: the agent-visible project (faulty SQL, visible-seed CSVs, tests, configs);
- symptom: the only description of the problem the agent gets;
- answer: the hidden answer key (root cause, derived faulty columns, minimal patch, reference
  hashes on the visible and held-out data seeds, original file digest). Never shown to the agent.
"""
from __future__ import annotations

import difflib
import random
from collections import deque
from dataclasses import asdict, dataclass

from lineagerl.generator import executor as ex
from lineagerl.generator.domains import TEMPLATES
from lineagerl.generator.project import files_digest, render_files

GENERATOR_VERSION = "g2.0"
FAULT_TYPES = [
    "wrong_join_key", "off_by_one_filter", "dropped_coalesce", "truncating_cast", "wrong_fallback_after_rename",
    "fanout_double_count", "timezone_date_boundary", "dedup_wrong_key", "unit_currency_mixup",
    "schema_change_mishandled", "wrong_aggregation_grain", "reversed_case_branch",
]
SYMPTOM_STYLES = ["test_fail", "wrong_value", "vague_report"]


@dataclass
class Settings:
    template: str = "ecommerce"
    fault_type: str | None = None  # None = any (seeded choice)
    symptom_style: str = "wrong_value"
    false_alarm: bool = False
    # Filled in by later steps of Phase 1 (filler and distractors); recorded so tasks are self-describing.
    n_models: int | None = None
    fault_depth: int | None = None
    fanout: int = 0
    n_distractors: int = 0
    n_suspects: int = 0


class NoValidFault(Exception):
    pass


def _csvs(tpl, data) -> dict[str, str]:
    return {s.name: ex.rows_to_csv([c for c, _ in s.cols], data[s.name]) for s in tpl.SEEDS}


def _depths(spec, start: str) -> dict[str, int]:
    """Shortest downstream distance (edges) from `start` to every model."""
    ch, dist, q = spec.children(), {start: 0}, deque([start])
    while q:
        n = q.popleft()
        for c in ch[n]:
            if c not in dist:
                dist[c] = dist[n] + 1
                q.append(c)
    return dist


def _diff_size(old_sql: str, new_sql: str) -> int:
    """Changed lines (added + removed) between two versions of a file."""
    return sum(1 for line in difflib.unified_diff(old_sql.splitlines(), new_sql.splitlines(), lineterm="", n=0)
               if line[:1] in "+-" and not line.startswith(("+++", "---")))


def _fmt(v) -> str:
    return ex.canon(v).removeprefix("s:")


def _wrong_value(con_clean, con_bad, mart: str, rng: random.Random) -> str | None:
    """'For <key> = <k>, <mart>.<col> shows X; the expected value is Y.'"""
    cols = [d[0] for d in con_clean.execute(f'select * from "{mart}" limit 0').description]
    types = [str(d[1]) for d in con_clean.execute(f'select * from "{mart}" limit 0').description]
    keys = [c for c, t in zip(cols, types) if not any(x in t.upper() for x in ("DECIMAL", "DOUBLE", "BIGINT", "HUGEINT", "INTEGER"))
            or c.endswith("_id")] or cols[:1]
    vals = [c for c in cols if c not in keys]
    clean = {tuple(r[:len(keys)]): r[len(keys):] for r in con_clean.execute(f'select {", ".join(keys + vals)} from "{mart}"').fetchall()}
    bad = {tuple(r[:len(keys)]): r[len(keys):] for r in con_bad.execute(f'select {", ".join(keys + vals)} from "{mart}"').fetchall()}
    diffs = []
    for k in sorted(set(clean) & set(bad), key=lambda t: tuple(_fmt(x) for x in t)):
        for c, a, b in zip(vals, clean[k], bad[k]):
            if ex.canon(a) != ex.canon(b):
                diffs.append((k, c, a, b))
    where = lambda k: " and ".join(f"{kc} = {_fmt(kv)}" for kc, kv in zip(keys, k))  # noqa: E731
    if diffs:
        k, c, a, b = rng.choice(diffs)
        return (f"In mart `{mart}`, the row where {where(k)} shows {c} = {_fmt(b)}. The finance team is confident the "
                f"correct value is {_fmt(a)}.")
    missing, extra = sorted(set(clean) - set(bad), key=str), sorted(set(bad) - set(clean), key=str)
    if missing:
        return f"In mart `{mart}`, the row where {where(missing[0])} is missing, but it should be there."
    if extra:
        return f"In mart `{mart}`, there is an unexpected row where {where(extra[0])}."
    return None


def _vague(con_clean, con_bad, mart: str, rng: random.Random) -> str | None:
    """'<metric> in <mart> looks ~N% low/high' with no exact numbers."""
    desc = con_clean.execute(f'select * from "{mart}" limit 0').description
    nums = [d[0] for d in desc if any(x in str(d[1]).upper() for x in ("DECIMAL", "DOUBLE", "INTEGER", "BIGINT", "HUGEINT"))
            and not d[0].endswith("_id")]
    rng.shuffle(nums)
    for c in nums:
        a = con_clean.execute(f'select sum("{c}") from "{mart}"').fetchone()[0]
        b = con_bad.execute(f'select sum("{c}") from "{mart}"').fetchone()[0]
        if a in (None, 0) or b is None or a == b:
            continue
        pct = float(b - a) / float(abs(a)) * 100
        if abs(pct) < 0.5:
            continue
        approx = round(abs(pct)) if abs(pct) < 10 else 5 * round(abs(pct) / 5)
        word = "low" if pct < 0 else "high"
        return (f"A stakeholder reports: \"the total {c.replace('_', ' ')} in `{mart}` looks about {max(approx, 1)}% "
                f"too {word} compared with what we expected.\" Nobody has said which part of the pipeline is responsible.")
    return None


def generate_task(task_seed: int, settings: Settings) -> dict:
    rng = random.Random(f"{GENERATOR_VERSION}:{task_seed}")
    tpl = TEMPLATES[settings.template]
    structure_seed, visible_seed, heldout_seed = rng.randrange(2**31), rng.randrange(2**31), rng.randrange(2**31)
    spec = tpl.build_core(random.Random(structure_seed))
    marts = spec.marts()
    shift = None
    if settings.false_alarm:
        shift = tpl.make_shift(random.Random(visible_seed)) if hasattr(tpl, "make_shift") else None
        if shift is None:
            raise NoValidFault("template has no false-alarm shift")
    vis_csv = _csvs(tpl, tpl.make_data(random.Random(visible_seed), shift))
    held_csv = _csvs(tpl, tpl.make_data(random.Random(heldout_seed)))
    con_vis = ex.build(spec, vis_csv)
    con_held = ex.build(spec, held_csv)
    clean_fail = ex.run_tests(spec, con_vis) + ex.run_tests(spec, con_held)
    if clean_fail:
        raise NoValidFault(f"clean project fails tests: {clean_fail}")

    if settings.false_alarm:
        # The comparison baseline is the same data without the shift: the change is real.
        con_base = ex.build(spec, _csvs(tpl, tpl.make_data(random.Random(visible_seed))))
        changed = [m for m in marts if ex.table_hash(con_base, m) != ex.table_hash(con_vis, m)]
        symptom = None
        for m in rng.sample(changed, len(changed)):
            symptom = _vague(con_base, con_vis, m, rng)
            if symptom:
                break
        if not symptom:
            raise NoValidFault("shift not visible in any mart")
        files = render_files(spec, vis_csv)
        answer = dict(verdict="no_fault", root_cause_model=None, faulty_columns=[], fault_type=None, patch=None,
                      minimal_patch_lines=0, changed_marts=changed, failing_tests=[], depth=None, shift=shift)
    else:
        sites = [(n, s) for n, m in spec.models.items() for s in m.sites
                 if settings.fault_type in (None, s.fault_type)]
        rng.shuffle(sites)
        for name, s in sites:
            m = spec.models[name]
            bad_sql = m.sql.replace(s.old, s.new)
            try:
                bad_vis = ex.build(spec, vis_csv, {name: bad_sql})
                bad_held = ex.build(spec, held_csv, {name: bad_sql})
            except ex.BuildError:
                continue  # a fault must never be a compile error
            rc_vis = ex.table_hash(bad_vis, name) != ex.table_hash(con_vis, name)
            rc_held = ex.table_hash(bad_held, name) != ex.table_hash(con_held, name)
            changed = [x for x in marts if ex.table_hash(bad_vis, x) != ex.table_hash(con_vis, x)]
            failing = ex.run_tests(spec, bad_vis)
            if rc_vis and rc_held and (changed or failing):
                break
        else:
            raise NoValidFault(f"no detectable site for {settings.fault_type}")
        cc, fc = ex.column_value_hashes(con_vis, name), ex.column_value_hashes(bad_vis, name)
        faulty_cols = sorted(c for c in cc if cc[c] != fc.get(c))
        dist = _depths(spec, name)
        affected = changed or [t for t in marts if t in dist]
        depth = min(dist[x] for x in affected if x in dist) if affected else None
        style = settings.symptom_style
        symptom = None
        if style == "test_fail" and failing:
            symptom = (f"After the latest change, `dbt test` reports failing data test(s): "
                       f"{', '.join(f'`{t}`' for t in failing)}. Nothing errors at compile time.")
        if symptom is None and changed:
            for x in rng.sample(changed, len(changed)):
                symptom = (_vague if style == "vague_report" else _wrong_value)(con_vis, bad_vis, x, rng)
                if symptom:
                    break
        if symptom is None:
            symptom = (f"After the latest change, `dbt test` reports failing data test(s): "
                       f"{', '.join(f'`{t}`' for t in failing)}. Nothing errors at compile time.")
            style = "test_fail"
        files = render_files(spec, vis_csv, {name: bad_sql})
        answer = dict(verdict="fault", root_cause_model=name, faulty_columns=faulty_cols, fault_type=s.fault_type,
                      patch=dict(path=m.path, faulty=s.new, fixed=s.old), fault_note=s.note,
                      minimal_patch_lines=_diff_size(bad_sql, m.sql), changed_marts=changed, failing_tests=failing,
                      depth=depth, symptom_style_used=style)

    graded = marts + ([answer["root_cause_model"]] if answer["root_cause_model"] else [])
    answer["reference_hashes"] = {"visible": ex.hashes(con_vis, graded), "heldout": ex.hashes(con_held, graded)}
    answer["hash_version"] = ex.HASH_VERSION
    answer["original_digest"] = files_digest(files)
    answer["lineage"] = {n: {c.name: [f"{p}.{pc}" for p, pc in c.lineage] for c in m.cols} for n, m in spec.models.items()}
    return dict(
        id=f"{settings.template}-{task_seed}",
        generator_version=GENERATOR_VERSION,
        spec=dict(task_seed=task_seed, settings=asdict(settings), structure_seed=structure_seed,
                  visible_seed=visible_seed, heldout_seed=heldout_seed, n_models=len(spec.models), marts=marts),
        files=files,
        symptom=symptom,
        answer=answer,
    )
