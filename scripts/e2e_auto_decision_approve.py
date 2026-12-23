#!/usr/bin/env python3
"""
BDB week 3, lane b — H.3 APPROVE_AND_DECLINE end to end, through the gateway on the integrated stack.

Asserts:
  * VALIDATOR / ACTIVATION — an approving scheme missing any one of the ten evidence items, approveCaps, a cap above
    the scheme's maxAmount, a cap in another currency, an advisory approveWhen fact, an advisory cap key or value, more
    than 20 standard conditions, a QA outcome list without AUTO_APPROVE, a QA rate of 0, one approve drift key without
    the other and a bureau-only cap are each 400 at draft, the message naming the problem; the sign-off re-runs the
    validator on the STORED draft (409 naming the problem: a decline reason retired since the draft, and — where the
    live config.db is reachable — each draft case above stored as the draft's payload, else a SKIP naming the store
    kind; a draft row no longer unsigned and inactive is a FAIL); an APPROVE_AND_DECLINE version's author (holding
    the signer's role) and the lane's service principal are 403 as signers, the model-risk sign-off is 409 until that
    signer recorded the impact preview, and a line that never ran DECLINE_ONLY is 409 AUTO_DECISION_ROLLOUT_ORDER at
    its activating sign-off (owner decision 1).
  * THE HUMAN ROUTE — a lane-OFF control route is the reference: every REFER below (and the DECLINE_ONLY
    APPROVAL_NOT_AUTOMATED one) routes exactly as people's route — requiredAuthority, committee, quorum, rule, routed
    exposure and DoA pin equal to the read-only exposure-norms preview of the same deal, the routing basis's norm
    evaluation and escalation equal to it, the basis / decision-row / APPROVAL_ROUTED detail keys equal to the lane-OFF
    route's, no lane field on the row, and the trail one APPROVAL_ROUTED + one AUTO_DECISION_REFERRED, no
    AUTO_DECISION_MADE, EXPOSURE_NORM_ESCALATED only when the norms lift.
  * THE AUTO_APPROVE WRITE — DECIDED / APPROVE, decisionMode AUTOMATED, decidedBy policy:<code>@<v>, authorisedBy the
    two signers, requiredAuthority / deciderRole AUTOMATED_POLICY; pins: approveCaps, the dry DoA tier, the standard
    conditions; AUTO_DECISION_MADE (SYSTEM, deterministic, no model call); application APPROVED through the outbox
    (statusBasis LIFECYCLE, statusDecisionId the approval); the workflow's APPROVAL stage closed by the policy admission
    (attributed to the marker, SYSTEM, evidence CREDIT_DECISION_DECIDED_BY_POLICY on decision:<id>) and the cursor past
    it; rating / pricing / capital / spread byte-identical. A scheme with standard conditions is CONDITIONAL_APPROVE
    with the titles and SANCTION CPs (CONDITIONALLY_APPROVED, LIFECYCLE-derived).
  * THE LANE'S CHECKS — APPROVAL_CAP (tenor, amount and PD above their caps), MISSING_EVIDENCE (the price of record not
    accepted, a deviation of record, an exposure-norm breach under a transient EXPOSURE_LIMITS revision),
    APPROVAL_AUTHORITY (the DoA tier above maxAuthority), APPROVAL_ELIGIBILITY (an overridden SOFT exception),
    STANDING_DECISION (a re-route over an automated approval): each a REFER to people with the gate's input stored;
    replay reproduces every one, and the approvals.
  * A decline rule still AUTO_DECLINEs under APPROVE_AND_DECLINE.
  * THE IMPACT PREVIEW of an APPROVE_AND_DECLINE candidate lists a deal people DECLINED that it would approve (on the
    lane's stored inputs, with the people's reason codes, acted on as AUTO_APPROVE) and acts on a REFER as REFER.
  * NOTICES — the internal approved notice reaches the route's roles and the router, never `policy:` as a person; the
    applicant leg is HELD until a named non-signer releases it.
  * PEOPLE'S REVIEW — override of an approval: APPROVE 400, RM / signer 403, a person below the tier the case routes to
    now 403, a person with the routed authority DECLINEs it (append-only: the automated row byte-identical; origination
    APPROVED -> PENDING_APPROVAL -> DECLINED on the override's decision; the workflow reopened, APPROVAL and every later
    stage re-armed, then DECLINED); after the window 409 OVERRIDE_WINDOW_CLOSED (decided_at aged in the live
    decision.db, else a SKIP naming the store kind; a row that is not that decision is a FAIL); appeal of an approval
    409; after CAD opens, override 409 AUTO_APPROVAL_IN_CAD; CAD and the limit release are run by people on an
    automated approval.
  * QA samples an automated approval as AUTO_APPROVE; at a rate of 0.5 each approval is sampled exactly when the
    recomputed SHA-256 score is below the rate (a sampled and an unsampled one asserted); on a sampled approval the
    review is 400 without a reason, 403 for a signer of the policy who holds the reviewer role, 200 for a reviewer, and
    its WorkItem closes; the kill switch REFERs approvals; the AUTO_DECISIONS dataset states the override (count 1, the
    override's routed decision).
The suite restores the jurisdiction's AUTO_DECISION_POLICY to OFF (and EXPOSURE_LIMITS to its original payload)
before it exits.
"""
import copy
import hashlib
import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF, q, canon  # noqa: E402
import _auto_decision_harness as A  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data")

SA, SC, SK, SU, SE, SD = A.SCHEME, A.SCHEME + "C", A.SCHEME + "K", A.SCHEME + "U", A.SCHEME + "E", A.SCHEME + "D"
SM = A.SCHEME + "M"
SX, SP, SQ, SW = A.SCHEME + "X", A.SCHEME + "P", A.SCHEME + "Q", A.SCHEME + "W"
AMOUNT = 20_000_000
CTRL = "/decision/api/auto-decision/control"
DECIDERS = ["credit.officer", "cro", "credit.head"]
CONDITIONS = [{"code": "STD_INSURANCE", "title": "Insurance of the financed assets, bank as loss payee",
               "mandatory": True},
              {"code": "STD_FINANCIALS", "title": "Audited financials within 180 days of year end", "mandatory": True}]
QA_SIGNER = "policy.w3bqa"   # a policy signer who ALSO holds CREDIT_OFFICER (the QA reviewer role)
ANALYST = "analyst.w3b"      # a person holding no credit authority
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
# Scheme P's approveCaps.maxPd: half the probed PD of its own deal, set before the first activation (never a constant).
PD_CAP = [None]

# The approve rate's drift on scheme C: one approval in a window that expects none (a deliberate breach).
DRIFT = {"windowDays": 30, "minVolume": 1, "expectedApproveRate": 0.0, "maxApproveRateDeviation": 0.1}

ROUTE_KEYS = ("requiredAuthority", "committeeMode", "quorumRequired", "ruleApplied", "routedExposure", "doaPackCode",
              "doaPackVersion")
LANE_KEYS = ("decidedByPolicy", "policyPackVersion", "authorisedBy", "pins", "reasonCodes")
COMMITTEE_KEYS = ("approvalGateStageKey", "committeeLabel", "committeeComposition")


def schemes():
    return [A.scheme(SA), A.scheme(SC, conditions=CONDITIONS, driftThresholds=DRIFT),
            A.scheme(SK, caps={"maxAmount": 100_000_000, "maxTenorMonths": 12, "maxPd": 1.0, "maxAuthority": "CRO"}),
            A.scheme(SU, caps={"maxAmount": 100_000_000, "maxTenorMonths": 120, "maxPd": 1.0, "maxAuthority": "RM"}),
            A.scheme(SM, caps={"maxAmount": 100_000_000, "maxTenorMonths": 120, "maxPd": 1.0,
                               "maxAuthority": "CREDIT_COMMITTEE"}),
            A.scheme(SE), A.scheme(SD, approve=False, decline_pd=0.0),
            A.scheme(SX, caps={"maxAmount": AMOUNT - 1, "maxTenorMonths": 120, "maxPd": 1.0, "maxAuthority": "CRO"}),
            A.scheme(SP, caps={"maxAmount": 100_000_000, "maxTenorMonths": 120,
                               "maxPd": PD_CAP[0] if PD_CAP[0] is not None else 1.0, "maxAuthority": "CRO"}),
            A.scheme(SQ), A.scheme(SW)]


def pack_payload():
    return A.policy("APPROVE_AND_DECLINE", schemes=schemes(), qaSampleRate=1.0)


def evaluations(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto-decisions"), f"auto-decisions {ref}")["evaluations"]


def replay(eid):
    return must(*call("GET", f"/decision/api/auto-decisions/{eid}/replay"), f"replay {eid}")


def history(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/history"), f"history {ref}")


def automated(ref):
    return [h for h in history(ref) if h.get("decisionMode") == "AUTOMATED"]


def route(ref, actor="credit.ops"):
    return must(*call("POST", f"/decision/api/decisions/{ref}/route", actor=actor), f"route {ref}")


def wait_status(ref, want, timeout=40):
    st = None
    for _ in range(timeout):
        _, app = call("GET", f"/origination/api/applications/{ref}")
        st = (app or {}).get("status") if isinstance(app, dict) else None
        if st == want:
            return st
        time.sleep(1)
    return st


def notifications(ref, event):
    st, rows = call("GET", f"/decision/api/notifications?subjectRef={q(ref)}&eventType={q(event)}")
    return rows if st == 200 and isinstance(rows, list) else []


def internal(rows):
    return [n for n in rows if "APPLICANT" not in (n.get("recipientRoles") or [])]


def applicant(rows):
    return [n for n in rows if "APPLICANT" in (n.get("recipientRoles") or [])]


def lifecycle_notice(ref, event, timeout=30):
    rows = []
    for _ in range(timeout * 2):
        st, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref)}")
        rows = [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("eventType") == event]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            return rows
        time.sleep(0.5)
    return rows


def gates(ref, actor):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto/gates?actor={q(actor)}", actor=actor), f"gates {ref}")


def decider_for(ref):
    for a in DECIDERS:
        if (gates(ref, a).get("override") or {}).get("allowed"):
            return a
    return None


def wf_view(ref):
    _, v = call("GET", f"/workflow/api/workflow/instances/{ref}")
    return v if isinstance(v, dict) else {}


