#!/usr/bin/env bash
# =============================================================================
#  AI CAM (cam-platform) as a built-in CPS module.
#
#    modules/ai-cam/cps-run.sh start    # venv if missing, then the stack in the background
#    modules/ai-cam/cps-run.sh stop
#    modules/ai-cam/cps-run.sh status   # supervisor + every service; exit 0 only when all up
#    modules/ai-cam/cps-run.sh health   # exit 0 only when the gateway and all 10 services answer
#
#  Topology: AI CAM's own gateway on 127.0.0.1:8092 (CPS's gateway routes /aicam/**
#  to it with StripPrefix=1), its ten services on 8101-8110. Ports 8080-8089 and
#  5173 belong to the CPS stack and are refused. Every port moves by environment:
#  CAM_GATEWAY_PORT, CAM_AUTH_PORT, CAM_MASTER_CONFIG_PORT, CAM_DOCUMENT_PORT,
#  CAM_TAGGING_PORT, CAM_ORCHESTRATION_PORT, CAM_GENAI_PORT, CAM_OUTPUT_PORT,
#  CAM_AUDIT_PORT, CAM_RULES_PORT, CAM_RETRIEVAL_PORT; CAM_BIND_HOST is the interface.
#
#  CPS embedded mode (CPS_EMBEDDED=1, always set here): a request carrying X-Actor
#  from the CPS gateway is authenticated as that principal, roles from the optional
#  X-CPS-Roles header (default analyst). See src/cam/common/embedded.py.
#
#  Data:    ${HELIX_DATA_DIR:-<repo>/data}/aicam/   (AICAM_DATA_DIR overrides)
#  Logs:    /tmp/cps-aicam.log (supervisor), /tmp/cps-aicam-<service>.log, /tmp/cps-aicam-install.log
#  Pid:     /tmp/cps-aicam.pid (the supervisor; it leads its own process group)
#  Secret:  CAM_JWT_SECRET if set (>= 32 chars, not a published value), else one is
#           generated once into <data>/.jwt-secret (mode 600, never committed).
#  Model:   offline by default: CAM_LLM_PROVIDER=mock, CAM_GENAI_EMBED_PROVIDER=mock.
#           A real provider only by explicit config (environment or the git-ignored
#           modules/ai-cam/.env.cps, KEY=VALUE lines; the environment wins).
#  Extras:  AICAM_PIP_EXTRAS=anthropic (etc.) installs a provider's SDK into the venv.
# =============================================================================
set -euo pipefail

MODULE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$MODULE_DIR/../.." && pwd)"

die() { echo "cps-run: $1" >&2; exit "${2:-1}"; }

# ---- optional operator config: KEY=VALUE lines; a variable already in the
#      environment is never overridden by the file --------------------------------
AICAM_ENV_FILE="${AICAM_ENV_FILE:-$MODULE_DIR/.env.cps}"
if [ -f "$AICAM_ENV_FILE" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line#"${line%%[![:space:]]*}"}"
    case "$line" in ''|'#'*) continue ;; esac
    key="${line%%=*}"; value="${line#*=}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    value="${value%\"}"; value="${value#\"}"; value="${value%\'}"; value="${value#\'}"
    [ -n "${!key+x}" ] || export "$key=$value"
  done < "$AICAM_ENV_FILE"
fi

HELIX_DATA_DIR="${HELIX_DATA_DIR:-$REPO_ROOT/data}"
AICAM_DATA_DIR="${AICAM_DATA_DIR:-$HELIX_DATA_DIR/aicam}"
AICAM_LOG_DIR="${AICAM_LOG_DIR:-/tmp}"
SUPERVISOR_LOG="$AICAM_LOG_DIR/cps-aicam.log"
INSTALL_LOG="$AICAM_LOG_DIR/cps-aicam-install.log"
PID_FILE="${AICAM_PID_FILE:-/tmp/cps-aicam.pid}"
VENV="$MODULE_DIR/.venv"
PY="$VENV/bin/python"
LOCK="$MODULE_DIR/deploy/requirements.lock.txt"

# ---- ports (scripts/run_stack.py SERVICE_TABLE reads the same variables) ---------
export CAM_GATEWAY_PORT="${CAM_GATEWAY_PORT:-8092}"
export CAM_BIND_HOST="${CAM_BIND_HOST:-127.0.0.1}"
SERVICE_NAMES=(auth master-config document tagging orchestration genai output audit rules retrieval)
SERVICE_PORT_VARS=(CAM_AUTH_PORT CAM_MASTER_CONFIG_PORT CAM_DOCUMENT_PORT CAM_TAGGING_PORT
                   CAM_ORCHESTRATION_PORT CAM_GENAI_PORT CAM_OUTPUT_PORT CAM_AUDIT_PORT
                   CAM_RULES_PORT CAM_RETRIEVAL_PORT)
SERVICE_PORT_DEFAULTS=(8101 8102 8103 8104 8105 8106 8107 8108 8109 8110)
for i in "${!SERVICE_PORT_VARS[@]}"; do
  var="${SERVICE_PORT_VARS[$i]}"
  export "$var=${!var:-${SERVICE_PORT_DEFAULTS[$i]}}"
done
case "$CAM_BIND_HOST" in 0.0.0.0|::|localhost) CONNECT_HOST=127.0.0.1 ;; *) CONNECT_HOST="$CAM_BIND_HOST" ;; esac
GATEWAY_URL="http://$CONNECT_HOST:$CAM_GATEWAY_PORT"

