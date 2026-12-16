# Changelog

## Unreleased

- `examples/gyra_server.py`: Jev-compatible `POST /v1/systemone` (strict Jev response shape), `GET /health`,
  optional bearer key (`--api-key` / `GYRA_API_KEY`; required for a non-loopback bind), `--max-len` / `--head-max-len`,
  and a log line plus an `X-Gyra-State-Tokens-Dropped` header when a state is cut to fit the window
- User-written policy for the hook (`~/.gyra/policy.json` or `GYRA_POLICY`; `harness/gyra_policy.py`): model rules
  with definitions, examples and counterexamples asked alongside the built-in questions, regex patterns that hold
  when the server is down, and protected paths
- The hook asks before the agent edits its own guardrails (hook files, the policy, Claude Code / Codex settings and
  hook files), from both the shell and Claude Code's Write/Edit tools; the installer now registers the hook for those
  tools
- Hugging Face card: `library_name: laya`, so loads are counted (Laya's registered counter is `rl_agent_config.json`,
  which every `laya.load` fetches), plus `pipeline_tag` and discovery tags
- `eval/leaderboards/`: Gyra on the policy-gate benchmark (development split) and TraceStone, and a provider patch for
  the policy-gate harness

## v0.2 — 2026-09-26

- Destructive-command detection rewritten (intent-based) and generalized
- Success/test-failure detection ~98–100%
- Injection recovered (BIPIA 75.7)
- Ships with the deterministic rule layer (`harness/gyra_rules.py`) — run the model WITH the rules, not alone
