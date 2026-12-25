#!/usr/bin/env python3
"""
A CONTRACT STUB of the external data providers behind the connector hub (roadmap D3, docs/INTEGRATIONS.md §2d). No real
provider (MCA, CIBIL, CRILC, GSTN, an Account Aggregator, a litigation search, a rating agency, a news aggregator) is
reachable or licensed from this repository: this server speaks the hub's generic wire contract so the hub can be driven
end to end. Its data is FIXED, illustrative sample data derived from the subject's own identifiers — never a real
company's record.

One server stands in for any number of "providers": a provider is a PATH PREFIX. A provider registered with
baseUrl http://127.0.0.1:<port>/alpha and path /v1/mca is reached at POST /alpha/v1/mca; a second provider at
/beta/v1/mca is a different provider with its own mode and counters.

    POST /<prefix>/v1/<domain>    helix.external-data.request/1 -> helix.external-data.response/1 (domain one of
                                  mca, cibil, crilc, gstn, aa, litigation, rating, news, and the Theme U configured
                                  domains screening_rt, bh_cr_registry, bh_credit_bureau, bh_ekyc), answered per the
                                  prefix's mode:
                                    ok          FOUND with the domain's sample data (default)
                                    no_record   NO_RECORD (a stated absence)
                                    adverse     FOUND, with adverse facts (overdue / SMA-2 / a downgrade / pending suits)
                                    down        503 {"message": "..."}
                                    slow        sleeps 8 s, then answers ok (longer than a 5 s provider timeout)
                                    reject      422 {"message": "subject not found ..."}
                                    invalid     200 with a body that is not JSON
                                    badcontract 200 JSON speaking another contract
                                    eicar       FOUND, with the EICAR anti-virus test string in a text field
                                    match       FOUND; screening_rt returns one potential match (else as ok)
                                  Every answer carries providerReference "<DOMAIN>-<subject>-v<version>" (version 1
                                  unless set), so re-asking the same version is the same record (an idempotent replay),
                                  or the prefix's fixed reference when one is set (any length: a vendor's long case id).
                                  The reference never depends on a request-entered identifier (a CPR): like a real
                                  bureau, one reference can answer whoever was asked on, and the hub must tell them
                                  apart (it never reads the reference as the subject).
    POST /__mode                  {prefix, mode?, version?, delay?, reference?}  set a prefix's mode / record version /
                                  an answer delay in seconds (any mode; 0 clears it) — lets a suite hold calls in
                                  flight — / a fixed providerReference ("" clears it)
    GET  /__hits[?prefix=]        every request received: {prefix, domain, path, sha256 of the exact bytes, body}
    POST /__reset                 forget modes and hits
    GET  /health

Binds 127.0.0.1 by default (pass host for a second loopback address). Standalone, on an OS-assigned port:

    python3 scripts/external_data_stub.py --port 0

or import it: `stub = external_data_stub.Stub()` (a daemon thread; `stub.base`, `stub.set(prefix, mode=..)`,
`stub.hits(prefix)`, `stub.stop()`). Never on 8080-8093 or 8101-8110 (the shared stack and the built-in modules).
"""
import argparse
import hashlib
import json
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))
DOMAINS = ("mca", "cibil", "crilc", "gstn", "aa", "litigation", "rating", "news")
# Theme U: domains added as CONFIGURATION (EXTERNAL_DATA_DOMAIN records), answered with illustrative sample data in
# the shape each seeded record's fact paths name. A suite registering its own domain code may add it here at run time
# (`external_data_stub.EXTRA[code] = lambda subject, mode: {...}`).
THEME_U = ("screening_rt", "bh_cr_registry", "bh_credit_bureau", "bh_ekyc")
EXTRA = {}
# U3 lane e: synthetic provider WIRE shapes (scripts/external_data_wire_shapes.py registers them). A provider registered
# with path /wire/<shape> is reached at POST /<prefix>/wire/<shape> and answered by
# `WIRE[shape](request_json, mode, version, reference) -> (status, dict | bytes)`; down / slow / reject / invalid / eicar
# apply as on the canonical route, every other mode is the shape's own.
WIRE = {}
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def _read_body(handler):
    length = int(handler.headers.get("Content-Length", 0) or 0)
    if length:
        return handler.rfile.read(length)
    if "chunked" not in (handler.headers.get("Transfer-Encoding") or "").lower():
        return b""
    buf = bytearray()
    while True:
        line = handler.rfile.readline()
        if not line:
            break
        try:
            size = int(line.strip().split(b";", 1)[0], 16)
        except ValueError:
            break
        if size == 0:
            handler.rfile.readline()
            break
        buf.extend(handler.rfile.read(size))
        handler.rfile.readline()
    return bytes(buf)