all_ports() {
  echo "$CAM_GATEWAY_PORT"
  for var in "${SERVICE_PORT_VARS[@]}"; do echo "${!var}"; done
}

check_ports() {
  local port
  for port in $(all_ports); do
    [[ "$port" =~ ^[0-9]+$ ]] && [ "$port" -ge 1 ] && [ "$port" -le 65535 ] \
      || die "port '$port' is not a port number" 78
    if { [ "$port" -ge 8080 ] && [ "$port" -le 8089 ]; } || [ "$port" -eq 5173 ]; then
      die "port $port belongs to the CPS stack (8080-8089, 5173); move it with its CAM_*_PORT variable" 78
    fi
    if (: </dev/tcp/"$CONNECT_HOST"/"$port") 2>/dev/null; then
      die "port $port is already in use; '$0 stop' clears an AI CAM left running, or move it with its CAM_*_PORT variable" 78
    fi
  done
}

# ---- venv -----------------------------------------------------------------------
pick_python() {
  local c
  for c in "${AICAM_PYTHON:-}" python3.11 python3.12 python3.13 python3; do
    [ -n "$c" ] && command -v "$c" >/dev/null 2>&1 || continue
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}

deps_stamp() {
  { cat "$MODULE_DIR/pyproject.toml" "$LOCK"; echo "extras=${AICAM_PIP_EXTRAS:-}"; } \
    | sha256sum | cut -d' ' -f1
}

ensure_venv() {
  local stamp target base
  stamp="$(deps_stamp)"
  if [ -x "$PY" ] && [ "$(cat "$VENV/.cps-deps" 2>/dev/null || true)" = "$stamp" ]; then
    return 0
  fi
  if [ ! -x "$PY" ]; then
    base="$(pick_python)" || die "Python 3.11+ was not found on PATH (set AICAM_PYTHON)"
    echo "• creating $VENV with $base"
    "$base" -m venv "$VENV"
  fi
  # The CORE dependencies only, each pinned to the version the deployment lock
  # names. Not `-r` the whole lock: it carries every optional backend, among them
  # tiktoken (which downloads its encoding on first use), litellm, opik and
  # sentry-sdk, none of which an offline mock-provider run should hold.
  target="$MODULE_DIR"
  [ -n "${AICAM_PIP_EXTRAS:-}" ] && target="$MODULE_DIR[$AICAM_PIP_EXTRAS]"
  echo "• installing AI CAM into the venv (pinned by deploy/requirements.lock.txt; log $INSTALL_LOG)"
  if ! "$PY" -m pip install --disable-pip-version-check -q -c "$LOCK" -e "$target" \
        >"$INSTALL_LOG" 2>&1; then
    tail -n 30 "$INSTALL_LOG" >&2
    die "pip install failed (see $INSTALL_LOG)"
  fi
  echo "$stamp" > "$VENV/.cps-deps"
}

