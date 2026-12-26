#!/usr/bin/env python3
"""
Week U5 lane a: module high availability, active / passive on ONE store (docs/MODULE-HA.md).

A built-in module may run as two copies of its image on one store: the active one under the single-writer guard
(docker/module_single_writer.py) and the passive one in the guard's STANDBY mode, which waits on the store's lock,
never listens and runs the module only once it holds the lock. The callers reach whichever copy holds it through the
health-gated module front (docker/module_front.py) at the address they already use. This drill proves it, on one
host, a local file system and a process death (Linux only):

  1  the front, against stub backends that record every request: headers relayed verbatim (Host, X-Actor,
     X-CPS-Roles, Authorization), the forwarding and hop-by-hop headers stripped and none added; a 5 MB body
     sha256-identical with Content-Length and chunked framing, a chunked answer relayed; a 3xx relayed, never
     followed; keep-alive; none healthy -> 503 MODULE_UNAVAILABLE + Retry-After, nothing forwarded; a backend used
     only after `rise` passing probes; two answering -> 503 MODULE_TWO_INSTANCES_SERVING, nothing forwarded; a
     handover (the active stops, the other passes on the very next probe) never read as two serving; a probe Host
     a stub refuses (421) leaves it unhealthy; a lost connection -> 502 and exactly ONE POST at the stub; read
     timeout -> 504; Upgrade -> 501; over --max-connections -> 503 MODULE_FRONT_BUSY; bad arguments -> 78; the
     status file and --probe-status follow every state
  2  the guard's standby mode, stack-free: waits past 3x its --wait-seconds without running the command; a single
     copy on the same store still exits 75; ENOLCK / EOPNOTSUPP / EINVAL / EIO exit 71 at once; an unknown mode, a
     bad settle, a state file inside the store or naming another live copy -> 78, command not run; a stale ACTIVE
     state is overwritten with STANDBY before the first attempt; SIGTERM ends a standby; history epochs 1 then 2,
     takeover false then true, the settle honoured; a torn last history line tolerated and flagged; the single mode
     writes no history and no state file; --probe
  3  Auto-scoring, the image's own CMD (only its head and --store rewritten), two copies A (active) and B (standby),
     the front at one address: twenty acknowledged writes; A's whole process group killed mid-write; B takes over
     (epoch 2, takeover, settle honoured), the front serves B at the SAME address; every acknowledged write present;
     no re-seed; at most one POSIX write lock on the lock file at every 50 ms sample, and A's group gone before B
     acquired; a third copy C keeps standing by; a single copy exits 75; a hung active (SIGSTOP) is deselected and C
     does NOT take over without the lock; a graceful SIGTERM hands over to C (epoch 3); PRAGMA integrity_check ok
  4  the Java client through the unchanged address: a private config-service and risk-service whose
     AUTOSCORING_SERVICE_URL is the front read GET /api/risk/autoscoring/status as AUTOSCORING before the kill,
     BUILT_IN_FALLBACK (200, "Auto-scoring is not reachable.") while no copy serves, AUTOSCORING again after the
     takeover, with no restart and no configuration change (read only: nothing is written)
  5  AWS, Kubernetes and the images stay single: no module Dockerfile and no file under deploy/aws or deploy/k8s
     names HELIX_SINGLE_WRITER_MODE, and the three CMDs are the F5 golden
  6  FinExtract (Tier 2): the same takeover on its image's CMD, bound to 127.0.0.1 only
  7  the compose override docker-compose.module-ha.yml (Tier 2), statically: the front holds the callers' name, the
     copies the store, nobody publishes a port, every module network's members are the front, the two copies and
     the callers, no-new-privileges everywhere, no auto-loaded override file

Every port is OS-assigned and outside 8080-8089, 5173, 8091-8093 and 8101-8110: nothing touches the shared stack.
What is NOT proven here: the lock across hosts on EFS or any network file system, a host or power loss (Auto-scoring
runs SQLite with synchronous = NORMAL), and a runtime that kills only a supervisor and leaves its children writing.
"""
import errno
import hashlib
import http.client
import http.server
import json
import os
import re
import shutil
import signal
import socket
import socketserver
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(ROOT, "docker", "module_single_writer.py")
FRONT = os.path.join(ROOT, "docker", "module_front.py")
CMD_GOLDEN = os.path.join(ROOT, "scripts", "fixtures", "module_cmd_cut_golden.json")
OVERRIDE = os.path.join(ROOT, "docker-compose.module-ha.yml")
RESERVED = set(range(8080, 8090)) | {5173} | set(range(8091, 8094)) | set(range(8101, 8111))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_deploy_templates as L  # noqa: E402

# The module drills' bound on a takeover (kill to the first acknowledged write SENT after the kill), stated apart
# from the writes' client timeout, which is longer: a write held past the bound must fail the bound before the
# client gives up on it (MH-4: the two were both 120 s, so a hung write and the bound could only end together).
TAKEOVER_BOUND = 120.0
WRITE_TIMEOUT = TAKEOVER_BOUND + 60.0
# A test plant, off in every run of the drill (scripts/_module_failover_mutrun.py sets it for its m43 / p43 rows):
# the writer holds one answer that copy A gave before the kill and stamps it only once the kill has happened, which
# reproduces MH-3's "kill to first acknowledged write 0.0 s" signature on the old first_ok rule.
PLANT_HOLD_ANSWER_ACROSS_KILL = False

passed = failed = 0
GROUPS = []        # every process group the drill started, killed in `finally`
TMP = tempfile.mkdtemp(prefix="helix-module-failover-")
# The guard in a process whose fcntl.lockf raises the given errno (the F5 suite's technique).
PATCHED_LOCKF = """
import fcntl, os, runpy, sys
code = int(sys.argv[1])
def lockf(fd, op, *args):
    raise OSError(code, os.strerror(code))
fcntl.lockf = lockf
guard = sys.argv[2]
sys.argv = [guard] + sys.argv[3:]
runpy.run_path(guard, run_name="__main__")
"""


