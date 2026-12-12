"""Grow (or prune) a template's core project to `n_models`, domain-agnostically.

Growth adds *analysis branches*: anchor model -> chain of derive steps (and optional dimension
join) -> a mart. Steps are drawn from generic patterns over column roles, and every pattern
carries its own fault sites, so faults can sit at any depth. Settings:
- fanout (0-3): how often a branch joins a dimension, and how often it starts from an existing
  branch's intermediate (shared intermediates) instead of a core anchor.
- n_suspects: how many harmless "touches" (re-casts) of money columns are spread over the
  branches. They look like plausible culprits for a money symptom but change nothing.
Every constant in generated SQL comes from domain lists the data always covers (D4).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from lineagerl.generator.builders import E, ProjectSpec, site
from lineagerl.generator.ir import Col, refs_in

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
    """Add analysis branches until the project has `n_models` models. Returns bookkeeping."""
    shared: list[tuple[str, Anchor]] = []  # branch intermediates other branches may start from
    suspects_left = n_suspects
    branch = 0
    info = {"branches": 0, "suspect_models": []}
    while len(spec.models) < n_models:
        branch += 1
        if shared and rng.random() < 0.15 * fanout:
            start, anchor = rng.choice(shared)
        else:
            anchor = rng.choice(cfg.anchors)
            start = anchor.model
        room = n_models - len(spec.models)
        steps = max(1, min(room - 1, rng.randint(1, 4)))
        cur = start
        money_touched = False
        for k in range(steps):
            name = _step_name(spec, anchor.topic, rng)
            cols = _cols(spec, cur)
            money = [c for c in cols if _role(c, "money")]
            dates = [c for c in cols if c.kind == "date"]
            pattern = rng.choice(["band", "flag", "filter", "net", "touch"])
            if suspects_left > 0 and money and not money_touched:
                pattern = "touch"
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
            elif money:  # touch: harmless re-cast of a money column (a "suspect")
                m = rng.choice(money)
                exprs = [E(c.name, f"cast({c.name} as decimal(18, 2))", c.kind, c.role, [c.name], [
                    site("truncating_cast", f"cast({c.name} as decimal(18, 2))",
                         f"cast(cast({c.name} as integer) as decimal(18, 2))", f"{c.name} rounded to whole units")])
                         if c.name == m.name else E(c.name, kind=c.kind, role=c.role) for c in cols]
                spec.select(name, "intermediate", cur, exprs)
                if suspects_left > 0:
                    suspects_left -= 1
                    info["suspect_models"].append(name)
                money_touched = True
            else:
                spec.select(name, "intermediate", cur, _passthrough(cols))
            cur = name
            if len(spec.models) >= n_models - 1:
                break
        # optional dimension join (fan-out)
        cols = _cols(spec, cur)
        names = {c.name for c in cols}
        dims = [d for d in anchor.dims if d.fk in names and d.model in spec.models
                and not set(d.attrs) & names]
        if dims and len(spec.models) < n_models - 1 and rng.random() < 0.3 * fanout:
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
            spec.join(name, "intermediate", (cur, "a"), (d.model, "d"), [(d.fk, d.pk)], exprs, how="left",
                      sites=sites)
            cur = name
        shared.append((cur, anchor))
        # mart
        cols = _cols(spec, cur)
        cats = [c.name for c in cols if _role(c, "cat") and c.kind in ("str", "bool")]
        measures = [c for c in cols if _role(c, "money", "qty")]
        if not cats or not measures or len(spec.models) >= n_models + 1:
            continue
        group = rng.sample(cats, min(len(cats), rng.choice([1, 1, 2])))
        aggs = [E(f"total_{c.name}", f"sum({c.name})", c.kind, c.role, [c.name]) for c in measures]
        aggs.append(E(f"n_{anchor.topic}", "count(*)", "int", "count", []))
        mart = f"{anchor.topic}_by_{'_'.join(group)}"
        if mart in spec.models:  # name it after the branch's last step instead of numbering it
            mart = f"{anchor.topic}_{cur.rsplit('_', 1)[-1]}_by_{'_'.join(group)}"
        spec.aggregate(_uniq(spec, mart), "marts", cur, group, aggs)
        info["branches"] += 1
    return info


def _uniq_col(cols: list[Col], base: str, alternatives: list[str] = ()) -> str:
    names = {c.name for c in cols}
    for cand in [base, *alternatives]:
        if cand not in names:
            return cand
    i = 2
    while f"{base}_{i}" in names:
        i += 1
    return f"{base}_{i}"
