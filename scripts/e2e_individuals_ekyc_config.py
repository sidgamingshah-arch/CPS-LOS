#!/usr/bin/env python3
"""
Theme P week 4 (P2d) — the eKYC pattern is configuration, not code (docs/INDIVIDUALS.md §10).

Through the gateway on the shared stack against the contract stub (scripts/external_data_stub.py, OS-assigned port). With
no code written for it, a bank adds an online passport check for a person on an IN-RBI counterparty, entirely by
maker-checker records: a suite-only FACTS domain SUITE_PASSPORT_EKYC (identifier `passport`, entered with the request;
no jurisdiction scope), two providers on the stub in routing order (SUITE_PASSPORT_A then SUITE_PASSPORT_B), and the
individuals policy mapping PASSPORT to that domain.

  1. before the mapping: the online check is 409 INDIVIDUAL_IDV_NO_ONLINE_CHECK and nothing is called;
  2. a mapping naming a domain that does not declare its identifier as a REQUEST identifier is 400 at submit;
  3. mapped: the first provider answers MATCH -> PENDING_REVIEW naming SUITE_PASSPORT_A, the stub received the passport
     as the request's identifier and no date of birth or name; the requester's verify 403, a second person verifies;
  4. the first provider down: the hub falls back to SUITE_PASSPORT_B, the check PENDING_REVIEW naming it, both
     providers asked once;
  5. the first provider refusing the subject (a 4xx): the chain stops, the second provider is never asked, nothing is
     recorded and the person's ID&V history is unchanged;
  6. the policy's CPR mapping to BH_EKYC is byte-identical (the payload; e2e_individuals drives the CPR check itself);
  7. no clear passport number, date of birth or expiry in any response or trail read.
On exit both suite providers are unapproved and the individuals policy is restored exactly as found.
"""
import copy
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import check, must, msg, SUF  # noqa: E402

IND = "/counterparty/api/individuals"
POLICY = "INDIVIDUAL_IDENTITY_POLICY"
DOMAIN = "SUITE_PASSPORT_EKYC"
PROV_A, PROV_B = "SUITE_PASSPORT_A", "SUITE_PASSPORT_B"
NEW = []
CLEAR = []

XS.EXTRA[DOMAIN.lower()] = lambda subject, mode: {
    "verification": {"result": "NO_MATCH" if mode == "adverse" else "MATCH", "passportStatus": "VALID"}}


def call(method, path, body=None, actor="analyst.user", new=True):
    st, b = K.call(method, path, body, actor=actor)
    if new:
        NEW.append(json.dumps(b, default=str) if not isinstance(b, str) else b)
    return st, b


def master_get(mtype, key):
    st, rec = call("GET", f"/config/api/masters/{mtype}/{key}", actor=None, new=False)
    return rec if st == 200 and isinstance(rec, dict) else None


def approve(mtype, key, payload):
    st, rec = call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "payload": payload}, actor="config.admin",
                   new=False)
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor="config.checker", new=False)


def history(ref):
    st, b = call("GET", f"{IND}/{ref}/idv", actor="compliance.officer")
    return must(st, b, f"history {ref}")


def checks_of(ref):
    h = history(ref)
    return h.get("checks") if isinstance(h, dict) else h


def online(ref, cp, actor="analyst.user"):
    return call("POST", f"{IND}/{ref}/idv/online", {"counterpartyId": cp["id"]}, actor=actor)


