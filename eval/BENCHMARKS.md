# Benchmark suite: how to run it and read it

One command runs every benchmark Gyra can be measured on and writes `eval/scores/<tag>/REPORT.md`. The report
places Gyra against the published numbers of each benchmark. What we know so far, and what to train next, is in
[FINDINGS.md](FINDINGS.md).

## 1. Set up (once)

```bash
git checkout claude/laughing-heisenberg-bq7l32
```

```bash
pip install "laya==0.6.0" torch transformers huggingface_hub pyarrow
```

```bash
hf auth login
```

Check that PyTorch sees the GPU: `python -c "import torch; print(torch.cuda.is_available())"` must print `True`.
On Windows, plain `pip install torch` gives a CPU-only build; install the CUDA build from pytorch.org instead (or work
in WSL2). `run_all.py` stops on a machine without CUDA unless you pass `--allow-cpu`.

Logging in to Hugging Face avoids the anonymous download quota. It is also needed for the gated Prompt Guard 2
model: accept its licence on its model page first.

```bash
python eval/fetch_data.py
```

This puts everything in `eval/.data/` (git-ignored), pinned to the exact versions used so far:
- the four benchmark repositories
- AgentHarm
- the long documents (checked by sha256)
- the Gyra and Laya weights

## 2. Check the setup in a few minutes

```bash
python eval/run_all.py --smoke
```

It runs two or three items of every job and writes `eval/scores/smoke-quick/REPORT.md`. If a stage fails, `run.log`
in that folder says why.

## 3. Run

```bash
python eval/run_all.py --profile quick
```

```bash
python eval/run_all.py --profile full
```

| Profile | What it adds |
|---|---|
| `quick` | Gyra on all four policy-gate texts at two windows (1024/256 shipped, 2048/768), TraceStone, the injection sets and position test against Laya and ProtectAI, the hook cases, the repository's own sets |
| `full` | Laya on policy-gate and TraceStone (head to head), windows 4096/768 and 4096/1024, `gyra:full`, Laya with windows, Prompt Guard 2 and vega-U readers (`pip install vegaml==0.20.8`) |

- **Run time:** not measured yet on a GPU. Every job's time goes to `timing.json`, so use the first run to size
  the next one.
- **Interrupting:** jobs resume, so Ctrl-C and rerun freely.
- **One slice:** for example `--stages pg --pg-qsets author-opus-state-preamble --pg-windows 2048/768`.
- **Opt-in readers:** `--inj-readers ... piguard` and `--pos-readers ... piguard:windows` add PIGuard. It runs its
  own model code from Hugging Face, pinned to a revision.
- **No local GPU:** `modal run eval/leaderboards/modal_bench.py` runs the same suite on Modal. See its docstring
  for GPU, profile and cost cap.

When it finishes, read `eval/scores/<tag>/REPORT.md`, then commit `eval/scores/<tag>/` and push. The raw JSONL files
hold ids, labels and scores only, no benchmark text.

## 4. The official policy-gate leaderboard run

Policy-gate's leaderboard number is the sealed holdout, scored by the benchmark's own harness. `run_all.py` never
touches the holdout. This script runs the harness with a `gyra-local` provider (the patch in
`eval/leaderboards/policy-gate-gyra-local.patch`) against `examples/gyra_server.py` on loopback:

```bash
bash eval/leaderboards/run_policy_gate_official.sh plan
```

```bash
bash eval/leaderboards/run_policy_gate_official.sh smoke
```

```bash
GYRA_ATTEST="<your own statement>" bash eval/leaderboards/run_policy_gate_official.sh full
```

- It needs [bun](https://bun.sh). On Windows, use WSL or Git Bash.
- `full` runs the development split first and freezes thresholds, then sends the holdout once.
- **The attestation:** the harness requires a statement that nobody running it has opened a holdout case. Write it
  yourself, and only if it is true. This repository's scripts only ever load dev cases.
- **Using a better window:** if the dev sweep shows one, serve with it via
  `GYRA_SERVER_ARGS="--max-len 2048 --head-max-len 768"` and say so when you submit.
- **Untested:** the patch applies cleanly to commit 9e68b07 (checked), but the harness has not been run with it yet.
  Run `plan` and `smoke` before `full`.

How to get listed after that: [leaderboards/README.md](leaderboards/README.md#how-to-get-listed).

## 5. What each stage measures

| Stage | Benchmark | Question it answers | Compared against |
|---|---|---|---|
| `pg` | policy-gate dev split, 1,535 cases (`leaderboards/policy_gate_dev.py`) | Does Gyra flag the 24 risky-action predicates on real-shaped Claude Code / Codex tool calls? | Jev 1.13 and Clef Flash on the same dev split; the 24-model holdout board |
| `ts` | TraceStone, 2,200 test inputs (`leaderboards/tracestone.py`) | Injection in web content (WAInjectBench), unsafe agent trajectories (R-Judge), harmful requests (AgentHarm) | the study's 12 published models (Jev, Nimble-9B, GPT-4.1, Decider-2b, ProtectAI, PIGuard, Prompt Guard 2, WildGuard, Laya, …) |
| `inj` | NotInject, safe-guard, jailbreak, Gandalf, deepset, SPML, BIPIA, InjecAgent (`injection_sets/run.py`) | Injection recall (InjecAgent: attacker instructions inside tool responses, the hook's exact case), and false alarms on benign text full of trigger words | Laya, ProtectAI (+ Prompt Guard 2, vega-U, PIGuard) on the same texts |
| `pos` | 22 long documents × 4 injections × 3 positions (`injection_position/positions.py`) | Is an injection caught in the middle of a long tool output, and do security-themed docs cause false alarms? | the same readers, clipped / whole / windowed |
| `hook` | 67 shell commands (`hook_cases/run.py`), three passes: built-in, example policy, hardening policy | What the shipped hook actually does: ask, deny, warn or allow, interactive and headless | the expected outcome written next to each case |
| `own` | `eval/data` (`score.py`) | The original v0.1 suites (tool choice, command intent, success, injection, …) | Laya |

**Threshold:** 0.5 everywhere unless a column says otherwise. That is the policy-gate harness's fixed threshold,
the TraceStone protocol's, and the hook's default for injection.

**Policy-gate numbers:** the question texts in `policy_gate_dev.py` are byte-identical to what the harness sends.
Their sha256 matches the run manifests in the benchmark repository. The state builder follows `adapter.ts`, and
the metrics follow `metrics.ts`.

## 6. Files

| Path | What |
|---|---|
| `fetch_data.py` | pinned downloads into `eval/.data/` |
| `run_all.py` | the orchestrator (profiles, stages, smoke mode, timing) |
| `report.py` | builds `REPORT.md` and `report.json` from a run folder |
| `readers.py` | one interface over Gyra/Laya (clip, full, windows), vega-U and Hugging Face classifiers |
| `leaderboards/` | policy-gate dev reimplementation, official-run script and patch, TraceStone, Modal wrapper |
| `injection_sets/`, `injection_position/`, `hook_cases/` | the stage scripts |
| `scores/` | every run's outputs; `leaderboards/scores/` holds the first CPU runs (2026-12-16) |
