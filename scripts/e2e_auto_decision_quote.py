#!/usr/bin/env python3
"""
BDB week 3, lane b — H.7: the INDICATIVE quote of the automated decision lane, through the gateway.

Asserts:
  * GET /decision/api/auto-decision/quote/context — the pack in force (code, version, mode, suspended), its schemes
    (currency, cap, approveCaps, standard conditions) and the facts that may be entered.
  * POST /decision/api/auto-decision/quote — X-Actor 400; a service principal 403; a person without
    auto-decision-quote 403; an unknown key, a non-numeric figure, a non-standard ratio and an evidence flag 400 — each
    refusal records nothing.
  * INDICATIVE_APPROVE under APPROVE_AND_DECLINE with the standard conditions and every evidence item TO_BE_EVIDENCED;
    reference ADQ-<id>; modelCall false, notADecision true; AUTO_DECISION_QUOTED (HUMAN); the same inputs twice give the
    same fingerprint. INDICATIVE_DECLINE on a decline rule (with the DECLINE_REASON customer text) and on a HARD
    eligibility failure. REFER on a fact not entered (NOT_EVALUATED, never 0), out of scope, a suspended scheme, a
    DECLINE_ONLY approval (APPROVAL_NOT_AUTOMATED) and an OFF pack.
  * Reads: GET …/quotes is the caller's own; another person's quote is 404; replay reproduces and writes nothing;
    the print page is headed "INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER", its CSP the first head element, every
    entered value escaped.
  * A quote writes nothing else: credit decisions, automated-decision rows, eligibility assessments, outbox rows and
    notices are counted before and after (the live databases), and a baseline deal's figures are byte-identical.
The suite restores the jurisdiction's AUTO_DECISION_POLICY to OFF before it exits.
"""
import os
import sqlite3
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF  # noqa: E402
import _auto_decision_harness as A  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data")
QA_, QD, QH = A.SCHEME + "Q", A.SCHEME + "X", A.SCHEME + "H"
Q = "/decision/api/auto-decision/quote"
QS = "/decision/api/auto-decision/quotes"
CTRL = "/decision/api/auto-decision/control"
CONDS = [{"code": "STD_INSURANCE", "title": "Insurance of the financed assets", "mandatory": True}]
COUNTED = {"decision": ["credit_decisions", "auto_decisions", "auto_decision_shadows", "lifecycle_outbox",
                        "lifecycle_notices", "auto_decision_qa_reviews"],
           "origination": ["eligibility_assessments", "lifecycle_outbox", "lifecycle_notices"]}


def counts():
    out = {}
    for db, tables in COUNTED.items():
        path = os.path.join(DATA, f"{db}.db")
        if not os.path.exists(path):
            return None
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
        try:
            for t in tables:
                out[f"{db}.{t}"] = c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        finally:
            c.close()
    return out


def raw_get(path, actor):
    """A non-JSON GET (the print page): (status, text)."""
    req = urllib.request.Request(H.GW + path, method="GET")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def no_scheme():
    b = body()
    b.pop("scheme")
    return b


def body(scheme=None, **over):
    b = {"jurisdiction": A.JUR, "currency": "INR", "amount": 20_000_000, "segment": "SME", "scheme": scheme or QA_,
         "facilityType": "TERM_LOAN", "tenorMonths": 36, "rating": {"pd": 0.01}}
    b.update(over)
    return {k: v for k, v in b.items() if v is not None}


def quote(b, actor="rm.user"):
    return call("POST", Q, b, actor=actor)


def mine(actor="rm.user"):
    return must(*call("GET", QS, actor=actor), "my quotes")


OPS = {"GT": lambda a, v: a > v, "GTE": lambda a, v: a >= v, "LT": lambda a, v: a < v, "LTE": lambda a, v: a <= v}


