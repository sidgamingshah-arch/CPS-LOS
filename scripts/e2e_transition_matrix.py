#!/usr/bin/env python3
"""
Rating-transition matrix e2e — the deterministic origination→current cross-tab over the
booked book (portfolio-service GET /api/rating-transitions).

Why a bespoke endpoint exists at all: the generic ad-hoc ReportEngine cannot express a
transition matrix (no pivot/cross-tab, lexicographic string sort so it cannot order the
AAA→D ladder, and no derived measure so it cannot row-normalise counts into migration
rates). This suite asserts the three things that makes it worth its own surface:

  * the axes are ordered on the AAA..D MASTER LADDER, not alphabetically;
  * every cell count / exposure reconciles to the authoritative exposure rows AND the
    certified MIS composition view (a reconciliation, not a smoke test);
  * each row's migration rates sum to exactly 1.0 (or 0 for an empty row).

Plus the honest-semantics guards: a deal booked and then governed-downgraded lands in the
correct off-diagonal cell, rows with no origination-grade snapshot are reported in the
documented labelled excluded bucket rather than silently vanishing, and — the
non-negotiable invariant — running the report leaves the authoritative book byte-identical.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# The AAA..D master ladder, best→worst. Mirrors portfolio-service GradeLadder.GRADES and
# risk-service MasterScale.GRADES. Deliberately hardcoded here: the point of the suite is to
# assert the SERVER returns this order, so the expectation must not come from the server.
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]


def call(method, path, body=None, actor=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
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
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def line(v):
    return {"value": v, "sourceDocument": "rtm.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def confirm(ref):
    st, cf = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro")
    return must(st, cf, f"confirm rating {ref}")


def override_to(ref, grade):
    """
    Drive the deal's authoritative grade to `grade` and confirm it: credit.committee proposes
    (wide notch authority), cro confirms.

    risk-service rejects an override whose proposed grade EQUALS the scorecard's model grade
    ("nothing to override"). That 400 is only benign when the rating is ALREADY at the target, so
    we do not assume it — we confirm and then assert the post-condition, and hard-fail with the
    real cause rather than letting a wrong grade cascade into misleading matrix failures.
    """
    st, ov = call("POST", f"/risk/api/risk/{ref}/rating/override",
                  {"proposedGrade": grade, "reasonCode": "SECTOR_OUTLOOK",
                   "note": f"transition-matrix e2e -> {grade}", "role": "CREDIT_COMMITTEE"},
                  actor="credit.committee")
    if not (st == 400 and "model grade" in str((ov or {}).get("message", "")).lower()):
        must(st, ov, f"override -> {grade}")
    cf = confirm(ref)
    if cf.get("finalGrade") != grade:
        print(f"  ERROR could not drive {ref} to grade {grade}: rating is at "
              f"{cf.get('finalGrade')} (override response HTTP {st} {ov})")
        sys.exit(1)
    return cf


def drive_deal(cp_name, reg, segment, amount, tenor, jurisdiction="IN-RBI"):
    """Counterparty -> application -> confirmed spread -> rating. Returns the deal reference."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": cp_name, "legalForm": "PUBLIC_LTD", "registrationNo": reg,
        "jurisdiction": jurisdiction, "segment": segment, "sector": "MANUFACTURING",
        "country": "IN" if jurisdiction == "IN-RBI" else "AE",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": jurisdiction, "segment": segment,
        "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR" if jurisdiction == "IN-RBI" else "AED",
        "tenorMonths": tenor, "purpose": "Working capital",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.2,
        "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    st, rated = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    must(st, rated, "rate")
    return ref


def book(ref):
    call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
    st, exp = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
                   {"daysPastDue": 0}, actor="credit.ops")
    return must(st, exp, f"register {ref}")


# The matrix endpoint requires a NAMED actor holding a report-run role (same gate as
# /api/reports/run) — the run is stamped into the append-only audit trail, so there is no
# default principal to fabricate.
REPORT_ACTOR = "credit.officer"


