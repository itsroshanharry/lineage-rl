"""Evidence-path diagnostics, adapted from DataTrace (arXiv 2611.18926).

A correct root cause can be a lucky guess. DataTrace separates the two by checking how much of the
lineage path from the symptom to the fault the agent actually inspected. LineageRL records the same
quantities as **diagnostics only**; they never enter `reward` or `success`:
- an agent can game them (mention every model name once);
- one witness path under-credits other valid investigations (for example bisecting with `lrl diff`).

Definitions:
- **witness models**: every model on a lineage path from the root-cause model to the symptom model,
  both included. Computed from the generator's column lineage when the task data is made. For a
  failing-test symptom, the symptom models are the models the test reads.
- **inspected models**: models the agent looked at, read from the trace on the evaluator (never from a
  file the agent can write). A model counts when its name appears as a word in a command the agent
  ran (tool-call arguments: `lrl read models/x.sql`, `lrl sql "... from x"`, `cat`, `lrl upstream
  x.col` ...), or as a `==> path <==` file header in tool output (multi-file `lrl read` with a glob).
  Names that only appear in listings (`ls`) or in lineage-tool output do not count.
- **evidence recall** = |inspected ∩ witness| / |witness|.
- **grounded root cause** = root cause correct and evidence recall ≥ 0.5 (DataTrace's τg).
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

GROUNDED_THRESHOLD = 0.5
_HEADER = re.compile(r"^==> (\S+?)(?: \(|: | <==)", re.M)


def model_parents(lineage: dict[str, dict[str, list[str]]]) -> dict[str, set[str]]:
    """Model-level parents from column lineage ({model: {column: ["parent_model.col" | "seed.x.col"]}})."""
    parents: dict[str, set[str]] = {m: set() for m in lineage}
    for m, cols in lineage.items():
        for srcs in cols.values():
            for s in srcs:
                head = s.split(".", 1)[0]
                if head != "seed" and head in lineage and head != m:
                    parents[m].add(head)
    return parents


_REF = re.compile(r"ref\(\s*['\"](\w+)['\"]\s*\)")


def symptom_models(symptom: str | None, lineage: dict, files: dict[str, str] | None = None) -> list[str]:
    """The model(s) a symptom points at. A `test_fail` symptom names a test: a singular test's models are
    its refs; a generic test (`unique_<model>_<column>`, ...) is matched to the longest model name in it."""
    if not symptom:
        return []
    if symptom in lineage:
        return [symptom]
    for rel, text in (files or {}).items():
        if rel.endswith(f"/{symptom}.sql") or rel == f"{symptom}.sql":
            return sorted({m for m in _REF.findall(text) if m in lineage})
    hits = [m for m in lineage if f"_{m}_" in f"_{symptom}_"]
    return [max(hits, key=len)] if hits else []


def witness_for(lineage: dict, root_cause: str | None, symptom: str | None,
                files: dict[str, str] | None = None) -> list[str]:
    """Union of the witness paths from the root cause to every model the symptom points at."""
    out: set[str] = set()
    for m in symptom_models(symptom, lineage, files):
        out.update(witness_models(lineage, root_cause, m))
    return sorted(out)


def witness_models(lineage: dict, root_cause: str | None, symptom: str | None) -> list[str]:
    """Models on any lineage path root_cause -> symptom, both included (empty for false alarms)."""
    if not root_cause or not symptom or root_cause not in lineage or symptom not in lineage:
        return []
    parents = model_parents(lineage)
    up: set[str] = set()  # ancestors of the symptom, itself included
    stack = [symptom]
    while stack:
        m = stack.pop()
        if m not in up:
            up.add(m)
            stack.extend(parents.get(m, ()))
    if root_cause not in up:
        return sorted({root_cause, symptom})
    children: dict[str, set[str]] = {}
    for m, ps in parents.items():
        for p in ps:
            children.setdefault(p, set()).add(m)
    down: set[str] = set()  # descendants of the root cause, itself included
    stack = [root_cause]
    while stack:
        m = stack.pop()
        if m not in down:
            down.add(m)
            stack.extend(children.get(m, ()))
    return sorted(up & down)


def _as_dict(message: Any) -> dict:
    if hasattr(message, "model_dump"):
        return message.model_dump()
    return message if isinstance(message, dict) else {}


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_text(c.get("text", "") if isinstance(c, dict) else c) for c in content)
    return "" if content is None else str(content)


def inspected_models(messages: Iterable[Any], names: Iterable[str]) -> set[str]:
    """Which of `names` the agent inspected, from its tool-call arguments and file headers in tool output."""
    commands, outputs = [], []
    for raw in messages:
        m = _as_dict(raw)
        role = m.get("role")
        if role == "assistant":
            for tc in m.get("tool_calls") or []:
                tc = _as_dict(tc)
                args = tc.get("arguments") or (tc.get("function") or {}).get("arguments") or ""
                commands.append(args if isinstance(args, str) else json.dumps(args))
        elif role == "tool":
            outputs.append(_text(m.get("content")))
    cmd_text = "\n".join(commands)
    headers = {h.rsplit("/", 1)[-1].removesuffix(".sql") for o in outputs for h in _HEADER.findall(o)}
    return {n for n in names if n in headers or re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", cmd_text)}


def evidence(messages: Iterable[Any], witness: list[str], root_cause_correct: bool) -> dict:
    """Diagnostics for one attempt. Recall is 0 when there is no witness path (false alarms)."""
    seen = inspected_models(messages, witness) if witness else set()
    recall = len(seen) / len(witness) if witness else 0.0
    return {"witness": witness, "inspected_witness": sorted(seen), "evidence_recall": round(recall, 4),
            "grounded_root_cause": bool(root_cause_correct and recall >= GROUNDED_THRESHOLD)}