def recompute(rule_results, entered, scheme_def):
    """Each rule and cap result recomputed here from the entered facts and the scheme as drafted: (ok, mismatches)."""
    facts = {"rating.pd": (entered.get("rating") or {}).get("pd"), "deal.amount": entered.get("amount"),
             "deal.tenorMonths": entered.get("tenorMonths")}
    rules = {("declineWhen", r["id"]): r for r in scheme_def.get("declineWhen") or []}
    rules.update({("approveWhen", r["id"]): r for r in scheme_def.get("approveWhen") or []})
    caps = scheme_def.get("approveCaps") or {}
    capfact = {"maxAmount": ("deal.amount", "LTE"), "maxTenorMonths": ("deal.tenorMonths", "LTE"),
               "maxPd": ("rating.pd", "LTE")}
    bad = []
    for rr in rule_results or []:
        key = (rr.get("list"), rr.get("id"))
        if key in rules:
            r = rules[key]
            a = facts.get(r["fact"])
            want = "NOT_EVALUATED" if a is None else ("PASS" if OPS[r["op"]](a, r["value"]) else "FAIL")
        elif rr.get("list") == "approveCaps" and rr.get("id") in capfact:
            fact, op = capfact[rr["id"]]
            a = facts.get(fact)
            want = "NOT_EVALUATED" if a is None else ("PASS" if OPS[op](a, caps[rr["id"]]) else "FAIL")
        else:
            continue
        if rr.get("status") != want:
            bad.append((key, rr.get("status"), want))
    return not bad and bool(rule_results), bad


def run(_provider):
    elig = []
    pulled = []
    try:
        H.seed_actor("analyst.w3bq", "W3 lane b analyst (no quote role)", ["ANALYST"])
        H.invalidate_rbac()
        elig.append(A.with_eligibility_policy(QA_))
        elig.append(A.with_eligibility_policy(QD))
        elig.append(A.with_eligibility_policy(QH, rules=[
            {"id": "MAX_AMOUNT", "label": "Within 1m", "severity": "HARD", "fact": "requestedAmount", "op": "LTE",
             "value": 1_000_000, "reasonCode": "DR_ELIGIBILITY"}]))
        schemes = [A.scheme(QA_, conditions=CONDS), A.scheme(QD, approve=False, decline_pd=0.0), A.scheme(QH)]
        baseline = A.make_ready_deal("W3BQbase", scheme="NOSCHEME")
        base_figs = H.figures_of_record(baseline)
        pack = A.activate_policy("APPROVE_AND_DECLINE", A.policy("APPROVE_AND_DECLINE", schemes=schemes))
        check("an APPROVE_AND_DECLINE pack is in force", pack.get("active"), pack.get("version"))
        before = counts()
        context_section(pack)
        refusal_section()
        outcomes = outcome_section()
        reads_section(outcomes)
        after = counts()  # before the kill switch, whose own act records a notice
        check("a quote wrote no credit decision, automated-decision row, eligibility assessment, outbox row or notice",
              before is not None and before == after, (before, after))
        check("the baseline deal's figures and decisions are byte-identical", H.figures_of_record(baseline) == base_figs)
        pulled.extend(suspended_section())
        modes_section()
    finally:
        print("== restore ==")
        for key in pulled:
            rq = (call("POST", f"{CTRL}/resume-requests", {"recordKey": key, "reason": "W3 lane b quote cleanup"},
                       actor="cro")[1] or {})
            if rq.get("id"):
                call("POST", f"{CTRL}/resume-requests/{rq['id']}/approve", {"comment": "W3 lane b cleanup"},
                     actor="credit.head")
        for k in elig:
            A.retire_eligibility(k)
        off = A.restore_off()
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF again",
              bool(off) and (off.get("payload") or {}).get("mode") == "OFF", off)


