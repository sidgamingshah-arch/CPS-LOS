#!/usr/bin/env python3
"""
FinExtract adoption — e2e (module replacement, step 2).

FinExtract is CPS's financial-statement extractor (modules/finextract, :8091). Origination sends it
the statement server-side, keeps its OWN hashed snapshot of what the module read, and lets a named
human adopt that snapshot as ONE batch (decision D-A1), on the basis they choose for the deal
(owner decision). The adoption drafts an UNCONFIRMED spread whose maker is the adopter.

What this suite proves:

  A. THE ADVISORY INVARIANT. A READY run writes nothing: on a deal whose spread is CONFIRMED and RATED,
     snapshotting a FinExtract run and rejecting it leaves the analysis and the rating BYTE-IDENTICAL.
     A fresh deal has no spread period until a human adopts.
  B. THE SNAPSHOT. The kit's three-page Schedule III statement maps 14 figures onto one period
     (2025-03-31, STANDALONE): every figure carries its page and position, operating expenses is the
     disclosed sum of two printed lines, derived lines the module printed (EBITDA, PBT, profit) are held
     out as cross-checks, and every other printed line is listed with the reason it was held back.
  C. THE HUMAN GATE. Adoption needs a named X-Actor and a basis; a basis the module did not state is
     refused (409); the adopted batch drafts spread version N (source FINEXTRACT, spreadConfirmed=false)
     whose cells equal the snapshot and carry "batch#<id> k/N"; the printed derived lines agree with the
     engine's; the ADOPTER is refused at confirm (403) and a second human confirms (200).
  D. THE TRAIL. FINEXTRACT_RUN_STARTED is HUMAN; FINEXTRACT_RUN_READY is SYSTEM when the module called no
     model (AI only when it did); FINEXTRACT_BATCH_ADOPTED is HUMAN and says in terms that it is a batch
     acceptance of N figures, and lockReadOutsideTransaction is true: the decision-service lock read ran
     before the write transaction, measured at the read (it used to run inside it, connection held).
  E. LIFECYCLE GUARDS. Re-adopt -> 409; reject needs a reason and refuses an adopted run; a later
     adoption SUPERSEDES the earlier batch and returns the spread to DRAFT; a run is not readable under
     another deal (404); the source page renders (PNG) and page 0 is refused.
  F. THE BUILT-IN FALLBACK, CORRECTED. On the same Schedule III statement the built-in reader no longer
     takes "Profit before tax" as the tax expense or "Total non-current assets" as current assets; and a
     statement that states its borrowings split no longer has total borrowings written over long-term
     debt (which counted short-term debt twice).

When the module is not running, the suite asserts the fallback contract instead (status names the
built-in path, a start is a 502 naming it, nothing is written) and still runs F.

Against the gateway on :8080; binds no ports.
"""
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

GW = "http://localhost:8080"
ROOT = Path(__file__).resolve().parents[1]
FS_PDF = ROOT / "docs" / "demo-case" / "documents" / "01_Audited_Financial_Statements_FY2025.pdf"
PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-8:]


def _send(req, timeout=120):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "json" in ctype:
                return r.status, (json.loads(raw) if raw else None)
            return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw) if raw else None
        except Exception:
            return e.code, raw


def call(method, path, body=None, actor="rm.user"):
    req = urllib.request.Request(GW + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    return _send(req)


def upload(path, name, data, actor, ctype="application/pdf"):
    b = "----fx" + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(GW + path, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={b}")
    if actor:
        req.add_header("X-Actor", actor)
    return _send(req)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:400]}")


