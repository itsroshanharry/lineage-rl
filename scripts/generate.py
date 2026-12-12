"""Generate tasks over a settings grid and check the Phase 1 exit criteria.

  python scripts/generate.py --n 1000 --out data/phase1 [--seed0 0] [--templates ecommerce]

Writes one JSON per task to OUT/tasks/, a JSONL index (settings + answer summary, no files) to
OUT/index.jsonl, failures to OUT/errors.jsonl, and a summary to OUT/summary.json. Every task in the
grid is attempted; a task that cannot be generated is logged, never silently skipped.
"""
import argparse, collections, json, random, sys, time, traceback
from pathlib import Path

from lineagerl.generator.domains import TEMPLATES, TRAIN_TEMPLATES
from lineagerl.generator.task import FAULT_TYPES, SYMPTOM_STYLES, Settings, generate_task

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=100)
ap.add_argument("--out", default="data/phase1")
ap.add_argument("--seed0", type=int, default=0)
ap.add_argument("--templates", default=",".join(TRAIN_TEMPLATES))
ap.add_argument("--write-tasks", action="store_true", help="also write full task JSON files")
ap.add_argument("--resume", action="store_true", help="append to an interrupted run (same grid sequence)")
a = ap.parse_args()
out = Path(a.out); (out / "tasks").mkdir(parents=True, exist_ok=True)
templates = a.templates.split(",")
grid = random.Random(f"grid:{a.seed0}")
done = 0
if a.resume:
    done = sum(1 for _ in open(out / "index.jsonl")) + sum(1 for _ in open(out / "errors.jsonl"))
mode = "a" if a.resume else "w"
idx_f, err_f = open(out / "index.jsonl", mode), open(out / "errors.jsonl", mode)
stats = collections.Counter(); t_start = time.time(); times = []
for i in range(a.n):
    seed = a.seed0 + i
    fa = grid.random() < 0.10
    s = Settings(template=templates[i % len(templates)],
                 n_models=grid.choice([15, 20, 30, 50, 80, 120, 200, 300]),
                 fault_type=None if fa else FAULT_TYPES[i % len(FAULT_TYPES)],
                 fault_depth=grid.randint(1, 6), fanout=grid.randint(0, 3), n_distractors=grid.randint(0, 10),
                 n_suspects=grid.randint(0, 5), symptom_style=grid.choice(SYMPTOM_STYLES), false_alarm=fa)
    if i < done:  # already generated in the interrupted run; the grid draws above keep the sequence
        continue
    t0 = time.time()
    try:
        t = generate_task(seed, s)
    except Exception as e:
        stats["error"] += 1
        err_f.write(json.dumps(dict(seed=seed, settings=s.__dict__, error=repr(e)[:500],
                                    tb=traceback.format_exc()[-1500:])) + "\n"); err_f.flush()
        continue
    dt_ = time.time() - t0; times.append(dt_)
    ans = t["answer"]
    row = dict(id=t["id"], seconds=round(dt_, 2), spec={k: v for k, v in t["spec"].items()},
               answer={k: v for k, v in ans.items() if k not in ("lineage", "reference_hashes")}, symptom=t["symptom"])
    idx_f.write(json.dumps(row) + "\n"); idx_f.flush()
    if a.write_tasks:
        (out / "tasks" / f"{t['id']}.json").write_text(json.dumps(t))
    stats["ok"] += 1
    if (i + 1) % 50 == 0:
        print(f"{i+1}/{a.n} ok={stats['ok']} err={stats['error']} {time.time()-t_start:.0f}s", flush=True)
stats["ok"] += done if a.resume else 0
summary = dict(n=a.n, ok=sum(1 for _ in open(out / "index.jsonl")), errors=sum(1 for _ in open(out / "errors.jsonl")),
               resumed_at=done if a.resume else None, seconds=round(time.time() - t_start),
               mean_task_seconds=round(sum(times) / max(1, len(times)), 2), max_task_seconds=round(max(times or [0]), 2))
(out / "summary.json").write_text(json.dumps(summary, indent=1)); print(json.dumps(summary))
