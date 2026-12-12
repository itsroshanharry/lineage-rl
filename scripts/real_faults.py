"""Plant faults in a real dbt project and keep the ones that behave like LineageRL tasks (plan item R4).

    python scripts/real_faults.py PROJECT_DIR [--out data/real/<name>] [--max-sites 80] [--seed 0]

PROJECT_DIR is a dbt project on DuckDB that already builds offline (vendored packages listed as
`local:` packages, `dbt deps` done), with its source database at the path its profiles.yml names.
Only files under `models/` are mutated: vendored package models stay as the agent's read-only upstream.

For each candidate site (a line in a project model matched by a fault operator):
1. write the faulty line, `dbt run --select <model>+` (the model and everything downstream);
2. keep it only if it compiles, the model's own table changes, and at least one mart changes
   (a mart is a project model with no children);
3. derive the faulty columns from data (columns of the root-cause model whose values differ) and
   record which marts changed, the depth to the nearest changed mart and the timing.

Output: `candidates.json` (every site tried, with its outcome) and `faults.json` (the viable ones).
This is the free feasibility step: it does not yet make held-out data or full tasks.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lineagerl.grader.canon import column_value_hashes, table_hash  # noqa: E402

DBT = str(Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt"))
ENV = dict(os.environ, DO_NOT_TRACK="1", DBT_SEND_ANONYMOUS_USAGE_STATS="false")


# ---------------------------------------------------------------------- fault operators (one line each)
def _op(pattern: str, repl, flags=0):
    rx = re.compile(pattern, flags)

    def apply(line: str) -> str | None:
        out = rx.sub(repl, line, count=1)
        return out if out != line else None
    return apply


OPERATORS = {
    # count(distinct x) -> count(x): fan-out double counting
    "fanout_double_count": _op(r"count\(\s*distinct\s+", "count("),
    # coalesce(x, 0) -> x: dropped COALESCE
    "dropped_coalesce": _op(r"coalesce\(\s*([\w.]+)\s*,\s*0\s*\)", r"\1"),
    # >= -> > and <= -> <: off-by-one boundary
    "off_by_one_filter": _op(r"(?<![<>!])(>|<)=(?!=)", r"\1"),
    # case when C then A else B end -> case when C then B else A end (simple A, B)
    "reversed_case_branch": _op(r"(case\s+when\s+.+?\s+then\s+)([\w.']+)(\s+else\s+)([\w.']+)(\s+end)",
                                lambda m: f"{m[1]}{m[4]}{m[3]}{m[2]}{m[5]}", re.I),
    # sum(x) -> sum(cast(x as integer)): truncating cast
    "truncating_cast": _op(r"\bsum\(\s*([\w.]+)\s*\)", r"sum(cast(\1 as integer))"),
    # join on a.k = b.k and a.s = b.s -> drop the second predicate: wrong join key (partial key)
    "wrong_join_key": _op(r"(\bon\s+[\w.]+\s*=\s*[\w.]+)\s+and\s+[\w.]+\s*=\s*[\w.]+", r"\1"),
    # soft-delete filter with the wrong fallback: rows whose deleted flag is NULL are dropped
    "wrong_fallback_soft_delete": _op(r"coalesce\(\s*(_fivetran_deleted|is_deleted|_deleted)\s*,\s*false\s*\)",
                                      r"coalesce(\1, true)"),
    # a bare money/quantity column passed through a staging select gets truncated to an integer
    "truncating_cast_staging": _op(r"^(\s*)(\w*(?:amount|balance|price|rate|quantity|total)\w*)(\s*,?\s*)$",
                                   r"\1cast(\2 as integer) as \2\3"),
}
_JINJA = re.compile(r"\{\{.*?\}\}")


# ---------------------------------------------------------------------- dbt helpers
def dbt(project: Path, *args: str, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run([DBT, *args, "--profiles-dir", ".", "--no-use-colors"], cwd=project, env=ENV,
                          capture_output=True, text=True, timeout=timeout)


def db_path(project: Path) -> Path:
    prof = (project / "profiles.yml").read_text()
    m = re.search(r"path:\s*[\"']?([^\"'\n]+)", prof)
    return (project / m[1].strip()).resolve()


def manifest_graph(project: Path) -> tuple[dict[str, dict], dict[str, set[str]]]:
    """Project models (name -> {path, relation}) and model-level children, from dbt's manifest."""
    man = json.loads((project / "target" / "manifest.json").read_text())
    root = re.search(r"^name:\s*[\"']?([\w]+)", (project / "dbt_project.yml").read_text(), re.M)[1]
    nodes = {k: v for k, v in man["nodes"].items() if v["resource_type"] == "model"}
    models, children = {}, {}
    for k, v in nodes.items():
        name = v["name"]
        children.setdefault(name, set())
        if v["package_name"] == root:
            models[name] = {"path": v["original_file_path"], "relation": f'{v["schema"]}.{v.get("alias") or name}',
                            "materialized": v["config"].get("materialized")}
        for p in v["depends_on"]["nodes"]:
            if p in nodes:
                children.setdefault(nodes[p]["name"], set()).add(name)
    return models, children


