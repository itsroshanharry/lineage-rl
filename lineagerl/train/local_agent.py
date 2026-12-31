"""Run LineageRL attempts on one Linux machine, without sandboxes: for probes and training on a single
GPU box (Kaggle, Colab), where Prime sandboxes would cost money per attempt.

  python -m lineagerl.train.local_agent --split test_easy -n 10 -k 4 \
      --model Qwen/Qwen3-1.7B --base-url http://127.0.0.1:8000/v1 --out /opt/lrl-runner/out/probe

It mirrors the hosted environment (lineagerl/env/taskset.py with verifiers' `bash` harness) as closely
as one machine allows:
- the same tasks, prompt, tools (`bash`, `edit`, `submit`), system prompt, 20,000-byte tool-output
  bound, turn cap and stop rule (a reply without tool calls ends the attempt);
- the same grading: only edits to existing models/*.sql files are taken from the workspace, and they
  are built with the grader's own seeds, tests and config, on the visible and the held-out data seed.

Isolation is weaker than in the hosted environment, and every result records what it was
(`info.isolation`). When run as root:
- each concurrent slot's shell and `edit` tool run as their own unprivileged user (lrlagent0, ...),
  in a workspace only that user can write;
- the runner, its outputs (which hold answer keys) and the grader's build directory are root-only;
- every process of the slot's user is killed before its workspace is archived and graded;
- the network is cut with `unshare -n` when the kernel allows it (Kaggle may not); where it does not, the
  run records whether the whole machine is offline (Modal with `block_network`) or the network is open.
Not root: no user separation at all. Use the numbers for probes and training, never as evaluation
results; those come from the hosted environment.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import pwd
import shutil
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from lineagerl.env.submit_tool import check_submit
from lineagerl.env.taskset import (LRL, PROJECT, LineageTaskset, LineageTasksetConfig, LineageTaskConfig)
from lineagerl.generator.task import seed_files
from lineagerl.grader import evidence as EV
from lineagerl.grader import grade as G
from lineagerl.grader import local as L


def internet_reachable() -> bool:
    """Whether this machine can open a connection to the outside internet (two public DNS hosts)."""
    import socket
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 53), timeout=3).close()
            return True
        except OSError:
            pass
    return False

# verifiers' bash harness (verifiers/v1/harnesses/bash/harness.py and utils/core.py, 0.5.1)
SYSTEM_PROMPT = ("You are a coding agent. You have access to a bash tool for running shell commands. "
                 "You also have an edit tool for single-occurrence string replacement in a file.")
TOOL_OUTPUT_MAX_BYTES = 20_000
TOOLS = [
    {"type": "function", "function": {
        "name": "bash", "description": "Run a bash command and return its combined stdout and stderr.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string", "description": "The bash command to run."}}, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "edit", "description": "Replace a unique string in a file. old_str must appear exactly once in the file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "File path (relative to cwd or absolute)."},
            "old_str": {"type": "string", "description": "Exact string to find (must appear exactly once)."},
            "new_str": {"type": "string", "description": "Replacement string."}},
            "required": ["path", "old_str", "new_str"]}}},
    {"type": "function", "function": {
        "name": "submit",
        "description": ("Record your verdict. verdict is \"fault\" or \"no_fault\". For \"fault\", root_cause_model is "
                        "the model whose SQL you fixed and root_cause_columns are the columns of that model that were "
                        "wrong. For \"no_fault\", give neither. You may call it again; the last call counts."),
        "parameters": {"type": "object", "properties": {
            "verdict": {"type": "string"},
            "root_cause_model": {"type": "string", "default": ""},
            "root_cause_columns": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}],
                                   "default": None}},
            "required": ["verdict"]}}},
]

# The `edit` tool, run as the slot's user (verifiers' run_edit, same messages).
EDIT_SRC = r'''
import json, sys
from pathlib import Path
a = json.load(sys.stdin)
path, old, new = a.get("path"), a.get("old_str"), a.get("new_str")
def out(s): sys.stdout.write(s); sys.exit(0)
if not isinstance(path, str) or not path: out("error: 'path' is required")
if not isinstance(old, str) or not isinstance(new, str): out("error: 'old_str' and 'new_str' must be strings")
if not old: out("error: 'old_str' must be a non-empty string")
p = Path(path)
if not p.is_absolute(): p = Path.cwd() / p
if not p.exists(): out(f"error: {path} not found")
try: content = p.read_text()
except Exception as e: out(f"error: could not read {path}: {e}")
n = content.count(old)
if n != 1: out(f"error: old_str must appear exactly once in {path} (found {n})")
try: p.write_text(content.replace(old, new, 1))
except Exception as e: out(f"error: could not write {path}: {e}")
out(f"Edited {path}")
'''


def bound(text: str) -> str:
    """verifiers' run_bash truncation: keep head and tail, say how much there was."""
    data = text.encode("utf-8", "replace")
    if len(data) <= TOOL_OUTPUT_MAX_BYTES:
        return text
    marker = f"\n[... bash output truncated; {len(data)} bytes total ...]\n"
    keep = (TOOL_OUTPUT_MAX_BYTES - len(marker.encode())) // 2
    return data[:keep].decode(errors="ignore") + marker + data[-keep:].decode(errors="ignore")