def _subject_key(subject):
    for k in ("cin", "registrationNo", "pan", "gstin", "consentHandle", "cpsReference", "legalName", "crNumber", "cpr"):
        v = subject.get(k)
        if v:
            return "".join(ch for ch in str(v) if ch.isalnum())[:24].upper()
    return "UNKNOWN"


def _months_back(n):
    d = date.today().replace(day=1)
    out = []
    for _ in range(n):
        d = (d - timedelta(days=1)).replace(day=1)
        out.append(d)
    return out


def sample(domain, subject, mode):
    """The domain's FOUND data for a subject (illustrative, deterministic per subject)."""
    name = subject.get("legalName") or "Sample Subject Pvt Ltd"
    adverse = mode == "adverse"
    eicar = EICAR if mode == "eicar" else None
    today = date.today()
    if domain == "mca":
        return {"company": {"cin": subject.get("cin") or subject.get("registrationNo") or "U27100MH2009PTC000001",
                            "legalName": (name + " Industries") if adverse else name, "status": "ACTIVE",
                            "dateOfIncorporation": "2009-04-01",
                            "registeredAddress": "Plot 12, MIDC Taloja, Navi Mumbai 410208",
                            "authorisedCapital": 500000000, "paidUpCapital": 320000000, "currency": "INR",
                            "lastAgmDate": "2025-09-28", "lastBalanceSheetDate": "2025-03-31",
                            "directors": [{"din": "01234567", "name": "A. Sharma", "designation": "Managing Director",
                                           "appointedOn": "2009-04-01"},
                                          {"din": "07654321", "name": "R. Iyer", "designation": "Director",
                                           "appointedOn": "2014-07-15"}]},
                "charges": [{"chargeId": "100231", "holder": "State Bank of India", "amount": 300000000, "currency": "INR",
                             "status": "OPEN", "createdOn": "2019-06-15", "assets": "Plot 12, MIDC Taloja"},
                            {"chargeId": "100877", "holder": "HDFC Bank Limited", "amount": 120000000, "currency": "INR",
                             "status": "SATISFIED", "createdOn": "2016-02-10", "satisfiedOn": "2021-03-31"}]}
    if domain == "cibil":
        return {"rank": "CMR-7" if adverse else "CMR-4", "score": 612 if adverse else 742, "scoreModel": "CMR",
                "enquiriesLast12m": 6 if adverse else 2, "wilfulDefaulter": False, "suitFiled": adverse,
                "facilities": [{"lender": "State Bank of India", "facilityType": "Term loan", "sanctioned": 300000000,
                                "outstanding": 240000000, "overdue": 18000000 if adverse else 0, "currency": "INR",
                                "dpd": 45 if adverse else 0, "assetClassification": "SMA-1" if adverse else "STANDARD"},
                               {"lender": "Axis Bank", "facilityType": "Cash credit", "sanctioned": 150000000,
                                "outstanding": 110000000, "overdue": 0, "currency": "INR", "dpd": 0,
                                "assetClassification": "STANDARD"}]}
    if domain == "crilc":
        return {"exposures": [{"lender": "State Bank of India", "fundBased": 240000000, "nonFundBased": 50000000,
                               "currency": "INR", "smaStatus": "SMA-2" if adverse else "STANDARD",
                               "assetClassification": "STANDARD", "reportedOn": (today - timedelta(days=20)).isoformat()},
                              {"lender": "Axis Bank", "fundBased": 110000000, "nonFundBased": 0, "currency": "INR",
                               "smaStatus": "STANDARD", "assetClassification": "STANDARD",
                               "reportedOn": (today - timedelta(days=20)).isoformat()}],
                "wilfulDefaulter": False, "nonCooperative": False}
    if domain == "gstn":
        returns = []
        for i, m in enumerate(_months_back(12)):
            due = (m.replace(day=28) + timedelta(days=4)).replace(day=20)
            filed = due + timedelta(days=9) if i == 3 else due - timedelta(days=2)
            returns.append({"period": m.strftime("%Y-%m"), "returnType": "GSTR-3B", "filedOn": filed.isoformat(),
                            "dueOn": due.isoformat(), "taxableTurnover": 40000000, "taxPaid": 7200000, "currency": "INR"})
        return {"gstin": subject.get("gstin") or "27AABCU9603R1ZM", "legalName": name, "status": "ACTIVE",
                "returns": returns}
    if domain == "aa":
        months = _months_back(12)
        return {"consentHandle": subject.get("consentHandle") or "consent-unknown", "fipName": "Sample Bank (FIP)",
                "accountRef": "XXXXXX4321", "accountType": "CURRENT", "currency": "INR",
                "periodFrom": months[-1].isoformat(), "periodTo": (months[0].replace(day=28)).isoformat(),
                "summary": {"openingBalance": 21000000, "closingBalance": 23500000, "totalCredits": 300000000,
                            "totalDebits": 297500000, "creditCount": 610, "debitCount": 980,
                            "inwardBounces": 3 if adverse else 0, "outwardBounces": 0, "averageBalance": 22000000},
                "monthly": [{"month": m.strftime("%Y-%m"), "credits": 25000000, "debits": 24800000,
                             "closingBalance": 22000000} for m in months]}
    if domain == "litigation":
        cases = [{"caseNumber": "CS/1123/2024", "court": "Bombay High Court", "filedOn": "2024-05-14",
                  "role": "RESPONDENT", "caseType": "Commercial suit", "status": "PENDING", "amountClaimed": 45000000,
                  "currency": "INR", "nextHearing": (today + timedelta(days=40)).isoformat(),
                  "summary": eicar or "Supplier claims unpaid invoices; the subject disputes the quantity delivered."},
                 {"caseNumber": "ARB/77/2021", "court": "Arbitral tribunal, Mumbai", "filedOn": "2021-02-01",
                  "role": "PETITIONER", "caseType": "Arbitration", "status": "DISPOSED", "amountClaimed": 8000000,
                  "currency": "INR"}]
        if adverse:
            cases.append({"caseNumber": "IA/552/2025", "court": "NCLT Mumbai", "filedOn": "2025-08-02",
                          "role": "RESPONDENT", "caseType": "Insolvency petition (Section 9)", "status": "PENDING",
                          "amountClaimed": 62000000, "currency": "INR"})
        return {"cases": cases}
    if domain == "rating":
        return {"ratings": [{"agency": "CRISIL", "instrument": "Long-term bank facilities",
                             "rating": "BBB+" if adverse else "A-", "outlook": "NEGATIVE" if adverse else "STABLE",
                             "action": "DOWNGRADE" if adverse else "REAFFIRMED",
                             "ratedOn": (today - timedelta(days=60)).isoformat(), "amount": 450000000, "currency": "INR"}]}
    if domain == "news":
        return {"items": [{"headline": eicar or f"{name} commissions a second production line",
                           "publisher": "Sample Business Wire", "publishedOn": (today - timedelta(days=4)).isoformat(),
                           "url": "https://news.example.invalid/1", "sentiment": 0.4, "category": "BUSINESS"},
                          {"headline": f"Regulator seeks disclosures from {name}", "publisher": "Sample Daily",
                           "publishedOn": (today - timedelta(days=9)).isoformat(), "url": "https://news.example.invalid/2",
                           "sentiment": -0.6 if adverse else -0.35, "category": "ADVERSE"}]}
    if domain == "screening_rt":
        # "ok" screens clean (no matches); "adverse" / "match" return one potential match.
        hit = mode in ("adverse", "match")
        return {"screenedName": name, "lists": ["UN", "OFAC", "EU", "LOCAL"],
                "matches": [{"list": "OFAC", "name": name.upper() + " TRADING", "score": 0.91, "risk": "HIGH",
                             "fields": ["name", "country"]}] if hit else []}
    if domain == "bh_cr_registry":
        return {"registration": {"crNumber": subject.get("crNumber") or "12345-1", "legalName": name,
                                 "status": "STRUCK_OFF" if adverse else "ACTIVE", "registeredOn": "2014-03-02",
                                 "expiresOn": (today + timedelta(days=200)).isoformat()},
                "capital": {"paidUp": 2500000, "currency": "BHD"}}
    if domain == "bh_credit_bureau":
        return {"report": {"score": 512 if adverse else 701, "band": "D" if adverse else "B", "enquiriesLast12m": 5 if adverse else 1,
                           "overdueAmount": 42000 if adverse else 0, "currency": "BHD", "defaultsLast24m": 1 if adverse else 0}}
    if domain == "bh_ekyc":
        return {"verification": {"result": "NO_MATCH" if adverse else "MATCH", "cprStatus": "VALID",
                                 "cardExpiresOn": (today + timedelta(days=700)).isoformat()}}
    if domain in EXTRA:
        return EXTRA[domain](subject, mode)
    return {}


