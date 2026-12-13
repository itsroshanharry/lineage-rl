"""Build and push a private Kaggle kernel that runs LineageRL attempts on a Kaggle GPU (kaggle/driver.py).

  python scripts/kaggle_push.py --config kaggle/probe.json [--no-push]

The kernel carries this checkout as a wheel (base64 inside the script, so no Kaggle dataset is
needed) and the runner's pins from uv.lock. Results land in the kernel's output:
  kaggle kernels output itsroshanharry/<slug> -p outputs/kaggle/<slug>
Needs the Kaggle CLI, logged in. No Prime key or other secret goes into the kernel.
"""
from __future__ import annotations

import argparse
import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--no-push", action="store_true")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text())
    slug, owner = cfg["slug"], cfg["owner"]
    build = ROOT / "outputs" / "kaggle" / "build"
    shutil.rmtree(build, ignore_errors=True)
    subprocess.run(["uv", "build", "--wheel", "-o", str(build)], cwd=ROOT, check=True, capture_output=True)
    wheel = next(build.glob("*.whl"))
    reqs = subprocess.run(["uv", "export", "--no-dev", "--no-hashes", "--no-emit-project", "--frozen"], cwd=ROOT,
                          check=True, capture_output=True, text=True).stdout
    driver = (ROOT / "kaggle" / "driver.py").read_text(encoding="utf-8")
    run_cfg = {k: v for k, v in cfg.items() if k not in ("slug", "owner", "title", "timeout_s")}
    for key, val in (("__CONFIG_JSON__", json.dumps(run_cfg)), ("__WHEEL_NAME__", wheel.name),
                     ("__RUNNER_REQS__", reqs), ("__WHEEL_B64__", base64.b64encode(wheel.read_bytes()).decode())):
        assert driver.count(key) == 1, key
        driver = driver.replace(key, val)
    kdir = ROOT / "outputs" / "kaggle" / slug
    shutil.rmtree(kdir, ignore_errors=True)
    kdir.mkdir(parents=True)
    (kdir / "driver.py").write_text(driver, encoding="utf-8", newline="\n")
    (kdir / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{owner}/{slug}", "title": cfg.get("title", slug), "code_file": "driver.py", "language": "python",
        "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True,
        "dataset_sources": [], "competition_sources": [], "kernel_sources": [], "model_sources": []}, indent=1))
    print(f"kernel folder {kdir} ({len(driver) // 1024} KB, wheel {wheel.name})")
    if a.no_push:
        return 0
    return subprocess.run(["kaggle", "kernels", "push", "-p", str(kdir), "--accelerator", cfg.get("accelerator", "NvidiaTeslaT4"),
                           "-t", str(cfg.get("timeout_s", 12 * 3600))]).returncode


if __name__ == "__main__":
    sys.exit(main())
