"""A small GRPO run on one GPU (a free Colab T4): the model tries LineageRL tasks, the grader scores each
attempt, and a LoRA adapter is nudged towards the attempts that scored above their group's average.

  python -m lineagerl.train.grpo --model Qwen/Qwen3-4B-Instruct-2507 --steps 2 --tasks 2 --group 4 \
      --out /opt/lrl-runner/out/train-smoke

Each step:
1. vLLM serves the base model plus the latest adapter (if any). The model tries `--tasks` new `train`
   tasks (easy-tier settings by default), `--group` attempts each. Attempts run exactly as in
   lineagerl/train/local_agent.py (same prompt, tools, turn cap, isolation and grading), except that the
   conversation is kept as token ids: the prompt is rendered once with the model's chat template, the
   model's own sampled tokens are appended as they come, and tool results are appended in the template's
   format. So the tokens trained on are exactly the tokens the model produced.
2. Advantage of an attempt = its reward minus the mean reward of its group (no division by the
   standard deviation, no KL term). Groups where every attempt scored the same carry no signal and are
   skipped.
3. vLLM is stopped, and lineagerl/train/policy_update.py (run with the vLLM environment's Python, which
   has torch) does one optimizer step on the adapter: loss = -sum(advantage x w x log-prob of the model's
   own tokens) / number of those tokens, where w = min(p_trainer / p_vLLM, --is-cap) is a truncated
   importance weight (vLLM reports the log-prob of each token it sampled). Then vLLM restarts with the
   new adapter. With --keep-server (a GPU big enough for both), vLLM stays up and the new adapter is
   loaded into it instead.

On a 16 GB GPU the model cannot sit in memory twice, so generation and training take turns.
Numbers from this are a small-scale training signal, not evaluation results: evaluation stays with
local_agent.py (before/after, same harness as the Colab probe) and the hosted environment.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

from lineagerl.env import splits as SP
from lineagerl.env.taskset import PROJECT, LineageTaskConfig, LineageTaskset, LineageTasksetConfig
from lineagerl.train.local_agent import SYSTEM_PROMPT, TOOLS, Attempt, Machine, bound, one

TOOL_CALL = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)
SERVED = "policy"  # the adapter's name in vLLM


# ---------------------------------------------------------------------- token-level attempt
class TokenAttempt(Attempt):
    """local_agent's attempt with the conversation kept as token ids (vLLM /tokenize and /v1/completions)."""

    async def tokenize(self, messages: list[dict], gen_prompt: bool) -> list[int]:
        r = await self.a.http.post(f"{self.a.server}/tokenize", json={
            "model": self.a.served, "messages": messages, "tools": TOOLS, "add_generation_prompt": gen_prompt,
            "chat_template_kwargs": {"enable_thinking": self.a.think}})
        r.raise_for_status()
        return r.json()["tokens"]

    @staticmethod
    def parse(text: str) -> list[dict] | None:
        """Tool calls in the Hermes format Qwen3 uses; None if a block is not valid JSON (as vLLM's hermes
        parser, which then returns plain content, so the attempt ends)."""
        calls = []
        for i, raw in enumerate(TOOL_CALL.findall(text)):
            try:
                c = json.loads(raw)
            except json.JSONDecodeError:
                return None
            if not isinstance(c, dict) or "name" not in c:
                return None
            args = c.get("arguments", {})
            calls.append({"id": f"call_{i}", "name": str(c["name"]),
                          "arguments": args if isinstance(args, str) else json.dumps(args)})
        return calls

    async def chat(self) -> dict:
        a = self.a
        prompt = self.task.data.prompt.replace(PROJECT, str(self.project))
        msgs: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
        ids = await self.tokenize(msgs, True)
        mask = [0] * len(ids)
        old_lp = [0.0] * len(ids)  # vLLM's log-prob of each sampled token (0 where the model did not sample)
        info = {"turns_used": 0, "hit_turn_cap": False, "context_overflow": False, "finish_reasons": defaultdict(int),
                "prompt_tokens": 0, "completion_tokens": 0, "tool_calls": 0, "bad_tool_args": 0}
        for turn in range(a.max_turns):
            room = a.max_model_len - len(ids)
            if room < 64:
                info["context_overflow"] = True
                break
            r = await a.http.post(f"{a.server}/v1/completions", json={
                "model": a.served, "prompt": ids, "max_tokens": min(a.max_tokens, room), "temperature": a.temperature,
                "top_p": a.top_p, "top_k": a.top_k,  # explicit: vLLM otherwise takes the model's top-p 0.8 / top-k 20
                "return_token_ids": True, "skip_special_tokens": False, "logprobs": 1})
            r.raise_for_status()
            ch = r.json()["choices"][0]
            out = ch.get("token_ids")
            if out is None:
                raise RuntimeError("vLLM did not return token_ids (return_token_ids unsupported?)")
            info["turns_used"] = turn + 1
            info["finish_reasons"][ch.get("finish_reason") or "none"] += 1
            info["prompt_tokens"] += len(ids)
            info["completion_tokens"] += len(out)
            lps = (ch.get("logprobs") or {}).get("token_logprobs")
            if lps is None or len(lps) != len(out):
                raise RuntimeError("vLLM did not return one log-prob per sampled token")
            ids += out
            mask += [1] * len(out)
            old_lp += [float(x) if x is not None else 0.0 for x in lps]
            text = ch["text"].replace("<|im_end|>", "").replace("<|endoftext|>", "")
            calls = self.parse(text) if ch.get("finish_reason") == "stop" else None
            content = TOOL_CALL.sub("", text).strip()
            if not calls:
                msgs.append({"role": "assistant", "content": text})
                break
            amsg = {"role": "assistant", "content": content, "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in calls]}
            results = []
            for c in calls:
                info["tool_calls"] += 1
                results.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"],
                                "content": bound(await self.tool(c["name"], c["arguments"], info))})
            # The tokens the template puts after the assistant's <|im_end|>: diff two renders.
            before = await self.tokenize(msgs + [amsg], False)
            after = await self.tokenize(msgs + [amsg] + results, True)
            if after[:len(before)] != before or before[-2] != a.im_end:
                raise RuntimeError("chat template is not prefix-preserving here; cannot append tool results")
            if out[-1] != a.im_end:  # stopped on another stop token: close the turn as the template would
                ids.append(a.im_end)
                mask.append(0)
                old_lp.append(0.0)
            env = before[-1:] + after[len(before):]
            ids += env
            mask += [0] * len(env)
            old_lp += [0.0] * len(env)
            msgs += [amsg] + results
        else:
            info["hit_turn_cap"] = True
        info["finish_reasons"] = dict(info["finish_reasons"])
        info["messages"] = msgs
        info["tokens"] = {"ids": ids, "mask": mask, "old_lp": old_lp}
        return info


