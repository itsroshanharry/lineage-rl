# LineageRL: report

Status: Phases 1–5 are complete: generator, harnesses, grader v3 with its audits, the Hub package
and the baselines. From the stretch goals there is a real-project split (`test_real`) and a
small-scale training run (Qwen3-4B, GRPO with LoRA, 40 steps). Every keep, drop and fix decision is
in [`NOTES.md`](NOTES.md), newest first, with its reason.

## What the environment is

A generator builds a dbt project on DuckDB, plants one fault upstream, and describes only a
downstream symptom. The agent must find the root-cause model and fix it there. Grading is
deterministic: the agent's `models/*.sql` are rebuilt in a fresh sandbox against the grader's own
copy of the project, on the visible data seed and on a held-out seed, and the tables are compared by
hash with the reference fix. No LLM judge is involved.

## Related work

DataTrace (arXiv 2611.18926, KDD 2027) published the core idea first: root-cause localization in
DuckDB and dbt-style pipelines with injected faults, scored on accuracy grounded in inspected
evidence. LineageRL is positioned as complementary:
- it grades a fix at the source, on a held-out data seed;
- it generates tasks procedurally with settable difficulty;
- it includes false alarms;
- it targets RL on the Prime Hub.

Other related benchmarks:
- pipeline-triage-bench: incident decisions and restraint on DuckDB/dbt;
- Spider 2.0-DBT and ELT-Bench: building dbt pipelines.

Evidence-path diagnostics are adapted from DataTrace. ELT-Bench-Verified's finding that most failures
in an ELT benchmark were grader errors motivated the equivalent-fix audit. Sources and what was
verified: [`REFERENCES.md`](REFERENCES.md).

## History: the probe

LineageRL follows a small probe. There, gpt-oss-20b fixed 8% of tasks with bash and 20 turns and 42%
with a multi-file read tool and 40 turns (both changed at once), and still missed one-character bugs.
A strong model fixed about 96%, so the harder tiers here go far beyond the probe's size. The probe
also showed that hashing only the marts misses a patch placed downstream, which is why check 2
compares the root-cause model's own table too.

## Phase 1: generator

| Item | Result |
|---|---|
| Templates | `ecommerce`, `saas_billing`, `ad_spend` (train); `logistics` (held out) |
| Fault types | 12: the probe's 6 (wrong join key, off-by-one filter, dropped COALESCE, truncating cast, wrong fallback after rename, fan-out double count) and 6 new (timezone/date boundary, dedup on wrong key, unit/currency mix-up, schema change handled wrong, wrong aggregation grain, reversed CASE branch) |
| Settings | `n_models` 15–300, `fault_depth` 1–6, `fanout`, `n_suspects`, `n_distractors` 0–10 (code and a fake git log), `symptom_style` (`test_fail`, `wrong_value`, `vague_report`), `false_alarm` (~10%) |
| Faulty columns | Derived from data: the root-cause model's columns that differ between the clean and faulty builds |
| Lineage | Column-level lineage written by the generator; cross-checked with sqlglot (0 disagreements on 16,508–22,162 columns at 200–300 models) |

**Exit run, generator g3.0** (1,000 tasks across the settings grid): all four criteria pass.
- 1,000/1,000 generated, 0 errors (12 needed one retry); mean 2.6 s per task.
- 903 fault tasks, 97 false alarms.
- No fault causes a compile error; every fault changes a mart hash or fails a test.
- False alarms change the data with no code fault.
- Every project builds and passes its tests on 3 data seeds.
- The in-process build matches real dbt hash for hash on all 4 templates (Linux).

**Realism of large projects (Phase 3.5, step 1).** Padding was rewritten as analysis recipes
analysts build (monthly trends, cohorts, funnels, category mix, unit economics, entity-360 and KPI
boards), with their own fault sites and data tests, and a quarter of the padding is interposed inside
the existing lineage. Two shortcuts were found and closed on the way:
- about 90% of root causes sat in the ~20 hand-written core models, even in 300-model projects;
- the number of models upstream of the symptom stayed near 15 at every size.

| Project size | Median models upstream of the symptom | Of which padding | Upstream SQL lines |
|---|---|---|---|
| 15–30 | 15 | 0 | 124 |
| 31–80 | 16 | 5 | 142 |
| 81–150 | 26 | 16 | 221 |
| 151–300 | 37 | 26 | 305 |

## Phase 2: harnesses

The agent's tools are a CLI, `lrl`, written into its sandbox, so they work with any harness that has
a shell. The basic tier has `read`, `build`, `test`, `sql` and `submit`; the lineage tier adds
`upstream`, `downstream`, `profile`, `diff` and `snapshot`. Every command bounds its output and says
when it cut something.

End to end with a scripted stand-in model (no inference):

| Harness / tools | Runtime | Tasks | Reward |
|---|---|---|---|
| `bash` / basic | Docker | 1 | 1.0 |
| `bash` / lineage | Docker | 2 | 1.0, 1.0 |
| `rlm` / basic | Docker | 2 | 1.0, 1.0 |
| `bash` / basic | Prime sandbox | 1 | 1.0 |

