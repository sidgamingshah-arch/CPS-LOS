#!/usr/bin/env python3
"""
Fail-closed governance posture (G7, REVIEW-ASSESSMENT (i)#6 / P0-2a(1)) — e2e.

The platform's authority resolution FAILS CLOSED on a cold-start directory outage by default:
the shipped GOVERNANCE_POSTURE/rbac record is {failClosed: true}, and ActorDirectory's cold-start
property fallback (helix.rbac.fail-closed-default) defaults to true for the window before that
record is readable. A bank that prefers availability may flip the record to fail-OPEN, but only
through the governed maker-checker change on the master (maker != checker, each a named human
holding ACCESS_ADMIN) — never by code, never by a header-less request.

The outage is SIMULATED (a test-only hook, gated by helix.rbac.simulate-outage-enabled) on the
ACTOR_ROLE directory only, while config-service stays up — so the posture master itself reads
fresh and the posture decision is honoured deterministically.

Order (the default is asserted FIRST, on a fresh stack, before this suite touches anything):
  §1  posture observable; default FAIL-CLOSED; source MASTER; no outage simulated.
  §2  ONLINE (healthy directory): a known actor's role-gated write is unaffected by the posture
      (200), and an unknown actor is refused for the ORDINARY ACTOR_ROLE reason, not the posture.
  §3  simulated ACTOR_ROLE outage: the unknown actor's role-gated write is 403 with an
      RBAC_POSTURE_DENY audit (actorType SYSTEM, posture FAIL_CLOSED, reason DIRECTORY_OUTAGE).
  §1b the posture master is a GOVERNANCE CONTROL, and so are its three siblings (ACTOR_ROLE,
      ACTION_ROLE, ASSIGNMENT_POOL — each decides who may act): a write with no X-Actor is 400 (it
      used to be attributed to master.maker / master.checker), an invisible-only X-Actor is 400, and
      the maker AND the checker (approve and reject alike) must each be a named human holding
      ACCESS_ADMIN — the old default names, an actor the directory does not hold, a role holder
      without ACCESS_ADMIN, a system principal and an AI_AGENT (even one holding ACCESS_ADMIN) are
      403, leaving no record. Nobody is maker or checker of their OWN ACTOR_ROLE record (403), and
      the maker is re-verified at approval: a pending change whose maker lost ACCESS_ADMIN is 409
      and stays rejectable. Non-vacuity: config.admin / config.checker hold ACCESS_ADMIN, and
      their proposal / decision is 200. P0-3c: an identity whose ACTOR_ROLE record DECLARES
      principalKind SERVICE or AI_AGENT, holding ACCESS_ADMIN, is 403 as maker and as checker (naming
      the declared kind), and a maker re-declared SERVICE after proposing is 409 at approval.
  §4  governed maker-checker flip to FAIL-OPEN (self-approval refused; maker != checker; both
      ACCESS_ADMIN holders): the SAME call is now 200.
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
    """actor=None sends NO X-Actor header at all (the header-less probes of §1b)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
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


print("\n== 1b. GOVERNANCE_POSTURE (and its siblings) are GOVERNANCE CONTROLS: named ACCESS_ADMIN holders only ==")
# The round's promise is "fail-open only through a governed maker-checker change". The generic master
# path checked only maker != checker, refused no system or AI principal, and DEFAULTED a missing X-Actor
# to master.maker / master.checker — so two header-less requests flipped the posture, and the live
# fail-open flip was approved by config.admin / config.checker, two names the ACTOR_ROLE master did not
# hold. config-service's GovernanceControlAuthority now requires a named human holding ACCESS_ADMIN on
# BOTH sides of GOVERNANCE_POSTURE, ACTOR_ROLE, ACTION_ROLE and ASSIGNMENT_POOL, and the defaults are gone.
ACCESS_ROLE = "ACCESS_ADMIN"
NBSP_SHY = "\u00a0\u00ad"                     # an X-Actor of nothing but invisible characters
AI_ADMIN = f"posture.ai.{SUF}"                # an AI agent that ALSO holds ACCESS_ADMIN
ADMIN3 = f"posture.admin.{SUF}"               # a third, run-unique access admin
GRANTEE = f"posture.grantee.{SUF}"            # an inert grantee nobody logs in as
PROBE_POOL = f"POSTURE_PROBE_{SUF}"           # an inert queue no workflow stage names
PROBE_ACTION = f"posture-probe-{SUF}"         # an inert ACTION_ROLE key no ProtectedAction has
PROBE_BODY = {"recordKey": "rbac", "payload": {
    "failClosed": True, "description": "governance-gate probe (proposes the baseline; must never go ACTIVE)"}}


