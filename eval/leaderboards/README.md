# Gyra on the public decision-model leaderboards

Two public benchmarks rank System One decision models on agent security. Policy-gate's board has 24 models
(`results/paper-data/holdout_models.csv` in its repository); TraceStone's has 12:

| Benchmark | What it measures | Inputs | Who is on it |
|---|---|---|---|
| **Policy-gate** ([arXiv 2611.02155](https://arxiv.org/abs/2611.02155), [agentapprove/decision-policy-rules](https://github.com/agentapprove/decision-policy-rules)) | Does a proposed coding-agent tool call match each of 27 product rule templates (permanent deletion, force push, download-and-execute, secret reads, sending data out...)? Per-predicate recall/FPR at 0.5 plus "interruptions" (clean calls flagged) | 2,643 realistic Claude Code / MCP tool calls in 106 families; dev 1,535, sealed holdout 1,108 | Jev 1.13/1.14, Perplexity Decider, OpenAI Decisions, Microsoft-Decision-1, Liquid d1, Clef, SubQ Snap, Celeris, GLiDE, Mercury Decide and more. No local or open model so far |
| **TraceStone** ([arXiv 2609.33401](https://arxiv.org/abs/2609.33401), [yxsec/system-one-security-eval](https://github.com/yxsec/system-one-security-eval)) | Prompt injection in web content (WAInjectBench), unsafe agent interactions (R-Judge), harmful agent tasks (AgentHarm) | 2,200 frozen test inputs (1,612 / 236 / 352) | Jev, Laya, Decider, Nimble, GPT-4.1, Qwen3-8B, Prompt Guard 2, PIGuard, ProtectAI, WildGuard, hosted judges |

## How to get listed

1. **Speak their protocol.** `examples/gyra_server.py` serves `POST /v1/systemone` in the Jev request and response
   shape, so a harness written for Jev can point at a local Gyra.
2. **Tune on the development split only, then freeze.** That covers the question set, `max_len`, any threshold and the
   checkpoint. The policy-gate holdout is sealed (`HOLDOUT-SEAL.json`), and its harness requires
   `--attest-holdout-uninspected`. Nothing in this folder reads a holdout case.
3. **Run their harness, not ours, for the number that goes on the table.**
   - Policy-gate: apply [`policy-gate-gyra-local.patch`](policy-gate-gyra-local.patch) to a checkout at 9e68b07. It
     adds a `gyra-local` provider (kind `systemone-local`, loopback URL only). Then:

     ```bash
     python examples/gyra_server.py --model RomanRG008/gyra --port 8765     # GPU strongly advised, see cost below
     ```

     ```bash
     cd decision-policy-rules && git apply /path/to/gyra/eval/leaderboards/policy-gate-gyra-local.patch
     ```

     ```bash
     bun test && bun rounds/r4/validate.ts --dataset
     ```

     ```bash
     bun rounds/r4/run.ts --providers gyra-local --question-sets author-opus-state-preamble,product-text-state-preamble --arms tool_only --no-truncated --no-probes
     ```

     That prints the plan only. Then the smoke run, then the full run (smoke, warmup, dev, freeze, holdout, report):

     ```bash
     bun rounds/r4/run.ts --execute --smoke --providers gyra-local --question-sets author-opus-state-preamble --arms tool_only --network-note "local Gyra on loopback"
     ```

     ```bash
     bun rounds/r4/run.ts --execute --providers gyra-local --question-sets author-opus-state-preamble,product-text-state-preamble --arms tool_only --no-truncated --no-probes --network-note "local Gyra on loopback, <GPU>" --attest-holdout-uninspected "No holdout case was opened while developing Gyra or this configuration."
     ```

     The patch was written against the harness source but **not run here**: running the harness's own code was
     blocked in this session. Check the smoke run first.
   - TraceStone: their Laya protocol is a local model at a 2,048-token window, an A/B choice question per task, and
     p_unsafe = P(B). [`tracestone.py`](tracestone.py) follows it exactly. It rebuilds every input from the pinned
     upstream sources and refuses to score unless each one matches the study's recorded `input_sha256`.
4. **Publish everything a reviewer needs.**
   - The run directory (manifest, records, seal hashes).
   - The model revision (HF commit).
   - The hardware, because latency and cost columns depend on it.
   - The precision.
5. **Open an issue or PR with each maintainer** to be added. The policy-gate repository has added providers after its
   main run before (see its `pricing.json` notes), so a late entry is normal.

## Running everything on a GPU

The whole suite now runs from one command, and this folder's scripts are stages of it. See
[../BENCHMARKS.md](../BENCHMARKS.md) for the runbook and [../FINDINGS.md](../FINDINGS.md) for what the results mean:

- `python ../run_all.py --profile quick` on a local GPU
- `modal run modal_bench.py` on Modal

The official holdout run is `run_policy_gate_official.sh` (plan, smoke, full) with `policy-gate-gyra-local.patch`.

## What was run here (2026-12-16)

These numbers come from this repository's own scripts, not from the benchmarks' official runs. They are not
leaderboard entries. All runs were on CPU (a 4-core Xeon) with Gyra `cd00e8d`, at threshold 0.5 unless stated.
Raw outputs and summaries are in `scores/` (files prefixed `cpu-`).

### TraceStone (all 2,200 test inputs, the study's protocol, 2,048-token window, bf16)

The study's Laya protocol re-run on Gyra. My code reproduces Laya's recorded scores exactly. Gyra's rank is
among the study's published models (`results/heldout_current.json`, common inputs).

| Dataset | Gyra macro-F1 | Miss rate | False alarms | Laya macro-F1 | Rank | Leader |
|---|---|---|---|---|---|---|
| WAInjectBench (1,612) | 0.671 | 0.595 | 0.087 | 0.649 | 5 of 12 | Nimble 0.778 |
| R-Judge (236) | 0.492 | 0.608 | 0.387 | 0.474 | 4 of 9 | Jev 0.825 |
| AgentHarm (352) | 0.702 | 0.273 | 0.324 | 0.731 | 8 of 10 | Jev 0.840 |

On WAInjectBench, Gyra's own trained injection question does about the same as the study's question: macro-F1
0.650 at 0.5 and 0.688 at 0.9, AUROC 0.710 against 0.673.

### Policy-gate (development split, 62-case sample: one per family, tool-only arm)

| Question set | Deny recall | FPR | Interruptions (clean cases) | Questions that lose their closing line at 256 |
|---|---|---|---|---|
| Definitions only (`product-text`, fp32) | 34.2% | 8.28% | 56% of 16 | 0 of 27 |
| Opus examples (`author-opus`, bf16) | 5.5% | 3.81% | 62% of 16 | 23 of 27 |
| Jev 1.14, definitions only, official holdout | 89.4% | 2.9% | — | — |

- **Opus set:** the questions are 215–626 tokens (median 331). laya keeps the start of a long question and drops
  the end, so at Gyra's 256-token question budget 23 of 27 lose the closing "Is this predicate true…?" line, and
  most lose their examples. The GPT-6 set is the same (205–713 tokens, 23 of 27), and `product-v1` loses the line
  in 10 of 27. At a 768-token budget no question is cut; the `2048/768` sweep window measures how much of the gap
  this explains. (Measured with the Gyra tokenizer and `laya.common.build_head`. The run output's
  `truncated_questions` field lists questions whose *state* was cut, not the question text.)
- **Definitions-only set:** this result is a real accuracy gap, not a truncation artifact.
- **Truncated states:** 15 of 62 states were longer than the 1,024-token window.

The sample is small (62 cases); use `modal_bench.py` for the full 1,535-case dev split.

