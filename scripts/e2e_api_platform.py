#!/usr/bin/env python3
"""
API platform and observability — e2e (Theme L, docs/API-PLATFORM.md).

Against the shared stack (gateway :8080, PERMISSIVE) and three PRIVATE processes on OS-assigned ports (never the
shared gateway's settings):

  1. OpenAPI per service: every routed service answers /<prefix>/v3/api-docs through the gateway — OpenAPI 3.x, its one
     server the gateway prefix, the bearer scheme declared, a non-empty set of paths; the gateway's ONE index
     (GET /v3/api-docs) lists all nine, AVAILABLE, with the spec URL and the same path count as the document itself;
     a write to the index is 405.
  2. The metrics are not reachable through the gateway: /<route>/actuator/prometheus | metrics | env and the gateway's
     own /actuator/prometheus are 404 (never 200), and so is /actuator/prometheus on every service port.
  3. API usage is an AUTHORISED read: no X-Actor 400, a reader without api-usage-read 403 (on the aggregate and on each
     service), config.admin (ACCESS_ADMIN) 200 with all nine services READ, totals = the sum of the services read.
  4. A private PERMISSIVE gateway with tight limits (capacity 5, refill 0.2/s, 2048-byte bodies, scrape port set):
     the 6th request of one principal on one route is 429 with a plain reason naming the principal and route and a
     Retry-After; another principal and another route are unaffected; a 4 KB body is 413 with a plain reason and never
     reaches the upstream (declared Content-Length and chunked); a small write passes; its internal scrape answers
     GET /metrics (http_server_requests and helix_gateway_refusals_total counted), 405 on POST, 404 elsewhere, and is
     not on the routed port.
  5. A private ENFORCED gateway: the index and a service's document need a bearer (401 token-less), and answer with one.
  6. A private copilot-service with HELIX_METRICS_SCRAPE_PORT: the helix-common scrape listener serves /metrics on
     loopback; its service port still exposes only health / info.
  7. The shipped gateway's generous defaults: a burst of 60 reads by one principal is never 429.
  8. scripts/airgap_check.py still passes (the Prometheus registry is pull-only).
"""
import http.client
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080").rstrip("/")
CONFIG_URL = os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081").rstrip("/")
GW_JAR = ROOT / "gateway-service" / "target" / "gateway-service.jar"
COPILOT_JAR = ROOT / "copilot-service" / "target" / "copilot-service.jar"
DEMO_PASSWORD = "Helix@2026"
PREFIXES = ["config", "counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limits", "workflow"]
PORTS = {"config": 8081, "counterparty": 8082, "origination": 8083, "risk": 8084, "decision": 8085,
         "portfolio": 8086, "copilot": 8087, "limits": 8088, "workflow": 8089}
READER = "config.admin"          # ACCESS_ADMIN: holds api-usage-read
OUTSIDER = "demo.user"           # every operational role, none of api-usage-read's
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
        print(f"  FAIL  {name}  {str(detail)[:1500]}")


