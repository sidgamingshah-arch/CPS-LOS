#!/usr/bin/env python3
"""
Workflow-service e2e — proves the engine consumes the seeded
WORKFLOW_DEFINITION packs and enforces the pack-declared
humanGate / autonomy guard contract.

Non-negotiable invariant: the authoritative risk-grade and pricing
are byte-identical before vs. after a full advance sweep — the
workflow tracker never mutates a credit-consequential figure.

Second invariant (§§9-11): actorType is the SERVER's reading of the request's
principal, never a field the caller fills in. A body-declared actorType used to
be persisted verbatim onto completedByType, the append-only WorkflowTransition
row and the audit trail, and the humanGate / autonomy=D guards only covered the
GATED stages — so "AI" was forgeable on every ordinary one.

Third invariant (§4b): WHAT KIND of actor acted is not the same question as WHETHER that actor
may advance. ProtectedAction.WORKFLOW_ADVANCE existed in helix-common and was enforced NOWHERE
(`grep -rn WORKFLOW_ADVANCE` hit only the enum), so a second-line principal — COMPLIANCE, say —
could drive a credit deal through every non-gated stage and be correctly stamped HUMAN the whole
way. The actorType guards cannot see it: a second-line human IS a human. §4b asserts the gate in
BOTH directions, and asserts its deliberate scope boundaries (record() carries the same gate; an
AI-agent or SYSTEM principal is governed by autonomy, not by a human operational role) so that
closing the over-permissive direction has not opened an over-RESTRICTIVE one — and §4b(e) the
ROUTED-OWNER door: the stage's routed owner (its queueKey's ASSIGNMENT_POOL — analyst.user on
SPREAD_CONFIRM) may advance or record THAT stage (routedOwnerQueue on the trail), is still refused
on every other stage, and is refused when its advance would also skip an earlier open stage — and
only while the stage is the IN_PROGRESS cursor (no out-of-order record of a PENDING stage) and never
as the MAKER of the spread SPREAD_CONFIRM checks (origination's latest spread version author).

Fourth invariant (§13): block / unblock / send-back / withdraw carry the same WORKFLOW_ADVANCE gate,
and a terminal (WITHDRAWN) lifecycle is neither sent back to life nor recorded on.

Fifth invariant (§12, §13, §13b, §14 — owner decision 2026-12-03): the Workflow Tracker's process-level
"Withdraw case" follows the deal withdrawal's owner rule (helix.workflow.withdraw.owner-only, default ON, no
override role). Only the deal's owning RM — counterparty-service's RM of record for the application's
counterparty — withdraws its workflow, and only as a named person: a SYSTEM / AI principal (by name or by a
DECLARED kind) is 403, a WORKFLOW_ADVANCE holder who is not the owner is 403 naming the owner and the REASSIGN
remedy, an RM head is 403 too (it reassigns instead), an instance with no deal of record is 404 (fail closed),
and after an ACCEPTED reassignment the old owner is refused and the new owner withdraws. The workflow's end
leaves the application's own status alone.
"""
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
SUF = str(int(time.time() * 1000))[-7:]


def call(method, path, body=None, actor=None):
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


# Drive a fresh deal far enough that the lifecycle has rating + pricing,
# so we can snapshot the authoritative figures and prove the workflow
# overlay never touches them.
def new_application(suffix):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Workflow E2E {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"WFE2E{suffix}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE",
        "facilityType": "TERM_LOAN", "requestedAmount": 250_000_000,
        "currency": "INR", "tenorMonths": 60,
        "purpose": "Working capital expansion",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000,
        "secured": True}, actor="rm.user")
    app = must(st, app, "app")
    return app["reference"]


def post_spread(ref, suffix, maker):
    # Spread to get ratios — mirror the shape e2e_smoke uses (lines map, not cells list). `maker` is
    # the X-Actor that ENTERS it — origination records it as the spread version's author (its maker).
    def line(v):
        return {"value": v, "sourceDocument": f"workflow_e2e_{suffix}.pdf",
                "sourcePage": "P1", "coordinates": "tbl1", "confidence": 0.95}

    def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
        return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
            "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
            "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp),
            "TAX": line(rev * 0.025), "TOTAL_ASSETS": line(ta),
            "CURRENT_ASSETS": line(ca), "CASH": line(cash),
            "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
            "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(std * 0.4),
            "NET_WORTH": line(nw), "CFO": line(cfo)}}

    st, _ = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor=maker)
    must(st, _, "spread")


def fresh_deal_with_pricing(suffix):
    ref = new_application(suffix)
    post_spread(ref, suffix, "analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/capital", actor="risk.officer")
    call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
    return ref


# ---- fixtures -------------------------------------------------------------------------
# A run-stamped AI-agent principal. It is recognised SERVER-SIDE through the maker-checker
# governed ACTOR_ROLE master (roles: [AI_AGENT]) — the only way a caller can be recorded as AI
# on this surface now that the request body cannot declare its own actorType (§§9-10).
AI_AGENT = f"ai.agent.wf{SUF}"


def seed_ai_agent_principal():
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": AI_AGENT,
                    "payload": {"displayName": f"Workflow AI agent {SUF}", "roles": ["AI_AGENT"]}},
                   actor="config.admin")
    rec = must(st, rec, "submit the AI_AGENT ACTOR_ROLE record")
    # maker != checker, and ACTOR_ROLE is a governance-control master: both sides must hold
    # ACCESS_ADMIN (config-service GovernanceControlAuthority) — the seeded access admins.
    st, ok = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    must(st, ok, "approve the AI_AGENT ACTOR_ROLE record")
    st, inv = call("POST", "/workflow/api/governance/rbac/cache/invalidate")
    must(st, inv, "invalidate the workflow-service ACTOR_ROLE cache")


def materialise(ref):
    st, m = call("POST", "/workflow/api/workflow/instances",
                 {"applicationReference": ref, "jurisdiction": "IN-RBI",
                  "segment": "MID_CORPORATE"}, actor="rm.user")
    return must(st, m, f"materialise {ref}")


def stage_of(ref, key):
    st, v = call("GET", f"/workflow/api/workflow/instances/{ref}")
    v = must(st, v, f"view {ref}")
    return next(s for s in v["stages"] if s["stageKey"] == key)


def wf_audit(ref):
    st, a = call("GET", f"/workflow/api/audit/subject?type=WorkflowInstance&id={ref}")
    return must(st, a, f"audit trail for {ref}")


def transitions_of(ref, kind):
    v = must(*call("GET", f"/workflow/api/workflow/instances/{ref}"), f"view {ref}")
    return [t for t in v["transitions"] if t["kind"] == kind]


print("== 1. Materialise: pull the WORKFLOW_DEFINITION pack and create stages ==")
ref = fresh_deal_with_pricing("MAT")
# Snapshot the authoritative figures BEFORE the workflow exists.
st, rs0 = call("GET", f"/risk/api/risk/{ref}")
must(st, rs0, "risk before workflow")
grade0 = rs0["rating"]["finalGrade"]
pd0 = rs0["rating"]["pd"]
rate0 = rs0["pricing"]["recommendedRate"]

st, mat = call("POST", "/workflow/api/workflow/instances",
               {"applicationReference": ref, "jurisdiction": "IN-RBI",
                "segment": "MID_CORPORATE"}, actor="rm.user")
mat = must(st, mat, "materialise")
check("materialised an active instance from the seeded pack",
      mat["status"] == "ACTIVE" and mat["definitionCode"].startswith("workflow_mid_corp_rbi"),
      f"code={mat.get('definitionCode')}")
check("definition version pinned on the instance",
      isinstance(mat.get("definitionVersion"), int) and mat["definitionVersion"] >= 1)

# Idempotent: a second materialise call on the same ref returns the same instance.
st2, mat2 = call("POST", "/workflow/api/workflow/instances",
                 {"applicationReference": ref, "jurisdiction": "IN-RBI",
                  "segment": "MID_CORPORATE"}, actor="rm.user")
check("materialise is idempotent (same instance id)",
      st2 == 200 and mat2["id"] == mat["id"], f"{st2} {mat2.get('id')} vs {mat.get('id')}")

st, view = call("GET", f"/workflow/api/workflow/instances/{ref}")
view = must(st, view, "view")
stages = view["stages"]
check("stage list is non-empty",
      len(stages) >= 8, f"{len(stages)}")
# The pack-declared stages must carry humanGate and autonomy flags.
human_gate_stages = [s for s in stages if s.get("humanGate")]
check("at least one stage is human-gated",
      len(human_gate_stages) >= 1, f"{len(human_gate_stages)}")
keys = [s["stageKey"] for s in stages]
check("INTAKE is first and IN_PROGRESS",
      stages[0]["stageKey"] == "INTAKE" and stages[0]["status"] == "IN_PROGRESS",
      f"{stages[0].get('stageKey')} {stages[0].get('status')}")


print("== 2. Guard contract: advance rejected on blank/AI/wrong actor ==")
# Blank X-Actor on an advance — 403 (named-human required).
st, err = call("POST", f"/workflow/api/workflow/instances/{ref}/advance",
               {"stageKey": "INTAKE", "actorType": "HUMAN", "note": "intake"})
check("blank X-Actor on advance -> 403", st == 403, f"{st} {err}")

# AI actor trying to advance a humanGate stage — 403. Find the first humanGate stage.
first_human = next(s for s in stages if s.get("humanGate"))
st, err = call("POST", f"/workflow/api/workflow/instances/{ref}/advance",
               {"stageKey": first_human["stageKey"], "actorType": "AI", "note": "bot did it"},
               actor="bot.ai")
check("AI actor on humanGate stage -> 403", st == 403, f"{st} {err}")

# Skipping a humanGate stage — 403/409.
after_human = next((s for s in stages if s["ordinal"] > first_human["ordinal"]
                    and not s.get("humanGate")), None)
if after_human is not None:
    st, err = call("POST", f"/workflow/api/workflow/instances/{ref}/advance",
                   {"stageKey": after_human["stageKey"], "actorType": "HUMAN", "note": "skip"},
                   actor="rm.user")
    check("cannot skip a humanGate stage that is still PENDING",
          st in (403, 409), f"{st} {err}")


