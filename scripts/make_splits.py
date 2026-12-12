"""Build the fixed evaluation splits' manifests (lineagerl/env/manifests/<split>.json).

  python scripts/make_splits.py [--splits test_easy,test_medium,test_hard,test]

Candidates come from `lineagerl.env.splits.candidates` in a fixed order; one the generator cannot
build is recorded under "skipped" with its reason (never dropped silently). A manifest pins the
generator version and every task's digest: loading a split regenerates the tasks and refuses any
mismatch. Rebuild a manifest only on purpose, and log why in NOTES.md.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

from lineagerl.env.splits import FIXED_SPLITS, candidates
from lineagerl.grader.canon import HASH_VERSION
from lineagerl.generator.task import GENERATOR_VERSION, generate_task

ap = argparse.ArgumentParser()
ap.add_argument("--splits", default=",".join(FIXED_SPLITS))
a = ap.parse_args()
out_dir = Path(__file__).resolve().parents[1] / "lineagerl/env/manifests"
out_dir.mkdir(parents=True, exist_ok=True)
for split in a.splits.split(","):
    want, tasks, skipped, t0 = FIXED_SPLITS[split], [], [], time.time()
    for seed, s in candidates(split):
        if len(tasks) >= want:
            break
        try:
            t = generate_task(seed, s)
        except Exception as e:  # noqa: BLE001 - recorded in the manifest
            skipped.append(dict(task_seed=seed, settings=asdict(s), reason=str(e)[:300]))
            continue
        an = t["answer"]
        tasks.append(dict(id=t["id"], task_seed=seed, settings=asdict(s), digest=an["original_digest"],
                          verdict=an["verdict"], fault_type=an["fault_type"], root_cause_region=an.get("root_cause_region"),
                          n_models=t["spec"]["n_models"], depth=an["depth"], symptom_style=an["symptom_style_used"]))
        print(f"{split} {len(tasks)}/{want} {t['id']} {an['verdict']} {an['fault_type']} n={t['spec']['n_models']}",
              flush=True)
    m = dict(split=split, generator_version=GENERATOR_VERSION, hash_version=HASH_VERSION, n=len(tasks),
             built_seconds=round(time.time() - t0), tasks=tasks, skipped=skipped)
    (out_dir / f"{split}.json").write_text(json.dumps(m, indent=1) + "\n")
    print(f"{split}: {len(tasks)} tasks, {len(skipped)} skipped, {time.time() - t0:.0f} s", flush=True)
sys.exit(0)
