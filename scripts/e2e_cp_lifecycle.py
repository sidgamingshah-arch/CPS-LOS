#!/usr/bin/env python3
"""
COUNTERPARTY LIFECYCLE — segment reclassification + relending to closed obligors — e2e (R10-F).

Two coverage gaps closed. Both are credit-consequential by implication, and that shapes the design.

  * SEGMENT RECLASSIFICATION. `Counterparty.segment` is not a label. config-service's
    ModelResolveService selects BOTH the scoring model (MODEL_DEFINITION) and the financial
    template (FINANCIAL_TEMPLATE) from the (jurisdiction, sector, segment) triple; the segment is
    stamped on risk-service's Rating; and the BORROWER_PROFILE_POLICY that gates CDD sign-off
    resolves per jurisdiction+segment. So moving a segment silently changes which scorecard and
    which chart of accounts apply to every in-flight deal. Reclassification is therefore
    maker-checker gated and — the load-bearing part — it NEVER re-grades the book: it moves the
    segment and FLAGS every affected deal for re-rating / re-spreading / review, leaving the
    authoritative rating, capital and pricing byte-identical until a named human re-runs them.

  * RELENDING TO A CLOSED OBLIGOR. A CLOSED relationship is reopened for new business only through
    its own audited, gated transition — never by mutating lifecycleStatus from an unrelated
    endpoint. WHICH closures may be relent to is read from the RELEND_POLICY master (closure-reason
    categories), never from a code branch; the KYC / borrower-profile freshness preconditions reuse
    the existing re-KYC + BORROWER_PROFILE_POLICY machinery rather than inventing a rule.

WHAT IS ASSERTED
================

 1. THE GOVERNANCE MASTERS ARE DATA — SEGMENT_RECLASS_POLICY and RELEND_POLICY are shipped
    records; the refusal rule, the flag types, the approver roles, the closure-reason keywords and
    the forbidden categories are all payload, not Java.

 2. THE REFUSAL RULE — a deal sitting at the human approval gate (PENDING_APPROVAL, per
    SEGMENT_RECLASS_POLICY.blockingApplicationStatuses) REFUSES the reclassification with 409
    naming the deal, its status and the config key: the approver is at that moment weighing a
    rating and a spread derived from the current segment. An already-DECIDED deal does not refuse
    it — its approved rating stands and a REVIEW flag is raised instead. A terminal deal is
    ignored.

 3. MAKER-CHECKER — a self-approval is 403 with a SEGREGATION-OF-DUTIES message (checked BEFORE
    the role gate, so the two failures are distinguishable); an actor outside the config
    approverRoles is 403 citing the master; only one proposal may be in flight; a rejected
    proposal leaves the segment untouched; a decided proposal cannot be decided twice; an unknown
    target segment is 400 (validated against the CODE_VALUE/SEGMENT master).

 4. THE INVARIANT — after approval the segment has moved, a lifecycle-history row records BOTH
    values plus the reason and the approver, and the authoritative rating (modelGrade / finalGrade
    / PD / LGD / EAD) is BYTE-IDENTICAL. The rating of record still carries the SUPERSEDED
    segment — the proof it was not re-derived — and the only trace on the deal is the flag set.

 5. FLAGS ARE VISIBLE AND HUMAN-CLEARED, UNDER THEIR OWN GATE — per-counterparty and
    cross-counterparty reads (the surface risk/origination consult); cleared only by a named human,
    with a note, only once, only by an actor in SEGMENT_RECLASS_POLICY.flagClearRoles (a SEPARATE
    list from approverRoles, because the analyst who re-runs the scorecard is the natural clearer),
    and NEVER by the human whose approval raised it. The flag is the unit's only mitigation for a
    stale rating basis; an ungated clear would collapse the control into a row that gets tidied
    away. RERATE_FLAG_RAISED is SYSTEM-stamped, never AI.

 6. A CHAINED RECLASSIFICATION RE-POINTS AN OPEN FLAG rather than silently raising nothing — the
    open flag names the NEWEST target while preserving the segment the deal was last rated under,
    so the whole staleness span stays visible and an analyst cannot clear a flag against a
    superseded target.

 7. RELENDING — a CLOSED obligor reports eligible=false and every new-business act
    counterparty-service owns is refused; relending is SoD-gated against the human who CLOSED it,
    role-gated from config, and refused until the existing KYC / borrower-profile freshness rules
    are met; the reopen names the human and the reason on the record, the history and the trail.

 8. A FORBIDDEN CLOSURE IS REFUSED FROM CONFIG — a FRAUD closure is refused 409; amending the
    master so FRAUD is no longer forbidden makes the SAME call succeed, and restoring it restores
    the block. Because keyword classification of free text is a heuristic, a misclassification has
    a named-human way out: an actor in RELEND_POLICY.overrideAuthorityRoles (CRO /
    CREDIT_COMMITTEE) may pass the block WITH a mandatory justification, stamped as an override —
    and nobody else may, even with the flag set. The keyword list is also asserted NOT to
    misfire on "Sdn Bhd" or on a negated mention of sanctions.

 9. THE PUBLISHED GATE AGREES WITH THE TRANSITION — `relendable` is false for a closure category
    the policy PERMITS but whose relend is still blocked on KYC / borrower-profile freshness, and
    the read says which precondition is outstanding. A gate that answers "permitted" where the
    write answers 409 is worse than no gate.

10. THE MERGED HISTORY KEEPS ITS TWO IDENTITY SEQUENCES APART — a row recovered from the audit
    trail carries id=null (an audit_events id in that field would collide with a
    counterparty_lifecycle_events id in the same array); `source` is the discriminator; and the
    merge is ordered newest-first over the real instant, not over the rendered string.

11. CLOSING INVARIANTS — rating, booked capital (RWA / capital required / applied risk weight) and
    pricing (recommended rate / RAROC) for the affected deal are byte-identical from setup to the
    end of the run, across two reclassifications, three relends and every refusal.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

MASTER_MAKER = "master.maker"
MASTER_CHECKER = "master.checker"


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, {"raw": txt}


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


def msg(body):
    """The ApiError message — so a refusal is asserted on WHICH rule fired, not merely that one did."""
    return str(body.get("message", body)) if isinstance(body, dict) else str(body)


def ts(rendered):
    """Instant.toString() -> a chronologically COMPARABLE string.

    Java renders the fractional second at whatever precision it has, so '...:00Z' and
    '...:00.500Z' both occur, and the raw strings do NOT sort chronologically: '.' (0x2E) sorts
    BEFORE 'Z' (0x5A), so the later instant compares as the earlier string. Normalising the
    fraction to a fixed width is what makes an ordering assertion on this field sound.
    """
    body = (rendered or "").rstrip("Z")
    head, _, frac = body.partition(".")
    return head + "." + (frac + "000000000")[:9]


# ------------------------------------------------------------------ fixtures

def make_cp(suffix, segment="MID_CORPORATE", actor="rm.user"):
    body = {"legalName": f"Lifecycle {suffix} Ltd", "legalForm": "PRIVATE_LTD",
            "registrationNo": f"R10F{suffix}", "jurisdiction": "IN-RBI", "segment": segment,
            "sector": "MANUFACTURING", "country": "IN", "listedEntity": False, "regulatedFi": False,
            "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False}
    st, cp = call("POST", "/counterparty/api/counterparties", body, actor=actor)
    return must(st, cp, f"create counterparty {suffix}")


def fill_min_profile(cp_id, actor="rm.user"):
    # IN-RBI BORROWER_PROFILE_POLICY hard gate: incorporationDate + ownershipType +
    # customerRiskCategory must be captured before CDD sign-off, else verify -> 409.
    call("PUT", f"/counterparty/api/counterparties/{cp_id}/profile",
         {"incorporationDate": "2015-06-01", "ownershipType": "PRIVATE",
          "customerRiskCategory": "MEDIUM"}, actor=actor)


def verify_kyc(cp_id):
    fill_min_profile(cp_id)
    st, v = call("POST", f"/counterparty/api/counterparties/{cp_id}/kyc/verify",
                 actor="compliance.officer")
    return must(st, v, "kyc verify")


def get_cp(cp_id):
    st, c = call("GET", f"/counterparty/api/counterparties/{cp_id}")
    return must(st, c, "get counterparty")


def close_cp(cp_id, reason, actor="rm.user"):
    st, c = call("POST", f"/counterparty/api/counterparties/{cp_id}/close", {"reason": reason},
                 actor=actor)
    return must(st, c, "close counterparty")


def make_app(cp, amount=48_000_000):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": cp["segment"],
        "facilityType": "TERM_LOAN", "requestedAmount": amount, "currency": "INR",
        "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": amount, "secured": True}, actor="rm.user")
    return must(st, app, "create application")


# ---- the application status is DERIVED, never typed (P0-2c, LIFECYCLE-PLAN §7.3) ----------------------
# The fixtures reach PENDING_APPROVAL / APPROVED through the REAL acts — a route on a rated, priced deal,
# then a decide as the route's own required authority (committee-aware) — and WITHDRAWN through the one
# status a person may still type: a HUMAN holding application-withdraw. Each derived status is asserted.
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}


def committee_members(authority, router, quorum):
    """`quorum` distinct seeded members holding `authority`'s rank (ACTOR_ROLE), never the router."""
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + \
        ["cro", "credit.committee", "credit.officer.bot", "demo.user"]
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def app_status(ref):
    st, a = call("GET", f"/origination/api/applications/{ref}")
    return must(st, a, f"read application {ref}")


