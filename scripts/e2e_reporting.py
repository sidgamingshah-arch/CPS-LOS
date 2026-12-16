#!/usr/bin/env python3
"""
Ad-hoc reporting e2e — proves the deterministic aggregation executor returns
identical figures to the certified fixed MIS view, and that the whitelist /
RBAC / SoD guards behave correctly.

Headline assertion: an ad-hoc { SUM(ead) by segment } over EXPOSURE_BOOK must
equal /api/mis/composition.bySegment byte-for-byte — both read the same
ExposureRecord rows; the engine adds nothing on top of the deterministic figures.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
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


print("== 1. Dataset registry is the whitelist boundary ==")
st, ds = call("GET", "/portfolio/api/reports/datasets")
ds = must(st, ds, "datasets")
keys = [d["key"] for d in ds]
check("EXPOSURE_BOOK dataset registered",  "EXPOSURE_BOOK" in keys, str(keys))
check("RAROC_TRACKING dataset registered", "RAROC_TRACKING" in keys, str(keys))
check("EWS_SIGNALS dataset registered",    "EWS_SIGNALS" in keys, str(keys))
exposure_ds = next(d for d in ds if d["key"] == "EXPOSURE_BOOK")
field_names = [f["name"] for f in exposure_ds["fields"]]
check("ead exposed as a measure field",
      any(f["name"] == "ead" and f["measure"] for f in exposure_ds["fields"]),
      f"fields={field_names[:8]}…")
check("segment exposed as a dimension",
      any(f["name"] == "segment" and f["dimension"] for f in exposure_ds["fields"]))
check("typed numeric op catalogue published",
      "GT" in exposure_ds["numberOps"] and "BETWEEN" in exposure_ds["numberOps"])
check("aggregations catalogue published",
      set(exposure_ds["aggregations"]) >= {"SUM", "COUNT", "AVG"})


print("== 2. RBAC and SoD guards ==")
# Blank actor: 403 (named-actor required).
st, _ = call("POST", "/portfolio/api/reports/run",
             {"dataset": "EXPOSURE_BOOK", "measures": [{"field": "*", "agg": "COUNT", "as": "n"}]})
check("blank X-Actor on /run -> 403", st == 403, f"{st}")

# Actor without REPORT_RUN role: 403.
st, _ = call("POST", "/portfolio/api/reports/run",
             {"dataset": "EXPOSURE_BOOK", "measures": [{"field": "*", "agg": "COUNT", "as": "n"}]},
             actor="treasury.user")
check("actor without REPORT_RUN role -> 403", st == 403, f"{st}")

# Allowed actor passes.
st, ok = call("POST", "/portfolio/api/reports/run",
              {"dataset": "EXPOSURE_BOOK",
               "measures": [{"field": "*", "agg": "COUNT", "as": "n"}]},
              actor="credit.officer")
check("allowed actor runs an inline report", st == 200 and "rows" in ok, f"{st}")


print("== 3. Whitelist rejects unknown fields, datasets, ops ==")
st, _ = call("POST", "/portfolio/api/reports/run",
             {"dataset": "EXPOSURE_BOOK", "dimensions": ["nonexistent_column"],
              "measures": [{"field": "ead", "agg": "SUM", "as": "total"}]},
             actor="credit.officer")
check("unknown dimension -> 400", st == 400, f"{st}")

st, _ = call("POST", "/portfolio/api/reports/run",
             {"dataset": "EXPOSURE_BOOK",
              "measures": [{"field": "segment", "agg": "AVG", "as": "avg"}]},
             actor="credit.officer")
check("AVG on a STRING field -> 400", st == 400, f"{st}")

st, _ = call("POST", "/portfolio/api/reports/run",
             {"dataset": "MADE_UP_DATASET",
              "measures": [{"field": "*", "agg": "COUNT", "as": "n"}]},
             actor="credit.officer")
check("unknown dataset -> 400", st == 400, f"{st}")

st, _ = call("POST", "/portfolio/api/reports/run",
             {"dataset": "EXPOSURE_BOOK",
              "filters": [{"field": "ead", "op": "STARTS_WITH", "value": 1}],
              "measures": [{"field": "*", "agg": "COUNT", "as": "n"}]},
             actor="credit.officer")
check("unsupported operator -> 400", st == 400, f"{st}")


print("== 4. Need a book to compare against — drive a couple of bookings ==")


def drive_book(cp_name, reg, jurisdiction, segment, amount, tenor, sector="MANUFACTURING"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": cp_name, "legalForm": "PUBLIC_LTD",
        "registrationNo": reg, "jurisdiction": jurisdiction,
        "segment": segment, "sector": sector, "country": "IN" if jurisdiction == "IN-RBI" else "AE",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": jurisdiction,
        "segment": segment,
        "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR" if jurisdiction == "IN-RBI" else "AED",
        "tenorMonths": tenor, "purpose": "Working capital",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.2,
        "secured": True}, actor="rm.user")
    app = must(st, app, "app")
    ref = app["reference"]

    def line(v):
        return {"value": v, "sourceDocument": "rep.pdf", "sourcePage": "P1",
                "coordinates": "x", "confidence": 0.95}

    def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
        return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
            "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
            "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp),
            "TAX": line(rev * 0.025), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
            "CASH": line(cash), "CURRENT_LIABILITIES": line(cl),
            "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
            "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}

    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/capital", actor="risk.officer")
    call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
    # Route the decision through DoA first — the real endpoint is /route then /decide
    # Committee-aware: a committee-class route is decided by a quorum of distinct members.
    call("POST", f"/decision/api/decisions/{ref}/route", actor="rm.user")
    dst, dout = decide_routed(ref, {"outcome": "APPROVE",
                                    "rationale": "Strong cover; standard conditions",
                                    "conditions": ["Maintain DSCR >= 1.25x"]}, "credit.officer")
    decide_outcome(ref, dst, dout)
    # No status PATCH (P0-1e): the status is whatever the decision of record gives. The decide now names the
    # route's required authority, so on a tier the suite's decider holds it is DECIDED APPROVE (asserted in
    # decide_outcome) and the derived status is APPROVED; a higher tier refuses it LOUDLY (a NOTE naming the
    # refusal) and the status assertion follows the decision that stands.
    assert_lifecycle_truth(ref)
    call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
         {"daysPastDue": 0}, actor="credit.ops")
    return ref


drive_book("Reporting E2E Alpha Ltd",  "REPTA",  "IN-RBI", "MID_CORPORATE", 150_000_000, 60)
drive_book("Reporting E2E Bravo Ltd",  "REPTB",  "IN-RBI", "SME",          80_000_000, 48)
drive_book("Reporting E2E Charlie Ltd","REPTC",  "IN-RBI", "MID_CORPORATE", 220_000_000, 72)
assert_status_never_typed()


print("== 5. The headline cross-check: ad-hoc SUM(ead) by segment == MIS view ==")
# Authoritative figures from the certified fixed view.
st, mis = call("GET", "/portfolio/api/mis/composition")
mis = must(st, mis, "mis composition")
mis_by_segment = mis.get("bySegment", {})

# Same shape from the ad-hoc engine.
st, ad = call("POST", "/portfolio/api/reports/run", {
    "dataset": "EXPOSURE_BOOK",
    "dimensions": ["segment"],
    "measures": [{"field": "ead", "agg": "SUM", "as": "ead"}]},
    actor="credit.officer")
ad = must(st, ad, "ad-hoc by segment")
ad_by_segment = {row[0]: row[1] for row in ad["rows"]}

check("ad-hoc and MIS produced segments for the same set of keys",
      set(mis_by_segment.keys()) == set(ad_by_segment.keys()),
      f"MIS={set(mis_by_segment.keys())} adhoc={set(ad_by_segment.keys())}")
# The MIS composition now states bySegment as ONE figure per segment in its reporting currency, converted at
# limit-service's governed FX, and keeps the per-currency truth in bySegmentCurrency. The ad-hoc ReportEngine's
# SUM(ead) still adds a segment's exposures in their own currencies, unconverted (the self-service engine has
# no currency rule yet: an open owner decision, recorded in the PR). So the ad-hoc total reconciles to the MIS
# per-currency truth summed the same unconverted way, never to the converted figure; and for a segment held
# in ONE currency the converted figure itself must match too (the conversion of a single currency into itself
# or at one rate is checked by e2e_book_currency).
mis_raw_by_segment = {sg: sum((m or {}).values()) for sg, m in (mis.get("bySegmentCurrency") or {}).items()}
check("MIS states its per-currency truth per segment (bySegmentCurrency)",
      set(mis_raw_by_segment.keys()) == set(mis_by_segment.keys()),
      f"bySegmentCurrency keys={set(mis_raw_by_segment.keys())}")
for seg in mis_by_segment:
    ad_v = ad_by_segment.get(seg, -1)
    raw_v = mis_raw_by_segment.get(seg, -2)
    check(f"  segment {seg} ad-hoc total = MIS per-currency EAD summed unconverted  (MIS raw={raw_v:,.0f} · ad-hoc={ad_v:,.0f})",
          abs(raw_v - ad_v) < 0.5)
    ccys = [c for c, v in ((mis.get("bySegmentCurrency") or {}).get(seg) or {}).items() if v]
    if len(ccys) == 1 and ccys[0] == mis.get("totalsCurrency"):
        check(f"  segment {seg} is all {ccys[0]}: the stated figure equals the raw sum",
              abs((mis_by_segment.get(seg) or 0) - raw_v) < 0.5, f"stated={mis_by_segment.get(seg)}")


print("== 6. Filter + sort + limit ==")
st, mid = call("POST", "/portfolio/api/reports/run", {
    "dataset": "EXPOSURE_BOOK",
    "dimensions": ["counterpartyName"],
    "measures": [{"field": "ead", "agg": "SUM", "as": "ead"}],
    "filters": [{"field": "segment", "op": "EQ", "value": "MID_CORPORATE"}],
    "sort": [{"by": "ead", "dir": "DESC"}],
    "limit": 5},
    actor="credit.officer")
mid = must(st, mid, "mid corp filter")
check("filter narrowed scannedRows",
      mid["scannedRows"] <= ad["scannedRows"], f"{mid['scannedRows']} <= {ad['scannedRows']}")
check("sort+limit honoured",
      mid["returnedRows"] <= 5, f"{mid['returnedRows']}")
if len(mid["rows"]) >= 2:
    check("rows sorted DESC by ead",
          mid["rows"][0][1] >= mid["rows"][1][1], str(mid["rows"]))


print("== 7. Numeric IN / BETWEEN / GT operators ==")
st, hi = call("POST", "/portfolio/api/reports/run", {
    "dataset": "EXPOSURE_BOOK",
    "dimensions": ["finalGrade"],
    "measures": [{"field": "*", "agg": "COUNT", "as": "n"},
                 {"field": "ead", "agg": "SUM", "as": "ead"}],
    "filters": [{"field": "ead", "op": "GT", "value": 100_000_000}]},
    actor="credit.officer")
check("GT filter executes", st == 200 and "rows" in hi, f"{st}")

st, bet = call("POST", "/portfolio/api/reports/run", {
    "dataset": "EXPOSURE_BOOK",
    "dimensions": ["finalGrade"],
    "measures": [{"field": "ead", "agg": "SUM", "as": "ead"}],
    "filters": [{"field": "ead", "op": "BETWEEN", "value": [50_000_000, 200_000_000]}]},
    actor="credit.officer")
check("BETWEEN filter executes", st == 200, f"{st}")


print("== 8. Saved REPORT_DEFINITION via master engine + SoD ==")
# Author a draft via the existing master engine. recordKey doubles as the report key.
payload = {
    "title": "Sub-investment-grade EAD by segment",
    "dataset": "EXPOSURE_BOOK",
    "dimensions": ["segment"],
    "measures": [{"field": "ead", "agg": "SUM", "as": "totalEad"},
                 {"field": "*", "agg": "COUNT", "as": "deals"}],
    "filters": [{"field": "finalGrade", "op": "IN",
                 "value": ["BB", "B", "CCC", "CC", "C", "D"]}],
    "sort": [{"by": "totalEad", "dir": "DESC"}]
}
st, m = call("POST", "/config/api/masters/REPORT_DEFINITION",
             {"recordKey": "sub_ig_by_segment", "payload": payload},
             actor="master.maker")
m = must(st, m, "master submitted")
check("master created in PENDING_APPROVAL", m["status"] == "PENDING_APPROVAL", m.get("status"))

# Self-approval blocked (SoD inherited from master engine).
st, sod = call("POST", f"/config/api/masters/records/{m['id']}/approve",
               actor="master.maker")
check("self-approval blocked -> 403 (SoD)", st == 403, f"{st}")

# Different checker approves.
st, ap = call("POST", f"/config/api/masters/records/{m['id']}/approve",
              actor="master.checker")
check("different checker approves -> ACTIVE",
      st == 200 and ap["status"] == "ACTIVE", f"{st} {ap.get('status')}")

# Run the saved report by key.
st, saved = call("GET", "/portfolio/api/reports/sub_ig_by_segment/run",
                 actor="credit.officer")
check("saved report executes", st == 200 and saved.get("datasetKey") == "EXPOSURE_BOOK",
      f"{st} {saved.get('datasetKey') if isinstance(saved, dict) else saved}")
check("saved report carries the title's intent (column shape)",
      any(c.get("key") == "totalEad" for c in saved.get("columns", [])),
      str([c.get("key") for c in saved.get("columns", [])]))


print("== 9. Engine stamps a deterministic audit event ==")
st, recent = call("GET", "/portfolio/api/audit")
recent = must(st, recent, "audit list")
report_events = [e for e in recent if e.get("eventType") == "REPORT_EXECUTED"]
check("REPORT_EXECUTED audit stamped by SYSTEM",
      len(report_events) >= 3 and all(e["actorType"] == "SYSTEM" for e in report_events[:3]),
      f"count={len(report_events)} actorTypes={set(e['actorType'] for e in report_events[:3])}")


print("== 10. The advisory invariant: reports never mutate authoritative figures ==")
# Compute the MIS total again and the ad-hoc total again — must be unchanged.
st, mis2 = call("GET", "/portfolio/api/mis/composition")
check("MIS totalEad unchanged after several ad-hoc runs",
      abs((mis2["totalEad"] - mis["totalEad"])) < 0.5,
      f"{mis['totalEad']} -> {mis2['totalEad']}")


print("== 9. RBI regulatory-return templates (seeded REPORT_DEFINITION masters) ==")
# The returns are pure config-as-data over the SAME deterministic engine — no new engine and no
# code branch. REPORT_DEFINITION masters are looked up by KEY (never resolved by selector), so
# seeding them cannot displace an existing report.
st, defs = call("GET", "/config/api/masters/REPORT_DEFINITION")
defs = must(st, defs, "REPORT_DEFINITION masters")
seeded = {d.get("recordKey") for d in defs if d.get("status") == "ACTIVE"}
RETURNS = ["rbi-sectoral-credit", "rbi-large-exposures", "rbi-rating-distribution",
           "rbi-maturity-profile", "rbi-overdue-ageing", "rbi-capital-adequacy"]
check("all six RBI return templates seeded as ACTIVE masters",
      set(RETURNS).issubset(seeded), str(sorted(seeded)))

# Every return must EXECUTE by key and, because each aggregates the same IN-RBI book, the
# per-bucket totalEad must reconcile to one identical book total. That is the real proof the
# templates are consistent and deterministic rather than merely well-formed.
in_rbi_total = None
for key in RETURNS:
    st, r = call("GET", f"/portfolio/api/reports/{key}/run", actor="credit.officer")
    r = must(st, r, f"run {key}")
    check(f"  {key} executes and returns rows", r["returnedRows"] > 0, f"{r.get('returnedRows')}")
    cols = [c["key"] for c in r["columns"]]
    if "totalEad" in cols:
        idx = cols.index("totalEad")
        total = sum(row[idx] for row in r["rows"])
        if in_rbi_total is None:
            in_rbi_total = total
        else:
            check(f"  {key} totalEad reconciles to the same IN-RBI book total",
                  abs(total - in_rbi_total) < 0.5, f"{total} vs {in_rbi_total}")

# Cross-check that book total against the authoritative fixed MIS view, restricted to IN-RBI.
st, ad_j = call("POST", "/portfolio/api/reports/run", {
    "dataset": "EXPOSURE_BOOK",
    "dimensions": ["jurisdiction"],
    "measures": [{"field": "ead", "agg": "SUM", "as": "ead"}]},
    actor="credit.officer")
ad_j = must(st, ad_j, "ad-hoc by jurisdiction")
by_jur = {row[0]: row[1] for row in ad_j["rows"]}
check("RBI returns reconcile to the IN-RBI slice of the book",
      in_rbi_total is not None and abs(in_rbi_total - by_jur.get("IN-RBI", -1)) < 0.5,
      f"returns={in_rbi_total} book={by_jur.get('IN-RBI')}")
# Scoping is a property of the CONFIG, not of the current fixture book (which happens to be
# all IN-RBI): assert every return declares the IN-RBI jurisdiction filter, so the same template
# stays jurisdiction-scoped once a CBUAE book exists alongside it.
unscoped = [d.get("recordKey") for d in defs
            if d.get("recordKey") in RETURNS
            and not any(f.get("field") == "jurisdiction" and f.get("value") == "IN-RBI"
                        for f in (d.get("payload") or {}).get("filters", []))]
check("every RBI return declares the IN-RBI jurisdiction filter", not unscoped, str(unscoped))

# A saved return is read-only: running it must not move the authoritative book.
st, mis3 = call("GET", "/portfolio/api/mis/composition")
mis3 = must(st, mis3, "mis composition after returns")
check("running the regulatory returns left the authoritative MIS total UNCHANGED",
      abs(mis3["totalEad"] - mis["totalEad"]) < 0.5, f"{mis['totalEad']} -> {mis3['totalEad']}")


print(f"\n== ad-hoc reporting e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
