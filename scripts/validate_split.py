"""Check a fixed split with no model involved: on every task, the reference fix must score 1.0 and a
no-op must score 0 on fault tasks (on a false alarm the right answer IS a no-op, so it must score 1.0).

  python scripts/validate_split.py --split test_v2 [--out outputs/validate]

Real dbt, run locally through grader v3 (lineagerl.grader.local), so run it on Linux (the Codespace).
Exits 1 if any task grades otherwise.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from lineagerl import real as REAL
from lineagerl.env.splits import manifest
from lineagerl.generator.task import Settings, generate_task
from lineagerl.grader import local as L

DBT = str(Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt"))

ap = argparse.ArgumentParser()
ap.add_argument("--split", required=True)
ap.add_argument("--out", default="outputs/validate")
ap.add_argument("--tasks", type=int, default=0, help="first N tasks only (0 = all)")
a = ap.parse_args()
out = Path(a.out).resolve() / a.split
tmp = out / "work"
rows, bad = [], 0
entries = REAL.manifest()["tasks"] if a.split == REAL.SPLIT else manifest(a.split)["tasks"]
for e in entries[: a.tasks or None]:
    t = REAL.make_task(e["id"]) if a.split == REAL.SPLIT else generate_task(e["task_seed"], Settings(**e["settings"]))
    fault = t["answer"]["verdict"] == "fault"
    L.gold(t, tmp / "ws")
    g = L.grade_workspace(t, tmp / "ws", tmp / "grade", DBT, log_dir=out / "logs")
    L.write_workspace(t, tmp / "ws")
    if fault:
        L.submit(tmp / "ws", "fault", t["answer"]["root_cause_model"], t["answer"]["faulty_columns"])
    else:
        L.submit(tmp / "ws", "no_fault")
    n = L.grade_workspace(t, tmp / "ws", tmp / "grade", DBT, log_dir=out / "logs")
    want_noop = 0.0 if fault else 1.0
    ok = g["success"] == 1.0 and n["success"] == want_noop
    bad += not ok
    s = e["settings"]
    rows.append(dict(id=t["id"], verdict=t["answer"]["verdict"], n_faults=s.get("n_faults", 1),
                     misleading=s.get("misleading", False), patches=len(t["answer"].get("patches") or [1]),
                     gold=g["success"], noop=n["success"], noop_first_failing=n["first_failing_check"], ok=ok,
                     grading_seconds=round(g["grading_seconds"] + n["grading_seconds"], 1)))
    print(f"{'OK ' if ok else 'BAD'} {t['id']} {t['answer']['verdict']} nf={rows[-1]['n_faults']} "
          f"mis={rows[-1]['misleading']} gold={g['success']} noop={n['success']} ({rows[-1]['grading_seconds']} s)",
          flush=True)
out.mkdir(parents=True, exist_ok=True)
(out / "results.json").write_text(json.dumps(rows, indent=1))
print(f"{len(rows)} tasks, {bad} not as expected; {time.strftime('%F %T')}")
sys.exit(1 if bad else 0)