def context_section(pack):
    print("== 1. the quote context ==")
    ctx = must(*call("GET", f"{Q}/context?jurisdiction={A.JUR}"), "context")
    p = ctx.get("pack") or {}
    sch = {s.get("code"): s for s in ctx.get("schemes") or []}
    check("the pack in force: code, version, mode, not suspended",
          p.get("code") == A.CODE and p.get("version") == pack["version"] and p.get("mode") == "APPROVE_AND_DECLINE"
          and p.get("suspended") is False, p)
    check("its schemes with currency, cap, approveCaps and standard conditions",
          QA_ in sch and sch[QA_].get("currency") == "INR" and sch[QA_].get("maxAmount") == 100_000_000
          and (sch[QA_].get("approveCaps") or {}).get("maxAuthority") == "CRO"
          and [c.get("code") for c in sch[QA_].get("standardConditions") or []] == ["STD_INSURANCE"], sch.get(QA_))
    check("the facts that may be entered, and that evidence is never entered",
          "amount" in (ctx.get("facts") or {}).get("required", [])
          and "kycVerified" in str((ctx.get("facts") or {}).get("neverEntered")),
          ctx.get("facts"))
    st, b = call("GET", f"{Q}/context")
    check("a context with no jurisdiction is 400", st == 400, (st, msg(b)[:200]))


def refusal_section():
    print("== 2. who may quote, and what may be entered ==")
    n = len(mine())
    cases = [("no X-Actor", body(), None, 400),
             ("a service principal", body(), "system.auto-decision", 403),
             ("a person without auto-decision-quote", body(), "analyst.w3bq", 403),
             ("an unknown key", body(mood="optimistic"), "rm.user", 400),
             ("a non-numeric amount", body(amount="twenty million"), "rm.user", 400),
             ("a non-standard ratio", body(ratios={"MOOD_RATIO": 1.2}), "rm.user", 400),
             ("an evidence flag (kycVerified)", body(kycVerified=True), "rm.user", 400),
             ("an evidence flag (rating.confirmed)", body(rating={"pd": 0.01, "confirmed": True}), "rm.user", 400),
             ("a missing scheme", no_scheme(), "rm.user", 400)]
    for label, b, actor, want in cases:
        st, r = quote(b, actor)
        check(f"a quote by / with {label} is {want}", st == want, (st, msg(r)[:240]))
    check("the refusals recorded nothing", len(mine()) == n)