def matrix(qs=""):
    st, m = call("GET", "/portfolio/api/rating-transitions" + qs, actor=REPORT_ACTOR)
    return must(st, m, "rating-transitions" + qs)


def cell(m, frm, to):
    row = next(r for r in m["rows"] if r["fromGrade"] == frm)
    return next(c for c in row["cells"] if c["toGrade"] == to)


# ---------------------------------------------------------------- 1. seed the book

print("== 1. Book two exposures: one that migrates, one that stays put ==")
# Deal A: booked at AAA, then governed-downgraded to B and re-registered.
#         origination stays AAA (immutable), current becomes B -> off-diagonal AAA->B (5 notches).
a = drive_deal("Transition Matrix Alpha Ltd", "RTMA", "MID_CORPORATE", 150_000_000, 60)
up = override_to(a, "AAA")
check("deal A rating set to AAA and confirmed",
      up.get("finalGrade") == "AAA" and up.get("confirmed") is True,
      f"{up.get('finalGrade')} confirmed={up.get('confirmed')}")
exp_a0 = book(a)
check("deal A origination grade snapshotted AAA",
      exp_a0.get("originationGrade") == "AAA", str(exp_a0.get("originationGrade")))

down = override_to(a, "B")
check("deal A downgraded to B and confirmed",
      down.get("finalGrade") == "B" and down.get("confirmed") is True,
      f"{down.get('finalGrade')} confirmed={down.get('confirmed')}")
exp_a = book(a)
check("deal A re-registered: origination AAA immutable, current now B",
      exp_a.get("originationGrade") == "AAA" and exp_a.get("finalGrade") == "B",
      f"orig={exp_a.get('originationGrade')} current={exp_a.get('finalGrade')}")

# Deal B: booked at its scorecard grade and left alone -> a diagonal cell (grade -> same grade).
b = drive_deal("Transition Matrix Bravo Ltd", "RTMB", "SME", 80_000_000, 48)
confirm(b)
exp_b = book(b)
b_grade = exp_b.get("finalGrade")
check("deal B sits on the diagonal (origination == current)",
      b_grade is not None and exp_b.get("originationGrade") == b_grade and b_grade in LADDER,
      f"orig={exp_b.get('originationGrade')} current={b_grade}")


# ------------------------------------------------- 2. authoritative pre-run snapshot

print("== 2. Snapshot the authoritative book BEFORE running the report ==")
st, comp_before = call("GET", "/portfolio/api/mis/composition")
comp_before = must(st, comp_before, "composition (before)")
st, exposures = call("GET", "/portfolio/api/portfolio/exposures")
exposures = must(st, exposures, "exposure list")
check("MIS composition and the exposure list describe the same population",
      comp_before["exposureCount"] == len(exposures),
      f"mis={comp_before['exposureCount']} list={len(exposures)}")

# The book holds INR, AED and USD exposures. The matrix states every amount in ONE currency (the book
# reporting currency, INR by default), each EAD converted at limit-service's governed FX, as the MIS
# composition does; the cells used to add the three currencies as one unit. The expected amounts here are
# converted the same way, at the rates read from limit-service itself.
st, fx = call("GET", "/limits/api/limits/eod/fx")
fx = must(st, fx, "limit-service FX table")
RATES = {k.upper(): float(v) for k, v in (fx.get("rates") or {}).items()}
MCCY = "INR"


def ccy_of(e):
    return (e.get("currency") or "").strip().upper() or "UNSTATED"


def conv_ead(e):
    """The exposure's EAD in the matrix currency, at the governed cross-rate (None when no rate)."""
    c = ccy_of(e)
    if c == MCCY:
        return float(e.get("ead") or 0.0)
    if c not in RATES or MCCY not in RATES:
        return None
    return float(e.get("ead") or 0.0) * RATES[c] / RATES[MCCY]


