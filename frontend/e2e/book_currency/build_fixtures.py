#!/usr/bin/env python3
"""
Build book-currency response fixtures in the NEW portfolio-service shape (branch head 5b18ccf), from the
live regression book on the gateway (read-only GETs) and the DTO rules in BookMoney / BookConversion:

  mixed/    the real INR / AED / USD book, FX_CONVERTED into INR at the governed limit-service rates
  unavail/  the same book with NO governed USD rate: totals FX_UNAVAILABLE (null), limit views exclude USD
  aed/      an all-AED sub-book (the AE-CBUAE exposures only): SINGLE_CURRENCY in AED
  legacy/   the live (pre-rule) responses exactly as the running service returns them — no basis at all

Each set is a JSON map {path-with-query: response}, written to $BOOK_FIXTURES (default
<tmp>/helix-book-fixtures). Read-only against the gateway (GETs only; X-Actor demo.user for the transition
matrix). When the running portfolio-service already serves the new shape, the legacy set is SYNTHESISED from
the same book the way the old service answered (raw cross-currency sums, no currency fields), so the legacy
path stays covered after the backend merge.
"""
import json
import math
import os
import sys
import urllib.request

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
import tempfile
OUT = os.environ.get("BOOK_FIXTURES") or os.path.join(tempfile.gettempdir(), "helix-book-fixtures")
os.makedirs(OUT, exist_ok=True)
ACTOR = "demo.user"


def get(path):
    req = urllib.request.Request(GW + path, headers={"X-Actor": ACTOR})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def r2(v):
    return None if v is None else round(v * 100.0) / 100.0


exposures = get("/portfolio/api/portfolio/exposures")
fx_table = get("/limits/api/limits/eod/fx")
RATES = dict(fx_table["rates"])           # 1 unit of CCY = RATES[CCY] units of the base (INR)
FX_ASOF = fx_table.get("lastRefreshedAt")
FX_VER = fx_table.get("snapshotVersion")

live = {
    "summary": get("/portfolio/api/portfolio/summary"),
    "stress": get("/portfolio/api/portfolio/stress"),
    "conc_IN": get("/portfolio/api/portfolio/concentration?jurisdiction=IN-RBI"),
    "conc_AE": get("/portfolio/api/portfolio/concentration?jurisdiction=AE-CBUAE"),
    "multi_IN": get("/portfolio/api/portfolio/concentration/multi?jurisdiction=IN-RBI"),
    "multi_AE": get("/portfolio/api/portfolio/concentration/multi?jurisdiction=AE-CBUAE"),
    "dashboard": get("/portfolio/api/mis/dashboard"),
    "composition": get("/portfolio/api/mis/composition"),
    "p360": get("/portfolio/api/mis/portfolio360"),
    "ecl": get("/portfolio/api/mis/ecl-by-stage"),
    "rt": get("/portfolio/api/rating-transitions"),
}
AED_REF = next(e["applicationReference"] for e in exposures if e.get("currency") == "AED")
INR_REF = next(e["applicationReference"] for e in exposures if e.get("currency") == "INR")
live["c360_AED"] = get(f"/portfolio/api/mis/customer360/{AED_REF}")
live["peers_AED"] = get(f"/portfolio/api/peers/{AED_REF}")
live["peers_INR"] = get(f"/portfolio/api/peers/{INR_REF}")


def ccy_of(e):
    c = (e.get("currency") or "").strip().upper()
    return c or "UNSTATED"


def rate(frm, to, rates):
    if frm == to:
        return 1.0
    a, b = rates.get(frm), rates.get(to)
    if a is None or b is None or b == 0:
        return None
    return a / b


