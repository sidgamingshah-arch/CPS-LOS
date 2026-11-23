#!/usr/bin/env python3
"""E2E: financial-spread version timeline (append-only; figure path untouched).

Proves the SpreadVersion timeline in origination-service:
  - every POST /spread appends an immutable version (who / when / source / note),
  - resubmission versions keep the earlier snapshot byte-identical,
  - the live analysis equals the latest version's snapshot figures,
  - confirm stamps the LATEST version only,
  - rating still succeeds off the untouched live spread (grade parity with a
    non-versioned deal is proven by the untouched main regression).

And the FINANCIALS LOCK (REVIEW-ASSESSMENT 5.3.8), in both directions:
  - STATUS: a deal the REAL route moves to PENDING_APPROVAL (status DERIVED, basis LIFECYCLE — no
    status PATCH, P0-2c) refuses POST /spread, POST /spread/from-extraction and the cell override
    with 409 FINANCIALS_LOCKED naming the decision; every cell, the ratios, the version timeline
    and GET /risk/api/risk/{ref} (grade, PD, LGD, rate, RAROC) are byte-identical afterwards.
  - DECISION: a deal ROUTED for approval (credit decision PENDING_APPROVAL) refuses the same three
    writes with 409 naming the decision. The editable direction is a FRESH un-routed deal (INTAKE,
    basis ORIGINATION), which spreads 200 (never "PATCH back to PRICING", which would certify the
    bypass; no status is typed anywhere in this suite).
  - SIMULATED: confirmSpread on a spread holding a cell with sourceDocument SIMULATED is 409 ("Demo
    data cannot become a spread of record"); the non-simulated control confirms 200. §10b: the marker
    with a trailing U+00A0 / U+200B / U+202F, a leading U+FEFF or an interior U+200D is stored verbatim
    and still refused (409 SIMULATED_SPREAD) — trim() let those through; a source whose name merely
    starts with SIMULATED confirms 200.
  - FinExtract: up -> adopting a READY run onto a locked deal is 409 and the run stays READY; down ->
    a start is 502 naming the Doc Intelligence fallback. Either way the fallback's from-extraction
    honours the lock and refuses a SYNTHETIC extraction (409 SYNTHETIC_EXTRACTION).
"""
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
ROOT = Path(__file__).resolve().parents[1]
FS_PDF = ROOT / "docs" / "demo-case" / "documents" / "01_Audited_Financial_Statements_FY2025.pdf"
TOKEN = str(int(time.time() * 1000))[-8:]


def _send(req, timeout=60):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, txt


def call(method, path, body=None, actor="test.user", expect=None):
    url = GW + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    return _send(req)


def upload(path, name, data, actor, ctype, declared=None):
    """multipart/form-data POST of real file bytes (+ an optional declaredType part)."""
    b = "----sv" + uuid.uuid4().hex
    parts = []
    if declared:
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="declaredType"\r\n\r\n{declared}\r\n'.encode())
    parts.append((f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                  f"Content-Type: {ctype}\r\n\r\n").encode() + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    req = urllib.request.Request(GW + path, data=b"".join(parts), method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={b}")
    req.add_header("X-Actor", actor)
    return _send(req, timeout=120)


def msg(b):
    return (b or {}).get("message", "") if isinstance(b, dict) else str(b)


def must(st, b, what):
    if st != 200:
        print(f"  HARD ERROR {what}: HTTP {st} {str(b)[:400]}")
        print(f"\nRESULT: {PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return b


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def fill_min_profile(cp_id, actor):
    # IN-RBI borrower-profile hard gate: the 3 mandatory profile tabs must be set
    # before CDD sign-off (kyc/verify), else verify -> 409. Full-object PUT; not SoD-gated.
    call("PUT", f"/counterparty/api/counterparties/{cp_id}/profile",
         {"incorporationDate": "2015-06-01", "ownershipType": "PRIVATE",
          "customerRiskCategory": "MEDIUM"}, actor=actor)


def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    def line(v):
        return {"value": v, "sourceDocument": "Aurora_audited_financials_FY24.pdf",
                "sourcePage": "P9", "coordinates": "tbl2", "confidence": 0.96}
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex), "DEPRECIATION": line(dep),
        "INTEREST_EXPENSE": line(intexp), "TAX": line(tax), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
        "CASH": line(cash), "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
        "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def revenue_of(analysis_like):
    """REVENUE value of the latest period from a SpreadAnalysis-shaped dict."""
    for c in (analysis_like or {}).get("periods", [{}])[0].get("lines", []):
        if c.get("taxonomyKey") == "REVENUE":
            return c.get("value")
    return None


print("== 1. Onboard counterparty (KYC-verified) ==")
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Aurora Textiles Pvt Ltd", "legalForm": "PRIVATE_LTD",
    "registrationNo": "U17110MH2012PTC556677", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
    "sector": "MANUFACTURING", "country": "IN", "listedEntity": False, "regulatedFi": False,
    "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
    actor="rm.user")
check("counterparty created", st == 200 and cp and "id" in cp, f"{st} {cp}")
cp_id = cp["id"]
st, hits = call("POST", f"/counterparty/api/counterparties/{cp_id}/screening/run", actor="compliance.officer")
check("screening ran", st == 200, f"{st}")
for h in (hits or []):
    call("POST", f"/counterparty/api/counterparties/screening/{h['id']}/disposition",
         {"disposition": "FALSE_POSITIVE", "note": "no secondary identifier match"}, actor="compliance.officer")
fill_min_profile(cp_id, "rm.user")
st, cp = call("POST", f"/counterparty/api/counterparties/{cp_id}/kyc/verify", actor="compliance.officer")
check("KYC verified", st == 200 and cp.get("kycStatus") == "VERIFIED", f"{st} {cp}")

print("== 2. Application ==")
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp_id, "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 500_000_000, "currency": "INR", "tenorMonths": 48, "purpose": "Capacity expansion",
    "collateralType": "PROPERTY", "collateralValue": 400_000_000, "secured": True}, actor="rm.user")
