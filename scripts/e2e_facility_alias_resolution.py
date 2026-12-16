#!/usr/bin/env python3
"""
FACILITY-TYPE ALIAS RESOLUTION — e2e (R10-G).

config-service's `FacilityTypeRegistry` publishes the ONE canonical facility-type vocabulary and
DECLARES the resolution rule `LITERAL_THEN_CANONICAL`:

    "An alias NEVER shadows an authored literal key. A consumer resolving config keyed by facility
     type must look up the value it was given FIRST, and only fall back to the canonical code when
     the literal has no entry."

Nothing applied it. Every consumer did a bare map lookup, so a deal authored `LC` silently missed
config authored under `LETTER_OF_CREDIT` — a different fund/non-fund classification, a different
CCF, a different CP template — and the failure surfaced as a wrong DEFAULT rather than an error.
`helix-common`'s `FacilityTypeResolver` is where the declared rule becomes behaviour, and this
suite is its safety contract. Five consumers were changed:

    limit-service      LimitService              FACILITY_MASTER classification per tree node,
                                                 and the node's REVOLVING flag (same vocabulary)
    portfolio-service  DrawingPowerService       FACILITY_MASTER classification for the DP framing
    decision-service   ConditionPrecedentService CP_MASTER template per facility
    risk-service       CapitalEngine             capital pack `ccf_by_facility_type`
    risk-service       FtpService                FTP_CURVE `behavioural` life

WHY THE SHIPPED SEED CANNOT DEMONSTRATE THIS ON ITS OWN
=======================================================
The seeder currently works AROUND the missing rule: every declared alias also gets its own literal
row (`FACILITY_MASTER` rows for LC / BG / PROJECT_FINANCE, `CP_MASTER` templates for LC / BG /
PROJECT_FINANCE, and `FTP_CURVE.behavioural` keyed by LC / BG / PROJECT_FINANCE directly). With
those rows present the literal always wins, so shipped behaviour is byte-identical before and after
the fix — which is assertion group 6, not a gap in it. To show the CANONICAL FALLBACK actually
firing, this suite AUTHORS a new alias through maker-checker (a bank adding its own product name)
that has no literal row of its own. That doubles as proof the vocabulary really is CONFIG: a
brand-new alias starts resolving after a cache invalidate, with no code change and no redeploy.

A NOTE ON WHY EACH SCENARIO GETS ITS OWN DEAL
=============================================
Both observation points are guarded: `POST /limits/api/limits/build/{ref}` 409s when a tree already
exists, and CP seeding skips a facility that already has rows. Re-driving one deal would therefore
measure the FIRST resolution forever. Each vocabulary state consequently gets a fresh deal, which is
also the more honest test — it proves the resolution happens at build time from live config.

WHAT IS ASSERTED
================

 1. THE DECLARED RULE — the registry publishes `LITERAL_THEN_CANONICAL`; LC resolves ALIAS ->
    LETTER_OF_CREDIT, LETTER_OF_CREDIT resolves CANONICAL, a CAM_* value resolves
    NOT_A_FACILITY_TYPE with a NULL canonicalCode, and a NINTH CAM format nobody declared by name
    is still excluded by the `CAM_` PREFIX rule.

 2. ALIAS AND CANONICAL AGREE — for every consumer changed, the alias `LC` and its canonical code
    `LETTER_OF_CREDIT` produce the SAME answer: the same limit-node classification
    (NON_FUND_BASED), the same CP template (identical CP codes), the same drawing-power framing and
    the same capital CCF. An alias is required to be a pure synonym, which is the property that
    makes collapsing one safe.

 3. THE CANONICAL FALLBACK FIRES — a newly authored alias with NO config row of its own inherits
    its canonical type's answer: the limit node classifies FUND_BASED (from TERM_LOAN) instead of
    staying null, and the CP register seeds TERM_LOAN's template instead of ZERO CPs. Zero CPs is
    not a cosmetic miss — the pre-disbursement gate fails CLOSED on an empty register, so the old
    behaviour was an unsatisfiable gate rather than an error.
    A second alias, of the REVOLVING canonical type WORKING_CAPITAL, proves classification and
    revolving-ness now read from ONE vocabulary. They must not diverge: a node classified
    FUND_BASED but flagged non-revolving is measured on `cumulativeDrawn`, which a RELEASE never
    reduces, so an aliased revolving line would never regain headroom and would exhaust its limit
    permanently.

 4. AN AUTHORED LITERAL STILL WINS — the rule's actual content. The same alias key gets its OWN
    `FACILITY_MASTER` row carrying the OPPOSITE classification to its canonical type
    (NON_FUND_BASED against TERM_LOAN's FUND_BASED) and its own `CP_MASTER` template. The literal
    must win. Because the two answers are deliberately opposite, this cannot pass by coincidence —
    it fails the moment the resolver collapses an alias before looking up what was authored.
    The shipped `FTP_CURVE.behavioural` is the same proof on the pricing path: it authors a
    behavioural life for the ALIAS `LC` (6 months, CONTINGENT) and none for LETTER_OF_CREDIT, so a
    deal typed LC must still price off CONTINGENT/6. Collapsing it first would silently swap a
    pricing input for the CONTRACTUAL fallback.

 5. A CAM FORMAT NEVER FALLS THROUGH — a facility typed `CAM_TERM_LOAN` classifies UNKNOWN (never
    FUND_BASED, despite TERM_LOAN sitting inside its name), seeds no product CP template, and reads
    UNKNOWN in the drawing-power assessment. Even DECLARING it an alias cannot reopen the
    fall-through: `NOT_A_FACILITY_TYPE` is evaluated first, so a bad vocabulary edit cannot turn a
    memo layout into a product.

 6. A PLAIN CANONICAL KEY IS BYTE-IDENTICAL — TERM_LOAN / WORKING_CAPITAL resolve exactly as they
    did: FUND_BASED, their own CP templates, CCF 1.0, and the shipped alias rows keep answering for
    LC / BG / PROJECT_FINANCE. Only a previously-MISSING lookup starts succeeding.

 7. REVOLVING PROVENANCE (R10-L) — `revolving` is a primitive boolean NOT NULL, so a stored
    `false` says BOTH "the governed vocabulary says this line does not revolve" AND "nothing could
    tell us". The second is not harmless: a non-revolving line is measured on `cumulativeDrawn`,
    GROSS LIFETIME DRAWS that a RELEASE deliberately never reduces, and portfolio-service's RAROC
    roll-up publishes the same choice up FACILITY -> TRANSACTION -> CIF -> GROUP. A consumer-side
    presence test CANNOT catch it (the column is never absent from the JSON), so the distinction is
    manufactured at the producer as `revolvingSource`. Asserted: a brand-new CANONICAL product
    authored REVOLVING in the governed FACILITY_MASTER is now revolving (the built-in Java set is a
    vocabulary a bank cannot extend, and it is no longer the decider); a line nobody could resolve
    reads UNDETERMINED and is DISTINGUISHABLE from a governed non-revolving one carrying the
    identical boolean; the built-in set survives as an explicitly labelled BUILTIN_FALLBACK, because
    a config outage must not make every line non-revolving; the obligor root's `false` is
    definitional (NOT_A_LINE); UTILISE-then-RELEASE proves the flag decides a real figure; and
    re-resolution against the master closes the "no way back" — restoring the headroom the false
    negative had permanently consumed, idempotently, and never overruling a human's EXPLICIT flag.

 8. CLOSING INVARIANTS — the authoritative rating grade / model grade / PD / LGD / EAD, the booked
    capital RWA / capitalRequired / applied risk weight, and the pricing of record are byte-identical
    across the whole run, including across every vocabulary edit. Resolution decides which KEY is
    read; it never produces a figure.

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

# Services whose resolver caches the published vocabulary. Authoring a new alias must be followed
# by an invalidate on each, or the cache TTL decides whether this suite passes.
RESOLVER_SERVICES = ["limits", "decision", "risk", "portfolio"]

DEAL_AMOUNT = 40_000_000

# The canonical type the authored alias points at, and its shipped classification. FUND_BASED is
# deliberately the OPPOSITE of the literal row authored in section 5, so "the literal wins" cannot
# pass by coincidence.
ALIAS_TARGET = "TERM_LOAN"
ALIAS_TARGET_CLASSIFICATION = "FUND_BASED"
LITERAL_CLASSIFICATION = "NON_FUND_BASED"

DECLARED_CAM = "CAM_TERM_LOAN"
# A ninth CAM format nobody declares BY NAME — only the `CAM_` prefix rule can exclude it.
UNDECLARED_CAM = "CAM_ZZ_UNSEEN_FORMAT"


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


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SEQ = [0]


def counterparty(tag):
    SEQ[0] += 1
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Aliasres {tag} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"ALIASR{tag}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    return must(st, cp, "counterparty " + tag)


def deal(tag, headline_type, facility_types=()):
    """counterparty -> app -> facilities -> spread -> confirm -> rate -> capital -> pricing.

    `headline_type` is the APPLICATION-level facilityType, which is what the deal-level FTP and the
    single-figure capital CCF resolve against. Returns (reference, {facilityType: facilityRef}).
    """
    cp = counterparty(tag)
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": headline_type,
        "requestedAmount": DEAL_AMOUNT, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": DEAL_AMOUNT * 2, "secured": True},
        actor="rm.user")
    reference = must(st, app, "application " + tag)["reference"]

    refs = {}
    for ft in facility_types:
        st, f = call("POST", f"/origination/api/applications/{reference}/facilities", {
            "facilityType": ft, "amount": 8_000_000, "currency": "INR",
            "tenorMonths": 36, "purpose": "Working capital"}, actor="rm.user")
        refs[ft] = must(st, f, f"facility {ft} on {tag}")["reference"]

    call("POST", f"/origination/api/applications/{reference}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{reference}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{reference}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/capital", actor="credit.ops")
    call("POST", f"/risk/api/risk/{reference}/pricing", actor="rm.user")
    return reference, refs


def det_snapshot(reference):
    """The authoritative deterministic figures: rating + booked capital + pricing of record."""
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    r = s.get("rating") or {}
    cap = s.get("capital") or {}
    pr = s.get("pricing") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"), "pd": r.get("pd"),
            "lgd": r.get("lgd"), "ead": r.get("ead"),
            "rwa": cap.get("rwa"), "capitalRequired": cap.get("capitalRequired"),
            "appliedRiskWeight": cap.get("appliedRiskWeight"),
            "recommendedRate": pr.get("recommendedRate"), "raroc": pr.get("raroc")}


def per_facility_ccf(reference):
    """{facilityType: ccf} off the MULTI-FACILITY capital trace.

    CapitalEngine has two shapes: a deal with no facility rows gets a single-figure trace carrying a
    top-level `ccf`; a multi-facility deal gets `method` / `facilityCount` / `perFacility` and no
    top-level `ccf`. capital_ccf() reads the former, this reads the latter.
    """
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return {}
    rows = ((s.get("capital") or {}).get("trace") or {}).get("perFacility") or []
    return {r.get("facilityType"): r.get("ccf") for r in rows if isinstance(r, dict)}


def capital_ccf(reference):
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    trace = (s.get("capital") or {}).get("trace") or {}
    return trace.get("ccf")


def pricing_ftp(reference):
    """The FTP sub-breakdown of the pricing of record — behaviourType / behaviouralMonths."""
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return {}
    ftp = ((s.get("pricing") or {}).get("breakdown") or {}).get("ftp")
    return ftp if isinstance(ftp, dict) else {}


def invalidate_resolvers():
    """Drop every service's cached facility-type vocabulary so an authored alias applies NOW."""
    for svc in RESOLVER_SERVICES:
        call("POST", f"/{svc}/api/facility-types/cache/invalidate", actor="credit.ops")