class Basis:
    """BookMoney.basis: SINGLE_CURRENCY / FX_CONVERTED / FX_UNAVAILABLE over a set of currencies."""

    def __init__(self, currencies, reporting, rates):
        self.reporting = reporting
        self.used, self.missing = {}, []
        if not currencies:
            self.basis, self.totals = "SINGLE_CURRENCY", reporting
        elif len(currencies) == 1 and "UNSTATED" not in currencies:
            self.basis, self.totals = "SINGLE_CURRENCY", next(iter(currencies))
        else:
            for c in sorted(currencies):
                rr = None if c == "UNSTATED" else rate(c, reporting, rates)
                (self.missing.append(c) if rr is None else self.used.__setitem__(c, rr))
            self.basis = "FX_UNAVAILABLE" if self.missing else "FX_CONVERTED"
            self.totals = reporting

    def total(self, by_ccy):
        if self.basis == "FX_UNAVAILABLE":
            return None
        s = 0.0
        for c, v in by_ccy.items():
            s += (v or 0) * (1.0 if self.basis == "SINGLE_CURRENCY" else self.used[c])
        return r2(s)

    def evidence(self):
        if self.basis == "SINGLE_CURRENCY":
            return None
        return {"source": "limit-service /api/limits/eod/fx", "available": True, "base": "INR", "asOf": FX_ASOF,
                "snapshotVersion": FX_VER, "into": self.reporting, "ratesUsed": self.used, "missingRates": self.missing}

    def warnings(self, counts, what):
        out = []
        for c in self.missing:
            n = counts.get(c, 0)
            held = f"{n} exposure{'' if n == 1 else 's'}"
            out.append(f"limit-service's governed FX table has no rate converting {c} into {self.reporting} ({held}), "
                       f"so {what} is not stated in {self.reporting}. It is not added at an assumed rate. "
                       f"The {c} amounts are in the per-currency breakdown.")
        return out


def by_ccy(rows, f):
    out = {}
    for e in rows:
        out[ccy_of(e)] = out.get(ccy_of(e), 0.0) + f(e)
    return {k: r2(v) for k, v in sorted(out.items())}


def buckets(rows, keyf, valf):
    out = {}
    for e in rows:
        k = keyf(e) or "UNKNOWN"
        d = out.setdefault(k, {})
        d[ccy_of(e)] = d.get(ccy_of(e), 0.0) + valf(e)
    return {k: {c: r2(v) for c, v in sorted(d.items())} for k, d in sorted(out.items())}


def stated(b, bk):
    return {k: b.total(v) for k, v in bk.items()}


def counts(rows):
    out = {}
    for e in rows:
        out[ccy_of(e)] = out.get(ccy_of(e), 0) + 1
    return dict(sorted(out.items()))


# ---- per-exposure provision: the live summary's stage provision spread over the stage's EAD (fixture only)
stage_ead = {}
for e in exposures:
    stage_ead[e.get("stage")] = stage_ead.get(e.get("stage"), 0.0) + e["ead"]
PROV = {}
for e in exposures:
    st = e.get("stage")
    tot = live["summary"]["provisionByStage"].get(st, 0.0)
    PROV[e["applicationReference"]] = tot * (e["ead"] / stage_ead[st]) if stage_ead.get(st) else 0.0


def prov(e):
    return PROV.get(e["applicationReference"], 0.0)


def summary(rows, reporting, rates):
    cnt = counts(rows)
    b = Basis(set(cnt), reporting, rates)
    by_stage, prov_stage_ccy = {}, {}
    for e in rows:
        by_stage[e["stage"]] = by_stage.get(e["stage"], 0) + 1
        d = prov_stage_ccy.setdefault(e["stage"], {})
        d[ccy_of(e)] = d.get(ccy_of(e), 0.0) + prov(e)
    prov_stage_ccy = {k: {c: r2(v) for c, v in sorted(d.items())} for k, d in sorted(prov_stage_ccy.items())}
    return {
        "exposureCount": len(rows), "totalEad": b.total(by_ccy(rows, lambda e: e["ead"])),
        "totalRwa": b.total(by_ccy(rows, lambda e: e["rwa"])), "totalReportedProvision": b.total(by_ccy(rows, prov)),
        "byStage": dict(sorted(by_stage.items())), "provisionByStage": {k: b.total(v) for k, v in prov_stage_ccy.items()},
        "openSignals": live["summary"]["openSignals"], "reportingCurrency": reporting, "totalsCurrency": b.totals,
        "basis": b.basis, "exposureCountByCurrency": cnt, "eadByCurrency": by_ccy(rows, lambda e: e["ead"]),
        "rwaByCurrency": by_ccy(rows, lambda e: e["rwa"]), "provisionByCurrency": by_ccy(rows, prov),
        "provisionByStageCurrency": prov_stage_ccy, "fxSnapshot": b.evidence(), "warnings": b.warnings(cnt, "the book total"),
    }


