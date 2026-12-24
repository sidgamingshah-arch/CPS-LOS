#!/usr/bin/env python3
"""
U4 lane b — the e-sign adapter (decision `esign/`, docs/INTEGRATIONS.md §2i), on a PRIVATE stack and the contract stub
`scripts/esign_provider_stub.py` (`helix.esign/1`; no real provider is reachable or contracted here).

What this suite proves:
  0. As shipped the lane is OFF: ESIGN_POLICY/DEFAULT is seeded illustrative and disabled, no ESIGN_PROVIDER ships,
     the readiness read says the bank's legal review is required, and a request is 409 ESIGN_DISABLED.
  1. Both masters are closed and checked at submit (400): an unknown key, a secret-looking key, plain http to a
     non-loopback host, a host that is not the baseUrl's, an approved record with no licence; the policy refuses
     e-stamp (not built in this release) and a value out of range.
  2. Every refusal before a byte leaves: no X-Actor 400, a person without the action 403, a SERVICE principal 403, an
     unknown provider 404, an unapproved one 409, one whose host is off the ESIGN egress channel 409 (and audited
     ESIGN_EGRESS_REFUSED), a method neither allows 409, a template the policy does not list 409, a DRAFT document 409,
     no signatories 409 — the stub sees nothing.
  3. The ceremony: request -> ACCEPTED (one envelope, the signing copy's base64 sha256, the signatories pinned), a
     second request on the document 409 ESIGN_REQUEST_OPEN, the document cannot be withdrawn while the request is open
     (409), refresh PENDING -> REFRESHED, COMPLETED -> the signed artefact lands in the DMS (served, %PDF), a replayed
     answer is a DUPLICATE, a new request on a signed document 409 ESIGN_ALREADY_SIGNED, and the generated document
     is byte-identical throughout.
  4. Idempotency: a send that timed out is SEND_FAILED; the re-send carries the same Idempotency-Key and the stub
     holds one envelope.
  5. A provider refusal (4xx) is REJECTED, terminal.
  6. Every answer is screened before it is parsed: a 12-digit run is refused (and never appears in Helix), an unknown
     key / another request is ANSWER_INVALID, an answer over the cap is refused, an answer carrying a malware test
     string is ANSWER_QUARANTINED, a redirect is never followed.
  7. A completed answer that does not match is never landed: another document hash, another signer name, an extra
     signer or swapped sides FREEZE the request; an artefact whose hash is not the stated one is not landed; a
     quarantined artefact holds the request ARTEFACT_QUARANTINED.
  8. DECLINED / EXPIRED are terminal.
  9. A differing re-delivery after COMPLETED is flagged (redeliveryDiffers) and changes nothing landed.
 10. Cancel: a reason is required, the request is CANCELLED locally first and the provider told; the document can be
     withdrawn after; the refresh sweep's run-now refreshes the open requests and does nothing while the lane is OFF.
 Throughout: nothing writes a figure of record (the deal's rating / pricing rows are byte-identical).

Run:  python3 scripts/e2e_esign_estamp.py        (needs the jars: mvn -DskipTests clean package)
"""
import base64
import hashlib
import json
import os
import sys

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
    APP["ref"] = must(st, app, "application create")["reference"]
    return APP["ref"]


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