def must(st, body, what):
    if st not in (200, 201):
        print(f"  HARD ERROR {what}: {st} {str(body)[:400]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return body


def msg(b):
    return (b or {}).get("message", "") if isinstance(b, dict) else str(b)


def new_deal(tag):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"FinExtract {tag} Forgings {TOKEN} Pvt Ltd", "legalForm": "PRIVATE_LTD",
        "registrationNo": f"U29300MH2011PTC{tag[:1]}{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN", "listedEntity": False,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 1_500_000_000, "currency": "INR", "tenorMonths": 84, "purpose": f"e2e {tag}",
        "collateralType": "PROPERTY", "collateralValue": 2_250_000_000, "secured": True}, actor="rm.user")
    return must(st, app, f"application {tag}")["reference"]


def run_to_ready(ref, actor="analyst.user"):
    st, run = upload(f"/origination/api/applications/{ref}/fin-extract", FS_PDF.name, FS_PDF.read_bytes(), actor)
    run = must(st, run, "start FinExtract run")
    for _ in range(90):
        if run.get("status") != "RUNNING":
            break
        time.sleep(2)
        st, run = call("GET", f"/origination/api/applications/{ref}/fin-extract/{run['id']}", actor=actor)
        run = must(st, run, "poll run")
    return run


def audit(ref):
    st, rows = call("GET", f"/origination/api/audit?subjectId={ref}")
    return rows if st == 200 and isinstance(rows, list) else []


EXPECTED = {
    "REVENUE": 6_840_000_000, "COGS": 4_380_000_000, "OPERATING_EXPENSES": 1_120_000_000,
    "DEPRECIATION": 290_000_000, "INTEREST_EXPENSE": 210_000_000, "TAX": 230_000_000,
    "TOTAL_ASSETS": 7_950_000_000, "CURRENT_ASSETS": 3_260_000_000, "CASH": 540_000_000,
    "CURRENT_LIABILITIES": 1_980_000_000, "SHORT_TERM_DEBT": 760_000_000, "LONG_TERM_DEBT": 1_420_000_000,
    "NET_WORTH": 3_610_000_000, "CFO": 960_000_000,
}

print("== FinExtract adoption")
st, status = call("GET", "/origination/api/fin-extract/status")
status = must(st, status, "status")
UP = bool(status.get("available"))

if not UP:
    print("  (module offline — asserting the fallback contract)")
    check("status names the built-in fallback as the primary path when the module is down",
          status.get("primaryPath") == "BUILT_IN_FALLBACK", status)
    ref = new_deal("Offline")
    st, r = upload(f"/origination/api/applications/{ref}/fin-extract", FS_PDF.name, FS_PDF.read_bytes(), "analyst.user")
    check("a start with the module down is 502 and names the built-in extraction as the fallback",
          st == 502 and "fallback" in msg(r).lower(), f"{st} {r}")
    st, runs = call("GET", f"/origination/api/applications/{ref}/fin-extract")
    check("...and records no run", st == 200 and runs == [], runs)
