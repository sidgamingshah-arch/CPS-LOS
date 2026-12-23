#!/usr/bin/env python3
"""
Theme Q A3 (BDB week 4, lane a): the settlement quote and the SETTLEMENT servicing amendment — e2e through the gateway.

  0. Three deals of their own, each drawn, with a schedule of record confirmed by two people.
  1. Gating: with settlement disabled a SETTLEMENT is 409 SERVICING_TYPE_NOT_ENABLED; a reason code is required (400
     REASON_CODE_REQUIRED) and must be governed (400); enabling a type not built is 400 SERVICING_TYPE_NOT_BUILT.
     Then SETTLEMENT is enabled maker-checker (prepayment fee 1%), and restored in `finally`.
  2. The quote's gates and refusals: X-Actor 400, no role 403, a SERVICE principal 403; no schedule of record 409
     SCHEDULE_OF_RECORD_REQUIRED; a past date and one beyond maxSettlementDays 400; a date on or after the next due date
     409 SETTLEMENT_DATE_PAST_DUE_DATE; a ledger behind its schedule 409 SETTLEMENT_ARREARS_NOT_STATED.
  3. The quote for a settlement 5 days ahead equals the Python Decimal recompute (principal, accrued interest at
     actual/365 from the schedule's start, the prepayment fee, the total), with every pin; replay states inputsMoved
     false and writes nothing; the print page's first head element is the nonce CSP, it is headed SETTLEMENT QUOTE —
     FOR <date>, NOT A CLOSURE, and it is audited.
  4. The SETTLEMENT's refusals: a principal waiver 409 SETTLEMENT_PRINCIPAL_CONCESSION, a nil concession 400
     SETTLEMENT_NO_CONCESSION, a waiver above the quote 400, an unknown term 400, another facility's quote 400, a quote
     whose ledger moved 409 SETTLEMENT_QUOTE_MOVED; nothing is written by any of them.
  5. Routing: the SETTLEMENT's routed exposure, DoA pack version, matrix currency and FX snapshot equal those of a
     TENOR_EXTENSION proposed (then rejected) on the same facility a moment before, its FACILITY_AMENDMENT_PROPOSED
     event carries the same detail keys, and its authority is never below the tenor extension's or the concession's own.
  6. Approval: the proposer cannot (403); a person with the authority approves and NOTHING moves — the facility, the
     limit line, the schedule of record, rating / capital / pricing / exposure / ECL byte-identical.
  7. The borrower pays the quote less the concession as an ordinary repayment; a SETTLED closure without the amendment,
     or naming another, is 409 SETTLEMENT_NOT_APPROVED; with it the facility closes SETTLED, and exactly one
     LIFECYCLE_SETTLED notice is recorded, with no amount in its vars.
  8. e2e_amendment and e2e_collections stay green, unchanged (they run in the regression beside this suite).
"""
import copy
import uuid
from datetime import date, timedelta
from decimal import Decimal

from _servicing_fixture import (Suite, add_months, build_deal, call, msg, policy, q, repay, set_policy, snapshot)

S = Suite("e2e_servicing_amendments")
SV = "/decision/api/servicing"
TODAY = date.today()
RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}


def schedule(deal, first_due, label):
    st, v = call("POST", f"{SV}/{deal['ref']}/facilities/{deal['fref']}/schedules",
                 {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": first_due.isoformat(), "tenorMonths": 24},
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
    bad = copy.deepcopy(ORIGINAL["payload"])
    bad["deferral"]["enabled"] = True
    st, b = call("POST", "/config/api/masters/SERVICING_POLICY", {"recordKey": "DEFAULT", "payload": bad},
                 actor="credit.ops")
    S.check("enabling DEFERRAL (not built in this tier) -> 400 SERVICING_TYPE_NOT_BUILT",
            st == 400 and "SERVICING_TYPE_NOT_BUILT" in msg(b), (st, b))
    on = copy.deepcopy(ORIGINAL["payload"])
    on["settlement"]["enabled"] = True
    on["quote"]["prepaymentFeeRate"] = 0.01
    set_policy(S, on, "enable SETTLEMENT, fee 1%")
    S.check("SETTLEMENT is enabled through maker-checker", policy()["payload"]["settlement"]["enabled"] is True)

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
    S.check("no quote was written by any refusal", call("GET", f"{SV}/{X['ref']}/facilities/{X['fref']}/settlement-quotes")[1]
            == [] and call("GET", f"{SV}/{Z['ref']}/facilities/{Z['fref']}/settlement-quotes")[1] == [])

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
    st, html = call("GET", f"{SV}/settlement-quotes/{qx['id']}/print", actor="loan.ops", raw=True)
    head = html.split("<head>", 1)[1].lstrip() if "<head>" in html else ""
    S.check("the print's first head element is the nonce CSP", st == 200 and head.startswith(
        '<meta http-equiv="Content-Security-Policy"') and "nonce-" in head.split(">", 1)[0], head[:200])
    S.check("headed SETTLEMENT QUOTE — FOR <date>, NOT A CLOSURE",
            f"SETTLEMENT QUOTE — FOR {when.isoformat()}, NOT A CLOSURE" in html, html[:400])
    S.check("the print states the total and the fingerprint", str(qx["total"]).rstrip("0").rstrip(".") in html
            and qx["fingerprint"] in html)
    S.check("the print is audited SETTLEMENT_QUOTE_RENDERED", any(e["eventType"] == "SETTLEMENT_QUOTE_RENDERED"
            for e in events("SettlementQuote", qx["quoteRef"])))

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
    S.check("the FX snapshot equals the tenor extension's", sa.get("fxSnapshot") == te.get("fxSnapshot"))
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
    st, b = call("POST", f"{SV}/schedules/{sx['id']}/confirm", actor="loan.checker")
    S.check("the schedule line is not re-confirmed while the settlement is PROPOSED", st == 409, (st, b))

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
finally:
    if ORIGINAL and policy() and policy()["payload"] != ORIGINAL["payload"]:
        set_policy(S, ORIGINAL["payload"], "restore SERVICING_POLICY")
    S.check("SERVICING_POLICY restored", policy() is not None and policy()["payload"] == ORIGINAL["payload"])

S.finish()