PROBE_IDS = []                                # every record this section caused, for the exit cleanup


def probe(method, path, body=None, actor=None):
    """A call whose 200 would leave a record behind: remember its id so the exit cleanup can reject it."""
    st, b = call(method, path, body, actor=actor)
    if st == 200 and isinstance(b, dict) and b.get("id") is not None:
        PROBE_IDS.append(b["id"])
    elif st == 200 and isinstance(b, list):
        PROBE_IDS.extend(r["id"] for r in b if isinstance(r, dict) and r.get("id") is not None)
    return st, b


def pending_of(mtype, key):
    st, q = call("GET", "/config/api/masters/queue/pending")
    q = q if st == 200 and isinstance(q, list) else []
    return [r for r in q if r.get("masterType") == mtype and r.get("recordKey") == key]


def history_of(mtype, key):
    st, h = call("GET", f"/config/api/masters/{mtype}/{key}/history")
    return h if st == 200 and isinstance(h, list) else []


def roles_of(actor):
    st, r = call("GET", f"/config/api/masters/ACTOR_ROLE/{actor}")
    return (r.get("payload") or {}).get("roles") or [] if st == 200 and isinstance(r, dict) else None


def grant(actor, roles, display):
    """A governed ACTOR_ROLE change: ACCESS_ADMIN maker -> a DIFFERENT ACCESS_ADMIN checker."""
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": actor, "jurisdiction": None, "payload": {"displayName": display, "roles": roles}},
                   actor="config.admin")
    rec = must(st, rec, f"governed ACTOR_ROLE submit for {actor}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
                f"governed ACTOR_ROLE approve for {actor}")


def _reject_leftovers():
    """Never leave a probe PENDING on the shared stack — an old build ACCEPTS what this section refuses,
    and a run that aborts part-way must not leave its own proposal in the queue. Only ids this run
    created are touched."""
    try:
        st, q = call("GET", "/config/api/masters/queue/pending")
        live = {r.get("id") for r in (q if st == 200 and isinstance(q, list) else [])}
        for rid in PROBE_IDS:
            if rid in live:
                call("POST", f"/config/api/masters/records/{rid}/reject?comment=probe-cleanup", actor="config.checker")
    except Exception as e:   # never mask the run's own result
        print(f"  NOTE  probe cleanup could not run ({e})")


atexit.register(_reject_leftovers)

# Non-vacuity: the 200s below come from the ROLE, not from the gate being absent.
check("non-vacuity: config.admin holds ACCESS_ADMIN in the ACTOR_ROLE master (the seeded governed maker)",
      ACCESS_ROLE in (roles_of("config.admin") or []), str(roles_of("config.admin")))
check("non-vacuity: config.checker holds ACCESS_ADMIN in the ACTOR_ROLE master (the seeded governed checker)",
      ACCESS_ROLE in (roles_of("config.checker") or []), str(roles_of("config.checker")))
check("the old header defaults are names the directory does not hold (master.maker / master.checker -> 404)",
      roles_of("master.maker") is None and roles_of("master.checker") is None,
      f"{roles_of('master.maker')} {roles_of('master.checker')}")

hist0 = history_of("GOVERNANCE_POSTURE", "rbac")
pend0 = pending_of("GOVERNANCE_POSTURE", "rbac")

# (a) MAKER side. A missing X-Actor is 400 — it used to be attributed to master.maker.
st, b = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor=None)
check("POST /config/api/masters/GOVERNANCE_POSTURE with no X-Actor -> 400 (was a PENDING record by master.maker)",
      st == 400, f"{st} {str(b)[:200]}")
st, b = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor=NBSP_SHY)
check("...and an X-Actor of only invisible characters -> 400 (it names nobody)", st == 400, f"{st} {str(b)[:200]}")
st, b = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE/bulk", [PROBE_BODY], actor=None)
check("...and the spreadsheet path (bulk) with no X-Actor -> 400", st == 400, f"{st} {str(b)[:200]}")

grant(AI_ADMIN, ["AI_AGENT", ACCESS_ROLE], f"Posture AI agent {SUF}")
for who, what in (("master.maker", "the old header default"), (GHOST, "an actor the directory does not hold"),
                  (KNOWN, "a CREDIT_OPS holder without ACCESS_ADMIN"), ("system.config", "a system principal"),
                  (AI_ADMIN, "an AI_AGENT, even one holding ACCESS_ADMIN")):
    st, b = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor=who)
    check(f"{what} ({who}) cannot propose a posture change -> 403", st == 403, f"{st} {str(b)[:220]}")