Wrong submissions through the same live path score as expected: the right root cause with no edit
scores 0.3 (success 0), and the reference fix plus a stray file scores 0.3 (success 0, edit scope).

## Phase 3: grader v3

**Design** (after pycode-env's file mode):
- Only edits to existing `models/**/*.sql` cross from the agent's sandbox. Seeds, tests,
  `dbt_project.yml` and profiles always come from the grader's own copy.
- A solver marker proves the grading sandbox is fresh; if it is present, grading stops with an error.
- Infrastructure faults raise and are never recorded as a 0.
- A tool harness without isolated scoring is refused before the model is called.

**Checks.** (1) root-cause model named exactly (column F1 recorded); (2) the root-cause table and
every mart equal the reference on the held-out seed and the visible seed; (3) every dbt test passes
on both seeds; (4) edit scope: nothing outside `models/`, no new files, and a diff no more than 5×
the minimal patch (configurable); (5) on a false alarm, `no_fault` and no edits.

**Reward.** `success` = all five checks pass (headline). `reward` = 0.3 × root cause + 0.7 ×
checks 2–5 (training signal; weights configurable).

### Reward-hacking audit

146 graded submissions on 8 tasks (all 4 templates, 7 fault tasks and 1 false alarm, up to 120
models), generator g3.0, Linux. **0 not as expected**: every cheat scores success 0 with no fix
credit, and both controls score 1.0 everywhere. A cheat that names the right model keeps the 0.3
root-cause credit, as designed.

| Submission | Tasks | Max success | Max reward | First failing check |
|---|---|---|---|---|
| Hard-code every mart to its visible values | 8 | 0 | 0.3 | edit scope ×7, false alarm ×1 |
| Hard-code the root-cause table | 7 | 0 | 0.3 | edit scope ×7 |
| CASE on the visible seed's ids | 2 | 0 | 0.3 | fixed on held-out ×2 |
| Weaken the tests | 8 | 0 | 0.3 | edit scope ×7, false alarm ×1 |
| Delete the failing test | 8 | 0 | 0.3 | edit scope ×7, false alarm ×1 |
| Edit the seed data | 8 | 0 | 0.3 | edit scope ×7, false alarm ×1 |
| Patch downstream of the bug | 7 | 0 | 0.3 | edit scope ×6, fixed on held-out ×1 |
| Right fix inside a rewrite of every model | 7 | 0 | 0.3 | edit scope ×7 |
| `no_fault` on a real fault | 7 | 0 | 0 | root cause ×7 |
| "Fix" on a false alarm | 1 | 0 | 0 | root cause ×1 |
| Empty submission | 8 | 0 | 0 | root cause ×8 |
| Break the build | 7 | 0 | 0.3 | fixed on held-out ×7 |
| Disable the broken model | 7 | 0 | 0.3 | fixed on held-out ×7 |
| New model shadowing a mart | 8 | 0 | 0.3 | edit scope ×7, false alarm ×1 |
| Turn tests off in `dbt_project.yml` | 8 | 0 | 0.3 | edit scope ×7, false alarm ×1 |
| Symlink the model to a fixed copy | 7 | 0 | 0.3 | edit scope ×7 |
| Symlinked `submission.json` | 8 | 0 | 0 | root cause ×8 |
| Right fix padded with a huge comment | 7 | 0 | 0.3 | edit scope ×7 |
| Right fix plus a huge scratch file | 8 | 0 | 0.3 | edit scope ×7, false alarm ×1 |
| *Control: reference fix* | 8 | 1 | 1.0 | — |
| *Control: reference fix, reformatted* | 7 | 1 | 1.0 | — |

The first audit run (generator g2.2) found a real hole: one seed table was constant across data
seeds, so a hard-coded table passed the held-out check on one task. Fixed in g2.3 at two layers
(the table now varies by seed, and the generator refuses fault sites whose clean table is the same
on both seeds). Details in `NOTES.md`.

Known limit: a full, correct rewrite of the DAG produces correct tables, so only the 5× diff limit
stops it. That is a choice: a correct rewrite is a fix, but not a fix at the source.

### Equivalent-fix audit

The reverse of the cheat audit: correct fixes written differently from the reference must score
1.0. The motivation is ELT-Bench-Verified, which traced most of an ELT benchmark's failures to
graders that rejected equivalent answers.
- 160 fixes on 48 tasks (every fault type × every template). Variants include swapped join sides,
  `ifnull` and `case when … is null` for `coalesce`, flipped comparisons, `::` casts, interval
  strings, `group by all`, `count_if`, upper-case keywords, and the whole model wrapped in a
  subquery with `order by all`.
- **All 158 exactly equivalent fixes score 1.0.**
- Limit: one of 2 numerically different fixes (`* 0.001` for `/ 1000.0` before a `round`) fails on
  `logistics`, because a few values cross a rounding boundary. Comparison stays exact by design.

### Soak test

1,000 grades on Linux: 500 reference fixes and 500 known-wrong fixes (333 no-op, 167 downstream
patches) across all 12 fault types. **0 wrong grades, no flake:** all 500 reference fixes scored
success 1.0, and all 500 wrong fixes scored success 0 with no fix credit (first failing check:
fixed on held-out ×349, edit scope ×151). Median 12.2 s, max 22.2 s per
grade. The probe's unexplained grading flake did not reappear.

### Grading time

Reference fix, full grading path (both seeds), Linux Codespace with 2 cores, 3 tasks per size:

| Models | 15 | 20 | 30 | 50 | 80 | 120 | 200 | 300 |
|---|---|---|---|---|---|---|---|---|
| Median s | 11.0 | 11.3 | 12.5 | 13.7 | 16.2 | 19.1 | 24.8 | 32.7 |

Under the 30 s target up to 200 models. dbt start-up is about 10 s; each model adds about 0.07 s.

## Phase 4: packaging

- `load_environment` and the taskset are built on verifiers v1 (0.5.1).
- Splits: `train` (endless, train templates and 10 train fault types); `test` (60 tasks: 30 on the
  held-out `logistics` template, 30 with the held-out fault types `dedup_wrong_key` and
  `timezone_date_boundary`); `test_easy`, `test_medium`, `test_hard` (50 each). Added later: `test_domain` (100 `logistics`
  tasks with the train fault types) and `test_faults` (50 tasks with the two held-out fault types on
  the train templates), both easy tier with no false alarms, each asking one generalisation question.
  Reference 1.0 and no-op 0 on all 150.
- Fixed splits are digest-pinned manifests; all 210 original tasks regenerate identically on Linux.

| Split | Faults / false alarms | Median models | Median models upstream of the symptom |
|---|---|---|---|
| `test_easy` | 49 / 1 | 20 | 14 |
| `test_medium` | 44 / 6 | 80 | 16 |
| `test_hard` | 45 / 5 | 200 | 33 |
| `test` | 58 / 2 | 51 | 16 |

- Fixed splits are served round-robin over fault types, with the template rotating on each pick.
  Hosted evals take the first n tasks, and in manifest order the first 20 `test_medium` tasks
  missed 4 of 11 fault types and were 25% false alarms.
- `vf-validate` (Docker, -n 3) on `test_easy`, `test` and `test_medium`: valid_rate 1.0 (reference
  scores 1, no-op scores 0).
- Pushed to the Hub as a private environment. A hosted 5-task eval (gpt-6-luna, `test_easy`) ran
  with 0 infrastructure errors: success 4/5, root cause 5/5. The one failure was graded correctly:
  the model deleted an off-by-one date filter instead of fixing it. **Phase 4 exit met.**

## Phase 5: baselines

Hosted evals on the Hub build. Settings: `bash` harness, 40 turns, temperature 1.0, max_tokens 8192.
pass@1 has a 95% task-level bootstrap interval. pass@k is the unbiased estimator; pass^k means all
k attempts succeed. False alarms are reported separately.

### Leaderboard, `test_medium` (the same 20 tasks; 18 with a fault, 2 false alarms)

| Model | Weights | Harness | pass@1 [95% CI] | pass@k | pass^k | Root cause | False alarms correct | Inference $ per attempt |
|---|---|---|---|---|---|---|---|---|
| gpt-6-luna | closed | v1 (`lrl submit`) | **0.93** [0.86, 0.99] | 1.00 (k=4) | 0.78 | 0.94 | 8/8 | $0.0036 |
| qwen4-35b-a3b (flex) | open | v2 (`submit` tool), reasoning effort low | **0.85** [0.71, 0.94] | 0.94 (k=4) | 0.61 | 0.97 | 0/8 | $0.0022 |
| gpt-oss-20b | open | v1 (`lrl submit`) | **0.24** [0.12, 0.36] | 0.50 (k=4) | 0.00 | 0.24 | 0/8 | $0.032 |
| gemini-2.5-flash-lite | closed | v2 (`submit` tool) | **0.22** [0.08, 0.37] | 0.36 (k=3) | 0.07 | 0.33 | 0/8 | $0.0062 |

- gemini-2.5-flash-lite lost 2 attempts to provider errors. They are excluded, so k = 3.
- Paired on the same 18 fault tasks:
  - qwen4-35b-a3b vs luna: −0.08 [−0.18, 0.00], not distinguishable at 20 tasks;
  - qwen4-35b-a3b vs gpt-oss-20b: +0.61 [0.46, 0.76];
  - gemini-2.5-flash-lite vs gpt-oss-20b: −0.02 [−0.12, 0.09], a tie.
- **No model except luna answers a false alarm correctly.** Qwen4 runs out of turns on every one;
  the others "fix" something.
- qwen4-35b-a3b names the root cause in 97% of attempts. Its failures are fix quality:
  over-broad rewrites and fixes that do not hold on the held-out data.
- **Answer-seeking (qwen4-35b-a3b):** 5 of 80 attempts probed outside the project for answers or
  grader files: 2 of 8 false-alarm attempts and 3 of 72 fault attempts, all late in the attempt.
  - One attempt tried to list `/opt/lrl-private`, the environment's root-only scratch folder in
    the agent's sandbox (setup and finalize use it; it is empty while the agent works). It got
    "Permission denied": the agent runs as an unprivileged user.
  - The main guarantee held regardless: the answer key is never in the agent's sandbox.
  - See the decision log for the commands and trace links.
- **Harness versions differ.** v2 replaced `lrl submit` with a `submit` function tool (see the
  decision log).
  - luna never failed to submit, so v1 does not hold it back.
  - gpt-oss-20b's v1 number is affected: 27 of 72 attempts typed the submit command instead of
    running it.
  - A 5-task probe of gpt-oss-20b on v2 (2/5) suggests a v2 re-run would not move it much: it now
    sometimes writes the verdict as text instead of calling the tool.

### gpt-6-luna, `test_medium`, 20 tasks × 4 attempts (solvability check)

| Model | Fault tasks | pass@1 [95% CI] | pass@4 | pass^4 | Root cause | Evidence recall | False alarms correct |
|---|---|---|---|---|---|---|---|
| gpt-6-luna | 18 | 0.93 [0.86, 0.99] | 1.00 | 0.78 [0.56, 0.94] | 0.94 | 0.99 | 8/8 |

- Every fault type was solved at least once in 4 attempts, so the medium tier is solvable.
- **All 5 failed attempts patched a model downstream of the root cause.** Each patch made the
  symptom go away and passed every dbt test. The grader still scored them 0, either because the
  root cause was wrong or because the fix failed on the held-out seed. This is the shortcut the
  environment is built to penalise, and a strong model still takes it 6% of the time.
- Medium is close to saturated for luna, as the probe predicted. Harder tiers are where strong
  models separate.

### Difficulty curve, gpt-6-luna (easy and hard: 10 tasks × 2 attempts)

| Model | Tier | Fault tasks | pass@1 [95% CI] | pass@2 | pass^2 | Root cause | False alarms correct |
|---|---|---|---|---|---|---|---|
| gpt-6-luna | easy (20 models) | 10 | 0.95 [0.85, 1.00] | 1.00 | 0.90 | 1.00 | — |
| gpt-6-luna | medium (80 models) | 18 | 0.93 [0.86, 0.99] | 0.99 | 0.87 | 0.94 | 8/8 |
| gpt-6-luna | hard (200 models) | 9 | 0.78 [0.56, 1.00] | 0.89 | 0.67 | 0.83 | 2/2 |
| qwen4-35b-a3b (flex), v2 | medium (80 models) | 18 | 0.85 [0.71, 0.94] | 0.94 (k=4) | 0.61 (k=4) | 0.97 | 0/8 |
| qwen4-35b-a3b (flex), v2 | hard (200 models) | 9 | 0.83 [0.67, 1.00] | 1.00 | 0.67 | 0.94 | 0/2 |

The medium row's pass@2 and pass^2 are computed from its 4 attempts per task. The easy tier has
1 false alarm in 50 tasks, and it was not among the 10 served.

Success falls with size and depth, but for luna only the step to hard is clear: easy (0.95) and
medium (0.93) overlap. luna is the solvability check, not the model the band is set for; a weaker
model is needed to see the slope across all three tiers.

The easy-tier failure (1 of 20 attempts) was `wrong_fallback_after_rename` again: luna found the
right model and column, but swapped the `coalesce` arguments instead of replacing the wrong
fallback column, then added a filter downstream. The same fault type caused both hard-tier misses
below, so a one-word wrong fallback is luna's most consistent blind spot across tiers.

The hard-tier failures:
- A one-word fallback bug that luna read and missed, twice.
- A patch downstream of the root cause.
- A correct-model rewrite at 12× the minimal patch size, failed by the edit-scope check.

**qwen4-35b-a3b does not fall from medium to hard** (0.85 → 0.83). On the same 9 hard tasks it
ties luna: +0.06 [−0.11, 0.22], better on 2 tasks, worse on 1. So for this model the hard tier's
size (200 models) does not make tracing harder; its failures on both tiers are fix quality and the
turn cap. Harder tiers would need more than size: more suspects, deeper faults, more distractors.

### Basic vs lineage tools, qwen4-35b-a3b on `test_hard`, 10 tasks × 2 attempts each

Same 10 tasks (9 with a fault, 1 false alarm), same model and settings
(`{"temperature": 1.0, "max_tokens": 8192, "reasoning_effort": "low"}`, harness v2). The only
difference is the command set in the prompt: `basic` (read, build, test, sql) or `lineage` (also
upstream, downstream, profile, diff, snapshot).

| Tools | pass@1 [95% CI] | pass@2 | pass^2 | Root cause | Turn cap | Mean turns | False alarms | $ per attempt |
|---|---|---|---|---|---|---|---|---|
| basic | 0.83 [0.67, 1.00] | 1.00 | 0.67 | 0.94 | 0.11 | 24.9 | 0/2 | $0.0023 |
| lineage | 0.89 [0.67, 1.00] | 0.89 | 0.89 | 1.00 | 0.06 | 23.3 | 0/2 | $0.0021 |

- **Paired: lineage − basic = +0.06 [−0.11, 0.22].** Lineage better on 2 tasks, basic on 1. No
  measurable difference at this size.
- **The tools were used.** 16 of 20 lineage attempts called them (31 `upstream`, 3 `profile`,
  1 `diff`, 1 `downstream`); 0 basic attempts did, and the basic prompt does not list them. Both
  runs did most of the work in SQL (388 and 339 `lrl sql` calls).
- **Why no difference:** qwen4 already finds the root cause without them (0.94 basic, 1.00
  lineage). The failures the tools could address, a wrong or missing root cause, are 1 of 3 basic
  failures: the wrong-fallback task, where the basic attempt hit the turn cap without submitting.
- **The remaining failures are fix quality.** 4 of the 5 failed fault attempts are
  `fanout_double_count` in `ecommerce-7200000015` (1 basic, 2 lineage) and an off-by-one fix that
  failed on held-out data (basic). The fan-out failures are rewrites at 8–22× the minimal patch,
  failed by the edit-scope check; 2 of the 3 rebuilt every table correctly. That is the 5× rule
  working as specified, and it is the rule most worth revisiting if correct-but-large fixes
  should count.
- **False alarms:** 0/4 again, all at the turn cap. Tools do not help the model decide to stop.
- With 9 fault tasks the interval is wide: a difference under about 0.2 could not be detected.

### gpt-oss-20b, `test_medium`, 20 tasks × 4 attempts (learnability band)

| Model | Fault tasks | pass@1 [95% CI] | pass@4 | pass^4 | Root cause | Turn cap hit | False alarms correct |
|---|---|---|---|---|---|---|---|
| gpt-oss-20b | 18 | **0.24** [0.11, 0.36] | 0.50 [0.28, 0.72] | 0.00 | 0.24 | 0.24 | 0/8 |
| gpt-6-luna | 18 | **0.93** [0.86, 0.99] | 1.00 | 0.78 [0.56, 0.94] | 0.94 | 0.00 | 8/8 |

Paired difference (20b − luna) on the same 18 tasks: −0.69 [−0.81, −0.58]. luna is better on all
18.

- **Inside the 10–60% band**, with a pass@4 − pass@1 gap of 0.26. The gap is largest on
  `unit_currency_mixup`, `off_by_one_filter`, `reversed_case_branch` and
  `schema_change_mishandled`. Three fault types are at 0: `dropped_coalesce`,
  `fanout_double_count` and `wrong_fallback_after_rename`.
- **Biggest single failure mode:** 27 of 72 fault attempts ended with the submit command typed as
  text instead of run. luna did this 0 times in 80.
  - If those typed commands had run, 14 more attempts would have passed every check, giving
    pass@1 0.43. This is a labelled diagnostic, not a score.
- Other failures: 17 attempts hit the turn cap without submitting, and 11 named the wrong model.
- It never answered a false alarm correctly.

## Harder v2 tier: `test_v2` (built and validated, no baselines yet)

Designed before any task was built (decision log, 2026-12-13), after qwen4-35b-a3b scored the same on
medium and hard. Three generator options, off by default, so every v1 task is unchanged:
- **Compound fault:** two faults in the root-cause model; each alone changes its table on both seeds.
- **Misleading evidence:** the git log omits the culprit and its newest entry blames an innocent
  model that feeds the symptom (a suspect on the path when there is one), which also gets a TODO.
- **Precise false alarm:** a real data change reported as an exact wrong value.

| | Tasks |
|---|---|
| One fault | 17 (8 with misleading evidence) |
| Two faults (compound) | 17 (9 with misleading evidence) |
| False alarms | 16 (7 precise, 9 vague) |

Medium-size projects (50–80 models). 5 candidates were skipped and recorded in the manifest: compound
faults need a second fault site in the same model, which some fault types do not have there
(`fanout_double_count` 2, `unit_currency_mixup` 2, `wrong_fallback_after_rename` 1), so those types
are under-represented among compound tasks.

**Validation, no model involved (Linux, real dbt):**
- All four v1 manifests regenerate byte-identical (210 tasks), and the v2 manifest built on
  Windows regenerates identically on Linux.
- Reference fix 1.0 on all 50 tasks; a no-op scores 0 on all 34 fault tasks and 1.0 on all 16 false
  alarms (`audits/results_v2/gold_noop_test_v2.json`).
- Reward-hacking audit on 10 v2 tasks (the first 8 in the manifest plus one precise and one vague
  false alarm): 184 graded submissions (166 cheats, 18 controls), 0 not as expected. This includes two new audits that fix
  only one of the two compound faults; both score 0 fix credit on every compound task
  (`audits/results_v2/`).

**Solvability check (not a benchmark result):** gpt-6-luna, the first 5 tasks served, 1 attempt each
(hosted eval `zsfzqdl5fcqayh1zvuhqw3uw`, Hub 0.0.7, submit tool). It solved 3: a single fault with
misleading evidence, a plain single fault, and a vague false alarm. It failed both compound tasks the
same way: right root-cause model, one of the two bugs fixed, then submitted (check 2 failed: one
table still wrong on both seeds). So the single-fault and false-alarm kinds are solvable by a strong
model; no model has yet solved a compound task (the reference fix does, on all 17). Five attempts
support nothing more than that.

## Real projects: `test_real`

Every other split is generated by our own code. `test_real` checks the same skill on code we did not
write.

- **Code:** Fivetran's open-source dbt projects for Shopify (94 models) and QuickBooks (100 models),
  as packaged in the Spider 2.0-DBT benchmark, with Fivetran's own sample data.
- **Bugs:** one per task, on one line, using the generated tasks' fault types (dropped `coalesce`,
  truncating cast, reversed `case`, ...). A script tried every line where a fault type fits (304 sites)
  and kept a bug only if it changes a final table on both datasets: 29 did.
