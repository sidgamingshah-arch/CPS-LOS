#!/usr/bin/env python3
"""
Fail-closed governance posture (G7, REVIEW-ASSESSMENT (i)#6 / P0-2a(1)) — e2e.

The platform's authority resolution FAILS CLOSED on a cold-start directory outage by default:
the shipped GOVERNANCE_POSTURE/rbac record is {failClosed: true}, and ActorDirectory's cold-start
property fallback (helix.rbac.fail-closed-default) defaults to true for the window before that
record is readable. A bank that prefers availability may flip the record to fail-OPEN, but only
through the governed maker-checker change on the master (maker != checker) — never by code.

The outage is SIMULATED (a test-only hook, gated by helix.rbac.simulate-outage-enabled) on the
ACTOR_ROLE directory only, while config-service stays up — so the posture master itself reads
fresh and the posture decision is honoured deterministically.

Order (the default is asserted FIRST, on a fresh stack, before this suite touches anything):
  §1  posture observable; default FAIL-CLOSED; source MASTER; no outage simulated.
  §2  ONLINE (healthy directory): a known actor's role-gated write is unaffected by the posture
      (200), and an unknown actor is refused for the ORDINARY ACTOR_ROLE reason, not the posture.
  §3  simulated ACTOR_ROLE outage: the unknown actor's role-gated write is 403 with an
      RBAC_POSTURE_DENY audit (actorType SYSTEM, posture FAIL_CLOSED, reason DIRECTORY_OUTAGE).
  §4  governed maker-checker flip to FAIL-OPEN (self-approval refused; maker != checker): the
      SAME call is now 200.
  §7  restore the fail-closed baseline (outage cleared, posture FAIL-CLOSED, source MASTER), back
      on the healthy-directory ACTOR_ROLE refusal.
  INVARIANT — the posture decides WHO may act, never a figure: a rated deal's rating and pricing
  of record (GET /risk/api/risk/{ref}: finalGrade, pd, lgd, recommendedRate, raroc) are
  byte-identical across every flip.

§1 needs a stack seeded by a build that ships the fail-closed default. The seeder is absent-only,
so a deployment that already held the old {failClosed:false} record keeps it — flipping a live
install is an operator maker-checker act — and §1 then FAILS, naming that as the cause.
"""
import atexit
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
SUF = str(int(time.time() * 1000))[-7:]
GHOST = f"posture.ghost.{SUF}"     # run-unique: an actor the ACTOR_ROLE directory does not hold
KNOWN = "credit.ops"               # a seeded CREDIT_OPS holder — DISBURSEMENT_REQUEST's role
SEEDED_DESCRIPTION = ("RBAC directory-outage posture: fail-closed (deny) by default;"
                      " fail-open only through a governed maker-checker change")


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def posture():
    st, p = call("GET", "/decision/api/governance/rbac/posture")
    return must(st, p, "posture")


def simulate(enabled):
    st, r = call("POST", "/decision/api/governance/rbac/_simulate-outage", {"enabled": enabled}, actor="ops.admin")
    return must(st, r, "simulate-outage")


def set_posture(fail_closed, description, maker="config.admin", checker="config.checker"):
    """Governed maker-checker flip of GOVERNANCE_POSTURE.rbac + cache-invalidate on decision."""
    st, rec = call("POST", "/config/api/masters/GOVERNANCE_POSTURE",
                   {"recordKey": "rbac", "payload": {"failClosed": fail_closed, "description": description}},
                   actor=maker)
    rec = must(st, rec, "propose posture")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker), "approve posture")
    must(*call("POST", "/decision/api/governance/rbac/cache/invalidate", actor=maker), "invalidate")
    return rec


def drawdown_request(actor):
    """A role-gated write (DISBURSEMENT_REQUEST, CREDIT_OPS): the posture probe."""
    return call("POST", f"/decision/api/disbursement/{REF}/request",
                {"facilityRef": FREF, "amount": 5_000_000, "currency": "INR", "purpose": "posture probe"},
                actor=actor)


def posture_denies_for(actor):
    st, t = call("GET", f"/decision/api/audit/subject?type=Actor&id={actor}")
    t = t if st == 200 and isinstance(t, list) else []
    return [e for e in t if e.get("eventType") == "RBAC_POSTURE_DENY"]


# ---- the figure-of-record invariant ---------------------------------------------------------
def figures_of_record():
    """The rated deal's authoritative figures, read through the risk summary every caller uses."""
    st, rs = call("GET", f"/risk/api/risk/{REF}")
    if st != 200 or not isinstance(rs, dict):
        return st, None
    r, p = rs.get("rating"), rs.get("pricing")
    if not isinstance(r, dict) or not isinstance(p, dict):
        return st, None
    picked = {"finalGrade": r.get("finalGrade"), "pd": r.get("pd"), "lgd": r.get("lgd"),
              "recommendedRate": p.get("recommendedRate"), "raroc": p.get("raroc")}
    # The whole rating + pricing rows too, so "byte-identical" is literal rather than five fields.
    whole = json.dumps({"rating": r, "pricing": p}, sort_keys=True)
    return st, (picked, whole)


