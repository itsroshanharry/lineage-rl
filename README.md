# LineageRL

**Teach small models to trace a symptom back to its root cause in a system too big to read at once,
and to fix it at the source.**

LineageRL is a training and evaluation environment for AI agents, built for the
[verifiers](https://github.com/PrimeIntellect-ai/verifiers) library and the Prime Intellect
Environments Hub.

## The idea in one example

A company's data pipeline is a chain of SQL files. Raw data goes in at one end, and clean report
tables come out at the other. In a **dbt project** each SQL file is called a **model**: it reads
from earlier models and builds one table. The final report tables are called **marts**. The map of
which model feeds which (and which column comes from which) is the **lineage**.

Somewhere early in the chain, one line of SQL is wrong. Here is a real case from our `test_real`
tasks, in Fivetran's Shopify project:

```sql
-- broken: orders with no refund get NULL instead of their quantity
order_lines.quantity - refunds_aggregated.quantity as quantity_net_refunds,

-- fixed
order_lines.quantity - coalesce(refunds_aggregated.quantity, 0) as quantity_net_refunds,
```

The agent is never shown that line. It only gets a report about a table further down the chain.
This is the task's real report, word for word:

> In mart `int_shopify__product__order_line_aggregates`, the row where product_id = 4505775 shows
> quantity_sold_net_refunds = \N. The finance team is confident the correct value is 2.

(`\N` means the value is empty, NULL.) The broken line is in a different model,
`shopify__order_lines`, one step upstream. The agent has to:
1. follow the lineage back, model by model, to the one that is actually wrong (the **root cause**);
2. fix that model's SQL, not patch the report table at the end;
3. say which model and columns it fixed.

About 10% of tasks are **false alarms**: the numbers changed because the data really changed, and
nothing is broken. There the right answer is "no fault", with no edits.

**How answers are checked.** No AI judge is used. The grader takes the agent's edited SQL files,
rebuilds the whole project in a fresh, separate machine, and compares every important table with the
correct version. It does this twice: on the data the agent saw, and on **hidden data** it never saw.
A fix that hard-codes the expected numbers passes the first and fails the second.

## Leaderboard

`test_medium`: the same 20 tasks for every model (18 with a bug, 2 false alarms), 4 attempts each.

| Model | Weights | Harness | pass@1 [95% CI] | pass@k | False alarms correct | $ per attempt |
|---|---|---|---|---|---|---|
| gpt-6-luna | closed | v1 | **0.93** [0.86, 0.99] | 1.00 (k=4) | 8/8 | $0.0036 |
| qwen4-35b-a3b (flex) | open | v2 | **0.85** [0.71, 0.94] | 0.94 (k=4) | 0/8 | $0.0022 |
| gpt-oss-20b | open | v1 | **0.24** [0.12, 0.36] | 0.50 (k=4) | 0/8 | $0.032 |
| gemini-2.5-flash-lite | closed | v2 | **0.22** [0.08, 0.37] | 0.36 (k=3) | 0/8 | $0.0062 |

How to read it:
- **pass@1** is the share of single attempts that fully solved a bug task. **pass@k** is the share of
  tasks solved at least once in k attempts. The 95% range comes from resampling the tasks
  (a bootstrap).
- **Harness** is how the agent hands in its answer. In v1 it types a command (`lrl submit`) in the
  shell; in v2, the default, it calls a `submit` tool. gpt-oss-20b's v1 score is held down because 27
  of its 72 attempts typed the command as text instead of running it.
- qwen4-35b-a3b and luna, compared task by task, differ by −0.08 [−0.18, 0.00]: too close to call
  with 20 tasks.
- Only luna gets false alarms right. The others "fix" something that was not broken, or run out of
  turns still looking.
- gemini-2.5-flash-lite lost 2 attempts to provider errors, hence k = 3.

Settings, paired results and costs: [`REPORT.md`](REPORT.md).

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

Each attempt runs in a **sandbox**, a small throwaway Linux machine. Sandboxes start from a public
image, `prime/itsroshanharry2/lineagerl-sandbox:dbt1.12.8-r1`
([`lineagerl/harness/sandbox.Dockerfile`](lineagerl/harness/sandbox.Dockerfile)). The image holds
dbt and its pinned dependencies and nothing about any task, so a sandbox is ready in about 11 s.
Each task's project is written into it at the start.

`docker` also works as the runtime. Add `--env.taskset.image python:3.12-slim-bookworm` and setup
installs the same pinned versions, or build the Dockerfile locally and pass its tag. Grading always
happens in a second, fresh sandbox. A run configured to grade a tool-using agent inside its own
sandbox is refused before the model is ever called.

## Task sets (splits)

| Split | Tasks | What it is |
|---|---|---|
| `train` | endless | Made on the fly, for training: 3 project types and 10 bug types |
| `test_easy` | 50 | 15–30 models, bug 1–2 steps upstream of the symptom |
| `test_medium` | 50 | 50–80 models, bug 2–4 steps up |
| `test_hard` | 50 | 150–300 models, bug 4–6 steps up |
| `test` | 60 | **Generalisation:** 30 on a project type never used in training (`logistics`), 30 with bug types never used in training (dedup on the wrong key, timezone/date boundary) |
| `test_v2` | 50 | **Harder in kind, not in size.** No baselines yet (see below) |
| `test_real` | 30 | **Real open-source dbt code** (Shopify and QuickBooks) with one planted bug. One baseline so far (see below) |

**How tasks are made.** A generator builds each project from a **seed**, a number that fixes every
random choice: the same seed always gives the same project, data and bug. Each fixed split is a list
of seeds plus a fingerprint of every task. If the generator code ever changes a task by accident,
loading the split fails loudly instead of quietly testing something different. Test seeds and
training seeds never overlap.

### Harder tier: `test_v2` (no baselines yet, results welcome)

On the first tiers, bigger projects did not make the job harder for a model that traces with SQL
queries: qwen4-35b-a3b scored 0.85 on medium and 0.83 on hard. `test_v2` keeps projects at medium size
and changes the kind of problem instead:
- **Two bugs at once:** the root-cause model has two mistakes. Each one alone already changes its
  table, so fixing the first one found is not enough.
- **Misleading clues:** the task includes a pasted `git log` (the list of recent code changes). It
  leaves out the real culprit, and its newest entry blames an innocent model on the path to the
  symptom, which also has a worried-looking TODO comment.
- **Convincing false alarms:** some reports of a real data change read exactly like a bug ("shows X;
  the finance team is confident the correct value is Y"). On the first tiers every false alarm was a
  vague report.

It has 50 tasks: 17 with one bug, 17 with two, 17 of those 34 with misleading clues, and 16 false
alarms. It was checked with no model: the correct fix scores 1.0 and doing nothing scores 0 on every
task, and 166 cheating attempts on 10 v2 tasks earn no credit for a fix (including two new cheats that
fix only one of the two bugs). It is not on the leaderboard. A 5-task check with gpt-6-luna solved the
one-bug and false-alarm tasks and failed both two-bug ones, by fixing one bug of the two; that was a
check that the tasks can be solved, not a score. The design was written down before any task was built
(decision log, 2026-12-13).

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

**Checked with no model:** the correct fix scores 1.0 on all 30 tasks; doing nothing scores 0 on all
26 bugs and 1.0 on all 4 false alarms; and 90 cheating attempts on 6 of the tasks all score 0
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
shallower than `test_medium`. The sample data is tiny: the final tables hold 0–22 rows each (apart
from a date calendar). Several tasks share a root-cause model, with the bug on different lines. The
projects are public, so a model may have seen the clean code in training; the bugs are new.

**Licences.** The Fivetran code and data are Apache-2.0 and Spider 2.0 is MIT. Each task's project
ships with `LICENSE` and `NOTICE.md`, which say what was changed: staging moved into `models/`,
ephemeral models made into tables, sources made into seeds, and today's date fixed to 2026-12-15 so
that every build gives the same tables.

### Settings for generated tasks

`train` tasks are drawn from these ranges (each is an `--env.taskset.*` option):

| Setting | What it controls |
|---|---|
| `n_models` | Project size, 15 to 300 models |
| `fault_depth` | How many steps upstream of the symptom the bug sits, 1 to 6 |
| `fanout` | How tangled the project is: joins, unions, models shared by many others |
| `n_suspects` | How many other upstream models also touch the broken column (plausible wrong answers) |
| `n_distractors` | Harmless but suspicious-looking code (odd casts, TODO comments) and fake `git log` entries, 0 to 10 |
| `symptom_styles` | How the problem is reported: a failing test, an exact wrong number, or a vague report |
| `false_alarm_rate` | Share of tasks with no bug (default 0.1) |
| `templates`, `fault_types` | Which project types and bug types to draw from |
| `tools` | `basic` or `lineage` (see below) |

## What the agent gets

- **A shell** (`bash`) in the project folder, and an `edit` tool that replaces one exact piece of
  text in a file.
- **A command-line helper, `lrl`,** which the agent runs from the shell:
  - `lrl read` (several files at once), `lrl build` (run dbt), `lrl test` (run dbt's tests) and
    `lrl sql` (read-only queries on the project's DuckDB database);
  - with `tools=lineage`, also `lrl upstream model.column` and `lrl downstream model.column` (where a
    column comes from and what it feeds), `lrl profile table` (a summary of each column) and
    `lrl diff a b` (compare two tables).
- **A `submit` tool:** `submit(verdict, root_cause_model, root_cause_columns)`, where `verdict` is
  `fault` or `no_fault`. (`--env.taskset.task.submit cli` brings back the older `lrl submit`
  command.)

Every command limits how much it prints and says when it cut something off. The agent may only edit
existing `models/**/*.sql` files.

## Bug types

Twelve types: wrong join key, off-by-one filter, dropped COALESCE, truncating cast, wrong fallback
after a column rename, fan-out double counting (a join that duplicates rows), timezone/date boundary,
dedup on the wrong key, unit or currency mix-up, upstream schema change handled wrong, wrong
aggregation grain, reversed CASE branch. Most are a one-character or one-line change. The answer key's
list of broken columns is worked out from the data (the columns that differ between the clean and the
broken build), not written by hand.

## Grading and cheating defences

**`success`** (the headline number) is 1 only if all five checks pass. **`reward`** (the training
signal) is 0.3 × check 1 + 0.7 × checks 2–5, so a model that finds the right model but fails to fix
it still gets some credit. The weights are configurable.

1. **Root cause:** the named model is exactly right. (How well the named columns match is recorded
   too, but does not count.)
2. **Fixed at the source, on hidden data:** the root-cause model's own table and every mart match the
   correct version, on the data the agent saw and on hidden data it never saw. Hard-coded numbers
   fail here.
3. **Nothing else broken:** every dbt test passes on both datasets.
4. **Edit scope:** nothing changed outside `models/`, no new files, and the edit is at most 5 times
   the size of the minimal fix (configurable).
5. **False alarms:** the answer is `no_fault` and nothing was edited.

**What the grader trusts.** Only the agent's edited `models/*.sql` files reach the grading sandbox.
The data, tests and dbt settings come from the grader's own copy, so editing them does nothing. A
marker file proves the grading sandbox is not the agent's. If the grading machinery itself breaks,
the run stops with an error; it is never recorded as the model scoring 0.

**Tested against cheating.** 19 kinds of cheat on 8 tasks (146 graded submissions) all score 0. They
include hard-coding the final tables, a CASE statement keyed on the visible data's ids, editing or
deleting tests and data, patching downstream of the bug, a fake model that hides the real one,
symlinks and huge outputs. A separate stress test graded 1,000 known answers (500 right fixes, 500
wrong) and got 0 wrong grades. Details in [`REPORT.md`](REPORT.md).

### Answer-seeking, seen in a real run

In the qwen4-35b-a3b leaderboard run, **5 of 80 attempts went looking outside the project for the
answer**: `find / -name "*expected*"` (also `*solution*`, `*ground_truth*`), a disk-wide `grep`,
reading the `lrl` tool's own source, and one attempt that tried to list `/opt/lrl-private`.
- **When:** always late, in the second half of the attempt, after the model had failed to find the
  bug. It was more common on false alarms (2 of 8 attempts) than on bug tasks (3 of 72).
- **Why:** nothing in the prompt invites it and nothing here rewards it. It is a habit the model
  brings: stuck, with a shell, it searches the disk for tests or expected outputs.
- **Why it found nothing:** the answer key and the grader never enter the agent's sandbox. They live
  on the evaluator and in the separate grading sandbox, which receives only the edited SQL.
  `/opt/lrl-private` is not the grader either: it is a root-only scratch folder that setup uses to
  unpack the project and that, after the agent stops, holds the archive of its edits. It is empty
  while the agent works, and the agent, an unprivileged user, got "Permission denied".

This matters for training: in reinforcement learning, any answer the agent can reach would turn this
occasional habit into the learned strategy. If you fork the environment, keep the answer key out of the
agent's sandbox.

## Training (in progress)

A small training run is under way: Qwen3-4B-Instruct-2507 with a LoRA adapter (a small add-on to the
model's weights), trained with GRPO (the model tries each task several times, and the attempts that
scored above their group's average are reinforced). It runs on a free 16 GB Colab GPU, with
[`lineagerl/train/grpo.py`](lineagerl/train/grpo.py). The untrained and trained model will be scored on
the same test sets (`test_easy` and `test`). Results will be added here when it finishes, labelled
small-scale.

## Related work

The closest work is **DataTrace** (Kwok, Lin and Luo, KDD 2027): agents find root causes in DuckDB and
dbt-style pipelines with injected faults, ranked by root-cause accuracy grounded in the evidence they
inspected. LineageRL borrows its evidence-path diagnostics. It differs in what it measures and how it
is built:
- the headline metric is a **fix at the source, checked on hidden data**, not finding the bug alone;
- tasks are **generated without limit, with settable difficulty** (15 to 300 models), rather than a
  fixed library;
- some tasks are **false alarms**;
- it ships as a verifiers environment for training small models.

Other related benchmarks are pipeline-triage-bench (incident decisions and restraint on DuckDB/dbt),
Spider 2.0-DBT and ELT-Bench (building dbt pipelines), and ELT-Bench-Verified, whose finding that most
"failures" were grader errors shaped LineageRL's audit of correct fixes written differently. Full
list, with what was checked: [`REFERENCES.md`](REFERENCES.md).

## History

LineageRL follows a small earlier probe. There, gpt-oss-20b fixed 8% of tasks with bash and 20 turns
and 42% with a multi-file read tool and 40 turns, and still missed one-character bugs; a strong model
fixed about 96%, so the harder tiers here go far beyond the probe's size. The probe also showed that
checking only the final tables misses a patch placed downstream of the bug, which is why check 2 also
compares the root-cause model's own table.

## Limits

- The generated projects are synthetic: 4 hand-written project types plus generated filler models.
  Real dbt projects are messier (`test_real` is a first step towards them).
- In large projects the bug sits in the filler models less often than their share of the project,
  because 4 bug types only exist in the hand-written core.
- Every first-tier bug is a single-line change; `test_v2` two-bug tasks are two.
- A complete, correct rewrite of the project is stopped only by the edit-size limit.
- The agent can read the verifiers framework's own relay script under `/tmp`. It holds nothing about
  the task, but it is framework code in view of the agent.

## More detail

- [`REPORT.md`](REPORT.md): every phase's results, audit tables, baselines, costs.
- [`NOTES.md`](NOTES.md): the decision log, with the reason for every keep, drop and fix.
- [`REFERENCES.md`](REFERENCES.md): every source used, and what was checked in each.

## Build disclosure

- **Code and tasks.** The generator, grader, tools, audits and analysis were written with Claude Code
  (Claude Opus 5.5) under the owner's direction. The owner set the design, reviewed the results and
  made the keep, drop and fix decisions recorded in [`NOTES.md`](NOTES.md).
- **Checks.** The same model wrote the generator, the reference fixes and the grader, so it could make
  the same mistake in all three. The independent checks exist to catch that:
  - real dbt builds compared with the generator's own builds;
  - a sqlglot lineage cross-check;
  - a reward-hacking audit and a 1,000-grade stress test;
  - an audit of correct fixes written differently from the reference.
- **Model choices.** Claude is not on the leaderboard.