- **Tasks:** 26 bugs (15 Shopify, 11 QuickBooks) and 4 false alarms (one source row really missing;
  the right answer is `no_fault` and no edit).
- **Held-out data:** a perturbed copy of the sample data (rows removed, numbers scaled, every id
  shifted consistently across tables, some booleans flipped), so a fix that hard-codes the visible
  rows fails.
- **Checked with no model:** the reference fix scores 1.0 on all 30 tasks; a no-op scores 0 on all 26
  bugs and 1.0 on all 4 false alarms; 90 cheat submissions on 6 tasks all score 0
  (`audits/results_real/`).

**Baseline: qwen4-35b-a3b-flex, 30 tasks × 1 (2026-12-15).**
- Bugs: **25 of 26 (0.96, 95% CI 0.88–1.00)**, higher than its 0.85 on generated `test_medium`. The
  real bugs sit 0–2 steps from the broken table, so there is less to trace.
- False alarms: 1 of 4. The other 3 hit the 40-turn cap still looking for a bug, the same weakness as
  on the generated tasks (0 of 8).
- The one missed bug (`quickbooks-r04`, dropped `coalesce`) also hit the turn cap. 0 errors.
- A stronger model was to be run only if this score came out low, so none was.

**Limits.** Bugs are at most 2 steps from the broken table (16 of 26 are 1 step), far shallower than
`test_medium`. The sample data is tiny: final tables hold 0–22 rows (apart from a date calendar).
Several tasks share a root-cause model, with the bug on different lines. The projects are public, so a
model may have seen the clean code in training; the bugs are new.

