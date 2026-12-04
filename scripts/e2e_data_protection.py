#!/usr/bin/env python3
"""
G3 — data protection (Digital Personal Data Protection Act 2023): governed purposes, consents, retention rules and
legal holds; a retention sweep that is a dry run until a second person approves it; the data-subject request register
with a read-only export across the services and an erasure that is refused, with the reason, under a retention
obligation; PII masking in lists governed by a master. Nothing here changes a figure of record, and no audit trail is
ever touched.

Runs through the gateway (default http://localhost:8080; HELIX_GATEWAY overrides it, which is how it is verified on a
private stack). It changes the shared stack only where it must and puts it back: its sweeps are SCOPED to its own
counterparties, and the one retention rule it shortens (DOCUMENT_TRANSLATIONS, to 0 days, so its own withdrawn deal's
translation is due today) is restored to its shipped 365 days through maker-checker before it exits.

Sections:
  1. the governed masters: PROCESSING_PURPOSE / CONSENT_RECORD / RETENTION_RULE / LEGAL_HOLD / PII_MASKING_POLICY are
     validated (400 naming the record), maker-checker (the maker cannot approve), a consent names an ACTIVE purpose and
     its evidence, a withdrawal is a new version (GIVEN -> WITHDRAWN), a rule cannot act before its own obligation ends
  2. masking: the effective PII_MASKING_POLICY per reader (an RM sees identifiers masked, a DPO in full)
  3. sweep gates: X-Actor required (400), an RM refused (403), an AI agent holding the DPO role refused (403, person
     only), the requester cannot approve (403), a sweep as of a future date is a forecast and cannot execute (409)
  4. the dry run: per service and category, what is due, not yet due, not eligible (the relationship is live) and
     blocked by a legal hold; NOTHING changes until approval
  5. legal hold: a hold blocks the preview; a hold placed AFTER the preview blocks the approved execution (refused with
     the reason); released, the next approved sweep anonymises the due rows (append-only act log; re-approval 409)
  6. the executor endpoint is the hub's alone: a person, or another service principal, is refused 403
  7. data-subject ACCESS: registered with a due date and a named handler, exported read-only across the services
     (counterparty identifiers, beneficial owners decrypted, the deal's documents, the consents on record), completed by
     the handler only
  8. ERASURE: a live relationship is refused (purpose still served) and cannot be recorded FULFILLED (409); a closed
     one inside its KYC retention obligation is refused per row with the obligation's basis and end date, the erasable
     rows are proposed by the handler and executed only on a second person's approval
  9. safety contract: the rating, PD, capital and pricing of a rated deal, the live counterparty and every audit event
     recorded before are unchanged after every sweep and erasure
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402  (periods() fixture only — no stack is booted here)

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080").rstrip("/")
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
TODAY = datetime.date.today()
PRIV = "/counterparty/api/privacy"


def call(method, path, body=None, actor="dpo.officer"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        print(f"== e2e_data_protection: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def dumps(o, n=300):
    return json.dumps(o, default=str)[:n]


def master(mtype, key, payload, maker="config.admin", checker="config.checker", approve=True):
    st, rec = call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                   actor=maker)
    if st != 200 or not approve:
        return st, rec
    st2, rec2 = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker)
    return st2, rec2


def seed_actor(key, display, roles, kind=None):
    payload = {"displayName": display, "roles": roles}
    if kind:
        payload["principalKind"] = kind
    st, rec = master("ACTOR_ROLE", key, payload)
    must(st, rec, f"seed ACTOR_ROLE {key}")
    for svc in ("counterparty", "origination", "config"):
        call("POST", f"/{svc}/api/governance/rbac/cache/invalidate", actor="config.admin")


def upload(ref, filename, text, actor="analyst.user"):
    b = "----g3" + uuid.uuid4().hex
    payload = text.encode("utf-8")
    body = (f'--{b}\r\nContent-Disposition: form-data; name="declaredType"\r\n\r\nOTHER\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: text/plain\r\n\r\n").encode() + payload + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"{GW}/origination/api/applications/{ref}/documents/upload", data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={b}")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def make_cp(tag, pan, live=True):
    body = {"legalName": f"Privacy {tag} {SUF} Pvt Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"PV{tag}{SUF}",
            "pan": pan, "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
            "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False, "rmId": "rm.user"}
    return must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"create counterparty {tag}")


def make_app(cp, amount=40_000_000):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": amount, "secured": True}, actor="rm.user")
    return must(st, app, f"create application for {cp['reference']}")


def rate(ref):
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"), "spread")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
    call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")


def figures(ref):
    _, rs = call("GET", f"/risk/api/risk/{ref}")
    rs = rs or {}
    rating, pricing, capital = rs.get("rating") or {}, rs.get("pricing") or {}, rs.get("capital") or {}
    return json.dumps({"rating": {k: rating.get(k) for k in ("finalGrade", "pd", "lgd", "ead", "confirmed")},
                       "pricing": {k: pricing.get(k) for k in ("recommendedRate", "raroc", "expectedLoss")},
                       "capital": {k: capital.get(k) for k in ("rwa", "capitalRequired")}}, sort_keys=True)


def audit_ids(stype, sid, svc="counterparty"):
    _, evs = call("GET", f"/{svc}/api/audit/subject?type={stype}&id={sid}", actor=None)
    return {e.get("id") for e in (evs or []) if isinstance(e, dict)}


def cats(sweep, svc):
    for s in ((sweep or {}).get("plan") or {}).get("services") or []:
        if s.get("service") == svc:
            return {c.get("dataCategory"): c for c in s.get("categories") or []}
    return {}


def sweep_req(scope, as_of=None, actor="dpo.officer", note="e2e G3 sweep"):
    body = {"subjectRef": scope, "note": note}
    if as_of:
        body["asOf"] = as_of
    return call("POST", f"{PRIV}/sweeps", body, actor=actor)


def translation_of(doc_id):
    _, rows = call("GET", f"/origination/api/doc-intel/documents/{doc_id}/translations", actor=None)
    return (rows or [{}])[0] if isinstance(rows, list) and rows else {}


def hold(key, scope_ref, active=True):
    return master("LEGAL_HOLD", key, {"scope": "SUBJECT", "subjectRef": scope_ref, "matter": "Suit No. 41 of 2026",
                                      "reason": "documents to be preserved for the court", "placedOn": TODAY.isoformat(),
                                      "active": active})


def main():
    print(f"== e2e_data_protection: G3 — purposes, consents, retention, legal hold, DSR, masking (gateway {GW}) ==")
    shipped = None
    try:
        shipped = run()
    finally:
        if shipped is not None:
            st, _ = master("RETENTION_RULE", "DOCUMENT_TRANSLATIONS", shipped)
            check("cleanup: DOCUMENT_TRANSLATIONS retention restored to its shipped rule (maker-checker)", st == 200, str(st))
    print(f"\n== e2e_data_protection: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


def run():
    print("\n-- 1. the governed masters --")
    _, purposes = call("GET", "/config/api/masters/PROCESSING_PURPOSE", actor=None)
    keys = {p.get("recordKey") for p in purposes or []}
    check("the shipped processing purposes are governed records (CREDIT_APPRAISAL, KYC_AML, ...), each illustrative",
          {"CREDIT_APPRAISAL", "KYC_AML"} <= keys and all((p.get("payload") or {}).get("illustrative") for p in purposes or []),
          str(sorted(keys)))
    st, b = master("PROCESSING_PURPOSE", "BAD_PURPOSE", {"label": "x", "dataCategories": [], "lawfulBasis": "WHIM"}, approve=False)
    check("a purpose with no data category and an unknown lawful basis is refused 400", st == 400, f"{st} {b}")
    cp_a = make_cp("A", f"ABCPA{SUF[-4:]}Z" if len(SUF) >= 4 else "ABCPA1234Z")
    cp_b = make_cp("B", f"ABCPB{SUF[-4:]}Z" if len(SUF) >= 4 else "ABCPB1234Z")
    consent = {"subjectRef": cp_a["reference"], "subjectName": "A. Promoter", "subjectType": "PROMOTER",
               "counterpartyRef": cp_a["reference"], "purpose": "CREDIT_APPRAISAL", "dataCategories": ["COUNTERPARTY_IDENTIFIERS"],
               "givenAt": (TODAY - datetime.timedelta(days=3)).isoformat(),
               "evidence": {"kind": "SIGNED_FORM", "reference": "consent form scan DMS-77"}, "noticeVersion": "N-2026-1"}
    key = f"CNS-{SUF}"
    st, b = master("CONSENT_RECORD", key, dict(consent, purpose="NOT_A_PURPOSE"), approve=False)
    check("a consent naming a purpose that is not an ACTIVE PROCESSING_PURPOSE is refused 400", st == 400 and "purpose" in dumps(b),
          f"{st} {b}")
    st, b = master("CONSENT_RECORD", key, dict(consent, withdrawnAt=(TODAY - datetime.timedelta(days=9)).isoformat()), approve=False)
    check("a withdrawal before the consent was given is refused 400", st == 400, f"{st} {b}")
    st, b = master("CONSENT_RECORD", key, {k: v for k, v in consent.items() if k != "evidence"}, approve=False)
    check("a consent without its evidence is refused 400", st == 400 and "evidence" in dumps(b), f"{st} {b}")
    st, pend = master("CONSENT_RECORD", key, consent, maker="dpo.officer", approve=False)
    check("a valid consent is captured for approval (PENDING)", st == 200 and (pend or {}).get("status") == "PENDING_APPROVAL",
          f"{st} {pend}")
    st, b = call("POST", f"/config/api/masters/records/{(pend or {}).get('id')}/approve", actor="dpo.officer")
    check("...the person who captured it cannot approve it (403)", st == 403, f"{st} {b}")
    must(*call("POST", f"/config/api/masters/records/{(pend or {}).get('id')}/approve", actor="dpo.checker"), "approve consent")
    _, cs = call("GET", f"{PRIV}/consents?subjectRef={cp_a['reference']}", actor=None)
    mine = [c for c in cs or [] if c.get("recordKey") == key]
    check("...the hub lists it GIVEN, with who captured and who approved it", mine and mine[0].get("status") == "GIVEN"
          and mine[0].get("capturedBy") == "dpo.officer" and mine[0].get("approvedBy") == "dpo.checker", dumps(mine))
    st, _ = master("CONSENT_RECORD", key, dict(consent, withdrawnAt=TODAY.isoformat()), maker="dpo.officer", checker="dpo.checker")
    _, cs = call("GET", f"{PRIV}/consents?subjectRef={cp_a['reference']}", actor=None)
    mine = [c for c in cs or [] if c.get("recordKey") == key]
    check("a withdrawal is a new version of the record: WITHDRAWN (version 2)", st == 200 and mine
          and mine[0].get("status") == "WITHDRAWN" and mine[0].get("version") == 2, dumps(mine))
    st, b = master("RETENTION_RULE", "COUNTERPARTY_IDENTIFIERS", {"dataCategory": "COUNTERPARTY_IDENTIFIERS", "retainForDays": 30,
                                                                   "clockStartsAt": "relationship ends", "action": "ANONYMISE",
                                                                   "obligation": {"basis": "PMLA s.12", "minimumRetentionDays": 1825}},
                   approve=False)
    check("a retention rule that would act before its own legal obligation ends is refused 400", st == 400
          and "obligation" in dumps(b), f"{st} {b}")
    st, b = master("LEGAL_HOLD", f"LH-BAD-{SUF}", {"scope": "SUBJECT", "subjectRef": cp_a["reference"], "reason": "x",
                                                   "placedOn": TODAY.isoformat()}, approve=False)
    check("a legal hold without its matter is refused 400", st == 400 and "matter" in dumps(b), f"{st} {b}")
    st, b = master("PII_MASKING_POLICY", "DEFAULT", {"identifiers": [{"kind": "PAN", "fields": ["pan"], "pattern": "([A-Z"}]},
                   approve=False)
    check("a masking policy whose pattern does not compile is refused 400", st == 400, f"{st} {b}")

    print("\n-- 2. PII masking in lists is governed per reader --")
    _, m_rm = call("GET", f"{PRIV}/masking?actor=rm.user", actor=None)
    _, m_dpo = call("GET", f"{PRIV}/masking?actor=dpo.officer", actor=None)
    kinds = {i.get("kind") for i in ((m_rm or {}).get("policy") or {}).get("identifiers") or []}
    check("the policy masks PAN and Aadhaar-like identifiers", {"PAN", "AADHAAR"} <= kinds, str(kinds))
    check("an RM (no need) sees identifiers masked; a data-protection officer sees them in full",
          (m_rm or {}).get("unmasked") is False and (m_dpo or {}).get("unmasked") is True, f"{dumps(m_rm, 120)} {dumps(m_dpo, 120)}")

    print("\n-- fixtures: a withdrawn deal with a document and its translation on a counterparty that is then closed --")
    seed_actor(f"dp.agent.{SUF}", "Privacy bot", ["DATA_PROTECTION_OFFICER", "AI_AGENT"])
    app_a = make_app(cp_a)
    must(*call("POST", f"/counterparty/api/counterparties/{cp_a['id']}/ubo", {
        "nodes": [{"key": "ROOT", "name": cp_a["legalName"], "type": "ROOT", "country": "IN", "confidence": 1.0},
                  {"key": "P1", "name": f"Asha Rao {SUF}", "type": "PERSON", "country": "IN", "confidence": 0.95}],
        "edges": [{"parent": "P1", "child": "ROOT", "ownershipPct": 0.7}]}, actor="compliance.officer"), "UBO")
    st, doc = upload(app_a["reference"], "kyc_note.txt", f"KYC note: promoter Asha Rao {SUF}, PAN {cp_a.get('pan')}, "
                     "resident at 14 Marine Lines, Mumbai.")
    doc = must(st, doc, "upload KYC note")
    st, tr = call("POST", f"/origination/api/doc-intel/documents/{doc['id']}/translations", {"targetLanguage": "hi"},
                  actor="analyst.user")
    tr = must(st, tr, "translate the note (the row holds the original text)")
    must(*call("PATCH", f"/origination/api/applications/{app_a['reference']}/status", {"status": "WITHDRAWN"}, actor="rm.user"),
         "withdraw the deal (RM of record)")
    must(*call("POST", f"/counterparty/api/counterparties/{cp_a['id']}/close", {"reason": "relationship exited"},
               actor="rm.user"), "close counterparty A")
    app_b = make_app(cp_b)
    rate(app_b["reference"])
    fig_before = figures(app_b["reference"])
    _, cpb_before = call("GET", f"/counterparty/api/counterparties/{cp_b['id']}", actor=None)
    audit_a_before = audit_ids("Counterparty", cp_a["reference"])
    _, rule = call("GET", "/config/api/masters/RETENTION_RULE/DOCUMENT_TRANSLATIONS", actor=None)
    shipped = (rule or {}).get("payload") or {}
    st, _ = master("RETENTION_RULE", "DOCUMENT_TRANSLATIONS", dict(shipped, retainForDays=0))
    check("for this run DOCUMENT_TRANSLATIONS is retained 0 days (maker-checker; restored at the end)", st == 200, str(st))

    print("\n-- 3. sweep gates --")
    st, b = sweep_req(cp_a["reference"], actor=None)
    check("a sweep with no X-Actor is 400", st == 400, f"{st} {b}")
    st, b = sweep_req(cp_a["reference"], actor="rm.user")
    check("an RM cannot request a retention sweep (403, data-protection-manage)", st == 403, f"{st} {b}")
    st, b = sweep_req(cp_a["reference"], actor=f"dp.agent.{SUF}")
    check("an AI agent holding the DPO role is refused (403: a person requests a sweep)", st == 403
          and "AI_AGENT" in dumps(b), f"{st} {b}")
    future = (TODAY + datetime.timedelta(days=400)).isoformat()
    st, fsw = sweep_req(cp_a["reference"], as_of=future)
    check("a sweep can be PREVIEWED as of a future date (a forecast)", st == 200 and (fsw or {}).get("status") == "PREVIEWED",
          f"{st} {dumps(fsw)}")
    st, b = call("POST", f"{PRIV}/sweeps/{(fsw or {}).get('id')}/approve", {"note": "go"}, actor="dpo.checker")
    check("...but a forecast cannot be executed (409 AS_OF_IN_FUTURE)", st == 409 and "AS_OF_IN_FUTURE" in dumps(b), f"{st} {b}")
    st, b = call("POST", f"{PRIV}/sweeps/{(fsw or {}).get('id')}/reject", {}, actor="dpo.checker")
    check("...rejecting needs a reason (400)", st == 400, f"{st} {b}")
    call("POST", f"{PRIV}/sweeps/{(fsw or {}).get('id')}/reject", {"note": "forecast only"}, actor="dpo.checker")

    print("\n-- 4. the dry run changes nothing --")
    st, sw1 = sweep_req(cp_a["reference"])
    o1 = cats(sw1, "origination-service")
    c1 = cats(sw1, "counterparty-service")
    check("PREVIEWED, a dry run scoped to counterparty A", st == 200 and sw1.get("status") == "PREVIEWED"
          and sw1.get("dryRun") is True and sw1.get("scope") == cp_a["reference"], f"{st} {dumps(sw1)}")
    check("...the withdrawn deal's translation is DUE (0 days, the application is WITHDRAWN)",
          (o1.get("DOCUMENT_TRANSLATIONS") or {}).get("dueRows", 0) >= 1 and str(tr["id"]) in
          (o1.get("DOCUMENT_TRANSLATIONS") or {}).get("dueIds", []), dumps(o1.get("DOCUMENT_TRANSLATIONS")))
    check("...the closed counterparty's identifiers and UBOs are NOT yet due (3,650 days)",
          (c1.get("COUNTERPARTY_IDENTIFIERS") or {}).get("notYetDue", 0) >= 1 and (c1.get("BENEFICIAL_OWNERS") or {}).get("notYetDue", 0) >= 1,
          dumps(c1))
    check("...the deal document is not yet due (2,920 days)", (o1.get("DEAL_DOCUMENTS") or {}).get("dueRows") == 0
          and (o1.get("DEAL_DOCUMENTS") or {}).get("notYetDue", 0) >= 1, dumps(o1.get("DEAL_DOCUMENTS")))
    check("...and nothing changed: the translation still holds its blocks", translation_of(doc["id"]).get("blocks"),
          dumps(translation_of(doc["id"])))
    st, b = call("POST", f"{PRIV}/sweeps/{sw1['id']}/approve", {"note": "mine"}, actor="dpo.officer")
    check("the requester cannot approve its execution (403, maker ≠ checker)", st == 403, f"{st} {b}")
    call("POST", f"{PRIV}/sweeps/{sw1['id']}/reject", {"note": "superseded by the hold test"}, actor="dpo.checker")

    print("\n-- 5. legal hold --")
    hk = f"LH-{SUF}"
    st, _ = hold(hk, cp_a["reference"])
    check("a SUBJECT legal hold on counterparty A is placed (maker-checker)", st == 200, str(st))
    st, sw2 = sweep_req(cp_a["reference"])
    o2 = cats(sw2, "origination-service")
    check("a hold blocks the preview: the translation is blockedByLegalHold, nothing due",
          (o2.get("DOCUMENT_TRANSLATIONS") or {}).get("blockedByLegalHold", 0) >= 1
          and (o2.get("DOCUMENT_TRANSLATIONS") or {}).get("dueRows") == 0, dumps(o2.get("DOCUMENT_TRANSLATIONS")))
    call("POST", f"{PRIV}/sweeps/{sw2['id']}/reject", {"note": "on hold"}, actor="dpo.checker")
    hold(hk, cp_a["reference"], active=False)
    st, sw3 = sweep_req(cp_a["reference"])
    check("released, the next preview has the translation due again",
          (cats(sw3, "origination-service").get("DOCUMENT_TRANSLATIONS") or {}).get("dueRows", 0) >= 1, dumps(sw3))
    hold(hk, cp_a["reference"], active=True)
    st, ex3 = call("POST", f"{PRIV}/sweeps/{sw3['id']}/approve", {"note": "approved"}, actor="dpo.checker")
    o3 = next((s for s in ((ex3 or {}).get("result") or {}).get("services") or [] if s.get("service") == "origination-service"), {})
    refused = [r for c in o3.get("categories") or [] for r in c.get("refusedRows") or []]
    check("a hold placed AFTER the preview blocks the approved execution: refused with the hold's reason",
          st == 200 and ex3.get("status") == "PARTIAL" and any("legal hold" in (r.get("reason") or "") for r in refused),
          f"{st} {dumps(ex3, 500)}")
    check("...the translation is intact", translation_of(doc["id"]).get("blocks"), dumps(translation_of(doc["id"])))
    hold(hk, cp_a["reference"], active=False)
    st, sw4 = sweep_req(cp_a["reference"])
    st, ex4 = call("POST", f"{PRIV}/sweeps/{sw4['id']}/approve", {"note": "retention period passed"}, actor="dpo.checker")
    o4 = next((s for s in ((ex4 or {}).get("result") or {}).get("services") or [] if s.get("service") == "origination-service"), {})
    check("released, the approved sweep anonymises the due translation (decided by the second person)",
          st == 200 and ex4.get("decidedBy") == "dpo.checker" and o4.get("applied", 0) >= 1, f"{st} {dumps(ex4, 500)}")
    after_tr = translation_of(doc["id"])
    check("...its content is replaced (no original text left), the row kept", after_tr.get("id") == tr["id"]
          and not after_tr.get("blocks"), dumps(after_tr))
    _, acts = call("GET", f"/origination/api/data-protection/actions?runRef={sw4['reference']}", actor=None)
    check("...the act is on the append-only log: APPLIED, ANONYMISE, by the hub on dpo.checker's approval",
          any(a.get("outcome") == "APPLIED" and a.get("action") == "ANONYMISE" and a.get("onBehalfOf") == "dpo.checker"
              and a.get("executedBy") == "system.counterparty-service" for a in acts or []), dumps(acts))
    st, b = call("POST", f"{PRIV}/sweeps/{sw4['id']}/approve", {"note": "again"}, actor="dpo.checker")
    check("...a decided sweep cannot be approved again (409)", st == 409, f"{st} {b}")
    _, cpa = call("GET", f"/counterparty/api/counterparties/{cp_a['id']}", actor=None)
    check("...the closed counterparty's PAN stays (not due; inside its KYC obligation)", (cpa or {}).get("pan") == cp_a.get("pan"),
          dumps(cpa, 200))

    print("\n-- 6. the executor endpoint is the hub's alone --")
    body = {"runRef": "RSW-2026-ZZZZZZ", "mode": "RETENTION", "onBehalfOf": "dpo.checker", "plan": []}
    st, b = call("POST", "/origination/api/data-protection/execute", body, actor="dpo.checker")
    check("a person calling the executor directly is refused 403", st == 403, f"{st} {b}")
    st, b = call("POST", "/origination/api/data-protection/execute", body, actor="system.risk-service")
    check("another service principal is refused 403", st == 403, f"{st} {b}")

    print("\n-- 7. data-subject ACCESS --")
    st, b = call("POST", f"{PRIV}/requests", {"requestType": "ACCESS", "subjectName": "Asha Rao",
                                               "identifiers": {"COUNTERPARTY_REF": cp_a["reference"]}}, actor="rm.user")
    check("an RM cannot register a data-subject request (403)", st == 403, f"{st} {b}")
    st, dsr = call("POST", f"{PRIV}/requests", {"requestType": "ACCESS", "subjectName": f"Asha Rao {SUF}",
                                                 "identifiers": {"COUNTERPARTY_REF": cp_a["reference"], "PAN": cp_a.get("pan")},
                                                 "channel": "EMAIL", "details": "copy of my data"}, actor="dpo.officer")
    dsr = must(st, dsr, "register ACCESS request")
    check("registered RECEIVED, due 30 days after receipt, handled by the registrant",
          dsr.get("status") == "RECEIVED" and dsr.get("dueOn") == (TODAY + datetime.timedelta(days=30)).isoformat()
          and dsr.get("handler") == "dpo.officer" and dsr.get("reference", "").startswith("DSR-"), dumps(dsr))
    st, ex = call("GET", f"{PRIV}/requests/{dsr['id']}/export", actor="dpo.officer")
    svc = {s.get("service"): s for s in (ex or {}).get("services") or []}
    cp_cats = {c.get("dataCategory"): c for c in (svc.get("counterparty-service") or {}).get("categories") or []}
    or_cats = {c.get("dataCategory"): c for c in (svc.get("origination-service") or {}).get("categories") or []}
    check("the export reads the counterparty's identifiers (PAN as held) across services",
          st == 200 and any(r.get("pan") == cp_a.get("pan") for r in (cp_cats.get("COUNTERPARTY_IDENTIFIERS") or {}).get("rows") or []),
          dumps(ex, 500))
    check("...the beneficial owner by name, decrypted (not the at-rest ciphertext)",
          any(r.get("name") == f"Asha Rao {SUF}" for r in (cp_cats.get("BENEFICIAL_OWNERS") or {}).get("rows") or []),
          dumps(cp_cats.get("BENEFICIAL_OWNERS")))
    check("...the deal's documents in origination, and the consents on record",
          (or_cats.get("DEAL_DOCUMENTS") or {}).get("count", 0) >= 1 and any(c.get("recordKey") == key for c in ex.get("consents") or []),
          dumps(or_cats, 300))
    _, d2 = call("GET", f"{PRIV}/requests/{dsr['id']}", actor=None)
    check("...the request is IN_PROGRESS and the export counted", d2.get("status") == "IN_PROGRESS" and d2.get("exportCount") == 1,
          dumps(d2))
    st, b = call("POST", f"{PRIV}/requests/{dsr['id']}/complete", {"outcome": "FULFILLED", "note": "export sent"}, actor="dpo.checker")
    check("only the handler completes it (403 for another DPO)", st == 403, f"{st} {b}")
    st, b = call("POST", f"{PRIV}/requests/{dsr['id']}/complete", {"outcome": "FULFILLED", "note": "export sent by secure mail"},
                 actor="dpo.officer")
    check("the handler completes it FULFILLED", st == 200 and b.get("status") == "COMPLETED" and b.get("outcome") == "FULFILLED",
          f"{st} {b}")

    print("\n-- 8. ERASURE --")
    st, er_b = call("POST", f"{PRIV}/requests", {"requestType": "ERASURE", "subjectName": "B promoter",
                                                  "identifiers": {"COUNTERPARTY_REF": cp_b["reference"]}}, actor="dpo.officer")
    er_b = must(st, er_b, "register ERASURE for the live counterparty")
    _, asm = call("GET", f"{PRIV}/requests/{er_b['id']}/erasure-assessment", actor=None)
    cprows = [r for s in (asm or {}).get("services") or [] if s.get("service") == "counterparty-service"
              for c in s.get("categories") or [] for r in c.get("rows") or []]
    check("a live relationship's data is refused erasure: the purpose is still served",
          cprows and all(r.get("verdict") == "REFUSED_PURPOSE_ACTIVE" for r in cprows), dumps(cprows))
    st, b = call("POST", f"{PRIV}/requests/{er_b['id']}/complete", {"outcome": "FULFILLED", "note": "done"}, actor="dpo.officer")
    check("...it cannot be recorded FULFILLED (409 ERASURE_REFUSED_IN_PART)", st == 409 and "ERASURE_REFUSED_IN_PART" in dumps(b),
          f"{st} {b}")
    st, b = call("POST", f"{PRIV}/requests/{er_b['id']}/complete",
                 {"outcome": "REFUSED", "note": "the relationship is live; data is needed for the facility"}, actor="dpo.officer")
    check("...it is recorded REFUSED with the reason", st == 200 and b.get("outcome") == "REFUSED", f"{st} {b}")
    st, er_a = call("POST", f"{PRIV}/requests", {"requestType": "ERASURE", "subjectName": f"Asha Rao {SUF}",
                                                  "identifiers": {"COUNTERPARTY_REF": cp_a["reference"]}}, actor="dpo.officer")
    er_a = must(st, er_a, "register ERASURE for the closed counterparty")
    _, asm = call("GET", f"{PRIV}/requests/{er_a['id']}/erasure-assessment", actor=None)
    rows = {(s.get("service"), c.get("dataCategory")): c.get("rows") or [] for s in (asm or {}).get("services") or []
            for c in s.get("categories") or []}
    ids_rows = rows.get(("counterparty-service", "COUNTERPARTY_IDENTIFIERS")) or []
    check("a closed relationship inside its KYC retention obligation is refused per row, naming the basis and the end date",
          ids_rows and all(r.get("verdict") == "REFUSED_OBLIGATION" and "Money-laundering" in (r.get("reason") or "")
                           and "until" in (r.get("reason") or "") for r in ids_rows), dumps(ids_rows))
    tr_rows = rows.get(("origination-service", "DOCUMENT_TRANSLATIONS")) or []
    check("...the machine translation (no obligation, the deal withdrawn) is ERASABLE",
          any(r.get("verdict") == "ERASABLE" for r in tr_rows), dumps(tr_rows))
    st, b = call("POST", f"{PRIV}/requests/{er_a['id']}/erasure", actor="dpo.checker")
    check("only the handler proposes the erasure (403)", st == 403, f"{st} {b}")
    st, prop = call("POST", f"{PRIV}/requests/{er_a['id']}/erasure", actor="dpo.officer")
    check("the handler proposes it: ERASURE_PROPOSED", st == 200 and prop.get("status") == "ERASURE_PROPOSED", f"{st} {prop}")
    st, b = call("POST", f"{PRIV}/requests/{er_a['id']}/erasure/approve", {"note": "x"}, actor="dpo.officer")
    check("...the proposer cannot approve it (403, maker ≠ checker)", st == 403, f"{st} {b}")
    st, done = call("POST", f"{PRIV}/requests/{er_a['id']}/erasure/approve", {"note": "checked the obligations"},
                    actor="dpo.checker")
    res = (done or {}).get("erasureResult") or {}
    check("a second person approves: the erasable rows are anonymised, nothing under the obligation is touched",
          st == 200 and res.get("applied", 0) >= 1 and res.get("refused") == 0 and done.get("erasureApprovedBy") == "dpo.checker",
          f"{st} {dumps(done, 500)}")
    _, cpa2 = call("GET", f"/counterparty/api/counterparties/{cp_a['id']}", actor=None)
    check("...the PAN under the obligation stays", (cpa2 or {}).get("pan") == cp_a.get("pan"), dumps(cpa2, 200))
    st, b = call("POST", f"{PRIV}/requests/{er_a['id']}/complete", {"outcome": "FULFILLED", "note": "done"}, actor="dpo.officer")
    check("...it cannot be recorded FULFILLED while rows are kept under the obligation (409)", st == 409, f"{st} {b}")
    st, b = call("POST", f"{PRIV}/requests/{er_a['id']}/complete", {"outcome": "PARTIALLY_FULFILLED",
                 "note": "translation erased; KYC identifiers kept under PMLA s.12 until the obligation ends"}, actor="dpo.officer")
    check("...recorded PARTIALLY_FULFILLED with the reason", st == 200 and b.get("outcome") == "PARTIALLY_FULFILLED", f"{st} {b}")
    ev = audit_ids("DataSubjectRequest", er_a["reference"])
    check("the request's acts are on the trail (registered, proposed, approved, executed, completed)", len(ev) >= 5, str(len(ev)))

    print("\n-- 9. safety contract --")
    check("the rated deal's rating, PD, capital and pricing are byte-identical", figures(app_b["reference"]) == fig_before,
          f"{fig_before} -> {figures(app_b['reference'])}")
    _, cpb_after = call("GET", f"/counterparty/api/counterparties/{cp_b['id']}", actor=None)
    check("the live counterparty is unchanged", {k: (cpb_before or {}).get(k) for k in ("pan", "legalName", "kycStatus", "lifecycleStatus")}
          == {k: (cpb_after or {}).get(k) for k in ("pan", "legalName", "kycStatus", "lifecycleStatus")}, dumps(cpb_after, 200))
    after_ids = audit_ids("Counterparty", cp_a["reference"])
    check("every audit event recorded before is still on the trail (append-only; never in scope)",
          audit_a_before and audit_a_before <= after_ids, f"{len(audit_a_before)} -> {len(after_ids)}")
    return shipped


if __name__ == "__main__":
    main()
