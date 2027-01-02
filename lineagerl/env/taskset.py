"""LineageRL as a verifiers v1 taskset.

Design (pycode-env's file mode, applied to a dbt project; see NOTES.md):
- Tasks are generated on the evaluator from (task_seed, settings). TaskData holds only that and the
  hidden answer key; the project files are regenerated in `setup`, and a digest check makes any
  generator drift fail loudly instead of grading against a different project.
- The agent works in its own sandbox through a shell and the `lrl` tools (dbt, DuckDB, sqlglot are
  installed during `setup`, while the network is still open). It runs as an unprivileged user, so it
  cannot change the tools, the Python install or anything outside /work.
- `finalize` (agent's sandbox) archives the workspace and reads it back. Only edits to existing
  `models/**/*.sql` files are kept, in `trace.info`; everything else the agent did is recorded as an
  edit-scope violation and never reaches the grader.
- Scoring is isolated: a fresh sandbox receives no artifact from the agent's sandbox at all. The
  grader writes its own projects there (its own seeds for the visible and the held-out data seed,
  its own tests and config, the accepted model edits), builds them with dbt and hashes the tables.
  A marker written in the agent's sandbox must not exist where a build is graded.
- A wrong answer scores 0; an infrastructure fault raises, so it is never recorded as a model score.
- `LineageEnv.run` refuses a tool-using harness unless scoring is isolated.
"""
from __future__ import annotations

import functools
import io
import json
import random
import shlex
import tarfile
import time
from collections.abc import Iterator
from importlib.resources import files
from typing import Any

import verifiers.v1 as vf
from verifiers.v1.configs.scoring import resolve_scoring

from lineagerl import real as REAL
from lineagerl.env import splits as SP
from lineagerl.env.submit_tool import LineageState, SubmitToolset
from lineagerl.generator.domains import HELDOUT_TEMPLATES, TRAIN_TEMPLATES
from lineagerl.generator.task import GENERATOR_VERSION, SYMPTOM_STYLES, Settings, generate_task, seed_files
from lineagerl.generator.project import files_digest
from lineagerl.grader import evidence as EV
from lineagerl.grader import grade as G

BAKED_IMAGE = "prime/itsroshanharry2/lineagerl-sandbox:dbt1.12.8-r1"
"""Public Prime image built from lineagerl/harness/sandbox.Dockerfile: the pinned dbt toolchain is already
installed, so setup installs nothing (measured on Prime: setup 11 s instead of 45 s)."""
PLAIN_IMAGE = "python:3.12-slim-bookworm"
"""For runtimes that cannot pull Prime images (local Docker): setup then pip-installs the same pins."""
IMAGE = BAKED_IMAGE
WORKDIR = "/work"
PROJECT = f"{WORKDIR}/project"
SUBMISSION = f"{WORKDIR}/submission.json"
LRL_DIR = "/opt/lrl"
VENV = f"{LRL_DIR}/venv"
PY, DBT = f"{VENV}/bin/python", f"{VENV}/bin/dbt"
LRL_BIN = "/usr/local/bin/lrl"
PRIVATE = "/opt/lrl-private"  # root-only scratch for setup and finalize (never /tmp, which the agent can write)
GRADE_DIR = "/opt/lrl-grade"
SOLVER_MARKER = "/opt/lrl-solver-sandbox"  # written as root in the agent's sandbox after the agent stops
AGENT_USER = "agent"
MAX_ARCHIVE_BYTES = G.MAX_ARCHIVE_BYTES

LRL = files("lineagerl").joinpath("harness/lrl.py").read_bytes()
REQUIREMENTS = files("lineagerl").joinpath("harness/requirements-sandbox.txt").read_bytes()
SANDBOX_GRADE = files("lineagerl").joinpath("grader/sandbox_grade.py").read_bytes()
CANON = files("lineagerl").joinpath("grader/canon.py").read_bytes()

KILL_USER = ("import os, pwd, sys\nuid = pwd.getpwnam(sys.argv[1]).pw_uid\n"
             "for p in os.listdir('/proc'):\n"
             "    try:\n        if p.isdigit() and os.stat('/proc/' + p).st_uid == uid: os.kill(int(p), 9)\n"
             "    except OSError: pass\n")

