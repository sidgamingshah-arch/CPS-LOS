#!/usr/bin/env python3
"""
BDB H.7 — a channel's instant decision (W3 lane a). Needs the shared stack (gateway :8080, PERMISSIVE, run-all.sh with
HELIX_DECISION_CHANNEL_TEST_BUDGET_OVERRIDE_ENABLED=true for the over-budget probe).

Setup: two run-unique API clients (ONLINE, PARTNER) on their policies; a dual-signed DECLINE_ONLY AUTO_DECISION_POLICY
(preview-ack recorded) with three SME schemes — one whose decline rule fires on every rated deal, one whose rule never
fires, and the approving scheme's DECLINE_ONLY precursor (rollout order: §12 starts approving it in a later version of
the same pack line) — all on the channel policies' schemes[]. A deal is made ready as a person would: adopted, approved
by a second person, owned through a CLAIM an RM head accepts, spread confirmed, rated and confirmed, priced and the price
accepted (its delivered documents count as received, verified by no one: owner decision 2026-12-22, item 14); for an
approval the CDD is also signed off and a scheme-scoped ELIGIBILITY_POLICY passes it (lane b's harness). At exit the pack
is OFF again, every master this suite moved is back (each checked against its snapshot), the eligibility policy and the
run's applicant channel preferences retired (each checked), every kill switch it pulled lifted (checked: none is still
suspended; a pending resumption is approved, never filed twice) and the clients revoked. Any abort — this suite's
or a fixture's — is a FAIL and a non-zero exit (e2e_channel_intake.finish).

Asserts:
  * EVERY answer the channel gets — each POST and each GET status read — has exactly the status-only keys, a status of
    the governed vocabulary, facts within LifecycleNoticeService.APPLICANT_VARS and no internal word (readiness, refer
    reason, outcome code, authority, rating, pricing, suspension, a person) beside the governed customer text;
  * instant decision OFF is 409 and routes nothing; not ready, the channel sees only INFORMATION_REQUIRED (documents) or
    IN_REVIEW, /record names every missing item, nothing is routed and the workflow is unchanged;
  * /readiness and /record are 200 for a person holding channel-intake-review; the channel token is refused AT THE
    GATEWAY (403 SCOPE_REFUSED naming the internal-only pattern) and a SERVICE X-Actor is 403 at the service;
  * ready + a decline rule fires: AUTO_DECLINE synchronously; the decision and its pins match the replay; the channel
    sees IN_REVIEW until a named person releases the notice, then DECLINED with the DECLINE_REASON customerText; with
    holdApplicantWhenAutomated false it sees DECLINED at once;
  * ready + no rule fires: REFER; nothing in credit decisions, nothing on the approval queue, the workflow (instance,
    every stage's status and completion, every transition) unchanged; the channel sees IN_REVIEW; the RM of record then
    routes as today (routedBy the RM, APPROVAL_ROUTED names the RM, requiredAuthority = the exposure-norms preview) and
    the lane's REFER row (at least one) is not duplicated by that route;
  * SHADOW: the channel call records no shadow row and leaves the workflow unchanged, the RM's route records one;
  * kill switch suspended: /record shows REFER with SUSPENDED:, the channel sees IN_REVIEW, the workflow unchanged;
  * callers: a person 403; another channel 404 with the same body as an unknown ref; a steering body 400;
  * repeats get the decision of record back; two concurrent requests give one decision, the second replayed;
  * the channel token on /route and /decide is 403 SCOPE_REFUSED (outside its scopes);
  * latency: every answer states latencyMs / budgetMs / withinBudget, withinBudget == (latencyMs <= budgetMs); a 1 ms
    budget gives false and CHANNEL_DECISION_OVER_BUDGET, outcome unchanged; the p95 is printed, not asserted;
  * rating, pricing and spread are byte-identical after the instant decision;
  * AUTO_APPROVE (owner decision 2026-12-22, item 16, on lane b's approval lane): an APPROVE_AND_DECLINE version of the
    pack (dual-signed, preview recorded): /record shows AUTO_APPROVE synchronously, the decision DECIDED / AUTOMATED;
    the channel reads IN_REVIEW (no amount) while the applicant notice is HELD; a signer of the pack cannot release it,
    a named person does, and the channel then reads APPROVED with facts within APPLICANT_VARS (the decision's amount
    and currency); with holdApplicantWhenAutomated false on LIFECYCLE_APPROVED the gate does not hold and the channel
    reads APPROVED at once. SKIPPED, with the reason, only when lane b's harness is not on the branch.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
import e2e_channel_intake as CI  # noqa: E402
import e2e_client_credentials as CC  # noqa: E402

try:
    import _auto_decision_harness as ADH  # noqa: E402  - lane b's approval lane (scheme, eligibility policy)
except ImportError:   # not on this branch: §12 is SKIPPED, with the reason
    ADH = None

RUN = CI.RUN
JUR = "IN-RBI"
SCHEME_D, SCHEME_R, SCHEME_A = f"CHD{RUN[-5:]}", f"CHR{RUN[-5:]}", f"CHA{RUN[-5:]}"
CTRL = "/decision/api/auto-decision/control"
# What the channel may see (review fix a-testhonesty-5): ChannelDecisionService.answer / status, and their facts.
ANSWER_KEYS = {"applicationRef", "externalRef", "status", "documentsRequired", "facts", "requestId", "replayed",
               "latencyMs", "budgetMs", "withinBudget"}
STATUS_KEYS = {"applicationRef", "externalRef", "status", "documentsRequired", "facts"}
STATUSES = {"RECEIVED", "INFORMATION_REQUIRED", "IN_REVIEW", "APPROVED", "DECLINED", "WITHDRAWN"}
APPLICANT_VARS = {"reference", "subjectRef", "counterpartyRef", "customerReasonText", "amount", "currency", "facilityRef",
                  "settlementText"}
CODE = f"w3a_channel_{RUN}"
AUTHOR, POLICY_SIGNER, MRM_SIGNER = "policy.author.w3a", "policy.signer.w3a", "modelrisk.carol"
RM, HEAD, APPROVER, REVIEWER = "rm.user", "rm.head", "credit.head", "credit.officer"
PASS = FAIL = 0
LAT = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:500]}")


def call(method, path, body=None, actor=None, token=None, headers=None):
    return CI.call(method, path, body, actor=actor, token=token, headers=headers)


def must(st, b, label, status=200):
    global FAIL
    if st != status:
        FAIL += 1
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}")
        raise SystemExit(1)
    return b


msg, q = CI.msg, CI.q


# ------------------------------------------------------------------ the automated policy

def decline_scheme(code, value):
    return {"code": code, "label": f"W3 lane a channel scheme {code}", "scope": {"segments": ["SME"]},
            "currency": "INR", "maxAmount": 100_000_000,
            "requiredEvidence": ["spreadConfirmed", "ratingConfirmed"],
            "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                             "value": value, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
            "approveWhen": []}


def auto_policy(mode="DECLINE_ONLY"):
    # SCHEME_A is here in its DECLINE_ONLY shape (a rule that never fires, no deal uses it before §12): the rollout order
    # (owner decision 1) lets §12's APPROVE_AND_DECLINE version of this pack line approve only a scheme an earlier,
    # dual-signed DECLINE_ONLY version of the same line ran.
    return {"mode": mode, "qaSampleRate": 0.0, "appealWindowDays": 15, "overrideWindowDays": 30, "illustrative": True,
            "schemes": [decline_scheme(SCHEME_D, 0.0), decline_scheme(SCHEME_R, 0.999), decline_scheme(SCHEME_A, 1.0)]}


def call_long(method, path, actor, timeout=300):
    """A call that may run a full impact preview (each bounded by the decision-service's preview time budget)."""
    st, txt, _ = CC.raw(method, path, None, {"Content-Type": "application/json", "X-Actor": actor}, timeout=timeout)
    try:
        return st, (json.loads(txt) if txt else None)
    except ValueError:
        return st, txt


def activate(payload, label):
    d = must(*call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "AUTO_DECISION_POLICY", "code": CODE,
                                                    "payload": payload, "effectiveFrom": "2026-01-01",
                                                    "rationale": "w3 lane a channel e2e"}, actor=AUTHOR), f"draft {label}")
    must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor=POLICY_SIGNER), f"policy {label}")
    if payload.get("mode") not in ("OFF", "SHADOW"):
        must(*call_long("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", MRM_SIGNER), f"preview-ack {label}")
    return must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=model-risk", actor=MRM_SIGNER),
                f"mrm {label}")