def outcome_section():
    print("== 3. the outcomes ==")
    out = {}
    q = must(*quote(body()), "approve quote")
    out["approve"] = q
    r = q.get("result") or {}
    check("INDICATIVE_APPROVE under APPROVE_AND_DECLINE, with the scheme's standard conditions",
          q.get("outcome") == "INDICATIVE_APPROVE" and [c.get("code") for c in r.get("standardConditions") or []]
          == ["STD_INSURANCE"], (q.get("outcome"), r.get("reasons")))
    ev = r.get("evidence") or []
    check("every evidence item the scheme requires is TO_BE_EVIDENCED, never true",
          {e.get("item") for e in ev} == set(A.EVIDENCE) and all(e.get("status") == "TO_BE_EVIDENCED" for e in ev), ev)
    check("reference ADQ-<id>, modelCall false, notADecision true, the inputs labelled ENTERED",
          q.get("reference") == f"ADQ-{q.get('id')}" and r.get("modelCall") is False and r.get("notADecision") is True
          and (q.get("inputs") or {}).get("label") == "ENTERED", q)
    check("the quote says the route also counts the obligor's other live exposure",
          "other live exposure" in str(r.get("amountNote")), r.get("amountNote"))
    trail = H.audit("decision", "AutoDecisionQuote", q.get("reference"))
    check("AUTO_DECISION_QUOTED is on the trail, HUMAN, by the person",
          any(e.get("eventType") == "AUTO_DECISION_QUOTED" and e.get("actorType") == "HUMAN" and e.get("actor") == "rm.user"
              for e in trail), trail)
    ok, bad = recompute(r.get("ruleResults"), body(), A.scheme(QA_, conditions=CONDS))
    check("every rule and cap result recomputes the same in Python from the entered facts", ok, bad)
    import time
    lat = []
    for _ in range(10):
        t0 = time.time()
        quote(body())
        lat.append(time.time() - t0)
    lat.sort()
    print(f"  INFO  quote latency over 10: median {lat[4] * 1000:.0f} ms, max {lat[-1] * 1000:.0f} ms (reported, not gated)")
    q2 = must(*quote(body()), "approve quote again")
    check("the same inputs give the same fingerprint (a new, append-only row)",
          q2.get("fingerprint") == q.get("fingerprint") and q2.get("id") != q.get("id"), (q.get("fingerprint"), q2.get("fingerprint")))

    d = must(*quote(body(QD, rating={"pd": 0.5})), "decline quote")
    out["decline"] = d
    dr = d.get("result") or {}
    ok, bad = recompute(dr.get("ruleResults"), body(QD, rating={"pd": 0.5}), A.scheme(QD, approve=False, decline_pd=0.0))
    check("the decline's rule results recompute the same in Python", ok, bad)
    check("INDICATIVE_DECLINE on a decline rule, with the DECLINE_REASON customer text",
          d.get("outcome") == "INDICATIVE_DECLINE" and dr.get("reasonCodes") == ["DR_PD_ABOVE_APPETITE"]
          and len(dr.get("customerTexts") or []) == 1, (d.get("outcome"), dr.get("reasonCodes"), dr.get("customerTexts")))
    h = must(*quote(body(QH)), "eligibility quote")
    check("INDICATIVE_DECLINE on a HARD eligibility failure, with its reason code",
          h.get("outcome") == "INDICATIVE_DECLINE" and "DR_ELIGIBILITY" in ((h.get("result") or {}).get("reasonCodes") or []),
          (h.get("outcome"), (h.get("result") or {}).get("reasons")))
    ne = must(*quote(body(rating=None)), "no rating quote")
    check("a fact not entered (no PD) is NOT_EVALUATED: REFER, never read as 0",
          ne.get("outcome") == "REFER" and any("NOT_EVALUATED" in str(x) for x in (ne.get("result") or {}).get("reasons") or []),
          (ne.get("result") or {}).get("reasons"))
    oos = must(*quote(body("NOSUCHSCHEME")), "out of scope quote")
    check("a scheme the policy does not name is REFER OUT_OF_SCOPE",
          oos.get("outcome") == "REFER" and any("OUT_OF_SCOPE" in str(x) for x in (oos.get("result") or {}).get("reasons") or []),
          (oos.get("result") or {}).get("reasons"))
    return out