no_fx = [e.get("applicationReference") for e in exposures if conv_ead(e) is None]
if no_fx:
    must(0, no_fx, "precondition: limit-service governs a rate for every book currency")


# ------------------------------------------------------ 3. ladder-ordered axes

print("== 3. Axes are ordered on the AAA..D ladder, NOT alphabetically ==")
m = matrix()
check("basis is declared ORIGINATION_TO_CURRENT (not period-over-period)",
      m.get("basis") == "ORIGINATION_TO_CURRENT", str(m.get("basis")))
check("grades axis IS the master ladder, in ladder order",
      m.get("grades") == LADDER, str(m.get("grades")))
check("grades axis is NOT the alphabetical ordering (the whole point)",
      m.get("grades") != sorted(LADDER), f"{m.get('grades')} vs sorted {sorted(LADDER)}")
check("row axis (from-grades) is ladder-ordered and complete",
      [r["fromGrade"] for r in m["rows"]] == LADDER, str([r["fromGrade"] for r in m["rows"]]))
check("column-total axis is ladder-ordered and complete",
      [t["grade"] for t in m["columnTotals"]] == LADDER, str([t["grade"] for t in m["columnTotals"]]))
bad_rows = [r["fromGrade"] for r in m["rows"] if [c["toGrade"] for c in r["cells"]] != LADDER]
check("every row's cell vector is ladder-ordered across the columns", not bad_rows, str(bad_rows))
check("cell notch distance equals the ladder distance (to index - from index)",
      cell(m, "AAA", "B")["notches"] == LADDER.index("B") - LADDER.index("AAA")
      and cell(m, "B", "AAA")["notches"] == LADDER.index("AAA") - LADDER.index("B"),
      f"AAA->B={cell(m, 'AAA', 'B')['notches']} B->AAA={cell(m, 'B', 'AAA')['notches']}")


# --------------------------------------- 4. reconcile every cell to the exposure rows

print("== 4. Cell counts and exposures RECONCILE to the authoritative exposure rows ==")
# Recompute the whole matrix independently, in Python, from the system-of-record rows.
exp_counts, exp_amounts = {}, {}
no_orig_count, no_orig_ead = 0, 0.0
off_ladder_count, off_ladder_ead = 0, 0.0
for e in exposures:
    ead = conv_ead(e)
    og, fg = e.get("originationGrade"), e.get("finalGrade")
    if og is None or str(og).strip() == "":
        no_orig_count += 1
        no_orig_ead += ead
        continue
    if og not in LADDER or fg not in LADDER:
        off_ladder_count += 1
        off_ladder_ead += ead
        continue
    exp_counts[(og, fg)] = exp_counts.get((og, fg), 0) + 1
    exp_amounts[(og, fg)] = exp_amounts.get((og, fg), 0.0) + ead

count_mismatch, ead_mismatch = [], []
for frm in LADDER:
    for to in LADDER:
        c = cell(m, frm, to)
        want_c = exp_counts.get((frm, to), 0)
        want_e = exp_amounts.get((frm, to), 0.0)
        if c["count"] != want_c:
            count_mismatch.append(f"{frm}->{to}: server={c['count']} expected={want_c}")
        if abs(c["exposure"] - want_e) > 0.5:
            ead_mismatch.append(f"{frm}->{to}: server={c['exposure']:.2f} expected={want_e:.2f}")
check("every cell COUNT reconciles to the exposure rows", not count_mismatch, "; ".join(count_mismatch[:4]))
check("every cell EXPOSURE reconciles to the exposure rows (each EAD converted into the matrix currency)",
      not ead_mismatch, "; ".join(ead_mismatch[:4]))
book_ccys = {ccy_of(e) for e in exposures}
raw_by_ccy = {}
for e in exposures:
    raw_by_ccy[ccy_of(e)] = raw_by_ccy.get(ccy_of(e), 0.0) + float(e.get("ead") or 0.0)