# ---- signing secret -------------------------------------------------------------
resolve_secret() {
  if [ -n "${CAM_JWT_SECRET:-}" ]; then
    case "$CAM_JWT_SECRET" in
      dev-only-secret-do-not-use-in-production|change-me|changeme|test-secret|secret)
        die "CAM_JWT_SECRET is a published placeholder; unset it to have one generated" 78 ;;
    esac
    [ "${#CAM_JWT_SECRET}" -ge 32 ] || die "CAM_JWT_SECRET must be at least 32 characters" 78
    export CAM_JWT_SECRET
    return 0
  fi
  local file="${CAM_JWT_SECRET_FILE:-$AICAM_DATA_DIR/.jwt-secret}"
  if [ ! -s "$file" ]; then
    mkdir -p "$(dirname "$file")"
    ( umask 077
      "$PY" -c 'import secrets; print(secrets.token_urlsafe(48))' > "$file.tmp"
      mv "$file.tmp" "$file" )
    echo "• generated a signing secret in $file (mode 600)"
  fi
  CAM_JWT_SECRET="$(cat "$file")"
  export CAM_JWT_SECRET
}

# ---- what every service is started with -----------------------------------------
export_runtime() {
  export CPS_EMBEDDED=1
  # Developer mode seeds walkthrough accounts on a published password and accepts
  # the built-in signing key. Never as a CPS module, whatever the shell says.
  export CAM_DEV_MODE=false
  # offline unless configured otherwise, explicitly
  export CAM_LLM_PROVIDER="${CAM_LLM_PROVIDER:-mock}"
  export CAM_GENAI_EMBED_PROVIDER="${CAM_GENAI_EMBED_PROVIDER:-mock}"
  # the hosts the settings API may point a model / embedding endpoint at (exact hosts; loopback unless listed)
  export CAM_LLM_EGRESS_ALLOWED_HOSTS="${CAM_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127.0.0.1,::1}"
  export CAM_RETRIEVAL_DEMO_CLEAR_ALL="${CAM_RETRIEVAL_DEMO_CLEAR_ALL:-false}"
  export CAM_OCR_ENABLED="${CAM_OCR_ENABLED:-false}"
  export CAM_AV_ICAP_ENABLED="${CAM_AV_ICAP_ENABLED:-false}"
  export CAM_BLOB_BACKEND="${CAM_BLOB_BACKEND:-local}"
  export CAM_RETRIEVAL_BACKEND="${CAM_RETRIEVAL_BACKEND:-local}"
  export CAM_LOG_LEVEL="${CAM_LOG_LEVEL:-info}"
  export PYTHONUNBUFFERED=1
}

# ---- process control ------------------------------------------------------------
supervisor_pid() { cat "$PID_FILE" 2>/dev/null || true; }

is_running() {
  local pid; pid="$(supervisor_pid)"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null \
    && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "scripts/run_stack.py"
}

http_ok() {
  curl --noproxy '*' -fsS -o /dev/null -m 3 "$1" 2>/dev/null
}

# health [quiet]: 0 only when the gateway's /health and every service's /healthz answer 200
cmd_health() {
  local quiet="${1:-}" failed=0 i var
  if http_ok "$GATEWAY_URL/health"; then
    [ -n "$quiet" ] || echo "  up    gateway        :$CAM_GATEWAY_PORT  $GATEWAY_URL/health"
  else
    [ -n "$quiet" ] || echo "  DOWN  gateway        :$CAM_GATEWAY_PORT  $GATEWAY_URL/health"
    failed=1
  fi
  for i in "${!SERVICE_NAMES[@]}"; do
    var="${SERVICE_PORT_VARS[$i]}"
    if http_ok "http://$CONNECT_HOST:${!var}/healthz"; then
      [ -n "$quiet" ] || printf '  up    %-14s :%s\n' "${SERVICE_NAMES[$i]}" "${!var}"
    else
      [ -n "$quiet" ] || printf '  DOWN  %-14s :%s\n' "${SERVICE_NAMES[$i]}" "${!var}"
      failed=1
    fi
  done
  return "$failed"
}

