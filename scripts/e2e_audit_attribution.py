#!/usr/bin/env python3
"""
Audit attribution truth + ABSENT-is-not-ZERO on the parameter-source path — e2e.

Two defects on the same seam, both in risk-service/model/.

DEFECT A — the append-only trail said a MODEL acted when no model ran.
  StandaloneScorer.recommend() branches on key.contains("management") /
  ("liquidity") / ("governance") and returns a clamped 0-100. Its own javadoc calls
  it a deterministic heuristic; it imports nothing but CreditInputsDto and
  @Component; there is no LlmClient anywhere on the path. Yet ModelEngine stamped
  audit.ai("model-scoring", ...) on its output, so the trail recorded
  actorType = AI for a Java substring comparison. On a platform whose central claim
  is that the trail distinguishes HUMAN / AI / SYSTEM, a false AI attribution is
  worse than none: it manufactures evidence of a model decision that never
  happened, and an examiner would read it as proof of exactly the thing the product
  promises does not occur. A deterministic computation is audit.engine (SYSTEM).

DEFECT B — a genuine ZERO was reported as an unresolvable datapoint.
  ModuleSourceResolver returned `v == 0.0 ? null : num(v)` for RATIO (and the same
  for FINANCIAL). A borrower with NO DEBT has net leverage 0.0 — the best band on
  every leverage scorecard and a strong positive credit signal — and the resolver
  reported it as "not available yet". ModelEngine.suggest() then skipped the
  question entirely (`if (value == null) continue`), so the cleanest balance sheet
  in the book answered FEWER scored parameters than a leveraged one, and its
  MANDATORY leverage parameter was permanently unanswerable: the model could never
  be confirmed. This suite proves the inversion is gone.

WHAT WOULD HAVE TO BREAK (every assertion is falsifiable — see each check):
  * Restoring `audit.ai(...)` in ModelEngine.suggest() flips MODEL_SUGGESTED back to
    actorType AI and section 4 fails.
  * Restoring `return v == 0.0 ? null : num(v)` in ModuleSourceResolver makes the
    debt-free deal's `leverage` answer None / score None and sections 2 and 3 fail.
  * Section 1 pins the published ratio at exactly 0.0, so section 2 cannot pass
    vacuously on a deal whose leverage merely happens to be non-zero.
  * Removing the StandardRatios.undefinedKeys() consultation from ModuleSourceResolver
    makes the zero-EBITDA borrower's mandatory `leverage` answer "0" and score 90 -- the
    BEST leverage band -- and section 2c fails. Section 2c's contrast check fails instead
    if the fix is over-applied and the genuine zero stops resolving.
  * Dropping the spreadConfirmed gate from ModuleSourceResolver makes a deal with NO
    financials at all auto-answer mandatory `leverage` as "0" in the best band, and
    section 2b fails.
  * Section 5 asserts every event carries a populated actorType from the known
    vocabulary, so section 4's `!= "AI"` checks cannot pass on a missing field.

REPEATABILITY (the verifier runs this suite TWICE against ONE database):
  * No master record is authored, submitted, approved or mutated anywhere. The suite
    reads the SHIPPED corporate-rating-v1 definition and never writes to
    /config/api/masters, so it cannot leave a permanent global record behind and
    cannot pre-empt its own probe on a later run.
  * Every counterparty / application is created fresh per run under a per-run STAMP
    (registration number, legal name), so run 2 never collides with run 1's rows and
    never dedups onto them.
  * Every assertion is made against references this run created and read back from
    the API in this run. Nothing is pinned to a master version, a row id, or a
    "virgin" selector that a previous run would have consumed.
  * The AI off-switch is not touched, so the suite does not depend on — or disturb —
    the AI_GOVERNANCE state other suites toggle.
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# Per-run stamp: keeps run 2 from colliding with (or deduping onto) run 1's borrowers.
STAMP = datetime.datetime.now().strftime("%H%M%S%f")[:10]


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


def q(view, key):
    for s in view["sections"]:
        for qq in s["questions"]:
            if qq["key"] == key:
                return qq
    return None


def events(ref, event_type):
    st, aud = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
    aud = aud if isinstance(aud, list) else []
    return [e for e in aud if e.get("eventType") == event_type]


# ============================================================ 0. FIXTURES
# Created HERE, before any assertion, so nothing a later section snapshots is
# invalidated by a deal booked underneath it.
print("== 0. Fixtures: leveraged · DEBT-FREE · unspread · ZERO-EBITDA borrowers ==")


def cell(v):
    return {"value": v, "sourceDocument": "attr.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def period(label, revenue, cogs, opex, total_debt, cash, cfo,
           current_assets, current_liab, net_worth, interest, cpltd):
    """One canonical period. TOTAL_DEBT is DERIVED (SHORT_TERM_DEBT + LONG_TERM_DEBT),
    so a debt-free balance sheet states both debt lines as a genuine 0."""
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": cell(revenue), "COGS": cell(cogs), "OPERATING_EXPENSES": cell(opex),
        "DEPRECIATION": cell(revenue * 0.04), "INTEREST_EXPENSE": cell(interest),
        "TAX": cell(revenue * 0.025),
        "TOTAL_ASSETS": cell(current_assets * 2.4), "CURRENT_ASSETS": cell(current_assets),
        "CASH": cell(cash), "CURRENT_LIABILITIES": cell(current_liab),
        "SHORT_TERM_DEBT": cell(total_debt * 0.3), "LONG_TERM_DEBT": cell(total_debt * 0.7),
        "CURRENT_PORTION_LTD": cell(cpltd), "NET_WORTH": cell(net_worth), "CFO": cell(cfo)}}


def deal(tag, periods):
    """A rated deal on the SHIPPED corporate-rating-v1 model (SERVICES / MID_CORPORATE)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"AttrTruth {tag} {STAMP} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"ATTR{tag}{STAMP}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "SERVICES", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60,
        "purpose": "WC", "collateralType": "PROPERTY", "collateralValue": 300_000_000,
        "secured": True}, actor="rm.user")
    ref = must(st, app, f"application {tag}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread",
               {"periods": periods}, actor="analyst.user"), f"spread {tag}")
    # A SECOND human confirms: confirmSpread enforces maker != checker, and analyst.user
    # authored the spread above. Releasing figures to rating is a two-human act.
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm",
               actor="credit.officer"), f"spread confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    return ref


