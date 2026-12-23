#!/usr/bin/env python3
"""
Gateway path normal form, the route-admin actuator and the security-mode boot guard — stack-free (review 2026-12-23).

The gateway's module-internal blocks (route ids `finextract-module-auth-blocked`, `autoscoring-module-cps-blocked`) are
literal PathPattern predicates. PathPattern neither collapses '//' nor reads an escaped '/' as a separator, so
`POST /autoscoring/api//cps/answers`, `/autoscoring//api/cps/answers` or `/autoscoring/api%2Fcps/answers` missed the
block while the module's catch-all still matched; StripPrefix dropped the empty segment and the Python module
percent-decoded the rest, so the request reached Auto-scoring's server-to-server answers door (and
`/finextract/api/v1//auth/login` FinExtract's login). Now gateway-service `PathNormalFormFilter` (a WebFilter, highest
precedence: around the whole dispatcher, so before every handler mapping and every global filter) refuses a raw path
that is not in normal form — an empty segment, a '.' / '..' segment, a percent-encoding at any depth of '/', '\\' or
'.', a backslash, or a ';' parameter on a module route — with 400 PATH_NOT_NORMAL on every module route and every route
with a `-blocked` twin (read from the route table: /config, /finextract, /aicam, /autoscoring).

Also: the gateway's actuator no longer lists Spring Cloud Gateway's route-administration endpoint (`gateway`) and pins
its access to none, so no single setting publishes it; and an unknown or blank `helix.security.mode` refuses to boot
(helix-auth `SecurityModes`, applied by helix-common's `SecurityModeEnvironmentPostProcessor` on every servlet service
and by the gateway's `SecurityModeGuard`) instead of silently running Spring Boot's default chain / the HMAC branch.

STACK-FREE: it never calls the shared stack (8080-8093 / 8101-8110 / 5173). It boots PRIVATE gateways from the built
jar on OS-assigned ports. Five upstreams (config, risk and the three modules) point at a recording STUB on its own
free port, which also answers the gateway's signed-out sessions read (`GET /api/auth/revocations`, an empty list) so
an ENFORCED gateway accepts a bearer; every other *_SERVICE_URL points at a released free port (dead). A token is
minted with the gateway's own helix-auth codec (`SessionToken`, from the jar) under a random secret. The boot guard is
also proved on one built servlet service jar (HELIX_SERVICE_JAR, default copilot-service), every *_SERVICE_URL dead,
its data in a temporary directory. HELIX_GATEWAY_JAR / HELIX_SERVICE_JAR run it against another build (the pre-fix
jars fail 2, 3, 4, 6, 7 and 8).

Proves:
  1. the PERMISSIVE gateway boots on HELIX_SECURITY_MODE=NONE (the rule is case-insensitive, like the chains'
     conditions) and names the scope it read from the route table;
  2. THE FINDING: every non-normal spelling of BOTH blocked module paths — '//' inside, after the prefix and leading,
     %2F / %2f / %5C, %252F / %255C, '.' / '..' / '..;' / %2E%2E / %252E%252E segments, a ';' or %3B parameter, a
     backslash — is 400 PATH_NOT_NORMAL (one plain sentence that never echoes the path; a raw backslash is already 400
     at the HTTP layer) and never reaches the module;
  3. the same under ENFORCED: token-less it is the new 400 (before the authentication filter's 401), WITH a valid
     person bearer it is 400 (that is the ENFORCED bypass), never forwarded; the literal blocked paths keep their codes
     (token-less 401, with the token the route's 403) and a normal module read with the token is forwarded carrying
     the token's subject;
  4. PLACEMENT: an in-scope path that matches no route ('//autoscoring/...') is 400 while an out-of-scope one
     ('//risk/...') is the dispatcher's 404 — the filter answered before any handler mapping; the refusal is counted
     with route="none" while a 413 from the size filter (a global filter, after routing) carries its route id;
  5. NOTHING ELSE CHANGES: normal-form reads and writes on the module and config routes (a trailing slash, an
     escaped ordinary character), the probes (gateway /actuator/health|info, /auth/mode, /<route>/actuator/health
     GET + HEAD), the login, the login screen's security-mode read, CORS preflights (a routed one and the gateway's
     own /auth/mode), and the existing refusals with their codes (the blocked routes' 403, config's signed-out list
     and client-token door 403 — their ';' form too, the portal's own 400, the 413, ENFORCED's 401 and an
     out-of-scope near-miss's 401); a non-normal path on a route with no blocked twin is left to its service;
  6. the route-admin actuator (/actuator/gateway/**) is 404, and stays unpublished under each SINGLE setting that
     could publish it: its access or its exposure is overridden by the other pin, and its legacy enabled flag, which
     published it alone before, now stops the boot (mutually exclusive with the pinned access);
  7. an unknown, blank or space-padded helix.security.mode stops the gateway AND a servlet service before they start,
     naming the value, where it was set (the environment variable, or SPRING_APPLICATION_JSON — never assumed) and
     the accepted set (SECURITY_MODE_UNKNOWN); 'None' starts a service normally;
  8. EITHER SIGNAL ALONE keeps a route in scope at run time: a gateway given one extra config file (the shipped routes
     plus a block named `scoring-answers-refused` that answers SetStatus=403 and a module route named `scoring-gateway`
     that strips X-CPS-Roles — neither id follows the -blocked / -module convention) logs /scoring in both sets, refuses
     the non-normal spellings of its blocked path (and a ';' on it), keeps the literal block's 403 and forwards a
     normal read. (The naming convention itself is pinned by the gateway's PathNormalFormScopeTest at build time.)
"""
import http.client
import http.server
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW_JAR = Path(os.environ.get("HELIX_GATEWAY_JAR", str(ROOT / "gateway-service" / "target" / "gateway-service.jar")))
SERVICE_JAR = Path(os.environ.get("HELIX_SERVICE_JAR",
                                  str(ROOT / "copilot-service" / "target" / "copilot-service.jar")))