def route_deal(ref):
    """The REAL route (credit.ops): the status is then DERIVED PENDING_APPROVAL from that decision."""
    st, d = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    d = must(st, d, f"route {ref}")
    a = app_status(ref)
    check(f"{ref}: the ROUTE derives PENDING_APPROVAL (basis LIFECYCLE, statusDecisionId #{d.get('id')}) — never typed",
          d.get("status") == "PENDING_APPROVAL" and a.get("status") == "PENDING_APPROVAL"
          and a.get("statusBasis") == "LIFECYCLE" and a.get("statusDecisionId") == d.get("id"),
          f"{d.get('status')} {a.get('status')} {a.get('statusBasis')} #{a.get('statusDecisionId')}")
    return d


def approve_deal(ref):
    """Decide the routed deal APPROVE the way its route requires: the route's own authority as the role; one
    named decider on a single-signatory tier, else one vote from each of quorumRequired distinct members."""
    st, d = call("GET", f"/decision/api/decisions/{ref}")
    d = must(st, d, f"read decision {ref}")
    body = {"outcome": "APPROVE", "role": d.get("requiredAuthority"),
            "rationale": "Within delegation (counterparty lifecycle fixture)."}
    if not d.get("committeeMode"):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="credit.officer")
    else:
        out = d
        for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
            st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
            if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
                break
    out = must(st, out, f"decide {ref}")
    a = app_status(ref)
    check(f"{ref}: DECIDED APPROVE as {d.get('requiredAuthority')} derives APPROVED (basis LIFECYCLE, "
          f"statusDecisionId #{out.get('id')}) — never typed",
          out.get("status") == "DECIDED" and out.get("outcome") == "APPROVE"
          and a.get("status") == "APPROVED" and a.get("statusBasis") == "LIFECYCLE"
          and a.get("statusDecisionId") == out.get("id"),
          f"{out.get('status')}/{out.get('outcome')} {a.get('status')} {a.get('statusBasis')} "
          f"#{a.get('statusDecisionId')}")
    return out


def withdraw_deal(ref, actor="rm.user"):
    """WITHDRAWN is the one status a person may type (WITHDRAW_ONLY): a HUMAN holding application-withdraw
    (RM / RM_HEAD / CREDIT_OPS). Withdrawing a PENDING deal also closes its pending decision post-commit."""
    st, a = call("PATCH", f"/origination/api/applications/{ref}/status", {"status": "WITHDRAWN"}, actor=actor)
    a = must(st, a, f"withdraw {ref} ({actor})")
    check(f"{ref}: WITHDRAWN by {actor} (a person holding application-withdraw), attributed to them",
          a.get("status") == "WITHDRAWN" and a.get("statusAttributedTo") == actor,
          f"{a.get('status')} {a.get('statusAttributedTo')} {a.get('statusBasis')}")
    return a


# The spread payload, taken VERBATIM from the proven fixture (scripts/e2e_rating_validity.py).
# Every figure is a provenanced CELL under a canonical taxonomy key and `currency` is MANDATORY per
# period — origination 400s a period with no currency before spreading anything.
def line(v):
    return {"value": v, "sourceDocument": "audited_financials.pdf", "sourcePage": "P12",
            "coordinates": "tbl1", "confidence": 0.97}


def per(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(dep), "INTEREST_EXPENSE": line(intexp), "TAX": line(tax),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SPREAD = {"periods": [
    per("FY2025", 5.4e9, 3.4e9, 0.95e9, 0.21e9, 0.18e9, 0.13e9,
        6.4e9, 2.7e9, 0.5e9, 1.5e9, 0.5e9, 1.9e9, 0.2e9, 2.8e9, 0.95e9),
    per("FY2024", 5.0e9, 3.2e9, 0.90e9, 0.20e9, 0.19e9, 0.11e9,
        6.0e9, 2.5e9, 0.42e9, 1.5e9, 0.5e9, 2.0e9, 0.2e9, 2.5e9, 0.88e9)]}


def rate_and_price(ref):
    """Drive a deal to a confirmed rating + booked capital + pricing, so the invariants have a subject."""
    st, sp = call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user")
    must(st, sp, "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         "spread confirm")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"),
         "rating confirm")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")


def risk_snapshot(ref):
    """READ (never re-POST) the authoritative figures — a re-POST would recompute them."""
    st, s = call("GET", f"/risk/api/risk/{ref}")
    s = must(st, s, "risk summary")
    r, c, p = s.get("rating") or {}, s.get("capital") or {}, s.get("pricing") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"), "pd": r.get("pd"),
            "lgd": r.get("lgd"), "ead": r.get("ead"), "ratingSegment": r.get("segment"),
            "rwa": c.get("rwa"), "capitalRequired": c.get("capitalRequired"),
            "appliedRiskWeight": c.get("appliedRiskWeight"),
            "recommendedRate": p.get("recommendedRate"), "raroc": p.get("raroc")}


def lifecycle(cp_id):
    st, h = call("GET", f"/counterparty/api/counterparties/{cp_id}/lifecycle")
    return must(st, h, "lifecycle history")


def new_business(cp_id):
    st, e = call("GET", f"/counterparty/api/counterparties/{cp_id}/lifecycle/new-business")
    return must(st, e, "new-business eligibility")


