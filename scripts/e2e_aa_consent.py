#!/usr/bin/env python3
"""e2e_aa_consent — week U3, lane d: Account Aggregator data only inside a registered, live consent.

SELF-CONTAINED: a private stack (config, counterparty, origination; the DATA egress boot list 127.0.0.1 only) and the
multi-domain CONTRACT STUB (scripts/external_data_stub.py, unedited: AA answers are varied by wrapping its `sample`
at run time). No real Account Aggregator is reachable; every handle and customer handle here is synthetic.

  A. the policy: AA_CONSENT_POLICY ships ILLUSTRATIVE and OFF; the validator refuses each bad payload at submit, in a
     bulk and at approval; a jurisdiction-scoped record is 400 at submit, in a bulk and at approval (one global record,
     nothing scoped stored); maker != checker; the fixture turns it on.
  B. registration refusals, nothing stored: X-Actor 400, AI agent 403, ANALYST 403, unknown counterparty 404, policy
     OFF 409, provider not AA 409, each term problem 400 (the customer handle never echoed), each CONSENT_RECORD
     failure 409, a duplicate handle 409.
  C. registration: ACTIVE, event 1 (who and why), the masked customer handle only.
  D. the gate refuses, nothing sent: no consent, a free-typed handle, another counterparty's consent, PAUSED, REVOKED,
     not yet in force, EXPIRED (planted; the EXPIRED event recorded once, SYSTEM), another provider, an FI type outside
     the consent, a non-landable type (400), a range outside, the policy OFF (and back on), the CONSENT_RECORD withdrawn
     (REVOKED by SYSTEM, resume 409), a consent handle typed on an MCA and on a GSTN fetch (400).
  E. the gate admits: fiRequest and the minimised subject on the wire, the record and the call row name the consent;
     no SERVED_FROM_RECORD for AA; PERIODIC {MONTH, 2} refuses the third request (a call-log row, nothing sent);
     ONETIME refuses the second; a quota refusal does not count; four parallel requests at {DAY, 2} send exactly two.
     The first admitted AA fetch is the private counterparty JVM's first quota reservation (the namespace registered
     statically).
  F. an answer outside the consent (period before / after, another handle, an FI type not stated): the call row
     OUTSIDE_CONSENT, NOT_STATED, nothing lands, the evidence kept, the request counted.
  G. transitions: pause / resume / revoke refusals, gap-free append-only events, every audit event names the person
     and the reason.
  -. config-service down: a registration and a fetch are 502, nothing stored or sent; the sweep changes nothing.
  K. the running-bank procedure: the pre-lane purposes gain the two categories by a maker-checker edit that lands on
     the fresh payload byte for byte; the two retention rules are held.
  L. the sweep: a planted expiry and a withdrawn CONSENT_RECORD are recorded once each (SYSTEM); a second run records
     nothing; run-now is a person's act.
  B'. the register is listed one counterparty at a time (no counterpartyRef 400); a customer handle over the length cap
     is 400, never echoed, nothing stored.
  M. a consent handle is an identifier of the AA domain only: EXTERNAL_DATA_DOMAIN refuses consentHandle on the
     built-in MCA record and on a FACTS record at submit, in a bulk and at approval (planted); the AA record keeps it.
  H. personal data: both categories declared, the DSR export carries the masked handle only, the retention dry run
     changes nothing, an eligible consent and statement read REFUSED_OBLIGATION (the Tier-1 rules).
  C'. the sweep: the clear customer handle is in no response, refusal, list, audit trail, call row, stub hit, export or
     stored byte.
  I. figures of record unchanged: the counterparty master, the application, the GSTN record, KYC and screening.
  J. rows present: V109.491 and V106.490 over populated floor stores (V109.390 / V106.390).

Run:  python3 scripts/e2e_aa_consent.py        (needs: mvn -DskipTests clean package)
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import external_data_stub as XS  # noqa: E402
import e2e_connector_hub as D3  # noqa: E402  (its helpers only; importing does not run it)
import _aa_consent_fixture as AAC  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
R = H.Results()
check = R.check
XD = "/api/external-data"
AC = "/api/aa-consents"
SUF = uuid.uuid4().hex[:6].upper()
CLEAR = f"clear.{SUF.lower()}@aa-suite"          # the customer's AA handle: must never be read back in clear
TODAY = dt.datetime.now(dt.timezone.utc).date()   # the server decides dates in UTC (AaConsentState.today())
SEEN = []                                          # every response body read, for the CLEAR sweep

# every body any helper reads (the suite's call(), the hub helpers, the fixture) joins the sweep
_H_CALL = H.call


def _swept_call(*a, **k):
    r = _H_CALL(*a, **k)
    try:
        body = r[1]
        SEEN.append(body if isinstance(body, str) else json.dumps(body, default=str))
    except Exception:  # noqa: BLE001 — a body that cannot be rendered is still rendered by str()
        SEEN.append(str(r))
    return r


H.call = _swept_call

# ---------------------------------------------------------------- answer variants (wrap the stub's sample at run time)
VARIANT = {"mode": None}
_SAMPLE = XS.sample


def _sample(domain, subject, mode):
    d = _SAMPLE(domain, subject, mode)
    v = VARIANT["mode"]
    if domain == "aa" and v and isinstance(d, dict):
        d = dict(d)
        if v == "before":
            d["periodFrom"] = (TODAY - dt.timedelta(days=3 * 365)).isoformat()
        elif v == "after":
            d["periodTo"] = (TODAY + dt.timedelta(days=20)).isoformat()
        elif v == "handle":
            d["consentHandle"] = "AAH-SOMEONE-ELSES"
        elif v == "no_fi":
            d.pop("accountType", None)
        elif v == "unmapped":
            d["accountType"] = "LOAN_ACCOUNT"
        elif v == "fi_other":
            d["fiType"] = "TERM_DEPOSIT"
    return d


XS.sample = _sample


def call(base, method, path, body=None, actor="analyst.user"):
    s, b = H.call(base, method, path, body, actor=actor)
    SEEN.append(json.dumps(b, default=str) if not isinstance(b, str) else b)
    return s, b


def msg(b):
    return json.dumps(b) if not isinstance(b, str) else b


# ---------------------------------------------------------------- the private stores

class Stores:
    def __init__(self, stack):
        self.dir = stack.data_dir

    def db(self, svc):
        return os.path.join(self.dir, f"{svc}.db")

    def q(self, svc, sql, args=()):
        con = sqlite3.connect(self.db(svc), timeout=30)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def x(self, svc, sql, args=()):
        con = sqlite3.connect(self.db(svc), timeout=30)
        try:
            n = con.execute(sql, args).rowcount
            con.commit()
            return n
        finally:
            con.close()

    def consents(self):
        return self.q("counterparty", "SELECT count(*) FROM aa_consents")[0][0]

    def events_hash(self):
        rows = self.q("counterparty", "SELECT id, consent_id, seq, from_status, to_status, actor, actor_type, source, "
                                      "reason, occurred_at FROM aa_consent_events ORDER BY id")
        return len(rows), hashlib.sha256(json.dumps(rows, default=str).encode()).hexdigest(), rows

    def records(self, cp_ref, domain="AA"):
        return self.q("origination", "SELECT count(*) FROM external_data_records WHERE counterparty_ref = ? AND domain = ?",
                      (cp_ref, domain))[0][0]


def same_shape(old, day):
    """`day` written in the stored representation of `old` (the dialect's own shape, never a guessed format)."""
    if isinstance(old, (int, float)):
        return int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp() * 1000)
    s = str(old)
    if len(s) > 10:
        return day.isoformat() + s[10:]
    return day.isoformat()


def shifted(old, days):
    """A stored instant moved `days` back, written in its own stored representation (epoch millis or text)."""
    if isinstance(old, (int, float)):
        return int(old - days * 86400 * 1000)
    s = str(old)
    iso = s.replace(" ", "T").replace("Z", "+00:00")
    d = dt.datetime.fromisoformat(iso) - dt.timedelta(days=days)
    out = d.isoformat(sep=s[10] if len(s) > 10 else "T")
    if s.endswith("Z") and out.endswith("+00:00"):
        out = out[:-6] + "Z"
    return out


# ---------------------------------------------------------------- the suite