def pass_at_k(n: int, c: int, k: int) -> float:
    if n - c < k:
        return 1.0
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


# ---------------------------------------------------------------------- the machine
class Machine:
    """Paths, users and the command prefix that isolates a slot."""

    def __init__(self, a: argparse.Namespace):
        self.root = os.geteuid() == 0
        self.base = Path(a.work)
        self.tools_py, self.dbt = a.tools_python, a.dbt
        self.lrl_py = Path(a.lrl_path)
        self.grade_dir = Path(a.grade_dir)
        self.net_cut = False
        self.prefix_ok = False
        if self.root:
            self.net_cut = subprocess.run(["unshare", "-n", "true"], capture_output=True).returncode == 0
            self.prefix_ok = shutil.which("setpriv") is not None
        self.isolation = {
            "separate_user_per_slot": self.root,
            "network": ("cut (unshare -n)" if self.net_cut else
                        "blocked (no internet on the machine)" if not internet_reachable() else "open"),
            "runner_and_outputs_root_only": self.root,
            "grading": ("fresh " + ("root-only " if self.root else "") + "directory, grader's own "
                        "seeds/tests/config, models/*.sql edits only"),
        }

    def setup(self, slots: int) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        self.lrl_py.parent.mkdir(parents=True, exist_ok=True)
        self.lrl_py.write_bytes(LRL)
        if self.root:
            os.chmod(self.base, 0o755)
            os.chmod(self.lrl_py, 0o644)
            self.grade_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.grade_dir, 0o700)
            for i in range(slots):
                u = self.user(i)
                if subprocess.run(["id", "-u", u], capture_output=True).returncode != 0:
                    subprocess.run(["useradd", "-M", "-d", f"/tmp/{u}-home", "-s", "/bin/bash", u], check=True)
            # The slot users must reach the tools and the workspaces (every parent directory traversable).
            check = f"test -x {self.tools_py} && test -x {self.dbt} && test -r {self.lrl_py} && test -x {self.base}"
            r = subprocess.run(self.argv(0, ["sh", "-c", check]), capture_output=True, text=True, **self.popen_user(0))
            if r.returncode != 0:
                raise RuntimeError(f"user {self.user(0)} cannot reach the tools or {self.base} (check that every parent "
                                   f"directory is world-executable): {r.stderr[-500:]}")

    @staticmethod
    def user(i: int) -> str:
        return f"lrlagent{i}"

    def ids(self, i: int) -> tuple[int, int]:
        p = pwd.getpwnam(self.user(i))
        return p.pw_uid, p.pw_gid

    def argv(self, i: int, cmd: list[str]) -> list[str]:
        pre: list[str] = []
        if self.net_cut:
            pre += ["unshare", "-n", "--"]
        if self.root:
            uid, gid = self.ids(i)
            pre += ["setpriv", f"--reuid={uid}", f"--regid={gid}", "--clear-groups", "--"] if self.prefix_ok else []
        return pre + cmd

    def popen_user(self, i: int) -> dict:
        """Fallback when setpriv is missing: let Popen drop to the slot's user."""
        if self.root and not self.prefix_ok:
            uid, gid = self.ids(i)
            return {"user": uid, "group": gid, "extra_groups": []}
        return {}

    def kill_user(self, i: int) -> None:
        if self.root:
            subprocess.run(["pkill", "-9", "-u", self.user(i)], capture_output=True)
            time.sleep(0.2)


