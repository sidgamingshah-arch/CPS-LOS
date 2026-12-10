#!/usr/bin/env python3
"""
AI governance switch — e2e assertion.

Exercises the AI_GOVERNANCE master + AiGovernanceClient enforcement:
  1. Default state: AI capabilities are enabled; an AI endpoint succeeds.
  2. Disable a capability (default record): the same endpoint returns 403; the
     deterministic lifecycle (spread / rate / capital / pricing) still works.
  3. Re-enable: the endpoint succeeds again.
  4. Jurisdiction override: switch off the capability for a specific jurisdiction
     only; an application in that jurisdiction is blocked; an application in
     another jurisdiction (using the default) still works.
  7d. CPT provenance + wallet currency: on provider none the persisted generatedBy is
     'engine:cpt-generator' and agrees with the run's own CPT_GENERATED stamp;
     walletSizing.currency is the latest SPREAD period's currency (INR for an INR spread,
     USD for a USD spread on an INR-booked application, so it cannot be the application's);
     baseRevenue, every scenario path and the indicative wallet equal an independent
     recomputation from the spread; and every linked deal's GET /risk/api/risk/{ref} is
     200 with a rating and a pricing before, and byte-identical after, the generate.
"""
import json
import math
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="test.user"):
    url = GW + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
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


def set_capability(jurisdiction, key, enabled, actor="config.admin"):
    """Propose + approve an AI_GOVERNANCE master change (maker-checker)."""
    body = {
        "recordKey": key, "jurisdiction": jurisdiction,
        "payload": {"enabled": enabled, "description": f"toggled by e2e governance test"},
    }
    st, rec = call("POST", "/config/api/masters/AI_GOVERNANCE", body, actor=actor)
    assert st in (200, 201), f"propose failed {st} {rec}"
    # checker (must differ from maker for SoD)
    st2, _ = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    assert st2 == 200, f"approve failed {st2}"


def invalidate(service):
    """Drop the AiGovernanceClient snapshot on a service so the toggle is live now
    (instead of waiting out the cache TTL)."""
    st, body = call("POST", f"/{service}/api/governance/ai/cache/invalidate")
    assert st == 200 and body and body.get("invalidated") is True, f"invalidate {service}: {st} {body}"


print("== 1. Capability catalogue + default state ==")
st, caps = call("GET", "/config/api/governance/ai/capabilities")
check("catalogue exposes capabilities", st == 200 and len(caps) >= 5, f"{st}")
st, res = call("GET", "/config/api/governance/ai/resolved")
caps_map = res["capabilities"] if isinstance(res, dict) else {}
check("default DOC_INTEL enabled", caps_map.get("doc-intel", {}).get("enabled") is True, str(caps_map.get("doc-intel")))
# Financial-statement spreading extraction is now a first-class governed capability (was invisible).
cap_keys = {c.get("key") if isinstance(c, dict) else c for c in caps}
check("financial-extraction is in the AI-governance catalogue", "financial-extraction" in cap_keys, str(cap_keys))
check("financial-extraction enabled by default",
      caps_map.get("financial-extraction", {}).get("enabled") is True, str(caps_map.get("financial-extraction")))

print("\n== 2. Seed a minimal deal we can run AI against ==")
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Atlas Industries Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": "L99000MH2001PLC900020",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
assert st == 200, cp
cp_id, cp_ref = cp["id"], cp["reference"]
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp_id, "counterpartyRef": cp_ref, "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 600_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Expansion",
    "collateralType": "PROPERTY", "collateralValue": 500_000_000, "secured": True}, actor="rm.user")
assert st == 200, app
ref = app["reference"]

# An AI surface that triggers a deterministic computation first: collateral-intel
# requires the application; if AI is on it returns an extraction.
def call_collateral_extract():
    return call("POST", f"/origination/api/collateral-intel/{ref}/extract",
                {"documentKind": "VALUATION_REPORT", "text": "Property value INR 50,00,00,000 — valuer M/s Knight."},
                actor="analyst.user")

print("\n== 3. AI capability enabled -> endpoint succeeds ==")
st, _ = call_collateral_extract()
check("collateral-intel works when enabled", st == 200, f"{st}")

print("\n== 4. Disable COLLATERAL_INTEL globally -> 403; deterministic path still works ==")
set_capability(None, "collateral-intel", False)
invalidate("origination")
st, body = call_collateral_extract()
check("collateral-intel blocked with 403 when disabled", st == 403, f"{st} {body}")
check("403 message names the capability", "collateral-intel" in str(body), str(body))

