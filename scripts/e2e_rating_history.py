#!/usr/bin/env python3
"""
APPEND-ONLY rating history, obligor-keyed, and the notch SIGN convention — through the gateway.

What was broken, and what this suite pins:

  * `RiskService.rate()` INSERTED a ratings row per scoring run, but `overrideRating()` and
    `confirmRating()` MUTATED the latest row in place. A second override overwrote finalGrade /
    reasonCode / overriddenBy, so the FIRST override was unrecoverable from the table and the trail
    had to be reconstructed by merging audit events (a narrative, not a schema). risk-service now
    writes one immutable `rating_history` row per grade-affecting transition.
  * `Rating` had no counterpartyRef, so obligor-level history needed a fan-out through origination.
    `rate()` now stamps it from the credit-inputs snapshot it already holds.
  * `Rating.overrideNotches` was signed the OPPOSITE way round from portfolio-service's
    GradeLadder (positive meant an UPGRADE) and was measured against the never-updated modelGrade,
    so on a second override it was not the movement at all. Every NEW notch figure uses the
    canonical convention: index(to) - index(from), POSITIVE = DOWNGRADE.
  * portfolio-service could only build an origination->current matrix. A genuine
    PERIOD_OVER_PERIOD basis now exists over the dated history, and the old basis is untouched.

Asserts:
  1. rate -> override -> override -> confirm produces a COMPLETE append-only history: BOTH
     overrides are individually recoverable with their own from->to grades, reasons and actors,
     while the mutable rating row remembers only the last one.
  2. The notch sign matches GradeLadder on a known DOWNGRADE and a known UPGRADE, and every
     history/trail notch equals index(to) - index(from) on the master ladder.
  3. The obligor-level trail returns rows for one counterparty across MORE THAN ONE application.
  4. The PERIOD_OVER_PERIOD matrix reconciles to the history rows, its axes follow the ladder, its
     rates are row-normalised, an intra-window migration lands off-diagonal, and a deal first rated
     inside the window is reported in the labelled NOT_RATED_AT_WINDOW_OPEN bucket.
  5. The ORIGINATION_TO_CURRENT mode is UNCHANGED — same basis tag, same population/note, no
     dates, byte-identical grid across runs — and it REFUSES a date rather than reinterpreting.
  6. THE INVARIANT: the authoritative finalGrade / PD / modelGrade / EAD are byte-identical before
     and after every read, and a trail read stamps no audit event.
"""
import copy
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
PASS, FAIL = 0, 0

# AAA..D master ladder (best -> worst), mirrored from risk-service MasterScale.GRADES and
# portfolio-service GradeLadder.GRADES.
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]

# The matrix endpoints require a NAMED actor holding a report-run role (same gate as /api/reports).
REPORT_ACTOR = "credit.officer"


def _at(ts):
    """A sortable key for an ISO-8601 UTC instant as Java serialises it: a whole second has no fraction ("...:05Z"),
    which sorts AFTER "...:05.018Z" as a string ('Z' > '.'). Pad the fraction to nine digits; None sorts first."""
    if not ts:
        return ""
    head, _, zone = str(ts).partition("Z")
    sec, dot, frac = head.partition(".")
    return f"{sec}.{(frac if dot else '').ljust(9, '0')[:9]}Z{zone}"


def call(method, path, body=None, actor="test.user"):
    url = GW + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        return e.code, (json.loads(txt) if txt else None)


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


# ----------------------------------------------------------------- deal recipe (from e2e_smoke §5)

def line(v):
    return {"value": v, "sourceDocument": "hist.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.96}


def period(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def new_counterparty(suffix):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Rating History {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"RHIST{suffix}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    return must(st, cp, f"counterparty {suffix}")


def new_application(cp, amount):
    """Application -> spread -> confirm-spread. Healthy financials -> investment grade."""
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "facilityType": "TERM_LOAN", "requestedAmount": amount, "currency": "INR",
        "tenorMonths": 60, "purpose": "Capacity expansion", "collateralType": "PROPERTY",
        "collateralValue": amount * 0.8, "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]
    s = max(1.0, amount / 8e8)
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        period("FY2024", 5e9 * s, 3.0e9 * s, 0.8e9 * s, 0.12e9 * s, 6e9 * s, 2.6e9 * s,
               0.7e9 * s, 1.4e9 * s, 0.45e9 * s, 1.1e9 * s, 3.0e9 * s, 0.9e9 * s),
        period("FY2023", 4.5e9 * s, 2.8e9 * s, 0.78e9 * s, 0.13e9 * s, 5.6e9 * s, 2.4e9 * s,
               0.6e9 * s, 1.4e9 * s, 0.5e9 * s, 1.15e9 * s, 2.7e9 * s, 0.8e9 * s)]},
        actor="analyst.user")[:2], "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm",
               actor="credit.officer")[:2], "confirm-spread")
    return ref