check("application created", st == 200 and app and "reference" in app, f"{st} {app}")
ref = app["reference"]

print("== 3. Spread v1 (analyst.one) ==")
st, a1 = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9, 2.8e9, 0.7e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9)]},
    actor="analyst.one")
check("spread v1 generated (2 periods)", st == 200 and len(a1["periods"]) == 2, f"{st}")

st, vs = call("GET", f"/origination/api/applications/{ref}/spread/versions")
check("timeline has exactly 1 version after v1", st == 200 and len(vs) == 1, f"{st} {vs}")
v1 = vs[0]
check("v1 versionNo == 1", v1["versionNo"] == 1, str(v1))
check("v1 createdBy analyst.one", v1["createdBy"] == "analyst.one", str(v1.get("createdBy")))
check("v1 source derived MANUAL (first spread)", v1["source"] == "MANUAL", str(v1.get("source")))
check("v1 unconfirmed and timestamped", v1["confirmed"] is False and v1.get("createdAt"), str(v1))
check("timeline row carries no snapshot payload", "snapshot" not in v1, str(v1.keys()))

print("== 4. Spread v2 — resubmission with changed numbers (analyst.two) ==")
st, a2 = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
    period("FY2024", 6e9, 3.7e9, 1.0e9, 0.22e9, 0.15e9, 0.15e9, 6.5e9, 2.8e9, 0.7e9, 1.6e9, 0.5e9, 1.2e9, 0.2e9, 3.1e9, 0.9e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9)],
    "note": "restated FY24 audited figures"}, actor="analyst.two")
check("spread v2 generated", st == 200 and len(a2["periods"]) == 2, f"{st}")

st, vs = call("GET", f"/origination/api/applications/{ref}/spread/versions")
check("timeline has exactly 2 versions after resubmission", st == 200 and len(vs) == 2, f"{st} {vs}")
check("timeline ordered v1 then v2", [v["versionNo"] for v in vs] == [1, 2], str([v["versionNo"] for v in vs]))
check("authors preserved per version",
      vs[0]["createdBy"] == "analyst.one" and vs[1]["createdBy"] == "analyst.two",
      str([v["createdBy"] for v in vs]))
check("v2 source derived RESUBMISSION", vs[1]["source"] == "RESUBMISSION", str(vs[1].get("source")))
check("v2 note recorded", vs[1].get("note") == "restated FY24 audited figures", str(vs[1].get("note")))

print("== 5. Snapshots: live analysis == v2, v1 history immutable ==")
st, d2 = call("GET", f"/origination/api/applications/{ref}/spread/versions/2")
check("v2 snapshot fetched", st == 200 and d2.get("snapshot"), f"{st}")
st, live = call("GET", f"/origination/api/applications/{ref}/analysis")
check("live analysis fetched", st == 200, f"{st}")
live_rev, snap2_rev = revenue_of(live), revenue_of(d2["snapshot"])
check("live REVENUE equals v2 snapshot REVENUE (= 6e9)",
      live_rev is not None and snap2_rev is not None
      and abs(live_rev - snap2_rev) < 1e-6 and abs(snap2_rev - 6e9) < 1,
      f"live={live_rev} snap={snap2_rev}")
st, d1 = call("GET", f"/origination/api/applications/{ref}/spread/versions/1")
check("v1 snapshot fetched", st == 200 and d1.get("snapshot"), f"{st}")
check("v1 snapshot REVENUE still 5e9 (append-only history unchanged by resubmission)",
      abs((revenue_of(d1["snapshot"]) or 0) - 5e9) < 1, str(revenue_of(d1["snapshot"])))
st, _ = call("GET", f"/origination/api/applications/{ref}/spread/versions/99")
check("missing version returns 404", st == 404, f"{st}")

print("== 6. Confirm stamps the LATEST version ==")
st, app = call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="analyst.one")
check("spread confirmed (live gate unchanged)", st == 200 and app["spreadConfirmed"], f"{st}")
st, vs = call("GET", f"/origination/api/applications/{ref}/spread/versions")
check("latest version (v2) stamped confirmed by analyst.one",
      st == 200 and vs[1]["confirmed"] is True and vs[1]["confirmedBy"] == "analyst.one"
      and vs[1].get("confirmedAt"), str(vs[1]))
check("earlier version (v1) remains unconfirmed", vs[0]["confirmed"] is False and not vs[0].get("confirmedBy"),
      str(vs[0]))

print("== 7. Rating still succeeds off the untouched live spread ==")
st, rating = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
check("rating produced (200)", st == 200, f"{st} {rating}")
check("finalGrade non-null", bool(rating and rating.get("finalGrade")), str((rating or {}).get("finalGrade")))


# ============================================================ financials lock helpers
def canon(x):
    return json.dumps(x, sort_keys=True)


