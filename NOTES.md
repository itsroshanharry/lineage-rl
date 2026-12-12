# LineageRL decision log

Newest first. Every keep, drop and fix decision, with its reason.

## 2026-12-12: Phase 1 exit run, 1,000 tasks (generator g2.2): PASS

- **Run.** `scripts/generate.py --n 1000 --seed0 100000 --out data/phase1_exit`, at the commit in
  `data/phase1_exit.commit`. The first session stopped at 734/1000 (0 errors) when the session
  ended. `--resume` was added: it replays the grid's random draws for the tasks already done and
  appends the rest, so the task sequence is the same as an uninterrupted run. The generator code
  did not change between the two parts.
- **Exit criteria** (`analysis/phase1_exit.py data/phase1_exit`):
  1. 1,000/1,000 generated, 0 errors (14 needed a structure retry).
  2. All 903 fault tasks change a mart or fail a test. A fault that fails to compile is never
     planted (`_plant` skips it).
  3. All 97 false-alarm tasks change a mart with no code fault and no patch.
  4. Every project passed its tests on 3 data seeds (visible, held-out, third).
- **Spread.** Templates 334/333/333; each of the 12 fault types 73–80 tasks. Achieved depth 0–9
  (1–6 hold 94%); the depth target was hit exactly on 416/903 and within 1 on 630/903. Symptom
  style used: wrong_value 58%, vague_report 28%, test_fail 14%; the requested style was honoured
  on 671/903. Sizes 15–300 models (n_models within ±2 of target on 984/1000).
- **Distractors.** 823 fault tasks have a git log; the culprit commit is in 409 of them (50%).
  2,764 code distractors kept. Mean 2.1 suspects per fault task.
- **Time.** Mean 2.2 s per task, p95 4.9 s, max 16.4 s (Windows).
- **Not done in Phase 1, by plan:** the held-out `logistics` template (needed for the Phase 4
  test split).

## 2026-12-12: sqlglot lineage cross-check

- **What it does.** `tests/sqlglot_crosscheck.py` compares, for every column of every model, the
  generator's direct parents with the leaves sqlglot 30.40.0 traces through the rendered SQL.
- **Result** (3 templates × structure seed 1, n_models=80, fanout 2, suspects 2): 1,523/1,523
  columns agree, with 0 disagreements.
- **Checked that the agreement is not vacuous:**
  - 428/450 columns (ad_spend) have non-empty lineage;
  - sqlglot resolves the multi-source columns, e.g. `coalesce(report_date, date_start)`, and
    traces through left joins and CTE-free aggregates;
  - a deliberately wrong lineage entry (`date_stop`) is flagged as a disagreement.
- **Why the probe's 5 disagreements (literals, `count(*)`) are gone.** The IR records no parent for
  those columns, and that is what sqlglot reports as well.

## 2026-12-12: Template 3, `ad_spend`; Linux parity on all three templates

- **`ad_spend`.** Campaigns (SCD); Google spend in micros; Meta spend with an API v2 migration
  (renamed date column, new amount column, weekly legacy rows); a conversion pixel that re-sends
  events; FX rates. 22 core models, 6 marts, 15 sites covering all 12 fault types.
- **Fix: one site was undetectable on the first self-check.** `dropped_coalesce` in
  `int_campaign_results` never fired, because every campaign with spend also had conversions.
  Rather than drop the site, the data was made realistic: awareness campaigns run no conversion
  pixel, so some campaigns have spend and no conversions. The self-check then passed, and the
  other two templates still pass.
- **dbt parity on Linux** (Codespace, `tests/dbt_parity.py`, structure seed 1, data seed 11):
  18/18 cases identical (all table hashes and failing tests). Each template was checked clean plus
  5 fault cases: dropped_coalesce, fanout, tz, schema change and dedup, where present.
- **Grid of 90 tasks over the three templates:** 90/90 generated, 0 errors, mean 2.1 s.
  - Achieved depth 0–8.
  - Requested style honoured on ecommerce 19/28, saas 23/27 and ad_spend 26/29.
- **Depth 0 exists.** A `test_fail` symptom can name a test on the faulty model itself, for example
  `unique_int_subscription_billings_subscription_id` for a grain fault. It is kept: it is a real,
  easy case. It is recorded as depth 0, and tiers use achieved depth.