# ---------------------------------------------------------------------- one attempt
class Attempt:
    def __init__(self, m: Machine, slot: int, task, a: argparse.Namespace, client, attempt: int):
        self.m, self.slot, self.task, self.a, self.client, self.k = m, slot, task, a, client, attempt
        self.ws = m.base / f"s{slot}"
        self.project = self.ws / "project"
        self.home = Path(f"/tmp/{m.user(slot)}-home") if m.root else self.ws / "home"
        self.submission: dict | None = None
        self.submit_calls = 0

    def env(self) -> dict:
        return {"PATH": f"{self.ws}/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(self.home),
                "LRL_CONFIG": str(self.ws / "lrl-config.json"), "LANG": "C.UTF-8", "TMPDIR": "/tmp",
                "USER": self.m.user(self.slot), "PYTHONDONTWRITEBYTECODE": "1"}

    async def run(self, cmd: list[str], stdin: bytes | None = None, timeout: float = 300) -> tuple[int, str]:
        proc = await asyncio.create_subprocess_exec(
            *self.m.argv(self.slot, cmd), cwd=self.project, env=self.env(),
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True,
            **self.m.popen_user(self.slot))
        try:
            out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, 9)
            except ProcessLookupError:
                pass
            self.m.kill_user(self.slot)
            await proc.wait()
            return -9, f"error: command timed out after {int(timeout)} s"
        return proc.returncode or 0, (out + err).decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")

    def setup(self, gen: dict) -> None:
        self.m.kill_user(self.slot)
        shutil.rmtree(self.ws, ignore_errors=True)
        L.write_workspace(gen, self.ws)  # ws/project/...
        (self.ws / "bin").mkdir()
        lrl = self.ws / "bin" / "lrl"
        lrl.write_text(f"#!/bin/sh\nexec {self.m.tools_py} {self.m.lrl_py} \"$@\"\n")
        lrl.chmod(0o755)
        cache = self.ws / "cache"
        cache.mkdir()
        (self.ws / "lrl-config.json").write_text(json.dumps({
            "project": str(self.project), "tools": self.task.data.tools, "dbt": self.m.dbt,
            "submission": str(self.ws / "unused-submission.json"), "cache": str(cache)}))
        self.home.mkdir(parents=True, exist_ok=True)
        if self.m.root:
            os.chmod(self.ws, 0o755)
            uid, gid = self.m.ids(self.slot)
            for p in [self.project, cache, self.home, *self.project.rglob("*"), *self.home.rglob("*")]:
                os.lchown(p, uid, gid)
            for p in (self.project, cache, self.home):  # other slots' users may not read this one's work
                os.chmod(p, 0o700)

    async def chat(self) -> dict:
        prompt = self.task.data.prompt.replace(PROJECT, str(self.project))
        msgs: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
        info = {"turns_used": 0, "hit_turn_cap": False, "context_overflow": False, "finish_reasons": defaultdict(int),
                "prompt_tokens": 0, "completion_tokens": 0, "tool_calls": 0, "bad_tool_args": 0}
        extra = {"chat_template_kwargs": {"enable_thinking": self.a.think}}
        import openai  # the runner's own dependency (via verifiers)
        for turn in range(self.a.max_turns):
            try:
                r = await self.client.chat.completions.create(
                    model=self.a.model, messages=msgs, tools=TOOLS, temperature=self.a.temperature,
                    max_tokens=self.a.max_tokens, extra_body=extra)
            except openai.BadRequestError as e:
                if "context" in str(e).lower() or "too long" in str(e).lower():
                    info["context_overflow"] = True  # a budget limit, as in the hosted harness: ends the attempt
                    break
                raise
            info["turns_used"] = turn + 1
            ch = r.choices[0]
            info["finish_reasons"][ch.finish_reason or "none"] += 1
            if r.usage:
                info["prompt_tokens"] += r.usage.prompt_tokens or 0
                info["completion_tokens"] += r.usage.completion_tokens or 0
            msg = ch.message.model_dump(exclude_none=True)
            msgs.append(msg)
            calls = ch.message.tool_calls or []
            if not calls:
                break
            for call in calls:
                info["tool_calls"] += 1
                msgs.append({"role": "tool", "tool_call_id": call.id, "name": call.function.name,
                             "content": bound(await self.tool(call.function.name, call.function.arguments, info))})
        else:
            info["hit_turn_cap"] = True
        info["finish_reasons"] = dict(info["finish_reasons"])
        info["messages"] = msgs
        return info

    async def tool(self, name: str, raw: str, info: dict) -> str:
        try:
            args = json.loads(raw or "{}")
        except json.JSONDecodeError as e:
            info["bad_tool_args"] += 1
            return f"error: invalid JSON in tool arguments ({e}); resend the call with valid JSON"
        if not isinstance(args, dict):
            info["bad_tool_args"] += 1
            return f"error: tool arguments must be a JSON object, got {type(args).__name__}; resend as an object"
        if name == "bash":
            _, out = await self.run(["bash", "-c", str(args.get("command", ""))], timeout=self.a.bash_timeout)
            return out
        if name == "edit":
            _, out = await self.run([self.m.tools_py, "-c", EDIT_SRC], stdin=json.dumps(args).encode(), timeout=60)
            return out
        if name == "submit":
            self.submit_calls += 1
            names = sorted(p.stem for p in (self.project / "models").rglob("*.sql"))
            sub, message = check_submit(str(args.get("verdict", "")), str(args.get("root_cause_model") or ""),
                                        args.get("root_cause_columns"), names)
            if sub is not None:
                self.submission = sub
            return message
        return f"error: unknown tool {name!r}"


