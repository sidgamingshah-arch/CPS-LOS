#!/usr/bin/env python3
"""
Gateway open paths — e2e (docs/KNOWN-DEFECTS.md, refute minor 11).

The gateway's AuthGlobalFilter lets a short list of paths bypass it. The rule used to be
`path.contains("/actuator/")`, so ANY path with an `/actuator/` segment was open: under
HELIX_AUTH_MODE=ENFORCED, `POST /config/api/masters/actuator/bulk` (the master engine's bulk upsert
for a master type named "actuator") passed token-less with its client X-Actor intact and persisted
PENDING masters under a forged maker. The open set is now EXACT, matched on the raw path that is
forwarded: the login, the gateway's own /auth/mode, and a GET / HEAD of `/<route>/actuator/health`
or `/<route>/actuator/info` — nothing by prefix or fragment, no escaped / parameterised / dot-segment
form, no write.

The shared stack runs PERMISSIVE (token-less writes pass by design there, so the defect has no extra
effect in that posture). The defect matters where auth is ENFORCED, so this suite boots a PRIVATE
gateway — the built gateway-service jar on an OS-assigned free port, HELIX_AUTH_MODE=ENFORCED, the
HMAC branch (HELIX_SECURITY_MODE unset). It never restarts or reconfigures the shared stack.
  * /config/** routes to the shared config-service (HELIX_CONFIG_URL, default :8081): the literal
    defect request is sent to the real master engine, and "persists nothing" is read back from it;
    login (the token) and a real service's health probe go the same way.
  * every other route points at a recording STUB upstream on its own free port, so whether a request
    reached a service, and with which X-Actor, is observed directly.
  The private gateway inherits this process's environment, so it verifies tokens with the same
  helix.auth.secret as the shared config-service that mints them (the default, unless
  HELIX_AUTH_SECRET is exported for both). It also depends on that config-service for the SIGNED-OUT
  SESSIONS list (review SEC-07): an ENFORCED gateway reads config-service's SERVICE-only
  GET /api/auth/revocations every few seconds and, while the list is stale or was never read, refuses
  every BEARER request with 503 REVOCATION_LIST_STALE (open paths and token-less 401s are unaffected).
  Section 1 asserts the list is FRESH before any bearer check below runs; e2e_auth_session covers the
  stale and logout behaviour itself. HELIX_GATEWAY_JAR runs it against another build (e.g. the
  pre-fix jar, to watch 2-4 fail).

Proves:
  1. the private gateway is ENFORCED;
  2. THE DEFECT: the forged token-less POST /config/api/masters/actuator/bulk is 401 and the config
     master engine holds nothing under that key (history and pending queue); the same shape against
     another service, a write to an actuator path itself, and the %2F-escaped form are 401 and never
     reach the upstream;
  3. NEAR-MISSES ARE NOT OPEN: with an invalid bearer, a trailing slash, a sub-path, another actuator
     endpoint, a path parameter, an escaped slash and an /actuator/ segment deeper in the path are all
     401 (the token is verified), never forwarded;
  4. a VALID token on an /actuator/-bearing path carries the token's subject, not the forged X-Actor;
  5. HEALTH STILL WORKS: the gateway's own /actuator/health, a real service's
     /config/actuator/health (GET and HEAD) and /info through the gateway, and every route's
     /actuator/health even with an invalid bearer (open: the token is not verified for a probe);
  6. the rest of the rule: login is open, a token-less write elsewhere is 401, the same write with a
     token carries the subject; a token-less READ is 401 too and never forwarded (review SEC-02,
     2026-12-13), the login screen's GET /config/api/security/mode stays open with the client
     X-Actor stripped, and an ENFORCED gateway refuses to boot on the shipped dev secret unless the
     test-fixture switch HELIX_AUTH_ALLOW_DEV_SECRET=true is set (as it is here, since the private
     gateway shares the dev stack's config-service);
  7. guards for module trust (refute minor 14, the gateway half; docker-compose.yml's network
     isolation is pinned by e2e_gateway_module_trust): a client's X-CPS-Roles on /finextract/**,
     /aicam/** and /autoscoring/** never reaches the module, and FinExtract's login and Auto-scoring's
     /api/cps/** are refused at the gateway (token-less 401, with a token the route's 403), never
     forwarded; every spelling of those two paths that is not its normal form — a doubled slash, a
     doubled slash after the prefix, a leading doubled slash, %2F / %2f / %5C, the %252F double
     encoding, a '..' segment (plain or %2E%2E) and a backslash — is 400 PATH_NOT_NORMAL (review
     2026-12-23: the blocks are literal path predicates, so these spellings used to miss them and reach
     the module; gateway-service PathNormalFormFilter refuses them before any route is chosen), token-less
     and with a token, never forwarded, while normal-form module reads still pass with the token's
     subject; and the route-admin actuator stays 404 even with a token. e2e_gateway_path_normal_form
     proves the same stack-free, under PERMISSIVE too.
Fails on the old code at 2, 3 and 4, and at 7's non-normal spellings (the rest of 7 guards behaviour the old
gateway already had).
"""
import http.server
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_URL = os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081").rstrip("/")
GW_JAR = Path(os.environ.get("HELIX_GATEWAY_JAR", str(ROOT / "gateway-service" / "target" / "gateway-service.jar")))
DEMO_PASSWORD = "Helix@2026"
NONCE = str(int(time.time() * 1000))
FORGED = "credit.head"
PASS, FAIL = 0, 0

