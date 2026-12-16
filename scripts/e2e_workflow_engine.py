#!/usr/bin/env python3
"""
Workflow-ENGINE e2e — exercises the WORKFLOW_DEFINITION engine's parallel-stage
paths (parallelGroup / joinPolicy / queueKey) and the send-back / withdraw guards
that a security review found missing.

It seeds a bespoke, dual-signed WORKFLOW_DEFINITION pack for a run-unique
jurisdiction whose stages fan out into a parallel group (START → {REVIEW_A ||
REVIEW_B, join=ANY} → FINALIZE, with a queueKey on the parallel stages so the
stage-entry case-management mirror fires), then proves:

  * co-entry — completing START opens BOTH parallel siblings IN_PROGRESS;
  * a stage-entry mirror WorkItem is opened on the parallel stage's queue;
  * ANY join — completing one sibling SKIPS the still-open sibling (it is never
    left IN_PROGRESS forever) and advances the cursor past the whole group (fix #5);
  * forward send-back is REJECTED — the target must sit strictly before the
    current stage; a same-ordinal or ahead target is refused (fix #4);
  * send-back / withdraw both require a named actor (blank X-Actor -> 403) (fix #4);
  * a backwards send-back re-enters the stage and REOPENS a fresh mirror task
    (rework) rather than returning the stale COMPLETED one (fix #7);
  * withdraw by the deal's owning RM terminates an ACTIVE instance, and a WORKFLOW_ADVANCE holder who
    is not the owner is refused naming the owner (owner decision 2026-12-03). The withdrawn instances
    are therefore REAL deals' (counterparty + application, the application's jurisdiction / segment
    selecting the bespoke pack), since an instance with no deal of record has no owner (404);
  * MULTI-ACTOR APPROVAL GATES (the committee, as a stage): a gate is refused on a parallel-group
    stage, no single-actor path (advance / record / skip-past / the auto-movement sweep) can close
    an open one, only enum-approving outcomes count, SoD refuses the excluded proposer and a second
    vote from one actor, and block / unblock / send-back / withdraw act on a convened committee
    exactly as they act on any other stage.

Register this suite with the coordinator (run_regression.py SUITES) as
`e2e_workflow_engine`.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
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


def view(ref):
    st, v = call("GET", f"/workflow/api/workflow/instances/{ref}")
    v = must(st, v, f"view {ref}")
    return {s["stageKey"]: s for s in v["stages"]}, v["instance"]


def owned_deal(tag, jur, seg, rm="rm.user"):
    """A REAL deal whose workflow comes from a bespoke pack: origination materialises it on application create from
    the application's own jurisdiction / segment, and the explicit materialise below is idempotent. Its
    counterparty's RM of record is `rm` — since the owner decision of 2026-12-03 only that RM withdraws the
    workflow (an instance with no deal of record has no owner at all: 404). Returns (ref, the instance)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Workflow Engine {tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"WFENG{tag}{SUF}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False, "rmId": rm}, actor="rm.user")
    cp = must(st, cp, f"counterparty for {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": jur, "segment": seg, "facilityType": "TERM_LOAN", "requestedAmount": 50_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 60_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, f"application for {tag}")["reference"]
    st, inst = call("POST", "/workflow/api/workflow/instances",
                    {"applicationReference": ref, "jurisdiction": jur, "segment": seg}, actor="rm.user")
    return ref, must(st, inst, f"materialise {tag}")


def stage_mirrors(ref, stage_key):
    st, subj = call("GET", f"/workflow/api/tasks/subject?type=WorkflowInstance&ref={ref}", actor="engine.workflow")
    subj = must(st, subj, f"subject tasks {ref}")
    return [t for t in subj if t["taskType"] == "STAGE_" + stage_key]


JUR = f"ZZ-ENG-{SUF}"
SEG = "ENGTEST"
CODE = f"workflow_engtest_{SUF}"
Q_A, Q_B = f"ENG_A_{SUF}", f"ENG_B_{SUF}"

print("== 0. Seed a bespoke parallel WORKFLOW_DEFINITION pack (dual-signed) ==")
stages = [
    {"key": "START", "label": "Start", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
    {"key": "REVIEW_A", "label": "Review A", "autonomy": "A", "ai": False, "humanGate": False,
     "slaHours": 24, "parallelGroup": "G1", "joinPolicy": "ANY", "queueKey": Q_A},
    {"key": "REVIEW_B", "label": "Review B", "autonomy": "A", "ai": False, "humanGate": False,
     "slaHours": 24, "parallelGroup": "G1", "joinPolicy": "ANY", "queueKey": Q_B},
    {"key": "FINALIZE", "label": "Finalize", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
]
st, draft = call("POST", "/config/api/rulepacks",
                 {"jurisdiction": JUR, "type": "WORKFLOW_DEFINITION", "code": CODE,
                  "payload": {"segment": SEG, "stages": stages}}, actor="wf.author")
draft = must(st, draft, "draft pack")
pack_id = draft["id"]
st, _ = call("POST", f"/config/api/rulepacks/{pack_id}/signoff?control=policy", actor="wf.policy")
must(st, _, "policy signoff")
st, signed = call("POST", f"/config/api/rulepacks/{pack_id}/signoff?control=model-risk", actor="wf.modelrisk")
signed = must(st, signed, "model-risk signoff")
check("pack is dual-signed and active", signed.get("active") is True, f"{signed.get('active')}")


print("== 1. Materialise an instance from the bespoke pack ==")
APP1 = f"ENG-APP1-{SUF}"
st, mat = call("POST", "/workflow/api/workflow/instances",
               {"applicationReference": APP1, "jurisdiction": JUR, "segment": SEG}, actor="rm.user")
mat = must(st, mat, "materialise APP1")
check("instance ACTIVE from the bespoke pack (not the linear fallback)",
      mat["status"] == "ACTIVE" and mat["definitionCode"] == CODE, f"code={mat.get('definitionCode')}")
by_key, _ = view(APP1)
check("4 stages materialised", len(by_key) == 4, f"{list(by_key)}")
check("START is IN_PROGRESS, parallel siblings PENDING",
      by_key["START"]["status"] == "IN_PROGRESS"
      and by_key["REVIEW_A"]["status"] == "PENDING"
      and by_key["REVIEW_B"]["status"] == "PENDING", f"{[(k, v['status']) for k, v in by_key.items()]}")


print("== 2. Complete START -> BOTH parallel siblings co-enter; a mirror opens ==")
st, adv = call("POST", f"/workflow/api/workflow/instances/{APP1}/advance",
               {"stageKey": "START", "actorType": "SYSTEM", "note": "start done"}, actor="engine.workflow")
adv = must(st, adv, "advance START")
by_key, _ = view(APP1)
check("both parallel siblings are IN_PROGRESS (co-entered)",
      by_key["REVIEW_A"]["status"] == "IN_PROGRESS" and by_key["REVIEW_B"]["status"] == "IN_PROGRESS",
      f"A={by_key['REVIEW_A']['status']} B={by_key['REVIEW_B']['status']}")
mirrors_a = stage_mirrors(APP1, "REVIEW_A")
check("a stage-entry mirror WorkItem opened on the parallel stage's queue",
      len(mirrors_a) == 1 and mirrors_a[0]["queueKey"] == Q_A,
      f"{[(t['taskRef'], t['queueKey'], t['status']) for t in mirrors_a]}")


print("== 3. Send-back guards: blank actor + forward target are rejected (fix #4) ==")
# The named actor in §§3, 5 and 6 is credit.officer (CREDIT_OFFICER, seeded). It used to be
# "credit.head", which the ACTOR_ROLE master does not seed: send-back and withdraw are now
# WORKFLOW_ADVANCE-gated (e2e_workflow §13), so an absent principal would be refused 403 for its
# ROLE — and the 400/409 the forward-target checks below assert would never be reached.
# Blank X-Actor -> 403 regardless of target.
st, err = call("POST", f"/workflow/api/workflow/instances/{APP1}/send-back", {"toStageKey": "START", "note": "x"})
check("send-back with blank actor -> 403", st == 403, f"{st} {err}")
# Forward target (FINALIZE sits after the current REVIEW_A) -> rejected.
st, err = call("POST", f"/workflow/api/workflow/instances/{APP1}/send-back",
               {"toStageKey": "FINALIZE", "note": "jump forward"}, actor="credit.officer")
check("forward send-back (ahead of current) -> rejected", st in (400, 409), f"{st} {err}")
# Same-ordinal target (the current stage itself) is not 'backwards' -> rejected.
st, err = call("POST", f"/workflow/api/workflow/instances/{APP1}/send-back",
               {"toStageKey": "REVIEW_A", "note": "same stage"}, actor="credit.officer")
check("send-back to the current stage (not backwards) -> rejected", st in (400, 409), f"{st} {err}")
by_key, inst = view(APP1)
check("rejected send-backs left the instance untouched (still ACTIVE at REVIEW_A/B)",
      inst["status"] == "ACTIVE" and by_key["REVIEW_A"]["status"] == "IN_PROGRESS", f"{inst.get('status')}")


print("== 4. ANY join: one completion SKIPS the open sibling + advances past the group (fix #5) ==")
st, adv = call("POST", f"/workflow/api/workflow/instances/{APP1}/advance",
               {"stageKey": "REVIEW_A", "actorType": "SYSTEM", "note": "review A done"}, actor="engine.workflow")
adv = must(st, adv, "advance REVIEW_A")
by_key, inst = view(APP1)
check("winning sibling REVIEW_A is COMPLETE", by_key["REVIEW_A"]["status"] == "COMPLETE",
      f"{by_key['REVIEW_A']['status']}")
check("non-winning sibling REVIEW_B is SKIPPED (not left IN_PROGRESS)",
      by_key["REVIEW_B"]["status"] == "SKIPPED", f"{by_key['REVIEW_B']['status']}")
check("cursor advanced past the group to FINALIZE",
      inst["currentStageKey"] == "FINALIZE" and by_key["FINALIZE"]["status"] == "IN_PROGRESS",
      f"cur={inst.get('currentStageKey')} fin={by_key['FINALIZE']['status']}")
# A later advance() on the passed (SKIPPED) sibling must be refused.
st, err = call("POST", f"/workflow/api/workflow/instances/{APP1}/advance",
               {"stageKey": "REVIEW_B", "actorType": "SYSTEM", "note": "too late"}, actor="engine.workflow")
check("advancing an already-SKIPPED sibling -> rejected", st in (400, 409), f"{st} {err}")


print("== 5. Backwards send-back re-enters the stage + REOPENS a fresh mirror (fix #7) ==")
before = len(stage_mirrors(APP1, "REVIEW_A"))
st, sb = call("POST", f"/workflow/api/workflow/instances/{APP1}/send-back",
              {"toStageKey": "REVIEW_A", "note": "rework the review"}, actor="credit.officer")
sb = must(st, sb, "backwards send-back")
by_key, inst = view(APP1)
check("send-back re-armed REVIEW_A to IN_PROGRESS and reset downstream to PENDING",
      inst["currentStageKey"] == "REVIEW_A" and by_key["REVIEW_A"]["status"] == "IN_PROGRESS"
      and by_key["FINALIZE"]["status"] == "PENDING", f"cur={inst.get('currentStageKey')}")
after = len(stage_mirrors(APP1, "REVIEW_A"))
check("re-entry opened a NEW mirror task (rework), not the stale COMPLETED one",
      after == before + 1, f"before={before} after={after}")


print("== 6. Withdraw requires a named actor (fix #4) — and the deal's owning RM (owner decision 2026-12-03) ==")
APP2, mat2 = owned_deal("APP2", JUR, SEG)
check("non-vacuity: APP2 is a real deal whose instance came from the bespoke pack",
      mat2["status"] == "ACTIVE" and mat2["definitionCode"] == CODE, f"{mat2.get('status')} {mat2.get('definitionCode')}")
st, err = call("POST", f"/workflow/api/workflow/instances/{APP2}/withdraw", {"note": "no actor"})
check("withdraw with blank actor -> 403", st == 403, f"{st} {err}")
st, err = call("POST", f"/workflow/api/workflow/instances/{APP2}/withdraw", {"note": "abandon"}, actor="credit.officer")
check("withdraw by a WORKFLOW_ADVANCE holder who is not the deal's owning RM -> 403 naming the owner (rm.user)",
      st == 403 and "'rm.user'" in str(err) and "owner-only" in str(err), f"{st} {err}")
st, wd = call("POST", f"/workflow/api/workflow/instances/{APP2}/withdraw", {"note": "abandon"}, actor="rm.user")
wd = must(st, wd, "withdraw as the deal's owning RM")
check("withdraw by the deal's owning RM terminates the instance", wd["status"] == "WITHDRAWN", f"{wd.get('status')}")


# =====================================================================================
# 7. MULTI-ACTOR APPROVAL GATES — the committee, as a stage
# =====================================================================================
# A committee / DoA quorum used to be a second approval state machine inside decision-service
# (CommitteeVote + its own SoD + its own tally). It is now an engine concept: a stage carrying
# approvalQuorum. These assertions are about the ENGINE only (no decision-service in the loop),
# and they are written so that each one FAILS if the specific guard it names is removed.
#
# A SECOND bespoke pack is authored for them rather than reusing the pack above, because the
# guard that refuses to SKIP past an open gate has to be tested on a stage with humanGate=FALSE
# and a successor after it. On a human-gated stage the pre-existing ordering guard refuses first,
# so the assertion would pass with the new guard deleted — coverage that certifies nothing.
JUR2 = f"ZZ-GATE-{SUF}"
SEG2 = "GATETEST"
CODE2 = f"workflow_gatetest_{SUF}"
PROPOSER = f"gate.proposer.{SUF}"
A1, A2, A3 = f"gate.alice.{SUF}", f"gate.bob.{SUF}", f"gate.carol.{SUF}"
# The convener ADVANCES the instance, and advance() is now role-gated by
# ProtectedAction.WORKFLOW_ADVANCE (previously declared in helix-common and enforced nowhere). So
# the convener has to actually HOLD a permitted role, authored through the governed ACTOR_ROLE
# master with maker != checker like every other master gate in this suite set — not dodged by
# borrowing an actor that happens to be allowed.
#
# This matters for the assertion at the end of section 8 specifically: "with the gate satisfied,
# the same advance now succeeds" is a BOTH-DIRECTIONS control, proving the three earlier refusals
# were about the OPEN GATE and not about the stage being unreachable. A role-403 there would look
# like a pass-shaped failure — the advance still refused, but for an unrelated reason — so the
# control would quietly stop controlling anything.
CONVENER = f"gate.convener.{SUF}"
# ACTOR_ROLE is a governance-control master (config-service GovernanceControlAuthority): its maker and
# checker must each hold ACCESS_ADMIN, so the grants below are authored by the seeded access admins
# rather than by two invented names (which the generic master path used to accept for a role grant).
ACCESS_MAKER, ACCESS_CHECKER = "config.admin", "config.checker"


def seed_convener_principal():
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": CONVENER,
                    "payload": {"displayName": f"Gate convener {SUF}", "roles": ["CREDIT_OPS"]}},
                   actor=ACCESS_MAKER)
    rec = must(st, rec, "submit the convener ACTOR_ROLE record")
    st, ok = call("POST", f"/config/api/masters/records/{rec['id']}/approve",
                  actor=ACCESS_CHECKER)
    must(st, ok, "approve the convener ACTOR_ROLE record")
    st, inv = call("POST", "/workflow/api/governance/rbac/cache/invalidate")
    must(st, inv, "invalidate the workflow-service ACTOR_ROLE cache")


seed_convener_principal()


# The VOTERS are directory principals too, now. recordApproval completes the approval stage once its
# quorum is met, and it used to accept a vote from ANY principal — including these four, which the
# directory did not hold at all — while advance() refused that same class. A vote is now gated by
# ProtectedAction.COMMITTEE_VOTE, so the voters hold a sanctioning role, authored maker != checker.
# The PROPOSER is seeded too, so its refusal below stays the EXCLUSION, not a role 403 in disguise.
def seed_principal(key, roles):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "payload": {"displayName": key, "roles": roles}},
                   actor=ACCESS_MAKER)
    rec = must(st, rec, f"submit ACTOR_ROLE {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=ACCESS_CHECKER),
         f"approve ACTOR_ROLE {key}")


