#!/usr/bin/env python3
"""
Theme Q (BDB week 4, lane a) — the repayment SCHEDULE OF RECORD, e2e through the gateway.

  1. Refusals before anything is written: NOTHING_OUTSTANDING before a draw, SCHEDULE_RATE_NOT_STATED while the price
     of record is unaccepted, SCHEDULE_TENOR_EXCEEDS_FACILITY, a first instalment more than one period after today
     (409 SCHEDULE_FIRST_DUE_TOO_LATE, two months out and three years out), the policy caps (400), no schedule of record
     (404).
  2. Gates: X-Actor 400; a SERVICE principal, an AI principal and a person without the role 403; maker = checker 403,
     also when the checker sends the maker's name in another letter case (two directory records, both LOAN_OPS, so the
     role gate passes and only the SoD can refuse); a reject needs a reason (400).
  3. The rows equal the Python Decimal recompute AND the simulator's answer on the same inputs; the rate and the
     price-of-record id are pinned.
  3b. Over the ACTIVE version an ORIGINAL re-cut never defers (409 SCHEDULE_RECUT_DEFERS, nothing written): a BULLET
     over the EMI, a longer moratorium, a QUARTERLY over the MONTHLY, a first instalment after the record's next one;
     an EQUAL_PRINCIPAL re-cut (which pays principal sooner) is allowed.
  4. v2's confirm supersedes v1; only the latest DRAFT confirms; two concurrent confirms leave one ACTIVE; going back
     from EQUAL_PRINCIPAL to EMI is a deferral (409 SCHEDULE_RECUT_DEFERS).
  5. A confirmed repayment between propose and confirm is 409 SCHEDULE_INPUTS_MOVED.
  6. SERVICING_POLICY validator refusals at submit (closed keys, ranges, PRINCIPAL, recovery).
  7. The computed view GET /api/repayments/{ref}/schedule and the figures of record are byte-identical.
  8. The maturity bound at confirm: a 60-month DRAFT on a deal whose facility tenor is then cut to 36 months by an
     approved TENOR amendment is 409 SCHEDULE_PAST_MATURITY (nothing activated); a 36-month schedule is confirmed, and a
     re-cut after a second tranche (more principal, released since the record) is allowed.
  9. A re-cut that defers nothing is admitted; one that defers is not (integration review a-r2-1):
     - same rate: an EMI re-level over a record paid on schedule whose rounding leaves a little more principal than the
       record on some date (the exact comparison refused it) is within the engine's rounding allowance: 200, rows equal
       the recompute, confirmed;
     - a FLOATING facility (a private BENCHMARK record, moved through its maker-checker): after the benchmark rises the
       same terms at the new rate of record leave far more than the allowance above the record, yet defer nothing, so
       they are tested at the record's rate: 200, confirmed; a BULLET and a longer moratorium at the new rate are still
       409 SCHEDULE_RECUT_DEFERS, naming the record's rate, nothing written;
     - the allowance is set per date (the rows of each schedule due by it): an INR 100 60-month EMI of record and a
       re-cut with one month of interest-only moratorium (same first and last due dates) is 409 SCHEDULE_RECUT_DEFERS
       on its first due date, though it is under an allowance sized by every row of both schedules.
  Every date bound is computed on the server's day (UTC), never the host's local date.
"""
import threading
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING

from _servicing_fixture import (Suite, add_months, call, drawdown, msg, qs, recompute, rows_equal, build_deal, repay,
                                snapshot, utc_today, POLICY_PATH, policy)

S = Suite("e2e_servicing_schedule")
SV = "/decision/api/servicing"