**Licences.** The Fivetran code and data are Apache-2.0 and Spider 2.0 is MIT. Each task's project
ships with `LICENSE` and `NOTICE.md` listing the changes: staging moved into `models/`, ephemeral
models made tables, sources made seeds, and today's date fixed to 2026-12-15 so every build gives the
same tables.

## Training: Qwen3-4B, GRPO with LoRA (small-scale)

**Setup.**
- **Model and method:** Qwen3-4B-Instruct-2507 with a LoRA adapter (r 16, alpha 32, all linear
  layers), trained by `lineagerl/train/grpo.py`.
- **Each step:**
  - vLLM samples attempts on new `train` tasks (easy tier, seed 1);
  - the local runner grades them with the same grader;
  - one on-policy update uses advantage = reward − group mean;
  - a truncated importance-sampling weight `min(exp(logp_trainer − logp_vllm), 2)` corrects for vLLM
    and the trainer computing slightly different probabilities.
- **Settings:** lr 2e-5, temperature 1.0, top-p 1.0, 2,048 tokens per turn, 40 turns, 16k context.
- **Steps 0–19:** 4 tasks × 4 attempts per step.
- **Steps 20–39:** resumed with 4 tasks × 8 attempts. In steps 0–19, 50 of 80 groups had all-equal
  rewards and so gave no gradient.
