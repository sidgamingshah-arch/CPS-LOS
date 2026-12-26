#!/usr/bin/env python3
"""
The gateway serves no WebSocket — stack-free.

Helix uses no WebSocket: no route has a ws:// URI, the UI opens none, and no service or module serves one through the
gateway. Spring Cloud Gateway's WebsocketRoutingFilter is ON by default: a request carrying "Upgrade: websocket" on an
ordinary http route was switched to ws, HandshakeWebSocketService answered the client "101 Switching Protocols" from the
gateway itself and then dialled ws://<upstream>; a bad Connection header raised a reason listing every request header
(GHSA-vw3r-pj6g-mjg8, assessed not reachable in scripts/dependency_audit_allow.json because that reason never leaves the
gateway). Now gateway-service's application.yml sets
spring.cloud.gateway.server.webflux.global-filter.websocket-routing.enabled: false (no WebsocketRoutingFilter, no
WebSocketService, no upgrade strategy, no WebSocket client), so an upgrade request is forwarded as an ordinary request:
Spring Cloud Gateway's RemoveHopByHopHeadersFilter drops Upgrade / Connection, and gateway-service's
WebSocketHandshakeHeadersFilter drops every Sec-WebSocket-* header, both ways.

STACK-FREE: it never calls the shared stack (8080-8093 / 8101-8110 / 5173). It boots two PRIVATE gateways from the
built jar on OS-assigned ports: the SHIPPED one, and a CONTROL started with
--spring.cloud.gateway.server.webflux.global-filter.websocket-routing.enabled=true (the gateway as it was). Three
upstreams (config, risk, AI CAM) point at a recording STUB on its own free port, which also answers the gateway's
signed-out sessions read; every other *_SERVICE_URL points at a released free port (dead). The stub never echoes a
request header into a body. HELIX_GATEWAY_JAR runs it against another build (the gateway jar from before this change
fails 3, 4, 5 and 6; with the key set true in application.yml, 0, 3, 5 and 6 fail, and so do they with the key
left false and the deprecated spelling set true beside it).

Proves:
  0. the shipped application.yml carries the key false and not the deprecated
     spring.cloud.gateway.global-filter.websocket-routing.enabled (the bundled spring-boot-properties-migrator maps that
     onto the key, so it would switch routing back on), and no other gateway resource, compose file, launcher,
     Dockerfile or Kubernetes / AWS deploy file names either spelling, nor any configuration Spring Boot reads from
     the working directory run-all.sh starts the gateway in (the repo root's application*.yml / .yaml / .properties,
     and every file under config/, which covers config/ and config/*/) (nothing re-enables it);
  1. both private gateways start;
  2. POSITIVE CONTROL: the control answers a full client handshake (GET, Upgrade: websocket, Connection: Upgrade,
     Sec-WebSocket-Key / -Version / -Protocol / -Extensions and a canary header) 101 with the RFC 6455
     Sec-WebSocket-Accept for the key, on a service route, a module route and the sign-in route, and then dials the
     upstream as a WebSocket — so the probe below detects an upgrade (if it cannot, the suite FAILS);
  3. the shipped gateway answers the same handshake on the same three routes with the stub's ordinary 200 — never 101,
     no Upgrade / Connection: upgrade / Sec-WebSocket-* response header — and the stub receives it as a plain GET
     carrying the canary but no Upgrade, no Connection and no Sec-WebSocket-* header; the gateway's own /auth/mode is
     200 too;
  4. the way back: an upstream answering Upgrade / Sec-WebSocket-Accept / Sec-WebSocket-Protocol on a plain 200 reaches
     the client without them (another response header of the stub's is kept);
  5. Upgrade: websocket with a Connection header that does not name upgrade: the shipped gateway forwards it as a plain
     request and its answer carries the canary nowhere (body or headers); the control's refusal is a 400 without the
     canary as well;
  6. nothing else changes: an ordinary GET and a POST with a body on each of the three routes answer the stub's 200 with
     its body, the stub sees the method, path and body, and the answer and the forwarded header names equal the
     control's; across every request the shipped gateway forwarded, the stub never saw a handshake.
"""
import base64
import hashlib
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW_JAR = Path(os.environ.get("HELIX_GATEWAY_JAR", str(ROOT / "gateway-service" / "target" / "gateway-service.jar")))
SHIPPED_YML = ROOT / "gateway-service" / "src" / "main" / "resources" / "application.yml"
KEY = "spring.cloud.gateway.server.webflux.global-filter.websocket-routing.enabled"
# Deprecated since gateway 4.3.0; the bundled spring-boot-properties-migrator maps it onto KEY, so it re-enables too.
LEGACY_KEY = "spring.cloud.gateway.global-filter.websocket-routing.enabled"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
PASS, FAIL = 0, 0
NONCE = str(int(time.time() * 1000))
SERVICES = ("CONFIG", "COUNTERPARTY", "ORIGINATION", "RISK", "DECISION", "PORTFOLIO", "COPILOT", "LIMIT", "WORKFLOW",
            "FINEXTRACT", "AICAM", "AUTOSCORING")
