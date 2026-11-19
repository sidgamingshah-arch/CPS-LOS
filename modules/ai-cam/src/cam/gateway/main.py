"""API gateway — local stand-in for the enterprise APIM (NFR-04).

Emulated APIM policies:
  * single entry point; path-prefix routing to backend services
  * authN enforcement (bearer token must be present and decodable) — fine-grained
    authZ stays with services
  * NFR-10: /api/genai is reachable by service identities only, never end users
  * correlation-id injection (X-Correlation-ID) spanning the whole call chain
  * lightweight per-principal throttling + structured access logging
  * CPS embedded mode (CPS_EMBEDDED=1 only): a request from the CPS gateway that
    carries X-Actor is authenticated as that principal, and a user token is
    minted for it here (see cam.common.embedded)

In production these policies live in the bank's APIM; this component exists so
that the local topology matches the target one (no point-to-point calls).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict, deque
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from cam.common import embedded, limits
from cam.common.app_factory import (refuse_insecure_configuration,
                                    refuse_out_of_range_configuration)
from cam.common.config import get_settings
from cam.common.correlation import CORRELATION_HEADER, CorrelationMiddleware, get_correlation_id
from cam.common.errors import ApiError, install_error_handlers
from cam.common.security import create_user_token, decode_token

log = logging.getLogger("cam.gateway")
settings = get_settings("gateway")

DEFAULT_ROUTES: dict[str, str] = {
    "/api/auth": "http://localhost:8101",
    "/api/masters": "http://localhost:8102",
    "/api/cases": "http://localhost:8103",
    "/api/documents": "http://localhost:8103",
    # the sector knowledge base lives in the document service (ADR-0048)
    "/api/knowledge": "http://localhost:8103",
    "/api/tagging": "http://localhost:8104",
    "/api/runs": "http://localhost:8105",
    "/api/notifications": "http://localhost:8105",
    # the portfolio view over runs, served by the side that owns them
    "/api/analytics": "http://localhost:8105",
    "/api/genai": "http://localhost:8106",
    "/api/cams": "http://localhost:8107",
    "/api/audit": "http://localhost:8108",
    "/api/rules": "http://localhost:8109",
    "/api/retrieval": "http://localhost:8110",
}


def routes() -> dict[str, str]:
    """Route table, overridable per-prefix via env (docker-compose sets these),
    e.g. CAM_ROUTE_MASTERS=http://master-config:8000."""
    table = dict(DEFAULT_ROUTES)
    env_keys = {
        "/api/auth": "CAM_ROUTE_AUTH", "/api/masters": "CAM_ROUTE_MASTERS",
        "/api/cases": "CAM_ROUTE_DOCUMENT", "/api/documents": "CAM_ROUTE_DOCUMENT",
        "/api/knowledge": "CAM_ROUTE_DOCUMENT",
        "/api/tagging": "CAM_ROUTE_TAGGING", "/api/runs": "CAM_ROUTE_ORCHESTRATION",
        "/api/notifications": "CAM_ROUTE_ORCHESTRATION",
        "/api/analytics": "CAM_ROUTE_ORCHESTRATION",
        "/api/genai": "CAM_ROUTE_GENAI", "/api/cams": "CAM_ROUTE_OUTPUT",
        "/api/audit": "CAM_ROUTE_AUDIT", "/api/rules": "CAM_ROUTE_RULES",
        "/api/retrieval": "CAM_ROUTE_RETRIEVAL",
    }
    for prefix, env in env_keys.items():
        if os.environ.get(env):
            table[prefix] = os.environ[env]
    return table


ROUTE_TABLE = routes()
OPEN_PATHS = {"/api/auth/token", "/api/auth/config",
              "/api/auth/oidc/login", "/api/auth/oidc/callback"}  # unauthenticated sign-in routes
# Two planes, deliberately. Everything a PERSON does comes in under their own
# principal, and 300/min is generous for that. The platform's own agents all
# share ONE service principal, so a single memo's generation is a burst on a
# single bucket: a per-entity section fans out to one job per party (FR-D12) and
# each job makes five or six agent calls, which took a three-provider
# support-dependent memo past 300 and failed four sections with 429s. Sizing the
# service plane separately means raising it does not weaken the guard on the
# surface that faces users. Read before the startup guards run, so a bad value
# is noted here and refused by them, after the signing-key check (ADR-0046).
RATE_LIMIT = limits.env_number("CAM_GATEWAY_RATE_LIMIT_PER_MINUTE", 300)
SERVICE_RATE_LIMIT = limits.env_number("CAM_GATEWAY_SERVICE_RATE_LIMIT_PER_MINUTE", 6000)
_hits: dict[str, deque] = defaultdict(deque)

