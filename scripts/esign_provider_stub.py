#!/usr/bin/env python3
"""
A CONTRACT STUB of an e-sign provider (U4 lane b, docs/INTEGRATIONS.md §2i). No real provider is reachable or
contracted from this repository: this server speaks Helix's contract `helix.esign/1` so the adapter in decision-service
(`/api/esign`) can be driven end to end. It holds no real host, schema, credential or certificate; its signed PDF is
synthetic (it carries /ByteRange and /Sig, and no real certificate).

    POST /envelopes                {contract, requestRef, document {filename, contentType, sha256, bytesBase64},
                                   signers [{seq, name, side, method}], licenceReference}
                                   -> {contract, requestRef, envelopeRef, status ACCEPTED}. Idempotent on the
                                   Idempotency-Key header: the same key is the same envelope.
    GET  /envelopes/{ref}          -> {contract, requestRef, envelopeRef, status, documentSha256, artefactSha256?,
                                   completedAt?, signers [{seq, name, side, method, signedAt, providerSignerRef}]}
    GET  /envelopes/{ref}/artefact -> the synthetic signed PDF
    POST /envelopes/{ref}/cancel   -> {contract, requestRef, envelopeRef, status CANCELLED}

Every digest is base64 of the 32-byte sha256. Modes (POST /__mode {mode}):
    accept (default: the status answer is PENDING), pending, complete, declined, expired,
    reject4xx            POST /envelopes answers 422 {status REJECTED}
    slow                 POST /envelopes sleeps 12 s (longer than the 10 s exchange), then registers the envelope
    send_redirect        POST /envelopes answers 302 to /__redirect_target
    redirect             GET status answers 302 to /__redirect_target
    delay                GET status sleeps 3 s, then answers complete
    idrun                complete, with a 12-digit grouped run in a signer field
    idrun_escaped        complete, the same run in Devanagari digits, JSON-escaped on the wire
    unknown_key          complete, with an extra top-level key
    over_cap             complete, padded past 256 KB
    eicar_answer         complete, with the EICAR test string raw in the answer
    eicar_artefact       complete; the artefact carries the EICAR test string
    doc_sha_differs      complete, documentSha256 of other bytes
    artefact_sha_differs complete, artefactSha256 of other bytes
    signer_name_differs  complete, signer 1's name changed
    signer_extra         complete, one more signer
    side_swap            complete, the two signers' sides swapped
    redeliver_differs    complete, with a different artefact (after a landing: a differing re-delivery)
    wrong_request_ref    complete, naming another requestRef
    envelope_ref_differs complete, naming another envelopeRef
    contract_differs     complete, naming another contract
    method_differs       complete, signer 1's method changed
    artefact_over_cap    complete; the artefact is padded past 10 MB (its digest stated truly)
    artefact_not_pdf     complete; the artefact is not a PDF (its digest stated truly)
    body_stall           GET status sends its headers (Content-Length 1000) and ten bytes, then stalls 15 s
    cancel_refused       POST cancel answers 409 {status COMPLETED}
    cancel_error         POST cancel answers 500 {"error": "internal"}
    cancel_replay        POST cancel answers 200 with the creation answer (status ACCEPTED)
  `stub.status_hook` (a callable, or None) runs inside each status GET before it answers.
    GET  /__hits /__counts, POST /__reset, GET /health

Binds 127.0.0.1 on an OS-assigned port (never 8080-8093 or 8101-8110). Import it:
`stub = esign_provider_stub.Stub()` (`stub.base`, `stub.set(mode)`, `stub.hits()`, `stub.counts()`, `stub.stop()`), or
run it standalone: `python3 scripts/esign_provider_stub.py --port 0`.
"""
import argparse
import base64
import hashlib
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
CONTRACT = "helix.esign/1"
# a planted identifier-shaped run (grouped 4-4-4); the suite checks it never appears in Helix
IDRUN = "4831 7720 9154"


def b64sha(b):
    return base64.b64encode(hashlib.sha256(b).digest()).decode()


def _iso(dt=None):
    dt = dt or datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def synthetic_pdf(tag="", eicar=False):
    """A small, well-formed PDF carrying a signature dictionary (/Sig, /ByteRange) and no real certificate."""
    extra = ("% " + EICAR + "\n") if eicar else ""
    objs = [
        "<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] /SigFlags 3 >> >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Annots [4 0 R] >>",
        "<< /Type /Annot /Subtype /Widget /FT /Sig /T (Signature1) /Rect [0 0 0 0] /V 5 0 R /P 3 0 R >>",
        "<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached /ByteRange [0 10 20 30] "
        "/Contents <00> /M (D:20260101000000Z) /Reason (synthetic stub signature " + tag + ") >>",
    ]
    out = "%PDF-1.7\n" + extra
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out.encode("latin-1")))
        out += "%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out.encode("latin-1"))
    out += "xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += "%010d 00000 n \n" % off
    out += "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out.encode("latin-1")