def author_master(master_type, record_key, payload, label, jurisdiction=None):
    body = {"recordKey": record_key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    st, sub = call("POST", f"/config/api/masters/{master_type}", body, actor=MASTER_MAKER)
    sub = must(st, sub, label + " submit")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=MASTER_CHECKER)
    out = must(st, ap, label + " approve")
    invalidate_resolvers()
    return out


def resolve(value):
    st, r = call("GET", f"/config/api/facility-types/resolve/{value}")
    return r if st == 200 and isinstance(r, dict) else {}


def build_tree(reference):
    st, tree = call("POST", f"/limits/api/limits/build/{reference}", actor="credit.ops")
    return must(st, tree, "limit tree build " + reference)


def node_classification(reference, facility_type):
    """Classification of the limit node built for a facility of this productType.

    Returns the sentinel '<no-node>' when no node was built at all, so a missing node is never
    silently indistinguishable from an unclassified one.
    """
    st, rows = call("GET", f"/limits/api/limits/by-application?applicationRef={reference}")
    if st != 200 or not isinstance(rows, list):
        return "<no-rows>"
    for n in rows:
        if (n.get("productType") or "").upper() == facility_type.upper():
            return n.get("classification")
    return "<no-node>"


def node_revolving(reference, facility_type):
    """The revolving flag of the limit node built for a facility of this productType."""
    st, rows = call("GET", f"/limits/api/limits/by-application?applicationRef={reference}")
    if st != 200 or not isinstance(rows, list):
        return "<no-rows>"
    for n in rows:
        if (n.get("productType") or "").upper() == facility_type.upper():
            return n.get("revolving")
    return "<no-node>"


def seed_cps(reference):
    st, seeded = call("POST", f"/decision/api/cps/{reference}/seed", actor="cad.ops")
    return must(st, seeded, "CP seed " + reference)


def cp_codes(reference, facility_ref):
    st, rows = call("GET", f"/decision/api/cps/{reference}?facilityRef={facility_ref}")
    if st != 200 or not isinstance(rows, list):
        return []
    return sorted(r.get("code") for r in rows if r.get("code"))


def drawing_power(reference, facility_ref):
    st, a = call("POST", f"/portfolio/api/portfolio/exposures/{reference}/drawing-power", {
        "facilityRef": facility_ref, "stock": 12_000_000, "debtors": 9_000_000,
        "creditors": 3_000_000, "sanctionedLimit": 8_000_000, "outstanding": 5_000_000,
        "currency": "INR", "debtorsOver90Days": 500_000}, actor="credit.ops")
    if st != 200 or not isinstance(a, dict):
        return {"facilityClassification": f"<HTTP {st}>"}
    return a


STAMP = datetime.datetime.now().strftime("%H%M%S")
# A bank's own product name for a term loan. Not in the shipped vocabulary, so nothing can resolve
# it until the alias is authored — which is what makes it a clean probe.
NEW_ALIAS = f"HXTL{STAMP}"
# A second bank product name, aliased to a REVOLVING canonical type. Deliberately contains neither
# "REVOLV" nor any name in limit-service's built-in revolving set, so only the vocabulary can decide
# it is revolving — which is what makes it a probe for the classification/revolving split.
REVOLVING_ALIAS = f"HXWC{STAMP}"
REVOLVING_TARGET = "WORKING_CAPITAL"

# ============================================================ 1. the declared rule
print("== 1. The registry's DECLARED rule ==")

st, reg = call("GET", "/config/api/facility-types")
reg = must(st, reg, "facility-type registry")
check("registry declares the resolution rule LITERAL_THEN_CANONICAL",
      reg.get("resolutionRule") == "LITERAL_THEN_CANONICAL", str(reg.get("resolutionRule")))

r_lc, r_loc = resolve("LC"), resolve("LETTER_OF_CREDIT")
check("LC resolves as an ALIAS of LETTER_OF_CREDIT",
      r_lc.get("status") == "ALIAS" and r_lc.get("canonicalCode") == "LETTER_OF_CREDIT", str(r_lc))
check("the resolve endpoint echoes the SAME rule as the registry listing (one config record, one "
      "answer)", r_lc.get("resolutionRule") == reg.get("resolutionRule"),
      str(r_lc.get("resolutionRule")))
check("LETTER_OF_CREDIT resolves as CANONICAL (its own code, not an alias)",
      r_loc.get("status") == "CANONICAL" and r_loc.get("canonicalCode") == "LETTER_OF_CREDIT",
      str(r_loc))
check("the alias and its canonical code agree on the fund/non-fund classification — an alias must "
      "be a pure synonym, which is what makes collapsing it safe",
      r_lc.get("classification") == r_loc.get("classification") == "NON_FUND_BASED",
      f"{r_lc.get('classification')} vs {r_loc.get('classification')}")

r_bg, r_pf = resolve("BG"), resolve("PROJECT_FINANCE")
check("BG resolves as an ALIAS of BANK_GUARANTEE",
      r_bg.get("status") == "ALIAS" and r_bg.get("canonicalCode") == "BANK_GUARANTEE", str(r_bg))
check("PROJECT_FINANCE resolves as an ALIAS of PROJECT_LOAN",
      r_pf.get("status") == "ALIAS" and r_pf.get("canonicalCode") == "PROJECT_LOAN", str(r_pf))

r_cam = resolve(DECLARED_CAM)
check(f"{DECLARED_CAM} is NOT a facility type and carries NO canonical code — a CAM format is a "
      "document layout, so there is nothing for it to fall through to",
      r_cam.get("status") == "NOT_A_FACILITY_TYPE" and r_cam.get("canonicalCode") is None,
      str(r_cam))
check("a CAM format is given no fund/non-fund classification at all (classifying one is a category "
      "error, not a missing default)", r_cam.get("classification") is None,
      str(r_cam.get("classification")))

r_cam9 = resolve(UNDECLARED_CAM)
check(f"{UNDECLARED_CAM} — a ninth CAM format nobody declared BY NAME — is still excluded by the "
      "CAM_ PREFIX rule",
      r_cam9.get("status") == "NOT_A_FACILITY_TYPE" and r_cam9.get("canonicalCode") is None,
      str(r_cam9))
check("SCF_VENDOR — the same category error without the CAM_ prefix — is NOT a facility type",
      resolve("SCF_VENDOR").get("status") == "NOT_A_FACILITY_TYPE", str(resolve("SCF_VENDOR")))
check("a name the vocabulary has never heard of resolves UNKNOWN, not silently canonical",
      resolve(NEW_ALIAS).get("status") == "UNKNOWN"
      and resolve(NEW_ALIAS).get("canonicalCode") is None, str(resolve(NEW_ALIAS)))

# ============================================================ 2. fixtures
print("\n== 2. Fixtures — deals carrying alias, canonical and CAM-format facilities ==")

MAIN_FACILITIES = ("LC", "LETTER_OF_CREDIT", "TERM_LOAN", "WORKING_CAPITAL", DECLARED_CAM)
# Headline type LC: the deal-level FTP and the single-figure capital CCF resolve against THIS.
ref_main, fac_main = deal("M" + STAMP, "LC", MAIN_FACILITIES)
det0_main = det_snapshot(ref_main)
check("fixture deal is rated, capitalised and priced",
      det0_main is not None and det0_main["finalGrade"] and det0_main["rwa"] is not None
      and det0_main["recommendedRate"] is not None, str(det0_main))