# ---------------------------------------------------------------------- the run
async def one(m: Machine, slot: int, task, a, client, k: int, grade_lock: asyncio.Semaphore, cfg: LineageTaskConfig,
              attempt_cls: type = None) -> dict:
    """One graded attempt. attempt_cls swaps the chat loop (lineagerl/train/grpo.py records token ids)."""
    t0 = time.time()
    gen = task.generated()
    at = (attempt_cls or Attempt)(m, slot, task, a, client, k)
    at.setup(gen)
    code, out = await at.run(["lrl", "build"], timeout=900)  # prebuild, as the hosted setup does
    if code != 0:
        raise RuntimeError(f"{task.data.id}: prebuild failed (an infrastructure fault, not a model failure): {out[-1500:]}")
    info = await at.chat()
    m.kill_user(slot)  # the agent has stopped: nothing of its user may run while its workspace is read
    name = L.project_name(gen["files"])
    data = L.archive(at.ws, name)
    ws = G.collect_workspace(None if len(data) > G.MAX_ARCHIVE_BYTES else data, gen["files"], name)
    if len(data) > G.MAX_ARCHIVE_BYTES:
        ws["violations"] = [{"kind": "workspace_too_large", "path": f"{len(data)} bytes"}]
    ws.pop("submission_raw", None)  # only the submit tool counts here (no `lrl submit` in this runner)
    sub = G.parse_submission(json.dumps(at.submission)) if at.submission else None
    answer = task.data.answer
    results = None
    if G.needs_build(answer, sub, ws):
        async with grade_lock:
            held = seed_files(task.data.settings["template"], answer["heldout_seed"])
            projects = G.grading_projects(gen["files"], held, ws["model_edits"])
            work = m.grade_dir / f"s{slot}"
            results = await asyncio.to_thread(L.run_sandbox_grade, projects, G.graded_tables(answer), work, m.dbt,
                                              cfg.grade_timeout)
            shutil.rmtree(work, ignore_errors=True)
    d = G.score(answer, sub, ws, results, cfg.grade_config())
    ev = EV.evidence(info["messages"], answer.get("witness_models") or [], bool(d["root_cause_correct"]))
    metrics = {"success": d["success"], "root_cause_correct": float(d["root_cause_correct"]),
               "column_f1": d["column_f1"], "diff_ratio": min(d["diff_ratio"], 99.0),
               "build_failed": float(d["build_failed"]), "edit_violations": float(len(d["violations"])),
               "submitted": float(d["submitted"]), "turns_used": float(info["turns_used"]),
               "hit_turn_cap": float(info["hit_turn_cap"]), "context_overflow": float(info["context_overflow"]),
               "evidence_recall": ev["evidence_recall"], "grounded_root_cause": float(ev["grounded_root_cause"])}
    msgs = info.pop("messages")
    return {"traces": [{
        "task": {"data": {"id": task.data.id, "answer": answer, "meta": task.data.meta, "settings": task.data.settings,
                          "tools": task.data.tools}},
        "metrics": metrics, "reward": d["reward"],
        "usage": {"prompt_tokens": info["prompt_tokens"], "completion_tokens": info["completion_tokens"]},
        "info": {**info, "attempt": k, "grade": d, "evidence": ev, "submission": sub,
                 "submission_source": "submit tool" if sub else "none", "submit_tool_calls": at.submit_calls,
                 "model_edits": ws["model_edits"], "isolation": m.isolation, "seconds": round(time.time() - t0, 1),
                 "model": a.model, "sampling": {"temperature": a.temperature, "max_tokens": a.max_tokens,
                                                "enable_thinking": a.think}},
        "messages": msgs}]}