BASELINE = None


def assert_invariant(after_what):
    st, snap = figures_of_record()
    check(f"INVARIANT ({after_what}): the risk summary is readable with rating + pricing present",
          st == 200 and snap is not None, f"HTTP {st}")
    if snap is None or BASELINE is None:
        return
    check(f"INVARIANT ({after_what}): finalGrade / pd / lgd / recommendedRate / raroc byte-identical",
          snap[0] == BASELINE[0], f"{BASELINE[0]} -> {snap[0]}")
    check(f"INVARIANT ({after_what}): the rating and pricing rows are byte-identical in full",
          snap[1] == BASELINE[1], "rating/pricing row drifted")


def _safety_net():
    """The stack is shared: never leave it with a simulated outage or a fail-open posture behind,
    even when a must() above aborted the run part-way. Best-effort, silent on success."""
    try:
        st, p = call("GET", "/decision/api/governance/rbac/posture")
        if st != 200 or not isinstance(p, dict):
            return
        if p.get("simulateOutage") is True:
            call("POST", "/decision/api/governance/rbac/_simulate-outage", {"enabled": False}, actor="ops.admin")
        if p.get("failClosed") is False and RESTORE_ON_EXIT:
            print("  NOTE  restoring the fail-closed posture after an aborted run")
            set_posture(True, SEEDED_DESCRIPTION)
    except Exception as e:   # never mask the run's own result
        print(f"  NOTE  posture safety net could not run ({e})")


RESTORE_ON_EXIT = False   # set once THIS run has flipped the posture, so a pre-existing record is left alone
atexit.register(_safety_net)


print("== 0. Setup: a RATED + PRICED deal with a facility and a limit tree ==")
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"Posture Test {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"G7-{SUF}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "cp")
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 300_000_000, "currency": "INR", "tenorMonths": 48, "purpose": "Capex",
    "collateralType": "PROPERTY", "collateralValue": 350_000_000, "secured": True}, actor="rm.user")
REF = must(st, app, "app")["reference"]
st, facs = call("GET", f"/origination/api/applications/{REF}/facilities")
FREF = must(st, facs, "facilities")[0]["reference"]


def _line(v):
    return {"value": v, "sourceDocument": f"posture_{SUF}.pdf", "sourcePage": "P1",
            "coordinates": "tbl1", "confidence": 0.95}


def _period(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": _line(rev), "COGS": _line(cogs), "OPERATING_EXPENSES": _line(opex),
        "DEPRECIATION": _line(rev * 0.04), "INTEREST_EXPENSE": _line(intexp), "TAX": _line(rev * 0.025),
        "TOTAL_ASSETS": _line(ta), "CURRENT_ASSETS": _line(ca), "CASH": _line(cash),
        "CURRENT_LIABILITIES": _line(cl), "SHORT_TERM_DEBT": _line(std), "LONG_TERM_DEBT": _line(ltd),
        "CURRENT_PORTION_LTD": _line(std * 0.4), "NET_WORTH": _line(nw), "CFO": _line(cfo)}}


