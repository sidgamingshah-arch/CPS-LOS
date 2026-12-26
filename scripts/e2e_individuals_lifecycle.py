#!/usr/bin/env python3
"""
Theme P week 4 (P1) — people across the lifecycle: the KYC sign-off people gate, absorbing the people other screens
already name, FIELD_POLICY INDIVIDUAL and the running-bank procedure (docs/INDIVIDUALS.md §7-§9, §11).

Through the gateway on the shared stack, plus ONE private counterparty-service (OS-assigned port, its own data dir) whose
config-service and origination-service go through fault proxies:

  1. FIELD_POLICY INDIVIDUAL: served with its seven fields and no rule; an authored version (maker-checker) makes
     nationality required under the bank's label; a registration without it is 400 naming the label, the clear ID never
     echoed; a role without individual-maintain is 403 before the policy is consulted; restored, the field is optional;
  2. the KYC sign-off gate: OFF as shipped (sign-off 200, no peopleGate on the trail); the validator refuses a malformed
     gate (400); ON for BH-CBB: an unverified UBO is 409 naming the person and its state with the counterparty
     byte-identical — with no check, with a recorded but undecided check (PENDING REVIEW), a REJECTED one, a STALE one
     (the date of birth corrected behind a verified check), an online check the registry answered NO MATCH (BH_EKYC's
     stub provider pointed at the contract stub on an OS-assigned port, restored as found on exit) and a verification
     past the ID's expiry (EXPIRED) — and verified it is 200 with the gate's detail on the trail; a
     PERSON UBO node no person is linked to is 409; an IN-RBI counterparty, a BH-CBB one with no people and a gate
     effective tomorrow are not gated, and their KYC_VERIFIED detail carries no peopleGate; the readiness read agrees
     every time, and is a person's (400; a SERVICE principal, an AI agent and a declared-SERVICE identity holding the
     role 403 naming the kind);
  3. on the private boot: a counterparty created before the effective date is not gated under NEW_COUNTERPARTIES (no
     peopleGate on its trail); the policy unreadable is 502 for a counterparty with people (gate ON and OFF alike) and 200
     for one without; the deal book unreadable makes the guarantor source NOT_STATED quoting the upstream's own reason and
     its absorb 502, while a local source still absorbs;
  4. absorption: every source kind is listed (a PUBLIC shareholder and a counterparty guarantor are not), absorbed into a
     role and LINKED; the same person absorbed from a second candidate in the same role is 409
     INDIVIDUAL_ROLE_ALREADY_ACTIVE (and in parallel one wins); twenty parallel absorbs of one candidate give one success
     and 19 x 409; dismiss needs a reason, a dismissed candidate cannot be absorbed until reopened, its reasons are
     encrypted at rest; a dismissed UBO node an ordinary link then names is no longer offered; an unknown / malformed key
     and a disallowed role are refused; the reads and acts are a person's (no X-Actor 400; a SERVICE principal, an AI
     agent holding RM and a declared-SERVICE identity holding RM 403 naming the kind); no individuals row is created, and
     the profile, the UBO graph, the counterparty master and the deal structure are byte-identical;
  5. P1d: BH sits in COUNTRY right after QA; the running-bank procedure (docs/INDIVIDUALS.md §11) on a COUNTRY that lacks
     it re-adds it maker != checker and lands on the fresh payload (a shipped record missing is a FAIL, never a skip); the
     new-key records exist;
  6. no clear national ID, date of birth or ID expiry in any new response, refusal or audit trail the suite read.
On exit the suite restores the identity policy, FIELD_POLICY INDIVIDUAL, COUNTRY and STUB_BH_EKYC exactly as it found
them.
"""
import concurrent.futures
import copy
import datetime
import json
import os
import random
import secrets
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import _individuals_harness as IH  # noqa: E402
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import check, must, msg, q, canon, SUF  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COUNTERPARTY_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "counterparty.db")
IND = "/counterparty/api/individuals"
CP = "/counterparty/api/counterparties"
BH, IN = "BH-CBB", "IN-RBI"
POLICY = "INDIVIDUAL_IDENTITY_POLICY"
TODAY = datetime.datetime.now(datetime.timezone.utc).date()
TTL_WAIT = 6.5              # the services cache FIELD_POLICY for 5 s
EKYC_PROVIDER = "STUB_BH_EKYC"
EKYC_PREFIX = "lcekyc"      # this suite's path on the contract stub (review round 2, d-testhonesty-2 follow-up)
AI_AGENT = f"ai.lifecycle.{SUF}"            # an AI agent holding RM and COMPLIANCE (review d-testhonesty-1)
DECLARED = f"people.batch.{SUF}"            # an ordinary dotted name DECLARED SERVICE, holding RM and COMPLIANCE
NON_PERSONS = ((AI_AGENT, "AI_AGENT"), (DECLARED, "SERVICE"))
NEW = []                    # every body read from a NEW door (or a new refusal): the clear-value sweep
CLEAR = []                  # every clear national ID, date of birth and ID expiry the suite sent


def call(method, path, body=None, actor="rm.user", timeout=120, new=True):
    st, b = K.call(method, path, body, actor=actor, timeout=timeout)
    if new:
        NEW.append(json.dumps(b, default=str) if not isinstance(b, str) else b)
    return st, b


def pcall(priv, method, path, body=None, actor="rm.user", new=True):
    st, b = priv.call(method, path, body, actor=actor)
    if new:
        NEW.append(json.dumps(b, default=str) if not isinstance(b, str) else b)
    return st, b


def cpr():
    v = str(random.randint(100_000_000, 999_999_999))
    CLEAR.append(v)
    return v


def person(name, nationality="BH"):
    dob = f"19{random.randint(50, 79)}-{random.randint(1, 12):02d}-{random.randint(10, 28)}"
    exp = f"20{random.randint(31, 39)}-{random.randint(1, 12):02d}-{random.randint(10, 28)}"
    CLEAR.extend([dob, exp])
    p = {"fullName": f"{name} {SUF}", "idType": "CPR", "issuingCountry": "BH", "nationalId": cpr(),
         "dateOfBirth": dob, "idExpiry": exp}
    if nationality:
        p["nationality"] = nationality
    return p


def register(p, actor="rm.user"):
    return must(*call("POST", IND, p, actor=actor, new=False), f"register {p['fullName']}")["reference"]


def link(cp, ref, role, **kw):
    body = {"individualRef": ref, "role": role}
    body.update(kw)
    return must(*call("POST", f"{CP}/{cp['id']}/individuals", body, new=False), f"link {ref} as {role}")


def master_get(mtype, key):
    st, rec = call("GET", f"/config/api/masters/{mtype}/{key}", actor=None, new=False)
    return rec if st == 200 and isinstance(rec, dict) else None


def approve(mtype, key, payload, maker="config.admin", checker="config.checker"):
    st, rec = call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "payload": payload}, actor=maker, new=False)
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor=checker, new=False)


