#!/usr/bin/env python3
"""
U3a — the bank's own application page, the FIRST-PARTY channel PORTAL. Needs the shared stack (gateway :8080,
PERMISSIVE as run-all.sh ships it, CAPTCHA provider none) and the built jars (a private origination and a private
gateway are booted on OS-assigned ports).

Setup: a run-unique ONLINE API client (the e2e_channel_intake helpers), and a fixture deal on the shared stack made
and rated by the suite (its figures of record are compared across the run). At exit the shipped ONLINE and PORTAL
policies are restored (each checked) and the client revoked, each through restore_step; any abort is a FAIL
(e2e_channel_intake.finish).

Part A (the shared stack):
  A1 the shipped posture: CODE_VALUE/CHANNEL ends PORTAL; CHANNEL_INTAKE_POLICY/PORTAL OFF, no principal, no
     jurisdiction, illustrative;
  A2 the validator at submit (nothing written): PORTAL with an instant decision, another principal, enabled with no
     principal, a scheme — each 400; ONLINE naming the portal's principal 400;
  A3 every door while OFF: form / submit / captcha 409 PORTAL_APPLICATIONS_CLOSED, status the generic 404, one sentence
     naming no policy fact, nothing written;
  A4 first-party only: an API client delivering PORTAL 403 PORTAL_FIRST_PARTY_ONLY (and again while PORTAL is on),
     its PORTAL receipt the unknown-ref 404 words, a person's New-deal create labelled PORTAL 400
     PORTAL_CHANNEL_RESERVED; nothing written;
  A5 PORTAL enabled: the shared origination (no CAPTCHA provider) still refuses 409 PORTAL_CAPTCHA_NOT_CONFIGURED.
Part B (a private origination with the built-in CAPTCHA, behind a private ENFORCED gateway routing only /origination):
  B1 token-less through ENFORCED: the form 200 (captcha required); non-normal paths under the prefix 400; an encoded
     prefix, /origination/api/portal/xyz and a token-less create 401;
  B2 a forged X-Actor and a garbage bearer are stripped; the act's audit actor is the portal's principal;
  B3 the CAPTCHA codes (none, malformed, wrong, another code's challenge, replayed), nothing written;
  B4 a new company RECEIVED: the applicant's view's keys exactly, no tipping-off; the register (PORTAL, the principal,
     NEW); the shared counterparty's PROSPECT (PORTAL, no rmId); CHANNEL_INTAKE_ACCEPTED SYSTEM;
  B5 status by the code is the same view; an unknown and a malformed code give identical 404 bodies;
  B6 replay: the same code and body is the same application, nothing new; another body 409 INTAKE_PAYLOAD_DIFFERS in
     the applicant's words, nothing written, the stored rows byte-identical, one CHANNEL_INTAKE_REPLAYED payloadDiffers;
  B7 two parallel submits with one code: one application, one prospect;
  B8 a required type missing: INFORMATION_REQUIRED naming it;
  B9 an EICAR document NOT_ACCEPTED, not counted; the bank's verdict shows the quarantine;
  B14 more-documents: no check answer / a type not missing are refused with nothing written; an EICAR upload is
      NOT_ACCEPTED and the status stays INFORMATION_REQUIRED; the missing type makes it RECEIVED; then 409; eight
      parallel uploads stay within the cap (the lock); over the cap is 409;
  B15 the bank's posture read: CLOSED (OFF) in A3, CLOSED (no check question) in A5, OPEN on the private service; a
      SERVICE principal 403; an API client's token refused at the gateway (internal-only);
  B10 self-asserted identifiers never link (one obligor, and two obligors sharing a second set: never AMBIGUOUS), the
      register reads SELF_ASSERTED_IDENTIFIER, the obligors byte-identical, the answer B4's shape;
  B11 an unadopted portal prospect never takes an ONLINE delivery's link (SELF_ASSERTED_UNADOPTED); once adopted, the
      same identifiers make an ONLINE delivery AMBIGUOUS;
  B12 adoption by a person with a reason; the adopter cannot approve; rmId stays null;
  B16 a rate-limited private gateway (capacity 5, refill 0.01/s): the sixth token-less form read is 429 RATE_LIMITED
      with Retry-After, whatever X-Actor the caller sends.
  B13 the fixture deal's figures byte-identical across A and B; the portal application has no rating, price or
      decision.
"""
import base64
import copy
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_channel_intake as CI  # noqa: E402
import e2e_client_credentials as CC  # noqa: E402
import _ai_safety_harness as H  # noqa: E402  (periods() and canon() only; wrapped, never edited)

ROOT = Path(__file__).resolve().parents[1]
RUN = CI.RUN
JUR = CI.JUR
PORTAL = "PORTAL"
FIRST_PARTY = "apiclient.portal.first-party"
RM, REVIEWER, ADOPTER, APPROVER = CI.RM, CI.REVIEWER, CI.ADOPTER, CI.APPROVER
PREFIX = "/origination/api/portal/applications"
VIEW_KEYS = {"applicationRef", "status", "documentsRequired", "documents", "receivedAt"}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SHARED = {"config": 8081, "counterparty": 8082, "origination": 8083, "risk": 8084, "decision": 8085,
          "portfolio": 8086, "copilot": 8087, "limit": 8088, "workflow": 8089, "finextract": 8091, "aicam": 8092,
          "autoscoring": 8093}
POSTURE = "/origination/api/channel-intake/portal-posture"
ERROR_KEYS = {"timestamp", "status", "error", "message", "details", "path"}
STAFF_WORDS = ["intakeenabled", "principal", "channel_intake_policy", "apiclient", "captcha provider", "code_value",
               "illustrative", "jurisdictions"]

check, must, msg, call = CI.check, CI.must, CI.msg, CI.call


def http(base, method, path, body=None, headers=None, timeout=120):
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    for k, v in h.items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, txt


def http_headers(base, method, path, headers=None, timeout=60):
    """A read that also returns the answer's headers (B16's Retry-After)."""
    req = urllib.request.Request(base + path, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, txt, dict(r.headers.items())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), dict(e.headers.items())


DRAWN = []   # every tracking code the suite drew (round 2: none may appear in a log, an audit trail or a record)


def token():
    t = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    DRAWN.append(t)
    return t


def one_sentence(b):
    m = msg(b)
    text = m.split(": ", 1)[1] if ": " in m else m
    return text.count(". ") == 0 and not any(w in m.lower() for w in STAFF_WORDS)


FIN = CI.FIN
KYC = b"Certificate of incorporation and KYC identity document of the company; registered office; directors\n"


def doc(name, typ, content, ctype="text/plain"):
    return {"fileName": name, "declaredType": typ, "contentType": ctype, "contentBase64": CI.b64(content)}


def fin_doc():
    return doc("financial_statements_fy2025.txt", "FINANCIAL_STATEMENT", FIN)


def kyc_doc():
    return doc("kyc_certificate_of_incorporation.txt", "KYC_ID", KYC)


def body(tok, name, docs=None, **cust):
    c = {"legalName": name, "legalForm": "PRIVATE_LTD", "jurisdiction": JUR, "segment": "SME", "sector": "TEXTILES",
         "country": "IN"}
    c.update(cust)
    return {"token": tok, "customer": c,
            "application": {"facilityType": "TERM_LOAN", "requestedAmount": 12_000_000, "currency": "INR",
                            "tenorMonths": 36, "purpose": "Working capital", "collateralType": "PROPERTY",
                            "collateralValue": 9_000_000, "secured": True},
            "documents": [fin_doc(), kyc_doc()] if docs is None else docs}


def portal_policy(enabled=True, principals=(FIRST_PARTY,), **kw):
    p = {"intakeEnabled": enabled, "instantDecision": False, "principals": list(principals), "jurisdictions": [JUR],
         "requiredDocuments": ["FINANCIAL_STATEMENT", "KYC_ID"], "decisionLatencyBudgetMs": 5000, "maxDocuments": 5,
         "maxDocumentBytes": 5 * 1024 * 1024, "illustrative": True}
    p.update(kw)
    return p


