#!/usr/bin/env python3
"""
A test-only S3 + ECS container-credentials stub (Theme S, F1). Standard library only; binds an OS-assigned port on
loopback (never 8080-8093 or 8101-8110).

  * S3 PUT / GET of an object, by path (`/<bucket>/<key>`) or by virtual host (`Host: <bucket>.<host>`).
  * Every S3 request's AWS Signature V4 is RECOMPUTED here, independently of the service, with the secret this stub
    issued for the request's access key id (the static key it was started with, or a task-role key it handed out).
    A mismatch, an unknown key id, a session token that is not the one issued with that key, or a payload whose
    sha256 is not the signed `x-amz-content-sha256` is refused 403 and stores nothing.
  * `GET /creds` is a container credentials endpoint (the shape ECS serves: AccessKeyId / SecretAccessKey / Token /
    Expiration). It can require an `Authorization` token, issue keys with a settable lifetime, rotate to a new key id
    and go down (an outage answers 500).
  * Every request is recorded (method, path, host, the access key id, SignedHeaders, whether a security token was
    sent, the verdict, the time).

Control (JSON, loopback only): `POST /_stub/creds {expiresIn?, rotate?, outage?}`, `GET /_stub/state`.

Used in-process by scripts/e2e_s3_document_store.py (`S3Stub(...).start()`), or standalone:
  python3 scripts/s3_stub.py [--access-key K --secret-key S --token T]    (prints the port)
  python3 scripts/s3_stub.py --selftest                                    (the signature check cannot pass vacuously)
"""
import argparse
import datetime
import hashlib
import hmac
import json
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _hmac(key, msg):
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _rfc3986(seg):
    return urllib.parse.quote(seg, safe="-_.~")


def canonical_uri(raw_path):
    if not raw_path:
        return "/"
    return "/".join(_rfc3986(urllib.parse.unquote(s)) for s in raw_path.split("/"))


def signature(secret, method, raw_path, headers, signed, amz_date, region, service="s3"):
    """SigV4 for a request with no query string. `headers` is a lower-case-keyed dict."""
    canon_headers = "".join(f"{h}:{(headers.get(h) or '').strip()}\n" for h in signed)
    payload = headers.get("x-amz-content-sha256", "")
    creq = "\n".join([method, canonical_uri(raw_path), "", canon_headers, ";".join(signed), payload])
    scope_date = amz_date[:8]
    scope = f"{scope_date}/{region}/{service}/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, _sha(creq.encode("utf-8"))])
    k = _hmac(("AWS4" + secret).encode("utf-8"), scope_date)
    k = _hmac(k, region)
    k = _hmac(k, service)
    k = _hmac(k, "aws4_request")
    return hmac.new(k, sts.encode("utf-8"), hashlib.sha256).hexdigest()


