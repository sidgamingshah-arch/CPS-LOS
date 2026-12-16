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
    DEFAULT screen/section key. Section 7b runs the SAME reconciliation over the STRUCTURED shape,
    which is where the two readers had drifted apart again.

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

7b. A SCREEN CARRYING BOTH `sections` AND `items` — the two-answers defect, rebuilt in the
    structured shape and now closed. The consumer parsed a screen's own items unconditionally while
    the authoring gate parsed them ONLY when the screen declared no sections, so a mixed screen
    seeded conditions precedent the gate's tallies, the checker's review and the screens tree all
    omitted — a drawdown blocker a checker approved without ever seeing it; and where the declared
    sections were empty, the SAME record was REFUSED for declaring "not one usable condition" the
    consumer read perfectly well. The shape is LEGAL (both classes document it as the additive,
    migrate-one-screen-at-a-time authoring), so the fix is that both sides honour it. Asserted as a
    field-for-field reconciliation over a template whose screen carries both, PLUS the checker
    actually seeing the screen-level condition in the tree, PLUS the inverse direction (empty
    sections beside a screen-level item is accepted) against the still-live negative control in
    section 1 (no condition anywhere is still NO_CONDITIONS).

7c. ONE CODE, TWO DISJOINT COUNTERPARTY SCOPES — the per-counterparty variant of one condition
    (the obvious use of the facility-type x counterparty-type shape) is accepted, an SME deal seeds
    the SME wording and a LARGE_CORPORATE deal seeds the corporate wording. Both directions, against
    a fixture where the old global de-duplication seeded the large-corporate deal NOTHING. The
    negative direction is in section 1: two declarations whose scopes CAN intersect are still
    refused, and so is the flat duplicate.

7d. AN EMPTY REGISTER STILL BLOCKS, AND NOW SAYS WHICH KIND OF EMPTY — a template that declares
    conditions none of which apply to this counterparty type, a facility type with no template at
    all, and a register nobody seeded are three different causes with three different remedies. The
    gate collapsed all three into "seed the register from the CP_MASTER template", which for two of
    the three is a remedy that cannot be followed. canDrawdown is false in every case; only the
    reason moved.

 8. R10-G SURVIVES — the alias-aware LITERAL_THEN_CANONICAL lookup still reaches a template authored
    under the canonical type from a facility typed with its alias, an AUTHORED literal under the
    alias's own name still wins over it, and an EMPTY literal (the payload that used to shadow a
    populated canonical one and seed zero conditions) is now refused at authoring with a reason that
    names that consequence.

 9. BACKWARD COMPATIBILITY — every shipped canonical type still has a non-empty template; a
    TERM_LOAN deal still seeds the TERM_LOAN codes; the IN-RBI override still wins; re-seeding is
    still idempotent; and a shipped record's rows read the DOCUMENTED defaults for the axes it does
    not declare (editable=true / NOT_APPLICABLE / targetDays=null) rather than invented values.
    Also THE THIRD READER: the facility-type reconciliation counted `payload["items"]` directly, so
    a purely STRUCTURED template counted zero and raised a hard ISSUE saying the type seeds no
    conditions precedent — about a record the consumer seeds perfectly well, and an issue that would
    have broken e2e_facility_vocabulary's "reconciliation is clean" assertion. The count now comes
    from the authoring gate, asserted on a canonical type whose template is structured only, with
    the shipped flat corpus asserted to count exactly as before.

10. ATTRIBUTION, PER BRANCH — CP_SEEDED is SYSTEM, CP_ADDED / CP_AMENDED / CP_WITHDRAWN are HUMAN
    and name the actor, and NO CP event is ever stamped AI. There is no model on this path, which is
    exactly why the AI-stamped set must be asserted EMPTY while the event set is asserted NON-EMPTY
    — `all([])` is True, and that is how a test for a deleted event class dies quietly. The
    CP_SEEDED count is also asserted to be THIS facility's count, not the running total across
    every facility the seed walked — against a deal carrying THREE facilities whose seeded counts
    are deliberately different (4 / 3 / none), because on a one-facility deal the accumulator bug
    and the per-facility fix produce the identical number and the assertion proves nothing.

