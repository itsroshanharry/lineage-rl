"""Real-project tasks (`test_real`, plan item R4): faults planted in real open-source dbt projects.

The synthetic generator (lineagerl/generator) makes every other split and is unchanged. Real tasks are
built once, offline, by `scripts/make_real_split.py` (Linux, real dbt) and stored here as data:
- `data/<project>.json.gz`: the clean project as text files (models, macros, vendored packages under
  dbt_packages/, configs, the source data as dbt seeds), the held-out seeds, and model-level lineage;
- `data/test_real.json`: one entry per task (the planted fault as patches, the symptom, the answer key).

A task's files are the clean project with the fault re-applied, checked against the stored digest, so
the agent's project, the grader's copy and the answer key can never drift apart. Nothing here needs
dbt: this module runs on the evaluator.

Grading is the same grader v3 as the synthetic tasks, with two differences: the held-out seeds come
from the bundle (a real project has one dataset, so the held-out copy is derived from it), and dbt
runs as seed, run, test (`separate` mode), because real staging models read seeds through `source()`,
which gives dbt no dependency to order them by in a single `dbt build`.
"""
from __future__ import annotations

import functools
import gzip
import json
from importlib.resources import files

from lineagerl.generator.project import files_digest

REAL_VERSION = "real1"
SPLIT = "test_real"
GRADE_MODE = "separate"
_DATA = files("lineagerl").joinpath("real/data")


def is_real(settings: dict | None) -> bool:
    return bool(settings) and settings.get("source") == "real"


@functools.lru_cache(maxsize=8)
def bundle(project: str) -> dict:
    return json.loads(gzip.decompress(_DATA.joinpath(f"{project}.json.gz").read_bytes()))


@functools.lru_cache(maxsize=1)
def manifest() -> dict:
    return json.loads(_DATA.joinpath(f"{SPLIT}.json").read_text(encoding="utf-8"))


def entry(task_id: str) -> dict:
    for e in manifest()["tasks"]:
        if e["id"] == task_id:
            return e
    raise KeyError(f"{SPLIT} has no task {task_id!r}")


def task_files(e: dict) -> dict[str, str]:
    """The agent's project: the clean project, the task's data overrides (false alarms), the fault."""
    out = dict(bundle(e["project"])["files"])
    out.update(e.get("seed_overrides") or {})
    for p in e["answer"].get("patches") or ([e["answer"]["patch"]] if e["answer"].get("patch") else []):
        text = out[p["path"]]
        if text.count(p["fixed_context"]) != 1:
            raise RuntimeError(f"{e['id']}: the fault's context is not unique in {p['path']}")
        out[p["path"]] = text.replace(p["fixed_context"], p["faulty_context"])
    return out


@functools.lru_cache(maxsize=64)
def make_task(task_id: str) -> dict:
    """Same shape as `lineagerl.generator.task.generate_task`'s result."""
    e = entry(task_id)
    b = bundle(e["project"])
    fs = task_files(e)
    if files_digest(fs) != e["answer"]["original_digest"]:
        raise RuntimeError(f"{task_id}: rebuilt files differ from the manifest (bundle drift)")
    settings = {"template": f"real:{e['project']}", "source": "real", "project": e["project"], "task": task_id,
                "false_alarm": e["answer"]["verdict"] == "no_fault"}
    answer = dict(e["answer"], lineage=b["lineage"])
    return dict(id=task_id, generator_version=REAL_VERSION,
                spec=dict(task_seed=e["index"], attempt=0, settings=settings, visible_seed=0, heldout_seed=1,
                          n_models=b["n_models"], marts=b["marts"]),
                files=fs, symptom=e["symptom"], answer=answer)


def heldout_files(project: str) -> dict[str, str]:
    """The grader's held-out seeds for a project (replace the visible seeds of the same paths)."""
    return dict(bundle(project)["heldout"])