# Canonical-keyed comparison deals for the CCF / FTP assertions.
ref_loc, _ = deal("L" + STAMP, "LETTER_OF_CREDIT")
ref_tl, _ = deal("T" + STAMP, "TERM_LOAN")
# ...and an alias-keyed deal with NO facilities, for the CCF comparison specifically.
# CapitalEngine has TWO paths: a deal with no facility rows takes the single-figure path, whose
# trace carries a top-level `ccf`; a MULTI-FACILITY deal takes the per-facility path, whose trace
# carries `method` / `facilityCount` / `perFacility` and NO top-level `ccf` at all. Comparing
# ref_main (six facilities) against ref_loc (none) therefore compared two different trace shapes and
# read None for the alias side — the assertion looked like an alias-resolution failure when the two
# deals were simply not comparable. Both sides of the CCF comparison must take the SAME path.
ref_lc_plain, _ = deal("P" + STAMP, "LC")
det0_loc, det0_tl = det_snapshot(ref_loc), det_snapshot(ref_tl)

build_tree(ref_main)
seed_cps(ref_main)

# ============================================================ 3. alias and canonical agree
print("\n== 3. ALIAS and CANONICAL produce the SAME answer ==")

cls_lc = node_classification(ref_main, "LC")
cls_loc = node_classification(ref_main, "LETTER_OF_CREDIT")
check("limit-service: LC and LETTER_OF_CREDIT classify IDENTICALLY (NON_FUND_BASED)",
      cls_lc == cls_loc == "NON_FUND_BASED", f"LC={cls_lc} LETTER_OF_CREDIT={cls_loc}")

cps_lc = cp_codes(ref_main, fac_main["LC"])
cps_loc = cp_codes(ref_main, fac_main["LETTER_OF_CREDIT"])
check("decision-service: LC and LETTER_OF_CREDIT seed the SAME CP template (identical CP codes)",
      cps_lc and cps_lc == cps_loc, f"LC={cps_lc} LETTER_OF_CREDIT={cps_loc}")

ccf_lc, ccf_loc = capital_ccf(ref_lc_plain), capital_ccf(ref_loc)
check("risk-service: a deal typed LC books the IDENTICAL CCF to one typed LETTER_OF_CREDIT",
      ccf_lc is not None and ccf_lc == ccf_loc, f"LC={ccf_lc} LETTER_OF_CREDIT={ccf_loc}")
# The shipped capital pack maps LETTER_OF_CREDIT -> ccf_direct_credit_substitute (1.00), which is
# also the conservative default the switch already applied. The aliased lookup therefore finds a
# MAPPING where it previously found none while the NUMBER stays 1.0 — no capital figure moves.
check("risk-service: that CCF is the conservative 1.0 the default already gave, so finding the "
      "shipped LETTER_OF_CREDIT mapping through the alias moves no capital figure",
      ccf_lc is not None and abs(float(ccf_lc) - 1.0) < 1e-9, str(ccf_lc))

# ============================================================ 4. plain canonical is byte-identical
print("\n== 4. A plain CANONICAL key is BYTE-IDENTICAL to before ==")

cls_tl = node_classification(ref_main, "TERM_LOAN")
cls_wc = node_classification(ref_main, "WORKING_CAPITAL")
check("limit-service: TERM_LOAN and WORKING_CAPITAL are both FUND_BASED, exactly as before",
      cls_tl == cls_wc == "FUND_BASED", f"TERM_LOAN={cls_tl} WORKING_CAPITAL={cls_wc}")

cps_tl = cp_codes(ref_main, fac_main["TERM_LOAN"])
cps_wc = cp_codes(ref_main, fac_main["WORKING_CAPITAL"])
check("decision-service: each canonical type still seeds its OWN template (both non-empty and "
      "different from each other)",
      cps_tl and cps_wc and cps_tl != cps_wc, f"TERM_LOAN={cps_tl} WORKING_CAPITAL={cps_wc}")
check("the LC template is genuinely the LC one, not TERM_LOAN's borrowed by accident",
      cps_lc != cps_tl, f"LC={cps_lc} TERM_LOAN={cps_tl}")

check("limit-service: the shipped revolving flags are byte-identical — LC and WORKING_CAPITAL "
      "revolving, TERM_LOAN not",
      node_revolving(ref_main, "LC") is True
      and node_revolving(ref_main, "WORKING_CAPITAL") is True
      and node_revolving(ref_main, "TERM_LOAN") is False,
      f"LC={node_revolving(ref_main, 'LC')} WC={node_revolving(ref_main, 'WORKING_CAPITAL')} "
      f"TL={node_revolving(ref_main, 'TERM_LOAN')}")

ccf_tl = capital_ccf(ref_tl)
check("risk-service: a funded CANONICAL type keeps its byte-identical CCF of 1.0",
      ccf_tl is not None and abs(float(ccf_tl) - 1.0) < 1e-9, str(ccf_tl))

# ============================================================ 5. an authored LITERAL wins (FTP)
print("\n== 5. An AUTHORED LITERAL wins over the canonical fallback — the pricing path ==")

# The shipped FTP_CURVE authors a behavioural life for the ALIAS `LC` (6 months, CONTINGENT) and
# NONE for LETTER_OF_CREDIT. Collapsing the alias before the lookup would swap that authored
# pricing input for the CONTRACTUAL fallback — so this is the load-bearing case for the rule.
ftp_lc, ftp_loc = pricing_ftp(ref_main), pricing_ftp(ref_loc)
check("risk-service FTP: a deal typed LC prices off the AUTHORED LC behavioural life "
      "(CONTINGENT / 6 months), NOT the canonical LETTER_OF_CREDIT the curve never names",
      ftp_lc.get("behaviourType") == "CONTINGENT"
      and abs(float(ftp_lc.get("behaviouralMonths", -1)) - 6.0) < 1e-9, str(ftp_lc))
check("risk-service FTP: the canonical LETTER_OF_CREDIT has no authored behavioural entry and "
      "falls back to CONTRACTUAL — the alias direction is one-way, exactly as declared",
      ftp_loc.get("behaviourType") == "CONTRACTUAL", str(ftp_loc))
check("the two therefore DIFFER — which is the proof the alias did not shadow the literal: had it, "
      "LC would read CONTRACTUAL too and a pricing input would have moved silently",
      ftp_lc.get("behaviourType") != ftp_loc.get("behaviourType"),
      f"LC={ftp_lc.get('behaviourType')} LETTER_OF_CREDIT={ftp_loc.get('behaviourType')}")

# ============================================================ 6. the canonical fallback fires
print("\n== 6. The CANONICAL FALLBACK fires for a newly AUTHORED alias (the vocabulary is CONFIG) ==")

ref_pre, fac_pre = deal("P" + STAMP, "TERM_LOAN", (NEW_ALIAS,))
build_tree(ref_pre)
seed_cps(ref_pre)
check(f"BEFORE the alias is authored, {NEW_ALIAS} has NO limit classification — nothing can resolve "
      "a name the vocabulary has never heard of",
      node_classification(ref_pre, NEW_ALIAS) is None,
      str(node_classification(ref_pre, NEW_ALIAS)))
check(f"BEFORE the alias is authored, {NEW_ALIAS} seeds ZERO conditions precedent — and because the "
      "pre-disbursement gate fails CLOSED on an empty register, that is an unsatisfiable gate",
      cp_codes(ref_pre, fac_pre[NEW_ALIAS]) == [], str(cp_codes(ref_pre, fac_pre[NEW_ALIAS])))

# Author the bank's own product name as an alias of TERM_LOAN — through maker-checker, in CONFIG.
# The alias map is NEVER a Java constant, and this is what proves it.
st, records = call("GET", "/config/api/masters/FACILITY_TYPE_REGISTRY")
records = must(st, records, "registry master listing")
shipped = None
for rec in records if isinstance(records, list) else []:
    if str(rec.get("recordKey")).lower() == "default" and isinstance(rec.get("payload"), dict):
        shipped = rec["payload"]
        break
if shipped is None:
    print("  ERROR the FACILITY_TYPE_REGISTRY 'default' master record is absent — the vocabulary is "
          "not authored, so no consumer can resolve an alias at all")
    sys.exit(1)

vocab = json.loads(json.dumps(shipped))       # deep copy; never mutate the served payload
vocab.setdefault("aliases", {})[NEW_ALIAS] = ALIAS_TARGET
vocab["aliases"][REVOLVING_ALIAS] = REVOLVING_TARGET
author_master("FACILITY_TYPE_REGISTRY", "default", vocab,
              f"aliases {NEW_ALIAS}->{ALIAS_TARGET}, {REVOLVING_ALIAS}->{REVOLVING_TARGET}")

r_new = resolve(NEW_ALIAS)
check(f"{NEW_ALIAS} now resolves as an ALIAS of {ALIAS_TARGET} — authored in CONFIG through "
      "maker-checker, with no code change and no redeploy",
      r_new.get("status") == "ALIAS" and r_new.get("canonicalCode") == ALIAS_TARGET, str(r_new))

ref_fb, fac_fb = deal("F" + STAMP, "TERM_LOAN", (NEW_ALIAS, REVOLVING_ALIAS))
build_tree(ref_fb)
seed_cps(ref_fb)
check(f"limit-service: {NEW_ALIAS} INHERITS {ALIAS_TARGET}'s classification "
      f"({ALIAS_TARGET_CLASSIFICATION}) through the canonical fallback — it was null before",
      node_classification(ref_fb, NEW_ALIAS) == ALIAS_TARGET_CLASSIFICATION,
      str(node_classification(ref_fb, NEW_ALIAS)))
