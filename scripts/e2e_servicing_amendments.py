#!/usr/bin/env python3
"""
Theme Q A3 / A4 (BDB week 4, lane a): the settlement quote and the SETTLEMENT, DEFERRAL and POSTPONEMENT servicing
amendments — e2e through the gateway.

  0. Three deals of their own, each drawn, with a schedule of record confirmed by two people.
  1. Gating: with settlement disabled a SETTLEMENT is 409 SERVICING_TYPE_NOT_ENABLED; a reason code is required (400
     REASON_CODE_REQUIRED) and must be governed (400); with deferral / postponement disabled those are 409 too. Then
     all three are enabled maker-checker (prepayment fee 1%), and the policy is restored in `finally`.
  2. The quote's gates and refusals: X-Actor 400, no role 403, a SERVICE principal 403; no schedule of record 409
     SCHEDULE_OF_RECORD_REQUIRED; a past date and one beyond maxSettlementDays 400; a date on or after the next due date
     409 SETTLEMENT_DATE_PAST_DUE_DATE; a ledger behind its schedule 409 SETTLEMENT_ARREARS_NOT_STATED.
  3. The quote for a settlement 5 days ahead equals the Python Decimal recompute (principal, accrued interest at
     actual/365 from the schedule's start, the prepayment fee, the total), with every pin; replay states inputsMoved
     false and writes nothing; the print page's first head element is the nonce CSP, it is headed SETTLEMENT QUOTE —
     FOR <date>, NOT A CLOSURE, and it is audited; a SERVICE principal rendering it is 403 (the print stamps a HUMAN
     audit), and nothing is audited for it.
  4. The SETTLEMENT's refusals: a principal waiver 409 SETTLEMENT_PRINCIPAL_CONCESSION, a nil concession 400
     SETTLEMENT_NO_CONCESSION, a waiver above the quote 400, an unknown term 400, another facility's quote 400, a quote
     whose ledger moved 409 SETTLEMENT_QUOTE_MOVED; nothing is written by any of them.
  5. Routing: the SETTLEMENT's routed exposure, DoA pack version, matrix currency and FX snapshot equal those of a
     TENOR_EXTENSION proposed (then rejected) on the same facility a moment before, its FACILITY_AMENDMENT_PROPOSED
     event carries the same detail keys, and its authority is never below the tenor extension's or the concession's own.
     On this single-currency deal both pin NO FX snapshot (stated, not compared as equal). The proposer's name
     upper-cased (its own directory record, holding CRO, above the amendment's tier) can neither approve nor reject a
     TENOR_EXTENSION it proposed (403, segregation of duties); the amendment stays PROPOSED.
  5b. A multi-currency deal (an INR term loan and a USD facility, on the INR DOA matrix): a TENOR_EXTENSION probe pins
     limit-service's FX snapshot with both legs at the governed rates and routes on the converted deal total; a
     DEFERRAL on the INR facility pins the SAME snapshot and routes identically; a SETTLEMENT on the USD facility (a USD
     quote) pins it too, routes on the same total, and routes its USD concession in the matrix currency (concession x
     the governed USD/INR rate).
  6. Approval: the proposer cannot (403); a person with the authority approves and NOTHING moves — the facility, the
     limit line, the schedule of record, rating / capital / pricing / exposure / ECL byte-identical.
  7. The borrower pays the quote less the concession as an ordinary repayment; a SETTLED closure without the amendment,
     or naming another, is 409 SETTLEMENT_NOT_APPROVED; with it the facility closes SETTLED, and exactly one
     LIFECYCLE_SETTLED notice is recorded, with no amount in its vars.
  7b/7c. A concession outranking the deal's tier lifts the route; the quote is re-checked at approval; the waivable
     list; a BULLET re-cut over an EMI schedule of record is 409 SCHEDULE_RECUT_DEFERS (a deferral is an amendment).
  7d. Interest confirmed BEFORE a schedule of record never masks its unpaid instalment: 500,000 of interest value-dated
     two months ago, then a BULLET schedule whose first instalment is 10 days overdue — the quote is 409
     SETTLEMENT_ARREARS_NOT_STATED naming 0.00 confirmed since the schedule's interestFrom against the Python-recomputed
     interest due; a DEFERRAL of the BULLET's principal-free instalments is 400 DEFERRAL_NOTHING_DEFERRED; once the
     instalment's interest is paid the quote is stated.
  8. DEFERRAL: refusals (no schedule of record 409 SCHEDULE_OF_RECORD_REQUIRED, an instalment already due 409
     SERVICING_ROW_PAST, a block reaching the last row 409 DEFERRAL_NO_RECOVERY_ROWS, count above maxInstalments,
     unknown recovery / term, an instalment beyond the schedule: 400); routing equal to a TENOR_EXTENSION's
     (requiredAuthority, ruleApplied, routedExposure, DoA pack version, FX snapshot, the same audit detail keys); the
     DRAFT version (basis DEFERRAL, pinned to its base) equals the Python recompute — rows before k byte-identical,
     the block interest only, the deferred principal spread, the principals' sum unchanged; the version is decided only
     through its amendment; approval makes it the schedule of record and moves nothing else (facility amount, tenor,
     limit node, rating / capital / pricing / exposure / ECL byte-identical); an ORIGINAL draft proposed before the
     approval can no longer be confirmed (409 SCHEDULE_MOVED). An END deferral recovers on the last row; rejecting it
     marks its version REJECTED and leaves the schedule of record as it was.
  9. POSTPONEMENT on a QUARTERLY schedule: months not a multiple of the period and above maxMonths 400; the DRAFT
     version inserts interest-only rows at the gap's original due dates and shifts the rest (Python recompute), tenor
     + m; approval makes it the schedule of record and moves the facility of record's and the limit node's tenor by m,
     nothing else.
 10. e2e_amendment and e2e_collections stay green, unchanged (they run in the regression beside this suite).
"""
import copy
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal

from _servicing_fixture import (Suite, add_months, build_deal, call, msg, policy, q, repay, set_policy, snapshot,
                                utc_today)
import json

S = Suite("e2e_servicing_amendments")
SV = "/decision/api/servicing"
TODAY = utc_today()          # the server's day: every bound and quote date is on the UTC date
RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}


def schedule(deal, first_due, label, tenor=24, method="EMI"):
    st, v = call("POST", f"{SV}/{deal['ref']}/facilities/{deal['fref']}/schedules",
                 {"method": method, "frequency": "MONTHLY", "firstDueDate": first_due.isoformat(), "tenorMonths": tenor},
                 actor="loan.ops")
    v = S.must(st, v, label + " propose")
    st, v = call("POST", f"{SV}/schedules/{v['id']}/confirm", actor="loan.checker")
    return S.must(st, v, label + " confirm")


def quote(deal, when, actor="loan.ops"):
    return call("POST", f"{SV}/{deal['ref']}/facilities/{deal['fref']}/settlement-quotes",
                {"settlementDate": when.isoformat() if when else None}, actor=actor)


def propose(deal, terms, type_="SETTLEMENT", reason_code="AR_SETTLEMENT", actor="rm.user"):
    return call("POST", f"{SV}/{deal['ref']}/facilities/{deal['fref']}/amendments",
                {"type": type_, "reasonCode": reason_code, "reason": "settlement concession", "terms": terms},
                actor=actor)


def recut(base_rows, rate, period, k, kind, n=0, recovery=None, months=0, first_due=None):
    """The servicing re-cut in Python Decimal: rows before k as stored, then the rebuilt rows (last absorbs)."""
    D = lambda v: Decimal(str(v))
    out = [{x: (r[x] if x in ("n", "dueDate") else D(r[x])) for x in ("n", "dueDate", "opening", "principal",
                                                                      "interest", "payment", "closing")}
           for r in base_rows[:k - 1]]
    zero = q(Decimal(0), 2)
    dues, plan = [], []
    if kind == "DEFERRAL":
        last_block = k + n - 1
        moved = sum((D(base_rows[i]["principal"]) for i in range(k - 1, last_block)), zero)
        share = q(moved / (len(base_rows) - last_block), 2)
        for i in range(k - 1, len(base_rows)):
            dues.append(base_rows[i]["dueDate"])
            if i < last_block:
                plan.append(zero)
            else:
                plan.append(D(base_rows[i]["principal"]) + (share if recovery == "SPREAD" else 0))
    else:
        gap = months // period
        for j in range(gap):
            dues.append(add_months(first_due, (k - 1 + j) * period).isoformat())
            plan.append(zero)
        for i in range(k - 1, len(base_rows)):
            dues.append(add_months(first_due, (i + gap) * period).isoformat())
            plan.append(D(base_rows[i]["principal"]))
    bal = D(base_rows[k - 1]["opening"])
    for i, due in enumerate(dues):
        interest = q(bal * rate * period / 12, 2)
        prin = bal if i == len(dues) - 1 else min(max(plan[i], zero), bal)
        out.append({"n": k + i, "dueDate": due, "opening": bal, "principal": prin, "interest": interest,
                    "payment": prin + interest, "closing": bal - prin})
        bal = bal - prin
    return out


