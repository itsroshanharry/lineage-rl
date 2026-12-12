"""The fast grading mode (one `dbt build`, tests at severity warn) must give exactly the results of the
reference mode (`dbt seed` + `dbt run` + `dbt test`).

  python tests/grader_modes.py [--out DIR]

Compares hashes, failing tests, build errors and skipped models for several submissions per task:
the reference fix, the unfixed fault (including faults that fail a dbt test), and a broken build.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from lineagerl.generator.task import Settings, generate_task, seed_files
from lineagerl.grader import grade as G
from lineagerl.grader import local as L

DBT = str(Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt"))
TASKS = [
    (911, Settings(template="ecommerce", n_models=20, fault_type="dedup_wrong_key", symptom_style="test_fail")),
    (912, Settings(template="saas_billing", n_models=20, fault_type="wrong_aggregation_grain", symptom_style="test_fail")),
    (913, Settings(template="ad_spend", n_models=30, fault_type="fanout_double_count", symptom_style="test_fail")),
    (914, Settings(template="ecommerce", n_models=50, fault_type="timezone_date_boundary")),
]
KEYS = ("hashes", "failing_tests", "run_errors", "run_skipped", "parse_error", "timed_out")


def variants(task, ws):
    a = task["answer"]
    yield "unfixed", {}
    L.write_workspace(task, ws)
    L.apply_patch(task, ws)
    p = a["patch"]["path"]
    yield "fixed", {p: (ws / "project" / p).read_text()}
    broken = task["files"][p].replace("select", "selec", 1)
    yield "broken", {p: broken}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/grader_modes")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    bad = 0
    times = {"build": [], "separate": []}
    for seed, s in TASKS:
        task = generate_task(seed, s)
        held = seed_files(s.template, task["spec"]["heldout_seed"])
        print(f"# {task['id']} {task['answer']['fault_type']} failing_tests={task['answer']['failing_tests']}", flush=True)
        for label, edits in variants(task, out / "ws"):
            projects = G.grading_projects(task["files"], held, edits)
            res = {}
            for mode in ("build", "separate"):
                t0 = time.time()
                res[mode] = L.run_sandbox_grade(projects, G.graded_tables(task["answer"]), out / mode, DBT, mode=mode)
                times[mode].append(time.time() - t0)
            same = all(res["build"][d][k] == res["separate"][d][k] if k != "run_errors" else
                       [e["model"] for e in res["build"][d][k]] == [e["model"] for e in res["separate"][d][k]]
                       for d in res["build"] for k in KEYS)
            bad += not same
            print(f"  {'SAME' if same else 'DIFF'} {label:8s} failing={res['build']['visible']['failing_tests']} "
                  f"errors={[e['model'] for e in res['build']['visible']['run_errors']]} "
                  f"skipped={len(res['build']['visible']['run_skipped'])} "
                  f"build {times['build'][-1]:.1f} s, separate {times['separate'][-1]:.1f} s", flush=True)
            if not same:
                for d in res["build"]:
                    for k in KEYS:
                        if res["build"][d][k] != res["separate"][d][k]:
                            print(f"    {d}.{k}: build={res['build'][d][k]} separate={res['separate'][d][k]}")
    mean = {m: sum(v) / len(v) for m, v in times.items()}
    print(f"\n{'OK' if not bad else 'MISMATCH'}: {bad} differing cases; mean seconds build {mean['build']:.1f}, "
          f"separate {mean['separate']:.1f}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