def stress(rows, reporting, rates):
    cnt = counts(rows)
    b = Basis(set(cnt), reporting, rates)
    scen = [("BASELINE", 1.0, 0.0), ("ADVERSE", 1.8, 0.05), ("SEVERE", 3.0, 0.12)]
    base = by_ccy(rows, lambda e: e["pd"] * e["lgd"] * e["ead"])
    outs, byc = [], {}
    for name, m, add in scen:
        se = by_ccy(rows, lambda e: min(1.0, e["pd"] * m) * min(1.0, e["lgd"] + add) * e["ead"])
        sr = by_ccy(rows, lambda e: e["rwa"] * min(2.5, math.sqrt(m)))
        inc = {c: se[c] - base[c] for c in se}
        for c in cnt:
            byc.setdefault(c, []).append({"scenario": name, "baselineEcl": r2(base[c]), "stressedEcl": r2(se[c]),
                                          "eclIncrease": r2(inc[c]), "stressedRwa": r2(sr[c])})
        outs.append({"scenario": name, "baselineEcl": b.total(base), "stressedEcl": b.total(se),
                     "eclIncrease": b.total(inc), "stressedRwa": b.total(sr)})
    return {"outcomes": outs, "reportingCurrency": reporting, "totalsCurrency": b.totals, "basis": b.basis,
            "outcomesByCurrency": byc, "fxSnapshot": b.evidence(), "warnings": b.warnings(cnt, "the stress outcomes")}


def composition(rows, reporting, rates):
    cnt = counts(rows)
    b = Basis(set(cnt), reporting, rates)
    seg = buckets(rows, lambda e: e.get("segment"), lambda e: e["ead"])
    grd = buckets(rows, lambda e: e.get("finalGrade"), lambda e: e["ead"])
    jur = buckets(rows, lambda e: e.get("jurisdiction"), lambda e: e["ead"])
    sts = buckets(rows, lambda e: e.get("status"), lambda e: e["ead"])
    return {
        "exposureCount": len(rows), "totalEad": b.total(by_ccy(rows, lambda e: e["ead"])),
        "bySegment": stated(b, seg), "byGrade": stated(b, grd), "byJurisdiction": stated(b, jur), "byStatus": stated(b, sts),
        "reportingCurrency": reporting, "totalsCurrency": b.totals, "basis": b.basis, "exposureCountByCurrency": cnt,
        "eadByCurrency": by_ccy(rows, lambda e: e["ead"]), "bySegmentCurrency": seg, "byGradeCurrency": grd,
        "byJurisdictionCurrency": jur, "byStatusCurrency": sts, "fxSnapshot": b.evidence(),
        "warnings": b.warnings(cnt, "the book composition"),
    }


def p360(rows, reporting, rates):
    cnt = counts(rows)
    b = Basis(set(cnt), reporting, rates)
    grd = buckets(rows, lambda e: e.get("finalGrade"), lambda e: e["ead"])
    seg = buckets(rows, lambda e: e.get("segment"), lambda e: e["ead"])
    jur = buckets(rows, lambda e: e.get("jurisdiction"), lambda e: e["ead"])
    vin = buckets(rows, lambda e: (e.get("createdAt") or "")[:4] or None, lambda e: e["ead"])
    st = {}
    for e in rows:
        st[e.get("status") or "UNKNOWN"] = st.get(e.get("status") or "UNKNOWN", 0) + 1
    return {
        "exposureCount": len(rows), "totalEad": b.total(by_ccy(rows, lambda e: e["ead"])),
        "totalRwa": b.total(by_ccy(rows, lambda e: e["rwa"])), "openSignals": live["p360"].get("openSignals", 0),
        "byInternalRating": stated(b, grd), "bySegment": stated(b, seg), "byJurisdiction": stated(b, jur),
        "byStatus": st, "byVintageYear": stated(b, vin), "reportingCurrency": reporting, "totalsCurrency": b.totals,
        "basis": b.basis, "exposureCountByCurrency": cnt, "eadByCurrency": by_ccy(rows, lambda e: e["ead"]),
        "rwaByCurrency": by_ccy(rows, lambda e: e["rwa"]), "byInternalRatingCurrency": grd, "bySegmentCurrency": seg,
        "byJurisdictionCurrency": jur, "byVintageYearCurrency": vin, "fxSnapshot": b.evidence(),
        "warnings": b.warnings(cnt, "the Portfolio-360 totals"),
    }


