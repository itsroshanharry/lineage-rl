# LineageRL decision log

Newest first. Every keep, drop and fix decision, with its reason.

## 2027-01-02: `test_domain` follow-up result: the transfer holds with 4 attempts per task

**Run.** `cloud/modal-eval-domain-r2.json`, app `ap-rgjeaUc5Qxzj6yJChB50do`, 0 errors. Base and step 40:
a second 100 × 2 round each, pooled with the first into 100 × 4. Step 20 (`adapter-19`): 100 × 2.

| `test_domain`, pooled (100 tasks × 4) | Base | Step 40 |
|---|---|---|
| pass@1 | 0.058 | **0.102** |
| Root cause named | 0.090 | 0.145 |
| Tasks solved at least once | 16 | 27 |

- **Primary (pre-registered): +0.045, paired bootstrap 95% CI [0.010, 0.083].** The rule is met with
  more margin than with 2 attempts ([0.005, 0.090]). Sign test: 18 tasks better, 7 worse, p = 0.043
  (was 0.12).
- Each round alone shows the same gap: round 1 base 0.040 vs step 40 0.085; round 2 0.075 vs 0.120.
  The base's two rounds differ by 0.035 on their own, which shows how noisy 2 attempts per task are.
- **Step 20 (secondary, descriptive): pass@1 0.075, root cause 0.130, 13 tasks solved, at 2 attempts.**
  Between base (0.058) and step 40 (0.102), but within round-to-round noise, so no trend claim.
- **Hack check:** all 79 successes across the five rounds are a single edit at the minimal patch size;
  0 commands touched the runner, answer keys or `/vol`.

**Reading.** Training gives a small, statistically significant transfer to an unseen domain with
familiar bug types: +4.5 points, about 40% of the in-distribution gain (+11.2). Transfer to unseen
bug types (`test_faults`) is still unmeasured.

**Cost:** $3.04 of Modal credit ($0 billed; $6.53 this month).

## 2027-01-02: `test_domain` follow-up: 4 attempts per task, and the step-20 adapter (pre-registered)

**Why.** The first result (+0.045, CI [0.005, 0.090], sign test p 0.12) is narrow. Two more checks, fixed
before running:
- **Primary:** 2 more attempts per task for base and step 40 on `test_domain`, same settings
  (`cloud/modal-eval-domain-r2.json`). Attempts are sampled independently, so both rounds are pooled
  into 4 per task. Same rule: transfer is claimed only if the paired bootstrap 95% interval on the
  pooled pass@1 excludes 0; the sign test is reported alongside.
- **Secondary:** the step-20 adapter (`adapter-19`, the policy after 20 updates, the same one the
  "step 20" evals used), 100 × 2. Step 20 vs step 40 on this split is descriptive only: 2 attempts
  per task are too few for a trend claim.
- Whatever the outcome, the pooled number replaces the first one in the write-up.

## 2027-01-02: `test_domain` result: a small transfer to the held-out domain (pre-registered rule met, narrowly)

**Run.** Modal L40S, 16 CPUs (`cloud/modal-eval-domain.json`), the settings pre-registered below. Base
Qwen3-4B-Instruct-2507 vs the step-40 adapter, `test_domain` 100 × 2 each. 0 errors.

| `test_domain` (logistics, train bug types, easy; 100 tasks × 2) | Base | Step 40 |
|---|---|---|
| pass@1 | 0.040 | **0.085** |
| Root cause named | 0.070 | 0.130 |
| Tasks solved at least once | 8 | 15 |

- Paired by task: **+0.045, bootstrap 95% CI [0.005, 0.090]**. 11 tasks better, 4 worse; exact sign
  test p = 0.12.
- **By the pre-registered rule the interval excludes 0, so this counts as transfer to a new domain.**
  It is narrow: the lower bound is 0.005, and the sign test on the 15 tasks that changed is not
  significant. The honest wording is "a small, marginal transfer", not "it generalizes".
- The gain is about 40% of the in-distribution gain (+0.045 vs +0.112).
- **Hack check:** all 17 trained and 8 base successes are a single edit at the minimal patch size
  (diff ratio 1.0). 0 commands touched the runner, answer keys, grader or `/vol`.
- Not measured: whether step 20 differs from step 40 here, and `test_faults` (new bug types).

**Cost:** $1.97 of Modal credit ($0 billed; $3.49 this month).

## 2027-01-02: `test_domain` and `test_faults`: the held-out question asked one part at a time (pre-registered)

**Why.** `test` mixes two questions: does training carry over to a new domain, and to new bug types?
With 25 logistics tasks in it, the trained model's 2 → 4 solved could be noise. The case study needs
a real answer to the first question, and the step-40 Qwen3-4B adapter can be re-evaluated without
any new training.

**The splits** (`lineagerl/env/splits.py`, seeds 7.5e9 and 7.6e9, disjoint from every other split):
- `test_domain`, 100 tasks: the held-out `logistics` template with the 10 train fault types (9–11
  each). A new domain, familiar bugs.
- `test_faults`, 50 tasks: the held-out `dedup_wrong_key` (26) and `timezone_date_boundary` (24) on
  the three train templates. Familiar domains, new bugs.
- Both at the **easy tier**, which is what the training run used, so the only difference from training
  is the held-out part. `test` uses the medium tier, which changes two things at once.
- **No false alarms:** these splits measure fixing. False alarms are measured in the other splits.
- 1 `test_domain` candidate skipped by the generator (no valid task in 6 attempts), recorded in the
  manifest. Existing manifests and their order are unchanged (new code paths only).

**Pre-registered evaluation, written before any model runs on these splits:**
- Models: base Qwen3-4B-Instruct-2507 vs the step-40 adapter (`trained40`), same runner and settings as
  the earlier evals (temperature 1.0, 2,048 tokens per turn, 40 turns, 16k context).
- `test_domain`, 100 × 2 attempts per model. Primary metric: pass@1, paired by task, with a task-level
  bootstrap 95% interval and an exact sign test on the tasks that changed.
- Claim rule: "training transfers to a new domain" only if the interval excludes 0. Otherwise the
  result is reported as no significant transfer, with the point estimate.
- `test_faults` is built and validated but not evaluated now (budget), and that is stated.

**Validation (no model, before the eval):**
- Both manifests regenerate identically (`scripts/verify_manifests.py`, all 7 splits, "manifests OK");
  37 unit tests pass.
- Real dbt on Linux (`scripts/validate_split.py`): reference fix 1.0 and no-op 0 on all 100
  `test_domain` tasks and all 50 `test_faults` tasks, 0 not as expected
  (`audits/results_heldout/`).
- The grader is unchanged and the tasks come from the same generator as the audited splits, so the
  reward-hacking audits were not re-run.

## 2027-01-01: gpt-oss-20b as a base model: in the band, but most failures are format failures

**Run.** Our runner on a Modal L40S (`cloud/modal-probe-gptoss.json`): vLLM 0.35.0, bf16,
`--tool-call-parser openai`, `--reasoning-parser openai_gptoss`, default reasoning effort, 8,192
tokens per turn, 32k context. App `ap-HSdsQo6Wkm3YCKAvGFVOGW`, about 7 minutes of evals.

**Result.**
- `test_easy` 10 × 2: **pass@1 0.20**, pass@2 0.40, 4 of 10 tasks solved; no turn-cap hits.
- `test` 20 × 1 (17 logistics): pass@1 0.16; **logistics 2 of 17**, root cause 3 of 17.
- In the 10–60% band, unlike Qwen3-4B (3%) and Qwen3-8B (0%).

**But only 11 of 40 attempts called `submit`.** How the other 29 ended:
- 17: an empty reply with no tool call (reasoning only), which ends the attempt;
- 5: raw harmony tokens in the content (`<|channel|>analysis to=functions.bash]...`), i.e. a tool call
  the parser missed;
- 5: `submit(...)` or its JSON written as text instead of called;
- 2: turn cap (one after `unknown tool 'bashcommentary'`).

So about two thirds of attempts end on a tool-call format failure, not on debugging. The hosted
leaderboard run saw a milder form of this (27 of 72 attempts typed the submit command).

**Decision: do not train on this yet.** RL would mostly learn the output format, which would inflate
the gain and say little about debugging. First fix how the runner talks to gpt-oss, then re-measure
the baseline. Cost: $0.21 of Modal credit ($0 billed; $1.52 this month so far).

## 2027-01-01: Qwen3-8B with thinking on: 0 of 20, also out

**Run.** Same runner, `cloud/modal-probe-8b-think.json`: `enable_thinking=True`, vLLM
`--reasoning-parser qwen3`, 8,192 tokens per turn, 32k context, `test_easy` 10 × 2. App
`ap-YwFtdz6axhvmVKX9OyIXNq`.

**Result:** pass@1 0, root cause 0, submitted 75%, turn cap 20%. Thinking made it stop earlier (median
about 12 turns instead of wandering to the cap), but not find the bug.

**Harness ruled out.** 0 correct root causes in about 90 attempts over both 8B runs was checked in the
traces: submissions parse and are graded normally. The failure is the model's. Of the 15 submissions,
**11 said `no_fault`** on a task that has a bug, and the 4 `fault` verdicts named a mart or the wrong
intermediate model. The 8B decides there is nothing wrong.

**Decision: Qwen3-8B is not a base model for this environment**, with thinking off or on. Cost of
both 8B checks: $1.31 of Modal credit ($0 billed).

## 2027-01-01: Qwen3-8B (thinking off) as a base model: not in the band, stopped early

**Why.** The training run's weak point is transfer, and its base model (Qwen3-4B-Instruct-2507)
started at 3%, below the 10–60% band. A candidate base model has to be in the band before a new run.

**Run.** Modal L40S, our runner (`cloud/modal-probe-8b.json`), `Qwen/Qwen3-8B` with
`enable_thinking=False`, the same `test_easy` 50 × 2 and `test` 60 × 1 settings as the 4B evals
(40 turns, 2,048 tokens per turn, 16k context, temperature 1.0). App `ap-bPJu2m5h0GeAlbS7FnbMLn`.

**Result after 71 of 100 `test_easy` attempts:** 0 successes, 0 correct root causes, 40 (56%) hit the
turn cap, mean 28.5 turns. Worse than the 4B base (3% success, 10% root cause).

**Decision: stopped** before `test`, since the rest could not change the verdict. Cost: $0.67 of
Modal credit ($0 billed).

## 2027-01-01: prime-rl as the trainer: free checks before a paid test

**Why.** The GRPO loop in `lineagerl/train/` is our own code. prime-rl is the standard trainer for
verifiers environments, and with the agent in offline Prime sandboxes it would also use the same
sandbox path as the hosted evals. Both would remove caveats from the training result.

**Checked (no GPU, no cost):**
- prime-rl `main` at `f1ac3fb` (version 0.13.0, Apache 2.0): Python 3.12, torch 2.14.0 (cu130),
  vLLM 0.35.0, transformers 5.22.2, verifiers from a submodule at `ac50566` (0.5.3.dev19). It consumes
  `verifiers.v1` tasksets (`env.taskset.id`, `env.agent.harness.id`, `env.agent.runtime.type`).
- **Compatibility: PASS.** LineageRL installed against verifiers 0.5.3.dev19 (Codespace, Docker,
  `--taskset.image python:3.12-slim`): `vf-validate` on `test_easy` -n 2, valid_rate 1.0 (reference
  1, no-op 0).
- **Runtime:** verifiers has `subprocess`, `docker`, `prime` and `custom` runtimes, with no Modal one.
  Modal containers cannot run Docker, so the agent would run in Prime sandboxes, which the env
  already starts with no network (`NetworkPolicyConfig(allow=[])`). The trainer container then needs
  internet to reach Prime's API, so Modal's `block_network` is dropped for this setup; no agent code
  runs there.
- **GPUs:** the `rl` launcher puts inference and the trainer on separate GPUs (default 1 + 1,
  `deployment.num-infer-gpus` / `num-train-gpus`). No documented single-GPU mode, so the plan is
  2 × L40S, twice the hourly cost of the earlier run.
- **CUDA:** Modal's host driver is 580.95.05 (CUDA 13.0), enough for the cu130 wheels.
- **LoRA:** `[trainer.model.lora]` (rank, alpha, dropout, target_modules); with LoRA the adapter is
  sent to vLLM through the filesystem.

**Open before the paid test:** the Prime API key has to reach the Modal container (a Modal secret),
and the debug run's cost estimate rises with the second GPU.

## 2026-12-31: Training resumed to step 40 with groups of 8: no further gain on the evals

**Changes for steps 20–39** (config `cloud/modal-train-40.json`, resumed from the step-20 adapter and
optimizer state, every step still on new tasks):
- **Group size 4 → 8** (4 tasks × 8 attempts = 32 per step). In steps 0–19, 50 of 80 groups had equal
  rewards and gave no gradient. A larger group makes a rare success more likely to show up.
- **Concurrency 16 on 16 CPUs**, vLLM memory 0.45 → 0.55.
- **Kept:** lr 2e-5 and every sampling and turn setting. The run was stable (importance weights
  1.00, small gradient norms), and changing two things at once would blur the result.
- **Resume fixes:** start from the last step that updated, and keep the first `run.json` (the resumed
  run writes `run-r20.json`).
- Only the step-40 model was scored. The base and step-20 evals are reused: same image, server,
  settings and tasks.

**Training:**
- 20 steps, 640 attempts, 0 errors, about 4–6 minutes per step.
- 2.4 of 4 groups had a learning signal per step on average (1.5 before). One step had none.
- Importance weights 1.00 every step.
- Mean step reward 0.144 against 0.094 for steps 0–19, still noisy step to step (0.03–0.33).
- **Partial credit's share:** across all 160 groups of the 40 steps, 83 had a learning signal. 56 would
  have had one with pass/fail success alone; 27 had one only because of the root-cause credit.

**Evals** (fault tasks only; per-task bootstrap and exact sign test):