PASS, FAIL = 0, 0
NONCE = str(int(time.time() * 1000))
SUBJECT = "credit.analyst"
SERVICES = ("CONFIG", "COUNTERPARTY", "ORIGINATION", "RISK", "DECISION", "PORTFOLIO", "COPILOT", "LIMIT", "WORKFLOW",
            "FINEXTRACT", "AICAM", "AUTOSCORING")
STUBBED = ("CONFIG", "RISK", "FINEXTRACT", "AICAM", "AUTOSCORING")
SCOPE_LINE = ("path normal form is enforced before routing on [aicam, autoscoring, config, finextract]"
              " (a ';' parameter refused on [aicam, autoscoring, finextract])")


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


def hcall(port, method, path, body=None, headers=None, timeout=20):
    """(status, headers, text). The request line carries `path` byte for byte (escapes, '//', ';', '\\' included)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    h = dict(headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    try:
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read().decode(errors="replace")
    finally:
        c.close()


def as_json(txt):
    try:
        return json.loads(txt) if txt else None
    except Exception:
        return None


# ---------------------------------------------------------------- recording stub upstream
SEEN = []           # (method, path, x-actor, authorization) of every request that reached the stub
SEEN_LOCK = threading.Lock()


class Stub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"     # one request per connection: an unread body can never desync

    def _answer(self, with_body=True):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        with SEEN_LOCK:
            SEEN.append((self.command, self.path, self.headers.get("X-Actor"), self.headers.get("Authorization")))
        if self.path.split("?")[0] == "/api/auth/revocations":
            payload = json.dumps({"revocations": [], "barredSubjects": []}).encode()   # an ENFORCED gateway's read
        else:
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

    def do_DELETE(self):
        self._answer()

    def do_OPTIONS(self):
        self._answer()

    def log_message(self, *a):
        pass


def seen(marker):
    with SEEN_LOCK:
        return [s for s in SEEN if marker in s[1]]


# ---------------------------------------------------------------- private processes
WORK = Path(tempfile.mkdtemp(prefix="gw-path-normal-"))
PROCS = []


def base_env(extra):
    """This process's environment without any Helix / Spring / management setting, plus `extra`."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("HELIX_", "SPRING_", "MANAGEMENT_", "SERVER_")) and not k.endswith("_SERVICE_URL")}
    env.update(extra)
    return env


def service_urls(stub, dead, stubbed=STUBBED):
    return {f"{s}_SERVICE_URL": (stub if s in stubbed else dead) for s in SERVICES}


def boot(jar, env, name, health_path="/actuator/health", wait=150):
    """Start a jar and wait for its health probe. (proc, port, log path); proc is None when it never came up."""
    port = int(env["SERVER_PORT"])
    log = WORK / f"{name}.log"
    p = subprocess.Popen(["java", "-jar", str(jar)], env=env, cwd=str(WORK),
                         stdout=open(log, "w"), stderr=subprocess.STDOUT)
    PROCS.append(p)
    for _ in range(wait):
        try:
            st, _h, _t = hcall(port, "GET", health_path, timeout=2)
            if st == 200:
                return p, port, log
        except Exception:
            pass
        if p.poll() is not None:
            break
        time.sleep(1)
    stop(p)
    return None, port, log


def stop(p):
    if p is None or p.poll() is not None:
        return
    p.send_signal(signal.SIGTERM)
    try:
        p.wait(timeout=20)
    except Exception:
        p.kill()


