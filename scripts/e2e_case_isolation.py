#!/usr/bin/env python3
"""
Theme C2 — case isolation: no answer, draft or case view for deal A carries deal B's data, under a live
(scripted) provider AND under the recorded provider.

SELF-CONTAINED: two private stacks in turn (config, counterparty, origination, risk, decision, copilot) on
OS-assigned ports over their own temp HELIX_DATA_DIR, every *_SERVICE_URL pinned to a private service or a
released port — it never touches the shared stack and needs no env from the caller (only built jars).

  LIVE      provider=openai -> the scripted provider in this process, shape `echo`: every prose answer is
            the WHOLE prompt it was sent, every structured answer carries it too — so if any prompt for deal A
            held deal B's data, A's answer would show it. The stack records each usable answer into a temp
            cassette directory (helix.llm.cassette.mode=record, origin MOCK).
  RECORDED  a fresh stack on provider=recorded (no base-url, no key) replays that cassette
            (match=shape). The same two deals are seeded the same way, so the same prompts are replayed; a
            replay that served one deal's recorded answer to the other would put B's data in A's output.

Two deals with distinctive tokens: counterparty names (Zephyrine Alpha Textiles / Quorvantis Beta
Shipping), purpose tokens, document tokens, requested amounts and statement revenues. For EACH phase and EACH
deal, these outputs are read and must carry none of the other deal's tokens (and must carry their own, so
the check is not vacuous): copilot answers (summary, rating), the five commentary drafts, the credit
proposal (the memo draft), the case view, the doc-intel extraction and the covenant extraction. At the
boundary itself: no prompt the provider received holds both deals' tokens. And a copilot question that
names the other deal is not answered (CONFLICTING_EVIDENCE), with no model call.

Run:  python3 scripts/e2e_case_isolation.py            (needs: mvn -DskipTests clean package)
Env:  none (the LIVE and RECORDED settings are the suite's own private boots).
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

R = H.Results()
check = R.check

SERVICES = ["counterparty", "origination", "risk", "decision", "copilot"]
SECTIONS = ["industry_outlook", "management_quality", "financial_commentary", "structure_commentary", "risk_commentary"]

DEALS = {
    "A": dict(name="Zephyrine Alpha Textiles Ltd", reg="U17110MH2015PLC910001", purpose="ALPHATOKEN7Q capacity expansion",
              amount=731_000_000, scale=1.0, doctoken="ALPHADOC41", revenue="5,170,000,000",
              tokens=["Zephyrine", "ALPHATOKEN7Q", "ALPHADOC41", "731000000", "731,000,000", "5,170,000,000", "5170000000"]),
    "B": dict(name="Quorvantis Beta Shipping Ltd", reg="U61100MH2015PLC920002", purpose="BETATOKEN9X fleet renewal",
              amount=942_000_000, scale=1.37, doctoken="BETADOC77", revenue="8,330,000,000",
              tokens=["Quorvantis", "BETATOKEN9X", "BETADOC77", "942000000", "942,000,000", "8,330,000,000", "8330000000"]),
}


def has_any(text, tokens):
    low = text.lower()
    return [t for t in tokens if t.lower() in low]


def seed(stack):
    """The same two deals, seeded the same way in both phases (so the RECORDED phase replays the same prompts)."""
    out = {}
    for k in ("A", "B"):
        d = DEALS[k]
        cp = H.make_counterparty(stack, d["name"], d["reg"])
        ref = H.make_deal(stack, d["name"], d["purpose"], d["amount"], cp=cp, scale=d["scale"])
        text = (f"Audited Financial Statements FY2025\nPrepared for {d['name']} ({d['doctoken']})\n"
                f"Revenue from operations: INR {d['revenue']}\n")
        st, doc = H.upload(stack.url("origination"), ref, f"{d['doctoken']}_FY2025_statement.txt", text)
        if st != 200:
            raise RuntimeError(f"upload {k}: {st} {doc}")
        out[k] = dict(ref=ref, cp=cp, doc=doc["id"], tokens=d["tokens"] + [ref, cp.get("reference") or ""])
    return out


def outputs(stack, deal):
    """Every advisory output / read for one deal, as {label: json-text}."""
    ref = deal["ref"]
    o = {}
    cop, dec, orig = stack.url("copilot"), stack.url("decision"), stack.url("origination")
    for qn, qtext in (("copilot summary", "Summarise this deal"), ("copilot rating", "What's the rating and PD?")):
        st, a = H.call(cop, "POST", "/api/copilot/ask", {"question": qtext, "reference": ref}, actor="analyst.user")
        o[qn] = (st, json.dumps(a))
    for s in SECTIONS:
        st, c = H.call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": s}, actor="analyst.user")
        o[f"commentary {s}"] = (st, json.dumps(c))
    st, p = H.call(dec, "POST", f"/api/decisions/{ref}/credit-proposal/generate", {}, actor="analyst.user")
    o["credit proposal"] = (st, json.dumps(p))
    st, cv = H.call(dec, "GET", f"/api/case/{ref}", actor=None)
    o["case view"] = (st, json.dumps(cv))
    st, ex = H.call(orig, "POST", f"/api/doc-intel/documents/{deal['doc']}/extract", actor="doc.intel")
    o["doc-intel extraction"] = (st, json.dumps(ex))
    token = DEALS["A" if "Zephyrine" in deal["tokens"] else "B"]["purpose"].split()[0]
    st, cx = H.call(dec, "POST", f"/api/covenants/intel/{ref}/extract",
                    {"text": f"For {token} the Borrower shall maintain a DSCR of at least 1.40x, tested quarterly."},
                    actor="analyst.user")
    o["covenant extraction"] = (st, json.dumps(cx))
    return o


def assert_isolated(phase, stack, deals, provider=None, n0=0):
    for me, other in (("A", "B"), ("B", "A")):
        outs = outputs(stack, deals[me])
        mine, theirs = deals[me]["tokens"], deals[other]["tokens"]
        own_seen = 0
        for label, (st, text) in outs.items():
            check(f"{phase}: deal {me} {label} answered (200)", st == 200, f"{st} {text[:200]}")
            leak = has_any(text, theirs)
            check(f"{phase}: deal {me} {label} carries NONE of deal {other}'s data", not leak, f"leaked {leak}")
            # Clean documents and facts: the boundary must not cry wolf (a call site's own <document> fence is
            # not a break-out — the false positive this check was added for).
            check(f"{phase}: deal {me} {label} is not flagged as an injection (clean data)",
                  '"injectionSuspected": true' not in text, text[:200])
            if has_any(text, mine):
                own_seen += 1
        check(f"{phase}: deal {me}'s outputs do carry its own data (the isolation check is not vacuous: "
              f"{own_seen}/{len(outs)} name it)", own_seen >= len(outs) - 2, f"{own_seen}/{len(outs)}")
    if provider is not None:
        reqs = provider.since(n0)
        both = [r["cap"] for r in reqs if has_any(r["system"] + r["user"], deals["A"]["tokens"])
                and has_any(r["system"] + r["user"], deals["B"]["tokens"])]
        a_only = len([r for r in reqs if has_any(r["user"], deals["A"]["tokens"])])
        b_only = len([r for r in reqs if has_any(r["user"], deals["B"]["tokens"])])
        check(f"{phase}: no prompt the model received holds BOTH deals' data ({len(reqs)} prompts; "
              f"{a_only} carry A's, {b_only} carry B's)", not both and a_only > 0 and b_only > 0, f"mixed: {both}")


def cross_question(phase, stack, deals, provider=None):
    cop = stack.url("copilot")
    a, b = deals["A"], deals["B"]
    n0 = provider.count() if provider else 0
    st, ans = H.call(cop, "POST", "/api/copilot/ask",
                     {"question": f"Compare this deal with {b['ref']} and summarise both", "reference": a["ref"]},
                     actor="analyst.user")
    ans = ans or {}
    ab = (ans.get("promptSafety") or {}).get("abstention") or {}
    text = json.dumps(ans)
    data_leak = has_any(text, [t for t in b["tokens"] if t != b["ref"]])
    check(f"{phase}: a copilot question on deal A that names deal B is not answered (CONFLICTING_EVIDENCE), "
          f"and carries none of B's data", st == 200 and ab.get("kind") == "CONFLICTING_EVIDENCE" and not data_leak,
          f"{ab} leak {data_leak}")
    if provider:
        check(f"{phase}: ...and made no model call", provider.count() == n0, f"{n0} -> {provider.count()}")
    st, ans = H.call(cop, "POST", "/api/copilot/ask", {"question": f"Summarise {b['ref']}"}, actor="analyst.user")
    text = json.dumps(ans)
    check(f"{phase}: a question naming only deal B (no open case) answers about B and carries none of A's data",
          st == 200 and not has_any(text, a["tokens"]) and has_any(text, b["tokens"]), text[:200])


def main():
    print("== e2e_case_isolation: C2 — no answer or draft for deal A carries deal B's data (live + recorded) ==")
    cdir = tempfile.mkdtemp(prefix="helix-isolation-cassettes-")
    provider = H.ScriptedProvider()
    provider.set("echo")
    live_env = {"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": provider.base, "HELIX_LLM_API_KEY": "unused-scripted",
                "HELIX_LLM_CASSETTE_ENABLED": "true", "HELIX_LLM_CASSETTE_MODE": "record",
                "HELIX_LLM_CASSETTE_DIR": cdir, "HELIX_LLM_CASSETTE_ORIGIN": "MOCK",
                "HELIX_LLM_CASSETTE_MODEL_LABEL": "isolation-echo",
                "HELIX_LLM_CASSETTE_NOTE": "mock:e2e_case_isolation echo provider (every answer is its prompt)"}
    try:
        print("\n-- LIVE: scripted echo provider (recording) --")
        live = H.Stack(SERVICES, live_env, "isolation-live")
        try:
            live.start()
            for svc in ("origination", "decision", "copilot"):
                _, eff = H.call(live.url(svc), "GET", "/api/governance/llm/effective")
                check(f"live: {svc} on lane LIVE_RECORDING", (eff or {}).get("lane") == "LIVE_RECORDING", str(eff)[:200])
            deals = seed(live)
            n0 = provider.count()
            assert_isolated("live", live, deals, provider, n0)
            cross_question("live", live, deals, provider)
        finally:
            live.stop()
        files = sorted(f for f in os.listdir(cdir) if f.endswith(".json"))
        check(f"live: the cassette holds the recorded answers ({len(files)} capability file(s))",
              {"copilot.json", "commentary.json"} <= set(files), files)

        print("\n-- RECORDED: provider=recorded replays the cassette on a fresh stack --")
        rec_env = {"HELIX_LLM_PROVIDER": "recorded", "HELIX_LLM_CASSETTE_ENABLED": "true",
                   "HELIX_LLM_CASSETTE_MODE": "replay", "HELIX_LLM_CASSETTE_MATCH": "shape", "HELIX_LLM_CASSETTE_DIR": cdir}
        rec = H.Stack(SERVICES, rec_env, "isolation-recorded")
        try:
            rec.start()
            for svc in ("origination", "decision", "copilot"):
                _, eff = H.call(rec.url(svc), "GET", "/api/governance/llm/effective")
                check(f"recorded: {svc} on lane REPLAY", (eff or {}).get("lane") == "REPLAY", str(eff)[:200])
            deals = seed(rec)
            assert_isolated("recorded", rec, deals)
            cross_question("recorded", rec, deals)
            for svc, caps in (("copilot", ["copilot"]), ("decision", ["commentary"])):
                for cap in caps:
                    rows = H.usage_rows(rec, svc, cap)
                    hits = [r for r in rows if r.get("provider") == "recorded" and r.get("success")
                            and str(r.get("model") or "").startswith("recorded:")]
                    check(f"recorded: {svc}/{cap} answered FROM THE CASSETTE ({len(hits)} replay hit(s) of {len(rows)})",
                          len(hits) >= 2, str([(r.get("outcome"), r.get("error")) for r in rows[:4]]))
            misses = os.path.join(cdir, "_misses.jsonl")
            n_miss = sum(1 for _ in open(misses)) if os.path.exists(misses) else 0
            print(f"   (replay misses recorded in _misses.jsonl: {n_miss} — a miss falls back deterministically "
                  "and is checked by the same isolation assertions)")
        finally:
            rec.stop()
    except Exception as e:
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        provider.stop()
        shutil.rmtree(cdir, ignore_errors=True)
    print(f"\n== e2e_case_isolation: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