def same_rows(got, want):
    if len(got) != len(want):
        return False, f"{len(got)} rows != {len(want)}"
    for a, e in zip(got, want):
        if a["n"] != e["n"] or a["dueDate"] != e["dueDate"]:
            return False, f"row {e['n']}: {a['n']} {a['dueDate']} != {e['dueDate']}"
        for x in ("opening", "principal", "interest", "payment", "closing"):
            if Decimal(str(a[x])) != e[x]:
                return False, f"row {e['n']} {x}: {a[x]} != {e[x]}"
    return True, ""


def versions(deal):
    return call("GET", f"{SV}/{deal['ref']}/facilities/{deal['fref']}/schedules")[1]


def amendments_of(deal):
    return call("GET", f"/decision/api/amendments/{deal['ref']}")[1]


def events(subject_type, subject_id):
    st, ev = call("GET", f"/decision/api/audit?subjectType={subject_type}&subjectId={subject_id}")
    return ev if isinstance(ev, list) else []


ORIGINAL = policy()
try:
    print("== 0. Three drawn deals, each with a schedule of record")
    X = build_deal(S, "SAX", amount=50_000_000, draw=30_000_000)
    Y = build_deal(S, "SAY", amount=50_000_000, draw=20_000_000)
    Z = build_deal(S, "SAZ", amount=50_000_000, draw=20_000_000)
    W = build_deal(S, "SAW", amount=20_000_000, draw=10_000_000)

    def add_usd(r):
        S.must(*call("POST", f"/origination/api/applications/{r}/facilities",
                     {"facilityType": "WORKING_CAPITAL", "amount": 2_000_000, "currency": "USD", "tenorMonths": 12,
                      "purpose": "USD working capital"}, actor="rm.user"), "M: add the USD facility")

    M = build_deal(S, "SAM", amount=30_000_000, draw=20_000_000, structure=add_usd)
    M_USD = dict(M, fref=next(f["reference"] for f in call("GET", f"/origination/api/applications/{M['ref']}/facilities")[1]
                              if f.get("currency") == "USD"))
    st, dm_usd = call("POST", f"/decision/api/disbursement/{M['ref']}/request",
                      {"facilityRef": M_USD["fref"], "amount": 1_000_000, "currency": "USD", "purpose": "USD tranche"},
                      actor="credit.ops")
    dm_usd = S.must(st, dm_usd, "M: USD drawdown request")
    S.must(*call("POST", f"/decision/api/disbursement/{dm_usd['id']}/authorize", {}, actor="credit.officer"),
           "M: USD drawdown authorize")
    S.must(*call("POST", f"/decision/api/disbursement/{dm_usd['id']}/release", actor="treasury.ops"),
           "M: USD drawdown release")
    schedule(M, add_months(TODAY, 1), "M INR schedule")
    schedule(M_USD, add_months(TODAY, 1), "M USD schedule", tenor=12)
    sx = schedule(X, add_months(TODAY, 1), "X schedule")
    S.check("X's schedule of record is ACTIVE from today", sx["status"] == "ACTIVE"
            and sx["interestFrom"] == TODAY.isoformat(), (sx["status"], sx["interestFrom"]))

    print("\n== 1. Gating")
    S.check("the shipped policy has settlement disabled", ORIGINAL and ORIGINAL["payload"]["settlement"]["enabled"] is False,
            ORIGINAL)
    st, b = propose(X, {"quoteId": 1, "waive": {"ACCRUED_INTEREST": 1}})
    S.check("SETTLEMENT disabled -> 409 SERVICING_TYPE_NOT_ENABLED", st == 409 and "SERVICING_TYPE_NOT_ENABLED" in msg(b),
            (st, b))
    st, b = propose(X, {"quoteId": 1}, reason_code=None)
    S.check("no reason code -> 400 REASON_CODE_REQUIRED", st == 400 and "REASON_CODE_REQUIRED" in msg(b), (st, b))
    st, b = propose(X, {"quoteId": 1}, reason_code="AR_NOT_A_CODE_" + uuid.uuid4().hex[:4].upper())
    S.check("an ungoverned reason code -> 400", st == 400, (st, b))
    st, b = propose(X, {"quoteId": 1}, actor=None)
    S.check("no X-Actor -> 400", st == 400, (st, b))
    st, b = propose(X, {"quoteId": 1}, type_="TENOR_EXTENSION")
    S.check("an amount / tenor type is not a servicing type -> 400", st == 400, (st, b))
    S.check("the shipped policy has deferral and postponement disabled",
            ORIGINAL["payload"]["deferral"]["enabled"] is False and ORIGINAL["payload"]["postponement"]["enabled"] is False)
    st, b = propose(X, {"fromInstalment": 3, "count": 1, "recovery": "SPREAD"}, type_="DEFERRAL", reason_code="AR_DEFERRAL")
    S.check("DEFERRAL disabled -> 409 SERVICING_TYPE_NOT_ENABLED", st == 409 and "SERVICING_TYPE_NOT_ENABLED" in msg(b),
            (st, b))
    st, b = propose(X, {"fromInstalment": 3, "months": 1}, type_="POSTPONEMENT", reason_code="AR_POSTPONEMENT")
    S.check("POSTPONEMENT disabled -> 409 SERVICING_TYPE_NOT_ENABLED", st == 409
            and "SERVICING_TYPE_NOT_ENABLED" in msg(b), (st, b))
    on = copy.deepcopy(ORIGINAL["payload"])
    on["settlement"]["enabled"] = True
    on["deferral"]["enabled"] = True
    on["postponement"]["enabled"] = True
    on["quote"]["prepaymentFeeRate"] = 0.01
    set_policy(S, on, "enable SETTLEMENT (fee 1%), DEFERRAL and POSTPONEMENT")
    S.check("the three types are enabled through maker-checker", all(policy()["payload"][x]["enabled"] is True
            for x in ("settlement", "deferral", "postponement")))

    print("\n== 2. The quote's gates and refusals")
    st, b = quote(X, None, actor=None)
    S.check("quote without X-Actor -> 400", st == 400, (st, b))
    st, b = quote(X, None, actor="cad.maker")
    S.check("a person without the settlement-quote role -> 403", st == 403, (st, b))
    st, b = quote(X, None, actor="system.decision-service")
    S.check("a SERVICE principal -> 403 naming its kind", st == 403 and "SERVICE" in msg(b), (st, b))
    st, b = quote(Y, None)
    S.check("no schedule of record -> 409 SCHEDULE_OF_RECORD_REQUIRED", st == 409
            and "SCHEDULE_OF_RECORD_REQUIRED" in msg(b), (st, b))
    st, b = quote(X, TODAY - timedelta(days=1))
    S.check("a past settlement date -> 400", st == 400, (st, b))
    st, b = quote(X, TODAY + timedelta(days=8))
    S.check("a date beyond maxSettlementDays (7) -> 400", st == 400 and "maxSettlementDays" in msg(b), (st, b))
    schedule(Y, TODAY + timedelta(days=3), "Y schedule (first due in 3 days)")
    st, b = quote(Y, TODAY + timedelta(days=3))
    S.check("a date on the next due date -> 409 SETTLEMENT_DATE_PAST_DUE_DATE", st == 409
            and "SETTLEMENT_DATE_PAST_DUE_DATE" in msg(b), (st, b))
    st, b = quote(Y, TODAY + timedelta(days=5))
    S.check("a date after the next due date -> 409 SETTLEMENT_DATE_PAST_DUE_DATE", st == 409
            and "SETTLEMENT_DATE_PAST_DUE_DATE" in msg(b), (st, b))
    schedule(Z, TODAY - timedelta(days=10), "Z schedule (first instalment 10 days overdue)")
    st, b = quote(Z, TODAY)
    S.check("a ledger behind its schedule -> 409 SETTLEMENT_ARREARS_NOT_STATED", st == 409
            and "SETTLEMENT_ARREARS_NOT_STATED" in msg(b), (st, b))
    S.check("no quote was written by any refusal", all(
        call("GET", f"{SV}/{d['ref']}/facilities/{d['fref']}/settlement-quotes")[1] == [] for d in (X, Y, Z)))

    print("\n== 3. The quote, recomputed")
    when = TODAY + timedelta(days=5)
    st, qx = quote(X, when)
    qx = S.must(st, qx, "quote X")
    P = q(Decimal("30000000"), 2)
    rate = Decimal(str(sx["annualRate"]))
    accrued = q(P * rate * 5 / 365, 2)
    fee = q(P * Decimal("0.01"), 2)
    S.check("SQ-<id>, for the date asked, 5 days of accrual from the schedule's start",
            qx["quoteRef"] == f"SQ-{qx['id']}" and qx["settlementDate"] == when.isoformat()
            and qx["accrualDays"] == 5 and qx["accrualFrom"] == TODAY.isoformat() and qx["dayCountBasis"] == 365, qx)
    S.check("principal = the outstanding principal", Decimal(str(qx["principal"])) == P, qx["principal"])
    S.check("accrued interest = principal x rate x 5 / 365, HALF_UP", Decimal(str(qx["accruedInterest"])) == accrued,
            (qx["accruedInterest"], accrued))
    S.check("prepayment fee = principal x 1%", Decimal(str(qx["prepaymentFee"])) == fee, (qx["prepaymentFee"], fee))
    S.check("total = the sum", Decimal(str(qx["total"])) == P + accrued + fee, (qx["total"], P + accrued + fee))
    S.check("pins: the schedule version, the policy version, the price of record, the engine",
            qx["scheduleVersionNo"] == sx["versionNo"] and qx["scheduleId"] == sx["id"]
            and qx["policyVersion"] == policy()["version"] and qx["pricingId"] == X["pricingId"]
            and qx["engineVersion"] == "settlement-quote/1" and len(qx["ledgerFingerprint"]) == 64, qx)
    n_quotes = len(call("GET", f"{SV}/{X['ref']}/facilities/{X['fref']}/settlement-quotes")[1])
    n_audit = len(events("SettlementQuote", str(qx["id"])))
    st, rp = call("GET", f"{SV}/settlement-quotes/{qx['id']}/replay")
    S.check("replay on unchanged inputs: inputsMoved false, the same figures", st == 200 and rp["inputsMoved"] is False
            and Decimal(str(rp["recomputed"]["total"])) == Decimal(str(qx["total"])), rp)
    S.check("... and it wrote nothing", len(call("GET", f"{SV}/{X['ref']}/facilities/{X['fref']}/settlement-quotes")[1])
            == n_quotes and len(events("SettlementQuote", str(qx["id"]))) == n_audit)
    st, b = call("GET", f"{SV}/settlement-quotes/{qx['id']}/print", actor=None, raw=True)
    S.check("print without X-Actor -> 400", st == 400, st)
    st, b = call("GET", f"{SV}/settlement-quotes/{qx['id']}/print", actor="system.decision-service", raw=True)
    S.check("print as a SERVICE principal -> 403 naming its kind (the print stamps a HUMAN audit)", st == 403
            and "SERVICE" in str(b), (st, str(b)[:300]))
    st, html = call("GET", f"{SV}/settlement-quotes/{qx['id']}/print", actor="loan.ops", raw=True)
    head = html.split("<head>", 1)[1].lstrip() if "<head>" in html else ""
    S.check("the print's first head element is the nonce CSP", st == 200 and head.startswith(
        '<meta http-equiv="Content-Security-Policy"') and "nonce-" in head.split(">", 1)[0], head[:200])
    S.check("headed SETTLEMENT QUOTE — FOR <date>, NOT A CLOSURE",
            f"SETTLEMENT QUOTE — FOR {when.isoformat()}, NOT A CLOSURE" in html, html[:400])
    S.check("the print states the total and the fingerprint", str(qx["total"]).rstrip("0").rstrip(".") in html
            and qx["fingerprint"] in html)
    rendered = [e for e in events("SettlementQuote", qx["quoteRef"]) if e["eventType"] == "SETTLEMENT_QUOTE_RENDERED"]
    S.check("the print is audited SETTLEMENT_QUOTE_RENDERED, by the person, HUMAN", any(
        e.get("actor") == "loan.ops" and e.get("actorType") == "HUMAN" for e in rendered), rendered)
    S.check("... and the refused SERVICE principal's render was not audited",
            not any(e.get("actor") == "system.decision-service" for e in rendered), rendered)

    print("\n== 3b. After a paid instalment, interest accrues from its due date")
    sz = call("GET", f"{SV}/{Z['ref']}/facilities/{Z['fref']}/schedule-of-record")[1]
    r1 = sz["rows"][0]
    S.check("precondition: Z's first due date is past and after the schedule's interest start",
            date.fromisoformat(r1["dueDate"]) < TODAY and r1["dueDate"] > sz["interestFrom"], (r1["dueDate"], sz["interestFrom"]))
    repay(S, Z["ref"], Z["fref"], float(r1["principal"]), float(r1["interest"]), label="Z first instalment")
    st, qz = quote(Z, TODAY + timedelta(days=1))
    qz = S.must(st, qz, "quote Z after its first instalment is paid")
    pz = q(Decimal("20000000") - Decimal(str(r1["principal"])), 2)
    days_z = (TODAY + timedelta(days=1) - date.fromisoformat(r1["dueDate"])).days
    S.check("the accrual runs from the paid instalment's due date", qz["accrualFrom"] == r1["dueDate"]
            and qz["accrualDays"] == days_z, (qz["accrualFrom"], qz["accrualDays"], r1["dueDate"], days_z))
    S.check("... on the principal outstanding after it, recomputed",
            Decimal(str(qz["principal"])) == pz
            and Decimal(str(qz["accruedInterest"])) == q(pz * Decimal(str(sz["annualRate"])) * days_z / 365, 2),
            (qz["principal"], qz["accruedInterest"], pz))

    print("\n== 4. The SETTLEMENT's refusals")
    before = amendments_of(X)
    st, b = propose(X, {"quoteId": qx["id"], "waive": {"PRINCIPAL": 1000}})
    S.check("a principal waiver -> 409 SETTLEMENT_PRINCIPAL_CONCESSION", st == 409
            and "SETTLEMENT_PRINCIPAL_CONCESSION" in msg(b), (st, b))
    st, b = propose(X, {"quoteId": qx["id"], "waive": {"ACCRUED_INTEREST": 0, "PREPAYMENT_FEE": 0}})
    S.check("a nil concession -> 400 SETTLEMENT_NO_CONCESSION", st == 400 and "SETTLEMENT_NO_CONCESSION" in msg(b), (st, b))
    st, b = propose(X, {"quoteId": qx["id"], "waive": {}})
    S.check("no waiver named -> 400 SETTLEMENT_NO_CONCESSION", st == 400 and "SETTLEMENT_NO_CONCESSION" in msg(b), (st, b))
    st, b = propose(X, {"quoteId": qx["id"], "waive": {"PREPAYMENT_FEE": float(fee) + 1}})
    S.check("a waiver above the quote's figure -> 400", st == 400 and "above the quote" in msg(b), (st, b))
    st, b = propose(X, {"quoteId": qx["id"], "waive": {"PENAL_INTEREST": 10}})
    S.check("an unknown component -> 400", st == 400, (st, b))
    st, b = propose(X, {"quoteId": qx["id"], "waive": {"PREPAYMENT_FEE": 10}, "haircut": 5})
    S.check("an unknown term -> 400", st == 400, (st, b))
    st, qy = quote(Y, TODAY + timedelta(days=1))
    qy = S.must(st, qy, "quote Y")
    st, b = propose(X, {"quoteId": qy["id"], "waive": {"PREPAYMENT_FEE": 10}})
    S.check("another facility's quote -> 400", st == 400, (st, b))
    repay(S, Y["ref"], Y["fref"], 0, interest=1000, label="Y interest after its quote")
    st, rp = call("GET", f"{SV}/settlement-quotes/{qy['id']}/replay")
    S.check("Y's quote replays as moved once its ledger moved", st == 200 and rp["inputsMoved"] is True, rp)
    st, b = propose(Y, {"quoteId": qy["id"], "waive": {"PREPAYMENT_FEE": 10}})
    S.check("a quote whose ledger moved -> 409 SETTLEMENT_QUOTE_MOVED", st == 409
            and "SETTLEMENT_QUOTE_MOVED" in msg(b), (st, b))
    S.check("no amendment was written by any refusal", amendments_of(X) == before and amendments_of(Y) == [],
            (amendments_of(X), amendments_of(Y)))

    print("\n== 5. Routing: the TENOR_EXTENSION shape, never below the concession")
    st, te = call("POST", f"/decision/api/amendments/{X['ref']}/propose",
                  {"facilityRef": X["fref"], "newTenorMonths": 72, "reason": "routing probe"}, actor="rm.user")
    te = S.must(st, te, "probe TENOR_EXTENSION")
    S.must(*call("POST", f"/decision/api/amendments/{te['id']}/reject", {"reason": "probe"}, actor="credit.officer"),
           "reject the probe")
    # Integration review a-r2-6: the proposer's name in another letter case is the same person. AMK (RM) proposes; its
    # upper-case twin is its own directory record holding CRO, an individual authority above the amendment's tier, so
    # only the proposer comparison stands between the twin and a decision (both preconditions are checked below).
    AMK = "amd.maker." + uuid.uuid4().hex[:6]
    for key, held in ((AMK, ["RM"]), (AMK.upper(), ["CRO"])):
        st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": key, "payload": {
            "displayName": "Amendment maker (" + key + ")", "roles": held}}, actor="config.admin")
        rec = S.must(st, rec, f"register {key}")
        S.must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
               f"approve {key}")
    st, tc = None, None
    for _ in range(20):          # the maker's record arrives within decision-service's directory refresh
        st, tc = call("POST", f"/decision/api/amendments/{X['ref']}/propose",
                      {"facilityRef": X["fref"], "newTenorMonths": 72, "reason": "letter-case probe"}, actor=AMK)
        if st == 200:
            break
        time.sleep(3)
    tc = S.must(st, tc, "the maker proposes a TENOR_EXTENSION")
    twin = {}
    for _ in range(20):          # ... and the twin's
        twin = call("GET", "/decision/api/governance/rbac/principal?actor=" + AMK.upper(), actor=None)[1] or {}
        if "CRO" in (twin.get("roles") or []):
            break
        time.sleep(3)
    S.check("precondition: decision-service reads the twin as its own person holding CRO",
            twin.get("human") is True and "CRO" in (twin.get("roles") or []), twin)
    S.check("precondition: the amendment's authority is an individual tier CRO meets (only the comparison can refuse)",
            tc.get("requiredAuthority") in RANK and RANK[tc["requiredAuthority"]] <= RANK["CRO"]
            and tc["requiredAuthority"] not in ("CREDIT_COMMITTEE", "BOARD_COMMITTEE"), tc.get("requiredAuthority"))
    for verb, body in (("approve", {"comment": "letter-case probe"}), ("reject", {"reason": "letter-case probe"})):
        st, b = call("POST", f"/decision/api/amendments/{tc['id']}/{verb}", body, actor=AMK.upper())
        S.check(f"the proposer upper-cased cannot {verb} it (403, segregation of duties)", st == 403
                and "different from the proposer" in msg(b), (st, b))
    S.check("... and the amendment stays PROPOSED",
            next(x for x in amendments_of(X) if x["id"] == tc["id"])["status"] == "PROPOSED")
    S.must(*call("POST", f"/decision/api/amendments/{tc['id']}/reject", {"reason": "letter-case probe"},
                 actor="credit.officer"), "reject the letter-case probe")
    waive = {"ACCRUED_INTEREST": float(accrued), "PREPAYMENT_FEE": float(fee)}
    st, sa = propose(X, {"quoteId": qx["id"], "waive": waive})
    sa = S.must(st, sa, "propose SETTLEMENT")
    S.check("PROPOSED SETTLEMENT with its governed reason code and terms", sa["status"] == "PROPOSED"
            and sa["amendmentType"] == "SETTLEMENT" and sa["reasonCode"] == "AR_SETTLEMENT"
            and sa["settlementQuoteId"] == qx["id"], sa)
    S.check("the terms state the concession and the amount to settle",
            Decimal(str(sa["servicingTerms"]["concession"])) == accrued + fee
            and Decimal(str(sa["servicingTerms"]["amountToSettle"])) == P, sa["servicingTerms"])
    S.check("routed exposure equals the tenor extension's (the deal total, unchanged)",
            sa["routedExposure"] == te["routedExposure"], (sa["routedExposure"], te["routedExposure"]))
    S.check("a single-currency deal: neither the SETTLEMENT nor the tenor extension pins an FX snapshot (the"
            " multi-currency pin is §5b)", sa.get("fxSnapshot") is None and te.get("fxSnapshot") is None,
            (sa.get("fxSnapshot"), te.get("fxSnapshot")))
    ev_te = next(e for e in events("FacilityAmendment", str(te["id"])) if e["eventType"] == "FACILITY_AMENDMENT_PROPOSED")
    ev_sa = next(e for e in events("FacilityAmendment", str(sa["id"])) if e["eventType"] == "FACILITY_AMENDMENT_PROPOSED")
    dt, ds = ev_te["detail"], ev_sa["detail"]
    S.check("FACILITY_AMENDMENT_PROPOSED carries every detail key the tenor extension's does",
            set(dt) <= set(ds), set(dt) - set(ds))
    S.check("... the same DoA pack, matrix currency, routed exposure and facilities",
            all(dt.get(k) == ds.get(k) for k in ("doaPackCode", "doaPackVersion", "matrixCurrency", "routedExposure",
                                                  "facilities", "fxSnapshot", "exposureNormsEvaluated")),
            {k: (dt.get(k), ds.get(k)) for k in ("doaPackVersion", "matrixCurrency", "routedExposure")})
    conc_auth = sa["servicingTerms"]["concessionAuthority"]
    S.check("the authority is never below the tenor extension's", RANK.get(sa["requiredAuthority"], -1)
            >= RANK.get(te["requiredAuthority"], -1), (sa["requiredAuthority"], te["requiredAuthority"]))
    S.check("... nor below the concession's own tier", RANK.get(sa["requiredAuthority"], -1) >= RANK.get(conc_auth, -1),
            (sa["requiredAuthority"], conc_auth))
    S.check("... and it is lifted exactly when the concession outranks the base",
            sa["servicingTerms"]["liftedByConcession"] == (RANK.get(conc_auth, -1) > RANK.get(te["requiredAuthority"], -1)),
            sa["servicingTerms"])
    if sa["servicingTerms"]["liftedByConcession"]:
        S.check("a lifted route says so in its rule text", "settlement concession" in (sa.get("ruleApplied") or ""),
                sa.get("ruleApplied"))
    st, b = propose(X, {"quoteId": qx["id"], "waive": {"PREPAYMENT_FEE": 10}})
    S.check("a second servicing amendment while one is PROPOSED -> 409", st == 409, (st, b))
    # A fresh ORIGINAL draft, proposed while the settlement is PROPOSED: its confirm reaches the pending-amendment
    # guard (confirming the ACTIVE sx would be refused by the DRAFT-status check first, whatever the guard did).
    st, xd = call("POST", f"{SV}/{X['ref']}/facilities/{X['fref']}/schedules",
                  {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": add_months(TODAY, 1).isoformat(),
                   "tenorMonths": 24}, actor="loan.ops")
    xd = S.must(st, xd, "an ORIGINAL draft on X while the settlement is PROPOSED")
    st, b = call("POST", f"{SV}/schedules/{xd['id']}/confirm", actor="loan.checker")
    S.check("a draft is not confirmed while the settlement is PROPOSED -> 409 AMENDMENT_PENDING", st == 409
            and "AMENDMENT_PENDING" in msg(b), (st, b))
    S.check("... and sx is still the schedule of record", call("GET", f"{SV}/{X['ref']}/facilities/{X['fref']}"
            "/schedule-of-record")[1].get("id") == sx["id"])
    S.must(*call("POST", f"{SV}/schedules/{xd['id']}/reject", {"reason": "probe"}, actor="loan.checker"),
           "reject the probe draft")

    print("\n== 5b. A multi-currency deal: the servicing routes pin the FX snapshot and convert the concession")
    st, fxv = call("GET", "/limits/api/limits/eod/fx")
    fxv = S.must(st, fxv, "limit-service FX view")
    rates = {str(k).upper(): float(v) for k, v in (fxv.get("rates") or {}).items()}
    usd_inr = rates.get("USD", 0.0) / (rates.get("INR") or 1.0)
    want_m = 30_000_000 + round(2_000_000 * usd_inr, 2)
    S.check("non-vacuity: USD trades away from INR in the governed FX table", usd_inr > 1, rates)
    st, tm = call("POST", f"/decision/api/amendments/{M['ref']}/propose",
                  {"facilityRef": M["fref"], "newTenorMonths": 72, "reason": "routing probe"}, actor="rm.user")
    tm = S.must(st, tm, "probe TENOR_EXTENSION on M")
    S.must(*call("POST", f"/decision/api/amendments/{tm['id']}/reject", {"reason": "probe"}, actor="credit.officer"),
           "reject the M probe")
    pin = tm.get("fxSnapshot") or {}
    legs = pin.get("legs") or {}
    S.check("the tenor extension pins limit-service's FX snapshot: its version, both legs at the governed rates",
            pin.get("snapshotVersion") == fxv.get("snapshotVersion") and set(legs) == {"USD", "INR"}
            and all(legs[c].get("rate") == float(fxv["rates"][c]) for c in ("USD", "INR")), pin)
    S.check("... and routes on the FX-converted deal total (30M + 2M USD at the governed rate), not 32M",
            abs(tm["routedExposure"] - want_m) < 0.01, (tm["routedExposure"], want_m))
    st, dm = propose(M, {"fromInstalment": 3, "count": 1, "recovery": "SPREAD"}, type_="DEFERRAL",
                     reason_code="AR_DEFERRAL")
    dm = S.must(st, dm, "propose DEFERRAL on M's INR facility")
    S.check("the DEFERRAL pins the SAME, non-null FX snapshot", bool(pin) and dm.get("fxSnapshot") == pin,
            dm.get("fxSnapshot"))
    S.check("... and routes exactly like the tenor extension (authority, rule, converted routed exposure)",
            all(dm.get(x) == tm.get(x) for x in ("requiredAuthority", "ruleApplied", "routedExposure")),
            {x: (dm.get(x), tm.get(x)) for x in ("requiredAuthority", "ruleApplied", "routedExposure")})
    S.must(*call("POST", f"/decision/api/amendments/{dm['id']}/reject", {"reason": "routing probe"},
                 actor="credit.officer"), "reject the M deferral")
    st, qm = quote(M_USD, TODAY + timedelta(days=5))
    qm = S.must(st, qm, "quote M's USD facility")
    S.check("the quote is in the facility's own currency (USD)", qm.get("currency") == "USD", qm.get("currency"))
    st, sm = propose(M_USD, {"quoteId": qm["id"], "waive": {"PREPAYMENT_FEE": float(qm["prepaymentFee"])}})
    sm = S.must(st, sm, "propose SETTLEMENT on M's USD facility")
    tsm = sm["servicingTerms"]
    S.check("the SETTLEMENT pins the same FX snapshot and routes on the same converted deal total",
            sm.get("fxSnapshot") == pin and abs(sm["routedExposure"] - want_m) < 0.01,
            (sm.get("fxSnapshot"), sm.get("routedExposure"), want_m))
    conv = round(float(tsm["concession"]) * usd_inr, 2)
    S.check("the USD concession is routed in the matrix currency: concession x the governed USD/INR rate",
            tsm.get("concessionCurrency") == "USD" and abs(float(tsm["concessionInMatrixCurrency"]) - conv) < 0.011
            and float(tsm["concessionInMatrixCurrency"]) > float(tsm["concession"]), (tsm, conv))
    S.check("... at the tier of the converted figure with a deviation (CREDIT_OFFICER)",
            tsm.get("concessionAuthority") == "CREDIT_OFFICER", tsm.get("concessionAuthority"))
    S.must(*call("POST", f"/decision/api/amendments/{sm['id']}/reject", {"reason": "routing probe"},
                 actor="credit.officer"), "reject the M settlement")

    print("\n== 6. Approval moves nothing")
    figures_before = snapshot(X["ref"], X["cif"])
    sor_before = call("GET", f"{SV}/{X['ref']}/facilities/{X['fref']}/schedule-of-record")[1]
    st, b = call("POST", f"/decision/api/amendments/{sa['id']}/approve", {}, actor="rm.user")
    S.check("the proposer cannot approve (403)", st == 403, (st, b))
    if RANK.get(sa["requiredAuthority"], -1) > 1:
        st, b = call("POST", f"/decision/api/amendments/{sa['id']}/approve", {}, actor="rm.head")
        S.check("an approver below the required authority (RM_HEAD) -> 403", st == 403, (st, b))
    else:
        print("  NOTE  the settlement routed to RM_HEAD: no lower approver to try")
    approver = "credit.officer" if RANK.get(sa["requiredAuthority"], -1) <= 2 else "cro"
    st, ok = call("POST", f"/decision/api/amendments/{sa['id']}/approve", {"comment": "concession agreed"},
                  actor=approver)
    ok = S.must(st, ok, "approve SETTLEMENT")
    S.check("APPROVED, decided by the approver", ok["status"] == "APPROVED" and ok["decidedBy"] == approver, ok)
    S.check("rating / capital / pricing / facility / exposure / ECL / every limit line byte-identical",
            snapshot(X["ref"], X["cif"]) == figures_before)
    S.check("the schedule of record is unchanged", call("GET",
            f"{SV}/{X['ref']}/facilities/{X['fref']}/schedule-of-record")[1] == sor_before)
    ev = [e for e in events("FacilityAmendment", str(sa["id"])) if e["eventType"] == "FACILITY_AMENDMENT_APPROVED"]
    S.check("FACILITY_AMENDMENT_APPROVED states the type and that nothing moved", len(ev) == 1
            and ev[0]["detail"].get("type") == "SETTLEMENT" and ev[0]["detail"].get("movesNothing") is True, ev)

    print("\n== 7. The payment, then the SETTLED closure and its one notice")
    repay(S, X["ref"], X["fref"], 30_000_000, interest=0, label="the settlement payment (quote less concession)")
    clo = lambda body: call("POST", f"{SV}/{X['ref']}/facilities/{X['fref']}/closure", body, actor="loan.ops")
    st, b = clo({"reason": "SETTLED"})
    S.check("SETTLED without the amendment -> 409 SETTLEMENT_NOT_APPROVED", st == 409
            and "SETTLEMENT_NOT_APPROVED" in msg(b), (st, b))
    st, b = clo({"reason": "SETTLED", "settlementAmendmentId": te["id"]})
    S.check("SETTLED naming a tenor extension -> 409 SETTLEMENT_NOT_APPROVED", st == 409
            and "SETTLEMENT_NOT_APPROVED" in msg(b), (st, b))
    st, b = clo({"reason": "REPAID", "settlementAmendmentId": sa["id"]})
    S.check("a settlement amendment on a REPAID closure -> 400", st == 400, (st, b))
    st, c = clo({"reason": "SETTLED", "settlementAmendmentId": sa["id"], "note": "settled on the quote"})
    c = S.must(st, c, "request SETTLED closure")
    S.check("REQUESTED, reason SETTLED, citing the settlement", c["reason"] == "SETTLED"
            and c["settlementAmendmentId"] == sa["id"], c)
    st, ok = call("POST", f"{SV}/closures/{c['id']}/approve", {"reason": "settled"}, actor="credit.head")
    ok = S.must(st, ok, "approve SETTLED closure")
    S.check("the facility closes SETTLED", ok["status"] == "APPROVED" and ok["reason"] == "SETTLED", ok)
    st, notes = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={X['ref']}")
    settled = [n for n in notes or [] if n.get("eventType") == "LIFECYCLE_SETTLED"]
    S.check("exactly one LIFECYCLE_SETTLED notice, keyed by the closure", len(settled) == 1
            and settled[0]["dedupeKey"] == f"closure:{c['id']}", settled)
    v = settled[0]["vars"] if settled else {}
    S.check("... with no amount, currency or concession in its vars", not ({"amount", "currency", "concession"} & set(v)), v)
    S.check("... and the customer-safe settlement text", str(v.get("settlementText", "")).startswith("settled and closed on"),
            v)
    st, status = call("GET", f"{SV}/{X['ref']}")
    fac = next(f for f in status["facilities"] if f["facilityRef"] == X["fref"])
    S.check("servicing status reads CLOSED · SETTLED", fac["servicingStatus"] == "CLOSED"
            and fac["closureReason"] == "SETTLED", fac)

    print("\n== 7b. A concession that outranks the deal's tier lifts the route")
    # A deal small enough to route to the ladder's first tier (RM_HEAD, up to 50M at BBB or better): the concession
    # routes as a fresh exposure WITH a deviation, which the shipped DOA_MATRIX escalates one level (CREDIT_OFFICER),
    # so the settlement must be lifted above the deal's own tier.
    L = build_deal(S, "SAL", amount=20_000_000, draw=10_000_000)
    schedule(L, add_months(TODAY, 1), "L schedule")
    st, tl = call("POST", f"/decision/api/amendments/{L['ref']}/propose",
                  {"facilityRef": L["fref"], "newTenorMonths": 72, "reason": "routing probe"}, actor="rm.user")
    tl = S.must(st, tl, "probe TENOR_EXTENSION on L")
    S.must(*call("POST", f"/decision/api/amendments/{tl['id']}/reject", {"reason": "probe"}, actor="credit.officer"),
           "reject the L probe")
    S.check("precondition: L's tenor extension routes to RM_HEAD", tl["requiredAuthority"] == "RM_HEAD",
            (tl["requiredAuthority"], tl.get("ruleApplied")))
    st, ql = quote(L, TODAY + timedelta(days=5))
    ql = S.must(st, ql, "quote L")
    st, sl = propose(L, {"quoteId": ql["id"], "waive": {"PREPAYMENT_FEE": float(ql["prepaymentFee"])}})
    sl = S.must(st, sl, "propose SETTLEMENT on L")
    S.check("the concession routes to CREDIT_OFFICER (its own tier, escalated for the deviation)",
            sl["servicingTerms"]["concessionAuthority"] == "CREDIT_OFFICER", sl["servicingTerms"])
    S.check("... the settlement is lifted to it", sl["servicingTerms"]["liftedByConcession"] is True
            and sl["requiredAuthority"] == "CREDIT_OFFICER", (sl["requiredAuthority"], sl["servicingTerms"]))
    S.check("... and the rule text says so", "settlement concession" in (sl.get("ruleApplied") or ""), sl.get("ruleApplied"))
    st, b = call("POST", f"/decision/api/amendments/{sl['id']}/approve", {}, actor="rm.head")
    S.check("an RM_HEAD (the deal's own tier) cannot approve the lifted settlement (403)", st == 403, (st, b))
    S.must(*call("POST", f"/decision/api/amendments/{sl['id']}/reject", {"reason": "lift probe"}, actor="credit.officer"),
           "reject the L settlement")

    print("\n== 7c. The quote is re-checked at approval; the waivable list; nothing to defer")
    st, sl2 = propose(L, {"quoteId": ql["id"], "waive": {"PREPAYMENT_FEE": float(ql["prepaymentFee"])}})
    sl2 = S.must(st, sl2, "propose SETTLEMENT on L again")
    repay(S, L["ref"], L["fref"], 100_000, label="L part-payment after the proposal")
    st, b = call("POST", f"/decision/api/amendments/{sl2['id']}/approve", {}, actor="credit.officer")
    S.check("the ledger moved after the proposal -> approval 409 SETTLEMENT_QUOTE_MOVED", st == 409
            and "SETTLEMENT_QUOTE_MOVED" in msg(b), (st, b))
    S.check("... and the settlement is still PROPOSED", next(a for a in amendments_of(L) if a["id"] == sl2["id"])["status"]
            == "PROPOSED")
    S.must(*call("POST", f"/decision/api/amendments/{sl2['id']}/reject", {"reason": "quote moved"}, actor="credit.officer"),
           "reject the moved L settlement")
    narrow = copy.deepcopy(on)
    narrow["settlement"]["waivable"] = ["ACCRUED_INTEREST"]
    set_policy(S, narrow, "settlement waivable: accrued interest only")
    try:
        st, ql2 = quote(L, TODAY + timedelta(days=5))
        ql2 = S.must(st, ql2, "quote L under the narrowed policy")
        st, b = propose(L, {"quoteId": ql2["id"], "waive": {"PREPAYMENT_FEE": float(ql2["prepaymentFee"])}})
        S.check("a component the policy does not list as waivable -> 409 SETTLEMENT_WAIVER_NOT_ALLOWED", st == 409
                and "SETTLEMENT_WAIVER_NOT_ALLOWED" in msg(b), (st, b))
        S.check("... and nothing was proposed", not any(a["status"] == "PROPOSED" for a in amendments_of(L)))
    finally:
        set_policy(S, on, "restore the enabled policy")
    n_l = len(versions(L))
    st, b = call("POST", f"{SV}/{L['ref']}/facilities/{L['fref']}/schedules",
                 {"method": "BULLET", "frequency": "MONTHLY", "firstDueDate": add_months(TODAY, 1).isoformat(),
                  "tenorMonths": 24}, actor="loan.ops")
    S.check("a BULLET re-cut over L's EMI schedule of record -> 409 SCHEDULE_RECUT_DEFERS (a deferral is an amendment)",
            st == 409 and "SCHEDULE_RECUT_DEFERS" in msg(b) and "DEFERRAL" in msg(b), (st, b))
    S.check("... and no version was written", len(versions(L)) == n_l, (n_l, len(versions(L))))

    print("\n== 7d. Interest paid before the schedule of record never masks its unpaid instalment; nothing to defer")
    early = add_months(TODAY, -2)
    repay(S, W["ref"], W["fref"], 0, interest=500_000, label="W interest value-dated two months ago",
          value_date=early.isoformat())
    sw = schedule(W, TODAY - timedelta(days=10), "W BULLET schedule (first instalment 10 days overdue)", method="BULLET")
    due_i = q(Decimal(10_000_000) * Decimal(str(sw["annualRate"])) / 12, 2)
    S.check("precondition: W's first instalment is past and interest only, its interest the Python recompute, the"
            " early payment value-dated before the schedule's interestFrom and larger than the interest due",
            date.fromisoformat(sw["rows"][0]["dueDate"]) < TODAY and Decimal(str(sw["rows"][0]["principal"])) == 0
            and Decimal(str(sw["rows"][0]["interest"])) == due_i and early < date.fromisoformat(sw["interestFrom"])
            and Decimal(500_000) > due_i, (sw["rows"][0], sw["interestFrom"], due_i))
    st, b = quote(W, TODAY + timedelta(days=1))
    S.check("the quote is 409 SETTLEMENT_ARREARS_NOT_STATED: 0.00 confirmed since interestFrom against the interest due",
            st == 409 and "SETTLEMENT_ARREARS_NOT_STATED" in msg(b)
            and f"since {sw['interestFrom']} (0.00)" in msg(b) and f"interest due {due_i}" in msg(b), (st, b))
    S.check("... and no quote was written", call("GET", f"{SV}/{W['ref']}/facilities/{W['fref']}/settlement-quotes")[1]
            == [])
    st, b = propose(W, {"fromInstalment": 2, "count": 3, "recovery": "SPREAD"}, type_="DEFERRAL", reason_code="AR_DEFERRAL")
    S.check("deferring instalments that carry no principal (a BULLET's) -> 400 DEFERRAL_NOTHING_DEFERRED", st == 400
            and "DEFERRAL_NOTHING_DEFERRED" in msg(b), (st, b))
    S.check("... and no version was written", [v["id"] for v in versions(W) if v["status"] == "DRAFT"] == [])
    repay(S, W["ref"], W["fref"], 0, interest=float(due_i), label="W pays its first instalment's interest")
    st, qw = quote(W, TODAY + timedelta(days=1))
    qw = S.must(st, qw, "quote W once its first instalment's interest is paid")
    S.check("... then the quote is stated, accruing from that instalment's due date on the 10M outstanding",
            qw["accrualFrom"] == sw["rows"][0]["dueDate"] and Decimal(str(qw["principal"])) == Decimal(10_000_000),
            (qw["accrualFrom"], qw["principal"]))

    print("\n== 8. DEFERRAL")
    DF = build_deal(S, "SAD", amount=50_000_000, draw=24_000_000)
    PP = build_deal(S, "SAP", amount=50_000_000, draw=24_000_000)
    dterms = {"fromInstalment": 3, "count": 3, "recovery": "SPREAD"}
    st, b = propose(DF, dterms, type_="DEFERRAL", reason_code="AR_DEFERRAL")
    S.check("no schedule of record -> 409 SCHEDULE_OF_RECORD_REQUIRED", st == 409
            and "SCHEDULE_OF_RECORD_REQUIRED" in msg(b), (st, b))
    sd = schedule(DF, add_months(TODAY, 1), "DF schedule")
    base_rows = sd["rows"]
    rate = Decimal(str(sd["annualRate"]))
    st, b = propose(Z, {"fromInstalment": 1, "count": 1, "recovery": "SPREAD"}, type_="DEFERRAL", reason_code="AR_DEFERRAL")
    S.check("an instalment already due -> 409 SERVICING_ROW_PAST", st == 409 and "SERVICING_ROW_PAST" in msg(b), (st, b))
    for label, terms, code, needle in [
        ("a block reaching the last instalment", {"fromInstalment": 20, "count": 5, "recovery": "END"}, 409,
         "DEFERRAL_NO_RECOVERY_ROWS"),
        ("a count above maxInstalments (6)", {"fromInstalment": 3, "count": 7, "recovery": "SPREAD"}, 400, "count"),
        ("an unknown recovery", {"fromInstalment": 3, "count": 2, "recovery": "BALLOON"}, 400, "recovery"),
        ("an unknown term", {"fromInstalment": 3, "count": 2, "recovery": "SPREAD", "capitalise": True}, 400, "capitalise"),
        ("an instalment beyond the schedule", {"fromInstalment": 25, "count": 1, "recovery": "SPREAD"}, 400, "beyond"),
        ("no fromInstalment", {"count": 1, "recovery": "SPREAD"}, 400, "fromInstalment"),
    ]:
        st, b = propose(DF, terms, type_="DEFERRAL", reason_code="AR_DEFERRAL")
        S.check(f"DEFERRAL refused: {label} ({code})", st == code and needle in msg(b), (st, msg(b)[:200]))
    S.check("no amendment and no schedule version written by any refusal", amendments_of(DF) == []
            and len(versions(DF)) == 1, (amendments_of(DF), len(versions(DF))))
    st, te = call("POST", f"/decision/api/amendments/{DF['ref']}/propose",
                  {"facilityRef": DF["fref"], "newTenorMonths": 72, "reason": "routing probe"}, actor="rm.user")
    te = S.must(st, te, "probe TENOR_EXTENSION on DF")
    S.must(*call("POST", f"/decision/api/amendments/{te['id']}/reject", {"reason": "probe"}, actor="credit.officer"),
           "reject the DF probe")
    # An ORIGINAL draft proposed while the deferral is pending: once the deferral is approved it must not undo it.
    st, da = propose(DF, dterms, type_="DEFERRAL", reason_code="AR_DEFERRAL")
    da = S.must(st, da, "propose DEFERRAL")
    S.check("PROPOSED DEFERRAL with its reason code, terms and draft version", da["status"] == "PROPOSED"
            and da["amendmentType"] == "DEFERRAL" and da["reasonCode"] == "AR_DEFERRAL"
            and da["scheduleVersionId"] and da["servicingTerms"]["fromInstalment"] == 3, da)
    S.check("routing equals the tenor extension's: authority, rule, routed exposure",
            all(da.get(x) == te.get(x) for x in ("requiredAuthority", "ruleApplied", "routedExposure")),
            {x: (da.get(x), te.get(x)) for x in ("requiredAuthority", "ruleApplied", "routedExposure")})
    S.check("... a single-currency deal: neither pins an FX snapshot (the multi-currency pin is §5b)",
            da.get("fxSnapshot") is None and te.get("fxSnapshot") is None, (da.get("fxSnapshot"), te.get("fxSnapshot")))
    ev_te = next(e for e in events("FacilityAmendment", str(te["id"])) if e["eventType"] == "FACILITY_AMENDMENT_PROPOSED")
    ev_da = next(e for e in events("FacilityAmendment", str(da["id"])) if e["eventType"] == "FACILITY_AMENDMENT_PROPOSED")
    dt, dd = ev_te["detail"], ev_da["detail"]
    S.check("FACILITY_AMENDMENT_PROPOSED carries the tenor extension's detail keys, the same DoA pack version",
            set(dt) <= set(dd) and all(dt.get(k) == dd.get(k) for k in (
                "doaPackCode", "doaPackVersion", "matrixCurrency", "routedExposure", "facilities", "fxSnapshot",
                "requiredAuthority", "committeeClass", "quorumRequired")),
            (set(dt) - set(dd), {k: (dt.get(k), dd.get(k)) for k in ("doaPackVersion", "requiredAuthority")}))
    st, orig_draft = call("POST", f"{SV}/{DF['ref']}/facilities/{DF['fref']}/schedules",
                          {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": add_months(TODAY, 1).isoformat(),
                           "tenorMonths": 24}, actor="loan.ops")
    orig_draft = S.must(st, orig_draft, "an ORIGINAL draft while the deferral is pending")
    draft = next(v for v in versions(DF) if v["id"] == da["scheduleVersionId"])
    S.check("the draft version: basis DEFERRAL, DRAFT, pinned to the ACTIVE version and to its amendment",
            draft["basis"] == "DEFERRAL" and draft["status"] == "DRAFT" and draft["baseVersionId"] == sd["id"]
            and draft["amendmentId"] == da["id"] and draft["proposedBy"] == "rm.user", draft)
    want = recut(base_rows, rate, 1, 3, "DEFERRAL", n=3, recovery="SPREAD")
    ok, why = same_rows(draft["rows"], want)
    S.check("its rows equal the Python recompute (block interest only, principal spread, interest on the higher balances)",
            ok, why)
    S.check("rows before instalment 3 are byte-identical to the schedule of record", draft["rows"][:2] == base_rows[:2],
            (draft["rows"][:2], base_rows[:2]))
    S.check("instalments 3..5 carry interest only", all(Decimal(str(r["principal"])) == 0 and Decimal(str(r["interest"])) > 0
            for r in draft["rows"][2:5]))
    S.check("the principals sum unchanged, the tenor and row count unchanged",
            Decimal(str(draft["totalPrincipal"])) == Decimal(str(sd["totalPrincipal"]))
            and draft["tenorMonths"] == sd["tenorMonths"] and len(draft["rows"]) == len(base_rows))
    S.check("the deferred principal is stated", Decimal(str(da["servicingTerms"]["deferredPrincipal"]))
            == sum(Decimal(str(r["principal"])) for r in base_rows[2:5]), da["servicingTerms"])
    st, b = call("POST", f"{SV}/schedules/{draft['id']}/confirm", actor="loan.checker")
    S.check("the draft is decided only through its amendment (409 SCHEDULE_DECIDED_BY_AMENDMENT)", st == 409
            and "SCHEDULE_DECIDED_BY_AMENDMENT" in msg(b), (st, b))
    figures = snapshot(DF["ref"], DF["cif"])
    st, b = call("POST", f"/decision/api/amendments/{da['id']}/approve", {}, actor="rm.user")
    S.check("the proposer cannot approve (403)", st == 403, (st, b))
    approver = "credit.officer" if RANK.get(da["requiredAuthority"], -1) <= 2 else "cro"
    st, ok_a = call("POST", f"/decision/api/amendments/{da['id']}/approve", {"comment": "deferral agreed"}, actor=approver)
    ok_a = S.must(st, ok_a, "approve DEFERRAL")
    S.check("APPROVED", ok_a["status"] == "APPROVED" and ok_a["decidedBy"] == approver, ok_a)
    sor = call("GET", f"{SV}/{DF['ref']}/facilities/{DF['fref']}/schedule-of-record")[1]
    S.check("the deferral version is now the schedule of record", sor["id"] == draft["id"] and sor["status"] == "ACTIVE"
            and sor["basis"] == "DEFERRAL" and sor["rows"] == draft["rows"], (sor.get("id"), sor.get("status")))
    S.check("... and the version it re-cut is SUPERSEDED", next(v for v in versions(DF) if v["id"] == sd["id"])["status"]
            == "SUPERSEDED")
    S.check("facility amount and tenor, limit node, rating / capital / pricing / exposure / ECL byte-identical",
            snapshot(DF["ref"], DF["cif"]) == figures)
    ev = [e for e in events("FacilityAmendment", str(da["id"])) if e["eventType"] == "FACILITY_AMENDMENT_APPROVED"]
    S.check("FACILITY_AMENDMENT_APPROVED states the type and the version", len(ev) == 1
            and ev[0]["detail"].get("type") == "DEFERRAL" and ev[0]["detail"].get("scheduleVersionId") == draft["id"], ev)
    st, b = call("POST", f"{SV}/schedules/{orig_draft['id']}/confirm", actor="loan.checker")
    S.check("an ORIGINAL draft proposed before the approval cannot undo it (409 SCHEDULE_MOVED)", st == 409
            and "SCHEDULE_MOVED" in msg(b), (st, b))
    S.must(*call("POST", f"{SV}/schedules/{orig_draft['id']}/reject", {"reason": "superseded by the deferral"},
                 actor="loan.checker"), "reject the stale ORIGINAL draft")
    # END recovery, then a rejection
    st, de = propose(DF, {"fromInstalment": 8, "count": 2, "recovery": "END"}, type_="DEFERRAL", reason_code="AR_DEFERRAL")
    de = S.must(st, de, "propose END DEFERRAL")
    dend = next(v for v in versions(DF) if v["id"] == de["scheduleVersionId"])
    ok, why = same_rows(dend["rows"], recut(sor["rows"], rate, 1, 8, "DEFERRAL", n=2, recovery="END"))
    S.check("an END deferral recovers on the last instalment (Python recompute), over the deferral of record", ok, why)
    S.check("... pinned to the deferral version of record", dend["baseVersionId"] == sor["id"], dend["baseVersionId"])
    S.must(*call("POST", f"/decision/api/amendments/{de['id']}/reject", {"reason": "not agreed"}, actor="credit.officer"),
           "reject the END deferral")
    S.check("rejecting it marks its version REJECTED", next(v for v in versions(DF) if v["id"] == dend["id"])["status"]
            == "REJECTED")
    S.check("... and the schedule of record is as it was", call(
        "GET", f"{SV}/{DF['ref']}/facilities/{DF['fref']}/schedule-of-record")[1] == sor)

    print("\n== 9. POSTPONEMENT on a quarterly schedule")
    st, b = propose(PP, {"fromInstalment": 2, "months": 6}, type_="POSTPONEMENT", reason_code="AR_POSTPONEMENT")
    S.check("no schedule of record -> 409 SCHEDULE_OF_RECORD_REQUIRED", st == 409
            and "SCHEDULE_OF_RECORD_REQUIRED" in msg(b), (st, b))
    first_q = add_months(TODAY, 3)
    st, v = call("POST", f"{SV}/{PP['ref']}/facilities/{PP['fref']}/schedules",
                 {"method": "EQUAL_PRINCIPAL", "frequency": "QUARTERLY", "firstDueDate": first_q.isoformat(),
                  "tenorMonths": 24}, actor="loan.ops")
    v = S.must(st, v, "PP schedule propose")
    sp = S.must(*call("POST", f"{SV}/schedules/{v['id']}/confirm", actor="loan.checker"), "PP schedule confirm")
    fac_before = next(f for f in call("GET", f"/origination/api/applications/{PP['ref']}/facilities")[1]
                      if f["reference"] == PP["fref"])
    node_before = call("GET", f"/limits/api/limits/by-facility?applicationRef={PP['ref']}&facilityRef={PP['fref']}")[1]
    for label, terms, needle in [("months not a multiple of the quarter", {"fromInstalment": 2, "months": 4}, "multiple"),
                                 ("months above maxMonths (12)", {"fromInstalment": 2, "months": 15}, "months"),
                                 ("an unknown term", {"fromInstalment": 2, "months": 6, "count": 1}, "count")]:
        st, b = propose(PP, terms, type_="POSTPONEMENT", reason_code="AR_POSTPONEMENT")
        S.check(f"POSTPONEMENT refused: {label} (400)", st == 400 and needle in msg(b), (st, msg(b)[:200]))
    st, pa = propose(PP, {"fromInstalment": 2, "months": 6}, type_="POSTPONEMENT", reason_code="AR_POSTPONEMENT")
    pa = S.must(st, pa, "propose POSTPONEMENT")
    S.check("PROPOSED POSTPONEMENT: the facility's tenor + 6 proposed", pa["status"] == "PROPOSED"
            and pa["proposedTenorMonths"] == fac_before["tenorMonths"] + 6
            and pa["servicingTerms"]["gapRows"] == 2, pa)
    pdraft = next(x for x in versions(PP) if x["id"] == pa["scheduleVersionId"])
    want = recut(sp["rows"], Decimal(str(sp["annualRate"])), 3, 2, "POSTPONEMENT", months=6, first_due=first_q)
    ok, why = same_rows(pdraft["rows"], want)
    S.check("its rows equal the Python recompute: two interest-only rows at the gap's original dates, the rest shifted",
            ok, why)
    S.check("row 1 byte-identical; 10 rows; tenor 30; principals sum unchanged", pdraft["rows"][:1] == sp["rows"][:1]
            and len(pdraft["rows"]) == 10 and pdraft["tenorMonths"] == 30 and pdraft["basis"] == "POSTPONEMENT"
            and Decimal(str(pdraft["totalPrincipal"])) == Decimal(str(sp["totalPrincipal"])), pdraft["tenorMonths"])
    figures = json.loads(snapshot(PP["ref"], PP["cif"]))
    approver = "credit.officer" if RANK.get(pa["requiredAuthority"], -1) <= 2 else "cro"
    # The policy in force at APPROVAL governs too: caps lowered below the proposal, or the type switched off, refuse it.
    capped = copy.deepcopy(on)
    capped["schedule"]["maxTenorMonths"] = fac_before["tenorMonths"] + 4
    set_policy(S, capped, "lower schedule.maxTenorMonths below the proposed facility tenor")
    try:
        st, b = propose(PP, {"fromInstalment": 2, "months": 6}, type_="POSTPONEMENT", reason_code="AR_POSTPONEMENT")
        S.check("a postponement taking the facility tenor above schedule.maxTenorMonths -> 400", st == 400
                and "above" in msg(b) and str(capped["schedule"]["maxTenorMonths"]) in msg(b), (st, msg(b)[:200]))
        st, b = call("POST", f"/decision/api/amendments/{pa['id']}/approve", {}, actor=approver)
        S.check("approving a postponement the lowered cap no longer allows -> 409 SERVICING_POLICY_MOVED", st == 409
                and "SERVICING_POLICY_MOVED" in msg(b), (st, b))
        off = copy.deepcopy(on)
        off["postponement"]["enabled"] = False
        set_policy(S, off, "switch POSTPONEMENT off while one is PROPOSED")
        st, b = call("POST", f"/decision/api/amendments/{pa['id']}/approve", {}, actor=approver)
        S.check("approving a postponement once the type is switched off -> 409 SERVICING_TYPE_NOT_ENABLED", st == 409
                and "SERVICING_TYPE_NOT_ENABLED" in msg(b), (st, b))
    finally:
        set_policy(S, on, "re-enable POSTPONEMENT")
    S.check("... and the refused approvals left it PROPOSED, its draft DRAFT and the facility tenor unmoved",
            next(a for a in amendments_of(PP) if a["id"] == pa["id"])["status"] == "PROPOSED"
            and next(x for x in versions(PP) if x["id"] == pa["scheduleVersionId"])["status"] == "DRAFT"
            and json.loads(snapshot(PP["ref"], PP["cif"])) == figures)
    st, ok_p = call("POST", f"/decision/api/amendments/{pa['id']}/approve", {"comment": "postponed"}, actor=approver)
    ok_p = S.must(st, ok_p, "approve POSTPONEMENT")
    S.check("APPROVED and applied", ok_p["status"] == "APPROVED" and ok_p.get("appliedAt"), ok_p)
    fac_after = next(f for f in call("GET", f"/origination/api/applications/{PP['ref']}/facilities")[1]
                     if f["reference"] == PP["fref"])
    node_after = call("GET", f"/limits/api/limits/by-facility?applicationRef={PP['ref']}&facilityRef={PP['fref']}")[1]
    S.check("the facility of record's tenor grew by 6 months", fac_after["tenorMonths"] == fac_before["tenorMonths"] + 6,
            (fac_before["tenorMonths"], fac_after["tenorMonths"]))
    S.check("... and the limit node's", node_after["tenorMonths"] == node_before["tenorMonths"] + 6,
            (node_before.get("tenorMonths"), node_after.get("tenorMonths")))
    S.check("the facility amount and the limit node's amounts are unchanged",
            fac_after["amount"] == fac_before["amount"] and all(node_after.get(x) == node_before.get(x) for x in (
                "sanctionedAmount", "outstanding", "cumulativeDrawn", "reserved")))
    after = json.loads(snapshot(PP["ref"], PP["cif"]))
    S.check("rating / capital / pricing / exposure / ECL byte-identical", all(after[x] == figures[x]
            for x in ("risk", "exposure", "ecl")))
    fa = {f["reference"]: f for f in after["facilities"][1]}
    fb = {f["reference"]: f for f in figures["facilities"][1]}
    fdiff = sorted(k for k in set(fa[PP["fref"]]) | set(fb[PP["fref"]]) if fa[PP["fref"]].get(k) != fb[PP["fref"]].get(k))
    S.check("on the facility of record only the tenor moved (and its updatedAt stamp)", "tenorMonths" in fdiff
            and set(fdiff) <= {"tenorMonths", "updatedAt"}
            and {r: f for r, f in fa.items() if r != PP["fref"]} == {r: f for r, f in fb.items() if r != PP["fref"]}, fdiff)
    la = {n["reference"]: n for n in after["limits"][1]}
    lb = {n["reference"]: n for n in figures["limits"][1]}
    fnode = node_after["reference"]
    ldiff = sorted(k for k in la[fnode] if la[fnode].get(k) != lb[fnode].get(k))
    S.check("on the limit tree only the facility's line moved, and only its tenor", ldiff == ["tenorMonths"]
            and {r: n for r, n in la.items() if r != fnode} == {r: n for r, n in lb.items() if r != fnode}, ldiff)
    S.check("the version it was cut from is SUPERSEDED", next(x for x in versions(PP) if x["id"] == sp["id"])["status"]
            == "SUPERSEDED")
    sor = call("GET", f"{SV}/{PP['ref']}/facilities/{PP['fref']}/schedule-of-record")[1]
    S.check("the postponement version is now the schedule of record", sor["id"] == pdraft["id"]
            and sor["basis"] == "POSTPONEMENT", sor.get("id"))
finally:
    if ORIGINAL and policy() and policy()["payload"] != ORIGINAL["payload"]:
        set_policy(S, ORIGINAL["payload"], "restore SERVICING_POLICY")
    S.check("SERVICING_POLICY restored", policy() is not None and policy()["payload"] == ORIGINAL["payload"])

S.finish()
