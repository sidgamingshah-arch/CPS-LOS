#!/usr/bin/env python3
"""
BDB H.7 review fixes (W3 lane a, the channel decision) — the safeguards of a channel's instant decision. Needs the shared
stack (gateway :8080, PERMISSIVE, run-all.sh). Reuses e2e_channel_instant_decision's fixtures by import: run-unique API
clients and policies, the dual-signed AUTO_DECISION_POLICY with one scheme whose decline rule fires on every rated deal
(SCHEME_D) and one whose rule never fires (SCHEME_R), and deals made ready as a person would. At exit the pack is OFF
again, the ONLINE policy is restored (checked against its snapshot), every kill switch it pulled is lifted (checked: a
pending resumption is approved, never filed twice) and the client is revoked. Any abort is a FAIL and a non-zero exit.

Asserts:
  * a-channelsecurity-2 (an outside client's repeats never queue on the bank-wide credit-route lock):
    - a burst of parallel requests on a ready deal the lane REFERs: exactly ONE request ran the automated lane (its
      /record row carries a facts key); every other is a REPEAT_OF_REQUEST naming it, or BUSY; every answer is
      IN_REVIEW and nothing is routed;
    - a repeat on the same facts does not run the lane: with the kill switch suspended in between, it writes no
      SUSPENDED evaluation row and names the evaluated request;
    - a moved fact (the in-force pack) runs it again; and the RM of record then routes the deal as a person, as today;
    - a-r2-4: a request on the policy's budget that does not get its deal's gate is answered BUSY within that budget
      (the wait is bounded by helix.decision.channel.gate-wait-ms, never the whole budget) — DRIVEN (review fix a-r3-3):
      a first request holds the gate (test-only X-Helix-Test-Gate-Hold-Ms) while a second arrives, which is BUSY within
      budget and answered before the holder; at least one such BUSY is measured, never a pass over none;
  * a-correctness-8 (a REFER cites only an evaluation the request made): with the pack switched to OFF, and then to
    SHADOW, the REFER states AUTOMATED_LANE_NOT_DECIDING naming the mode, cites no evaluation (autoDecisionId null) and
    never SAME_EVALUATION_AS_RECORDED; back in DECLINE_ONLY the fresh evaluation is cited;
  * a-r2-5 (a REFER cites exactly the evaluation the lane used): facts A, then A under the kill switch (a new
    SUSPENDED row, cited), then A with the switch lifted — the lane's dedupe matches the FIRST row, and that row is cited
    SAME_EVALUATION_AS_RECORDED with its own reasons, never the newer SUSPENDED one (each step past the repeat window);
  * a-correctness-5 (an overlapping request is answered replayed): requests held (test-only X-Helix-Test-Hold-Ms) after
    their first decision-of-record read, while another request declines the deal, are REPLAYED on that decision when
    they read readiness — deterministically in the window, never a REFER naming NO_DECISION_OF_RECORD; with a staggered
    burst beside them: ONE decision and ONE AUTO_DECLINE row, every other row REPLAYED on it (or BUSY), at least the
    held ones REPLAYED, and every answer gives the channel the same status;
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
    reqs = ID.record(ref).get("requests")
    if not isinstance(reqs, list):
        ID.must(None, reqs, f"the /record of {ref} has no requests list")
    return reqs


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
        # Review fix a-r3-7: every restore step runs through CI.restore_step, robust to ANY exception (a transport error
        # is a FAIL there, must()'s SystemExit has counted its own), so the later restores, their checks and the client
        # revocation always run and the exit stays non-zero.
        step = CI.restore_step
        # Review fix a-testhonesty-8: a resumption left PENDING by a failed approve is approved, never filed a second
        # time (409), and the control state is read back.
        step("the kill switches this suite pulled are lifted",
             lambda: ID.lift_switches(suspended, "W3 lane a safeguards e2e cleanup"))

        def off_again():
            off = ID.activate(ID.auto_policy("OFF"), "restore OFF")
            check("the jurisdiction's AUTO_DECISION_POLICY is OFF again", (off.get("payload") or {}).get("mode") == "OFF"
                  and off.get("active") is True, off)

        step("the jurisdiction's AUTO_DECISION_POLICY is OFF again", off_again)

        def policy_back():
            if seeded is not None and (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload") != seeded:
                step("the shipped CHANNEL_INTAKE_POLICY ONLINE is restored",
                     lambda: CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", seeded, "e2e: restore"))
            check("the shipped CHANNEL_INTAKE_POLICY ONLINE is back (its payload equals the snapshot)",
                  (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload") == seeded,
                  (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload"))

        step("the shipped CHANNEL_INTAKE_POLICY ONLINE is back", policy_back)
        step(f"the API client {CI.ONLINE_ID} is revoked", lambda: CI.revoke(CI.ONLINE_ID))


def resume(key, suspended):
    """Lift one switch the suite pulled (ID.lift_switches: approve the pending resumption, or file one when none is
    pending; then check the control state no longer lists it)."""
    keys = [k for k in suspended if k == key]
    if ID.lift_switches(keys, "W3 lane a safeguards e2e: probe finished") and key in suspended:
        suspended.remove(key)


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
    full = [r for r in others if r.get("internalOutcome") == "BUSY" and (r.get("budgetMs") or 0) >= 1000]
    evs = evaluations(ref_r)
    check("nothing routed: no credit decision, ONE automated evaluation row, cited by the evaluated request",
          ID.history(ref_r) == [] and len(evs) == 1 and evs[0].get("outcome") == "REFER"
          and ev.get("autoDecisionId") == evs[0].get("id"), f"{ID.history(ref_r)} {evs} {ev}")

    print("== 1b. a request on the policy's budget that does not get the gate is answered within it (a-r2-4) ==")
    # Review fix a-r3-3: the burst above yields a full-budget BUSY only when the lane outlasts the gate wait, so it can
    # measure nothing. Here one is DRIVEN: request A (the policy's budget) is held right after it got the gate
    # (test-only X-Helix-Test-Gate-Hold-Ms, honoured on the run-all.sh stack) while request B (the policy's budget, no
    # test header) arrives. B must be BUSY within its budget and answered before A — the gate wait is bounded by
    # gate-wait-ms (250 shipped), never the whole budget; before a-r2-4 B waited the full budget and was over it. A row
    # is saved when its request is answered, so B's row id below A's says B was answered first.
    ref_g = ID.ready_deal(tok, ID.SCHEME_R)
    gate_hold_ms = 8000
    got = {}

    def holder():
        got["A"] = ask(ref_g, tok, headers={"X-Helix-Test-Gate-Hold-Ms": str(gate_hold_ms)})

    th = threading.Thread(target=holder)
    th.start()
    time.sleep(3.0)   # A is past its pre-gate reads and inside the gate, held
    got["B"] = ask(ref_g, tok)
    th.join()
    (st_a, a_b), (st_b, b_b) = got.get("A", (None, None)), got["B"]
    rows_g = requests(ref_g)
    row = {r.get("requestId"): r for r in rows_g}
    ra = row.get((a_b or {}).get("requestId") if isinstance(a_b, dict) else None) or {}
    rb = row.get((b_b or {}).get("requestId") if isinstance(b_b, dict) else None) or {}
    check("the gate holder A ran the lane (a REFER with a facts key) and B did not wait for it",
          st_a == 200 and ra.get("internalOutcome") == "REFER" and ra.get("factsKey")
          and isinstance(ra.get("latencyMs"), int) and ra["latencyMs"] >= gate_hold_ms
          and isinstance(rb.get("id"), int) and isinstance(ra.get("id"), int) and rb["id"] < ra["id"],
          f"{st_a} {a_b} | A {ra} | B {rb}")
    check("B, on the policy's budget, is answered IN_REVIEW and recorded BUSY",
          st_b == 200 and isinstance(b_b, dict) and b_b.get("status") == "IN_REVIEW" and busy_ok(rb)
          and (rb.get("budgetMs") or 0) >= 1000, f"{st_b} {b_b} | {rb}")
    if busy_ok(rb):
        full.append(rb)
    # Review fix a-r2-4: a request that does not get the gate waits at most gate-wait-ms (250 shipped), never the whole
    # budget (5000 here). Review fix a-r3-3: at least one full-budget BUSY is measured, never a pass over nothing.
    check("every BUSY request on the policy's budget was answered within it (the gate wait is bounded, not the budget);"
          " at least one was measured",
          len(full) >= 1 and all(isinstance(r.get("latencyMs"), int) and r["latencyMs"] < r["budgetMs"]
                                 and r.get("withinBudget") is True for r in full),
          [(r.get("latencyMs"), r.get("budgetMs")) for r in full])
    print(f"  INFO  {len(full)} BUSY request(s) on the full budget measured (the burst's and B)")
    check("nothing routed on the gate probe's deal: ONE automated evaluation row (A's), no credit decision",
          ID.history(ref_g) == [] and len(evaluations(ref_g)) == 1, f"{ID.history(ref_g)} {evaluations(ref_g)}")

    print("== 2. a repeat on the same facts does not run the lane ==")
    sw = ID.must(*call("POST", "/decision/api/auto-decision/control/suspend",
                       {"scope": "ALL", "reason": "W3 lane a safeguards e2e: repeat probe"}, actor="cro"), "suspend ALL")
    suspended.append(sw["recordKey"])
    st, a = ask(ref_r, tok)
    last = rep_row = requests(ref_r)[-1]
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

    print("== 3b. a REFER cites exactly the evaluation the lane used (a-r2-5) ==")
    # Facts A (the evaluation just cited), then A under the kill switch (a NEW, SUSPENDED evaluation), then A with the
    # switch lifted: the lane's append-only dedupe matches the FIRST row and writes nothing. Before the fix the channel
    # cited its newest row — the SUSPENDED one, with its reasons — as SAME_EVALUATION_AS_RECORDED. Each request is past
    # the repeat window of the one before (the same facts key would otherwise be answered as a repeat, the lane not run).
    first, k_a = evs3[0] if evs3 else {}, last.get("factsKey")
    window = 60
    for x in rep_row.get("referReasons") or []:
        if str(x).startswith("REPEAT_OF_REQUEST:") and "(window " in str(x):
            window = int(str(x).split("(window ")[1].split(" ")[0])
    sw = ID.must(*call("POST", "/decision/api/auto-decision/control/suspend",
                       {"scope": "ALL", "reason": "W3 lane a safeguards e2e: evaluation citation probe"}, actor="cro"),
                 "suspend ALL")
    suspended.append(sw["recordKey"])
    print(f"  INFO  waiting {window + 2} s: past the repeat window")
    time.sleep(window + 2)
    st, a = ask(ref_r, tok)
    r2 = requests(ref_r)[-1]
    evs4 = evaluations(ref_r)
    check("under the kill switch, past the window: the lane ran on the same facts and wrote a NEW, SUSPENDED evaluation,"
          " and that is the one cited",
          st == 200 and a.get("status") == "IN_REVIEW" and r2.get("internalOutcome") == "REFER"
          and r2.get("factsKey") == k_a and len(evs4) == len(evs3) + 1
          and any("SUSPENDED" in str(x) for x in (evs4[0].get("referReasons") or []))
          and r2.get("autoDecisionId") == evs4[0].get("id") != first.get("id"), f"{st} {a} {r2} {evs4[:1]}")
    resume(sw["recordKey"], suspended)
    print(f"  INFO  waiting {window + 2} s: past the repeat window again")
    time.sleep(window + 2)
    st, a = ask(ref_r, tok)
    r3 = requests(ref_r)[-1]
    reasons3 = r3.get("referReasons") or []
    check("the switch lifted, the same facts again: the lane wrote nothing (its dedupe matched the first evaluation)",
          st == 200 and r3.get("internalOutcome") == "REFER" and r3.get("factsKey") == k_a
          and len(evaluations(ref_r)) == len(evs4), f"{st} {r3} {len(evaluations(ref_r))} vs {len(evs4)}")
    check("…and it is THAT first evaluation the REFER cites, SAME_EVALUATION_AS_RECORDED with its own reasons — not the"
          " newer SUSPENDED one",
          r3.get("autoDecisionId") == first.get("id")
          and f"SAME_EVALUATION_AS_RECORDED: automated evaluation #{first.get('id')}" in reasons3
          and not any("SUSPENDED" in str(x) for x in reasons3), f"{r3} first #{first.get('id')}")
    check("…nothing routed", ID.history(ref_r) == [])

    print("== 4. a person's route is unchanged ==")
    routed = ID.must(*call("POST", f"/decision/api/decisions/{q(ref_r)}/route", actor=RM), "the RM routes")
    check("the RM of record routes the deal as a person, right after the channel's repeats",
          routed.get("routedBy") == RM and routed.get("status") == "PENDING_APPROVAL", routed)
    st, a = ask(ref_r, tok)
    check("asked again: replayed on the person's decision, IN_REVIEW",
          st == 200 and a.get("replayed") is True and a.get("status") == "IN_REVIEW"
          and requests(ref_r)[-1].get("decisionId") == routed.get("id"), f"{st} {a}")

    print("== 5. overlapping requests on a declining deal: one decision, the rest replayed (a-correctness-5) ==")
    ref_d = ID.ready_deal(tok, ID.SCHEME_D)
    figs = ID.figures(ref_d)
    # Three requests are HELD (test-only X-Helix-Test-Hold-Ms, honoured on the run-all.sh stack) right after their first
    # decision-of-record read, which they make before the deal is decided (they start first); the deciding request and
    # a staggered burst follow. The held ones then read readiness with the decision committed — NO_DECISION_OF_RECORD
    # NOT_MET — which is exactly the window a-correctness-5 closes: they must answer REPLAYED, not REFER. Before that fix
    # they answered REFER naming NO_DECISION_OF_RECORD, every time.
    hold_ms = 9000
    held, lock = [], threading.Lock()

    def held_one():
        r = ask(ref_d, tok, headers={"X-Helix-Test-Hold-Ms": str(hold_ms)})
        with lock:
            held.append(r)

    hs = [threading.Thread(target=held_one) for _ in range(3)]
    t_held = time.time()
    for t in hs:
        t.start()
    time.sleep(1.0)
    out = burst(ref_d, tok, 5, stagger=0.08)
    t_burst_done = time.time()
    for t in hs:
        t.join()
    check("the burst (the deciding request among it) answered before the held requests woke",
          t_burst_done - t_held < hold_ms / 1000.0 - 0.5, f"{t_burst_done - t_held:.1f} s of {hold_ms / 1000.0} s")
    out = out + held
    hist = ID.history(ref_d)
    reqs = requests(ref_d)
    decl = [r for r in reqs if r.get("internalOutcome") == "AUTO_DECLINE"]
    check("ONE decision (DECIDED / DECLINE, AUTOMATED) and ONE AUTO_DECLINE row naming it",
          len(hist) == 1 and hist[0].get("decisionMode") == "AUTOMATED" and len(decl) == 1
          and decl[0].get("decisionId") == hist[0].get("id"), f"{hist} {[r.get('internalOutcome') for r in reqs]}")
    rest = [r for r in reqs if r not in decl]

    def replayed_on_it(r):
        return (r.get("internalOutcome") == "REPLAYED" and r.get("replayed") is True and bool(hist)
                and r.get("decisionId") == hist[0].get("id"))

    check("every other row is REPLAYED on that decision (or BUSY); none is a REFER",
          len(rest) == 7 and all(replayed_on_it(r) or busy_ok(r) for r in rest),
          [(r.get("internalOutcome"), r.get("decisionId"), r.get("missingItems")) for r in rest])
    held_ids = {b.get("requestId") for s, b in held if s == 200 and isinstance(b, dict)}
    held_rows = [r for r in reqs if r.get("requestId") in held_ids]
    check("the three held requests, in the readiness window, are each REPLAYED on the decision (none BUSY, none REFER)",
          len(held_rows) == 3 and all(replayed_on_it(r) for r in held_rows),
          [(r.get("internalOutcome"), r.get("decisionId"), r.get("missingItems")) for r in held_rows])
    check("…so at least one follower row is REPLAYED (the replay was exercised, not only BUSY)",
          sum(1 for r in rest if replayed_on_it(r)) >= 1, [r.get("internalOutcome") for r in rest])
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
    # Review fix a-testhonesty-1: any abort (ID's / CI's must, the client registration's sys.exit, the harnesses' Abort)
    # is a FAIL and a non-zero exit; the totals are this suite's plus its fixtures'.
    CI.finish(main, sys.modules[__name__], ID, CI, H)