# Never through a proxy: every call here is loopback.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _free_port():
    """An OS-assigned free port (8080-8093 / 8101-8110 / 5173 belong to the stack and its modules)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def hcall(method, url, body=None, headers=None, timeout=30):
    """(status, text). The URL's path is sent byte-for-byte as written (escapes and ';' included)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def as_json(txt):
    try:
        return json.loads(txt) if txt else None
    except Exception:
        return None


# ---------------------------------------------------------------- recording stub upstream
SEEN = []           # (method, path, x-actor, authorization, x-cps-roles) of every request that reached the stub
SEEN_LOCK = threading.Lock()


class Stub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"     # one request per connection: an unread body can never desync

    def _answer(self, with_body=True):
        with SEEN_LOCK:
            SEEN.append((self.command, self.path, self.headers.get("X-Actor"), self.headers.get("Authorization"),
                         self.headers.get("X-CPS-Roles")))
        payload = json.dumps({"stub": True, "method": self.command, "path": self.path,
                              "actor": self.headers.get("X-Actor"), "status": "UP"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        if with_body:
            self.wfile.write(payload)

    def do_GET(self):
        self._answer()

    def do_HEAD(self):
        self._answer(with_body=False)

    def do_POST(self):
        self._answer()

    def do_PUT(self):
        self._answer()

    def do_PATCH(self):
        self._answer()

    def do_DELETE(self):
        self._answer()

    def log_message(self, *a):
        pass


def seen_paths(marker):
    with SEEN_LOCK:
        return [s for s in SEEN if marker in s[1]]


# ---------------------------------------------------------------- preconditions
st, hb = hcall("GET", CONFIG_URL + "/actuator/health", timeout=10)
if st != 200:
    print(f"  ERROR config-service not answering at {CONFIG_URL}/actuator/health (HTTP {st}) — start the stack first")
    print(f"\ngateway-open-paths e2e: {PASS} passed, 1 failed")
    sys.exit(1)
if not GW_JAR.exists():
    print(f"  ERROR gateway-service jar not present at {GW_JAR} — build the reactor first")
    print(f"\ngateway-open-paths e2e: {PASS} passed, 1 failed")
    sys.exit(1)

STUB_PORT = _free_port()
stub = http.server.ThreadingHTTPServer(("127.0.0.1", STUB_PORT), Stub)
threading.Thread(target=stub.serve_forever, daemon=True).start()
STUB = f"http://127.0.0.1:{STUB_PORT}"

GW_PORT = _free_port()
GWB = f"http://127.0.0.1:{GW_PORT}"
gw_env = dict(os.environ, SERVER_PORT=str(GW_PORT), HELIX_AUTH_MODE="ENFORCED",
              HELIX_AUTH_ALLOW_DEV_SECRET="true",   # shares the dev stack's config-service (its dev secret)
              CONFIG_SERVICE_URL=CONFIG_URL,
              COUNTERPARTY_SERVICE_URL=STUB, ORIGINATION_SERVICE_URL=STUB, RISK_SERVICE_URL=STUB,
              DECISION_SERVICE_URL=STUB, PORTFOLIO_SERVICE_URL=STUB, COPILOT_SERVICE_URL=STUB,
              LIMIT_SERVICE_URL=STUB, WORKFLOW_SERVICE_URL=STUB, FINEXTRACT_SERVICE_URL=STUB,
              AICAM_SERVICE_URL=STUB, AUTOSCORING_SERVICE_URL=STUB)
gw_env.pop("HELIX_SECURITY_MODE", None)      # the HMAC branch, not the oidc/ldap resource server
gw_env.pop("SPRING_PROFILES_ACTIVE", None)
gw_proc = None
KEY = f"gw-open-paths-{NONCE}"
created_ids = []


def master_history(key):
    s, t = hcall("GET", f"{CONFIG_URL}/api/masters/actuator/{key}/history")
    rows = as_json(t)
    return rows if s == 200 and isinstance(rows, list) else []


def master_pending(key):
    s, t = hcall("GET", f"{CONFIG_URL}/api/masters/queue/pending")
    rows = as_json(t)
    return [r for r in (rows if s == 200 and isinstance(rows, list) else [])
            if str(r.get("masterType", "")).upper() == "ACTUATOR" and r.get("recordKey") == key]


try:
    gw_proc = subprocess.Popen(["java", "-jar", str(GW_JAR)], env=gw_env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    up = False
    for _ in range(120):
        try:
            s, _t = hcall("GET", GWB + "/actuator/health", timeout=2)
            if s == 200:
                up = True
                break
        except Exception:
            pass
        if gw_proc.poll() is not None:
            break
        time.sleep(1)
    if not up:
        print("  ERROR the private gateway never answered /actuator/health")
        FAIL += 1
        raise SystemExit

    # ============================================================ 1. posture
    print("== 1. the private gateway enforces")
    st, t = hcall("GET", GWB + "/auth/mode")
    mode = as_json(t) or {}
    check("GET /auth/mode on the private gateway reports ENFORCED (HMAC branch, securityMode none)",
          st == 200 and mode.get("enforced") is True and mode.get("mode") == "ENFORCED"
          and str(mode.get("securityMode", "none")).lower() == "none", f"{st} {t[:200]}")

    # The revocation-list dependency (review SEC-07): every bearer check below needs it FRESH.
    rv = {}
    for _ in range(30):
        rv = (as_json(hcall("GET", GWB + "/auth/mode")[1]) or {}).get("revocations") or {}
        if rv.get("state") == "FRESH":
            break
        time.sleep(0.5)
    check("the private gateway's signed-out sessions list, read from config-service, is FRESH",
          rv.get("state") == "FRESH" and "config-service" in str(rv.get("source")), str(rv))

    # A token, minted through the private gateway (login is open under ENFORCED).
    st, t = hcall("POST", GWB + "/config/api/auth/login", {"username": "treasury.ops", "password": DEMO_PASSWORD})
    login = as_json(t) or {}
    TOKEN = login.get("token")
    check("login stays open under ENFORCED: a token-less POST /config/api/auth/login mints a token",
          st == 200 and bool(TOKEN) and login.get("actor") == "treasury.ops", f"{st} {t[:200]}")
    SUBJECT = login.get("actor") or "treasury.ops"

    # ============================================================ 2. the defect
    print("== 2. the defect: a token-less write with an /actuator/ segment is NOT open")
    check("precondition: the master engine holds nothing under the probe key yet",
          master_history(KEY) == [] and master_pending(KEY) == [], str(master_history(KEY)))
    st, t = hcall("POST", GWB + "/config/api/masters/actuator/bulk",
                 [{"recordKey": KEY, "payload": {"note": "forged through an open path"}}],
                 headers={"X-Actor": FORGED})
    rows = as_json(t)
    if st == 200 and isinstance(rows, list):
        created_ids.extend(r.get("id") for r in rows if isinstance(r, dict) and r.get("id") is not None)
    check("the forged token-less POST /config/api/masters/actuator/bulk is refused by the gateway (401)",
          st == 401, f"HTTP {st} {t[:200]}")
    hist, pend = master_history(KEY), master_pending(KEY)
    check("...and config-service persisted NOTHING under that key (history and pending queue empty)",
          hist == [] and pend == [],
          f"history={[(r.get('status'), r.get('maker') or r.get('createdBy')) for r in hist]} pending={len(pend)}")

    for i, (label, method, path) in enumerate((
            ("the same shape on another service", "POST", "/risk/api/masters/actuator/bulk"),
            ("a PUT with an /actuator/ segment", "PUT", "/limits/api/limits/actuator/x"),
            ("a DELETE with an /actuator/ segment", "DELETE", "/decision/api/actuator/info/x"),
            ("a write to an actuator path itself", "POST", "/risk/actuator/health"),
            ("a write to /actuator/info", "POST", "/portfolio/actuator/info"),
            ("the %2F-escaped form", "POST", "/risk/api%2Factuator%2Fbulk"),
            ("an escaped segment after /actuator/", "POST", "/risk/actuator/%68ealth"))):
        marker = f"w{i}-{NONCE}"
        st, t = hcall(method, f"{GWB}{path}?{marker}", [{"recordKey": KEY}] if method in ("POST", "PUT") else None,
                     headers={"X-Actor": FORGED})
        check(f"token-less {method} — {label} — is refused (401/400), never open",
              st in (400, 401), f"HTTP {st} {t[:160]}")
        check(f"...and it never reached the upstream ({label})", seen_paths(marker) == [], str(seen_paths(marker)))

    # ============================================================ 3. near-misses are not open
    print("== 3. only the EXACT probe paths are open: near-misses verify the token")
    for i, (label, path) in enumerate((
            ("a trailing slash", "/risk/actuator/health/"),
            ("a health sub-path", "/risk/actuator/health/db"),
            ("another actuator endpoint (env)", "/risk/actuator/env"),
            ("another actuator endpoint (loggers)", "/risk/actuator/loggers"),
            ("the actuator root", "/risk/actuator"),
            ("a path parameter", "/risk/actuator/health;x=1"),
            ("an escaped slash", "/risk/actuator%2Fhealth"),
            ("an /actuator/ segment deeper in the path", "/risk/api/actuator/health"),
            ("an escaped 'health'", "/risk/actuator/%68ealth"))):
        marker = f"nm{i}-{NONCE}"
        st, t = hcall("GET", f"{GWB}{path}?{marker}", headers={"Authorization": "Bearer not.a.valid.token",
                                                              "X-Actor": FORGED})
        check(f"GET {label} with an invalid bearer is 401 (the token is verified: not an open path)",
              st == 401, f"HTTP {st} {t[:160]}")
        check(f"...and it never reached the upstream ({label})", seen_paths(marker) == [], str(seen_paths(marker)))

    # ============================================================ 4. a valid token drives the actor
    print("== 4. a valid token on an /actuator/-bearing path carries the token subject")
    if TOKEN:
        marker = f"tok-{NONCE}"
        st, t = hcall("POST", f"{GWB}/risk/api/masters/actuator/bulk?{marker}", [{"recordKey": KEY}],
                     headers={"Authorization": "Bearer " + TOKEN, "X-Actor": FORGED})
        hits = seen_paths(marker)
        check("the write reaches the service (200 at the stub)", st == 200 and len(hits) == 1, f"HTTP {st} {hits}")
        check("...under the TOKEN's subject: the forged client X-Actor is replaced, not passed through",
              len(hits) == 1 and hits[0][2] == SUBJECT, f"forwarded X-Actor={hits[0][2] if hits else None!r}")
    else:
        check("a token was minted for the valid-token checks", False, "login failed above")

    # ============================================================ 5. health still works
    print("== 5. the probes the platform reads still work")
    st, t = hcall("GET", GWB + "/actuator/health")
    check("the gateway's own GET /actuator/health is 200 UP", st == 200 and (as_json(t) or {}).get("status") == "UP",
          f"{st} {t[:160]}")
    st, t = hcall("GET", GWB + "/config/actuator/health")
    check("GET /config/actuator/health through the ENFORCED gateway reaches config-service (200 UP)",
          st == 200 and (as_json(t) or {}).get("status") == "UP", f"{st} {t[:160]}")
    st, t = hcall("HEAD", GWB + "/config/actuator/health")
    check("HEAD /config/actuator/health is 200", st == 200, f"{st}")
    st, t = hcall("GET", GWB + "/config/actuator/info")
    check("GET /config/actuator/info is 200", st == 200, f"{st} {t[:160]}")
    st, t = hcall("GET", GWB + "/config/actuator/health", headers={"Authorization": "Bearer not.a.valid.token"})
    check("a probe carrying an invalid bearer is still answered (open: a probe's token is not verified)",
          st == 200 and (as_json(t) or {}).get("status") == "UP", f"{st} {t[:160]}")
    for prefix in ("counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limits",
                   "workflow"):
        before = len(seen_paths("/actuator/health"))
        st, t = hcall("GET", f"{GWB}/{prefix}/actuator/health", headers={"Authorization": "Bearer stale.token.x"})
        after = seen_paths("/actuator/health")
        check(f"GET /{prefix}/actuator/health is open (200, forwarded as /actuator/health)",
              st == 200 and len(after) == before + 1 and after[-1][1] == "/actuator/health",
              f"HTTP {st} {after[-1:] if after else None}")

    # ============================================================ 6. the rest of the rule
    print("== 6. the rest of the rule is unchanged")
    marker = f"plain-{NONCE}"
    st, t = hcall("POST", f"{GWB}/risk/api/risk/x?{marker}", {"a": 1}, headers={"X-Actor": FORGED})
    check("a token-less write on an ordinary path is 401", st == 401 and seen_paths(marker) == [], f"HTTP {st}")
    if TOKEN:
        marker = f"plaintok-{NONCE}"
        st, t = hcall("POST", f"{GWB}/risk/api/risk/x?{marker}", {"a": 1},
                     headers={"Authorization": "Bearer " + TOKEN, "X-Actor": FORGED})
        hits = seen_paths(marker)
        check("...the same write with a token passes, carrying the token subject",
              st == 200 and len(hits) == 1 and hits[0][2] == SUBJECT, f"HTTP {st} {hits}")
    marker = f"read-{NONCE}"
    st, t = hcall("GET", f"{GWB}/risk/api/risk/x?{marker}", headers={"X-Actor": "rm.user"})
    check("a token-less READ on an ordinary path is 401 under ENFORCED and never forwarded (SEC-02)",
          st == 401 and seen_paths(marker) == [], f"HTTP {st} {seen_paths(marker)}")
    marker = f"headread-{NONCE}"
    st, t = hcall("HEAD", f"{GWB}/risk/api/risk/x?{marker}", headers={"X-Actor": "rm.user"})
    check("...a token-less HEAD likewise (401, never forwarded)", st == 401 and seen_paths(marker) == [],
          f"HTTP {st} {seen_paths(marker)}")
    if TOKEN:
        marker = f"tokread-{NONCE}"
        st, t = hcall("GET", f"{GWB}/risk/api/risk/x?{marker}",
                     headers={"Authorization": "Bearer " + TOKEN, "X-Actor": FORGED})
        hits = seen_paths(marker)
        check("...the same read with a token passes, carrying the token subject",
              st == 200 and len(hits) == 1 and hits[0][2] == SUBJECT, f"HTTP {st} {hits}")
    st, t = hcall("GET", GWB + "/config/api/security/mode", headers={"X-Actor": FORGED})
    check("the login screen's GET /config/api/security/mode stays open token-less (200)",
          st == 200 and isinstance(as_json(t), dict), f"HTTP {st} {t[:160]}")
    st, t = hcall("POST", GWB + "/config/api/security/mode", {})
    check("...but only as a read: a token-less POST to it is 401", st == 401, f"HTTP {st} {t[:120]}")
    st, t = hcall("GET", GWB + "/actuator/gateway/routes")
    check("guard: the gateway publishes no route-admin actuator endpoint (/actuator/gateway/routes 404)",
          st == 404, f"HTTP {st} {t[:120]}")

    # ============================================================ 7. module routes (guards, refute minor 14)
    # The gateway half of module trust (docker-compose.yml is the other half, pinned statically by
    # e2e_gateway_module_trust): a client cannot state a module role through the gateway, and the
    # module-internal paths are refused before they are forwarded.
    print("== 7. guards: the module routes strip a client's roles and refuse the module-internal paths")
    for mod in ("finextract", "aicam", "autoscoring"):
        marker = f"mod-{mod}-{NONCE}"
        st, t = hcall("GET", f"{GWB}/{mod}/api/v1/me?{marker}",
                     headers={"Authorization": "Bearer " + (TOKEN or ""), "X-Actor": "rm.user",
                              "X-CPS-Roles": "ADMIN"})
        hits = seen_paths(marker)
        check(f"/{mod}/**: a client's X-CPS-Roles never reaches the module (stripped; X-Actor is the token's)",
              st == 200 and len(hits) == 1 and hits[0][4] is None and hits[0][2] == SUBJECT,
              f"HTTP {st} {hits}")
    # Token-less, the write is the filter's 401; WITH a valid token it passes the filter and meets the
    # route's own 403. Either way nothing is forwarded.
    for i, (label, path) in enumerate((("FinExtract's passwordless demo login", "/finextract/api/v1/auth/login"),
                                       ("Auto-scoring's server-to-server /api/cps/**", "/autoscoring/api/cps/answers"))):
        for j, (how, hdrs) in enumerate((("token-less", {}),
                                         ("with a valid token", {"Authorization": "Bearer " + (TOKEN or "")}))):
            marker = f"blk{i}{j}-{NONCE}"
            st, t = hcall("POST", f"{GWB}{path}?{marker}", {"username": "admin"}, headers=hdrs)
            want = (401, 403) if j == 0 else (403,)
            check(f"{label} is refused at the gateway {how} ({'/'.join(map(str, want))}) and never forwarded",
                  st in want and seen_paths(marker) == [], f"HTTP {st} {seen_paths(marker)}")
    # Review 2026-12-23: those two blocks are literal path predicates, which neither collapse '//' nor read an escaped
    # '/' as a separator, so these spellings used to miss them while the module's catch-all still matched (StripPrefix
    # drops the empty segment, the module percent-decodes the rest) and reached the internal door, with or without a
    # token. gateway-service PathNormalFormFilter (a WebFilter, before any route is chosen) refuses each one.
    spellings = (("a doubled slash", "{p}/{h}//{t}"), ("a doubled slash after the prefix", "{p}//{h}/{t}"),
                 ("a leading doubled slash", "/{p}/{h}/{t}"), ("%2F for a separator", "{p}/{h}%2F{t}"),
                 ("%2f (lower case)", "{p}/{h}%2f{t}"), ("%5C (an escaped backslash)", "{p}/{h}%5C{t}"),
                 ("%252F (a double-encoded '/')", "{p}/{h}%252F{t}"), ("a '..' segment", "{p}/{h}/x/../{t}"),
                 ("an encoded '..' segment (%2E%2E)", "{p}/{h}/x/%2E%2E/{t}"), ("a backslash", "{p}/{h}\\{t}"))
    for i, (label, p, h, t) in enumerate((("FinExtract's login", "/finextract", "api/v1", "auth/login"),
                                          ("Auto-scoring's /api/cps/answers", "/autoscoring", "api", "cps/answers"))):
        for k, (spelling, shape) in enumerate(spellings):
            path = shape.format(p=p, h=h, t=t)
            for j, (how, hdrs) in enumerate((("token-less", {}),
                                             ("with a valid token", {"Authorization": "Bearer " + (TOKEN or "")}))):
                marker = f"pnf{i}{k}{j}-{NONCE}"
                st, txt = hcall("POST", f"{GWB}{path}?{marker}", {"username": "admin", "cps_reference": "probe"},
                                headers=hdrs)
                code = (as_json(txt) or {}).get("code")
                # A raw backslash is refused by the HTTP layer itself (400, no body) before any filter runs.
                ok = st == 400 and (code == "PATH_NOT_NORMAL" or (spelling == "a backslash" and not txt.strip()))
                check(f"{label} spelled with {spelling} ({path}) is 400 PATH_NOT_NORMAL {how}, never forwarded",
                      ok and seen_paths(marker) == [], f"HTTP {st} {txt[:160]} {seen_paths(marker)}")
    # The normal form of the neighbouring module paths still passes, with the token's subject.
    for i, (path, upstream) in enumerate((("/autoscoring/api/models/CORP_V1/config/history",
                                           "/api/models/CORP_V1/config/history"),
                                          ("/finextract/api/v1/documents", "/api/v1/documents"),
                                          ("/aicam/api/runs/R-1", "/api/runs/R-1"))):
        marker = f"pnfok{i}-{NONCE}"
        st, txt = hcall("GET", f"{GWB}{path}?{marker}", headers={"Authorization": "Bearer " + (TOKEN or "")})
        hits = seen_paths(marker)
        check(f"the normal-form module read {path} still passes (200, forwarded as {upstream}, the token's subject)",
              st == 200 and len(hits) == 1 and hits[0][1].split("?")[0] == upstream and hits[0][2] == SUBJECT,
              f"HTTP {st} {hits}")
    for method, path in (("GET", "/actuator/gateway/routes"), ("POST", "/actuator/gateway/refresh")):
        st, txt = hcall(method, GWB + path, {} if method == "POST" else None,
                        headers={"Authorization": "Bearer " + (TOKEN or "")})
        check(f"guard: {method} {path} is 404 even with a valid token (the route-admin actuator is never published)",
              st == 404, f"HTTP {st} {txt[:120]}")

    # ============================================================ 8. the dev-secret fence (SEC-02)
    print("== 8. an ENFORCED gateway refuses to boot on the shipped dev secret")
    fence_env = dict(gw_env, SERVER_PORT=str(_free_port()))
    fence_env.pop("HELIX_AUTH_ALLOW_DEV_SECRET", None)
    fence_env.pop("HELIX_AUTH_SECRET", None)
    for label, extra in (("the shipped dev secret", {}),
                         ("a secret shorter than 32 characters", {"HELIX_AUTH_SECRET": "short-secret"})):
        fp = subprocess.Popen(["java", "-jar", str(GW_JAR)], env=dict(fence_env, **extra),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            out, _ = fp.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            fp.kill()
            out, _ = fp.communicate()
        check(f"ENFORCED with {label} exits non-zero naming GATEWAY_SECRET_FENCE",
              fp.returncode not in (0, None) and "GATEWAY_SECRET_FENCE" in (out or ""),
              f"exit {fp.returncode}; {'fence named' if 'GATEWAY_SECRET_FENCE' in (out or '') else 'fence NOT named'}")

except SystemExit:
    pass
finally:
    # Never leave a probe PENDING on the shared master engine: an OLD gateway lets the forged bulk
    # through, and a run against it must not leave the forged record in the queue. Only ids this run
    # created are touched.
    try:
        live = {r.get("id") for r in master_pending(KEY)}
        for rid in [i for i in created_ids if i in live] + [i for i in live if i not in created_ids]:
            hcall("POST", f"{CONFIG_URL}/api/masters/records/{rid}/reject?comment=gw-open-paths-probe-cleanup",
                 headers={"X-Actor": "config.checker"})
    except Exception as e:
        print(f"  WARN  probe cleanup failed: {e}")
    if gw_proc is not None:
        gw_proc.send_signal(signal.SIGTERM)
        try:
            gw_proc.wait(timeout=20)
        except Exception:
            gw_proc.kill()
    stub.shutdown()

print(f"\ngateway-open-paths e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