for _who in (A1, A2, A3, PROPOSER):
    seed_principal(_who, ["CREDIT_COMMITTEE"])
must(*call("POST", "/workflow/api/governance/rbac/cache/invalidate"), "invalidate after seeding voters")

print("== 7. Seed a second pack: a gate host with humanGate=false and a successor ==")
stages2 = [
    {"key": "PREP", "label": "Prepare", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
    {"key": "PAR_X", "label": "Parallel X", "autonomy": "A", "ai": False, "humanGate": False,
     "slaHours": 24, "parallelGroup": "G2", "joinPolicy": "ALL"},
    {"key": "PAR_Y", "label": "Parallel Y", "autonomy": "A", "ai": False, "humanGate": False,
     "slaHours": 24, "parallelGroup": "G2", "joinPolicy": "ALL"},
    # humanGate FALSE on purpose — see the note above.
    {"key": "BOARD", "label": "Board approval", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
    {"key": "AFTER", "label": "After the board", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
    {"key": "AUTO_GATE", "label": "Auto-moving gate host", "autonomy": "A", "ai": False,
     "humanGate": False, "slaHours": 24, "autoAdvanceAfterHours": 0},
    {"key": "AUTO_END", "label": "Auto-moving control", "autonomy": "A", "ai": False,
     "humanGate": False, "slaHours": 24, "autoAdvanceAfterHours": 0},
]
st, draft2 = call("POST", "/config/api/rulepacks",
                  {"jurisdiction": JUR2, "type": "WORKFLOW_DEFINITION", "code": CODE2,
                   "payload": {"segment": SEG2, "stages": stages2}}, actor="wf.author")
draft2 = must(st, draft2, "draft gate pack")
must(*call("POST", f"/config/api/rulepacks/{draft2['id']}/signoff?control=policy", actor="wf.policy"),
     "policy signoff gate pack")
st, signed2 = call("POST", f"/config/api/rulepacks/{draft2['id']}/signoff?control=model-risk",
                   actor="wf.modelrisk")
signed2 = must(st, signed2, "model-risk signoff gate pack")
check("gate pack is dual-signed and active", signed2.get("active") is True, f"{signed2.get('active')}")


def gate(ref, key="BOARD"):
    st, g = call("GET", f"/workflow/api/workflow/instances/{ref}/approval-gates/{key}")
    return must(st, g, f"gate {ref}/{key}")


def open_gate(ref, key, quorum, excluded, actor, expect=200):
    return call("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates",
                {"stageKey": key, "quorum": quorum, "excludedActor": excluded,
                 "note": "convened"}, actor=actor)


def approve(ref, key, actor, outcome="APPROVE", role=None, conditions=None, actor_type=None):
    body = {"outcome": outcome, "approverRole": role, "rationale": f"{outcome} by {actor}",
            "conditions": conditions}
    if actor_type is not None:
        body["actorType"] = actor_type
    return call("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates/{key}/record",
                body, actor=actor)


GAPP1 = f"GATE-APP1-{SUF}"
st, _ = call("POST", "/workflow/api/workflow/instances",
             {"applicationReference": GAPP1, "jurisdiction": JUR2, "segment": SEG2}, actor="rm.user")
must(st, _, "materialise GAPP1")

print("== 7a. A gate may not be opened on a parallel-group stage (a sibling join would retire it) ==")
st, err = open_gate(GAPP1, "PAR_X", 2, PROPOSER, CONVENER)
check("gate on a parallelGroup stage -> 400 (a satisfied sibling join would SKIP it)",
      st == 400 and "parallel group" in str(err).lower(), f"{st} {err}")
# BOTH DIRECTIONS — the refusal above is about the parallel group, not about gates being
# unopenable: the very next call opens one on a stage outside any group.
st, g0 = open_gate(GAPP1, "BOARD", 2, PROPOSER, CONVENER)
g0 = must(st, g0, "open gate on BOARD")
check("gate opens on a non-parallel stage: armed, quorum 2, proposer excluded, 0 approvals",
      g0["armed"] is True and g0["quorum"] == 2 and g0["excludedActor"] == PROPOSER
      and g0["approvals"] == 0 and g0["satisfied"] is False and g0["stageStatus"] == "IN_PROGRESS",
      str({k: g0.get(k) for k in ("armed", "quorum", "excludedActor", "approvals", "satisfied", "stageStatus")}))
# NEGATIVE CONTROL for `armed`: a sibling stage of the SAME instance carries no gate, so a 0 here
# is a real distinction rather than the only value this field ever takes.
ungated = gate(GAPP1, "AFTER")
check("a stage with no gate reports armed=false / quorum 0 (so armed discriminates)",
      ungated["armed"] is False and ungated["quorum"] == 0 and ungated["satisfied"] is False,
      str({k: ungated.get(k) for k in ("armed", "quorum", "satisfied")}))
st, g0b = open_gate(GAPP1, "BOARD", 2, PROPOSER, CONVENER)
g0b = must(st, g0b, "re-open identical gate")
check("re-opening a gate on identical terms is idempotent (still 1 round, 0 approvals)",
      g0b["quorum"] == 2 and g0b["approvals"] == 0 and g0b["entryStamp"] == g0["entryStamp"],
      f"{g0b.get('entryStamp')} vs {g0.get('entryStamp')}")

print("== 7b. No single-actor path may close an open gate (advance / record / skip-past) ==")
st, err = call("POST", f"/workflow/api/workflow/instances/{GAPP1}/advance",
               {"stageKey": "BOARD", "note": "just advance it"}, actor=CONVENER)
check("advance() on the gate stage -> 409 while the quorum is unmet", st == 409, f"{st} {err}")
st, err = call("POST", f"/workflow/api/workflow/instances/{GAPP1}/stages/BOARD/record",
               {"note": "assert it happened"}, actor=CONVENER)
check("record() on the gate stage -> 409 while the quorum is unmet", st == 409, f"{st} {err}")
# THE SKIP-PAST TWIN. BOARD has humanGate=false, so the pre-existing ordering guard does NOT fire
# here: with the gate check deleted this advance SUCCEEDS and marks BOARD SKIPPED, retiring the
# committee without a single vote. That is exactly the failure this assertion exists to catch.
st, err = call("POST", f"/workflow/api/workflow/instances/{GAPP1}/advance",
               {"stageKey": "AFTER", "note": "skip the board"}, actor=CONVENER)
check("advance() PAST the gate to a later stage -> 409 (the gate is not humanGate'd, so only the"
      " quorum guard can refuse this)", st == 409, f"{st} {err}")
by2, _ = view(GAPP1)
check("the three refusals left BOARD IN_PROGRESS and AFTER PENDING (nothing half-done)",
      by2["BOARD"]["status"] == "IN_PROGRESS" and by2["AFTER"]["status"] == "PENDING",
      f"BOARD={by2['BOARD']['status']} AFTER={by2['AFTER']['status']}")

print("== 7c. Who may vote: named actor, no body-declared actorType, SoD both ways ==")
st, err = approve(GAPP1, "BOARD", None)
check("approval with blank X-Actor -> 403", st == 403, f"{st} {err}")
st, err = approve(GAPP1, "BOARD", A1, actor_type="AI")
check("a human principal declaring actorType=AI on the gate -> 403 (the body never chooses the"
      " actorType; ActorTypeResolver does)", st == 403, f"{st} {err}")
st, err = approve(GAPP1, "BOARD", A1, outcome="MAYBE")
check("an outcome outside the canonical enum -> 400 (never silently counted as dissent)",
      st == 400, f"{st} {err}")
st, err = approve(GAPP1, "BOARD", PROPOSER)
check("the excluded proposer cannot approve its own gate -> 403", st == 403, f"{st} {err}")

print("== 7d. Only APPROVING outcomes count — derived from the enum, not from the body ==")
st, d1 = approve(GAPP1, "BOARD", A1, outcome="DECLINE", role="BOARD_MEMBER")
d1 = must(st, d1, "record DECLINE")
check("a DECLINE is RECORDED but does not count toward quorum (0 approvals, 1 dissent)",
      d1["approvals"] == 0 and d1["dissents"] == 1 and d1["satisfied"] is False
      and d1["stageStatus"] == "IN_PROGRESS",
      str({k: d1.get(k) for k in ("approvals", "dissents", "satisfied", "stageStatus")}))
st, err = approve(GAPP1, "BOARD", A1)
check("the same actor cannot vote twice in a round -> 403", st == 403, f"{st} {err}")
st, err = open_gate(GAPP1, "BOARD", 3, PROPOSER, CONVENER)
check("the gate's terms cannot be changed once the round has a vote -> 409", st == 409, f"{st} {err}")

st, v1 = approve(GAPP1, "BOARD", A2, role="BOARD_MEMBER")
v1 = must(st, v1, "record approval 1")
check("an APPROVE DOES count (1 of 2) — so the DECLINE result above is a real distinction",
      v1["approvals"] == 1 and v1["dissents"] == 1 and v1["satisfied"] is False,
      str({k: v1.get(k) for k in ("approvals", "dissents", "satisfied")}))
st, err = call("POST", f"/workflow/api/workflow/instances/{GAPP1}/advance",
               {"stageKey": "AFTER", "note": "one vote is surely enough"}, actor=CONVENER)
check("a PARTIAL quorum still refuses the skip-past (1 of 2 is not satisfied)", st == 409, f"{st} {err}")

print("== 7e. Quorum met -> the STAGE completes and the lifecycle moves, through the same helper ==")
st, v2 = approve(GAPP1, "BOARD", A3, role="BOARD_CHAIR", conditions=["Charge perfected"])
v2 = must(st, v2, "record approval 2")
check("quorum met: satisfied + the stage is COMPLETE",
      v2["satisfied"] is True and v2["approvals"] == 2 and v2["stageStatus"] == "COMPLETE",
      str({k: v2.get(k) for k in ("satisfied", "approvals", "stageStatus")}))
by3, inst3 = view(GAPP1)
check("the engine recorded WHO closed it and WHAT KIND of actor they are (server-derived)",
      by3["BOARD"]["completedBy"] == A3 and by3["BOARD"]["completedByType"] == "HUMAN",
      f"{by3['BOARD'].get('completedBy')}/{by3['BOARD'].get('completedByType')}")
check("the cursor advanced past the satisfied gate to AFTER",
      inst3["currentStageKey"] == "AFTER" and by3["AFTER"]["status"] == "IN_PROGRESS",
      f"cur={inst3.get('currentStageKey')} after={by3['AFTER']['status']}")
st, err = approve(GAPP1, "BOARD", f"gate.late.{SUF}")
check("no approval is accepted once the gate has closed -> 409", st == 409, f"{st} {err}")
# BOTH DIRECTIONS on the skip-past guard: the advance refused three times above now succeeds,
# so the refusals were about the OPEN gate and not about this stage being unreachable.
st, adv_ok = call("POST", f"/workflow/api/workflow/instances/{GAPP1}/advance",
                  {"stageKey": "AFTER", "note": "board satisfied"}, actor=CONVENER)
check("with the gate satisfied, the same advance now succeeds (200)", st == 200, f"{st} {adv_ok}")
st, hist = call("GET", f"/workflow/api/workflow/instances/{GAPP1}/approval-gates/BOARD/history")
hist = must(st, hist, "gate history")
check("the round is append-only: all 3 recorded acts survive, dissent included",
      len(hist) == 3 and sorted(h["outcome"] for h in hist) == ["APPROVE", "APPROVE", "DECLINE"],
      str([(h.get("approver"), h.get("outcome")) for h in hist]))
check("every recorded approval carries a SERVER-derived actorType (never a body field)",
      len(hist) >= 1 and all(h.get("approverType") == "HUMAN" for h in hist),
      str([h.get("approverType") for h in hist]))

print("== 7f. Block / unblock / send-back / withdraw act on a committee like any other stage ==")
# A REAL deal (owned by rm.user): the withdrawal at the end of this block is the owning RM's act.
GAPP2, gmat2 = owned_deal("GAPP2", JUR2, SEG2)
check("non-vacuity: GAPP2 is a real deal whose instance came from the gate pack",
      gmat2["status"] == "ACTIVE" and gmat2["definitionCode"] == CODE2,
      f"{gmat2.get('status')} {gmat2.get('definitionCode')}")
st, g2 = open_gate(GAPP2, "BOARD", 2, PROPOSER, CONVENER)
g2 = must(st, g2, "open gate GAPP2")
stamp_before = g2["entryStamp"]

st, _ = call("POST", f"/workflow/api/workflow/instances/{GAPP2}/stages/BOARD/block",
             {"reason": "chair unavailable"}, actor=CONVENER)
must(st, _, "block the gate stage")
st, err = approve(GAPP2, "BOARD", A1)
check("a BLOCKED committee refuses approvals -> 409", st == 409, f"{st} {err}")
st, _ = call("POST", f"/workflow/api/workflow/instances/{GAPP2}/stages/BOARD/unblock", actor=CONVENER)
must(st, _, "unblock the gate stage")
st, ok = approve(GAPP2, "BOARD", A1)
ok = must(st, ok, "approve after unblock")
check("UNBLOCKING resumes voting with the round intact (1 approval, same entry)",
      ok["approvals"] == 1 and ok["entryStamp"] == stamp_before,
      f"{ok.get('approvals')} stamp={ok.get('entryStamp')} vs {stamp_before}")

st, _ = call("POST", f"/workflow/api/workflow/instances/{GAPP2}/send-back",
             {"toStageKey": "PREP", "note": "re-work before the board sits"}, actor=CONVENER)
must(st, _, "send the committee back")
st, err = approve(GAPP2, "BOARD", A2)
check("after a SEND-BACK the committee cannot vote until it is re-convened -> 409", st == 409, f"{st} {err}")
st, g2b = open_gate(GAPP2, "BOARD", 2, PROPOSER, CONVENER)
g2b = must(st, g2b, "re-convene after send-back")
check("re-convening starts a NEW round at 0 approvals with a new entry stamp",
      g2b["approvals"] == 0 and g2b["dissents"] == 0 and g2b["entryStamp"] != stamp_before,
      f"approvals={g2b.get('approvals')} stamp={g2b.get('entryStamp')} vs {stamp_before}")
st, hist2 = call("GET", f"/workflow/api/workflow/instances/{GAPP2}/approval-gates/BOARD/history")
hist2 = must(st, hist2, "gate history after send-back")
check("the superseded round is PRESERVED, not deleted (append-only history keeps the old vote)",
      len(hist2) == 1 and hist2[0]["approver"] == A1 and hist2[0]["entryStamp"] == stamp_before,
      str([(h.get("approver"), h.get("entryStamp")) for h in hist2]))
# BOTH DIRECTIONS: the fresh round really does accept votes (the 409 above was the void round,
# not a permanently dead gate).
st, g2c = approve(GAPP2, "BOARD", A2)
g2c = must(st, g2c, "approve in the fresh round")
check("the fresh round accepts an approval (1 of 2) and does not inherit the old one",
      g2c["approvals"] == 1 and g2c["satisfied"] is False, str(g2c.get("approvals")))

# The convener routes the committee (it holds workflow-advance as CREDIT_OPS) but does not own the deal, so the
# owner rule refuses its withdrawal — the open round is left exactly as it was — and the owning RM withdraws.
st, err = call("POST", f"/workflow/api/workflow/instances/{GAPP2}/withdraw",
               {"note": "deal pulled"}, actor=CONVENER)
check("the committee's convener is not the deal's owning RM: its withdrawal is 403 naming the owner, and the round"
      " still holds its vote", st == 403 and "'rm.user'" in str(err) and gate(GAPP2)["approvals"] == 1, f"{st} {err}")
st, _ = call("POST", f"/workflow/api/workflow/instances/{GAPP2}/withdraw",
             {"note": "deal pulled"}, actor="rm.user")
must(st, _, "withdraw the instance as the deal's owning RM")
st, err = approve(GAPP2, "BOARD", A3)
check("a WITHDRAWN instance refuses approvals -> 409 (the committee dies with the deal)",
      st == 409, f"{st} {err}")

print("== 7g. The auto-movement sweep may not close a committee either ==")
GAPP3 = f"GATE-APP3-{SUF}"
st, _ = call("POST", "/workflow/api/workflow/instances",
             {"applicationReference": GAPP3, "jurisdiction": JUR2, "segment": SEG2}, actor="rm.user")
must(st, _, "materialise GAPP3")
# AUTO_GATE declares autoAdvanceAfterHours=0, so a sweep would move it the moment it is entered.
st, g3 = open_gate(GAPP3, "AUTO_GATE", 2, PROPOSER, CONVENER)
g3 = must(st, g3, "open gate on the auto-advancing stage")
st, sweep1 = call("POST", "/workflow/api/workflow/auto-movement/sweep", {}, actor="engine.sweep")
must(st, sweep1, "auto-movement sweep 1")
g3b = gate(GAPP3, "AUTO_GATE")
check("the sweep DECLINED to auto-advance a stage with an open approval gate",
      g3b["stageStatus"] == "IN_PROGRESS" and g3b["satisfied"] is False and g3b["approvals"] == 0,
      str({k: g3b.get(k) for k in ("stageStatus", "approvals", "satisfied")}))
must(*approve(GAPP3, "AUTO_GATE", A1), "auto-gate approval 1")
st, g3c = approve(GAPP3, "AUTO_GATE", A2)
g3c = must(st, g3c, "auto-gate approval 2")
check("the quorum closes the auto-advancing stage (what the sweep could not do, the vote does)",
      g3c["satisfied"] is True and g3c["stageStatus"] == "COMPLETE",
      str({k: g3c.get(k) for k in ("satisfied", "stageStatus")}))
# BOTH DIRECTIONS / anti-vacuity: the SAME sweep moves the next stage, which declares the same
# auto key and carries NO gate. Without this the check above would also pass if the sweep were
# switched off entirely, or never ran at all.
by4, _ = view(GAPP3)
# COMPLETE is allowed here only because the SCHEDULED sweep runs on its own cron and may already
# have moved this stage between the vote and this read; what the check is for is that the satisfied
# gate ENTERED it (the cursor moved) and that it declares the same auto key the gated stage did.
check("the un-gated successor was entered by the satisfied gate and declares the same auto key",
      by4["AUTO_END"]["status"] in ("IN_PROGRESS", "COMPLETE")
      and by4["AUTO_END"]["autoAdvanceAfterHours"] == 0,
      f"{by4['AUTO_END'].get('status')} auto={by4['AUTO_END'].get('autoAdvanceAfterHours')}")
st, sweep2 = call("POST", "/workflow/api/workflow/auto-movement/sweep", {}, actor="engine.sweep")
must(st, sweep2, "auto-movement sweep 2")
by5, _ = view(GAPP3)
check("the sweep DOES auto-advance the identical stage WITHOUT a gate (so the decline above is"
      " the gate guard, not a dead sweep)",
      by5["AUTO_END"]["status"] in ("COMPLETE", "SKIPPED")
      and by5["AUTO_END"]["completedByType"] == "SYSTEM",
      f"{by5['AUTO_END'].get('status')}/{by5['AUTO_END'].get('completedByType')}")

print("== 7h. The engine's own trail carries the committee acts ==")
st, trail = call("GET", f"/workflow/api/audit/subject?type=WorkflowInstance&id={GAPP1}")
trail = must(st, trail, "workflow audit trail")
opened = [e for e in trail if e.get("eventType") == "WORKFLOW_APPROVAL_GATE_OPENED"]
recorded = [e for e in trail if e.get("eventType") == "WORKFLOW_APPROVAL_RECORDED"]
quorum_met = [e for e in trail if e.get("eventType") == "WORKFLOW_APPROVAL_QUORUM_MET"]
check("the gate opening is on the engine's trail", len(opened) >= 1,
      str(sorted({str(e.get("eventType")) for e in trail})))
check("all three recorded acts are on the trail, stamped HUMAN with the voter named",
      len(recorded) == 3
      and all(e.get("actorType") == "HUMAN" and bool(e.get("actor")) for e in recorded),
      str([(e.get("actor"), e.get("actorType")) for e in recorded]))
check("exactly one QUORUM_MET event — the quorum is met once, not once per later vote",
      len(quorum_met) == 1, str(len(quorum_met)))
check("the QUORUM_MET detail quotes the arithmetic it acted on",
      len(quorum_met) >= 1
      and all((e.get("detail") or {}).get("quorum") == 2
              and (e.get("detail") or {}).get("approvals") == 2 for e in quorum_met),
      str([(e.get("detail") or {}) for e in quorum_met]))


print("== 7i. Who may convene, re-arm and vote — the directory, in both directions ==")
GAPP4 = f"GATE-APP4-{SUF}"
must(*call("POST", "/workflow/api/workflow/instances",
           {"applicationReference": GAPP4, "jurisdiction": JUR2, "segment": SEG2}, actor="rm.user"),
     "materialise GAPP4")
st, err = open_gate(GAPP4, "BOARD", 2, PROPOSER, None)
check("a gate cannot be opened with a blank X-Actor -> 403", st == 403, f"{st} {err}")
st, err = open_gate(GAPP4, "BOARD", 2, PROPOSER, "compliance.officer")
check("a second-line principal cannot convene a committee -> 403 naming workflow-advance",
      st == 403 and "workflow-advance" in str(err), f"{st} {err}")
st, g4 = open_gate(GAPP4, "BOARD", 2, PROPOSER, CONVENER)
g4 = must(st, g4, "convene GAPP4 as the authorised convener")
check("...while the authorised convener opens it (quorum 2, proposer excluded)",
      g4["armed"] is True and g4["quorum"] == 2 and g4["excludedActor"] == PROPOSER, str(g4))
# Re-arming a LIVE, empty round: the convener may correct it, nobody else may lower it.
st, err = open_gate(GAPP4, "BOARD", 1, None, A1)
check("another principal cannot re-arm the live round at a lower quorum without the exclusion -> 403",
      st == 403 and "convener" in str(err), f"{st} {err}")
g4x = gate(GAPP4)
check("...and the gate's terms are exactly as convened",
      g4x["quorum"] == 2 and g4x["excludedActor"] == PROPOSER, str((g4x["quorum"], g4x["excludedActor"])))
st, g4c = open_gate(GAPP4, "BOARD", 3, PROPOSER, CONVENER)
g4c = must(st, g4c, "the convener corrects its own empty round")
check("the convener CAN correct the empty round it convened (quorum 2 -> 3)",
      g4c["quorum"] == 3, str(g4c.get("quorum")))
for who, why in (("compliance.officer", "second line of defence"),
                 ("analyst.user", "first-line role with no sanctioning authority"),
                 (f"gate.stranger.{SUF}", "absent from the directory")):
    st, err = approve(GAPP4, "BOARD", who)
    check(f"{who} cannot vote — {why} -> 403 naming committee-vote",
          st == 403 and "committee-vote" in str(err), f"{st} {err}")
g4v = gate(GAPP4)
check("no refused vote reached the round", g4v["approvals"] == 0 and g4v["dissents"] == 0,
      str((g4v["approvals"], g4v["dissents"])))
st, ok4 = approve(GAPP4, "BOARD", A1)
ok4 = must(st, ok4, "a sanctioning principal votes")
check("BOTH DIRECTIONS: a CREDIT_COMMITTEE holder's vote lands (1 of 3)",
      ok4["approvals"] == 1 and ok4["quorum"] == 3, str((ok4.get("approvals"), ok4.get("quorum"))))


print("== 7j. The cursor never leapfrogs an open gate ==")
GAPP5 = f"GATE-APP5-{SUF}"
must(*call("POST", "/workflow/api/workflow/instances",
           {"applicationReference": GAPP5, "jurisdiction": JUR2, "segment": SEG2}, actor="rm.user"),
     "materialise GAPP5")
must(*open_gate(GAPP5, "BOARD", 2, PROPOSER, CONVENER), "convene BOARD while the lifecycle is at PREP")
for key in ("PREP", "PAR_X", "PAR_Y"):
    st, adv = call("POST", f"/workflow/api/workflow/instances/{GAPP5}/advance",
                   {"stageKey": key, "note": "pre-board work"}, actor=CONVENER)
    must(st, adv, f"advance {key} with the board convened")
by7, inst7 = view(GAPP5)
check("completing the stages BEFORE an open gate stops the cursor ON the gate — it does not enter"
      " the stage beyond it while the committee is still voting",
      by7["AFTER"]["status"] == "PENDING" and by7["BOARD"]["status"] == "IN_PROGRESS"
      and inst7.get("currentStageKey") == "BOARD",
      f"AFTER={by7['AFTER']['status']} BOARD={by7['BOARD']['status']} cursor={inst7.get('currentStageKey')}")
must(*approve(GAPP5, "BOARD", A1), "board vote 1")
must(*approve(GAPP5, "BOARD", A2), "board vote 2")
by7b, inst7b = view(GAPP5)
check("BOTH DIRECTIONS: once the quorum is met the cursor moves past the gate as before",
      by7b["BOARD"]["status"] == "COMPLETE" and by7b["AFTER"]["status"] == "IN_PROGRESS"
      and inst7b.get("currentStageKey") == "AFTER",
      f"BOARD={by7b['BOARD']['status']} AFTER={by7b['AFTER']['status']} cursor={inst7b.get('currentStageKey')}")


print("== 7k. A non-HUMAN principal closes NO gated / autonomy=D stage on ANY path ==")
# The autonomy contract held only on the TARGET of advance/record. On both seeded packs PRICING is
# autonomy=D with humanGate=false, and advance() CARRIES every open stage before its target to
# SKIPPED — so an engine.* principal, a recognised AI agent, or a denied human presenting system.*
# could advance CREDIT_PROPOSAL (autonomy=C) and retire the pricing decision unseen. The same side
# door existed on a satisfied parallel-group join and on completing the lifecycle over a stage left
# open behind the cursor. Each is refused before anything is mutated; a named HUMAN control passes.
AI_AGENT = f"ai.agent.eng{SUF}"
seed_principal(AI_AGENT, ["AI_AGENT"])
must(*call("POST", "/workflow/api/governance/rbac/cache/invalidate"), "invalidate after seeding the AI agent")
NON_HUMAN = (("engine.workflow", "SYSTEM", "an engine.* principal"),
             (AI_AGENT, "AI", "a recognised AI agent"),
             ("system.compliance.officer", "SYSTEM", "a denied human presenting system.*"))


def trail_of(ref):
    st, t = call("GET", f"/workflow/api/audit/subject?type=WorkflowInstance&id={ref}")
    return must(st, t, f"trail {ref}")


def events_for(ref, event_type, stage_key):
    return [e for e in trail_of(ref) if e.get("eventType") == event_type
            and (e.get("detail") or {}).get("stageKey") == stage_key]


# ---- (1) the carry over an open PRICING (seeded IN-RBI mid-corporate pack) ----
PREF = f"ENG-PRICING-{SUF}"
must(*call("POST", "/workflow/api/workflow/instances",
           {"applicationReference": PREF, "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE"},
           actor="rm.user"), "materialise the seeded-pack instance")
for key, who in (("INTAKE", "rm.user"), ("KYC_CDD", "credit.ops"), ("SPREADING", "rm.user"),
                 ("SPREAD_CONFIRM", "credit.officer"), ("RATING", "credit.officer"),
                 ("CAPITAL_PROJECTION", "rm.user")):
    must(*call("POST", f"/workflow/api/workflow/instances/{PREF}/advance",
               {"stageKey": key, "note": f"{key} done"}, actor=who), f"advance {key} on {PREF}")
pk, pinst = view(PREF)
check("non-vacuity: PRICING is autonomy=D, humanGate=false and OPEN (the cursor); CREDIT_PROPOSAL is"
      " autonomy=C and PENDING after it",
      pk["PRICING"]["autonomy"] == "D" and pk["PRICING"]["humanGate"] is False
      and pk["PRICING"]["status"] == "IN_PROGRESS" and pinst["currentStageKey"] == "PRICING"
      and pk["CREDIT_PROPOSAL"]["autonomy"] == "C" and pk["CREDIT_PROPOSAL"]["status"] == "PENDING"
      and pk["PRICING"]["ordinal"] < pk["CREDIT_PROPOSAL"]["ordinal"],
      str({k: (pk[k]["autonomy"], pk[k]["humanGate"], pk[k]["status"]) for k in ("PRICING", "CREDIT_PROPOSAL")}))
for who, expect_type, why in NON_HUMAN:
    st, err = call("POST", f"/workflow/api/workflow/instances/{PREF}/advance",
                   {"stageKey": "CREDIT_PROPOSAL", "note": "skip the pricing decision"}, actor=who)
    check(f"{why} ({who}) advancing CREDIT_PROPOSAL over an open PRICING -> 403 naming PRICING",
          st == 403 and "PRICING" in str(err) and "autonomy=D" in str(err), f"{st} {err}")
pk2, pinst2 = view(PREF)
check("...PRICING untouched (IN_PROGRESS, never closed) and CREDIT_PROPOSAL still PENDING",
      pk2["PRICING"]["status"] == "IN_PROGRESS" and pk2["PRICING"].get("completedAt") is None
      and pk2["CREDIT_PROPOSAL"]["status"] == "PENDING" and pinst2["currentStageKey"] == "PRICING",
      str((pk2["PRICING"]["status"], pk2["CREDIT_PROPOSAL"]["status"], pinst2.get("currentStageKey"))))
check("...and no trail event for either stage reached the append-only trail",
      not events_for(PREF, "WORKFLOW_STAGE_ADVANCED", "CREDIT_PROPOSAL")
      and not events_for(PREF, "WORKFLOW_STAGE_ADVANCED", "PRICING"),
      str([(e.get("actor"), e.get("detail")) for e in trail_of(PREF)
           if e.get("eventType") == "WORKFLOW_STAGE_ADVANCED"][-3:]))
# The type each principal resolves to is what the refusal is about — prove it is the derivation the
# suite claims (a denied human typed HUMAN would be refused for a different reason).
st, err = call("POST", f"/workflow/api/workflow/instances/{PREF}/advance",
               {"stageKey": "CREDIT_PROPOSAL", "actorType": "SYSTEM", "note": "x"},
               actor="system.compliance.officer")
check("non-vacuity: 'system.compliance.officer' resolves to SYSTEM (the actorType cross-check agrees,"
      " so the 403 is the autonomy refusal, not a forgery refusal)",
      st == 403 and "autonomy=D" in str(err) and "derived from the request" not in str(err), f"{st} {err}")
# CONTROL: a named HUMAN with workflow-advance (an RM) makes the very same advance, carrying PRICING —
# the pre-existing human contract, unchanged.
st, ok = call("POST", f"/workflow/api/workflow/instances/{PREF}/advance",
              {"stageKey": "CREDIT_PROPOSAL", "note": "RM routes past pricing"}, actor="rm.user")
check("RM CONTROL: rm.user advances CREDIT_PROPOSAL (200), PRICING carried SKIPPED",
      st == 200, f"{st} {ok}")
pk3, _ = view(PREF)
check("...CREDIT_PROPOSAL COMPLETE by the RM, PRICING SKIPPED",
      pk3["CREDIT_PROPOSAL"]["status"] == "COMPLETE" and pk3["CREDIT_PROPOSAL"]["completedBy"] == "rm.user"
      and pk3["PRICING"]["status"] == "SKIPPED",
      str((pk3["CREDIT_PROPOSAL"]["status"], pk3["PRICING"]["status"])))

# ---- (2) a join cannot retire a humanGate sibling, (3) nor the lifecycle complete over one ----
JUR3 = f"ZZ-CLOSE-{SUF}"
SEG3 = "CLOSETEST"
stages3 = [
    {"key": "PX", "label": "Ordinary sibling", "autonomy": "A", "ai": False, "humanGate": False,
     "slaHours": 24, "parallelGroup": "G3", "joinPolicy": "ANY"},
    {"key": "PH", "label": "Human-gated sibling", "autonomy": "A", "ai": False, "humanGate": True,
     "slaHours": 24, "parallelGroup": "G3", "joinPolicy": "ANY"},
    {"key": "END", "label": "After the group", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
]
stages4 = [
    {"key": "P0", "label": "Decision stage", "autonomy": "D", "ai": False, "humanGate": False, "slaHours": 24},
    {"key": "GATE", "label": "Ordinary gate host", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
    {"key": "LAST", "label": "Last stage", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
]
for code, seg, stg in ((f"workflow_join_{SUF}", SEG3, stages3), (f"workflow_strand_{SUF}", f"{SEG3}2", stages4)):
    st, d3 = call("POST", "/config/api/rulepacks",
                  {"jurisdiction": JUR3, "type": "WORKFLOW_DEFINITION", "code": code,
                   "payload": {"segment": seg, "stages": stg}}, actor="wf.author")
    d3 = must(st, d3, f"draft {code}")
    must(*call("POST", f"/config/api/rulepacks/{d3['id']}/signoff?control=policy", actor="wf.policy"),
         f"policy signoff {code}")
    s3 = must(*call("POST", f"/config/api/rulepacks/{d3['id']}/signoff?control=model-risk",
                    actor="wf.modelrisk"), f"model-risk signoff {code}")
    check(f"{code} is dual-signed and active", s3.get("active") is True, str(s3.get("active")))


def materialise3(ref, seg):
    m = must(*call("POST", "/workflow/api/workflow/instances",
                   {"applicationReference": ref, "jurisdiction": JUR3, "segment": seg}, actor="rm.user"),
             f"materialise {ref}")
    return m


JREF = f"ENG-JOIN-{SUF}"
materialise3(JREF, SEG3)
jk, _ = view(JREF)
check("non-vacuity: both siblings co-entered IN_PROGRESS (PH humanGate, ANY join)",
      jk["PX"]["status"] == "IN_PROGRESS" and jk["PH"]["status"] == "IN_PROGRESS" and jk["PH"]["humanGate"] is True,
      str((jk["PX"]["status"], jk["PH"]["status"])))
for who, _t, why in NON_HUMAN:
    st, err = call("POST", f"/workflow/api/workflow/instances/{JREF}/advance",
                   {"stageKey": "PX", "note": "complete the ordinary sibling"}, actor=who)
    check(f"{why}: completing PX would satisfy the ANY join and RETIRE the humanGate PH -> 403 naming PH",
          st == 403 and "PH" in str(err) and "human-gated" in str(err), f"{st} {err}")
st, err = call("POST", f"/workflow/api/workflow/instances/{JREF}/stages/PX/record",
               {"note": "assert it"}, actor="engine.workflow")
check("...the record() twin is refused the same way (the join is the same door)",
      st == 403 and "PH" in str(err), f"{st} {err}")
jk2, _ = view(JREF)
check("...both siblings untouched (no SKIPPED humanGate, PX not completed)",
      jk2["PX"]["status"] == "IN_PROGRESS" and jk2["PH"]["status"] == "IN_PROGRESS"
      and jk2["END"]["status"] == "PENDING", str((jk2["PX"]["status"], jk2["PH"]["status"])))
st, ok = call("POST", f"/workflow/api/workflow/instances/{JREF}/advance",
              {"stageKey": "PX", "note": "a named human completes it"}, actor=CONVENER)
jk3, _ = view(JREF)
check("HUMAN CONTROL: a WORKFLOW_ADVANCE holder completes PX (200) and the ANY join retires PH as before",
      st == 200 and jk3["PX"]["status"] == "COMPLETE" and jk3["PH"]["status"] == "SKIPPED"
      and jk3["END"]["status"] == "IN_PROGRESS", f"{st} {(jk3['PX']['status'], jk3['PH']['status'])}")

SREF = f"ENG-STRAND-{SUF}"
materialise3(SREF, f"{SEG3}2")
must(*open_gate(SREF, "GATE", 1, None, CONVENER), "convene GATE while P0 is still open")
must(*approve(SREF, "GATE", A1), "a named human satisfies GATE (quorum 1)")
sk, sinst = view(SREF)
check("non-vacuity: P0 (autonomy=D) is still open BEHIND the cursor, which sits on LAST",
      sk["P0"]["status"] == "IN_PROGRESS" and sk["GATE"]["status"] == "COMPLETE"
      and sk["LAST"]["status"] == "IN_PROGRESS" and sinst["currentStageKey"] == "LAST",
      str({k: v["status"] for k, v in sk.items()}) + f" cursor={sinst.get('currentStageKey')}")
for who, _t, why in NON_HUMAN:
    st, err = call("POST", f"/workflow/api/workflow/instances/{SREF}/stages/LAST/record",
                   {"note": "record the last stage"}, actor=who)
    check(f"{why}: recording LAST would COMPLETE the lifecycle with P0 open behind the cursor -> 403"
          f" naming P0", st == 403 and "P0" in str(err), f"{st} {err}")
sk2, sinst2 = view(SREF)
check("...the lifecycle is still ACTIVE, LAST still open, P0 still open — and no RECORDED event",
      sinst2["status"] == "ACTIVE" and sk2["LAST"]["status"] == "IN_PROGRESS" and sk2["P0"]["status"] == "IN_PROGRESS"
      and not events_for(SREF, "WORKFLOW_STAGE_RECORDED", "LAST"),
      str((sinst2.get("status"), sk2["LAST"]["status"], sk2["P0"]["status"])))

# The quorum-meeting VOTE is the same door: convene LAST at quorum 1 and let an engine principal vote.
VREF = f"ENG-STRANDV-{SUF}"
materialise3(VREF, f"{SEG3}2")
must(*open_gate(VREF, "LAST", 1, None, CONVENER), "convene LAST while P0 is still open")
st, err = approve(VREF, "LAST", "engine.workflow")
check("a SYSTEM vote that would meet the quorum and COMPLETE the lifecycle over P0 -> 403 naming P0",
      st == 403 and "P0" in str(err), f"{st} {err}")
gv = gate(VREF, "LAST")
check("...refused BEFORE the vote was persisted: 0 approvals, the gate still open, lifecycle ACTIVE",
      gv["approvals"] == 0 and gv["stageStatus"] == "IN_PROGRESS" and gv["instanceStatus"] == "ACTIVE",
      str({k: gv.get(k) for k in ("approvals", "stageStatus", "instanceStatus")}))
st, ok = approve(VREF, "LAST", A1)
check("HUMAN CONTROL: a sanctioning human's vote on the same gate lands (200) and completes the lifecycle",
      st == 200 and ok.get("satisfied") is True and ok.get("instanceStatus") == "COMPLETED", f"{st} {ok}")
st, ok = call("POST", f"/workflow/api/workflow/instances/{SREF}/stages/LAST/record",
              {"note": "a named human records it"}, actor=CONVENER)
check("HUMAN CONTROL: a WORKFLOW_ADVANCE holder records LAST (200) — the refusal above was the principal type",
      st == 200 and ok.get("status") == "COMPLETED", f"{st} {ok}")


print(f"\n==== workflow-engine e2e: {PASS} passed, {FAIL} failed ====")
sys.exit(1 if FAIL else 0)