def rate(ref):
    st, r = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    return must(st, r, f"rate {ref}")


def override(ref, grade, actor, reason="SECTOR_OUTLOOK", note=None):
    body = {"proposedGrade": grade, "reasonCode": reason,
            "note": note or f"{actor} moves the grade of record to {grade}"}
    return call("POST", f"/risk/api/risk/{ref}/rating/override", body, actor=actor)


def worse(grade, n):
    """The grade n notches DOWN the ladder (worse), clamped to the ladder end."""
    return LADDER[min(LADDER.index(grade) + n, len(LADDER) - 1)]


def ladder_notches(frm, to):
    """GradeLadder.downgradeNotches: index(to) - index(from). POSITIVE = DOWNGRADE."""
    return LADDER.index(to) - LADDER.index(frm)


def trail(ref):
    st, t = call("GET", f"/risk/api/risk/{ref}/rating/trail")
    return must(st, t, f"trail {ref}")


def auth_snapshot(ref):
    """The authoritative figures, exactly as the rating of record publishes them."""
    st, r = call("GET", f"/risk/api/risk/{ref}/rating")
    r = must(st, r, f"rating {ref}")
    keys = ["modelGrade", "finalGrade", "pd", "lgd", "ead", "modelScore", "overrideNotches",
            "overrideNotchMovement", "counterpartyRef", "confirmed"]
    return json.dumps({k: r.get(k) for k in keys}, sort_keys=True)


def history_feed(**params):
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
    st, rows = call("GET", "/risk/api/risk/ratings/history" + (f"?{qs}" if qs else ""))
    return must(st, rows, "rating history feed")


def matrix(qs="", actor=REPORT_ACTOR):
    st, m = call("GET", "/portfolio/api/rating-transitions" + qs, actor=actor)
    return must(st, m, "rating-transitions" + qs)


def period_matrix(frm, to, extra="", actor=REPORT_ACTOR):
    st, m = call("GET", f"/portfolio/api/rating-transitions/period?fromDate={frm}&toDate={to}{extra}",
                 actor=actor)
    return must(st, m, f"period matrix {frm}..{to}")


def cell(m, frm, to):
    row = next(r for r in m["rows"] if r["fromGrade"] == frm)
    return next(c for c in row["cells"] if c["toGrade"] == to)


def bucket(m, reason):
    return next((b for b in m["excluded"] if b["reason"] == reason), None)


def grid_fingerprint(m):
    """Everything about a matrix EXCEPT the wall-clock computedAt — for byte-identity checks."""
    return json.dumps({k: v for k, v in m.items() if k != "computedAt"}, sort_keys=True)


def to_dt(s):
    """
    Parse an ISO-8601 instant to an aware datetime. Compared as datetimes, never as strings: the
    number of fractional digits a serialiser emits is not part of the contract, so string equality
    would be asserting the formatter rather than the instant.
    """
    v = str(s).strip().replace("Z", "+00:00")
    if "." in v:
        head, rest = v.split(".", 1)
        frac = "".join(ch for ch in rest if ch.isdigit())[:6]
        tail = rest[len(frac):] if rest[len(frac):].startswith(("+", "-")) else "+00:00"
        v = f"{head}.{frac.ljust(6, '0')}{tail}"
    return datetime.fromisoformat(v)


def grade_as_at(rows, window_open):
    """
    The server's own rule, recomputed here: the toGrade of the last transition STRICTLY BEFORE the
    window open, or None when the application had no grade of record then.
    """
    opened = to_dt(window_open)
    grade = None
    for r in rows:
        if to_dt(r["occurredAt"]) < opened:
            grade = r["toGrade"]
        else:
            break
    return grade


# ============================================================ 1. complete append-only history

print("== 1. rate -> override -> override -> confirm keeps BOTH overrides recoverable ==")
cp1 = new_counterparty("ALPHA")
d1 = new_application(cp1, 800_000_000)
r1 = rate(d1)
g0 = r1["modelGrade"]
check("deal rated at an investment-ish grade with room to move twice",
      LADDER.index(g0) <= 6, g0)
