"""Run the LineageRL GRPO training (kaggle/driver.py in train mode) on a Modal GPU.

  # 1. build the driver (the repo as a wheel, inlined) from a config
  python scripts/kaggle_push.py --config cloud/modal-train.json --no-push
  # 2. check per-attempt isolation, and that localhost still works with the network blocked (CPU only,
  #    cents; the first call also builds the training image: packages and weights, ~15 min of CPU)
  LRL_DRIVER=outputs/kaggle/lineagerl-modal-train/driver.py modal run cloud/modal_train.py::isolation_check
  LRL_DRIVER=outputs/kaggle/lineagerl-modal-train/driver.py modal run cloud/modal_train.py::offline_check
  # 3. the run, detached so it survives this terminal; outputs and checkpoints land on the volume
  LRL_DRIVER=outputs/kaggle/lineagerl-modal-train/driver.py modal run --detach cloud/modal_train.py::train
  # results:  modal volume get lineagerl-runs results ./outputs/modal

Everything the run writes (training log, adapters, optimizer state, traces, eval results) goes to the
volume `lineagerl-runs`, so a stopped or timed-out run continues from its last step when started again
(the config sets resume). No secret is passed in: the model and packages are public downloads.

The network: Modal's runtime (gVisor) does not allow `unshare -n`, so the runner cannot cut the network
for the agent's processes alone. Instead every package and the model weights are installed when the image
is built (the driver's setup phase, which has internet), and the training container runs with
`block_network=True`: nothing in it, the agent included, can reach the internet. vLLM, the trainer and the
agent's tools talk over localhost, and results go to the volume. The driver refuses to start the run phase
if the internet is reachable, and every trace records `network: blocked (no internet on the machine)`.
"""
from __future__ import annotations

import os
import subprocess

import modal

DRIVER = os.environ.get("LRL_DRIVER", "outputs/kaggle/lineagerl-modal-train/driver.py")
GPU = os.environ.get("LRL_GPU", "L40S")
CPU = float(os.environ.get("LRL_CPU", "8"))  # the agents' dbt builds and the grading run on the CPU

app = modal.App("lineagerl-train")
vol = modal.Volume.from_name("lineagerl-runs", create_if_missing=True, version=2)
base = (
    modal.Image.debian_slim(python_version="3.12")
    # procps: pkill; util-linux: setpriv, unshare; passwd: useradd; build-essential: Triton compiles kernels
    .apt_install("procps", "util-linux", "passwd", "build-essential", "curl", "git")
)
# The training image: the driver's setup phase installs the tools, the runner, vLLM and PEFT, and downloads
# the weights, all at build time. Rebuilt when driver.py changes (it carries the config and the wheel).
image = (
    base.add_local_file(DRIVER, "/root/lrl/driver.py", copy=True)
    .run_commands("LRL_PHASE=setup LRL_OUT=/tmp/lrl-setup python3 /root/lrl/driver.py")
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


OFFLINE_SCRIPT = r"""
set -u
python3 -m http.server 8765 --bind 127.0.0.1 >/dev/null 2>&1 &
sleep 2
curl -s -o /dev/null -w "localhost: HTTP %{http_code}\n" http://127.0.0.1:8765/ || echo "localhost: FAILED"
curl -s -m 10 -o /dev/null https://pypi.org/simple/ && echo "internet: REACHABLE (bad)" || echo "internet: blocked (good)"
python3 -c "import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)" 2>/dev/null && echo "dns host: REACHABLE (bad)" || echo "dns host: blocked (good)"
ls /opt/hf/hub 2>/dev/null | head -3; ls /opt | tr '\n' ' '; echo
"""


@app.function(image=base, cpu=1.0, memory=1024, timeout=300)
def isolation_check() -> str:
    r = subprocess.run(["bash", "-c", ISOLATION_SCRIPT], capture_output=True, text=True)
    out = r.stdout + r.stderr
    print(out)
    return out


@app.function(image=image, cpu=1.0, memory=1024, timeout=300, block_network=True)
def offline_check() -> str:
    """The training image with the network blocked: localhost works, the internet does not, weights are there."""
    r = subprocess.run(["bash", "-c", OFFLINE_SCRIPT], capture_output=True, text=True)
    out = r.stdout + r.stderr
    print(out)
    return out


@app.function(image=image, gpu=GPU, cpu=CPU, memory=int(4096 * CPU), timeout=86400, volumes={"/vol": vol},
              block_network=True)
def train() -> None:
    env = {**os.environ, "LRL_OUT": "/vol/results", "LRL_RUNS": "/vol/runs", "LRL_PHASE": "run"}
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
