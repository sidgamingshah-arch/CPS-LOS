#!/usr/bin/env python3
"""Run the Kestrel Auto Forgings demo case end-to-end through the live gateway, using the kit's
real PDF documents, exactly as the UI would. It is a dry run before a demo: it proves the documents
extract, and prints the engine outputs the UI walk-through will show.

Usage (stack up on :8080):  python3 docs/demo-case/run_case.py
Writes docs/demo-case/last-run.json with the references and figures it produced.
Every figure printed under "engine" is computed by the platform; the kit supplies only documents
and identity inputs.
"""
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

GW = "http://localhost:8080"
HERE = Path(__file__).parent
DOCS = HERE / "documents"
OUT = {}


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    return _send(req)


def upload(path, file_path, actor, fields=None):
    boundary = "----helix" + uuid.uuid4().hex
    parts = []
    for k, v in (fields or {}).items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
                  f"Content-Type: application/pdf\r\n\r\n").encode() + file_path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(GW + path, data=b"".join(parts), method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("X-Actor", actor)
    return _send(req)


def _send(req):
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            t = r.read().decode()
            return r.status, (json.loads(t) if t else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode()
        try:
            return e.code, json.loads(t) if t else None
        except Exception:
            return e.code, t


def must(st, b, label):
    if st not in (200, 201):
        print(f"  !! {label}: HTTP {st} {json.dumps(b)[:400]}")
        sys.exit(1)
    return b


def step(n, title):
    print(f"\n== {n}. {title}")


def fmt(v):
    return f"{v:,.0f}" if isinstance(v, (int, float)) and abs(v) >= 1000 else v


SFX = time.strftime("%H%M%S")
LEGAL = f"Kestrel Auto Forgings Pvt Ltd"

step(1, "Onboarding — AI pre-fills the new counterparty from the incorporation document")
st, pre = upload("/counterparty/api/counterparties/extract-doc",
                 DOCS / "02_Certificate_of_Incorporation_and_KYC.pdf", "rm.user", {"declaredType": "CONSTITUTION"})
pre = must(st, pre, "extract-doc")
print("  advisory prefill:", {k: pre.get(k) for k in ("legalName", "cin", "registrationNo", "gstin") if pre.get(k)})
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": LEGAL, "legalForm": "PRIVATE_LTD", "registrationNo": f"U29300MH2011PTC2{SFX}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "create counterparty")
cid, cref = cp["id"], cp["reference"]
print(f"  counterparty {cref} (id {cid}) · CDD tier {cp.get('cddTier')} · KYC {cp.get('kycStatus')}")
st, scr = call("POST", f"/counterparty/api/counterparties/{cid}/screening/run", actor="compliance.officer")
must(st, scr, "screening")
call("PUT", f"/counterparty/api/counterparties/{cid}/profile",
     {"incorporationDate": "2011-03-14", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"}, actor="rm.user")
st, kyc = call("POST", f"/counterparty/api/counterparties/{cid}/kyc/verify", actor="compliance.officer")
kyc = must(st, kyc, "kyc verify")
print(f"  screening run · KYC -> {kyc.get('kycStatus')}")
OUT.update(counterpartyRef=cref, counterpartyId=cid)

step(2, "Credit application — INR 150 Cr term loan, 84 months, secured on the Chakan plant")
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cid, "counterpartyRef": cref, "counterpartyName": LEGAL,
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 1_500_000_000, "currency": "INR", "tenorMonths": 84,
    "purpose": "Capex for a new 4,000-tonne forging line at Chakan",
    "collateralType": "PROPERTY", "collateralValue": 2_250_000_000, "secured": True}, actor="rm.user")
app = must(st, app, "create application")
ref = app["reference"]
OUT["applicationRef"] = ref
print(f"  application {ref} · status {app.get('status')}")

step(3, "Document intelligence — the supporting documents (advisory until a human confirms)")
for f in ["03_GST_Registration_and_Returns.pdf", "04_Bank_Statement_Summary.pdf",
          "05_Commercial_Credit_Bureau_Report.pdf", "06_Facility_Term_Sheet_CPs_and_Covenants.pdf"]:
    st, d = upload(f"/origination/api/applications/{ref}/documents/upload", DOCS / f, "analyst.user")
    d = must(st, d, f"upload {f}")
    st, ex = call("POST", f"/origination/api/doc-intel/documents/{d['id']}/extract", actor="analyst.user")
    ex = must(st, ex, f"extract {f}")
    print(f"  {f:44s} -> {ex.get('classifiedType'):18s} {len(ex.get('fields') or {}):2d} fields · "
          f"modelDrafted={ex.get('llmDrafted')}")

FS = "01_Audited_Financial_Statements_FY2025.pdf"
st, fxs = call("GET", "/origination/api/fin-extract/status")
fx_up = st == 200 and (fxs or {}).get("available")
if fx_up:
    step("3b", "FinExtract — extract the audited statements, adopt the snapshot as ONE batch")
    st, run = upload(f"/origination/api/applications/{ref}/fin-extract", DOCS / FS, "analyst.user")
    run = must(st, run, "send statement to FinExtract")
    for _ in range(60):
        if run.get("status") != "RUNNING":
            break
        time.sleep(2)
        st, run = call("GET", f"/origination/api/applications/{ref}/fin-extract/{run['id']}", actor="analyst.user")
    if run.get("status") != "READY":
        print(f"  !! FinExtract run ended {run.get('status')}: {run.get('error')}")
        sys.exit(1)
    snap = run.get("snapshot") or {}
    print(f"  run #{run['id']} READY: {run.get('mappedFigureCount')} figures map onto the spread, "
          f"{run.get('unmappedCount')} printed lines held back · module mapping {run.get('moduleMappingStrategy')}")
    st, ad = call("POST", f"/origination/api/applications/{ref}/fin-extract/{run['id']}/adopt",
                  {"basis": "STANDALONE", "note": "Checked to the signed audited accounts"}, actor="analyst.user")
    ad = must(st, ad, "adopt FinExtract batch")
    print(f"  analyst.user adopted ONE batch of {ad['run']['adoptedFigureCount']} figures (STANDALONE) -> "
          f"DRAFT spread v{ad['run']['spreadVersionNo']}, confirmed={ad['spread']['spreadConfirmed']}")
    print("  printed vs engine: " + ", ".join(
        f"{c['line']} {'agrees' if c['agree'] else 'DIFFERS'}" for c in ad.get("crossChecks") or []))
    st, _ = call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="analyst.user")
    print(f"  the adopter tries to confirm -> HTTP {st} (segregation of duties)")
    OUT["finExtractRun"] = run["id"]
