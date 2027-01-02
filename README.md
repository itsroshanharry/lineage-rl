# LineageRL

**An RL environment for tracing a wrong number in a data pipeline back to the model that causes it,
and fixing it there.** It teaches small models to trace a symptom to its root cause in a system too
big to read at once, and to fix it at the source.

Each task is a dbt project on DuckDB with one bug planted upstream. The agent sees only a downstream
symptom: a failing test, a wrong number, or a vague report ("APAC revenue looks ~12% low this week").
It has to follow the lineage back, fix the model that is actually wrong, and say which one. About 10%
of tasks have no bug: the data really changed, and the right answer is to say so and edit nothing.

Tasks are **procedurally generated from seeds**, without limit and with settable difficulty: 15 to
300 models, and the bug 1 to 6 layers upstream of the symptom. Training and test tasks come from
disjoint seed ranges. There are also fixed test splits, and 30 tasks on real open-source dbt
projects. Grading is deterministic: the agent's SQL is rebuilt on hidden data and compared by
hash with a reference fix. No LLM judge is involved.

**At a glance**
- **Leaderboard (`test_medium`, bug tasks):** gpt-6-luna 0.93, qwen4-35b 0.85, gpt-oss-20b 0.24. Only luna gets the false alarms right.
- **Training:** a small GRPO run (Qwen3-4B, $11.91 on Modal) raised pass@1 from 0.03 to 0.14 on new tasks of the kinds it trained on (p = 0.006). On 100 tasks from a held-out domain it transferred a little: 0.058 → 0.102 (p = 0.04). Held-out bug types showed no change.
- **Grading holds up:** every cheat in a 146-submission audit scores 0, and a 1,000-grade soak test gave 0 wrong grades.