def run(stub, state):
    print("\n-- 0. fixtures --")
    base = copy.deepcopy((master_get(POLICY, "DEFAULT") or {}).get("payload") or {})
    state["policy"] = copy.deepcopy(base)
    check("the shipped policy maps an online check for CPR only",
          [c.get("idType") for c in base.get("onlineChecks") or []] == ["CPR"], json.dumps(base.get("onlineChecks")))
    cp = K.make_cp("Ekyc", "rm.user")
    passport = "P" + str(random.randint(10_000_000, 99_999_999))
    dob = f"19{random.randint(50, 79)}-0{random.randint(1, 9)}-{random.randint(10, 28)}"
    exp = f"20{random.randint(30, 35)}-0{random.randint(1, 9)}-{random.randint(10, 28)}"
    CLEAR.extend([passport, dob, exp])
    person = must(*call("POST", IND, {"fullName": f"Passport Holder {SUF}", "idType": "PASSPORT", "issuingCountry": "IN",
                                      "nationalId": passport, "nationality": "IN", "dateOfBirth": dob, "idExpiry": exp},
                        new=False), "register a passport holder")
    ref = person["reference"]
    must(*call("POST", f"/counterparty/api/counterparties/{cp['id']}/individuals",
               {"individualRef": ref, "role": "KEY_PERSON", "designation": "DIRECTOR"}, new=False), "link")

    print("\n-- 1. before the mapping --")
    st, b = online(ref, cp)
    check("no PASSPORT mapping: 409 INDIVIDUAL_IDV_NO_ONLINE_CHECK, nothing called",
          st == 409 and "INDIVIDUAL_IDV_NO_ONLINE_CHECK" in msg(b) and not stub.hits(), f"{st} {msg(b)[:200]}")

    print("\n-- 2. the configuration, by maker-checker --")
    ekyc = (master_get("EXTERNAL_DATA_DOMAIN", "BH_EKYC") or {}).get("payload") or {}
    dom = {"label": "Suite passport identity check (eKYC)", "sourceSystem": "IDENTITY_REGISTRY", "owner": "COUNTERPARTY",
           "landingConnector": "FACTS", "identifiers": ["passport"],
           "identifierTypes": [{"key": "passport", "label": "Passport number", "pattern": "^[A-Z0-9]{6,9}$",
                                "source": "REQUEST"}],
           "evidence": ekyc.get("evidence"), "freshness": {"servedFromRecord": True},
           "facts": [{"key": "matchResult", "path": "verification.result", "type": "TEXT", "required": True,
                      "label": "Identity match"},
                     {"key": "passportStatus", "path": "verification.passportStatus", "type": "TEXT", "required": False,
                      "label": "Passport status"}],
           "illustrative": True, "note": "e2e_individuals_ekyc_config: a suite-only domain (no provider approved after the run)"}
    st, b = approve("EXTERNAL_DATA_DOMAIN", DOMAIN, dom)
    check("the suite domain SUITE_PASSPORT_EKYC approved maker-checker (no jurisdiction scope)", st == 200,
          f"{st} {msg(b)[:200]}")
    tmpl = (master_get("EXTERNAL_DATA_PROVIDER", "STUB_BH_EKYC") or {}).get("payload") or {}
    for code, prefix in ((PROV_A, "pa"), (PROV_B, "pb")):
        p = dict(copy.deepcopy(tmpl), providerName=f"Contract stub — {code} (suite only)", domain=DOMAIN,
                 baseUrl=f"{stub.base}/{prefix}", host="127.0.0.1", path=f"/v1/{DOMAIN.lower()}", currency="INR",
                 licenceReference=f"LIC-E2E-{code}-{SUF}", coverage="Passport holders (test)", approved=True, note="e2e_individuals_ekyc_config: unapproved again when the suite ends")
        st, b = approve("EXTERNAL_DATA_PROVIDER", code, p)
        check(f"{code} approved maker-checker onto the contract stub", st == 200, f"{st} {msg(b)[:200]}")
        state.setdefault("providers", {})[code] = p
    st, b = approve("EXTERNAL_DATA_ROUTING", DOMAIN, {"order": [PROV_A, PROV_B]})
    check("routing: SUITE_PASSPORT_A first, SUITE_PASSPORT_B second", st == 200, f"{st} {msg(b)[:200]}")
    mapping = {"idType": "PASSPORT", "domain": DOMAIN, "identifierKey": "passport", "matchFact": "matchResult",
               "matchValues": ["MATCH"]}
    bad = copy.deepcopy(base)
    bad["onlineChecks"] = list(base.get("onlineChecks") or []) + [dict(mapping, identifierKey="passportNumber")]
    st, b = call("POST", f"/config/api/masters/{POLICY}", {"recordKey": "DEFAULT", "payload": bad}, actor="config.admin",
                 new=False)
    check("a mapping whose identifier the domain does not declare as a REQUEST identifier -> 400 at submit",
          st == 400 and "passportNumber" in msg(b), f"{st} {msg(b)[:300]}")
    on = copy.deepcopy(base)
    on["onlineChecks"] = list(base.get("onlineChecks") or []) + [mapping]
    st, b = approve(POLICY, "DEFAULT", on)
    check("the policy maps PASSPORT to the suite domain, maker-checker", st == 200, f"{st} {msg(b)[:200]}")
    state["policy_changed"] = True

    print("\n-- 3. the first provider answers --")
    stub.set("pa", reference=f"PA-{SUF}-1")
    st, c = online(ref, cp)
    check("MATCH -> PENDING_REVIEW through the suite domain, naming SUITE_PASSPORT_A",
          st == 200 and c.get("status") == "PENDING_REVIEW" and c.get("domain") == DOMAIN
          and c.get("providerCode") == PROV_A, f"{st} {json.dumps(c)[:300]}")
    hit = (stub.hits("pa") or [{}])[-1].get("body") or {}
    sent = json.dumps(hit)
    check("the stub received the passport as the request's identifier, and no name or date of birth",
          (hit.get("subject") or {}).get("passport") == passport
          and dob not in sent and f"Passport Holder {SUF}" not in sent, json.dumps(hit.get("subject"))[:600])
    check("...the check is masked on its row (never the clear number)", passport not in json.dumps(c)
          and "*" in str(c.get("subjectMasked")), str(c.get("subjectMasked")))
    if not c.get("id"):
        raise K.Abort("no check to verify")
    st, b = call("POST", f"{IND}/{ref}/idv/{c.get('id')}/verify", {"reason": "Passport seen against the registry"})
    check("the requester's verify -> 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = call("POST", f"{IND}/{ref}/idv/{c.get('id')}/verify", {"reason": "Passport seen against the registry"},
                 actor="compliance.officer")
    check("a second person verifies it", st == 200 and b.get("status") == "VERIFIED", f"{st} {json.dumps(b)[:200]}")

    print("\n-- 4. the first provider down: fallback --")
    a0, b0 = len(stub.hits("pa")), len(stub.hits("pb"))
    stub.set("pa", mode="down")
    stub.set("pb", reference=f"PB-{SUF}-1")
    st, c2 = online(ref, cp)
    check("SUITE_PASSPORT_A down: the hub falls back, PENDING_REVIEW naming SUITE_PASSPORT_B",
          st == 200 and c2.get("status") == "PENDING_REVIEW" and c2.get("providerCode") == PROV_B,
          f"{st} {json.dumps(c2)[:300]}")
    check("...each provider asked exactly once", len(stub.hits("pa")) == a0 + 1 and len(stub.hits("pb")) == b0 + 1,
          f"pa {len(stub.hits('pa')) - a0} pb {len(stub.hits('pb')) - b0}")

    print("\n-- 5. a 4xx from the first provider stops the chain --")
    n0 = len(checks_of(ref) or [])
    a0, b0 = len(stub.hits("pa")), len(stub.hits("pb"))
    stub.set("pa", mode="reject")
    st, b = online(ref, cp)
    check("SUITE_PASSPORT_A refuses the subject: refused, nothing recorded",
          st in (409, 502) and len(checks_of(ref) or []) == n0, f"{st} {msg(b)[:300]}")
    check("...the second provider is never asked", len(stub.hits("pa")) == a0 + 1 and len(stub.hits("pb")) == b0,
          f"pa {len(stub.hits('pa')) - a0} pb {len(stub.hits('pb')) - b0}")
    stub.set("pa", mode="ok")

    print("\n-- 6. the shipped CPR mapping untouched --")
    cur = (master_get(POLICY, "DEFAULT") or {}).get("payload") or {}
    # the policy payload only: no CPR online check is driven here (e2e_individuals covers BH_EKYC end to end)
    check("the CPR mapping in the policy payload is byte-identical to the shipped one",
          [c for c in cur.get("onlineChecks") or [] if c.get("idType") == "CPR"]
          == [c for c in base.get("onlineChecks") or [] if c.get("idType") == "CPR"], "")

    print("\n-- 7. clear values --")
    # the hub's call rows for the counterparty are swept too, not only the responses (review T4)
    st, calls = call("GET", f"/counterparty/api/external-data/calls?counterpartyRef={K.q(cp['reference'])}")
    check("non-vacuity: the hub's call rows for the counterparty are read (the suite's own calls among them)",
          st == 200 and any(isinstance(r, dict) and r.get("domain") == DOMAIN for r in (calls or [])), f"{st}")
    trail = K.audit("counterparty", "Individual", ref)
    NEW.append(json.dumps(trail, default=str))
    leaked = sorted({v for v in CLEAR if any(v in t for t in NEW)})
    check(f"no clear passport number, date of birth or expiry in {len(NEW)} responses and the trail", not leaked,
          str(leaked))


