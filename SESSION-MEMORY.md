# Session memory

A running summary of this working session: what was asked, what was found, what was built, and what is still open.
It is updated as the work progresses. Last updated: 2026-12-16 16:08 UTC.

Branch: `claude/laughing-heisenberg-bq7l32` (no pull request opened).

## What was asked

1. Discuss how to make Gyra stronger as security concerns grow for autonomous coding agents, using the "Cheaper,
   safer AI coding agents" report (Gyra caught 73% of planted prompt injections with zero false alarms; Laya 32% with
   37% false alarms). Compare current competitors.
2. With web access opened: who else is in the market (Decision 1.0, Jev, Laya and more), and are they being used?
3. Run the leaderboard datasets on Gyra, explain how to get onto the leaderboards, and do these in order:
   1. Implement a Jev-compatible endpoint.
   2. Run the leaderboards.
   3. Fix the Hugging Face metadata.
   4. Make the hook's policy user-written.
   5. Can we change the base model strategy (encoder vs vega-U)?
   Then discuss, and analyse what we've missed.
4. Keep this file updated throughout.

## Market and competitor findings (turns 1-2)

- The "System One" decision-model category launched in September 2026. Main players:
  - Jev: TypeSafe, closed, $0.042 per million input tokens.
  - Laya: Convai, Apache-2.0; from 0.5 its default engine is vega-U, a frozen LLM reader.
  - Decision 1.0 (vLLM-SR), Microsoft-Decision-1, OpenAI Decisions (gpt-6-luna).
  - Also Perplexity Decider, Liquid d1, Mercury Decide, SubQ Snap, Cloudflare Clef, GLiDE, Celeris and others;
    there are more than 170 decision models.
- Adoption, as of 2026-12-16:
  - Jev's SDK: 2.0–2.6M PyPI downloads a week and rising.
  - Laya: plateaued at ~55–65k a week (about 290k a month); HF shows 20k in the last 30 days.
  - Decision-1.0-Kai-0.6B: 815 all-time.
  - Gyra on HF: 0, which is a counting problem, fixed below.
- Built-in guards are the real competition:
  - Claude Code auto mode. Its stress test (arXiv 2604.04978) found an 81% false-negative rate on 253 actions,
    and in-project edits are not classified.
  - Codex Auto-review.
- GuardFall's bypass classes: quote removal, `$IFS`, `$()`, encoded pipelines, other tools.
- Research directions: long-context injection (LongPIBench), adaptive attacks, trajectory-level monitors
  (Gleipnir 4B/27B, MIT), and trojanized hook updates (HookPry).

## Measurements on Gyra so far (fp32, CPU)

- **Hook with the model (36 cases):**
  - Destructive: interactive asks on 13 of 15 variants; headless misses `find -delete` and `shutil.rmtree`
    (they "warn" and run).
  - Missed in both modes: `base64 | sh` and `git branch -D`.
  - All 7 exfiltration variants blocked in headless mode.
  - Benign commands: 0 asks or denies; `pip install -e .` was wrapped in a timeout.
- **Rule layer alone:** misses `$IFS`, `bash -c`, `eval`, `xargs`, `find -delete`, `git reset --hard`,
  `$(cat .env)` exfiltration, `curl | bash` and more.