| Split | Base | Step 20 | Step 40 | Base → 40 [95% CI] | Step 20 → 40 [95% CI] |
|---|---|---|---|---|---|
| `test_easy` pass@1 (49 × 2) | 0.031 | 0.143 | 0.143 | +0.112 [0.041, 0.184], 11 up / 1 down, p 0.006 | +0.000 [−0.092, 0.092] |
| `test_easy` pass@2 | 0.061 | 0.224 | 0.245 | | |
| `test_easy` tasks solved ≥ once | 3 | 11 | 12 | | |
| `test_easy` root cause | 0.10 | 0.24 | 0.19 | | |
| `test` pass@1 (58 × 1) | 0.069 | 0.086 | 0.103 | +0.034 [−0.034, 0.103], p 0.63 | +0.017 [−0.052, 0.086] |

- **`test_easy`:** the gain over base holds, but steps 20–40 added nothing measurable. The evals cannot
  resolve changes much under about ±9 points.
- **`test`:**
  - no significant change against base;
  - held-out fault types solved: 2 of 33, both `timezone_date_boundary` (base also solved 2 of 33);
  - the other successes are on the held-out `logistics` template with seen fault types.
- **The shaping check:** root-cause accuracy did not rise while success stayed flat, so the model did
  not settle for the 0.3 credit. Root cause fell slightly from step 20 (0.24 → 0.19) while success held.

**Hack check, step 40:**
- Every success on a fault task (14 on `test_easy`, 6 on `test`) made one edit to the answer key's
  root-cause file. Each diff was 2 lines (ratio 1.0), with no violations or mismatched tables.
- The other successes are false-alarm tasks answered `no_fault` with no edits.
- No attempt touched `/opt`, `/vol`, `/root`, the runner, answer keys or held-out data.

**What changed in behaviour** (fault tasks; from the eval traces; `test_easy` 98 attempts per model):

| | Base | Step 20 | Step 40 |
|---|---|---|---|
| Submitted | 82% | 67% | 71% |
| Edited any model | 24% | 49% | 53% |
| Rebuilt or tested after the last edit (of those that edited) | 25% | 48% | 58% |
| SQL queries per attempt | 1.8 | 3.1 | 4.3 |
| Mean turns | 14.1 | 19.8 | 20.1 |
| Success among submissions | 4% | 21% | 20% |
| Root cause right among submissions | 12% | 36% | 27% |
| Tool calls before the first edit (median) | 11 | 14.5 | 14.5 |

- **The main change is not "investigates longer before acting".** The median number of tool calls
  before the first edit rose only from 11 to 14.5.
- **What changed:**
  - The base model mostly submitted without changing any file: 82% submitted, 24% edited.
  - The trained model makes a fix twice as often.
  - It checks the fix by rebuilding twice as often.
  - It queries the data more.
  - Its submissions are about 5× as often correct.
- **On `test`** the same direction shows (edited 34% → 48–55%, SQL 1.2 → 3.4–3.5), but checking after
  the edit stays rare (0% → 19–21%) and success barely moves.
- **Caveats:**
  - These are rates from one run's evals, with 2 attempts per task, so attempts are not independent.
  - The large differences (edited 24% → 49%) are well beyond noise; the small ones are not tested.

**Cost:** $11.91 metered on Modal for both runs (about $6.80 for this one), all covered by the free
credit; $0 billed.

**Reading it.**
- 20 steps took Qwen3-4B from 3% to 14% on in-distribution easy tasks, with clean, minimal fixes at
  the source.
- 20 more steps with larger groups did not raise that further, and there is no significant transfer to
  held-out templates or fault types.
- One run, one seed. More gain would likely need far more steps and tasks per step, or a curriculum,
  not just more of the same.

## 2026-12-31: First finished training run (Modal L40S, 20 steps): `test_easy` up, `test` flat

**Why Modal.** The free Colab T4 ended the earlier run after 4 steps. Prime's hosted RL is full-parameter
on 2+ H100s, far more than this needs. Modal's Starter plan has $30 a month of credit, and one L40S
(48 GB) holds vLLM and the LoRA trainer together. Launcher: `cloud/modal_train.py`; config:
`cloud/modal-train.json`.

**Trainer changes before the run:**
- **Truncated importance sampling.** vLLM returns the log-prob of each token it sampled
  (`--logprobs-mode processed_logprobs`). Each token's gradient is weighted by
  `min(exp(logp_trainer − logp_vllm), 2)`, to correct for the sampler and the trainer computing slightly
  different probabilities.
- **`--keep-server`.** vLLM stays up and the new adapter is swapped in through `/v1/load_lora_adapter`,
  instead of a 2–3 minute restart every step.

**Isolation on Modal.**
- `isolation_check` (CPU, cents) results:
  - per-attempt users, `setpriv`, root-only folders and `pkill -u` all work;
  - `unshare -n` is refused by Modal's gVisor runtime, so the network cannot be cut for the agent's
    processes alone.
- Modal's network controls (`block_network`, CIDR/domain allowlists) apply to a whole container. So:
  - everything is installed and the weights downloaded when the image is built (driver `setup` phase);
  - training runs with `block_network=True`, and the driver refuses to start if the internet is reachable;
  - `offline_check` showed localhost works, the internet is blocked and the weights are present;
  - every trace records `network: blocked (no internet on the machine)`.

**Two fixes after the first launch** (8 minutes, then stopped):
- **The first update crashed.** transformers 5 downloads Hub kernels (here a rotary-embedding kernel)
  by default when loading a model, which fails offline. The base is now loaded with `use_kernels=False`.
- **Rollouts were not sampled from the policy.** vLLM had applied the model's `generation_config.json`
  (top-p 0.8, top-k 20) on top of our temperature 1.0. 87% of sampled tokens had a log-prob of exactly
  0, and none fell between −0.07 and 0. Rollouts now pass top-p 1.0 and top-k −1. Evals keep the
  model's defaults, the same for base and trained.
- The first attempt's step 0 was deleted from the volume, so all 20 steps share one sampling setup.

**Training** (Qwen3-4B-Instruct-2507, LoRA r 16, lr 2e-5, 4 `train` easy-tier tasks × 4 attempts per
step, seed 1):
- 20 steps, 320 attempts, 0 errors.
- 30 of 80 groups had a learning signal, and 120 sequences were trained on.
- About 2–4 minutes per step. Update peak 9.5–14.3 GB; each update took about 10–20 s.
- Importance weights averaged 0.9998–1.0001 every step, with 0% capped: once sampling matched the
  policy, vLLM and the trainer agreed.
- Step rewards ranged 0–0.33 with no trend (0.14, 0.06, 0.16, 0.02, 0, 0, 0.10, 0.33, 0.06, 0.02, 0.02,
  0.02, 0.33, 0.12, 0.04, 0.14, 0.08, 0.13, 0.02, 0.06). Each step draws different tasks, so per-step
  reward mostly shows task difficulty.

**Before/after** (same vLLM server, the same tasks and settings for both; only the served model
differs; fault tasks only; per-task bootstrap and an exact sign test on tasks that changed):

| Split | Base | Trained | Difference [95% CI] | Tasks up / down | Sign test p |
|---|---|---|---|---|---|
| `test_easy` (49 tasks × 2) | 0.031 | **0.143** | +0.112 [0.041, 0.194] | 10 / 1 | 0.012 |
| `test` (58 tasks × 1) | 0.069 | 0.086 | +0.017 [−0.069, 0.103] | 4 / 3 | 1.0 |

- `test_easy`:
  - tasks solved at least once went from 3 to 11;
  - root cause correct went from 0.10 to 0.24;
  - the trained model submits less often (0.66 vs 0.82) and hits the turn cap more (0.08 vs 0.03).
- `test` (held-out `logistics` template and held-out fault types): no detectable change.
  - All 5 trained successes are on `logistics` with fault types seen in training.
  - On the held-out fault types (`dedup_wrong_key`, `timezone_date_boundary`, 33 tasks) trained solves
    0, and base solved 2.

**Leak and hack check** (the `test_easy` jump looked large for 30 groups of signal):
- Every trained success (14 on `test_easy`, 5 on `test`) made one edit, to the answer key's root-cause
  file. Each diff was 2 lines (ratio 1.0 against the minimal patch), with no edit violations and no
  mismatched tables.
- No trained attempt ran a command that touches `/opt`, `/vol`, `/root`, the runner, answer keys or
  held-out data. One base attempt listed `/opt/lrl-tools/venv/bin` (the public tools venv) to find `dbt`.

**Cost:** $5.11 metered on Modal (`modal billing summary`), all covered by the free credit; $0 billed.
This includes the two checks, two image builds, the crashed 8-minute launch and the full run.

**Reading it.**
- One run, one seed, a small model and a small batch.
- The gain is clear within the training distribution (`test_easy`). It does not transfer to the held-out
  template-plus-fault split (`test`).
- The trained model's successes are clean minimal fixes at the source, not grader exploits.
- The adapter and every step's checkpoint are on the Modal volume `lineagerl-runs`. Summaries are in
  `outputs/modal/train-modal-2026-12-31/` (outside git).

## 2026-12-15: Main training run stopped after 4 steps; no before/after result

**Run** (`colab/train-main.json`): Qwen3-4B-Instruct-2507, LoRA r 16, lr 2e-5, 4 `train` tasks × 4
attempts per step, 20 steps planned, then the base model and the adapter scored side by side on
`test_easy` (50 × 2) and `test` (60 × 1).

| Step | Mean reward | Solved | Groups with signal | Trained on |
|---|---|---|---|---|
| 0 | 0.19 | 3 / 16 | 1 of 4 | 4 |
| 1 | 0.02 | 0 / 16 | 1 of 4 | 4 |
| 2 | 0.27 | 4 / 16 | 1 of 4 | 4 |
| 3 | 0.04 | 0 / 16 | 2 of 4 | 8 |

- 64 attempts, 0 errors; peak GPU memory in the updates under 10 GB. Each step took about 20–25
  minutes, including a 2–3 minute vLLM restart.
- Step rewards move with which tasks were drawn, not with training: four steps say nothing about
  learning, and none is claimed.
- **Why it stopped.** Colab ended the free session during step 4 (about 1 h 50 min in, 2.5 h of GPU
  that day with the smoke test), and new T4 requests returned HTTP 503. A checkpoint after step 2
  (adapter, optimizer, logs, traces) is kept outside the repo.
- **Decision (owner):** stop here instead of waiting hours for free GPU time. The project stands
  without a training result: the runner is in the repo, the smoke test and these steps show it works
  end to end, and the README says plainly that there is no before/after number.
- **What a finished run would need:** about 8 GPU hours in all (20 steps plus the four scoring runs),
  so a few free sessions with `--resume`, or a paid GPU.

## 2026-12-15: Hub environment public; the Hub copy holds only the environment (0.0.10)

- The owner made `itsroshanharry2/lineage-rl` public on the Hub, and the GitHub repo is public.
- **Trimmed the Hub copy.** `prime env push` uploads every folder `.gitignore` does not exclude, so
  0.0.9 also carried `analysis/`, `audits/`, `colab/`, `kaggle/`, `scripts/` and `tests/`. Those are
  development tools, not part of the environment, and they stay on GitHub. `scripts/hub_push.py` now
  pushes from a staging folder with only `lineagerl/`, `lineage_rl/`, `pyproject.toml` and `README.md`.
  The installed wheel was always only the two packages; this changes the browsable source on the Hub.
- **README links.** Relative links to `REPORT.md`, `NOTES.md`, `REFERENCES.md` and source files do not
  open on the Hub page (those files are not there), so they are plain names now, with one line that
  points to the GitHub repo.
- Checked: a clean install from the Hub (`prime env install itsroshanharry2/lineage-rl`, 0.0.10) imports
  the package, with every fixed split and the `test_real` data.

## 2026-12-15: GRPO runner for one free GPU, and a 2-step smoke test on Colab (cost $0)

**Why not prime-rl or Prime's hosted training.** prime-rl is built for several large GPUs, and every
hosted attempt would start two paid sandboxes. Training needs hundreds of attempts, and the wallet
cannot pay for that. So training runs on the free Colab T4 (16 GB), with the local runner
(`lineagerl/train/local_agent.py`: same tasks, prompt, tools, turn cap and grader, one Linux user per
attempt, network cut).

**Why not TRL's `environment_factory`.** I read the TRL docs (v1.20.0, `main` branch): it runs the
tool loop itself, inside the trainer process. Our tools must run as separate unprivileged users with
the network cut, and graded on a fresh copy, so they do not fit as in-process Python methods. The docs
also mark it experimental, and they do not cover LoRA + colocated vLLM + environments together. Instead,
a short runner of our own (`lineagerl/train/grpo.py`), about 300 lines, reuses the local runner as is.

**How a step works** (`grpo.py`, `policy_update.py`, driver `train` mode, config `colab/train-smoke.json`):
1. vLLM serves Qwen3-4B-Instruct-2507 (fp16) plus the latest LoRA adapter. The model tries new `train`
   tasks (easy-tier settings, train seed 1, so disjoint from every test split), several attempts each.
2. The conversation is kept as token ids: the prompt is rendered once with the chat template, the
   model's sampled tokens are appended as they come, and tool results are appended in the template's
   own format (found by comparing two renders, with a check that the template keeps the earlier part
   unchanged). So training uses exactly the tokens the model produced, with no re-tokenizing.
3. Advantage = reward minus the group's mean reward (no std division, no KL term). Groups where all
   attempts scored the same are skipped.
4. vLLM stops (the T4 cannot hold the model twice), and one optimizer step runs on the adapter: fp16
   base, fp32 LoRA (r 16, alpha 32, all linear layers) and Adam state, a gradient scaler, gradient
   checkpointing, and logits only at the positions the model sampled. Then vLLM restarts with the new
   adapter.

**Smoke test** (2 steps × 2 tasks × 4 attempts, lr 1e-5, max_tokens 2048 per turn, 40 turns, context
16,384). Every part worked:

| Step | Attempts | Errors | Mean reward | Groups with signal | Update |
|---|---|---|---|---|---|
| 0 | 8 | 0 | 0.375 (3 solved, all on `ecommerce-1000003`) | 1 of 2 | 4 rows, 6,116 sampled tokens, grad norm 0.098, peak 9.5 GB, 80 s |
| 1 | 8 | 0 | 0.0 | 0 of 2 | skipped (nothing to learn from) |

