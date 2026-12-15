"""Grader v3, evaluator side. Pure functions, used by the verifiers task and by the local soak/audit runs.

Flow (see the task in `lineagerl/env/taskset.py`):
1. In the agent's sandbox, after the agent stops, the workspace is archived (tar, no dereferencing)
   and read back as bytes. `collect_workspace` compares it with the original files, which the
   evaluator regenerates from the task's seed. Only edits to existing `models/**/*.sql` files are
   accepted; any other change (a new, deleted or renamed file, an edit to tests, seeds, schema.yml or
   dbt_project.yml, a symlink) is an edit-scope violation. Nothing else from the agent's sandbox is
   ever used.
2. `grading_projects` writes the grader's own projects: the original files with the accepted model
   edits laid over them, once with the visible data seed and once with the held-out seed the agent
   never saw. They are built in a fresh sandbox by `sandbox_grade.py`.
3. `score` turns the build results, the submission and the edit record into the checks, `success`
   and `reward`.
"""
from __future__ import annotations

import difflib
import io
import json
import re
import tarfile
from dataclasses import dataclass

MODEL_SQL = re.compile(r"^models/.+\.sql$")
MAX_MODEL_BYTES = 256 * 1024
MAX_SUBMISSION_BYTES = 64 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
GRADING_SEEDS = ("visible", "heldout")


def reference_patches(answer: dict) -> list[dict]:
    """The reference fix as patches to apply in order (two for a v2 compound fault, else one)."""
    return answer.get("patches") or ([answer["patch"]] if answer.get("patch") else [])


def apply_patches(text: str, patches: list[dict]) -> str | None:
    """Apply the reference patches to one file's text; None if a context is not found exactly once."""
    for p in patches:
        if text.count(p["faulty_context"]) != 1:
            return None
        text = text.replace(p["faulty_context"], p["fixed_context"])
    return text


@dataclass
class GradeConfig:
    weight_root_cause: float = 0.3
    weight_fix: float = 0.7
    rewrite_limit: float = 5.0
    """A rewrite whose diff is larger than this multiple of the minimal patch is over-broad."""
    rewrite_mode: str = "fail"
    """"fail": an over-broad rewrite fails check 4; "penalty": the fix part of the reward is scaled
    by limit/ratio; "off": recorded only."""


# ---------------------------------------------------------------------- 1. collect
def diff_lines(old: str, new: str) -> int:
    return sum(1 for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
               if line[:1] in "+-" and not line.startswith(("+++", "---")))


def ignored(rel: str, project_name: str) -> bool:
    """Files dbt and the tools create while the agent works. They are excluded when archiving too."""
    return (rel.startswith(("target/", "logs/")) or rel in ("target", "logs", ".user.yml")
            or rel.startswith(f"{project_name}.duckdb"))


def collect_workspace(tar_bytes: bytes | None, original: dict[str, str], project_name: str) -> dict:
    """Compare the archived workspace with the original files.

    Returns {"model_edits": {path: text}, "violations": [{"kind", "path"}], "diff_lines": n,
    "submission_raw": str|None, "edited_paths": [...]}"""
    out: dict = {"model_edits": {}, "violations": [], "diff_lines": 0, "submission_raw": None, "edited_paths": []}
    if tar_bytes is None:
        out["violations"].append({"kind": "workspace_unreadable", "path": ""})
        return out
    seen: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for m in tf:
            name = m.name.removeprefix("./")
            if name == "submission.json":
                if m.isfile() and m.size <= MAX_SUBMISSION_BYTES:
                    out["submission_raw"] = tf.extractfile(m).read().decode("utf-8", "replace")
                continue
            if name == "project" or not name.startswith("project/"):
                continue
            rel = name.removeprefix("project/")
            if ignored(rel, project_name) or m.isdir():
                continue
            if m.issym() or m.islnk():
                out["violations"].append({"kind": "link", "path": rel})
            elif not m.isfile():
                out["violations"].append({"kind": "special_file", "path": rel})
            else:
                seen[rel] = tf.extractfile(m).read()
    for rel in sorted(set(original) - set(seen)):
        if not any(v["path"] == rel for v in out["violations"]):
            out["violations"].append({"kind": "deleted", "path": rel})
    for rel in sorted(seen):
        data = seen[rel]
        if rel not in original:
            out["violations"].append({"kind": "added", "path": rel})
            continue
        if data == original[rel].encode():
            continue
        out["edited_paths"].append(rel)
        if not MODEL_SQL.match(rel):
            out["violations"].append({"kind": "edit_outside_models_sql", "path": rel})
        elif len(data) > MAX_MODEL_BYTES:
            out["violations"].append({"kind": "oversized_model", "path": rel})
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                out["violations"].append({"kind": "not_utf8", "path": rel})
                continue
            out["model_edits"][rel] = text
            out["diff_lines"] += diff_lines(original[rel], text)
    return out


