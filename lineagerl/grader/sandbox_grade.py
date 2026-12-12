"""Build and hash dbt projects for grading. Runs inside the grading sandbox (and locally for the soak
test and the audits). Self-contained: stdlib + duckdb + `canon.py` (copied next to this file), and the
`dbt` binary.

  python sandbox_grade.py --dbt DBT --tables t1,t2 [--timeout S] PROJECT_DIR [PROJECT_DIR ...]

Each project directory is a complete dbt project written by the grader (its own seeds, tests and
config; only models/*.sql may come from the agent). The projects are built concurrently, each with
`dbt seed`, `dbt run`, `dbt test` (not `dbt build`, which skips models downstream of a failing
test). Prints one JSON object on stdout:

  {"projects": {DIR: {"seed_ok", "run_errors", "run_skipped", "run_ok", "failing_tests",
                      "test_errors", "hashes": {table: hash|null}, "timed_out", "parse_error",
                      "seconds", "log_tail"}}}

Exit codes: 0 when every project was graded, whatever the agent's SQL did (a model error, a failing
test or a parse error in the agent's SQL is a result, not a failure of the grader); 3 when the grader
itself could not grade (the grader's own seeds did not load, dbt is missing, dbt crashed without
reporting why). The caller raises on 3, so an infrastructure fault is never recorded as a score.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from canon import table_hash  # noqa: E402

# Messages dbt prints when the project's own SQL/Jinja is at fault (the agent's responsibility).
AGENT_ERRORS = ("Compilation Error", "Parsing Error", "Database Error", "Runtime Error", "Syntax Error",
                "dbt found two", "Found a cycle", "depends on a node named")


class GraderFault(Exception):
    pass


def run_dbt(dbt: str, proj: Path, args: list[str], timeout: int) -> tuple[int, str, list[dict], dict, bool]:
    env = dict(os.environ, DBT_PROFILES_DIR=str(proj), DO_NOT_TRACK="1", DBT_SEND_ANONYMOUS_USAGE_STATS="false")
    rr = proj / "target" / "run_results.json"
    rr.unlink(missing_ok=True)
    try:
        res = subprocess.run([dbt, *args, "--no-use-colors"], cwd=proj, env=env, capture_output=True, text=True,
                             timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return -1, out, [], {}, True
    results = json.loads(rr.read_text())["results"] if rr.exists() else []
    mf = proj / "target" / "manifest.json"
    nodes = json.loads(mf.read_text())["nodes"] if mf.exists() else {}
    return res.returncode, res.stdout + res.stderr, results, nodes, False


def test_name(node: dict) -> str:
    tm = node.get("test_metadata")
    if tm:
        return f"{tm['name']}_{node['attached_node'].split('.')[-1]}_{node['column_name']}"
    return node["name"]


def grade_project(dbt: str, proj: Path, tables: list[str], timeout: int) -> dict:
    t0 = time.time()
    out: dict = dict(seed_ok=False, run_errors=[], run_skipped=[], run_ok=0, failing_tests=[], test_errors=[],
                     hashes={t: None for t in tables}, timed_out=False, parse_error=False, log_tail="")
    code, log, results, _, to = run_dbt(dbt, proj, ["seed"], timeout)
    if to or not results or any(r["status"] != "success" for r in results):
        # Seeds are the grader's own files; if they fail to load, the grade is meaningless.
        # (An agent's broken Jinja elsewhere can stop dbt from parsing at all: that is the agent's fault.)
        if any(m in log for m in AGENT_ERRORS) and not to:
            out.update(parse_error=True, log_tail=log[-3000:], seconds=round(time.time() - t0, 1))
            return out
        raise GraderFault(f"dbt seed failed in {proj} (exit {code}, timed out {to}): {log[-2000:]}")
    out["seed_ok"] = True
    code, log, results, nodes, to = run_dbt(dbt, proj, ["run"], timeout)
    if to:
        out.update(timed_out=True, log_tail=log[-3000:])
    elif not results:
        if any(m in log for m in AGENT_ERRORS):
            out.update(parse_error=True, log_tail=log[-3000:], seconds=round(time.time() - t0, 1))
            return out
        raise GraderFault(f"dbt run reported no results in {proj} (exit {code}): {log[-2000:]}")
    for r in results:
        name = r["unique_id"].split(".")[-1]
        if r["status"] == "success":
            out["run_ok"] += 1
        elif r["status"] == "skipped":
            out["run_skipped"].append(name)
        else:
            out["run_errors"].append({"model": name, "message": (r.get("message") or "")[:500]})
    if not to:
        code, log, results, nodes, to = run_dbt(dbt, proj, ["test"], timeout)
        if to:
            out.update(timed_out=True, log_tail=log[-3000:])
        elif not results:
            if any(m in log for m in AGENT_ERRORS):
                out.update(parse_error=True, log_tail=log[-3000:])
            else:
                raise GraderFault(f"dbt test reported no results in {proj} (exit {code}): {log[-2000:]}")
        for r in results:
            node = nodes.get(r["unique_id"], {"name": r["unique_id"].split(".")[-1]})
            if r["status"] == "fail":
                out["failing_tests"].append(test_name(node))
            elif r["status"] != "pass":
                out["test_errors"].append({"test": test_name(node), "status": r["status"],
                                           "message": (r.get("message") or "")[:300]})
    db = next(iter(proj.glob("*.duckdb")), None)
    if db is not None:
        import duckdb

        con = duckdb.connect(str(db), read_only=True)
        present = {r[0] for r in con.execute(
            "select table_name from information_schema.tables where table_schema = 'main'").fetchall()}
        for t in tables:
            if t in present:
                out["hashes"][t] = table_hash(con, t)
        con.close()
    out["failing_tests"].sort()
    out["seconds"] = round(time.time() - t0, 1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbt", default="dbt")
    ap.add_argument("--tables", required=True)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("projects", nargs="+")
    a = ap.parse_args()
    tables = [t for t in a.tables.split(",") if t]
    try:
        with ThreadPoolExecutor(len(a.projects)) as pool:
            futs = {p: pool.submit(grade_project, a.dbt, Path(p).resolve(), tables, a.timeout) for p in a.projects}
            res = {p: f.result() for p, f in futs.items()}
    except (GraderFault, FileNotFoundError) as e:
        print(json.dumps({"grader_fault": str(e)[-3000:]}))
        return 3
    print(json.dumps({"projects": res}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