# ---------------------------------------------------------------------- vLLM and the trainer
class Server:
    def __init__(self, a: argparse.Namespace, out: Path):
        self.a, self.out, self.proc = a, out, None

    def start(self, adapter: Path | None, tag: str, name: str = SERVED) -> None:
        a = self.a
        cmd = [a.vllm_bin, "serve", a.model, "--port", str(a.port), "--dtype", "half",
               "--max-model-len", str(a.max_model_len), "--gpu-memory-utilization", str(a.gpu_util),
               "--enable-auto-tool-choice", "--tool-call-parser", "hermes", "--served-model-name", a.model,
               "--enable-lora", "--max-lora-rank", str(a.lora_r), "--max-loras", "1",
               # log-probs of the distribution actually sampled from (after temperature, top-p, top-k), so the
               # importance weights compare the trainer with what vLLM really did
               "--logprobs-mode", "processed_logprobs"]
        if adapter:
            cmd += ["--lora-modules", f"{name}={adapter}"]
        log = (self.out / f"vllm-{tag}.log").open("w")
        t0 = time.time()
        env = {**os.environ, "VLLM_ALLOW_RUNTIME_LORA_UPDATING": "True"}
        self.proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        while time.time() - t0 < 1800:
            if self.proc.poll() is not None:
                raise RuntimeError(f"vLLM exited ({self.proc.returncode}): " + Path(log.name).read_text()[-3000:])
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{a.port}/v1/models", timeout=5)
                print(f"vLLM up in {time.time() - t0:.0f} s ({tag})", flush=True)
                return
            except Exception:  # noqa: BLE001
                time.sleep(5)
        raise RuntimeError("vLLM did not start in 30 min")

    def swap_adapter(self, old: str | None, new: str, path: Path) -> None:
        """Load a new adapter into the running server (no restart), then drop the old one."""
        def post(route: str, body: dict) -> None:
            req = urllib.request.Request(f"http://127.0.0.1:{self.a.port}{route}", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=600).read()
        if old:
            post("/v1/unload_lora_adapter", {"lora_name": old})
        post("/v1/load_lora_adapter", {"lora_name": new, "lora_path": str(path)})

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            os.killpg(self.proc.pid, 15)
            try:
                self.proc.wait(90)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, 9)
                self.proc.wait()
        self.proc = None
        time.sleep(5)  # let the GPU memory go


def im_end_id(a: argparse.Namespace) -> int:
    body = json.dumps({"model": a.model, "prompt": "<|im_end|>", "add_special_tokens": False}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{a.port}/tokenize", data=body,
                                 headers={"Content-Type": "application/json"})
    toks = json.loads(urllib.request.urlopen(req, timeout=30).read())["tokens"]
    if len(toks) != 1:
        raise RuntimeError(f"<|im_end|> is not one token: {toks}")
    return toks[0]


