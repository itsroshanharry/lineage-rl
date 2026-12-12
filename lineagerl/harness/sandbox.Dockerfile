# LineageRL sandbox image: the agent's sandbox and the grading sandbox both boot from it.
#
# It holds only the pinned toolchain (dbt-core, dbt-duckdb, duckdb, sqlglot in /opt/lrl/venv) and the
# unprivileged `agent` user. No task files, no answers and no grader state are baked in: each task's
# project, the `lrl` tool and the grader's files are still written by the taskset at run time, so one
# image serves every task. Setup detects the pinned versions in the venv and skips the pip install,
# so nothing is downloaded while a task runs.
#
# Build context: lineagerl/harness (small: this file, lrl.py and the requirements).
#   docker build -f lineagerl/harness/sandbox.Dockerfile -t lineagerl-sandbox:<tag> lineagerl/harness
#   cd lineagerl/harness && prime images push lineagerl-sandbox:<tag> --dockerfile sandbox.Dockerfile
FROM python:3.12-slim-bookworm

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 DO_NOT_TRACK=1 DBT_SEND_ANONYMOUS_USAGE_STATS=false

COPY requirements-sandbox.txt /opt/lrl/requirements.txt
RUN python3 -m venv /opt/lrl/venv \
 && /opt/lrl/venv/bin/python -m pip install -q -r /opt/lrl/requirements.txt \
 && /opt/lrl/venv/bin/dbt --version \
 && useradd -m -s /bin/bash agent \
 && chmod -R a+rX /opt/lrl
