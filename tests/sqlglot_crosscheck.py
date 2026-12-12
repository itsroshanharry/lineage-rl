"""Cross-check the generator's column lineage against sqlglot's, model by model.

  python tests/sqlglot_crosscheck.py [--n-models 80] [--seeds 1,2] [--out FILE]

For every column of every model, the generator's direct parents {(parent, column)} are compared with
the leaves sqlglot finds when it traces that column through the model's rendered SQL. Disagreements
are classified and logged (never silently dropped):
- literal: the column is a constant (sqlglot and the generator may both report no parent);
- star_count: count(*) has no column parent by definition;
- other: a real disagreement, listed in full.
"""
import argparse
import json
import random
from collections import Counter

import sqlglot
from sqlglot.lineage import lineage

from lineagerl.generator import executor as ex
from lineagerl.generator.domains import TEMPLATES
from lineagerl.generator.ir import render
from lineagerl.generator.task import Settings, _make_spec

ap = argparse.ArgumentParser()
ap.add_argument("--n-models", type=int, default=80)
ap.add_argument("--seeds", default="1,2")
ap.add_argument("--out", default=None)
a = ap.parse_args()

totals, rows = Counter(), []
for tname, tpl in TEMPLATES.items():
    for sseed in map(int, a.seeds.split(",")):
        spec, _ = _make_spec(tpl, Settings(template=tname, n_models=a.n_models, fanout=2, n_suspects=2),
                             random.Random(sseed))
        data = tpl.make_data(random.Random(7))
        con = ex.build(spec, {s.name: ex.rows_to_csv([c for c, _ in s.cols], data[s.name]) for s in tpl.SEEDS})
        schema = {}
        for t, c, ty in con.execute("select table_name, column_name, data_type from information_schema.columns "
                                    "where table_schema = 'main'").fetchall():
            schema.setdefault(t, {})[c] = ty
        for name, m in spec.models.items():
            sql = render(m.sql)
            for col in m.cols:
                want = {(p.removeprefix("seed."), c) for p, c in col.lineage}
                try:
                    node = lineage(col.name, sql, schema=schema, dialect="duckdb")
                    got = set()
                    for n in node.walk():
                        if not n.downstream:  # a leaf: a column read from a table
                            src = n.source
                            tbl = src.name if isinstance(src, sqlglot.exp.Table) else ""
                            if tbl:
                                got.add((tbl, n.name.split(".")[-1]))
                except Exception as e:  # noqa: BLE001 - logged as a disagreement
                    got, err = None, f"{type(e).__name__}: {str(e)[:120]}"
                else:
                    err = None
                if got == want:
                    totals["agree"] += 1
                    continue
                expr = next((ln for ln in sql.splitlines() if f" as {col.name}" in ln or ln.strip().rstrip(",") == col.name), "")
                if "count(*)" in expr:
                    kind = "star_count"
                elif not want and ("'" in expr):
                    kind = "literal"
                else:
                    kind = "other"
                totals[kind] += 1
                rows.append(dict(template=tname, seed=sseed, model=name, column=col.name, kind=kind,
                                 generator=sorted(want), sqlglot=sorted(got) if got is not None else None, error=err))
print(json.dumps(dict(totals), indent=1))
for r in rows:
    if r["kind"] == "other":
        print(r)
if a.out:
    with open(a.out, "w") as f:
        json.dump(dict(totals=totals, disagreements=rows), f, indent=1)