def figures(r):
    """The authoritative figures the invariant names, from GET /risk/api/risk/{ref}."""
    rt, pr = (r or {}).get("rating") or {}, (r or {}).get("pricing") or {}
    return {"finalGrade": rt.get("finalGrade"), "pd": rt.get("pd"), "lgd": rt.get("lgd"),
            "recommendedRate": pr.get("recommendedRate"), "raroc": pr.get("raroc")}


def snapshot(r):
    """Everything a financials write could move: cells + ratios, the version timeline, the deal row
    and the risk view. GET /risk/api/risk/{ref} is the risk-service summary (there is no /summary)."""
    st_a, an = call("GET", f"/origination/api/applications/{r}/analysis")
    st_v, vs = call("GET", f"/origination/api/applications/{r}/spread/versions")
    st_d, deal = call("GET", f"/origination/api/applications/{r}")
    st_r, risk = call("GET", f"/risk/api/risk/{r}")
    return {"status": (st_a, st_v, st_d, st_r), "analysis": canon(an), "versions": canon(vs),
            "spreadConfirmed": (deal or {}).get("spreadConfirmed"), "appStatus": (deal or {}).get("status"),
            "risk": canon(risk), "figures": figures(risk)}


def non_vacuous(label, snap):
    f = snap["figures"]
    check(f"{label}: the invariant has a subject — analysis, versions, deal and GET /risk/api/risk/{{ref}} all 200",
          snap["status"] == (200, 200, 200, 200), str(snap["status"]))
    check(f"{label}: ...and the rating AND pricing are non-null (grade, PD, LGD, rate, RAROC all present)",
          all(v is not None for v in f.values()), str(f))


def same(label, before, after):
    check(f"{label}: every cell + ratio byte-identical (GET /analysis)", before["analysis"] == after["analysis"])
    check(f"{label}: the spread version timeline is unchanged (no version recorded)",
          before["versions"] == after["versions"])
    check(f"{label}: spreadConfirmed and the deal status are unchanged",
          (before["spreadConfirmed"], before["appStatus"]) == (after["spreadConfirmed"], after["appStatus"]),
          f"{(before['spreadConfirmed'], before['appStatus'])} -> {(after['spreadConfirmed'], after['appStatus'])}")
    check(f"{label}: authoritative grade / PD / LGD / rate / RAROC byte-identical",
          before["figures"] == after["figures"], f"{before['figures']} -> {after['figures']}")
    check(f"{label}: the whole risk view is byte-identical", before["risk"] == after["risk"])


def revenue_cell_id(r):
    st_a, an = call("GET", f"/origination/api/applications/{r}/analysis")
    for c in ((an or {}).get("periods") or [{}])[0].get("lines", []):
        if c.get("taxonomyKey") == "REVENUE" and not c.get("derived"):
            return c.get("id")
    return None


def new_deal(tag, amount):
    st, c = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Aurora Lock {tag} {TOKEN} Pvt Ltd", "legalForm": "PRIVATE_LTD",
        "registrationNo": f"U17110MH2012PTC{tag[:2]}{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN", "listedEntity": False,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    c = must(st, c, f"counterparty {tag}")
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": c["id"], "counterpartyRef": c["reference"], "counterpartyName": c["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 48, "purpose": f"lock e2e {tag}",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.2, "secured": True}, actor="rm.user")
    return must(st, a, f"application {tag}")["reference"]


SPREAD_BODY = {"periods": [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9, 2.8e9, 0.7e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9)]}
# A REAL statement, uploaded as text: the content parser reads these values off their lines, so the
# confirmed extraction is a genuine reading (never synthetic) and from-extraction's refusal below is
# the LOCK, not "no usable extraction".
FS_TEXT = ("Audited Financial Statements FY2025\n"
           "Revenue from operations: INR 5,400,000,000\n"
           "Cost of materials consumed: INR 3,400,000,000\n"
           "Net worth: INR 2,800,000,000\n").encode()


def confirmed_fs_extraction(r, actor_confirm="analyst.two"):
    """Upload the statement text (auto-extracts), confirm the newest SUGGESTED extraction, return it."""
    st, d = upload(f"/origination/api/applications/{r}/documents/upload", "Aurora_FY2025_statement.txt",
                   FS_TEXT, "analyst.user", "text/plain", declared="FINANCIAL_STATEMENT")
    d = must(st, d, "upload statement text")
    st, exs = call("GET", f"/origination/api/doc-intel/documents/{d['id']}/extractions")
    exs = must(st, exs, "extractions")
    sug = next((e for e in exs if e.get("status") == "SUGGESTED"), None)
    if sug is None:
        must(0, exs, "the upload auto-created no SUGGESTED extraction")
    check("the uploaded statement text auto-extracted a SUGGESTED, text-derived (non-synthetic) extraction",
          sug is not None and sug.get("synthetic") is False and sug.get("sourceStatus") == "TEXT",
          str({k: (sug or {}).get(k) for k in ("status", "model", "synthetic", "sourceStatus")}))
    st, c = call("POST", f"/origination/api/doc-intel/extractions/{sug['id']}/confirm",
                 {"note": "lock e2e"}, actor=actor_confirm)
    return must(st, c, "confirm extraction")