# any uvicorn this module's venv started on one of its ports, supervisor or not
stragglers() {
  local port
  for port in $(all_ports); do
    command pgrep -f "$VENV/bin/python -m uvicorn cam\.[a-z_.]+:app --port $port( |\$)" || true
  done
}

cmd_stop() {
  local pid pgid waited=0 left
  pid="$(supervisor_pid)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ' || true)"
    echo "• stopping AI CAM (supervisor pid $pid)"
    kill -TERM "$pid" 2>/dev/null || true          # run_stack stops its services on SIGTERM
    while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt 30 ]; do sleep 1; waited=$((waited + 1)); done
    if [ -n "$pgid" ] && [ "$pgid" = "$pid" ]; then
      kill -TERM -- "-$pgid" 2>/dev/null || true   # its own process group, if anything is left
    fi
    kill -KILL "$pid" 2>/dev/null || true
  fi
  left="$(stragglers)"
  if [ -n "$left" ]; then
    echo "• stopping leftover AI CAM services: $(echo $left)"
    kill -TERM $left 2>/dev/null || true
    sleep 2
    left="$(stragglers)"
    [ -z "$left" ] || kill -KILL $left 2>/dev/null || true
  fi
  rm -f "$PID_FILE"
  echo "AI CAM stopped"
}

cmd_start() {
  if is_running; then
    echo "AI CAM is already running (supervisor pid $(supervisor_pid)), gateway $GATEWAY_URL"
    cmd_health
    return
  fi
  rm -f "$PID_FILE"
  [ -z "$(stragglers)" ] || die "AI CAM services are running without a supervisor; run '$0 stop' first"
  check_ports
  mkdir -p "$AICAM_DATA_DIR" "$AICAM_LOG_DIR"
  chmod 700 "$AICAM_DATA_DIR"
  ensure_venv
  resolve_secret
  export_runtime

  echo "• starting AI CAM: gateway $GATEWAY_URL, services :${CAM_AUTH_PORT}-:${CAM_RETRIEVAL_PORT}"
  echo "  data $AICAM_DATA_DIR · logs $SUPERVISOR_LOG, $AICAM_LOG_DIR/cps-aicam-<service>.log"
  echo "  model provider '$CAM_LLM_PROVIDER', embeddings '$CAM_GENAI_EMBED_PROVIDER' · CPS embedded mode on"
  local launcher=()
  command -v setsid >/dev/null 2>&1 && launcher=(setsid)
  ( cd "$MODULE_DIR" && exec nohup ${launcher[@]+"${launcher[@]}"} "$PY" scripts/run_stack.py \
      --data-dir "$AICAM_DATA_DIR" --log-dir "$AICAM_LOG_DIR" --log-prefix "cps-aicam-" \
      >"$SUPERVISOR_LOG" 2>&1 </dev/null ) &
  echo $! > "$PID_FILE"

  local deadline=$((SECONDS + ${AICAM_START_TIMEOUT:-180}))
  until cmd_health quiet; do
    if ! kill -0 "$(supervisor_pid)" 2>/dev/null; then
      echo "AI CAM exited during startup. $SUPERVISOR_LOG:" >&2
      tail -n 40 "$SUPERVISOR_LOG" >&2 || true
      rm -f "$PID_FILE"
      exit 1
    fi
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "AI CAM did not become healthy within ${AICAM_START_TIMEOUT:-180}s. $SUPERVISOR_LOG:" >&2
      tail -n 40 "$SUPERVISOR_LOG" >&2 || true
      cmd_stop
      exit 1
    fi
    sleep 1
  done
  echo "AI CAM is up (supervisor pid $(supervisor_pid)): $GATEWAY_URL/health"
}

cmd_status() {
  if is_running; then
    echo "AI CAM supervisor: running (pid $(supervisor_pid)), gateway $GATEWAY_URL"
  else
    echo "AI CAM supervisor: not running"
  fi
  if cmd_health; then return 0; fi
  is_running && return 1 || return 3
}

case "${1:-}" in
  start)  cmd_start ;;
  stop)   cmd_stop ;;
  status) cmd_status ;;
  health) cmd_health ;;
  *) echo "usage: $0 {start|stop|status|health}" >&2; exit 2 ;;
esac
