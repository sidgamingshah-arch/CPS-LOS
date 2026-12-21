#!/usr/bin/env python3
"""
Session tokens, logout and revocation — e2e (review SEC-07 + ENG-05, 2026-12-13).

One codec (helix-auth `SessionToken`) is minted by config-service and verified by the gateway. Every
token carries jti, iss and aud; the gateway serves POST /auth/logout; config-service persists the
signed-out jti list (SERVICE-only); the gateway keeps a periodically refreshed cache of it, and under
ENFORCED a stale list fails closed (PERMISSIVE unchanged).

Needs the shared stack (gateway :8080, config-service :8081) and the built gateway jar. It boots two
PRIVATE gateways on OS-assigned ports (never 8080-8093) for the posture checks; the shared stack is
never reconfigured. Forged tokens are signed with HELIX_AUTH_SECRET (default: the dev secret the
shared stack runs with).

Proves:
  1. a login token carries sub / iat / exp / jti / iss / aud; /me echoes tokenId, issuer and audience;
     two logins get different jti;
  2. FORGED tokens (all signed with the real secret) are 401 at the gateway and at /me: the pre-SEC-07
     shape with no jti / iss / aud, a wrong issuer, a wrong audience, a repeated sub, a blank jti,
     plus a bad signature and an expired token;
  3. POST /auth/logout: no bearer 401, an invalid bearer 401, a valid one 204; afterwards the same token
     is 401 through the gateway and at config-service's /me, a second logout is 401, and another token of
     the same user still works;
  4. the revocation list is SERVICE-only: refused through the gateway (never forwarded), 400 with no
     X-Actor and 403 for a person directly; doubled slashes, ;params, escapes and dot segments through the
     gateway never reach it; read as system.gateway it holds the signed-out jti;
     recording needs the token itself (a garbage token is 401);
  5. a private ENFORCED gateway whose config-service is unreachable: /auth/mode says NEVER_LOADED and a
     valid bearer is 503 REVOCATION_LIST_STALE (fail closed), login-free probes stay open; the same with
     PERMISSIVE forwards the bearer (unchanged);
  6. a private ENFORCED gateway on the real config-service: list FRESH; a logout through the SHARED
     gateway reaches it on its next refresh (the token becomes 401 there).
"""
import base64
import hashlib
import hmac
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
GW = os.environ.get("HELIX_GATEWAY_URL", "http://localhost:8080").rstrip("/")
CONFIG_URL = os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081").rstrip("/")
GW_JAR = Path(os.environ.get("HELIX_GATEWAY_JAR", str(ROOT / "gateway-service" / "target" / "gateway-service.jar")))
SECRET = os.environ.get("HELIX_AUTH_SECRET", "helix-dev-secret-change-me")
ISS = os.environ.get("HELIX_AUTH_ISSUER", "helix-config-service")
AUD = os.environ.get("HELIX_AUTH_AUDIENCE", "helix-platform")
DEMO_PASSWORD = "Helix@2026"
USER = "treasury.ops"
PASS, FAIL = 0, 0
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _free_port():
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


def as_json(t):
    try:
        return json.loads(t) if t else None
    except Exception:
        return None


def bearer(tok):
    return {"Authorization": "Bearer " + tok}


def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def payload_of(tok):
    p = tok.split(".")[0]
    return base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)).decode()


def forge(payload, secret=SECRET):
    p = b64(payload.encode())
    return p + "." + b64(hmac.new(secret.encode(), p.encode(), hashlib.sha256).digest())


def login():
    st, t = hcall("POST", GW + "/config/api/auth/login", {"username": USER, "password": DEMO_PASSWORD})
    j = as_json(t) or {}
    if st != 200 or not j.get("token"):
        print(f"  ERROR login {st} {t[:200]}")
        sys.exit(1)
    return j["token"]


def whoami(base, tok):
    return hcall("GET", base + "/config/api/auth/whoami", headers=dict(bearer(tok), **{"X-Actor": "credit.head"}))