print("== 0. Fixture: a released deal (300M drawn, price accepted), an undrawn deal, an unaccepted deal ==")
deal = build_deal(S, "SCH")
ref, fref, cif = deal["ref"], deal["fref"], deal["cif"]
undrawn = build_deal(S, "SCHU", draw=None)
unacc = build_deal(S, "SCHP", accept_pricing=False, draw=100_000_000)
before = snapshot(ref, cif)
view_before = call("GET", f"/decision/api/repayments/{ref}/schedule?facilityRef={fref}&method=EMI&frequency=MONTHLY")
TODAY = utc_today()          # the server's day: every bound is on the UTC date
# The first instalment within one period of today (the bound), and BEFORE add_months(TODAY, 1) so that a re-cut whose
# first instalment is one month out falls after the record's next instalment (§3b).
FIRST = (TODAY + timedelta(days=20)).isoformat()
BODY = {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": FIRST, "tenorMonths": 24, "moratoriumMonths": 3}
# EQUAL_PRINCIPAL pays principal no later than the EMI at every date, so it may re-cut the EMI (and itself).
BODY_EP = dict(BODY, method="EQUAL_PRINCIPAL")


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
latest = add_months(TODAY, 1).isoformat()
st, b = propose(ref, fref, dict(BODY, firstDueDate=add_months(TODAY, 2).isoformat()))
S.check("a first instalment two months out (more than one MONTHLY period): 409 SCHEDULE_FIRST_DUE_TOO_LATE naming"
        " the latest allowed date", st == 409 and "SCHEDULE_FIRST_DUE_TOO_LATE" in msg(b) and latest in msg(b),
        f"{st} {b}")
st, b = propose(ref, fref, dict(BODY, method="BULLET", tenorMonths=36, moratoriumMonths=0,
                                firstDueDate=add_months(TODAY, 36).isoformat()))
S.check("a BULLET first due three years out (the deferral the bound closes): 409 SCHEDULE_FIRST_DUE_TOO_LATE",
        st == 409 and "SCHEDULE_FIRST_DUE_TOO_LATE" in msg(b), f"{st} {b}")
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
# Two directory records naming the same person in different letter case, both LOAN_OPS: the role gate passes for
# either spelling, so only the proposer-vs-checker comparison (ActorIdentity.same) can refuse the second one.
MK = "sched.maker." + uuid.uuid4().hex[:6]
MK_CASE = MK.upper()
for key in (MK, MK_CASE):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": key, "payload": {
        "displayName": "Schedule maker (" + key + ")", "roles": ["LOAN_OPS"]}}, actor="config.admin")
    rec = S.must(st, rec, f"register {key}")
    S.must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
           f"approve {key}")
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
st, v1 = None, None
for _ in range(20):          # MK's directory record arrives within decision-service's refresh
    st, v1 = propose(ref, fref, BODY, actor=MK)
    if st == 200:
        break
    time.sleep(3)
S.must(st, v1, "propose v1 (as " + MK + ")")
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
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor=MK)
S.check("maker = checker: 403", st == 403 and "cannot confirm" in msg(b), f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor=MK_CASE)
S.check("the maker's name in another letter case (a LOAN_OPS record of its own): 403 by the SoD, not the role gate",
        st == 403 and "cannot confirm" in msg(b), f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor=None)
S.check("confirm without X-Actor: 400", st == 400, f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/reject", {}, actor="loan.checker")
S.check("reject without a reason: 400", st == 400, f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/reject", {"reason": "mine"}, actor=MK)
S.check("the proposer rejecting: 403", st == 403 and "cannot reject" in msg(b), f"{st} {b}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/reject", {"reason": "mine"}, actor=MK_CASE)
S.check("the proposer rejecting in another letter case: 403 by the SoD", st == 403 and "cannot reject" in msg(b),
        f"{st} {b}")
S.check("... and v1 is still a DRAFT", next(v for v in call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1]
                                            if v["id"] == v1["id"])["status"] == "DRAFT")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor="loan.checker")
S.check("a second person confirms v1: ACTIVE", st == 200 and b["status"] == "ACTIVE"
        and b["decidedBy"] == "loan.checker", f"{st} {b}")
st, rec = call("GET", f"{SV}/{ref}/facilities/{fref}/schedule-of-record")
S.check("schedule of record = v1", st == 200 and rec["versionNo"] == 1, f"{st} {rec}")
st, b = call("POST", f"{SV}/schedules/{v1['id']}/confirm", actor="credit.ops")
S.check("re-confirming an ACTIVE version: 409", st == 409, f"{st} {b}")

