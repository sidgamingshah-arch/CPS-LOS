#!/usr/bin/env python3
"""
BDB H.1 — the eligibility rule engine (ELIGIBILITY_POLICY master, origination-service).

Asserts, through the gateway on the integrated stack:
  * the master's schema: an ungoverned fact, a HARD rule with no decline reason, an unknown decline reason and a
    bad op are each refused (400) at submit;
  * the shipped policies are INACTIVE, so an ordinary deal is NO_POLICY and routes exactly as before;
  * a policy scoped to this run's scheme: ELIGIBLE / ELIGIBLE_WITH_EXCEPTIONS / NOT_ELIGIBLE / INCOMPLETE (a HARD rule
    on a ratio of an UNCONFIRMED spread is not evaluated, never read as 0);
  * evaluations are append-only with a fingerprint; the verdict is read-only;
  * routing refuses a blocking verdict (409 ELIGIBILITY_NOT_MET) and writes nothing;
  * a SOFT override: reason required (400), a service principal 403, the RM of record 403, a role without
    eligibility-override 403, a HARD failure 409; a credit officer's override unblocks the route, which then records
    routingBasis.eligibility; the override is on the trail as a human act;
  * a counterparty with NO RM of record (planted blank in the live counterparty.db — the API always names one) cannot
    be overridden: 409 ELIGIBILITY_NO_RM_OF_RECORD saying to assign one first, nothing recorded; with the RM restored
    the same override is accepted (SKIPPED, and said so, on a private stack or without the live database);
  * nothing here moves a figure of record (rating / pricing / capital byte-identical).
The suite deactivates its policy before it exits.
"""
import os
import sqlite3
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF  # noqa: E402

JUR = "IN-RBI"
SCHEME = f"EL{SUF}"
KEY = f"LANE_A_EL_{SUF}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COUNTERPARTY_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "counterparty.db")


def plant_rm(cp, rm):
    """Set the counterparty's rm_id in the live counterparty.db — a state the API cannot produce (create names the
    creator when no RM is given). Matches id AND reference, so it can never touch another row. Returns (changed,
    previous value)."""
    conn = sqlite3.connect(f"file:{COUNTERPARTY_DB}?mode=rw", uri=True, timeout=30)
    try:
        row = conn.execute("SELECT rm_id FROM counterparties WHERE id = ? AND reference = ?",
                           (cp["id"], cp["reference"])).fetchone()
        if row is None:
            return False, None
        n = conn.execute("UPDATE counterparties SET rm_id = ? WHERE id = ? AND reference = ?",
                         (rm, cp["id"], cp["reference"])).rowcount
        conn.commit()
        return n == 1, row[0]
    finally:
        conn.close()


def policy(active=True, **over):
    p = {"label": "Lane A eligibility", "priority": 1, "scope": {"schemes": [SCHEME]},
         "rules": [
             {"id": "MAX_AMOUNT", "label": "Within 60m", "severity": "HARD", "fact": "requestedAmount", "op": "LTE",
              "value": 60_000_000, "reasonCode": "DR_ELIGIBILITY"},
             {"id": "MAX_TENOR", "label": "Tenor within 48 months", "severity": "SOFT", "fact": "tenorMonths",
              "op": "LTE", "value": 48},
         ], "illustrative": True, "active": active}
    p.update(over)
    return p


def submit(payload, key=KEY):
    return call("POST", "/config/api/masters/ELIGIBILITY_POLICY",
                {"recordKey": key, "jurisdiction": JUR, "payload": payload}, actor="config.admin")


def put_policy(payload, label):
    rec = must(*submit(payload), f"submit {label}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), f"approve {label}")


def deal(cp, amount=50_000_000, tenor=36, scheme=SCHEME, confirm=True):
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": tenor, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": int(amount * 0.8), "secured": True, "scheme": scheme}, actor="rm.el"), "create application")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"), "spread")
    if confirm:
        must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
        must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
        must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
        must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
        must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    return ref


def evaluate(ref, actor="rm.el"):
    return must(*call("POST", f"/origination/api/applications/{ref}/eligibility/evaluate", actor=actor), f"evaluate {ref}")