HOP_HEADERS = {"connection", "keep-alive", "transfer-encoding", "upgrade",
               "proxy-authenticate", "proxy-authorization", "te", "trailers",
               "content-length", "host"}

# The gateway builds its own app rather than using `create_app` because its
# /healthz carries the route table — so it must apply the startup guard itself.
# It is the only process exposed to the network and it performs edge authN below,
# so being the one service outside the guard meant a deployment that never set
# CAM_JWT_SECRET accepted tokens forged with the key published in common/config.py.
# The range check comes second, as in `create_app`.
refuse_insecure_configuration(settings)
refuse_out_of_range_configuration(settings)
# CPS embedded mode: its role map, default roles and trusted clients are read
# and checked here, at startup, so a bad value stops the gateway naming it.
# None when CPS_EMBEDDED is unset, and then nothing below consults X-Actor.
EMBEDDED = embedded.load_config() if embedded.enabled() else None

app = FastAPI(title="CAM Gateway (APIM stand-in)", version="0.1.0")
app.add_middleware(CorrelationMiddleware)
install_error_handlers(app)

# How long the gateway waits for any upstream before answering 502. A model
# call's whole deadline (genai_deadline_seconds) sits inside it, so the answer
# genai sends always gets back to its caller (ADR-0043); the startup check holds
# the deadline under this one number (ADR-0046).
PROXY_TIMEOUT_SECONDS = limits.PROXY_TIMEOUT_SECONDS
# The model plane's cut-off (D-23): a model call may run to its whole deadline,
# up to 30 minutes, and only services call it.
MODEL_PROXY_TIMEOUT_SECONDS = limits.MODEL_PROXY_TIMEOUT_SECONDS

client = httpx.AsyncClient(timeout=PROXY_TIMEOUT_SECONDS)


@app.get("/healthz")
def healthz():
    return {"status": "ok", "service": "gateway", "routes": ROUTE_TABLE}


# One prefix per backend service, to find its base URL in the route table.
SERVICE_PREFIXES: dict[str, str] = {
    "auth": "/api/auth", "master-config": "/api/masters", "document": "/api/cases",
    "tagging": "/api/tagging", "orchestration": "/api/runs", "genai": "/api/genai",
    "output": "/api/cams", "audit": "/api/audit", "rules": "/api/rules",
    "retrieval": "/api/retrieval",
}


async def _probe(name: str, base: str) -> tuple[str, str]:
    try:
        resp = await client.get(base + "/healthz", timeout=3.0)
    except httpx.HTTPError:
        return name, "down"
    return name, "ok" if resp.status_code == 200 else f"http {resp.status_code}"


@app.get("/health")
async def health():
    """The platform's health, as one URL a host can gate on (CPS routes it as
    /aicam/health): 200 only when the gateway AND every backend service answer
    their own /healthz, 503 naming the ones that do not. `/healthz` stays the
    gateway's own liveness. Unauthenticated, like `/healthz`; it names the
    services and their state, never a route or a setting."""
    results = await asyncio.gather(*(_probe(name, ROUTE_TABLE[prefix])
                                     for name, prefix in SERVICE_PREFIXES.items()))
    services = dict(results)
    healthy = all(state == "ok" for state in services.values())
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "service": "gateway",
         "cps_embedded": EMBEDDED is not None, "services": services},
        status_code=200 if healthy else 503)


def _throttle(key: str, limit: int = RATE_LIMIT) -> None:
    now = time.monotonic()
    window = _hits[key]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= limit:
        raise ApiError(429, "rate_limited", "too many requests, slow down")
    window.append(now)


