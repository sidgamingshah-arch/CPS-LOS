#!/usr/bin/env python3
"""
Theme Q A2 (BDB week 4, lane a): facility closure for reason REPAID — e2e through the gateway.

  1. The readiness read lists every check with its value and source; the request's gates (X-Actor 400, a reason 400,
     a reason not built 400, no role 403, a SERVICE principal 403).
  2. Every blocker open at once is refused in ONE sentence naming each value: FACILITY_OUTSTANDING,
     REPAYMENT_PENDING, DRAWDOWN_IN_FLIGHT, LIMIT_UTILISED, CAD_ITEMS_OPEN, MER_ITEMS_OPEN, AMENDMENT_PENDING,
     COLLECTIONS_OPEN.
     Each is cleared in turn and leaves the blockers; a recurring MER renewal is listed, never blocking.
  3. Repay in full, then request (loan.ops): REQUESTED, interestReceivable NOT_STATED. While REQUESTED: a second
     closure, a repayment record, a drawdown request, an amendment propose and a schedule proposal are 409
     FACILITY_CLOSURE_PENDING.
  4. Approve: the requester role cannot approve (403); a SERVICE principal by name, a DECLARED SERVICE and an AI
     principal are 403 naming their kind; the same person holding both roles cannot (403 SoD); a
     different person approves -> APPROVED with the limit cancellation, the limit line CLOSED (source
     FACILITY_CLOSURE), the checks kept.
  5. After APPROVED: amend / draw / repay / schedule proposal / core-banking ingest are 409 FACILITY_CLOSED (the ingest writes no row
     and no guard record), a second closure 409; reject needs a reason and a different person.
  A3: SETTLED needs an approved settlement amendment (409 SETTLEMENT_NOT_APPROVED; the full SETTLED path is in
     e2e_servicing_amendments); an approved REPAID closure records exactly one LIFECYCLE_SETTLED notice (dedupe
     closure:<id>, no amount in its vars); a rejected one records none.
  6. Concurrency: a closure request racing an amendment propose (and a repayment record): exactly one wins. Approve
     racing reject on ONE closure, over several fresh deals, released together at a barrier: one decides, the other is
     409, and the state agrees (APPROVED <=> the line CLOSED under a FACILITY_CLOSURE cancellation keyed by the
     closure; REJECTED <=> the line open and no such cancellation). An approval whose limit cancellation committed but
     whose APPROVED did not (the door called directly) cannot be rejected (409 CLOSURE_LIMIT_ALREADY_CANCELLED); with a
     blocker raised since, the reject names it and the approval's blocker refusal names the cancellation; once it is
     cleared the approval re-run completes it on the same cancellation.
  6d. A private decision-service reaches limit-service through a proxy that answers the closure door 503: the approval
     is 502 and marks the closure in doubt; a reject inside the window is 409 CLOSURE_LIMIT_IN_DOUBT. When the request
     reaches limit-service later, the reject after the window is 409 CLOSURE_LIMIT_ALREADY_CANCELLED and the approval
     re-run completes on that cancellation; when it never does, the reject after the window commits and the line stays
     open (integration review a-r2-3).
  Throughout: the figures of record outside the closed limit line are byte-identical (the deal's exposure is booked
  and its ECL computed, so both are read and compared), origination's facility amount untouched; on the limit tree
  the approval moves exactly the closed line (CLOSED) and its ancestors (less the line's sanctioned / base amount).
"""
import json
import os
import shutil
import signal
import random
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from _servicing_fixture import (Suite, add_months, build_deal, call, cancel_deltas, drawdown, limit_nodes, msg, repay,
                                snapshot, utc_today)

S = Suite("e2e_facility_closure")
SV = "/decision/api/servicing"


def readiness(ref, fref):
    st, r = call("GET", f"{SV}/{ref}/facilities/{fref}/closure-readiness")
    return S.must(st, r, "readiness")


def blockers(ref, fref):
    return set(readiness(ref, fref)["blockers"])


def close(ref, fref, actor="loan.ops", reason="REPAID", note=None):
    return call("POST", f"{SV}/{ref}/facilities/{fref}/closure", {"reason": reason, "note": note}, actor=actor)


print("== 0. A released, drawn deal of its own (100M drawn)")
X = build_deal(S, "FCX", draw=100_000_000)
ref, fref, cif = X["ref"], X["fref"], X["cif"]

print("\n== 1. Readiness and the request's gates")
r = readiness(ref, fref)
codes = [c["code"] for c in r["checks"]]
S.check("readiness lists every check", all(c in codes for c in (
    "FACILITY_OUTSTANDING", "REPAYMENT_PENDING", "DRAWDOWN_IN_FLIGHT", "LIMIT_UTILISED", "CAD_ITEMS_OPEN",
    "MER_ITEMS_OPEN", "AMENDMENT_PENDING", "COLLECTIONS_OPEN")), codes)
S.check("each check states its value and source", all(c.get("source") and c.get("value") is not None
                                                     for c in r["checks"]), r["checks"])
S.check("interest receivable is NOT_STATED, never 0", r["interestReceivable"] == "NOT_STATED", r)
out = next(c for c in r["checks"] if c["code"] == "FACILITY_OUTSTANDING")
S.check("FACILITY_OUTSTANDING blocks with 100M", out["blocking"] and "100000000" in str(out["value"]), out)
st, b = close(ref, fref, actor=None)
S.check("no X-Actor -> 400", st == 400, (st, b))
st, b = call("POST", f"{SV}/{ref}/facilities/{fref}/closure", {}, actor="loan.ops")
S.check("no reason -> 400", st == 400, (st, b))
st, b = close(ref, fref, reason="MERGED")
S.check("an unknown reason (MERGED) -> 400 CLOSURE_REASON_NOT_BUILT",
        st == 400 and "CLOSURE_REASON_NOT_BUILT" in msg(b), (st, b))
