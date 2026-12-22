#!/usr/bin/env bash
# Launch all Helix services locally against SQLite. Logs to /tmp/helix-*.log.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HELIX_DATA_DIR="${HELIX_DATA_DIR:-$ROOT/data}"
mkdir -p "$HELIX_DATA_DIR"
# Separate, externalised LLM endpoint config (helix.llm.*). Absolute path so it
# resolves no matter where this script is launched from. Provider defaults to
# `none` (deterministic, offline) inside the file; set HELIX_LLM_* env vars (or
# edit config/llm.yml) to point at a real model — env always overrides the file.
export HELIX_LLM_CONFIG="${HELIX_LLM_CONFIG:-$ROOT/config/llm.yml}"
# G7: enable the test-only fail-closed-posture outage-simulation hook in the local/e2e stack
# (prod default is false; the endpoint does not exist unless this is true).
export HELIX_RBAC_SIMULATE_OUTAGE_ENABLED="${HELIX_RBAC_SIMULATE_OUTAGE_ENABLED:-true}"
# Notify: enable the test-only enqueue-with-schedule hook in the local/e2e stack
# (prod default is false; the endpoint does not exist unless this is true).
export HELIX_NOTIFY_TEST_ENQUEUE_ENABLED="${HELIX_NOTIFY_TEST_ENQUEUE_ENABLED:-true}"
# BDB H.5: the test-only fault arm that makes the automated-decision kill switch unreadable, so the suite can prove an
# unreadable AUTO_DECISION_CONTROL REFERs (prod default is false; the endpoint does not exist unless this is true).
export HELIX_AUTO_DECISION_CONTROL_TEST_FAULT_ENABLED="${HELIX_AUTO_DECISION_CONTROL_TEST_FAULT_ENABLED:-true}"
# BDB H.7 (test-only): a channel decision request may name a latency budget below the governed 100 ms floor.
export HELIX_DECISION_CHANNEL_TEST_BUDGET_OVERRIDE_ENABLED="${HELIX_DECISION_CHANNEL_TEST_BUDGET_OVERRIDE_ENABLED:-true}"
# Lifecycle (LIFECYCLE-PLAN §7.3, P0-2c): the test stack runs the SHIPPED status-PATCH mode, WITHDRAW_ONLY —
# the lifecycle owns every status past PRICING (derived from the decision of record) and the PATCH accepts
# only WITHDRAWN from a person holding application-withdraw. The suites' fixtures reach their statuses
# through the real acts (route / decide / withdraw), so nothing here exports ADMIN any more. A PRIVATE boot
# that needs a typed fixture status sets HELIX_ORIGINATION_STATUS_PATCH_MODE=ADMIN on its own JVM (it is
# FENCED: origination refuses to start in ADMIN unless HELIX_SECURITY_MODE=none) — e.g. e2e_case_view L,
# e2e_lifecycle_coherence M1. Never set ADMIN in compose or a real deployment.
# Lifecycle (LIFECYCLE-PLAN §5.4 / §9): on the test stack an unevidenced gated stage behind a later
# re-fetched HUMAN act is retired SKIPPED/NOT_RECORDED (labelled "no completion recorded"). The shipped
# default and compose are OFF (the cursor waits at the gap, GAP_BEHIND_ACT). D-L2 was decided 2026-12-03 as
# option (d): PRICING / CREDIT_PROPOSAL now close on the price accepted / the proposal signed off, so this
# mode only decides the gaps that remain (KYC, a deal whose suite records neither act).
export HELIX_WORKFLOW_EVIDENCE_CATCH_UP="${HELIX_WORKFLOW_EVIDENCE_CATCH_UP:-NOT_RECORDED}"   # test-stack only
# Store (G1, docs/DEPLOYMENT-HA-DR.md): SQLite files under HELIX_DATA_DIR unless asked. Opt in with
#   HELIX_DB=postgres HELIX_DB_URL=jdbc:postgresql://host:5432/helix HELIX_DB_USER=... HELIX_DB_PASSWORD=... \
#     bash scripts/run-all.sh
# This script starts NO database: it points every data service at the PostgreSQL cluster you name (one schema per
# service, each created by that service's Flyway). Any HELIX_DB other than sqlite / postgres refuses to start.
case "${HELIX_DB:-sqlite}" in
  sqlite|"") echo "store: SQLite files under $HELIX_DATA_DIR" ;;
  postgres|postgresql)
    : "${HELIX_DB_URL:?HELIX_DB=postgres needs HELIX_DB_URL (jdbc:postgresql://host:5432/helix)}"
    export HELIX_DB HELIX_DB_URL
    [ -n "${HELIX_DB_USER:-}" ] && export HELIX_DB_USER
    [ -n "${HELIX_DB_PASSWORD:-}" ] && export HELIX_DB_PASSWORD
    echo "store: PostgreSQL at $HELIX_DB_URL (one schema per service)" ;;
  *) echo "HELIX_DB='$HELIX_DB' is not a store this platform runs on (sqlite | postgres)" >&2; exit 1 ;;