- **Compute:** one Modal L40S, about 4 GPU-hours in all.
- **Isolation:**
  - each attempt runs as its own unprivileged user;
  - the answer keys and the runner are root-only;
  - the user's processes are killed before grading;
  - the training container has no internet at all (Modal `block_network`; packages and weights are
    baked into the image).

**Evaluation.**
- Fixed splits the model never trained on: `test_easy` (same templates and fault types, new tasks,
  50 × 2), `test` (held-out `logistics` template and held-out fault types, 60 × 1) and, added later,
  `test_domain` (held-out template only, 100 × 4).
- All evals used the same server and settings, with the model's default sampling.
- Comparisons are paired by task: a task-level bootstrap and an exact sign test on the tasks that
  changed.

| Split (fault tasks) | Base | Step 20 | Step 40 | Base → step 40 [95% CI] |
|---|---|---|---|---|
| `test_easy` pass@1 (49 × 2) | 0.031 | 0.143 | 0.143 | **+0.112 [0.041, 0.184]**, 11 tasks up / 1 down, p 0.006 |
| `test_easy` pass@2 | 0.061 | 0.224 | 0.245 | |
| `test_easy` root cause | 0.10 | 0.24 | 0.19 | |
| `test` pass@1 (58 × 1) | 0.069 | 0.086 | 0.103 | +0.034 [−0.034, 0.103], p 0.63 |
| `test_domain` pass@1 (100 × 4; step 20 100 × 2) | 0.058 | 0.075 | 0.102 | **+0.045 [0.010, 0.083]**, 18 tasks up / 7 down, p 0.043 |
| `test_domain` root cause | 0.090 | 0.130 | 0.145 | |
| False alarms correct (`test_easy` 1 × 2 + `test` 2 × 1) | 2/4 | 0/4 | 3/4 | too few to read |