def run(stack, stub):
    hub = D3.Hub(stack, stub)
    cfg, cp_url, orig = hub.cfg, hub.cp, hub.orig
    st_ = Stores(stack)
    D3.seed_actor(cfg, "ai.aa.agent", "AA agent (regression)", ["AI_AGENT", "CREDIT_OPS"])
    D3.seed_actor(cfg, "credit.admin.aa", "Credit Administration (regression)", ["CREDIT_ADMIN"])
    reg = AAC.seed_registrar(cfg, cp_url, "aa.registrar.e2e")
    H.call(cp_url, "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
    cp1 = D3.make_cp(stack, "AA Consent Steel Pvt Ltd")
    cp2 = D3.make_cp(stack, "AA Consent Second Alloys Pvt Ltd")
    cp3 = D3.make_cp(stack, "AA Consent Erasure Textiles Pvt Ltd")
    app1 = make_app(orig, cp1)
    app3 = make_app(orig, cp3)
    # providers: two AA on the stub, one MCA and one GSTN; the AA routing names AA_ALPHA (a consent names its own)
    hub.put_provider("AA_ALPHA", "AA", "aaalpha")
    hub.put_provider("AA_BETA", "AA", "aabeta")
    hub.put_provider("AA_QUOTA", "AA", "aaquota", quota=1, period="DAY")
    hub.put_provider("AA_RACE", "AA", "aarace")
    hub.put_provider("AA_ONCE", "AA", "aaonce")
    hub.put_provider("AA_OUT", "AA", "aaout")
    hub.put_provider("MCA_AAX", "MCA", "mcaaax")
    hub.put_provider("GSTN_AAX", "GSTN", "gstnaax")
    hub.route("AA", ["AA_ALPHA"])
    hub.route("MCA", ["MCA_AAX"])
    hub.route("GSTN", ["GSTN_AAX"])
    before_master = {c["reference"]: D3.master_snapshot(stack, c["id"]) for c in (cp1, cp2)}
    before_app = H.canon(call(orig, "GET", f"/api/applications/{app1}")[1])
    before_screen = H.canon(call(cp_url, "GET", f"/api/counterparties/{cp1['id']}/screening", actor="compliance.officer")[1])
    FIG = {}

    def figures_unchanged(tag):
        """Round 2 (u3d-th-9): the figures of record compared after every section, not only at the end."""
        diffs = []
        if not all(D3.master_snapshot(stack, c["id"]) == before_master[c["reference"]] for c in (cp1, cp2)):
            diffs.append("counterparty master")
        if H.canon(call(orig, "GET", f"/api/applications/{app1}")[1]) != before_app:
            diffs.append("application")
        if H.canon(call(cp_url, "GET", f"/api/counterparties/{cp1['id']}/screening", actor="compliance.officer")[1]) != before_screen:
            diffs.append("screening")
        if "gstn" in FIG and H.canon(call(orig, "GET", f"{XD}/records/{FIG['gstn'][0]}")[1]) != FIG["gstn"][1]:
            diffs.append("GSTN record")
        check(f"{tag} (end of section) the figures of record are byte-identical (master, application, screening"
              + (", GSTN record" if "gstn" in FIG else "") + ")", not diffs, str(diffs))

    # ============================================================== A
    print("\n-- A. the policy: ILLUSTRATIVE and OFF as shipped; the validator; maker != checker --")
    shipped = AAC.policy(cfg)
    check("A the shipped AA_CONSENT_POLICY/DEFAULT is ILLUSTRATIVE and OFF",
          isinstance(shipped, dict) and shipped.get("active") is False and shipped.get("illustrative") is True, msg(shipped))
    s, b = AAC.register(cp_url, AAC.consent_body(cp1["reference"], "CNS-NONE", customer=CLEAR), reg)
    check("A with the policy OFF a registration is 409 AA_CONSENT_POLICY_OFF", s == 409 and "AA_CONSENT_POLICY_OFF" in msg(b),
          f"{s} {msg(b)[:200]}")
    fi_two = [shipped["fiTypes"][0], {"code": "TERM_DEPOSIT", "label": "Term deposit statement (suite)", "landable": False}]
    bad = [
        ("a key other than DEFAULT", "OTHER", dict(shipped)),
        ("an unknown key", "DEFAULT", dict(shipped, colour="blue")),
        ("landable true on a non-DEPOSIT code", "DEFAULT",
         dict(shipped, fiTypes=fi_two[:1] + [dict(fi_two[1], landable=True)])),
        ("an unanchored customer-handle pattern", "DEFAULT", dict(shipped, customerHandlePattern="[a-z]+@[a-z]+")),
        ("an out-of-range cap", "DEFAULT", dict(shipped, maxValidityMonths=61)),
        ("an accountTypes value naming no FI type", "DEFAULT", dict(shipped, accountTypes={"CURRENT": "NOT_A_TYPE"})),
    ]
    for label, key, payload in bad:
        s, b = D3.submit_master(cfg, AAC.POLICY_TYPE, key, payload)
        check(f"A submit refuses {label} (400)", s == 400 and AAC.POLICY_TYPE in msg(b), f"{s} {msg(b)[:200]}")
        s, b = call(cfg, "POST", f"/api/masters/{AAC.POLICY_TYPE}/bulk", [{"recordKey": key, "payload": payload}],
                    actor="config.admin")
        check(f"A a bulk row with {label} is refused (400)", s == 400, f"{s} {msg(b)[:200]}")
    # at approval: a valid PENDING record whose payload is replaced underneath the API, one bad payload at a time
    s, pend = D3.submit_master(cfg, AAC.POLICY_TYPE, "DEFAULT", dict(shipped))
    pid = (pend or {}).get("id")
    for label, key, payload in bad[1:]:
        n = st_.x("config", "UPDATE master_records SET payload = ? WHERE id = ? AND status = 'PENDING_APPROVAL'",
                  (json.dumps(payload), pid))
        s, b = D3.approve(cfg, pend)
        check(f"A approval refuses {label} (400), the record stays PENDING", n == 1 and s == 400
              and st_.q("config", "SELECT status FROM master_records WHERE id = ?", (pid,))[0][0] == "PENDING_APPROVAL",
              f"{n} {s} {msg(b)[:200]}")
    call(cfg, "POST", f"/api/masters/records/{pid}/reject?comment=e2e-aa-consent-probe", actor="config.checker")
    # the policy is ONE global record: a jurisdiction is refused at submit, in a bulk and at approval (requireGlobal)
    def scoped_rows():
        return st_.q("config", "SELECT count(*) FROM master_records WHERE master_type = ? AND jurisdiction IS NOT NULL "
                               "AND jurisdiction <> ''", (AAC.POLICY_TYPE,))[0][0]

    n_rows = st_.q("config", "SELECT count(*) FROM master_records WHERE master_type = ?", (AAC.POLICY_TYPE,))[0][0]
    s, b = call(cfg, "POST", f"/api/masters/{AAC.POLICY_TYPE}",
                {"recordKey": "DEFAULT", "jurisdiction": "IN-RBI", "payload": dict(shipped)}, actor="config.admin")
    check("A a jurisdiction-scoped AA_CONSENT_POLICY is 400 at submit, naming the jurisdiction (one global record)",
          s == 400 and "IN-RBI" in msg(b) and "global" in msg(b), f"{s} {msg(b)[:200]}")
    s, b = call(cfg, "POST", f"/api/masters/{AAC.POLICY_TYPE}/bulk",
                [{"recordKey": "DEFAULT", "jurisdiction": "IN-RBI", "payload": dict(shipped)}], actor="config.admin")
    check("A ...and a bulk row carrying a jurisdiction is 400", s == 400 and "IN-RBI" in msg(b), f"{s} {msg(b)[:200]}")
    s, pend = D3.submit_master(cfg, AAC.POLICY_TYPE, "DEFAULT", dict(shipped))
    pid = (pend or {}).get("id")
    n = st_.x("config", "UPDATE master_records SET jurisdiction = 'IN-RBI' WHERE id = ? AND status = 'PENDING_APPROVAL'",
              (pid,))
    s2, b2 = D3.approve(cfg, pend)
    still = st_.q("config", "SELECT status FROM master_records WHERE id = ?", (pid,))
    check("A ...and at approval a PENDING record given a jurisdiction underneath the API is 400, still PENDING",
          s == 200 and n == 1 and s2 == 400 and "IN-RBI" in msg(b2) and still and still[0][0] == "PENDING_APPROVAL",
          f"{s} {n} {s2} {msg(b2)[:200]} {still}")
    st_.x("config", "UPDATE master_records SET jurisdiction = NULL WHERE id = ?", (pid,))
    call(cfg, "POST", f"/api/masters/records/{pid}/reject?comment=e2e-aa-consent-scoped", actor="config.checker")
    check("A ...nothing scoped was stored: no AA_CONSENT_POLICY row carries a jurisdiction, one probe row only (rejected),"
          " and the policy read is still the shipped one",
          scoped_rows() == 0 and st_.q("config", "SELECT count(*) FROM master_records WHERE master_type = ?",
                                       (AAC.POLICY_TYPE,))[0][0] == n_rows + 1 and AAC.policy(cfg) == shipped,
          f"scoped={scoped_rows()}")
    s, rec = D3.submit_master(cfg, AAC.POLICY_TYPE, "DEFAULT", dict(shipped, active=True))
    s2, _ = D3.approve(cfg, rec, checker="config.admin")
    check("A the policy is maker-checker: its maker cannot approve it (403, segregation of duties)", s == 200 and s2 == 403, f"{s} {s2}")
    call(cfg, "POST", f"/api/masters/records/{(rec or {}).get('id')}/reject?comment=e2e-aa-consent-maker", actor="config.checker")
    restore_policy = AAC.enable_policy(cfg, fiTypes=fi_two)
    on = AAC.policy(cfg)
    check("A the fixture turns it on (a second person approves): active, with a non-landable FI type for the suite",
          on.get("active") is True and [f["code"] for f in on["fiTypes"]] == ["DEPOSIT", "TERM_DEPOSIT"], msg(on))

    # ============================================================== B
    print("\n-- B. registration refusals: nothing is stored --")
    n0 = st_.consents()
    rk = f"CNS-B-{SUF}"
    AAC.consent_record(cfg, rk, cp1["reference"])
    good = AAC.consent_body(cp1["reference"], rk, customer=CLEAR)
    for label, actor, code in [("no X-Actor", None, 400), ("an AI agent holding CREDIT_OPS", "ai.aa.agent", 403),
                               ("an ANALYST", "analyst.user", 403)]:
        s, b = AAC.register(cp_url, good, actor)
        check(f"B {label} -> {code}", s == code, f"{s} {msg(b)[:200]}")
    s, b = AAC.register(cp_url, dict(good, counterpartyRef="CP-NO-SUCH"), reg)
    check("B an unknown counterparty -> 404", s == 404, f"{s} {msg(b)[:200]}")
    AAC.set_policy(cfg, dict(on, active=False))
    s, b = AAC.register(cp_url, good, reg)
    check("B the policy switched OFF -> 409 AA_CONSENT_POLICY_OFF", s == 409 and "AA_CONSENT_POLICY_OFF" in msg(b), f"{s} {msg(b)[:200]}")
    AAC.set_policy(cfg, on)
    s, b = AAC.register(cp_url, dict(good, aaProviderCode="MCA_AAX"), reg)
    check("B a provider that is not an Account Aggregator -> 409 AA_CONSENT_PROVIDER_NOT_AA",
          s == 409 and "AA_CONSENT_PROVIDER_NOT_AA" in msg(b), f"{s} {msg(b)[:200]}")
    terms = [
        ("a customer handle of the wrong shape", dict(good, customerHandle="NOT A HANDLE " + CLEAR)),
        ("no consent handle", dict(good, consentHandle="")),
        ("an unknown purpose code", dict(good, purposeCode="AA_MARKETING")),
        ("an FI type the policy does not list", dict(good, fiTypes=["MUTUAL_FUND"])),
        ("dataFrom after dataTo", dict(good, dataFrom=TODAY.isoformat(), dataTo=(TODAY - dt.timedelta(days=5)).isoformat())),
        ("a range past the policy's 24 months", dict(good, dataFrom=(TODAY - dt.timedelta(days=800)).isoformat())),
        ("a validity past the policy's 12 months", dict(good, consentExpiry=(TODAY + dt.timedelta(days=400)).isoformat())),
        ("an expiry in the past", dict(good, consentStart=(TODAY - dt.timedelta(days=9)).isoformat(),
                                       consentExpiry=(TODAY - dt.timedelta(days=1)).isoformat(),
                                       dataTo=(TODAY - dt.timedelta(days=2)).isoformat())),
        ("an unknown fetch type", dict(good, fetchType="STREAM")),
        ("a frequency past the policy's 4", dict(good, frequency={"unit": "DAY", "value": 9})),
        ("a frequency unit the policy does not list", dict(good, frequency={"unit": "HOUR", "value": 1})),
        ("a date that is not a date", dict(good, dataFrom="last year")),
    ]
    for label, body in terms:
        s, b = AAC.register(cp_url, body, reg)
        check(f"B {label} -> 400 AA_CONSENT_TERMS, the customer handle never echoed",
              s == 400 and "AA_CONSENT_TERMS" in msg(b) and CLEAR not in msg(b), f"{s} {msg(b)[:240]}")
    # the CONSENT_RECORD (G3) failures, in the order the service checks them
    k_wd, k_oth, k_pur, k_scope, k_given = (f"CNS-{t}-{SUF}" for t in ("WD", "OTH", "PUR", "SCOPE", "GIVEN"))
    AAC.consent_record(cfg, k_wd, cp1["reference"])
    wd = AAC.consent_record_payload(cfg, k_wd)
    AAC.govern(cfg, "CONSENT_RECORD", k_wd, dict(wd, withdrawnAt=TODAY.isoformat()))
    AAC.consent_record(cfg, k_oth, cp2["reference"])
    AAC.consent_record(cfg, k_pur, cp1["reference"], purpose="LOAN_MONITORING")
    AAC.consent_record(cfg, k_scope, cp1["reference"], categories=("COUNTERPARTY_IDENTIFIERS",))
    AAC.consent_record(cfg, k_given, cp1["reference"], given_at=TODAY)
    g3 = [("absent", dict(good, consentRecordKey=f"CNS-NONE-{SUF}"), "AA_CONSENT_RECORD_NOT_FOUND"),
          ("withdrawn", dict(good, consentRecordKey=k_wd), "AA_CONSENT_RECORD_WITHDRAWN"),
          ("of another subject", dict(good, consentRecordKey=k_oth), "AA_CONSENT_RECORD_SUBJECT"),
          ("for another purpose", dict(good, consentRecordKey=k_pur), "AA_CONSENT_RECORD_PURPOSE"),
          ("scoped without AA_STATEMENTS", dict(good, consentRecordKey=k_scope), "AA_CONSENT_RECORD_SCOPE"),
          ("given after the consent starts", dict(good, consentRecordKey=k_given,
                                                  consentStart=(TODAY - dt.timedelta(days=1)).isoformat()),
           "AA_CONSENT_BEFORE_RECORD")]
    for label, body, code in g3:
        s, b = AAC.register(cp_url, body, reg)
        check(f"B a CONSENT_RECORD {label} -> 409 {code}", s == 409 and code in msg(b) and CLEAR not in msg(b),
              f"{s} {msg(b)[:240]}")
    # the purpose inactive: the record names LOAN_MONITORING, which is switched off for one registration
    k_mon = f"CNS-MON-{SUF}"
    AAC.consent_record(cfg, k_mon, cp1["reference"], purpose="LOAN_MONITORING")
    lm = call(cfg, "GET", "/api/masters/PROCESSING_PURPOSE/LOAN_MONITORING")[1].get("payload")
    try:
        AAC.govern(cfg, "PROCESSING_PURPOSE", "LOAN_MONITORING", dict(lm, active=False))
        s, b = AAC.register(cp_url, dict(good, consentRecordKey=k_mon, purposeCode="AA_LOAN_MONITORING"), reg)
        check("B the PROCESSING_PURPOSE inactive -> 409 AA_PURPOSE_NOT_ACTIVE", s == 409 and "AA_PURPOSE_NOT_ACTIVE" in msg(b),
              f"{s} {msg(b)[:240]}")
    finally:
        AAC.govern(cfg, "PROCESSING_PURPOSE", "LOAN_MONITORING", lm)
    check("B nothing was stored by any refusal (aa_consents count unchanged)", st_.consents() == n0, f"{n0} -> {st_.consents()}")

    # ============================================================== C
    print("\n-- C. registration --")
    s, c1 = AAC.register(cp_url, dict(good, frequency={"unit": "MONTH", "value": 2}), reg)
    ev = (c1 or {}).get("events") or []
    check("C registered ACTIVE and live, AAC-<id>, under the CONSENT_RECORD version it was checked against",
          s == 200 and c1.get("status") == "ACTIVE" and c1.get("live") is True and str(c1.get("reference", "")).startswith("AAC-")
          and c1.get("consentRecordKey") == rk and c1.get("consentRecordVersion") == 1, f"{s} {msg(c1)[:300]}")
    check("C event 1: REGISTERED by the registrar, a person, with why",
          len(ev) == 1 and ev[0]["seq"] == 1 and ev[0]["toStatus"] == "ACTIVE" and ev[0]["actor"] == reg
          and ev[0]["actorType"] == "HUMAN" and ev[0]["source"] == "REGISTERED" and ev[0].get("reason"), msg(ev))
    check("C the customer handle is shown masked only", c1.get("customerHandleMasked") and CLEAR not in msg(c1)
          and "customerHandle" not in c1, msg(c1)[:300])
    s, b = AAC.register(cp_url, dict(good, consentRecordKey=rk), reg)
    check("B a duplicate consent handle -> 409 AA_CONSENT_HANDLE_TAKEN, nothing stored",
          s == 409 and "AA_CONSENT_HANDLE_TAKEN" in msg(b) and st_.consents() == n0 + 1, f"{s} {msg(b)[:200]}")
    trail = H.audit(stack, "counterparty", "AaConsent", c1["reference"])
    SEEN.append(json.dumps(trail))
    check("C audited AA_CONSENT_REGISTERED (HUMAN, the registrar)", any(e.get("eventType") == "AA_CONSENT_REGISTERED"
          and e.get("actor") == reg and e.get("actorType") == "HUMAN" for e in trail), msg(trail)[:300])

    # ============================================================== D
    print("\n-- D. the gate refuses; the stub receives nothing --")
    hits0 = len(stub.hits())

    provoked = {}   # per counterparty: the gate's own refusals (a handle on another domain is refused before the gate)
    call_max0 = max([c.get("id") or 0 for c in hub.calls()] or [0])

    def refused(label, s, b, code, status=409, cp=None):
        if code != "AA_CONSENT_HANDLE_NOT_FOR_DOMAIN":
            provoked.setdefault((cp or cp1)["reference"], []).append(code)
        new_calls = [c for c in hub.calls() if (c.get("id") or 0) > call_max0]
        check(f"D {label} -> {status} {code}, nothing sent, no call-log row", s == status and code in msg(b)
              and len(stub.hits()) == hits0 and not new_calls,
              f"{s} {msg(b)[:240]} hits {len(stub.hits())}/{hits0} new calls {msg(new_calls)[:200]}")

    s, b = hub.ofetch(cp1["reference"], "AA")
    refused("no consent", s, b, "AA_CONSENT_REQUIRED")
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentHandle": "AA-CONSENT-0001"})
    refused("an unregistered free-typed handle", s, b, "AA_CONSENT_NOT_REGISTERED")
    c_other = AAC.live_consent(cfg, cp_url, cp2["reference"], reg, customer=CLEAR)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_other["reference"]})
    refused("another counterparty's consent", s, b, "AA_CONSENT_OTHER_COUNTERPARTY")
    c_p = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR)
    move(cp_url, c_p, "pause", reg)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_p["reference"]})
    refused("a PAUSED consent", s, b, "AA_CONSENT_NOT_LIVE")
    c_r = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR)
    move(cp_url, c_r, "revoke", reg)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_r["reference"]})
    refused("a REVOKED consent", s, b, "AA_CONSENT_NOT_LIVE")
    c_f = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR, start=TODAY + dt.timedelta(days=3))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_f["reference"]})
    refused("a consent not yet in force", s, b, "AA_CONSENT_NOT_LIVE")
    check("D ...its view states notBefore", call(cp_url, "GET", f"{AC}/{c_f['reference']}", actor=reg)[1].get("notBefore")
          == (TODAY + dt.timedelta(days=3)).isoformat(), "")
    # EXPIRED: planted in the private store, in the column's stored representation
    c_x = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR)
    old = st_.q("counterparty", "SELECT consent_expiry FROM aa_consents WHERE reference = ?", (c_x["reference"],))[0][0]
    n = st_.x("counterparty", "UPDATE aa_consents SET consent_expiry = ? WHERE reference = ?",
              (same_shape(old, TODAY - dt.timedelta(days=1)), c_x["reference"]))
    check("D the expiry is planted as yesterday, in the shape the store holds (non-vacuity)", n == 1, f"{old!r}")
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_x["reference"]})
    refused("an EXPIRED consent", s, b, "AA_CONSENT_NOT_LIVE")
    v = call(cp_url, "GET", f"{AC}/{c_x['reference']}", actor=reg)[1]
    exp = [e for e in v.get("events") or [] if e.get("toStatus") == "EXPIRED"]
    check("D ...the first refusal recorded the EXPIRED event, SYSTEM, sourced EXPIRY",
          v.get("status") == "EXPIRED" and len(exp) == 1 and exp[0]["actorType"] == "SYSTEM" and exp[0]["source"] == "EXPIRY",
          msg(v.get("events")))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_x["reference"]})
    refused("an EXPIRED consent, a second time", s, b, "AA_CONSENT_NOT_LIVE")
    v = call(cp_url, "GET", f"{AC}/{c_x['reference']}", actor=reg)[1]
    check("D ...a second refusal records none", len([e for e in v.get("events") or [] if e.get("toStatus") == "EXPIRED"]) == 1,
          msg(v.get("events")))
    c_b = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_BETA", customer=CLEAR)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_b["reference"], "providerCode": "AA_ALPHA"})
    refused("a provider other than the consent's", s, b, "AA_CONSENT_PROVIDER_MISMATCH")
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"], "fiTypes": ["TERM_DEPOSIT"]})
    refused("an FI type outside the consent", s, b, "AA_CONSENT_FI_TYPE_NOT_COVERED")
    c_t = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR, fi_types=("DEPOSIT", "TERM_DEPOSIT"))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_t["reference"], "fiTypes": ["TERM_DEPOSIT"]})
    refused("a non-landable FI type", s, b, "AA_FI_TYPE_NOT_LANDABLE", 400)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"],
                                                "dataFrom": (TODAY - dt.timedelta(days=500)).isoformat()})
    refused("a range outside the consent", s, b, "AA_CONSENT_RANGE_NOT_COVERED")
    AAC.set_policy(cfg, dict(on, active=False))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"]})
    refused("the policy switched OFF", s, b, "AA_CONSENT_POLICY_OFF")
    AAC.set_policy(cfg, on)
    check("D ...and back on", AAC.policy(cfg).get("active") is True, "")
    c_w = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR, record_key=f"CNS-WDG-{SUF}")
    p = AAC.consent_record_payload(cfg, f"CNS-WDG-{SUF}")
    AAC.govern(cfg, "CONSENT_RECORD", f"CNS-WDG-{SUF}", dict(p, withdrawnAt=TODAY.isoformat()))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_w["reference"]})
    refused("the CONSENT_RECORD withdrawn", s, b, "AA_CONSENT_RECORD_WITHDRAWN")
    v = call(cp_url, "GET", f"{AC}/{c_w['reference']}", actor=reg)[1]
    rv = [e for e in v.get("events") or [] if e.get("toStatus") == "REVOKED"]
    check("D ...the consent is REVOKED by a SYSTEM event sourced CONSENT_RECORD_WITHDRAWN",
          v.get("status") == "REVOKED" and len(rv) == 1 and rv[0]["actorType"] == "SYSTEM"
          and rv[0]["source"] == "CONSENT_RECORD_WITHDRAWN", msg(v.get("events")))
    s, b = call(cp_url, "POST", f"{AC}/{c_w['reference']}/resume", {"reason": "customer asked again"}, actor=reg)
    check("D ...and a resume is 409", s == 409, f"{s} {msg(b)[:200]}")
    s, b = hub.fetch(cp1["id"], "MCA", {"consentHandle": "AAH-TYPED-ON-MCA"})
    refused("a consent handle typed on an MCA fetch", s, b, "AA_CONSENT_HANDLE_NOT_FOR_DOMAIN", 400)
    s, b = hub.ofetch(cp1["reference"], "GSTN", {"consentHandle": "AAH-TYPED-ON-GSTN"})
    refused("a consent handle typed on a GSTN fetch", s, b, "AA_CONSENT_HANDLE_NOT_FOR_DOMAIN", 400)
    # Round 2 (u3d-th-1): the CONSENT_RECORD moved under a live consent refuses, and leaves the consent as it was
    for label, change in [("states data categories without AA_STATEMENTS", {"dataCategories": ["COUNTERPARTY_IDENTIFIERS"]}),
                          ("names another subject", {"subjectRef": cp2["reference"], "counterpartyRef": cp2["reference"]})]:
        k_mv = f"CNS-MV{len(provoked.get(cp1['reference'], []))}-{SUF}"
        c_mv = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR, record_key=k_mv)
        AAC.govern(cfg, "CONSENT_RECORD", k_mv, dict(AAC.consent_record_payload(cfg, k_mv), **change))
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_mv["reference"]})
        refused(f"the CONSENT_RECORD now {label}", s, b, "AA_CONSENT_RECORD_MISMATCH")
        v = call(cp_url, "GET", f"{AC}/{c_mv['reference']}", actor=reg)[1]
        check("D ...the consent stays ACTIVE with no new event (a person decides what follows)",
              v.get("status") == "ACTIVE" and len(v.get("events") or []) == 1, msg(v.get("events")))
    # the processing purpose deactivated after registration
    k_lm = f"CNS-LMF-{SUF}"
    AAC.consent_record(cfg, k_lm, cp1["reference"], purpose="LOAN_MONITORING")
    s, c_lm = AAC.register(cp_url, AAC.consent_body(cp1["reference"], k_lm, purpose_code="AA_LOAN_MONITORING",
                                                    customer=CLEAR), reg)
    check("D (fixture) a live consent under the LOAN_MONITORING purpose", s == 200, f"{s} {msg(c_lm)[:200]}")
    lm = call(cfg, "GET", "/api/masters/PROCESSING_PURPOSE/LOAN_MONITORING")[1].get("payload")
    try:
        AAC.govern(cfg, "PROCESSING_PURPOSE", "LOAN_MONITORING", dict(lm, active=False))
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_lm["reference"]})
        refused("the PROCESSING_PURPOSE deactivated after registration", s, b, "AA_PURPOSE_NOT_ACTIVE")
    finally:
        AAC.govern(cfg, "PROCESSING_PURPOSE", "LOAN_MONITORING", lm)
    # the counterparty's relationship ended (planted, as section H does)
    cp4 = D3.make_cp(stack, "AA Consent Closed Relationship Pvt Ltd")
    c_cl = AAC.live_consent(cfg, cp_url, cp4["reference"], reg, customer=CLEAR)
    n = st_.x("counterparty", "UPDATE counterparties SET lifecycle_status = 'CLOSED' WHERE reference = ?", (cp4["reference"],))
    s, b = hub.ofetch(cp4["reference"], "AA", {"consentRef": c_cl["reference"]})
    refused("a CLOSED counterparty's live consent", s, b, "AA_COUNTERPARTY_NOT_LIVE", cp=cp4)
    n_c = st_.consents()
    k_cl2 = f"CNS-CL2-{SUF}"
    AAC.consent_record(cfg, k_cl2, cp4["reference"])
    s, b = AAC.register(cp_url, AAC.consent_body(cp4["reference"], k_cl2, customer=CLEAR), reg)
    check("D ...and a new consent for it is 409 AA_COUNTERPARTY_NOT_LIVE, the register unchanged",
          n == 1 and s == 409 and "AA_COUNTERPARTY_NOT_LIVE" in msg(b) and st_.consents() == n_c, f"{n} {s} {msg(b)[:200]}")
    # an ambiguous identification
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"], "consentHandle": c_p["consentHandle"]})
    refused("a consentRef and another consent's handle", s, b, "AA_CONSENT_AMBIGUOUS", 400)
    twin = f"AAH-TWIN-{SUF}"
    AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_ALPHA", customer=CLEAR, handle=twin)
    AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_BETA", customer=CLEAR, handle=twin)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentHandle": twin})
    refused("a handle two AAs issued, named with no provider", s, b, "AA_CONSENT_AMBIGUOUS", 400)
    check("D ...the message names neither consent", "AAC-" not in msg(b), msg(b)[:240])
    d_calls = [c for c in hub.calls() if (c.get("id") or 0) > call_max0]
    check("D no call row was written in section D, so none is metered or carries a request digest (no quota used)",
          not d_calls, msg(d_calls)[:300])
    for who, cpx in ((cp1["reference"], cp1), (cp4["reference"], cp4)):
        refusals = [e for e in H.audit(stack, "counterparty", "Counterparty", who) if e.get("eventType") == "AA_FETCH_REFUSED"]
        SEEN.append(json.dumps(refusals))
        audited = sorted(str((e.get("detail") or {}).get("code")) for e in refusals)
        mine = sorted(provoked.get(who, []))
        check(f"D every one of the {len(mine)} gate refusals of {who} is audited AA_FETCH_REFUSED, naming its own code",
              len(mine) >= (10 if cpx is cp1 else 1) and audited == mine, f"audited {audited} provoked {mine}")
    expected = {"AA_CONSENT_REQUIRED", "AA_CONSENT_NOT_REGISTERED", "AA_CONSENT_OTHER_COUNTERPARTY", "AA_CONSENT_NOT_LIVE",
                "AA_CONSENT_PROVIDER_MISMATCH", "AA_CONSENT_FI_TYPE_NOT_COVERED", "AA_FI_TYPE_NOT_LANDABLE",
                "AA_CONSENT_RANGE_NOT_COVERED", "AA_CONSENT_POLICY_OFF", "AA_CONSENT_RECORD_WITHDRAWN",
                "AA_CONSENT_RECORD_MISMATCH", "AA_PURPOSE_NOT_ACTIVE", "AA_COUNTERPARTY_NOT_LIVE", "AA_CONSENT_AMBIGUOUS"}
    got = {c for v in provoked.values() for c in v}
    check("D every refusal code the gate implements was provoked (the list is the suite's, not the audit's)",
          expected <= got, f"missing {sorted(expected - got)}")

    # ============================================================== E
    figures_unchanged("D")
    print("\n-- E. the gate admits --")
    # the FIRST admitted AA fetch is the private counterparty JVM's first quota reservation (no MCA / GSTN before it)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"], "applicationRef": app1})
    a = (b or {}).get("record") or {}
    check("E the first admitted fetch LANDS (the quota namespace is registered statically: no 500)",
          s == 200 and b.get("outcome") == "LANDED" and (a.get("summary") or {}).get("annualisedCredits") == 300000000,
          f"{s} {msg(b)[:300]}")
    hit = stub.hits("aaalpha")[-1]["body"] if stub.hits("aaalpha") else {}
    SEEN.append(json.dumps(stub.hits()))
    fr = hit.get("fiRequest") or {}
    check("E the request carries fiRequest: the handle, the FI types and the range",
          fr.get("consentHandle") == c1["consentHandle"] and fr.get("fiTypes") == ["DEPOSIT"]
          and (fr.get("dataRange") or {}).get("from") == c1["dataFrom"] and (fr.get("dataRange") or {}).get("to") == TODAY.isoformat(),
          msg(fr))
    check("E ...and the subject is exactly {cpsReference, consentHandle, country}",
          sorted((hit.get("subject") or {}).keys()) == ["consentHandle", "country", "cpsReference"]
          and hit["subject"]["cpsReference"] == cp1["reference"], msg(hit.get("subject")))
    check("E the landed record names the consent", a.get("aaConsentRef") == c1["reference"], msg(a)[:300])
    row = next((c for c in hub.calls(providerCode="AA_ALPHA") if c.get("outcome") == "OK"), {})
    check("E the call row names the consent", row.get("aaConsentRef") == c1["reference"], msg(row)[:300])
    first_hit = stub.hits("aaalpha")[-1] if stub.hits("aaalpha") else {}
    check("E (u3d-th-10) the counted request digest is the sha256 of the bytes the AA received (fiRequest included)",
          row.get("requestSha256") and row.get("requestSha256") == first_hit.get("sha256"),
          f"{row.get('requestSha256')} vs {first_hit.get('sha256')}")
    n_hits = len(stub.hits("aaalpha"))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"], "applicationRef": app1})
    check("E a second fetch without force goes to the hub (no SERVED_FROM_RECORD for AA) and is counted",
          s == 200 and b.get("outcome") != "SERVED_FROM_RECORD" and len(stub.hits("aaalpha")) == n_hits + 1
          and fetches(cp_url, c1, reg).get("used") == 2, f"{s} {msg(b)[:200]} {fetches(cp_url, c1, reg)}")
    n_hits = len(stub.hits("aaalpha"))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"]})
    rows = [c for c in hub.calls(providerCode="AA_ALPHA") if c.get("outcome") == "AA_CONSENT_FREQUENCY_EXHAUSTED"]
    check("E PERIODIC {MONTH, 2}: the third request is 409 AA_CONSENT_FREQUENCY_EXHAUSTED, a call-log row, nothing sent",
          s == 409 and "AA_CONSENT_FREQUENCY_EXHAUSTED" in msg(b) and len(stub.hits("aaalpha")) == n_hits
          and rows and rows[0].get("aaConsentRef") == c1["reference"] and fetches(cp_url, c1, reg).get("used") == 2,
          f"{s} {msg(b)[:200]}")
    # Round 2 (u3d-th-3): the window's LENGTH — c1's two counted rows moved back in the private store
    def shift_calls(ref, days):
        rows = st_.q("counterparty", "SELECT id, started_at FROM external_data_calls WHERE aa_consent_ref = ? "
                                     "AND request_sha256 IS NOT NULL", (ref,))
        for rid, old in rows:
            st_.x("counterparty", "UPDATE external_data_calls SET started_at = ? WHERE id = ?", (shifted(old, days), rid))
        return len(rows)
    n_sh = shift_calls(c1["reference"], 10)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"]})
    wf = fetches(cp_url, c1, reg).get("windowFrom")
    month_ago = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=31)
    check("E (u3d-th-3) the two requests moved 10 days back still count against {MONTH, 2}: 409, the window a month long",
          n_sh == 2 and s == 409 and "AA_CONSENT_FREQUENCY_EXHAUSTED" in msg(b) and wf
          and abs((dt.datetime.fromisoformat(wf.replace("Z", "+00:00")) - month_ago).total_seconds()) < 3 * 86400,
          f"{n_sh} {s} {wf} {msg(b)[:160]}")
    shift_calls(c1["reference"], 22)
    n_hits = len(stub.hits("aaalpha"))
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c1["reference"]})
    # admitted = sent and answered; the stub's statement is the same one, so it lands as a DUPLICATE of the record
    check("E ...moved 32 days back they leave the window: the next request is admitted and sent", s == 200
          and b.get("outcome") in ("LANDED", "DUPLICATE") and len(stub.hits("aaalpha")) == n_hits + 1,
          f"{s} {b.get('outcome')} {msg(b)[:200]}")
    # Round 2 (u3d-th-1 e): a fetch that names the REGISTERED handle, not the consentRef, is admitted on that consent
    c_h = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_ALPHA", customer=CLEAR)
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentHandle": c_h["consentHandle"]})
    hh = stub.hits("aaalpha")[-1]["body"] if stub.hits("aaalpha") else {}
    check("E a fetch by the registered consent handle LANDS on that consent, the handle on the wire",
          s == 200 and b.get("outcome") == "LANDED" and (hh.get("subject") or {}).get("consentHandle") == c_h["consentHandle"]
          and ((b.get("record") or {}).get("aaConsentRef")) == c_h["reference"], f"{s} {msg(b)[:240]}")
    # Round 2 (u3d-th-2): a request that left (or may have left) counts, whatever came back
    for i, (mode, label) in enumerate([("down", "an AA answering 503"), ("slow", "an AA that times out"),
                                       ("no_record", "an AA answering NO_RECORD")]):
        code = f"AA_CNT{i}"
        prefix = f"aacnt{i}"
        hub.put_provider(code, "AA", prefix, timeout=1500)
        c_n = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider=code, customer=CLEAR,
                               frequency={"unit": "DAY", "value": 1})
        stub.set(prefix, mode=mode)
        try:
            s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_n["reference"]})
        finally:
            stub.set(prefix, mode="ok")
        rows_n = [c for c in hub.calls(providerCode=code)]
        r0 = rows_n[0] if rows_n else {}
        # an outage is NOT_STATED; a NO_RECORD answer is a stated absence, landed (call row outcome NO_RECORD)
        stated = (b.get("state") == "NOT_STATED" if mode != "no_record"
                  else b.get("state") == "STATED" and (rows_n[0] if rows_n else {}).get("outcome") == "NO_RECORD")
        check(f"E {label}: answered {b.get('state')}, one call row naming the consent, a request digest, counted",
              s == 200 and stated and len(rows_n) == 1 and r0.get("aaConsentRef") == c_n["reference"]
              and r0.get("requestSha256") and (mode == "no_record" or r0.get("metered") is False)
              and fetches(cp_url, c_n, reg).get("used") == 1, f"{s} {msg(b)[:200]} {msg(rows_n)[:300]}")
        h_n = len(stub.hits(prefix))
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_n["reference"]})
        check(f"E ...so the next request under {{DAY, 1}} is 409 AA_CONSENT_FREQUENCY_EXHAUSTED, nothing sent",
              s == 409 and "AA_CONSENT_FREQUENCY_EXHAUSTED" in msg(b) and len(stub.hits(prefix)) == h_n,
              f"{s} {msg(b)[:200]}")
    # Round 2 (u3d-th-2, the round-1 residual): an attempt that ends unexpectedly AFTER its reservation is kept
    # ABANDONED and still counts. Provoked by swapping the private store's DMS documents directory for a plain file, so
    # storing the answer as evidence throws once the AA has answered (root ignores permissions; a file does not).
    hub.put_provider("AA_ABN", "AA", "aaabn", timeout=1500)
    c_ab = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_ABN", customer=CLEAR,
                            frequency={"unit": "DAY", "value": 1})
    docs = os.path.join(stack.data_dir, "documents")
    os.rename(docs, docs + ".held")
    open(docs, "w").close()
    try:
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_ab["reference"]})
    finally:
        os.remove(docs)
        os.rename(docs + ".held", docs)
    rows_ab = hub.calls(providerCode="AA_ABN")
    r_ab = rows_ab[0] if rows_ab else {}
    check("E an attempt that fails after the AA answered (the evidence store broken): kept ABANDONED, counted, not metered",
          s >= 500 and len(stub.hits("aaabn")) == 1 and len(rows_ab) == 1 and r_ab.get("outcome") == "ABANDONED"
          and r_ab.get("aaConsentRef") == c_ab["reference"] and r_ab.get("requestSha256") and r_ab.get("metered") is False
          and fetches(cp_url, c_ab, reg).get("used") == 1, f"{s} {msg(b)[:160]} {msg(rows_ab)[:300]}")
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_ab["reference"]})
    check("E ...so the next request under {DAY, 1} is 409 AA_CONSENT_FREQUENCY_EXHAUSTED, nothing sent",
          s == 409 and "AA_CONSENT_FREQUENCY_EXHAUSTED" in msg(b) and len(stub.hits("aaabn")) == 1, f"{s} {msg(b)[:200]}")
    # GSTN now (after the first AA reservation): the record of record §I and §J compare
    s, g = hub.ofetch(cp1["reference"], "GSTN", {"applicationRef": app1})
    gstn = (g or {}).get("record") or {}
    check("E (fixture) a GSTN record lands for the same deal", s == 200 and gstn.get("id"), f"{s} {msg(g)[:200]}")
    before_gstn = H.canon(call(orig, "GET", f"{XD}/records/{gstn.get('id')}")[1])
    FIG["gstn"] = (gstn.get("id"), before_gstn)
    c_once = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_ONCE", customer=CLEAR, fetch_type="ONETIME")
    s1, _ = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_once["reference"]})
    s2, b2 = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_once["reference"]})
    check("E ONETIME: the first request is sent, the second refused", s1 == 200 and s2 == 409
          and "AA_CONSENT_FREQUENCY_EXHAUSTED" in msg(b2) and len(stub.hits("aaonce")) == 1, f"{s1} {s2} {msg(b2)[:200]}")
    shift_calls(c_once["reference"], 365)
    s3, b3 = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_once["reference"]})
    check("E ...and its one request moved a year back still counts: ONETIME is over the consent's whole life",
          s3 == 409 and "AA_CONSENT_FREQUENCY_EXHAUSTED" in msg(b3) and len(stub.hits("aaonce")) == 1, f"{s3} {msg(b3)[:200]}")
    c_q = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_QUOTA", customer=CLEAR,
                           frequency={"unit": "DAY", "value": 4})
    s1, _ = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_q["reference"]})
    s2, b2 = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_q["reference"]})
    check("E the provider's quota refuses BEFORE sending, and the consent's count is unchanged",
          s1 == 200 and s2 == 409 and "EXTERNAL_DATA_QUOTA_EXHAUSTED" in msg(b2) and len(stub.hits("aaquota")) == 1
          and fetches(cp_url, c_q, reg).get("used") == 1, f"{s1} {s2} {msg(b2)[:200]} {fetches(cp_url, c_q, reg)}")
    s, _ = call(cp_url, "POST", f"{XD}/quota/overrides", {"providerCode": "AA_QUOTA", "extraCalls": 1,
                                                          "reason": "one more statement pull for the appraisal"}, actor="credit.admin.aa")
    s3, _ = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_q["reference"]})
    check("E ...once the quota is granted the next fetch is admitted and counted", s == 200 and s3 == 200
          and fetches(cp_url, c_q, reg).get("used") == 2, f"{s} {s3}")
    c_race = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_RACE", customer=CLEAR,
                              frequency={"unit": "DAY", "value": 2})
    stub.set("aarace", delay=1.5)
    with ThreadPoolExecutor(max_workers=4) as ex:
        outs = list(ex.map(lambda _: hub.ofetch(cp1["reference"], "AA", {"consentRef": c_race["reference"]}), range(4)))
    stub.set("aarace", delay=0)
    codes = sorted(o[0] for o in outs)
    check("E the race: four parallel requests at {DAY, 2} on a fresh consent send exactly two, the rest 409",
          len(stub.hits("aarace")) == 2 and codes == [200, 200, 409, 409]
          and all("AA_CONSENT_FREQUENCY_EXHAUSTED" in msg(o[1]) for o in outs if o[0] == 409), f"{codes} {len(stub.hits('aarace'))}")

    # ============================================================== F
    figures_unchanged("E")
    print("\n-- F. the answer must be within the consent --")
    c_out = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_OUT", customer=CLEAR,
                             frequency={"unit": "DAY", "value": 4})
    for v_ in ("before", "after", "handle", "no_fi"):
        used0 = fetches(cp_url, c_out, reg).get("used")
        rec0 = st_.records(cp1["reference"])
        VARIANT["mode"] = v_
        try:
            s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_out["reference"]})
        finally:
            VARIANT["mode"] = None
        row = next(iter(hub.calls(providerCode="AA_OUT")), {})
        doc = row.get("evidenceStoredDocumentId")
        ds = D3.raw_get(cp_url, f"/api/documents/{doc}")[0] if doc else None
        check(f"F an answer with {v_}: the call row OUTSIDE_CONSENT, NOT_STATED, nothing lands, evidence kept, counted",
              s == 200 and b.get("state") == "NOT_STATED" and b.get("outcome") == "AA_ANSWER_OUTSIDE_CONSENT"
              and row.get("outcome") == "OUTSIDE_CONSENT" and st_.records(cp1["reference"]) == rec0 and ds == 200
              and fetches(cp_url, c_out, reg).get("used") == used0 + 1, f"{s} {msg(b)[:240]} {msg(row)[:200]} {ds}")
    # the four variants used the frequency: a fresh consent for the fifth (an account type the policy does not map)
    c_out2 = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_OUT", customer=CLEAR,
                              frequency={"unit": "DAY", "value": 1})
    rec0 = st_.records(cp1["reference"])
    VARIANT["mode"] = "unmapped"
    try:
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_out2["reference"]})
    finally:
        VARIANT["mode"] = None
    check("F an answer whose account type the policy does not map is outside too", s == 200
          and b.get("outcome") == "AA_ANSWER_OUTSIDE_CONSENT" and st_.records(cp1["reference"]) == rec0, f"{s} {msg(b)[:200]}")
    # Round 2 (u3d-th-10): an answer STATING an FI type outside the requested ones (a TERM_DEPOSIT statement under a
    # DEPOSIT-only request) is outside too
    c_out3 = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_OUT", customer=CLEAR,
                              frequency={"unit": "DAY", "value": 1})
    rec0 = st_.records(cp1["reference"])
    VARIANT["mode"] = "fi_other"
    try:
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_out3["reference"]})
    finally:
        VARIANT["mode"] = None
    row3 = next(iter(hub.calls(providerCode="AA_OUT")), {})
    check("F an answer stating FI type TERM_DEPOSIT under a DEPOSIT-only request: OUTSIDE_CONSENT, NOT_STATED, nothing lands",
          s == 200 and b.get("state") == "NOT_STATED" and b.get("outcome") == "AA_ANSWER_OUTSIDE_CONSENT"
          and row3.get("outcome") == "OUTSIDE_CONSENT" and row3.get("aaConsentRef") == c_out3["reference"]
          and st_.records(cp1["reference"]) == rec0, f"{s} {msg(b)[:240]} {msg(row3)[:200]}")
    outside_ev = [e for e in H.audit(stack, "counterparty", "AaConsent", c_out["reference"])
                  if e.get("eventType") == "AA_ANSWER_OUTSIDE_CONSENT"]
    check("F ...each audited AA_ANSWER_OUTSIDE_CONSENT (SYSTEM)", len(outside_ev) == 4
          and all(e.get("actorType") == "SYSTEM" for e in outside_ev), str(len(outside_ev)))

    # ============================================================== G
    figures_unchanged("F")
    print("\n-- G. transitions --")
    c_g = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR)
    n_ev, h_ev, ev_rows = st_.events_hash()
    path = f"{AC}/{c_g['reference']}/pause"
    for label, body, actor, code in [("no X-Actor", {"reason": "x"}, None, 400), ("no reason", {}, reg, 400),
                                     ("a blank reason", {"reason": "  "}, reg, 400),
                                     ("a non-person (AI agent)", {"reason": "x"}, "ai.aa.agent", 403),
                                     ("a role without the action (ANALYST)", {"reason": "x"}, "analyst.user", 403)]:
        s, b = call(cp_url, "POST", path, body, actor=actor)
        check(f"G pause: {label} -> {code}", s == code, f"{s} {msg(b)[:200]}")
    check("G ...and no refusal wrote an event", st_.events_hash()[:2] == (n_ev, h_ev), "")
    s, _ = call(cp_url, "POST", f"{AC}/{c_g['reference']}/resume", {"reason": "not paused"}, actor=reg)
    check("G resume of an ACTIVE consent -> 409", s == 409, str(s))
    seqs = []
    for verb, reason, ok in [("pause", "customer asked to pause sharing", 200), ("pause", "again", 409),
                             ("resume", "customer resumed sharing", 200), ("revoke", "customer revoked at the AA", 200),
                             ("resume", "after revoke", 409), ("revoke", "twice", 409), ("pause", "after revoke", 409)]:
        s, b = call(cp_url, "POST", f"{AC}/{c_g['reference']}/{verb}", {"reason": reason}, actor=reg)
        check(f"G {verb} -> {ok}" + (" (AA_CONSENT_TRANSITION_REFUSED)" if ok == 409 else ""),
              s == ok and (ok == 200 or "AA_CONSENT_TRANSITION_REFUSED" in msg(b)), f"{s} {msg(b)[:200]}")
    v = call(cp_url, "GET", f"{AC}/{c_g['reference']}", actor=reg)[1]
    seqs = [e["seq"] for e in v.get("events") or []]
    check("G the event seq is gap-free: 1..4 (REGISTERED, PAUSED, ACTIVE, REVOKED)", seqs == [1, 2, 3, 4]
          and [e["toStatus"] for e in v["events"]] == ["ACTIVE", "PAUSED", "ACTIVE", "REVOKED"], msg(v.get("events")))
    n2, _, rows2 = st_.events_hash()
    check("G append-only: every earlier event row is byte-identical, three rows were added", rows2[:n_ev] == ev_rows
          and n2 == n_ev + 3, f"{n_ev} -> {n2}")
    trail = [e for e in H.audit(stack, "counterparty", "AaConsent", c_g["reference"])
             if e.get("eventType") in ("AA_CONSENT_PAUSED", "AA_CONSENT_RESUMED", "AA_CONSENT_REVOKED")]
    SEEN.append(json.dumps(trail))
    check("G every move is audited HUMAN, naming the person and the reason", len(trail) == 3
          and all(e.get("actor") == reg and e.get("actorType") == "HUMAN" and (e.get("detail") or {}).get("reason") for e in trail),
          msg(trail)[:300])
    for verb in ("pause", "resume", "revoke"):
        s, _ = call(cp_url, "POST", f"{AC}/AAC-999999/{verb}", {"reason": "x"}, actor=reg)
        check(f"G {verb} of an unknown consent -> 404", s == 404, str(s))

    # ============================================================== config-service down
    print("\n-- config-service down: a registration and a fetch are 502, nothing stored or sent --")
    c_live = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR, frequency={"unit": "DAY", "value": 4})
    body_down = AAC.consent_body(cp1["reference"], rk, customer=CLEAR)
    AAC.register(cp_url, dict(body_down, counterpartyRef="CP-WARM-THE-DIRECTORY"), reg)   # a 404: the registrar is cached
    c_down = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR)
    plant_expiry(st_, c_down)
    n0, hits0 = st_.consents(), len(stub.hits())
    config_down(stack)
    try:
        s, b = call(cp_url, "POST", "/api/sweeps/aa-consent-sweep/run-now", actor=reg)
        res = (b or {}).get("result") or {}
        check("L config-service down: the sweep changes nothing (no expiry either) and says why",
              s == 200 and res.get("state") == "CONSENT_RECORDS_UNREADABLE" and res.get("expired") == 0
              and stored_status(st_, c_down) == "ACTIVE", f"{s} {msg(b)[:300]}")
        s, b = AAC.register(cp_url, body_down, reg)
        check("B config-service down: a registration is 502, nothing stored", s == 502 and st_.consents() == n0,
              f"{s} {msg(b)[:200]}")
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": c_live["reference"]})
        check("D config-service down: a fetch is 502, nothing sent", s == 502 and len(stub.hits()) == hits0, f"{s} {msg(b)[:200]}")
    finally:
        config_up(stack)
    H.call(cp_url, "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")

    # ============================================================== K
    figures_unchanged("G")
    print("\n-- K. the running-bank procedure: the purposes gain the two categories by a maker-checker edit --")
    fresh = {k: call(cfg, "GET", f"/api/masters/PROCESSING_PURPOSE/{k}")[1].get("payload") for k in ("CREDIT_APPRAISAL", "LOAN_MONITORING")}
    check("K (non-vacuity) the fresh purposes name AA_CONSENTS then AA_STATEMENTS, directly after DOCUMENT_TRANSLATIONS / DEAL_DOCUMENTS",
          all(after(fresh[k]["dataCategories"], a) for k, a in (("CREDIT_APPRAISAL", "DOCUMENT_TRANSLATIONS"),
                                                               ("LOAN_MONITORING", "DEAL_DOCUMENTS"))), msg(fresh))
    try:
        for k in fresh:   # the pre-lane payload: both categories removed
            AAC.govern(cfg, "PROCESSING_PURPOSE", k, dict(fresh[k], dataCategories=[c for c in fresh[k]["dataCategories"]
                                                                                     if c not in ("AA_CONSENTS", "AA_STATEMENTS")]))
        pre = {k: call(cfg, "GET", f"/api/masters/PROCESSING_PURPOSE/{k}")[1].get("payload") for k in fresh}
        check("K (simulated) the pre-lane purposes name neither category", all("AA_CONSENTS" not in pre[k]["dataCategories"]
                                                                               for k in pre), msg(pre))
        for k, anchor in (("CREDIT_APPRAISAL", "DOCUMENT_TRANSLATIONS"), ("LOAN_MONITORING", "DEAL_DOCUMENTS")):
            cats_ = list(pre[k]["dataCategories"])
            i = cats_.index(anchor) + 1
            s, rec = D3.submit_master(cfg, "PROCESSING_PURPOSE", k, dict(pre[k], dataCategories=cats_[:i] + ["AA_CONSENTS", "AA_STATEMENTS"] + cats_[i:]),
                                      maker="dpo.officer")
            s2, _ = D3.approve(cfg, rec, checker="dpo.officer")
            s3, _ = D3.approve(cfg, rec, checker="dpo.checker")
            check(f"K the procedure on {k}: maker != checker (the maker 403), a second person approves",
                  s == 200 and s2 == 403 and s3 == 200, f"{s} {s2} {s3}")
        done = {k: call(cfg, "GET", f"/api/masters/PROCESSING_PURPOSE/{k}")[1].get("payload") for k in fresh}
        check("K the result equals the fresh payload byte for byte", H.canon(done) == H.canon(fresh), msg(done)[:300])
        rules = {k: call(cfg, "GET", f"/api/masters/RETENTION_RULE/{k}")[0] for k in ("AA_CONSENTS", "AA_STATEMENTS")}
        check("K the two Tier-1 retention rules are held", all(v == 200 for v in rules.values()), msg(rules))
    finally:
        for k in fresh:
            if call(cfg, "GET", f"/api/masters/PROCESSING_PURPOSE/{k}")[1].get("payload") != fresh[k]:
                AAC.govern(cfg, "PROCESSING_PURPOSE", k, fresh[k])

    # ============================================================== L
    print("\n-- L. the sweep records EXPIRED and REVOKED once --")
    c_e = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR)
    plant_expiry(st_, c_e)
    k_sw = f"CNS-SWP-{SUF}"
    c_sw = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, customer=CLEAR, record_key=k_sw)
    AAC.govern(cfg, "CONSENT_RECORD", k_sw, dict(AAC.consent_record_payload(cfg, k_sw), withdrawnAt=TODAY.isoformat()))
    s, b = call(cp_url, "POST", "/api/sweeps/aa-consent-sweep/run-now", actor="ai.aa.agent")
    check("L run-now by an AI agent -> 403 (a person's act)", s == 403, f"{s} {msg(b)[:200]}")
    s, b = call(cp_url, "POST", "/api/sweeps/aa-consent-sweep/run-now", actor=None)
    check("L run-now without X-Actor -> 400", s == 400, f"{s}")
    ev0 = st_.events_hash()[0]
    s, b = call(cp_url, "POST", "/api/sweeps/aa-consent-sweep/run-now", actor=reg)
    res = (b or {}).get("result") or {}
    check("L run-now (a person): the planted expiry recorded EXPIRED, the withdrawn record REVOKED",
          s == 200 and c_e["reference"] in (res.get("expiredRefs") or []) and c_sw["reference"] in (res.get("revokedRefs") or [])
          and stored_status(st_, c_e) == "EXPIRED" and stored_status(st_, c_sw) == "REVOKED", f"{s} {msg(b)[:300]}")
    for c_, to, src in ((c_e, "EXPIRED", "EXPIRY"), (c_sw, "REVOKED", "CONSENT_RECORD_WITHDRAWN")):
        evs = [e for e in call(cp_url, "GET", f"{AC}/{c_['reference']}", actor=reg)[1].get("events") or [] if e["toStatus"] == to]
        check(f"L ...{to} once, SYSTEM, sourced {src}", len(evs) == 1 and evs[0]["actorType"] == "SYSTEM" and evs[0]["source"] == src,
              msg(evs))
    ev1 = st_.events_hash()[0]
    s, b = call(cp_url, "POST", "/api/sweeps/aa-consent-sweep/run-now", actor=reg)
    res = (b or {}).get("result") or {}
    check("L a second run records nothing", s == 200 and res.get("expired") == 0 and res.get("revoked") == 0
          and st_.events_hash()[0] == ev1, f"{s} {msg(b)[:200]} {ev0} {ev1}")

    # ============================================================== B' (review round)
    figures_unchanged("L")
    print("\n-- B'. the register is read one counterparty at a time; a long customer handle never reaches the pattern --")
    s, b = call(cp_url, "GET", AC, actor=reg)
    check("B' the consent list without counterpartyRef is 400 (never a bank-wide list of consent handles)",
          s == 400 and "counterpartyRef is required" in msg(b), f"{s} {msg(b)[:200]}")
    # Round 2 (u3d-th-8): the read gate — a named person holding external-data-fetch or aa-consent-manage
    lpath, dpath = f"{AC}?counterpartyRef={H.q(cp1['reference'])}", f"{AC}/{c1['reference']}"
    for label, actor, code in [("no X-Actor", None, 400), ("an AI agent (holding CREDIT_OPS too)", "ai.aa.agent", 403),
                               ("a person holding neither action (CREDIT_ADMIN)", "credit.admin.aa", 403)]:
        s1, b1 = call(cp_url, "GET", lpath, actor=actor)
        s2, b2 = call(cp_url, "GET", dpath, actor=actor)
        check(f"B' {label} reading the list and a consent -> {code} both", s1 == code and s2 == code,
              f"{s1} {s2} {msg(b1)[:120]} {msg(b2)[:120]}")
    s1, b1 = call(cp_url, "GET", lpath, actor="analyst.user")
    s2, b2 = call(cp_url, "GET", dpath, actor="analyst.user")
    check("B' an analyst (external-data-fetch only) reads both, the customer handle masked only",
          s1 == 200 and s2 == 200 and isinstance(b1, list) and b1 and all("customerHandle" not in x for x in b1)
          and "customerHandle" not in b2 and b2.get("customerHandleMasked") and CLEAR not in msg(b1) + msg(b2),
          f"{s1} {s2} {msg(b2)[:200]}")
    long_clear = ("x" * 130) + "@aa-suite"
    n0 = st_.consents()
    rk_long = f"CNS-LONG-{SUF}"
    AAC.consent_record(cfg, rk_long, cp1["reference"])
    s, b = AAC.register(cp_url, AAC.consent_body(cp1["reference"], rk_long, provider="AA_ALPHA", customer=long_clear), reg)
    check("B' a customer handle longer than the cap is 400 naming the field, never echoed, nothing stored",
          s == 400 and "customerHandle" in msg(b) and long_clear not in msg(b) and st_.consents() == n0, f"{s} {msg(b)[:200]}")

    # ============================================================== M
    print("\n-- M. a consent handle is an identifier of the AA domain only --")
    DT = "EXTERNAL_DATA_DOMAIN"
    mca = (call(cfg, "GET", f"/api/masters/{DT}/MCA")[1] or {}).get("payload") or {}
    facts = {"label": "Suite registry (AA lane)", "sourceSystem": "CORPORATE_REGISTRY", "owner": "COUNTERPARTY",
             "landingConnector": "FACTS", "identifiers": ["cin", "consentHandle"],
             "evidence": {"store": "DMS", "retain": "EXACT_BYTES", "scan": True},
             "freshness": {"servedFromRecord": True, "maxRefreshDays": 30},
             "facts": [{"key": "status", "path": "registry.status", "type": "TEXT", "required": True, "label": "Status"}],
             "illustrative": True, "note": "e2e_aa_consent"}
    cases = [("the built-in MCA record", "MCA", dict(mca, identifiers=list(mca.get("identifiers") or []) + ["consentHandle"])),
             ("a FACTS record", f"AAX_REG_{SUF}", facts)]
    n_rec = st_.q("config", "SELECT count(*) FROM master_records WHERE master_type = ?", (DT,))[0][0]
    for label, key, payload in cases:
        s, b = D3.submit_master(cfg, DT, key, payload)
        check(f"M submit refuses consentHandle on {label} (400, naming the AA rule)",
              s == 400 and "Account Aggregator that issued it" in msg(b), f"{s} {msg(b)[:200]}")
        s, b = call(cfg, "POST", f"/api/masters/{DT}/bulk", [{"recordKey": key, "payload": payload}], actor="config.admin")
        check(f"M a bulk row with consentHandle on {label} is refused (400)", s == 400, f"{s} {msg(b)[:200]}")
    check("M nothing was stored by the refusals",
          st_.q("config", "SELECT count(*) FROM master_records WHERE master_type = ?", (DT,))[0][0] == n_rec, "")
    s, pend = D3.submit_master(cfg, DT, f"AAX_REG_{SUF}", dict(facts, identifiers=["cin"]))
    pid = (pend or {}).get("id")
    check("M the same FACTS record without consentHandle is accepted (PENDING)", s == 200 and pid is not None, f"{s} {msg(pend)[:200]}")
    n = st_.x("config", "UPDATE master_records SET payload = ? WHERE id = ? AND status = 'PENDING_APPROVAL'",
              (json.dumps(facts), pid))
    s, b = D3.approve(cfg, pend)
    check("M approval refuses a planted consentHandle (400), the record stays PENDING", n == 1 and s == 400
          and "Account Aggregator that issued it" in msg(b)
          and st_.q("config", "SELECT status FROM master_records WHERE id = ?", (pid,))[0][0] == "PENDING_APPROVAL",
          f"{n} {s} {msg(b)[:200]}")
    call(cfg, "POST", f"/api/masters/records/{pid}/reject?comment=e2e-aa-consent-probe", actor="config.checker")
    aa = (call(cfg, "GET", f"/api/masters/{DT}/AA")[1] or {}).get("payload") or {}
    check("M the AA record still names consentHandle (its own identifier)", "consentHandle" in (aa.get("identifiers") or []), msg(aa))
    # Round 2 (u3d-gate-1): the AA record cannot be re-pointed at another connector, and no other record may declare
    # Account Aggregator as its source; either would let an AA request leave without the consent gate.
    aa_facts = dict(aa, landingConnector="FACTS", owner="COUNTERPARTY", identifiers=["pan"],
                    facts=[{"key": "balance", "path": "statement.balance", "type": "TEXT", "required": True, "label": "Balance"}])
    other_aa = dict(facts, identifiers=["cin"], sourceSystem="ACCOUNT_AGGREGATOR", label="Suite AA-as-FACTS")
    cases2 = [("the AA record re-pointed at FACTS", "AA", aa_facts, "record key AA is the Account Aggregator domain"),
              ("a new FACTS record declaring sourceSystem ACCOUNT_AGGREGATOR", f"AA_FACTS_{SUF}", other_aa,
               "lands only through the AA connector")]
    n_rec = st_.q("config", "SELECT count(*) FROM master_records WHERE master_type = ?", (DT,))[0][0]
    for label, key, payload, text in cases2:
        s, b = D3.submit_master(cfg, DT, key, payload)
        check(f"M submit refuses {label} (400, naming the rule)", s == 400 and text in msg(b), f"{s} {msg(b)[:200]}")
        s, b = call(cfg, "POST", f"/api/masters/{DT}/bulk", [{"recordKey": key, "payload": payload}], actor="config.admin")
        check(f"M a bulk row of {label} is refused (400)", s == 400, f"{s} {msg(b)[:200]}")
    check("M ...nothing was stored by those refusals",
          st_.q("config", "SELECT count(*) FROM master_records WHERE master_type = ?", (DT,))[0][0] == n_rec, "")
    # at approval: a valid resubmission of each, the planted payload under it, approval refused, the record PENDING
    for label, key, valid, planted, text in [("the AA record", "AA", dict(aa, note="e2e_aa_consent round 2"), aa_facts,
                                              "record key AA is the Account Aggregator domain"),
                                             ("the AA_FACTS record", f"AA_FACTS_{SUF}", dict(other_aa, sourceSystem="CORPORATE_REGISTRY"),
                                              other_aa, "lands only through the AA connector")]:
        s, pend = D3.submit_master(cfg, DT, key, valid)
        pid = (pend or {}).get("id")
        n = st_.x("config", "UPDATE master_records SET payload = ? WHERE id = ? AND status = 'PENDING_APPROVAL'",
                  (json.dumps(planted), pid)) if pid else 0
        s2, b2 = D3.approve(cfg, pend) if pid else (None, None)
        check(f"M approval of {label} with the planted payload is refused (400), the record stays PENDING",
              s == 200 and n == 1 and s2 == 400 and text in msg(b2)
              and st_.q("config", "SELECT status FROM master_records WHERE id = ?", (pid,))[0][0] == "PENDING_APPROVAL",
              f"{s} {n} {s2} {msg(b2)[:200]}")
        if pid:
            call(cfg, "POST", f"/api/masters/records/{pid}/reject?comment=e2e-aa-consent-probe", actor="config.checker")
    doms = call(cp_url, "GET", "/api/external-data/domains", actor=reg)[1] or []
    aa_view = next((d for d in doms if d.get("domain") == "AA"), {})
    check("M the registry still serves AA through its own AA connector, owned by origination",
          aa_view.get("landingConnector") == "AA" and aa_view.get("owner") == "ORIGINATION"
          and not any(d.get("domain") == f"AA_FACTS_{SUF}" for d in doms), msg(aa_view)[:300])
    h0 = len(stub.hits())
    s, b = hub.fetch(cp1["id"], "AA", {})
    check("M the counterparty-side fetch never runs an AA domain (400 AA_CONSENT_REQUIRED, nothing sent)",
          s == 400 and "AA_CONSENT_REQUIRED" in msg(b) and len(stub.hits()) == h0, f"{s} {msg(b)[:200]}")

    # ============================================================== N
    section_n(cfg, cp_url, cp1, reg)

    # ============================================================== H
    print("\n-- H. personal data --")
    inv_c = call(cp_url, "GET", "/api/data-protection/inventory", actor="dpo.officer")[1]
    inv_o = call(orig, "GET", "/api/data-protection/inventory", actor="dpo.officer")[1]
    cats = lambda inv: {c.get("dataCategory") for c in ((inv or {}).get("categories") if isinstance(inv, dict) else inv) or []}
    check("H counterparty-service declares AA_CONSENTS; origination-service declares AA_STATEMENTS",
          "AA_CONSENTS" in cats(inv_c) and "AA_STATEMENTS" in cats(inv_o), f"{sorted(cats(inv_c))} / {sorted(cats(inv_o))}")
    st, dsr = call(cp_url, "POST", "/api/privacy/requests", {"requestType": "ACCESS", "subjectName": "AA Consent Steel",
                                                             "identifiers": {"COUNTERPARTY_REF": cp1["reference"]},
                                                             "channel": "EMAIL", "details": "e2e_aa_consent"}, actor="dpo.officer")
    _, ex = call(cp_url, "GET", f"/api/privacy/requests/{(dsr or {}).get('id')}/export", actor="dpo.officer")
    cons = export_rows(ex, "counterparty-service", "AA_CONSENTS")
    stmts = export_rows(ex, "origination-service", "AA_STATEMENTS")
    check("H a DSR ACCESS export carries the consents with the MASKED customer handle only (no customer_handle, no index)",
          st == 200 and cons and all(r.get("customer_handle_masked") and "customer_handle" not in r
                                     and "customer_handle_index" not in r for r in cons), msg(cons)[:300])
    check("H ...and the AA statement, naming its consent", stmts and any(r.get("aa_consent_ref") == c1["reference"] for r in stmts),
          msg(stmts)[:300])
    if dsr and dsr.get("id"):
        call(cp_url, "POST", f"/api/privacy/requests/{dsr['id']}/complete", {"outcome": "FULFILLED", "note": "e2e"}, actor="dpo.officer")
    snap_c = st_.q("counterparty", "SELECT * FROM aa_consents ORDER BY id")
    snap_o = st_.q("origination", "SELECT * FROM external_data_records ORDER BY id")
    pv_c = call(cp_url, "GET", "/api/data-protection/retention/preview", actor="dpo.officer")[1]
    pv_o = call(orig, "GET", "/api/data-protection/retention/preview", actor="dpo.officer")[1]
    check("H a retention dry run states both categories and changes nothing",
          "AA_CONSENTS" in msg(pv_c) and "AA_STATEMENTS" in msg(pv_o)
          and st_.q("counterparty", "SELECT * FROM aa_consents ORDER BY id") == snap_c
          and st_.q("origination", "SELECT * FROM external_data_records ORDER BY id") == snap_o, "")
    # an ELIGIBLE row: a second counterparty with its own consent and AA record, the deal withdrawn and the
    # relationship closed (the private stack boots no decision-service, so both are planted in its stores)
    c3 = AAC.live_consent(cfg, cp_url, cp3["reference"], reg, customer=CLEAR)
    s, b = hub.ofetch(cp3["reference"], "AA", {"consentRef": c3["reference"], "applicationRef": app3})
    check("H (fixture) the second counterparty's AA statement lands", s == 200 and b.get("outcome") == "LANDED", f"{s} {msg(b)[:200]}")
    n1 = st_.x("origination", "UPDATE loan_applications SET status = 'WITHDRAWN' WHERE reference = ?", (app3,))
    n2 = st_.x("counterparty", "UPDATE counterparties SET lifecycle_status = 'CLOSED' WHERE reference = ?", (cp3["reference"],))
    check("H (plant) the deal WITHDRAWN and the relationship CLOSED", n1 == 1 and n2 == 1, f"{n1} {n2}")
    ea = call(cp_url, "GET", f"/api/data-protection/erasure/assessment?subjectRef={H.q(cp3['reference'])}", actor="dpo.officer")[1]
    eo = call(orig, "GET", f"/api/data-protection/erasure/assessment?subjectRef={H.q(cp3['reference'])}", actor="dpo.officer")[1]
    rc, ro = verdicts(ea, "AA_CONSENTS"), verdicts(eo, "AA_STATEMENTS")
    check("H an erasure assessment reads every AA_CONSENTS row REFUSED_OBLIGATION, naming the rule's obligation",
          rc and all(r.get("verdict") == "REFUSED_OBLIGATION" and "Account Aggregator" in (r.get("reason") or "") for r in rc),
          msg(rc))
    check("H ...and every AA_STATEMENTS row REFUSED_OBLIGATION, naming the credit-file policy",
          ro and all(r.get("verdict") == "REFUSED_OBLIGATION" and "credit-file" in (r.get("reason") or "") for r in ro), msg(ro))

    # ============================================================== C' — the sweep, last over the reads
    figures_unchanged("H")
    print("\n-- C. the sweep: the clear customer handle is read back nowhere --")
    for svc in ("config", "counterparty", "origination"):
        SEEN.append(json.dumps(call(stack.url(svc), "GET", "/api/audit?limit=1000", actor=None)[1]))
    SEEN.append(json.dumps(hub.calls()))
    for c_ in (cp1, cp2, cp3):
        SEEN.append(json.dumps(call(cp_url, "GET", f"{AC}?counterpartyRef={H.q(c_['reference'])}", actor=reg)[1]))
    SEEN.append(json.dumps(stub.hits()))
    leaked = [i for i, t in enumerate(SEEN) if CLEAR in t]
    check(f"C the clear customer handle is in none of the {len(SEEN)} reads (responses, refusals, lists, trails, call log, "
          "stub hits, the DSR export)", not leaked and len(SEEN) > 50, f"leaked in reads {leaked[:5]}")
    stored = []
    n_files = 0
    for root in (stack.data_dir, stack.log_dir):
        for dirpath, _, names in os.walk(root):
            for name in names:
                pth = os.path.join(dirpath, name)
                n_files += 1
                with open(pth, "rb") as fh:
                    if CLEAR.encode() in fh.read():
                        stored.append(os.path.relpath(pth, root))
    check(f"C ...nor in any stored byte or log line of the private stack ({n_files} files: the stores, the DMS documents, "
          "the service logs)", not stored and n_files > 5, str(stored))

    # ============================================================== I
    print("\n-- I. figures of record unchanged --")
    check("I the counterparty masters are byte-identical", all(D3.master_snapshot(stack, c["id"]) == before_master[c["reference"]]
                                                               for c in (cp1, cp2)), "")
    check("I the application is byte-identical", H.canon(call(orig, "GET", f"/api/applications/{app1}")[1]) == before_app, "")
    check("I the GSTN record of record is byte-identical", H.canon(call(orig, "GET", f"{XD}/records/{gstn.get('id')}")[1]) == before_gstn, "")
    check("I KYC (in the master) and screening are byte-identical", H.canon(call(cp_url, "GET", f"/api/counterparties/{cp1['id']}/screening",
                                                                       actor="compliance.officer")[1]) == before_screen, "")
    restore_policy()
    check("A the policy found is restored at cleanup", AAC.policy(cfg) == shipped, "")