def run(_provider):
    H.seed_actor("rm.el", "Lane A RM", ["RM"])
    H.invalidate_rbac()

    print("== 1. the schema refuses what it cannot evaluate (400) ==")
    bad = [
        ("an ungoverned fact", policy(rules=[{"id": "A", "label": "a", "severity": "SOFT", "fact": "mood", "op": "EQ", "value": "x"}]),
         "not a governed fact"),
        ("a HARD rule with no decline reason", policy(rules=[{"id": "A", "label": "a", "severity": "HARD", "fact": "tenorMonths",
                                                              "op": "LTE", "value": 10}]), "reasonCode"),
        ("an unknown decline reason", policy(rules=[{"id": "A", "label": "a", "severity": "HARD", "fact": "tenorMonths", "op": "LTE",
                                                     "value": 10, "reasonCode": "DR_NOPE"}]), "DECLINE_REASON"),
        ("a text op on a number", policy(rules=[{"id": "A", "label": "a", "severity": "SOFT", "fact": "tenorMonths", "op": "IN",
                                                 "values": ["1"]}]), "number fact"),
    ]
    for label, payload, needle in bad:
        st, b = submit(payload, key=f"{KEY}_BAD")
        check(f"a policy with {label} is 400 naming it", st == 400 and needle.lower() in msg(b).lower(), (st, msg(b)[:300]))

    print("== 2. shipped policies are inactive: an ordinary deal is NO_POLICY ==")
    st, recs = call("GET", "/config/api/masters/ELIGIBILITY_POLICY")
    shipped = [r for r in recs if r["recordKey"] == "SME_STANDARD"] if st == 200 else []
    check("the illustrative SME_STANDARD policies ship inactive", shipped and all(r["payload"].get("active") is False for r in shipped), shipped)
    cp0 = H.make_cp("ElPlain", "rm.el", segment="SME")
    ref0 = deal(cp0, scheme=None)
    v0 = must(*call("GET", f"/origination/api/applications/{ref0}/eligibility/verdict"), "verdict plain")
    check("an untagged deal is NO_POLICY and not blocking", v0["outcome"] == "NO_POLICY" and v0["blocking"] is False, v0)
    r0 = must(*call("POST", f"/decision/api/decisions/{ref0}/route", actor="credit.ops"), "route plain")
    check("its route carries no eligibility basis (byte-identical)", "eligibility" not in (r0.get("routingBasis") or {}), r0.get("routingBasis"))

    print("== 3. a policy scoped to this run's scheme ==")
    put_policy(policy(), "policy")
    cp1 = H.make_cp("ElOk", "rm.el", segment="SME")
    ref_ok = deal(cp1, tenor=36)
    a_ok = evaluate(ref_ok)
    check("ELIGIBLE when every rule passes", a_ok["outcome"] == "ELIGIBLE" and a_ok["policyKey"] == KEY and a_ok["fingerprint"], a_ok)
    cp2 = H.make_cp("ElSoft", "rm.el", segment="SME")
    ref_soft = deal(cp2, tenor=60)
    before = H.figures_of_record(ref_soft)
    a_soft = evaluate(ref_soft)
    check("ELIGIBLE_WITH_EXCEPTIONS on a SOFT failure", a_soft["outcome"] == "ELIGIBLE_WITH_EXCEPTIONS"
          and a_soft["results"]["softExceptions"] == ["MAX_TENOR"], a_soft)
    a_soft2 = evaluate(ref_soft)
    check("a second evaluation is a new row with the same fingerprint", a_soft2["id"] != a_soft["id"]
          and a_soft2["fingerprint"] == a_soft["fingerprint"])
    cp3 = H.make_cp("ElHard", "rm.el", segment="SME")
    ref_hard = deal(cp3, amount=70_000_000)
    a_hard = evaluate(ref_hard)
    check("NOT_ELIGIBLE on a HARD failure, carrying its decline reason", a_hard["outcome"] == "NOT_ELIGIBLE"
          and a_hard["results"]["declineCodes"] == ["DR_ELIGIBILITY"], a_hard)
    rule = next((r for r in a_hard["results"]["rules"] if r["id"] == "MAX_AMOUNT"), {})
    check("the failed rule states the value it read and what was required", rule.get("status") == "FAIL" and "70000000" in str(rule.get("detail")), rule)

    print("== 4. routing refuses a blocking verdict and writes nothing ==")
    st, b = call("POST", f"/decision/api/decisions/{ref_hard}/route", actor="credit.ops")
    check("NOT_ELIGIBLE: route is 409 ELIGIBILITY_NOT_MET", st == 409 and "ELIGIBILITY_NOT_MET" in msg(b), (st, msg(b)[:300]))
    st, b = call("POST", f"/decision/api/decisions/{ref_soft}/route", actor="credit.ops")
    check("un-overridden SOFT exception: route is 409 ELIGIBILITY_NOT_MET", st == 409 and "ELIGIBILITY_NOT_MET" in msg(b), (st, msg(b)[:300]))
    _, hist = call("GET", f"/decision/api/decisions/{ref_soft}/history")
    check("nothing was routed", hist == [], hist)

    print("== 5. the SOFT override gate ==")
    path = f"/origination/api/applications/{ref_soft}/eligibility/{a_soft2['id']}/override"
    st, b = call("POST", path, {"reason": "short"}, actor="credit.officer")
    check("an override without a real reason is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("POST", path, {"reason": "Tenor justified by the asset life"}, actor="system.auto-decision")
    check("a service principal cannot override (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", path, {"reason": "Tenor justified by the asset life"}, actor="rm.el")
    check("the RM of record cannot override (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", path, {"reason": "Tenor justified by the asset life"}, actor="analyst.user")
    check("a role without eligibility-override cannot (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"/origination/api/applications/{ref_hard}/eligibility/{a_hard['id']}/override",
                 {"reason": "Please let this one through"}, actor="credit.officer")
    check("a HARD failure is never overridable (409)", st == 409 and "NOT_OVERRIDABLE" in msg(b), (st, msg(b)[:200]))
    o = must(*call("POST", path, {"reason": "Tenor justified by the asset life"}, actor="credit.officer"), "override")
    check("the credit officer's override is an OVERRIDE row naming the evaluation", o["stage"] == "OVERRIDE"
          and o["overrideOfId"] == a_soft2["id"] and o["evaluatedBy"] == "credit.officer", o)
    v = must(*call("GET", f"/origination/api/applications/{ref_soft}/eligibility/verdict"), "verdict after override")
    check("the verdict is no longer blocking and names the override", v["blocking"] is False and v["overrideId"] == o["id"], v)
    trail = H.audit("origination", "Application", ref_soft)
    check("ELIGIBILITY_OVERRIDDEN is a HUMAN act on the trail", any(e.get("eventType") == "ELIGIBILITY_OVERRIDDEN"
                                                                   and e.get("actorType") == "HUMAN" for e in trail))
    routed = must(*call("POST", f"/decision/api/decisions/{ref_soft}/route", actor="credit.ops"), "route after override")
    el = (routed.get("routingBasis") or {}).get("eligibility") or {}
    check("the route records routingBasis.eligibility with the override", el.get("policyKey") == KEY
          and el.get("overrideId") == o["id"], routed.get("routingBasis"))
    after = H.figures_of_record(ref_soft)
    for k in ("rating", "pricing", "capital"):
        check(f"eligibility moved no figure of record ({k})", before[k] == after[k])

    print("== 5b. no RM of record: the override is refused until one is assigned ==")
    private = "--private" in sys.argv or "--private-none" in sys.argv
    if private or not os.path.exists(COUNTERPARTY_DB):
        print("  SKIP  5b plants a blank RM of record in the live counterparty.db, which this harness cannot reach ("
              + ("a private stack" if private else COUNTERPARTY_DB) + "); the no-RM refusal is NOT asserted on this run")
    else:
        cp5 = H.make_cp("ElNoRm", "rm.el", segment="SME")
        ref_norm = deal(cp5, tenor=60)
        a_norm = evaluate(ref_norm)
        check("5b non-vacuity: the deal has a SOFT exception to override", a_norm["outcome"] == "ELIGIBLE_WITH_EXCEPTIONS", a_norm)
        path5 = f"/origination/api/applications/{ref_norm}/eligibility/{a_norm['id']}/override"
        changed, prev = plant_rm(cp5, None)
        try:
            _, cpv = call("GET", f"/counterparty/api/counterparties/{cp5['id']}")
            check("5b non-vacuity: the counterparty now names no RM of record (it was rm.el)",
                  changed and prev == "rm.el" and isinstance(cpv, dict) and not cpv.get("rmId"), (changed, prev, (cpv or {}).get("rmId")))
            st, b = call("POST", path5, {"reason": "Tenor justified by the asset life"}, actor="credit.officer")
            check("with no RM of record the override is 409 ELIGIBILITY_NO_RM_OF_RECORD, saying to assign one first",
                  st == 409 and "ELIGIBILITY_NO_RM_OF_RECORD" in msg(b) and "assign" in msg(b).lower(), (st, msg(b)[:300]))
            v5 = must(*call("GET", f"/origination/api/applications/{ref_norm}/eligibility/verdict"), "verdict with no RM")
            check("...and nothing was recorded: still blocking, no override", v5["blocking"] is True and v5.get("overrideId") is None, v5)
        finally:
            if changed:
                plant_rm(cp5, prev or "rm.el")
        o5 = must(*call("POST", path5, {"reason": "Tenor justified by the asset life"}, actor="credit.officer"),
                  "override with the RM of record restored")
        check("BOTH DIRECTIONS: with the RM of record restored, the same override is accepted (the refusal was the"
              " missing RM, not the actor)", o5.get("stage") == "OVERRIDE" and o5.get("overrideOfId") == a_norm["id"], o5)

    print("== 6. INCOMPLETE: a HARD rule on an unconfirmed spread's ratio is not evaluated ==")
    put_policy(policy(rules=policy()["rules"] + [{"id": "DSCR", "label": "DSCR at least 1.1x", "severity": "HARD",
                                                  "fact": "ratio.DSCR", "op": "GTE", "value": 1.1,
                                                  "reasonCode": "DR_DSCR"}]), "policy v2")
    cp4 = H.make_cp("ElInc", "rm.el", segment="SME")
    ref_inc = deal(cp4, confirm=False)
    a_inc = evaluate(ref_inc)
    rule = next((r for r in a_inc["results"]["rules"] if r["id"] == "DSCR"), {})
    check("INCOMPLETE, the ratio NOT_EVALUATED (never read as 0)", a_inc["outcome"] == "INCOMPLETE"
          and rule.get("status") == "NOT_EVALUATED" and rule.get("actual") is None, a_inc)

    print("== 7. deactivate ==")
    put_policy(policy(active=False), "deactivate")
    v_off = must(*call("GET", f"/origination/api/applications/{ref_hard}/eligibility/verdict"), "verdict after deactivate")
    check("an inactive policy applies to nobody (NO_POLICY)", v_off["outcome"] == "NO_POLICY", v_off)


def main():
    H.main_with("e2e_eligibility", run)


if __name__ == "__main__":
    main()