def channel_policy(principals, instant):
    """The channel policy with the suite's schemes on its schemes[] (review fix a-channelsecurity-5: a channel sets only
    a scheme its policy lists)."""
    return {**CI.policy(principals, instant=instant), "schemes": [SCHEME_D, SCHEME_R, SCHEME_A]}


def lift_switches(keys, label="W3 lane a e2e cleanup"):
    """Lift every kill switch in `keys` that is still suspended (review fix a-testhonesty-8; e2e_auto_decision_monitoring's
    restore): approve the PENDING resumption when one is open — a second request is 409 AUTO_DECISION_RESUME_PENDING —
    else file one; the approver is never its maker. Then check none is still suspended, and keep in `keys` only those."""
    for key in list(keys):
        def lift(key=key):
            st, state = call("GET", CTRL, actor="cro")
            if st == 200 and isinstance(state, dict) and key not in (state.get("suspendedScopes") or []):
                return
            pend = [r for r in ((state or {}).get("pendingResumptions") or [] if isinstance(state, dict) else [])
                    if r.get("recordKey") == key]
            if pend:
                rid, maker = pend[0].get("id"), pend[0].get("maker")
            else:
                st, rq = call("POST", f"{CTRL}/resume-requests", {"recordKey": key, "reason": label}, actor="cro")
                rid, maker = (rq.get("id") if st == 200 and isinstance(rq, dict) else None), "cro"
            if rid:
                call("POST", f"{CTRL}/resume-requests/{rid}/approve", {"comment": label},
                     actor="credit.head" if maker != "credit.head" else "cro")

        # Review fix a-r3-7: one switch's transport error never leaves the next one suspended.
        CI.restore_step(f"the kill switch {key} is lifted", lift)
    st, state = call("GET", CTRL, actor="cro")
    left = [k for k in keys if k in ((state or {}).get("suspendedScopes") or [])] \
        if st == 200 and isinstance(state, dict) else list(keys)
    check("no kill switch this suite pulled is still suspended (control state read)", st == 200 and not left,
          f"{st} {left}")
    keys[:] = left
    return not left


# ------------------------------------------------------------------ deals

SEQ = [0]


def intake(tok, scheme, docs=None, channel="ONLINE"):
    SEQ[0] += 1
    n = SEQ[0]
    pan = f"AAACH{(int(RUN[-3:]) * 10 + n) % 10000:04d}{chr(65 + n % 26)}"
    env = CI.envelope(channel, f"CHD-{RUN}-{n}", CI.customer(f"Instant Looms {RUN}-{n} Pvt Ltd", pan=pan,
                                                             customerExternalRef=f"CHDC-{RUN}-{n}"),
                      docs=docs, scheme=scheme)
    a = must(*CI.deliver(env, token=tok), f"intake {n}")
    ref = a["channelView"]["applicationRef"]
    return ref, CI.app_of(ref)["counterpartyRef"]


def make_ready(ref, cp_ref, accept_price=True, kyc=False):
    # Owner decision 2026-12-22 (item 14; reverses review fix a-governance-2): a channel document counts without a
    # person, so DOCUMENTS_COMPLETE is met by the delivered documents as received — no one verifies them here.
    cp = CI.cp_by_ref(cp_ref)
    must(*call("POST", f"/counterparty/api/initiation/intake/{cp['id']}/adopt", {"reason": "e2e: intake pack reviewed"},
               actor=RM), "adopt")
    if kyc:
        # An automated approval needs every approval evidence item, kycVerified among them: the borrower profile, then
        # the CDD sign-off by a person other than the adopter — both strict, so a refused step is a FAIL here, not a
        # REFER that §12 would misread.
        must(*call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
                   {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
                   actor=RM), "the borrower profile")
        must(*call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer"),
             "the CDD sign-off")
        check(f"{ref}: KYC is VERIFIED by a second person before the deal is asked",
              (CI.cp_by_ref(cp_ref) or {}).get("kycStatus") == "VERIFIED", CI.cp_by_ref(cp_ref))
    else:
        call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    must(*call("POST", f"/counterparty/api/initiation/prospects/{cp['id']}/approve", actor=APPROVER), "approve obligor")
    c = must(*call("POST", f"/counterparty/api/initiation/counterparties/{cp['id']}/ownership/request",
                   {"toRm": RM, "mode": "CLAIM", "note": "e2e"}, actor=RM), "claim")
    must(*call("POST", f"/counterparty/api/initiation/ownership/{c['id']}/decision?accept=true", actor=HEAD), "accept")
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"),
         "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor=REVIEWER), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=REVIEWER), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor=RM), "pricing")
    if accept_price:
        must(*call("POST", f"/risk/api/risk/{ref}/pricing/accept", None, actor=RM), "accept price")
    return ref


