#!/usr/bin/env python3
"""
Theme Q (BDB week 4, lane a) — the repayment SCHEDULE OF RECORD, e2e through the gateway.

  1. Refusals before anything is written: NOTHING_OUTSTANDING before a draw, SCHEDULE_RATE_NOT_STATED while the price
     of record is unaccepted, SCHEDULE_TENOR_EXCEEDS_FACILITY, the policy caps (400), no schedule of record (404).
  2. Gates: X-Actor 400; a SERVICE principal, an AI principal and a person without the role 403; maker = checker 403;
     a reject needs a reason (400).
  3. The rows equal the Python Decimal recompute AND the simulator's answer on the same inputs; the rate and the
     price-of-record id are pinned.
  4. v2's confirm supersedes v1; only the latest DRAFT confirms; two concurrent confirms leave one ACTIVE.
  5. A confirmed repayment between propose and confirm is 409 SCHEDULE_INPUTS_MOVED.
  6. SERVICING_POLICY validator refusals at submit (closed keys, ranges, PRINCIPAL, recovery).
  7. The computed view GET /api/repayments/{ref}/schedule and the figures of record are byte-identical.
"""
import threading
import time
import uuid
from datetime import date
from decimal import Decimal

from _servicing_fixture import (Suite, call, msg, qs, recompute, rows_equal, build_deal, repay, snapshot,
                                POLICY_PATH, policy)

S = Suite("e2e_servicing_schedule")
SV = "/decision/api/servicing"

print("== 0. Fixture: a released deal (300M drawn, price accepted), an undrawn deal, an unaccepted deal ==")
deal = build_deal(S, "SCH")
ref, fref, cif = deal["ref"], deal["fref"], deal["cif"]
undrawn = build_deal(S, "SCHU", draw=None)
unacc = build_deal(S, "SCHP", accept_pricing=False, draw=100_000_000)
before = snapshot(ref, cif)
view_before = call("GET", f"/decision/api/repayments/{ref}/schedule?facilityRef={fref}&method=EMI&frequency=MONTHLY")
FIRST = "2027-01-31"
BODY = {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": FIRST, "tenorMonths": 24, "moratoriumMonths": 3}


def propose(r, f, body, actor="loan.ops"):
    return call("POST", f"{SV}/{r}/facilities/{f}/schedules", body, actor=actor)


print("\n== 1. Refusals before anything is written ==")
st, b = propose(undrawn["ref"], undrawn["fref"], BODY)
S.check("nothing drawn: 409 NOTHING_OUTSTANDING", st == 409 and "NOTHING_OUTSTANDING" in msg(b), f"{st} {b}")
st, b = propose(unacc["ref"], unacc["fref"], BODY)
S.check("price unaccepted: 409 SCHEDULE_RATE_NOT_STATED", st == 409 and "SCHEDULE_RATE_NOT_STATED" in msg(b),
        f"{st} {b}")
st, b = propose(ref, fref, dict(BODY, tenorMonths=72))
S.check("tenor above the facility's: 409 SCHEDULE_TENOR_EXCEEDS_FACILITY",
        st == 409 and "SCHEDULE_TENOR_EXCEEDS_FACILITY" in msg(b), f"{st} {b}")
st, b = propose(ref, fref, dict(BODY, moratoriumMonths=30, tenorMonths=60))
S.check("moratorium above the policy cap (24): 400", st == 400 and "moratorium" in msg(b).lower(), f"{st} {b}")
st, b = propose(ref, fref, dict(BODY, frequency="QUARTERLY", tenorMonths=25))
S.check("a tenor not a multiple of the period: 400", st == 400 and "multiple" in msg(b), f"{st} {b}")
st, b = propose(ref, fref, dict(BODY, firstDueDate=None))
S.check("no first due date: 400", st == 400, f"{st} {b}")
st, b = call("GET", f"{SV}/{ref}/facilities/{fref}/schedule-of-record")
S.check("no schedule of record yet: 404", st == 404, f"{st} {b}")
st, b = propose(ref, "NO-SUCH-FAC", BODY)
S.check("an unknown facility: 404", st == 404, f"{st} {b}")
S.check("nothing was written by the refusals",
        call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1] == [], "")

print("\n== 2. Gates ==")
st, b = propose(ref, fref, BODY, actor=None)
S.check("X-Actor absent: 400", st == 400 and "X-Actor" in msg(b), f"{st} {b}")
st, b = propose(ref, fref, BODY, actor="system.decision-service")
S.check("a SERVICE principal: 403 naming its kind", st == 403 and "SERVICE" in msg(b), f"{st} {b}")
st, b = propose(ref, fref, BODY, actor="rm.user")
S.check("a person without the role (RM): 403", st == 403, f"{st} {b}")
AI = "ai.agent.servicing." + uuid.uuid4().hex[:6]
st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": AI, "payload": {
    "displayName": "Servicing AI agent", "roles": ["AI_AGENT", "LOAN_OPS"]}}, actor="config.admin")