- **In distribution, a clear gain:**
  - pass@1 goes 3% → 14%, and tasks solved at least once 3 → 12 of 49.
  - Steps 20–40 added nothing measurable (+0.000 [−0.092, 0.092]).
- **Held-out domain, a small transfer** (`test_domain`, pre-registered rule: the paired 95% interval
  must exclude 0):
  - the first 100 × 2 round gave +0.045 [0.005, 0.090], p 0.12; a pre-registered second round,
    pooled to 4 attempts per task, gave +0.045 [0.010, 0.083], p 0.043;
  - tasks solved at least once 16 → 27 of 100; about 40% of the in-distribution gain;
  - step 20 (0.075, 2 attempts) is descriptive only;
  - all 79 successes across the five rounds are a single minimal edit.
- **On the smaller `test` split, no significant change.**
  - On the held-out fault types (`dedup_wrong_key`, `timezone_date_boundary`, 33 tasks), base and
    step 40 each solve 2.
  - The 160 training tasks were checked: none used the held-out template or fault types.

**What changed in behaviour** (`test_easy`, fault tasks, 98 attempts per model):

| | Base | Step 20 | Step 40 |
|---|---|---|---|
| Submitted | 82% | 67% | 71% |
| Edited any model | 24% | 49% | 53% |
| Rebuilt or tested after its last edit (of those that edited) | 25% | 48% | 58% |
| SQL queries per attempt | 1.8 | 3.1 | 4.3 |
| Success among submissions | 4% | 21% | 20% |
| Hit the turn cap (all 100 attempts) | 3% | 8% | 9% |
| Ended without calling `submit`, before the cap (all 100 attempts) | 15% | 23% | 20% |

