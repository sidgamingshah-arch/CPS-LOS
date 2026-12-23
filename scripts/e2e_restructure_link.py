#!/usr/bin/env python3
"""
Theme Q A5 (BDB week 4, lane a): restructure linkage — e2e through the gateway.

A restructure is a take-out by a new, separately decided deal: a facility of the new deal names the facility of record
it takes out; the old facility closes only as RESTRUCTURED, only once the new deal is decided, and only with its balance
repaid by an ordinary repayment (nothing is transferred).

  0. The deals: OLD (decided APPROVE, drawn), NEW / NEW2 for the same counterparty (undecided; NEW2 routed later),
     OTHER for another.
  1. Link gates and refusals: X-Actor 400, no reason 400, a person without restructure-link 403, a SERVICE principal
     403; an unknown facility on either side 404; RESTRUCTURE_SELF, RESTRUCTURE_COUNTERPARTY_MISMATCH,
     RESTRUCTURE_SOURCE_NOT_SANCTIONED; a restructuring deal past PRICING 409 STRUCTURE_LOCKED; nothing written by any.
  2. The link: ACTIVE, listed on both deals, read by the closing lookup (404 where none); a second link of the same
     facility 409 RESTRUCTURE_ALREADY_LINKED; withdraw (reason 400, then WITHDRAWN, again 409); a path padded with
     spaces stores the records' own references; two concurrent links give exactly one.
  3. Closure: REPAID is 409 RESTRUCTURE_LINKED (drawn, then repaid in full); RESTRUCTURED is 409
     RESTRUCTURE_NOT_DECIDED while the new deal is undecided, readiness saying it closes as RESTRUCTURED; once the new
     deal is decided the link cannot be withdrawn (STRUCTURE_LOCKED), and the RESTRUCTURED closure is requested,
     citing the link and the deal, and approved: the limit line CLOSED, origination's facility unchanged, no
     LIFECYCLE_SETTLED notice; on the old deal's limit tree exactly the closed line (CLOSED) and its ancestors (less
     the line's sanctioned / base amount, nothing else) moved.
  4. A declined restructure: the facility it named stays refused (RESTRUCTURE_NOT_DECIDED naming DECLINED).
  5. A take-out facility an ACTIVE link names cannot be removed from its deal (409 RESTRUCTURE_LINKED_FACILITY, the
     facility and the link kept); once the link is withdrawn it can.
"""
import copy
import json
import threading
from datetime import timedelta

from _servicing_fixture import (Suite, add_months, build_deal, call, cancel_deltas, drawdown, limit_nodes, msg, policy,
                               repay, set_policy, snapshot, utc_today, SPREAD)

S = Suite("e2e_restructure_link")
SV = "/decision/api/servicing"
OR = "/origination/api"


def link(new, old, reason="take-out by the restructuring deal", actor="rm.user", new_fac=None, old_fac=None):
    body = {"closesApplicationReference": old["ref"], "closesFacilityRef": old_fac or old["fref"], "reason": reason}
    return call("POST", f"{OR}/applications/{new['ref']}/facilities/{new_fac or new['fref']}/restructure-links", body,
                actor=actor)


def links_of(deal):
    return call("GET", f"{OR}/applications/{deal['ref']}/restructure-links")[1]