# Deterministic lifecycle still works while AI is off:
st, _ = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
    {"label": "FY2024", "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": {"value": 4e9, "sourceDocument": "manual", "confidence": 1.0},
        "COGS": {"value": 2.6e9, "sourceDocument": "manual", "confidence": 1.0},
        "OPERATING_EXPENSES": {"value": 0.6e9, "sourceDocument": "manual", "confidence": 1.0},
        "DEPRECIATION": {"value": 0.15e9, "sourceDocument": "manual", "confidence": 1.0},
        "INTEREST_EXPENSE": {"value": 0.12e9, "sourceDocument": "manual", "confidence": 1.0},
        "TAX": {"value": 0.1e9, "sourceDocument": "manual", "confidence": 1.0},
        "TOTAL_ASSETS": {"value": 5e9, "sourceDocument": "manual", "confidence": 1.0},
        "CURRENT_ASSETS": {"value": 2e9, "sourceDocument": "manual", "confidence": 1.0},
        "CASH": {"value": 0.5e9, "sourceDocument": "manual", "confidence": 1.0},
        "CURRENT_LIABILITIES": {"value": 1.3e9, "sourceDocument": "manual", "confidence": 1.0},
        "SHORT_TERM_DEBT": {"value": 0.4e9, "sourceDocument": "manual", "confidence": 1.0},
        "LONG_TERM_DEBT": {"value": 1.0e9, "sourceDocument": "manual", "confidence": 1.0},
        "CURRENT_PORTION_LTD": {"value": 0.15e9, "sourceDocument": "manual", "confidence": 1.0},
        "NET_WORTH": {"value": 2.3e9, "sourceDocument": "manual", "confidence": 1.0},
        "CFO": {"value": 0.55e9, "sourceDocument": "manual", "confidence": 1.0}}}]},
    actor="analyst.user")
call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
st_rate, _ = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
check("deterministic rating works while AI off", st_rate == 200, f"{st_rate}")

print("\n== 5. Re-enable -> endpoint succeeds again ==")
set_capability(None, "collateral-intel", True)
invalidate("origination")
st, _ = call_collateral_extract()
check("collateral-intel works after re-enable", st == 200, f"{st}")

print("\n== 6. Jurisdiction override: block only for AE-CBUAE, leave RBI on ==")
# Disable doc-intel for AE-CBUAE only. The IN-RBI application above should still
# be able to use doc-intel because the default for IN-RBI says enabled.
set_capability("AE-CBUAE", "collateral-intel", False)
invalidate("origination")
st, _ = call_collateral_extract()
check("IN-RBI deal unaffected by AE-CBUAE override", st == 200, f"{st}")

# Now create an AE-CBUAE application and confirm it IS blocked.
st, cp2 = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Emirates Cement LLC", "legalForm": "LLC", "registrationNo": "AE-CR-9999",
    "jurisdiction": "AE-CBUAE", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "AE",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
st, app2 = call("POST", "/origination/api/applications", {
    "counterpartyId": cp2["id"], "counterpartyRef": cp2["reference"], "counterpartyName": cp2["legalName"],
    "jurisdiction": "AE-CBUAE", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 200_000_000, "currency": "AED", "tenorMonths": 36, "purpose": "Plant",
    "collateralType": "PROPERTY", "collateralValue": 250_000_000, "secured": True}, actor="rm.user")
ref2 = app2["reference"]
st, body = call("POST", f"/origination/api/collateral-intel/{ref2}/extract",
                {"documentKind": "VALUATION_REPORT", "text": "Property value AED 1,50,00,000 valuer."},
                actor="analyst.user")
check("AE-CBUAE deal blocked by jurisdiction override", st == 403, f"{st} {body}")

# clean up: turn AE-CBUAE override back on so the e2e_smoke run isn't affected
set_capability("AE-CBUAE", "collateral-intel", True)
invalidate("origination")

print("\n== 7. Newly-wired gates: every remaining AI capability is enforced ==")
# The deal from section 2 ('Atlas Industries Ltd') is fully rated/capitalised/priced,
# so each gate below has the upstream state it needs.