st, b = close(ref, fref, reason="RESTRUCTURED")
S.check("RESTRUCTURED with no restructure link -> 409 RESTRUCTURE_LINK_REQUIRED",
        st == 409 and "RESTRUCTURE_LINK_REQUIRED" in msg(b), (st, b))
st, b = close(ref, fref, reason="SETTLED")
S.check("SETTLED without an approved settlement amendment -> 409 SETTLEMENT_NOT_APPROVED",
        st == 409 and "SETTLEMENT_NOT_APPROVED" in msg(b), (st, b))
st, b = close(ref, fref, actor="rm.user")
S.check("an RM (no facility-closure-request role) -> 403", st == 403, (st, b))
st, b = close(ref, fref, actor="system.engine")
S.check("a system principal -> 403 naming its kind", st == 403 and "principal" in msg(b), (st, b))
S.check("readiness writes nothing; nothing was requested",
        call("GET", f"{SV}/{ref}/closures")[1] == [], call("GET", f"{SV}/{ref}/closures"))

print("\n== 2. Every blocker at once, refused in one sentence naming each value")
st, rp = call("POST", f"/decision/api/repayments/{ref}/record", {"facilityRef": fref, "amount": 1_000_000,
              "principalComponent": 1_000_000, "interestComponent": 0, "narrative": "pending"}, actor="loan.ops")
rp = S.must(st, rp, "record a pending repayment")
st, dd = call("POST", f"/decision/api/disbursement/{ref}/request", {"facilityRef": fref, "amount": 10_000_000,
              "currency": "INR", "purpose": "in flight"}, actor="credit.ops")
dd = S.must(st, dd, "a drawdown in flight")
st, mer = call("POST", "/decision/api/mer/raise", {"applicationRef": ref, "counterpartyName": "Servicing FCX",
               "itemType": "DEFERRED_DOCUMENT", "category": "DOCUMENT", "description": "Board resolution pending",
               "criticality": "HIGH", "dueDate": "2031-01-01", "recurring": False, "owner": "rm.alpha"},
               actor="cad.officer")
mer = S.must(st, mer, "an open MER document")
st, ren = call("POST", "/decision/api/mer/raise", {"applicationRef": ref, "counterpartyName": "Servicing FCX",
               "itemType": "INSURANCE", "category": "RENEWAL", "description": "Insurance renewal",
               "criticality": "LOW", "dueDate": "2031-01-01", "recurring": True, "renewalFrequency": "ANNUAL",
               "owner": "rm.alpha"}, actor="cad.officer")
S.must(st, ren, "a recurring MER renewal")
st, amd = call("POST", f"/decision/api/amendments/{ref}/propose", {"facilityRef": fref, "newTenorMonths": 72,
               "reason": "tenor extension"}, actor="rm.user")
amd = S.must(st, amd, "a pending amendment")
st, cc = call("POST", f"/decision/api/collections/{ref}/open", {"facilityRef": fref, "daysPastDue": 5,
              "overdueAmount": 1_000_000}, actor="collections.ops")
cc = S.must(st, cc, "an open collections case")
st, cad = call("POST", "/decision/api/cad/cases", {"applicationRef": ref, "counterpartyName": "Servicing FCX",
              "cpType": "NEW"}, actor="cad.officer")
cad = S.must(st, cad, "a CAD case with its checklist")
cad_items = [i for i in cad.get("items") or [] if i.get("status") == "PENDING"]
S.check("the CAD case holds PENDING checklist items", len(cad_items) >= 1, cad.get("items"))
want = {"FACILITY_OUTSTANDING", "REPAYMENT_PENDING", "DRAWDOWN_IN_FLIGHT", "LIMIT_UTILISED", "CAD_ITEMS_OPEN",
        "MER_ITEMS_OPEN", "AMENDMENT_PENDING", "COLLECTIONS_OPEN"}
S.check("readiness names all eight blockers", blockers(ref, fref) == want, blockers(ref, fref))
st, b = close(ref, fref)
m = msg(b)
S.check("the request is 409 naming every blocker in one sentence", st == 409 and all(c in m for c in want), (st, m))
S.check("... with each value: the repayment, the drawdown, the MER item, the amendment, the case",
        f"repayment #{rp['id']}" in m and f"drawdown #{dd['drawdownNo']}" in m and f"#{mer['id']}" in m
        and f"#{amd['id']}" in m and f"case #{cc['id']}" in m, m)
S.check("... and the CAD item by its code", cad_items[0]["code"] in m if cad_items else False, m)
renew = next((c for c in readiness(ref, fref)["checks"] if c["code"] == "MER_RENEWALS_LISTED"), None)
S.check("the recurring renewal is listed, not blocking", renew is not None and not renew["blocking"], renew)

S.must(*call("POST", f"/decision/api/repayments/{rp['id']}/reject", {"reason": "duplicate"}, actor="loan.checker"),
       "reject the pending repayment")
S.check("rejecting the repayment clears REPAYMENT_PENDING", "REPAYMENT_PENDING" not in blockers(ref, fref))
S.must(*call("POST", f"/decision/api/disbursement/{dd['id']}/cancel", {"reason": "not needed"}, actor="credit.ops"),
       "cancel the drawdown")
S.check("cancelling the drawdown clears DRAWDOWN_IN_FLIGHT", "DRAWDOWN_IN_FLIGHT" not in blockers(ref, fref))
S.must(*call("POST", f"/decision/api/mer/{mer['id']}/waive", {"reason": "original sighted"}, actor="credit.ops"),
       "waive the MER item")