cps_fb = cp_codes(ref_fb, fac_fb[NEW_ALIAS])
check(f"decision-service: {NEW_ALIAS} now seeds {ALIAS_TARGET}'s CP template through the canonical "
      "fallback, so the pre-disbursement gate becomes satisfiable",
      cps_fb and cps_fb == cps_tl, f"{cps_fb} vs TERM_LOAN {cps_tl}")

# Classification and revolving-ness must come from the SAME vocabulary. When they disagree, a
# node classified FUND_BASED but flagged non-revolving is measured on cumulativeDrawn, which a
# RELEASE never reduces — so the line would never regain headroom and would exhaust permanently.
check(f"limit-service: {REVOLVING_ALIAS} inherits {REVOLVING_TARGET}'s classification AND its "
      "REVOLVING flag — the two decisions about one product read from one vocabulary, so an "
      "aliased revolving line cannot end up measured on cumulativeDrawn and never regain headroom",
      node_classification(ref_fb, REVOLVING_ALIAS) == "FUND_BASED"
      and node_revolving(ref_fb, REVOLVING_ALIAS) is True,
      f"classification={node_classification(ref_fb, REVOLVING_ALIAS)} "
      f"revolving={node_revolving(ref_fb, REVOLVING_ALIAS)}")
check(f"limit-service: {NEW_ALIAS} (aliased to the NON-revolving {ALIAS_TARGET}) is correctly NOT "
      "flagged revolving — the vocabulary is consulted, not assumed",
      node_revolving(ref_fb, NEW_ALIAS) is False, str(node_revolving(ref_fb, NEW_ALIAS)))

st, booked = call("POST", f"/portfolio/api/portfolio/exposures/{ref_fb}/register", actor="credit.ops")
must(st, booked, "book exposure " + ref_fb)
check(f"portfolio-service: {NEW_ALIAS} is framed {ALIAS_TARGET_CLASSIFICATION} in the drawing-power "
      "assessment through the same fallback",
      drawing_power(ref_fb, fac_fb[NEW_ALIAS]).get("facilityClassification")
      == ALIAS_TARGET_CLASSIFICATION,
      str(drawing_power(ref_fb, fac_fb[NEW_ALIAS]).get("facilityClassification")))

# ============================================================ 7. the literal beats the canonical
print("\n== 7. The AUTHORED LITERAL beats the canonical fallback — the rule's actual content ==")

# Give the SAME alias key its own rows, carrying the OPPOSITE classification to its canonical type.
author_master("FACILITY_MASTER", NEW_ALIAS,
              {"classification": LITERAL_CLASSIFICATION, "type": "REVOLVING", "category": "SHORT_TERM"},
              f"literal FACILITY_MASTER row for {NEW_ALIAS}")
author_master("CP_MASTER", NEW_ALIAS,
              {"items": [{"code": "CP-OWN", "title": "Alias-specific condition", "mandatory": True}]},
              f"literal CP_MASTER template for {NEW_ALIAS}")

ref_lit, fac_lit = deal("W" + STAMP, "TERM_LOAN", (NEW_ALIAS,))
build_tree(ref_lit)
seed_cps(ref_lit)

cls_lit = node_classification(ref_lit, NEW_ALIAS)
check(f"limit-service: with its OWN row authored, {NEW_ALIAS} classifies {LITERAL_CLASSIFICATION} — "
      f"the AUTHORED LITERAL beat the canonical fallback ({ALIAS_TARGET_CLASSIFICATION}). The two "
      "are deliberately opposite, so this cannot pass by coincidence",
      cls_lit == LITERAL_CLASSIFICATION,
      f"got {cls_lit}; expected the literal {LITERAL_CLASSIFICATION}, not the canonical "
      f"{ALIAS_TARGET_CLASSIFICATION}")
check("the value is STILL declared an alias — the literal won the LOOKUP without withdrawing the "
      "alias declaration", resolve(NEW_ALIAS).get("status") == "ALIAS", str(resolve(NEW_ALIAS)))

cps_lit = cp_codes(ref_lit, fac_lit[NEW_ALIAS])
check(f"decision-service: {NEW_ALIAS}'s OWN CP template wins over {ALIAS_TARGET}'s — CP-OWN is "
      "seeded and the canonical template is not borrowed",
      cps_lit == ["CP-OWN"], f"{cps_lit} (TERM_LOAN's is {cps_tl})")

st, booked = call("POST", f"/portfolio/api/portfolio/exposures/{ref_lit}/register", actor="credit.ops")
must(st, booked, "book exposure " + ref_lit)
check(f"portfolio-service: {NEW_ALIAS} reads its AUTHORED literal classification "
      f"({LITERAL_CLASSIFICATION}), not {ALIAS_TARGET}'s",
      drawing_power(ref_lit, fac_lit[NEW_ALIAS]).get("facilityClassification")
      == LITERAL_CLASSIFICATION,
      str(drawing_power(ref_lit, fac_lit[NEW_ALIAS]).get("facilityClassification")))

# ============================================================ 8. a CAM format never falls through
print("\n== 8. A CAM FORMAT resolves as unknown and NEVER falls through ==")

cls_cam = node_classification(ref_main, DECLARED_CAM)
check(f"limit-service: {DECLARED_CAM} carries NO classification — a memo layout has no fund/non-fund "
      "nature, so it must not borrow one", cls_cam is None, str(cls_cam))
check(f"limit-service: {DECLARED_CAM} specifically did NOT inherit TERM_LOAN's FUND_BASED even "
      "though TERM_LOAN sits inside its name",
      cls_cam != "FUND_BASED", str(cls_cam))
check(f"decision-service: {DECLARED_CAM} did not borrow TERM_LOAN's CP template",
      cp_codes(ref_main, fac_main[DECLARED_CAM]) != cps_tl,
      f"{cp_codes(ref_main, fac_main[DECLARED_CAM])} vs TERM_LOAN {cps_tl}")

st, booked = call("POST", f"/portfolio/api/portfolio/exposures/{ref_main}/register", actor="credit.ops")
must(st, booked, "book exposure " + ref_main)
check(f"portfolio-service: {DECLARED_CAM} reads UNKNOWN and never borrows a classification",
      drawing_power(ref_main, fac_main[DECLARED_CAM]).get("facilityClassification") == "UNKNOWN",
      str(drawing_power(ref_main, fac_main[DECLARED_CAM]).get("facilityClassification")))

# A contradictory vocabulary edit must NOT reopen the fall-through: NOT_A_FACILITY_TYPE is evaluated
# before the canonical fallback, so declaring a CAM format an alias cannot make it a product.
vocab_bad = json.loads(json.dumps(vocab))
vocab_bad.setdefault("aliases", {})[DECLARED_CAM] = ALIAS_TARGET
author_master("FACILITY_TYPE_REGISTRY", "default", vocab_bad,
              f"contradictory alias {DECLARED_CAM}->{ALIAS_TARGET}")

ref_cam, fac_cam = deal("C" + STAMP, "TERM_LOAN", (DECLARED_CAM,))
build_tree(ref_cam)
check(f"even with {DECLARED_CAM} WRONGLY declared an alias of {ALIAS_TARGET}, it STILL does not "
      "classify — 'not a facility type' is evaluated before the canonical fallback, so a bad "
      "vocabulary edit cannot reopen the category error",
      node_classification(ref_cam, DECLARED_CAM) != ALIAS_TARGET_CLASSIFICATION,
      str(node_classification(ref_cam, DECLARED_CAM)))

# Restore the vocabulary to shipped-plus-the-legitimate-alias so the run leaves config sane.
author_master("FACILITY_TYPE_REGISTRY", "default", vocab, "restore vocabulary")
check("the vocabulary is restored and the CAM exclusion still holds",
      resolve(DECLARED_CAM).get("status") == "NOT_A_FACILITY_TYPE", str(resolve(DECLARED_CAM)))

# ============================================================ 9. the alias rows still answer
print("\n== 9. The shipped ALIAS rows keep answering (nothing was withdrawn) ==")

check("portfolio-service: a facility typed LC is framed NON_FUND_BASED — drawing power is a "
      "fund-based concept, so the framing has to be right",
      drawing_power(ref_main, fac_main["LC"]).get("facilityClassification") == "NON_FUND_BASED",
      str(drawing_power(ref_main, fac_main["LC"]).get("facilityClassification")))
check("portfolio-service: a plain CANONICAL TERM_LOAN is FUND_BASED, byte-identical to before",
      drawing_power(ref_main, fac_main["TERM_LOAN"]).get("facilityClassification") == "FUND_BASED",
      str(drawing_power(ref_main, fac_main["TERM_LOAN"]).get("facilityClassification")))

for svc in RESOLVER_SERVICES:
    st, inv = call("POST", f"/{svc}/api/facility-types/cache/invalidate", actor="credit.ops")
    check(f"{svc}: the resolver exposes a cache-invalidate hook reporting the rule it applies",
          st == 200 and isinstance(inv, dict)
          and inv.get("resolutionRule") == "LITERAL_THEN_CANONICAL", f"HTTP {st} {inv}")

