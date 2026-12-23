#!/usr/bin/env python3
"""
Theme P week 4 (P2b + P2c) — a person's connected exposure and the ID-expiry reminders (docs/INDIVIDUALS.md §7b, §7c).

Through the gateway on the shared stack, plus ONE private counterparty-service (OS-assigned port, its own data dir) whose
config-service and portfolio-service go through fault proxies:

  1. exposure: two IN-RBI counterparties with deals booked in INR and USD; a person who guarantees ONE application of
     the first and is a key person of the second reads two groups — GUARANTOR (that application only, INR) and
     CONNECTED (the second's book, USD) — never added together, each figure equal to portfolio's own exposure record;
     a guarantor of the whole relationship reads the counterparty's whole book; no role = no group, no portfolio read;
     X-Actor 400, an RM 403, a SERVICE principal 403; a person on the portfolio door 403 and a SERVICE outside its
     callers 403; a malformed reporting currency 400; portfolio unreadable (private boot) 502
     INDIVIDUAL_EXPOSURE_UNAVAILABLE; the read audited; exposures byte-identical;
  2. the ID-expiry sweep: OFF as shipped (NOT_CONFIGURED, nothing recorded); a malformed idExpiryReminders block 400 at
     submit; ON (30 days): one INDIVIDUAL_ID_EXPIRING and one INDIVIDUAL_ID_EXPIRED, none for an ID far from expiry or a
     person linked only to a CLOSED counterparty; run twice, still one each; a corrected expiry is a new notice; the
     vars are exactly the declared ones with the masked ID only, the RM of record addressed; the person rows and the
     counterparty masters byte-identical; the policy unreadable (private boot) makes the run FAILED, nothing sent;
  3. no clear national ID, date of birth or ID expiry in any new response, refusal, notice or audit trail read.
On exit the suite restores the identity policy exactly as it found it.
"""
import copy
import datetime
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import _individuals_harness as IH  # noqa: E402
from _knowledge_harness import check, must, msg, canon, SUF  # noqa: E402

IND = "/counterparty/api/individuals"
CP = "/counterparty/api/counterparties"
POLICY = "INDIVIDUAL_IDENTITY_POLICY"
SWEEP = "/counterparty/api/sweeps/individual-id-expiry-sweep/run-now"
NOTICES = "/counterparty/api/notifications/lifecycle-notices"
DOOR = "/api/portfolio/exposures/connected"
TODAY = datetime.datetime.now(datetime.timezone.utc).date()
NEW = []
CLEAR = []
VARS = {"individualRef", "roleText", "idType", "nationalIdMasked", "state", "daysBefore", "counterpartyRef",
        "counterpartyName"}


def call(method, path, body=None, actor="rm.user", new=True):
    st, b = K.call(method, path, body, actor=actor)
    if new:
        NEW.append(json.dumps(b, default=str) if not isinstance(b, str) else b)
    return st, b


def pcall(priv, method, path, body=None, actor="rm.user", new=True):
    st, b = priv.call(method, path, body, actor=actor)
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


def person(name, expiry):
    nid = str(random.randint(100_000_000, 999_999_999))
    dob = f"19{random.randint(50, 79)}-{random.randint(1, 12):02d}-{random.randint(10, 28)}"
    CLEAR.extend([nid, dob, expiry])
    return {"fullName": f"{name} {SUF}", "idType": "CPR", "issuingCountry": "BH", "nationalId": nid,
            "nationality": "BH", "dateOfBirth": dob, "idExpiry": expiry}


def register(p, caller=None):
    st, b = (pcall(caller, "POST", "/api/individuals", p, new=False) if caller else call("POST", IND, p, new=False))
    return must(st, b, f"register {p['fullName']}")["reference"]


def link(cp, ref, role, caller=None, **kw):
    body = {"individualRef": ref, "role": role}
    body.update(kw)
    if caller:
        return must(*pcall(caller, "POST", f"/api/counterparties/{cp['id']}/individuals", body, new=False), f"link {ref}")
    return must(*call("POST", f"{CP}/{cp['id']}/individuals", body, new=False), f"link {ref} as {role}")