def new_app(cp, amount=10_000_000):
    st, app = call("POST", f"{OR}/applications", {
        "counterpartyId": cp["counterpartyId"], "counterpartyRef": cp["counterpartyRef"],
        "counterpartyName": cp["counterpartyName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "facilityType": "TERM_LOAN", "requestedAmount": amount, "currency": "INR", "tenorMonths": 60,
        "purpose": "Restructure take-out", "collateralType": "PROPERTY", "collateralValue": amount * 0.9,
        "secured": True}, actor="rm.user")
    app = S.must(st, app, "a new application for the counterparty")
    facs = S.must(*call("GET", f"{OR}/applications/{app['reference']}/facilities"), "facilities")
    return {"ref": app["reference"], "fref": facs[0]["reference"]}


def price(deal):
    """Spread, rate (confirmed), capital, pricing (accepted), limit tree — the deal is then past PRICING."""
    ref = deal["ref"]
    call("POST", f"{OR}/applications/{ref}/spread", SPREAD, actor="analyst.user")
    call("POST", f"{OR}/applications/{ref}/spread/confirm", actor="credit.officer")
    S.must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"{ref}: rate")
    S.must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="analyst.user"), f"{ref}: capital")
    pr = S.must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="analyst.user"), f"{ref}: pricing")
    S.must(*call("POST", f"/risk/api/risk/{ref}/pricing/accept", {"pricingId": pr.get("id")}, actor="rm.user"),
           f"{ref}: accept pricing")
    S.must(*call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops"), f"{ref}: limit tree")


def decide(deal, outcome):
    ref = deal["ref"]
    S.must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"{ref}: confirm rating")
    r = S.must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"{ref}: route")
    S.check(f"{ref} routes to a single signatory", not r.get("committeeMode"), r.get("requiredAuthority"))
    decider = "credit.officer" if r["requiredAuthority"] in ("RM_HEAD", "CREDIT_OFFICER") else "cro"
    body = {"outcome": outcome, "role": r["requiredAuthority"], "rationale": f"restructure suite: {outcome.lower()}"}
    d = S.must(*call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=decider), f"{ref}: decide")
    S.check(f"{ref} DECIDED {outcome}", d.get("status") == "DECIDED" and d.get("outcome") == outcome, d.get("status"))
    return d


def status_of(deal):
    return call("GET", f"{OR}/applications/{deal['ref']}")[1].get("status")


def close(deal, reason, actor="loan.ops"):
    return call("POST", f"{SV}/{deal['ref']}/facilities/{deal['fref']}/closure", {"reason": reason}, actor=actor)


