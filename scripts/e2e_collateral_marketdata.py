#!/usr/bin/env python3
"""
MARKET_DATA feed driving collateral revaluation — e2e (C2).

The canonical ingestion contract (Envelope / Provenance / Connector / IngestionGuard) already
declared SourceSystem.MARKET_DATA and Canonical.MarketDataPoint with ZERO consumers. This suite
covers the adapter that wires them up in origination-service (which owns Collateral), mirroring
the screening / core-banking / bureau / CRM reference adapters: PUSH (an external caller POSTs a
raw vendor payload) and PULL (Helix fetches out — simulated by default so it is demoable with no
external system, live via helix.market-data.base-url, fail-soft).

Asserted governance invariants:

  * idempotent + provenance-stamped on every ingest (reuse IngestionGuard) — a REPLAY of the same
    idempotencyKey returns duplicate=true and is NOT applied twice;
  * an instrument with NO bound holding surfaces a WARNING — never a silent drop;
  * a feed-driven revaluation lands PENDING with trigger=MARKET_DATA and the source system /
    vendor / vendor reference / as-of / quoted unit value stamped on the row, so the origin of the
    figure is auditable from the revaluation itself;
  * THE INVARIANT — the live Collateral.marketValue is UNCHANGED while the revaluation is PENDING
    and moves ONLY after the explicit human apply. The feed never writes an authoritative figure;
  * SoD on that apply-gate — the actor who ingested the feed may not also apply the revaluation
    (403 forbiddenAutonomy); a different named human must;
  * the deterministic figures (authoritative rating grade / model grade / PD and the booked
    capital RWA / capital-required) are byte-identical across the whole run;
  * the feed is DETERMINISTIC, not AI: the ingest and the revaluation are stamped SYSTEM on the
    append-only trail, never AI.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import datetime
import json
import sys
import time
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


DEAL_AMOUNT = 40_000_000


def rated_deal(suffix):
    """cp -> app -> spread -> confirm -> rate -> confirm -> capital -> pricing; returns the app ref."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Mktdata {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"MKT{suffix}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": DEAL_AMOUNT, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "EQUITY_LISTED", "collateralValue": DEAL_AMOUNT * 2, "secured": True},
        actor="rm.user")
    reference = must(st, app, "application")["reference"]
    call("POST", f"/origination/api/applications/{reference}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{reference}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{reference}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/capital", actor="credit.ops")
    call("POST", f"/risk/api/risk/{reference}/pricing", actor="rm.user")
    return reference


def add_collateral(reference, description, market_value, actor="collateral.analyst"):
    st, c = call("POST", f"/origination/api/applications/{reference}/collaterals", {
        "collateralType": "EQUITY_LISTED", "description": description, "marketValue": market_value,
        "valuationDate": "2026-01-31", "valuationSource": "Exchange close", "haircut": 0.25,
        "owner": "Borrower", "location": "Mumbai", "perfectionStatus": "PERFECTED"}, actor=actor)
    return must(st, c, "add collateral " + description)


def live_mv(collateral_id, reference=None):
    st, cols = call("GET", f"/origination/api/applications/{reference or ref}/collaterals")
    if st != 200 or not isinstance(cols, list):
        return None
    for c in cols:
        if c.get("id") == collateral_id:
            return c.get("marketValue")
    return None


def revaluations(reference):
    st, rows = call("GET", f"/origination/api/collateral-intel/{reference}/revaluations")
    return rows if st == 200 and isinstance(rows, list) else []


def det_snapshot(reference):
    """The authoritative deterministic figures: rating + booked capital."""
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    r = s.get("rating") or {}
    cap = s.get("capital") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"), "pd": r.get("pd"),
            "rwa": cap.get("rwa"), "capitalRequired": cap.get("capitalRequired"),
            "appliedRiskWeight": cap.get("appliedRiskWeight")}


# Quotes are dated TODAY so the connector's "as-of is in the future" warning never fires
# regardless of when the suite runs (the assertions below expect a warning-free clean payload).
TODAY = datetime.date.today().isoformat()


