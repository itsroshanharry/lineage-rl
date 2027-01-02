# LineageRL on a Kaggle GPU box: serve a small open model with vLLM and run LineageRL attempts on this
# machine with lineagerl/train/local_agent.py (no Prime sandboxes, so no per-attempt cost).
# Built and pushed by scripts/kaggle_push.py, which fills in the placeholders below. Private kernel.
import base64
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

CONFIG = json.loads(r'''__CONFIG_JSON__''')
WHEEL_NAME = "__WHEEL_NAME__"
WHEEL_B64 = "__WHEEL_B64__"
RUNNER_REQS = r'''__RUNNER_REQS__'''

T0 = time.time()
OUT = Path(os.environ.get("LRL_OUT", "/kaggle/working/results"))  # Colab: LRL_OUT=/root/lrl/results
RUNNER, TOOLS, VLLM = Path("/opt/lrl-runner"), Path("/opt/lrl-tools"), Path("/opt/vllm")
ENV = {**os.environ, "UV_PYTHON_INSTALL_DIR": "/opt/uv-python", "HF_HOME": "/opt/hf", "UV_LINK_MODE": "copy"}
# all: install, then run (Kaggle, Colab). setup: install and download the weights only (a Modal image build,
# which has internet). run: run only, on a machine with no internet at all (Modal `block_network`), so the
# agent cannot reach the internet either.
PHASE = os.environ.get("LRL_PHASE", "all")
if PHASE == "run":
    ENV.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", VLLM_NO_USAGE_STATS="1", DO_NOT_TRACK="1")


def log(*a):
    print(f"[{time.time() - T0:7.0f}s]", *a, flush=True)


def sh(cmd, check=True, env=None, **kw):
    log("$", cmd if isinstance(cmd, str) else " ".join(cmd))
    r = subprocess.run(cmd, shell=isinstance(cmd, str), env=env or ENV, **kw)
    if check and r.returncode != 0:
        raise SystemExit(f"command failed ({r.returncode}): {cmd}")
    return r


def setup():
    OUT.mkdir(parents=True, exist_ok=True)
    sh("nvidia-smi; id; nproc; free -g; df -h / /tmp | tail -2; python3 --version", check=False)
    # Fail fast and say why: Kaggle silently runs without GPU and internet on an account that is not
    # phone-verified, or when the weekly GPU quota is used up.
    problems = []
    if PHASE != "setup" and shutil.which("nvidia-smi") is None:
        problems.append("no GPU (enable_gpu ignored: phone verification or GPU quota)")
    try:
        urllib.request.urlopen("https://pypi.org/simple/uv/", timeout=15)
        online = None
    except Exception as e:  # noqa: BLE001
        online = e
    if PHASE == "run" and online is None:
        problems.append("the internet is reachable: the run phase must run with the network blocked")
    if PHASE != "run" and online is not None:
        problems.append(f"no internet ({online.__class__.__name__}: enable_internet ignored: phone verification)")
    log("phase:", PHASE, "| internet:", "reachable" if online is None else "blocked")
    if problems:
        raise SystemExit("PREFLIGHT FAILED: " + "; ".join(problems))
    try:  # this script's own folder holds the wheel (and so the task seeds): keep it from the agent users
        here = Path(__file__).resolve().parent
        if str(here) not in ("/", "/kaggle", "/kaggle/working", "/content"):
            os.chmod(here, 0o700)
    except Exception as e:  # noqa: BLE001
        log("could not lock the script folder:", e)
    if PHASE != "run":
        install()
    if PHASE != "setup":
        record_versions()