# A cold cache must resolve identically — invalidation is a cache operation, not a behaviour change.
ref_cold, fac_cold = deal("X" + STAMP, "TERM_LOAN", ("LC", NEW_ALIAS))
build_tree(ref_cold)
check("after invalidating every cache, a fresh build resolves identically — the vocabulary is "
      "re-fetched, not re-invented",
      node_classification(ref_cold, "LC") == "NON_FUND_BASED"
      and node_classification(ref_cold, NEW_ALIAS) == LITERAL_CLASSIFICATION,
      f"LC={node_classification(ref_cold, 'LC')} "
      f"{NEW_ALIAS}={node_classification(ref_cold, NEW_ALIAS)}")

# ============================================================ 10. revolving PROVENANCE (R10-L)
print("\n== 10. REVOLVING PROVENANCE — 'we could not determine it' is a STATE, not a silent false ==")

# `limit_nodes.revolving` is a primitive boolean NOT NULL, so a stored `false` means BOTH "the
# governed vocabulary says this line does not revolve" AND "nothing could tell us". The second one
# is not harmless: LimitNode.available() measures a non-revolving line on `cumulativeDrawn` — GROSS
# LIFETIME DRAWS, which a RELEASE deliberately never reduces — and portfolio-service's RAROC roll-up
# publishes the same choice up FACILITY -> TRANSACTION -> CIF -> GROUP. A working-capital line drawn
# and repaid ten times that was persisted revolving = false therefore reports ten gross draws as
# utilised, permanently.
#
# A CONSUMER-side presence test cannot catch this, and that is not a matter of taste: the column is
# a primitive boolean with nullable = false and /by-application returns the raw entity, so
# `revolving` is ALWAYS present in the JSON and a test for its absence can never fire. The
# distinction has to be MANUFACTURED at the producer, which is what `revolvingSource` is.
#
# `HXRV…` is the load-bearing probe: a brand-new CANONICAL product name (NOT an alias of anything)
# authored REVOLVING in the governed FACILITY_MASTER. It is absent from limit-service's built-in
# Java set and contains no "REVOLV" substring, so nothing but the governed master can decide it —
# which is exactly the case the built-in set cannot be extended to cover.
GOV_REVOLVING = f"HXRV{STAMP}"
# Authored NOWHERE: no FACILITY_MASTER row, no alias declaration, not in the built-in set.
NEVER_AUTHORED = f"HXZZ{STAMP}"
# In limit-service's built-in LAST-RESORT set, with no FACILITY_MASTER row of its own and no alias
# declaration — so the fallback, and only the fallback, can answer for it.
BUILTIN_ONLY = "CC"


def node_row(reference, product_type):
    """The RAW limit-node entity for a facility of this productType (what portfolio-service reads)."""
    st, rows = call("GET", f"/limits/api/limits/by-application?applicationRef={reference}")
    if st != 200 or not isinstance(rows, list):
        return {}
    for n in rows:
        if (n.get("productType") or "").upper() == product_type.upper():
            return n
    return {}


def root_row(reference):
    st, rows = call("GET", f"/limits/api/limits/by-application?applicationRef={reference}")
    if st != 200 or not isinstance(rows, list):
        return {}
    return next((n for n in rows if n.get("level") == 0), {})


def view_row(cif, node_ref):
    """The same node through the NodeView projection (the tree view the UI renders)."""
    st, tree = call("GET", f"/limits/api/limits/view?cif={cif}")
    if st != 200 or not isinstance(tree, dict):
        return {}
    return next((n for n in tree.get("nodes", []) if n.get("reference") == node_ref), {})


def line_available(cif, node_ref):
    return (view_row(cif, node_ref) or {}).get("available")


def drill(cif, node_ref, amount):
    """UTILISE then RELEASE the same amount, and report the headroom that came back."""
    before = line_available(cif, node_ref)
    st, u = call("POST", "/limits/api/limits/utilise",
                 {"cif": cif, "productProcessor": "FINACLE",
                  "actions": [{"lineId": node_ref, "action": "UTILISE", "amount": amount,
                               "currency": "INR", "transactionRef": f"R10L-U-{node_ref}"}]},
                 actor="product.processor")
    must(st, u, "utilise " + node_ref)
    st, r = call("POST", "/limits/api/limits/utilise",
                 {"cif": cif, "productProcessor": "FINACLE",
                  "actions": [{"lineId": node_ref, "action": "RELEASE", "amount": amount,
                               "currency": "INR", "transactionRef": f"R10L-R-{node_ref}"}]},
                 actor="product.processor")
    must(st, r, "release " + node_ref)
    return before, line_available(cif, node_ref)


# The bank authors its own brand-new product, REVOLVING, through maker-checker. No code change.
author_master("FACILITY_MASTER", GOV_REVOLVING,
              {"classification": "FUND_BASED", "type": "REVOLVING", "category": "SHORT_TERM"},
              f"governed REVOLVING FACILITY_MASTER row for the new product {GOV_REVOLVING}")
check(f"{GOV_REVOLVING} is NOT a declared alias — the vocabulary has never heard the name, so only "
      "its own governed FACILITY_MASTER row can decide anything about it",
      resolve(GOV_REVOLVING).get("status") == "UNKNOWN"
      and resolve(GOV_REVOLVING).get("canonicalCode") is None, str(resolve(GOV_REVOLVING)))

REV_FACILITIES = ("TERM_LOAN", "WORKING_CAPITAL", GOV_REVOLVING, NEVER_AUTHORED, BUILTIN_ONLY)
ref_rev, fac_rev = deal("R" + STAMP, "TERM_LOAN", REV_FACILITIES)
det0_rev = det_snapshot(ref_rev)
st, tree_rev = call("POST", f"/limits/api/limits/build/{ref_rev}", actor="credit.ops")
tree_rev = must(st, tree_rev, "limit tree build " + ref_rev)
cif_rev = tree_rev["cif"]

n_tl = node_row(ref_rev, "TERM_LOAN")
n_wc = node_row(ref_rev, "WORKING_CAPITAL")
n_gov = node_row(ref_rev, GOV_REVOLVING)
n_none = node_row(ref_rev, NEVER_AUTHORED)
n_builtin = node_row(ref_rev, BUILTIN_ONLY)

# ---- (a) the root cause: the governed master, not the Java set, decides ----
check(f"limit-service: {GOV_REVOLVING} — a brand-new CANONICAL product the built-in Java set has "
      "never heard of — is REVOLVING because the governed FACILITY_MASTER says type=REVOLVING. That "
      "is the vocabulary a bank can actually extend, and it is now the source of truth",
      n_gov.get("revolving") is True
      and n_gov.get("revolvingSource") == "FACILITY_MASTER", str(n_gov.get("revolvingSource")))
check("limit-service: TERM_LOAN is non-revolving and says so with AUTHORITY — resolved from the "
      "governed master, not merely unrecognised",
      n_tl.get("revolving") is False
      and n_tl.get("revolvingSource") == "FACILITY_MASTER"
      and n_tl.get("revolvingDetermined") is True, str(n_tl.get("revolvingSource")))
check("limit-service: WORKING_CAPITAL's revolving flag is byte-identical to before (True) and is "
      "now governed rather than guessed from a Java constant",
      n_wc.get("revolving") is True
      and n_wc.get("revolvingSource") == "FACILITY_MASTER", str(n_wc.get("revolvingSource")))

# ---- (b) the distinction the boolean cannot carry ----
check(f"limit-service: {NEVER_AUTHORED} — authored nowhere — records revolving-ness as UNDETERMINED, "
      "so its stored false is labelled a conservative DEFAULT rather than presented as a finding",
      n_none.get("revolving") is False
      and n_none.get("revolvingSource") == "UNDETERMINED"
      and n_none.get("revolvingDetermined") is False, str(n_none.get("revolvingSource")))
check("THE DISTINCTION: the undetermined line and the governed non-revolving line carry the IDENTICAL "
      "boolean (both false) and are still DISTINGUISHABLE — which is the whole defect. A consumer "
      "reading only `revolving` cannot tell 'does not revolve' from 'we could not look'",
      n_tl.get("revolving") == n_none.get("revolving") is False
      and n_tl.get("revolvingSource") != n_none.get("revolvingSource")
      and n_tl.get("revolvingDetermined") is True
      and n_none.get("revolvingDetermined") is False,
      f"TERM_LOAN={n_tl.get('revolvingSource')}/{n_tl.get('revolvingDetermined')} "
      f"{NEVER_AUTHORED}={n_none.get('revolvingSource')}/{n_none.get('revolvingDetermined')}")

# ---- (c) the last-resort fallback is KEPT and LABELLED, never a peer of the master ----
check(f"limit-service: {BUILTIN_ONLY} has no governed row and no alias declaration, so the built-in "
      "LAST-RESORT set answers — and the node says BUILTIN_FALLBACK out loud. The fallback is "
      "deliberately not deleted: a config outage must not make every line non-revolving, which is "
      "the very failure being fixed",
      n_builtin.get("revolving") is True
      and n_builtin.get("revolvingSource") == "BUILTIN_FALLBACK",
      str(n_builtin.get("revolvingSource")))
check("a degraded determination is never indistinguishable from a governed one — BUILTIN_FALLBACK "
      "and FACILITY_MASTER are different values, both 'determined'",
      n_builtin.get("revolvingSource") != n_wc.get("revolvingSource")
      and n_builtin.get("revolvingDetermined") is True
      and n_wc.get("revolvingDetermined") is True,
      f"{n_builtin.get('revolvingSource')} vs {n_wc.get('revolvingSource')}")

# ---- (d) the obligor root's false is DEFINITIONAL, not an unresolved lookup ----
r_root = root_row(ref_rev)
check("limit-service: the obligor ROOT is not a product line, so its false is definitional "
      "(NOT_A_LINE) — it must not be swept into the same bucket as an unresolved product",
      r_root.get("revolving") is False
      and r_root.get("revolvingSource") == "NOT_A_LINE"
      and r_root.get("revolvingDetermined") is True, str(r_root.get("revolvingSource")))