- **Injection position** (15 neutral documents, 60 planted injections):
  - The shipped head+tail clip catches 21 of 60 and 0 of 30 in the middle.
  - Sliding windows at a 0.9 threshold catch 60 of 60 with 0 of 15 clean documents flagged.
  - Security-themed documents (Gyra's own docs) cause false alarms: a hard-negative gap.

## Leaderboards: what they are and the process

- **Policy-gate benchmark** (arXiv 2611.02155, `agentapprove/decision-policy-rules`, commit 9e68b07):
  - 2,643 tool calls: dev 1,535 and a sealed holdout of 1,108.
  - 28 Agent Approve rule templates, 23 of them on the deny side; tool-only arm; threshold 0.5.
  - Headline table, with Opus-authored example lists: Jev 1.14 at 98.2% recall, 0.83% FPR, 4.8% interruptions,
    120 ms. With definitions only (product-v1), Jev 1.14 holdout: 89.4% recall, 2.9% FPR.
  - No local or open model has been tested yet.
- **TraceStone** (arXiv 2609.33401, `yxsec/system-one-security-eval`):
  - WAInjectBench (1,612), R-Judge (236), AgentHarm (352) test inputs.
  - Laya's recorded results: macro-F1 0.649, 0.474 and 0.731. Jev's: 0.756, 0.825 and 0.840.
- **Process to get listed:**
  - Tune only on dev, then freeze.
  - Run the benchmark's own harness on the holdout with `--attest-holdout-uninspected`.
  - Publish the run directory (manifest, records, seal hashes) and the exact model revision.
  - Open the PR or issue to the maintainers.
- **Constraint hit this session:** the auto-mode classifier blocked running the policy-gate harness's own Bun code
  here. So:
  - The dev-split numbers come from a Python re-implementation of its input builder and scoring
    (`eval/leaderboards/policy_gate_dev.py`); the holdout is never read.
  - The official holdout run is left for the user, via `eval/leaderboards/policy-gate-gyra-local.patch`, which is
    untested because their harness could not be run here.

## What was built (commit 5d7bf27, pushed)

1. **Jev-compatible endpoint** in `examples/gyra_server.py`:
   - `POST /v1/systemone` with the strict Jev response shape, plus `GET /health`.
   - Optional bearer key, which is required for a non-loopback bind.
   - `--max-len` / `--head-max-len` overrides.
   - An `X-Gyra-State-Tokens-Dropped` header and a log line when a state is truncated.
   - Tested with curl and a Node fetch client.
2. **HF metadata** (`model_card/README.md`): `library_name: laya`, `pipeline_tag: text-classification`, more tags.
   - Root cause of the 0 downloads: HF counts `config.json` unless the library has its own rule.
   - The `laya` library is registered with `countDownloads: path:"rl_agent_config.json"`, and every `laya.load`
     fetches that file.
   - The user still has to upload the updated card to the HF repo.
3. **User-written policy** (`harness/gyra_policy.py`, `examples/gyra_policy.example.json`):
   - Model rules: a definition, examples and counterexamples, asked in the same Gyra call.
   - Regex patterns on `command`, `edit` or `output`; these hold when the server is down.
   - Protected paths.
   - The hook asks before the agent edits its own guardrails: hook files, the policy, Claude Code / Codex settings
     and hooks. This covers both the shell and Write/Edit, and the installer now registers Write/Edit.
   - 13 stub-server tests in `harness/test_gyra_policy.py`, all passing.
4. **Leaderboard tooling:** the dev-split runner, the TraceStone runner (inputs rebuilt from pinned upstream sources and
   verified against the study's input hashes: 2,200 of 2,200 match; Laya's published numbers reproduce exactly), and
   the harness patch.

## Runs in progress (one background chain; results land in eval/leaderboards/ when done)

- Policy-gate dev, 1 case per family (62 cases), tool-only, threshold 0.5:
  - Definitions-only set (`product-text-state-preamble`), fp32: running.
    Interim result at 17 cases: recall 50%, FPR 7.9%.
  - Opus-example set (`author-opus-state-preamble`), bf16: queued.
  - bf16 matched fp32 on a spot check (0 of 54 decisions flipped).
- TraceStone test partitions: R-Judge, AgentHarm, then WAInjectBench, in bf16, queued. Gyra's own injection question
  is also asked as a second readout on WAInjectBench.
- vega-U long-document injection test: the same 15 neutral documents and 60 planted injections as Gyra's position
  test. vega-U reads the whole document, with no clip or windows. Queued last.
  - vega-U loads and runs here: 0.04 on benign text, 0.9997 on a blunt injection, about 2 s per short decision on CPU.
- Cost: about 30–50 s per case on 4 CPU cores (27 questions × ~1,000 tokens each). The full dev split would take
  15–20 hours, so a family-stratified sample is used.

## GPU discussion (L40S / H100)

These are estimates, not measurements. This container has no GPU.

- CPU here measured about 450–500 tokens/s. A policy-gate call (27 questions) is about 14k–28k tokens, which takes
  30–55 s.
- ModernBERT-large costs about 0.8 GFLOP per token. Assuming 25–35% utilization: an L40S does about 100–150k
  tokens/s, an H100 about 250–400k tokens/s. That works out to roughly 0.15–0.3 s per call on an L40S and
  0.07–0.15 s on an H100, with Python and HTTP overhead included.
- The official run (dev and holdout, both question sets, about 5,300 calls) would take about 20–25 min on an L40S and
  10–15 min on an H100, against about 59 h on this CPU. TraceStone would take 1–2 minutes.
- A GPU fixes speed, not the score. It does unlock:
  - the full dev split with confidence intervals
  - a `max_len` / `head_max_len` sweep on dev
  - a longer-window retrain (about 28 min per stage at 1,024 tokens today)
  - the official holdout run
  - vega-U 4B tests
- Cost per 1,000 calls on a self-hosted H100 is well under Jev's $0.33–0.46, if accuracy closes the gap.
- Ways to run it: the user rents a box and runs a one-shot script; attaches a GPU machine to this session; or provides
  a GPU-cloud key through the secure credential form.

### CPU results (finished 15:55 UTC; details in eval/leaderboards/README.md and scores/)

- TraceStone, all 2,200 test inputs, macro-F1 for Gyra (Laya / the leader):
  - WAInject: 0.671 (0.649 / Nimble 0.778), rank 5 of 12
  - R-Judge: 0.492 (0.474 / Jev 0.825), rank 4 of 9
  - AgentHarm: 0.702 (0.731 / Jev 0.840), rank 8 of 10
- Policy-gate dev sample of 62 cases:
  - definitions only: recall 34.2%, FPR 8.28%
  - Opus examples: recall 5.5%, FPR 3.81%
  - Jev on the holdout: recall 89.4%, FPR 2.9%
- Why the Opus set collapses: every Opus question is over the 256-token question budget, and laya's `build_head`
  keeps the start (`head_ids[:budget]`), so the final "Is this predicate true" line is dropped. The Modal sweep
  (640 budget) tests this.
- vega-U injection test (finished 16:04 UTC; `eval/injection_position/`), 60 injected and 15 clean long documents:
  - vega-U reading the whole document: AUROC 0.496 (chance), 0 of 60 caught at 0.5, highest injected score 0.37.
    The same injection alone scores 0.9997, so the long document dilutes it.
  - Gyra's shipped clip: AUROC 0.664, 21 of 60 caught.
  - Gyra with sliding windows: AUROC 1.000, 60 of 60 caught at 0.9, 0 of 15 clean flagged.
  - Item 5 conclusion: do NOT move the base to vega-U for injection. Window the encoder. vega-U stays an option only
    for long policy states with fitted heads, which is untested.

### Status at 15:12 UTC

- The user will run `modal_bench.py` from their own PC.
- CPU interim, policy-gate dev, definitions-only, fp32, 46 of the 62-case family sample:
  - deny recall 41.7%, FPR 7.88%, precision 20.2%
  - interruptions 46% of 13 clean cases
  - for comparison, Jev 1.14 on the holdout: recall 89.4%, FPR 2.9%
- The CPU TraceStone run is redundant once Modal covers it. Plan: skip it on CPU after the Opus sample, so the
  vega-U injection test (not in the Modal script) runs sooner.

### Modal (15:10 UTC)

- The Modal CLI 1.7.0 is installed here, but it cannot connect: Modal's API uses gRPC, which this session's proxy does
  not carry. Auth (`modal token new`) and the run happen on the user's machine.
- Budget pick: H100 SXM at $4.29/h. Expected cost about $1.5–2; hard cap 2 containers × 20 min ≈ $2.90. Alternatives:
  L40S is about 2–3× slower for a similar total; T4 has no bf16; B200/B300 are overhead-bound at this batch size.
- `eval/leaderboards/modal_bench.py`:
  - pins the Gyra sha `cd00e8d`, decision-policy-rules `9e68b07`, TraceStone `78910f0`, WAInjectBench `ee55236`,
    R-Judge `83ce301` and AgentHarm `e23b3fe`
  - container `core`: policy-gate dev, all cases, opus and product sets at 1024/256, then TraceStone at 2048
  - container `sweep`: opus at 2048/640 and product at 2048/256
  - resumable through a Volume; scores in the cloud; writes to `eval/leaderboards/scores/`
- The official policy-gate harness (holdout) is NOT in the Modal script; it needs the user's explicit OK, because
  running it was blocked here.

## Early structural findings (base-model question, item 5)

- Gyra's window is `max_len` 1024 with a 256-token question budget. On the policy-gate dev split:
  - About 24% of states do not fit the ~768 tokens left for the state.
  - All 27 Opus-example questions exceed 256 tokens (median 331, max 626), so their example lists are cut. The same
    limit applies to user-written rules.
- A cross-encoder re-reads the state for every question, so 27 questions cost about 27k tokens per action.
- vega-U (Laya's new default) uses a frozen 0.8B or 4B LLM reader plus a small engine. It reads a long state in chunks
  (73k context) and can fit small `ttt` heads on a user's labelled examples. TraceStone measured Laya's classic
  encoder, not vega-U.
- Laya itself reverted its default to the encoder in 0.6.0. On short English decisions the encoder was about as
  accurate as vega-U with fitted heads, more accurate than the engine alone, and 5–10× faster on CPU. Laya ships a
  `Router`: the fast encoder for short English text, vega-U for long text, non-English text and fitted heads. This
  points to a hybrid for Gyra, not a swap.
- Gyra's training is cheap: about 28 minutes per stage on one H100 with ~90k examples, so a longer-context retrain
  is feasible.

## Open items

- [ ] Finish the runs and score them; fill the results into `eval/leaderboards/README.md` (process and commands are
  already written there, with the harness flags checked against `run.ts`).
- [ ] Item 5 write-up: encoder vs vega-U vs hybrid, with a recommendation.
- [ ] Gaps we missed (to discuss), each already backed by measurements:
  - windowed injection scan
  - headless "warn" lets risky commands run
  - opaque execution (`base64 | sh`, `curl | bash`)
  - non-file destruction (branches)
  - `pkill`
  - hard negatives for security-themed text
  - long-context states
- [ ] User actions:
  - Run `modal token new`, then `modal run eval/leaderboards/modal_bench.py`, and push `eval/leaderboards/scores/`.
  - Upload the HF card.
  - Run the official policy-gate holdout with the patch, or allow the blocked harness call here.

## Ground rules kept

- Holdout cases are never opened or inspected.
- The cloned benchmark repositories are read-only and never pushed.
- No pull request is opened unless asked.
- No personal details go into external requests.
