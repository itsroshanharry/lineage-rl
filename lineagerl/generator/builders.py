"""Builders: each adds one model to a ProjectSpec and derives its SQL, lineage and fault sites."""
from __future__ import annotations

from dataclasses import dataclass, field

from lineagerl.generator.ir import Col, Expr, FaultSite, Model, Seed, ref

IND = "    "


@dataclass
class SchemaTest:
    model: str
    column: str
    test: str  # not_null | unique | accepted_values | relationships
    values: list[str] | None = None
    to: tuple[str, str] | None = None  # relationships: (model, column)


@dataclass
class SingularTest:
    name: str
    sql: str
    description: str = ""


@dataclass
class ProjectSpec:
    name: str
    domain: str
    seeds: dict[str, Seed] = field(default_factory=dict)
    models: dict[str, Model] = field(default_factory=dict)  # insertion order is topological
    schema_tests: list[SchemaTest] = field(default_factory=list)
    singular_tests: list[SingularTest] = field(default_factory=list)
    core: set[str] = field(default_factory=set)  # the template's hand-written models (the rest is filler)

    # ------------------------------------------------------------------ helpers
    def _source(self, name: str) -> tuple[str, dict[str, Col]]:
        """(lineage parent id, columns by name) for a seed or a model."""
        if name in self.seeds:
            s = self.seeds[name]
            return f"seed.{name}", {c: Col(c, _kind(t)) for c, t in s.cols}
        m = self.models[name]
        return name, {c.name: c for c in m.cols}

    def _add(self, m: Model) -> Model:
        assert m.name not in self.models and m.name not in self.seeds, m.name
        for p in m.parents:
            assert p in self.models or p in self.seeds, (m.name, p)
        for s in m.sites:
            assert m.sql.count(s.old) == 1, (m.name, s.fault_type, s.old)
        assert len(set(m.colnames)) == len(m.colnames), (m.name, "duplicate output columns")
        self.models[m.name] = m
        return m

    def marts(self) -> list[str]:
        return [n for n, m in self.models.items() if m.layer == "marts"]

    def children(self) -> dict[str, list[str]]:
        ch: dict[str, list[str]] = {n: [] for n in self.models}
        for n, m in self.models.items():
            for p in m.parents:
                if p in ch:
                    ch[p].append(n)
        return ch

    # ------------------------------------------------------------------ builders
    def select(self, name: str, layer: str, source: str, exprs: list[Expr], where: str | None = None,
               where_sites: list[FaultSite] | None = None, description: str = "",
               extra_sites: list[FaultSite] | None = None) -> Model:
        """`select <exprs> from <source> [where ...]` (staging and derive models)."""
        pid, _ = self._source(source)
        cols = [Col(e.out, e.kind, e.role, [(pid, d) for d in e.deps]) for e in exprs]
        lines = ["select"] + [f"{IND}{e.select_item()}," for e in exprs]
        lines[-1] = lines[-1].rstrip(",")
        lines.append(f"from {ref(source)}")
        if where:
            lines.append(f"where {where}")
        sql = "\n".join(lines) + "\n"
        sites = [s for e in exprs for s in e.sites] + (where_sites or []) + (extra_sites or [])
        return self._add(Model(name, layer, sql, cols, [source], sites, description))

    def join(self, name: str, layer: str, left: tuple[str, str], right: tuple[str, str],
             on: list[tuple[str, str]], exprs: list[Expr], how: str = "inner",
             where: str | None = None, sites: list[FaultSite] | None = None, description: str = "",
             ctes: str = "", right_is_cte: bool = False, cte_parents: list[str] | None = None,
             cte_lineage: dict[str, list[tuple[str, str]]] | None = None) -> Model:
        """`select ... from left as a <how> join right as b on a.x = b.y`.

        Exprs reference `alias.col`; deps are (alias, col). A right side may be a CTE defined in
        `ctes` (aggregate-then-join); its columns' lineage is given by `cte_lineage`.
        """
        (lsrc, la), (rsrc, ra) = left, right
        lpid, _ = self._source(lsrc)
        alias_pid = {la: lpid}
        if right_is_cte:
            alias_pid[ra] = None
        else:
            alias_pid[ra] = self._source(rsrc)[0]
        cols = []
        for e in exprs:
            lin = []
            for a, c in e.deps:
                if alias_pid[a] is None:
                    lin.extend((cte_lineage or {})[c])
                else:
                    lin.append((alias_pid[a], c))
            cols.append(Col(e.out, e.kind, e.role, lin))
        lines = ([ctes.rstrip() ] if ctes else []) + ["select"] + [f"{IND}{e.select_item()}," for e in exprs]
        lines[-1] = lines[-1].rstrip(",")
        lines.append(f"from {ref(lsrc)} as {la}")
        rtxt = rsrc if right_is_cte else ref(rsrc)
        cond = " and ".join(f"{la}.{l} = {ra}.{r}" for l, r in on)
        lines.append(f"{how} join {rtxt} as {ra}")
        lines.append(f"{IND}on {cond}")
        if where:
            lines.append(f"where {where}")
        sql = "\n".join(lines) + "\n"
        parents = [lsrc] + ([] if right_is_cte else [rsrc]) + (cte_parents or [])
        all_sites = [s for e in exprs for s in e.sites] + (sites or [])
        return self._add(Model(name, layer, sql, cols, sorted(set(parents), key=parents.index), all_sites,
                               description))

    def union(self, name: str, layer: str, sources: list[str], cols: list[str], description: str = "") -> Model:
        first = self.models[sources[0]]
        out = []
        for c in cols:
            fc = first.col(c)
            out.append(Col(c, fc.kind, fc.role, [(s, c) for s in sources]))
        parts = [f"select {', '.join(cols)} from {ref(s)}" for s in sources]
        sql = "\nunion all\n".join(parts) + "\n"
        return self._add(Model(name, layer, sql, out, list(sources), [], description))

    def aggregate(self, name: str, layer: str, source: str, group_by: list[str], aggs: list[Expr],
                  where: str | None = None, sites: list[FaultSite] | None = None, description: str = "") -> Model:
        pid, src_cols = self._source(source)
        cols = [Col(g, src_cols[g].kind, src_cols[g].role, [(pid, g)]) for g in group_by]
        cols += [Col(e.out, e.kind, e.role, [(pid, d) for d in e.deps]) for e in aggs]
        lines = ["select"] + [f"{IND}{g}," for g in group_by] + [f"{IND}{e.select_item()}," for e in aggs]
        lines[-1] = lines[-1].rstrip(",")
        lines.append(f"from {ref(source)}")
        if where:
            lines.append(f"where {where}")
        if group_by:  # no group-by: one summary row
            lines.append(f"group by {', '.join(group_by)}")
        sql = "\n".join(lines) + "\n"
        all_sites = [s for e in aggs for s in e.sites] + (sites or [])
        return self._add(Model(name, layer, sql, cols, [source], all_sites, description, grain=list(group_by)))

    def dedup(self, name: str, layer: str, source: str, partition: list[str], order: str,
              sites: list[FaultSite] | None = None, description: str = "") -> Model:
        """Keep the latest row per key: row_number() over (partition by ... order by ...) = 1."""
        pid, src_cols = self._source(source)
        keep = list(src_cols)
        cols = [Col(c, src_cols[c].kind, src_cols[c].role, [(pid, c)]) for c in keep]
        sql = (
            "with ranked as (\n"
            f"{IND}select\n{IND}{IND}*,\n"
            f"{IND}{IND}row_number() over (partition by {', '.join(partition)} order by {order}) as rn\n"
            f"{IND}from {ref(source)}\n)\n"
            "select\n" + ",\n".join(f"{IND}{c}" for c in keep) + "\nfrom ranked\nwhere rn = 1\n"
        )
        return self._add(Model(name, layer, sql, cols, [source], sites or [], description))


def _kind(dbtype: str) -> str:
    t = dbtype.lower()
    if t.startswith(("int", "bigint")):
        return "int"
    if t.startswith("decimal"):
        return "dec"
    if t == "date":
        return "date"
    if t.startswith("timestamp"):
        return "ts"
    if t == "boolean":
        return "bool"
    return "str"


def E(out: str, sql: str | None = None, kind: str = "str", role: str = "", deps=None,
      sites: list[FaultSite] | None = None) -> Expr:
    """Shorthand. With sql omitted the column is passed through (deps = [out])."""
    if sql is None:
        sql = out
        deps = [out] if deps is None else deps
    return Expr(out, sql, kind, role, list(deps or []), list(sites or []))


def site(fault_type: str, old: str, new: str, note: str = "") -> FaultSite:
    return FaultSite(fault_type, old, new, note)