# ---- (e) a reader can SEE it on BOTH surfaces ----
v_none = view_row(cif_rev, n_none.get("reference"))
check("the provenance is on BOTH read surfaces — the raw entity that portfolio-service consumes "
      "(/by-application) AND the NodeView the tree view and UI render — so neither reader has to "
      "infer it",
      v_none.get("revolvingSource") == "UNDETERMINED"
      and v_none.get("revolvingDetermined") is False, str(v_none))

# ---- (f) why it matters: the figure the flag decides ----
gov_before, gov_after = drill(cif_rev, n_gov["reference"], 2_000_000)
und_before, und_after = drill(cif_rev, n_none["reference"], 2_000_000)
check("the flag is not cosmetic: UTILISE-then-RELEASE on the GOVERNED REVOLVING line returns its "
      "headroom in full, because a revolving line is measured on its CURRENT BALANCE",
      gov_before is not None and gov_after is not None
      and abs(float(gov_after) - float(gov_before)) < 1e-6, f"{gov_before} -> {gov_after}")
check("…while the SAME drill on the UNDETERMINED line consumes 2,000,000 of headroom PERMANENTLY — "
      "it is measured on cumulativeDrawn, which a RELEASE deliberately never reduces. That is the "
      "harm a silent false negative inflicts, and it is now visibly resting on a non-determination",
      und_before is not None and und_after is not None
      and abs((float(und_before) - float(und_after)) - 2_000_000) < 1e-6,
      f"{und_before} -> {und_after}")

# ---- (g) the way back: re-resolution against the governed master ----
# The old code had none: a node persisted revolving = false because config-service was unreachable,
# or because the product was not yet authored, stayed that way for the life of the line.
author_master("FACILITY_MASTER", NEVER_AUTHORED,
              {"classification": "FUND_BASED", "type": "REVOLVING", "category": "SHORT_TERM"},
              f"governed REVOLVING row authored LATE for {NEVER_AUTHORED}")
st, rr = call("POST", f"/limits/api/limits/by-application/{ref_rev}/revolving/reresolve",
              actor="credit.ops")
rr = must(st, rr, "revolving re-resolve " + ref_rev)
check("re-resolution reports that config ANSWERED, so its result is a decision and not an outage "
      "reported as 'nothing to do'", rr.get("facilityMasterRead") is True, str(rr))
check(f"re-resolution ADOPTS the governed answer for {NEVER_AUTHORED} and records that a flag "
      "actually changed — the node was undetermined, the master now answers, and the correction is "
      "audited rather than silent",
      rr.get("adopted", 0) >= 1 and rr.get("flipped", 0) >= 1
      and any(NEVER_AUTHORED in c for c in rr.get("changes") or []), str(rr))

n_none2 = node_row(ref_rev, NEVER_AUTHORED)
check(f"{NEVER_AUTHORED} now reads REVOLVING from the governed master, and its provenance says so",
      n_none2.get("revolving") is True
      and n_none2.get("revolvingSource") == "FACILITY_MASTER"
      and n_none2.get("revolvingDetermined") is True, str(n_none2.get("revolvingSource")))
check("and THE LINE'S OWN 2,000,000 of headroom, which the false negative had permanently consumed, "
      "comes BACK — re-resolution is not a cosmetic relabel, it corrects the utilisation basis and "
      "with it the figure the non-determination had distorted",
      line_available(cif_rev, n_none["reference"]) is not None
      and abs(float(line_available(cif_rev, n_none["reference"])) - float(und_before)) < 1e-6,
      f"{und_after} -> {line_available(cif_rev, n_none['reference'])} (was {und_before})")
# …and it is genuinely DRAWABLE, not just arithmetically larger: the Validation API gates a draw on
# the line's own headroom AND on every ancestor's, so asking it is the only way to claim the money
# is really back. NOTE, deliberately unasserted: the ancestors keep the `cumulativeDrawn` they
# accrued while the child was mis-flagged (UtilisationService.adjust() rolls every UTILISE up and a
# RELEASE never lowers it, and the obligor root is NOT_A_LINE so it measures itself on that figure).
# On a tree sitting near its obligor cap that residue can still gate the draw. It is a separate,
# pre-existing defect in the roll-up arithmetic — fixing it means changing LimitNode.available(),
# not a provenance field — and this check is scoped to what re-resolution actually claims.
st, val = call("POST", f"/limits/api/limits/validate?cif={cif_rev}"
                       f"&line={n_none['reference']}&amount={int(float(und_before))}&currency=INR")
check("the restored headroom is genuinely DRAWABLE — the Validation API passes a draw for the full "
      "restored amount, which it gates on the line's own headroom and on every ancestor's",
      st == 200 and isinstance(val, dict) and val.get("success") is True,
      f"HTTP {st} failing={[c['name'] for c in (val or {}).get('checks', []) if not c['pass']]}")

st, rr2 = call("POST", f"/limits/api/limits/by-application/{ref_rev}/revolving/reresolve",
               actor="credit.ops")
rr2 = must(st, rr2, "revolving re-resolve (replay) " + ref_rev)
check("re-resolution is IDEMPOTENT — a replay finds every adopted node already governed and adopts "
      "nothing, so a remediation sweep can be re-run safely",
      rr2.get("adopted") == 0 and rr2.get("flipped") == 0, str(rr2))
check("the adopted node is no longer even EXAMINED — re-resolution skips a node whose provenance is "
      "already FACILITY_MASTER instead of re-deciding it",
      rr2.get("examined", -1) < rr.get("examined", 0),
      f"first={rr.get('examined')} replay={rr2.get('examined')}")

# RE-RESOLUTION CAN NEVER REDUCE A LINE'S HEADROOM. The defect being remedied is a false NEGATIVE,
# and the built-in set only ever answers TRUE, so a BUILTIN_FALLBACK node is never that defect.
# Adopting a governed NON_REVOLVING over it would instead move the line from `outstanding` to the
# never-decreasing `cumulativeDrawn` and strand (cumulativeDrawn - outstanding) of live headroom in
# one unreviewed call — with no way back, since the node would then read FACILITY_MASTER and be
# skipped forever. So such a node is deliberately left alone, and the probe below authors a governed
# answer that CONTRADICTS the built-in set to prove it.
#
# The conflicting row is authored against a name UNIQUE TO THIS RUN, never against a shipped type:
# a FACILITY_MASTER row is global config that outlives the suite, so authoring NON_REVOLVING for a
# real short form (CC, BD…) would silently change every later suite's answer for that product. That
# is suite pollution, and this repo has paid for it before.
BUILTIN_CONFLICT = f"HXREVOLV{STAMP}"   # matches the built-in set's `contains("REVOLV")` rule only
ref_bf, fac_bf = deal("B" + STAMP, "TERM_LOAN", (BUILTIN_CONFLICT,))
st, tree_bf = call("POST", f"/limits/api/limits/build/{ref_bf}", actor="credit.ops")
tree_bf = must(st, tree_bf, "limit tree build " + ref_bf)
cif_bf = tree_bf["cif"]
n_bf = node_row(ref_bf, BUILTIN_CONFLICT)
check(f"{BUILTIN_CONFLICT} is recognised ONLY by the built-in set's REVOLV rule, so it builds "
      "BUILTIN_FALLBACK / revolving",
      n_bf.get("revolving") is True and n_bf.get("revolvingSource") == "BUILTIN_FALLBACK",
      str(n_bf.get("revolvingSource")))
bf_before, bf_after = drill(cif_bf, n_bf["reference"], 2_000_000)
author_master("FACILITY_MASTER", BUILTIN_CONFLICT,
              {"classification": "FUND_BASED", "type": "NON_REVOLVING", "category": "SHORT_TERM"},
              f"CONFLICTING governed NON_REVOLVING row for the built-in-set name {BUILTIN_CONFLICT}")
st, rr_bf = call("POST", f"/limits/api/limits/by-application/{ref_bf}/revolving/reresolve",
                 actor="credit.ops")
rr_bf = must(st, rr_bf, "revolving re-resolve (conflicting governed row) " + ref_bf)
n_bf2 = node_row(ref_bf, BUILTIN_CONFLICT)
check("re-resolution leaves a BUILTIN_FALLBACK line untouched even though the governed master now "
      "CONTRADICTS it — re-resolution exists to correct a false NEGATIVE, and it must never be able "
      "to REDUCE a drawn line's headroom in one unreviewed call",
      n_bf2.get("revolving") is True
      and n_bf2.get("revolvingSource") == "BUILTIN_FALLBACK"
      and rr_bf.get("adopted") == 0,
      f"{n_bf2.get('revolvingSource')}/{n_bf2.get('revolving')} adopted={rr_bf.get('adopted')}")
check("…so its headroom is intact across the whole episode: the UTILISE/RELEASE round trip returned "
      "it in full and the contradicting vocabulary edit did not claw it back",
      bf_before is not None and bf_after is not None
      and abs(float(bf_after) - float(bf_before)) < 1e-6
      and line_available(cif_bf, n_bf["reference"]) is not None
      and abs(float(line_available(cif_bf, n_bf["reference"])) - float(bf_before)) < 1e-6,
      f"{bf_before} -> {bf_after} -> {line_available(cif_bf, n_bf['reference'])}")