def envelope(instrument, key, price, vendor="bloomberg-sim", quote_date=None,
             unit="INR", version="1.0"):
    quote_date = TODAY if quote_date is None else quote_date
    return {"source": "MARKET_DATA", "vendor": vendor, "idempotencyKey": key,
            "payloadVersion": version,
            "payload": {"symbol": instrument, "quoteDate": quote_date, "price": price,
                        "unit": unit, "source": "vendor-feed"}}


def push(env, actor="market.data.ops"):
    return call("POST", "/origination/api/market-data/ingest", env, actor=actor)


sfx = str(int(time.time() * 1000))[-9:]
ref = rated_deal(sfx)
INSTR = f"HELIX-EQ-{sfx}"
det0 = det_snapshot(ref)

# ============================================================ 1. instrument binding (human act)
print("== 1. Bind a holding to a market instrument — human act, writes no figure ==")
check("baseline deterministic figures captured (rating grade + booked capital present)",
      det0 is not None and det0.get("finalGrade") and det0.get("rwa") is not None, str(det0))
col = add_collateral(ref, "Listed equity pledge — 100,000 shares", 100_000_000)
col_id = col["id"]
check("collateral registered at MV 100,000,000", abs(col["marketValue"] - 100_000_000) < 1, str(col))
check("a fresh collateral carries no instrument binding",
      col.get("instrumentRef") in (None, ""), str(col.get("instrumentRef")))

st, bound = call("POST", f"/origination/api/collateral-intel/collaterals/{col_id}/instrument",
                 {"instrumentRef": INSTR.lower(), "quantity": 100_000}, actor="collateral.analyst")
bound = must(st, bound, "bind instrument")
check("instrumentRef normalised to upper case (matching is case-insensitive)",
      bound.get("instrumentRef") == INSTR, str(bound.get("instrumentRef")))
check("instrumentQuantity round-trips", abs((bound.get("instrumentQuantity") or 0) - 100_000) < 1,
      str(bound.get("instrumentQuantity")))
check("binding does NOT touch the market value (still 100,000,000)",
      abs(bound.get("marketValue", 0) - 100_000_000) < 1, str(bound.get("marketValue")))
st, aud = call("GET", f"/origination/api/audit/subject?type=Application&id={ref}")
check("COLLATERAL_INSTRUMENT_BOUND stamped HUMAN on the trail",
      any(e.get("eventType") == "COLLATERAL_INSTRUMENT_BOUND" and e.get("actorType") == "HUMAN"
          for e in (aud or [])), "")

st, bad = call("POST", f"/origination/api/collateral-intel/collaterals/{col_id}/instrument",
               {"instrumentRef": INSTR, "quantity": -5}, actor="collateral.analyst")
check("negative quantity rejected (400)", bad is not None and st == 400, f"{st} {bad}")

# ============================================================ 2. PUSH ingest -> PENDING revaluation
print("\n== 2. PUSH a raw market-data payload — canonical envelope -> PENDING revaluation ==")
key1 = f"MKT-{sfx}-1"
n_before = len(revaluations(ref))
st, res = push(envelope(INSTR, key1, 400.0))
res = must(st, res, "market-data push")
check("ingest accepted (200, accepted=true, duplicate=false)",
      res.get("accepted") is True and res.get("duplicate") is False, str(res))
check("result carries source MARKET_DATA + the idempotency key + the instrument as canonicalRef",
      res.get("source") == "MARKET_DATA" and res.get("idempotencyKey") == key1
      and res.get("canonicalRef") == INSTR, str(res))
check("a bound holding produced no warnings on a clean payload", res.get("warnings") == [],
      str(res.get("warnings")))

rows = revaluations(ref)
check("exactly one new revaluation raised", len(rows) == n_before + 1, f"{n_before} -> {len(rows)}")
r1 = rows[0] if rows else {}
check("revaluation is PENDING (nothing applied by the feed)", r1.get("confirmStatus") == "PENDING",
      str(r1.get("confirmStatus")))
check("trigger is MARKET_DATA", r1.get("trigger") == "MARKET_DATA", str(r1.get("trigger")))
check("PER-UNIT quote scaled by the bound quantity (400 x 100,000 = 40,000,000)",
      abs(r1.get("newMarketValue", 0) - 40_000_000) < 1, str(r1.get("newMarketValue")))