def descendants(children: dict[str, set[str]], m: str) -> dict[str, int]:
    """Descendant -> distance (BFS), the model itself at 0."""
    dist, frontier = {m: 0}, [m]
    while frontier:
        nxt = []
        for x in frontier:
            for c in children.get(x, ()):
                if c not in dist:
                    dist[c] = dist[x] + 1
                    nxt.append(c)
        frontier = nxt
    return dist


def snapshot(project: Path, relations: dict[str, str]) -> dict[str, dict]:
    con = duckdb.connect(str(db_path(project)), read_only=True)
    out = {}
    for name, rel in relations.items():
        try:
            out[name] = {"hash": table_hash(con, rel), "cols": column_value_hashes(con, rel)}
        except duckdb.Error:
            out[name] = None
    con.close()
    return out


# ---------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--max-sites", type=int, default=80)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    src = a.project.resolve()
    out = (a.out or Path("data/real") / src.name).resolve()
    work = out / "work"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(src, work, symlinks=True, ignore=shutil.ignore_patterns("target", "logs"))
    # Every project model must leave a table to grade (the root-cause table is checked on its own), so
    # ephemeral project models become tables; views stay views (DuckDB can read them).
    proj_yml = work / "dbt_project.yml"
    proj_yml.write_text(re.sub(r"(\+materialized:\s*)ephemeral", r"\1table", proj_yml.read_text()))
    for f in (work / "models").rglob("*.sql"):
        t = f.read_text()
        if "ephemeral" in t:
            f.write_text(re.sub(r"(materialized\s*=\s*['\"])ephemeral", r"\1table", t))
    pristine_db = out / "pristine.duckdb"
    shutil.copy2(db_path(work), pristine_db)

    t0 = time.time()
    r = dbt(work, "run")
    if r.returncode:  # models that only compiled as ephemerals (inlined CTEs) go back to ephemeral
        failed = sorted(set(re.findall(r"in model (\w+) \((models/[^)]+\.sql)\)", r.stdout)))
        for name, rel in failed:
            f = work / rel
            f.write_text("{{ config(materialized='ephemeral') }}\n" + f.read_text())
        if failed:
            print(f"kept ephemeral (fail when materialised): {[n for n, _ in failed]}", flush=True)
            shutil.copy2(pristine_db, db_path(work))
            r = dbt(work, "run")
    if r.returncode:
        print(r.stdout[-3000:])
        print("clean build failed; disable the failing models first")
        return 1
    clean_secs = time.time() - t0
    models, children = manifest_graph(work)
    marts = {m for m in models if not (children.get(m, set()) & set(models))}
    relations = {m: v["relation"] for m, v in models.items()}
    clean = snapshot(work, relations)
    shutil.copy2(db_path(work), out / "clean.duckdb")
    print(f"clean build {clean_secs:.0f} s; {len(models)} project models, {len(marts)} marts", flush=True)

    sites = []
    for m, v in models.items():
        lines = (work / v["path"]).read_text().splitlines(keepends=True)
        for i, line in enumerate(lines):
            if line.lstrip().startswith(("--", "/*", "*")) or "{%" in line or line.count("{{") != line.count("}}"):
                continue
            for ft, op in OPERATORS.items():
                bad = op(line)
                # never touch Jinja: the expressions inside {{ }} must be unchanged
                if bad is not None and _JINJA.findall(bad) == _JINJA.findall(line):
                    sites.append(dict(model=m, path=v["path"], line=i, fault_type=ft, faulty=bad, original=line))
    rng = random.Random(a.seed)
    rng.shuffle(sites)
    by_type: dict[str, list] = {}
    for s in sites:
        by_type.setdefault(s["fault_type"], []).append(s)
    picked = []  # round-robin over fault types, so one common operator does not take every slot
    while len(picked) < a.max_sites and any(by_type.values()):
        for ft in list(by_type):
            if by_type[ft] and len(picked) < a.max_sites:
                picked.append(by_type[ft].pop())
    print(f"{len(sites)} candidate sites; trying {len(picked)}: "
          + ", ".join(f"{ft} {sum(p['fault_type'] == ft for p in picked)}" for ft in OPERATORS), flush=True)

    results = []
    for n, s in enumerate(picked, 1):
        f = work / s["path"]
        text = f.read_text()
        lines = text.splitlines(keepends=True)
        lines[s["line"]] = s["faulty"]
        f.write_text("".join(lines))
        shutil.copy2(out / "clean.duckdb", db_path(work))
        t1 = time.time()
        r = dbt(work, "run", "--select", f"{s['model']}+")
        secs = round(time.time() - t1, 1)
        down = descendants(children, s["model"])
        rec = {k: s[k] for k in ("model", "path", "line", "fault_type")}
        rec.update(faulty=s["faulty"].strip(), fixed=s["original"].strip(), seconds=secs)
        if r.returncode:
            rec["outcome"] = "compile_or_runtime_error"
        else:
            after = snapshot(work, {m: relations[m] for m in down if m in relations})
            changed = {m for m in after if after[m] is None or clean[m] is None or after[m]["hash"] != clean[m]["hash"]}
            if clean.get(s["model"]) is None or after.get(s["model"]) is None:
                rec["outcome"] = "root_table_unreadable"
            elif s["model"] not in changed:
                rec["outcome"] = "root_unchanged"
            elif not changed & marts:
                rec["outcome"] = "no_mart_changed"
            else:
                rc_before, rc_after = clean[s["model"]]["cols"], after[s["model"]]["cols"]
                rec.update(outcome="viable",
                           faulty_columns=sorted(c for c in rc_before if rc_after.get(c) != rc_before[c]),
                           changed_marts=sorted(changed & marts),
                           depth=min(down[m] for m in changed & marts),
                           n_changed_models=len(changed))
        results.append(rec)
        f.write_text(text)
        print(f"  [{n}/{len(picked)}] {rec['outcome']:26s} {s['fault_type']:20s} {s['model']}:{s['line'] + 1} "
              f"depth={rec.get('depth', '-')} ({secs} s)", flush=True)

    shutil.copy2(pristine_db, db_path(work))
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidates.json").write_text(json.dumps(results, indent=1))
    viable = [x for x in results if x["outcome"] == "viable"]
    (out / "faults.json").write_text(json.dumps(viable, indent=1))
    summary = {ft: {o: sum(1 for x in results if x["fault_type"] == ft and x["outcome"] == o)
                    for o in ("viable", "compile_or_runtime_error", "root_unchanged", "no_mart_changed",
                              "root_table_unreadable")}
               for ft in OPERATORS}
    (out / "summary.json").write_text(json.dumps({"project": src.name, "models": len(models), "marts": len(marts),
                                                  "clean_build_seconds": round(clean_secs, 1), "sites": len(sites),
                                                  "tried": len(results), "by_fault_type": summary}, indent=1))
    print(json.dumps(summary, indent=1))
    print(f"{len(viable)} viable of {len(results)} tried; depths "
          f"{sorted(x['depth'] for x in viable)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
