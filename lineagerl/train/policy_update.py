"""One GRPO optimizer step on a LoRA adapter, for lineagerl/train/grpo.py. Standalone: it runs with the
Python of the vLLM environment (torch, transformers; peft added), not the runner's.

  python policy_update.py --base Qwen/Qwen3-4B-Instruct-2507 --batch batch.jsonl --out adapter-3 \
      [--adapter adapter-2] --opt-state optimizer.pt

batch.jsonl rows: {"ids": [...], "mask": [0/1 per token, 1 = the model sampled it], "adv": float,
"old_lp": [vLLM's log-prob of each sampled token, 0 elsewhere]}.
Loss = -sum over rows of adv x sum(w x log-prob of the masked tokens) / total masked tokens, with
w = min(exp(log-prob - old_lp), --is-cap) treated as a constant: truncated importance sampling, which
corrects the small gap between vLLM's sampler (its kernels, top-p/top-k) and the trainer. One optimizer
step per batch, all from the current policy, so no PPO ratio clipping is needed; no KL term. Rows without
old_lp (older batches) get w = 1. The base is loaded in fp16 (a T4 has no bf16); the LoRA weights and Adam state are fp32, and a
gradient scaler guards fp16 underflow. Only the positions the model sampled get logits, in chunks, so a
long conversation does not need a full vocabulary-sized logits tensor. Prints one JSON line of stats.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import torch
from peft import LoraConfig, PeftModel, get_peft_model
from torch.utils.checkpoint import checkpoint
from transformers import AutoModelForCausalLM

TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def chunk_logp(lm_head, h: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
    logits = lm_head(h).float()
    return torch.log_softmax(logits, -1).gather(-1, targets[:, None]).squeeze(-1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--batch", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--adapter")
    ap.add_argument("--opt-state", required=True)
    ap.add_argument("--lr", type=float, default=1e-5)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--max-grad-norm", type=float, default=1.0)
    ap.add_argument("--chunk", type=int, default=512)
    ap.add_argument("--is-cap", type=float, default=2.0)
    a = ap.parse_args()
    t0 = time.time()
    rows = [json.loads(x) for x in Path(a.batch).read_text().splitlines() if x.strip()]

    model = AutoModelForCausalLM.from_pretrained(a.base, torch_dtype=torch.float16, device_map="cuda",
                                                 attn_implementation="sdpa",
                                                 use_kernels=False)  # transformers 5 fetches Hub kernels by default
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    if a.adapter:
        model = PeftModel.from_pretrained(model, a.adapter, is_trainable=True)
    else:
        model = get_peft_model(model, LoraConfig(r=a.lora_r, lora_alpha=a.lora_alpha, lora_dropout=0.0,
                                                 target_modules=TARGETS, task_type="CAUSAL_LM"))
    params = [p for p in model.parameters() if p.requires_grad]
    for p in params:
        p.data = p.data.float()
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.0)
    scaler = torch.amp.GradScaler("cuda")
    st = Path(a.opt_state)
    if a.adapter and st.exists():
        saved = torch.load(st, map_location="cuda")
        opt.load_state_dict(saved["opt"])
        scaler.load_state_dict(saved["scaler"])
    load_s = time.time() - t0

    inner = model.get_base_model().model  # the transformer body (LoRA layers injected)
    lm_head = model.get_base_model().lm_head
    total = sum(sum(r["mask"][1:]) for r in rows)
    model.train()
    opt.zero_grad(set_to_none=True)
    loss_sum, logp_sum, max_len = 0.0, 0.0, 0
    w_sum, w_capped, abs_diff = 0.0, 0, 0.0
    for r in rows:
        ids = torch.tensor(r["ids"], device="cuda")[None]
        mask = torch.tensor(r["mask"], device="cuda")
        max_len = max(max_len, ids.shape[1])
        pos = torch.nonzero(mask[1:]).squeeze(-1)  # predict ids[p+1] from hidden state p
        with torch.autocast("cuda", dtype=torch.float16):
            h = inner(input_ids=ids).last_hidden_state[0]
            lp = []
            for i in range(0, len(pos), a.chunk):
                p = pos[i:i + a.chunk]
                lp.append(checkpoint(chunk_logp, lm_head, h[p], ids[0, p + 1], use_reentrant=False))
            lp = torch.cat(lp)
        if r.get("old_lp"):
            old = torch.tensor(r["old_lp"], device="cuda", dtype=torch.float32)[pos + 1]
            diff = lp.detach() - old
            w = torch.exp(diff).clamp(max=a.is_cap)
            w_sum += w.sum().item()
            w_capped += int((torch.exp(diff) > a.is_cap).sum().item())
            abs_diff += diff.abs().sum().item()
        else:
            w = torch.ones_like(lp)
            w_sum += float(len(lp))
        loss = -(r["adv"] * (w * lp).sum()) / total
        scaler.scale(loss).backward()
        loss_sum += loss.item()
        logp_sum += lp.detach().sum().item()
        del h, lp, loss
    scaler.unscale_(opt)
    gnorm = torch.nn.utils.clip_grad_norm_(params, a.max_grad_norm).item()
    scaler.step(opt)
    scaler.update()
    model.save_pretrained(a.out)
    torch.save({"opt": opt.state_dict(), "scaler": scaler.state_dict()}, st)
    print(json.dumps({"rows": len(rows), "tokens": total, "max_len": max_len, "loss": loss_sum,
                      "mean_logp": logp_sum / max(total, 1), "is_mean_w": w_sum / max(total, 1),
                      "is_capped_frac": w_capped / max(total, 1), "is_mean_abs_logp_diff": abs_diff / max(total, 1), "grad_norm": gnorm if math.isfinite(gnorm) else str(gnorm),
                      "scale": scaler.get_scale(), "peak_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
                      "load_s": round(load_s), "seconds": round(time.time() - t0)}), flush=True)


if __name__ == "__main__":
    main()