def day(n):
    return (TODAY + datetime.timedelta(days=n)).isoformat()


def book(cp, amount, currency):
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": currency, "tenorMonths": 36, "purpose": "lane d exposure e2e",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.3, "secured": True}, new=False), "application")
    ref = app["reference"]
    lines = {k: {"value": v, "sourceDocument": "m", "confidence": 1.0} for k, v in {
        "REVENUE": 4e8, "COGS": 2.6e8, "OPERATING_EXPENSES": 0.6e8, "DEPRECIATION": 0.15e8,
        "INTEREST_EXPENSE": 0.12e8, "TAX": 0.1e8, "TOTAL_ASSETS": 5e8, "CURRENT_ASSETS": 2e8, "CASH": 0.5e8,
        "CURRENT_LIABILITIES": 1.3e8, "SHORT_TERM_DEBT": 0.4e8, "LONG_TERM_DEBT": 1.0e8,
        "CURRENT_PORTION_LTD": 0.15e8, "NET_WORTH": 2.3e8, "CFO": 0.55e8}.items()}
    must(*call("POST", f"/origination/api/applications/{ref}/spread",
               {"periods": [{"label": "FY2024", "gaap": "IFRS", "currency": currency, "lines": lines}]},
               actor="analyst.user", new=False), f"spread {ref}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer", new=False),
         f"confirm spread {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user", new=False), f"rate {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="analyst.user", new=False), f"capital {ref}")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops",
               new=False), f"book {ref}")
    return ref


def exposure_of(ref):
    st, e = call("GET", f"/portfolio/api/portfolio/exposures/{ref}", actor="credit.officer", new=False)
    return must(st, e, f"exposure {ref}")


def all_exposures():
    st, ex = call("GET", "/portfolio/api/portfolio/exposures", actor=None, new=False)
    return canon(must(st, ex, "exposure list"))


def read(ref, actor="credit.officer", ccy=None):
    q = f"?reportingCurrency={ccy}" if ccy else ""
    return call("GET", f"{IND}/{ref}/exposure{q}", actor=actor)


def notices(ref):
    st, b = call("GET", f"{NOTICES}?subjectRef={K.q(ref)}", actor="compliance.officer")
    rows = b if st == 200 and isinstance(b, list) else []
    return [r for r in rows if str(r.get("eventType", "")).startswith("INDIVIDUAL_ID_")]


def sweep_now(actor="compliance.officer"):
    st, b = call("POST", SWEEP, actor=actor)
    return st, (b or {})


def person_row(ref):
    st, b = call("GET", f"{IND}/{ref}", actor="compliance.officer", new=False)
    b = dict(b or {})
    for k in ("idv", "updatedAt"):
        b.pop(k, None)
    return canon(b)


def master_snap(cp):
    _, c = call("GET", f"{CP}/{cp['id']}", new=False)
    c = dict(c or {})
    for k in ("lastActivityAt", "updatedAt"):
        c.pop(k, None)
    return canon(c)


# ---------------------------------------------------------------- 1. exposure