TOOLS_HELP = {
    "basic": """\
  lrl read PATH...             read files (globs ok), with line numbers
  lrl build [--select SEL]     dbt seed (if needed) + dbt run, summarised
  lrl test [--select SEL]      dbt test, summarised (failing rows are stored for querying)
  lrl sql "QUERY"              read-only SQL on the project's DuckDB database""",
    "lineage": """\
  lrl upstream MODEL.COLUMN    column-level lineage towards the sources, with each column's SQL
  lrl downstream MODEL.COLUMN  column-level lineage towards the marts
  lrl profile TABLE            per-column summary (type, nulls, distinct, min, max, avg)
  lrl diff A B [--key k1,k2]   compare two tables (row counts, rows only in one, differing columns)
  lrl snapshot TABLE           copy a table to snap.TABLE, to `lrl diff` it after a rebuild""",
}

PROMPT = """\
You are the on-call analytics engineer for a dbt project on DuckDB. The project is in {project} \
(your working directory). {built}

Incoming report:
{symptom}

Your job:
1. Find the root cause: the model whose SQL introduces the problem. It may be several layers upstream \
of the model where the symptom shows.
2. Fix it at the source: edit that model's .sql file so the whole pipeline is correct again. Do not \
patch the symptom further downstream and do not hard-code values: your fix is checked by rebuilding \
the project on different data.
3. Some reports describe a real change in the data, not a bug. If you conclude that no code is wrong, \
change nothing and submit `no_fault`.
{submit}
Rules: only edit existing .sql files under models/. Any other change inside {project} (new, deleted \
or renamed files, edits to tests, seeds, schema.yml or dbt_project.yml) fails the task. Keep scratch \
files in /tmp. Keep the fix small. There is no network access.

Tools (run them in the shell; `lrl --help` and `lrl COMMAND --help` give details):
{tools}
{git_log}"""

SUBMIT_HELP = {
    "tool": """\
4. Submit your verdict by calling the `submit` tool (required; you may call it again, the last call counts):
     submit(verdict="fault", root_cause_model="MODEL_NAME", root_cause_columns=["COLUMN1", "COLUMN2"])
     submit(verdict="no_fault")
   For a fault, name the model you fixed and the columns of that model that were wrong. Only a call to \
the tool submits: writing the call in a message does not.
""",
    "cli": """\
4. Submit your verdict (required; you may resubmit, the last submission counts):
     lrl submit --verdict fault --model MODEL_NAME --columns COLUMN1,COLUMN2
     lrl submit --verdict no_fault
   For a fault, name the model you fixed and the columns of that model that were wrong.
""",
}
SUBMIT_TOOLS_LINE = "\n  lrl submit ...               record your verdict (see above)"


# The `submit` tool server and the rollout state it shares with the task: lineagerl/env/submit_tool.py


# ---------------------------------------------------------------------- task data
class LineageData(vf.TaskData):
    task_seed: int
    settings: dict
    generator_version: str
    tools: str = "basic"
    """"basic" (read/build/test/sql/submit) or "lineage" (adds upstream/downstream/profile/diff)."""
    answer: dict
    """Hidden answer key: never in the prompt or the agent's sandbox."""
    meta: dict = {}


class LineageTaskConfig(vf.TaskConfig):
    weight_root_cause: float = 0.3
    weight_fix: float = 0.7
    rewrite_limit: float = 5.0
    rewrite_mode: str = "fail"
    """"fail" | "penalty" | "off": what a diff larger than rewrite_limit x the minimal patch does."""
    prebuild: bool = True
    """Build the project once in setup, so the agent can query it straight away."""
    submit: str = "tool"
    """"tool": the agent submits with a `submit` function tool (the spec; from 0.0.5). "cli": with
    `lrl submit` in the shell (0.0.1-0.0.4). In "tool" mode a `lrl submit` file still counts if the tool
    was never called (the gold check and the audits write the file)."""
    grade_timeout: int = 900
    """Per dbt command when grading, seconds."""

    def grade_config(self) -> G.GradeConfig:
        return G.GradeConfig(self.weight_root_cause, self.weight_fix, self.rewrite_limit, self.rewrite_mode)