def reads_section(out):
    print("== 4. reads: own quotes, replay, print ==")
    q = out["approve"]
    ids = [x.get("id") for x in mine()]
    check("GET …/quotes lists the caller's own quotes", q["id"] in ids, ids[:5])
    check("another person's list does not hold them", q["id"] not in [x.get("id") for x in mine("credit.officer")])
    st, b = call("GET", f"{QS}/{q['id']}", actor="credit.officer")
    check("another person's quote is 404", st == 404, (st, msg(b)[:200]))
    st, b = call("GET", f"{QS}/{q['id']}", actor=None)
    check("a read with no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    n = len(mine())
    rp = must(*call("GET", f"{QS}/{q['id']}/replay", actor="rm.user"), "replay")
    check("replay reproduces the quote under its pinned pack and eligibility records, writing nothing",
          rp.get("reproduced") is True and rp.get("replayedIndicativeOutcome") == "INDICATIVE_APPROVE"
          and rp.get("writesNothing") is True and len(mine()) == n, rp)
    rd = must(*call("GET", f"{QS}/{out['decline']['id']}/replay", actor="rm.user"), "replay decline")
    check("the decline replays too", rd.get("reproduced") is True, rd)
    t = must(*quote(body(facilityType="<b>TERM</b>", sector="<script>alert(1)</script>")), "quote with markup")
    st, page = raw_get(f"{QS}/{t['id']}/print", "rm.user")
    head = page.split("<head>", 1)[1] if "<head>" in page else ""
    check("the print page is 200 and headed INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER",
          st == 200 and "INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER" in page, (st, page[:200]))
    check("its nonce Content-Security-Policy is the first element of the head",
          head.startswith('<meta http-equiv="Content-Security-Policy"'), head[:120])
    check("every entered value is escaped (no markup from the input reaches the page)",
          "<b>term</b>" not in page.lower() and "&lt;b&gt;term&lt;/b&gt;" in page.lower()
          and "<script>alert" not in page.lower() and "&lt;script&gt;alert(1)&lt;/script&gt;" in page.lower(),
          [ln for ln in page.splitlines() if "alert" in ln.lower()][:3])
    check("the page names the policy version and the evidence still to be shown",
          A.CODE in page and "to be evidenced" in page)
    st, b = raw_get(f"{QS}/{t['id']}/print", "credit.officer")
    check("another person's print is 404", st == 404, (st, b[:120]))


def suspended_section():
    print("== 5. a suspended scheme quotes REFER ==")
    sw = must(*call("POST", f"{CTRL}/suspend", {"scope": "SCHEME", "packCode": A.CODE, "schemeCode": QA_,
                                               "reason": "W3 lane b: quotes under review"}, actor="cro"), "suspend")
    q = must(*quote(body()), "suspended quote")
    r = q.get("result") or {}
    check("REFER SUSPENDED, the pack's own outcome kept for replay",
          q.get("outcome") == "REFER" and str((r.get("reasons") or [""])[0]).startswith("SUSPENDED:")
          and r.get("packOutcome") == "AUTO_APPROVE", (q.get("outcome"), r.get("reasons"), r.get("packOutcome")))
    rp = must(*call("GET", f"{QS}/{q['id']}/replay", actor="rm.user"), "replay suspended")
    check("replay reproduces the pack's outcome and states the switch at the time",
          rp.get("reproduced") is True and rp.get("registersAtTheTime"), rp)
    return [sw["recordKey"]]


def modes_section():
    print("== 6. SHADOW, DECLINE_ONLY and OFF ==")
    A.activate_policy("SHADOW", A.policy("SHADOW", schemes=[A.scheme(QA_, conditions=CONDS),
                                                          A.scheme(QD, approve=False, decline_pd=0.0)]))
    sh = must(*quote(body(QD, rating={"pd": 0.5})), "shadow quote")
    check("under SHADOW a decline rule that holds is REFER MODE_SHADOW (the pack's own outcome kept)",
          sh.get("outcome") == "REFER" and (sh.get("result") or {}).get("packOutcome") == "AUTO_DECLINE"
          and any("MODE_SHADOW" in str(x) for x in (sh.get("result") or {}).get("reasons") or []),
          (sh.get("result") or {}).get("reasons"))
    sa = A.scheme(QA_)
    sa.pop("approveCaps", None)
    A.activate_policy("DECLINE_ONLY", A.policy("DECLINE_ONLY", schemes=[sa, A.scheme(QD, approve=False, decline_pd=0.0)]))
    q = must(*quote(body()), "decline-only quote")
    check("under DECLINE_ONLY an approval-shaped result is REFER APPROVAL_NOT_AUTOMATED",
          q.get("outcome") == "REFER" and any("APPROVAL_NOT_AUTOMATED" in str(x) for x in (q.get("result") or {}).get("reasons") or []),
          (q.get("result") or {}).get("reasons"))
    d = must(*quote(body(QD, rating={"pd": 0.5})), "decline-only decline")
    check("...and a decline rule is still INDICATIVE_DECLINE", d.get("outcome") == "INDICATIVE_DECLINE", d.get("outcome"))
    A.restore_off()
    o = must(*quote(body()), "off quote")
    check("under an OFF pack every quote is REFER (people decide)", o.get("outcome") == "REFER"
          and any("OFF" in str(x) for x in (o.get("result") or {}).get("reasons") or []), (o.get("result") or {}).get("reasons"))


if __name__ == "__main__":
    H.main_with("e2e_auto_decision_quote", run)