- **Codespace sync.** `git pull` inside the Codespace has no credentials over `gh codespace ssh`,
  so the sources are copied in with `gh codespace cp` (the owner's `gh` login). Making `git pull`
  work there is still to do.

## 2026-12-12: Template 2, `saas_billing`

- **The template.** Accounts (SCD), plans priced in cents, subscriptions with a legacy plan column,
  an invoice feed that re-sends corrected rows, and a billing-v2 migration after which amounts
  arrive only in cents. 22 core models, 7 marts, 15 fault sites covering all 12 fault types.
- **Self-check** (`tests/check_template.py saas_billing`) passed on the first run:
  - the clean project passes its tests on 3 seeds;
  - every site builds, changes its own table, and changes a mart or fails a test.
- **Changed before the first run.** The wrong join key was `i.invoice_id = s.subscription_id`. The
  id ranges never overlap, so every row would drop out, which is too loud. It is now
  `i.subscription_id = s.account_id`, and subscription ids start at 1 so the ranges overlap.
- **Grid of 80 tasks over both templates:** 80/80 generated, 0 errors.
  - saas_billing achieved depths 1–8.
  - The requested symptom style was honoured on only 19/36 saas_billing fault tasks. Usually a
    `test_fail` was requested for a fault that fails no test. This is recorded per task.
- **Cosmetic, to fix:**
  - filler names can get `_2` suffixes;
  - a count column such as `n_account_revenue` reads as "total n account revenue" in vague
    reports.

## 2026-12-12: Settings: size, depth, fan-out, suspects, distractors (generator g2.1)

**Added**
- `filler.py`:
  - `prune` drops leaf marts until the project fits `n_models` (15 is the floor; the core has 23);
  - `grow` adds analysis branches (anchor → 1–4 derive steps → optional dimension join → mart),
    with generic fault sites: reversed CASE, off-by-one on a flag or filter, truncating re-cast,
    dropped coalesce on a left join, wrong join key;
  - `fanout` raises the chance of dimension joins and of shared intermediates;
  - `n_suspects` adds harmless money re-casts.
- `distractors.py`:
  - code distractors (TODO/FIXME comments, int→varchar→int casts, `nullif(x, -999999)`), each kept
    only if the edited model's table is unchanged on both seeds and its tests still pass;
  - a fake `git_log.txt`; the culprit commit, with a bland message, is included in 50% of fault
    tasks, so neither "ignore the log" nor "blame the log" is a reliable shortcut.
- Variant builds (`executor.build_variant`) rebuild only the fault model and its descendants
  into a separate schema.
- `generate_task` retries up to 6 structure attempts. Candidates are scored on (style honoured,
  |depth − target|). The final project must also pass its tests on a third data seed.
- `scripts/generate.py` runs a settings grid and writes an index, an error log and a summary.

**Fixes from the 100-task grid runs**
- *Prune deleted a mart that another mart reads* (`customer_ltv` ← `segment_summary`): 5/100
  errors. Fixed: only leaf marts are dropped.
- *Rename-fallback undetectable in 3/100 tasks.* The fault moves customers between cohorts, so the
  totals in `acquisition_cohorts` stay the same and a `vague_report` cannot describe it. The site
  was skipped instead of trying another symptom style. Fixed: the requested style is tried first,
  then the other styles as a lower-scored candidate.
- `wrong_value` keys now come from the aggregate's grain, and `vague_report` skips `avg_*` columns.

**Result** (grid of 100: n_models 15–300, depth 1–6, fanout 0–3, distractors 0–10, suspects 0–5,
10% false alarms)
- 100/100 generated with 0 errors; mean 2.6 s, max 12.6 s per task (Windows).
- Achieved depth: 1:17, 2:15, 3:10, 4:27, 5:10, 6:10, 7:1. The target was hit exactly on 47/90
  and within 1 on 70/90.
- Some fault types are pinned by structure: `wrong_fallback_after_rename` is always at depth 4
  (only the all-history mart sees it) and `fanout_double_count` at 2–3.
- **Decision:** difficulty tiers are built from *achieved* depth and style, which are recorded in
  every task's answer key, not from the requested ones.
- Requested symptom style honoured on 64/90 fault tasks. The usual miss is `test_fail` on a fault
  that fails no test, which falls back to `wrong_value`.
- `n_models` lands within ±2 of the target: a pruned mart can take several models with it, and a
  branch's last mart can overshoot by one. The actual count is recorded.

## 2026-12-11: Linux checks in the Codespace

- **Codespace.** `lineage-rl-dev-6q694gw57592rxj9` (Linux 6.8.0-1070-azure, Python 3.12, uv sync of the
  same lock).
- **Parity, executor vs dbt, on Linux:** identical results for clean,
  `dropped_coalesce@stg_customers`, `fanout_double_count@stg_customers` and
  `timezone_date_boundary@stg_web_orders`.
  - On Linux each dbt command (`seed`, `run` or `test`) takes about 5 s for the 23-model project.
    The full check (4 cases × 3 commands) took 62 s.
- **Cross-platform determinism.** The JSON of 3 generated tasks (off_by_one, fanout, currency)
  hashes to `69237d7528cf3c21` on both Windows and Linux. That covers the files, symptoms, answer
  keys and reference hashes.
- **Owner decisions:**
  - agent and grading sandboxes use Prime sandboxes (the `prime` runtime);
  - commits carry no co-author trailers;
  - CLAUDE.md is kept out of the repo until the README disclosure question is settled.

## 2026-12-11: Phase 1 started

**Research (no spend).**
- verifiers pinned at 0.5.1: it is PyPI latest, and also prime-rl main's submodule `0f8c7f7` (tag v0.5.1).
- Read the docs at that commit: tasksets, runtimes, building-environments, agent, debugging and harnesses.
- Studied pycode-env 0.2.5:
  - taskset: file mode, solver marker, `PyCodeAnyTask` routing, harness guard;
  - grader: `run_pytest.py`;
  - REPORT: verifier design, F10.
- Read the probe's REPORT, generator, run_probe and regrade_v2.

**Decisions.** The architecture decisions D1–D8 are in PLAN.md. In short:
- **Generator.** A typed IR emits the SQL, the lineage and the fault sites together.
- **Executor.** An in-process DuckDB executor replaces dbt at generation time. Reason: a
  16-model `dbt build` took 24 s on Windows.
- **Tools.** The tools are an in-sandbox CLI. Reason: verifiers toolsets cannot see the agent's
  workspace.
- **Linux.** Linux work runs in a GitHub Codespace, at the owner's request.

**Fix: the probe's tests depended on the data.** Its control totals and cutoff date were computed
from the seed data. Grader check 3 needs every test to pass on a second, held-out seed, so the
tests are now generic: not_null, unique, accepted_values, and reconciliations between layers.

**Fix: `wrong_fallback_after_rename` was undetectable in every structure.**
- Cause: legacy rows predate every reporting cutoff, so the filter hid the fault.
- Fix: a realistic all-history mart, `acquisition_cohorts` (first order month per customer).
  The fault now changes it.
- Remaining: 1 task in 48 still had no detectable site for this type. These must be retried
  with the next sub-seed and the rejection rate logged; that is not done yet.

**Finding: `dbt build` skips models downstream of a failing test.**
- In the fan-out fault, `segment_summary` was never built.
- So the grader and the parity check use `dbt seed` → `dbt run` → `dbt test`, which builds every
  table even when tests fail.
- An agent may still run `dbt build` itself.

**Parity check, executor vs dbt** (`tests/dbt_parity.py`, Windows, ecommerce structure seed 1,
data seed 11). Hashes of all 23 tables and the failing-test sets are identical for:
- the clean build;
- `dropped_coalesce@stg_customers`;
- `fanout_double_count@stg_customers`;
- `timezone_date_boundary@stg_web_orders`.

It still has to be repeated on Linux (Codespace) and over more seeds.

**First slice: ecommerce core, 23 models, 12 fault types, 19 sites.**
- Clean builds pass every test on 3 data seeds.
- Every site builds without a compile error, and every site changes a mart or fails a test.
- 48 generated tasks: 47 OK and 1 rejected (above), at about 1.8 s per task. Each task is about
  94 KiB, mostly seed CSVs.

**Known gaps to fix next** (seen in the 48-task smoke test):
- `wrong_value` symptoms treat date columns as keys in `customer_ltv`. They should use the
  aggregate's group-by columns.
- `vague_report` can pick `avg_*` columns, whose sum is meaningless. Exclude them.
- Settings not yet implemented:
  - the `n_models` filler;
  - `fault_depth` targeting;
  - `fanout`, `n_suspects` and `n_distractors`;
  - the fake git log.
- Templates: only ecommerce exists. Still to build: `saas_billing`, `ad_spend`, and
  `logistics` (held out).
- Not done yet: the sqlglot lineage cross-check, and the 1,000-task / 3-seed exit run.