def summarize(path: Path, k: int) -> dict:
    by: dict[str, list[dict]] = defaultdict(list)
    for line in path.open(encoding="utf-8"):
        tr = json.loads(line)["traces"][0]
        by[tr["task"]["data"]["id"]].append(tr)
    rows, ftype = [], defaultdict(list)
    for tid, trs in sorted(by.items()):
        n, c = len(trs), int(sum(t["metrics"]["success"] for t in trs))
        fault = trs[0]["task"]["data"]["answer"].get("verdict") == "fault"
        ft = trs[0]["task"]["data"]["answer"].get("fault_type") or "none (false alarm)"
        rows.append({"task": tid, "fault_type": ft, "fault": fault, "n": n, "solved": c,
                     "pass@1": c / n, f"pass@{k}": pass_at_k(n, c, min(k, n)),
                     "root_cause": statistics.fmean(t["metrics"]["root_cause_correct"] for t in trs),
                     "turns": statistics.fmean(t["metrics"]["turns_used"] for t in trs),
                     "turn_cap": statistics.fmean(t["metrics"]["hit_turn_cap"] for t in trs),
                     "overflow": statistics.fmean(t["metrics"]["context_overflow"] for t in trs),
                     "submitted": statistics.fmean(t["metrics"]["submitted"] for t in trs),
                     "first_failing": sorted({str(t["info"]["grade"].get("first_failing_check")) for t in trs})})
        ftype[ft].append(c / n)
    faults = [r for r in rows if r["fault"]]
    if not rows:
        return {"tasks": 0, "attempts": 0, "rows": []}
    out = {"tasks": len(rows), "attempts": sum(r["n"] for r in rows),
           "fault_tasks": len(faults),
           "pass@1": statistics.fmean(r["pass@1"] for r in faults) if faults else None,
           f"pass@{k}": statistics.fmean(r[f"pass@{k}"] for r in faults) if faults else None,
           "tasks_ever_solved": sum(r["solved"] > 0 for r in faults),
           "root_cause": statistics.fmean(r["root_cause"] for r in faults) if faults else None,
           "submitted": statistics.fmean(r["submitted"] for r in rows),
           "turn_cap": statistics.fmean(r["turn_cap"] for r in rows),
           "overflow": statistics.fmean(r["overflow"] for r in rows),
           "by_fault_type": {ft: statistics.fmean(v) for ft, v in sorted(ftype.items())},
           "rows": rows}
    return out