check("the rating row is stamped with the OBLIGOR (counterpartyRef), not just the deal",
      r1.get("counterpartyRef") == cp1["reference"],
      f"{r1.get('counterpartyRef')} vs {cp1['reference']}")
check("a fresh rating has no override movement yet",
      r1.get("overrideNotchMovement") == 0, str(r1.get("overrideNotchMovement")))

g1 = worse(g0, 1)
g2 = worse(g0, 2)

st, ov1 = override(d1, g1, "credit.officer", reason="SECTOR_OUTLOOK", note="first governed downgrade")
ov1 = must(st, ov1, "override #1")
check("override #1 moved the grade of record one notch DOWN",
      ov1["finalGrade"] == g1 and ov1["overriddenBy"] == "credit.officer",
      f"{ov1['finalGrade']} by {ov1.get('overriddenBy')}")
check("override #1 records the movement in the CANONICAL sign (+1 = one notch down)",
      ov1.get("overrideNotchMovement") == ladder_notches(g0, g1),
      f"{ov1.get('overrideNotchMovement')} vs {ladder_notches(g0, g1)}")

rows_after_ov1 = history_feed(application=d1)
check("history rows carry an as-of timestamp (occurredAt)",
      all(r.get("occurredAt") for r in rows_after_ov1), str(rows_after_ov1[-1:]))

# SQLite stores the creation instant TRUNCATED, so two transitions in the same tick can share a
# timestamp. Pausing here guarantees override #2 is strictly later than override #1, which is what
# lets the period matrix below open a window BETWEEN them and see a real intra-window migration.
time.sleep(1.2)

st, ov2 = override(d1, g2, "credit.committee", reason="MANAGEMENT_QUALITY",
                   note="second governed downgrade")
ov2 = must(st, ov2, "override #2")
check("override #2 moved the grade of record a further notch DOWN",
      ov2["finalGrade"] == g2 and ov2["overriddenBy"] == "credit.committee",
      f"{ov2['finalGrade']} by {ov2.get('overriddenBy')}")
check("override #2's movement is measured from the PRIOR GRADE OF RECORD, not the model grade",
      ov2.get("overrideNotchMovement") == ladder_notches(g1, g2) == 1,
      f"movement={ov2.get('overrideNotchMovement')} expected={ladder_notches(g1, g2)}")

# SoD: the actor who overrode cannot confirm; a distinct authority does.
st, _ = call("POST", f"/risk/api/risk/{d1}/rating/confirm", actor="credit.committee")
check("SoD: the overriding actor cannot confirm their own override (403)", st == 403, f"{st}")
st, cf1 = call("POST", f"/risk/api/risk/{d1}/rating/confirm", actor="cro")
cf1 = must(st, cf1, "confirm d1")
check("a distinct authority confirms the grade of record", cf1["confirmed"] is True, str(cf1))

# ---- the mutable row remembers only the LAST override; the history table remembers both ----
check("the MUTABLE rating row retains only the last override (this is the bug being fixed)",
      cf1["finalGrade"] == g2 and cf1["overriddenBy"] == "credit.committee"
      and cf1["reasonCode"] == "MANAGEMENT_QUALITY",
      json.dumps({k: cf1.get(k) for k in ("finalGrade", "overriddenBy", "reasonCode")}))

t1 = trail(d1)
check("the trail is backed by the APPEND-ONLY history table, not reconstructed from audit events",
      t1.get("basis") == "RATING_HISTORY", str(t1.get("basis")))
check("the trail names the obligor", t1.get("counterpartyRef") == cp1["reference"],
      str(t1.get("counterpartyRef")))
entries = t1.get("entries", [])
check("the trail is time-ordered, oldest first",
      [_at(e["at"]) for e in entries] == sorted(_at(e["at"]) for e in entries),
      str([e.get("at") for e in entries]))

hist = [e for e in entries if e.get("source") == "RATING_HISTORY"]
check("one immutable history step per grade-affecting transition (proposed + 2 overrides + confirm)",
      t1.get("historyRows") == 4 and len(hist) == 4,
      f"historyRows={t1.get('historyRows')} steps={len(hist)}")

overrides = [e for e in hist if e["event"] == "OVERRIDDEN"]
check("BOTH overrides survive in the history (impossible before this change)",
      len(overrides) == 2, f"{len(overrides)} override steps")