10b. A CONFIG-SERVICE OUTAGE IS SAID AS AN OUTAGE — against a PRIVATE decision-service (free port,
    scratch DB, CONFIG_SERVICE_URL on a port nobody listens on, other upstreams the shared stack):
    seeding a three-facility deal is 502 naming config-service with ZERO rows and NO CP_NO_TEMPLATE
    (the fail-soft read stamped one per facility); the resolved-config read is 502 rather than
    resolution NONE; the gate over every empty register is canDrawdown=false with its own reason
    CONFIG_UNAVAILABLE, distinct from 7d's three. Online control: the shared stack's register and CP
    trail for that deal are unchanged, and its config read still answers 200.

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
  * THE ERROR-PATH ASYMMETRY BETWEEN THE TWO READERS, deliberately. Where the authoring gate
    raises an ERROR it also DROPS what it could not read (an item whose `mandatory` is not a
    boolean, a section whose key repeats its sibling's), while the consumer stays TOTAL and reads
    those items with the documented default — because a record authored before the gate existed can
    be ACTIVE today, and a condition visibly missing from a register the gate fails closed on is
    safer than one that never appears. So the two sides agree on every payload the gate ACCEPTS,
    which is the invariant, and diverge only on payloads no one can author any more. Asserting the
    divergence would be asserting the fallback, not the contract.
  * THE CONSUMER-SIDE EMPTY-TEMPLATE GUARD. `pickForKey` refuses to treat a template declaring no
    usable condition as a literal hit. Behind the authoring gate (section 8) such a payload can no
    longer be authored, so the guard is defence in depth for records that predate the gate and is
    not separately reachable from the API either.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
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
MIXED_TYPE = f"HXCPMIX{STAMP}"        # a screen carrying BOTH sections and items
SCOPED_TYPE = f"HXCPSCO{STAMP}"       # ONE code under two disjointly-scoped screens
NOTMPL_TYPE = f"HXCPNONE{STAMP}"      # a facility type with NO CP_MASTER record at all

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

# ---- the MIXED template: a screen carrying BOTH sections and its own items ----------------------
# This is the shape the authoring gate used to read differently from the consumer. Every condition
# here is UNSCOPED, so counterparty narrowing cannot explain any difference between the two sides —
# a disagreement can only be the parse.
#   COMMON/LEGAL   CP-C1  mandatory, NON-EDITABLE, target 7
#   COMMON/DEFAULT CP-C2  mandatory, editable, PRE_POPULATED, target 9   <- screen-level, beside LEGAL
#   HALFMIGR/DFLT  CP-C3  advisory, editable, ON_REQUEST                 <- screen-level, sections empty
#   DEFAULT/DFLT   CP-C4  mandatory, editable, target 30                 <- top-level flat remainder
MIXED_PAYLOAD = {"screens": [
    {"key": "COMMON", "title": "Applies to every counterparty", "sections": [
        {"key": "LEGAL", "title": "Legal documentation", "items": [
            item("CP-C1", "Executed facility agreement", mandatory=True, editable=False, target=7),
        ]},
    ], "items": [
        item("CP-C2", "Security perfection certificate", mandatory=True, editable=True,
             populate="PRE_POPULATED", target=9),
    ]},
    {"key": "HALFMIGRATED", "title": "Section not written yet", "sections": [
        {"key": "NOTHINGYET", "title": "To be filled in", "items": []},
    ], "items": [
        item("CP-C3", "RM site visit note", mandatory=False, editable=True, populate="ON_REQUEST"),
    ]},
], "items": [
    item("CP-C4", "Board resolution", mandatory=True, editable=True, target=30),
]}
author("CP_MASTER", MIXED_TYPE, MIXED_PAYLOAD,
       f"mixed-screen CP template {MIXED_TYPE} (a screen declaring BOTH sections and items must be "
       f"ACCEPTED — it is the additive, migrate-one-screen-at-a-time authoring both sides document)")

# ---- the SCOPED template: ONE code, two screens whose scopes cannot intersect -------------------
# The per-counterparty variant of one condition. No deal's register can ever hold both declarations,
# so the duplicate-code refusal's stated collapse cannot happen for this shape — and the consumer's
# template-global de-duplication used to drop the LARGE_CORPORATE declaration before any counterparty
# narrowing, seeding a large-corporate deal NOTHING at all for the code. Deliberately carries NO
# unscoped condition, so a MID_CORPORATE deal of this type seeds zero rows: that is section 7d's
# legitimately-empty register.
SCOPED_PAYLOAD = {"screens": [
    {"key": "SMEONLY", "title": "SME", "counterpartyTypes": ["SME"], "sections": [
        {"key": "SMEDOCS", "title": "SME documentation", "items": [
            item("CP-D1", "Proprietor/partner personal guarantee", mandatory=True, editable=False,
                 target=10),
        ]},
    ]},
    {"key": "LARGEONLY", "title": "Large corporate", "counterpartyTypes": ["LARGE_CORPORATE"],
     "sections": [
        {"key": "LARGEDOCS", "title": "Group documentation", "items": [
            item("CP-D1", "Parent corporate guarantee (group wording)", mandatory=True,
                 editable=True, target=45),
        ]},
    ]},
]}
author("CP_MASTER", SCOPED_TYPE, SCOPED_PAYLOAD,
       f"per-counterparty CP template {SCOPED_TYPE} (ONE code under two DISJOINTLY-scoped screens "
       f"must be ACCEPTED — no register can hold both, so the collapse the duplicate-code refusal "
       f"describes cannot happen for this shape)")

# ---- the alias pair for section 8 ---------------------------------------------------------------
st, vocab_rec = call("GET", "/config/api/masters/FACILITY_TYPE_REGISTRY/default")
vocab = dict((must(st, vocab_rec, "FACILITY_TYPE_REGISTRY/default") or {}).get("payload") or {})
vocab = json.loads(json.dumps(vocab))
vocab.setdefault("canonical", []).append(CANON_TYPE)
# SCOPED_TYPE is declared a canonical PRODUCT as well, because the facility-type reconciliation is a
# THIRD reader of the CP_MASTER payload and only a vocabulary entry puts a template in front of it.
# Its template is purely STRUCTURED (screens, no top-level `items`), which is the shape that reader
# used to count as zero — raising a hard ISSUE saying the type "seeds ZERO conditions precedent" and
# "the pre-disbursement gate can never be satisfied" about a record the consumer seeds perfectly
# well, and breaking e2e_facility_vocabulary's "reconciliation is clean" assertion with it.
vocab["canonical"].append(SCOPED_TYPE)
vocab.setdefault("aliases", {})[ALIAS_TYPE] = CANON_TYPE
author("FACILITY_TYPE_REGISTRY", "default", vocab,
       f"stamped products {CANON_TYPE} (with alias {ALIAS_TYPE}) and {SCOPED_TYPE}")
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
# A canonical type with no FACILITY_MASTER row is itself a reconciliation ISSUE, so declaring
# SCOPED_TYPE canonical obliges this row — the same good-citizenship the alias pair above pays for.
author("FACILITY_MASTER", SCOPED_TYPE, dict(ALIAS_TRIPLE), f"FACILITY_MASTER row for {SCOPED_TYPE}")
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
# Its own deal, so imposing a MANDATORY custom blocker in section 6 cannot move any OTHER deal's
# drawdown gate — section 6 later pins ref_flat's mandatoryTotal exactly, and a shared deal would
# make that count depend on whether this test ran.
ref_mand, fac_mand = deal("mandatory", FLAT_TYPE)


def add_facility(reference, facility_type, label):
    """A SECOND (or third) facility on an existing deal. Section 10's per-facility CP_SEEDED count
    cannot be falsified on a one-facility deal — the accumulator and the per-facility figure are the
    same number there — so the mixed deal deliberately carries three facilities whose seeded counts
    differ."""
    st, f = call("POST", f"/origination/api/applications/{reference}/facilities",
                 {"facilityType": facility_type, "amount": DEAL_AMOUNT / 2, "currency": "INR",
                  "tenorMonths": 36, "purpose": "second tranche"}, actor="rm.user")
    return must(st, f, label)["reference"]


# The mixed-shape deal carries THREE facilities, on purpose: MIXED_TYPE seeds 4, STRUCT_TYPE seeds 3
# for a MID_CORPORATE counterparty, and NOTMPL_TYPE has no CP_MASTER record at all and seeds none.
# Three different counts on one deal is what makes section 10's per-facility claim falsifiable and
# gives section 7d its no-template gate reason.
ref_mix, fac_mix = deal("mixed", MIXED_TYPE, segment="MID_CORPORATE")
fac_mix_struct = add_facility(ref_mix, STRUCT_TYPE, "second facility on the mixed deal")
fac_mix_none = add_facility(ref_mix, NOTMPL_TYPE, "template-less facility on the mixed deal")
# One template, three counterparty types: the SME wording, the corporate wording, and neither.
ref_sco_sme, fac_sco_sme = deal("scopedsme", SCOPED_TYPE, segment="SME")
ref_sco_lge, fac_sco_lge = deal("scopedlge", SCOPED_TYPE, segment="LARGE_CORPORATE")
ref_sco_mid, fac_sco_mid = deal("scopedmid", SCOPED_TYPE, segment="MID_CORPORATE")
det0_flat = det_snapshot(ref_flat)
det0_tl = det_snapshot(ref_tl)
print(f"    deals: flat={ref_flat} mid={ref_mid} sme={ref_sme} alias={ref_alias} "
      f"literal={ref_lit} tl={ref_tl} mixed={ref_mix} scoped={ref_sco_sme}/{ref_sco_lge}/"
      f"{ref_sco_mid}")


def register(reference, facility_ref=None):
    path = f"/decision/api/cps/{reference}"
    if facility_ref:
        path += f"?facilityRef={facility_ref}"
    st, rows = call("GET", path)
    return must(st, rows, "register " + reference)


def by_code(rows):
    return {r["code"]: r for r in rows}


def blocker_codes(gate_body):
    """The gate's blocker codes. A list, never an index — an empty blocker list must read as a
    FAILED assertion, not as an IndexError that stops the suite before the sections below it."""
    return [b.get("code") for b in (gate_body or {}).get("blockers") or []]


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
    # THE NEGATIVE DIRECTION of the scoped duplicate rule (section 7c is the positive one). A code
    # declared twice is refused wherever the two scopes CAN reach one deal — overlapping scopes, and
    # an unscoped declaration beside a scoped one, because unscoped reaches every counterparty type.
    # Without these two rows, 7c's acceptance would be indistinguishable from deleting the check.
    ("one code under two OVERLAPPING counterparty scopes", "ITEM_CODE_DUPLICATE",
     {"screens": [
         {"key": "A", "counterpartyTypes": ["SME", "MID_CORPORATE"], "sections": [
             {"key": "A1", "items": [item("CP-OVER", "First")]}]},
         {"key": "B", "counterpartyTypes": ["MID_CORPORATE"], "sections": [
             {"key": "B1", "items": [item("CP-OVER", "Second")]}]}]}),
    ("one code declared UNSCOPED and again under a scoped screen", "ITEM_CODE_DUPLICATE",
     {"screens": [
         {"key": "COMMON", "sections": [
             {"key": "C1", "items": [item("CP-WIDE", "Applies to everyone")]}]},
         {"key": "SMEONLY", "counterpartyTypes": ["SME"], "sections": [
             {"key": "S1", "items": [item("CP-WIDE", "SME variant")]}]}]}),
    # The two axes that ARE the control were the two whose TYPE was never checked: a non-boolean
    # resolved through the fallback to the PERMISSIVE value, with no error and no warning, so an
    # author who declared a frozen condition with a mistyped literal shipped an amendable one.
    ("a non-boolean 'editable'", "EDITABLE_NOT_BOOLEAN",
     {"items": [{"code": "CP-EDIT0", "title": "Frozen?", "mandatory": True, "editable": 0}]}),
    ("a non-boolean 'mandatory'", "MANDATORY_NOT_BOOLEAN",
     {"items": [{"code": "CP-MANDN", "title": "Blocker?", "mandatory": "N"}]}),
]
for row, (label, code, payload) in enumerate(REFUSALS):
    # Keyed by ROW, not by finding code: two rows share a code, and a key collision would make a
    # failure read as "already submitted" rather than as the refusal that did not happen.
    st, body = submit(f"HXCPBAD{STAMP}R{row}", payload)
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