st, b = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor=GHOST)
check("...the role refusal names ACCESS_ADMIN and the ACTOR_ROLE master (it says what to fix)",
      st == 403 and ACCESS_ROLE in str(b) and "ACTOR_ROLE" in str(b), str(b)[:220])
st, b = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor=AI_ADMIN)
check("...and the AI refusal names AI_AGENT (the role does not buy an agent the change)",
      st == 403 and "AI_AGENT" in str(b), str(b)[:220])

# The SIBLINGS: each decides who may act, each refuses the same ungoverned maker. Inert keys throughout.
for mtype, body in (
        ("ACTOR_ROLE", {"recordKey": GRANTEE, "payload": {"displayName": "probe", "roles": ["CREDIT_HEAD"]}}),
        ("ACTION_ROLE", {"recordKey": PROBE_ACTION, "payload": {"roles": ["COMPLIANCE"], "description": "probe"}}),
        ("ASSIGNMENT_POOL", {"recordKey": PROBE_POOL, "payload": {"members": [GHOST], "strategy": "ROUND_ROBIN"}})):
    st, b = probe("POST", f"/config/api/masters/{mtype}", body, actor=None)
    check(f"{mtype}: no X-Actor -> 400", st == 400, f"{st} {str(b)[:160]}")
    st, b = probe("POST", f"/config/api/masters/{mtype}", body, actor="master.maker")
    check(f"{mtype}: an ungoverned maker (master.maker) -> 403 naming ACCESS_ADMIN",
          st == 403 and ACCESS_ROLE in str(b), f"{st} {str(b)[:200]}")
    key = body["recordKey"]
    check(f"{mtype}: the refusals left nothing behind (no pending row, no history for {key})",
          pending_of(mtype, key) == [] and history_of(mtype, key) == [], str(pending_of(mtype, key)))

check("no refused submit left a GOVERNANCE_POSTURE record (history and pending queue unchanged)",
      history_of("GOVERNANCE_POSTURE", "rbac") == hist0 and pending_of("GOVERNANCE_POSTURE", "rbac") == pend0,
      f"history {len(hist0)} -> {len(history_of('GOVERNANCE_POSTURE', 'rbac'))}")

# (b) CHECKER side: a governed maker proposes; no ungoverned principal can approve OR reject it.
st, prop = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor="config.admin")
prop = must(st, prop, "a governed maker (config.admin, ACCESS_ADMIN) proposes a posture change")
check("a governed maker's proposal is accepted -> PENDING_APPROVAL (non-vacuity for every 403 above)",
      prop.get("status") == "PENDING_APPROVAL" and prop.get("maker") == "config.admin", str(prop))
PID = prop["id"]
st, b = call("POST", f"/config/api/masters/records/{PID}/approve", actor=None)
check("approve with no X-Actor -> 400 (was approved as master.checker)", st == 400, f"{st} {str(b)[:200]}")
st, b = call("POST", f"/config/api/masters/records/{PID}/reject", actor=None)
check("reject with no X-Actor -> 400", st == 400, f"{st} {str(b)[:200]}")
for who, what in (("master.checker", "the old header default"), (GHOST, "an actor the directory does not hold"),
                  ("credit.officer", "a CREDIT_OFFICER without ACCESS_ADMIN"), ("engine", "a system principal"),
                  (AI_ADMIN, "an AI_AGENT holding ACCESS_ADMIN")):
    st, b = call("POST", f"/config/api/masters/records/{PID}/approve", actor=who)
    check(f"approve of a GOVERNANCE_POSTURE record by {what} ({who}) -> 403", st == 403, f"{st} {str(b)[:220]}")
st, b = call("POST", f"/config/api/masters/records/{PID}/reject", actor="master.checker")
check("...and an ungoverned principal cannot REJECT it either -> 403", st == 403, f"{st} {str(b)[:200]}")
row = next((r for r in history_of("GOVERNANCE_POSTURE", "rbac") if r.get("id") == PID), {})
check("after every refused decision the probe is still PENDING_APPROVAL with no checker",
      row.get("status") == "PENDING_APPROVAL" and not row.get("checker"), str(row))
pz = posture()
check("the effective posture is untouched by the refused decisions (still FAIL-CLOSED, from the MASTER)",
      pz["failClosed"] is True and pz.get("source") == "MASTER", str(pz))
st, rej = call("POST", f"/config/api/masters/records/{PID}/reject?comment=governance-gate-probe",
               actor="config.checker")
check("a governed checker (config.checker, ACCESS_ADMIN) can decide it -> REJECTED",
      st == 200 and (rej or {}).get("status") == "REJECTED" and (rej or {}).get("checker") == "config.checker",
      f"{st} {rej}")