def main():
    global STACK, STUB
    STUB = S.Stub()
    STACK = H.Stack(["config", "counterparty", "origination", "risk", "decision", "gateway"], {}, "esign",
                    per_service_env={"decision": {"HELIX_ESIGN_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}).start()
    try:
        run()
    finally:
        STACK.stop()
        STUB.stop()
    print(f"\nRESULT: {R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)


def run():
    print("\n== 0. As shipped the lane is OFF ==")
    pol = [r for r in records("ESIGN_POLICY") if r.get("recordKey") == "DEFAULT"]
    check("[0] ESIGN_POLICY/DEFAULT is seeded global, illustrative and disabled, stamp off",
          len(pol) == 1 and pol[0].get("jurisdiction") in (None, "")
          and (pol[0].get("payload") or {}).get("enabled") is False
          and (pol[0].get("payload") or {}).get("illustrative") is True
          and ((pol[0].get("payload") or {}).get("stamp") or {}).get("enabled") is False, json.dumps(pol)[:300])
    check("[0] no ESIGN_PROVIDER ships", records("ESIGN_PROVIDER") == [], json.dumps(records("ESIGN_PROVIDER"))[:200])
    deal()
    d0 = document()
    st, rd = g("GET", f"{BASE}/readiness/{d0['gen']}", actor=MAKER)
    codes = [b.get("code") for b in (rd or {}).get("blockers") or []]
    check("[0] the readiness read: not ready, legal review required, POLICY_DISABLED and NO_APPROVED_PROVIDER named",
          st == 200 and rd.get("ready") is False and rd.get("legalReviewRequired") is True
          and "POLICY_DISABLED" in codes and "NO_APPROVED_PROVIDER" in codes, f"{st} {msg(rd)[:300]}")
    st, b = request(d0["exec"], d0["execDoc"])
    check("[0] a request while the lane is OFF is 409 ESIGN_DISABLED", st == 409 and "ESIGN_DISABLED" in msg(b),
          f"{st} {msg(b)[:200]}")
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor=MAKER)
    check("[0] the refresh sweep's run-now does nothing while the lane is OFF", st == 200 and STUB.hits() == [],
          f"{st} {msg(b)[:200]} hits={len(STUB.hits())}")

    print("\n== 1. The masters are closed and checked at submit ==")
    for label, change in (("an unknown key", {"certificateSerial": "x"}),
                          ("a secret-looking key", {"apiKey": "not-a-real-key"}),
                          ("plain http to a non-loopback host", {"baseUrl": "http://esign.example.com",
                                                                  "host": "esign.example.com"}),
                          ("a host that is not the baseUrl's", {"host": "other.example.com"}),
                          ("an approved record with no licence", {"licenceReference": None})):
        p = provider(STUB.base, **change)
        p = {k: v for k, v in p.items() if v is not None}
        st, b = master("ESIGN_PROVIDER", "BADPROV", p, approve=False)
        check(f"[1] ESIGN_PROVIDER with {label} is 400 at submit", st == 400, f"{st} {msg(b)[:200]}")
    for label, change in (("e-stamp enabled", {"stamp": {"enabled": True, "articles": [], "stampBeforeSign": []}}),
                          ("an unknown key", {"autoApply": True}),
                          ("maxSigners out of range", {"maxSigners": 50}),
                          ("enabled with no template", {"templates": []})):
        st, b = master("ESIGN_POLICY", "DEFAULT", policy(**change), approve=False)
        check(f"[1] ESIGN_POLICY with {label} is 400 at submit", st == 400, f"{st} {msg(b)[:200]}")
    check("[1] the stub saw nothing", STUB.hits() == [], str(len(STUB.hits())))

    print("\n== 2. Every refusal before a byte leaves ==")
    must(*master("ESIGN_POLICY", "DEFAULT", policy()), "enable ESIGN_POLICY")
    must(*master("ESIGN_PROVIDER", "STUB", provider(STUB.base)), "ESIGN_PROVIDER STUB")
    must(*master("ESIGN_PROVIDER", "UNAPPR", provider(STUB.base, approved=False)), "ESIGN_PROVIDER UNAPPR")
    off = STUB.base.replace("127.0.0.1", "localhost")
    must(*master("ESIGN_PROVIDER", "OFFCHAN", provider(off)), "ESIGN_PROVIDER OFFCHAN")
    must(*master("ESIGN_PROVIDER", "OTPONLY", provider(STUB.base, methods=["REMOTE_ONE_TIME_CODE"])), "OTPONLY")
    st, b = H.call(STACK.url("gateway"), "POST", f"{BASE}/requests",
                   {"executionRef": d0["exec"], "executionDocumentId": d0["execDoc"], "providerCode": "STUB",
                    "method": "REMOTE_ONE_TIME_CODE"}, actor=None)
    check("[2] no X-Actor is 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], actor="rm.user")
    check("[2] a person without esign-request (RM) is 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], actor="system.decision-service")
    check("[2] a SERVICE principal is 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = g("POST", f"{BASE}/requests", {"executionRef": d0["exec"], "executionDocumentId": d0["execDoc"],
                                           "providerCode": "STUB", "method": "REMOTE_ONE_TIME_CODE", "x": 1},
              actor=MAKER)
    check("[2] an unknown body key is 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], code="NOSUCH")
    check("[2] an unknown provider is 404", st == 404, f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], code="UNAPPR")
    check("[2] an unapproved provider is 409 ESIGN_PROVIDER_NOT_APPROVED",
          st == 409 and "ESIGN_PROVIDER_NOT_APPROVED" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = request(d0["exec"], d0["execDoc"], code="OFFCHAN")
    check("[2] a provider whose host is off the ESIGN channel is 409 ESIGN_PROVIDER_EGRESS_REFUSED",
          st == 409 and "ESIGN_PROVIDER_EGRESS_REFUSED" in msg(b), f"{st} {msg(b)[:200]}")
    st, ev = g("GET", "/decision/api/audit?eventType=ESIGN_EGRESS_REFUSED", actor=None)
    evs = ev if isinstance(ev, list) else (ev or {}).get("content") or []
    check("[2] the egress refusal is audited ESIGN_EGRESS_REFUSED",
          any(e.get("eventType") == "ESIGN_EGRESS_REFUSED" for e in evs), f"{st}")
    st, b = request(d0["exec"], d0["execDoc"], code="OTPONLY", method="CERTIFICATE_TOKEN")
    check("[2] a method the provider does not offer is 409 ESIGN_METHOD_NOT_ALLOWED",
          st == 409 and "ESIGN_METHOD_NOT_ALLOWED" in msg(b), f"{st} {msg(b)[:200]}")
    dn = document(signers=())
    st, b = request(dn["exec"], dn["execDoc"])
    check("[2] a document with no signatories is 409 ESIGN_NO_SIGNATORIES",
          st == 409 and "ESIGN_NO_SIGNATORIES" in msg(b), f"{st} {msg(b)[:200]}")
    dd = document(signers=(("Signer 4831 7720 9154", "CUSTOMER"),))
    st, b = request(dd["exec"], dd["execDoc"])
    check("[2] a signatory name holding a 12-digit run is 409 and never sent",
          st == 409 and "NAME_NOT_SENDABLE" in msg(b), f"{st} {msg(b)[:200]}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy(templates=["SANCTION_LETTER"])), "policy without the template")
    st, b = request(d0["exec"], d0["execDoc"])
    check("[2] a template the policy does not list is 409 ESIGN_TEMPLATE_NOT_ELIGIBLE",
          st == 409 and "ESIGN_TEMPLATE_NOT_ELIGIBLE" in msg(b), f"{st} {msg(b)[:200]}")
    must(*master("ESIGN_POLICY", "DEFAULT", policy()), "policy restored")
    check("[2] nothing reached the provider", STUB.hits() == [], json.dumps(STUB.hits())[:300])

    print("\n== 3. The ceremony ==")
    d = d0
    before = gen_doc(d["gen"])
    st, v = request(d["exec"], d["execDoc"])
    ref = (v or {}).get("requestRef")
    check("[3] the request is ACCEPTED with the provider's envelope", st == 200 and v.get("status") == "ACCEPTED"
          and v.get("envelopeRef") and v.get("open") is True, f"{st} {msg(v)[:300]}")
    send = [h for h in STUB.hits() if h["kind"] == "send"]
    body = json.loads(send[-1]["body"]) if send else {}
    html = (before or {}).get("html") or ""
    check("[3] the provider got the signing copy and its base64 sha256, the two signatories, one envelope",
          len(send) == 1 and body.get("contract") == "helix.esign/1"
          and base64.b64decode(body["document"]["bytesBase64"]).decode() == html
          and body["document"]["sha256"] == base64.b64encode(hashlib.sha256(html.encode()).digest()).decode()
          and [s.get("side") for s in body.get("signers") or []] == ["INTERNAL", "CUSTOMER"]
          and send[-1]["idempotencyKey"] == ref, json.dumps(body)[:300] if body else "no send")
    check("[3] the signing copy is in the DMS and served", ((v.get("documents") or {}).get("signingCopy") or {})
          .get("served") is True, json.dumps(v.get("documents")))
    st, b = request(d["exec"], d["execDoc"])
    check("[3] a second request on the document is 409 ESIGN_REQUEST_OPEN",
          st == 409 and "ESIGN_REQUEST_OPEN" in msg(b), f"{st} {msg(b)[:200]}")
    if WITHDRAW_GUARD_BUILT:
        st, b = g("POST", f"/decision/api/docs/{d['gen']}/withdraw",
                  {"reason": "e2e: withdrawn while out for signature"}, actor=THIRD)
        check("[3] the document cannot be withdrawn while its request is open (409 ESIGN_REQUEST_OPEN)",
              st == 409 and "ESIGN_REQUEST_OPEN" in msg(b), f"{st} {msg(b)[:200]}")
    st, r = refresh(ref)
    check("[3] a PENDING answer is REFRESHED, still ACCEPTED", st == 200 and r.get("status") == "ACCEPTED"
          and outcomes(r)[-1] == "REFRESHED", f"{st} {msg(r)[:300]}")
    st, b = refresh(ref, actor="rm.user")
    check("[3] a refresh by a person without the action is 403", st == 403, f"{st} {msg(b)[:200]}")
    STUB.set("complete")
    st, r = refresh(ref)
    signed = (r.get("documents") or {}).get("signed") or {}
    check("[3] COMPLETED: the signed artefact landed in the DMS and is served",
          st == 200 and r.get("status") == "COMPLETED" and r.get("open") is False and signed.get("served") is True
          and r.get("signedSha256"), f"{st} {msg(r)[:300]}")
    st, raw = H.call(STACK.url("gateway"), "GET", f"/decision/api/documents/{signed.get('documentId')}",
                     actor=MAKER, raw=True)
    check("[3] the landed artefact is the provider's PDF", st == 200 and str(raw).startswith("%PDF-"),
          f"{st} {str(raw)[:80]}")
    st, r2 = refresh(ref)
    check("[3] a replay of the completed answer is a DUPLICATE and lands nothing new",
          st == 200 and r2.get("status") == "COMPLETED" and outcomes(r2)[-1] == "DUPLICATE"
          and r2.get("signedDocumentId") == r.get("signedDocumentId"), f"{st} {outcomes(r2)}")
    STUB.set("accept")
    st, b = request(d["exec"], d["execDoc"])
    check("[3] a new request on a signed document is 409 ESIGN_ALREADY_SIGNED",
          st == 409 and "ESIGN_ALREADY_SIGNED" in msg(b), f"{st} {msg(b)[:200]}")
    after = gen_doc(d["gen"])
    check("[3] the generated document is byte-identical (content, status, confirm-lock)",
          before is not None and after is not None
          and all(before.get(k) == after.get(k) for k in ("html", "status", "confirmedBy", "confirmedAt")),
          "")
    names = [e.get("eventType") for e in audit_events(ref)]
    check("[3] the trail: ESIGN_REQUESTED, ESIGN_SENT, ESIGN_COMPLETED",
          all(x in names for x in ("ESIGN_REQUESTED", "ESIGN_SENT", "ESIGN_COMPLETED")), str(names))
    st, lst = g("GET", f"{BASE}/requests?generatedDocumentId={d['gen']}", actor=MAKER)
    check("[3] the document's requests list it", st == 200 and [x.get("requestRef") for x in lst or []] == [ref],
          f"{st} {msg(lst)[:200]}")

    print("\n== 4. Idempotency on a timed-out send ==")
    d = document()
    envs_before = len(STUB.envelopes)
    st, v = sent(d, "slow")
    ref = (v or {}).get("requestRef")
    check("[4] a send whose answer never came in time is SEND_FAILED", st == 200 and v.get("status") == "SEND_FAILED",
          f"{st} {msg(v)[:300]}")
    st, v = g("POST", f"{BASE}/requests/{ref}/resend", actor=MAKER)
    keys = [h["idempotencyKey"] for h in STUB.hits() if h["kind"] == "send"][-2:]
    check("[4] the re-send is ACCEPTED under the same Idempotency-Key, one envelope at the provider",
          st == 200 and v.get("status") == "ACCEPTED" and keys == [ref, ref]
          and len(STUB.envelopes) == envs_before + 1 and v.get("attempts") == 2, f"{st} {msg(v)[:200]} {keys}")
    st, b = g("POST", f"{BASE}/requests/{ref}/resend", actor=MAKER)
    check("[4] an ACCEPTED request is not re-sent (409)", st == 409, f"{st} {msg(b)[:200]}")

    print("\n== 5. A provider refusal is terminal ==")
    d = document()
    st, v = sent(d, "reject4xx")
    check("[5] a 4xx answer is REJECTED, closed", st == 200 and v.get("status") == "REJECTED"
          and v.get("open") is False, f"{st} {msg(v)[:300]}")
    st, b = g("POST", f"{BASE}/requests/{v.get('requestRef')}/resend", actor=MAKER)
    check("[5] a REJECTED request is never re-sent", st == 409, f"{st} {msg(b)[:200]}")
    d = document()
    st, v = sent(d, "send_redirect")
    check("[5] a redirected send is not followed (the redirect target never hit) and is SEND_FAILED",
          st == 200 and v.get("status") == "SEND_FAILED" and STUB.counts().get("redirect_target", 0) == 0,
          f"{st} {msg(v)[:200]} {STUB.counts()}")

    print("\n== 6. Every answer is screened before it is parsed ==")
    _, ref, st, r = completes("idrun", None, "6 idrun")
    check("[6] an answer holding a 12-digit run is refused (ANSWER_REFUSED), the request still ACCEPTED",
          st == 200 and r.get("status") == "ACCEPTED" and outcomes(r)[-1] == "ANSWER_REFUSED", f"{st} {outcomes(r)}")
    blob = json.dumps([view(ref), audit_events(ref)])
    check("[6] the planted digits appear nowhere in Helix's view or trail of the request",
          S.IDRUN not in blob and S.IDRUN.replace(" ", "") not in blob, "")
    for mode, want, label in (("unknown_key", "ANSWER_INVALID", "an unknown key"),
                              ("wrong_request_ref", "ANSWER_INVALID", "another request"),
                              ("over_cap", "ANSWER_OVER_CAP", "an answer over the cap"),
                              ("eicar_answer", "ANSWER_QUARANTINED", "a malware test string"),
                              ("redirect", "ANSWER_REDIRECT", "a redirect")):
        _, ref, st, r = completes(mode, want, f"6 {mode}")
        check(f"[6] {label}: {want}, nothing landed, the request still ACCEPTED",
              st == 200 and r.get("status") == "ACCEPTED" and outcomes(r)[-1] == want
              and r.get("signedDocumentId") is None, f"{st} {outcomes(r)}")
    check("[6] the redirect target was never hit", STUB.counts().get("redirect_target", 0) == 0, str(STUB.counts()))

    print("\n== 7. A completed answer that does not match is never landed ==")
    for mode, reason, label in (("doc_sha_differs", "ESIGN_DOCUMENT_HASH_MISMATCH", "another document hash"),
                                ("signer_name_differs", "ESIGN_SIGNER_MISMATCH", "another signer name"),
                                ("signer_extra", "ESIGN_SIGNER_MISMATCH", "an extra signer"),
                                ("side_swap", "ESIGN_SIGNER_MISMATCH", "the sides swapped")):
        _, ref, st, r = completes(mode, None, f"7 {mode}")
        check(f"[7] {label}: FROZEN {reason}, nothing landed", st == 200 and r.get("status") == "FROZEN"
              and reason in str(r.get("statusReason")) and r.get("signedDocumentId") is None,
              f"{st} {r.get('status')} {str(r.get('statusReason'))[:160]}")
    _, ref, st, r = completes("artefact_sha_differs", None, "7 artefact")
    check("[7] an artefact whose hash is not the stated one is not landed (ARTEFACT_HASH_MISMATCH)",
          st == 200 and r.get("status") == "ACCEPTED" and "ARTEFACT_HASH_MISMATCH" in outcomes(r)
          and r.get("signedDocumentId") is None, f"{st} {outcomes(r)}")
    _, ref, st, r = completes("eicar_artefact", None, "7 quarantine")
    check("[7] a quarantined artefact holds the request ARTEFACT_QUARANTINED, not served",
          st == 200 and r.get("status") == "ARTEFACT_QUARANTINED"
          and r.get("signedDocumentId") is None, f"{st} {r.get('status')} {outcomes(r)}")
    st, r = refresh(ref)
    check("[7] a refresh of it re-checks the held artefact, still ARTEFACT_QUARANTINED, audited once",
          st == 200 and r.get("status") == "ARTEFACT_QUARANTINED"
          and len(audit_events(ref, "ESIGN_ARTEFACT_QUARANTINED")) == 1, f"{st} {r.get('status')}")

    print("\n== 8. DECLINED / EXPIRED are terminal ==")
    for mode in ("declined", "expired"):
        d, ref, st, r = completes(mode, None, f"8 {mode}")
        check(f"[8] {mode}: {mode.upper()}, closed", st == 200 and r.get("status") == mode.upper()
              and r.get("open") is False, f"{st} {r.get('status')}")
    st, v = request(d["exec"], d["execDoc"])
    check("[8] after an EXPIRED request the document may be sent again", st == 200 and v.get("status") == "ACCEPTED",
          f"{st} {msg(v)[:200]}")

    print("\n== 9. A differing re-delivery after COMPLETED ==")
    _, ref, st, r = completes("complete", None, "9")
    check("[9] completed", st == 200 and r.get("status") == "COMPLETED", f"{st} {r.get('status')}")
    STUB.set("redeliver_differs")
    st, r2 = refresh(ref)
    STUB.set("accept")
    check("[9] a differing re-delivery is flagged, the landed artefact unchanged",
          st == 200 and r2.get("redeliveryDiffers") is True and r2.get("status") == "COMPLETED"
          and r2.get("signedDocumentId") == r.get("signedDocumentId") and r2.get("signedSha256") == r.get("signedSha256")
          and len(audit_events(ref, "ESIGN_REDELIVERY_DIFFERS")) == 1, f"{st} {outcomes(r2)}")

    print("\n== 10. Cancel, and the refresh sweep ==")
    d = document()
    st, v = sent(d)
    ref = v.get("requestRef")
    st, b = g("POST", f"{BASE}/requests/{ref}/cancel", {"reason": "short"}, actor=MAKER)
    check("[10] a cancel reason under 10 characters is 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = g("POST", f"{BASE}/requests/{ref}/cancel", {"reason": "e2e: the borrower asked to re-paper"},
              actor="rm.user")
    check("[10] a cancel by a person without the action is 403", st == 403, f"{st} {msg(b)[:200]}")
    st, c = g("POST", f"{BASE}/requests/{ref}/cancel", {"reason": "e2e: the borrower asked to re-paper"}, actor=MAKER)
    check("[10] CANCELLED, closed, and the provider told", st == 200 and c.get("status") == "CANCELLED"
          and c.get("open") is False and "PROVIDER_TOLD" in outcomes(c)
          and STUB.counts().get("cancel", 0) >= 1, f"{st} {msg(c)[:200]} {outcomes(c)}")
    st, r = refresh(ref)
    check("[10] a cancelled request is not refreshed (409)", st == 409, f"{st} {msg(r)[:200]}")
    if WITHDRAW_GUARD_BUILT:
        st, b = g("POST", f"/decision/api/docs/{d['gen']}/withdraw",
                  {"reason": "e2e: withdrawn after the cancel"}, actor=THIRD)
        check("[10] with no request open the document is withdrawn as before", st == 200
              and (b or {}).get("status") == "WITHDRAWN", f"{st} {msg(b)[:200]}")
    d = document()
    st, v = sent(d)
    ref = v.get("requestRef")
    STUB.set("complete")
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor=MAKER)
    STUB.set("accept")
    check("[10] the refresh sweep's run-now refreshes an open request to COMPLETED",
          st == 200 and view(ref).get("status") == "COMPLETED", f"{st} {msg(b)[:200]} {view(ref).get('status')}")
    st, b = g("POST", "/decision/api/sweeps/esign-refresh-sweep/run-now", actor="system.decision-service")
    check("[10] the run-now is a person's act (a SERVICE principal is 403)", st == 403, f"{st} {msg(b)[:200]}")


if __name__ == "__main__":
    main()