STUBBED = ("CONFIG", "RISK", "AICAM")
# (label, gateway path, the path the stub receives once the route strips its prefix)
ROUTES = (("a service route (/risk/**)", "/risk/api/risk/ws-probe", "/api/risk/ws-probe"),
          ("a module route (/aicam/**)", "/aicam/api/v1/me", "/api/v1/me"),
          ("the sign-in route (/config/api/auth/login)", "/config/api/auth/login", "/api/auth/login"))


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


# ---------------------------------------------------------------- a raw HTTP/1.1 client
def raw(port, method, path, headers, body=None, timeout=15):
    """(status, [(lower-case name, value)], body bytes). The request goes over a socket exactly as written, so the
    handshake headers are sent byte for byte. A 101 answer's connection is read for up to `timeout` s (the frames the
    gateway sends until it closes) and its body is b''."""
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{port}"] + [f"{k}: {v}" for k, v in headers]
        if body is not None:
            lines.append(f"Content-Length: {len(body)}")
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (body or b""))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        head_lines = head.decode("latin-1").split("\r\n")
        parts = head_lines[0].split() if head_lines and head_lines[0] else []
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        hdrs = []
        for line in head_lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdrs.append((k.strip().lower(), v.strip()))
        if status is None or status == 101:
            try:
                while s.recv(65536):
                    pass
            except (socket.timeout, OSError):
                pass
            return status, hdrs, b""
        if method == "HEAD" or status in (204, 304):
            return status, hdrs, b""
        length = next((int(v) for k, v in hdrs if k == "content-length" and v.isdigit()), None)
        chunked = any(k == "transfer-encoding" and "chunked" in v.lower() for k, v in hdrs)
        while True:
            if length is not None and len(rest) >= length:
                return status, hdrs, rest[:length]
            if chunked and b"0\r\n\r\n" in rest:
                return status, hdrs, _dechunk(rest)
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                chunk = b""
            if not chunk:
                return status, hdrs, _dechunk(rest) if chunked else rest
            rest += chunk
    finally:
        s.close()


def _dechunk(data):
    out = b""
    while data:
        size_line, _, data = data.partition(b"\r\n")
        try:
            size = int(size_line.split(b";")[0], 16)
        except ValueError:
            break
        if size == 0:
            break
        out, data = out + data[:size], data[size + 2:]
    return out


def accept_for(key):
    """The RFC 6455 Sec-WebSocket-Accept for a Sec-WebSocket-Key."""
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def handshake(key, canary, gateway, connection="Upgrade"):
    """A full client handshake (RFC 6455 4.1) plus a canary and the gateway's name, as raw (name, value) pairs."""
    return [("Upgrade", "websocket"), ("Connection", connection), ("Sec-WebSocket-Key", key),
            ("Sec-WebSocket-Version", "13"), ("Sec-WebSocket-Protocol", "chat"),
            ("Sec-WebSocket-Extensions", "permessage-deflate"), ("Origin", "http://127.0.0.1:5173"),
            ("X-Probe-Canary", canary), ("X-Probe-Gateway", gateway)]


def handshake_response_headers(hdrs):
    """The response headers that belong to a WebSocket handshake."""
    return [(k, v) for k, v in hdrs if k == "upgrade" or k.startswith("sec-websocket-")
            or (k == "connection" and "upgrade" in v.lower())]


