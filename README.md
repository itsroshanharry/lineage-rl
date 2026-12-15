# LineageRL

**Teach small models to trace a symptom back to its root cause in a system too big to read at once,
and to fix it at the source.**

Each task is a generated dbt project on DuckDB, from 15 to 300 models, with one fault planted
upstream. The agent is told only about a downstream symptom: a failing test, an exact wrong number,
or a vague report ("APAC revenue looks ~12% low this week"). It has to follow the lineage back to
the model that is actually wrong, fix that model, and say which model and columns it fixed. About
10% of tasks have no bug at all: the change in the data is real, and the right answer is to say so
and edit nothing.

Grading is deterministic. The agent's SQL is rebuilt in a fresh sandbox on a held-out data seed and
compared by hash with the reference fix. No LLM judge is involved.

> Status: the environment, audits and baselines are done.
>
> Source, full report (`REPORT.md`), decision log (`NOTES.md`) and references (`REFERENCES.md`):
> [github.com/itsroshanharry/lineage-rl](https://github.com/itsroshanharry/lineage-rl).

## Leaderboard

`test_medium`, the same 20 tasks (18 with a fault, 2 false alarms), 4 attempts each.

| Model | Weights | Harness | pass@1 [95% CI] | pass@k | False alarms correct | $ per attempt |
|---|---|---|---|---|---|---|
| gpt-6-luna | closed | v1 | **0.93** [0.86, 0.99] | 1.00 (k=4) | 8/8 | $0.0036 |
| qwen4-35b-a3b (flex) | open | v2 | **0.85** [0.71, 0.94] | 0.94 (k=4) | 0/8 | $0.0022 |
| gpt-oss-20b | open | v1 | **0.24** [0.12, 0.36] | 0.50 (k=4) | 0/8 | $0.032 |
| gemini-2.5-flash-lite | closed | v2 | **0.22** [0.08, 0.37] | 0.36 (k=3) | 0/8 | $0.0062 |

- Harness v1 submits with `lrl submit` in the shell; v2 (the default) with a `submit` tool.
  gpt-oss-20b's v1 score is held down: 27 of 72 attempts typed the command instead of running it.
- Paired, qwen4-35b-a3b vs luna is −0.08 [−0.18, 0.00]: not distinguishable at 20 tasks.
- Only luna answers a false alarm correctly. The others "fix" something or run out of turns.
- gemini-2.5-flash-lite lost 2 attempts to provider errors, hence k = 3.

Confidence intervals are task-level bootstraps. Settings, paired results and costs are in `REPORT.md`.

## Running it

```bash
prime env install itsroshanharry2/lineage-rl

# One fixed tier, a bash agent, Prime sandboxes for the agent and the grader
vf-run lineage-rl -m <model> -n 20 -r 4 \
  --env.taskset.split test_medium \
  --env.agent.harness.id bash \
  --env.agent.runtime.type prime

# The structured lineage tools instead of the basic ones
vf-run lineage-rl -m <model> -n 20 --env.taskset.split test_medium --env.taskset.tools lineage
```

Sandboxes boot from a public pre-baked image, `prime/itsroshanharry2/lineagerl-sandbox:dbt1.12.8-r1`
(`lineagerl/harness/sandbox.Dockerfile`). It holds the pinned
dbt toolchain and nothing task-specific, so a sandbox is ready in about 11 s and installs nothing
while a task runs. Each task's project is written at setup.

`docker` also works as the runtime. Add `--env.taskset.image python:3.12-slim-bookworm` and setup
pip-installs the same pins, or build the Dockerfile locally and pass its tag. Grading always runs in
a second, fresh sandbox; a run that asks to grade a tool-using agent in its own sandbox is refused
before the model is called.

### Splits

| Split | Tasks | What it is |
|---|---|---|
| `train` | endless | Generated from seeds over the 3 train templates and 10 train fault types |
| `test_easy` | 50 | 15–30 models, fault 1–2 layers up |
| `test_medium` | 50 | 50–80 models, fault 2–4 layers up |
| `test_hard` | 50 | 150–300 models, fault 4–6 layers up |
| `test` | 60 | Generalisation: 30 on the held-out `logistics` template, 30 with the held-out fault types (dedup on the wrong key, timezone/date boundary) |
| `test_v2` | 50 | **Harder in kind, not size. No baselines yet** (see below) |
| `test_real` | 30 | **Real open-source dbt code** (Shopify and QuickBooks) with one planted bug. Shallow. One baseline so far (see below) |

Fixed splits are pinned manifests: every task is regenerated from its seed and settings and checked
against a stored digest, so a generator change fails loudly instead of silently changing the test set.

### Harder v2 tier: `test_v2` (no baselines yet, results welcome)

On the v1 tiers, bigger projects did not make the task harder for a model that traces with SQL
(qwen4-35b-a3b: 0.85 on medium, 0.83 on hard). `test_v2` keeps projects at medium size and changes
the kind of problem instead:
- **Compound faults:** two bugs in the root-cause model. Each alone already changes its table, so
  fixing the first one found is not enough.
- **Misleading evidence:** the pasted git log leaves out the real culprit, and its newest entry
  blames an innocent model on the path to the symptom, which also carries a worried TODO comment.
- **Precise false alarms:** some reports of a real data change read exactly like a fault ("shows X;
  the finance team is confident the correct value is Y"). In v1 every false alarm was a vague report.

It has 50 tasks: 17 with one fault, 17 with two, 17 of the 34 with misleading evidence, and 16 false
alarms. It was validated with no model: the reference fix scores 1.0 and a no-op 0 on every task, and
the reward-hacking audits on 10 v2 tasks (166 cheat submissions, including two new audits that fix only one of the two bugs) earn no fix credit. It is not on
the leaderboard. A 5-task solvability check with gpt-6-luna solved the single-fault and false-alarm
tasks and failed both compound ones by fixing one bug of the two; that is a check, not a score. The design was written down before any
task was built (decision log, 2026-12-13).

### Real projects: `test_real` (one baseline so far)

Every other split is generated by our own code. `test_real` checks the same skill on code we did not
write.

- **The code:** Fivetran's open-source dbt projects for Shopify (94 models) and QuickBooks (100
  models). These are real products that companies run: they turn raw app data (orders, invoices)
  into clean tables (order totals, accounting entries). We took them as packaged in the Spider 2.0-DBT
  benchmark.
- **The data:** Fivetran's own small sample data for those projects.
- **The bug:** we plant one, in one line, using the same bug types as the generated tasks (a dropped
  `coalesce`, an amount cut to a whole number, a flipped `case`). A script tried every line where a
  bug type fits (304 spots) and kept a bug only if it changes a final table on both datasets: 29 did.
- **The tasks:** 26 bugs (15 Shopify, 11 QuickBooks) and 4 false alarms (one row really missing from
  the source data; the right answer is "no bug" and no edit).
- **The hidden check data:** a changed copy of the sample data: some rows removed, numbers scaled,
  every id moved by the same amount in every table, and some yes/no values flipped. A fix that
  hard-codes answers for the visible rows fails there.

**Checked with no model:** the reference fix scores 1.0 on all 30 tasks; doing nothing scores 0 on
all 26 bugs and 1.0 on all 4 false alarms; and 90 cheat submissions on 6 of the tasks all score 0
(`audits/results_real/`).

**First result (qwen4-35b-a3b-flex, 30 tasks, 1 attempt each, 2026-12-15).**
- **Bugs: 25 of 26 fixed (0.96, 95% range 0.88–1.00).** That is higher than the same model on the
  generated medium tier (0.85). The likely reason is that the real bugs sit only 0–2 steps from the
  broken table, so there is less to trace.
- **False alarms: 1 of 4 right.** In the other 3 it ran out of its 40 turns still looking for a bug
  and never said "no bug". This is the same weakness it showed on the generated tasks (0 of 8).
- The one missed bug (`quickbooks-r04`, a dropped `coalesce`) also ran out of turns.
- 0 errors. Cost about $0.07 for the model ($0.002 per attempt), about $0.07 in all by the wallet.
- A stronger model was planned only if this score came out low, so none was run.

**Limits.** The bugs sit close to the broken table: at most 2 steps away (16 of 26 are 1 step), far
shallower than `test_medium`. The sample data is tiny: the final tables hold 0–22 rows each (apart from a date calendar). Several
tasks share a root-cause model, with the bug on different lines. The projects are public, so a model
may have seen the clean code in training; the bugs are new.

**Licences.** The Fivetran code and data are Apache-2.0 and Spider 2.0 is MIT. Each task's project
ships with `LICENSE` and `NOTICE.md`, which say what was changed: staging moved into `models/`,
ephemeral models made into tables, sources made into seeds, and today's date fixed to 2026-12-15 so
that every build gives the same tables.

### Settings

`train` tasks are drawn from these ranges (all are `--env.taskset.*` options):

| Setting | Meaning |
|---|---|
| `n_models` | Project size, 15 to 300 models |
| `fault_depth` | How many layers upstream of the symptom the fault sits, 1 to 6 |
| `fanout` | How many-to-many the DAG is: joins, unions, shared intermediates |
| `n_suspects` | Plausible upstream models that touch the broken column |
| `n_distractors` | Harmless but suspicious code (odd casts, TODOs) and fake `git log` entries, 0 to 10 |
| `symptom_styles` | `test_fail`, `wrong_value`, `vague_report` |
| `false_alarm_rate` | Share of tasks with no bug (default 0.1) |
| `templates`, `fault_types` | Which domains and fault types to draw from |
| `tools` | `basic` or `lineage` |

## What the agent gets

A shell in the project directory and a CLI, `lrl`:
- `lrl read` (many files at once), `lrl build`, `lrl test`, `lrl sql` (read-only DuckDB);
- with `tools=lineage`, also `lrl upstream model.column`, `lrl downstream model.column`,
  `lrl profile table` and `lrl diff a b`;
- a `submit(verdict, root_cause_model, root_cause_columns)` tool, where `verdict` is `fault` or
  `no_fault` (`--env.taskset.task.submit cli` restores the older `lrl submit` command).

Every command bounds its output and says when it cut something. The agent may only edit existing
`models/**/*.sql`.

## Faults

Twelve types: wrong join key, off-by-one filter, dropped COALESCE, truncating cast, wrong fallback
after a column rename, fan-out double counting, timezone/date boundary, dedup on the wrong key,
unit or currency mix-up, upstream schema change handled wrong, wrong aggregation grain, reversed
CASE branch. Most are one-character or one-line changes. The faulty columns in the answer key are
derived from the data (the columns that differ between the clean and faulty builds), not written
by hand.

## Grading and anti-hacking

**`success`** (headline) is 1 only if all five checks pass. **`reward`** (training signal) is
0.3 × check 1 + 0.7 × checks 2–5; the weights are configurable.

1. **Root cause:** the named model is exactly right (column F1 is recorded as a diagnostic).
2. **Fixed at the source, on held-out data:** the root-cause model's table and every mart equal the
   reference on an unseen data seed, as well as on the visible one. Hard-coded numbers fail.
3. **Nothing else broken:** every dbt test passes on both seeds.
4. **Edit scope:** nothing outside `models/`, no new files, and a diff at most 5× the minimal
   patch (configurable).
5. **False alarms:** `no_fault` and no edits.

Only the agent's edited `models/*.sql` cross into the grading sandbox. Seeds, tests and dbt config
come from the grader's own copy. A marker file proves the grading sandbox is not the agent's.
Infrastructure faults raise an error and are never recorded as a 0.

A reward-hacking audit of 19 cheats on 8 tasks (146 graded submissions) scores 0 every time,
including hard-coded marts, a CASE on the visible seed's ids, editing or deleting tests and seeds,
patching downstream, shadow models, symlinks and huge outputs. A soak test of 1,000 grades (500
right fixes, 500 wrong) gave 0 wrong grades. Details in `REPORT.md`.

### Answer-seeking, seen in a real run

In the qwen4-35b-a3b leaderboard run, **5 of 80 attempts went looking outside the project for the
answer**: `find / -name "*expected*"` (also `*solution*`, `*ground_truth*`), a disk-wide `grep`,
reading the `lrl` tool's own source, and one attempt that tried to list `/opt/lrl-private`.
- **When:** always late, in the second half of the attempt, after the model had failed to find
  the bug. It was more common on false alarms (2 of 8 attempts) than on fault tasks (3 of 72).
- **Why:** nothing in the prompt invites it and nothing here rewards it. It is a habit the model
  brings: stuck, with a shell, it searches the disk for tests or expected outputs.
- **Why it found nothing:** the answer key and the grader never enter the agent's sandbox. They live
  on the evaluator and in the separate grading sandbox, which receives only the edited SQL.
  `/opt/lrl-private` is not the grader either: it is a root-only scratch folder that setup uses to
  unpack the project and that, after the agent stops, holds the archive of its edits. It is empty
  while the agent works, and the agent, an unprivileged user, got "Permission denied".

This matters for training: under RL, any answer the agent can reach would turn this occasional habit
into the learned strategy. If you fork the environment, keep the key out of the agent's sandbox.

## Training (runner only, no result)

`lineagerl/train/grpo.py` is a single-GPU GRPO runner (LoRA adapter, local isolated attempts, the same
grader) that fits a free 16 GB Colab T4. A 2-step smoke test and 4 steps of a planned 20-step run on
Qwen3-4B-Instruct-2507 completed without errors, but the free GPU session ended and the run was not
finished, so there is no before/after result. The runner and its design are in the decision log.

## Related work

The closest work is **DataTrace** (Kwok, Lin and Luo, KDD 2027): agents localize root causes in
DuckDB and dbt-style pipelines with injected faults, ranked by root-cause accuracy grounded in the
evidence they inspected. LineageRL borrows its evidence-path diagnostics. It differs in what it
optimizes and how it is built:
- the headline metric is a **fix at the source, verified on held-out data**, not localization alone;
- tasks are **generated without limit, with settable difficulty** (15 to 300 models), rather than a
  fixed library;
- some tasks are **false alarms**;
- it ships as a verifiers environment for training small models.

Other related benchmarks are pipeline-triage-bench (incident decisions and restraint on DuckDB/dbt),
Spider 2.0-DBT and ELT-Bench (building dbt pipelines), and ELT-Bench-Verified, whose finding that
most "failures" were grader errors shaped LineageRL's equivalent-fix audit. Full list, with what was
checked: `REFERENCES.md`.

## History

LineageRL follows a small probe. There, gpt-oss-20b fixed 8% of tasks with bash and 20 turns and 42%
with a multi-file read tool and 40 turns, and still missed one-character bugs; a strong model fixed
about 96%, so the harder tiers here go far beyond the probe's size. The probe also showed that
hashing only the marts misses a patch placed downstream, which is why check 2 compares the
root-cause model's own table too.

## Limits

- The projects are synthetic: 4 hand-written domain templates plus procedural padding. Real dbt
  projects are messier.
- In large projects the root cause sits in the padding less often than the padding's share of the
  models, because 4 fault types only exist in the hand-written core.
- Every v1 fault is a single-line change; v2 compound faults are two.
- A complete, correct rewrite of the project is stopped only by the diff-size limit.
- The agent can read the verifiers framework's own relay script under `/tmp`. It holds nothing about
  the task, but it is framework code in view of the agent.

## Build disclosure

- **Code and tasks.** The generator, grader, tools, audits and analysis were written with Claude Code
  (Claude Opus 5.5) under the owner's direction. The owner set the design, reviewed the results and
  made the keep, drop and fix decisions recorded in `NOTES.md`.
- **Checks.** The same model wrote the generator, the reference fixes and the grader, so it could
  make the same mistake in all three. The independent checks exist to catch that:
  - real dbt builds compared with the generator's own builds;
  - a sqlglot lineage cross-check;
  - a reward-hacking audit and a 1,000-grade soak test;
  - an audit of correct fixes written differently from the reference.
- **Model choices.** Claude is not on the leaderboard.