if len(overrides) == 2:
    first, second = overrides[0], overrides[1]
    check("override #1 is still FULLY recoverable: from->to grades, reason and named actor",
          first["fromGrade"] == g0 and first["toGrade"] == g1
          and first["reasonCode"] == "SECTOR_OUTLOOK" and first["actor"] == "credit.officer"
          and first["actorType"] == "HUMAN",
          json.dumps(first))
    check("override #2 chains off override #1's grade of record",
          second["fromGrade"] == g1 and second["toGrade"] == g2
          and second["reasonCode"] == "MANAGEMENT_QUALITY"
          and second["actor"] == "credit.committee",
          json.dumps(second))
    check("the two overrides are distinct rows, not one overwritten row",
          first["at"] <= second["at"] and first["actor"] != second["actor"],
          f"{first['at']} / {second['at']}")

proposed = [e for e in hist if e["event"] == "PROPOSED"]
check("the deterministic scoring run is recorded as a SYSTEM transition carrying its PD",
      len(proposed) == 1 and proposed[0]["actorType"] == "SYSTEM"
      and proposed[0]["toGrade"] == g0 and proposed[0]["pd"] is not None,
      json.dumps(proposed[0]) if proposed else "no PROPOSED step")
confirmed = [e for e in hist if e["event"] == "CONFIRMED"]
check("the confirm gate is recorded, names the human, and moves NO grade (0 notches)",
      len(confirmed) == 1 and confirmed[0]["actorType"] == "HUMAN"
      and confirmed[0]["toGrade"] == g2 and confirmed[0]["notches"] == 0,
      json.dumps(confirmed[0]) if confirmed else "no CONFIRMED step")

# The window boundary used in §4b: the instant of override #2, taken from the SERVER's own row, so
# override #1 is strictly before it and override #2 is inside the window.
rows_d1 = history_feed(application=d1)
ov_rows = [r for r in rows_d1 if r["event"] == "OVERRIDDEN"]
check("the history feed exposes both overrides with their own as-of instants",
      len(ov_rows) == 2 and to_dt(ov_rows[0]["occurredAt"]) < to_dt(ov_rows[1]["occurredAt"]),
      str([r.get("occurredAt") for r in ov_rows]))
between = ov_rows[1]["occurredAt"]
check("the recomputed grade of record as at that instant is override #1's grade (server rule)",
      grade_as_at(rows_d1, between) == g1, f"{grade_as_at(rows_d1, between)} vs {g1}")


# ============================================================ 2. the notch SIGN convention

print("\n== 2. Notch sign matches GradeLadder: + = DOWNGRADE, - = UPGRADE ==")
check("known DOWNGRADE is POSITIVE in the history (GradeLadder convention)",
      all(e["notches"] == ladder_notches(e["fromGrade"], e["toGrade"]) and e["notches"] > 0
          for e in overrides),
      str([(e["fromGrade"], e["toGrade"], e["notches"]) for e in overrides]))

# A genuine UPGRADE: drive a second deal DOWN two notches, then back UP one.
cp2 = new_counterparty("BRAVO")
d2 = new_application(cp2, 750_000_000)
r2 = rate(d2)
h0 = r2["modelGrade"]
h2 = worse(h0, 2)
h1 = worse(h0, 1)
must(*override(d2, h2, "credit.committee")[:2], "d2 down 2")
st, up = override(d2, h1, "credit.officer", reason="COLLATERAL_STRENGTH", note="partial recovery")
up = must(st, up, "d2 up 1")
check("the upgrade moved the grade of record back UP one notch", up["finalGrade"] == h1,
      up.get("finalGrade"))
check("known UPGRADE is NEGATIVE in the canonical convention",
      up.get("overrideNotchMovement") == ladder_notches(h2, h1) == -1,
      f"{up.get('overrideNotchMovement')} vs {ladder_notches(h2, h1)}")

t2 = trail(d2)
ups = [e for e in t2["entries"]
       if e.get("source") == "RATING_HISTORY" and e["event"] == "OVERRIDDEN"
       and e["fromGrade"] == h2 and e["toGrade"] == h1]
check("the trail publishes the upgrade as a NEGATIVE notch movement",
      len(ups) == 1 and ups[0]["notches"] == -1,
      str([(e["fromGrade"], e["toGrade"], e["notches"]) for e in ups]))
