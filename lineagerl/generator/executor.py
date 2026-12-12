"""In-process DuckDB executor and canonical table hashing.

Used at generation time instead of dbt (a dbt build costs seconds to minutes; this costs
milliseconds). It mirrors dbt-duckdb's semantics:
- seeds: `create table` with the declared column types, then
  `COPY t FROM 'file.csv' (FORMAT CSV, HEADER TRUE)` (dbt-duckdb's fast seed path);
- models: `create table <name> as (<rendered sql>)` in topological order;
- tests: a test fails when its query returns at least one row.
Parity with real dbt is checked by `tests/test_dbt_parity.py`.

The canonical hash ignores column order and the storage type of numbers (a fix that yields the
same values as decimal(18,2) instead of decimal(12,2) is still correct). Rows are sorted on their
canonical text, so the order never depends on how DuckDB sorts a type.
"""
from __future__ import annotations

import csv
import datetime as dt
import decimal
import hashlib
import io
import tempfile
from pathlib import Path

import duckdb

from lineagerl.generator.builders import ProjectSpec, SchemaTest
from lineagerl.generator.ir import render

HASH_VERSION = "h1"


# ---------------------------------------------------------------------- canonical values
def canon(v) -> str:
    if v is None:
        return "\\N"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, decimal.Decimal)):
        d = decimal.Decimal(v)
        if d == 0:
            return "0"
        s = format(d.normalize(), "f")
        return s
    if isinstance(v, float):
        if v != v:
            return "nan"
        return canon(decimal.Decimal(repr(round(v, 6))))
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    return "s:" + str(v)


def q(table: str) -> str:
    """Quote `name` or `schema.name`."""
    return ".".join(f'"{p}"' for p in table.split("."))


def table_hash(con: duckdb.DuckDBPyConnection, table: str) -> str:
    cols = [d[0] for d in con.execute(f"select * from {q(table)} limit 0").description]
    order = sorted(range(len(cols)), key=lambda i: cols[i].lower())
    rows = con.execute(f"select * from {q(table)}").fetchall()
    lines = sorted("\x1f".join(canon(r[i]) for i in order) for r in rows)
    h = hashlib.sha256()
    h.update(("\x1f".join(cols[i].lower() for i in order) + "\n").encode())
    for line in lines:
        h.update(line.encode())
        h.update(b"\n")
    return f"{HASH_VERSION}:{h.hexdigest()[:20]}"


def column_value_hashes(con: duckdb.DuckDBPyConnection, table: str) -> dict[str, str]:
    """Per-column hash of the sorted multiset of canonical values (to derive faulty columns)."""
    cols = [d[0] for d in con.execute(f"select * from {q(table)} limit 0").description]
    out = {}
    for c in cols:
        vals = sorted(canon(r[0]) for r in con.execute(f'select "{c}" from {q(table)}').fetchall())
        out[c] = hashlib.sha256("\n".join(vals).encode()).hexdigest()[:16]
    return out


# ---------------------------------------------------------------------- csv
def rows_to_csv(cols: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({c: ("" if r.get(c) is None else r[c]) for c in cols})
    return buf.getvalue()


# ---------------------------------------------------------------------- build
class BuildError(Exception):
    def __init__(self, model: str, err: Exception):
        super().__init__(f"{model}: {type(err).__name__}: {err}")
        self.model = model


def build(spec: ProjectSpec, seed_csv: dict[str, str], models: dict[str, str] | None = None,
          con: duckdb.DuckDBPyConnection | None = None) -> duckdb.DuckDBPyConnection:
    """Load seeds and build every model. `models` maps model name -> SQL (default: the spec's)."""
    con = con or duckdb.connect(":memory:")
    con.execute("set threads to 1")  # determinism over speed; tables are small
    with tempfile.TemporaryDirectory() as tmp:
        for name, seed in spec.seeds.items():
            cols = ", ".join(f'"{c}" {t}' for c, t in seed.cols)
            con.execute(f'create table "{name}" ({cols})')
            p = Path(tmp) / f"{name}.csv"
            p.write_text(seed_csv[name], encoding="utf-8", newline="")
            con.execute(f"COPY \"{name}\" FROM '{p.as_posix()}' (FORMAT CSV, HEADER TRUE, DELIMITER ',')")
    for name, m in spec.models.items():
        sql = (models or {}).get(name, m.sql)
        try:
            con.execute(f'create table "{name}" as (\n{render(sql)}\n)')
        except duckdb.Error as e:
            raise BuildError(name, e) from e
    return con


def build_variant(con: duckdb.DuckDBPyConnection, spec: ProjectSpec, overrides: dict[str, str],
                  schema: str = "v") -> dict[str, str]:
    """Rebuild the overridden models and all their descendants into `schema`, reading every other
    model from the clean build in `main`. Returns {model: relation} for every model, so hashes and
    tests can read the variant. Much cheaper than a full rebuild for large projects."""
    con.execute(f'drop schema if exists "{schema}" cascade')
    con.execute(f'create schema "{schema}"')
    affected: set[str] = set()
    for name, m in spec.models.items():
        if name in overrides or any(p in affected for p in m.parents):
            affected.add(name)
    rel = {n: (f"{schema}.{n}" if n in affected else n) for n in spec.models}
    rel.update({s: s for s in spec.seeds})
    for name in spec.models:
        if name not in affected:
            continue
        sql = overrides.get(name, spec.models[name].sql)
        try:
            con.execute(f"create table {q(rel[name])} as (\n{render(sql, lambda n: q(rel.get(n, n)))}\n)")
        except duckdb.Error as e:
            raise BuildError(name, e) from e
    return rel


def schema_test_sql(t: SchemaTest, rel: dict[str, str] | None = None) -> str:
    c = t.column
    R = lambda n: q((rel or {}).get(n, n))  # noqa: E731
    if t.test == "not_null":
        return f"select * from {R(t.model)} where {c} is null"
    if t.test == "unique":
        return f"select {c} from {R(t.model)} where {c} is not null group by {c} having count(*) > 1"
    if t.test == "accepted_values":
        vals = ", ".join("'" + v.replace("'", "''") + "'" for v in t.values or [])
        return f"select * from {R(t.model)} where {c} not in ({vals})"
    if t.test == "relationships":
        pm, pc = t.to
        return (f"select * from {R(t.model)} as child where child.{c} is not null and child.{c} not in "
                f"(select {pc} from {R(pm)} where {pc} is not null)")
    raise ValueError(t.test)


def test_id(t: SchemaTest) -> str:
    return f"{t.test}_{t.model}_{t.column}"


def run_tests(spec: ProjectSpec, con: duckdb.DuckDBPyConnection, rel: dict[str, str] | None = None) -> list[str]:
    """Names of failing tests (dbt naming for schema tests; file stem for singular tests)."""
    failing = []
    for t in spec.schema_tests:
        if con.execute(f"select count(*) from ({schema_test_sql(t, rel)})").fetchone()[0]:
            failing.append(test_id(t))
    for st in spec.singular_tests:
        if con.execute(f"select count(*) from ({render(st.sql, lambda n: q((rel or {}).get(n, n)))})").fetchone()[0]:
            failing.append(st.name)
    return sorted(failing)


def hashes(con: duckdb.DuckDBPyConnection, tables: list[str], rel: dict[str, str] | None = None) -> dict[str, str]:
    return {t: table_hash(con, (rel or {}).get(t, t)) for t in tables}


__all__ = ["build", "run_tests", "hashes", "table_hash", "column_value_hashes", "canon", "rows_to_csv",
           "BuildError", "HASH_VERSION", "build_variant", "q"]
