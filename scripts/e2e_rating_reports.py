#!/usr/bin/env python3
"""
Rating reports + rating trail e2e.

WHAT THIS PROVES
----------------
 1. RATING TRAIL — GET /risk/api/risk/{ref}/rating/trail returns a time-ordered trail for a deal
    that was scored, overridden and confirmed, merging the accumulated `ratings` rows (scoring
    runs) with the APPEND-ONLY grade audit events (RATING_PROPOSED / RATING_OVERRIDDEN /
    RATING_CONFIRMED). from->to grades, the signed notch movement, the reason code and the named
    actor are all present — the override history survives even though the rating ROW is updated
    in place.
 2. originationGrade is now a reportable DIMENSION of EXPOSURE_BOOK, so an
    origination->current migration view is pure config (a REPORT_DEFINITION), no code branch.
    Nulls (rows booked before the column existed) group as an explicit sentinel, never a blank.
 3. Every seeded rating REPORT_DEFINITION executes by key on the deterministic ReportEngine and
    RECONCILES to an authoritative source: the grade distribution equals
    /portfolio/api/mis/composition byGrade, the migration totals equal the book's deal count and
    total EAD, and the model-vs-final comparison equals /risk/api/risk/ratings/book.
 4. RBAC + SoD: REPORT_DEFINE is enforced on the define path (an actor who may RUN a report is
    NOT thereby allowed to AUTHOR one), and a maker cannot approve their own REPORT_DEFINITION.
 5. THE INVARIANT — the authoritative finalGrade / PD (and the MIS book totals) are BYTE-IDENTICAL
    before and after every report run and every trail read, and reading the trail stamps no audit
    event. Reporting observes the book; it never moves a figure.

Runs against the gateway (default :8080; override with HELIX_GATEWAY).
"""
import json
import os
import sys
import urllib.error
import urllib.request

# Import the seeder (same directory) regardless of the process CWD.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seed_rating_reports as seed  # noqa: E402

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0

# The internal master scale, best to worst (risk-service MasterScale.GRADES).
GRADES = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
REASON_CODE = "SECTOR_OUTLOOK"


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
    except urllib.error.URLError as e:
        return 0, {"message": str(e.reason)}


# ---- committee-aware decide (P0-3a) -------------------------------------------------------------
# A CREDIT_COMMITTEE / BOARD_COMMITTEE route is a COMMITTEE: it is decided by a quorum of distinct
# members, the router excluded (the engine's gate refuses the router's vote). A single-signatory tier
# (RM_HEAD / CREDIT_OFFICER) keeps its one named decider. Members are cro first (then credit.committee
# on a CREDIT_COMMITTEE tier); any further member is whichever seeded identity ACTOR_ROLE says holds
# the rank at run time, with demo.user only as the last resort (owner decision (h)7 is open).
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


def committee_members(authority, router, quorum):
    """`quorum` distinct seeded members holding `authority`'s rank, never the router."""
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide_routed(ref, body, single_actor):
    """Decide a routed deal the way its routing requires: one named decider on a single-signatory
    tier, else one vote from each of `quorumRequired` distinct eligible members until DECIDED.
    Returns (status, last decision body) like call()."""
    st, d = call("GET", f"/decision/api/decisions/{ref}", actor="rm.user")
    body = dict(body)
    if isinstance(d, dict) and d.get("requiredAuthority") and not body.get("role"):
        body["role"] = d["requiredAuthority"]   # DecisionRequest's role is @NotBlank: the authority the route requires
    if st != 200 or not isinstance(d, dict) or not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=single_actor)
    out = d
    for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out