bad_signs = [e for e in (t1["entries"] + t2["entries"])
             if e.get("notches") is not None and e.get("fromGrade") and e.get("toGrade")
             and e["notches"] != ladder_notches(e["fromGrade"], e["toGrade"])]
check("EVERY trail notch equals index(to) - index(from) on the master ladder",
      not bad_signs, str(bad_signs))

# The LEGACY field is documented as the inverse and model-relative — assert exactly that, so a
# future re-signing of it cannot pass silently.
check("the legacy overrideNotches keeps its documented (inverted, model-relative) meaning",
      up.get("overrideNotches") == LADDER.index(h0) - LADDER.index(h1)
      and up.get("overrideNotches") == -1 * ladder_notches(h0, h1),
      f"legacy={up.get('overrideNotches')} model={h0} final={h1}")


# ============================================================ 3. obligor-level trail

print("\n== 3. Obligor-level trail spans MORE THAN ONE application of one counterparty ==")
cp3 = new_counterparty("CHARLIE")
d3a = new_application(cp3, 620_000_000)
d3b = new_application(cp3, 480_000_000)
ra = rate(d3a)
rb = rate(d3b)
ga = ra["modelGrade"]
must(*override(d3a, worse(ga, 1), "credit.officer")[:2], "override d3a")

st, ot = call("GET", f"/risk/api/risk/counterparties/{cp3['reference']}/rating/trail")
ot = must(st, ot, "obligor trail")
check("the obligor trail is keyed on the counterparty reference",
      ot.get("counterpartyRef") == cp3["reference"], str(ot.get("counterpartyRef")))
check("the obligor trail spans BOTH applications of the obligor",
      set(ot.get("applications", [])) >= {d3a, d3b},
      f"{ot.get('applications')} vs {[d3a, d3b]}")
check("every obligor-trail entry names the application it belongs to",
      ot["entries"] and all(e.get("applicationReference") in (d3a, d3b) for e in ot["entries"]),
      str({e.get("applicationReference") for e in ot["entries"]}))
check("the obligor trail is one time-ordered sequence across the deals",
      [_at(e["at"]) for e in ot["entries"]] == sorted(_at(e["at"]) for e in ot["entries"]),
      str([e.get("at") for e in ot["entries"]]))
check("entryCount matches the entries returned",
      ot.get("entryCount") == len(ot.get("entries", [])),
      f"{ot.get('entryCount')} vs {len(ot.get('entries', []))}")
st, _ = call("GET", "/risk/api/risk/counterparties/CP-NOPE-9999/rating/trail")
check("an obligor with no rating history is a 404, never an empty success", st == 404, f"{st}")


# ============================================================ 4. period-over-period matrix

print("\n== 4. PERIOD_OVER_PERIOD matrix over the dated append-only history ==")
today = datetime.now(timezone.utc).date()
# A bound two days ahead is safely after every transition this suite wrote, even across a UTC
# midnight rollover mid-run.
future = (today + timedelta(days=2)).isoformat()

# --- 4a. a window opening AFTER every transition: nothing moved inside it, so every rated deal
#         sits on the DIAGONAL at the grade it already held. This is the reconciliation case.
feed_before = history_feed()
pm_flat = period_matrix(future, future)
feed_after = history_feed()
check("no concurrent writer during the reconciliation (the feed is stable)",
      len(feed_before) == len(feed_after), f"{len(feed_before)} -> {len(feed_after)}")

check("the period matrix declares the PERIOD_OVER_PERIOD basis, never the old one",
      pm_flat.get("basis") == "PERIOD_OVER_PERIOD", str(pm_flat.get("basis")))
check("the period matrix echoes the RESOLVED inclusive window it applied",
      bool(pm_flat.get("windowOpen")) and bool(pm_flat.get("windowClose"))
      and pm_flat["windowOpen"].startswith(future) and pm_flat["windowClose"].startswith(future),
      f"{pm_flat.get('windowOpen')} .. {pm_flat.get('windowClose')}")
check("the period matrix states its population is the RATED book, not the booked exposure book",
      "rating history" in pm_flat.get("population", "").lower()
      and "not the booked exposure book" in pm_flat.get("population", "").lower(),
      pm_flat.get("population", "")[:160])
check("the period note says explicitly that it IS period-over-period",
      "period-over-period" in pm_flat.get("note", "").lower(), pm_flat.get("note", "")[:120])

check("period axes ARE the master ladder, in ladder order", pm_flat.get("grades") == LADDER,
      str(pm_flat.get("grades")))