def sign(method, url, body, access_key, secret, region="us-east-1", token=None, content_type=None):
    """Headers for a signed request (the stub's own signer, used by the self-check and the suite's control)."""
    u = urllib.parse.urlsplit(url)
    amz_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = {"host": u.netloc, "x-amz-date": amz_date, "x-amz-content-sha256": _sha(body or b"")}
    if content_type:
        headers["content-type"] = content_type
    if token:
        headers["x-amz-security-token"] = token
    signed = sorted(headers)
    sig = signature(secret, method, u.path, headers, signed, amz_date, region)
    scope = f"{amz_date[:8]}/{region}/s3/aws4_request"
    headers["authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                                f"SignedHeaders={';'.join(signed)}, Signature={sig}")
    return headers


class S3Stub:
    def __init__(self, bucket="helix-dms", access_key="AKIASTATICSTUB", secret_key="static-secret-stub",
                 region="us-east-1", creds_token=None, host="127.0.0.1"):
        self.bucket = bucket
        self.region = region
        self.host = host
        self.creds_token = creds_token
        self.lock = threading.Lock()
        self.keys = {}            # access key id -> (secret, session token or None)
        if access_key:
            self.keys[access_key] = (secret_key, None)
        self.objects = {}         # key -> (bytes, content-type)
        self.requests = []
        self.creds_fetches = []
        self.expires_in = 3600
        self.outage = False
        self.generation = 0
        self._issued = None
        self.server = None

    # ---------------------------------------------------------------- credentials

    def _issue(self):
        self.generation += 1
        kid = f"ASIATASKROLE{self.generation:04d}"
        secret = secrets.token_hex(20)
        token = "sess-" + secrets.token_hex(24)
        self.keys[kid] = (secret, token)
        self._issued = kid
        return kid

    def set_creds(self, expires_in=None, rotate=False, outage=None):
        with self.lock:
            if expires_in is not None:
                self.expires_in = int(expires_in)
            if outage is not None:
                self.outage = bool(outage)
            if rotate or self._issued is None:
                self._issue()
            return self._issued

    def creds_answer(self):
        with self.lock:
            if self._issued is None:
                self._issue()
            kid = self._issued
            secret, token = self.keys[kid]
            exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=self.expires_in)
            return {"AccessKeyId": kid, "SecretAccessKey": secret, "Token": token,
                    "Expiration": exp.strftime("%Y-%m-%dT%H:%M:%SZ"), "RoleArn": "arn:aws:iam::000000000000:role/stub"}

    # ---------------------------------------------------------------- verification

    def verify(self, method, raw_path, headers, body):
        auth = headers.get("authorization", "")
        if not auth.startswith("AWS4-HMAC-SHA256 "):
            return False, "no SigV4 authorization", None
        parts = {}
        for p in auth[len("AWS4-HMAC-SHA256 "):].split(","):
            if "=" in p:
                k, v = p.strip().split("=", 1)
                parts[k] = v
        cred = parts.get("Credential", "")
        kid = cred.split("/", 1)[0]
        signed = [h for h in parts.get("SignedHeaders", "").split(";") if h]
        given = parts.get("Signature", "")
        with self.lock:
            entry = self.keys.get(kid)
        if entry is None:
            return False, f"unknown access key id {kid}", kid
        secret, token = entry
        scope = cred.split("/", 1)[1] if "/" in cred else ""
        if not scope.endswith(f"/{self.region}/s3/aws4_request"):
            return False, "credential scope region / service mismatch", kid
        if "host" not in signed or "x-amz-date" not in signed or "x-amz-content-sha256" not in signed:
            return False, "a required header is not signed", kid
        sent_token = headers.get("x-amz-security-token")
        if token is not None:
            if sent_token != token or "x-amz-security-token" not in signed:
                return False, "the session token is missing, unsigned or not the one issued", kid
        elif sent_token is not None:
            return False, "a session token was sent with a static key", kid
        if headers.get("x-amz-content-sha256") != _sha(body):
            return False, "payload sha256 mismatch", kid
        expect = signature(secret, method, raw_path, headers, signed, headers.get("x-amz-date", ""), self.region)
        if not hmac.compare_digest(expect, given):
            return False, "signature mismatch", kid
        return True, "ok", kid

    # ---------------------------------------------------------------- server

    def start(self, port=0):
        stub = self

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
                        line = self.rfile.readline()
                        size = int(line.strip().split(b";", 1)[0] or b"0", 16)
                        if size == 0:
                            self.rfile.readline()
                            break
                        buf.extend(self.rfile.read(size))
                        self.rfile.readline()
                    return bytes(buf)
                return b""

            def _send(self, code, body=b"", ctype="application/json", extra=None):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _object_key(self, path):
                host = (self.headers.get("Host") or "").split(":")[0]
                if host.startswith(stub.bucket + "."):
                    return path.lstrip("/")
                pre = "/" + stub.bucket + "/"
                return path[len(pre):] if path.startswith(pre) else None

            def _s3(self, method):
                raw_path = urllib.parse.urlsplit(self.path).path
                body = self._body() if method == "PUT" else b""
                headers = {k.lower(): v for k, v in self.headers.items()}
                ok, why, kid = stub.verify(method, raw_path, headers, body)
                signed = ""
                auth = headers.get("authorization", "")
                if "SignedHeaders=" in auth:
                    signed = auth.split("SignedHeaders=", 1)[1].split(",", 1)[0]
                key = self._object_key(raw_path)
                with stub.lock:
                    stub.requests.append({"method": method, "path": raw_path, "host": headers.get("host"),
                                          "key": key, "accessKeyId": kid, "signedHeaders": signed,
                                          "securityToken": "x-amz-security-token" in headers,
                                          "verified": ok, "why": why, "at": time.time()})
                if not ok:
                    return self._send(403, f"<Error><Code>SignatureDoesNotMatch</Code><Message>{why}</Message></Error>"
                                      .encode(), "application/xml")
                if key is None or key == "":
                    return self._send(404, b"<Error><Code>NoSuchBucket</Code></Error>", "application/xml")
                if method == "PUT":
                    with stub.lock:
                        stub.objects[key] = (body, headers.get("content-type"))
                    return self._send(200, b"", "application/xml", {"ETag": '"' + hashlib.md5(body).hexdigest() + '"'})
                with stub.lock:
                    obj = stub.objects.get(key)
                if obj is None:
                    return self._send(404, b"<Error><Code>NoSuchKey</Code></Error>", "application/xml")
                return self._send(200, obj[0], obj[1] or "application/octet-stream")

            def do_PUT(self):
                self._s3("PUT")

            def do_GET(self):
                path = urllib.parse.urlsplit(self.path).path
                if path == "/creds":
                    with stub.lock:
                        stub.creds_fetches.append({"at": time.time(), "auth": self.headers.get("Authorization"),
                                                   "outage": stub.outage})
                        outage = stub.outage
                    if outage:
                        return self._send(500, {"message": "stub outage"})
                    if stub.creds_token is not None and self.headers.get("Authorization") != stub.creds_token:
                        return self._send(403, {"message": "bad container authorization token"})
                    return self._send(200, stub.creds_answer())
                if path == "/_stub/state":
                    with stub.lock:
                        return self._send(200, {"requests": list(stub.requests), "credsFetches": list(stub.creds_fetches),
                                                "objects": sorted(stub.objects), "issued": stub._issued,
                                                "generation": stub.generation})
                self._s3("GET")

            def do_POST(self):
                path = urllib.parse.urlsplit(self.path).path
                if path == "/_stub/creds":
                    req = json.loads(self._body() or b"{}")
                    kid = stub.set_creds(req.get("expiresIn"), bool(req.get("rotate")), req.get("outage"))
                    return self._send(200, {"issued": kid})
                self._send(404, {"message": "unknown stub route"})

        self.server = ThreadingHTTPServer((self.host, port), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    @property
    def port(self):
        return self.server.server_address[1]

    def url(self, path=""):
        return f"http://{self.host}:{self.port}{path}"

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()


def selftest():
    """A request signed with the right key is stored; one signed with a wrong secret, an unknown key or a tampered
    body is 403 and stores nothing (so the stub's verification cannot pass vacuously)."""
    stub = S3Stub().start()
    fails = 0

    def send(method, url, body, headers):
        req = urllib.request.Request(url, data=body if method == "PUT" else None, method=method)
        for k, v in headers.items():
            if k != "host":
                req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    url = stub.url(f"/{stub.bucket}/selftest-object")
    body = b"helix s3 stub selftest \x00\x01"
    cases = [
        ("right key stored", sign("PUT", url, body, "AKIASTATICSTUB", "static-secret-stub"), body, 200),
        ("wrong secret refused", sign("PUT", url, body, "AKIASTATICSTUB", "not-the-secret"), body, 403),
        ("unknown key refused", sign("PUT", url, body, "AKIAUNKNOWN", "static-secret-stub"), body, 403),
        ("tampered body refused", sign("PUT", url, body, "AKIASTATICSTUB", "static-secret-stub"), body + b"x", 403),
        ("token beside a static key refused",
         sign("PUT", url, body, "AKIASTATICSTUB", "static-secret-stub", token="forged"), body, 403),
    ]
    for name, headers, payload, want in cases:
        stub.objects.clear()
        st, _ = send("PUT", url, payload, headers)
        stored = "selftest-object" in stub.objects
        ok = st == want and stored == (want == 200)
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  {name} (status {st}, stored {stored})")
    stub.stop()
    print(f"s3_stub selftest: {len(cases) - fails} passed, {fails} failed")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--access-key", default="AKIASTATICSTUB")
    ap.add_argument("--secret-key", default="static-secret-stub")
    ap.add_argument("--token", default=None)
    a = ap.parse_args()
    if a.selftest:
        sys.exit(selftest())
    s = S3Stub(access_key=a.access_key, secret_key=a.secret_key, creds_token=a.token).start()
    print(s.port, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()