def refuse_all(label, r, ext_id, expect_text):
    """The three financials writes: each 409, each naming the lock."""
    st, b = call("POST", f"/origination/api/applications/{r}/spread", SPREAD_BODY, actor="analyst.two")
    check(f"{label}: POST /spread is 409 FINANCIALS_LOCKED", st == 409 and "FINANCIALS_LOCKED" in msg(b), f"{st} {msg(b)}")
    check(f"{label}: ...and the refusal says {expect_text!r}", expect_text in msg(b), msg(b))
    body = {"extractionId": ext_id} if ext_id else {}
    st, b = call("POST", f"/origination/api/applications/{r}/spread/from-extraction", body, actor="analyst.two")
    check(f"{label}: POST /spread/from-extraction is 409 FINANCIALS_LOCKED (checked before the extraction is read)",
          st == 409 and "FINANCIALS_LOCKED" in msg(b), f"{st} {msg(b)}")
    cid = revenue_cell_id(r)
    st, b = call("PATCH", f"/origination/api/applications/spread/cells/{cid}/override",
                 {"value": 1.0, "reason": "lock probe — must be refused"}, actor="analyst.two")
    check(f"{label}: PATCH cell override is 409 FINANCIALS_LOCKED (an override clears a confirmed spread too)",
          cid is not None and st == 409 and "FINANCIALS_LOCKED" in msg(b), f"cell={cid} {st} {msg(b)}")


# ============================================================ 8. lock: STATUS direction
print("== 8. Financials lock — a deal ROUTED to PENDING_APPROVAL (status derived) refuses every financials write ==")
must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro"), "rating confirm")
must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
ext_locked = confirmed_fs_extraction(ref)
before8 = snapshot(ref)
non_vacuous("§8", before8)
check("§8 precondition: the spread is CONFIRMED before the status moves", before8["spreadConfirmed"] is True,
      str(before8["spreadConfirmed"]))
# The status is DERIVED, never typed (P0-2c, LIFECYCLE-PLAN §7.3): the REAL route moves the deal to
# PENDING_APPROVAL (basis LIFECYCLE, statusDecisionId = the routed decision) — no status PATCH.
st, dec8 = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
dec8 = must(st, dec8, "route the §8 deal")
before8 = snapshot(ref)      # re-read: the route itself is the only change allowed to show
st, app8 = call("GET", f"/origination/api/applications/{ref}")
check("§8: the ROUTE moved the deal to PENDING_APPROVAL — DERIVED from the routed decision (basis LIFECYCLE, "
      "statusDecisionId = the routed id), nobody typed it",
      dec8.get("status") == "PENDING_APPROVAL" and before8["appStatus"] == "PENDING_APPROVAL"
      and (app8 or {}).get("statusBasis") == "LIFECYCLE"
      and (app8 or {}).get("statusDecisionId") == dec8.get("id"),
      f"{dec8.get('status')} {before8['appStatus']} {(app8 or {}).get('statusBasis')} "
      f"#{(app8 or {}).get('statusDecisionId')} vs #{dec8.get('id')}")
refuse_all("§8", ref, ext_locked["id"], "financials are locked once a deal is routed for approval")
refuse_all("§8 (names the decision)", ref, ext_locked["id"], "credit decision #%s" % dec8.get("id"))
after8 = snapshot(ref)
same("§8 INVARIANT after every refusal", before8, after8)


# ============================================================ 9. lock: DECISION direction
print("== 9. Financials lock — a ROUTED deal refuses every financials write; a fresh un-routed deal spreads ==")
refB = new_deal("B", 40_000_000)
# No status PATCH (P0-2c): the fresh deal is at INTAKE as origination created it — the editable set's
# floor — and nothing types it to PRICING (no real act does; only the retired ADMIN fixture could).
st, appB = call("GET", f"/origination/api/applications/{refB}")
check("§9 precondition: the FRESH deal is INTAKE, basis ORIGINATION (never PATCHed)",
      st == 200 and (appB or {}).get("status") == "INTAKE" and (appB or {}).get("statusBasis") == "ORIGINATION",
      f"{st} {(appB or {}).get('status')} {(appB or {}).get('statusBasis')}")
st, spB = call("POST", f"/origination/api/applications/{refB}/spread", SPREAD_BODY, actor="analyst.one")
check("§9: a FRESH un-routed deal spreads 200 — its status is inside the editable set", st == 200,
      f"{st} {msg(spB)}")
must(*call("POST", f"/origination/api/applications/{refB}/spread/confirm", actor="credit.officer"), "confirm B")
must(*call("POST", f"/risk/api/risk/{refB}/rate", actor="analyst.user"), "rate B")
must(*call("POST", f"/risk/api/risk/{refB}/rating/confirm", actor="cro"), "rating confirm B")
must(*call("POST", f"/risk/api/risk/{refB}/capital", actor="credit.ops"), "capital B")
must(*call("POST", f"/risk/api/risk/{refB}/pricing", actor="rm.user"), "pricing B")
before9 = snapshot(refB)
non_vacuous("§9", before9)
st, dec = call("POST", f"/decision/api/decisions/{refB}/route", actor="credit.ops")
dec = must(st, dec, "route B")
check("§9: the deal is ROUTED (decision PENDING_APPROVAL); before the route its status was never PATCHed past PRICING",
      dec.get("status") == "PENDING_APPROVAL" and before9["appStatus"] in
      ("DRAFT", "INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING"), f"{dec.get('status')} {before9['appStatus']}")