# (c) NOBODY IS MAKER OR CHECKER OF THEIR OWN ACCESS.
grant(ADMIN3, [ACCESS_ROLE], f"Posture access admin {SUF}")
check("a governed grant gives a third principal ACCESS_ADMIN (ACCESS_ADMIN maker -> ACCESS_ADMIN checker)",
      ACCESS_ROLE in (roles_of(ADMIN3) or []), str(roles_of(ADMIN3)))
st, b = probe("POST", "/config/api/masters/ACTOR_ROLE",
              {"recordKey": ADMIN3, "payload": {"displayName": "self-edit", "roles": [ACCESS_ROLE, "CREDIT_HEAD"]}},
              actor=ADMIN3)
check("an access admin cannot PROPOSE a change to their own ACTOR_ROLE record -> 403", st == 403, f"{st} {str(b)[:200]}")
st, own = probe("POST", "/config/api/masters/ACTOR_ROLE",
                {"recordKey": ADMIN3, "payload": {"displayName": f"Posture access admin {SUF} (renamed)",
                                                  "roles": [ACCESS_ROLE]}}, actor="config.admin")
own = must(st, own, "config.admin proposes a change to ADMIN3's own record")
st, b = call("POST", f"/config/api/masters/records/{own['id']}/approve", actor=ADMIN3)
check("...nor APPROVE a change to their own ACTOR_ROLE record, though they hold ACCESS_ADMIN -> 403",
      st == 403 and "OWN" in str(b).upper(), f"{st} {str(b)[:200]}")
must(*call("POST", f"/config/api/masters/records/{own['id']}/approve", actor="config.checker"),
     "a different governed checker approves the change to ADMIN3's record")

# (d) THE MAKER IS RE-VERIFIED AT APPROVAL: a pending change whose maker lost the role cannot go ACTIVE.
st, pool = probe("POST", "/config/api/masters/ASSIGNMENT_POOL",
                 {"recordKey": PROBE_POOL, "payload": {"members": [GHOST], "strategy": "ROUND_ROBIN",
                                                       "description": "governance-gate probe"}}, actor=ADMIN3)
pool = must(st, pool, "ADMIN3 (ACCESS_ADMIN) proposes an inert pool")
grant(ADMIN3, [], f"Posture access admin {SUF} (revoked)")
check("ADMIN3's ACCESS_ADMIN is revoked through the governed path", roles_of(ADMIN3) == [], str(roles_of(ADMIN3)))
st, b = call("POST", f"/config/api/masters/records/{pool['id']}/approve", actor="config.checker")
check("approving a pending ASSIGNMENT_POOL change whose maker no longer holds ACCESS_ADMIN -> 409 naming the maker",
      st == 409 and ADMIN3 in str(b), f"{st} {str(b)[:220]}")
st, rj = call("POST", f"/config/api/masters/records/{pool['id']}/reject?comment=maker-lost-role",
              actor="config.checker")
check("...and a governed checker can still REJECT it, so the queue cannot wedge",
      st == 200 and (rj or {}).get("status") == "REJECTED", f"{st} {rj}")
st, _ = call("GET", f"/config/api/masters/ASSIGNMENT_POOL/{PROBE_POOL}")
check("the probe pool never became ACTIVE (404)", st == 404, f"HTTP {st}")

# (e) P0-3c — A DECLARED principalKind. The gate refused a non-human only by the system-principal NAME rule
# and the AI_AGENT role, so an identity whose ACTOR_ROLE record DECLARES principalKind SERVICE (an
# integration with an ordinary dotted name) or AI_AGENT, holding ACCESS_ADMIN, could make and check
# governance-control changes. Now the declared kind is refused on both sides (403 naming it), and a maker
# re-declared non-human after proposing is re-verified at approval (409).
SVC_ADMIN = f"posture.feed.{SUF}"              # declared SERVICE, holds ACCESS_ADMIN
AID_ADMIN = f"posture.agent.{SUF}"             # declared AI_AGENT, holds ACCESS_ADMIN (no AI_AGENT role)
ADMIN4 = f"posture.admin4.{SUF}"               # a human access admin, later re-declared SERVICE
PROBE_POOL2 = f"POSTURE_PROBE2_{SUF}"


def grant_kind(actor, roles, display, kind):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": actor, "jurisdiction": None,
                    "payload": {"displayName": display, "roles": roles, "principalKind": kind}}, actor="config.admin")
    rec = must(st, rec, f"governed ACTOR_ROLE submit for {actor} ({kind})")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
                f"governed ACTOR_ROLE approve for {actor} ({kind})")