class Stub:
    def __init__(self, host="127.0.0.1", port=0):
        if port in RESERVED:
            raise SystemExit("port %d is reserved for Helix's services and modules" % port)
        self.mode = "accept"
        self.envelopes = {}     # envelopeRef -> envelope
        self.by_key = {}        # Idempotency-Key -> envelopeRef
        self._hits = []
        self._counts = {}
        self.lock = threading.Lock()
        self.status_hook = None
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _send(self, status, obj=None, raw=None, ctype="application/json", headers=None):
                body = raw if raw is not None else (b"" if obj is None else json.dumps(obj).encode())
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the caller gave up first (the slow mode): its own timeout is what is under test

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _hit(self, kind, body=b""):
                with stub.lock:
                    stub._counts[kind] = stub._counts.get(kind, 0) + 1
                    stub._hits.append({"method": self.command, "path": self.path, "kind": kind,
                                       "idempotencyKey": self.headers.get("Idempotency-Key"),
                                       "authorization": self.headers.get("Authorization"),
                                       "bodySha256": hashlib.sha256(body).hexdigest(),
                                       "body": body.decode("utf-8", "replace") if len(body) < 400000 else None})

            def do_GET(self):
                p = self.path.split("?")[0]
                if p == "/health":
                    return self._send(200, {"status": "UP"})
                if p == "/__hits":
                    with stub.lock:
                        return self._send(200, list(stub._hits))
                if p == "/__counts":
                    with stub.lock:
                        return self._send(200, dict(stub._counts))
                if p == "/__redirect_target":
                    self._hit("redirect_target")
                    return self._send(200, {"contract": CONTRACT, "status": "COMPLETED"})
                parts = p.strip("/").split("/")
                if len(parts) >= 2 and parts[0] == "envelopes":
                    env = stub.envelopes.get(parts[1])
                    if len(parts) == 3 and parts[2] == "artefact":
                        self._hit("artefact")
                        if env is None:
                            return self._send(404, {"error": "no envelope"})
                        return self._send(200, raw=stub.artefact(env), ctype="application/pdf")
                    self._hit("status")
                    if env is None:
                        return self._send(404, {"error": "no envelope"})
                    mode = stub.mode
                    hook = stub.status_hook
                    if hook is not None:
                        hook()
                    if mode == "body_stall":
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", "1000")
                        self.end_headers()
                        try:
                            self.wfile.write(b'{"contract"')
                            self.wfile.flush()
                            time.sleep(15)
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                        self.close_connection = True
                        return None
                    if mode == "redirect":
                        return self._send(302, raw=b"", headers={"Location": stub.base + "/__redirect_target"})
                    if mode == "delay":
                        time.sleep(3)
                        mode = "complete"
                    raw = stub.status_answer(env, mode)
                    return self._send(200, raw=raw)
                return self._send(404, {"error": "unknown path"})

            def do_POST(self):
                p = self.path.split("?")[0]
                body = self._body()
                if p == "/__mode":
                    stub.mode = json.loads(body or b"{}").get("mode", "accept")
                    return self._send(200, {"mode": stub.mode})
                if p == "/__reset":
                    with stub.lock:
                        stub.envelopes.clear()
                        stub.by_key.clear()
                        stub._hits.clear()
                        stub._counts.clear()
                        stub.mode = "accept"
                    return self._send(200, {"reset": True})
                if p == "/envelopes":
                    self._hit("send", body)
                    req = json.loads(body or b"{}")
                    mode = stub.mode
                    if mode == "reject4xx":
                        return self._send(422, {"contract": CONTRACT, "requestRef": req.get("requestRef"),
                                                "status": "REJECTED", "reason": "the stub refuses this request"})
                    if mode == "send_redirect":
                        return self._send(302, raw=b"", headers={"Location": stub.base + "/__redirect_target"})
                    key = self.headers.get("Idempotency-Key")
                    if not key:   # the contract's idempotency is the header alone
                        return self._send(400, {"contract": CONTRACT, "requestRef": req.get("requestRef"),
                                                "status": "REJECTED", "reason": "Idempotency-Key is required"})
                    with stub.lock:
                        ref = stub.by_key.get(key)
                        if ref is None:
                            ref = "env-" + str(len(stub.envelopes) + 1)
                            stub.by_key[key] = ref
                            doc = base64.b64decode(req["document"]["bytesBase64"])
                            stub.envelopes[ref] = {"ref": ref, "requestRef": req.get("requestRef"), "doc": doc,
                                                   "signers": req.get("signers") or [], "artefactNo": 0}
                    if mode == "slow":
                        time.sleep(12)
                    return self._send(200, {"contract": CONTRACT, "requestRef": req.get("requestRef"),
                                            "envelopeRef": ref, "status": "ACCEPTED"})
                parts = p.strip("/").split("/")
                if len(parts) == 3 and parts[0] == "envelopes" and parts[2] == "cancel":
                    self._hit("cancel", body)
                    env = stub.envelopes.get(parts[1])
                    if env is None:
                        return self._send(404, {"error": "no envelope"})
                    mode = stub.mode
                    if mode == "cancel_refused":
                        return self._send(409, {"contract": CONTRACT, "requestRef": env["requestRef"],
                                                "envelopeRef": env["ref"], "status": "COMPLETED"})
                    if mode == "cancel_error":
                        return self._send(500, {"error": "internal"})
                    if mode == "cancel_replay":
                        return self._send(200, {"contract": CONTRACT, "requestRef": env["requestRef"],
                                                "envelopeRef": env["ref"], "status": "ACCEPTED"})
                    env["cancelled"] = True
                    return self._send(200, {"contract": CONTRACT, "requestRef": env["requestRef"],
                                            "envelopeRef": env["ref"], "status": "CANCELLED"})
                return self._send(404, {"error": "unknown path"})

        self.server = ThreadingHTTPServer((host, port), H)
        self.port = self.server.server_address[1]
        if self.port in RESERVED:
            self.server.server_close()
            raise SystemExit("the OS assigned a reserved port; retry")
        self.base = "http://127.0.0.1:%d" % self.port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def artefact(self, env):
        if self.mode == "eicar_artefact":
            return synthetic_pdf(env["ref"], eicar=True)
        if self.mode == "redeliver_differs":
            return synthetic_pdf(env["ref"] + "-again")
        if self.mode == "artefact_over_cap":
            return synthetic_pdf(env["ref"]) + b"%" + b"0" * (10 * 1024 * 1024 + 16) + b"\n"
        if self.mode == "artefact_not_pdf":
            return b"PK\x03\x04 not a PDF " + env["ref"].encode()
        return synthetic_pdf(env["ref"])

    def status_answer(self, env, mode):
        status = {"accept": "PENDING", "pending": "PENDING", "declined": "DECLINED", "expired": "EXPIRED"}.get(mode, "COMPLETED")
        signers = []
        for s in env["signers"]:
            signers.append({"seq": s.get("seq"), "name": s.get("name"), "side": s.get("side"),
                            "method": s.get("method"), "signedAt": _iso(), "providerSignerRef": "sig-%s" % s.get("seq")})
        a = {"contract": CONTRACT, "requestRef": env["requestRef"], "envelopeRef": env["ref"], "status": status,
             "documentSha256": b64sha(env["doc"]), "signers": signers}
        if status == "COMPLETED":
            a["artefactSha256"] = b64sha(self.artefact(env))
            a["completedAt"] = _iso()
        if mode == "idrun" and signers:
            signers[0]["providerSignerRef"] = "sig-1"
            signers[0]["name"] = signers[0]["name"] + " " + IDRUN
        elif mode == "idrun_escaped" and signers:
            # the same run in Devanagari digits; json.dumps writes them as \\u0966-style escapes
            signers[0]["providerSignerRef"] = "sig-1"
            signers[0]["name"] = signers[0]["name"] + " " + IDRUN.translate(str.maketrans("0123456789",
                                                                                       "\u0966\u0967\u0968\u0969\u096a\u096b\u096c\u096d\u096e\u096f"))
        elif mode == "unknown_key":
            a["certificateSerial"] = "abc"
        elif mode == "over_cap":
            a["padding"] = "x" * (300 * 1024)
        elif mode == "doc_sha_differs":
            a["documentSha256"] = b64sha(b"other bytes")
        elif mode == "artefact_sha_differs":
            a["artefactSha256"] = b64sha(b"other artefact")
        elif mode == "signer_name_differs" and signers:
            signers[0]["name"] = "Someone Else"
        elif mode == "signer_extra":
            signers.append({"seq": len(signers) + 1, "name": "Extra Signer", "side": "CUSTOMER",
                            "method": signers[0]["method"] if signers else "REMOTE_ONE_TIME_CODE",
                            "signedAt": _iso(), "providerSignerRef": "sig-x"})
        elif mode == "side_swap" and len(signers) >= 2:
            signers[0]["side"], signers[1]["side"] = signers[1]["side"], signers[0]["side"]
        elif mode == "wrong_request_ref":
            a["requestRef"] = "999"
        elif mode == "envelope_ref_differs":
            a["envelopeRef"] = env["ref"] + "-other"
        elif mode == "contract_differs":
            a["contract"] = "helix.esign/2"
        elif mode == "method_differs" and signers:
            signers[0]["method"] = "CERTIFICATE_TOKEN" if signers[0]["method"] != "CERTIFICATE_TOKEN" else "REMOTE_ONE_TIME_CODE"
        raw = json.dumps(a).encode()
        if mode == "eicar_answer":
            # the raw test string (not JSON-escaped): the scan reads it before any parse
            raw = raw[:-1] + (', "x": "' + EICAR + '"}').encode()
        return raw

    def set(self, mode):
        self.mode = mode

    def hits(self):
        with self.lock:
            return list(self._hits)

    def counts(self):
        with self.lock:
            return dict(self._counts)

    def reset(self):
        with self.lock:
            self.envelopes.clear()
            self.by_key.clear()
            self._hits.clear()
            self._counts.clear()
            self.mode = "accept"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()
    s = Stub(port=args.port)
    print("esign provider stub on", s.base, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()