print("== 3. Proper advance: HUMAN actor completes INTAKE, next stage opens ==")
st, adv = call("POST", f"/workflow/api/workflow/instances/{ref}/advance",
               {"stageKey": "INTAKE", "actorType": "HUMAN", "note": "intake done"},
               actor="rm.user")
adv = must(st, adv, "advance INTAKE")
check("advance moves currentStage off INTAKE",
      adv["currentStageKey"] != "INTAKE",
      f"{adv.get('currentStageKey')}")
st, v2 = call("GET", f"/workflow/api/workflow/instances/{ref}")
v2 = must(st, v2, "view 2")
intake = next(s for s in v2["stages"] if s["stageKey"] == "INTAKE")
check("INTAKE is COMPLETE with HUMAN actorType + named actor",
      intake["status"] == "COMPLETE" and intake["completedByType"] == "HUMAN"
      and intake["completedBy"] == "rm.user",
      f"{intake.get('status')} {intake.get('completedByType')} {intake.get('completedBy')}")


print("== 4. Sweep human-gated stages with rotating named humans ==")
seen_actors = {}
# Every actor below is a SEEDED ACTOR_ROLE persona that holds a role ProtectedAction
# .WORKFLOW_ADVANCE permits. That is now load-bearing, not decoration: advance() enforces the
# gate, and this map previously named "credit.head" and "cad.ops" — neither of which the
# ACTOR_ROLE master seeds, so both resolved to an EMPTY role set against a healthy directory and
# would be refused. The seeded holders of those roles are credit.committee (CREDIT_COMMITTEE) and
# cad.maker (CAD_OPS); §4b asserts the gate directly so this map cannot silently drift back.
ADVANCE_ACTOR_ROLES = {
    "rm.user": "RM", "credit.ops": "CREDIT_OPS", "credit.officer": "CREDIT_OFFICER",
    "credit.committee": "CREDIT_COMMITTEE", "cad.maker": "CAD_OPS",
}


def actor_for(stage_key):
    # Map stages to plausible named-human actors that exist in the ACTOR_ROLE master AND hold a
    # WORKFLOW_ADVANCE role. We rotate to also touch the maker-vs-checker neighbourhood.
    base = {
        "KYC_CDD": "credit.ops", "SPREAD_CONFIRM": "credit.officer",
        "RATING": "credit.officer", "APPROVAL": "credit.committee",
        "DOCUMENTATION": "cad.maker", "LIMIT_SETUP_BOOKING": "credit.ops",
        "MONITORING": "credit.officer",
    }
    return base.get(stage_key, "credit.officer")

# Walk every PENDING stage. For human-gated ones, supply a HUMAN; for autonomous,
# advance as SYSTEM (engine accepts AI/SYSTEM for non-gated, non-D stages).
remaining = [s for s in v2["stages"] if s["status"] not in ("COMPLETE", "SKIPPED")]
for s in remaining:
    actor_type = "HUMAN" if (s.get("humanGate") or s.get("autonomy") == "D") else "SYSTEM"
    actor = actor_for(s["stageKey"]) if actor_type == "HUMAN" else "engine.workflow"
    seen_actors[s["stageKey"]] = (actor, actor_type)
    st, _ = call("POST", f"/workflow/api/workflow/instances/{ref}/advance",
                 {"stageKey": s["stageKey"], "actorType": actor_type,
                  "note": f"advanced {s['stageKey']}"}, actor=actor)
    if st != 200:
        # Surface unexpected failure with detail and bail. A 403 here means the actor map above
        # named a principal the ACTOR_ROLE directory does not place in a WORKFLOW_ADVANCE role —
        # which is the gate working, and the map's problem to fix, never the gate's.
        print(f"  ERROR advance {s['stageKey']} as {actor_type}/{actor}: {st} {_}")
        break

# Anti-vacuity for the map above: assert the sweep really did route through named humans whose
# role the directory recognises, rather than quietly relying on the gate being absent. A count of
# zero here would also be zero with the whole loop deleted, so the assertion is the NAMES.
swept_humans = {a for (a, t) in seen_actors.values() if t == "HUMAN"}
check("every HUMAN actor the sweep used holds a WORKFLOW_ADVANCE role in the ACTOR_ROLE master",
      len(swept_humans) >= 3 and swept_humans.issubset(set(ADVANCE_ACTOR_ROLES)),
      f"used={sorted(swept_humans)} permitted={sorted(ADVANCE_ACTOR_ROLES)}")

st, v3 = call("GET", f"/workflow/api/workflow/instances/{ref}")
v3 = must(st, v3, "view 3")
complete_count = sum(1 for s in v3["stages"] if s["status"] in ("COMPLETE", "SKIPPED"))
check("every materialised stage now COMPLETE or SKIPPED",
      complete_count == len(v3["stages"]),
      f"{complete_count}/{len(v3['stages'])}")
check("instance status -> COMPLETED",
      v3["instance"]["status"] == "COMPLETED",
      f"{v3['instance'].get('status')}")
human_completions = sum(1 for s in v3["stages"] if s.get("completedByType") == "HUMAN")
check("at least 4 stages closed by a HUMAN actor",
      human_completions >= 4, f"{human_completions}")


print("== 4b. WORKFLOW_ADVANCE: whether the actor MAY advance, not just what kind it is ==")
# ProtectedAction.WORKFLOW_ADVANCE shipped in helix-common and was enforced NOWHERE. Everything in
# §§2-4 and §9 answers "what KIND of principal acted"; none of it answers "may this principal move
# a credit deal at all". A COMPLIANCE-only actor is a HUMAN, so every guard above waved it through
# and the trail recorded a correctly-attributed act that should never have been permitted.
#
# Both directions are asserted, because refusing a legitimate actor is the same defect mirrored.
GREF = f"WF-RBAC-{SUF}"
materialise(GREF)
g_intake = stage_of(GREF, "INTAKE")
check("the stage under test is ORDINARY — no humanGate, autonomy != D (so only RBAC can refuse)",
      g_intake.get("humanGate") is False and g_intake.get("autonomy") != "D"
      and g_intake["status"] == "IN_PROGRESS",
      f"gate={g_intake.get('humanGate')} autonomy={g_intake.get('autonomy')} {g_intake.get('status')}")

# ---- (a) refused: the directory recognises these principals and places them outside the action.
# The status alone is not enough — a 403 could come from the humanGate guard, the autonomy guard or
# the blank-actor guard. The MESSAGE has to name this gate, or the assertion proves only that
# something said no.
for who, why in (("compliance.officer", "second line of defence (COMPLIANCE)"),
                 ("analyst.user", "recognised, but ANALYST may not ROUTE a deal"),
                 (f"nobody.unroled.{SUF}", "absent from a healthy ACTOR_ROLE directory")):
    st, err = call("POST", f"/workflow/api/workflow/instances/{GREF}/advance",
                   {"stageKey": "INTAKE", "note": "should not be permitted"}, actor=who)
    check(f"{who} cannot advance an ordinary stage — {why} -> 403",
          st == 403, f"{st} {err}")
    check(f"...and the refusal names workflow-advance, not some other guard ({who})",
          "workflow-advance" in str(err), f"{err}")

g_intake = stage_of(GREF, "INTAKE")
check("every refused advance left the stage completely untouched",
      g_intake["status"] == "IN_PROGRESS" and g_intake.get("completedBy") is None
      and g_intake.get("completedByType") is None,
      f"{g_intake.get('status')} {g_intake.get('completedBy')} {g_intake.get('completedByType')}")
gaud = wf_audit(GREF)
# NOT a bare count of zero: materialise() stamps WORKFLOW_MATERIALISED on this very subject, so the
# trail is non-empty and the filter is load-bearing — delete it and the assertion fails rather than
# passing vacuously. The positive control is (b) below, which proves an advance event CAN land here.
check("the trail exists at all (materialise stamped it), so the filter below means something",
      len(gaud) >= 1 and any(e["eventType"] == "WORKFLOW_MATERIALISED" for e in gaud),
      str([e.get("eventType") for e in gaud]))
check("and NOT ONE advance event reached the append-only trail",
      not [e for e in gaud if e["eventType"] == "WORKFLOW_STAGE_ADVANCED"],
      str([(e.get("eventType"), e.get("actor")) for e in gaud]))

# ---- (b) permitted: the SAME stage, the SAME body — only the principal differs. Without this the
# whole section would pass against a gate that refuses everybody, which is the over-correction.
st, gadv = call("POST", f"/workflow/api/workflow/instances/{GREF}/advance",
                {"stageKey": "INTAKE", "note": "intake done"}, actor="rm.user")
must(st, gadv, "advance INTAKE as a principal the directory DOES permit")
g_intake = stage_of(GREF, "INTAKE")
check("an RM (a WORKFLOW_ADVANCE role) advances the very stage three others were refused",
      g_intake["status"] == "COMPLETE" and g_intake["completedBy"] == "rm.user"
      and g_intake["completedByType"] == "HUMAN",
      f"{g_intake.get('status')} {g_intake.get('completedBy')} {g_intake.get('completedByType')}")
gadvs = [e for e in wf_audit(GREF) if e["eventType"] == "WORKFLOW_STAGE_ADVANCED"]
check("exactly ONE advance reached the trail — the three refusals, none",
      len(gadvs) == 1 and gadvs[0]["actor"] == "rm.user",
      str([(e.get("actor"), e.get("actorType")) for e in gadvs]))

# ---- (c) record() is the SAME gate, not a lower bar. It used to be ungated on the theory that a
# domain service records a stage only after its own gate ran — but WorkflowClient.record has no
# production caller, and the route is reachable through the gateway. This block USED to assert that
# the analyst refused for advance "CAN record" — on SPREADING, the most harmless stage — which
# certified the hole instead of testing it: the same principal could equally mark APPROVAL or RATING
# (humanGate / autonomy=D) COMPLETE, because a directory-denied human is still a HUMAN.
for who, key in (("analyst.user", "SPREADING"),
                 ("compliance.officer", "APPROVAL"),
                 ("compliance.officer", "RATING"),
                 (f"nobody.unroled.{SUF}", "APPROVAL")):
    st, err = call("POST", f"/workflow/api/workflow/instances/{GREF}/stages/{key}/record",
                   {"note": "assert it happened"}, actor=who)
    check(f"record() refuses {who} on {key} -> 403 naming workflow-advance",
          st == 403 and "workflow-advance" in str(err), f"{st} {err}")