def req(method, url, body=None, headers=None, timeout=30, raw=None):
    """(status, text, headers)."""
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with OPENER.open(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode(errors="replace"), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace"), dict(e.headers)
    except Exception as e:      # connection refused etc.
        return 0, str(e), {}


def js(t):
    try:
        return json.loads(t) if t else None
    except Exception:
        return None


def chunked_post(base, path, size, headers):
    host, port = base.replace("http://", "").split(":")
    c = http.client.HTTPConnection(host, int(port), timeout=30)
    def gen():
        for _ in range(size // 512):
            yield b"x" * 512
    try:
        c.request("POST", path, body=gen(), headers=dict(headers, **{"Content-Type": "application/json"}),
                  encode_chunked=True)
        r = c.getresponse()
        return r.status, r.read().decode(errors="replace")
    except Exception as e:
        return 0, str(e)
    finally:
        c.close()


def wait_up(url, proc, seconds=150):
    for _ in range(seconds):
        s, _t, _h = req("GET", url, timeout=2)
        if s == 200:
            return True
        if proc.poll() is not None:
            return False
        time.sleep(1)
    return False


# ---------------------------------------------------------------- recording upstream stub
SEEN = []
LOCK = threading.Lock()


class Stub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def _answer(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        with LOCK:
            SEEN.append((self.command, self.path))
        b = b'{"stub":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = do_PUT = _answer

    def log_message(self, *a):
        pass


def seen(marker):
    with LOCK:
        return [s for s in SEEN if marker in s[1]]


procs = []
tmpdirs = []


def boot_gateway(extra):
    port = _free_port()
    env = dict(os.environ, SERVER_PORT=str(port), CONFIG_SERVICE_URL=CONFIG_URL, **extra)
    env.pop("HELIX_SECURITY_MODE", None)
    env.pop("SPRING_PROFILES_ACTIVE", None)
    p = subprocess.Popen(["java", "-jar", str(GW_JAR)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(p)
    base = f"http://127.0.0.1:{port}"
    return base, p


try:
    st, _t, _h = req("GET", GW + "/config/actuator/health", timeout=10)
    if st != 200 or not GW_JAR.exists():
        print(f"  ERROR the shared stack is not up (HTTP {st}) or the gateway jar is missing — start / build it first")
        FAIL += 1
        raise SystemExit

    # ============================================================ 1. OpenAPI
    print("== 1. OpenAPI document per service and the gateway's index")
    docs = {}
    for p in PREFIXES:
        s, t, _h = req("GET", f"{GW}/{p}/v3/api-docs", headers={"X-Actor": READER}, timeout=60)
        d = js(t) or {}
        docs[p] = d
        ok = (s == 200 and str(d.get("openapi", "")).startswith("3.") and len(d.get("paths") or {}) > 0
              and (d.get("servers") or [{}])[0].get("url") == f"/{p}"
              and "bearer" in ((d.get("components") or {}).get("securitySchemes") or {}))
        check(f"/{p}/v3/api-docs: OpenAPI 3, server /{p}, bearer scheme, {len(d.get('paths') or {})} paths", ok,
              f"{s} {t[:200]}")
    s, t, _h = req("GET", GW + "/v3/api-docs", headers={"X-Actor": READER}, timeout=120)
    ix = js(t) or {}
    rows = {r.get("service"): r for r in ix.get("services") or []}
    check("GET /v3/api-docs (the gateway index) lists the nine services", s == 200 and set(rows) == set(PREFIXES),
          f"{s} {sorted(rows)}")
    for p in PREFIXES:
        r = rows.get(p) or {}
        check(f"index: {p} AVAILABLE at /{p}/v3/api-docs with the document's own path count",
              r.get("status") == "AVAILABLE" and r.get("specUrl") == f"/{p}/v3/api-docs"
              and r.get("paths") == len(docs[p].get("paths") or {}), r)
    s, t, _h = req("POST", GW + "/v3/api-docs", body={}, headers={"X-Actor": READER})
    check("a write to the index is 405 (read-only)", s == 405, f"{s} {t[:160]}")

    # ============================================================ 2. metrics never routed
    print("== 2. the metrics are not reachable through the gateway")
    for p in PREFIXES:
        for ep in ("prometheus", "metrics", "env"):
            s, _t, _h = req("GET", f"{GW}/{p}/actuator/{ep}", headers={"X-Actor": READER})
            check(f"GET /{p}/actuator/{ep} through the gateway is not served (404)", s == 404, s)
    s, _t, _h = req("GET", GW + "/actuator/prometheus")
    check("the gateway's own /actuator/prometheus is not exposed (404)", s == 404, s)
    for p, port in PORTS.items():
        s, _t, _h = req("GET", f"http://127.0.0.1:{port}/actuator/prometheus")
        check(f"{p} service port: /actuator/prometheus is not exposed (404)", s == 404, s)

    # ============================================================ 3. API usage, authorised
    print("== 3. API usage is an authorised read")
    s, t, _h = req("GET", GW + "/decision/api/platform/usage")
    check("no X-Actor: 400", s == 400, f"{s} {t[:160]}")
    s, t, _h = req("GET", GW + "/decision/api/platform/usage", headers={"X-Actor": OUTSIDER})
    check("a reader without api-usage-read: 403 naming the action", s == 403 and "api-usage-read" in t, f"{s} {t[:200]}")
    for p in PREFIXES:
        s, _t, _h = req("GET", f"{GW}/{p}/api/platform/api-usage", headers={"X-Actor": OUTSIDER})
        check(f"/{p}/api/platform/api-usage refuses the outsider (403)", s == 403, s)
    s, t, _h = req("GET", GW + "/decision/api/platform/usage", headers={"X-Actor": READER}, timeout=60)
    u = js(t) or {}
    svc = u.get("services") or []
    check("config.admin (ACCESS_ADMIN): 200, all nine services READ, complete",
          s == 200 and len(svc) == 9 and all(x.get("status") == "READ" for x in svc) and u.get("complete") is True,
          f"{s} {t[:200]}")
    tot = sum((x.get("totals") or {}).get("requests", 0) for x in svc)
    check("the aggregate's requests are the sum of the services read", (u.get("totals") or {}).get("requests") == tot,
          (u.get("totals"), tot))
    eps = [e for x in svc for e in (x.get("endpoints") or [])]
    check("endpoints carry method, URI template, counts and latency",
          eps and all({"method", "uri", "requests", "clientErrors", "serverErrors", "meanMs", "p95Ms"} <= set(e) for e in eps),
          eps[:1])

    # ============================================================ 4. private PERMISSIVE gateway, tight limits
    print("== 4. rate and size limits on a private gateway")
    stub_port = _free_port()
    stub = http.server.ThreadingHTTPServer(("127.0.0.1", stub_port), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    STUB = f"http://127.0.0.1:{stub_port}"
    scrape_port = _free_port()
    others = {k: STUB for k in ("COUNTERPARTY_SERVICE_URL", "ORIGINATION_SERVICE_URL", "RISK_SERVICE_URL",
                                "DECISION_SERVICE_URL", "PORTFOLIO_SERVICE_URL", "COPILOT_SERVICE_URL",
                                "LIMIT_SERVICE_URL", "WORKFLOW_SERVICE_URL", "FINEXTRACT_SERVICE_URL",
                                "AICAM_SERVICE_URL", "AUTOSCORING_SERVICE_URL")}
    tight, tp = boot_gateway(dict(others, HELIX_AUTH_MODE="PERMISSIVE", HELIX_GATEWAY_LIMITS_RATE_CAPACITY="5",
                                  HELIX_GATEWAY_LIMITS_RATE_REFILL_PER_SECOND="0.2",
                                  HELIX_GATEWAY_LIMITS_SIZE_MAX_BYTES="2048",
                                  HELIX_METRICS_SCRAPE_PORT=str(scrape_port)))
    if not wait_up(tight + "/actuator/health", tp):
        check("the private tight gateway started", False)
        raise SystemExit
    codes = [req("GET", tight + "/risk/api/probe", headers={"X-Actor": "rate.alice"})[0] for _ in range(5)]
    check("five requests within the capacity pass", codes == [200] * 5, codes)
    s, t, h = req("GET", tight + "/risk/api/probe", headers={"X-Actor": "rate.alice"})
    b = js(t) or {}
    check("the sixth is 429 with a plain reason naming the principal and the route",
          s == 429 and b.get("code") == "RATE_LIMITED" and "rate.alice" in b.get("message", "")
          and "risk-service" in b.get("message", ""), f"{s} {t[:200]}")
    check("the 429 carries a Retry-After in seconds", str(h.get("Retry-After", "")).isdigit(), h.get("Retry-After"))
    check("the refused request never reached the upstream", len(seen("/api/probe")) == 5, len(seen("/api/probe")))
    s, _t, _h = req("GET", tight + "/risk/api/probe", headers={"X-Actor": "rate.bob"})
    check("another principal on the same route is unaffected (per principal)", s == 200, s)
    s, _t, _h = req("GET", tight + "/portfolio/api/probe", headers={"X-Actor": "rate.alice"})
    check("the same principal on another route is unaffected (per route)", s == 200, s)
    big = b"{" + b'"x":"' + b"a" * 4096 + b'"}'
    s, t, _h = req("POST", tight + "/counterparty/api/size-probe", raw=big, headers={"X-Actor": "size.carol"})
    b = js(t) or {}
    check("a 4 KB body over the 2048-byte limit is 413 with a plain reason",
          s == 413 and b.get("code") == "PAYLOAD_TOO_LARGE" and "2048-byte limit" in b.get("message", ""),
          f"{s} {t[:200]}")
    check("the oversized body never reached the upstream", seen("/api/size-probe") == [], seen("/api/size-probe"))
    s, t = chunked_post(tight, "/counterparty/api/chunk-probe", 8192, {"X-Actor": "size.dave"})
    check("a chunked body over the limit (no Content-Length) is 413", s == 413 and "PAYLOAD_TOO_LARGE" in t, f"{s} {t[:200]}")
    s, _t, _h = req("POST", tight + "/counterparty/api/small-probe", body={"ok": True}, headers={"X-Actor": "size.erin"})
    check("a small write passes and is forwarded", s == 200 and len(seen("/api/small-probe")) == 1, s)
    for _ in range(10):     # a request's observation is recorded as it completes: give the last ones a moment
        s, t, h = req("GET", f"http://127.0.0.1:{scrape_port}/metrics")
        if "http_server_requests_seconds" in t and "spring_cloud_gateway_requests" in t:
            break
        time.sleep(1)
    check("the gateway's internal scrape answers GET /metrics in the Prometheus text format",
          s == 200 and "text/plain" in {k.lower(): v for k, v in h.items()}.get("content-type", "") and "http_server_requests" in t
          and "spring_cloud_gateway_requests" in t,
          sorted({l.split("{")[0].split(" ")[0] for l in t.splitlines() if l and not l.startswith("#")
                  and ("http" in l or "gateway" in l)}))
    check("the scrape counts the limit refusals (helix_gateway_refusals_total, RATE_LIMITED and PAYLOAD_TOO_LARGE)",
          "helix_gateway_refusals_total" in t and 'reason="RATE_LIMITED"' in t and 'reason="PAYLOAD_TOO_LARGE"' in t,
          [l for l in t.splitlines() if "refusals" in l][:4])
    s, _t, _h = req("POST", f"http://127.0.0.1:{scrape_port}/metrics", body={})
    check("the scrape refuses a write (405)", s == 405, s)
    s, _t, _h = req("GET", f"http://127.0.0.1:{scrape_port}/actuator/health")
    check("the scrape listener serves nothing but /metrics (404)", s == 404, s)
    s, _t, _h = req("GET", tight + "/actuator/prometheus")
    check("the scrape is not on the gateway's routed port", s == 404, s)

    # ============================================================ 5. private ENFORCED gateway
    print("== 5. under ENFORCED the API documents need a bearer")
    enf, ep = boot_gateway({"HELIX_AUTH_MODE": "ENFORCED", "HELIX_AUTH_ALLOW_DEV_SECRET": "true"})
    if not wait_up(enf + "/actuator/health", ep):
        check("the private ENFORCED gateway started", False)
        raise SystemExit
    s, t, _h = req("GET", enf + "/v3/api-docs")
    check("token-less GET /v3/api-docs (the index) is 401", s == 401, f"{s} {t[:120]}")
    s, t, _h = req("GET", enf + "/config/v3/api-docs")
    check("token-less GET /config/v3/api-docs is 401", s == 401, f"{s} {t[:120]}")
    s, t, _h = req("POST", enf + "/config/api/auth/login", body={"username": READER, "password": DEMO_PASSWORD})
    tok = (js(t) or {}).get("token")
    check("login still open under ENFORCED", s == 200 and bool(tok), f"{s} {t[:120]}")
    s, t, _h = req("GET", enf + "/config/v3/api-docs", headers={"Authorization": f"Bearer {tok}"}, timeout=60)
    check("with a bearer, /config/v3/api-docs answers", s == 200 and (js(t) or {}).get("openapi"), f"{s} {t[:120]}")
    s, t, _h = req("GET", enf + "/v3/api-docs", headers={"Authorization": f"Bearer {tok}"}, timeout=120)
    r = {x.get("service"): x for x in (js(t) or {}).get("services") or []}
    check("with a bearer, the index answers and reads config's document as the token's subject",
          s == 200 and (r.get("config") or {}).get("status") == "AVAILABLE", f"{s} {t[:200]}")

    # ============================================================ 6. helix-common scrape on a service
    print("== 6. a service's internal scrape listener (helix-common)")
    if COPILOT_JAR.exists():
        d = tempfile.mkdtemp(prefix="helix-apiplat-")
        tmpdirs.append(d)
        sp, mp = _free_port(), _free_port()
        env = dict(os.environ, SERVER_PORT=str(sp), HELIX_DATA_DIR=d, HELIX_METRICS_SCRAPE_PORT=str(mp))
        cp = subprocess.Popen(["java", "-jar", str(COPILOT_JAR)], env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
        procs.append(cp)
        if wait_up(f"http://127.0.0.1:{sp}/actuator/health", cp, 180):
            req("GET", f"http://127.0.0.1:{sp}/actuator/health")
            s, t, _h = req("GET", f"http://127.0.0.1:{mp}/metrics")
            check("copilot-service's scrape answers on loopback with http_server_requests and the JVM",
                  s == 200 and "http_server_requests" in t and "jvm_memory" in t, f"{s} {t[:120]}")
            s, _t, _h = req("GET", f"http://127.0.0.1:{sp}/actuator/prometheus")
            check("its service port still exposes only health / info (prometheus 404)", s == 404, s)
        else:
            check("the private copilot-service started", False)
    else:
        check("copilot-service jar present", False, str(COPILOT_JAR))

    # ============================================================ 7. shipped defaults
    print("== 7. the shipped limits are generous")
    codes = {req("GET", GW + "/config/api/security/mode", headers={"X-Actor": "burst.probe"})[0] for _ in range(60)}
    check("a burst of 60 reads by one principal on the shared gateway is never 429", codes == {200}, codes)

    # ============================================================ 8. air-gapped posture
    print("== 8. the air-gapped self-check still passes")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "airgap_check.py")], capture_output=True, text=True,
                       env={k: v for k, v in os.environ.items() if not k.startswith("HELIX_METRICS")})
    check("scripts/airgap_check.py exits 0 (TELEMETRY_BUILD passes with the pull-only Prometheus registry)",
          r.returncode == 0 and "TELEMETRY_BUILD" in r.stdout, r.stdout[-400:])
except SystemExit:
    pass
finally:
    for p in procs:
        try:
            p.terminate()
            p.wait(timeout=20)
        except Exception:
            p.kill()
    for d in tmpdirs:
        shutil.rmtree(d, ignore_errors=True)

print(f"\napi-platform e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