def propose(cp_id, to_segment, reason, actor="rm.user"):
    return call("POST", f"/counterparty/api/counterparties/{cp_id}/lifecycle/segment/reclassify",
                {"toSegment": to_segment, "reason": reason}, actor=actor)


def decide(cp_id, reclass_id, verb, note, actor):
    return call("POST", f"/counterparty/api/counterparties/{cp_id}"
                        f"/lifecycle/segment/reclassify/{reclass_id}/{verb}", {"note": note},
                actor=actor)


def relend(cp_id, reason, actor, note=None, override=False, justification=None):
    body = {"reason": reason, "note": note, "overrideClosureBlock": override,
            "overrideJustification": justification}
    return call("POST", f"/counterparty/api/counterparties/{cp_id}/lifecycle/relend", body,
                actor=actor)


def flags_for_app(app_ref, status=None):
    q = f"?applicationRef={app_ref}" + (f"&status={status}" if status else "")
    st, f = call("GET", f"/counterparty/api/rerate-flags{q}")
    return must(st, f, "rerate flags")


def flag_pairs(app_ref):
    return sorted((f["flagType"], f["status"]) for f in flags_for_app(app_ref))


def trail(reference):
    st, t = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={reference}")
    return t if isinstance(t, list) else []


def events_of(reference, event_type):
    return [e for e in trail(reference) if e.get("eventType") == event_type]


def submit_master(mtype, key, payload):
    st, rec = call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "payload": payload},
                   actor=MASTER_MAKER)
    rec = must(st, rec, f"submit {mtype}/{key}")
    st, ap = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=MASTER_CHECKER)
    return must(st, ap, f"approve {mtype}/{key}")


# The SHIPPED RELEND_POLICY payload, mirrored so this suite can amend exactly ONE field and put it
# back. Keeping the whole payload explicit is the point: the rule is DATA, and the test edits data.
RELEND_KEYWORDS = {
    "FRAUD": ["fraud", "fraudulent", "forgery", "misrepresentation", "falsified"],
    "NEGATIVE_LIST": ["negative list", "negative-list", "blacklist", "debarred"],
    "SANCTIONS": ["sanctions", "sanctioned", "ofac", "sdn list", "specially designated national",
                  "embargo"],
    "WILFUL_DEFAULT": ["wilful default", "willful default", "wilful defaulter", "willful defaulter"],
    "REGULATORY_DIRECTIVE": ["regulatory directive", "regulator direction", "supervisory direction",
                             "cease and desist"],
    "COMMERCIAL_EXIT": ["relationship exit", "commercial exit", "voluntary exit", "dormant",
                        "low profitability", "de-marketed"],
    "REPAID_IN_FULL": ["repaid in full", "closed on maturity", "facility matured", "fully repaid"],
}
FORBIDDEN_ALL = ["FRAUD", "NEGATIVE_LIST", "SANCTIONS", "WILFUL_DEFAULT", "REGULATORY_DIRECTIVE"]


def relend_policy(forbidden):
    return {"label": "Relending to a closed obligor (e2e)",
            "reopenableLifecycleStatuses": ["CLOSED"],
            "forbiddenClosureCategories": forbidden,
            "closureCategoryKeywords": RELEND_KEYWORDS,
            "uncategorisedClosureReopenable": False,
            "requireKycVerified": True,
            "requireReKycCurrent": True,
            "requireProfileComplete": True,
            "requireCloserDistinctFromReopener": True,
            "approverRoles": ["CREDIT_OFFICER", "CREDIT_HEAD", "RISK_OFFICER", "CRO",
                              "CREDIT_COMMITTEE", "RM_HEAD"],
            "overrideAuthorityRoles": ["CRO", "CREDIT_COMMITTEE"]}


# ============================================================ 1. the masters are data
print("== 1. The two governance masters are shipped as DATA (no code branch) ==")
st, srp = call("GET", "/config/api/masters/SEGMENT_RECLASS_POLICY/DEFAULT")
srp = must(st, srp, "SEGMENT_RECLASS_POLICY seeded")
check("SEGMENT_RECLASS_POLICY ACTIVE, with the refusal rule and the flag types as payload",
      srp.get("status") == "ACTIVE"
      and srp["payload"].get("blockingApplicationStatuses") == ["PENDING_APPROVAL"]
      and "APPROVED" in srp["payload"].get("reviewApplicationStatuses", [])
      and sorted(srp["payload"].get("rerateFlagTypes", [])) == ["RE_RATE", "RE_SPREAD"]
      and "CREDIT_OFFICER" in srp["payload"].get("approverRoles", []), str(srp.get("payload")))
st, rlp = call("GET", "/config/api/masters/RELEND_POLICY/DEFAULT")
rlp = must(st, rlp, "RELEND_POLICY seeded")
check("RELEND_POLICY ACTIVE, forbids relending to a FRAUD closure, and names an override authority",
      rlp.get("status") == "ACTIVE"
      and "FRAUD" in rlp["payload"].get("forbiddenClosureCategories", [])
      and "fraud" in rlp["payload"].get("closureCategoryKeywords", {}).get("FRAUD", [])
      and rlp["payload"].get("overrideAuthorityRoles") == ["CRO", "CREDIT_COMMITTEE"],
      str(rlp.get("payload")))
check("the shipped keyword list does NOT carry the bare 'sdn' abbreviation "
      "(it collides with the company suffix 'Sdn Bhd')",
      "sdn" not in rlp["payload"]["closureCategoryKeywords"].get("SANCTIONS", []),
      str(rlp["payload"]["closureCategoryKeywords"].get("SANCTIONS")))
check("all FOUR deal-status lists are shipped, and the engine reads every one of them — a key that "
      "is seeded but never read is a silent no-op for the admin who edits it",
      {"DRAFT", "INTAKE", "SPREADING", "PRICING"}
      <= set(srp["payload"].get("rerateApplicationStatuses", []))
      and srp["payload"].get("ignoredApplicationStatuses") == ["DECLINED", "WITHDRAWN"]
      and srp["payload"].get("requireDealBookVisibility") is True,
      str(srp.get("payload")))
check("who may APPROVE a reclassification and who may CLEAR the flags it raises are SEPARATE "
      "config lists — the analyst who re-runs the scorecard is the natural clearer",
      "ANALYST" in srp["payload"].get("flagClearRoles", [])
      and "ANALYST" not in srp["payload"].get("approverRoles", [])
      and "COMPLIANCE" not in srp["payload"].get("flagClearRoles", []),
      str(srp["payload"].get("flagClearRoles")))
check("the three freshness preconditions are each their OWN knob — relaxing CDD sign-off must not "
      "leave the overdue-re-KYC leg unrelaxable",
      rlp["payload"].get("requireKycVerified") is True
      and rlp["payload"].get("requireReKycCurrent") is True
      and rlp["payload"].get("requireProfileComplete") is True, str(rlp.get("payload")))


# ============================================================ 2. setup
print("\n== 2. Setup: an ACTIVE obligor with a rated, capitalised, priced deal ==")
cp = make_cp("RECLASS")
cp_id = cp["id"]
verify_kyc(cp_id)
check("obligor starts ACTIVE / MID_CORPORATE",
      get_cp(cp_id)["lifecycleStatus"] == "ACTIVE" and get_cp(cp_id)["segment"] == "MID_CORPORATE",
      str(get_cp(cp_id).get("segment")))