check(f"the matrix names its one currency ({MCCY}) and its currency basis",
      m.get("currency") == MCCY and m.get("currencyBasis") == ("FX_CONVERTED" if book_ccys - {MCCY} else "SINGLE_CURRENCY"),
      f"{m.get('currency')} {m.get('currencyBasis')} over {sorted(book_ccys)}")
check("  ...and carries the raw, unconverted EAD per currency of the scoped book",
      set(m.get("exposureByCurrency") or {}) == set(raw_by_ccy)
      and all(abs((m.get("exposureByCurrency") or {}).get(c, -1) - v) < 0.01 * len(exposures) + 0.01
              for c, v in raw_by_ccy.items()), f"{m.get('exposureByCurrency')} vs {raw_by_ccy}")

check("scannedCount == the exposure population",
      m["scannedCount"] == len(exposures), f"{m['scannedCount']} vs {len(exposures)}")
check("scannedCount == gridded + excluded (nothing is lost)",
      m["scannedCount"] == m["totalCount"] + m["excludedCount"],
      f"{m['scannedCount']} != {m['totalCount']} + {m['excludedCount']}")
check("totalCount == the number of gridded exposure rows",
      m["totalCount"] == sum(exp_counts.values()),
      f"{m['totalCount']} vs {sum(exp_counts.values())}")

# Row totals tie to the sum of their own cells; column totals tie to the CURRENT-grade
# composition of the gridded population (which is /api/mis/composition byGrade less the
# excluded rows — proved cell-by-cell below).
row_total_bad = [r["fromGrade"] for r in m["rows"]
                 if r["totalCount"] != sum(c["count"] for c in r["cells"])
                 or abs(r["totalExposure"] - sum(c["exposure"] for c in r["cells"])) > 0.5]
check("row totals tie to the sum of the row's cells", not row_total_bad, str(row_total_bad))

mis_by_grade = comp_before.get("byGrade", {})
excluded_by_current = {}
for e in exposures:
    og, fg = e.get("originationGrade"), e.get("finalGrade")
    gridded = og is not None and str(og).strip() != "" and og in LADDER and fg in LADDER
    if not gridded:
        key = fg if fg else "UNKNOWN"
        excluded_by_current[key] = excluded_by_current.get(key, 0.0) + conv_ead(e)
col_bad = []
for t in m["columnTotals"]:
    want = mis_by_grade.get(t["grade"], 0.0) - excluded_by_current.get(t["grade"], 0.0)
    if abs(t["exposure"] - want) > 0.5:
        col_bad.append(f"{t['grade']}: matrix={t['exposure']:.2f} MIS-less-excluded={want:.2f}")
check("column totals tie to /api/mis/composition byGrade (less the excluded rows)",
      not col_bad, "; ".join(col_bad[:4]))
check("gridded exposure + excluded exposure == the MIS book total",
      abs((m["totalExposure"] + m["excludedExposure"]) - comp_before["totalEad"]) < 1.0,
      f"{m['totalExposure']} + {m['excludedExposure']} vs {comp_before['totalEad']}")


# --------------------------------------------- 5. row normalisation is actually correct

print("== 5. Migration rates are row-normalised: each row sums to 1.0 (0 for an empty row) ==")
rate_bad, exp_rate_bad = [], []
for r in m["rows"]:
    s = sum(c["rate"] for c in r["cells"])
    want = 1.0 if r["totalCount"] > 0 else 0.0
    if abs(s - want) > 1e-4:
        rate_bad.append(f"{r['fromGrade']}: sum={s} want={want} (n={r['totalCount']})")
    se = sum(c["exposureRate"] for c in r["cells"])
    wante = 1.0 if r["totalExposure"] > 0 else 0.0
    if abs(se - wante) > 1e-4:
        exp_rate_bad.append(f"{r['fromGrade']}: sum={se} want={wante}")
check("count-based migration rates sum to 1.0 per populated row, 0 per empty row",
      not rate_bad, "; ".join(rate_bad[:4]))