def ecl(rows, reporting, rates):
    cnt = counts(rows)
    b = Basis(set(cnt), reporting, rates)
    raw = {}
    for e in rows:
        d = raw.setdefault(e.get("jurisdiction") or "UNKNOWN", {}).setdefault(e["stage"], {})
        d[ccy_of(e)] = d.get(ccy_of(e), 0.0) + prov(e)
    rawr = {j: {s: {c: r2(v) for c, v in sorted(d.items())} for s, d in sorted(ss.items())} for j, ss in sorted(raw.items())}
    return {"byJurisdictionStage": {j: {s: b.total(d) for s, d in ss.items()} for j, ss in rawr.items()},
            "reportingCurrency": reporting, "totalsCurrency": b.totals, "basis": b.basis,
            "byJurisdictionStageCurrency": rawr, "fxSnapshot": b.evidence(),
            "warnings": b.warnings(cnt, "the provision by stage")}


class Conv:
    """BookConversion: every EAD into one currency; an exposure with no rate is excluded and listed."""

    def __init__(self, rows, into, rates):
        self.into, self.covered, self.rate_of, self.used, self.missing, self.excluded = into, [], {}, {}, set(), []
        self.raw, self.cnt, self.fx_read, self.all_native = by_ccy(rows, lambda e: e["ead"]), counts(rows), False, True
        for e in rows:
            c = ccy_of(e)
            if c == "UNSTATED":
                rr = None
            elif c == into:
                rr = 1.0
            else:
                self.fx_read = True
                rr = rate(c, into, rates)
            if rr is None:
                self.missing.add(c)
                self.excluded.append(f"{e['applicationReference']} ({e['counterpartyName']}, {c} {r2(e['ead'])})")
                continue
            if c != into:
                self.all_native = False
                self.used[c] = rr
            self.covered.append(e)
            self.rate_of[id(e)] = rr

    def ead(self, e):
        return e["ead"] * self.rate_of[id(e)]

    def basis(self):
        return "FX_UNAVAILABLE" if self.missing else ("SINGLE_CURRENCY" if self.all_native else "FX_CONVERTED")

    def evidence(self):
        if not self.fx_read:
            return None
        return {"source": "limit-service /api/limits/eod/fx", "available": True, "base": "INR", "asOf": FX_ASOF,
                "snapshotVersion": FX_VER, "into": self.into, "ratesUsed": self.used, "missingRates": sorted(self.missing)}

    def warnings(self, what):
        out = []
        for c in sorted(self.missing):
            n = self.cnt.get(c, 0)
            out.append(f"{n} exposure{'' if n == 1 else 's'} in {c} are excluded: limit-service's governed FX table has no "
                       f"rate converting {c} into {self.into}. They are not added at an assumed rate.")
        return out

    def truth(self, what, source):
        return {"currency": self.into, "currencySource": source, "basis": self.basis(), "exposureByCurrency": self.raw,
                "coveredExposureCount": len(self.covered), "excludedExposureCount": len(self.excluded),
                "excludedExposures": self.excluded, "fxSnapshot": self.evidence(), "warnings": self.warnings(what)}


def money(ccy, v):
    a, sign = abs(v), "-" if v < 0 else ""
    trim = lambda x: f"{x:,.2f}".rstrip("0").rstrip(".")
    if ccy == "INR":
        if a >= 1e7:
            return f"{sign}₹{trim(a / 1e7)} Cr"
        if a >= 1e5:
            return f"{sign}₹{trim(a / 1e5)} L"
        return f"{sign}₹{a:,.0f}"
    if a >= 1e9:
        return f"{sign}{ccy} {trim(a / 1e9)} bn"
    if a >= 1e6:
        return f"{sign}{ccy} {trim(a / 1e6)} M"
    return f"{sign}{ccy} {a:,.0f}"


