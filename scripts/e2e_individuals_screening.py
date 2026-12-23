#!/usr/bin/env python3
"""
Theme P week 4 (P2a) — per-person screening through the external data hub (docs/INDIVIDUALS.md §7a,
docs/INTEGRATIONS.md §2d-P).

Through the gateway on the shared stack, against the contract stub (scripts/external_data_stub.py, OS-assigned port):

  1. the act's gates: X-Actor 400, a SERVICE principal 403, no screening block in the policy 409
     INDIVIDUAL_SCREENING_NOT_CONFIGURED; the validator refuses a malformed block (a FACTS domain, an undeclared key, a
     bad validForDays, requireScreening with no block) at submit (400);
  2. configured, but the shipped provider unapproved: the hub's own 409 passes through and the stub is never called;
     a person with no role on the counterparty is 409 INDIVIDUAL_SCREENING_NO_ROLE;
  3. approved: a clean answer LANDS and reads CLEAR; the stub received the name and nationality and NO date of birth;
     the same answer again is REPEATED_CURRENT (no new hit); the screening counts only on the counterparty it was asked on;
  4. an adverse answer reads MATCH_OPEN, its hits OPEN on the counterparty and tagged with the hub record; the KYC
     sign-off is 409; the person screened first still reads CLEAR (their own pinned record); with the people gate's
     requireScreening the readiness names the screening state; disposed, the state is DISPOSED and the gate passes;
  5. two people with names of the same length and the same last three letters, same nationality, under ONE fixed
     provider reference and a fixed answer: the second is 409 UNATTRIBUTABLE (the stub answered both, the hub said
     DUPLICATE), nothing recorded for them;
  6. the provider down: 502, no row; a name correction makes the screening STALE (and the gate blocks);
  7. no clear national ID, date of birth or ID expiry in any new response, refusal or audit trail the suite read;
     nothing wrote the person row, the counterparty master's identity or a KYC status (outside the sign-off itself).
On exit the suite restores the identity policy and the stub provider record exactly as it found them.
"""
import copy
import datetime
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import check, must, msg, canon, SUF  # noqa: E402

IND = "/counterparty/api/individuals"
CP = "/counterparty/api/counterparties"
XD = "/counterparty/api/external-data"
BH = "BH-CBB"
POLICY = "INDIVIDUAL_IDENTITY_POLICY"
DOMAIN = "SCREENING_RT_PERSON"
PROVIDER = "STUB_SCREENING_RT_PERSON"
PREFIX = "pscr"
TODAY = datetime.datetime.now(datetime.timezone.utc).date()
NEW = []
CLEAR = []
# letters only: the domain's personName pattern refuses digits
TAG = "".join("abcdefghij"[int(c)] for c in SUF)
FIXED = {"name": None}   # when set, the stub answers every person with this screened name (a canned vendor answer)


def stub_answer(subject, mode):
    name = FIXED["name"] or subject.get("personName") or "Unknown Person"
    hit = mode in ("adverse", "match")
    return {"screenedName": name, "lists": ["UN", "OFAC", "EU", "LOCAL"],
            "matches": [{"list": "OFAC", "name": name.upper(), "score": 0.93, "risk": "HIGH",
                         "fields": ["name", "nationality"]}] if hit else []}


XS.EXTRA["screening_rt_person"] = stub_answer


def call(method, path, body=None, actor="rm.user", new=True):
    st, b = K.call(method, path, body, actor=actor)
    if new:
        NEW.append(json.dumps(b, default=str) if not isinstance(b, str) else b)
    return st, b


def master_get(mtype, key):
    st, rec = call("GET", f"/config/api/masters/{mtype}/{key}", actor=None, new=False)
    return rec if st == 200 and isinstance(rec, dict) else None


def approve(mtype, key, payload, maker="config.admin", checker="config.checker"):
    st, rec = call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "payload": payload}, actor=maker, new=False)
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor=checker, new=False)


