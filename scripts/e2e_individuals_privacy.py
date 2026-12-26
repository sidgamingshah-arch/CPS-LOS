#!/usr/bin/env python3
"""
Theme P — the individuals register's review fixes for privacy and governance (lane d, fixer d1), end to end through
the gateway on the shared stack. Every section asserts what the code did NOT do before the fix, so each one can fail.

  1. d-privacy-1, a person under the KYC obligation: a hub ERASURE names the person by INDIVIDUAL_REF alone (it used to
     be 400 without a COUNTERPARTY_REF); the hub's own erasure assessment lists the person's INDIVIDUALS,
     INDIVIDUAL_IDV_CHECKS and INDIVIDUAL_ROLES rows, each REFUSED_OBLIGATION naming the rule's basis and its end date;
     complete(FULFILLED) is 409 ERASURE_REFUSED_IN_PART; REFUSED with the reason is recorded; nothing is touched;
  2. d-privacy-1, a person linked to a LIVE counterparty, named beside a closed one: the assessment covers both subjects
     and lists the person's rows REFUSED_PURPOSE_ACTIVE (they were never assessed before); FULFILLED 409;
  3. d-privacy-2, legal holds: a SUBJECT hold on a counterparty holds the rows of a person linked to it (the erasure
     assessment says REFUSED_LEGAL_HOLD naming the hold; a forecast retention sweep counts them blockedByLegalHold, not
     due); a hold on a counterparty the person is NOT linked to does not; released, the obligation is what remains;
  4. d-privacy-4, access export scope: an ACCESS export by COUNTERPARTY_REF carries no linked person's identity; by
     INDIVIDUAL_REF it carries that person only, masked ID, never the clear one;
  5. d-privacy-6: a role's end reason and a check's reject reason stay on their rows (read back by a person, exported
     decrypted under INDIVIDUAL_ROLES) and the audit trail records only that a reason was given;
  6. d-governance-1: correcting the ID expiry or the nationality behind a VERIFIED check makes it STALE, and the facts
     door then states no idvVerified (one maintainer can no longer flip idValidAtMaturity / nationality alone);
  7. d-governance-2: a document REJECTED on integrity review after a manual check was recorded: verify is 409
     INDIVIDUAL_IDV_DOCUMENT_NOT_SERVED (reject stays open); a VERIFIED check whose document is rejected reads STALE and
     the facts door states no idvVerified;
  8. d-privacy-3: an Individual document in counterparty-service's DMS is read only by a named person holding
     individual-maintain / individual-idv-verify: no X-Actor 400; a SERVICE name, another person and a registered API
     client (a real client-credentials token) 403 on download / meta / verify / watermark / protected export; a listing
     leaves it out; another subject type's documents are unchanged, for the same client token too;
     8a. d-r2-1: the same people read its integrity report (whose finding evidence quotes the clear CPR drawn on the
     card): no X-Actor 400, a SERVICE name, another person and the API client 403 on /{id}/integrity with no filename or
     evidence; ?ids= / ?subjectRef= leave it out, ?subjectType=Individual and its gap report 403; the gap report by
     subjectRef, over a life policy of the person's (a governed INSURANCE_POLICY whose quoted expiry line carries the
     clear CPR), lists it for a verifier and a maintainer (a FAIL when it lists nothing), and for another person lists
     nothing and states withheldDocuments equal to that count, with neither the CPR nor the filename (d-r3-1); a
     disposition by another person 403 before it acts (the finding stays OPEN);
     8b. d-r2-2: with counterparty-service's test-only ACTOR_ROLE outage switched on (fail-closed posture; off again at
     once and on exit), a maintainer's read is the posture's 403, never "holds neither"; a listing holding identity
     documents is refused with that reason instead of answered with them left out; another subject's listing is 200;
  9. d-correctness-4: a SOFT person rule failed by two guarantors is ONE soft exception in the stored assessment;
 10. with the three individual retention rules shortened to 0 days for this run (restored by maker-checker on exit):
     d-privacy-1 — the hub ERASURE of a person whose every counterparty is closed anonymises their rows on a second
     person's approval and is then FULFILLED; d-correctness-2 — the anonymised person's pending check cannot be decided
     (409 INDIVIDUAL_ANONYMISED) and reads STALE; d-privacy-6 — the role's end reason is anonymised with the rest;
     d-r2-4 — a role of theirs that never ended reads no end reason afterwards (never '[ANONYMISED]');
     w4 d-privacy-1 — a profile key person absorbed into a person later erased: the person's LINKED event carries no
     sourceKey, and the candidate reads LINKED and personAnonymised with the reference, role and role id withheld;
     d-privacy-2 — a hold placed on the person's counterparty AFTER the erasure was proposed refuses the approved
     execution (the executor's re-check), nothing is touched;
 11. the live counterparty's master and UBO graph are byte-identical across every act.

Not asserted live here (no safe way on a shared stack): d-correctness-3 (PERSON_TYPE retired -> 404) — it needs the
code list retired, which every screen reads.
On exit the suite switches off any simulated RBAC outage, releases its legal holds, restores the three retention rules
to the payloads it found, deactivates its eligibility policy and revokes its API client. The documents it stores (on
its own run-suffixed people and counterparties) stay: the DMS has no delete.
"""
import base64
import datetime
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
from _knowledge_harness import check, must, msg, q, canon, SUF  # noqa: E402

IND = "/counterparty/api/individuals"
PRIV = "/counterparty/api/privacy"
DOCS = "/counterparty/api/documents"
BH, IN = "BH-CBB", "IN-RBI"
TODAY = datetime.date.today()
FORECAST = (TODAY + datetime.timedelta(days=4100)).isoformat()   # past the 3650-day retention, a forecast only
SCHEME = f"PV{SUF}"
POLICY_KEY = f"LANE_D_PRIV_{SUF}"
CLIENT_ID = f"e2e-indpriv-{SUF}"
CLIENT_OWNER = "treasury.ops"
IND_CATS = ("INDIVIDUALS", "INDIVIDUAL_IDV_CHECKS", "INDIVIDUAL_ROLES")
MARK_ROLE = f"role-end-marker-{SUF}"
MARK_IDV = f"idv-reject-marker-{SUF}"
MARK_ROLE_H = f"role-end-marker-h-{SUF}"
CLEAR = []
_reg = [int(SUF[-5:])]


def call(method, path, body=None, actor="rm.user", timeout=120):
    return K.call(method, path, body, actor=actor, timeout=timeout)


def raw(path, actor=None, token=None, method="GET"):
    """(status, bytes) for a document read (a download is not JSON)."""
    req = urllib.request.Request(K.GW + path, method=method, data=b"" if method == "POST" else None)
    if actor is not None:
        req.add_header("X-Actor", actor)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001 — an unreachable gateway is a 0 status the suite reports
        return 0, str(e).encode()


def dumps(o, n=400):
    return json.dumps(o, default=str)[:n]


# ---------------------------------------------------------------- fixtures

def cpr():
    v = str(random.randint(100_000_000, 999_999_999))
    CLEAR.append(v)
    return v


def person(name, dob="1978-05-14", expiry="2031-06-30", nationality="BH"):
    return {"fullName": f"{name} {SUF}", "idType": "CPR", "issuingCountry": "BH", "nationalId": cpr(),
            "nationality": nationality, "dateOfBirth": dob, "idExpiry": expiry}


def register(p):
    return must(*call("POST", IND, p, actor="rm.user"), f"register {p['fullName']}")


def make_cp(tag, jur=BH, country="BH", ccy="BHD"):
    _reg[0] += 7
    reg = f"{_reg[0] % 99999 + 1}-{_reg[0] % 9 + 1}" if jur == BH else f"KNPV{tag[:3].upper()}{SUF}"
    body = {"legalName": f"{tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": reg, "jurisdiction": jur,
            "segment": "SME", "sector": "STEEL", "country": country, "presentationCurrency": ccy,
            "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False, "rmId": "rm.user"}
    return must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"counterparty {tag}")