# BOTH DIRECTIONS on the two axes section 1 now type-checks. Refusing a legitimate spelling is the
# same defect as permitting an illegitimate one, so the string spelling must still be READ (not
# merely tolerated — the tally proves it resolved to FALSE), and an explicit null must count as the
# axis UNDECLARED rather than as a refusal or as a silent declaration of the default.
st, a_strbool = analyse({"items": [{"code": "CP-STRBOOL", "title": "String spelling",
                                    "mandatory": "true", "editable": "false"}]})
a_strbool = must(st, a_strbool, "analyse the string spelling of the boolean axes")
check("the STRING spelling of a boolean axis is still accepted AND still read: 'editable':'false' "
      "counts as non-editable, it is not refused and not coerced to the permissive default",
      not a_strbool["errors"] and a_strbool.get("nonEditableCount") == 1
      and a_strbool.get("mandatoryCount") == 1,
      f"errors={finding_codes(a_strbool, 'errors')} "
      f"nonEditable={a_strbool.get('nonEditableCount')}")
st, a_nullax = analyse({"items": [{"code": "CP-NULLAX", "title": "Explicit null",
                                   "mandatory": True, "editable": None}]})
a_nullax = must(st, a_nullax, "analyse an explicitly null axis")
check("an explicitly NULL axis is the axis UNDECLARED, not a refusal: no error, and the checker is "
      "told the mandatory condition declares no editable axis",
      not a_nullax["errors"]
      and "EDITABLE_AXIS_NOT_DECLARED" in finding_codes(a_nullax, "warnings"),
      f"errors={finding_codes(a_nullax, 'errors')} "
      f"warnings={finding_codes(a_nullax, 'warnings')}")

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
# THE MANDATORY AND EDITABLE AXES ARE NOT REACHABLE THROUGH AMEND. Asserted by SENDING them.
# Re-reading `mandatory` after an amend whose body was {title, targetDays, note} proves nothing —
# nothing in that request could have moved it, so the check passed on the fixed code and on any
# broken code equally. Sending the axes is the discriminator: Jackson drops unknown properties, so
# today this is "nothing to amend" (400) and the row is untouched; the day someone adds the
# component to AmendCpRequest and wires it, the request becomes a real change (200, mandatory=false)
# and BOTH halves of this go red.
st, body = call("POST", f"/decision/api/cps/{a2['id']}/amend",
                {"mandatory": False, "editable": False}, actor="cad.maker")
check("an amend request carrying ONLY 'mandatory' and 'editable' changes nothing — the two axes "
      "that are the configuration have no field on the amend path at all",
      st == 400, f"HTTP {st} {msg(body)[:220]}")
after_axes = by_code(register(ref_flat, fac_flat)).get("CP-A2", {})
check("...and the row still reads the axes its CP_MASTER template declared — mandatory TRUE and "
      "editable TRUE, where the request asked for false on both, so each half is a real "
      "discriminator rather than a value the request already agreed with",
      after_axes.get("mandatory") is True and after_axes.get("editable") is True,
      json.dumps(after_axes)[:260])
check("...and the earlier amendment that DID change something left mandatory alone too",
      amended.get("mandatory") is True, str(amended.get("mandatory")))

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