print("== 0. The deals")
OLD = build_deal(S, "RLO", amount=10_000_000, draw=0, release=False)
decide(OLD, "APPROVE")
S.check("OLD is APPROVED", status_of(OLD) == "APPROVED", status_of(OLD))
call("POST", f"/decision/api/cps/{OLD['ref']}/seed", actor="credit.ops")
for c in call("GET", f"/decision/api/cps/{OLD['ref']}")[1] or []:
    if c["mandatory"] and c["status"] == "OPEN":
        call("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + c["code"]}, actor="cad.maker")
drawdown(S, OLD["ref"], OLD["fref"], 4_000_000, "OLD drawdown")
CP = call("GET", f"{OR}/applications/{OLD['ref']}")[1]
NEW = new_app(CP)
NEW2 = new_app(CP)
OTHER = build_deal(S, "RLX", amount=10_000_000, draw=0, release=False)

print("\n== 1. Link gates and refusals")
st, b = link(NEW, OLD, actor=None)
S.check("no X-Actor -> 400", st == 400, (st, b))
st, b = link(NEW, OLD, reason=" ")
S.check("no reason -> 400", st == 400, (st, b))
st, b = link(NEW, OLD, actor="cad.maker")
S.check("a person without restructure-link -> 403", st == 403, (st, b))
st, b = link(NEW, OLD, actor="system.decision-service")
S.check("a SERVICE principal -> 403", st == 403 and "SERVICE" in msg(b), (st, b))
st, b = link(NEW, OLD, new_fac="FAC-NOPE")
S.check("an unknown restructuring facility -> 404", st == 404, (st, b))
st, b = link(NEW, OLD, old_fac="FAC-NOPE")
S.check("an unknown facility taken out -> 404", st == 404, (st, b))
st, b = link(OLD, OLD)
S.check("the deal's own facility -> 409 RESTRUCTURE_SELF", st == 409 and "RESTRUCTURE_SELF" in msg(b), (st, b))
st, b = link(OTHER, OLD)
S.check("another counterparty's deal -> 409 RESTRUCTURE_COUNTERPARTY_MISMATCH", st == 409
        and "RESTRUCTURE_COUNTERPARTY_MISMATCH" in msg(b), (st, b))
st, b = link(NEW, NEW2)
S.check("a facility of an undecided deal -> 409 RESTRUCTURE_SOURCE_NOT_SANCTIONED", st == 409
        and "RESTRUCTURE_SOURCE_NOT_SANCTIONED" in msg(b), (st, b))
price(NEW2)
S.must(*call("POST", f"/risk/api/risk/{NEW2['ref']}/rating/confirm", actor="credit.officer"), "NEW2: confirm rating")
S.must(*call("POST", f"/decision/api/decisions/{NEW2['ref']}/route", actor="credit.ops"), "NEW2: route")
S.check("NEW2 is past PRICING (routed)", status_of(NEW2) == "PENDING_APPROVAL", status_of(NEW2))
st, b = link(NEW2, OLD)
S.check("a restructuring deal past PRICING -> 409 STRUCTURE_LOCKED", st == 409 and "STRUCTURE_LOCKED" in msg(b), (st, b))
S.check("nothing was written by any refusal", links_of(OLD) == [] and links_of(NEW) == [] and links_of(NEW2) == [],
        (links_of(OLD), links_of(NEW)))
st, b = call("GET", f"{OR}/restructure-links/closing?applicationReference={OLD['ref']}&facilityRef={OLD['fref']}")
S.check("the closing lookup is 404 while no link exists", st == 404, (st, b))

print("\n== 2. The link")
# A link transfers nothing: both deals' figures of record (rating / capital / pricing, facilities, exposure + ECL,
# every limit line) are compared before the first link and after the withdraw and the concurrent re-link.
old_a, new_a = snapshot(OLD["ref"], None), snapshot(NEW["ref"], None, booked=False)
lk = S.must(*link(NEW, OLD), "link NEW -> OLD")
S.check("ACTIVE, naming both facilities, by rm.user", lk["status"] == "ACTIVE" and lk["closesFacilityRef"] == OLD["fref"]
        and lk["facilityRef"] == NEW["fref"] and lk["createdBy"] == "rm.user"
        and lk["counterpartyRef"] == CP["counterpartyRef"], lk)
S.check("listed on both deals", [x["id"] for x in links_of(NEW)] == [lk["id"]]
        and [x["id"] for x in links_of(OLD)] == [lk["id"]])
st, b = call("GET", f"{OR}/restructure-links/closing?applicationReference={OLD['ref']}&facilityRef={OLD['fref']}")
S.check("the closing lookup returns it", st == 200 and b["id"] == lk["id"], (st, b))
st, b = link(NEW, OLD)
S.check("a second link of the same facility -> 409 RESTRUCTURE_ALREADY_LINKED", st == 409
        and "RESTRUCTURE_ALREADY_LINKED" in msg(b), (st, b))
st, b = call("POST", f"{OR}/restructure-links/{lk['id']}/withdraw", {}, actor="rm.user")
S.check("withdraw without a reason -> 400", st == 400, (st, b))
w = S.must(*call("POST", f"{OR}/restructure-links/{lk['id']}/withdraw", {"reason": "re-link"}, actor="rm.user"),
           "withdraw")
S.check("WITHDRAWN, by whom and why", w["status"] == "WITHDRAWN" and w["withdrawnBy"] == "rm.user"
        and w["withdrawReason"] == "re-link", w)
st, b = call("POST", f"{OR}/restructure-links/{lk['id']}/withdraw", {"reason": "again"}, actor="rm.user")
S.check("withdrawing it again -> 409", st == 409, (st, b))
# Integration review a-r2-5: the take-out side's path spelling (padded with spaces) is never stored; the link carries the
# deal's and the facility's own references, so the take-out deal lists it and a facility removal keys the same lock.
st, pl = call("POST", f"{OR}/applications/%20{NEW['ref']}%20/facilities/%20{NEW['fref']}%20/restructure-links",
              {"closesApplicationReference": OLD["ref"], "closesFacilityRef": OLD["fref"], "reason": "padded path"},
              actor="rm.user")
S.check("a padded path stores the deal's and the facility's own references", st == 200
        and pl.get("applicationReference") == NEW["ref"] and pl.get("facilityRef") == NEW["fref"], (st, pl))
S.check("... and the take-out deal lists it", st == 200 and pl.get("id") in [x["id"] for x in links_of(NEW)],
        links_of(NEW))
if st == 200:
    S.must(*call("POST", f"{OR}/restructure-links/{pl['id']}/withdraw", {"reason": "padded path case"},
                 actor="rm.user"), "withdraw the padded-path link")
results = []
barrier = threading.Barrier(2)


def racer():
    barrier.wait()
    results.append(link(NEW, OLD, reason="concurrent")[0])


threads = [threading.Thread(target=racer) for _ in range(2)]
for t in threads:
    t.start()
for t in threads:
    t.join()
S.check("two concurrent links: exactly one 200, the other 409", sorted(results) == [200, 409], results)
active = [x for x in links_of(OLD) if x["status"] == "ACTIVE"]
S.check("... and exactly one ACTIVE link", len(active) == 1, active)
lk = active[0]
S.check("linking, withdrawing and re-linking moved no figure of record on either deal",
        snapshot(OLD["ref"], None) == old_a and snapshot(NEW["ref"], None, booked=False) == new_a)

print("\n== 3. Closure")
st, b = close(OLD, "REPAID")
S.check("REPAID while drawn and linked -> 409 naming RESTRUCTURE_LINKED", st == 409 and "RESTRUCTURE_LINKED" in msg(b),
        (st, b))
repay(S, OLD["ref"], OLD["fref"], 4_000_000, label="the take-out repayment")
st, b = close(OLD, "REPAID")
S.check("REPAID once repaid -> 409 RESTRUCTURE_LINKED (it closes only as RESTRUCTURED)", st == 409
        and msg(b).startswith("RESTRUCTURE_LINKED"), (st, b))

# SETTLED on the linked facility, with a settlement amendment APPROVED: refused by the link itself, not by the missing
# amendment. OLD is repaid in full above, so the settlement is set up on its own drawn copy, OLDS.
OLDS = build_deal(S, "RLS", amount=10_000_000, draw=0, release=False)
decide(OLDS, "APPROVE")
call("POST", f"/decision/api/cps/{OLDS['ref']}/seed", actor="credit.ops")
for c in call("GET", f"/decision/api/cps/{OLDS['ref']}")[1] or []:
    if c["mandatory"] and c["status"] == "OPEN":
        call("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + c["code"]}, actor="cad.maker")
drawdown(S, OLDS["ref"], OLDS["fref"], 4_000_000, "OLDS drawdown")
CPS_ = call("GET", f"{OR}/applications/{OLDS['ref']}")[1]
NEWS = new_app(CPS_)
st, v = call("POST", f"{SV}/{OLDS['ref']}/facilities/{OLDS['fref']}/schedules",
             {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": add_months(utc_today(), 1).isoformat(),
              "tenorMonths": 24}, actor="loan.ops")
v = S.must(st, v, "OLDS schedule propose")
S.must(*call("POST", f"{SV}/schedules/{v['id']}/confirm", actor="loan.checker"), "OLDS schedule confirm")
ORIGINAL = policy()
on = copy.deepcopy(ORIGINAL["payload"])
on["settlement"]["enabled"] = True
set_policy(S, on, "enable SETTLEMENT for the linked-settlement check")
try:
    sq = S.must(*call("POST", f"{SV}/{OLDS['ref']}/facilities/{OLDS['fref']}/settlement-quotes",
                      {"settlementDate": (utc_today() + timedelta(days=2)).isoformat()}, actor="loan.ops"), "OLDS quote")
    S.check("precondition: the quote accrues interest to waive", float(sq["accruedInterest"]) > 0, sq)
    sa = S.must(*call("POST", f"{SV}/{OLDS['ref']}/facilities/{OLDS['fref']}/amendments",
                      {"type": "SETTLEMENT", "reasonCode": "AR_SETTLEMENT", "reason": "settlement before the take-out",
                       "terms": {"quoteId": sq["id"], "waive": {"ACCRUED_INTEREST": float(sq["accruedInterest"])}}},
                      actor="rm.user"), "OLDS settlement propose")
    approver = "credit.officer" if sa["requiredAuthority"] in ("RM_HEAD", "CREDIT_OFFICER") else "cro"
    sa = S.must(*call("POST", f"/decision/api/amendments/{sa['id']}/approve", {}, actor=approver), "OLDS settlement approve")
    S.check("precondition: the settlement amendment is APPROVED", sa["status"] == "APPROVED", sa.get("status"))
    S.must(*link(NEWS, OLDS), "link NEWS -> OLDS")
    st, b = call("POST", f"{SV}/{OLDS['ref']}/facilities/{OLDS['fref']}/closure",
                 {"reason": "SETTLED", "settlementAmendmentId": sa["id"]}, actor="loan.ops")
    S.check("SETTLED on a linked facility, settlement APPROVED -> 409 RESTRUCTURE_LINKED", st == 409
            and "RESTRUCTURE_LINKED" in msg(b), (st, b))
    S.check("... and no closure was written", call("GET", f"{SV}/{OLDS['ref']}/closures")[1] == [])
finally:
    set_policy(S, ORIGINAL["payload"], "restore the servicing policy")
st, b = close(OLD, "RESTRUCTURED")
S.check("RESTRUCTURED while the new deal is undecided -> 409 RESTRUCTURE_NOT_DECIDED", st == 409
        and "RESTRUCTURE_NOT_DECIDED" in msg(b) and NEW["ref"] in msg(b), (st, b))
st, r = call("GET", f"{SV}/{OLD['ref']}/facilities/{OLD['fref']}/closure-readiness")
S.check("readiness: it closes as RESTRUCTURED, blocked only on the new deal's decision", st == 200
        and r["closesAs"] == "RESTRUCTURED" and r["blockers"] == ["RESTRUCTURE_NOT_DECIDED"]
        and r["restructureLink"]["id"] == lk["id"], (st, r.get("closesAs"), r.get("blockers")))
price(NEW)
decide(NEW, "APPROVE")
st, b = call("POST", f"{OR}/restructure-links/{lk['id']}/withdraw", {"reason": "too late"}, actor="rm.user")
S.check("once the new deal is decided the link cannot be withdrawn (409 STRUCTURE_LOCKED)", st == 409
        and "STRUCTURE_LOCKED" in msg(b), (st, b))
fac_before = next(f for f in call("GET", f"{OR}/applications/{OLD['ref']}/facilities")[1] if f["reference"] == OLD["fref"])
old_b, new_b = json.loads(snapshot(OLD["ref"], None)), snapshot(NEW["ref"], None, booked=False)
tree_b = limit_nodes(OLD["ref"])
c = S.must(*close(OLD, "RESTRUCTURED"), "request RESTRUCTURED closure")
S.check("REQUESTED, citing the link and the restructuring deal", c["status"] == "REQUESTED"
        and c["reason"] == "RESTRUCTURED" and c["restructureLinkId"] == lk["id"]
        and c["restructuringApplicationReference"] == NEW["ref"], c)
ok = S.must(*call("POST", f"{SV}/closures/{c['id']}/approve", {"reason": "take-out complete"}, actor="credit.head"),
            "approve RESTRUCTURED closure")
S.check("APPROVED, RESTRUCTURED", ok["status"] == "APPROVED" and ok["reason"] == "RESTRUCTURED", ok)
node = call("GET", f"/limits/api/limits/by-facility?applicationRef={OLD['ref']}&facilityRef={OLD['fref']}")[1]
S.check("the old facility's limit line is CLOSED", node.get("status") == "CLOSED", node.get("status"))
fac_after = next(f for f in call("GET", f"{OR}/applications/{OLD['ref']}/facilities")[1] if f["reference"] == OLD["fref"])
S.check("origination's facility of record is unchanged (nothing transferred)", fac_after == fac_before)
S.check("the restructuring deal's figures of record are byte-identical (nothing transferred onto NEW)",
        snapshot(NEW["ref"], None, booked=False) == new_b)
old_c = json.loads(snapshot(OLD["ref"], None))
S.check("the old deal's rating, facilities, exposure and ECL are unchanged by the closure",
        all(old_c[k] == old_b[k] for k in ("risk", "facilities", "exposure", "ecl")),
        [k for k in ("risk", "facilities", "exposure", "ecl") if old_c[k] != old_b[k]])
problems = cancel_deltas(tree_b, limit_nodes(OLD["ref"]), node.get("reference"))
S.check("... and on its limit tree exactly the closed line (CLOSED) and its ancestors (less its sanctioned / base"
        " amount, every other field equal) moved", problems == [], problems)
st, notes = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={OLD['ref']}")
S.check("a RESTRUCTURED closure records no LIFECYCLE_SETTLED notice",
        not [n for n in notes or [] if n.get("eventType") == "LIFECYCLE_SETTLED"], notes)
fac = next(f for f in call("GET", f"{SV}/{OLD['ref']}")[1]["facilities"] if f["facilityRef"] == OLD["fref"])
S.check("servicing status reads CLOSED · RESTRUCTURED", fac["servicingStatus"] == "CLOSED"
        and fac["closureReason"] == "RESTRUCTURED", fac)

print("\n== 4. A declined restructure")
OLD2 = new_app(CP)
price(OLD2)
decide(OLD2, "APPROVE")
NEW3 = new_app(CP)
S.must(*link(NEW3, OLD2), "link NEW3 -> OLD2")
price(NEW3)
decide(NEW3, "DECLINE")
st, b = close(OLD2, "RESTRUCTURED")
S.check("the facility a declined restructure named stays refused (RESTRUCTURE_NOT_DECIDED, DECLINED)", st == 409
        and "RESTRUCTURE_NOT_DECIDED" in msg(b) and "DECLINED" in msg(b), (st, b))
st, b = close(OLD2, "REPAID")
S.check("... and cannot close as REPAID either while the link stands (409 RESTRUCTURE_LINKED)", st == 409
        and "RESTRUCTURE_LINKED" in msg(b), (st, b))

print("\n== 5. A linked take-out facility cannot be removed")
OLD5 = new_app(CP)
price(OLD5)
decide(OLD5, "APPROVE")
NEW5 = new_app(CP)
f2 = S.must(*call("POST", f"{OR}/applications/{NEW5['ref']}/facilities", {
    "facilityType": "TERM_LOAN", "amount": 5_000_000, "currency": "INR", "tenorMonths": 36,
    "purpose": "take-out tranche"}, actor="rm.user"), "NEW5: a second facility")
lk5 = S.must(*link(NEW5, OLD5, new_fac=f2["reference"]), "link NEW5/F2 -> OLD5")
st, b = call("DELETE", f"{OR}/applications/facilities/{f2['id']}", actor="rm.user")
S.check("removing the take-out facility an ACTIVE link names -> 409 RESTRUCTURE_LINKED_FACILITY naming the link",
        st == 409 and "RESTRUCTURE_LINKED_FACILITY" in msg(b) and f"#{lk5['id']}" in msg(b), (st, b))
facs5 = call("GET", f"{OR}/applications/{NEW5['ref']}/facilities")[1] or []
S.check("... the facility and the link are kept", any(x["reference"] == f2["reference"] for x in facs5)
        and [x["status"] for x in links_of(NEW5)] == ["ACTIVE"], (facs5, links_of(NEW5)))
S.must(*call("POST", f"{OR}/restructure-links/{lk5['id']}/withdraw", {"reason": "not taken out after all"},
             actor="rm.user"), "withdraw NEW5's link")
st, b = call("DELETE", f"{OR}/applications/facilities/{f2['id']}", actor="rm.user")
S.check("once the link is withdrawn the facility is removed", st in (200, 204)
        and not any(x["reference"] == f2["reference"] for x in call("GET", f"{OR}/applications/{NEW5['ref']}/facilities")[1]
                    or []), (st, b))

S.finish()