def stage_of(view, role):
    for s in (view or {}).get("stages") or []:
        if s.get("lifecycleRole") == role:
            return s
    return {}


def wf_stage(ref, role):
    return stage_of(wf_view(ref), role)


def past_approval(view, approval):
    """The workflow cursor is on a stage AFTER the APPROVAL stage."""
    cur = ((view or {}).get("instance") or {}).get("currentStageKey")
    at = next((s for s in (view or {}).get("stages") or [] if s.get("stageKey") == cur), {})
    return (cur is not None and cur != approval.get("stageKey")
            and (at.get("ordinal") if at.get("ordinal") is not None else -1) > (approval.get("ordinal") or 0))


def prefer_channel(ref):
    _, app = call("GET", f"/origination/api/applications/{ref}")
    cref = (app or {}).get("counterpartyRef")
    rec = must(*call("POST", "/config/api/masters/APPLICANT_CHANNEL_PREFERENCE",
                     {"recordKey": cref, "jurisdiction": None,
                      "payload": {"channels": ["EMAIL"], "email": f"w3b.{SUF}.{ref.lower()}@applicant.invalid",
                                  "active": True}}, actor="config.admin"), f"preference {ref}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), f"approve pref {ref}")


def pack_row(pack_id):
    st, p = call("GET", f"/config/api/rulepacks/{pack_id}")
    return p if st == 200 and isinstance(p, dict) else {}


def sign(pack_id, control, actor):
    return call("POST", f"/config/api/rulepacks/{pack_id}/signoff?control={control}", actor=actor)


def master(mtype, key, payload):
    rec = must(*call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None,
                                                             "payload": payload}, actor="config.admin"),
               f"submit {mtype} {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve {mtype} {key}")


def score(decision_id):
    """The QA sampler, recomputed: SHA-256("helix.auto-decision.qa|<id>"), top 52 bits / 2^52."""
    d = hashlib.sha256(f"helix.auto-decision.qa|{decision_id}".encode()).digest()
    return (int.from_bytes(d[:7], "big") >> 4) / float(1 << 52)


def qa_rows(ref):
    rows = must(*call("GET", f"/decision/api/auto-decision/qa?reference={ref}"), f"qa {ref}")
    return rows if isinstance(rows, list) else []


def qa_tasks(ref):
    _, rows = call("GET", f"/workflow/api/tasks/subject?type=Application&ref={q(ref)}")
    return [t for t in (rows if isinstance(rows, list) else []) if t.get("taskType") == "AUTO_DECISION_QA"]


def wait_for(fn, seconds=20):
    end = time.time() + seconds
    out = fn()
    while not out and time.time() < end:
        time.sleep(1)
        out = fn()
    return out


# ---------------------------------------------------------------- the live SQLite files (test-only states)

def sqlite_file(svc, name, probe):
    """(path, store): the live SQLite file of `svc` when the stack under test runs on SQLite with its data in DATA_DIR,
    else None; `store` names the store kind either way, so a SKIP says what coverage the run gave up and why.

    `probe` is (what, sql, params): a row THIS run created through the API (so only the live store can hold it). A
    file at the path that does not hold it is a stale or foreign copy (a docker-compose volume, another
    HELIX_DATA_DIR), not the store under test: that is a SKIP naming the file, never a FAIL — a FAIL is kept for a
    file shown to be the live store whose row is not the expected one."""
    st, info = call("GET", f"/{svc}/api/schema/database", actor=None)
    vendor = info.get("vendor") if st == 200 and isinstance(info, dict) else None
    store = f"{svc}-service on {vendor}" if vendor else f"{svc}-service store NOT_STATED (schema/database HTTP {st})"
    if "--private" in sys.argv or "--private-none" in sys.argv:
        return None, f"{store}, a private stack whose data is not in {DATA_DIR}"
    path = os.path.join(DATA_DIR, name)
    if vendor != "SQLITE":
        return None, store
    if not os.path.exists(path):
        return None, f"{store}, but {path} is not on this machine"
    what, sql, params = probe
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
        try:
            held = conn.execute(sql, params).fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error as e:
        return None, f"{store}, but {path} could not be read ({e})"
    if not held:
        return None, (f"{store}, but {path} does not hold {what} this run created through the API, so it is not the"
                      " live store (a stale or foreign copy)")
    return path, store


def set_draft_payload(path, pack, payload):
    """Test-only: rewrite an UNSIGNED, inactive draft's stored payload in the live config.db — a state the draft gate
    never lets in — after checking the row is that draft (id, code and version). Returns None once rewritten, else
    what the row of that id is instead (nothing written)."""
    conn = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=30)
    try:
        row = conn.execute("SELECT code, version, active, policy_signed_off_by, model_risk_signed_off_by"
                           " FROM rule_packs WHERE id = ?", (pack["id"],)).fetchone()
        if not row:
            return f"no rule_packs row of id {pack['id']}"
        if row[0] != pack["code"] or row[1] != pack["version"] or row[2] or row[3] or row[4]:
            return (f"the row of id {pack['id']} is {row[0]} v{row[1]}, active {bool(row[2])}, policy signer {row[3]},"
                    f" model-risk signer {row[4]} — not the unsigned, inactive draft"
                    f" {pack['code']} v{pack['version']}")
        conn.execute("UPDATE rule_packs SET payload = ? WHERE id = ?", (json.dumps(payload), pack["id"]))
        conn.commit()
        return None
    finally:
        conn.close()


def backdate(path, decision_id, ref, days):
    """Test-only: move a decision's decided_at back in the live decision.db (a state only time produces), after
    checking the row is that decision of `ref`. Returns None once moved, else what the row of that id is instead
    (nothing written)."""
    conn = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=30)
    try:
        cur = conn.execute("SELECT decided_at, application_reference FROM credit_decisions WHERE id = ?",
                           (decision_id,)).fetchone()
        if not cur:
            return f"no credit_decisions row of id {decision_id}"
        if cur[1] != ref or not isinstance(cur[0], int):
            return (f"the row of id {decision_id} is {cur[1]}'s, decided_at {cur[0]!r} — not {ref}'s decision with"
                    f" decided_at in epoch milliseconds")
        conn.execute("UPDATE credit_decisions SET decided_at = ? WHERE id = ?", (cur[0] - days * 86_400_000, decision_id))
        conn.commit()
        return None
    finally:
        conn.close()


# ---------------------------------------------------------------- the human route, compared

def norms_preview(ref):
    """The read-only exposure-norms preview: the authority, committee, quorum, rule, exposure, DoA pin and norm
    evaluation a route of `ref` resolves now, through the route's own reads and nothing written."""
    return must(*call("GET", f"/decision/api/decisions/{ref}/exposure-norms"), f"exposure-norms preview {ref}")


def esc(x):
    return ((x or {}).get("exposureNorms") or {}).get("escalation")


def norm_rows(section):
    ev = (section or {}).get("evaluation") or {}
    return canon([{k: n.get(k) for k in ("norm", "status", "limit", "exposureAfter", "breached", "breachAuthority")}
                  for n in ev.get("norms") or []])


def nonnull(d):
    return sorted(k for k, v in (d or {}).items() if v is not None and k not in COMMITTEE_KEYS)


def trail(ref):
    ev = H.audit("decision", "Application", ref)
    routed = [e for e in ev if e.get("eventType") == "APPROVAL_ROUTED"]
    return ev, routed


def same_route(label, d, pv):
    got, want = {k: d.get(k) for k in ROUTE_KEYS}, {k: pv.get(k) for k in ROUTE_KEYS}
    check(f"{label}: the DoA route is people's — authority, committee, quorum, rule, routed exposure and DoA pin as the"
          " read-only preview of the same deal states them", got == want, (got, want))
    rb = d.get("routingBasis") or {}
    check(f"{label}: the routing basis records people's exposure-norm evaluation and escalation",
          norm_rows(rb.get("exposureNorms")) == norm_rows(pv.get("exposureNorms")) and canon(esc(rb)) == canon(esc(pv)),
          (canon(esc(rb)), canon(esc(pv))))


def human_route(label, ref, d, pv, control):
    """A REFER leaves the route exactly as people's route: the preview's DoA, the lane-OFF route's shape, no lane field
    on the row, and the trail of a human route plus the one REFER evaluation (the evaluation row itself excluded)."""
    check(f"{label}: routed to people — PENDING_APPROVAL, not automated, no lane field on the decision row",
          d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") in ("SINGLE_SIGNATORY", "COMMITTEE")
          and (d.get("decisionMode") == "COMMITTEE") == bool(pv.get("committeeMode"))
          and not any(d.get(k) for k in LANE_KEYS), {k: d.get(k) for k in ("status", "decisionMode") + LANE_KEYS})
    same_route(label, d, pv)
    rb = d.get("routingBasis") or {}
    check(f"{label}: the routing basis and the decision row state exactly the lane-OFF route's fields",
          sorted(rb) == control["basisKeys"] and nonnull(d) == control["rowKeys"],
          (sorted(rb), control["basisKeys"], nonnull(d), control["rowKeys"]))
    ev, routed = trail(ref)
    n = lambda t: sum(1 for e in ev if e.get("eventType") == t)  # noqa: E731
    lifted = (esc(pv) or {}).get("lifted") is True
    check(f"{label}: the trail is people's route — one APPROVAL_ROUTED, one AUTO_DECISION_REFERRED, no"
          " AUTO_DECISION_MADE, EXPOSURE_NORM_ESCALATED only when the norms lift",
          n("APPROVAL_ROUTED") == 1 and n("AUTO_DECISION_REFERRED") == 1 and n("AUTO_DECISION_MADE") == 0
          and n("EXPOSURE_NORM_ESCALATED") == (1 if lifted else 0),
          [e.get("eventType") for e in ev])
    det = (routed[0].get("detail") or {}) if routed else {}
    check(f"{label}: APPROVAL_ROUTED states people's route (the lane-OFF route's keys; authority, rule, exposure, DoA"
          " pin and norm escalation of the preview)",
          sorted(det) == control["detailKeys"] and all(det.get(k) == pv.get(k) for k in (
              "requiredAuthority", "ruleApplied", "routedExposure", "doaPackCode", "doaPackVersion", "committeeMode"))
          and canon(det.get("exposureNormEscalation")) == canon(esc(pv)), (sorted(det), control["detailKeys"]))