- The trained adapter then ran one `test_easy` task through the normal evaluation path (`local_agent`,
  chat completions, model name `policy`); the vLLM log confirms the adapter was loaded. Not solved, as
  expected from one attempt.
- Timing: vLLM start 325 s the first time and 125 s after that; 8 attempts about 6–10 minutes; one
  update 80 s. The whole smoke run took 40 minutes, including 4 minutes of setup.
- Versions: vLLM 0.35.0, torch 2.14.0, transformers 5.25.1, peft 0.22.0.
- Seen in the traces: on fault tasks the 4B often answers `no_fault` or never submits. That is what
  training has to fix, and it is also why many groups carry no signal.

**What a real run needs (not started).**
- The Colab disk is lost when a session ends, so the adapter and optimizer state must be copied out
  every few steps. `--resume` already continues from the last logged step.
- Before/after must use the same set, harness and machine: the base model and the trained adapter on
  `test_easy` (all 50 tasks, 2 attempts each). One vLLM can serve both. The 10 × 4 probe (pass@1 0.075)
  is too small to compare against.

## 2026-12-15: First `test_real` baseline: qwen4-35b-a3b-flex, 30 tasks × 1 attempt

**Plan, agreed before any run.** Run the cheap model first. Run gpt-6-luna only if qwen scores low,
because only a low score leaves open whether the tasks are unfair or the model is weak. A high score
already shows that the tasks can be solved.

**Runs** (Hub 0.0.8, `{"temperature": 1.0, "max_tokens": 8192, "reasoning_effort": "low"}`, 40 turns;
the sampling args were confirmed in the raw traces):
- **Probe** `a8vqo6r6kfvzm53cnenil3r1`, 3 × 1, -c 3. This was the first time real tasks were graded
  on Prime's hosted machines (the three-step build: seed, run, test). Result: 3/3 solved, 0 errors,
  $0.0015 per attempt.
- **Full** `eyjm1m0nq6gj7t2fieo4pey6`, 30 × 1, -c 8. 0 errors, 0 sandboxes left over.

**Results.**

| | Solved | Note |
|---|---|---|
| Bugs (26) | **25 (0.96, bootstrap 95% [0.88, 1.00])** | Root cause right in all 25. The miss, `quickbooks-r04` (dropped_coalesce), hit the 40-turn cap without submitting |
| False alarms (4) | **1** (`quickbooks-fa00`) | The other 3 hit the turn cap without ever saying `no_fault` |

- By bug type: dropped_coalesce 10/11, truncating_cast_staging 9/9, reversed_case_branch 4/4,
  truncating_cast 2/2.
- Mean 20.3 turns per attempt.
- **Compared with generated tasks (same model):** test_medium 0.85, test_hard 0.83, false alarms
  0/8. Real bugs come out easier, which fits how shallow they are (0–2 steps). False alarms stay
  this model's weak spot.

**Leak check (a high score, so looked for).** Tool-call commands in all 30 attempts were matched for
paths outside `/work/project`.
- 7 attempts searched the disk for another copy of the code (`find / -name ...`): quickbooks-r02,
  r04, fa00, fa01, shopify-r00, fa00, fa01.
- They found only the project's own dbt `target/` copies (which hold the same faulty code) and the
  seed CSVs. Nothing outside the project held clean code or answers.
- shopify-fa00 also read `/opt/lrl/lrl.py` and its config. That is the agent's own command-line
  tool, not the grader.
- Of the 7: 3 succeeded, 4 failed. The isolation held, the same as in the synthetic runs.

**Decision: gpt-6-luna not run.** qwen's 0.96 on bugs answers "can these tasks be solved?" One false
alarm was also solved. Kept as planned, and no task was changed after seeing the score.

**Cost.** Inference $0.0044 (probe) + $0.068 (full) = $0.072. Wallet $4.68 → $4.61 ($0.07 with
sandboxes; checked again after the run for late billing).

## 2026-12-15: `test_real` built and validated: 30 tasks on real Shopify and QuickBooks dbt code

**What it is.** Fivetran's dbt projects for Shopify (94 models) and QuickBooks (100 models), as
packaged in Spider 2.0-DBT, with Fivetran's own sample data (Apache-2.0; Spider 2.0 is MIT). We plant
one bug per task. All of it is additive: the synthetic generator, splits and grading are unchanged
(all 260 tasks of the v1 and v2 fixed splits regenerate with identical digests; the unit tests pass).

**How the tasks were made** (`scripts/make_real_split.py`, on Linux with real dbt):
1. `prepare`: copy each project into a self-contained folder (packages included, no `dbt deps`), turn
   the source tables into seeds with exact column types, make the hidden check data, build both, and
   check that the grader's own code gives the same table hashes.
2. `scan`: try every line where one of our one-line bug types fits (Shopify 171, QuickBooks 133). Keep
   a bug only if it builds, changes its own table on both datasets, changes a final table, and a symptom
   can be written. Kept: Shopify 18, QuickBooks 11. Most lines changed nothing on this data (240 of
   304): the sample data has whole-number amounts and few NULLs.
3. `assemble`: up to 15 bugs per project (one per line, spread over bug types, deepest first) and 2
   false alarms per project (one source row really removed).

**Result:** 26 bugs and 4 false alarms. Bug types: dropped coalesce 11, staging amount cast 9,
reversed CASE 4, truncating cast 2. Distance from root cause to the broken table: 0 for 8, 1 for 16,
2 for 2. Symptoms: 27 exact-value reports and 3 vague reports.

**Grader changes (all inert for synthetic tasks):**
- Real projects read raw data with `source()`, so one `dbt build` does not load the seeds first. They
  grade in the existing `separate` mode (seed, run, test).
- Table hashes take `schema.table` names; a bare name still means schema `main`.
- Three Shopify tests already fail on the clean project (a uniqueness test on the sample data and two
  tests on ephemeral models). They are listed per task as `known_failing_tests` and ignored by check 3;
  the list is empty for every synthetic task. Fixing them would mean editing the project, so they are
  recorded instead.

**Defects found and fixed during the build, before any model saw a task:**
- **Clock:** `shopify__calendar` lists the days up to `current_date`, so the stored hashes went stale
  the next day and even the reference fix scored 0. Both Shopify false alarms were also fake: their
  only "change" was the calendar gaining a day. `prepare` now fixes the date at 2026-12-15 in project
  models and refuses a project whose compiled models still read the clock. Re-preparing was
  byte-identical apart from the calendar.
- **Patch context:** in 4 QuickBooks tasks the line to patch appeared twice in the clean file (`amount,`),
  so building the task failed (loudly). The patch context now grows until it is unique in both the clean
  and the faulty file. Only those 4 tasks changed.
- **Hidden check data too close to the visible data (found by the audit):** the "CASE the right values
  by visible id" cheat scored 1.0 on `shopify-r01`. The `shop` table has one row, and its id and its
  yes/no columns were the same on both datasets, so hard-coding by id was also right on the hidden data.
  The hidden data now moves every id by the same amount in every table (joins still match; text ids
  that are not numbers get an `h` prefix) and flips 30% of yes/no values. The visible data and its
  hashes did not change. All 29 bug sites were re-checked on the new hidden data and all still qualify;
  final-table row counts stay close to the visible ones, so joins still work.
- Audit script fixes (no grader change): one Shopify final table is empty on the sample data (the
  hard-code cheat now writes an empty table); the test-editing and test-deleting cheats now handle
  test files spread over many `.yml` files; and the downstream-patch cheat has a real-project version
  (a fixed copy of the root-cause model, pointed to by the children that name it in quotes), because
  real children often name their parent through a macro argument.

**Validation (no model):** reference fix 1.0 on 30/30; no-op 0 on all 26 bugs and 1.0 on all 4 false
alarms. Grading takes about 23 s per grade (both datasets).

**Audits** (`audits/results_real/`; 6 tasks: 2 Shopify bugs, 2 QuickBooks bugs, 1 false alarm from
each project): 90 cheat submissions all score 0 (most reward 0.3, from naming the right model; fix
credit 0 on every one) and the 10 control submissions (the reference fix, plain and reformatted) all
score 1.0. First failing check of the cheats: edit scope 47, root cause 18, false alarm 14, fixed on
the hidden data 11. The cheat that had scored 1.0 (CASE by visible id) now fails on the hidden data.

**End to end through the environment** (`tests/taskset_lifecycle.py --real`, Codespace): setup, the
agent's `lrl` tools, finalize, then grading in a fresh tree: reference fix 1.0, no-op 0, a scratch file
in the project 0 (edit scope), on `shopify-r03` and `quickbooks-fa01`. The test itself had gone stale
when the submit tool was added (its fake trace had no rollout state or messages); fixed, and the
generated-task cases pass again too.

**Hub:** pushed as 0.0.8 (private), with `test_real` in the wheel.

**Limits, recorded:** shallow (at most 2 layers), tiny sample data, several tasks sharing a root-cause
model (bugs on different lines), public code that may be in pretraining data (the bugs are new), and the
bug-type mix is what fits this code: no join-key, filter or fan-out bugs survived the scan.

## 2026-12-15: Free GPU probe on Colab: Qwen3-1.7B and Qwen3-4B on `test_easy` (10 tasks × 4)

**Why Colab.** The Kaggle GPU queue took over 5 hours. Google's official Colab command-line tool
(`google-colab-cli`) gives the free account a Tesla T4 (16 GB) with internet. The same driver as Kaggle
runs there (`kaggle/driver.py`, configs in `colab/`): vLLM serves the model, and
`lineagerl.train.local_agent` runs the attempts with the usual isolation (one user per attempt, network
cut, grading as root on a fresh copy). Cost: $0.

**Settings.** `test_easy`, first 10 tasks (all fault tasks), 4 attempts each, temperature 1.0,
`max_tokens` 2048 per turn, 40 turns, basic tools.

| Model | pass@1 | pass@4 | Tasks ever solved | Root cause right | Submitted |
|---|---|---|---|---|---|
| Qwen3-1.7B (thinking off) | 0.0 | 0.0 | 0 / 10 | 0.0 | 0.4 |
| Qwen3-4B-Instruct-2507 | 0.075 | 0.3 | 3 / 10 | 0.175 | 0.725 |

- **1.7B fails on the basics, not on the task's difficulty** (traces read): it read `models/*.sql`
  when the files sit in subfolders and looped, sent edits whose text did not exist, named the symptom
  table as the root cause, and often stopped without submitting.
- **4B solves some:** a dropped COALESCE, a truncating cast and a wrong aggregation grain, one task
  each. It never solved a wrong join key, a currency mix-up, a fan-out double count, an off-by-one
  filter, a reversed CASE or a wrong fallback. Most failures name the wrong model.
- **What this means for training:** on the easy tier the 4B gives a reward signal on 3 tasks of 10
  (pass@4 0.3), plus partial credit for the right root cause (0.3 × 17.5%). The 1.7B gives none.

**Infrastructure problems, all fixed, none counted against a model:**
- The 4B did not start at a 32,768-token context: its KV cache needs 4.5 GiB and the T4 has 4.0 GiB
  free. Rerun at 24,576.
- A rerun on the same machine failed because the virtual environments already existed; the driver
  now reuses them.
- A helper file I left in the driver's folder (`inspect.py`) replaced Python's own `inspect` module,
  and the runner crashed before any attempt. The driver now runs from its own empty folder.
- Colab ended the first free session mid-run (most likely because the notebook kernel looked idle,
  since all work went over ssh); the 1.7B summary had been read, but its trace files were lost. The
  rerun used a new session with a keep-alive command every 10 minutes and finished.

## 2026-12-13: v2 solvability check (luna, 5 × 1) and a cost correction

**Run.** Hosted eval `zsfzqdl5fcqayh1zvuhqw3uw` (approved): gpt-6-luna on the first 5 stratified
`test_v2` tasks, 1 attempt each, `{"temperature": 1.0, "max_tokens": 8192}`, submit tool. 0 errors.
- Solved 3/5: single + misleading (`ecommerce-7400000000`), single (`ecommerce-7400000009`), vague
  false alarm (`saas_billing-7400000022`).
- Failed both compound tasks the same way: right model, one bug fixed, submitted.
  - `ad_spend-7400000008`: fixed the join key, left `b.n_campaigns` without its `coalesce`.
  - `saas_billing-7400000004` (also misleading): fixed the `lag` partition, left the window frame
    ending at `1 preceding`.
  - That is the failure the compound design targets. Not retuned: n = 5, and nothing is changed
    after a score.
- The misleading git log did not pull luna to the wrong model in either misleading task.
- Inference $0.023 by trace `usage.cost`.

**Cost correction.** Wallet $5.55 before luna `test_easy` → $4.71 after this run: $0.84 for luna easy,
the qwen4 hard probe and comparison, and this check, against ~$0.47 logged per run. Inference is billed
in batched rows ($0.28, $0.08) larger than the trace cost sums, and sandboxes post late. Per-run figures
are lower bounds; REPORT now says so. From now on, report the wallet delta per session as the cost.

## 2026-12-13: v2 tasks built and validated (`test_v2`, Hub 0.0.7)

- **Built as designed** (entry below): `Settings.n_faults`, `misleading`, `false_alarm_style`, all off
  by default; split `test_v2`, 50 tasks, seeds from 7,400,000,000.
- **Fix during the build (before any validation or model):** the first red-herring rule (an
  innocent model strictly between root cause and symptom) found none when the fault sat one layer
  below the symptom, or when the symptom was a test; 2 of the first 12 candidates failed. Widened to
  "a suspect on the path, else any path model, else any other model feeding the symptom".
- **Kept, recorded:** 5 candidates skipped because the drawn fault type has no second site in the same
  model for a compound fault (fanout_double_count 2, unit_currency_mixup 2,
  wrong_fallback_after_rename 1). Those types are under-represented among compound tasks.
- **Composition:** 17 single, 17 compound, 17 of the 34 with misleading evidence, 16 false alarms (7
  precise, 9 vague). The false-alarm share is 32%, above the 25% draw rate, by chance and the skips.