for key in ("SPREADING", "APPROVAL", "RATING"):
    sk = stage_of(GREF, key)
    check(f"...and the refused records left {key} untouched",
          sk["status"] != "COMPLETE" and sk.get("completedBy") is None, f"{sk.get('status')} {sk.get('completedBy')}")
check("no refused record reached the trail",
      not [e for e in wf_audit(GREF) if e["eventType"] == "WORKFLOW_STAGE_RECORDED"],
      str([(e.get("actor"), e.get("detail")) for e in wf_audit(GREF)
           if e["eventType"] == "WORKFLOW_STAGE_RECORDED"]))
# BOTH DIRECTIONS: the 403s are the role gate, not a dead endpoint — an RM records the very stage
# the analyst was refused for.
st, grec = call("POST", f"/workflow/api/workflow/instances/{GREF}/stages/SPREADING/record",
                {"note": "spread recorded"}, actor="rm.user")
must(st, grec, "record SPREADING as a principal the directory permits")
g_spread = stage_of(GREF, "SPREADING")
check("a WORKFLOW_ADVANCE holder records the stage the analyst was refused for",
      g_spread["status"] == "COMPLETE" and g_spread["completedBy"] == "rm.user"
      and g_spread["completedByType"] == "HUMAN",
      f"{g_spread.get('status')} {g_spread.get('completedBy')} {g_spread.get('completedByType')}")

# ---- (d) scope boundary: a SYSTEM principal is not role-gated either. `system.*` / `engine.*` is a
# NAMESPACE, not a directory record, so the directory has no answer to give — and the autonomy
# contract is the real control for it, as the second call proves. Denying SYSTEM on an absence of
# information would break every legitimate system integration.
SREF = f"WF-RBACSYS-{SUF}"
materialise(SREF)
st, sadv = call("POST", f"/workflow/api/workflow/instances/{SREF}/advance",
                {"stageKey": "INTAKE", "note": "system intake"}, actor="engine.workflow")
must(st, sadv, "advance an ORDINARY stage as a system principal")
s_intake = stage_of(SREF, "INTAKE")
check("a system principal still advances an ordinary stage (role gate does not apply to it)",
      s_intake["status"] == "COMPLETE" and s_intake["completedByType"] == "SYSTEM",
      f"{s_intake.get('status')} {s_intake.get('completedByType')}")
s_gated = next(x for x in must(*call("GET", f"/workflow/api/workflow/instances/{SREF}"),
                               "view system instance")["stages"] if x.get("humanGate"))
st, err = call("POST", f"/workflow/api/workflow/instances/{SREF}/advance",
               {"stageKey": s_gated["stageKey"], "note": "system tries the gate"},
               actor="engine.workflow")
check("...and is still refused on a human-gated stage — autonomy is what governs it -> 403",
      st == 403, f"{st} {err}")
check("...for the human-gate reason, NOT the role gate (the two guards stay distinguishable)",
      "human-gated" in str(err) and "workflow-advance" not in str(err), f"{err}")
# The AI arm of the same carve-out is §10: a directory-recognised AI_AGENT advances INTAKE and is
# still 403 on a humanGate stage. Not duplicated here.

# ---- (e) THE ROUTED-OWNER DOOR, both directions. The gate above refused the routed owner of a
# seeded humanGate stage: both packs route SPREAD_CONFIRM ("Analyst confirms canonical spread") into
# analyst.queue, whose only member is analyst.user — an ANALYST, outside WORKFLOW_ADVANCE — so the
# stage's own owner was 403'd on it. A directory-known HUMAN whose stage's queue pool routes to it is
# now admitted on THAT stage only: still refused everywhere else, refused when completing its stage
# would also close an earlier one (that is routing the deal, the workflow-advance act), refused unless
# the stage is the IN_PROGRESS cursor, and — SPREAD_CONFIRM being "a second human confirmed the
# spread" — refused as the MAKER of that spread. The deals below are REAL applications with a spread,
# because the engine now reads who made it from origination-service.
ROUTED_Q = "analyst.queue"
# The second human: spreads the analyst is admitted to confirm are ENTERED by a different maker.
OTHER_MAKER = "analyst.bot"     # seeded ACTOR_ROLE, ANALYST; posting a spread needs no role


def walk_to(ref, upto):
    """Advance the seeded pack's stages strictly before `upto`, each by a WORKFLOW_ADVANCE holder."""
    for key, who in (("INTAKE", "rm.user"), ("KYC_CDD", "credit.ops"), ("SPREADING", "rm.user")):
        if key == upto:
            return
        must(*call("POST", f"/workflow/api/workflow/instances/{ref}/advance",
                   {"stageKey": key, "note": f"{key} done"}, actor=who), f"advance {key} on {ref}")


def stage_events(ref, event_type, stage_key):
    return [e for e in wf_audit(ref) if e["eventType"] == event_type
            and (e.get("detail") or {}).get("stageKey") == stage_key]


def spread_deal(suffix, maker):
    """A real application whose spread `maker` entered; its workflow instance (materialised by
    origination on application create — the call below is idempotent) sits at INTAKE."""
    dref = new_application(suffix)
    post_spread(dref, suffix, maker)
    materialise(dref)
    return dref


def latest_spread_maker(dref):
    vs = must(*call("GET", f"/origination/api/applications/{dref}/spread/versions"), f"spread versions of {dref}")
    return vs[-1].get("createdBy") if vs else None


OREF = spread_deal("ROUTED", OTHER_MAKER)
walk_to(OREF, "SPREAD_CONFIRM")
oconf = stage_of(OREF, "SPREAD_CONFIRM")
check("non-vacuity: SPREAD_CONFIRM is humanGate, routed to analyst.queue, and the cursor stage with"
      " nothing earlier open — on a spread the analyst did NOT enter",
      oconf.get("humanGate") is True and oconf.get("queueKey") == ROUTED_Q and oconf["status"] == "IN_PROGRESS"
      and all(stage_of(OREF, k)["status"] == "COMPLETE" for k in ("INTAKE", "KYC_CDD", "SPREADING"))
      and latest_spread_maker(OREF) == OTHER_MAKER,
      f"gate={oconf.get('humanGate')} q={oconf.get('queueKey')} {oconf.get('status')} maker={latest_spread_maker(OREF)}")
st, oadv = call("POST", f"/workflow/api/workflow/instances/{OREF}/advance",
                {"stageKey": "SPREAD_CONFIRM", "note": "spread confirmed by the analyst"}, actor="analyst.user")
check("analyst.user — the stage's ROUTED OWNER, not the spread's maker — advances SPREAD_CONFIRM (200)",
      st == 200, f"{st} {oadv}")
oconf = stage_of(OREF, "SPREAD_CONFIRM")
check("...the stage is COMPLETE, by the analyst, stamped HUMAN",
      oconf["status"] == "COMPLETE" and oconf.get("completedBy") == "analyst.user"
      and oconf.get("completedByType") == "HUMAN",
      f"{oconf.get('status')} {oconf.get('completedBy')} {oconf.get('completedByType')}")
oev = stage_events(OREF, "WORKFLOW_STAGE_ADVANCED", "SPREAD_CONFIRM")
check("...and the trail records the admission basis: routedOwnerQueue=analyst.queue",
      len(oev) == 1 and oev[0]["actor"] == "analyst.user" and oev[0]["actorType"] == "HUMAN"
      and (oev[0].get("detail") or {}).get("routedOwnerQueue") == ROUTED_Q,
      str([(e.get("actor"), e.get("detail")) for e in oev]))
gev = [e for e in wf_audit(OREF) if e["eventType"] == "WORKFLOW_STAGE_ADVANCED"
       and (e.get("detail") or {}).get("stageKey") in ("INTAKE", "KYC_CDD", "SPREADING")]
check("...while the WORKFLOW_ADVANCE holders' advances carry NO routedOwnerQueue (the two bases differ)",
      len(gev) == 3 and all("routedOwnerQueue" not in (e.get("detail") or {}) for e in gev),
      str([e.get("detail") for e in gev]))
# Still refused everywhere it is NOT the routed owner. RATING is now the cursor (nothing earlier open),
# so only the role gate can refuse the advance; APPROVAL is approval.queue, which does not route to it.
st, err = call("POST", f"/workflow/api/workflow/instances/{OREF}/advance",
               {"stageKey": "RATING", "note": "analyst tries the rating"}, actor="analyst.user")
check("the analyst is still 403 on RATING (no queue) — naming workflow-advance",
      st == 403 and "workflow-advance" in str(err) and "routed owner" not in str(err), f"{st} {err}")
for key in ("RATING", "APPROVAL"):
    st, err = call("POST", f"/workflow/api/workflow/instances/{OREF}/stages/{key}/record",
                   {"note": "analyst asserts it"}, actor="analyst.user")
    check(f"record() refuses the analyst on {key} -> 403 naming workflow-advance",
          st == 403 and "workflow-advance" in str(err), f"{st} {err}")
check("...and RATING / APPROVAL were left untouched",
      stage_of(OREF, "RATING")["status"] == "IN_PROGRESS" and stage_of(OREF, "APPROVAL")["status"] == "PENDING",
      f"{stage_of(OREF, 'RATING')['status']} {stage_of(OREF, 'APPROVAL')['status']}")

# record(): the same door, and a COMPLIANCE-only actor is still refused on the very same stage.
RREF2 = spread_deal("ROUTEDREC", OTHER_MAKER)
walk_to(RREF2, "SPREAD_CONFIRM")
for verb, path, body in (("advance", f"/workflow/api/workflow/instances/{RREF2}/advance",
                          {"stageKey": "SPREAD_CONFIRM", "note": "compliance tries"}),
                         ("record", f"/workflow/api/workflow/instances/{RREF2}/stages/SPREAD_CONFIRM/record",
                          {"note": "compliance tries"})):
    st, err = call("POST", path, body, actor="compliance.officer")
    check(f"a COMPLIANCE-only actor (not in analyst.queue) is still 403 on {verb} SPREAD_CONFIRM,"
          f" naming workflow-advance", st == 403 and "workflow-advance" in str(err), f"{st} {err}")
check("...and left SPREAD_CONFIRM untouched", stage_of(RREF2, "SPREAD_CONFIRM")["status"] == "IN_PROGRESS",
      stage_of(RREF2, "SPREAD_CONFIRM")["status"])
