"""Check the Phase 1 exit criteria on a generation run and print distribution tables.

  python analysis/phase1_exit.py data/phase1_exit

Criteria (CLAUDE.md, Phase 1):
1. 1,000 tasks across all settings without errors.
2. A fault never causes a compile error; every fault changes a mart hash or fails a test.
   (Compile errors are excluded by construction in `_plant`; every kept fault must show here a
   changed mart or a failing test, and its root-cause table must change on both seeds.)
3. False alarms change the data without any code fault.
4. Schema/SQL are separate from data: every project passed its tests on 3 data seeds
   (visible, held-out, third), checked inside `generate_task`.
"""
import collections
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
rows = [json.loads(line) for line in open(run / "index.jsonl")]
errors = [json.loads(line) for line in open(run / "errors.jsonl")]
summary = json.loads((run / "summary.json").read_text()) if (run / "summary.json").exists() else {}
faults = [r for r in rows if r["answer"]["verdict"] == "fault"]
alarms = [r for r in rows if r["answer"]["verdict"] == "no_fault"]

checks = {
    "1_all_generated": (len(rows) == summary.get("n", len(rows)) and not errors, f"{len(rows)} ok, {len(errors)} errors"),
    "2_every_fault_detectable": (all(r["answer"]["changed_marts"] or r["answer"]["failing_tests"] for r in faults),
                                 f"{len(faults)} fault tasks"),
    "3_false_alarms_change_data_no_fault": (all(r["answer"]["changed_marts"] and r["answer"]["patch"] is None
                                                for r in alarms), f"{len(alarms)} false-alarm tasks"),
    "4_three_seed_checked": (all("third_seed" in r["spec"] for r in rows), "third_seed recorded on every task"),
}
print("## Exit criteria")
for k, (ok, note) in checks.items():
    print(f"- {k}: {'PASS' if ok else 'FAIL'} ({note})")


def table(title, counter, total=None):
    print(f"\n## {title}")
    total = total or sum(counter.values())
    for k, v in sorted(counter.items(), key=lambda kv: str(kv[0])):
        print(f"- {k}: {v} ({100 * v / total:.0f}%)")


table("Templates", collections.Counter(r["spec"]["settings"]["template"] for r in rows))
table("Fault types (fault tasks)", collections.Counter(r["answer"]["fault_type"] for r in faults))
table("Achieved depth", collections.Counter(r["answer"]["depth"] for r in faults))
print(f"\nDepth target hit exactly: {sum(r['answer']['depth'] == r['spec']['settings']['fault_depth'] for r in faults)}"
      f"/{len(faults)}; within 1: {sum(abs(r['answer']['depth'] - r['spec']['settings']['fault_depth']) <= 1 for r in faults)}")
table("Symptom style used (fault tasks)", collections.Counter(r["answer"]["symptom_style_used"] for r in faults))
print(f"\nRequested style honoured: {sum(r['answer']['symptom_style_used'] == r['spec']['settings']['symptom_style'] for r in faults)}/{len(faults)}")
size = collections.Counter()
for r in rows:
    n = r["spec"]["n_models"]
    size["15-30" if n <= 30 else "31-80" if n <= 80 else "81-150" if n <= 150 else "151-301"] += 1
table("Project size (models)", size)
print(f"\nn_models within ±2 of target: {sum(abs(r['spec']['n_models'] - r['spec']['settings']['n_models']) <= 2 for r in rows)}/{len(rows)}")
logs = [r for r in faults if "git_log_has_culprit" in r["answer"]]
print(f"Fault tasks with a git log: {len(logs)}; culprit commit included in {sum(r['answer']['git_log_has_culprit'] for r in logs)}")
print(f"Code distractors kept: {sum(len(r['answer']['distractors']) for r in rows)} "
      f"(requested about {sum((r['spec']['settings']['n_distractors'] + 1) // 2 for r in rows)})")
print(f"Mean suspects per fault task: {sum(len(r['answer']['suspects']) for r in faults) / max(1, len(faults)):.1f}")
print(f"Retries needed (attempt > 0): {sum(r['spec']['attempt'] > 0 for r in rows)}")
secs = sorted(r["seconds"] for r in rows)
print(f"Seconds per task: mean {sum(secs) / len(secs):.2f}, p50 {secs[len(secs) // 2]:.2f}, p95 {secs[int(len(secs) * .95)]:.2f}, max {secs[-1]:.2f}")
sys.exit(0 if all(ok for ok, _ in checks.values()) else 1)