print("\n== 3b. Over the ACTIVE version an ORIGINAL re-cut never defers ==")
n_versions = len(call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1])
for label, body, needle in [
    ("a BULLET over the EMI (principal scheduled later)", dict(BODY, method="BULLET", moratoriumMonths=0),
     "principal scheduled"),
    ("a longer moratorium (6 months over 3)", dict(BODY, moratoriumMonths=6), "principal scheduled"),
    ("a QUARTERLY over the MONTHLY", dict(BODY, frequency="QUARTERLY"), "pays less often"),
    ("a first instalment after the record's next one", dict(BODY, firstDueDate=add_months(TODAY, 1).isoformat()),
     "after the record's next instalment (" + FIRST + ")"),
]:
    st, b = propose(ref, fref, body, actor="credit.ops")
    S.check(f"re-cut refused: {label} -> 409 SCHEDULE_RECUT_DEFERS naming the DEFERRAL / POSTPONEMENT path",
            st == 409 and "SCHEDULE_RECUT_DEFERS" in msg(b) and needle in msg(b) and "DEFERRAL" in msg(b),
            f"{st} {msg(b)[:400]}")
S.check("... and no re-cut refusal wrote a version",
        len(call("GET", f"{SV}/{ref}/facilities/{fref}/schedules")[1]) == n_versions, "")

print("\n== 4. v2 supersedes v1; only the latest DRAFT; concurrent confirms ==")
st, v2 = propose(ref, fref, BODY_EP, actor="credit.ops")
S.must(st, v2, "propose v2 (EQUAL_PRINCIPAL over the EMI: principal no later)")
st, v3 = propose(ref, fref, BODY_EP, actor="credit.ops")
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
st, b = propose(ref, fref, BODY)
S.check("back from the EQUAL_PRINCIPAL of record to the EMI (less principal paid by each date): 409"
        " SCHEDULE_RECUT_DEFERS", st == 409 and "SCHEDULE_RECUT_DEFERS" in msg(b), f"{st} {msg(b)[:300]}")
view_mid = call("GET", f"/decision/api/repayments/{ref}/schedule?facilityRef={fref}&method=EMI&frequency=MONTHLY")
S.check("the computed view GET /api/repayments/{ref}/schedule is byte-identical", view_mid == view_before, "")

print("\n== 5. A confirmed repayment between propose and confirm moves the inputs ==")
st, v4 = propose(ref, fref, BODY_EP)
S.must(st, v4, "propose v4")
repay(S, ref, fref, 10_000_000, label="interim repayment")
st, b = call("POST", f"{SV}/schedules/{v4['id']}/confirm", actor="loan.checker")
S.check("confirm after a repayment: 409 SCHEDULE_INPUTS_MOVED", st == 409 and "SCHEDULE_INPUTS_MOVED" in msg(b),
        f"{st} {b}")
st, rec = call("GET", f"{SV}/{ref}/facilities/{fref}/schedule-of-record")
S.check("the schedule of record is still v3", rec["versionNo"] == 3, rec.get("versionNo"))
st, v5 = propose(ref, fref, BODY_EP)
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

print("\n== 8. The maturity bound at confirm; a re-cut after a second tranche ==")
M = build_deal(S, "SCHM", amount=50_000_000, draw=20_000_000)
mref, mfac = M["ref"], M["fref"]
LONG = dict(BODY, method="EMI", moratoriumMonths=0, tenorMonths=60, firstDueDate=add_months(TODAY, 1).isoformat())
st, vl = propose(mref, mfac, LONG)
vl = S.must(st, vl, "propose a 60-month DRAFT (the facility's tenor of record)")
last_long = add_months(add_months(TODAY, 1), 59)
S.check("precondition: its last instalment (first + 59 months) is on or before the facility's maturity (released today"
        " + 60 months), so the bound passed at propose", vl["rows"][-1]["dueDate"] == last_long.isoformat()
        and last_long <= add_months(TODAY, 60), (vl["rows"][-1]["dueDate"], last_long))
st, am = call("POST", f"/decision/api/amendments/{mref}/propose",
              {"facilityRef": mfac, "newTenorMonths": 36, "reason": "tenor cut to 36 months"}, actor="rm.user")
am = S.must(st, am, "propose the TENOR amendment (60 -> 36 months)")
RANKS = {"RM_HEAD": 1, "CREDIT_OFFICER": 2}
approver = "credit.officer" if RANKS.get(am["requiredAuthority"], 9) <= 2 else "cro"
S.must(*call("POST", f"/decision/api/amendments/{am['id']}/approve", {"comment": "tenor cut agreed"}, actor=approver),
       "approve the TENOR amendment")
