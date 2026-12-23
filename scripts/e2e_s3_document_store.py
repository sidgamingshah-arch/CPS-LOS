#!/usr/bin/env python3
"""
e2e_s3_document_store — Theme S, F1: the S3 document store with static keys and with the ECS task role's credentials.

A private stack (config-service + one data service, portfolio-service, with HELIX_DMS_STORE=s3) on OS-assigned ports
against scripts/s3_stub.py, which recomputes every request's SigV4 signature with the secret it issued and refuses a
mismatch. It never touches the shared stack.

  1. the stub's own check: a request signed with the wrong key is 403 and stores nothing (no vacuous pass);
  2. static keys (the default mode): upload then download is byte-identical (sha256), the stub verified the
     signature, no x-amz-security-token was sent, the row's backend is S3 and its location has no prefix;
     a wrong secret is 502 with no row, after exactly ONE refused PUT (no retry, no fallback);
  3. task role (FULL_URI on the stub's loopback, with an authorization token, and a key prefix): the token is signed,
     two uploads make one credentials fetch, a rotation inside the refresh margin makes a second fetch under the new
     key id, a refresh outage with a still-valid key still uploads, a fresh key that is already inside the margin is
     reused (no fetch per call), and an outage after expiry is 502 naming the task role with no row and NO S3 request
     after the expiry; inside the 2 s window after it the same 502 comes with NO fetch, and a burst after the window
     makes exactly ONE fetch; the prefix puts objects under <prefix>/ and the location names it; no secret, token or
     signature is in the service log; the refresh outage is one line at WARN, none at ERROR;
  3b. a JVM-wide http.proxyHost (a recording forward proxy; the JVM's other traffic goes through it, a default JDK
     HttpClient under the same flags sends the credentials request to it) never sees the task role's credentials
     request: the credentials client connects directly;
  4. every boot refusal (the code in the log, the process not up);
  5. control: with HELIX_DMS_STORE unset the backend is FILESYSTEM.
"""
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import s3_stub  # noqa: E402
from _ai_safety_harness import ROOT, URL_ENV, Results, free_port, wait_health  # noqa: E402

R = Results()
JARS = {"config": "config-service", "portfolio": "portfolio-service"}
PROCS = []
TMP = []


def jar(svc):
    return os.path.join(ROOT, JARS[svc], "target", f"{JARS[svc]}.jar")


def spawn(svc, extra, label, config_port=None):
    port = free_port()
    data = tempfile.mkdtemp(prefix=f"helix-s3-{label}-data-")
    logp = os.path.join(tempfile.mkdtemp(prefix=f"helix-s3-{label}-log-"), f"{svc}.log")
    TMP.append(data)
    dead = free_port()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("HELIX_", "AWS_")) and not k.endswith("_SERVICE_URL") and k != "SERVER_PORT"}
    env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": data,
                "HELIX_LLM_CONFIG": os.path.join(ROOT, "config", "llm.yml")})
    for name, var in URL_ENV.items():
        env[var] = f"http://127.0.0.1:{config_port if name == 'config' and config_port else dead}"
    env.update(extra)
    logf = open(logp, "w")
    p = subprocess.Popen(["java", "-Xmx384m", "-XX:TieredStopAtLevel=1", "-jar", jar(svc)], env=env,
                         stdout=logf, stderr=subprocess.STDOUT, cwd=ROOT)
    PROCS.append(p)
    return {"proc": p, "port": port, "log": logp, "base": f"http://127.0.0.1:{port}"}


def stop(h):
    p = h["proc"]
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=20)
        except Exception:
            p.kill()