def cleanup(state):
    for code, p in (state.get("providers") or {}).items():
        st = approve("EXTERNAL_DATA_PROVIDER", code, dict(p, approved=False, baseUrl="", host=""))[0]
        check(f"cleanup: {code} unapproved and disconnected", st == 200, str(st))
    if state.get("policy_changed") and state.get("policy") is not None:
        st = approve(POLICY, "DEFAULT", state["policy"])[0]
        now = (master_get(POLICY, "DEFAULT") or {}).get("payload")
        check("cleanup: the individuals policy restored as found (read back)", st == 200
              and json.dumps(now, sort_keys=True) == json.dumps(state["policy"], sort_keys=True), str(st))
    # the master engine has no retire: the suite-only domain and its routing stay under ONE fixed key, and every
    # provider it routes to is read back unapproved with no endpoint, so nothing can be called through it
    for code in (state.get("providers") or {}):
        p = (master_get("EXTERNAL_DATA_PROVIDER", code) or {}).get("payload") or {}
        check(f"cleanup: {code} reads back unapproved with no endpoint", p.get("approved") is False
              and not p.get("baseUrl"), json.dumps(p)[:200])


def main():
    print(f"== e2e_individuals_ekyc_config: Theme P week 4 — the eKYC pattern as configuration (gateway {K.GW}) ==")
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
    sys.exit(K.summary("e2e_individuals_ekyc_config"))


if __name__ == "__main__":
    main()