# ---------------------------------------------------------------- fixtures

def deviation_deal(tag, scheme):
    """A ready deal (as make_ready_deal) whose rating is overridden one notch — a deviation of record — by a credit
    officer and confirmed by another person, then capital, pricing and the RM's acceptance of the price."""
    cp = H.make_cp(tag, A.RM, segment="SME")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": A.JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": AMOUNT,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": int(AMOUNT * 0.8), "secured": True, "scheme": scheme}, actor=A.RM), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"),
         f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"confirm spread {tag}")
    rating = must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    model = rating.get("modelGrade") or rating.get("finalGrade")
    i = LADDER.index(model) if model in LADDER else 0
    proposed = LADDER[i + 1] if i + 1 < len(LADDER) else LADDER[i - 1]
    must(*call("POST", f"/risk/api/risk/{ref}/rating/override",
               {"proposedGrade": proposed, "reasonCode": "MANAGEMENT_QUALITY", "role": "CREDIT_OFFICER",
                "note": "W3 lane b: a one-notch override, a deviation of record"}, actor="credit.officer"),
         f"override {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro"), f"confirm rating {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor=A.RM), f"pricing {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing/accept", {}, actor=A.RM), f"accept price {tag}")
    return ref


def declining_schemes():
    """The DECLINE_ONLY precursor of schemes(): the approval rules kept, the caps and conditions dropped."""
    out = [dict(s, requiredEvidence=list(s.get("requiredEvidence") or A.DECLINE_EVIDENCE)) for s in schemes()]
    for s in out:
        s.pop("approveCaps", None)
        s.pop("standardConditions", None)
    return out


def run(_provider):
    elig = []
    pulled = []
    try:
        H.seed_actor(QA_SIGNER, "W3 lane b policy signer who also reviews", ["POLICY_APPROVER", "CREDIT_OFFICER"])
        H.seed_actor(ANALYST, "W3 lane b analyst with no credit authority", ["ANALYST"])
        H.invalidate_rbac()
        signoff_section(validator_section())
        rollout_section()
        for s in (SA, SC, SK, SU, SM, SD, SX, SP, SQ, SW):
            elig.append(A.with_eligibility_policy(s))
        elig.append(A.with_eligibility_policy(SE, rules=[
            {"id": "MAX_TENOR", "label": "Tenor within 12 months", "severity": "SOFT", "fact": "tenorMonths",
             "op": "LTE", "value": 12}]))
        deals = {t: A.make_ready_deal(f"W3B{t}", scheme=s, amount=AMOUNT) for t, s in (
            ("A", SA), ("B", SA), ("C", SC), ("K", SK), ("U", SU), ("E", SE), ("D", SD), ("O", SA), ("R", SA),
            ("Z", SA), ("M", SM), ("G", SA), ("DO", SA), ("NB", SA), ("CX", SX), ("CP", SP), ("W", SW))}
        deals["NP"] = A.make_ready_deal("W3BNP", scheme=SA, amount=AMOUNT, accept_price=False)
        deals["DV"] = deviation_deal("W3BDV", SA)
        pd = A.probe_thresholds(deals["CP"]).get("pd")
        check("the PD-cap deal has a confirmed PD in (0, 1] to set its scheme's maxPd below",
              isinstance(pd, (int, float)) and 0 < pd <= 1, pd)
        PD_CAP[0] = pd / 2 if isinstance(pd, (int, float)) and pd > 0 else None
        prefer_channel(deals["R"])
        time.sleep(11)   # the notice reader's master cache sees the applicant preference
        control = control_section(deals["G"])
        decline_only_section(deals["DO"], control)
        pack = A.activate_policy("APPROVE_AND_DECLINE", pack_payload())
        check("an APPROVE_AND_DECLINE pack is ACTIVE, dual-signed, after its DECLINE_ONLY precursor",
              pack.get("active") and pack.get("payload", {}).get("mode") == "APPROVE_AND_DECLINE"
              and pack.get("policySignedOffBy") == A.POLICY_SIGNER and pack.get("modelRiskSignedOffBy") == A.MRM_SIGNER,
              {k: pack.get(k) for k in ("version", "active", "policySignedOffBy", "modelRiskSignedOffBy")})
        approve_section(deals["A"], pack)
        conditional_section(deals["C"])
        checks_section(deals, pack, control)
        norm_section(deals["NB"], control)
        preview_section(deals)
        pack = standing_section(deals["B"])
        override_id = override_section(deals["O"], deals["W"])
        release_section(deals["R"])
        cad_section(deals["A"])
        kill_switch_section(deals["Z"], pulled)
        qa_section()
        monitoring_section(deals, pack, override_id)
    finally:
        print("== restore ==")
        for key in pulled:
            rq = (call("POST", f"{CTRL}/resume-requests", {"recordKey": key, "reason": "W3 lane b cleanup"},
                       actor="cro")[1] or {})
            if rq.get("id"):
                call("POST", f"{CTRL}/resume-requests/{rq['id']}/approve", {"comment": "W3 lane b cleanup"},
                     actor="credit.head")
        for k in elig:
            A.retire_eligibility(k)
        off = A.restore_off()
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF again",
              bool(off) and (off.get("payload") or {}).get("mode") == "OFF", off)


def validator_section():
    print("== 1. APPROVE_AND_DECLINE: what the validator refuses at draft ==")
    cases = []
    for item in A.EVIDENCE:
        missing = A.scheme(SA)
        missing["requiredEvidence"] = [e for e in A.EVIDENCE if e != item]
        cases.append((f"an approving scheme missing {item}", A.policy("APPROVE_AND_DECLINE", schemes=[missing]),
                      f"requiredEvidence must include {item}"))
    no_caps = A.scheme(SA)
    no_caps.pop("approveCaps")
    big_cap = A.scheme(SA, caps={"maxAmount": 200_000_000, "maxTenorMonths": 60, "maxPd": 0.5, "maxAuthority": "CRO"})
    usd_cap = A.scheme(SA, caps={"maxAmount": 50_000_000, "maxTenorMonths": 60, "maxPd": 0.5, "maxAuthority": "CRO",
                                 "currency": "USD"})
    adv_fact = A.scheme(SA)
    adv_fact["approveWhen"] = adv_fact["approveWhen"] + [{"id": "RAG_GREEN", "label": "RAG band green",
                                                          "fact": "rag.band", "op": "EQ", "value": "GREEN"}]
    adv_key = A.scheme(SA, caps={"maxAmount": 50_000_000, "maxTenorMonths": 60, "maxPd": 0.5, "maxAuthority": "CRO",
                                 "rag_band": 1})
    adv_value = A.scheme(SA, caps={"maxAmount": 50_000_000, "maxTenorMonths": 60, "maxPd": 0.5,
                                   "maxAuthority": "autoscoring_tier"})
    many = A.scheme(SA, conditions=[{"code": f"C{i}", "title": f"Condition {i}"} for i in range(21)])
    cases += [
        ("an approving scheme with no approveCaps", A.policy("APPROVE_AND_DECLINE", schemes=[no_caps]),
         "approveCaps is required on an approving scheme"),
        ("a maxAmount cap above the scheme's maxAmount", A.policy("APPROVE_AND_DECLINE", schemes=[big_cap]),
         "approveCaps.maxAmount must be at most the scheme's maxAmount"),
        ("approveCaps in another currency (USD on an INR scheme)", A.policy("APPROVE_AND_DECLINE", schemes=[usd_cap]),
         "approveCaps.currency 'USD' is not the scheme currency INR"),
        ("an advisory approveWhen fact (rag.band)", A.policy("APPROVE_AND_DECLINE", schemes=[adv_fact]),
         "approveWhen[1].fact 'rag.band' is an advisory source (rag)"),
        ("an advisory approveCaps key (rag_band)", A.policy("APPROVE_AND_DECLINE", schemes=[adv_key]),
         "approveCaps.rag_band is an advisory source (rag)"),
        ("an advisory approveCaps value (maxAuthority autoscoring_tier)",
         A.policy("APPROVE_AND_DECLINE", schemes=[adv_value]),
         "approveCaps.maxAuthority 'autoscoring_tier' is an advisory source (autoscoring)"),
        ("21 standard conditions", A.policy("APPROVE_AND_DECLINE", schemes=[many]), "standardConditions holds at most 20"),
        ("qaSampleOutcomes without AUTO_APPROVE", A.policy("APPROVE_AND_DECLINE", qaSampleOutcomes=["AUTO_DECLINE"]),
         "qaSampleOutcomes must list AUTO_APPROVE"),
        ("a QA sample rate of 0", A.policy("APPROVE_AND_DECLINE", qaSampleRate=0.0), "qaSampleRate must be above 0"),
        ("expectedApproveRate without maxApproveRateDeviation",
         A.policy("APPROVE_AND_DECLINE", driftThresholds={"expectedApproveRate": 0.5}),
         "expectedApproveRate and maxApproveRateDeviation are stated together"),
        ("a bureau-only cap", A.policy("APPROVE_AND_DECLINE", schemes=[A.scheme(SA, bureauOnlyCap=1_000_000)]),
         "bureauOnlyCap is refused"),
        ("no approving scheme", A.policy("APPROVE_AND_DECLINE", schemes=[A.scheme(SA, approve=False)]),
         "needs at least one approving scheme"),
    ]
    A._actors()
    for label, payload, needle in cases:
        st, b = A.draft(payload)
        check(f"{label} is 400 at draft, naming it", st == 400 and needle in msg(b), (st, needle, msg(b)[:300]))
    return cases