def ready_deal(tok, scheme):
    ref, cp_ref = intake(tok, scheme)
    return make_ready(ref, cp_ref)


def channel_shape(ref, b, keys, label):
    """What the channel may see, checked on EVERY answer it gets (review fix a-testhonesty-5): exactly the status-only
    keys, a status of the governed vocabulary, facts within APPLICANT_VARS, and no internal word (readiness item, refer
    reason, outcome code, authority, rating, pricing, suspension, a person) — the governed customer text, which is the
    bank's chosen wording, is set aside before the word scan."""
    ok_keys = isinstance(b, dict) and set(b) == keys
    facts = (b.get("facts") if isinstance(b, dict) else None)
    check(f"{ref}: the {label} has exactly the channel's keys, a governed status and APPLICANT_VARS facts only",
          ok_keys and b.get("status") in STATUSES and isinstance(facts, dict) and set(facts) <= APPLICANT_VARS
          and isinstance(b.get("documentsRequired"), list),
          f"{sorted(set(b) ^ keys) if isinstance(b, dict) else b} {b}")
    scrub = dict(b, facts={k: v for k, v in facts.items() if k != "customerReasonText"}) \
        if isinstance(b, dict) and isinstance(facts, dict) else b
    words = channel_safe(scrub)
    check(f"{ref}: the {label} names no readiness item, refer reason, outcome, authority or person", not words, words)


def ask(ref, tok, body=None, headers=None):
    st, b = call("POST", f"/decision/api/channel-decisions/{q(ref)}", body, token=tok, headers=headers)
    if st == 200 and isinstance(b, dict):
        LAT.append(b.get("latencyMs"))
        check(f"{ref}: the answer states latencyMs / budgetMs / withinBudget consistently",
              isinstance(b.get("latencyMs"), int) and isinstance(b.get("budgetMs"), int)
              and b.get("withinBudget") == (b["latencyMs"] <= b["budgetMs"]), b)
        channel_shape(ref, b, ANSWER_KEYS, "answer")
    return st, b


def channel_status(ref, tok, quiet=False):
    """The channel's own GET status read, its shape checked like an answer's (quiet: a polling read, checked by the
    caller once it settles)."""
    st, b = call("GET", f"/decision/api/channel-decisions/{q(ref)}", token=tok)
    if st == 200 and not quiet:
        channel_shape(ref, b, STATUS_KEYS | ({"requestId"} if isinstance(b, dict) and "requestId" in b else set()),
                      "status read")
    return st, (b if isinstance(b, dict) else {})


def wf_state(ref):
    """The deal's whole workflow, strict (review fix a-testhonesty-2): the instance's stage, status, completion, SLA
    breach and last evidence, every stage's status, completion, attribution (the evidence that closed it) and block,
    and every transition — canonical JSON, compared before and after a REFER. An unreadable view is a failure, never a
    state that compares equal to itself. Review fix a-r3-10: the keys are exactly the fields WorkflowInstance and
    WorkflowStageState serialise (the view answers the entities themselves), and a key the view does not answer is a
    failure, never a None that compares equal to itself."""
    st, wf = call("GET", f"/workflow/api/workflow/instances/{q(ref)}", actor=RM)
    if st != 200 or not isinstance(wf, dict) or not isinstance(wf.get("instance"), dict) \
            or not isinstance(wf.get("stages"), list) or not isinstance(wf.get("transitions"), list):
        must(st if st != 200 else None, wf, f"workflow view {ref} (instance, stages, transitions)")
    i = wf["instance"]
    absent = [k for k in WF_INSTANCE_KEYS if k not in i] + sorted({k for s in wf["stages"] for k in WF_STAGE_KEYS
                                                                   if k not in s})
    if absent:
        must(None, absent, f"workflow view {ref} answers every snapshotted field")
    return json.dumps({
        "instance": {k: i.get(k) for k in WF_INSTANCE_KEYS},
        "stages": [{k: s.get(k) for k in WF_STAGE_KEYS} for s in wf["stages"]],
        "transitions": [t.get("id") for t in wf["transitions"]]}, sort_keys=True)


# WorkflowInstance's and WorkflowStageState's own field names (workflow-service entity/), as the view serialises them.
WF_INSTANCE_KEYS = ("applicationReference", "currentStageKey", "status", "completedAt", "slaBreached", "lastEvidenceAct",
                    "lastEvidenceAt")
WF_STAGE_KEYS = ("stageKey", "status", "completedAt", "completedBy", "completedByType", "completionBasis",
                 "attributedTo", "attributedToKind", "evidenceKind", "evidenceRef", "evidencedAt", "blockedReason")


def on_approval_queue(ref):
    """Strict (review fix a-testhonesty-2): an unreadable queue is a failure, never an empty one."""
    st, items = call("GET", "/decision/api/decisions/pending", actor=REVIEWER)
    if st != 200 or not isinstance(items, list):
        must(st if st != 200 else None, items, "the approval queue answers a list")
    return [i for i in items if isinstance(i, dict) and i.get("applicationReference") == ref]


def record(ref):
    return must(*call("GET", f"/decision/api/channel-decisions/{q(ref)}/record", actor=REVIEWER), f"record {ref}")


def history(ref):
    # Strict (review fix a-r2-6): an unreadable history is a failure, never an empty one ("nothing routed" would pass).
    h = must(*call("GET", f"/decision/api/decisions/{q(ref)}/history", actor=RM), f"decision history {ref}")
    if not isinstance(h, list):
        must(None, h, f"decision history {ref} is not a list")
    return h