app_a = make_app(cp)                                  # in-flight -> RE_RATE + RE_SPREAD
ref_a = app_a["reference"]
rate_and_price(ref_a)
BASELINE = risk_snapshot(ref_a)
check("baseline rating / capital / pricing of record captured",
      BASELINE["modelGrade"] and BASELINE["rwa"] and BASELINE["recommendedRate"], str(BASELINE))
check("the rating carries the segment it was produced under",
      BASELINE["ratingSegment"] == "MID_CORPORATE", str(BASELINE.get("ratingSegment")))

ref_b = make_app(cp, amount=200_000_000)["reference"]  # already DECIDED -> REVIEW only
rate_and_price(ref_b)                                  # a rated, priced deal ...
route_deal(ref_b)                                      # ... routed through DoA ...
approve_deal(ref_b)                                    # ... and DECIDED APPROVE: status derived APPROVED
ref_c = make_app(cp, amount=50_000_000)["reference"]   # at the human approval gate -> BLOCKS
rate_and_price(ref_c)
dec_c = route_deal(ref_c)                              # ROUTED: status derived PENDING_APPROVAL

elig = new_business(cp_id)
check("an ACTIVE, KYC-verified obligor is eligible for new business",
      elig["eligible"] is True and elig["blockers"] == [] and elig["relendRequired"] is False,
      str(elig))


# ============================================================ 3. the refusal rule
print("\n== 3. Reclassification is REFUSED (409) while a deal sits at the human approval gate ==")
st, blocked = propose(cp_id, "LARGE_CORPORATE", "turnover crossed the LC threshold")
check("proposal refused with 409 while a deal is PENDING_APPROVAL", st == 409, f"{st} {blocked}")
check("the refusal names the deal, its status and the CONFIG key that refused",
      ref_c in msg(blocked) and "PENDING_APPROVAL" in msg(blocked)
      and "blockingApplicationStatuses" in msg(blocked), msg(blocked))
st, none_yet = call("GET", f"/counterparty/api/counterparties/{cp_id}"
                           "/lifecycle/segment/reclassifications")
check("the refused proposal changed nothing and persisted nothing",
      get_cp(cp_id)["segment"] == "MID_CORPORATE" and must(st, none_yet, "list") == [],
      f"{get_cp(cp_id).get('segment')} {none_yet}")
withdraw_deal(ref_c)               # terminal -> IGNORED, so the block lifts (rm.user holds application-withdraw)
st, dc = call("GET", f"/decision/api/decisions/{ref_c}")
check("the withdrawal moves the APPLICATION only: the routed decision row itself is unchanged (decision-service "
      "closes its approval queue row post-commit, never rewrites the decision)",
      st == 200 and isinstance(dc, dict) and dc.get("id") == dec_c.get("id")
      and dc.get("status") == "PENDING_APPROVAL" and app_status(ref_c).get("status") == "WITHDRAWN",
      f"{st} {(dc or {}).get('status') if isinstance(dc, dict) else dc}")


# ============================================================ 4. maker-checker
print("\n== 4. Maker-checker: self-approval 403, config-driven approver role, reject path ==")
st, p0 = propose(cp_id, "SME", "provisional SME re-tag pending review")
p0 = must(st, p0, "propose (to be rejected)")
check("the proposal is PROPOSED and records both segments, the reason and the maker",
      p0["status"] == "PROPOSED" and p0["fromSegment"] == "MID_CORPORATE"
      and p0["toSegment"] == "SME" and p0["proposedBy"] == "rm.user"
      and "provisional SME" in p0["reason"], str(p0))
check("the impact assessment classifies every deal deterministically from config",
      {d["applicationRef"]: d["impact"] for d in p0["affectedDeals"]}
      == {ref_a: "RERATE", ref_b: "REVIEW", ref_c: "IGNORE"}, str(p0.get("affectedDeals")))
check("the deal book was readable, so approval will not be fail-closed",
      p0["dealBookVisibility"] == "LIVE", str(p0.get("dealBookVisibility")))
check("the advisory profile-policy impact is computed for the TARGET segment",
      p0["profileImpact"].get("targetSegment") == "SME"
      and p0["profileImpact"].get("currentSegment") == "MID_CORPORATE", str(p0.get("profileImpact")))

st, _second = propose(cp_id, "TRADE_FINANCE", "second proposal")
check("only one reclassification may be in flight at a time (409)", st == 409, f"{st}")

st, self_ap = decide(cp_id, p0["id"], "approve", "mine", "rm.user")
check("the proposer cannot approve their own reclassification (SoD, 403)", st == 403, f"{st}")
check("the 403 is a segregation-of-duties refusal, not a role refusal",
      "Segregation of duties" in msg(self_ap) and "rm.user" in msg(self_ap), msg(self_ap))
st, wrong_role = decide(cp_id, p0["id"], "approve", "ok", "rm.head")
check("an actor outside the CONFIG approverRoles cannot approve (403)", st == 403, f"{st}")
check("the role refusal cites the policy master's approverRoles",
      "approverRoles" in msg(wrong_role) and "RM_HEAD" in msg(wrong_role), msg(wrong_role))

st, rejected = decide(cp_id, p0["id"], "reject",
                      "SME re-tag not supported by the FY24 turnover", "credit.officer")
rejected = must(st, rejected, "reject")
check("reject is recorded against a DIFFERENT named human",
      rejected["status"] == "REJECTED" and rejected["decidedBy"] == "credit.officer", str(rejected))
check("a rejected reclassification leaves the segment untouched",
      get_cp(cp_id)["segment"] == "MID_CORPORATE", str(get_cp(cp_id).get("segment")))
st, _re = decide(cp_id, p0["id"], "approve", None, "cro")
check("a decided proposal cannot be decided again (409)", st == 409, f"{st}")


# ============================================================ 5. approval + history
print("\n== 5. Approval moves the segment and writes a lifecycle-history row ==")
st, bad_seg = propose(cp_id, "MEGA_CORPORATE", "not a real segment")
check("an unknown target segment is refused 400 (validated against CODE_VALUE/SEGMENT)",
      st == 400 and "MEGA_CORPORATE" in msg(bad_seg), f"{st} {msg(bad_seg)}")
st, _same = propose(cp_id, "MID_CORPORATE", "no-op")
check("reclassifying to the current segment is refused (409)", st == 409, f"{st}")
st, _blank = propose(cp_id, "LARGE_CORPORATE", "")
check("a reclassification reason is mandatory (400)", st == 400, f"{st}")

st, prop = propose(cp_id, "LARGE_CORPORATE",
                   "FY24 turnover INR 5,000cr crosses the large-corporate threshold")
prop = must(st, prop, "propose (to be approved)")
st, approved = decide(cp_id, prop["id"], "approve",
                      "verified against audited FY24 financials", "credit.officer")
approved = must(st, approved, "approve")
check("approved by a different named human, with the maker recorded",
      approved["status"] == "APPROVED" and approved["decidedBy"] == "credit.officer"
      and approved["proposedBy"] == "rm.user", str(approved))
check("the segment actually moved", get_cp(cp_id)["segment"] == "LARGE_CORPORATE",
      str(get_cp(cp_id).get("segment")))