check("previousMarketValue is the live figure on file (100,000,000)",
      abs(r1.get("previousMarketValue", 0) - 100_000_000) < 1, str(r1.get("previousMarketValue")))
check("drawn exposure derived deterministically from the deal (pooled facility total)",
      abs(r1.get("drawnExposure", 0) - DEAL_AMOUNT) < 1, str(r1.get("drawnExposure")))
check("LTV maths: 0.40 -> 1.00 against the 0.80 threshold, BREACH",
      abs(r1.get("ltvBefore", -1) - 0.40) < 1e-6 and abs(r1.get("ltvAfter", -1) - 1.00) < 1e-6
      and abs(r1.get("ltvThreshold", -1) - 0.80) < 1e-9 and r1.get("ltvBreached") is True
      and r1.get("alertSeverity") == "BREACH", str(r1))

print("\n== 2b. Provenance stamped on the revaluation row — the figure traces to its payload ==")
check("sourceSystem MARKET_DATA", r1.get("sourceSystem") == "MARKET_DATA", str(r1.get("sourceSystem")))
check("sourceVendor recorded", r1.get("sourceVendor") == "bloomberg-sim", str(r1.get("sourceVendor")))
check("sourceReference is the ingest idempotency key", r1.get("sourceReference") == key1,
      str(r1.get("sourceReference")))
check("payload version recorded", r1.get("sourcePayloadVersion") == "1.0",
      str(r1.get("sourcePayloadVersion")))
check("instrumentRef recorded on the revaluation", r1.get("instrumentRef") == INSTR,
      str(r1.get("instrumentRef")))
check("observation as-of + raw quoted unit value + unit recorded",
      r1.get("observationAsOf") == TODAY
      and abs((r1.get("observedUnitValue") or 0) - 400.0) < 1e-9
      and r1.get("observedUnit") == "INR", str(r1))
check("triggeredBy is the ingesting actor (the maker of the revaluation)",
      r1.get("triggeredBy") == "market.data.ops", str(r1.get("triggeredBy")))

st, iaud = call("GET", f"/origination/api/audit/subject?type=Instrument&id={INSTR}")
check("MARKET_DATA_INGESTED stamped SYSTEM (deterministic feed, never AI)",
      any(e.get("eventType") == "MARKET_DATA_INGESTED" and e.get("actorType") == "SYSTEM"
          for e in (iaud or [])), str(iaud)[:160])
st, aaud = call("GET", f"/origination/api/audit/subject?type=Application&id={ref}")
revald = [e for e in (aaud or []) if e.get("eventType") == "COLLATERAL_REVALUED"]
check("feed-driven COLLATERAL_REVALUED stamped SYSTEM, not AI",
      bool(revald) and all(e.get("actorType") == "SYSTEM" for e in revald),
      str([e.get("actorType") for e in revald]))

print("\n== 2c. THE INVARIANT — live market value UNCHANGED while the revaluation is PENDING ==")
check("live Collateral.marketValue still 100,000,000 (the feed wrote no figure)",
      abs((live_mv(col_id) or 0) - 100_000_000) < 1, str(live_mv(col_id)))
check("deterministic rating + capital byte-identical after the ingest", det_snapshot(ref) == det0,
      f"{det0} -> {det_snapshot(ref)}")

# ============================================================ 3. idempotent replay
print("\n== 3. REPLAY of the same idempotencyKey -> duplicate, NOT applied twice ==")
n_pre_replay = len(revaluations(ref))
st, res2 = push(envelope(INSTR, key1, 250.0))    # a DIFFERENT price under the SAME key
check("replay returns duplicate=true (200)", st == 200 and (res2 or {}).get("duplicate") is True,
      f"{st} {res2}")
check("replay raised NO second revaluation", len(revaluations(ref)) == n_pre_replay,
      f"{n_pre_replay} -> {len(revaluations(ref))}")
check("replay left the PENDING revaluation's figure untouched (40,000,000, not 25,000,000)",
      abs(revaluations(ref)[0].get("newMarketValue", 0) - 40_000_000) < 1,
      str(revaluations(ref)[0].get("newMarketValue")))
check("live market value still UNCHANGED after the replay",
      abs((live_mv(col_id) or 0) - 100_000_000) < 1, str(live_mv(col_id)))