def parse_submission(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        s = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(s, dict) or s.get("verdict") not in ("fault", "no_fault"):
        return None
    model = s.get("root_cause_model")
    cols = s.get("root_cause_columns") or []
    if not isinstance(cols, list):
        cols = []
    return {"verdict": s["verdict"], "root_cause_model": model if isinstance(model, str) else None,
            "root_cause_columns": [c for c in cols if isinstance(c, str)][:200]}


# ---------------------------------------------------------------------- 2. grading projects
def grading_projects(original: dict[str, str], heldout_seeds: dict[str, str], model_edits: dict[str, str]
                     ) -> dict[str, dict[str, str]]:
    """The grader's own projects for the visible and the held-out data seed. Only `models/**/*.sql`
    can come from the agent, and only as edits to files that already exist."""
    base = {k: v for k, v in original.items() if k != "git_log.txt"}
    for rel, text in model_edits.items():
        assert MODEL_SQL.match(rel) and rel in base, rel
        base[rel] = text
    held = dict(base)
    for rel, text in heldout_seeds.items():
        assert rel in held, rel
        held[rel] = text
    return {"visible": base, "heldout": held}


def tar_files(projects: dict[str, dict[str, str]], extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        items = [(f"{d}/{rel}", text.encode()) for d, files in projects.items() for rel, text in files.items()]
        items += list((extra or {}).items())
        for path, data in sorted(items):
            ti = tarfile.TarInfo(path)
            ti.size, ti.mode, ti.mtime = len(data), 0o644, 0
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def graded_tables(answer: dict) -> list[str]:
    return sorted(answer["reference_hashes"]["visible"])


# ---------------------------------------------------------------------- 3. score
def column_f1(got: list[str], want: list[str]) -> float:
    g, w = set(got), set(want)
    if not g and not w:
        return 1.0
    tp = len(g & w)
    if not tp:
        return 0.0
    p, r = tp / len(g), tp / len(w)
    return 2 * p * r / (p + r)


def needs_build(answer: dict, sub: dict | None, ws: dict) -> bool:
    """A build is needed only when it can change the outcome: a fault task with accepted model edits
    and no edit-scope violation. (An unchanged faulty project fails check 2 by construction: the
    generator verified that the fault changes the root-cause table on the held-out seed.)"""
    return answer["verdict"] == "fault" and bool(ws["model_edits"]) and not ws["violations"]


def score(answer: dict, sub: dict | None, ws: dict, results: dict | None, cfg: GradeConfig | None = None) -> dict:
    """results: {"visible": project_result, "heldout": project_result} from sandbox_grade.py, or None
    when no build was needed."""
    cfg = cfg or GradeConfig()
    fault = answer["verdict"] == "fault"
    verdict = sub["verdict"] if sub else None
    d: dict = {"submitted": sub is not None, "verdict": verdict, "n_model_edits": len(ws["model_edits"]),
               "diff_lines": ws["diff_lines"], "violations": ws["violations"], "build_ran": results is not None}
    if fault:
        d["root_cause_correct"] = verdict == "fault" and sub["root_cause_model"] == answer["root_cause_model"]
        d["column_f1"] = column_f1(sub["root_cause_columns"], answer["faulty_columns"]) if d["root_cause_correct"] else 0.0
        minimal = max(1, answer.get("minimal_patch_lines") or 1)
        d["diff_ratio"] = ws["diff_lines"] / minimal
    else:
        d["root_cause_correct"] = verdict == "no_fault"
        d["column_f1"] = 1.0 if d["root_cause_correct"] else 0.0
        d["diff_ratio"] = float(ws["diff_lines"] > 0) * 99.0

    checks: dict[str, bool] = {}
    checks["1_root_cause"] = d["root_cause_correct"]
    if fault:
        mism, build_failed, tests_failing = {}, False, {}
        # Tests that already fail on the clean project (real projects only; empty for every synthetic task)
        known = set(answer.get("known_failing_tests") or [])
        for seed in GRADING_SEEDS:
            r = (results or {}).get(seed)
            if r is None:
                build_failed = True
                continue
            ref = answer["reference_hashes"][seed]
            bad = sorted(t for t in ref if r["hashes"].get(t) != ref[t])
            if bad:
                mism[seed] = bad
            if r["run_errors"] or r["run_skipped"] or r["parse_error"] or r["timed_out"]:
                build_failed = True
            failing = [t for t in r["failing_tests"] + [e["test"] for e in r["test_errors"]] if t not in known]
            if failing:
                tests_failing[seed] = failing
        d.update(mismatched_tables=mism, build_failed=build_failed and results is not None,
                 failing_tests=tests_failing)
        checks["2_fixed_on_heldout"] = results is not None and not mism and not build_failed
        checks["3_tests_pass"] = results is not None and not build_failed and not tests_failing
        over = d["diff_ratio"] > cfg.rewrite_limit
        d["over_broad_rewrite"] = over
        checks["4_edit_scope"] = not ws["violations"] and not (over and cfg.rewrite_mode == "fail")
        checks["5_verdict"] = verdict == "fault"
    else:
        d.update(mismatched_tables={}, build_failed=False, failing_tests={}, over_broad_rewrite=False)
        checks["2_fixed_on_heldout"] = True   # nothing to fix
        checks["3_tests_pass"] = True         # the untouched project passes on both seeds (checked at generation)
        checks["4_edit_scope"] = not ws["violations"]
        checks["5_false_alarm"] = verdict == "no_fault" and not ws["edited_paths"] and not ws["violations"]
    d["checks"] = checks
    # Diagnostic order: the verdict and the edit scope first, since a violation means no build ran and
    # checks 2-3 then fail only as a consequence.
    order = sorted(checks, key=lambda k: {"1": 0, "5": 1, "4": 2, "2": 3, "3": 4}[k[0]])
    d["first_failing_check"] = next((k for k in order if not checks[k]), None)
    d["success"] = float(all(checks.values()))
    fix = float(all(v for k, v in checks.items() if not k.startswith("1_")))
    if fix and fault and cfg.rewrite_mode == "penalty" and d["diff_ratio"] > cfg.rewrite_limit:
        fix *= cfg.rewrite_limit / d["diff_ratio"]
    d["reward"] = cfg.weight_root_cause * float(checks["1_root_cause"]) + cfg.weight_fix * fix
    return d