# The control: real debt, so NET_LEVERAGE is comfortably non-zero.
REF_LEV = deal("LEV", [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 1.7e9, 0.6e9, 0.7e9, 2.5e9, 1.5e9, 2.8e9, 0.15e9, 0.2e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 1.8e9, 0.5e9, 0.6e9, 2.3e9, 1.45e9, 2.5e9, 0.16e9, 0.22e9),
])

# The unspread control. StandardRatios.compute(Map.of()) emits EVERY standard ratio key
# at 0.0, and origination publishes that degenerate set for a deal with no periods — so a
# resolver that trusted key-presence alone would read NET_LEVERAGE 0.0 off a borrower with
# no financials whatsoever. No spread, no confirm, no rating: nothing but the application.
def bare_deal(tag):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"AttrTruth {tag} {STAMP} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"ATTR{tag}{STAMP}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "SERVICES", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60,
        "purpose": "WC", "collateralType": "PROPERTY", "collateralValue": 300_000_000,
        "secured": True}, actor="rm.user")
    return must(st, app, f"application {tag}")["reference"]


REF_BARE = bare_deal("BARE")

# The probe: a DEBT-FREE borrower. TOTAL_DEBT 0 and CASH 0 with EBITDA 0.9e9 makes
# NET_LEVERAGE = (0 - 0) / 0.9e9 = exactly 0.0 — a genuine zero NUMERATOR, not the
# platform's safeDiv zero-denominator fallback. DEBT_SERVICE is 0 too, so DSCR is the
# "uncapped" 99.0 and stays resolvable either side of the fix: `leverage` is therefore
# the ONLY parameter whose behaviour the fix changes.
REF_ZERO = deal("ZERO", [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 0.0, 0.0, 0.7e9, 2.5e9, 1.5e9, 3.4e9, 0.0, 0.0),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.0, 0.0, 0.6e9, 2.3e9, 1.45e9, 3.0e9, 0.0, 0.0),
])

