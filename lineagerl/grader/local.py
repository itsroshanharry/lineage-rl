"""Run grader v3 outside verifiers: the same functions as the hosted task, with `sandbox_grade.py`
run as a local subprocess. Used by the soak test and the reward-hacking audit (on Linux, in the
Codespace), and by the gold check.

The workspace directory mirrors the agent's sandbox: WORKSPACE/project/... and
WORKSPACE/submission.json. It is archived with the same rules as in the sandbox (no dereferencing,
dbt's own outputs excluded) and then graded exactly as in `lineagerl/env/taskset.py`.
"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from lineagerl import real as REAL
from lineagerl.generator.task import seed_files
from lineagerl.grader import grade as G

HERE = Path(__file__).resolve().parent


def project_name(files: dict[str, str]) -> str:
    return next(line.split(":", 1)[1].strip() for line in files["dbt_project.yml"].splitlines()
                if line.startswith("name:"))


def archive(workspace: Path, project: str) -> bytes:
    """Same content as the sandbox's `tar` call: project/ (minus dbt outputs) and submission.json."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        root = workspace / "project"
        if root.exists() or root.is_symlink():
            tf.add(root, arcname="project", recursive=False)
            for p in sorted(root.rglob("*")):
                rel = p.relative_to(root).as_posix()
                if G.ignored(rel, project) or any(G.ignored(part, project) for part in [rel.split("/")[0]]):
                    continue
                tf.add(p, arcname=f"project/{rel}", recursive=False)
        sub = workspace / "submission.json"
        if sub.exists():
            tf.add(sub, arcname="submission.json", recursive=False)
    return buf.getvalue()


def _read_submission(workspace: Path) -> str | None:
    p = workspace / "submission.json"
    return p.read_text() if p.is_file() and not p.is_symlink() else None


def write_workspace(task: dict, workspace: Path) -> None:
    shutil.rmtree(workspace, ignore_errors=True)
    for rel, text in task["files"].items():
        p = workspace / "project" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")


def run_sandbox_grade(projects: dict[str, dict[str, str]], tables: list[str], work: Path, dbt: str,
                      timeout: int = 600, mode: str = "build") -> dict:
    shutil.rmtree(work, ignore_errors=True)
    for d, files in projects.items():
        for rel, text in files.items():
            p = work / d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="\n")
    for f in ("sandbox_grade.py", "canon.py"):
        shutil.copy(HERE / f, work / f)
    res = subprocess.run([sys.executable, str(work / "sandbox_grade.py"), "--dbt", dbt, "--tables", ",".join(tables),
                          "--timeout", str(timeout), "--mode", mode, *[str(work / d) for d in projects]],
                         capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"grader fault (exit {res.returncode}): {res.stdout[-2000:]} {res.stderr[-2000:]}")
    out = json.loads(res.stdout.strip().splitlines()[-1])["projects"]
    return {d: out[str(work / d)] for d in projects}


def grade_workspace(task: dict, workspace: Path, work: Path, dbt: str, cfg: G.GradeConfig | None = None,
                    log_dir: Path | None = None) -> dict:
    t0 = time.time()
    workspace, work = workspace.resolve(), work.resolve()
    files, answer = task["files"], task["answer"]
    data = archive(workspace, project_name(files))
    too_big = len(data) > G.MAX_ARCHIVE_BYTES  # the sandbox refuses to read an archive this large
    ws = G.collect_workspace(None if too_big else data, files, project_name(files))
    if too_big:
        ws["violations"] = [{"kind": "workspace_too_large", "path": f"{len(data)} bytes"}]
        ws["submission_raw"] = _read_submission(workspace)
    sub = G.parse_submission(ws.pop("submission_raw"))
    results = None
    if G.needs_build(answer, sub, ws):
        settings = task["spec"]["settings"]
        if REAL.is_real(settings):  # real-project task: held-out seeds from its bundle, dbt seed/run/test
            held, mode = REAL.heldout_files(settings["project"]), REAL.GRADE_MODE
        else:
            held, mode = seed_files(settings["template"], task["spec"]["heldout_seed"]), "build"
        projects = G.grading_projects(files, held, ws["model_edits"])
        results = run_sandbox_grade(projects, G.graded_tables(answer), work, dbt, mode=mode)
    d = G.score(answer, sub, ws, results, cfg)
    d["grading_seconds"] = round(time.time() - t0, 2)
    d["build_seconds"] = {k: v.get("seconds") for k, v in (results or {}).items()}
    if log_dir is not None:  # every attempt is logged in full; never overwritten
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{time.time_ns() % 10**9:09d}"
        (log_dir / f"{task['id']}-{stamp}.json").write_text(json.dumps(
            dict(task=task["id"], submission=sub, workspace={k: v for k, v in ws.items() if k != "model_edits"},
                 model_edits=ws["model_edits"], results=results, grade=d), indent=1, default=str))
    return d


def apply_patch(task: dict, workspace: Path) -> None:
    """The reference fix: revert the planted fault, using the patch's unique line context."""
    patches = G.reference_patches(task["answer"])
    f = workspace / "project" / patches[0]["path"]
    fixed = G.apply_patches(f.read_text(encoding="utf-8"), patches)
    assert fixed is not None, (task["id"], patches)
    f.write_text(fixed, encoding="utf-8", newline="\n")


def submit(workspace: Path, verdict: str, model: str | None = None, columns: list[str] | None = None) -> None:
    (workspace / "submission.json").write_text(json.dumps(
        {"verdict": verdict, "root_cause_model": model, "root_cause_columns": columns or []}))


def gold(task: dict, workspace: Path) -> None:
    """Write the gold answer into a fresh workspace: the reference fix and the right verdict."""
    write_workspace(task, workspace)
    a = task["answer"]
    if a["verdict"] == "fault":
        apply_patch(task, workspace)
        submit(workspace, "fault", a["root_cause_model"], a["faulty_columns"])
    else:
        submit(workspace, "no_fault")
