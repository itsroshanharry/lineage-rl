"""Task splits: an endless train stream and fixed, versioned evaluation sets.

- `train`: generated on the fly from a seed, over the train templates and train fault types only.
- `test_easy`, `test_medium`, `test_hard`: fixed in-distribution difficulty tiers (train templates
  and fault types, seeds disjoint from train).
- `test`: fixed generalisation set: the held-out template (every fault type) and the held-out fault
  types on the train templates. Nothing in it can appear in `train`.
- `test_v2`: harder tasks of a different kind, at medium size (NOTES.md, 2026-12-13): compound faults
  (two faults in the root-cause model), misleading evidence (the git log blames an innocent model) and
  precise false alarms. Unbenchmarked: no baselines yet.
- `test_domain`, `test_faults` (NOTES.md, 2027-01-02): `test`'s two held-out questions asked one at a
  time, at the easy tier the training run used, so only one thing differs from training. `test_domain`:
  the held-out template with the train fault types only (a new domain, familiar bugs). `test_faults`:
  the held-out fault types on the train templates (familiar domains, new bugs). No false alarms in
  either: they measure fixing, and false alarms are measured elsewhere.

A fixed split is a manifest (lineagerl/env/manifests/<split>.json) of (task_seed, settings, digest),
written once by `scripts/make_splits.py`. Loading regenerates every task and checks its digest, so a
generator change can never silently swap the evaluation set; it fails loudly and the manifest must be
rebuilt (and the change logged) on purpose.
"""
from __future__ import annotations

import json
import random
from importlib.resources import files

from lineagerl.generator.domains import HELDOUT_TEMPLATES, TRAIN_TEMPLATES
from lineagerl.generator.task import FAULT_TYPES, SYMPTOM_STYLES, Settings

HELDOUT_FAULT_TYPES = ["dedup_wrong_key", "timezone_date_boundary"]
TRAIN_FAULT_TYPES = [f for f in FAULT_TYPES if f not in HELDOUT_FAULT_TYPES]
FALSE_ALARM_RATE = 0.1

TIERS = {
    "easy": dict(n_models=[15, 20, 30], fault_depth=[1, 2], fanout=[0, 1], n_distractors=[0, 2],
                 n_suspects=[0, 1], symptom_styles=["test_fail", "wrong_value"]),
    "medium": dict(n_models=[50, 80], fault_depth=[2, 3, 4], fanout=[1, 2], n_distractors=[2, 4, 6],
                   n_suspects=[1, 2, 3], symptom_styles=list(SYMPTOM_STYLES)),
    "hard": dict(n_models=[150, 200, 300], fault_depth=[4, 5, 6], fanout=[2, 3], n_distractors=[6, 8, 10],
                 n_suspects=[3, 4, 5], symptom_styles=["wrong_value", "vague_report"]),
}
V2_TIER = dict(n_models=[50, 80], fault_depth=[2, 3, 4], fanout=[1, 2], n_distractors=[4, 6, 8],
               n_suspects=[2, 3, 4], symptom_styles=list(SYMPTOM_STYLES))
V2_FALSE_ALARM_RATE = 0.25
V2_COMPOUND_RATE = 0.5
V2_MISLEADING_RATE = 0.5
FIXED_SPLITS = {"test_easy": 50, "test_medium": 50, "test_hard": 50, "test": 60, "test_v2": 50,
                "test_domain": 100, "test_faults": 50}
SEED_BASE = {"train": 0, "test_easy": 7_000_000_000, "test_medium": 7_100_000_000, "test_hard": 7_200_000_000,
             "test": 7_300_000_000, "test_v2": 7_400_000_000, "test_domain": 7_500_000_000,
             "test_faults": 7_600_000_000}  # disjoint task-seed ranges per split


def draw_settings(rng: random.Random, template: str, fault_type: str | None, tier: dict,
                  false_alarm: bool) -> Settings:
    s = Settings(template=template, n_models=rng.choice(tier["n_models"]), fault_type=fault_type,
                 fault_depth=rng.choice(tier["fault_depth"]), fanout=rng.choice(tier["fanout"]),
                 n_distractors=rng.choice(tier["n_distractors"]), n_suspects=rng.choice(tier["n_suspects"]),
                 symptom_style=rng.choice(tier["symptom_styles"]), false_alarm=false_alarm)
    if false_alarm:
        s.fault_type, s.fault_depth = None, None
    return s