# BOTH DIRECTIONS on imposing a MANDATORY blocker. Adding one used to need no role at all, while
# every way OFF the register is privileged (clear = CP_CLEAR, waive = CP_WAIVE, and a mandatory
# condition can never be withdrawn). Now the authority that may lift one is the authority that may
# impose one. The advisory add above stays ungated — it blocks nothing — which is asserted by it
# succeeding as `cro`.
st, unpriv = call("POST", f"/decision/api/cps/{ref_mand}",
                  {"facilityRef": fac_mand, "code": f"CP-MAND-UNPRIV-{STAMP}",
                   "title": "Mandatory blocker from an unprivileged actor", "mandatory": True},
                  actor="cad.maker")
check("an actor without CP_WAIVE authority cannot IMPOSE a mandatory drawdown blocker (403)",
      st == 403, f"HTTP {st} {msg(unpriv)[:200]}")
st, priv = call("POST", f"/decision/api/cps/{ref_mand}",
                {"facilityRef": fac_mand, "code": f"CP-MAND-COMMITTEE-{STAMP}",
                 "title": "Mandatory blocker imposed by the committee", "mandatory": True},
                actor="credit.committee")
check("the committee — which may lift a mandatory blocker — may also impose one (200)",
      st == 200 and (priv or {}).get("mandatory") is True, f"HTTP {st} {msg(priv)[:200]}")
# Checked AFTER the committee's add, not before. On a fresh deal the register is empty, so "the
# refused blocker is absent" would be trivially true — `all()` over an empty list — and the guard
# below caught exactly that in the first draft of this check. The committee's own condition is what
# makes the register non-empty, which turns the absence into a statement about the refusal rather
# than about an empty table.
st, cps_now = call("GET", f"/decision/api/cps/{ref_mand}")
codes_now = [c.get("code") for c in (cps_now or [])]
check("the register holds the committee's blocker and NOT the refused one",
      f"CP-MAND-COMMITTEE-{STAMP}" in codes_now and f"CP-MAND-UNPRIV-{STAMP}" not in codes_now,
      str(codes_now[:12]))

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

# ============================================================ 7b. the mixed screen
print("\n== 7b. A screen carrying BOTH sections and items — one record, one answer ==")

# THE BLOCKER, head on. The consumer parsed a screen's own `items` unconditionally; this gate parsed
# them ONLY when the screen declared no `sections`. A screen carrying both therefore seeded
# conditions precedent that the gate's tallies, the checker's review and the screens tree all
# omitted — and where the declared sections were empty, the SAME record was refused for declaring
# "not one usable condition" the consumer read perfectly well. Two answers, in both directions, from
# one governed record.
st, a_mixed = analyse(MIXED_PAYLOAD, MIXED_TYPE)
a_mixed = must(st, a_mixed, "analyse the mixed-screen template")
check("a screen declaring BOTH sections and its own items is ACCEPTED — it is the additive, "
      "migrate-one-screen-at-a-time authoring both classes document, not a shape to refuse",
      not a_mixed["errors"], json.dumps(a_mixed["errors"])[:300])
check("...and it is PARSED: four conditions, across the section, the two screens' own items and the "
      "flat remainder. The gate used to count TWO of the four and tally the other two as nothing",
      a_mixed.get("itemCount") == 4 and a_mixed.get("screenCount") == 3
      and a_mixed.get("sectionCount") == 5,
      json.dumps({k: a_mixed.get(k) for k in ("itemCount", "screenCount", "sectionCount")}))

mixed_screens = {sc.get("key"): sc for sc in a_mixed.get("screens") or []}
common_codes = {sec.get("key"): [i.get("code") for i in sec.get("items") or []]
                for sec in (mixed_screens.get("COMMON") or {}).get("sections") or []}
check("the CHECKER SEES the screen-level condition in the tree they approve from, as its own "
      "DEFAULT section beside the declared one — the governance harm was a drawdown blocker "
      "approved by a checker who was never shown it",
      common_codes.get("LEGAL") == ["CP-C1"] and common_codes.get("DEFAULT") == ["CP-C2"],
      str(common_codes))

must(*call("POST", f"/decision/api/cps/{ref_mix}/seed", actor="credit.ops"),
     "seed the mixed-shape deal")
mix_rows = by_code(register(ref_mix, fac_mix))
check("the register holds all four — from the section, from each screen's own items, and from the "
      "flat remainder",
      set(mix_rows) == {"CP-C1", "CP-C2", "CP-C3", "CP-C4"}, str(sorted(mix_rows)))
check("each condition carries the screen and section it was declared under, so a register built "
      "from a mixed screen still joins back to the template on both sides",
      {"CP-C1", "CP-C2", "CP-C3", "CP-C4"} <= set(mix_rows)
      and mix_rows["CP-C1"].get("screenKey") == "COMMON"
      and mix_rows["CP-C1"].get("sectionKey") == "LEGAL"
      and mix_rows["CP-C2"].get("screenKey") == "COMMON"
      and mix_rows["CP-C2"].get("sectionKey") == "DEFAULT"
      and mix_rows["CP-C3"].get("screenKey") == "HALFMIGRATED"
      and mix_rows["CP-C4"].get("screenKey") == "DEFAULT",
      str({c: (r.get("screenKey"), r.get("sectionKey")) for c, r in mix_rows.items()}))
check("and the screen-level condition's DECLARED axes are the register's — mandatory, "
      "PRE_POPULATED, target 9 — where the authoring side used to tally it as nothing at all",
      "CP-C2" in mix_rows and mix_rows["CP-C2"].get("mandatory") is True
      and mix_rows["CP-C2"].get("populateMode") == "PRE_POPULATED"
      and mix_rows["CP-C2"].get("targetDays") == 9,
      json.dumps(mix_rows.get("CP-C2"))[:300])

# THE RECONCILIATION, in the STRUCTURED shape. Section 4 runs this over the flat shape; the header's
# "field for field" was a flat-only claim until this existed, which is exactly how the two readers
# drifted apart again inside the pair of files built to stop them.
mix_reg = list(mix_rows.values())
mix_reg_tally = {
    "itemCount": len(mix_reg),
    "mandatoryCount": sum(1 for r in mix_reg if r.get("mandatory")),
    "editableCount": sum(1 for r in mix_reg if r.get("editable")),
    "nonEditableCount": sum(1 for r in mix_reg if not r.get("editable")),
    "prePopulatedCount": sum(1 for r in mix_reg if r.get("populateMode") == "PRE_POPULATED"),
    "onRequestCount": sum(1 for r in mix_reg if r.get("populateMode") == "ON_REQUEST"),
    "withTargetDaysCount": sum(1 for r in mix_reg if r.get("targetDays") is not None),
}
mix_cfg_tally = {k: a_mixed.get(k) for k in mix_reg_tally}
check("the AUTHORING SUMMARY and the SEEDED REGISTER agree on every axis in the STRUCTURED shape "
      "too — one governed record, one answer, in the shape that actually has screens",
      mix_reg_tally == mix_cfg_tally, f"config={mix_cfg_tally} register={mix_reg_tally}")
