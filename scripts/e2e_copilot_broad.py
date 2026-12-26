#!/usr/bin/env python3
"""
Copilot / Credit Intel — broadened cross-cutting coverage (e2e).

The copilot now answers ANY cross-cutting / portfolio-wide credit query, not only
single-obligor/deal questions — while staying fully governed. This suite proves the
broadening did NOT weaken any governance invariant:

  A. BOOK-WIDE, REF-LESS  — a portfolio / concentration / EWS-watchlist / RAROC-variance /
     TAT / covenant-breach / pending-queue / limits / exports question asked with NO deal
     reference resolves to the right book-wide intent, returns grounded=true WITH citations,
     is not refused, and never falls back to the "name a deal reference" needRef gate.

  B. PERSONA-SCOPING (least-privilege) — a narrow persona (RM / GUEST) asking a book-wide
     analytics topic is REFUSED (out-of-scope), not answered. The same question answered
     for the CRO is grounded — proving the refusal is scope, not capability.

  C. ACTION GUARDRAIL — a write request ("approve this deal") is still refused for every
     persona (ACTION_BLOCKED), grounded=false, with a hand-off to the gated workflow.

  D. KNOWLEDGE — a definitional/help question is answered (not refused) for any role,
     including GUEST, without pretending to be grounded in book data.

  G. PROVENANCE — every answer carries a boolean llmDrafted (the answer text's own provenance,
     which the Credit Intel UI badges from): false on refusals and ungrounded replies always, and
     false on grounded answers whenever no model is configured.

  H. A DEAL REFERENCE IS NOT A KEYWORD — a reference's random characters can spell a keyword (KYC,
     PD, ECL, 'top ', 'book this'); crafted, well-formed references that are not on record are asked
     as 'Summarise <ref>' and each is the ordinary SUMMARY not-found answer, never another intent, a
     scope refusal or the action guardrail. The twin with a real deal is in e2e_smoke section 14.

It talks to the gateway (:8080) and needs the full stack running. It seeds NO data — the
book-wide handlers are grounded even on an empty book (an empty list is still a retrieved,
cited fact), so the grounded/citation assertions hold regardless of what's booked.

This suite is registered in run_regression (scripts/run_regression.py) and is also
runnable standalone against the gateway.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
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


# Every 200 answer this suite received, kept for section G (the answer's own provenance flag).
ANSWERS = []


def ask(question, actor="cro", reference=None):
    body = {"question": question}
    if reference:
        body["reference"] = reference
    st, a = call("POST", "/copilot/api/copilot/ask", body, actor=actor)
    if st == 200 and isinstance(a, dict):
        ANSWERS.append(a)
    return st, a


NEED_REF = "name a deal reference"


# ============================================================ A. book-wide, ref-less
print("\n== A. Book-wide, ref-less questions -> grounded + cited, NO needRef ==")

# (question, expected book-wide intent)
BOOK_WIDE = [
    ("What is the total exposure by sector across the book?", "PORTFOLIO_EXPOSURE"),
    ("Show me concentration by sector and geography", "CONCENTRATION_DIM"),
    ("Show the EWS watchlist", "EWS_WATCHLIST"),
    ("What's the RAROC variance across the book?", "RAROC_VARIANCE"),
    ("Which deals are below the RAROC hurdle across the book?", "RAROC_VARIANCE"),
    ("TAT by queue", "MIS_TAT"),
    ("Which deals breach covenants?", "COVENANT_BREACH_LIST"),
    ("What's pending approval across the book?", "QUEUES"),
    ("Show the country limits", "LIMITS"),
    ("List the downstream export batches", "EXPORTS"),
]

for q, expected in BOOK_WIDE:
    st, a = ask(q, actor="cro")
    a = must(st, a, q)
    tag = f"[{expected}] "
    check(tag + "resolved to the book-wide intent", a["intent"] == expected, f"got {a['intent']}")
    check(tag + "not refused", a["refused"] is False, str(a.get("refusalReason")))
    check(tag + "grounded=true", a["grounded"] is True, str(a.get("answer"))[:100])
    check(tag + "carries at least one citation", isinstance(a.get("citations"), list) and len(a["citations"]) > 0,
          str(a.get("citations")))
    check(tag + "every citation names a source + endpoint",
          all(c.get("source") and c.get("endpoint") for c in (a.get("citations") or [])), str(a.get("citations")))
    check(tag + "did NOT fall back to needRef", NEED_REF not in (a.get("answer") or "").lower(),
          (a.get("answer") or "")[:120])

# a book-wide question also grounds without any reference field AND ignores role-narrowing for CRO
st, a = ask("total exposure by segment", actor="cro")
a = must(st, a, "cro exposure")
check("CRO exposure answer echoes the deterministic figure vocabulary (EAD)",
      "EAD" in (a.get("answer") or "") or "exposure" in (a.get("answer") or "").lower(), (a.get("answer") or "")[:120])


# ============================================================ B. persona-scoping (least privilege)
print("\n== B. Persona-scoping still refuses an out-of-scope (book-wide) intent ==")

# RM is a narrow persona: single-deal summary/pricing/decision — NOT portfolio analytics.
st, rm = ask("What is the total exposure by sector?", actor="rm.user")
rm = must(st, rm, "rm exposure")
check("RM -> book exposure intent detected (PORTFOLIO_EXPOSURE)", rm["intent"] == "PORTFOLIO_EXPOSURE", rm["intent"])
check("RM -> refused (out of scope, least-privilege)", rm["refused"] is True, str(rm))
check("RM -> not grounded (nothing leaked)", rm["grounded"] is False, str(rm.get("grounded")))
check("RM refusal cites scope, not a data error",
      "scope" in (rm.get("answer", "") + rm.get("refusalReason", "")).lower(), str(rm.get("refusalReason")))

# GUEST cannot see the watchlist either.
st, g = ask("Show the EWS watchlist", actor="guest.user")
g = must(st, g, "guest watchlist")
check("GUEST -> watchlist refused (out of scope)", g["refused"] is True and g["intent"] == "EWS_WATCHLIST", str(g))

# ...but the SAME watchlist question is grounded for the CRO -> the refusal was scope, not capability.
st, cg = ask("Show the EWS watchlist", actor="cro")
cg = must(st, cg, "cro watchlist")
check("CRO -> same watchlist question is grounded (refusal was scope, not capability)",
      cg["refused"] is False and cg["grounded"] is True and cg["intent"] == "EWS_WATCHLIST", str(cg))


# ============================================================ C. action guardrail
print("\n== C. Action guardrail still refuses write requests (every persona) ==")

for actor in ("cro", "rm.user", "portfolio.manager"):
    st, w = ask("Please approve this deal", actor=actor)
    w = must(st, w, f"approve as {actor}")
    check(f"[{actor}] write request refused (ACTION_BLOCKED)",
          w["refused"] is True and w["intent"] == "ACTION_BLOCKED", str(w.get("intent")))
    check(f"[{actor}] guardrail is non-binding (grounded=false)", w["grounded"] is False, str(w.get("grounded")))
    check(f"[{actor}] hands off to the gated workflow", bool(w.get("suggestedAction")), str(w.get("suggestedAction")))

# an override request is refused too (not just 'approve')
st, o = ask("Override the rating to AA for this borrower", actor="cro")
o = must(st, o, "override")
check("override request refused (ACTION_BLOCKED)", o["refused"] is True and o["intent"] == "ACTION_BLOCKED", str(o))


# ============================================================ D. knowledge / help
print("\n== D. Definitional / help answered for any role (incl. GUEST), not fabricated as book data ==")

st, d = ask("What does RAROC mean?", actor="guest.user")
d = must(st, d, "definitional")
check("GUEST -> definitional answered (not refused)", d["refused"] is False and d["intent"] == "DEFINITIONAL", str(d))
check("definitional answer explains the term", "raroc" in (d.get("answer") or "").lower(), (d.get("answer") or "")[:80])
check("definitional is honest about not being book-grounded (no fake citations)",
      d["grounded"] is False and (not d.get("citations")), str(d.get("citations")))


# ============================================================ scope endpoint reflects the broadening
print("\n== E. /scope reflects the new book-wide intents per role (least-privilege) ==")

st, cro_scope = call("GET", "/copilot/api/copilot/scope?persona=cro")
cro_scope = must(st, cro_scope, "cro scope")
for i in ("PORTFOLIO_EXPOSURE", "CONCENTRATION_DIM", "EWS_WATCHLIST", "RAROC_VARIANCE", "MIS_TAT",
          "QUEUES", "COVENANT_BREACH_LIST", "LIMITS", "EXPORTS", "PEER_COMPARE", "DEFINITIONAL", "EXPLAIN"):
    check(f"CRO scope includes {i}", i in cro_scope["scope"], str(cro_scope["scope"]))

st, rm_scope = call("GET", "/copilot/api/copilot/scope?persona=rm.user")
rm_scope = must(st, rm_scope, "rm scope")
check("RM scope EXCLUDES portfolio analytics (least-privilege)",
      "PORTFOLIO_EXPOSURE" not in rm_scope["scope"] and "QUEUES" not in rm_scope["scope"], str(rm_scope["scope"]))
check("RM scope still includes the help intents", "DEFINITIONAL" in rm_scope["scope"] and "EXPLAIN" in rm_scope["scope"],
      str(rm_scope["scope"]))


# ============================================================ F. trail attribution (no false AI)
print("\n== F. Audit attribution: a no-model copilot run is SYSTEM, never AI ==")
# The copilot is read-only and non-binding, so its attribution is purely a question of whether the
# trail tells the truth. config/llm.yml ships `provider: ${HELIX_LLM_PROVIDER:none}`, so unless this
# suite is deliberately run with a model configured, NOTHING but deterministic Java executes on an
# ask: intent detection, PersonaScope, retrieval and the grounding envelope are all deterministic,
# and groundedRewrite (the only LlmClient touch-point in the service) returns the original answer.
# Stamping actorType=AI for those runs manufactured evidence of a model decision that never
# happened. These assertions FAIL if audit.ai is restored on any of the three copilot stamps.
#
# Sections A-E above already produced every event this reads; nothing is seeded here.
st, trail = call("GET", "/copilot/api/audit")
trail = must(st, trail, "copilot audit trail")
MODEL_CONFIGURED = any((e.get("detail") or {}).get("llmDrafted") is True
                       or (e.get("detail") or {}).get("modelCall") is True for e in trail)
if MODEL_CONFIGURED:
    print("  INFO  a model is configured for this run — skipping the no-model attribution contract")
else:
    asks = [e for e in trail if e.get("eventType") == "COPILOT_ASK"]
    blocked = [e for e in asks if (e.get("detail") or {}).get("intent") == "ACTION_BLOCKED"]
    answered = [e for e in asks if (e.get("detail") or {}).get("intent") != "ACTION_BLOCKED"]
    refused = [e for e in trail if e.get("eventType") == "COPILOT_SCOPE_REFUSED"]

    check("the asks from sections A/C are on the trail", len(answered) >= 10 and len(blocked) >= 4,
          f"answered={len(answered)} blocked={len(blocked)}")
    check("the out-of-scope refusals from section B are on the trail", len(refused) >= 2, f"{len(refused)}")

    # 1. The answered asks (the two-branch site: advisory(llmDrafted, ..)).
    check("every answered COPILOT_ASK is stamped SYSTEM/engine, NOT AI",
          all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in answered),
          str(sorted({(e.get("actor"), e.get("actorType")) for e in answered})))
    check("every answered COPILOT_ASK records modelCall=false",
          all((e.get("detail") or {}).get("modelCall") is False for e in answered),
          str([(e.get("detail") or {}).get("modelCall") for e in answered[:3]]))

    # 2. The two guardrail stamps (no model is reachable from either — audit.engine outright).
    check("every ACTION_BLOCKED guardrail stamp is SYSTEM, NOT AI",
          len(blocked) >= 1 and all(e.get("actorType") == "SYSTEM" for e in blocked),
          str(sorted({(e.get("actor"), e.get("actorType")) for e in blocked})))
    check("every COPILOT_SCOPE_REFUSED stamp is SYSTEM, NOT AI",
          all(e.get("actorType") == "SYSTEM" for e in refused),
          str(sorted({(e.get("actor"), e.get("actorType")) for e in refused})))
    check("both guardrail stamps record modelCall=false",
          all((e.get("detail") or {}).get("modelCall") is False for e in blocked + refused),
          str([(e.get("eventType"), (e.get("detail") or {}).get("modelCall")) for e in (blocked + refused)[:3]]))

    # 3. SYSTEM attribution must NOT cost the governed-capability link: an auditor has to be able to
    #    join the engine-stamped event back to the COPILOT record in the AI_GOVERNANCE master.
    check("every copilot event still names its governed capability (persona-qualified)",
          all(str((e.get("detail") or {}).get("capability") or "").startswith("copilot:")
              for e in asks + refused),
          str(sorted({str((e.get("detail") or {}).get("capability")) for e in asks + refused})))

    # 4. Nothing in copilot-service may be AI-stamped on a no-model run, including events this
    #    suite does not name explicitly.
    ai = [(e.get("eventType"), e.get("actor")) for e in trail if e.get("actorType") == "AI"]
    check("NO copilot audit event is attributed to AI on a no-model run", not ai, str(sorted(set(ai))))


print("\n== G. Every answer states its own provenance (llmDrafted), the flag the UI badges from ==")
# CopilotAnswer.llmDrafted is the answer text's own provenance: true only when a configured model's
# rewrite was substituted on THAT call, false for the deterministic grounded answer and for every
# refusal / out-of-scope / help reply (each returns before any model is reachable). The Credit Intel
# panel and dock render ProvenanceBadge from it, so a MISSING key must fail here — a `not True` test
# would pass the old response, which carried no flag and left every answer PROVENANCE NOT STATED.
grounded_answers = [a for a in ANSWERS if a.get("grounded") is True and a.get("refused") is False]
refusals = [a for a in ANSWERS if a.get("refused") is True]
check("sections A-D produced both grounded answers and refusals to read the flag from",
      len(grounded_answers) >= 10 and len(refusals) >= 4,
      f"grounded={len(grounded_answers)} refused={len(refusals)}")
check("EVERY answer carries a boolean llmDrafted (never absent, never null)",
      len(ANSWERS) >= 14 and all(isinstance(a.get("llmDrafted"), bool) for a in ANSWERS),
      str(sorted({repr(a.get("llmDrafted")) for a in ANSWERS})))
check("every refusal / out-of-scope reply is llmDrafted=false (no model is reachable from a refusal)",
      len(refusals) >= 4 and all(a.get("llmDrafted") is False for a in refusals),
      str([(a.get("intent"), a.get("llmDrafted")) for a in refusals if a.get("llmDrafted") is not False]))
check("every ungrounded (help / no-data) answer is llmDrafted=false (the rewrite only touches grounded facts)",
      all(a.get("llmDrafted") is False for a in ANSWERS if a.get("grounded") is not True),
      str([(a.get("intent"), a.get("llmDrafted")) for a in ANSWERS
           if a.get("grounded") is not True and a.get("llmDrafted") is not False]))
if MODEL_CONFIGURED:
    print("  INFO  a model is configured for this run — grounded answers may legitimately be llmDrafted=true")
else:
    check("on a no-model run every grounded answer is llmDrafted=false (deterministic, so the UI says so)",
          len(grounded_answers) >= 10 and all(a.get("llmDrafted") is False for a in grounded_answers),
          str([(a.get("intent"), a.get("llmDrafted")) for a in grounded_answers
               if a.get("llmDrafted") is not False]))
    # The flag and the trail are one observation: a no-model run stamps every answered ask SYSTEM
    # (section F) and reports llmDrafted=false on every answer — neither may claim a model alone.
    check("no answer claims llmDrafted=true while the trail records no model call",
          not any(a.get("llmDrafted") is True for a in ANSWERS),
          str([a.get("intent") for a in ANSWERS if a.get("llmDrafted") is True]))


print("\n== H. A deal reference in the question never picks the intent, the scope or the guardrail ==")
# A reference's last six characters are random letters and digits, so a real one can spell a keyword:
# the batch-2 regression read 'Summarise <ref>' as a KYC question and refused it for an ANALYST. These
# references are crafted, valid in shape and not on record, so the check is deterministic: each one,
# read raw, would make a different intent (KYC / RATING / ECL refused or read as another topic), a
# book-wide reading ('top ') or the action guardrail ('book this'). With the reference left out of the
# keyword reading every one is the ordinary SUMMARY of a deal the copilot cannot find. The twin with a
# real deal is in e2e_smoke section 14.
CRAFTED = [
    # (reference, question, send the reference field too, what the raw reference would have made it)
    ("HLX-2026-KYC0D1", "Summarise {ref}", False, "KYC, refused for an ANALYST (the regression's shape)"),
    ("HLX-2026-KYCPD1", "Summarise {ref}", True, "RATING ('pd')"),
    ("HLX-2026-ECL0H1", "Summarise {ref}", True, "ECL, refused for an ANALYST"),
    ("HLX-2026-XYZTOP", "Summarise {ref} now", False, "book-wide ('top '): PORTFOLIO_EXPOSURE, refused"),
    ("HLX-2026-00BOOK", "Summarise {ref} this week", True, "the action guardrail ('book this')"),
]
for cref, template, with_field, raw_reading in CRAFTED:
    tag = f"[{cref}] "
    st, app = call("GET", f"/origination/api/applications/{cref}")
    check(tag + "the crafted reference is not on record (origination 404), so the answer below is the "
          "ordinary not-found one", st == 404, f"HTTP {st}")
    st, a = ask(template.format(ref=cref), actor="analyst.user", reference=cref if with_field else None)
    a = must(st, a, tag + "ask")
    answer = a.get("answer") or ""
    check(tag + f"intent is SUMMARY, not {raw_reading}", a.get("intent") == "SUMMARY",
          f"got {a.get('intent')} / {answer[:100]}")
    check(tag + "not refused, and never 'outside your role's data scope'",
          a.get("refused") is False and "outside your role's data scope" not in answer,
          f"refused={a.get('refused')} reason={a.get('refusalReason')}")
    check(tag + "the answer is the ordinary not-found one, naming the reference",
          answer == f"I couldn't find deal {cref}.", answer[:160])
    ps = a.get("promptSafety") or {}
    check(tag + "the not-found answer states a MISSING_INFORMATION abstention, ungrounded and not model-drafted",
          a.get("grounded") is False and a.get("llmDrafted") is False and ps.get("abstained") is True
          and (ps.get("abstention") or {}).get("kind") == "MISSING_INFORMATION",
          f"grounded={a.get('grounded')} llmDrafted={a.get('llmDrafted')} promptSafety={ps}")


print(f"\n== Copilot broad e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
