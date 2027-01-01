# References

Sources consulted while designing and building LineageRL, with what each one contributed. "Checked"
means the claim was read in the source itself. "Not verified" means it came from a summary or could
not be confirmed. Last updated 2026-12-12.

## Closest related work

**DataTrace: Benchmarking Data Agents for Evidence-Grounded Root-Cause Localization.**
T. S. T. Kwok, X. Lin, Y. Luo (UCLA; HKUST(GZ)). KDD 2027 Datasets and Benchmarks Track.
[arXiv 2611.18926](https://arxiv.org/abs/2611.18926) ·
[project page](https://hkustdial.github.io/datatrace/) ·
[code (anonymous review host)](https://anonymous.4open.science/r/datatrace)
- **What it is:** agents trace a symptom to its upstream root cause in DuckDB and dbt-style pipelines
  with injected faults, and cite the evidence they inspected. There are 83 runnable environments.
  The ranking metric, RC@1^g, counts an answer only if it is correct and the agent inspected at least
  half of the lineage path from symptom to fault (evidence recall ≥ 0.5). A repair check also exists
  (repaired outputs match the reference and tests pass), but it is not used for ranking.
- **Results (abstract, checked):** seven proprietary models average 48% root-cause accuracy, and on
  average 18% of their correct answers lack sufficient evidence. In-loop training raised accuracy from
  29.2% to 36.7%.
- **Not verified:** the full list of fault operators (the page says 7, the appendix 21), the
  per-model leaderboard values, and any licence for the code or data.
- **Use here:** the evidence-path diagnostics (evidence recall, grounded accuracy, unsupported-correct
  rate) are adapted from it. LineageRL differs in three ways: the headline metric is a fix at the
  source checked on held-out data, tasks are generated procedurally with settable difficulty, and some
  tasks are false alarms.

**pipeline-triage-bench.**
[github.com/linusdominic/pipeline-triage-bench](https://github.com/linusdominic/pipeline-triage-bench)
(MIT)
- **What it is:** 33 incidents on a simulated lender's DuckDB/dbt platform. Agents are scored on the
  decision (rerun, backfill, fix, escalate or leave alone), the root cause, the end state and restraint.
- **Use here:** its restraint scoring is close to LineageRL's false-alarm tasks.

## dbt and data-pipeline benchmarks

**Spider 2.0: Evaluating Language Models on Real-World Enterprise Text-to-SQL Workflows.**
[arXiv 2411.07763](https://arxiv.org/abs/2411.07763) ·
[github.com/xlang-ai/Spider2](https://github.com/xlang-ai/Spider2) (MIT)
- **What it is:** the Spider 2.0-DBT subset has 68 dbt build tasks on DuckDB, made from Fivetran dbt
  packages. The paper's count is 78; the released set is 68.
- **Use here:** a source of real dbt projects with DuckDB data for the planned `test_real` split. It
  is not a root-cause benchmark, so its scores are not comparable with LineageRL's.
- **Data:** `spider2-dbt/examples/<project>` holds dbt projects with their packages vendored. The
  source databases are `DBT_start_db.zip` (378 MB, 68 DuckDB files), downloaded with gdown from a
  Google Drive link in the
  [spider2-dbt README](https://github.com/xlang-ai/Spider2/tree/main/spider2-dbt). The repository is
  MIT ("Copyright (c) 2024 bird_sql"). No separate licence for the databases was found.
- **Where the data really comes from (checked 2026-12-15):** the source tables in the `shopify001` and
  `quickbooks001` databases are Fivetran's own integration-test seeds, with the same table names
  (`shopify_order_data`, `invoice_data`, ...) and the same rows as the CSVs in Fivetran's repos
  ([dbt_shopify_source seeds](https://github.com/fivetran/dbt_shopify_source/tree/main/integration_tests/seeds),
  [dbt_quickbooks_source seeds](https://github.com/fivetran/dbt_quickbooks_source/tree/main/integration_tests/seeds)),
  which are Apache-2.0. That settles redistribution: `test_real` ships them with the Apache-2.0 and MIT
  notices.

**ELT-Bench: An End-to-End Benchmark for Evaluating AI Agents on ELT Pipelines.**
[arXiv 2504.04808](https://arxiv.org/abs/2504.04808) ·
[github.com/uiuc-kang-lab/ELT-Bench](https://github.com/uiuc-kang-lab/ELT-Bench)
- **What it is:** 100 pipelines built with Airbyte, dbt and Snowflake. The best agent got 3.9% of the
  data models right in the transformation stage.

**ELT-Bench-Verified: Benchmark Quality Issues Underestimate AI Agent Capabilities.**
[arXiv 2603.29399](https://arxiv.org/html/2603.29399)
- **Finding:** 82.7% of the 81 failed transformation tasks they audited had at least one
  benchmark-attributable error. Most were evaluation scripts too strict about equivalent
  representations (booleans, float tolerance, NULLs, row order). Correcting them raised the
  transformation success rate from 22.66% to 32.51%.
- **Use here:** this motivates LineageRL's equivalent-fix audit: correct fixes written differently
  from the reference must still score 1.0.

## Real dbt projects (candidates for `test_real`)

- **Fivetran dbt packages** (all Apache-2.0):
  [dbt_salesforce](https://github.com/fivetran/dbt_salesforce),
  [dbt_stripe](https://github.com/fivetran/dbt_stripe),
  [dbt_shopify](https://github.com/fivetran/dbt_shopify),
  [dbt_quickbooks](https://github.com/fivetran/dbt_quickbooks). `test_real` uses Shopify and QuickBooks,
  through the Spider 2.0-DBT examples `shopify001` and `quickbooks001`.
- **[dbt-labs/jaffle-shop](https://github.com/dbt-labs/jaffle-shop):** GitHub reports no licence, so
  it is not used.

## Platform and tooling

- **verifiers** (v1 API, 0.5.1):
  [github.com/PrimeIntellect-ai/verifiers](https://github.com/PrimeIntellect-ai/verifiers). The
  taskset, isolated scoring, `vf-run` and `vf-validate`, and the `bash` and `rlm` harnesses.
- **[prime-rl](https://github.com/PrimeIntellect-ai/prime-rl):** pins verifiers at v0.5.1. Checked
  2026-12-11.
- **Prime Intellect docs:**
  - [Images](https://docs.primeintellect.ai/sandboxes/images.md): `prime images push`, private by
    default, referenced as `prime/<user>/<image>:<tag>`.
  - [Sandboxes overview](https://docs.primeintellect.ai/sandboxes/overview.md): pricing, including
    image storage at $0.10 per GiB per month.
  - [Checkpoints and forking](https://docs.primeintellect.ai/sandboxes/checkpoints.md).
  - [Network isolation](https://docs.primeintellect.ai/sandboxes/network-isolation.md): fully offline
    sandboxes.
  - [Harbor tasksets](https://docs.primeintellect.ai/verifiers/harbor.md): per-task `image` in task
    data.
  - [Runtimes](https://docs.primeintellect.ai/verifiers/runtimes.md).
  - [Hosted evaluations](https://docs.primeintellect.ai/tutorials-environments/hosted-evaluations.md).
  - [Hosted Training billing](https://docs.primeintellect.ai/hosted-training/billing.md): billed per
    GPU-hour from when the pods are ready, prorated to the second. `prime train models` showed an
    H100 at $4.79 per GPU-hour on 2026-12-13.
  - [Hosted RL](https://docs.primeintellect.ai/hosted-training/hosted-rl.md) and
    [models](https://docs.primeintellect.ai/hosted-training/models.md): `prime train` configs.
  - [FAQ](https://docs.primeintellect.ai/faq.md): on-demand GPU pods.
    - Credits are deducted every minute while a pod runs.
    - Pods are deleted when credits run out.
    - Spot instances can be up to 90% cheaper but can be interrupted.
  - **Not documented:** whether hosted evaluations can pull a private image.
- **[`primeintellect/tmax`](https://app.primeintellect.ai/dashboard/environments/primeintellect/tmax):**
  a Harbor taskset with prebuilt Prime images, an example of the pre-baked image practice. Its page
  did not render for our fetch, so not verified.
- **Pre-baked sandbox images for RL-scale rollouts:** the practice of building each task's image once
  ahead of time, described in the agentic-coding section of the GLM technical report. Taken from the
  owner's notes; not re-read for this project.
- **Build stack:** [dbt-core](https://github.com/dbt-labs/dbt-core) 1.12.8,
  [dbt-duckdb](https://github.com/duckdb/dbt-duckdb) 1.11.1, [DuckDB](https://duckdb.org) 2.0.1,
  [sqlglot](https://github.com/tobymao/sqlglot) 30.40.0 (lineage cross-check and in-sandbox lineage
  tools), and [uv](https://github.com/astral-sh/uv).

## Training on a free GPU

- **TRL** (Hugging Face): docs for GRPO with environments
  ([openenv / `environment_factory`](https://huggingface.co/docs/trl/main/en/openenv),
  [GRPO trainer](https://huggingface.co/docs/trl/main/en/grpo_trainer),
  [vLLM integration](https://huggingface.co/docs/trl/main/en/vllm_integration),
  [releases](https://github.com/huggingface/trl/releases); read 2026-12-15, latest release v1.20.0).
  Checked: `environment_factory` runs the agent's tools as Python methods inside the trainer process,
  and is marked experimental; colocated vLLM is the documented single-GPU mode; LoRA with colocated
  vLLM and environments together is not documented. Not used: our tools must run as separate locked-down
  users and be graded on a fresh copy, so `lineagerl/train/grpo.py` is a short runner of our own that
  reuses the local runner.
- **vLLM** 0.35.0 (`/v1/completions` with token ids and `return_token_ids`, `/tokenize`, LoRA adapters
  with `--enable-lora --lora-modules`) and **PEFT** 0.22.0 (LoRA). Versions are recorded in each run's
  output.
- **Google Colab CLI** (`google-colab-cli`): starts a free Tesla T4 session and runs commands on it
  over ssh; used for the Colab probe and the training runner's smoke test and unfinished run.

## Training on a rented GPU

- **Modal** ([GPUs](https://modal.com/docs/guide/gpu), [pricing](https://modal.com/pricing),
  [volumes](https://modal.com/docs/guide/volumes), [timeouts](https://modal.com/docs/guide/timeouts);
  read 2026-12-31; client 1.7.1). Checked: GPU strings `L40S` / `A100-80GB` / `H100`; L40S at
  $0.000553/s (about $1.99/h); function timeout up to 24 h; v2 volumes keep data across runs; the
  Starter plan's monthly credit, with a payment method needed for GPUs. Used by `cloud/modal_train.py`.
  Not documented: whether `useradd`, `setpriv` and `unshare -n` work in Modal's gVisor sandbox, so the
  launcher has a CPU-only `isolation_check` that must pass before the paid run.
- **vLLM** runtime LoRA updating (`VLLM_ALLOW_RUNTIME_LORA_UPDATING`, `/v1/load_lora_adapter`,
  `/v1/unload_lora_adapter`) and `--logprobs-mode processed_logprobs` (log-probs of the sampled tokens
  after temperature). Used for `--keep-server` and for the truncated importance-sampling weight
  `min(exp(logp_trainer - logp_vllm), 2)` that corrects for the sampler and trainer computing slightly
  different probabilities.
- **Prime Intellect** hosted RL and GPU sandboxes (docs and dashboard, read 2026-12-31): hosted RL is
  full-parameter on 2+ GPUs; a GPU sandbox is the fallback if Modal's sandbox blocks the isolation.
- **prime-rl on one GPU** ([README](https://github.com/PrimeIntellect-ai/prime-rl),
  [deployment](https://docs.primeintellect.ai/prime-rl/deployment),
  [overview](https://docs.primeintellect.ai/prime-rl/overview),
  [entrypoints](https://docs.primeintellect.ai/prime-rl/entrypoints); searched 2027-01-01). Apache 2.0;
  three parts (orchestrator, trainer, inference); a single-GPU run is possible by giving vLLM part of
  the memory (e.g. `--gpu-memory-utilization 0.5`), but the docs frame it as a debug setup and differ
  on the `rl` entrypoint's default GPU layout. Considered as the framework for any follow-up run.
- **prime-rl LoRA** ([advanced docs](https://docs.primeintellect.ai/prime-rl/advanced),
  [configuration](https://docs.primeintellect.ai/prime-rl/configuration),
  [verifiers training docs](https://docs.primeintellect.ai/verifiers/source/training); searched
  2027-01-01): LoRA is configured under `[trainer.model.experimental.lora]` (marked experimental;
  field names not yet confirmed). verifiers 0.5.1 runtimes are `subprocess`, `docker`, `prime` and
  `custom` (a `RuntimeBackend` subclass by import path), read from the installed package; there is
  no built-in Modal runtime.
- **prime-rl source** (`main` at `f1ac3fb`, cloned 2027-01-01): `pyproject.toml`, `uv.lock`,
  `docs/scaling.md` (single-node placement: `rl` defaults to 1 trainer GPU and 1 inference GPU),
  `dev/examples/reverse-text/rl.toml` (orchestrator source shape).
- **[Modal: using CUDA](https://modal.com/docs/guide/cuda)** (searched 2027-01-01): host driver 580.95.05,
  CUDA Driver API 13.0.

## Training design: task sampling, zero-signal groups, tools vs training

Searched 2026-12-31 to place the Modal run's choices against standard practice.
- **DAPO** ([arXiv 2503.14476](https://arxiv.org/pdf/2503.14476)) and the
  [NeMo RL DAPO guide](https://docs.nvidia.com/nemo/rl/nightly/guides/dapo.html). In GRPO a group whose
  rewards are all equal has zero advantage and no gradient. DAPO's "dynamic sampling" over-samples and
  keeps only groups with 0 < correct < G. This is the problem behind 50 of 80 groups giving nothing in
  steps 0–19. Not used yet.
- **Comparative analysis of PPO, GRPO and DAPO** ([arXiv 2512.07611](https://arxiv.org/pdf/2512.07611)):
  dynamic sampling can raise the surrogate objective without raising task accuracy, and adds compute.
- **Reasoning Gym** ([arXiv 2505.24760](https://arxiv.org/abs/2505.24760), NeurIPS 2025): procedurally
  generated RLVR environments with unlimited instances and adjustable difficulty. The same design as
  LineageRL's `train` split, where every step draws new tasks.
- **Procgen** ([arXiv 1912.01588](https://arxiv.org/pdf/1912.01588),
  [OpenAI blog](https://openai.com/index/procgen-benchmark/)): agents strongly overfit small sets of
  training levels; generalizing to new levels needs roughly 500–10,000 levels. Why `train` never
  repeats a task.
- **TRL GRPO trainer** ([docs](https://huggingface.co/docs/trl/main/en/grpo_trainer)): each step samples
  a batch of prompts and generates `num_generations` completions per prompt (default 8). This is the
  standard shape that our tasks × group follows.
- **Scaffold vs training:**
  - [LEGO-RL](https://arxiv.org/pdf/2608.17393): RL gains measured under one agent harness need not
    survive another.
  - [Nemotron-Cascade 2](https://arxiv.org/pdf/2603.19220) and [SWE-Gym](https://arxiv.org/pdf/2412.21139v2):
    gains that transfer across scaffolds.
  - [Kimi-Dev](https://arxiv.org/html/2509.23045v3): skills trained in one workflow as a prior for agents.
  - Together: evidence is mixed, so a LineageRL claim about tools vs training needs its own 2 × 2 test
    (tools × base/trained).

## Presentation

- **FrontierCUA** (Collinear AI; [frontiercua.collinear.ai](https://frontiercua.collinear.ai/) and its
  [sample task](https://frontiercua.collinear.ai/sample-task/), read 2026-12-31). The model for the
  README's layout: a one-line pitch, one worked sample task (setup, the request, what makes it hard,
  what a model did), and a results table, with methodology kept elsewhere.

## The owner's earlier work

- **pycode-env:** `itsroshanharry/pycode-env` on the Prime Hub ·
  [github.com/itsroshanharry/pycode-rl](https://github.com/itsroshanharry/pycode-rl). LineageRL takes
  its grading and audit design from it: file-mode grading in a fresh sandbox, a solver marker,
  infrastructure faults that raise rather than score 0, a reward-hacking audit, and its reporting style.
- **tracr / LineageRL feasibility probe:** the earlier `tracr-lineagerl-probe` repository. It contributed
  the starting generator and grader, the baseline numbers for gpt-oss-20b and gpt-6-luna, and the
  lessons behind grader v2 (also hash the root-cause model's table; derive the faulty-column key from
  data).