check("period axes are NOT the alphabetical ordering",
      pm_flat.get("grades") != sorted(LADDER), str(pm_flat.get("grades")))
check("period row axis is ladder-ordered and complete",
      [r["fromGrade"] for r in pm_flat["rows"]] == LADDER,
      str([r["fromGrade"] for r in pm_flat["rows"]]))
bad = [r["fromGrade"] for r in pm_flat["rows"] if [c["toGrade"] for c in r["cells"]] != LADDER]
check("every period row's cell vector is ladder-ordered across the columns", not bad, str(bad))
check("period column totals are ladder-ordered and complete",
      [t["grade"] for t in pm_flat["columnTotals"]] == LADDER,
      str([t["grade"] for t in pm_flat["columnTotals"]]))
check("period cell notch distance is index(to) - index(from), same as GradeLadder",
      cell(pm_flat, "AAA", "B")["notches"] == ladder_notches("AAA", "B") == 5
      and cell(pm_flat, "B", "AAA")["notches"] == ladder_notches("B", "AAA") == -5,
      f"AAA->B={cell(pm_flat, 'AAA', 'B')['notches']} B->AAA={cell(pm_flat, 'B', 'AAA')['notches']}")

# Recompute the whole grid independently, in Python, from the SAME append-only history rows.
last_by_app = {}
for row in feed_before:
    last_by_app[row["applicationReference"]] = row
expected_flat = {}
for app, row in last_by_app.items():
    g = row["toGrade"]
    if g in LADDER:
        expected_flat[(g, g)] = expected_flat.get((g, g), 0) + 1
actual_flat = {(c["fromGrade"], c["toGrade"]): c["count"]
               for r in pm_flat["rows"] for c in r["cells"] if c["count"]}
check("the period grid RECONCILES cell-for-cell to the append-only history rows",
      actual_flat == expected_flat,
      f"actual={sorted(actual_flat.items())} expected={sorted(expected_flat.items())}")
check("a window with no activity puts every rated deal on the DIAGONAL",
      pm_flat["notchSummary"]["downgradedCount"] == 0
      and pm_flat["notchSummary"]["upgradedCount"] == 0
      and pm_flat["notchSummary"]["stableCount"] == pm_flat["totalCount"],
      json.dumps(pm_flat["notchSummary"]))
check("nothing is excluded when every deal already had a grade at the window open",
      bucket(pm_flat, "NOT_RATED_AT_WINDOW_OPEN")["count"] == 0
      and bucket(pm_flat, "OFF_LADDER_GRADE")["count"] == 0,
      json.dumps(pm_flat["excluded"]))
check("period reconciliation identity: scanned == gridded + excluded",
      pm_flat["scannedCount"] == pm_flat["totalCount"] + pm_flat["excludedCount"],
      f"{pm_flat['scannedCount']} != {pm_flat['totalCount']} + {pm_flat['excludedCount']}")
bad_rates = [r["fromGrade"] for r in pm_flat["rows"]
             if abs(sum(c["rate"] for c in r["cells"]) - (1.0 if r["totalCount"] else 0.0)) > 1e-6]
check("period migration rates are ROW-NORMALISED (sum 1.0 per populated row, 0 for empty)",
      not bad_rates, str(bad_rates))

# --- 4b. a window that OPENS between override #1 and override #2 on deal d1: a genuine
#         intra-window migration, off the diagonal.
pm_mig = period_matrix(between, future)
mig_cell = cell(pm_mig, g1, g2)
check("a transition INSIDE the window lands OFF-DIAGONAL at the real movement",
      mig_cell["count"] >= 1 and mig_cell["notches"] == ladder_notches(g1, g2) == 1,
      f"{g1}->{g2} count={mig_cell['count']} notches={mig_cell['notches']}")
check("the intra-window migration is counted as a DOWNGRADE (positive notches)",
      pm_mig["notchSummary"]["downgradedCount"] >= 1
      and pm_mig["notchSummary"]["maxDowngradeNotches"] >= 1,
      json.dumps(pm_mig["notchSummary"]))
check("a sub-day ISO instant bound is honoured as given, not widened to a whole day",
      to_dt(pm_mig["windowOpen"]) == to_dt(between),
      f"{pm_mig.get('windowOpen')} vs {between}")