def run_to_exit(jar, env, timeout=120):
    """(exit code, output) of a jar expected to stop by itself; killed (code None) if it is still up at the timeout."""
    p = subprocess.Popen(["java", "-jar", str(jar)], env=env, cwd=str(WORK),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    PROCS.append(p)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out or ""
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
        return None, out or ""


def metrics(port):
    """{(reason, route): count} of helix_gateway_refusals_total from the gateway's loopback scrape listener."""
    out = {}
    try:
        st, _h, t = hcall(port, "GET", "/metrics", timeout=5)
    except Exception:
        return out
    for line in t.splitlines():
        m = re.match(r'^helix_gateway_refusals_total\{([^}]*)\}\s+([0-9.eE+-]+)$', line.strip())
        if m:
            labels = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
            out[(labels.get("reason"), labels.get("route"))] = float(m.group(2))
    return out


def mint_token(secret, subject):
    """A person token from the gateway's OWN codec (helix-auth SessionToken, read out of the gateway jar)."""
    with zipfile.ZipFile(GW_JAR) as z:
        name = next(n for n in z.namelist() if re.match(r"BOOT-INF/lib/helix-auth-.*\.jar$", n))
        (WORK / "helix-auth.jar").write_bytes(z.read(name))
    src = WORK / "Mint.java"
    src.write_text("public class Mint { public static void main(String[] a) { System.out.print("
                   "com.helix.auth.SessionToken.mint(a[0], a[1], 900, com.helix.auth.SessionToken.DEFAULT_ISSUER, "
                   "com.helix.auth.SessionToken.DEFAULT_AUDIENCE)); } }\n")
    r = subprocess.run(["java", "-cp", str(WORK / "helix-auth.jar"), str(src), secret, subject],
                       capture_output=True, text=True, timeout=120)
    return r.stdout.strip() if r.returncode == 0 else None


def refused_path_not_normal(st, t, path):
    """400 PATH_NOT_NORMAL with one plain sentence that does not echo the path."""
    b = as_json(t) or {}
    msg = str(b.get("message") or "")
    return (st == 400 and b.get("code") == "PATH_NOT_NORMAL"
            and msg.startswith("The request path is not in normal form because ") and msg.endswith(".")
            and ". " not in msg and "\n" not in msg and path.split("?")[0] not in msg)


# The two blocked module paths, each as (prefix, the module's own path split in segments).
BLOCKED = (("Auto-scoring's /api/cps/answers", "/autoscoring", ["api", "cps", "answers"]),
           ("FinExtract's /api/v1/auth/login", "/finextract", ["api", "v1", "auth", "login"]))


def variants(prefix, segs):
    """Every non-normal spelling of prefix + segs the filter must refuse, as (label, path, http_layer_400_ok)."""
    a, rest = segs[0], segs[1:]
    j = "/".join
    last2, head = segs[-2:], segs[:-2]
    return [
        ("a doubled slash inside", f"{prefix}/{j(head)}//{j(last2)}", False),
        ("a doubled slash after the prefix", f"{prefix}//{j(segs)}", False),
        ("a leading doubled slash", f"/{prefix}/{j(segs)}", False),
        ("a trailing doubled slash", f"{prefix}/{j(segs)}//", False),
        ("%2F for the separator", f"{prefix}/{j(head)}%2F{j(last2)}", False),
        ("%2f (lower case)", f"{prefix}/{a}%2f{j(rest)}", False),
        ("%5C (an escaped backslash)", f"{prefix}/{j(head)}%5C{j(last2)}", False),
        ("%5c (lower case)", f"{prefix}/{a}%5c{j(rest)}", False),
        ("%252F (double-encoded '/')", f"{prefix}/{j(head)}%252F{j(last2)}", False),
        ("%255C (double-encoded backslash)", f"{prefix}/{a}%255C{j(rest)}", False),
        ("a '..' segment", f"{prefix}/{a}/x/../{j(rest)}", False),
        ("a '.' segment", f"{prefix}/{a}/./{j(rest)}", False),
        ("a '..;' segment", f"{prefix}/{a}/x/..;/{j(rest)}", False),
        ("%2E%2E (an encoded '..')", f"{prefix}/{a}/x/%2E%2E/{j(rest)}", False),
        ("%2e (an encoded '.')", f"{prefix}/{a}/%2e/{j(rest)}", False),
        ("%252E%252E (double-encoded '..')", f"{prefix}/{a}/x/%252E%252E/{j(rest)}", False),
        ("a ';' parameter", f"{prefix}/{j(head)};x=1/{j(last2)}", False),
        ("%3B (an encoded ';')", f"{prefix}/{j(head)}%3Bx/{j(last2)}", False),
        ("a raw backslash", f"{prefix}/{j(head)}\\{j(last2)}", True),
    ]


stub = None
try:
    # ============================================================ 0. preconditions
    for jar, what in ((GW_JAR, "gateway-service"), (SERVICE_JAR, "servlet service")):
        if not jar.exists():
            print(f"  ERROR {what} jar not present at {jar} — build the reactor first")
            FAIL += 1
            raise SystemExit
    STUB_PORT = _free_port()
    stub = http.server.ThreadingHTTPServer(("127.0.0.1", STUB_PORT), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    STUB = f"http://127.0.0.1:{STUB_PORT}"
    DEAD = f"http://127.0.0.1:{_free_port()}"      # released: nothing listens there

    # ============================================================ 1. the PERMISSIVE gateway and its scope
    print("== 1. a PERMISSIVE private gateway (HELIX_SECURITY_MODE=NONE) and the scope it read from the route table")
    SCRAPE = _free_port()
    a_env = base_env(dict(service_urls(STUB, DEAD), SERVER_PORT=str(_free_port()), HELIX_SECURITY_MODE="NONE",
                          HELIX_METRICS_SCRAPE_PORT=str(SCRAPE), HELIX_GATEWAY_LIMITS_SIZE_MAX_BYTES="4096"))
    gw_a, A, a_log = boot(GW_JAR, a_env, "gateway-permissive")
    check("the gateway starts with HELIX_SECURITY_MODE=NONE (an accepted mode in another letter case)",
          gw_a is not None, a_log.read_text()[-600:] if a_log.exists() else "")
    if gw_a is None:
        raise SystemExit
    st, _h, t = hcall(A, "GET", "/auth/mode")
    mode = as_json(t) or {}
    check("...it is PERMISSIVE on the HMAC branch (/auth/mode)", st == 200 and mode.get("mode") == "PERMISSIVE",
          f"{st} {t[:200]}")
    check("...and its log names the scope read from the route table: /config, /finextract, /aicam, /autoscoring "
          "(';' on the three module routes)", SCOPE_LINE in a_log.read_text(), "scope line not found")

    # ============================================================ 2. the finding, PERMISSIVE
    print("== 2. THE FINDING: every non-normal spelling of both blocked module paths is 400 PATH_NOT_NORMAL, "
          "never forwarded")
    for label, prefix, segs in BLOCKED:
        for i, (how, path, http_layer) in enumerate(variants(prefix, segs)):
            marker = f"p2-{prefix[1:4]}{i}-{NONCE}"
            st, _h, t = hcall(A, "POST", f"{path}?m={marker}", {"cps_reference": "probe", "username": "admin"},
                              headers={"X-Actor": "rm.user"})
            if http_layer:
                ok = st == 400 and (not t.strip() or refused_path_not_normal(st, t, path))
                want = "400 (the HTTP layer refuses a raw backslash before any filter)"
            else:
                ok = refused_path_not_normal(st, t, path)
                want = "400 PATH_NOT_NORMAL"
            check(f"{label} with {how} ({path}) is {want}", ok, f"HTTP {st} {t[:200]}")
            check(f"...and never reached the module ({how})", seen(marker) == [], str(seen(marker)))

    # ============================================================ 3. the finding, ENFORCED
    print("== 3. the same under ENFORCED: token-less and with a VALID person bearer, never forwarded")
    SECRET = secrets.token_urlsafe(36)
    b_env = base_env(dict(service_urls(STUB, DEAD), SERVER_PORT=str(_free_port()), HELIX_AUTH_MODE="ENFORCED",
                          HELIX_AUTH_SECRET=SECRET))
    gw_b, B, b_log = boot(GW_JAR, b_env, "gateway-enforced")
    check("an ENFORCED private gateway starts (a random secret, not the dev one)", gw_b is not None,
          b_log.read_text()[-600:] if b_log.exists() else "")
    if gw_b is None:
        raise SystemExit
    rv = {}
    for _ in range(40):
        rv = (as_json(hcall(B, "GET", "/auth/mode")[2]) or {}).get("revocations") or {}
        if rv.get("state") == "FRESH":
            break
        time.sleep(0.5)
    check("...its signed-out sessions list (read from the stub standing in for config-service) is FRESH",
          rv.get("state") == "FRESH", str(rv))
    TOKEN = mint_token(SECRET, SUBJECT)
    check("a person token is minted with the gateway's own helix-auth codec", bool(TOKEN), str(TOKEN)[:40])
    marker = f"p3-read-{NONCE}"
    st, _h, t = hcall(B, "GET", f"/aicam/api/v1/me?m={marker}",
                      headers={"Authorization": f"Bearer {TOKEN}", "X-Actor": "credit.head"})
    hits = seen(marker)
    check("a normal-form module read WITH the token is forwarded, carrying the token's subject (not the client's)",
          st == 200 and len(hits) == 1 and hits[0][2] == SUBJECT, f"HTTP {st} {hits}")
    for label, prefix, segs in BLOCKED:
        plain = f"{prefix}/{'/'.join(segs)}"
        for how, hdrs, want in (("token-less", {}, 401),
                                ("with a valid person token", {"Authorization": f"Bearer {TOKEN}"}, 403)):
            marker = f"p3-lit-{prefix[1:4]}{want}-{NONCE}"
            st, _h, t = hcall(B, "POST", f"{plain}?m={marker}", {"username": "admin"}, headers=hdrs)
            check(f"the literal {label} keeps its code {how} ({want}), never forwarded",
                  st == want and seen(marker) == [], f"HTTP {st} {t[:120]} {seen(marker)}")
        for i, (how, path, http_layer) in enumerate(variants(prefix, segs)):
            if http_layer:
                continue
            for j, (who, hdrs) in enumerate((("token-less", {}),
                                             ("with a valid person token", {"Authorization": f"Bearer {TOKEN}"}))):
                marker = f"p3-{prefix[1:4]}{i}{j}-{NONCE}"
                st, _h, t = hcall(B, "POST", f"{path}?m={marker}", {"cps_reference": "probe", "username": "admin"},
                                  headers=hdrs)
                check(f"ENFORCED, {who}: {label} with {how} is 400 PATH_NOT_NORMAL, never forwarded",
                      refused_path_not_normal(st, t, path) and seen(marker) == [],
                      f"HTTP {st} {t[:160]} {seen(marker)}")

    # ============================================================ 4. placement
    print("== 4. placement: before every handler mapping (route lookup included) and before every global filter")
    st, _h, t = hcall(A, "GET", f"//autoscoring/api/models?m=p4a-{NONCE}")
    check("an in-scope path that matches NO route (//autoscoring/...) is the filter's 400, not the dispatcher's 404",
          refused_path_not_normal(st, t, "//autoscoring/api/models"), f"HTTP {st} {t[:160]}")
    st, _h, t = hcall(A, "GET", f"//risk/api/x?m=p4b-{NONCE}")
    check("...while an out-of-scope one (//risk/...) is the dispatcher's 404: no route, and not this filter's",
          st == 404 and "PATH_NOT_NORMAL" not in t, f"HTTP {st} {t[:160]}")
    before = metrics(SCRAPE)
    hcall(A, "POST", f"/aicam/api//cases?m=p4c-{NONCE}", {})
    marker = f"p4d-{NONCE}"
    st413, _h, t413 = hcall(A, "POST", f"/aicam/api/cases?m={marker}", b"x" * 5000,
                            headers={"Content-Type": "application/octet-stream"})
    after = metrics(SCRAPE)
    pnn = after.get(("PATH_NOT_NORMAL", "none"), 0) - before.get(("PATH_NOT_NORMAL", "none"), 0)
    big = after.get(("PAYLOAD_TOO_LARGE", "aicam-module"), 0) - before.get(("PAYLOAD_TOO_LARGE", "aicam-module"), 0)
    check("the refusal is counted helix_gateway_refusals_total{reason=PATH_NOT_NORMAL, route=none}: no route chosen yet",
          pnn >= 1 and not any(k[0] == "PATH_NOT_NORMAL" and k[1] != "none" for k in after), str(after))
    check("...while the size filter's 413 (a global filter, after routing) is counted on its route (aicam-module)",
          st413 == 413 and (as_json(t413) or {}).get("code") == "PAYLOAD_TOO_LARGE" and big >= 1
          and seen(marker) == [], f"HTTP {st413} {t413[:120]} {after}")

    # ============================================================ 5. nothing else changes
    print("== 5. normal-form requests, the probes, CORS preflights and every existing refusal are unchanged")
    for i, (method, path, fwd) in enumerate((
            ("GET", "/aicam/api/v1/me", "/api/v1/me"),
            ("GET", "/autoscoring/api/models/CORP_V1/config/history", "/api/models/CORP_V1/config/history"),
            ("GET", "/finextract/api/v1/documents", "/api/v1/documents"),
            ("POST", "/autoscoring/api/cases", "/api/cases"),
            ("GET", "/aicam/api/cases/", "/api/cases/"),
            ("GET", "/aicam/api/cases/A%20B", "/api/cases/A%20B"),
            ("GET", "/config/api/masters/LLM_PRICE/openai%3Agpt", "/api/masters/LLM_PRICE/openai%3Agpt"),
            ("GET", "/config/api/security/mode", "/api/security/mode"),
            ("POST", "/config/api/auth/login", "/api/auth/login"),
            ("GET", "/config/actuator/health", "/actuator/health"),
            ("HEAD", "/config/actuator/health", "/actuator/health"),
            ("GET", "/aicam/actuator/health", "/actuator/health"))):
        marker = f"p5n{i}-{NONCE}"
        st, _h, t = hcall(A, method, f"{path}?m={marker}", {"a": 1} if method == "POST" else None,
                          headers={"X-Actor": "rm.user"})
        hits = seen(marker)
        check(f"{method} {path} is forwarded unchanged (200, upstream path {fwd})",
              st == 200 and len(hits) == 1 and hits[0][1].split("?")[0] == fwd, f"HTTP {st} {hits}")
    for path in ("/actuator/health", "/actuator/info", "/auth/mode"):
        st, _h, t = hcall(A, "GET", path)
        check(f"the gateway's own GET {path} is 200", st == 200, f"HTTP {st} {t[:120]}")
    marker = f"p5c-{NONCE}"
    st, h, t = hcall(A, "OPTIONS", f"/aicam/api/v1/me?m={marker}",
                     headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                              "Access-Control-Request-Headers": "content-type,x-actor"})
    check("a routed CORS preflight is answered by the gateway (200, Access-Control-Allow-Origin), never forwarded",
          st == 200 and h.get("access-control-allow-origin") == "http://localhost:5173" and seen(marker) == [],
          f"HTTP {st} {h} {seen(marker)}")
    st, h, t = hcall(A, "OPTIONS", "/auth/mode", headers={"Origin": "http://localhost:5173",
                                                          "Access-Control-Request-Method": "GET"})
    check("...and the gateway's own /auth/mode preflight likewise",
          st == 200 and h.get("access-control-allow-origin") == "http://localhost:5173", f"HTTP {st} {h}")
    for i, (label, method, path, want, text) in enumerate((
            ("Auto-scoring's literal /api/cps/answers", "POST", "/autoscoring/api/cps/answers", 403, None),
            ("FinExtract's literal login", "POST", "/finextract/api/v1/auth/login", 403, None),
            ("config's signed-out list", "GET", "/config/api/auth/revocations", 403, "signed-out sessions list"),
            ("config's signed-out list with a ';' (a config route takes no module rule)", "GET",
             "/config/api/auth/revocations;x", 403, "signed-out sessions list"),
            ("config's client-token door", "POST", "/config/api/auth/client-token", 403, "client-credentials grant"),
            ("a portal traversal (the authentication filter's own 400)", "POST",
             "/counterparty/api/portal/../../api/counterparties", 400, "Malformed portal path"))):
        marker = f"p5r{i}-{NONCE}"
        st, _h, t = hcall(A, method, f"{path}?m={marker}", {"a": 1} if method == "POST" else None)
        check(f"{label} keeps its refusal ({want}{', ' + repr(text) if text else ''}), never forwarded",
              st == want and (text is None or text in t) and "PATH_NOT_NORMAL" not in t and seen(marker) == [],
              f"HTTP {st} {t[:160]} {seen(marker)}")
    marker = f"p5o-{NONCE}"
    st, _h, t = hcall(A, "GET", f"/risk/api//x?m={marker}")
    hits = seen(marker)
    check("a non-normal path on a route with no blocked twin (/risk/api//x) is left to its service "
          "(forwarded, StripPrefix-collapsed to /api/x; the service's firewall decides the rest)",
          st == 200 and len(hits) == 1 and hits[0][1].split("?")[0] == "/api/x", f"HTTP {st} {hits}")
    marker = f"p5e1-{NONCE}"
    st, _h, t = hcall(B, "GET", f"/risk/api/x?m={marker}", headers={"X-Actor": "rm.user"})
    check("ENFORCED: a token-less normal read is still the authentication filter's 401, never forwarded",
          st == 401 and seen(marker) == [], f"HTTP {st} {t[:120]}")
    marker = f"p5e2-{NONCE}"
    st, _h, t = hcall(B, "GET", f"/risk/actuator%2Fhealth?m={marker}",
                      headers={"Authorization": "Bearer not.a.valid.token"})
    check("ENFORCED: an out-of-scope near-miss probe (/risk/actuator%2Fhealth, invalid bearer) is still 401",
          st == 401 and seen(marker) == [], f"HTTP {st} {t[:120]}")
    marker = f"p5e3-{NONCE}"
    st, _h, t = hcall(B, "GET", f"/config/actuator/health?m={marker}",
                      headers={"Authorization": "Bearer not.a.valid.token"})
    check("ENFORCED: the open probe /config/actuator/health still passes token-unverified (forwarded)",
          st == 200 and len(seen(marker)) == 1, f"HTTP {st} {seen(marker)}")

    # ============================================================ 6. the route-admin actuator
    print("== 6. the route-admin actuator is never published, not even by one setting")
    for method, path in (("GET", "/actuator/gateway/routes"), ("GET", "/actuator/gateway/routedefinitions"),
                         ("POST", "/actuator/gateway/refresh")):
        st, _h, t = hcall(A, method, path, {} if method == "POST" else None)
        check(f"{method} {path} is 404", st == 404, f"HTTP {st} {t[:120]}")
    for setting, value in (("MANAGEMENT_ENDPOINT_GATEWAY_ACCESS", "unrestricted"),
                           ("MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE", "health,info,gateway"),
                           ("MANAGEMENT_ENDPOINT_GATEWAY_ENABLED", "true")):
        env = base_env(dict(service_urls(DEAD, DEAD, ()), SERVER_PORT=str(_free_port()), **{setting: value}))
        p, port, log = boot(GW_JAR, env, f"gateway-{setting.lower()}", wait=90)
        if p is None:
            # Spring Boot refuses the legacy flag beside the pinned access: both are named, nothing starts.
            out = log.read_text() if log.exists() else ""
            check(f"with only {setting}={value} the route-admin endpoint is not published: the gateway refuses to "
                  "start, the flag being mutually exclusive with the pinned access",
                  setting == "MANAGEMENT_ENDPOINT_GATEWAY_ENABLED" and "APPLICATION FAILED TO START" in out
                  and "mutually exclusive" in out and "management.endpoint.gateway.access" in out
                  and "management.endpoint.gateway.enabled" in out, out[-400:])
            continue
        st, _h, t = hcall(port, "GET", "/actuator/gateway/routes")
        check(f"with only {setting}={value} GET /actuator/gateway/routes is still 404", st == 404, f"HTTP {st} {t[:120]}")
        stop(p)

    # ============================================================ 7. the security-mode boot guard
    print("== 7. an unknown or blank helix.security.mode stops the gateway and a servlet service before they start")
    for value in ("bogus", "", "oidc "):
        env = base_env(dict(service_urls(DEAD, DEAD, ()), SERVER_PORT=str(_free_port()), HELIX_SECURITY_MODE=value))
        rc, out = run_to_exit(GW_JAR, env)
        check(f"the gateway with HELIX_SECURITY_MODE={value!r} exits non-zero naming SECURITY_MODE_UNKNOWN, the value, "
              "the environment variable it came from and none / oidc / ldap",
              rc not in (None, 0) and "SECURITY_MODE_UNKNOWN" in out
              and f"is '{value}', from System Environment Property \"HELIX_SECURITY_MODE\"," in out
              and "none (the default), oidc or ldap" in out, f"exit {rc}; {out[-300:]}")
    SAML = json.dumps({"helix": {"security": {"mode": "saml"}}})
    env = base_env(dict(service_urls(DEAD, DEAD, ()), SERVER_PORT=str(_free_port()), SPRING_APPLICATION_JSON=SAML))
    rc, out = run_to_exit(GW_JAR, env)
    check("the gateway with the value in SPRING_APPLICATION_JSON (no HELIX_SECURITY_MODE) is refused naming THAT "
          "source, not the environment variable",
          rc not in (None, 0) and "is 'saml', from System Environment Property \"SPRING_APPLICATION_JSON\"," in out
          and "HELIX_SECURITY_MODE\"," not in out, f"exit {rc}; {out[-300:]}")
    data_dir = WORK / "service-data"
    data_dir.mkdir()
    for value in ("bogus", ""):
        env = base_env(dict(service_urls(DEAD, DEAD, ()), SERVER_PORT=str(_free_port()), HELIX_DATA_DIR=str(data_dir),
                            HELIX_SECURITY_MODE=value))
        rc, out = run_to_exit(SERVICE_JAR, env)
        check(f"{SERVICE_JAR.stem} with HELIX_SECURITY_MODE={value!r} exits non-zero naming SECURITY_MODE_UNKNOWN "
              "and where the value came from (it used to start on Spring Boot's default chain)",
              rc not in (None, 0) and "SECURITY_MODE_UNKNOWN" in out
              and f"is '{value}', from System Environment Property \"HELIX_SECURITY_MODE\"," in out,
              f"exit {rc}; {out[-300:]}")
    env = base_env(dict(service_urls(DEAD, DEAD, ()), SERVER_PORT=str(_free_port()), HELIX_DATA_DIR=str(data_dir),
                        SPRING_APPLICATION_JSON=SAML))
    rc, out = run_to_exit(SERVICE_JAR, env)
    check(f"{SERVICE_JAR.stem} with the value in SPRING_APPLICATION_JSON is refused naming that source",
          rc not in (None, 0) and "is 'saml', from System Environment Property \"SPRING_APPLICATION_JSON\"," in out,
          f"exit {rc}; {out[-300:]}")
    env = base_env(dict(service_urls(DEAD, DEAD, ()), SERVER_PORT=str(_free_port()), HELIX_DATA_DIR=str(data_dir),
                        HELIX_SECURITY_MODE="None"))
    p, port, log = boot(SERVICE_JAR, env, "service-none", wait=180)
    ok = p is not None
    st, t = None, ""
    if ok:
        st, _h, t = hcall(port, "GET", "/api/security/mode")
    check(f"{SERVICE_JAR.stem} with HELIX_SECURITY_MODE='None' starts on the Helix chain (health 200, "
          "/api/security/mode open)", ok and st == 200 and str((as_json(t) or {}).get("mode", "")).lower() == "none",
          f"up={ok} {st} {t[:160]} {log.read_text()[-400:] if not ok and log.exists() else ''}")
    stop(p)

    # ============================================================ 8. either signal alone, at run time
    print("== 8. either signal alone keeps a route in scope: a block and a module route added under other ids")
    shipped = (ROOT / "gateway-service" / "src" / "main" / "resources" / "application.yml").read_text().splitlines()
    at = shipped.index("          routes:")
    end = next(i for i in range(at + 1, len(shipped))
               if shipped[i].strip() and len(shipped[i]) - len(shipped[i].lstrip()) < 12)
    extra = WORK / "extra-routes.yml"
    # A list is bound from ONE property source, so the extra file restates the shipped routes and appends two.
    extra.write_text("\n".join(["spring:", "  cloud:", "    gateway:", "      server:", "        webflux:"]
                               + shipped[at:end] + [
        "            - id: scoring-answers-refused",
        "              uri: no://op",
        "              predicates:",
        "                - Path=/scoring/api/cps/**",
        "              filters:",
        "                - SetStatus=403",
        "            - id: scoring-gateway",
        "              uri: ${AUTOSCORING_SERVICE_URL:http://localhost:8093}",
        "              predicates:",
        "                - Path=/scoring/**",
        "              filters:",
        "                - StripPrefix=1",
        "                - RemoveRequestHeader=X-CPS-Roles"]) + "\n")
    env = base_env(dict(service_urls(STUB, DEAD), SERVER_PORT=str(_free_port()),
                        SPRING_CONFIG_ADDITIONAL_LOCATION=f"file:{extra}"))
    p, port, log = boot(GW_JAR, env, "gateway-renamed-routes")
    check("a gateway with the shipped routes plus two routes that follow no naming convention starts", p is not None,
          log.read_text()[-600:] if log.exists() else "")
    if p is not None:
        check("...its log puts /scoring in the scope AND in the ';' set: the block by its SetStatus, the module by its "
              "X-CPS-Roles strip",
              "path normal form is enforced before routing on [aicam, autoscoring, config, finextract, scoring]"
              " (a ';' parameter refused on [aicam, autoscoring, finextract, scoring])" in log.read_text(),
              "scope line not found")
        for i, (how, path, http_layer) in enumerate(variants("/scoring", ["api", "cps", "answers"])):
            if http_layer:
                continue
            marker = f"p8-{i}-{NONCE}"
            st, _h, t = hcall(port, "POST", f"{path}?m={marker}", {"cps_reference": "probe"})
            check(f"the renamed block's path with {how} is 400 PATH_NOT_NORMAL, never forwarded",
                  refused_path_not_normal(st, t, path) and seen(marker) == [], f"HTTP {st} {t[:160]} {seen(marker)}")
        marker = f"p8-lit-{NONCE}"
        st, _h, t = hcall(port, "POST", f"/scoring/api/cps/answers?m={marker}", {"cps_reference": "probe"})
        check("...its literal path keeps the block's 403, never forwarded", st == 403 and seen(marker) == [],
              f"HTTP {st} {t[:120]} {seen(marker)}")
        marker = f"p8-read-{NONCE}"
        st, _h, t = hcall(port, "GET", f"/scoring/api/models?m={marker}", headers={"X-CPS-Roles": "admin"})
        hits = seen(marker)
        check("...and a normal read on the renamed module route is forwarded (200, /api/models)",
              st == 200 and len(hits) == 1 and hits[0][1].split("?")[0] == "/api/models", f"HTTP {st} {hits}")
        stop(p)

except SystemExit:
    pass
finally:
    for p in PROCS:
        stop(p)
    if stub is not None:
        stub.shutdown()
    shutil.rmtree(WORK, ignore_errors=True)

print(f"\ngateway-path-normal-form e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