check("exposure-based migration rates sum to 1.0 per populated row, 0 per empty row",
      not exp_rate_bad, "; ".join(exp_rate_bad[:4]))

aaa = next(r for r in m["rows"] if r["fromGrade"] == "AAA")
aaa_b = cell(m, "AAA", "B")
check("a populated row's cell rate == cell count / row count",
      abs(aaa_b["rate"] - (aaa_b["count"] / aaa["totalCount"])) < 1e-6,
      f"rate={aaa_b['rate']} count={aaa_b['count']} rowN={aaa['totalCount']}")
check("stableShare == diagonal count / gridded count",
      abs(m["stableShare"] - (m["notchSummary"]["stableCount"] / m["totalCount"])) < 1e-6,
      f"{m['stableShare']} vs {m['notchSummary']['stableCount']}/{m['totalCount']}")
diag = sum(cell(m, g, g)["count"] for g in LADDER)
check("notchSummary stableCount == the sum of the diagonal",
      m["notchSummary"]["stableCount"] == diag, f"{m['notchSummary']['stableCount']} vs {diag}")
check("upgraded + stable + downgraded == gridded count",
      m["notchSummary"]["upgradedCount"] + m["notchSummary"]["stableCount"]
      + m["notchSummary"]["downgradedCount"] == m["totalCount"],
      str(m["notchSummary"]))


# ------------------------------- 6. the downgraded deal lands in the right off-diagonal cell

print("== 6. A booked-then-downgraded deal sits in the correct off-diagonal cell ==")
aaa_to_b = cell(m, "AAA", "B")
check("deal A's AAA -> B migration is in the AAA->B cell",
      aaa_to_b["count"] >= 1, str(aaa_to_b))
check("AAA->B cell exposure includes deal A's EAD",
      aaa_to_b["exposure"] + 0.5 >= conv_ead(exp_a),
      f"cell={aaa_to_b['exposure']} dealA ead={exp_a['ead']} {ccy_of(exp_a)} = {conv_ead(exp_a)} {MCCY}")
check("AAA->B is recorded as a 5-notch DOWNGRADE",
      aaa_to_b["notches"] == 5, str(aaa_to_b["notches"]))
check("notch summary counts the downgrade",
      m["notchSummary"]["downgradedCount"] >= 1
      and m["notchSummary"]["maxDowngradeNotches"] >= 5, str(m["notchSummary"]))
check("the downgraded bucket carries deal A's exposure",
      m["notchSummary"]["downgradedExposure"] + 0.5 >= conv_ead(exp_a),
      f"downgradedExposure={m['notchSummary']['downgradedExposure']} dealA ead={conv_ead(exp_a)} {MCCY}")
check(f"deal B's unchanged grade is on the {b_grade} diagonal",
      cell(m, b_grade, b_grade)["count"] >= 1, str(cell(m, b_grade, b_grade)))
notable = m["notableMigrations"]
want_top = max((v for (f, t), v in exp_counts.items() if f != t), default=0)
check("largest-migrations shortlist holds only OFF-DIAGONAL cells",
      notable and all(c["notches"] != 0 for c in notable),
      str([f"{c['fromGrade']}->{c['toGrade']}" for c in notable]))
check("largest-migrations shortlist is ordered biggest-first and led by the true maximum",
      notable and notable[0]["count"] == want_top
      and all(notable[i]["count"] >= notable[i + 1]["count"] for i in range(len(notable) - 1)),
      f"top={notable[0]['count'] if notable else None} expected max={want_top}")


# -------------------------- 7. rows with NO origination grade: documented, not vanished

print("== 7. Rows with no origination-grade snapshot are reported, not silently dropped ==")
buckets = {b["reason"]: b for b in m.get("excluded", [])}
check("the NO_ORIGINATION_GRADE bucket is ALWAYS present (even at count 0)",
      "NO_ORIGINATION_GRADE" in buckets, str(list(buckets)))