def candidates(split: str):
    """Endless (task_seed, Settings) candidates for a fixed split, in a fixed order."""
    i = 0
    while True:
        rng = random.Random(f"{split}:{i}")
        if split == "test_v2":
            fa = rng.random() < V2_FALSE_ALARM_RATE
            tpl = TRAIN_TEMPLATES[i % len(TRAIN_TEMPLATES)]
            ft = TRAIN_FAULT_TYPES[(i // len(TRAIN_TEMPLATES)) % len(TRAIN_FAULT_TYPES)]
            s = draw_settings(rng, tpl, ft, V2_TIER, fa)
            if fa:
                s.false_alarm_style = rng.choice(["wrong_value", "vague_report"])
            else:
                s.n_faults = 2 if rng.random() < V2_COMPOUND_RATE else 1
                s.misleading = rng.random() < V2_MISLEADING_RATE
            yield SEED_BASE[split] + i, s
            i += 1
            continue
        if split in ("test_domain", "test_faults"):
            if split == "test_domain":
                tpl = HELDOUT_TEMPLATES[i % len(HELDOUT_TEMPLATES)]
                ft = TRAIN_FAULT_TYPES[i % len(TRAIN_FAULT_TYPES)]
            else:
                tpl = TRAIN_TEMPLATES[i % len(TRAIN_TEMPLATES)]
                ft = HELDOUT_FAULT_TYPES[(i // len(TRAIN_TEMPLATES)) % len(HELDOUT_FAULT_TYPES)]
            yield SEED_BASE[split] + i, draw_settings(rng, tpl, ft, TIERS["easy"], False)
            i += 1
            continue
        fa = rng.random() < FALSE_ALARM_RATE
        if split == "test":
            # half held-out template (any fault type), half held-out fault types on train templates
            if i % 2 == 0:
                tpl = HELDOUT_TEMPLATES[(i // 2) % len(HELDOUT_TEMPLATES)]
                ft = FAULT_TYPES[(i // 2) % len(FAULT_TYPES)]
            else:
                tpl = TRAIN_TEMPLATES[(i // 2) % len(TRAIN_TEMPLATES)]
                ft, fa = HELDOUT_FAULT_TYPES[(i // 2) % len(HELDOUT_FAULT_TYPES)], False
            s = draw_settings(rng, tpl, ft, TIERS["medium"], fa)
        else:
            tier = TIERS[split.removeprefix("test_")]
            tpl = TRAIN_TEMPLATES[i % len(TRAIN_TEMPLATES)]
            ft = TRAIN_FAULT_TYPES[(i // len(TRAIN_TEMPLATES)) % len(TRAIN_FAULT_TYPES)]
            s = draw_settings(rng, tpl, ft, tier, fa)
        yield SEED_BASE[split] + i, s
        i += 1


def stratified(entries: list[dict]) -> list[dict]:
    """Serve a fixed split round-robin over fault types (false alarms are one more group), rotating the
    template from one pick to the next. Hosted evals take the first n tasks, so any prefix must be a fair
    sample: in manifest order the first 20 test_medium tasks held 6 of 11 fault types and 5 false alarms.
    Deterministic: the same manifest always gives the same order."""
    groups: dict[str, list[dict]] = {}
    for e in entries:
        groups.setdefault(e["settings"].get("fault_type") or "no_fault", []).append(e)
    templates = list(dict.fromkeys(e["settings"]["template"] for e in entries))
    out, queues, pick = [], list(groups.values()), 0
    while any(queues):
        for q in queues:
            if not q:
                continue
            want = templates[pick % len(templates)]
            j = next((k for k, e in enumerate(q) if e["settings"]["template"] == want), 0)
            out.append(q.pop(j))
            pick += 1
    return out


def manifest(split: str) -> dict:
    path = files("lineagerl").joinpath(f"env/manifests/{split}.json")
    if not path.is_file():
        raise ValueError(f"split {split!r} has no manifest yet: run scripts/make_splits.py")
    return json.loads(path.read_text())