# The THIRD probe, and the inverse hazard: REAL DEBT with ZERO EBITDA. Revenue exactly
# equals COGS + operating expenses, so the derived EBITDA is 0 while TOTAL_DEBT is 1.7e9.
# NET_LEVERAGE is then debt / 0 -- not a number at all -- and StandardRatios.safeDiv
# publishes its 0.0 FALLBACK for it, which is byte-identical to the genuine zero the
# debt-free borrower above publishes. Reading that as a figure awards the BEST leverage
# band to the weakest balance sheet in the book, and on a ratingModelOfRecord definition
# that band reaches the authoritative grade. Section 2c proves it is treated as ABSENT.
REF_UNDEF = deal("UNDEF", [
    period("FY2024", 5e9, 3.2e9, 1.8e9, 1.7e9, 0.1e9, 0.2e9, 2.5e9, 1.5e9, 1.2e9, 0.15e9, 0.2e9),
    period("FY2023", 4.5e9, 2.9e9, 1.6e9, 1.8e9, 0.1e9, 0.2e9, 2.3e9, 1.45e9, 1.1e9, 0.16e9, 0.22e9),
])

# Authoritative figures snapshotted BEFORE any advisory / pre-fill activity, so the
# closing invariant compares like with like.
GRADE_LEV = must(*call("GET", f"/risk/api/risk/{REF_LEV}"), "risk summary LEV")["rating"]["finalGrade"]
GRADE_ZERO = must(*call("GET", f"/risk/api/risk/{REF_ZERO}"), "risk summary ZERO")["rating"]["finalGrade"]
print(f"  INFO  {REF_LEV} grade {GRADE_LEV} · {REF_ZERO} grade {GRADE_ZERO}")


# ============================================================ 1. the owner's figure
print("== 1. The spreading module really publishes a genuine ZERO ==")
# Anti-vacuity guard for section 2. If this deal's leverage were merely non-zero, a
# "leverage is answered" assertion would prove nothing about the absent-vs-zero rule.
# Fails if: the fixture stops producing a zero ratio (e.g. a debt line creeps back in),
# or the owning module changes what it publishes for a debt-free balance sheet.
st, ci_zero = call("GET", f"/origination/api/applications/{REF_ZERO}/credit-inputs")
ci_zero = must(st, ci_zero, "credit-inputs ZERO")
ratios_zero = ci_zero.get("ratios") or {}
check("NET_LEVERAGE is PRESENT in the published ratio set for the debt-free deal",
      "NET_LEVERAGE" in ratios_zero, str(sorted(ratios_zero)[:14]))
check("NET_LEVERAGE is exactly 0.0 — a figure, not a missing datapoint",
      ratios_zero.get("NET_LEVERAGE") == 0.0, str(ratios_zero.get("NET_LEVERAGE")))
check("TOTAL_DEBT is published as 0 on the same deal (the FINANCIAL namespace's zero)",
      (ci_zero.get("latestFinancials") or {}).get("TOTAL_DEBT") == 0.0,
      str((ci_zero.get("latestFinancials") or {}).get("TOTAL_DEBT")))
# DSCR must stay non-zero so `leverage` is the single variable between the two deals.
check("DSCR on the debt-free deal is non-zero (so it resolves either side of the fix)",
      ratios_zero.get("DSCR") not in (None, 0.0), str(ratios_zero.get("DSCR")))

st, ci_lev = call("GET", f"/origination/api/applications/{REF_LEV}/credit-inputs")
ci_lev = must(st, ci_lev, "credit-inputs LEV")
check("the control deal's NET_LEVERAGE is non-zero (the two fixtures really differ)",
      (ci_lev.get("ratios") or {}).get("NET_LEVERAGE") not in (None, 0.0),
      str((ci_lev.get("ratios") or {}).get("NET_LEVERAGE")))


# ============================================================ 2. DEFECT B
print("== 2. DEFECT B: a zero-valued ratio resolves to a SCORED answer, not a skip ==")
st, sg_zero = call("POST", f"/risk/api/risk/{REF_ZERO}/model/suggest", actor="risk.analyst")
sg_zero = must(st, sg_zero, "suggest ZERO")
lev_zero = q(sg_zero, "leverage")
check("the debt-free deal's `leverage` parameter exists on the shipped model",
      lev_zero is not None and lev_zero.get("source") == "RATIO:NET_LEVERAGE",
      str(None if lev_zero is None else lev_zero.get("source")))
# THE defect, stated directly. Pre-fix: ModuleSourceResolver returns null for 0.0,
# ModelEngine.suggest() hits `if (value == null) continue`, and both of these are None.
check("a ZERO ratio is ANSWERED rather than silently skipped",
      lev_zero.get("answer") == "0", f"answer={lev_zero.get('answer')!r}")