st, orec = call("POST", f"/workflow/api/workflow/instances/{RREF2}/stages/SPREAD_CONFIRM/record",
                {"note": "spread confirmed"}, actor="analyst.user")
check("the routed owner RECORDS SPREAD_CONFIRM (200)", st == 200, f"{st} {orec}")
rconf = stage_of(RREF2, "SPREAD_CONFIRM")
rev = stage_events(RREF2, "WORKFLOW_STAGE_RECORDED", "SPREAD_CONFIRM")
check("...COMPLETE by the analyst (HUMAN), the trail stamped routedOwnerQueue=analyst.queue",
      rconf["status"] == "COMPLETE" and rconf.get("completedBy") == "analyst.user"
      and len(rev) == 1 and (rev[0].get("detail") or {}).get("routedOwnerQueue") == ROUTED_Q,
      f"{rconf.get('status')} {[(e.get('actor'), e.get('detail')) for e in rev]}")

# The skip refusal: with SPREADING still open, advancing SPREAD_CONFIRM would close it out of order and
# also retire SPREADING. (A bare instance is enough here: the refusal comes before any spread is read.)
SKREF = f"WF-ROUTEDSKIP-{SUF}"
materialise(SKREF)
walk_to(SKREF, "SPREADING")
check("non-vacuity: SPREADING (humanGate=false) is open before SPREAD_CONFIRM",
      stage_of(SKREF, "SPREADING")["status"] == "IN_PROGRESS" and stage_of(SKREF, "SPREADING").get("humanGate") is False,
      stage_of(SKREF, "SPREADING")["status"])
st, err = call("POST", f"/workflow/api/workflow/instances/{SKREF}/advance",
               {"stageKey": "SPREAD_CONFIRM", "note": "analyst jumps ahead"}, actor="analyst.user")
check("the routed owner is 403 when it would advance its stage ahead of the lifecycle — naming the"
      " routed-owner rule and the open stage the lifecycle is at",
      st == 403 and "routed owner" in str(err) and "SPREADING" in str(err), f"{st} {err}")
check("...and nothing moved: SPREADING open, SPREAD_CONFIRM pending, no advance event for it",
      stage_of(SKREF, "SPREADING")["status"] == "IN_PROGRESS"
      and stage_of(SKREF, "SPREAD_CONFIRM")["status"] == "PENDING"
      and not stage_events(SKREF, "WORKFLOW_STAGE_ADVANCED", "SPREAD_CONFIRM"),
      f"{stage_of(SKREF, 'SPREADING')['status']} {stage_of(SKREF, 'SPREAD_CONFIRM')['status']}")
# BOTH DIRECTIONS: the refusal was the routed-owner rule, not the stage being unreachable — a
# WORKFLOW_ADVANCE holder makes the very same advance (carrying SPREADING, as the engine always has).
st, cadv = call("POST", f"/workflow/api/workflow/instances/{SKREF}/advance",
                {"stageKey": "SPREAD_CONFIRM", "note": "credit officer routes it"}, actor="credit.officer")
check("a WORKFLOW_ADVANCE holder makes the same advance (200), SPREADING carried SKIPPED",
      st == 200 and stage_of(SKREF, "SPREADING")["status"] == "SKIPPED"
      and stage_of(SKREF, "SPREAD_CONFIRM")["status"] == "COMPLETE", f"{st} {cadv}")

# ---- (e4) THE MAKER IS NOT THE SECOND HUMAN. analyst.queue's member is also the platform's default
# spread maker. The door used to admit analyst.user to SPREAD_CONFIRM on a spread analyst.user entered —
# 200, stage COMPLETE "by analyst.user HUMAN" — while origination's own confirm refused that very act
# ("maker must differ from checker") and left the spread unconfirmed.
MREF = spread_deal("ROUTEDMAKER", "analyst.user")
walk_to(MREF, "SPREAD_CONFIRM")
check("non-vacuity: analyst.user ENTERED the latest spread version, and SPREAD_CONFIRM is the IN_PROGRESS"
      " cursor with nothing earlier open (so neither the ordering nor the live-stage rule can refuse)",
      latest_spread_maker(MREF) == "analyst.user" and stage_of(MREF, "SPREAD_CONFIRM")["status"] == "IN_PROGRESS"
      and all(stage_of(MREF, k)["status"] == "COMPLETE" for k in ("INTAKE", "KYC_CDD", "SPREADING")),
      f"maker={latest_spread_maker(MREF)} {stage_of(MREF, 'SPREAD_CONFIRM')['status']}")
for verb, path, body in (("advance", f"/workflow/api/workflow/instances/{MREF}/advance",
                          {"stageKey": "SPREAD_CONFIRM", "note": "maker confirms own spread"}),
                         ("record", f"/workflow/api/workflow/instances/{MREF}/stages/SPREAD_CONFIRM/record",
                          {"note": "maker confirms own spread"})):
    st, err = call("POST", path, body, actor="analyst.user")
    check(f"the spread's MAKER cannot {verb} SPREAD_CONFIRM through the routed-owner door -> 403"
          f" naming maker != checker (was: 200)",
          st == 403 and "maker must differ from checker" in str(err) and "routed owner" in str(err), f"{st} {err}")
check("...SPREAD_CONFIRM is still IN_PROGRESS, never closed, and no advance / record event reached the trail",
      stage_of(MREF, "SPREAD_CONFIRM")["status"] == "IN_PROGRESS"
      and stage_of(MREF, "SPREAD_CONFIRM").get("completedBy") is None
      and not stage_events(MREF, "WORKFLOW_STAGE_ADVANCED", "SPREAD_CONFIRM")
      and not stage_events(MREF, "WORKFLOW_STAGE_RECORDED", "SPREAD_CONFIRM"),
      f"{stage_of(MREF, 'SPREAD_CONFIRM')['status']} {stage_of(MREF, 'SPREAD_CONFIRM').get('completedBy')}")
# The domain gives the same answer for the same act — the engine no longer contradicts it. (Refused, so
# nothing is written.)
st, dom = call("POST", f"/origination/api/applications/{MREF}/spread/confirm", actor="analyst.user")
check("...and origination refuses the same principal the same act (403 maker != checker): the two agree",
      st == 403 and "maker must differ from checker" in str(dom), f"{st} {dom}")
# BOTH DIRECTIONS for the maker rule is (e) above: the SAME principal, the SAME stage, a spread entered
# by somebody else -> 200.

# ---- (e5) NO OUT-OF-ORDER CLOSE BY THE ROUTED OWNER. record() skips the ordering guard and applied the
# routed-owner limits only when the stage WAS the cursor, so analyst.user recorded SPREAD_CONFIRM
# COMPLETE with the cursor at INTAKE; the lifecycle later went SPREADING -> RATING, the gate never
# entered. The spread here is someone else's, so the maker rule cannot be what refuses.
XREF = spread_deal("ROUTEDOOO", OTHER_MAKER)
xv = must(*call("GET", f"/workflow/api/workflow/instances/{XREF}"), f"view {XREF}")
check("non-vacuity: the cursor is INTAKE, SPREAD_CONFIRM is PENDING, and its spread was entered by"
      " somebody other than the analyst",
      xv["instance"]["currentStageKey"] == "INTAKE" and stage_of(XREF, "SPREAD_CONFIRM")["status"] == "PENDING"
      and latest_spread_maker(XREF) == OTHER_MAKER,
      f"{xv['instance'].get('currentStageKey')} {stage_of(XREF, 'SPREAD_CONFIRM')['status']} {latest_spread_maker(XREF)}")
st, err = call("POST", f"/workflow/api/workflow/instances/{XREF}/stages/SPREAD_CONFIRM/record",
               {"note": "analyst records ahead of the lifecycle"}, actor="analyst.user")
check("the routed owner cannot RECORD its stage while the cursor is at INTAKE -> 403 naming the"
      " routed-owner rule and where the lifecycle is (was: 200, stage COMPLETE)",
      st == 403 and "routed owner" in str(err) and "INTAKE" in str(err), f"{st} {err}")
st, err = call("POST", f"/workflow/api/workflow/instances/{XREF}/advance",
               {"stageKey": "SPREAD_CONFIRM", "note": "analyst advances ahead"}, actor="analyst.user")
check("...nor ADVANCE it (refused: the ordering guard or the live-stage rule)", st in (403, 409), f"{st} {err}")
check("...SPREAD_CONFIRM stays PENDING, the cursor at INTAKE, and no record event reached the trail",
      stage_of(XREF, "SPREAD_CONFIRM")["status"] == "PENDING"
      and must(*call("GET", f"/workflow/api/workflow/instances/{XREF}"), "view")["instance"]["currentStageKey"] == "INTAKE"
      and not stage_events(XREF, "WORKFLOW_STAGE_RECORDED", "SPREAD_CONFIRM"),
      f"{stage_of(XREF, 'SPREAD_CONFIRM')['status']}")
# BOTH DIRECTIONS on the SAME deal: once the lifecycle reaches the gate, the same record lands.
walk_to(XREF, "SPREAD_CONFIRM")
st, xrec = call("POST", f"/workflow/api/workflow/instances/{XREF}/stages/SPREAD_CONFIRM/record",
                {"note": "spread confirmed at the gate"}, actor="analyst.user")
xconf = stage_of(XREF, "SPREAD_CONFIRM")
check("once SPREAD_CONFIRM is the IN_PROGRESS cursor the same record succeeds (200) — the gate was"
      " ENTERED before it closed",
      st == 200 and xconf["status"] == "COMPLETE" and xconf.get("completedBy") == "analyst.user"
      and xconf.get("enteredAt") is not None, f"{st} {xconf.get('status')} {xconf.get('enteredAt')}")

# ---- (e6) NOTHING TO CONFIRM. With no application behind the instance there is no spread, so the
# routed owner has no "second human" act to perform (a WORKFLOW_ADVANCE holder is not maker-checked by
# the engine; the release of figures is origination's own confirm).
NREF = f"WF-ROUTEDNOSPREAD-{SUF}"
materialise(NREF)
walk_to(NREF, "SPREAD_CONFIRM")
st, err = call("POST", f"/workflow/api/workflow/instances/{NREF}/advance",
               {"stageKey": "SPREAD_CONFIRM", "note": "confirm what?"}, actor="analyst.user")
