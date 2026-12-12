"""End-to-end harness check with the scripted stand-in model (no inference cost).

  python scripts/e2e_scripted.py --harness bash --tools basic [--runtime docker] [--n 1] [--seed 7]

Builds the first N tasks of the train stream exactly as `LineageTaskset.load` will, writes their
answers for `scripts/scripted_model.py`, starts it, runs `vf-run lineage-rl` against it with the chosen
harness and runtime, and prints each trace's reward, grade and errors. The full path is exercised:
sandbox setup (dbt install, project, lrl), the harness's tool loop, finalize (workspace archive), and
isolated scoring in a fresh sandbox (grader-owned projects, dbt on both data seeds).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--harness", default="bash")
    ap.add_argument("--tools", default="basic")
    ap.add_argument("--runtime", default="docker")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--out", default="outputs/e2e")
    ap.add_argument("--mode", default="gold", choices=["gold", "nofix", "tamper"],
                    help="what the scripted model does; nofix and tamper must score success 0 and reward 0.3")
    ap.add_argument("--extra", nargs="*", default=[])
    ap.add_argument("--image", default="", help="sandbox image (e.g. the pre-baked lineagerl-sandbox image)")
    a = ap.parse_args()

    from lineagerl.env.taskset import LineageTaskset, LineageTasksetConfig, _generated

    if not a.image and a.runtime == "docker":
        a.image = "python:3.12-slim-bookworm"  # local Docker cannot pull the default prime/ image
    cfg = LineageTasksetConfig(seed=a.seed, tools=a.tools, n_models=[15, 20])
    ts = LineageTaskset(cfg)
    answers = []
    for i, task in zip(range(a.n), ts.load()):
        t = _generated(task.data.task_seed, json.dumps(task.data.settings, sort_keys=True))
        answers.append({"id": task.data.id, "symptom": t["symptom"], "answer": task.data.answer, "tools": a.tools,
                        "mode": a.mode})
        print(f"task {task.data.id}: {task.data.answer['verdict']} {task.data.answer.get('fault_type')} "
              f"rc={task.data.answer['root_cause_model']} models={task.data.meta['n_models']}", flush=True)
    out = ROOT / a.out / f"{a.harness}-{a.tools}-{a.runtime}-{a.mode}-{time.strftime('%Y%m%dT%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "answers.json").write_text(json.dumps(answers))
    server = subprocess.Popen([sys.executable, str(ROOT / "scripts/scripted_model.py"), "--answers",
                               str(out / "answers.json"), "--port", str(a.port), "--log", str(out / "model.log")])
    time.sleep(1.5)
    try:
        vf_run = str(Path(sys.executable).parent / "vf-run")
        cmd = [vf_run, "lineage-rl", "-n", str(a.n), "-r", "1", "-m", "scripted",
               "--client.base-url", f"http://127.0.0.1:{a.port}/v1", "--client.api-key-var", "SCRIPTED_KEY",
               "--env.taskset.seed", str(a.seed), "--env.taskset.tools", a.tools,
               "--env.taskset.n-models", "[15, 20]",
               "--env.agent.harness.id", a.harness, "--env.agent.runtime.type", a.runtime,
               "-o", str(out), *(["--env.taskset.image", a.image] if a.image else []), *a.extra]
        print("$", " ".join(cmd), flush=True)
        t0 = time.time()
        res = subprocess.run(cmd, env=dict(os.environ, SCRIPTED_KEY="scripted"), cwd=ROOT)
        print(f"vf-run exit {res.returncode} after {time.time() - t0:.0f} s", flush=True)
    finally:
        server.terminate()
    task_verdicts = {x["id"]: x["answer"]["verdict"] for x in answers}
    traces = list(out.rglob("traces.jsonl"))
    ok = res.returncode == 0 and bool(traces)
    for tp in traces:
        episodes = [json.loads(line) for line in open(tp)]
        ok = ok and all(not ep.get("errors") for ep in episodes)
        for tr in (t for ep in episodes for t in ep.get("traces", [])):  # one line per episode, traces inside
            info = tr.get("info", {})
            g = info.get("grade", {})
            print(json.dumps({"task": (tr.get("task") or {}).get("data", {}).get("id"), "reward": tr.get("reward"),
                              "metrics": tr.get("metrics"), "first_failing_check": g.get("first_failing_check"),
                              "graded_in_fresh_sandbox": info.get("graded_in_fresh_sandbox"),
                              "submission": info.get("submission"),
                              "edits": list((info.get("lrl_workspace") or {}).get("model_edits", {})),
                              "violations": (info.get("lrl_workspace") or {}).get("violations"),
                              "setup_seconds": info.get("setup_seconds"), "toolchain": info.get("toolchain"),
                              "evidence": info.get("evidence"), "errors": tr.get("errors"),
                              "stop_condition": tr.get("stop_condition"), "turns": info.get("turns_used"),
                              "graded_source": info.get("graded_source"), "timing": tr.get("timing")},
                             indent=1, default=str))
            fault = task_verdicts.get((tr.get("task") or {}).get("data", {}).get("id")) == "fault"
            # nofix on a false alarm is the right answer; otherwise only the root cause (0.3) is earned
            want = (1.0, 1.0) if a.mode == "gold" or (a.mode == "nofix" and not fault) else (0.0, 0.3)
            ok = ok and not tr.get("errors") and (g.get("success"), g.get("reward")) == want
    print("E2E", "PASS" if ok else "FAIL", out)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
