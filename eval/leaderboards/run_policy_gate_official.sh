#!/usr/bin/env bash
# Run Gyra through the policy-gate benchmark's OWN harness (agentapprove/decision-policy-rules), the way every model on
# its leaderboard was run. This is the only route to a number comparable with the published holdout table.
#
#   bash eval/leaderboards/run_policy_gate_official.sh plan      # what would run and what it costs (nothing sent)
#   bash eval/leaderboards/run_policy_gate_official.sh smoke     # a few dev cases end to end
#   GYRA_ATTEST="..." bash eval/leaderboards/run_policy_gate_official.sh full   # dev, then the sealed holdout
#
# Needs: bun (https://bun.sh), git, python with laya and torch, and `python eval/fetch_data.py` done first.
# On Windows, run it from WSL or Git Bash.
#
# The sealed holdout: `full` runs development first, freezes thresholds, then sends the holdout. The harness refuses
# to start without an attestation that nobody running it has opened a holdout case. Write it yourself, and only if
# it is true. This repository's scripts never read holdout cases (policy_gate_dev.py filters split == "dev").
#
# Options (environment):
#   GYRA_SERVER_ARGS   extra arguments for examples/gyra_server.py, e.g. "--max-len 2048 --head-max-len 768" to use
#                      the best window from the dev sweep (say which window you used when you submit)
#   QSETS              question sets (default: all four leaderboard texts)
#   NETWORK_NOTE       recorded in the run manifest (default: "local GPU server on loopback, one client")
set -euo pipefail
MODE="${1:-plan}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DATA="${GYRA_EVAL_DATA:-$ROOT/eval/.data}"
PG="$DATA/decision-policy-rules"
PATCH="$ROOT/eval/leaderboards/policy-gate-gyra-local.patch"
MODEL="${GYRA_MODEL_DIR:-$DATA/models/gyra}"
QSETS="${QSETS:-product-v1,product-text-state-preamble,author-opus-state-preamble,author-gpt6-state-preamble}"
NETWORK_NOTE="${NETWORK_NOTE:-local GPU server on loopback, one client}"
PORT=8765

[ -d "$PG" ] || { echo "No $PG: run 'python eval/fetch_data.py' first." >&2; exit 1; }
command -v bun >/dev/null || { echo "bun is not installed: https://bun.sh" >&2; exit 1; }
[ -d "$MODEL" ] || MODEL="RomanRG008/gyra"

cd "$PG"
if git apply --reverse --check "$PATCH" 2>/dev/null; then
  echo "patch already applied"
else
  git apply --check "$PATCH" && git apply "$PATCH" && echo "patch applied (adds provider gyra-local)"
fi
[ -d node_modules ] || bun install

ARGS=(--providers gyra-local --question-sets "$QSETS" --arms tool_only --no-truncated --no-probes)
if [ "$MODE" = "plan" ]; then
  bun rounds/r4/run.ts "${ARGS[@]}"
  exit 0
fi

# Start Gyra on loopback for the harness, and stop it on exit.
SERVER_LOG="$ROOT/eval/scores/official-server.log"
mkdir -p "$ROOT/eval/scores"
python "$ROOT/examples/gyra_server.py" --model "$MODEL" --port "$PORT" ${GYRA_SERVER_ARGS:-} > "$SERVER_LOG" 2>&1 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
for i in $(seq 1 120); do
  curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break
  kill -0 $SERVER 2>/dev/null || { echo "server exited; see $SERVER_LOG" >&2; exit 1; }
  sleep 2
done
echo "Gyra server up ($MODEL ${GYRA_SERVER_ARGS:-})"

case "$MODE" in
  smoke)
    bun rounds/r4/run.ts --execute --smoke "${ARGS[@]}" --network-note "$NETWORK_NOTE" ;;
  full)
    if [ -z "${GYRA_ATTEST:-}" ]; then
      echo "Set GYRA_ATTEST to your own statement that no one running this has opened any holdout case." >&2
      exit 1
    fi
    bun rounds/r4/run.ts --execute "${ARGS[@]}" --network-note "$NETWORK_NOTE" --attest-holdout-uninspected "$GYRA_ATTEST" ;;
  *)
    echo "usage: $0 plan|smoke|full" >&2; exit 2 ;;
esac

LATEST="$(ls -td rounds/r4/runs/*/ | head -1)"
DEST="$ROOT/eval/scores/official-$(basename "$LATEST")"
mkdir -p "$DEST"
cp "$LATEST"/*.md "$LATEST"/*.json "$DEST"/ 2>/dev/null || true
echo "Run folder: $PG/$LATEST"
echo "Copied the report and manifest to $DEST (raw records stay in the run folder; do not publish holdout records)."