check("the routed owner cannot close SPREAD_CONFIRM when origination holds no spread -> 409 nothing to confirm",
      st == 409 and "Nothing to confirm" in str(err), f"{st} {err}")
check("...and SPREAD_CONFIRM is untouched (IN_PROGRESS)", stage_of(NREF, "SPREAD_CONFIRM")["status"] == "IN_PROGRESS",
      stage_of(NREF, "SPREAD_CONFIRM")["status"])


print("== 5. The authoritative invariant: risk grade/pricing unchanged ==")
st, rs1 = call("GET", f"/risk/api/risk/{ref}")
rs1 = must(st, rs1, "risk after workflow")
check("rating final grade unchanged",
      rs1["rating"]["finalGrade"] == grade0,
      f"{grade0} -> {rs1['rating']['finalGrade']}")
check("rating PD byte-identical",
      abs(rs1["rating"]["pd"] - pd0) < 1e-12, f"{pd0} -> {rs1['rating']['pd']}")
check("recommended pricing rate byte-identical",
      abs(rs1["pricing"]["recommendedRate"] - rate0) < 1e-12,
      f"{rate0} -> {rs1['pricing']['recommendedRate']}")


print("== 6. Block / unblock a stage ==")
# Fresh deal so we have a PENDING stage to block.
ref2 = fresh_deal_with_pricing("BLK")
call("POST", "/workflow/api/workflow/instances",
     {"applicationReference": ref2, "jurisdiction": "IN-RBI",
      "segment": "MID_CORPORATE"}, actor="rm.user")
# cad.maker (CAD_OPS), not "cad.ops": block / unblock are WORKFLOW_ADVANCE-gated (§13), and the
# ACTOR_ROLE master seeds no "cad.ops" — it resolved to an EMPTY role set and is now refused.
st, blk = call("POST", f"/workflow/api/workflow/instances/{ref2}/stages/KYC_CDD/block",
               {"reason": "Awaiting UBO docs"}, actor="cad.maker")
check("block sets status=BLOCKED with reason",
      st == 200 and blk["status"] == "BLOCKED" and blk["blockedReason"] == "Awaiting UBO docs",
      f"{st} {blk.get('status')}")
st, unblk = call("POST", f"/workflow/api/workflow/instances/{ref2}/stages/KYC_CDD/unblock",
                 None, actor="cad.maker")
check("unblock clears BLOCKED status",
      st == 200 and unblk["status"] in ("PENDING", "IN_PROGRESS"),
      f"{st} {unblk.get('status')}")


print("== 7. SLA breach surfaces in /sla-breaches after sweep ==")
# Force a breach by setting a stage's slaDueAt into the past — we approximate this
# by hitting a 0-hour SLA stage on a fresh deal (MONITORING stage in the seeded
# RBI mid-corp pack has slaHours that may already be tight in real seeds).
# Conservative approach: trigger the sweep endpoint and check it doesn't error.
st, sw = call("POST", "/workflow/api/workflow/sla-sweep")
check("sla-sweep endpoint responds",
      st == 200 and "flagged" in sw, f"{st} {sw}")
st, brc = call("GET", "/workflow/api/workflow/sla-breaches")
check("sla-breaches list is present", st == 200 and isinstance(brc, list), f"{st}")


print("== 8. Unknown stage / unknown reference are rejected ==")
# Use ref2 — still ACTIVE (ref was fully advanced and is now COMPLETED).
st, _ = call("POST", f"/workflow/api/workflow/instances/{ref2}/advance",
             {"stageKey": "DOES_NOT_EXIST", "actorType": "HUMAN", "note": "x"},
             actor="rm.user")
check("unknown stage on advance -> 400/404", st in (400, 404), f"{st}")
st, _ = call("GET", "/workflow/api/workflow/instances/NO-SUCH-APP")
check("view of unknown instance -> 404", st == 404, f"{st}")


print("== 9. FORGERY ARM: a body-declared actorType never reaches the trail ==")
seed_ai_agent_principal()
FREF = f"WF-FORGE-{SUF}"
materialise(FREF)
intake = stage_of(FREF, "INTAKE")
# INTAKE is where the seeded RBI mid-corp pack starts and is ORDINARY: autonomy=A, humanGate=false.
# §2 only ever posted a forged actorType at a GATED stage, where the humanGate guard 403s it for an
# unrelated reason — so this arm, the one that actually wrote the forged value, was never exercised.
check("the pack's opening stage is ORDINARY (no humanGate, autonomy != D) — the forgeable arm",
      intake.get("humanGate") is False and intake.get("autonomy") != "D"
      and intake["status"] == "IN_PROGRESS",
      f"gate={intake.get('humanGate')} autonomy={intake.get('autonomy')} {intake.get('status')}")
st, err = call("POST", f"/workflow/api/workflow/instances/{FREF}/advance",
               {"stageKey": "INTAKE", "actorType": "AI", "note": "bot did it"}, actor="rm.user")
check("a declared AI actorType on an ORDINARY stage -> 403 (was: 200, and AI in the trail)",
      st == 403, f"{st} {err}")
intake = stage_of(FREF, "INTAKE")
check("the refused forgery left the stage untouched (no AI completedByType)",
      intake["status"] == "IN_PROGRESS" and intake.get("completedByType") is None,
      f"{intake.get('status')} {intake.get('completedByType')}")
# The mirror direction: a named human may not hide behind a declared SYSTEM either.
st, err = call("POST", f"/workflow/api/workflow/instances/{FREF}/advance",
               {"stageKey": "INTAKE", "actorType": "SYSTEM", "note": "engine did it"}, actor="rm.user")
check("a named human declaring SYSTEM is refused too — under-claiming is the same defect",
      st == 403, f"{st} {err}")
# The legitimate call carries NO actorType at all: the server derives it from the principal.
st, adv = call("POST", f"/workflow/api/workflow/instances/{FREF}/advance",
               {"stageKey": "INTAKE", "note": "intake done"}, actor="rm.user")
must(st, adv, "advance INTAKE with no declared actorType")
intake = stage_of(FREF, "INTAKE")
check("with NO actorType in the body the stage still completes, derived HUMAN from the principal",
      intake["status"] == "COMPLETE" and intake["completedByType"] == "HUMAN"
      and intake["completedBy"] == "rm.user",
      f"{intake.get('status')} {intake.get('completedByType')} {intake.get('completedBy')}")
faud = wf_audit(FREF)
fadv = [e for e in faud if e["eventType"] == "WORKFLOW_STAGE_ADVANCED"]
check("the advance is stamped HUMAN and names the acting principal",
      len(fadv) >= 1 and all(e["actorType"] == "HUMAN" and e["actor"] == "rm.user" for e in fadv),
      str([(e.get("actor"), e.get("actorType")) for e in fadv]))
check("NOTHING on this instance's trail claims AI — the refused forgeries left no trace",
      len(faud) >= 1 and all(e["actorType"] != "AI" for e in faud),
      str([(e.get("eventType"), e.get("actorType")) for e in faud]))


print("== 10. The AI arm is EARNED: an ACTOR_ROLE-recognised agent, not a body field ==")
AREF = f"WF-AIAGENT-{SUF}"
materialise(AREF)
# Same endpoint, same ordinary stage, NO actorType in the body — only the principal differs.
st, adv = call("POST", f"/workflow/api/workflow/instances/{AREF}/advance",
               {"stageKey": "INTAKE", "note": "agent intake"}, actor=AI_AGENT)
must(st, adv, "advance INTAKE as the directory-recognised AI agent")
aintake = stage_of(AREF, "INTAKE")
check("a principal the ACTOR_ROLE master grants AI_AGENT is recorded AI (not HUMAN)",
      aintake["completedByType"] == "AI" and aintake["completedBy"] == AI_AGENT,
      f"{aintake.get('completedByType')} {aintake.get('completedBy')}")
aadv = [e for e in wf_audit(AREF) if e["eventType"] == "WORKFLOW_STAGE_ADVANCED"]
check("the audit stamp agrees with the stage row: AI, naming the agent principal",
      len(aadv) >= 1 and all(e["actorType"] == "AI" and e["actor"] == AI_AGENT for e in aadv),
      str([(e.get("actor"), e.get("actorType")) for e in aadv]))
# workflow-service injects no LlmClient and calls no model on any path, so an AI stamp here means
# "an AI-agent principal acted", never "a model answered". The event has to say which.
check("the AI event states the narrower claim it can support (observedModelCall false)",
      len(aadv) >= 1 and all(e["detail"].get("aiAgentPrincipal") is True
                             and e["detail"].get("observedModelCall") is False for e in aadv),
      str([e.get("detail") for e in aadv]))
# The gate is unchanged for a RECOGNISED agent — that is the whole governance promise.
gated = next(s for s in must(*call("GET", f"/workflow/api/workflow/instances/{AREF}"),
                             "view AI instance")["stages"] if s.get("humanGate"))
st, err = call("POST", f"/workflow/api/workflow/instances/{AREF}/advance",
               {"stageKey": gated["stageKey"], "note": "agent tries the gate"}, actor=AI_AGENT)
check("a genuine AI agent still cannot satisfy a humanGate stage -> 403", st == 403, f"{st} {err}")


print("== 11. record() stamps who recorded — not 'engine' for everyone ==")
RREF = f"WF-RECORD-{SUF}"
materialise(RREF)
# SPREADING: autonomy=C, humanGate=false. record() has no ordering guard, so a non-current stage
# is fine; the point is the ATTRIBUTION of the stamp it writes.
st, rec = call("POST", f"/workflow/api/workflow/instances/{RREF}/stages/SPREADING/record",
               {"note": "spread recorded"}, actor="rm.user")
must(st, rec, "record SPREADING as a named human")
spreading = stage_of(RREF, "SPREADING")
check("the stage row records the named human who recorded it",
      spreading["status"] == "COMPLETE" and spreading["completedByType"] == "HUMAN"
      and spreading["completedBy"] == "rm.user",
      f"{spreading.get('completedByType')} {spreading.get('completedBy')}")
rec_human = [e for e in wf_audit(RREF) if e["eventType"] == "WORKFLOW_STAGE_RECORDED"
             and e["detail"].get("stageKey") == "SPREADING"]
check("the audit stamp matches that row instead of claiming SYSTEM/engine for every recorder",
      len(rec_human) >= 1
      and all(e["actorType"] == "HUMAN" and e["actor"] == "rm.user" for e in rec_human),
      str([(e.get("actor"), e.get("actorType")) for e in rec_human]))