# 7a. PRICING_EXCEPTION — proposing a concession requires the deal to be priced;
# section 4 only rated it, so compute capital + pricing explicitly here.
call("POST", f"/risk/api/risk/{ref}/capital", actor="analyst.user")
call("POST", f"/risk/api/risk/{ref}/pricing", actor="analyst.user")

set_capability(None, "pricing-exception", False)
invalidate("risk")
st, body = call("POST", f"/risk/api/risk/{ref}/pricing/exception",
                {"proposedRate": 0.08, "reason": "strategic client"}, actor="rm.user")
check("pricing-exception blocked when disabled", st == 403, f"{st} {body}")
set_capability(None, "pricing-exception", True)
invalidate("risk")

# 7b. COVENANT_INTEL — extraction from CP free text.
set_capability(None, "covenant-intel", False)
invalidate("decision")
st, body = call("POST", f"/decision/api/covenants/intel/{ref}/extract",
                {"text": "Maintain DSCR >= 1.25 throughout."}, actor="analyst.user")
check("covenant-intel blocked when disabled", st == 403, f"{st} {body}")
set_capability(None, "covenant-intel", True)
invalidate("decision")

# 7c. CPT — generated on the counterparty, not a deal.
set_capability(None, "cpt", False)
invalidate("decision")
st, body = call("POST", f"/decision/api/cpt/{cp_ref}/generate", {}, actor="rm.user")
check("cpt blocked when disabled", st == 403, f"{st} {body}")
set_capability(None, "cpt", True)
invalidate("decision")

print("\n== 7d. CPT provenance + wallet currency: engine on provider none, the spread's own "
      "currency, the deterministic projection, and no authoritative figure moved ==")
# The CPT's generated_by column was the literal 'ai:cpt-generator' on every run, including every
# run on the shipped provider=none default where no model was called; and its wallet sizing printed
# amounts with no currency at all. This section asserts both against the run's OWN evidence: the
# effective provider, the CPT_GENERATED event of that very version, and the spread the wallet base
# was read from — then that generating the plan moved no rating or pricing of record.
st, llm_cfg = call("GET", "/config/api/governance/llm/config")
provider = (llm_cfg or {}).get("provider") if st == 200 and isinstance(llm_cfg, dict) else None
check("the effective LLM provider is readable (it decides which provenance is the true one)",
      provider is not None, f"{st} {llm_cfg}")


def cpt_lines(rev):
    """A one-period spread proportional to `rev`, every line in the period's own currency."""
    def ln(v):
        return {"value": v, "sourceDocument": "manual", "confidence": 1.0}
    return {"REVENUE": ln(rev), "COGS": ln(rev * 0.65), "OPERATING_EXPENSES": ln(rev * 0.15),
            "DEPRECIATION": ln(rev * 0.0375), "INTEREST_EXPENSE": ln(rev * 0.03),
            "TAX": ln(rev * 0.025), "TOTAL_ASSETS": ln(rev * 1.25), "CURRENT_ASSETS": ln(rev * 0.5),
            "CASH": ln(rev * 0.125), "CURRENT_LIABILITIES": ln(rev * 0.325),
            "SHORT_TERM_DEBT": ln(rev * 0.1), "LONG_TERM_DEBT": ln(rev * 0.25),
            "CURRENT_PORTION_LTD": ln(rev * 0.0375), "NET_WORTH": ln(rev * 0.575),
            "CFO": ln(rev * 0.1375)}


def java_round4(v):
    """Math.round(v * 10000.0) / 10000.0 — Java's half-up, not Python's banker's rounding."""
    return math.floor(v * 10000.0 + 0.5) / 10000.0


def expected_wallet(base, trend=0.10):
    """The CPT's wallet sizing recomputed from the spread's base revenue, independently."""
    scen = {}
    for label, delta in (("BEST_CASE", trend + 0.08), ("MOST_LIKELY", trend),
                         ("WORST_CASE", trend - 0.15)):
        path, r = [], base
        for _ in range(3):
            r = r * (1 + delta)
            path.append(java_round4(r))
        scen[label] = (java_round4(delta), path)
    cumul, r = 0.0, base
    for _ in range(3):
        r = r * (1 + trend)
        cumul += r
    return scen, math.floor(cumul * 0.25 + 0.5)


def close(a, b, tol=1e-6):
    return a is not None and b is not None and abs(a - b) <= tol * max(1.0, abs(b))