check("the zero answer carries the module-sourced provenance (not invented locally)",
      lev_zero.get("answerSource") == "SYSTEM", str(lev_zero.get("answerSource")))
# 0.0 <= 2.0 is the shipped model's BEST leverage band (score 90). The zero is not
# merely recorded, it is scored — and scored as the strong signal it is. A regression
# that resolved zero to the WORST band would fail here, not just an absent-vs-zero one.
check("the zero scores in the strongest leverage band (0.0x <= 2.0x -> 90)",
      lev_zero.get("score") == 90.0, str(lev_zero.get("score")))

# The control proves the pre-fill was never broken in general, so section 2 is about
# the zero specifically and not about suggest() being dead.
st, sg_lev = call("POST", f"/risk/api/risk/{REF_LEV}/model/suggest", actor="risk.analyst")
sg_lev = must(st, sg_lev, "suggest LEV")
lev_lev = q(sg_lev, "leverage")
check("the leveraged control also answers `leverage` (both deals answer it now)",
      lev_lev.get("answer") is not None and lev_lev.get("score") is not None,
      f"answer={lev_lev.get('answer')!r} score={lev_lev.get('score')}")
check("the debt-free borrower answers NO FEWER parameters than the leveraged one",
      sg_zero["answeredCount"] >= sg_lev["answeredCount"],
      f"debt-free {sg_zero['answeredCount']} vs leveraged {sg_lev['answeredCount']}")


# ======================================== 2b. absent is still absent (the other direction)
print("== 2b. A deal with NO financials still resolves NOTHING — zero is not a licence ==")
# The companion hazard to DEFECT B: having stopped collapsing a genuine 0 to null, the
# resolver must not start treating the degenerate all-zero ratio set of an UNSPREAD deal as
# thirteen real figures. The ABSENT-vs-ZERO rule runs in both directions.
st, ci_bare = call("GET", f"/origination/api/applications/{REF_BARE}/credit-inputs")
ci_bare = must(st, ci_bare, "credit-inputs BARE")
# Anti-vacuity: this section is only meaningful if the degenerate set is really published.
# If origination ever starts omitting the keys instead, this check says so loudly rather
# than letting the section pass for a reason that has nothing to do with the gate.
check("origination really does publish a zero-filled ratio set for an unspread deal",
      (ci_bare.get("ratios") or {}).get("NET_LEVERAGE") == 0.0,
      str((ci_bare.get("ratios") or {}).get("NET_LEVERAGE")))
check("and the spread is not confirmed on it", ci_bare.get("spreadConfirmed") is False,
      str(ci_bare.get("spreadConfirmed")))

st, sg_bare = call("POST", f"/risk/api/risk/{REF_BARE}/model/suggest", actor="risk.analyst")
sg_bare = must(st, sg_bare, "suggest BARE")
lev_bare = q(sg_bare, "leverage")
dscr_bare = q(sg_bare, "dscr")
# Fails if the spreadConfirmed gate is removed: leverage would answer "0" and score 90 —
# the best leverage band in the book, awarded to a borrower with no financials on file.
check("`leverage` is NOT answered from the degenerate zero-filled ratio set",
      lev_bare.get("answer") is None and lev_bare.get("score") is None,
      f"answer={lev_bare.get('answer')!r} score={lev_bare.get('score')}")
check("`dscr` is NOT answered from it either", dscr_bare.get("answer") is None,
      f"answer={dscr_bare.get('answer')!r}")
# And the consequence holds: with a mandatory module parameter genuinely unavailable, the
# scorecard stays unconfirmable. This is the gate that section 3 proves is NOT tripping for
# a real debt-free borrower, so the two sections together pin the behaviour from both sides.
must(*call("POST", f"/risk/api/risk/{REF_BARE}/model/answer",
           {"answers": [{"questionKey": "mgmt_quality", "value": "Strong"},
                        {"questionKey": "business_profile", "value": "Diversified / resilient"}]},
           actor="risk.analyst"), "hand-answer BARE")
