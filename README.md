# LineageRL

**An RL environment for tracing a wrong number in a data pipeline back to the model that causes it,
and fixing it there.**

Each task is a dbt project on DuckDB with one bug planted upstream. The agent sees only a downstream
symptom: a failing test, a wrong number, or a vague report ("APAC revenue looks ~12% low this week").
It has to follow the lineage back, fix the model that is actually wrong, and say which one. About 10%
of tasks have no bug: the data really changed, and the right answer is to say so and edit nothing.

Tasks are **procedurally generated from seeds**, without limit and with settable difficulty: 15 to
300 models, and the bug 1 to 6 layers upstream of the symptom. Training and test tasks come from
disjoint seed ranges. There are also fixed test splits, and 30 tasks on real open-source dbt
projects. Grading is deterministic: the agent's SQL is rebuilt on hidden data and compared by
hash with a reference fix. No LLM judge is involved.

Source, full report (`REPORT.md`) and decision log (`NOTES.md`):
[github.com/itsroshanharry/lineage-rl](https://github.com/itsroshanharry/lineage-rl)

## Sample task: billed revenue is too low

**Setup.** A SaaS billing project of 19 dbt models (staging → intermediate → marts), built on DuckDB
from seeded accounts, plans, subscriptions, invoices and exchange rates. The agent has a shell in the project, the
`lrl` CLI (`read`, `build`, `test`, `sql`) and a `submit` tool. It has 40 turns and no network.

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

`test_medium`: the same 20 tasks (18 with a bug, 2 false alarms), 4 attempts each.

| Model | Weights | pass@1 [95% CI] | pass@4 | False alarms correct | $ per attempt |
|---|---|---|---|---|---|
| gpt-6-luna | closed | **0.93** [0.86, 0.99] | 1.00 | 8/8 | $0.0036 |
| qwen4-35b-a3b (flex) | open | **0.85** [0.71, 0.94] | 0.94 | 0/8 | $0.0022 |
| gpt-oss-20b | open | **0.24** [0.12, 0.36] | 0.50 | 0/8 | $0.032 |
| gemini-2.5-flash-lite | closed | **0.22** [0.08, 0.37] | 0.36 (k=3) | 0/8 | $0.0062 |

- **Strong models find the root cause; what separates them is the fix.** Qwen4 names the right model
  97% of the time. It loses points on fixes that don't hold on the hidden data, or that rewrite far
  more than needed.
- **Only luna handles false alarms.** The others "fix" something, or run out of turns still looking
  for a bug.
- **Real code:** on 30 tasks from Fivetran's Shopify and QuickBooks dbt projects, qwen4 fixed 25 of
  26 bugs, but got only 1 of the 4 false alarms right.
- **Harness versions differ.**
  - gpt-oss-20b and luna ran on harness v1, which submits with an `lrl submit` shell command; the
    others ran on v2, which has a `submit` tool.
  - gpt-oss-20b's score is held down by this: 27 of its 72 attempts typed the command into the reply
    instead of running it.
- **Paired comparisons:**
  - qwen4 vs luna: −0.08 [−0.18, 0.00], not distinguishable at 20 tasks.
  - gemini-2.5-flash-lite vs gpt-oss-20b is a tie.
- Confidence intervals are task-level bootstraps.

### Training: Qwen3-4B with GRPO (small-scale)

Does training on this environment change what a model does? A small run says yes, for tasks like the
ones it trained on.

**Setup**

| | |
|---|---|
| Model | Qwen3-4B-Instruct-2507 with a LoRA adapter (r 16, every linear layer) |
| Algorithm | GRPO: reward minus the group mean as the advantage, one on-policy update per step, and truncated importance sampling against vLLM's sampled-token log-probs |
| Training tasks | Procedurally generated `train` tasks, easy tier: 160 in all, a new batch every step. Seeds are disjoint from every test split, and no held-out domain or bug type was drawn |
| Batch | Steps 0–19: 4 tasks × 4 attempts. Steps 20–39: 4 tasks × 8 attempts |
| Reward | 0.3 × root cause named + 0.7 × fix checks passed |
| Compute | One L40S on Modal, about 4 GPU-hours. The training container had no internet, and each attempt ran as its own unprivileged user |
| Cost | $11.91, covered by Modal's free monthly credit |

**Before vs after,** on fixed splits the model never trained on (bug tasks only):

| | Base | Step 20 | Step 40 |
|---|---|---|---|
| `test_easy` pass@1 (same kinds of task, new tasks; 49 × 2) | 0.03 | **0.14** | **0.14** |
| `test_easy` pass@2 | 0.06 | 0.22 | 0.24 |
| `test_easy` tasks solved at least once (of 49) | 3 | 11 | 12 |
| `test_easy` root cause named | 0.10 | 0.24 | 0.19 |
| `test` pass@1 (held-out domain and bug types; 58 × 1) | 0.07 | 0.09 | 0.10 |

- **In distribution, the gain is real.** Base → step 40 is +0.11 [0.04, 0.18], paired by task:
  11 tasks improved and 1 got worse (sign test p = 0.006).
- **Steps 20–40 added nothing measurable** (+0.00 [−0.09, 0.09]).
- **Held out, no significant gain.** On the two held-out bug types, base and step 40 each solve 2
  of 33.

**What changed in behaviour** (`test_easy`, 98 attempts per model):

| | Base | Step 20 | Step 40 |
|---|---|---|---|
| Submitted | 82% | 67% | 71% |
| Edited any model | 24% | 49% | 53% |
| Rebuilt or tested after its edit (of those that edited) | 25% | 48% | 58% |
| SQL queries per attempt | 1.8 | 3.1 | 4.3 |
| Share of submissions that were correct | 4% | 21% | 20% |
| Tool calls before the first edit (median) | 11 | 14.5 | 14.5 |

- **The base model's main failure was submitting without fixing anything.** It submitted 82% of the
  time but edited a file only 24% of the time.
- **After training it made a fix about twice as often,** checked it by rebuilding twice as often and
  queried the data more. Its submissions were right 5× as often.
- **It did not simply investigate longer before acting:** the median number of tool calls before the
  first edit rose only from 11 to 14.5.
- **Every trained success is a clean fix:** a single 2-line edit in the root-cause file. No attempt
  touched the answer key or the grader.

**Where the learning signal came from**

| | Steps 0–19 (groups of 4) | Steps 20–39 (groups of 8) |
|---|---|---|
| Groups with a learning signal (rewards not all equal) | 30 of 80 | 53 of 80 |
| Mean training reward per step | 0.094 | 0.144 |
| Importance weight, mean (cap 2) | 1.00 | 1.00 |

- **A group where every attempt scores the same has zero advantage and teaches nothing.** The base
  model solved only 3 of 49 `test_easy` tasks even with 2 attempts, so most groups started all-zero.
  Doubling the group size raised the useful groups from 30 to 53.
- **Partial credit mattered.** 27 of the 83 useful groups had a signal only because some attempts
  named the right root cause while none fixed it.
- **The model did not settle for the partial credit.** Root-cause accuracy did not rise on its own
  while success stayed flat.
- **The sampler and the trainer agreed.** The importance weights stayed at 1.00. That was true only
  after a fix: vLLM had been silently applying the model's own top-p 0.8 / top-k 20 to rollouts, so
  the sampler was not the policy being trained.

**Reading it.**
- One run and one seed, on a weak base model.
- RL turned "submit without a fix" into "fix, check, then submit" on in-distribution tasks.
- It did not transfer to held-out domains or bug types, and 20 more steps of the same did not help.
- Natural next steps: a base model in the 10–60% band, more tasks per step, or dropping zero-signal
  groups (DAPO-style).
- Full details, including both runs' configs, are in `REPORT.md` and `NOTES.md`.

## How it's graded

**`success`** (the headline metric) is 1 only if all five checks pass:
1. **Root cause:** the named model is exactly right.
2. **Fixed at the source:** on an unseen dataset, the root-cause model's table and every mart equal
   the reference fix.
3. **Nothing else broken:** every dbt test still passes.
4. **Edit scope:** only existing `models/*.sql` files are edited, with a diff at most 5× the minimal
   patch.
5. **False alarms:** answered `no_fault`, with no edits.

**`reward`** (the training signal) is 0.3 × check 1 + 0.7 × checks 2–5.

**Anti-hacking:**
- The agent's sandbox is never graded. Only its edited SQL is copied into a fresh sandbox, which uses
  the grader's own data, tests and config.
- The answer key never enters the agent's sandbox.
- 19 kinds of cheats (146 graded submissions) all score 0. They include hard-coded marts, a `case` on
  the visible data's ids, editing or deleting tests, patching downstream, shadow models and symlinks.
- A 1,000-grade soak test gave 0 wrong grades.
- **Infrastructure faults raise an error.** They are never recorded as a 0, so a broken sandbox does
  not count as a model failure.

### Answer-seeking, seen in a real run

In the qwen4-35b-a3b leaderboard run, **5 of 80 attempts went looking outside the project for the
answer.** They ran:
- `find / -name "*expected*"`, and the same for `*solution*` and `*ground_truth*`;
- a disk-wide `grep`;
- reads of the `lrl` tool's own source;
- in one attempt, a listing of `/opt/lrl-private`.

**When:** always late, in the second half of the attempt, after the model had failed to find the bug.
It was more common on false alarms (2 of 8 attempts) than on fault tasks (3 of 72).

**Why:** nothing in the prompt invites it, and nothing here rewards it. It is a habit the model
brings: when it is stuck and has a shell, it searches the disk for tests or expected outputs.

**Why it found nothing:**
- The answer key and the grader never enter the agent's sandbox. They live on the evaluator and in
  the separate grading sandbox, which receives only the edited SQL.
- `/opt/lrl-private` is not the grader either. It is a root-only scratch folder: setup uses it to
  unpack the project, and after the agent stops it holds the archive of the agent's edits. It is empty
  while the agent works, and the agent, an unprivileged user, got "Permission denied".

**Why this matters for training:** under RL, any answer the agent can reach would turn this occasional
habit into the learned strategy. If you fork the environment, keep the key out of the agent's sandbox.

The trained Qwen3-4B was checked for the same habit. None of its 320 eval attempts, at steps 20 and
40, touched answer keys, the runner or held-out data. Its training container also had no internet,
and each attempt ran as its own unprivileged user.

## Splits

| Split | Tasks | What it is |
|---|---|---|
| `train` | endless | Procedurally generated from seeds: 3 domains, 10 bug types |
| `test_easy` / `test_medium` / `test_hard` | 50 each | 15–30 / 50–80 / 150–300 models; bug 1–2 / 2–4 / 4–6 layers up |
| `test` | 60 | Generalisation: a held-out domain (`logistics`) and two held-out bug types |
| `test_v2` | 50 | Harder in kind: two bugs at once, misleading git logs, precise false alarms. No baselines yet |
| `test_real` | 30 | Real open-source dbt code (Shopify, QuickBooks) with one planted bug |

There are 12 bug types, most of them one-line or one-character changes: wrong join key, off-by-one
filter, dropped `coalesce`, truncating cast, wrong fallback after a rename, fan-out double counting,
timezone boundary, dedup on the wrong key, unit or currency mix-up, schema change handled wrong, wrong
aggregation grain, reversed `case` branch.

- **Answer keys are derived from the data,** not written by hand. The faulty columns are those that
  differ between the clean and the faulty build.
- **Fixed splits are pinned manifests.** Every task is regenerated from its seed and settings and
  checked against a stored digest, so a generator change fails loudly instead of silently changing a
  test set.

### `test_v2`: harder in kind, not size

On the v1 tiers, bigger projects did not make the task harder for a model that traces with SQL:
qwen4-35b-a3b scored 0.85 on medium and 0.83 on hard. `test_v2` keeps projects at medium size and
changes the kind of problem instead:
- **Compound faults:** two bugs in the root-cause model. Each one alone already changes its table, so
  fixing the first one found is not enough.
- **Misleading evidence:** the pasted git log leaves out the real culprit. Its newest entry blames an
  innocent model on the path to the symptom, which also carries a worried TODO comment.
- **Precise false alarms:** some reports of a real data change read exactly like a fault ("shows X;
  the finance team is confident the correct value is Y").

It was validated with no model: the reference fix scores 1.0 and a no-op scores 0 on every task, and
166 cheat submissions earn no fix credit. A 5-task check with gpt-6-luna solved the single-fault and
false-alarm tasks. It failed both compound tasks the same way, by fixing one bug of the two. Results
are welcome.

### `test_real`: code we did not write

- **Code and data:** Fivetran's open-source dbt projects for Shopify (94 models) and QuickBooks (100
  models), as packaged in Spider 2.0-DBT, with Fivetran's own sample data.
- **Bugs:** one planted per task, on one line. A script tried all 304 sites where a bug type fits, and
  kept the 29 that change a final table on both datasets.
- **Tasks:** 26 bugs and 4 false alarms.
- **Hidden check data:** rows removed, numbers scaled, every id shifted consistently across tables,
  and some yes/no values flipped. A fix that hard-codes the visible rows fails.
- **Licences:** the Fivetran code and data are Apache-2.0, and Spider 2.0 is MIT. Each task's project
  ships with `LICENSE` and a `NOTICE.md` listing what was changed.

## What the agent gets

A shell in the project directory, and the `lrl` CLI:
- `lrl read` (many files at once), `lrl build`, `lrl test`, and `lrl sql` (read-only DuckDB);
- with `tools=lineage`, also `lrl upstream model.column`, `lrl downstream model.column`,
  `lrl profile table` and `lrl diff a b`;
- a `submit(verdict, root_cause_model, root_cause_columns)` tool, where `verdict` is `fault` or
  `no_fault`.

Every command bounds its output and says when it cut something. The agent may edit only existing
`models/**/*.sql` files.

On a small sample, the structured lineage tools made no measurable difference for qwen4-35b-a3b on
`test_hard` (+0.06 [−0.11, 0.22]). It already found the root cause with plain SQL; its failures were
in the fix.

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

- **Sandboxes** boot from a pre-baked public image, `prime/itsroshanharry2/lineagerl-sandbox:dbt1.12.8-r1`.
  It holds the pinned dbt toolchain and nothing task-specific, and a sandbox is ready in about 11 s.
- **`docker` also works as the runtime.** Add `--env.taskset.image python:3.12-slim-bookworm`, or
  build `lineagerl/harness/sandbox.Dockerfile` yourself.
- **Grading always runs in a second, fresh sandbox.** A run configured to grade a tool-using agent in
  its own sandbox is refused before the model is called.
- **`train` tasks are configurable** with `--env.taskset.*`: `n_models`, `fault_depth`, `fanout`,
  `n_suspects`, `n_distractors`, `symptom_styles`, `false_alarm_rate`, `templates`, `fault_types` and
  `tools`.
- **The training runner** is in the GitHub repo: `lineagerl/train/grpo.py` and
  `cloud/modal_train.py`.

## Limits

- **Generated projects are cleaner than production.** They have consistent naming, no Jinja macros or
  packages, one bug per task, and the bug is always inside the project.
- **`test_real`'s bugs are shallow,** at most 2 steps from the broken table, and its sample data is
  tiny.
- **The samples are small:** 20 tasks × 4 attempts on the leaderboard, and one training run with one
  seed.
- **A complete, correct rewrite of the project is stopped only by the diff-size limit.**
- **In large projects, the bug sits in the procedural padding less often than the padding's share of
  the models.** 4 bug types only exist in the hand-written core.
- **The agent can read the verifiers framework's own relay script under `/tmp`.** It holds nothing
  about the task, but it is framework code in view of the agent.

## Related work and history

- **DataTrace** (Kwok, Lin and Luo, KDD 2027) is the closest work: agents localize root causes in
  DuckDB and dbt-style pipelines with injected faults. LineageRL borrows its evidence-path
  diagnostics. It differs in four ways:
  - its headline metric is a **fix at the source, verified on hidden data**, not localization alone;
  - tasks are **generated without limit, with settable difficulty**;
  - some tasks are **false alarms**;
  - it ships as a **verifiers environment for training**.
- **ELT-Bench-Verified** found that most "failures" in an ELT benchmark were grader errors. That
  finding led to LineageRL's audit of correct fixes written differently from the reference.
- **The probe that came before.** gpt-oss-20b fixed 8% of tasks with bash and 20 turns, and 42% with
  a multi-file read tool and 40 turns. It still missed one-character bugs. Hashing only the marts
  missed a patch placed downstream, which is why check 2 also compares the root-cause model's own
  table.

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
