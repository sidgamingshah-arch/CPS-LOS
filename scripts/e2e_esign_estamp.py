#!/usr/bin/env python3
"""
U4 lane b — the e-sign adapter (decision `esign/`, docs/INTEGRATIONS.md §2i), on a PRIVATE stack and the contract stub
`scripts/esign_provider_stub.py` (`helix.esign/1`; no real provider is reachable or contracted here).

What this suite proves (sections as docs/handoff/u4-brief-b.md item 11 numbers them):
  0. Shipped posture: ESIGN_POLICY/DEFAULT illustrative and disabled, no provider; readiness says legal review is
     required; a request is 409 ESIGN_DISABLED with nothing sent or written; the sweep does nothing.
  1. Validators at submit AND approve (a planted payload): every bad provider / policy shape is 400; a jurisdiction
     on either type is 400 at submit, in a bulk and at approval (one global record); the jurisdiction lines
     (JURONLY / JURBOTH) are planted underneath the API on throwaway keys only, for [2].
  2. Two keys: unapproved, off the ESIGN channel (LOCALNAME / OFFSITE), an expired licence, ESTAMP only, not global,
     ambiguous, and a host approved only on the BROKER channel — each 409 before a byte leaves, audited.
  3. Person rules: X-Actor, a SERVICE principal, the action, a document no longer CONFIRMED, the template, no
     signatories, the method, an unknown key, a source Helix did not generate, a digit run in a signatory name.
  4. Send: the pin equals the html, the signing copy and the bytes the provider got; the signers; one open request,
     also under two concurrent requests.
  5. Refresh and land: COMPLETED lands a new EsignSigned PDF read as digitally signed; a replay is a DUPLICATE; the
     generated document, signing copy, execution row and signatories are byte-identical.
  6. Answer refusals: digit run (never stored, never echoed or logged), unknown key, another request, over the cap,
     malware, redirect, a quarantined artefact, hash and signer mismatches, a differing re-delivery.
  7. Failures: a timed-out send and its same-key re-send, maxAttempts, a 4xx, a redirected send, DECLINED / EXPIRED.
  8. Withdrawn source, on the declared WITHDRAW_GUARD_BUILT branch.
 13. Cancel and the sweep (Tier 2): reason, rights, an answer after the cancel is not applied, the slot freed,
     run-now a person's act, nothing refreshed while the lane is off.
  9. Nothing of record moves (figures and state of record, the facade's envelope id).
 10. The trail: actor kinds; no signer name, answer body or digit run in any e-sign audit detail.
 e-stamp (Tier 2 items 11-12) and apply (Tier 3, item 14) are not built in this release.

Run:  python3 scripts/e2e_esign_estamp.py        (needs the jars: mvn -DskipTests clean package)
"""
import base64
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import esign_provider_stub as S  # noqa: E402

R = H.Results()
STACK = None
STUB = None
BASE = "/decision/api/esign"
MAKER = "cad.maker"               # CAD_OPS: holds esign-request
GEN, CONF, THIRD = "cad.officer", "credit.officer", "cro"
TEMPLATE = "FACILITY_AGREEMENT"
SVC_DOTTED = "esign.integration"  # declared SERVICE in [3], under an ordinary dotted name
# items 13 (e-stamp) is not built in this release; 14 (cancel, sweep) and 15 (the withdraw guard) are
WITHDRAW_GUARD_BUILT = True


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b.get("detail") or json.dumps(b, default=str))
    return json.dumps(b, default=str)


def g(method, path, body=None, actor="analyst.user"):
    return H.call(STACK.url("gateway"), method, path, body, actor=actor, timeout=120)


def must(st, b, what):
    if st != 200:
        raise RuntimeError(f"{what}: {st} {msg(b)[:400]}")
    return b