def close(cp):
    must(*call("POST", f"/counterparty/api/counterparties/{cp['id']}/close", {"reason": "relationship exited (e2e)"},
               actor="rm.user"), f"close {cp['reference']}")


def cp_snapshot(cp):
    _, c = call("GET", f"/counterparty/api/counterparties/{cp['id']}")
    _, g = call("GET", f"/counterparty/api/counterparties/{cp['id']}/ubo/graph")
    c = dict(c or {})
    c.pop("lastActivityAt", None)
    c.pop("updatedAt", None)
    return canon({"master": c, "graph": {k: (g or {}).get(k) for k in ("nodes", "edges")}})


def link(cp, ref, role="GUARANTOR"):
    return must(*call("POST", f"/counterparty/api/counterparties/{cp['id']}/individuals",
                      {"individualRef": ref, "role": role}, actor="rm.user"), f"link {ref} to {cp['reference']}")


def end_role(cp, role_id, reason):
    return must(*call("POST", f"/counterparty/api/counterparties/{cp['id']}/individuals/roles/{role_id}/end",
                      {"reason": reason}, actor="rm.user"), f"end role {role_id}")


def read(ref, actor="rm.user"):
    return must(*call("GET", f"{IND}/{ref}", actor=actor), f"read {ref}")


def idv(ref):
    return read(ref).get("idv") or {}


def history(ref):
    h = must(*call("GET", f"{IND}/{ref}/idv", actor="compliance.officer"), f"history {ref}")
    return h.get("checks") if isinstance(h, dict) else h


def upload(ref, name, data, ctype="text/plain", subject_type="Individual"):
    body = {"subjectType": subject_type, "subjectRef": ref, "filename": name, "contentType": ctype,
            "contentBase64": base64.b64encode(data).decode()}
    return must(*call("POST", DOCS, body, actor="analyst.user"), f"store {name} for {ref}")


def manual(ref, doc_id):
    return must(*call("POST", f"{IND}/{ref}/idv/manual", {"documentId": doc_id, "documentKind": "ID_CARD"},
                      actor="analyst.user"), f"manual check {ref}")


def decide(ref, check_id, verb="verify", reason="CPR card seen against the original"):
    return call("POST", f"{IND}/{ref}/idv/{check_id}/{verb}", {"reason": reason}, actor="compliance.officer")


def verify_manually(ref):
    doc = upload(ref, "id_card.txt", f"Identity card scan placeholder for {ref}".encode())
    c = manual(ref, doc["id"])
    must(*decide(ref, c["id"]), f"verify {ref}")
    return c


def facts_of(cp, ref, tenor=60):
    st, f = call("GET", f"{IND}/eligibility-facts?counterpartyId={cp['id']}&asOf={TODAY.isoformat()}&tenorMonths={tenor}",
                 actor="system.origination-service")
    rows = [x for x in (f or {}).get("persons") or [] if x.get("individualRef") == ref] if st == 200 else []
    return st, (rows[0].get("facts") or {}) if rows else {}


def master(mtype, key, payload, jurisdiction=None, maker="config.admin", checker="config.checker"):
    body = {"recordKey": key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    st, rec = call("POST", f"/config/api/masters/{mtype}", body, actor=maker)
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor=checker)


def hold(key, subject_ref, active=True):
    return master("LEGAL_HOLD", key, {"scope": "SUBJECT", "subjectRef": subject_ref, "matter": "Recovery suit No. 7 of 2026",
                                      "reason": "the guarantee is in litigation; preserve every record",
                                      "placedOn": TODAY.isoformat(), "active": active})


def dsr(rtype, name, ids):
    return call("POST", f"{PRIV}/requests", {"requestType": rtype, "subjectName": name, "identifiers": ids,
                                              "channel": "EMAIL", "details": "e2e_individuals_privacy"}, actor="dpo.officer")


def assessment(rid):
    return must(*call("GET", f"{PRIV}/requests/{rid}/erasure-assessment", actor="dpo.officer"), f"assess {rid}")


def complete(rid, outcome, note="e2e: outcome recorded"):
    return call("POST", f"{PRIV}/requests/{rid}/complete", {"outcome": outcome, "note": note}, actor="dpo.officer")


def cp_rows(asm, subject, cat):
    """The counterparty-service rows of one category assessed for one subject (None when the category was not)."""
    for s in (asm or {}).get("services") or []:
        if s.get("service") != "counterparty-service":
            continue
        for c in s.get("categories") or []:
            if c.get("dataCategory") == cat and str(c.get("subjectRef", "")).lower() == subject.lower():
                return c.get("rows") or []
    return None


def export_rows(ex, cat):
    for s in (ex or {}).get("services") or []:
        if s.get("service") != "counterparty-service":
            continue
        for c in s.get("categories") or []:
            if c.get("dataCategory") == cat:
                return c.get("rows") or []
    return []


def sweep(scope, as_of):
    return must(*call("POST", f"{PRIV}/sweeps", {"subjectRef": scope, "asOf": as_of, "note": "e2e forecast"},
                      actor="dpo.officer"), f"forecast sweep {scope}")


def reject_sweep(sw):
    call("POST", f"{PRIV}/sweeps/{sw['id']}/reject", {"note": "e2e: a forecast only"}, actor="dpo.checker")


def sweep_cat(sw, cat):
    for s in ((sw or {}).get("plan") or {}).get("services") or []:
        if s.get("service") == "counterparty-service":
            for c in s.get("categories") or []:
                if c.get("dataCategory") == cat:
                    return c
    return {}


def trail(ref):
    return K.audit("counterparty", "Individual", ref)


# a PDF whose text is drawn over a white-out: a non-blocking PDF_TEXT_OVER_WHITEOUT finding (FINDINGS_OPEN, served)
def _obj(num, body):
    return f"{num} 0 obj\n".encode() + body + b"\nendobj\n"


