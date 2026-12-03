#!/usr/bin/env python3
"""
Pricing accepted + credit proposal signed off: the two named human acts of D-L2 option (d) (owner decision,
2026-12-03), and the workflow stages that now close on them.

Before: PRICING never had a recorded person's act (the price is a deterministic engine run) and CREDIT_PROPOSAL usually
had none, so behind a later credit decision the workflow cursor sat at a gap (GAP_BEHIND_ACT with catch-up OFF; a
labelled SKIPPED/NOT_RECORDED retirement on run-all.sh). Now:

  risk-service      POST /api/risk/{ref}/pricing/accept {pricingId?}
                    a named HUMAN holding pricing-accept (RM / CREDIT_OFFICER) accepts the CURRENT pricing row; X-Actor
                    required (400), SERVICE / AI_AGENT principals 403, other roles 403, 409 while a concession is
                    pending, twice, or for a superseded pricingId; acceptance is per row (a re-price is unaccepted);
                    no figure moves.
  decision-service  POST /api/decisions/{ref}/credit-proposal/sign-off {version?}
                    a named HUMAN other than the version's generator signs off the LATEST version; X-Actor required,
                    SERVICE / AI_AGENT 403, the generator 403, 409 with no proposal, twice or for a superseded version;
                    a re-generate is unsigned; the document does not change.
  workflow-service  the catch-up re-fetches both acts from their owners: PRICING <- PRICING_ACCEPTED (pricing:<id>),
                    CREDIT_PROPOSAL <- CREDIT_PROPOSAL_SIGNED_OFF (proposal:<ref>:v<n>), attributedTo the human,
                    completedBy the SYSTEM recorder; evidence older than the stage's current arming is STALE.

Sections:
  1. identities: an AI agent holding RM + CREDIT_OFFICER, governed through ACTOR_ROLE (maker-checker)
  2. deal A: KYC verified, spread confirmed, rating confirmed, capital, price of record
  3. pricing accepted: refusals (400 / SERVICE 403 / AI_AGENT 403 / role 403), accept, twice 409, re-price ->
     unaccepted, superseded pricingId 409, pending concession 409, accept the new price; figures byte-identical
  4. proposal signed off: none 409, refusals (400 / SERVICE 403 / AI_AGENT 403 / generator 403), sign, twice 409,
     re-generate -> unsigned, superseded version 409, sign the new version; the document byte-identical
  5. THE POINT: after route and decide, PRICING and CREDIT_PROPOSAL are COMPLETE/EVIDENCED, attributed to the named
     humans (never SKIPPED/NOT_RECORDED), followsEvidence=true with no gap stage
  6. staleness: a REFER re-arms CREDIT_PROPOSAL; on the re-route the earlier sign-off is STALE (the cursor waits at
     CREDIT_PROPOSAL); a fresh version signed off closes it through the evidence reconcile
  7. contrast + routing unchanged: a deal with neither act routes (200, routing is not gated on them) and its PRICING
     / CREDIT_PROPOSAL are NOT evidenced (NOT_RECORDED on run-all.sh; the gap under OFF)
  8. safety contract: rating, capital and pricing figures byte-identical on every deal

Runs on the integrated stack behind the gateway (:8080), the jars built from this change.
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
DECISION_SVC = "system.decision-service"
OPEN = ("OPEN", "ASSIGNED")
PRE_APPROVAL = ["INTAKE", "KYC_CDD", "SPREADING", "SPREAD_CONFIRM", "RATING", "CAPITAL_PROJECTION", "PRICING",
                "CREDIT_PROPOSAL"]
ACCEPT_FIELDS = ("accepted", "acceptedBy", "acceptedAt")
AI = f"ai.pricer{SUF}"
SYSTEM_PRINCIPAL = "system.pricing-probe"


def call(method, path, body=None, actor=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            try:
                return r.status, (json.loads(txt) if txt else None)
            except ValueError:
                return r.status, txt
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except ValueError:
            return e.code, txt
    except Exception as e:   # connection refused / timeout: a status the checks can read
        return 0, str(e)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:900]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:900]}")
        print(f"== e2e_pricing_proposal_acts: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or json.dumps(b))
    return str(b)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def canon(o):
    return json.dumps(o, sort_keys=True)


# ------------------------------------------------------------------------------------------ reads

def summary(ref):
    st, s = call("GET", f"/risk/api/risk/{q(ref)}")
    return s if st == 200 and isinstance(s, dict) else {}


def pricing_of(ref):
    return summary(ref).get("pricing") or {}


def figures(p):
    """A pricing row's figures: everything but the acceptance record."""
    return {k: v for k, v in (p or {}).items() if k not in ACCEPT_FIELDS}


