"""Grading time by project size: grade the reference fix with real dbt (both data seeds), K tasks per size.

  python analysis/grading_time.py --index data/phase1_exit_g23/index.jsonl --per-size 3 --out data/grading_time

Sizes are the generator's `n_models` setting. Each grade is the full local path the hosted grader runs
(workspace collection, grader-owned projects, one `dbt build` per seed, hashing). Results go to
OUT/results.jsonl and every attempt is logged under OUT/logs.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

from lineagerl.generator.task import Settings, generate_task
from lineagerl.grader import local as L

DBT = str(Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default="data/phase1_exit_g23/index.jsonl")
    ap.add_argument("--per-size", type=int, default=3)
    ap.add_argument("--out", default="data/grading_time")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    by_size: dict[int, list[dict]] = defaultdict(list)
    for r in map(json.loads, open(a.index)):
        if r["answer"]["verdict"] == "fault":
            by_size[r["spec"]["settings"]["n_models"]].append(r)
    res = open(out / "results.jsonl", "a")
    times: dict[int, list[float]] = defaultdict(list)
    for size in sorted(by_size):
        for r in by_size[size][: a.per_size]:
            task = generate_task(r["spec"]["task_seed"], Settings(**r["spec"]["settings"]))
            ws = out / "work" / "ws"
            L.gold(task, ws)
            t0 = time.time()
            d = L.grade_workspace(task, ws, out / "work" / "grade", DBT, log_dir=out / "logs")
            wall = time.time() - t0
            assert d["success"] == 1.0, (task["id"], d["first_failing_check"])
            times[size].append(wall)
            rec = dict(task=task["id"], size=size, n_models=r["spec"]["n_models"], wall_seconds=round(wall, 2),
                       build_seconds=d["build_seconds"], grading_seconds=d["grading_seconds"], at=time.time())
            res.write(json.dumps(rec) + "\n")
            res.flush()
            print(json.dumps(rec), flush=True)
    print("\n| n_models setting | tasks | median s | max s |\n|---|---|---|---|")
    for size, ts in sorted(times.items()):
        print(f"| {size} | {len(ts)} | {statistics.median(ts):.1f} | {max(ts):.1f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