def bh_party(tag):
    reg = f"{random.randint(10000, 99999)}-{random.randint(1, 9)}"
    body = {"legalName": f"{tag} {SUF} W.L.L.", "legalForm": "PRIVATE_LTD", "registrationNo": reg, "jurisdiction": BH,
            "segment": "MID_CORPORATE", "sector": "STEEL", "country": "BH", "presentationCurrency": "BHD",
            "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False, "rmId": "rm.user"}
    cp = must(*call("POST", CP, body, new=False), f"counterparty {tag}")
    must(*call("PUT", f"{CP}/{cp['id']}/profile", {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE",
                                                   "customerRiskCategory": "MEDIUM"}, new=False), f"profile {tag}")
    return cp


def ubo_graph(cp, persons):
    """persons: [(nodeKey, name, share)] — each a PERSON node owning `share` of the ROOT."""
    nodes = [{"key": "ROOT", "name": cp["legalName"], "type": "ROOT", "country": cp.get("country", "BH"), "confidence": 1.0}]
    edges = []
    for key, name, share in persons:
        nodes.append({"key": key, "name": name, "type": "PERSON", "country": "BH", "confidence": 0.95})
        edges.append({"parent": key, "child": "ROOT", "ownershipPct": share})
    must(*call("POST", f"{CP}/{cp['id']}/ubo", {"nodes": nodes, "edges": edges}, actor="compliance.officer", new=False),
         f"UBO graph {cp['reference']}")


def master_snap(cp):
    _, c = call("GET", f"{CP}/{cp['id']}", new=False)
    c = dict(c or {})
    for k in ("lastActivityAt", "updatedAt"):
        c.pop(k, None)
    return canon(c)


def record_check(ref):
    """A manual ID&V check recorded on a stored ID document, NOT decided (PENDING_REVIEW)."""
    import base64
    body = {"subjectType": "Individual", "subjectRef": ref, "filename": "cpr_card.txt", "contentType": "text/plain",
            "contentBase64": base64.b64encode(f"CPR card for {ref}, front and back seen".encode()).decode()}
    doc = must(*call("POST", "/counterparty/api/documents", body, actor="analyst.user", new=False), f"ID document {ref}")
    return must(*call("POST", f"{IND}/{ref}/idv/manual", {"documentId": doc["id"], "documentKind": "ID_CARD"},
                      actor="analyst.user", new=False), f"manual check {ref}")


def verify_person(ref):
    c = record_check(ref)
    must(*call("POST", f"{IND}/{ref}/idv/{c['id']}/verify", {"reason": "CPR card seen against the original"},
               actor="compliance.officer", new=False), f"verify {ref}")


def no_people_gate(evs):
    """True when there is a KYC_VERIFIED event and none carries a peopleGate detail (review d-testhonesty-10)."""
    return bool(evs) and "peopleGate" not in json.dumps(evs)


def kind_refused(st, b, kind):
    """A 403 from the door's person rule (requirePerson), not from a missing role (review d-testhonesty-1)."""
    return st == 403 and f"resolves as a {kind} principal" in msg(b)


def readiness(cp, actor="compliance.officer"):
    return call("GET", f"{IND}/kyc-readiness?counterpartyId={cp['id']}", actor=actor)


def sign_off(cp, actor="compliance.officer"):
    return call("POST", f"{CP}/{cp['id']}/kyc/verify", actor=actor)


def kyc_events(cp):
    evs = K.audit("counterparty", "Counterparty", cp["reference"])
    NEW.append(json.dumps(evs, default=str))
    return [e for e in evs if e.get("eventType") == "KYC_VERIFIED"]


def gate_payload(base, effective=None, applies="NEW_COUNTERPARTIES", roles=("UBO", "GUARANTOR"), coverage=True,
                 jurisdictions=(BH,)):
    p = copy.deepcopy(base)
    p["kycSignOffGate"] = [{"jurisdictions": list(jurisdictions), "appliesTo": applies,
                            "effectiveFrom": (effective or TODAY).isoformat(), "roles": list(roles),
                            "requireUboCoverage": coverage}]
    return p


def candidates(cp, actor="rm.user"):
    return call("GET", f"{IND}/candidates?counterpartyId={cp['id']}", actor=actor)


def cand_of(listing, kind, name=None):
    for c in (listing or {}).get("candidates") or []:
        if c.get("sourceKind") == kind and (name is None or name in str(c.get("name"))):
            return c
    return None


def absorb(cp, cand, ref, role, actor="rm.user", **kw):
    body = {"counterpartyId": cp["id"], "sourceKind": cand["sourceKind"], "sourceKey": cand["sourceKey"],
            "individualRef": ref, "role": role}
    if cand.get("uboNodeKey"):
        body["uboNodeKey"] = cand["uboNodeKey"]
    if cand.get("applicationRef"):
        body["applicationRef"] = cand["applicationRef"]
    body.update(kw)
    return call("POST", f"{IND}/candidates/absorb", body, actor=actor)


def decision(verb, cp, cand, reason, actor="rm.user"):
    body = {"counterpartyId": cp["id"], "sourceKind": cand["sourceKind"], "sourceKey": cand["sourceKey"]}
    if reason is not None:
        body["reason"] = reason
    return call("POST", f"{IND}/candidates/{verb}", body, actor=actor)


def absorption_reasons(cp, source_key):
    """The stored dismiss / reopen reasons of one candidate in the LIVE store, or None (review d-testhonesty-7)."""
    if not os.path.exists(COUNTERPARTY_DB):
        return None
    conn = sqlite3.connect(f"file:{COUNTERPARTY_DB}?mode=ro", uri=True, timeout=30)
    try:
        if conn.execute("SELECT count(*) FROM counterparties WHERE reference = ?", (cp["reference"],)).fetchone()[0] != 1:
            return None
        return [r[0] for r in conn.execute(
            "SELECT reason FROM individual_absorptions WHERE counterparty_id = ? AND source_key = ?"
            " AND outcome IN ('DISMISSED', 'OPEN') ORDER BY id", (cp["id"], source_key))]
    finally:
        conn.close()


def individuals_count(cp_ref):
    """The individuals row count of the LIVE store, or None. The file must hold this run's counterparty: a stale
    ./data/counterparty.db of another stack would make the count 'match' whatever the absorb did (review T5)."""
    if not os.path.exists(COUNTERPARTY_DB):
        return None
    conn = sqlite3.connect(f"file:{COUNTERPARTY_DB}?mode=ro", uri=True, timeout=30)
    try:
        if conn.execute("SELECT count(*) FROM counterparties WHERE reference = ?", (cp_ref,)).fetchone()[0] != 1:
            return None
        return conn.execute("SELECT count(*) FROM individuals").fetchone()[0]
    finally:
        conn.close()


# ---------------------------------------------------------------- 1. FIELD_POLICY INDIVIDUAL

def field_policy(state):
    print("\n-- 1. FIELD_POLICY INDIVIDUAL --")
    st, served = call("GET", "/counterparty/api/field-policy/INDIVIDUAL")
    fields = [f.get("field") for f in ((served or {}).get("fields") or [])] if st == 200 else []
    check("served by counterparty-service with its seven fields",
          st == 200 and fields == ["fullName", "idType", "issuingCountry", "nationalId", "nationality", "dateOfBirth",
                                   "idExpiry"], f"{st} {fields}")
    rec = master_get("FIELD_POLICY", "INDIVIDUAL")
    shipped = (rec or {}).get("payload")
    state["field_policy"] = shipped
    rules = [f for f in (shipped or {}).get("fields") or []
             if any(k in f for k in ("required", "requiredWhen", "hidden", "visibleWhen"))]
    check("the shipped policy carries no rule (registration behaves as before until a bank authors one)",
          shipped is not None and not rules, str(rules))
    authored = copy.deepcopy(shipped)
    for f in authored["fields"]:
        if f["field"] == "nationality":
            f.update({"label": "Nationality of record", "required": True})
        if f["field"] == "dateOfBirth":
            f.update({"label": "Birth date"})
    st, _ = approve("FIELD_POLICY", "INDIVIDUAL", authored)
    check("a bank's version (nationality required, date of birth relabelled) approved maker != checker", st == 200, str(st))
    time.sleep(TTL_WAIT)
    st, served = call("GET", "/counterparty/api/field-policy/INDIVIDUAL")
    labels = {f.get("field"): f.get("label") for f in (served or {}).get("fields") or []}
    check("the served policy carries the bank's labels", labels.get("dateOfBirth") == "Birth date"
          and labels.get("nationality") == "Nationality of record", str(labels))
    p = person("Policy Person", nationality=None)
    st, b = call("POST", IND, p, actor="credit.officer")
    check("a role without individual-maintain -> 403 before the policy is consulted",
          st == 403 and "Field policy" not in msg(b), f"{st} {msg(b)[:200]}")
    st, b = call("POST", IND, p)
    check("a registration without nationality -> 400 naming the bank's label, the ID never echoed",
          st == 400 and "Field policy [INDIVIDUAL]" in msg(b) and "Nationality of record is required" in msg(b)
          and p["nationalId"] not in msg(b), f"{st} {msg(b)[:300]}")
    st, b = call("POST", IND, dict(p, nationality="BH"), new=False)
    check("with nationality the registration goes through", st == 200, f"{st} {msg(b)[:200]}")
    st, _ = approve("FIELD_POLICY", "INDIVIDUAL", shipped)
    check("the shipped policy restored", st == 200, str(st))
    state["field_policy_restored"] = st == 200
    time.sleep(TTL_WAIT)
    p2 = person("Policy Person Two", nationality=None)
    st, b = call("POST", IND, p2, new=False)
    check("restored: a registration without nationality goes through (the service's own rule: optional)",
          st == 200, f"{st} {msg(b)[:200]}")


# ---------------------------------------------------------------- 2. the KYC sign-off gate (shared stack)

def gate(state):
    print("\n-- 2. the KYC sign-off people gate --")
    rec = master_get(POLICY, "DEFAULT")
    base = copy.deepcopy((rec or {}).get("payload") or {})
    state["policy"] = copy.deepcopy(base)
    check("the shipped individuals policy carries no gate (OFF)", rec is not None and "kycSignOffGate" not in base,
          str(list(base)))
    cp_off = bh_party("GateOff")
    ra = register(person("Gate Off Ubo"))
    ubo_graph(cp_off, [("P1", f"Gate Off Ubo {SUF}", 0.6)])
    link(cp_off, ra, "UBO", uboNodeKey="P1")
    st, r = readiness(cp_off)
    check("OFF: the readiness read says OFF / NO_GATE, not blocked", st == 200 and r.get("gate") == "OFF"
          and r.get("basis") == "NO_GATE" and r.get("blocked") is False, json.dumps(r)[:300])
    st, b = sign_off(cp_off)
    check("OFF: the sign-off of a counterparty with an unverified UBO goes through (200)", st == 200, f"{st} {msg(b)[:200]}")
    ev = kyc_events(cp_off)
    check("OFF: the KYC_VERIFIED event carries no peopleGate detail", ev and "peopleGate" not in json.dumps(ev),
          json.dumps(ev)[:300])

    print("  validator:")
    bad = [
        ("an unknown key", [{"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": TODAY.isoformat(),
                             "roles": ["UBO"], "requireUboCoverage": True, "strict": True}]),
        ("a jurisdiction named by two entries", [
            {"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": TODAY.isoformat(), "roles": ["UBO"],
             "requireUboCoverage": True},
            {"jurisdictions": [BH], "appliesTo": "NEW_COUNTERPARTIES", "effectiveFrom": TODAY.isoformat(),
             "roles": ["GUARANTOR"], "requireUboCoverage": False}]),
        ("a role listed twice", [{"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": TODAY.isoformat(),
                                  "roles": ["UBO", "UBO"], "requireUboCoverage": True}]),
        ("a non-boolean coverage", [{"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": TODAY.isoformat(),
                                     "roles": ["UBO"], "requireUboCoverage": "yes"}]),
        ("an unknown role", [{"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": TODAY.isoformat(),
                              "roles": ["SIGNATORY"], "requireUboCoverage": True}]),
        ("a missing key", [{"jurisdictions": [BH], "appliesTo": "ALL", "roles": ["UBO"], "requireUboCoverage": True}]),
        ("an unknown appliesTo", [{"jurisdictions": [BH], "appliesTo": "SOME", "effectiveFrom": TODAY.isoformat(),
                                   "roles": ["UBO"], "requireUboCoverage": True}]),
        ("a non-date effectiveFrom", [{"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": "soon",
                                       "roles": ["UBO"], "requireUboCoverage": True}]),
    ]
    for why, g in bad:
        p = copy.deepcopy(base)
        p["kycSignOffGate"] = g
        st, b = call("POST", f"/config/api/masters/{POLICY}", {"recordKey": "DEFAULT", "payload": p},
                     actor="config.admin", new=False)
        check(f"a gate with {why} -> 400 at submit", st == 400, f"{st} {msg(b)[:200]}")

    st, _ = approve(POLICY, "DEFAULT", gate_payload(base))
    check("the gate ON for BH-CBB (new counterparties, UBO + GUARANTOR, UBO coverage) by maker-checker", st == 200, str(st))
    state["gate_on"] = True

    cp_u = bh_party("GateUbo")
    rb = register(person("Gate Ubo"))
    ubo_graph(cp_u, [("P1", f"Gate Ubo {SUF}", 0.6)])
    link(cp_u, rb, "UBO", uboNodeKey="P1")
    st, r = readiness(cp_u)
    check("ON: readiness IN_FORCE, blocked, naming the person and that it has no check",
          st == 200 and r.get("gate") == "IN_FORCE" and r.get("blocked") is True
          and any(rb in s and "no ID&V check" in s for s in r.get("reasons") or []), json.dumps(r)[:400])
    before = master_snap(cp_u)
    st, b = sign_off(cp_u)
    check("ON: the sign-off with an unverified UBO -> 409 KYC_PEOPLE_NOT_VERIFIED naming the person",
          st == 409 and "KYC_PEOPLE_NOT_VERIFIED" in msg(b) and rb in msg(b), f"{st} {msg(b)[:300]}")
    check("...and the counterparty is byte-identical (no status moved)", master_snap(cp_u) == before, "")
    # review d-testhonesty-2: every ID&V state short of VERIFIED blocks, not only "no check at all"; round 2 adds the
    # two states a check reaches without a person deciding against it: NO MATCH at the registry and EXPIRED
    stub = XS.Stub()
    state["ekyc_stub"] = stub
    prov = master_get("EXTERNAL_DATA_PROVIDER", EKYC_PROVIDER)
    state["ekyc_provider"] = copy.deepcopy((prov or {}).get("payload"))
    check(f"{EKYC_PROVIDER} is held (a shipped seed)", prov is not None, "")
    st, _ = approve("EXTERNAL_DATA_PROVIDER", EKYC_PROVIDER,
                    dict(state["ekyc_provider"] or {}, baseUrl=f"{stub.base}/{EKYC_PREFIX}", host="127.0.0.1",
                         licenceReference=f"LIC-LIFECYCLE-{SUF}", coverage="Bahrain residents (suite)", approved=True))
    state["ekyc_changed"] = True
    check(f"{EKYC_PROVIDER} approved onto the contract stub (OS-assigned port) by maker-checker", st == 200, str(st))
    pending = record_check(rb)
    for label, words in (("a recorded, undecided check", "is PENDING REVIEW"), ("a REJECTED check", "is REJECTED"),
                         ("a STALE check (date of birth corrected behind a verified check)", "has a STALE check"),
                         ("an online check the registry answered NO MATCH", "is NO MATCH at the registry"),
                         ("a verification past the ID's expiry", "has an EXPIRED verification")):
        if words == "is NO MATCH at the registry":
            stub.set(EKYC_PREFIX, mode="adverse")
            n_hits = len(stub.hits(EKYC_PREFIX))
            st, oc = call("POST", f"{IND}/{rb}/idv/online", {"counterpartyId": cp_u["id"]}, actor="analyst.user")
            stub.set(EKYC_PREFIX, mode="ok")
            check("...the online check is a stated NO_MATCH, asked of the stub once", st == 200
                  and (oc or {}).get("status") == "NO_MATCH" and (oc or {}).get("method") == "ONLINE"
                  and len(stub.hits(EKYC_PREFIX)) == n_hits + 1, f"{st} {json.dumps(oc)[:300]}")
        elif words == "has an EXPIRED verification":
            # the ID expired ten days ago: a check verified now is valid only until that day, so it reads EXPIRED
            past = (TODAY - datetime.timedelta(days=10)).isoformat()
            CLEAR.append(past)
            must(*call("PUT", f"{IND}/{rb}", {"idExpiry": past, "reason": "ID expiry mis-keyed at registration"},
                       new=False), f"correct {rb}'s ID expiry")
            verify_person(rb)
            st, pr = call("GET", f"{IND}/{rb}", actor="compliance.officer", new=False)
            check("...the person's check is VERIFIED but reads EXPIRED", st == 200
                  and ((pr or {}).get("idv") or {}).get("state") == "EXPIRED", json.dumps((pr or {}).get("idv"))[:300])
        elif words == "is REJECTED":
            must(*call("POST", f"{IND}/{rb}/idv/{pending['id']}/reject", {"reason": "the card photo is not the person"},
                       actor="compliance.officer", new=False), f"reject check {pending['id']}")
        elif words == "has a STALE check":
            verify_person(rb)
            dob = f"19{random.randint(50, 79)}-{random.randint(1, 12):02d}-{random.randint(10, 28)}"
            CLEAR.append(dob)
            must(*call("PUT", f"{IND}/{rb}", {"dateOfBirth": dob, "reason": "Date of birth mis-keyed at registration"},
                       new=False), f"correct {rb}'s date of birth")
        st, r = readiness(cp_u)
        check(f"{label}: readiness blocked naming the person '{words}'", st == 200 and r.get("blocked") is True
              and any(rb in x and words in x for x in r.get("reasons") or []), json.dumps(r)[:400])
        st, b = sign_off(cp_u)
        check(f"...and the sign-off -> 409 KYC_PEOPLE_NOT_VERIFIED naming '{words}'", st == 409
              and "KYC_PEOPLE_NOT_VERIFIED" in msg(b) and words in msg(b), f"{st} {msg(b)[:300]}")
    check("...the counterparty still byte-identical", master_snap(cp_u) == before, "")
    renewed = (TODAY + datetime.timedelta(days=3 * 365)).isoformat()
    CLEAR.append(renewed)
    must(*call("PUT", f"{IND}/{rb}", {"idExpiry": renewed, "reason": "Renewed ID card seen"}, new=False),
         f"record {rb}'s renewed ID expiry")
    verify_person(rb)
    st, r = readiness(cp_u)
    check("verified: readiness IN_FORCE, not blocked, the person VERIFIED",
          st == 200 and r.get("blocked") is False and any(p.get("individualRef") == rb and p.get("idv") == "VERIFIED"
                                                          for p in r.get("persons") or []), json.dumps(r)[:400])
    st, b = sign_off(cp_u)
    check("verified: the sign-off goes through (200)", st == 200, f"{st} {msg(b)[:200]}")
    ev = kyc_events(cp_u)
    det = json.dumps(ev)
    check("the KYC_VERIFIED event carries the gate's detail: jurisdiction, persons by reference, policy version",
          ev and "peopleGate" in det and rb in det and BH in det, det[:400])

    cp_n = bh_party("GateNode")
    rn = register(person("Gate Node Guarantor"))
    ubo_graph(cp_n, [("P9", f"Unlinked Owner {SUF}", 0.7)])
    link(cp_n, rn, "GUARANTOR")
    verify_person(rn)
    st, r = readiness(cp_n)
    check("a PERSON UBO node no person is linked to: readiness blocked naming the node",
          st == 200 and r.get("blocked") is True and any("UBO node P9 has no linked person" in s
                                                         for s in r.get("reasons") or []), json.dumps(r)[:400])
    st, b = sign_off(cp_n)
    check("...and the sign-off -> 409 naming the node", st == 409 and "P9" in msg(b), f"{st} {msg(b)[:300]}")

    cp_in = K.make_cp(f"GateIn{SUF[-4:]}", "rm.user", kyc=False)
    ri = register(person("Gate In Guarantor"))
    link(cp_in, ri, "GUARANTOR")
    st, r = readiness(cp_in)
    check("an IN-RBI counterparty: NOT_APPLICABLE / JURISDICTION_NOT_GATED", st == 200
          and r.get("gate") == "NOT_APPLICABLE" and r.get("basis") == "JURISDICTION_NOT_GATED", json.dumps(r)[:300])
    st, b = sign_off(cp_in)
    check("...and its sign-off with an unverified guarantor goes through (200)", st == 200, f"{st} {msg(b)[:200]}")
    check("...its KYC_VERIFIED event carries no peopleGate detail (NOT_APPLICABLE is byte-identical)",
          no_people_gate(kyc_events(cp_in)), "")

    cp_np = bh_party("GateNoPeople")
    st, r = readiness(cp_np)
    check("a BH-CBB counterparty with no people: NOT_APPLICABLE / NO_PEOPLE (the policy not read)",
          st == 200 and r.get("gate") == "NOT_APPLICABLE" and r.get("basis") == "NO_PEOPLE", json.dumps(r)[:300])
    st, b = sign_off(cp_np)
    check("...it signs off (200) and its KYC_VERIFIED event carries no peopleGate detail",
          st == 200 and no_people_gate(kyc_events(cp_np)), f"{st} {msg(b)[:200]}")

    print("  readiness is a person's:")
    st, b = readiness(cp_n, actor=None)
    check("no X-Actor -> 400", st == 400, str(st))
    st, b = readiness(cp_n, actor="credit.officer")
    check("a credit officer (neither individual-maintain nor individual-idv-verify) -> 403", st == 403, str(st))
    st, b = readiness(cp_n, actor="system.decision-service")
    check("a SERVICE principal -> 403 naming its kind", kind_refused(st, b, "SERVICE"), f"{st} {msg(b)[:200]}")
    for who, kind in NON_PERSONS:
        st, b = readiness(cp_n, actor=who)
        check(f"a {kind} principal HOLDING RM and COMPLIANCE -> 403 naming its kind (the person rule, not a role)",
              kind_refused(st, b, kind), f"{st} {msg(b)[:200]}")
    st, b = readiness(cp_n, actor="rm.user")
    check("the RM (individual-maintain) reads it", st == 200, str(st))

    st, _ = approve(POLICY, "DEFAULT", gate_payload(base, effective=TODAY + datetime.timedelta(days=1)))
    check("the gate re-authored effective tomorrow", st == 200, str(st))
    st, r = readiness(cp_n)
    check("not yet in force: NOT_APPLICABLE / NOT_YET_EFFECTIVE", st == 200 and r.get("gate") == "NOT_APPLICABLE"
          and r.get("basis") == "NOT_YET_EFFECTIVE", json.dumps(r)[:300])
    st, b = sign_off(cp_n)
    check("...and the blocked counterparty signs off (200)", st == 200, f"{st} {msg(b)[:200]}")
    check("...its KYC_VERIFIED event carries no peopleGate detail", no_people_gate(kyc_events(cp_n)), "")
    return base


# ---------------------------------------------------------------- 3 + 4. absorption (shared stack)

def absorption(state):
    print("\n-- 4. absorption --")
    other = K.make_cp(f"GuarCo{SUF[-4:]}", "rm.user", kyc=False)
    prof = {"keyPersons": [
        {"personType": "DIRECTOR", "name": f"Ravi Kumar {SUF}", "designation": "DIRECTOR"},
        {"personType": "DIRECTOR", "name": f"Sunil Rao {SUF}", "designation": "DIRECTOR"},
        {"personType": "KMP", "name": f"Kiran Shah {SUF}", "designation": "CFO"},
        # two more directors: the parallel same-person pair (review d-testhonesty-9)
        {"personType": "DIRECTOR", "name": f"Nadia Rao {SUF}", "designation": "DIRECTOR"},
        {"personType": "DIRECTOR", "name": f"Imran Shah {SUF}", "designation": "DIRECTOR"}],
        "shareholding": [{"holderCategory": "PROMOTER", "holderName": f"Meena Kumar {SUF}", "percentage": 40},
                         {"holderCategory": "PUBLIC", "holderName": f"Public float {SUF}", "percentage": 60}]}
    cp = K.make_cp(f"Absorb{SUF[-4:]}", "rm.user", profile=prof, kyc=False)
    cp["country"] = "IN"
    # P2: dismissed, then linked through the ordinary door (review d-correctness-2)
    ubo_graph(cp, [("P1", f"Arjun Kumar {SUF}", 0.55), ("P2", f"Farah Kumar {SUF}", 0.2)])
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": IN, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 30_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex"}, new=False), "application")
    aref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{aref}/structure", {"structureType": "SINGLE"}, new=False), "structure")
    must(*call("POST", f"/origination/api/applications/{aref}/structure/participants",
               {"role": "GUARANTOR", "name": f"Leela Kumar {SUF}", "liabilityType": "SEVERAL"}, new=False), "guarantor")
    must(*call("POST", f"/origination/api/applications/{aref}/structure/participants",
               {"role": "GUARANTOR", "name": other["legalName"], "externalRef": other["reference"]}, new=False),
         "corporate guarantor")

    def snaps():
        _, pr = call("GET", f"{CP}/{cp['id']}/profile", new=False)
        _, g = call("GET", f"{CP}/{cp['id']}/ubo/graph", new=False)
        _, s = call("GET", f"/origination/api/applications/{aref}/structure", new=False)
        # the profile's lists sit under "profile" (review T1: read at the top level they were always None)
        return canon({"profile": {k: ((pr or {}).get("profile") or {}).get(k) for k in ("keyPersons", "shareholding")},
                      "graph": {k: (g or {}).get(k) for k in ("nodes", "edges")},
                      "structure": (s or {}).get("participants"), "master": master_snap(cp)})
    snap0 = snaps()
    p0 = json.loads(snap0)["profile"] if isinstance(snap0, str) else snap0["profile"]
    check("non-vacuity: the snapshot holds the profile's key persons and shareholding",
          bool(p0.get("keyPersons")) and bool(p0.get("shareholding")), json.dumps(p0)[:300])

    st, b = candidates(cp, actor=None)
    check("candidates: no X-Actor -> 400", st == 400, str(st))
    st, b = candidates(cp, actor="credit.officer")
    check("candidates: a role without individual-maintain -> 403", st == 403, str(st))
    st, b = candidates(cp, actor="system.origination-service")
    check("candidates: a SERVICE principal -> 403 naming its kind", kind_refused(st, b, "SERVICE"), f"{st} {msg(b)[:200]}")
    for who, kind in NON_PERSONS:
        st, b = candidates(cp, actor=who)
        check(f"candidates: a {kind} principal HOLDING RM -> 403 naming its kind", kind_refused(st, b, kind),
              f"{st} {msg(b)[:200]}")
    st, L = candidates(cp)
    srcs = {s.get("sourceKind"): s.get("state") for s in (L or {}).get("sources") or []}
    check("every source is READ", st == 200 and srcs == {"PROFILE_KEY_PERSON": "READ", "PROFILE_SHAREHOLDER": "READ",
                                                         "UBO_NODE": "READ", "DEAL_GUARANTOR": "READ"}, str(srcs))
    kp = cand_of(L, "PROFILE_KEY_PERSON", "Ravi Kumar")
    kp2 = cand_of(L, "PROFILE_KEY_PERSON", "Sunil Rao")
    kp3 = cand_of(L, "PROFILE_KEY_PERSON", "Kiran Shah")
    sh = cand_of(L, "PROFILE_SHAREHOLDER")
    un = cand_of(L, "UBO_NODE", "Arjun Kumar")
    un2 = cand_of(L, "UBO_NODE", "Farah Kumar")
    kp4 = cand_of(L, "PROFILE_KEY_PERSON", "Nadia Rao")
    kp5 = cand_of(L, "PROFILE_KEY_PERSON", "Imran Shah")
    dg = cand_of(L, "DEAL_GUARANTOR")
    check("one candidate per source: five key persons, the PROMOTER holder, two PERSON nodes, the person guarantor",
          all((kp, kp2, kp3, kp4, kp5, sh, un, un2, dg))
          and all(c.get("state") == "OPEN" for c in (kp, kp2, kp3, kp4, kp5, sh, un, un2, dg)),
          json.dumps((L or {}).get("candidates"))[:600])
    names = json.dumps((L or {}).get("candidates"))
    check("a PUBLIC shareholder and a guarantor that is a counterparty are not offered",
          "Public float" not in names and other["legalName"] not in names, names[:300])
    check("the KMP key person suggests KEY_MANAGEMENT; the holder is flagged as maybe an entity; the node names its key;"
          " the guarantor its deal",
          kp3 and kp3.get("suggestedDesignation") == "KEY_MANAGEMENT" and sh and sh.get("mayBeEntity") is True
          and un and un.get("uboNodeKey") == "P1" and dg and dg.get("applicationRef") == aref, json.dumps([kp3, sh, un, dg])[:500])
    check("every candidate's key is a 64-hex keyed digest (no name in it)",
          all(len(c["sourceKey"]) == 64 and all(x in "0123456789abcdef" for x in c["sourceKey"]) for c in (kp, sh, un, dg)), "")

    refs = {k: register(person(n)) for k, n in (("kp", "Ravi Kumar"), ("kp2", "Sunil Rao"), ("sh", "Meena Kumar"),
                                                 ("un", "Arjun Kumar"), ("dg", "Leela Kumar"))}
    rk = register(person("Kiran Shah"))
    rf = register(person("Farah Kumar"))
    rp = register(person("Nadia Rao"))
    n0 = individuals_count(cp["reference"])

    st, b = absorb(cp, kp, refs["kp"], "GUARANTOR")
    check("a key person absorbed as GUARANTOR (not allowed for the kind) -> 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = absorb(cp, kp, refs["kp"], "KEY_PERSON", actor="credit.officer", designation="DIRECTOR")
    check("absorb by a role without individual-maintain -> 403", st == 403, str(st))
    st, b = absorb(cp, kp, refs["kp"], "KEY_PERSON", actor="system.decision-service", designation="DIRECTOR")
    check("absorb by a SERVICE principal -> 403 naming its kind", kind_refused(st, b, "SERVICE"), f"{st} {msg(b)[:200]}")
    for who, kind in NON_PERSONS:
        st, b = absorb(cp, kp, refs["kp"], "KEY_PERSON", actor=who, designation="DIRECTOR")
        check(f"absorb by a {kind} principal HOLDING RM -> 403 naming its kind", kind_refused(st, b, kind),
              f"{st} {msg(b)[:200]}")
    st, b = absorb(cp, kp, refs["kp"], "KEY_PERSON", actor=None, designation="DIRECTOR")
    check("absorb with no X-Actor -> 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = absorb(cp, dict(kp, sourceKey=secrets.token_hex(32)), refs["kp"], "KEY_PERSON", designation="DIRECTOR")
    check("an unknown candidate key -> 409 INDIVIDUAL_CANDIDATE_UNKNOWN", st == 409 and "INDIVIDUAL_CANDIDATE_UNKNOWN" in msg(b),
          f"{st} {msg(b)[:200]}")
    st, b = absorb(cp, dict(kp, sourceKey="not-a-key"), refs["kp"], "KEY_PERSON", designation="DIRECTOR")
    check("a malformed candidate key -> 400", st == 400, f"{st} {msg(b)[:200]}")

    out = {}
    for k, cand, role, kw in (("kp", kp, "KEY_PERSON", {"designation": "DIRECTOR"}),
                              ("sh", sh, "KEY_PERSON", {"designation": "PROMOTER"}),
                              ("un", un, "UBO", {}),
                              ("dg", dg, "GUARANTOR", {})):
        st, b = absorb(cp, cand, refs[k], role, **kw)
        out[k] = b
        check(f"{cand['sourceKind']} absorbed as {role}", st == 200 and (b or {}).get("state") == "LINKED"
              and b.get("individualRef") == refs[k] and b.get("roleId"), f"{st} {json.dumps(b)[:300]}")
    _, L2 = candidates(cp)
    for k, cand in (("kp", kp), ("sh", sh), ("un", un), ("dg", dg)):
        c = next((x for x in (L2 or {}).get("candidates") or [] if x.get("sourceKey") == cand["sourceKey"]), {})
        check(f"the list shows {cand['sourceKind']} LINKED with its person and an active role",
              c.get("state") == "LINKED" and c.get("individualRef") == refs[k] and c.get("roleActive") is True
              and c.get("decidedBy") == "rm.user", json.dumps(c)[:300])
    _, ppl = call("GET", f"{CP}/{cp['id']}/individuals", new=False)
    roles = {(r.get("individualRef"), r.get("role")) for r in ppl or [] if r.get("active")}
    check("the counterparty's people now hold the four roles (the ordinary link's rows)",
          {(refs["kp"], "KEY_PERSON"), (refs["sh"], "KEY_PERSON"), (refs["un"], "UBO"), (refs["dg"], "GUARANTOR")} <= roles,
          str(roles))
    st, b = absorb(cp, kp, refs["kp"], "KEY_PERSON", designation="DIRECTOR")
    check("absorbing a LINKED candidate again -> 409 INDIVIDUAL_CANDIDATE_DECIDED",
          st == 409 and "INDIVIDUAL_CANDIDATE_DECIDED" in msg(b), f"{st} {msg(b)[:200]}")

    def key_person_roles(ref):
        _, ppl_ = call("GET", f"{CP}/{cp['id']}/individuals", new=False)
        return sum(1 for r in ppl_ or [] if r.get("individualRef") == ref and r.get("role") == "KEY_PERSON" and r.get("active"))

    def state_now(cand):
        _, lst = candidates(cp)
        return next((x.get("state") for x in (lst or {}).get("candidates") or [] if x.get("sourceKey") == cand["sourceKey"]), None)

    # review d-testhonesty-9: the same person from a SECOND candidate in the same role (the role rule, not the candidate's)
    st, b = absorb(cp, kp2, refs["kp"], "KEY_PERSON", designation="DIRECTOR")
    check("the same person absorbed from a second candidate as KEY_PERSON -> 409 INDIVIDUAL_ROLE_ALREADY_ACTIVE",
          st == 409 and "INDIVIDUAL_ROLE_ALREADY_ACTIVE" in msg(b), f"{st} {msg(b)[:200]}")
    check("...that candidate is still OPEN, and the person holds exactly one active KEY_PERSON role",
          state_now(kp2) == "OPEN" and key_person_roles(refs["kp"]) == 1, f"{state_now(kp2)} {key_person_roles(refs['kp'])}")

    def into_rp(cand):
        return K.call("POST", f"{IND}/candidates/absorb", {
            "counterpartyId": cp["id"], "sourceKind": cand["sourceKind"], "sourceKey": cand["sourceKey"],
            "individualRef": rp, "role": "KEY_PERSON", "designation": "DIRECTOR"}, actor="rm.user")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        pair = list(ex.map(into_rp, (kp4, kp5)))
    for _, b_ in pair:
        NEW.append(json.dumps(b_, default=str))
    codes = sorted(st_ for st_, _ in pair)
    check("two candidates absorbed into ONE person in parallel: one 200, one 409 INDIVIDUAL_ROLE_ALREADY_ACTIVE",
          codes == [200, 409] and any("INDIVIDUAL_ROLE_ALREADY_ACTIVE" in msg(b_) for st_, b_ in pair if st_ == 409),
          str([(st_, msg(b_)[:120]) for st_, b_ in pair]))
    check("...exactly one active KEY_PERSON role came of it; the loser is still OPEN",
          key_person_roles(rp) == 1 and sorted([state_now(kp4), state_now(kp5)]) == ["LINKED", "OPEN"],
          f"{key_person_roles(rp)} {state_now(kp4)} {state_now(kp5)}")

    def once(_):
        return K.call("POST", f"{IND}/candidates/absorb", {
            "counterpartyId": cp["id"], "sourceKind": kp2["sourceKind"], "sourceKey": kp2["sourceKey"],
            "individualRef": refs["kp2"], "role": "KEY_PERSON", "designation": "DIRECTOR"}, actor="rm.user")
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        outs = list(ex.map(once, range(20)))
    for _, b_ in outs:
        NEW.append(json.dumps(b_, default=str))
    codes = sorted(s for s, _ in outs)
    check("twenty parallel absorbs of one candidate: one success and 19 x 409", codes.count(200) == 1
          and codes.count(409) == 19, str(codes))
    _, ppl = call("GET", f"{CP}/{cp['id']}/individuals", new=False)
    check("...and exactly one role came of it", sum(1 for r in ppl or [] if r.get("individualRef") == refs["kp2"]
                                                   and r.get("active")) == 1, "")

    st, b = decision("dismiss", cp, kp3, None)
    check("dismiss with no reason -> 400", st == 400, str(st))
    st, b = decision("dismiss", cp, kp3, "   ")
    check("dismiss with a blank reason -> 400", st == 400, str(st))
    st, b = decision("dismiss", cp, kp3, "the CFO is not a person the bank must register", actor="credit.officer")
    check("dismiss by a role without individual-maintain -> 403", st == 403, str(st))
    st, b = decision("dismiss", cp, kp3, "the CFO is not a person the bank must register", actor=None)
    check("dismiss with no X-Actor -> 400", st == 400, f"{st} {msg(b)[:200]}")
    for who, kind in (("system.origination-service", "SERVICE"),) + NON_PERSONS:
        st, b = decision("dismiss", cp, kp3, "the CFO is not a person the bank must register", actor=who)
        check(f"dismiss by a {kind} principal ({who}) -> 403 naming its kind", kind_refused(st, b, kind), f"{st} {msg(b)[:200]}")
    st, b = decision("dismiss", cp, kp3, "the CFO is not a person the bank must register")
    check("dismissed with a reason", st == 200 and (b or {}).get("state") == "DISMISSED", f"{st} {json.dumps(b)[:200]}")
    st, b = decision("dismiss", cp, kp3, "again")
    check("dismissing a DISMISSED candidate -> 409", st == 409, f"{st} {msg(b)[:200]}")
    st, b = absorb(cp, kp3, rk, "KEY_PERSON", designation="KEY_MANAGEMENT")
    check("absorbing a DISMISSED candidate -> 409 INDIVIDUAL_CANDIDATE_DECIDED",
          st == 409 and "INDIVIDUAL_CANDIDATE_DECIDED" in msg(b), f"{st} {msg(b)[:200]}")
    _, L3 = candidates(cp)
    c3 = next((x for x in (L3 or {}).get("candidates") or [] if x.get("sourceKey") == kp3["sourceKey"]), {})
    check("the list shows it DISMISSED with its reason, who and when", c3.get("state") == "DISMISSED"
          and c3.get("reason") == "the CFO is not a person the bank must register" and c3.get("decidedBy") == "rm.user"
          and c3.get("decidedAt"), json.dumps(c3)[:300])
    st, b = decision("reopen", cp, kp3, None)
    check("reopen with no reason -> 400", st == 400, str(st))
    st, b = decision("reopen", cp, kp3, "the CFO signs the guarantee after all", actor=None)
    check("reopen with no X-Actor -> 400", st == 400, f"{st} {msg(b)[:200]}")
    for who, kind in (("system.origination-service", "SERVICE"),) + NON_PERSONS:
        st, b = decision("reopen", cp, kp3, "the CFO signs the guarantee after all", actor=who)
        check(f"reopen by a {kind} principal ({who}) -> 403 naming its kind", kind_refused(st, b, kind), f"{st} {msg(b)[:200]}")
    st, b = decision("reopen", cp, kp3, "the CFO signs the guarantee after all")
    check("reopened -> OPEN", st == 200 and (b or {}).get("state") == "OPEN", f"{st} {json.dumps(b)[:200]}")
    st, b = decision("reopen", cp, kp3, "again")
    check("reopening an OPEN candidate -> 409", st == 409, f"{st} {msg(b)[:200]}")
    # review d-testhonesty-7: the dismiss / reopen reasons are encrypted on their rows (the live store, never a skip)
    at_rest = absorption_reasons(cp, kp3["sourceKey"])
    check("the dismiss and reopen reasons are stored, and neither in clear (encrypted at rest)",
          at_rest is not None and len(at_rest) == 2 and all(r for r in at_rest)
          and not any("the CFO" in r for r in at_rest), str(at_rest)[:300] if at_rest is not None else
          f"{COUNTERPARTY_DB} is not the live store (absent, or without {cp['reference']}): export the stack's HELIX_DATA_DIR")
    st, b = decision("reopen", cp, kp, "undo")
    check("reopening a LINKED candidate -> 409 (an absorbed role is ended through the role, not here)",
          st == 409, f"{st} {msg(b)[:200]}")
    st, b = absorb(cp, kp3, rk, "KEY_PERSON", designation="KEY_MANAGEMENT")
    check("reopened, it absorbs", st == 200 and (b or {}).get("state") == "LINKED", f"{st} {msg(b)[:200]}")
    # review d-correctness-2: a node an active UBO role names is not offered unless its LATEST decision here linked it
    st, b = decision("dismiss", cp, un2, "a minority holder below the threshold")
    check("the second PERSON node dismissed", st == 200 and (b or {}).get("state") == "DISMISSED", f"{st} {msg(b)[:200]}")
    link(cp, rf, "UBO", uboNodeKey="P2")
    check("...linked through the ordinary door afterwards, it is no longer offered (it is in the register)",
          state_now(un2) is None, str(state_now(un2)))
    check("...while the node absorbed here stays listed LINKED", state_now(un) == "LINKED", str(state_now(un)))

    n1 = individuals_count(cp["reference"])
    # an unreachable or stale store is a FAIL, never a skip: export the stack's HELIX_DATA_DIR to this run (review T5)
    check("no individuals row was created by any absorb (only POST /api/individuals registers)",
          n0 is not None and n1 == n0, f"{n0} -> {n1}" if n0 is not None else
          f"{COUNTERPARTY_DB} is not the live store (absent, or without {cp['reference']}): export the stack's HELIX_DATA_DIR")
    check("the profile's key persons / shareholding, the UBO graph, the counterparty master and the deal structure are"
          " byte-identical", snaps() == snap0, "")
    ev = K.audit("counterparty", "Counterparty", cp["reference"])
    NEW.append(json.dumps(ev, default=str))
    acts = {e.get("eventType") for e in ev}
    check("the trail stamps the dismiss and the reopen (reason given, not quoted)",
          {"INDIVIDUAL_CANDIDATE_DISMISSED", "INDIVIDUAL_CANDIDATE_REOPENED"} <= acts
          and "the CFO is not a person" not in json.dumps(ev), str(sorted(a for a in acts if a))[:300])
    evi = K.audit("counterparty", "Individual", refs["un"])
    NEW.append(json.dumps(evi, default=str))
    check("the person's trail stamps the absorb", any(e.get("eventType") == "INDIVIDUAL_CANDIDATE_LINKED" for e in evi),
          str([e.get("eventType") for e in evi]))
    for r_ in refs.values():
        NEW.append(json.dumps(K.audit("counterparty", "Individual", r_), default=str))
    return cp


# ---------------------------------------------------------------- 3. the private boot

def private(state, base):
    print("\n-- 3. on a private counterparty-service (config and origination behind fault proxies) --")
    cfg = IH.FaultProxy(IH.SHARED["config"])
    orig = IH.FaultProxy(IH.SHARED["origination"])
    priv = IH.PrivateCounterparty("w4d-lifecycle", proxies={"config": cfg, "origination": orig})
    try:
        priv.start()
        st, _ = approve(POLICY, "DEFAULT", gate_payload(base))
        check("the gate ON for BH-CBB effective today", st == 200, str(st))

        def party(tag):
            body = {"legalName": f"{tag} {SUF} W.L.L.", "legalForm": "PRIVATE_LTD",
                    "registrationNo": f"{random.randint(10000, 99999)}-{random.randint(1, 9)}", "jurisdiction": BH,
                    "segment": "MID_CORPORATE", "sector": "STEEL", "country": "BH", "presentationCurrency": "BHD",
                    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
                    "highRiskJurisdiction": False, "complexOwnership": False, "rmId": "rm.user"}
            c = must(*pcall(priv, "POST", "/api/counterparties", body), f"private counterparty {tag}")
            must(*pcall(priv, "PUT", f"/api/counterparties/{c['id']}/profile",
                        {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM",
                         "keyPersons": [{"personType": "DIRECTOR", "name": f"Private Director {SUF}",
                                         "designation": "DIRECTOR"}]}), f"private profile {tag}")
            return c

        def plink(c, tag):
            p = person(tag)
            ref = must(*pcall(priv, "POST", "/api/individuals", p, new=False), f"private register {tag}")["reference"]
            must(*pcall(priv, "POST", f"/api/counterparties/{c['id']}/individuals",
                        {"individualRef": ref, "role": "GUARANTOR"}, new=False), f"private link {tag}")
            return ref

        old = party("PrivOld")
        plink(old, "Priv Old Guarantor")
        db = os.path.join(priv.data_dir, "counterparty.db")
        conn = sqlite3.connect(db, timeout=30)
        try:
            (v,) = conn.execute("SELECT created_at FROM counterparties WHERE id = ?", (old["id"],)).fetchone()
            if isinstance(v, (int, float)):
                nv = v - 400 * 86400 * (1000 if v > 10 ** 11 else 1)
            else:
                d = datetime.date.fromisoformat(str(v)[:10]) - datetime.timedelta(days=400)
                nv = d.isoformat() + str(v)[10:]
            conn.execute("UPDATE counterparties SET created_at = ? WHERE id = ?", (nv, old["id"]))
            conn.commit()
        finally:
            conn.close()
        st, r = pcall(priv, "GET", f"/api/individuals/kyc-readiness?counterpartyId={old['id']}", actor="compliance.officer")
        check("a counterparty created before the effective date: NOT_APPLICABLE / CREATED_BEFORE_EFFECTIVE_FROM",
              st == 200 and r.get("basis") == "CREATED_BEFORE_EFFECTIVE_FROM", f"{st} {json.dumps(r)[:300]}")
        st, b = pcall(priv, "POST", f"/api/counterparties/{old['id']}/kyc/verify", actor="compliance.officer")
        check("...and it signs off with an unverified guarantor (200)", st == 200, f"{st} {msg(b)[:200]}")
        _, evs = pcall(priv, "GET", f"/api/audit/subject?type=Counterparty&id={q(old['reference'])}")
        check("...its KYC_VERIFIED event carries no peopleGate detail",
              no_people_gate([e for e in evs or [] if isinstance(e, dict) and e.get("eventType") == "KYC_VERIFIED"]),
              json.dumps(evs)[:300])

        withp = [party(f"PrivPeople{i}") for i in range(2)]
        for i, c in enumerate(withp):
            plink(c, f"Priv Guarantor {i}")
        nop = [party(f"PrivNoPeople{i}") for i in range(2)]

        # the deal book unreadable: the guarantor source NOT_STATED, its absorb 502, a local source still absorbs
        orig.fail(r".*")
        st, L = pcall(priv, "GET", f"/api/individuals/candidates?counterpartyId={withp[0]['id']}")
        src = next((s for s in (L or {}).get("sources") or [] if s.get("sourceKind") == "DEAL_GUARANTOR"), {})
        # review d-conformance-2: the sentence quotes the upstream's own reason (the fault proxy's message)
        check("origination unreadable: the deal-guarantor source is NOT_STATED quoting the upstream's reason, the others READ",
              st == 200 and src.get("state") == "NOT_STATED" and "fault proxy: upstream unavailable" in str(src.get("reason"))
              and all(s.get("state") == "READ" for s in L.get("sources") or [] if s.get("sourceKind") != "DEAL_GUARANTOR"),
              f"{st} {json.dumps(L)[:400]}")
        pref = must(*pcall(priv, "POST", "/api/individuals", person("Priv Absorbed"), new=False),
                    "private register")["reference"]
        st, b = pcall(priv, "POST", "/api/individuals/candidates/absorb", {
            "counterpartyId": withp[0]["id"], "sourceKind": "DEAL_GUARANTOR", "sourceKey": secrets.token_hex(32),
            "individualRef": pref, "role": "GUARANTOR", "applicationRef": "APP-NONE"})
        check("...a deal-guarantor absorb -> 502 INDIVIDUAL_CANDIDATES_UNAVAILABLE quoting it, nothing written",
              st == 502 and "INDIVIDUAL_CANDIDATES_UNAVAILABLE" in msg(b)
              and "fault proxy: upstream unavailable" in msg(b), f"{st} {msg(b)[:200]}")
        kpc = cand_of(L, "PROFILE_KEY_PERSON")
        st, b = pcall(priv, "POST", "/api/individuals/candidates/absorb", {
            "counterpartyId": withp[0]["id"], "sourceKind": kpc["sourceKind"], "sourceKey": kpc["sourceKey"],
            "individualRef": pref, "role": "KEY_PERSON", "designation": "DIRECTOR"}) if kpc else (0, None)
        check("...while a profile key person still absorbs (a local source)", st == 200, f"{st} {msg(b)[:200]}")
        orig.fail()

        # the policy unreadable: gate ON, then OFF
        for label, payload, i in (("ON", gate_payload(base), 0), ("OFF", copy.deepcopy(base), 1)):
            st, _ = approve(POLICY, "DEFAULT", payload)
            check(f"gate {label} on config-service", st == 200, str(st))
            cfg.fail(r"/api/masters/INDIVIDUAL_IDENTITY_POLICY")
            try:
                st, r = pcall(priv, "GET", f"/api/individuals/kyc-readiness?counterpartyId={withp[i]['id']}",
                              actor="compliance.officer")
                check(f"gate {label}, the policy unreadable: readiness of a counterparty with people -> 502",
                      st == 502 and "KYC_PEOPLE_GATE_UNAVAILABLE" in msg(r), f"{st} {msg(r)[:200]}")
                st, b = pcall(priv, "POST", f"/api/counterparties/{withp[i]['id']}/kyc/verify", actor="compliance.officer")
                check(f"gate {label}, the policy unreadable: its sign-off -> 502, nothing written",
                      st == 502 and "KYC_PEOPLE_GATE_UNAVAILABLE" in msg(b), f"{st} {msg(b)[:200]}")
                st, b = pcall(priv, "POST", f"/api/counterparties/{nop[i]['id']}/kyc/verify", actor="compliance.officer")
                check(f"gate {label}, the policy unreadable: a counterparty with no people signs off (200)", st == 200,
                      f"{st} {msg(b)[:200]}")
            finally:
                cfg.fail()
            st, c = pcall(priv, "GET", f"/api/counterparties/{withp[i]['id']}")
            check(f"gate {label}: the refused counterparty is not signed off", st == 200
                  and str(c.get("kycStatus") or c.get("status")) != "VERIFIED", json.dumps(c)[:200])
    finally:
        priv.stop()
        cfg.stop()
        orig.stop()


# ---------------------------------------------------------------- 5. P1d

# the running-bank procedure's lists (docs/INDIVIDUALS.md §11): what a deployment seeded before Theme P lacks
PROCEDURE_PII = [("CPR", "Bahrain CPR (personal number)", ["cpr", "cprNumber"], "^[0-9]{9}$", 3),
                 ("DATE_OF_BIRTH", "Date of birth", ["dateOfBirth"], None, 0),
                 ("NATIONALITY", "Nationality", ["nationality"], "^[A-Z]{2}$", 0)]
PROCEDURE_CATEGORIES = ["INDIVIDUALS", "INDIVIDUAL_IDV_CHECKS", "INDIVIDUAL_ROLES", "INDIVIDUAL_ABSORPTIONS",
                        "INDIVIDUAL_SCREENINGS"]
PROCEDURE_NEW_KEYS = [("FIELD_POLICY", "INDIVIDUAL"), (POLICY, "DEFAULT"), ("RETENTION_RULE", "INDIVIDUALS"),
                      ("RETENTION_RULE", "INDIVIDUAL_IDV_CHECKS"), ("RETENTION_RULE", "INDIVIDUAL_ROLES"),
                      ("RETENTION_RULE", "INDIVIDUAL_ABSORPTIONS"), ("RETENTION_RULE", "INDIVIDUAL_SCREENINGS"),
                      ("EXTERNAL_DATA_DOMAIN", "SCREENING_RT_PERSON"),
                      ("EXTERNAL_DATA_PROVIDER", "STUB_SCREENING_RT_PERSON"),
                      ("EXTERNAL_DATA_ROUTING", "SCREENING_RT_PERSON"),
                      ("EMAIL_TEMPLATE", "INDIVIDUAL_ID_EXPIRING"), ("EMAIL_TEMPLATE", "INDIVIDUAL_ID_EXPIRED"),
                      ("NOTIFICATION_ROUTE", "INDIVIDUAL_ID_EXPIRING"), ("NOTIFICATION_ROUTE", "INDIVIDUAL_ID_EXPIRED")]


def country_add(cur, fresh):
    """Step 1: insert {BH, Bahrain} directly after QA."""
    vals = cur["values"]
    if any(v.get("code") == "BH" for v in vals):
        return cur
    qa = next(i for i, v in enumerate(vals) if v.get("code") == "QA")
    vals.insert(qa + 1, copy.deepcopy(next(v for v in fresh["values"] if v.get("code") == "BH")))
    return cur


def pii_add(cur, fresh):
    """Step 2: append CPR, DATE_OF_BIRTH, NATIONALITY exactly as PiiMaskingPolicy.defaults() states them."""
    have = {i.get("kind") for i in cur["identifiers"]}
    for kind, label, fields, pattern, keep in PROCEDURE_PII:
        if kind not in have:
            cur["identifiers"].append({"kind": kind, "label": label, "fields": list(fields), "pattern": pattern,
                                       "keepLast": keep})
    return cur


def purpose_add(cur, fresh):
    """Step 3: append the individual categories, in the documented order."""
    for c in PROCEDURE_CATEGORIES:
        if c not in cur["dataCategories"]:
            cur["dataCategories"].append(c)
    return cur


def integrator(state):
    print("\n-- 5. BH in COUNTRY and the running-bank procedure --")
    steps = [("CODE_VALUE", "COUNTRY", lambda p: dict(p, values=[v for v in p["values"] if v.get("code") != "BH"]), country_add),
             ("PII_MASKING_POLICY", "DEFAULT", lambda p: dict(p, identifiers=[i for i in p["identifiers"]
                                                                              if i.get("kind") not in {k[0] for k in PROCEDURE_PII}]), pii_add),
             ("PROCESSING_PURPOSE", "KYC_AML", lambda p: dict(p, dataCategories=[c for c in p["dataCategories"]
                                                                                if c not in PROCEDURE_CATEGORIES]), purpose_add),
             ("PROCESSING_PURPOSE", "CREDIT_APPRAISAL", lambda p: dict(p, dataCategories=[c for c in p["dataCategories"]
                                                                                         if c not in PROCEDURE_CATEGORIES]), purpose_add)]
    fresh = {}
    for mtype, key, _, _ in steps:
        rec = master_get(mtype, key)
        # review d-testhonesty-6: every one of these is a shipped seed, so its absence is a FAIL, never a skip
        check(f"{mtype}/{key} is held (a shipped seed)", rec is not None, "")
        if rec is None:
            continue
        fresh[(mtype, key)] = copy.deepcopy(rec["payload"])
    state["procedure_fresh"] = fresh
    state["procedure_changed"] = set()
    c = fresh.get(("CODE_VALUE", "COUNTRY"))
    codes = [v.get("code") for v in (c or {}).get("values") or []]
    check("COUNTRY offers BH (Bahrain) directly after QA", "BH" in codes and "QA" in codes
          and codes.index("BH") == codes.index("QA") + 1
          and next(v for v in c["values"] if v.get("code") == "BH").get("label") == "Bahrain", str(codes))
    for mtype, key, remove, add in steps:
        if (mtype, key) not in fresh:
            continue
        older = remove(copy.deepcopy(fresh[(mtype, key)]))
        st, b = approve(mtype, key, older)
        check(f"simulated pre-Theme-P install: {mtype}/{key} without the Theme P items", st == 200, f"{st} {msg(b)[:200]}")
        if st == 200:
            state["procedure_changed"].add((mtype, key))
    st, sub = call("POST", "/config/api/masters/CODE_VALUE", {"recordKey": "COUNTRY", "payload": country_add(
        copy.deepcopy(master_get("CODE_VALUE", "COUNTRY")["payload"]), fresh[("CODE_VALUE", "COUNTRY")])},
        actor="config.admin", new=False)
    st, b = (call("POST", f"/config/api/masters/records/{sub.get('id')}/approve", actor="config.admin", new=False)
             if st == 200 else (st, sub))
    check("a procedure step approved by its own maker is refused", st in (403, 409), f"{st} {msg(b)[:200]}")
    if isinstance(sub, dict) and sub.get("id"):
        # leave no pending maker-only version in the approval queue (review T7)
        rst, rb = call("POST", f"/config/api/masters/records/{sub['id']}/reject?comment=suite%20cleanup",
                       actor="config.checker", new=False)
        check("...and that pending self-approved version is rejected (nothing left in the queue)", rst == 200,
              f"{rst} {msg(rb)[:200]}")
    for mtype, key, _, add in steps:
        if (mtype, key) not in fresh:
            continue
        cur = copy.deepcopy(master_get(mtype, key)["payload"])
        st, b = approve(mtype, key, add(cur, fresh[(mtype, key)]))
        now = (master_get(mtype, key) or {}).get("payload")
        # the found payload plus the step's items: on a fresh install the step adds nothing to it (the two are equal);
        # on a data dir seeded by an earlier release it is exactly what a running bank lands on
        expected = add(copy.deepcopy(fresh[(mtype, key)]), fresh[(mtype, key)])
        same = canon(now) == canon(expected)
        check(f"procedure step {mtype}/{key}: maker != checker, landing exactly on the fresh-install payload",
              st == 200 and same, f"{st} {msg(b)[:200]}")
        if same and canon(expected) == canon(fresh[(mtype, key)]):
            state["procedure_changed"].discard((mtype, key))
    for mtype, key in PROCEDURE_NEW_KEYS:
        check(f"step 4: the new-key record {mtype}/{key} is held (seeded absent-only on restart)",
              master_get(mtype, key) is not None, "")


# ---------------------------------------------------------------- the suite

def sweep():
    print("\n-- 6. no clear national ID, date of birth or ID expiry --")
    leaked = sorted({c for c in CLEAR if any(c in t for t in NEW)})
    check(f"none of the {len(CLEAR)} clear values in any of the {len(NEW)} new responses, refusals or audit trails read",
          not leaked, str(leaked))


def cleanup(state):
    if state.get("ekyc_changed") and state.get("ekyc_provider") is not None:
        st = approve("EXTERNAL_DATA_PROVIDER", EKYC_PROVIDER, state["ekyc_provider"])[0]
        check(f"cleanup: {EKYC_PROVIDER} restored as found", st == 200, str(st))
    if state.get("ekyc_stub") is not None:
        state["ekyc_stub"].stop()
    if state.get("policy") is not None:
        st = approve(POLICY, "DEFAULT", state["policy"])[0]
        check("cleanup: the individuals policy restored as found (no gate)", st == 200, str(st))
    if state.get("field_policy") is not None and not state.get("field_policy_restored"):
        st = approve("FIELD_POLICY", "INDIVIDUAL", state["field_policy"])[0]
        check("cleanup: FIELD_POLICY INDIVIDUAL restored", st == 200, str(st))
    for mtype, key in sorted(state.get("procedure_changed") or ()):
        st = approve(mtype, key, state["procedure_fresh"][(mtype, key)])[0]
        check(f"cleanup: {mtype}/{key} restored to the fresh-install payload", st == 200, str(st))


def main():
    print(f"== e2e_individuals_lifecycle: Theme P week 4 — gate, absorption, field policy (gateway {K.GW}) ==")
    state = {}
    try:
        IH.seed_principal(AI_AGENT, "People agent (regression)", ["AI_AGENT", "RM", "COMPLIANCE"])
        IH.seed_principal(DECLARED, "People batch identity (regression)", ["RM", "COMPLIANCE"], kind="SERVICE")
        field_policy(state)
        base = gate(state)
        absorption(state)
        private(state, base)
        integrator(state)
        sweep()
    except K.Abort as e:
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        cleanup(state)
    sys.exit(K.summary("e2e_individuals_lifecycle"))


if __name__ == "__main__":
    main()
