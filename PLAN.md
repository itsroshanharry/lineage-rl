# LineageRL build plan

Living document. The phases and exit criteria come from the project brief. This file records the
architecture decisions, the order of work and the open questions. Decisions are logged with
their reasons in `NOTES.md` as they happen.

## What I checked before planning (2026-12-11)

| Thing | Finding | Consequence |
|---|---|---|
| verifiers | Latest on PyPI is 0.5.1. prime-rl `main` (64a81ca, 2026-12-11) pins its `deps/verifiers` submodule at `0f8c7f7` = tag v0.5.1. Only the `verifiers.v1` API exists. | Package dep `verifiers>=0.5.1`, locked at 0.5.1. Re-check the hosted runner's version in Phase 4 (pycode-env F10: a floor above the runner makes it upgrade). |
| v1 concepts | `Taskset.load()` may be an infinite generator (`INFINITE = True`). Hosted runs rebuild each task from its `TaskData` alone. `ScoringConfig(mode="isolated")` + `artifacts` + `stage_verifier` give a fresh grading sandbox. `vf-validate` runs the gold and no-op checks. | Everything that varies per task goes into `TaskData`, including the mode and data seeds (pycode-env lesson). |
| Harnesses | Built in: `bash` (bash + edit tools, run inside the sandbox; outputs truncated with a note), `null`, `rlm` (nano-rlm over ACP, MCP tools as IPython skills), plus codex, claude-code and others. | Phase 2 reuses `bash` and `rlm`; nothing of our own is needed for the RLM harness. |
| Task tools (MCP) | A `Toolset` server runs on the evaluator, or in its own VM. It never sees the agent's workspace. | Tools that read files or query the agent's DuckDB must run **inside** the sandbox. See D5. |
| dbt / DuckDB | dbt-core 1.12.8, dbt-duckdb 1.11.1, duckdb 2.0.1 and sqlglot 30.40.0 are current. A 16-model `dbt build` takes ~24 s on Windows; `dbt parse` alone takes ~6 s. | Generation must not call dbt (D3). Grading uses dbt. Grading time is measured on Linux. |
| pycode-env | Isolated file mode with a solver marker, a run-time harness guard, fail-closed infra errors, a 19-item cheat suite, and diagnostics in `trace.info`. | Copied in design (D7, D8). |

## Architecture decisions

**D1. Pins.** Python 3.12 through `uv`. Dev group: dbt-core 1.12.8, dbt-duckdb 1.11.1, sqlglot
30.40.0, pytest 8.4.2. Runtime: duckdb 2.0.1, verifiers ≥ 0.5.1. The sandbox image installs the
same dbt and duckdb pins.