# The SYSTEM arm of the same method is unchanged — a system principal is still engine/SYSTEM.
st, rec = call("POST", f"/workflow/api/workflow/instances/{RREF}/stages/CAPITAL_PROJECTION/record",
               {"note": "projected"}, actor="engine.workflow")
must(st, rec, "record CAPITAL_PROJECTION as a system principal")
rec_sys = [e for e in wf_audit(RREF) if e["eventType"] == "WORKFLOW_STAGE_RECORDED"
           and e["detail"].get("stageKey") == "CAPITAL_PROJECTION"]
check("a system principal's recorded stage stays SYSTEM, carrying the principal on the detail",
      len(rec_sys) >= 1
      and all(e["actorType"] == "SYSTEM" and e["actor"] == "engine"
              and e["detail"].get("principal") == "engine.workflow" for e in rec_sys),
      str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in rec_sys]))


print("== 12. block / send-back stamp the principal too, both directions; withdraw refuses a system principal ==")
# §6 blocks as a named human, where the old hard-coded audit.human(..) happened to be true. The
# SYSTEM principal is the arm that was false: the transition row carried SYSTEM while the audit
# trail recorded a HUMAN literally named "system" (and send-back hard-coded "HUMAN" on the row
# itself). Both arms are asserted here so neither direction can be reverted unnoticed. Withdraw used to
# be a third such arm (200, stamped SYSTEM); since the owner decision of 2026-12-03 it is the owning RM's
# act, so a system principal is refused it outright (end of this section).
BREF = f"WF-BLOCK-{SUF}"
materialise(BREF)
st, adv = call("POST", f"/workflow/api/workflow/instances/{BREF}/advance",
               {"stageKey": "INTAKE", "note": "intake done"}, actor="rm.user")
must(st, adv, "advance INTAKE on the block-arm instance")
st, blk = call("POST", f"/workflow/api/workflow/instances/{BREF}/stages/KYC_CDD/block",
               {"reason": "awaiting UBO docs"}, actor="system.ops-sweep")
must(st, blk, "block as a system principal")

btx = transitions_of(BREF, "BLOCKED")
check("the BLOCKED transition row records SYSTEM for a system principal",
      len(btx) >= 1
      and all(t["actorType"] == "SYSTEM" and t["actor"] == "system.ops-sweep" for t in btx),
      str([(t.get("actor"), t.get("actorType")) for t in btx]))
bev = [e for e in wf_audit(BREF) if e["eventType"] == "WORKFLOW_STAGE_BLOCKED"]
check("the block stamp agrees with that row instead of naming 'system' as a human",
      len(bev) >= 1
      and all(e["actorType"] == "SYSTEM" and e["actor"] == "engine"
              and e["detail"].get("principal") == "system.ops-sweep" for e in bev),
      str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in bev]))
# Control arm: a named human unblocking is still a named-human act.
st, unb = call("POST", f"/workflow/api/workflow/instances/{BREF}/stages/KYC_CDD/unblock",
               None, actor="cad.maker")
must(st, unb, "unblock as a named human")
uev = [e for e in wf_audit(BREF) if e["eventType"] == "WORKFLOW_STAGE_UNBLOCKED"]
check("a named human's unblock is still stamped HUMAN and names them",
      len(uev) >= 1 and all(e["actorType"] == "HUMAN" and e["actor"] == "cad.maker" for e in uev),
      str([(e.get("actor"), e.get("actorType")) for e in uev]))
# send-back wrote actorType "HUMAN" onto the row unconditionally — for a system principal too.
st, sb = call("POST", f"/workflow/api/workflow/instances/{BREF}/send-back",
              {"toStageKey": "INTAKE", "note": "ops returned the deal"}, actor="system.ops-sweep")
must(st, sb, "send-back as a system principal")
sbtx = transitions_of(BREF, "SENT_BACK")
check("the SENT_BACK row is no longer hard-coded HUMAN for a system principal",
      len(sbtx) >= 1
      and all(t["actorType"] == "SYSTEM" and t["actor"] == "system.ops-sweep" for t in sbtx),
      str([(t.get("actor"), t.get("actorType")) for t in sbtx]))
sbev = [e for e in wf_audit(BREF) if e["eventType"] == "WORKFLOW_SENT_BACK"]
check("the send-back stamp matches it (SYSTEM/engine, principal on the detail)",
      len(sbev) >= 1
      and all(e["actorType"] == "SYSTEM" and e["actor"] == "engine"
              and e["detail"].get("principal") == "system.ops-sweep" for e in sbev),
      str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in sbev]))
# Withdraw is the one path here a system principal no longer takes (owner decision 2026-12-03): ending a case's
# workflow is its owning RM's act, a named person's. Nothing legitimate calls this endpoint as a service (a deal's
# withdrawal reaches the engine as origination's APPLICATION_WITHDRAWN evidence), so a system.* X-Actor here can
# only be a typed name stepping around the owner rule. The refusal is by KIND, before any owner read — this
# instance has no deal of record at all, and the 403 still comes first.
st, wd = call("POST", f"/workflow/api/workflow/instances/{BREF}/withdraw",
              {"note": "ops cancelled the deal"}, actor="system.ops-sweep")
check("a system principal cannot withdraw the case: 403 naming its SYSTEM kind and the named-person rule"
      " (was: 200, stamped SYSTEM)", st == 403 and "SYSTEM" in str(wd) and "named person" in str(wd), f"{st} {wd}")
# A named person holding workflow-advance passes the kind and role checks; the owner rule then asks origination
# whose deal this is. It holds none, so no owner can be named and the withdrawal fails CLOSED.
st, wd2 = call("POST", f"/workflow/api/workflow/instances/{BREF}/withdraw",
               {"note": "end the orphan"}, actor="credit.ops")
check("a WORKFLOW_ADVANCE holder cannot withdraw an instance with no deal of record: 404 naming the missing"
      " application (no owner can be named, so the owner rule fails closed)",
      st == 404 and "holds no application" in str(wd2) and "owner-only" in str(wd2), f"{st} {wd2}")
bv = must(*call("GET", f"/workflow/api/workflow/instances/{BREF}"), "view the block-arm instance after the refusals")
check("...both refusals wrote nothing: the instance is ACTIVE, no WITHDRAWN row, no WORKFLOW_WITHDRAWN line",
      bv["instance"]["status"] == "ACTIVE" and not [t for t in bv["transitions"] if t["kind"] == "WITHDRAWN"]
      and not [e for e in wf_audit(BREF) if e["eventType"] == "WORKFLOW_WITHDRAWN"],
      f"{bv['instance'].get('status')} {[t.get('kind') for t in bv['transitions']]}")


print("== 13. block / unblock / send-back / withdraw are WORKFLOW_ADVANCE acts — and a terminal lifecycle stays terminal ==")
# §4b gates advance() and record(). The four paths here moved the same deal and asked NOBODY: a
# COMPLIANCE-only officer or a name the directory does not hold — each 403 on advance, naming
# workflow-advance — could withdraw the deal (200, stamped HUMAN), block its approval gate, and send a
# WITHDRAWN lifecycle back, which set it ACTIVE again at the target stage (a resurrection). They also
# never asked the directory, so an outage changed nothing for them. §12 above pins the deliberate
# boundary in the other direction: a system.* principal is governed by autonomy, not by a human role,
# and still blocks / sends back (200) — so these refusals are the ROLE gate, not dead routes.
# The instance is a REAL deal's (counterparty and application created by rm.user, so rm.user is the RM of
# record): since the owner decision of 2026-12-03 a withdrawal also needs the deal's owning RM, and the role
# refusals below must still come first — they are asked before the owner is read.
LREF = new_application("LIFEGATE")
materialise(LREF)   # idempotent: origination materialised it on application create
must(*call("POST", f"/workflow/api/workflow/instances/{LREF}/advance",
           {"stageKey": "INTAKE", "note": "intake done"}, actor="rm.user"), "advance INTAKE on the lifecycle-gate instance")
lk = stage_of(LREF, "KYC_CDD")
check("non-vacuity: the instance is ACTIVE at KYC_CDD (IN_PROGRESS) with INTAKE behind it, so a"
      " send-back to INTAKE is a legal target and only the role gate can refuse it",
      lk["status"] == "IN_PROGRESS" and stage_of(LREF, "INTAKE")["status"] == "COMPLETE",
      f"{lk.get('status')} {stage_of(LREF, 'INTAKE').get('status')}")
UNROLED = f"nobody.unroled.{SUF}"
for who, why in (("compliance.officer", "second line of defence (COMPLIANCE)"),
                 (UNROLED, "absent from a healthy ACTOR_ROLE directory")):
    for verb, path, body in (
            ("withdraw", f"/workflow/api/workflow/instances/{LREF}/withdraw", {"note": "end it"}),
            ("send-back", f"/workflow/api/workflow/instances/{LREF}/send-back",
             {"toStageKey": "INTAKE", "note": "rewind it"}),
            ("block", f"/workflow/api/workflow/instances/{LREF}/stages/KYC_CDD/block", {"reason": "pause it"})):
        st, err = call("POST", path, body, actor=who)
        check(f"{who} cannot {verb} a deal — {why} -> 403 naming workflow-advance",
              st == 403 and "workflow-advance" in str(err), f"{st} {err}")
# unblock: a WORKFLOW_ADVANCE holder blocks first, so the refused unblocks have something to act on.
must(*call("POST", f"/workflow/api/workflow/instances/{LREF}/stages/KYC_CDD/block",
           {"reason": "awaiting UBO docs"}, actor="credit.ops"), "block KYC_CDD as a WORKFLOW_ADVANCE holder")
for who in ("compliance.officer", UNROLED):
    st, err = call("POST", f"/workflow/api/workflow/instances/{LREF}/stages/KYC_CDD/unblock", None, actor=who)
    check(f"{who} cannot unblock the stage -> 403 naming workflow-advance",
          st == 403 and "workflow-advance" in str(err), f"{st} {err}")
st, err = call("POST", f"/workflow/api/workflow/instances/{LREF}/stages/KYC_CDD/unblock", None)
check("a blank X-Actor cannot unblock either -> 403 (a blank principal is not an identity)",
      st == 403, f"{st} {err}")