def signoff_section(cases):
    print("== 1b. the sign-off re-runs the validator on the STORED draft: 409 naming the problem, nothing signed ==")
    A._actors()
    rc = f"DR_W3B{SUF}"
    reason = {"label": "W3 lane b retirable reason", "customerText": "Your application is outside our current appetite."}
    master("DECLINE_REASON", rc, reason)
    s = A.scheme(SA)
    s["declineWhen"] = [dict(s["declineWhen"][0], reasonCode=rc)]
    st, d = A.draft(A.policy("APPROVE_AND_DECLINE", schemes=[s]), code=A.CODE + "_sv")
    check("an APPROVE_AND_DECLINE draft naming the suite's own DECLINE_REASON validates (200)", st == 200,
          (st, msg(d)[:240]))
    if st == 200:
        master("DECLINE_REASON", rc, dict(reason, active=False))
        st, b = sign(d["id"], "policy", A.POLICY_SIGNER)
        check("the code retired after the draft: the policy sign-off is 409 — the stored draft no longer passes the"
              " validator, which names the code",
              st == 409 and "does not pass the automated-decision validator" in msg(b)
              and f"'{rc}' is not an active DECLINE_REASON" in msg(b), (st, msg(b)[:300]))
        row = pack_row(d["id"])
        check("...and nothing was signed", row.get("id") == d["id"] and not row.get("policySignedOffBy"),
              {k: row.get(k) for k in ("id", "policySignedOffBy", "active")})
    st, d2 = A.draft(A.policy("APPROVE_AND_DECLINE", schemes=[A.scheme(SA)]), code=A.CODE + "_sv")
    check("a valid APPROVE_AND_DECLINE draft for the stored-payload checks (200)", st == 200, (st, msg(d2)[:240]))
    if st != 200:
        return
    path, store = sqlite_file("config", "config.db",
                              (f"the draft {d2['code']} v{d2['version']}",
                               "SELECT 1 FROM rule_packs WHERE code = ? AND version = ?", (d2["code"], d2["version"])))
    if not path:
        check(f"SKIP [{store}] — the live config.db is not reachable here, so a stored draft cannot be rewritten per"
              " draft case", True)
        return
    # Every case the draft gate refused, stored behind it as the draft's payload: the sign-off refuses each one itself.
    # The row must still be that unsigned, inactive draft: one an earlier sign-off signed or activated is a failure.
    for label, payload, needle in cases:
        problem = set_draft_payload(path, d2, payload)
        if problem:
            check(f"stored as the draft, {label}: draft #{d2['id']} is still the unsigned, inactive row of that id in"
                  f" {path}", False, problem)
            return
        st, b = sign(d2["id"], "policy", A.POLICY_SIGNER)
        check(f"stored as the draft, {label} is 409 at sign-off, the validator naming it",
              st == 409 and "does not pass the automated-decision validator" in msg(b) and needle in msg(b),
              (st, needle, msg(b)[:300]))
    row = pack_row(d2["id"])
    check("none of the refused sign-offs signed the draft", row.get("id") == d2["id"] and not row.get("policySignedOffBy"),
          {k: row.get(k) for k in ("id", "policySignedOffBy")})
    problem = set_draft_payload(path, d2, A.policy("APPROVE_AND_DECLINE", schemes=[A.scheme(SA)]))
    if problem:
        check(f"the valid payload is stored again as draft #{d2['id']}, still the unsigned, inactive row of that id",
              False, problem)
        return
    st, b = sign(d2["id"], "policy", A.POLICY_SIGNER)
    check("the same draft with its valid payload stored again takes the policy signature (200): the 409s were the"
          " stored payload's", st == 200 and (b or {}).get("policySignedOffBy") == A.POLICY_SIGNER, (st, msg(b)[:240]))


def rollout_section():
    print("== 2. activating APPROVE_AND_DECLINE: two persons, never the author, the preview, the rollout order ==")
    st, d = A.draft(A.policy("APPROVE_AND_DECLINE"), code=A.CODE + "_ro")
    check("an APPROVE_AND_DECLINE draft on a fresh line validates (200)", st == 200, (st, msg(d)[:240]))
    if st != 200:
        return
    # The author holds the policy signer's role, so the 403 is the maker-checker rule, not a missing role.
    st, own = A.draft(A.policy("APPROVE_AND_DECLINE"), code=A.CODE + "_au", actor=QA_SIGNER)
    check("an APPROVE_AND_DECLINE draft authored by a person who holds POLICY_APPROVER validates (200)", st == 200,
          (st, msg(own)[:240]))
    if st == 200:
        st, b = sign(own["id"], "policy", QA_SIGNER)
        check("the policy sign-off of an APPROVE_AND_DECLINE version by its own author is 403 (maker-checker), though"
              " the author holds the signer's role", st == 403 and "the author cannot sign off" in msg(b),
              (st, msg(b)[:240]))
        row = pack_row(own["id"])
        check("...and the author's draft was not signed", row.get("id") == own["id"]
              and not row.get("policySignedOffBy"), {k: row.get(k) for k in ("id", "policySignedOffBy")})
    for control in ("policy", "model-risk"):
        st, b = sign(d["id"], control, "system.auto-decision")
        check(f"the {control} sign-off of an APPROVE_AND_DECLINE version by the lane's service principal is 403",
              st == 403, (st, msg(b)[:240]))
    row = pack_row(d["id"])
    check("...and nothing was signed", row.get("id") == d["id"] and not row.get("policySignedOffBy")
          and not row.get("modelRiskSignedOffBy"), {k: row.get(k) for k in ("policySignedOffBy", "modelRiskSignedOffBy")})
    try:
        A._sign(d["id"], "policy", A.POLICY_SIGNER)
        st, b = sign(d["id"], "model-risk", A.MRM_SIGNER)
        check("the model-risk sign-off is 409 until that signer recorded the automated-decision impact preview",
              st == 409 and "impact preview recorded by the signer" in msg(b), (st, msg(b)[:240]))
        st, b = call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=A.MRM_SIGNER, timeout=300)
        check("the model-risk signer records the preview", st == 200, (st, msg(b)[:240]))
        A._sign(d["id"], "model-risk", A.MRM_SIGNER)
        check("the activating sign-off is 409 AUTO_DECISION_ROLLOUT_ORDER", False, "it activated")
    except A.PolicyRefused as e:
        check("the activating sign-off is 409 AUTO_DECISION_ROLLOUT_ORDER",
              e.status == 409 and "AUTO_DECISION_ROLLOUT_ORDER" in e.message, (e.status, e.message[:240]))
    act = A.active_pack()
    check("the refused line did not become the pack in force", act.get("code") != A.CODE + "_ro", act.get("code"))


def control_section(ref):
    print("== 3. the reference: people's route of a ready deal with the lane OFF ==")
    off = A.restore_off()
    check("the lane is OFF for the control route", bool(off) and (off.get("payload") or {}).get("mode") == "OFF", off)
    pv = norms_preview(ref)
    d = route(ref)
    check("lane OFF: people's route (PENDING_APPROVAL, not automated) and nothing evaluated",
          d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != "AUTOMATED" and evaluations(ref) == [],
          (d.get("status"), d.get("decisionMode")))
    same_route("lane OFF (the control)", d, pv)
    ev, routed = trail(ref)
    check("lane OFF: one APPROVAL_ROUTED and no AUTO_DECISION_* event on the trail",
          len(routed) == 1 and not [e for e in ev if str(e.get("eventType")).startswith("AUTO_DECISION")],
          [e.get("eventType") for e in ev])
    return {"basisKeys": sorted(d.get("routingBasis") or {}), "rowKeys": nonnull(d),
            "detailKeys": sorted((routed[0].get("detail") or {}) if routed else {})}


def decline_only_section(ref, control):
    print("== 4. DECLINE_ONLY: approval conditions that hold are APPROVAL_NOT_AUTOMATED, routed as people's route ==")
    pack = A.activate_policy("DECLINE_ONLY", A.policy("DECLINE_ONLY", schemes=declining_schemes()))
    check("a DECLINE_ONLY version of every scheme (approval rules kept, caps dropped) is ACTIVE",
          pack.get("active") and (pack.get("payload") or {}).get("mode") == "DECLINE_ONLY",
          {k: pack.get(k) for k in ("code", "version", "active")})
    pv = norms_preview(ref)
    d = route(ref)
    row = refer_row(ref, "APPROVAL_NOT_AUTOMATED:")
    check("DECLINE_ONLY: REFER APPROVAL_NOT_AUTOMATED on a deal every approval rule holds for; nothing decided",
          bool(row) and row.get("decisionId") is None and not automated(ref), row)
    human_route("DECLINE_ONLY / APPROVAL_NOT_AUTOMATED", ref, d, pv, control)
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the REFER", rp.get("reproduced") is True and rp.get("replayedOutcome") == "REFER", rp)


