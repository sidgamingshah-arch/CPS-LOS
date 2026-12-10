#!/usr/bin/env bash
# Build the offline HTML copy of the app (docs/DEMO-USER-MANUAL.md §0.1) from a recording of the manual's case.
#
#   1. on a live stack seeded with scripts/seed_demo_data.py, record the case:
#        node docs/demo-case/manual_walkthrough.mjs --record=/path/recording.json
#   2. build the copy:
#        bash docs/demo-case/offline/build_offline_app.sh /path/recording.json [out.html]
#   3. prove the manual works on it:
#        node docs/demo-case/manual_walkthrough.mjs --app=out.html
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
REC="${1:?usage: build_offline_app.sh <recording.json> [out.html]}"
OUT="${2:-$ROOT/docs/demo-case/offline/helix-demo-app.html}"
( cd "$ROOT/frontend" && npm run -s build )
python3 "$ROOT/docs/demo-case/offline/assemble_offline_app.py" "$ROOT/frontend/dist" "$REC" "$OUT"