before9 = snapshot(refB)
refuse_all("§9", refB, None, "credit decision #%s" % dec.get("id"))
after9 = snapshot(refB)
same("§9 INVARIANT after every refusal", before9, after9)


# ============================================================ 10. SIMULATED confirm refusal
print("== 10. confirmSpread refuses a spread holding SIMULATED (demo) data; the real control confirms ==")
refC = new_deal("C", 40_000_000)
sim = json.loads(json.dumps(SPREAD_BODY))
sim["periods"][0]["lines"]["REVENUE"] = {"value": 5e9, "sourceDocument": "SIMULATED"}
st, _ = call("POST", f"/origination/api/applications/{refC}/spread", sim, actor="analyst.one")
check("§10: a spread holding a SIMULATED line can be POSTed (it is a draft)", st == 200, str(st))
st, b = call("POST", f"/origination/api/applications/{refC}/spread/confirm", actor="credit.officer")
check("§10: confirm is 409 — 'Demo data cannot become a spread of record'",
      st == 409 and "Demo data cannot become a spread of record" in msg(b), f"{st} {msg(b)}")
st, a = call("GET", f"/origination/api/applications/{refC}")
check("§10: ...and the deal's spread stays UNCONFIRMED", (a or {}).get("spreadConfirmed") is False,
      str((a or {}).get("spreadConfirmed")))
must(*call("POST", f"/origination/api/applications/{refC}/spread", SPREAD_BODY, actor="analyst.one"), "real re-spread C")
st, b = call("POST", f"/origination/api/applications/{refC}/spread/confirm", actor="credit.officer")
check("§10 control: the same deal re-spread with real lines confirms 200",
      st == 200 and (b or {}).get("spreadConfirmed") is True, f"{st} {msg(b)}")

# §10b. The marker cannot be escaped with an invisible or no-break character. confirmSpread matched
# it with trim(), which strips only code points <= U+0020, so "SIMULATED" + U+00A0 (no-break space) and
# "SIMULATED" + U+200B (zero-width space) confirmed 200 as a spread of record. Each variant is POSTed
# verbatim (non-vacuity: the stored cell round-trips the invisible character, so the refusal is the
# MATCH, not a write-side normalisation) and each confirm must be 409 SIMULATED_SPREAD.
print("== 10b. A SIMULATED marker with a trailing no-break / zero-width character is still refused ==")
refC2 = new_deal("C2", 40_000_000)
SIM_VARIANTS = [("trailing U+00A0", "SIMULATED" + chr(0x00A0)), ("trailing U+200B", "SIMULATED" + chr(0x200B)),
                ("leading U+FEFF, lower case, trailing space", chr(0xFEFF) + "simulated "),
                ("trailing U+202F", "SIMULATED" + chr(0x202F)), ("interior U+200D", "SIMU" + chr(0x200D) + "LATED")]
for label, variant in SIM_VARIANTS:
    simv = json.loads(json.dumps(SPREAD_BODY))
    simv["periods"][0]["lines"]["REVENUE"] = {"value": 5e9, "sourceDocument": variant}
    must(*call("POST", f"/origination/api/applications/{refC2}/spread", simv, actor="analyst.one"),
         f"spread C2 ({label})")
    st_a, an = call("GET", f"/origination/api/applications/{refC2}/analysis")
    stored = next((c.get("sourceDocument") for c in ((an or {}).get("periods") or [{}])[0].get("lines", [])
                   if c.get("taxonomyKey") == "REVENUE"), None)
    check(f"§10b non-vacuity ({label}): the cell stores the marker verbatim, invisible character included",
          stored == variant, repr(stored))
    st, b = call("POST", f"/origination/api/applications/{refC2}/spread/confirm", actor="credit.officer")
    check(f"§10b ({label}): confirm is 409 SIMULATED_SPREAD — the old trim() match let it through",
          st == 409 and "SIMULATED_SPREAD" in msg(b), f"{st} {msg(b)}")
st, a = call("GET", f"/origination/api/applications/{refC2}")
check("§10b: ...and the deal's spread stays UNCONFIRMED after every variant", (a or {}).get("spreadConfirmed") is False,
      str((a or {}).get("spreadConfirmed")))
ctl = json.loads(json.dumps(SPREAD_BODY))
ctl["periods"][0]["lines"]["REVENUE"] = {"value": 5e9, "sourceDocument": "SIMULATED_scenario_FY24.pdf"}
must(*call("POST", f"/origination/api/applications/{refC2}/spread", ctl, actor="analyst.one"), "spread C2 (control)")
st, b = call("POST", f"/origination/api/applications/{refC2}/spread/confirm", actor="credit.officer")
check("§10b control: a real source whose NAME merely starts with SIMULATED is not the marker and confirms 200",
      st == 200 and (b or {}).get("spreadConfirmed") is True, f"{st} {msg(b)}")