check("...and not by coincidence: the mixed template declares a non-editable, a pre-populated, an "
      "on-request and three targeted conditions, so every tally is a different non-zero number",
      mix_cfg_tally["nonEditableCount"] == 1 and mix_cfg_tally["prePopulatedCount"] == 1
      and mix_cfg_tally["onRequestCount"] == 1 and mix_cfg_tally["withTargetDaysCount"] == 3
      and mix_cfg_tally["mandatoryCount"] == 3, json.dumps(mix_cfg_tally))

st, scr_mix = call("GET",
                   f"/config/api/cp-config/screens/{MIXED_TYPE}?counterpartyType=MID_CORPORATE")
scr_mix = must(st, scr_mix, "screens for the mixed template")
st, cfg_mix = call("GET", f"/decision/api/cps/{ref_mix}/config?facilityRef={fac_mix}")
cfg_mix = must(st, cfg_mix, "resolved config for the mixed facility")
check("the third reader agrees too: the narrowed authoring count, the consumer's applicable count "
      "and the seeded row count are one number",
      scr_mix.get("applicableItemCount") == cfg_mix.get("applicableItems") == len(mix_reg) == 4,
      f"screens={scr_mix.get('applicableItemCount')} "
      f"consumer={cfg_mix.get('applicableItems')} register={len(mix_reg)}")

# THE INVERSE DIRECTION. The same divergence refused a record the consumer read: empty sections
# beside a screen-level condition reached itemCount == 0 and was told it declared "not one usable
# condition".
inverse_shape = {"screens": [{"key": "S1", "sections": [{"key": "SEC", "items": []}],
                              "items": [item("CP-ONLY", "The only condition", mandatory=True)]}]}
st, a_inv = analyse(inverse_shape)
a_inv = must(st, a_inv, "analyse empty sections beside a screen-level item")
check("the INVERSE direction: a screen whose declared sections are empty but which carries a "
      "condition of its own is NOT refused — it declares one, and the consumer always seeded it",
      not a_inv["errors"] and a_inv.get("itemCount") == 1,
      f"errors={finding_codes(a_inv, 'errors')} items={a_inv.get('itemCount')}")
st, body = submit(f"HXCPINV{STAMP}", inverse_shape)
check("...and it submits 200 through the governed path", st == 200, f"HTTP {st} {msg(body)[:200]}")
st, a_truly_empty = analyse({"screens": [{"key": "S1", "sections": [{"key": "SEC", "items": []}]}]})
a_truly_empty = must(st, a_truly_empty, "analyse a screens payload with no condition anywhere")
check("...while the negative control still holds: the SAME shape with no condition ANYWHERE is "
      "still refused NO_CONDITIONS, so the acceptance above is the parse fixed and not the check "
      "deleted",
      "NO_CONDITIONS" in finding_codes(a_truly_empty, "errors"),
      str(finding_codes(a_truly_empty, "errors")))

# ============================================================ 7c. one code, two disjoint scopes
print("\n== 7c. One code, two DISJOINT counterparty scopes — both directions ==")

st, a_scoped = analyse(SCOPED_PAYLOAD, SCOPED_TYPE)
a_scoped = must(st, a_scoped, "analyse the per-counterparty template")
check("ONE condition code declared under two screens whose counterparty scopes cannot intersect is "
      "ACCEPTED: the collapse the duplicate-code refusal describes cannot happen for a shape no "
      "register can ever hold both halves of",
      not a_scoped["errors"] and a_scoped.get("itemCount") == 2,
      f"errors={finding_codes(a_scoped, 'errors')} items={a_scoped.get('itemCount')}")

must(*call("POST", f"/decision/api/cps/{ref_sco_sme}/seed", actor="credit.ops"),
     "seed the SME deal of the per-counterparty template")
must(*call("POST", f"/decision/api/cps/{ref_sco_lge}/seed", actor="credit.ops"),
     "seed the LARGE_CORPORATE deal of the per-counterparty template")
sco_sme_rows = by_code(register(ref_sco_sme, fac_sco_sme))
sco_lge_rows = by_code(register(ref_sco_lge, fac_sco_lge))
check("the SME deal seeds the SME wording of the code — non-editable, target 10, under SMEONLY",
      set(sco_sme_rows) == {"CP-D1"} and sco_sme_rows["CP-D1"].get("targetDays") == 10
      and sco_sme_rows["CP-D1"].get("editable") is False
      and sco_sme_rows["CP-D1"].get("screenKey") == "SMEONLY",
      json.dumps(sco_sme_rows)[:320])
check("and the LARGE_CORPORATE deal seeds the CORPORATE wording of the SAME code — editable, "
      "target 45, under LARGEONLY. This is the direction that used to seed NOTHING: a "
      "template-global first-declaration-wins dropped it before any counterparty narrowing, so the "
      "surviving declaration was the one that does not apply to this deal",
      set(sco_lge_rows) == {"CP-D1"} and sco_lge_rows["CP-D1"].get("targetDays") == 45
      and sco_lge_rows["CP-D1"].get("editable") is True
      and sco_lge_rows["CP-D1"].get("screenKey") == "LARGEONLY",
      json.dumps(sco_lge_rows)[:320])
check("...and the two registers really hold DIFFERENT conditions under the one code, so neither "
      "direction can be passing by holding the other's row",
      "CP-D1" in sco_sme_rows and "CP-D1" in sco_lge_rows
      and sco_sme_rows["CP-D1"].get("title") != sco_lge_rows["CP-D1"].get("title"),
      f"{sco_sme_rows.get('CP-D1', {}).get('title')} / "
      f"{sco_lge_rows.get('CP-D1', {}).get('title')}")

scr_sco = {}
for cpty in ("SME", "LARGE_CORPORATE", "MID_CORPORATE"):
    st, one = call("GET", f"/config/api/cp-config/screens/{SCOPED_TYPE}?counterpartyType={cpty}")
    scr_sco[cpty] = must(st, one, f"screens for {SCOPED_TYPE}/{cpty}")
