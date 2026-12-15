"""Push the environment to the Prime Hub with only what the environment needs.

  python scripts/hub_push.py [--visibility PUBLIC]

`prime env push` uploads every folder that .gitignore does not exclude. The Hub copy should hold the
environment only: the `lineagerl` and `lineage_rl` packages, pyproject.toml and README.md. The audits,
analysis, tests, scripts and GPU drivers stay on GitHub. So this copies those files into
outputs/hub-stage (with .prime/, which names the Hub environment), pushes from there, and copies the
updated .prime/.env-metadata.json back. Needs the prime CLI, logged in; reads no key itself.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEEP_DIRS = ["lineagerl", "lineage_rl", ".prime"]
KEEP_FILES = ["pyproject.toml", "README.md"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--visibility", default="PUBLIC", choices=["PUBLIC", "PRIVATE"])
    a = ap.parse_args()
    stage = ROOT / "outputs" / "hub-stage"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    for d in KEEP_DIRS:
        shutil.copytree(ROOT / d, stage / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for f in KEEP_FILES:
        shutil.copy2(ROOT / f, stage / f)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    r = subprocess.run(["prime", "env", "push", "--path", str(stage), "--visibility", a.visibility, "--plain"],
                       env=env)
    if r.returncode == 0:
        shutil.copy2(stage / ".prime" / ".env-metadata.json", ROOT / ".prime" / ".env-metadata.json")
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
