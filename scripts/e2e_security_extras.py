#!/usr/bin/env python3
"""
Theme R security extras — e2e: password-protected PDF export, keyed tokenisation, portal CAPTCHA and step-up.

Needs the shared stack (gateway :8080, config-service :8081) and the built counterparty-service jar. It boots ONE
private counterparty-service on an OS-assigned port (never 8080-8093 / 8101-8110), on its own empty data directory,
with a tokenisation key and the built-in CAPTCHA, reading the shared config-service. Every change to the shared
LOGIN_POLICY is restored before it exits.

Proves:
  1. protected export: X-Actor missing 400, a system / API-client principal 403; a person gets the password ONCE in
     the POST body (no-store) and NOWHERE else (not in a header, not in the download URL, not in the audit trail);
     the file is fetched once, by that person only (another person 403, a second fetch 404); it is an AES-256
     encrypted PDF that opens with that password and not without it, carries the watermark, and the stored
     original's bytes and SHA-256 are unchanged; a non-PDF is 409;
 1b. protected export caps: one person holds at most 3 waiting exports (a 4th is 409 PROTECTED_EXPORT_LIMIT in a plain
     sentence), the same document again replaces that person's earlier copy (its id then 404s), another person is
     unaffected, and a download frees the slot;
 1c. protected export byte budget (the private counterparty-service, booted with a 1 MiB budget): a request the
     budget cannot take is refused 409 PROTECTED_EXPORT_BUSY in a plain sentence BEFORE any copy is made (the
     pre-check's estimate from the stored size, told apart from the final check only by its "needs about" wording),
     a refused prepare of another document leaves the person's waiting copy downloadable, and preparing the same
     document again replaces the earlier copy without counting it against the budget. The same-document refusal
     ordering (every cap checked before the replaced copy is removed, so a refused RE-prepare keeps the earlier copy)
     has no sequential e2e: the replaced copy is not counted against any cap, so that refusal needs a concurrent
     prepare;
  2. tokenisation: with no key the export is refused 409 TOKENISATION_KEY_NOT_SET (never the clear value); with a
     key every identifier is `tok_<domain>_<hex>`, equal to HMAC-SHA256(key, DOMAIN 0x00 VALUE) recomputed here,
     identical across two exports (deterministic), different across domains for the same text and different under
     another key; no clear identifier appears in the extract; undeclared fields are absent; only a person holding
     tokenised-export takes it (RM 403, system 403, no X-Actor 400); the act is audited with the key's fingerprint,
     never a value;
  3. CAPTCHA: the shipped provider `none` asks nothing (required false, writes unchanged); the built-in provider
     refuses a write with no answer, a wrong answer, a replayed answer and an answer issued for another link (400),
     accepts the right one, and its challenge carries no URL and loads no script;
  4. step-up (OFF as shipped): with the governed policy listing tokenised-export, a person without a recent
     re-authentication is 403 STEP_UP_REQUIRED; POST /config/api/auth/step-up (the password again) answers a
     fresh token carrying the time, the old token is signed out, and through the gateway the stepped-up token
     passes the guard while a forged X-Helix-Step-Up-At header on a plain token does not; a wrong step-up password
     is 401 and on the sign-in log;
  5. step-up on gates that resolve roles outside ActorDirectory.require: a policy listing a service-only door
     (application-lifecycle) is refused 400; with limit-release and report-dataset-export listed, limit-service's
     release and the BI dataset-rows read are 403 STEP_UP_REQUIRED without a re-authentication and pass after
     POST /config/api/auth/step-up, while the declared-SERVICE Power BI reader still reads the rows; the shipped
     policy is restored (and left to propagate) before the suite ends.
"""
import base64
import hashlib
import hmac
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW = os.environ.get("HELIX_GATEWAY_URL", "http://localhost:8080").rstrip("/")
CONFIG_URL = os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081").rstrip("/")
JAR = ROOT / "counterparty-service" / "target" / "counterparty-service.jar"
KEY = "e2e-tokenisation-key-" + hashlib.sha256(str(time.time()).encode()).hexdigest()[:24]
PASSWORD = "Helix@2026"
OFFICER = "compliance.officer"
PASS, FAIL = 0, 0
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def raw(method, url, data=None, headers=None, timeout=60):
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def call(method, url, body=None, actor=None, token=None, headers=None):
    h = {"Content-Type": "application/json"}
    if actor is not None:
        h["X-Actor"] = actor
    if token:
        h["Authorization"] = "Bearer " + token
    h.update(headers or {})
    st, b, hd = raw(method, url, json.dumps(body).encode() if body is not None else None, h)
    txt = b.decode(errors="replace")
    try:
        return st, (json.loads(txt) if txt else None), hd
    except Exception:
        return st, txt, hd


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:400]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}")
        sys.exit(1)
    return b