else:
    check("status: the module is reachable and FinExtract is the primary path",
          status.get("primaryPath") == "FINEXTRACT", status)

    # ---------------------------------------------------------------- A. advisory invariant
    print("-- A. a READY run moves no figure of record")
    refB = new_deal("Rated")
    lines = {k: {"value": float(v), "sourceDocument": "manual", "sourcePage": "1", "coordinates": "manual",
                 "confidence": None} for k, v in EXPECTED.items()}
    st, _ = call("POST", f"/origination/api/applications/{refB}/spread",
                 {"periods": [{"label": "FY2025", "gaap": "IND_AS", "currency": "INR", "lines": lines}]},
                 actor="analyst.user")
    must(st, _, "manual spread on deal B")
    must(*call("POST", f"/origination/api/applications/{refB}/spread/confirm", actor="credit.officer"), "confirm B")
    must(*call("POST", f"/risk/api/risk/{refB}/rate", actor="analyst.user"), "rate B")
    st, an_before = call("GET", f"/origination/api/applications/{refB}/analysis")
    st2, rt_before = call("GET", f"/risk/api/risk/{refB}/rating")
    must(st, an_before, "analysis B before")
    runB = run_to_ready(refB)
    check("a run on a rated deal reaches READY (advisory snapshot)", runB.get("status") == "READY", runB.get("status"))
    st, an_after = call("GET", f"/origination/api/applications/{refB}/analysis")
    st3, rt_after = call("GET", f"/risk/api/risk/{refB}/rating")
    check("the CONFIRMED spread analysis is byte-identical after a FinExtract snapshot",
          json.dumps(an_before, sort_keys=True) == json.dumps(an_after, sort_keys=True))
    check("the RATING is byte-identical after a FinExtract snapshot",
          st2 == st3 and json.dumps(rt_before, sort_keys=True) == json.dumps(rt_after, sort_keys=True), f"{st2} {st3}")
    st, rj = call("POST", f"/origination/api/applications/{refB}/fin-extract/{runB['id']}/reject", {}, actor="credit.officer")
    check("rejecting without a reason is 400", st == 400, f"{st} {rj}")
    st, rj = call("POST", f"/origination/api/applications/{refB}/fin-extract/{runB['id']}/reject",
                  {"reason": "the deal already carries a confirmed spread"}, actor="credit.officer")
    check("rejecting with a reason -> REJECTED", st == 200 and rj.get("status") == "REJECTED", f"{st} {rj}")
    st, an_rej = call("GET", f"/origination/api/applications/{refB}/analysis")
    check("...and the confirmed spread is still byte-identical after the rejection",
          json.dumps(an_before, sort_keys=True) == json.dumps(an_rej, sort_keys=True))
    st, r = call("POST", f"/origination/api/applications/{refB}/fin-extract/{runB['id']}/adopt",
                 {"basis": "STANDALONE"}, actor="analyst.user")
    check("a REJECTED run cannot be adopted (409)", st == 409, f"{st} {r}")

    # ---------------------------------------------------------------- B. the snapshot
    print("-- B. the snapshot")
    refA = new_deal("Adopt")
    st, r = upload(f"/origination/api/applications/{refA}/fin-extract", FS_PDF.name, FS_PDF.read_bytes(), None)
    check("starting a run without X-Actor is 400 (a named human sends the statement)", st == 400, f"{st} {r}")
    run = run_to_ready(refA)
    check("the run reaches READY", run.get("status") == "READY", run)
    snap = run.get("snapshot") or {}
    periods = snap.get("periods") or []
    check("one period: 2025-03-31, STANDALONE (P&L, balance sheet and cash flow grouped by the date)",
          len(periods) == 1 and periods[0].get("periodKey") == "2025-03-31" and periods[0].get("basis") == "STANDALONE",
          [(p.get("periodKey"), p.get("basis")) for p in periods])
    got = {l["cpsKey"]: l["value"] for l in (periods[0]["lines"] if periods else [])}
    check("14 figures map onto the spread's input lines, each equal to the printed figure",
          got == {k: float(v) for k, v in EXPECTED.items()}, got)
    every_sourced = all(c.get("page") and c.get("bbox") for p in periods for l in p["lines"] for c in l["components"])
    check("every mapped figure carries its source page and position", every_sourced)
    opex = next((l for l in (periods[0]["lines"] if periods else []) if l["cpsKey"] == "OPERATING_EXPENSES"), {})
    check("operating expenses is the disclosed sum of two printed lines (employee benefits + other expenses)",
          sorted(c["sourceLabel"] for c in opex.get("components", [])) == ["Employee benefits expense", "Other expenses"], opex)
    held = {u["sourceLabel"]: u["reason"] for u in snap.get("unmapped") or []}
    check("printed lines with no spread line are listed with their reason, not dropped",
          held.get("Total expenses") == "NO_MAPPING" and held.get("Trade receivables") == "NO_MAPPING", held)
    check("printed derived lines are held out as cross-checks (EBITDA, PBT, profit) — never adopted",
          sorted(c["engineLine"] for c in snap.get("crossChecks") or []) == ["EBITDA", "PAT", "PBT"],
          snap.get("crossChecks"))
    llm_calls = ((snap.get("moduleMapping") or {}).get("llm_calls") or 0)
    check("modelCalled follows the module's own record of model calls", run.get("modelCalled") == (llm_calls > 0),
          f"{run.get('modelCalled')} vs llm_calls={llm_calls}")
    check("the snapshot is hashed", len(run.get("snapshotSha256") or "") == 64)
    st, an0 = call("GET", f"/origination/api/applications/{refA}/analysis")
    check("nothing reached the spread before adoption (0 periods)", not (an0 or {}).get("periods"), an0)

    st, png = call("GET", f"/origination/api/applications/{refA}/fin-extract/{run['id']}/pages/2", actor="analyst.user")
    check("the source page renders as an image", st == 200 and isinstance(png, (bytes, bytearray)) and png[:4] == b"\x89PNG",
          f"{st} {type(png)}")
    st, _ = call("GET", f"/origination/api/applications/{refA}/fin-extract/{run['id']}/pages/0", actor="analyst.user")
    check("page 0 is refused (pages are 1-based)", st == 400, st)
    st, _ = call("GET", f"/origination/api/applications/{refB}/fin-extract/{run['id']}", actor="analyst.user")
    check("a run is not readable under another deal (404)", st == 404, st)

    # ---------------------------------------------------------------- C. the human gate
    print("-- C. adoption")
    rid = run["id"]
    st, r = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/adopt", {"basis": "STANDALONE"}, actor=None)
    check("adopting without X-Actor is 400", st == 400, f"{st} {r}")
    st, r = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/adopt", {"basis": "GROUP"}, actor="analyst.user")
    check("an unknown basis is 400", st == 400, f"{st} {r}")
    st, r = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/adopt", {"basis": "CONSOLIDATED"}, actor="analyst.user")
    check("a basis the module did not state is refused (409) and the refusal names what it did state",
          st == 409 and "STANDALONE" in msg(r), f"{st} {r}")
    # Adoption is a PERSON's act (stamped audit.human): the principal KIND decides, not a non-blank X-Actor.
    st, r = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/adopt", {"basis": "STANDALONE"},
                 actor="system.finextract-batch")
    st2, still = call("GET", f"/origination/api/applications/{refA}/fin-extract/{rid}")
    check("a system principal cannot adopt the module's AI extraction (403 forbiddenAutonomy naming its kind) and"
          " the run stays READY", st == 403 and "SYSTEM" in msg(r).upper() and st2 == 200
          and (still or {}).get("status") == "READY", f"{st} {r} {st2} {(still or {}).get('status')}")
    st, r = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/reject", {"reason": "machine"},
                 actor="system.finextract-batch")
    check("...nor reject it (403)", st == 403, f"{st} {r}")
    st, ad = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/adopt",
                  {"basis": "STANDALONE", "note": "checked to the signed accounts"}, actor="analyst.user")
    ad = must(st, ad, "adopt")
    check("the run is ADOPTED by the named human, as one batch of 14 figures, on STANDALONE",
          ad["run"]["status"] == "ADOPTED" and ad["run"]["adoptedBy"] == "analyst.user"
          and ad["run"]["adoptedFigureCount"] == 14 and ad["run"]["adoptedBasis"] == "STANDALONE", ad["run"])
    check("the adoption drafts an UNCONFIRMED spread", ad["spread"]["spreadConfirmed"] is False)
    cells = {c["taxonomyKey"]: c for c in ad["spread"]["periods"][0]["lines"]}
    check("every drafted input cell equals the snapshot figure",
          all(abs(cells[k]["value"] - float(v)) < 0.5 for k, v in EXPECTED.items()),
          {k: cells.get(k, {}).get("value") for k in EXPECTED})
    check("every drafted cell names its batch and its position in it (batch#<id> k/14)",
          all(str(cells[k].get("sourceCoordinates", "")).startswith(f"batch#{rid} ") and "/14" in cells[k]["sourceCoordinates"]
              for k in EXPECTED), {k: cells[k].get("sourceCoordinates") for k in list(EXPECTED)[:3]})
    check("every drafted cell names the module run as its source document",
          all(run["moduleRunId"] in str(cells[k].get("sourceDocument")) for k in EXPECTED))
    check("the printed EBITDA, PBT and profit agree with the engine's own derivation",
          len(ad.get("crossChecks") or []) == 3 and all(c["agree"] for c in ad["crossChecks"]), ad.get("crossChecks"))
    check("TOTAL_DEBT is derived by the engine from the stated split (760 Cr ST + 1,420 Cr LT)",
          cells.get("TOTAL_DEBT", {}).get("derived") is True and abs(cells["TOTAL_DEBT"]["value"] - 2_180_000_000) < 1,
          cells.get("TOTAL_DEBT"))
    st, vers = call("GET", f"/origination/api/applications/{refA}/spread/versions")
    if st == 200 and isinstance(vers, list) and vers:
        latest = max(vers, key=lambda v: v.get("versionNo", 0))
        check("the spread version's source is FINEXTRACT and its maker is the adopter",
              latest.get("source") == "FINEXTRACT" and latest.get("createdBy") == "analyst.user", latest)
    st, r = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/adopt", {"basis": "STANDALONE"}, actor="analyst.user")
    check("re-adopting an ADOPTED run is 409", st == 409, f"{st} {r}")
    st, r = call("POST", f"/origination/api/applications/{refA}/fin-extract/{rid}/reject", {"reason": "x"}, actor="credit.officer")
    check("rejecting an ADOPTED run is 409", st == 409, f"{st} {r}")
    st, r = call("POST", f"/origination/api/applications/{refA}/spread/confirm", actor="analyst.user")
    check("the ADOPTER is refused at confirm (403) — bulk adoption keeps maker != checker",
          st == 403 and "adopted the FinExtract batch" in msg(r), f"{st} {r}")
    st, r = call("POST", f"/origination/api/applications/{refA}/spread/confirm", actor="credit.officer")
    check("a second human confirms the spread (200)", st == 200 and (r or {}).get("spreadConfirmed") is True, f"{st} {r}")

    # ---------------------------------------------------------------- D. the trail
    print("-- D. audit trail")
    ev = audit(refA)
    by = {}
    for e in ev:
        by.setdefault(e.get("eventType"), []).append(e)
    s0 = (by.get("FINEXTRACT_RUN_STARTED") or [{}])[0]
    check("FINEXTRACT_RUN_STARTED is HUMAN, by the sender", s0.get("actorType") == "HUMAN" and s0.get("actor") == "analyst.user", s0)
    r0 = (by.get("FINEXTRACT_RUN_READY") or [{}])[0]
    expected_type = "AI" if run.get("modelCalled") else "SYSTEM"
    check(f"FINEXTRACT_RUN_READY is {expected_type} (the module {'called' if run.get('modelCalled') else 'called no'} model)",
          r0.get("actorType") == expected_type, r0)
    a0 = (by.get("FINEXTRACT_BATCH_ADOPTED") or [{}])[0]
    detail = a0.get("detail") or {}
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except Exception:
            detail = {}
    check("FINEXTRACT_BATCH_ADOPTED is HUMAN, by the adopter", a0.get("actorType") == "HUMAN" and a0.get("actor") == "analyst.user", a0)
    check("...and says in terms that it is a batch acceptance of 14 figures",
          "batch acceptance" in str(a0.get("summary", "")).lower() and detail.get("acceptance") == "BATCH"
          and detail.get("batchSize") == 14, a0)
    # Refute minor 8: adoption called spread() inside its own write transaction, so the decision-service
    # lock read ran with the single SQLite connection held. The read now runs first, outside any
    # transaction, and the adoption records what was MEASURED at that read (absent on the old code).
    check("...and its decision-service lock read ran OUTSIDE any transaction (measured at the read)",
          detail.get("lockReadOutsideTransaction") is True, str(detail.get("lockReadOutsideTransaction", "absent")))

    # ---------------------------------------------------------------- E. supersede
    print("-- E. a later adoption supersedes the batch")
    run2 = run_to_ready(refA)
    st, ad2 = call("POST", f"/origination/api/applications/{refA}/fin-extract/{run2['id']}/adopt",
                   {"basis": "STANDALONE"}, actor="analyst.user")
    ad2 = must(st, ad2, "second adoption")
    st, lst = call("GET", f"/origination/api/applications/{refA}/fin-extract")
    statuses = {r["id"]: r["status"] for r in lst}
    check("the earlier batch is SUPERSEDED, the new one ADOPTED",
          statuses.get(rid) == "SUPERSEDED" and statuses.get(run2["id"]) == "ADOPTED", statuses)
    check("re-drafting returns the spread to DRAFT (the earlier confirmation does not carry over)",
          ad2["spread"]["spreadConfirmed"] is False)