# ============================================================ 4. SoD on the human apply-gate
print("\n== 4. Human apply-gate + SoD — the ingesting actor may not apply their own revaluation ==")
st, denied = call("POST", f"/origination/api/collateral-intel/revaluations/{r1['id']}/review",
                  {"apply": True, "note": "self-apply"}, actor="market.data.ops")
check("capturer applying own revaluation -> 403 forbiddenAutonomy", st == 403, f"{st} {denied}")
check("403 body names segregation of duties", "egregation" in json.dumps(denied or {}), str(denied))
check("still PENDING after the denied apply",
      revaluations(ref)[0].get("confirmStatus") == "PENDING",
      str(revaluations(ref)[0].get("confirmStatus")))
check("live market value STILL unchanged after the denied apply",
      abs((live_mv(col_id) or 0) - 100_000_000) < 1, str(live_mv(col_id)))

st, applied = call("POST", f"/origination/api/collateral-intel/revaluations/{r1['id']}/review",
                   {"apply": True, "note": "exchange close verified"}, actor="collateral.manager")
applied = must(st, applied, "apply revaluation")
check("a DIFFERENT named human applies -> APPLIED",
      applied.get("confirmStatus") == "APPLIED" and applied.get("reviewedBy") == "collateral.manager",
      str(applied))
check("live market value moves ONLY after the human apply (100,000,000 -> 40,000,000)",
      abs((live_mv(col_id) or 0) - 40_000_000) < 1, str(live_mv(col_id)))
st, re_apply = call("POST", f"/origination/api/collateral-intel/revaluations/{r1['id']}/review",
                    {"apply": True}, actor="credit.officer")
check("re-review rejected (already APPLIED, 409)", st == 409, f"{st}")
check("deterministic rating + capital STILL byte-identical after the human apply",
      det_snapshot(ref) == det0, f"{det0} -> {det_snapshot(ref)}")

# ============================================================ 5. unmatched instrument -> warning
print("\n== 5. Unmatched instrument surfaces a WARNING — never a silent drop ==")
unbound = f"HELIX-UNBOUND-{sfx}"
n_pre_unmatched = len(revaluations(ref))
st, ures = push(envelope(unbound, f"MKT-{sfx}-UNB", 123.45))
ures = must(st, ures, "unmatched push")
check("unmatched observation is still accepted (recorded, not dropped)",
      ures.get("accepted") is True and ures.get("duplicate") is False, str(ures))
warn_txt = " ".join(ures.get("warnings") or [])
check("a warning is surfaced naming the unbound instrument",
      bool(ures.get("warnings")) and unbound in warn_txt, str(ures.get("warnings")))
check("nothing was revalued for an unbound instrument",
      len(revaluations(ref)) == n_pre_unmatched, f"{n_pre_unmatched} -> {len(revaluations(ref))}")
st, ures2 = push(envelope(unbound, f"MKT-{sfx}-UNB", 123.45))
check("the unmatched observation is still idempotent on replay",
      st == 200 and (ures2 or {}).get("duplicate") is True, f"{st} {ures2}")

# ============================================================ 6. guards (surfaced, never silent)
print("\n== 6. Guards — blank key / blank symbol / non-positive quote all 400, not 500 ==")
st, g = call("POST", "/origination/api/market-data/ingest", envelope(INSTR, "", 400.0),
             actor="market.data.ops")
check("blank idempotencyKey rejected (400)", st == 400, f"{st} {g}")
st, g = push(envelope("", f"MKT-{sfx}-BLANK", 400.0))
check("blank symbol rejected (400)", st == 400, f"{st} {g}")
st, g = push(envelope(INSTR, f"MKT-{sfx}-ZERO", 0.0))
check("zero/negative quote rejected (400 — routes through the write-off path)", st == 400, f"{st} {g}")
st, g = push(envelope(INSTR, f"MKT-{sfx}-NEG", -12.5))
check("negative quote rejected (400)", st == 400, f"{st} {g}")

# ============================================================ 7. PULL (simulated default)
print("\n== 7. PULL (simulated default) — deterministic quote, no egress, same human gate ==")
st, mode = call("GET", "/origination/api/market-data/mode")
mode = must(st, mode, "market-data mode")
check("PULL source runs SIMULATED by default (no external system configured)",
      mode.get("mode") == "SIMULATED" and mode.get("source") == "MARKET_DATA", str(mode))