esac

declare -A SERVICES=(
  [config-service]=8081
  [counterparty-service]=8082
  [origination-service]=8083
  [risk-service]=8084
  [decision-service]=8085
  [portfolio-service]=8086
  [copilot-service]=8087
  [limit-service]=8088
  [workflow-service]=8089
  [gateway-service]=8080
)

start() {
  local svc="$1" port="$2"
  echo "starting $svc on $port"
  SERVER_PORT="$port" java -jar "$ROOT/$svc/target/$svc.jar" > "/tmp/helix-$svc.log" 2>&1 &
  echo $! > "/tmp/helix-$svc.pid"
}

# config first (others fall back gracefully if it lags)
start config-service 8081
for svc in counterparty-service origination-service risk-service decision-service portfolio-service copilot-service limit-service workflow-service gateway-service; do
  start "$svc" "${SERVICES[$svc]}"
done

# Built-in Python modules (FinExtract :8091, AI CAM :8092, Auto-scoring :8093). Optional at
# start-up: a module that fails to start leaves its owning Java service on the labelled offline
# fallback, so the platform still comes up. Set HELIX_SKIP_MODULES=1 to skip them.
if [ "${HELIX_SKIP_MODULES:-0}" != "1" ]; then
  for m in finextract ai-cam autoscoring; do
    if [ -x "modules/$m/cps-run.sh" ]; then
      HELIX_DATA_DIR="${HELIX_DATA_DIR:-$(pwd)/data}" "modules/$m/cps-run.sh" start >/tmp/cps-$m-start.log 2>&1 &
    fi
  done
fi

echo "All services launching. Waiting for health..."
# A port that never answers is reported by name and fails the start (exit 1): "Helix is up" is printed only when
# every service answered. A service that refused to boot (a bad config, a migration failure) is named here, with its
# log, instead of surfacing later as a 500 / 502 from whatever called it.
NOT_UP=()
for port in 8081 8082 8083 8084 8085 8086 8087 8088 8089 8080; do
  if curl -s --retry 180 --retry-connrefused --retry-delay 1 "http://localhost:$port/actuator/health" >/dev/null; then
    echo "  :$port UP"
  else
    NOT_UP+=("$port")
    echo "  :$port NOT UP"
  fi
done
if [ "${HELIX_SKIP_MODULES:-0}" != "1" ]; then
  for m in finextract ai-cam autoscoring; do
    [ -x "modules/$m/cps-run.sh" ] || continue
    up=0
    for i in $(seq 1 90); do "modules/$m/cps-run.sh" health >/dev/null 2>&1 && { up=1; break; }; sleep 1; done
    [ "$up" = 1 ] && echo "  module $m UP" || echo "  module $m NOT running — its built-in offline fallback is in use (see /tmp/cps-$m-start.log)"
  done
fi
if [ ${#NOT_UP[@]} -gt 0 ]; then
  for port in "${NOT_UP[@]}"; do
    for svc in "${!SERVICES[@]}"; do
      [ "${SERVICES[$svc]}" = "$port" ] && echo "  $svc did not come up on :$port (see /tmp/helix-$svc.log)"
    done
  done
  echo "Helix is NOT fully up: ${NOT_UP[*]} did not answer."
  exit 1
fi
echo "Helix is up. Gateway at http://localhost:8080"