def msg(b):
    return str(b.get("message") or b.get("error") or b) if isinstance(b, dict) else str(b)


def tiny_pdf(text, filler=0):
    """A small, valid one-page PDF built by hand (offsets computed). ``filler`` pads the page's content stream with
    about that many bytes of content-stream comments (random hex, so the stored size is what it says; the watermark
    and the encryption keep the stream verbatim)."""
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode()
    if filler > 0:
        stream += b"\n" + b"".join(b"% " + os.urandom(48).hex().encode() + b"\n" for _ in range(filler // 99))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for o in offs:
        out.write(f"{o:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def expected_token(key, domain, value):
    v = value.strip().upper()
    mac = hmac.new(key.encode(), (domain.upper() + "\x00" + v).encode(), hashlib.sha256).digest()
    return f"tok_{domain.lower()}_{mac[:16].hex()}"


def login(user, pw=PASSWORD):
    st, b, _ = call("POST", GW + "/config/api/auth/login", {"username": user, "password": pw})
    return must(st, b, f"login {user}")["token"]


def put_policy(payload):
    st, rec, _ = call("POST", GW + "/config/api/masters/LOGIN_POLICY", {"recordKey": "DEFAULT", "payload": payload},
                      actor="config.admin")
    rec = must(st, rec, "propose LOGIN_POLICY")
    must(*call("POST", GW + f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")[:2], "approve")


def section_protected_export():
    print("== 1. password-protected PDF export ==")
    base = GW + "/counterparty/api/documents"
    pdf = tiny_pdf("CONFIDENTIAL e2e sanction letter")
    st, doc, _ = call("POST", base, {"subjectType": "Application", "subjectRef": "E2E-SEC-" + str(int(time.time())),
                                     "filename": "sanction-letter.pdf", "contentType": "application/pdf",
                                     "contentBase64": base64.b64encode(pdf).decode()}, actor="rm.user")
    doc = must(st, doc, "store pdf")
    did = doc["id"]
    st, b, _ = call("POST", f"{base}/{did}/protected-export")
    check("no X-Actor is 400", st == 400, (st, msg(b)))
    st, b, _ = call("POST", f"{base}/{did}/protected-export", actor="system.batch")
    check("a system principal is 403", st == 403, (st, msg(b)))
    st, b, hd = call("POST", f"{base}/{did}/protected-export", actor=OFFICER)
    b = must(st, b, "prepare protected export")
    pw, eid = b["password"], b["exportId"]
    check("the password is answered once, in the body, with no-store", len(pw) >= 16 and "no-store" in str(hd.get("Cache-Control", "")), hd)
    check("the password is in no response header", all(pw not in str(v) for v in hd.values()))
    check("the download link does not carry the password", pw not in b["download"] and eid in b["download"], b["download"])
    check("AES-256 stated; the original's SHA-256 quoted", b.get("encryption") == "AES-256" and b.get("originalSha256") == doc["sha256"], b)
    st, other, _ = raw("GET", f"{base}/protected-exports/{eid}", headers={"X-Actor": "rm.user"})
    check("another person cannot fetch it (403)", st == 403, st)
    st, f, fh = raw("GET", f"{base}/protected-exports/{eid}", headers={"X-Actor": OFFICER})
    check("the requester fetches it once", st == 200 and f.startswith(b"%PDF") and fh.get("X-Protection") == "PASSWORD_AES_256", (st, fh))
    st2, _, _ = raw("GET", f"{base}/protected-exports/{eid}", headers={"X-Actor": OFFICER})
    check("a second fetch is 404 (one-time)", st2 == 404, st2)
    if st == 200:
        import pypdf
        r = pypdf.PdfReader(io.BytesIO(f))
        check("the file is encrypted", r.is_encrypted)
        check("... and does not open without the password", r.decrypt("") == 0 or r.decrypt("") == pypdf.PasswordType.NOT_DECRYPTED)
        r = pypdf.PdfReader(io.BytesIO(f))
        ok = r.decrypt(pw)
        check("... opens with the password (as the user)", ok != pypdf.PasswordType.NOT_DECRYPTED, ok)
        text = "".join(p.extract_text() or "" for p in r.pages)
        check("the page carries the content and the watermark", "CONFIDENTIAL" in text and "Copy issued to" in text, text[:200])
        enc = r.trailer["/Encrypt"]
        check("AES-256 (V 5)", int(enc.get("/V", 0)) == 5, dict(enc))
    st, orig, oh = raw("GET", f"{base}/{did}", headers={"X-Actor": OFFICER})
    check("the stored original is byte-identical", st == 200 and orig == pdf and oh.get("X-Document-Sha256") == doc["sha256"])
    st, trail, _ = call("GET", GW + f"/counterparty/api/audit/subject?type=StoredDocument&id={did}")
    blob = json.dumps(trail)
    check("the export is audited (prepared + downloaded)", "DOCUMENT_PROTECTED_EXPORT_PREPARED" in blob and "DOCUMENT_PROTECTED_EXPORT_DOWNLOADED" in blob, blob[:200])
    check("the password is not in the audit trail", pw not in blob)
    log = Path("/tmp/helix-counterparty-service.log")
    if log.exists():
        check("the password is not in the service log", pw not in log.read_text(errors="replace"))
    st, txt, _ = call("POST", base, {"subjectType": "Application", "subjectRef": "E2E-SEC-TXT", "filename": "note.txt",
                                     "contentType": "text/plain", "contentBase64": base64.b64encode(b"plain note").decode()}, actor="rm.user")
    txt = must(st, txt, "store txt")
    st, b, _ = call("POST", f"{base}/{txt['id']}/protected-export", actor=OFFICER)
    check("a non-PDF is 409", st == 409, (st, msg(b)))
    section_protected_export_caps(base)


def section_protected_export_caps(base):
    """e-security #5: one person may hold at most 3 waiting protected exports (shipped
    helix.dms.protected-export.max-pending-per-person); the same document again REPLACES their earlier copy."""
    print("== 1b. protected export: per-person cap ==")
    stamp = str(int(time.time() * 1000))
    person = "e2e.pex." + stamp   # a person no other run or suite holds an export for (unknown name = a person)
    docs = []
    for i in range(4):
        st, d, _ = call("POST", base, {"subjectType": "Application", "subjectRef": f"E2E-PEX-{stamp}-{i}",
                                       "filename": f"cap-{i}.pdf", "contentType": "application/pdf",
                                       "contentBase64": base64.b64encode(tiny_pdf(f"CAP PROBE {i}")).decode()}, actor="rm.user")
        docs.append(must(st, d, f"store cap pdf {i}")["id"])
    waiting = {}
    for i in range(3):
        st, b, _ = call("POST", f"{base}/{docs[i]}/protected-export", actor=person)
        b = must(st, b, f"prepare protected export {i}")
        waiting[docs[i]] = b["exportId"]
    check("a person prepares 3 protected exports", len(waiting) == 3, waiting)
    first = waiting[docs[0]]
    st, b, _ = call("POST", f"{base}/{docs[0]}/protected-export", actor=person)
    check("the same document again is accepted at the cap (it replaces, it does not add)", st == 200, (st, msg(b)))
    if st == 200:
        waiting[docs[0]] = b["exportId"]
    st, _, _ = raw("GET", f"{base}/protected-exports/{first}", headers={"X-Actor": person})
    check("... and the replaced export id is no longer served (404)", st == 404, st)
    st, b, _ = call("POST", f"{base}/{docs[3]}/protected-export", actor=person)
    check("a 4th waiting export for the same person is refused 409 PROTECTED_EXPORT_LIMIT",
          st == 409 and "PROTECTED_EXPORT_LIMIT" in msg(b), (st, msg(b)))
    check("... in one plain sentence naming the cap (no stack, no JSON)",
          isinstance(b, dict) and "waiting to be downloaded" in msg(b) and "{" not in msg(b), msg(b))
    st, b, _ = call("POST", f"{base}/{docs[3]}/protected-export", actor=OFFICER)
    check("the cap is per person: another person still prepares one", st == 200, (st, msg(b)))
    if st == 200:
        raw("GET", f"{base}/protected-exports/{b['exportId']}", headers={"X-Actor": OFFICER})
    st, f, _ = raw("GET", f"{base}/protected-exports/{waiting.pop(docs[1])}", headers={"X-Actor": person})
    check("downloading one frees a slot", st == 200 and f.startswith(b"%PDF"), st)
    st, b, _ = call("POST", f"{base}/{docs[3]}/protected-export", actor=person)
    check("... after which the 4th document is accepted", st == 200, (st, msg(b)))
    if st == 200:
        waiting[docs[3]] = b["exportId"]
    for eid in waiting.values():   # leave nothing waiting on the shared instance
        raw("GET", f"{base}/protected-exports/{eid}", headers={"X-Actor": person})


def section_protected_export_budget(pbase):
    """e-security #5 follow-up: on the private counterparty-service (helix.dms.protected-export.max-held-bytes =
    1 MiB) a request the byte budget cannot take is refused before a copy is made, a refused prepare of another
    document leaves the person's waiting copy downloadable, and a same-document replacement is not counted against
    the budget. (A refused RE-prepare of the same document keeping the earlier copy is not driven here: the replaced
    copy is excluded from every cap, so that refusal is reachable only through a concurrent prepare.)"""
    print("== 1c. protected export: byte budget (private instance, 1 MiB) ==")
    base = pbase + "/api/documents"
    stamp = str(int(time.time() * 1000))
    a, b_ = "e2e.pexb.a." + stamp, "e2e.pexb.b." + stamp   # unknown names = persons, on an empty instance

    def store(name, filler):
        st, d, _ = call("POST", base, {"subjectType": "Application", "subjectRef": f"E2E-PEXB-{stamp}",
                                       "filename": name, "contentType": "application/pdf",
                                       "contentBase64": base64.b64encode(tiny_pdf(name, filler)).decode()}, actor="rm.user")
        return must(st, d, f"store {name}")["id"]

    x = store("budget-x.pdf", 300_000)   # ~0.29 MB
    y = store("budget-y.pdf", 600_000)   # ~0.57 MB  (x + y fit in 1 MiB; x + y + z, or x twice + y, do not)
    z = store("budget-z.pdf", 200_000)   # ~0.19 MB
    st, bx, _ = call("POST", f"{base}/{x}/protected-export", actor=a)
    a1 = must(st, bx, "prepare x for a")["exportId"]
    st, by, _ = call("POST", f"{base}/{y}/protected-export", actor=b_)
    b1 = must(st, by, "prepare y for b")["exportId"]
    st, bz, _ = call("POST", f"{base}/{z}/protected-export", actor=a)
    check("a copy the held-bytes budget cannot take is refused 409 PROTECTED_EXPORT_BUSY",
          st == 409 and "PROTECTED_EXPORT_BUSY" in msg(bz), (st, msg(bz)))
    check("... before any copy is made (the estimate from the stored size), in one plain sentence",
          isinstance(bz, dict) and "needs about" in msg(bz) and "try again" in msg(bz) and "{" not in msg(bz), msg(bz))
    st, f, _ = raw("GET", f"{base}/protected-exports/{a1}", headers={"X-Actor": a})
    check("a refused prepare of another document leaves the person's waiting copy downloadable",
          st == 200 and f.startswith(b"%PDF"), st)
    st, bx, _ = call("POST", f"{base}/{x}/protected-export", actor=a)
    a2 = must(st, bx, "prepare x again for a")["exportId"]
    st, bx, _ = call("POST", f"{base}/{x}/protected-export", actor=a)
    check("the same document again is accepted with the budget nearly full (the replaced copy is not counted)",
          st == 200, (st, msg(bx)))
    a3 = bx.get("exportId") if st == 200 and isinstance(bx, dict) else None
    st, _, _ = raw("GET", f"{base}/protected-exports/{a2}", headers={"X-Actor": a})
    check("... and the copy it replaced is no longer served (404)", st == 404, st)
    for eid, who in ((a3, a), (b1, b_)):   # leave nothing waiting
        if eid:
            raw("GET", f"{base}/protected-exports/{eid}", headers={"X-Actor": who})


def section_tokenisation(pbase):
    print("== 2. keyed tokenisation ==")
    st, b, _ = call("GET", GW + "/counterparty/api/privacy/test-data/counterparties", actor=OFFICER)
    check("with no key configured the export is refused 409 TOKENISATION_KEY_NOT_SET",
          st == 409 and "TOKENISATION_KEY_NOT_SET" in msg(b), (st, msg(b)))
    cps = []
    for name, pan, reg in (("Tokenise Alpha Steel Pvt Ltd", "AAAPA1234A", "U27100MH2009PTC111111"),
                           ("Tokenise Beta Foods Ltd", "BBBPB5678B", "AAAPA1234A")):
        st, cp, _ = call("POST", pbase + "/api/counterparties", {
            "legalName": name, "legalForm": "PRIVATE_LTD", "registrationNo": reg, "pan": pan,
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
            "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
        cps.append(must(st, cp, f"create {name}"))
    url = pbase + "/api/privacy/test-data/counterparties"
    st, b, _ = call("GET", url)
    check("no X-Actor is 400", st == 400, (st, msg(b)))
    st, b, _ = call("GET", url, actor="rm.user")
    check("an RM is 403", st == 403, (st, msg(b)))
    st, b, _ = call("GET", url, actor="system.batch")
    check("a system principal is 403", st == 403, (st, msg(b)))
    st, x1, h1 = call("GET", url, actor=OFFICER)
    x1 = must(st, x1, "export 1")
    st, x2, _ = call("GET", url, actor="dpo.officer")
    x2 = must(st, x2, "export 2")
    check("no-store on the extract", "no-store" in str(h1.get("Cache-Control", "")), h1)
    check("deterministic: two exports give identical rows", x1["rows"] == x2["rows"] and x1["keyId"] == x2["keyId"])
    rows = {r["reference"]: r for r in x1["rows"]}
    a = next(r for r in x1["rows"] if r["pan"] == expected_token(KEY, "PAN", "AAAPA1234A")) if x1["rows"] else {}
    check("a token is HMAC-SHA256(key, DOMAIN 0x00 VALUE), recomputed here", bool(a), [r.get("pan") for r in x1["rows"]])
    check("reference and name are tokens too",
          a.get("reference") == expected_token(KEY, "CPREF", cps[0]["reference"])
          and a.get("legalName") == expected_token(KEY, "LEGALNAME", cps[0]["legalName"]), a)
    b_row = next((r for r in x1["rows"] if r["reference"] == expected_token(KEY, "CPREF", cps[1]["reference"])), {})
    check("domain separation: the same text as a PAN and as a registration no. gives different tokens",
          b_row.get("registrationNo") and b_row["registrationNo"] != a.get("pan"), (b_row.get("registrationNo"), a.get("pan")))
    check("another key gives another token", expected_token(KEY + "x", "PAN", "AAAPA1234A") != a.get("pan"))
    blob = json.dumps(x1)
    clear = [v for c in cps for v in (c["legalName"], c["reference"], c.get("pan"), c.get("registrationNo")) if v]
    check("no clear identifier appears in the extract", not [v for v in clear if v in blob], [v for v in clear if v in blob])
    check("undeclared fields are absent (no flags of persons, no audit fields)",
          all(k not in x1["rows"][0] for k in ("pep", "adverseMedia", "createdBy", "verifiedBy", "id")), list(x1["rows"][0].keys()))
    check("kept attributes stay as they are", a.get("sector") == "MANUFACTURING" and a.get("country") == "IN", a)
    check("the declaration is stated (TOKENISE(PAN), KEEP, …)", x1["fields"].get("pan") == "TOKENISE(PAN)" and x1["fields"].get("sector") == "KEEP")
    check("the key itself is never answered", KEY not in blob and x1["keyId"].startswith("key_"))
    st, trail, _ = call("GET", pbase + "/api/audit/subject?type=TokenisedExport&id=counterparties")
    tb = json.dumps(trail)
    check("the act is audited with the key fingerprint", "TOKENISED_EXPORT_TAKEN" in tb and x1["keyId"] in tb, tb[:200])
    check("... and no clear value or token in the audit", not [v for v in clear if v in tb] and a.get("pan") not in tb)


def section_captcha(pbase):
    print("== 3. portal CAPTCHA ==")
    # shipped provider none (shared stack)
    st, v, _ = call("POST", GW + "/counterparty/api/queries", {
        "channel": "EXTERNAL_CUSTOMER", "subjectType": "Application", "subjectRef": "E2E-CAP-" + str(int(time.time())),
        "topic": "Captcha probe", "question": "Please send the FY25 statements", "addresseeRole": "customer.contact",
        "recipientRoles": ["customer.contact"], "slaHours": 72}, actor="rm.user")
    v = must(st, v, "raise RFI (shared)")
    t0 = v["thread"]["responseToken"]
    st, c, _ = call("GET", GW + f"/counterparty/api/portal/{t0}/captcha")
    check("shipped provider none: required false", st == 200 and c.get("provider") == "none" and c.get("required") is False, (st, c))
    st, _, _ = call("POST", GW + f"/counterparty/api/portal/{t0}/respond", {"message": "attached"})
    check("shipped: a portal reply needs no answer (unchanged)", st == 200, st)
    # built-in provider (private service)
    toks = []
    for i in range(2):
        st, v, _ = call("POST", pbase + "/api/queries", {
            "channel": "EXTERNAL_CUSTOMER", "subjectType": "Application", "subjectRef": f"E2E-CAPB-{i}-{int(time.time())}",
            "topic": "Captcha probe", "question": "Please send the FY25 statements", "addresseeRole": "customer.contact",
            "recipientRoles": ["customer.contact"], "slaHours": 72}, actor="rm.user")
        toks.append(must(st, v, "raise RFI (private)")["thread"]["responseToken"])
    t1, t2 = toks
    st, c, _ = call("GET", pbase + f"/api/portal/{t1}/captcha")
    c = must(st, c, "captcha")
    check("built-in: a question is asked", c.get("provider") == "builtin" and c.get("required") is True and "+" in c.get("question", ""), c)
    check("the challenge carries no URL and no script", "http" not in json.dumps(c).lower() and "<script" not in json.dumps(c).lower())
    a, b_ = [int(x) for x in c["question"].replace("What is ", "").replace("?", "").split(" + ")]
    good = f"{c['challengeId']}:{a + b_}"
    st, r, _ = call("POST", pbase + f"/api/portal/{t1}/respond", {"message": "no answer"})
    check("no answer: 400 CAPTCHA_REQUIRED", st == 400 and "CAPTCHA_REQUIRED" in msg(r), (st, msg(r)))
    st, r, _ = call("POST", pbase + f"/api/portal/{t1}/respond", {"message": "wrong"}, headers={"X-Captcha-Token": f"{c['challengeId']}:{a + b_ + 1}"})
    check("a wrong answer: 400 CAPTCHA_WRONG_ANSWER", st == 400 and "CAPTCHA_WRONG_ANSWER" in msg(r), (st, msg(r)))
    st, c2, _ = call("GET", pbase + f"/api/portal/{t1}/captcha")
    a2, b2 = [int(x) for x in c2["question"].replace("What is ", "").replace("?", "").split(" + ")]
    good2 = f"{c2['challengeId']}:{a2 + b2}"
    st, r, _ = call("POST", pbase + f"/api/portal/{t2}/respond", {"message": "other link"}, headers={"X-Captcha-Token": good2})
    check("an answer issued for another link: 400 CAPTCHA_NOT_ISSUED_HERE", st == 400 and "CAPTCHA_NOT_ISSUED_HERE" in msg(r), (st, msg(r)))
    st, r, _ = call("POST", pbase + f"/api/portal/{t1}/respond", {"message": "right"}, headers={"X-Captcha-Token": good2})
    check("the right answer passes", st == 200, (st, msg(r)))
    st, r, _ = call("POST", pbase + f"/api/portal/{t1}/respond", {"message": "replay"}, headers={"X-Captcha-Token": good2})
    check("a replayed answer: 400 CAPTCHA_ALREADY_USED", st == 400 and "CAPTCHA_ALREADY_USED" in msg(r), (st, msg(r)))
    st, c3, _ = call("GET", pbase + f"/api/portal/{t1}/captcha")
    a3, b3 = [int(x) for x in c3["question"].replace("What is ", "").replace("?", "").split(" + ")]
    st, r, _ = call("POST", pbase + f"/api/portal/{t1}/documents", {"filename": "fy25.pdf", "contentType": "application/pdf",
                                                                   "contentBase64": base64.b64encode(tiny_pdf("FY25")).decode()},
                    headers={"X-Captcha-Token": f"{c3['challengeId']}:{a3 + b3}"})
    check("an upload with the right answer passes", st == 200, (st, msg(r)))
    st, r, _ = call("POST", pbase + f"/api/portal/{t1}/documents", {"filename": "fy25.pdf", "contentType": "application/pdf",
                                                                   "contentBase64": base64.b64encode(tiny_pdf("FY25")).decode()})
    check("an upload with no answer is 400", st == 400, (st, msg(r)))


def section_step_up(pbase):
    print("== 4. step-up (OFF as shipped) ==")
    st, pol, _ = call("GET", GW + "/config/api/auth/policy")
    pol = must(st, pol, "policy")
    shipped = {k: pol[k] for k in ("maxFailures", "windowMinutes", "autoUnlockMinutes", "maxSessionSeconds", "clientTokenSeconds", "stepUp")}
    check("shipped: step-up off", pol["stepUp"]["enabled"] is False)
    st, b, _ = call("GET", pbase + "/api/privacy/test-data/counterparties", actor=OFFICER)
    check("with step-up off a person takes the export without re-authenticating", st == 200, (st, msg(b)))
    put_policy({**shipped, "stepUp": {**shipped["stepUp"], "enabled": True, "actions": ["tokenised-export"], "maxAgeSeconds": 300}})
    try:
        time.sleep(17)   # the guard re-reads the policy every 15 s
        st, b, _ = call("GET", pbase + "/api/privacy/test-data/counterparties", actor=OFFICER)
        check("step-up on: no re-authentication is 403 STEP_UP_REQUIRED", st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        now_ms = str(int(time.time() * 1000))
        st, b, _ = call("GET", pbase + "/api/privacy/test-data/counterparties", actor=OFFICER, headers={"X-Helix-Step-Up-At": now_ms})
        check("a re-authentication within maxAge (as the gateway forwards it) passes", st == 200, (st, msg(b)))
        old = str(int(time.time() * 1000) - 301_000)
        st, b, _ = call("GET", pbase + "/api/privacy/test-data/counterparties", actor=OFFICER, headers={"X-Helix-Step-Up-At": old})
        check("a re-authentication older than maxAge is 403", st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("GET", pbase + "/api/privacy/test-data/counterparties", actor="rm.user")
        check("the role check still applies (RM 403)", st == 403, (st, msg(b)))
        # through the gateway with the built-in sign-in
        tok = login(OFFICER)
        st, b, _ = call("GET", GW + "/counterparty/api/privacy/test-data/counterparties", token=tok)
        check("gateway, plain token: 403 STEP_UP_REQUIRED", st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("GET", GW + "/counterparty/api/privacy/test-data/counterparties", token=tok,
                        headers={"X-Helix-Step-Up-At": str(int(time.time() * 1000))})
        check("gateway: a forged X-Helix-Step-Up-At on a plain token is stripped (403)", st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("POST", GW + "/config/api/auth/step-up", {"password": "not-it"}, token=tok)
        check("a wrong step-up password is 401", st == 401, (st, msg(b)))
        st, ev, _ = call("GET", GW + f"/config/api/auth/login-events?username={OFFICER}&limit=3", actor="config.admin")
        check("... and on the sign-in log as STEP_UP_FAILED", ev and ev[0].get("eventType") == "STEP_UP_FAILED", ev[:1])
        st, b, _ = call("POST", GW + "/config/api/auth/step-up", {"password": PASSWORD}, token=tok)
        b = must(st, b, "step-up")
        stepped = b["token"]
        p = stepped.split(".")[0]
        cl = dict(urllib.parse.parse_qsl(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)).decode()))
        check("the stepped-up token carries the re-authentication time (sua)", cl.get("sua") and abs(int(cl["sua"]) - time.time() * 1000) < 60_000, cl)
        st, b, _ = call("GET", GW + "/counterparty/api/privacy/test-data/counterparties", token=stepped)
        check("gateway, stepped-up token: past the guard (the shared service then refuses: no key, 409)",
              st == 409 and "TOKENISATION_KEY_NOT_SET" in msg(b), (st, msg(b)))
        end = time.time() + 30
        st = None
        while time.time() < end:
            st, _, _ = call("GET", GW + "/config/api/auth/me", token=tok)
            if st == 401:
                break
            time.sleep(1)
        check("the token it replaced is signed out", st == 401, st)
    finally:
        put_policy(shipped)
        print("  (policy restored to the shipped values)")


def section_step_up_gates():
    """e-security #1 / seams #4: gates that resolve an action's roles OUTSIDE ActorDirectory.require enforce the
    step-up too — limit-service's release gate (limit-release) and the BI dataset-rows read (report-dataset-export) —
    while the declared-SERVICE Power BI reader is never asked; a service-only door cannot be listed at all."""
    print("== 5. step-up on gates outside ActorDirectory.require ==")
    st, pol, _ = call("GET", GW + "/config/api/auth/policy")
    pol = must(st, pol, "policy")
    shipped = {k: pol[k] for k in ("maxFailures", "windowMinutes", "autoUnlockMinutes", "maxSessionSeconds", "clientTokenSeconds", "stepUp")}
    check("shipped: step-up off", pol["stepUp"]["enabled"] is False)
    st, b, _ = call("POST", GW + "/config/api/masters/LOGIN_POLICY", {"recordKey": "DEFAULT", "payload": {
        **shipped, "stepUp": {**shipped["stepUp"], "enabled": True, "actions": ["application-lifecycle"]}}}, actor="config.admin")
    check("a step-up on a service-only door (application-lifecycle) is refused 400", st == 400, (st, msg(b)))
    no_tree = GW + "/limits/api/limits/by-application/E2E-STEPUP-NO-TREE-" + str(int(time.time())) + "/release"
    rows = GW + "/portfolio/api/reports/datasets/EXPOSURE_BOOK/rows"

    def past_rows_guard(st, b):
        # 200, or the dataset's own row cap: either way the reader passed every gate
        return st == 200 or (st == 400 and "row cap" in msg(b))

    st, b, _ = call("POST", no_tree, {"reason": "e2e step-up probe"}, actor="cad.maker")
    check("step-up off: a CAD releaser reaches the release (404, no tree)", st == 404, (st, msg(b)))
    put_policy({**shipped, "stepUp": {**shipped["stepUp"], "enabled": True,
                                      "actions": ["limit-release", "report-dataset-export"], "maxAgeSeconds": 300}})
    try:
        time.sleep(17)   # every service's guard re-reads the policy every 15 s
        # limit-service's release gate (rolesFor + allowedRolesFor, never ActorDirectory.require)
        st, b, _ = call("POST", no_tree, {"reason": "e2e step-up probe"}, actor="cad.maker")
        check("limit-release listed: no re-authentication is 403 STEP_UP_REQUIRED (before anything is read)",
              st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("POST", no_tree, {"reason": "e2e step-up probe"}, actor="rm.user")
        check("... a person without a release role is still refused (403)", st == 403, (st, msg(b)))
        tok = login("cad.maker")
        st, b, _ = call("POST", no_tree, {"reason": "e2e step-up probe"}, token=tok)
        check("gateway, plain token: the release is 403 STEP_UP_REQUIRED", st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("POST", GW + "/config/api/auth/step-up", {"password": PASSWORD}, token=tok)
        stepped = must(st, b, "step-up cad.maker")["token"]
        st, b, _ = call("POST", no_tree, {"reason": "e2e step-up probe"}, token=stepped)
        check("gateway, stepped-up token: past the step-up (limit-service then answers 404: no tree)",
              st == 404 and "STEP_UP_REQUIRED" not in msg(b), (st, msg(b)))
        # the BI rows read (rolesFor + allowedRolesFor, never ActorDirectory.require)
        st, b, _ = call("GET", rows, actor=OFFICER)
        check("report-dataset-export listed: a person reading dataset rows without a re-authentication is 403 STEP_UP_REQUIRED",
              st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("GET", rows, actor="powerbi.reader")
        check("... the Power BI reader (declared SERVICE) is never asked: it still reads the rows",
              past_rows_guard(st, b), (st, msg(b)))
        tok = login(OFFICER)
        st, b, _ = call("GET", rows, token=tok)
        check("gateway, plain token: dataset rows 403 STEP_UP_REQUIRED", st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("POST", GW + "/config/api/auth/step-up", {"password": PASSWORD}, token=tok)
        stepped = must(st, b, "step-up compliance.officer")["token"]
        st, b, _ = call("GET", rows, token=stepped)
        check("gateway, stepped-up token: the dataset rows are read", past_rows_guard(st, b), (st, msg(b)))
    finally:
        put_policy(shipped)
        time.sleep(17)   # let every service's guard re-read the shipped (OFF) policy before the next suite runs
        print("  (policy restored to the shipped values)")
    st, b, _ = call("POST", no_tree, {"reason": "e2e step-up probe"}, actor="cad.maker")
    check("restored: the release needs no re-authentication again (404, no tree)", st == 404, (st, msg(b)))


def main():
    if not JAR.exists():
        print(f"  ERROR {JAR} not built")
        sys.exit(1)
    section_protected_export()
    port = _free_port()
    data = tempfile.mkdtemp(prefix="helix-sec-extras-")
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data, CONFIG_SERVICE_URL=CONFIG_URL,
               HELIX_TOKENISATION_KEY=KEY, HELIX_PORTAL_CAPTCHA_PROVIDER="builtin")
    # A 1 MiB protected-export budget (the floor) so section 1c can fill it with two small PDFs; a system property,
    # not an environment variable, so the property name binds exactly.
    proc = subprocess.Popen(["java", "-Dhelix.dms.protected-export.max-held-bytes=1048576", "-jar", str(JAR)],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pbase = f"http://127.0.0.1:{port}"
    try:
        up = False
        for _ in range(120):
            try:
                with OPENER.open(pbase + "/actuator/health", timeout=2) as r:
                    if r.status == 200:
                        up = True
                        break
            except Exception:
                time.sleep(1)
        check("private counterparty-service (key + built-in CAPTCHA) came up", up)
        if not up:
            raise SystemExit(1)
        section_protected_export_budget(pbase)
        section_tokenisation(pbase)
        section_captcha(pbase)
        section_step_up(pbase)
        section_step_up_gates()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except Exception:
            proc.kill()
        shutil.rmtree(data, ignore_errors=True)
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