# ---------------------------------------------------------------------- the run
async def rollouts(a, m: Machine, tasks: list, cfg: LineageTaskConfig) -> tuple[list[dict], list[dict]]:
    import httpx

    a.http = httpx.AsyncClient(timeout=1800)
    slots: asyncio.Queue[int] = asyncio.Queue()
    for i in range(a.concurrency):
        slots.put_nowait(i)
    grade_lock = asyncio.Semaphore(a.grade_concurrency)
    recs, errors = [], []

    async def job(task, k):
        slot = await slots.get()
        try:
            recs.append(await one(m, slot, task, a, None, k, grade_lock, cfg, attempt_cls=TokenAttempt))
        except Exception as e:  # noqa: BLE001 - infrastructure: recorded, never scored
            errors.append({"task": task.data.id, "attempt": k, "error": repr(e)[:3000]})
            print(f"ERROR {task.data.id} #{k}: {e!r}"[:2000], flush=True)
        finally:
            slots.put_nowait(slot)

    try:
        await asyncio.gather(*(job(t, k) for t in tasks for k in range(a.group)))
    finally:
        await a.http.aclose()
    return recs, errors


def advantages(recs: list[dict]) -> tuple[list[dict], dict]:
    groups = defaultdict(list)
    for r in recs:
        groups[r["traces"][0]["task"]["data"]["id"]].append(r["traces"][0])
    batch, live = [], 0
    for trs in groups.values():
        rs = [t["reward"] for t in trs]
        mean = statistics.fmean(rs)
        if max(rs) - min(rs) < 1e-9:
            continue
        live += 1
        for t, rw in zip(trs, rs):
            tok = t["info"]["tokens"]
            batch.append({"task": t["task"]["data"]["id"], "adv": rw - mean, "ids": tok["ids"], "mask": tok["mask"],
                          "old_lp": tok["old_lp"]})
    return batch, {"groups": len(groups), "groups_with_signal": live}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="Qwen/Qwen3-4B-Instruct-2507")
    ap.add_argument("--steps", type=int, default=2)
    ap.add_argument("--tasks", type=int, default=2, help="new train tasks per step")
    ap.add_argument("--group", type=int, default=4, help="attempts per task")
    ap.add_argument("--tier", default="easy", choices=list(SP.TIERS))
    ap.add_argument("--seed", type=int, default=1, help="train stream seed (0 is the hosted default)")
    ap.add_argument("--lr", type=float, default=1e-5)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--temperature", type=float, default=1.0)
    ap.add_argument("--top-p", type=float, default=1.0, help="1.0 and top-k -1: sample from the policy itself")
    ap.add_argument("--top-k", type=int, default=-1)
    ap.add_argument("--max-tokens", type=int, default=2048, help="per model call")
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--max-model-len", type=int, default=16384)
    ap.add_argument("--max-train-len", type=int, default=16384, help="longer attempts are left out of the update")
    ap.add_argument("--gpu-util", type=float, default=0.92)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--grade-concurrency", type=int, default=2)
    ap.add_argument("--bash-timeout", type=float, default=300)
    ap.add_argument("--work", default="/work/lrl")
    ap.add_argument("--grade-dir", default="/opt/lrl-runner/grade")
    ap.add_argument("--tools-python", default="/opt/lrl-tools/venv/bin/python")
    ap.add_argument("--dbt", default="/opt/lrl-tools/venv/bin/dbt")
    ap.add_argument("--lrl-path", default="/opt/lrl-tools/lrl.py")
    ap.add_argument("--vllm-bin", default="/opt/vllm/bin/vllm")
    ap.add_argument("--trainer-python", default="/opt/vllm/bin/python")
    ap.add_argument("--out", required=True)
    ap.add_argument("--resume", action="store_true", help="continue from the last saved adapter in --out")
    ap.add_argument("--keep-server", action="store_true",
                    help="keep vLLM running and hot-swap each new adapter (needs a GPU with room for vLLM and the "
                         "trainer together; set --gpu-util to vLLM's share, e.g. 0.45 on 48 GB)")
    ap.add_argument("--is-cap", type=float, default=2.0, help="truncated importance-sampling cap (trainer / vLLM)")
    a = ap.parse_args()
    a.think = False
    a.server = f"http://127.0.0.1:{a.port}"

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if os.geteuid() == 0:
        os.chmod(out, 0o700)  # holds answer keys and batches
    m = Machine(a)
    m.setup(a.concurrency)
    cfg = LineageTaskConfig()
    stream = LineageTaskset(LineageTasksetConfig(split="train", seed=a.seed, tools="basic", task=cfg,
                                                 **SP.TIERS[a.tier])).load()
    log_path = out / "train_log.jsonl"
    done = [json.loads(x) for x in log_path.open()] if a.resume and log_path.exists() else []
    start = len(done)
    adapter = next((Path(d["adapter"]) for d in reversed(done) if d.get("adapter")), None)  # last update
    for _ in range(start * a.tasks):  # skip the tasks earlier steps used: every step sees new tasks
        next(stream)
    # a resumed run keeps the first run's settings file and writes its own beside it
    (out / ("run.json" if start == 0 else f"run-r{start}.json")).write_text(json.dumps({"args": {k: v for k, v in vars(a).items() if k != "http"},
                                              "isolation": m.isolation, "resumed_at": start,
                                              "started": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1))
    trainer = Path(__file__).with_name("policy_update.py")
    server = Server(a, out)
    jl = (out / "traces.jsonl").open("a", encoding="utf-8")
    a.served = f"{SERVED}-r{start}" if adapter else a.model
    try:
        if a.keep_server:
            server.start(adapter, "kept", a.served)
            a.im_end = im_end_id(a)
        for step in range(start, a.steps):
            t0 = time.time()
            tasks = [next(stream) for _ in range(a.tasks)]
            if not a.keep_server:
                a.served = SERVED if adapter else a.model
                server.start(adapter, f"step{step}")
                a.im_end = im_end_id(a)
            recs, errors = asyncio.run(rollouts(a, m, tasks, cfg))
            if not a.keep_server:
                server.stop()
            t_roll = time.time() - t0
            batch, gstats = advantages(recs)
            long = [b for b in batch if len(b["ids"]) > a.max_train_len]
            batch = [b for b in batch if len(b["ids"]) <= a.max_train_len]
            for r in recs:
                tr = r["traces"][0]
                tr["info"].pop("tokens", None)
                tr["info"]["train_step"] = step
                jl.write(json.dumps(r) + "\n")
            jl.flush()
            upd = {"skipped": "no group with signal"}
            new_adapter = adapter
            if batch:
                bf = out / f"batch-{step}.jsonl"
                bf.write_text("".join(json.dumps(b) + "\n" for b in batch))
                new_adapter = out / f"adapter-{step}"
                cmd = [a.trainer_python, str(trainer), "--base", a.model, "--batch", str(bf), "--out", str(new_adapter),
                       "--lr", str(a.lr), "--lora-r", str(a.lora_r), "--lora-alpha", str(a.lora_alpha),
                       "--opt-state", str(out / "optimizer.pt"), "--is-cap", str(a.is_cap)] + (
                           ["--adapter", str(adapter)] if adapter else [])
                r = subprocess.run(cmd, capture_output=True, text=True)
                (out / f"trainer-{step}.log").write_text(r.stdout + r.stderr)
                if r.returncode != 0:
                    raise RuntimeError(f"trainer failed at step {step}: {(r.stdout + r.stderr)[-3000:]}")
                upd = json.loads(r.stdout.strip().splitlines()[-1])
                bf.unlink()  # token ids are large; the traces keep the conversations
                if a.keep_server:
                    name = f"{SERVED}-{step}"
                    server.swap_adapter(a.served if a.served != a.model else None, name, new_adapter)
                    a.served = name
            ms = [r["traces"][0] for r in recs]
            row = {"step": step, "tasks": [t.data.id for t in tasks], "attempts": len(recs), "errors": errors,
                   "reward": statistics.fmean(t["reward"] for t in ms) if ms else None,
                   "success": statistics.fmean(t["metrics"]["success"] for t in ms) if ms else None,
                   "root_cause": statistics.fmean(t["metrics"]["root_cause_correct"] for t in ms) if ms else None,
                   "turn_cap": statistics.fmean(t["metrics"]["hit_turn_cap"] for t in ms) if ms else None,
                   "overflow": statistics.fmean(t["metrics"]["context_overflow"] for t in ms) if ms else None,
                   **gstats, "trained_on": len(batch), "left_out_too_long": len(long), "update": upd,
                   "adapter": str(new_adapter) if new_adapter else None,
                   "seconds_rollout": round(t_roll), "seconds_total": round(time.time() - t0)}
            with log_path.open("a") as f:
                f.write(json.dumps(row) + "\n")
            print(json.dumps({k: v for k, v in row.items() if k != "tasks"}), flush=True)
            if errors:
                raise RuntimeError(f"{len(errors)} attempts errored at step {step}: infrastructure, stopping")
            adapter = new_adapter
    finally:
        server.stop()
        jl.close()
    if adapter:
        shutil.copytree(adapter, out / "adapter-final", dirs_exist_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