S.check("waiving the MER item clears MER_ITEMS_OPEN", "MER_ITEMS_OPEN" not in blockers(ref, fref))
S.must(*call("POST", f"/decision/api/amendments/{amd['id']}/reject", {"reason": "not now"}, actor="credit.officer"),
       "reject the amendment")
S.check("rejecting the amendment clears AMENDMENT_PENDING", "AMENDMENT_PENDING" not in blockers(ref, fref))
call("POST", f"/decision/api/collections/{cc['id']}/dpd", {"daysPastDue": 0, "overdueAmount": 0, "note": "paid"},
     actor="collections.ops")
S.must(*call("POST", f"/decision/api/collections/{cc['id']}/cure", {"note": "cured"}, actor="collections.ops"),
       "cure the case")
S.check("curing the case clears COLLECTIONS_OPEN", "COLLECTIONS_OPEN" not in blockers(ref, fref))
for it in cad.get("items") or []:
    if it.get("status") == "PENDING":
        S.must(*call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-FCX"},
                     actor="cad.officer"), f"comply CAD item {it.get('code')}")
S.check("complying every CAD item clears CAD_ITEMS_OPEN", "CAD_ITEMS_OPEN" not in blockers(ref, fref))
S.check("the outstanding still blocks", blockers(ref, fref) == {"FACILITY_OUTSTANDING", "LIMIT_UTILISED"},
        blockers(ref, fref))

print("\n== 3. Repay in full, request, and the PENDING guards")
repay(S, ref, fref, 100_000_000, label="repay in full")
outside_before = snapshot(ref, cif, keep_nodes=set())
r = readiness(ref, fref)
S.check("after the full repayment the facility is ready (no blocker)", r["ready"] and r["blockers"] == [], r["blockers"])
st, c = close(ref, fref, note="repaid in full")
c = S.must(st, c, "request closure")
S.check("REQUESTED as FCL-<id>, interestReceivable NOT_STATED", c["status"] == "REQUESTED"
        and c["closureRef"] == f"FCL-{c['id']}" and c["interestReceivable"] == "NOT_STATED", c)
S.check("the request keeps the checks it read", bool((c.get("checks") or {}).get("atRequest")), c.get("checks"))
st, status = call("GET", f"{SV}/{ref}")
fac = next(f for f in status["facilities"] if f["facilityRef"] == fref)
S.check("servicing status reads CLOSURE_REQUESTED", fac["servicingStatus"] == "CLOSURE_REQUESTED"
        and fac["closureRef"] == c["closureRef"], fac)
st, b = close(ref, fref, actor="credit.ops")
S.check("a second closure while REQUESTED -> 409 FACILITY_CLOSURE_PENDING", st == 409
        and "FACILITY_CLOSURE_PENDING" in msg(b), (st, b))
st, b = call("POST", f"/decision/api/repayments/{ref}/record", {"facilityRef": fref, "amount": 1000,
             "principalComponent": 0, "interestComponent": 1000}, actor="loan.ops")
S.check("a repayment record -> 409 FACILITY_CLOSURE_PENDING", st == 409 and "FACILITY_CLOSURE_PENDING" in msg(b), (st, b))
st, b = call("POST", f"/decision/api/disbursement/{ref}/request", {"facilityRef": fref, "amount": 1_000_000,
             "currency": "INR", "purpose": "x"}, actor="credit.ops")
S.check("a drawdown request -> 409 FACILITY_CLOSURE_PENDING", st == 409 and "FACILITY_CLOSURE_PENDING" in msg(b), (st, b))
st, b = call("POST", f"/decision/api/amendments/{ref}/propose", {"facilityRef": fref, "newTenorMonths": 72,
             "reason": "x"}, actor="rm.user")
S.check("an amendment propose -> 409 FACILITY_CLOSURE_PENDING", st == 409 and "FACILITY_CLOSURE_PENDING" in msg(b), (st, b))
first_due = add_months(utc_today(), 1).isoformat()     # the server's (UTC) day
schedules_before = call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1]
st, b = call("POST", f"{SV}/{ref}/facilities/{fref}/schedules", {"method": "EMI", "frequency": "MONTHLY",
             "firstDueDate": first_due}, actor="loan.ops")
S.check("a schedule proposal -> 409 FACILITY_CLOSURE_PENDING", st == 409 and "FACILITY_CLOSURE_PENDING" in msg(b), (st, b))

print("\n== 4. Approve")
st, b = call("POST", f"{SV}/closures/{c['id']}/approve", {}, actor=None)
S.check("approve without X-Actor -> 400", st == 400, (st, b))
st, b = call("POST", f"{SV}/closures/{c['id']}/approve", {}, actor="loan.ops")
S.check("the requester (no approve role) -> 403", st == 403, (st, b))
st, b = call("POST", f"{SV}/closures/{c['id']}/approve", {}, actor="system.decision-service")
S.check("a SERVICE principal by name -> 403 naming its kind", st == 403 and "SERVICE" in msg(b), (st, b))
for key, payload, kind in (
        ("closure.svc." + uuid.uuid4().hex[:6], {"displayName": "Declared service", "principalKind": "SERVICE",
                                                 "roles": ["CREDIT_HEAD"]}, "SERVICE"),
        ("closure.ai." + uuid.uuid4().hex[:6], {"displayName": "An AI agent", "roles": ["AI_AGENT", "CREDIT_HEAD"]},
         "AI_AGENT")):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": key, "payload": payload}, actor="config.admin")
    if st == 200:
        call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    for _ in range(25):          # decision-service caches the directory; the identity arrives within its refresh
        st, b = call("POST", f"{SV}/closures/{c['id']}/approve", {}, actor=key)
        if st == 403 and kind in msg(b):
            break
        time.sleep(3)
    S.check(f"a declared {kind} principal holding the approve role -> 403 naming its kind",
            st == 403 and kind in msg(b), (st, b))
    st, b = call("POST", f"{SV}/closures/{c['id']}/reject", {"reason": "x"}, actor=key)
    S.check(f"... and its reject -> 403 naming its kind", st == 403 and kind in msg(b), (st, b))
