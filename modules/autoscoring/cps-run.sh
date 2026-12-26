#!/usr/bin/env bash
# CPS launcher for the Auto-scoring workbench (python3 -m api), in CPS embedded mode.
#
#   modules/autoscoring/cps-run.sh start     start in the background, wait until healthy
#   modules/autoscoring/cps-run.sh stop      stop it (SIGTERM, then SIGKILL after 10s)
#   modules/autoscoring/cps-run.sh restart   stop, then start
#   modules/autoscoring/cps-run.sh status    exit 0 if running, 3 if not
#   modules/autoscoring/cps-run.sh health    exit 0 only when GET /api/health answers ok
#
# Serves on 127.0.0.1:8093. The CPS gateway routes /autoscoring/** here with StripPrefix=1,
# so /autoscoring/api/health reaches /api/health.
#
# Embedded mode (CPS_EMBEDDED=1, set here): a request carrying X-Actor is authenticated as
# that principal with no session or CSRF, as every CPS service trusts X-Actor; roles come
# from X-CPS-Roles (analyst|approver|admin), default analyst. Role checks and the four-eyes
# rule on overrides still apply to that principal. Without X-Actor, session auth applies.
#
# Environment (all optional):
#   HELIX_DATA_DIR                 data root; db at $HELIX_DATA_DIR/autoscoring/workbench.db
#                                  (default <repo>/data, as scripts/run-all.sh uses)
#   AUTOSCORING_PORT               default 8093. 8080-8089 and 5173 belong to CPS: refused.
#   AUTOSCORING_HOST               bind address, default 127.0.0.1 (0.0.0.0 inside a container)
#   AUTOSCORING_DB                 overrides the db path
#   AUTOSCORING_LOG                default /tmp/cps-autoscoring.log (created mode 600: the first
#                                  start prints one-time dev-account passwords into it)
#   AUTOSCORING_PID_FILE           default /tmp/cps-autoscoring.pid
#                                  (on a port other than 8093: /tmp/cps-autoscoring-<port>.{log,pid})
#   AUTOSCORING_LLM                fixture (default, offline scripted client: answers 5 corporate
#                                  parameter codes only) | anthropic (LIVE, needs
#                                  ANTHROPIC_API_KEY; real calls, real cost) | none (assess -> 501)
#                                  | openai-compatible (an OpenAI-compatible server the bank runs,
#                                  on an approved host only; OFF unless chosen)
#   AUTOSCORING_MODEL              model id for AUTOSCORING_LLM=anthropic
#   AUTOSCORING_LLM_BASE_URL       openai-compatible: the server's base URL, ending /v1 (required)
#   AUTOSCORING_LLM_MODEL          openai-compatible: the server's model name, sent in the request
#                                  body only (required)
#   AUTOSCORING_LLM_MODEL_LABEL    openai-compatible: the label every record carries (required)
#   AUTOSCORING_LLM_API_KEY        openai-compatible: optional bearer, never printed
#   AUTOSCORING_LLM_CA_BUNDLE      openai-compatible: optional CA bundle for https
#   AUTOSCORING_LLM_TIMEOUT_SECONDS openai-compatible: per call, default 60
#   AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS  hosts the openai-compatible client may call (exact
#                                  match), default localhost,127.0.0.1,::1
#   AUTOSCORING_SEARCH             none (default; research -> 501) | fixtures (offline scripted)
#   CPS_AUTOSCORING_ALLOWED_HOSTS  Host names answered, default localhost,127.0.0.1,::1,[::1],autoscoring
#   CPS_AUTOSCORING_DEFAULT_ROLES  roles for an X-Actor with no X-CPS-Roles, default analyst
#   AUTOSCORING_START_TIMEOUT      seconds to wait for health on start, default 60
#   PYTHON                         interpreter, default python3 (stdlib only, >= 3.8)
set -euo pipefail

MODULE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$MODULE_DIR/../.." && pwd)"
HELIX_DATA_DIR="${HELIX_DATA_DIR:-$REPO_ROOT/data}"
HOST="${AUTOSCORING_HOST:-127.0.0.1}"
PORT="${AUTOSCORING_PORT:-8093}"
DB="${AUTOSCORING_DB:-$HELIX_DATA_DIR/autoscoring/workbench.db}"
# Per-port defaults off 8093, so a second instance can never share (and clobber) the pid
# file of the first.
if [ "$PORT" = "8093" ]; then RUN_NAME=cps-autoscoring; else RUN_NAME="cps-autoscoring-$PORT"; fi
LOG="${AUTOSCORING_LOG:-/tmp/$RUN_NAME.log}"
PID_FILE="${AUTOSCORING_PID_FILE:-/tmp/$RUN_NAME.pid}"
LLM="${AUTOSCORING_LLM:-fixture}"
SEARCH="${AUTOSCORING_SEARCH:-none}"
export AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS="${AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127.0.0.1,::1}"
START_TIMEOUT="${AUTOSCORING_START_TIMEOUT:-60}"
PYTHON="${PYTHON:-python3}"

case "$HOST" in
  0.0.0.0|::|"") PROBE_HOST=127.0.0.1 ;;
  *) PROBE_HOST="$HOST" ;;
esac
HEALTH_URL="http://$PROBE_HOST:$PORT/api/health"

die() { echo "cps-run.sh: $*" >&2; exit 1; }

check_port() {
  [[ "$PORT" =~ ^[0-9]+$ ]] || die "AUTOSCORING_PORT=$PORT is not a port number"
  if { [ "$PORT" -ge 8080 ] && [ "$PORT" -le 8089 ]; } || [ "$PORT" -eq 5173 ]; then
    die "port $PORT belongs to the CPS stack (8080-8089, 5173). Use 8093."
  fi
}