if st == 200:
    call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
ai_st, ai_b = None, None
for _ in range(20):          # the directory is cached in decision-service; the AI kind arrives within its refresh
    ai_st, ai_b = propose(ref, fref, BODY, actor=AI)
    if ai_st == 403 and "AI_AGENT" in msg(ai_b):
        break
    time.sleep(3)
S.check("an AI principal (AI_AGENT + LOAN_OPS): 403 naming its kind", ai_st == 403 and "AI_AGENT" in msg(ai_b),
        f"{ai_st} {ai_b}")
leftover = [v for v in call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1] if v["proposedBy"] == AI]
S.check("the AI principal wrote nothing", leftover == [], leftover)

print("\n== 3. Propose v1: the rows equal the recompute and the simulator ==")
st, v1 = propose(ref, fref, BODY)
S.must(st, v1, "propose v1")
risk = call("GET", f"/risk/api/risk/{ref}")[1]
rate = risk["pricing"]["recommendedRate"]
S.check("v1 is DRAFT, ORIGINAL, version 1", v1["status"] == "DRAFT" and v1["basis"] == "ORIGINAL"
        and v1["versionNo"] == 1, v1)
S.check("principal = the outstanding (300M)", Decimal(str(v1["principal"])) == Decimal(300_000_000), v1["principal"])
S.check("rate = the accepted price of record, its id pinned",
        Decimal(str(v1["annualRate"])) == Decimal(str(rate)) and v1["rateSource"] == "PRICING_OF_RECORD"
        and v1["pricingId"] == risk["pricing"]["id"], f"{v1['annualRate']} {v1['rateSource']} {v1['pricingId']}")
S.check("the policy version and the engine are pinned", v1["policyVersion"] is not None
        and v1["engineVersion"] == "servicing-schedule/1" and len(v1["fingerprint"]) == 64, v1)
exp = recompute(300_000_000, "INR", rate, "EMI", "MONTHLY", 24, 3, date.fromisoformat(FIRST))
ok, why = rows_equal(v1["rows"], exp)
S.check("v1's rows equal the Python recompute", ok, why)
st, sim = call("GET", f"{SV}/simulate?" + qs({"principal": "300000000", "currency": "INR", "annualRate": rate,
                                               "tenorMonths": 24, "moratoriumMonths": 3, "method": "EMI",
                                               "frequency": "MONTHLY", "firstDueDate": FIRST}), actor=None)
ok, why = rows_equal(v1["rows"], [{k: (Decimal(str(r[k])) if k not in ("n", "dueDate") else r[k]) for k in r}
                                  for r in sim["rows"]])