check("...KYC_CDD is still BLOCKED by the holder's reason — no refused unblock moved it",
      stage_of(LREF, "KYC_CDD")["status"] == "BLOCKED"
      and stage_of(LREF, "KYC_CDD").get("blockedReason") == "awaiting UBO docs",
      f"{stage_of(LREF, 'KYC_CDD').get('status')} {stage_of(LREF, 'KYC_CDD').get('blockedReason')}")
must(*call("POST", f"/workflow/api/workflow/instances/{LREF}/stages/KYC_CDD/unblock", None, actor="credit.ops"),
     "unblock KYC_CDD as a WORKFLOW_ADVANCE holder")
lv = must(*call("GET", f"/workflow/api/workflow/instances/{LREF}"), "view the lifecycle-gate instance")
check("every refusal left the lifecycle untouched: ACTIVE, cursor KYC_CDD, KYC_CDD IN_PROGRESS",
      lv["instance"]["status"] == "ACTIVE" and lv["instance"]["currentStageKey"] == "KYC_CDD"
      and stage_of(LREF, "KYC_CDD")["status"] == "IN_PROGRESS",
      f"{lv['instance'].get('status')} {lv['instance'].get('currentStageKey')} {stage_of(LREF, 'KYC_CDD').get('status')}")
refused_actors = {"compliance.officer", UNROLED}
check("no refused act reached the transition rows (only the holder's BLOCKED / UNBLOCKED did)",
      not [t for t in lv["transitions"] if t.get("actor") in refused_actors]
      and [t["actor"] for t in lv["transitions"] if t["kind"] in ("BLOCKED", "UNBLOCKED")] == ["credit.ops", "credit.ops"],
      str([(t.get("kind"), t.get("actor")) for t in lv["transitions"]]))
check("...nor the append-only audit trail",
      not [e for e in wf_audit(LREF) if e.get("actor") in refused_actors
           or (e.get("detail") or {}).get("principal") in refused_actors],
      str([(e.get("eventType"), e.get("actor")) for e in wf_audit(LREF)]))
# The role gate is necessary, no longer sufficient: credit.ops holds workflow-advance (it just blocked and
# unblocked the stage) but is not the deal's owning RM, so the owner rule refuses it, naming the owner.
st, err = call("POST", f"/workflow/api/workflow/instances/{LREF}/withdraw",
               {"note": "deal pulled"}, actor="credit.ops")
check("a WORKFLOW_ADVANCE holder who is not the deal's owning RM cannot withdraw it: 403 naming the owner"
      " (rm.user) and the REASSIGN remedy (owner decision 2026-12-03)",
      st == 403 and "'rm.user'" in str(err) and "REASSIGN" in str(err) and "owner-only" in str(err), f"{st} {err}")
check("...and that refusal wrote nothing either (ACTIVE, no WITHDRAWN row)",
      must(*call("GET", f"/workflow/api/workflow/instances/{LREF}"), "view after the non-owner refusal")
      ["instance"]["status"] == "ACTIVE" and not transitions_of(LREF, "WITHDRAWN"))
# BOTH DIRECTIONS: the same withdraw, by the deal's owning RM (who holds workflow-advance as an RM), ends it.
st, lwd = call("POST", f"/workflow/api/workflow/instances/{LREF}/withdraw",
               {"note": "deal pulled"}, actor="rm.user")
lwd = must(st, lwd, "withdraw as the deal's owning RM")
check("the deal's owning RM withdraws the case the refused principals could not (200, WITHDRAWN)",
      lwd["status"] == "WITHDRAWN", f"{lwd.get('status')}")
lwev = [e for e in wf_audit(LREF) if e["eventType"] == "WORKFLOW_WITHDRAWN"]
check("...stamped HUMAN under the owner's name, the trail naming how it was admitted (OWNER) and the owning RM",
      len(lwev) == 1 and lwev[0]["actorType"] == "HUMAN" and lwev[0]["actor"] == "rm.user"
      and (lwev[0].get("detail") or {}).get("withdrawAuthority") == "OWNER"
      and (lwev[0].get("detail") or {}).get("owningRm") == "rm.user",
      str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in lwev]))
# THE RESURRECTION. A send-back on a terminal instance used to set it ACTIVE again at the target.
# The actor is a WORKFLOW_ADVANCE holder, so only the instance-status guard can refuse this.
st, err = call("POST", f"/workflow/api/workflow/instances/{LREF}/send-back",
               {"toStageKey": "INTAKE", "note": "bring it back"}, actor="credit.ops")
check("send-back on a WITHDRAWN instance -> 409 (was: 200, status ACTIVE, cursor at the target)",
      st == 409 and "WITHDRAWN" in str(err), f"{st} {err}")
# record() is the twin door: recording the cursor stage of a withdrawn deal walked its stages on and,
# at the last one, set the instance COMPLETED — a withdrawal rewritten as a completion.
st, err = call("POST", f"/workflow/api/workflow/instances/{LREF}/stages/KYC_CDD/record",
               {"note": "assert it happened"}, actor="rm.user")
check("record() on a WITHDRAWN instance -> 409 (a terminal lifecycle is not written to)",
      st == 409 and "WITHDRAWN" in str(err), f"{st} {err}")
lv2 = must(*call("GET", f"/workflow/api/workflow/instances/{LREF}"), "view after the refused resurrection")
check("...the instance is still WITHDRAWN at KYC_CDD, KYC_CDD not completed, and no SENT_BACK row exists",
      lv2["instance"]["status"] == "WITHDRAWN" and lv2["instance"]["currentStageKey"] == "KYC_CDD"
      and stage_of(LREF, "KYC_CDD")["status"] != "COMPLETE"
      and not [t for t in lv2["transitions"] if t["kind"] == "SENT_BACK"],
      f"{lv2['instance'].get('status')} {lv2['instance'].get('currentStageKey')} "
      f"{[t.get('kind') for t in lv2['transitions']]}")


print("== 13b. Withdraw case is the owning RM's act — RM heads REASSIGN, they do not withdraw (owner decision 2026-12-03) ==")
# The deal withdrawal (origination, decided 2026-12-02) and the tracker's process-level withdrawal now share one
# rule: only counterparty-service's RM of record for the deal's counterparty withdraws. An absent or departed RM is
# handled by an RM head REASSIGNING the counterparty (accepted by the receiving RM), never by widening who withdraws.
# Identities are governed ACTOR_ROLE records (maker-checker by the seeded access admins), so each refusal below is
# the OWNER rule, not a role 403 in disguise: every one of them holds workflow-advance.
WD_OWNER, WD_NEW, WD_OTHER = f"rm.wdown{SUF}", f"rm.wdnew{SUF}", f"rm.wdoth{SUF}"
for _key, _name in ((WD_OWNER, "Owning RM"), (WD_NEW, "Receiving RM"), (WD_OTHER, "Bystander RM")):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": _key, "payload": {"displayName": f"{_name} (workflow withdraw) {SUF}", "roles": ["RM"]}},
                   actor="config.admin")
    rec = must(st, rec, f"submit the ACTOR_ROLE record {_key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve the ACTOR_ROLE record {_key}")
for _svc in ("workflow", "counterparty"):
    must(*call("POST", f"/{_svc}/api/governance/rbac/cache/invalidate", actor="config.admin"),
         f"invalidate the {_svc}-service ACTOR_ROLE cache")
st, wcp = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"Workflow Withdraw {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"WFWD{SUF}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False, "rmId": WD_OWNER}, actor="rm.user")
wcp = must(st, wcp, "counterparty owned by the seeded RM")
st, wapp = call("POST", "/origination/api/applications", {
    "counterpartyId": wcp["id"], "counterpartyRef": wcp["reference"], "counterpartyName": wcp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 80_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "Capex",
    "collateralType": "PROPERTY", "collateralValue": 100_000_000, "secured": True}, actor="rm.user")
WDREF = must(st, wapp, "application on the seeded RM's counterparty")["reference"]
materialise(WDREF)   # idempotent


def wd_status():
    return must(*call("GET", f"/workflow/api/workflow/instances/{WDREF}"), f"view {WDREF}")["instance"]["status"]


def rm_of_record():
    return must(*call("GET", f"/counterparty/api/counterparties/{wcp['id']}"), "read the counterparty").get("rmId")


check("non-vacuity: the counterparty's RM of record is the seeded owner and the deal's workflow is ACTIVE",
      rm_of_record() == WD_OWNER and wd_status() == "ACTIVE", f"{rm_of_record()} {wd_status()}")
for who, why in ((WD_OTHER, "another RM (holds workflow-advance as RM)"),
                 ("credit.ops", "an operations WORKFLOW_ADVANCE holder"),
                 ("rm.head", "an RM head — the default grants no override; the head reassigns instead")):
    st, err = call("POST", f"/workflow/api/workflow/instances/{WDREF}/withdraw", {"note": "end it"}, actor=who)
    check(f"{who} cannot withdraw the case — {why} -> 403 naming the owner and the REASSIGN remedy",
          st == 403 and f"'{WD_OWNER}'" in str(err) and "REASSIGN" in str(err), f"{st} {err}")
st, err = call("POST", f"/workflow/api/workflow/instances/{WDREF}/withdraw", {"note": "agent ends it"}, actor=AI_AGENT)
check("an AI agent cannot withdraw the case either -> 403 naming its AI kind (a named person's act)",
      st == 403 and "AI" in str(err) and "named person" in str(err), f"{st} {err}")
check("...no refusal moved anything: ACTIVE, no WITHDRAWN row",
      wd_status() == "ACTIVE" and not transitions_of(WDREF, "WITHDRAWN"))
# The owner is absent: the RM head REASSIGNS the counterparty (reason required) and the receiving RM accepts.
INIT = "/counterparty/api/initiation"
st, re1 = call("POST", f"{INIT}/counterparties/{wcp['id']}/ownership/request",
               {"toRm": WD_NEW, "mode": "REASSIGN", "reason": "RM_LEFT_ORGANISATION", "note": "left on 3 Dec"},
               actor="rm.head")
re1 = must(st, re1, "RM head reassigns the absent owner's counterparty")
st, err = call("POST", f"/workflow/api/workflow/instances/{WDREF}/withdraw", {"note": "too early"}, actor=WD_NEW)
check("while the reassignment is PENDING the receiving RM is not yet the owner -> 403 naming the old owner",
      st == 403 and f"'{WD_OWNER}'" in str(err), f"{st} {err}")