def install():
    sh([sys.executable, "-m", "pip", "install", "-q", "uv==" + CONFIG["uv_version"]])
    for d in (RUNNER, TOOLS):
        d.mkdir(parents=True, exist_ok=True)
    wheel = RUNNER / WHEEL_NAME
    wheel.write_bytes(base64.b64decode(WHEEL_B64))
    (RUNNER / "requirements.txt").write_text(RUNNER_REQS)
    with zipfile.ZipFile(wheel) as z:
        (TOOLS / "requirements.txt").write_bytes(z.read("lineagerl/harness/requirements-sandbox.txt"))
    os.chmod(RUNNER, 0o700)
    py = CONFIG["python"]
    # The agent's tools: dbt, duckdb, sqlglot (readable by the agent users).
    sh(f"uv venv -q --allow-existing --python {py} {TOOLS}/venv && uv pip install -q --python {TOOLS}/venv/bin/python "
       f"-r {TOOLS}/requirements.txt")
    # The runner: lineagerl + verifiers (root-only).
    sh(f"uv venv -q --allow-existing --python {py} {RUNNER}/venv && uv pip install -q --python {RUNNER}/venv/bin/python "
       f"-r {RUNNER}/requirements.txt && uv pip install -q --no-deps --python {RUNNER}/venv/bin/python {wheel}")
    # The model server.
    sh(f"uv venv -q --allow-existing --python {py} {VLLM} && uv pip install -q --python {VLLM}/bin/python {CONFIG['vllm_spec']}")
    sh(f"chmod -R a+rX {TOOLS} /opt/uv-python; mkdir -p /opt/hf; chmod 700 /opt/hf")
    t = CONFIG.get("train")
    if t:
        sh(f"uv pip install -q --python {VLLM}/bin/python {t.get('peft_spec', 'peft')}")
    if PHASE == "setup":  # the run phase has no internet: fetch every model's weights now (root-only /opt/hf)
        ids = {m["id"] for m in CONFIG.get("models", [])}
        if t:
            ids.add(t["args"].get("model", "Qwen/Qwen3-4B-Instruct-2507"))
        for mid in sorted(ids):
            sh([f"{VLLM}/bin/python", "-c", "import sys; from huggingface_hub import snapshot_download as d; "
                "print(d(sys.argv[1], ignore_patterns=['original/*']))", mid])


def record_versions():
    versions = sh(f"{VLLM}/bin/python -c 'import vllm, torch; print(vllm.__version__, torch.__version__)'",
                  capture_output=True, text=True, check=False)
    log("vllm, torch:", versions.stdout.strip(), versions.stderr[-500:])
    (OUT / "versions.txt").write_text(versions.stdout + sh(
        f"{TOOLS}/venv/bin/python -m pip --version; uv pip freeze --python {TOOLS}/venv/bin/python; "
        f"uv pip freeze --python {RUNNER}/venv/bin/python", capture_output=True, text=True, check=False).stdout)


def serve(model: dict):
    logf = (OUT / f"vllm-{model['tag']}.log").open("w")
    cmd = [f"{VLLM}/bin/vllm", "serve", model["id"], "--port", "8000", "--dtype", "half",
           "--max-model-len", str(model["max_model_len"]), "--tensor-parallel-size", str(CONFIG["tp"]),
           "--gpu-memory-utilization", "0.90", "--enable-auto-tool-choice", "--tool-call-parser",
           model.get("tool_parser", "hermes"), "--served-model-name", model["id"], *model.get("extra_args", [])]
    log("$", " ".join(cmd))
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, env=ENV, start_new_session=True)
    deadline = time.time() + 1800
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"vllm exited ({proc.returncode}); see {logf.name}:\n" + Path(logf.name).read_text()[-4000:])
        try:
            urllib.request.urlopen("http://127.0.0.1:8000/v1/models", timeout=5)
            log("vllm ready")
            return proc
        except Exception:  # noqa: BLE001
            time.sleep(10)
    proc.kill()
    raise RuntimeError("vllm did not start in 30 min:\n" + Path(logf.name).read_text()[-4000:])


def stop(proc):
    os.killpg(proc.pid, 15)
    try:
        proc.wait(60)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, 9)
    time.sleep(5)