hist = lifecycle(cp_id)
appr_ev = [e for e in hist["events"] if e["eventType"] == "SEGMENT_RECLASS_APPROVED"]
prop_ev = [e for e in hist["events"] if e["eventType"] == "SEGMENT_RECLASS_PROPOSED"]
rej_ev = [e for e in hist["events"] if e["eventType"] == "SEGMENT_RECLASS_REJECTED"]
check("a lifecycle-history row records BOTH values, the reason and the approver",
      len(appr_ev) == 1 and appr_ev[0]["fromValue"] == "MID_CORPORATE"
      and appr_ev[0]["toValue"] == "LARGE_CORPORATE" and appr_ev[0]["actor"] == "credit.officer"
      and "large-corporate threshold" in (appr_ev[0]["reason"] or ""), str(appr_ev))
check("the proposal and the rejection are on the history too — a trail, not just an audit grep",
      len(prop_ev) == 2 and len(rej_ev) == 1
      and all(e["source"] == "PERSISTED" for e in prop_ev + rej_ev),
      f"proposed={len(prop_ev)} rejected={len(rej_ev)}")
check("the history also carries the creation event recovered from the audit trail",
      any(e["source"] == "AUDIT_TRAIL" and e["eventType"] == "COUNTERPARTY_CREATED"
          for e in hist["events"]), str([e["eventType"] for e in hist["events"]]))
check("SEGMENT_RECLASS_APPROVED stamped by a named HUMAN (never AI/SYSTEM)",
      any(e.get("actorType") == "HUMAN" and e.get("actor") == "credit.officer"
          for e in events_of(cp["reference"], "SEGMENT_RECLASS_APPROVED")),
      str([(e.get("actor"), e.get("actorType"))
           for e in events_of(cp["reference"], "SEGMENT_RECLASS_APPROVED")]))
check("the audit detail asserts on the record that no authoritative figure was changed",
      any(e.get("detail", {}).get("authoritativeFiguresChanged") is False
          for e in events_of(cp["reference"], "SEGMENT_RECLASS_APPROVED")),
      str([e.get("detail") for e in events_of(cp["reference"], "SEGMENT_RECLASS_APPROVED")]))


# ============================================================ 6. THE INVARIANT
print("\n== 6. THE INVARIANT: the authoritative rating is UNCHANGED; the flag is raised instead ==")
after = risk_snapshot(ref_a)
check("modelGrade byte-identical after reclassification",
      after["modelGrade"] == BASELINE["modelGrade"],
      f"{BASELINE['modelGrade']} -> {after['modelGrade']}")
check("finalGrade byte-identical after reclassification",
      after["finalGrade"] == BASELINE["finalGrade"],
      f"{BASELINE['finalGrade']} -> {after['finalGrade']}")
check("PD byte-identical after reclassification", after["pd"] == BASELINE["pd"],
      f"{BASELINE['pd']} -> {after['pd']}")
check("LGD and EAD byte-identical after reclassification",
      after["lgd"] == BASELINE["lgd"] and after["ead"] == BASELINE["ead"], str(after))
check("the rating of record still carries the SUPERSEDED segment — proof it was not re-derived",
      after["ratingSegment"] == "MID_CORPORATE" and get_cp(cp_id)["segment"] == "LARGE_CORPORATE",
      str(after.get("ratingSegment")))

fa = flags_for_app(ref_a)
check("the in-flight deal is FLAGGED RE_RATE + RE_SPREAD (not re-graded)",
      sorted(f["flagType"] for f in fa) == ["RE_RATE", "RE_SPREAD"]
      and all(f["status"] == "OPEN" for f in fa), str([(f["flagType"], f["status"]) for f in fa]))
check("each flag records the segment move, the reclassification and the raiser",
      all(f["fromSegment"] == "MID_CORPORATE" and f["toSegment"] == "LARGE_CORPORATE"
          and f["reclassificationId"] == prop["id"] and f["raisedBy"] == "credit.officer"
          for f in fa), str(fa))
check("the already-DECIDED deal gets REVIEW only — its approved rating of record stands",
      [f["flagType"] for f in flags_for_app(ref_b)] == ["REVIEW"], str(flags_for_app(ref_b)))
check("a WITHDRAWN (terminal) deal is not flagged at all", flags_for_app(ref_c) == [],
      str(flags_for_app(ref_c)))
check("the approval reports the flag count it raised", approved["flagsRaised"] == 3,
      str(approved.get("flagsRaised")))

st, cp_flags = call("GET", f"/counterparty/api/counterparties/{cp_id}/lifecycle/rerate-flags")
check("the flags are visible per-counterparty through the API",
      st == 200 and len(cp_flags) == 3, f"{st} {len(cp_flags or [])}")
st, open_only = call("GET", "/counterparty/api/rerate-flags?status=OPEN")
open_only = must(st, open_only, "open flags")
check("the cross-counterparty flag read (the surface risk/origination consult) filters by status",
      all(f["status"] == "OPEN" for f in open_only)
      and {ref_a, ref_b} <= {f["applicationRef"] for f in open_only}, str(len(open_only)))
check("open flags surface as ADVISORIES on the lifecycle read, never as new-business blockers",
      len(lifecycle(cp_id)["openFlags"]) == 3 and new_business(cp_id)["eligible"] is True
      and any("re-rate" in a for a in new_business(cp_id)["advisories"]),
      str(new_business(cp_id).get("advisories")))
check("RERATE_FLAG_RAISED stamped by SYSTEM (deterministic), never AI",
      events_of(cp["reference"], "RERATE_FLAG_RAISED")
      and all(e.get("actorType") == "SYSTEM"
              for e in events_of(cp["reference"], "RERATE_FLAG_RAISED")),
      str([e.get("actorType") for e in events_of(cp["reference"], "RERATE_FLAG_RAISED")]))


# ============================================================ 7. clearing a flag
print("\n== 7. A flag is cleared only by a named human, with a note, once — and NOT by the "
      "approver who raised it ==")
target = next(f for f in fa if f["flagType"] == "RE_RATE")
st, _nn = call("POST", f"/counterparty/api/rerate-flags/{target['id']}/clear", {"note": ""},
               actor="analyst.user")
check("clearing a flag requires a note (400)", st == 400, f"{st}")
# The flag is this unit's ONLY mitigation for a stale rating basis: the reclassification
# deliberately leaves the authoritative rating alone. If the approver whose decision raised the
# flag could also clear it, the control would collapse into a row that gets tidied away.
st, self_clear = call("POST", f"/counterparty/api/rerate-flags/{target['id']}/clear",
                      {"note": "I approved it, so I'll close it"}, actor="credit.officer")
check("the human whose approval RAISED the flag cannot clear it (SoD, 403)", st == 403,
      f"{st} {self_clear}")
check("the 403 says clearing asserts the deal was actually re-run",
      "Segregation of duties" in msg(self_clear) and "re-rated" in msg(self_clear),
      msg(self_clear))
st, wrong_clearer = call("POST", f"/counterparty/api/rerate-flags/{target['id']}/clear",
                         {"note": "compliance closing it out"}, actor="compliance.officer")
check("an actor outside SEGMENT_RECLASS_POLICY.flagClearRoles cannot clear it (403)", st == 403,
      f"{st} {wrong_clearer}")
check("the role refusal names the flagClearRoles key, not approverRoles",
      "flagClearRoles" in msg(wrong_clearer) and "COMPLIANCE" in msg(wrong_clearer),
      msg(wrong_clearer))
check("neither refusal cleared the flag",
      next(f for f in flags_for_app(ref_a) if f["id"] == target["id"])["status"] == "OPEN",
      str(flag_pairs(ref_a)))
