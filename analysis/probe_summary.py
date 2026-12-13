"""One-screen summary of a small hosted probe: outcome, cost and what reached the model, per attempt.

    python analysis/probe_summary.py outputs/hosted/<run_id> [more runs...]

Reads traces.jsonl written by analysis/fetch_hosted.py. For each attempt: task, fault type, success,
root cause, turns, turn cap, how the verdict was submitted, tokens (fresh input, cached input,
output, reasoning) and billed cost. Per run it also prints the sampling arguments that actually
reached the model (so a `reasoning_effort` that was dropped or ignored shows up), the
finish_reason counts (`length` = cut off by max_tokens) and the errored attempts.
"""
from __future__ import annotations

import collections
import json
import statistics
import sys
from pathlib import Path


def summarise(run: Path) -> None:
    rows, cost, sampling, finish, errors = [], [], set(), collections.Counter(), []
    for line in (run / "traces.jsonl").open(encoding="utf-8"):
        t = json.loads(line)["traces"][0]
        d, m, u, i = t["task"]["data"], t.get("metrics") or {}, t.get("usage") or {}, t.get("info") or {}
        for c in t.get("calls") or []:
            sampling.add(json.dumps(c.get("sampling"), sort_keys=True))
            finish[c.get("finish_reason")] += 1
        cost.append(u.get("cost") or 0.0)
        if t.get("errors"):
            errors.append((d["id"], t.get("stop_condition"), "; ".join(e.get("message", "")[:100] for e in t["errors"])))
            continue
        rows.append((d["id"], d["answer"].get("fault_type") or "no_fault", m.get("success"), m.get("root_cause_correct"),
                     m.get("turns_used"), m.get("hit_turn_cap"), i.get("submission_source"), u.get("prompt_tokens"),
                     u.get("cached_input_tokens"), u.get("completion_tokens"), u.get("reasoning_tokens"),
                     round(u.get("cost") or 0.0, 4)))
    model = next(iter(json.loads(open(run / "list.json", encoding="utf-8").read())), {}).get("model", {}).get("id")
    print(f"\n## {run.name}  ({model})")
    print("| task | fault type | success | root cause | turns | cap | submitted via | input | cached | output | reasoning | $ |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join("" if v is None else str(v) for v in r) + " |")
    graded = [r for r in rows]
    fault = [r for r in graded if r[1] != "no_fault"]
    print(f"\nsolved: fault {sum(r[2] == 1 for r in fault)}/{len(fault)}, false alarm "
          f"{sum(r[2] == 1 for r in graded if r[1] == 'no_fault')}/{sum(r[1] == 'no_fault' for r in graded)}; "
          f"errored {len(errors)}")
    print(f"cost: total ${sum(cost):.4f}, per attempt ${statistics.mean(cost):.4f} (median ${statistics.median(cost):.4f})")
    print(f"mean turns {statistics.mean(r[4] or 0 for r in graded):.1f}" if graded else "no graded attempts")
    print(f"sampling that reached the model: {sorted(sampling)}")
    print(f"finish_reason counts: {dict(finish)}")
    for e in errors:
        print(f"ERROR {e}")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        summarise(Path(arg))