def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def assert_status_never_typed():
    """P0-1e: this suite never TYPES the application status — past PRICING it is derived from the decision of
    record. A status PATCH reintroduced here would be a refused or same-value write that hides whether the
    lifecycle derived the status, so the suite's own source is checked for one."""
    import re as _re_p
    with open(__file__, encoding="utf-8") as fh:
        src = fh.read()
    hits = _re_p.findall(r'"PATCH",\s*f"/origination/api/applications/\{[^}]+\}/status"', src)
    check("P0-1e: the suite sends no application-status PATCH (the status is derived, never typed)",
          not hits, f"{len(hits)} status PATCH call(s) in {__file__}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


# The application status past PRICING is DERIVED from the decision of record (LIFECYCLE-PLAN §3): the newest
# binding DECIDED row gives APPROVED / CONDITIONALLY_APPROVED / DECLINED, else a pending route gives
# PENDING_APPROVAL, else a REFER gives RETURNED. Nothing types it. This suite's tolerant route + decide used to be
# followed by a PATCH to APPROVED — a refused or same-value no-op since the lifecycle round (P0-1e); the deal's
# booking never depended on it. Instead, assert the derived truth origination states, against the decision of
# record read independently from decision-service: whatever that decision is, the status is the one it gives,
# on a LIFECYCLE basis naming that decision, in sync.
_OUTCOME_STATUS = {"APPROVE": "APPROVED", "CONDITIONAL_APPROVE": "CONDITIONALLY_APPROVED", "DECLINE": "DECLINED",
                   "REFER": "RETURNED"}


def decide_outcome(ref, st, out):
    """The suite's APPROVE decide either lands (asserted DECIDED APPROVE — the derived status is then APPROVED) or is
    refused by a DoA tier the suite's decider does not hold; a refusal is stated, never silently absorbed."""
    if st == 200 and isinstance(out, dict) and out.get("status") == "DECIDED":
        check(f"{ref}: the APPROVE decide is recorded (DECIDED APPROVE), so the deal is sanctioned, not left pending",
              out.get("outcome") == "APPROVE", str({k: out.get(k) for k in ("id", "status", "outcome", "decidedBy")}))
    else:
        msg = out.get("message") if isinstance(out, dict) else out
        print(f"  NOTE  {ref}: the APPROVE decide was refused ({st}: {str(msg)[:200]}) — this quantum routes to an "
              f"authority the suite's decider does not hold; the status assertion follows the decision that stands")


def assert_lifecycle_truth(ref):
    st, d = call("GET", f"/decision/api/decisions/{ref}", actor="rm.user")
    d = d if st == 200 and isinstance(d, dict) else {}
    expected = ("PENDING_APPROVAL" if d.get("status") == "PENDING_APPROVAL"
                else _OUTCOME_STATUS.get(str(d.get("outcome"))) if d.get("status") == "DECIDED" else None)
    st2, lv = call("GET", f"/origination/api/applications/{ref}/lifecycle", actor="rm.user")
    lv = lv if isinstance(lv, dict) else {}
    check(f"{ref}: the status is DERIVED from decision #{d.get('id')} ({d.get('status')} {d.get('outcome')}) "
          f"-> {expected}, statusBasis LIFECYCLE, inSync",
          st == 200 and expected is not None and st2 == 200
          and lv.get("status") == expected and lv.get("derivedStatus") == expected
          and lv.get("statusBasis") == "LIFECYCLE" and lv.get("inSync") is True
          and d.get("id") is not None and lv.get("statusDecisionId") == d.get("id"),
          f"decision {st} {d.get('status')}/{d.get('outcome')}; lifecycle {st2} "
          + str({k: lv.get(k) for k in ("status", "derivedStatus", "statusBasis", "inSync",
                                       "statusDecisionId", "derivation", "derivationReason")}))


def ts_key(v):
    """Comparable sort key for an `at` timestamp.

    Jackson may emit an epoch number or an ISO-8601 string, and ISO_INSTANT OMITS the fractional
    part when the nanos are zero — so a raw string compare is wrong ('.' 0x2E sorts before 'Z'
    0x5A). Normalise to a fixed-width fraction before comparing.
    """
    if isinstance(v, (int, float)):
        return (0, float(v), "")
    s = str(v).strip()
    for cut in ("Z", "z", "+"):
        idx = s.find(cut, 10)
        if idx > 0:
            s = s[:idx]
            break
    head, _, frac = s.partition(".")
    return (1, 0.0, head + "." + (frac + "000000000")[:9])


def one_notch_worse(grade):
    """A 1-notch move that is always legal for a CREDIT_OFFICER (limit 2 notches)."""
    i = GRADES.index(grade)
    return GRADES[i + 1] if i + 1 < len(GRADES) else GRADES[i - 1]


def spread_line(v):
    return {"value": v, "sourceDocument": "rating-reports.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def period(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": spread_line(rev), "COGS": spread_line(cogs),
        "OPERATING_EXPENSES": spread_line(opex), "DEPRECIATION": spread_line(rev * 0.04),
        "INTEREST_EXPENSE": spread_line(intexp), "TAX": spread_line(rev * 0.025),
        "TOTAL_ASSETS": spread_line(ta), "CURRENT_ASSETS": spread_line(ca),
        "CASH": spread_line(cash), "CURRENT_LIABILITIES": spread_line(cl),
        "SHORT_TERM_DEBT": spread_line(std), "LONG_TERM_DEBT": spread_line(ltd),
        "CURRENT_PORTION_LTD": spread_line(std * 0.4), "NET_WORTH": spread_line(nw),
        "CFO": spread_line(cfo)}}


