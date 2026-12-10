#!/usr/bin/env bash
# Starts the stack the walkthrough video is recorded against: the scripted provider on 127.0.0.1:18995, every
# service on a fresh data directory with its AI capabilities pointed at that provider, and the Vite dev server.
#   bash scripts/video/run_stack.sh <data-dir> [capture.jsonl]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DATA="${1:?data dir}"; CAPTURE="${2:-$DATA/../prompts.jsonl}"
mkdir -p "$DATA"
cd "$ROOT"
if ! curl -s -o /dev/null --max-time 2 http://127.0.0.1:18995/; then
  setsid nohup python3 scripts/video/scripted_llm.py --port 18995 --capture "$CAPTURE" >"$DATA/../stub.log" 2>&1 < /dev/null &
  sleep 1
fi
export HELIX_DATA_DIR="$DATA"
export HELIX_LLM_PROVIDER=openai HELIX_LLM_BASE_URL=http://127.0.0.1:18995 HELIX_LLM_MODEL=credit-llm \
       HELIX_LLM_API_KEY=scripted-key HELIX_LLM_MODEL_LABEL=credit-llm
bash scripts/run-all.sh
if ! curl -s -o /dev/null --max-time 2 http://127.0.0.1:5173/; then
  (cd frontend && setsid nohup npx vite --port 5173 --host 127.0.0.1 --strictPort >"$DATA/../vite.log" 2>&1 < /dev/null &)
fi
for i in $(seq 1 60); do curl -s -o /dev/null --max-time 2 http://127.0.0.1:5173/ && break; sleep 1; done
echo "video stack up on $DATA"