def shared_cp_count():
    st, b = call("GET", "/counterparty/api/counterparties", actor=RM)
    if st != 200 or not isinstance(b, list):
        must(st if st != 200 else None, b, "the shared counterparty list")
    return len(b)


# ------------------------------------------------------------------ the fixture deal (B13)

def fixture_deal():
    cp = must(*call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Portal Fixture Forge {RUN} Ltd", "registrationNo": f"U27100MH2015PTC{RUN[-6:]}",
        "jurisdiction": JUR, "segment": "MID_CORPORATE", "sector": "STEEL", "country": "IN",
        "presentationCurrency": "INR", "listedEntity": False, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": RM}, actor=RM),
        "fixture counterparty")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 50_000_000,
        "currency": "INR", "tenorMonths": 60, "purpose": "Fixture", "collateralType": "PROPERTY",
        "collateralValue": 40_000_000, "secured": True}, actor=RM), "fixture application")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"),
         "fixture spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         "fixture spread confirm")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "fixture rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "fixture rating confirm")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "fixture capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor=RM), "fixture pricing")
    return ref


def figures(ref):
    """The figures and state of record an act on the portal must never move (strict reads)."""
    out = {}
    r = must(*call("GET", f"/risk/api/risk/{ref}", actor=RM), f"risk {ref}")
    out["rating"], out["pricing"], out["capital"] = r.get("rating"), r.get("pricing"), r.get("capital")
    out["spread"] = must(*call("GET", f"/origination/api/applications/{ref}/spread/versions", actor=RM), "spread")
    a = must(*call("GET", f"/origination/api/applications/{ref}", actor=RM), "application")
    out["status"] = a.get("status")
    out["decisions"] = must(*call("GET", f"/decision/api/decisions/{ref}/history", actor=RM), "decisions")
    out["limits"] = must(*call("GET", f"/limits/api/limits/by-application?applicationRef={ref}", actor=RM), "limits")
    if not (out["rating"] and out["pricing"]):
        must(None, out, "the fixture deal is rated and priced")
    return H.canon(out)


# ------------------------------------------------------------------ the private stack