# ---------------------------------------------------------------- stub upstream (private gateways only)
class Stub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_GET(self):
        body = json.dumps({"stub": True, "actor": self.headers.get("X-Actor"), "status": "UP"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


PROCS = []


def boot_gateway(mode, config_url, stub_url, extra=None):
    port = _free_port()
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_AUTH_MODE=mode, HELIX_AUTH_ALLOW_DEV_SECRET="true",
               CONFIG_SERVICE_URL=config_url, HELIX_AUTH_REVOCATION_REFRESH_SECONDS="1",
               HELIX_AUTH_REVOCATION_MAX_STALENESS_SECONDS="5")
    for k in ("COUNTERPARTY", "ORIGINATION", "RISK", "DECISION", "PORTFOLIO", "COPILOT", "LIMIT", "WORKFLOW",
              "FINEXTRACT", "AICAM", "AUTOSCORING"):
        env[f"{k}_SERVICE_URL"] = stub_url
    env.pop("HELIX_SECURITY_MODE", None)
    env.pop("SPRING_PROFILES_ACTIVE", None)
    env.update(extra or {})
    p = subprocess.Popen(["java", "-jar", str(GW_JAR)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    PROCS.append(p)
    base = f"http://127.0.0.1:{port}"
    for _ in range(120):
        try:
            if hcall("GET", base + "/actuator/health", timeout=2)[0] == 200:
                return base
        except Exception:
            pass
        if p.poll() is not None:
            break
        time.sleep(1)
    print(f"  ERROR private {mode} gateway never came up")
    return None


try:
    st, t = hcall("GET", CONFIG_URL + "/actuator/health", timeout=10)
    if st != 200:
        print(f"  ERROR config-service not answering at {CONFIG_URL} — start the stack first")
        sys.exit(1)

    # ============================================================ 1. claims
    print("== 1. a login token carries jti / iss / aud")
    tok = login()
    claims = dict(kv.split("=", 1) for kv in payload_of(tok).split("&"))
    check("the token payload holds exactly sub, iat, exp, jti, iss, aud",
          set(claims) == {"sub", "iat", "exp", "jti", "iss", "aud"}, str(sorted(claims)))
    check(f"iss is {ISS} and aud is {AUD}", claims.get("iss") == ISS and claims.get("aud") == AUD, str(claims))
    st, t = hcall("GET", GW + "/config/api/auth/me", headers=bearer(tok))
    me = as_json(t) or {}
    check("/me echoes tokenId, issuer and audience from the verified token",
          st == 200 and me.get("tokenId") == claims.get("jti") and me.get("issuer") == ISS
          and me.get("audience") == AUD and me.get("actor") == USER, f"{st} {t[:200]}")
    tok2 = login()
    check("two logins get two different jti",
          dict(kv.split("=", 1) for kv in payload_of(tok2).split("&"))["jti"] != claims["jti"])

    # ============================================================ 2. forged tokens
    print("== 2. forged tokens (signed with the real secret) are refused")
    now = int(time.time() * 1000)
    exp = now + 600_000
    good = f"sub={USER}&iat={now}&exp={exp}&jti=e2e-{now}&iss={ISS}&aud={AUD}"
    st, t = whoami(GW, forge(good))
    check("control: a well-formed self-signed payload is accepted (so the refusals below are the claims')",
          st == 200 and (as_json(t) or {}).get("actor") == USER, f"{st} {t[:160]}")
    forgeries = {
        "the pre-SEC-07 shape (no jti / iss / aud)": forge(f"sub={USER}&iat={now}&exp={exp}"),
        "a wrong issuer": forge(good.replace(f"iss={ISS}", "iss=somebody-else")),
        "a wrong audience": forge(good.replace(f"aud={AUD}", "aud=another-platform")),
        "a repeated sub (credit.head appended)": forge(good + "&sub=credit.head"),
        "a blank jti": forge(good.replace(f"jti=e2e-{now}", "jti=")),
        "a bad signature (another secret)": forge(good, secret=SECRET + "-not"),
        "an expired token": forge(good.replace(f"exp={exp}", f"exp={now - 1000}").replace(f"iat={now}", f"iat={now - 9000}")),
    }
    for label, f in forgeries.items():
        st, t = whoami(GW, f)
        st2, _ = hcall("GET", CONFIG_URL + "/api/auth/me", headers=bearer(f))
        check(f"{label}: 401 at the gateway and at config-service /me", st == 401 and st2 == 401, f"gw {st} me {st2}")

    # ============================================================ 3. logout
    print("== 3. POST /auth/logout")
    st, t = hcall("POST", GW + "/auth/logout")
    check("no bearer: 401", st == 401, f"{st} {t[:120]}")
    st, t = hcall("POST", GW + "/auth/logout", headers=bearer(forgeries["a wrong issuer"]))
    check("an invalid bearer: 401", st == 401, f"{st} {t[:120]}")
    victim, other = login(), login()
    victim_jti = dict(kv.split("=", 1) for kv in payload_of(victim).split("&"))["jti"]
    check("precondition: the token works before logout", whoami(GW, victim)[0] == 200)
    st, t = hcall("POST", GW + "/auth/logout", headers=bearer(victim))
    check("a valid bearer: 204 with no body", st == 204 and not t, f"{st} {t[:120]}")
    st, t = whoami(GW, victim)
    check("after logout the same token is 401 through the gateway", st == 401 and "revoked" in t.lower(), f"{st} {t[:160]}")
    st, t = hcall("GET", CONFIG_URL + "/api/auth/me", headers=bearer(victim))
    check("and 401 at config-service's /me (it reads the persisted list)", st == 401, f"{st} {t[:160]}")
    st, t = hcall("POST", GW + "/auth/logout", headers=bearer(victim))
    check("a second logout of the same token: 401", st == 401, f"{st} {t[:120]}")
    st, t = whoami(GW, other)
    check("another session of the same user still works", st == 200 and (as_json(t) or {}).get("actor") == USER,
          f"{st} {t[:120]}")

    # ============================================================ 4. the list is SERVICE-only
    print("== 4. the revocation list is SERVICE-only")
    for method in ("GET", "POST"):
        st, t = hcall(method, GW + "/config/api/auth/revocations", {"token": other} if method == "POST" else None,
                      headers=dict(bearer(other), **{"X-Actor": "system.gateway"}))
        check(f"{method} through the gateway is refused (403), never forwarded", st == 403, f"{st} {t[:120]}")
    for odd in ("/config/api//auth/revocations", "/config//api/auth/revocations", "/config/api/auth/revocations/",
                "/config/api/auth/revocations;x", "/config/api/auth/%72evocations", "/config/api/auth/./revocations",
                "/config/API/auth/revocations"):
        st, t = hcall("GET", GW + odd, headers={"X-Actor": "system.gateway"})
        check(f"the odd form {odd} through the gateway is never served (403 / 400 / 404, not 200)",
              st in (400, 403, 404), f"{st} {t[:120]}")
    st, t = hcall("GET", CONFIG_URL + "/api/auth/revocations")
    check("directly with no X-Actor: 400", st == 400, f"{st} {t[:120]}")
    st, t = hcall("GET", CONFIG_URL + "/api/auth/revocations", headers={"X-Actor": "credit.head"})
    check("directly as a person: 403", st == 403, f"{st} {t[:120]}")
    st, t = hcall("GET", CONFIG_URL + "/api/auth/revocations", headers={"X-Actor": "system.decision-service"})
    check("directly as a service not on the writers list: 403", st == 403, f"{st} {t[:120]}")
    st, t = hcall("GET", CONFIG_URL + "/api/auth/revocations", headers={"X-Actor": "system.gateway"})
    rows = (as_json(t) or {}).get("revocations") or []
    check("read as system.gateway it lists the signed-out jti with its expiry",
          st == 200 and any(r.get("jti") == victim_jti and r.get("expiresAtMillis", 0) > now for r in rows),
          f"{st} {t[:200]}")
    st, t = hcall("POST", CONFIG_URL + "/api/auth/revocations", {"token": "not.a-token"},
                  headers={"X-Actor": "system.gateway"})
    check("recording needs a real token: a garbage token is 401", st == 401, f"{st} {t[:120]}")

    # ============================================================ 5. stale list
    if not GW_JAR.exists():
        print(f"  ERROR gateway jar missing at {GW_JAR}")
        FAIL += 1
        raise SystemExit
    stub_port = _free_port()
    stub = http.server.ThreadingHTTPServer(("127.0.0.1", stub_port), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    STUB = f"http://127.0.0.1:{stub_port}"
    dead = f"http://127.0.0.1:{_free_port()}"     # nothing listens here
    live = login()

    print("== 5. a stale revocation list fails closed under ENFORCED only")
    enf_dead = boot_gateway("ENFORCED", dead, STUB)
    if enf_dead:
        st, t = hcall("GET", enf_dead + "/auth/mode")
        rv = (as_json(t) or {}).get("revocations") or {}
        check("ENFORCED, config-service unreachable: /auth/mode reports the list NEVER_LOADED and its source",
              rv.get("state") == "NEVER_LOADED" and "config-service" in str(rv.get("source")), str(rv))
        st, t = hcall("GET", enf_dead + "/counterparty/api/anything", headers=bearer(live))
        check("a valid bearer is 503 REVOCATION_LIST_STALE (fail closed)",
              st == 503 and "REVOCATION_LIST_STALE" in t, f"{st} {t[:200]}")
        st, t = hcall("GET", enf_dead + "/counterparty/actuator/health")
        check("an open probe path is unaffected (200)", st == 200, f"{st}")
        st, t = hcall("GET", enf_dead + "/counterparty/api/anything")
        check("a token-less request is still 401", st == 401, f"{st}")
    perm_dead = boot_gateway("PERMISSIVE", dead, STUB)
    if perm_dead:
        st, t = hcall("GET", perm_dead + "/counterparty/api/anything", headers=bearer(live))
        check("PERMISSIVE, same outage: the bearer is forwarded with its subject (unchanged)",
              st == 200 and (as_json(t) or {}).get("actor") == USER, f"{st} {t[:160]}")

    # ============================================================ 6. propagation
    print("== 6. a logout on one gateway reaches another on its next refresh")
    enf_live = boot_gateway("ENFORCED", CONFIG_URL, STUB)
    if enf_live:
        fresh = False
        for _ in range(20):
            rv = (as_json(hcall("GET", enf_live + "/auth/mode")[1]) or {}).get("revocations") or {}
            if rv.get("state") == "FRESH":
                fresh = True
                break
            time.sleep(0.5)
        check("ENFORCED on the real config-service: the list is FRESH", fresh, str(rv))
        t3 = login()
        st, t = hcall("GET", enf_live + "/counterparty/api/anything", headers=bearer(t3))
        check("a live token is forwarded there", st == 200 and (as_json(t) or {}).get("actor") == USER, f"{st} {t[:120]}")
        st, _ = hcall("POST", GW + "/auth/logout", headers=bearer(t3))
        check("logout through the SHARED gateway: 204", st == 204, f"{st}")
        refused = False
        for _ in range(20):
            if hcall("GET", enf_live + "/counterparty/api/anything", headers=bearer(t3))[0] == 401:
                refused = True
                break
            time.sleep(0.5)
        check("the private gateway refuses that token within its refresh interval (401)", refused)
        st, t = hcall("GET", enf_live + "/counterparty/api/anything", headers=bearer(other))
        check("an unrevoked token still passes there", st == 200, f"{st}")
except SystemExit:
    pass
finally:
    for p in PROCS:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=20)
        except Exception:
            p.kill()

print(f"\nauth-session e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