else:
    step("3b", "FinExtract is offline — the built-in extraction is the labelled fallback")
    st, d = upload(f"/origination/api/applications/{ref}/documents/upload", DOCS / FS, "analyst.user")
    d = must(st, d, f"upload {FS}")
    st, fs_ex = call("POST", f"/origination/api/doc-intel/documents/{d['id']}/extract", actor="analyst.user")
    fs_ex = must(st, fs_ex, "extract FS")
    st, _ = call("POST", f"/origination/api/doc-intel/extractions/{fs_ex['id']}/confirm",
                 {"note": "Checked to audited accounts"}, actor="analyst.user")
    must(st, _, "confirm FS extraction")
    time.sleep(1.0)
    print("  NOTE: the built-in reader takes fewer lines from a Schedule III statement (e.g. it cannot tell current "
          "from non-current 'Borrowings'); complete the DRAFT in the grid before confirming.")
OUT["extractionPath"] = "FINEXTRACT" if fx_up else "BUILT_IN_FALLBACK"
st, spread = call("GET", f"/origination/api/applications/{ref}/analysis")
spread = must(st, spread, "read drafted spread")
periods = spread.get("periods") or []
print(f"  DRAFT spread: {len(periods)} period(s), confirmed={spread.get('spreadConfirmed')}")

step(4, "Spreading — a different human confirms the spread (maker != checker)")
st, _ = call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
must(st, _, "confirm spread")
r = (periods[0].get("ratios") if periods else {}) or {}
print(f"  engine ratios: DSCR {r.get('DSCR')} · NET_LEVERAGE {r.get('NET_LEVERAGE')} · "
      f"CURRENT {r.get('CURRENT_RATIO')} · INT_COV {r.get('INTEREST_COVERAGE')}")
OUT.update(ratios={k: r.get(k) for k in ("DSCR", "NET_LEVERAGE", "CURRENT_RATIO", "INTEREST_COVERAGE")})

step(5, "Rating — deterministic scorecard, confirmed by a named credit officer")
st, rt = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
rt = must(st, rt, "rate")
st, _ = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
must(st, _, "confirm rating")
print(f"  engine: grade {rt.get('finalGrade')} · PD {rt.get('pd')} · LGD {rt.get('lgd')} · EAD {fmt(rt.get('ead'))}")
OUT.update(grade=rt.get("finalGrade"), pd=rt.get("pd"))