S.check("v1's rows equal the simulator's answer on the same inputs", ok, why)
S.check("labelled the schedule of record", v1["label"] == "DETERMINISTIC · SCHEDULE OF RECORD", v1["label"])
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor="loan.ops")
S.check("maker = checker: 403", st == 403, f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor=None)
S.check("confirm without X-Actor: 400", st == 400, f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/reject", {}, actor="loan.checker")
S.check("reject without a reason: 400", st == 400, f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/reject", {"reason": "mine"}, actor="loan.ops")
S.check("the proposer rejecting: 403", st == 403, f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor="loan.checker")
S.check("a second person confirms v1: ACTIVE", st == 200 and b["status"] == "ACTIVE"
        and b["decidedBy"] == "loan.checker", f"{st} {b}")
st, rec = call("GET", f"{SV}/{ref}/facilities/{fref}/schedule-of-record")
S.check("schedule of record = v1", st == 200 and rec["versionNo"] == 1, f"{st} {rec}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor="credit.ops")
S.check("re-confirming an ACTIVE version: 409", st == 409, f"{st} {b}")

print("\n== 4. v2 supersedes v1; only the latest DRAFT; concurrent confirms ==")
st, v2 = propose(ref, fref, dict(BODY, method="EQUAL_PRINCIPAL"), actor="credit.ops")
S.must(st, v2, "propose v2")
st, v3 = propose(ref, fref, dict(BODY, method="BULLET"), actor="credit.ops")
S.must(st, v3, "propose v3")
S.check("versions are numbered 2 and 3", v2["versionNo"] == 2 and v3["versionNo"] == 3, f"{v2['versionNo']} {v3['versionNo']}")
st, b = call("POST", f"{SV}/schedules/{v2['id']}/confirm", actor="loan.checker")
S.check("an earlier DRAFT (v2) cannot be confirmed: 409", st == 409 and "LATEST" in msg(b).upper(), f"{st} {b}")
results = []


def go(actor):
    results.append(call("POST", f"{SV}/schedules/{v3['id']}/confirm", actor=actor))


ts = [threading.Thread(target=go, args=(a,)) for a in ("loan.checker", "loan.ops")]
[t.start() for t in ts]
[t.join() for t in ts]
codes = sorted(r[0] for r in results)
S.check("two concurrent confirms: exactly one 200", codes.count(200) == 1, codes)
vs = call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1]
by = {v["versionNo"]: v["status"] for v in vs}
S.check("exactly one ACTIVE version (v3); v1 SUPERSEDED; v2 still DRAFT",
        by == {1: "SUPERSEDED", 2: "DRAFT", 3: "ACTIVE"}, by)
st, b = call("POST", f"{SV}/schedules/{v2['id']}/reject", {"reason": "superseded by v3"}, actor="loan.checker")
S.check("the stale DRAFT v2 is rejected", st == 200 and b["status"] == "REJECTED", f"{st} {b}")
S.check("every version keeps its rows", all(len(v["rows"]) == 24 for v in call(
    "GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1]), "")
view_mid = call("GET", f"/decision/api/repayments/{ref}/schedule?facilityRef={fref}&method=EMI&frequency=MONTHLY")
S.check("the computed view GET /api/repayments/{ref}/schedule is byte-identical", view_mid == view_before, "")

print("\n== 5. A confirmed repayment between propose and confirm moves the inputs ==")
st, v4 = propose(ref, fref, BODY)
S.must(st, v4, "propose v4")
repay(S, ref, fref, 10_000_000, label="interim repayment")
st, b = call("POST", f"{SV}/schedules/{v4['id']}/confirm", actor="loan.checker")
S.check("confirm after a repayment: 409 SCHEDULE_INPUTS_MOVED", st == 409 and "SCHEDULE_INPUTS_MOVED" in msg(b),
        f"{st} {b}")
st, rec = call("GET", f"{SV}/{ref}/facilities/{fref}/schedule-of-record")
S.check("the schedule of record is still v3", rec["versionNo"] == 3, rec.get("versionNo"))
st, v5 = propose(ref, fref, BODY)
S.check("a fresh proposal states the new outstanding (290M)",
        st == 200 and Decimal(str(v5["principal"])) == Decimal(290_000_000), f"{st} {v5 if st != 200 else v5['principal']}")

print("\n== 6. SERVICING_POLICY validator refusals at submit ==")
base = policy()["payload"]


def submit(payload, key="DEFAULT"):
    return call("POST", POLICY_PATH, {"recordKey": key, "payload": payload}, actor="credit.ops")


def variant(path, value):
    import copy
    p = copy.deepcopy(base)
    cur = p
    for k in path[:-1]:
        cur = cur[k]
    cur[path[-1]] = value
    return p


for label, payload, needle in [
    ("an unknown top-level key", dict(base, extra=1), "extra"),
    ("an unknown section key", variant(["quote", "graceDays"], 3), "graceDays"),
    ("an empty method list", variant(["schedule", "methods"], []), "methods"),
    ("an unknown frequency", variant(["schedule", "frequencies"], ["WEEKLY"]), "WEEKLY"),
    ("a moratorium cap at the tenor cap", variant(["schedule", "maxMoratoriumMonths"], 60) | {}, "maxMoratoriumMonths"),
    ("a tenor cap above 480", variant(["schedule", "maxTenorMonths"], 481), "maxTenorMonths"),
    ("waiving PRINCIPAL", variant(["settlement", "waivable"], ["PRINCIPAL"]), "write-off"),
    ("a day count of 364", variant(["quote", "dayCountBasis"], 364), "dayCountBasis"),
    ("a prepayment fee above 10%", variant(["quote", "prepaymentFeeRate"], 0.2), "prepaymentFeeRate"),
    ("a deferral of 25 instalments", variant(["deferral", "maxInstalments"], 25), "maxInstalments"),
    ("a postponement of 37 months", variant(["postponement", "maxMonths"], 37), "maxMonths"),
    ("an unknown deferral recovery", variant(["deferral", "recovery"], ["BALLOON"]), "BALLOON"),
]:
    if label.startswith("a moratorium cap"):
        payload["schedule"]["maxTenorMonths"] = 60
    st, b = submit(payload)
    S.check(f"submit refused: {label} (400)", st == 400 and needle in msg(b), f"{st} {msg(b)[:300]}")
st, b = submit(base, key="BH")
S.check("a record key other than DEFAULT: 400", st == 400, f"{st} {b}")

print("\n== 7. Figures of record ==")
after = snapshot(ref, cif)
import json
a, bb = json.loads(before), json.loads(after)
S.check("rating / capital / pricing byte-identical", a["risk"] == bb["risk"], "")
S.check("the origination facility byte-identical", a["facilities"] == bb["facilities"], "")
S.check("portfolio exposure / ECL byte-identical", a["exposure"] == bb["exposure"] and a["ecl"] == bb["ecl"], "")

S.finish()
