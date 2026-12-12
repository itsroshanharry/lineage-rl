"""pass@1, pass@k and pass^k from vf-run outputs, with task-level bootstrap intervals.

    python analysis/passk.py outputs/runA [outputs/runB ...] [--label A=gpt-oss-20b] [--paired A B]
                             [--by fault_type --by split] [--bootstrap 10000] [--json out.json]

Each argument is a directory searched for traces.jsonl (one episode per line, traces inside). A run is
keyed by its directory name unless --label renames it.

- The score of an attempt is its `success` metric (all five checks); `reward` is reported alongside.
- An attempt with errors (infrastructure, or a refused configuration) is excluded and counted: it is
  never a model failure. A task with no clean attempt is dropped from that run and reported.
- pass@k uses the unbiased estimator 1 - C(n-c, k) / C(n, k); pass^k (all k attempts succeed) uses
  C(c, k) / C(n, k). Both need n >= k attempts on a task, so k is capped at the smallest n.
- Intervals are percentile bootstraps over tasks (attempts stay with their task).
- False-alarm tasks are reported as their own row, never pooled into a fault-task rate.
- Evidence recall and the unsupported-correct rate (after DataTrace) are diagnostics; NaN on traces
  from before they were recorded.
- Paired comparison: the difference in pass@1 on the tasks both runs attempted, with a paired bootstrap.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import defaultdict
from math import comb
from pathlib import Path


def load_run(path: Path) -> dict:
    tasks: dict[str, dict] = {}
    errored = 0
    for tp in sorted(path.rglob("traces.jsonl")):
        for line in tp.open(encoding="utf-8"):
            ep = json.loads(line)
            for tr in ep.get("traces", []):
                data = (tr.get("task") or {}).get("data", {})
                tid = data.get("id")
                answer, meta, settings = data.get("answer", {}), data.get("meta", {}), data.get("settings", {})
                t = tasks.setdefault(tid, {
                    "id": tid,
                    "fault": answer.get("verdict") == "fault",
                    "fault_type": answer.get("fault_type") or "none (false alarm)",
                    "template": settings.get("template"),
                    "split": meta.get("split", "?"),
                    "n_models": meta.get("n_models"),
                    "depth": meta.get("depth"),
                    "tools": data.get("tools"),
                    "attempts": [],
                })
                if tr.get("errors") or ep.get("errors") or tr.get("has_error"):
                    errored += 1
                    continue
                m = tr.get("metrics") or {}
                info = tr.get("info") or {}
                usage = tr.get("usage") or {}
                t["attempts"].append({
                    "success": float(m.get("success", 0.0)),
                    "reward": float(tr.get("reward") or 0.0),
                    "root_cause": float(m.get("root_cause_correct", 0.0)),
                    "column_f1": float(m.get("column_f1", 0.0)),
                    "hit_turn_cap": float(m.get("hit_turn_cap", 0.0)),
                    "truncated": float(bool(tr.get("is_truncated"))),
                    "turns": float(m.get("turns_used", info.get("turns_used", 0))),
                    "evidence_recall": float(m.get("evidence_recall", float("nan"))),
                    "grounded": float(m.get("grounded_root_cause", float("nan"))),
                    "first_failing_check": (info.get("grade") or {}).get("first_failing_check"),
                    "tokens_in": usage.get("prompt_tokens", 0),
                    "tokens_out": usage.get("completion_tokens", 0),
                })
    dropped = [k for k, v in tasks.items() if not v["attempts"]]
    for k in dropped:
        del tasks[k]
    return {"tasks": tasks, "errored_attempts": errored, "dropped_tasks": dropped}


def pass_at_k(n: int, c: int, k: int) -> float:
    return 1.0 if n - c < k else 1.0 - comb(n - c, k) / comb(n, k)


def pass_hat_k(n: int, c: int, k: int) -> float:
    return comb(c, k) / comb(n, k)


def task_scores(t: dict, k: int) -> dict[str, float]:
    a = t["attempts"]
    n, c = len(a), int(sum(x["success"] for x in a))
    return {
        "pass@1": c / n,
        f"pass@{k}": pass_at_k(n, c, k),
        f"pass^{k}": pass_hat_k(n, c, k),
        "reward": statistics.fmean(x["reward"] for x in a),
        "root_cause": statistics.fmean(x["root_cause"] for x in a),
        "turn_cap": statistics.fmean(x["hit_turn_cap"] for x in a),
        "truncated": statistics.fmean(x["truncated"] for x in a),
        "evidence_recall": statistics.fmean(x["evidence_recall"] for x in a),
    }


def bootstrap(values: list[float], b: int, rng: random.Random) -> tuple[float, float]:
    if len(values) < 2:
        return (float("nan"), float("nan"))
    means = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(b))
    return means[int(0.025 * b)], means[int(0.975 * b) - 1]


def summarise(tasks: list[dict], k: int, b: int, rng: random.Random) -> dict:
    rows = [task_scores(t, k) for t in tasks]
    out = {"tasks": len(tasks), "attempts": sum(len(t["attempts"]) for t in tasks)}
    # DataTrace's unsupported-correct rate: among attempts with the right root cause, the share whose
    # evidence recall is below 0.5 (diagnostic only; see lineagerl/grader/evidence.py)
    rc_ok = [x for t in tasks for x in t["attempts"] if x["root_cause"] == 1.0]
    out["unsupported_correct"] = (statistics.fmean(1.0 - x["grounded"] for x in rc_ok) if rc_ok else float("nan"))
    for key in rows[0]:
        vals = [r[key] for r in rows]
        out[key] = statistics.fmean(vals)
        if key in ("pass@1", f"pass@{k}", f"pass^{k}", "reward"):
            out[key + "_ci"] = bootstrap(vals, b, rng)
    return out


def paired(a: dict, b: dict, boots: int, rng: random.Random) -> dict:
    shared = sorted(set(a) & set(b))
    diffs = [task_scores(a[t], 1)["pass@1"] - task_scores(b[t], 1)["pass@1"] for t in shared]
    return {"tasks": len(shared), "diff": statistics.fmean(diffs) if diffs else float("nan"),
            "ci": bootstrap(diffs, boots, rng), "a_better": sum(d > 0 for d in diffs),
            "b_better": sum(d < 0 for d in diffs)}


def fmt(x: float) -> str:
    return "—" if x != x else f"{x:.2f}"


def ci(s: dict, key: str) -> str:
    lo, hi = s.get(key + "_ci", (float("nan"),) * 2)
    return f"{fmt(s[key])} [{fmt(lo)}, {fmt(hi)}]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--label", action="append", default=[], help="DIRNAME=label")
    ap.add_argument("--paired", nargs=2, action="append", default=[], metavar=("A", "B"))
    ap.add_argument("--by", action="append", default=[], help="fault_type, split, template, n_models, depth")
    ap.add_argument("--k", type=int, default=0, help="k for pass@k and pass^k (default: fewest attempts)")
    ap.add_argument("--bootstrap", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    labels = dict(x.split("=", 1) for x in a.label)
    runs = {labels.get(p.name, p.name): load_run(p) for p in a.runs}
    report: dict = {}

    print("| Run | Fault tasks | Attempts/task | k | pass@1 [95% CI] | pass@k | pass^k | reward | root cause | "
          "evidence recall | unsupported correct | turn cap | errored attempts | dropped tasks |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for name, run in runs.items():
        faults = [t for t in run["tasks"].values() if t["fault"]]
        if not faults:
            print(f"| {name} | 0 | | | | | | | | | {run['errored_attempts']} | {len(run['dropped_tasks'])} |")
            continue
        k = a.k or min(len(t["attempts"]) for t in faults)
        s = summarise(faults, k, a.bootstrap, rng)
        n_att = sorted({len(t["attempts"]) for t in faults})
        report[name] = {"k": k, "overall": s, "errored_attempts": run["errored_attempts"],
                        "dropped_tasks": run["dropped_tasks"]}
        print(f"| {name} | {s['tasks']} | {'/'.join(map(str, n_att))} | {k} | {ci(s, 'pass@1')} | "
              f"{ci(s, f'pass@{k}')} | {ci(s, f'pass^{k}')} | {fmt(s['reward'])} | {fmt(s['root_cause'])} | "
              f"{fmt(s['evidence_recall'])} | {fmt(s['unsupported_correct'])} | {fmt(s['turn_cap'])} | {run['errored_attempts']} | {len(run['dropped_tasks'])} |")

    print("\n**False alarms** (right answer: `no_fault`, no edits)\n")
    print("| Run | Tasks | Attempts | Correct |")
    print("|---|---|---|---|")
    for name, run in runs.items():
        fa = [t for t in run["tasks"].values() if not t["fault"]]
        att = [x for t in fa for x in t["attempts"]]
        rate = statistics.fmean(x["success"] for x in att) if att else float("nan")
        report.setdefault(name, {})["false_alarm"] = {"tasks": len(fa), "attempts": len(att), "correct": rate}
        print(f"| {name} | {len(fa)} | {len(att)} | {fmt(rate)} |")

    for by in a.by:
        print(f"\n**By {by}** (fault tasks; the pass@k − pass@1 gap is the learnability signal)\n")
        print("| Run | " + by + " | Tasks | pass@1 [95% CI] | pass@k | gap | first failing checks |")
        print("|---|---|---|---|---|---|---|")
        for name, run in runs.items():
            k = report.get(name, {}).get("k")
            if not k:
                continue
            groups: dict = defaultdict(list)
            for t in run["tasks"].values():
                if t["fault"]:
                    groups[t.get(by)].append(t)
            for g, ts in sorted(groups.items(), key=lambda kv: str(kv[0])):
                s = summarise(ts, k, a.bootstrap, rng)
                fails = defaultdict(int)
                for t in ts:
                    for x in t["attempts"]:
                        if x["first_failing_check"]:
                            fails[x["first_failing_check"]] += 1
                top = ", ".join(f"{c} ×{n}" for c, n in sorted(fails.items(), key=lambda kv: -kv[1])[:3])
                report[name].setdefault("by", {}).setdefault(by, {})[str(g)] = s
                print(f"| {name} | {g} | {s['tasks']} | {ci(s, 'pass@1')} | {fmt(s[f'pass@{k}'])} | "
                      f"{fmt(s[f'pass@{k}'] - s['pass@1'])} | {top} |")

    if a.paired:
        print("\n**Paired comparisons** (fault tasks both runs attempted)\n")
        print("| A | B | Shared tasks | pass@1 A − B [95% CI] | A better | B better |")
        print("|---|---|---|---|---|---|")
        for x, y in a.paired:
            fa = {k: v for k, v in runs[x]["tasks"].items() if v["fault"]}
            fb = {k: v for k, v in runs[y]["tasks"].items() if v["fault"]}
            p = paired(fa, fb, a.bootstrap, rng)
            report.setdefault("paired", []).append({"a": x, "b": y, **p})
            print(f"| {x} | {y} | {p['tasks']} | {fmt(p['diff'])} [{fmt(p['ci'][0])}, {fmt(p['ci'][1])}] | "
                  f"{p['a_better']} | {p['b_better']} |")

    if a.json:
        a.json.write_text(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