def approve_section(ref, pack):
    print("== 5. an automated approval: the decision, its pins, the trail, origination and workflow ==")
    before = A.figures(ref)
    d = route(ref)
    marker = f"policy:{A.CODE}@{pack['version']}"
    check("DECIDED / APPROVE, AUTOMATED, decided by the policy marker and authorised by both signers",
          d.get("status") == "DECIDED" and d.get("outcome") == "APPROVE" and d.get("decisionMode") == "AUTOMATED"
          and d.get("decidedBy") == marker and d.get("decidedByPolicy") == A.CODE
          and d.get("policyPackVersion") == pack["version"]
          and set(str(d.get("authorisedBy")).split(", ")) == {A.POLICY_SIGNER, A.MRM_SIGNER}
          and d.get("requiredAuthority") == "AUTOMATED_POLICY" and d.get("deciderRole") == "AUTOMATED_POLICY", d)
    pins = d.get("pins") or {}
    tier = ((pins.get("approvalGates") or {}).get("approvalTier") or {})
    check("pinned: approveCaps, the dry DoA tier (not committee, no norm lift), no standard conditions",
          (pins.get("approveCaps") or {}).get("maxAuthority") == "CRO" and tier.get("dryRun") is True
          and tier.get("requiredAuthority") and tier.get("committee") is False and tier.get("normLifted") is False
          and pins.get("standardConditions") == [] and (pins.get("pricing") or {}).get("priceOfRecordAccepted"), pins)
    check("the routing basis is the route's own (the dry run worked on a copy: no exposureNorms written into it)",
          "exposureNorms" not in (d.get("routingBasis") or {}), sorted((d.get("routingBasis") or {}).keys()))
    ev = [e for e in H.audit("decision", "Application", ref) if e.get("eventType") == "AUTO_DECISION_MADE"]
    det = (ev[0].get("detail") or {}) if ev else {}
    check("AUTO_DECISION_MADE: SYSTEM, system.auto-decision, deterministic, no model call",
          len(ev) == 1 and ev[0].get("actorType") == "SYSTEM" and ev[0].get("actor") == "system.auto-decision"
          and det.get("deterministic") is True and det.get("modelCall") is False and det.get("outcome") == "APPROVE",
          ev[:1])
    check("the application is APPROVED through the lifecycle outbox", wait_status(ref, "APPROVED") == "APPROVED")
    _, app = call("GET", f"/origination/api/applications/{ref}")
    app = app if isinstance(app, dict) else {}
    check("...LIFECYCLE-derived from the automated approval (statusBasis LIFECYCLE, statusDecisionId the decision)",
          app.get("statusBasis") == "LIFECYCLE" and app.get("statusDecisionId") == d["id"],
          {k: app.get(k) for k in ("status", "statusBasis", "statusDecisionId")})
    st, view = {}, {}
    for _ in range(30):
        view = wf_view(ref)
        st = stage_of(view, "APPROVAL")
        if st.get("status") in ("COMPLETE", "COMPLETED"):
            break
        time.sleep(1)
    check("the workflow's APPROVAL stage closed on the automated approval (SYSTEM, attributed to the policy)",
          st.get("status") in ("COMPLETE", "COMPLETED"), st)
    check("...attributed to the policy marker (SYSTEM), recorded by SYSTEM, on the policy's admission evidence for"
          " this decision", st.get("attributedTo") == marker and st.get("attributedToKind") == "SYSTEM"
          and st.get("completedByType") == "SYSTEM" and st.get("evidenceKind") == "CREDIT_DECISION_DECIDED_BY_POLICY"
          and st.get("evidenceRef") == f"decision:{d['id']}",
          {k: st.get(k) for k in ("attributedTo", "attributedToKind", "completedBy", "completedByType", "evidenceKind",
                                  "evidenceRef")})
    check("...and the workflow cursor moved past APPROVAL", past_approval(view, st),
          ((view.get("instance") or {}).get("currentStageKey"), st.get("stageKey"), st.get("ordinal")))
    check("rating, pricing, capital and the spread of record are byte-identical", A.figures(ref) == before)
    evs = evaluations(ref)
    row = next((e for e in evs if e.get("decisionId") == d["id"]), {})
    check("the evaluation row is AUTO_APPROVE, naming the decision", row.get("outcome") == "AUTO_APPROVE", evs[:1])
    r = replay(row.get("id")) if row else {}
    check("replay reproduces the AUTO_APPROVE under the pinned pack, writing nothing",
          r.get("reproduced") is True and r.get("replayedOutcome") == "AUTO_APPROVE" and r.get("writesNothing"), r)
    route_roles = ((must(*call("GET", "/config/api/masters/NOTIFICATION_ROUTE/LIFECYCLE_APPROVED"), "route")
                    .get("payload") or {}).get("roles") or [])
    n = []
    for _ in range(30):
        n = internal(notifications(ref, "LIFECYCLE_APPROVED"))
        if n:
            break
        time.sleep(1)
    roles = (n[0].get("recipientRoles") or []) if n else []
    people = (n[0].get("recipients") or []) if n else []
    check("the internal approved notice reaches the route's roles and the router",
          n and set(route_roles) <= set(roles) and "credit.ops" in people, (route_roles, roles, people))
    check("the policy marker is never addressed as a person, nor AUTOMATED_POLICY as a role",
          not [p for p in people if str(p).startswith("policy:")] and "AUTOMATED_POLICY" not in roles, (roles, people))
    rows = lifecycle_notice(ref, "LIFECYCLE_APPROVED")
    check("the applicant leg of the automated approval is HELD", rows and str(rows[0].get("applicantOutcome", ""))
          .startswith(("HELD", "NOT_STATED")) and not applicant(notifications(ref, "LIFECYCLE_APPROVED")), rows[:1])
    qa = must(*call("GET", f"/decision/api/auto-decision/qa?reference={ref}"), "qa")
    check("QA considered the approval as AUTO_APPROVE and sampled it (rate 1.0)",
          len(qa) == 1 and qa[0].get("sampled") is True and qa[0].get("decisionId") == d["id"], qa)


def conditional_section(ref):
    print("== 6. a scheme with standard conditions: CONDITIONAL_APPROVE with SANCTION CPs ==")
    d = route(ref)
    check("CONDITIONAL_APPROVE, AUTOMATED, carrying the conditions' titles in order",
          d.get("outcome") == "CONDITIONAL_APPROVE" and d.get("decisionMode") == "AUTOMATED"
          and d.get("conditions") == [c["title"] for c in CONDITIONS], (d.get("outcome"), d.get("conditions")))
    check("the standard conditions are pinned", [c.get("code") for c in (d.get("pins") or {}).get("standardConditions")
                                                 or []] == ["STD_INSURANCE", "STD_FINANCIALS"], d.get("pins"))
    _, cps = call("GET", f"/decision/api/cps/{ref}")
    cps = cps if isinstance(cps, list) else (cps or {}).get("conditions") or (cps or {}).get("items") or []
    codes = {c.get("code") for c in cps}
    check("SANCTION CPs were materialised for the conditions", {"STD_INSURANCE", "STD_FINANCIALS"} <= codes,
          [(c.get("code"), c.get("stage"), c.get("status")) for c in cps])
    check("the application is CONDITIONALLY_APPROVED",
          wait_status(ref, "CONDITIONALLY_APPROVED") == "CONDITIONALLY_APPROVED")
    _, app = call("GET", f"/origination/api/applications/{ref}")
    app = app if isinstance(app, dict) else {}
    check("...LIFECYCLE-derived from the automated conditional approval",
          app.get("statusBasis") == "LIFECYCLE" and app.get("statusDecisionId") == d.get("id"),
          {k: app.get(k) for k in ("status", "statusBasis", "statusDecisionId")})
    qa = must(*call("GET", f"/decision/api/auto-decision/qa?reference={ref}"), "qa")
    check("QA samples a CONDITIONAL_APPROVE as AUTO_APPROVE (it was never sampled as AUTO_CONDITIONAL_APPROVE)",
          len(qa) == 1 and qa[0].get("sampled") is True, qa)


def refer_row(ref, prefix):
    for e in evaluations(ref):
        if e.get("outcome") == "REFER" and any(str(x).startswith(prefix) for x in e.get("referReasons") or []):
            return e
    return {}


def checks_section(deals, pack, control):
    print("== 7. the lane's checks: caps, evidence, authority, eligibility — each a REFER to people, each replayed ==")
    pv = norms_preview(deals["K"])
    d = route(deals["K"])
    row = refer_row(deals["K"], "APPROVAL_CAP:")
    check("tenor above the scheme's cap: REFER APPROVAL_CAP, the deal routed to people",
          d.get("decisionMode") != "AUTOMATED" and d.get("status") == "PENDING_APPROVAL" and row, (d.get("status"), row))
    human_route("the tenor cap", deals["K"], d, pv, control)
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the cap REFER", rp.get("reproduced") is True and rp.get("replayedOutcome") == "REFER", rp)

    pv = norms_preview(deals["U"])
    d = route(deals["U"])
    row = refer_row(deals["U"], "APPROVAL_AUTHORITY:")
    gate = (row.get("pins") or {}).get("approvalGates") or {}
    check("the DoA tier above maxAuthority RM: REFER APPROVAL_AUTHORITY with the dry tier stored",
          d.get("decisionMode") != "AUTOMATED" and row and gate.get("maxAuthority") == "RM"
          and (gate.get("approvalTier") or {}).get("requiredAuthority") not in (None, "RM", "ANALYST"), (row, d))
    check("the human route's DoA is the tier the dry run stated", d.get("requiredAuthority")
          == (gate.get("approvalTier") or {}).get("requiredAuthority"), (d.get("requiredAuthority"), gate))
    human_route("the authority ceiling", deals["U"], d, pv, control)
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the pack's AUTO_APPROVE and states the authority check at the time",
          rp.get("reproduced") is True and rp.get("replayedOutcome") == "AUTO_APPROVE"
          and any(str(x).startswith("APPROVAL_AUTHORITY:") for x in rp.get("laneChecksAtTheTime") or [])
          and rp.get("approvalGatesAtTheTime"), rp)

    pv = norms_preview(deals["M"])
    d = route(deals["M"])
    row = refer_row(deals["M"], "APPROVAL_AUTHORITY:")
    gate = (row.get("pins") or {}).get("approvalGates") or {}
    check("a committee-class maxAuthority (CREDIT_COMMITTEE): REFER APPROVAL_AUTHORITY, routed to people",
          d.get("decisionMode") != "AUTOMATED" and row and gate.get("maxAuthority") == "CREDIT_COMMITTEE"
          and any("committee-class" in str(x) for x in row.get("referReasons") or []), (row, d.get("status")))
    human_route("a committee-class ceiling", deals["M"], d, pv, control)

    ref = deals["E"]
    a = must(*call("POST", f"/origination/api/applications/{ref}/eligibility/evaluate", actor=A.RM), "evaluate E")
    check("E non-vacuity: a SOFT exception to override", a.get("outcome") == "ELIGIBLE_WITH_EXCEPTIONS", a)
    must(*call("POST", f"/origination/api/applications/{ref}/eligibility/{a['id']}/override",
               {"reason": "Tenor justified by the asset life"}, actor="credit.officer"), "override E")
    pv = norms_preview(ref)
    d = route(ref)
    row = refer_row(ref, "APPROVAL_ELIGIBILITY:")
    check("an overridden SOFT exception: REFER APPROVAL_ELIGIBILITY (exactly ELIGIBLE is required)",
          d.get("decisionMode") != "AUTOMATED" and row and ((row.get("pins") or {}).get("approvalGates") or {})
          .get("eligibilityOutcome") == "ELIGIBLE_WITH_EXCEPTIONS", (row, d.get("status")))
    human_route("an overridden eligibility exception", ref, d, pv, control)
    rp = replay(row["id"]) if row else {}
    check("replay reproduces it", rp.get("reproduced") is True, rp)

    # Non-vacuity of the next four: each deal fails exactly the one gate it is named for.
    rs = must(*call("GET", f"/risk/api/risk/{deals['NP']}"), "risk NP")
    check("NP non-vacuity: a price of record that nobody accepted", (rs.get("pricing") or {}) != {}
          and not (rs.get("pricing") or {}).get("acceptedBy"), rs.get("pricing"))
    rs = must(*call("GET", f"/risk/api/risk/{deals['DV']}"), "risk DV")
    check("DV non-vacuity: the rating of record is overridden (a deviation) and confirmed",
          (rs.get("rating") or {}).get("overridden") is True and (rs.get("rating") or {}).get("confirmed") is True,
          {k: (rs.get("rating") or {}).get(k) for k in ("modelGrade", "finalGrade", "overridden", "confirmed")})
    for key, prefix, label in [
            ("NP", "MISSING_EVIDENCE: pricingAccepted", "the price of record not accepted"),
            ("DV", "MISSING_EVIDENCE: noDeviations", "a deviation of record (the rating overridden)"),
            ("CX", "APPROVAL_CAP: deal.amount", "the amount above approveCaps.maxAmount"),
            ("CP", "APPROVAL_CAP: rating.pd", "the PD above approveCaps.maxPd")]:
        ref = deals[key]
        pv = norms_preview(ref)
        d = route(ref)
        row = refer_row(ref, prefix)
        reasons = row.get("referReasons") or []
        check(f"{label}: REFER on that one gate ({prefix}), nothing decided automatically",
              bool(row) and len(reasons) == 1 and str(reasons[0]).startswith(prefix) and row.get("decisionId") is None
              and not automated(ref), (row.get("outcome"), reasons))
        if key == "DV":
            check(f"{label}: the routed decision carries the deviation", any(
                "overridden" in str(x).lower() for x in d.get("deviations") or []), d.get("deviations"))
        human_route(label, ref, d, pv, control)
        rp = replay(row["id"]) if row else {}
        check(f"{label}: replay reproduces the REFER", rp.get("reproduced") is True
              and rp.get("replayedOutcome") == "REFER", rp)

    d = route(deals["D"])
    check("a decline rule still AUTO_DECLINEs under APPROVE_AND_DECLINE",
          d.get("decisionMode") == "AUTOMATED" and d.get("outcome") == "DECLINE"
          and d.get("reasonCodes") == ["DR_PD_ABOVE_APPETITE"], d)