**D2. Linux work runs in a GitHub Codespace** (owner's choice). This covers grading, soak tests,
`vf-validate`, `vf-run` and hash parity. It needs a private repo, `itsroshanharry/lineage-rl`, and
a `.devcontainer/`.

**D3. The generator is a small typed IR, not hand-written projects.**
- A *relation* has typed columns with semantic roles (key, fk, date, ts, money, qty, category,
  flag and so on).
- A *pattern* (stage, derive, filter, join, union, dedup, aggregate, window, rename-compat,
  fx-convert and so on) maps input relations to an output relation. It emits both the SQL and
  the column-level lineage, so the lineage comes free and is cross-checked by sqlglot.
- Domain templates supply source schemas, a data generator, and a hand-shaped "story" core
  (staging → intermediate → marts). A procedural filler grows the DAG to `n_models` with the
  same patterns. Fan-out, suspects and distractors are knobs on the filler.
- Builds during generation run in an **in-process DuckDB executor**: refs are substituted, and
  the models run in topological order as `create table … as`. This takes milliseconds rather
  than tens of seconds.
- A sample of tasks is checked to give hash-identical tables under real dbt. That check is a
  test, and it runs on Linux too.

**D4. Schema/SQL never depend on the data.**
- The SQL and tests are a function of `(template, structure_seed, settings)`.
- The seed CSVs are a function of `(template, data_seed)` alone.
- There are no data-derived constants in SQL or tests: the probe hard-coded control totals and a
  data-derived cutoff, and those are removed. Tests are generic (not_null, unique,
  accepted_values, relationships) or reconcile one layer against another, such as a mart total
  against the staging total.
- Every task has a visible data seed and a held-out data seed. Phase 1 checks that each project
  builds and passes its tests on 3 seeds.

**D5. Agent tools are an in-sandbox CLI, `lrl`.** It is written into the sandbox during setup and
works with any harness that has a shell (bash, rlm, codex …).
- `lrl read F…`: read many files at once, with truncation noted.
- `lrl build` / `lrl test`: wrappers that bound and summarise dbt's output.
- `lrl sql "…"`: a bounded DuckDB query.
- `lrl submit --model M --columns a,b --verdict fault|no_fault`.
- The `lineage_tools` variant adds `lrl upstream model.col`, `lrl downstream model.col`,
  `lrl profile table` and `lrl diff a b`.
- Which subcommands exist is a per-task data field (`tools`), so hosted runs behave like local
  runs.
- If small models use a CLI much worse than function tools, Phase 2 may add a thin custom
  harness that exposes the same commands as function tools. Decide on evidence.

**D6. TaskData = spec + answer key.**
- The spec holds the template, the structure seed, the settings, the visible and held-out data
  seeds, the mode and the tools.
- The project files are regenerated from the spec in `setup` on the evaluator. A stored content
  hash makes a generator drift fail loudly.
- The answer key holds:
  - the root-cause model, the derived faulty columns, the fault type and the minimal patch;
  - the reference table hashes (root-cause table and every mart) on both data seeds;
  - the hashes of the original files.
- Nothing from the answer key is put into the prompt or the agent's sandbox.

**D7. Grader v3: isolated, file mode as in pycode-env.**
- `finalize` runs in the solver sandbox and does four things:
  - writes the solver marker;
  - reads the submission;
  - hashes every project file against the originals, recording edits outside `models/`;
  - normalises `models/` into regular `.sql`/`.yml` files under size caps, replacing symlinks
    and dropping anything else.
- Only `models/` crosses into the grading sandbox. `stage_verifier` writes the grader's own
  seeds (both data seeds), tests, `dbt_project.yml` and profiles.
- The grader refuses to grade if the solver marker is present.
- It builds the agent's models against each seed and hashes the root-cause table and the marts
  (`ORDER BY ALL`, canonical value formatting). It compares those hashes to the reference and
  collects the test results.
- Every attempt's grading log is appended to `trace.info` and never overwritten.
- Infrastructure faults raise: they are never recorded as a 0 score.
- Guard: a tool harness without isolated scoring is refused before the model is called.

**D8. Reward.**
- `success` = all checks 1–5 pass.
- `reward` = 0.3·root-cause + 0.7·(checks 2–5). The weights live in config.
- A rewrite whose diff is more than 5× the minimal patch fails or is penalised, by config.
- Diagnostics: `column_f1`, `diff_ratio`, `build_failed`, `turns_used`, `hit_turn_cap`,
  `first_failing_check` and `graded_in_fresh_sandbox`.

## Order of work

### Phase 1: Generator v2 (local, free; parity checks in the Codespace)
1. IR, SQL emission and lineage; in-process executor; dbt project writer. *(started)*
2. Domain `ecommerce`, end to end with the 6 probe fault types. Compare the in-process build
   with a dbt build.
3. Fault library: add tz/date-boundary, dedup-wrong-key, unit/currency, schema-change,
   aggregation-grain and reversed-CASE, for 12 fault types.
4. Domains `saas_billing` and `ad_spend`. A fourth, `logistics`, is held out for the test split.
5. Settings: `n_models` filler, `fault_depth` placement, `fanout`, `n_suspects`, `n_distractors`
   (code, plus a fake `git_log.txt`), `symptom_style`, and `false_alarm` (a real data shift on
   the visible seed with no code fault).
6. Answer key, with faulty columns derived from data, and lineage JSON with the sqlglot
   cross-check log.
7. Exit run: 1,000 tasks across a settings grid with 0 errors; every fault detectable and never
   a compile error; false alarms detectable without a fault; 3-seed builds.

### Phase 2: Harnesses
`lrl` CLI with both variants; bash harness default; rlm config. One task end to end per
harness locally, then once in a Prime sandbox (ask before spending).

### Phase 3: Grader v3
Grader script, isolated scoring, audits (≥ 15 cheats), and a soak test of 500 correct + 500
wrong fixes in the Codespace. Grading time per tier is measured.

### Phase 3.5: Realism of large projects (added 2026-12-12, before Phase 4 fixes the test splits)
The models that pad a project from its ~20-model core up to 300 come from a few generic steps
(score, band, flag, rank), so large projects read as repetitive. Risks: the "too big to read at
once" pitch looks synthetic, and a model can learn the generator's habits instead of debugging.
1. **Richer filler, per domain.** Add step patterns analysts actually build: cohort, funnel,
   retention and snapshot-style models, written per domain (SaaS: churn by plan, MRR movements;
   e-commerce: repeat-purchase rate, basket size; ad spend: CPA by channel, conversion funnel),
   with business-like names and varied branch shapes. Each pattern carries its own fault sites
   (wrong date window, wrong cohort key, funnel double counting). Rerun the self-checks, the
   1,000-task exit run and the audits afterwards.
2. **Does padding matter?** At the same fault depth, compare core-only projects with padded ones.
   This is free with the scripted checks; with a model it is part of the Phase 5 difficulty curve.
   If scores barely move with size, report that the padding is noise.
3. **A real-project check** (moved forward from Phase 6, when the budget allows): plant faults in
   1–2 real open-source dbt projects (licences checked) and compare against the synthetic tiers.
4. State the limitation plainly in the README's "Scope and caveats".

Status (2026-12-12): step 1 done in generator g3.0 (see NOTES). It found that the search space
upstream of the symptom stays near 15 models at every size. Fixed by interposing a quarter of the
padding inside the existing lineage: the median is now 15 / 16 / 26 / 37 by size tier, and the
fixed splits were frozen on that generator (g3.0). Step 2's structural part is
`analysis/search_space.py --padding-ablation`; its model part runs in Phase 5. Step 3 waits for budget.

### Phase 4: Package
`load_environment`/taskset with splits `train` (infinite), `test` (held-out template and fault
types), and `test_easy`/`test_medium`/`test_hard`. Then `vf-validate`, a private Hub push and a
5-task hosted smoke test (ask first).

### Phase 5: Baselines
Ask before every paid run, with a cost estimate. gpt-oss-20b and gpt-6-luna, then the
difficulty curve and the harness comparison.

**Cost estimate (2026-12-12).** Prices from `prime inference models`: gpt-oss-20b $0.20 in /
$0.30 out per 1M tokens; gpt-6-luna $0.10 / $0.50. In the probe, a gpt-oss-20b run with
`read_files` and 40 turns cost about $0.05, and a luna run about $0.005; medium-tier projects are
about 4× larger, so expect roughly $0.05–0.10 (20b) and $0.01–0.02 (luna) per run. Sandboxes add
about $0.0025 per task.

| Run | Runs | 20b | luna |
|---|---|---|---|
| Hosted smoke test (Phase 4) | 5 | $0.25–0.50 | $0.05–0.10 |
| Medium tier, 20 × 4 | 80 | $4–8 | $0.8–1.6 |
| Difficulty curve, 3 tiers × 10 × 2 | 60 | $3–6 | $0.6–1.2 |
| Held-out split, 20 × 2 | 40 | $2–4 | $0.4–0.8 |

The wallet holds $0.76, so the full Phase 5 plan needs about $10–20 more. With the current wallet,
only the luna smoke test and a few single 20b runs fit.

**Update after the hosted smoke test (2026-12-12).** On `test_easy`, gpt-6-luna used about 35k tokens
and cost **about $0.002 a run** ($0.0084 for 5), roughly 5× under the estimate above. Luna rows in
the table are therefore about $0.15–0.35 for the medium tier and $0.1–0.25 for the difficulty curve.
gpt-oss-20b has not been measured on this environment; the probe's $0.05 a run stays the planning
figure until a 2–3 run measurement replaces it.

## Revision (2026-12-12): related work, pre-baked image, evidence paths, real projects

Proposed after reviewing related work. Not yet approved by the owner.

### What the research found

| Source | What it is | What it means for LineageRL |
|---|---|---|
| **DataTrace** (arXiv 2611.18926, KDD 2027 D&B; UCLA and HKUST(GZ)) | Root-cause localization on DuckDB and dbt-style pipelines with injected faults. 83 runnable environments, about half adapted from Spider2 and BIRD-CRITIC; 18 real OSS dbt projects and 10 mined incidents. The frozen leaderboard is 64 tasks × 2 repeats. Tools include `trace_lineage`. Headline metric is RC@1^g: the right answer **and** evidence recall ≥ 0.5 over the lineage path from symptom to fault. Seven proprietary models average 48% RC@1, and 18% of their correct answers are unsupported by evidence. In-loop GRPO on a 30B MoE raised RC@1 from 0.29 to 0.37 and cut the unsupported rate from 0.16 to 0.05. | **The core idea is published.** Cite it and don't claim novelty for symptom-to-root-cause on dbt. A correction to the earlier summary: DataTrace *does* have a repair check (repaired outputs match the reference and tests pass), but it does not rank by it. Code is on an anonymous review host, and no code or data licence could be verified. |
| **pipeline-triage-bench** (GitHub, MIT, 0 stars) | 33 incidents on a simulated DuckDB/dbt platform, scored on the decision (rerun, backfill, fix, escalate or leave alone), root cause, end state and restraint | Restraint is close to our false alarms. Cite it. |
| **Spider 2.0-DBT** (xlang-ai/Spider2, MIT) | 68 dbt *build* tasks on DuckDB, made from Fivetran dbt packages (Apache-2.0) | Not root-cause analysis, so no score calibration. It is a source of **real projects with DuckDB data**. |
| **ELT-Bench** / **ELT-Bench-Verified** (arXiv 2504.04808 / 2603.29399) | 100 Airbyte, dbt and Snowflake pipelines. Verified found benchmark-attributable errors in 82.7% of the 81 failed tasks it audited, most of them evaluation scripts too strict about equivalent representations. Fixing them raised the agents' score from 22.7% to 32.5%. | Our grader compares against reference SQL, not hand-written answers, but strict hashing can still reject a **correct but differently written fix**. That needs its own audit (R3). |
| **Prime Hub** (`prime env list --search` dbt, lineage, duckdb, pipeline) | One dbt environment (`diicell/dbt-trivial`, which generates models) and nothing on lineage or root cause | The Hub gap is real. |
| **Prime Images** (docs.primeintellect.ai/sandboxes/images) | Images are built in the cloud with `prime images push name:tag`, private by default, can be published, and are referenced as `prime/<user>/<image>:<tag>`. Storage costs $0.10 per GiB-month. The first boot of a new image can sit in PENDING for minutes. `TaskData.image` sets the image per task. Sandboxes can be fully offline (`network.allow = []`). | Pre-baking fits: every sandbox (agent and grader) currently pip-installs dbt; agent setup (install, project, prebuild) took 45 s on Prime and 58 s in Docker. **Not documented:** whether hosted evals and hosted RL can pull a private image. Publishing it avoids the question, since it holds no answers. |

### Where LineageRL still differs

What still sets LineageRL apart is stated against DataTrace:
1. **Fix-at-source is the headline metric, and it is checked on a held-out data seed.** Hard-coding fails. DataTrace ranks by localization.
2. **The generator is procedural with settable difficulty:** an endless `train` split, projects from 15 to 300 models, and a search space that grows with size. DataTrace has a fixed 83-environment library.
3. **False alarms** (no fault, edit nothing).
4. **Hardened grading:** a 19-cheat audit and a 1,000-grade soak test.
5. **verifiers v1 on the Prime Hub,** aimed at training small models.

### Changes to the plan

- **R1. Pre-baked sandbox image (Phase 4, before the Hub push).**
  - A `Dockerfile` in the repo bakes the pinned dbt, duckdb and sqlglot into `/opt/lrl/venv`, plus `lrl` and the grader script. Each task's project is still written in `setup` (small files), so there is one image, not one per task.
  - Then:
    1. Build and test it locally in Docker (free).
    2. `prime images push`, then publish the image.
    3. Point `TaskData.image` at it and set **both sandboxes fully offline**.
  - Keep the pip path as a fallback (`image_mode = "baked" | "install"`).
  - Measure setup time before and after.
  - Cost: under $0.10 a month of storage. Ask before pushing.
- **R2. Evidence-path diagnostics, after DataTrace (free).**
  - The gold witness is the lineage path(s) from the symptom model to the root cause; the answer key already has the lineage.
  - "Inspected" means the models the agent read or queried. It is parsed **on the evaluator from the trace's tool calls**, never from a file the agent can write.
  - Report evidence recall, RC@1^g and the unsupported-correct rate as **diagnostics only**: they are not in `reward`, because an agent can game them and one witness path under-credits other valid investigations.
- **R3. An equivalent-fix audit (free; the lesson from ELT-Bench-Verified).**
  - For each fault type, write 2–3 correct fixes that differ from the reference: reordered predicates, `coalesce` vs `case when … is null`, `ifnull`, a different but equivalent cast, a rewritten join condition, and similar.
  - Every one must score 1.0. Any that fails is a grader false negative, and the canonicalisation must be fixed or the limit documented.
  - When model results arrive, hand-review every failure that built and named the right root cause.
- **R4. A real-project split, `test_real`** (was Phase 3.5 step 3; the build is free).
  - Take 2–3 Fivetran dbt packages (Apache-2.0) with the DuckDB data that Spider2-DBT ships (MIT).
  - It needs:
    - a **sqlglot-based fault injector** for arbitrary SQL, with operators for wrong join key, off-by-one filter, dropped coalesce, truncating cast, `count(distinct)` → `count`, reversed CASE branch and wrong grain;
    - faulty columns derived from clean and faulty builds, as now;
    - detectability and no-compile-error checks, as now;
    - a **held-out data seed made by an entity-disjoint split** of the source rows, keyed by a hash of the top entity id, so hard-coding still fails.
  - It is evaluation only, never training. Caveat: the packages are public and probably in pretraining data, but the planted faults are new.
- **R5. Positioning in README and REPORT:** a related-work section citing DataTrace, pipeline-triage-bench, Spider 2.0-DBT, ELT-Bench and ELT-Bench-Verified, with the differentiators above.
- **Deferred: porting a DataTrace slice.** Its code and data licence could not be verified, and its tasks grade localization rather than repair. Revisit if a licence appears.

### Order from here

1. R5 positioning, R3 equivalent-fix audit, R2 evidence diagnostics (all free).
2. R1 pre-baked image: local build and test (free), then push (ask).
3. Phase 4 Hub push and a 5-task hosted smoke test with gpt-6-luna (about $0.05–0.10; ask). It also checks that hosted runs can pull the image.
4. R4 real-project split (free to build; the model runs belong to Phase 5).
5. Phase 5 baselines, sized to whatever budget the owner adds. With 20b at about $0.05–0.10 a run, the brief's medium-tier run alone is $4–8.

## Settled with the owner (2026-12-11)
1. **Repo and Codespace.** Development Linux work uses the private repo `itsroshanharry/lineage-rl`
   and a Codespace on it.
2. **Runtime.** Agent and grading sandboxes use Prime sandboxes (the `prime` runtime). dbt and
   duckdb are installed during `setup`, while the network is still open, using the same pins.
   The setup time is measured in Phase 2.
3. **Commits.** Commits carry no co-author trailers.
