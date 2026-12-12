"""Make a held-out data seed for a real dbt project's DuckDB source database (plan item R4).

    python scripts/real_heldout.py SOURCE_DB OUT_DB --tables schema.table,... [--seed 1]

The generated templates draw a second data seed from scratch. A real project ships one database, so
the held-out copy is derived from it, keeping every table's schema and keys:
- **rows**: each table keeps a random 85% of its rows, chosen by a seeded hash of the row id
  (orphaned references are realistic, and are what left joins and coalesces are for);
- **measures**: every numeric column that is not a key (name not `id`, `*_id`, `*_key`, `*_number`
  or `*_index`) is scaled per row by a factor in [0.8, 1.25], rounded back to the column's type;
- **gaps**: 3% of the remaining measure values become NULL, so NULL handling is exercised on data
  the agent never saw.
A solution that hard-codes the visible tables therefore cannot match the held-out build. Keys, text,
dates and booleans are unchanged, so joins and filters still find their rows.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

import duckdb

KEY = re.compile(r"(^id$|_id$|_key$|_number$|_index$|^index$|^_fivetran)", re.I)
NUMERIC = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "DOUBLE", "FLOAT", "REAL", "DECIMAL")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source_db", type=Path)
    ap.add_argument("out_db", type=Path)
    ap.add_argument("--tables", required=True, help="comma-separated schema.table list (the project's sources)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--keep", type=float, default=0.85)
    ap.add_argument("--null-rate", type=float, default=0.03)
    a = ap.parse_args()
    shutil.copy2(a.source_db, a.out_db)
    con = duckdb.connect(str(a.out_db))
    con.execute(f"select setseed({(a.seed % 1000) / 1000.0})")
    for i, t in enumerate(x for x in a.tables.split(",") if x):
        schema, name = t.split(".", 1)
        q = f'"{schema}"."{name}"'
        cols = con.execute("select column_name, data_type from information_schema.columns "
                           "where table_schema = ? and table_name = ? order by ordinal_position", [schema, name]).fetchall()
        if not cols:
            print(f"skip {t}: not found")
            continue
        before = con.execute(f"select count(*) from {q}").fetchone()[0]
        # deterministic per-row sampling: hash of the row id with the seed (same source db -> same rows)
        con.execute(f"delete from {q} where (hash(rowid, '{a.seed}:{i}') % 10000) >= {int(a.keep * 10000)}")
        sets = []
        for c, ty in cols:
            if KEY.search(c) or not ty.upper().startswith(NUMERIC):
                continue
            f = f"(0.8 + 0.45 * ((hash(rowid, '{c}:f:{a.seed}') % 1000) / 1000.0))"
            g = f"((hash(rowid, '{c}:n:{a.seed}') % 10000) < {int(a.null_rate * 10000)})"
            sets.append(f'"{c}" = case when {g} then null else cast(round("{c}" * {f}, 2) as {ty}) end')
        if sets:
            con.execute(f"update {q} set {', '.join(sets)}")
        after = con.execute(f"select count(*) from {q}").fetchone()[0]
        print(f"{t}: {before} -> {after} rows, {len(sets)} measure columns perturbed")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