def exposure_pack(code, payload):
    """Author + dual-sign an IN-RBI EXPOSURE_LIMITS revision (no preview is needed for this type)."""
    st, d = call("POST", "/config/api/rulepacks", {"jurisdiction": A.JUR, "type": "EXPOSURE_LIMITS", "code": code,
                                                  "payload": payload,
                                                  "rationale": "e2e_auto_decision_approve transient revision"},
                 actor="pack.author.alice")
    if st != 200:
        return st, d
    sign(d["id"], "policy", "policy.betty")
    return sign(d["id"], "model-risk", "modelrisk.carol")


def norm_section(ref, control):
    print("== 8. an exposure-norm breach: REFER MISSING_EVIDENCE noNormBreach, the route escalated as people's ==")
    st, p0 = call("GET", f"/config/api/rulepacks?jurisdiction={A.JUR}&type=EXPOSURE_LIMITS", actor=None)
    p0 = must(st, p0, "the active EXPOSURE_LIMITS pack")
    original = p0.get("payload") or {}
    tight = copy.deepcopy(original)
    # Single name at 15 % of a 100m capital base: 15m, below the 20m deal. Every breach escalates to CRO (one person).
    tight.update({"capital_base": 1.0e8, "single_name_pct_capital": 0.15,
                  "breach_escalation": {k: "CRO" for k in ("SINGLE_NAME", "GROUP", "SECTOR", "GEOGRAPHY",
                                                           "UNSECURED")}})
    try:
        must(*exposure_pack(p0["code"], tight), "a transient EXPOSURE_LIMITS revision with the deal in breach")
        pv = norms_preview(ref)
        e = esc(pv) or {}
        check("non-vacuity: under the transient limits the deal breaches a norm and people's route lifts to CRO",
              e.get("lifted") is True and bool(e.get("breached")) and pv.get("requiredAuthority") == "CRO",
              (e.get("breached"), e.get("baseAuthority"), pv.get("requiredAuthority")))
        d = route(ref)
        row = refer_row(ref, "MISSING_EVIDENCE: noNormBreach")
        reasons = row.get("referReasons") or []
        check("an exposure-norm breach: REFER MISSING_EVIDENCE noNormBreach (that one gate), nothing decided",
              bool(row) and reasons == ["MISSING_EVIDENCE: noNormBreach"] and row.get("decisionId") is None
              and not automated(ref), (row.get("outcome"), reasons))
        human_route("an exposure-norm breach", ref, d, pv, control)
    finally:
        st, back = exposure_pack(p0["code"], original)
        if st != 200:
            print(f"  WARN  could not restore the original EXPOSURE_LIMITS pack ({st} {msg(back)[:200]})", flush=True)
        st, now = call("GET", f"/config/api/rulepacks?jurisdiction={A.JUR}&type=EXPOSURE_LIMITS", actor=None)
        check("the original EXPOSURE_LIMITS payload is active again (restored as a new version)",
              st == 200 and canon((now or {}).get("payload")) == canon(original), (st, (now or {}).get("version")))


def preview_section(deals):
    print("== 9. the impact preview of an APPROVE_AND_DECLINE candidate: approvals of deals people declined ==")
    decided = {}
    for key, why in (("U", "the group's exposure is outside appetite"), ("K", "the tenor outlives the asset")):
        ref = deals[key]
        routed = history(ref)[0]
        body = {"outcome": "DECLINE", "role": routed.get("requiredAuthority"), "rationale": f"Declined by people: {why}",
                "conditions": [], "reasonCode": "DR_CREDIT_POLICY"}
        if not routed.get("committeeMode"):
            out = must(*call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="cro"), f"people decline {key}")
        else:
            out = {}
            for m in H._committee_members(routed.get("requiredAuthority"), routed.get("routedBy"),
                                          routed.get("quorumRequired")):
                out = must(*call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m),
                           f"committee decline {key} ({m})")
                if out.get("status") == "DECIDED":
                    break
        decided[key] = out
        check(f"{key}: people DECLINE the deal the lane referred (DR_CREDIT_POLICY)",
              out.get("id") == routed.get("id") and out.get("status") == "DECIDED" and out.get("outcome") == "DECLINE"
              and out.get("decisionMode") != "AUTOMATED" and out.get("reasonCodes") == ["DR_CREDIT_POLICY"],
              {k: out.get(k) for k in ("id", "status", "outcome", "decisionMode", "reasonCodes")})
    st, ix = call("POST", "/decision/api/decision-memory/index", actor="credit.officer", timeout=600)
    check("the decision memory index refreshes", st == 200, (st, msg(ix)[:200]))
    st, cand = A.draft(pack_payload(), code=A.CODE + "_pv")
    check("an APPROVE_AND_DECLINE candidate draft (unsigned, inactive) validates", st == 200
          and (cand or {}).get("active") is False, (st, msg(cand)[:240]))
    if st != 200:
        return
    st, p = call("GET", f"/decision/api/auto-decision/preview?packCode={q(cand['code'])}&version={cand['version']}",
                 actor=A.MRM_SIGNER, timeout=300)
    p = p if isinstance(p, dict) else {}
    check("the preview answers: APPROVE_AND_DECLINE, DETERMINISTIC · POLICY, no model call, writes nothing",
          st == 200 and p.get("mode") == "APPROVE_AND_DECLINE" and p.get("provenance") == "DETERMINISTIC · POLICY"
          and p.get("modelCall") is False and p.get("writesNothing") is True, (st, msg(p)[:240]))
    check("the mode note: in APPROVE_AND_DECLINE the policy acts on AUTO_DECLINE and AUTO_APPROVE",
          str(p.get("modeNote")).startswith("In APPROVE_AND_DECLINE the policy acts on AUTO_DECLINE and AUTO_APPROVE"),
          p.get("modeNote"))
    listed = {r.get("applicationReference"): r for r in p.get("wouldBeApprovalsOfDeclinedDeals") or []}
    cases = {r.get("applicationReference"): r for r in p.get("cases") or []}
    u = listed.get(deals["U"]) or {}
    check("U, declined by people, is a would-be approval of a declined deal: on the lane's stored inputs, acted on as"
          " AUTO_APPROVE, with the people's reason codes",
          u.get("decisionId") == decided["U"].get("id") and u.get("peopleOutcome") == "DECLINE"
          and u.get("wouldBeOutcome") == "AUTO_APPROVE" and u.get("actedOnInMode") == "AUTO_APPROVE"
          and u.get("inputsBasis") == "STORED_EVALUATION" and u.get("peopleReasonCodes") == ["DR_CREDIT_POLICY"]
          and u.get("agrees") is False, u or sorted(listed))
    k = cases.get(deals["K"]) or {}
    check("K (over the tenor cap), declined by people, is a REFER the candidate acts on as REFER — not listed",
          k.get("decisionId") == decided["K"].get("id") and k.get("wouldBeOutcome") == "REFER"
          and k.get("actedOnInMode") == "REFER" and k.get("inputsBasis") == "STORED_EVALUATION"
          and any(str(x).startswith("APPROVAL_CAP:") for x in k.get("referReasons") or [])
          and deals["K"] not in listed, k)
    cell = ((p.get("matrix") or {}).get("AUTO_APPROVE") or {}).get("DECLINE")
    check("the matrix counts every listed would-be approval of a declined deal",
          isinstance(cell, int) and cell == len(listed) and cell >= 1, (cell, len(listed)))


