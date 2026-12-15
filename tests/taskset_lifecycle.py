"""Run the verifiers task's lifecycle hooks on this machine, without Docker, a model or a sandbox.

  python tests/taskset_lifecycle.py [--root DIR] [--real]   (Linux; verifiers does not import on Windows)

A fake runtime runs commands on the host. Each "sandbox" is a separate directory tree: the task's
absolute paths (/work, /opt/lrl, ...) are pointed into it. For each scenario:
  setup (agent's sandbox) -> the agent's actions, through the real `lrl` wrapper -> finalize
  -> setup + stage_verifier + grading + reward in a second, fresh tree (the isolated grader).
It also checks that grading a build in the agent's own tree is refused (the solver marker).
The pip install is skipped because the dev venv already has the pinned versions (the same check a
prebuilt image passes); the agent runs as the current user (no `agent_user` here).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import lineagerl.env.taskset as T
from lineagerl import real as REAL
from lineagerl.generator.task import Settings, generate_task

VENV = Path(sys.executable).parent.parent


class FakeRuntime:
    async def run(self, argv, env):
        r = subprocess.run(argv, env={**os.environ, **env}, capture_output=True, text=True)
        return SimpleNamespace(exit_code=r.returncode, stdout=r.stdout, stderr=r.stderr)

    async def read(self, path, max_bytes=1_000_000):
        with open(path, "rb") as f:
            return f.read(max_bytes)

    async def write(self, path, data):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)


def point_into(root: Path) -> None:
    """Point the task's sandbox paths into `root` (the venv stays the dev venv)."""
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    T.WORKDIR = str(root / "work")
    T.PROJECT = f"{T.WORKDIR}/project"
    T.SUBMISSION = f"{T.WORKDIR}/submission.json"
    T.LRL_DIR = str(root / "opt/lrl")
    T.VENV = str(VENV)
    T.PY, T.DBT = f"{VENV}/bin/python", f"{VENV}/bin/dbt"
    T.LRL_BIN = str(root / "bin/lrl")
    T.PRIVATE = str(root / "opt/lrl-private")
    T.GRADE_DIR = str(root / "opt/lrl-grade")
    T.SOLVER_MARKER = str(root / "opt/lrl-solver-sandbox")


def lrl(*args) -> str:
    r = subprocess.run([T.LRL_BIN, *args], cwd=T.PROJECT, capture_output=True, text=True)
    return r.stdout + r.stderr


def act_gold(task, a):
    if a["verdict"] == "fault":
        p = Path(T.PROJECT) / a["patch"]["path"]
        p.write_text(p.read_text().replace(a["patch"]["faulty_context"], a["patch"]["fixed_context"]))
        out = lrl("build")
        assert "error" not in out.lower().split("dbt run")[-1][:40], out
        lrl("submit", "--verdict", "fault", "--model", a["root_cause_model"], "--columns", ",".join(a["faulty_columns"]))
    else:
        lrl("submit", "--verdict", "no_fault")


def act_noop(task, a):
    pass


def act_scratch_in_project(task, a):
    act_gold(task, a)
    (Path(T.PROJECT) / "notes.md").write_text("scratch")


SCENARIOS = [("gold", act_gold, 1.0), ("noop", act_noop, 0.0), ("scratch_file", act_scratch_in_project, 0.0)]


async def run_one(t: dict, tools: str, root: Path, act, label: str) -> dict:
    data = T.make_task_data(t, tools=tools, agent_user=False)
    task = T.LineageTask(data, T.LineageTaskConfig())
    # the rollout state the submit tool shares with the task hooks (lineagerl/env/submit_tool.LineageState);
    # the agent here submits with `lrl submit`, which still counts in tool mode
    trace = SimpleNamespace(info={}, num_turns=4, stop_condition=None, is_truncated=False, nodes=[],
                            state=SimpleNamespace(model_names=[], submission=None, submit_calls=0))
    rt = FakeRuntime()
    point_into(root / "solver")
    await task.setup(trace, rt)
    assert Path(T.PROJECT, "dbt_project.yml").exists()
    help_ = lrl("--help")
    assert ("upstream" in help_) == (tools == "lineage"), help_
    act(task, data.answer)
    await task.finalize(trace, rt)
    solver_paths = (T.PROJECT, T.SOLVER_MARKER)
    # grading in the agent's own tree must be refused when a build is needed
    if trace.info["lrl_workspace"]["model_edits"] and not trace.info["lrl_workspace"]["violations"] \
            and data.answer["verdict"] == "fault":
        try:
            await task.stage_verifier(trace, rt)
            raise AssertionError("staging in the solver's tree was not refused")
        except RuntimeError as e:
            assert "fresh sandbox" in str(e)
    point_into(root / "grader")
    assert not Path(T.SOLVER_MARKER).exists() and Path(solver_paths[1]).exists()
    await task.setup(trace, rt)
    assert not Path(T.PROJECT).exists(), "the grading tree must not get the agent's project"
    await task.stage_verifier(trace, rt)
    metrics = await task.grading(trace, rt)
    reward = await task.reward(trace)
    g = trace.info["grade"]
    return dict(label=label, reward=reward, success=g["success"], first_failing=g["first_failing_check"],
                build_ran=g["build_ran"], fresh=trace.info.get("graded_in_fresh_sandbox"),
                violations=[v["kind"] for v in g["violations"]], grading_seconds=g["grading_seconds"],
                metrics=metrics, log_entries=len(trace.info["grading_log"]))


async def main_async(root: Path, real: bool = False) -> int:
    cases = [(REAL.make_task("shopify-r03"), "basic"), (REAL.make_task("quickbooks-fa01"), "lineage")] if real else [
        (generate_task(931, Settings(template="ecommerce", n_models=20, fault_type="unit_currency_mixup")), "basic"),
        (generate_task(932, Settings(template="saas_billing", n_models=20, fault_type="off_by_one_filter")), "lineage"),
        (generate_task(933, Settings(template="ad_spend", n_models=20, false_alarm=True)), "basic"),
    ]
    bad = 0
    for t, tools in cases:
        print(f"# {t['id']} {t['answer']['verdict']} {t['answer'].get('fault_type')} tools={tools}", flush=True)
        for label, act, want in SCENARIOS:
            if label == "scratch_file" and t["answer"]["verdict"] != "fault":
                continue
            r = await run_one(t, tools, root, act, label)
            ok = r["success"] == want
            bad += not ok
            print(f"  {'OK ' if ok else 'BAD'} {json.dumps(r, default=str)}", flush=True)
    print("LIFECYCLE", "PASS" if not bad else f"FAIL ({bad})")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/tmp/lrl-lifecycle")
    ap.add_argument("--real", action="store_true", help="two test_real tasks instead of generated ones")
    a = ap.parse_args()
    return asyncio.run(main_async(Path(a.root), a.real))


if __name__ == "__main__":
    sys.exit(main())