def whiteout_pdf(ref, label=None):
    """A text-layer ID card PDF with a white-out over its expiry (an open, non-blocking tamper finding whose evidence
    quotes the text drawn on the page); {label} replaces "Identity card of <ref>" in that text."""
    label = label or f"Identity card of {ref}"
    content = (f"BT /F1 12 Tf 72 700 Td ({label}: expiry 2027) Tj ET\n".encode()
               + b"1 1 1 rg 70 695 260 20 re f 0 0 0 rg\n"
               + f"BT /F1 12 Tf 72 700 Td ({label}: expiry 2035) Tj ET\n".encode())
    objs = [(1, b"<< /Type /Catalog /Pages 2 0 R >>"), (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
            (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> "
                b"/Contents 4 0 R >>"),
            (4, f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"),
            (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
            (6, b"<< /Producer (Microsoft Word) /CreationDate (D:20250401100000Z) /ModDate (D:20250401100000Z) >>")]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = {}
    for num, body in objs:
        offs[num] = len(out)
        out += _obj(num, body)
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for i in range(1, len(objs) + 1):
        out += f"{offs[i]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info 6 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def integrity(doc_id):
    return must(*call("GET", f"{DOCS}/{doc_id}/integrity", actor="compliance.officer"), f"integrity {doc_id}")


def reject_document(doc_id):
    rep = integrity(doc_id)
    f = next((x for x in rep.get("findings") or [] if x.get("id") is not None), None)
    if f is None:
        return 0, {"message": "no finding to disposition"}, rep
    st, b = call("POST", f"{DOCS}/integrity/findings/{f['id']}/disposition",
                 {"decision": "REJECT_DOCUMENT", "reason": "the identity document was altered; not accepted as evidence"},
                 actor="compliance.officer")
    return st, b, rep


# ---------------------------------------------------------------- the suite

def run(state):
    cp1 = make_cp("PvClosed")      # closed below: the people linked only to it are under the KYC obligation
    cp2 = make_cp("PvLive")        # stays live
    snap_live = cp_snapshot(cp2)
    pa, pb = person("Aisha Privacy"), person("Basim Privacy")
    ref_a, ref_b = register(pa)["reference"], register(pb)["reference"]
    link(cp1, ref_a)
    link(cp1, ref_b)
    role_b2 = link(cp2, ref_b)
    verify_manually(ref_a)
    end_role(cp2, role_b2["roleId"], MARK_ROLE)       # B stays linked (ended) to the live counterparty
    close(cp1)

    print("\n-- 1. d-privacy-1: a hub ERASURE of a person under the KYC obligation --")
    _, rule = call("GET", "/config/api/masters/RETENTION_RULE/INDIVIDUALS", actor="dpo.officer")
    basis = (((rule or {}).get("payload") or {}).get("obligation") or {}).get("basis") or ""
    check("the shipped INDIVIDUALS rule carries a KYC obligation (the precondition of this section)",
          basis and (((rule or {}).get("payload") or {}).get("obligation") or {}).get("minimumRetentionDays", 0) > 0,
          dumps(rule))
    st, b = dsr("ERASURE", pa["fullName"], {"NAME": pa["fullName"]})
    check("an ERASURE naming neither subject reference is 400, naming both kinds it accepts",
          st == 400 and "INDIVIDUAL_REF" in msg(b) and "COUNTERPARTY_REF" in msg(b), f"{st} {msg(b)[:200]}")
    st, er = dsr("ERASURE", pa["fullName"], {"INDIVIDUAL_REF": ref_a})
    check("an ERASURE naming the person by INDIVIDUAL_REF alone is registered (no COUNTERPARTY_REF needed)",
          st == 200 and (er or {}).get("status") == "RECEIVED", f"{st} {msg(er)[:200]}")
    er = must(st, er, "register the person's ERASURE")
    asm = assessment(er["id"])
    check("the hub assesses the person's own reference", asm.get("subjectRefs") == [ref_a], dumps(asm.get("subjectRefs")))
    for cat in IND_CATS:
        rows = cp_rows(asm, ref_a, cat)
        check(f"{cat}: every row of the person is REFUSED_OBLIGATION, naming the basis and the end date",
              rows and all(r.get("verdict") == "REFUSED_OBLIGATION" and basis in (r.get("reason") or "")
                           and "until" in (r.get("reason") or "") for r in rows), dumps(rows))
    check("...nothing of the person is erasable, and the refusals are counted",
          asm.get("erasable") == 0 and asm.get("refused", 0) >= 3, f"{asm.get('erasable')} / {asm.get('refused')}")
    st, b = complete(er["id"], "FULFILLED", "erased")
    check("complete(FULFILLED) is 409 ERASURE_REFUSED_IN_PART", st == 409 and "ERASURE_REFUSED_IN_PART" in msg(b),
          f"{st} {msg(b)[:200]}")
    st, b = complete(er["id"], "REFUSED", "kept under the KYC obligation until it ends (see the assessment)")
    check("...recorded REFUSED with the reason", st == 200 and b.get("status") == "COMPLETED" and b.get("outcome") == "REFUSED",
          f"{st} {dumps(b, 200)}")
    a_now = read(ref_a)
    check("...and the person's record is untouched", a_now.get("anonymised") is False and a_now.get("fullName") == pa["fullName"],
          dumps(a_now, 200))

    print("\n-- 2. d-privacy-1: a person linked to a live counterparty, named beside a closed one --")
    st, er2 = dsr("ERASURE", pb["fullName"], {"COUNTERPARTY_REF": cp1["reference"], "INDIVIDUAL_REF": ref_b})
    er2 = must(st, er2, "register the ERASURE naming the counterparty and the person")
    asm2 = assessment(er2["id"])
    check("both subjects are assessed", asm2.get("subjectRefs") == [cp1["reference"], ref_b], dumps(asm2.get("subjectRefs")))
    rows_b = cp_rows(asm2, ref_b, "INDIVIDUALS")
    roles_b = cp_rows(asm2, ref_b, "INDIVIDUAL_ROLES")
    check("the person's identity row is REFUSED_PURPOSE_ACTIVE (a linked counterparty is live)",
          rows_b and all(r.get("verdict") == "REFUSED_PURPOSE_ACTIVE" for r in rows_b), dumps(rows_b))
    check("...and each of their roles (the ended one included)",
          roles_b is not None and len(roles_b) == 2 and all(r.get("verdict") == "REFUSED_PURPOSE_ACTIVE" for r in roles_b),
          dumps(roles_b))
    check("the counterparty's own identifiers are assessed under its reference",
          cp_rows(asm2, cp1["reference"], "COUNTERPARTY_IDENTIFIERS"), dumps(asm2, 600))
    st, b = complete(er2["id"], "FULFILLED", "erased")
    check("complete(FULFILLED) is 409 ERASURE_REFUSED_IN_PART", st == 409 and "ERASURE_REFUSED_IN_PART" in msg(b),
          f"{st} {msg(b)[:200]}")
    must(*complete(er2["id"], "REFUSED", "the guarantee on a live relationship still needs it"), "record REFUSED")

    print("\n-- 3. d-privacy-2: a hold on a counterparty holds the people linked to it --")
    hk, hk2 = f"LH-PV-{SUF}", f"LH-PV2-{SUF}"
    state["holds"] += [(hk, cp1["reference"]), (hk2, cp2["reference"])]
    must(*hold(hk, cp1["reference"]), "place a SUBJECT legal hold on the closed counterparty")
    st, er3 = dsr("ERASURE", pa["fullName"], {"INDIVIDUAL_REF": ref_a})
    er3 = must(st, er3, "register a second ERASURE of the person")
    asm3 = assessment(er3["id"])
    for cat in IND_CATS:
        rows = cp_rows(asm3, ref_a, cat)
        check(f"{cat}: the person's rows are REFUSED_LEGAL_HOLD naming the hold on {cp1['reference']}",
              rows and all(r.get("verdict") == "REFUSED_LEGAL_HOLD" and hk in (r.get("reason") or "") for r in rows),
              dumps(rows))
    sw = sweep(ref_a, FORECAST)
    for cat in IND_CATS:
        c = sweep_cat(sw, cat)
        check(f"a forecast sweep past the retention period: {cat} blockedByLegalHold, nothing due",
              c.get("blockedByLegalHold", 0) >= 1 and c.get("dueRows") == 0, dumps(c))
    reject_sweep(sw)
    must(*hold(hk, cp1["reference"], active=False), "release the hold")
    must(*hold(hk2, cp2["reference"]), "place a hold on a counterparty the person is not linked to")
    asm3b = assessment(er3["id"])
    rows = cp_rows(asm3b, ref_a, "INDIVIDUALS")
    check("a hold on a counterparty the person is NOT linked to does not hold them: the obligation is what remains",
          rows and all(r.get("verdict") == "REFUSED_OBLIGATION" for r in rows), dumps(rows))
    sw2 = sweep(ref_a, FORECAST)
    c = sweep_cat(sw2, "INDIVIDUALS")
    check("...and the same forecast now has the person's row due (the hold was all that stood in the way)",
          c.get("dueRows", 0) >= 1 and c.get("blockedByLegalHold") == 0, dumps(c))
    reject_sweep(sw2)
    must(*hold(hk2, cp2["reference"], active=False), "release the second hold")
    must(*complete(er3["id"], "REFUSED", "held, then kept under the KYC obligation"), "record REFUSED")

    print("\n-- 4. d-privacy-4: an access export by counterparty carries no linked person --")
    st, acc1 = dsr("ACCESS", "Promoter of the closed counterparty", {"COUNTERPARTY_REF": cp1["reference"]})
    acc1 = must(st, acc1, "ACCESS by COUNTERPARTY_REF")
    st, ex1 = call("GET", f"{PRIV}/requests/{acc1['id']}/export", actor="dpo.officer")
    ex1_txt = json.dumps(ex1, default=str)
    check("the export ran: the counterparty's identifiers are in it",
          st == 200 and any(r.get("reference") == cp1["reference"] for r in export_rows(ex1, "COUNTERPARTY_IDENTIFIERS")),
          ex1_txt[:300])
    check("...but no INDIVIDUALS / INDIVIDUAL_IDV_CHECKS / INDIVIDUAL_ROLES row, and neither linked person's name",
          not any(export_rows(ex1, c) for c in IND_CATS) and pa["fullName"] not in ex1_txt and pb["fullName"] not in ex1_txt,
          ex1_txt[:400])
    st, acc2 = dsr("ACCESS", pa["fullName"], {"INDIVIDUAL_REF": ref_a})
    acc2 = must(st, acc2, "ACCESS by INDIVIDUAL_REF")
    st, ex2 = call("GET", f"{PRIV}/requests/{acc2['id']}/export", actor="dpo.officer")
    ex2_txt = json.dumps(ex2, default=str)
    irows = export_rows(ex2, "INDIVIDUALS")
    check("by INDIVIDUAL_REF: that one person, by name, with the masked ID",
          st == 200 and len(irows) == 1 and irows[0].get("reference") == ref_a and irows[0].get("full_name") == pa["fullName"]
          and str(irows[0].get("national_id_masked", "")).endswith(pa["nationalId"][-3:]), dumps(irows))
    check("...their roles and checks, no other person's name, no clear national ID",
          export_rows(ex2, "INDIVIDUAL_ROLES") and all(r.get("individual_ref") == ref_a for r in export_rows(ex2, "INDIVIDUAL_ROLES"))
          and export_rows(ex2, "INDIVIDUAL_IDV_CHECKS") and pb["fullName"] not in ex2_txt
          and not any(c in ex2_txt or c in ex1_txt for c in CLEAR), ex2_txt[:400])
    for r_ in (acc1, acc2):
        complete(r_["id"], "FULFILLED", "export sent by secure mail")

    print("\n-- 5. d-privacy-6: a reason stays on its row; the trail says only that one was given --")
    _, inv = call("GET", "/counterparty/api/data-protection/inventory", actor="dpo.officer")
    cats = {c.get("dataCategory") for c in ((inv or {}).get("categories") if isinstance(inv, dict) else inv) or []}
    check("the inventory declares INDIVIDUAL_ROLES", "INDIVIDUAL_ROLES" in cats, str(sorted(cats)))
    ended = [e for e in trail(ref_b) if e.get("eventType") == "INDIVIDUAL_ROLE_ENDED"]
    check("the role-end event records that a reason was given, never the reason",
          ended and all((e.get("detail") or {}).get("reasonGiven") is True for e in ended)
          and MARK_ROLE not in json.dumps(trail(ref_b)), dumps(ended))
    _, roles_now = call("GET", f"/counterparty/api/counterparties/{cp2['id']}/individuals", actor="rm.user")
    check("...the reason is on the role, read back by a person",
          MARK_ROLE in json.dumps(roles_now), dumps(roles_now))
    st, acc3 = dsr("ACCESS", pb["fullName"], {"INDIVIDUAL_REF": ref_b})
    acc3 = must(st, acc3, "ACCESS for the person whose role ended")
    _, ex3 = call("GET", f"{PRIV}/requests/{acc3['id']}/export", actor="dpo.officer")
    check("...and exported (decrypted) under INDIVIDUAL_ROLES",
          any(r.get("end_reason") == MARK_ROLE for r in export_rows(ex3, "INDIVIDUAL_ROLES")), dumps(export_rows(ex3, "INDIVIDUAL_ROLES")))
    complete(acc3["id"], "FULFILLED", "export sent by secure mail")

    print("\n-- 6. d-governance-1: the ID expiry and the nationality are part of what a check stands on --")
    near = (TODAY + datetime.timedelta(days=40)).isoformat()
    pf = person("Farah Expiry", expiry=near)
    ref_f = register(pf)["reference"]
    link(cp2, ref_f)
    verify_manually(ref_f)
    st, f0 = facts_of(cp2, ref_f)
    check("verified, with an ID expiring before the deal matures: idvVerified true, idValidAtMaturity false",
          st == 200 and f0.get("idvVerified") is True and f0.get("idValidAtMaturity") is False, f"{st} {dumps(f0)}")
    must(*call("PUT", f"{IND}/{ref_f}", {"idExpiry": "2035-01-01", "reason": "ID expiry mis-keyed (e2e)"}, actor="rm.user"),
         "correct the ID expiry")
    s = idv(ref_f)
    check("correcting the ID expiry behind a VERIFIED check makes it STALE, saying why",
          s.get("state") == "STALE" and "corrected" in str(s.get("stateReason")), dumps(s))
    st, f1 = facts_of(cp2, ref_f)
    check("...so the facts door states no idvVerified, though idValidAtMaturity now reads true",
          st == 200 and f1.get("idvVerified") is not True and f1.get("idValidAtMaturity") is True, f"{st} {dumps(f1)}")
    pn = person("Nadia Nationality")
    ref_n = register(pn)["reference"]
    verify_manually(ref_n)
    must(*call("PUT", f"{IND}/{ref_n}", {"nationality": "AE", "reason": "nationality mis-keyed (e2e)"}, actor="rm.user"),
         "correct the nationality")
    check("correcting the nationality behind a VERIFIED check makes it STALE", idv(ref_n).get("state") == "STALE",
          dumps(idv(ref_n)))

    print("\n-- 7. d-governance-2: a verification never stands on a document since rejected --")
    pg = person("Ghada Document")
    ref_g = register(pg)["reference"]
    doc_g = upload(ref_g, "id_card.pdf", whiteout_pdf(ref_g), "application/pdf")
    rep = integrity(doc_g["id"])
    check("the ID document has an open, non-blocking finding and is served (FINDINGS_OPEN)",
          rep.get("status") == "FINDINGS_OPEN" and rep.get("servable") is True and rep.get("findings"), dumps(rep))
    c_g = manual(ref_g, doc_g["id"])
    check("...so the manual check is recorded PENDING_REVIEW", c_g.get("status") == "PENDING_REVIEW", dumps(c_g))
    st, b, _ = reject_document(doc_g["id"])
    check("an integrity reviewer then rejects the document", st == 200 and integrity(doc_g["id"]).get("status") == "REJECTED",
          f"{st} {msg(b)[:200]}")
    s = idv(ref_g)
    check("the pending check now reads STALE: its document is no longer served",
          s.get("state") == "STALE" and "no longer served" in str(s.get("stateReason")), dumps(s))
    st, b = decide(ref_g, c_g["id"], "verify")
    check("verifying it is 409 INDIVIDUAL_IDV_DOCUMENT_NOT_SERVED", st == 409 and "INDIVIDUAL_IDV_DOCUMENT_NOT_SERVED" in msg(b),
          f"{st} {msg(b)[:200]}")
    check("...the check is still PENDING_REVIEW",
          next((x for x in history(ref_g) if x.get("id") == c_g["id"]), {}).get("status") == "PENDING_REVIEW", "")
    st, b = decide(ref_g, c_g["id"], "reject", reason=MARK_IDV)
    check("...rejecting it stays open (never the unsafe direction)", st == 200 and b.get("status") == "REJECTED",
          f"{st} {msg(b)[:200]}")
    rej = [e for e in trail(ref_g) if e.get("eventType") == "INDIVIDUAL_IDV_REJECTED"]
    check("d-privacy-6: the reject event says a reason was given; the reason is on the check only",
          rej and (rej[0].get("detail") or {}).get("reasonGiven") is True and MARK_IDV not in json.dumps(trail(ref_g))
          and next((x for x in history(ref_g) if x.get("id") == c_g["id"]), {}).get("decisionReason") == MARK_IDV,
          dumps(rej))
    pg2 = person("Ghassan Document")
    ref_g2 = register(pg2)["reference"]
    link(cp2, ref_g2)
    doc_g2 = upload(ref_g2, "id_card.pdf", whiteout_pdf(ref_g2), "application/pdf")
    c_g2 = manual(ref_g2, doc_g2["id"])
    must(*decide(ref_g2, c_g2["id"]), "verify on the document with an open finding")
    check("verified while its document is served", idv(ref_g2).get("state") == "VERIFIED", dumps(idv(ref_g2)))
    st, b, _ = reject_document(doc_g2["id"])
    check("the verified check's document is then rejected on integrity review", st == 200, f"{st} {msg(b)[:200]}")
    s = idv(ref_g2)
    st, f2 = facts_of(cp2, ref_g2)
    check("a VERIFIED check whose document is rejected afterwards reads STALE, and the facts door states no idvVerified",
          s.get("state") == "STALE" and "no longer served" in str(s.get("stateReason")) and st == 200
          and f2.get("idvVerified") is not True, f"{dumps(s)} {dumps(f2)}")

    print("\n-- 8. d-privacy-3: an identity document is read by a person who may --")
    secret_txt = f"CPR card of {ref_a}: {pa['nationalId']}".encode()
    doc_a = upload(ref_a, "cpr_card.txt", secret_txt)
    path = f"{DOCS}/{doc_a['id']}"
    st, body = raw(path, actor=None)
    check("no X-Actor -> 400", st == 400, f"{st} {body[:120]!r}")
    for who in ("system.archive", "credit.officer"):
        st, body = raw(path, actor=who)
        check(f"{who} -> 403 on the download, no bytes", st == 403 and secret_txt not in body, f"{st} {body[:120]!r}")
    for who in ("rm.user", "compliance.officer"):
        st, body = raw(path, actor=who)
        check(f"{who} (maintain / verify) -> 200, the stored bytes", st == 200 and body == secret_txt, f"{st} {body[:80]!r}")
    for sub in ("/meta", "/verify", "/watermarked"):
        st, b = call("GET", path + sub, actor="credit.officer")
        check(f"credit.officer -> 403 on {sub}", st == 403, f"{st} {msg(b)[:160]}")
    st, _ = raw(path + "/protected-export", actor="credit.officer", method="POST")
    check("credit.officer -> 403 on the protected export", st == 403, str(st))
    st, b = call("GET", f"{DOCS}?subjectType=Individual&subjectRef={q(ref_a)}", actor="credit.officer")
    check("a listing of Individual documents by a reader who may not -> 403", st == 403, f"{st} {msg(b)[:160]}")
    st, b = call("GET", f"{DOCS}?subjectRef={q(ref_a)}", actor="credit.officer")
    check("an unfiltered listing leaves the identity documents out for that reader",
          st == 200 and not any(d.get("subjectType") == "Individual" for d in b or []), f"{st} {dumps(b, 200)}")
    st, b = call("GET", f"{DOCS}?subjectRef={q(ref_a)}", actor="rm.user")
    check("...and lists them for a maintainer", st == 200 and any(d.get("id") == doc_a["id"] for d in b or []), f"{st} {dumps(b, 200)}")
    other = upload(cp2["reference"], "board_minutes.txt", b"Board minutes, e2e", subject_type="COUNTERPARTY")
    st, body = raw(f"{DOCS}/{other['id']}", actor=None)
    check("another subject type's document is unchanged: served with no X-Actor", st == 200 and body == b"Board minutes, e2e",
          f"{st} {body[:80]!r}")

    print("\n-- 8a. d-r2-1: the identity document's integrity report and findings are read by the same people --")
    card = f"CPR {pa['nationalId']}"
    doc_p = upload(ref_a, "cpr_card_scan.pdf", whiteout_pdf(ref_a, label=card), "application/pdf")
    ipath = f"{DOCS}/{doc_p['id']}/integrity"
    st, rep_p = call("GET", ipath, actor="compliance.officer")
    check("a verifier reads its integrity report: the finding's evidence quotes the text on the card (the clear CPR)",
          st == 200 and rep_p.get("subjectType") == "Individual" and rep_p.get("filename") == "cpr_card_scan.pdf"
          and pa["nationalId"] in json.dumps(rep_p.get("findings")), f"{st} {dumps(rep_p, 500)}")
    st, body = raw(ipath, actor=None)
    check("its integrity report with no X-Actor -> 400, no filename or evidence",
          st == 400 and b"cpr_card_scan" not in body and pa["nationalId"].encode() not in body, f"{st} {body[:160]!r}")
    for who in ("system.archive", "credit.officer"):
        st, body = raw(ipath, actor=who)
        check(f"{who} -> 403 on its integrity report, no filename or evidence",
              st == 403 and b"cpr_card_scan" not in body and pa["nationalId"].encode() not in body, f"{st} {body[:160]!r}")
    both = f"{DOCS}/integrity?ids={doc_p['id']},{other['id']}"
    st, b = call("GET", both, actor="credit.officer")
    seen = {r.get("storedDocumentId") for r in b or []} if st == 200 else set()
    check("?ids= by a reader who may not: the other subject's report only, the identity document's left out",
          st == 200 and other["id"] in seen and doc_p["id"] not in seen, f"{st} {dumps(b, 200)}")
    st, b = call("GET", both, actor="compliance.officer")
    check("...and both for a verifier", st == 200 and {doc_p["id"], other["id"]} <= {r.get("storedDocumentId") for r in b or []},
          f"{st} {dumps(b, 200)}")
    st, b = call("GET", f"{DOCS}/integrity?subjectType=Individual&subjectRef={q(ref_a)}", actor="credit.officer")
    check("?subjectType=Individual by a reader who may not -> 403", st == 403, f"{st} {msg(b)[:160]}")
    st, b = call("GET", f"{DOCS}/integrity?subjectRef={q(ref_a)}", actor="credit.officer")
    check("?subjectRef= leaves the identity documents' reports out for that reader",
          st == 200 and not any(r.get("subjectType") == "Individual" for r in b or []), f"{st} {dumps(b, 200)}")
    st, b = call("GET", f"{DOCS}/integrity?subjectRef={q(ref_a)}", actor="rm.user")
    check("...and lists them for a maintainer", st == 200 and any(r.get("storedDocumentId") == doc_p["id"] for r in b or []),
          f"{st} {dumps(b, 200)}")
    st, b = call("GET", f"{DOCS}/integrity/gaps?subjectType=Individual&subjectRef={q(ref_a)}", actor="credit.officer")
    check("the gap report for subjectType=Individual by a reader who may not -> 403", st == 403, f"{st} {msg(b)[:160]}")
    # The gap report lists only documents of a governed validity kind (DOCUMENT_VALIDITY_RULE: VALUATION_REPORT,
    # INSURANCE_POLICY, SANCTION_LETTER), and neither ID card above is one. So one more of the person's documents is
    # stored: a life policy assigned as security. "insurance" in the filename and "insurance policy" / "policy
    # schedule" in the text make it INSURANCE_POLICY (ValidityCheck.read); its expiry date sits on the line with the
    # clear CPR, so the report's quote of that line carries the CPR to whoever may read it.
    ins_stem = f"life_insurance_policy_{SUF}"
    ins_txt = (f"LIFE INSURANCE POLICY SCHEDULE\nThe insured: {pa['fullName']}\n"
               f"Insured's CPR {pa['nationalId']}, expiry date: {(TODAY + datetime.timedelta(days=1500)).strftime('%d-%m-%Y')}\n"
               "Sum insured: BHD 50,000\n").encode()
    doc_ins = upload(ref_a, f"{ins_stem}.txt", ins_txt)
    st, g_co = call("GET", f"{DOCS}/integrity/gaps?subjectRef={q(ref_a)}", actor="compliance.officer")
    listed = len((g_co or {}).get("documents") or []) if st == 200 else -1
    check("a verifier's gap report by subjectRef lists the person's insurance policy (a governed kind), quoting the line "
          "with the clear CPR, and withholds nothing from them",
          st == 200 and listed > 0
          and any(d.get("storedDocumentId") == doc_ins["id"] and d.get("kind") == "INSURANCE_POLICY"
                  for d in g_co.get("documents") or [])
          and pa["nationalId"] in json.dumps(g_co.get("documents")) and "withheldDocuments" not in g_co,
          f"{st} {listed} {dumps(g_co, 400)}")
    st, g_rm = call("GET", f"{DOCS}/integrity/gaps?subjectRef={q(ref_a)}", actor="rm.user")
    check("...and a maintainer's lists the same documents",
          st == 200 and listed > 0 and len((g_rm or {}).get("documents") or []) == listed
          and "withheldDocuments" not in (g_rm or {}), f"{st} {dumps(g_rm, 300)}")
    st2, g_cr = call("GET", f"{DOCS}/integrity/gaps?subjectRef={q(ref_a)}", actor="credit.officer")
    g_cr_txt = json.dumps(g_cr, default=str)
    check("the gap report by subjectRef lists none of them for a reader who may not, states withheldDocuments equal to "
          "the verifier's count, and carries neither the clear CPR nor the filename",
          st2 == 200 and listed > 0 and isinstance(g_cr, dict) and not g_cr.get("documents")
          and g_cr.get("withheldDocuments") == listed and g_cr.get("withheldNote")
          and pa["nationalId"] not in g_cr_txt and ins_stem not in g_cr_txt and "cpr_card" not in g_cr_txt,
          f"{st2} {listed} {g_cr_txt[:300]}")
    f_p = next((x for x in rep_p.get("findings") or [] if x.get("status") == "OPEN"), None)
    if check("the card has an OPEN finding to disposition", f_p is not None, dumps(rep_p.get("findings"))):
        st, b = call("POST", f"{DOCS}/integrity/findings/{f_p['id']}/disposition",
                     {"decision": "ACCEPT", "reason": "looks fine to me (e2e: must be refused)"}, actor="credit.officer")
        after = integrity(doc_p["id"])
        f_after = next((x for x in after.get("findings") or [] if x.get("id") == f_p["id"]), {})
        check("a disposition by a reader who may not -> 403 before it acts, no evidence; the finding is still OPEN",
              st == 403 and "identity document" in msg(b) and pa["nationalId"] not in json.dumps(b)
              and f_after.get("status") == "OPEN" and after.get("status") == rep_p.get("status"), f"{st} {msg(b)[:200]}")

    tok = api_client_token(state)
    if tok:
        st, body = poll_admitted(f"{DOCS}/{other['id']}", tok)
        check("a registered API client's token is admitted to another subject's document (200)",
              st == 200 and body == b"Board minutes, e2e", f"{st} {body[:120]!r}")
        st, body = raw(path, token=tok)
        check("...but an Individual identity document is 403 to it, no bytes", st == 403 and secret_txt not in body,
              f"{st} {body[:160]!r}")
        st, body = raw(f"{DOCS}?subjectRef={q(ref_a)}", token=tok)
        check("...and its listing leaves the identity document out",
              st == 200 and b'"Individual"' not in body, f"{st} {body[:160]!r}")
        st, body = raw(f"{DOCS}/{other['id']}/integrity", token=tok)
        check("d-r2-1: the token reads another subject's integrity report (200)", st == 200 and b"board_minutes" in body,
              f"{st} {body[:160]!r}")
        st, body = raw(ipath, token=tok)
        check("...but the identity document's integrity report is 403 to it, no filename or evidence",
              st == 403 and b"cpr_card_scan" not in body and pa["nationalId"].encode() not in body, f"{st} {body[:160]!r}")
        st, body = raw(both, token=tok)
        check("...and ?ids= leaves the identity document's report out",
              st == 200 and b"board_minutes" in body and b'"Individual"' not in body and b"cpr_card_scan" not in body,
              f"{st} {body[:160]!r}")

    print("\n-- 8b. d-r2-2: an RBAC directory outage is the posture's own refusal, never a role verdict --")
    st, ps = call("GET", "/counterparty/api/governance/rbac/posture", actor="ops.admin")
    if st != 200 or not isinstance(ps, dict) or ps.get("simulateOutage") is None:
        check("counterparty-service's RBAC posture and its test-only outage switch are readable", False, f"{st} {dumps(ps)}")
    elif ps.get("failClosed") is not True:
        print("  NOTE  the stack's RBAC posture is not FAIL-CLOSED; the outage case is not run")
    else:
        state["outage"] = True
        st, sim = call("POST", "/counterparty/api/governance/rbac/_simulate-outage", {"enabled": True}, actor="ops.admin")
        on = check("counterparty-service's test-only ACTOR_ROLE outage is switched on (run-all.sh enables the switch)",
                   st == 200 and isinstance(sim, dict) and sim.get("simulateOutage") is True, f"{st} {dumps(sim)}")
        try:
            if on:
                posture = "ACTOR_ROLE directory is unavailable"
                st, b = call("GET", f"{path}/meta", actor="rm.user")
                check("a maintainer's read of the identity document during the outage: the posture's 403, not 'holds neither'",
                      st == 403 and posture in msg(b) and "holds neither" not in msg(b), f"{st} {msg(b)[:200]}")
                st, b = call("GET", f"{DOCS}?subjectRef={q(ref_a)}", actor="rm.user")
                check("...a listing that holds identity documents is refused with the posture's reason, never answered "
                      "with them silently left out", st == 403 and posture in msg(b), f"{st} {msg(b)[:200]} {dumps(b, 160)}")
                st, b = call("GET", f"{DOCS}/integrity?subjectRef={q(ref_a)}", actor="rm.user")
                check("...the integrity listing likewise", st == 403 and posture in msg(b), f"{st} {msg(b)[:200]}")
                st, b = call("GET", f"{DOCS}?subjectType=COUNTERPARTY&subjectRef={q(cp2['reference'])}", actor="rm.user")
                check("...another subject type's listing reads no directory and is unchanged (200, its document listed)",
                      st == 200 and any(d.get("id") == other["id"] for d in b or []), f"{st} {dumps(b, 160)}")
        finally:
            call("POST", "/counterparty/api/governance/rbac/_simulate-outage", {"enabled": False}, actor="ops.admin")
            state["outage"] = False
        st, b = call("GET", f"{path}/meta", actor="rm.user")
        check("the outage switched off, the maintainer reads the identity document again (200)", st == 200, f"{st} {msg(b)[:160]}")

    print("\n-- 9. d-correctness-4: one SOFT person rule, two failing guarantors, one exception --")
    cp_e = make_cp("PvElig", IN, "IN", "INR")
    for nm in ("Elder One", "Elder Two"):
        link(cp_e, register(person(nm, dob="1960-01-01"))["reference"])
    ref_deal = deal(cp_e)
    policy = {"label": "Lane D privacy-suite guarantor age (SOFT)", "priority": 1, "scope": {"schemes": [SCHEME]},
              "rules": [{"id": "PV_G_AGE", "label": "Guarantor at most 30 at maturity", "severity": "SOFT",
                         "applies": "GUARANTOR", "fact": "ageAtMaturityYears", "op": "LTE", "value": 30}],
              "illustrative": True, "active": True}
    must(*master("ELIGIBILITY_POLICY", POLICY_KEY, policy, jurisdiction=IN), "activate the SOFT person policy")
    state["policy"] = policy
    ev = must(*call("POST", f"/origination/api/applications/{ref_deal}/eligibility/evaluate", actor="rm.user"), "evaluate")
    res = ev.get("results") or {}
    failed = [r for r in res.get("rules") or [] if r.get("id") == "PV_G_AGE" and r.get("status") != "PASS"]
    soft = res.get("softExceptions", ev.get("softExceptions"))
    check("both guarantors fail the rule (one result per person)", len(failed) >= 2, dumps(res.get("rules")))
    check("...and the rule is ONE soft exception, not one per person", soft == ["PV_G_AGE"], dumps(soft))

    print("\n-- 10. erasure carried out: the individual rules shortened to 0 days for this run --")
    shipped = {}
    for cat in IND_CATS:
        _, r = call("GET", f"/config/api/masters/RETENTION_RULE/{cat}", actor="dpo.officer")
        shipped[cat] = (r or {}).get("payload")
    if not all(shipped.values()):
        check("the three individual retention rules are on the stack", False, dumps(shipped))
        return
    state["rules"] = shipped
    for cat, p in shipped.items():
        # The validator never lets a rule act inside its own obligation (minimumRetentionDays is at least 1 and at
        # most retainForDays), so a 0-day run drops the obligation for this run; cleanup restores the shipped rule.
        short = {k: v for k, v in dict(p, retainForDays=0).items() if k != "obligation"}
        st, _ = master("RETENTION_RULE", cat, short)
        check(f"{cat} retained 0 days for this run (maker-checker; restored on exit)", st == 200, str(st))
    cp_h = make_cp("PvGone")
    ph = person("Hamad Erased")
    ref_h = register(ph)["reference"]
    role_h = link(cp_h, ref_h)
    cp_h2 = make_cp("PvGoneToo")
    role_h2 = link(cp_h2, ref_h)       # left ACTIVE (never ended, no reason) on a counterparty closed below
    doc_h = upload(ref_h, "id_card.txt", f"Identity card scan placeholder for {ref_h}".encode())
    c_h = manual(ref_h, doc_h["id"])
    end_role(cp_h, role_h["roleId"], MARK_ROLE_H)
    close(cp_h)
    close(cp_h2)
    st, er_h = dsr("ERASURE", ph["fullName"], {"INDIVIDUAL_REF": ref_h})
    er_h = must(st, er_h, "register the person's ERASURE")
    asm_h = assessment(er_h["id"])
    check("every row of the person is ERASABLE (both their counterparties closed, the obligation run)",
          all(cp_rows(asm_h, ref_h, c) and all(r.get("verdict") == "ERASABLE" for r in cp_rows(asm_h, ref_h, c)) for c in IND_CATS)
          and asm_h.get("refused") == 0, dumps(asm_h, 600))
    must(*call("POST", f"{PRIV}/requests/{er_h['id']}/erasure", actor="dpo.officer"), "propose the erasure")
    st, done = call("POST", f"{PRIV}/requests/{er_h['id']}/erasure/approve", {"note": "obligation run; erase"}, actor="dpo.checker")
    res_h = (done or {}).get("erasureResult") or {}
    cps = [s for s in res_h.get("services") or [] if s.get("service") == "counterparty-service"]
    check("a second person approves: the person's rows are anonymised by the hub, for the person's subject",
          st == 200 and res_h.get("applied", 0) >= 3 and res_h.get("refused") == 0 and cps
          and all(s.get("subjectRef") == ref_h for s in cps), f"{st} {dumps(done, 600)}")
    h_now = read(ref_h)
    check("the person reads anonymised", h_now.get("anonymised") is True and ph["fullName"] not in json.dumps(h_now),
          dumps(h_now, 300))
    r_act = next((r for r in h_now.get("roles") or [] if r.get("roleId") == role_h2["roleId"]), None)
    check("d-r2-4: the role that never ended reads no end reason after the erasure (never '[ANONYMISED]')",
          r_act is not None and r_act.get("endedAt") is None and r_act.get("endReason") is None, dumps(r_act))
    s = idv(ref_h)
    check("d-correctness-2: their pending check reads STALE, saying the person was anonymised",
          s.get("state") == "STALE" and "anonymised" in str(s.get("stateReason")), dumps(s))
    st, b = decide(ref_h, c_h["id"], "verify")
    check("...and cannot be verified: 409 INDIVIDUAL_ANONYMISED", st == 409 and "INDIVIDUAL_ANONYMISED" in msg(b),
          f"{st} {msg(b)[:200]}")
    hc = next((x for x in history(ref_h) if x.get("id") == c_h["id"]), {})
    check("...it stays PENDING_REVIEW, never read as taken on an unchanged identity",
          hc.get("status") == "PENDING_REVIEW" and hc.get("identityUnchanged") is False, dumps(hc))
    st, acc_h = dsr("ACCESS", ph["fullName"], {"INDIVIDUAL_REF": ref_h})
    acc_h = must(st, acc_h, "ACCESS for the erased person")
    _, ex_h = call("GET", f"{PRIV}/requests/{acc_h['id']}/export", actor="dpo.officer")
    check("d-privacy-6: the role's end reason was anonymised with the rest",
          export_rows(ex_h, "INDIVIDUAL_ROLES") and all(r.get("end_reason") == "[ANONYMISED]" for r in export_rows(ex_h, "INDIVIDUAL_ROLES"))
          # the request header names the data subject by design (the DSR's subjectName); the rows must not
          and MARK_ROLE_H not in json.dumps(ex_h) and ph["fullName"] not in json.dumps((ex_h or {}).get("services")),
          dumps((ex_h or {}).get("services"), 500))
    complete(acc_h["id"], "FULFILLED", "export sent by secure mail")
    st, b = complete(er_h["id"], "FULFILLED", "the person's identity, checks and role reasons anonymised")
    check("the erasure is then recorded FULFILLED (nothing of the person refused)",
          st == 200 and b.get("outcome") == "FULFILLED", f"{st} {msg(b)[:200]}")

    # review d-privacy-1 (w4): a candidate absorbed into a person who is later erased never ties the source back to them
    cp_k = make_cp("PvAbsorb")
    must(*call("PUT", f"/counterparty/api/counterparties/{cp_k['id']}/profile", {
        "incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM",
        "keyPersons": [{"personType": "DIRECTOR", "name": f"Khalid Absorbed {SUF}", "designation": "DIRECTOR"}]}),
         "a profile naming a key person")
    pk = person("Khalid Absorbed")
    ref_k = register(pk)["reference"]
    _, lk = call("GET", f"{IND}/candidates?counterpartyId={cp_k['id']}")
    kc = next((c for c in (lk or {}).get("candidates") or [] if c.get("sourceKind") == "PROFILE_KEY_PERSON"), None)
    st, b = call("POST", f"{IND}/candidates/absorb", {
        "counterpartyId": cp_k["id"], "sourceKind": "PROFILE_KEY_PERSON", "sourceKey": (kc or {}).get("sourceKey"),
        "individualRef": ref_k, "role": "KEY_PERSON", "designation": "DIRECTOR"}) if kc else (0, None)
    check("a profile key person absorbed into a registered person (LINKED)",
          st == 200 and (b or {}).get("state") == "LINKED" and b.get("individualRef") == ref_k, f"{st} {dumps(b)}")
    linked_ev = [e for e in trail(ref_k) if e.get("eventType") == "INDIVIDUAL_CANDIDATE_LINKED"]
    check("...the person's INDIVIDUAL_CANDIDATE_LINKED event carries no sourceKey (the trail is never in G3 scope)",
          linked_ev and all("sourceKey" not in (e.get("detail") or {}) for e in linked_ev)
          and (kc or {}).get("sourceKey", "-") not in json.dumps(linked_ev), dumps(linked_ev))
    close(cp_k)
    st, er_k = dsr("ERASURE", pk["fullName"], {"INDIVIDUAL_REF": ref_k})
    er_k = must(st, er_k, "register the absorbed person's ERASURE")
    must(*call("POST", f"{PRIV}/requests/{er_k['id']}/erasure", actor="dpo.officer"), "propose the erasure")
    st, done = call("POST", f"{PRIV}/requests/{er_k['id']}/erasure/approve", {"note": "obligation run; erase"},
                    actor="dpo.checker")
    k_now = read(ref_k)
    check("...a second person approves: the absorbed person reads anonymised", st == 200
          and k_now.get("anonymised") is True, f"{st} {dumps(k_now, 300)}")
    _, lk2 = call("GET", f"{IND}/candidates?counterpartyId={cp_k['id']}")
    kc2 = next((c for c in (lk2 or {}).get("candidates") or [] if c.get("sourceKey") == (kc or {}).get("sourceKey")), {})
    check("the candidate still reads LINKED, flagged personAnonymised, with the reference, role and role id withheld",
          kc2.get("state") == "LINKED" and kc2.get("personAnonymised") is True and kc2.get("individualRef") is None
          and kc2.get("roleId") is None and kc2.get("role") is None and ref_k not in json.dumps(lk2), dumps(kc2))
    if er_k.get("id"):
        complete(er_k["id"], "PARTIALLY_FULFILLED" if ((done or {}).get("erasureResult") or {}).get("refused") else "FULFILLED",
                 "the absorbed person's identity anonymised")

    cp_j = make_cp("PvLitig")
    pj = person("Jamal Held")
    ref_j = register(pj)["reference"]
    link(cp_j, ref_j)
    close(cp_j)
    st, er_j = dsr("ERASURE", pj["fullName"], {"INDIVIDUAL_REF": ref_j})
    er_j = must(st, er_j, "register the second person's ERASURE")
    asm_j = assessment(er_j["id"])
    check("erasable when proposed", asm_j.get("erasable", 0) >= 2 and asm_j.get("refused") == 0, dumps(asm_j, 400))
    must(*call("POST", f"{PRIV}/requests/{er_j['id']}/erasure", actor="dpo.officer"), "propose the erasure")
    hk3 = f"LH-PV3-{SUF}"
    state["holds"].append((hk3, cp_j["reference"]))
    must(*hold(hk3, cp_j["reference"]), "a hold placed on the person's counterparty AFTER the proposal")
    st, done = call("POST", f"{PRIV}/requests/{er_j['id']}/erasure/approve", {"note": "erase"}, actor="dpo.checker")
    res_j = (done or {}).get("erasureResult") or {}
    check("d-privacy-2: the executor's re-check refuses every row under the counterparty's hold, nothing applied",
          st == 200 and res_j.get("applied") == 0 and res_j.get("refused", 0) >= 2
          and "LEGAL_HOLD" in json.dumps(res_j) and hk3 in json.dumps(res_j), f"{st} {dumps(done, 600)}")
    j_now = read(ref_j)
    check("...the person is untouched", j_now.get("anonymised") is False and j_now.get("fullName") == pj["fullName"], dumps(j_now, 200))
    st, b = complete(er_j["id"], "FULFILLED", "erased")
    check("...and the request cannot be recorded FULFILLED (409)", st == 409 and "ERASURE_REFUSED_IN_PART" in msg(b),
          f"{st} {msg(b)[:200]}")
    must(*complete(er_j["id"], "REFUSED", "under legal hold for the recovery suit"), "record REFUSED")

    print("\n-- 11. the live counterparty --")
    check("the live counterparty's master and UBO graph are byte-identical across every act", cp_snapshot(cp2) == snap_live, "")


def deal(cp, tenor=36):
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": IN, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000,
        "currency": "INR", "tenorMonths": tenor, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 32_000_000, "secured": True, "scheme": SCHEME}, actor="rm.user"), "application")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": K.periods()}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    return ref