must(*call("POST", f"{INIT}/ownership/{re1['id']}/decision?accept=true", actor=WD_NEW),
     "the receiving RM accepts the reassignment")
check("the RM of record moved to the receiving RM on the ACCEPTED transfer", rm_of_record() == WD_NEW, rm_of_record())
st, err = call("POST", f"/workflow/api/workflow/instances/{WDREF}/withdraw", {"note": "my old deal"}, actor=WD_OWNER)
check("the OLD owner can no longer withdraw the case -> 403 naming the NEW owner",
      st == 403 and f"'{WD_NEW}'" in str(err), f"{st} {err}")
check("...still ACTIVE", wd_status() == "ACTIVE")
st, wdw = call("POST", f"/workflow/api/workflow/instances/{WDREF}/withdraw", {"note": "deal pulled"}, actor=WD_NEW)
check("the NEW owner withdraws the case (200, WITHDRAWN)",
      st == 200 and (wdw or {}).get("status") == "WITHDRAWN", f"{st} {wdw}")
wdev = [e for e in wf_audit(WDREF) if e["eventType"] == "WORKFLOW_WITHDRAWN"]
check("...one WORKFLOW_WITHDRAWN line, HUMAN, by the new owner, withdrawAuthority OWNER, owningRm the new owner",
      len(wdev) == 1 and wdev[0]["actorType"] == "HUMAN" and wdev[0]["actor"] == WD_NEW
      and (wdev[0].get("detail") or {}).get("withdrawAuthority") == "OWNER"
      and (wdev[0].get("detail") or {}).get("owningRm") == WD_NEW,
      str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in wdev]))
wdtx = transitions_of(WDREF, "WITHDRAWN")
check("...one WITHDRAWN transition row naming the new owner, HUMAN",
      len(wdtx) == 1 and wdtx[0]["actor"] == WD_NEW and wdtx[0]["actorType"] == "HUMAN",
      str([(t.get("actor"), t.get("actorType")) for t in wdtx]))
st, wa = call("GET", f"/origination/api/applications/{WDREF}")
check("the workflow's end leaves the application's own status alone (not WITHDRAWN: the deal's withdrawal is"
      " origination's act)", st == 200 and wa.get("status") != "WITHDRAWN", f"{st} {(wa or {}).get('status')}")
st, err = call("POST", f"/workflow/api/workflow/instances/{WDREF}/withdraw", {"note": "again"}, actor=WD_NEW)
check("a second withdrawal by the owner is 409 (the instance is terminal) — asked before any owner read",
      st == 409 and "WITHDRAWN" in str(err), f"{st} {err}")


print("== 14. ONE principal kind platform-wide: a DECLARED principalKind decides the workflow actorType ==")
# workflow-service's ActorTypeResolver kept its own copy of the name heuristics (system.* / engine.* ->
# SYSTEM, the AI_AGENT role -> AI, else HUMAN) while helix-common's ActorDirectory.principalKind also reads
# the ACTOR_ROLE record's DECLARED payload.principalKind. The two disagreed for an identity whose declared
# kind contradicts its name. The resolver now delegates to PrincipalKind, so both identities below are
# classified here exactly as every other service classifies them. On the old resolver both were HUMAN —
# with no role, refused WORKFLOW_ADVANCE (403) — so every assertion in this block fails on the old code.
import urllib.parse as _up
SVC_DECL = f"recon.feed.wf{SUF}"          # a human-looking name, DECLARED a SERVICE integration
AI_DECL = f"triage.assist.wf{SUF}"        # DECLARED an AI agent, holding NO AI_AGENT role
for _key, _payload in ((SVC_DECL, {"displayName": f"Recon feed {SUF}", "roles": [], "principalKind": "SERVICE"}),
                       (AI_DECL, {"displayName": f"Triage assistant {SUF}", "roles": [],
                                  "principalKind": "AI_AGENT"})):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": _key, "payload": _payload}, actor="config.admin")
    rec = must(st, rec, f"submit the declared-kind ACTOR_ROLE record {_key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve the declared-kind ACTOR_ROLE record {_key}")
must(*call("POST", "/workflow/api/governance/rbac/cache/invalidate"), "invalidate the workflow ACTOR_ROLE cache")


def _wf_kind(actor):
    s, b = call("GET", f"/workflow/api/governance/rbac/principal?actor={_up.quote(actor)}")
    return s, (b or {})


st, k = _wf_kind(SVC_DECL)
check("non-vacuity: helix-common reads the declared SERVICE identity as SERVICE (the name rule alone would say"
      " nothing) and it holds no role at all",
      st == 200 and k.get("principalKind") == "SERVICE" and k.get("rule") == "ACTOR_ROLE directory"
      and (k.get("roles") or []) == [], f"{st} {k}")
st, k = _wf_kind(AI_DECL)
check("non-vacuity: the declared AI_AGENT identity is AI_AGENT although it holds no AI_AGENT role",
      st == 200 and k.get("principalKind") == "AI_AGENT" and "AI_AGENT" not in (k.get("roles") or []), f"{st} {k}")

KREF = f"WF-KIND-{SUF}"
materialise(KREF)
st, adv = call("POST", f"/workflow/api/workflow/instances/{KREF}/advance",
               {"stageKey": "INTAKE", "note": "feed intake"}, actor=SVC_DECL)
check("the declared SERVICE identity advances the ORDINARY INTAKE stage as a SYSTEM principal (old resolver:"
      " HUMAN with no role -> 403 WORKFLOW_ADVANCE)", st == 200, f"{st} {adv}")
kin = stage_of(KREF, "INTAKE")
check("...the stage row records SYSTEM and names the declared principal",
      kin["status"] == "COMPLETE" and kin.get("completedByType") == "SYSTEM" and kin.get("completedBy") == SVC_DECL,
      f"{kin.get('status')} {kin.get('completedByType')} {kin.get('completedBy')}")
kadv = [t for t in transitions_of(KREF, "ADVANCED") if t.get("actor") == SVC_DECL]
kev = [e for e in wf_audit(KREF) if e["eventType"] == "WORKFLOW_STAGE_ADVANCED"]
check("...the transition row and the audit stamp agree: SYSTEM, the principal carried on the engine stamp's detail",
      len(kadv) == 1 and kadv[0].get("actorType") == "SYSTEM"
      and len(kev) == 1 and kev[0]["actorType"] == "SYSTEM" and kev[0]["detail"].get("principal") == SVC_DECL,
      str(([(t.get("actor"), t.get("actorType")) for t in kadv],
           [(e.get("actor"), e.get("actorType"), e.get("detail")) for e in kev])))
st, err = call("POST", f"/workflow/api/workflow/instances/{KREF}/advance",
               {"stageKey": "KYC_CDD", "actorType": "HUMAN", "note": "claims to be a person"}, actor=SVC_DECL)
check("the declared SERVICE identity may not CLAIM HUMAN in the body (403, naming its SERVICE kind)",
      st == 403 and "SERVICE" in str(err), f"{st} {err}")
kgated = next(s for s in must(*call("GET", f"/workflow/api/workflow/instances/{KREF}"),
                              "view the declared-kind instance")["stages"] if s.get("humanGate"))
st, err = call("POST", f"/workflow/api/workflow/instances/{KREF}/advance",
               {"stageKey": kgated["stageKey"], "note": "feed tries the gate"}, actor=SVC_DECL)
check(f"...and, being non-human, it still cannot satisfy the humanGate stage {kgated['stageKey']} (403)",
      st == 403, f"{st} {err}")
# The owner-only withdrawal refuses a non-person by its KIND, not its name: this identity looks like a person
# ("recon.feed…") and is refused because the directory DECLARES it a SERVICE.
st, err = call("POST", f"/workflow/api/workflow/instances/{KREF}/withdraw", {"note": "feed ends it"}, actor=SVC_DECL)
check("...nor withdraw the case: a DECLARED SERVICE identity is refused by kind (403 naming SYSTEM and the"
      " named-person rule), the instance still ACTIVE",
      st == 403 and "SYSTEM" in str(err) and "named person" in str(err)
      and must(*call("GET", f"/workflow/api/workflow/instances/{KREF}"), "view the declared-kind instance")
      ["instance"]["status"] == "ACTIVE", f"{st} {err}")

K2REF = f"WF-KINDAI-{SUF}"
materialise(K2REF)
st, adv = call("POST", f"/workflow/api/workflow/instances/{K2REF}/advance",
               {"stageKey": "INTAKE", "note": "assistant intake"}, actor=AI_DECL)
check("the declared AI_AGENT identity advances INTAKE (old resolver: HUMAN with no role -> 403)",
      st == 200, f"{st} {adv}")
k2 = stage_of(K2REF, "INTAKE")
k2ev = [e for e in wf_audit(K2REF) if e["eventType"] == "WORKFLOW_STAGE_ADVANCED"]
check("...recorded AI on the stage row and the audit trail, with the narrower aiAgentPrincipal claim",
      k2.get("completedByType") == "AI" and k2.get("completedBy") == AI_DECL
      and len(k2ev) == 1 and k2ev[0]["actorType"] == "AI" and k2ev[0]["actor"] == AI_DECL
      and k2ev[0]["detail"].get("aiAgentPrincipal") is True and k2ev[0]["detail"].get("observedModelCall") is False,
      str((k2.get("completedByType"), k2.get("completedBy"), [(e.get("actorType"), e.get("detail")) for e in k2ev])))
k2gated = next(s for s in must(*call("GET", f"/workflow/api/workflow/instances/{K2REF}"),
                               "view the declared-AI instance")["stages"] if s.get("humanGate"))
st, err = call("POST", f"/workflow/api/workflow/instances/{K2REF}/advance",
               {"stageKey": k2gated["stageKey"], "note": "assistant tries the gate"}, actor=AI_DECL)
check("...and a declared AI agent cannot satisfy a humanGate stage either (403)", st == 403, f"{st} {err}")
# The unchanged arms: a plain named human and a name-rule system principal resolve exactly as before.
st, k = _wf_kind("rm.user")
check("unchanged: rm.user (no declared kind) is still HUMAN", st == 200 and k.get("principalKind") == "HUMAN",
      f"{st} {k}")


print(f"\n== workflow engine e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
