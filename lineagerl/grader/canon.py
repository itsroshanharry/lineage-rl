"""Canonical table hashing, shared by the generator (reference hashes) and the grader (agent builds).

Self-contained on purpose (stdlib + duckdb only): the same file is copied into the grading sandbox,
so the reference and the graded hash can never come from two different implementations.

The hash ignores column order and the storage type of numbers (a fix that yields the same values
as decimal(18,2) instead of decimal(12,2) is still correct). Rows are sorted on their canonical
text, so the order never depends on how DuckDB sorts a type.
"""
from __future__ import annotations

import datetime as dt
import decimal
import hashlib

HASH_VERSION = "h1"


def canon(v) -> str:
    if v is None:
        return "\\N"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, decimal.Decimal)):
        d = decimal.Decimal(v)
        if d == 0:
            return "0"
        return format(d.normalize(), "f")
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


def table_hash(con, table: str) -> str:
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


def column_value_hashes(con, table: str) -> dict[str, str]:
    """Per-column hash of the sorted multiset of canonical values (to derive faulty columns)."""
    cols = [d[0] for d in con.execute(f"select * from {q(table)} limit 0").description]
    out = {}
    for c in cols:
        vals = sorted(canon(r[0]) for r in con.execute(f'select "{c}" from {q(table)}').fetchall())
        out[c] = hashlib.sha256("\n".join(vals).encode()).hexdigest()[:16]
    return out
