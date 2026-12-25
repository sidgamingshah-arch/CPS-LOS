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
  §5  a REAL config-service outage (configUnreachable: the posture unreadable too) after the posture
      was read — KNOWN-DEFECTS refute minor 5: (a) decision, an invalidate during the outage keeps the
      LAST-KNOWN governed posture (MASTER_LAST_KNOWN) and it decides (200, not the property's 403);
      (b) workflow, the requireRole path after a single ordinary directory read: an empty-role actor's
      re-read EXPIRES the directory (the stale snapshot refuses it by role, 403); once an explicit
      invalidate has dropped it, that earlier read had also read the posture, so the governed
      fail-open record decides (200 BLOCKED); (c) a genuine cold start (nothing ever read) — the
      deployment property decides (PROPERTY_FALLBACK, 403 FAIL-CLOSED + RBAC_POSTURE_DENY on
      workflow-service, a known actor refused too).
  §7  restore the fail-closed baseline (outage cleared, posture FAIL-CLOSED, source MASTER), back
      on the healthy-directory ACTOR_ROLE refusal.
  §8  the DEPLOYMENT posture behind the DEMO ENVIRONMENT banner (KNOWN-DEFECTS refute minor 12):
      the banner used to hide whenever the gateway reported securityMode oidc / ldap — the gateway's
      own property, which needs no identity provider. GET /auth/mode now reports identityProvider
      {configured, enforced, probe, reason}; the banner hides only when both hold. Two PRIVATE
      gateways on OS-assigned ports (every route dead, config-service a local stub): (a) oidc with no
      jwk-set-uri / issuer-uri -> configured false, no probe run, banner kept; (b) oidc naming a JWKS
      -> configured, and enforced ONLY while config-service refuses a token-less read (stub 401);
      a stub answering 200, or none at all, keeps the banner.
  INVARIANT — the posture decides WHO may act, never a figure: a rated deal's rating and pricing
  of record (GET /risk/api/risk/{ref}: finalGrade, pd, lgd, recommendedRate, raroc) are
  byte-identical across every flip.

§1 needs a stack seeded by a build that ships the fail-closed default. The seeder is absent-only,
so a deployment that already held the old {failClosed:false} record keeps it — flipping a live
install is an operator maker-checker act — and §1 then FAILS, naming that as the cause.
§8 needs gateway-service/target/gateway-service.jar from the same build; it never binds a fixed port.
"""
import atexit
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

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
        # Both simulated outages (ACTOR_ROLE-only and the whole config-service) on every service §5 touches.
        for svc in ("workflow", "decision"):
            st, ps = call("GET", f"/{svc}/api/governance/rbac/posture")
            if st == 200 and isinstance(ps, dict) and (ps.get("simulateOutage") or ps.get("simulateConfigUnreachable")):
                call("POST", f"/{svc}/api/governance/rbac/_simulate-outage", {"enabled": False}, actor="ops.admin")
        st, p = call("GET", "/decision/api/governance/rbac/posture")
        if st != 200 or not isinstance(p, dict):
            return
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


print("\n== 5. A REAL config-service outage after the posture was read: the GOVERNED posture decides ==")
# KNOWN-DEFECTS refute minor 5. The posture record was read only on the cold-start branch and
# ActorDirectory.invalidate() dropped it with the directory, so in a real outage (config-service down:
# the posture unreadable too) anything that invalidated the cache — the per-service cache endpoint, or
# WorkflowEngine.requireRole re-reading for an empty-role actor — handed the decision to the deployment
# property (helix.rbac.fail-closed-default), and the governed record never decided. Now the posture is
# read WITH every directory fetch, an invalidate EXPIRES it (the last-known governed posture still
# answers when the re-read fails), and the property decides only when nothing was ever read.
# The governed record is FAIL-OPEN here (§4) while the property is the shipped fail-closed default, so
# WHICH ONE decided is visible in the outcome (200 vs 403), not only in a label.
# configUnreachable makes every config read the directory makes FAIL inside its try block (the posture's
# included) — the real failure branches run; coldStart first returns the directory to its boot state.
WF = "/workflow/api/governance/rbac"


def simulate_on(base, enabled, unreachable=False, cold=False):
    st, r = call("POST", f"{base}/_simulate-outage",
                 {"enabled": enabled, "configUnreachable": unreachable, "coldStart": cold}, actor="ops.admin")
    return must(st, r, f"simulate-outage on {base}")


def posture_on(base):
    st, p = call("GET", f"{base}/posture")
    return must(st, p, f"posture on {base}")


def wf_posture_denies_for(actor):
    st, t = call("GET", f"/workflow/api/audit/subject?type=Actor&id={actor}")
    t = t if st == 200 and isinstance(t, list) else []
    return [e for e in t if e.get("eventType") == "RBAC_POSTURE_DENY"]


# (a) decision-service, the explicit cache-invalidate path.
r = simulate_on("/decision/api/governance/rbac", True, unreachable=True)
check("(a) the full config-service outage is simulated on decision-service (directory AND posture unreadable)",
      r.get("simulateConfigUnreachable") is True and r.get("simulateOutage") is True, str(r))
must(*call("POST", "/decision/api/governance/rbac/cache/invalidate", actor="config.admin"),
     "invalidate decision's cache DURING the outage")
pa = posture()
check("(a) after an invalidate during the outage the posture is still the GOVERNED record, as last read"
      " (FAIL-OPEN, source MASTER_LAST_KNOWN) — the invalidate used to drop it and hand the decision to the"
      " deployment property", pa.get("failClosed") is False and pa.get("source") == "MASTER_LAST_KNOWN"
      and pa.get("postureReadAt"), str(pa))
check("(a) ...and the deployment property it did NOT defer to is the shipped fail-closed default",
      pa.get("propertyDefault") is True, str(pa))
deny_a0 = len(posture_denies_for(GHOST))
st, d = drawdown_request(GHOST)
check("(a) the unknown actor's role-gated write is decided by the last-known GOVERNED fail-open posture (200),"
      " not by the fail-closed property (it was 403 RBAC_POSTURE_DENY)", st == 200, f"{st} {str(d)[:200]}")
check("(a) ...and no posture deny was stamped for it", len(posture_denies_for(GHOST)) == deny_a0,
      f"{deny_a0} -> {len(posture_denies_for(GHOST))}")
simulate_on("/decision/api/governance/rbac", True)          # back to §4's ACTOR_ROLE-only outage
assert_invariant("§5a decision outage + invalidate")

# (b) workflow-service, the requireRole path: a principal the directory holds NO record for makes the
# engine re-read once (expiring the snapshot, never dropping it). With config-service down, that re-read finds
# nothing and the stale snapshot answers; after an explicit invalidate drops it, the posture decides.
must(*call("POST", "/workflow/api/workflow/instances",
           {"applicationReference": REF, "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE"}, actor="rm.user"),
     "materialise the posture deal's workflow instance")


def pending_stage():
    v = must(*call("GET", f"/workflow/api/workflow/instances/{REF}"), "view the posture deal's workflow")
    keys = [s["stageKey"] for s in v.get("stages", []) if s.get("status") == "PENDING"]
    return keys[-1] if keys else None


STAGE = pending_stage()
check("non-vacuity: the posture deal's workflow has a PENDING stage to block", STAGE is not None, str(STAGE))
BLOCK = f"/workflow/api/workflow/instances/{REF}/stages/{STAGE}"
r = simulate_on(WF, False, cold=True)
check("(b) workflow-service's directory is back at its boot state (nothing read) with config-service reachable",
      r.get("coldStart") is True and r.get("simulateConfigUnreachable") is False, str(r))
st, pk = call("GET", f"{WF}/principal?actor={KNOWN}")
check(f"(b) an ordinary directory read on workflow-service ({KNOWN} -> HUMAN) — the only read before the outage",
      st == 200 and (pk or {}).get("principalKind") == "HUMAN", f"{st} {pk}")
simulate_on(WF, False, unreachable=True)
pb = posture_on(WF)
check("(b) the directory read ALSO read the governed posture: with config-service now unreachable the"
      " posture is the governed FAIL-OPEN record (source MASTER / MASTER_LAST_KNOWN), not the property",
      pb.get("failClosed") is False and pb.get("source") in ("MASTER", "MASTER_LAST_KNOWN")
      and pb.get("postureReadAt"), str(pb))
deny_b0 = len(wf_posture_denies_for(GHOST))
st, rb = call("POST", f"{BLOCK}/block", {"reason": "posture probe (outage)"}, actor=GHOST)
check("(b) an EMPTY-ROLE actor on the requireRole path re-reads once; that re-read EXPIRES the directory (never"
      " drops it), so with config-service down the stale snapshot still answers and refuses it by its missing role"
      " (403 'does not hold a role') - one unknown name no longer empties the directory for everyone",
      st == 403 and "does not hold a role" in str(rb), f"{st} {str(rb)[:200]}")
must(*call("POST", "/workflow/api/governance/rbac/cache/invalidate", actor="config.admin"),
     "invalidate workflow's cache DURING the outage (drops the directory at the default)")
st, blk = call("POST", f"{BLOCK}/block", {"reason": "posture probe (outage)"}, actor=GHOST)
check("(b) with the directory DROPPED by an explicit invalidate during the outage, the empty-role actor (one"
      " re-read, which fails) is decided by the last-known GOVERNED fail-open posture -> 200 BLOCKED (the"
      " property used to decide: 403)",
      st == 200 and (blk or {}).get("status") == "BLOCKED", f"{st} {str(blk)[:200]}")
check("(b) ...no posture deny was stamped on workflow-service for it",
      len(wf_posture_denies_for(GHOST)) == deny_b0, f"{deny_b0} -> {len(wf_posture_denies_for(GHOST))}")
pb2 = posture_on(WF)
check("(b) after that invalidate the posture is the governed record as last read (MASTER_LAST_KNOWN, FAIL-OPEN)",
      pb2.get("failClosed") is False and pb2.get("source") == "MASTER_LAST_KNOWN", str(pb2))
st, ub = call("POST", f"{BLOCK}/unblock", None, actor=KNOWN)
check(f"(b) {KNOWN} unblocks it under the same governed posture (200)", st == 200, f"{st} {str(ub)[:200]}")

# (c) a GENUINE cold start: nothing was ever read, config-service is unreachable -> the property decides.
r = simulate_on(WF, False, unreachable=True, cold=True)
check("(c) workflow-service is at its boot state with config-service unreachable",
      r.get("coldStart") is True and r.get("simulateConfigUnreachable") is True, str(r))
pc = posture_on(WF)
check("(c) nothing was ever read, so the DEPLOYMENT PROPERTY decides (source PROPERTY_FALLBACK, FAIL-CLOSED,"
      " no postureReadAt) though the governed record says fail-open",
      pc.get("source") == "PROPERTY_FALLBACK" and pc.get("failClosed") is True
      and pc.get("failClosed") == pc.get("propertyDefault") and not pc.get("postureReadAt"), str(pc))
st, b = call("POST", f"{BLOCK}/block", {"reason": "posture probe (cold start)"}, actor=GHOST)
check("(c) the unknown actor's block is 403 naming the FAIL-CLOSED posture (the property decided)",
      st == 403 and "FAIL-CLOSED" in str(b).upper(), f"{st} {str(b)[:200]}")
check("(c) ...with an RBAC_POSTURE_DENY audit on workflow-service",
      len(wf_posture_denies_for(GHOST)) > deny_b0, f"{deny_b0} -> {len(wf_posture_denies_for(GHOST))}")
st, b = call("POST", f"{BLOCK}/block", {"reason": "posture probe (cold start)"}, actor=KNOWN)
check(f"(c) {KNOWN} is refused too — with nothing ever read the directory cannot vouch for anyone (403)",
      st == 403 and "FAIL-CLOSED" in str(b).upper(), f"{st} {str(b)[:200]}")
r = simulate_on(WF, False)
pd_ = posture_on(WF)
check("(c) outage cleared on workflow-service: the governed record decides again (MASTER)",
      r.get("simulateConfigUnreachable") is False and pd_.get("source") == "MASTER", str(pd_))
st, sv = call("GET", f"/workflow/api/workflow/instances/{REF}")
sv = next((s for s in (sv or {}).get("stages", []) if s.get("stageKey") == STAGE), {})
check(f"(c) {STAGE} is not left BLOCKED by any probe", sv.get("status") != "BLOCKED", str(sv.get("status")))
assert_invariant("§5 outage postures")


print("\n== 7. Restore: outage cleared, the FAIL-CLOSED baseline back ==")
simulate(False)
simulate_on(WF, False)
set_posture(True, SEEDED_DESCRIPTION)
must(*call("POST", "/workflow/api/governance/rbac/cache/invalidate", actor="config.admin"), "invalidate workflow")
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


print("\n== 8. DEMO ENVIRONMENT banner: hidden only when the gateway names an identity provider AND it is enforced ==")
ROOT = Path(__file__).resolve().parents[1]
GW_JAR = ROOT / "gateway-service" / "target" / "gateway-service.jar"
DEAD = "http://127.0.0.1:1"
ROUTE_ENVS = ("CONFIG_SERVICE_URL", "COUNTERPARTY_SERVICE_URL", "ORIGINATION_SERVICE_URL", "RISK_SERVICE_URL",
              "DECISION_SERVICE_URL", "PORTFOLIO_SERVICE_URL", "COPILOT_SERVICE_URL", "LIMIT_SERVICE_URL",
              "WORKFLOW_SERVICE_URL", "FINEXTRACT_SERVICE_URL", "AICAM_SERVICE_URL", "AUTOSCORING_SERVICE_URL")


def _free_port():
    """An OS-assigned free port (8080-8093 / 8101-8110 / 5173 belong to the stack and its modules)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Stub(http.server.BaseHTTPRequestHandler):
    """config-service as the enforcement probe sees it: GET /api/security/whoami answers STATUS."""
    STATUS = 200
    HITS = []

    def do_GET(self):   # noqa: N802 (http.server naming)
        _Stub.HITS.append((self.path, self.headers.get("Authorization")))
        body = json.dumps({"authenticated": False, "actor": "", "roles": []}).encode()
        self.send_response(_Stub.STATUS)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):   # quiet
        pass