def figure_snapshot(ref):
    """The authoritative rating / capital / pricing of record, acceptance fields left out (the safety contract)."""
    s = summary(ref)
    st, r = call("GET", f"/risk/api/risk/{q(ref)}/rating")
    return canon({"rating": s.get("rating"), "capital": s.get("capital"), "pricing": figures(s.get("pricing")),
                  "ratingRead": r if st == 200 else st})


def latest_proposal(ref):
    st, p = call("GET", f"/decision/api/decisions/{q(ref)}/credit-proposal")
    return (p if st == 200 and isinstance(p, dict) else {}), st


def versions(ref):
    st, v = call("GET", f"/decision/api/decisions/{q(ref)}/credit-proposal/versions")
    return v if st == 200 and isinstance(v, list) else []


def audit(svc, ref, event):
    st, rows = call("GET", f"/{svc}/api/audit/subject?type=Application&id={q(ref)}")
    rows = rows if st == 200 and isinstance(rows, list) else []
    return [e for e in rows if e.get("eventType") == event]


def wf_view(ref):
    st, v = call("GET", f"/workflow/api/workflow/instances/{q(ref)}")
    return v if st == 200 and isinstance(v, dict) else {}


def wf_audit(ref):
    st, rows = call("GET", f"/workflow/api/audit/subject?type=WorkflowInstance&id={q(ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def stage_items(ref):
    st, t = call("GET", f"/workflow/api/tasks/subject?type=WorkflowInstance&ref={q(ref)}")
    t = t if st == 200 and isinstance(t, list) else []
    return [x for x in t if str(x.get("taskType") or "").startswith("STAGE_")]


def stages_by_role(v):
    return {s.get("lifecycleRole") or s.get("stageKey"): s for s in (v.get("stages") or [])}


def brief(s):
    return {k: (s or {}).get(k) for k in ("stageKey", "status", "completionBasis", "completedBy", "completedByType",
                                          "attributedTo", "attributedToKind", "evidenceKind", "evidenceRef")}


def evidenced_to(s, who, kind, ref):
    s = s or {}
    return (s.get("status") == "COMPLETE" and s.get("completionBasis") == "EVIDENCED"
            and s.get("completedByType") == "SYSTEM" and s.get("attributedTo") == who
            and s.get("attributedToKind") == "HUMAN" and s.get("evidenceKind") == kind and s.get("evidenceRef") == ref)


# ------------------------------------------------------------------------------------------ fixtures

def seed_actor(key, display, roles):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "jurisdiction": None, "payload": {"displayName": display, "roles": roles}},
                   actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve ACTOR_ROLE {key}")


def line(v):
    return {"value": v, "sourceDocument": f"acts_{SUF}.pdf", "sourcePage": "P12", "coordinates": "tbl1",
            "confidence": 0.97}


def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex), "DEPRECIATION": line(dep),
        "INTEREST_EXPENSE": line(intexp), "TAX": line(tax), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
        "CASH": line(cash), "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
        "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SPREAD = {"periods": [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9,
           2.8e9, 0.7e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9,
           0.2e9, 2.5e9, 0.6e9)]}

CONFIRMER = {"RM_HEAD": "rm.head", "CREDIT_OFFICER": "credit.officer", "CREDIT_COMMITTEE": "credit.committee",
             "CRO": "cro"}
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]
SNAP = {}   # ref -> the figure snapshot taken once its pricing of record was struck (section 8)