S.check("the closure is still REQUESTED after every refusal",
        call("GET", f"{SV}/closures/{c['id']}")[1]["status"] == "REQUESTED")
tree_before = limit_nodes(ref)
st, ok = call("POST", f"{SV}/closures/{c['id']}/approve", {"reason": "verified with the LMS"}, actor="credit.head")
ok = S.must(st, ok, "approve closure")
problems = cancel_deltas(tree_before, limit_nodes(ref), next(
    (n["reference"] for n in tree_before if n.get("facilityRef") == fref), None))
S.check("on the limit tree exactly the closed line (CLOSED) and its ancestors (less its sanctioned / base amount) moved",
        problems == [], problems)
S.check("APPROVED by the approver with its limit cancellation", ok["status"] == "APPROVED"
        and ok["decidedBy"] == "credit.head" and (ok["limitCancellationRef"] or "").startswith("LCN-"), ok)
S.check("the checks at approval are kept", bool((ok.get("checks") or {}).get("atApproval")), ok.get("checks"))
st, n = call("GET", f"/limits/api/limits/by-facility?applicationRef={ref}&facilityRef={fref}")
S.check("the limit line is CLOSED under the cancellation", n["status"] == "CLOSED"
        and n["closureRef"] == ok["limitCancellationRef"] and n["closedBy"] == "credit.head", n)
st, lcn = call("GET", f"/limits/api/limits/cancellations?applicationRef={ref}")
S.check("the cancellation is source FACILITY_CLOSURE, keyed by the closure, naming both persons",
        len(lcn) == 1 and lcn[0]["source"] == "FACILITY_CLOSURE" and lcn[0]["sourceRef"] == c["closureRef"]
        and lcn[0]["requestedBy"] == "loan.ops" and lcn[0]["decidedBy"] == "credit.head", lcn)
st, b = call("POST", f"{SV}/closures/{c['id']}/approve", {}, actor="credit.head")
S.check("a decided closure cannot be approved again -> 409", st == 409 and "FACILITY_CLOSURE_DECIDED" in msg(b), (st, b))
st, ev = call("GET", f"/decision/api/audit?subjectType=Facility&subjectId={ref}/{fref}")
S.check("FACILITY_CLOSURE_REQUESTED and FACILITY_CLOSED on the facility's trail, by people",
        {"FACILITY_CLOSURE_REQUESTED", "FACILITY_CLOSED"} <= {e["eventType"] for e in ev or []}
        and all(e["actorType"] == "HUMAN" for e in ev or []), [(e["eventType"], e["actorType"]) for e in ev or []])

notes = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={ref}")[1] or []
settled = [n for n in notes if n.get("eventType") == "LIFECYCLE_SETTLED"]
S.check("A3: the REPAID closure records exactly one LIFECYCLE_SETTLED notice, keyed by the closure",
        len(settled) == 1 and settled[0]["dedupeKey"] == f"closure:{c['id']}", settled)
nv = settled[0]["vars"] if settled else {}
S.check("... 'repaid in full and closed on <date>', with no amount or currency in its vars",
        str(nv.get("settlementText", "")).startswith("repaid in full and closed on")
        and not ({"amount", "currency"} & set(nv)) and nv.get("closureRef") == c["closureRef"], nv)

print("\n== 5. After APPROVED: FACILITY_CLOSED")
st, b = call("POST", f"/decision/api/amendments/{ref}/propose", {"facilityRef": fref, "newTenorMonths": 72,
             "reason": "x"}, actor="rm.user")
S.check("amend -> 409 FACILITY_CLOSED", st == 409 and "FACILITY_CLOSED" in msg(b), (st, b))
st, b = call("POST", f"/decision/api/disbursement/{ref}/request", {"facilityRef": fref, "amount": 1_000_000,
             "currency": "INR", "purpose": "x"}, actor="credit.ops")
S.check("draw -> 409 FACILITY_CLOSED", st == 409 and "FACILITY_CLOSED" in msg(b), (st, b))
st, b = call("POST", f"/decision/api/repayments/{ref}/record", {"facilityRef": fref, "amount": 1000,
             "principalComponent": 0, "interestComponent": 1000}, actor="loan.ops")
S.check("repay -> 409 FACILITY_CLOSED", st == 409 and "FACILITY_CLOSED" in msg(b), (st, b))
st, b = call("POST", f"{SV}/{ref}/facilities/{fref}/schedules", {"method": "EMI", "frequency": "MONTHLY",
             "firstDueDate": first_due}, actor="loan.ops")
S.check("a schedule proposal -> 409 FACILITY_CLOSED", st == 409 and "FACILITY_CLOSED" in msg(b), (st, b))
S.check("... and no schedule version was written while closing or closed",
        call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1] == schedules_before)
reps_before = call("GET", f"/decision/api/repayments/{ref}")[1]
key = f"LMS-{ref}-CLOSED-{uuid.uuid4().hex[:6]}"
env = {"vendor": "FlexLMS", "idempotencyKey": key, "payloadVersion": "v1",
       "payload": {"facilityRef": fref, "amount": 5000, "principalComponent": 0, "interestComponent": 5000,
                   "currency": "INR", "valueDate": "2026-12-01", "externalRef": "LMS-CLOSED"}}