check("the OFF_LADDER_GRADE bucket is ALWAYS present (even at count 0)",
      "OFF_LADDER_GRADE" in buckets, str(list(buckets)))
check("the NO_GOVERNED_FX_RATE bucket is ALWAYS present, and empty when every currency has a governed rate",
      buckets.get("NO_GOVERNED_FX_RATE", {}).get("count") == 0
      and buckets.get("NO_GOVERNED_FX_RATE", {}).get("exposure") == 0.0, str(buckets.get("NO_GOVERNED_FX_RATE")))
check("every excluded bucket carries a human-readable label",
      all(b.get("label") for b in m.get("excluded", [])), str(m.get("excluded")))
check("NO_ORIGINATION_GRADE count == the exposure rows with a null/blank originationGrade",
      buckets.get("NO_ORIGINATION_GRADE", {}).get("count") == no_orig_count,
      f"server={buckets.get('NO_ORIGINATION_GRADE', {}).get('count')} expected={no_orig_count}")
check("NO_ORIGINATION_GRADE exposure == the EAD of those rows",
      abs(buckets.get("NO_ORIGINATION_GRADE", {}).get("exposure", -1) - no_orig_ead) < 0.5,
      f"server={buckets.get('NO_ORIGINATION_GRADE', {}).get('exposure')} expected={no_orig_ead:.2f}")
check("OFF_LADDER_GRADE count == the exposure rows with an off-ladder grade",
      buckets.get("OFF_LADDER_GRADE", {}).get("count") == off_ladder_count,
      f"server={buckets.get('OFF_LADDER_GRADE', {}).get('count')} expected={off_ladder_count}")
check("excludedCount == the sum of the labelled buckets",
      m["excludedCount"] == sum(b["count"] for b in m["excluded"]),
      f"{m['excludedCount']} vs {sum(b['count'] for b in m['excluded'])}")
check("no-origination rows are excluded from the GRID (documented behaviour)",
      m["totalCount"] == len(exposures) - no_orig_count - off_ladder_count,
      f"grid={m['totalCount']} population={len(exposures)} noOrig={no_orig_count} offLadder={off_ladder_count}")
check("the response STATES the population and the not-period-over-period caveat",
      "booked" in (m.get("population") or "").lower()
      and "period-over-period" in (m.get("note") or "").lower(),
      f"population={m.get('population')!r} note={m.get('note')!r}")
check("the report declares itself deterministic (no AI in this figure path)",
      m.get("deterministic") is True, str(m.get("deterministic")))


# --------------------------------------------------------------- 8. filters

print("== 8. Jurisdiction / segment filters narrow the population deterministically ==")
mj = matrix("?jurisdiction=IN-RBI")
want_j = sum(1 for e in exposures if (e.get("jurisdiction") or "").upper() == "IN-RBI")
check("jurisdiction filter is echoed back", mj.get("jurisdiction") == "IN-RBI", str(mj.get("jurisdiction")))
check("jurisdiction filter scopes to exactly the IN-RBI exposures",
      mj["scannedCount"] == want_j, f"{mj['scannedCount']} vs {want_j}")
check("a filtered population never exceeds the whole book",
      mj["scannedCount"] <= m["scannedCount"], f"{mj['scannedCount']} > {m['scannedCount']}")
check("filtered axes are still ladder-ordered", mj["grades"] == LADDER, str(mj["grades"]))

ms = matrix("?segment=SME")
want_s = sum(1 for e in exposures if (e.get("segment") or "").upper() == "SME")
check("segment filter scopes to exactly the SME exposures",
      ms["scannedCount"] == want_s, f"{ms['scannedCount']} vs {want_s}")

mz = matrix("?jurisdiction=ZZ-NOWHERE")
check("an unmatched filter yields an empty-but-well-formed square matrix",
      mz["scannedCount"] == 0 and mz["totalCount"] == 0
      and mz["grades"] == LADDER and len(mz["rows"]) == len(LADDER), str(mz.get("scannedCount")))