st, scr_sco_all = call("GET", f"/config/api/cp-config/screens/{SCOPED_TYPE}")
scr_sco_all = must(st, scr_sco_all, f"unnarrowed screens for {SCOPED_TYPE}")
check("the authoring read narrows the SAME way the consumer does, on all three types: one condition "
      "for SME, one for LARGE_CORPORATE, and none for a MID_CORPORATE the template never mentions",
      scr_sco["SME"].get("applicableItemCount") == 1
      and scr_sco["LARGE_CORPORATE"].get("applicableItemCount") == 1
      and scr_sco["MID_CORPORATE"].get("applicableItemCount") == 0,
      str({k: v.get("applicableItemCount") for k, v in scr_sco.items()}))
check("...and the MID_CORPORATE zero is the NARROWING and not an empty record: unnarrowed, the same "
      "endpoint reports both declarations of the code — a count of zero that would also be zero "
      "with the filter deleted would prove nothing",
      scr_sco_all.get("applicableItemCount") == 2
      and scr_sco_all.get("declaredItemCount") == 2,
      f"unnarrowed={scr_sco_all.get('applicableItemCount')}/"
      f"{scr_sco_all.get('declaredItemCount')}")
sco_cfgs = [
    must(*call("GET", f"/decision/api/cps/{ref_sco_sme}/config?facilityRef={fac_sco_sme}"),
         "resolved config for the SME scoped deal"),
    must(*call("GET", f"/decision/api/cps/{ref_sco_lge}/config?facilityRef={fac_sco_lge}"),
         "resolved config for the LARGE_CORPORATE scoped deal"),
]
check("...and the declared-vs-applicable split says the same on the consumer's side: two declared, "
      "one applicable, for each of the two types the template does cover",
      len(sco_cfgs) == 2
      and all(c.get("declaredItems") == 2 and c.get("applicableItems") == 1 for c in sco_cfgs),
      str([(c.get("declaredItems"), c.get("applicableItems")) for c in sco_cfgs]))

# ============================================================ 7d. which KIND of empty
print("\n== 7d. An empty register still blocks — and now says WHICH kind of empty ==")

# Three different causes, three different remedies, and the gate used to give all three the same
# one. canDrawdown is false in every case — that is the fail-closed design and it does not move;
# only the reason does. All three directions are asserted, including the one where the original
# message was right, so this cannot be the blocker merely renamed.
must(*call("POST", f"/decision/api/cps/{ref_sco_mid}/seed", actor="credit.ops"),
     "seed the MID_CORPORATE deal of the per-counterparty template")
sco_mid_rows = register(ref_sco_mid, fac_sco_mid)
cfg_sco_mid = must(*call("GET", f"/decision/api/cps/{ref_sco_mid}/config"
                                f"?facilityRef={fac_sco_mid}"),
                   "resolved config for the MID_CORPORATE scoped deal")
check("a MID_CORPORATE deal of the per-counterparty template seeds ZERO of the TWO conditions the "
      "template declares — the configuration working, not the seed failing: the same endpoint seeded "
      "the SME and LARGE_CORPORATE deals of this very template two checks ago",
      sco_mid_rows == [] and cfg_sco_mid.get("declaredItems") == 2
      and cfg_sco_mid.get("applicableItems") == 0
      and cfg_sco_mid.get("resolvedRecordKey") == SCOPED_TYPE,
      f"rows={sco_mid_rows} cfg={json.dumps(cfg_sco_mid)[:220]}")
st, gate_cpty = call("GET", f"/decision/api/cps/gate/{ref_sco_mid}/{fac_sco_mid}")
gate_cpty = must(st, gate_cpty, "gate over the legitimately-empty register")
cpty_blockers = gate_cpty.get("blockers") or []
cpty_codes = blocker_codes(gate_cpty)
check("drawdown is still BLOCKED on an empty register — fail-closed is the control, and the reason "
      "below is the only thing that moved",
      gate_cpty.get("canDrawdown") is False, json.dumps(gate_cpty)[:240])
check("...and the reason is no longer 'seed the register from the CP_MASTER template', a remedy "
      "that would re-seed zero forever: it names the template, how many conditions it declares and "
      "the counterparty type none of them applies to",
      cpty_codes == ["CP_TEMPLATE_DECLARES_NOTHING_FOR_COUNTERPARTY_TYPE"]
      and SCOPED_TYPE in str(cpty_blockers) and "MID_CORPORATE" in str(cpty_blockers),
      json.dumps(cpty_blockers)[:400])

st, gate_none = call("GET", f"/decision/api/cps/gate/{ref_mix}/{fac_mix_none}")
gate_none = must(st, gate_none, "gate over a facility with no CP_MASTER template")
none_blockers = gate_none.get("blockers") or []
none_codes = blocker_codes(gate_none)
check("a facility type with NO CP_MASTER record at all is a DIFFERENT cause with a different "
      "remedy — author a template, which is another person's act — and the gate now says so",
      gate_none.get("canDrawdown") is False
      and none_codes == ["CP_NO_TEMPLATE_FOR_FACILITY_TYPE"]
      and NOTMPL_TYPE in str(none_blockers), json.dumps(none_blockers)[:400])

# THE OTHER DIRECTION. A register that really has not been seeded, from a template that really does
# declare conditions applicable to this deal, must still get the original message — it is TRUE for
# that shape, and seeding really is the remedy. ref_tl is not seeded until section 9.
st, gate_unseeded = call("GET", f"/decision/api/cps/gate/{ref_tl}/{fac_tl}")
gate_unseeded = must(st, gate_unseeded, "gate over a genuinely unseeded register")
unseeded_blockers = gate_unseeded.get("blockers") or []
unseeded_codes = blocker_codes(gate_unseeded)
check("and a register that genuinely has NOT been seeded, from a template that does declare "
      "conditions for this deal, still reads CP_REGISTER_NOT_SEEDED and is still told to seed — "
      "that reason is true for THAT shape, so the three are distinguished rather than renamed",
      gate_unseeded.get("canDrawdown") is False
      and unseeded_codes == ["CP_REGISTER_NOT_SEEDED"]
      and "Seed the register" in str(unseeded_blockers),
      json.dumps(unseeded_blockers)[:400])
all_three = cpty_codes + none_codes + unseeded_codes
check("...and the three reasons are three DIFFERENT codes, so a passing assertion on one of them "
      "cannot be another wearing its clothes",
      len(all_three) == 3 and len(set(all_three)) == 3, str(all_three))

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

# THE REGISTRY MUST GIVE THE CONSUMER'S ANSWER. The alias deal above seeded the canonical template's
# two conditions, yet the facility-type registry read the alias's OWN row only and reported a hard
# issue that a facility typed this alias "seeds ZERO conditions precedent".
invalidate_resolvers()
st, reg_a = call("GET", "/config/api/facility-types")
reg_a = must(st, reg_a, "registry with the alias on the canonical fallback")
alias_entry = next((e for e in reg_a.get("aliases") or [] if e.get("code") == ALIAS_TYPE), None)
check("the registry counts the alias's CP template the way the consumer resolves it (canonical"
      " fallback: 2 conditions), matching the register the alias deal actually seeded",
      alias_entry is not None and alias_entry.get("cpTemplate") is True and alias_entry.get("cpItems") == 2
      and set(by_code(register(ref_alias, fac_alias))) == {"CP-CANON-1", "CP-CANON-2"},
      json.dumps(alias_entry)[:300])