# ---------------------------------------------------------------- helpers

def make_app(orig, cp):
    st, app = H.call(orig, "POST", "/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 250_000_000,
        "currency": "INR", "tenorMonths": 60, "purpose": "Working capital", "collateralType": "PROPERTY",
        "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    if st != 200:
        raise RuntimeError(f"application: {st} {app}")
    return app["reference"]


def plant_expiry(st_, c):
    """consent_expiry moved to yesterday in the PRIVATE store, written in the column's stored representation."""
    old = st_.q("counterparty", "SELECT consent_expiry FROM aa_consents WHERE reference = ?", (c["reference"],))[0][0]
    n = st_.x("counterparty", "UPDATE aa_consents SET consent_expiry = ? WHERE reference = ?",
              (same_shape(old, TODAY - dt.timedelta(days=1)), c["reference"]))
    if n != 1:
        raise RuntimeError(f"plant the expiry of {c['reference']}: {n} rows")
    return old


def stored_status(st_, c):
    return st_.q("counterparty", "SELECT status FROM aa_consents WHERE reference = ?", (c["reference"],))[0][0]


def after(cats, anchor):
    i = cats.index(anchor) if anchor in cats else -9
    return cats[i + 1:i + 3] == ["AA_CONSENTS", "AA_STATEMENTS"]


def move(cp_url, c, verb, actor):
    s, b = H.call(cp_url, "POST", f"{AC}/{c['reference']}/{verb}", {"reason": f"suite: {verb}"}, actor=actor)
    if s != 200:
        raise RuntimeError(f"{verb} {c['reference']}: {s} {b}")
    return b


def fetches(cp_url, c, actor):
    return (call(cp_url, "GET", f"{AC}/{c['reference']}", actor=actor)[1] or {}).get("fetches") or {}


def export_rows(ex, service, cat):
    for s in (ex or {}).get("services") or []:
        if s.get("service") != service:
            continue
        for c in s.get("categories") or []:
            if c.get("dataCategory") == cat:
                return c.get("rows") or []
    return []


def verdicts(asm, cat):
    for c in (asm or {}).get("categories") or []:
        if c.get("dataCategory") == cat:
            return c.get("rows") or []
    return []


def config_down(stack):
    for svc, p in stack.procs:
        if svc == "config" and p.poll() is None:
            p.terminate()
            p.wait(timeout=30)
    time.sleep(1.0)


def config_up(stack):
    stack._spawn("config")
    if not H.wait_health(stack.ports["config"]):
        raise RuntimeError("config-service did not come back")


# ---------------------------------------------------------------- J: rows present

def flyway_ok(db, version):
    con = sqlite3.connect(db)
    try:
        return [r[0] for r in con.execute("SELECT success FROM flyway_schema_history WHERE version = ?", (version,))] == [1]
    finally:
        con.close()


def flyway_head(db):
    con = sqlite3.connect(db)
    try:
        vs = [r[0] for r in con.execute("SELECT version FROM flyway_schema_history WHERE success = 1") if r[0]]
        return max(vs, key=lambda v: tuple(int(x) for x in v.split("."))) if vs else None
    finally:
        con.close()


def columns(db, table):
    con = sqlite3.connect(db)
    try:
        return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    finally:
        con.close()


def rows_of(db, table, cols):
    con = sqlite3.connect(db)
    try:
        return con.execute(f"SELECT {', '.join(chr(34) + c + chr(34) for c in cols)} FROM {table} ORDER BY rowid").fetchall()
    finally:
        con.close()


def boot(svc, datadir, scratch, label, target=None):
    port, dead = H.free_port(), H.free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL")
           and k != "SERVER_PORT"}
    env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": datadir, "HELIX_LLM_PROVIDER": "none",
                **{v: f"http://127.0.0.1:{dead}" for v in H.URL_ENV.values()}})
    args = ["java", "-Xmx384m", "-XX:TieredStopAtLevel=1", "-jar", f"{ROOT}/{svc}/target/{svc}.jar",
            "--helix.rbac.fail-closed-default=false"]
    if target:
        args.append(f"--spring.flyway.target={target}")
    lf = open(os.path.join(scratch, f"{svc}-{label}.log"), "w")
    p = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, cwd=scratch, env=env)
    deadline = time.time() + 240
    up = False
    while time.time() < deadline and p.poll() is None:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/actuator/health", timeout=3) as r:
                if r.status == 200:
                    up = True
                    break
        except Exception:  # noqa: BLE001
            time.sleep(1.5)
    return p, port, up