# ---------------------------------------------------------------- F. built-in fallback
print("-- F. the built-in reader on the same statement")
refF = new_deal("Fallback")
st, d = upload(f"/origination/api/applications/{refF}/documents/upload", FS_PDF.name, FS_PDF.read_bytes(), "analyst.user")
d = must(st, d, "upload FS for the built-in reader")
st, ex = call("POST", f"/origination/api/doc-intel/documents/{d['id']}/extract", actor="analyst.user")
ex = must(st, ex, "built-in extraction")
f = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (ex.get("fields") or {}).items()}
check("the built-in reader takes the tax expense, not 'Profit before tax'", f.get("tax") == 230_000_000, f.get("tax"))
check("...takes total CURRENT assets, not 'Total non-current assets'", f.get("current_assets") == 3_260_000_000, f.get("current_assets"))
check("...takes total CURRENT liabilities, not 'Total non-current liabilities'",
      f.get("current_liabilities") == 1_980_000_000, f.get("current_liabilities"))
check("...reads 'Cost of materials consumed' as cost of goods sold", f.get("cogs") == 4_380_000_000, f.get("cogs"))

refG = new_deal("Split")
txt = ("Audited Financial Statements FY2025\nRevenue from operations: INR 6,840,000,000\n"
       "Short-term borrowings: INR 760,000,000\nLong-term borrowings: INR 1,420,000,000\n"
       "Total borrowings: INR 2,180,000,000\nNet worth: INR 3,610,000,000\n").encode()