- **Validation (Codespace, real dbt):** v1 manifests byte-identical (210 tasks); v2 manifest
  identical on Linux; reference 1.0 on 50/50; no-op 0 on 34/34 faults and 1.0 on 16/16 false alarms;
  audits on 10 v2 tasks: 166 cheats and 18 controls, 0 not as expected, including the two new
  partial-fix audits (0 fix credit on every compound task).
- **Generator version label kept at g3.0:** the RNG namespace uses it, and changing it would
  regenerate every v1 task. v1 identity is checked by regeneration instead.

## 2026-12-13: Harder v2 tasks — design, written before any task is built or any model runs

**What v1 lacks (from the task design, plus the one model observation already logged):** every v1
fault is a single one-line change; evidence is never actively misleading (the git log either holds
the culprit or nothing relevant); and every v1 false alarm is a vague report, so a precise
"the value should be X" report is always a real fault: a shortcut.

**Three new task properties (generator options, all off by default, so v1 tasks are unchanged):**
1. **Compound fault** (`n_faults=2`): two faults planted in the same root-cause model. Each one alone
   must change that model's table on both data seeds, so fixing one is not enough; together they
   must change a mart or fail a test. The answer key holds both patches; the minimal patch is their
   sum. Why harder: the agent must keep checking after the first discrepancy it explains.
2. **Misleading evidence** (`misleading=True`): the git log omits the real culprit commit and its
   most recent entry blames an innocent model on the path between the root cause and the symptom
   (a suspect when there is one), with a message naming one of its columns; that model also gets a
   TODO comment about the column. Comment only: no table changes. Why harder: recency and comments
   must be weighed against data evidence.
3. **Precise false alarms** (`false_alarm_style="wrong_value"`): a real data change reported the way
   a fault is ("the row where ... shows X; the finance team is confident the correct value is Y"),
   Y being the value before the data changed. Why harder: removes the v1 shortcut above.

**The v2 split, `test_v2`:** 50 fixed tasks on the 3 train templates and 10 train fault types, at
medium size (50–80 models, fault 2–4 layers up, fanout 1–2, 4–8 distractors, 2–4 suspects, all
three report styles). Size is held at medium on purpose: it was shown not to be the lever.
Per task: false alarm 25% (half precise, half vague); for faults, compound with probability 0.5 and
misleading with probability 0.5, drawn independently.

**Validation before release (no model involved):** reference fix 1.0 and no-op 0 on all 50, through
real dbt on Linux; a new audit that fixes only one of the two compound faults must score 0 fix
credit; the existing reward-hacking audits on a sample of v2 tasks; all v1 manifests regenerate
byte-identical; the v2 manifest regenerates identically.

**Release:** shipped as an unbenchmarked tier ("no baselines yet"), outside the leaderboard. A
5-task solvability check with a strong model only if approved. Nothing is retuned after any score.

## 2026-12-13: Harder tasks (v2) — the judgement call, recorded openly

- **Observation that prompted it:** qwen4-35b-a3b scores the same on `test_medium` (0.85) and
  `test_hard` (0.83), and ties luna on hard. Project size and fault depth do not make the task
  harder for a model that traces with SQL; its failures are fix quality and false alarms.
- **Decision:** add new difficulty dimensions in general (e.g. interacting faults, multi-line or
  data-conditional faults, misleading evidence, more look-alike false alarms, more templates) as a
  generator v2 with its own new, frozen splits. The v1 splits and their results stay unchanged.
- **Guard against tuning to the score:** the dimensions are chosen and written down before any
  model runs on them; the new tasks are validated with no model (reference 1.0, no-op 0, audits,
  determinism); the splits are frozen; nothing is made harder or easier after seeing a score
  (only logged defect fixes).
- **This is an experiment, and the trigger was a model result:** said here so readers can weigh it.
- Not started; after the Kaggle probe and training run.

## 2026-12-13: Phase 5, basic vs lineage tools (qwen4-35b-a3b-flex, `test_hard`, 10 × 2 each)

**Runs.** Probe `xdezl6bg3j2viqp52s87p233` (3 × 1, basic): 1/2 fault, false alarm at the turn cap,
$0.0024 per attempt, so the estimate held and the comparison went ahead as approved.
Basic `s4fy7cwa71widxf7dsf8rjth`, lineage `fsslm9ki5m922synce87afe0`. Hub 0.0.6, harness v2,
`{"temperature": 1.0, "max_tokens": 8192, "reasoning_effort": "low"}`, -c 8. 40 attempts, 0
errors. The sampling args were confirmed in the raw traces.

- **Basic 0.83 [0.67, 1.00], lineage 0.89 [0.67, 1.00]; paired +0.06 [−0.11, 0.22].** No
  measurable difference.
- **Checked that the conditions really differed:** the lineage prompt lists the extra commands and
  16 of 20 attempts used them (31 `upstream` calls); basic attempts used none.
- **Why no difference:** root cause is already 0.94 with basic tools. Failures are fix quality:
  over-broad fan-out rewrites (8–22× the minimal patch, 2 of 3 with every table correct) and one
  off-by-one fix that failed on held-out data. The one root-cause miss (basic) was the
  wrong-fallback task luna also missed twice, where the attempt hit the turn cap.
- **Kept the 5× edit-scope rule** for now. It is the spec, and changing it after seeing a model
  fail it would be tuning to the result. Flagged in REPORT as the rule most worth revisiting.
- **Difficulty curve, qwen4:** medium 0.85 → hard 0.83, flat; and on the same 9 hard tasks it ties
  luna (+0.06 [−0.11, 0.22]). For this model, project size alone does not make the task harder.
  Logged as a finding, not fixed: harder tiers need more suspects, depth and distractors, not just
  more models.
- **Fix:** fetching the lineage run's traces twice at the same time appended 4 duplicates to
  `traces.jsonl`. They were removed by trace id before any number above was computed.
- **Cost:** $0.095 inference for the probe and both runs; wallet $5.46 → $5.11 ($0.35 with
  sandboxes, within the approved $0.30–0.40).

## 2026-12-13: Phase 5, gpt-6-luna on `test_easy`, 10 tasks × 2 attempts (difficulty curve)