def concentration(rows, jur, rates, live_view):
    into = "AED" if jur == "AE-CBUAE" else "INR"
    cv = Conv(rows, into, rates)
    total = sum(cv.ead(e) for e in cv.covered)
    cap = live_view["capitalBase"]
    sn_pct = (live_view["singleName"] or [{}])[0].get("limitPct", 0.15)
    sec_pct = (live_view["segment"] or [{}])[0].get("limitPct", 0.20)
    breaches = []

    def lines(keyf, base, pct, dim):
        agg = {}
        for e in cv.covered:
            k = keyf(e) or "UNKNOWN"
            agg[k] = agg.get(k, 0.0) + cv.ead(e)
        lim = base * pct
        out = []
        for k, x in agg.items():
            u = x / lim if lim > 0 else 0
            if x > lim:
                breaches.append(f"{dim} limit breached: {k} at {money(into, x)} vs limit {money(into, lim)}")
            band = "BREACH" if u > 1.000001 else "WARNING" if u >= 0.9 else "WATCH" if u >= 0.75 else "NORMAL"
            out.append({"key": k, "label": k, "exposure": r2(x), "share": round(x / total, 6) if total else 0,
                        "limitPct": pct, "limitAmount": r2(lim), "utilisation": round(u, 6), "breach": x > lim, "band": band})
        return sorted(out, key=lambda l: -l["exposure"])

    v = {"jurisdiction": jur, "totalExposure": r2(total), "capitalBase": cap,
         "singleName": lines(lambda e: e.get("counterpartyName"), cap, sn_pct, "Single-name"),
         "sector": lines(lambda e: e.get("sector"), total, sec_pct, "Sector"),
         "segment": lines(lambda e: e.get("segment"), total, sec_pct, "Segment")}
    v["breaches"] = breaches
    v.update(cv.truth(f"{jur} concentration", "JURISDICTION_DEFAULT"))
    return v


def multi(rows, jur, rates, live_view):
    into = "AED" if jur == "AE-CBUAE" else "INR"
    cv = Conv(rows, into, rates)
    v = dict(live_view)
    v["totalExposure"] = r2(sum(cv.ead(e) for e in cv.covered))
    v.update(cv.truth(f"{jur} multi-dimensional concentration", "JURISDICTION_DEFAULT"))
    return v


def transitions(rows, rates):
    grades = live["rt"]["grades"]
    idx = {g: i for i, g in enumerate(grades)}
    cv = Conv(rows, "INR", rates)
    covered_ids = {id(e) for e in cv.covered}
    grid, noorig, offl, nofx = {}, [0, 0.0], [0, 0.0], 0
    scanned = 0.0
    for e in rows:
        if id(e) not in covered_ids:
            nofx += 1
            continue
        x = cv.ead(e)
        scanned += x
        f, t = e.get("originationGrade"), e.get("finalGrade")
        if not f:
            noorig[0] += 1; noorig[1] += x; continue
        if f not in idx or t not in idx:
            offl[0] += 1; offl[1] += x; continue
        c = grid.setdefault((f, t), [0, 0.0]); c[0] += 1; c[1] += x
    rows_out, col = [], {g: [0, 0.0] for g in grades}
    up = st = dn = 0
    upx = stx = dnx = 0.0
    notches_sum, maxd, maxu, cells_all = 0, 0, 0, []
    for f in grades:
        rc = sum(grid.get((f, t), [0, 0])[0] for t in grades)
        rx = sum(grid.get((f, t), [0, 0.0])[1] for t in grades)
        cells, ru = [], [0, 0, 0]
        for t in grades:
            n, x = grid.get((f, t), [0, 0.0])
            no = idx[t] - idx[f]
            cell = {"fromGrade": f, "toGrade": t, "notches": no, "count": n, "exposure": r2(x),
                    "rate": round(n / rc, 6) if rc else 0.0, "exposureRate": round(x / rx, 6) if rx else 0.0}
            cells.append(cell); cells_all.append(cell)
            col[t][0] += n; col[t][1] += x
            if n:
                notches_sum += no * n
                if no > 0: dn += n; dnx += x; ru[2] += n; maxd = max(maxd, no)
                elif no < 0: up += n; upx += x; ru[0] += n; maxu = max(maxu, -no)
                else: st += n; stx += x; ru[1] += n
        rows_out.append({"fromGrade": f, "cells": cells, "totalCount": rc, "totalExposure": r2(rx), "upgradedCount": ru[0],
                         "stableCount": ru[1], "downgradedCount": ru[2], "stableRate": round(ru[1] / rc, 6) if rc else 0.0})
    tot = up + st + dn
    totx = upx + stx + dnx
    excluded = [
        {"reason": "NO_ORIGINATION_GRADE", "label": "No origination grade snapshotted", "count": noorig[0], "exposure": r2(noorig[1])},
        {"reason": "OFF_LADDER_GRADE", "label": "Grade off the master ladder", "count": offl[0], "exposure": r2(offl[1])},
        {"reason": "NO_GOVERNED_FX_RATE",
         "label": "The exposure's currency has no governed limit-service FX rate into INR — excluded from the grid, counted here; its amount is not stated in INR",
         "count": nofx, "exposure": 0.0 if nofx == 0 else None},
    ]
    exx = None if nofx else r2(noorig[1] + offl[1])
    m = dict(live["rt"])
    m.update({
        "rows": rows_out, "columnTotals": [{"grade": g, "count": col[g][0], "exposure": r2(col[g][1])} for g in grades],
        "scannedCount": len(rows), "scannedExposure": None if nofx else r2(scanned), "totalCount": tot, "totalExposure": r2(totx),
        "stableShare": round(st / tot, 6) if tot else 0.0,
        "notchSummary": {"upgradedCount": up, "stableCount": st, "downgradedCount": dn, "upgradedExposure": r2(upx),
                         "stableExposure": r2(stx), "downgradedExposure": r2(dnx), "upgradeRate": round(up / tot, 6) if tot else 0,
                         "stableRate": round(st / tot, 6) if tot else 0, "downgradeRate": round(dn / tot, 6) if tot else 0,
                         "averageNotchMovement": round(notches_sum / tot, 6) if tot else 0, "maxDowngradeNotches": maxd,
                         "maxUpgradeNotches": maxu},
        "notableMigrations": sorted([c for c in cells_all if c["notches"] != 0 and c["count"]], key=lambda c: -c["exposure"])[:10],
        "excluded": excluded, "excludedCount": noorig[0] + offl[0] + nofx, "excludedExposure": exx,
        "currency": "INR", "currencyBasis": cv.basis(), "exposureByCurrency": cv.raw, "fxSnapshot": cv.evidence(),
        "warnings": cv.warnings("rating transition matrix"),
    })
    return m