def person(first, last, nationality="BH"):
    nid = str(random.randint(100_000_000, 999_999_999))
    dob = f"19{random.randint(50, 79)}-{random.randint(1, 12):02d}-{random.randint(10, 28)}"
    exp = f"20{random.randint(31, 39)}-{random.randint(1, 12):02d}-{random.randint(10, 28)}"
    CLEAR.extend([nid, dob, exp])
    return {"fullName": f"{first} {last}", "idType": "CPR", "issuingCountry": "BH", "nationalId": nid,
            "nationality": nationality, "dateOfBirth": dob, "idExpiry": exp}


def register(p):
    return must(*call("POST", IND, p, new=False), f"register {p['fullName']}")["reference"]


def link(cp, ref, role="KEY_PERSON", **kw):
    body = {"individualRef": ref, "role": role}
    body.update(kw or {"designation": "DIRECTOR"} if role == "KEY_PERSON" else kw)
    return must(*call("POST", f"{CP}/{cp['id']}/individuals", body, new=False), f"link {ref} as {role}")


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


def screen(ref, cp, actor="analyst.user", provider=None):
    body = {"counterpartyId": cp["id"]}
    if provider:
        body["providerCode"] = provider
    return call("POST", f"{IND}/{ref}/screening", body, actor=actor)


def read(ref, cp, actor="compliance.officer"):
    return call("GET", f"{IND}/{ref}/screening?counterpartyId={cp['id']}", actor=actor)


def state_of(ref, cp):
    st, b = read(ref, cp)
    return ((b or {}).get("screening") or {}).get("state") if st == 200 else f"HTTP {st}"


def rows_of(ref, cp):
    st, b = read(ref, cp)
    return (b or {}).get("screenings") or [] if st == 200 else None


def hits_of(cp):
    # the hits and call rows are swept for the clear ID and date of birth too (review T4)
    st, b = call("GET", f"{CP}/{cp['id']}/screening")
    return b if st == 200 and isinstance(b, list) else []


def person_row(ref):
    st, b = call("GET", f"{IND}/{ref}", actor="compliance.officer", new=False)
    b = dict(b or {})
    for k in ("roles", "idv", "updatedAt"):
        b.pop(k, None)
    return canon(b)


def master_snap(cp):
    _, c = call("GET", f"{CP}/{cp['id']}", new=False)
    c = dict(c or {})
    # the sign-off itself writes the KYC status and its stamps; everything else must not move
    for k in ("lastActivityAt", "updatedAt", "kycStatus", "verifiedAt", "verifiedBy", "reKycDueDate"):
        c.pop(k, None)
    return canon(c)


def master_full(cp):
    """The whole counterparty master, KYC status and its stamps included (review T3): a screening writes none of it."""
    _, c = call("GET", f"{CP}/{cp['id']}", new=False)
    c = dict(c or {})
    for k in ("lastActivityAt", "updatedAt"):
        c.pop(k, None)
    return canon(c)


def verify_person(ref):
    import base64
    body = {"subjectType": "Individual", "subjectRef": ref, "filename": "cpr_card.txt", "contentType": "text/plain",
            "contentBase64": base64.b64encode(f"CPR card for {ref}, front and back seen".encode()).decode()}
    doc = must(*call("POST", "/counterparty/api/documents", body, actor="analyst.user", new=False), f"ID document {ref}")
    c = must(*call("POST", f"{IND}/{ref}/idv/manual", {"documentId": doc["id"], "documentKind": "ID_CARD"},
                   actor="analyst.user", new=False), f"manual check {ref}")
    must(*call("POST", f"{IND}/{ref}/idv/{c['id']}/verify", {"reason": "CPR card seen against the original"},
               actor="compliance.officer", new=False), f"verify {ref}")


def readiness_of(cp):
    st, r = call("GET", f"{IND}/kyc-readiness?counterpartyId={cp['id']}", actor="compliance.officer")
    return st, r or {}


def screening_payload(base, **over):
    p = copy.deepcopy(base)
    sc = {"domain": DOMAIN, "nameKey": "personName", "nationalityKey": "nationality", "validForDays": 365}
    sc.update(over)
    p["screening"] = sc
    return p


