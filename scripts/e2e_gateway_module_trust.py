#!/usr/bin/env python3
"""
Module trust under docker-compose — e2e (docs/KNOWN-DEFECTS.md, refute minor 14).

Embedded in CPS (CPS_EMBEDDED=1) each built-in module — FinExtract, AI CAM, Auto-scoring —
authenticates a request by its X-Actor (and X-CPS-Roles) header, the trust CPS's own services extend
to the header. Under run-all.sh a module binds 127.0.0.1, so only the gateway and the CPS service
that calls it (both on loopback) can reach it. Under docker-compose a module binds 0.0.0.0 inside
its container, and it used to sit on the project's shared `default` network: ANY container — the
UI's, every Java service's — could reach finextract:8091 directly and assert any actor and any role
(or use FinExtract's passwordless demo login), none of which the gateway lets through.

docker-compose.yml now puts each module ALONE on its own `internal` network, shared only with the
gateway and with the CPS service(s) its *_SERVICE_URL is given to. This suite pins that posture
statically — the compose model as `docker compose config` resolves it when docker is on PATH (the
daemon is not needed), else docker-compose.yml read with PyYAML — so it needs no running stack and
no container, and it fails on the old file:

  1. the file is a valid compose model (`docker compose config` exit 0, when docker is available);
  2. per module: CPS_EMBEDDED=1 (the trust being protected); no published port, no host network;
     attached to exactly ONE network, its own, declared `internal: true`, and never `default`;
  3. per module network: its members are exactly the module, the gateway and every service whose
     environment names the module's URL — so a caller cannot lose its route, and no other container
     (the UI, an unrelated service) is on it;
  4. the gateway's module routes still strip a client's X-CPS-Roles, and still refuse FinExtract's
     own login and Auto-scoring's server-to-server CPS endpoint (gateway application.yml).
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = Path(os.environ.get("HELIX_COMPOSE_FILE", str(ROOT / "docker-compose.yml")))
GATEWAY_YML = ROOT / "gateway-service" / "src" / "main" / "resources" / "application.yml"
# module service -> (its port, its private network, the gateway route id that serves it)
MODULES = {
    "finextract": (8091, "finextract-net", "finextract-module"),
    "aicam": (8092, "aicam-net", "aicam-module"),
    "autoscoring": (8093, "autoscoring-net", "autoscoring-module"),
}
GATEWAY = "gateway-service"
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def load_compose():
    """(model, how). `docker compose config` resolves the file exactly as compose will run it; it
    needs the CLI only, not a daemon."""
    if shutil.which("docker"):
        p = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "--project-directory", str(ROOT),
                            "config", "--format", "json"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        if p.returncode == 0 and p.stdout.strip():
            return json.loads(p.stdout), "docker compose config", p.returncode
        print(f"  NOTE  docker compose config unavailable (exit {p.returncode}: {p.stderr.strip()[:200]});"
              " reading the file with PyYAML")
        return yaml.safe_load(COMPOSE.read_text()), "PyYAML (static read)", p.returncode
    print("  NOTE  docker is not on PATH; reading docker-compose.yml with PyYAML (static read)")
    return yaml.safe_load(COMPOSE.read_text()), "PyYAML (static read)", None


def networks_of(svc):
    """A service's networks as a set: compose's list or map form; no `networks:` is `default`."""
    nets = svc.get("networks")
    if nets is None:
        return {"default"}
    if isinstance(nets, dict):
        return set(nets.keys())
    return set(nets)


def env_of(svc):
    env = svc.get("environment") or {}
    if isinstance(env, list):
        out = {}
        for item in env:
            k, _, v = str(item).partition("=")
            out[k] = v
        return out
    return {k: ("" if v is None else str(v)) for k, v in env.items()}


model, how, compose_exit = load_compose()
print(f"== compose model read via {how}")
services = model.get("services") or {}
declared_nets = model.get("networks") or {}

# ============================================================ 1. a valid model
print("== 1. docker-compose.yml is a valid compose model")
if compose_exit is not None:
    check("`docker compose config` accepts docker-compose.yml (exit 0)", compose_exit == 0, f"exit {compose_exit}")
else:
    print("  NOTE  docker CLI absent: validity not checked by compose itself (static review only)")
check("the model has the three built-in modules and the gateway",
      all(m in services for m in MODULES) and GATEWAY in services, str(sorted(services)))

# ============================================================ 2. per module
print("== 2. each module is reachable only on its own internal network")
for mod, (port, net, _route) in MODULES.items():
    svc = services.get(mod) or {}
    check(f"{mod}: runs embedded (CPS_EMBEDDED=1) — the X-Actor trust this posture protects",
          env_of(svc).get("CPS_EMBEDDED") == "1", str(env_of(svc).get("CPS_EMBEDDED")))
    check(f"{mod}: publishes no host port", not svc.get("ports"), str(svc.get("ports")))
    check(f"{mod}: no host / shared network mode", svc.get("network_mode") in (None, ""),
          str(svc.get("network_mode")))
    nets = networks_of(svc)
    check(f"{mod}: attached to exactly its own network {net!r}, never `default`",
          nets == {net}, str(sorted(nets)))
    decl = declared_nets.get(net)
    check(f"{mod}: {net!r} is declared and `internal: true` (no egress, nothing published through it)",
          isinstance(decl, dict) and decl.get("internal") is True, str(decl))
    check(f"{mod}: {net!r} is no external / pre-existing network whose members compose cannot see",
          isinstance(decl, dict) and not decl.get("external"), str(decl))

# ============================================================ 3. per module network membership
print("== 3. each module network holds the module, the gateway and its configured callers — nobody else")
for mod, (port, net, _route) in MODULES.items():
    url_re = re.compile(rf"^https?://{re.escape(mod)}:{port}(/|$)")
    callers = {name for name, svc in services.items()
               if name != mod and any(url_re.match(v.strip()) for v in env_of(svc).values())}
    members = {name for name, svc in services.items() if net in networks_of(svc)}
    check(f"{mod}: the gateway is a configured caller (it routes /{mod}/**)", GATEWAY in callers, str(sorted(callers)))
    check(f"{mod}: has at least one server-to-server CPS caller besides the gateway",
          len(callers - {GATEWAY}) >= 1, str(sorted(callers)))
    missing = callers - members
    check(f"{mod}: every service given its URL is on {net!r} (none loses its route)", not missing,
          f"not on {net}: {sorted(missing)}")
    extra = members - callers - {mod}
    check(f"{mod}: no other container is on {net!r} (the UI and unrelated services cannot reach it)",
          not extra, f"also on {net}: {sorted(extra)}")
    check(f"{mod}: the UI container is not on {net!r}", "frontend" not in members, str(sorted(members)))
    # Reachability, whatever the networks are called: a container that is neither the module, the
    # gateway nor a configured caller shares NO network with the module.
    mod_nets = networks_of(services.get(mod) or {})
    reach = sorted(name for name, svc in services.items()
                   if name != mod and name not in callers and networks_of(svc) & mod_nets)
    check(f"{mod}: no container other than its callers shares any network with it (the UI, copilot, "
          f"limit, ... cannot reach :{port})", not reach, f"can reach it: {reach}")
    print(f"        {net}: {sorted(members)}")

# The gateway keeps the shared network (the UI reaches it there) besides every module network.
check("the gateway stays on `default` (the UI and every Java service reach it there)",
      "default" in networks_of(services.get(GATEWAY) or {}), str(sorted(networks_of(services.get(GATEWAY) or {}))))

# ============================================================ 4. the gateway's module routes
print("== 4. the gateway's module routes still strip client roles and refuse the module-internal paths")
gw = yaml.safe_load(GATEWAY_YML.read_text())
routes = (((((gw.get("spring") or {}).get("cloud") or {}).get("gateway") or {}).get("server") or {})
          .get("webflux") or {}).get("routes") or []
by_id = {r.get("id"): r for r in routes}
for mod, (_port, _net, route_id) in MODULES.items():
    r = by_id.get(route_id) or {}
    filters = [str(f) for f in (r.get("filters") or [])]
    check(f"route {route_id}: removes a client's X-CPS-Roles", "RemoveRequestHeader=X-CPS-Roles" in filters,
          str(filters))
    check(f"route {route_id}: points at the module's URL variable",
          f"{mod.upper()}_SERVICE_URL" in str(r.get("uri", "")), str(r.get("uri")))


def blocked(route_id, path):
    r = by_id.get(route_id) or {}
    return (path in [str(p) for p in (r.get("predicates") or [])]
            and "SetStatus=403" in [str(f) for f in (r.get("filters") or [])])


ids = [r.get("id") for r in routes]
check("FinExtract's own (passwordless demo) login is refused at the gateway, ahead of its module route",
      blocked("finextract-module-auth-blocked", "Path=/finextract/api/v1/auth/**")
      and ids.index("finextract-module-auth-blocked") < ids.index("finextract-module"), str(ids))
check("Auto-scoring's server-to-server CPS endpoint is refused at the gateway, ahead of its module route",
      blocked("autoscoring-module-cps-blocked", "Path=/autoscoring/api/cps/**")
      and ids.index("autoscoring-module-cps-blocked") < ids.index("autoscoring-module"), str(ids))

print(f"\ngateway-module-trust e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
