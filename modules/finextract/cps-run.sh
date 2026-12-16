#!/usr/bin/env bash
# FinExtract as a built-in CPS service.
#
#   modules/finextract/cps-run.sh start    create the venv if missing, start on 127.0.0.1:8091, wait for health
#   modules/finextract/cps-run.sh stop     stop it (TERM, then KILL after 15 s)
#   modules/finextract/cps-run.sh status   say whether it runs; exit 0 running, 3 stopped
#   modules/finextract/cps-run.sh health   exit 0 only when GET /health answers {"status":"ok","module":"finextract"}
#
# CPS's gateway routes /finextract/** here with StripPrefix=1, so the API is /api/v1/... and the
# health probe /health on this port. Loopback only: the gateway is the way in, as for every CPS
# service. The process runs with CPS_EMBEDDED=1, which makes it trust the X-Actor header CPS's
# gateway sets (see app/security/rbac.py); nothing else turns that on.
#
# Environment (all optional):
#   HELIX_DATA_DIR        CPS's data root (default <repo>/data); this module keeps its SQLite
#                         database and object store in $HELIX_DATA_DIR/finextract/
#   CPS_FINEXTRACT_PORT   listen port (default 8091 — the port the gateway route names)
#   PYTHON                interpreter used to create the venv (default: the newest python3 >= 3.11)
#
# The venv gets the module and its core dependencies only (`pip install -e .`): native PDFs are read
# from their text layer with PyMuPDF, the LLM is the offline stub and OCR is the stub (config.toml).
# The heavy docling / paddleocr extras are not installed. Installing needs the package index once;
# running needs no network.
set -euo pipefail

MODULE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$MODULE_DIR/../.." && pwd)"
HOST=127.0.0.1
PORT="${CPS_FINEXTRACT_PORT:-8091}"
VENV="$MODULE_DIR/.venv"
LOG=/tmp/cps-finextract.log
PIDFILE=/tmp/cps-finextract.pid
STAMP="$VENV/.cps-install-stamp"
HEALTH_URL="http://$HOST:$PORT/health"

DATA_ROOT="${HELIX_DATA_DIR:-$REPO_ROOT/data}"
case "$DATA_ROOT" in
  /*) ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_ROOT" ;;   # a relative HELIX_DATA_DIR is CPS's, i.e. from the repo root
esac
DATA_DIR="$DATA_ROOT/finextract"

pick_python() {
  local c
  for c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3; do
    [ -n "$c" ] || continue
    command -v "$c" >/dev/null 2>&1 || continue
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

install_fingerprint() {
  # Reinstall when the dependency list changes, not on every start.
  "$VENV/bin/python" - "$MODULE_DIR/pyproject.toml" <<'PY'
import hashlib, sys
print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())
PY
}

ensure_venv() {
  if [ ! -x "$VENV/bin/python" ]; then
    local py
    py="$(pick_python)" || { echo "cps-run: FinExtract needs Python >= 3.11 (set PYTHON=...)" >&2; exit 1; }
    echo "cps-run: creating venv at $VENV with $py"
    "$py" -m venv "$VENV"
  fi
  local want have=""
  want="$(install_fingerprint)"
  [ -f "$STAMP" ] && have="$(cat "$STAMP")"
  if [ "$want" != "$have" ] || ! "$VENV/bin/python" -c 'import app, fastapi, uvicorn, fitz, sqlalchemy' >/dev/null 2>&1; then
    echo "cps-run: installing finextract (core dependencies only) into $VENV — pip output in $LOG"
    echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) cps-run install" >> "$LOG"
    if ! { "$VENV/bin/python" -m pip install --quiet --upgrade pip \
           && (cd "$MODULE_DIR" && "$VENV/bin/python" -m pip install --quiet -e .); } >> "$LOG" 2>&1; then
      echo "cps-run: installing into $VENV failed; last log lines:" >&2
      tail -n 30 "$LOG" >&2 || true
      exit 1
    fi
    echo "$want" > "$STAMP"
  fi
}

running_pid() {
  # The pid in the pid file, only while that pid is still OUR uvicorn (a reused pid is not).
  [ -f "$PIDFILE" ] || return 1
  local pid
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || return 1
  ps -p "$pid" -o args= 2>/dev/null | grep -q "uvicorn app.main:app" || return 1
  echo "$pid"
}

port_in_use() {
  (exec 3<>"/dev/tcp/$HOST/$PORT") 2>/dev/null
}

healthy() {
  local body
  body="$(curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null)" || return 1
  echo "$body" | grep -q '"status":"ok"' && echo "$body" | grep -q '"module":"finextract"'
}

cmd_start() {
  local pid
  if pid="$(running_pid)"; then
    echo "cps-run: finextract already running (pid $pid) on $HOST:$PORT"
    return 0
  fi
  if port_in_use; then
    echo "cps-run: $HOST:$PORT is already in use by another process; not starting" >&2
    exit 1
  fi
  ensure_venv
  mkdir -p "$DATA_DIR/object_store"
  echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) cps-run start: $HOST:$PORT data=$DATA_DIR" >> "$LOG"
  (
    cd "$MODULE_DIR"
    export CPS_EMBEDDED=1
    export FINEX_DATABASE_URL="sqlite:///$DATA_DIR/finextract.db"
    export FINEX_OBJECT_STORE_ROOT="$DATA_DIR/object_store"
    # Nothing at run time may download a model.
    export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
    nohup "$VENV/bin/python" -m uvicorn app.main:app --host "$HOST" --port "$PORT" \
      >> "$LOG" 2>&1 < /dev/null &
    echo $! > "$PIDFILE"
  )
  pid="$(cat "$PIDFILE")"
  local i
  for i in $(seq 1 90); do
    if healthy; then
      echo "cps-run: finextract up (pid $pid) — $HEALTH_URL — log $LOG — data $DATA_DIR"
      return 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "cps-run: finextract exited during startup; last log lines:" >&2
      tail -n 30 "$LOG" >&2 || true
      rm -f "$PIDFILE"
      exit 1
    fi
    sleep 1
  done
  echo "cps-run: finextract (pid $pid) did not answer $HEALTH_URL within 90 s; see $LOG" >&2
  exit 1
}

cmd_stop() {
  local pid
  if ! pid="$(running_pid)"; then
    rm -f "$PIDFILE"
    echo "cps-run: finextract not running"
    return 0
  fi
  kill -TERM "$pid" 2>/dev/null || true
  local i
  for i in $(seq 1 15); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -KILL "$pid" 2>/dev/null || true
  fi
  rm -f "$PIDFILE"
  echo "cps-run: finextract stopped (pid $pid)"
}

cmd_status() {
  local pid
  if pid="$(running_pid)"; then
    if healthy; then
      echo "finextract: running (pid $pid), healthy at $HEALTH_URL, data $DATA_DIR"
    else
      echo "finextract: running (pid $pid), NOT answering $HEALTH_URL"
    fi
    return 0
  fi
  echo "finextract: stopped"
  return 3
}

cmd_health() {
  if healthy; then
    echo "finextract: healthy ($HEALTH_URL)"
    return 0
  fi
  echo "finextract: not healthy ($HEALTH_URL)" >&2
  return 1
}

case "${1:-}" in
  start)  cmd_start ;;
  stop)   cmd_stop ;;
  status) cmd_status ;;
  health) cmd_health ;;
  *) echo "usage: $0 {start|stop|status|health}" >&2; exit 2 ;;
esac