st, cleared = call("POST", f"/counterparty/api/rerate-flags/{target['id']}/clear",
                   {"note": "re-rated under the LARGE_CORPORATE scorecard; grade re-confirmed"},
                   actor="analyst.user")
cleared = must(st, cleared, "clear flag")
check("the flag is CLEARED and names the human who cleared it",
      cleared["status"] == "CLEARED" and cleared["clearedBy"] == "analyst.user"
      and cleared["clearedAt"], str(cleared))
st, _again = call("POST", f"/counterparty/api/rerate-flags/{target['id']}/clear",
                  {"note": "again"}, actor="analyst.user")
check("a cleared flag cannot be cleared twice (409)", st == 409, f"{st}")
check("RERATE_FLAG_CLEARED stamped by a named HUMAN",
      any(e.get("actorType") == "HUMAN"
          for e in events_of(cp["reference"], "RERATE_FLAG_CLEARED")), "")


# ============================================================ 8. chained reclassification
print("\n== 8. A CHAINED reclassification RE-POINTS an open flag instead of silently raising none ==")
st, prop2 = propose(cp_id, "SME", "restructured group; FY25 turnover falls back to SME")
prop2 = must(st, prop2, "propose second move")
st, approved2 = decide(cp_id, prop2["id"], "approve", "second move approved", "cro")
approved2 = must(st, approved2, "approve second move")
check("the second move is applied by a distinct approver in the CONFIG approverRoles",
      approved2["status"] == "APPROVED" and approved2["decidedBy"] == "cro"
      and get_cp(cp_id)["segment"] == "SME", str(get_cp(cp_id).get("segment")))
check("the second approval raised/re-pointed 3 flags — NOT zero",
      approved2["flagsRaised"] == 3, str(approved2.get("flagsRaised")))
fa2 = flags_for_app(ref_a)
spread_flag = next(f for f in fa2 if f["flagType"] == "RE_SPREAD")
check("the STILL-OPEN RE_SPREAD flag now names the NEWEST target segment",
      spread_flag["toSegment"] == "SME" and spread_flag["reclassificationId"] == prop2["id"]
      and spread_flag["status"] == "OPEN", str(spread_flag))
check("...while preserving the segment the deal was last rated under, so the whole "
      "MID_CORPORATE -> SME staleness span stays visible",
      spread_flag["fromSegment"] == "MID_CORPORATE", str(spread_flag.get("fromSegment")))
new_rerate = [f for f in fa2 if f["flagType"] == "RE_RATE" and f["status"] == "OPEN"]
check("the CLEARED RE_RATE flag was not resurrected — a FRESH one opens from LARGE_CORPORATE",
      len(new_rerate) == 1 and new_rerate[0]["fromSegment"] == "LARGE_CORPORATE"
      and new_rerate[0]["toSegment"] == "SME", str(new_rerate))
check("a re-pointed flag is audited distinctly from a newly raised one",
      any(e.get("actorType") == "SYSTEM" and e.get("detail", {}).get("refreshed") is True
          for e in events_of(cp["reference"], "RERATE_FLAG_REFRESHED")),
      str(events_of(cp["reference"], "RERATE_FLAG_REFRESHED")))
# The clear-SoD has to FOLLOW the re-point. raisedBy deliberately still names the FIRST approver
# (who/when the staleness first arose); the human who now asserts it is the approver of the
# reclassification the flag currently points at. Segregating against raisedBy would refuse the
# wrong human and admit the right one. Asserted read-only — no flag is cleared here.
st, moved_sod = call("POST", f"/counterparty/api/rerate-flags/{spread_flag['id']}/clear",
                     {"note": "re-spread under the SME chart of accounts"}, actor="cro")
check("after the re-point the clear-SoD follows the flag: the approver of the SECOND "
      "reclassification cannot clear what their own approval put on the deal",
      st == 403 and spread_flag["raisedBy"] == "credit.officer",
      f"{st} raisedBy={spread_flag.get('raisedBy')} {msg(moved_sod)}")
check("...and the refused clear left the flag OPEN",
      next(f for f in flags_for_app(ref_a) if f["id"] == spread_flag["id"])["status"] == "OPEN",
      str(flag_pairs(ref_a)))
mid = risk_snapshot(ref_a)
check("two reclassifications later the authoritative rating is STILL byte-identical",
      mid == BASELINE, f"{BASELINE} -> {mid}")


# ============================================================ 9. CLOSED blocks new business
print("\n== 9. A CLOSED obligor is refused for new business until it is relent to ==")
cp2 = make_cp("RELEND")
cp2_id = cp2["id"]
verify_kyc(cp2_id)
check("before closure the obligor is eligible for new business",
      new_business(cp2_id)["eligible"] is True, str(new_business(cp2_id)))
closed = close_cp(cp2_id, "relationship exit — dormant book, no utilisation for 8 quarters")
check("the relationship is CLOSED", closed["lifecycleStatus"] == "CLOSED",
      str(closed.get("lifecycleStatus")))

e2 = new_business(cp2_id)
check("the gate reports a CLOSED obligor as NOT eligible for new business",
      e2["eligible"] is False and any("lifecycleStatus=CLOSED" in b for b in e2["blockers"]), str(e2))
check("the gate says a relend is required and, for this closure category, permitted",
      e2["relendRequired"] is True and e2["relendable"] is True, str(e2))
check("the closure is categorised from CONFIG keywords and names the closer",
      e2["closure"]["category"] == "COMMERCIAL_EXIT" and e2["closure"]["closedBy"] == "rm.user"
      and e2["closure"]["reopenForbidden"] is False
      and "dormant book" in (e2["closure"]["closeReason"] or ""), str(e2.get("closure")))
st, no_reclass = propose(cp2_id, "SME", "cannot touch a closed relationship")
check("every new-business act counterparty-service OWNS is refused on a CLOSED obligor (409)",
      st == 409, f"{st}")
check("the refusal points at the relend transition", "relend" in msg(no_reclass).lower(),
      msg(no_reclass))


# ============================================================ 10. relending is gated
print("\n== 10. Relending is gated, audited and names the human ==")
st, self_reopen = relend(cp2_id, "borrower returned with a new capex mandate", "rm.user")
check("the human who CLOSED the relationship cannot reopen it (SoD, 403)", st == 403, f"{st}")
check("the SoD message says exactly that",
      "Segregation of duties" in msg(self_reopen) and "reopen" in msg(self_reopen).lower(),
      msg(self_reopen))
st, wrong = relend(cp2_id, "compliance has no mandate to re-open a book", "compliance.officer")
check("an actor outside the CONFIG approverRoles cannot relend (403)", st == 403, f"{st}")
st, noreason = relend(cp2_id, "", "credit.officer")
check("a relending reason is mandatory (400)", st == 400, f"{st}")

st, reopened = relend(cp2_id, "borrower returned with a new INR 300cr capex mandate",
                      "credit.officer", note="KYC current; account conduct reviewed")
reopened = must(st, reopened, "relend")
check("the obligor is ACTIVE again", reopened["lifecycleStatus"] == "ACTIVE",
      str(reopened.get("lifecycleStatus")))
cp2_now = get_cp(cp2_id)
check("the record itself names the human who reopened it, when, and why",
      cp2_now["reopenedBy"] == "credit.officer" and cp2_now["reopenedAt"]
      and "capex mandate" in (cp2_now["reopenReason"] or ""), str(cp2_now.get("reopenedBy")))