def _resolve(path: str) -> str:
    for prefix, base in ROUTE_TABLE.items():
        if path == prefix or path.startswith(prefix + "/"):
            return base
    raise ApiError.not_found("route")


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(request: Request, rest: str) -> Response:
    path = "/api/" + rest
    # the bearer token minted for a CPS principal, which replaces whatever
    # Authorization the request carried; None leaves it as it came
    minted: str | None = None

    if path not in OPEN_PATHS:
        principal = None
        if EMBEDDED is not None:
            # CPS embedded mode: X-Actor names the principal, from the CPS gateway
            # only. A blank or absent header names nobody and the token below is
            # required as usual. Raises 403 for an actor it may not name.
            principal = embedded.principal_for(
                request.headers.get(embedded.ACTOR_HEADER),
                request.headers.get(embedded.ROLES_HEADER),
                request.client.host if request.client else None, EMBEDDED)
            if principal is not None:
                minted, _ttl = create_user_token(
                    settings, sub=principal.sub, username=principal.username,
                    display_name=principal.display_name, roles=list(principal.roles))
        if principal is None:
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                raise ApiError.unauthorized()
            principal = decode_token(settings, auth[len("Bearer "):])  # raises 401 on bad/expired
        principal_key = principal.sub
        limit = SERVICE_RATE_LIMIT if principal.is_service else RATE_LIMIT
        # APIM policy: model + rule planes are service-to-service only (NFR-10)
        if (path.startswith("/api/genai") or path.startswith("/api/rules")) and not principal.is_service:
            raise ApiError.forbidden("this internal service plane is not exposed to end users")
        # An internal route under a user-facing prefix. Most of those are left to
        # the service that owns them (the case-status notification is one); this
        # one is refused here as well because what it writes is a CLAIM. A
        # document filed there is stamped `retrieved`, which tells every later
        # reader that a permission receipt stands behind it, and a person posting
        # one would be forging that provenance. The document service refuses it
        # too; this is the edge half, as for the two planes above. Trailing
        # slash stripped first, so the refusal does not rest on the document
        # service happening to redirect `.../retrieved/` to the bare path.
        if (path.startswith("/api/cases/")
                and path.rstrip("/").endswith("/documents/retrieved")
                and not principal.is_service):
            raise ApiError.forbidden("retrieved documents are filed by the retrieval "
                                     "service only")
    else:
        # Unauthenticated sign-in surface: throttle per client IP so one source's
        # burst can't exhaust a shared 'anonymous' bucket and lock out other logins.
        client_ip = request.client.host if request.client else "unknown"
        principal_key = f"anon:{client_ip}"
        limit = RATE_LIMIT

    _throttle(principal_key, limit)

    base = _resolve(path)
    url = base + path
    if request.url.query:
        url += "?" + request.url.query

    fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
    if EMBEDDED is not None:
        # the identity headers stop here: a service sees only the token
        dropped = {embedded.ACTOR_HEADER.lower(), embedded.ROLES_HEADER.lower()}
        if minted is not None:
            dropped.add("authorization")
        fwd_headers = {k: v for k, v in fwd_headers.items() if k.lower() not in dropped}
        if minted is not None:
            fwd_headers["Authorization"] = f"Bearer {minted}"
    fwd_headers[CORRELATION_HEADER] = get_correlation_id()

    body = await request.body()
    started = time.monotonic()
    try:
        upstream = await client.request(
            request.method, url, content=body, headers=fwd_headers,
            **({"timeout": MODEL_PROXY_TIMEOUT_SECONDS}
               if path.startswith("/api/genai") else {}))
    except httpx.HTTPError as exc:
        log.error("gateway upstream error %s %s: %s", request.method, path, exc)
        raise ApiError(502, "bad_gateway", f"upstream service unavailable for {path}")
    elapsed_ms = int((time.monotonic() - started) * 1000)
    log.info("%s %s -> %s (%dms) corr=%s principal=%s",
             request.method, path, upstream.status_code, elapsed_ms,
             get_correlation_id(), principal_key)

    resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_HEADERS}
    return Response(content=upstream.content, status_code=upstream.status_code, headers=resp_headers)


# ---- optional: serve the built SPA so the whole app is one origin (:8080) ----
# When frontend/dist exists (produced by `npm run build`), the gateway also serves
# the UI. The SPA calls the API with relative /api paths, so same-origin serving
# needs no dev proxy — ideal for the single-click desktop launcher. If dist is
# absent (pure API deployment) none of this registers and the gateway is API-only.
FRONTEND_DIST = Path(os.environ.get(
    "CAM_FRONTEND_DIST", str(Path(__file__).resolve().parents[3] / "frontend" / "dist")))

if (FRONTEND_DIST / "index.html").is_file():
    _assets = FRONTEND_DIST / "assets"
    if _assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_assets)), name="assets")
    _dist_root = FRONTEND_DIST.resolve()
    _index = str(FRONTEND_DIST / "index.html")

    @app.get("/{full_path:path}")
    def spa(full_path: str) -> Response:
        """Serve a real static file when it exists (favicon etc.); otherwise return
        index.html so the client-side router can handle the route. /api and /healthz
        are matched by their own routes above and never reach here."""
        if full_path.startswith("api/"):
            raise ApiError.not_found("route")
        if full_path:
            candidate = (FRONTEND_DIST / full_path).resolve()
            # guard against path traversal: only serve files inside dist
            if candidate.is_file() and _dist_root in candidate.parents:
                return FileResponse(str(candidate))
        return FileResponse(_index)

    log.info("serving SPA from %s", FRONTEND_DIST)