st, b = call("POST", f"/decision/api/repayments/{ref}/ingest", env, actor="core-banking")
S.check("a core-banking ingest -> 409 FACILITY_CLOSED", st == 409 and "FACILITY_CLOSED" in msg(b), (st, b))
S.check("the refused ingest wrote no repayment row", call("GET", f"/decision/api/repayments/{ref}")[1] == reps_before)
st, b = call("POST", f"/decision/api/repayments/{ref}/ingest", env, actor="core-banking")
S.check("... and no guard record (a re-delivery is refused again, not answered as a duplicate)",
        st == 409 and "FACILITY_CLOSED" in msg(b), (st, b))
st, b = close(ref, fref, actor="credit.ops")
S.check("a second closure -> 409", st == 409, (st, b))
st, f2 = call("GET", f"/origination/api/applications/{ref}/facilities")
S.check("origination's facility amount is untouched", f2[0]["amount"] == 600_000_000, f2[0].get("amount"))
st, status = call("GET", f"{SV}/{ref}")
fac = next(f for f in status["facilities"] if f["facilityRef"] == fref)
S.check("servicing status reads CLOSED · REPAID", fac["servicingStatus"] == "CLOSED" and fac["closureReason"] == "REPAID", fac)

print("\n== 6. Reject, SoD and concurrency (three more undrawn deals)")
Y = build_deal(S, "FCY", draw=None)
st, cy = close(Y["ref"], Y["fref"], actor="cad.maker")
cy = S.must(st, cy, "request Y")
st, b = call("POST", f"{SV}/closures/{cy['id']}/reject", {"reason": ""}, actor="credit.head")
S.check("reject without a reason -> 400", st == 400, (st, b))
st, rj = call("POST", f"{SV}/closures/{cy['id']}/reject", {"reason": "the client keeps the line"}, actor="credit.head")
S.check("REJECTED by a different person", st == 200 and rj["status"] == "REJECTED", (st, rj))
S.check("the rejected closure leaves the line open", call("GET",
        f"/limits/api/limits/by-facility?applicationRef={Y['ref']}&facilityRef={Y['fref']}")[1]["status"] != "CLOSED")

DUAL = "closure.dual." + uuid.uuid4().hex[:6]
st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": DUAL, "payload": {
    "displayName": "Closure maker and checker", "roles": ["LOAN_OPS", "CREDIT_HEAD"]}}, actor="config.admin")
if st == 200:
    call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
cd = None
for _ in range(20):          # decision-service caches the directory; the new person arrives within its refresh
    st, cd = close(Y["ref"], Y["fref"], actor=DUAL)
    if st == 200:
        break
    time.sleep(3)
S.check("a person holding both roles can request", st == 200, (st, cd))
if st == 200:
    st, b = call("POST", f"{SV}/closures/{cd['id']}/approve", {}, actor=DUAL)
    S.check("... and cannot approve their own request (403 segregation of duties)",
            st == 403 and "Segregation" in msg(b), (st, b))
    st, b = call("POST", f"{SV}/closures/{cd['id']}/reject", {"reason": "self"}, actor=DUAL)
    S.check("... nor reject it (403)", st == 403, (st, b))
    S.must(*call("POST", f"{SV}/closures/{cd['id']}/approve", {}, actor="credit.head"), "approve Y")
    S.check("Y closes on a different person's approval (an undrawn facility is REPAID: nothing owed)",
            call("GET", f"{SV}/closures/{cd['id']}")[1]["status"] == "APPROVED")
    ny = [n for n in call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={Y['ref']}")[1] or []
          if n.get("eventType") == "LIFECYCLE_SETTLED"]
    S.check("A3: the rejected closure sent no notice; the approved one exactly one",
            len(ny) == 1 and ny[0]["dedupeKey"] == f"closure:{cd['id']}", ny)