check("relending did NOT become a second path to OBLIGOR status — recordType is untouched",
      cp2_now["recordType"] == "OBLIGOR", str(cp2_now.get("recordType")))
reopen_ev = [e for e in reopened["events"] if e["eventType"] == "COUNTERPARTY_REOPENED"]
check("a lifecycle-history row records CLOSED -> ACTIVE, the reason, the actor and the category",
      len(reopen_ev) == 1 and reopen_ev[0]["fromValue"] == "CLOSED"
      and reopen_ev[0]["toValue"] == "ACTIVE" and reopen_ev[0]["actor"] == "credit.officer"
      and reopen_ev[0]["detail"].get("closureCategory") == "COMMERCIAL_EXIT"
      and reopen_ev[0]["detail"].get("closureBlockOverridden") is False, str(reopen_ev))
check("the closure itself is on the history, recovered from the audit trail",
      any(e["eventType"] == "COUNTERPARTY_CLOSED" and e["source"] == "AUDIT_TRAIL"
          for e in reopened["events"]), str([e["eventType"] for e in reopened["events"]]))
check("COUNTERPARTY_REOPENED stamped by a named HUMAN",
      any(e.get("actorType") == "HUMAN" and e.get("actor") == "credit.officer"
          for e in events_of(cp2["reference"], "COUNTERPARTY_REOPENED")), "")
check("the reopened obligor is eligible for new business again",
      new_business(cp2_id)["eligible"] is True
      and new_business(cp2_id)["relendRequired"] is False, str(new_business(cp2_id)))
st, _twice = relend(cp2_id, "already open", "credit.officer")
check("relending an already-ACTIVE obligor is refused (409)", st == 409, f"{st}")
st, ok_reclass = propose(cp2_id, "SME", "post-reopen re-tag")
check("the counterparty-owned new-business act is permitted once reopened", st == 200,
      f"{st} {ok_reclass}")


# ============================================================ 11. forbidden closures
print("\n== 11. A closure reason that forbids reopening is refused FROM CONFIG ==")
cp3 = make_cp("FRAUDCLOSE")
cp3_id = cp3["id"]
verify_kyc(cp3_id)
close_cp(cp3_id, "exit following confirmed fraud in trade documentation")
e3 = new_business(cp3_id)
check("the fraud closure is categorised FRAUD and marked not-relendable",
      e3["closure"]["category"] == "FRAUD" and e3["closure"]["reopenForbidden"] is True
      and e3["relendable"] is False, str(e3.get("closure")))
st, fraud_block = relend(cp3_id, "RM believes the matter is settled", "credit.officer")
check("relending to a FRAUD-closed obligor is refused (409)", st == 409, f"{st}")
check("the refusal cites the CONFIG list, not a hardcoded rule",
      "FRAUD" in msg(fraud_block) and "forbiddenClosureCategories" in msg(fraud_block),
      msg(fraud_block))
check("and it names the override authority as the way out",
      "CRO" in msg(fraud_block) and "overrideClosureBlock" in msg(fraud_block), msg(fraud_block))
check("the refused relend left the obligor CLOSED and unreopened",
      get_cp(cp3_id)["lifecycleStatus"] == "CLOSED" and get_cp(cp3_id)["reopenedBy"] is None,
      str(get_cp(cp3_id).get("lifecycleStatus")))

# Keyword classification of free text is a heuristic, so the block has a named-human way out —
# narrower than the approver list and requiring a justification.
st, not_authorised = relend(cp3_id, "matter settled", "credit.officer", override=True,
                            justification="RM says it is fine")
check("an actor outside overrideAuthorityRoles cannot pass the block even with the flag set (403)",
      st == 403, f"{st}")
check("the refusal cites RELEND_POLICY.overrideAuthorityRoles",
      "overrideAuthorityRoles" in msg(not_authorised) and "CREDIT_OFFICER" in msg(not_authorised),
      msg(not_authorised))
st, no_just = relend(cp3_id, "matter settled", "cro", override=True)
check("an override with no justification is refused (400) — it is the only record of why", st == 400,
      f"{st}")
st, overridden = relend(cp3_id, "board-approved re-engagement after independent review", "cro",
                        override=True,
                        justification="closure text mentioned a fraud investigation that closed "
                                      "with no adverse finding; FIU and legal both cleared")
overridden = must(st, overridden, "override relend")
check("an actor in overrideAuthorityRoles passes the block WITH a justification",
      overridden["lifecycleStatus"] == "ACTIVE" and get_cp(cp3_id)["reopenedBy"] == "cro",
      str(overridden.get("lifecycleStatus")))
ov_ev = [e for e in events_of(cp3["reference"], "COUNTERPARTY_REOPENED")
         if e.get("detail", {}).get("closureBlockOverridden") is True]
check("the override and its justification are stamped as an OVERRIDE on the trail",
      len(ov_ev) == 1 and ov_ev[0]["actor"] == "cro" and ov_ev[0]["actorType"] == "HUMAN"
      and "no adverse finding" in ov_ev[0]["detail"].get("overrideJustification", ""),
      str([e.get("detail") for e in events_of(cp3["reference"], "COUNTERPARTY_REOPENED")]))
check("the override did NOT widen the policy — the master still forbids FRAUD",
      "FRAUD" in must(*call("GET", "/config/api/masters/RELEND_POLICY/DEFAULT"),
                      "policy")["payload"]["forbiddenClosureCategories"], "")

# THE PROOF that the rule is data: amend the master through maker-checker so FRAUD is no longer a
# forbidden category, and the ORDINARY (non-override) relend now succeeds. Restoring it restores
# the block. Loosening a global list is NOT how a single misclassified obligor should be unblocked
# (that is what the override above is for) — this is here only to prove where the rule lives.
close_cp(cp3_id, "re-closed: fraud investigation reopened")
submit_master("RELEND_POLICY", "DEFAULT", relend_policy([c for c in FORBIDDEN_ALL if c != "FRAUD"]))
e3b = new_business(cp3_id)
check("with FRAUD removed from the master the SAME closure text is now relendable",
      e3b["closure"]["category"] == "FRAUD" and e3b["closure"]["reopenForbidden"] is False
      and e3b["relendable"] is True, str(e3b.get("closure")))
st, now_ok = relend(cp3_id, "matter settled; board approved re-engagement", "credit.officer")
now_ok = must(st, now_ok, "relend after master amendment")
check("the ordinary relend now succeeds with NO override — the rule lives in CONFIG",
      now_ok["lifecycleStatus"] == "ACTIVE"
      and get_cp(cp3_id)["reopenedBy"] == "credit.officer", str(now_ok.get("lifecycleStatus")))
submit_master("RELEND_POLICY", "DEFAULT", relend_policy(FORBIDDEN_ALL))
close_cp(cp3_id, "re-closed again: fraud matter remains open")
st, blocked_again = relend(cp3_id, "try again", "credit.officer")
check("restoring the master restores the block (409) — bidirectional config control",
      st == 409 and "FRAUD" in msg(blocked_again), f"{st} {msg(blocked_again)}")


# ============================================================ 12. keyword false positives
print("\n== 12. The closure classifier does not misfire on innocent text ==")
cp5 = make_cp("SDNBHD")
close_cp(cp5["id"], "relationship exit — business merged into Acme Sdn Bhd")
c5 = new_business(cp5["id"])["closure"]
check("'Sdn Bhd' in a company name is NOT read as a sanctions list reference",
      c5["category"] == "COMMERCIAL_EXIT" and c5["reopenForbidden"] is False, str(c5))