def standing_section(ref):
    print("== 10. a retry answers the same approval; a decline over an approval goes to people (STANDING_DECISION) ==")
    first = route(ref)
    check("B is auto-approved", first.get("decisionMode") == "AUTOMATED" and first.get("outcome") == "APPROVE", first)
    wait_status(ref, "APPROVED")
    n_before = len(history(ref))
    st, again = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    check("the same route again (same facts, same pack) answers the SAME automated approval, nothing new written",
          st == 200 and (again or {}).get("id") == first["id"] and len(history(ref)) == n_before, (st, msg(again)[:200]))
    check("...and no STANDING_DECISION REFER for a retry", not refer_row(ref, "STANDING_DECISION:"))
    declining = [A.scheme(SA, decline_pd=0.0) if x.get("code") == SA else x for x in schemes()]
    A.activate_policy("APPROVE_AND_DECLINE", A.policy("APPROVE_AND_DECLINE", schemes=declining, qaSampleRate=1.0))
    figs = A.figures(ref)
    st, again = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    row = refer_row(ref, "STANDING_DECISION:")
    check("a decline rule that now holds over a standing automated approval: a human route, never an AUTO_DECLINE",
          st == 200 and (again or {}).get("decisionMode") != "AUTOMATED" and (again or {}).get("id") != first["id"],
          (st, msg(again)[:200]))
    check("REFER STANDING_DECISION storing the standing decision's id",
          row and ((row.get("pins") or {}).get("approvalGates") or {}).get("standingDecisionId") == first["id"], row)
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the pack's AUTO_DECLINE",
          rp.get("reproduced") is True and rp.get("replayedOutcome") == "AUTO_DECLINE", rp)
    autos = [h for h in history(ref) if h.get("decisionMode") == "AUTOMATED"]
    check("exactly one automated decision on the deal, still the approval",
          len(autos) == 1 and autos[0].get("outcome") == "APPROVE", [(h.get("id"), h.get("outcome")) for h in autos])
    check("rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)
    newer = A.activate_policy("APPROVE_AND_DECLINE", pack_payload())
    check("the approving version is active again", newer.get("active"), newer)
    return newer


def derived_statuses(ref):
    """Origination's APPLICATION_STATUS_DERIVED trail, oldest first: (to, basisDecisionId)."""
    evs = [e for e in H.audit("origination", "Application", ref) if e.get("eventType") == "APPLICATION_STATUS_DERIVED"]
    return [((e.get("detail") or {}).get("to"), (e.get("detail") or {}).get("basisDecisionId")) for e in reversed(evs)]


def in_order(seq, wanted):
    """Whether `wanted` occurs in `seq` as a subsequence (in order, not necessarily adjacent)."""
    it = iter(seq)
    return all(any(x == w for x in it) for w in wanted)


def override_section(ref, wref):
    print("== 11. people's review of an automated approval: override to DECLINE, no appeal, the window ==")
    auto = route(ref)
    check("O is auto-approved", auto.get("decisionMode") == "AUTOMATED" and auto.get("outcome") == "APPROVE", auto)
    wait_status(ref, "APPROVED")
    figs = A.figures(ref)
    before = canon(history(ref))
    before_n = len(history(ref))
    auto_row = canon(next((h for h in history(ref) if h.get("id") == auto.get("id")), None))
    approval_before = wf_stage(ref, "APPROVAL")
    body = {"outcome": "DECLINE", "reason": "The approval rules miss the borrower's covenant breach elsewhere."}
    decider = decider_for(ref)
    check("a person with the routed authority exists for the override", decider is not None)
    for label, b, actor, want in [
        ("no X-Actor", body, None, 400),
        ("to APPROVE", dict(body, outcome="APPROVE"), decider, 400),
        ("the RM of record", body, A.RM, 403),
        ("a signer of the policy", body, A.MRM_SIGNER, 403),
        ("a service principal", body, "system.auto-decision", 403)]:
        st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override", b, actor=actor)
        check(f"override of an approval by {label} is {want}", st == want, (st, msg(r)[:240]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override", body, actor=ANALYST)
    check("override of an approval by a person below the tier the case routes to now is 403 (insufficient rank)",
          st == 403 and "insufficient rank" in msg(r), (st, msg(r)[:240]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/appeal", {"reason": "Appeal of an approval, please"},
                 actor=A.RM)
    check("an approval cannot be appealed (409 APPEAL_NOT_APPLICABLE)", st == 409 and "APPEAL_NOT_APPLICABLE" in msg(r),
          (st, msg(r)[:240]))
    check("the refusals wrote nothing", canon(history(ref)) == before)
    st, out = call("POST", f"/decision/api/decisions/{ref}/auto/override", body, actor=decider)
    check("the override is 200", st == 200, (st, msg(out)[:300]))
    hist = history(ref)
    new = hist[0] if hist else {}
    check("a NEW decision DECIDED / DECLINE by a person supersedes the automated approval; both kept",
          new.get("id") != auto["id"] and new.get("outcome") == "DECLINE" and new.get("status") == "DECIDED"
          and new.get("supersedesDecisionId") == auto["id"] and new.get("decisionMode") != "AUTOMATED"
          and len(hist) == before_n + 1 and any(h.get("id") == auto["id"] for h in hist), new)
    check("the automated approval's row is byte-identical after the override (append-only)",
          canon(next((h for h in hist if h.get("id") == auto.get("id")), None)) == auto_row)
    check("the application is DECLINED", wait_status(ref, "DECLINED") == "DECLINED")
    derived = derived_statuses(ref)
    check("origination derived APPROVED on the automated approval, then PENDING_APPROVAL and DECLINED on the override's"
          " decision, in that order", in_order(derived, [("APPROVED", auto.get("id")), ("PENDING_APPROVAL", new.get("id")),
                                                       ("DECLINED", new.get("id"))]), derived)
    view = {}
    for _ in range(30):
        view = wf_view(ref)
        if (view.get("instance") or {}).get("status") == "DECLINED":
            break
        time.sleep(1)
    tr = view.get("transitions") or []
    reopened = [t for t in tr if t.get("kind") == "REOPENED"]
    ap = stage_of(view, "APPROVAL")
    later = [s for s in view.get("stages") or [] if (s.get("ordinal") or 0) > (ap.get("ordinal") or 0)]
    check("workflow: the override reopened the lifecycle as the reversal of an automated approval, onto APPROVAL",
          len(reopened) == 1 and "an automated approval: APPROVAL and every later stage re-armed"
          in str(reopened[0].get("note")) and reopened[0].get("toStageKey") == ap.get("stageKey"),
          [(t.get("kind"), t.get("toStageKey"), str(t.get("note"))[:160]) for t in tr[-4:]])
    check("workflow: APPROVAL and every later stage re-armed by the reversal (rearmedAt set, none left COMPLETE)",
          ap.get("rearmedAt") and ap.get("rearmedAt") != approval_before.get("rearmedAt")
          and all(s.get("rearmedAt") and s.get("status") not in ("COMPLETE", "COMPLETED") for s in later),
          [(s.get("stageKey"), s.get("status"), s.get("rearmedAt")) for s in [ap] + later])
    check("workflow: then people's DECLINE ended it (a DECLINED transition after the reopen, instance DECLINED)",
          (view.get("instance") or {}).get("status") == "DECLINED" and reopened
          and any(t.get("kind") == "DECLINED" and (t.get("id") or 0) > (reopened[0].get("id") or 0) for t in tr),
          ((view.get("instance") or {}).get("status"), [t.get("kind") for t in tr]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice",
                 {"reason": "Release the overridden approval notice"}, actor="credit.officer")
    check("the superseded approval's applicant notice cannot be released (409)", st == 409, (st, msg(r)[:200]))
    check("rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)

    w = route(wref)
    check("W is auto-approved", w.get("decisionMode") == "AUTOMATED" and w.get("outcome") == "APPROVE", w)
    wait_status(wref, "APPROVED")
    w_decider = decider_for(wref)
    check("a person with the routed authority exists for W's override (within the window)", w_decider is not None)
    path, store = sqlite_file("decision", "decision.db",
                              (f"a decision of {wref}", "SELECT 1 FROM credit_decisions WHERE application_reference = ?",
                               (wref,)))
    if not path:
        check(f"SKIP [{store}] — the live decision.db is not reachable here, so the override window cannot be aged",
              True)
        return new.get("id")
    problem = backdate(path, w.get("id"), wref, 20)
    if problem:
        check(f"W's automated approval #{w.get('id')} is the decision row of that id for {wref} in {path}, so the"
              " override window can be aged", False, problem)
        return new.get("id")
    w_before = canon(history(wref))
    st, r = call("POST", f"/decision/api/decisions/{wref}/auto/override", body, actor=w_decider)
    check("20 days on (the pinned window is 15), the override of the approval is 409 OVERRIDE_WINDOW_CLOSED",
          st == 409 and "OVERRIDE_WINDOW_CLOSED" in msg(r), (st, msg(r)[:240]))
    check("...and nothing was recorded", canon(history(wref)) == w_before)
    return new.get("id")


def release_section(ref):
    print("== 12. the applicant's approved notice: HELD until a named non-signer releases it ==")
    route(ref)
    rows = lifecycle_notice(ref, "LIFECYCLE_APPROVED")
    check("the applicant leg is HELD", rows and str(rows[0].get("applicantOutcome", "")).startswith("HELD"), rows[:1])
    check("nothing reached the applicant", not applicant(notifications(ref, "LIFECYCLE_APPROVED")))
    reason = {"reason": "Reviewed the automated approval; tell the applicant."}
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor=A.POLICY_SIGNER)
    check("a signer of the policy cannot release it (403)", st == 403, (st, msg(r)[:200]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    check("a named non-signer releases it (200)", st == 200, (st, msg(r)[:240]))
    sent = []
    for _ in range(30):
        sent = applicant(notifications(ref, "LIFECYCLE_APPROVED"))
        if sent:
            break
        time.sleep(1)
    check("the applicant is told, in the customer-facing wording",
          len(sent) == 1 and sent[0].get("templateKey") == "LIFECYCLE_APPROVED_APPLICANT", sent)
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.head")
    check("a second release is 409", st == 409, (st, msg(r)[:200]))


def cad_section(ref):
    print("== 13. CAD and the limit release on an automated approval are run by people ==")
    cad = must(*call("POST", "/decision/api/cad/cases", {"applicationRef": ref, "counterpartyName": f"W3B {SUF}",
                                                        "cpType": "NEW"}, actor="cad.officer"), "CAD case")
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override",
                 {"outcome": "DECLINE", "reason": "Override after documentation started"}, actor="cro")
    check("once a CAD case exists the approval cannot be overridden (409 AUTO_APPROVAL_IN_CAD)",
          st == 409 and "AUTO_APPROVAL_IN_CAD" in msg(r), (st, msg(r)[:240]))
    for it in cad["items"]:
        must(*call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": f"DMS-W3B-{SUF}"},
                   actor="cad.officer"), "comply")
    cid = cad["cadCase"]["id"]
    comp = must(*call("POST", f"/decision/api/cad/cases/{cid}/complete", actor="cad.maker"), "complete")
    check("CAD completed by a person", comp["cadCase"]["status"] == "COMPLETED", comp.get("cadCase"))
    st, r = call("POST", f"/decision/api/cad/cases/{cid}/limit-release", {"processingFeeAmortised": True,
                                                                          "lienMarked": True, "cashMarginCaptured": True,
                                                                          "comment": "W3 lane b release"},
                 actor="system.auto-decision")
    check("the lane's principal cannot release limits (403)", st == 403, (st, msg(r)[:200]))
    st, r = call("POST", f"/decision/api/cad/cases/{cid}/limit-release", {"processingFeeAmortised": True,
                                                                          "lienMarked": True, "cashMarginCaptured": True,
                                                                          "comment": "W3 lane b release"},
                 actor="cad.maker")
    check("a person releases the limits under the automated approval (LIMIT_RELEASED)",
          st == 200 and ((r or {}).get("cadCase") or {}).get("status") == "LIMIT_RELEASED", (st, msg(r)[:240]))


def kill_switch_section(ref, pulled):
    print("== 14. the kill switch REFERs approvals ==")
    sw = must(*call("POST", f"{CTRL}/suspend", {"scope": "SCHEME", "packCode": A.CODE, "schemeCode": SA,
                                               "reason": "W3 lane b: approvals under review"}, actor="cro"), "suspend")
    pulled.append(sw["recordKey"])
    d = route(ref)
    row = refer_row(ref, "SUSPENDED:")
    check("a suspended scheme's approval is a REFER to people", d.get("decisionMode") != "AUTOMATED" and row,
          (d.get("decisionMode"), row))
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the pack's AUTO_APPROVE behind the suspension",
          rp.get("reproduced") is True and rp.get("suspendedAtTheTime") is True, rp)


def qa_section():
    print("== 15. QA at a rate below 1: the hash decides; the review gates on a sampled automated approval ==")
    st, d = A.draft(A.policy("APPROVE_AND_DECLINE", schemes=schemes(), qaSampleRate=0.5))
    d = must(st, d, "draft the QA version (rate 0.5)")
    A._sign(d["id"], "policy", QA_SIGNER)
    must(*call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=A.MRM_SIGNER, timeout=300),
         "preview-ack of the QA version")
    pack = A._sign(d["id"], "model-risk", A.MRM_SIGNER)
    check("the QA version is ACTIVE: rate 0.5, policy signed by a signer who also holds CREDIT_OFFICER",
          pack.get("active") and (pack.get("payload") or {}).get("qaSampleRate") == 0.5
          and pack.get("policySignedOffBy") == QA_SIGNER,
          {k: pack.get(k) for k in ("version", "active", "policySignedOffBy", "modelRiskSignedOffBy")})
    sampled, unsampled = [], []
    for i in range(10):            # on until one of each is seen (the hash decides which)
        if sampled and unsampled:
            break
        ref = A.make_ready_deal(f"W3BQ{i}", scheme=SQ, amount=AMOUNT)
        a = route(ref)
        rows = qa_rows(ref)
        r0 = rows[0] if rows else {}
        s = score(a.get("id"))
        want = s < 0.5
        check(f"QA {i}: an automated approval under the 0.5 version, sampled == (SHA-256 score {s:.4f} < 0.5) -> {want}",
              a.get("decisionMode") == "AUTOMATED" and a.get("outcome") == "APPROVE"
              and a.get("policyPackVersion") == pack.get("version") and len(rows) == 1
              and r0.get("decisionId") == a.get("id") and r0.get("outcome") == "AUTO_APPROVE"
              and r0.get("sampled") is want and r0.get("sampleRate") == 0.5
              and abs(float(r0.get("sampleScore") or -1) - s) < 1e-9 and r0.get("packVersion") == pack.get("version")
              and r0.get("status") == ("OPEN" if want else "NOT_SAMPLED"),
              ({k: a.get(k) for k in ("id", "decisionMode", "outcome", "policyPackVersion")}, rows))
        (sampled if want else unsampled).append((ref, r0))
    check("at rate 0.5 both a sampled and an unsampled automated approval were seen", sampled and unsampled,
          ([r for r, _ in sampled], [r for r, _ in unsampled]))
    for ref, row in unsampled[:1]:
        st, b = call("POST", f"/decision/api/auto-decision/qa/{row.get('id')}/confirm",
                     {"reason": "W3 lane b: not sampled"}, actor="credit.officer")
        check("an unsampled approval's QA row cannot be reviewed (409)", st == 409, (st, msg(b)[:200]))
        check("...and no review WorkItem was opened for it", qa_tasks(ref) == [], qa_tasks(ref))
    if not sampled:
        return
    ref, row = sampled[0]
    rid = row.get("id")
    opened = wait_for(lambda: [t for t in qa_tasks(ref) if t.get("status") in ("OPEN", "ASSIGNED")])
    check("the sampled approval has one open AUTO_DECISION_QA WorkItem", len(opened) == 1, qa_tasks(ref))
    figs = A.figures(ref)
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid}/confirm", {"reason": "short"}, actor="credit.officer")
    check("a review without a reason (under 10 characters) is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid}/confirm",
                 {"reason": "W3 lane b: reviewing the policy I signed"}, actor=QA_SIGNER)
    check("a signer of the policy cannot review its approval (403), even holding CREDIT_OFFICER",
          st == 403 and "sign" in msg(b).lower(), (st, msg(b)[:200]))
    conf = must(*call("POST", f"/decision/api/auto-decision/qa/{rid}/confirm",
                      {"reason": "W3 lane b: the approval is consistent with policy"}, actor="credit.officer"),
                "QA confirm")
    check("an eligible reviewer CONFIRMS it (200)", conf.get("status") == "CONFIRMED"
          and conf.get("reviewedBy") == "credit.officer", conf)
    closed = wait_for(lambda: [t for t in qa_tasks(ref) if t.get("status") not in ("OPEN", "ASSIGNED")])
    check("the review WorkItem is closed", len(closed) == 1 and not [t for t in qa_tasks(ref)
                                                                    if t.get("status") in ("OPEN", "ASSIGNED")],
          qa_tasks(ref))
    check("the review moved nothing of record", A.figures(ref) == figs)
    if len(sampled) > 1:
        flag = must(*call("POST", f"/decision/api/auto-decision/qa/{sampled[1][1].get('id')}/flag",
                          {"reason": "W3 lane b: the approval does not match the file"}, actor="credit.head"), "QA flag")
        check("a second sampled approval is FLAGGED by credit.head", flag.get("status") == "FLAGGED"
              and flag.get("reviewedBy") == "credit.head", flag)


def monitoring_section(deals, pack, override_id):
    print("== 16. monitoring, drift and the AUTO_DECISIONS dataset cover approvals ==")
    mon = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SA}"), "monitoring A")
    t = mon.get("totals") or {}
    autos = [e for ref in (deals["A"], deals["B"], deals["O"], deals["R"], deals["Z"]) for e in evaluations(ref)]
    n_appr = sum(1 for e in autos if e.get("outcome") == "AUTO_APPROVE")
    ar = t.get("approveRate") or {}
    check("the approve rate states its numerator and denominator (the scheme's AUTO_APPROVE rows / its evaluations)",
          ar.get("status") == "STATED" and ar.get("numerator") == n_appr and ar.get("denominator") == t.get("volume")
          and "not enabled" not in str(ar.get("basis")), ar)
    ao = mon.get("approvalOverrides") or {}
    check("overrides of automated approvals are counted apart: 1 of the scheme's approvals",
          ao.get("numerator") == 1 and ao.get("denominator") == n_appr and "approval" in str(ao.get("basis")), ao)
    ov = mon.get("overrides") or {}
    check("overrides of declines stay a separate rate (no automated decline on this scheme: NOT_STATED)",
          ov.get("status") == "NOT_STATED" and ov.get("denominator") == 0, ov)
    ac = (mon.get("approvalChecks") or {}).get("byCheck") or {}
    check("the lane's approval checks are broken out (one STANDING_DECISION on the scheme)",
          ac.get("STANDING_DECISION") == 1, mon.get("approvalChecks"))
    qa = ((mon.get("qaByOutcome") or {}).get("AUTO_APPROVE") or {})
    check("QA per outcome: the approvals were considered and sampled (rate 1.0)",
          qa.get("considered", 0) >= 1 and qa.get("sampled") == qa.get("considered")
          and (qa.get("sampledShare") or {}).get("status") == "STATED", mon.get("qaByOutcome"))
    ed = (mon.get("earlyDelinquency") or {}).get("automated") or {}
    check("early delinquency of automated approvals is a stated cohort now that approvals exist",
          ed.get("cohort") == "automated approvals" and ed.get("approvals", 0) >= n_appr - 1, ed)
    monc = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SC}"), "monitoring C")
    rows = [x for x in monc.get("drift") or [] if x.get("packCode") == A.CODE and x.get("scheme") == SC]
    m = next((x for x in (rows[0].get("metrics") if rows else []) if x.get("metric") == "approveRate"), {})
    check("drift on the approve rate: 1 of 1 against an expected 0 ± 10% is BREACHED",
          m.get("status") == "BREACHED" and m.get("numerator") == 1 and m.get("denominator") == 1, rows)
    st, b = call("GET", "/portfolio/api/reports/datasets/AUTO_DECISIONS/rows", actor="cro")
    drows = (b or {}).get("rows") if isinstance(b, dict) else None
    drows = drows if isinstance(drows, list) else []
    mine = [r for r in drows if r.get("applicationReference") in deals.values()]
    check("the AUTO_DECISIONS dataset holds an AUTO_APPROVE row",
          st == 200 and any(r.get("outcome") == "AUTO_APPROVE" for r in mine), (st, len(drows)))
    ovr = [r for r in mine if r.get("applicationReference") == deals["O"] and r.get("outcome") == "AUTO_APPROVE"]
    o = ovr[0] if ovr else {}
    check("...and the approval override on it: overrides stated, overrideCount 1, overrideRoutedDecisionId the"
          " override's decision",
          len(ovr) == 1 and isinstance(o.get("overrides"), str) and o.get("overrides").strip()
          and o.get("overrides") not in ("none", "NOT_APPLICABLE") and o.get("overrideCount") == 1
          and override_id is not None and o.get("overrideRoutedDecisionId") == str(override_id),
          ({k: o.get(k) for k in ("overrides", "overrideCount", "overrideRoutedDecisionId")}, override_id))


if __name__ == "__main__":
    H.main_with("e2e_auto_decision_approve", run)
