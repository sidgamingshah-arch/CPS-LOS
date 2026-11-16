#!/usr/bin/env python3
"""
External rating management — e2e (R10-I).

Closes the FEATURE-COVERAGE row "External Rating management (multiple issuer ratings, fetch from
providers)". Before this unit there was an EXTERNAL_RATING_AGENCY master and an ECRA_MAPPING rule
pack feeding capital risk weights, but no way to HOLD several concurrent issuer ratings for an
obligor, no provider fetch, and no notch equivalence between an agency's own scale and the
platform's internal master ladder.

What this suite proves:

  1. MULTIPLE CONCURRENT RATINGS — S&P and Moody's ratings coexist as LIVE rows for one obligor.
  2. APPEND-ONLY SUPERSESSION — a NEW rating from the SAME agency supersedes that agency's previous
     one; the superseded row is retained and still readable verbatim (not an update in place). A
     BACK-DATED rating is recorded as history and does NOT displace the newer live rating.
  3. IDEMPOTENT FEED — the canonical inbound contract (Envelope / Connector / IngestionGuard) makes
     a replayed payload a duplicate: no second row, and the stored value is NOT re-applied.
  3b. MALFORMED PAYLOADS ARE 400s, NEVER COERCED — a blank idempotency key, an unsupported rating
     scope (which, if coerced to ISSUER, would put an instrument rating on the obligor's
     entity-level line and supersede the real one), an ISSUE rating with no instrument, and a
     missing or unparseable ratingDate (supersession is decided by as-of date) are all refused, and
     none of them reaches the register.
  3c. SCOPE IS ITS OWN VERSION LINE — an ISSUE-scope rating coexists with the ISSUER rating from
     the same agency; neither supersedes the other.
  4. NOTHING IS GUESSED — an agency value with no authored equivalence is reported UNMAPPED with a
     NULL internal grade; it never resolves onto a nearby grade, and it is never eligible to feed
     the capital path. Same for an agency with no equivalence master at all.
  5. THE MAPPING IS CONFIG — re-authoring the EXTERNAL_RATING_EQUIVALENCE master (maker-checker,
     versioned) MOVES the resolved internal grade, and WITHDRAWING an entry makes that value
     UNMAPPED so it feeds nothing. The stored snapshot is re-stampable from the current master
     without re-fetching from the provider, and that write is stamped with its X-Actor. The
     original payload is restored in a finally.
  6. SIMULATED PROVIDER PULL — the fetch source is config-gated; with no base-url it returns a
     deterministic payload marked 'simulated' and makes no external call.
  7. HUMAN GATE + SoD — a fed rating is PENDING and does NOT feed the ECRA path until a named human
     ACCEPTS it; whoever supplied the data cannot also accept it (403).
  8. ECRA FED FROM THE PACK — the resolved bucket + risk weight come from the ECRA_MAPPING rule pack
     itself (asserted against the pack's own payload), never from a code constant.
  9. CAPITAL IS UNMOVED — an obligor with NO external rating produces a BYTE-IDENTICAL capital risk
     weight before and after this feature exists/runs; so does an obligor that HAS accepted external
     ratings, because the authoritative capital path still derives its risk weight from the INTERNAL
     final grade.
 10. GOVERNANCE STAMPING — the feed is SYSTEM-stamped (audit.engine), never AI; the acceptance is
     HUMAN-stamped.
 11. CLOSING INVARIANTS — internal rating modelGrade / finalGrade / PD are byte-identical after the
     feed ran. An external rating is not an internal one.

Runs against the gateway (:8080) like the other suites. NOT registered in run_regression — the
coordinator runs it standalone against the single authoritative fresh stack.
"""
import copy
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
CP = "/counterparty"
PASS, FAIL = 0, 0

EQ_TYPE = "EXTERNAL_RATING_EQUIVALENCE"


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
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


sfx = str(int(time.time() * 1000))[-9:]


# ------------------------------------------------------------------ fixtures

def new_cp(tag, segment="MID_CORPORATE"):
    """Create a fresh obligor; returns (id, reference)."""
    st, cp = call("POST", f"{CP}/api/counterparties", {
        "legalName": f"ExtRating {tag} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"EXTR{tag}", "jurisdiction": "IN-RBI", "segment": segment,
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"create counterparty {tag}")
    return cp["id"], cp["reference"]


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.96}


def period(label, rev):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(rev * 0.60), "OPERATING_EXPENSES": line(rev * 0.16),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(rev * 0.024),
        "TAX": line(rev * 0.025), "TOTAL_ASSETS": line(rev * 1.2),
        "CURRENT_ASSETS": line(rev * 0.52), "CASH": line(rev * 0.14),
        "CURRENT_LIABILITIES": line(rev * 0.28), "SHORT_TERM_DEBT": line(rev * 0.09),
        "LONG_TERM_DEBT": line(rev * 0.22), "CURRENT_PORTION_LTD": line(rev * 0.036),
        "NET_WORTH": line(rev * 0.60), "CFO": line(rev * 0.18)}}


SPREAD = {"periods": [period("FY2024", 5e9), period("FY2023", 4.5e9)]}