def exposure(state):
    print("\n-- 1. a person's connected exposure --")
    cp_a = K.make_cp("ExpA", "rm.user")
    cp_b = K.make_cp("ExpB", "rm.user")
    a1 = book(cp_a, 40_000_000, "INR")
    a2 = book(cp_a, 25_000_000, "INR")
    b1 = book(cp_b, 3_000_000, "USD")
    e_a1, e_a2, e_b1 = exposure_of(a1), exposure_of(a2), exposure_of(b1)
    ex_before = all_exposures()
    # limit-service's view of both counterparties, so "exposures and limits byte-identical" holds for both (review T9)
    def limits_view():
        return canon({c["reference"]: call("GET", f"/limits/api/limits/view?cif={K.q(c['reference'])}", new=False)
                      for c in (cp_a, cp_b)})
    lim_before = limits_view()
    p = register(person("Exposure Guarantor", day(900)))
    link(cp_a, p, "GUARANTOR", applicationRef=a1)
    link(cp_b, p, "KEY_PERSON", designation="DIRECTOR")
    st, r = read(p)
    groups = {g.get("key"): g for g in (r or {}).get("groups") or []}
    check("a guarantor of one application and key person of another counterparty reads two groups",
          st == 200 and set(groups) == {"GUARANTOR", "CONNECTED"}, f"{st} {json.dumps(r)[:400]}")
    g, c = groups.get("GUARANTOR", {}), groups.get("CONNECTED", {})
    check("GUARANTOR: the guaranteed application only, in INR, its EAD equal to portfolio's exposure record",
          g.get("exposureCount") == 1 and [e["applicationReference"] for e in g.get("exposures", [])] == [a1]
          and g.get("basis") == "SINGLE_CURRENCY" and g.get("totalsCurrency") == "INR"
          and abs((g.get("totalEad") or -1) - round(e_a1["ead"], 2)) < 0.01, json.dumps(g)[:400])
    check("CONNECTED: the second counterparty's book, in USD, equal to portfolio's record",
          c.get("exposureCount") == 1 and [e["applicationReference"] for e in c.get("exposures", [])] == [b1]
          and c.get("totalsCurrency") == "USD" and abs((c.get("totalEad") or -1) - round(e_b1["ead"], 2)) < 0.01,
          json.dumps(c)[:400])
    check("...the groups are never added together, and the label says what the figure is",
          r.get("groupsAreNotAdded") is True and "total" not in {k.lower() for k in r}
          and "not the guarantee's own amount" in (r.get("label") or ""), json.dumps({k: r.get(k) for k in ("label", "groupsAreNotAdded")}))
    p2 = register(person("Relationship Guarantor", day(900)))
    link(cp_a, p2, "GUARANTOR")
    st, r2 = read(p2)
    g2 = ((r2 or {}).get("groups") or [{}])[0]
    check("a guarantor of the whole relationship reads the counterparty's whole book (both applications)",
          st == 200 and g2.get("key") == "GUARANTOR" and sorted(e["applicationReference"] for e in g2.get("exposures", []))
          == sorted([a1, a2]) and abs((g2.get("totalEad") or -1) - round(e_a1["ead"] + e_a2["ead"], 2)) < 0.02,
          json.dumps(r2)[:400])
    p3 = register(person("No Role Person", day(900)))
    st, r3 = read(p3)
    check("a person with no active role: no group, nothing read from portfolio", st == 200 and r3.get("groups") == []
          and "source" not in r3, json.dumps(r3)[:300])
    st, r4 = read(p, ccy="USD")
    g4 = {x.get("key"): x for x in (r4 or {}).get("groups") or []}
    check("a reporting currency is passed through (each single-currency group keeps its own currency)",
          st == 200 and r4.get("reportingCurrency") == "USD" and g4.get("GUARANTOR", {}).get("totalsCurrency") == "INR",
          json.dumps(r4)[:300])
    st, b = read(p, ccy="dollars")
    check("a malformed reporting currency -> 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = call("GET", f"{IND}/{p}/exposure", actor=None)
    check("no X-Actor -> 400", st == 400, f"{st} {msg(b)[:200]}")
    st, b = read(p, actor="rm.user")
    check("an RM (no individual-exposure-read) -> 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = read(p, actor="system.suite")
    check("a SERVICE principal -> 403", st == 403, f"{st} {msg(b)[:200]}")
    for who in ("compliance.officer", "credit.officer"):
        st, b = call("POST", f"/portfolio{DOOR}", {"groups": [{"key": "X", "counterpartyRefs": [cp_a["reference"]]}]},
                     actor=who)
        check(f"a person ({who}) on the portfolio door -> 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = call("POST", f"/portfolio{DOOR}", {"groups": [{"key": "X", "counterpartyRefs": [cp_a["reference"]]}]},
                 actor="system.origination-service")
    check("a SERVICE principal outside the door's callers -> 403", st == 403, f"{st} {msg(b)[:200]}")
    ev = [e for e in K.audit("counterparty", "Individual", p) if e.get("eventType") == "INDIVIDUAL_EXPOSURE_READ"]
    NEW.append(json.dumps(ev, default=str))
    check("every read is audited INDIVIDUAL_EXPOSURE_READ naming the reader", len(ev) >= 2
          and any(e.get("actor") == "credit.officer" for e in ev), json.dumps(ev)[:300])
    check("exposures of record byte-identical after every read", all_exposures() == ex_before, "")
    check("limit-service's view of both counterparties byte-identical after every read", limits_view() == lim_before, "")
    state["cp_a"] = cp_a


# ---------------------------------------------------------------- 2. the ID-expiry sweep

def expiry(state):
    print("\n-- 2. the ID-expiry sweep --")
    base = copy.deepcopy((master_get(POLICY, "DEFAULT") or {}).get("payload") or {})
    state["policy"] = copy.deepcopy(base)
    check("the shipped individuals policy carries no idExpiryReminders block", "idExpiryReminders" not in base,
          str(list(base)))
    cp_e = K.make_cp("ExpiryE", "rm.user")
    cp_x = K.make_cp("ExpiryX", "rm.user")
    soon = register(person("Expiring Soon", day(10)))
    gone = register(person("Expired Already", day(-3)))
    far = register(person("Far From Expiry", day(400)))
    closed_only = register(person("Closed Only", day(5)))
    for ref in (soon, gone, far):
        link(cp_e, ref, "KEY_PERSON", designation="DIRECTOR")
    link(cp_e, soon, "GUARANTOR")
    link(cp_x, closed_only, "KEY_PERSON", designation="DIRECTOR")
    must(*call("POST", f"{CP}/{cp_x['id']}/close", {"reason": "lane d e2e: relationship exited"},
               actor="rm.user", new=False), "close counterparty X")
    rows_before = {r: person_row(r) for r in (soon, gone, far, closed_only)}
    masters_before = {c["id"]: master_snap(c) for c in (cp_e, cp_x)}

    st, b = sweep_now()
    res = b.get("result") or {}
    check("OFF as shipped: run-now RAN, NOT_CONFIGURED, nothing recorded",
          st == 200 and b.get("outcome") == "RAN" and res.get("state") == "NOT_CONFIGURED"
          and res.get("noticesRecorded") == 0, json.dumps(b)[:300])
    check("...no notice for any of the suite's people", all(not notices(r) for r in (soon, gone, far, closed_only)), "")
    st, b = call("POST", SWEEP, actor="system.suite")
    check("run-now is a named person's act (a SERVICE principal 403)", st == 403, f"{st} {msg(b)[:200]}")
    for why, block in (("daysBefore 0", {"daysBefore": 0}), ("daysBefore 366", {"daysBefore": 366}),
                       ("an unknown key", {"daysBefore": 30, "channel": "SMS"}), ("no daysBefore", {})):
        p = copy.deepcopy(base)
        p["idExpiryReminders"] = block
        st, b = call("POST", f"/config/api/masters/{POLICY}", {"recordKey": "DEFAULT", "payload": p},
                     actor="config.admin", new=False)
        check(f"idExpiryReminders with {why} -> 400 at submit", st == 400, f"{st} {msg(b)[:200]}")
    on = copy.deepcopy(base)
    on["idExpiryReminders"] = {"daysBefore": 30}
    st, _ = approve(POLICY, "DEFAULT", on)
    check("reminders ON (30 days before) by maker-checker", st == 200, str(st))
    state["policy_changed"] = True

    st, b = sweep_now()
    res = b.get("result") or {}
    check("ON: the run RAN, CONFIGURED, 30 days", st == 200 and b.get("outcome") == "RAN"
          and res.get("state") == "CONFIGURED" and res.get("daysBefore") == 30, json.dumps(b)[:300])
    n_soon, n_gone = notices(soon), notices(gone)
    check("one INDIVIDUAL_ID_EXPIRING for the ID expiring in 10 days (two roles on one counterparty: one notice)",
          len(n_soon) == 1 and n_soon[0].get("eventType") == "INDIVIDUAL_ID_EXPIRING", json.dumps(n_soon)[:400])
    check("one INDIVIDUAL_ID_EXPIRED for the ID that expired 3 days ago",
          len(n_gone) == 1 and n_gone[0].get("eventType") == "INDIVIDUAL_ID_EXPIRED", json.dumps(n_gone)[:400])
    check("none for an ID far from expiry, none for a person linked only to a CLOSED counterparty",
          not notices(far) and not notices(closed_only), "")
    v = (n_soon[0].get("vars") if n_soon else None) or {}
    check("the vars are exactly the declared ones, the ID masked",
          set(v) == VARS and "*" in str(v.get("nationalIdMasked")) and v.get("state") == "EXPIRING"
          and v.get("daysBefore") == 30 and v.get("counterpartyRef") == cp_e["reference"]
          and "guarantor" in str(v.get("roleText")) and "key person" in str(v.get("roleText")), json.dumps(v)[:300])
    check("...the RM of record addressed by name", "rm.user" in (n_soon[0].get("recipients") or []) if n_soon else False,
          json.dumps(n_soon[0].get("recipients") if n_soon else None))
    check("...the dedupe key names the reference, counterparty and state, never the date",
          n_soon and n_soon[0].get("dedupeKey", "").startswith(f"id-expiry:{soon}:{cp_e['reference']}:")
          and n_soon[0]["dedupeKey"].endswith(":EXPIRING") and day(10) not in n_soon[0]["dedupeKey"],
          (n_soon[0].get("dedupeKey") if n_soon else ""))
    st, b = sweep_now()
    check("run again: still exactly one notice each (already held)", st == 200 and len(notices(soon)) == 1
          and len(notices(gone)) == 1 and (b.get("result") or {}).get("noticesRecorded") == 0
          and (b.get("result") or {}).get("noticesAlreadyHeld", 0) >= 2, json.dumps(b.get("result"))[:300])
    exp2 = day(20)
    CLEAR.append(exp2)
    must(*call("PUT", f"{IND}/{soon}", {"idExpiry": exp2, "reason": "Expiry mis-keyed at registration"}, new=False),
         "correct the expiry")
    rows_before[soon] = person_row(soon)
    sweep_now()
    check("a corrected expiry is a new notice (two rows, distinct dedupe keys)",
          len(notices(soon)) == 2 and len({n.get("dedupeKey") for n in notices(soon)}) == 2, json.dumps(notices(soon))[:400])
    check("the person rows are byte-identical after every run (the sweep moves nothing)",
          all(person_row(r) == rows_before[r] for r in rows_before), "")
    check("the counterparty masters are byte-identical (no status moved)",
          all(master_snap(c) == masters_before[c["id"]] for c in (cp_e, cp_x)), "")
    st, _ = approve(POLICY, "DEFAULT", base)
    check("reminders OFF again", st == 200, str(st))
    state["policy_changed"] = False


# ---------------------------------------------------------------- 3. the private boot

def private(state):
    print("\n-- 3. private boot: portfolio and the policy unreadable --")
    cfg = IH.FaultProxy(IH.SHARED["config"])
    port = IH.FaultProxy(IH.SHARED["portfolio"])
    priv = IH.PrivateCounterparty("w4d-exposure", proxies={"config": cfg, "portfolio": port})
    try:
        priv.start()
        body = {"legalName": f"PrivExp {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"KNPRIV{SUF}",
                "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "STEEL", "country": "IN",
                "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
                "highRiskJurisdiction": False, "complexOwnership": False, "rmId": "rm.user"}
        cp = must(*pcall(priv, "POST", "/api/counterparties", body, new=False), "private counterparty")
        ref = register(person("Private Exposure", day(5)), caller=priv)
        link(cp, ref, "KEY_PERSON", caller=priv, designation="DIRECTOR")
        st, b = pcall(priv, "GET", f"/api/individuals/{ref}/exposure", actor="credit.officer")
        check("portfolio reachable: the private read answers (the door's figures, empty book)",
              st == 200 and [g.get("key") for g in b.get("groups", [])] == ["CONNECTED"], f"{st} {json.dumps(b)[:300]}")
        port.fail(r"/api/portfolio/exposures/connected")
        st, b = pcall(priv, "GET", f"/api/individuals/{ref}/exposure", actor="credit.officer")
        check("portfolio unreadable -> 502 INDIVIDUAL_EXPOSURE_UNAVAILABLE (never an empty exposure)",
              st == 502 and "INDIVIDUAL_EXPOSURE_UNAVAILABLE" in msg(b) and port.faulted >= 1, f"{st} {msg(b)[:300]}")
        port.fail()
        # reminders ON first, so "nothing recorded" below could fail: the person's ID expires in 5 days (review T9)
        on = copy.deepcopy(state.get("policy") or {})
        on["idExpiryReminders"] = {"daysBefore": 30}
        st, _ = approve(POLICY, "DEFAULT", on)
        check("reminders ON for the private boot's run (maker-checker)", st == 200, str(st))
        state["policy_changed"] = True
        cfg.fail(r"/api/masters/INDIVIDUAL_IDENTITY_POLICY")
        st, b = pcall(priv, "POST", "/api/sweeps/individual-id-expiry-sweep/run-now", actor="compliance.officer")
        check("the policy unreadable: the sweep run is FAILED with the reason, nothing recorded",
              st == 200 and b.get("outcome") == "FAILED" and "policy could not be read" in str(b.get("error")),
              f"{st} {json.dumps(b)[:300]}")
        st, n = pcall(priv, "GET", f"/api/notifications/lifecycle-notices?subjectRef={K.q(ref)}", actor="compliance.officer")
        check("...no notice on the private boot", st == 200 and not [x for x in n or [] if
                                                                     str(x.get("eventType")).startswith("INDIVIDUAL_ID_")], "")
        cfg.fail()
        for _ in range(8):  # a policy read the private boot cached before the switch may still say OFF for a moment
            pcall(priv, "POST", "/api/sweeps/individual-id-expiry-sweep/run-now", actor="compliance.officer")
            st, n = pcall(priv, "GET", f"/api/notifications/lifecycle-notices?subjectRef={K.q(ref)}", actor="compliance.officer")
            if any(str(x.get("eventType")).startswith("INDIVIDUAL_ID_") for x in n or []):
                break
            time.sleep(2)
        check("non-vacuity: the policy readable again, the same run records the person's INDIVIDUAL_ID_EXPIRING",
              st == 200 and [x.get("eventType") for x in n or [] if str(x.get("eventType")).startswith("INDIVIDUAL_ID_")]
              == ["INDIVIDUAL_ID_EXPIRING"], json.dumps(n)[:300])
        st, _ = approve(POLICY, "DEFAULT", state.get("policy") or {})
        check("reminders OFF again", st == 200, str(st))
    finally:
        priv.stop()
        cfg.stop()
        port.stop()


def sweep_clear():
    print("\n-- 4. clear values --")
    leaked = sorted({c for c in CLEAR if any(c in t for t in NEW)})
    check(f"none of the {len(CLEAR)} clear values in any of the {len(NEW)} new responses, refusals, notices or trails",
          not leaked, str(leaked))


def cleanup(state):
    if state.get("policy_changed") and state.get("policy") is not None:
        st = approve(POLICY, "DEFAULT", state["policy"])[0]
        check("cleanup: the individuals policy restored as found", st == 200, str(st))


def main():
    print(f"== e2e_individuals_exposure_expiry: Theme P week 4 — exposure and ID-expiry reminders (gateway {K.GW}) ==")
    state = {}
    try:
        exposure(state)
        expiry(state)
        private(state)
        sweep_clear()
    except K.Abort as e:
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        cleanup(state)
    sys.exit(K.summary("e2e_individuals_exposure_expiry"))


if __name__ == "__main__":
    main()