def drive_book(cp_name, reg, amount, tenor, segment="MID_CORPORATE"):
    """Counterparty -> deal -> spread -> rate -> confirm -> capital -> price -> decide -> book."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": cp_name, "legalForm": "PUBLIC_LTD",
        "registrationNo": reg, "jurisdiction": "IN-RBI",
        "segment": segment, "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI",
        "segment": segment, "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": tenor, "purpose": "Working capital",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.2,
        "secured": True}, actor="rm.user")
    app = must(st, app, "application")
    ref = app["reference"]

    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        period("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         "spread confirm")
    st, rating = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    rating = must(st, rating, "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro"), "rating confirm")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="risk.officer"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    # Route + decide keep the lifecycle realistic but are NOT preconditions of anything asserted
    # here (booking needs a rating, not a decision), so a DoA tier that routes this quantum to a
    # higher authority must not fail the suite — same treatment as e2e_reporting.
    # The decide is committee-aware: a committee-class route is decided by a quorum of distinct members.
    call("POST", f"/decision/api/decisions/{ref}/route", actor="rm.user")
    dst, dout = decide_routed(ref, {"outcome": "APPROVE", "rationale": "Strong cover; standard conditions",
                                    "conditions": ["Maintain DSCR >= 1.25x"]}, "credit.officer")
    decide_outcome(ref, dst, dout)
    # No status PATCH (P0-1e): the status is whatever the decision of record gives. The decide now names the
    # route's required authority, so on a tier the suite's decider holds it is DECIDED APPROVE (asserted in
    # decide_outcome) and the derived status is APPROVED; a higher tier refuses it LOUDLY (a NOTE naming the
    # refusal) and the status assertion follows the decision that stands.
    assert_lifecycle_truth(ref)
    st, exposure = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
                        {"daysPastDue": 0}, actor="credit.ops")
    exposure = must(st, exposure, "register")
    return ref, rating, exposure


# ============================================================ 0. seed (idempotent)
print("== 0. Seed the rating REPORT_DEFINITION masters (config-as-data) ==")
st, _probe = call("GET", "/config/api/masters/REPORT_DEFINITION")
must(st, _probe, "gateway reachable (REPORT_DEFINITION masters)")
stats = seed.run_seed(GW, verbose=True)
check("seed completed with no errors", not stats.errors, str(stats.errors[:3]))
check("every rating report definition is present",
      (stats.created + stats.skipped) == len(seed.REPORTS),
      f"created={stats.created} skipped={stats.skipped}")


# ============================================================ 1. a rated, overridden, re-booked deal
print("\n== 1. Drive a deal through score -> confirm -> book -> override -> confirm -> re-book ==")
ref, first_rating, first_exposure = drive_book("Rating Reports Alpha Ltd", "RRPTA", 180_000_000, 60)
model_grade = first_rating["modelGrade"]
check("first booking snapshots the origination grade",
      first_exposure.get("originationGrade") == model_grade,
      f"originationGrade={first_exposure.get('originationGrade')} modelGrade={model_grade}")

proposed = one_notch_worse(model_grade)
st, overridden = call("POST", f"/risk/api/risk/{ref}/rating/override",
                      {"proposedGrade": proposed, "reasonCode": REASON_CODE,
                       "note": "Sector outlook deteriorated post-sanction"},
                      actor="credit.officer")
overridden = must(st, overridden, "override")
check("override moved the FINAL grade only (model grade untouched)",
      overridden["finalGrade"] == proposed and overridden["modelGrade"] == model_grade,
      f"model={overridden['modelGrade']} final={overridden['finalGrade']}")
must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro"), "confirm override")
st, rebooked = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
                    {"daysPastDue": 0}, actor="credit.ops")
rebooked = must(st, rebooked, "re-register")
check("re-booking moves the current grade but PRESERVES the origination grade",
      rebooked.get("finalGrade") == proposed and rebooked.get("originationGrade") == model_grade,
      f"origination={rebooked.get('originationGrade')} final={rebooked.get('finalGrade')}")

# A second, plain deal so the reports have more than one grade bucket.
ref2, rating2, _ = drive_book("Rating Reports Bravo Ltd", "RRPTB", 95_000_000, 48, "SME")
assert_status_never_typed()

# ---- authoritative snapshot taken AFTER every write, BEFORE any report/trail read ----
st, auth_before = call("GET", f"/risk/api/risk/{ref}/rating")
auth_before = must(st, auth_before, "authoritative rating")
AUTH_KEYS = ["modelGrade", "finalGrade", "pd", "lgd", "ead", "modelScore", "overrideNotches"]
auth_before_json = json.dumps({k: auth_before.get(k) for k in AUTH_KEYS}, sort_keys=True)
st, mis_before = call("GET", "/portfolio/api/mis/composition")
mis_before = must(st, mis_before, "mis composition")
mis_before_json = json.dumps({"totalEad": mis_before["totalEad"],
                              "byGrade": mis_before["byGrade"]}, sort_keys=True)
# The ReportEngine's SUM(ead) adds each grade's exposures in their own currencies, unconverted (the
# self-service engine has no currency rule yet; recorded as open). The MIS composition now states byGrade /
# totalEad as ONE figure in its reporting currency at limit-service's governed FX and keeps the per-currency
# truth in byGradeCurrency. So the report reconciles to that per-currency truth, summed the same unconverted
# way the report sums it, never to the converted figure.
MIS_RAW_BY_GRADE = {g: sum((m or {}).values()) for g, m in (mis_before.get("byGradeCurrency") or {}).items()}
MIS_RAW_TOTAL = sum((mis_before.get("eadByCurrency") or {}).values())
st, audit_before = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
audit_before = must(st, audit_before, "risk audit for subject")


# ============================================================ 2. the rating trail
print("\n== 2. Rating trail: scoring runs merged with the append-only grade events ==")
st, trail = call("GET", f"/risk/api/risk/{ref}/rating/trail")
trail = must(st, trail, "rating trail")
entries = trail.get("entries", [])
check("trail returns entries", len(entries) >= 4, f"{len(entries)} entries")
check("trail is time-ordered (oldest first)",
      [ts_key(e["at"]) for e in entries] == sorted(ts_key(e["at"]) for e in entries),
      str([e.get("at") for e in entries]))
check("trail carries the authoritative snapshot verbatim",
      trail.get("finalGrade") == proposed and trail.get("modelGrade") == model_grade
      and trail.get("overridden") is True and trail.get("confirmed") is True,
      json.dumps({k: trail.get(k) for k in
                  ("modelGrade", "finalGrade", "overridden", "confirmed")}))
check("trail counts the accumulated scoring runs",
      trail.get("scoringRuns", 0) >= 1, str(trail.get("scoringRuns")))

events = [e["event"] for e in entries]
check("trail contains the scoring run (from the ratings row)", "SCORED" in events, str(events))
check("trail contains PROPOSED / OVERRIDDEN / CONFIRMED grade events",
      {"PROPOSED", "OVERRIDDEN", "CONFIRMED"} <= set(events), str(events))

ovr = [e for e in entries if e["event"] == "OVERRIDDEN"]
check("exactly one override step recorded", len(ovr) == 1, f"{len(ovr)}")
if ovr:
    o = ovr[0]
    check("override step carries from->to grades",
          o.get("fromGrade") == model_grade and o.get("toGrade") == proposed,
          f"{o.get('fromGrade')} -> {o.get('toGrade')}")
    check("override step carries the signed notch movement",
          isinstance(o.get("notches"), int) and o["notches"] != 0, str(o.get("notches")))
    check("override step carries the reason code", o.get("reasonCode") == REASON_CODE,
          str(o.get("reasonCode")))
    check("override step carries the NAMED human actor",
          o.get("actor") == "credit.officer" and o.get("actorType") == "HUMAN",
          f"{o.get('actor')}/{o.get('actorType')}")

prop = [e for e in entries if e["event"] == "PROPOSED"]
check("proposed step is the deterministic engine (SYSTEM), grade + PD present",
      bool(prop) and prop[0].get("actorType") == "SYSTEM"
      and prop[0].get("toGrade") == model_grade and prop[0].get("pd") is not None,
      json.dumps(prop[0]) if prop else "no PROPOSED entry")

conf = [e for e in entries if e["event"] == "CONFIRMED"]
check("confirm step names the confirming human and the confirmed grade",
      bool(conf) and conf[-1].get("toGrade") == proposed
      and conf[-1].get("actorType") == "HUMAN" and conf[-1].get("actor"),
      json.dumps(conf[-1]) if conf else "no CONFIRMED entry")

# Every entry must declare WHERE it came from, and only from a known provenance. The exact set
# depends on what the deployment has: RATING_HISTORY is the append-only table that now records
# each grade transition; RATING_ROW is a persisted scoring row; AUDIT_EVENT is the legacy
# reconstruction retained only for rows written before the history table existed. Asserting a
# fixed set made this brittle — it broke the moment the trail was rebuilt on RATING_HISTORY,
# even though every entry was still correctly attributed. Assert the real invariant instead:
# each entry names a source, and every source is one the platform recognises.
KNOWN_TRAIL_SOURCES = {"RATING_HISTORY", "RATING_ROW", "AUDIT_EVENT"}
seen_sources = {e.get("source") for e in entries}
check("every trail entry declares a recognised provenance (history table / rating row / legacy audit)",
      bool(seen_sources) and None not in seen_sources
      and seen_sources <= KNOWN_TRAIL_SOURCES,
      f"seen={sorted(str(x) for x in seen_sources)} known={sorted(KNOWN_TRAIL_SOURCES)}")
check("the append-only rating-history table is the trail's primary source",
      "RATING_HISTORY" in seen_sources, str(sorted(str(x) for x in seen_sources)))

st, _missing = call("GET", "/risk/api/risk/APP-DOES-NOT-EXIST/rating/trail")
check("trail for an unrated reference -> 404", st == 404, f"{st}")


# ============================================================ 3. dataset catalogue
print("\n== 3. originationGrade + RATING_BOOK are in the whitelist catalogue ==")
st, datasets = call("GET", "/portfolio/api/reports/datasets")
datasets = must(st, datasets, "datasets")
by_key = {d["key"]: d for d in datasets}
exposure_fields = {f["name"]: f for f in by_key.get("EXPOSURE_BOOK", {}).get("fields", [])}
check("originationGrade published as an EXPOSURE_BOOK dimension",
      exposure_fields.get("originationGrade", {}).get("dimension") is True,
      str(sorted(exposure_fields)))
check("originationGrade is typed STRING",
      exposure_fields.get("originationGrade", {}).get("type") == "STRING",
      str(exposure_fields.get("originationGrade")))
check("RATING_BOOK dataset registered", "RATING_BOOK" in by_key, str(sorted(by_key)))
rating_fields = {f["name"]: f for f in by_key.get("RATING_BOOK", {}).get("fields", [])}
check("RATING_BOOK exposes modelGrade + finalGrade as dimensions",
      rating_fields.get("modelGrade", {}).get("dimension") is True
      and rating_fields.get("finalGrade", {}).get("dimension") is True,
      str(sorted(rating_fields)))
check("RATING_BOOK exposes ead + pd as measures",
      rating_fields.get("ead", {}).get("measure") is True
      and rating_fields.get("pd", {}).get("measure") is True,
      str(sorted(rating_fields)))


# ============================================================ 4. seeded reports execute + reconcile
print("\n== 4. Every seeded rating report executes by key ==")
results = {}
for key in seed.REPORT_KEYS:
    st, res = call("GET", f"/portfolio/api/reports/{key}/run", actor="credit.officer")
    ok = st == 200 and isinstance(res, dict) and "rows" in res
    check(f"report {key} executes", ok, f"HTTP {st} {res if not ok else ''}")
    if ok:
        results[key] = res

print("\n== 5. Figures reconcile to the authoritative sources ==")
dist = results.get("rating_grade_distribution")
if dist:
    cols = [c["key"] for c in dist["columns"]]
    grade_i, ead_i = cols.index("finalGrade"), cols.index("ead")
    report_by_grade = {r[grade_i]: r[ead_i] for r in dist["rows"]}
    check("grade distribution covers exactly the MIS byGrade keys",
          set(report_by_grade) == set(mis_before["byGrade"]),
          f"report={sorted(report_by_grade)} mis={sorted(mis_before['byGrade'])}")
    for grade, mis_ead in MIS_RAW_BY_GRADE.items():
        check(f"  grade {grade} EAD reconciles (MIS={mis_ead:,.0f})",
              abs(report_by_grade.get(grade, -1) - mis_ead) < 0.5,
              f"report={report_by_grade.get(grade)}")
    check("grade distribution grand total EAD equals the MIS book's per-currency EAD, summed unconverted",
          abs(dist["totals"]["ead"] - MIS_RAW_TOTAL) < 0.5,
          f"{dist['totals']['ead']} vs {MIS_RAW_TOTAL}")
    check("grade distribution reports the deterministic average PD per grade",
          all(r[cols.index("avgPd")] is not None for r in dist["rows"]),
          str(dist["rows"][:2]))

mig = results.get("rating_grade_migration")
if mig:
    cols = [c["key"] for c in mig["columns"]]
    o_i, f_i, d_i, e_i = (cols.index("originationGrade"), cols.index("finalGrade"),
                          cols.index("deals"), cols.index("ead"))
    check("migration deal count equals the booked exposure count",
          mig["totals"]["deals"] == mis_before["exposureCount"],
          f"{mig['totals']['deals']} vs {mis_before['exposureCount']}")
    check("migration grand total EAD equals the MIS book's per-currency EAD, summed unconverted",
          abs(mig["totals"]["ead"] - MIS_RAW_TOTAL) < 0.5,
          f"{mig['totals']['ead']} vs {MIS_RAW_TOTAL}")
    pairs = {(r[o_i], r[f_i]): (r[d_i], r[e_i]) for r in mig["rows"]}
    check(f"the downgraded deal shows as a migration row {model_grade} -> {proposed}",
          (model_grade, proposed) in pairs, str(sorted(pairs)[:8]))
    check("no origination-grade cell is null or blank (null maps to a sentinel)",
          all(isinstance(r[o_i], str) and r[o_i].strip() for r in mig["rows"]),
          str([r[o_i] for r in mig["rows"]][:8]))

cmp_ = results.get("rating_model_vs_final")
st, book = call("GET", "/risk/api/risk/ratings/book")
book = must(st, book, "rating book")
check("rating book returns one row per rated deal",
      len({r["applicationReference"] for r in book}) == len(book), f"{len(book)} rows")
if cmp_:
    cols = [c["key"] for c in cmp_["columns"]]
    m_i, f_i, d_i = cols.index("modelGrade"), cols.index("finalGrade"), cols.index("deals")
    check("model-vs-final deal count equals the rating book size",
          cmp_["totals"]["deals"] == len(book), f"{cmp_['totals']['deals']} vs {len(book)}")
    cmp_pairs = {(r[m_i], r[f_i]): r[d_i] for r in cmp_["rows"]}
    check(f"comparison shows the off-diagonal override {model_grade} -> {proposed}",
          cmp_pairs.get((model_grade, proposed), 0) >= 1, str(sorted(cmp_pairs)[:8]))
    book_pairs = {}
    for r in book:
        pair = (r["modelGrade"], r["finalGrade"])
        book_pairs[pair] = book_pairs.get(pair, 0) + 1
    check("every comparison cell matches the rating book counted independently",
          cmp_pairs == book_pairs,
          f"report={sorted(cmp_pairs.items())[:4]} book={sorted(book_pairs.items())[:4]}")

ovr_rep = results.get("rating_override_analysis")
if ovr_rep:
    cols = [c["key"] for c in ovr_rep["columns"]]
    r_i, by_i, d_i, n_i = (cols.index("reasonCode"), cols.index("overriddenBy"),
                           cols.index("deals"), cols.index("avgNotches"))
    rows = {(r[r_i], r[by_i]): (r[d_i], r[n_i]) for r in ovr_rep["rows"]}
    check("override analysis lists our override by reason + approver",
          (REASON_CODE, "credit.officer") in rows, str(sorted(rows)[:8]))
    if (REASON_CODE, "credit.officer") in rows:
        deals, avg_notches = rows[(REASON_CODE, "credit.officer")]
        check("override analysis reports a non-zero average notch movement",
              deals >= 1 and avg_notches not in (None, 0), f"deals={deals} avgNotches={avg_notches}")
    check("override analysis counts only overridden deals",
          ovr_rep["totals"]["deals"] == sum(1 for r in book if r["overridden"] == "Y"),
          f"{ovr_rep['totals']['deals']} vs {sum(1 for r in book if r['overridden'] == 'Y')}")

# Per-deal reconciliation: an ad-hoc RATING_BOOK report narrowed to our deal must repeat the
# authoritative rating figures exactly.
st, one = call("POST", "/portfolio/api/reports/run", {
    "dataset": "RATING_BOOK",
    "dimensions": ["applicationReference", "modelGrade", "finalGrade"],
    "measures": [{"field": "pd", "agg": "MAX", "as": "pd"},
                 {"field": "ead", "agg": "MAX", "as": "ead"}],
    "filters": [{"field": "applicationReference", "op": "EQ", "value": ref}]},
    actor="credit.officer")
one = must(st, one, "ad-hoc RATING_BOOK for one deal")
check("ad-hoc RATING_BOOK returns exactly the one filtered deal",
      len(one["rows"]) == 1, str(one["rows"]))
if len(one["rows"]) == 1:
    cols = [c["key"] for c in one["columns"]]
    row = one["rows"][0]
    got = {c: row[i] for i, c in enumerate(cols)}
    check("ad-hoc row repeats the authoritative grades",
          got["modelGrade"] == auth_before["modelGrade"]
          and got["finalGrade"] == auth_before["finalGrade"],
          json.dumps(got))
    # The engine rounds measures to 6 decimals, so PD is compared at that resolution.
    check("ad-hoc row repeats the authoritative PD / EAD",
          abs(got["pd"] - auth_before["pd"]) < 1e-6
          and abs(got["ead"] - auth_before["ead"]) < 0.5,
          f"{got} vs pd={auth_before['pd']} ead={auth_before['ead']}")


# ============================================================ 6. RBAC + SoD
print("\n== 6. REPORT_DEFINE is enforced on the define path; REPORT_RUN still gates runs ==")
DRAFT = {"title": "Draft — grade distribution", "dataset": "EXPOSURE_BOOK",
         "dimensions": ["finalGrade"],
         "measures": [{"field": "ead", "agg": "SUM", "as": "ead"}],
         "sort": [{"by": "ead", "dir": "DESC"}]}

st, _ = call("POST", "/portfolio/api/reports/definitions/validate", DRAFT)
check("blank X-Actor on the define path -> 403", st == 403, f"{st}")

st, _ = call("POST", "/portfolio/api/reports/definitions/validate", DRAFT, actor="treasury.ops")
check("actor with no reporting role cannot define -> 403", st == 403, f"{st}")

st, _ = call("POST", "/portfolio/api/reports/definitions/validate", DRAFT, actor="credit.officer")
check("an actor who may RUN a report may NOT author one -> 403", st == 403, f"{st}")

st, ok = call("POST", "/portfolio/api/reports/definitions/validate", DRAFT, actor="credit.ops")
check("REPORT_DEFINE-capable actor validates a draft",
      st == 200 and ok.get("valid") is True and ok.get("dataset") == "EXPOSURE_BOOK", f"{st} {ok}")
if st == 200:
    check("define path returns the draft's result columns",
          ok.get("resultColumns") == ["finalGrade", "ead"], str(ok.get("resultColumns")))

st, _ = call("POST", "/portfolio/api/reports/definitions/validate",
             {**DRAFT, "sort": [{"by": "not_a_result_column", "dir": "ASC"}]}, actor="credit.ops")
check("draft sorting by a non-result column is refused -> 400", st == 400, f"{st}")

st, _ = call("POST", "/portfolio/api/reports/definitions/validate",
             {**DRAFT, "dimensions": ["ead"]}, actor="credit.ops")
check("draft grouping by a measure-only field is refused -> 400", st == 400, f"{st}")

st, _ = call("POST", "/portfolio/api/reports/definitions/validate",
             {**DRAFT, "filters": [{"field": "finalGrade", "op": "IN", "value": "BB"}]},
             actor="credit.ops")
check("draft with a scalar under IN is refused -> 400 (caught before maker-checker)",
      st == 400, f"{st}")

st, implied = call("POST", "/portfolio/api/reports/definitions/validate",
                   {"title": "Deals per segment", "dataset": "EXPOSURE_BOOK",
                    "dimensions": ["segment"], "sort": [{"by": "count", "dir": "DESC"}]},
                   actor="credit.ops")
check("draft with no measures mirrors the engine's implied COUNT(*) column",
      st == 200 and isinstance(implied, dict)
      and implied.get("resultColumns") == ["segment", "count"],
      f"{st} {implied.get('resultColumns') if isinstance(implied, dict) else implied}")

st, _ = call("GET", "/portfolio/api/reports/rating_grade_distribution/run", actor="treasury.ops")
check("actor without REPORT_RUN cannot run a seeded report -> 403", st == 403, f"{st}")

print("\n== 7. Maker-checker on the REPORT_DEFINITION master ==")
probe_key = "rating_reports_sod_probe"
st, sub = call("POST", "/config/api/masters/REPORT_DEFINITION",
               {"recordKey": probe_key, "payload": DRAFT,
                "comment": "SoD probe (e2e_rating_reports)"}, actor=seed.MAKER)
sub = must(st, sub, "probe submit")
check("submitted definition lands in PENDING_APPROVAL",
      sub.get("status") == "PENDING_APPROVAL", str(sub.get("status")))
st, _ = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=seed.MAKER)
check("maker cannot approve their own definition -> 403 (SoD)", st == 403, f"{st}")
st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=seed.CHECKER)
check("a different checker activates it",
      st == 200 and ap.get("status") == "ACTIVE", f"{st} {ap.get('status') if ap else ap}")


# ============================================================ 8. the invariant
print("\n== 8. THE INVARIANT: reporting never moves an authoritative figure ==")
# Re-read the trail a second time as well — a read must stay a read.
st, trail2 = call("GET", f"/risk/api/risk/{ref}/rating/trail")
trail2 = must(st, trail2, "rating trail (re-read)")
check("re-reading the trail returns an identical trail",
      json.dumps(trail2, sort_keys=True) == json.dumps(trail, sort_keys=True),
      "trail changed between two reads")

st, auth_after = call("GET", f"/risk/api/risk/{ref}/rating")
auth_after = must(st, auth_after, "authoritative rating (after)")
auth_after_json = json.dumps({k: auth_after.get(k) for k in AUTH_KEYS}, sort_keys=True)
check("authoritative grade / PD / LGD / EAD byte-identical after every report + trail read",
      auth_after_json == auth_before_json, f"{auth_before_json} -> {auth_after_json}")

st, auth2_after = call("GET", f"/risk/api/risk/{ref2}/rating")
auth2_after = must(st, auth2_after, "second deal rating")
check("the un-touched deal's grade is still its model grade",
      auth2_after["finalGrade"] == rating2["finalGrade"]
      and auth2_after["modelGrade"] == rating2["modelGrade"],
      f"{rating2['finalGrade']} -> {auth2_after['finalGrade']}")

st, mis_after = call("GET", "/portfolio/api/mis/composition")
mis_after = must(st, mis_after, "mis composition (after)")
mis_after_json = json.dumps({"totalEad": mis_after["totalEad"],
                             "byGrade": mis_after["byGrade"]}, sort_keys=True)
check("MIS book composition byte-identical after every report run",
      mis_after_json == mis_before_json, f"{mis_before_json} -> {mis_after_json}")

st, audit_after = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
audit_after = must(st, audit_after, "risk audit for subject (after)")
check("reading the rating trail stamps NO audit event",
      len(audit_after) == len(audit_before),
      f"{len(audit_before)} -> {len(audit_after)}")


print(f"\n== rating reports e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