must(*call("POST", f"/origination/api/applications/{REF}/spread", {"periods": [
    _period("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
    _period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
]}, actor="analyst.user"), "spread")
call("POST", f"/origination/api/applications/{REF}/spread/confirm", actor="credit.officer")
must(*call("POST", f"/risk/api/risk/{REF}/rate", actor="analyst.user"), "rate")
call("POST", f"/risk/api/risk/{REF}/rating/confirm", actor="credit.officer")
must(*call("POST", f"/risk/api/risk/{REF}/capital", actor="risk.officer"), "capital")
must(*call("POST", f"/risk/api/risk/{REF}/pricing", actor="rm.user"), "pricing")
call("POST", f"/limits/api/limits/build/{REF}", actor="credit.ops")
call("POST", f"/decision/api/cps/{REF}/seed", actor="credit.ops")

st0, BASELINE = figures_of_record()
check("non-vacuity: the deal's risk summary answers 200 with a rating AND a pricing of record",
      st0 == 200 and BASELINE is not None, f"HTTP {st0}")
if BASELINE is not None:
    check("non-vacuity: the figures are real values (a grade, a positive PD, a recommended rate)",
          bool(BASELINE[0]["finalGrade"]) and isinstance(BASELINE[0]["pd"], (int, float))
          and BASELINE[0]["pd"] > 0 and isinstance(BASELINE[0]["recommendedRate"], (int, float)),
          str(BASELINE[0]))
else:
    print("  ERROR cannot snapshot the figures of record — the invariant would be vacuous")
    sys.exit(1)


print("\n== 1. Posture is observable; the DEFAULT is FAIL-CLOSED, from the MASTER ==")
p0 = posture()
check("posture endpoint reports the effective posture on this service",
      "failClosed" in p0 and "simulateOutage" in p0 and p0.get("service"), str(p0))
check("default posture is FAIL-CLOSED (seeded GOVERNANCE_POSTURE/rbac failClosed:true) — a FAIL here on a"
      " stack that was not freshly seeded means its live record predates the fail-closed default"
      " (absent-only seeding keeps it; flipping a live install is an operator maker-checker act)",
      p0["failClosed"] is True, str(p0))
check("the default comes from the MASTER (the governed record), not the cold-start property",
      p0.get("source") == "MASTER", str(p0))
check("no outage simulated at baseline", p0["simulateOutage"] is False, str(p0))
assert_invariant("§1 baseline")


print("\n== 2. ONLINE (healthy directory): known actors are unaffected by the posture ==")
st, d_known = drawdown_request(KNOWN)
check(f"{KNOWN} (CREDIT_OPS) makes the role-gated write under FAIL-CLOSED with a healthy directory (200)",
      st == 200 and isinstance(d_known, dict) and d_known.get("status") == "DRAFT", f"{st} {d_known}")
st, body = drawdown_request(GHOST)
check("an unknown actor is refused for the ORDINARY ACTOR_ROLE reason (403), not the posture",
      st == 403 and "ACTOR_ROLE" in str(body) and "FAIL-CLOSED" not in str(body).upper(),
      f"{st} {str(body)[:200]}")
check("...and no posture deny was stamped for it (the directory answered)",
      posture_denies_for(GHOST) == [], str(posture_denies_for(GHOST)))
assert_invariant("§2 online")


print("\n== 3. Simulated ACTOR_ROLE outage under FAIL-CLOSED: the unknown actor is DENIED ==")
simulate(True)
p1 = posture()
check("outage simulated", p1["simulateOutage"] is True, str(p1))
check("posture still readable during the simulated ACTOR_ROLE outage, and still FAIL-CLOSED",
      p1["failClosed"] is True and p1.get("source") == "MASTER", str(p1))
st, body = drawdown_request(GHOST)
check("unknown actor's role-gated write is 403 under FAIL-CLOSED + outage", st == 403, f"{st} {body}")
check("...and the 403 names the FAIL-CLOSED posture (not the ordinary ACTOR_ROLE refusal)",
      "FAIL-CLOSED" in str(body).upper(), str(body)[:200])
deny = posture_denies_for(GHOST)
check("an RBAC_POSTURE_DENY audit event was written for that actor", len(deny) >= 1, f"{len(deny)} events")
check("the deny event is SYSTEM and records posture FAIL_CLOSED + reason DIRECTORY_OUTAGE",
      any((e.get("detail") or {}).get("posture") == "FAIL_CLOSED"
          and (e.get("detail") or {}).get("reason") == "DIRECTORY_OUTAGE"
          and e.get("actorType") == "SYSTEM" for e in deny),
      str([(e.get("actorType"), e.get("detail")) for e in deny[:2]]))
st, body = drawdown_request(KNOWN)
check(f"a fail-closed outage denies {KNOWN} too — the directory cannot vouch for anyone (403)",
      st == 403 and "FAIL-CLOSED" in str(body).upper(), f"{st} {str(body)[:200]}")
assert_invariant("§3 outage, fail-closed")


print("\n== 4. Governed maker-checker flip to FAIL-OPEN: the SAME call is now 200 ==")
st, rec = call("POST", "/config/api/masters/GOVERNANCE_POSTURE",
               {"recordKey": "rbac", "payload": {"failClosed": False, "description": "e2e posture flip"}},
               actor="config.admin")
rec = must(st, rec, "propose the fail-open posture")
RESTORE_ON_EXIT = True
st, body = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.admin")
check("the maker cannot approve its own posture change (maker != checker) -> 403", st == 403, f"{st} {body}")
must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
     "approve the fail-open posture as a different checker")
must(*call("POST", "/decision/api/governance/rbac/cache/invalidate", actor="config.admin"), "invalidate")
p2 = posture()
check("posture flipped to FAIL-OPEN via the master", p2["failClosed"] is False, str(p2))
check("posture source is the MASTER (governed)", p2.get("source") == "MASTER", str(p2))
check("the ACTOR_ROLE outage is still simulated (only the posture changed)", p2["simulateOutage"] is True, str(p2))
st, d = drawdown_request(GHOST)
check("the SAME unknown-actor call succeeds under FAIL-OPEN + outage (200)", st == 200, f"{st} {d}")
assert_invariant("§4 outage, fail-open")


print("\n== 7. Restore: outage cleared, the FAIL-CLOSED baseline back ==")
simulate(False)
set_posture(True, SEEDED_DESCRIPTION)
p3 = posture()
check("posture restored to FAIL-CLOSED", p3["failClosed"] is True, str(p3))
check("restored posture comes from the MASTER", p3.get("source") == "MASTER", str(p3))
check("outage simulation cleared", p3["simulateOutage"] is False, str(p3))
# With a HEALTHY directory again, the unknown actor is denied for the ORDINARY reason (ACTOR_ROLE),
# not the posture — proving we are back on the e2e_rbac baseline.
st, body = drawdown_request(GHOST)
check("healthy directory denies the unknown actor for the ordinary ACTOR_ROLE reason (403)",
      st == 403 and "ACTOR_ROLE" in str(body), f"{st} {str(body)[:160]}")
assert_invariant("§7 restored")


print(f"\n== governance posture (G7) e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