fac36 = next(f for f in call("GET", f"/origination/api/applications/{mref}/facilities")[1] if f["reference"] == mfac)
S.check("precondition: the facility of record's tenor is now 36 months", fac36["tenorMonths"] == 36, fac36["tenorMonths"])
st, b = call("POST", f"{SV}/schedules/{vl['id']}/confirm", actor="loan.checker")
S.check("confirming the 60-month DRAFT now: 409 SCHEDULE_PAST_MATURITY naming the maturity",
        st == 409 and "SCHEDULE_PAST_MATURITY" in msg(b) and add_months(TODAY, 36).isoformat() in msg(b), f"{st} {b}")
S.check("... nothing was activated: no schedule of record, the DRAFT still DRAFT",
        call("GET", f"{SV}/{mref}/facilities/{mfac}/schedule-of-record")[0] == 404
        and next(v for v in call("GET", f"{SV}/{mref}/facilities/{mfac}/schedules")[1]
                 if v["id"] == vl["id"])["status"] == "DRAFT", "")
S.must(*call("POST", f"{SV}/schedules/{vl['id']}/reject", {"reason": "past the facility's maturity"},
             actor="loan.checker"), "reject the 60-month DRAFT")
st, b = propose(mref, mfac, LONG)
S.check("a fresh 60-month proposal is refused first by the tenor of record (409 SCHEDULE_TENOR_EXCEEDS_FACILITY)",
        st == 409 and "SCHEDULE_TENOR_EXCEEDS_FACILITY" in msg(b), f"{st} {b}")
SHORT = dict(BODY, tenorMonths=36)
st, vs = propose(mref, mfac, SHORT)
vs = S.must(st, vs, "propose a 36-month schedule")
S.must(*call("POST", f"{SV}/schedules/{vs['id']}/confirm", actor="loan.checker"), "confirm the 36-month schedule")
drawdown(S, mref, mfac, 10_000_000, "SCHM second tranche")
st, vr = propose(mref, mfac, SHORT)
S.check("a re-cut after a second tranche (30M over the record's 20M, the 10M released since): allowed",
        st == 200 and Decimal(str(vr["principal"])) == Decimal(30_000_000), f"{st} {vr if st != 200 else vr['principal']}")
if st == 200:
    S.must(*call("POST", f"{SV}/schedules/{vr['id']}/reject", {"reason": "probe"}, actor="loan.checker"),
           "reject the re-cut probe")

print("\n== 9. A re-cut that defers nothing is admitted; one that defers is not ==")


def allowance(rate, rec_rows, prop_rows, minor=2):
    """ServicingScheduleService.roundingAllowance for two MONTHLY schedules: one minor unit per row of each counted,
    carried at the periodic rate, rounded up to minor units. requireBounds counts, on each date, the rows of each
    schedule due by that date (the record's from its first row); `rec_rows` / `prop_rows` = whole schedules give the
    round-2 flat allowance, which the per-date one replaced."""
    unit = Decimal(1).scaleb(-minor)
    r = Decimal(str(rate)) / 12

    def acc(n):
        return Decimal(n) if r == 0 else ((1 + r) ** n - 1) / r
    return (unit * (acc(rec_rows) + acc(prop_rows))).quantize(unit, rounding=ROUND_CEILING)


def excess(rec_principal, rec_rows, prop_principal, prop_rows):
    """The largest (proposed - record) scheduled principal on today or any due date from today of either schedule, as
    requireBounds reads it; returns (excess, date)."""
    dates = {TODAY} | {date.fromisoformat(r["dueDate"]) for r in list(rec_rows) + list(prop_rows)
                       if date.fromisoformat(r["dueDate"]) >= TODAY}
    worst = (None, None)
    for t in sorted(dates):
        prop = Decimal(str(prop_principal))
        for r in prop_rows:
            if date.fromisoformat(r["dueDate"]) <= t:
                prop = Decimal(str(r["closing"]))
        rec = Decimal(str(rec_principal))
        for r in rec_rows:
            if date.fromisoformat(r["dueDate"]) <= t:
                rec = Decimal(str(r["closing"]))
        if worst[0] is None or prop - rec > worst[0]:
            worst = (prop - rec, t)
    return worst