def run(model: dict, job: dict):
    out = RUNNER / "out" / f"{model['tag']}-{job['name']}"
    cmd = [f"{RUNNER}/venv/bin/python", "-m", "lineagerl.train.local_agent", "--split", job["split"],
           "-n", str(job["n"]), "-k", str(job["k"]), "--model", model["id"], "--out", str(out),
           "--concurrency", str(job.get("concurrency", 8)), "--max-tokens", str(job.get("max_tokens", 2048)),
           "--max-turns", str(job.get("max_turns", 40)), "--temperature", str(job.get("temperature", 1.0)),
           "--tools", job.get("tools", "basic")] + (["--think"] if model.get("think") else [])
    log("$", " ".join(cmd))
    r = subprocess.run(cmd, env=ENV, timeout=job.get("timeout", 4 * 3600))
    dest = OUT / out.name
    shutil.copytree(out, dest, dirs_exist_ok=True)  # after the run: the outputs hold answer keys
    log(f"{out.name}: exit {r.returncode}")


def train(t: dict):
    """GRPO on this GPU (lineagerl/train/grpo.py), then optional evals of the base and the adapter."""
    v = sh(f"{VLLM}/bin/python -c 'import peft, transformers; print(peft.__version__, transformers.__version__)'",
           capture_output=True, text=True, check=False)
    log("peft, transformers:", v.stdout.strip(), v.stderr[-300:])
    (OUT / "versions-train.txt").write_text(v.stdout)
    out = Path(os.environ.get("LRL_RUNS", str(RUNNER / "out"))) / t["name"]  # Modal: a persistent volume
    cmd = [f"{RUNNER}/venv/bin/python", "-m", "lineagerl.train.grpo", "--out", str(out)] + [
        x for k, val in t["args"].items() for x in ((f"--{k}",) if val is True else (f"--{k}", str(val)))] + (
        ["--resume"] if t.get("resume") else [])
    if t.get("skip_train"):  # an eval-only session: the adapter was restored into `out` beforehand
        log("skip_train: evaluating the restored adapter")
        rc = 0
    else:
        log("$", " ".join(cmd))
        rc = subprocess.run(cmd, env=ENV, timeout=t.get("timeout", 10 * 3600)).returncode
        shutil.copytree(out, OUT / out.name, dirs_exist_ok=True, ignore=shutil.ignore_patterns("adapter-[0-9]*"))
        log(f"{out.name}: exit {rc}")
    adapter = out / "adapter-final"
    if rc != 0 or not t.get("evals"):
        return
    model = {"tag": t["name"] + "-eval", "id": t["args"].get("model", "Qwen/Qwen3-4B-Instruct-2507"),
             "max_model_len": t["args"].get("max-model-len", 16384),
             "extra_args": ["--enable-lora", "--max-lora-rank", str(t["args"].get("lora-r", 16))] + (
                 [] if "--lora-modules" in t.get("eval_extra_args", []) else ["--lora-modules", f"policy={adapter}"])
                 + t.get("eval_extra_args", [])}  # eval_extra_args may name several adapters itself
    proc = serve(model)
    try:
        for job in t["evals"]:
            run({**model, "id": job.get("served", model["id"]), "tag": job["tag"]}, job)
    finally:
        stop(proc)


def main():
    # Run from an empty folder of our own: Python puts the working folder first on the import path, so a
    # stray file there (an inspect.py left in /root/lrl once) would replace a standard module in every tool.
    os.makedirs("/opt/lrl-cwd", exist_ok=True)
    os.chdir("/opt/lrl-cwd")
    setup()
    if PHASE == "setup":
        log("setup done")
        return
    if CONFIG.get("train"):
        train(CONFIG["train"])
    for model in CONFIG.get("models", []):
        if time.time() - T0 > CONFIG["stop_after_s"]:
            log("time budget used up, skipping", model["tag"])
            continue
        try:
            proc = serve(model)
        except RuntimeError as e:
            log("SERVE FAILED", model["tag"], str(e)[-3000:])
            continue
        try:
            for job in CONFIG["jobs"]:
                run(model, job)
        finally:
            stop(proc)
    for s in sorted(OUT.glob("*/summary.json")):
        d = json.loads(s.read_text())
        log(s.parent.name, json.dumps({k: v for k, v in d.items() if k not in ("rows",)}))
    log("done")


main()