def stop(p):
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=60)
        except Exception:  # noqa: BLE001
            p.kill()


def rows_present(svc, dbname, table, column, floor, versions, live_dir, api_path):
    print(f"\n-- J. {svc}: {', '.join('V' + v for v in versions)} over populated rows (floor V{floor}) --")
    live_db = os.path.join(live_dir, dbname)
    scratch = tempfile.mkdtemp(prefix=f"helix-aac-{svc}-")
    datadir = os.path.join(scratch, "data")
    os.makedirs(datadir)
    db = os.path.join(datadir, dbname)
    p = None
    try:
        p, _, _ = boot(svc, datadir, scratch, "floor", target=floor)
        stop(p)
        built = os.path.exists(db) and flyway_head(db) == floor
        check(f"J {svc}: a private store is built with its schema held at V{floor}", built,
              f"head {flyway_head(db) if os.path.exists(db) else None}")
        if not built:
            return
        floor_cols = columns(db, table)
        check(f"J {svc}: at V{floor} {table} has no {column} column", column not in floor_cols, str(floor_cols))
        src = sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)
        live_cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
        common = [c for c in floor_cols if c in live_cols]
        q = ", ".join(f'"{c}"' for c in common)
        data = src.execute(f"SELECT {q} FROM {table} ORDER BY rowid").fetchall()
        src.close()
        con = sqlite3.connect(db)
        con.executemany(f"INSERT INTO {table} ({q}) VALUES ({', '.join('?' for _ in common)})", data)
        con.commit()
        con.close()
        before = rows_of(db, table, floor_cols)
        check(f"J {svc}: the floor store is POPULATED ({len(before)} {table} rows from this suite's stack)", len(before) > 0, "")
        p, port, up = boot(svc, datadir, scratch, "head")
        check(f"J {svc}: the populated store boots at the head", up, scratch)
        if not up:
            return
        for v in versions:
            check(f"J {svc}: V{v} is in the Flyway history, applied successfully", flyway_ok(db, v), "")
        check(f"J {svc}: {table}.{column} exists at the head", column in columns(db, table), "")
        check(f"J {svc}: every pre-existing row keeps every floor column byte-identical ({len(before)} rows)",
              rows_of(db, table, floor_cols) == before, "")
        check(f"J {svc}: {column} is NULL on every pre-existing row", all(r[0] is None for r in rows_of(db, table, [column])), "")
        s, b = H.call(f"http://127.0.0.1:{port}", "GET", api_path(db), actor=None)
        check(f"J {svc}: a pre-existing row reads through the API with no aaConsentRef key", s == 200 and "aaConsentRef" not in msg(b),
              f"{s} {msg(b)[:200]}")
    finally:
        stop(p)
        shutil.rmtree(scratch, ignore_errors=True)