def race(a, b):
    res = [None, None]

    def run(i, f):
        res[i] = f()
    ts = [threading.Thread(target=run, args=(0, a)), threading.Thread(target=run, args=(1, b))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return res


Z = build_deal(S, "FCZ", draw=None)
r1, r2 = race(lambda: close(Z["ref"], Z["fref"]),
              lambda: call("POST", f"/decision/api/amendments/{Z['ref']}/propose",
                           {"facilityRef": Z["fref"], "newTenorMonths": 72, "reason": "race"}, actor="rm.user"))
S.check("a closure request racing an amendment propose: exactly one wins",
        sorted([r1[0], r2[0]]) == [200, 409], (r1, r2))
loser = r1 if r1[0] == 409 else r2
S.check("... the loser names the winner (AMENDMENT_PENDING or FACILITY_CLOSURE_PENDING)",
        "AMENDMENT_PENDING" in msg(loser[1]) or "FACILITY_CLOSURE_PENDING" in msg(loser[1]), loser)

W = build_deal(S, "FCW", draw=20_000_000)
repay(S, W["ref"], W["fref"], 20_000_000, label="W in full")
r1, r2 = race(lambda: close(W["ref"], W["fref"]),
              lambda: call("POST", f"/decision/api/repayments/{W['ref']}/record", {"facilityRef": W["fref"],
                           "amount": 1000, "principalComponent": 0, "interestComponent": 1000}, actor="loan.ops"))
S.check("a closure request racing a repayment record: exactly one wins", sorted([r1[0], r2[0]]) == [200, 409], (r1, r2))
loser = r1 if r1[0] == 409 else r2
S.check("... the loser names the winner (REPAYMENT_PENDING or FACILITY_CLOSURE_PENDING)",
        "REPAYMENT_PENDING" in msg(loser[1]) or "FACILITY_CLOSURE_PENDING" in msg(loser[1]), loser)

print("\n== 6b. Approve racing reject on one closure (released together at a barrier)")


def line_state(deal):
    node = call("GET", f"/limits/api/limits/by-facility?applicationRef={deal['ref']}&facilityRef={deal['fref']}")[1]
    lcns = call("GET", f"/limits/api/limits/cancellations?applicationRef={deal['ref']}")[1] or []
    return node, lcns


for rnd in range(4):
    R = build_deal(S, f"FCR{rnd}", draw=None)
    cr = S.must(*close(R["ref"], R["fref"], actor="loan.ops"), f"round {rnd}: request")
    gate = threading.Barrier(2)

    def fire(path, body):
        gate.wait()
        return call("POST", f"{SV}/closures/{cr['id']}/{path}", body, actor="credit.head")
    ra, rr = race(lambda: fire("approve", {"reason": "race"}), lambda: fire("reject", {"reason": "race"}))
    S.check(f"round {rnd}: approve vs reject -> exactly one decides, the other is 409",
            sorted([ra[0], rr[0]]) == [200, 409], (ra[0], rr[0], msg(ra[1])[:160], msg(rr[1])[:160]))
    final = call("GET", f"{SV}/closures/{cr['id']}")[1]["status"]
    node, lcns = line_state(R)
    mine = [x for x in lcns if x.get("source") == "FACILITY_CLOSURE" and x.get("sourceRef") == cr["closureRef"]]
    if final == "APPROVED":
        S.check(f"round {rnd}: APPROVED <=> the line CLOSED under its FACILITY_CLOSURE cancellation",
                ra[0] == 200 and node.get("status") == "CLOSED" and len(mine) == 1
                and node.get("closureRef") == mine[0]["ref"], (final, node.get("status"), mine))
    else:
        S.check(f"round {rnd}: REJECTED <=> the line open and no FACILITY_CLOSURE cancellation for it",
                final == "REJECTED" and rr[0] == 200 and node.get("status") != "CLOSED" and mine == [],
                (final, node.get("status"), mine))

print("\n== 6c. The limit cancelled but APPROVED never stored: no reject, the approval completes")
K = build_deal(S, "FCK", draw=None)
ck = S.must(*close(K["ref"], K["fref"], actor="loan.ops"), "K: request")
# Step 2 of an approval, alone: limit-service's door called with the closure's ref, as decision-service calls it.
door = S.must(*call("POST", "/limits/api/limits/cancellations/facility-closure", {
    "applicationRef": K["ref"], "facilityRef": K["fref"], "closureRef": ck["closureRef"], "requestedBy": "loan.ops",
    "approvedBy": "credit.head", "reason": "REPAID"}, actor="system.decision-service"), "K: the door, alone")
S.check("precondition: the line is CLOSED under the closure's ref while the closure is still REQUESTED",
        line_state(K)[0].get("status") == "CLOSED" and door.get("sourceRef") == ck["closureRef"]
        and call("GET", f"{SV}/closures/{ck['id']}")[1]["status"] == "REQUESTED", (door, ck))
st, b = call("POST", f"{SV}/closures/{ck['id']}/reject", {"reason": "changed our mind"}, actor="credit.head")
S.check("reject -> 409 CLOSURE_LIMIT_ALREADY_CANCELLED naming the cancellation", st == 409
        and "CLOSURE_LIMIT_ALREADY_CANCELLED" in msg(b) and door["ref"] in msg(b), (st, b))
S.check("... and the closure is still REQUESTED", call("GET", f"{SV}/closures/{ck['id']}")[1]["status"] == "REQUESTED")
# Integration review a-r2-4: with the limit cancelled, a blocker raised afterwards leaves only one way out — clear it and
# approve. Each refusal says so: the reject names the blocker, the approval names the cancellation.
st, mk = call("POST", "/decision/api/mer/raise", {"applicationRef": K["ref"], "counterpartyName": "Servicing FCK",
              "itemType": "DEFERRED_DOCUMENT", "category": "DOCUMENT", "description": "Undertaking pending",
              "criticality": "HIGH", "dueDate": "2031-01-01", "recurring": False, "owner": "rm.alpha"},
              actor="cad.officer")
mk = S.must(st, mk, "K: an open MER document after the cancellation")
st, b = call("POST", f"{SV}/closures/{ck['id']}/reject", {"reason": "changed our mind"}, actor="credit.head")
S.check("reject -> 409 CLOSURE_LIMIT_ALREADY_CANCELLED naming the blocker an approval meets now", st == 409
        and "CLOSURE_LIMIT_ALREADY_CANCELLED" in msg(b) and "approved once its blockers clear" in msg(b)
        and "MER_ITEMS_OPEN" in msg(b) and f"#{mk['id']}" in msg(b), (st, b))
st, b = call("POST", f"{SV}/closures/{ck['id']}/approve", {}, actor="credit.head")
S.check("approve -> 409 MER_ITEMS_OPEN saying the limit is already cancelled under the closure", st == 409
        and msg(b).startswith("MER_ITEMS_OPEN") and "already cancelled the limit under " + ck["closureRef"] in msg(b)
        and door["ref"] in msg(b) and "can no longer be rejected" in msg(b), (st, b))
S.check("... and the closure is still REQUESTED", call("GET", f"{SV}/closures/{ck['id']}")[1]["status"] == "REQUESTED")
S.must(*call("POST", f"/decision/api/mer/{mk['id']}/waive", {"reason": "undertaking sighted"}, actor="credit.ops"),
       "K: waive the MER document")
st, ok = call("POST", f"{SV}/closures/{ck['id']}/approve", {}, actor="credit.head")
S.check("the approval re-run completes it on the same cancellation", st == 200 and ok["status"] == "APPROVED"
        and ok["limitCancellationRef"] == door["ref"], (st, ok))
S.check("... and limit-service holds exactly that one FACILITY_CLOSURE cancellation", [
    x["ref"] for x in line_state(K)[1] if x.get("source") == "FACILITY_CLOSURE"] == [door["ref"]], line_state(K)[1])

print("\n== 6d. A door call that fails without an answer: the closure is in doubt until limit-service can be read")
# A private decision-service (free port, empty data dir, every service URL the stack's) reaches limit-service through a
# forwarding proxy that, on cue, answers the facility-closure door 503 at once and either forwards the request later
# ("late": limit-service cancels after the approval failed) or never ("drop"). Integration review a-r2-3.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIMIT_URL = os.environ.get("LIMIT_SERVICE_URL", "http://localhost:8088")
IN_DOUBT_S, LATE_S = 8, 3
PROXY = {"mode": "pass", "held": 0, "late": []}
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _free_port():
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


def _forward(method, path, body, hdrs):
    req = urllib.request.Request(LIMIT_URL + path, data=body, method=method, headers=hdrs)
    try:
        with _DIRECT.open(req, timeout=60) as r:
            return r.status, r.read(), r.headers.get("Content-Type") or "application/json"
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type") or "application/json"


def _forward_late(method, path, body, hdrs):
    time.sleep(LATE_S)
    PROXY["late"].append(_forward(method, path, body, hdrs)[0])


class _LimitProxy(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _reply(self, status, data, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():    # the JDK client streams its JSON
            out = b""
            while True:
                size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                if size == 0:
                    while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                        pass
                    return out
                out += self.rfile.read(size)
                self.rfile.readline()
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else None

    def _handle(self):
        body = self._body()
        hdrs = {k: v for k, v in self.headers.items() if k.lower() in ("x-actor", "content-type", "accept")}
        door = self.command == "POST" and self.path.startswith("/api/limits/cancellations/facility-closure")
        if door and PROXY["mode"] in ("late", "drop"):
            PROXY["held"] += 1
            if PROXY["mode"] == "late":
                threading.Thread(target=_forward_late, args=(self.command, self.path, body, hdrs), daemon=True).start()
            self._reply(503, json.dumps({"message": "proxy: limit-service gave no answer"}).encode())
            return
        self._reply(*_forward(self.command, self.path, body, hdrs))

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle


def pcall(method, path, body=None, actor="credit.head"):
    req = urllib.request.Request(PBASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Content-Type": "application/json", **(
                                     {"X-Actor": actor} if actor else {})})
    try:
        with _DIRECT.open(req, timeout=120) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except ValueError:
            return e.code, txt
    except Exception as e:
        return 0, str(e)


jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
S.check(f"6d: the decision-service jar is built ({jar})", os.path.exists(jar))
proxy = ThreadingHTTPServer(("127.0.0.1", _free_port()), _LimitProxy)
threading.Thread(target=proxy.serve_forever, daemon=True).start()
pport, dead = _free_port(), _free_port()
PBASE = f"http://127.0.0.1:{pport}"
pdata = tempfile.mkdtemp(prefix="closure-in-doubt-")
penv = dict(os.environ, SERVER_PORT=str(pport), HELIX_DATA_DIR=pdata,
            CONFIG_SERVICE_URL=os.environ.get("CONFIG_SERVICE_URL", "http://localhost:8081"),
            COUNTERPARTY_SERVICE_URL=os.environ.get("COUNTERPARTY_SERVICE_URL", "http://localhost:8082"),
            ORIGINATION_SERVICE_URL=os.environ.get("ORIGINATION_SERVICE_URL", "http://localhost:8083"),
            RISK_SERVICE_URL=os.environ.get("RISK_SERVICE_URL", "http://localhost:8084"),
            PORTFOLIO_SERVICE_URL=os.environ.get("PORTFOLIO_SERVICE_URL", "http://localhost:8086"),
            COPILOT_SERVICE_URL=os.environ.get("COPILOT_SERVICE_URL", "http://localhost:8087"),
            WORKFLOW_SERVICE_URL=os.environ.get("WORKFLOW_SERVICE_URL", "http://localhost:8089"),
            LIMIT_SERVICE_URL=f"http://127.0.0.1:{proxy.server_address[1]}",
            AICAM_SERVICE_URL=f"http://127.0.0.1:{dead}")
plog = open(os.path.join(pdata, "decision.log"), "w")
pproc = subprocess.Popen(["java", "-Xmx384m", "-jar", jar,
                          f"--helix.servicing.closure.limit-in-doubt-seconds={IN_DOUBT_S}"],
                         env=penv, stdout=plog, stderr=subprocess.STDOUT, cwd=ROOT) if os.path.exists(jar) else None
try:
    up = False
    for _ in range(180):
        if pproc is None or pproc.poll() is not None:
            break
        if pcall("GET", "/actuator/health", actor=None)[0] == 200:
            up = True
            break
        time.sleep(1)
    S.check("6d: a private decision-service came up (limit-service behind the proxy)", up)
    if up:
        # The private database numbers its closures from 1, and the shared limit-service has already cancelled lines
        # under the shared stack's FCL-1, FCL-2, ... (the door is idempotent on the closure reference). One REJECTED
        # row far above both numberings moves the private closures' references clear of every reference the shared
        # stack can have issued; REJECTED keeps it out of the open-closure index, and no read here touches it.
        floor = 900_000_000 + random.randrange(90_000_000)
        try:
            with sqlite3.connect(os.path.join(pdata, "decision.db"), timeout=30) as db:
                db.execute("INSERT INTO facility_closures (id, closure_ref, application_reference, facility_ref,"
                           " reason, status, requested_by, requested_at) VALUES (?, ?, 'E2E-FLOOR', 'E2E-FLOOR',"
                           " 'REPAID', 'REJECTED', 'e2e', ?)", (floor, f"FCL-{floor}", int(time.time() * 1000)))
            floored = True
        except Exception as e:
            floored = False
            print("   floor row:", e)
        S.check("6d: the private closures are numbered above the shared stack's (floor row written)", floored)
    if up and floored:
        # ---- late: limit-service cancels after the approval was answered 502
        L = build_deal(S, "FCL", draw=None)
        cl = S.must(*pcall("POST", f"/api/servicing/{L['ref']}/facilities/{L['fref']}/closure", {"reason": "REPAID"},
                           actor="loan.ops"), "L: request on the private decision-service")
        PROXY["mode"] = "late"
        st, b = pcall("POST", f"/api/servicing/closures/{cl['id']}/approve", {})
        S.check("L: the approval is 502 and says the closure is marked in doubt", st == 502
                and "marked in doubt" in msg(b) and "reject it no earlier than" in msg(b), (st, b))
        PROXY["mode"] = "pass"
        got = pcall("GET", f"/api/servicing/closures/{cl['id']}")[1]
        S.check("L: ... the closure is REQUESTED with limitInDoubtAt", got.get("status") == "REQUESTED"
                and got.get("limitInDoubtAt"), got)
        st, b = pcall("POST", f"/api/servicing/closures/{cl['id']}/reject", {"reason": "changed our mind"})
        S.check("L: a reject inside the window -> 409 CLOSURE_LIMIT_IN_DOUBT (limit-service had not cancelled yet)",
                st == 409 and "CLOSURE_LIMIT_IN_DOUBT" in msg(b) and not PROXY["late"], (st, b, PROXY["late"]))
        S.check("L: ... and the closure is still REQUESTED",
                pcall("GET", f"/api/servicing/closures/{cl['id']}")[1].get("status") == "REQUESTED")
        for _ in range(30):
            if PROXY["late"]:
                break
            time.sleep(1)
        node, lcns = line_state(L)
        mine = [x for x in lcns if x.get("source") == "FACILITY_CLOSURE" and x.get("sourceRef") == cl["closureRef"]]
        S.check("L: precondition: the request held back reached limit-service, which cancelled the line under the"
                " closure", PROXY["late"] == [200] and node.get("status") == "CLOSED" and len(mine) == 1
                and cl["id"] > floor, (PROXY["late"], node.get("status"), mine, cl["id"]))
        time.sleep(max(0, IN_DOUBT_S + 1 - LATE_S))
        st, b = pcall("POST", f"/api/servicing/closures/{cl['id']}/reject", {"reason": "changed our mind"})
        S.check("L: after the window the reject reads limit-service: 409 CLOSURE_LIMIT_ALREADY_CANCELLED", st == 409
                and "CLOSURE_LIMIT_ALREADY_CANCELLED" in msg(b) and mine and mine[0]["ref"] in msg(b), (st, b))
        st, ok = pcall("POST", f"/api/servicing/closures/{cl['id']}/approve", {})
        S.check("L: the approval re-run completes it on the same cancellation and clears the mark", st == 200
                and ok.get("status") == "APPROVED" and mine and ok.get("limitCancellationRef") == mine[0]["ref"]
                and "limitInDoubtAt" not in ok, (st, ok))
        ev = [e for e in (pcall("GET", f"/api/audit?subjectType=Facility&subjectId={L['ref']}/{L['fref']}",
                                actor=None)[1] or []) if e.get("eventType") == "FACILITY_CLOSURE_LIMIT_IN_DOUBT"]
        S.check("L: FACILITY_CLOSURE_LIMIT_IN_DOUBT is on the trail, naming the approver", len(ev) == 1
                and ev[0].get("detail", {}).get("approvedBy") == "credit.head", ev)
        # ---- drop: the request never reaches limit-service
        M = build_deal(S, "FCM", draw=None)
        cm = S.must(*pcall("POST", f"/api/servicing/{M['ref']}/facilities/{M['fref']}/closure", {"reason": "REPAID"},
                           actor="loan.ops"), "M: request on the private decision-service")
        PROXY["mode"] = "drop"
        st, b = pcall("POST", f"/api/servicing/closures/{cm['id']}/approve", {})
        PROXY["mode"] = "pass"
        S.check("M: the approval is 502, marked in doubt", st == 502 and "marked in doubt" in msg(b), (st, b))
        st, b = pcall("POST", f"/api/servicing/closures/{cm['id']}/reject", {"reason": "the client keeps the line"})
        S.check("M: a reject inside the window -> 409 CLOSURE_LIMIT_IN_DOUBT", st == 409
                and "CLOSURE_LIMIT_IN_DOUBT" in msg(b), (st, b))
        time.sleep(IN_DOUBT_S + 1)
        st, rj = pcall("POST", f"/api/servicing/closures/{cm['id']}/reject", {"reason": "the client keeps the line"})
        S.check("M: after the window, with no cancellation held, the reject commits and clears the mark", st == 200
                and rj.get("status") == "REJECTED" and "limitInDoubtAt" not in rj, (st, rj))
        node, lcns = line_state(M)
        S.check("M: ... the line open and no FACILITY_CLOSURE cancellation for it", node.get("status") != "CLOSED"
                and not [x for x in lcns if x.get("sourceRef") == cm["closureRef"]], (node.get("status"), lcns))
        S.check("6d: the proxy held back exactly the two door calls", PROXY["held"] == 2, PROXY["held"])
finally:
    if pproc is not None:
        pproc.send_signal(signal.SIGTERM)
        try:
            pproc.wait(timeout=30)
        except Exception:
            pproc.kill()
    proxy.shutdown()
    plog.close()
    shutil.rmtree(pdata, ignore_errors=True)

print("\n== 7. The figures of record outside the closed limit line")
S.check(f"{ref}: rating / capital / pricing / facilities / exposure / ECL byte-identical",
        snapshot(ref, cif, keep_nodes=set()) == outside_before)

S.finish()