check("the two windows are genuinely different populations (the window is real, not decorative)",
      pm_mig["scannedCount"] != pm_flat["scannedCount"]
      or pm_mig["totalCount"] != pm_flat["totalCount"],
      f"mig scanned={pm_mig['scannedCount']}/{pm_mig['totalCount']} "
      f"flat={pm_flat['scannedCount']}/{pm_flat['totalCount']}")

# --- 4c. a window that OPENS BEFORE every deal this suite created: they have no opening grade,
#         so they are reported in the labelled bucket instead of being faked onto the diagonal.
pm_open = period_matrix(today.isoformat(), future)
not_rated = bucket(pm_open, "NOT_RATED_AT_WINDOW_OPEN")
check("a deal first rated INSIDE the window is reported in the labelled bucket, never diagonalised",
      not_rated is not None and not_rated["count"] >= 4,
      json.dumps(pm_open["excluded"]))
check("the bucket is labelled in prose, not just coded",
      "window open" in (not_rated or {}).get("label", "").lower(),
      (not_rated or {}).get("label"))
check("reconciliation identity still holds with a populated excluded bucket",
      pm_open["scannedCount"] == pm_open["totalCount"] + pm_open["excludedCount"],
      f"{pm_open['scannedCount']} != {pm_open['totalCount']} + {pm_open['excludedCount']}")

# --- 4d. governance + input validation on the new route
st, _ = call("GET", f"/portfolio/api/rating-transitions/period?fromDate={future}&toDate={future}",
             actor=None)
check("period matrix: blank X-Actor -> 403 (no default principal)", st == 403, f"{st}")
st, _ = call("GET", f"/portfolio/api/rating-transitions/period?fromDate={future}&toDate={future}",
             actor="treasury.user")
check("period matrix: an actor without a report-run role -> 403", st == 403, f"{st}")
st, _ = call("GET", f"/portfolio/api/rating-transitions/period?fromDate={future}",
             actor=REPORT_ACTOR)
check("period matrix: a missing bound -> 4xx, never a silent whole-history window",
      400 <= st < 500, f"{st}")
st, b = call("GET", f"/portfolio/api/rating-transitions/period?fromDate={future}&toDate="
                    f"{today.isoformat()}", actor=REPORT_ACTOR)
check("period matrix: toDate before fromDate -> 400", st == 400, f"{st} {b}")
st, b = call("GET", "/portfolio/api/rating-transitions/period?fromDate=not-a-date&toDate="
                    f"{future}", actor=REPORT_ACTOR)
check("period matrix: a malformed bound -> 400 (never a defaulted window)", st == 400, f"{st} {b}")

# --- 4e. the segment filter scopes the period grid deterministically
pm_seg = period_matrix(future, future, extra="&segment=MID_CORPORATE")
check("the period grid is scoped by segment (a subset of the whole book, still square)",
      pm_seg["scannedCount"] <= pm_flat["scannedCount"]
      and pm_seg["grades"] == LADDER and len(pm_seg["rows"]) == len(LADDER)
      and pm_seg["segment"] == "MID_CORPORATE",
      f"{pm_seg['scannedCount']} vs {pm_flat['scannedCount']}")
pm_none = period_matrix(future, future, extra="&segment=NO_SUCH_SEGMENT")
check("an unmatched filter yields an EMPTY-but-square period matrix with zero rates",
      pm_none["scannedCount"] == 0 and pm_none["totalCount"] == 0
      and pm_none["grades"] == LADDER and len(pm_none["rows"]) == len(LADDER)
      and all(c["rate"] == 0 and c["exposureRate"] == 0
              for r in pm_none["rows"] for c in r["cells"])
      and pm_none["stableShare"] == 0,
      json.dumps({k: pm_none.get(k) for k in ("scannedCount", "totalCount", "stableShare")}))


# ============================================================ 5. the OLD basis is UNCHANGED

print("\n== 5. ORIGINATION_TO_CURRENT is unchanged and refuses to be reinterpreted ==")
oc1 = matrix()
check("the booked-book matrix still declares ORIGINATION_TO_CURRENT",
      oc1.get("basis") == "ORIGINATION_TO_CURRENT", str(oc1.get("basis")))
check("it still states it is NOT a period-over-period matrix",
      "not a period-over-period" in oc1.get("note", "").lower(), oc1.get("note", "")[:140])
check("it still states the BOOKED-exposure population",
      "booked exposures" in oc1.get("population", "").lower(), oc1.get("population", "")[:120])
