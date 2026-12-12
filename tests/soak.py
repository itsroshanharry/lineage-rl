"""Grader soak test: grade known-correct and known-wrong fixes, expect zero wrong grades.

  python tests/soak.py --index data/phase1_exit_g23/index.jsonl --n 500 --out data/soak [--max-models 80]

For each of the first N fault tasks of the index (with at most --max-models models), two submissions
are graded with real dbt through grader v3's local path:
- correct: the reference fix and the right verdict. Must score success 1.0.
- wrong:   a known-wrong fix that forces a full build, rotating over three kinds:
    no_fix      the faulty model is only touched (a comment and a blank line);
    downstream  the right logic, applied in every child of the root cause instead of in it
                (no_fix when the root cause has no child);
    half_fix    only the first line of a multi-line patch is fixed (no_fix for one-line patches).
  Must earn no fix credit (checks 2-5).
Every grading attempt is logged in full under OUT/logs (never overwritten); results are appended to
OUT/results.jsonl, so an interrupted run resumes with --resume.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from lineagerl.generator.task import Settings, generate_task
from lineagerl.grader import local as L

DBT = str(Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt"))


def wrong_no_fix(task, ws):
    p = ws / "project" / task["answer"]["patch"]["path"]
    p.write_text("-- reviewed\n" + p.read_text() + "\n")


def wrong_downstream(task, ws):
    a = task["answer"]
    rc = a["root_cause_model"]
    fixed = (ws / "project" / a["patch"]["path"]).read_text().replace(a["patch"]["faulty_context"],
                                                                      a["patch"]["fixed_context"])
    n = 0
    for p in (ws / "project" / "models").rglob("*.sql"):
        s = p.read_text()
        new = re.sub(r"\{\{\s*ref\(\s*'" + rc + r"'\s*\)\s*\}\}", f"(\n{fixed}\n)", s)
        if new != s:
            p.write_text(new)
            n += 1
    if not n:  # a root cause with no child model (a mart): fall back to no_fix
        wrong_no_fix(task, ws)
        return "no_fix"
    return "downstream"


def wrong_half(task, ws):
    """Fix only part of a multi-line patch, or (single-line patch) fix it and break the line after."""
    a = task["answer"]
    p = ws / "project" / a["patch"]["path"]
    text = p.read_text()
    fl, xl = a["patch"]["faulty_context"].splitlines(), a["patch"]["fixed_context"].splitlines()
    if len(fl) == len(xl) and len(fl) > 1:
        half = "\n".join(xl[:1] + fl[1:])
        p.write_text(text.replace(a["patch"]["faulty_context"], half))
        return "half_fix"
    wrong_no_fix(task, ws)
    return "no_fix"


KINDS = [lambda t, w: (wrong_no_fix(t, w), "no_fix")[1], wrong_downstream, wrong_half]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default="data/phase1_exit_g23/index.jsonl")
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--max-models", type=int, default=80)
    ap.add_argument("--out", default="data/soak")
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    res_path = out / "results.jsonl"
    done = set()
    if a.resume and res_path.exists():
        done = {(r["task"], r["kind"]) for r in map(json.loads, open(res_path))}
    rows = [json.loads(line) for line in open(a.index)]
    picked = [r for r in rows if r["answer"]["verdict"] == "fault" and r["spec"]["n_models"] <= a.max_models][: a.n]
    print(f"{len(picked)} fault tasks picked (n_models <= {a.max_models})", flush=True)
    f = open(res_path, "a")
    bad = 0
    t_start = time.time()
    for i, r in enumerate(picked):
        task = generate_task(r["spec"]["task_seed"], Settings(**r["spec"]["settings"]))
        assert task["answer"]["original_digest"] == r["answer"]["original_digest"], r["id"]
        for kind in ("correct", "wrong"):
            if (task["id"], kind) in done:
                continue
            ws = out / "work" / "ws"
            L.write_workspace(task, ws)
            if kind == "correct":
                L.apply_patch(task, ws)
                sub_kind = "reference_fix"
            else:
                sub_kind = KINDS[i % len(KINDS)](task, ws)
            a_ = task["answer"]
            L.submit(ws, "fault", a_["root_cause_model"], a_["faulty_columns"])
            d = L.grade_workspace(task, ws, out / "work" / "grade", DBT, log_dir=out / "logs")
            fix_credit = d["reward"] - 0.3 * float(d["checks"]["1_root_cause"])
            ok = d["success"] == 1.0 if kind == "correct" else (d["success"] == 0.0 and fix_credit <= 1e-9)
            bad += not ok
            rec = dict(task=task["id"], kind=kind, sub_kind=sub_kind, ok=ok, success=d["success"],
                       reward=d["reward"], first_failing_check=d["first_failing_check"],
                       mismatched=d["mismatched_tables"], failing_tests=d["failing_tests"],
                       build_failed=d["build_failed"], n_models=r["spec"]["n_models"],
                       fault_type=a_["fault_type"], grading_seconds=d["grading_seconds"],
                       build_seconds=d["build_seconds"], at=time.time())
            f.write(json.dumps(rec) + "\n")
            f.flush()
            if not ok:
                print(f"WRONG GRADE {rec}", flush=True)
        if (i + 1) % 10 == 0:
            print(f"{i + 1}/{len(picked)} tasks, wrong grades so far: {bad}, {time.time() - t_start:.0f} s", flush=True)
    print(f"done: {len(picked)} tasks, wrong grades: {bad}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
