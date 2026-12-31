"""Run the LineageRL GRPO training (kaggle/driver.py in train mode) on a Modal GPU.

  # 1. build the driver (the repo as a wheel, inlined) from a config
  python scripts/kaggle_push.py --config cloud/modal-train.json --no-push
  # 2. check that per-attempt isolation works in Modal's container runtime (CPU only, cents)
  LRL_DRIVER=outputs/kaggle/lineagerl-modal-train/driver.py modal run cloud/modal_train.py::isolation_check
  # 3. the run, detached so it survives this terminal; outputs and checkpoints land on the volume
  LRL_DRIVER=outputs/kaggle/lineagerl-modal-train/driver.py modal run --detach cloud/modal_train.py::train
  # results:  modal volume get lineagerl-runs results ./outputs/modal

Everything the run writes (training log, adapters, optimizer state, traces, eval results) goes to the
volume `lineagerl-runs`, so a stopped or timed-out run continues from its last step when started again
(the config sets resume). No secret is passed in: the model and packages are public downloads.
"""
from __future__ import annotations

import os
import subprocess

import modal

DRIVER = os.environ.get("LRL_DRIVER", "outputs/kaggle/lineagerl-modal-train/driver.py")
GPU = os.environ.get("LRL_GPU", "L40S")

app = modal.App("lineagerl-train")
vol = modal.Volume.from_name("lineagerl-runs", create_if_missing=True, version=2)
image = (
    modal.Image.debian_slim(python_version="3.12")
    # procps: pkill; util-linux: setpriv, unshare; passwd: useradd; build-essential: Triton compiles kernels
    .apt_install("procps", "util-linux", "passwd", "build-essential", "curl", "git")
    .add_local_file(DRIVER, "/root/lrl/driver.py")
)

ISOLATION_SCRIPT = r"""
set -u
echo "uid: $(id -u)"
useradd -M -d /tmp/lrlcheck-home -s /bin/bash lrlcheck && echo "useradd: ok" || echo "useradd: FAILED"
U=$(id -u lrlcheck 2>/dev/null); G=$(id -g lrlcheck 2>/dev/null)
setpriv --reuid=$U --regid=$G --clear-groups -- id -u > /tmp/sp 2>&1 && echo "setpriv: ok (runs as uid $(cat /tmp/sp))" || echo "setpriv: FAILED $(cat /tmp/sp)"
unshare -n true 2>/tmp/un && echo "unshare -n: ok (network can be cut)" || echo "unshare -n: FAILED $(cat /tmp/un)"
mkdir -p /tmp/rootonly && chmod 700 /tmp/rootonly && echo secret > /tmp/rootonly/key
setpriv --reuid=$U --regid=$G --clear-groups -- cat /tmp/rootonly/key >/dev/null 2>&1 && echo "root-only dir: READABLE (bad)" || echo "root-only dir: denied (good)"
setpriv --reuid=$U --regid=$G --clear-groups -- sh -c 'sleep 30 &' ; sleep 1
pkill -9 -u lrlcheck && echo "pkill -u: ok" || echo "pkill -u: nothing to kill or FAILED"
nproc; free -g | head -2
"""


@app.function(image=image, cpu=1.0, memory=1024, timeout=300)
def isolation_check() -> str:
    r = subprocess.run(["bash", "-c", ISOLATION_SCRIPT], capture_output=True, text=True)
    out = r.stdout + r.stderr
    print(out)
    return out


@app.function(image=image, gpu=GPU, cpu=8.0, memory=32768, timeout=86400, volumes={"/vol": vol})
def train() -> None:
    env = {**os.environ, "LRL_OUT": "/vol/results", "LRL_RUNS": "/vol/runs"}
    os.makedirs("/vol/results", exist_ok=True)
    log = open("/vol/results/driver.log", "a")
    p = subprocess.Popen(["python3", "/root/lrl/driver.py"], env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    for line in p.stdout:  # to Modal's logs and to the volume
        print(line, end="", flush=True)
        log.write(line)
        log.flush()
    rc = p.wait()
    vol.commit()
    if rc != 0:
        raise RuntimeError(f"driver exited {rc}; see /vol/results/driver.log")