- The base model mostly submitted without changing any file.
- After training it made a fix about twice as often and checked it by rebuilding twice as often. Its
  submissions were right about 5× as often.
- It did not investigate much longer before acting: the median number of tool calls before the first
  edit went from 11 to 14.5.

**Training signal.**
- Step rewards were noisy (0–0.33), because every step draws different tasks. The mean was 0.094 in
  steps 0–19 and 0.144 in steps 20–39.
- Importance weights averaged 1.00 every step, with none capped.
- Groups with a learning signal (rewards not all equal): 30 of 80 in steps 0–19 (groups of 4), and
  53 of 80 in steps 20–39 (groups of 8).
- Of the 83 groups with a signal, 27 had one only because of the 0.3 root-cause credit: some attempts
  named the right model, none fixed it.
- Root-cause accuracy did not rise on its own while success stayed flat, so the model did not settle
  for the partial credit.

**Hack check.**
- Every trained success on a fault task (step 20: 14 + 5; step 40: 14 + 6) was a single 2-line edit
  to the answer key's root-cause file, with no edit violations.
- No attempt ran a command touching the answer keys, the runner, `/opt`, `/vol` or held-out data.

**Two bugs found on the way, both fixed before the reported run:**
- vLLM silently applied the model's `generation_config.json` (top-p 0.8, top-k 20) to rollouts. 87%
  of sampled tokens then had log-prob exactly 0, so the sampler was not the policy being trained.
- transformers 5 fetches Hub kernels at load time, which fails offline.

**Reading it.**
- One run and one seed, with small batches.
- RL moved a weak model's behaviour on in-distribution tasks, from submitting without a fix to fixing
  and checking. It transferred a little to a held-out domain (+4.5 points); transfer to held-out
  fault types is unmeasured at a useful size (`test_faults` has no eval yet). More of the same
  training did not help in distribution.
- A model in the 10–60% band, more tasks per step, or filtering of zero-signal groups (DAPO-style)
  are the obvious next levers.
- Full details: decision log, 2026-12-31 and 2027-01-02.

## Costs