check("the feed declares itself DETERMINISTIC (not an AI capability)",
      mode.get("deterministic") is True, str(mode))

pull_instr = f"HELIX-PULL-{sfx}"
col2 = add_collateral(ref, "Listed equity pledge — 200,000 shares", 20_000_000)
must(*call("POST", f"/origination/api/collateral-intel/collaterals/{col2['id']}/instrument",
           {"instrumentRef": pull_instr, "quantity": 200_000}, actor="collateral.analyst"),
     "bind pull instrument")
n_pre_pull = len(revaluations(ref))
st, pres = call("POST", f"/origination/api/market-data/pull/{pull_instr}", None, actor="market.data.ops")
pres = must(st, pres, "market-data pull")
check("pull accepted", pres.get("accepted") is True and pres.get("duplicate") is False, str(pres))
check("pull raised exactly one revaluation", len(revaluations(ref)) == n_pre_pull + 1,
      f"{n_pre_pull} -> {len(revaluations(ref))}")
rp = revaluations(ref)[0]
check("pulled provenance marks 'simulated' (no external system was called)",
      "simulated" in str(rp.get("sourceVendor", "")).lower(), str(rp.get("sourceVendor")))
check("pulled revaluation is PENDING with trigger MARKET_DATA",
      rp.get("confirmStatus") == "PENDING" and rp.get("trigger") == "MARKET_DATA", str(rp))
check("pulled figure = quoted unit value x bound quantity (200,000)",
      rp.get("observedUnitValue") is not None
      and abs(rp.get("newMarketValue", 0) - rp["observedUnitValue"] * 200_000) < 0.01, str(rp))
check("live market value of the pulled holding UNCHANGED while PENDING (20,000,000)",
      abs((live_mv(col2["id"]) or 0) - 20_000_000) < 1, str(live_mv(col2["id"])))
st, pres2 = call("POST", f"/origination/api/market-data/pull/{pull_instr}", None, actor="market.data.ops")
check("re-pulling the same instrument on the same as-of day is idempotent (duplicate=true)",
      st == 200 and (pres2 or {}).get("duplicate") is True, f"{st} {pres2}")

# ============================================================ 8. fan-out + total-value quotes
print("\n== 8. Fan-out to every bound holding · a quantity-less holding takes the quote as a total ==")
fan = f"HELIX-FAN-{sfx}"
colA = add_collateral(ref, "Fan-out holding A — 100,000 units", 12_000_000)
colB = add_collateral(ref, "Fan-out holding B — 50,000 units", 6_000_000)
for c, qty in ((colA, 100_000), (colB, 50_000)):
    must(*call("POST", f"/origination/api/collateral-intel/collaterals/{c['id']}/instrument",
               {"instrumentRef": fan, "quantity": qty}, actor="collateral.analyst"), "bind fan")
n_pre_fan = len(revaluations(ref))
st, fres = push(envelope(fan, f"MKT-{sfx}-FAN", 90.0))
fres = must(st, fres, "fan-out push")
check("one observation fans out to BOTH bound holdings",
      len(revaluations(ref)) == n_pre_fan + 2, f"{n_pre_fan} -> {len(revaluations(ref))}")
fan_rows = [r for r in revaluations(ref) if r.get("instrumentRef") == fan]
by_col = {r.get("collateralId"): r for r in fan_rows}
check("holding A revalued 90 x 100,000 = 9,000,000",
      colA["id"] in by_col and abs(by_col[colA["id"]].get("newMarketValue", 0) - 9_000_000) < 1,
      str(by_col.get(colA["id"], {}).get("newMarketValue")))
check("holding B revalued 90 x 50,000 = 4,500,000",
      colB["id"] in by_col and abs(by_col[colB["id"]].get("newMarketValue", 0) - 4_500_000) < 1,
      str(by_col.get(colB["id"], {}).get("newMarketValue")))
check("both fan-out revaluations are PENDING (neither wrote a figure)",
      all(r.get("confirmStatus") == "PENDING" for r in fan_rows),
      str([r.get("confirmStatus") for r in fan_rows]))
