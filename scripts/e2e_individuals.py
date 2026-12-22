#!/usr/bin/env python3
"""
Theme P — individuals (business owners, guarantors, key persons), a thin slice end to end (counterparty-service
/api/individuals, the external data hub's BH_EKYC domain, H.1 per-person eligibility in origination, G3).

Through the gateway on the shared stack, with the contract stub scripts/external_data_stub.py on an OS-assigned port:

  1. register: X-Actor 400; a SERVICE / AI principal 403; a role without individual-maintain 403; a mis-shaped ID 400
     with the value never echoed;
  2. reads are a person's: a SERVICE principal is 403 on the counterparty's people; a credit officer gets no date of
     birth, the RM does; no list carries it;
  3. one person per identity: a re-registration (any spacing / case) is 409 naming the existing reference; twenty in
     parallel give one success and 19 x 409; the three KeyedLock namespaces are listed;
  4. roles: a UBO names a node of the current graph (409 otherwise) and quotes its share verbatim from the graph read;
     a KEY_PERSON with an unknown PERSON_TYPE code or BENEFICIAL_OWNER is 400; one person linked to a BH-CBB and an
     IN-RBI counterparty; a duplicate active link 409; an ended role kept;
  5. manual ID&V: the recorder verifying 403, a non-person 403, another person VERIFIED; an EICAR document 409 with
     nothing recorded, another subject's document 409; a corrected date of birth makes the check STALE (verify 409);
  6. online ID&V on BH_EKYC: pointed at the stub but unapproved 409 naming the approval gate with zero stub hits,
     audited, state unchanged; MATCH -> PENDING_REVIEW pinning record / call / evidence, the requester's verify 403,
     another person's VERIFIED; two CPRs ending in the same three digits under ONE fixed provider reference each pin
     their own record and call, the first unchanged (its record SUPERSEDED, still pinned); adverse -> NO_MATCH; down ->
     502, nothing moves; the IN-RBI counterparty 409;
  7. the facts door: X-Actor 400; an RM, an AI agent and another service 403; origination 200 with no name / ID / date
     of birth; an API_CLIENT asking for the person register is refused (400);
  8. eligibility under a scheme-scoped policy with person rules: an unknown person fact / applies 400; no guarantor
     INCOMPLETE; an unverified guarantor INCOMPLETE and routing 409 ELIGIBILITY_NOT_MET with nothing written; a guarantor
     too old at maturity NOT_ELIGIBLE with the decline code; verified and in age the deal routes; people named by
     reference only; a stable fingerprint; a policy without person rules unchanged by linking people;
  9. G3: the inventory lists both categories, the export shows the masked ID only, erasing a person of a live
     counterparty is REFUSED;
 10. no clear national ID in any response, audit event, hub call or record, nor at rest (read from the live
     counterparty.db; SKIPPED, and said, when the file is not reachable);
 11. the counterparty masters, the UBO graph and the deal's rating / pricing / capital are byte-identical across every
     person act.
On exit the suite deactivates its policies and puts STUB_BH_EKYC back as it found it (unapproved, no base URL).
"""
import base64
import concurrent.futures
import datetime
import hashlib
import json
import os
import random
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import check, must, msg, q, canon, SUF  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COUNTERPARTY_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "counterparty.db")
IND = "/counterparty/api/individuals"
PRIV = "/counterparty/api/privacy"
XD = "/counterparty/api/external-data"
BH, IN = "BH-CBB", "IN-RBI"
SCHEME, SCHEME_NP = f"PI{SUF}", f"PN{SUF}"
KEY, KEY_NP = f"LANE_D_PI_{SUF}", f"LANE_D_PN_{SUF}"
TODAY = datetime.date.today()
AI_AGENT = f"ai.individuals.{SUF}"
RESPONSES = []          # every response body the suite received (the "no clear ID anywhere" sweep)
CLEAR = []              # every clear national ID the suite sent
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def call(method, path, body=None, actor="rm.user", timeout=120):
    st, b = K.call(method, path, body, actor=actor, timeout=timeout)
    RESPONSES.append(json.dumps(b, default=str) if not isinstance(b, str) else b)
    return st, b


def pan():
    """A PAN-shaped identifier (illustrative): five letters, four digits, a letter."""
    v = "ABCP" + random.choice("ABCDEFGHJK") + str(random.randint(1000, 9999)) + random.choice("FGHJK")
    CLEAR.append(v)
    return v


def cpr(tail=None):
    """A nine-digit CPR (illustrative), optionally ending in the given three digits."""
    head = str(random.randint(10_000_000, 99_999_999))
    v = (head[:6] + tail) if tail else (head + str(random.randint(0, 9)))
    CLEAR.append(v)
    return v


def person(name, nid, id_type="CPR", country="BH", nationality="BH", dob="1978-05-14", expiry="2031-06-30"):
    return {"fullName": f"{name} {SUF}", "idType": id_type, "issuingCountry": country, "nationalId": nid,
            "nationality": nationality, "dateOfBirth": dob, "idExpiry": expiry}


def register(p, actor="rm.user"):
    return must(*call("POST", IND, p, actor=actor), f"register {p['fullName']}")


def link(cp, ref, role, actor="rm.user", **kw):
    body = {"individualRef": ref, "role": role}
    body.update(kw)
    return call("POST", f"/counterparty/api/counterparties/{cp['id']}/individuals", body, actor=actor)


def read(ref, actor="rm.user"):
    return must(*call("GET", f"{IND}/{ref}", actor=actor), f"read {ref}")


def state(ref):
    return (read(ref).get("idv") or {}).get("state")