def auto_rows(ref):
    # Strict, as history(): an unreadable evaluation list is a failure, never {evaluations: []}.
    b = must(*call("GET", f"/decision/api/decisions/{q(ref)}/auto-decisions", actor=RM), f"auto-decisions {ref}")
    if not isinstance(b, dict) or not isinstance(b.get("evaluations"), list) or not isinstance(b.get("shadows"), list):
        must(None, b, f"auto-decisions {ref} has no evaluations / shadows lists")
    return b


def figures(ref):
    st, r = call("GET", f"/risk/api/risk/{q(ref)}", actor=RM)
    st2, s = call("GET", f"/origination/api/applications/{q(ref)}/spread/versions", actor=RM)
    r = r if isinstance(r, dict) else {}
    return json.dumps({"rating": r.get("rating"), "pricing": r.get("pricing"), "spread": s}, sort_keys=True)


TIPPING = ["readiness", "referreason", '"refer"', "missing", "authority", "auto_decline", "auto_approve", "outcome", "rating",
           "spread", "pricing", "rm.", "suspend"]


def channel_safe(view):
    t = json.dumps(view).lower()
    return [w for w in TIPPING if w in t]


def wait(fn, seconds=25):
    end = time.time() + seconds
    v = fn()
    while not v and time.time() < end:
        time.sleep(1)
        v = fn()
    return v


ROUTES = ("LIFECYCLE_DECLINED", "LIFECYCLE_APPROVED")