check("...and raises no 'seeds ZERO conditions precedent' issue about it",
      not [i for i in (reg_a.get("reconciliation") or {}).get("issues") or []
           if ALIAS_TYPE in i and "ZERO" in i],
      str([i for i in (reg_a.get("reconciliation") or {}).get("issues") or [] if ALIAS_TYPE in i]))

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
st, reg_l = call("GET", "/config/api/facility-types")
alias_lit = next((e for e in (reg_l or {}).get("aliases") or [] if e.get("code") == ALIAS_TYPE), None)
check("BOTH DIRECTIONS: once the alias has a populated literal, the registry counts THAT (1 condition),"
      " as the consumer does", alias_lit is not None and alias_lit.get("cpItems") == 1,
      json.dumps(alias_lit)[:300])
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
               if CANON_TYPE in str(i) or ALIAS_TYPE in str(i) or SCOPED_TYPE in str(i)]
check("this suite's own stamped canonical types and alias leave NO reconciliation issue behind — "
      "each carries a FACILITY_MASTER row with the identical triple and a CP template of its own",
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
# THE THIRD READER OF THE SAME RECORD. The reconciliation counted `payload["items"]` directly, so a
# purely STRUCTURED template counted zero and was reported as "no usable CP_MASTER template … seeds
# ZERO conditions precedent" — a statement the consumer's own register refutes two sections above.
st, reg_all = call("GET", "/config/api/facility-types")
reg_all = must(st, reg_all, "facility-type registry")
scoped_entry = next((e for e in reg_all.get("canonical") or []
                     if e.get("code") == SCOPED_TYPE), None)
check("the facility-type registry COUNTS a purely structured CP template (no top-level 'items') "
      "instead of reading it as an empty one — the count comes from the authoring gate, so the "
      "registry, the authoring summary and the register are one answer and not three",
      scoped_entry is not None and scoped_entry.get("cpTemplate") is True
      and scoped_entry.get("cpItems") == 2, json.dumps(scoped_entry)[:300])
check("...and the flat corpus still counts the same way, so the delegation did not move the shape "
      "the platform ships",
      all(e.get("cpItems", 0) >= 1 for e in reg_all.get("canonical") or []
          if e.get("code") in CANON_SHIPPED)
      and len([e for e in reg_all.get("canonical") or []
               if e.get("code") in CANON_SHIPPED]) >= 11,
      str([(e.get("code"), e.get("cpItems")) for e in reg_all.get("canonical") or []
           if e.get("code") in CANON_SHIPPED]))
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

# THE COUNT IN THE SUMMARY IS A CLAIM. What the SME deal (four of four declared) and the MID deal
# (three of four) discriminate is SEEDED-VERSUS-DECLARED: that the event separates what it wrote from
# what the template offered and what the counterparty type excluded. They do NOT discriminate the
# cross-facility accumulator, which this comment used to claim they did — each carries ONE facility,
# where the accumulator and the per-facility figure are the same number. That claim is asserted
# below, on a deal that carries three.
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
mid_detail = (mid_seed[0].get("detail") or {}) if mid_seed else {}
sme_detail = (sme_seed[0].get("detail") or {}) if sme_seed else {}
check("...and the counterparty type it narrowed by is recorded, so the exclusion is explainable "
      "and not just a smaller number",
      mid_detail.get("counterpartyType") == "MID_CORPORATE"
      and sme_detail.get("counterpartyType") == "SME",
      f"{mid_detail.get('counterpartyType')} / {sme_detail.get('counterpartyType')}")

# THE CLAIM NEEDS A DEAL WHERE THE TWO NUMBERS DIFFER. Every deal above carries ONE facility, and on
# a one-facility deal the running accumulator and this facility's own count are the SAME number — so
# the assertion above, and the comment that advertises it as catching an inflated count, would stay
# green with the accumulator restored. The mixed deal carries three facilities whose seeded counts
# are deliberately 4, 3 and none: the accumulator would report 7 for the second.
st, mix_trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref_mix}")
mix_trail = must(st, mix_trail, "mixed-deal trail")
mix_seed = {}
for e in mix_trail:
    if e.get("eventType") == "CP_SEEDED":
        mix_seed[(e.get("detail") or {}).get("facilityRef")] = (e.get("detail") or {})
check("a THREE-facility deal writes one CP_SEEDED per facility that resolved a template, each "
      "quoting ITS OWN seeded count — 4 for the mixed template and 3 for the structured one, where "
      "the accumulator across the deal would have quoted 7 for the second",
      len(mix_seed) == 2 and mix_seed.get(fac_mix, {}).get("items") == 4
      and mix_seed.get(fac_mix_struct, {}).get("items") == 3,
      str({k: v.get("items") for k, v in mix_seed.items()}))
check("...and the two counts really do differ, so neither could be passing as the other",
      mix_seed.get(fac_mix, {}).get("items") != mix_seed.get(fac_mix_struct, {}).get("items"),
      str({k: v.get("items") for k, v in mix_seed.items()}))
mix_notmpl = [e for e in mix_trail if e.get("eventType") == "CP_NO_TEMPLATE"
              and (e.get("detail") or {}).get("facilityRef") == fac_mix_none]
check("and the facility with NO template is RECORDED rather than walked past in silence — it is "
      "now undrawable, and the trail used to say nothing at all about why",
      len(mix_notmpl) == 1 and mix_notmpl[0].get("actorType") == "SYSTEM"
      and str(mix_notmpl[0].get("actor") or "").strip()
      and (mix_notmpl[0].get("detail") or {}).get("facilityType") == NOTMPL_TYPE,
      str([(e.get("actorType"), e.get("detail")) for e in mix_notmpl]))