check("live market values of both holdings UNCHANGED",
      abs((live_mv(colA["id"]) or 0) - 12_000_000) < 1
      and abs((live_mv(colB["id"]) or 0) - 6_000_000) < 1,
      f"{live_mv(colA['id'])} / {live_mv(colB['id'])}")

total = f"HELIX-TOTAL-{sfx}"
colC = add_collateral(ref, "Unlisted stake — no unit count on file", 8_000_000)
must(*call("POST", f"/origination/api/collateral-intel/collaterals/{colC['id']}/instrument",
           {"instrumentRef": total}, actor="collateral.analyst"), "bind total-value instrument")
st, tres = push(envelope(total, f"MKT-{sfx}-TOT", 7_000_000.0))
tres = must(st, tres, "total-value push")
check("a quantity-less holding surfaces a WARNING that the quote was read as a total value",
      any("instrumentQuantity" in w for w in (tres.get("warnings") or [])), str(tres.get("warnings")))
tot_rows = [r for r in revaluations(ref) if r.get("instrumentRef") == total]
check("the quote itself becomes the new market value (7,000,000)",
      bool(tot_rows) and abs(tot_rows[0].get("newMarketValue", 0) - 7_000_000) < 1,
      str(tot_rows[0].get("newMarketValue") if tot_rows else None))

# ============================================================ 8c. re-bind preserves the quantity
print("\n== 8c. Re-binding without a quantity PRESERVES the units on file ==")
st, rebound = call("POST", f"/origination/api/collateral-intel/collaterals/{colA['id']}/instrument",
                   {"instrumentRef": fan}, actor="collateral.analyst")
rebound = must(st, rebound, "re-bind without quantity")
check("instrumentQuantity survives a quantity-less re-bind (100,000)",
      abs((rebound.get("instrumentQuantity") or 0) - 100_000) < 1,
      str(rebound.get("instrumentQuantity")))
st, fres2 = push(envelope(fan, f"MKT-{sfx}-FAN2", 80.0))
fres2 = must(st, fres2, "second fan-out push")
check("the next quote is still scaled per unit after the re-bind (80 x 100,000 = 8,000,000)",
      any(r.get("collateralId") == colA["id"] and abs(r.get("newMarketValue", 0) - 8_000_000) < 1
          for r in revaluations(ref) if r.get("sourceReference") == f"MKT-{sfx}-FAN2"),
      str([r.get("newMarketValue") for r in revaluations(ref)[:2]]))

# ============================================================ 8d. staleness / supersede guard
print("\n== 8d. Applying an OLDER pending revaluation after a newer one is refused ==")
a_rows = sorted([r for r in revaluations(ref)
                 if r.get("collateralId") == colA["id"] and r.get("confirmStatus") == "PENDING"],
                key=lambda r: r["id"])
check("holding A has two pending revaluations to order", len(a_rows) >= 2, str([r["id"] for r in a_rows]))
older, newer = a_rows[0], a_rows[-1]
st, ap = call("POST", f"/origination/api/collateral-intel/revaluations/{newer['id']}/review",
              {"apply": True, "note": "latest close applied"}, actor="collateral.manager")
check("the NEWER revaluation applies", st == 200 and (ap or {}).get("confirmStatus") == "APPLIED",
      f"{st} {ap}")
st, stale = call("POST", f"/origination/api/collateral-intel/revaluations/{older['id']}/review",
                 {"apply": True}, actor="collateral.manager")
check("the OLDER revaluation is refused as superseded (409, no backwards write)", st == 409,
      f"{st} {stale}")
check("409 body names the superseding revaluation", "superseded" in json.dumps(stale or {}), str(stale))
check("live market value holds the NEWER figure (8,000,000), not the older 9,000,000",
      abs((live_mv(colA["id"]) or 0) - 8_000_000) < 1, str(live_mv(colA["id"])))
st, rej = call("POST", f"/origination/api/collateral-intel/revaluations/{older['id']}/review",
               {"apply": False, "note": "superseded by a later close"}, actor="collateral.manager")
check("the superseded row can still be REJECTED (writes nothing)",
      st == 200 and (rej or {}).get("confirmStatus") == "REJECTED", f"{st} {rej}")

