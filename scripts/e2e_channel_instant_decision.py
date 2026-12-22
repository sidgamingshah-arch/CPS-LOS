#!/usr/bin/env python3
"""
BDB H.7 — a channel's instant decision (W3 lane a). Needs the shared stack (gateway :8080, PERMISSIVE, run-all.sh with
HELIX_DECISION_CHANNEL_TEST_BUDGET_OVERRIDE_ENABLED=true for the over-budget probe).

Setup: two run-unique API clients (ONLINE, PARTNER) on their policies; a dual-signed DECLINE_ONLY AUTO_DECISION_POLICY
(preview-ack recorded) with two SME schemes — one whose decline rule fires on every rated deal, one whose rule never
fires (both on the channel policies' schemes[]). A deal is made ready as a person would: adopted, approved by a second
person, owned through a CLAIM an RM head accepts, spread confirmed, rated and confirmed, priced and the price accepted
(its delivered documents count as received, verified by no one: owner decision 2026-12-22, item 14). At exit the pack is OFF again, every
master is back, the kill switch is lifted and the clients are revoked.

Asserts:
  * instant decision OFF is 409 and routes nothing; not ready, the channel sees only INFORMATION_REQUIRED (documents) or
    IN_REVIEW, /record names every missing item, nothing is routed;
  * /readiness and /record are 200 for a person holding channel-intake-review; the channel token is refused at the
    gateway (INTERNAL_ONLY) and a SERVICE X-Actor is 403 at the service;
  * ready + a decline rule fires: AUTO_DECLINE synchronously; the decision and its pins match the replay; the channel
    sees IN_REVIEW until a named person releases the notice, then DECLINED with the DECLINE_REASON customerText; with
    holdApplicantWhenAutomated false it sees DECLINED at once;
  * ready + no rule fires: REFER; nothing in credit decisions or workflow; the channel sees IN_REVIEW; the RM of record
    then routes as today (routedBy the RM, APPROVAL_ROUTED names the RM, requiredAuthority = the exposure-norms preview)
    and the lane's REFER row is not duplicated by that route;
  * SHADOW: the channel call records no shadow row, the RM's route records one;
  * kill switch suspended: /record shows REFER with SUSPENDED:, the channel sees IN_REVIEW;
  * callers: a person 403; another channel 404 with the same body as an unknown ref; a steering body 400;
  * repeats get the decision of record back; two concurrent requests give one decision, the second replayed;
  * the channel token on /route and /decide is 403 SCOPE_REFUSED;
  * latency: every answer states latencyMs / budgetMs / withinBudget, withinBudget == (latencyMs <= budgetMs); a 1 ms
    budget gives false and CHANNEL_DECISION_OVER_BUDGET, outcome unchanged; the p95 is printed, not asserted;
  * rating, pricing and spread are byte-identical after the instant decision;
  * AUTO_APPROVE: lane b's harness, SKIPPED with the reason when it is not on this branch.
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

RUN = CI.RUN
JUR = "IN-RBI"
SCHEME_D, SCHEME_R = f"CHD{RUN[-5:]}", f"CHR{RUN[-5:]}"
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

def auto_policy(mode="DECLINE_ONLY"):
    def scheme(code, value):
        return {"code": code, "label": f"W3 lane a channel scheme {code}", "scope": {"segments": ["SME"]},
                "currency": "INR", "maxAmount": 100_000_000,
                "requiredEvidence": ["spreadConfirmed", "ratingConfirmed"],
                "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                                 "value": value, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
                "approveWhen": []}
    return {"mode": mode, "qaSampleRate": 0.0, "appealWindowDays": 15, "overrideWindowDays": 30, "illustrative": True,
            "schemes": [scheme(SCHEME_D, 0.0), scheme(SCHEME_R, 0.999)]}


def activate(payload, label):
    d = must(*call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "AUTO_DECISION_POLICY", "code": CODE,
                                                    "payload": payload, "effectiveFrom": "2026-01-01",
                                                    "rationale": "w3 lane a channel e2e"}, actor=AUTHOR), f"draft {label}")
    must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor=POLICY_SIGNER), f"policy {label}")
    if payload.get("mode") not in ("OFF", "SHADOW"):
        must(*call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=MRM_SIGNER), f"preview-ack {label}")
    return must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=model-risk", actor=MRM_SIGNER),
                f"mrm {label}")


def channel_policy(principals, instant):
    """The channel policy with the two schemes on its schemes[] (review fix a-channelsecurity-5: a channel sets only a
    scheme its policy lists)."""
    return {**CI.policy(principals, instant=instant), "schemes": [SCHEME_D, SCHEME_R]}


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


def make_ready(ref, cp_ref, accept_price=True):
    # Owner decision 2026-12-22 (item 14; reverses review fix a-governance-2): a channel document counts without a
    # person, so DOCUMENTS_COMPLETE is met by the delivered documents as received — no one verifies them here.
    cp = CI.cp_by_ref(cp_ref)
    must(*call("POST", f"/counterparty/api/initiation/intake/{cp['id']}/adopt", {"reason": "e2e: intake pack reviewed"},
               actor=RM), "adopt")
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


def ask(ref, tok, body=None, headers=None):
    st, b = call("POST", f"/decision/api/channel-decisions/{q(ref)}", body, token=tok, headers=headers)
    if st == 200 and isinstance(b, dict):
        LAT.append(b.get("latencyMs"))
        check(f"{ref}: the answer states latencyMs / budgetMs / withinBudget consistently",
              isinstance(b.get("latencyMs"), int) and isinstance(b.get("budgetMs"), int)
              and b.get("withinBudget") == (b["latencyMs"] <= b["budgetMs"]), b)
    return st, b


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


def main():
    H.seed_actor(AUTHOR, "W3 lane a policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(POLICY_SIGNER, "W3 lane a policy signer", ["POLICY_APPROVER"])
    H.invalidate_rbac()
    seeded = {k: (CI.active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") for k in ("ONLINE", "PARTNER")}
    route_rec = CI.active("NOTIFICATION_ROUTE", "LIFECYCLE_DECLINED")
    st, orig_pack = call("GET", f"/config/api/rulepacks/active?jurisdiction={JUR}&type=AUTO_DECISION_POLICY", actor=RM)
    suspended = []
    try:
        tok_on = CI.client(CI.ONLINE_ID)
        tok_pa = CI.client(CI.PARTNER_ID)
        CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", channel_policy([CI.ONLINE_P], False))
        CI.put_master("CHANNEL_INTAKE_POLICY", "PARTNER", channel_policy([CI.PARTNER_P], True))
        activate(auto_policy(), "DECLINE_ONLY")
        sections(tok_on, tok_pa, route_rec, suspended)
    finally:
        print("== 99. restore ==")
        for key in suspended:
            st, rq = call("POST", "/decision/api/auto-decision/control/resume-requests",
                          {"recordKey": key, "reason": "W3 lane a e2e cleanup"}, actor="cro")
            if st == 200 and isinstance(rq, dict) and rq.get("id"):
                call("POST", f"/decision/api/auto-decision/control/resume-requests/{rq['id']}/approve",
                     {"comment": "W3 lane a e2e cleanup"}, actor="credit.head")
        try:
            off = activate(auto_policy("OFF"), "restore OFF")
            check("the jurisdiction's AUTO_DECISION_POLICY is OFF again", (off.get("payload") or {}).get("mode") == "OFF")
        except SystemExit:
            pass
        for k, p in seeded.items():
            if p is not None:
                try:
                    CI.put_master("CHANNEL_INTAKE_POLICY", k, p, "e2e: restore")
                except SystemExit:
                    pass
        if route_rec and route_rec.get("payload") != (CI.active("NOTIFICATION_ROUTE", "LIFECYCLE_DECLINED") or {}).get("payload"):
            try:
                CI.put_master("NOTIFICATION_ROUTE", "LIFECYCLE_DECLINED", route_rec["payload"], "e2e: restore")
            except SystemExit:
                pass
        for cid in (CI.ONLINE_ID, CI.PARTNER_ID):
            CI.revoke(cid)


def sections(tok_on, tok_pa, route_rec, suspended):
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
    st, a = ask(ref_nr, tok_on)
    check("not ready, documents missing: the channel sees INFORMATION_REQUIRED with documentsRequired",
          st == 200 and a["status"] == "INFORMATION_REQUIRED" and a["documentsRequired"] == ["FINANCIAL_STATEMENT"], a)
    check("the answer names no readiness item, refer reason or outcome", not channel_safe(a), channel_safe(a))
    rec = record(ref_nr)
    missing = rec["requests"][-1]["missingItems"]
    check("/record names every missing item",
          set(missing) == {"COUNTERPARTY_APPROVED", "RM_OF_RECORD", "DOCUMENTS_COMPLETE", "SPREAD_CONFIRMED",
                           "RATING_PRESENT", "RATING_CONFIRMED", "PRICING_ACCEPTED"}
          and rec["requests"][-1]["internalOutcome"] == "REFER", missing)
    check("nothing was routed (no credit decision, no automated evaluation)",
          history(ref_nr) == [] and auto_rows(ref_nr)["evaluations"] == [])
    ref_np, cp_np = intake(tok_on, SCHEME_D)
    make_ready(ref_np, cp_np, accept_price=False)
    st, a = ask(ref_np, tok_on)
    check("ready but for the accepted price: IN_REVIEW, nothing routed",
          st == 200 and a["status"] == "IN_REVIEW" and history(ref_np) == []
          and record(ref_np)["requests"][-1]["missingItems"] == ["PRICING_ACCEPTED"], a)

    print("== 3. bank reads ==")
    st, rd = call("GET", f"/decision/api/channel-decisions/{q(ref_np)}/readiness", actor=REVIEWER)
    check("/readiness is 200 for a person holding channel-intake-review, each item quoting its source",
          st == 200 and rd["met"] is False and len(rd["items"]) == 9 and all(i.get("source") for i in rd["items"]), rd)
    for path in ("readiness", "record"):
        st, b = call("GET", f"/decision/api/channel-decisions/{q(ref_np)}/{path}", token=tok_on)
        check(f"/{path} with the channel token is refused at the gateway (403)", st == 403, f"{st} {msg(b)}")
        st, b = call("GET", f"/decision/api/channel-decisions/{q(ref_np)}/{path}", actor="system.batch")
        check(f"/{path} with a SERVICE X-Actor is 403 at the service", st == 403, f"{st} {msg(b)}")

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
    check("the channel token on /route is 403 SCOPE_REFUSED", st == 403 and "SCOPE" in json.dumps(b).upper(), f"{st} {b}")
    st, b = call("POST", f"/decision/api/decisions/{q(ref_np)}/decide", {"outcome": "APPROVE"}, token=tok_on)
    check("the channel token on /decide is 403 SCOPE_REFUSED", st == 403 and "SCOPE" in json.dumps(b).upper(), f"{st} {b}")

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
    check("the answer names no outcome code, readiness item or authority", not channel_safe(a), channel_safe(a))
    ev = auto_rows(ref_d)["evaluations"]
    st, rp = call("GET", f"/decision/api/auto-decisions/{ev[0]['id']}/replay", actor=REVIEWER)
    check("the decision and its pins match the replay", st == 200 and rp.get("reproduced") is True
          and ev[0].get("decisionId") == hist[0]["id"], f"{st} {rp}")
    check("rating, pricing and spread are byte-identical", figures(ref_d) == figs)
    st, b = call("POST", f"/decision/api/decisions/{q(ref_d)}/auto/release-notice",
                 {"reason": "Reviewed the automated decline; the customer text is accurate."}, actor=REVIEWER)
    check("a named person releases the applicant notice", st == 200, f"{st} {msg(b)}")
    v = wait(lambda: (lambda r: r if r[1].get("status") == "DECLINED" else None)(
        call("GET", f"/decision/api/channel-decisions/{q(ref_d)}", token=tok_on)))
    view = v[1] if v else {}
    check("after the release the channel sees DECLINED with the DECLINE_REASON customerText",
          view.get("status") == "DECLINED" and (view.get("facts") or {}).get("customerReasonText") == customer_text,
          view)
    check("its facts are APPLICANT_VARS only", set((view.get("facts") or {})) <= {
        "reference", "subjectRef", "counterpartyRef", "customerReasonText", "amount", "currency", "facilityRef",
        "settlementText"}, view.get("facts"))
    st, a2 = ask(ref_d, tok_on)
    r2 = record(ref_d)["requests"][-1]
    check("a repeat request gets the decision of record back (replayed) and routes nothing",
          st == 200 and a2.get("replayed") is True and r2["decisionId"] == hist[0]["id"] and len(history(ref_d)) == 1,
          f"{a2} {r2}")

    print("== 6. holdApplicantWhenAutomated false: DECLINED at once ==")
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
    else:
        check("NOTIFICATION_ROUTE/LIFECYCLE_DECLINED is seeded", False)

    print("== 7. ready, no rule fires: REFER, the RM routes as a person ==")
    ref_r = ready_deal(tok_on, SCHEME_R)
    st, a = ask(ref_r, tok_on)
    rec = record(ref_r)["requests"][-1]
    check("REFER: the channel sees IN_REVIEW", st == 200 and a["status"] == "IN_REVIEW"
          and rec["internalOutcome"] == "REFER" and rec["referReasons"], f"{a} {rec}")
    check("nothing written to credit decisions", history(ref_r) == [])
    st, q_items = call("GET", f"/decision/api/decisions/pending", actor=REVIEWER)
    check("no approval-queue item for it", st != 200 or not any(
        i.get("applicationReference") == ref_r for i in (q_items if isinstance(q_items, list) else [])))
    st, wf = call("GET", f"/workflow/api/workflow/instances/{q(ref_r)}", actor=RM)
    check("the workflow did not move past intake", st != 200 or "APPROVAL" not in str((wf or {}).get("currentStageKey")),
          (wf or {}).get("currentStageKey") if isinstance(wf, dict) else wf)
    refer_rows = len(auto_rows(ref_r)["evaluations"])
    st, prev = call("GET", f"/decision/api/decisions/{q(ref_r)}/exposure-norms", actor=RM)
    routed = must(*call("POST", f"/decision/api/decisions/{q(ref_r)}/route", actor=RM), "the RM routes")
    check("the RM of record routes as today: routedBy the RM, requiredAuthority = the exposure-norms preview",
          routed.get("routedBy") == RM and routed.get("status") == "PENDING_APPROVAL"
          and routed.get("requiredAuthority") == prev.get("requiredAuthority"), f"{routed} {prev}")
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
    st, a = ask(ref_s, tok_on)
    check("SHADOW: the channel call routes nothing and records no shadow row",
          st == 200 and a["status"] == "IN_REVIEW" and history(ref_s) == [] and auto_rows(ref_s)["shadows"] == [], a)
    must(*call("POST", f"/decision/api/decisions/{q(ref_s)}/route", actor=RM), "the RM routes under SHADOW")
    check("…and the RM's route records one", len(wait(lambda: auto_rows(ref_s)["shadows"]) or []) == 1)
    activate(auto_policy(), "DECLINE_ONLY again")

    print("== 9. the kill switch ==")
    sw = must(*call("POST", "/decision/api/auto-decision/control/suspend",
                    {"scope": "ALL", "reason": "W3 lane a e2e: channel kill-switch probe"}, actor="cro"), "suspend ALL")
    suspended.append(sw["recordKey"])
    ref_k = ready_deal(tok_on, SCHEME_D)
    st, a = ask(ref_k, tok_on)
    rec = record(ref_k)["requests"][-1]
    check("suspended: /record shows REFER with SUSPENDED:, the channel sees IN_REVIEW",
          st == 200 and a["status"] == "IN_REVIEW" and rec["internalOutcome"] == "REFER"
          and any("SUSPENDED:" in r for r in rec["referReasons"]) and history(ref_k) == [], f"{a} {rec}")
    st, rq = call("POST", "/decision/api/auto-decision/control/resume-requests",
                  {"recordKey": sw["recordKey"], "reason": "W3 lane a e2e: probe finished"}, actor="cro")
    if st == 200:
        st, b = call("POST", f"/decision/api/auto-decision/control/resume-requests/{rq['id']}/approve",
                     {"comment": "W3 lane a e2e"}, actor="credit.head")
        if st == 200:
            suspended.remove(sw["recordKey"])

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

    print("== 12. AUTO_APPROVE (lane b's harness) ==")
    try:
        import _auto_decision_harness as ADH  # noqa: F401
        print("  SKIP  AUTO_APPROVE: lane b's harness is present but this section is not wired to it yet (integrator)")
    except Exception as e:  # noqa: BLE001
        print(f"  SKIP  AUTO_APPROVE: lane b's _auto_decision_harness is not on this branch ({type(e).__name__})")


if __name__ == "__main__":
    # Review fix a-testhonesty-1: any abort (this suite's must, CI's must on a policy / client step, the client
    # registration's sys.exit, the harnesses' Abort / PolicyRefused) is a FAIL and a non-zero exit, and CI's checks and
    # musts count in this suite's totals.
    CI.finish(main, sys.modules[__name__], CI, H)