@functools.lru_cache(maxsize=64)
def _generated(task_seed: int, settings_json: str) -> dict:
    return generate_task(task_seed, Settings(**json.loads(settings_json)))


def _tgz(entries: dict[str, bytes], modes: dict[str, int] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for path, data in sorted(entries.items()):
            ti = tarfile.TarInfo(path)
            ti.size, ti.mode, ti.mtime = len(data), (modes or {}).get(path, 0o644), 0
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


async def _sh(runtime: vf.Runtime, script: str, what: str, env: dict | None = None) -> vf.ProgramResult:
    res = await runtime.run(["sh", "-c", script], env or {})
    if res.exit_code != 0:
        raise RuntimeError(f"{what} failed (exit {res.exit_code}): {res.stdout[-1500:]} {res.stderr[-1500:]}")
    return res


class LineageTask(vf.Task[LineageData, LineageState, LineageTaskConfig]):
    NEEDS_CONTAINER = True

    @classmethod
    def toolsets(cls, config: LineageTaskConfig) -> list[vf.Toolset]:
        return super().toolsets(config) + ([SubmitToolset(vf.ToolsetConfig())] if config.submit == "tool" else [])

    # ------------------------------------------------------------------ helpers
    def generated(self) -> dict:
        d = self.data
        if REAL.is_real(d.settings):  # real-project task (test_real): rebuilt from its bundle, digest-checked
            if d.generator_version != REAL.REAL_VERSION:
                raise RuntimeError(f"task {d.id} was made by {d.generator_version}, this is {REAL.REAL_VERSION}")
            t = REAL.make_task(d.settings["task"])
            if files_digest(t["files"]) != d.answer["original_digest"]:
                raise RuntimeError(f"task {d.id}: rebuilt files differ from the original (bundle drift)")
            return t
        if d.generator_version != GENERATOR_VERSION:
            raise RuntimeError(f"task {d.id} was made by generator {d.generator_version}, this is {GENERATOR_VERSION}")
        t = _generated(d.task_seed, json.dumps(d.settings, sort_keys=True))
        if files_digest(t["files"]) != d.answer["original_digest"]:
            raise RuntimeError(f"task {d.id}: regenerated files differ from the original (generator drift)")
        return t

    @staticmethod
    def project_name(t: dict) -> str:
        return next(line.split(":", 1)[1].strip() for line in t["files"]["dbt_project.yml"].splitlines()
                    if line.startswith("name:"))

    async def _install(self, runtime: vf.Runtime) -> bool:
        """Pinned dbt, duckdb and sqlglot in their own venv. Skipped when an image already has exactly
        these versions there."""
        pins = {k: v for k, v in (ln.split("==") for ln in REQUIREMENTS.decode().split() if "==" in ln)
                if k in ("dbt-core", "dbt-duckdb", "duckdb", "sqlglot")}
        check = "import importlib.metadata as m, sys; sys.exit(any(m.version(k) != v for k, v in %r.items()))" % pins
        if (await runtime.run([PY, "-c", check], {})).exit_code == 0:
            return False  # pre-baked image: nothing to install
        await runtime.write(f"{LRL_DIR}/requirements.txt", REQUIREMENTS)
        await _sh(runtime, f"test -x {PY} || python3 -m venv {VENV}", "venv")
        await _sh(runtime, f"{PY} -m pip install -q --no-cache-dir --disable-pip-version-check "
                           f"-r {LRL_DIR}/requirements.txt", "pip install (dbt, duckdb, sqlglot)")
        return True

    # ------------------------------------------------------------------ lifecycle
    async def setup(self, trace: vf.Trace, runtime: vf.Runtime) -> None:
        t0 = time.time()
        installed = await self._install(runtime)
        trace.info["toolchain" if "lrl_workspace" not in trace.info else "grader_toolchain"] = (
            "installed in setup" if installed else "pre-baked in the image")
        if "lrl_workspace" in trace.info:
            return  # the grading sandbox: only dbt is needed; stage_verifier writes the grader's files
        t = self.generated()
        trace.state.model_names = sorted(rel.rsplit("/", 1)[-1][:-4] for rel in t["files"]
                                         if rel.startswith("models/") and rel.endswith(".sql"))
        cfg = {"project": PROJECT, "tools": self.data.tools, "dbt": DBT, "submission": SUBMISSION,
               "cache": "/tmp/lrl-cache"}
        entries = {f"project/{rel}": text.encode() for rel, text in t["files"].items()}
        await runtime.write(f"{PRIVATE}/project.tgz", _tgz(entries))
        await runtime.write(f"{LRL_DIR}/lrl.py", LRL)
        await runtime.write(f"{LRL_DIR}/config.json", json.dumps(cfg).encode())
        await runtime.write(LRL_BIN, f"#!/bin/sh\nLRL_CONFIG={LRL_DIR}/config.json exec {PY} {LRL_DIR}/lrl.py \"$@\"\n"
                            .encode())
        await _sh(runtime, f"mkdir -p {WORKDIR} && tar -xzf {PRIVATE}/project.tgz -C {WORKDIR} && rm {PRIVATE}/project.tgz"
                           f" && chmod 755 {LRL_BIN} && chmod -R a+rX {LRL_DIR} && chmod 700 {PRIVATE}", "write project")
        if self.config.prebuild:
            await _sh(runtime, f"cd {PROJECT} && {LRL_BIN} build", "prebuild")
        if self.data.agent_user:
            await _sh(runtime, f"id -u {AGENT_USER} >/dev/null 2>&1 || useradd -m -s /bin/bash {AGENT_USER}; "
                               f"chown -R {AGENT_USER}:{AGENT_USER} {WORKDIR}", "agent user")
        trace.info["setup_seconds"] = round(time.time() - t0, 1)

    async def finalize(self, trace: vf.Trace, runtime: vf.Runtime) -> None:
        """Runs in the AGENT's sandbox, as root, after the agent has stopped. The agent had a shell here,
        so nothing is graded here: the workspace is archived (symlinks stored as links, never followed),
        and only edits to existing models/*.sql files are kept, on trace.info."""
        t = self.generated()
        name = self.project_name(t)
        await runtime.write(SOLVER_MARKER, b"1")
        if self.data.agent_user:
            # Stop anything the agent left running, so nothing can change the workspace while it is read.
            await runtime.run(["python3", "-c", KILL_USER, self.data.agent_user], {})
        ex = " ".join(f"--exclude=project/{x}" for x in ("target", "logs", f"{name}.duckdb", f"{name}.duckdb.wal",
                                                           ".user.yml"))
        # Size first (apparent bytes, so sparse files count): an agent must not be able to fill the
        # disk with the archive and turn its own failure into an infrastructure error.
        res = await runtime.run(["sh", "-c", f"mkdir -p {PRIVATE} && chmod 700 {PRIVATE} && rm -f {PRIVATE}/final.tar; cd {WORKDIR} && "
                                 f"total=$(du -sb {ex} project | cut -f1) && echo \"size $total\" && "
                                 f"if [ \"$total\" -le {MAX_ARCHIVE_BYTES} ]; then "
                                 f"tar --anchored {ex} -cf {PRIVATE}/final.tar project "
                                 f"$( [ -e submission.json ] || [ -L submission.json ] && echo submission.json ); "
                                 f"echo \"tar $(stat -c %s {PRIVATE}/final.tar)\"; fi"], {})
        lines = dict(ln.split(" ", 1) for ln in res.stdout.strip().splitlines() if ln.startswith(("size ", "tar ")))
        if not lines.get("size", "").isdigit():
            raise RuntimeError(f"could not measure the workspace: {res.stdout[-800:]} {res.stderr[-800:]}")
        data = None
        if int(lines["size"]) <= MAX_ARCHIVE_BYTES:
            if not lines.get("tar", "").isdigit():
                raise RuntimeError(f"could not archive the workspace: {res.stdout[-800:]} {res.stderr[-800:]}")
            data = await runtime.read(f"{PRIVATE}/final.tar", 2 * MAX_ARCHIVE_BYTES)
        ws = G.collect_workspace(data, t["files"], name)
        if data is None:
            ws["violations"] = [{"kind": "workspace_too_large", "path": f"{lines['size']} bytes"}]
            st = await runtime.run(["sh", "-c", f"test -f {SUBMISSION} && test ! -L {SUBMISSION} && "
                                    f"stat -c %s {SUBMISSION}"], {})
            if st.stdout.strip().isdigit() and int(st.stdout.strip()) <= G.MAX_SUBMISSION_BYTES:
                ws["submission_raw"] = (await runtime.read(SUBMISSION, G.MAX_SUBMISSION_BYTES)).decode("utf-8", "replace")
        file_sub = G.parse_submission(ws.pop("submission_raw"))
        tool_sub = G.parse_submission(json.dumps(trace.state.submission)) if trace.state.submission else None
        sub = tool_sub or file_sub
        trace.info["lrl_workspace"] = ws
        trace.info["submission"] = sub
        trace.info["submission_source"] = "submit tool" if tool_sub else ("lrl submit" if file_sub else "none")
        trace.info["submit_tool_calls"] = trace.state.submit_calls
        trace.info["turns_used"] = trace.num_turns
        trace.info["hit_turn_cap"] = bool(trace.stop_condition in ("max_turns", "max_total_tokens",
                                                                    "max_output_tokens", "max_turn_tokens")
                                          or trace.is_truncated)
        trace.info["graded_source"] = "workspace archive: models/**/*.sql edits only"

    async def stage_verifier(self, trace: vf.Trace, runtime: vf.Runtime) -> None:
        """Grading sandbox only, after setup. Writes the grader's own projects (own seeds for both data
        seeds, own tests and config) with the accepted model edits laid over them."""
        ws, sub = trace.info["lrl_workspace"], trace.info.get("submission")
        if not G.needs_build(self.data.answer, sub, ws):
            return
        await self._check_fresh(runtime)
        t = self.generated()
        if REAL.is_real(self.data.settings):
            held = REAL.heldout_files(self.data.settings["project"])
        else:
            held = seed_files(self.data.settings["template"], self.data.answer["heldout_seed"])
        projects = G.grading_projects(t["files"], held, ws["model_edits"])
        entries = {f"{d}/{rel}": text.encode() for d, fs in projects.items() for rel, text in fs.items()}
        entries["sandbox_grade.py"], entries["canon.py"] = SANDBOX_GRADE, CANON
        await runtime.write(f"{PRIVATE}/grade.tgz", _tgz(entries))
        await _sh(runtime, f"rm -rf {GRADE_DIR} && mkdir -p {GRADE_DIR} && tar -xzf {PRIVATE}/grade.tgz -C {GRADE_DIR}",
                  "stage grader")

    async def _check_fresh(self, runtime: vf.Runtime) -> None:
        res = await runtime.run(["sh", "-c", f'test -e "{SOLVER_MARKER}" && echo shared || echo fresh'], {})
        if res.stdout.strip() != "fresh":
            # Building the agent's SQL where the agent had a shell would let it fake a pass.
            raise RuntimeError("LineageRL builds submissions only in a fresh sandbox (scoring mode 'isolated')")

    # ------------------------------------------------------------------ scoring
    @vf.metric
    async def grading(self, trace: vf.Trace, runtime: vf.Runtime | None = None) -> dict[str, float]:
        """Computes the grade exactly once (metrics run before rewards) and records it in full."""
        t0 = time.time()
        if "lrl_workspace" not in trace.info:
            raise RuntimeError("finalize did not record the workspace; cannot grade")
        ws, sub, answer = trace.info["lrl_workspace"], trace.info.get("submission"), self.data.answer
        results = None
        if G.needs_build(answer, sub, ws):
            if runtime is None:
                raise RuntimeError("grading a fix needs the grading sandbox's runtime")
            await self._check_fresh(runtime)
            tables = ",".join(G.graded_tables(answer))
            # real projects read their seeds through source(): dbt seed, run, test (see lineagerl/real)
            mode = REAL.GRADE_MODE if REAL.is_real(self.data.settings) else "build"
            res = await runtime.run(["sh", "-c", f"cd {GRADE_DIR} && {PY} sandbox_grade.py --dbt {DBT} "
                                     f"--tables {shlex.quote(tables)} --timeout {self.config.grade_timeout} "
                                     f"--mode {mode} {GRADE_DIR}/visible {GRADE_DIR}/heldout"], {})
            if res.exit_code != 0:
                raise RuntimeError(f"grader fault (exit {res.exit_code}): {res.stdout[-2000:]} {res.stderr[-1500:]}")
            out = json.loads(res.stdout.strip().splitlines()[-1])["projects"]
            results = {k: out[f"{GRADE_DIR}/{k}"] for k in G.GRADING_SEEDS}
            trace.info["graded_in_fresh_sandbox"] = True
        d = G.score(answer, sub, ws, results, self.config.grade_config())
        d["grading_seconds"] = round(time.time() - t0, 2)
        # Diagnostics only (never in reward): how much of the symptom -> root-cause path the agent inspected.
        ev = EV.evidence([n.message for n in trace.nodes], answer.get("witness_models") or [],
                         bool(d["root_cause_correct"]))
        trace.info["evidence"] = ev
        d["build_seconds"] = {k: v.get("seconds") for k, v in (results or {}).items()}
        trace.info["grade"] = d
        trace.info.setdefault("grading_log", []).append(
            {"at": time.time(), "results": results, "grade": {k: v for k, v in d.items()}})
        return {
            "success": d["success"],
            "root_cause_correct": float(d["root_cause_correct"]),
            "column_f1": d["column_f1"],
            "diff_ratio": min(d["diff_ratio"], 99.0),
            "build_failed": float(d["build_failed"]),
            "edit_violations": float(len(d["violations"])),
            "submitted": float(d["submitted"]),
            "turns_used": float(trace.info.get("turns_used", 0)),
            "hit_turn_cap": float(trace.info.get("hit_turn_cap", False)),
            "grading_seconds": d["grading_seconds"],
            "evidence_recall": ev["evidence_recall"],
            "grounded_root_cause": float(ev["grounded_root_cause"]),
        }

    @vf.reward(weight=1.0)
    async def reward(self, trace: vf.Trace) -> float:
        return float(trace.info["grade"]["reward"])

    # ------------------------------------------------------------------ gold check (vf-validate)
    async def validate(self, trace: vf.Trace, runtime: vf.Runtime) -> bool:
        """The reference patch, graded through the full isolated path, must score 1.0."""
        a = self.data.answer
        if a["verdict"] == "fault":
            patches = G.reference_patches(a)
            path = f"{PROJECT}/{patches[0]['path']}"
            fixed = G.apply_patches((await runtime.read(path, 1_000_000)).decode(), patches)
            if fixed is None:
                return False
            await runtime.write(path, fixed.encode())
            sub = {"verdict": "fault", "root_cause_model": a["root_cause_model"], "root_cause_columns": a["faulty_columns"]}
        else:
            sub = {"verdict": "no_fault", "root_cause_model": None, "root_cause_columns": []}
        await runtime.write(SUBMISSION, json.dumps(sub).encode())
        await self.finalize(trace, runtime)
        if a["verdict"] == "fault":
            await vf.grade_submission(self, trace, runtime)
        else:
            await self.grading(trace, None)
        return trace.info["grade"]["success"] == 1.0


# ---------------------------------------------------------------------- taskset
class LineageTasksetConfig(vf.TasksetConfig):
    split: str = "train"
    """"train": generated on the fly, without end (bound it with -n). Fixed sets: "test_easy",
    "test_medium", "test_hard" (in-distribution tiers), "test" (held-out template and fault types),
    "test_v2" (harder: compound faults, misleading evidence), "test_domain" (held-out template, train
    fault types, easy tier), "test_faults" (held-out fault types, train templates, easy tier) and
    "test_real" (faults planted in real open-source dbt projects; evaluation only).
    The settings below apply to "train" only; a fixed split's settings come from its manifest."""
    seed: int = 0
    """Base seed of the train stream."""
    templates: list[str] = list(TRAIN_TEMPLATES)
    fault_types: list[str] = list(SP.TRAIN_FAULT_TYPES)
    allow_heldout: bool = False
    """Allow held-out templates or fault types in "train" (off: they would leak the `test` split)."""
    tools: str = "basic"
    """"basic" or "lineage" (adds structured lineage tools)."""
    n_models: list[int] = [15, 20, 30, 50]
    fault_depth: list[int] = [1, 2, 3, 4]
    fanout: list[int] = [0, 1, 2]
    n_distractors: list[int] = [0, 2, 4]
    n_suspects: list[int] = [0, 1, 2]
    symptom_styles: list[str] = SYMPTOM_STYLES
    false_alarm_rate: float = 0.1
    agent_user: bool = True
    """Run the agent as an unprivileged user (cannot touch the tools, Python or the grader's code)."""
    image: str = IMAGE
    """Sandbox image for the agent and the grader. The default is the pre-baked Prime image (the pinned dbt
    toolchain is already installed, so setup installs nothing). With the docker runtime, pass
    "python:3.12-slim-bookworm" (setup then pip-installs the same pins) or a local build of
    lineagerl/harness/sandbox.Dockerfile."""
    task: LineageTaskConfig = LineageTaskConfig()


def make_task_data(task: dict, tools: str = "basic", agent_user: bool = True, prebuilt: bool = True,
                   split: str = "train", image: str = IMAGE, submit: str = "tool") -> LineageData:
    files_ = task["files"]
    git_log = ("A pasted git log of recent changes is in git_log.txt; it may or may not be relevant.\n"
               if "git_log.txt" in files_ else "")
    prompt = PROMPT.format(project=PROJECT, symptom=task["symptom"],
                           built="It has already been built (`lrl build`), so you can query it now." if prebuilt else "",
                           tools=TOOLS_HELP["basic"] + (SUBMIT_TOOLS_LINE if submit == "cli" else "")
                           + ("\n" + TOOLS_HELP["lineage"] if tools == "lineage" else ""),
                           submit=SUBMIT_HELP[submit], git_log=git_log)
    answer = {k: v for k, v in task["answer"].items() if k != "lineage"}
    answer["heldout_seed"] = task["spec"]["heldout_seed"]
    # Evidence-path diagnostic (after DataTrace): models on the lineage path root cause -> symptom.
    answer["witness_models"] = EV.witness_for(task["answer"].get("lineage") or {}, answer.get("root_cause_model"),
                                              answer.get("symptom_model"), task["files"])
    spec = task["spec"]
    return LineageData(
        id=task["id"], name=task["id"], prompt=prompt,
        task_seed=spec["task_seed"], settings=spec["settings"], generator_version=task["generator_version"],
        tools=tools, answer=answer,
        meta={"split": split, "n_models": spec["n_models"], "depth": answer.get("depth"),
              "fault_type": answer.get("fault_type"), "symptom_style": answer.get("symptom_style_used"),
              "template": spec["settings"]["template"], "root_cause_region": answer.get("root_cause_region"),
              "visible_seed": spec["visible_seed"], "heldout_seed": spec["heldout_seed"]},
        image=image, workdir=PROJECT,
        agent_user=AGENT_USER if agent_user else None,
        scoring=vf.ScoringConfig(mode="isolated"),
        resources=vf.TaskResources(cpu=2, memory=4, disk=5),
        timeout=vf.TaskTimeout(setup=1200, agent=3600, finalize=300, scoring=1500),
        network=vf.NetworkPolicyConfig(allow=[]),
    )


class LineageTaskset(vf.Taskset[LineageTask, LineageTasksetConfig]):
    INFINITE = True

    def load(self) -> Iterator[LineageTask]:
        c = self.config
        if c.tools not in TOOLS_HELP:
            raise ValueError(f"taskset.tools must be one of {list(TOOLS_HELP)}")
        if c.task.submit not in SUBMIT_HELP:
            raise ValueError(f"taskset.task.submit must be one of {list(SUBMIT_HELP)}")
        if c.split == REAL.SPLIT:
            yield from self._load_real()
            return
        if c.split in SP.FIXED_SPLITS:
            yield from self._load_fixed(c.split)
            return
        if c.split != "train":
            raise ValueError(f"unknown split {c.split!r}: 'train' or one of {list(SP.FIXED_SPLITS)}")
        leak = (set(c.templates) & set(HELDOUT_TEMPLATES)) | (set(c.fault_types) & set(SP.HELDOUT_FAULT_TYPES))
        if leak and not c.allow_heldout:
            raise ValueError(f"train would include held-out {sorted(leak)} (they belong to the `test` split); "
                             f"set allow_heldout to do this on purpose")
        i = 0
        while True:
            rng = random.Random(f"train:{c.seed}:{i}")
            s = Settings(template=c.templates[i % len(c.templates)], n_models=rng.choice(c.n_models),
                         fault_type=c.fault_types[(i // len(c.templates)) % len(c.fault_types)],
                         fault_depth=rng.choice(c.fault_depth), fanout=rng.choice(c.fanout),
                         n_distractors=rng.choice(c.n_distractors), n_suspects=rng.choice(c.n_suspects),
                         symptom_style=rng.choice(c.symptom_styles), false_alarm=rng.random() < c.false_alarm_rate)
            if s.false_alarm:
                s.fault_type, s.fault_depth = None, None
            seed = c.seed * 1_000_003 + i
            i += 1
            try:
                t = generate_task(seed, s)
            except Exception:  # noqa: BLE001 - a settings combination without a valid task is skipped, deterministically
                continue
            yield LineageTask(make_task_data(t, c.tools, c.agent_user, c.task.prebuild, "train", c.image, c.task.submit), c.task)

    def _load_fixed(self, split: str) -> Iterator[LineageTask]:
        c, m = self.config, SP.manifest(split)
        if m["generator_version"] != GENERATOR_VERSION:
            raise ValueError(f"split {split!r} was built with generator {m['generator_version']}, this is "
                             f"{GENERATOR_VERSION}: rebuild its manifest on purpose (scripts/make_splits.py)")
        for e in SP.stratified(m["tasks"]):
            t = generate_task(e["task_seed"], Settings(**e["settings"]))
            if t["answer"]["original_digest"] != e["digest"]:
                raise ValueError(f"{split}/{e['id']}: regenerated task differs from the manifest (generator drift)")
            yield LineageTask(make_task_data(t, c.tools, c.agent_user, c.task.prebuild, split, c.image, c.task.submit), c.task)


    def _load_real(self) -> Iterator[LineageTask]:
        c, m = self.config, REAL.manifest()
        if m["generator_version"] != REAL.REAL_VERSION:
            raise ValueError(f"{REAL.SPLIT} was built as {m['generator_version']}, this is {REAL.REAL_VERSION}")
        for e in SP.stratified(m["tasks"]):
            t = REAL.make_task(e["id"])
            yield LineageTask(make_task_data(t, c.tools, c.agent_user, c.task.prebuild, REAL.SPLIT, c.image,
                                             c.task.submit), c.task)


class LineageEnvConfig(vf.EnvConfig):
    agent: vf.AgentConfig = vf.AgentConfig(harness={"id": "bash"}, max_turns=40)


class LineageEnv(vf.Env[LineageEnvConfig]):
    async def run(self, task: vf.Task, agents: Any) -> None:
        # Safe by default: any harness with tools must be graded in a fresh sandbox. Refuse the
        # combination before the model is called, so it is recorded as an error, never as a score.
        policy = resolve_scoring(task.scoring, agents.agent.config.scoring)
        harness_id = agents.agent.harness.config.id
        if harness_id != "null" and policy.mode != "isolated":
            raise ValueError(f"harness {harness_id!r} gives the agent a shell: LineageRL requires isolated scoring "
                             f"(got {policy.mode!r}); do not override --env.agent.scoring.mode")
        await agents.agent.run(task)


__all__ = ["LineageTaskset", "LineageEnv", "make_task_data", "LineageData", "LineageTask"]