step(6, "Collateral intelligence — extract the valuation report and the insurance schedule")
for f, kind in [("07_Valuation_Report_Chakan_Plant.pdf", "VALUATION_REPORT"),
                ("08_Insurance_Policy_Fire_and_Perils.pdf", "INSURANCE_POLICY")]:
    st, d = upload(f"/origination/api/applications/{ref}/documents/upload", DOCS / f, "analyst.user")
    d = must(st, d, f"upload {f}")
    st, ce = call("POST", f"/origination/api/collateral-intel/{ref}/extract", {"documentKind": kind, "documentId": d["id"]},
                  actor="analyst.user")
    ce = must(st, ce, f"collateral extract {f}")
    flds = ce.get("fields") or {}
    print(f"  {f:44s} -> {len(flds)} fields · missing mandatory: {ce.get('missingMandatory') or []}")

step(7, "Capital and RAROC pricing (deterministic)")
st, cap = call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.officer")
cap = must(st, cap, "capital")
st, pr = call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
pr = must(st, pr, "pricing")
print(f"  engine: RWA {fmt(cap.get('rwa'))} · capital {fmt(cap.get('capitalRequired'))} · "
      f"rate {pr.get('recommendedRate')} · RAROC {pr.get('raroc')} vs hurdle {pr.get('hurdleRaroc')}")
OUT.update(raroc=pr.get("raroc"), rwa=cap.get("rwa"))

step(8, "Covenant intelligence — extract covenants from the term sheet text, a human confirms")
cov_text = (HERE / "paste" / "covenants.txt").read_text()
st, cx = call("POST", f"/decision/api/covenants/intel/{ref}/extract", {"text": cov_text}, actor="credit.officer")
cx = must(st, cx, "covenant extract")
print(f"  {len(cx)} covenant candidate(s): " + ", ".join(
    f"{c.get('metric') or c.get('code')} {c.get('operator') or ''} {c.get('threshold') or ''}" for c in cx))
for c in cx[:4]:
    call("POST", f"/decision/api/covenants/intel/extractions/{c['id']}/confirm", {}, actor="credit.officer")

step(9, "Route per the DoA matrix and decide as the routed authority")
st, route = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
route = must(st, route, "route")
req = route.get("requiredAuthority")
decider = {"BOARD_COMMITTEE": "cro", "CREDIT_COMMITTEE": "credit.committee",
           "CREDIT_OFFICER": "credit.officer", "RM_HEAD": "rm.head"}.get(req, "cro")
print(f"  routed to {req} (committee={route.get('committeeMode')}, quorum {route.get('quorumRequired')})")
st, dec = call("POST", f"/decision/api/decisions/{ref}/decide", {
    "outcome": "APPROVE", "role": req, "rationale": "Strong coverage; secured 1.5x on the Chakan plant.",
    "conditions": ["First pari passu charge on the Chakan plant", "DSCR >= 1.30x"]}, actor=decider)
dec = must(st, dec, "decide")
print(f"  human: {dec.get('outcome')} ({dec.get('status')}) by {decider}")
OUT.update(routedTo=req, decision=dec.get("outcome"))

step(10, "Compliance certificate — AI reads the Q1 certificate against the covenants")
cert = (HERE / "paste" / "compliance_certificate.txt").read_text()
st, ca = call("POST", f"/decision/api/covenants/intel/{ref}/certificate/assess", {"text": cert}, actor="credit.officer")
ca = must(st, ca, "certificate assess")
print(f"  {len(ca)} assessment row(s): " + ", ".join(
    f"{a.get('systemMetric')} reported {a.get('reportedValue')} / recomputed {a.get('recomputedObserved')} "
    f"agreement={a.get('agreement')}" for a in ca))

step(11, "Book the exposure, run ECL, build the limit tree")
call("PATCH", f"/origination/api/applications/{ref}/status", {"status": "APPROVED"}, actor="credit.ops")
st, ex = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops")
ex = must(st, ex, "book")
st, ecl = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/ecl", actor="credit.ops")
ecl = must(st, ecl, "ecl")
st, lt = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
print(f"  engine: EAD {fmt(ex.get('ead'))} · IFRS9 stage {ecl.get('stage')} · ECL {fmt(ecl.get('ecl'))} · "
      f"limit tree HTTP {st}")

(HERE / "last-run.json").write_text(json.dumps(OUT, indent=2))
print(f"\nDONE — application {ref}, counterparty {cref}. Open it in the UI: Deals -> {ref}")