# The heuristic recommendations on the standalone parameters must be DISPOSED OF first, or
# confirm answers 403 on the autonomy boundary and this section would read that refusal as
# its own. Note that the hand-answers ABOVE are themselves disposals -- writing a human value
# over a slot holding a machine recommendation is an adoption, whichever endpoint is used --
# which is why risk.analyst makes every answer here and credit.officer only ever checks. The
# human who disposes of a machine recommendation may not also sign the composite it feeds.
call("POST", f"/risk/api/risk/{REF_BARE}/model/adopt", {}, actor="risk.analyst")
st, conf_bare = call("POST", f"/risk/api/risk/{REF_BARE}/model/confirm", actor="credit.officer")
check("an unspread deal's scorecard cannot be confirmed (mandatory leverage unavailable)",
      st == 400 and "leverage" in json.dumps(conf_bare, default=str).lower(),
      f"HTTP {st} {conf_bare}")


# ============== 2c. an UNDEFINED ratio is absent too -- the inverse of DEFECT B
print("== 2c. A ratio whose DENOMINATOR is zero is ABSENT, not the best band ==")
# Having stopped collapsing a genuine 0 to null, the resolver must not start quoting
# safeDiv's FALLBACK as a figure. The two cases are indistinguishable in the published
# ratio map -- both read 0.0 -- so the resolver asks StandardRatios.undefinedKeys(),
# which owns which figure is each ratio's denominator. Nothing is recomputed here.
st, ci_undef = call("GET", f"/origination/api/applications/{REF_UNDEF}/credit-inputs")
ci_undef = must(st, ci_undef, "credit-inputs UNDEF")
# NON-VACUITY, in two parts: the conflation this section guards against must really exist
# upstream (the published ratio is 0.0), and the denominator must really be zero while the
# debt is real -- otherwise 2c could pass on a deal that simply has low leverage.
check("origination publishes NET_LEVERAGE 0.0 for the zero-EBITDA borrower too",
      (ci_undef.get("ratios") or {}).get("NET_LEVERAGE") == 0.0,
      str((ci_undef.get("ratios") or {}).get("NET_LEVERAGE")))
check("...and it is a zero DENOMINATOR over REAL debt, not a zero numerator",
      abs((ci_undef.get("latestFinancials") or {}).get("EBITDA", -1)) < 1
      and (ci_undef.get("latestFinancials") or {}).get("TOTAL_DEBT", 0) > 1e8,
      f"EBITDA={(ci_undef.get('latestFinancials') or {}).get('EBITDA')} "
      f"TOTAL_DEBT={(ci_undef.get('latestFinancials') or {}).get('TOTAL_DEBT')}")
check("and the spread IS confirmed, so spreadConfirmed is not what suppresses it",
      ci_undef.get("spreadConfirmed") is True, str(ci_undef.get("spreadConfirmed")))

st, sg_undef = call("POST", f"/risk/api/risk/{REF_UNDEF}/model/suggest", actor="risk.analyst")
sg_undef = must(st, sg_undef, "suggest UNDEF")
lev_undef = q(sg_undef, "leverage")
# THE assertion. Pre-fix this answered "0" and scored 90 -- the strongest leverage band --
# for a borrower with real debt and no earnings to service it from.
check("`leverage` is NOT answered from an UNDEFINED ratio",
      lev_undef.get("answer") is None and lev_undef.get("score") is None,
      f"answer={lev_undef.get('answer')!r} score={lev_undef.get('score')}")
check("and it is certainly not scored in the BEST leverage band",
      lev_undef.get("score") != 90.0, str(lev_undef.get("score")))
# THE CONTRAST that proves this is not a revert of DEFECT B's fix: the genuine zero from
# the debt-free borrower still answers and still scores 90. One of these two deals
# publishes 0.0 because the number IS zero and the other because the number does not
# exist, and only the first is a figure.
check("the GENUINE zero still answers and still scores the best band (DEFECT B stays fixed)",
      lev_zero.get("answer") == "0" and lev_zero.get("score") == 90.0,
      f"answer={lev_zero.get('answer')!r} score={lev_zero.get('score')}")
# CURRENT_RATIO's denominator is current liabilities, which this borrower genuinely has,
# so the suppression is per-ratio and not a blanket "this deal resolves nothing".
cr_undef = q(sg_undef, "current_ratio")
if cr_undef is not None and (cr_undef.get("source") or "").startswith("RATIO:"):
    check("a ratio whose denominator IS present still resolves on the same deal",
          cr_undef.get("answer") is not None,
          f"answer={cr_undef.get('answer')!r}")