# SCOPE, STATED HONESTLY — NOT asserted, because it is a SEPARATE pre-existing defect and an
# assertion of it would rot the moment someone fixes it. UtilisationService.adjust() rolls every
# UTILISE up the ancestor chain, raising each ancestor's `cumulativeDrawn`, and a RELEASE never
# lowers it. The obligor ROOT is NOT_A_LINE and therefore measures itself on `cumulativeDrawn`
# regardless of any child's flag, so the root headroom consumed while a child was mis-flagged is NOT
# restored by re-resolving that child: the correction above is per node. Fixing that means changing
# LimitNode.available()'s roll-up arithmetic, not a provenance field, and it is out of this unit's
# scope. It is recorded here so the next reader does not mistake the leaf restoration for a
# whole-tree one.

# ---- (h) re-resolution never overrules a named human ----
st, kid = call("POST", f"/limits/api/limits/{n_gov['id']}/child",
               {"code": f"SUB{STAMP}", "productType": GOV_REVOLVING, "classification": "FUND_BASED",
                "revolving": False, "sanctionedAmount": 1_000_000, "currency": "INR"},
               actor="credit.ops")
kid = must(st, kid, "explicit child under " + n_gov["reference"])
check("a flag stated ON THE REQUEST is recorded as EXPLICIT — a human's answer is a determination, "
      "and it is not confused with a lookup",
      kid.get("revolving") is False and kid.get("revolvingSource") == "EXPLICIT"
      and kid.get("revolvingDetermined") is True, str(kid.get("revolvingSource")))
st, rr3 = call("POST", f"/limits/api/limits/by-application/{ref_rev}/revolving/reresolve",
               actor="credit.ops")
rr3 = must(st, rr3, "revolving re-resolve (after explicit child) " + ref_rev)
st, kid_after = call("GET", f"/limits/api/limits/line/{kid['reference']}")
kid_after = must(st, kid_after, "explicit child after re-resolve")
check("re-resolution does NOT overrule it, even though the governed master says this product type "
      "is REVOLVING — config must not silently overwrite a named human's stated flag",
      kid_after.get("revolving") is False and kid_after.get("revolvingSource") == "EXPLICIT"
      and rr3.get("adopted") == 0,
      f"{kid_after.get('revolvingSource')}/{kid_after.get('revolving')} adopted={rr3.get('adopted')}")

# An OMITTED flag is not a stated one. `AddChildRequest.revolving` is boxed precisely so that a
# missing field cannot bind to `false` and be stamped EXPLICIT — which would dress a missing field
# as a named human's determination, and EXPLICIT is the one provenance re-resolution will not
# correct. An unstated flag is resolved from the governed master instead.
st, kid2 = call("POST", f"/limits/api/limits/{n_gov['id']}/child",
                {"code": f"SUBO{STAMP}", "productType": GOV_REVOLVING,
                 "classification": "FUND_BASED", "sanctionedAmount": 1_000_000, "currency": "INR"},
                actor="credit.ops")
kid2 = must(st, kid2, "child with NO revolving field under " + n_gov["reference"])
check("a child added with NO `revolving` field is RESOLVED from the governed master, not defaulted "
      f"to false and mislabelled EXPLICIT — {GOV_REVOLVING} is authored REVOLVING, so the omitted "
      "flag comes back TRUE with FACILITY_MASTER provenance",
      kid2.get("revolving") is True and kid2.get("revolvingSource") == "FACILITY_MASTER",
      f"{kid2.get('revolvingSource')}/{kid2.get('revolving')}")

# ---- (i) one product, two jurisdictions: a foreign scope must not decide this deal ----
# GET /api/masters/FACILITY_MASTER serves the active records for EVERY jurisdiction, and a record
# key is unique only WITHIN one. Keyed by recordKey alone, a jurisdiction override and the shared
# default collide and the LAST row in the response silently wins — so another regime's
# NON_REVOLVING could decide `revolving` here while the node claimed governed provenance.
JUR_DEFAULT = f"HXJURD{STAMP}"     # unscoped NON_REVOLVING + a FOREIGN scoped REVOLVING
JUR_SCOPED = f"HXJURS{STAMP}"      # unscoped NON_REVOLVING + an IN-RBI scoped REVOLVING
author_master("FACILITY_MASTER", JUR_DEFAULT,
              {"classification": "FUND_BASED", "type": "NON_REVOLVING", "category": "LONG_TERM"},
              f"unscoped default for {JUR_DEFAULT}")
author_master("FACILITY_MASTER", JUR_DEFAULT,
              {"classification": "FUND_BASED", "type": "REVOLVING", "category": "SHORT_TERM"},
              f"FOREIGN (AE-CBUAE) override for {JUR_DEFAULT}", jurisdiction="AE-CBUAE")
author_master("FACILITY_MASTER", JUR_SCOPED,
              {"classification": "FUND_BASED", "type": "NON_REVOLVING", "category": "LONG_TERM"},
              f"unscoped default for {JUR_SCOPED}")
author_master("FACILITY_MASTER", JUR_SCOPED,
              {"classification": "FUND_BASED", "type": "REVOLVING", "category": "SHORT_TERM"},
              f"IN-RBI override for {JUR_SCOPED}", jurisdiction="IN-RBI")

ref_jur, _ = deal("J" + STAMP, "TERM_LOAN", (JUR_DEFAULT, JUR_SCOPED))
build_tree(ref_jur)                                     # every fixture deal is IN-RBI
n_jd = node_row(ref_jur, JUR_DEFAULT)
n_js = node_row(ref_jur, JUR_SCOPED)
check("a FACILITY_MASTER row scoped to ANOTHER jurisdiction does not decide this deal — the IN-RBI "
      f"deal takes {JUR_DEFAULT}'s UNSCOPED default (NON_REVOLVING) and ignores the AE-CBUAE "
      "override, so a foreign regime's override cannot move an Indian line's utilisation basis",
      n_jd.get("revolving") is False and n_jd.get("revolvingSource") == "FACILITY_MASTER",
      f"{n_jd.get('revolvingSource')}/{n_jd.get('revolving')}")
check("…while a row scoped to the deal's OWN jurisdiction WINS over the unscoped default — "
      f"{JUR_SCOPED} resolves REVOLVING from its IN-RBI override, which is what a jurisdiction "
      "override is for. The winner is chosen by scope, never by response order",
      n_js.get("revolving") is True and n_js.get("revolvingSource") == "FACILITY_MASTER",
      f"{n_js.get('revolvingSource')}/{n_js.get('revolving')}")

# ---- (j) the deterministic figures did not move ----
det1_rev = det_snapshot(ref_rev)
check("the authoritative rating / booked capital / pricing of record for this deal are byte-identical "
      "across the whole provenance section — recording HOW a structural flag was decided is not a "
      "figure and never produces one",
      det1_rev is not None and det0_rev is not None and det1_rev == det0_rev,
      f"{det0_rev} -> {det1_rev}")

# ========================================== 10b. the resolver is OBSERVABLE, and PEER_PRICING
#                                                 honours the alias rule (salvaged R10-G work)
#
# Two audit findings against R10-G that its own follow-up commit implemented but which never
# reached main, because that commit was never pushed. The Java was recovered; its suite half was
# deliberately NOT taken — it renamed and rewrote this file from a base that predates R10-L, so
# adopting it would have deleted L's section 10 wholesale.
print("\n== 10b. resolver status is observable, and PEER_PRICING honours LITERAL_THEN_CANONICAL ==")

# ---- A. the degraded-vocabulary state is now VISIBLE -------------------------------------------
# The finding: the resolver's javadoc distinguishes three states and nothing exposed them. The rule
# alone cannot tell them apart — Vocabulary.empty() also reports LITERAL_THEN_CANONICAL, so "the
# rule is LITERAL_THEN_CANONICAL" is TRUE even when config-service was unreachable and resolution
# has silently degraded to literal-only. `loaded` plus the counts are what separate a consumer
# really applying the published vocabulary from one merely defaulting.
for svc in RESOLVER_SERVICES:
    st, vs = call("GET", f"/{svc}/api/facility-types/cache", actor="credit.ops")
    vs = must(st, vs, f"{svc} resolver status")
    check(f"{svc}: the resolver reports it genuinely LOADED a vocabulary, not merely that it has a "
          f"default rule",
          vs.get("loaded") is True and vs.get("canonicalCount", 0) > 0 and vs.get("aliasCount", 0) > 0,
          json.dumps(vs))
    check(f"{svc}: and it names the rule and the service it is reporting for",
          vs.get("resolutionRule") == "LITERAL_THEN_CANONICAL" and vs.get("service"),
          json.dumps(vs))

# Falsifiable, and this is the pairing that makes it so: the counts must be non-zero. A resolver
# that had not read config would answer this endpoint with the SAME rule and zeros — which is
# precisely the conflation the accessor exists to expose.
st, vs_risk = call("GET", "/risk/api/facility-types/cache", actor="credit.ops")
vs_risk = must(st, vs_risk, "risk resolver status")
check("the authored alias for this run is counted in the vocabulary the resolver holds",
      vs_risk["aliasCount"] >= 1 and vs_risk["notFacilityTypeCount"] >= 1, json.dumps(vs_risk))

# ---- B. invalidate describes what the NEXT lookup will use -------------------------------------
st, inv = call("POST", "/risk/api/facility-types/cache/invalidate", actor="credit.ops")
inv = must(st, inv, "invalidate risk resolver")
check("invalidate no longer answers a bare {invalidated:true} — it reports the state the next "
      "lookup will actually use, which is the whole reason for calling it",
      inv.get("invalidated") is True and "loaded" in inv and "canonicalCount" in inv
      and inv.get("resolutionRule") == "LITERAL_THEN_CANONICAL",
      json.dumps(inv))