def new_deal(tag, cp_id, cp_ref, amount=40_000_000):
    """Application + confirmed spread for an obligor; returns the application reference."""
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp_id, "counterpartyRef": cp_ref, "counterpartyName": f"ExtRating {tag} Ltd",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount, "secured": True}, actor="rm.user")
    app = must(st, app, f"create application {tag}")
    ref = app["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    return ref


def rating_figures(ref):
    """The authoritative internal-rating figures, as a comparable tuple."""
    st, r = call("GET", f"/risk/api/risk/{ref}/rating")
    r = must(st, r, "get rating")
    return (r.get("modelGrade"), r.get("finalGrade"), r.get("pd"), r.get("lgd"), r.get("ead"),
            r.get("modelScore"))


def rate(ref):
    """Rate + confirm, then return the CONFIRMED authoritative figures as the baseline tuple."""
    st, r = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    must(st, r, "rate")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    return rating_figures(ref)


def capital(ref):
    st, c = call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
    return must(st, c, "capital")


def capital_figures(c):
    """The authoritative capital figures that a rating change would move."""
    return (c.get("baseRiskWeight"), c.get("appliedRiskWeight"), c.get("rwa"),
            c.get("capitalRequired"), c.get("ead"), c.get("exposureClass"))


def envelope(key, agency, value, as_of, scope="ISSUER", instrument=None, vendor="spglobal",
             outlook="STABLE", agency_name=None):
    return {"source": "RATING_AGENCY", "vendor": vendor, "idempotencyKey": key,
            "payloadVersion": "1.0",
            "payload": {"agency": agency, "agencyName": agency_name or agency,
                        "subject": "ExtRating Ltd", "subjectId": None, "rating": value,
                        "ratingScope": scope, "instrument": instrument, "outlook": outlook,
                        "action": "AFFIRMED", "watch": "NONE", "ratingDate": as_of,
                        "solicited": True, "observedAt": None, "extras": {"feed": "e2e"}}}


def push(ref, env, actor="feed.interface"):
    return call("POST", f"{CP}/api/external-ratings/{ref}/ingest", env, actor=actor)


def register(ref):
    st, rows = call("GET", f"{CP}/api/external-ratings/{ref}")
    return must(st, rows, "register")


def live_rows(ref):
    st, rows = call("GET", f"{CP}/api/external-ratings/{ref}/live")
    return must(st, rows, "live register")


def ecra(ref, exposure_class="CORPORATE"):
    st, res = call("GET", f"{CP}/api/external-ratings/{ref}/ecra?exposureClass={exposure_class}")
    return must(st, res, "ecra resolution")


def live_for(ref, agency, rating_type="ISSUER"):
    """The single LIVE row on one agency's version line (agency + rating scope)."""
    return [r for r in live_rows(ref)
            if r["agencyCode"] == agency and r["ratingType"] == rating_type]


# ------------------------------------------------------------------ config re-authoring helpers

st, seeded_sp = call("GET", f"/config/api/masters/{EQ_TYPE}/SP")
seeded_sp = must(st, seeded_sp, "seeded SP equivalence master")
ORIGINAL_SP_PAYLOAD = copy.deepcopy(seeded_sp["payload"])


def author_sp_equivalence(payload, maker="rating.maker", checker="rating.checker"):
    st, draft = call("POST", f"/config/api/masters/{EQ_TYPE}",
                     {"recordKey": "SP", "payload": payload}, actor=maker)
    draft = must(st, draft, "author SP equivalence")
    st, approved = call("POST", f"/config/api/masters/records/{draft['id']}/approve", actor=checker)
    return must(st, approved, "approve SP equivalence")


def restore_sp_equivalence():
    st, draft = call("POST", f"/config/api/masters/{EQ_TYPE}",
                     {"recordKey": "SP", "payload": ORIGINAL_SP_PAYLOAD}, actor="rating.maker")
    if st != 200:
        print(f"  WARN  could not re-author the original SP equivalence ({st} {draft})")
        return
    call("POST", f"/config/api/masters/records/{draft['id']}/approve", actor="rating.checker")


# ============================================================ 0. the seeded config is present
print("== 0. The notch-equivalence master + policy are seeded CONFIG (not code) ==")
check("EXTERNAL_RATING_EQUIVALENCE/SP is ACTIVE config with a scaleMap",
      seeded_sp.get("status") == "ACTIVE" and isinstance(ORIGINAL_SP_PAYLOAD.get("scaleMap"), dict)
      and ORIGINAL_SP_PAYLOAD["scaleMap"].get("BBB") == "BBB", str(seeded_sp)[:200])
st, moodys = call("GET", f"/config/api/masters/{EQ_TYPE}/MOODYS")
moodys = must(st, moodys, "seeded MOODYS equivalence master")
check("EXTERNAL_RATING_EQUIVALENCE/MOODYS maps the agency's OWN notation (Baa2 -> BBB)",
      (moodys.get("payload") or {}).get("scaleMap", {}).get("Baa2") == "BBB",
      str(moodys.get("payload", {}).get("scaleMap"))[:200])
st, policy = call("GET", "/config/api/masters/EXTERNAL_RATING_POLICY/DEFAULT")
policy = must(st, policy, "seeded policy master")
check("EXTERNAL_RATING_POLICY requires a human acceptance and selects conservatively",
      (policy.get("payload") or {}).get("requireHumanAcceptance") is True
      and (policy.get("payload") or {}).get("selection") == "MOST_CONSERVATIVE", str(policy.get("payload")))

st, ecra_pack = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=ECRA_MAPPING")
ecra_pack = must(st, ecra_pack, "ECRA_MAPPING pack")
PACK_CORPORATE = (ecra_pack.get("payload") or {}).get("corporate") or {}
PACK_BUCKETS = (ecra_pack.get("payload") or {}).get("internal_grade_to_bucket") or {}
check("the EXISTING ECRA_MAPPING pack is readable (corporate table + grade->bucket map)",
      bool(PACK_CORPORATE) and bool(PACK_BUCKETS), str(ecra_pack)[:200])

try:
    # ============================================================ 1. two agencies coexist
    print("\n== 1. MULTIPLE CONCURRENT ISSUER RATINGS — S&P and Moody's coexist for one obligor ==")
    a_id, A = new_cp(f"A{sfx}")
    st, r1 = push(A, envelope(f"XR-{sfx}-SP1", "SP", "BBB", "2026-01-15", agency_name="S&P Global"))
    r1 = r1 or {}
    check("S&P push accepted (200, accepted, not duplicate)",
          st == 200 and r1.get("accepted") is True and r1.get("duplicate") is False, f"{st} {r1}")
    check("result carries source RATING_AGENCY + the idempotency key",
          r1.get("source") == "RATING_AGENCY" and r1.get("idempotencyKey") == f"XR-{sfx}-SP1", str(r1))
    st, r2 = push(A, envelope(f"XR-{sfx}-MD1", "MOODYS", "Ba1", "2026-02-01", vendor="moodys",
                              agency_name="Moody's"))
    check("Moody's push accepted", st == 200 and (r2 or {}).get("accepted") is True, f"{st} {r2}")

    rows = live_rows(A)
    by_agency = {r["agencyCode"]: r for r in rows}
    check("BOTH agencies are LIVE at the same time (2 live rows)", len(rows) == 2, str(len(rows)))
    check("S&P LIVE row keeps the agency's OWN scale value verbatim ('BBB')",
          by_agency.get("SP", {}).get("agencyScaleValue") == "BBB",
          str(by_agency.get("SP", {}).get("agencyScaleValue")))
    check("Moody's LIVE row keeps the agency's OWN notation verbatim ('Ba1')",
          by_agency.get("MOODYS", {}).get("agencyScaleValue") == "Ba1",
          str(by_agency.get("MOODYS", {}).get("agencyScaleValue")))
    check("both rows resolved MAPPED onto the internal ladder (BBB and BB) from CONFIG",
          by_agency.get("SP", {}).get("internalEquivalentGrade") == "BBB"
          and by_agency.get("MOODYS", {}).get("internalEquivalentGrade") == "BB",
          str([(k, v.get("internalEquivalentGrade")) for k, v in by_agency.items()]))
    check("each row records WHICH master version resolved it (mapping provenance)",
          all(r.get("equivalenceMasterRef") and r.get("equivalenceMasterVersion") for r in rows),
          str([(r.get("equivalenceMasterRef"), r.get("equivalenceMasterVersion")) for r in rows]))
    check("full ingest provenance on every row (source system, vendor, ref, version, retrievedAt)",
          all(r.get("sourceSystem") == "RATING_AGENCY" and r.get("sourceVendor")
              and r.get("sourceReference") and r.get("payloadVersion") and r.get("retrievedAt")
              for r in rows), str(rows)[:300])
    check("rating type + outlook + as-of + solicited captured",
          all(r.get("ratingType") == "ISSUER" and r.get("outlook") == "STABLE"
              and r.get("ratingAsOf") and r.get("solicited") is True for r in rows), str(rows)[:300])
    check("every fed row is flagged advisory INPUT (never an authoritative figure)",
          all(r.get("advisory") is True for r in rows), str([r.get("advisory") for r in rows]))
    check("every fed row starts PENDING the human gate",
          all(r.get("acceptanceStatus") == "PENDING" for r in rows),
          str([r.get("acceptanceStatus") for r in rows]))

    # ============================================================ 2. supersession is append-only
    print("\n== 2. APPEND-ONLY SUPERSESSION — a new SAME-agency rating supersedes, never overwrites ==")
    sp_first_id = by_agency["SP"]["id"]
    st, r3 = push(A, envelope(f"XR-{sfx}-SP2", "SP", "A", "2026-06-01", agency_name="S&P Global"))
    check("second S&P push accepted", st == 200 and (r3 or {}).get("accepted") is True, f"{st} {r3}")
    all_rows = register(A)
    check("the register GREW (3 rows total) — nothing was updated in place", len(all_rows) == 3,
          str(len(all_rows)))
    live2 = live_rows(A)
    live_sp = [r for r in live2 if r["agencyCode"] == "SP"]
    check("exactly ONE live S&P rating remains, and it is the NEW value 'A'",
          len(live_sp) == 1 and live_sp[0]["agencyScaleValue"] == "A",
          str([(r["agencyScaleValue"], r["ratingState"]) for r in live2 if r["agencyCode"] == "SP"]))
    check("Moody's LIVE rating is untouched by the S&P supersession",
          len([r for r in live2 if r["agencyCode"] == "MOODYS"
               and r["agencyScaleValue"] == "Ba1"]) == 1, str(live2)[:200])
    old = [r for r in all_rows if r["id"] == sp_first_id]
    check("the SUPERSEDED S&P row is RETAINED and still readable verbatim ('BBB')",
          len(old) == 1 and old[0]["agencyScaleValue"] == "BBB"
          and old[0]["ratingState"] == "SUPERSEDED",
          str(old[:1])[:300])
    check("the superseded row records WHICH row replaced it, and when",
          len(old) == 1 and old[0].get("supersededById") == live_sp[0]["id"]
          and old[0].get("supersededAt"), str(old[:1])[:300])
    st, sup = call("GET", f"{CP}/api/external-ratings/{A}/summary")
    sup = must(st, sup, "summary")
    check("summary reports 2 live / 3 total (history retained)",
          sup.get("liveCount") == 2 and sup.get("totalCount") == 3, str(sup))

    print("\n== 2b. A BACK-DATED rating is recorded as history and does NOT displace the newer one ==")
    st, r4 = push(A, envelope(f"XR-{sfx}-SP0", "SP", "BB", "2025-03-01", agency_name="S&P Global"))
    r4 = r4 or {}
    check("back-dated push accepted (vendor data is never silently dropped)",
          st == 200 and r4.get("accepted") is True, f"{st} {r4}")
    check("the warning explains it landed as HISTORY",
          any("does not supersede" in str(w).lower() for w in (r4.get("warnings") or [])),
          str(r4.get("warnings")))
    live3 = live_rows(A)
    live_sp3 = [r for r in live3 if r["agencyCode"] == "SP"]
    check("the LIVE S&P rating is STILL the newer 'A' (back-dated row did not displace it)",
          len(live_sp3) == 1 and live_sp3[0]["agencyScaleValue"] == "A",
          str([(r["agencyScaleValue"], r["ratingState"]) for r in live_sp3]))
    check("the back-dated row is in the register as SUPERSEDED history", len(register(A)) == 4,
          str(len(register(A))))

    # ============================================================ 3. idempotent replay
    print("\n== 3. IDEMPOTENT FEED — a replayed payload creates NO second row, and is not re-applied ==")
    before_count = len(register(A))
    replay = envelope(f"XR-{sfx}-SP2", "SP", "CCC", "2026-06-01", agency_name="SHOULD-NOT-OVERWRITE")
    replay["vendor"] = "SHOULD-NOT-OVERWRITE"
    st, rr = push(A, replay)
    rr = rr or {}
    check("replay of the same idempotencyKey returns duplicate=true",
          st == 200 and rr.get("duplicate") is True, f"{st} {rr}")
    check("register row count UNCHANGED after the replay (no duplicate row)",
          len(register(A)) == before_count, f"{len(register(A))} != {before_count}")
    live4 = [r for r in live_rows(A) if r["agencyCode"] == "SP"]
    check("stored S&P value UNCHANGED after the replay (NOT re-applied)",
          len(live4) == 1 and live4[0]["agencyScaleValue"] == "A", str(live4)[:200])
    check("stored vendor UNCHANGED after the replay",
          live4[0].get("sourceVendor") == "spglobal", str(live4[0].get("sourceVendor")))

    print("\n== 3b. Malformed payloads are clear 400s, never raw 500s and never silently coerced ==")
    st, _ = push(A, envelope("", "SP", "A", "2026-06-01"))
    check("blank idempotencyKey rejected with 400", st == 400, str(st))
    # An unrecognised scope must be REJECTED, not coerced to ISSUER: coercion would put an
    # instrument-level rating on the obligor's entity-level line and supersede the real one.
    st, _ = push(A, envelope(f"XR-{sfx}-BADSCOPE", "SP", "A", "2026-06-01",
                             scope="ISSUE_LONG_TERM", instrument="INE001A08123"))
    check("an unsupported ratingScope is rejected 400 (never reclassified onto the ISSUER line)",
          st == 400, str(st))
    st, _ = push(A, envelope(f"XR-{sfx}-NOINSTR", "SP", "A", "2026-06-01", scope="ISSUE"))
    check("an ISSUE-scope rating with no instrument is rejected 400 (it would collide with ISSUER)",
          st == 400, str(st))
    st, _ = push(A, envelope(f"XR-{sfx}-NODATE", "SP", "A", None))
    check("a missing ratingDate is rejected 400 (supersession is decided by as-of date)",
          st == 400, str(st))
    st, _ = push(A, envelope(f"XR-{sfx}-BADDATE", "SP", "A", "15/01/2026"))
    check("an unparseable ratingDate is rejected 400, not coerced to today", st == 400, str(st))
    check("none of the rejected payloads reached the register", len(register(A)) == before_count,
          f"{len(register(A))} != {before_count}")

    print("\n== 3c. An ISSUE-scope rating is its OWN version line, not a rival to the ISSUER one ==")
    st, ri = push(A, envelope(f"XR-{sfx}-ISS1", "SP", "BBB", "2026-06-20", scope="ISSUE",
                              instrument="INE001A08123"))
    check("the ISSUE-scope rating is accepted", st == 200 and (ri or {}).get("accepted") is True,
          f"{st} {ri}")
    sp_live = [r for r in live_rows(A) if r["agencyCode"] == "SP"]
    check("S&P now has TWO live rows — one ISSUER, one ISSUE — neither superseding the other",
          len(sp_live) == 2 and sorted(r["ratingType"] for r in sp_live) == ["ISSUE", "ISSUER"],
          str([(r["ratingType"], r["agencyScaleValue"], r["ratingState"]) for r in sp_live]))
    check("the ISSUE row records the instrument it rates",
          any(r["ratingType"] == "ISSUE" and r.get("issueIdentifier") == "INE001A08123"
              for r in sp_live), str(sp_live)[:300])
    check("the ISSUER row is still the newer 'A' (untouched by the issue rating)",
          any(r["ratingType"] == "ISSUER" and r["agencyScaleValue"] == "A" for r in sp_live),
          str(sp_live)[:300])

    # ============================================================ 4. UNMAPPED is never guessed
    print("\n== 4. NOTHING IS GUESSED — an unauthored agency value stays UNMAPPED ==")
    u_id, U = new_cp(f"U{sfx}")
    # 'AAAX' is not on the S&P scale the master authors; 'ZZRATER' has no master at all.
    st, ru1 = push(U, envelope(f"XR-{sfx}-U1", "SP", "AAAX", "2026-04-01"))
    check("push of an unauthored S&P value is accepted (recorded, not rejected)",
          st == 200 and (ru1 or {}).get("accepted") is True, f"{st} {ru1}")
    st, ru2 = push(U, envelope(f"XR-{sfx}-U2", "ZZRATER", "A", "2026-04-01", vendor="zzrater"))
    check("push from an agency with NO equivalence master is accepted (recorded)",
          st == 200 and (ru2 or {}).get("accepted") is True, f"{st} {ru2}")
    urows = {r["agencyCode"]: r for r in live_rows(U)}
    check("the unauthored S&P value is recorded UNMAPPED",
          urows.get("SP", {}).get("equivalenceStatus") == "UNMAPPED",
          str(urows.get("SP", {}).get("equivalenceStatus")))
    check("UNMAPPED carries a NULL internal grade — it did NOT resolve to a nearby grade",
          urows.get("SP", {}).get("internalEquivalentGrade") is None
          and urows.get("SP", {}).get("equivalenceNotch") is None,
          str(urows.get("SP", {})))
    check("the unknown AGENCY is also UNMAPPED with a NULL internal grade",
          urows.get("ZZRATER", {}).get("equivalenceStatus") == "UNMAPPED"
          and urows.get("ZZRATER", {}).get("internalEquivalentGrade") is None,
          str(urows.get("ZZRATER", {})))
    st, usum = call("GET", f"{CP}/api/external-ratings/{U}/summary")
    usum = must(st, usum, "unmapped summary")
    check("the register REPORTS both unmapped agency values explicitly",
          sorted(usum.get("unmappedAgencyValues") or []) == sorted(["SP:AAAX", "ZZRATER:A"]),
          str(usum.get("unmappedAgencyValues")))
    st, ueq = call("GET", f"{CP}/api/external-ratings/{U}/equivalence")
    ueq = must(st, ueq, "unmapped equivalence view")
    check("the equivalence view explains WHY each value is unmapped (no silent failure)",
          all(v.get("notes") for v in ueq), str(ueq)[:300])
    ures = ecra(U)
    check("an all-UNMAPPED obligor resolves NOTHING for the ECRA path",
          ures.get("resolved") is False and ures.get("internalEquivalentGrade") is None
          and ures.get("ecraRiskWeight") is None, str(ures)[:300])
    check("the ECRA resolution says UNMAPPED is why, and declares capital unchanged",
          "unmapped" in str(ures.get("reason", "")).lower()
          and ures.get("authoritativeCapitalUnchanged") is True, str(ures.get("reason")))

    # ============================================================ 5. human gate + SoD
    print("\n== 5. HUMAN GATE — a fed rating does not feed the ECRA path until a human ACCEPTS it ==")
    gated = ecra(A)
    check("with every rating still PENDING, the ECRA path consumes NOTHING",
          gated.get("resolved") is False, str(gated)[:300])
    check("the gate is reported as the reason, and is policy-driven",
          gated.get("humanAcceptanceRequired") is True
          and any("acceptance gate" in str(n).lower() for n in (gated.get("notes") or [])),
          str(gated.get("notes"))[:300])
    sp_live_id = live_for(A, "SP")[0]["id"]
    md_live_id = live_for(A, "MOODYS")[0]["id"]
    st, _ = call("POST", f"{CP}/api/external-ratings/records/{sp_live_id}/accept",
                 {"note": "self-approval attempt"}, actor="feed.interface")
    check("SoD: whoever SUPPLIED the rating cannot also accept it (403)", st == 403, str(st))
    st, acc = call("POST", f"{CP}/api/external-ratings/records/{sp_live_id}/accept",
                   {"note": "verified against the agency press release"}, actor="credit.officer")
    acc = must(st, acc, "accept S&P rating")
    check("a named human ACCEPTED the S&P rating (stamped with who and when)",
          acc.get("acceptanceStatus") == "ACCEPTED" and acc.get("acceptedBy") == "credit.officer"
          and acc.get("acceptedAt"), str(acc)[:200])
    st, _dup = call("POST", f"{CP}/api/external-ratings/records/{sp_live_id}/accept",
                       {"note": "again"}, actor="credit.officer2")
    check("a second decision on an already-decided rating is a clear 409", st == 409, str(st))
    st, rej = call("POST", f"{CP}/api/external-ratings/records/{md_live_id}/reject",
                   {"note": "not the rated entity"}, actor="credit.officer")
    rej = must(st, rej, "reject Moody's rating")
    check("a REJECTED rating is retained in the register, not deleted",
          rej.get("acceptanceStatus") == "REJECTED"
          and any(r["id"] == md_live_id for r in register(A)), str(rej)[:200])

    # ============================================================ 6. ECRA fed from the pack
    print("\n== 6. ECRA — the resolved bucket + risk weight come from the ECRA_MAPPING PACK itself ==")
    res = ecra(A)
    check("with one ACCEPTED, MAPPED rating the ECRA path resolves",
          res.get("resolved") is True and res.get("agencyCode") == "SP", str(res)[:300])
    check("resolved onto the internal master ladder (S&P 'A' -> internal 'A')",
          res.get("agencyScaleValue") == "A" and res.get("internalEquivalentGrade") == "A"
          and res.get("equivalenceStatus") == "MAPPED", str(res)[:300])
    check("the REJECTED Moody's rating is excluded from selection",
          res.get("agencyCode") != "MOODYS"
          and any("rejected" in str(n).lower() for n in (res.get("notes") or [])),
          str(res.get("notes"))[:300])
    expected_bucket = PACK_BUCKETS.get("A")
    expected_weight = PACK_CORPORATE.get(expected_bucket)
    check("the bucket is EXACTLY the pack's internal_grade_to_bucket entry",
          res.get("ecraBucket") == expected_bucket,
          f"{res.get('ecraBucket')} != {expected_bucket}")
    check("the risk weight is EXACTLY the pack's corporate-table number (no code constant)",
          res.get("ecraRiskWeight") == expected_weight,
          f"{res.get('ecraRiskWeight')} != {expected_weight}")
    check("the resolution names the pack code + version it read",
          res.get("ecraPackCode") == ecra_pack.get("code")
          and res.get("ecraPackVersion") == ecra_pack.get("version"), str(res)[:300])
    bank_res = ecra(A, "BANK")
    check("the BANK exposure class reads the pack's BANK table instead",
          bank_res.get("ecraTable") == "bank"
          and bank_res.get("ecraRiskWeight")
          == ((ecra_pack.get("payload") or {}).get("bank") or {}).get(expected_bucket),
          str(bank_res)[:300])
    check("every ECRA resolution declares the authoritative capital figure UNCHANGED",
          res.get("authoritativeCapitalUnchanged") is True
          and bank_res.get("authoritativeCapitalUnchanged") is True, str(res)[:200])

    # ============================================================ 7. simulated provider PULL
    print("\n== 7. SIMULATED PROVIDER PULL — deterministic, no egress, marked 'simulated' ==")
    p_id, P = new_cp(f"P{sfx}")
    st, pr = call("POST", f"{CP}/api/external-ratings/{P}/ingest/pull?agency=SP", actor="feed.scheduler")
    pr = pr or {}
    check("PULL accepted (200, accepted=true)", st == 200 and pr.get("accepted") is True, f"{st} {pr}")
    prow = live_rows(P)
    check("exactly one pulled row, carrying a value from the AGENCY'S OWN S&P scale",
          len(prow) == 1 and prow[0].get("agencyScaleValue") in ORIGINAL_SP_PAYLOAD["scaleMap"],
          str(prow)[:300])
    check("provenance vendor marks 'simulated' (no external system was called)",
          "simulated" in str(prow[0].get("sourceVendor", "")).lower(), str(prow[0].get("sourceVendor")))
    check("pulled row stamped sourceSystem RATING_AGENCY, advisory, PENDING the human gate",
          prow[0].get("sourceSystem") == "RATING_AGENCY" and prow[0].get("advisory") is True
          and prow[0].get("acceptanceStatus") == "PENDING", str(prow[0])[:300])
    st, pr2 = call("POST", f"{CP}/api/external-ratings/{P}/ingest/pull?agency=SP", actor="feed.scheduler")
    check("re-PULLing the same subject is an idempotent duplicate (deterministic simulator)",
          st == 200 and (pr2 or {}).get("duplicate") is True, f"{st} {pr2}")
    check("re-PULL created no second row", len(live_rows(P)) == 1, str(len(live_rows(P))))

    # ============================================================ 8. governance stamping
    print("\n== 8. GOVERNANCE STAMPING — the feed is SYSTEM, never AI; the acceptance is HUMAN ==")
    st, feed_events = call("GET",
                           f"{CP}/api/audit?subjectType=ExternalRating&subjectId={sp_live_id}")
    feed_events = must(st, feed_events, "audit for the fed rating")
    ingested = [e for e in feed_events if e.get("eventType") == "EXTERNAL_RATING_INGESTED"]
    accepted_ev = [e for e in feed_events if e.get("eventType") == "EXTERNAL_RATING_ACCEPTED"]
    check("the ingest is stamped on the trail", len(ingested) == 1, str(len(ingested)))
    check("the ingest actorType is SYSTEM (a provider feed is not a human decision)",
          ingested and ingested[0].get("actorType") == "SYSTEM",
          str(ingested[0].get("actorType") if ingested else None))
    check("NO event for a fed rating is ever stamped AI",
          not any(e.get("actorType") == "AI" for e in feed_events),
          str([e.get("actorType") for e in feed_events]))
    check("the ingest detail declares advisory + no authoritative figure moved",
          ingested and (ingested[0].get("detail") or {}).get("advisory") in (True, "true")
          and str((ingested[0].get("detail") or {}).get("authoritativeFigureMoved")).lower() == "false",
          str(ingested[0].get("detail") if ingested else None)[:300])
    check("the acceptance is stamped HUMAN with the named actor",
          accepted_ev and accepted_ev[0].get("actorType") == "HUMAN"
          and accepted_ev[0].get("actor") == "credit.officer",
          str(accepted_ev[:1])[:300])

    # ============================================================ 9. the mapping is CONFIG
    print("\n== 9. THE MAPPING IS CONFIG — re-authoring the master MOVES the resolved grade ==")
    before_eq = ecra(A)
    check("baseline: S&P 'A' resolves to internal 'A' under the seeded master",
          before_eq.get("internalEquivalentGrade") == "A", str(before_eq)[:200])
    moved = copy.deepcopy(ORIGINAL_SP_PAYLOAD)
    moved["scaleMap"]["A"] = "BBB"          # re-notch S&P 'A' one grade down
    moved["scaleMap"].pop("BBB", None)      # and withdraw the 'BBB' equivalence entirely
    approved = author_sp_equivalence(moved)
    check("the re-authored SP equivalence went through maker-checker to ACTIVE v2+",
          approved.get("status") == "ACTIVE" and approved.get("version") >= 2, str(approved)[:200])
    after_eq = ecra(A)
    check("the RESOLVED internal grade MOVED with the config (A -> BBB) — no code changed",
          after_eq.get("internalEquivalentGrade") == "BBB", str(after_eq)[:300])
    check("the ECRA bucket + risk weight moved with it, still read from the pack",
          after_eq.get("ecraBucket") == PACK_BUCKETS.get("BBB")
          and after_eq.get("ecraRiskWeight") == PACK_CORPORATE.get(PACK_BUCKETS.get("BBB")),
          str(after_eq)[:300])
    st, refreshed = call("POST", f"{CP}/api/external-ratings/{A}/equivalence/refresh",
                         actor="config.ops")
    refreshed = must(st, refreshed, "refresh equivalence")
    sp_ref = [r for r in refreshed if r["agencyCode"] == "SP" and r["ratingType"] == "ISSUER"]
    check("the stored snapshot can be re-stamped from the current master (no provider re-fetch)",
          sp_ref and sp_ref[0].get("internalEquivalentGrade") == "BBB"
          and sp_ref[0].get("equivalenceMasterVersion") == approved.get("version"),
          str(sp_ref[:1])[:300])
    st, refresh_events = call("GET", f"{CP}/api/audit?subjectType=Counterparty&subjectId={A}"
                                     "&eventType=EXTERNAL_RATING_EQUIVALENCE_REFRESHED")
    refresh_events = must(st, refresh_events, "refresh audit")
    check("the refresh is a WRITE stamped with the named X-Actor who applied it",
          refresh_events and refresh_events[0].get("actor") == "config.ops"
          and refresh_events[0].get("actorType") == "HUMAN", str(refresh_events[:1])[:300])
    st, wdrawn = push(A, envelope(f"XR-{sfx}-SP3", "SP", "BBB", "2026-07-01"))
    check("a value whose equivalence was WITHDRAWN by the re-author is still ingested",
          st == 200 and (wdrawn or {}).get("accepted") is True, f"{st} {wdrawn}")
    wrow = live_for(A, "SP")
    check("that value is UNMAPPED with a NULL grade (never snapped onto a neighbour)",
          len(wrow) == 1 and wrow[0].get("equivalenceStatus") == "UNMAPPED"
          and wrow[0].get("internalEquivalentGrade") is None, str(wrow[:1])[:300])
    check("and with its equivalence withdrawn it feeds NOTHING to the ECRA path",
          ecra(A).get("resolved") is False, str(ecra(A))[:300])

    # ============================================================ 10. capital is UNMOVED
    print("\n== 10. CAPITAL IS UNMOVED — an obligor with NO external rating is byte-identical ==")
    n_id, N = new_cp(f"N{sfx}")
    nref = new_deal(f"N{sfx}", n_id, N)
    n_rating_before = rate(nref)
    cap_before = capital(nref)
    figs_before = capital_figures(cap_before)
    check("baseline capital computed for the un-rated-externally obligor",
          figs_before[0] is not None and figs_before[2] is not None, str(figs_before))
    nres = ecra(N)
    check("that obligor resolves NO external rating (nothing is fed)",
          nres.get("resolved") is False and nres.get("ecraRiskWeight") is None, str(nres)[:300])
    check("the resolution says so in words, and declares capital unchanged",
          "no eligible external rating" in str(nres.get("reason", "")).lower()
          and nres.get("authoritativeCapitalUnchanged") is True, str(nres.get("reason")))
    st, _bad = push("CP-NO-SUCH-REFERENCE", envelope(f"XR-{sfx}-X", "SP", "A", "2026-01-01"))
    check("a feed against an unknown counterparty reference is a clean 404", st == 404, str(st))

    # Run a FULL feed + human-accept lifecycle on ANOTHER obligor, then recompute THIS one's capital.
    st, pfeed = push(P, envelope(f"XR-{sfx}-P2", "MOODYS", "Aa2", "2026-06-15", vendor="moodys"))
    must(st, pfeed, "feed a second agency onto the pulled obligor")
    p_md_id = live_for(P, "MOODYS")[0]["id"]
    st, pacc = call("POST", f"{CP}/api/external-ratings/records/{p_md_id}/accept",
                    {"note": "accepted"}, actor="credit.officer")
    must(st, pacc, "accept the second obligor's rating")
    pres = ecra(P)
    check("the OTHER obligor's external rating resolved for the ECRA projection",
          pres.get("resolved") is True and pres.get("internalEquivalentGrade") == "AA",
          str(pres)[:300])
    cap_after = capital(nref)
    check("BYTE-IDENTICAL capital risk weight for an obligor with NO external rating",
          capital_figures(cap_after) == figs_before,
          f"{capital_figures(cap_after)} != {figs_before}")
    check("baseRiskWeight + appliedRiskWeight identical to the digit",
          cap_after.get("baseRiskWeight") == cap_before.get("baseRiskWeight")
          and cap_after.get("appliedRiskWeight") == cap_before.get("appliedRiskWeight"),
          f"{cap_after.get('baseRiskWeight')}/{cap_after.get('appliedRiskWeight')} vs "
          f"{cap_before.get('baseRiskWeight')}/{cap_before.get('appliedRiskWeight')}")
    check("the ECRA pack code + version the capital figure cites are unchanged",
          cap_after.get("ecraPackCode") == cap_before.get("ecraPackCode")
          and cap_after.get("ecraPackVersion") == cap_before.get("ecraPackVersion"),
          f"{cap_after.get('ecraPackCode')} v{cap_after.get('ecraPackVersion')}")

    print("\n== 10b. Even an obligor WITH accepted external ratings keeps its capital figure ==")
    e_id, E = new_cp(f"E{sfx}")
    eref = new_deal(f"E{sfx}", e_id, E)
    e_rating_before = rate(eref)
    ecap_before = capital(eref)
    st, er = push(E, envelope(f"XR-{sfx}-E1", "MOODYS", "Caa1", "2026-05-01", vendor="moodys"))
    must(st, er, "push Moody's rating for E")
    e_row_id = live_rows(E)[0]["id"]
    st, eacc = call("POST", f"{CP}/api/external-ratings/records/{e_row_id}/accept",
                    {"note": "accepted"}, actor="credit.officer")
    eacc = must(st, eacc, "accept E rating")
    eres = ecra(E)
    check("a deep sub-investment-grade external rating IS resolved for the ECRA projection",
          eres.get("resolved") is True and eres.get("internalEquivalentGrade") == "CCC",
          str(eres)[:300])
    ecap_after = capital(eref)
    check("the AUTHORITATIVE capital risk weight is BYTE-IDENTICAL after the external rating",
          capital_figures(ecap_after) == capital_figures(ecap_before),
          f"{capital_figures(ecap_after)} != {capital_figures(ecap_before)}")
    check("the authoritative risk weight still tracks the INTERNAL final grade, not the external one",
          (ecap_after.get("trace") or {}).get("finalGrade") == e_rating_before[1],
          f"{(ecap_after.get('trace') or {}).get('finalGrade')} vs {e_rating_before[1]}")
    check("the internal final grade DIFFERS from the external equivalent — proving no bleed-through",
          e_rating_before[1] != eres.get("internalEquivalentGrade"),
          f"internal={e_rating_before[1]} externalEquivalent={eres.get('internalEquivalentGrade')}")

    # ============================================================ 11. closing invariants
    print("\n== 11. CLOSING INVARIANTS — an external rating is NOT an internal one ==")
    figs = rating_figures(eref)
    check("internal modelGrade BYTE-IDENTICAL after the external feed ran",
          figs[0] == e_rating_before[0], f"{figs[0]} != {e_rating_before[0]}")
    check("internal finalGrade BYTE-IDENTICAL after the external feed ran",
          figs[1] == e_rating_before[1], f"{figs[1]} != {e_rating_before[1]}")
    check("internal PD BYTE-IDENTICAL after the external feed ran",
          figs[2] == e_rating_before[2], f"{figs[2]} != {e_rating_before[2]}")
    check("internal LGD + EAD + modelScore BYTE-IDENTICAL after the external feed ran",
          figs[3:] == e_rating_before[3:], f"{figs[3:]} vs {e_rating_before[3:]}")
    check("the un-fed obligor's internal rating is also untouched",
          rating_figures(nref) == n_rating_before,
          f"{rating_figures(nref)} != {n_rating_before}")
    st, cp_after = call("GET", f"{CP}/api/counterparties/{e_id}")
    cp_after = must(st, cp_after, "counterparty after feed")
    check("the obligor's own free-form externalRatings profile list was NOT written by the feed",
          (cp_after.get("externalRatings") or []) == [], str(cp_after.get("externalRatings")))

finally:
    print("\n== restoring the seeded SP equivalence master ==")
    restore_sp_equivalence()

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
