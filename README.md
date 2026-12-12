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

> Status: Phases 1–4 of the build are done or nearly done; model baselines have not run yet. See
> [`REPORT.md`](REPORT.md).

## Leaderboard

*No model results yet.*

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
([`lineagerl/harness/sandbox.Dockerfile`](lineagerl/harness/sandbox.Dockerfile)). It holds the pinned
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

Fixed splits are pinned manifests: every task is regenerated from its seed and settings and checked
against a stored digest, so a generator change fails loudly instead of silently changing the test set.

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
- `lrl submit --model M --columns a,b --verdict fault|no_fault`.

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
right fixes, 500 wrong) gave 0 wrong grades. Details in [`REPORT.md`](REPORT.md).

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
checked: [`REFERENCES.md`](REFERENCES.md).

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
- Every planted fault is a single-line change.
- A complete, correct rewrite of the project is stopped only by the diff-size limit.

## Build disclosure

- **Code and tasks.** The generator, grader, tools, audits and analysis were written with Claude Code
  (Claude Opus 5.5) under the owner's direction. The owner set the design, reviewed the results and
  made the keep, drop and fix decisions recorded in [`NOTES.md`](NOTES.md).
- **Checks.** The same model wrote the generator, the reference fixes and the grader, so it could
  make the same mistake in all three. The independent checks exist to catch that:
  - real dbt builds compared with the generator's own builds;
  - a sqlglot lineage cross-check;
  - a reward-hacking audit and a 1,000-grade soak test;
  - an audit of correct fixes written differently from the reference.
- **Model choices.** Claude is not on the leaderboard.