# ============================================================ 12. routing needs the CONFIRMED spread the rating used
print("== 12. A deal cannot be routed on an unconfirmed (SIMULATED) re-spread, nor on a rating older than its spread ==")
refE = new_deal("E", 40_000_000)
must(*call("POST", f"/origination/api/applications/{refE}/spread", SPREAD_BODY, actor="analyst.one"), "spread E")
must(*call("POST", f"/origination/api/applications/{refE}/spread/confirm", actor="credit.officer"), "confirm E")
must(*call("POST", f"/risk/api/risk/{refE}/rate", actor="analyst.user"), "rate E")
must(*call("POST", f"/risk/api/risk/{refE}/rating/confirm", actor="cro"), "rating confirm E")
must(*call("POST", f"/risk/api/risk/{refE}/capital", actor="credit.ops"), "capital E")
must(*call("POST", f"/risk/api/risk/{refE}/pricing", actor="rm.user"), "pricing E")
st, riskE = call("GET", f"/risk/api/risk/{refE}")
gradeE = ((riskE or {}).get("rating") or {}).get("finalGrade")
simE = json.loads(json.dumps(SPREAD_BODY))
for p in simE["periods"]:
    for k in p["lines"]:
        p["lines"][k] = {"value": p["lines"][k]["value"], "sourceDocument": "SIMULATED"}
simE["periods"][0]["lines"]["REVENUE"] = {"value": 1e12, "sourceDocument": "SIMULATED"}
st, _ = call("POST", f"/origination/api/applications/{refE}/spread", simE, actor="analyst.one")
st_c, b_c = call("POST", f"/origination/api/applications/{refE}/spread/confirm", actor="credit.officer")
st_a, aE = call("GET", f"/origination/api/applications/{refE}")
check("§12 non-vacuity: a rated, CONFIRMED, priced deal (grade %s) was re-spread with SIMULATED lines — POST 200,"
      " confirm 409 SIMULATED_SPREAD, spreadConfirmed now false" % gradeE,
      st == 200 and st_c == 409 and "SIMULATED" in msg(b_c) and (aE or {}).get("spreadConfirmed") is False
      and gradeE is not None and ((riskE or {}).get("rating") or {}).get("confirmed") is True,
      str((st, st_c, msg(b_c)[:120], (aE or {}).get("spreadConfirmed"), gradeE)))
st, r = call("POST", f"/decision/api/decisions/{refE}/route", actor="credit.ops")
check("§12: routing is 409 SPREAD_NOT_CONFIRMED — the leftover grade cannot carry demo data to an approval",
      st == 409 and "SPREAD_NOT_CONFIRMED" in msg(r), f"{st} {msg(r)}")
st, d = call("GET", f"/decision/api/decisions/{refE}")
check("§12: ...and no decision exists (GET /decision/api/decisions/{ref} is 404 'No decision routed')",
      st == 404 and "No decision routed" in msg(d), f"{st} {msg(d)}")

# The borrower's real figures, re-spread and confirmed by a second human but NOT re-rated: the rating of
# record is now older than the spread of record, so the grade is the previous spread's — refused too.
realE = json.loads(json.dumps(SPREAD_BODY))
realE["periods"][0]["lines"]["REVENUE"]["value"] = 5.4e9
must(*call("POST", f"/origination/api/applications/{refE}/spread", realE, actor="analyst.one"), "real re-spread E")
must(*call("POST", f"/origination/api/applications/{refE}/spread/confirm", actor="credit.officer"), "confirm real E")
st, r = call("POST", f"/decision/api/decisions/{refE}/route", actor="credit.ops")
check("§12: a confirmed re-spread that was never re-rated is 409 RATING_STALE (the grade predates the spread)",
      st == 409 and "RATING_STALE" in msg(r), f"{st} {msg(r)}")
st, d = call("GET", f"/decision/api/decisions/{refE}")
check("§12: ...still no decision row", st == 404, f"{st}")
must(*call("POST", f"/risk/api/risk/{refE}/rate", actor="analyst.user"), "re-rate E")
must(*call("POST", f"/risk/api/risk/{refE}/rating/confirm", actor="cro"), "re-confirm rating E")
st, dE = call("POST", f"/decision/api/decisions/{refE}/route", actor="credit.ops")
check("§12 control: re-rated on the confirmed spread, the deal routes (PENDING_APPROVAL)",
      st == 200 and (dE or {}).get("status") == "PENDING_APPROVAL", f"{st} {msg(dE)}")


# ============================================================ 11. FinExtract + the Doc Intelligence fallback
print("== 11. FinExtract online/offline on a locked deal; the fallback honours the lock and the synthetic refusal ==")
st, fx = call("GET", "/origination/api/fin-extract/status")
fx = must(st, fx, "fin-extract status")
if fx.get("available"):
    print("  (FinExtract is up — adoption onto the locked deal must be refused)")
    st, run = upload(f"/origination/api/applications/{ref}/fin-extract", FS_PDF.name, FS_PDF.read_bytes(),
                     "analyst.user", "application/pdf")
    run = must(st, run, "start FinExtract run on the locked deal")
    for _ in range(90):
        if run.get("status") != "RUNNING":
            break
        time.sleep(2)
        st, run = call("GET", f"/origination/api/applications/{ref}/fin-extract/{run['id']}", actor="analyst.user")
        run = must(st, run, "poll run")
    check("§11 online: the run reached READY (a run is advisory; starting one writes no figure)",
          run.get("status") == "READY", run.get("status"))
    if run.get("status") == "READY":
        before11 = snapshot(ref)
        st, b = call("POST", f"/origination/api/applications/{ref}/fin-extract/{run['id']}/adopt",
                     {"basis": "STANDALONE"}, actor="analyst.two")
        check("§11 online: adopting a READY run onto a deal at PENDING_APPROVAL is 409 FINANCIALS_LOCKED",
              st == 409 and "FINANCIALS_LOCKED" in msg(b), f"{st} {msg(b)}")
        st, again = call("GET", f"/origination/api/applications/{ref}/fin-extract/{run['id']}", actor="analyst.user")
        check("§11 online: ...the refused adoption rolled back whole — the run is still READY, not ADOPTED",
              (again or {}).get("status") == "READY", (again or {}).get("status"))
        same("§11 online INVARIANT after the refused adoption", before11, snapshot(ref))