cp6 = make_cp("NEGATED")
close_cp(cp6["id"], "closed on maturity; no sanction issues found in the exit review")
c6 = new_business(cp6["id"])["closure"]
check("a NEGATED mention of sanctions does not classify the closure as SANCTIONS",
      c6["category"] == "REPAID_IN_FULL" and c6["reopenForbidden"] is False, str(c6))
cp7 = make_cp("MIXED")
close_cp(cp7["id"], "dormant book exited after a confirmed fraud in the borrower's returns")
c7 = new_business(cp7["id"])["closure"]
check("mixed text matching BOTH a benign and a forbidden category fails SAFE (forbidden wins)",
      c7["category"] == "FRAUD" and c7["reopenForbidden"] is True, str(c7))


# ============================================================ 13. freshness preconditions
print("\n== 13. Relending requires the EXISTING KYC / borrower-profile freshness rules ==")
cp4 = make_cp("STALEKYC")          # deliberately NOT profile-filled and NOT KYC-verified
cp4_id = cp4["id"]
close_cp(cp4_id, "relationship exit — dormant, never onboarded")
e4 = new_business(cp4_id)
check("the gate reports the KYC and profile blockers, not just the CLOSED state",
      any("kycStatus=" in b for b in e4["blockers"])
      and any("borrower-profile tab(s) incomplete" in b for b in e4["blockers"]),
      str(e4["blockers"]))
st, stale = relend(cp4_id, "RM wants to re-engage", "credit.officer")
check("relending is refused until CDD is signed off (409)", st == 409, f"{st}")
check("the refusal reuses the existing re-KYC / BORROWER_PROFILE_POLICY machinery",
      "kycStatus=" in msg(stale) and "borrower-profile tab(s) incomplete" in msg(stale), msg(stale))
check("the refused relend left the obligor CLOSED",
      get_cp(cp4_id)["lifecycleStatus"] == "CLOSED", str(get_cp(cp4_id).get("lifecycleStatus")))
# The published gate has to answer the question a caller actually asks — "would POST /relend
# succeed right now?" — not just "is this closure category permitted?". This closure IS permitted
# (COMMERCIAL_EXIT) and the relend still 409s above, so relendable MUST be false.
check("relendable=false for a permitted closure category that is still blocked on freshness — the "
      "read agrees with the transition instead of contradicting it",
      e4["relendRequired"] is True and e4["closure"]["reopenForbidden"] is False
      and e4["relendable"] is False, str(e4))
check("...and it says WHY, so the caller can act on it",
      any("blocked on profile/KYC freshness" in a for a in e4["advisories"]),
      str(e4.get("advisories")))


# ============================================================ 14. the history read's identity
print("\n== 14. The merged lifecycle history keeps its two identity sequences apart ==")
h14 = lifecycle(cp_id)
persisted = [e for e in h14["events"] if e["source"] == "PERSISTED"]
derived = [e for e in h14["events"] if e["source"] == "AUDIT_TRAIL"]
check("both sources are present in one ordered history", persisted and derived,
      f"persisted={len(persisted)} derived={len(derived)}")
check("an AUDIT_TRAIL row carries NO id — an audit_events id in that field would collide with a "
      "lifecycle-event id in the same array",
      all(e["id"] is None for e in derived), str([e["id"] for e in derived]))
check("every PERSISTED row carries a distinct lifecycle-event id",
      all(e["id"] is not None for e in persisted)
      and len({e["id"] for e in persisted}) == len(persisted),
      str([e["id"] for e in persisted]))
check("the merged history is ordered newest-first over the REAL instant (not over the rendered "
      "string, which does not compare chronologically once precision varies)",
      [ts(e["occurredAt"]) for e in h14["events"]]
      == sorted((ts(e["occurredAt"]) for e in h14["events"]), reverse=True),
      str([e["occurredAt"] for e in h14["events"]][:4]))


# ============================================================ closing invariants
print("\n== CLOSING INVARIANTS: nothing in the figure path moved across the whole run ==")
final = risk_snapshot(ref_a)
for field in ("modelGrade", "finalGrade", "pd", "lgd", "ead", "ratingSegment",
              "rwa", "capitalRequired", "appliedRiskWeight", "recommendedRate", "raroc"):
    check(f"{field} byte-identical from setup to end of run", final[field] == BASELINE[field],
          f"{BASELINE[field]} -> {final[field]}")
check("the authoritative rating was never re-derived under a new segment — rating.segment is still "
      "MID_CORPORATE after TWO approved reclassifications took the obligor to SME",
      final["ratingSegment"] == "MID_CORPORATE" and get_cp(cp_id)["segment"] == "SME",
      f"{final['ratingSegment']} / {get_cp(cp_id)['segment']}")
check("the only trace of both reclassifications on the deal is the (human-clearable) flag set",
      flag_pairs(ref_a) == [("RE_RATE", "CLEARED"), ("RE_RATE", "OPEN"), ("RE_SPREAD", "OPEN")],
      str(flag_pairs(ref_a)))
check("every open flag names the CURRENT segment as its target, so nothing is stale-by-omission",
      all(f["toSegment"] == "SME" for f in flags_for_app(ref_a, "OPEN")),
      str([(f["flagType"], f["toSegment"]) for f in flags_for_app(ref_a, "OPEN")]))

# P0-2c: no fixture TYPES a status the lifecycle owns — the only status PATCH is the WITHDRAWN act. The check
# reads this file's own source: EVERY status-PATCH call must send exactly {"status": "WITHDRAWN"} (a variable body,
# or any other literal, is a typed status), there must be at least one such call (so the check cannot pass
# vacuously), and the retired typed-status helper must be neither defined nor called. Run against the pre-P0-2c
# source (05c4f0e: the helper sent {"status": status} for APPROVED / PENDING_APPROVAL) it FAILS.
import re as _re_p


def typed_status_offenders(src):
    """(offenders, withdrawn_calls) for a suite's source text."""
    patch_call = _re_p.compile(r'call\(\s*"PATCH",\s*(f?"[^"\n]*/status")\s*,\s*(\{[^}\n]*\}|[A-Za-z_][\w.\[\]"\']*)')
    offenders, withdrawn = [], 0
    for m in patch_call.finditer(src):
        body = " ".join(m.group(2).split())
        if body == '{"status": "WITHDRAWN"}':
            withdrawn += 1
        else:
            offenders.append(f"PATCH {m.group(1)} sends {body}")
    helper = "set_" + "status"   # assembled, so this line is not itself a match
    for m in _re_p.finditer(r"\b" + helper + r"\s*\(", src):
        line = src.count("\n", 0, m.start()) + 1
        offenders.append(f"line {line}: the retired typed-status helper {helper}(...)")
    return offenders, withdrawn


with open(__file__, encoding="utf-8") as _fh:
    _offenders, _withdrawn = typed_status_offenders(_fh.read())
check("P0-2c: every status PATCH this suite sends is exactly {\"status\": \"WITHDRAWN\"} (a person's act), at "
      "least one is found, and no typed-status helper is defined or called",
      not _offenders and _withdrawn >= 1, f"withdrawn calls {_withdrawn}; offenders {_offenders}")

print(f"\n== counterparty lifecycle (R10-F): {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
