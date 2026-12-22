#!/usr/bin/env python3
"""
BDB H.7 review fixes (W3 lane a, the channel decision) — the safeguards of a channel's instant decision. Needs the shared
stack (gateway :8080, PERMISSIVE, run-all.sh). Reuses e2e_channel_instant_decision's fixtures by import: run-unique API
clients and policies, the dual-signed AUTO_DECISION_POLICY with one scheme whose decline rule fires on every rated deal
(SCHEME_D) and one whose rule never fires (SCHEME_R), and deals made ready as a person would. At exit the pack is OFF
again, the ONLINE policy is restored, the kill switch is lifted and the client is revoked.

Asserts:
  * a-channelsecurity-2 (an outside client's repeats never queue on the bank-wide credit-route lock):
    - a burst of parallel requests on a ready deal the lane REFERs: exactly ONE request ran the automated lane (its
      /record row carries a facts key); every other is a REPEAT_OF_REQUEST naming it, or BUSY; every answer is
      IN_REVIEW and nothing is routed;
    - a repeat on the same facts does not run the lane: with the kill switch suspended in between, it writes no
      SUSPENDED evaluation row and names the evaluated request;
    - a moved fact (the in-force pack) runs it again; and the RM of record then routes the deal as a person, as today;
  * a-correctness-8 (a REFER cites only an evaluation the request made): with the pack switched to OFF, and then to
    SHADOW, the REFER states AUTOMATED_LANE_NOT_DECIDING naming the mode, cites no evaluation (autoDecisionId null) and
    never SAME_EVALUATION_AS_RECORDED; back in DECLINE_ONLY the fresh evaluation is cited;
  * a-correctness-5 (an overlapping request is answered replayed): staggered parallel requests on a deal the lane
    declines give ONE decision and ONE AUTO_DECLINE row; every other row is REPLAYED on that decision (or BUSY), none is
    a REFER naming NO_DECISION_OF_RECORD, and every answer gives the channel the same status;
  * a-governance-5 (an internal notice never names a service principal): that automated decline's internal
    LIFECYCLE_DECLINED notice names no apiclient.* principal, as recorded or as delivered, and names the RM of record.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
import e2e_channel_instant_decision as ID  # noqa: E402

CI = ID.CI
q, msg = CI.q, CI.msg
RM, REVIEWER = ID.RM, ID.REVIEWER
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:700]}")


def call(method, path, body=None, actor=None, token=None, headers=None):
    return CI.call(method, path, body, actor=actor, token=token, headers=headers)


def ask(ref, tok, headers=None):
    return call("POST", f"/decision/api/channel-decisions/{q(ref)}", None, token=tok, headers=headers)


def burst(ref, tok, n, stagger=0.0, fast=0):
    """n parallel requests (the first `fast` with a 1 ms gate budget), started `stagger` seconds apart."""
    out, lock = [], threading.Lock()

    def one(h):
        r = ask(ref, tok, headers=h)
        with lock:
            out.append(r)

    ts = [threading.Thread(target=one, args=({"X-Helix-Test-Budget-Ms": "1"} if i < fast else None,))
          for i in range(n)]
    for t in ts:
        t.start()
        if stagger:
            time.sleep(stagger)
    for t in ts:
        t.join()
    return out


def requests(ref):
    return ID.record(ref)["requests"]


def evaluations(ref):
    return ID.auto_rows(ref)["evaluations"]


def repeat_of(row, request_id):
    return row.get("internalOutcome") == "REFER" and any(
        str(x).startswith(f"REPEAT_OF_REQUEST: {request_id} ") for x in (row.get("referReasons") or []))


def busy_ok(row):
    return (row.get("internalOutcome") == "BUSY" and row.get("channelStatus") == "IN_REVIEW"
            and row.get("replayed") is False and row.get("decisionId") is None
            and row.get("autoDecisionId") is None and row.get("factsKey") is None)


def main():
    H.seed_actor(ID.AUTHOR, "W3 lane a policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(ID.POLICY_SIGNER, "W3 lane a policy signer", ["POLICY_APPROVER"])
    H.invalidate_rbac()
    seeded = (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload")
    suspended = []
    try:
        tok = CI.client(CI.ONLINE_ID)
        # The policy lists the two schemes the deals are delivered under (review fix a-channelsecurity-5: a channel
        # sets only a scheme its policy lists; without them every intake here is 400 after the a1 merge).
        CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", ID.channel_policy([CI.ONLINE_P], True))
        ID.activate(ID.auto_policy(), "DECLINE_ONLY")
        sections(tok, suspended)
    finally:
        print("== 99. restore ==")
        for key in list(suspended):
            resume(key, suspended)
        try:
            off = ID.activate(ID.auto_policy("OFF"), "restore OFF")
            check("the jurisdiction's AUTO_DECISION_POLICY is OFF again", (off.get("payload") or {}).get("mode") == "OFF")
        except SystemExit:
            pass
        if seeded is not None:
            try:
                CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", seeded, "e2e: restore")
            except SystemExit:
                pass
        CI.revoke(CI.ONLINE_ID)


def resume(key, suspended):
    st, rq = call("POST", "/decision/api/auto-decision/control/resume-requests",
                  {"recordKey": key, "reason": "W3 lane a safeguards e2e: probe finished"}, actor="cro")
    if st == 200 and isinstance(rq, dict) and rq.get("id"):
        st, b = call("POST", f"/decision/api/auto-decision/control/resume-requests/{rq['id']}/approve",
                     {"comment": "W3 lane a safeguards e2e"}, actor="credit.head")
        if st == 200 and key in suspended:
            suspended.remove(key)
    check("the kill switch is lifted again", key not in suspended, f"{st} {msg(rq)}")


def sections(tok, suspended):
    print("== 1. a burst on a ready REFER deal: one evaluation, the rest repeat it (a-channelsecurity-2) ==")
    ref_r = ID.ready_deal(tok, ID.SCHEME_R)
    out = burst(ref_r, tok, 8, fast=4)
    oks = [b for s, b in out if s == 200 and isinstance(b, dict)]
    check("every request is answered 200 IN_REVIEW, none replayed",
          len(oks) == 8 and all(b.get("status") == "IN_REVIEW" and b.get("replayed") is False for b in oks),
          [(s, (b or {}).get("status") if isinstance(b, dict) else b) for s, b in out])
    check("no answer names a readiness item, refer reason, outcome or lock",
          all(not ID.channel_safe(b) and "busy" not in json.dumps(b).lower() for b in oks),
          [ID.channel_safe(b) for b in oks])
    reqs = requests(ref_r)
    evaluated = [r for r in reqs if r.get("factsKey")]
    check("exactly ONE request ran the automated lane (its /record row carries a facts key)",
          len(evaluated) == 1 and evaluated[0].get("internalOutcome") == "REFER" and evaluated[0].get("referReasons"),
          [(r.get("internalOutcome"), r.get("factsKey"), r.get("referReasons")) for r in reqs])
    ev = evaluated[0] if evaluated else {}
    others = [r for r in reqs if r.get("id") != ev.get("id")]
    check("every other request is a REPEAT_OF_REQUEST naming it (no evaluation cited) or BUSY",
          len(others) == 7 and all((repeat_of(r, ev.get("requestId")) and r.get("autoDecisionId") is None
                                    and r.get("factsKey") is None) or busy_ok(r) for r in others),
          [(r.get("internalOutcome"), r.get("autoDecisionId"), r.get("referReasons")) for r in others])
    print(f"  INFO  burst: {sum(1 for r in others if r.get('internalOutcome') == 'BUSY')} BUSY,"
          f" {sum(1 for r in others if repeat_of(r, ev.get('requestId')))} repeats")
    evs = evaluations(ref_r)
    check("nothing routed: no credit decision, ONE automated evaluation row, cited by the evaluated request",
          ID.history(ref_r) == [] and len(evs) == 1 and evs[0].get("outcome") == "REFER"
          and ev.get("autoDecisionId") == evs[0].get("id"), f"{ID.history(ref_r)} {evs} {ev}")

    print("== 2. a repeat on the same facts does not run the lane ==")
    sw = ID.must(*call("POST", "/decision/api/auto-decision/control/suspend",
                       {"scope": "ALL", "reason": "W3 lane a safeguards e2e: repeat probe"}, actor="cro"), "suspend ALL")
    suspended.append(sw["recordKey"])
    st, a = ask(ref_r, tok)
    last = requests(ref_r)[-1]
    check("answered IN_REVIEW", st == 200 and a.get("status") == "IN_REVIEW", f"{st} {a}")
    check("…as a REPEAT_OF_REQUEST of the evaluated request, citing no evaluation and carrying no facts key",
          repeat_of(last, ev.get("requestId")) and last.get("autoDecisionId") is None and last.get("factsKey") is None,
          last)
    evs2 = evaluations(ref_r)
    check("the lane did not run: no SUSPENDED evaluation row although the kill switch is on",
          len(evs2) == 1 and not any("SUSPENDED" in json.dumps(e.get("referReasons")) for e in evs2), evs2)
    resume(sw["recordKey"], suspended)

    print("== 3. a moved fact runs the lane again; OFF and SHADOW are stated (a-correctness-8) ==")
    for mode in ("OFF", "SHADOW"):
        ID.activate(ID.auto_policy(mode), mode)
        n_ev = len(evaluations(ref_r))
        n_sh = len(ID.auto_rows(ref_r)["shadows"])
        st, a = ask(ref_r, tok)
        last = requests(ref_r)[-1]
        reasons = last.get("referReasons") or []
        check(f"{mode}: the in-force pack moved the facts, so this request was evaluated (a new facts key, no repeat)",
              st == 200 and a.get("status") == "IN_REVIEW" and last.get("factsKey")
              and last.get("factsKey") != ev.get("factsKey") and not repeat_of(last, ev.get("requestId")),
              f"{st} {a} {last}")
        check(f"{mode}: the REFER states AUTOMATED_LANE_NOT_DECIDING naming the mode and cites no evaluation",
              last.get("internalOutcome") == "REFER" and last.get("autoDecisionId") is None
              and any(str(x).startswith("AUTOMATED_LANE_NOT_DECIDING") and f" is {mode}" in str(x) for x in reasons)
              and not any("SAME_EVALUATION_AS_RECORDED" in str(x) for x in reasons), last)
        check(f"{mode}: the lane wrote nothing (no evaluation, no shadow row), nothing routed",
              len(evaluations(ref_r)) == n_ev and len(ID.auto_rows(ref_r)["shadows"]) == n_sh
              and ID.history(ref_r) == [], ID.auto_rows(ref_r))
    on = ID.activate(ID.auto_policy(), "DECLINE_ONLY again")
    st, a = ask(ref_r, tok)
    last = requests(ref_r)[-1]
    evs3 = evaluations(ref_r)
    check("back in DECLINE_ONLY: a fresh evaluation under the new version, and it is the one cited",
          st == 200 and last.get("internalOutcome") == "REFER" and last.get("factsKey") and len(evs3) == 2
          and evs3[0].get("packVersion") == on.get("version") and last.get("autoDecisionId") == evs3[0].get("id")
          and not any("SAME_EVALUATION_AS_RECORDED" in str(x) for x in (last.get("referReasons") or [])),
          f"{last} {evs3[:1]} v{on.get('version')}")

    print("== 4. a person's route is unchanged ==")
    routed = ID.must(*call("POST", f"/decision/api/decisions/{q(ref_r)}/route", actor=RM), "the RM routes")
    check("the RM of record routes the deal as a person, right after the channel's repeats",
          routed.get("routedBy") == RM and routed.get("status") == "PENDING_APPROVAL", routed)
    st, a = ask(ref_r, tok)
    check("asked again: replayed on the person's decision, IN_REVIEW",
          st == 200 and a.get("replayed") is True and a.get("status") == "IN_REVIEW"
          and requests(ref_r)[-1].get("decisionId") == routed.get("id"), f"{st} {a}")

    print("== 5. staggered requests on a declining deal: one decision, the rest replayed (a-correctness-5) ==")
    ref_d = ID.ready_deal(tok, ID.SCHEME_D)
    figs = ID.figures(ref_d)
    out = burst(ref_d, tok, 8, stagger=0.08)
    hist = ID.history(ref_d)
    reqs = requests(ref_d)
    decl = [r for r in reqs if r.get("internalOutcome") == "AUTO_DECLINE"]
    check("ONE decision (DECIDED / DECLINE, AUTOMATED) and ONE AUTO_DECLINE row naming it",
          len(hist) == 1 and hist[0].get("decisionMode") == "AUTOMATED" and len(decl) == 1
          and decl[0].get("decisionId") == hist[0].get("id"), f"{hist} {[r.get('internalOutcome') for r in reqs]}")
    rest = [r for r in reqs if r not in decl]
    check("every other row is REPLAYED on that decision (or BUSY); none is a REFER",
          len(rest) == 7 and all((r.get("internalOutcome") == "REPLAYED" and r.get("replayed") is True
                                  and hist and r.get("decisionId") == hist[0].get("id")) or busy_ok(r) for r in rest),
          [(r.get("internalOutcome"), r.get("decisionId"), r.get("missingItems")) for r in rest])
    check("no row names NO_DECISION_OF_RECORD as missing",
          not any("NO_DECISION_OF_RECORD" in (r.get("missingItems") or []) for r in reqs),
          [r.get("missingItems") for r in reqs])
    statuses = {b.get("status") for s, b in out if s == 200 and isinstance(b, dict)}
    check("every answer gives the channel the same status (IN_REVIEW while the notice is held)",
          len([1 for s, _ in out if s == 200]) == 8 and statuses == {"IN_REVIEW"}, statuses)
    check("rating, pricing and spread are byte-identical", ID.figures(ref_d) == figs)

    print("== 6. the internal decided notice names no service principal (a-governance-5) ==")
    rows = []
    for _ in range(60):
        st, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref_d)}", actor=REVIEWER)
        rows = [r for r in (rows if st == 200 and isinstance(rows, list) else [])
                if r.get("eventType") == "LIFECYCLE_DECLINED"]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            break
        time.sleep(0.5)
    check("one LIFECYCLE_DECLINED notice row, ENQUEUED", len(rows) == 1 and rows[0].get("status") == "ENQUEUED", rows)
    recorded = (rows[0].get("recipients") or []) if rows else []
    check("as recorded it names no apiclient.* principal (the channel's client is the decision's routedBy)",
          not any(str(p).lower().startswith("apiclient.") for p in recorded) and hist
          and hist[0].get("routedBy") == CI.ONLINE_P, f"{recorded} routedBy={hist[0].get('routedBy') if hist else None}")
    st, sent = call("GET", f"/decision/api/notifications?subjectRef={q(ref_d)}&eventType=LIFECYCLE_DECLINED",
                    actor=REVIEWER)
    internal = [n for n in (sent if st == 200 and isinstance(sent, list) else [])
                if "APPLICANT" not in (n.get("recipientRoles") or [])]
    people = (internal[0].get("recipients") or []) if internal else []
    check("as delivered it names the RM of record and no apiclient.* principal",
          internal and RM in people and not any(str(p).lower().startswith("apiclient.") for p in people),
          f"{[(n.get('recipientRoles'), n.get('recipients')) for n in internal]}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        pass
    passed, failed = PASS + ID.PASS + CI.PASS, FAIL + ID.FAIL + CI.FAIL
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
