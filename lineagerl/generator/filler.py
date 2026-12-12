"""Grow (or prune) a template's core project to `n_models`, domain-agnostically.

Growth adds *analysis branches*: anchor model -> 0-2 derive steps (and an optional dimension
join) -> an analysis recipe ending in a mart. Recipes are the models analysts build: monthly trend
(window functions), cohorts/retention, funnel stages, category mix, unit economics, or a plain
rollup. They are generic over column roles; names come from the domain's topics and main entity,
so each domain reads in its own terms. Every step and recipe carries its own fault sites, so faults
can sit at any depth. Settings:
- fanout (0-3): how often a branch joins a dimension, and how often it starts from an existing
  branch's intermediate (shared intermediates) instead of a core anchor.
- n_suspects: how many harmless "touches" (re-casts) of money columns are spread over the
  branches. They look like plausible culprits for a money symptom but change nothing.
Every constant in generated SQL comes from domain lists the data always covers (D4).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from lineagerl.generator.builders import E, ProjectSpec, SingularTest, site
from lineagerl.generator.ir import Col, ref, refs_in

SUFFIXES = ["scored", "banded", "flagged", "net", "adjusted", "recent", "tagged", "enriched", "classified",
            "normalized", "windowed", "prepared", "filtered", "segmented", "ranked", "qualified"]


@dataclass
class Dim:
    fk: str            # column on the anchor side
    model: str         # dimension model
    pk: str
    attrs: list[str]   # categorical attributes to bring in


@dataclass
class Anchor:
    model: str
    topic: str                     # short noun used in names, e.g. "orders"
    date: str | None = None
    dims: list[Dim] = field(default_factory=list)


@dataclass
class FillerConfig:
    anchors: list[Anchor]
    boundary_dates: list[str]      # dates the data generator always populates
    money_thresholds: list[int]    # CASE thresholds (data-independent)
    band_labels: list[tuple[str, str]] = field(default_factory=lambda: [("large", "small"), ("high", "low"),
                                                                        ("premium", "standard")])
    entity: str = ""               # the domain's main "who" key (customer_id, account_id, ...)
    recipe_weights: dict[str, float] = field(default_factory=dict)  # overrides DEFAULT_WEIGHTS


def _cols(spec: ProjectSpec, model: str) -> list[Col]:
    return spec.models[model].cols


def _role(c: Col, *prefixes: str) -> bool:
    return any(c.role == p or c.role.startswith(p + ":") for p in prefixes)


def _passthrough(cols: list[Col]):
    return [E(c.name, kind=c.kind, role=c.role) for c in cols]


def _step_name(spec: ProjectSpec, topic: str, rng: random.Random) -> str:
    """`int_<topic>_<suffix>`, preferring an unused suffix word over a numeric suffix."""
    free = [s for s in SUFFIXES if f"int_{topic}_{s}" not in spec.models]
    if free:
        return f"int_{topic}_{rng.choice(free)}"
    pairs = [f"int_{topic}_{a}_{b}" for a in SUFFIXES for b in SUFFIXES
             if a != b and f"int_{topic}_{a}_{b}" not in spec.models]
    return rng.choice(pairs) if pairs else _uniq(spec, f"int_{topic}_{rng.choice(SUFFIXES)}")


def _uniq(spec: ProjectSpec, base: str) -> str:
    if base not in spec.models:
        return base
    i = 2
    while f"{base}_{i}" in spec.models:
        i += 1
    return f"{base}_{i}"


# ---------------------------------------------------------------------- prune
def prune(spec: ProjectSpec, n_models: int, rng: random.Random, min_marts: int = 2) -> None:
    """Drop whole marts (and models only they used) until the project fits `n_models`."""
    while len(spec.models) > n_models and len(spec.marts()) > min_marts:
        ch = spec.children()
        leaves = [m for m in spec.marts() if not ch[m]]  # never drop a mart another mart reads
        if not leaves:
            break
        victim = rng.choice(leaves)
        del spec.models[victim]
        changed = True
        while changed:  # remove models nothing depends on any more (except marts)
            changed = False
            ch = spec.children()
            for n, m in list(spec.models.items()):
                if m.layer != "marts" and not ch[n]:
                    del spec.models[n]
                    changed = True
    keep = set(spec.models)
    spec.schema_tests = [t for t in spec.schema_tests if t.model in keep and (not t.to or t.to[0] in keep)]
    spec.singular_tests = [t for t in spec.singular_tests if set(refs_in(t.sql)) <= keep]


# ---------------------------------------------------------------------- grow
def grow(spec: ProjectSpec, cfg: FillerConfig, n_models: int, rng: random.Random, fanout: int = 1,
         n_suspects: int = 0) -> dict:
    """Add analysis branches until the project has `n_models` models. Returns bookkeeping.

    A branch starts at a core anchor (or, with fan-out, at another branch's intermediate), takes
    0-2 derive steps and an optional dimension join, and ends in an analysis *recipe*: the kinds of
    models analysts build (monthly trend, cohorts/retention, funnel, mix, unit economics), or the
    plain derive-chain-plus-rollup. Recipes need certain column roles; one that does not fit the
    branch, or whose names are taken, is skipped.
    """
    shared: list[tuple[str, Anchor]] = []  # row-level branch intermediates other branches may start from
    st = {"suspects_left": n_suspects}
    info = {"branches": 0, "suspect_models": [], "recipes": {}}
    # A quarter of the growth goes *inside* the existing lineage: steps interposed between core
    # models, as pipelines lengthen over the years. This is what makes a large project's marts
    # depend on more models (a wider search from the symptom), not just more files.
    info["interposed"] = interpose(spec, round(INTERPOSE_SHARE * max(0, n_models - len(spec.models))), rng, st, info)
    while len(spec.models) < n_models:
        if shared and rng.random() < 0.25 * fanout:
            start, anchor = rng.choice(shared)
        else:
            anchor = rng.choice(cfg.anchors)
            start = anchor.model
        room = n_models - len(spec.models)
        weights = {r: w for r, w in {**DEFAULT_WEIGHTS, **cfg.recipe_weights}.items() if RECIPE_SIZE[r] <= room}
        order = (rng.choices(list(weights), list(weights.values()), k=len(weights) * 2) if weights else []) + ["chain"]
        recipe = next(r for r in order if r == "chain" or _feasible(spec, cfg, r, start, anchor))
        cur = start
        if recipe == "chain":
            steps = max(1, min(room - 1, rng.randint(1, 4)))
        elif recipe in CONVERGING:
            steps = 0
        else:
            spare = room - RECIPE_SIZE[recipe]
            steps = rng.choice([0, 1, 1, 2, 3]) if spare > 0 else 0
            steps = min(steps, spare)
            if st["suspects_left"] > 0 and spare > 0 and any(_role(c, "money") for c in _cols(spec, start)):
                steps = max(steps, 1)
        money_touched = False
        for _ in range(steps):
            cur, touched = _derive_step(spec, cfg, cur, anchor, rng, st, info, money_touched)
            money_touched = money_touched or touched
            if len(spec.models) >= n_models - 1:
                break
        if recipe not in CONVERGING and len(spec.models) < n_models - (0 if recipe == "chain" else RECIPE_SIZE[recipe]) \
                and rng.random() < 0.3 * fanout:
            cur = _dim_join(spec, cur, anchor, rng)
        if cur != start:
            shared.append((cur, anchor))
        if recipe != "chain" and not _feasible(spec, cfg, recipe, cur, anchor):
            recipe = "chain"  # cannot happen for column roles (steps only add columns); names may clash
        made = RECIPES[recipe](spec, cfg, cur, anchor, rng) if recipe != "chain" else None
        if recipe != "chain" and not made and len(spec.models) < n_models - RECIPE_SIZE[recipe]:
            cur, touched = _derive_step(spec, cfg, cur, anchor, rng, st, info, money_touched)  # new branch tag
            shared.append((cur, anchor))
            made = RECIPES[recipe](spec, cfg, cur, anchor, rng)
        if recipe == "chain" or not made:
            made = _chain_mart(spec, cur, anchor, rng, n_models)
            recipe = "chain"
        if made:
            info["branches"] += 1
            info["recipes"][recipe] = info["recipes"].get(recipe, 0) + 1
    return info


INTERPOSE_SHARE = 0.25
INTERPOSE_WORDS = ["validated", "typed", "conformed", "standardized", "checked", "cleaned", "prepared", "final"]


def interpose(spec: ProjectSpec, n: int, rng: random.Random, st: dict, info: dict) -> int:
    """Insert `n` row-level steps on existing model-to-model edges (parent -> new -> child).

    The new model passes every column through; some re-cast a money column in place (a harmless
    "suspect" with a truncating-cast site) or default its NULLs to 0 (a dropped-coalesce site). The
    child is rewired to read the new model: its ref, its parents and its column lineage.
    """
    done = 0
    for _ in range(n * 3):
        if done >= n:
            break
        edges = [(p, c) for c, m in spec.models.items() for p in m.parents
                 if p in spec.models and spec.models[p].layer != "marts"]
        if not edges:
            break
        parent, child = rng.choice(edges)
        base = parent.removesuffix("_" + parent.rsplit("_", 1)[-1]) if parent.rsplit("_", 1)[-1] in INTERPOSE_WORDS else parent
        free = [w for w in INTERPOSE_WORDS if f"{base}_{w}" not in spec.models and f"{base}_{w}" != parent]
        if not free:
            continue
        name = f"{base}_{rng.choice(free)}"
        cols = _cols(spec, parent)
        money = [c for c in cols if _role(c, "money") and c.kind == "dec"]
        kind = rng.choices(["pass", "touch", "default"], [4, 4, 2])[0] if money else "pass"
        m = rng.choice(money) if money else None
        exprs = []
        for c in cols:
            if kind == "touch" and c is m:
                exprs.append(E(c.name, f"cast({c.name} as decimal(18, 2))", c.kind, c.role, [c.name], [
                    site("truncating_cast", f"cast({c.name} as decimal(18, 2))",
                         f"cast(cast({c.name} as integer) as decimal(18, 2))", f"{c.name} rounded to whole units")]))
            elif kind == "default" and c is m:
                exprs.append(E(c.name, f"coalesce({c.name}, 0)", c.kind, c.role, [c.name], [
                    site("dropped_coalesce", f"coalesce({c.name}, 0)", c.name, f"{c.name} NULLs no longer defaulted")]))
            else:
                exprs.append(E(c.name, kind=c.kind, role=c.role))
        spec.select(name, spec.models[parent].layer, parent, exprs)
        ch = spec.models[child]
        old_ref, new_ref = ref(parent), ref(name)
        sql = ch.sql.replace(old_ref, new_ref)
        if sql == ch.sql or any(sql.count(x.old) != 1 for x in ch.sites):
            del spec.models[name]
            continue
        ch.sql = sql
        ch.parents = [name if p == parent else p for p in ch.parents]
        for c in ch.cols:
            c.lineage = [(name if p == parent else p, col) for p, col in c.lineage]
        if kind == "touch" and st["suspects_left"] > 0:
            st["suspects_left"] -= 1
            info["suspect_models"].append(name)
        done += 1
    _toposort(spec)
    return done


def _toposort(spec: ProjectSpec) -> None:
    """Restore topological insertion order (the executor builds models in dict order)."""
    order, placed = [], set()
    pending = list(spec.models)
    while pending:
        rest = []
        for n in pending:
            if all(p in placed or p not in spec.models for p in spec.models[n].parents):
                order.append(n)
                placed.add(n)
            else:
                rest.append(n)
        assert len(rest) < len(pending), "cycle"
        pending = rest
    spec.models = {n: spec.models[n] for n in order}


def _derive_step(spec, cfg, cur, anchor, rng, st, info, money_touched) -> tuple[str, bool]:
    """One generic row-level step (band, flag, filter, net, or a harmless re-cast "touch")."""
    name = _step_name(spec, anchor.topic, rng)
    cols = _cols(spec, cur)
    money = [c for c in cols if _role(c, "money")]
    dates = [c for c in cols if c.kind == "date"]
    pattern = rng.choice(["band", "flag", "filter", "net", "touch", "scale"])
    if st["suspects_left"] > 0 and money and not money_touched:
        pattern = "touch"
    touched = False
    if pattern == "band" and money:
        m = rng.choice(money)
        thr = rng.choice(cfg.money_thresholds)
        hi, lo = rng.choice(cfg.band_labels)
        case = f"case when {m.name} >= {thr} then '{hi}' else '{lo}' end"
        band = _uniq_col(cols, f"{m.name}_band", [f"{m.name}_{w}" for w in ("tier", "bucket", "class", "size")])
        exprs = _passthrough(cols) + [E(band, case, "str", "cat:band", [m.name], [
            site("reversed_case_branch", f"then '{hi}' else '{lo}' end", f"then '{lo}' else '{hi}' end",
                 f"{band} labels swapped")])]
        spec.select(name, "intermediate", cur, exprs)
    elif pattern == "flag" and dates:
        d = rng.choice(dates)
        b = rng.choice(cfg.boundary_dates)
        flag = _uniq_col(cols, "is_recent", ["in_window", "is_current_period", "after_cutoff", "is_late_period"])
        exprs = _passthrough(cols) + [E(flag, f"{d.name} >= date '{b}'", "bool", "cat:flag", [d.name], [
            site("off_by_one_filter", f"{d.name} >= date '{b}'", f"{d.name} > date '{b}'",
                 f"{flag} excludes the boundary day")])]
        spec.select(name, "intermediate", cur, exprs)
    elif pattern == "filter" and dates:
        d = rng.choice(dates)
        b = rng.choice(cfg.boundary_dates)
        spec.select(name, "intermediate", cur, _passthrough(cols), where=f"{d.name} >= date '{b}'",
                    where_sites=[site("off_by_one_filter", f"{d.name} >= date '{b}'", f"{d.name} > date '{b}'",
                                      "boundary day dropped")])
    elif pattern == "net" and (pairs := [(a, b2) for a in money for b2 in money if a is not b2
                                         and "_net" not in a.name + b2.name
                                         and f"{a.name}_net" not in {c.name for c in cols}]):
        a, b2 = rng.choice(pairs)
        spec.select(name, "intermediate", cur, _passthrough(cols) + [
            E(f"{a.name}_net", f"{a.name} - {b2.name}", "dec", "money", [a.name, b2.name])])
    elif pattern == "scale" and money and not any(c.name.endswith("_k") for c in cols):
        m = rng.choice(money)  # report-friendly units: thousands
        spec.select(name, "intermediate", cur, _passthrough(cols) + [
            E(f"{m.name}_k", f"round({m.name} / 1000.0, 3)", "dec", "money", [m.name], [
                site("unit_currency_mixup", f"{m.name} / 1000.0", f"{m.name} / 100.0",
                     f"{m.name}_k divides by 100 instead of 1000")])])
    elif money:  # touch: harmless re-cast of a money column (a "suspect")
        m = rng.choice(money)
        exprs = [E(c.name, f"cast({c.name} as decimal(18, 2))", c.kind, c.role, [c.name], [
            site("truncating_cast", f"cast({c.name} as decimal(18, 2))",
                 f"cast(cast({c.name} as integer) as decimal(18, 2))", f"{c.name} rounded to whole units")])
                 if c.name == m.name else E(c.name, kind=c.kind, role=c.role) for c in cols]
        spec.select(name, "intermediate", cur, exprs)
        if st["suspects_left"] > 0:
            st["suspects_left"] -= 1
            info["suspect_models"].append(name)
        touched = True
    else:
        spec.select(name, "intermediate", cur, _passthrough(cols))
    return name, touched


def _dim_join(spec, cur, anchor, rng) -> str:
    """Optional fan-out: left-join a dimension's categorical attributes onto the branch."""
    cols = _cols(spec, cur)
    names = {c.name for c in cols}
    dims = [d for d in anchor.dims if d.fk in names and d.model in spec.models and not set(d.attrs) & names]
    if not dims:
        return cur
    d = rng.choice(dims)
    ints = [c.name for c in cols if c.kind == "int" and c.name != d.fk]
    dim = d.model.removeprefix("stg_").removeprefix("int_")
    name = f"int_{anchor.topic}_with_{dim}"
    if name in spec.models:  # extend the step's own name: int_<topic>_<suffix>_with_<dim>
        name = f"{cur}_with_{dim}" if not cur.endswith(f"_with_{dim}") else _step_name(spec, anchor.topic, rng)
    name = _uniq(spec, name)
    exprs = [E(c.name, f"a.{c.name}", c.kind, c.role, [("a", c.name)]) for c in cols]
    exprs += [E(at, f"coalesce(d.{at}, 'UNKNOWN')", "str", f"cat:{at}", [("d", at)],
                [site("dropped_coalesce", f"coalesce(d.{at}, 'UNKNOWN')", f"d.{at}",
                      f"unmatched {at} becomes NULL")]) for at in d.attrs]
    sites = [site("wrong_join_key", f"on a.{d.fk} = d.{d.pk}", f"on a.{ints[0]} = d.{d.pk}",
                  f"joined to {d.model} on {ints[0]}")] if ints else []
    spec.join(name, "intermediate", (cur, "a"), (d.model, "d"), [(d.fk, d.pk)], exprs, how="left", sites=sites)
    return name


def _chain_mart(spec, cur, anchor, rng, n_models) -> str | None:
    """The plain rollup: sum every measure by one or two categories."""
    cols = _cols(spec, cur)
    cats = [c.name for c in cols if _role(c, "cat") and c.kind in ("str", "bool")]
    measures = [c for c in cols if _role(c, "money", "qty")]
    if not cats or not measures or len(spec.models) >= n_models + 1:
        return None
    group = rng.sample(cats, min(len(cats), rng.choice([1, 1, 2])))
    aggs = [E(f"total_{c.name}", f"sum({c.name})", c.kind, c.role, [c.name]) for c in measures]
    aggs.append(E(f"n_{anchor.topic}", "count(*)", "int", "count", []))
    mart = f"{anchor.topic}_by_{'_'.join(group)}"
    if mart in spec.models:  # name it after the branch's last step instead of numbering it
        mart = f"{anchor.topic}_{cur.rsplit('_', 1)[-1]}_by_{'_'.join(group)}"
    mart = _uniq(spec, mart)
    spec.aggregate(mart, "marts", cur, group, aggs)
    return mart


# ---------------------------------------------------------------------- analysis recipes
# Each recipe adds 1-3 models ending in a mart, carries its own fault sites, and returns the mart's
# name, or None when its names are taken. `_feasible` checks the column roles it needs.
RECIPE_SIZE = {"trend": 3, "cohort": 3, "funnel": 3, "mix": 2, "unit_economics": 1, "chain": 2,
               "entity_360": 2, "kpi_board": 2}
CONVERGING = {"entity_360", "kpi_board"}  # join several existing branches instead of extending one
DEFAULT_WEIGHTS = {"trend": 2, "cohort": 2.5, "funnel": 2, "mix": 2, "unit_economics": 2, "chain": 1,
                   "entity_360": 1.5, "kpi_board": 1.5}
PER = {"clicks": "click", "impressions": "impression", "units": "unit", "quantity": "unit", "weight_kg": "kg",
       "n_conversions": "conversion", "seats": "seat"}


def _entity(spec, cfg, model):
    return next((c for c in _cols(spec, model) if c.name == cfg.entity and c.kind == "int"), None)


def _str_cats(cols):
    return [c for c in cols if _role(c, "cat") and c.kind == "str"]


def _feasible(spec, cfg, recipe, model, anchor) -> bool:
    cols = _cols(spec, model)
    money = any(_role(c, "money") for c in cols)
    date = any(c.kind == "date" for c in cols)
    if recipe == "trend":
        return money and date
    if recipe == "cohort":
        return money and date and _entity(spec, cfg, model) is not None
    if recipe == "funnel":
        return money and _entity(spec, cfg, model) is not None
    if recipe == "mix":
        return money and bool(_str_cats(cols))
    if recipe == "unit_economics":
        return any(c.name in PER for c in cols) and money and bool(_str_cats(cols))
    if recipe == "entity_360":
        return len(_entity_sources(spec, cfg)) >= 2
    if recipe == "kpi_board":
        return len(_month_sources(spec)) >= 2
    return True


def _et(e: str, t: str) -> str:
    """`<entity>_<topic>`, without repeating the entity: (account, account_revenue) -> account_revenue."""
    return t if t.startswith(e) else f"{e}_{t}"


def _free(spec, *names) -> bool:
    return all(n not in spec.models for n in names)


def _usable(spec, name: str, parents: list[str]) -> bool:
    """Free, or an existing model built from exactly these parents (reused, as teams do)."""
    return name not in spec.models or sorted(spec.models[name].parents) == sorted(parents)


def _tag(cur: str, topic: str) -> str:
    """The branch's own qualifier: int_orders_banded -> banded; an anchor itself -> ''."""
    rest = cur.removeprefix("int_")
    return rest.removeprefix(f"{topic}_") if rest.startswith(f"{topic}_") and rest != topic else ""


def _pick_name(spec, rng, bases: list[tuple[str, str]], quals: list[str]) -> str | None:
    """A free mart name from (head, tail) pairs: `head_tail` first, then `head_<qualifier>_tail`."""
    bases = rng.sample(bases, len(bases))
    cands = [f"{h}_{t}" for h, t in bases] + [f"{h}_{q}_{t}" for q in quals if q for h, t in bases]
    return next((c for c in cands if c not in spec.models), None)


def _month_of(d: str) -> str:
    return f"cast(date_trunc('month', {d}) as date)"


def _recipe_trend(spec, cfg, cur, anchor, rng):
    """Monthly trend: month bucket -> monthly totals (optionally by a category) -> running total and
    previous-month value (window functions)."""
    cols = _cols(spec, cur)
    d = rng.choice([c for c in cols if c.kind == "date"])
    m = rng.choice([c for c in cols if _role(c, "money")])
    cats = _str_cats(cols)
    cat = rng.choice(cats) if cats and rng.random() < 0.6 else None
    t = anchor.topic
    month = d.name if d.name.endswith("_month") else f"{d.name.removesuffix('_date').removesuffix('_on')}_month"
    if month in {c.name for c in cols} and month != d.name:
        month = f"{d.name}_month"
    by = f"_by_{cat.name}" if cat else ""
    prep, agg = f"int_{t}_with_{month}" if month != d.name else None, f"int_{t}_monthly{by}"
    mart = _pick_name(spec, rng, [(t, f"monthly{by}_trend"), (t, f"{by[1:]}_month_over_month" if by else "month_over_month"),
                                   (t, f"monthly{by}_snapshot")],
                      [m.name.removesuffix("_usd"), _tag(cur, t)])
    if prep and not _usable(spec, prep, [cur]):
        prep = f"int_{t}_{_tag(cur, t)}_with_{month}" if _tag(cur, t) else None
        if not prep or not _usable(spec, prep, [cur]):
            return None
    if not mart or not _usable(spec, agg, [prep or cur]):
        agg = f"int_{t}_{_tag(cur, t)}_monthly{by}" if _tag(cur, t) else None
        if not agg or not _usable(spec, agg, [prep or cur]):
            return None
    src = cur
    if prep and prep in spec.models:
        src = prep
    elif prep:
        spec.select(prep, "intermediate", cur, _passthrough(cols) + [
            E(month, _month_of(d.name), "date", "date", [d.name], [
                site("timezone_date_boundary", _month_of(d.name),
                     f"cast(date_trunc('month', {d.name} - interval 1 day) as date)",
                     f"{month} bucketing shifted by one day")])])
        src = prep
    tot, n = f"total_{m.name}", f"n_{t}"
    if agg not in spec.models:  # every measure is summed, so a reused monthly table has them all
        spec.aggregate(agg, "intermediate", src, ([cat.name] if cat else []) + [month], [
            E(f"total_{c.name}", f"sum({c.name})", "dec", "money", [c.name]) for c in cols if _role(c, "money")
        ] + [E(n, "count(*)", "int", "count", [])])
    part = f"partition by {cat.name} " if cat else ""
    deps = [tot, month] + ([cat.name] if cat else [])
    running = f"sum({tot}) over ({part}order by {month} rows between unbounded preceding and current row)"
    prev = f"lag({tot}) over ({part}order by {month})"
    prev_sites = [site("wrong_aggregation_grain", prev, f"lag({tot}) over (order by {month}, {cat.name})",
                       f"previous month taken across {cat.name} values")] if cat else []
    spec.select(mart, "marts", agg, [E(c.name, kind=c.kind, role=c.role) for c in _cols(spec, agg)
                                     if c.name in (month, tot, n) or (cat and c.name == cat.name)] + [
        E(f"cumulative_{m.name}", running, "dec", "money", deps, [
            site("off_by_one_filter", "rows between unbounded preceding and current row",
                 "rows between unbounded preceding and 1 preceding", "running total excludes the current month")]),
        E(f"prev_month_{m.name}", prev, "dec", "money", deps, prev_sites)])
    spec.singular_tests.append(SingularTest(
        f"assert_{mart}_running_total_starts_at_first_month",
        f"-- each series' running total must start at its first month's value\n"
        f"select *\nfrom {ref(mart)}\nwhere prev_month_{m.name} is null and cumulative_{m.name} is distinct from {tot}\n"))
    return mart


def _recipe_cohort(spec, cfg, cur, anchor, rng):
    """Cohorts / retention: first activity per entity -> months since first -> active entities and
    value by (cohort month, months since first)."""
    cols = _cols(spec, cur)
    ent = _entity(spec, cfg, cur)
    d = rng.choice([c for c in cols if c.kind == "date"])
    m = rng.choice([c for c in cols if _role(c, "money")])
    e, t = ent.name.removesuffix("_id"), anchor.topic
    first = f"int_{e}_first_{t}"
    tagged = f"int_{t}_with_{e}_cohort"
    tag = _tag(cur, t)
    if tag:
        first, tagged = f"int_{e}_first_{t}_{tag}", f"int_{t}_{tag}_with_{e}_cohort"
    mart = _pick_name(spec, rng, [(_et(e, t), "cohorts"), (e, "retention_by_cohort"), (t, "cohort_retention")],
                      [m.name.removesuffix("_usd"), tag])
    fd = f"first_{d.name}"
    if not mart or not _usable(spec, first, [cur]) or not _usable(spec, tagged, [cur, first]) \
            or (first in spec.models and fd not in spec.models[first].colnames):
        return None
    if first not in spec.models:
        spec.aggregate(first, "intermediate", cur, [ent.name], [
            E(fd, f"min({d.name})", "date", "date", [d.name]), E(f"n_{t}", "count(*)", "int", "count", [])])
    ints = [c.name for c in cols if c.kind == "int" and c.name != ent.name]
    exprs = [E(c.name, f"a.{c.name}", c.kind, c.role, [("a", c.name)]) for c in cols]
    exprs += [E("cohort_month", _month_of(f"b.{fd}"), "date", "date", [("b", fd)]),
              E("months_since_first", f"date_diff('month', date_trunc('month', b.{fd}), date_trunc('month', a.{d.name}))",
                "int", "period", [("b", fd), ("a", d.name)])]
    sites = [site("wrong_join_key", f"on a.{ent.name} = b.{ent.name}", f"on a.{ints[0]} = b.{ent.name}",
                  f"cohort joined on {ints[0]}")] if ints else []
    if tagged not in spec.models:
        spec.join(tagged, "intermediate", (cur, "a"), (first, "b"), [(ent.name, ent.name)], exprs, sites=sites)
    spec.aggregate(mart, "marts", tagged, ["cohort_month", "months_since_first"], [
        E(f"active_{e}s", f"count(distinct {ent.name})", "int", "count", [ent.name], [
            site("fanout_double_count", f"count(distinct {ent.name})", f"count({ent.name})",
                 f"active_{e}s counts rows, not distinct {e}s")]),
        E(f"total_{m.name}", f"sum({m.name})", "dec", "money", [m.name])])
    spec.singular_tests.append(SingularTest(
        f"assert_{mart}_no_activity_before_cohort",
        f"-- nobody can be active before the month they joined their cohort\n"
        f"select *\nfrom {ref(mart)}\nwhere months_since_first < 0\n"))
    return mart


def _recipe_funnel(spec, cfg, cur, anchor, rng):
    """Funnel: per-entity summary -> stage flags (repeat, high value, recently active) -> how many
    entities reach each stage."""
    cols = _cols(spec, cur)
    ent = _entity(spec, cfg, cur)
    m = rng.choice([c for c in cols if _role(c, "money")])
    dates = [c for c in cols if c.kind == "date"]
    d = rng.choice(dates) if dates else None
    e, t = ent.name.removesuffix("_id"), anchor.topic
    et = _et(e, t)
    tag = _tag(cur, t)
    summ, stages = (f"int_{et}_{tag}_summary", f"int_{et}_{tag}_stages") if tag else (f"int_{et}_summary", f"int_{et}_stages")
    mart = _pick_name(spec, rng, [(et, "funnel"), (e, f"lifecycle_by_{t}") if et != t else (t, "lifecycle"),
                                  (et, "stage_counts")], [tag])
    if not mart or not _free(spec, summ, stages):
        return None
    n, tot = f"n_{t}", f"total_{m.name}"
    aggs = [E(n, "count(*)", "int", "count", []), E(tot, f"sum({m.name})", "dec", "money", [m.name])]
    if d:
        aggs.append(E(f"last_{d.name}", f"max({d.name})", "date", "date", [d.name]))
    spec.aggregate(summ, "intermediate", cur, [ent.name], aggs)
    thr = rng.choice(cfg.money_thresholds) * rng.choice([2, 5, 10])
    flags = [E("is_repeat", f"{n} >= 2", "bool", "cat:flag", [n], [
                 site("off_by_one_filter", f"{n} >= 2", f"{n} > 2", "repeat means 3+ instead of 2+")]),
             E("is_high_value", f"{tot} >= {thr}", "bool", "cat:flag", [tot], [
                 site("off_by_one_filter", f"{tot} >= {thr}", f"{tot} > {thr}", "high value excludes the threshold")])]
    if d:
        b = rng.choice(cfg.boundary_dates)
        flags.append(E("is_recently_active", f"last_{d.name} >= date '{b}'", "bool", "cat:flag", [f"last_{d.name}"], [
            site("off_by_one_filter", f"last_{d.name} >= date '{b}'", f"last_{d.name} > date '{b}'",
                 "recently active excludes the boundary day")]))
    spec.select(stages, "intermediate", summ, _passthrough(_cols(spec, summ)) + flags)
    stage_aggs = [E(f"{e}s", "count(*)", "int", "count", [])]
    for f in flags:
        label = f"{e}s_{f.out.removeprefix('is_')}"
        case = f"case when {f.out} then 1 else 0 end"
        stage_aggs.append(E(label, f"sum({case})", "int", "count", [f.out], [
            site("reversed_case_branch", case, f"case when {f.out} then 0 else 1 end", f"{label} counts the complement")]))
    spec.aggregate(mart, "marts", stages, [], stage_aggs)
    return mart


def _recipe_mix(spec, cfg, cur, anchor, rng):
    """Mix: totals by a category -> each category's share of the total and its rank."""
    cols = _cols(spec, cur)
    cat = rng.choice(_str_cats(cols))
    m = rng.choice([c for c in cols if _role(c, "money")])
    t = anchor.topic
    tag = _tag(cur, t)
    agg = f"int_{t}_{tag}_{cat.name}_totals" if tag else f"int_{t}_{cat.name}_totals"
    mart = _pick_name(spec, rng, [(t, f"{cat.name}_mix"), (t, f"share_by_{cat.name}")], [m.name.removesuffix("_usd"), tag])
    if not mart or not _usable(spec, agg, [cur]):
        return None
    tot = f"total_{m.name}"
    if agg not in spec.models:
        spec.aggregate(agg, "intermediate", cur, [cat.name], [
            E(f"total_{c.name}", f"sum({c.name})", "dec", "money", [c.name]) for c in cols if _role(c, "money")
        ] + [E(f"n_{t}", "count(*)", "int", "count", [])])
    spec.select(mart, "marts", agg, [E(c.name, kind=c.kind, role=c.role) for c in _cols(spec, agg)
                                     if c.name in (cat.name, tot, f"n_{t}")] + [
        E(f"share_of_{m.name}", f"round({tot} / nullif(sum({tot}) over (), 0), 4)", "dec", "ratio", [tot]),
        E(f"{m.name}_rank", f"rank() over (order by {tot} desc)", "int", "rank", [tot])])
    return mart


def _recipe_unit_economics(spec, cfg, cur, anchor, rng):
    """Unit economics: value per unit (cost per click, revenue per unit, spend per conversion) by a
    category, as a ratio of totals."""
    cols = _cols(spec, cur)
    q = rng.choice([c for c in cols if c.name in PER])
    m = rng.choice([c for c in cols if _role(c, "money")])
    cat = rng.choice(_str_cats(cols))
    t, mb = anchor.topic, m.name.removesuffix("_usd")
    per = f"{mb}_per_{PER[q.name]}"
    mart = _pick_name(spec, rng, [(per, f"by_{cat.name}") if per.startswith(f"{t}_") else (t, f"{per}_by_{cat.name}"),
                                   (t, f"unit_economics_by_{cat.name}")], [_tag(cur, t)])
    if not mart:
        return None
    ratio = f"round(sum({m.name}) / nullif(sum({q.name}), 0), 4)"
    spec.aggregate(mart, "marts", cur, [cat.name], [
        E(f"total_{m.name}", f"sum({m.name})", "dec", "money", [m.name]),
        E(f"total_{q.name}", f"sum({q.name})", "int", "qty", [q.name]),
        E(per, ratio, "dec", "ratio", [m.name, q.name], [
            site("wrong_aggregation_grain", ratio, f"round(avg({m.name} / nullif({q.name}, 0)), 4)",
                 f"{per} averages row-level ratios instead of dividing totals")])])
    return mart


def _entity_sources(spec, cfg) -> list[str]:
    """Models with one row per entity (summaries, first-activity tables): what a 360 view joins."""
    return [n for n, m in spec.models.items() if m.grain == [cfg.entity] and m.layer == "intermediate"
            and any(_role(c, "money", "count", "qty") for c in m.cols)]


def _month_sources(spec) -> list[str]:
    """Monthly series without a category (one row per month): what a KPI board joins."""
    return [n for n, m in spec.models.items() if len(m.grain) == 1 and m.col(m.grain[0]).kind == "date"
            and m.grain[0].endswith("_month") and any(_role(c, "money") for c in m.cols)]


def _src_tag(name: str, e: str = "") -> str:
    t = name.removeprefix("int_")
    t = t.removeprefix(f"{e}_") if e else t
    for suf in ("_summary", "_monthly"):
        t = t.removesuffix(suf)
    return t.removeprefix("first_") or "base"


def _converge(spec, rng, name, layer, srcs, keys, e=""):
    """Left-join `srcs` on their key columns (keys[i] is srcs[i]'s key), two at a time. Measures of the
    joined sources are coalesced to 0 (no activity there); colliding names get the source's tag."""
    seen: dict[str, int] = {}
    for sname in srcs:
        for c in spec.models[sname].cols:
            seen[c.name] = seen.get(c.name, 0) + 1
    tags, used = {}, set()
    for i, sname in enumerate(srcs):  # distinct tags, so renamed columns can never collide
        t = _src_tag(sname, e)
        tags[sname] = t if t not in used else f"{t}_{i + 1}"
        used.add(tags[sname])
    out_name = lambda sname, c: c if seen[c] == 1 or c in keys else f"{tags[sname]}_{c}"  # noqa: E731
    cur, cur_key = srcs[0], keys[0]
    for i, (b, bkey) in enumerate(zip(srcs[1:], keys[1:]), start=1):
        last = i == len(srcs) - 1
        target = name if last else f"{name}_base"
        acols = _cols(spec, cur)
        exprs = [E(c.name if cur != srcs[0] else out_name(cur, c.name), f"a.{c.name}", c.kind, c.role, [("a", c.name)])
                 for c in acols]
        sites = []
        for c in _cols(spec, b):
            if c.name == bkey:
                continue
            nm = out_name(b, c.name)
            if _role(c, "money", "count", "qty") and c.kind in ("int", "dec"):
                expr = f"coalesce(b.{c.name}, 0)"
                exprs.append(E(nm, expr, c.kind, c.role, [("b", c.name)], [
                    site("dropped_coalesce", expr, f"b.{c.name}", f"{nm} is NULL where {b} has no row")]))
            else:
                exprs.append(E(nm, f"b.{c.name}", c.kind, c.role, [("b", c.name)]))
        ints = [c.name for c in acols if c.kind == "int" and c.name != cur_key and c.role != "period"]
        if ints:
            sites.append(site("wrong_join_key", f"on a.{cur_key} = b.{bkey}", f"on a.{ints[0]} = b.{bkey}",
                              f"{b} joined on {ints[0]}"))
        spec.join(target, layer if last else "intermediate", (cur, "a"), (b, "b"), [(cur_key, bkey)], exprs,
                  how="left", sites=sites)
        cur = target
    return name


def _recipe_entity_360(spec, cfg, cur, anchor, rng):
    """A 360 view: one row per entity, joining several per-entity summaries from different branches."""
    srcs = rng.sample(_entity_sources(spec, cfg), min(rng.choice([2, 3]), len(_entity_sources(spec, cfg))))
    e = cfg.entity.removesuffix("_id")
    tags = list(dict.fromkeys(_src_tag(x, e) for x in srcs))
    mart = _pick_name(spec, rng, [(e, "360"), (e, "health_overview"), (e, "profile")], tags + ["_".join(tags[:2])])
    if not mart or (len(srcs) > 2 and f"{mart}_base" in spec.models):
        return None
    return _converge(spec, rng, mart, "marts", srcs, [cfg.entity] * len(srcs), e)


def _recipe_kpi_board(spec, cfg, cur, anchor, rng):
    """Monthly KPI board: several monthly series from different branches, side by side per month."""
    srcs = rng.sample(_month_sources(spec), min(rng.choice([2, 3]), len(_month_sources(spec))))
    tags = list(dict.fromkeys(_src_tag(x) for x in srcs))
    mart = _pick_name(spec, rng, [("monthly", "kpis"), ("monthly", "business_review"), ("kpi", "board_monthly")],
                      tags + ["_".join(tags[:2])])
    if not mart or (len(srcs) > 2 and f"{mart}_base" in spec.models):
        return None
    return _converge(spec, rng, mart, "marts", srcs, [spec.models[x].grain[0] for x in srcs])


RECIPES = {"trend": _recipe_trend, "cohort": _recipe_cohort, "funnel": _recipe_funnel, "mix": _recipe_mix,
           "unit_economics": _recipe_unit_economics, "entity_360": _recipe_entity_360, "kpi_board": _recipe_kpi_board}


def _uniq_col(cols: list[Col], base: str, alternatives: list[str] = ()) -> str:
    names = {c.name for c in cols}
    for cand in [base, *alternatives]:
        if cand not in names:
            return cand
    i = 2
    while f"{base}_{i}" in names:
        i += 1
    return f"{base}_{i}"