def per_date(rate, rec_principal, rec_rows, prop_principal, prop_rows):
    """[(date, excess, allowance on that date)] on today and every due date from today of either schedule, as
    requireBounds reads them: the allowance counts the rows of each schedule due by the date."""
    dates = {TODAY} | {date.fromisoformat(r["dueDate"]) for r in list(rec_rows) + list(prop_rows)
                       if date.fromisoformat(r["dueDate"]) >= TODAY}
    out = []
    for t in sorted(dates):
        prop, j = Decimal(str(prop_principal)), 0
        for r in prop_rows:
            if date.fromisoformat(r["dueDate"]) <= t:
                prop, j = Decimal(str(r["closing"])), j + 1
        rec, k = Decimal(str(rec_principal)), 0
        for r in rec_rows:
            if date.fromisoformat(r["dueDate"]) <= t:
                rec, k = Decimal(str(r["closing"])), k + 1
        out.append((t, prop - rec, allowance(rate, k, j)))
    return out


# (a) The same rate: a level-payment re-cut over a record paid on schedule. Its first instalment is the record's next
# (10 days out), its last the record's last, its period the record's; only the rounding of the re-levelled payment
# differs, and on many rates and tenors it leaves a few paise more principal than the record on some date.
R = build_deal(S, "SCHR")
rref, rfac = R["ref"], R["fref"]
rrate = Decimal(str(call("GET", f"/risk/api/risk/{rref}")[1]["pricing"]["recommendedRate"]))
NEXT = TODAY + timedelta(days=10)
if NEXT.day > 28:                       # no month-end clamping in add_months(NEXT, -k)
    NEXT += timedelta(days=32 - NEXT.day)
P = Decimal(300_000_000)
pick = None
for n in range(24, 61):
    for k in range(1, 13):
        rec_exp = recompute(P, "INR", rrate, "EMI", "MONTHLY", n, 0, add_months(NEXT, -k))
        out = rec_exp[k - 1]["closing"]
        rl_exp = recompute(out, "INR", rrate, "EMI", "MONTHLY", n - k, 0, NEXT)
        ex, on = excess(P, rec_exp, out, rl_exp)
        if ex > 0:
            pick = (n, k, rec_exp, out, rl_exp, ex, on)
            break
    if pick:
        break
S.check(f"precondition: at this deal's rate ({rrate}) a same-terms EMI re-level over a record paid on schedule leaves"
        " more principal than the record on some date (so the exact comparison refused it)", pick is not None, rrate)
if pick:
    n, k, rec_exp, out, rl_exp, ex, on = pick
    dated = per_date(rrate, P, rec_exp, out, rl_exp)
    allow = next(a for t, e, a in dated if t == on)
    over = [(t, e, a) for t, e, a in dated if e > a]
    S.check(f"... by {ex} INR on {on}, within the engine's rounding allowance on that date ({allow} INR), and within"
            " the allowance on every other date too", 0 < ex <= allow and not over, (ex, allow, over[:3]))
    st, vrec = propose(rref, rfac, {"method": "EMI", "frequency": "MONTHLY", "tenorMonths": n, "moratoriumMonths": 0,
                                    "firstDueDate": add_months(NEXT, -k).isoformat()})
    vrec = S.must(st, vrec, f"propose the record ({n} rows, the first {k} month(s) ago)")
    ok, why = rows_equal(vrec["rows"], rec_exp)
    S.check("the record's rows equal the recompute", ok, why)
    S.must(*call("POST", f"{SV}/schedules/{vrec['id']}/confirm", actor="loan.checker"), "confirm the record")
    paid = sum((r["principal"] for r in rec_exp[:k]), Decimal(0))
    repay(S, rref, rfac, float(paid), label=f"instalments 1..{k} paid on schedule")
    st, vrl = propose(rref, rfac, {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": NEXT.isoformat(),
                                   "tenorMonths": n - k, "moratoriumMonths": 0}, actor="credit.ops")
    S.check("the same-rate EMI re-level (same next and last instalment, same period) is admitted: 200",
            st == 200 and vrl.get("status") == "DRAFT", f"{st} {msg(vrl)[:500]}")
    if st == 200:
        S.check("... on the outstanding the record leaves", Decimal(str(vrl["principal"])) == out,
                (vrl["principal"], out))
        ok, why = rows_equal(vrl["rows"], rl_exp)
        S.check("... its rows equal the recompute (the excess is the engine's own rounding)", ok, why)
        st, b = call("POST", f"{SV}/schedules/{vrl['id']}/confirm", actor="loan.checker")
        S.check("... and a second person confirms it (the bounds again at confirm): ACTIVE",
                st == 200 and b["status"] == "ACTIVE", f"{st} {b}")