def history(ref, actor="compliance.officer"):
    return must(*call("GET", f"{IND}/{ref}/idv", actor=actor), f"history {ref}")


def checks_of(ref):
    h = history(ref)
    return h.get("checks") if isinstance(h, dict) else h


def upload(ref, name, text, subject_type="Individual"):
    body = {"subjectType": subject_type, "subjectRef": ref, "filename": name, "contentType": "text/plain",
            "contentBase64": base64.b64encode(text.encode()).decode()}
    return call("POST", "/counterparty/api/documents", body, actor="analyst.user")


def manual(ref, doc_id, kind="ID_CARD", actor="analyst.user"):
    return call("POST", f"{IND}/{ref}/idv/manual", {"documentId": doc_id, "documentKind": kind}, actor=actor)


def online(ref, cp, actor="analyst.user"):
    return call("POST", f"{IND}/{ref}/idv/online", {"counterpartyId": cp["id"]}, actor=actor)


def decide(ref, check_id, verb="verify", actor="compliance.officer", reason="CPR card seen against the original"):
    return call("POST", f"{IND}/{ref}/idv/{check_id}/{verb}", {"reason": reason}, actor=actor)


def master(mtype, key, payload, jurisdiction=None, maker="config.admin", checker="config.checker"):
    body = {"recordKey": key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    st, rec = call("POST", f"/config/api/masters/{mtype}", body, actor=maker)
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor=checker)


def make_cp(tag, jur, country, ccy, reg):
    body = {"legalName": f"{tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": reg, "jurisdiction": jur,
            "segment": "SME", "sector": "STEEL", "country": country, "presentationCurrency": ccy,
            "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False, "rmId": "rm.user"}
    return must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"counterparty {tag}")


def cp_snapshot(cp):
    _, c = call("GET", f"/counterparty/api/counterparties/{cp['id']}")
    _, g = call("GET", f"/counterparty/api/counterparties/{cp['id']}/ubo/graph")
    c = dict(c or {})
    c.pop("lastActivityAt", None)
    c.pop("updatedAt", None)
    return canon({"master": c, "graph": {k: (g or {}).get(k) for k in ("nodes", "edges")}})


def deal(cp, scheme, tenor=36):
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": IN, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000,
        "currency": "INR", "tenorMonths": tenor, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 32_000_000, "secured": True, "scheme": scheme}, actor="rm.user"), "application")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": K.periods()}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    return ref


def evaluate(ref):
    return must(*call("POST", f"/origination/api/applications/{ref}/eligibility/evaluate", actor="rm.user"), f"evaluate {ref}")


def person_policy(active=True, rules=None):
    return {"label": "Lane D guarantor eligibility", "priority": 1, "scope": {"schemes": [SCHEME]},
            "rules": rules or [
                {"id": "G_IDV", "label": "Guarantor identity verified", "severity": "HARD", "applies": "GUARANTOR",
                 "fact": "idvVerified", "op": "TRUE", "reasonCode": "DR_KYC_INCOMPLETE"},
                {"id": "G_AGE", "label": "Guarantor at most 70 at maturity", "severity": "HARD", "applies": "GUARANTOR",
                 "fact": "ageAtMaturityYears", "op": "LTE", "value": 70, "reasonCode": "DR_ELIGIBILITY"},
                {"id": "MAX_AMOUNT", "label": "Within 60m", "severity": "HARD", "fact": "requestedAmount", "op": "LTE",
                 "value": 60_000_000, "reasonCode": "DR_ELIGIBILITY"}],
            "illustrative": True, "active": active}


def plain_policy(active=True):
    return {"label": "Lane D deal-only eligibility", "priority": 1, "scope": {"schemes": [SCHEME_NP]},
            "rules": [{"id": "MAX_AMOUNT", "label": "Within 60m", "severity": "HARD", "fact": "requestedAmount",
                       "op": "LTE", "value": 60_000_000, "reasonCode": "DR_ELIGIBILITY"}],
            "illustrative": True, "active": active}


def verify_manually(ref):
    st, doc = upload(ref, "id_card.txt", f"Identity card scan placeholder for {ref}")
    doc = must(st, doc, f"store an ID document for {ref}")
    c = must(*manual(ref, doc["id"]), f"manual check {ref}")
    return must(*decide(ref, c["id"]), f"verify {ref}")


# ---------------------------------------------------------------- the suite