def master(mtype, key, payload, approve=True):
    st, rec = g("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                actor="config.admin")
    if st != 200 or not approve:
        return st, rec
    return g("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor="config.checker")


def records(mtype):
    st, recs = g("GET", f"/config/api/masters/{mtype}", actor=None)
    return recs if st == 200 and isinstance(recs, list) else []


def provider(base, **kw):
    host = base.split("://", 1)[1].split(":")[0].split("/")[0]
    p = {"active": True, "approved": True, "label": "Illustrative e-sign provider (contract stub)",
         "contract": "helix.esign/1", "baseUrl": base, "host": host,
         "licenceReference": "ILLUSTRATIVE-LICENCE", "licenceExpiry": "2099-12-31",
         "capabilities": ["ESIGN"], "methods": ["REMOTE_ONE_TIME_CODE", "CERTIFICATE_TOKEN"], "illustrative": True}
    p.update(kw)
    return p


def policy(**kw):
    p = {"enabled": True, "illustrative": True, "templates": [TEMPLATE],
         "methods": ["REMOTE_ONE_TIME_CODE", "CERTIFICATE_TOKEN"], "maxSigners": 4, "maxAttempts": 3,
         "maxAnswerBytes": 65536, "maxArtefactBytes": 10485760,
         "stamp": {"enabled": False, "articles": [], "stampBeforeSign": []},
         "note": "e2e: enabled on a private stack only"}
    p.update(kw)
    return p


def request(exec_ref, exec_doc, code="STUB", method="REMOTE_ONE_TIME_CODE", actor=MAKER):
    return g("POST", f"{BASE}/requests", {"executionRef": exec_ref, "executionDocumentId": exec_doc,
                                          "providerCode": code, "method": method}, actor=actor)


def refresh(ref, actor=MAKER):
    return g("POST", f"{BASE}/requests/{ref}/refresh", actor=actor)


def view(ref):
    st, v = g("GET", f"{BASE}/requests/{ref}", actor=MAKER)
    return v if st == 200 and isinstance(v, dict) else {}


def outcomes(v):
    return [s.get("outcome") for s in (v or {}).get("steps") or []]


def audit_events(ref, event=None):
    st, ev = g("GET", f"/decision/api/audit/subject?type=EsignRequest&id={ref}", actor=None)
    ev = ev if isinstance(ev, list) else []
    return [e for e in ev if event is None or e.get("eventType") == event]


def audit_by_type(event):
    st, ev = g("GET", f"/decision/api/audit?eventType={event}", actor=None)
    return [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == event]


APP = {}


def deal():
    st, cp = g("POST", "/counterparty/api/counterparties", {
        "legalName": "Esign Test Fabrics Ltd", "legalForm": "PRIVATE_LTD",
        "registrationNo": "U17100MH2014PTC" + str(abs(hash(STACK.data_dir)) % 900000 + 100000),
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty create")
    st, app = g("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 150_000_000, "currency": "INR", "tenorMonths": 48, "purpose": "Looms",
        "collateralType": "PROPERTY", "collateralValue": 200_000_000, "secured": True}, actor="rm.user")
    ref = APP["ref"] = must(st, app, "application create")["reference"]
    # real figures of record, so section 9's snapshot compares figures, not two empty reads
    must(*g("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"),
         "spread")
    must(*g("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "spread confirm")
    must(*g("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*g("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "rating confirm")
    must(*g("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    st, pr = g("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
    APP["priced"] = st == 200
    return ref


def document(confirm=True, signers=(("Bank Authorised Officer", "INTERNAL"), ("Borrower Managing Director", "CUSTOMER")),
             template=TEMPLATE):
    """A generated (and confirmed) document in its own execution package, with its signatories."""
    ref = APP["ref"]
    d = must(*g("POST", f"/decision/api/docs/applications/{ref}/generate",
                {"templateKey": template, "variables": {}}, actor=GEN), "generate")
    if confirm:
        must(*g("POST", f"/decision/api/docs/{d['id']}/confirm", {"comment": "ok"}, actor=CONF), "confirm")
        pkg = must(*g("POST", "/decision/api/execution/packages",
                      {"subjectRef": ref, "documents": [{"docRef": str(d["id"])}]}, actor=GEN), "package")
        er = pkg["executionPackage"]["execRef"]
        ed = pkg["documents"][0]["document"]["id"]
        for name, side in signers:
            must(*g("POST", f"/decision/api/execution/packages/{er}/documents/{ed}/signatories",
                    {"name": name, "role": "DIRECTOR", "side": side}, actor=GEN), "signatory")
        return {"gen": d["id"], "exec": er, "execDoc": ed}
    return {"gen": d["id"]}


def gen_doc(gid):
    st, d = g("GET", f"/decision/api/docs/{gid}", actor=GEN)
    return d if st == 200 else None


def sent(d, mode="accept"):
    """Request e-sign of the document with the stub in `mode`; the request's view."""
    STUB.set(mode)
    st, v = request(d["exec"], d["execDoc"])
    STUB.set("accept")
    return st, v


def completes(mode, expect, label):
    """A fresh document sent, then refreshed with the stub in `mode`: the request's view after."""
    d = document()
    st, v = sent(d)
    check(f"[{label}] sent and ACCEPTED", st == 200 and v.get("status") == "ACCEPTED", f"{st} {msg(v)[:200]}")
    ref = v.get("requestRef")
    STUB.set(mode)
    st, r = refresh(ref)
    STUB.set("accept")
    return d, ref, st, r



SIGNER_NAMES = ("Bank Authorised Officer", "Borrower Managing Director")


def dms_count(subject_type):
    """Stored documents of one subject type (the store's own table, read-only)."""
    with sqlite3.connect(os.path.join(STACK.data_dir, "decision.db"), timeout=30) as db:
        return db.execute("SELECT count(*) FROM stored_document WHERE subject_type = ?", (subject_type,)).fetchone()[0]


def request_rows():
    with sqlite3.connect(os.path.join(STACK.data_dir, "decision.db"), timeout=30) as db:
        return db.execute("SELECT count(*) FROM esign_requests").fetchone()[0]


def open_rows(gen_id):
    with sqlite3.connect(os.path.join(STACK.data_dir, "decision.db"), timeout=30) as db:
        return db.execute("SELECT count(*) FROM esign_requests WHERE generated_document_id = ? AND open_document_key "
                          "IS NOT NULL", (gen_id,)).fetchone()[0]


def plant_and_approve(mtype, key, good, bad, jurisdiction=None):
    """Submit a valid payload, rewrite the PENDING row's stored payload to `bad`, then approve: the approval re-runs
    the gate (the payload a submit would never have let in)."""
    st, rec = g("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": jurisdiction,
                                                         "payload": good}, actor="config.admin")
    if st != 200:
        return st, rec
    with sqlite3.connect(os.path.join(STACK.data_dir, "config.db"), timeout=30) as db:
        db.execute("UPDATE master_records SET payload = ? WHERE id = ?", (json.dumps(bad), rec["id"]))
    st, b = g("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    if st != 200:  # leave no pending record behind
        g("POST", f"/config/api/masters/records/{rec['id']}/reject", {"reason": "e2e: planted payload refused"},
          actor="config.checker")
    return st, b


def master_j(mtype, key, payload, jurisdiction):
    st, rec = g("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": jurisdiction,
                                                         "payload": payload}, actor="config.admin")
    if st != 200:
        return st, rec
    return g("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor="config.checker")


def package(gen_ref, signers=(("Bank Authorised Officer", "INTERNAL"), ("Borrower Managing Director", "CUSTOMER"))):
    pkg = must(*g("POST", "/decision/api/execution/packages",
                  {"subjectRef": APP["ref"], "documents": [{"docRef": str(gen_ref)}]}, actor=GEN), "package")
    er = pkg["executionPackage"]["execRef"]
    ed = pkg["documents"][0]["document"]["id"]
    for name, side in signers:
        must(*g("POST", f"/decision/api/execution/packages/{er}/documents/{ed}/signatories",
                {"name": name, "role": "DIRECTOR", "side": side}, actor=GEN), "signatory")
    return er, ed


def exec_state(er):
    st, p = g("GET", f"/decision/api/execution/packages/{er}", actor=GEN)
    return H.canon(p) if st == 200 else None


def gen_state(gid):
    d = gen_doc(gid) or {}
    return H.canon({k: d.get(k) for k in ("html", "status", "confirmedBy", "confirmedAt", "clauses", "languages",
                                          "templateKey", "version")})


def stub_calls():
    return len(STUB.hits())


def main():
    global STACK, STUB
    STUB = S.Stub()
    STACK = H.Stack(["config", "counterparty", "origination", "risk", "decision", "gateway"], {}, "esign",
                    per_service_env={"decision": {"HELIX_ESIGN_EGRESS_ALLOWED_HOSTS": "127.0.0.1",
                                                     # the timer never fires: only run-now refreshes here
                                                     "HELIX_ESIGN_REFRESH_SWEEP_SECONDS": "86400"}}).start()
    try:
        run()
    finally:
        STACK.stop()
        STUB.stop()
    print(f"\nRESULT: {R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)


def run():
    # ---------------------------------------------------------------- 0
    print("\n== 0. Shipped posture ==")
    pol = [r for r in records("ESIGN_POLICY") if r.get("recordKey") == "DEFAULT"]
    check("[0] ESIGN_POLICY/DEFAULT is seeded global, illustrative and disabled, stamp off",
          len(pol) == 1 and pol[0].get("jurisdiction") in (None, "")
          and (pol[0].get("payload") or {}).get("enabled") is False
          and (pol[0].get("payload") or {}).get("illustrative") is True
          and ((pol[0].get("payload") or {}).get("stamp") or {}).get("enabled") is False, json.dumps(pol)[:300])
    check("[0] no ESIGN_PROVIDER ships", records("ESIGN_PROVIDER") == [], json.dumps(records("ESIGN_PROVIDER"))[:200])
    seeded = (pol[0].get("payload") if pol else None) or {}
    st, b = master("ESIGN_POLICY", "DEFAULT", seeded, approve=False)
    check("[0] the seeded payload is one the API accepts (re-submitted, then rejected)", st == 200,
          f"{st} {msg(b)[:200]}")
    if st == 200:
        g("POST", f"/config/api/masters/records/{b['id']}/reject", {"reason": "e2e: seed re-submission only"},
          actor="config.checker")
    deal()
    docA = must(*g("POST", f"/decision/api/docs/applications/{APP['ref']}/generate",
                   {"templateKey": TEMPLATE, "variables": {}}, actor=GEN), "generate A")
    docB = must(*g("POST", f"/decision/api/docs/applications/{APP['ref']}/generate",
                   {"templateKey": TEMPLATE, "variables": {}}, actor=GEN), "generate B")
    must(*g("POST", f"/decision/api/docs/{docA['id']}/confirm", {"comment": "ok"}, actor=CONF), "confirm A")
    erA, edA = package(docA["id"])
    d0 = {"gen": docA["id"], "exec": erA, "execDoc": edA}
    st, rd = g("GET", f"{BASE}/readiness/{d0['gen']}", actor=MAKER)
    codes = [x.get("code") for x in (rd or {}).get("blockers") or []]
    check("[0] readiness: not ready, legal review required, POLICY_DISABLED and NO_APPROVED_PROVIDER named",
          st == 200 and rd.get("ready") is False and rd.get("legalReviewRequired") is True
          and "POLICY_DISABLED" in codes and "NO_APPROVED_PROVIDER" in codes, f"{st} {msg(rd)[:300]}")
    rows0, src0 = request_rows(), dms_count("EsignSource")
    st, b = request(d0["exec"], d0["execDoc"])
    check("[0] a request while the lane is OFF is 409 ESIGN_DISABLED, the stub called 0 times, nothing written",
          st == 409 and "ESIGN_DISABLED" in msg(b) and stub_calls() == 0 and request_rows() == rows0
          and dms_count("EsignSource") == src0, f"{st} {msg(b)[:200]}")
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor=MAKER)
    check("[0] the refresh sweep's run-now, with the lane OFF and no request held, calls nothing (the disabled sweep "
          "over an open request is section 13's)", st == 200 and stub_calls() == 0,
          f"{st} {msg(b)[:200]}")

    # ---------------------------------------------------------------- 1
    print("\n== 1. Validators (submit and approve) ==")
    base_p = provider(STUB.base)
    prov_bad = (("plain http to a non-loopback host", {"baseUrl": "http://esign.example.com", "host": "esign.example.com"},
                 "plain http is allowed only to a loopback host"),
                ("a host that is not the baseUrl's", {"host": "other.example.com"}, "is not the baseUrl's host"),
                ("an approved record with no licence", {"licenceReference": None}, "licenceReference is required"),
                ("an approved record with no licence expiry", {"licenceExpiry": None}, "licenceExpiry is required"),
                ("a wrong contract", {"contract": "helix.esign/2"}, "contract must be"),
                ("an apiKey field", {"apiKey": "not-a-real-key"}, "a credential is never a master field"),
                ("an unknown key", {"certificateSerial": "x"}, "certificateSerial"))
    for label, change, names in prov_bad:
        bad = {k: v for k, v in dict(base_p, **change).items() if v is not None}
        st, b = master("ESIGN_PROVIDER", "BADPROV", bad, approve=False)
        check(f"[1] ESIGN_PROVIDER with {label} is 400 at submit, naming it", st == 400 and names in msg(b),
              f"{st} {msg(b)[:200]}")
        st, b = plant_and_approve("ESIGN_PROVIDER", "BADPROV", base_p, bad)
        check(f"[1] ...and 400 again at approve when planted, naming it", st == 400 and names in msg(b),
              f"{st} {msg(b)[:200]}")
    st, b = master("ESIGN_PROVIDER", "bad-key", base_p, approve=False)
    check("[1] ESIGN_PROVIDER under a record key that breaks the pattern is 400", st == 400, f"{st} {msg(b)[:200]}")
    pol_bad = (("an unknown method", {"methods": ["REMOTE_ONE_TIME_CODE", "VIDEO_CALL"]}, "VIDEO_CALL"),
               ("maxSigners 11", {"maxSigners": 11}, "maxSigners"),
               ("maxArtefactBytes over the ceiling", {"maxArtefactBytes": 30 * 1024 * 1024}, "maxArtefactBytes"),
               ("an unknown nested key", {"stamp": {"enabled": False, "articles": [], "stampBeforeSign": [], "x": 1}},
                "unknown key"),
               ("enabled with no template", {"templates": []}, "needs at least one template"),
               ("e-stamp enabled (not built)", {"stamp": {"enabled": True, "articles": [], "stampBeforeSign": []}},
                "not built"))
    for label, change, names in pol_bad:
        st, b = master("ESIGN_POLICY", "DEFAULT", policy(**change), approve=False)
        check(f"[1] ESIGN_POLICY with {label} is 400 at submit, naming it", st == 400 and names in msg(b),
              f"{st} {msg(b)[:200]}")
        st, b = plant_and_approve("ESIGN_POLICY", "DEFAULT", policy(enabled=False), policy(**change))
        check(f"[1] ...and 400 again at approve when planted, naming it", st == 400 and names in msg(b),
              f"{st} {msg(b)[:200]}")
    # both types are one global record (MasterDataService requireGlobal): a jurisdiction is 400 at submit, in a bulk
    # and at approval, and nothing scoped is stored
    def plant(sql, args):
        with sqlite3.connect(os.path.join(STACK.data_dir, "config.db"), timeout=30) as db:
            return db.execute(sql, args).rowcount

    def scoped_rows():
        with sqlite3.connect(os.path.join(STACK.data_dir, "config.db"), timeout=30) as db:
            return db.execute("SELECT count(*) FROM master_records WHERE master_type IN ('ESIGN_PROVIDER', "
                              "'ESIGN_POLICY') AND jurisdiction IS NOT NULL AND jurisdiction <> ''").fetchone()[0]

    for mtype, key, pl in (("ESIGN_PROVIDER", "JURPROV", base_p), ("ESIGN_POLICY", "DEFAULT", policy(enabled=False))):
        st, b = master_j(mtype, key, pl, "IN-RBI")
        check(f"[1] {mtype} with jurisdiction IN-RBI is 400 at submit, naming it (one global record)",
              st == 400 and "IN-RBI" in msg(b) and "jurisdiction" in msg(b).lower(), f"{st} {msg(b)[:200]}")
        st, b = g("POST", f"/config/api/masters/{mtype}/bulk",
                  [{"recordKey": key, "jurisdiction": "IN-RBI", "payload": pl}], actor="config.admin")
        check(f"[1] ...{mtype} as a bulk row with a jurisdiction is 400", st == 400 and "IN-RBI" in msg(b),
              f"{st} {msg(b)[:200]}")
        st, rec = master(mtype, key, pl, approve=False)
        n = plant("UPDATE master_records SET jurisdiction = 'IN-RBI' WHERE id = ? AND status = 'PENDING_APPROVAL'",
                  ((rec or {}).get("id"),))
        st2, b2 = g("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor="config.checker")
        left = [r for r in records(mtype) if r.get("id") == (rec or {}).get("id")]
        with sqlite3.connect(os.path.join(STACK.data_dir, "config.db"), timeout=30) as db:
            status = db.execute("SELECT status FROM master_records WHERE id = ?", ((rec or {}).get("id"),)).fetchone()
        check(f"[1] ...and a PENDING {mtype} given a jurisdiction underneath the API is 400 at approval, still PENDING",
              st == 200 and n == 1 and st2 == 400 and "IN-RBI" in msg(b2) and not left
              and status and status[0] == "PENDING_APPROVAL", f"{st} {n} {st2} {msg(b2)[:200]} {status}")
        plant("UPDATE master_records SET jurisdiction = NULL WHERE id = ?", ((rec or {}).get("id"),))
        g("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/reject", {"reason": "e2e: scoped probe"},
          actor="config.checker")
    check("[1] no ESIGN_PROVIDER / ESIGN_POLICY row carries a jurisdiction", scoped_rows() == 0, str(scoped_rows()))
    # the registry's own refusal of a scoped line ([2]) stays proven: the lines a deployment could have stored before the
    # guard are planted underneath the API, on throwaway keys only
    must(*master("ESIGN_PROVIDER", "JURONLY", base_p), "JURONLY line")
    n1 = plant("UPDATE master_records SET jurisdiction = 'IN-RBI' WHERE master_type = 'ESIGN_PROVIDER' "
               "AND record_key = 'JURONLY' AND status = 'ACTIVE'", ())
    must(*master("ESIGN_PROVIDER", "JURBOTH", base_p), "JURBOTH line v1")
    must(*master("ESIGN_PROVIDER", "JURBOTH", base_p), "JURBOTH global line v2")
    n2 = plant("UPDATE master_records SET status = 'ACTIVE', jurisdiction = 'IN-RBI' WHERE master_type = "
               "'ESIGN_PROVIDER' AND record_key = 'JURBOTH' AND version = 1 AND status = 'INACTIVE'", ())
    check("[1] planted: JURONLY's one ACTIVE line is scoped; JURBOTH holds a global and a scoped ACTIVE line",
          n1 == 1 and n2 == 1, f"{n1} {n2}")
    check("[1] the stub saw nothing", stub_calls() == 0, str(stub_calls()))

    # ---------------------------------------------------------------- 2
    print("\n== 2. Two keys: every refusal before a byte leaves ==")
    must(*master("ESIGN_POLICY", "DEFAULT", policy()), "enable ESIGN_POLICY")
    must(*master("ESIGN_PROVIDER", "UNAPPR", provider(STUB.base, approved=False)), "UNAPPR")
    must(*master("ESIGN_PROVIDER", "LOCALNAME", provider(STUB.base.replace("127.0.0.1", "localhost"))), "LOCALNAME")
    must(*master("ESIGN_PROVIDER", "OFFSITE", provider("https://esign.example.com")), "OFFSITE")
    must(*master("ESIGN_PROVIDER", "EXPIRED", provider(STUB.base, licenceExpiry="2020-01-01")), "EXPIRED")
    must(*master("ESIGN_PROVIDER", "STAMPONLY", provider(STUB.base, capabilities=["ESTAMP"])), "STAMPONLY")
    must(*master("ESIGN_PROVIDER", "OTPONLY", provider(STUB.base, methods=["REMOTE_ONE_TIME_CODE"])), "OTPONLY")
    cases = [("UNAPPR", "ESIGN_PROVIDER_NOT_APPROVED"), ("LOCALNAME", "ESIGN_PROVIDER_EGRESS_REFUSED"),
             ("OFFSITE", "ESIGN_PROVIDER_EGRESS_REFUSED"), ("EXPIRED", "ESIGN_PROVIDER_LICENCE_EXPIRED"),
             ("STAMPONLY", "ESIGN_PROVIDER_NOT_CAPABLE")]
    cases.append(("JURONLY", "ESIGN_RECORD_NOT_GLOBAL"))
    cases.append(("JURBOTH", "RECORD_AMBIGUOUS"))
    for code, want in cases:
        before = len(audit_by_type("ESIGN_REFUSED")) + len(audit_by_type("ESIGN_EGRESS_REFUSED"))
        st, b = request(d0["exec"], d0["execDoc"], code=code)
        after = len(audit_by_type("ESIGN_REFUSED")) + len(audit_by_type("ESIGN_EGRESS_REFUSED"))
        check(f"[2] {code}: 409 {want}, nothing sent, audited", st == 409 and want in msg(b) and stub_calls() == 0
              and after > before, f"{st} {msg(b)[:200]}")
    must(*master("LLM_EGRESS_ALLOWLIST", "localhost", {"host": "localhost", "channels": ["BROKER"],
                                                       "purpose": "e2e: a BROKER approval must not open ESIGN"}),
         "BROKER allowlist for localhost")
    STACK.invalidate_llm()
    st, b = request(d0["exec"], d0["execDoc"], code="LOCALNAME")
    check("[2] a host approved only on the BROKER channel is still ESIGN_PROVIDER_EGRESS_REFUSED",
          st == 409 and "ESIGN_PROVIDER_EGRESS_REFUSED" in msg(b) and stub_calls() == 0, f"{st} {msg(b)[:200]}")
    must(*master("ESIGN_PROVIDER", "STUB", provider(STUB.base)), "ESIGN_PROVIDER STUB")
    # the egress check runs again on every refresh: a host the ESIGN channel no longer lists is never called
    must(*master("LLM_EGRESS_ALLOWLIST", "localhost", {"host": "localhost", "channels": ["BROKER", "ESIGN"],
                                                       "purpose": "e2e: localhost approved for ESIGN for one request"}),
         "ESIGN allowlist for localhost")
    STACK.invalidate_llm()
    d2 = document()
    st, v = request(d2["exec"], d2["execDoc"], code="LOCALNAME")
    ref2 = (v or {}).get("requestRef")
    check("[2] a host an ACTIVE LLM_EGRESS_ALLOWLIST record lists for ESIGN is callable (ACCEPTED)",
          st == 200 and v.get("status") == "ACCEPTED", f"{st} {msg(v)[:200]}")
    must(*master("LLM_EGRESS_ALLOWLIST", "localhost", {"host": "localhost", "channels": ["BROKER"],
                                                       "purpose": "e2e: ESIGN taken off localhost again"}),
         "ESIGN taken off localhost")
    STACK.invalidate_llm()
    polls = STUB.counts().get("status", 0)
    st, b = refresh(ref2)
    check("[2] once the channel no longer lists the host, a refresh is 409 ESIGN_PROVIDER_EGRESS_REFUSED and the "
          "provider is not called", st == 409 and "ESIGN_PROVIDER_EGRESS_REFUSED" in msg(b)
          and STUB.counts().get("status", 0) == polls, f"{st} {msg(b)[:200]}")
    st, c = g("POST", f"{BASE}/requests/{ref2}/cancel", {"reason": "e2e: the provider's host left the channel"},
              actor=MAKER)
    check("[2] that request is cancelled locally and the provider, now unreachable, is recorded not told",
          st == 200 and c.get("status") == "CANCELLED" and "PROVIDER_NOT_TOLD" in outcomes(c), f"{st} {outcomes(c)}")

    # ---------------------------------------------------------------- 3
    print("\n== 3. Person rules ==")
    calls3 = stub_calls()
    st, b = H.call(STACK.url("gateway"), "POST", f"{BASE}/requests",
                   {"executionRef": d0["exec"], "executionDocumentId": d0["execDoc"], "providerCode": "STUB",
                    "method": "REMOTE_ONE_TIME_CODE"}, actor=None)
    check("[3] no X-Actor is 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], actor="system.decision-service")
    check("[3] a SERVICE principal is 403 by the person rule (naming the principal's kind), not by a missing role",
          st == 403 and "principal" in msg(b) and "named person" in msg(b), f"{st} {msg(b)[:200]}")
    # an ordinary dotted name DECLARED SERVICE, holding the CAD role: only the kind rule can refuse it (powerbi.reader
    # would be refused first by the read-only principal guard, never reaching the e-sign gate)
    must(*master("ACTOR_ROLE", SVC_DOTTED, {"displayName": "e2e: an integration declared SERVICE",
                                            "roles": ["CAD_OPS"], "principalKind": "SERVICE"}), "declared SERVICE")
    g("POST", "/decision/api/governance/rbac/cache/invalidate", actor="config.admin")
    st, b = request(d0["exec"], d0["execDoc"], actor=SVC_DOTTED)
    check("[3] a principal DECLARED SERVICE under an ordinary dotted name (holding the role) is 403 by its kind",
          st == 403 and "resolves as a SERVICE principal" in msg(b) and stub_calls() == calls3, f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], actor="rm.user")
    check("[3] a person without esign-request (RM) is 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = g("POST", "/decision/api/execution/packages", {"subjectRef": APP["ref"],
                                                           "documents": [{"docRef": str(docB["id"])}]}, actor=GEN)
    check("[3] DRAFT document B cannot even be packaged (the facade's confirm gate, 409)", st == 409,
          f"{st} {msg(b)[:200]}")
    dW = document()
    must(*g("POST", f"/decision/api/docs/{dW['gen']}/withdraw", {"reason": "e2e: withdrawn before any request"},
            actor="compliance.officer"), "withdraw W")
    st, b = request(dW["exec"], dW["execDoc"])
    check("[3] a document that is no longer CONFIRMED (withdrawn) is 409 ESIGN_SOURCE_NOT_CONFIRMED",
          st == 409 and "ESIGN_SOURCE_NOT_CONFIRMED" in msg(b), f"{st} {msg(b)[:200]}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy(templates=["SANCTION_LETTER"])), "policy without the template")
    st, b = request(d0["exec"], d0["execDoc"])
    check("[3] a template the policy does not list is 409 ESIGN_TEMPLATE_NOT_ELIGIBLE",
          st == 409 and "ESIGN_TEMPLATE_NOT_ELIGIBLE" in msg(b), f"{st} {msg(b)[:200]}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy()), "policy restored")
    dn = document(signers=())
    st, b = request(dn["exec"], dn["execDoc"])
    check("[3] a document with no signatories is 409 ESIGN_NO_SIGNATORIES",
          st == 409 and "ESIGN_NO_SIGNATORIES" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], code="OTPONLY", method="CERTIFICATE_TOKEN")
    check("[3] a method the provider does not offer is 409 ESIGN_METHOD_NOT_ALLOWED",
          st == 409 and "ESIGN_METHOD_NOT_ALLOWED" in msg(b), f"{st} {msg(b)[:200]}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy(methods=["REMOTE_ONE_TIME_CODE"])), "policy OTP only")
    st, b = request(d0["exec"], d0["execDoc"], method="CERTIFICATE_TOKEN")
    check("[3] a method the POLICY does not allow (the provider offers it) is 409 ESIGN_METHOD_NOT_ALLOWED",
          st == 409 and "ESIGN_METHOD_NOT_ALLOWED" in msg(b) and stub_calls() == calls3, f"{st} {msg(b)[:200]}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy()), "policy restored (both methods)")
    typed = "4831 7720 9154 6610"
    for field, value in (("providerCode", "A" + typed.replace(" ", "")), ("providerCode", typed),
                         ("method", "OTP " + typed)):
        body_ = {"executionRef": d0["exec"], "executionDocumentId": d0["execDoc"], "providerCode": "STUB",
                 "method": "REMOTE_ONE_TIME_CODE"}
        body_[field] = value
        st, b = g("POST", f"{BASE}/requests", body_, actor=MAKER)
        check(f"[3] a typed {field} that is not its closed shape is 400, the value never echoed",
              st == 400 and typed not in msg(b) and typed.replace(" ", "") not in msg(b), f"{st} {msg(b)[:200]}")
    trail = json.dumps([[e.get("summary"), e.get("subjectRef"), e.get("detail")] for e in audit_by_type("ESIGN_REFUSED")])
    check("[3] ...and no typed value reaches the trail (ESIGN_REFUSED summaries, subjects and details)",
          typed not in trail and typed.replace(" ", "") not in trail, trail[:200])
    st, b = g("POST", f"{BASE}/requests", {"executionRef": d0["exec"], "executionDocumentId": d0["execDoc"],
                                           "providerCode": "STUB", "method": "REMOTE_ONE_TIME_CODE", "x": 1},
              actor=MAKER)
    check("[3] an unknown body key is 400", st == 400, f"{st} {msg(b)[:200]}")
    rows = request_rows()
    for label, ref in (("an external text ref", "EXT-AGREEMENT-1"), ("a number naming no generated document", "987654")):
        st, pk = g("POST", "/decision/api/execution/packages",
                   {"subjectRef": APP["ref"], "documents": [{"docRef": ref, "title": "External"}]}, actor=GEN)
        if st != 200:
            check(f"[3] the facade allows a package row with {label}", False, f"{st} {msg(pk)[:200]}")
            continue
        er, ed = pk["executionPackage"]["execRef"], pk["documents"][0]["document"]["id"]
        must(*g("POST", f"/decision/api/execution/packages/{er}/documents/{ed}/signatories",
                {"name": "Bank Authorised Officer", "role": "DIRECTOR", "side": "INTERNAL"}, actor=GEN), "sig")
        st, b = request(er, ed)
        check(f"[3] a package row with {label} is 409 ESIGN_SOURCE_NOT_GENERATED, nothing written or sent",
              st == 409 and "ESIGN_SOURCE_NOT_GENERATED" in msg(b) and request_rows() == rows and stub_calls() == calls3,
              f"{st} {msg(b)[:200]}")
    dd = document(signers=(("Signer " + S.IDRUN, "CUSTOMER"),))
    st, b = request(dd["exec"], dd["execDoc"])
    check("[3] a signatory name holding a 12-digit grouped run is 409 ESIGN_SIGNATORY_NAME_NOT_SENDABLE, naming the "
          "signatory, the digits not echoed", st == 409 and "ESIGN_SIGNATORY_NAME_NOT_SENDABLE" in msg(b)
          and S.IDRUN not in msg(b) and stub_calls() == calls3, f"{st} {msg(b)[:200]}")

    # ---------------------------------------------------------------- 4
    print("\n== 4. Send ==")
    snap_fig, snap_state = H.figures_of_record(STACK, APP["ref"]), H.state_of_record(STACK, APP["ref"])
    rating0 = json.loads(snap_fig.get("rating") or "{}")
    pricing0 = json.loads(snap_fig.get("pricing") or "{}")
    check("[4] the figures-of-record snapshot is not vacuous: a grade and a PD (and a rate, when pricing answered)",
          rating0.get("finalGrade") and rating0.get("pd") is not None
          and (not APP.get("priced") or pricing0.get("recommendedRate") is not None),
          f"{snap_fig.get('rating')} {snap_fig.get('pricing')} priced={APP.get('priced')}")
    d = d0
    gen_before, exec_before = gen_state(d["gen"]), exec_state(d["exec"])
    html = (gen_doc(d["gen"]) or {}).get("html") or ""
    st, v = request(d["exec"], d["execDoc"])
    ref = (v or {}).get("requestRef")
    check("[4] ACCEPTED with the provider's envelope", st == 200 and v.get("status") == "ACCEPTED"
          and v.get("envelopeRef") and v.get("open") is True, f"{st} {msg(v)[:300]}")
    send = [h for h in STUB.hits() if h["kind"] == "send"]
    body = json.loads(send[-1]["body"]) if send else {}
    pin = hashlib.sha256(html.encode()).hexdigest()
    sc = (v.get("documents") or {}).get("signingCopy") or {}
    st_c, copy = H.call(STACK.url("gateway"), "GET", f"/decision/api/documents/{sc.get('documentId')}", actor=MAKER,
                        raw=True)
    check("[4] the signing copy's sha256 = sha256(html) = the row's pin = the sha of the bytes the stub received",
          v.get("sourceSha256") == pin and st_c == 200 and hashlib.sha256(str(copy).encode()).hexdigest() == pin
          and body and hashlib.sha256(base64.b64decode(body["document"]["bytesBase64"])).hexdigest() == pin
          and body["document"]["sha256"] == base64.b64encode(bytes.fromhex(pin)).decode(), "")
    check("[4] the signers sent are the two signatories, with no other personal field",
          [(x.get("name"), x.get("side")) for x in body.get("signers") or []]
          == [(SIGNER_NAMES[0], "INTERNAL"), (SIGNER_NAMES[1], "CUSTOMER")]
          and all(set(x) == {"seq", "name", "side", "method"} for x in body.get("signers") or [])
          and send[-1]["idempotencyKey"] == ref, json.dumps(body.get("signers")))
    check("[4] the send body carries exactly the contract's keys, the document exactly its four",
          set(body) == {"contract", "requestRef", "document", "signers", "licenceReference"}
          and set(body.get("document") or {}) == {"filename", "contentType", "sha256", "bytesBase64"},
          str(sorted(body)))
    st, b = request(d["exec"], d["execDoc"])
    check("[4] a second request on the document is 409 ESIGN_REQUEST_OPEN", st == 409 and "ESIGN_REQUEST_OPEN" in msg(b),
          f"{st} {msg(b)[:200]}")
    dc = document()
    res = []
    ths = [threading.Thread(target=lambda: res.append(request(dc["exec"], dc["execDoc"]))) for _ in range(2)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    # On SQLite the single writer serialises the two transactions, so the in-transaction read decides here; the
    # unique index ux_esign_requests_open and the lockAll are what decide it on the PostgreSQL profile.
    check("[4] two concurrent requests on a fresh document: one ACCEPTED, one 409, exactly one open row",
          sorted(x[0] for x in res) == [200, 409] and open_rows(dc["gen"]) == 1, str([(x[0], msg(x[1])[:80]) for x in res]))

    # ---------------------------------------------------------------- 5
    print("\n== 5. Refresh and land ==")
    st, r = refresh(ref)
    check("[5] pending: no change (REFRESHED, still ACCEPTED)", st == 200 and r.get("status") == "ACCEPTED"
          and outcomes(r)[-1] == "REFRESHED", f"{st} {outcomes(r)}")
    st, b = refresh(ref, actor="rm.user")
    check("[5] a refresh by a person without the action is 403", st == 403, f"{st} {msg(b)[:200]}")
    signed0 = dms_count("EsignSigned")
    STUB.set("complete")
    st, r = refresh(ref)
    signed = (r.get("documents") or {}).get("signed") or {}
    check("[5] complete: COMPLETED, a NEW EsignSigned document whose sha is the stated one and not the copy's",
          st == 200 and r.get("status") == "COMPLETED" and signed.get("served") is True
          and dms_count("EsignSigned") == signed0 + 1 and r.get("signedSha256") and r.get("signedSha256") != pin
          and r.get("signedSha256") in (hashlib.sha256(S.synthetic_pdf(v.get("envelopeRef"))).hexdigest(),
                                        base64.b64encode(hashlib.sha256(S.synthetic_pdf(v.get("envelopeRef"))).digest()).decode()),
          f"{st} {r.get('status')} {outcomes(r)}")
    st, raw = H.call(STACK.url("gateway"), "GET", f"/decision/api/documents/{signed.get('documentId')}", actor=MAKER,
                     raw=True)
    check("[5] the landed artefact is the provider's PDF", st == 200 and str(raw).startswith("%PDF-"),
          f"{st} {str(raw)[:60]}")
    st, integ = g("GET", f"/decision/api/documents/{signed.get('documentId')}/integrity", actor=MAKER)
    ds = (((integ or {}).get("checks") or {}).get("tamper") or {}).get("summary") or {}
    check("[5] its integrity read exists and states digitallySigned true", st == 200 and ds.get("digitallySigned") is True,
          f"{st} {json.dumps(integ)[:300]}")
    st, r2 = refresh(ref)
    check("[5] a replay refresh: DUPLICATE, no second artefact", st == 200 and outcomes(r2)[-1] == "DUPLICATE"
          and dms_count("EsignSigned") == signed0 + 1 and r2.get("signedDocumentId") == r.get("signedDocumentId"),
          f"{st} {outcomes(r2)}")
    STUB.set("accept")
    st, b = request(d["exec"], d["execDoc"])
    check("[5] a new request on a signed document is 409 ESIGN_ALREADY_SIGNED",
          st == 409 and "ESIGN_ALREADY_SIGNED" in msg(b), f"{st} {msg(b)[:200]}")
    st_c2, copy2 = H.call(STACK.url("gateway"), "GET", f"/decision/api/documents/{sc.get('documentId')}", actor=MAKER,
                          raw=True)
    check("[5] byte-identical: the generated document, the signing copy, the execution row and its signatories",
          gen_state(d["gen"]) == gen_before and copy2 == copy and exec_state(d["exec"]) == exec_before
          and view(ref).get("sourceDocumentId") == v.get("sourceDocumentId") and view(ref).get("sourceSha256") == pin
          and view(ref).get("signedDocumentId") != v.get("sourceDocumentId"), "")

    # ---------------------------------------------------------------- 6
    print("\n== 6. Answer refusals ==")
    ev0 = dms_count("EsignEvidence")
    _, ref6, st, r = completes("idrun", None, "6 idrun")
    ev_after_send = ev0 + 1   # the send answer of this request was stored
    check("[6] idrun: ANSWER_REFUSED before storing (EsignEvidence count unchanged by the refresh), status unchanged",
          st == 200 and r.get("status") == "ACCEPTED" and outcomes(r)[-1] == "ANSWER_REFUSED"
          and dms_count("EsignEvidence") == ev_after_send, f"{st} {outcomes(r)} {dms_count('EsignEvidence')}")
    blob = json.dumps([view(ref6), audit_events(ref6), r])
    logs = ""
    for f in os.listdir(STACK.log_dir):
        logs += open(os.path.join(STACK.log_dir, f), errors="replace").read()
    check("[6] the planted digits appear in no answer, step, audit detail or log line",
          S.IDRUN not in blob and S.IDRUN not in logs and S.IDRUN.replace(" ", "") not in blob, "")
    evx = dms_count("EsignEvidence")
    _, ref6x, st, r = completes("idrun_escaped", None, "6 idrun escaped")
    check("[6] the run in another script's digits, JSON-escaped: ANSWER_REFUSED before storing",
          st == 200 and r.get("status") == "ACCEPTED" and outcomes(r)[-1] == "ANSWER_REFUSED"
          and dms_count("EsignEvidence") == evx + 1, f"{st} {outcomes(r)}")
    for mode, want, label in (("unknown_key", "ANSWER_INVALID", "an unknown key"),
                              ("wrong_request_ref", "ANSWER_INVALID", "another request"),
                              ("envelope_ref_differs", "ANSWER_INVALID", "another envelope"),
                              ("contract_differs", "ANSWER_INVALID", "another contract"),
                              ("over_cap", "ANSWER_OVER_CAP", "an answer over the cap"),
                              ("eicar_answer", "ANSWER_QUARANTINED", "a malware test string"),
                              ("redirect", "ANSWER_REDIRECT", "a redirect")):
        evb = dms_count("EsignEvidence")
        _, ref_, st, r = completes(mode, want, f"6 {mode}")
        kept = dms_count("EsignEvidence") - evb - 1    # beyond the send answer
        ok_kept = {"ANSWER_INVALID": kept == 1, "ANSWER_QUARANTINED": kept == 1, "ANSWER_OVER_CAP": kept == 0,
                   "ANSWER_REDIRECT": kept == 0}[want]
        check(f"[6] {label}: {want}, the request still ACCEPTED, nothing landed", st == 200
              and r.get("status") == "ACCEPTED" and outcomes(r)[-1] == want and r.get("signedDocumentId") is None
              and ok_kept, f"{st} {outcomes(r)} kept={kept}")
    check("[6] the redirect target was never hit", STUB.counts().get("redirect_target", 0) == 0, str(STUB.counts()))
    _, ref_q, st, r = completes("eicar_artefact", None, "6 quarantine")
    arts = STUB.counts().get("artefact", 0)
    check("[6] eicar_artefact: ARTEFACT_QUARANTINED, nothing completes",
          st == 200 and r.get("status") == "ARTEFACT_QUARANTINED" and r.get("signedDocumentId") is None,
          f"{st} {r.get('status')} {outcomes(r)}")
    STUB.set("complete")
    st, r = refresh(ref_q)
    STUB.set("accept")
    check("[6] a second refresh (the provider answering COMPLETED) downloads nothing new and stays "
          "ARTEFACT_QUARANTINED, audited once",
          st == 200 and r.get("status") == "ARTEFACT_QUARANTINED" and STUB.counts().get("artefact", 0) == arts
          and len(audit_events(ref_q, "ESIGN_ARTEFACT_QUARANTINED")) == 1, f"{st} {r.get('status')}")
    for mode, reason, label, why in (("doc_sha_differs", "ESIGN_DOCUMENT_HASH_MISMATCH", "another document hash", None),
                                     ("signer_name_differs", "ESIGN_SIGNER_MISMATCH", "another signer name", None),
                                     ("signer_extra", "ESIGN_SIGNER_MISMATCH", "an extra signer", None),
                                     ("side_swap", "ESIGN_SIGNER_MISMATCH", "the sides swapped", "side differs"),
                                     ("method_differs", "ESIGN_SIGNER_MISMATCH", "another signing method",
                                      "method differs")):
        _, ref_, st, r = completes(mode, None, f"6 {mode}")
        check(f"[6] {label}: FROZEN {reason}{' (' + why + ')' if why else ''}, nothing landed", st == 200
              and r.get("status") == "FROZEN" and reason in str(r.get("statusReason"))
              and (not why or why in str(r.get("statusReason"))) and r.get("signedDocumentId") is None,
              f"{st} {r.get('status')} {str(r.get('statusReason'))[:160]}")
    sg0 = dms_count("EsignSigned")
    _, ref_, st, r = completes("artefact_sha_differs", None, "6 artefact")
    check("[6] artefact_sha_differs: the step is recorded, nothing lands (no EsignSigned stored)",
          st == 200 and r.get("status") == "ACCEPTED" and "ARTEFACT_HASH_MISMATCH" in outcomes(r)
          and r.get("signedDocumentId") is None and dms_count("EsignSigned") == sg0, f"{st} {outcomes(r)}")
    for mode, label, note in (("artefact_over_cap", "an artefact over maxArtefactBytes", "longer than"),
                              ("artefact_not_pdf", "an artefact that is not a PDF", "not a PDF")):
        sg0 = dms_count("EsignSigned")
        _, ref_, st, r = completes(mode, None, f"6 {mode}")
        art = ([x for x in (r or {}).get("steps") or [] if x.get("kind") == "ARTEFACT"] or [{}])[-1]
        check(f"[6] {label}: ARTEFACT_UNUSABLE ('{note}'), still ACCEPTED, no EsignSigned stored",
              st == 200 and r.get("status") == "ACCEPTED" and art.get("outcome") == "ARTEFACT_UNUSABLE"
              and note in str(art.get("note")) and r.get("signedDocumentId") is None
              and dms_count("EsignSigned") == sg0, f"{st} {outcomes(r)} {art.get('note')}")
    # the egress check runs again between the status GET and the artefact GET
    must(*master("LLM_EGRESS_ALLOWLIST", "localhost", {"host": "localhost", "channels": ["BROKER", "ESIGN"],
                                                       "purpose": "e2e: localhost approved for ESIGN for one refresh"}),
         "ESIGN allowlist for localhost again")
    STACK.invalidate_llm()
    dE = document()
    st, v = request(dE["exec"], dE["execDoc"], code="LOCALNAME")
    refE = (v or {}).get("requestRef")
    check("[6 egress] a request through the LOCALNAME provider is ACCEPTED", st == 200 and v.get("status") == "ACCEPTED",
          f"{st} {msg(v)[:200]}")

    def drop_esign():
        master("LLM_EGRESS_ALLOWLIST", "localhost", {"host": "localhost", "channels": ["BROKER"],
                                                     "purpose": "e2e: ESIGN taken off localhost mid-refresh"})
        STACK.invalidate_llm()
    arts, sg0 = STUB.counts().get("artefact", 0), dms_count("EsignSigned")
    STUB.status_hook = drop_esign
    STUB.set("complete")
    st, b = refresh(refE)
    STUB.set("accept")
    STUB.status_hook = None
    check("[6 egress] the host leaving the channel during the status GET stops the artefact GET: 409 "
          "ESIGN_PROVIDER_EGRESS_REFUSED, no artefact fetched or stored, still ACCEPTED",
          st == 409 and "ESIGN_PROVIDER_EGRESS_REFUSED" in msg(b) and STUB.counts().get("artefact", 0) == arts
          and dms_count("EsignSigned") == sg0 and view(refE).get("status") == "ACCEPTED",
          f"{st} {msg(b)[:200]} {view(refE).get('status')}")
    g("POST", f"{BASE}/requests/{refE}/cancel", {"reason": "e2e: the egress probe is done with"}, actor=MAKER)
    # an answer whose body stalls after its headers is bounded by the exchange deadline
    _, refS, _, _ = completes("accept", None, "6 body stall")
    evS = dms_count("EsignEvidence")
    STUB.set("body_stall")
    t0 = time.time()
    st, r = refresh(refS)
    took = time.time() - t0
    STUB.set("accept")
    last = ((r or {}).get("steps") or [{}])[-1]
    check("[6] a status answer that stalls after its headers: answered within 12 s, REFRESH_FAILED "
          "ESIGN_PROVIDER_UNREACHABLE, still ACCEPTED, no evidence stored",
          st == 200 and took < 12 and last.get("outcome") == "REFRESH_FAILED"
          and str(last.get("note") or "").startswith("ESIGN_PROVIDER_UNREACHABLE") and r.get("status") == "ACCEPTED"
          and dms_count("EsignEvidence") == evS, f"{st} {took:.1f}s {last} {r.get('status')}")
    _, ref9, st, r = completes("complete", None, "6 redelivery")
    sc0 = dms_count("EsignSigned")
    STUB.set("redeliver_differs")
    st, r2 = refresh(ref9)
    STUB.set("accept")
    check("[6] redeliver_differs after COMPLETED: still COMPLETED, redeliveryDiffers, no second artefact",
          st == 200 and r2.get("redeliveryDiffers") is True and r2.get("status") == "COMPLETED"
          and r2.get("signedDocumentId") == r.get("signedDocumentId") and dms_count("EsignSigned") == sc0
          and len(audit_events(ref9, "ESIGN_REDELIVERY_DIFFERS")) == 1, f"{st} {outcomes(r2)}")

    # ---------------------------------------------------------------- 7
    print("\n== 7. Failures ==")
    d7 = document()
    envs_before = len(STUB.envelopes)
    st, v = sent(d7, "slow")
    ref7 = (v or {}).get("requestRef")
    check("[7] slow: SEND_FAILED", st == 200 and v.get("status") == "SEND_FAILED", f"{st} {msg(v)[:300]}")
    st, v2 = g("POST", f"{BASE}/requests/{ref7}/resend", actor=MAKER)
    keys = [h["idempotencyKey"] for h in STUB.hits() if h["kind"] == "send"][-2:]
    check("[7] the re-send carries the SAME Idempotency-Key and returns the same envelope",
          st == 200 and v2.get("status") == "ACCEPTED" and keys == [ref7, ref7]
          and len(STUB.envelopes) == envs_before + 1 and v2.get("attempts") == 2, f"{st} {msg(v2)[:200]} {keys}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy(maxAttempts=1)), "policy maxAttempts 1")
    d7b = document()
    st, v = sent(d7b, "slow")
    sends = stub_calls()
    st2, b = g("POST", f"{BASE}/requests/{v.get('requestRef')}/resend", actor=MAKER)
    check("[7] maxAttempts reached: FAILED; a re-send of a FAILED request is 409 and sends nothing",
          st == 200 and v.get("status") == "FAILED" and st2 == 409 and stub_calls() == sends,
          f"{st} {v.get('status')} {st2} {msg(b)[:200]}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy()), "policy restored")
    d7c = document()
    st, v = sent(d7c, "reject4xx")
    check("[7] reject4xx: REJECTED, terminal", st == 200 and v.get("status") == "REJECTED" and v.get("open") is False,
          f"{st} {msg(v)[:300]}")
    st, b = g("POST", f"{BASE}/requests/{v.get('requestRef')}/resend", actor=MAKER)
    check("[7] a REJECTED request is never re-sent (409)", st == 409, f"{st} {msg(b)[:200]}")
    st, v = request(d7c["exec"], d7c["execDoc"])
    check("[7] a new request on the same document is then allowed", st == 200 and v.get("status") == "ACCEPTED",
          f"{st} {msg(v)[:200]}")
    d7d = document()
    st, v = sent(d7d, "send_redirect")
    check("[7] a redirected send is not followed and is SEND_FAILED",
          st == 200 and v.get("status") == "SEND_FAILED" and STUB.counts().get("redirect_target", 0) == 0,
          f"{st} {msg(v)[:200]}")
    for mode in ("declined", "expired"):
        dx, refx, st, r = completes(mode, None, f"7 {mode}")
        check(f"[7] {mode}: {mode.upper()}, terminal", st == 200 and r.get("status") == mode.upper()
              and r.get("open") is False, f"{st} {r.get('status')}")

    # ---------------------------------------------------------------- 8
    print("\n== 8. Withdrawn source ==")
    dC = document()
    st, v = sent(dC)
    refC = v.get("requestRef")
    STUB.set("complete")
    genC = gen_state(dC["gen"])
    st, b = g("POST", f"/decision/api/docs/{dC['gen']}/withdraw", {"reason": "e2e: withdrawn while out for signature"},
              actor="compliance.officer")
    if WITHDRAW_GUARD_BUILT:
        check("[8] (item 15 built) the withdraw is 409 ESIGN_REQUEST_OPEN naming the request; the document unchanged",
              st == 409 and "ESIGN_REQUEST_OPEN" in msg(b) and re.search(rf"request {re.escape(str(refC))}\b", msg(b))
              and gen_state(dC["gen"]) == genC,
              f"{st} {msg(b)[:200]}")
        must(*g("POST", f"{BASE}/requests/{refC}/cancel", {"reason": "e2e: re-papering the agreement"}, actor=MAKER),
             "cancel C")
        st, b = g("POST", f"/decision/api/docs/{dC['gen']}/withdraw", {"reason": "e2e: withdrawn after the cancel"},
                  actor="compliance.officer")
        check("[8] after the cancel the withdraw succeeds", st == 200 and (b or {}).get("status") == "WITHDRAWN",
              f"{st} {msg(b)[:200]}")
        calls = stub_calls()
        st, r = refresh(refC)
        check("[8] a refresh of the cancelled request is 409, the stub's call count unchanged",
              st == 409 and stub_calls() == calls, f"{st} {msg(r)[:200]}")
    else:
        arts = STUB.counts().get("artefact", 0)
        check("[8] (Tier 1) the withdraw succeeds", st == 200, f"{st} {msg(b)[:200]}")
        st, r = refresh(refC)
        check("[8] (Tier 1) the refresh ends SOURCE_WITHDRAWN, no artefact downloaded",
              st == 200 and r.get("status") == "SOURCE_WITHDRAWN" and r.get("signedDocumentId") is None
              and STUB.counts().get("artefact", 0) == arts, f"{st} {r.get('status')}")
    STUB.set("accept")

    # ---------------------------------------------------------------- 13 (Tier 2)
    print("\n== 13. Cancel and the sweep (Tier 2) ==")
    d13 = document()
    st, v = sent(d13)
    ref13 = v.get("requestRef")
    st, b = g("POST", f"{BASE}/requests/{ref13}/cancel", {}, actor=MAKER)
    check("[13] cancel without a reason is 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = g("POST", f"{BASE}/requests/{ref13}/cancel", {"reason": "e2e: the borrower asked to re-paper"},
              actor="rm.user")
    check("[13] cancel by a person without the action is 403", st == 403, f"{st} {msg(b)[:200]}")
    cancels = STUB.counts().get("cancel", 0)
    st, b = g("POST", f"{BASE}/requests/{ref13}/cancel", {"reason": "e2e: per the call ref " + S.IDRUN}, actor=MAKER)
    blob = json.dumps([b, view(ref13), audit_events(ref13)])
    check("[13] a cancel reason carrying a 12-digit run is 400; still open, the provider not called, the run nowhere",
          st == 400 and view(ref13).get("open") is True and STUB.counts().get("cancel", 0) == cancels
          and S.IDRUN not in blob and S.IDRUN.replace(" ", "") not in blob, f"{st} {msg(b)[:200]}")
    STUB.set("delay")
    out = []
    t = threading.Thread(target=lambda: out.append(refresh(ref13)))
    t.start()
    time.sleep(1.0)
    st, c = g("POST", f"{BASE}/requests/{ref13}/cancel", {"reason": "e2e: the borrower asked to re-paper"}, actor=MAKER)
    t.join()
    STUB.set("accept")
    rr = out[0][1] if out else {}
    check("[13] CANCELLED, the provider told (its cancel called exactly once)", st == 200
          and c.get("status") == "CANCELLED" and c.get("open") is False and "PROVIDER_TOLD" in outcomes(c)
          and STUB.counts().get("cancel", 0) == cancels + 1, f"{st} {msg(c)[:200]}")
    check("[13] an answer arriving after the cancel is ANSWER_NOT_APPLIED; nothing landed",
          "ANSWER_NOT_APPLIED" in outcomes(view(ref13)) and view(ref13).get("status") == "CANCELLED"
          and view(ref13).get("signedDocumentId") is None, f"{outcomes(view(ref13))} {msg(rr)[:120]}")
    st, v = request(d13["exec"], d13["execDoc"])
    check("[13] the cancel freed the open slot: a new request is ACCEPTED", st == 200 and v.get("status") == "ACCEPTED",
          f"{st} {msg(v)[:200]}")
    ref13b = v.get("requestRef")
    # the cancel's own answer decides its outcome; a cancel the provider was not told of may be told again
    dR = document()
    st, v = sent(dR)
    refR = v.get("requestRef")
    first = None
    for mode, want, http_ in (("cancel_refused", "PROVIDER_REFUSED", 409), ("cancel_error", "PROVIDER_NOT_TOLD", 500),
                              ("cancel_replay", "ANSWER_INVALID", 200), ("accept", "PROVIDER_TOLD", 200)):
        n0 = STUB.counts().get("cancel", 0)
        STUB.set(mode)
        st, c = g("POST", f"{BASE}/requests/{refR}/cancel", {"reason": "e2e: cancel told under " + mode}, actor=MAKER)
        STUB.set("accept")
        last = ([x for x in (c or {}).get("steps") or [] if x.get("kind") == "CANCEL"] or [{}])[-1]
        first = first or (c.get("cancelReason"), c.get("cancelledBy"))
        check(f"[13 cancel] {mode}: CANCELLED, the last CANCEL step {want} with HTTP {http_}, the provider called once, "
              f"the first cancel's reason and person kept",
              st == 200 and c.get("status") == "CANCELLED" and last.get("outcome") == want
              and last.get("httpStatus") == http_ and STUB.counts().get("cancel", 0) == n0 + 1
              and (c.get("cancelReason"), c.get("cancelledBy")) == first, f"{st} {last} {msg(c)[:160]}")
    n0 = STUB.counts().get("cancel", 0)
    st, b = g("POST", f"{BASE}/requests/{refR}/cancel", {"reason": "e2e: a fifth cancel, after the provider was told"},
              actor=MAKER)
    check("[13 cancel] once the provider was told, another cancel is 409 ESIGN_NOT_CANCELLABLE, the provider not called",
          st == 409 and "ESIGN_NOT_CANCELLABLE" in msg(b) and STUB.counts().get("cancel", 0) == n0, f"{st} {msg(b)[:200]}")
    retried = audit_events(refR, "ESIGN_CANCEL_RETRIED")
    rdump = [json.dumps(e.get("detail")) for e in retried]
    check("[13 cancel] each retry is audited ESIGN_CANCEL_RETRIED (HUMAN), the cancel itself once; each retry keeps "
          "the reason it was sent with, and none claims the provider was told",
          len(retried) == 3 and len(audit_events(refR, "ESIGN_CANCELLED")) == 1
          and all(e.get("actorType") == "HUMAN" for e in retried)
          and all(any(("e2e: cancel told under " + m) in d for d in rdump)
                  for m in ("cancel_error", "cancel_replay", "accept"))
          and not any("Told the provider again" in str(e.get("summary")) for e in retried),
          str([[e.get("summary"), e.get("detail")] for e in retried])[:400])
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor=SVC_DOTTED)
    check("[13] run-now by a principal DECLARED SERVICE under a dotted name is 403 naming a SERVICE principal",
          st == 403 and "a SERVICE principal" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor="system.decision-service")
    check("[13] run-now by a SERVICE principal is 403", st == 403, f"{st} {msg(b)[:200]}")
    STUB.set("complete")
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor=MAKER)
    STUB.set("accept")
    check("[13] the sweep's run-now refreshes an open request to COMPLETED",
          st == 200 and b.get("ran") is True and b.get("outcome") == "RAN"
          and ((b.get("result") or {}).get("refreshed") or 0) >= 1 and view(ref13b).get("status") == "COMPLETED",
          f"{st} {msg(b)[:200]} {view(ref13b).get('status')}")
    d13c = document()
    st, v = sent(d13c)
    ref13c = v.get("requestRef")
    check("[13 disabled] an open ACCEPTED request exists for the sweep", st == 200 and v.get("status") == "ACCEPTED",
          f"{st} {msg(v)[:200]}")
    steps13c = len(outcomes(view(ref13c)))
    must(*master("ESIGN_POLICY", "DEFAULT", policy(enabled=False)), "policy disabled again")
    calls = stub_calls()
    STUB.set("complete")
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor=MAKER)
    STUB.set("accept")
    check("[13] with the policy disabled again the sweep refreshes nothing: the stub not called, the open request "
          "still ACCEPTED with no new step", st == 200 and stub_calls() == calls
          and (b.get("result") or {}).get("refreshed") == 0
          and "switched off" in str((b.get("result") or {}).get("skipped"))
          and view(ref13c).get("status") == "ACCEPTED" and len(outcomes(view(ref13c))) == steps13c,
          f"{st} {msg(b)[:200]} {view(ref13c).get('status')}")
    n0 = STUB.counts().get("cancel", 0)
    st, c = g("POST", f"{BASE}/requests/{ref13c}/cancel", {"reason": "e2e: cancelled while the lane is off"},
              actor=MAKER)
    last = ([x for x in (c or {}).get("steps") or [] if x.get("kind") == "CANCEL"] or [{}])[-1]
    check("[13 disabled] a cancel while the lane is off is CANCELLED locally; the provider is not called and the step "
          "names ESIGN_DISABLED", st == 200 and c.get("status") == "CANCELLED" and last.get("outcome") == "PROVIDER_NOT_TOLD"
          and "ESIGN_DISABLED" in str(last.get("note")) and STUB.counts().get("cancel", 0) == n0, f"{st} {last}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy()), "policy enabled for the in-flight checks")
    st, c = g("POST", f"{BASE}/requests/{ref13c}/cancel", {"reason": "e2e: told once the lane is back on"},
              actor=MAKER)
    last = ([x for x in (c or {}).get("steps") or [] if x.get("kind") == "CANCEL"] or [{}])[-1]
    check("[13 disabled] once the lane is back on, the cancel is told: PROVIDER_TOLD, the provider called once",
          st == 200 and last.get("outcome") == "PROVIDER_TOLD" and STUB.counts().get("cancel", 0) == n0 + 1,
          f"{st} {last}")

    # ---------------------------------------------------------------- 13b (review fixes)
    print("\n== 13b. A send in flight, and a re-send's signatory reads ==")
    dF = document()
    outF = []
    STUB.set("slow")
    tF = threading.Thread(target=lambda: outF.append(request(dF["exec"], dF["execDoc"])))
    tF.start()
    refF = None
    for _ in range(40):
        time.sleep(0.25)
        with sqlite3.connect(os.path.join(STACK.data_dir, "decision.db"), timeout=30) as db:
            row = db.execute("select request_ref, status from esign_requests where generated_document_id = ?",
                             (dF["gen"],)).fetchone()
        if row and row[0]:
            refF = row[0]
            break
    st, b = g("POST", f"{BASE}/requests/{refF}/cancel", {"reason": "e2e: cancel while the send is in flight"},
              actor=MAKER)
    tF.join()
    STUB.set("accept")
    check("[13b] a cancel while the send is in flight is 409 ESIGN_SEND_IN_PROGRESS; nothing cancelled",
          refF is not None and st == 409 and "ESIGN_SEND_IN_PROGRESS" in msg(b)
          and view(refF).get("status") == "SEND_FAILED", f"{refF} {st} {msg(b)[:200]} {view(refF).get('status') if refF else ''}")
    st, c = g("POST", f"{BASE}/requests/{refF}/cancel", {"reason": "e2e: cancel after the send was answered"},
              actor=MAKER)
    check("[13b] once the send is answered the cancel lands, and says the provider was not told of an envelope "
          "it may hold (no envelope reference recorded)", st == 200 and c.get("status") == "CANCELLED"
          and "PROVIDER_NOT_TOLD" in outcomes(c), f"{st} {outcomes(c)}")
    dG = document()
    st, v = sent(dG, "slow")
    refG = v.get("requestRef")
    st_pk, pk = g("GET", f"/decision/api/execution/packages/{dG['exec']}", actor=GEN)
    sigs = [x for x in ((pk or {}).get("documents") or [{}])[0].get("signatories") or []]
    must(*g("POST", f"/decision/api/execution/packages/{dG['exec']}/documents/{dG['execDoc']}/signatories/"
            f"{sigs[0]['id']}/sign", actor=GEN), "wet-ink signature recorded")
    calls = stub_calls()
    att = view(refG).get("attempts")
    st, b = g("POST", f"{BASE}/requests/{refG}/resend", actor=MAKER)
    check("[13b] a re-send after a pinned signatory signed elsewhere is 409 ESIGN_SIGNATORY_ALREADY_SIGNED, nothing "
          "sent, no attempt used, ESIGN_RESEND_REFUSED audited",
          v.get("status") == "SEND_FAILED" and st == 409 and "ESIGN_SIGNATORY_ALREADY_SIGNED" in msg(b)
          and stub_calls() == calls and view(refG).get("attempts") == att
          and len(audit_events(refG, "ESIGN_RESEND_REFUSED")) == 1, f"{v.get('status')} {st} {msg(b)[:200]}")

    # ---------------------------------------------------------------- 9
    print("\n== 9. Nothing of record moves ==")
    check("[9] the deal's figures of record are byte-identical before the first send and after the last section",
          H.figures_of_record(STACK, APP["ref"]) == snap_fig, "")
    check("[9] the deal's state of record (status, decisions, covenants, roles, pending masters) is byte-identical",
          H.state_of_record(STACK, APP["ref"]) == snap_state, "")
    st, pk = g("GET", f"/decision/api/execution/packages/{d0['exec']}", actor=GEN)
    envs = [x.get("document", {}).get("esignEnvelopeId") for x in (pk or {}).get("documents") or []]
    check("[9] the facade's esign_envelope_id is untouched (never set by the adapter)", st == 200 and envs == [None],
          str(envs))

    # ---------------------------------------------------------------- 10
    print("\n== 10. The trail ==")
    ev = audit_events(ref)
    kinds = {e.get("eventType"): e.get("actorType") for e in ev}
    check("[10] ESIGN_REQUESTED is HUMAN; ESIGN_SENT and ESIGN_COMPLETED are SYSTEM",
          kinds.get("ESIGN_REQUESTED") == "HUMAN" and kinds.get("ESIGN_SENT") == "SYSTEM"
          and kinds.get("ESIGN_COMPLETED") == "SYSTEM", str(kinds))
    eg = audit_by_type("ESIGN_EGRESS_REFUSED")
    check("[10] ESIGN_EGRESS_REFUSED is SYSTEM", eg and all(e.get("actorType") == "SYSTEM" for e in eg), str(len(eg)))
    every = []
    for t_ in ("ESIGN_REQUESTED", "ESIGN_SENT", "ESIGN_COMPLETED", "ESIGN_REFUSED", "ESIGN_EGRESS_REFUSED",
               "ESIGN_SEND_FAILED", "ESIGN_REJECTED", "ESIGN_FROZEN", "ESIGN_CANCELLED", "ESIGN_ANSWER_REFUSED",
               "ESIGN_ARTEFACT_QUARANTINED", "ESIGN_REDELIVERY_DIFFERS", "ESIGN_DECLINED", "ESIGN_EXPIRED",
               "ESIGN_RESENT", "ESIGN_RESEND_REFUSED", "ESIGN_SOURCE_WITHDRAWN", "ESIGN_CANCEL_RETRIED"):
        every += audit_by_type(t_)
    details = json.dumps([[e.get("summary"), e.get("subjectRef"), e.get("detail")] for e in every])
    check("[10] no e-sign audit summary, subject or detail holds a signer name, an answer body or a run of 12 or more "
          "digits",
          every and not any(n in details for n in SIGNER_NAMES) and '"contract"' not in details
          and not re.search(r"(?<!\d)(?:\d[ -]?){11,}\d(?!\d)", details), details[:300])




if __name__ == "__main__":
    main()