check("it carries NO window (the exposure row has no as-of dating)",
      oc1.get("windowOpen") is None and oc1.get("windowClose") is None,
      f"{oc1.get('windowOpen')} / {oc1.get('windowClose')}")
# The book-currency round added a third, always-present excluded bucket: exposures with no governed FX rate
# into the matrix currency (NO_GOVERNED_FX_RATE). The two grading buckets are unchanged.
check("its axes are still ladder-ordered and its excluded buckets are the two grading ones plus NO_GOVERNED_FX_RATE",
      oc1["grades"] == LADDER
      and {b["reason"] for b in oc1["excluded"]} == {"NO_ORIGINATION_GRADE", "OFF_LADDER_GRADE", "NO_GOVERNED_FX_RATE"},
      str([b["reason"] for b in oc1["excluded"]]))
oc2 = matrix()
check("the booked-book grid is byte-identical across runs (a read never moves the book)",
      grid_fingerprint(oc1) == grid_fingerprint(oc2), "grid drifted between two reads")

st, b = call("GET", f"/portfolio/api/rating-transitions?fromDate={today.isoformat()}",
             actor=REPORT_ACTOR)
check("the old route REFUSES a date rather than silently reinterpreting its basis (400)",
      st == 400 and "period" in json.dumps(b or {}).lower(), f"{st} {b}")
st, _ = call("GET", "/portfolio/api/rating-transitions", actor=None)
check("the old route still requires a named actor (403)", st == 403, f"{st}")

st, recent = call("GET", "/portfolio/api/audit", actor=REPORT_ACTOR)
recent = must(st, recent, "portfolio audit")
tm_events = [e for e in recent if e.get("eventType") == "RATING_TRANSITION_MATRIX_COMPUTED"]
check("both bases stamp the deterministic SYSTEM audit event",
      tm_events and all(e["actorType"] == "SYSTEM" for e in tm_events[:8]),
      str({e["actorType"] for e in tm_events[:8]}))
check("the audit detail names the BASIS, so the two runs are distinguishable in the trail",
      {"PERIOD_OVER_PERIOD", "ORIGINATION_TO_CURRENT"}
      <= {(e.get("detail") or {}).get("basis") for e in tm_events[:12]},
      str([(e.get("detail") or {}).get("basis") for e in tm_events[:12]]))
check("the audit detail records the REAL requesting actor",
      any((e.get("detail") or {}).get("actor") == REPORT_ACTOR for e in tm_events[:12]),
      str([(e.get("detail") or {}).get("actor") for e in tm_events[:6]]))


# ============================================================ 6. THE INVARIANT

print("\n== 6. THE INVARIANT: every read leaves the authoritative rating byte-identical ==")
before = {ref: auth_snapshot(ref) for ref in (d1, d2, d3a, d3b)}
st, audit_before = call("GET", f"/risk/api/audit/subject?type=Application&id={d1}")
audit_before = must(st, audit_before, "risk audit before")

for _ in range(2):
    trail(d1)
    trail(d2)
    call("GET", f"/risk/api/risk/counterparties/{cp3['reference']}/rating/trail")
    history_feed()
    history_feed(application=d1)
    history_feed(counterparty=cp3["reference"])
    period_matrix(future, future)
    period_matrix(between, future)
    matrix()

after = {ref: auth_snapshot(ref) for ref in (d1, d2, d3a, d3b)}
check("finalGrade / modelGrade / PD / LGD / EAD / notches are byte-identical after every read",
      before == after,
      json.dumps({r: {"before": before[r], "after": after[r]}
                  for r in before if before[r] != after[r]}))

st, audit_after = call("GET", f"/risk/api/audit/subject?type=Application&id={d1}")
audit_after = must(st, audit_after, "risk audit after")
check("a trail / history read stamps NO audit event on risk-service",
      len(audit_after) == len(audit_before),
      f"{len(audit_before)} -> {len(audit_after)}")

# The history table itself is append-only: repeated reads never add, change or drop a row.
h_before = copy.deepcopy(history_feed(application=d1))
h_after = history_feed(application=d1)
check("the append-only history is immutable across reads (same rows, same ids, same order)",
      json.dumps(h_before, sort_keys=True) == json.dumps(h_after, sort_keys=True),
      "history rows drifted between two reads")
check("every history row of the deal is still present after all the reads",
      len(h_after) == 4, f"{len(h_after)} rows")


print(f"\n== rating history / notch-sign e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
