# LineageRL

**An RL environment for tracing a wrong number in a data pipeline back to the model that causes it,
and fixing it there.**

Each task is a dbt project on DuckDB with one bug planted upstream. The agent sees only a downstream
symptom: a failing test, a wrong number, or a vague report ("APAC revenue looks ~12% low this week").
It has to follow the lineage back, fix the model that is actually wrong, and say which one. About 10%
of tasks have no bug: the data really changed, and the right answer is to say so and edit nothing.

Tasks are generated without limit, with settable difficulty: 15 to 300 models, and the bug 1 to 6
layers upstream of the symptom. There are also fixed test splits, and 30 tasks on real open-source
dbt projects. Grading is deterministic: the agent's SQL is rebuilt on hidden data and compared by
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

### Training: Qwen3-4B with GRPO (small-scale)

Qwen3-4B-Instruct-2507 was trained for 40 steps of GRPO with a LoRA adapter, on generated easy tasks.
It ran on one L40S, about 4 GPU-hours, and was scored on fixed splits it never trained on.

| pass@1 on bug tasks | Base | Step 20 | Step 40 |
|---|---|---|---|
| `test_easy`: same kinds of task, new tasks (49 × 2) | 0.03 | **0.14** | **0.14** |
| `test`: held-out domain and bug types (58 × 1) | 0.07 | 0.09 | 0.10 |

- **In distribution the gain is real:** +0.11 [0.04, 0.18]; 11 tasks improved and 1 got worse.
  Steps 20–40 added nothing measurable.
- **What changed:**
  - The base model mostly submitted without fixing anything: it edited a file in 24% of attempts.
  - After training it made a fix in about half, and checked it by rebuilding twice as often.
  - Its submissions were right 5× as often (4% → 21%).
- **No significant gain on the held-out split.**
- **Every trained success is a clean fix:** a 2-line edit in the root-cause file. No attempt touched
  the answer key or the grader.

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

## Splits

| Split | Tasks | What it is |
|---|---|---|
| `train` | endless | Generated from seeds: 3 domains, 10 bug types |
| `test_easy` / `test_medium` / `test_hard` | 50 each | 15–30 / 50–80 / 150–300 models; bug 1–2 / 2–4 / 4–6 layers up |
| `test` | 60 | Generalisation: a held-out domain (`logistics`) and two held-out bug types |
| `test_v2` | 50 | Harder in kind: two bugs at once, misleading git logs, precise false alarms. No baselines yet |
| `test_real` | 30 | Real open-source dbt code (Shopify, QuickBooks) with one planted bug |

There are 12 bug types, most of them one-line or one-character changes: wrong join key, off-by-one
filter, dropped `coalesce`, truncating cast, wrong fallback after a rename, fan-out double counting,
timezone boundary, dedup on the wrong key, unit or currency mix-up, schema change handled wrong, wrong
aggregation grain, reversed `case` branch.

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

- **Sandboxes** boot from a pre-baked public image with the pinned dbt toolchain, and are ready in
  about 11 s.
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