# ============================================================ 3. the consequence
print("== 3. DEFECT B's consequence: the MANDATORY gate is reachable for a clean book ==")
# `leverage` is MANDATORY on corporate-rating-v1. Pre-fix it could never be answered
# for a debt-free borrower, so confirm() was permanently blocked on "unmet
# constraints" — the model of record was unusable for the best credit in the book.
# mgmt_quality / business_profile are answered BY HAND here so that `leverage` is the
# only thing this gate can be failing on.
must(*call("POST", f"/risk/api/risk/{REF_ZERO}/model/answer",
           {"answers": [{"questionKey": "mgmt_quality", "value": "Strong"},
                        {"questionKey": "business_profile", "value": "Diversified / resilient"}]},
           actor="risk.analyst"), "hand-answer ZERO")
# Same autonomy boundary as 2b: the heuristic recommendations are adopted by risk.analyst,
# leaving credit.officer free to be the second human who confirms.
must(*call("POST", f"/risk/api/risk/{REF_ZERO}/model/adopt", {}, actor="risk.analyst"),
     "adopt ZERO recommendations")
st, conf_zero = call("POST", f"/risk/api/risk/{REF_ZERO}/model/confirm", actor="credit.officer")
check("the debt-free borrower's model CAN be confirmed (mandatory leverage answered)",
      st == 200 and isinstance(conf_zero, dict) and conf_zero.get("status") == "CONFIRMED",
      f"HTTP {st} {conf_zero.get('errors') if isinstance(conf_zero, dict) else conf_zero}")
check("the confirmation names the human who made it",
      isinstance(conf_zero, dict) and conf_zero.get("confirmedBy") == "credit.officer",
      str(conf_zero.get("confirmedBy") if isinstance(conf_zero, dict) else conf_zero))


# ============================================================ 4. DEFECT A
print("== 4. DEFECT A: the deterministic pre-fill is SYSTEM, never AI ==")
sug_ev = events(REF_ZERO, "MODEL_SUGGESTED")
check("the pre-fill run is on the trail at all (the filter is not matching nothing)",
      len(sug_ev) >= 1, f"{len(sug_ev)} MODEL_SUGGESTED events")
# THE defect, stated directly. Pre-fix every one of these read actorType "AI".
check("no MODEL_SUGGESTED event is attributed to AI",
      all(e.get("actorType") != "AI" for e in sug_ev),
      str([(e.get("actor"), e.get("actorType")) for e in sug_ev]))
check("MODEL_SUGGESTED is attributed to the deterministic engine (SYSTEM / 'engine')",
      all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in sug_ev),
      str([(e.get("actor"), e.get("actorType")) for e in sug_ev]))
# The capability is still recorded — it just must not imply a model.
check("the event records the engine that ran, and records that no model was called",
      all((e.get("detail") or {}).get("engine") == "standalone-heuristic-scoring"
          and (e.get("detail") or {}).get("modelCall") is False for e in sug_ev),
      str([(e.get("detail") or {}).get("engine") for e in sug_ev]))
# ...and the GOVERNED CAPABILITY is named, not merely present. A SYSTEM-stamped event must still
# be joinable back to the AI_GOVERNANCE master that authorised it: "no model was called" and "this
# ran under the capability that may call one" are both true and an examiner needs both. Asserting
# the NAME, not just the key's presence, is what makes this a positive assertion rather than the
# absence of "AI" — it fails if the capability link is dropped while switching the stamp, and it
# fails if audit.ai is ever restored on this no-model run (actorType would read AI above).
check("the SYSTEM-stamped event still names the governed capability that authorised it",
      len(sug_ev) >= 1
      and all((e.get("detail") or {}).get("capability") == "MODEL_SCORING" for e in sug_ev),
      str([(e.get("detail") or {}).get("capability") for e in sug_ev]))

# The per-answer provenance must tell the same story as the trail: StandaloneScorer is
# a Java heuristic, so neither the screen nor the API may label its answer "AI".
mgmt_lev = q(sg_lev, "mgmt_quality")
check("a standalone heuristic answer is NOT labelled AI in the API/UI either",
      mgmt_lev.get("answerSource") != "AI", str(mgmt_lev.get("answerSource")))
check("it is labelled HEURISTIC and still carries its grounded rationale",
      mgmt_lev.get("answerSource") == "HEURISTIC" and bool(mgmt_lev.get("rationale")),
      f"src={mgmt_lev.get('answerSource')} rationale={str(mgmt_lev.get('rationale'))[:70]}")