def new_deal(tag):
    """counterparty (KYC VERIFIED by compliance.officer) -> application (rm.user) -> spread (analyst.user) ->
    confirm (credit.officer) -> rate (analyst.user) -> confirm rating -> capital -> pricing (rm.user)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Acts {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"AC{tag}{SUF}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
         {"incorporationDate": "2015-06-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
         actor="rm.user")
    st, v = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    cp = must(st, v, f"kyc verify {tag}")
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 45_000_000, "currency": "INR", "tenorMonths": 36, "purpose": f"D-L2 acts {tag}",
        "collateralType": "PROPERTY", "collateralValue": 67_500_000, "secured": True}, actor="rm.user")
    ref = must(st, a, f"application {tag}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user")[:2],
         f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")[:2],
         f"spread confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")[:2], f"rate {tag}")
    st, sa = call("GET", f"/risk/api/risk/{ref}/scoring-approval")
    sa = must(st, sa, f"scoring approval {tag}")
    who = CONFIRMER.get(str(sa.get("requiredAuthority")), "cro")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=who)[:2], f"rating confirm {tag}")
    call("POST", f"/risk/api/risk/{ref}/capital", actor="risk.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")[:2], f"pricing {tag}")
    SNAP[ref] = figure_snapshot(ref)
    return cp, ref


def committee_members(authority, exclude, quorum):
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() in {str(x or "").lower() for x in exclude}:
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def route(ref, actor="credit.ops"):
    return call("POST", f"/decision/api/decisions/{q(ref)}/route", actor=actor)


def decide(ref, dec, outcome, rationale="D-L2 acts."):
    """Decide the routed decision `dec`: one signatory, or the committee voting until DECIDED."""
    body = {"outcome": outcome, "role": dec.get("requiredAuthority"), "rationale": rationale}
    if not dec.get("committeeMode"):
        decider = CONFIRMER.get(str(dec.get("requiredAuthority")), "credit.officer")
        return call("POST", f"/decision/api/decisions/{q(ref)}/decide", body, actor=decider)
    st, d = 0, None
    for m in committee_members(dec.get("requiredAuthority"), ["credit.ops", "credit.officer"],
                               dec.get("quorumRequired")):
        st, d = call("POST", f"/decision/api/decisions/{q(ref)}/decide", body, actor=m)
        if st != 200 or (d or {}).get("status") == "DECIDED":
            break
    return st, d


def accept(ref, actor, pricing_id=None):
    return call("POST", f"/risk/api/risk/{q(ref)}/pricing/accept",
                {"pricingId": pricing_id} if pricing_id is not None else None, actor=actor)


def sign_off(ref, actor, version=None):
    return call("POST", f"/decision/api/decisions/{q(ref)}/credit-proposal/sign-off",
                {"version": version} if version is not None else None, actor=actor)


def generate(ref, actor="analyst.user"):
    st, p = call("POST", f"/decision/api/decisions/{q(ref)}/credit-proposal/generate", {}, actor=actor)
    return must(st, p, f"generate proposal {ref}")


# ================================================================================================ the suite

st, _ = call("GET", "/config/api/jurisdictions")
if st != 200:
    print(f"  ERROR the stack is not up behind {GW} ({st})")
    sys.exit(1)

print("== 1. identities (governed ACTOR_ROLE, maker-checker) ==")
seed_actor(AI, "AI agent holding RM + CREDIT_OFFICER (D-L2 acts suite)", ["AI_AGENT", "RM", "CREDIT_OFFICER"])
for svc in ("risk", "decision", "workflow"):
    call("POST", f"/{svc}/api/governance/rbac/cache/invalidate", actor="config.admin")
st, pk = call("GET", f"/risk/api/governance/rbac/principal?actor={q(AI)}")
check(f"{AI} resolves as an AI_AGENT principal on risk-service (the role makes it non-human)",
      st == 200 and "AI_AGENT" in canon(pk), f"{st} {pk}")

print("== 2. deal A: KYC verified, spread + rating confirmed, capital, price of record ==")
cpA, refA = new_deal("A")
p1 = pricing_of(refA)
check("A: the summary read exposes the acceptance on the pricing of record: accepted false, acceptedBy null",
      p1.get("id") is not None and p1.get("accepted") is False and p1.get("acceptedBy") is None
      and "acceptedAt" in p1, {k: p1.get(k) for k in ("id",) + ACCEPT_FIELDS})

print("== 3. pricing accepted ==")
st, b = accept(refA, None)
check("accept with no X-Actor is 400 (no default name stands in for a person)",
      st == 400 and "X-Actor" in msg(b), f"{st} {msg(b)}")
st, b = accept(refA, SYSTEM_PRINCIPAL)
check(f"accept by {SYSTEM_PRINCIPAL} is 403 naming the SERVICE kind", st == 403 and "SERVICE" in msg(b),
      f"{st} {msg(b)}")
st, b = accept(refA, AI)
check("accept by an AI agent holding RM + CREDIT_OFFICER is 403 naming AI_AGENT (the kind, not the roles)",
      st == 403 and "AI_AGENT" in msg(b), f"{st} {msg(b)}")
st, b = accept(refA, "analyst.user")
check("accept by an ANALYST is 403 naming pricing-accept (RM / CREDIT_OFFICER)",
      st == 403 and "pricing-accept" in msg(b), f"{st} {msg(b)}")
st, b = accept(refA, "compliance.officer")
check("accept by COMPLIANCE is 403 naming pricing-accept", st == 403 and "pricing-accept" in msg(b), f"{st} {msg(b)}")
check("no refusal recorded an acceptance (the price of record is still unaccepted)",
      pricing_of(refA).get("acceptedBy") is None, pricing_of(refA))
before = figures(pricing_of(refA))
st, b = accept(refA, "credit.officer", p1["id"])
check("credit.officer accepts pricing #1: 200, accepted true, acceptedBy credit.officer, acceptedAt set",
      st == 200 and (b or {}).get("id") == p1["id"] and b.get("accepted") is True
      and b.get("acceptedBy") == "credit.officer" and b.get("acceptedAt"), f"{st} {msg(b)}")
check("the accepted row's figures are byte-identical (only the acceptance moved)",
      canon(figures(pricing_of(refA))) == canon(before), f"{before} -> {figures(pricing_of(refA))}")
st, b = accept(refA, "rm.user")
check("accepting the same pricing twice is 409 PRICING_ALREADY_ACCEPTED naming the first acceptor",
      st == 409 and "PRICING_ALREADY_ACCEPTED" in msg(b) and "credit.officer" in msg(b), f"{st} {msg(b)}")
st, p2 = call("POST", f"/risk/api/risk/{refA}/pricing", actor="rm.user")
p2 = must(st, p2, "re-price deal A")
now = pricing_of(refA)
check("a RE-PRICE strikes a new row that is UNACCEPTED (acceptance is per row, never carried over)",
      now.get("id") == p2.get("id") and now.get("id") != p1["id"] and now.get("accepted") is False
      and now.get("acceptedBy") is None and now.get("acceptedAt") is None, {k: now.get(k) for k in ("id",) + ACCEPT_FIELDS})
st, b = accept(refA, "rm.user", p1["id"])
check("accepting the superseded pricing #1 is 409 PRICING_SUPERSEDED naming the current row",
      st == 409 and "PRICING_SUPERSEDED" in msg(b) and f"#{p2['id']}" in msg(b), f"{st} {msg(b)}")
rate = float(p2.get("recommendedRate") or 0.1)
st, exc = call("POST", f"/risk/api/risk/{refA}/pricing/exception",
               {"proposedRate": round(rate - 0.003, 6), "reason": "Competitive pressure (D-L2 acts suite)"},
               actor="rm.user")
check("setup: rm.user proposes a 30 bps concession, PENDING_L1",
      st == 200 and (exc or {}).get("status") == "PENDING_L1", f"{st} {msg(exc)}")
if st == 200 and (exc or {}).get("status") == "PENDING_L1":
    st, b = accept(refA, "rm.user", p2["id"])
    check("accepting while the concession is PENDING_L1 is 409 PRICING_EXCEPTION_PENDING naming it",
          st == 409 and "PRICING_EXCEPTION_PENDING" in msg(b) and f"#{exc['id']}" in msg(b), f"{st} {msg(b)}")
    st, r = call("POST", f"/risk/api/risk/pricing/exception/{exc['id']}/decision",
                 {"approve": False, "comment": "Not justified (D-L2 acts suite)"}, actor="cro")
    check("setup: cro rejects the concession", st == 200 and (r or {}).get("status") == "REJECTED", f"{st} {msg(r)}")
SNAP[refA] = figure_snapshot(refA)          # the price of record from here on is pricing #2
before = figures(pricing_of(refA))
st, b = accept(refA, "rm.user", p2["id"])
check("rm.user accepts the new price of record (#2) once no concession is pending: 200",
      st == 200 and (b or {}).get("id") == p2["id"] and b.get("acceptedBy") == "rm.user", f"{st} {msg(b)}")
check("THE pricing figures are byte-identical before / after the acceptance (summary pricing minus accepted*)",
      canon(figures(pricing_of(refA))) == canon(before), f"{before} -> {figures(pricing_of(refA))}")
check("the rating, capital and pricing of record are byte-identical (the safety contract)",
      figure_snapshot(refA) == SNAP[refA])
acc = audit("risk", refA, "PRICING_ACCEPTED")
check("PRICING_ACCEPTED is stamped audit.human twice: credit.officer (#1) then rm.user (#2)",
      sorted((e.get("actor"), e.get("actorType")) for e in acc) == [("credit.officer", "HUMAN"), ("rm.user", "HUMAN")]
      and {(e.get("detail") or {}).get("pricingId") for e in acc} == {p1["id"], p2["id"]},
      [(e.get("actor"), e.get("actorType"), e.get("detail")) for e in acc])

print("== 4. credit proposal signed off ==")
st, b = sign_off(refA, "credit.officer")
check("sign-off with no proposal yet is 409 NO_CREDIT_PROPOSAL", st == 409 and "NO_CREDIT_PROPOSAL" in msg(b),
      f"{st} {msg(b)}")
v1 = generate(refA, "analyst.user")
check("setup: analyst.user generates v1; the read exposes signedOff false / signedOffBy null",
      v1.get("version") == 1 and v1.get("signedOff") is False and v1.get("signedOffBy") is None
      and "signedOffAt" in v1, {k: v1.get(k) for k in ("version", "generatedBy", "signedOff", "signedOffBy")})
st, b = sign_off(refA, None)
check("sign-off with no X-Actor is 400", st == 400 and "X-Actor" in msg(b), f"{st} {msg(b)}")
st, b = sign_off(refA, SYSTEM_PRINCIPAL)
check(f"sign-off by {SYSTEM_PRINCIPAL} is 403 naming SERVICE", st == 403 and "SERVICE" in msg(b), f"{st} {msg(b)}")
st, b = sign_off(refA, AI)
check("sign-off by an AI agent is 403 naming AI_AGENT", st == 403 and "AI_AGENT" in msg(b), f"{st} {msg(b)}")
st, b = sign_off(refA, "analyst.user")
check("the person who GENERATED v1 cannot sign it off: 403 (maker ≠ checker)",
      st == 403 and "generated" in msg(b), f"{st} {msg(b)}")
st, b = sign_off(refA, "credit.officer", 99)
check("signing a version that is not the latest is 409 PROPOSAL_SUPERSEDED", st == 409 and "PROPOSAL_SUPERSEDED" in msg(b),
      f"{st} {msg(b)}")
doc0, _ = latest_proposal(refA)
st, b = sign_off(refA, "credit.officer", 1)
check("credit.officer signs off v1: 200, signedOff true, signedOffBy credit.officer, signedOffAt set",
      st == 200 and (b or {}).get("version") == 1 and b.get("signedOff") is True
      and b.get("signedOffBy") == "credit.officer" and b.get("signedOffAt"), f"{st} {msg(b)}")
doc1, _ = latest_proposal(refA)
check("the signed document is byte-identical (html, markdown, citations, sections, generatedBy / At)",
      all(doc0.get(k) == doc1.get(k) for k in ("html", "markdown", "citations", "sections", "generatedBy",
                                               "generatedAt", "llmDrafted", "format")),
      [k for k in ("html", "markdown", "citations", "sections") if doc0.get(k) != doc1.get(k)])
st, b = sign_off(refA, "rm.head")
check("signing the same version twice is 409 PROPOSAL_ALREADY_SIGNED_OFF naming the signer",
      st == 409 and "PROPOSAL_ALREADY_SIGNED_OFF" in msg(b) and "credit.officer" in msg(b), f"{st} {msg(b)}")
v2 = generate(refA, "analyst.user")
check("a RE-GENERATE writes v2, UNSIGNED (a signature never covers a document its signer did not read)",
      v2.get("version") == 2 and v2.get("signedOff") is False and v2.get("signedOffBy") is None, v2.get("version"))
vs = {v.get("version"): v.get("signedOffBy") for v in versions(refA)}
check("the version history keeps v1 signed by credit.officer and v2 unsigned",
      vs.get(1) == "credit.officer" and vs.get(2) is None, vs)
st, b = sign_off(refA, "credit.officer", 1)
check("signing the superseded v1 is 409 PROPOSAL_SUPERSEDED naming v2", st == 409 and "PROPOSAL_SUPERSEDED" in msg(b)
      and "v2" in msg(b), f"{st} {msg(b)}")
st, b = sign_off(refA, "credit.officer", 2)
check("credit.officer signs off v2 (the proposal of record)", st == 200 and (b or {}).get("version") == 2
      and b.get("signedOffBy") == "credit.officer", f"{st} {msg(b)}")
so = audit("decision", refA, "CREDIT_PROPOSAL_SIGNED_OFF")
check("CREDIT_PROPOSAL_SIGNED_OFF is stamped audit.human twice by credit.officer (v1, v2)",
      sorted(((e.get("detail") or {}).get("version"), e.get("actor"), e.get("actorType")) for e in so)
      == [(1, "credit.officer", "HUMAN"), (2, "credit.officer", "HUMAN")],
      [(e.get("actor"), e.get("actorType"), e.get("detail")) for e in so])
check("the figures of record are still byte-identical after the proposal acts", figure_snapshot(refA) == SNAP[refA])

print("== 5. THE POINT: after the credit decision, PRICING and CREDIT_PROPOSAL closed on the named humans' acts ==")
st, decA = route(refA)
decA = must(st, decA, "route deal A")
v = wf_view(refA)
sg = stages_by_role(v)
tr = v.get("tracking") or {}
print(f"  (catch-up mode on this stack: {tr.get('catchUpMode')})")
check("route: PRICING is COMPLETE/EVIDENCED by PRICING_ACCEPTED pricing:<#2>, attributedTo rm.user (HUMAN), "
      "completedBy the SYSTEM recorder",
      evidenced_to(sg.get("PRICING"), "rm.user", "PRICING_ACCEPTED", f"pricing:{p2['id']}")
      and (sg.get("PRICING") or {}).get("completedBy") == DECISION_SVC, brief(sg.get("PRICING")))
check("route: CREDIT_PROPOSAL is COMPLETE/EVIDENCED by CREDIT_PROPOSAL_SIGNED_OFF proposal:<ref>:v2, attributedTo "
      "credit.officer (HUMAN)",
      evidenced_to(sg.get("CREDIT_PROPOSAL"), "credit.officer", "CREDIT_PROPOSAL_SIGNED_OFF", f"proposal:{refA}:v2")
      and (sg.get("CREDIT_PROPOSAL") or {}).get("completedBy") == DECISION_SVC, brief(sg.get("CREDIT_PROPOSAL")))
not_ev = [brief(sg.get(r)) for r in PRE_APPROVAL
          if (sg.get(r) or {}).get("status") != "COMPLETE" or (sg.get(r) or {}).get("completionBasis") != "EVIDENCED"]
check("route: EVERY stage before APPROVAL is COMPLETE/EVIDENCED — none SKIPPED / NOT_RECORDED, none open",
      not not_ev, not_ev)
check("route: tracking.followsEvidence is true with no gap stage; the cursor is APPROVAL",
      tr.get("followsEvidence") is True and tr.get("gapStageKey") is None
      and (v.get("instance") or {}).get("currentStageKey") == (sg.get("APPROVAL") or {}).get("stageKey"),
      {k: tr.get(k) for k in ("followsEvidence", "gapStageKey", "gapReason", "catchUpMode")})
st, dd = decide(refA, decA, "APPROVE")
must(st, dd, "decide deal A")
v = wf_view(refA)
sg = stages_by_role(v)
tr = v.get("tracking") or {}
check("after the decision: PRICING still EVIDENCED to rm.user and CREDIT_PROPOSAL to credit.officer",
      evidenced_to(sg.get("PRICING"), "rm.user", "PRICING_ACCEPTED", f"pricing:{p2['id']}")
      and evidenced_to(sg.get("CREDIT_PROPOSAL"), "credit.officer", "CREDIT_PROPOSAL_SIGNED_OFF", f"proposal:{refA}:v2"),
      [brief(sg.get("PRICING")), brief(sg.get("CREDIT_PROPOSAL"))])
check("after the decision: APPROVAL is COMPLETE and the instance follows the evidence (followsEvidence true, "
      "gapStageKey null), no stage anywhere SKIPPED/NOT_RECORDED",
      (sg.get("APPROVAL") or {}).get("status") == "COMPLETE" and tr.get("followsEvidence") is True
      and tr.get("gapStageKey") is None
      and not [s.get("stageKey") for s in v.get("stages") or [] if s.get("completionBasis") == "NOT_RECORDED"],
      {"approval": brief(sg.get("APPROVAL")), "tracking": {k: tr.get(k) for k in ("followsEvidence", "gapStageKey")}})
aud = wf_audit(refA)
lines = [e for e in aud if e.get("eventType") == "WORKFLOW_STAGE_EVIDENCED"
         and (e.get("detail") or {}).get("stageKey") in ((sg.get("PRICING") or {}).get("stageKey"),
                                                       (sg.get("CREDIT_PROPOSAL") or {}).get("stageKey"))]
check("the evidence lines for PRICING and CREDIT_PROPOSAL are audit.engine (SYSTEM), recordedBy decision-service, "
      "attributedTo the named humans; no evidence line is HUMAN",
      len(lines) == 2 and all(e.get("actorType") == "SYSTEM" and (e.get("detail") or {}).get("recordedBy") == DECISION_SVC
                              for e in lines)
      and {(e.get("detail") or {}).get("attributedTo") for e in lines} == {"rm.user", "credit.officer"}
      and not [e for e in aud if e.get("actorType") == "HUMAN"
               and e.get("eventType") in ("WORKFLOW_STAGE_EVIDENCED", "WORKFLOW_STAGE_NOT_RECORDED")],
      [(e.get("actor"), e.get("actorType"), e.get("detail")) for e in lines])
openrows = [t.get("taskType") for t in stage_items(refA)
            if t.get("taskType") in ("STAGE_PRICING", "STAGE_CREDIT_PROPOSAL") and t.get("status") in OPEN]
check("no STAGE_PRICING / STAGE_CREDIT_PROPOSAL row is left open", not openrows, openrows)

print("== 6. staleness: a REFER re-arms CREDIT_PROPOSAL; the earlier sign-off is STALE until a fresh one ==")
cpB, refB = new_deal("B")
pB = pricing_of(refB)
must(*accept(refB, "rm.user", pB["id"]), "accept the price of deal B")
generate(refB, "analyst.user")
must(*sign_off(refB, "credit.officer", 1), "sign off v1 of deal B")
st, decB = route(refB)
decB = must(st, decB, "route deal B")
sg = stages_by_role(wf_view(refB))
check("B: the first route closes PRICING and CREDIT_PROPOSAL on evidence",
      evidenced_to(sg.get("PRICING"), "rm.user", "PRICING_ACCEPTED", f"pricing:{pB['id']}")
      and evidenced_to(sg.get("CREDIT_PROPOSAL"), "credit.officer", "CREDIT_PROPOSAL_SIGNED_OFF", f"proposal:{refB}:v1"),
      [brief(sg.get("PRICING")), brief(sg.get("CREDIT_PROPOSAL"))])
st, rf = decide(refB, decB, "REFER", "Restructure the memo and resubmit.")
must(st, rf, "refer deal B")
sg = stages_by_role(wf_view(refB))
cpst = sg.get("CREDIT_PROPOSAL") or {}
check("B: the REFER re-arms CREDIT_PROPOSAL (its evidence cleared, rearmedAt stamped); PRICING before it is untouched",
      cpst.get("status") in ("PENDING", "IN_PROGRESS") and cpst.get("rearmedAt") and cpst.get("evidenceRef") is None
      and evidenced_to(sg.get("PRICING"), "rm.user", "PRICING_ACCEPTED", f"pricing:{pB['id']}"),
      [brief(cpst), cpst.get("rearmedAt"), brief(sg.get("PRICING"))])
st, decB2 = route(refB)
decB2 = must(st, decB2, "re-route deal B")
v = wf_view(refB)
sg = stages_by_role(v)
tr = v.get("tracking") or {}
cpst = sg.get("CREDIT_PROPOSAL") or {}
check("B: on the re-route the v1 sign-off (older than the re-arm) is STALE: CREDIT_PROPOSAL stays open, never "
      "retired NOT_RECORDED, and the tracker waits at it (followsEvidence false, gapStageKey CREDIT_PROPOSAL)",
      cpst.get("status") in ("PENDING", "IN_PROGRESS") and cpst.get("completionBasis") != "NOT_RECORDED"
      and tr.get("followsEvidence") is False and tr.get("gapStageKey") == cpst.get("stageKey"),
      [brief(cpst), {k: tr.get(k) for k in ("followsEvidence", "gapStageKey", "gapReason")}])
stale = [e for e in wf_audit(refB) if e.get("eventType") == "WORKFLOW_EVIDENCE_STALE"
         and (e.get("detail") or {}).get("evidenceRef") == f"proposal:{refB}:v1"]
check("B: the stale sign-off is stamped WORKFLOW_EVIDENCE_STALE (audit.engine) naming proposal:<ref>:v1",
      stale and all(e.get("actorType") == "SYSTEM" for e in stale), [(e.get("actorType"), e.get("detail")) for e in stale])
st, b = sign_off(refB, "rm.head", 1)
check("B: v1 cannot be signed again (409 PROPOSAL_ALREADY_SIGNED_OFF) — the rework is a new version",
      st == 409 and "PROPOSAL_ALREADY_SIGNED_OFF" in msg(b), f"{st} {msg(b)}")
generate(refB, "analyst.user")
must(*sign_off(refB, "credit.officer", 2), "sign off v2 of deal B")
st, rec = call("POST", f"/workflow/api/workflow/evidence/reconcile?ref={q(refB)}", actor="credit.ops")
check("B: the evidence reconcile (derives every act from the owners) runs", st == 200, f"{st} {msg(rec)}")
v = wf_view(refB)
sg = stages_by_role(v)
tr = v.get("tracking") or {}
check("B: the fresh v2 sign-off closes CREDIT_PROPOSAL COMPLETE/EVIDENCED to credit.officer; the cursor reaches "
      "APPROVAL and the tracker follows the evidence again",
      evidenced_to(sg.get("CREDIT_PROPOSAL"), "credit.officer", "CREDIT_PROPOSAL_SIGNED_OFF", f"proposal:{refB}:v2")
      and (v.get("instance") or {}).get("currentStageKey") == (sg.get("APPROVAL") or {}).get("stageKey")
      and tr.get("followsEvidence") is True and tr.get("gapStageKey") is None,
      [brief(sg.get("CREDIT_PROPOSAL")), (v.get("instance") or {}).get("currentStageKey"),
       {k: tr.get(k) for k in ("followsEvidence", "gapStageKey")}])

print("== 7. contrast + routing unchanged: a deal with neither act ==")
cpC, refC = new_deal("C")
st, decC = route(refC)
check("C: a deal whose price is NOT accepted and with NO proposal routes (200): routing is not gated on these acts",
      st == 200 and (decC or {}).get("id") is not None, f"{st} {msg(decC)}")
v = wf_view(refC)
sg = stages_by_role(v)
tr = v.get("tracking") or {}
mode = tr.get("catchUpMode")
pr, cpst = sg.get("PRICING") or {}, sg.get("CREDIT_PROPOSAL") or {}
check("C: neither PRICING nor CREDIT_PROPOSAL is EVIDENCED (no recorded act, nothing invented)",
      pr.get("completionBasis") != "EVIDENCED" and cpst.get("completionBasis") != "EVIDENCED", [brief(pr), brief(cpst)])
if mode == "NOT_RECORDED":
    check("C (run-all.sh, NOT_RECORDED): both are retired SKIPPED/NOT_RECORDED — the labelled gap, unlike deal A",
          pr.get("status") == "SKIPPED" and pr.get("completionBasis") == "NOT_RECORDED"
          and cpst.get("status") == "SKIPPED" and cpst.get("completionBasis") == "NOT_RECORDED", [brief(pr), brief(cpst)])
else:
    check(f"C ({mode}): the tracker waits at PRICING (followsEvidence false, gapStageKey PRICING) — unlike deal A",
          tr.get("followsEvidence") is False and tr.get("gapStageKey") == pr.get("stageKey"),
          {k: tr.get(k) for k in ("followsEvidence", "gapStageKey", "gapReason")})

print("== 8. safety contract: the figures of record are byte-identical on every deal ==")
for ref in (refA, refB, refC):
    check(f"{ref}: rating, capital and pricing figures byte-identical to their snapshot", figure_snapshot(ref) == SNAP[ref])

print(f"\n== e2e_pricing_proposal_acts: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