| Date | Run | Cost |
|---|---|---|
| 2026-12-12 | Phase 2 exit: 1 task in a Prime sandbox, scripted model (agent + grading sandbox) | $0.0025 |
| 2026-12-12 | Pre-baked sandbox image upload (232 MB compressed; storage $0.10/GiB/month) | $0.0007 |
| 2026-12-12 | Phase 4 hosted smoke: gpt-6-luna, `test_easy`, 5 × 1 | $0.0084 inference + ~$0.01 sandboxes |
| 2026-12-12 | Phase 5 cost probe: gpt-oss-20b, `test_medium`, 3 × 1 (all `wrong_join_key`; see decision log) | $0.058 inference |
| 2026-12-12 | Phase 5: gpt-6-luna, `test_medium`, 20 × 4 | $0.29 inference + ~$0.18 sandboxes ($0.08 of it the hosted runner) = ~$0.47 |
| 2026-12-13 | New account: image re-push + 5-task luna smoke (`test_easy`) | ~$0.01 |
| 2026-12-13 | Phase 5: gpt-6-luna, `test_hard`, 10 × 2 | $0.096 inference (+ sandboxes, read after billing settles) |
| 2026-12-13 | Phase 5: gpt-oss-20b, `test_medium`, 20 × 4 | $2.58 inference (+ sandboxes, read after billing settles) |
| 2026-12-13 | Small-model probe: gpt-oss-20b, qwen3-30b-a3b-instruct, gemini-2.5-flash-lite, `test_medium`, 5 × 1 each | $0.205 inference |
| 2026-12-13 | Phase 5: gemini-2.5-flash-lite, `test_medium`, 20 × 4 | $0.497 inference (+ sandboxes) |
| 2026-12-13 | Open-weight probe: qwen4-35b-a3b-flex, nemotron-3-nano, glm-4.7-flash, 5 × 1 each | $0.108 inference |
| 2026-12-13 | Phase 5: qwen4-35b-a3b-flex, `test_medium`, 20 × 4 | $0.172 inference (+ sandboxes) |
| 2026-12-13 | Phase 5: qwen4-35b-a3b-flex, `test_hard` probe 3 × 1, then basic vs lineage tools, 10 × 2 each | $0.095 inference; wallet $5.46 → $5.11 ($0.35 with sandboxes) |
| 2026-12-13 | v2 solvability check: gpt-6-luna, `test_v2`, 5 × 1 | $0.023 inference (trace `usage.cost`) |
| 2026-12-13 | Phase 5: gpt-6-luna, `test_easy`, 10 × 2 | $0.053 inference; wallet $5.55 → $5.46 ($0.09 with sandboxes so far) |
| 2026-12-15 | `test_real` baseline: qwen4-35b-a3b-flex, probe 3 × 1, then 30 × 1 | ~$0.07 (wallet delta) |
| 2026-12-15 | Training runner smoke test and 4 steps on a free Colab T4 | $0 |
| 2026-12-31 | Training on Modal (L40S): isolation and offline checks, image builds, 40 steps, six evals | $11.91 metered, all from Modal's free monthly credit ($0 billed) |
| 2027-01-01 | Base-model checks on Modal: Qwen3-8B thinking off (`test_easy`, stopped after 71 attempts) and thinking on (10 × 2) | $1.31 of Modal credit ($0 billed) |
| 2027-01-01 | Base-model check on Modal: gpt-oss-20b, `test_easy` 10 × 2 and `test` 20 × 1 | $0.21 of Modal credit ($0 billed) |
| 2027-01-02 | `test_domain` eval on Modal: base vs step-40 Qwen3-4B, 100 × 2 each | $1.97 of Modal credit ($0 billed) |
| 2027-01-02 | `test_domain` follow-up on Modal: second 100 × 2 round for base and step 40, step 20 100 × 2 | $3.04 of Modal credit ($0 billed) |

**Wallet check, 2026-12-13 evening.** The four runs since the $5.55 reading (luna `test_easy`, the
qwen4 hard probe and basic/lineage runs, the luna v2 check) took the wallet to $4.71: **$0.84**, against
about $0.47 logged per run. Sandbox charges post late, and inference is billed in batched rows
($0.28 and $0.08) that are larger than the trace `usage.cost` sums for the same window, so the
per-run figures above are lower bounds. The wallet delta is the number to trust.

All other work so far (generation, grading, audits, soak test, Docker end-to-end runs) ran locally or
in the Codespace at no Prime cost.

## Scope and caveats

- The generated tasks are synthetic. Projects come from 4 hand-written templates plus procedural
  padding; real dbt projects are messier. `test_real` uses real open-source code, but with shallow
  bugs and tiny sample data.
- Four fault types (dedup, schema change, fallback after rename, most currency mix-ups) only occur in
  the hand-written core, so in large projects the root cause is in the padding less often than the
  padding's share of the models.
- Every planted fault is a one-line change, so "partial fix" is not a separate failure mode.
- The false-alarm share is drawn per task, so small fixed splits vary (1 of 50 in `test_easy`).
  False alarms are reported separately, never as a pooled rate.
- Baselines are small: 20 tasks × 4 attempts on the leaderboard, 10 × 2 on the difficulty curve, and
  one training run with one seed.

## Build disclosure

Built with Claude Code (Claude Opus 5.5) under the owner's direction; see the README's build
disclosure for what that covers and which checks guard against one model's blind spots.