def call(base, method, path, body=None, actor="dms.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, str(e).encode()


def jbody(raw):
    try:
        return json.loads(raw.decode() or "null")
    except Exception:
        return {"raw": raw.decode(errors="replace")}


def upload(base, subject, payload, filename="evidence.pdf", ctype="application/pdf"):
    st, raw = call(base, "POST", "/api/documents", {
        "subjectType": "Counterparty", "subjectRef": subject, "filename": filename, "contentType": ctype,
        "contentBase64": base64.b64encode(payload).decode()}, actor="rm.alice")
    return st, jbody(raw)


def rows(base, subject):
    st, raw = call(base, "GET", f"/api/documents?subjectRef={subject}")
    b = jbody(raw)
    return b if st == 200 and isinstance(b, list) else None


def payload(tag):
    return (bytes(range(256)) * 4) + f"helix s3 store {tag} {time.time()}".encode() + b"\x00\xff"


class RecordingProxy:
    """A forward HTTP proxy on loopback: records every request line it is sent, then forwards it directly."""

    HOP = {"host", "proxy-connection", "connection", "keep-alive", "content-length", "transfer-encoding"}

    def __init__(self):
        self.seen = []
        outer = self
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _body(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                if n:
                    return self.rfile.read(n)
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    buf = bytearray()
                    while True:
                        size = int(self.rfile.readline().strip().split(b";", 1)[0] or b"0", 16)
                        if size == 0:
                            self.rfile.readline()
                            break
                        buf.extend(self.rfile.read(size))
                        self.rfile.readline()
                    return bytes(buf)
                return None

            def _forward(self):
                outer.seen.append({"method": self.command, "url": self.path, "at": time.time()})
                body = self._body()
                req = urllib.request.Request(self.path, data=body, method=self.command)
                for k, v in self.headers.items():
                    if k.lower() not in RecordingProxy.HOP:
                        req.add_header(k, v)
                try:
                    with direct.open(req, timeout=60) as r:
                        code, hdrs, data = r.status, r.headers, r.read()
                except urllib.error.HTTPError as e:
                    code, hdrs, data = e.code, e.headers, e.read()
                except Exception as e:  # noqa: BLE001 - an unreachable target is a 502, as a proxy answers
                    code, hdrs, data = 502, {}, str(e).encode()
                self.send_response(code)
                for k, v in (hdrs.items() if hdrs else []):
                    if k.lower() not in RecordingProxy.HOP:
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _forward

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


JDK_PROBE = """
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
public class JdkProbe {
    public static void main(String[] a) throws Exception {
        HttpResponse<String> r = HttpClient.newBuilder().build().send(HttpRequest.newBuilder(URI.create(a[0]))
                .header("Authorization", a[1]).build(), HttpResponse.BodyHandlers.ofString());
        System.out.println("status " + r.statusCode());
    }
}
"""


def main():
    for s in JARS:
        if not os.path.exists(jar(s)):
            print(f"missing {jar(s)} (mvn -DskipTests clean package)")
            return 1

    print("== 1. the stub's own signature check cannot pass vacuously ==")
    stub = s3_stub.S3Stub(creds_token="container-auth-token-stub").start()
    url = stub.url(f"/{stub.bucket}/vacuity")
    for secret, want in (("static-secret-stub", 200), ("the-wrong-secret", 403)):
        h = s3_stub.sign("PUT", url, b"probe", "AKIASTATICSTUB", secret)
        req = urllib.request.Request(url, data=b"probe", method="PUT")
        for k, v in h.items():
            if k != "host":
                req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                st = r.status
        except urllib.error.HTTPError as e:
            st = e.code
        R.check(f"a request signed with {'the right' if want == 200 else 'a wrong'} secret answers {want}",
                st == want, f"got {st}")
    R.check("the wrongly signed request stored nothing beyond the right one", stub.objects.keys() == {"vacuity"},
            str(sorted(stub.objects)))
    stub.objects.clear()
    stub.requests.clear()

    print("\n== boot: config, a static-key data service, a task-role data service, the refusals ==")
    config = spawn("config", {}, "config")
    if not wait_health(config["port"], 240):
        print(f"config-service did not come up ({config['log']})")
        return 1
    s3_common = {"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_ENDPOINT": stub.url(), "HELIX_DMS_S3_BUCKET": stub.bucket,
                 "HELIX_DMS_S3_REGION": stub.region, "HELIX_DMS_S3_PATH_STYLE": "true"}
    static = spawn("portfolio", dict(s3_common, HELIX_DMS_S3_ACCESS_KEY="AKIASTATICSTUB",
                                     HELIX_DMS_S3_SECRET_KEY="static-secret-stub"), "static", config["port"])
    full_uri = stub.url("/creds")
    task = spawn("portfolio", dict(s3_common, HELIX_DMS_S3_CREDENTIALS="task-role",
                                   HELIX_DMS_S3_KEY_PREFIX="portfolio-service/",
                                   AWS_CONTAINER_CREDENTIALS_FULL_URI=full_uri,
                                   AWS_CONTAINER_AUTHORIZATION_TOKEN="container-auth-token-stub"),
                 "task", config["port"])
    proxy = RecordingProxy()
    # A JVM-wide egress proxy, as a bank sets one: every http:// request of the JVM, loopback included (an EMPTY
    # nonProxyHosts; the JDK's own default exempts loopback), is sent to the recording proxy.
    proxy_flags = (os.environ.get("JAVA_TOOL_OPTIONS", "") + f" -Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort={proxy.port}"
                   " -Dhttp.nonProxyHosts=").strip()
    proxied = spawn("portfolio", dict(s3_common, HELIX_DMS_S3_CREDENTIALS="task-role",
                                      AWS_CONTAINER_CREDENTIALS_FULL_URI=full_uri,
                                      AWS_CONTAINER_AUTHORIZATION_TOKEN="container-auth-token-stub",
                                      JAVA_TOOL_OPTIONS=proxy_flags), "proxied", config["port"])
    refusals = {
        "S3_CREDENTIALS_UNKNOWN": dict(s3_common, HELIX_DMS_S3_CREDENTIALS="instance-profile"),
        "S3_CREDENTIALS_AMBIGUOUS": dict(s3_common, HELIX_DMS_S3_CREDENTIALS="task-role",
                                         HELIX_DMS_S3_ACCESS_KEY="AKIASTATICSTUB",
                                         AWS_CONTAINER_CREDENTIALS_FULL_URI=full_uri),
        "S3_TASK_ROLE_UNAVAILABLE": dict(s3_common, HELIX_DMS_S3_CREDENTIALS="task-role"),
        "S3_CREDENTIALS_ENDPOINT_REFUSED": dict(s3_common, HELIX_DMS_S3_CREDENTIALS="task-role",
                                                AWS_CONTAINER_CREDENTIALS_FULL_URI="http://10.0.0.5/creds"),
        "S3_CREDENTIALS_ENDPOINT_REFUSED (instance metadata)": dict(
            s3_common, HELIX_DMS_S3_CREDENTIALS="task-role",
            AWS_CONTAINER_CREDENTIALS_FULL_URI="http://169.254.169.254/latest/meta-data/iam/security-credentials/x"),
        "S3_KEY_PREFIX_INVALID": dict(s3_common, HELIX_DMS_S3_ACCESS_KEY="AKIASTATICSTUB",
                                      HELIX_DMS_S3_SECRET_KEY="static-secret-stub",
                                      HELIX_DMS_S3_KEY_PREFIX="Portfolio/../"),
    }
    refused = {code: spawn("portfolio", env, "refuse", config["port"]) for code, env in refusals.items()}
    up_static = wait_health(static["port"], 240)
    up_task = wait_health(task["port"], 240)
    R.check("the static-key data service is up", up_static, static["log"])
    R.check("the task-role data service is up", up_task, task["log"])
    if not (up_static and up_task):
        return 1

    print("\n== 2. static keys (the default mode) ==")
    body = payload("static")
    subj = "CP-S3-STATIC-" + hashlib.sha1(body).hexdigest()[:6].upper()
    st, doc = upload(static["base"], subj, body)
    R.check("upload under static keys is 200", st == 200 and doc.get("id") is not None, f"{st} {doc}")
    R.check("the row's backend is S3", doc.get("storageBackend") == "S3", str(doc.get("storageBackend")))
    R.check("the location has no prefix (empty default: s3://<bucket>/<storageKey>)",
            doc.get("storageLocation") == f"s3://{stub.bucket}/{doc.get('storageKey')}", str(doc.get("storageLocation")))
    st, got = call(static["base"], "GET", f"/api/documents/{doc.get('id')}")
    R.check("download is byte-identical (sha256)", st == 200 and hashlib.sha256(got).hexdigest()
            == hashlib.sha256(body).hexdigest(), f"{st} len {len(got)}")
    reqs = list(stub.requests)
    R.check("the stub saw the PUT and the GET, both signature-verified under the static key id",
            [r["method"] for r in reqs] == ["PUT", "GET"] and all(r["verified"] for r in reqs)
            and all(r["accessKeyId"] == "AKIASTATICSTUB" for r in reqs), json.dumps(reqs)[:400])
    R.check("no x-amz-security-token under static keys (unsigned and not sent)",
            all(not r["securityToken"] and "x-amz-security-token" not in r["signedHeaders"] for r in reqs),
            json.dumps(reqs)[:300])
    R.check("the signed headers are exactly today's set",
            reqs and reqs[0]["signedHeaders"] == "content-type;host;x-amz-content-sha256;x-amz-date",
            reqs[0]["signedHeaders"] if reqs else "")
    R.check("the object is stored under the bare storage key", stub.objects.get(doc.get("storageKey"), (None,))[0]
            == body, str(sorted(stub.objects)))

    # a wrong secret: the stub now holds a different secret for the same key id
    stub.keys["AKIASTATICSTUB"] = ("a-rotated-secret-the-service-does-not-hold", None)
    n_before = len(stub.requests)
    wrong_subj = subj + "-WRONG"
    st, err = upload(static["base"], wrong_subj, payload("wrong"))
    R.check("a wrong static secret is 502", st == 502, f"{st} {err}")
    R.check("the wrong-secret write left no row", rows(static["base"], wrong_subj) == [],
            str(rows(static["base"], wrong_subj)))
    attempt = stub.requests[n_before:]
    R.check("the wrong-secret write sent exactly ONE PUT, under the static key id, and it was refused (no retry, no "
            "fallback)", [r["method"] for r in attempt] == ["PUT"] and not attempt[0]["verified"]
            and attempt[0]["accessKeyId"] == "AKIASTATICSTUB", json.dumps(attempt)[:400])
    stub.keys["AKIASTATICSTUB"] = ("static-secret-stub", None)

    print("\n== 3. task role (FULL_URI on the stub's loopback, with a token) and the key prefix ==")
    stub.requests.clear()
    stub.set_creds(expires_in=300 + 20)
    first_kid = stub._issued
    t0 = time.time()
    b1, b2 = payload("task-1"), payload("task-2")
    subj_t = "CP-S3-TASK-" + hashlib.sha1(b1).hexdigest()[:6].upper()
    st1, d1 = upload(task["base"], subj_t, b1)
    st2, d2 = upload(task["base"], subj_t, b2)
    R.check("two uploads under the task role are 200", st1 == 200 and st2 == 200, f"{st1} {st2} {d1}")
    R.check("two uploads made ONE credentials fetch", len(stub.creds_fetches) == 1, str(len(stub.creds_fetches)))
    R.check("the fetch carried the container authorization token",
            stub.creds_fetches and stub.creds_fetches[0]["auth"] == "container-auth-token-stub",
            str(stub.creds_fetches[:1]))
    puts = [r for r in stub.requests if r["method"] == "PUT"]
    R.check("the session token is signed (in SignedHeaders) and sent",
            puts and all("x-amz-security-token" in r["signedHeaders"].split(";") and r["securityToken"] for r in puts),
            json.dumps(puts)[:300])
    R.check("the stub verified both under the issued task-role key id",
            puts and all(r["verified"] and r["accessKeyId"] == first_kid for r in puts), json.dumps(puts)[:300])
    R.check("the prefix puts the object under portfolio-service/",
            puts and all(r["key"].startswith("portfolio-service/") for r in puts)
            and f"portfolio-service/{d1.get('storageKey')}" in stub.objects, json.dumps([r["key"] for r in puts]))
    R.check("the location names the prefix",
            d1.get("storageLocation") == f"s3://{stub.bucket}/portfolio-service/{d1.get('storageKey')}",
            str(d1.get("storageLocation")))
    R.check("the stored key is unchanged (no prefix in storageKey)",
            d1.get("storageKey") and "/" not in d1.get("storageKey"), str(d1.get("storageKey")))
    st, got = call(task["base"], "GET", f"/api/documents/{d1.get('id')}")
    R.check("task-role download is byte-identical (sha256)",
            st == 200 and hashlib.sha256(got).hexdigest() == hashlib.sha256(b1).hexdigest(), f"{st}")

    # rotation inside the margin
    second_kid = stub.set_creds(expires_in=300 + 12, rotate=True)
    # Measured from the stub's own record of the first fetch (not from before the upload): the refresh boundary is
    # that fetch + 20 s (Expiration truncated to whole seconds), so 20.5 s after it is always past the boundary.
    time.sleep(max(0.0, 20.5 - (time.time() - stub.creds_fetches[0]["at"])))
    b3 = payload("task-3")
    st3, d3 = upload(task["base"], subj_t, b3)
    last_put = [r for r in stub.requests if r["method"] == "PUT"][-1]
    R.check("inside the refresh margin, the next upload refetches (a second fetch)",
            st3 == 200 and len(stub.creds_fetches) == 2, f"{st3} fetches {len(stub.creds_fetches)}")
    R.check("the rotated key id signs it", last_put["accessKeyId"] == second_kid and second_kid != first_kid
            and last_put["verified"], f"{last_put['accessKeyId']} vs {second_kid}")
    t_second = time.time()

    # a refresh outage while the key is still valid
    stub.set_creds(outage=True)
    time.sleep(max(0.0, 12.5 - (time.time() - t_second)))
    b4 = payload("task-4")
    st4, d4 = upload(task["base"], subj_t, b4)
    last_put = [r for r in stub.requests if r["method"] == "PUT"][-1]
    R.check("a refresh outage with a still-valid key still uploads", st4 == 200, f"{st4} {d4}")
    R.check("the refresh was attempted (and failed)", len(stub.creds_fetches) == 3 and stub.creds_fetches[-1]["outage"],
            str(len(stub.creds_fetches)))
    R.check("the still-valid key signed it", last_put["accessKeyId"] == second_kid and last_put["verified"],
            last_put["accessKeyId"])
    failed_at = stub.creds_fetches[-1]["at"]
    st4b, _ = upload(task["base"], subj_t, payload("task-4b"))
    R.check("inside the 10 s back-off the next upload makes NO fetch and is signed by the still-valid key",
            st4b == 200 and len(stub.creds_fetches) == 3
            and [r for r in stub.requests if r["method"] == "PUT"][-1]["accessKeyId"] == second_kid,
            f"{st4b} fetches {len(stub.creds_fetches)}")
    time.sleep(max(0.0, 10.5 - (time.time() - failed_at)))

    # expiry with the endpoint down
    stub.set_creds(outage=False, expires_in=5, rotate=True)
    b5 = payload("task-5")
    st5, d5 = upload(task["base"], subj_t, b5)
    third_kid = stub._issued
    R.check("a short-lived key is fetched and used", st5 == 200 and [r for r in stub.requests if r["method"] == "PUT"][-1]
            ["accessKeyId"] == third_kid, f"{st5}")
    n_fetch = len(stub.creds_fetches)
    st5b, _ = upload(task["base"], subj_t, payload("task-5b"))
    R.check("a fresh key already inside the refresh margin is reused: the next upload makes NO fetch and is signed by it",
            st5b == 200 and len(stub.creds_fetches) == n_fetch
            and [r for r in stub.requests if r["method"] == "PUT"][-1]["accessKeyId"] == third_kid,
            f"{st5b} fetches {n_fetch} -> {len(stub.creds_fetches)}")
    stub.set_creds(outage=True)
    time.sleep(6.5)
    expired_at = time.time()
    n_req = len(stub.requests)
    n_obj = set(stub.objects)
    exp_subj = subj_t + "-EXPIRED"
    st6, e6 = upload(task["base"], exp_subj, payload("task-6"))
    msg = (e6 or {}).get("message") or (e6 or {}).get("error") or json.dumps(e6)
    R.check("an outage after expiry is 502", st6 == 502, f"{st6} {e6}")
    R.check("the refusal names the task role's credentials for people",
            "task role's credentials could not be read" in str(msg) and "S3 put failed" not in str(msg), str(msg))
    R.check("the expired-key write left no row", rows(task["base"], exp_subj) == [], str(rows(task["base"], exp_subj)))
    R.check("the S3 route saw NO request after the expiry",
            len(stub.requests) == n_req and not [r for r in stub.requests if r["at"] >= expired_at],
            json.dumps(stub.requests[n_req:])[:300])
    R.check("nothing was stored after the expiry", set(stub.objects) == n_obj)
    n_fetch = len(stub.creds_fetches)
    st7, e7 = upload(task["base"], exp_subj, payload("task-7"))
    R.check("inside the 2 s window after the failed fetch the next upload is the same 502 with NO fetch",
            st7 == 502 and len(stub.creds_fetches) == n_fetch
            and "task role's credentials could not be read" in json.dumps(e7),
            f"{st7} fetches {n_fetch} -> {len(stub.creds_fetches)} {e7}")
    time.sleep(2.5)
    n_fetch = len(stub.creds_fetches)
    burst = []

    def one(i):
        burst.append(upload(task["base"], exp_subj, payload(f"task-burst-{i}"))[0])
    threads = [threading.Thread(target=one, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    R.check("after the window a burst of 5 uploads makes exactly ONE fetch, and every one is 502",
            sorted(burst) == [502] * 5 and len(stub.creds_fetches) == n_fetch + 1,
            f"{burst} fetches {n_fetch} -> {len(stub.creds_fetches)}")
    R.check("…and none of them left a row", rows(task["base"], exp_subj) == [], str(rows(task["base"], exp_subj)))
    stub.set_creds(outage=False)

    log_text = open(task["log"], errors="replace").read() + open(static["log"], errors="replace").read()
    leaked = [kid for kid, (secret, token) in stub.keys.items() if secret in log_text or (token and token in log_text)]
    R.check("no secret or session token is in either service log", not leaked and "static-secret-stub" not in log_text,
            str(leaked))
    R.check("no request signature is in either service log",
            not any(("Signature=" in line) for line in log_text.splitlines()), "Signature= found")
    lines = log_text.splitlines()
    R.check("the refresh outage was logged at WARN (one line with both the level and the message)",
            any(" WARN " in ln and "task-role credentials refresh failed" in ln for ln in lines))
    R.check("…and never at ERROR", not any(" ERROR " in ln and "task-role credentials refresh failed" in ln
                                            for ln in lines))

    print("\n== 3b. a JVM-wide proxy never sees the task role's credentials request ==")
    up_proxied = wait_health(proxied["port"], 240)
    R.check("the task-role data service under a JVM-wide http.proxyHost is up", up_proxied, proxied["log"])
    if up_proxied:
        stub.set_creds(outage=False, expires_in=3600, rotate=True)
        n_fetch = len(stub.creds_fetches)
        call(proxied["base"], "GET", "/api/governance/rbac/principal?actor=rm.alice")  # a config read: proxied
        bp = payload("proxied")
        stp, dp = upload(proxied["base"], "CP-S3-PROXIED", bp)
        R.check("an upload under the task role is 200", stp == 200 and dp.get("storageBackend") == "S3", f"{stp} {dp}")
        R.check("…after a credentials fetch the stub served directly", len(stub.creds_fetches) > n_fetch,
                f"{n_fetch} -> {len(stub.creds_fetches)}")
        R.check("POSITIVE CONTROL: the JVM's proxy flags are in effect (its config-service reads went through the "
                "recording proxy)", any(f":{config['port']}/" in r["url"] for r in proxy.seen),
                json.dumps(proxy.seen[:5]))
        leaked = [r for r in proxy.seen if "/creds" in r["url"] or f":{stub.port}" in r["url"]]
        R.check("the proxy never saw the credentials request (or any S3 request): both connect directly",
                not leaked, json.dumps(leaked)[:400])
        probe_dir = tempfile.mkdtemp(prefix="helix-s3-jdkprobe-")
        TMP.append(probe_dir)
        with open(os.path.join(probe_dir, "JdkProbe.java"), "w") as fh:
            fh.write(JDK_PROBE)
        n_seen = len(proxy.seen)
        env = dict(os.environ, JAVA_TOOL_OPTIONS=proxy_flags)
        out = subprocess.run(["java", os.path.join(probe_dir, "JdkProbe.java"), full_uri, "container-auth-token-stub"],
                             env=env, capture_output=True, text=True, timeout=120)
        R.check("CONTROL: under the same flags a default JDK HttpClient (the transport the credentials client used "
                "before) sends the credentials request, token and all, to the proxy",
                any("/creds" in r["url"] for r in proxy.seen[n_seen:]) and "status 200" in out.stdout,
                f"{out.stdout.strip()} {out.stderr.strip()[-300:]}")
    proxy.stop()

    print("\n== 4. boot refusals ==")
    for code, h in refused.items():
        try:
            h["proc"].wait(timeout=180)
        except Exception:
            pass
        text = open(h["log"], errors="replace").read()
        want = code.split(" ")[0]
        R.check(f"{code}: the process is not up and the log names the code",
                h["proc"].poll() is not None and h["proc"].returncode != 0 and want in text,
                f"rc={h['proc'].poll()} code_in_log={want in text} ({h['log']})")

    print("\n== 5. control: no HELIX_DMS_STORE is the filesystem store ==")
    cb = payload("control")
    st, cdoc = upload(config["base"], "CP-S3-CONTROL", cb)
    R.check("with HELIX_DMS_STORE unset the backend is FILESYSTEM",
            st == 200 and cdoc.get("storageBackend") == "FILESYSTEM", f"{st} {cdoc.get('storageBackend')}")

    stub.stop()
    return 0


if __name__ == "__main__":
    rc = 1
    try:
        rc = main()
    finally:
        for p in PROCS:
            if p.poll() is None:
                p.terminate()
        for p in PROCS:
            try:
                p.wait(timeout=20)
            except Exception:
                p.kill()
        for d in TMP:
            shutil.rmtree(d, ignore_errors=True)
    print(f"\ne2e_s3_document_store: {R.passed} passed, {R.failed} failed")
    sys.exit(1 if (R.failed or rc) else 0)