# The sibling event stamped by the SAME method on the SAME subject must agree:
# MODEL_RESOLVED was already audit.engine before this round, so the two deterministic
# acts of the model engine now read identically. A regression that corrected only one
# of them would leave the trail telling two stories about one engine.
res_ev = events(REF_ZERO, "MODEL_RESOLVED")
check("the engine's other deterministic act agrees (MODEL_RESOLVED is SYSTEM too)",
      len(res_ev) >= 1 and all(e.get("actorType") == "SYSTEM" for e in res_ev),
      str([(e.get("actor"), e.get("actorType")) for e in res_ev]))


# ======================================== 5. the actor vocabulary is real (anti-vacuity)
print("== 5. The trail's actor vocabulary is real — section 4 cannot pass vacuously ==")
# "a check satisfied by a MISSING node" is a failure pattern this programme has shipped:
# if actorType were absent or null, every `!= "AI"` assertion in section 4 would pass for
# entirely the wrong reason. These checks make the absence a REAL absence.
st, aud = call("GET", f"/risk/api/audit/subject?type=Application&id={REF_ZERO}")
aud = must(st, aud, "full trail ZERO")
check("the deal carries a substantial trail (not an empty list)", len(aud) >= 3,
      f"{len(aud)} events: {[e.get('eventType') for e in aud]}")
check("EVERY event carries a populated actorType from the known vocabulary",
      len(aud) >= 3 and all(e.get("actorType") in ("HUMAN", "AI", "SYSTEM", "EXTERNAL") for e in aud),
      str(sorted({str(e.get("actorType")) for e in aud})))

# The trail genuinely DISCRIMINATES on one subject: the deterministic acts of the engine and
# the named human's act are distinguishable. Fails if either is mis-stamped as the other.
human_ev = [e for e in aud if e.get("eventType") == "RATING_CONFIRMED"]
check("the named-human act is stamped HUMAN and names the actor",
      len(human_ev) >= 1
      and all(e.get("actorType") == "HUMAN" and e.get("actor") == "credit.officer" for e in human_ev),
      str([(e.get("actor"), e.get("actorType")) for e in human_ev]))
check("one deal's trail carries BOTH deterministic (SYSTEM) and named-human (HUMAN) acts",
      {"SYSTEM", "HUMAN"} <= {e.get("actorType") for e in aud},
      str(sorted({str(e.get("actorType")) for e in aud})))

# The whole-deal statement, and the sharpest form of DEFECT A. Everything done to this deal was
# a deterministic computation or a named human act: rate, confirm rating, auto-score, answer,
# confirm model. NOTHING called a model. So NOTHING on its trail may claim AI. Before this
# round MODEL_SUGGESTED did, and this check fails the moment it does again.
# Deliberately NOT paired with a "and this capability IS still AI" control: with the shipped
# default (config/llm.yml `provider: ${HELIX_LLM_PROVIDER:none}`) no model is configured, so a
# suite that certified some event as genuinely AI-generated would be asserting a claim this
# stack cannot substantiate — the same false attribution this round exists to remove. The
# vocabulary check above is the anti-vacuity guard instead.
ai_ev = [e for e in aud if e.get("actorType") == "AI"]
check("NO event on an all-deterministic, all-human deal is attributed to AI",
      len(ai_ev) == 0, str([(e.get("eventType"), e.get("actor")) for e in ai_ev]))


# ============================================================ 6. advisory invariant
print("== 6. The advisory invariant: authoritative grades byte-identical ==")
# Neither the deterministic pre-fill nor the human confirm may move a figure of record.
# The composite the pre-fill produced is advisory; the grade is authoritative.
g_lev = must(*call("GET", f"/risk/api/risk/{REF_LEV}"), "risk summary LEV after")["rating"]["finalGrade"]
g_zero = must(*call("GET", f"/risk/api/risk/{REF_ZERO}"), "risk summary ZERO after")["rating"]["finalGrade"]
check("the leveraged deal's authoritative grade is unchanged", g_lev == GRADE_LEV,
      f"{GRADE_LEV} -> {g_lev}")
check("the debt-free deal's authoritative grade is unchanged", g_zero == GRADE_ZERO,
      f"{GRADE_ZERO} -> {g_zero}")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