def run(stub, state_):
    K.seed_actor(AI_AGENT, "Individuals agent (regression)", ["AI_AGENT", "RM"])
    K.invalidate_rbac()
    reg_base = int(SUF[-5:])
    cp_bh = make_cp("BhPeople", BH, "BH", "BHD", f"{reg_base % 99999 + 1}-4")
    cp_in = make_cp("InPeople", IN, "IN", "INR", f"KNIND{SUF}")
    snaps = {"bh": cp_snapshot(cp_bh), "in": cp_snapshot(cp_in)}

    print("\n-- 1. register: the gates --")
    p1 = person("Fatima Al Mansoori", cpr())
    st, b = call("POST", IND, p1, actor=None)
    check("no X-Actor -> 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = call("POST", IND, p1, actor="system.decision-service")
    check("a SERVICE principal -> 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = call("POST", IND, p1, actor=AI_AGENT)
    check("an AI agent (holding RM) -> 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = call("POST", IND, p1, actor="credit.officer")
    check("a role without individual-maintain (credit officer) -> 403", st == 403, f"{st} {msg(b)[:200]}")
    bad = "12AB34"
    st, b = call("POST", IND, dict(p1, nationalId=bad), actor="rm.user")
    check("a mis-shaped CPR -> 400, the value not echoed", st == 400 and bad not in msg(b) and "nationalId" in msg(b),
          f"{st} {msg(b)[:200]}")
    a = register(p1)
    ref_a = a["reference"]
    check("registered IND-<8>, the ID masked to its last three, ID&V NONE",
          ref_a.startswith("IND-") and len(ref_a) == 12 and a.get("nationalIdMasked", "").endswith(p1["nationalId"][-3:])
          and p1["nationalId"] not in json.dumps(a) and (a.get("idv") or {}).get("state") == "NONE", json.dumps(a)[:300])

    print("\n-- 2. reads are a person's --")
    st, b = call("GET", f"{IND}/{ref_a}", actor=None)
    check("a read with no X-Actor -> 400", st == 400, f"{st}")
    st, b = call("GET", f"{IND}/{ref_a}", actor="system.decision-service")
    check("a SERVICE principal reading a person -> 403", st == 403, f"{st}")
    co = read(ref_a, actor="credit.officer")
    check("a credit officer (neither action) gets no dateOfBirth, only dateOfBirthStated",
          "dateOfBirth" not in co and co.get("dateOfBirthStated") is True, json.dumps(co)[:300])
    rm = read(ref_a, actor="rm.user")
    check("the RM (individual-maintain) gets the dateOfBirth", rm.get("dateOfBirth") == p1["dateOfBirth"], json.dumps(rm)[:300])

    print("\n-- 3. one person per identity --")
    st, b = call("POST", IND, dict(p1, nationalId=" " + p1["nationalId"] + " ", fullName="Fatima A."), actor="rm.user")
    check("a second registration of the same CPR (spacing) -> 409 INDIVIDUAL_ALREADY_REGISTERED naming the reference",
          st == 409 and "INDIVIDUAL_ALREADY_REGISTERED" in msg(b) and ref_a in msg(b) and p1["nationalId"] not in msg(b),
          f"{st} {msg(b)[:200]}")
    pnum = f"{random.randint(10, 99)}{random.randint(1000, 9999)}c"
    pp = person("Passport Holder", "ab" + pnum, id_type="PASSPORT", country="GB", nationality="GB")
    CLEAR.append(("AB" + pnum).upper())
    pref = register(pp)["reference"]
    st, b = call("POST", IND, dict(pp, nationalId="AB " + pnum[:4] + " " + pnum[4:].upper()), actor="rm.user")
    check("...and a passport in other case / spacing -> 409 naming it", st == 409 and pref in msg(b), f"{st} {msg(b)[:200]}")
    race = person("Race Person", cpr())

    def reg_once(_):
        return K.call("POST", IND, race, actor="rm.user")
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        outs = list(ex.map(reg_once, range(20)))
    for s_, b_ in outs:
        RESPONSES.append(json.dumps(b_, default=str))
    codes = sorted(s_ for s_, _ in outs)
    check("twenty parallel registrations of one identity: one success and 19 x 409",
          codes.count(200) == 1 and codes.count(409) == 19, str(codes))
    _, db = call("GET", "/counterparty/api/schema/database", actor=None)
    ns = set((db or {}).get("keyedLockNamespaces") or [])
    check("the schema read lists the three KeyedLock namespaces",
          {"individual-identity", "individual-role", "individual-idv"} <= ns, str(sorted(ns)))

    print("\n-- 4. roles --")
    st, b = link(cp_bh, ref_a, "UBO", uboNodeKey="P1")
    check("a UBO naming a node not in the current graph -> 409", st == 409 and "INDIVIDUAL_UBO_NODE_NOT_IN_GRAPH" in msg(b),
          f"{st} {msg(b)[:200]}")
    must(*call("POST", f"/counterparty/api/counterparties/{cp_bh['id']}/ubo", {
        "nodes": [{"key": "ROOT", "name": cp_bh["legalName"], "type": "ROOT", "country": "BH", "confidence": 1.0},
                  {"key": "P1", "name": p1["fullName"], "type": "PERSON", "country": "BH", "confidence": 0.95}],
        "edges": [{"parent": "P1", "child": "ROOT", "ownershipPct": 0.6}]}, actor="compliance.officer"), "UBO graph")
    snaps["bh"] = cp_snapshot(cp_bh)
    ubo = must(*link(cp_bh, ref_a, "UBO", uboNodeKey="P1"), "link UBO")
    _, graph = call("GET", f"/counterparty/api/counterparties/{cp_bh['id']}/ubo/graph")
    node = next((n for n in (graph or {}).get("nodes") or [] if n.get("key") == "P1" or n.get("nodeKey") == "P1"), {})
    check("the UBO's share is quoted verbatim from the graph read",
          ubo.get("uboShareStated") is True and node.get("effectiveOwnership") is not None
          and ubo.get("uboEffectiveOwnership") == node.get("effectiveOwnership"), f"{json.dumps(ubo)[:300]} {json.dumps(node)[:200]}")
    st, b = link(cp_bh, ref_a, "KEY_PERSON", designation="WIZARD")
    check("a KEY_PERSON with an unknown PERSON_TYPE code -> 400", st == 400 and "PERSON_TYPE" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = link(cp_bh, ref_a, "KEY_PERSON", designation="BENEFICIAL_OWNER")
    check("a KEY_PERSON designated BENEFICIAL_OWNER -> 400 (that is the UBO role)", st == 400 and "BENEFICIAL_OWNER" in msg(b),
          f"{st} {msg(b)[:200]}")
    kp = must(*link(cp_bh, ref_a, "KEY_PERSON", designation="DIRECTOR"), "link KEY_PERSON")
    st, b = link(cp_bh, ref_a, "KEY_PERSON", designation="DIRECTOR")
    check("a duplicate active link -> 409", st == 409 and "INDIVIDUAL_ROLE_ALREADY_ACTIVE" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = call("POST", f"/counterparty/api/counterparties/{cp_bh['id']}/individuals/roles/{kp['roleId']}/end", {"reason": ""})
    check("ending a role needs a reason (400)", st == 400, f"{st}")
    ended = must(*call("POST", f"/counterparty/api/counterparties/{cp_bh['id']}/individuals/roles/{kp['roleId']}/end",
                       {"reason": "Resigned from the board"}), "end role")
    check("an ended role stamps who, when and why", ended.get("active") is False and ended.get("endedBy") == "rm.user"
          and ended.get("endReason") == "Resigned from the board" and ended.get("endedAt"), json.dumps(ended)[:300])
    g_in = must(*link(cp_in, ref_a, "GUARANTOR"), "link the same person as a guarantor in IN-RBI")
    check("one person is linked to a BH-CBB and an IN-RBI counterparty (one record, two links)",
          g_in.get("individualRef") == ref_a and len(read(ref_a).get("roles") or []) >= 3, json.dumps(g_in)[:200])
    st, lst = call("GET", f"/counterparty/api/counterparties/{cp_bh['id']}/individuals", actor="system.origination-service")
    check("a SERVICE principal is 403 on the counterparty's people", st == 403, f"{st}")
    lst = must(*call("GET", f"/counterparty/api/counterparties/{cp_bh['id']}/individuals", actor="rm.user"), "list people")
    check("the list keeps the ended role and carries no date of birth",
          any(r.get("roleId") == kp["roleId"] and r.get("active") is False for r in lst)
          and "dateOfBirth\"" not in json.dumps(lst).replace("dateOfBirthStated", ""), json.dumps(lst)[:400])

    print("\n-- 5. manual ID&V --")
    st, doc = upload(ref_a, "cpr_card.txt", f"CPR card for {ref_a}: front and back seen")
    doc = must(st, doc, "store the ID document")
    n_before = len(checks_of(ref_a) or [])
    st, eic = upload(ref_a, "eicar.txt", EICAR)
    if st == 200 and eic.get("id"):
        st2, b = manual(ref_a, eic["id"])
        check("an EICAR document -> 409, nothing recorded", st2 == 409 and len(checks_of(ref_a) or []) == n_before,
              f"{st2} {msg(b)[:200]}")
    else:
        check("an EICAR document is refused (409 at the store or at the check), nothing recorded",
              st == 409 and len(checks_of(ref_a) or []) == n_before, f"{st} {msg(eic)[:200]}")
    st, other = upload(pref, "passport.txt", "Passport bio page placeholder")
    other = must(st, other, "another person's document")
    st, b = manual(ref_a, other["id"])
    check("a document stored for another subject -> 409", st == 409 and "OTHER_SUBJECT" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = manual(ref_a, doc["id"], actor="credit.officer")
    check("recording a check needs individual-maintain (403)", st == 403, f"{st}")
    # the recorder holds individual-idv-verify too, so the 403 below can only come from segregation of duties
    c1 = must(*manual(ref_a, doc["id"], actor="compliance.officer"), "record manual check")
    check("the manual check is PENDING_REVIEW, the state PENDING", c1.get("status") == "PENDING_REVIEW" and state(ref_a) == "PENDING",
          json.dumps(c1)[:300])
    st, b = decide(ref_a, c1["id"], actor="compliance.officer")
    check("the recorder verifying (who holds the verify role) -> 403 naming segregation of duties",
          st == 403 and "recorded or requested" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = decide(ref_a, c1["id"], actor="system.decision-service")
    check("a non-person verifying -> 403", st == 403, f"{st}")
    st, b = decide(ref_a, c1["id"], actor="credit.officer")
    check("a role without individual-idv-verify -> 403", st == 403, f"{st}")
    v1 = must(*decide(ref_a, c1["id"], actor="credit.ops"), "verify manual")
    exp_until = min(TODAY + datetime.timedelta(days=365), datetime.date.fromisoformat(p1["idExpiry"])).isoformat()
    check("another person's verify -> VERIFIED, valid until min(today + 365, the ID expiry)",
          v1.get("status") == "VERIFIED" and (v1.get("validUntil") or "")[:10] == exp_until and state(ref_a) == "VERIFIED",
          json.dumps(v1)[:300])
    p2 = person("Khalid Bin Saeed", cpr())
    ref_b2 = register(p2)["reference"]
    st, d2 = upload(ref_b2, "cpr.txt", "CPR card placeholder")
    c2 = must(*manual(ref_b2, must(st, d2, "doc")["id"]), "manual check 2")
    must(*call("PUT", f"{IND}/{ref_b2}", {"dateOfBirth": "1979-05-14", "reason": "Date of birth mis-keyed"}), "correct DOB")
    check("correcting the date of birth makes the check STALE", state(ref_b2) == "STALE", state(ref_b2))
    st, b = decide(ref_b2, c2["id"])
    check("...and verifying it is then 409 INDIVIDUAL_IDV_STALE", st == 409 and "INDIVIDUAL_IDV_STALE" in msg(b), f"{st} {msg(b)[:200]}")

    print("\n-- 6. online ID&V (BH_EKYC through the hub) --")
    st, rec = call("GET", "/config/api/masters/EXTERNAL_DATA_PROVIDER/STUB_BH_EKYC", actor=None)
    state_["provider"] = (rec or {}).get("payload")
    prov = dict(state_["provider"] or {}, baseUrl=f"{stub.base}/ekyc", host="127.0.0.1",
                licenceReference=f"LIC-E2E-EKYC-{SUF}", coverage="Bahrain residents (test)")
    # connected to the stub but NOT approved: only the approval gate stands between the call and the stub, so zero hits
    # and the refusal's own sentence prove that gate (the shipped record is not connected, which the hub refuses too)
    st, b = master("EXTERNAL_DATA_PROVIDER", "STUB_BH_EKYC", dict(prov, approved=False))
    check("STUB_BH_EKYC is pointed at the contract stub maker-checker, still unapproved", st == 200, f"{st} {msg(b)[:200]}")
    st, b = online(ref_a, cp_bh)
    st_a = read(ref_a).get("idv")
    trail = K.audit("counterparty", "Individual", ref_a)
    check("the provider connected but unapproved: 409 naming the approval gate, zero stub hits, INDIVIDUAL_IDV_NOT_PERFORMED"
          " audited, state unchanged",
          st == 409 and "EXTERNAL_DATA_PROVIDER_NOT_APPROVED" in msg(b) and "is not approved in the governed registry" in msg(b)
          and not stub.hits("ekyc") and any(e.get("eventType") == "INDIVIDUAL_IDV_NOT_PERFORMED" for e in trail)
          and st_a.get("state") == "VERIFIED", f"{st} {msg(b)[:300]} hits={len(stub.hits('ekyc'))}")
    st, b = master("EXTERNAL_DATA_PROVIDER", "STUB_BH_EKYC", dict(prov, approved=True))
    check("STUB_BH_EKYC is approved maker-checker onto the contract stub", st == 200, f"{st} {msg(b)[:200]}")
    p3 = person("Mariam Haddad", cpr())
    ref_c = register(p3)["reference"]
    must(*link(cp_bh, ref_c, "GUARANTOR"), "link C")
    st, oc = online(ref_c, cp_bh, actor="compliance.officer")
    check("a MATCH -> PENDING_REVIEW pinning the hub record, call and evidence",
          st == 200 and oc.get("status") == "PENDING_REVIEW" and oc.get("method") == "ONLINE" and oc.get("hubRecordId")
          and oc.get("callUid") and oc.get("evidenceSha256") and oc.get("matchResult") == "MATCH", f"{st} {json.dumps(oc)[:400]}")
    hit = (stub.hits("ekyc") or [{}])[-1]
    sent = (hit.get("body") or {}).get("subject") or {}
    check("...the stub was asked on the clear CPR (it leaves the service only as the eKYC request's identifier)",
          sent.get("cpr") == p3["nationalId"], json.dumps(sent)[:200])
    st, b = decide(ref_c, oc.get("id"), actor="compliance.officer")
    check("...the requester's verify (who holds the verify role) -> 403 naming segregation of duties",
          st == 403 and "recorded or requested" in msg(b), f"{st} {msg(b)[:200]}")
    vo = must(*decide(ref_c, oc.get("id"), actor="credit.ops", reason="Registry match reviewed"), "verify online")
    check("...another person's -> VERIFIED", vo.get("status") == "VERIFIED" and state(ref_c) == "VERIFIED", json.dumps(vo)[:200])

    tail = str(random.randint(100, 999))
    pa, pb = person("Attrib One", cpr(tail)), person("Attrib Two", cpr(tail))
    ra, rb = register(pa)["reference"], register(pb)["reference"]
    must(*link(cp_bh, ra, "GUARANTOR"), "link attrib one")
    must(*link(cp_bh, rb, "GUARANTOR"), "link attrib two")
    stub.set("ekyc", reference=f"EKYC-FIXED-{SUF}")
    st1, ca = online(ra, cp_bh)
    row_a_before = canon(next((c for c in checks_of(ra) or [] if c.get("id") == (ca or {}).get("id")), {}))
    n_b = len(checks_of(rb) or [])
    st2, cb = online(rb, cp_bh)
    check("a second CPR ending in the same three digits under ONE fixed reference is never given the first's answer: the"
          " hub calls it a replay of the CURRENT record, so 409 INDIVIDUAL_IDV_UNATTRIBUTABLE and nothing recorded",
          st1 == 200 and st2 == 409 and "INDIVIDUAL_IDV_UNATTRIBUTABLE" in msg(cb) and len(checks_of(rb) or []) == n_b
          and state(rb) == "NONE", f"{st1} {st2} {msg(cb)[:300]}")
    pz = person("Attrib Other", cpr(str((int(tail) + 1) % 1000).zfill(3)))
    rz = register(pz)["reference"]
    must(*link(cp_bh, rz, "GUARANTOR"), "link attrib other")
    stz, cz = online(rz, cp_bh)
    st2, cb = online(rb, cp_bh)
    check("...once another subject is the CURRENT record, the same-tail person lands: each check pins its own record and call",
          stz == 200 and st2 == 200 and ca.get("hubRecordId") and cb.get("hubRecordId") and cz.get("hubRecordId")
          and len({ca["hubRecordId"], cb["hubRecordId"], cz["hubRecordId"]}) == 3
          and len({ca.get("callUid"), cb.get("callUid"), cz.get("callUid")}) == 3
          and ca.get("subjectMasked") == cb.get("subjectMasked"), f"{stz} {st2} {json.dumps(cb)[:300]}")
    row_a_after = canon(next((c for c in checks_of(ra) or [] if c.get("id") == (ca or {}).get("id")), {}))
    check("...the first person's row and state are unchanged by the later checks",
          row_a_before == row_a_after and state(ra) == "PENDING", row_a_after[:300])
    _, rec_a = call("GET", f"{XD}/records/{ca.get('hubRecordId')}", actor="analyst.user")
    check("...the first record is SUPERSEDED, still pinned by the first person's check",
          "SUPERSEDED" in json.dumps(rec_a) and (rec_a or {}).get("id") == ca.get("hubRecordId"), json.dumps(rec_a)[:600])
    stub.set("ekyc", reference="")
    p4 = person("Adverse Person", cpr())
    rd = register(p4)["reference"]
    must(*link(cp_bh, rd, "KEY_PERSON", designation="PARTNER"), "link D")
    stub.set("ekyc", mode="adverse")
    st, od = online(rd, cp_bh)
    check("stub adverse -> NO_MATCH, a stated result", st == 200 and od.get("status") == "NO_MATCH" and state(rd) == "NO_MATCH",
          f"{st} {json.dumps(od)[:300]}")
    stub.set("ekyc", mode="down")
    n_c = len(checks_of(ref_c) or [])
    st, b = online(ref_c, cp_bh)
    check("stub down -> 502, no row, the earlier VERIFIED state unchanged (an outage never verifies)",
          st == 502 and "INDIVIDUAL_IDV_NOT_PERFORMED" in msg(b) and len(checks_of(ref_c) or []) == n_c
          and state(ref_c) == "VERIFIED", f"{st} {msg(b)[:200]}")
    stub.set("ekyc", mode="ok")
    st, b = online(ref_a, cp_in)
    check("the same check through the IN-RBI counterparty -> 409 (BH_EKYC is BH-CBB only)", st == 409, f"{st} {msg(b)[:200]}")
    st, b = online(pref, cp_bh)
    check("a passport (no online mapping) -> 409 INDIVIDUAL_IDV_NO_ONLINE_CHECK",
          st == 409 and "INDIVIDUAL_IDV_NO_ONLINE_CHECK" in msg(b), f"{st} {msg(b)[:200]}")

    print("\n-- 7. the SERVICE-only facts door --")
    fq = f"{IND}/eligibility-facts?counterpartyId={cp_bh['id']}&asOf={TODAY.isoformat()}&tenorMonths=36"
    st, b = call("GET", fq, actor=None)
    check("no X-Actor -> 400", st == 400, f"{st}")
    for who in ("rm.user", AI_AGENT, "system.decision-service"):
        st, b = call("GET", fq, actor=who)
        check(f"{who} -> 403 naming the door's callers", st == 403 and "system.origination-service" in msg(b), f"{st} {msg(b)[:200]}")
    st, facts = call("GET", fq, actor="system.origination-service")
    txt = json.dumps(facts)
    check("system.origination-service -> 200, derived facts with no name, ID or date-of-birth key",
          st == 200 and facts.get("basis") == "DERIVED" and facts.get("persons")
          and not any(k in txt for k in ("fullName", "nationalId", "dateOfBirth", p1["fullName"]))
          and not any(c in txt for c in CLEAR), txt[:400])
    fa = next((x for x in facts.get("persons") or [] if x.get("individualRef") == ref_a and x.get("role") == "UBO"), {})
    check("...the UBO's share as a percentage, the age in whole years, idvVerified true",
          (fa.get("facts") or {}).get("idvVerified") is True and isinstance((fa.get("facts") or {}).get("ageYears"), int)
          and (fa.get("facts") or {}).get("sharePct") is not None, json.dumps(fa)[:300])
    payload = {"name": f"E2E individuals {SUF}", "owner": "treasury.ops", "scopes": ["GET /counterparty/api/individuals/**"],
               "rateTier": "STANDARD", "expiresAt": (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "purpose": "e2e_individuals: must be refused"}
    st, b = call("POST", "/config/api/masters/API_CLIENT", {"recordKey": f"e2e-ind-{SUF}", "payload": payload}, actor="config.admin")
    check("an API_CLIENT asking for GET /counterparty/api/individuals/** is refused (400)", st == 400, f"{st} {msg(b)[:200]}")

    print("\n-- 8. per-person eligibility (H.1) --")
    for label, rule in (("an unknown person fact", {"id": "X", "label": "x", "severity": "SOFT", "applies": "GUARANTOR",
                                                     "fact": "shoeSize", "op": "LTE", "value": 1}),
                        ("an unknown applies", {"id": "X", "label": "x", "severity": "SOFT", "applies": "SPOUSE",
                                                "fact": "ageYears", "op": "LTE", "value": 80})):
        st, b = call("POST", "/config/api/masters/ELIGIBILITY_POLICY",
                     {"recordKey": f"{KEY}_BAD", "jurisdiction": IN, "payload": person_policy(rules=[rule])}, actor="config.admin")
        check(f"a policy with {label} -> 400", st == 400, f"{st} {msg(b)[:200]}")
    must(*master("ELIGIBILITY_POLICY", KEY, person_policy(), jurisdiction=IN), "person policy")
    state_["policy"] = True
    must(*master("ELIGIBILITY_POLICY", KEY_NP, plain_policy(), jurisdiction=IN), "deal-only policy")
    state_["policy_np"] = True
    cp_el = make_cp("ElPeople", IN, "IN", "INR", f"KNEL{SUF}")
    ref_el = deal(cp_el, SCHEME)
    figs = K.figures_of_record(ref_el)
    e0 = evaluate(ref_el)
    g_rules = [r for r in (e0.get("results") or {}).get("rules") or [] if r.get("id") in ("G_IDV", "G_AGE")]
    check("no guarantor linked: INCOMPLETE, the person rules NOT_EVALUATED ('no GUARANTOR is linked')",
          e0.get("outcome") == "INCOMPLETE" and g_rules and all(r.get("status") == "NOT_EVALUATED" for r in g_rules)
          and "GUARANTOR" in json.dumps(g_rules), json.dumps(e0.get("results"))[:400])
    pg = person("Guarantor Young", pan(), id_type="PAN", country="IN", nationality="IN", dob="1980-01-10",
                expiry="2040-01-01")
    rg = register(pg)["reference"]
    check("...the shortfall row names the role it is short of (no person yet)",
          all((r.get("subject") or {}).get("role") == "GUARANTOR" and (r.get("subject") or {}).get("individualRef") is None
              for r in g_rules), json.dumps(g_rules)[:300])
    must(*link(cp_el, rg, "GUARANTOR", applicationRef=ref_el), "link guarantor to the deal")
    st, b = link(cp_el, rg, "GUARANTOR", applicationRef=ref_el.lower())
    check("the same guarantor on the same deal spelt in another case -> 409 (stored in the book's own spelling)",
          st == 409, f"{st} {msg(b)[:200]}")
    e1 = evaluate(ref_el)
    check("linking a person whose facts are not yet stated still moves the fingerprint (the person set is an input)",
          e1.get("fingerprint") and e1.get("fingerprint") != e0.get("fingerprint"), f"{e0.get('fingerprint')} {e1.get('fingerprint')}")
    gr = [r for r in (e1.get("results") or {}).get("rules") or [] if r.get("id") == "G_IDV"]
    check("an unverified guarantor: INCOMPLETE, its idvVerified NOT_EVALUATED, the rule naming the person by reference",
          e1.get("outcome") == "INCOMPLETE" and gr and gr[0].get("status") == "NOT_EVALUATED"
          and (gr[0].get("subject") or {}).get("individualRef") == rg, json.dumps(gr)[:300])
    st, b = call("POST", f"/decision/api/decisions/{ref_el}/route", actor="credit.ops")
    _, hist = call("GET", f"/decision/api/decisions/{ref_el}/history")
    check("...routing is 409 ELIGIBILITY_NOT_MET and nothing is written", st == 409 and "ELIGIBILITY_NOT_MET" in msg(b)
          and hist == [], f"{st} {msg(b)[:200]} {hist}")
    e1b = evaluate(ref_el)
    check("the fingerprint is the same on re-evaluation", e1b.get("fingerprint") == e1.get("fingerprint") and e1b["id"] != e1["id"], "")
    cp_old = make_cp("ElOld", IN, "IN", "INR", f"KNOL{SUF}")
    ref_old = deal(cp_old, SCHEME)
    po = person("Guarantor Senior", pan(), id_type="PAN", country="IN", nationality="IN", dob="1950-02-02",
                expiry="2045-01-01")
    ro = register(po)["reference"]
    must(*link(cp_old, ro, "GUARANTOR"), "link the senior guarantor")
    verify_manually(ro)
    eo = evaluate(ref_old)
    check("a guarantor too old at maturity: NOT_ELIGIBLE with the rule's decline code",
          eo.get("outcome") == "NOT_ELIGIBLE" and "DR_ELIGIBILITY" in ((eo.get("results") or {}).get("declineCodes") or []),
          json.dumps(eo.get("results"))[:400])
    verify_manually(rg)
    e2 = evaluate(ref_el)
    check("verified and within age: ELIGIBLE", e2.get("outcome") == "ELIGIBLE", json.dumps(e2.get("results"))[:400])
    txt = json.dumps(e2)
    check("the assessment names people by reference only (no name, ID number or date of birth)",
          rg in txt and pg["fullName"] not in txt and pg["dateOfBirth"] not in txt and not any(c in txt for c in CLEAR)
          and any(k.startswith(f"person.{rg}.") for k in ((e2.get("results") or {}).get("inputs") or e2.get("inputs") or {})),
          txt[:400])
    routed = must(*call("POST", f"/decision/api/decisions/{ref_el}/route", actor="credit.ops"), "route the eligible deal")
    check("...and the deal routes", routed.get("status") in ("PENDING", "ROUTED", "IN_COMMITTEE") or routed.get("requiredAuthority"),
          json.dumps(routed)[:200])
    after = K.figures_of_record(ref_el)
    for k in ("rating", "pricing", "capital"):
        check(f"person acts moved no figure of record ({k})", figs[k] == after[k])
    cp_np = make_cp("ElPlainP", IN, "IN", "INR", f"KNNP{SUF}")
    ref_np = deal(cp_np, SCHEME_NP)
    n1 = evaluate(ref_np)
    must(*link(cp_np, rg, "GUARANTOR"), "link a person to the deal-only policy's counterparty")
    n2 = evaluate(ref_np)
    check("a policy WITHOUT person rules: the same fingerprint, verdict and inputs before and after people are linked",
          n1.get("fingerprint") == n2.get("fingerprint") and n1.get("outcome") == n2.get("outcome") == "ELIGIBLE"
          and canon((n1.get("results") or {}).get("inputs")) == canon((n2.get("results") or {}).get("inputs"))
          and "person." not in json.dumps(n2), f"{n1.get('fingerprint')} {n2.get('fingerprint')}")

    print("\n-- 9. G3 --")
    _, inv = call("GET", "/counterparty/api/data-protection/inventory", actor="dpo.officer")
    cats = {c.get("dataCategory"): c for c in (inv or {}).get("categories") or []} if isinstance(inv, dict) else \
        {c.get("dataCategory"): c for c in inv or []}
    check("the inventory lists INDIVIDUALS and INDIVIDUAL_IDV_CHECKS", {"INDIVIDUALS", "INDIVIDUAL_IDV_CHECKS"} <= set(cats),
          str(sorted(cats))[:300])
    st, dsr = call("POST", f"{PRIV}/requests", {"requestType": "ACCESS", "subjectName": p1["fullName"],
                                                 "identifiers": {"INDIVIDUAL_REF": ref_a}}, actor="dpo.officer")
    dsr = must(st, dsr, "ACCESS request by person reference")
    st, ex = call("GET", f"{PRIV}/requests/{dsr['id']}/export", actor="dpo.officer")
    rows = [r for s in (ex or {}).get("services") or [] if s.get("service") == "counterparty-service"
            for c in s.get("categories") or [] if c.get("dataCategory") == "INDIVIDUALS" for r in c.get("rows") or []]
    check("the export shows the person with the masked ID, never the clear one",
          st == 200 and rows and rows[0].get("national_id_masked", rows[0].get("nationalIdMasked", "")).endswith(p1["nationalId"][-3:])
          and p1["nationalId"] not in json.dumps(ex), json.dumps(rows)[:300])
    call("POST", f"{PRIV}/requests/{dsr['id']}/complete", {"outcome": "FULFILLED", "note": "export sent by secure mail"},
         actor="dpo.officer")
    _, asm = call("GET", f"/counterparty/api/data-protection/erasure/assessment?subjectRef={q(ref_a)}", actor="dpo.officer")
    irows = [r for c in (asm or {}).get("categories") or [] if c.get("dataCategory") == "INDIVIDUALS"
             for r in c.get("verdicts") or c.get("rows") or []]
    check("erasing a person linked to a live counterparty is REFUSED (counterparty-service's own assessment)",
          irows and all(str(r.get("verdict", "")).startswith("REFUSED") for r in irows), json.dumps(asm)[:500])

    print("\n-- 10. no clear national ID anywhere --")
    for r_ in (ref_a, ref_c, ra, rb, rz, rd, rg, ro):
        RESPONSES.append(json.dumps(K.audit("counterparty", "Individual", r_)))
    _, calls = call("GET", f"{XD}/calls?counterpartyRef={q(cp_bh['reference'])}", actor="analyst.user")
    _, recs = call("GET", f"{XD}/counterparties/{cp_bh['id']}/history", actor="analyst.user")
    hub_txt = json.dumps(calls) + json.dumps(recs)
    check("the hub's call log and records keep the masked subject, never the clear CPR",
          calls and not any(c in hub_txt for c in CLEAR), hub_txt[:200])
    leaked = [c for c in CLEAR if any(c in t for t in RESPONSES)]
    check(f"no clear national ID in any of the {len(RESPONSES)} responses or audit trails read", not leaked, str(leaked))
    if not os.path.exists(COUNTERPARTY_DB):
        print(f"  SKIP  at-rest check: {COUNTERPARTY_DB} is not reachable (a private stack); NOT asserted on this run")
    else:
        conn = sqlite3.connect(f"file:{COUNTERPARTY_DB}?mode=ro", uri=True, timeout=30)
        try:
            row = conn.execute("SELECT national_id, full_name, date_of_birth, id_index FROM individuals WHERE reference = ?",
                               (ref_a,)).fetchone()
        finally:
            conn.close()
        # an unkeyed digest of the normalised identity (or of the bare ID) would be reversible by enumerating every CPR:
        # the stored index must be neither, so only a keyed HMAC of 64 hex characters passes
        unkeyed = {hashlib.sha256(v.encode()).hexdigest() for v in (
            f"{p1['idType']}|{p1['issuingCountry']}|{p1['nationalId']}", p1["nationalId"])}
        check("at rest the national ID, name and date of birth are not the clear values; the index is a keyed HMAC",
              row and p1["nationalId"] not in str(row[0]) and p1["fullName"] not in str(row[1])
              and p1["dateOfBirth"] not in str(row[2]) and row[3] and len(row[3]) == 64
              and all(c in "0123456789abcdef" for c in row[3]) and row[3] not in unkeyed, str(row)[:200])

    print("\n-- 11. figures of record --")
    check("the BH-CBB counterparty master and UBO graph are byte-identical across every person act",
          cp_snapshot(cp_bh) == snaps["bh"], "")
    check("the IN-RBI counterparty master is byte-identical", cp_snapshot(cp_in) == snaps["in"], "")


def cleanup(state_, stub):
    if state_.get("policy"):
        s1 = master("ELIGIBILITY_POLICY", KEY, person_policy(active=False), jurisdiction=IN)[0]
        check("cleanup: the person policy deactivated", s1 == 200, str(s1))
    if state_.get("policy_np"):
        s1 = master("ELIGIBILITY_POLICY", KEY_NP, plain_policy(active=False), jurisdiction=IN)[0]
        check("cleanup: the deal-only policy deactivated", s1 == 200, str(s1))
    if state_.get("provider") is not None:
        stub.set("ekyc", reference="", mode="ok")
        s1 = master("EXTERNAL_DATA_PROVIDER", "STUB_BH_EKYC", dict(state_["provider"], approved=False))[0]
        check("cleanup: STUB_BH_EKYC put back unapproved, as found", s1 == 200, str(s1))


def main():
    print(f"== e2e_individuals: Theme P individuals, ID&V and per-person eligibility (gateway {K.GW}) ==")
    stub = XS.Stub()
    state_ = {}
    try:
        run(stub, state_)
    except K.Abort as e:
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            cleanup(state_, stub)
        finally:
            stub.stop()
    sys.exit(K.summary("e2e_individuals"))


if __name__ == "__main__":
    main()
