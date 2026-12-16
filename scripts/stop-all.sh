#!/usr/bin/env bash
# Stop all Helix services started by run-all.sh.
for svc in config-service counterparty-service origination-service risk-service decision-service portfolio-service copilot-service limit-service workflow-service gateway-service; do
  if [ -f "/tmp/helix-$svc.pid" ]; then
    pid="$(cat "/tmp/helix-$svc.pid")"
    kill -9 "$pid" 2>/dev/null && echo "stopped $svc ($pid)" || true
    rm -f "/tmp/helix-$svc.pid"
  fi
done
# Belt and suspenders.
pkill -9 -f 'helix' 2>/dev/null || true
for svc in config counterparty origination risk decision portfolio copilot limit workflow gateway; do
  pkill -9 -f "$svc-service.jar" 2>/dev/null || true
done
for m in finextract ai-cam autoscoring; do
  [ -x "modules/$m/cps-run.sh" ] && "modules/$m/cps-run.sh" stop >/dev/null 2>&1 && echo "stopped module $m" || true
done
echo "stop-all complete"