def handshake_request_headers(rec):
    """The headers of a request the stub received that belong to a handshake (Upgrade, Connection, Sec-WebSocket-*)."""
    return [(k, v) for k, v in rec["headers"] if k in ("upgrade", "connection") or k.startswith("sec-websocket-")]


def as_json(data):
    try:
        return json.loads(data) if data else None
    except ValueError:
        return None


# ---------------------------------------------------------------- recording stub upstream
SEEN = []           # {method, path, headers: [(lower-case name, value)], body} of every request that reached the stub
SEEN_LOCK = threading.Lock()


class Stub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"     # one request per connection: an unread body can never desync

    def _answer(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        with SEEN_LOCK:
            SEEN.append({"method": self.command, "path": self.path,
                         "headers": [(k.lower(), v) for k, v in self.headers.items()],
                         "body": body.decode(errors="replace")})
        path = self.path.split("?")[0]
        if path == "/api/auth/revocations":
            payload = {"revocations": [], "barredSubjects": []}       # the gateway's signed-out sessions read
        else:
            # Never a request header: a canary sent to the stub can only reach a body through the gateway itself.
            payload = {"stub": True, "method": self.command, "path": path, "bodyBytes": len(body)}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if path.endswith("/answers-upgrade"):
            # An upstream that answers handshake headers on a plain 200 (the way back).
            self.send_header("Upgrade", "websocket")
            self.send_header("Sec-WebSocket-Accept", "c3R1Yi1hY2NlcHQ=")
            self.send_header("Sec-WebSocket-Protocol", "chat")
            self.send_header("X-Stub-Kept", "kept")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._answer()

    def do_POST(self):
        self._answer()

    def log_message(self, *a):
        pass


def seen(marker, wait=0.0):
    """Every stub record whose path carries `marker`, polled for up to `wait` seconds while there is none."""
    deadline = time.time() + wait
    while True:
        with SEEN_LOCK:
            hits = [r for r in SEEN if marker in r["path"]]
        if hits or time.time() >= deadline:
            return hits
        time.sleep(0.1)


# ---------------------------------------------------------------- static: the shipped key and nothing re-enabling it
def yaml_scalars(text, dotted):
    """Every scalar a block-style YAML mapping file holds at the dotted key path (list items are not entered)."""
    want = dotted.split(".")
    stack, found = [], []
    key_re = re.compile(r"^(\s*)('[^']*'|\"[^\"]*\"|[^\s#'\"][^:#]*?):(?:\s+(.*?))?\s*$")
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if line.lstrip().startswith("- "):
            continue
        m = key_re.match(line)
        if not m:
            continue
        key, value = m.group(2).strip("'\""), (m.group(3) or "")
        value = re.sub(r"\s+#.*$", "", value).strip()
        if value:
            if [k for _, k in stack] + [key] == want:
                found.append(value)
        else:
            stack.append((indent, key))
    return found


def files_naming_the_key():
    """(path, line number, line) of every text line outside the shipped key that names websocket routing, in the
    gateway's resources, the compose files, the launchers, the Dockerfiles, the Kubernetes / AWS deploy files, and the
    configuration Spring Boot reads from the working directory: run-all.sh starts the gateway with `java -jar` from the
    caller's directory (the repo root in the documented flow), so ./application*.{yml,yaml,properties}, ./config/ and
    ./config/*/ at the repo root are read too (every file under ./config/ is scanned, whatever its name)."""
    roots = [ROOT / "gateway-service" / "src" / "main" / "resources", ROOT / "docker", ROOT / "deploy",
             ROOT / "config"]
    files = [p for r in roots if r.is_dir() for p in r.rglob("*") if p.is_file()]
    files += sorted(ROOT.glob("docker-compose*.yml")) + [ROOT / "scripts" / "run-all.sh", ROOT / "start-helix.cmd"]
    files += sorted(p for pat in ("application*.yml", "application*.yaml", "application*.properties")
                    for p in ROOT.glob(pat) if p.is_file())
    pattern = re.compile(r"websocket[-_.]?routing", re.I)
    hits = []
    for p in files:
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        allowed = 1 if p == SHIPPED_YML else 0      # the shipped key's own `websocket-routing:` line, once
        for i, line in enumerate(text.splitlines(), 1):
            if not pattern.search(line):
                continue
            if allowed and line.strip() == "websocket-routing:":
                allowed -= 1
                continue
            hits.append((str(p.relative_to(ROOT)), i, line.strip()))
    return hits


# ---------------------------------------------------------------- private processes
WORK = Path(tempfile.mkdtemp(prefix="gw-no-websocket-"))
PROCS = []


def base_env(extra):
    """This process's environment without any Helix / Spring / management setting, plus `extra`."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("HELIX_", "SPRING_", "MANAGEMENT_", "SERVER_")) and not k.endswith("_SERVICE_URL")}
    env.update(extra)
    return env


def service_urls(stub, dead):
    return {f"{s}_SERVICE_URL": (stub if s in STUBBED else dead) for s in SERVICES}


def start(name, env, args=()):
    log = WORK / f"{name}.log"
    p = subprocess.Popen(["java", "-jar", str(GW_JAR), *args], env=env, cwd=str(WORK),
                         stdout=open(log, "w"), stderr=subprocess.STDOUT)
    PROCS.append(p)
    return p, int(env["SERVER_PORT"]), log


def healthy(p, port, wait=150):
    for _ in range(wait):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            c.request("GET", "/actuator/health")
            if c.getresponse().status == 200:
                return True
        except Exception:
            pass
        finally:
            c.close()
        if p.poll() is not None:
            return False
        time.sleep(1)
    return False


def stop(p):
    if p is None or p.poll() is not None:
        return
    p.send_signal(signal.SIGTERM)
    try:
        p.wait(timeout=20)
    except Exception:
        p.kill()


stub = None
try:
    # ============================================================ 0. the shipped configuration
    print("== 0. the shipped application.yml switches websocket routing off, and nothing re-enables it")
    if not GW_JAR.exists():
        print(f"  ERROR gateway-service jar not present at {GW_JAR} — build the reactor first")
        FAIL += 1
        raise SystemExit
    values = yaml_scalars(SHIPPED_YML.read_text(encoding="utf-8"), KEY)
    check(f"gateway-service's application.yml sets {KEY} exactly once, to false", values == ["false"], str(values))
    legacy = yaml_scalars(SHIPPED_YML.read_text(encoding="utf-8"), LEGACY_KEY)
    check(f"...and does not set the deprecated {LEGACY_KEY}, which the bundled properties migrator maps onto it",
          legacy == [], str(legacy))
    hits = files_naming_the_key()
    check("no other gateway resource, compose file, launcher, Dockerfile, deploy file or working-directory config "
          "(the repo root's application*.yml / .yaml / .properties, config/**) names websocket routing "
          "(nothing sets it back)", hits == [], str(hits[:5]))

    # ============================================================ 1. the shipped gateway and the control
    print("== 1. a SHIPPED private gateway and a CONTROL with websocket routing switched back on")
    STUB_PORT = _free_port()
    stub = http.server.ThreadingHTTPServer(("127.0.0.1", STUB_PORT), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    STUB = f"http://127.0.0.1:{STUB_PORT}"
    DEAD = f"http://127.0.0.1:{_free_port()}"      # released: nothing listens there
    s_proc, S, s_log = start("gateway-shipped", base_env(dict(service_urls(STUB, DEAD), SERVER_PORT=str(_free_port()))))
    c_proc, C, c_log = start("gateway-control", base_env(dict(service_urls(STUB, DEAD), SERVER_PORT=str(_free_port()))),
                             [f"--{KEY}=true"])
    s_up, c_up = healthy(s_proc, S), healthy(c_proc, C)
    check("the shipped gateway starts", s_up, s_log.read_text()[-600:] if s_log.exists() else "")
    check(f"the control gateway starts (--{KEY}=true)", c_up, c_log.read_text()[-600:] if c_log.exists() else "")
    if not (s_up and c_up):
        raise SystemExit

    # ============================================================ 2. positive control
    print("== 2. POSITIVE CONTROL: with websocket routing on, the gateway answers the full handshake 101 itself and "
          "dials the upstream as a WebSocket")
    control_ok = True
    for label, path, upstream in ROUTES:
        marker = f"c2-{upstream.rsplit('/', 1)[1]}-{NONCE}"
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        st, hdrs, _b = raw(C, "GET", f"{path}?m={marker}", handshake(key, f"canary-{secrets.token_hex(8)}", "control"),
                           timeout=5)
        got = dict(hdrs)
        ok = (st == 101 and got.get("upgrade", "").lower() == "websocket"
              and got.get("sec-websocket-accept") == accept_for(key))
        control_ok &= ok
        check(f"the control answers the handshake on {label} 101 Switching Protocols with the RFC 6455 accept for the "
              "key", ok, f"HTTP {st} {hdrs}")
        dialled = [r for r in seen(marker, wait=5)
                   if dict(r["headers"]).get("upgrade", "").lower() == "websocket"]
        check(f"...and then dials the upstream as a WebSocket on {label} (the stub saw Upgrade: websocket)",
              len(dialled) == 1 and dialled[0]["path"].split("?")[0] == upstream,
              str([(r["path"], handshake_request_headers(r)) for r in seen(marker)]))
    if not control_ok:
        print("  FAIL  the probe could not show an upgrade on the control, so the shipped checks below would prove "
              "nothing")
        FAIL += 1

    # ============================================================ 3. the shipped gateway: never a handshake
    print("== 3. the SHIPPED gateway answers the same handshake as an ordinary request and forwards no handshake")
    for label, path, upstream in ROUTES:
        marker = f"s3-{upstream.rsplit('/', 1)[1]}-{NONCE}"
        canary = f"canary-{secrets.token_hex(8)}"
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        st, hdrs, body = raw(S, "GET", f"{path}?m={marker}", handshake(key, canary, "shipped"), timeout=10)
        b = as_json(body) or {}
        check(f"the handshake on {label} is never 101: it is the stub's ordinary 200 for {upstream}",
              st == 200 and b.get("stub") is True and b.get("path") == upstream and b.get("method") == "GET",
              f"HTTP {st} {body[:200]!r}")
        check(f"...and carries no Upgrade, Connection: upgrade or Sec-WebSocket-* response header ({label})",
              st is not None and handshake_response_headers(hdrs) == [], str(handshake_response_headers(hdrs)))
        recs = seen(marker, wait=3)
        rec = recs[0] if len(recs) == 1 else {"headers": [], "method": None, "path": ""}
        names = dict(rec["headers"])
        check(f"...the stub received it once, as a plain GET carrying the canary but no Upgrade, no Connection and no "
              f"Sec-WebSocket-* header ({label})",
              len(recs) == 1 and rec["method"] == "GET" and names.get("x-probe-canary") == canary
              and handshake_request_headers(rec) == [],
              f"{len(recs)} records; handshake headers {handshake_request_headers(rec)}; canary "
              f"{names.get('x-probe-canary')!r}")
    st, hdrs, body = raw(S, "GET", "/auth/mode", handshake(base64.b64encode(secrets.token_bytes(16)).decode(),
                                                          "canary-own", "shipped"))
    check("the gateway's own /auth/mode answers the handshake 200 (its usual answer), never 101",
          st == 200 and (as_json(body) or {}).get("mode") == "PERMISSIVE" and handshake_response_headers(hdrs) == [],
          f"HTTP {st} {handshake_response_headers(hdrs)} {body[:120]!r}")

    # ============================================================ 4. the way back
    print("== 4. the way back: handshake headers an upstream answers on a plain 200 never reach the client")
    marker = f"s4-{NONCE}"
    st, hdrs, body = raw(S, "GET", f"/risk/api/risk/answers-upgrade?m={marker}", [("X-Probe-Gateway", "shipped")])
    check("an upstream's Upgrade, Sec-WebSocket-Accept and Sec-WebSocket-Protocol are dropped on the way back",
          st == 200 and handshake_response_headers(hdrs) == [] and len(seen(marker, wait=3)) == 1,
          f"HTTP {st} {handshake_response_headers(hdrs)}")
    check("...while another response header of the upstream's is kept (response headers do pass)",
          dict(hdrs).get("x-stub-kept") == "kept", str(hdrs))

    # ============================================================ 5. a Connection header that does not name upgrade
    print("== 5. Upgrade: websocket with a Connection header that does not name upgrade: the canary is answered nowhere")
    marker = f"s5-{NONCE}"
    canary = f"canary-{secrets.token_hex(12)}"
    st, hdrs, body = raw(S, "GET", f"/risk/api/risk/bad-connection?m={marker}",
                         handshake(base64.b64encode(secrets.token_bytes(16)).decode(), canary, "shipped",
                                   connection="keep-alive"))
    text = body.decode(errors="replace")
    check("the shipped gateway answers it (not 101) with the canary nowhere in the body or a response header",
          st is not None and st != 101 and canary not in text and all(canary not in v for _k, v in hdrs),
          f"HTTP {st} {text[:200]}")
    recs = seen(marker, wait=3)
    check("...it was forwarded as a plain request: the stub's 200, and the stub saw no handshake header",
          st == 200 and len(recs) == 1 and handshake_request_headers(recs[0]) == [],
          f"HTTP {st} {[handshake_request_headers(r) for r in recs]}")
    marker = f"c5-{NONCE}"
    st, hdrs, body = raw(C, "GET", f"/risk/api/risk/bad-connection?m={marker}",
                         handshake(base64.b64encode(secrets.token_bytes(16)).decode(), canary, "control",
                                   connection="keep-alive"))
    text = body.decode(errors="replace")
    check("the control refuses it 400 (the handshake service's bad request), the canary nowhere in its answer either",
          st == 400 and canary not in text and all(canary not in v for _k, v in hdrs) and seen(marker) == [],
          f"HTTP {st} {text[:200]}")

    # ============================================================ 6. nothing else changes
    print("== 6. nothing else changes: ordinary GET and POST on the same routes answer as the control does")
    for label, path, upstream in ROUTES:
        for method, payload in (("GET", None), ("POST", json.dumps({"probe": NONCE, "username": "probe"}).encode())):
            answers = {}
            for gw, port in (("shipped", S), ("control", C)):
                marker = f"o6-{method}-{upstream.rsplit('/', 1)[1]}-{gw}-{NONCE}"
                hdr = [("Accept", "application/json"), ("X-Actor", "credit.analyst"), ("X-Probe-Gateway", gw)]
                if payload is not None:
                    hdr.append(("Content-Type", "application/json"))
                st, hdrs, body = raw(port, method, f"{path}?m={marker}", hdr, body=payload)
                recs = seen(marker, wait=3)
                answers[gw] = (st, as_json(body), recs[0] if len(recs) == 1 else None)
            st, b, rec = answers["shipped"]
            check(f"an ordinary {method} on {label} answers the stub's 200; the stub saw the method, path and body",
                  st == 200 and (b or {}).get("path") == upstream and rec is not None and rec["method"] == method
                  and rec["path"].split("?")[0] == upstream
                  and rec["body"] == (payload.decode() if payload else ""), f"HTTP {st} {b} {rec}")
            c_st, c_b, c_rec = answers["control"]
            same_names = (rec is not None and c_rec is not None
                          and sorted(k for k, _v in rec["headers"]) == sorted(k for k, _v in c_rec["headers"]))
            check(f"...the same answer and the same forwarded header names as the control ({method} {label})",
                  (st, b) == (c_st, c_b) and same_names,
                  f"shipped {st} {b} vs control {c_st} {c_b}; names "
                  f"{sorted(k for k, _v in (rec or {'headers': []})['headers'])} vs "
                  f"{sorted(k for k, _v in (c_rec or {'headers': []})['headers'])}")
    with SEEN_LOCK:
        shipped_recs = [r for r in SEEN if dict(r["headers"]).get("x-probe-gateway") == "shipped"]
    check(f"across all {len(shipped_recs)} requests the shipped gateway forwarded, the stub never saw a handshake "
          "header", len(shipped_recs) >= 10 and all(handshake_request_headers(r) == [] for r in shipped_recs),
          str([(r["path"], handshake_request_headers(r)) for r in shipped_recs if handshake_request_headers(r)][:3]))

except SystemExit:
    pass
except Exception as e:      # an abort is a failure, never a quiet pass
    FAIL += 1
    print(f"  FAIL  aborted: {type(e).__name__}: {e}")
finally:
    for p in PROCS:
        stop(p)
    if stub is not None:
        stub.shutdown()
    shutil.rmtree(WORK, ignore_errors=True)

print(f"\ngateway-no-websocket e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL or not PASS else 0)