st, d = upload(f"/origination/api/applications/{refG}/documents/upload", "Audited_Financial_Statements_FY2025.txt",
               txt, "analyst.user", ctype="text/plain")
d = must(st, d, "upload split statement")
st, ex = call("POST", f"/origination/api/doc-intel/documents/{d['id']}/extract", actor="analyst.user")
ex = must(st, ex, "extract split statement")
st, _ = call("POST", f"/origination/api/doc-intel/extractions/{ex['id']}/confirm", {"note": "e2e"}, actor="analyst.user")
must(st, _, "confirm split extraction")
st, dr = call("POST", f"/origination/api/applications/{refG}/spread/from-extraction", {}, actor="analyst.user")
dr = must(st, dr, "from-extraction")
cg = {c["taxonomyKey"]: c["value"] for c in dr["periods"][0]["lines"]}
check("with the split stated, LONG_TERM_DEBT is the stated long-term figure, not the total",
      abs(cg.get("LONG_TERM_DEBT", 0) - 1_420_000_000) < 1, cg.get("LONG_TERM_DEBT"))
check("...and TOTAL_DEBT is ST + LT = 2,180,000,000 (short-term debt counted once)",
      abs(cg.get("TOTAL_DEBT", 0) - 2_180_000_000) < 1, cg.get("TOTAL_DEBT"))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