def api_client_token(state):
    """A registered API client holding the grantable documents scopes (client credentials): the listing itself and
    everything under it (a trailing ** is one or more segments, so it does not cover the bare listing path)."""
    payload = {"name": f"E2E archive integration {SUF}", "owner": CLIENT_OWNER,
               "scopes": ["GET /counterparty/api/documents", "GET /counterparty/api/documents/**"], "rateTier": "STANDARD",
               "expiresAt": (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "purpose": "e2e_individuals_privacy: an archive integration that must not read identity documents"}
    st, _ = master("API_CLIENT", CLIENT_ID, payload)
    if not check("an API client with the grantable documents scopes is registered (maker-checker)", st == 200, str(st)):
        return None
    state["client"] = True
    st, b = call("POST", f"/config/api/api-clients/{CLIENT_ID}/secret", actor=CLIENT_OWNER)
    secret = (b or {}).get("clientSecret") if st == 200 else None
    if not check("...its owner receives the secret", bool(secret), f"{st} {msg(b)[:160]}"):
        return None
    data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
    req = urllib.request.Request(K.GW + "/auth/token", data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{CLIENT_ID}:{secret}".encode()).decode())
    tok = None
    for _ in range(20):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                tok = json.loads(r.read().decode()).get("access_token")
                break
        except urllib.error.HTTPError:
            time.sleep(2)
    check("...and mints a client-credentials token", bool(tok), "")
    return tok


def poll_admitted(path, tok, seconds=45):
    """The gateway admits a new client once its registry has refreshed: wait while the answer is 401."""
    end = time.time() + seconds
    st, body = raw(path, token=tok)
    while st == 401 and time.time() < end:
        time.sleep(2)
        st, body = raw(path, token=tok)
    return st, body


def cleanup(state):
    if state.get("outage"):
        st, _ = call("POST", "/counterparty/api/governance/rbac/_simulate-outage", {"enabled": False}, actor="ops.admin")
        check("cleanup: counterparty-service's simulated RBAC outage switched off", st == 200, str(st))
    for key, ref in state.get("holds") or []:
        st, _ = hold(key, ref, active=False)
        check(f"cleanup: legal hold {key} released", st == 200, str(st))
    for cat, p in (state.get("rules") or {}).items():
        st, _ = master("RETENTION_RULE", cat, p)
        check(f"cleanup: RETENTION_RULE {cat} restored to the payload it had", st == 200, str(st))
    if state.get("policy"):
        st, _ = master("ELIGIBILITY_POLICY", POLICY_KEY, dict(state["policy"], active=False), jurisdiction=IN)
        check("cleanup: the SOFT person policy deactivated", st == 200, str(st))
    if state.get("client"):
        st, b = call("POST", f"/config/api/api-clients/{CLIENT_ID}/revoke", {"reason": "e2e_individuals_privacy: done"},
                     actor=CLIENT_OWNER)
        check("cleanup: the API client revoked", st == 200, f"{st} {msg(b)[:160]}")


def main():
    print(f"== e2e_individuals_privacy: Theme P review fixes — erasure, holds, export scope, ID&V, documents (gateway {K.GW}) ==")
    state = {"holds": []}
    try:
        run(state)
    except K.Abort as e:
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        cleanup(state)
    sys.exit(K.summary("e2e_individuals_privacy"))


if __name__ == "__main__":
    main()