def pct(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def peers(rows, rates, live_view, subject, subject_ccy):
    v = json.loads(json.dumps(live_view))
    seg, sec = v.get("segment"), v.get("sector")
    cohort = [e for e in rows if e.get("segment") == seg and (not sec or v.get("basis") != "SEGMENT+SECTOR" or e.get("sector") == sec)
              and e["applicationReference"] != subject["applicationReference"]]
    into = subject_ccy or "INR"
    cv = Conv(cohort, into, rates)
    vals = sorted(cv.ead(e) for e in cv.covered)
    for m in v["metrics"]:
        if m["metric"] != "ead":
            continue
        m["label"] = f"EAD ({into})"
        m["p25"], m["p50"], m["p75"] = r2(pct(vals, .25)), r2(pct(vals, .5)), r2(pct(vals, .75))
        m["mean"], m["count"] = r2(sum(vals) / len(vals)) if vals else 0.0, len(vals)
        if subject_ccy:
            sv = subject["ead"]
            m["subjectValue"] = sv
            m["subjectPercentile"] = r2(100.0 * sum(1 for x in vals if x <= sv) / len(vals)) if vals else None
        else:
            m["subjectPercentile"] = None
    warnings = cv.warnings("peer EAD benchmark")
    if not subject_ccy:
        warnings.append(f"The subject's EAD states no currency, so it is not positioned among the peers' EAD (stated in {into}). Pass currency= to position it.")
    v.update({"eadCurrency": into, "eadBasis": cv.basis(), "fxSnapshot": cv.evidence(), "warnings": warnings})
    return v


def c360(view, e):
    v = json.loads(json.dumps(view))
    v.setdefault("limitsAndUtilisation", {})["currency"] = e.get("currency")
    if isinstance(v.get("provisioning"), dict) and v["provisioning"].get("stage") not in (None, "—"):
        v["provisioning"]["currency"] = e.get("currency")
    return v


def build(rows, rates, label):
    q = "/portfolio/api"
    dash = dict(live["dashboard"])
    dash["composition"] = composition(rows, "INR", rates)
    aed_subj = next(e for e in exposures if e["applicationReference"] == AED_REF)
    inr_subj = next(e for e in exposures if e["applicationReference"] == INR_REF)
    return {
        f"{q}/portfolio/summary": summary(rows, "INR", rates),
        f"{q}/portfolio/stress": stress(rows, "INR", rates),
        f"{q}/portfolio/concentration?jurisdiction=IN-RBI": concentration(rows, "IN-RBI", rates, live["conc_IN"]),
        f"{q}/portfolio/concentration?jurisdiction=AE-CBUAE": concentration(rows, "AE-CBUAE", rates, live["conc_AE"]),
        f"{q}/portfolio/concentration/multi?jurisdiction=IN-RBI": multi(rows, "IN-RBI", rates, live["multi_IN"]),
        f"{q}/portfolio/concentration/multi?jurisdiction=AE-CBUAE": multi(rows, "AE-CBUAE", rates, live["multi_AE"]),
        f"{q}/mis/dashboard": dash,
        f"{q}/mis/composition": composition(rows, "INR", rates),
        f"{q}/mis/portfolio360": p360(rows, "INR", rates),
        f"{q}/mis/ecl-by-stage": ecl(rows, "INR", rates),
        f"{q}/rating-transitions": transitions(rows, rates),
        f"{q}/mis/customer360/{AED_REF}": c360(live["c360_AED"], aed_subj),
        f"{q}/peers/{AED_REF}": peers(rows, rates, live["peers_AED"], aed_subj, "AED"),
        f"{q}/peers/{INR_REF}": peers(rows, rates, live["peers_INR"], inr_subj, "INR"),
        # an AD-HOC subject (Risk Lab): no currency= passed, so it is not positioned on EAD
        f"{q}/peers?adhoc": peers(rows, rates, live["peers_INR"], inr_subj, None),
        "_meta": {"set": label, "aedRef": AED_REF, "inrRef": INR_REF, "fxAsOf": FX_ASOF, "rates": rates},
    }


sets = {
    "mixed": build(exposures, RATES, "mixed"),
    "unavail": build(exposures, {k: v for k, v in RATES.items() if k != "USD"}, "unavail"),
    "aed": build([e for e in exposures if e.get("currency") == "AED"], RATES, "aed"),
}
legacy = {
    "/portfolio/api/portfolio/summary": live["summary"], "/portfolio/api/portfolio/stress": live["stress"],
    "/portfolio/api/portfolio/concentration?jurisdiction=IN-RBI": live["conc_IN"],
    "/portfolio/api/portfolio/concentration?jurisdiction=AE-CBUAE": live["conc_AE"],
    "/portfolio/api/portfolio/concentration/multi?jurisdiction=IN-RBI": live["multi_IN"],
    "/portfolio/api/portfolio/concentration/multi?jurisdiction=AE-CBUAE": live["multi_AE"],
    "/portfolio/api/mis/dashboard": live["dashboard"], "/portfolio/api/mis/composition": live["composition"],
    "/portfolio/api/mis/portfolio360": live["p360"], "/portfolio/api/mis/ecl-by-stage": live["ecl"],
    "/portfolio/api/rating-transitions": live["rt"], f"/portfolio/api/mis/customer360/{AED_REF}": live["c360_AED"],
    f"/portfolio/api/peers/{AED_REF}": live["peers_AED"], f"/portfolio/api/peers/{INR_REF}": live["peers_INR"],
    "/portfolio/api/peers?adhoc": live["peers_INR"],
    "_meta": {"set": "legacy", "aedRef": AED_REF, "inrRef": INR_REF},
}
NEW_KEYS = {"reportingCurrency", "totalsCurrency", "basis", "exposureCountByCurrency", "eadByCurrency", "rwaByCurrency",
            "provisionByCurrency", "provisionByStageCurrency", "fxSnapshot", "warnings", "outcomesByCurrency",
            "bySegmentCurrency", "byGradeCurrency", "byJurisdictionCurrency", "byStatusCurrency", "byInternalRatingCurrency",
            "byVintageYearCurrency", "byJurisdictionStageCurrency", "currency", "currencySource", "exposureByCurrency",
            "coveredExposureCount", "excludedExposureCount", "excludedExposures", "currencyBasis", "eadCurrency", "eadBasis"}


def strip(v, keep_top=()):
    """A response as the pre-rule service returned it: the book-currency fields removed (top level only)."""
    if not isinstance(v, dict):
        return v
    return {k: x for k, x in v.items() if k not in NEW_KEYS or k in keep_top}


def raw_sum(rows, f):
    return r2(sum(f(e) for e in rows))


# BOOK_SYNTH_LEGACY=1 forces the synthesis (to check it against a live legacy service).
if os.environ.get("BOOK_SYNTH_LEGACY") or "basis" in live["summary"] or "totalsCurrency" in live["summary"]:
    # The running service already answers in the new shape: rebuild the old answers from the same book.
    raw = exposures
    s_old = strip(summary(raw, "INR", RATES))
    s_old.update(totalEad=raw_sum(raw, lambda e: e["ead"]), totalRwa=raw_sum(raw, lambda e: e["rwa"]),
                 totalReportedProvision=raw_sum(raw, prov))
    s_old["provisionByStage"] = {k: r2(sum(v.values())) for k, v in summary(raw, "INR", RATES)["provisionByStageCurrency"].items()}
    c_new = composition(raw, "INR", RATES)
    c_old = strip(c_new)
    c_old["totalEad"] = raw_sum(raw, lambda e: e["ead"])
    for dim in ("Segment", "Grade", "Jurisdiction", "Status"):
        c_old["by" + dim] = {k: r2(sum(v.values())) for k, v in c_new["by" + dim + "Currency"].items()}
    p_new = p360(raw, "INR", RATES)
    p_old = strip(p_new)
    p_old.update(totalEad=raw_sum(raw, lambda e: e["ead"]), totalRwa=raw_sum(raw, lambda e: e["rwa"]))
    for dim, src in (("byInternalRating", "byInternalRatingCurrency"), ("bySegment", "bySegmentCurrency"),
                     ("byJurisdiction", "byJurisdictionCurrency"), ("byVintageYear", "byVintageYearCurrency")):
        p_old[dim] = {k: r2(sum(v.values())) for k, v in p_new[src].items()}
    e_new = ecl(raw, "INR", RATES)
    e_old = {"byJurisdictionStage": {j: {s: r2(sum(d.values())) for s, d in ss.items()} for j, ss in e_new["byJurisdictionStageCurrency"].items()}}
    st_new = stress(raw, "INR", RATES)
    st_old = {"outcomes": [{k: (r2(sum(o[k] for c, outs in st_new["outcomesByCurrency"].items() for o in outs if o["scenario"] == sc["scenario"])) if k != "scenario" else sc["scenario"])
                            for k in sc} for sc in st_new["outcomes"]]}
    rt_old = strip(live["rt"])
    rt_old["excluded"] = [b for b in rt_old.get("excluded", []) if b.get("reason") != "NO_GOVERNED_FX_RATE"]
    for k in ("scannedExposure", "excludedExposure"):
        if rt_old.get(k) is None:
            rt_old[k] = 0.0
    dash_old = dict(live["dashboard"]); dash_old["composition"] = c_old
    legacy.update({
        "/portfolio/api/portfolio/summary": s_old, "/portfolio/api/portfolio/stress": st_old,
        "/portfolio/api/mis/composition": c_old, "/portfolio/api/mis/dashboard": dash_old,
        "/portfolio/api/mis/portfolio360": p_old, "/portfolio/api/mis/ecl-by-stage": e_old,
        "/portfolio/api/rating-transitions": rt_old,
    })
    for k in list(legacy):
        if k.startswith("/portfolio/api/portfolio/concentration") or k.startswith("/portfolio/api/peers"):
            legacy[k] = strip(legacy[k])
    c360_old = json.loads(json.dumps(live["c360_AED"]))
    for grp in ("limitsAndUtilisation", "provisioning"):
        if isinstance(c360_old.get(grp), dict):
            c360_old[grp].pop("currency", None)
    legacy[f"/portfolio/api/mis/customer360/{AED_REF}"] = c360_old
    legacy["_meta"]["synthesised"] = True
sets["legacy"] = legacy
for name, data in sets.items():
    with open(os.path.join(OUT, f"{name}.json"), "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    s = data.get("/portfolio/api/portfolio/summary", {})
    print(name, "summary basis", s.get("basis"), s.get("totalsCurrency"), s.get("totalEad"),
          "| conc IN", data["/portfolio/api/portfolio/concentration?jurisdiction=IN-RBI"].get("basis"),
          data["/portfolio/api/portfolio/concentration?jurisdiction=IN-RBI"].get("excludedExposureCount"))