# (c) The allowance is set per date (integration, after round 2): a 1-month interest-only moratorium on a small balance
# defers that month's principal, which is above the two minor units its first date allows, though under an allowance
# sized by every row of both schedules. INR 100, a 60-month EMI of record, the re-cut with the same first and last due
# dates and period and one month of moratorium.
SM = build_deal(S, "SCHS", amount=50_000_000, draw=100)
smref, smfac = SM["ref"], SM["fref"]
smrate = Decimal(str(call("GET", f"/risk/api/risk/{smref}")[1]["pricing"]["recommendedRate"]))
SMALL = {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": FIRST, "tenorMonths": 60, "moratoriumMonths": 0}
sm_rec = recompute(100, "INR", smrate, "EMI", "MONTHLY", 60, 0, date.fromisoformat(FIRST))
sm_mor = recompute(100, "INR", smrate, "EMI", "MONTHLY", 60, 1, date.fromisoformat(FIRST))
sm_dated = per_date(smrate, 100, sm_rec, 100, sm_mor)
sm_first = next((t, e, a) for t, e, a in sm_dated if t == date.fromisoformat(FIRST))
sm_flat = allowance(smrate, 60, 60)
S.check(f"precondition: at this deal's rate ({smrate}) the 1-month moratorium leaves {sm_first[1]} INR more principal"
        f" than the record on its first due date, above that date's allowance ({sm_first[2]} INR, one record and one"
        f" re-cut row) yet under the flat whole-schedule allowance ({sm_flat} INR) the round-2 rule applied",
        sm_first[1] > sm_first[2] and sm_first[1] <= sm_flat and max(e for _, e, _ in sm_dated) <= sm_flat,
        (sm_first, sm_flat))
st, vsm = propose(smref, smfac, SMALL)
vsm = S.must(st, vsm, "propose the INR 100 60-month EMI of record")
ok, why = rows_equal(vsm["rows"], sm_rec)
S.check("... its rows equal the recompute", ok, why)
S.must(*call("POST", f"{SV}/schedules/{vsm['id']}/confirm", actor="loan.checker"), "confirm the INR 100 record")
n_sm = len(call("GET", f"{SV}/{smref}/facilities/{smfac}/schedules")[1])
st, b = propose(smref, smfac, dict(SMALL, moratoriumMonths=1), actor="credit.ops")
S.check(f"the 1-month moratorium re-cut (same first and last due dates, same period) defers: 409"
        f" SCHEDULE_RECUT_DEFERS on {FIRST}, stating that date's allowance ({sm_first[2]}) and the rows behind it",
        st == 409 and "SCHEDULE_RECUT_DEFERS" in msg(b) and f"on {FIRST}" in msg(b)
        and f"allowance on that date of {sm_first[2]}" in msg(b)
        and "(1 record and 1 re-cut instalments due by then)" in msg(b) and "DEFERRAL" in msg(b), f"{st} {msg(b)[:500]}")
S.check("... and nothing was written", len(call("GET", f"{SV}/{smref}/facilities/{smfac}/schedules")[1]) == n_sm, "")

# (b) A FLOATING facility on a private benchmark: the rate of record moves with the BENCHMARK master.
BCODE = "SVB" + uuid.uuid4().hex[:6].upper()


def set_benchmark(rate, label):
    st, rec = call("POST", "/config/api/masters/BENCHMARK", {"recordKey": BCODE, "jurisdiction": None, "payload": {
        "currency": "INR", "currentRate": rate, "displayName": f"Servicing suite benchmark ({label})"}},
                   actor="config.admin")
    rec = S.must(st, rec, f"BENCHMARK {BCODE} {label}: submit")
    S.must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
           f"BENCHMARK {BCODE} {label}: approve")