# GET /api/health, bypassing any HTTP(S)_PROXY in the environment (a loopback probe must
# never be sent to a proxy). Exit 0 only on HTTP 200 with status "ok".
probe() {
  "$PYTHON" - "$HEALTH_URL" <<'PY'
import json, sys, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(sys.argv[1], timeout=3) as response:
        body = json.load(response)
        ok = response.status == 200 and body.get("status") == "ok"
except Exception:
    ok = False
sys.exit(0 if ok else 1)
PY
}

# Prints the pid in $PID_FILE. Returns 0 when it is this instance (alive, `-m api` on
# $PORT), 1 when there is no pid file or its process is gone (stale: safe to delete), and
# 2 when it names a LIVE process that is not this instance -- a recycled pid, or another
# instance sharing the file. Case 2 is never deleted and never signalled.
pid_state() {
  [ -f "$PID_FILE" ] || return 1
  local pid cmdline
  pid="$(tr -dc '0-9' < "$PID_FILE")"
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  echo "$pid"
  cmdline="$(ps -p "$pid" -o args= 2>/dev/null || true)"
  [[ "$cmdline" == *"-m api "*"--port $PORT "* ]] || return 2
  return 0
}

foreign_pid() {
  die "$PID_FILE names live pid $1, which is not autoscoring on port $PORT. Not touching it; set AUTOSCORING_PID_FILE."
}

start() {
  check_port
  local pid rc=0
  pid="$(pid_state)" || rc=$?
  case "$rc" in
    0) echo "autoscoring already running (pid $pid) on $HOST:$PORT"; return 0 ;;
    2) foreign_pid "$pid" ;;
  esac
  rm -f "$PID_FILE"
  if probe; then
    die "something already answers $HEALTH_URL but was not started by this script (no live pid in $PID_FILE)"
  fi
  command -v "$PYTHON" >/dev/null || die "$PYTHON not found"

  local args=(-u -m api --host "$HOST" --port "$PORT" --db "$DB" --cps-embedded)
  if [ ! -f "$DB" ]; then
    args+=(--seed)            # first start: load the fixture case + one-time dev accounts
  fi
  case "$LLM" in
    fixture) args+=(--fixture-llm) ;;
    anthropic)
      [ -n "${ANTHROPIC_API_KEY:-}" ] || die "AUTOSCORING_LLM=anthropic needs ANTHROPIC_API_KEY"
      args+=(--anthropic)
      if [ -n "${AUTOSCORING_MODEL:-}" ]; then args+=(--model "$AUTOSCORING_MODEL"); fi ;;
    openai-compatible)
      [ -n "${AUTOSCORING_LLM_BASE_URL:-}" ] || die "AUTOSCORING_LLM=openai-compatible needs AUTOSCORING_LLM_BASE_URL"
      args+=(--openai-compatible) ;;
    none) ;;
    *) die "AUTOSCORING_LLM=$LLM: use fixture, anthropic, openai-compatible or none" ;;
  esac
  case "$SEARCH" in
    fixtures) args+=(--web-fixtures) ;;
    none) ;;
    *) die "AUTOSCORING_SEARCH=$SEARCH: use none or fixtures" ;;
  esac

  mkdir -p "$(dirname "$DB")"
  (umask 077; : >> "$LOG")
  chmod 600 "$LOG" 2>/dev/null || true
  echo "starting autoscoring on $HOST:$PORT (db $DB, llm $LLM, log $LOG)"
  (
    cd "$MODULE_DIR"
    CPS_EMBEDDED=1 exec nohup "$PYTHON" "${args[@]}" >> "$LOG" 2>&1 < /dev/null
  ) &
  echo $! > "$PID_FILE"

  local waited=0
  while [ "$waited" -lt "$START_TIMEOUT" ]; do
    if probe; then
      echo "autoscoring UP (pid $(cat "$PID_FILE")) -> $HEALTH_URL"
      return 0
    fi
    if ! kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      rm -f "$PID_FILE"
      echo "autoscoring exited during start; last log lines:" >&2
      tail -n 20 "$LOG" >&2 || true
      exit 1
    fi
    sleep 1
    waited=$((waited + 1))
  done
  echo "autoscoring did not answer $HEALTH_URL within ${START_TIMEOUT}s; see $LOG" >&2
  exit 1
}

stop() {
  local pid rc=0
  pid="$(pid_state)" || rc=$?
  case "$rc" in
    1) rm -f "$PID_FILE"; echo "autoscoring not running"; return 0 ;;
    2) foreign_pid "$pid" ;;
  esac
  kill -TERM "$pid" 2>/dev/null || true
  local waited=0
  while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt 10 ]; do
    sleep 1
    waited=$((waited + 1))
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -KILL "$pid" 2>/dev/null || true
  fi
  rm -f "$PID_FILE"
  echo "autoscoring stopped (pid $pid)"
}

status() {
  local pid rc=0
  pid="$(pid_state)" || rc=$?
  if [ "$rc" -eq 0 ]; then
    if probe; then
      echo "autoscoring running (pid $pid) on $HOST:$PORT, healthy"
    else
      echo "autoscoring running (pid $pid) on $HOST:$PORT, NOT answering health"
    fi
    return 0
  fi
  if [ "$rc" -eq 2 ]; then
    echo "autoscoring not running; $PID_FILE names live pid $pid, which is something else"
  else
    echo "autoscoring stopped"
  fi
  return 3
}

health() {
  if probe; then
    echo "ok $HEALTH_URL"
    return 0
  fi
  echo "DOWN $HEALTH_URL" >&2
  return 1
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  health) health ;;
  *) echo "usage: $0 {start|stop|restart|status|health}" >&2; exit 2 ;;
esac