class Stub:
    """The stub server. One instance per suite; every provider is a path prefix on it."""

    def __init__(self, host="127.0.0.1", port=0):
        self.lock = threading.Lock()
        self.modes = {}
        self.versions = {}
        self.delays = {}
        self.references = {}
        self.records = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "ExternalDataStub/1"

            def log_message(self, fmt, *args):
                pass

            def _send(self, status, obj=None, raw=None, ctype="application/json"):
                data = raw if raw is not None else json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.startswith("/health"):
                    return self._send(200, {"status": "ok"})
                if self.path.startswith("/__hits"):
                    prefix = None
                    if "prefix=" in self.path:
                        prefix = self.path.split("prefix=", 1)[1].split("&", 1)[0]
                    with stub.lock:
                        rows = [r for r in stub.records if prefix is None or r["prefix"] == prefix]
                    return self._send(200, rows)
                return self._send(404, {"message": "not a stub path"})

            def do_POST(self):
                body = _read_body(self)
                if self.path.startswith("/__mode"):
                    req = json.loads(body.decode() or "{}")
                    with stub.lock:
                        if "mode" in req:
                            stub.modes[req["prefix"]] = req["mode"]
                        if "version" in req:
                            stub.versions[req["prefix"]] = int(req["version"])
                        if "delay" in req:
                            stub.delays[req["prefix"]] = float(req["delay"])
                        if "reference" in req:
                            stub._set_reference(req["prefix"], req["reference"])
                    return self._send(200, {"ok": True})
                if self.path.startswith("/__reset"):
                    stub.reset()
                    return self._send(200, {"ok": True})
                parts = [p for p in self.path.split("?", 1)[0].split("/") if p]
                if len(parts) >= 3 and parts[-2] == "wire" and parts[-1] in WIRE:
                    prefix = "/".join(parts[:-2])
                    shape = parts[-1]
                    try:
                        req = json.loads(body.decode() or "{}")
                    except ValueError:
                        req = {}
                    rec = {"prefix": prefix, "domain": "wire:" + shape, "path": self.path,
                           "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body), "body": req,
                           "raw": body.decode("utf-8", "replace")}

                    def wsend(status, raw, ctype="application/json"):
                        # the sha256 of the EXACT bytes answered, so a suite can compare the hub's evidence with them
                        with stub.lock:
                            rec["response_sha256"] = hashlib.sha256(raw).hexdigest()
                            rec["response_status"] = status
                        return self._send(status, raw=raw, ctype=ctype)
                    with stub.lock:
                        stub.records.append(rec)
                        mode = stub.modes.get(prefix, "ok")
                        version = stub.versions.get(prefix, 1)
                        delay = stub.delays.get(prefix, 0.0)
                        reference = stub.references.get(prefix)
                    if delay > 0:
                        time.sleep(delay)
                    if mode == "down":
                        return wsend(503, json.dumps({"message": "provider maintenance window (contract stub)"}).encode())
                    if mode == "reject":
                        return wsend(422, json.dumps({"message": "subject not found: the identifier sent is not on the provider's register"}).encode())
                    if mode == "invalid":
                        return wsend(200, b"<html>gateway error page</html>", ctype="text/html")
                    if mode == "slow":
                        time.sleep(8)
                    status, out = WIRE[shape](req, mode, version, reference)
                    if isinstance(out, (bytes, bytearray)):
                        return wsend(status, bytes(out))
                    text = json.dumps(out)
                    if mode == "eicar":
                        text = text.replace(EICAR.replace("\\", "\\\\"), EICAR)
                    return wsend(status, text.encode())
                if len(parts) < 3 or parts[-2] != "v1" or parts[-1] not in DOMAINS + THEME_U + tuple(EXTRA):
                    return self._send(404, {"message": "no such provider path: " + self.path})
                prefix = "/".join(parts[:-2])
                domain = parts[-1]
                try:
                    req = json.loads(body.decode() or "{}")
                except ValueError:
                    req = {}
                with stub.lock:
                    stub.records.append({"prefix": prefix, "domain": domain, "path": self.path,
                                         "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body), "body": req})
                    mode = stub.modes.get(prefix, "ok")
                    version = stub.versions.get(prefix, 1)
                    delay = stub.delays.get(prefix, 0.0)
                    reference = stub.references.get(prefix)
                if delay > 0:
                    time.sleep(delay)
                if mode == "down":
                    return self._send(503, {"message": "provider maintenance window (contract stub)"})
                if mode == "reject":
                    return self._send(422, {"message": "subject not found: the identifier sent is not on the provider's register"})
                if mode == "invalid":
                    return self._send(200, raw=b"<html>gateway error page</html>", ctype="text/html")
                if mode == "slow":
                    time.sleep(8)
                subject = req.get("subject") or {}
                key = _subject_key(subject)
                out = {"contract": "helix.external-data.response/1" if mode != "badcontract" else "vendor.native/7",
                       "domain": domain.upper(), "requestId": req.get("requestId"),
                       "providerReference": reference or f"{domain.upper()}-{key}-v{version}",
                       "asOf": date.today().isoformat(), "status": "NO_RECORD" if mode == "no_record" else "FOUND"}
                if mode != "no_record":
                    out["data"] = sample(domain, subject, mode)
                if mode == "eicar":
                    # the test string's raw bytes (JSON would escape its backslash): what a scanner must catch
                    text = json.dumps(out).replace(EICAR.replace("\\", "\\\\"), EICAR)
                    return self._send(200, raw=text.encode())
                return self._send(200, out)

        self.srv = ThreadingHTTPServer((host, port), Handler)
        self.host = host
        self.port = self.srv.server_address[1]
        if self.port in RESERVED:
            self.srv.server_close()
            raise SystemExit(f"port {self.port} belongs to the shared stack or the built-in modules; pick another")
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://{self.host}:{self.port}"

    def set(self, prefix, mode=None, version=None, delay=None, reference=None):
        with self.lock:
            if mode is not None:
                self.modes[prefix] = mode
            if version is not None:
                self.versions[prefix] = int(version)
            if delay is not None:
                self.delays[prefix] = float(delay)
            if reference is not None:
                self._set_reference(prefix, reference)

    def _set_reference(self, prefix, reference):
        """A fixed providerReference for every answer of the prefix ("" clears it; the caller holds the lock)."""
        if reference:
            self.references[prefix] = str(reference)
        else:
            self.references.pop(prefix, None)

    def hits(self, prefix=None, domain=None):
        with self.lock:
            return [r for r in self.records if (prefix is None or r["prefix"] == prefix)
                    and (domain is None or r["domain"] == domain)]

    def reset(self):
        with self.lock:
            self.modes.clear()
            self.versions.clear()
            self.delays.clear()
            self.references.clear()
            self.records.clear()

    def stop(self):
        try:
            self.srv.shutdown()
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    if a.port in RESERVED:
        raise SystemExit(f"port {a.port} belongs to the shared stack or the built-in modules; pick another")
    stub = Stub(a.host, a.port)
    print(f"external data provider contract stub on {stub.base} — POST /<prefix>/v1/<domain>", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        stub.stop()


if __name__ == "__main__":
    main()