def to_floating(r):
    f0 = S.must(*call("GET", f"/origination/api/applications/{r}/facilities"), "SCHF facilities")[0]
    S.must(*call("POST", f"/origination/api/applications/{r}/facilities/{f0['reference']}/rate-type",
                 {"rateType": "FLOATING", "benchmarkCode": BCODE, "spreadBps": 200, "resetFrequencyMonths": 3},
                 actor="rm.user"), "SCHF: FLOATING on the private benchmark")


set_benchmark(0.08, "8%")
F = build_deal(S, "SCHF", structure=to_floating)
fref_, ffac = F["ref"], F["fref"]
BODY_F = {"method": "EMI", "frequency": "MONTHLY", "firstDueDate": FIRST, "tenorMonths": 24, "moratoriumMonths": 0}
st, vf1 = propose(fref_, ffac, BODY_F)
vf1 = S.must(st, vf1, "propose the floating schedule of record")
S.check("its rate is the benchmark + spread (8% + 200bps = 10%), sourced from the benchmark",
        Decimal(str(vf1["annualRate"])) == Decimal("0.1") and vf1["rateSource"].startswith("BENCHMARK:" + BCODE),
        (vf1["annualRate"], vf1["rateSource"]))
S.must(*call("POST", f"{SV}/schedules/{vf1['id']}/confirm", actor="loan.checker"), "confirm the floating record")
set_benchmark(0.095, "9.5%")
new_rate = Decimal("0.115")
nf_exp = recompute(300_000_000, "INR", new_rate, "EMI", "MONTHLY", 24, 0, date.fromisoformat(FIRST))
ex_f, on_f = excess(vf1["principal"], vf1["rows"], 300_000_000, nf_exp)
allow_f = allowance(Decimal("0.1"), 24, 24)
S.check(f"precondition: the same terms at the new rate of record (11.5%) leave {ex_f} INR more principal than the"
        f" record on {on_f}, far above the rounding allowance ({allow_f}): only the rate rule can admit them",
        ex_f is not None and ex_f > allow_f, (ex_f, allow_f))
n_f = len(call("GET", f"{SV}/{fref_}/facilities/{ffac}/schedules")[1])
for label, body in [("a BULLET", dict(BODY_F, method="BULLET")),
                    ("a 3-month moratorium the record does not have", dict(BODY_F, moratoriumMonths=3))]:
    st, b = propose(fref_, ffac, body, actor="credit.ops")
    S.check(f"after the move, {label} at the new rate still defers: 409 SCHEDULE_RECUT_DEFERS, its terms tested at"
            " the record's rate (10%), the rate of record named (11.5%)",
            st == 409 and "SCHEDULE_RECUT_DEFERS" in msg(b) and "tested at the record's rate of 0.1" in msg(b)
            and "moved to 0.115" in msg(b) and "DEFERRAL" in msg(b), f"{st} {msg(b)[:500]}")
S.check("... and neither refusal wrote a version",
        len(call("GET", f"{SV}/{fref_}/facilities/{ffac}/schedules")[1]) == n_f, "")
st, vf2 = propose(fref_, ffac, BODY_F, actor="credit.ops")
S.check("the same terms at the new rate of record (same first, last and period) are admitted: 200",
        st == 200 and vf2.get("status") == "DRAFT", f"{st} {msg(vf2)[:500]}")
if st == 200:
    S.check("... at the rate the server derives now (11.5%), from the benchmark",
            Decimal(str(vf2["annualRate"])) == new_rate and vf2["rateSource"].startswith("BENCHMARK:" + BCODE),
            (vf2["annualRate"], vf2["rateSource"]))
    ok, why = rows_equal(vf2["rows"], nf_exp)
    S.check("... its rows equal the recompute at 11.5%", ok, why)
    st, b = call("POST", f"{SV}/schedules/{vf2['id']}/confirm", actor="loan.checker")
    S.check("... and a second person confirms it: ACTIVE, the 10% record SUPERSEDED",
            st == 200 and b["status"] == "ACTIVE" and {v["versionNo"]: v["status"] for v in call(
                "GET", f"{SV}/{fref_}/facilities/{ffac}/schedules")[1]}.get(vf1["versionNo"]) == "SUPERSEDED",
            f"{st} {b}")

S.finish()