# ============================================================ 8e. terminal deals are skipped
print("\n== 8e. A holding on a WITHDRAWN deal is skipped with a warning, not revalued ==")
dead_ref = rated_deal(sfx + "D")
dead_instr = f"HELIX-DEAD-{sfx}"
st, dead_col = call("POST", f"/origination/api/applications/{dead_ref}/collaterals", {
    "collateralType": "EQUITY_LISTED", "description": "Pledge on a withdrawn deal",
    "marketValue": 5_000_000, "valuationDate": "2026-01-31", "valuationSource": "Exchange close",
    "haircut": 0.25, "owner": "Borrower", "location": "Mumbai",
    "perfectionStatus": "PERFECTED"}, actor="collateral.analyst")
dead_col = must(st, dead_col, "collateral on the doomed deal")
must(*call("POST", f"/origination/api/collateral-intel/collaterals/{dead_col['id']}/instrument",
           {"instrumentRef": dead_instr, "quantity": 10_000}, actor="collateral.analyst"), "bind dead")
# The withdrawal is the one status a person may still type (P0-2c, WITHDRAW_ONLY — the shipped default,
# on the test stack too): a HUMAN holding application-withdraw (RM / RM_HEAD / CREDIT_OPS) withdraws the
# un-routed deal. credit.officer (CREDIT_OFFICER) does not hold it, so the fixture is the deal's own RM.
st, wd = call("PATCH", f"/origination/api/applications/{dead_ref}/status", {"status": "WITHDRAWN"},
              actor="rm.user")
wd = must(st, wd, "withdraw deal (rm.user, application-withdraw)")
st, wapp = call("GET", f"/origination/api/applications/{dead_ref}")
check("8e precondition: the un-routed deal is WITHDRAWN by its RM (a person holding application-withdraw), "
      "never on a decision basis",
      st == 200 and (wapp or {}).get("status") == "WITHDRAWN"
      and (wapp or {}).get("statusBasis") in ("ORIGINATION", "ADMIN_PATCH")
      and (wapp or {}).get("statusAttributedTo") == "rm.user",
      str({k: (wapp or {}).get(k) for k in ("status", "statusBasis", "statusAttributedTo")}))
st, dres = push(envelope(dead_instr, f"MKT-{sfx}-DEAD", 500.0))
dres = must(st, dres, "push against a withdrawn deal")
check("the observation is accepted (recorded, not dropped)", dres.get("accepted") is True, str(dres))
check("a warning names the skipped holding and its terminal status",
      any(str(dead_col["id"]) in w and "WITHDRAWN" in w for w in (dres.get("warnings") or [])),
      str(dres.get("warnings")))
check("no revaluation was raised on the withdrawn deal", revaluations(dead_ref) == [],
      str(revaluations(dead_ref)))
check("the withdrawn deal's collateral value is untouched (5,000,000)",
      abs((live_mv(dead_col["id"], dead_ref) or 0) - 5_000_000) < 1,
      str(live_mv(dead_col["id"], dead_ref)))

# ============================================================ 9. closing invariant
print("\n== 9. Closing invariant — deterministic figures byte-identical across the whole run ==")
det1 = det_snapshot(ref)
check("authoritative rating (modelGrade / finalGrade / PD) UNCHANGED by the market-data feed",
      det1 is not None and det0 is not None
      and (det1["modelGrade"], det1["finalGrade"], det1["pd"])
      == (det0["modelGrade"], det0["finalGrade"], det0["pd"]),
      f"{det0} -> {det1}")
check("booked capital (RWA / capital required / applied risk weight) UNCHANGED",
      det1 is not None and det0 is not None
      and (det1["rwa"], det1["capitalRequired"], det1["appliedRiskWeight"])
      == (det0["rwa"], det0["capitalRequired"], det0["appliedRiskWeight"]),
      f"{det0} -> {det1}")
pending = [r for r in revaluations(ref) if r.get("confirmStatus") == "PENDING"]
check("every remaining feed-driven revaluation is still awaiting a human apply",
      len(pending) >= 4 and all(r.get("trigger") == "MARKET_DATA" for r in pending),
      f"{len(pending)} pending")

print(f"\n== collateral market-data: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
