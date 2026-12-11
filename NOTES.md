# LineageRL decision log

Newest first. Every keep, drop and fix decision, with its reason.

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