def risk_figures(r):
    st_r, body = call("GET", f"/risk/api/risk/{r}")
    rating = (body or {}).get("rating") if isinstance(body, dict) else None
    pricing = (body or {}).get("pricing") if isinstance(body, dict) else None
    key = None
    if rating and pricing:
        key = {"finalGrade": rating.get("finalGrade"), "pd": rating.get("pd"),
               "lgd": rating.get("lgd"), "recommendedRate": pricing.get("recommendedRate"),
               "raroc": pricing.get("raroc")}
    return st_r, rating, pricing, key, json.dumps(body, sort_keys=True)


def cpt_case(label, cp_reference, posted_revenue, want_currency):
    st_a, linked = call("GET", f"/origination/api/applications/by-counterparty/{cp_reference}")
    linked_refs = [a_.get("reference") for a_ in (linked or [])] if st_a == 200 else []
    check(f"{label}: the counterparty has a linked deal to protect (a before/after over no deal "
          f"would prove nothing)", len(linked_refs) >= 1, f"{st_a} {linked}")
    before = {r: risk_figures(r) for r in linked_refs}
    check(f"{label}: every linked deal's risk summary is 200 with a rating AND a pricing of record "
          f"before the plan is generated (non-vacuous baseline)",
          all(b[0] == 200 and b[1] and b[2] and b[3] for b in before.values()),
          str({r: (b[0], bool(b[1]), bool(b[2])) for r, b in before.items()}))

    st_g, cpt = call("POST", f"/decision/api/cpt/{cp_reference}/generate", {}, actor="rm.user")
    check(f"{label}: CPT generated", st_g == 200 and isinstance(cpt, dict), f"{st_g} {cpt}")
    if st_g != 200 or not isinstance(cpt, dict):
        return
    st_t, trail = call("GET", f"/decision/api/audit/subject?type=Counterparty&id={cp_reference}")
    gen = [e for e in (trail or []) if e.get("eventType") == "CPT_GENERATED"
           and (e.get("detail") or {}).get("version") == cpt.get("version")]
    check(f"{label}: exactly one CPT_GENERATED event records this version's run",
          st_t == 200 and len(gen) == 1, f"{st_t} {[(e.get('eventType'), e.get('detail')) for e in gen]}")
    drafted = bool(gen and (gen[0].get("detail") or {}).get("llmDrafted") is True)
    if provider == "none":
        check(f"{label}: on provider none the persisted generatedBy is 'engine:cpt-generator' — the "
              f"column no longer claims a model generated a plan no model touched",
              cpt.get("generatedBy") == "engine:cpt-generator", str(cpt.get("generatedBy")))
        check(f"{label}: ...and it agrees with the run's own audit stamp: SYSTEM, no llmDrafted",
              bool(gen) and not drafted and gen[0].get("actorType") == "SYSTEM",
              str([(e.get("actorType"), e.get("detail")) for e in gen]))
    else:
        print(f"  NOTE  provider is {provider!r}: asserting generatedBy against this run's own "
              f"llmDrafted instead of the provider-none value")
        check(f"{label}: generatedBy follows this run's own llmDrafted",
              cpt.get("generatedBy") == ("ai:cpt-generator" if drafted else "engine:cpt-generator"),
              f"{cpt.get('generatedBy')} drafted={drafted}")

    st_e, env = call("GET", f"/origination/api/applications/{linked_refs[0]}/envelope")
    pf = (env or {}).get("periodFinancials") or [] if st_e == 200 else []
    check(f"{label}: fixture — the spread's latest period is stated in {want_currency}",
          bool(pf) and pf[0].get("currency") == want_currency, str(pf[:1])[:200])
    ws = cpt.get("walletSizing") or {}
    check(f"{label}: walletSizing.currency is the latest spread period's currency "
          f"({want_currency}) and names where it was read",
          ws.get("currency") == want_currency and ws.get("currencySource") == "LATEST_SPREAD_PERIOD",
          f"currency={ws.get('currency')} source={ws.get('currencySource')}")
    lf_rev = ((env or {}).get("latestFinancials") or {}).get("REVENUE")
    check(f"{label}: baseRevenue is the spread's own REVENUE, quoted verbatim",
          close(ws.get("baseRevenue"), posted_revenue) and close(lf_rev, posted_revenue),
          f"base={ws.get('baseRevenue')} envelope={lf_rev} posted={posted_revenue}")
    scen_want, wallet_want = expected_wallet(posted_revenue, ws.get("trendFactor") or 0.10)
    got = {s.get("label"): s for s in ws.get("scenarios") or []}
    check(f"{label}: every scenario's delta and 3-year path equal the deterministic recomputation "
          f"from the spread (stating a currency moved no amount)",
          set(got) == set(scen_want)
          and all(close(got[k].get("deltaPct"), d) and len(got[k].get("projectedRevenue") or []) == 3
                  and all(close(x, y) for x, y in zip(got[k]["projectedRevenue"], p))
                  for k, (d, p) in scen_want.items()),
          f"got={ {k: (v.get('deltaPct'), v.get('projectedRevenue')) for k, v in got.items()} } "
          f"want={scen_want}")
    check(f"{label}: the indicative wallet equals the recomputation too",
          (ws.get("indicativeWallet") or {}).get("amount") == wallet_want,
          f"{ws.get('indicativeWallet')} want={wallet_want}")

    after = {r: risk_figures(r) for r in linked_refs}
    check(f"{label}: INVARIANT — grade / PD / LGD / recommended rate / RAROC of every linked deal "
          f"are unchanged by generating the plan",
          all(after[r][0] == 200 and after[r][3] == before[r][3] for r in linked_refs),
          str({r: (before[r][3], after[r][3]) for r in linked_refs}))
    check(f"{label}: INVARIANT — and every linked deal's risk summary is byte-identical",
          all(after[r][4] == before[r][4] for r in linked_refs), "risk summary mutated")