else:
    print("  (FinExtract is down — the start must be a 502 naming the fallback)")
    st, b = upload(f"/origination/api/applications/{ref}/fin-extract", FS_PDF.name, FS_PDF.read_bytes(),
                   "analyst.user", "application/pdf")
    check("§11 offline: a start is 502 and names the Doc Intelligence fallback",
          st == 502 and "fallback" in msg(b).lower(), f"{st} {msg(b)}")

# The fallback (Doc Intelligence) on the LOCKED deal: a genuine text reading is still refused.
before11f = snapshot(ref)
ext_fb = confirmed_fs_extraction(ref, actor_confirm="credit.officer")
st, b = call("POST", f"/origination/api/applications/{ref}/spread/from-extraction",
             {"extractionId": ext_fb["id"]}, actor="analyst.two")
check("§11 fallback: from-extraction onto the locked deal is 409 FINANCIALS_LOCKED",
      st == 409 and "FINANCIALS_LOCKED" in msg(b), f"{st} {msg(b)}")
st, aud = call("GET", f"/origination/api/audit/subject?type=Application&id={ref}")
skipped = [e for e in (aud or []) if e.get("eventType") == "SPREAD_AUTODRAFT_SKIPPED"
           and (e.get("detail") or {}).get("extractionId") == ext_fb["id"]]
check("§11 fallback: confirming the statement on the locked deal SKIPPED the auto-draft (SYSTEM, reason "
      "FINANCIALS_LOCKED) instead of failing the confirm",
      len(skipped) == 1 and skipped[0].get("actorType") == "SYSTEM"
      and (skipped[0].get("detail") or {}).get("reason") == "FINANCIALS_LOCKED",
      str([(e.get("actorType"), (e.get("detail") or {}).get("reason")) for e in skipped]))
same("§11 fallback INVARIANT (locked deal)", before11f, snapshot(ref))

# The fallback on an UNLOCKED deal: a text-less upload is SYNTHETIC and can never seed the grid.
refD = new_deal("D", 40_000_000)
st, d = call("POST", f"/origination/api/applications/{refD}/documents",
             {"fileName": f"AuroraD_{TOKEN}_FY2025_financials.pdf", "declaredType": "FINANCIAL_STATEMENT"},
             actor="analyst.user")
d = must(st, d, "text-less upload D")
st, exs = call("GET", f"/origination/api/doc-intel/documents/{d['id']}/extractions")
syn = next((e for e in (exs or []) if e.get("status") == "SUGGESTED"), None)
if syn is None:
    must(0, exs, "the text-less upload auto-created no SUGGESTED extraction")
check("§11 fallback: a text-less upload auto-extracts a SYNTHETIC placeholder (model doc-intel-synthetic, "
      "NO_SOURCE_TEXT, overallConfidence null)",
      syn.get("synthetic") is True and syn.get("model") == "doc-intel-synthetic"
      and syn.get("sourceStatus") == "NO_SOURCE_TEXT" and syn.get("overallConfidence") is None,
      str({k: syn.get(k) for k in ("model", "synthetic", "sourceStatus", "overallConfidence")}))
must(*call("POST", f"/origination/api/doc-intel/extractions/{syn['id']}/confirm", {"note": "review only"},
           actor="analyst.user"), "confirm synthetic D")
st, b = call("POST", f"/origination/api/applications/{refD}/spread/from-extraction",
             {"extractionId": syn["id"]}, actor="analyst.user")
check("§11 fallback: from-extraction of the synthetic extraction is 409 SYNTHETIC_EXTRACTION",
      st == 409 and "SYNTHETIC_EXTRACTION" in msg(b), f"{st} {msg(b)}")
st, anD = call("GET", f"/origination/api/applications/{refD}/analysis")
check("§11 fallback: ...and nothing was drafted (the grid is still empty)",
      st == 200 and (anD or {}).get("periods") == [], str(len((anD or {}).get("periods") or [])))

# ============================================================ 12. lock: a sanction survives re-route + REFER
print("== 12. Financials lock — an APPROVED deal stays locked after a re-route and a REFER on top of it ==")
# The lock used to read only the LATEST decision and treat a latest DECIDED REFER as a send-back. A deal
# already DECIDED APPROVE can be routed again, so route -> APPROVE -> re-route -> REFER put a REFER on
# top of a standing approval and reopened the financials: the confirmed spread under the approval was
# replaced and the approved deal reset to SPREADING. The lock now reads the whole decision history.
refE = new_deal("E", 40_000_000)
must(*call("POST", f"/origination/api/applications/{refE}/spread", SPREAD_BODY, actor="analyst.one"), "spread E")
must(*call("POST", f"/origination/api/applications/{refE}/spread/confirm", actor="credit.officer"), "confirm E")
must(*call("POST", f"/risk/api/risk/{refE}/rate", actor="analyst.user"), "rate E")
must(*call("POST", f"/risk/api/risk/{refE}/rating/confirm", actor="cro"), "rating confirm E")
must(*call("POST", f"/risk/api/risk/{refE}/capital", actor="credit.ops"), "capital E")
must(*call("POST", f"/risk/api/risk/{refE}/pricing", actor="rm.user"), "pricing E")
decA = must(*call("POST", f"/decision/api/decisions/{refE}/route", actor="credit.ops"), "route E")
check("§12 precondition: a 40M deal routes to ONE signatory (no committee), so one human can decide it",
      decA.get("status") == "PENDING_APPROVAL" and decA.get("committeeMode") is False,
      str({k: decA.get(k) for k in ("status", "requiredAuthority", "committeeMode")}))