check("an empty matrix has zero rates everywhere (no division by zero)",
      all(c["rate"] == 0 and c["exposureRate"] == 0 for r in mz["rows"] for c in r["cells"])
      and mz["stableShare"] == 0, "non-zero rate in an empty matrix")


# ------------------------------------------------------------ 9. audit stamp

print("== 9. The report is actor-gated and stamped as a deterministic SYSTEM engine event ==")
st, _ = call("GET", "/portfolio/api/rating-transitions")
check("blank X-Actor -> 403 (a named actor is required; no default principal)", st == 403, f"{st}")
st, _ = call("GET", "/portfolio/api/rating-transitions", actor="treasury.user")
check("actor without a report-run role -> 403", st == 403, f"{st}")

st, recent = call("GET", "/portfolio/api/audit")
recent = must(st, recent, "audit list")
events = [e for e in recent if e.get("eventType") == "RATING_TRANSITION_MATRIX_COMPUTED"]
check("RATING_TRANSITION_MATRIX_COMPUTED audit stamped", len(events) >= 1, f"count={len(events)}")
check("the matrix audit actorType is SYSTEM (engine, never AI)",
      all(e["actorType"] == "SYSTEM" for e in events[:5]),
      str({e["actorType"] for e in events[:5]}))
check("the audit detail records the REAL requesting actor (never a fabricated principal)",
      any((e.get("detail") or {}).get("actor") == REPORT_ACTOR for e in events),
      str([(e.get("detail") or {}).get("actor") for e in events[:5]]))


# ------------------------- 10. THE INVARIANT: the report never moves the book

print("== 10. THE INVARIANT: running the matrix leaves the authoritative book unchanged ==")
for _ in range(3):
    matrix()
    matrix("?jurisdiction=IN-RBI")

st, comp_after = call("GET", "/portfolio/api/mis/composition")
comp_after = must(st, comp_after, "composition (after)")
check("MIS totalEad byte-identical after repeated matrix runs",
      comp_after["totalEad"] == comp_before["totalEad"],
      f"{comp_before['totalEad']} -> {comp_after['totalEad']}")
check("MIS exposureCount byte-identical after repeated matrix runs",
      comp_after["exposureCount"] == comp_before["exposureCount"],
      f"{comp_before['exposureCount']} -> {comp_after['exposureCount']}")
check("MIS byGrade composition byte-identical after repeated matrix runs",
      comp_after.get("byGrade") == comp_before.get("byGrade"),
      f"{comp_before.get('byGrade')} -> {comp_after.get('byGrade')}")

st, exp_a_after = call("GET", f"/portfolio/api/portfolio/exposures/{a}")
exp_a_after = must(st, exp_a_after, "deal A after")
check("deal A finalGrade unchanged by the report",
      exp_a_after["finalGrade"] == exp_a["finalGrade"],
      f"{exp_a['finalGrade']} -> {exp_a_after['finalGrade']}")
check("deal A originationGrade unchanged by the report",
      exp_a_after["originationGrade"] == exp_a["originationGrade"],
      f"{exp_a['originationGrade']} -> {exp_a_after['originationGrade']}")
check("deal A EAD / PD / RWA byte-identical after the report",
      exp_a_after["ead"] == exp_a["ead"] and exp_a_after["pd"] == exp_a["pd"]
      and exp_a_after["rwa"] == exp_a["rwa"],
      f"ead {exp_a['ead']} -> {exp_a_after['ead']}, pd {exp_a['pd']} -> {exp_a_after['pd']}")

m2 = matrix()
check("the matrix itself is deterministic — a re-run reproduces every cell",
      [[c["count"] for c in r["cells"]] for r in m2["rows"]]
      == [[c["count"] for c in r["cells"]] for r in m["rows"]],
      "cell counts moved between two runs of a read-only report")

print(f"\n== rating-transition matrix e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