def first_record(db):
    con = sqlite3.connect(db)
    try:
        return f"{XD}/records/{con.execute('SELECT id FROM external_data_records ORDER BY id LIMIT 1').fetchone()[0]}"
    finally:
        con.close()


def section_n(cfg, cp_url, cp1, reg):
    """Round 2 (u3d-th-6): origination's own re-check (FinancialDataService), with the hub out of the way. A private
    origination is booted against a FAKE hub (aa_handover_stub, OS-assigned port, every *_SERVICE_URL pinned by the
    harness, COUNTERPARTY_SERVICE_URL overridden to the fake). The fake hands over (1) a genuine handover captured from
    the real hub (the control: it lands), (2) the same with no aaConsent block, (3) the same with the consent's dataFrom
    a day after the statement's periodFrom. (2) and (3) are 409 AA_ANSWER_OUTSIDE_CONSENT, audited on origination's
    trail, and external_data_records is unchanged."""
    import aa_handover_stub as AHS
    print("\n-- N. origination re-checks a handover against the consent itself (a fake hub hands over what the hub never would) --")
    c_n = AAC.live_consent(cfg, cp_url, cp1["reference"], reg, provider="AA_ALPHA", customer=CLEAR)
    req = urllib.request.Request(cp_url + "/api/external-data/retrieve", method="POST",
                                 data=json.dumps({"counterpartyRef": cp1["reference"], "domain": "AA",
                                                  "consentRef": c_n["reference"]}).encode())
    for k, v in (("Content-Type", "application/json"), ("X-Actor", reg), ("X-Caller-Service", "origination-service")):
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=60) as r:
        genuine = json.loads(r.read().decode())
    blk = genuine.get("aaConsent") or {}
    data = ((genuine.get("payload") or {}).get("data")) or {}
    check("N (fixture) the real hub hands over a RETRIEVED AA answer with its aaConsent terms and a statement period",
          genuine.get("outcome") == "RETRIEVED" and blk.get("dataFrom") and data.get("periodFrom"), msg(genuine)[:300])
    fake = AHS.Stub()
    per = {"origination": {"COUNTERPARTY_SERVICE_URL": fake.base}}
    st2 = H.Stack(["origination"], {}, "aa-consent-n-" + uuid.uuid4().hex[:4], per_service_env=per)
    try:
        st2.start()
        orig2 = st2.url("origination")
        db = os.path.join(st2.data_dir, "origination.db")

        def records():
            con = sqlite3.connect(db)
            try:
                return [list(r) for r in con.execute("SELECT * FROM external_data_records ORDER BY id")]
            finally:
                con.close()

        def outside_events():
            ev = call(orig2, "GET", "/api/audit?eventType=AA_ANSWER_OUTSIDE_CONSENT&limit=1000", actor=None)[1] or []
            ev = ev.get("content", ev) if isinstance(ev, dict) else ev
            return sorted((e for e in ev if e.get("eventType") == "AA_ANSWER_OUTSIDE_CONSENT"), key=lambda e: e.get("id") or 0)

        path = f"{XD}/counterparties/{cp1['reference']}/AA/fetch"
        rec0, ev0 = records(), len(outside_events())
        no_block = {k: v for k, v in genuine.items() if k != "aaConsent"}
        late = dict(genuine)
        late_from = (dt.date.fromisoformat(str(data["periodFrom"])[:10]) + dt.timedelta(days=1)).isoformat()
        late["aaConsent"] = dict(blk, dataFrom=late_from)
        for label, answer in (("with no aaConsent block", no_block),
                              (f"whose consent dataFrom ({late_from}) is after the statement's periodFrom", late)):
            fake.answer(answer)
            h0 = len(fake.hits())
            s, b = call(orig2, "POST", path, {"consentRef": c_n["reference"]}, actor="analyst.user")
            evs = outside_events()
            check(f"N a RETRIEVED handover {label}: 409 AA_ANSWER_OUTSIDE_CONSENT, nothing landed",
                  s == 409 and "AA_ANSWER_OUTSIDE_CONSENT" in msg(b) and len(fake.hits()) == h0 + 1
                  and records() == rec0, f"{s} {msg(b)[:240]}")
            check("N ...audited AA_ANSWER_OUTSIDE_CONSENT on origination's own trail, naming the person",
                  len(evs) == ev0 + 1 and evs[-1].get("actor") == "analyst.user"
                  and evs[-1].get("subjectId") == cp1["reference"], msg(evs[-1:])[:300])
            ev0 = len(evs)
        fake.answer(genuine)
        s, b = call(orig2, "POST", path, {"consentRef": c_n["reference"]}, actor="analyst.user")
        check("N (control) the genuine handover through the same fake hub lands: the refusals are the re-check's",
              s == 200 and b.get("outcome") == "LANDED" and len(records()) == len(rec0) + 1
              and len(outside_events()) == ev0, f"{s} {msg(b)[:240]}")
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("N the private origination against the fake hub ran", False, f"{type(e).__name__}: {e} (logs {st2.log_dir})")
    finally:
        st2.stop()
        shutil.rmtree(st2.data_dir, ignore_errors=True)
        fake.stop()


def main():
    print("== e2e_aa_consent: U3 lane d — Account Aggregator data only inside a registered, live consent ==")
    stub = XS.Stub()
    per = {"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}
    stack = H.Stack(["counterparty", "origination"], {}, "aa-consent-" + uuid.uuid4().hex[:4], per_service_env=per)
    try:
        stack.start()
        run(stack, stub)
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop(keep_data=True)
        stub.stop()
    try:
        rows_present("counterparty-service", "counterparty.db", "external_data_calls", "aa_consent_ref", "109.390",
                     ["109.490", "109.491"], stack.data_dir, lambda db: f"{XD}/calls")
        rows_present("origination-service", "origination.db", "external_data_records", "aa_consent_ref", "106.390",
                     ["106.490"], stack.data_dir, first_record)
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the rows-present proof ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        shutil.rmtree(stack.data_dir, ignore_errors=True)
    print(f"\n== e2e_aa_consent: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