async def main_async(a: argparse.Namespace) -> None:
    from openai import AsyncOpenAI

    m = Machine(a)
    m.setup(a.concurrency)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if m.root:
        os.chmod(out, 0o700)
    cfg = LineageTaskConfig()
    ts = LineageTaskset(LineageTasksetConfig(split=a.split, seed=a.seed, tools=a.tools, task=cfg))
    tasks = [t for _, t in zip(range(a.n), ts.load())]
    (out / "run.json").write_text(json.dumps({
        "args": vars(a), "isolation": m.isolation, "tasks": [t.data.id for t in tasks],
        "started": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1))
    print(f"{len(tasks)} tasks x {a.k} attempts, isolation {m.isolation}", flush=True)
    client = AsyncOpenAI(base_url=a.base_url, api_key=os.environ.get("LOCAL_MODEL_KEY", "local"), timeout=1800,
                         max_retries=2)
    slots: asyncio.Queue[int] = asyncio.Queue()
    for i in range(a.concurrency):
        slots.put_nowait(i)
    grade_lock = asyncio.Semaphore(a.grade_concurrency)
    jl = (out / "traces.jsonl").open("a", encoding="utf-8")
    errors = []

    async def job(task, k):
        slot = await slots.get()
        try:
            rec = await one(m, slot, task, a, client, k, grade_lock, cfg)
            jl.write(json.dumps(rec) + "\n")
            jl.flush()
            tr = rec["traces"][0]
            print(f"{task.data.id} #{k}: success {tr['metrics']['success']:.0f} rc {tr['metrics']['root_cause_correct']:.0f} "
                  f"turns {tr['metrics']['turns_used']:.0f} cap {tr['metrics']['hit_turn_cap']:.0f} "
                  f"overflow {tr['metrics']['context_overflow']:.0f} fail {tr['info']['grade'].get('first_failing_check')} "
                  f"({tr['info']['seconds']} s)", flush=True)
        except Exception as e:  # noqa: BLE001 - recorded as an error, never as a score
            errors.append({"task": task.data.id, "attempt": k, "error": repr(e)[:3000]})
            print(f"ERROR {task.data.id} #{k}: {e!r}"[:3000], flush=True)
        finally:
            slots.put_nowait(slot)

    await asyncio.gather(*(job(t, k) for k in range(a.k) for t in tasks))
    jl.close()
    s = summarize(out / "traces.jsonl", a.k)
    s["errors"] = errors
    (out / "summary.json").write_text(json.dumps(s, indent=1))
    print(json.dumps({k: v for k, v in s.items() if k != "rows"}, indent=1), flush=True)
    if errors:
        print(f"{len(errors)} attempts errored (infrastructure, not scored)", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--split", default="test_easy")
    ap.add_argument("--seed", type=int, default=0, help="train split only")
    ap.add_argument("--tools", default="basic", choices=["basic", "lineage"])
    ap.add_argument("-n", type=int, default=10, help="tasks")
    ap.add_argument("-k", type=int, default=4, help="attempts per task")
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    ap.add_argument("--temperature", type=float, default=1.0)
    ap.add_argument("--max-tokens", type=int, default=2048, help="per model call")
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--think", action="store_true", help="enable_thinking for Qwen3-style chat templates")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--grade-concurrency", type=int, default=2)
    ap.add_argument("--bash-timeout", type=float, default=300)
    ap.add_argument("--work", default="/work/lrl")
    ap.add_argument("--grade-dir", default="/opt/lrl-runner/grade")
    ap.add_argument("--tools-python", default="/opt/lrl-tools/venv/bin/python")
    ap.add_argument("--dbt", default="/opt/lrl-tools/venv/bin/dbt")
    ap.add_argument("--lrl-path", default="/opt/lrl-tools/lrl.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--dump-answers", help="write the selected tasks' answers for scripts/scripted_model.py and exit")
    a = ap.parse_args()
    if a.dump_answers:
        ts = LineageTaskset(LineageTasksetConfig(split=a.split, seed=a.seed, tools=a.tools))
        rows = []
        for _, t in zip(range(a.n), ts.load()):
            rows.append({"id": t.data.id, "symptom": t.generated()["symptom"], "answer": t.data.answer,
                         "tools": a.tools, "mode": "gold"})
        Path(a.dump_answers).write_text(json.dumps(rows))
        return
    asyncio.run(main_async(a))


if __name__ == "__main__":
    sys.exit(main())