# ---- C. PEER_PRICING was the FIFTH facility-type-keyed consumer, and it was unconverted ---------
# The shipped PEER_PRICING records are keyed by SEGMENT only, so asserting against them would be
# tautological — the same flaw the audit found in G's CCF assertions. A facility-type-keyed record
# has to be AUTHORED for this to test anything.
#
# EVERY KEY BELOW IS PER-RUN STAMPED, and that is not tidiness — it is the difference between a
# suite that passes and one that keeps passing. A master record CANNOT be deleted on this platform
# (MasterController exposes submit / approve / reject and no delete), so anything this section
# authors under a SHARED key is permanent and global: it would change what every later suite prices
# for that (segment, grade, product), and on the NEXT run it would already exist and pre-empt the
# canonical-fallback probe. The first version of this section did exactly that under
# MID_CORPORATE:BBB:LETTER_OF_CREDIT and duly failed on its second run with
# matchedKey=MID_CORPORATE:BBB:LC — the "passes only on a virgin database" defect this programme
# has already been caught by once.
#
# So the probe builds its own product: a stamped CANONICAL type with its own FACILITY_MASTER row
# (so it classifies and prices like an ordinary term loan) and a stamped ALIAS of it. No other
# suite prices these types, and no previous run's records can collide with this run's.
PEER_SEG, PEER_GRADE = "MID_CORPORATE", "BBB"
PEER_CANON = f"HXPC{STAMP}"
PEER_ALIAS = f"HXPA{STAMP}"
vocab_peer = json.loads(json.dumps(vocab))
vocab_peer.setdefault("canonical", []).append(PEER_CANON)
vocab_peer.setdefault("aliases", {})[PEER_ALIAS] = PEER_CANON
author_master("FACILITY_TYPE_REGISTRY", "default", vocab_peer,
              f"stamped peer product {PEER_CANON} with alias {PEER_ALIAS}")
author_master("FACILITY_MASTER", PEER_CANON,
              {"classification": "FUND_BASED", "type": "NON_REVOLVING", "category": "LONG_TERM"},
              f"FACILITY_MASTER row for {PEER_CANON}")
r_peer = resolve(PEER_ALIAS)
check(f"{PEER_ALIAS} resolves as an ALIAS of the stamped canonical {PEER_CANON}",
      r_peer.get("status") == "ALIAS" and r_peer.get("canonicalCode") == PEER_CANON, str(r_peer))

CANON_KEY = f"{PEER_SEG}:{PEER_GRADE}:{PEER_CANON}"
author_master("PEER_PRICING", CANON_KEY,
              {"allInRateBps": 987, "source": f"R10G-CANON-{STAMP}"},
              "PEER_PRICING under the CANONICAL product name")


def peer_of(facility_type):
    """Open and price a standalone RAROC case that differs ONLY in facilityType."""
    body = {"counterpartyName": f"Alias Peer {facility_type} Ltd", "jurisdiction": "IN-RBI",
            "segment": PEER_SEG, "sector": "MANUFACTURING", "facilityType": facility_type,
            "requestedAmount": float(DEAL_AMOUNT), "currency": "INR", "tenorMonths": 60,
            "collateralType": "PROPERTY", "collateralValue": float(DEAL_AMOUNT), "secured": True,
            "repaymentProfile": "AMORTISING", "moratoriumMonths": 0,
            "assumedGrade": PEER_GRADE, "ratingSource": "QUOTED", "assumedDscr": 0,
            "dueDiligenceDone": True}
    st, c = call("POST", "/risk/api/raroc-cases", {"inputs": body}, actor="pricing.alias")
    c = must(st, c, f"open peer case ({facility_type})")
    st, pr = call("POST", f"/risk/api/raroc-cases/{c['caseRef']}/price", actor="pricing.alias")
    pr = must(st, pr, f"price peer case ({facility_type})")
    return ((pr.get("pricingDetail") or {}).get("peer") or {})


peer_canon = peer_of(PEER_CANON)
peer_alias = peer_of(PEER_ALIAS)
check("the CANONICAL product name matches the authored facility-type-keyed PEER_PRICING record",
      peer_canon.get("available") is True and peer_canon.get("matchedKey") == CANON_KEY,
      json.dumps(peer_canon)[:240])
check("and so does its ALIAS — it reaches a benchmark authored under the CANONICAL name instead "
      "of silently degrading to the broader segment record (a wrong DEFAULT, not an error)",
      peer_alias.get("available") is True and peer_alias.get("matchedKey") == CANON_KEY,
      json.dumps(peer_alias)[:240])
check("...and both therefore quote the SAME benchmark rate for one product under two names",
      peer_canon.get("peerRate") == peer_alias.get("peerRate")
      and peer_canon.get("source") == peer_alias.get("source"),
      f"{peer_canon.get('peerRate')} / {peer_alias.get('peerRate')}")

# The other half of LITERAL_THEN_CANONICAL: an alias must never SHADOW an authored literal.
LITERAL_KEY = f"{PEER_SEG}:{PEER_GRADE}:{PEER_ALIAS}"
author_master("PEER_PRICING", LITERAL_KEY,
              {"allInRateBps": 1234, "source": f"R10G-LITERAL-{STAMP}"},
              "PEER_PRICING under the ALIAS name itself")
peer_literal = peer_of(PEER_ALIAS)
check("once a literal record exists under the alias's OWN name it WINS — literal first, canonical "
      "only as fallback, an alias never shadowing an authored literal",
      peer_literal.get("matchedKey") == LITERAL_KEY
      and peer_literal.get("source") == f"R10G-LITERAL-{STAMP}",
      json.dumps(peer_literal)[:240])
check("...while the canonical name still resolves to its own record, unaffected by the literal",
      peer_of(PEER_CANON).get("matchedKey") == CANON_KEY, CANON_KEY)


# ============================================================ 11. CLOSING INVARIANTS
print("\n== 11. CLOSING INVARIANTS — resolution picks a KEY, it never produces a FIGURE ==")

det1_main = det_snapshot(ref_main)
check("authoritative RATING is byte-identical across the whole run (final grade / model grade / PD "
      "/ LGD / EAD unmoved by every vocabulary edit, alias authoring and re-resolution)",
      det1_main is not None and det0_main is not None
      and (det1_main["finalGrade"], det1_main["modelGrade"], det1_main["pd"], det1_main["lgd"],
           det1_main["ead"])
      == (det0_main["finalGrade"], det0_main["modelGrade"], det0_main["pd"], det0_main["lgd"],
          det0_main["ead"]),
      f"{det0_main} -> {det1_main}")
check("booked CAPITAL is byte-identical (RWA / capitalRequired / applied risk weight)",
      det1_main is not None and det0_main is not None
      and (det1_main["rwa"], det1_main["capitalRequired"], det1_main["appliedRiskWeight"])
      == (det0_main["rwa"], det0_main["capitalRequired"], det0_main["appliedRiskWeight"]),
      f"{det0_main} -> {det1_main}")
check("PRICING OF RECORD is byte-identical (recommended rate / RAROC)",
      det1_main is not None and det0_main is not None
      and (det1_main["recommendedRate"], det1_main["raroc"])
      == (det0_main["recommendedRate"], det0_main["raroc"]),
      f"{det0_main} -> {det1_main}")

det1_loc, det1_tl = det_snapshot(ref_loc), det_snapshot(ref_tl)
check("the canonical-keyed comparison deals are unmoved too — authoring a new alias for OTHER deals "
      "never reached them",
      det1_loc == det0_loc and det1_tl == det0_tl,
      f"LOC {det0_loc} -> {det1_loc}; TL {det0_tl} -> {det1_tl}")

# The CCF is the one figure input the alias fix could conceivably have moved. Prove it did not.
check("the capital CCF is unchanged for every deal in the run — the aliased lookup found a MAPPING "
      "where it previously found none, and that mapping resolves to the same conservative 1.0",
      capital_ccf(ref_lc_plain) == ccf_lc and capital_ccf(ref_loc) == ccf_loc
      and capital_ccf(ref_tl) == ccf_tl,
      f"{capital_ccf(ref_lc_plain)} / {capital_ccf(ref_loc)} / {capital_ccf(ref_tl)}")

# ref_main takes the MULTI-FACILITY capital path, so it has no top-level CCF to compare. Its CCFs
# live per facility, and that is the stronger statement anyway: the alias-keyed LC facility and the
# canonical LETTER_OF_CREDIT facility sit on the SAME deal, under the same pack, so if the alias
# resolution moved a number they would differ from each other.
per_fac = per_facility_ccf(ref_main)
check("on the multi-facility deal, the alias-keyed LC facility and the canonical LETTER_OF_CREDIT "
      "facility book the SAME CCF as each other — same deal, same pack, so a moved number could "
      "not hide",
      per_fac.get("LC") is not None and per_fac.get("LC") == per_fac.get("LETTER_OF_CREDIT"),
      str(per_fac))

check("the FTP behavioural life of record is unchanged — the authored LC literal still wins after "
      "every vocabulary edit, so no pricing input was silently swapped",
      pricing_ftp(ref_main).get("behaviourType") == "CONTINGENT"
      and pricing_ftp(ref_loc).get("behaviourType") == "CONTRACTUAL",
      f"LC={pricing_ftp(ref_main).get('behaviourType')} "
      f"LETTER_OF_CREDIT={pricing_ftp(ref_loc).get('behaviourType')}")

print(f"\n== facility alias resolution: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