# ============================================================ 10b. a config OUTAGE is not "no template"
print("\n== 10b. A config-service OUTAGE is a 502 and its own gate reason — never 'no template' ==")
# UpstreamClient.masters() answered [] on ANY config-service failure, so seeding during an outage
# walked every facility, found no CP_MASTER record, and stamped CP_NO_TEMPLATE ("No CP_MASTER
# template declares a condition") for each — a FINDING about the configuration, recorded in an
# append-only trail, by a service that never read the configuration. The gate's "which kind of empty"
# read made the same claim on the screen. This branch takes config-service away from a PRIVATE
# decision-service and asserts the outage is said as an outage.
#
# The private instance binds an OS-assigned free port (never 8080-8093 / 8101-8110), keeps its own
# scratch database, and points CONFIG_SERVICE_URL at a second free port nobody listens on; its other
# upstreams are the shared stack, so it reads the real deal envelopes. Every path below — seed,
# resolved config, gate, register read, audit read — is UNGATED (no ProtectedAction), so the result
# cannot depend on ActorDirectory's cold-start posture with config unreachable; a role-gated write
# here would measure the RBAC posture instead of the code under test.
#
# ref_mix is the discriminating deal: three facilities, one with NO template at all. The fail-soft
# code would answer 200 with zero rows and stamp CP_NO_TEMPLATE for all THREE.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def private_call(base, method, path, body=None, actor="credit.ops"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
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
    except Exception as e:
        return 0, {"raw": str(e)}


def shared_snapshot(reference):
    """The SHARED stack's register + CP trail for a deal — the online control."""
    rows_now = register(reference)
    st_t, trail_now = call("GET", f"/decision/api/audit/subject?type=Application&id={reference}")
    cp_trail = [e for e in (trail_now or []) if str(e.get("eventType", "")).startswith("CP_")]
    per_fac = {}
    for r_ in rows_now:
        per_fac[r_.get("facilityRef")] = per_fac.get(r_.get("facilityRef"), 0) + 1
    return {"rows": len(rows_now), "perFacility": per_fac,
            "events": sorted((str(e.get("eventType") or ""),
                              str((e.get("detail") or {}).get("facilityRef") or ""))
                             for e in cp_trail)}


shared_before = shared_snapshot(ref_mix)
st, shared_gate_none = call("GET", f"/decision/api/cps/gate/{ref_mix}/{fac_mix_none}")
check("online control: on the shared stack (config reachable) ref_mix carries its seeded register "
      "and the template-less facility still reads CP_NO_TEMPLATE_FOR_FACILITY_TYPE",
      shared_before["rows"] > 0
      and blocker_codes(shared_gate_none) == ["CP_NO_TEMPLATE_FOR_FACILITY_TYPE"],
      f"{shared_before} {blocker_codes(shared_gate_none)}")

jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
check("the decision-service jar is built (the private instance runs THIS build)",
      os.path.exists(jar), jar)
if os.path.exists(jar):
    svc_port, dead_port = _free_port(), _free_port()
    scratch = tempfile.mkdtemp(prefix="helix-cp-outage-")
    env = dict(os.environ, SERVER_PORT=str(svc_port), HELIX_DATA_DIR=scratch,
               CONFIG_SERVICE_URL=f"http://127.0.0.1:{dead_port}")
    log_path = os.path.join(scratch, "decision.log")
    log = open(log_path, "w")
    proc = subprocess.Popen(["java", "-jar", jar], env=env, stdout=log, stderr=subprocess.STDOUT,
                            cwd=scratch)
    base = f"http://127.0.0.1:{svc_port}"
    try:
        up = False
        deadline = time.time() + 150
        while time.time() < deadline and proc.poll() is None:
            try:
                with urllib.request.urlopen(base + "/actuator/health", timeout=3) as r:
                    if r.status == 200:
                        up = True
                        break
            except Exception:
                time.sleep(1.5)
        check("the private decision-service (config-service unreachable) came up on its free port",
              up, f"see {log_path}")
        if up:
            st, p_seed = private_call(base, "POST", f"/api/cps/{ref_mix}/seed")
            check("seeding during a config-service outage is 502 BAD_GATEWAY naming config-service — "
                  "not a 200 that seeded nothing",
                  st == 502 and "config-service" in msg(p_seed), f"{st} {p_seed}")
            st, prows = private_call(base, "GET", f"/api/cps/{ref_mix}")
            check("...and NOTHING was seeded: the register is empty",
                  st == 200 and prows == [], f"{st} {prows}")
            st, ptrail = private_call(base, "GET", f"/api/audit/subject?type=Application&id={ref_mix}")
            pcp = [e for e in (ptrail or []) if str(e.get("eventType", "")).startswith("CP_")]
            check("...and NO CP_NO_TEMPLATE (nor any CP event) was stamped — the trail makes no claim "
                  "about a configuration nobody read; the fail-soft code stamped one per facility",
                  st == 200 and isinstance(ptrail, list)
                  and not [e for e in pcp if e.get("eventType") == "CP_NO_TEMPLATE"] and not pcp,
                  f"{st} {[(e.get('eventType'), (e.get('detail') or {}).get('facilityRef')) for e in pcp]}")

            st, pcfg = private_call(base, "GET", f"/api/cps/{ref_mix}/config?facilityRef={fac_mix}")
            check("the resolved-configuration read is a 502 naming config-service too — never "
                  "resolution NONE, which would say no template exists",
                  st == 502 and "config-service" in msg(pcfg), f"{st} {pcfg}")

            outage_codes = {}
            for fref in (fac_mix, fac_mix_struct, fac_mix_none):
                st, pg = private_call(base, "GET", f"/api/cps/gate/{ref_mix}/{fref}")
                outage_codes[fref] = (st, (pg or {}).get("canDrawdown"), blocker_codes(pg))
            check("the gate over every empty register is still BLOCKED (canDrawdown false) and gives "
                  "its own reason CONFIG_UNAVAILABLE — including the facility that truly has no "
                  "template, because during an outage nobody can know that",
                  all(v[0] == 200 and v[1] is False and v[2] == ["CONFIG_UNAVAILABLE"]
                      for v in outage_codes.values()), str(outage_codes))
            check("...and CONFIG_UNAVAILABLE is distinct from the three reasons section 7d asserted",
                  "CONFIG_UNAVAILABLE" not in all_three and len(set(all_three)) == 3,
                  f"{all_three}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except Exception:
            proc.kill()
        log.close()
        shutil.rmtree(scratch, ignore_errors=True)

shared_after = shared_snapshot(ref_mix)
check("online control: the shared stack's register and CP trail for ref_mix are UNCHANGED by the "
      "outage branch — same row count per facility, same CP events",
      shared_after == shared_before, f"{shared_before} -> {shared_after}")
st, shared_cfg = call("GET", f"/decision/api/cps/{ref_mix}/config?facilityRef={fac_mix}")
check("...and with config reachable the resolved-configuration read still answers 200 with the "
      "mixed template, so the 502 above is the outage and not the endpoint",
      st == 200 and (shared_cfg or {}).get("resolvedRecordKey") == MIXED_TYPE,
      f"{st} {json.dumps(shared_cfg)[:200]}")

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