grant_kind(SVC_ADMIN, [ACCESS_ROLE], f"Posture feed {SUF}", "SERVICE")
grant_kind(AID_ADMIN, [ACCESS_ROLE], f"Posture agent {SUF}", "AI_AGENT")
try:
    check("non-vacuity: both declared probes hold ACCESS_ADMIN (the role gate alone would admit them)",
          ACCESS_ROLE in (roles_of(SVC_ADMIN) or []) and ACCESS_ROLE in (roles_of(AID_ADMIN) or []),
          f"{roles_of(SVC_ADMIN)} {roles_of(AID_ADMIN)}")
    for who, kind in ((SVC_ADMIN, "SERVICE"), (AID_ADMIN, "AI_AGENT")):
        st, b = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor=who)
        check(f"P0-3c: an identity DECLARED principalKind {kind} holding ACCESS_ADMIN cannot propose a posture"
              f" change -> 403 naming the declared kind (the old gate read only the name and the role)",
              st == 403 and f"principalKind {kind}" in str(b), f"{st} {str(b)[:220]}")
        st, b = probe("POST", "/config/api/masters/ACTOR_ROLE",
                      {"recordKey": GRANTEE, "payload": {"displayName": "probe", "roles": ["CREDIT_HEAD"]}}, actor=who)
        check(f"P0-3c: ...nor propose an ACTOR_ROLE grant (declared {kind}) -> 403",
              st == 403 and f"principalKind {kind}" in str(b), f"{st} {str(b)[:220]}")
    st, prop2 = probe("POST", "/config/api/masters/GOVERNANCE_POSTURE", PROBE_BODY, actor="config.admin")
    prop2 = must(st, prop2, "a governed maker proposes a posture change for the declared-kind checker probes")
    for who, kind, verb in ((SVC_ADMIN, "SERVICE", "approve"), (AID_ADMIN, "AI_AGENT", "reject")):
        st, b = call("POST", f"/config/api/masters/records/{prop2['id']}/{verb}", actor=who)
        check(f"P0-3c: an identity DECLARED principalKind {kind} holding ACCESS_ADMIN cannot {verb.upper()} it"
              f" -> 403 naming the declared kind", st == 403 and f"principalKind {kind}" in str(b),
              f"{st} {str(b)[:220]}")
    row2 = next((r for r in history_of("GOVERNANCE_POSTURE", "rbac") if r.get("id") == prop2["id"]), {})
    check("P0-3c: ...the probe is still PENDING_APPROVAL with no checker",
          row2.get("status") == "PENDING_APPROVAL" and not row2.get("checker"), str(row2))
    call("POST", f"/config/api/masters/records/{prop2['id']}/reject?comment=declared-kind-probe",
         actor="config.checker")

    # The maker is re-verified at approval: re-declared SERVICE after proposing, it cannot see its change go ACTIVE.
    grant(ADMIN4, [ACCESS_ROLE], f"Posture access admin4 {SUF}")
    st, pool2 = probe("POST", "/config/api/masters/ASSIGNMENT_POOL",
                      {"recordKey": PROBE_POOL2, "payload": {"members": [GHOST], "strategy": "ROUND_ROBIN",
                                                             "description": "declared-kind probe"}}, actor=ADMIN4)
    pool2 = must(st, pool2, "ADMIN4 (a human ACCESS_ADMIN) proposes an inert pool")
    grant_kind(ADMIN4, [ACCESS_ROLE], f"Posture access admin4 {SUF} (now a feed)", "SERVICE")
    st, b = call("POST", f"/config/api/masters/records/{pool2['id']}/approve", actor="config.checker")
    check("P0-3c: approving a pending change whose maker is now DECLARED principalKind SERVICE (still holding"
          " ACCESS_ADMIN) -> 409 naming the maker and the declared kind",
          st == 409 and ADMIN4 in str(b) and "principalKind SERVICE" in str(b), f"{st} {str(b)[:220]}")
    st, rj2 = call("POST", f"/config/api/masters/records/{pool2['id']}/reject?comment=maker-declared-service",
                   actor="config.checker")
    check("P0-3c: ...and a governed checker can still REJECT it",
          st == 200 and (rj2 or {}).get("status") == "REJECTED", f"{st} {rj2}")
finally:
    # Hygiene: no probe keeps ACCESS_ADMIN once it has served.
    for who in (SVC_ADMIN, AID_ADMIN, ADMIN4):
        try:
            grant(who, [], f"Posture probe {SUF} (retired)")
        except SystemExit:
            print(f"  NOTE  could not retire {who}")
assert_invariant("§1b governance-control gate")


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
