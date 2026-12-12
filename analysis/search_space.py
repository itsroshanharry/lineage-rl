"""How big is the haystack? Structural size of each task's search, with no model involved.

  python analysis/search_space.py --manifests test_easy,test_medium,test_hard,test
  python analysis/search_space.py --index data/phase1_exit_g30/index.jsonl

For each fault task: the models upstream of the symptom (the candidates a careful engineer must
consider), how many of them are padding (filler) rather than the hand-written core, the SQL lines in
that upstream set, and where the root cause sits. `--padding-ablation` also rebuilds each task's
project at its core size (same structure seed) and reports the candidate count there, which is the
free half of Phase 3.5 step 2: how much the padding enlarges the search. Whether it makes the task
harder for a model is measured with a model in Phase 5.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import defaultdict

from lineagerl.env.splits import manifest
from lineagerl.generator.domains import TEMPLATES
from lineagerl.generator.task import Settings, _make_spec, _test_models


def upstream(spec, model: str) -> set[str]:
    seen, stack = set(), [model]
    while stack:
        m = stack.pop()
        for p in spec.models[m].parents:
            if p in spec.models and p not in seen:
                seen.add(p)
                stack.append(p)
    return seen | {model}


def measure(entry_settings: dict, structure_seed: int, answer: dict) -> dict | None:
    s = Settings(**entry_settings)
    spec, _ = _make_spec(TEMPLATES[s.template], s, random.Random(structure_seed))
    sym = answer.get("symptom_model")
    if sym in spec.models:
        roots = [sym]
    else:  # a failing test: the models it reads
        roots = list(_test_models(spec).get(sym, []))
    if not roots:
        return None
    cand = set().union(*(upstream(spec, r) for r in roots))
    lines = sum(spec.models[m].sql.count("\n") for m in cand)
    return dict(n_models=len(spec.models), candidates=len(cand),
                filler_candidates=sum(m not in spec.core for m in cand), candidate_sql_lines=lines,
                project_sql_lines=sum(m.sql.count("\n") for m in spec.models.values()),
                rc_in_candidates=answer["root_cause_model"] in cand, rc_region=answer.get("root_cause_region"))


def rows_from_manifest(split: str):
    from lineagerl.generator.task import generate_task
    for e in manifest(split)["tasks"]:
        if e["verdict"] != "fault":
            continue
        t = generate_task(e["task_seed"], Settings(**e["settings"]))
        yield split, e["settings"], t["spec"]["structure_seed"], t["answer"]


def rows_from_index(path: str):
    for line in open(path):
        r = json.loads(line)
        if r["answer"]["verdict"] == "fault":
            n = r["spec"]["settings"]["n_models"]
            tier = "15-30" if n <= 30 else "31-80" if n <= 80 else "81-150" if n <= 150 else "151-300"
            yield tier, r["spec"]["settings"], r["spec"]["structure_seed"], r["answer"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifests", default="")
    ap.add_argument("--index", default="")
    ap.add_argument("--padding-ablation", action="store_true")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    src = []
    for sp in filter(None, a.manifests.split(",")):
        src += list(rows_from_manifest(sp))
    if a.index:
        src += list(rows_from_index(a.index))
    groups: dict[str, list[dict]] = defaultdict(list)
    for group, settings, sseed, answer in src:
        m = measure(settings, sseed, answer)
        if not m:
            continue
        if a.padding_ablation:
            core = dict(settings, n_models=0)  # 0: no growth, the core project as written
            spec, _ = _make_spec(TEMPLATES[settings["template"]], Settings(**core), random.Random(sseed))
            m["core_only_models"] = len(spec.models)
        groups[group].append(m)
    print("| group | tasks | models (median) | candidates (median) | of which padding | candidate SQL lines (median) "
          "| root cause in padding |")
    print("|---|---|---|---|---|---|---|")
    for g, ms in groups.items():
        med = lambda k: statistics.median(x[k] for x in ms)  # noqa: E731
        print(f"| {g} | {len(ms)} | {med('n_models'):.0f} | {med('candidates'):.0f} | {med('filler_candidates'):.0f} "
              f"| {med('candidate_sql_lines'):.0f} | {sum(x['rc_region'] == 'filler' for x in ms)}/{len(ms)} |")
    if a.out:
        json.dump(groups, open(a.out, "w"), indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
