"""Regenerate every task of every fixed split and check it against its manifest's digest.

  python scripts/verify_manifests.py

Run on Linux before publishing: a manifest built on one machine must regenerate identically on the
grading platform. Exits 1 on any mismatch.
"""
import sys
import time

from lineagerl.env.splits import FIXED_SPLITS, manifest
from lineagerl.generator.task import GENERATOR_VERSION, Settings, generate_task

bad = 0
for split in FIXED_SPLITS:
    m, t0 = manifest(split), time.time()
    assert m["generator_version"] == GENERATOR_VERSION, (split, m["generator_version"])
    for e in m["tasks"]:
        t = generate_task(e["task_seed"], Settings(**e["settings"]))
        if t["answer"]["original_digest"] != e["digest"]:
            bad += 1
            print("MISMATCH", split, e["id"], flush=True)
    print(f"{split}: {len(m['tasks'])} tasks checked, {time.time() - t0:.0f} s", flush=True)
print("manifests", "OK" if not bad else f"{bad} MISMATCHES")
sys.exit(1 if bad else 0)