def main():
    H.seed_actor(AUTHOR, "W3 lane a policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(POLICY_SIGNER, "W3 lane a policy signer", ["POLICY_APPROVER"])
    H.invalidate_rbac()
    # Review fix a-testhonesty-8: every master this suite may move is snapshotted first, and each is checked against its
    # snapshot at exit (a missing seed is itself a failure, not a restore silently skipped).
    seeded = {k: (CI.active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") for k in ("ONLINE", "PARTNER")}
    routes = {k: CI.active("NOTIFICATION_ROUTE", k) for k in ROUTES}
    for k, rec in routes.items():
        check(f"NOTIFICATION_ROUTE/{k} is seeded (the suite moves its hold flag and restores it)",
              isinstance(rec, dict) and isinstance(rec.get("payload"), dict), rec)
    suspended, elig, prefs = [], [], []
    try:
        tok_on = CI.client(CI.ONLINE_ID)
        tok_pa = CI.client(CI.PARTNER_ID)
        CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", channel_policy([CI.ONLINE_P], False))
        CI.put_master("CHANNEL_INTAKE_POLICY", "PARTNER", channel_policy([CI.PARTNER_P], True))
        activate(auto_policy(), "DECLINE_ONLY")
        sections(tok_on, tok_pa, routes, suspended, elig, prefs)
    finally:
        # Review fix a-r3-7: every restore step runs through CI.restore_step — robust to ANY exception (must()'s
        # SystemExit has counted its FAIL; a URLError / timeout / KeyError is a FAIL there), so a transport error in one
        # never skips the later restores, their snapshot checks or the client revocation, and the exit stays non-zero.
        print("== 99. restore ==")
        step = CI.restore_step
        step("the kill switches this suite pulled are lifted", lambda: lift_switches(suspended))

        def off_again():
            off = activate(auto_policy("OFF"), "restore OFF")
            check("the jurisdiction's AUTO_DECISION_POLICY is OFF again", (off.get("payload") or {}).get("mode") == "OFF"
                  and off.get("active") is True, off)

        step("the jurisdiction's AUTO_DECISION_POLICY is OFF again", off_again)
        for key in elig:
            step(f"the scheme's ELIGIBILITY_POLICY {key} is retired (retire)",
                 lambda key=key: ADH.retire_eligibility(key))

            def elig_gone(key=key):
                st, rec = call("GET", f"/config/api/masters/ELIGIBILITY_POLICY/{q(key)}?jurisdiction={JUR}", actor=RM)
                check(f"the scheme's ELIGIBILITY_POLICY {key} is retired (its record in force says active false)",
                      st == 200 and isinstance(rec, dict) and (rec.get("payload") or {}).get("active") is False,
                      f"{st} {rec}")

            step(f"the scheme's ELIGIBILITY_POLICY {key} is retired (read)", elig_gone)
        step("the run's APPLICANT_CHANNEL_PREFERENCE records are retired", lambda: retire_preferences(prefs))
        for k, p in seeded.items():
            def policy_back(k=k, p=p):
                if p is not None and (CI.active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") != p:
                    step(f"the shipped CHANNEL_INTAKE_POLICY {k} is restored",
                         lambda: CI.put_master("CHANNEL_INTAKE_POLICY", k, p, "e2e: restore"))
                check(f"the shipped CHANNEL_INTAKE_POLICY {k} is back (its payload equals the snapshot)",
                      (CI.active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") == p,
                      (CI.active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload"))

            step(f"the shipped CHANNEL_INTAKE_POLICY {k} is back", policy_back)
        for k, rec in routes.items():
            if not rec:
                continue

            def route_back(k=k, rec=rec):
                if (CI.active("NOTIFICATION_ROUTE", k) or {}).get("payload") != rec.get("payload"):
                    step(f"NOTIFICATION_ROUTE/{k} is restored",
                         lambda: CI.put_master("NOTIFICATION_ROUTE", k, rec["payload"], "e2e: restore"))
                check(f"NOTIFICATION_ROUTE/{k} is back (its payload equals the snapshot)",
                      (CI.active("NOTIFICATION_ROUTE", k) or {}).get("payload") == rec.get("payload"),
                      (CI.active("NOTIFICATION_ROUTE", k) or {}).get("payload"))

            step(f"NOTIFICATION_ROUTE/{k} is back", route_back)
        for cid in (CI.ONLINE_ID, CI.PARTNER_ID):
            step(f"the API client {cid} is revoked", lambda cid=cid: CI.revoke(cid))


def lifecycle_notice(ref, event, seconds=30):
    """The deal's decided lifecycle notice rows for `event`, once each is ENQUEUED (lane b's read)."""
    rows = []
    end = time.time() + seconds
    while time.time() < end:
        st, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref)}", actor=RM)
        rows = [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("eventType") == event]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            return rows
        time.sleep(0.5)
    return rows


def applicant_notes(ref, event):
    st, rows = call("GET", f"/decision/api/notifications?subjectRef={q(ref)}&eventType={q(event)}", actor=RM)
    return [n for n in (rows if st == 200 and isinstance(rows, list) else [])
            if "APPLICANT" in (n.get("recipientRoles") or [])]


def prefer_email(cp_ref, prefs):
    """A run-only APPLICANT_CHANNEL_PREFERENCE for the deal's counterparty (lane b's prefer_channel), so the decided
    notice has an applicant leg for the gate to hold; retired (a new inactive version) at exit."""
    payload = {"channels": ["EMAIL"], "email": f"w3a.{RUN}.{cp_ref.lower()}@applicant.invalid", "active": True}
    rec = must(*call("POST", "/config/api/masters/APPLICANT_CHANNEL_PREFERENCE",
                     {"recordKey": cp_ref, "jurisdiction": None, "payload": payload}, actor="config.admin"),
               f"preference {cp_ref}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve preference {cp_ref}")
    prefs.append((cp_ref, payload))


def retire_preferences(prefs):
    """Each key's retirement and its read are their own restore step (review fix a-r3-7): one key's transport error never
    leaves the next key's preference in force."""
    for key, payload in prefs:
        def retire(key=key, payload=payload):
            rec = must(*call("POST", "/config/api/masters/APPLICANT_CHANNEL_PREFERENCE",
                             {"recordKey": key, "jurisdiction": None, "payload": dict(payload, active=False)},
                             actor="config.admin"), f"retire preference {key}")
            must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
                 f"approve retirement {key}")

        def retired(key=key):
            check(f"the run's APPLICANT_CHANNEL_PREFERENCE {key} is retired (its record in force says active false)",
                  (CI.active("APPLICANT_CHANNEL_PREFERENCE", key) or {}).get("payload", {}).get("active") is False,
                  CI.active("APPLICANT_CHANNEL_PREFERENCE", key))

        CI.restore_step(f"the run's APPLICANT_CHANNEL_PREFERENCE {key} is retired (retire)", retire)
        CI.restore_step(f"the run's APPLICANT_CHANNEL_PREFERENCE {key} is retired (read)", retired)


def same_amount(a, b):
    try:
        return a is not None and b is not None and float(a) == float(b)
    except (TypeError, ValueError):
        return False


def scope_refused_outside(st, b):
    """The gateway's refusal of a door the client was never granted (not the internal-only wording, not a service's
    own 403)."""
    m = msg(b)
    return st == 403 and m.startswith("SCOPE_REFUSED: ") and "is outside this API client's scopes" in m


def sections(tok_on, tok_pa, routes, suspended, elig, prefs):
    st, reason = call("GET", "/config/api/masters/DECLINE_REASON/DR_PD_ABOVE_APPETITE", actor=RM)
    customer_text = ((reason or {}).get("payload") or {}).get("customerText")
    check("the DECLINE_REASON carries a governed customerText", bool(customer_text), reason)

    print("== 1. instant decision OFF ==")
    ref_off = ready_deal(tok_on, SCHEME_D)
    st, b = ask(ref_off, tok_on)
    check("instant decision OFF is 409 CHANNEL_INSTANT_DECISION_OFF", st == 409
          and "CHANNEL_INSTANT_DECISION_OFF" in msg(b), f"{st} {msg(b)}")
    check("…and nothing was routed", history(ref_off) == [] and auto_rows(ref_off)["evaluations"] == [])
    CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", channel_policy([CI.ONLINE_P], True))

    print("== 2. not ready ==")
    ref_nr, _ = intake(tok_on, SCHEME_D, docs=[])
    wf0 = wf_state(ref_nr)
    st, a = ask(ref_nr, tok_on)
    check("not ready, documents missing: the channel sees INFORMATION_REQUIRED with documentsRequired",
          st == 200 and a["status"] == "INFORMATION_REQUIRED" and a["documentsRequired"] == ["FINANCIAL_STATEMENT"], a)
    rec = record(ref_nr)
    missing = rec["requests"][-1]["missingItems"]
    check("/record names every missing item",
          set(missing) == {"COUNTERPARTY_APPROVED", "RM_OF_RECORD", "DOCUMENTS_COMPLETE", "SPREAD_CONFIRMED",
                           "RATING_PRESENT", "RATING_CONFIRMED", "PRICING_ACCEPTED"}
          and rec["requests"][-1]["internalOutcome"] == "REFER", missing)
    check("nothing was routed (no credit decision, no automated evaluation)",
          history(ref_nr) == [] and auto_rows(ref_nr)["evaluations"] == [])
    check("the workflow is unchanged (instance, every stage, every transition)", wf_state(ref_nr) == wf0)
    ref_np, cp_np = intake(tok_on, SCHEME_D)
    make_ready(ref_np, cp_np, accept_price=False)
    wf0 = wf_state(ref_np)
    st, a = ask(ref_np, tok_on)
    check("ready but for the accepted price: IN_REVIEW, nothing routed",
          st == 200 and a["status"] == "IN_REVIEW" and history(ref_np) == []
          and record(ref_np)["requests"][-1]["missingItems"] == ["PRICING_ACCEPTED"], a)
    check("…and the workflow is unchanged", wf_state(ref_np) == wf0)

    print("== 3. bank reads ==")
    st, rd = call("GET", f"/decision/api/channel-decisions/{q(ref_np)}/readiness", actor=REVIEWER)
    check("/readiness is 200 for a person holding channel-intake-review, each item quoting its source",
          st == 200 and rd["met"] is False and len(rd["items"]) == 9 and all(i.get("source") for i in rd["items"]), rd)
    for path in ("readiness", "record"):
        st, b = call("GET", f"/decision/api/channel-decisions/{q(ref_np)}/{path}", token=tok_on)
        # Review fix a-testhonesty-7: the GATEWAY's internal-only refusal, named — the service's own person-only 403
        # (which also answers a SERVICE principal) does not pass this check.
        check(f"/{path} with the channel token is refused at the gateway (403 SCOPE_REFUSED, internal-only, named)",
              CI.internal_refused(st, b, f"GET /decision/api/channel-decisions/*/{path}"), f"{st} {msg(b)}")
        st, b = call("GET", f"/decision/api/channel-decisions/{q(ref_np)}/{path}", actor="system.batch")
        check(f"/{path} with a SERVICE X-Actor is 403 at the service", st == 403
              and not msg(b).startswith("SCOPE_REFUSED"), f"{st} {msg(b)}")

    print("== 4. callers ==")
    st, b = call("POST", f"/decision/api/channel-decisions/{q(ref_np)}", actor=RM)
    check("a person is 403", st == 403, f"{st} {msg(b)}")
    st1, b1 = call("POST", f"/decision/api/channel-decisions/{q(ref_np)}", token=tok_pa)
    st2, b2 = call("POST", f"/decision/api/channel-decisions/NOPE-{RUN}", token=tok_pa)
    check("another channel's application is 404 with the same body as an unknown ref",
          st1 == 404 and st2 == 404 and msg(b1) == msg(b2), f"{st1} {msg(b1)} | {st2} {msg(b2)}")
    st, b = call("POST", f"/decision/api/channel-decisions/{q(ref_np)}", {"outcome": "APPROVE"}, token=tok_on)
    check("a steering body is 400", st == 400, f"{st} {msg(b)}")
    st, b = call("POST", f"/decision/api/decisions/{q(ref_np)}/route", token=tok_on)
    check("the channel token on /route is 403 SCOPE_REFUSED (outside its scopes)", scope_refused_outside(st, b),
          f"{st} {msg(b)}")
    st, b = call("POST", f"/decision/api/decisions/{q(ref_np)}/decide", {"outcome": "APPROVE"}, token=tok_on)
    check("the channel token on /decide is 403 SCOPE_REFUSED (outside its scopes)", scope_refused_outside(st, b),
          f"{st} {msg(b)}")
    check("…and neither reached decision-service (nothing routed)", history(ref_np) == [])

    print("== 5. ready, a decline rule fires: AUTO_DECLINE ==")
    ref_d = ready_deal(tok_on, SCHEME_D)
    figs = figures(ref_d)
    st, a = ask(ref_d, tok_on)
    rec = record(ref_d)["requests"][-1]
    hist = history(ref_d)
    check("AUTO_DECLINE synchronously (DECIDED / DECLINE, AUTOMATED)",
          st == 200 and rec["internalOutcome"] == "AUTO_DECLINE" and len(hist) == 1 and hist[0]["status"] == "DECIDED"
          and hist[0]["decisionMode"] == "AUTOMATED" and hist[0]["id"] == rec["decisionId"], f"{a} {rec} {hist}")
    check("the channel sees IN_REVIEW while the applicant notice is held", a.get("status") == "IN_REVIEW", a)
    st, sv = channel_status(ref_d, tok_on)
    check("…and so does its status read", st == 200 and sv.get("status") == "IN_REVIEW", sv)
    ev = auto_rows(ref_d)["evaluations"]
    st, rp = call("GET", f"/decision/api/auto-decisions/{ev[0]['id']}/replay", actor=REVIEWER)
    check("the decision and its pins match the replay", st == 200 and rp.get("reproduced") is True
          and ev[0].get("decisionId") == hist[0]["id"], f"{st} {rp}")
    check("rating, pricing and spread are byte-identical", figures(ref_d) == figs)
    st, b = call("POST", f"/decision/api/decisions/{q(ref_d)}/auto/release-notice",
                 {"reason": "Reviewed the automated decline; the customer text is accurate."}, actor=REVIEWER)
    check("a named person releases the applicant notice", st == 200, f"{st} {msg(b)}")
    wait(lambda: channel_status(ref_d, tok_on, quiet=True)[1].get("status") == "DECLINED")
    st, view = channel_status(ref_d, tok_on)
    check("after the release the channel sees DECLINED with the DECLINE_REASON customerText",
          view.get("status") == "DECLINED" and (view.get("facts") or {}).get("customerReasonText") == customer_text,
          view)
    st, a2 = ask(ref_d, tok_on)
    r2 = record(ref_d)["requests"][-1]
    check("a repeat request gets the decision of record back (replayed) and routes nothing",
          st == 200 and a2.get("replayed") is True and r2["decisionId"] == hist[0]["id"] and len(history(ref_d)) == 1,
          f"{a2} {r2}")

    print("== 6. holdApplicantWhenAutomated false: DECLINED at once ==")
    route_rec = routes.get("LIFECYCLE_DECLINED")
    if route_rec:
        CI.put_master("NOTIFICATION_ROUTE", "LIFECYCLE_DECLINED",
                      dict(route_rec["payload"], holdApplicantWhenAutomated=False), "e2e: no hold")
        time.sleep(11)
        ref_h = ready_deal(tok_on, SCHEME_D)
        st, a = ask(ref_h, tok_on)
        check("with the hold off the channel sees DECLINED immediately",
              st == 200 and a.get("status") == "DECLINED"
              and (a.get("facts") or {}).get("customerReasonText") == customer_text, a)
        CI.put_master("NOTIFICATION_ROUTE", "LIFECYCLE_DECLINED", route_rec["payload"], "e2e: restore hold")
        time.sleep(11)

    print("== 7. ready, no rule fires: REFER, the RM routes as a person ==")
    ref_r = ready_deal(tok_on, SCHEME_R)
    wf0 = wf_state(ref_r)
    st, a = ask(ref_r, tok_on)
    rec = record(ref_r)["requests"][-1]
    check("REFER: the channel sees IN_REVIEW", st == 200 and a["status"] == "IN_REVIEW"
          and rec["internalOutcome"] == "REFER" and rec["referReasons"], f"{a} {rec}")
    check("nothing written to credit decisions", history(ref_r) == [])
    check("no approval-queue item for it (the queue read)", not on_approval_queue(ref_r))
    check("the REFER left the workflow unchanged (instance, every stage's status and completion, every transition)",
          wf_state(ref_r) == wf0, f"{wf0} -> {wf_state(ref_r)}")
    refer_rows = len(auto_rows(ref_r)["evaluations"])
    check("the lane recorded its REFER (at least one evaluation row)", refer_rows >= 1, refer_rows)
    st, prev = call("GET", f"/decision/api/decisions/{q(ref_r)}/exposure-norms", actor=RM)
    routed = must(*call("POST", f"/decision/api/decisions/{q(ref_r)}/route", actor=RM), "the RM routes")
    check("the RM of record routes as today: routedBy the RM, requiredAuthority = the exposure-norms preview",
          st == 200 and routed.get("routedBy") == RM and routed.get("status") == "PENDING_APPROVAL"
          and routed.get("requiredAuthority") == (prev or {}).get("requiredAuthority"), f"{routed} {prev}")
    ar = CI.events("decision", "Application", ref_r, "APPROVAL_ROUTED")
    check("APPROVAL_ROUTED names the RM (detail.routedBy)", ar and (ar[-1].get("detail") or {}).get("routedBy") == RM, ar)
    check("the lane's REFER row for the same facts is not duplicated by that route",
          len(auto_rows(ref_r)["evaluations"]) == refer_rows, auto_rows(ref_r)["evaluations"])
    st, a = ask(ref_r, tok_on)
    check("asked again after the person's route: replayed, IN_REVIEW", st == 200 and a.get("replayed") is True
          and a["status"] == "IN_REVIEW", a)

    print("== 8. SHADOW ==")
    activate(auto_policy("SHADOW"), "SHADOW")
    ref_s = ready_deal(tok_on, SCHEME_D)
    wf0 = wf_state(ref_s)
    st, a = ask(ref_s, tok_on)
    check("SHADOW: the channel call routes nothing and records no shadow row",
          st == 200 and a["status"] == "IN_REVIEW" and history(ref_s) == [] and auto_rows(ref_s)["shadows"] == [], a)
    check("…and leaves the workflow unchanged", wf_state(ref_s) == wf0)
    must(*call("POST", f"/decision/api/decisions/{q(ref_s)}/route", actor=RM), "the RM routes under SHADOW")
    check("…and the RM's route records one", len(wait(lambda: auto_rows(ref_s)["shadows"]) or []) == 1)
    activate(auto_policy(), "DECLINE_ONLY again")

    print("== 9. the kill switch ==")
    sw = must(*call("POST", f"{CTRL}/suspend",
                    {"scope": "ALL", "reason": "W3 lane a e2e: channel kill-switch probe"}, actor="cro"), "suspend ALL")
    suspended.append(sw["recordKey"])
    ref_k = ready_deal(tok_on, SCHEME_D)
    wf0 = wf_state(ref_k)
    st, a = ask(ref_k, tok_on)
    rec = record(ref_k)["requests"][-1]
    check("suspended: /record shows REFER with SUSPENDED:, the channel sees IN_REVIEW",
          st == 200 and a["status"] == "IN_REVIEW" and rec["internalOutcome"] == "REFER"
          and any("SUSPENDED:" in r for r in rec["referReasons"]) and history(ref_k) == [], f"{a} {rec}")
    check("…and the workflow is unchanged", wf_state(ref_k) == wf0)
    lift_switches(suspended, "W3 lane a e2e: probe finished")

    print("== 10. concurrency ==")
    ref_c = ready_deal(tok_on, SCHEME_D)
    out = []
    ts = [threading.Thread(target=lambda: out.append(ask(ref_c, tok_on))) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    hist = history(ref_c)
    oks = [b for s, b in out if s == 200]
    check("two concurrent requests give ONE decision, the second replayed",
          len(hist) == 1 and len(oks) == 2 and sorted(bool(b.get("replayed")) for b in oks) == [False, True],
          f"{[s for s, _ in out]} {[b.get('replayed') for b in oks]} {len(hist)}")

    print("== 11. latency ==")
    ref_l = ready_deal(tok_on, SCHEME_D)
    st, a = ask(ref_l, tok_on, headers={"X-Helix-Test-Budget-Ms": "1"})
    rec = record(ref_l)["requests"][-1]
    over = CI.events("decision", "Application", ref_l, "CHANNEL_DECISION_OVER_BUDGET")
    check("a 1 ms budget: withinBudget false, CHANNEL_DECISION_OVER_BUDGET on the trail, the outcome unchanged",
          st == 200 and a.get("budgetMs") == 1 and a.get("withinBudget") is False and over
          and rec["internalOutcome"] == "AUTO_DECLINE", f"{a} {over}")
    lat = sorted(x for x in LAT if isinstance(x, int))
    if lat:
        p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))]
        print(f"  INFO  measured latency over {len(lat)} answers: p50 {lat[len(lat) // 2]} ms, p95 {p95} ms"
              " (reported, not asserted)")

    auto_approve_section(tok_on, routes, elig, prefs)


def auto_approve_section(tok_on, routes, elig, prefs):
    """Owner decision 2026-12-22, item 16 (review fix a-testhonesty-6): an automated approval is held from the channel
    like a decline, deferring to lane b's applicant-notice gate — IN_REVIEW while the notice is held, APPROVED after a
    named person's release; with holdApplicantWhenAutomated false the gate does not hold and the channel reads APPROVED
    at once (the reconciler's choice, ChannelDecisionService.automatedApprovalHold)."""
    print("== 12. AUTO_APPROVE: held from the channel like a decline (owner decision 2026-12-22, item 16) ==")
    if ADH is None:
        print("  SKIP  AUTO_APPROVE: lane b's _auto_decision_harness is not on this branch (ImportError)")
        return
    # The approving scheme passes a scheme-scoped eligibility policy (lane b's harness); the A&D version of THIS suite's
    # pack line follows its dual-signed DECLINE_ONLY versions, which listed SCHEME_A (the rollout order).
    elig.append(ADH.with_eligibility_policy(SCHEME_A))
    time.sleep(CI.TTL)
    payload = dict(auto_policy("APPROVE_AND_DECLINE"), qaSampleRate=0.10, qaSampleOutcomes=["AUTO_DECLINE", "AUTO_APPROVE"],
                   schemes=[decline_scheme(SCHEME_D, 0.0), decline_scheme(SCHEME_R, 0.999), ADH.scheme(SCHEME_A)])
    pack = activate(payload, "APPROVE_AND_DECLINE")
    check("an APPROVE_AND_DECLINE version of the suite's pack is ACTIVE and dual-signed",
          pack.get("active") is True and (pack.get("payload") or {}).get("mode") == "APPROVE_AND_DECLINE"
          and pack.get("policySignedOffBy") == POLICY_SIGNER and pack.get("modelRiskSignedOffBy") == MRM_SIGNER,
          {k: pack.get(k) for k in ("code", "version", "active", "policySignedOffBy", "modelRiskSignedOffBy")})

    # -- held: IN_REVIEW, then APPROVED after a named person's release
    ref_a, cp_a = intake(tok_on, SCHEME_A)
    make_ready(ref_a, cp_a, kyc=True)
    prefer_email(cp_a, prefs)
    time.sleep(11)   # the notice reader's master cache sees the applicant's preference
    figs = figures(ref_a)
    st, a = ask(ref_a, tok_on)
    rec = record(ref_a)["requests"][-1]
    hist = history(ref_a)
    approved = len(hist) == 1 and hist[0].get("status") == "DECIDED" and hist[0].get("decisionMode") == "AUTOMATED" \
        and str(hist[0].get("outcome")).upper() in ("APPROVE", "CONDITIONAL_APPROVE")
    check("AUTO_APPROVE synchronously: /record names it, the decision of record is DECIDED / APPROVE, AUTOMATED",
          st == 200 and rec.get("internalOutcome") == "AUTO_APPROVE" and approved
          and hist[0].get("id") == rec.get("decisionId"), f"{a} {rec} {hist}")
    if rec.get("internalOutcome") != "AUTO_APPROVE":
        print("    the lane's reasons (bank record only):", str(rec.get("referReasons"))[:600])
    check("held: the channel's answer reads IN_REVIEW with no amount (its facts are the reference only)",
          a.get("status") == "IN_REVIEW" and set((a.get("facts") or {})) == {"reference"}, a)
    rows = lifecycle_notice(ref_a, "LIFECYCLE_APPROVED")
    check("the decided notice's applicant leg is HELD by lane b's gate",
          rows and str(rows[0].get("applicantOutcome", "")).startswith("HELD"), rows[:1])
    check("…and nothing reached the applicant", not applicant_notes(ref_a, "LIFECYCLE_APPROVED"))
    st, sv = channel_status(ref_a, tok_on)
    check("the channel's status read says IN_REVIEW too, with no amount",
          st == 200 and sv.get("status") == "IN_REVIEW" and "amount" not in (sv.get("facts") or {}), sv)
    check("rating, pricing and spread are byte-identical after the automated approval", figures(ref_a) == figs)
    why = {"reason": "Reviewed the automated approval; tell the applicant."}
    st, b = call("POST", f"/decision/api/decisions/{q(ref_a)}/auto/release-notice", why, actor=MRM_SIGNER)
    check("a signer of the pack cannot release it (403 naming the signature)",
          st == 403 and "signed the policy" in msg(b), f"{st} {msg(b)}")
    st, sv = channel_status(ref_a, tok_on)
    check("…and the channel still reads IN_REVIEW", st == 200 and sv.get("status") == "IN_REVIEW", sv)
    st, b = call("POST", f"/decision/api/decisions/{q(ref_a)}/auto/release-notice", why, actor=REVIEWER)
    check("a named person who signed nothing releases it (200)", st == 200, f"{st} {msg(b)}")
    wait(lambda: channel_status(ref_a, tok_on, quiet=True)[1].get("status") == "APPROVED")
    st, sv = channel_status(ref_a, tok_on)
    facts = sv.get("facts") or {}
    check("after the release the channel reads APPROVED, facts within APPLICANT_VARS: the decision's amount and currency",
          sv.get("status") == "APPROVED" and set(facts) <= APPLICANT_VARS and facts.get("currency") == "INR"
          and same_amount(facts.get("amount"), hist[0].get("amount") if hist else None),
          f"{sv} decision amount {hist[0].get('amount') if hist else None}")
    sent = []
    end = time.time() + 30
    while not sent and time.time() < end:
        sent = applicant_notes(ref_a, "LIFECYCLE_APPROVED")
        if not sent:
            time.sleep(1)
    check("…and the applicant is told, in the customer-facing wording (the notice the channel waited for)",
          len(sent) == 1 and sent[0].get("templateKey") == "LIFECYCLE_APPROVED_APPLICANT", sent)
    st, a2 = ask(ref_a, tok_on)
    check("a repeat request is replayed, reads APPROVED and routes nothing",
          st == 200 and a2.get("replayed") is True and a2.get("status") == "APPROVED" and len(history(ref_a)) == 1, a2)

    # -- holdApplicantWhenAutomated false on LIFECYCLE_APPROVED: the gate does not hold, APPROVED at once
    appr = routes.get("LIFECYCLE_APPROVED")
    if not appr:
        return
    CI.put_master("NOTIFICATION_ROUTE", "LIFECYCLE_APPROVED",
                  dict(appr["payload"], holdApplicantWhenAutomated=False), "e2e: no hold on an automated approval")
    ref_b, cp_b = intake(tok_on, SCHEME_A)
    make_ready(ref_b, cp_b, kyc=True)
    prefer_email(cp_b, prefs)
    time.sleep(11)   # the route flag and the preference, both through the notice reader's master cache
    st, a = ask(ref_b, tok_on)
    rec = record(ref_b)["requests"][-1]
    hb = history(ref_b)
    check("hold off: AUTO_APPROVE, and the channel's answer reads APPROVED at once with the amount and currency",
          st == 200 and rec.get("internalOutcome") == "AUTO_APPROVE" and a.get("status") == "APPROVED"
          and (a.get("facts") or {}).get("currency") == "INR" and len(hb) == 1
          and same_amount((a.get("facts") or {}).get("amount"), hb[0].get("amount")), f"{a} {rec} {hb}")
    rows = lifecycle_notice(ref_b, "LIFECYCLE_APPROVED")
    check("…and the applicant leg was not held (no release is needed)",
          rows and not str(rows[0].get("applicantOutcome", "")).startswith("HELD"), rows[:1])
    CI.put_master("NOTIFICATION_ROUTE", "LIFECYCLE_APPROVED", appr["payload"], "e2e: restore the hold")
    time.sleep(11)


if __name__ == "__main__":
    # Review fix a-testhonesty-1: any abort (this suite's must, CI's must on a policy / client step, the client
    # registration's sys.exit, the harnesses' Abort / PolicyRefused) is a FAIL and a non-zero exit, and CI's checks and
    # musts count in this suite's totals.
    CI.finish(main, sys.modules[__name__], CI, H)