def banner_hidden(m):
    """The App.tsx DemoBanner rule, mirrored: hidden ONLY under oidc / ldap with an identity provider
    the gateway names AND observes enforced. Anything else — including an unreadable answer — shows it."""
    idp = (m or {}).get("identityProvider") or {}
    return (str((m or {}).get("securityMode", "")).lower() in ("oidc", "ldap")
            and idp.get("configured") is True and idp.get("enforced") is True)


def boot_gateway(props, config_url):
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HELIX_SECURITY_", "HELIX_AUTH_"))}
    env.update({k: DEAD for k in ROUTE_ENVS})
    env.update(SERVER_PORT=str(port), CONFIG_SERVICE_URL=config_url)
    proc = subprocess.Popen(["java", *[f"-D{k}={v}" for k, v in props.items()], "-jar", str(GW_JAR)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(90):
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(f"{base}/actuator/health", timeout=2) as r:
                if r.status == 200:
                    return proc, base
        except Exception:
            time.sleep(1)
    return proc, None


def auth_mode(base):
    try:
        with urllib.request.urlopen(f"{base}/auth/mode", timeout=10) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        return None, str(e)


check("the gateway-service jar is built (the private gateways need it)", GW_JAR.exists(), str(GW_JAR))
stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
threading.Thread(target=stub.serve_forever, daemon=True).start()
STUB = f"http://127.0.0.1:{stub.server_address[1]}"
procs = []
try:
    if GW_JAR.exists():
        # (a) the property alone: securityMode oidc, no jwk-set-uri / issuer-uri.
        pa_, base_a = boot_gateway({"helix.security.mode": "oidc"}, STUB)
        procs.append(pa_)
        check("(a) a private gateway with helix.security.mode=oidc and no identity provider came up", base_a is not None)
        if base_a:
            _Stub.HITS.clear()
            st, m = auth_mode(base_a)
            idp = (m or {}).get("identityProvider") or {}
            check("(a) /auth/mode still quotes the property (securityMode oidc)",
                  st == 200 and (m or {}).get("securityMode") == "oidc", f"{st} {m}")
            check("(a) ...and states NO identity provider is configured (configured false, kind null), with the reason",
                  idp.get("configured") is False and idp.get("kind") is None
                  and "no identity provider" in str(idp.get("reason")), str(idp))
            check("(a) ...so it is not enforced, and no enforcement probe was even run (probe NOT_RUN, stub untouched)",
                  idp.get("enforced") is False and (idp.get("probe") or {}).get("outcome") == "NOT_RUN"
                  # Only the probe's own path counts: the gateway's revocation-list refresh polls the same stub on
                  # its own timer (/api/auth/revocations), and has nothing to do with the enforcement probe.
                  and not any(p.startswith("/api/security/whoami") for p, _ in _Stub.HITS),
                  f"{idp.get('probe')} hits={_Stub.HITS}")
            check("(a) the DEMO ENVIRONMENT banner rule keeps the banner (the old rule hid it on securityMode oidc)",
                  banner_hidden(m) is False, str(m))
        # (b) an identity provider named (a JWKS the resource servers would fetch keys from), probe uncached.
        pb_, base_b = boot_gateway({"helix.security.mode": "oidc",
                                    "helix.security.jwk-set-uri": "http://127.0.0.1:1/jwks",
                                    "helix.auth.idp-probe-ttl-seconds": "0"}, STUB)
        procs.append(pb_)
        check("(b) a private gateway naming an OIDC JWKS came up", base_b is not None)
        if base_b:
            _Stub.STATUS, _Stub.HITS[:] = 200, []
            st, m = auth_mode(base_b)
            idp = (m or {}).get("identityProvider") or {}
            check("(b) configured (kind OIDC_JWKS), but config-service ANSWERED a token-less read -> not enforced",
                  idp.get("configured") is True and idp.get("kind") == "OIDC_JWKS" and idp.get("enforced") is False
                  and (idp.get("probe") or {}).get("outcome") == "ACCEPTED_TOKENLESS"
                  and (idp.get("probe") or {}).get("status") == 200, str(idp))
            check("(b) ...the probe was a token-less GET of /api/security/whoami",
                  ("/api/security/whoami", None) in _Stub.HITS, str(_Stub.HITS))
            check("(b) ...and the banner stays (configured is not enforced)", banner_hidden(m) is False, str(m))
            _Stub.STATUS = 401
            st, m = auth_mode(base_b)
            idp = (m or {}).get("identityProvider") or {}
            check("(b) config-service REFUSES the token-less read (401) -> configured AND enforced",
                  idp.get("configured") is True and idp.get("enforced") is True
                  and (idp.get("probe") or {}).get("outcome") == "REFUSED_TOKENLESS", str(idp))
            check("(b) ...the only case the banner rule hides the banner", banner_hidden(m) is True, str(m))
            stub.shutdown()
            stub.server_close()
            st, m = auth_mode(base_b)
            idp = (m or {}).get("identityProvider") or {}
            check("(b) config-service unreachable -> enforcement cannot be observed (UNREACHABLE), the banner is back",
                  idp.get("enforced") is False and (idp.get("probe") or {}).get("outcome") == "UNREACHABLE"
                  and banner_hidden(m) is False, str(idp))
finally:
    for pr in procs:
        try:
            pr.terminate()
            pr.wait(timeout=20)
        except Exception:
            try:
                pr.kill()
            except Exception:
                pass
    try:
        stub.shutdown()
    except Exception:
        pass


print(f"\n== governance posture (G7) e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