def last_call(cp):
    st, b = call("GET", f"{XD}/calls?counterpartyRef={K.q(cp['reference'])}")
    rows = [r for r in (b or []) if isinstance(r, dict) and r.get("domain") == DOMAIN] if st == 200 else []
    return max(rows, key=lambda r: r.get("id") or 0) if rows else {}


def events(ref, kind):
    evs = K.audit("counterparty", "Individual", ref)
    NEW.append(json.dumps(evs, default=str))
    return [e for e in evs if e.get("eventType") == kind]


# ---------------------------------------------------------------- the suite

def run(stub, state):
    pol = master_get(POLICY, "DEFAULT")
    base = copy.deepcopy((pol or {}).get("payload") or {})
    state["policy"] = copy.deepcopy(base)
    prov = master_get("EXTERNAL_DATA_PROVIDER", PROVIDER)
    state["provider"] = copy.deepcopy((prov or {}).get("payload") or None)
    check("the shipped person-screening domain, its unapproved stub provider and its routing are held",
          master_get("EXTERNAL_DATA_DOMAIN", DOMAIN) is not None and prov is not None
          and prov["payload"].get("approved") is False and master_get("EXTERNAL_DATA_ROUTING", DOMAIN) is not None,
          json.dumps((prov or {}).get("payload"))[:200])
    check("the shipped individuals policy carries no screening block", "screening" not in base, str(list(base)))

    print("\n-- 1. the act's gates and the validator --")
    cp_a = bh_party("ScrA")
    p1 = register(person("Layla", f"Haddad{TAG}"))
    link(cp_a, p1)
    st, b = call("POST", f"{IND}/{p1}/screening", {"counterpartyId": cp_a["id"]}, actor=None)
    check("no X-Actor -> 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = screen(p1, cp_a, actor="system.suite")
    check("a SERVICE principal -> 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = screen(p1, cp_a)
    check("no screening block in the policy -> 409 INDIVIDUAL_SCREENING_NOT_CONFIGURED",
          st == 409 and "INDIVIDUAL_SCREENING_NOT_CONFIGURED" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = read(p1, cp_a)
    check("...and the read says the same (409)", st == 409 and "NOT_CONFIGURED" in msg(b), f"{st} {msg(b)[:200]}")
    bad = [("a FACTS domain", screening_payload(base, domain="BH_EKYC")),
           ("an undeclared nameKey", screening_payload(base, nameKey="fullName")),
           ("the same key twice", screening_payload(base, nationalityKey="personName")),
           ("validForDays 0", screening_payload(base, validForDays=0)),
           ("an unknown key", screening_payload(base, dateOfBirthKey="dob"))]
    nogate = copy.deepcopy(base)
    nogate["kycSignOffGate"] = [{"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": TODAY.isoformat(),
                                 "roles": ["KEY_PERSON"], "requireUboCoverage": False, "requireScreening": True}]
    bad.append(("requireScreening with no screening block", nogate))
    for why, p in bad:
        st, b = call("POST", f"/config/api/masters/{POLICY}", {"recordKey": "DEFAULT", "payload": p},
                     actor="config.admin", new=False)
        check(f"a policy with {why} -> 400 at submit", st == 400, f"{st} {msg(b)[:200]}")

    st, _ = approve(POLICY, "DEFAULT", screening_payload(base))
    check("the screening block ON (SCREENING_RT_PERSON, name + nationality, 365 days) by maker-checker", st == 200, str(st))
    state["policy_changed"] = True

    print("\n-- 2. unapproved provider; no role --")
    full_a0 = master_full(cp_a)
    # pointed at the stub but NOT approved, so the refusal can only be the approval check (review T2: with no endpoint
    # the hub refuses on "not connected" with the same code, which would hide a missing approval check)
    st, _ = approve("EXTERNAL_DATA_PROVIDER", PROVIDER, dict(state["provider"], baseUrl=f"{stub.base}/{PREFIX}",
                                                             host="127.0.0.1", approved=False))
    check("the provider pointed at the stub, still unapproved, by maker-checker", st == 200, str(st))
    state["provider_changed"] = True
    st, b = screen(p1, cp_a)
    check("the provider unapproved: the hub's refusal passes through (409), naming the approval",
          st == 409 and "not approved in the governed registry" in json.dumps(b, default=str), f"{st} {msg(b)[:300]}")
    check("...the stub was never called", len(stub.hits(PREFIX)) == 0, str(len(stub.hits(PREFIX))))
    check("...audited INDIVIDUAL_SCREENING_NOT_PERFORMED, nothing recorded",
          events(p1, "INDIVIDUAL_SCREENING_NOT_PERFORMED") and rows_of(p1, cp_a) == [], "")
    cp_b = bh_party("ScrB")
    st, b = screen(p1, cp_b)
    check("a person with no role on the counterparty -> 409 INDIVIDUAL_SCREENING_NO_ROLE",
          st == 409 and "INDIVIDUAL_SCREENING_NO_ROLE" in msg(b), f"{st} {msg(b)[:200]}")

    payload = dict(state["provider"], baseUrl=f"{stub.base}/{PREFIX}", host="127.0.0.1",
                   licenceReference="SUITE-LIC-PSCR", coverage="Global lists (suite)", approved=True)
    st, _ = approve("EXTERNAL_DATA_PROVIDER", PROVIDER, payload)
    check("the stub provider approved on the loopback stub by maker-checker", st == 200, str(st))
    state["provider_changed"] = True

    print("\n-- 3. a clean answer; a repeat; one counterparty only --")
    row_before = person_row(p1)
    st, b = screen(p1, cp_a)
    sc = (b or {}).get("screening") or {}
    check("a clean answer LANDS and reads CLEAR", st == 200 and b.get("outcome") == "LANDED" and b.get("result") == "CLEAR"
          and sc.get("state") == "CLEAR" and sc.get("passes") is True, f"{st} {json.dumps(b)[:400]}")
    rec1 = (b or {}).get("hubRecordId")
    check("...pinning the hub record, call, evidence hash and a masked subject",
          rec1 and b.get("callUid") and b.get("evidenceSha256") and "*" in (b.get("subjectMasked") or ""), "")
    reqs = stub.hits(PREFIX)
    body = json.dumps(reqs[-1]["body"]) if reqs else ""
    subj = (reqs[-1]["body"].get("subject") or {}) if reqs else {}
    check("the stub received the person's name and nationality",
          subj.get("personName") == f"Layla Haddad{TAG}" and subj.get("nationality") == "BH", json.dumps(subj)[:200])
    check("...and NO date of birth (no key, no value)", "birth" not in body.lower() and "dob" not in body.lower()
          and not any(c in body for c in CLEAR), body[:300])
    st, r = read(p1, cp_a)
    check("the read agrees (CLEAR, one row)", st == 200 and r["screening"]["state"] == "CLEAR"
          and len(r["screenings"]) == 1, json.dumps(r)[:300])
    n_hits = len(hits_of(cp_a))
    st, b = screen(p1, cp_a)
    check("the same answer again is REPEATED_CURRENT on the same record, still CLEAR",
          st == 200 and b.get("outcome") == "REPEATED_CURRENT" and b.get("hubRecordId") == rec1
          and b["screening"]["state"] == "CLEAR", f"{st} {json.dumps(b)[:300]}")
    check("...no new hit", len(hits_of(cp_a)) == n_hits, "")
    link(cp_b, p1)
    check("the screening counts only on the counterparty it was asked on (NONE on another)",
          state_of(p1, cp_b) == "NONE", state_of(p1, cp_b))
    check("the person row is byte-identical", person_row(p1) == row_before, "")

    print("\n-- 4. an adverse answer; the people gate --")
    p2 = register(person("Omar", f"Salman{TAG}"))
    link(cp_a, p2)
    stub.set(PREFIX, mode="adverse")
    st, b = screen(p2, cp_a)
    sc = (b or {}).get("screening") or {}
    check("an adverse answer LANDS as MATCH, state MATCH_OPEN", st == 200 and b.get("result") == "MATCH"
          and sc.get("state") == "MATCH_OPEN" and sc.get("openHits") == 1, f"{st} {json.dumps(b)[:400]}")
    rec2 = (b or {}).get("hubRecordId")
    tagged = [h for h in hits_of(cp_a) if h.get("externalRecordId") == rec2]
    check("...its hit OPEN on the counterparty, tagged with the hub record",
          len(tagged) == 1 and tagged[0].get("disposition") == "OPEN", json.dumps(tagged)[:300])
    check("the person screened first still reads CLEAR (their own pinned record)", state_of(p1, cp_a) == "CLEAR",
          state_of(p1, cp_a))
    check("every screening so far (refused, clean, repeat, adverse) left the counterparty master byte-identical, its "
          "KYC status included", master_full(cp_a) == full_a0, "")
    master_before = master_snap(cp_a)
    st, b = call("POST", f"{CP}/{cp_a['id']}/kyc/verify", actor="compliance.officer")
    check("the KYC sign-off is 409 while the person's hit is open", st == 409, f"{st} {msg(b)[:200]}")
    gated = screening_payload(base)
    gated["kycSignOffGate"] = [{"jurisdictions": [BH], "appliesTo": "ALL", "effectiveFrom": TODAY.isoformat(),
                                "roles": ["KEY_PERSON"], "requireUboCoverage": False, "requireScreening": True}]
    st, _ = approve(POLICY, "DEFAULT", gated)
    check("the people gate ON for BH-CBB key persons with requireScreening", st == 200, str(st))
    verify_person(p1)
    verify_person(p2)
    st, r = readiness_of(cp_a)
    by = {p["individualRef"]: p for p in r.get("persons") or []}
    check("readiness: the person with an open match is blocked naming MATCH_OPEN, the clear one passes",
          st == 200 and r.get("blocked") is True and by.get(p2, {}).get("screening") == "MATCH_OPEN"
          and by.get(p2, {}).get("passes") is False and by.get(p1, {}).get("passes") is True
          and by.get(p1, {}).get("screening") == "CLEAR" and r.get("entry", {}).get("requireScreening") is True,
          json.dumps(r)[:500])
    for h in tagged:
        must(*call("POST", f"{CP}/screening/{h['id']}/disposition",
                   {"disposition": "FALSE_POSITIVE", "note": "lane d e2e: a different person of the same name"},
                   actor="compliance.officer", new=False), f"dispose hit {h['id']}")
    check("disposed, the state is DISPOSED", state_of(p2, cp_a) == "DISPOSED", state_of(p2, cp_a))
    st, r = readiness_of(cp_a)
    check("...and the readiness passes", st == 200 and r.get("blocked") is False, json.dumps(r)[:300])
    st, b = call("POST", f"{CP}/{cp_a['id']}/kyc/verify", actor="compliance.officer")
    check("the KYC sign-off goes through (200)", st == 200, f"{st} {msg(b)[:200]}")
    check("the counterparty master's identity is byte-identical", master_snap(cp_a) == master_before, "")
    p3 = register(person("Noor", f"Jaber{TAG}"))
    link(cp_a, p3)
    verify_person(p3)
    st, r = readiness_of(cp_a)
    by = {p["individualRef"]: p for p in r.get("persons") or []}
    check("a verified person never screened blocks the gate naming NONE",
          st == 200 and r.get("blocked") is True and by.get(p3, {}).get("screening") == "NONE"
          and "not been screened" in (by.get(p3, {}).get("reason") or ""), json.dumps(r)[:400])
    st, _ = approve(POLICY, "DEFAULT", screening_payload(base))
    check("the people gate OFF again (screening block kept)", st == 200, str(st))

    print("\n-- 5. two same-tail names under one fixed reference --")
    stub.set(PREFIX, mode="ok", reference=f"CASE-{SUF}")
    FIXED["name"] = "Canned Answer Subject"
    cp_c = bh_party("ScrC")
    # same length, same last three letters, same nationality: the masks are equal
    p4 = register(person("Ahmed", f"Karimi{TAG}xy"))
    p5 = register(person("Hamed", f"Taromi{TAG}xy"))
    link(cp_c, p4)
    link(cp_c, p5)
    n_req = len(stub.hits(PREFIX))
    st, b = screen(p4, cp_c)
    check("the first LANDS", st == 200 and b.get("outcome") == "LANDED", f"{st} {json.dumps(b)[:300]}")
    st, b = screen(p5, cp_c)
    check("the second (same masked subject, same reference, same answer) -> 409 INDIVIDUAL_SCREENING_UNATTRIBUTABLE",
          st == 409 and "INDIVIDUAL_SCREENING_UNATTRIBUTABLE" in msg(b), f"{st} {msg(b)[:300]}")
    check("...the stub answered both", len(stub.hits(PREFIX)) == n_req + 2, str(len(stub.hits(PREFIX)) - n_req))
    lc = last_call(cp_c)
    check("...the hub said DUPLICATE", lc.get("outcome") == "DUPLICATE" or lc.get("duplicate") is True,
          json.dumps(lc)[:300])
    check("...nothing recorded for the second person", rows_of(p5, cp_c) == [] and state_of(p5, cp_c) == "NONE", "")
    ev = events(p5, "INDIVIDUAL_SCREENING_NOT_PERFORMED")
    check("...audited NOT_PERFORMED with code UNATTRIBUTABLE",
          any((e.get("detail") or {}).get("code") == "UNATTRIBUTABLE" for e in ev), json.dumps(ev)[:300])
    FIXED["name"] = None
    stub.set(PREFIX, reference="")

    print("\n-- 6. the provider down; a name correction --")
    stub.set(PREFIX, mode="down")
    before = rows_of(p4, cp_c)
    st, b = screen(p4, cp_c)
    check("the provider down -> 502 INDIVIDUAL_SCREENING_NOT_PERFORMED (not a clean result)",
          st == 502 and "NOT_PERFORMED" in msg(b), f"{st} {msg(b)[:200]}")
    check("...no row written", rows_of(p4, cp_c) == before, "")
    stub.set(PREFIX, mode="ok")
    st, b = call("PUT", f"{IND}/{p1}", {"fullName": f"Laila Haddad{TAG}", "reason": "Name mis-keyed at registration"},
                 new=False)
    check("a name correction (200)", st == 200, f"{st} {msg(b)[:200]}")
    check("...makes the screening STALE", state_of(p1, cp_a) == "STALE", state_of(p1, cp_a))
    st, r = read(p1, cp_a)
    check("...its row says the identity moved", st == 200 and r["screenings"][0]["identityUnchanged"] is False, "")
    st, b = screen(p1, cp_a)
    check("screened again on the corrected name: CLEAR", st == 200 and b["screening"]["state"] == "CLEAR",
          f"{st} {json.dumps(b)[:300]}")
    st, b = read(p1, cp_a, actor="credit.officer")
    check("the read is a person's who maintains or verifies people (credit officer 403)", st == 403, f"{st} {msg(b)[:200]}")

    print("\n-- 7. clear values --")
    every_req = json.dumps([h["body"] for h in stub.hits(PREFIX)])
    check("no date of birth or ID expiry reached the stub in any request", "dateOfBirth" not in every_req
          and not any(c in every_req for c in CLEAR), "")
    for ref in (p1, p2, p4, p5):
        events(ref, "INDIVIDUAL_SCREENED")
    leaked = sorted({c for c in CLEAR if any(c in t for t in NEW)})
    check(f"none of the {len(CLEAR)} clear values in any of the {len(NEW)} new responses, refusals or audit trails read",
          not leaked, str(leaked))


def cleanup(state):
    FIXED["name"] = None
    if state.get("policy_changed"):
        st = approve(POLICY, "DEFAULT", state["policy"])[0]
        check("cleanup: the individuals policy restored as found", st == 200, str(st))
    if state.get("provider_changed") and state.get("provider") is not None:
        st = approve("EXTERNAL_DATA_PROVIDER", PROVIDER, state["provider"])[0]
        check("cleanup: the stub provider restored as found (unapproved)", st == 200, str(st))


def main():
    print(f"== e2e_individuals_screening: Theme P week 4 — per-person screening (gateway {K.GW}) ==")
    stub = XS.Stub()
    state = {}
    try:
        run(stub, state)
    except K.Abort as e:
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        cleanup(state)
        stub.stop()
    sys.exit(K.summary("e2e_individuals_screening"))


if __name__ == "__main__":
    main()
