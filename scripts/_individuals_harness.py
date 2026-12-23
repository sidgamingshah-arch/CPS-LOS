#!/usr/bin/env python3
"""
Shared fixtures for the Theme P week-4 suites (lane d):
  scripts/e2e_individuals_lifecycle.py        (P1: the KYC people gate, absorption, FIELD_POLICY INDIVIDUAL, BH)
  scripts/e2e_individuals_screening.py        (P2: per-person screening, the eKYC configuration proof)
  scripts/e2e_individuals_exposure_expiry.py  (P2: a person's exposure, the ID-expiry reminders)

  FaultProxy          an HTTP proxy in front of ONE shared-stack service, on an OS-assigned loopback port. It forwards
                      every request verbatim; a path matching one of its fault patterns answers 503 instead, so a suite
                      can take ONE read away (the individuals policy, origination's structures, portfolio's door)
                      without taking the rest of the upstream down (the RBAC directory keeps answering).
  seed_principal      a non-person principal (AI agent, or declared SERVICE) holding the roles a door needs.
  PrivateCounterparty a counterparty-service JVM of its own (OS-assigned port, its own HELIX_DATA_DIR) with every
                      *_SERVICE_URL pinned: to a FaultProxy where the suite asks, else to the shared stack's service.
                      It never binds 8080-8093 or 8101-8110. A boot failure raises (the suite records a FAIL).

Importing this module starts nothing.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import _ai_safety_harness as H

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# the shared stack (scripts/run-all.sh) — the private service's other upstreams
SHARED = {
    "config": "http://127.0.0.1:8081", "counterparty": "http://127.0.0.1:8082",
    "origination": "http://127.0.0.1:8083", "risk": "http://127.0.0.1:8084", "decision": "http://127.0.0.1:8085",
    "portfolio": "http://127.0.0.1:8086", "copilot": "http://127.0.0.1:8087", "limit": "http://127.0.0.1:8088",
    "workflow": "http://127.0.0.1:8089", "finextract": "http://127.0.0.1:8091", "aicam": "http://127.0.0.1:8092",
    "autoscoring": "http://127.0.0.1:8093",
}


class FaultProxy:
    """Forwards to `target`; a path matching a fault pattern answers 503 (counted in `faulted`)."""

    def __init__(self, target):
        self.target = target.rstrip("/")
        self.patterns = []
        self.faulted = 0
        self.forwarded = 0
        self.lock = threading.Lock()
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _any(self):
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    # A Java RestClient may stream a body chunked, with no Content-Length: read every chunk.
                    parts = []
                    while True:
                        size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                        if size == 0:
                            self.rfile.readline()
                            break
                        parts.append(self.rfile.read(size))
                        self.rfile.readline()
                    body = b"".join(parts) or None
                else:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(n) if n else None
                with proxy.lock:
                    hit = any(p.search(self.path) for p in proxy.patterns)
                    if hit:
                        proxy.faulted += 1
                    else:
                        proxy.forwarded += 1
                if hit:
                    out = json.dumps({"message": "fault proxy: upstream unavailable (test)"}).encode()
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return
                headers = {k: v for k, v in self.headers.items()
                           if k.lower() not in ("host", "content-length", "connection", "transfer-encoding")}
                req = urllib.request.Request(proxy.target + self.path, data=body, method=self.command, headers=headers)
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        status, data, ctype = r.status, r.read(), r.headers.get("Content-Type")
                except urllib.error.HTTPError as e:
                    status, data, ctype = e.code, e.read(), e.headers.get("Content-Type")
                except Exception as e:  # noqa: BLE001
                    status, data, ctype = 502, json.dumps({"message": f"fault proxy: {e}"}).encode(), "application/json"
                self.send_response(status)
                if ctype:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _any

        self.port = H.free_port()
        self.srv = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def fail(self, *regexes):
        """Fault every path matching any regex (replaces the set; none = forward everything)."""
        with self.lock:
            self.patterns = [re.compile(r) for r in regexes]

    def stop(self):
        try:
            self.srv.shutdown()
        except Exception:  # noqa: BLE001
            pass


class PrivateCounterparty:
    """counterparty-service on an OS-assigned port over its own data dir; `proxies` maps service name -> FaultProxy."""

    def __init__(self, label, proxies=None, extra_env=None):
        self.label = label
        self.proxies = proxies or {}
        self.extra_env = extra_env or {}
        self.port = None
        self.proc = None
        self.data_dir = tempfile.mkdtemp(prefix=f"helix-{label}-data-")
        self.log = os.path.join(tempfile.mkdtemp(prefix=f"helix-{label}-logs-"), "counterparty.log")

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout=240):
        jar = os.path.join(ROOT, "counterparty-service", "target", "counterparty-service.jar")
        if not os.path.exists(jar):
            raise RuntimeError(f"missing jar {jar} (mvn -DskipTests clean package)")
        self.port = H.free_port()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL") and k != "SERVER_PORT"}
        env["SERVER_PORT"] = str(self.port)
        env["HELIX_DATA_DIR"] = self.data_dir
        env["HELIX_LLM_CONFIG"] = os.path.join(ROOT, "config", "llm.yml")
        for name, var in H.URL_ENV.items():
            env[var] = self.proxies[name].base if name in self.proxies else SHARED[name]
        env.update(self.extra_env)
        logf = open(self.log, "w")
        self.proc = subprocess.Popen(["java", "-Xmx384m", "-XX:TieredStopAtLevel=1", "-jar", jar], env=env,
                                     stdout=logf, stderr=subprocess.STDOUT, cwd=ROOT)
        if not H.wait_health(self.port, timeout=timeout):
            self.stop()
            raise RuntimeError(f"the private counterparty-service did not come up (log {self.log})")
        return self

    def call(self, method, path, body=None, actor="rm.user", timeout=60):
        return H.call(self.base, method, path, body, actor=actor, timeout=timeout)

    def stop(self):
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=20)
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            self.proc = None
        shutil.rmtree(self.data_dir, ignore_errors=True)


def wait_until(pred, timeout=30, every=1.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(every)
    return pred()


def seed_principal(key, display, roles, kind=None):
    """A non-person principal that HOLDS a door's role (review d-testhonesty-1): an AI agent (the AI_AGENT role) or an
    identity DECLARED SERVICE (payload.principalKind) with an ordinary dotted name. Its refusal can then only come from
    the door's person rule, never from a missing role. Maker-checker, then every service's RBAC cache invalidated."""
    import _knowledge_harness as K
    payload = {"displayName": display, "roles": list(roles)}
    if kind:
        payload["principalKind"] = kind
    st, rec = K.call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": key, "jurisdiction": None, "payload": payload},
                     actor="config.admin")
    rec = K.must(st, rec, f"submit ACTOR_ROLE {key}")
    K.must(*K.call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
           f"approve ACTOR_ROLE {key}")
    K.invalidate_rbac()