apprA = must(*call("POST", f"/decision/api/decisions/{refE}/decide",
                   {"outcome": "APPROVE", "role": decA.get("requiredAuthority"), "rationale": "Within delegation."},
                   actor="credit.officer"), "approve E")
check("§12: decision #%s is DECIDED APPROVE" % decA.get("id"),
      apprA.get("status") == "DECIDED" and apprA.get("outcome") == "APPROVE", str(apprA.get("outcome")))
before12 = snapshot(refE)
non_vacuous("§12", before12)
check("§12 precondition: the approved spread is CONFIRMED and its REVENUE is 5e9",
      before12["spreadConfirmed"] is True
      and abs((revenue_of(json.loads(before12["analysis"])) or 0) - 5e9) < 1,
      str((before12["spreadConfirmed"], revenue_of(json.loads(before12["analysis"])))))
st, b = call("POST", f"/origination/api/applications/{refE}/spread", SPREAD_BODY, actor="analyst.two")
check("§12 control: straight after the APPROVE, POST /spread is 409 FINANCIALS_LOCKED naming #%s" % decA.get("id"),
      st == 409 and "FINANCIALS_LOCKED" in msg(b) and "credit decision #%s " % decA.get("id") in msg(b),
      f"{st} {msg(b)}")
st, decB = call("POST", f"/decision/api/decisions/{refE}/route", actor="credit.ops")
if st == 409:
    # The other half of the same fix: decision-service refusing to re-route over a standing sanction
    # (a post-sanction change is an amendment). Either half closes the hole; with this one there is no
    # REFER to stack, and the lock below is asserted on the approval alone.
    check("§12: re-routing a DECIDED APPROVE is itself refused (409) — no REFER can be stacked on it",
          True, msg(decB))
else:
    decB = must(st, decB, "re-route E over its APPROVE")
    referB = must(*call("POST", f"/decision/api/decisions/{refE}/decide",
                        {"outcome": "REFER", "role": decB.get("requiredAuthority"),
                         "rationale": "Send back for rework."}, actor="credit.officer"), "refer E")
    st, hist = call("GET", f"/decision/api/decisions/{refE}/history")
    shape = [(h.get("id"), h.get("status"), h.get("outcome")) for h in (hist or [])]
    check("§12 non-vacuity: the history is [REFER on top, the APPROVE beneath it] — the shape that reopened the lock",
          st == 200 and shape[:2] == [(decB.get("id"), "DECIDED", "REFER"), (decA.get("id"), "DECIDED", "APPROVE")]
          and referB.get("outcome") == "REFER", str(shape))
st, b = call("GET", f"/decision/api/decisions/{refE}")
latest_id = (b or {}).get("id")
refuse_all("§12", refE, None, "credit decision #%s " % decA.get("id"))
st, b = call("POST", f"/origination/api/applications/{refE}/spread", SPREAD_BODY, actor="analyst.two")
check("§12: the refusal names the APPROVE (#%s), and says a later decision does not lift it" % decA.get("id"),
      st == 409 and (latest_id == decA.get("id") or ("(#%s) does not lift it" % latest_id) in msg(b)),
      f"latest=#{latest_id} {msg(b)}")
st, b = call("POST", f"/origination/api/applications/{refE}/facilities",
             {"facilityType": "WORKING_CAPITAL", "amount": 900_000_000, "currency": "INR", "tenorMonths": 12,
              "purpose": "refused under the standing approval"}, actor="rm.user")
check("§12: the STRUCTURE of the approved deal is locked by the same history read (POST /facilities 409 "
      "STRUCTURE_LOCKED naming #%s)" % decA.get("id"),
      st == 409 and "STRUCTURE_LOCKED" in msg(b) and "credit decision #%s " % decA.get("id") in msg(b),
      f"{st} {msg(b)}")
after12 = snapshot(refE)
same("§12 INVARIANT after every refusal", before12, after12)
check("§12: REVENUE is still 5e9 and the spread is still CONFIRMED (the approved spread of record stands)",
      after12["spreadConfirmed"] is True and abs((revenue_of(json.loads(after12["analysis"])) or 0) - 5e9) < 1,
      str((after12["spreadConfirmed"], revenue_of(json.loads(after12["analysis"])))))

# P0-2c: this suite never TYPES the application status — every status it asserts came from a real act.
import re as _re_p
_src = Path(__file__).read_text(encoding="utf-8")
_hits = _re_p.findall(r'"PATCH",\s*f"/origination/api/applications/\{[^}]+\}/status"', _src)
check("P0-2c: the suite sends no application-status PATCH (the status is derived, never typed)",
      not _hits, f"{len(_hits)} status PATCH call(s)")

print(f"\nRESULT: {PASS} passed, {FAIL} failed")
print(f"== e2e_spread_versions: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