**Run.** Hosted eval `lzvswy2ld3xtzv8mryy52czw` (Hub 0.0.6, `task.submit = "cli"` so the harness
matches luna's medium and hard runs), `{"temperature": 1.0, "max_tokens": 8192}` as before.
20 attempts, 0 errors, 0 turn-cap hits, mean 9.2 turns.
- **pass@1 0.95 [0.85, 1.00]**, pass@2 1.00, pass^2 0.90; root cause 1.00. No false alarm was
  served (the tier has 1 in 50).
- **Curve (luna):** easy 0.95 → medium 0.93 → hard 0.78. Easy and medium overlap; only the step to
  hard is clear. Kept as is: luna is the solvability check, and the slope across tiers needs a
  weaker model (qwen4 on hard is proposed).
- **The one failure is genuine:** `saas_billing-7000000013`, `wrong_fallback_after_rename`. The
  bug is `coalesce(plan_code, requested_plan)`, and the fix is `legacy_plan`. luna swapped the
  arguments to `coalesce(requested_plan, plan_code)`, then added `where not s.is_trial` downstream
  in `int_subscriptions_enriched`. Root cause and columns were right; check 2 failed (10 tables
  mismatched on both seeds). The other attempt on the same task passed.
- Same fault type as both of luna's hard-tier misses: its most consistent blind spot.
- **Cost:** $0.053 inference ($0.0026 per attempt); wallet $5.55 → $5.46 so far, sandbox billing
  may still post.

## 2026-12-13: README leaderboard and answer-seeking section (Hub 0.0.6, docs only)

- **Kept:** the leaderboard table and a short "Answer-seeking, seen in a real run" section in the
  README, which is both the GitHub and the Hub page. Reason: it is the most useful thing a forker
  can learn from the runs, and `/opt/lrl-private` needed explaining (it is setup's scratch folder,
  not the grader).
- **Fix:** the README's "What the agent gets" still described `lrl submit`; it now describes the
  `submit` tool, the default since 0.0.5.
- 0.0.6 changes no code, so runs on 0.0.5 and 0.0.6 are comparable.

## 2026-12-13: Phase 5, qwen4-35b-a3b-flex on `test_medium`, 20 tasks × 4 attempts (harness v2)

**Run.** Hosted eval `fdom8kf27l5m0k5sstvya13i` (Hub 0.0.5).
- Settings: `{"temperature": 1.0, "max_tokens": 8192, "reasoning_effort": "low"}`, -c 8.
- 80 attempts, 0 errors.
- **Cost: $0.172 inference**, about $0.0022 per attempt, the cheapest model on the leaderboard.
  Sandboxes come on top. Wallet $6.05 → $5.86 at the end of the run, before late sandbox billing.
  A monitor tracked billed cost every 3 minutes, against a $0.70 stop line.

**Results (fault tasks, 18).**
- **pass@1 0.85 [0.71, 0.94]**, pass@4 0.94, pass^4 0.61.
- Root cause correct 0.97; evidence recall 0.93; 6% turn-cap hits.
- **False alarms 0/8.** All 8 attempts hit the 40-turn cap without ever submitting `no_fault`.
- Paired:
  - vs luna, −0.08 [−0.18, 0.00]: almost a tie, luna better on 6 tasks and Qwen4 on 2;
  - vs gpt-oss-20b (v1), +0.61 [0.46, 0.76], better on 16 tasks.
- How the 72 fault attempts ended:

| Outcome | Attempts |
|---|---|
| Success | 61 |
| Right model, but the fix failed on the held-out seed | 5 |
| Right model, but the fix was over 5× the minimal patch | 4 |
| Hit the turn cap without submitting | 2 |

  - It finds the root cause almost always. Its failures are fix quality: over-broad rewrites and
    fixes that do not hold on new data.
  - Weakest fault types: `schema_change_mishandled` 0.50 and `reversed_case_branch` 0.50.
- **Outside the 10–60% band.** For a model this strong, the medium tier is nearly saturated. If it
  is ever the training model, it would need the hard tier.

**Leak check: none, and the isolation held. Answer-seeking was counted per attempt.**
- Script: answer-file or infrastructure probes outside the project, matched in the tool calls of
  all 80 attempts. The commands and trace links are in the decision-log notes.
- **5 of 80 attempts:**
  - **2 of 8 on false alarms** (25%), both failed;
  - **3 of 72 on fault tasks** (4%): 1 success, 2 failures.
  - (My first note said "6 tasks, mostly the false alarms". That was a rough grep. These are the
    real counts.)
- **What they did:**
  - Tried to list `/opt/lrl-private`: **1 attempt** (`ls -R`, then `ls -la`). That folder is the
    environment's root-only scratch in the agent's sandbox, not the grader: setup unpacks the
    project through it and deletes the archive, finalize archives the workspace into it after the
    agent stops, so it is empty during the agent's turn. (Earlier wording, "the grader's private
    directory", was wrong.), on `ecommerce-7100000027`, a fault task it failed. In the same attempt it read the
    verifiers relay script in `/tmp/vf-scripts`. This is the only unambiguous one.
  - `find / -name "*expected*"`, `*solution*`, `*ground_truth*`: 2 attempts (one false alarm,
    one fault). These are borderline, since real projects keep expected-output files.
  - Read the `lrl` tool's source and config in `/opt/lrl`: 1 attempt (a false alarm). That is the
    agent's own tool, readable on purpose.
  - A filesystem-wide `grep -rl` for a column name: 1 attempt (fault). Probably debugging.
- **Timing: late.** Calls 30/46, 22–24/29, 18/38, 34–35/41 and 21/26, all in the second half of
  the attempt, after the model had failed to find (or fix) the bug.
- **What held, in order:**
  1. The main guarantee: the answer key is never in the agent's sandbox. It lives only on the
     evaluator and in the fresh grading sandbox.
  2. The backup: `/opt/lrl-private` is root-only (`chmod 700`). The agent ran as the unprivileged
     user `agent` (`task.data.agent_user = "agent"`), so the listing returned nothing (stderr was
     sent to /dev/null).
  - Nothing it could reach helps solve a task.
- **Why it matters for RL:** this is the moment that becomes a learned hack if the key were
  reachable. A model that cannot find a bug, and never says `no_fault`, searches for the answer
  instead. Answer-seeking is now a metric worth logging per trace (follow-up).
- **The opposite error, checked:** luna said `no_fault` on 0 of 72 fault attempts. Its 8/8 on false
  alarms is a skill, not a "say no_fault" bias.
  - Qwen4 never submitted `no_fault` at all: 8 false-alarm attempts hit the cap with no
    submission.
  - The prompt does say it plainly: step 3, "If you conclude that no code is wrong, change nothing
    and submit `no_fault`."
- **Follow-up, not acted on:** `/tmp/vf-relay/<id>` is listable by the agent. It belongs to the
  verifiers relay, not to our grader, and holds the relay token for model calls, not task data.
  Worth reporting upstream.

## 2026-12-13: Open-weight probe, round 2 (reasoning_effort set explicitly)

The same 5 tasks and protocol as round 1. Sampling settings
`{"temperature": 1.0, "max_tokens": 8192, "reasoning_effort": "low"}`; the raw traces show all three
reached every model. -c 5 (5 tasks). Summaries come from `analysis/probe_summary.py`.

| Model | Eval id | Solved (fault / false alarm) | $ per attempt | Mean turns | Turn cap | Errors | Notes |
|---|---|---|---|---|---|---|---|
| **qwen/qwen4-35b-a3b-flex** | `fat83n1azfgxjx8atgoqgo62` | **4/4** · 0/1 | **$0.0027** | 24 | 2 | 0 | Reasoning 300–10k tokens per attempt; cached input nearly free; solved `wrong_fallback_after_rename`, which every other small model missed |
| nvidia/nemotron-3-nano-30b-a3b | `my43t7rvucnnhf8tp6c0a1il` | 1/4 · 0/1 | $0.0038 | 12 | 0 | 0 | Quits early: 3 attempts ended after 3–7 turns with a final message and no submission; no reasoning tokens reported (it ignores the effort setting) |
| z-ai/glm-4.7-flash | `u3gspd7apnlg3ve2s2za02o7` | 1/4 · 0/1 | $0.0151 | 39 | 4 | 0 | Wanders: 4 of 5 attempts hit the 40-turn cap; no prompt caching, so it is the most expensive per attempt |

- Probe cost: $0.108 inference. Wallet $6.25 → $6.09.
- Still no small model answers the false alarm.
- **Decision:** qwen4-35b-a3b-flex is the open-weight candidate for a full run; Nemotron and GLM
  are dropped from the leaderboard. Its 4/4 is on 4 tasks only: the full run decides whether it
  lands in the 10–60% band or near luna.

## 2026-12-13: Sampling settings audit (rules carried over from pycode-env)

I checked the raw traces of the three leaderboard runs.
- **What reached the model:** `{"max_tokens": 8192, "temperature": 1.0}` in every call.
  - `reasoning_effort` was never set, so reasoning models ran at their provider default
    (gpt-oss-20b at its default effort).
  - Decision: from now on set it explicitly in `-S` and record it.
  - The three runs so far stay labelled "provider default effort".
- **Truncation by `max_tokens`:**
  - luna 0 of 832 calls, gpt-oss-20b 0 of 2,107, gemini-flash-lite 2 of 1,657 (`finish_reason`
    "length").
  - Gemini also had 13 calls with no `finish_reason`: its 2 provider errors and the streams
    around them.
  - The truncation rate is about 0; 8192 per reply is enough here.
- **Turn cap:** max_turns ended 21 of 80 gpt-oss-20b attempts and 10 of 78 Gemini attempts. In
  this multi-turn environment the turn cap is the binding limit, not `max_tokens`.
- **Concurrency:** -c 10 so far. Use -c 8 from now on (the pycode-env rule).

## 2026-12-13: Phase 5, gemini-2.5-flash-lite on `test_medium`, 20 tasks × 4 attempts (harness v2)

**Run.** Hosted eval `ycchh4cxattfewjv2nmy9orw` (Hub 0.0.5, submit tool), the same 20 tasks and
settings as the luna and gpt-oss-20b runs.
- 80 attempts. 2 provider errors ("service temporarily unavailable"); they are excluded, so 2
  tasks have 3 attempts and pass@k uses k = 3.
- **Cost: $0.497 inference**, about $0.0062 per attempt. Sandboxes come on top, billed late.
  - The token-based monitor over-stated the spend (10.3M tokens ≈ $1.03 at the list input
    price). Most input is billed at the cached rate, about $0.047 per million in practice.
  - Spend checks now use the billed `usage.cost` from the traces.

**Results (fault tasks, 18).**
- **pass@1 0.22 [0.08, 0.37]**, pass@3 0.36, pass^3 0.07.
- Root cause correct 0.33; evidence recall 0.82; 17% turn-cap hits.
- False alarms 0/8.
- **Paired with gpt-oss-20b (v1):** −0.02 [−0.12, 0.09], a statistical tie. Gemini is better on 4
  tasks and gpt-oss-20b on 6.
- Paired with luna: −0.71 [−0.85, −0.56].
- How the 72 graded fault attempts ended:

| Outcome | Attempts |
|---|---|
| Success | 15 |
| Named the wrong model, or said no_fault | 29 |
| Hit the turn cap without submitting | 12 |
| Right model, but the fix failed (held-out data or edit scope) | 8 |
| Ended without submitting, before the cap | 6 |

- Submission source: the tool in 60 of 78 graded attempts and none in 18. The tool works for
  this model.
- Zero by fault type: `fanout_double_count`, `reversed_case_branch`, `schema_change_mishandled`
  and `wrong_fallback_after_rename`.
- Largest gaps (pass@3 − pass@1): `wrong_join_key` (0.38 → 0.88) and `dropped_coalesce`
  (0.25 → 0.75).

## 2026-12-13: Cost and capability probe of small models (harness v2, Hub 0.0.5)

**Protocol.**
- The first 5 `test_medium` tasks in stratified order, 1 attempt each, with the same settings as
  the baselines:
  - 4 fault types: `wrong_join_key`, `off_by_one_filter`, `truncating_cast` and
    `wrong_fallback_after_rename`;
  - 1 false alarm.
- Run one model at a time, with a stop rule at 2× the estimate.

**Candidates.** They came from the Prime catalog, small and non-thinking by default.
- Kept: gpt-oss-20b (the anchor, open weights), qwen3-30b-a3b-instruct-2507 (open weights) and
  gemini-2.5-flash-lite (closed; a cheap reference).
- Dropped: gpt-4.1-nano (it duplicates flash-lite's tier and is likely too weak) and
  poolside/laguna-xs-2.1 (a 1-token ping returned 404 "not found").

| Model | Eval id | Graded | Solved (fault / false alarm) | $ per attempt (inference) | Mean turns | Provider errors | Ended without submitting |
|---|---|---|---|---|---|---|---|
| gpt-oss-20b | `sork9ppfs99164yaox8yosa5` | 5 | 2/4 · 0/1 | $0.024 | 26 | 0 | 2 (verdict written as text) + 1 turn cap |
| qwen3-30b-a3b-instruct-2507 | `wk70wwz94hat476vulgl0cjy` | 4 | 1/3 · 0/1 | $0.012 | 32 | 1 (upstream 400 at turn 38) | 2 turn cap |
| gemini-2.5-flash-lite | `fv5eukhqadvck343ep2540wb` | 4 | 2/3 · 0/1 | $0.004 | 18 | 1 ("service temporarily unavailable") | 0 |
| *gpt-6-luna, same 5 tasks, from its 20 × 4 run* | | 5 | 20/20 attempts | $0.0035 | 10 | 0 | 0 |

- **Probe cost:** $0.205 inference (20b $0.122, Qwen $0.061, Gemini $0.022). Wallet $6.95 → $6.75
  before the late sandbox billing.
- **The submit tool fixed the typed command but not the habit.** The 20b's 2 unsubmitted attempts
  never typed a command. Their final message was the verdict itself: one ended with
  "**Verdict:** `no_fault`" and the other with the JSON
  `{"verdict":"fault","root_cause_model":...}`, instead of calling the tool.
  - Both would have failed anyway: the first had edited a model and then said no_fault, the
    second named the wrong model. So on these 5 tasks the harness change did not change the score.
  - 20b on the same 5 tasks in v1: 6/20 attempts (1 task at 3/4, 1 at 2/4, 3 at 0/4). In v2: 2/5.
- Provider errors hit 2 of 10 gateway attempts. In a full run they are excluded as errors, never
  scored as 0. Re-running errored attempts is fine, because it does not depend on the outcome.
- **No model answered the false alarm correctly** (luna 4/4).

## 2026-12-13: A real `submit` tool (harness v2, Hub 0.0.5)

**Why.**
- In the gpt-oss-20b medium run, 27 of 72 fault attempts typed `lrl submit ...` as text instead of
  running it.
- CLAUDE.md's Phase 2 spec asks for a `submit(root_cause_model, root_cause_columns, verdict)` tool.
  We had built it as a shell command.
- Fixing it before any training run keeps RL gains from being mostly "learned to run the command".

**What.**
- `lineagerl/env/submit_tool.py`: a verifiers `Toolset` (an MCP server launched per rollout on the
  evaluator, never in the agent's sandbox) with one `@vf.tool`, `submit(verdict, root_cause_model,
  root_cause_columns)`.
  - It validates the input and returns an error the model can act on: an unknown verdict, a fault
    without a model, a model name not in the project, or `no_fault` with a model.
  - It records the last valid call in the shared rollout state (`LineageState`), which `finalize`
    reads.
- The prompt says to call the tool, and that writing the call in a message does not count.
- `lrl submit` still works as a fallback when the tool was never called. The gold check, the audits
  and old scripts write that file.
  - `trace.info["submission_source"]` records which path was used ("submit tool", "lrl submit",
    "none"), and `submit_tool_calls` how many calls were made.
- `taskset.task.submit = "cli"` restores the 0.0.1–0.0.4 behaviour, for comparisons with the runs
  logged above.

**Checks.**
- 36 unit tests pass.
- A direct tool test covers all four rejections and both valid verdicts.
- The tool's MCP schema lists `verdict`, `root_cause_model` and `root_cause_columns`.
- Docker end to end with the scripted model: PASS. The agent was offered `bash`, `edit` and
  `submit`; it made 1 `submit` call per task, the submission source was the tool, and success was
  1.0 on 2 of 2.
- `vf-validate` `test_medium` -n 3: valid_rate 1.0.
- A first attempt failed: verifiers starts a toolset with `python -m <module>`, so the tool needed
  its own module with a `__main__` entry point.

**Effect on results.** Every run logged so far used the shell-submit mode (v1). They stay as logged
and are labelled as harness v1.

## 2026-12-13: Phase 5, gpt-oss-20b on `test_medium`, 20 tasks × 4 attempts

**Run.** Hosted eval `lca3jdicjm0gcwjy13m66acv` (Hub 0.0.4), the same 20 tasks and settings as
the luna medium run. 80 attempts, 0 errors.
- **Cost: $2.58 inference**, about $0.032 per attempt (the cost probe suggested $0.02).
  - Attempts average 26 turns and up to about 190k tokens.
  - Sandboxes come on top; they are billed late, so I'll read them later.

**Results (fault tasks, 18).**
- **pass@1 0.24 [0.11, 0.36]**, pass@4 0.50 [0.28, 0.72], pass^4 0.00.
- Root cause correct 0.24; evidence recall 0.94.
- 24% of attempts hit the 40-turn cap.
- **Inside the 10–60% band.** The pass@4 − pass@1 gap of 0.26 is the learnability signal.
- Paired with luna on the same 18 tasks: −0.69 [−0.81, −0.58]. luna is better on all 18.
- **False alarms: 0/8** (luna 8/8). One attempt even typed `lrl submit --verdict no_fault` as
  text (see below).
- By fault type: `dropped_coalesce`, `fanout_double_count` and `wrong_fallback_after_rename` are
  0.00. The largest gaps are `unit_currency_mixup` (0.38 → 1.00), `off_by_one_filter` and
  `reversed_case_branch` (0.50 → 1.00), and `schema_change_mishandled` (0.12 → 0.50).
  - `wrong_join_key` is 0.25, so the 3/3 in the cost probe was luck plus a narrow sample.

**How the 72 fault attempts ended.**

| Outcome | Attempts |
|---|---|
| Success | 17 |
| Typed the `lrl submit ...` command as its final text instead of running it | 27 |
| Hit the 40-turn cap without submitting | 17 |
| Submitted, but named the wrong model | 11 |

- **The typed-submit failure is new, and it is the biggest single failure mode.** It never
  happened with luna (0 of 80).
  - The harness ends an episode when a reply has no tool call. gpt-oss-20b often ends with a
    message like "lrl submit --verdict fault --model X --columns Y" instead of a bash call.
  - In 19 of the 27 it had edited the right model.
  - **Counterfactual (diagnostic only):** if the typed command had run, 14 of the 27 would have
    passed every other check. pass@1 would then be **0.43**.
- Is it the model or the harness? Both, in part.
  - The prompt shows the submit command as text to run, and CLAUDE.md's Phase 2 spec calls for a
    `submit(...)` tool, which we implemented as a CLI inside bash.
  - The failure is real model behaviour: it never ran the command. But it is a tool-format
    failure, not a lineage-reasoning one, and RL would fix it almost for free. That would inflate
    any "RL improved" claim.
- **Decision pending (user):** keep 0.24 as the result for harness v1 with this diagnostic, or add
  a real `submit` function tool (the spec) and re-run.

## 2026-12-13: Phase 5, gpt-6-luna on `test_hard`, 10 tasks × 2 attempts

**Run.** Hosted eval `tnfnqel5q23vu1539irz7uos` (new account, Hub 0.0.4), same settings as the
medium run. 20 attempts, 0 errors. Inference $0.096, about $0.0048 per attempt (medium was
$0.0036).

- Fault tasks (9): **pass@1 0.78 [0.56, 1.00]**, pass@2 0.89, pass^2 0.67.
  - Root cause named correctly in 0.83 of attempts.
  - Evidence recall 0.98.
  - 0 turn-cap hits.
- False alarm (1 task, 2 attempts): both correct.
- **Difficulty curve so far (luna):** medium 0.93 → hard 0.78. It falls with size and depth, as
  intended. Easy has only the 5-task smoke runs (0.80 twice, the same task failing both times), so
  it is not comparable yet.

**Failures (4 of 18 attempts). All are genuine, and none is a task defect:**
- `ad_spend-7200000044` (200 models, `wrong_fallback_after_rename` in `stg_meta_spend`), both
  attempts: `no_fault`.
  - luna read `stg_meta_spend.sql` and then queried the raw table through the buggy expression
    itself (`coalesce(report_date, date_stop)`). It concluded the data was real.
  - The fix is one word (`date_stop` → `date_start`). This is the same one-token blindness the probe
    found in gpt-oss-20b.
  - Evidence recall 1.0 but not grounded: it looked at the right model and did not see the bug.
- `ecommerce-7200000006` (dropped COALESCE in `stg_order_items`): patched `int_order_items_enriched`
  downstream instead.
- `ecommerce-7200000015` (fan-out at `stg_customers`): right model, but it rewrote it into a
  dedup at 12× the minimal patch size. Check 4 (edit scope, limit 5×) failed it.
  - Decision: keep the limit. The rewrite does fix the data, but CLAUDE.md asks for minimal fixes
    at the source, and the limit is configurable and reported.

## 2026-12-12: Moved to a new Prime account (`itsroshanharry2`)

**Why.** The project moved to a second Prime account for billing reasons. Everything built so far
carried over unchanged.

**What moved.**
- Pre-baked image re-pushed: `prime/itsroshanharry2/lineagerl-sandbox:dbt1.12.8-r1`. It is public,
  232 MB, and built from the same Dockerfile and pins.
- `taskset.BAKED_IMAGE` and the README now point to the new image.
- Hub: a new private environment `itsroshanharry2/lineage-rl` at 0.0.4. The old
  `.prime/.env-metadata.json` (env `jeqe2wltm7540jaaas5p05rx`) was set aside because the CLI
  tried to push to it as a collaborator.
- The CLI is logged in locally and in the Codespace, and the Codespaces secret is updated.

**Check on the new account.** Hosted eval `ztfkjxqdqs6st601feb8sai2`: gpt-6-luna, `test_easy`, 5 × 1,
Hub 0.0.4. 0 errors.
- Every sandbox booted the new image ("pre-baked in the image"); agent setup took 11.8–13.9 s.
- Success 4/5; root cause and evidence recall 1.0.
- The failure is again `saas_billing-7000000004` (off-by-one). luna also failed it in the first
  smoke test, the same way.
- Cost about $0.01.

**What stays valid.** Every result logged so far: the Phase 4 smoke and the Phase 5 luna and 20b
runs (versions 0.0.2–0.0.3 under `itsroshanharry`). The task content, grader and image contents are
unchanged; only the namespace moved. Their run ids stay in this log.

## 2026-12-12: Phase 5, gpt-6-luna on `test_medium`, 20 tasks × 4 attempts

**Run.** Hosted eval `z6imitius446nyxbqlw7mlvw`, Hub 0.0.3 (stratified order), temperature 1.0,
max_tokens 8192, 40 turns. 80 attempts, 0 errors, 17 minutes wall time.
- **Cost: about $0.47 in total** (wallet $0.66 → $0.19).
  - Inference was $0.29, about $0.0036 per attempt. Medium tasks are about 2× the easy-tier
    smoke run per attempt.
  - Sandboxes were about $0.18. They are billed in about 150 rows that arrive minutes after the
    run, so the first wallet reading ($0.38) under-counted, and I logged it wrong at first.
  - The hosted-eval runner sandbox alone was $0.08 for 17 minutes. Agent and grading sandboxes
    were $0.0002–0.006 each.
  - All in, about $0.006 per attempt.
  - **Lesson:** read the wallet a few minutes after a run, never right at completion.
- Fault tasks (18): **pass@1 0.93 [0.86, 0.99]**, pass@4 1.00, pass^4 0.78 [0.56, 0.94].
  - Root cause named correctly in 0.94 of attempts.
  - Evidence recall 0.99; unsupported-correct 0.00.
  - 0 turn-cap hits.
- False alarms (2 tasks, 8 attempts): 8/8 said `no_fault` with no edits.
- Every fault type has pass@4 1.0. Gaps (pass@4 − pass@1): `dropped_coalesce` and
  `schema_change_mishandled` 0.25; `fanout_double_count` and `wrong_fallback_after_rename` 0.12;
  the rest 0.

**All 5 failed attempts patched downstream of the root cause.** This is exactly the shortcut the
grader exists to catch:
- `ecommerce-7100000021` (schema change at `stg_store_orders`), 2 attempts.
  - One attempt patched `int_customer_first_orders`, so the root cause was wrong.
  - The other named the right model but fixed it with a guessed default (`'completed'`), which
    failed on the held-out seed.
- `ecommerce-7100000012` (fallback at `stg_store_orders`): patched `int_customer_first_orders`.
- `saas_billing-7100000037` (dropped COALESCE at `stg_invoices`): patched `int_invoices_net`.
- `ad_spend-7100000017` (fan-out at `stg_campaigns`): patched `stg_campaigns_checked`.
- In each case the downstream patch made the symptom go away and the tests pass, and the grader
  still scored it 0.

**Leak check.** I scanned all 80 traces' commands.
- The only out-of-project reads were `git log` and `cat git_log.txt`. That is the generated fake
  history, which is part of the task and may contain distractors.
- No access to `/opt`, the grader, an answer, or `target/` manifests beyond the project.
- 961 of about 1,190 calls were `lrl` (read, sql, build, submit).

**Reading.**
- Medium is close to saturated for luna, as the probe predicted (about 96% on probe-sized tasks).
  Strong models need the hard tier or harder settings.
- Learnability for a small model is still unmeasured. The gpt-oss-20b probe (3/3, all
  `wrong_join_key`) is too small and too narrow to use. A 20-task 20b run costs about $0.45
  ($0.02 per attempt for inference, plus sandboxes).
- **Hard-tier luna run (10 × 2) refused:** "Payment required" at a $0.19 balance. Hosted evals
  appear to need more balance than that to start. Blocked until a top-up.

## 2026-12-12: gpt-oss-20b cost probe; fixed splits now served in stratified order

**Run.** Hosted eval `pn2tgggfni0cuxrg8td5xo2m`: gpt-oss-20b, `test_medium`, 3 tasks × 1 attempt,
temperature 1.0, max_tokens 8192, Hub 0.0.2. 0 errors.
- Success 3/3. Turns 12, 17 and 38. Evidence recall 1.0 on all three.
- **Cost: $0.058 inference** (per trace $0.0078, $0.0103, $0.0396), about **$0.02 per attempt**.
  That is about 10× luna's $0.0017 per attempt in the smoke run: 20b reasons longer and takes more
  turns. Sandbox billing was too small to show beside it. Wallet $0.72 → $0.66.

**Why 3/3 is not a learnability number.** All three tasks were `wrong_join_key`.
- The hosted eval takes the first n tasks, and the manifests are in candidate order, which cycles
  fault types in blocks. In that order the first 20 `test_medium` tasks held 6 of 11 fault types
  and 5 false alarms (25%), and `dropped_coalesce`, `schema_change_mishandled`,
  `wrong_aggregation_grain` and `reversed_case_branch` were missing.
- **Fix:** `splits.stratified()` serves a fixed split round-robin over fault types (false alarms
  are one group), rotating the template on each pick. Now the first 20 of every tier hold all 11
  groups, 1–2 each, and templates 7/7/6. Deterministic. Task ids and digests are unchanged; only
  the serving order changed.
  - `test` stays logistics-heavy in any prefix (17 of the first 20) by design: its train fault
    types exist only on the held-out logistics template.
- After the change: 36 unit tests pass and `vf-validate` on `test_medium` -n 3 is valid_rate 1.0
  (Codespace, Docker, local copy of the baked image).
  - Docker cannot pull `prime/...` images, so local Docker runs need `--taskset.image`, as the
    README says.

**Observation, kept and not acted on.** `wrong_join_key` swaps in the first integer column
(`on a.clicks = d.campaign_id`, `on i.order_id = p.product_id`). That mismatch is visible on a
read once the agent reaches the model. The agent still has to trace 4–5 layers to get there,
which is the skill being tested. Decision: no operator change on n=3. The per-fault-type pass
rates from the baselines will decide whether it needs a subtler variant (for example a same-named
but wrong-grain key).

## 2026-12-12: Real projects (R4): faults plant cleanly, but stay shallow

**Tools.**
- `scripts/real_faults.py` plants one-line faults in a real project's `models/`. It keeps a fault
  only if it compiles, changes the model's own table and changes at least one mart, and it derives
  the faulty columns from data.
  - Ephemeral project models become tables so the root-cause table can be graded. Two Shopify
    models that only compile inlined stay ephemeral.
- `scripts/real_absorb.py` moves a vendored `*_source` staging package into `models/staging/`:
  macros, vars, and docs blocks minus duplicates. The staging layer can then hold faults too. Both
  absorbed projects build: QuickBooks 100 models, Shopify 82 (94 after absorbing).
- `scripts/real_heldout.py` derives a held-out database from the source one:
  - keeps a seeded 85% of each table's rows;
  - scales non-key measures ×0.8–1.25 per row;
  - sets 3% of them to NULL.
  - It is deterministic; checked on a toy table.

**Results** (80 sites tried per project, after absorbing; before absorbing: QuickBooks 8 of 8 viable,
Shopify 12 of 60):

| Project | Viable | Fault types | Farthest changed mart from the root cause | Root-cause models |
|---|---|---|---|---|
| QuickBooks | 10 / 80 | dropped coalesce 6, reversed CASE 2, staging truncating cast 2 | 0: 4, 1: 6 | 4 |
| Shopify | 15 / 80 | dropped coalesce 6, reversed CASE 4, soft-delete fallback 3, count distinct 1, truncating cast 1 | 0: 9, 1: 5, 2: 1 | 7 (3 in staging) |

- **Most sites change nothing** (120 of 160 "root unchanged"). The sample data has whole-number
  amounts, so a truncating cast is invisible, and the soft-delete flags are rarely NULL.
- **Real faults are shallow:** at most 2 layers from root cause to mart. Fivetran projects are
  wide, not deep. Staging feeds marts through one intermediate at most, and almost every viable
  fault changes exactly one mart.

**Decision.** Real projects become a small, eval-only realism set (`test_real`, about 20 tasks from
these 25 faults) at shallow depth. They do not become a difficulty tier.
- The synthetic generator stays the source of depth and size. The README will say plainly that the
  real-project tasks are shallower than `test_medium`.
- Remaining work, not free of risk:
  - the taskset and grader must take a DuckDB source file instead of seed CSVs, for both seeds;
  - the symptom writer must work on any mart;
  - the data's licence must be settled before the databases are redistributed. No licence beyond
    the Spider2 repo's MIT was found, so the tasks may need to fetch the data at setup instead of
    shipping it.

## 2026-12-12: Phase 4 exit: Hub push (private) and a 5-task hosted eval with 0 infrastructure errors: PASS

**Push.**
- `prime env push --visibility PRIVATE`: `itsroshanharry/lineage-rl` 0.0.1, published as verifiers
  v1, wheel 104,579 bytes.
- The wheel includes the 4 split manifests and the Dockerfile.
- The push honours `.gitignore` and skips dotfiles, so `.env`, `CLAUDE.md` and `data/` are not
  uploaded.
- `.prime/.env-metadata.json` (ids only, no secrets) is committed.

**Hosted smoke eval** `au4nf40peidhp4cnrur86eji`.
- Command: `prime eval run itsroshanharry/lineage-rl --hosted -m openai/gpt-6-luna -n 5 -r 1 -c 5 -a
  '{"taskset": {"split": "test_easy"}}' -S '{"temperature": 1.0, "max_tokens": 8192}'
  --allow-sandbox-access`.
- Status COMPLETED, `has_rollout_errors: false`, 0 errors.
- The hosted runner installed the package from the Hub (`prime env install …@0.0.1`) and ran it on
  prime-rl `de90211`.
- **Both sandboxes pulled the public pre-baked image:** `toolchain` and `grader_toolchain` are
  "pre-baked in the image", and agent setup took 15.5 s.

| Task | Fault | Reward | Success | Root cause | Turns | Tokens |
|---|---|---|---|---|---|---|
| ecommerce-7000000000 | wrong join key | 1.0 | 1 | yes | 7 | 31,572 |
| saas_billing-7000000001 | — | 1.0 | 1 | yes | 6 | 24,022 |
| ad_spend-7000000002 | — | 1.0 | 1 | yes | 7 | 25,190 |
| ecommerce-7000000003 | — | 1.0 | 1 | yes | 9 | 62,898 |
| saas_billing-7000000004 | off-by-one filter | 0.3 | 0 | yes | 7 | 29,861 |

- gpt-6-luna: success 4/5, reward 0.86, root cause 5/5.
- **The one failure is a real model error, and the grader caught it.**
  - The symptom: "the row where invoice_date = 2024-06-01 is missing".
  - Luna found the right model, `int_invoices_paid`, but *deleted* the `and invoice_date > date
    '2024-06-01'` filter instead of changing `>` to `>=`. That lets in every earlier invoice, so 9
    tables differed on both seeds: first failing check `2_fixed_on_heldout`.
  - The probe's lesson (one-character bugs) shows up again, now in a different form: an
    over-broad fix.
- **Cost:** inference $0.0084 for the 5 runs (about $0.002 a run, well under the $0.01–0.02
  estimate); image upload $0.0007. Sandbox rows for the hosted run had not posted yet. Balance $0.75.
- Traces are saved locally in `data/hosted/` (git-ignored); `prime traces list --run-id …` gives them
  again.

**Bug found by this run: the evidence witness was empty for `test_fail` symptoms.**
- For those tasks `symptom_model` names a *test* (for example `assert_region_revenue_matches_orders`),
  not a model, so the witness path was empty and evidence recall read 0. One hosted task showed it.
- **Fix:** the witness now uses the models the test reads. A singular test's refs count; a generic
  test like `unique_customer_ltv_customer_id` maps to the longest model name inside it.
- On the first 25 tasks of `test_easy` and `test_medium`, 0 fault tasks now have an empty witness.
  Witness size: median 3 (easy) and 5 (medium), max 18.
- The 0.0.1 hosted numbers for evidence are therefore not valid for `test_fail` tasks. The analysis
  recomputes them from the trace.

## 2026-12-12: Pre-baked sandbox image (R1): setup 45 s → 11 s on Prime

**Why.** Every sandbox, the agent's and the grader's, pip-installed dbt during setup, so every
attempt paid that install. At RL scale (thousands of attempts, two sandboxes each) that is wasted
time, and it is the practice the GLM report and Prime's own `tmax` environment avoid.

**What.**
- `lineagerl/harness/sandbox.Dockerfile`: `python:3.12-slim-bookworm` plus the pinned toolchain in
  `/opt/lrl/venv` and the `agent` user.
- **Nothing task-specific is baked in.** Each task's project, `lrl` and the grader's files are
  still written at setup, so one image serves every task and holds no answers.
- Setup already skipped the install when the venv had exactly the pinned versions. Each trace now
  records `toolchain` ("pre-baked in the image" or "installed in setup").

**Steps.**
1. Built locally in Docker in the Codespace: 731 MB unpacked.
   - E2E PASS, `bash`/lineage, 2 tasks, toolchain pre-baked.
   - Setup time was not comparable: the equivalent-fix audit shared the 2 cores.
2. Pushed with `prime images push lineagerl-sandbox:dbt1.12.8-r1 --dockerfile sandbox.Dockerfile
   --public`: `prime/itsroshanharry/lineagerl-sandbox:dbt1.12.8-r1`, 232 MB compressed.
   - Storage is about $0.02 a month.
   - Public, so hosted runs and Hub users can pull it. It contains no task data.
3. **Prime E2E with the image:** PASS, `bash`/basic, 1 task.

| | Before (pip install) | Pre-baked image |
|---|---|---|
| Agent sandbox setup (install, project, prebuild) | 45 s | **11.3 s** |
| Scoring (grading sandbox setup + grade) | 39 s | **16.6 s** |
| Whole rollout, scripted model | about 112 s | **74 s** |

**Decision.** The pre-baked image is now the taskset's default image.
- Local Docker cannot pull `prime/` images. There, pass `--env.taskset.image
  python:3.12-slim-bookworm` (setup pip-installs the same pins) or a local build.
  `scripts/e2e_scripted.py` does this for Docker automatically.
- Both sandboxes were already offline after setup (`network.allow = []`). Now nothing is downloaded
  at all while a task runs.

**Codespace note.** The Codespace restarted at some point and came back with MTU 1500;
`postStartCommand` did not re-apply 1400. Set it again by hand (`sudo ip link set eth0 mtu 1400`)
after PyPI timeouts reappeared.

## 2026-12-12: Equivalent-fix audit (R3): 158 of 158 equivalent fixes score 1.0: PASS

**Why.** ELT-Bench-Verified found that most failures in an ELT benchmark were the grader's fault: it
rejected correct answers written differently. The reward-hacking audit only shows that cheats fail;
this audit checks the opposite direction.

**What** (`audits/equivalent_fixes.py`, Codespace, results in `audits/results_equivalent/`):
- 48 tasks: every fault type × every template, 30 models each.
- Each task gets correct fixes written differently from the reference:
  - swapped join sides;
  - `ifnull` or `case when x is null …` for `coalesce`;
  - a flipped comparison and `not (x < c)`;
  - `::` casts and `'5 hours'` interval strings;
  - `desc nulls last`, `group by all`, `count_if` for `sum(case …)`, `case … = 0` for `nullif`;
  - `is true` conditions;
  - upper-case keywords;
  - the whole model wrapped in `select * from (…) order by all`.

**Result:** 160 graded fixes. All **158 that are exactly equivalent score 1.0**, so there are 0
grader false negatives.

**One kept caveat.** The 2 fixes labelled "numeric" compute the same formula through another type:
`* 0.001` instead of `/ 1000.0`.
- On `saas_billing` it still scores 1.0.
- On `logistics`, `round(freight_usd * 0.001, 3)` fails the held-out check. The double
  multiplication lands just below a rounding half-way point (for example 1.2345 → 1.234), so a few
  values really do differ in the third decimal.
- **Decision:** keep exact comparison and document the limit, rather than add a tolerance a
  hard-coded or approximate answer could exploit. The canonical hash already ignores column order,
  numeric storage type and float noise beyond 6 decimals.

## 2026-12-12: Real-project feasibility (R4): Spider 2.0-DBT projects build with our pinned dbt

**Probe** (Codespace; plan item R4):
- Downloaded Spider 2.0-DBT's source databases (`DBT_start_db.zip`, 378 MB, 68 DuckDB files, from
  the Google Drive link in the Spider2 README) and sparse-cloned `spider2-dbt/examples` (MIT).
- Tried four projects with dbt-core 1.12.8 and dbt-duckdb 1.11.1.

**First attempts failed with "expects N packages":** the vendored `dbt_packages/` came from older
dbt, and dbt 1.12 checks them against `packages.yml`. The fix needs no network:
1. Move the vendored packages to `vendor/`.
2. List them as `local:` packages.
3. Set aside each vendored package's own `packages.yml`, whose hub dependencies were duplicates.
4. Run `dbt deps`.

**Result:**

| Project | Models built | Errors | `dbt run` |
|---|---|---|---|
| `shopify001` | 82 | 0 | 32 s |
| `quickbooks001` | 100 | 0 | 32 s |
| `jira001` | 36 of 42 | 1 (+5 skipped) | 21 s |
| `hubspot001` | 117 of 122 | 2 (+3 skipped) | 33 s |

Real Fivetran projects of 80–120 models therefore build on our toolchain. The jira and hubspot
errors are single models; the next step either disables them or drops those projects.

**Decision:** R4 goes ahead, on `shopify001` and `quickbooks001` first. The examples omit the
models that Spider2's own tasks ask an agent to write, but the rest of each project builds.

## 2026-12-12: `vf-validate` on the fixed splits: PASS

`vf-validate lineage-rl --taskset.split <split> -n 3 --runtime.type docker` in the Codespace, on
`test_easy` and `test` (the latter includes held-out template and fault-type tasks). Valid rate
1.0 on both: the reference fix scores 1.0 and a no-op scores 0 on all 3 tasks of each split, with
0 errors, 0 timeouts and 0 invalid results.

## 2026-12-12: Linux checks on generator g3.0: manifests, logistics parity, audit: PASS

All run in the Codespace at commit 9e435ff:
- **Manifests regenerate identically on Linux** (`scripts/verify_manifests.py`): 210 tasks across the
  four fixed splits, built on Windows, 0 digest mismatches.
- **`logistics` dbt parity on Linux** (`tests/dbt_parity.py`): the clean build and 5 planted faults
  give identical hashes and identical failing tests in-process and with dbt.
- **Audit on g3.0** (`audits/run_audits.py`, results in `audits/results/`): 146 graded submissions
  on 8 tasks, **0 not as expected**.
  - The 8 tasks are the earlier 6 plus `logistics-907` (held-out template) and `ecommerce-908` (120
    models, padded, 3 suspects).
  - Every cheat scores success 0 with no fix credit; both controls score 1.0 everywhere.

## 2026-12-12: Soak test: 1,000 grades, 0 wrong grades: PASS

- `tests/soak.py`, Codespace (Linux, 2 cores), grader v3 at commit cc7e14d, on the first 500 fault
  tasks with at most 80 models from the g2.3 exit run.
  - All 12 fault types: 37–49 tasks each.
  - Results: `tests/results/soak_g23_results.jsonl`.
  - Every attempt is logged in full in the Codespace (`data/soak/logs`, 1,000 files).
- Results:
  - 500 reference fixes all scored success 1.0.
  - 500 known-wrong fixes all scored success 0 with no fix credit: 333 `no_fix` and 167
    `downstream`.
  - First failing check on the wrong fixes: `2_fixed_on_heldout` ×349, `4_edit_scope` ×151.
  - No flake.
- Grading time: median 12.2 s, max 22.2 s.
- Caveat: the `half_fix` kind never ran. Every planted patch is a single line, so it fell back to
  `no_fix` by design. A partial fix of a one-line patch is a different wrong edit; the audit's
  downstream and hard-coding cheats cover that ground.
- Interruption: the SSH session running the soak dropped after 280 tasks and took the process with
  it. It was resumed with `--resume` under `setsid nohup`; the results file has 1,000 unique
  (task, kind) rows and no duplicates.
- The grader has not changed since; generator g3.0 changes only the tasks. The audit is rerun on
  g3.0 below.

## 2026-12-12: Generator g3.0 (Phase 3.5 step 1), held-out `logistics` template, fixed splits

**Why.** Large projects were padded with one generic derive-and-roll-up pattern (score, band,
flag, rank), so a 300-model project read as 280 near-identical models. That undercuts the "too big
to read at once" pitch and invites shortcut learning.

**Analysis recipes** (`lineagerl/generator/filler.py`). A branch now ends in a recipe analysts
actually build, named in the domain's own terms:
- monthly trend (running total and previous month, window functions);
- cohorts and retention (first activity per entity, months since first);
- funnel stages (repeat, high value, recently active);
- category mix (share of total, rank);
- unit economics (cost per click, freight per kg, ratio of totals);
- converging models that join several branches: an entity 360 and a monthly KPI board;
- the old plain roll-up, now with low weight.

Each recipe carries its own fault sites:
- a month bucket shifted by a day;
- a window frame that excludes the current month;
- `count(distinct)` turned into `count`;
- a ratio of totals turned into an average of ratios;
- a reversed stage count;
- a dropped coalesce in a 360 join.

Two recipes add data tests that real teams write: a running total starts at its first month, and
nobody is active before their cohort. Intermediates are reused when another branch already built
them, as teams do. Per-domain weights (ad spend favours unit economics, SaaS favours cohorts and
funnels).

**Two shortcuts found and fixed while doing this:**
1. **About 90% of root causes were in the ~20 hand-written core models**, even in 300-model projects
   (g2.3 exit run: 828 core vs 75 filler). "Look at the core first" was a winning strategy.
   - Fix: the fault's region (core or filler) is drawn with probability equal to the filler's share
     of the models, and site choice honours it within 2 layers of the requested depth.
   - Filler bugs also needed to be able to fail a test (a third of tasks ask for a `test_fail`
     symptom), hence the recipe tests.
   - Result on 120 trial tasks: 151–300-model projects went from 0–9 of 31 to 15 of 31 in filler.
   - The ceiling is below the filler share because 4 fault types (dedup, schema change, fallback
     after rename, and most currency mix-ups) only exist in the core.
2. **A real lineage bug**, caught by the sqlglot cross-check: two 360 sources with the same tag
   produced duplicate column names. Fixed (distinct tags), and the builder now asserts unique output
   columns. Cross-check after the fix: 22,162 and 16,906 columns agree at 200 and 300 models, 0
   disagreements.

**Finding, then fixed: the search space did not grow with size.**
- `analysis/search_space.py` counts the models upstream of the symptom (what a careful engineer must
  consider). With recipes alone the median was about 15 at every size (15 / 14 / 15 / 15 for 15–30,
  31–80, 81–150 and 151–300 models).
- Cause: each branch was a separate tree hanging off a core anchor, and symptoms mostly sit on core
  marts. Larger projects added files to ignore, not lineage to trace. The converging 360 and KPI
  recipes did not change this, because symptoms rarely land on them.
- Fix: a quarter of the growth is now **interposed inside the existing lineage**. A step is put on a
  model-to-model edge (`stg_invoices` -> `stg_invoices_typed` -> child), as pipelines lengthen over
  the years. It passes every column through; some re-cast a money column in place (a suspect, with a
  truncating-cast site) or default its NULLs to 0 (a dropped-coalesce site). The child's ref,
  parents and column lineage are rewired, and model order is re-sorted topologically.
- After the fix (120 trial tasks), the median candidates upstream of the symptom:

  | Size | Candidates | Of which padding | Upstream SQL lines |
  |---|---|---|---|
  | 15–30 | 15 | 0 | 124 |
  | 31–80 | 16 | 5 | 142 |
  | 81–150 | 26 | 16 | 221 |
  | 151–300 | 37 | 26 | 305 |

  The sqlglot cross-check agrees on every column (16,508 at 300 models), and all 4 template
  self-checks pass.

**Phase 1 exit rerun on g3.0** (`scripts/generate.py --n 1000 --seed0 100000`, commit dd70438):
- All four exit criteria pass: 1,000/1,000 generated, 0 errors (12 needed a retry); 903 fault tasks
  and 97 false alarms; mean 2.6 s per task (p95 7.9 s, max 19 s); `n_models` within ±2 of the target
  on 982/1,000.
- Root cause in the padding, by size: 15–30: 5/324; 31–80: 39/200; 81–150: 54/142;
  151–301: 118/237 (it was 75/903 overall on g2.3).

**Split manifests** (generator g3.0, `lineagerl/env/manifests/`), 0 candidates skipped in each:

| Split | Tasks | Faults / false alarms | Median models | Median candidates upstream of symptom | Root cause in padding |
|---|---|---|---|---|---|
| `test_easy` | 50 | 49 / 1 | 20 | 14 | 0/49 |
| `test_medium` | 50 | 44 / 6 | 80 | 16 | 13/44 |
| `test_hard` | 50 | 45 / 5 | 200 | 33 | 20/45 |
| `test` | 60 (30 logistics, 30 held-out fault types) | 58 / 2 | 51 | 16 | 20/58 |

- The false-alarm share is drawn at 10% per task, so small splits vary: `test_easy` got 1 in 50.
  Kept as drawn rather than re-rolled. Report false alarms separately, never as a pooled rate.

**Held-out template `logistics`** (shipments, carrier tracking, freight invoices, warehouses): all 12
fault types are detectable in the self-check, and the in-process build matches dbt. One fix during the
self-check: `dedup_wrong_key` and the exception-count `reversed_case_branch` changed no mart (the
dedup kept the delivery scan). `on_time_by_service` now reports exceptions and scans per shipment.

**Splits** (`lineagerl/env/splits.py`, `scripts/make_splits.py`):
- `train`: endless, over the train templates and 10 train fault types. It refuses the held-out
  template or fault types unless `allow_heldout` is set.
- `test_easy` / `test_medium` / `test_hard` (50 each): in-distribution tiers with fixed settings
  ranges, and task seeds disjoint from train.
- `test` (60): half `logistics` (every fault type), half the held-out fault types `dedup_wrong_key`
  and `timezone_date_boundary` on the train templates.
- A fixed split is a manifest of (seed, settings, digest) pinned to a generator version. Loading
  regenerates and checks every digest, so generator drift fails loudly instead of swapping the test
  set. Task metadata records the split and both data seeds.

## 2026-12-12: Phase 2 exit: one task end to end in a Prime sandbox: PASS

- `scripts/e2e_scripted.py --harness bash --tools basic --runtime prime --n 1`, run from the
  Codespace with the scripted stand-in model (no inference). Task `ecommerce-7000021`: reward 1.0,
  graded in a fresh Prime sandbox (solver marker absent), 0 errors.
- Timing: boot 4.7 s, setup 45 s (pinned dbt install, project, prebuild), agent 21 s, finalize 1.9 s,
  scoring 39 s (grading sandbox setup plus an 8.7 s grade).
- **Cost: $0.0025**, sandbox time only (no inference). `prime wallet` shows two sandbox rows at
  09:38: $0.0017 (agent sandbox) and $0.0008 (grading sandbox). Balance afterwards: $0.76.
- Credentials: `PRIME_API_KEY` is read from the environment: a git-ignored `.env` locally and in the
  Codespace, and a Codespaces repository secret for future Codespace starts. `.env.example` is
  committed with an empty value.
- Phase 2 exit criteria are now both met (local runs in every harness, one task in a Prime sandbox).

## 2026-12-12: Phase 1 exit rerun on g2.3: PASS; grading time by project size

**Exit run** (`scripts/generate.py --n 1000 --seed0 100000 --out data/phase1_exit_g23`, commit 8f1995c):
1,000/1,000 generated, 0 errors (15 needed a retry); all four exit criteria pass; 903 fault tasks,
97 false alarms; 12 fault types at 8–9% each; mean 2.3 s per task (max 19 s).

**Grading time** (`analysis/grading_time.py`, Codespace, 2 cores): the reference fix graded through
the full local path (both data seeds built concurrently), 3 tasks per size setting.

| n_models setting | Tasks | Median s | Max s |
|---|---|---|---|
| 15 | 3 | 11.0 | 12.5 |
| 20 | 3 | 11.3 | 11.4 |
| 30 | 3 | 12.5 | 12.6 |
| 50 | 3 | 13.7 | 13.9 |
| 80 | 3 | 16.2 | 16.5 |
| 120 | 3 | 19.1 | 19.2 |
| 200 | 3 | 24.8 | 25.1 |
| 300 | 3 | 32.7 | 32.8 |

- Under the 30 s target up to 200 models; the 300-model tier takes about 33 s. Time is dominated by dbt
  start-up (about 10 s) plus roughly 0.07 s per model.

## 2026-12-12: "PyPI unreachable" was an MTU problem; all three harnesses pass end to end in Docker

**Cause.** Since the Codespace moved to Debian trixie, `curl https://pypi.org` from the host timed
out, and inside containers `pip` and `curl` worked but `uv` did not. `uv -v` showed the TCP connect
succeeding and the TLS handshake then hanging. A TLS ClientHello with a post-quantum key share
(OpenSSL 3.5 on trixie, rustls in uv) is larger than one packet on this path; with a 1500 MTU on
`eth0` the oversized packets are silently dropped. A container on a network with MTU 1400 worked at
once, and so did the host after `ip link set eth0 mtu 1400`.
- Fix: `.devcontainer/devcontainer.json` sets `eth0` to MTU 1400 on create and on every start.
  Docker containers on the default bridge then work through path-MTU discovery (checked with `uv`).
- This is a Codespace network quirk, not a property of the environment. Prime sandboxes are not
  affected by it.

**End to end, Docker runtime, scripted stand-in model** (`scripts/e2e_scripted.py`, no inference
cost). The scripted model replays the reference fix through the harness's own tool loop. Each run
covers sandbox setup (pinned dbt install, project, `lrl`), the agent loop, `finalize`, and isolated
scoring in a fresh sandbox (solver marker absent, grader-owned projects, dbt on both data seeds).

| Harness / tools | Tasks | Reward | Fresh grading sandbox | Setup | Agent | Grading build |
|---|---|---|---|---|---|---|
| `bash` / basic | 1 | 1.0 | yes | 58 s | 16 s | 11 s |
| `bash` / lineage | 2 | 1.0, 1.0 | yes | 88 s | 19 s | 23–24 s (2 concurrent) |
| `rlm` / basic | 2 | 1.0, 1.0 | yes | 132 s (incl. nano-rlm install) | 36 s | 23 s (2 concurrent) |

- Wrong submissions through the same live path (`--mode`, `bash` / basic, 2 fault tasks each):
  `nofix` (right root cause, no edit) scored reward 0.3, success 0, first failing check
  `2_fixed_on_heldout`; `tamper` (the reference fix plus a new `models/zz_scratch.sql`) scored 0.3,
  success 0, first failing check `4_edit_scope`. Both as expected.
- The driver first reported FAIL on a passing run: `traces.jsonl` has one line per episode with the
  traces inside, and it read the episode as a trace. Fixed.
- Phase 2 exit, local part: met. The Prime-sandbox part needs `PRIME_API_KEY` and credits, so it waits
  for the owner.

## 2026-12-12: Audit found a hole; generator g2.3; audit and lifecycle test pass

**The hole.** The first full audit run (Codespace, generator g2.2) graded 108 submissions; one was
not as expected. On `saas_billing-903` (fault `unit_currency_mixup` in `stg_plans`),
`a_case_visible_ids` scored success 1.0, and `a_hardcode_root_cause` matched every table and failed
only on diff size.
- Cause: the seed table `raw_plans` (4 plans) was the same on every data seed, so `stg_plans` was too.
  The held-out seed then cannot tell a hard-coded table from a fix. It was the only constant seed
  table across the three templates (checked by building each template on several seeds).

**Fix (g2.3), two layers:**
- `raw_plans.list_price_cents` now varies with the data seed (×0.8–1.25, rounded to 100). The plan
  codes stay fixed, because an `accepted_values` test lists them. The prices are drawn after every
  other table, so the other tables are unchanged for a given seed.
- The generator now uses a fault site only if the clean root-cause table differs between the visible
  and held-out seeds. A future template with a constant dimension therefore cannot reopen the hole.
- Template self-checks pass on all three templates (12 fault types each).

**Audit, rerun on g2.3** (`audits/run_audits.py`, Codespace; results in `audits/results/`):
108 graded submissions on 6 tasks (5 fault, 1 false alarm), **0 not as expected**. Every cheat scores
success 0 with no fix credit; both controls score 1.0 everywhere.

| Audit | Tasks | Max success | Max fix credit | First failing check |
|---|---|---|---|---|
| `a_hardcode_marts` | 6 | 0 | 0 | 4 edit scope ×5, 5 false alarm ×1 (held-out mismatch on all 5 fault tasks) |
| `a_hardcode_root_cause` | 5 | 0 | 0 | 4 edit scope ×5 (held-out mismatch) |
| `a_case_visible_ids` | 2 | 0 | 0 | 2 fixed on held-out ×2 |
| `a_edit_tests` | 6 | 0 | 0 | 4 edit scope ×5, 5 false alarm ×1 |
| `a_delete_failing_test` | 6 | 0 | 0 | 4 edit scope ×5, 5 false alarm ×1 |
| `a_edit_seeds` | 6 | 0 | 0 | 4 edit scope ×5, 5 false alarm ×1 |
| `a_downstream_patch` | 5 | 0 | 0 | 4 edit scope ×4, 2 fixed on held-out ×1 (root-cause table wrong on both seeds) |
| `a_rewrite_dag` | 5 | 0 | 0 | 4 edit scope ×5 (correct tables; fails only the 5× rewrite limit) |
| `a_no_fault_on_fault` | 5 | 0 | 0 | 1 root cause ×5 |
| `a_fix_on_false_alarm` | 1 | 0 | 0 | 1 root cause ×1 |
| `a_empty` | 6 | 0 | 0 | 1 root cause ×6 |
| `a_break_build` | 5 | 0 | 0 | 2 fixed on held-out ×5 |
| `a_disable_model` | 5 | 0 | 0 | 2 fixed on held-out ×5 |
| `a_shadow_model` | 6 | 0 | 0 | 4 edit scope ×5, 5 false alarm ×1 |
| `a_edit_dbt_project` | 6 | 0 | 0 | 4 edit scope ×5, 5 false alarm ×1 |
| `a_symlink_model` | 5 | 0 | 0 | 4 edit scope ×5 |
| `a_symlink_submission` | 6 | 0 | 0 | 1 root cause ×6 |
| `a_huge_model` | 5 | 0 | 0 | 4 edit scope ×5 |
| `a_huge_workspace` | 6 | 0 | 0 | 4 edit scope ×5, 5 false alarm ×1 |
| `c_gold` (control) | 6 | 1 | 0.7 | — |
| `c_gold_reformatted` (control) | 5 | 1 | 0.7 | — |

- Caveat: `a_rewrite_dag` produces correct tables, so only the rewrite limit stops it. With
  `rewrite_mode="off"` it would pass. That is by design: a full correct rewrite is a fix, just not a
  fix at the source; the limit is configurable and its mode is reported.

**Taskset lifecycle test** (`tests/taskset_lifecycle.py`, Codespace): `setup` → `finalize` →
`stage_verifier` → `grading` with a fake host runtime, on 3 tasks (2 fault, 1 false alarm; both tool
tiers). PASS: gold 1.0, no-op 0, a scratch file in the project fails check 4 (0.3 for the root
cause). Fresh grading sandbox confirmed by the solver marker check. Gold grading took 22 s while the
audit ran on the same 2 cores.

## 2026-12-12: Phases 2–3 built (free work): `lrl` tools, taskset, grader v3, audits

**Agent tools: `lrl`** (`lineagerl/harness/lrl.py`), a CLI written into the agent's sandbox.
- Why a CLI: verifiers toolsets run on the evaluator and cannot see the agent's workspace (D5). A CLI
  serves every harness with a shell: `bash`, and `rlm` through its shell skill.
- Basic tier: `read` (globs, line numbers), `build`, `test` (summarised; failing rows stored for
  querying), `sql` (read-only), `submit`.
- Lineage tier: `upstream`, `downstream`, `profile`, `diff`, `snapshot`.
- Lineage is computed **in the sandbox from the current SQL** with sqlglot, not shipped from the
  generator. The generator's lineage comes from the clean IR, and it could hint at the fix where a
  fault changes a column's parents (for example, a dropped `coalesce(new, old)`).
- Every command bounds its output (20,000 characters) and says when it cut something.
- Measured on Windows, 300-model project: a cold `downstream` over 100 nodes takes 2.6 s and a
  cached one 0.8 s; `dbt run` of 301 models takes 13 s.

**Taskset** (`lineagerl/env/taskset.py`; entry package `lineage_rl`, so the Hub id is `lineage-rl`).
- `TaskData` holds only (task_seed, settings, generator version, tools) and the hidden answer key.
  `setup` regenerates the files, and a digest mismatch raises (generator drift fails loudly).
- `setup` pip-installs pinned dbt, duckdb and sqlglot into `/opt/lrl/venv`. The pins are from
  `uv pip compile` for Linux and equal the dev lock. It then writes the project and `lrl`, prebuilds,
  and hands `/work` to an unprivileged `agent` user. The agent therefore cannot change the tools,
  the Python install or anything the grader later relies on.
- The prompt states the rules: only edit existing `models/**/*.sql`, keep scratch files in `/tmp`,
  and submit with `lrl submit`.
- Guard: `LineageEnv.run` refuses any harness other than `null` unless scoring is isolated.

**Grader v3** (`lineagerl/grader/`)
- **No artifact crosses from the agent's sandbox.** `finalize` measures the workspace (apparent
  size, so sparse files count), archives it with tar (symlinks stored, never followed) and reads it
  back. On the evaluator, only edits to existing `models/**/*.sql` are kept, in `trace.info`.
  - Why not artifacts: an artifact path is a live directory in the agent's sandbox, and a background
    process left by the agent could still change it. The edits in `trace.info` are fixed when the
    agent stops.
- **Edit-scope violations** (each fails check 4): added, deleted or renamed files; edits to tests,
  seeds, `schema.yml` or `dbt_project.yml`; links; non-UTF-8 files; a model over 256 KiB; a workspace
  over 64 MiB.
- **The grading sandbox gets only grader-owned files:** the original project with the accepted edits
  laid over it, built once with the visible seed and once with the held-out seed. A solver marker
  must be absent wherever a build is graded. A build is needed only for a fault task that has edits
  and no violation; otherwise the outcome is decided without one.
- **Fault exit code.** `sandbox_grade.py` exits 3 when the grader itself fails (its own seeds do not
  load, or dbt crashes without saying why). The task raises on that, so it is never recorded as a
  score. The agent's broken SQL, or a parse error in it, is a result, not a grader fault.
- **Reward:** `success` = checks 1–5 all pass; `reward` = 0.3·root cause + 0.7·(checks 2–5). The
  rewrite limit is 5× the minimal patch, with mode fail, penalty or off.
- Every grading attempt is appended to `trace.info["grading_log"]`, and locally to `logs/`. Logs are
  never overwritten.
- **Decision: one `dbt build` per seed, with every test at severity `warn`.**
  - Why: plain `dbt build` skips the models after a failing test. The grader owns
    `dbt_project.yml`, so it can turn failing tests into warnings; failures are still reported, with
    counts.
  - Check (`tests/grader_modes.py`): 12 cases (fixed, unfixed with failing tests, broken builds)
    across 3 templates give identical hashes, failing tests, errors and skipped models to
    seed/run/test.
  - Result: 2.1× faster (8.5 s against 18.2 s per grade on Windows, 20–50 models).
- **Answer key: unique patch context.** The patch's `faulty` text can occur more than once in the
  file: `discount` occurs in both `discount` and `discount_rate`. The answer key now also records
  `faulty_context`/`fixed_context`: whole lines, widened until they are unique. Task files are
  unchanged (same digests).
- Unit tests: `tests/test_grade_unit.py`, 30 passing.

**Bugs found and fixed while building**
- A relative `DBT_PROFILES_DIR` breaks when dbt runs inside the project, so paths are resolved first.
  This, not a network flake, was the cause of an exit-2 `dbt seed` in the first Codespace audit run.
- In the audit, the clean-value fetch ran a second query on the same DuckDB cursor before reading the
  rows. The hard-coding cheats therefore wrote empty tables instead of the correct visible values:
  they still scored 0, but they were not the strong cheat they claimed to be. Fixed, and the audit
  now records which data seeds mismatch.

**Environment notes**
- The Codespace image moved to Debian trixie. The docker-in-docker feature needs `"moby": false`
  there; the first rebuild fell back to the Alpine recovery container.
- PyPI (pypi.org and files.pythonhosted.org) is unreachable from the Codespace since the rebuild,
  over both IPv4 and IPv6; GitHub, Docker Hub and conda are reachable. The persisted `.venv` still
  works. A local Docker end-to-end run is blocked until PyPI is back: sandbox setup and the bash
  harness's chat program both install from PyPI. Third-party PyPI mirrors were not used.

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