class Private:
    def __init__(self):
        self.procs = []
        self.data = tempfile.mkdtemp(prefix="helix-portal-app-")
        self.orig_port = H.free_port()
        self.gw_port = H.free_port()
        self.orig = f"http://127.0.0.1:{self.orig_port}"
        self.gw = f"http://127.0.0.1:{self.gw_port}"

    def start(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL") and k != "SERVER_PORT"}
        urls = {H.URL_ENV[s]: f"http://localhost:{p}" for s, p in SHARED.items()}
        urls["ORIGINATION_SERVICE_URL"] = self.orig   # its own URL points at itself, never the shared one
        oenv = dict(env, **urls, SERVER_PORT=str(self.orig_port), HELIX_DATA_DIR=self.data,
                    HELIX_PORTAL_CAPTCHA_PROVIDER="builtin",
                    # B14 moves one application past INTAKE (a fixture PATCH). ADMIN boots only with security mode
                    # none, this private boot's default (the STATUS_PATCH_FENCE), as e2e_case_view's private boot does.
                    HELIX_ORIGINATION_STATUS_PATCH_MODE="ADMIN")
        self.procs.append(subprocess.Popen(
            ["java", "-jar", str(ROOT / "origination-service" / "target" / "origination-service.jar")],
            env=oenv, stdout=open(os.path.join(self.data, "origination.log"), "w"), stderr=subprocess.STDOUT))
        self.env = env
        self.gateway(self.gw_port, "gateway.log")
        ok_o = H.wait_health(self.orig_port, timeout=300)
        ok_g = H.wait_health(self.gw_port, timeout=300)
        return ok_o and ok_g

    def gateway(self, port, log, orig_url=None, **extra):
        """A private ENFORCED gateway: /origination to the private service (or orig_url), every other route dead."""
        dead = "http://127.0.0.1:1"
        gurls = {v: dead for v in H.URL_ENV.values()}
        gurls["ORIGINATION_SERVICE_URL"] = orig_url or self.orig
        genv = dict(self.env, **gurls, SERVER_PORT=str(port), HELIX_AUTH_MODE="ENFORCED",
                    HELIX_AUTH_ALLOW_DEV_SECRET="true", HELIX_GATEWAY_RESPONSE_TIMEOUT="600s", **extra)
        self.procs.append(subprocess.Popen(
            ["java", "-jar", str(ROOT / "gateway-service" / "target" / "gateway-service.jar")],
            env=genv, stdout=open(os.path.join(self.data, log), "w"), stderr=subprocess.STDOUT))

    def limited_gateway(self):
        """B16: a second private gateway whose bucket empties (capacity 5, refill 0.01 per second)."""
        port = H.free_port()
        self.gateway(port, "gateway-limited.log", HELIX_GATEWAY_LIMITS_RATE_CAPACITY="5",
                     HELIX_GATEWAY_LIMITS_RATE_REFILL_PER_SECOND="0.01")
        return f"http://127.0.0.1:{port}" if H.wait_health(port, timeout=300) else None

    def echo_gateway(self):
        """Round 2 (u3a-suites-ui-docs-5): a private ENFORCED gateway whose /origination route is a local echo that
        answers every request with the headers it received, so what the portal branch strips can be observed."""
        import http.server

        class Echo(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                data = json.dumps({k: v for k, v in self.headers.items()}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.echo = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Echo)
        threading.Thread(target=self.echo.serve_forever, daemon=True).start()
        port = H.free_port()
        self.gateway(port, "gateway-echo.log", orig_url=f"http://127.0.0.1:{self.echo.server_address[1]}")
        return f"http://127.0.0.1:{port}" if H.wait_health(port, timeout=300) else None

    def stop(self):
        if getattr(self, "echo", None):
            self.echo.shutdown()
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            try:
                p.wait(timeout=30)
            except Exception:
                p.kill()
        shutil.rmtree(self.data, ignore_errors=True)


def main():
    seeded = {k: (CI.active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") for k in ("ONLINE", PORTAL)}
    priv = None
    try:
        fixture = fixture_deal()
        before = figures(fixture)
        part_a(fixture, before)
        priv = Private()
        up = priv.start()
        check("the private origination (built-in CAPTCHA) and the private ENFORCED gateway came up", up)
        if not up:
            raise SystemExit(1)
        part_b(priv, fixture, before)
    finally:
        print("== 99. restore ==")
        if priv is not None:
            CI.restore_step("the private services are stopped", priv.stop)
        for k, p in seeded.items():
            if p is not None:
                CI.restore_step(f"the shipped CHANNEL_INTAKE_POLICY {k} is restored",
                                lambda k=k, p=p: CI.put_master("CHANNEL_INTAKE_POLICY", k, p,
                                                               "e2e: restore the shipped policy"))
            else:
                check(f"the shipped CHANNEL_INTAKE_POLICY {k} was held at the start (a missing seed is a FAIL)", False)
        CI.restore_step(f"the API client {CI.ONLINE_ID} is revoked", lambda: CI.revoke(CI.ONLINE_ID))
        CI.restore_step("the shipped ONLINE / PORTAL policies are back (read)", lambda: check(
            "the shipped ONLINE / PORTAL policies are back",
            all((CI.active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") == p for k, p in seeded.items())))


# ================================================================== Part A

def part_a(fixture, before):
    print("== A1. the shipped posture ==")
    values = ((CI.active("CODE_VALUE", "CHANNEL") or {}).get("payload") or {}).get("values") or []
    check("CODE_VALUE/CHANNEL ends PORTAL (not a default)",
          bool(values) and values[-1].get("code") == PORTAL and values[-1].get("default") is not True
          and values[-1].get("label") == "Bank's application page", values)
    rec = CI.active("CHANNEL_INTAKE_POLICY", PORTAL) or {}
    p = rec.get("payload") or {}
    check("CHANNEL_INTAKE_POLICY/PORTAL ships OFF: intake and instant decision off, no principal, no jurisdiction,"
          " illustrative, global",
          p.get("intakeEnabled") is False and p.get("instantDecision") is False and p.get("principals") == []
          and p.get("jurisdictions") == [] and p.get("illustrative") is True and rec.get("jurisdiction") is None, rec)
    check("…and it passes the shared schema as re-submitted through the API (the seed was validated)",
          resubmit_ok(p), p)

    print("== A2. the validator's first-party rules (at submit; nothing written) ==")
    snap = {k: CI.active("CHANNEL_INTAKE_POLICY", k) for k in ("ONLINE", PORTAL)}
    for key, bad, why, words in (
            (PORTAL, portal_policy(instantDecision=True), "PORTAL with an instant decision", "instant decision"),
            (PORTAL, portal_policy(principals=("apiclient.someone",)), "PORTAL naming another principal",
             "apiclient.someone"),
            (PORTAL, portal_policy(principals=()), "PORTAL enabled with no principal", FIRST_PARTY),
            (PORTAL, portal_policy(schemes=["MSME_FAST"]), "PORTAL with a scheme tag", "no scheme"),
            ("ONLINE", portal_policy(), "ONLINE naming the portal's own principal", "portal's own principal")):
        st, b = call("POST", "/config/api/masters/CHANNEL_INTAKE_POLICY", {"recordKey": key, "payload": bad},
                     actor=CI.MAKER)
        check(f"the validator refuses {why} (400, naming the rule)", st == 400 and words in msg(b), f"{st} {msg(b)}")
    check("…and nothing was written (both records as they were)",
          {k: CI.active("CHANNEL_INTAKE_POLICY", k) for k in ("ONLINE", PORTAL)} == snap)

    print("== A3. every door while the page is OFF ==")
    c0, cp0 = CI.counts(), shared_cp_count()
    st, pz = call("GET", POSTURE, actor=REVIEWER)
    check("B15: a person reads the page's posture: CLOSED, policy OFF, with the staff reason",
          st == 200 and pz.get("pageState") == "CLOSED" and pz.get("policyState") == "OFF"
          and "switched off" in str(pz.get("closedReason")) and pz.get("channelCodeActive") is True
          and pz.get("captcha") == {"provider": "none", "required": False}, f"{st} {pz}")
    st, b = call("GET", POSTURE, actor="system.e2e-portal")
    check("B15: a SERVICE principal is refused the posture (403)", st == 403, f"{st} {msg(b)}")
    tok = token()
    st, b = call("GET", f"{PREFIX}/form")
    check("the form read is 409 PORTAL_APPLICATIONS_CLOSED, one sentence naming no policy fact",
          st == 409 and msg(b).startswith("PORTAL_APPLICATIONS_CLOSED: ") and one_sentence(b), f"{st} {msg(b)}")
    st, b = call("POST", PREFIX, body(tok, f"Closed Door {RUN} Ltd"))
    check("a submit is 409 PORTAL_APPLICATIONS_CLOSED, one sentence", st == 409
          and msg(b).startswith("PORTAL_APPLICATIONS_CLOSED: ") and one_sentence(b), f"{st} {msg(b)}")
    closed_body = CI.no_ts(b)
    st, b = call("POST", f"{PREFIX}/captcha", {"token": tok})
    check("a check question is 409 PORTAL_APPLICATIONS_CLOSED (never issued for a closed page)",
          st == 409 and CI.no_ts(b) == closed_body, f"{st} {msg(b)}")
    st, b = call("POST", f"{PREFIX}/status", {"token": tok})
    check("status is the generic 404 PORTAL_APPLICATION_NOT_FOUND (never 'closed')",
          st == 404 and msg(b).startswith("PORTAL_APPLICATION_NOT_FOUND: ") and one_sentence(b), f"{st} {msg(b)}")
    check("…and nothing was written (applications, counterparties, register, documents)",
          CI.counts() == c0 and shared_cp_count() == cp0)

    print("== A4. no API client or person acts as PORTAL ==")
    tok_on = CI.client(CI.ONLINE_ID)
    CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", CI.policy([CI.ONLINE_P]))
    first_party_refusals(tok_on, "while PORTAL is OFF")

    print("== A5. PORTAL enabled: no CAPTCHA provider, no page ==")
    CI.put_master("CHANNEL_INTAKE_POLICY", PORTAL, portal_policy(), "e2e portal: enable")
    c0, cp0 = CI.counts(), shared_cp_count()
    st, b = call("GET", f"{PREFIX}/form")
    check("the shared origination (provider none) refuses the form 409 PORTAL_CAPTCHA_NOT_CONFIGURED, one sentence",
          st == 409 and msg(b).startswith("PORTAL_CAPTCHA_NOT_CONFIGURED: ") and one_sentence(b), f"{st} {msg(b)}")
    st, b = call("POST", PREFIX, body(token(), f"No Check {RUN} Ltd"), headers={"X-Captcha-Token": "x:1"})
    check("…and a submit 409 PORTAL_CAPTCHA_NOT_CONFIGURED (there is no run-without-a-CAPTCHA setting)",
          st == 409 and msg(b).startswith("PORTAL_CAPTCHA_NOT_CONFIGURED: "), f"{st} {msg(b)}")
    st, b = call("POST", f"{PREFIX}/captcha", {"token": token()})
    check("…and a check question 409 PORTAL_CAPTCHA_NOT_CONFIGURED",
          st == 409 and msg(b).startswith("PORTAL_CAPTCHA_NOT_CONFIGURED: "), f"{st} {msg(b)}")
    check("…nothing was written", CI.counts() == c0 and shared_cp_count() == cp0)
    st, pz = call("GET", POSTURE, actor=REVIEWER)
    check("B15: the posture reads CLOSED (policy ON) because there is no check question",
          st == 200 and pz.get("pageState") == "CLOSED" and pz.get("policyState") == "ON"
          and "CAPTCHA" in str(pz.get("closedReason")), f"{st} {pz}")
    st, b = call("GET", POSTURE, token=tok_on)
    check("B15: an API client's token is refused the posture at the gateway (internal-only)",
          CI.internal_refused(st, b, "* /origination/api/channel-intake/**"), f"{st} {msg(b)}")
    first_party_refusals(tok_on, "while PORTAL is ON")
    check("the fixture deal's figures are byte-identical after Part A", figures(fixture) == before)


def resubmit_ok(p):
    """The seeded payload, re-submitted through the API (seedIfAbsent does not validate): the gate accepts it. The
    pending record it makes is approved, so the store holds the same payload as a new version."""
    st, sub = call("POST", "/config/api/masters/CHANNEL_INTAKE_POLICY",
                   {"recordKey": PORTAL, "payload": p, "comment": "e2e: the seed re-submitted"}, actor=CI.MAKER)
    if st != 200:
        return False
    st2, _ = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CI.CHECKER)
    return st2 == 200


def first_party_refusals(tok_on, when):
    c0, cp0 = CI.counts(), shared_cp_count()
    env = CI.envelope(PORTAL, f"PA-{RUN}-api", CI.customer(f"Api Pretender {RUN} Ltd"))
    st, b = CI.deliver(env, token=tok_on)
    check(f"an API client delivering vendor PORTAL is 403 PORTAL_FIRST_PARTY_ONLY ({when})",
          st == 403 and msg(b).startswith("PORTAL_FIRST_PARTY_ONLY: "), f"{st} {msg(b)}")
    st, b = call("GET", f"/origination/api/intake/{PORTAL}/PA-{RUN}0000000000000000000000000", token=tok_on)
    st2, b2 = call("GET", f"/origination/api/intake/ONLINE/never-delivered-{RUN}", token=tok_on)
    check(f"its PORTAL receipt read answers the unknown-ref 404 words ({when})",
          st == 404 and st2 == 404 and CI.no_ts(b) == CI.no_ts(b2), f"{st} {b} | {st2} {b2}")
    cp = must(*call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Branch Walk In {RUN} {when[-3:]} Ltd", "jurisdiction": JUR, "segment": "SME",
        "sector": "TEXTILES", "country": "IN", "listedEntity": False, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": RM}, actor=RM),
        "a person's counterparty")
    c1 = CI.counts()
    st, b = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 1_000_000,
        "currency": "INR", "tenorMonths": 12, "purpose": "WC", "collateralType": "PROPERTY",
        "collateralValue": 900_000, "secured": True, "sourceChannel": PORTAL}, actor=RM)
    check(f"a person's New-deal create labelled PORTAL is 400 PORTAL_CHANNEL_RESERVED ({when})",
          st == 400 and msg(b).startswith("PORTAL_CHANNEL_RESERVED: "), f"{st} {msg(b)}")
    # Every spelling of PORTAL is PORTAL (round 2, u3a-backend-1): the reservation is case-insensitive after strip,
    # as the channel lookup after it is.
    for spelling in ("portal", " Portal "):
        st, b = call("POST", "/origination/api/applications", {
            "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 1_000_000,
            "currency": "INR", "tenorMonths": 12, "purpose": "WC", "collateralType": "PROPERTY",
            "collateralValue": 900_000, "secured": True, "sourceChannel": spelling}, actor=RM)
        check(f"a person's create labelled {spelling!r} is 400 PORTAL_CHANNEL_RESERVED too ({when})",
              st == 400 and msg(b).startswith("PORTAL_CHANNEL_RESERVED: "), f"{st} {msg(b)}")
    # The HTTP intake checks the code's shape before the first-party guard: a lower-case vendor is the shape 400; a
    # padded one is stripped first, so it reaches the guard (403).
    for spelling, want in (("portal", 400), ("Portal", 400), (" PORTAL ", 403)):
        env = CI.envelope(spelling, f"PA-{RUN}-sp{len(spelling)}{spelling.strip()[:1]}",
                          CI.customer(f"Api Spelling {RUN} Ltd"))
        st, b = CI.deliver(env, token=tok_on)
        ok = st == want and (want != 403 or msg(b).startswith("PORTAL_FIRST_PARTY_ONLY: "))
        check(f"an API client delivering vendor {spelling!r} is {want} ({when})", ok, f"{st} {msg(b)}")
    c2 = CI.counts()
    check(f"…and nothing was written by the refusals ({when})",
          c0[0] == c2[0] and c0[2:] == c2[2:] and c1 == c2 and shared_cp_count() == cp0 + 1, f"{c0} {c1} {c2}")


# ================================================================== Part B

def part_b(priv, fixture, before):
    obligor_snap = {}
    def gw(method, path, b=None, headers=None):
        return http(priv.gw, method, path, b, headers)

    def po(method, path, b=None, actor=RM, headers=None):
        h = dict(headers or {})
        if actor:
            h["X-Actor"] = actor
        return http(priv.orig, method, path, b, h)

    def pcounts():
        out = []
        for path, actor in (("/api/applications", RM), ("/api/intake", REVIEWER), ("/api/documents", RM)):
            st, b = po("GET", path, actor=actor)
            if st != 200 or not isinstance(b, list):
                must(st if st != 200 else None, b, f"private counts: GET {path}")
            out.append(b)
        apps, reg, docs = out
        newest = max((d.get("id") or 0 for d in docs if isinstance(d, dict)), default=0)
        return len(apps), len(reg), newest, shared_cp_count()

    def challenge(tok):
        st, c = gw("POST", f"{PREFIX}/captcha", {"token": tok})
        c = must(st, c, "a check question")
        a, b_ = [int(x) for x in c["question"].replace("What is ", "").replace("?", "").split(" + ")]
        return c, f"{c['challengeId']}:{a + b_}"

    def submit(b, headers=None):
        _, answer = challenge(b["token"])
        h = {"X-Captcha-Token": answer}
        h.update(headers or {})
        return gw("POST", PREFIX, b, h)

    def register_row(app_ref):
        rows = must(*po("GET", "/api/intake", actor=REVIEWER), "the private register")
        mine = [r for r in rows if r.get("applicationRef") == app_ref]
        return mine[0] if len(mine) == 1 else None

    def prospect_of(app_ref):
        row = register_row(app_ref) or {}
        return CI.cp_by_ref(row.get("counterpartyRef")) if row.get("counterpartyRef") else None

    print("== B1. token-less through a private ENFORCED gateway ==")
    st, mode = gw("GET", "/auth/mode")
    check("the private gateway is ENFORCED", st == 200 and (mode or {}).get("enforced") is True, f"{st} {mode}")
    st, form = gw("GET", f"{PREFIX}/form")
    check("the form read is 200 token-less and states captcha.required: true (builtin)",
          st == 200 and (form or {}).get("captcha") == {"required": True, "provider": "builtin"}
          and form.get("requiredDocuments") == ["FINANCIAL_STATEMENT", "KYC_ID"] and form.get("jurisdictions") == [JUR]
          and form.get("maxDocuments") == 5, f"{st} {form}")
    for raw in (f"{PREFIX}/..", f"{PREFIX}/%2e%2e", f"{PREFIX}/form;x", f"{PREFIX}/form\\x", f"{PREFIX}//form"):
        st, b = gw("GET", raw)
        check(f"a non-normal path under the prefix is 400 ({raw[len(PREFIX):]})", st == 400, f"{st} {b}")
    for raw, m in (("/origination/api/portal/%61pplications/form", "GET"), ("/origination/api/portal/xyz", "GET"),
                   ("/origination/api/portal/applicationsX", "POST"), ("/origination/api/applications", "POST")):
        st, b = gw(m, raw, {} if m == "POST" else None)
        check(f"{m} {raw} is 401 token-less (outside the prefix)", st == 401, f"{st} {b}")
    echo = priv.echo_gateway()
    check("(fixture) the echo gateway is up", bool(echo))
    if echo:
        st, hd = http(echo, "GET", f"{PREFIX}/form", headers={"X-Actor": "e2e.forged",
                                                             "Authorization": "Bearer garbage.not.a.token",
                                                             "X-E2E-Probe": "1"})
        seen = {k.lower(): v for k, v in (hd or {}).items()} if isinstance(hd, dict) else {}
        check("the portal branch forwards the request (a probe header reaches the upstream: the control)",
              st == 200 and seen.get("x-e2e-probe") == "1", f"{st} {hd}")
        check("…and strips the caller's X-Actor and Authorization before it reaches origination",
              "x-actor" not in seen and "authorization" not in seen, sorted(seen))

    print("== B3. the CAPTCHA (nothing written) ==")
    c0 = pcounts()
    tok = token()
    b3 = body(tok, f"Check Question {RUN} Ltd")
    st, b = gw("POST", PREFIX, b3)
    check("no answer: 400 CAPTCHA_REQUIRED in the applicant's words", st == 400
          and msg(b).startswith("CAPTCHA_REQUIRED: ") and "new check question" in msg(b), f"{st} {msg(b)}")
    st, b = gw("POST", PREFIX, b3, {"X-Captcha-Token": "no-colon"})
    check("a malformed answer: 400 CAPTCHA_MALFORMED", st == 400 and msg(b).startswith("CAPTCHA_MALFORMED: "),
          f"{st} {msg(b)}")
    c, right = challenge(tok)
    wrong = right.rsplit(":", 1)[0] + ":" + str(int(right.rsplit(":", 1)[1]) + 1)
    st, b = gw("POST", PREFIX, b3, {"X-Captcha-Token": wrong})
    check("a wrong answer: 400 CAPTCHA_WRONG_ANSWER", st == 400 and msg(b).startswith("CAPTCHA_WRONG_ANSWER: "),
          f"{st} {msg(b)}")
    _, other = challenge(token())
    st, b = gw("POST", PREFIX, b3, {"X-Captcha-Token": other})
    check("another tracking code's challenge: 400 CAPTCHA_NOT_ISSUED_HERE",
          st == 400 and msg(b).startswith("CAPTCHA_NOT_ISSUED_HERE: "), f"{st} {msg(b)}")
    st, b = gw("POST", PREFIX, b3, {"X-Captcha-Token": wrong})
    check("a replayed (spent) answer: 400 CAPTCHA_ALREADY_USED",
          st == 400 and msg(b).startswith("CAPTCHA_ALREADY_USED: "), f"{st} {msg(b)}")
    st, b = gw("POST", f"{PREFIX}/captcha", {"token": "short"})
    check("a malformed tracking code on the check question: 400 PORTAL_TOKEN_MALFORMED",
          st == 400 and msg(b).startswith("PORTAL_TOKEN_MALFORMED: "), f"{st} {msg(b)}")
    st, b = gw("POST", PREFIX, {**b3, "scheme": "X"})
    check("an unknown key is 400 PORTAL_FIELD_UNKNOWN naming it",
          st == 400 and msg(b).startswith("PORTAL_FIELD_UNKNOWN: ") and "'scheme'" in msg(b), f"{st} {msg(b)}")
    bad = copy.deepcopy(b3)
    bad["customer"]["customerExternalRef"] = "CUST-1"
    st, b = gw("POST", PREFIX, bad)
    check("a customer reference is 400 PORTAL_FIELD_UNKNOWN (the page never takes one)",
          st == 400 and "customer.customerExternalRef" in msg(b), f"{st} {msg(b)}")
    check("…nothing was written by any refusal (private register, applications, documents; shared counterparties)",
          pcounts() == c0, f"{c0} -> {pcounts()}")

    print("== B4 / B2. a new company, every required document ==")
    tok4 = token()
    b4 = body(tok4, f"Portal Looms {RUN} Pvt Ltd", registrationNo=f"U17110GJ2019PTC{RUN[-6:]}")
    st, v = submit(b4, {"X-Actor": "e2e.forged", "Authorization": "Bearer garbage.not.a.token"})
    check("the submit succeeds with a forged X-Actor and a garbage bearer: 200 RECEIVED", st == 200
          and (v or {}).get("status") == "RECEIVED", f"{st} {v}")
    if st != 200:
        must(st, v, "the happy-path submission")
    check("the applicant's view has exactly its keys", set(v) == VIEW_KEYS, sorted(v))
    check("…its documents carry only the declared type and a status",
          all(set(d) == {"declaredType", "status"} for d in v["documents"]) and len(v["documents"]) == 2, v)
    # The declared types are the applicant's own choice from the form's list (KYC_ID among them), so they are left
    # out of the word check; every other value is checked.
    v_words = {k: x for k, x in v.items() if k != "documents"}
    v_words["documentStatuses"] = [d.get("status") for d in v["documents"]]
    check("…no tipping-off words and no code, ref or principal",
          not CI.no_tipping(v_words, ["PA-", "portal", "apiclient", tok4]),
          CI.no_tipping(v_words, ["PA-", "portal", "apiclient", tok4]))
    app4 = v["applicationRef"]
    row = register_row(app4) or {}
    check("the bank's register (private origination, a reviewer): channel PORTAL, the portal's principal, NEW",
          row.get("channel") == PORTAL and row.get("principal") == FIRST_PARTY and row.get("matchKind") == "NEW_PROSPECT"
          and str(row.get("externalRef", "")).startswith("PA-") and tok4 not in json.dumps(row), row)
    cp4 = prospect_of(app4) or {}
    check("the shared counterparty holds a PROSPECT: sourceChannel PORTAL, no rmId, no customer ref, not adopted",
          cp4.get("recordType") == "PROSPECT" and cp4.get("sourceChannel") == PORTAL and cp4.get("rmId") is None
          and cp4.get("sourceExternalRef") is None and not cp4.get("intakeAdoptedBy"), cp4)
    ev = [e for e in must(*po("GET", f"/api/audit/subject?type=Application&id={app4}"), "audit")
          if e.get("eventType") == "CHANNEL_INTAKE_ACCEPTED"]
    check("CHANNEL_INTAKE_ACCEPTED is SYSTEM under the portal's principal (never the forged X-Actor)",
          len(ev) == 1 and ev[0].get("actorType") == "SYSTEM" and ev[0].get("actor") == FIRST_PARTY, ev)

    # A4 on a REAL first-party ref: even the portal's own principal, named directly on the service, reads the
    # unknown-ref words — a first-party receipt is read only in-process by the page.
    ext4 = row.get("externalRef")
    st, r_fp = po("GET", f"/api/intake/{PORTAL}/{ext4}", actor=FIRST_PARTY)
    st2, r_un = po("GET", f"/api/intake/{PORTAL}/PA-{'0' * 32}", actor=FIRST_PARTY)
    check("A4: a real PORTAL receipt read as the portal's own principal is the unknown-ref 404 (the same words)",
          st == 404 and st2 == 404 and CI.no_ts(r_fp) == CI.no_ts(r_un) and app4 not in json.dumps(r_fp),
          f"{st} {r_fp} | {st2} {r_un}")
    # The ONLINE client is refused by the policy's own admission before the first-party guard is reached, so this
    # case shows only that a vendor principal reads nothing either (it does not single out the guard).
    st, r_on = po("GET", f"/api/intake/{PORTAL}/{ext4}", actor=f"apiclient.{CI.ONLINE_ID}")
    check("A4: the same real PORTAL ref read as a vendor's client is refused and shows nothing of the application",
          st in (403, 404) and app4 not in json.dumps(r_on), f"{st} {r_on}")

    print("== B4c. a CRM pull never auto-links onto an unadopted portal prospect (round 2, u3a-backend-2) ==")
    crm_id = f"CRMP-{RUN}"
    tokc = token()
    st, vc = submit(body(tokc, f"Borrower {crm_id}", registrationNo=f"CRMREG-{crm_id}"))
    check("an applicant typing a CRM borrower's name and registration number is RECEIVED", st == 200
          and (vc or {}).get("status") == "RECEIVED", f"{st} {vc}")
    cpc = prospect_of((vc or {}).get("applicationRef")) or {}
    cpc_ref = cpc.get("reference")
    check("…as an unadopted PORTAL prospect", cpc.get("sourceChannel") == PORTAL and not cpc.get("intakeAdoptedBy")
          and bool(cpc_ref), cpc)
    snap_c = json.dumps(cpc, sort_keys=True)
    crm_before = call("GET", f"/counterparty/api/counterparties/{cpc.get('id')}/crm", actor=RM)
    st, pull = call("POST", "/counterparty/api/initiation/ingest/crm/pull-borrower", {"crmId": crm_id}, actor=RM)
    check("the CRM pull creates the bank's own prospect, never linking the portal prospect",
          st == 200 and (pull or {}).get("created") is True and pull.get("counterpartyRef") not in (None, cpc_ref),
          f"{st} {pull}")
    check("…its message names the portal prospect as SELF_ASSERTED_UNADOPTED (an advisory candidate)",
          f"{cpc_ref} SELF_ASSERTED_UNADOPTED" in str((pull or {}).get("message", "")), (pull or {}).get("message"))
    crm_after = call("GET", f"/counterparty/api/counterparties/{cpc.get('id')}/crm", actor=RM)
    check("…the portal prospect and its CRM read are byte-identical (a 404 compared without its timestamp)",
          json.dumps(CI.cp_by_ref(cpc_ref), sort_keys=True) == snap_c
          and crm_after[0] == crm_before[0] and CI.no_ts(crm_after[1]) == CI.no_ts(crm_before[1]),
          f"{crm_before} | {crm_after}")
    st, pull2 = call("POST", "/counterparty/api/initiation/ingest/crm/pull-borrower", {"crmId": crm_id}, actor=RM)
    check("a second pull is the idempotent re-pull of the NEW prospect",
          st == 200 and (pull2 or {}).get("created") is False
          and pull2.get("counterpartyRef") == (pull or {}).get("counterpartyRef"), f"{st} {pull2}")

    st, pz = po("GET", "/api/channel-intake/portal-posture", actor=REVIEWER)
    check("B15: on the private origination (builtin check question) the posture reads OPEN with no reason",
          st == 200 and pz.get("pageState") == "OPEN" and pz.get("closedReason") is None
          and pz.get("captcha") == {"provider": "builtin", "required": True}, f"{st} {pz}")

    print("== B5. status by the tracking code ==")
    st, s5 = gw("POST", f"{PREFIX}/status", {"token": tok4})
    check("status by the code (in the body) is the same view", st == 200 and s5 == v, f"{st} {s5} vs submit {v}")
    st, u = gw("POST", f"{PREFIX}/status", {"token": token()})
    st2, m = gw("POST", f"{PREFIX}/status", {"token": "not-a-code"})
    check("an unknown code and a malformed one give identical 404 bodies",
          st == 404 and st2 == 404 and CI.no_ts(u) == CI.no_ts(m)
          and msg(u).startswith("PORTAL_APPLICATION_NOT_FOUND: "), f"{st} {u} | {st2} {m}")

    print("== B5b. status outlives the intake switch; a record not naming the principal closes it (round 2) ==")
    CI.put_master("CHANNEL_INTAKE_POLICY", PORTAL, portal_policy(enabled=False), "e2e portal: OFF, principal kept")
    st, s5b = gw("POST", f"{PREFIX}/status", {"token": tok4})
    check("with intake switched OFF (the principal still named), status by the code is still the same view",
          st == 200 and s5b == v, f"{st} {s5b}")
    st, f5b = gw("GET", f"{PREFIX}/form")
    st2, n5b = gw("POST", PREFIX, body(token(), f"Off Switch {RUN} Ltd"), {"X-Captcha-Token": "x:1"})
    check("…while the form and a submit are 409 PORTAL_APPLICATIONS_CLOSED",
          st == 409 and msg(f5b).startswith("PORTAL_APPLICATIONS_CLOSED: ") and st2 == 409
          and msg(n5b).startswith("PORTAL_APPLICATIONS_CLOSED: "), f"{st} {f5b} | {st2} {n5b}")
    CI.put_master("CHANNEL_INTAKE_POLICY", PORTAL, portal_policy(enabled=False, principals=()),
                  "e2e portal: OFF, no principal")
    st, s5c = gw("POST", f"{PREFIX}/status", {"token": tok4})
    st2, u5c = gw("POST", f"{PREFIX}/status", {"token": token()})
    check("with the principal no longer named, status by the code is the unknown-code 404 (the same body)",
          st == 404 and st2 == 404 and CI.no_ts(s5c) == CI.no_ts(u5c), f"{st} {s5c} | {st2} {u5c}")
    CI.put_master("CHANNEL_INTAKE_POLICY", PORTAL, portal_policy(), "e2e portal: enable again")
    st, f5d = gw("GET", f"{PREFIX}/form")
    check("…PORTAL enabled again: the form reads 200", st == 200, f"{st} {f5d}")

    print("== B6. replay ==")
    c0 = pcounts()
    stored = (json.dumps(must(*po("GET", f"/api/applications/{app4}"), "stored app"), sort_keys=True),
              json.dumps(register_row(app4), sort_keys=True), json.dumps(CI.cp_by_ref(cp4["reference"]), sort_keys=True))
    st, r6 = submit(b4)
    check("the same code and body (a fresh challenge) is 200 with the same application",
          st == 200 and (r6 or {}).get("applicationRef") == app4 and set(r6) == VIEW_KEYS, f"{st} {r6}")
    changed = copy.deepcopy(b4)
    changed["application"]["requestedAmount"] = 99_000_000
    st, r7 = submit(changed)
    check("the same code with another body is 409 INTAKE_PAYLOAD_DIFFERS in the applicant's words",
          st == 409 and msg(r7).startswith("INTAKE_PAYLOAD_DIFFERS: ") and "start a new one" in msg(r7), f"{st} {r7}")
    check("…its answer carries none of the replay view's keys",
          isinstance(r7, dict) and set(r7) <= ERROR_KEYS and not (set(r7) & {"applicationRef", "documents",
          "documentsRequired", "receivedAt", "payloadDiffers", "channelView"}), r7)
    check("…nothing new on either side (domain counts)", pcounts() == c0, f"{c0} -> {pcounts()}")
    after = (json.dumps(must(*po("GET", f"/api/applications/{app4}"), "stored app"), sort_keys=True),
             json.dumps(register_row(app4), sort_keys=True), json.dumps(CI.cp_by_ref(cp4["reference"]), sort_keys=True))
    check("…the stored application, intake row and prospect are byte-identical", after == stored)
    rep = [e for e in must(*po("GET", f"/api/audit/subject?type=Application&id={app4}"), "audit")
           if e.get("eventType") == "CHANNEL_INTAKE_REPLAYED"]
    check("…exactly one CHANNEL_INTAKE_REPLAYED with payloadDiffers: true (the intake's existing record)",
          len([e for e in rep if (e.get("detail") or {}).get("payloadDiffers") is True]) == 1, rep)

    print("== B7. two parallel submits, one code ==")
    c0 = pcounts()
    tok7 = token()
    b7 = body(tok7, f"Parallel Weavers {RUN} Ltd")
    answers = [challenge(tok7)[1] for _ in range(2)]
    results = [None, None]

    def go(i):
        results[i] = gw("POST", PREFIX, b7, {"X-Captcha-Token": answers[i]})

    ts = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    refs = {(r[1] or {}).get("applicationRef") for r in results if r and r[0] == 200}
    c1 = pcounts()
    check("both answer 200 with ONE application", all(r and r[0] == 200 for r in results) and len(refs) == 1,
          results)
    check("…one application and one prospect were made", c1[0] == c0[0] + 1 and c1[3] == c0[3] + 1, f"{c0} {c1}")

    print("== B8. a required type missing ==")
    tok8 = token()
    st, v8 = submit(body(tok8, f"Half Pack {RUN} Ltd", docs=[fin_doc()]))
    check("INFORMATION_REQUIRED names the missing type", st == 200 and (v8 or {}).get("status") == "INFORMATION_REQUIRED"
          and v8.get("documentsRequired") == ["KYC_ID"], f"{st} {v8}")

    print("== B9. an EICAR document ==")
    st, v9 = submit(body(token(), f"Scanned Bad {RUN} Ltd",
                         docs=[fin_doc(), doc("kyc_id.txt", "KYC_ID", CI.EICAR)]))
    kyc = [d for d in (v9 or {}).get("documents", []) if d.get("declaredType") == "KYC_ID"]
    check("the EICAR document is NOT_ACCEPTED and does not count (INFORMATION_REQUIRED, KYC_ID)",
          st == 200 and [d.get("status") for d in kyc] == ["NOT_ACCEPTED"]
          and v9.get("status") == "INFORMATION_REQUIRED" and v9.get("documentsRequired") == ["KYC_ID"], f"{st} {v9}")
    if st == 200:
        st, vd = po("GET", f"/api/applications/{v9['applicationRef']}/intake", actor=REVIEWER)
        q9 = [d for d in (vd or {}).get("documents", []) if d.get("declaredType") == "KYC_ID"]
        check("the bank's verdict shows the quarantine (NOT_ACCEPTED, its refusal reason)",
              st == 200 and q9 and q9[0].get("liveVerdict") == "NOT_ACCEPTED" and q9[0].get("liveRefusal"),
              f"{st} {q9}")

    print("== B14. missing documents later ==")
    MORE = f"{PREFIX}/more-documents"

    def more(tok, docs):
        _, answer = challenge(tok)
        return gw("POST", MORE, {"token": tok, "documents": docs}, {"X-Captcha-Token": answer})

    def held(app_ref):
        return len((register_row(app_ref) or {}).get("documents") or [])

    app8 = (v8 or {}).get("applicationRef")
    c0, h0 = pcounts(), held(app8)
    st, b = gw("POST", MORE, {"token": tok8, "documents": [kyc_doc()]})
    check("no check answer: 400 CAPTCHA_REQUIRED, nothing written",
          st == 400 and msg(b).startswith("CAPTCHA_REQUIRED: ") and pcounts() == c0, f"{st} {msg(b)}")
    st, b = more(tok8, [fin_doc()])
    check("a type not missing is 400 PORTAL_DOCUMENT_NOT_REQUIRED, nothing written",
          st == 400 and msg(b).startswith("PORTAL_DOCUMENT_NOT_REQUIRED: ") and pcounts() == c0 and held(app8) == h0,
          f"{st} {msg(b)}")
    st, b = more(tok8, [doc("kyc_bad.txt", "KYC_ID", CI.EICAR)])
    check("an EICAR upload is NOT_ACCEPTED and the status stays INFORMATION_REQUIRED (KYC_ID)",
          st == 200 and b.get("status") == "INFORMATION_REQUIRED" and b.get("documentsRequired") == ["KYC_ID"]
          and [d.get("status") for d in b.get("documents", [])][-1] == "NOT_ACCEPTED" and set(b) == VIEW_KEYS, f"{st} {b}")
    st, b = more(tok8, [kyc_doc()])
    check("an upload of the missing type makes the application RECEIVED, the applicant's view only",
          st == 200 and b.get("status") == "RECEIVED" and b.get("documentsRequired") == [] and set(b) == VIEW_KEYS
          and len(b.get("documents", [])) == 3, f"{st} {b}")
    row8 = register_row(app8) or {}
    check("…the register keeps every document, the later ones marked receivedLater",
          [bool(d.get("receivedLater")) for d in row8.get("documents", [])] == [False, True, True], row8.get("documents"))
    st, b = more(tok8, [kyc_doc()])
    check("once RECEIVED, a further upload is 409 PORTAL_DOCUMENTS_NOT_EXPECTED",
          st == 409 and msg(b).startswith("PORTAL_DOCUMENTS_NOT_EXPECTED: "), f"{st} {msg(b)}")
    st, b = more(token(), [kyc_doc()])
    check("an unknown code is the status read's 404", st == 404 and msg(b).startswith("PORTAL_APPLICATION_NOT_FOUND: "),
          f"{st} {msg(b)}")
    # The cap under the lock: an application holding one document; eight parallel quarantined uploads (each keeps the
    # status INFORMATION_REQUIRED) can add at most four (maxDocuments 5).
    tok14 = token()
    st, v14 = submit(body(tok14, f"Cap Check {RUN} Ltd", docs=[fin_doc()]))
    app14 = must(st, v14, "the cap case's application")["applicationRef"]
    answers = [challenge(tok14)[1] for _ in range(8)]
    out = [None] * 8

    def up(i):
        out[i] = gw("POST", MORE, {"token": tok14, "documents": [doc(f"kyc_{i}.txt", "KYC_ID", CI.EICAR)]},
                    {"X-Captcha-Token": answers[i]})

    ts = [threading.Thread(target=up, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    oks = [r for r in out if r and r[0] == 200]
    caps = [r for r in out if r and r[0] == 409 and msg(r[1]).startswith("PORTAL_DOCUMENT_CAP: ")]
    # On SQLite the single writer serialises this as well, so this case cannot by itself prove the KeyedLock; the
    # lock's two-instance proof belongs to e2e_postgres_profile (handoff §7).
    check("eight parallel uploads stay within the cap: four accepted, four 409 PORTAL_DOCUMENT_CAP, five held",
          len(oks) == 4 and len(caps) == 4 and held(app14) == 5, f"{[r[0] if r else None for r in out]} held={held(app14)}")
    st, b = more(tok14, [doc("kyc_9.txt", "KYC_ID", CI.EICAR)])
    check("over the cap is 409 PORTAL_DOCUMENT_CAP", st == 409 and msg(b).startswith("PORTAL_DOCUMENT_CAP: "),
          f"{st} {msg(b)}")
    # The INTAKE leg (round 2, u3a-suites-ui-docs-9): once the bank moves the deal on, the view can still read
    # INFORMATION_REQUIRED, so the application's status is the guard that decides.
    tok14b = token()
    st, v14b = submit(body(tok14b, f"Moved On {RUN} Ltd", docs=[fin_doc()]))
    app14b = must(st, v14b, "the moved-on case's application")["applicationRef"]
    st, b = po("PATCH", f"/api/applications/{app14b}/status", {"status": "SPREADING"})
    check("(fixture) the bank moves the application to SPREADING", st == 200 and (b or {}).get("status") == "SPREADING",
          f"{st} {b}")
    st, s14b = gw("POST", f"{PREFIX}/status", {"token": tok14b})
    check("…status by its code still reads INFORMATION_REQUIRED (so the INTAKE leg is the one deciding)",
          st == 200 and (s14b or {}).get("status") == "INFORMATION_REQUIRED", f"{st} {s14b}")
    c14b, h14b = pcounts(), held(app14b)
    st, b = more(tok14b, [kyc_doc()])
    check("…a KYC_ID sent now is 409 PORTAL_DOCUMENTS_NOT_EXPECTED, nothing written",
          st == 409 and msg(b).startswith("PORTAL_DOCUMENTS_NOT_EXPECTED: ") and pcounts() == c14b
          and held(app14b) == h14b, f"{st} {msg(b)}")

    print("== B10. a self-asserted identifier never links ==")
    reg1, pan1 = f"U24110MH2010PTC{RUN[-6:]}", f"AAACP{RUN[-4:]}Q"
    reg2, pan2 = f"U24220MH2011PTC{RUN[-6:]}", f"AAACR{RUN[-4:]}Z"

    def obligor(name, reg, pan):
        return must(*call("POST", "/counterparty/api/counterparties", {
            "legalName": name, "registrationNo": reg, "pan": pan, "jurisdiction": JUR, "segment": "SME",
            "sector": "TEXTILES", "country": "IN", "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": RM}, actor=RM),
            f"obligor {name}")

    o1 = obligor(f"Real Dyes {RUN} Ltd", reg1, pan1)
    o2a = obligor(f"Twin Dyes A {RUN} Ltd", reg2, pan2)
    o2b = obligor(f"Twin Dyes B {RUN} Ltd", reg2, pan2)
    snap = {o["reference"]: json.dumps(CI.cp_by_ref(o["reference"]), sort_keys=True) for o in (o1, o2a, o2b)}
    obligor_snap.update(snap)
    st, v10 = submit(body(token(), f"Real Dyes {RUN} Ltd", registrationNo=reg1, pan=pan1))
    row10 = register_row((v10 or {}).get("applicationRef")) or {}
    w10 = " | ".join(row10.get("warnings") or [])
    check("typing an existing obligor's identifiers is a NEW prospect (not linked)",
          st == 200 and row10.get("matchKind") == "NEW_PROSPECT" and row10.get("counterpartyRef") != o1["reference"],
          f"{st} {row10}")
    check("…the register reads MATCH_NOT_LINKED … SELF_ASSERTED_IDENTIFIER for the obligor",
          f"MATCH_NOT_LINKED: {o1['reference']} SELF_ASSERTED_IDENTIFIER" in w10, w10)
    check("…the answer has B4's key set and status", set(v10 or {}) == VIEW_KEYS and v10.get("status") == "RECEIVED",
          v10)
    p1_ref = row10.get("counterpartyRef")
    st, v10b = submit(body(token(), f"Twin Dyes {RUN} Ltd", registrationNo=reg2, pan=pan2))
    row10b = register_row((v10b or {}).get("applicationRef")) or {}
    w10b = " | ".join(row10b.get("warnings") or [])
    check("two obligors sharing the typed set: still a NEW prospect, never AMBIGUOUS, both named SELF_ASSERTED",
          st == 200 and row10b.get("matchKind") == "NEW_PROSPECT" and f"{o2a['reference']} SELF_ASSERTED_IDENTIFIER" in w10b
          and f"{o2b['reference']} SELF_ASSERTED_IDENTIFIER" in w10b and set(v10b) == VIEW_KEYS, f"{st} {row10b}")
    check("…the obligors' records are byte-identical",
          {r: json.dumps(CI.cp_by_ref(r), sort_keys=True) for r in snap} == snap)

    print("== B11. an unadopted portal prospect never takes another channel's link ==")
    tok_on = CI.TOKENS[CI.ONLINE_ID]
    st, d11 = CI.deliver(CI.envelope("ONLINE", f"ON-{RUN}-P11", CI.customer(f"Real Dyes {RUN} Ltd",
                                                                           registrationNo=reg1, pan=pan1)),
                         token=tok_on)
    reg11 = CI.must(*call("GET", "/origination/api/intake", actor=REVIEWER), "the shared register")
    r11 = [r for r in reg11 if r.get("externalRef") == f"ON-{RUN}-P11"]
    w11 = " | ".join((r11[0].get("warnings") or []) if r11 else [])
    check("an ONLINE delivery with the first set links to the ONE real obligor (not AMBIGUOUS)",
          st == 200 and r11 and r11[0].get("counterpartyRef") == o1["reference"]
          and r11[0].get("matchKind") == "IDENTIFIER", f"{st} {msg(d11)} {r11}")
    check("…its register reads SELF_ASSERTED_UNADOPTED for the portal prospect",
          f"{p1_ref} SELF_ASSERTED_UNADOPTED" in w11, w11)

    print("== B11b. the unadopted portal prospect as the ONLY holder of the identifiers (round 2) ==")
    reg3, pan3 = f"U24330MH2012PTC{RUN[-6:]}", f"AAACS{RUN[-4:]}K"
    st, v11b = submit(body(token(), f"Sole Holder Dyes {RUN} Ltd", registrationNo=reg3, pan=pan3))
    row11b = register_row((v11b or {}).get("applicationRef")) or {}
    p3_ref = row11b.get("counterpartyRef")
    check("an applicant types a set no obligor holds: a NEW, unadopted portal prospect",
          st == 200 and row11b.get("matchKind") == "NEW_PROSPECT" and bool(p3_ref), f"{st} {row11b}")
    snap3 = json.dumps(CI.cp_by_ref(p3_ref), sort_keys=True)
    st, d11b = CI.deliver(CI.envelope("ONLINE", f"ON-{RUN}-P11B", CI.customer(f"Sole Holder Dyes {RUN} Ltd",
                                                                            registrationNo=reg3, pan=pan3)),
                          token=tok_on)
    reg11b = CI.must(*call("GET", "/origination/api/intake", actor=REVIEWER), "the shared register")
    r11b = [r for r in reg11b if r.get("externalRef") == f"ON-{RUN}-P11B"]
    w11b = " | ".join((r11b[0].get("warnings") or []) if r11b else [])
    check("an ONLINE delivery with that set is a NEW prospect, never linked to the portal prospect",
          st == 200 and r11b and r11b[0].get("matchKind") == "NEW_PROSPECT"
          and r11b[0].get("counterpartyRef") not in (None, p3_ref), f"{st} {msg(d11b)} {r11b}")
    check("…its register reads SELF_ASSERTED_UNADOPTED for the portal prospect",
          f"{p3_ref} SELF_ASSERTED_UNADOPTED" in w11b, w11b)
    check("…the portal prospect is byte-identical", json.dumps(CI.cp_by_ref(p3_ref), sort_keys=True) == snap3)

    print("== B12. adoption ==")
    p1 = CI.cp_by_ref(p1_ref) or {}
    st, b = call("POST", f"/counterparty/api/initiation/intake/{p1.get('id')}/adopt",
                 {"reason": "e2e portal: identity checked by the bank"}, actor=ADOPTER)
    check("a person holding originate adopts the portal prospect with a reason", st == 200, f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/initiation/prospects/{p1.get('id')}/approve", actor=ADOPTER)
    check("…the adopter cannot approve it (403, maker != checker)", st == 403, f"{st} {msg(b)}")
    check("…rmId stays null", (CI.cp_by_ref(p1_ref) or {}).get("rmId") is None)
    c0 = CI.counts()
    st, d12 = CI.deliver(CI.envelope("ONLINE", f"ON-{RUN}-P12", CI.customer(f"Real Dyes {RUN} Ltd",
                                                                           registrationNo=reg1, pan=pan1)),
                         token=tok_on)
    check("once adopted, a fresh ONLINE delivery with those identifiers is AMBIGUOUS (the rule is the adoption)",
          st == 409 and "INTAKE_COUNTERPARTY_AMBIGUOUS" in msg(d12) and CI.counts() == c0, f"{st} {msg(d12)}")

    print("== B13. figures of record ==")
    check("the fixture deal's figures are byte-identical across Parts A and B", figures(fixture) == before)
    check("the B10 obligors are byte-identical after B11's linking delivery and B12's adoption",
          {r: json.dumps(CI.cp_by_ref(r), sort_keys=True) for r in obligor_snap} == obligor_snap)
    # Round 2 (u3a-suites-ui-docs-6): the shared risk and decision services never see a private application, so a
    # read of app4 there could not fail. What the page could move is the application's own status: it stays INTAKE,
    # derived by origination (no lifecycle event reached it). The fixture check above is the control: it requires the
    # fixture's rating and pricing to be stated.
    st, a13 = po("GET", f"/api/applications/{app4}")
    check("the portal application is still INTAKE on the origination's own basis (nothing rated, priced or decided it)",
          st == 200 and (a13 or {}).get("status") == "INTAKE" and a13.get("statusBasis") == "ORIGINATION",
          f"{st} {(a13 or {}).get('status')} {(a13 or {}).get('statusBasis')}")

    print("== B16. the anonymous door is rate-limited ==")
    lim = priv.limited_gateway()
    must(200 if lim else None, lim, "the rate-limited private gateway")
    answers = [http(lim, "GET", f"{PREFIX}/form", headers={"X-Actor": f"e2e.rotating.{i}"}) for i in range(6)]
    check("five token-less form reads from one address are answered (200)",
          [a[0] for a in answers[:5]] == [200] * 5, [a[0] for a in answers])
    st6, b6 = answers[5]
    check("…the sixth is 429 RATE_LIMITED, one sentence (a rotating X-Actor is stripped, so the caller's address is the key)",
          st6 == 429 and (b6 or {}).get("code") == "RATE_LIMITED" and bool(msg(b6)), f"{st6} {b6}")
    st, b, hdrs = http_headers(lim, "GET", f"{PREFIX}/form")
    check("…with Retry-After", st == 429 and any(k.lower() == "retry-after" for k in hdrs), f"{st} {hdrs}")

    print("== B17. no tracking code is stored, logged or echoed (round 2, u3a-suites-ui-docs-3) ==")
    texts = {}
    for name in ("origination.log", "gateway.log", "gateway-limited.log", "gateway-echo.log"):
        path = os.path.join(priv.data, name)
        if os.path.exists(path):
            texts[name] = open(path, errors="ignore").read()
    texts["private audit of the application"] = json.dumps(
        must(*po("GET", f"/api/audit/subject?type=Application&id={app4}"), "audit"))
    texts["the stored application"] = json.dumps(must(*po("GET", f"/api/applications/{app4}"), "stored app"))
    texts["the private register"] = json.dumps(must(*po("GET", "/api/intake", actor=REVIEWER), "register"))
    texts["the shared prospect"] = json.dumps(CI.cp_by_ref(cp4["reference"]))
    texts["the shared prospect's audit"] = json.dumps(must(*call(
        "GET", f"/counterparty/api/audit/subject?type=Counterparty&id={cp4['reference']}", actor=RM), "cp audit"))
    check("(control) the private origination's log and the audit trails were read",
          "origination.log" in texts and len(texts["origination.log"]) > 1000
          and "CHANNEL_INTAKE_ACCEPTED" in texts["private audit of the application"], sorted(texts))
    leaks = sorted({name for name, t in texts.items() for tok in DRAWN if tok in t})
    check(f"none of the {len(DRAWN)} tracking codes drawn appears in any of {len(texts)} logs, trails or records",
          not leaks, leaks)


if __name__ == "__main__":
    CI.finish(main, sys.modules[__name__], CI, CC)