# The INR deal: the Atlas counterparty of section 2, spread in INR in section 4 (REVENUE 4e9),
# rated there and capitalised + priced in 7a.
cpt_case("INR spread", cp_ref, 4e9, "INR")

# A USD-SPREAD counterparty whose application is booked in INR — so the currency can only have
# come from the spread period, never from the application or facility currency.
st, cp_usd = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Meridian Exports Ltd", "legalForm": "PUBLIC_LTD",
    "registrationNo": f"L99000MH2001PLC{int(time.time()) % 1000000:06d}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "TRADING", "country": "IN",
    "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
assert st == 200, cp_usd
st, app_usd = call("POST", "/origination/api/applications", {
    "counterpartyId": cp_usd["id"], "counterpartyRef": cp_usd["reference"],
    "counterpartyName": cp_usd["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
    "facilityType": "TERM_LOAN", "requestedAmount": 300_000_000, "currency": "INR",
    "tenorMonths": 48, "purpose": "Export working capital", "collateralType": "PROPERTY",
    "collateralValue": 400_000_000, "secured": True}, actor="rm.user")
assert st == 200, app_usd
ref_usd = app_usd["reference"]
USD_REVENUE = 6.0e7
st, _ = call("POST", f"/origination/api/applications/{ref_usd}/spread", {"periods": [
    {"label": "FY2024", "gaap": "IND_AS", "currency": "USD", "lines": cpt_lines(USD_REVENUE)}]},
    actor="analyst.user")
check("USD-spread fixture: the spread is accepted", st == 200, f"{st}")
call("POST", f"/origination/api/applications/{ref_usd}/spread/confirm", actor="credit.officer")
call("POST", f"/risk/api/risk/{ref_usd}/rate", actor="analyst.user")
call("POST", f"/risk/api/risk/{ref_usd}/capital", actor="analyst.user")
call("POST", f"/risk/api/risk/{ref_usd}/pricing", actor="analyst.user")
cpt_case("USD spread", cp_usd["reference"], USD_REVENUE, "USD")

# 7e. GROUP_SUGGEST — counterparty-service.
set_capability(None, "group-suggest", False)
invalidate("counterparty")
st, body = call("POST", f"/counterparty/api/initiation/counterparties/{cp_id}/group/suggest",
                {}, actor="rm.user")
check("group-suggest blocked when disabled", st == 403, f"{st} {body}")
set_capability(None, "group-suggest", True)
invalidate("counterparty")

# 7f. COPILOT — copilot-service.
set_capability(None, "copilot", False)
invalidate("copilot")
st, body = call("POST", "/copilot/api/copilot/ask",
                {"persona": "rm.user", "question": "what is my book exposure?"}, actor="rm.user")
check("copilot blocked when disabled", st == 403, f"{st} {body}")
set_capability(None, "copilot", True)
invalidate("copilot")

print(f"\n== AI governance e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