def check(cond, what, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {what}", flush=True)
    else:
        failed += 1
        print(f"  FAIL  {what}  {str(detail)[:600]}", flush=True)
    return cond


def free_port():
    for _ in range(200):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            p = s.getsockname()[1]
        if p not in RESERVED:
            return p
    raise RuntimeError("no free port outside the reserved ranges")


def ok2xx(s):
    return isinstance(s, int) and 200 <= s < 300


def wait_until(fn, timeout, step=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return fn()


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def history(store):
    out = []
    try:
        with open(os.path.join(store, ".helix-single-writer.history"), encoding="utf-8") as fh:
            for ln in fh:
                if ln.strip():
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        out.append({"_torn": ln})
    except OSError:
        pass
    return out


def state_of(path):
    try:
        return open(path).read().split()
    except OSError:
        return None


def group_gone(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def spawn(argv, env, cwd=None, log=None, new_session=True):
    out = open(log, "ab") if log else subprocess.DEVNULL
    p = subprocess.Popen(argv, env=env, cwd=cwd, stdout=out, stderr=subprocess.STDOUT if log else subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, start_new_session=new_session)
    if new_session:
        GROUPS.append(p)
    return p


def kill_group(p, sig=signal.SIGKILL):
    try:
        os.killpg(p.pid, sig)
    except ProcessLookupError:
        pass


def http_call(port, method, path, body=None, headers=None, timeout=30, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        if host:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            c.putheader("Host", host)
            for k, v in hdrs.items():
                c.putheader(k, v)
            if data is not None:
                c.putheader("Content-Length", str(len(data)))
            c.endheaders(data)
        else:
            c.request(method, path, body=data, headers=hdrs)
        r = c.getresponse()
        raw = r.read()
        try:
            doc = json.loads(raw.decode()) if raw else None
        except ValueError:
            doc = None
        return r.status, doc, raw, dict(r.getheaders())
    finally:
        c.close()


def trickle(port, head, nbytes, every, timeout=30):
    """Send `head`, then one body byte every `every` s, `nbytes` in all (from a thread), and read the answer to EOF.
    (status line, whole answer, seconds from the head until the answer was complete and the connection closed)."""
    sk = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    stop = threading.Event()

    def send():
        for _ in range(nbytes):
            if stop.wait(every):
                return
            try:
                sk.sendall(b"x")
            except OSError:
                return
    t0 = time.time()
    sk.sendall(head)
    t = threading.Thread(target=send, daemon=True)
    t.start()
    got = b""
    try:
        while True:
            part = sk.recv(65536)
            if not part:
                break
            got += part
    except (socket.timeout, OSError):
        pass
    took = time.time() - t0
    stop.set()
    sk.close()
    return got.split(b"\r\n", 1)[0], got, took


TCP_REPAIR = 19     # linux/tcp.h: a socket closed in repair mode leaves with no FIN and no reset


def repair_available():
    """Whether this host lets the drill close a connection silently (TCP_REPAIR needs CAP_NET_ADMIN)."""
    l = socket.socket()
    try:
        l.bind(("127.0.0.1", 0))
        l.listen(1)
        c = socket.create_connection(l.getsockname(), timeout=5)
        s, _ = l.accept()
        try:
            s.setsockopt(socket.IPPROTO_TCP, TCP_REPAIR, 1)
            s.setsockopt(socket.IPPROTO_TCP, TCP_REPAIR, 0)
            return True
        except OSError:
            return False
        finally:
            s.close()
            c.close()
    finally:
        l.close()


def no_traceback(text):
    """socketserver's handle_error prints the caller's address and a traceback: the front must never reach it."""
    return "Traceback" not in text and "Exception occurred during processing" not in text


def answer_code(got):
    try:
        return json.loads(got.split(b"\r\n\r\n", 1)[1]).get("code")
    except (IndexError, ValueError, AttributeError):
        return None


def front_default(flag):
    """The front's own default for a flag, read from its argument parser's source."""
    m = re.search(r'add_argument\("%s", type=\w+, default=([0-9.]+)' % re.escape(flag), open(FRONT).read())
    return m.group(1) if m else None


# ===================================================================== stub backends (section 1)

class Stub:
    """A backend that records every non-health request it receives; its health, Host rule and very presence on its
    port are switched by the test."""

    def __init__(self, name, allowed_hosts=None):
        self.name = name
        self.port = free_port()
        self.health_ok = False
        self.allowed_hosts = allowed_hosts
        self.requests = []
        self.heads = []     # each user request's path, recorded once its headers are in (before the body is read)
        self.health_passes = 0
        self.health_hosts = []
        self.health_delay = 0.0     # seconds each health answer is held (a stalled event loop)
        self.health_stall_until = 0.0   # every health answer is held until this monotonic time
        self.health_fail_next = 0   # this many health probes fail, then health_ok rules again
        self.srv = None
        self.lock = threading.Lock()

    def start(self):
        stub = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _host_ok(self):
                if stub.allowed_hosts is None:
                    return True
                h = (self.headers.get("Host") or "").rsplit(":", 1)[0] if not (self.headers.get("Host") or "").startswith("[") else self.headers.get("Host")
                return h.lower() in stub.allowed_hosts

            def _body(self):
                te = (self.headers.get("Transfer-Encoding") or "").lower()
                if "chunked" in te:
                    out = b""
                    while True:
                        size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                        if size == 0:
                            self.rfile.readline()
                            return out
                        out += self.rfile.read(size)
                        self.rfile.readline()
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _answer(self, status, body=b"", headers=()):
                self.send_response_only(status)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _do(self):
                if self.path.startswith("/health"):
                    with stub.lock:
                        stub.health_hosts.append(self.headers.get("Host"))
                    if not self._host_ok():
                        return self._answer(421, b'{"error":{"code":"bad_host"}}')
                    if stub.health_delay:
                        time.sleep(stub.health_delay)
                    time.sleep(max(0.0, stub.health_stall_until - time.monotonic()))
                    with stub.lock:
                        fail_once = stub.health_fail_next > 0
                        if fail_once:
                            stub.health_fail_next -= 1
                    if stub.health_ok and not fail_once:
                        with stub.lock:
                            stub.health_passes += 1
                        return self._answer(200, json.dumps({"status": "ok", "module": stub.name}).encode(),
                                            [("Content-Type", "application/json")])
                    return self._answer(503, b'{"status":"down"}')
                with stub.lock:
                    stub.heads.append(self.path)
                if self.path.startswith("/stall-read"):
                    time.sleep(2.5)     # stops reading mid-body: past the relay front's --read-timeout 1.5
                body = self._body()
                with stub.lock:
                    stub.requests.append({"method": self.command, "path": self.path, "headers": self.headers.items(),
                                          "sha": hashlib.sha256(body).hexdigest(), "len": len(body)})
                if self.path.startswith("/vanish"):
                    # The copy is gone and the front never hears it: no FIN, no reset (MH-4's symptom). Only a
                    # probe the front sends now meets a host that no longer holds the connection.
                    self.close_connection = True
                    fd = self.connection.detach()
                    d = socket.socket(fileno=os.dup(fd))
                    try:
                        d.setsockopt(socket.IPPROTO_TCP, TCP_REPAIR, 1)
                    finally:
                        d.close()
                        os.close(fd)
                    return
                if self.path.startswith("/close"):
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                if self.path.startswith("/slow"):
                    time.sleep(3.0)
                    return self._answer(200, b"late")
                if self.path.startswith("/busy"):
                    time.sleep(1.5)
                    return self._answer(200, b"done")
                if self.path.startswith("/redirect"):
                    return self._answer(302, b"", [("Location", "/elsewhere")])
                if self.path.startswith("/echo"):
                    hdrs = [("X-Stub", stub.name), ("X-Body-Sha256", hashlib.sha256(body).hexdigest()),
                            ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")]
                    if "chunked=1" in self.path:
                        self.send_response_only(200)
                        for k, v in hdrs:
                            self.send_header(k, v)
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        for i in range(0, len(body), 100000):
                            part = body[i:i + 100000]
                            self.wfile.write(b"%x\r\n" % len(part) + part + b"\r\n")
                        self.wfile.write(b"0\r\n\r\n")
                        return
                    return self._answer(200, body, hdrs)
                return self._answer(200, json.dumps({"stub": stub.name, "path": self.path}).encode(),
                                    [("Content-Type", "application/json"), ("X-Stub", stub.name)])

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _do

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def handle_error(self, request, client_address):
                pass        # a client the test hung up on (the front's read timeout) is expected

        self.srv = S(("127.0.0.1", self.port), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def stop(self):
        """The port refuses connections from now on."""
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None

    def user_requests(self, path_prefix=""):
        with self.lock:
            return [r for r in self.requests if r["path"].startswith(path_prefix)]


class FrontProc:
    def __init__(self, label, backends, extra=(), health_path="/health", health_json=("status=ok",),
                 health_host=None, port=None):
        self.port = port or free_port()
        self.status = os.path.join(TMP, f"front-{label}.status")
        self.log = os.path.join(TMP, f"front-{label}.log")
        argv = [sys.executable, FRONT, "--listen", f"127.0.0.1:{self.port}", "--module", label,
                "--health-path", health_path, "--status-file", self.status]
        for b in backends:
            argv += ["--backend", b]
        for hj in health_json:
            argv += ["--health-json", hj]
        if health_host:
            argv += ["--health-host", health_host]
        argv += list(extra)
        self.argv = argv
        self.p = spawn(argv, dict(os.environ), log=self.log)
        wait_until(lambda: read_json(self.status) is not None, 10)

    def st(self):
        return read_json(self.status) or {}

    def wait_state(self, state, timeout=15, selected=None):
        return wait_until(lambda: self.st().get("state") == state
                          and (selected is None or self.st().get("selected") == selected), timeout)

    def stderr(self):
        try:
            return open(self.log, encoding="utf-8", errors="replace").read()
        except OSError:
            return ""

    def probe(self):
        return subprocess.run([sys.executable, FRONT, "--probe-status", self.status], capture_output=True,
                              timeout=20).returncode

    def stop(self):
        kill_group(self.p)
        try:
            self.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def section_front():
    print("== 1. the health-gated module front, against stub backends")
    print("-- 1a. bad arguments are refused 78 before anything listens")
    for args, why in (
            (["--backend", "https://127.0.0.1:1", "--backend", "http://127.0.0.1:2"], "an https backend"),
            (["--backend", "http://127.0.0.1:1/api", "--backend", "http://127.0.0.1:2"], "a backend with a path"),
            (["--backend", "http://u:p@127.0.0.1:1", "--backend", "http://127.0.0.1:2"], "a backend with userinfo"),
            (["--backend", "http://127.0.0.1:1"], "only one backend"),
            (["--backend", "http://127.0.0.1", "--backend", "http://127.0.0.1:2"], "a backend with no port"),
            (["--backend", "http://127.0.0.1:1", "--backend", "http://127.0.0.1:1"], "the same backend twice"),
            (["--backend", "http://127.0.0.1:1", "--backend", "http://127.0.0.1:2", "--body-min-rate", "0"],
             "a body rate that is not positive"),
            (["--backend", "http://127.0.0.1:1", "--backend", "http://127.0.0.1:2", "--body-grace", "-1"],
             "a body grace that is not positive"),
            (["--backend", "http://127.0.0.1:1", "--backend", "http://127.0.0.1:2", "--upstream-keepalive", "0"],
             "an upstream keepalive that is not positive")):
        p = subprocess.run([sys.executable, FRONT, "--listen", f"127.0.0.1:{free_port()}", "--module", "m",
                            "--health-path", "/health"] + args, capture_output=True, text=True, timeout=20)
        check(p.returncode == 78 and "MODULE_FRONT_CONFIG_INVALID" in p.stderr, f"{why}: exit 78 "
              f"MODULE_FRONT_CONFIG_INVALID (exit {p.returncode})", p.stderr)

    a, b = Stub("a").start(), Stub("b").start()
    fast = ["--interval", "0.2", "--rise", "3", "--fall", "2", "--read-timeout", "1.5"]
    fr = FrontProc("relay", [f"http://127.0.0.1:{a.port}", f"http://127.0.0.1:{b.port}"], fast)
    try:
        print("-- 1b. none healthy: 503 MODULE_UNAVAILABLE, nothing forwarded")
        check(fr.wait_state("NONE", 5), "the status file reads NONE", fr.st())
        s, doc, _, h = http_call(fr.port, "POST", "/api/anything", {"x": 1}, {"X-Actor": "drill.person"})
        check(s == 503 and (doc or {}).get("code") == "MODULE_UNAVAILABLE" and h.get("Retry-After") == "5"
              and "retry shortly" in (doc or {}).get("message", ""),
              f"503 MODULE_UNAVAILABLE with Retry-After 5 and one sentence ({s}, {doc}, {h.get('Retry-After')})")
        check(not a.user_requests() and not b.user_requests(), "neither unhealthy stub recorded the request")
        check(fr.probe() == 1, "--probe-status exits 1 while NONE")

        print("-- 1c. a backend is used only after `rise` passing probes")
        a.health_ok = True
        s, doc, _, _ = http_call(fr.port, "GET", "/api/early")
        check(s == 503 and (doc or {}).get("code") == "MODULE_UNAVAILABLE",
              f"right after A starts passing, still 503 ({s}, {doc})")
        check(fr.wait_state("SERVING", 10, f"http://127.0.0.1:{a.port}"), "A is selected", fr.st())
        st = fr.st()
        ca = next(x for x in st["backends"] if x["url"].endswith(str(a.port)))
        check(ca["healthy"] and ca["consecutive"] >= 3 and a.health_passes >= 3,
              f"after at least rise = 3 passing probes (consecutive {ca['consecutive']}, stub passes "
              f"{a.health_passes})")
        check(not a.user_requests("/api/early"), "the early request never reached A")
        check(f"MODULE_FRONT_SELECTED http://127.0.0.1:{a.port}" in fr.stderr(), "stderr logs MODULE_FRONT_SELECTED")
        check(fr.probe() == 0, "--probe-status exits 0 while SERVING")

        print("-- 1d. headers relayed verbatim, forwarding and hop-by-hop headers stripped, none added")
        sent = {"X-Actor": "drill.person", "X-CPS-Roles": "analyst", "Authorization": "Bearer drill-token",
                "X-Keep": "kept value", "Forwarded": "for=10.9.9.9", "X-Forwarded-For": "10.9.9.9",
                "X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil", "X-Real-IP": "10.9.9.9",
                "X_Forwarded_For": "10.9.9.9", "X_Real_IP": "10.9.9.9",
                "Connection": "keep-alive, X-Hop", "X-Hop": "hop", "Keep-Alive": "timeout=5", "TE": "trailers"}
        s, _, raw, rh = http_call(fr.port, "POST", "/echo?x=1", b"hello", sent, host="autoscoring:8093")
        got = a.user_requests("/echo")
        hdrs = {k.lower(): v for k, v in (got[-1]["headers"] if got else [])}
        check(s == 200 and raw == b"hello", f"the answer came through ({s})")
        check(got and got[-1]["method"] == "POST" and got[-1]["path"] == "/echo?x=1",
              "method, path and query verbatim", got[-1:] )
        check(hdrs.get("host") == "autoscoring:8093", f"Host verbatim ({hdrs.get('host')})")
        check(all(hdrs.get(k.lower()) == sent[k] for k in ("X-Actor", "X-CPS-Roles", "Authorization", "X-Keep")),
              "X-Actor, X-CPS-Roles, Authorization and an ordinary header verbatim", hdrs)
        stripped = ("forwarded", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-real-ip", "x-hop",
                    "keep-alive", "te", "x_forwarded_for", "x_real_ip")
        check(not any(k in hdrs for k in stripped), "Forwarded, X-Forwarded-*, X-Real-IP, the Connection-listed and "
              "the hop-by-hop headers are stripped", [k for k in stripped if k in hdrs])
        check(not any(k.startswith("x-forwarded") or k in ("via", "forwarded") for k in hdrs),
              "the front adds no forwarding header of its own", list(hdrs))
        check(rh.get("X-Stub") == "a", "a response header relayed verbatim")
        c = http.client.HTTPConnection("127.0.0.1", fr.port, timeout=10)
        c.request("GET", "/echo")
        r = c.getresponse()
        r.read()
        cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
        check(cookies == ["a=1", "b=2"], f"a repeated response header keeps both values in order ({cookies})")
        print("-- 1e. keep-alive: a second request on the same client connection")
        sock1 = c.sock.getsockname()[1] if c.sock is not None else None    # None: the front closed it
        c.request("GET", "/api/second")
        r2 = c.getresponse()
        r2.read()
        sock2 = c.sock.getsockname()[1] if c.sock is not None else None
        check(r2.status == 200 and a.user_requests("/api/second") and sock1 is not None and sock1 == sock2,
              f"answered on the same connection: the same client socket both times ({r2.status}, {sock1}, {sock2})")
        c.close()

        print("-- 1f. a 5 MB body, both framings, sha256-identical")
        big = os.urandom(5 * 1024 * 1024)
        want = hashlib.sha256(big).hexdigest()
        s, _, raw, rh = http_call(fr.port, "POST", "/echo", big, {"Content-Type": "application/octet-stream"},
                                  timeout=60)
        check(s == 200 and a.user_requests("/echo")[-1]["sha"] == want and hashlib.sha256(raw).hexdigest() == want,
              "Content-Length framing: the stub received and returned the same 5 MB")
        c = http.client.HTTPConnection("127.0.0.1", fr.port, timeout=60)

        def gen():
            for i in range(0, len(big), 300000):
                yield big[i:i + 300000]
        c.request("POST", "/echo?chunked=1", body=gen(), headers={"Transfer-Encoding": "chunked"},
                  encode_chunked=True)
        r = c.getresponse()
        raw = r.read()
        c.close()
        last = a.user_requests("/echo")[-1]
        check(r.status == 200 and last["sha"] == want and hashlib.sha256(raw).hexdigest() == want
              and r.getheader("Transfer-Encoding", "").lower() == "chunked",
              "chunked framing both ways: the same 5 MB in and out", (r.status, last["len"]))

        print("-- 1g. a 3xx is relayed, never followed")
        s, _, _, rh = http_call(fr.port, "GET", "/redirect")
        check(s == 302 and rh.get("Location") == "/elsewhere" and not a.user_requests("/elsewhere"),
              f"302 relayed with its Location, /elsewhere never requested ({s})")

        print("-- 1h. a lost connection is 502 and is never retried")
        n0 = len(a.user_requests("/close"))
        s, doc, _, _ = http_call(fr.port, "POST", "/close", {"write": 1})
        time.sleep(0.5)
        check(s == 502 and (doc or {}).get("code") == "MODULE_CONNECTION_LOST", f"502 MODULE_CONNECTION_LOST ({s})",
              doc)
        check(len(a.user_requests("/close")) - n0 == 1, f"the stub counts exactly ONE POST "
              f"({len(a.user_requests('/close')) - n0})")

        print("-- 1i. read timeout is 504; Upgrade is 501")
        s, doc, _, _ = http_call(fr.port, "GET", "/slow")
        check(s == 504 and (doc or {}).get("code") == "MODULE_TIMEOUT", f"504 MODULE_TIMEOUT ({s})", doc)
        n0 = len(a.user_requests())
        s, doc, _, _ = http_call(fr.port, "GET", "/ws", headers={"Upgrade": "websocket", "Connection": "Upgrade"})
        check(s == 501 and (doc or {}).get("code") == "MODULE_FRONT_UPGRADE_NOT_SUPPORTED"
              and len(a.user_requests()) == n0, f"501 MODULE_FRONT_UPGRADE_NOT_SUPPORTED, nothing forwarded ({s})")

        print("-- 1i2. framing is read strictly: an ambiguous request is 400, never forwarded")

        def raw_call(head, body=b"", wait=10):
            sk = socket.create_connection(("127.0.0.1", fr.port), timeout=wait)
            t0 = time.time()
            try:
                sk.sendall(head + body)
                got = b""
                sk.settimeout(wait)
                try:
                    while True:         # to EOF: a refusal always closes, so its whole body arrives first
                        part = sk.recv(65536)
                        if not part:
                            break
                        got += part
                        head_end = got.find(b"\r\n\r\n")
                        if head_end >= 0 and b"connection: close" not in got[:head_end].lower():
                            # an answer that keeps the connection: read exactly its Content-Length
                            cl = next((int(x.split(b":", 1)[1]) for x in got[:head_end].split(b"\r\n")
                                       if x.lower().startswith(b"content-length:")), 0)
                            if len(got) >= head_end + 4 + cl:
                                break
                except socket.timeout:
                    pass
                return got.split(b"\r\n", 1)[0], got, time.time() - t0
            finally:
                sk.close()
        for why, head, body in (
                ("two Content-Length headers", b"POST /smuggle HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n"
                 b"Content-Length: 50\r\n\r\n", b"hello"),
                ("a signed Content-Length", b"POST /smuggle HTTP/1.1\r\nHost: x\r\nContent-Length: +5\r\n\r\n",
                 b"hello"),
                ("an underscored Content-Length", b"POST /smuggle HTTP/1.1\r\nHost: x\r\nContent-Length: 1_0\r\n\r\n",
                 b"helloworld"),
                ("a Transfer-Encoding other than chunked", b"POST /smuggle HTTP/1.1\r\nHost: x\r\n"
                 b"Transfer-Encoding: gzip, chunked\r\n\r\n", b"5\r\nhello\r\n0\r\n\r\n"),
                ("a negative chunk size", b"POST /smuggle HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n",
                 b"-5\r\nhello\r\n0\r\n\r\n"),
                ("a 0x chunk size", b"POST /smuggle HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n",
                 b"0x5\r\nhello\r\n0\r\n\r\n"),
                ("a folded header value", b"POST /smuggle HTTP/1.1\r\nHost: x\r\nX-Actor: drill.person\r\n"
                 b" X-CPS-Roles: admin\r\nContent-Length: 0\r\n\r\n", b"")):
            n0 = len(a.user_requests("/smuggle"))
            line, got, _ = raw_call(head, body)
            time.sleep(0.2)
            check(b" 400 " in line + b" " and b"MODULE_FRONT_BAD_REQUEST" in got
                  and len(a.user_requests("/smuggle")) == n0,
                  f"{why}: 400 MODULE_FRONT_BAD_REQUEST, nothing reaches the stub ({line!r})", got[:300])
        # On a front left at the default 300 s read timeout (the idle bound), so only the drain's own bound can
        # answer this within seconds.
        fr300 = FrontProc("drain", [f"http://127.0.0.1:{a.port}", f"http://127.0.0.1:{b.port}"],
                          ["--interval", "0.2", "--rise", "1", "--fall", "2"])
        try:
            check(fr300.wait_state("SERVING", 10), "the default-timeout front serves", fr300.st())
            sk = socket.create_connection(("127.0.0.1", fr300.port), timeout=30)
            t0 = time.time()
            sk.sendall(b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       b"Content-Length: 100000000\r\n\r\n" + b"x" * 10)
            got = b""
            try:
                while True:
                    part = sk.recv(65536)
                    if not part:
                        break
                    got += part
            except socket.timeout:
                pass
            took = time.time() - t0
            sk.close()
            check(b" 501 " in got.split(b"\r\n", 1)[0] + b" " and took < 5.0,
                  f"a refused request whose body never arrives is answered and closed within the bounded drain, "
                  f"not the 300 s read timeout ({got[:40]!r}, {took:.2f} s)")
            print("-- 1i3. a body that trickles: the drain is bounded in total, a refusal holds no slot, a relayed "
                  "body keeps a minimum rate")
            # A byte every 0.5 s for 6 s: each receive is short, so only a TOTAL bound answers within ~2 s.
            line, got, took = trickle(fr300.port, b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
                                      b"Connection: Upgrade\r\nContent-Length: 100\r\n\r\n", 12, 0.5)
            check(b" 501 " in line + b" " and took < 3.0,
                  f"a refused request whose body trickles a byte every 0.5 s is answered 501 and closed within the "
                  f"drain's 2 s total, not at the body's end ({line!r}, {took:.2f} s)")
        finally:
            fr300.stop()
        fr1 = FrontProc("oneslot", [f"http://127.0.0.1:{a.port}", f"http://127.0.0.1:{b.port}"],
                        ["--interval", "0.2", "--rise", "1", "--max-connections", "1"])
        try:
            check(fr1.wait_state("SERVING", 10), "the one-slot front serves", fr1.st())
            res, done = {}, threading.Event()

            def first():
                res["busy"] = http_call(fr1.port, "GET", "/busy?slot=1")[0]
                done.set()
            n_busy = len(a.user_requests("/busy?slot=1"))
            t1 = threading.Thread(target=first)
            t1.start()
            wait_until(lambda: len(a.user_requests("/busy?slot=1")) > n_busy, 5)
            t2 = threading.Thread(target=lambda: res.setdefault("second", trickle(
                fr1.port, b"POST /api/refused HTTP/1.1\r\nHost: x\r\nContent-Length: 50\r\n\r\n", 40, 0.3)))
            t2.start()
            time.sleep(0.2)
            done.wait(10)
            s3, _, _, _ = http_call(fr1.port, "GET", "/api/third")     # as soon as /busy completed
            t1.join(10)
            t2.join(20)
            line, got, _ = res.get("second") or (b"", b"", 0)
            check(res.get("busy") == 200 and b" 503 " in line + b" " and answer_code(got) == "MODULE_FRONT_BUSY",
                  f"while /busy holds the one slot a second request is refused BUSY as its body trickles "
                  f"({res.get('busy')}, {line!r})")
            check(s3 == 200, f"a third request sent as soon as /busy completed is answered 200: the refused one, "
                  f"still draining, held no slot ({s3})")
            check(not a.user_requests("/api/refused"), "the refused request was not forwarded")
        finally:
            fr1.stop()
        frs = FrontProc("slowbody", [f"http://127.0.0.1:{a.port}", f"http://127.0.0.1:{b.port}"],
                        ["--interval", "0.2", "--rise", "1", "--max-connections", "1", "--body-min-rate", "100",
                         "--body-grace", "1"])
        try:
            check(frs.wait_state("SERVING", 10), "the slow-body front serves", frs.st())
            line, got, took = trickle(frs.port, b"POST /api/trickle HTTP/1.1\r\nHost: x\r\n"
                                      b"Content-Length: 10000\r\n\r\n", 100, 0.2)
            time.sleep(0.5)
            rec = a.user_requests("/api/trickle") + b.user_requests("/api/trickle")
            check(b" 408 " in line + b" " and answer_code(got) == "MODULE_FRONT_BODY_TOO_SLOW" and took < 4.0,
                  f"a relayed body below --body-min-rate (5 B/s against 100 B/s after a 1 s grace) is cut: 408 "
                  f"MODULE_FRONT_BODY_TOO_SLOW within the bound ({line!r}, {took:.2f} s)", got[:300])
            check(b"reset its request" in got,
                  "the 408 says the front reset the instance's request before the body ended", got[:400])
            check(not rec,
                  f"the stub recorded no request for /api/trickle: the instance's connection was reset, so its read "
                  f"of the body failed and it kept none of the bytes it had (a FIN would hand it a short body) "
                  f"({[r['len'] for r in rec]})")
            # A chunked body whose FIRST size line trickles is read before the front connects: nothing reaches the
            # instance, and the 408 says so.
            line, got, took = trickle(frs.port, b"POST /api/chunk-trickle HTTP/1.1\r\nHost: x\r\n"
                                      b"Transfer-Encoding: chunked\r\n\r\n1;", 100, 0.2)
            time.sleep(0.5)
            check(b" 408 " in line + b" " and answer_code(got) == "MODULE_FRONT_BODY_TOO_SLOW"
                  and b"nothing was sent to the instance" in got and b"reset" not in got,
                  f"a chunked POST whose first size line trickles is 408 with the not-sent wording ({line!r}, "
                  f"{took:.2f} s)", got[:400])
            check(not a.user_requests("/api/chunk-trickle") and not b.user_requests("/api/chunk-trickle"),
                  "the stub recorded nothing for /api/chunk-trickle")
            # The caller drops mid-body after the front sent the instance its headers (ClientGone): reset, so the
            # instance keeps nothing of the bytes it had.
            sk = socket.create_connection(("127.0.0.1", frs.port), timeout=10)
            sk.sendall(b"POST /api/gone HTTP/1.1\r\nHost: x\r\nContent-Length: 10000\r\n\r\nxxxxx")
            time.sleep(0.4)
            sk.close()
            time.sleep(0.6)
            gone = a.user_requests("/api/gone") + b.user_requests("/api/gone")
            check(not gone, f"a caller that closes after 5 of 10000 body bytes leaves the stub no completed request: "
                  f"the front reset the instance's request ({[r['len'] for r in gone]})")
            # A malformed LATER chunk size: the headers and the first chunk were sent, so the 400 says the instance
            # received an incomplete request, reset, never "not forwarded".
            sk = socket.create_connection(("127.0.0.1", frs.port), timeout=10)
            sk.sendall(b"POST /api/badchunk HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"
                       b"5\r\nxxxxx\r\n")
            time.sleep(0.4)
            sk.sendall(b"zz\r\nyy\r\n0\r\n\r\n")
            got = b""
            try:
                while True:
                    part = sk.recv(65536)
                    if not part:
                        break
                    got += part
            except OSError:
                pass
            sk.close()
            time.sleep(0.6)
            bad = a.user_requests("/api/badchunk") + b.user_requests("/api/badchunk")
            check(got.startswith(b"HTTP/1.1 400 ") and answer_code(got) == "MODULE_FRONT_BAD_REQUEST"
                  and b"received an incomplete request" in got and b"not forwarded" not in got,
                  "a malformed second chunk size is 400 with the started-request wording", got[:400])
            check(not bad, f"the stub recorded no completed request for /api/badchunk ({[r['len'] for r in bad]})")
            # The caller RESETS mid-body (SO_LINGER 0 on its close): the front's read fails with a reset, and the
            # `finally` resets the instance's request too (a body not sent to its end is never ended with a FIN).
            sk = socket.create_connection(("127.0.0.1", frs.port), timeout=10)
            sk.sendall(b"POST /api/reset HTTP/1.1\r\nHost: x\r\nContent-Length: 10000\r\n\r\nxxxxx")
            time.sleep(0.4)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            sk.close()
            time.sleep(0.6)
            rst = a.user_requests("/api/reset") + b.user_requests("/api/reset")
            heard = [p for st in (a, b) for p in st.heads if p.startswith("/api/reset")]
            check(heard and not rst, f"a caller that resets after 5 of 10000 body bytes: the stub had the request's "
                  f"headers ({heard}) and recorded no completed request ({[r['len'] for r in rst]})")
            # A caller that RESETS before the front connects prints nothing: (a) an idle keep-alive connection
            # reset after a 200 (the front is reading the next request line), (b) a chunked POST reset while the
            # front reads its first size line. Each is judged on what the front's stderr gained in that case only.
            def rst_close(sock):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                sock.close()
            mark = len(frs.stderr())
            sk = socket.create_connection(("127.0.0.1", frs.port), timeout=10)
            sk.sendall(b"GET /api/keepalive HTTP/1.1\r\nHost: x\r\n\r\n")
            got = b""
            while b"\r\n\r\n" not in got:
                part = sk.recv(65536)
                if not part:
                    break
                got += part
            head, _, rest = got.partition(b"\r\n\r\n")
            m = re.search(rb"(?im)^content-length:\s*(\d+)", head)
            need = int(m.group(1)) if m else 0
            while len(rest) < need:
                part = sk.recv(65536)
                if not part:
                    break
                rest += part
            ka_ok = head.startswith(b"HTTP/1.1 200 ") and len(rest) == need
            rst_close(sk)
            time.sleep(0.5)
            gained = frs.stderr()[mark:]
            s5, _, _, _ = http_call(frs.port, "GET", "/api/after-ka-reset")
            check(ka_ok and no_traceback(gained) and s5 == 200,
                  f"a keep-alive connection reset after its 200 prints nothing on the front's stderr, and the next "
                  f"request is 200 ({head[:40]!r}, {s5})", gained[-600:])
            mark = len(frs.stderr())
            sk = socket.create_connection(("127.0.0.1", frs.port), timeout=10)
            sk.sendall(b"POST /api/chunk-reset HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n")
            time.sleep(0.4)
            rst_close(sk)
            time.sleep(0.5)
            gained = frs.stderr()[mark:]
            s6, _, _, _ = http_call(frs.port, "GET", "/api/after-chunk-reset")
            heard = [p for st in (a, b) for p in st.heads if p.startswith("/api/chunk-reset")]
            check(no_traceback(gained) and not heard and s6 == 200,
                  f"a chunked POST reset while the front reads its first size line prints nothing, is relayed to "
                  f"no copy ({heard}), and the next request is 200 ({s6})", gained[-600:])
            # MH-1: a chunked POST whose FIRST size line is cut by the end of the stream ("5", no CRLF, then a
            # plain close) is a caller gone: the front never reads "5" as a size, so it opens no request to a copy.
            mark = len(frs.stderr())
            sk = socket.create_connection(("127.0.0.1", frs.port), timeout=10)
            sk.sendall(b"POST /api/chunk-cut HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n5")
            time.sleep(0.3)
            sk.shutdown(socket.SHUT_WR)
            got = b""
            try:
                while True:
                    part = sk.recv(65536)
                    if not part:
                        break
                    got += part
            except OSError:
                pass
            sk.close()
            time.sleep(0.5)
            gained = frs.stderr()[mark:]
            s7, _, _, _ = http_call(frs.port, "GET", "/api/after-chunk-cut")
            heard = [p for st in (a, b) for p in st.heads if p.startswith("/api/chunk-cut")]
            check(not heard and got == b"" and no_traceback(gained) and s7 == 200,
                  f"a chunked POST whose first size line is cut by the end of the stream ('5', no line end) is a "
                  f"caller gone: relayed to no copy ({heard}), answered nothing ({got[:60]!r}), nothing printed, and "
                  f"the next request is 200 ({s7})", gained[-600:])
            s4, _, _, _ = http_call(frs.port, "GET", "/api/after-slow")
            check(s4 == 200, f"the next request is answered 200: the cut body freed its slot ({s4})")
        finally:
            frs.stop()

        # The INSTANCE stops reading mid-body: the front's send times out after --read-timeout (1.5 s on the relay
        # front), and the `finally` resets the request, so the stub, resuming, reads a reset, never a short body.
        big = 50 * 1024 * 1024
        sk = socket.create_connection(("127.0.0.1", fr.port), timeout=20)

        def push():
            try:
                sk.sendall(b"POST /stall-read HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % big)
                chunk = b"y" * (1024 * 1024)
                for _ in range(50):
                    sk.sendall(chunk)
            except OSError:
                pass
        tp = threading.Thread(target=push, daemon=True)
        tp.start()
        got = b""
        try:
            while True:
                part = sk.recv(65536)
                if not part:
                    break
                got += part
        except OSError:
            pass
        sk.close()
        time.sleep(3.5)
        stall = a.user_requests("/stall-read") + b.user_requests("/stall-read")
        check(got.startswith(b"HTTP/1.1 504 ") and answer_code(got) == "MODULE_TIMEOUT",
              "an instance that stops reading a 50 MB body is answered 504 MODULE_TIMEOUT", got[:300])
        check(not stall, f"the stub, resuming, recorded no completed request for /stall-read: the front reset it "
              f"({[r['len'] for r in stall]})")

        print("-- 1j. two answering at once: 503 MODULE_TWO_INSTANCES_SERVING, nothing forwarded")
        b.health_ok = True
        check(fr.wait_state("TWO_SERVING", 5), "the status file reads TWO_SERVING", fr.st())
        na, nb = len(a.user_requests()), len(b.user_requests())
        s, doc, _, _ = http_call(fr.port, "POST", "/api/write", {"x": 1})
        check(s == 503 and (doc or {}).get("code") == "MODULE_TWO_INSTANCES_SERVING"
              and "not sharing one store under one lock" in (doc or {}).get("message", ""),
              f"503 MODULE_TWO_INSTANCES_SERVING ({s}, {doc})")
        check(len(a.user_requests()) == na and len(b.user_requests()) == nb, "neither stub recorded the request")
        check("MODULE_FRONT_TWO_SERVING" in fr.stderr(), "stderr logs MODULE_FRONT_TWO_SERVING")
        check(fr.probe() == 1, "--probe-status exits 1 while TWO_SERVING")
        print("-- 1j1. the refusal is latched: one failed probe of A never lifts it")
        snaps, answers, t_end = [], [], None
        a.health_fail_next = 1
        t_stop = time.time() + 8
        while time.time() < t_stop:
            snaps.append(fr.st().get("state"))
            s, doc, _, _ = http_call(fr.port, "POST", "/api/latched", {"x": 1})
            answers.append((s, (doc or {}).get("code")))
            if a.health_fail_next == 0 and t_end is None:
                t_end = time.time() + 1.2      # six rounds past the failed probe
            if t_end is not None and time.time() > t_end:
                break
            time.sleep(0.02)
        check(a.health_fail_next == 0, "A failed exactly one health probe")
        check(snaps and all(x == "TWO_SERVING" for x in snaps),
              f"every status snapshot stayed TWO_SERVING ({len(snaps)} read: {sorted(set(map(str, snaps)))})")
        check(answers and all(x == (503, "MODULE_TWO_INSTANCES_SERVING") for x in answers),
              f"every request in that window was refused 503 MODULE_TWO_INSTANCES_SERVING "
              f"({len(answers)}: {sorted(set(answers), key=str)})")
        check(not a.user_requests("/api/latched") and not b.user_requests("/api/latched"),
              "neither stub recorded any of them")
        print("-- 1j2. it lifts only once A has failed `fall` probes, then B is selected; A, still answering on its "
              "port, receives nothing")
        a.health_ok = False
        snaps, n_exit = [], 0
        t_stop = time.time() + 10
        while time.time() < t_stop:
            st = fr.st()
            snaps.append((st.get("state"), st.get("selected")))
            s, _, _, _ = http_call(fr.port, "POST", "/api/exit", {"x": 1})
            if s == 200:
                n_exit += 1
                if n_exit >= 3:
                    break
            time.sleep(0.02)
        first_out = next((x for x in snaps if x[0] != "TWO_SERVING"), None)
        check(first_out == ("SERVING", f"http://127.0.0.1:{b.port}"),
              f"the first state after TWO_SERVING is SERVING with B selected ({first_out})")
        check(n_exit >= 3 and len(b.user_requests("/api/exit")) == n_exit, f"B served after it ({n_exit})")
        check(len(a.user_requests()) == na, f"A recorded no request from the TWO_SERVING entry on "
              f"({len(a.user_requests()) - na})")
        a.health_ok, b.health_ok = True, False
        check(fr.wait_state("SERVING", 8, f"http://127.0.0.1:{a.port}"), "once B stops answering, A serves again")
    finally:
        fr.stop()

    print("-- 1j3. the selection rules: `fall` failures before a switch, sticky, never round-robin")
    # rise 1, fall 4 (rise <= fall - 2, so B is healthy while A is still selected), several requests a round. A's
    # health fails while its port keeps answering; B's health starts only after A's first failed probe.
    s1, s2 = Stub("s1").start(), Stub("s2").start()
    s1.health_ok = True
    fall = 4
    fr = FrontProc("select", [f"http://127.0.0.1:{s1.port}", f"http://127.0.0.1:{s2.port}"],
                   ["--interval", "0.5", "--rise", "1", "--fall", str(fall)])
    ua, ub = f"http://127.0.0.1:{s1.port}", f"http://127.0.0.1:{s2.port}"

    def a_consec(st):
        return next((x["consecutive"] for x in st.get("backends", []) if x["url"] == ua), None)
    try:
        check(fr.wait_state("SERVING", 5, ua), "A selected")
        s1.health_ok = False
        b_on, rows, i = False, [], 0
        t_stop = time.time() + 15
        while time.time() < t_stop:
            before = fr.st()
            if not b_on and (a_consec(before) or 0) <= -1:
                s2.health_ok, b_on = True, True
            i += 1
            s, _, _, _ = http_call(fr.port, "GET", f"/api/sel/{i}")
            after = fr.st()
            who = ("a" if s1.user_requests(f"/api/sel/{i}") else "") + ("b" if s2.user_requests(f"/api/sel/{i}")
                                                                          else "")
            rows.append((before, after, s, who))
            if sum(1 for r in rows if r[1].get("selected") == ub and r[2] == 200) >= 10:
                break
            time.sleep(0.02)
        snaps = [x for r in rows for x in r[:2]]
        early = [(a_consec(x), x.get("selected")) for x in snaps if (a_consec(x) or 0) > -fall]
        check(b_on and early and all(sel == ua for _, sel in early),
              f"every snapshot in which A has failed fewer than fall = {fall} probes still has A selected "
              f"({sorted(set(map(str, early)))})")
        late = next(((a_consec(x), x.get("selected")) for x in snaps if (a_consec(x) or 0) <= -fall), None)
        check(late == (-fall, ub), f"the first snapshot at -{fall} has B selected ({late})")
        on_a = [r for r in rows if r[0].get("selected") == ua and r[1].get("selected") == ua]
        on_b = [r for r in rows if r[0].get("selected") == ub and r[1].get("selected") == ub]
        check(on_a and all(r[2] == 200 and r[3] == "a" for r in on_a),
              f"every request sent while A was selected reached A, B none of them ({len(on_a)} sent, "
              f"{sorted(set((r[2], r[3]) for r in on_a))})")
        check(len(on_b) >= 5 and all(r[2] == 200 and r[3] == "b" for r in on_b),
              f"after the switch every request reached B ({len(on_b)}, {sorted(set((r[2], r[3]) for r in on_b))})")
    finally:
        fr.stop()
        s1.stop()
        s2.stop()

    print("-- 1o. a health stall on the only copy, at the FinExtract front's own --interval / --fall / "
          "--connect-timeout")
    over = _yaml_load(OVERRIDE)["services"]["finextract"]["command"]
    over = over.value if isinstance(over, _Tagged) else over

    def flag(name):
        v = [over[i + 1] for i, x in enumerate(over[:-1]) if x == name]
        return v[-1] if v else front_default(name)
    fx_args = []
    for name in ("--interval", "--rise", "--fall", "--connect-timeout"):
        fx_args += [name, str(flag(name))]
    print(f"  ..    the FinExtract front's probe settings: {' '.join(fx_args)}")
    dflt = []
    for name in ("--interval", "--rise", "--fall", "--connect-timeout"):
        dflt += [name, str(front_default(name))]
    fx, fy = Stub("fx").start(), Stub("fy").start()
    fx.health_ok = True
    fr = FrontProc("fxstall", [f"http://127.0.0.1:{fx.port}", f"http://127.0.0.1:{fy.port}"], fx_args)
    frd = FrontProc("fxstall-default", [f"http://127.0.0.1:{fx.port}", f"http://127.0.0.1:{fy.port}"], dflt)
    try:
        ux = f"http://127.0.0.1:{fx.port}"
        check(fr.wait_state("SERVING", 30, ux) and frd.wait_state("SERVING", 30, ux), "both fronts serve the copy")
        # 6.5 s: whatever the phase of the probes, two in a row time out (the first starts within one interval of
        # the stall, the second ~2.05 s after it, and the stall outlasts that one's 2 s timeout).
        fx.health_stall_until = time.monotonic() + 6.5
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("during", http_call(fr.port, "GET", "/api/during")[0]))
        t.start()
        seen, seen_d = set(), set()
        t_stop = time.time() + 6.5 + 6.0
        while time.time() < t_stop:
            seen.add((fr.st().get("state"), fr.st().get("selected")))
            seen_d.add(frd.st().get("state"))
            time.sleep(0.1)
        t.join(10)
        check(seen == {("SERVING", ux)} and res.get("during") == 200,
              f"with {' '.join(fx_args)} a 6.5 s health stall leaves the front SERVING on the copy and the request "
              f"is answered ({sorted(map(str, seen))}, {res.get('during')})")
        check("NONE" in seen_d, f"CONTROL: the same stall at the front's defaults ({' '.join(dflt)}) reads NONE "
              f"({sorted(map(str, seen_d))})")
    finally:
        fr.stop()
        frd.stop()
        fx.stop()
        fy.stop()

    print("-- 1k. a handover is not two serving (judged on each backend's latest probe)")
    # rise 1 / fall 3: the dead active still reads healthy for two rounds after the new one has risen, which is
    # exactly when a hysteresis-based count would see two.
    a.health_ok, b.health_ok = True, False
    if a.srv is None:
        a.start()
    fr = FrontProc("handover", [f"http://127.0.0.1:{a.port}", f"http://127.0.0.1:{b.port}"],
                   ["--interval", "0.2", "--rise", "1", "--fall", "3"])
    try:
        check(fr.wait_state("SERVING", 5, f"http://127.0.0.1:{a.port}"), "A selected")
        a.stop()
        b.health_ok = True
        statuses = set()

        def poll():
            s, doc, _, _ = http_call(fr.port, "GET", "/api/h")
            statuses.add((s, (doc or {}).get("code") if s >= 500 else None))
            return fr.st().get("selected") == f"http://127.0.0.1:{b.port}" and s == 200
        check(wait_until(poll, 10, 0.05), "B selected and answering", fr.st())
        check("MODULE_FRONT_TWO_SERVING" not in fr.stderr(), "MODULE_FRONT_TWO_SERVING never logged",
              fr.stderr()[-400:])
        check(all(s == 200 or code in ("MODULE_CONNECTION_LOST", "MODULE_UNAVAILABLE") for s, code in statuses),
              f"every answer in the handover was 200, 502 or 503 MODULE_UNAVAILABLE ({sorted(statuses, key=str)})")
        check((502, "MODULE_CONNECTION_LOST") in statuses,
              f"a refused connect happened while the dead copy was still selected: a 502 MODULE_CONNECTION_LOST "
              f"({sorted(statuses, key=str)})")
        check(no_traceback(fr.stderr()), "the front's stderr holds no traceback and no request report (a refused "
              "connect is answered and logs nothing)", fr.stderr()[-600:])
    finally:
        fr.stop()

    print("-- 1l. the probe's Host: the default is localhost, never the listen address; a copy's name is refused")
    c1, c2 = Stub("h1", {"localhost", "autoscoring"}).start(), Stub("h2", {"localhost", "autoscoring"}).start()
    c1.health_ok = True
    fr = FrontProc("host", [f"http://127.0.0.1:{c1.port}", f"http://127.0.0.1:{c2.port}"],
                   ["--interval", "0.2", "--rise", "1"])
    try:
        check(fr.wait_state("SERVING", 5), "with the default --health-host the stub that checks Host is healthy",
              (fr.st(), c1.health_hosts[-3:]))
        check(c1.health_hosts and all(h == "localhost" for h in c1.health_hosts), f"the probe sent Host: localhost "
              f"({sorted(set(c1.health_hosts))})")
    finally:
        fr.stop()
    fr = FrontProc("hostcopy", [f"http://127.0.0.1:{c1.port}", f"http://127.0.0.1:{c2.port}"],
                   ["--interval", "0.2", "--rise", "1"], health_host="autoscoring-a")
    try:
        time.sleep(1.5)
        n0 = len(c1.user_requests())
        s, doc, _, _ = http_call(fr.port, "GET", "/api/x")
        check(fr.st().get("state") == "NONE" and s == 503 and len(c1.user_requests()) == n0,
              f"a probe Host the module refuses (421) leaves it unhealthy: NONE, 503, nothing forwarded ({s})")
    finally:
        fr.stop()

    print("-- 1m. over --max-connections: 503 MODULE_FRONT_BUSY")
    fr = FrontProc("busy", [f"http://127.0.0.1:{c1.port}", f"http://127.0.0.1:{c2.port}"],
                   ["--interval", "0.2", "--rise", "1", "--max-connections", "1"])
    try:
        fr.wait_state("SERVING", 5)
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("first", http_call(fr.port, "GET", "/busy")[0]))
        t.start()
        wait_until(lambda: c1.user_requests("/busy"), 5)
        s, doc, _, _ = http_call(fr.port, "GET", "/api/second")
        t.join(10)
        check(s == 503 and (doc or {}).get("code") == "MODULE_FRONT_BUSY" and res.get("first") == 200,
              f"the second concurrent request is 503 MODULE_FRONT_BUSY, the first completes ({s}, {res})")
        check(not c1.user_requests("/api/second"), "the refused request was not forwarded")
    finally:
        fr.stop()
    print("-- 1p. a failed connect drains the chunked body the relay already opened (502 refused, 504 timed out)")
    # MH-2: the relay reads a chunked body's first size line before it connects. On a refused or timed-out connect
    # the drain must continue THAT reader, not a fresh one (which would read the first chunk's data as a size line).
    # The body: "5", 0.3 s, "abcde" (hex, so a mis-framed drain reads it as a 0xabcde-byte chunk and waits out its
    # 2 s), 0.3 s, then "5 world 0". A correct drain reaches the terminator and answers at once after the last send.
    def chunked_after_failed_connect(port, path):
        sk = socket.create_connection(("127.0.0.1", port), timeout=10)
        reset = False
        try:
            sk.sendall(b"POST " + path + b" HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n5\r\n")
            time.sleep(0.3)
            sk.sendall(b"abcde\r\n")
            time.sleep(0.3)
            sk.sendall(b"5\r\nworld\r\n0\r\n\r\n")
            t_last = time.time()
            got = b""
            while True:
                part = sk.recv(65536)
                if not part:
                    break
                got += part
        except ConnectionResetError:
            reset, t_last = True, time.time()
        except OSError:
            t_last = time.time()
        took = time.time() - t_last
        sk.close()
        return got, took, reset
    d1, d2 = Stub("d1").start(), Stub("d2").start()
    d1.health_ok = True
    # --fall 1000: the dead copy stays selected, so every request meets the failed connect.
    frp = FrontProc("drainrelay", [f"http://127.0.0.1:{d1.port}", f"http://127.0.0.1:{d2.port}"],
                   ["--interval", "0.2", "--rise", "1", "--fall", "1000", "--connect-timeout", "0.5"])
    hold = []
    try:
        check(frp.wait_state("SERVING", 5, f"http://127.0.0.1:{d1.port}"), "the drain-relay front serves d1")
        d1.stop()       # refused from now on, still selected
        mark = len(frp.stderr())
        got, took, reset = chunked_after_failed_connect(frp.port, b"/api/drain-refused")
        check(got.startswith(b"HTTP/1.1 502 ") and answer_code(got) == "MODULE_CONNECTION_LOST" and not reset
              and took < 0.8,
              f"a chunked POST meeting a refused connect is answered 502 MODULE_CONNECTION_LOST only after its whole "
              f"body was drained, with no reset ({got[:40]!r}, {took:.2f} s after the last send, reset {reset})",
              got[:300])
        # Timed out: the selected copy's port now holds a listener whose accept queue is full, so a connect hangs
        # past --connect-timeout 0.5.
        lst = socket.socket()
        lst.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        lst.bind(("127.0.0.1", d1.port))
        lst.listen(0)
        hold.append(lst)
        for _ in range(4):
            c = socket.socket()
            c.setblocking(False)
            try:
                c.connect(("127.0.0.1", d1.port))
            except (BlockingIOError, OSError):
                pass
            hold.append(c)
        time.sleep(0.3)
        got, took, reset = chunked_after_failed_connect(frp.port, b"/api/drain-timeout")
        check(got.startswith(b"HTTP/1.1 504 ") and answer_code(got) == "MODULE_TIMEOUT" and not reset
              and took < 0.8,
              f"a chunked POST meeting a timed-out connect is answered 504 MODULE_TIMEOUT only after its whole body "
              f"was drained, with no reset ({got[:40]!r}, {took:.2f} s after the last send, reset {reset})",
              got[:300])
        check(no_traceback(frp.stderr()[mark:]), "the front's stderr holds no traceback in 1p", frp.stderr()[-600:])
        check(not d2.user_requests("/api/drain"), "nothing of 1p reached the other copy")
    finally:
        frp.stop()
        for x in hold:
            x.close()
        d2.stop()

    print("-- 1q. a copy whose connection ends with no FIN and no reset: the front's keepalive answers 502 in seconds")
    # MH-4: the write in flight at a SIGKILL was once answered nothing until the caller's own timeout: the end of the
    # dead copy's connection never reached the front, which waits in getresponse() for up to --read-timeout (300 s,
    # left at its default here). The stub drops its connection in TCP repair mode, so nothing is sent; the front's
    # keepalive probe then meets a host without the connection, is reset, and the caller is answered 502.
    if not repair_available():
        print("  ..    NOT RUN: this host refuses TCP_REPAIR (CAP_NET_ADMIN), so no connection can be dropped "
              "silently; 1q counts nothing here")
    else:
        v1, v2 = Stub("v1").start(), Stub("v2").start()
        v1.health_ok = True
        frq = FrontProc("vanish", [f"http://127.0.0.1:{v1.port}", f"http://127.0.0.1:{v2.port}"],
                        ["--interval", "0.2", "--rise", "1"])
        try:
            check(frq.wait_state("SERVING", 5, f"http://127.0.0.1:{v1.port}"), "the vanish front serves v1")
            mark = len(frq.stderr())
            t0 = time.time()
            try:
                s, doc, _, _ = http_call(frq.port, "POST", "/vanish", {"x": 1}, timeout=40)
            except OSError as e:
                s, doc = f"conn:{type(e).__name__}", None
            took = time.time() - t0
            check(s == 502 and (doc or {}).get("code") == "MODULE_CONNECTION_LOST"
                  and "may or may not have been applied" in (doc or {}).get("message", "") and took < 15.0,
                  f"a copy that took the request and vanished silently is answered 502 MODULE_CONNECTION_LOST "
                  f"('may or may not have been applied') within 15 s, not the 300 s read timeout ({s}, {took:.1f} s)",
                  doc)
            check(len(v1.user_requests("/vanish")) == 1 and not v2.user_requests("/vanish"),
                  "the request reached the selected copy once and the other copy not at all")
            s2, _, _, _ = http_call(frq.port, "GET", "/api/after-vanish")
            check(s2 == 200 and no_traceback(frq.stderr()[mark:]),
                  f"the next request is 200 and the front's stderr holds no traceback ({s2})", frq.stderr()[-600:])
        finally:
            frq.stop()
            v1.stop()
            v2.stop()

    print("-- 1n. a stopped front reads unhealthy")
    check(subprocess.run([sys.executable, FRONT, "--probe-status", os.path.join(TMP, "absent.status")],
                         capture_output=True).returncode == 1, "--probe-status of a missing file exits 1")
    stale = os.path.join(TMP, "stale.status")
    doc = read_json(fr.status) or {}
    doc["updatedAtEpoch"] = time.time() - 600
    json.dump(doc, open(stale, "w"))
    check(subprocess.run([sys.executable, FRONT, "--probe-status", stale], capture_output=True).returncode == 1,
          "--probe-status of a SERVING file not updated for 10 minutes exits 1")
    for s in (a, b, c1, c2):
        s.stop()


# ===================================================================== the guard's standby mode (section 2)

def guard_env(mode="standby", state=None, settle=None, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HELIX_SINGLE_WRITER")}
    if mode is not None:
        env["HELIX_SINGLE_WRITER_MODE"] = mode
    if state is not None:
        env["HELIX_SINGLE_WRITER_STATE"] = state
    if settle is not None:
        env["HELIX_SINGLE_WRITER_SETTLE_SECONDS"] = str(settle)
    env.update(extra)
    return env


def guard_argv(store, script, wait=1.0):
    return [sys.executable, GUARD, "--store", store, "--wait-seconds", str(wait), "--poll-seconds", "0.05", "--",
            "/bin/sh", "-c", script]


def section_guard():
    print("== 2. the guard's standby mode (stack-free)")
    store = os.path.join(TMP, "g-store")
    sleeper = f"exec {sys.executable} -c 'import time; time.sleep(600)'"

    print("-- 2a. the single mode writes no history and no state file")
    st_single = os.path.join(TMP, "g-single.state")
    p = subprocess.run(guard_argv(store, "true"), env=guard_env(mode=None, state=st_single), capture_output=True,
                       text=True, timeout=20)
    p2 = subprocess.run(guard_argv(store, "true"), env=guard_env(mode="single", state=st_single),
                        capture_output=True, text=True, timeout=20)
    p3 = subprocess.run(guard_argv(store, "true"), env=guard_env(mode="", state=st_single), capture_output=True,
                        text=True, timeout=20)
    check(p.returncode == 0 and p2.returncode == 0 and p3.returncode == 0, "absent, 'single' and empty all run the "
          "command", (p.stderr, p2.stderr, p3.stderr))
    check(not os.path.exists(os.path.join(store, ".helix-single-writer.history")) and not os.path.exists(st_single),
          "no history file in the store and no state file")

    print("-- 2b. configuration refusals: 78, the command never runs")
    mk = os.path.join(TMP, "g-ran")
    cases = [
        (guard_env(mode="active"), "an unknown mode", "HELIX_SINGLE_WRITER_MODE"),
        (guard_env(mode="Standby"), "a mode in another case", "HELIX_SINGLE_WRITER_MODE"),
        (guard_env(state=os.path.join(TMP, "g-x.state"), settle="soon"), "a settle that is not a number",
         "HELIX_SINGLE_WRITER_SETTLE_SECONDS"),
        (guard_env(state=os.path.join(TMP, "g-x.state"), settle="121"), "a settle above 120 s",
         "HELIX_SINGLE_WRITER_SETTLE_SECONDS"),
        (guard_env(state=os.path.join(TMP, "g-x.state"), settle="-1"), "a negative settle",
         "HELIX_SINGLE_WRITER_SETTLE_SECONDS"),
        (guard_env(state=os.path.join(store, "copy.state")), "a state file inside the store",
         "inside the store"),
    ]
    for env, why, needle in cases:
        p = subprocess.run(guard_argv(store, f"touch {mk}"), env=env, capture_output=True, text=True, timeout=20)
        check(p.returncode == 78 and "MODULE_GUARD_CONFIG_INVALID" in p.stderr and needle in p.stderr
              and not os.path.exists(mk), f"{why}: exit 78 MODULE_GUARD_CONFIG_INVALID, not run (exit "
              f"{p.returncode})", p.stderr)
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    shared = os.path.join(TMP, "g-shared.state")
    open(shared, "w").write(f"ACTIVE {live.pid} 4\n")
    p = subprocess.run(guard_argv(store, f"touch {mk}"), env=guard_env(state=shared), capture_output=True,
                       text=True, timeout=20)
    check(p.returncode == 78 and "another copy writes this state file" in p.stderr and not os.path.exists(mk)
          and state_of(shared) == ["ACTIVE", str(live.pid), "4"],
          f"a state file naming another LIVE process: 78, not run, the file untouched (exit {p.returncode})", p.stderr)
    live.kill()
    live.wait()
    p = subprocess.run([sys.executable, GUARD, "--probe", "--store", store, "--", "true"], capture_output=True,
                       text=True, timeout=20)
    check(p.returncode == 78 and "MODULE_GUARD_CONFIG_INVALID" in p.stderr, "--probe with --store: 78")
    p = subprocess.run([sys.executable, GUARD, "--", "true"], capture_output=True, text=True, timeout=20)
    check(p.returncode == 2 and "--store" in p.stderr, f"--store is still required outside --probe (exit "
          f"{p.returncode})")

    print("-- 2c. a first start: epoch 1, takeover false, no settle; then a standby waits past 3x its wait")
    store = os.path.join(TMP, "g-store2")
    stA, stB = os.path.join(TMP, "g-a.state"), os.path.join(TMP, "g-b.state")
    open(stA, "w").write(f"ACTIVE {live.pid} 9\n")      # a stale ACTIVE from a dead pid
    t0 = time.time()
    A = spawn(guard_argv(store, sleeper), guard_env(state=stA, settle=3), log=os.path.join(TMP, "g-a.log"))
    check(wait_until(lambda: state_of(stA) == ["ACTIVE", str(A.pid), "1"], 10), "A runs its command: state "
          "ACTIVE <pid> 1", state_of(stA))
    h = history(store)
    check(len(h) == 1 and h[0]["epoch"] == 1 and h[0]["takeover"] is False and h[0]["pid"] == A.pid
          and h[0]["previousPid"] is None and h[0]["settleSeconds"] == 0.0
          and h[0]["contract"] == "helix.single-writer-history/1",
          "history epoch 1, takeover false, A's pid, no previous holder, no settle", h)
    check(time.time() - t0 < 2.5, f"a first start does not settle ({time.time() - t0:.2f} s < the 3 s settle)")
    check(state_of(stA) == ["ACTIVE", str(A.pid), "1"], "A's state names A, never the stale pid", state_of(stA))
    check(open(os.path.join(store, ".helix-single-writer.lock")).read() == f"{A.pid}\n",
          "the lock file still holds only 'pid\\n'")
    mkB = os.path.join(TMP, "g-b-ran")
    open(stB, "w").write(f"ACTIVE {live.pid} 4\n")      # a stale ACTIVE again, now while the lock is held by A
    B = spawn(guard_argv(store, f"touch {mkB}; {sleeper}", wait=1.0), guard_env(state=stB, settle=1.5),
              log=os.path.join(TMP, "g-b.log"))
    check(wait_until(lambda: state_of(stB) == ["STANDBY", str(B.pid)], 5), "B overwrites the stale ACTIVE with STANDBY <pid> "
          "before it holds the lock (A still holds it)",
          state_of(stB))
    time.sleep(3.3)
    check(B.poll() is None and not os.path.exists(mkB), "B still waits at 3x its 1 s --wait-seconds, command not "
          "run")
    blog = open(os.path.join(TMP, "g-b.log")).read()
    check(blog.count("standing by on") == 1 and "MODULE_STORE_HELD" not in blog,
          "B said once that it stands by, never MODULE_STORE_HELD", blog)
    p = subprocess.run([sys.executable, GUARD, "--probe", "--state", stB, "--", "false"], capture_output=True,
                       timeout=20)
    check(p.returncode == 0, "--probe of a live standby exits 0 without running the health command")
    p = subprocess.run([sys.executable, GUARD, "--probe", "--state", stA, "--", "sh", "-c", "exit 3"],
                       capture_output=True, timeout=20)
    check(p.returncode == 3, f"--probe of an active copy answers the health command's exit code ({p.returncode})")
    garbled = os.path.join(TMP, "g-garbled.state")
    open(garbled, "w").write("ACTIVE soon\n")
    check(subprocess.run([sys.executable, GUARD, "--probe", "--state", garbled, "--", "true"],
                         capture_output=True).returncode == 1, "--probe of a garbled state exits 1")
    check(subprocess.run([sys.executable, GUARD, "--probe", "--state", os.path.join(TMP, "none.state"), "--", "true"],
                         capture_output=True).returncode == 1, "--probe of a missing state exits 1")
    deadst = os.path.join(TMP, "g-dead.state")
    open(deadst, "w").write(f"STANDBY {live.pid}\n")
    check(subprocess.run([sys.executable, GUARD, "--probe", "--state", deadst, "--", "true"],
                         capture_output=True).returncode == 1, "--probe of a STANDBY whose pid is gone exits 1")

    print("-- 2d. the rule still holds: a single copy on the same store exits 75 after its wait")
    mkS = os.path.join(TMP, "g-s-ran")
    p = subprocess.run(guard_argv(store, f"touch {mkS}", wait=1.0), env=guard_env(mode=None), capture_output=True,
                       text=True, timeout=20)
    check(p.returncode == 75 and "MODULE_STORE_HELD" in p.stderr and not os.path.exists(mkS),
          f"exit 75 MODULE_STORE_HELD, not run (exit {p.returncode})", p.stderr)

    print("-- 2e. SIGTERM ends a standby; its command never ran")
    stC = os.path.join(TMP, "g-c.state")
    mkC = os.path.join(TMP, "g-c-ran")
    C = spawn(guard_argv(store, f"touch {mkC}"), guard_env(state=stC), log=os.path.join(TMP, "g-c.log"))
    wait_until(lambda: (state_of(stC) or [""])[0] == "STANDBY", 5)
    time.sleep(0.3)
    C.send_signal(signal.SIGTERM)
    rc = C.wait(timeout=10)
    check(rc != 0 and not os.path.exists(mkC) and len(history(store)) == 1,
          f"the standby ended (exit {rc}), command not run, history unchanged")

    print("-- 2f. A dies: B takes over, epoch 2, takeover true, the settle honoured")
    kill_group(A)
    A.wait(timeout=10)
    t_kill = time.time()
    check(wait_until(lambda: os.path.exists(mkB), 10), "B ran its command")
    h = history(store)
    check(len(h) == 2 and h[1]["epoch"] == 2 and h[1]["takeover"] is True and h[1]["pid"] == B.pid
          and h[1]["previousPid"] == A.pid and h[1]["waitedSeconds"] > 0 and h[1]["settleSeconds"] == 1.5,
          "history epoch 2: B's pid, takeover true, previous holder A, waited > 0, settle 1.5", h[1:])
    acq = datetime.fromisoformat(h[1]["acquiredAt"].replace("Z", "+00:00")).timestamp() if len(h) > 1 else 0
    ran = os.stat(mkB).st_mtime if os.path.exists(mkB) else 0
    check(ran >= acq + 1.5 - 0.05, f"the command ran at least the settle after acquiredAt ({ran - acq:.2f} s)")
    check(acq >= t_kill - 0.05, "B acquired only after A was gone")
    check(state_of(stB) == ["ACTIVE", str(B.pid), "2"], "B's state reads ACTIVE <pid> 2", state_of(stB))

    print("-- 2g. a torn last history line is skipped and flagged")
    with open(os.path.join(store, ".helix-single-writer.history"), "a") as fh:
        fh.write('{"contract":"helix.single-writer-history/1","epoch":3,"acq')
    stD = os.path.join(TMP, "g-d.state")
    D = spawn(guard_argv(store, sleeper), guard_env(state=stD, settle=0), log=os.path.join(TMP, "g-d.log"))
    wait_until(lambda: (state_of(stD) or [""])[0] == "STANDBY", 5)
    kill_group(B)
    B.wait(timeout=10)
    check(wait_until(lambda: (state_of(stD) or [""])[0] == "ACTIVE", 10), "D takes over")
    h = history(store)
    good = [x for x in h if "_torn" not in x]
    check(len(good) == 3 and good[-1]["epoch"] == 3 and good[-1].get("tornPrevious") is True
          and good[-1]["settleSeconds"] == 0.0 and len(h) == 4,
          "the torn line is skipped (epoch 3, not 4), the new line says tornPrevious and stands on its own line", h)
    kill_group(D)
    D.wait(timeout=10)

    print("-- 2g2. a last line that parses but has no newline is flagged torn and its epoch still counts")
    import importlib.util
    spec = importlib.util.spec_from_file_location("guard_under_test", GUARD)
    gm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gm)
    hp = os.path.join(TMP, "g-parseable-torn.history")
    with open(hp, "w") as fh:
        fh.write('{"contract":"helix.single-writer-history/1","epoch":6}\n'
                 '{"contract":"helix.single-writer-history/1","epoch":7}')
    ep, torn, _ = gm.last_epoch(hp)
    check(ep == 7 and torn is True, f"epoch 7 is kept (the next is 8, never 7 twice) and the line is torn ({ep}, {torn})")

    print("-- 2g3. a history that cannot be read or written exits 71 MODULE_STORE_HISTORY_UNWRITABLE, command not run")
    hs = os.path.join(TMP, "g-store-histdir")
    os.makedirs(os.path.join(hs, ".helix-single-writer.history"))      # a directory where the history file goes
    mk3 = os.path.join(TMP, "g-histdir-ran")
    p = subprocess.run(guard_argv(hs, f"touch {mk3}"), env=guard_env(state=os.path.join(TMP, "g-histdir.state")),
                       capture_output=True, text=True, timeout=30)
    check(p.returncode == 71 and "MODULE_STORE_HISTORY_UNWRITABLE" in p.stderr and "Traceback" not in p.stderr
          and not os.path.exists(mk3), f"exit 71 with one stable line, never a traceback, never runs ({p.returncode})",
          p.stderr)

    print("-- 2g4. a lock file that cannot be opened exits 71 MODULE_STORE_LOCK_FILE_UNWRITABLE, command not run")
    ls_ = os.path.join(TMP, "g-store-lockdir")
    os.makedirs(os.path.join(ls_, ".helix-single-writer.lock"))         # a directory where the lock file goes
    mk4 = os.path.join(TMP, "g-lockdir-ran")
    p = subprocess.run(guard_argv(ls_, f"touch {mk4}"), env=guard_env(state=os.path.join(TMP, "g-lockdir.state")),
                       capture_output=True, text=True, timeout=30)
    lines = [x for x in p.stderr.splitlines() if x.strip()]
    check(p.returncode == 71 and len(lines) == 1 and lines[0].startswith("MODULE_STORE_LOCK_FILE_UNWRITABLE")
          and ".helix-single-writer.lock" in lines[0] and "Traceback" not in p.stderr and not os.path.exists(mk4),
          f"exit 71 with one line naming the lock file and the error, never a traceback, never runs "
          f"({p.returncode})", p.stderr)

    print("-- 2h. a lock error that is not contention exits 71 at once in standby too")
    for code in (errno.ENOLCK, errno.EOPNOTSUPP, errno.EINVAL, errno.EIO):
        name = errno.errorcode[code]
        mk2 = os.path.join(TMP, f"g-ran-{name}")
        t0 = time.time()
        try:
            p = subprocess.run([sys.executable, "-c", PATCHED_LOCKF, str(code)] + guard_argv(
                os.path.join(TMP, f"g-store-{name}"), f"touch {mk2}", wait=5)[1:],
                env=guard_env(state=os.path.join(TMP, f"g-{name}.state")), capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired as e:
            p = subprocess.CompletedProcess(e.cmd, "TIMEOUT", "", (e.stderr or b"").decode("utf-8", "replace")
                                            if isinstance(e.stderr, bytes) else (e.stderr or ""))
        took = time.time() - t0
        check(p.returncode == 71 and "MODULE_STORE_LOCK_UNSUPPORTED" in p.stderr and f"errno {code}, {name}" in p.stderr
              and "standing by" not in p.stderr and took < 2.0 and not os.path.exists(mk2),
              f"{name}: exit 71 MODULE_STORE_LOCK_UNSUPPORTED at once, never stands by, never runs "
              f"(exit {p.returncode}, {took:.2f} s)", p.stderr)


# ===================================================================== the module drills (sections 3 to 6)

class LockSampler(threading.Thread):
    """Every 50 ms: how many POSIX WRITE locks /proc/locks holds on the lock file's inode, and by whom."""

    def __init__(self, lock_path):
        super().__init__(daemon=True)
        self.lock_path = lock_path
        self.max_writers = 0
        self.samples = 0
        self.offending = None
        self.holders = set()
        self.stop_flag = False

    def run(self):
        while not self.stop_flag:
            try:
                ino = os.stat(self.lock_path).st_ino
                n = 0
                fd = os.open("/proc/locks", os.O_RDONLY)
                try:
                    text = os.read(fd, 1 << 20).decode("ascii", "replace")   # one read: one snapshot
                finally:
                    os.close(fd)
                if True:
                    for ln in text.splitlines():
                        f = ln.split()
                        if len(f) >= 6 and "->" not in ln and f[1] == "POSIX" and f[3] == "WRITE" \
                                and f[5].split(":")[-1] == str(ino):
                            n += 1
                            self.holders.add(int(f[4]))
                if n > 1 and self.offending is None:
                    self.offending = [ln for ln in text.splitlines() if ln.split()[5:6] and
                                      ln.split()[5].split(":")[-1] == str(ino)]
                self.max_writers = max(self.max_writers, n)
                self.samples += 1
            except OSError:
                pass
            time.sleep(0.05)


def requirements_importable(req_file):
    """The module's requirement lines, imported in this interpreter; returns the missing names."""
    missing = []
    try:
        lines = open(req_file).read().splitlines()
    except OSError:
        return ["(requirements file unreadable)"]
    for ln in lines:
        ln = ln.split("#", 1)[0].strip()
        if not ln or ln.startswith("-"):
            continue
        name = re.split(r"[<>=!~\[; ]", ln, 1)[0].replace("-", "_").lower()
        try:
            __import__(name)
        except ImportError:
            missing.append(name)
    return missing


def image_argv(dfile, store, extra_rewrites=()):
    """The image's own CMD with exactly its head and --store rewritten (each asserted to occur exactly once)."""
    _, _, cmd = L._module_cmd(L.Tree(ROOT), dfile)
    ok = isinstance(cmd, list) and cmd[:2] == ["python", "/opt/helix/module_single_writer.py"]
    ok = ok and cmd.count("/data") == 1 and cmd[cmd.index("--store") + 1] == "/data"
    script_ok = True
    out = [sys.executable, GUARD] + cmd[2:]
    out[out.index("--store") + 1] = store
    for old, new in extra_rewrites:
        script_ok = script_ok and out[-1].count(old) == 1
        out[-1] = out[-1].replace(old, new)
    return out, ok and script_ok, cmd


def dockerfile_env(dfile):
    """The ENV lines of a module Dockerfile, as a dict."""
    text = open(os.path.join(ROOT, "docker", dfile)).read().replace("\\\n", " ")
    env = {}
    for m in re.finditer(r"^ENV\s+(.+)$", text, re.M):
        for k, v in re.findall(r'(\w+)=("[^"]*"|\S+)', m.group(1)):
            env[k] = v.strip('"')
    return env


class Copy:
    def __init__(self, label, argv, env, cwd, state):
        self.label, self.state, self.log = label, state, os.path.join(TMP, f"{label}.log")
        self.p = spawn(argv, env, cwd=cwd, log=self.log)
        self.pid = self.p.pid

    def st(self):
        return state_of(self.state)

    def logtext(self):
        try:
            return open(self.log, encoding="utf-8", errors="replace").read()
        except OSError:
            return ""


def module_drill(name, dfile, cwd, path_dirs, base_env, per_copy_env, health_path, health_json, write, list_ids,
                 count_rows, db_files, extra_rewrites=(), java=None, bind_check=None, seed_checks=None):
    """Sections a to i of the drill on one module. Returns the copies for the caller's clean-up."""
    store = os.path.join(TMP, f"{name}-store")
    os.makedirs(store)
    argv, rewrite_ok, cmd = image_argv(dfile, store, extra_rewrites)
    check(rewrite_ok, f"{name}: the image's CMD is read through the lint and only its head, --store"
          f"{' and the bind address' if extra_rewrites else ''} are rewritten, each exactly once")
    bindir = os.path.join(TMP, f"{name}-bin")
    os.makedirs(bindir)
    os.symlink(sys.executable, os.path.join(bindir, "python"))
    path = os.pathsep.join([bindir] if not path_dirs else path_dirs) + os.pathsep + os.environ.get("PATH", "")
    ports = {}

    def env_for(label):
        port = free_port()
        ports[label] = port
        e = {k: v for k, v in os.environ.items() if not k.startswith("HELIX_SINGLE_WRITER")}
        e.update(base_env)
        e.update(per_copy_env(label, port, store))
        e["PATH"] = path
        e["HELIX_SINGLE_WRITER_MODE"] = "standby"
        e["HELIX_SINGLE_WRITER_SETTLE_SECONDS"] = "2"
        e["HELIX_SINGLE_WRITER_STATE"] = os.path.join(TMP, f"{name}-{label}.state")
        return e

    print(f"-- {name} a. A starts first, B stands by, the front selects A")
    A = Copy(f"{name}-A", argv, env_for("A"), cwd, os.path.join(TMP, f"{name}-A.state"))
    check(wait_until(lambda: (A.st() or [""])[0] == "ACTIVE", 30), f"{name}: A is ACTIVE", A.logtext()[-800:])
    B = Copy(f"{name}-B", argv, env_for("B"), cwd, os.path.join(TMP, f"{name}-B.state"))
    sampler = LockSampler(os.path.join(store, ".helix-single-writer.lock"))
    sampler.start()
    check(all(p not in RESERVED for p in ports.values()), f"{name}: every copy's port is outside the reserved ranges "
          f"({sorted(ports.values())})")
    fr = FrontProc(name, [f"http://127.0.0.1:{ports['A']}", f"http://127.0.0.1:{ports['B']}"],
                   ["--interval", "0.5", "--rise", "2", "--fall", "2"], health_path=health_path,
                   health_json=health_json, health_host="localhost")
    check(fr.port not in RESERVED, f"{name}: the front's port {fr.port} is outside the reserved ranges")
    check(fr.wait_state("SERVING", 240, f"http://127.0.0.1:{ports['A']}"), f"{name}: the front selects A",
          (fr.st(), A.logtext()[-800:]))
    h = history(store)
    check(len(h) == 1 and h[0]["epoch"] == 1 and h[0]["takeover"] is False and h[0]["pid"] == A.pid,
          f"{name}: history epoch 1, takeover false, A's pid", h)
    check(B.st() == ["STANDBY", str(B.pid)], f"{name}: B is STANDBY", B.st())

    def refused(port):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return False
        except OSError:
            return True
    check(refused(ports["B"]), f"{name}: B's port refuses connections (a standby does not listen)")
    if bind_check:
        bind_check(ports["A"])
    if seed_checks:
        seed_checks("before", A, B, store)
    if java:
        java("before", fr)

    print(f"-- {name} b. twenty acknowledged writes through the front")
    acked = []
    for i in range(20):
        s, ident, _ = write(fr.port, f"b{i}")
        if ok2xx(s) and ident:
            acked.append(ident)
    check(len(acked) == 20, f"{name}: twenty writes acknowledged ({len(acked)})")
    rows_before = count_rows(store)

    print(f"-- {name} c. A's whole process group is killed mid-write")
    # Each answer is (status, id, answered at, message, tag, SENT at). The send time is stamped BEFORE write(): an
    # answer copy A gave just before the kill can come back (and be stamped) after it, so "after the kill" is
    # judged on the send time (MH-3).
    answers = []
    stop = threading.Event()
    held, killed = threading.Event(), threading.Event()

    def writer():
        i = 0
        while not stop.is_set():
            t_sent = time.time()
            try:
                s, ident, msg = write(fr.port, f"c{i}")
            except OSError as e:
                s, ident, msg = f"conn:{type(e).__name__}", None, None
            if PLANT_HOLD_ANSWER_ACROSS_KILL and i >= 10 and ok2xx(s) and not held.is_set():
                held.set()
                killed.wait(30)
            answers.append((s, ident, time.time(), msg, f"c{i}", t_sent))
            i += 1
            time.sleep(0.02)
    wt = threading.Thread(target=writer, daemon=True)
    wt.start()
    check(wait_until(lambda: len(answers) >= 10, 30), f"{name}: the writer is running before the kill ({len(answers)})")
    if PLANT_HOLD_ANSWER_ACROSS_KILL:
        print(f"  ..    PLANT: an answer of A is held across the kill ({held.wait(30)})")
    t_kill = time.time()
    kill_group(A.p)
    killed.set()
    A.p.wait(timeout=20)
    gone_at = wait_until(lambda: time.time() if group_gone(A.pid) else None, 10, 0.01)
    check(gone_at is not None, f"{name}: A's process group is empty after the kill")
    if java:
        java("gap", fr)
    first_ok = wait_until(lambda: next((r[2] for r in answers if r[5] > t_kill and ok2xx(r[0])), None),
                          WRITE_TIMEOUT + 30, 0.1)
    time.sleep(1.0)
    stop.set()
    wt.join(30)
    bad = [s for s, *_ in answers if not (ok2xx(s) or s in (502, 503, 504) or str(s).startswith("conn:"))]
    check(not bad, f"{name}: every answer was a 2xx or 502 / 503 / 504 / a connection error ({sorted(set(map(str, bad)))})")
    acked_c = [ident for s, ident, *_ in answers if ok2xx(s) and ident]
    acked += acked_c

    print(f"-- {name} d. B takes over")
    h = history(store)
    check(len(h) == 2 and h[1]["epoch"] == 2 and h[1]["pid"] == B.pid and h[1]["takeover"] is True
          and h[1]["waitedSeconds"] > 0 and h[1]["previousPid"] == A.pid and h[1]["settleSeconds"] == 2.0,
          f"{name}: history epoch 2, B's pid, takeover, waited > 0, previous holder A, settle 2", h[1:])
    acq = datetime.fromisoformat(h[1]["acquiredAt"].replace("Z", "+00:00")).timestamp() if len(h) > 1 else 0
    check(gone_at is not None and gone_at <= acq + 0.05, f"{name}: A's group was gone before B's acquiredAt "
          f"({(acq - (gone_at or 0)):.3f} s before)")
    check(B.st() == ["ACTIVE", str(B.pid), "2"], f"{name}: B's state reads ACTIVE", B.st())
    check(first_ok is not None and fr.st().get("selected") == f"http://127.0.0.1:{ports['B']}",
          f"{name}: the first 2xx after the kill came through the front from B")
    if first_ok:
        print(f"  ..    observed: kill to first acknowledged write {first_ok - t_kill:.1f} s (an observation, "
              "not a target)")
        check(first_ok - t_kill < TAKEOVER_BOUND, f"{name}: bounded at {TAKEOVER_BOUND:g} s (the writes' client "
              f"timeout is {WRITE_TIMEOUT:g} s, so a write held past the bound fails it before the client gives up)")
    around = [r for r in answers if r[5] <= t_kill < r[2]]
    for r in around:
        print(f"  ..    observed: the write in flight at the kill ({r[4]}) was answered {r[0]} "
              f"{r[2] - t_kill:.1f} s after the kill ({(r[3] or '')[:120]})")
    if first_ok and acq:
        check(first_ok >= acq + 2.0 - 0.05, f"{name}: no write was acknowledged before the settle ended")
    check("MODULE_FRONT_TWO_SERVING" not in fr.stderr(), f"{name}: the front never logged MODULE_FRONT_TWO_SERVING")
    check(no_traceback(fr.stderr()), f"{name}: the front's stderr holds no traceback and no request report",
          fr.stderr()[-600:])
    if java:
        java("after", fr)

    print(f"-- {name} e. same address, same store")
    ids = list_ids(fr.port)
    missing = [i for i in acked if i not in (ids or [])]
    check(ids is not None and not missing, f"{name}: through the same front port {fr.port} every acknowledged id "
          f"is listed ({len(acked)} acknowledged, {len(missing)} missing)", missing[:5])
    if seed_checks:
        seed_checks("after", A, B, store)
    # In doubt is only what may have been applied, by the refusal's own words: a 502 / 504 that says the request
    # "may or may not have been applied" (sent, then lost or unanswered), or the client's connection lost after it
    # was made. A refused or timed-out connect ("not sent" / "nothing was sent") and every 503 never reached an
    # instance. So the rows added since the count before the kill are at least the acknowledged writes and at most
    # those plus the answers in doubt: a re-seed, a duplicated store or a write applied twice would add more.
    in_doubt = sum(1 for st, _, _, msg, *_ in answers
                   if (st in (502, 504) and "may or may not have been applied" in (msg or ""))
                   or (str(st).startswith("conn:") and st != "conn:ConnectionRefusedError"))
    not_sent = sum(1 for st, _, _, msg, *_ in answers if st in (502, 504) and "may or may not" not in (msg or ""))
    added = count_rows(store) - rows_before
    extras = added - len(acked_c)
    print(f"  ..    observed: {len(acked_c)} acknowledged during the kill, {in_doubt} in doubt, {not_sent} refused "
          f"before sending, {added} rows added, {extras} extras")
    check(0 <= extras <= in_doubt,
          f"{name}: rows added since before the kill lie between the acknowledged writes and those plus the answers "
          f"in doubt (0 <= extras {extras} <= {in_doubt}): no re-seed, nothing lost, nothing applied twice")

    print(f"-- {name} g. the rule still holds during HA")
    C = Copy(f"{name}-C", argv, env_for("C"), cwd, os.path.join(TMP, f"{name}-C.state"))
    check(wait_until(lambda: C.st() == ["STANDBY", str(C.pid)], 10), f"{name}: a third copy C stands by")
    mk = os.path.join(TMP, f"{name}-single-ran")
    p = subprocess.run(guard_argv(store, f"touch {mk}", wait=1.0), env=guard_env(mode=None), capture_output=True,
                       text=True, timeout=30)
    check(p.returncode == 75 and not os.path.exists(mk), f"{name}: a single copy on the store exits 75 "
          f"(exit {p.returncode})", p.stderr)
    fr2_backends = [f"http://127.0.0.1:{ports['B']}", f"http://127.0.0.1:{ports['C']}"]

    print(f"-- {name} h. a hung active: deselected, and no takeover without the lock")
    # The pair is now B (active) and C (standby): the front is restarted over exactly those two, on the SAME port,
    # so the callers' address never changes.
    same_port = fr.port
    fr.stop()
    fr = FrontProc(f"{name}-bc", fr2_backends, ["--interval", "0.5", "--rise", "2", "--fall", "2"],
                   health_path=health_path, health_json=health_json, health_host="localhost", port=same_port)
    check(fr.port == same_port, f"{name}: the front keeps the callers' address ({fr.port})")
    check(fr.wait_state("SERVING", 30, fr2_backends[0]), f"{name}: the front over B and C selects B")
    os.killpg(B.pid, signal.SIGSTOP)
    try:
        check(fr.wait_state("NONE", 30), f"{name}: B stopped (SIGSTOP) is deselected after `fall`", fr.st())
        s, doc, _, _ = http_call(fr.port, "GET", health_path)
        check(s == 503 and (doc or {}).get("code") == "MODULE_UNAVAILABLE", f"{name}: the front answers 503 "
              f"MODULE_UNAVAILABLE ({s})")
        if java:
            java("hung", fr)
        time.sleep(3)
        check(C.st() == ["STANDBY", str(C.pid)] and len(history(store)) == 2,
              f"{name}: C stays STANDBY and the history is unchanged (the hung active still holds the lock)")
    finally:
        os.killpg(B.pid, signal.SIGCONT)
    check(fr.wait_state("SERVING", 30, fr2_backends[0]), f"{name}: SIGCONT: the front serves B again")
    if java:
        java("resumed", fr)
    ids = list_ids(fr.port)
    check(ids is not None and all(i in ids for i in acked), f"{name}: nothing acknowledged was lost")

    print(f"-- {name} i. a graceful handover: SIGTERM to B")
    os.kill(B.pid, signal.SIGTERM)
    try:
        B.p.wait(timeout=60)
    except subprocess.TimeoutExpired:
        pass
    check(B.p.poll() is not None, f"{name}: B exited on SIGTERM ({B.p.poll()})")
    check(wait_until(lambda: (C.st() or [""])[0] == "ACTIVE", 60), f"{name}: C takes over")
    h = history(store)
    check(len(h) == 3 and h[2]["epoch"] == 3 and h[2]["pid"] == C.pid and h[2]["takeover"] is True,
          f"{name}: history epoch 3, C's pid, takeover", h[2:])
    check(fr.wait_state("SERVING", 120, fr2_backends[1]), f"{name}: the front serves C", fr.st())
    s, ident, _ = write(fr.port, "i0")
    check(ok2xx(s) and ident, f"{name}: a write through the front is acknowledged by C ({s})")
    if ident:
        acked.append(ident)
    ids = list_ids(fr.port)
    check(ids is not None and all(i in ids for i in acked), f"{name}: every acknowledged write is still present")
    check("MODULE_FRONT_TWO_SERVING" not in fr.stderr(), f"{name}: no MODULE_FRONT_TWO_SERVING in the handover")
    check(no_traceback(fr.stderr()), f"{name}: no traceback and no request report on the front's stderr in the handover",
          fr.stderr()[-600:])

    print(f"-- {name} f. no double writer, and the store is intact")
    fr.stop()
    for c in (A, B, C):
        kill_group(c.p)
        try:
            c.p.wait(timeout=20)
        except subprocess.TimeoutExpired:
            pass
    sampler.stop_flag = True
    sampler.join(5)
    check(sampler.samples > 100 and sampler.max_writers == 1 and {A.pid, B.pid, C.pid} >= sampler.holders
          and len(sampler.holders) == 3, f"{name}: at most ONE POSIX write lock on the lock file at every one of "
          f"{sampler.samples} samples, held in turn by A, B and C ({sampler.max_writers}, {sorted(sampler.holders)})",
          sampler.offending)
    for dbf in db_files(store):
        con = sqlite3.connect(f"file:{dbf}?mode=ro", uri=True)
        try:
            ic = con.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            con.close()
        check(ic == "ok", f"{name}: PRAGMA integrity_check of {os.path.basename(dbf)} is ok ({ic})")
    return acked


def autoscoring_drill(java_hook):
    print("== 3. Auto-scoring: active / passive on one store, the image's own CMD")
    cwd = os.path.join(ROOT, "modules", "autoscoring")
    missing = requirements_importable(os.path.join(cwd, "requirements.txt"))
    check(not missing, f"Auto-scoring's requirements import in {sys.executable} (none missing)", missing)
    base = dockerfile_env("Dockerfile.autoscoring")
    check(base.get("AUTOSCORING_LLM") == "fixture" and base.get("CPS_EMBEDDED") == "1",
          "the image's ENV is read from docker/Dockerfile.autoscoring", base)

    def per_copy(label, port, store):
        return {"AUTOSCORING_HOST": "127.0.0.1", "AUTOSCORING_PORT": str(port),
                "AUTOSCORING_DB": os.path.join(store, "workbench.db"),
                "AUTOSCORING_LOG": os.path.join(TMP, f"autoscoring-{label}.module.log")}
    hdrs = {"X-Actor": "drill.failover", "X-CPS-Roles": "analyst"}

    def write(port, tag):
        s, doc, _, _ = http_call(port, "POST", "/api/cases",
                                 {"borrower_name": f"Failover drill borrower {tag}", "model_code": "CORP_V1",
                                  "assessment_date": "2026-04-30"}, hdrs, timeout=WRITE_TIMEOUT)
        return (s, ((doc or {}).get("case") or {}).get("id") if s == 200 else None,
                None if ok2xx(s) else (doc or {}).get("message"))

    def list_ids(port):
        s, doc, _, _ = http_call(port, "GET", "/api/cases", headers=hdrs, timeout=60)
        return [c["id"] for c in (doc or {}).get("cases", [])] if s == 200 else None

    def count_rows(store):
        con = sqlite3.connect(f"file:{os.path.join(store, 'workbench.db')}?mode=ro", uri=True)
        try:
            return con.execute("SELECT COUNT(*) FROM rating_case").fetchone()[0]
        finally:
            con.close()

    def seed_checks(phase, A, B, store):
        mlog = lambda lab: open(os.path.join(TMP, f"autoscoring-{lab}.module.log"), errors="replace").read() \
            if os.path.exists(os.path.join(TMP, f"autoscoring-{lab}.module.log")) else ""
        if phase == "before":
            check("seeded case" in mlog("A"), "Auto-scoring: A seeded the empty store (its log says 'seeded case')")
            try:
                cl = open(f"/proc/{A.pid}/cmdline", "rb").read().split(b"\0")
            except OSError:
                cl = []
            check(b"--seed" in cl and b"--cps-embedded" in cl, "Auto-scoring: A's command line carries --seed and "
                  "--cps-embedded (the image's CMD ran)")
        else:
            try:
                cl = open(f"/proc/{B.pid}/cmdline", "rb").read().split(b"\0")
            except OSError:
                cl = []
            check(cl and b"--seed" not in cl and b"--cps-embedded" in cl,
                  "Auto-scoring: B's command line carries no --seed (it found A's database)", cl)
            check("seeded case" not in mlog("B"), "Auto-scoring: B's log has no 'seeded case' line")

    return module_drill("autoscoring", "Dockerfile.autoscoring", cwd, None, base, per_copy, "/api/health",
                        ("status=ok",), write, list_ids, count_rows,
                        lambda store: [os.path.join(store, "workbench.db")], java=java_hook, seed_checks=seed_checks)


class JavaProbe:
    """Section 4: a private config-service and risk-service whose AUTOSCORING_SERVICE_URL is the front."""

    def __init__(self):
        self.stack = None
        self.error = None
        self.front_port = None
        self.seen = {}

    def boot(self, front_port):
        from _ai_safety_harness import Stack  # noqa: E402 - wrapped, never edited
        url = f"http://127.0.0.1:{front_port}"
        env = {"AUTOSCORING_SERVICE_URL": url}
        self.stack = Stack(["risk"], {}, "module-failover", per_service_env={"config": env, "risk": env})
        self.stack.start()

    def status(self):
        s, doc, _, _ = http_call(self.stack.ports["risk"], "GET", "/api/risk/autoscoring/status", timeout=30)
        return s, doc or {}

    def __call__(self, phase, fr):
        if self.stack is None:
            return
        if phase in ("before", "after", "resumed"):
            ok = wait_until(lambda: self.status()[1].get("primaryPath") == "AUTOSCORING", 30, 0.5)
            s, doc = self.status()
            check(ok and s == 200 and doc.get("available") is True and doc.get("module") == "autoscoring",
                  f"Java: risk reads Auto-scoring through the front as AUTOSCORING, available ({phase})", doc)
        elif phase == "gap":
            def in_gap():
                if fr.st().get("state") != "NONE":
                    return None
                s, doc = self.status()
                return (s, doc) if doc.get("primaryPath") == "BUILT_IN_FALLBACK" else None
            got = wait_until(in_gap, 20, 0.1)
            if got:
                self.seen["gap"] = got
        elif phase == "hung":
            s, doc = wait_until(lambda: (lambda r: r if r[1].get("primaryPath") == "BUILT_IN_FALLBACK" else None)(
                self.status()), 30, 0.5) or self.status()
            check(s == 200 and doc.get("primaryPath") == "BUILT_IN_FALLBACK" and doc.get("available") is False
                  and str(doc.get("message", "")).startswith("Auto-scoring is not reachable."),
                  "Java: while the front serves no copy, risk answers 200 BUILT_IN_FALLBACK, available false, "
                  "'Auto-scoring is not reachable.' (never a 5xx)", (s, doc))
            if "gap" in self.seen:
                print("  ..    observed: the fallback was also read inside the kill's own gap")
            else:
                print("  ..    observed: the takeover closed the kill's gap before a poll landed in it; the hung "
                      "active held the gap open instead")

    def stop(self):
        if self.stack:
            self.stack.stop()


def section_static_single():
    print("== 5. AWS, Kubernetes and the images stay single")
    hits = []
    for rel in ["docker/Dockerfile.autoscoring", "docker/Dockerfile.finextract", "docker/Dockerfile.aicam"]:
        if "HELIX_SINGLE_WRITER_MODE" in open(os.path.join(ROOT, rel)).read():
            hits.append(rel)
    for top in ("deploy/aws", "deploy/k8s"):
        d = os.path.join(ROOT, top)
        if not os.path.isdir(d):
            print(f"  ..    {top} is not in this tree (stated, not a failure)")
            continue
        for dp, _, files in os.walk(d):
            for fn in files:
                try:
                    if "HELIX_SINGLE_WRITER_MODE" in open(os.path.join(dp, fn), errors="replace").read():
                        hits.append(os.path.relpath(os.path.join(dp, fn), ROOT))
                except OSError:
                    pass
    check(not hits, "no module Dockerfile and no file under deploy/aws or deploy/k8s names HELIX_SINGLE_WRITER_MODE",
          hits)
    golden = read_json(CMD_GOLDEN) or {}
    t = L.Tree(ROOT)
    for k, dfile in L.MODULE_DOCKERFILES.items():
        probs = L.guard_problems(t, dfile)
        _, _, cmd = L._module_cmd(t, dfile)
        check(not probs and cmd and cmd[7:] == (golden.get("commands") or {}).get(dfile),
              f"{k}: the CMD starts under the guard and equals the F5 golden", probs)


# ===================================================================== FinExtract (section 6, Tier 2)

def finextract_drill():
    print("== 6. FinExtract: the same takeover on its image's CMD, loopback only")
    cwd = os.path.join(ROOT, "modules", "finextract")
    venv_bin = os.path.join(cwd, ".venv", "bin")
    if not check(os.path.exists(os.path.join(venv_bin, "python")),
                 "FinExtract's virtual environment exists (modules/finextract/cps-run.sh start builds it)"):
        return
    base = dockerfile_env("Dockerfile.finextract")
    check(base.get("HF_HUB_OFFLINE") == "1" and base.get("TRANSFORMERS_OFFLINE") == "1",
          "the image's ENV keeps the model hubs offline", base)

    def per_copy(label, port, store):
        return {"CPS_FINEXTRACT_PORT": str(port), "FINEX_DATABASE_URL": f"sqlite:///{store}/finextract.db",
                "FINEX_OBJECT_STORE_ROOT": os.path.join(store, "object_store"), "CPS_EMBEDDED": "1"}

    def bind_check(port):
        hexport = f"{port:04X}"
        rows = []
        for f in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for ln in open(f).read().splitlines()[1:]:
                    p = ln.split()
                    if p[1].endswith(":" + hexport) and p[3] == "0A":
                        rows.append(p[1])
            except OSError:
                pass
        check(rows and all(r.startswith("0100007F:") for r in rows),
              f"FinExtract: the copy listens on 127.0.0.1 only ({rows})")

    hdrs = {"X-Actor": "drill.failover"}

    def write(port, tag):
        return finextract_write(port, tag, hdrs)

    def list_ids(port):
        return finextract_list(port, hdrs)

    def count_rows(store):
        return finextract_count(store)

    return module_drill("finextract", "Dockerfile.finextract", cwd, [venv_bin], base, per_copy, "/health",
                        ("module=finextract",), write, list_ids, count_rows,
                        lambda store: [os.path.join(store, "finextract.db")],
                        extra_rewrites=(("--host 0.0.0.0", "--host 127.0.0.1"),), bind_check=bind_check)


# FinExtract's cheapest write is the one e2e_finextract_adoption makes through origination's client: the statement
# upload, POST /api/v1/documents (multipart, X-Actor). The same fixture PDF with a unique trailing comment per write,
# so the module's content-hash de-duplication never answers a write with an earlier document.
FINEX_PDF = os.path.join(ROOT, "docs", "demo-case", "documents", "01_Audited_Financial_Statements_FY2025.pdf")


def finextract_write(port, tag, hdrs):
    pdf = open(FINEX_PDF, "rb").read() + f"\n%failover-drill {tag} {time.time_ns()}\n".encode()
    b = "drillboundary" + hashlib.sha256(pdf).hexdigest()[:16]
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"drill-{tag}.pdf\"\r\n"
            "Content-Type: application/pdf\r\n\r\n").encode() + pdf + f"\r\n--{b}--\r\n".encode()
    h = dict(hdrs)
    h["Content-Type"] = f"multipart/form-data; boundary={b}"
    s, doc, _, _ = http_call(port, "POST", "/api/v1/documents", body, h, timeout=WRITE_TIMEOUT)
    ident = (doc or {}).get("id") if ok2xx(s) else None
    if ident and (doc or {}).get("duplicate_of"):
        ident = None          # never count a de-duplicated answer as a new write
    return s, ident, None if ok2xx(s) else (doc or {}).get("message")


def finextract_list(port, hdrs):
    s, doc, _, _ = http_call(port, "GET", "/api/v1/documents", headers=hdrs, timeout=60)
    return [d["id"] for d in (doc or {}).get("documents", [])] if s == 200 else None


def finextract_count(store):
    con = sqlite3.connect(f"file:{os.path.join(store, 'finextract.db')}?mode=ro", uri=True)
    try:
        return con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    finally:
        con.close()


# ===================================================================== the compose override (section 7, Tier 2)

COMPOSE_MODULES = {"finextract": ("Dockerfile.finextract", 8091), "aicam": ("Dockerfile.aicam", 8092),
                   "autoscoring": ("Dockerfile.autoscoring", 8093)}


class _Tagged:
    def __init__(self, tag, value):
        self.tag, self.value = tag, value


def _yaml_load(path):
    import yaml

    class Loader(yaml.SafeLoader):
        pass
    for tag in ("!reset", "!override"):
        Loader.add_constructor(tag, lambda ld, node, tag=tag: _Tagged(
            tag, ld.construct_mapping(node, deep=True) if isinstance(node, yaml.MappingNode)
            else ld.construct_sequence(node, deep=True) if isinstance(node, yaml.SequenceNode)
            else ld.construct_scalar(node)))
    with open(path, encoding="utf-8") as fh:
        return yaml.load(fh, Loader=Loader)


def _norm_service(svc):
    """The parts of a service the rules read, in one shape (compose's JSON or the PyYAML merge)."""
    nets = svc.get("networks")
    nets = set(nets) if isinstance(nets, (list, dict)) else {"default"}
    vols = []
    for v in svc.get("volumes") or []:
        if isinstance(v, dict):
            vols.append((v.get("source"), v.get("target")))
        else:
            src, _, tgt = str(v).partition(":")
            vols.append((src, tgt.split(":")[0]))
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict(e.partition("=")[::2] for e in env)
    build = svc.get("build") or {}
    return {"networks": nets, "volumes": vols, "env": {k: str(v) for k, v in env.items()},
            "ports": svc.get("ports") or [], "image": svc.get("image"), "command": svc.get("command"),
            "security_opt": svc.get("security_opt") or [], "restart": svc.get("restart"), "init": svc.get("init"),
            "healthcheck": svc.get("healthcheck") or {}, "dockerfile": build.get("dockerfile") if isinstance(
                build, dict) else None, "network_mode": svc.get("network_mode")}


def _merge_static(base, over):
    """A PyYAML merge sufficient for the override: a tagged key replaces, an untagged mapping merges, anything else
    replaces (the override tags every key it changes on a base service)."""
    out = json.loads(json.dumps(base, default=str))
    for name, svc in (over.get("services") or {}).items():
        tgt = out.setdefault("services", {}).setdefault(name, {})
        for k, v in svc.items():
            if isinstance(v, _Tagged):
                tgt[k] = v.value
            elif isinstance(v, dict) and isinstance(tgt.get(k), dict):
                tgt[k].update(v)
            else:
                tgt[k] = v
    return out


def compose_models(override_path):
    """(base, merged, how): docker compose config when the CLI is present, else PyYAML with the same rules."""
    base_path = os.path.join(ROOT, "docker-compose.yml")
    if shutil.which("docker"):
        def cfg(*files):
            argv = ["docker", "compose"]
            for f in files:
                argv += ["-f", f]
            p = subprocess.run(argv + ["--project-directory", ROOT, "config", "--format", "json"],
                               capture_output=True, text=True, timeout=120, cwd=ROOT,
                               env={**os.environ, "COMPOSE_PROJECT_NAME": "helix-ha-check"})
            return json.loads(p.stdout) if p.returncode == 0 else None, p
        b, pb = cfg(base_path)
        m, pm = cfg(base_path, override_path)
        if b is not None and m is not None:
            return b, m, "docker compose config"
        if b is not None and m is None:
            return b, None, f"docker compose config refused the override: {pm.stderr.strip()[:300]}"
    import yaml
    b = yaml.safe_load(open(base_path))
    return b, _merge_static(b, _yaml_load(override_path)), "PyYAML (no docker CLI)"


def compose_problems(base, merged):
    out = []
    if merged is None:
        return ["the override does not resolve"]
    bs, ms = base["services"], merged["services"]
    golden = {}
    for m, (dfile, port) in COMPOSE_MODULES.items():
        net = f"{m}-net"
        text = open(os.path.join(ROOT, "docker", dfile)).read().replace("\\\n", " ")
        hm = re.search(r"^HEALTHCHECK\s+.*?\s+CMD\s+(\[.*\])\s*$", text, re.M)
        image_health = json.loads(hm.group(1)) if hm else None
        volume = (re.findall(r"^VOLUME\s+(\S+)", text, re.M) or [None])[0]
        front, copies = ms.get(m), [ms.get(f"{m}-a"), ms.get(f"{m}-b")]
        if front is None or None in copies:
            out.append(f"{m}: the front {m} and the copies {m}-a / {m}-b must all exist")
            continue
        f = _norm_service(front)
        if f["dockerfile"] != "docker/Dockerfile.module-front":
            out.append(f"{m}: the front must build docker/Dockerfile.module-front ({f['dockerfile']})")
        if f["volumes"]:
            out.append(f"{m}: the front mounts {f['volumes']}; it must mount no volume (the store is the copies')")
        if f["env"]:
            out.append(f"{m}: the front carries the module's environment {sorted(f['env'])}; it must carry none")
        cmd = f["command"] or []
        backends = [cmd[i + 1] for i, a in enumerate(cmd[:-1]) if a == "--backend"]
        if backends != [f"http://{m}-a:{port}", f"http://{m}-b:{port}"]:
            out.append(f"{m}: the front's backends must be exactly the two copies on {net} ({backends})")
        if f"0.0.0.0:{port}" not in cmd:
            out.append(f"{m}: the front must listen on the callers' port {port}")
        hh = [cmd[i + 1] for i, a in enumerate(cmd[:-1]) if a == "--health-host"]
        if hh != [m]:
            out.append(f"{m}: the front's --health-host must be the callers' name {m}, never a copy's ({hh})")
        if f["restart"] != "unless-stopped" or f["init"] is not True:
            out.append(f"{m}: the front holds the callers' address, so it restarts (unless-stopped) and runs under an "
                       f"init ({f['restart']}, init {f['init']})")
        for label, s in [(m, f)] + [(f"{m}-{c}", _norm_service(x)) for c, x in zip("ab", copies)]:
            if s["ports"]:
                out.append(f"{label}: publishes {s['ports']}; no module service publishes a port")
            if s["networks"] != {net} or s["network_mode"]:
                out.append(f"{label}: must be on {net} only ({sorted(s['networks'])})")
            if "no-new-privileges:true" not in s["security_opt"]:
                out.append(f"{label}: must carry no-new-privileges")
            if s["image"] and "@sha256:" not in str(s["image"]):
                out.append(f"{label}: an image without a digest ({s['image']})")
        bm = _norm_service(bs[m])
        for c, x in zip("ab", copies):
            s = _norm_service(x)
            label = f"{m}-{c}"
            if s["dockerfile"] != f"docker/{dfile}":
                out.append(f"{label}: must build the module's own docker/{dfile} ({s['dockerfile']})")
            if s["volumes"] != [(f"{m}-data", volume)]:
                out.append(f"{label}: must mount exactly {m}-data at the image's VOLUME {volume} ({s['volumes']})")
            want_env = dict(bm["env"], HELIX_SINGLE_WRITER_MODE="standby")
            if any(s["env"].get(k) != v for k, v in want_env.items()):
                out.append(f"{label}: the base service's environment plus HELIX_SINGLE_WRITER_MODE=standby is "
                           "required, unchanged")
            if s["command"] or x.get("entrypoint"):
                out.append(f"{label}: must not override the image's command (the guard runs first)")
            if s["restart"] != "unless-stopped":
                out.append(f"{label}: restart must be unless-stopped (a killed active returns as the standby)")
            test = s["healthcheck"].get("test")
            if test != ["CMD", "python", "/opt/helix/module_single_writer.py", "--probe", "--"] + (image_health or []):
                out.append(f"{label}: the health check must be the image's own HEALTHCHECK wrapped in the guard's "
                           "--probe, verbatim")
        base_members = {n for n, x in bs.items() if net in _norm_service(x)["networks"]}
        members = {n for n, x in ms.items() if net in _norm_service(x)["networks"]}
        want = base_members | {f"{m}-a", f"{m}-b"}
        if members != want:
            out.append(f"{m}: {net}'s members must be the front, the two copies and the base file's callers "
                       f"({sorted(members)} != {sorted(want)})")
        golden[m] = sorted(base_members - {m})
    for n, x in bs.items():
        for k, v in (_norm_service(x)["env"]).items():
            if k.endswith("_SERVICE_URL") and _norm_service(ms.get(n, {}))["env"].get(k) != v:
                out.append(f"{n}: the callers' {k} must be unchanged ({v})")
    return out


def section_compose():
    print("== 7. the compose override docker-compose.module-ha.yml (static)")
    if not check(os.path.exists(OVERRIDE), "docker-compose.module-ha.yml exists"):
        return
    base, merged, how = compose_models(OVERRIDE)
    print(f"  ..    read with {how}")
    probs = compose_problems(base, merged)
    check(not probs, "the override: front on the callers' name with no store, two standby copies on the store, no "
          "published port, the module networks' members unchanged but for the copies, no-new-privileges, the "
          "callers' URLs unchanged", probs)
    check(all(n not in base["services"] for m in COMPOSE_MODULES for n in (f"{m}-a", f"{m}-b"))
          and all(not _norm_service(base["services"][m])["env"].get("HELIX_SINGLE_WRITER_MODE")
                  for m in COMPOSE_MODULES),
          "docker-compose.yml alone still runs one copy per module, in the single mode")
    tracked = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=ROOT).stdout.split()
    auto = [f for f in tracked + os.listdir(ROOT) if os.path.basename(f) in (
        "docker-compose.override.yml", "docker-compose.override.yaml", "compose.override.yml",
        "compose.override.yaml")]
    check(not auto, "no file Compose would load on its own (docker-compose.override.yml / compose.override.yml)", auto)
    # Two plants the rules must catch (each on a copy of the override, never on the file itself).
    text = open(OVERRIDE, encoding="utf-8").read()
    for why, old, new in (
            ("the front given the store volume", "    volumes: !reset []\n    command: !override [\"--listen\", "
             "\"0.0.0.0:8093\"", "    volumes: !override [\"autoscoring-data:/data\"]\n    command: !override "
             "[\"--listen\", \"0.0.0.0:8093\""),
            ("a copy given a published port", "  autoscoring-a:\n    build:", "  autoscoring-a:\n    ports: "
             "[\"18093:8093\"]\n    build:"),
            ("the front without its restart policy", "    networks: !override [autoscoring-net]\n    restart: "
             "unless-stopped\n", "    networks: !override [autoscoring-net]\n")):
        planted = os.path.join(TMP, "planted-module-ha.yml")
        ok = text.count(old) == 1
        open(planted, "w").write(text.replace(old, new))
        _, pm, _ = compose_models(planted)
        pp = compose_problems(base, pm)
        check(ok and pp, f"CONTROL: {why} is caught ({pp[:1]})")


# ===================================================================== main

def main():
    if not sys.platform.startswith("linux") or not os.path.exists("/proc/locks"):
        print("RESULT: not run: the drill needs Linux (/proc/locks, process groups)")
        return 2
    java = JavaProbe()
    try:
        section_front()
        section_guard()
        section_static_single()
        # Section 4 boots while the Auto-scoring copies come up; it needs the front's port, which the drill
        # knows only once the front starts, so the hook boots the stack on its first call.
        hook_state = {"booted": False}

        def hook(phase, fr):
            if phase == "before" and not hook_state["booted"]:
                hook_state["booted"] = True
                print("== 4. the Java client through the unchanged address (private config + risk)")
                try:
                    java.boot(fr.port)
                except Exception as e:  # noqa: BLE001
                    check(False, "the private config-service and risk-service boot", e)
                    java.stack = None
                    return
            java(phase, fr)
        autoscoring_drill(hook)
        finextract_drill()
        section_compose()
    finally:
        try:
            java.stop()
        except Exception as e:  # noqa: BLE001 - the module groups below are killed whatever happens here
            check(False, "clean-up: the private config-service and risk-service stopped", e)
        for p in GROUPS:
            kill_group(p)
        for p in GROUPS:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        alive = [p.pid for p in GROUPS if not group_gone(p.pid)]
        check(not alive, f"clean-up: every process group the drill started is gone ({len(GROUPS)} started)", alive)
        if failed:
            # Kept for the next reading of a failure (MH-4): the fronts' stderr, the copies' logs and state files,
            # the stores and their single-writer history.
            print(f"\nKEPT: a check failed, so the drill's temporary directory is kept: {TMP}")
        else:
            shutil.rmtree(TMP, ignore_errors=True)
    print(f"\nRESULT: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
