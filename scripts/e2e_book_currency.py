#!/usr/bin/env python3
"""
Book currency honesty: portfolio-service's book aggregates never add two currencies as one unit.

The regression book holds INR, AED and USD exposures. GET /api/portfolio/summary used to add every
exposure's EAD, RWA and reported provision across currencies into totalEad / totalRwa /
totalReportedProvision / provisionByStage. GET /api/portfolio/concentration added EAD the same way, then
computed shares, utilisations and breaches against the EXPOSURE_LIMITS capital_base (a figure in the
jurisdiction's currency) and wrote every breach amount in rupees. GET /api/portfolio/stress did the same.

The platform's rule (deal-total routing, the deal envelope's SINGLE_CURRENCY / FX_CONVERTED / FX_UNAVAILABLE
basis) now applies to the book:

  1. Summary: per-currency breakdowns equal the raw per-currency sums of the exposure list. On a mixed
     book the legacy totals are FX_CONVERTED into the stated reporting currency at limit-service's
     governed rates, which are read here from limit-service itself. The rates and snapshot used are
     recorded. A reporting currency with no governed rate gives FX_UNAVAILABLE: null totals, never 0 and
     never a mix, with a warning that names the currency. A malformed code is a 400.
  2. Concentration (IN-RBI in INR, AE-CBUAE in AED): every EAD is converted into the jurisdiction's
     currency before aggregating. The total and each line equal Σ ead × governed rate, shares sum to 1,
     utilisation = exposure / limit, and no breach string carries ₹ on a non-INR figure.
  3. Stress: outcomesByCurrency equals Σ pd·lgd·ead per currency from the exposure list, and the book
     outcomes are the converted sums.
  4. The reads are deterministic: the summary read twice is byte-identical. e2e_escrow relies on this.
  5. MIS composition, Portfolio-360 and ECL by stage x jurisdiction: every bucket per currency (raw), the
     legacy buckets and totals the converted figure; an ungoverned reporting currency nulls them with a warning.
  6. Multi-dimensional concentration (scoped and global, IN-RBI in INR, AE-CBUAE in AED) and its stress: the
     total, the CURRENCY dimension and the base expected loss in converted amounts, shares summing to 1, breach
     money in the view's currency. Customer-360 names the exposure's own currency.

Every assertion here fails against the old code (no basis / breakdown fields; totals equal the raw mix;
AED breaches in ₹). The FX_UNAVAILABLE case is reached through ?reportingCurrency=<ungoverned code>. That
avoids booking an exposure in an ungoverned currency, which would make every later suite's book total
unstated.

If the live book is single-currency, one small AED and one small USD exposure are booked through the same
path e2e_concentration uses. On the regression book this is never needed.
"""
import json
import os
import sys
import urllib.error
import urllib.request

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="portfolio.manager"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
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
        print(f"  FAIL  {name}  {str(detail)[:600]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:400]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return b


def close(a, b, tol):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


def tol_for(x):
    return max(2.0, abs(x) * 1e-9)


def book(name, reg, amount, currency, jurisdiction, country):
    """Drive a deal to a booked exposure (the e2e_concentration path). Only used on a single-currency book."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": name, "legalForm": "PUBLIC_LTD", "registrationNo": reg, "jurisdiction": jurisdiction,
        "segment": "MANUFACTURING", "sector": "MANUFACTURING", "country": country, "listedEntity": True,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"cp {name}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": name,
        "jurisdiction": jurisdiction, "segment": "MANUFACTURING", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": currency, "tenorMonths": 36, "purpose": "book-currency e2e",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.3, "secured": True}, actor="rm.user")
    app = must(st, app, f"app {name}")
    ref = app["reference"]
    lines = {k: {"value": v, "sourceDocument": "m", "confidence": 1.0} for k, v in {
        "REVENUE": 4e8, "COGS": 2.6e8, "OPERATING_EXPENSES": 0.6e8, "DEPRECIATION": 0.15e8,
        "INTEREST_EXPENSE": 0.12e8, "TAX": 0.1e8, "TOTAL_ASSETS": 5e8, "CURRENT_ASSETS": 2e8, "CASH": 0.5e8,
        "CURRENT_LIABILITIES": 1.3e8, "SHORT_TERM_DEBT": 0.4e8, "LONG_TERM_DEBT": 1.0e8,
        "CURRENT_PORTION_LTD": 0.15e8, "NET_WORTH": 2.3e8, "CFO": 0.55e8}.items()}
    call("POST", f"/origination/api/applications/{ref}/spread",
         {"periods": [{"label": "FY2024", "gaap": "IFRS", "currency": currency, "lines": lines}]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/capital", actor="analyst.user")
    st, b = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops")
    must(st, b, f"book {name}")
    return ref


def exposures():
    st, ex = call("GET", "/portfolio/api/portfolio/exposures", actor=None)
    return must(st, ex, "exposure list")


def ccy(e):
    c = (e.get("currency") or "").strip().upper()
    return c or "UNSTATED"


# ------------------------------------------------------------------ 0. the book and the governed rates
print("== 0. The live book holds several currencies; limit-service's governed rates ==")
ex = exposures()
have = {ccy(e) for e in ex}
if not ({"AED", "USD"} <= have and len(have) > 1):
    print("    the book is not mixed; booking one AED and one USD exposure")
    if "AED" not in have:
        book("Book Currency Gulf LLC", "BKCCY-AE-1", 25_000_000, "AED", "AE-CBUAE", "AE")
    if "USD" not in have:
        book("Book Currency Dollar Ltd", "BKCCY-US-1", 4_000_000, "USD", "IN-RBI", "IN")
    ex = exposures()
    have = {ccy(e) for e in ex}
if not (len(have) > 1 and {"AED", "USD"} <= have):
    must(0, sorted(have), "precondition: the book holds INR, AED and USD exposures")

st, fx = call("GET", "/limits/api/limits/eod/fx", actor=None)
fx = must(st, fx, "limit-service FX table")
RATES = {k.upper(): float(v) for k, v in (fx.get("rates") or {}).items()}
if not all(c in RATES for c in have):
    must(0, f"{sorted(have)} vs {sorted(RATES)}", "precondition: limit-service governs a rate for every book currency")


def rate(frm, to):
    return RATES[frm] / RATES[to]


raw_ead, raw_rwa, cnt = {}, {}, {}
for e in ex:
    c = ccy(e)
    raw_ead[c] = raw_ead.get(c, 0.0) + float(e.get("ead") or 0)
    raw_rwa[c] = raw_rwa.get(c, 0.0) + float(e.get("rwa") or 0)
    cnt[c] = cnt.get(c, 0) + 1
mixed_raw_ead = sum(raw_ead.values())
print(f"    {len(ex)} exposures: {', '.join(f'{c} {n}' for c, n in sorted(cnt.items()))}")

# ------------------------------------------------------------------ 1. summary
print("\n== 1. Summary: per-currency truth, and one stated figure at the governed rates ==")
st, s = call("GET", "/portfolio/api/portfolio/summary", actor=None)
s = must(st, s, "summary")
check("summary names its reporting currency (INR by default) and basis FX_CONVERTED on a mixed book",
      s.get("reportingCurrency") == "INR" and s.get("basis") == "FX_CONVERTED" and s.get("totalsCurrency") == "INR",
      {k: s.get(k) for k in ("reportingCurrency", "totalsCurrency", "basis")})
check("exposureCountByCurrency equals the exposure list's count per currency",
      s.get("exposureCountByCurrency") == cnt, f"{s.get('exposureCountByCurrency')} vs {cnt}")
ead_by = s.get("eadByCurrency") or {}
rwa_by = s.get("rwaByCurrency") or {}
check("eadByCurrency equals the raw per-currency EAD sums of the exposure list",
      set(ead_by) == set(raw_ead) and all(close(ead_by[c], raw_ead[c], 0.01 * cnt[c] + 0.01) for c in raw_ead),
      f"{ead_by} vs {raw_ead}")
check("rwaByCurrency equals the raw per-currency RWA sums of the exposure list",
      set(rwa_by) == set(raw_rwa) and all(close(rwa_by[c], raw_rwa[c], 0.01 * cnt[c] + 0.01) for c in raw_rwa),
      f"{rwa_by} vs {raw_rwa}")

exp_ead = sum(v * rate(c, "INR") for c, v in raw_ead.items())
exp_rwa = sum(v * rate(c, "INR") for c, v in raw_rwa.items())
check("totalEad = Σ EAD × governed rate into INR (read from limit-service)",
      close(s.get("totalEad"), exp_ead, tol_for(exp_ead)), f"{s.get('totalEad')} vs {exp_ead:.2f}")
check("totalRwa = Σ RWA × governed rate into INR",
      close(s.get("totalRwa"), exp_rwa, tol_for(exp_rwa)), f"{s.get('totalRwa')} vs {exp_rwa:.2f}")
check("  ...and totalEad is no longer the raw cross-currency mix",
      s.get("totalEad") is not None and abs(s["totalEad"] - mixed_raw_ead) > 1.0,
      f"{s.get('totalEad')} vs raw mix {mixed_raw_ead:.2f}")

prov_by = s.get("provisionByCurrency") or {}
exp_prov = sum(v * rate(c, "INR") for c, v in prov_by.items())
check("provisionByCurrency covers exactly the book's currencies", set(prov_by) == set(raw_ead), sorted(prov_by))
check("totalReportedProvision = Σ provisionByCurrency × governed rate into INR",
      close(s.get("totalReportedProvision"), exp_prov, tol_for(exp_prov)),
      f"{s.get('totalReportedProvision')} vs {exp_prov:.2f}")
psc = s.get("provisionByStageCurrency") or {}
pbs = s.get("provisionByStage") or {}
check("provisionByStageCurrency, summed over stages, equals provisionByCurrency per currency",
      bool(psc) and all(close(sum(m.get(c, 0) for m in psc.values()), prov_by[c], 0.01 * cnt[c] + 0.01)
                        for c in prov_by), f"{psc} vs {prov_by}")
check("each provisionByStage value = Σ its per-currency amounts × governed rate (one unit, INR)",
      bool(pbs) and set(pbs) == set(psc) and all(
          close(pbs[stg], sum(v * rate(c, "INR") for c, v in psc[stg].items()), tol_for(pbs[stg] or 0))
          for stg in psc), f"{pbs} vs {psc}")

snap = s.get("fxSnapshot") or {}
check("fxSnapshot records the source, the governed snapshot version and as-of, and each rate used",
      "limit-service" in str(snap.get("source")) and snap.get("snapshotVersion") == fx.get("snapshotVersion")
      and snap.get("asOf") == fx.get("lastRefreshedAt")
      and all(close((snap.get("ratesUsed") or {}).get(c), rate(c, "INR"), 1e-9) for c in raw_ead),
      snap)
check("a converted book carries an empty warnings list", s.get("warnings") == [], s.get("warnings"))

st, s_usd = call("GET", "/portfolio/api/portfolio/summary?reportingCurrency=USD", actor=None)
s_usd = must(st, s_usd, "summary in USD")
exp_ead_usd = sum(v * rate(c, "USD") for c, v in raw_ead.items())
check("?reportingCurrency=USD restates the same book in USD at the governed cross-rates",
      s_usd.get("totalsCurrency") == "USD" and s_usd.get("basis") == "FX_CONVERTED"
      and close(s_usd.get("totalEad"), exp_ead_usd, tol_for(exp_ead_usd)),
      f"{s_usd.get('totalsCurrency')} {s_usd.get('basis')} {s_usd.get('totalEad')} vs {exp_ead_usd:.2f}")
check("  ...and the per-currency truth does not move with the reporting currency",
      bool(ead_by) and s_usd.get("eadByCurrency") == ead_by and s_usd.get("provisionByCurrency") == prov_by)

UNGOVERNED = next(c for c in ("CHF", "JPY", "CAD", "ZAR", "NOK", "SEK") if c not in RATES)
st, s_na = call("GET", f"/portfolio/api/portfolio/summary?reportingCurrency={UNGOVERNED}", actor=None)
s_na = must(st, s_na, f"summary in ungoverned {UNGOVERNED}")
check(f"a reporting currency with no governed rate ({UNGOVERNED}) is FX_UNAVAILABLE",
      s_na.get("basis") == "FX_UNAVAILABLE" and s_na.get("reportingCurrency") == UNGOVERNED, s_na.get("basis"))
check("  ...its single figures are null (not stated): never 0, never the raw mix",
      s_na.get("totalEad") is None and s_na.get("totalRwa") is None and s_na.get("totalReportedProvision") is None
      and all(v is None for v in (s_na.get("provisionByStage") or {}).values()),
      {k: s_na.get(k) for k in ("totalEad", "totalRwa", "totalReportedProvision", "provisionByStage")})
check("  ...a warning names the missing rate",
      any(UNGOVERNED in w for w in (s_na.get("warnings") or [])), s_na.get("warnings"))
check("  ...and the per-currency breakdown is still returned, unchanged",
      bool(ead_by) and s_na.get("eadByCurrency") == ead_by and s_na.get("rwaByCurrency") == rwa_by)
st, bad = call("GET", "/portfolio/api/portfolio/summary?reportingCurrency=RUPEES", actor=None)
check("a malformed reporting currency is refused (400), not silently replaced", st == 400, f"{st} {bad}")

# ------------------------------------------------------------------ 2. concentration
print("\n== 2. Concentration: one unit (the jurisdiction's currency) before any share is computed ==")


def concentration_checks(jurisdiction, jur_ccy):
    st, cv = call("GET", f"/portfolio/api/portfolio/concentration?jurisdiction={jurisdiction}", actor=None)
    cv = must(st, cv, f"concentration {jurisdiction}")
    check(f"{jurisdiction}: stated in {jur_ccy}, the currency its capital_base is in, basis FX_CONVERTED",
          cv.get("currency") == jur_ccy and cv.get("basis") == "FX_CONVERTED"
          and cv.get("currencySource") in ("PACK", "JURISDICTION_DEFAULT"),
          {k: cv.get(k) for k in ("currency", "currencySource", "basis")})
    exp_total = sum(float(e.get("ead") or 0) * rate(ccy(e), jur_ccy) for e in ex)
    check(f"{jurisdiction}: totalExposure = Σ EAD × governed rate into {jur_ccy} (scope unchanged: every exposure)",
          close(cv.get("totalExposure"), exp_total, tol_for(exp_total)) and cv.get("coveredExposureCount") == len(ex)
          and cv.get("excludedExposureCount") == 0,
          f"{cv.get('totalExposure')} vs {exp_total:.2f}; covered {cv.get('coveredExposureCount')}")
    check(f"{jurisdiction}: exposureByCurrency is the raw unconverted EAD per currency",
          set(cv.get("exposureByCurrency") or {}) == set(raw_ead)
          and all(close(cv["exposureByCurrency"][c], raw_ead[c], 0.01 * cnt[c] + 0.01) for c in raw_ead),
          cv.get("exposureByCurrency"))
    by_name = {}
    for e in ex:
        k = e.get("counterpartyName") or "UNKNOWN"
        by_name[k] = by_name.get(k, 0.0) + float(e.get("ead") or 0) * rate(ccy(e), jur_ccy)
    lines = cv.get("singleName") or []
    check(f"{jurisdiction}: every single-name line equals that name's converted EAD",
          len(lines) == len(by_name) and all(close(l["exposure"], by_name.get(l["key"]), tol_for(l["exposure"]))
                                             for l in lines),
          [(l["key"], l["exposure"], by_name.get(l["key"])) for l in lines[:5]])
    for dim, field in (("singleName", "counterpartyName"), ("sector", "sector"), ("segment", "segment")):
        ls = cv.get(dim) or []
        expected = {}
        for e in ex:
            k = e.get(field) or "UNKNOWN"
            expected[k] = expected.get(k, 0.0) + float(e.get("ead") or 0) * rate(ccy(e), jur_ccy)
        share_sum = sum(l["share"] for l in ls)
        check(f"{jurisdiction}: {dim} shares are converted amount / converted total, and sum to 1",
              bool(ls) and abs(share_sum - 1.0) <= 0.00005 * len(ls) + 1e-6
              and all(abs(l["share"] - expected.get(l["key"], -1) / exp_total) <= 1e-4 for l in ls),
              f"sum {share_sum} over {len(ls)}; " + str([(l["key"], l["share"], round(expected.get(l["key"], -1) / exp_total, 4))
                                                         for l in ls[:4]]))
        check(f"{jurisdiction}: {dim} utilisation = converted exposure / limit, in one unit",
              bool(ls) and all(close(l["exposure"], expected.get(l["key"]), tol_for(l["exposure"]))
                               and (l["limitAmount"] <= 0 or abs(l["utilisation"] - l["exposure"] / l["limitAmount"]) <= 1e-4)
                               for l in ls))
    breaches = cv.get("breaches") or []
    if jur_ccy != "INR":
        check(f"{jurisdiction}: the view is in {jur_ccy} and no breach string carries ₹ on a {jur_ccy} figure",
              cv.get("currency") == jur_ccy and all("₹" not in b for b in breaches), breaches[:3])
        check(f"{jurisdiction}: every breach states its money with the ISO code {jur_ccy}",
              cv.get("currency") == jur_ccy and all(f"{jur_ccy} " in b for b in breaches), breaches[:3])
    else:
        check(f"{jurisdiction}: the view is in INR and breach money is in rupees (₹), never another code",
              cv.get("currency") == "INR" and all("AED " not in b and "USD " not in b for b in breaches), breaches[:3])
    return cv


cv_in = concentration_checks("IN-RBI", "INR")
cv_ae = concentration_checks("AE-CBUAE", "AED")
usd_names = {e.get("counterpartyName") for e in ex if ccy(e) == "USD"}
usd_line = next((l for l in cv_in.get("singleName") or [] if l["key"] in usd_names), None)
usd_exp = None if usd_line is None else sum(
    float(e.get("ead") or 0) * rate(ccy(e), "INR") for e in ex if e.get("counterpartyName") == usd_line["key"])
check("a USD name's IN-RBI line is its EAD × USD→INR rate (it used to count USD as rupees)",
      usd_line is not None and close(usd_line["exposure"], usd_exp, tol_for(usd_exp)), f"{usd_line} vs {usd_exp}")

# ------------------------------------------------------------------ 3. stress
print("\n== 3. Stress: per currency first, the book figures converted ==")
st, sr = call("GET", "/portfolio/api/portfolio/stress", actor=None)
sr = must(st, sr, "stress")
check("stress names its basis FX_CONVERTED and totals currency INR",
      sr.get("basis") == "FX_CONVERTED" and sr.get("totalsCurrency") == "INR", {k: sr.get(k) for k in ("basis", "totalsCurrency")})
obc = sr.get("outcomesByCurrency") or {}
base_by = {}
for e in ex:
    c = ccy(e)
    base_by[c] = base_by.get(c, 0.0) + float(e["pd"]) * float(e["lgd"]) * float(e.get("ead") or 0)
check("outcomesByCurrency BASELINE ECL = Σ pd·lgd·ead of that currency's exposures",
      set(obc) == set(base_by) and all(
          close(next(o for o in obc[c] if o["scenario"] == "BASELINE")["baselineEcl"], base_by[c], 0.01 * cnt[c] + 0.01)
          for c in base_by), {c: (obc.get(c) or [{}])[0].get("baselineEcl") for c in base_by})
book_base = next((o for o in sr.get("outcomes") or [] if o["scenario"] == "BASELINE"), {})
exp_base = sum(v * rate(c, "INR") for c, v in base_by.items())
check("the book BASELINE ECL = Σ per-currency baseline × governed rate into INR",
      close(book_base.get("baselineEcl"), exp_base, tol_for(exp_base)), f"{book_base.get('baselineEcl')} vs {exp_base:.2f}")
sev_book = next((o for o in sr.get("outcomes") or [] if o["scenario"] == "SEVERE"), {})
exp_sev = sum(next(o for o in obc[c] if o["scenario"] == "SEVERE")["stressedEcl"] * rate(c, "INR") for c in obc)
check("the book SEVERE stressed ECL = Σ per-currency stressed ECL × governed rate",
      close(sev_book.get("stressedEcl"), exp_sev, tol_for(exp_sev)), f"{sev_book.get('stressedEcl')} vs {exp_sev:.2f}")
st, sr_na = call("GET", f"/portfolio/api/portfolio/stress?reportingCurrency={UNGOVERNED}", actor=None)
sr_na = must(st, sr_na, "stress ungoverned")
check(f"stress in {UNGOVERNED} (no governed rate) states no book figure and warns",
      sr_na.get("basis") == "FX_UNAVAILABLE" and all(o.get("baselineEcl") is None for o in sr_na.get("outcomes") or [])
      and any(UNGOVERNED in w for w in sr_na.get("warnings") or []) and sr_na.get("outcomesByCurrency") == obc,
      sr_na.get("warnings"))

# ------------------------------------------------------------------ 5. MIS composition
print("\n== 5. MIS composition: per-currency buckets, one stated figure per bucket ==")


def buckets_raw(field):
    """bucket -> currency -> raw EAD from the exposure list (the server's nullSafe key: 'UNKNOWN')."""
    out = {}
    for e in ex:
        k = e.get(field) if e.get(field) is not None else "UNKNOWN"
        out.setdefault(k, {})
        out[k][ccy(e)] = out[k].get(ccy(e), 0.0) + float(e.get("ead") or 0)
    return out


def nested_close(server, expected, n_tol=0.05):
    if set(server or {}) != set(expected):
        return False
    return all(set(server[k]) == set(expected[k]) and all(close(server[k][c], expected[k][c], n_tol + 0.01 * cnt.get(c, 1))
                                                          for c in expected[k]) for k in expected)


def stated(by_ccy, into):
    return sum(v * rate(c, into) for c, v in by_ccy.items())


st, comp = call("GET", "/portfolio/api/mis/composition", actor=None)
comp = must(st, comp, "MIS composition")
check("composition names its basis FX_CONVERTED, reporting currency INR, totals currency INR",
      comp.get("basis") == "FX_CONVERTED" and comp.get("reportingCurrency") == "INR" and comp.get("totalsCurrency") == "INR",
      {k: comp.get(k) for k in ("basis", "reportingCurrency", "totalsCurrency")})
check("composition eadByCurrency equals the exposure list's raw EAD per currency",
      set(comp.get("eadByCurrency") or {}) == set(raw_ead)
      and all(close(comp["eadByCurrency"][c], raw_ead[c], 0.01 * cnt[c] + 0.01) for c in raw_ead), comp.get("eadByCurrency"))
check("composition totalEad = Σ EAD × governed rate into INR (it used to be the raw mix)",
      close(comp.get("totalEad"), exp_ead, tol_for(exp_ead)) and abs(comp["totalEad"] - mixed_raw_ead) > 1.0,
      f"{comp.get('totalEad')} vs {exp_ead:.2f} (raw mix {mixed_raw_ead:.2f})")
for dim, field in (("bySegment", "segment"), ("byGrade", "finalGrade"), ("byJurisdiction", "jurisdiction"),
                   ("byStatus", "status")):
    want = buckets_raw(field)
    check(f"composition {dim}Currency is the raw per-bucket, per-currency EAD of the exposure list",
          nested_close(comp.get(dim + "Currency"), want), f"{comp.get(dim + 'Currency')} vs {want}")
    legacy = comp.get(dim) or {}
    check(f"composition {dim} (legacy name) = each bucket's per-currency EAD × governed rate into INR",
          set(legacy) == set(want) and all(close(legacy[k], stated(want[k], "INR"), tol_for(legacy[k] or 0)) for k in want),
          {k: (legacy.get(k), round(stated(want[k], "INR"), 2)) for k in list(want)[:4]})
st, comp_na = call("GET", f"/portfolio/api/mis/composition?reportingCurrency={UNGOVERNED}", actor=None)
comp_na = must(st, comp_na, "composition ungoverned")
check(f"composition in {UNGOVERNED} (no governed rate): FX_UNAVAILABLE, null totals and buckets, a warning, the "
      "per-currency truth unchanged",
      comp_na.get("basis") == "FX_UNAVAILABLE" and comp_na.get("totalEad") is None
      and all(v is None for v in (comp_na.get("byGrade") or {}).values()) and bool(comp_na.get("byGrade"))
      and any(UNGOVERNED in w for w in comp_na.get("warnings") or [])
      and comp_na.get("byGradeCurrency") == comp.get("byGradeCurrency"),
      {k: comp_na.get(k) for k in ("basis", "totalEad", "warnings")})

# ------------------------------------------------------------------ 6. Portfolio-360
print("\n== 6. Portfolio-360: the same rule ==")
st, p360 = call("GET", "/portfolio/api/mis/portfolio360", actor=None)
p360 = must(st, p360, "Portfolio-360")
check("Portfolio-360 is FX_CONVERTED into INR; totalEad / totalRwa = Σ × governed rate",
      p360.get("basis") == "FX_CONVERTED" and p360.get("totalsCurrency") == "INR"
      and close(p360.get("totalEad"), exp_ead, tol_for(exp_ead)) and close(p360.get("totalRwa"), exp_rwa, tol_for(exp_rwa)),
      {k: p360.get(k) for k in ("basis", "totalsCurrency", "totalEad", "totalRwa")})
want_j = buckets_raw("jurisdiction")
check("Portfolio-360 byJurisdictionCurrency is raw; byJurisdiction is the converted figure per jurisdiction",
      nested_close(p360.get("byJurisdictionCurrency"), want_j)
      and all(close((p360.get("byJurisdiction") or {}).get(k), stated(want_j[k], "INR"), tol_for(stated(want_j[k], "INR")))
              for k in want_j), {k: (p360.get("byJurisdiction") or {}).get(k) for k in want_j})
check("  ...IN-RBI's figure carries its USD deals at the USD→INR rate, not as rupees",
      "USD" in want_j.get("IN-RBI", {}) and close((p360.get("byJurisdiction") or {}).get("IN-RBI"),
                                                  stated(want_j["IN-RBI"], "INR"), tol_for(stated(want_j["IN-RBI"], "INR")))
      and abs((p360.get("byJurisdiction") or {}).get("IN-RBI", 0) - sum(want_j["IN-RBI"].values())) > 1.0,
      want_j.get("IN-RBI"))

# ------------------------------------------------------------------ 7. ECL by stage x jurisdiction
print("\n== 7. MIS ECL by stage × jurisdiction: per-currency cells, converted legacy cells ==")
st, ebs = call("GET", "/portfolio/api/mis/ecl-by-stage", actor=None)
ebs = must(st, ebs, "ECL by stage")
cells = ebs.get("byJurisdictionStageCurrency") or {}
legacy = ebs.get("byJurisdictionStage") or {}
check("ecl-by-stage names FX_CONVERTED into INR and keeps jurisdiction → stage → currency → provision",
      ebs.get("basis") == "FX_CONVERTED" and ebs.get("totalsCurrency") == "INR" and bool(cells),
      {k: ebs.get(k) for k in ("basis", "totalsCurrency")})
check("  ...each jurisdiction's currencies are exactly the currencies its exposures are in",
      all(set().union(*[set(m) for m in cells.get(j, {}).values()]) == set(want_j[j]) for j in want_j if j in cells)
      and set(cells) == set(want_j), {j: sorted(set().union(*[set(m) for m in cells[j].values()])) for j in cells})
check("  ...every legacy cell = Σ its per-currency provisions × governed rate into INR",
      set(legacy) == set(cells) and all(
          set(legacy[j]) == set(cells[j]) and all(close(legacy[j][stg], stated(cells[j][stg], "INR"),
                                                        tol_for(legacy[j][stg] or 0)) for stg in cells[j])
          for j in cells), legacy)

# ------------------------------------------------------------------ 8. multi-dimensional concentration
print("\n== 8. Multi-dimensional concentration: one unit per view, before any share ==")


def multi_checks(jurisdiction, jur_ccy, glob):
    q = f"jurisdiction={jurisdiction}" + ("&global=true" if glob else "")
    st, mv = call("GET", f"/portfolio/api/portfolio/concentration/multi?{q}", actor=None)
    mv = must(st, mv, f"multi {q}")
    scope = ex if glob else [e for e in ex if e.get("jurisdiction") == jurisdiction]
    scope_ccys = {ccy(e) for e in scope}
    want_basis = "SINGLE_CURRENCY" if scope_ccys == {jur_ccy} else "FX_CONVERTED"
    label = f"multi {jurisdiction}{' global' if glob else ''}"
    total = sum(float(e.get("ead") or 0) * rate(ccy(e), jur_ccy) for e in scope)
    check(f"{label}: stated in {jur_ccy} ({want_basis}); totalExposure = Σ EAD × governed rate over its scope",
          mv.get("currency") == jur_ccy and mv.get("basis") == want_basis
          and close(mv.get("totalExposure"), total, tol_for(total)) and mv.get("excludedExposureCount") == 0,
          {k: mv.get(k) for k in ("currency", "basis", "totalExposure", "excludedExposureCount")} | {"expected": round(total, 2)})
    dims = {d["dimension"]: d for d in mv.get("dimensions") or []}
    cur = dims.get("CURRENCY", {})
    want_cur = {}
    for e in scope:
        k = e.get("currency") if (e.get("currency") or "").strip() else "UNKNOWN"   # the server's safe() key
        want_cur[k] = want_cur.get(k, 0.0) + float(e.get("ead") or 0) * rate(ccy(e), jur_ccy)
    check(f"{label}: the CURRENCY dimension's lines are each currency's EAD converted into {jur_ccy}",
          {l["key"] for l in cur.get("lines") or []} == set(want_cur)
          and all(close(l["exposure"], want_cur[l["key"]], tol_for(l["exposure"])) for l in cur.get("lines") or []),
          [(l["key"], l["exposure"], round(want_cur.get(l["key"], -1), 2)) for l in cur.get("lines") or []])
    bad = [d["dimension"] for d in dims.values()
           if d.get("lines") and abs(sum(l["share"] for l in d["lines"]) - 1.0) > 1e-5 * len(d["lines"]) + 1e-6]
    cur_share_bad = [(l["key"], l["share"], round(want_cur.get(l["key"], 0) / total, 6))
                     for l in cur.get("lines") or [] if total <= 0 or abs(l["share"] - want_cur.get(l["key"], 0) / total) > 1e-5]
    check(f"{label}: every dimension's shares sum to 1, and each CURRENCY share is its converted amount / the "
          "converted total",
          mv.get("currency") == jur_ccy and not bad and bool(dims) and bool(cur.get("lines")) and not cur_share_bad,
          f"{bad} {cur_share_bad[:3]}")
    if jur_ccy != "INR":
        check(f"{label}: the view is in {jur_ccy} and no breach string carries ₹ on a {jur_ccy} figure",
              mv.get("currency") == jur_ccy and all("₹" not in b for b in mv.get("breaches") or []),
              (mv.get("breaches") or [])[:3])
    money_breaches = [b for b in mv.get("breaches") or [] if " exceeds limit " in b]
    check(f"{label}: every limit breach states its money in {jur_ccy}",
          all((("₹" in b) if jur_ccy == "INR" else (f"{jur_ccy} " in b)) for b in money_breaches), money_breaches[:3])
    return mv, scope


multi_checks("IN-RBI", "INR", False)
mv_ae, ae_scope = multi_checks("AE-CBUAE", "AED", False)
multi_checks("IN-RBI", "INR", True)
multi_checks("AE-CBUAE", "AED", True)

st, cs = call("POST", "/portfolio/api/portfolio/concentration/stress?jurisdiction=IN-RBI",
              {"shockedSector": "MANUFACTURING", "pdMultiplier": 2.0}, actor="cro")
cs = must(st, cs, "concentration stress IN-RBI")
in_scope = [e for e in ex if e.get("jurisdiction") == "IN-RBI"]
base_el = sum(float(e.get("ead") or 0) * rate(ccy(e), "INR") * float(e["pd"]) * float(e["lgd"]) for e in in_scope)
check("concentration stress (IN-RBI): stated in INR, base expected loss = Σ EAD × rate × PD × LGD over its scope",
      cs.get("currency") == "INR" and close(cs.get("baseExpectedLoss"), base_el, tol_for(base_el) + 1.0)
      and close(cs.get("totalExposure"), sum(float(e.get("ead") or 0) * rate(ccy(e), "INR") for e in in_scope),
                tol_for(base_el) + 1.0),
      {k: cs.get(k) for k in ("currency", "basis", "baseExpectedLoss", "totalExposure")} | {"expected": round(base_el, 2)})

# ------------------------------------------------------------------ 9. Customer-360
print("\n== 9. Customer-360 names the exposure's own currency beside its amounts ==")
aed = next((e for e in ex if ccy(e) == "AED"), None)
st, c360 = call("GET", f"/portfolio/api/mis/customer360/{aed['applicationReference']}", actor=None) if aed else (0, None)
c360 = must(st, c360, "Customer-360 of an AED exposure")
check("an AED borrower's limitsAndUtilisation states currency AED beside its EAD",
      (c360.get("limitsAndUtilisation") or {}).get("currency") == "AED"
      and close((c360.get("limitsAndUtilisation") or {}).get("ead"), aed.get("ead"), 0.01),
      c360.get("limitsAndUtilisation"))


# ------------------------------------------------------------------ 10. peer EAD benchmark
print("\n== 10. Peer benchmark: the EAD percentiles are taken over one currency ==")


def peer_cohort(subject_ref, segment, sector):
    """PeerCohortService's cohort: ACTIVE peers, segment+sector, broadened to segment, then the whole book."""
    pool = [e for e in ex if (e.get("status") or "ACTIVE").upper() == "ACTIVE"
            and e.get("applicationReference") != subject_ref]
    c = [e for e in pool if (e.get("segment") or "").lower() == (segment or "").lower()
         and (not sector or (e.get("sector") or "").lower() == sector.lower())]
    if len(c) < 5:
        c = [e for e in pool if (e.get("segment") or "").lower() == (segment or "").lower()]
    if len(c) < 5:
        c = pool
    return c


def nearest_rank(vals, q):
    if not vals:
        return 0.0
    i = int(q * (len(vals) - 1) + 0.5)
    return vals[max(0, min(len(vals) - 1, i))]


st, pb = call("GET", f"/portfolio/api/peers/{aed['applicationReference']}", actor="portfolio.manager")
pb = must(st, pb, "peer benchmark of a booked AED exposure")
cohort = peer_cohort(aed["applicationReference"], aed.get("segment"), aed.get("sector"))
conv = sorted(float(e.get("ead") or 0) * rate(ccy(e), "AED") for e in cohort)
em = next((m for m in pb.get("metrics") or [] if m.get("metric") == "ead"), {})
check("a booked AED subject's peer EAD is stated in AED (its own currency), the metric labelled so",
      pb.get("eadCurrency") == "AED" and em.get("label") == "EAD (AED)" and pb.get("cohortSize") == len(cohort),
      {k: pb.get(k) for k in ("eadCurrency", "eadBasis", "cohortSize")} | {"label": em.get("label"), "expected": len(cohort)})
check("  ...the peers' EAD median and mean are their EADs converted into AED at the governed rates",
      em.get("count") == len(conv) and close(em.get("p50"), nearest_rank(conv, 0.5), tol_for(nearest_rank(conv, 0.5)))
      and close(em.get("mean"), sum(conv) / len(conv) if conv else 0.0, tol_for(sum(conv) / max(1, len(conv)))),
      f"{em} vs p50 {nearest_rank(conv, 0.5):.2f} mean {sum(conv) / max(1, len(conv)):.2f}")
subj_pct = round(sum(1 for v in conv if v <= float(aed.get("ead") or 0)) / len(conv) * 100.0, 4) if conv else None
check("  ...and the subject's AED EAD is positioned among those AED amounts",
      em.get("subjectPercentile") is not None and abs(em["subjectPercentile"] - subj_pct) <= 1e-3,
      f"{em.get('subjectPercentile')} vs {subj_pct}")
seg = aed.get("segment")
st, pa = call("GET", f"/portfolio/api/peers?segment={seg}&ead=25000000", actor="portfolio.manager")
pa = must(st, pa, "ad-hoc peer benchmark without a currency")
eam = next((m for m in pa.get("metrics") or [] if m.get("metric") == "ead"), {})
check("an ad-hoc subject whose EAD names no currency is NOT positioned on EAD, and a warning says so",
      pa.get("eadCurrency") == "INR" and eam.get("subjectPercentile") is None and eam.get("subjectValue") == 25000000
      and any("states no currency" in w for w in pa.get("warnings") or []),
      {"eadCurrency": pa.get("eadCurrency"), "ead": eam, "warnings": pa.get("warnings")})
st, pc = call("GET", f"/portfolio/api/peers?segment={seg}&ead=25000000&currency=AED", actor="portfolio.manager")
pc = must(st, pc, "ad-hoc peer benchmark in AED")
ecm = next((m for m in pc.get("metrics") or [] if m.get("metric") == "ead"), {})
check("  ...with currency=AED it is positioned among the peers' EAD converted into AED",
      pc.get("eadCurrency") == "AED" and ecm.get("subjectPercentile") is not None, {"eadCurrency": pc.get("eadCurrency"), "ead": ecm})


# ------------------------------------------------------------------ 4. deterministic
print("\n== 4. The book reads are deterministic ==")
st, s2 = call("GET", "/portfolio/api/portfolio/summary", actor=None)
s2 = must(st, s2, "summary again")
check("the summary, fxSnapshot included, read twice is byte-identical (e2e_escrow compares it whole)",
      bool(s2.get("fxSnapshot")) and json.dumps(s2, sort_keys=True) == json.dumps(s, sort_keys=True))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