Source, full report (`REPORT.md`) and decision log (`NOTES.md`):
[github.com/itsroshanharry/lineage-rl](https://github.com/itsroshanharry/lineage-rl)

## Sample task: billed revenue is too low

`test_easy` task `saas_billing-7000000019`, chosen as a clear example: the base model failed both of
its attempts and the step-20 model solved both.

**Setup.** A SaaS billing project of 19 dbt models (staging → intermediate → marts), built on DuckDB
from seeded accounts, plans, subscriptions, invoices and exchange rates. The agent has a shell in the
project, the `lrl` CLI (`read`, `build`, `test`, `sql`) and a `submit` tool. It has 40 turns and no
network.

**The report it gets:**

> In mart `monthly_billings`, the row where invoice_date = 2024-10-17 shows billed_usd = 710.1.
> The finance team is confident the correct value is 1082.19.

**Where the bug is:** two models upstream of the mart.

```
monthly_billings        mart: where the wrong number shows
└─ int_invoices_paid
   └─ int_invoices_usd  the bug: the exchange rate is applied in the wrong direction
```

```diff
-    cast(i.net_amount / fx.rate_to_usd as decimal(14, 2)) as amount_usd
+    cast(i.net_amount * fx.rate_to_usd as decimal(14, 2)) as amount_usd
```

One character. It changes 5 of the project's marts.

**What makes it hard.**
- The symptom and the bug are in different files.
- The tempting move is to patch the mart where the number shows. Grading catches that: the agent's SQL
  is rebuilt on a second, unseen dataset, and the root-cause model's own table and every mart must
  match the reference there.

**What a model did, before and after training.**
- **Base Qwen3-4B** read the mart and a few staging models, but never opened `int_invoices_usd`. It
  changed `sum(amount_usd)` to `sum(gross_amount)` in `monthly_billings`, and named the mart as the
  root cause. That is a patch on the symptom: score 0.
- **The same model after 20 steps of RL** read down the lineage through `int_invoices_paid` to
  `int_invoices_usd`. It changed `/` to `*` and submitted `int_invoices_usd` / `amount_usd`: score 1.

## Results

### Leaderboard

`test_medium`: the same 20 tasks (18 with a bug, 2 false alarms), 4 attempts each. pass@1 and pass@4
count the 18 bug tasks only; false alarms are scored in their own column.

| Model | Weights | pass@1 [95% CI] | pass@4 | False alarms correct | $ per attempt |
|---|---|---|---|---|---|
| gpt-6-luna | closed | **0.93** [0.86, 0.99] | 1.00 | 8/8 | $0.0036 |
| qwen4-35b-a3b (flex) | open | **0.85** [0.71, 0.94] | 0.94 | 0/8 | $0.0022 |
| gpt-oss-20b | open | **0.24** [0.12, 0.36] | 0.50 | 0/8 | $0.032 |
| gemini-2.5-flash-lite | closed | **0.22** [0.08, 0.37] | 0.36 (k=3) | 0/8 | $0.0062 |

- **Strong models find the root cause; the fix separates them.**
  - qwen4 names the right model 97% of the time, and loses points on fixes that fail on the hidden
    data or rewrite far more than needed.
  - All 5 of luna's failures patched a model downstream of the bug. That made the symptom go away and
    passed every dbt test, and still scored 0.
- **Only luna handles false alarms.** The others "fix" something, or run out of turns looking for a
  bug.
- **On real code** (`test_real`), qwen4 fixed 25 of 26 bugs but got only 1 of the 4 false alarms
  right.

**Notes:**
- Intervals are task-level bootstraps.
- Paired, qwen4 vs luna is −0.08 [−0.18, 0.00].
- luna and gpt-oss-20b used harness v1, which submits with a shell command. 27 of gpt-oss-20b's 72
  attempts typed that command instead of running it, so its v1 score is held down.
- gemini lost 2 attempts to provider errors, hence k = 3.

### Difficulty curve

| Model | Easy, ~20 models (10 × 2) | Medium, ~80 (18 × 4) | Hard, ~200 (9 × 2) |
|---|---|---|---|
| gpt-6-luna | 0.95 [0.85, 1.00] | 0.93 [0.86, 0.99] | 0.78 [0.56, 1.00] |
| qwen4-35b-a3b (flex) | — | 0.85 [0.71, 0.94] | 0.83 [0.67, 1.00] |

luna falls only at hard. qwen4 doesn't fall at all: a model that traces with SQL isn't slowed down by
a bigger project. That finding led to `test_v2`, which is harder in kind rather than size.

### Do better tools help?

The same 10 `test_hard` tasks and the same model (qwen4-35b-a3b). The only difference is the command
set: `basic` (read, build, test, sql) or `lineage` (also upstream, downstream, profile, diff).

| Tools | pass@1 [95% CI] | pass@2 | pass^2 | Root cause | Turn cap | Mean turns | False alarms | $ per attempt |
|---|---|---|---|---|---|---|---|---|
| basic | 0.83 [0.67, 1.00] | 1.00 | 0.67 | 0.94 | 0.11 | 24.9 | 0/2 | $0.0023 |
| lineage | 0.89 [0.67, 1.00] | 0.89 | 0.89 | 1.00 | 0.06 | 23.3 | 0/2 | $0.0021 |

- **No measurable difference:** paired +0.06 [−0.11, 0.22].
  - The tools were used: 16 of 20 lineage attempts called them, mostly `upstream`.
  - The model already found the root cause with SQL. Its failures were in the fix, which tools don't
    address.
- **Tools don't help a model decide to stop.** Every false alarm hit the turn cap with both sets.

### Training: Qwen3-4B with GRPO (small-scale)

Does training on this environment change what a model does? A small run says yes, for tasks like the
ones it trained on.

| Setup | |
|---|---|
| Model | Qwen3-4B-Instruct-2507 with a LoRA adapter (r 16, every linear layer) |
| Algorithm | GRPO: reward minus the group mean as the advantage, one on-policy update per step, and truncated importance sampling against vLLM's sampled-token log-probs |
| Training tasks | Procedurally generated `train` tasks, easy tier: 160 in all, a new batch every step. Seeds are disjoint from the test splits, and no held-out domain or bug type was drawn |
| Batch | Steps 0–19: 4 tasks × 4 attempts. Steps 20–39: 4 tasks × 8 attempts, because with groups of 4, 50 of 80 groups scored all the same and gave no learning signal |
| Reward | 0.3 × root cause named + 0.7 × fix checks passed |
| Compute | One L40S on Modal, about 4 GPU-hours. No internet in the training container, and each attempt ran as its own unprivileged user |
| Cost | $11.91 for everything on Modal (GPU, CPU and memory, image builds, offline checks, both training legs and the six evals), covered by Modal's free monthly credit |

**Before vs after,** on fixed splits the model never trained on (bug tasks only):

| | Base | Step 20 | Step 40 |
|---|---|---|---|
| `test_easy` pass@1 (same kinds of task, new tasks; 49 × 2) | 0.03 | **0.14** | **0.14** |
| `test_easy` pass@2 | 0.06 | 0.22 | 0.24 |
| `test_easy` tasks solved at least once (of 49) | 3 | 11 | 12 |
| `test_easy` root cause named | 0.10 | 0.24 | 0.19 |
| `test` pass@1 (held-out domain and bug types; 58 × 1) | 0.07 | 0.09 | 0.10 |
| `test_domain` pass@1 (held-out domain, train bug types; 100 × 4, step 20 100 × 2) | 0.058 | 0.075 | **0.102** |
| False alarms correct (`test_easy` 1 × 2 + `test` 2 × 1; too few to read) | 2/4 | 0/4 | 3/4 |

- **In distribution, the gain is real:** base → step 40 is +0.11 [0.04, 0.18], paired by task, with
  11 tasks better and 1 worse (p = 0.006).
- **Steps 20–40 added nothing measurable** in distribution.
- **A small transfer to a new domain:** on `test_domain` (100 `logistics` tasks with the training bug
  types, a pre-registered check), base → step 40 is +0.045 [0.010, 0.083], with 18 tasks better and
  7 worse (p = 0.04): about 40% of the in-distribution gain. The smaller `test` split was too small
  to see it, and on its 33 held-out-bug-type tasks base and step 40 each solved 2.

**What changed in behaviour** (`test_easy`, 98 attempts per model):

| | Base | Step 20 | Step 40 |
|---|---|---|---|
| Submitted | 82% | 67% | 71% |
| Edited any model | 24% | 49% | 53% |
| Rebuilt or tested after its edit (of those that edited) | 25% | 48% | 58% |
| SQL queries per attempt | 1.8 | 3.1 | 4.3 |
| Share of submissions that were correct | 4% | 21% | 20% |
| Tool calls before the first edit (median) | 11 | 14.5 | 14.5 |

- **The base model mostly submitted without fixing anything.**
- **Fewer submissions** come from two things: more attempts hit the turn cap (3% before, 8–9% after),
  and more ended without calling `submit` (15% before, 20–23% after).
- **After training it fixed, checked and then submitted.** It made a fix twice as often, rebuilt to
  check it twice as often, and its submissions were right 5× as often. It did not simply investigate
  longer before acting.
- **Every trained success is a clean fix:** a 2-line edit in the root-cause file. No attempt touched
  the answer key or the grader.

**Caveats:**
- This is one run with one seed, on a weak base model: 6% pass@2 before training, so most groups
  started at all-zero reward.
- Partial credit supplied a third of the learning signal.
- The next levers are a base model in the 10–60% band, more tasks per step, or dropping zero-signal
  groups (DAPO-style).
- Signal statistics, importance weights and both runs' configs are in `REPORT.md`.

## How it's graded

**`success`** (the headline metric) is 1 only if all five checks pass:
1. **Root cause:** the named model is exactly right. Column F1 is recorded as a diagnostic.
2. **Fixed at the source:** the root-cause model's table and every mart equal the reference fix, on
   an unseen dataset as well as the visible one. Hard-coded numbers fail.
3. **Nothing else broken:** every dbt test passes on both datasets.
4. **Edit scope:** nothing outside `models/` changes, no files are created, and the diff is at most
   5× the minimal patch.
5. **False alarms:** answered `no_fault`, with no edits.

**`reward`** (the training signal) is 0.3 × check 1 + 0.7 × checks 2–5. The weights and the 5× limit
are configurable.

**Anti-hacking:**
- **The agent's sandbox is never graded.**
  - Only its edited SQL is copied into a fresh sandbox, which uses the grader's own data, tests and
    config.
  - A marker file proves the two sandboxes are different.
  - The answer key never enters the agent's sandbox.
- **Audits:**
  - 19 kinds of cheats on 146 submissions all score 0. They include hard-coded marts, a `case` on the
    visible ids, editing or deleting tests and seeds, downstream patches, shadow models, symlinks and
    huge outputs.
  - 158 correct fixes written differently from the reference all score 1.
  - A 1,000-grade soak test (500 right fixes, 500 wrong) gave 0 wrong grades.
- **Infrastructure faults raise an error** instead of being recorded as a 0.

### Answer-seeking, seen in a real run

In the qwen4-35b-a3b leaderboard run, **5 of 80 attempts went looking outside the project for the
answer.** They ran:
- `find / -name "*expected*"`, and the same for `*solution*` and `*ground_truth*`;
- a disk-wide `grep`;
- reads of the `lrl` tool's own source;
- in one attempt, a listing of `/opt/lrl-private`.

**When and why:**
- It always happened late, after the model had failed to find the bug.
- It was more common on false alarms (2 of 8 attempts) than on bug tasks (3 of 72).
- Nothing in the prompt invites it: it's a habit the model brings to a shell when stuck.

**Why it found nothing:**
- The answer key and the grader never enter the agent's sandbox.
- `/opt/lrl-private` is a root-only scratch folder. It's empty while the agent works, and the agent,
  an unprivileged user, got "Permission denied".

**Why it matters:** under RL, any answer the agent can reach would turn this habit into the learned
strategy. If you fork the environment, keep the key out of the agent's sandbox. None of the trained
Qwen3-4B's 320 eval attempts touched the key, the runner or the hidden data.

## Splits

| Split | Tasks | What it is |
|---|---|---|
| `train` | endless | Procedurally generated from seeds: 3 domains, 10 bug types |
| `test_easy` / `test_medium` / `test_hard` | 50 each | 15–30 / 50–80 / 150–300 models; bug 1–2 / 2–4 / 4–6 layers up |
| `test` | 60 | Generalisation: 30 on a held-out domain (`logistics`), 30 with two held-out bug types (dedup on the wrong key, timezone/date boundary) |
| `test_domain` | 100 | Held-out domain only: `logistics` with the 10 train bug types, easy tier |
| `test_faults` | 50 | Held-out bug types only, on the train domains, easy tier. No baselines yet |
| `test_v2` | 50 | Harder in kind, not size (below). No baselines yet |
| `test_real` | 30 | Real open-source dbt code (below) |

There are 12 bug types, most of them one-line or one-character changes: wrong join key, off-by-one
filter, dropped `coalesce`, truncating cast, wrong fallback after a rename, fan-out double counting,
timezone boundary, dedup on the wrong key, unit or currency mix-up, schema change handled wrong, wrong
aggregation grain, reversed `case` branch.
- **Answer keys are derived from the data,** not written by hand.
- **Fixed splits are pinned by digest,** so a generator change can't silently alter a test set.

**`test_v2`** keeps projects at medium size and changes the kind of problem:
- **compound faults:** two bugs in the root-cause model, so fixing one isn't enough;
- **misleading evidence:** a git log that blames an innocent model;
- **precise false alarms:** reports that read exactly like a fault.

It was validated with no model: the reference scores 1 and a no-op 0 on every task, and 166 cheats
earn no fix credit. The design was written down before any task was built.

**`test_real`** puts one planted bug into Fivetran's open-source Shopify (94 models) and QuickBooks
(100 models) dbt projects. It has 26 bugs and 4 false alarms, checked on a perturbed copy of
Fivetran's sample data.
- Validated with no model: the reference scores 1 everywhere, and 90 cheats score 0.
- The bugs are shallow, at most 2 steps from the broken table.
- The code is Apache-2.0, and each project ships its `LICENSE` and a `NOTICE.md` listing our changes.

## Running it

```bash
prime env install itsroshanharry2/lineage-rl

vf-run lineage-rl -m <model> -n 20 -r 4 \
  --env.taskset.split test_medium \
  --env.agent.harness.id bash \
  --env.agent.runtime.type prime

# add structured lineage tools (upstream, downstream, profile, diff)
vf-run lineage-rl -m <model> -n 20 --env.taskset.split test_medium --env.taskset.tools lineage
```

**What the agent gets:**
- a shell in the project;
- `lrl read`, `lrl build`, `lrl test` and `lrl sql` (read-only DuckDB);
- with `tools=lineage`, also `lrl upstream`, `lrl downstream`, `lrl profile` and `lrl diff`;
- a `submit(verdict, root_cause_model, root_cause_columns)` tool. `--env.taskset.task.submit cli`
  swaps it for the older `lrl submit` shell command.

Every command bounds its output and says when it cut something. Only existing `models/**/*.sql` files
may be edited.

**Sandboxes:**
- They boot from a public pre-baked image, `prime/itsroshanharry2/lineagerl-sandbox:dbt1.12.8-r1`, in
  about 11 s, and install nothing while a task runs.
- `docker` also works as the runtime: pass `--env.taskset.image python:3.12-slim-bookworm`, or build
  `lineagerl/harness/sandbox.Dockerfile`.
- Grading always runs in a second, fresh sandbox. A run configured to grade a tool-using agent in its
  own sandbox is refused before the model is called.

**`train` settings** (`--env.taskset.*`):

| Setting | Meaning |
|---|---|
| `n_models` | Project size, 15 to 300 models |
| `fault_depth` | How many layers upstream of the symptom the bug sits, 1 to 6 |
| `fanout` | How many-to-many the DAG is: joins, unions, shared intermediates |
| `n_suspects` | Plausible upstream models that touch the broken column |
| `n_distractors` | Harmless but suspicious code (odd casts, TODOs) and fake `git log` entries, 0 to 10 |
| `symptom_styles` | `test_fail`, `wrong_value`, `vague_report` |
| `false_alarm_rate` | Share of tasks with no bug (default 0.1) |
| `templates`, `fault_types` | Which domains and bug types to draw from |
| `tools` | `basic` or `lineage` |

The training runner is in the GitHub repo: `lineagerl/train/grpo.py` and `cloud/modal_train.py`.

## Limits

- **Generated projects are cleaner than production.** They come from 4 hand-written templates plus
  procedural padding, with consistent naming, no Jinja macros or packages, and one bug always inside
  the project.
- **Every v1 bug is a single line;** v2 compound bugs are two.
- **`test_real`'s bugs are shallow,** its sample data is tiny, and a model may have seen the public
  clean code.
- **The samples are small:** 20 tasks × 4 attempts on the leaderboard, and one training run with one
  seed.
- **A complete, correct rewrite of the project is stopped only by the diff-size limit.**
- **In large projects, the bug sits in the padding less often than the padding's share of models.**
- **The agent can read the verifiers framework's relay script under `/tmp`.** It holds nothing about
  the task.

## Related work and history

- **DataTrace** (Kwok, Lin and Luo, KDD 2027) is the closest work: root-cause localization in DuckDB
  and dbt-style pipelines with injected faults. LineageRL borrows its evidence-path diagnostics. It
  differs in four ways:
  - it grades a **fix at the source on hidden data**, not localization alone;
  - tasks are **procedurally generated, with settable difficulty**;
  - it includes **false alarms**;
  - it ships as a **verifiers environment for training**.
- **ELT-Bench-Verified's** finding that most benchmark "failures" were grader errors led to the
  equivalent-fix audit.
- **The probe that came before** showed:
  - gpt-oss-20b fixed 8% of tasks with bash and 20 turns, and 42% with a multi-file read tool and 40
    turns;
  - a strong model fixed 96%;
  - hashing only the marts missed downstream patches.
- Every source is in `REFERENCES.md`.

## Build disclosure

- **Code and tasks.** The generator, grader, tools, audits, training runner and analysis were written
  with Claude Code (Claude Opus 5.5) under the owner's direction. The owner set the design, reviewed
  the results and made the keep, drop and fix decisions recorded in `NOTES.md`.
- **Checks.** The same model wrote the generator, the reference fixes and the grader, so it could make
  the same mistake in all three. The independent checks exist to catch that:
  - real dbt builds compared with the generator's own builds;
  - a sqlglot lineage cross-check;
  - a reward-hacking audit and a 1,000-grade soak test;
  - an audit of correct fixes written differently from the reference.
- **Model choices.** Claude is not on the leaderboard.
