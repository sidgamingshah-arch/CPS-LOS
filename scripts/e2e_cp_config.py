#!/usr/bin/env python3
"""
CP CONFIGURATION DEPTH — screens / sections / axes, authored in config, honoured by the consumer.

WHAT THIS UNIT IS FOR
=====================
A `CP_MASTER` template declares FOUR things about a condition precedent, not one: whether it is
`mandatory`, whether the desk may amend it (`editable`), how evidence reaches it (`populateMode`, or
the `prePopulate` toggle), and the authored target to clear it (`targetDays`). config-service's
authoring gate parsed and tallied all four. decision-service's consumer read the first and HARDCODED
the other three — `editable=true`, `populateMode=NOT_APPLICABLE`, `targetDays=null`.

So ONE GOVERNED RECORD HAD TWO ANSWERS. The authoring screen counted axes the consumer discarded,
and the control the configuration exists to impose — *mandatory must not be removable, non-editable
must not be amendable, enforced server-side* — existed for not one of the eighteen shipped records.
The consumer was the liar, not the schema. This suite's centre of gravity is section 4: the
authoring summary's per-axis tallies reconciled FIELD-FOR-FIELD against the register the consumer
actually seeds from the same record. On the hardcoded code every non-default axis reads back as its
default, so those assertions fail — which is the only reason to write them.

WHAT IS ASSERTED
================

 1. THE GATE IS LIVE AND REFUSES WHAT IT CAN PROVE WRONG — a duplicate condition code, a blank
    title, a negative target, an unknown populateMode, a payload whose populateMode and prePopulate
    toggle contradict each other, a payload declaring no conditions at all, and a section scoped to
    counterparty types its own screen excludes (provably dead config) are each 400 at maker-submit,
    naming the finding code and where in the payload it sits.

 2. AND REFUSES NOTHING ELSE — `mandatory=true, editable=false` is ACCEPTED with neither an error
    NOR a warning. It is the strongest thing a CP template can say, and the earlier gate refused
    exactly that as "unsatisfiable" with a reason that was factually false for the shape. The merely
    unusual (an undeclared editable axis on a mandatory item, an advisory-and-frozen item, a target
    over a year) is WARNED and still submits 200.

 3. THE CHECKER SEES A FINDING, NOT A JSON DIFF — `GET /api/cp-config/review/{id}` answers with the
    maker, the version, the status, `approvable`, and the same analysis the submit gate computed,
    for a pending record and for a shipped ACTIVE one.

 4. ONE RECORD, ONE ANSWER (the HIGH finding) — every declared axis reaches the seeded row
    verbatim, and the config-side tallies equal the register-side tallies: non-editable count,
    pre-populated count, on-request count, items carrying a target. A flat template's rows carry the
    DEFAULT screen/section key.

 5. THE CONTROL EXISTS SERVER-SIDE — amending a condition the template declared non-editable is 403
    (it was a silent 200 while the consumer forced editable=true); amending an editable one is 200
    and stamps a HUMAN event; withdrawing a MANDATORY condition is 403 ("must not be removable");
    withdrawing a non-editable advisory one is 403; withdrawing an editable advisory one is 200. The
    mandatory axis is not amendable through any path — the amend request has no field for it.

 6. MAKER != CHECKER ON WITHDRAWAL, AND THE TWO 403s ARE DISTINGUISHABLE — the human who added a
    condition cannot withdraw it, the requester of an in-flight drawdown cannot withdraw conditions
    on that facility, and an actor outside the role is refused with a DIFFERENT message, so a
    passing SoD assertion cannot be a role refusal wearing its clothes.

 7. THE COUNTERPARTY-TYPE AXIS — a structured template with one unscoped screen and one scoped to
    SME seeds BOTH screens for an SME deal and ONLY the unscoped screen for a MID_CORPORATE one.
    Both directions are asserted, against a fixture that contains a row each filter really excludes
    — a bucket asserted at count 0 proves nothing.

 8. R10-G SURVIVES — the alias-aware LITERAL_THEN_CANONICAL lookup still reaches a template authored
    under the canonical type from a facility typed with its alias, an AUTHORED literal under the
    alias's own name still wins over it, and an EMPTY literal (the payload that used to shadow a
    populated canonical one and seed zero conditions) is now refused at authoring with a reason that
    names that consequence.

 9. BACKWARD COMPATIBILITY — every shipped canonical type still has a non-empty template; a
    TERM_LOAN deal still seeds the TERM_LOAN codes; the IN-RBI override still wins; re-seeding is
    still idempotent; and a shipped record's rows read the DOCUMENTED defaults for the axes it does
    not declare (editable=true / NOT_APPLICABLE / targetDays=null) rather than invented values.

10. ATTRIBUTION, PER BRANCH — CP_SEEDED is SYSTEM, CP_ADDED / CP_AMENDED / CP_WITHDRAWN are HUMAN
    and name the actor, and NO CP event is ever stamped AI. There is no model on this path, which is
    exactly why the AI-stamped set must be asserted EMPTY while the event set is asserted NON-EMPTY
    — `all([])` is True, and that is how a test for a deleted event class dies quietly. The
    CP_SEEDED count is also asserted to be THIS facility's count, not the running total across every
    facility the seed walked.

11. CLOSING INVARIANT — the authoritative rating / booked capital / pricing of record are
    byte-identical across the whole run. Configuring a register decides which conditions exist; it
    never produces a figure.

NOT ASSERTED, AND WHY (an honest gap is worth more than a tautology)
-------------------------------------------------------------------
  * THE CHECKER-SIDE REFUSAL. `MasterController.approve` runs the same gate, for a record that
    reached the pending queue before the gate existed. There is no API path that creates such a
    record today — submit and bulk are both gated — so an assertion "approve refuses an invalid
    pending record" cannot be written against a reachable state, and one written against a reachable
    state would pass on broken code too. Section 3 asserts what IS reachable: the checker can SEE
    the findings.
  * THE CONSUMER-SIDE EMPTY-TEMPLATE GUARD. `pickForKey` refuses to treat a template declaring no
    usable condition as a literal hit. Behind the authoring gate (section 8) such a payload can no
    longer be authored, so the guard is defence in depth for records that predate the gate and is
    not separately reachable from the API either.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

MASTER_MAKER = "master.maker"
MASTER_CHECKER = "master.checker"

# Every master key this suite authors is PER-RUN STAMPED. A master record cannot be deleted on this
# platform (submit / approve / reject and no delete), so a shared key authored here would be
# permanent and global: it would change what every later suite seeds for that facility type, and on
# the NEXT run it would already exist and pre-empt the very probes below. The stamp is the
# difference between a suite that passes and one that keeps passing.
STAMP = datetime.datetime.now().strftime("%H%M%S")

FLAT_TYPE = f"HXCPFLAT{STAMP}"        # flat template, every axis DECLARED
STRUCT_TYPE = f"HXCPSTRU{STAMP}"      # structured template, two screens, one SME-scoped
CANON_TYPE = f"HXCPCAN{STAMP}"        # stamped canonical product (alias target)
ALIAS_TYPE = f"HXCPALI{STAMP}"        # stamped alias of CANON_TYPE

DEAL_AMOUNT = 60_000_000

# Services whose FacilityTypeResolver caches the published vocabulary. Authoring a new alias must be
# followed by an invalidate, or the cache TTL decides whether section 8 passes.
RESOLVER_SERVICES = ["decision", "limits", "risk", "portfolio"]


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
    return str((body or {}).get("message", body))


# ============================================================ 0. FIXTURES
# Everything this suite needs is built here, up front: the four CP_MASTER templates, the vocabulary
# entry for the alias pair, and the three deals. Nothing below authors a fixture mid-suite.
print("== 0. Fixtures: CP templates, vocabulary, deals ==")


def submit(record_key, payload, jurisdiction=None, actor=MASTER_MAKER, rationale=None):
    """Maker-submit a CP_MASTER payload. Returns (status, body) — callers assert the status."""
    body = {"recordKey": record_key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    if rationale:
        body["comment"] = rationale
    return call("POST", "/config/api/masters/CP_MASTER", body, actor=actor)


def author(master_type, record_key, payload, label, jurisdiction=None):
    """Submit + approve a master record through the governed maker-checker path."""
    body = {"recordKey": record_key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    st, sub = call("POST", f"/config/api/masters/{master_type}", body, actor=MASTER_MAKER)
    sub = must(st, sub, label + " submit")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=MASTER_CHECKER)
    return sub, must(st, ap, label + " approve")


def invalidate_resolvers():
    for svc in RESOLVER_SERVICES:
        call("POST", f"/{svc}/api/facility-types/cache/invalidate", actor="credit.ops")


def item(code, title, mandatory=None, editable=None, populate=None, pre=None, target=None,
         description=None):
    """One CP_MASTER item. Only the axes passed are DECLARED — the rest are genuinely absent."""
    out = {"code": code, "title": title}
    if description is not None:
        out["description"] = description
    if mandatory is not None:
        out["mandatory"] = mandatory
    if editable is not None:
        out["editable"] = editable
    if populate is not None:
        out["populateMode"] = populate
    if pre is not None:
        out["prePopulate"] = pre
    if target is not None:
        out["targetDays"] = target
    return out


# ---- the FLAT template: every axis declared, and deliberately NOT at its default -----------------
# CP-A1  mandatory, NON-EDITABLE, PRE_POPULATED, target 5    <- all three non-default
# CP-A2  mandatory, editable,     prePopulate=false, target 30
# CP-A3  advisory,  editable,     ON_REQUEST,     no target
# CP-A4  advisory,  NON-EDITABLE, (undeclared)    no target  <- the withdraw-refusal control
FLAT_PAYLOAD = {"items": [
    item("CP-A1", "Security perfection certificate", mandatory=True, editable=False,
         populate="PRE_POPULATED", target=5,
         description="Charge registration evidence, pre-populated from the perfection case."),
    item("CP-A2", "Executed facility agreement", mandatory=True, editable=True, pre=False, target=30),
    item("CP-A3", "KYC refresh", mandatory=False, editable=True, populate="ON_REQUEST"),
    item("CP-A4", "Relationship note on file", mandatory=False, editable=False),
]}
author("CP_MASTER", FLAT_TYPE, FLAT_PAYLOAD, f"flat CP template {FLAT_TYPE}")

# ---- the STRUCTURED template: screens, sections, and the counterparty-type axis -----------------
STRUCT_PAYLOAD = {"screens": [
    {"key": "COMMON", "title": "Applies to every counterparty", "sections": [
        {"key": "LEGAL", "title": "Legal documentation", "items": [
            item("CP-B1", "Executed facility agreement", mandatory=True, editable=False, target=7),
            item("CP-B2", "Board resolution", mandatory=True, editable=True, target=14),
        ]},
        {"key": "ADVISORY", "title": "Relationship", "items": [
            item("CP-B3", "RM site visit note", mandatory=False, editable=True,
                 populate="ON_REQUEST"),
        ]},
    ]},
    {"key": "SMEONLY", "title": "SME-specific", "counterpartyTypes": ["SME"], "sections": [
        {"key": "SMEDOCS", "title": "SME documentation", "items": [
            item("CP-B4", "Proprietor/partner personal guarantee", mandatory=True, editable=False,
                 populate="PRE_POPULATED", target=10),
        ]},
    ]},
]}
author("CP_MASTER", STRUCT_TYPE, STRUCT_PAYLOAD, f"structured CP template {STRUCT_TYPE}")

# ---- the alias pair for section 8 ---------------------------------------------------------------
st, vocab_rec = call("GET", "/config/api/masters/FACILITY_TYPE_REGISTRY/default")
vocab = dict((must(st, vocab_rec, "FACILITY_TYPE_REGISTRY/default") or {}).get("payload") or {})
vocab = json.loads(json.dumps(vocab))
vocab.setdefault("canonical", []).append(CANON_TYPE)
vocab.setdefault("aliases", {})[ALIAS_TYPE] = CANON_TYPE
author("FACILITY_TYPE_REGISTRY", "default", vocab,
       f"stamped product {CANON_TYPE} with alias {ALIAS_TYPE}")
ALIAS_TRIPLE = {"classification": "FUND_BASED", "type": "NON_REVOLVING", "category": "LONG_TERM"}
author("FACILITY_MASTER", CANON_TYPE, ALIAS_TRIPLE, f"FACILITY_MASTER row for {CANON_TYPE}")
# The alias needs its OWN FACILITY_MASTER row, carrying the IDENTICAL triple. Two reasons, and the
# second is why it is here rather than omitted: consumers that read FACILITY_MASTER by exact key
# cannot see the alias map, and the registry's reconciliation raises a hard ISSUE for a declared
# alias without one. A vocabulary edit is permanent on this platform (a master cannot be deleted),
# so a suite that declares an alias and leaves it unbacked would put a standing issue into
# e2e_facility_vocabulary's "reconciliation is clean" assertion — breaking a sibling suite on every
# later run. Identical triple, so the alias stays a pure synonym and collapsing it moves no figure.
author("FACILITY_MASTER", ALIAS_TYPE, dict(ALIAS_TRIPLE), f"FACILITY_MASTER row for {ALIAS_TYPE}")
# Populated CANONICAL template; its codes are deliberately disjoint from every other fixture's.
author("CP_MASTER", CANON_TYPE, {"items": [
    item("CP-CANON-1", "Canonical-template condition", mandatory=True, editable=True, target=21),
    item("CP-CANON-2", "Second canonical condition", mandatory=True, editable=True),
]}, f"canonical CP template {CANON_TYPE}")
invalidate_resolvers()


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1", "confidence": 0.95}


def period(label, rev):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(rev * 0.62), "OPERATING_EXPENSES": line(rev * 0.16),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(rev * 0.026),
        "TAX": line(rev * 0.025), "TOTAL_ASSETS": line(rev * 1.2),
        "CURRENT_ASSETS": line(rev * 0.52), "CASH": line(rev * 0.14),
        "CURRENT_LIABILITIES": line(rev * 0.32), "SHORT_TERM_DEBT": line(rev * 0.09),
        "LONG_TERM_DEBT": line(rev * 0.22), "CURRENT_PORTION_LTD": line(rev * 0.036),
        "NET_WORTH": line(rev * 0.6), "CFO": line(rev * 0.18)}}


SEQ = [0]


def deal(tag, facility_type, segment="MID_CORPORATE"):
    """counterparty -> application (whose auto-created primary facility carries facility_type)
    -> spread -> confirm -> rate -> capital -> price. Returns (reference, facilityRef)."""
    SEQ[0] += 1
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Cpconf {tag} {STAMP} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"CPCONF{STAMP}{SEQ[0]}", "jurisdiction": "IN-RBI", "segment": segment,
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty " + tag)
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": segment,
        "facilityType": facility_type, "requestedAmount": DEAL_AMOUNT, "currency": "INR",
        "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": DEAL_AMOUNT * 2, "secured": True}, actor="rm.user")
    reference = must(st, app, "application " + tag)["reference"]
    st, facs = call("GET", f"/origination/api/applications/{reference}/facilities")
    facs = must(st, facs, "facilities " + tag)
    if not facs:
        print(f"  ERROR no auto-created primary facility on {reference}")
        sys.exit(1)
    # confirmSpread enforces maker != checker, so the spread and its confirmation use two actors.
    call("POST", f"/origination/api/applications/{reference}/spread",
         {"periods": [period("FY2024", 5.0e9), period("FY2023", 4.6e9)]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{reference}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{reference}/capital", actor="credit.ops")
    call("POST", f"/risk/api/risk/{reference}/pricing", actor="rm.user")
    return reference, facs[0]["reference"]


def det_snapshot(reference):
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    r, cap, pr = s.get("rating") or {}, s.get("capital") or {}, s.get("pricing") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"), "pd": r.get("pd"),
            "lgd": r.get("lgd"), "ead": r.get("ead"), "rwa": cap.get("rwa"),
            "capitalRequired": cap.get("capitalRequired"),
            "appliedRiskWeight": cap.get("appliedRiskWeight"),
            "recommendedRate": pr.get("recommendedRate"), "raroc": pr.get("raroc")}


ref_flat, fac_flat = deal("flat", FLAT_TYPE)
ref_mid, fac_mid = deal("mid", STRUCT_TYPE, segment="MID_CORPORATE")
ref_sme, fac_sme = deal("sme", STRUCT_TYPE, segment="SME")
ref_alias, fac_alias = deal("alias", ALIAS_TYPE)
# Section 8 needs a SECOND alias-typed deal, seeded only AFTER a literal template is authored under
# the alias's own name — that ordering IS the assertion. The deal is built here with the others
# (opening a deal reads no CP template; only seeding does), so no fixture is created mid-suite.
ref_lit, fac_lit = deal("literal", ALIAS_TYPE)
ref_tl, fac_tl = deal("termloan", "TERM_LOAN")
det0_flat = det_snapshot(ref_flat)
det0_tl = det_snapshot(ref_tl)
print(f"    deals: flat={ref_flat} mid={ref_mid} sme={ref_sme} alias={ref_alias} "
      f"literal={ref_lit} tl={ref_tl}")


def register(reference, facility_ref=None):
    path = f"/decision/api/cps/{reference}"
    if facility_ref:
        path += f"?facilityRef={facility_ref}"
    st, rows = call("GET", path)
    return must(st, rows, "register " + reference)


def by_code(rows):
    return {r["code"]: r for r in rows}


def analyse(payload, record_key=None):
    st, a = call("POST", "/config/api/cp-config/analyse",
                 {"recordKey": record_key, "payload": payload})
    return st, a


def finding_codes(analysis, key):
    return [f.get("code") for f in (analysis or {}).get(key) or []]


# ============================================================ 1. the gate refuses the PROVABLE
print("\n== 1. The authoring gate refuses what it can PROVE wrong (400 at maker-submit) ==")

REFUSALS = [
    ("a duplicate condition code", "ITEM_CODE_DUPLICATE",
     {"items": [item("CP-DUP", "First"), item("CP-DUP", "Second")]}),
    ("a condition with no title", "ITEM_TITLE_MISSING",
     {"items": [{"code": "CP-NOTITLE"}]}),
    ("a negative target to clear", "TARGET_DAYS_NEGATIVE",
     {"items": [item("CP-NEG", "Negative target", target=-3)]}),
    ("an unknown populateMode", "POPULATE_MODE_UNKNOWN",
     {"items": [item("CP-UNK", "Unknown mode", populate="MAGICALLY")]}),
    ("populateMode contradicted by the prePopulate toggle", "POPULATE_MODE_CONTRADICTED",
     {"items": [item("CP-CONTRA", "Two answers", populate="NOT_APPLICABLE", pre=True)]}),
    ("a payload declaring no conditions at all", "NO_CONDITIONS", {}),
    ("a screens payload whose sections declare no conditions", "NO_CONDITIONS",
     {"screens": [{"key": "S1", "sections": [{"key": "SEC1", "items": []}]}]}),
    ("a section scoped where its own screen cannot reach", "SECTION_SCOPE_UNREACHABLE",
     {"screens": [{"key": "S1", "counterpartyTypes": ["SME"], "sections": [
         {"key": "SEC1", "counterpartyTypes": ["LARGE_CORPORATE"],
          "items": [item("CP-DEAD", "Unreachable condition")]}]}]}),
]
for label, code, payload in REFUSALS:
    st, body = submit(f"HXCPBAD{STAMP}{code[:6]}", payload)
    check(f"refused at submit: {label}", st == 400 and code in msg(body),
          f"HTTP {st} {msg(body)[:200]}")
    # The finding must also be readable BEFORE submitting — that is what an authoring screen shows.
    sta, a = analyse(payload)
    check(f"...and the same finding is previewable without submitting: {code}",
          sta == 200 and code in finding_codes(a, "errors"),
          f"HTTP {sta} errors={finding_codes(a, 'errors')}")

# The whole template is refused, not repaired: nothing from a rejected payload reaches the queue.
st, pending = call("GET", "/config/api/masters/queue/pending")
pending = must(st, pending, "pending queue")
stranded = [p for p in pending
            if p.get("masterType") == "CP_MASTER" and str(p.get("recordKey", "")).startswith(
                f"HXCPBAD{STAMP}")]
check("a refused CP template is never persisted — no rejected payload sits in the pending queue",
      not stranded, f"{[p.get('recordKey') for p in stranded]}")

# ============================================================ 2. and refuses NOTHING else
print("\n== 2. Refuse only what you can prove wrong — the strongest declaration is ACCEPTED ==")

# THE MEDIUM FINDING, head on. mandatory + non-editable is the strongest thing a CP template can
# say. The earlier gate refused it as "unsatisfiable", with a reason that was factually false for
# the shape (the consumer forced editable=true, making it amendable anyway).
strongest = {"items": [item("CP-STRONG", "Mandatory and frozen", mandatory=True, editable=False,
                            populate="PRE_POPULATED", target=5)]}
st, a_strong = analyse(strongest)
a_strong = must(st, a_strong, "analyse the strongest declaration")
check("mandatory + NON-EDITABLE raises NO error — it is the strongest legal declaration, not an "
      "unsatisfiable one",
      not a_strong["errors"], json.dumps(a_strong["errors"])[:300])
check("...and raises NO warning either: a gate that nags about its own best case teaches authors "
      "to route around it",
      not a_strong["warnings"], json.dumps(a_strong["warnings"])[:300])
st, body = submit(f"HXCPSTRONG{STAMP}", strongest)
check("...and it submits 200 through the governed path", st == 200, f"HTTP {st} {msg(body)[:200]}")

# The merely unusual is WARNED, never refused. Guarded with a length check: `all([])` is True, so an
# empty warning list would otherwise make every claim below vacuously pass.
unusual = {"items": [
    item("CP-U1", "Mandatory, editable axis not declared", mandatory=True),
    item("CP-U2", "Advisory and frozen", mandatory=False, editable=False),
    item("CP-U3", "Advisory yet pre-populated", mandatory=False, editable=True, pre=True),
    item("CP-U4", "Target beyond a year", mandatory=True, editable=True, target=400),
]}
st, a_unusual = analyse(unusual)
a_unusual = must(st, a_unusual, "analyse the merely unusual")
warn_codes = finding_codes(a_unusual, "warnings")
check("the merely unusual produces warnings at all", len(warn_codes) >= 4, str(warn_codes))
for expected in ("EDITABLE_AXIS_NOT_DECLARED", "ADVISORY_AND_FROZEN", "ADVISORY_PRE_POPULATED",
                 "TARGET_DAYS_UNUSUAL"):
    check(f"warned (not refused): {expected}", expected in warn_codes, str(warn_codes))
check("the merely unusual raises NO error", not a_unusual["errors"],
      json.dumps(a_unusual["errors"])[:300])
st, body = submit(f"HXCPWARN{STAMP}", unusual)
check("...and a warned template still submits 200 — a warning blocks nothing",
      st == 200, f"HTTP {st} {msg(body)[:200]}")
warned_id = (body or {}).get("id")

# ============================================================ 3. the checker reads findings
print("\n== 3. A checker sees a FINDING LIST, not a JSON diff ==")
st, rev = call("GET", f"/config/api/cp-config/review/{warned_id}")
rev = must(st, rev, "review the warned pending record")
check("the review names the maker, the version and the pending state a checker is acting on",
      rev.get("status") == "PENDING_APPROVAL" and rev.get("maker") == MASTER_MAKER
      and isinstance(rev.get("version"), int), json.dumps(rev)[:260])
check("and it answers `approvable` from the analysis, with the warnings spelled out",
      rev.get("approvable") is True
      and len((rev.get("analysis") or {}).get("warnings") or []) >= 4,
      json.dumps(rev.get("approvable")) + " " + str(finding_codes(rev.get("analysis"), "warnings")))
st, body = call("GET", f"/config/api/cp-config/review/{warned_id}")
check("the review is a READ — calling it twice changes nothing and needs no actor",
      st == 200 and body.get("status") == "PENDING_APPROVAL", f"HTTP {st}")

# A non-CP record has no CP configuration to review, and says so rather than answering an empty one.
st, fm_sub = call("POST", "/config/api/masters/FACILITY_MASTER",
                  {"recordKey": f"HXCPNOTCP{STAMP}", "payload": {"classification": "FUND_BASED"}},
                  actor=MASTER_MAKER)
fm_sub = must(st, fm_sub, "submit a non-CP master")
st, body = call("GET", f"/config/api/cp-config/review/{fm_sub['id']}")
check("reviewing a non-CP_MASTER record is refused 400 rather than answered with an empty analysis",
      st == 400 and "CP_MASTER" in msg(body), f"HTTP {st} {msg(body)[:200]}")

# ============================================================ 4. ONE RECORD, ONE ANSWER
print("\n== 4. THE HIGH FINDING — every declared axis reaches the register VERBATIM ==")

st, seeded = call("POST", f"/decision/api/cps/{ref_flat}/seed", actor="credit.ops")
seeded = must(st, seeded, "seed the flat-template deal")
rows = by_code(register(ref_flat, fac_flat))
check("the flat template's four conditions are seeded", len(rows) == 4, str(sorted(rows)))

# CP-A1 declares ALL THREE formerly-hardcoded axes AWAY from their defaults. On the hardcoded
# consumer this row read editable=true / NOT_APPLICABLE / null, so each of these three fails.
a1 = rows.get("CP-A1", {})
check("CP-A1 carries the DECLARED editable=false (the consumer used to force true)",
      a1.get("editable") is False, json.dumps(a1)[:260])
check("CP-A1 carries the DECLARED populateMode=PRE_POPULATED (the consumer used to force "
      "NOT_APPLICABLE)", a1.get("populateMode") == "PRE_POPULATED", str(a1.get("populateMode")))
check("CP-A1 carries the DECLARED targetDays=5 (the consumer used to force null)",
      a1.get("targetDays") == 5, str(a1.get("targetDays")))
a2 = rows.get("CP-A2", {})
check("CP-A2 carries editable=true, prePopulate=false -> NOT_APPLICABLE, targetDays=30",
      a2.get("editable") is True and a2.get("populateMode") == "NOT_APPLICABLE"
      and a2.get("targetDays") == 30, json.dumps(a2)[:260])
a3 = rows.get("CP-A3", {})
check("CP-A3 carries populateMode=ON_REQUEST and NO target — an undeclared target stays null "
      "rather than being invented",
      a3.get("populateMode") == "ON_REQUEST" and a3.get("targetDays") is None, json.dumps(a3)[:260])
check("a FLAT template's rows carry the DEFAULT screen/section key, so a flat register can still "
      "be joined back to the template that produced it",
      all(r.get("screenKey") == "DEFAULT" and r.get("sectionKey") == "DEFAULT"
          for r in rows.values()) and len(rows) >= 1,
      str({c: (r.get("screenKey"), r.get("sectionKey")) for c, r in rows.items()}))

# THE RECONCILIATION. config-service's authoring summary and decision-service's register are two
# readers of ONE governed record, and they cannot share code (config-service is upstream of every
# consumer). This is the assertion that holds the duplication honest; it is the whole reason the
# tallies are published at all.
st, a_flat = analyse(FLAT_PAYLOAD, FLAT_TYPE)
a_flat = must(st, a_flat, "analyse the flat template")
reg_rows = list(rows.values())
reg_tally = {
    "itemCount": len(reg_rows),
    "mandatoryCount": sum(1 for r in reg_rows if r.get("mandatory")),
    "editableCount": sum(1 for r in reg_rows if r.get("editable")),
    "nonEditableCount": sum(1 for r in reg_rows if not r.get("editable")),
    "prePopulatedCount": sum(1 for r in reg_rows if r.get("populateMode") == "PRE_POPULATED"),
    "onRequestCount": sum(1 for r in reg_rows if r.get("populateMode") == "ON_REQUEST"),
    "withTargetDaysCount": sum(1 for r in reg_rows if r.get("targetDays") is not None),
}
cfg_tally = {k: a_flat.get(k) for k in reg_tally}
check("the AUTHORING SUMMARY and the SEEDED REGISTER agree on every axis, field for field — one "
      "governed record, one answer",
      reg_tally == cfg_tally, f"config={cfg_tally} register={reg_tally}")
check("...and the tallies are not all zero/equal by coincidence: the template declares a "
      "non-editable, a pre-populated, an on-request and two targeted conditions",
      cfg_tally["nonEditableCount"] == 2 and cfg_tally["prePopulatedCount"] == 1
      and cfg_tally["onRequestCount"] == 1 and cfg_tally["withTargetDaysCount"] == 2,
      json.dumps(cfg_tally))

# The consumer's own resolved view of the same record — the third reader, and it must agree too.
st, cfg = call("GET", f"/decision/api/cps/{ref_flat}/config?facilityRef={fac_flat}")
cfg = must(st, cfg, "resolved CP config for the flat deal")
check("the consumer publishes the resolution trace: which record won, as the authored LITERAL, "
      "and under which counterparty type",
      cfg.get("resolvedRecordKey") == FLAT_TYPE and cfg.get("resolution") == "LITERAL"
      and cfg.get("shape") == "FLAT" and cfg.get("counterpartyType") == "MID_CORPORATE",
      json.dumps(cfg)[:300])
check("and its applicable-item count equals what it actually seeded",
      cfg.get("applicableItems") == len(reg_rows) == cfg.get("declaredItems"),
      f"declared={cfg.get('declaredItems')} applicable={cfg.get('applicableItems')} "
      f"seeded={len(reg_rows)}")

# ============================================================ 5. the control exists SERVER-SIDE
print("\n== 5. Non-editable must not be amendable; mandatory must not be removable ==")

st, body = call("POST", f"/decision/api/cps/{a1['id']}/amend",
                {"title": "Reworded by the desk"}, actor="cad.maker")
check("amending a NON-EDITABLE condition is 403 — the control the configuration exists to add, "
      "which was a silent 200 while the consumer forced editable=true",
      st == 403 and "non-editable" in msg(body).lower(), f"HTTP {st} {msg(body)[:220]}")
check("...and the refusal names the CP_MASTER template as the source of the restriction, so the "
      "desk knows where to go",
      st == 403 and "CP_MASTER" in msg(body), msg(body)[:220])
check("...and the condition is untouched by the refusal",
      by_code(register(ref_flat, fac_flat))["CP-A1"]["title"] == a1["title"],
      str(by_code(register(ref_flat, fac_flat))["CP-A1"]["title"]))

st, amended = call("POST", f"/decision/api/cps/{a2['id']}/amend",
                   {"title": "Executed facility agreement (amended)", "targetDays": 21,
                    "note": "tenor shortened at sanction"}, actor="cad.maker")
amended = must(st, amended, "amend the editable condition")
check("amending an EDITABLE condition succeeds and records who amended it, when, and the note",
      amended.get("title") == "Executed facility agreement (amended)"
      and amended.get("targetDays") == 21 and amended.get("amendedBy") == "cad.maker"
      and amended.get("amendedAt"), json.dumps(amended)[:300])
check("...and the mandatory axis is NOT amendable: it is unchanged, and the request has no field "
      "for it at all", amended.get("mandatory") is True, str(amended.get("mandatory")))

st, body = call("POST", f"/decision/api/cps/{a2['id']}/amend", {}, actor="cad.maker")
check("an amendment that changes nothing is refused 400 rather than written as an empty act",
      st == 400, f"HTTP {st} {msg(body)[:200]}")
st, body = call("POST", f"/decision/api/cps/{a2['id']}/amend", {"title": "   "}, actor="cad.maker")
check("a condition's title cannot be amended to blank", st == 400, f"HTTP {st} {msg(body)[:200]}")
st, body = call("POST", f"/decision/api/cps/{a2['id']}/amend", {"targetDays": -1}, actor="cad.maker")
check("a negative target is refused on the deal too, not only at authoring",
      st == 400, f"HTTP {st} {msg(body)[:200]}")

st, body = call("POST", f"/decision/api/cps/{a2['id']}/withdraw",
                {"reason": "no longer required"}, actor="credit.committee")
check("withdrawing a MANDATORY condition is 403 — a register whose mandatory conditions can be "
      "deleted is not a pre-disbursement gate",
      st == 403 and "mandatory" in msg(body).lower(), f"HTTP {st} {msg(body)[:220]}")
st, body = call("POST", f"/decision/api/cps/{rows['CP-A4']['id']}/withdraw",
                {"reason": "not applicable"}, actor="credit.committee")
check("withdrawing a NON-EDITABLE advisory condition is 403 — removal is more than amendment, so a "
      "template that forbids the lesser act forbids the greater",
      st == 403 and "non-editable" in msg(body).lower(), f"HTTP {st} {msg(body)[:220]}")
st, body = call("POST", f"/decision/api/cps/{rows['CP-A3']['id']}/withdraw", {},
                actor="credit.committee")
check("withdrawal without a written reason is refused", st == 400, f"HTTP {st} {msg(body)[:200]}")
st, withdrawn = call("POST", f"/decision/api/cps/{rows['CP-A3']['id']}/withdraw",
                     {"reason": "obligor is not dormant; KYC refresh not triggered"},
                     actor="credit.committee")
withdrawn = must(st, withdrawn, "withdraw the editable advisory condition")
check("withdrawing an EDITABLE ADVISORY condition succeeds and names the human and the reason",
      withdrawn.get("status") == "WITHDRAWN"
      and withdrawn.get("withdrawnBy") == "credit.committee"
      and "dormant" in str(withdrawn.get("withdrawnReason")), json.dumps(withdrawn)[:300])

# THE SWEEP, not the named site. clear required CP_CLEAR and waive required CP_WAIVE plus SoD, while
# REJECT — which hard-stops the facility's drawdown — required no role and no named actor at all. A
# control present on three transitions of one register and absent from the fourth is the same defect
# as an axis honoured on one of two sides: partial, and therefore absent where it matters.
st, body = call("POST", f"/decision/api/cps/{a1['id']}/reject",
                {"reason": "evidence will not arrive"}, actor="rm.user")
check("rejecting a condition is now role-gated too — an actor without the CP-clear role is 403, "
      "where this transition used to accept anyone",
      st == 403 and "role" in msg(body).lower(), f"HTTP {st} {msg(body)[:220]}")
st, rejected = call("POST", f"/decision/api/cps/{a1['id']}/reject",
                    {"reason": "charge registration refused by the registry"}, actor="cad.maker")
rejected = must(st, rejected, "reject CP-A1 with the right role")
check("...and an actor who DOES hold it succeeds, naming the human and the reason — the gate is a "
      "role check, not a block",
      rejected.get("status") == "REJECTED" and rejected.get("rejectedBy") == "cad.maker"
      and "registry" in str(rejected.get("rejectedReason")), json.dumps(rejected)[:260])
st, gate_rej = call("GET", f"/decision/api/cps/gate/{ref_flat}/{fac_flat}")
check("a REJECTED mandatory condition still BLOCKS: the gate is stated as the satisfied set "
      "(CLEARED or WAIVED), so no status can slip through by being unlisted",
      st == 200 and gate_rej.get("canDrawdown") is False
      and any(str(b.get("title", "")).startswith("REJECTED:")
              for b in gate_rej.get("blockers") or []),
      json.dumps(gate_rej)[:300])

# A decided condition is history: amending it would rewrite the evidence a decision was taken on.
st, cleared = call("POST", f"/decision/api/cps/{a2['id']}/clear",
                   {"evidenceRef": "DOC-CP-A2", "note": "on file"}, actor="cad.maker")
must(st, cleared, "clear CP-A2")
st, body = call("POST", f"/decision/api/cps/{a2['id']}/amend", {"title": "after the fact"},
                actor="cad.maker")
check("amending a CLEARED condition is 409 — a decided row is evidence, not a draft",
      st == 409, f"HTTP {st} {msg(body)[:200]}")

# ============================================================ 6. maker != checker on withdrawal
print("\n== 6. Maker != checker on withdrawal, and the two 403s are distinguishable ==")

st, custom = call("POST", f"/decision/api/cps/{ref_flat}",
                  {"facilityRef": fac_flat, "code": f"CP-CUSTOM-{STAMP}",
                   "title": "Advisory condition added on the deal", "mandatory": False,
                   "targetDays": 15}, actor="cro")
custom = must(st, custom, "add a custom advisory condition")
check("a custom condition records WHO added it, is editable by construction, and keeps its target",
      custom.get("addedBy") == "cro" and custom.get("editable") is True
      and custom.get("targetDays") == 15 and custom.get("source") == "CUSTOM",
      json.dumps(custom)[:300])

st, role_refusal = call("POST", f"/decision/api/cps/{custom['id']}/withdraw",
                        {"reason": "tidying up"}, actor="cad.maker")
check("an actor outside the withdrawal role is 403", role_refusal is not None and st == 403,
      f"HTTP {st} {msg(role_refusal)[:200]}")

st, sod_refusal = call("POST", f"/decision/api/cps/{custom['id']}/withdraw",
                       {"reason": "I added it, I will remove it"}, actor="cro")
check("the human who ADDED a condition cannot withdraw it — maker and checker must differ",
      st == 403 and "differ" in msg(sod_refusal).lower(), f"HTTP {st} {msg(sod_refusal)[:220]}")
check("...and that SoD refusal is DISTINGUISHABLE from the role refusal: both are 403, so a "
      "passing SoD assertion must not be a role refusal in disguise",
      msg(sod_refusal) != msg(role_refusal)
      and "cro" in msg(sod_refusal), f"sod={msg(sod_refusal)[:140]} role={msg(role_refusal)[:140]}")

# The drawdown-requester SoD, on the same reasoning waive already applies: the person asking for the
# money cannot dissolve their own evidence gate, and deletion dissolves it more completely than a
# waiver does. demo.user holds CREDIT_OPS (to request) and CREDIT_COMMITTEE (to attempt withdrawal),
# so this branch is reachable without inventing an identity.
st, draw = call("POST", f"/decision/api/disbursement/{ref_flat}/request",
                {"facilityRef": fac_flat, "amount": 1_000_000, "currency": "INR",
                 "purpose": "first tranche", "narrative": "tranche"}, actor="demo.user")
draw = must(st, draw, "request a drawdown")
st, body = call("POST", f"/decision/api/cps/{custom['id']}/withdraw",
                {"reason": "clearing my own path"}, actor="demo.user")
check("the requester of an IN-FLIGHT drawdown cannot withdraw conditions on that facility",
      st == 403 and "drawdown" in msg(body).lower(), f"HTTP {st} {msg(body)[:220]}")

st, ok = call("POST", f"/decision/api/cps/{custom['id']}/withdraw",
              {"reason": "superseded by the sanction letter"}, actor="credit.committee")
ok = must(st, ok, "withdraw the custom condition as a different human")
check("a DIFFERENT named human in the role may withdraw it — the gate is maker != checker, not a "
      "blanket block", ok.get("status") == "WITHDRAWN", json.dumps(ok)[:220])

# A withdrawn advisory condition never blocked drawdown, so the gate must be unmoved by it. The
# mandatory ones still do.
st, gate = call("GET", f"/decision/api/cps/gate/{ref_flat}/{fac_flat}")
gate = must(st, gate, "gate after the withdrawals")
check("the gate still blocks on the MANDATORY conditions and is unmoved by advisory withdrawals",
      gate.get("canDrawdown") is False and gate.get("mandatoryTotal") == 2
      and gate.get("mandatoryOpen") >= 1, json.dumps(gate)[:260])

# ============================================================ 7. the counterparty-type axis
print("\n== 7. (facility type x counterparty type) — both directions, against a real exclusion ==")

st, a_struct = analyse(STRUCT_PAYLOAD, STRUCT_TYPE)
a_struct = must(st, a_struct, "analyse the structured template")
check("the structured template parses as two screens, four sections' worth of conditions",
      a_struct.get("shape") == "STRUCTURED" and a_struct.get("screenCount") == 2
      and a_struct.get("itemCount") == 4, json.dumps(
          {k: a_struct.get(k) for k in ("shape", "screenCount", "sectionCount", "itemCount")}))

st, scr_sme = call("GET",
                   f"/config/api/cp-config/screens/{STRUCT_TYPE}?counterpartyType=SME")
scr_sme = must(st, scr_sme, "screens for SME")
st, scr_mid = call("GET",
                   f"/config/api/cp-config/screens/{STRUCT_TYPE}?counterpartyType=MID_CORPORATE")
scr_mid = must(st, scr_mid, "screens for MID_CORPORATE")
check("the authoring read narrows by counterparty type: SME sees all four conditions, "
      "MID_CORPORATE sees only the three unscoped ones",
      scr_sme.get("applicableItemCount") == 4 and scr_mid.get("applicableItemCount") == 3,
      f"sme={scr_sme.get('applicableItemCount')} mid={scr_mid.get('applicableItemCount')}")
check("...and the SME-only SCREEN is absent from the MID_CORPORATE tree entirely, not merely empty",
      "SMEONLY" not in [s.get("key") for s in scr_mid.get("screens") or []]
      and "SMEONLY" in [s.get("key") for s in scr_sme.get("screens") or []],
      f"mid={[s.get('key') for s in scr_mid.get('screens') or []]}")

must(*call("POST", f"/decision/api/cps/{ref_mid}/seed", actor="credit.ops"), "seed the MID deal")
must(*call("POST", f"/decision/api/cps/{ref_sme}/seed", actor="credit.ops"), "seed the SME deal")
mid_rows = by_code(register(ref_mid, fac_mid))
sme_rows = by_code(register(ref_sme, fac_sme))
check("the MID_CORPORATE deal seeds the three unscoped conditions and NOT the SME-only one",
      set(mid_rows) == {"CP-B1", "CP-B2", "CP-B3"}, str(sorted(mid_rows)))
check("the SME deal seeds ALL FOUR — the negative control runs in both directions, against a "
      "fixture that really contains a row the filter excludes",
      set(sme_rows) == {"CP-B1", "CP-B2", "CP-B3", "CP-B4"}, str(sorted(sme_rows)))
check("the seeded rows carry the SCREEN and SECTION they were declared under",
      mid_rows["CP-B1"].get("screenKey") == "COMMON"
      and mid_rows["CP-B1"].get("sectionKey") == "LEGAL"
      and mid_rows["CP-B3"].get("sectionKey") == "ADVISORY"
      and sme_rows["CP-B4"].get("screenKey") == "SMEONLY",
      str({c: (r.get("screenKey"), r.get("sectionKey")) for c, r in sme_rows.items()}))
check("a structured template's axes land verbatim too: CP-B4 is mandatory, non-editable, "
      "pre-populated, target 10",
      sme_rows["CP-B4"].get("mandatory") is True and sme_rows["CP-B4"].get("editable") is False
      and sme_rows["CP-B4"].get("populateMode") == "PRE_POPULATED"
      and sme_rows["CP-B4"].get("targetDays") == 10, json.dumps(sme_rows["CP-B4"])[:300])

st, cfg_mid = call("GET", f"/decision/api/cps/{ref_mid}/config?facilityRef={fac_mid}")
cfg_mid = must(st, cfg_mid, "resolved config for the MID deal")
st, cfg_sme = call("GET", f"/decision/api/cps/{ref_sme}/config?facilityRef={fac_sme}")
cfg_sme = must(st, cfg_sme, "resolved config for the SME deal")
check("the consumer reports DECLARED vs APPLICABLE separately, so a narrowed register is visibly "
      "narrowed rather than looking like a short template",
      cfg_mid.get("declaredItems") == 4 and cfg_mid.get("applicableItems") == 3
      and cfg_sme.get("declaredItems") == 4 and cfg_sme.get("applicableItems") == 4,
      f"mid={cfg_mid.get('declaredItems')}/{cfg_mid.get('applicableItems')} "
      f"sme={cfg_sme.get('declaredItems')}/{cfg_sme.get('applicableItems')}")
check("and config-service's narrowed count agrees with the consumer's on BOTH counterparty types",
      scr_mid.get("applicableItemCount") == cfg_mid.get("applicableItems")
      and scr_sme.get("applicableItemCount") == cfg_sme.get("applicableItems"),
      f"{scr_mid.get('applicableItemCount')}/{cfg_mid.get('applicableItems')} "
      f"{scr_sme.get('applicableItemCount')}/{cfg_sme.get('applicableItems')}")

# ============================================================ 8. R10-G survives
print("\n== 8. LITERAL_THEN_CANONICAL still applies, and an EMPTY literal can no longer shadow ==")

must(*call("POST", f"/decision/api/cps/{ref_alias}/seed", actor="credit.ops"),
     "seed the alias-typed deal")
alias_rows = by_code(register(ref_alias, fac_alias))
check("a facility typed with the ALIAS reaches the template authored under its CANONICAL type — "
      "the alias rule, applied and not merely declared",
      set(alias_rows) == {"CP-CANON-1", "CP-CANON-2"}, str(sorted(alias_rows)))
check("...and the canonical template's declared axes survive the fallback (target 21 on CP-CANON-1)",
      alias_rows["CP-CANON-1"].get("targetDays") == 21, json.dumps(alias_rows["CP-CANON-1"])[:240])
st, cfg_alias = call("GET", f"/decision/api/cps/{ref_alias}/config?facilityRef={fac_alias}")
cfg_alias = must(st, cfg_alias, "resolved config for the alias deal")
check("the trace says the record was reached as CANONICAL, not as an authored literal",
      cfg_alias.get("resolution") == "CANONICAL"
      and cfg_alias.get("resolvedRecordKey") == CANON_TYPE, json.dumps(cfg_alias)[:260])

# THE EMPTY LITERAL. This is the payload that used to shadow a populated canonical template and seed
# ZERO conditions precedent — and because the gate fails closed on an unseeded register, the miss
# surfaced as an unsatisfiable drawdown rather than as an error. It is now refused at authoring,
# with a reason that names that consequence, so it can no longer be created at all.
st, body = submit(ALIAS_TYPE, {"items": []})
check("an EMPTY literal template keyed by the alias is REFUSED at authoring — the payload that used "
      "to shadow a populated canonical one and seed zero conditions cannot be created",
      st == 400 and "NO_CONDITIONS" in msg(body), f"HTTP {st} {msg(body)[:220]}")
check("...and the refusal explains the consequence rather than just naming a schema rule",
      st == 400 and "ZERO" in msg(body).upper() and "gate" in msg(body).lower(), msg(body)[:260])
check("...and the alias deal's register is untouched by the refused authoring",
      set(by_code(register(ref_alias, fac_alias))) == {"CP-CANON-1", "CP-CANON-2"},
      str(sorted(by_code(register(ref_alias, fac_alias)))))

# The other half of the rule: an AUTHORED literal beats the canonical fallback. Deliberately
# disjoint codes, so this cannot pass by coincidence.
author("CP_MASTER", ALIAS_TYPE, {"items": [
    item("CP-LITERAL-1", "Alias-specific condition", mandatory=True, editable=False, target=3),
]}, f"literal CP template for {ALIAS_TYPE}")
invalidate_resolvers()
must(*call("POST", f"/decision/api/cps/{ref_lit}/seed", actor="credit.ops"),
     "seed the literal-template deal")
lit_rows = by_code(register(ref_lit, fac_lit))
check("once a POPULATED literal exists under the alias's own name it WINS — literal first, "
      "canonical only as the fallback, an alias never shadowing an authored literal",
      set(lit_rows) == {"CP-LITERAL-1"},
      f"{sorted(lit_rows)} (the canonical template is {sorted(['CP-CANON-1', 'CP-CANON-2'])})")
check("...and the literal's own axes are read, not the canonical's",
      lit_rows["CP-LITERAL-1"].get("editable") is False
      and lit_rows["CP-LITERAL-1"].get("targetDays") == 3,
      json.dumps(lit_rows["CP-LITERAL-1"])[:240])
st, cfg_lit = call("GET", f"/decision/api/cps/{ref_lit}/config?facilityRef={fac_lit}")
check("and the trace now says LITERAL for the same facility type that said CANONICAL before the "
      "literal was authored",
      st == 200 and cfg_lit.get("resolution") == "LITERAL", json.dumps(cfg_lit)[:240])

# GOOD CITIZENSHIP, asserted rather than assumed. This suite permanently edits the shared
# FACILITY_TYPE_REGISTRY (a master cannot be deleted on this platform), and the registry raises a
# hard ISSUE for a declared alias with no FACILITY_MASTER row or no CP template of its own. A suite
# that left one behind would break e2e_facility_vocabulary's "reconciliation is clean" assertion on
# every later run — the sibling-breakage this programme has already paid for once. Scoped to THIS
# run's keys, because asserting the global `ok` would make this suite fail for another suite's
# residue and tell the reader nothing about its own.
st, recon = call("GET", "/config/api/facility-types/reconciliation")
recon = must(st, recon, "facility-type reconciliation")
mine_issues = [i for i in recon.get("issues") or []
               if CANON_TYPE in str(i) or ALIAS_TYPE in str(i)]
check("this suite's own stamped canonical type and alias leave NO reconciliation issue behind — "
      "both carry a FACILITY_MASTER row with the identical triple and a CP template of their own",
      not mine_issues, str(mine_issues))
mine_obs = [o for o in recon.get("observations") or []
            if FLAT_TYPE in str(o) or STRUCT_TYPE in str(o)]
check("...while the two CP-only template keys are reported as OBSERVATIONS, not issues: a CP "
      "template for a name the vocabulary does not know is unreachable, which is worth saying and "
      "is not a defect",
      len(mine_obs) == 2, str(mine_obs))

# ============================================================ 9. backward compatibility
print("\n== 9. Backward compatibility — the shipped flat corpus is untouched ==")

st, cpm = call("GET", "/config/api/masters/CP_MASTER")
cpm = must(st, cpm, "CP_MASTER list")
CANON_SHIPPED = ["TERM_LOAN", "WORKING_CAPITAL", "CASH_CREDIT", "OVERDRAFT", "LETTER_OF_CREDIT",
                 "BANK_GUARANTEE", "REVOLVING_CREDIT", "BILL_DISCOUNTING", "PROJECT_LOAN",
                 "GUARANTEE", "TRADE_LINE"]
payloads = {}
for r in cpm:
    if r.get("recordKey") in CANON_SHIPPED and not r.get("jurisdiction"):
        payloads[r["recordKey"]] = r.get("payload") or {}
missing = [c for c in CANON_SHIPPED if not (payloads.get(c, {}).get("items") or [])]
check("every shipped canonical facility type still has a non-empty FLAT template — the structured "
      "shape is ADDITIVE, nothing was migrated out from under the existing suites",
      not missing and len(payloads) == len(CANON_SHIPPED),
      f"missing={missing} found={sorted(payloads)}")
check("...and they are still FLAT, so the eleven-plus shipped records read exactly as before",
      all("screens" not in p for p in payloads.values()) and len(payloads) >= 11,
      str([k for k, p in payloads.items() if "screens" in p]))

st, seeded_tl = call("POST", f"/decision/api/cps/{ref_tl}/seed", actor="credit.ops")
seeded_tl = must(st, seeded_tl, "seed the TERM_LOAN deal")
tl_rows = by_code(register(ref_tl, fac_tl))
# IN-RBI jurisdiction override still wins for an IN-RBI deal (CP-ROC / CP-CERSAI are its markers).
check("the IN-RBI CP_MASTER override still wins over the default for an IN-RBI TERM_LOAN",
      {"CP-ROC", "CP-CERSAI"} <= set(tl_rows), str(sorted(tl_rows)))
check("a shipped record's rows read the DOCUMENTED defaults for the axes it does not declare — "
      "editable=true, NOT_APPLICABLE, no target — rather than invented values",
      len(tl_rows) >= 1 and all(r.get("editable") is True
                                and r.get("populateMode") == "NOT_APPLICABLE"
                                and r.get("targetDays") is None for r in tl_rows.values()),
      str({c: (r.get("editable"), r.get("populateMode"), r.get("targetDays"))
           for c, r in list(tl_rows.items())[:4]}))
st, again = call("POST", f"/decision/api/cps/{ref_tl}/seed", actor="credit.ops")
check("re-seeding is still idempotent — no duplicate rows", st == 200 and len(again) == 0,
      f"HTTP {st} got {len(again or [])} new")

tl_master_id = next((r.get("id") for r in cpm
                     if r.get("recordKey") == "TERM_LOAN" and not r.get("jurisdiction")), None)
st, rev_tl = call("GET", f"/config/api/cp-config/review/{tl_master_id}")
rev_tl = must(st, rev_tl, "review a shipped ACTIVE TERM_LOAN record")
check("a shipped ACTIVE record reviews cleanly: no errors, so the gate added to the submit path "
      "cannot refuse what the platform already ships",
      rev_tl.get("approvable") is True
      and not (rev_tl.get("analysis") or {}).get("errors"),
      json.dumps((rev_tl.get("analysis") or {}).get("errors"))[:260])
check("...while still telling a checker what it does NOT declare (the editable axis), which is a "
      "warning and not a refusal",
      "EDITABLE_AXIS_NOT_DECLARED" in finding_codes(rev_tl.get("analysis"), "warnings"),
      str(finding_codes(rev_tl.get("analysis"), "warnings"))[:260])

# ============================================================ 10. attribution, per branch
print("\n== 10. Attribution — SYSTEM for the engine, HUMAN for the gates, AI for nothing ==")

st, trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref_flat}")
trail = must(st, trail, "application audit trail")
# The CP events live under TWO subject types — CP_SEEDED on the Application, every per-condition
# transition on the ConditionPrecedent — so a sweep that reads only one of them would declare the
# whole class clean while never having looked at three quarters of it. Read BY SUBJECT ID, not by a
# filtered recent window: the unfiltered window is the last 1000 events of any kind in the service,
# which a full regression run overflows, and a sweep that silently stops finding its own events is
# the "bucket asserted at count 0" pattern with extra steps.
cp_subjects = []
for cp_id in [a1["id"], a2["id"], rows["CP-A3"]["id"], rows["CP-A4"]["id"], custom["id"]]:
    st, one = call("GET", f"/decision/api/audit/subject?type=ConditionPrecedent&id={cp_id}")
    cp_subjects += must(st, one, f"trail for condition {cp_id}")
cp_events = ([e for e in trail if str(e.get("eventType", "")).startswith("CP_")]
             + [e for e in cp_subjects if str(e.get("eventType", "")).startswith("CP_")])
withdraw_events = [e for e in cp_subjects
                   if e.get("eventType") == "CP_WITHDRAWN"
                   and f"CP-CUSTOM-{STAMP}" in str(e.get("summary", ""))]

seed_events = [e for e in trail if e.get("eventType") == "CP_SEEDED"]
check("CP_SEEDED is stamped SYSTEM — seeding a register from config is deterministic engine work, "
      "and there is no model anywhere on this path",
      len(seed_events) >= 1 and all(e.get("actorType") == "SYSTEM" for e in seed_events),
      str([(e.get("actorType"), e.get("eventType")) for e in seed_events]))
check("no CP event under EITHER subject type is ever stamped AI — asserted against a NON-EMPTY "
      "event set spanning both, because all([]) is True and that is how a test for a deleted event "
      "class dies quietly. There is no model branch on this path at all: seeding reads config, the "
      "gates are named humans, and an AI stamp here could only ever be a false claim",
      len(cp_events) >= 4
      and len({e.get("eventType") for e in cp_events}) >= 3
      and not [e for e in cp_events if e.get("actorType") == "AI"],
      f"{len(cp_events)} CP events of kinds {sorted({e.get('eventType') for e in cp_events})}; "
      f"AI={[e.get('eventType') for e in cp_events if e.get('actorType') == 'AI']}")
check("...and every one of them is SYSTEM or HUMAN and names a non-empty actor — a gate audited "
      "against an empty actor string is an unattributed act",
      len(cp_events) >= 4
      and all(e.get("actorType") in ("SYSTEM", "HUMAN") and str(e.get("actor") or "").strip()
              for e in cp_events),
      str(sorted({(e.get("eventType"), e.get("actorType")) for e in cp_events})))
check("the withdrawal is stamped HUMAN and names the human who took it",
      len(withdraw_events) >= 1
      and all(e.get("actorType") == "HUMAN" and e.get("actor") == "credit.committee"
              for e in withdraw_events),
      str([(e.get("actor"), e.get("actorType")) for e in withdraw_events]))

mine = [e for e in cp_subjects
        if e.get("eventType") == "CP_AMENDED" and e.get("subjectId") == str(a2["id"])]
check("the amendment is stamped HUMAN, names the actor, and records WHICH fields moved",
      len(mine) >= 1 and all(e.get("actorType") == "HUMAN" and e.get("actor") == "cad.maker"
                             for e in mine)
      and any("title" in str((e.get("detail") or {}).get("fields")) for e in mine),
      str([(e.get("actor"), e.get("actorType"), (e.get("detail") or {}).get("fields"))
           for e in mine]))

# THE COUNT IN THE SUMMARY IS A CLAIM. It used to quote the accumulator across every facility the
# seed walked, so a multi-facility deal audited a total as if it were one facility's figure. The
# structured deals carry one facility each, so the SME deal — which seeds four of four declared —
# and the MID deal — three of four — are the pair that catch an inflated or deflated count.
st, sme_trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref_sme}")
sme_seed = [e for e in must(st, sme_trail, "SME trail") if e.get("eventType") == "CP_SEEDED"]
st, mid_trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref_mid}")
mid_seed = [e for e in must(st, mid_trail, "MID trail") if e.get("eventType") == "CP_SEEDED"]
check("the CP_SEEDED event reports THIS facility's seeded count, and separately how many the "
      "template declared and how many the counterparty type excluded",
      len(sme_seed) == 1 and len(mid_seed) == 1
      and (sme_seed[0].get("detail") or {}).get("items") == 4
      and (mid_seed[0].get("detail") or {}).get("items") == 3
      and (mid_seed[0].get("detail") or {}).get("declaredItems") == 4
      and (mid_seed[0].get("detail") or {}).get("notApplicableToCounterpartyType") == 1,
      f"sme={(sme_seed[0].get('detail') if sme_seed else None)} "
      f"mid={(mid_seed[0].get('detail') if mid_seed else None)}")
check("...and the counterparty type it narrowed by is recorded, so the exclusion is explainable "
      "and not just a smaller number",
      (mid_seed[0].get("detail") or {}).get("counterpartyType") == "MID_CORPORATE"
      and (sme_seed[0].get("detail") or {}).get("counterpartyType") == "SME",
      f"{(mid_seed[0].get('detail') or {}).get('counterpartyType')} / "
      f"{(sme_seed[0].get('detail') or {}).get('counterpartyType')}")

# ============================================================ 11. closing invariant
print("\n== 11. CLOSING INVARIANT — configuring a register never produces a figure ==")

det1_flat = det_snapshot(ref_flat)
det1_tl = det_snapshot(ref_tl)
check("the authoritative rating / booked capital / pricing of record for the flat-template deal are "
      "byte-identical across every authoring edit, seed, amendment and withdrawal in this run",
      det0_flat is not None and det1_flat == det0_flat, f"{det0_flat} -> {det1_flat}")
check("...and for the shipped-template deal, across the jurisdiction override and the re-seed",
      det0_tl is not None and det1_tl == det0_tl, f"{det0_tl} -> {det1_tl}")

print(f"\n{'=' * 78}\n  CP CONFIGURATION: {PASS} passed, {FAIL} failed\n{'=' * 78}")
sys.exit(1 if FAIL else 0)
