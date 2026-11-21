#!/usr/bin/env python3
"""
Document-intelligence extraction + typed routing — e2e (batch/doc-routing).

Today only FINANCIAL_STATEMENT extraction routed anywhere (auto-drafts a spread on confirm);
every other document type was a dead-end SUGGESTED extraction that prefilled nothing. This
suite proves "extract all fields possible across origination" is now real AND governed: the
per-type parsers are WIDENED, and each CONFIRMED extraction ROUTES to the correct entity as an
ADVISORY, human-gated prefill — never auto-applying a figure of record.

It asserts, through the gateway on :8080:

  1. FINANCIAL_STATEMENT — the widened parser emits many canonical INPUT_LINES; confirm routes
     to a DRAFT spread. THE INVARIANT: the application's authoritative spreadConfirmed stays
     false (the figure path is untouched; a human still confirms the spread).

  2. KYC_ID — the shared identity parser emits the full borrower-profile key set (cin / pan /
     gstin / legalName / …); confirm routes an ADVISORY PENDING profile-prefill SUGGESTION to
     the counterparty. THE INVARIANT: the borrower PROFILE itself is byte-identical before vs
     after (completeness unchanged) — the suggestion writes no profile field; the human applies
     it via the audited profile submit.

  3. FACILITY_DOC — the parser emits facility fields; confirm routes a DRAFT ProposedFacility via
     the same facility-add path a human uses. THE INVARIANT: the pre-existing PRIMARY facility is
     unchanged; the draft is additive.

  4. VALUATION_REPORT — confirm routes into CollateralIntelligenceService as a SUGGESTED
     CollateralExtraction. THE INVARIANT: no Collateral is materialised by routing (advisory);
     a further human confirm is what creates the real Collateral.

  5. CLASSIFIER — a valuation document with NO declared type classifies from its CONTENT as
     VALUATION_REPORT (classifyByText understands the new collateral kinds).

  6. SYNTHETIC — a text-less (filename-only) KYC / FACILITY_DOC / FINANCIAL_STATEMENT extraction is
     a placeholder (doc-intel-synthetic): it can be confirmed, but routing skips every figure target
     (no profile suggestion, no draft facility, no draft spread; routedRef skipped:SYNTHETIC, a
     SYSTEM DOC_ROUTING_SKIPPED event). The collateral route is the exception asserted in 4: it
     re-reads the document's own text, so a synthetic DocExtraction over a valuation still routes.

Assumes the stack is up on the gateway (bash scripts/run-all.sh), like the other suites.
Registered in run_regression (scripts/run_regression.py) and also runnable standalone
against the gateway.
"""
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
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


def upload(ref, filename, text, declared_type=None, actor="analyst.user"):
    """Manually-built multipart/form-data upload of a plain-text document to origination."""
    boundary = "----helixDocRoute" + hashlib.sha1(str(time.time()).encode()).hexdigest()[:12]
    parts = []
    if declared_type:
        parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"declaredType\""
                      f"\r\n\r\n{declared_type}\r\n").encode())
    parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                  f"filename=\"{filename}\"\r\nContent-Type: text/plain\r\n\r\n").encode()
                 + text.encode() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    body = b"".join(parts)
    req = urllib.request.Request(GW + f"/origination/api/applications/{ref}/documents/upload",
                                 data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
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


def suggested_extraction(doc_id):
    """The auto-created SUGGESTED extraction for an uploaded document."""
    st, exts = call("GET", f"/origination/api/doc-intel/documents/{doc_id}/extractions")
    exts = must(st, exts, "list extractions")
    sug = [e for e in exts if e.get("status") == "SUGGESTED"]
    return sug[0] if sug else (exts[0] if exts else None)


def field_keys(ext):
    return set((ext.get("fields") or {}).keys())


# ---------------------------------------------------------------- shared setup
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Helix Doc Routing Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": "HDR001",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "counterparty")
CP_REF = cp["reference"]


def make_app(amount=300_000_000):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": CP_REF, "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    return must(st, app, "application")["reference"]


# ============================================================ 1. FINANCIAL_STATEMENT -> DRAFT spread
print("\n== 1. FINANCIAL_STATEMENT: widened lines -> DRAFT spread (spreadConfirmed stays false) ==")
FS_TEXT = "\n".join([
    "Statement of Profit and Loss FY2024",
    "Revenue from operations: INR 5000000000",
    "Cost of goods sold: INR 3000000000",
    "Other expenses: INR 400000000",
    "Depreciation: INR 200000000",
    "Finance costs: INR 120000000",
    "Tax expense: INR 150000000",
    "Total assets: INR 6000000000",
    "Current assets: INR 2600000000",
    "Cash and cash equivalents: INR 700000000",
    "Current liabilities: INR 1400000000",
    "Short-term borrowings: INR 450000000",
    "Long-term borrowings: INR 1100000000",
    "Net worth: INR 3000000000",
    "Net cash from operating activities: INR 900000000",
    "Statutory auditor: Sterling Audit LLP",
])
fs_ref = make_app()
st, doc = upload(fs_ref, "financials.txt", FS_TEXT, declared_type="FINANCIAL_STATEMENT")
doc = must(st, doc, "upload FS")
check("FS document classified FINANCIAL_STATEMENT with real text",
      doc.get("classifiedType") == "FINANCIAL_STATEMENT" and doc.get("extractionMethod") == "TEXT",
      str(doc.get("classifiedType")))
fs_ext = suggested_extraction(doc["id"])
fs_keys = field_keys(fs_ext)
check("widened FS parser emits many canonical INPUT_LINES (>=10 fields)", len(fs_keys) >= 10, str(sorted(fs_keys)))
check("FS fields include revenue/cogs/total_assets/net_worth/cfo",
      {"revenue", "cogs", "total_assets", "net_worth", "cfo"}.issubset(fs_keys), str(sorted(fs_keys)))

st, appBefore = call("GET", f"/origination/api/applications/{fs_ref}")
appBefore = must(st, appBefore, "app before")
check("authoritative spread UNCONFIRMED before confirm", appBefore.get("spreadConfirmed") is False,
      str(appBefore.get("spreadConfirmed")))

st, conf = call("POST", f"/origination/api/doc-intel/extractions/{fs_ext['id']}/confirm", actor="analyst.user")
conf = must(st, conf, "confirm FS extraction")

st, appAfter = call("GET", f"/origination/api/applications/{fs_ref}")
appAfter = must(st, appAfter, "app after")
check("INVARIANT: spreadConfirmed STILL false after routing (figure path untouched)",
      appAfter.get("spreadConfirmed") is False, str(appAfter.get("spreadConfirmed")))
st, exts = call("GET", f"/origination/api/doc-intel/documents/{doc['id']}/extractions")
routed = must(st, exts, "extractions after")[0]
check("FS extraction routed to SPREAD_DRAFT", routed.get("routedTarget") == "SPREAD_DRAFT",
      str(routed.get("routedTarget")))


# ============================================================ 2. KYC_ID -> borrower-profile prefill
print("\n== 2. KYC_ID: identity parser -> ADVISORY profile-prefill suggestion (profile unchanged) ==")
KYC_TEXT = "\n".join([
    "Name of Company: Helix Doc Routing Ltd",
    "CIN: U27100MH2015PLC123456",
    "PAN: AAACH1234C",
    "GSTIN: 27AAACH1234C1Z5",
    "Date of incorporation: 2015-06-01",
    "Registered office address: Plot 21 MIDC Pune",
    "Directors: Anil Kumar, Priya Nair",
])
kyc_ref = make_app()
st, profBefore = call("GET", f"/counterparty/api/counterparties/by-reference/{CP_REF}/profile")
profBefore = must(st, profBefore, "profile before")
pct_before = profBefore["completeness"]["overallPct"]
st, sugBefore = call("GET", f"/counterparty/api/counterparties/by-reference/{CP_REF}/profile/suggestions")
n_before = len(must(st, sugBefore, "suggestions before"))

st, doc = upload(kyc_ref, "kyc.txt", KYC_TEXT, declared_type="KYC_ID")
doc = must(st, doc, "upload KYC")
kyc_ext = suggested_extraction(doc["id"])
kyc_keys = field_keys(kyc_ext)
check("KYC parser emits the full identity key set (cin/pan/gstin/legalName present)",
      {"cin", "pan", "gstin", "legalName"}.issubset(kyc_keys), str(sorted(kyc_keys)))

st, conf = call("POST", f"/origination/api/doc-intel/extractions/{kyc_ext['id']}/confirm", actor="analyst.user")
must(st, conf, "confirm KYC extraction")

st, sugAfter = call("GET", f"/counterparty/api/counterparties/by-reference/{CP_REF}/profile/suggestions")
sugAfter = must(st, sugAfter, "suggestions after")
check("confirm routed an advisory PENDING profile-prefill suggestion", len(sugAfter) == n_before + 1,
      f"{n_before} -> {len(sugAfter)}")
newest = sugAfter[0] if sugAfter else {}
check("suggestion is advisory + PENDING + carries the parsed fields",
      newest.get("advisory") is True and newest.get("status") == "PENDING"
      and {"cin", "pan"}.issubset(set((newest.get("fields") or {}).keys())), str(newest.get("status")))
check("suggestion sourceType records the doc type (KYC_ID)", newest.get("sourceType") == "KYC_ID",
      str(newest.get("sourceType")))

# ATTRIBUTION on the one rewritten site that had no assertion anywhere. PROFILE_PREFILL_SUGGESTED
# was flipped from audit.ai to audit.engine because counterparty-service calls no model and
# structurally cannot (the class injects only AuditService and AiGovernanceClient) -- but with no
# suite asserting it, restoring audit.ai here would have passed the entire 137-suite gate in
# silence. A fix nothing would notice reverting is not a closed defect.
st, sug_aud = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={CP_REF}")
sug_aud = sug_aud if isinstance(sug_aud, list) else []
prefill_ev = [e for e in sug_aud if e.get("eventType") == "PROFILE_PREFILL_SUGGESTED"]
check("the advisory prefill is on the counterparty's trail at all",
      len(prefill_ev) >= 1, str(sorted({e.get("eventType") for e in sug_aud})))
check("PROFILE_PREFILL_SUGGESTED is stamped SYSTEM/'engine', NOT AI — this service calls no model",
      all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in prefill_ev),
      str([(e.get("actor"), e.get("actorType")) for e in prefill_ev]))
# The capability is asserted BY NAME: audit.engine stamps the actor as the literal "engine", so
# without it a SYSTEM advisory event is anonymous and no longer joins to its AI_GOVERNANCE master.
check("...and it still names its governed capability and records modelCall false",
      all((e.get("detail") or {}).get("capability") == "borrower-profile-prefill"
          and (e.get("detail") or {}).get("modelCall") is False for e in prefill_ev),
      str([(e.get("detail") or {}) for e in prefill_ev][:1]))
# modelCall:false is a claim about THIS act in THIS service, not about the provenance of the field
# VALUES -- which came from a DocExtraction upstream that may well have been model-drafted. The
# event must therefore still carry the resolvable hop to that extraction's own attribution.
check("the event keeps the resolvable hop to the upstream extraction's own attribution",
      all((e.get("detail") or {}).get("sourceRef") for e in prefill_ev),
      str([(e.get("detail") or {}).get("sourceRef") for e in prefill_ev]))

st, profAfter = call("GET", f"/counterparty/api/counterparties/by-reference/{CP_REF}/profile")
profAfter = must(st, profAfter, "profile after")
check("INVARIANT: borrower profile completeness UNCHANGED (suggestion wrote no profile field)",
      profAfter["completeness"]["overallPct"] == pct_before,
      f"{pct_before} -> {profAfter['completeness']['overallPct']}")

st, exts = call("GET", f"/origination/api/doc-intel/documents/{doc['id']}/extractions")
check("KYC extraction routed to PROFILE_PREFILL",
      must(st, exts, "kyc exts")[0].get("routedTarget") == "PROFILE_PREFILL",
      str(exts[0].get("routedTarget")))

# Human gate still owns the write: applying the suggestion only closes it (APPLIED), not the profile.
st, applied = call("POST", f"/counterparty/api/counterparties/profile/suggestions/{newest['id']}/apply",
                   actor="rm.user")
applied = must(st, applied, "apply suggestion")
check("human apply-gate marks the suggestion APPLIED (real write stays the profile submit)",
      applied.get("status") == "APPLIED", str(applied.get("status")))


# ============================================================ 3. FACILITY_DOC -> draft ProposedFacility
print("\n== 3. FACILITY_DOC: facility fields -> draft ProposedFacility (primary unchanged) ==")
FAC_TEXT = "\n".join([
    "SANCTION LETTER",
    "Facility type: Working Capital",
    "Sanctioned amount: INR 250000000",
    "Currency: INR",
    "Tenor (months): 36",
    "Purpose: Working capital requirements",
    "Rate of interest: 9.25",
    "Rate type: FLOATING",
    "Benchmark: EBLR",
    "Spread (bps): 150",
    "Sublimit: WCDL 100000000",
    "Name of borrower: Helix Doc Routing Ltd",
])
fac_ref = make_app()
st, facsBefore = call("GET", f"/origination/api/applications/{fac_ref}/facilities")
facsBefore = must(st, facsBefore, "facilities before")
n_fac_before = len(facsBefore)
primary_before = next((f for f in facsBefore if f.get("primary")), None)

st, doc = upload(fac_ref, "sanction.txt", FAC_TEXT, declared_type="FACILITY_DOC")
doc = must(st, doc, "upload facility")
fac_ext = suggested_extraction(doc["id"])
fac_keys = field_keys(fac_ext)
check("facility parser emits amount/facilityType/tenorMonths/benchmarkCode",
      {"amount", "facilityType", "tenorMonths", "benchmarkCode"}.issubset(fac_keys), str(sorted(fac_keys)))

st, conf = call("POST", f"/origination/api/doc-intel/extractions/{fac_ext['id']}/confirm", actor="analyst.user")
must(st, conf, "confirm facility extraction")

st, facsAfter = call("GET", f"/origination/api/applications/{fac_ref}/facilities")
facsAfter = must(st, facsAfter, "facilities after")
check("confirm routed a NEW draft facility (count +1)", len(facsAfter) == n_fac_before + 1,
      f"{n_fac_before} -> {len(facsAfter)}")
draft = next((f for f in facsAfter if not f.get("primary")
              and abs(float(f.get("amount", 0)) - 250000000) < 1), None)
check("draft facility carries the extracted amount (250,000,000) and WORKING_CAPITAL type",
      draft is not None and draft.get("facilityType") == "WORKING_CAPITAL", str(draft))
primary_after = next((f for f in facsAfter if f.get("primary")), None)
check("INVARIANT: pre-existing PRIMARY facility unchanged (additive routing, no overwrite)",
      primary_before and primary_after and primary_after.get("amount") == primary_before.get("amount")
      and primary_after.get("reference") == primary_before.get("reference"), str(primary_after))

st, exts = call("GET", f"/origination/api/doc-intel/documents/{doc['id']}/extractions")
check("facility extraction routed to FACILITY_DRAFT",
      must(st, exts, "fac exts")[0].get("routedTarget") == "FACILITY_DRAFT",
      str(exts[0].get("routedTarget")))

# ATTRIBUTION on the one site whose class changed UNCONDITIONALLY — on every run and every
# provider, not just on the no-model default. FACILITY_ROUTED_FROM_DOC went from audit.ai to
# audit.engine because ROUTING an already-confirmed extraction into a draft facility is a
# deterministic mapping: the model act, if any, happened earlier and is recorded on that
# extraction's own DOC_EXTRACTED event, where llmDrafted is true. Claiming it again here would
# attribute a SECOND model act that never happened. Nothing asserted this before or after, so
# restoring audit.ai would have passed the whole gate in silence.
st, fac_aud = call("GET", f"/origination/api/audit/subject?type=Application&id={fac_ref}")
fac_aud = fac_aud if isinstance(fac_aud, list) else []
routed_ev = [e for e in fac_aud if e.get("eventType") == "FACILITY_ROUTED_FROM_DOC"]
check("the routing act is on the deal's trail at all",
      len(routed_ev) >= 1, str(sorted({e.get("eventType") for e in fac_aud})))
check("FACILITY_ROUTED_FROM_DOC is SYSTEM/'engine' — routing is a deterministic mapping",
      all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in routed_ev),
      str([(e.get("actor"), e.get("actorType")) for e in routed_ev]))
check("...and it names the governed capability, with modelCall false (no SECOND model act)",
      all((e.get("detail") or {}).get("capability") == "document-intelligence"
          and (e.get("detail") or {}).get("modelCall") is False for e in routed_ev),
      str([(e.get("detail") or {}) for e in routed_ev][:1]))
# The real model act -- if one happened -- belongs to the EXTRACTION, and this assertion is what
# makes the line above a division of labour rather than a disappearance: routing claims no model,
# because the extraction is where the claim lives.
extract_ev = [e for e in fac_aud if e.get("eventType") == "DOC_EXTRACTED"]
check("the extraction it routed carries the model-claim instead (that is where it belongs)",
      len(extract_ev) >= 1
      and all("modelCall" in (e.get("detail") or {}) or "llmDrafted" in (e.get("detail") or {})
              for e in extract_ev),
      str([(e.get("detail") or {}).get("modelCall") for e in extract_ev]))


# ============================================================ 4. VALUATION_REPORT -> collateral extraction
print("\n== 4. VALUATION_REPORT: confirm -> SUGGESTED CollateralExtraction (no Collateral until human confirm) ==")
VAL_TEXT = ("VALUATION REPORT | Property type: Industrial warehouse | "
            "Address: Plot 14 Phase 2 Pune | Market value: INR 48000000 | "
            "Valuation date: 2026-03-15 | Valuer: Knight and Co Surveyors")
val_ref = make_app()
st, colBefore = call("GET", f"/origination/api/collateral-intel/{val_ref}/extractions")
n_col_before = len(must(st, colBefore, "collateral exts before"))

st, doc = upload(val_ref, "valuation.txt", VAL_TEXT, declared_type="VALUATION_REPORT")
doc = must(st, doc, "upload valuation")
check("valuation document classified VALUATION_REPORT", doc.get("classifiedType") == "VALUATION_REPORT",
      str(doc.get("classifiedType")))
val_ext = suggested_extraction(doc["id"])
# The doc-intel parser recognises no field in a valuation report (its keys are the collateral
# extractor's business), so this DocExtraction is a SYNTHETIC placeholder over TEXT. Synthetic rows
# are routed nowhere — EXCEPT here: the collateral route never reads these placeholder fields, it
# re-extracts from the uploaded document's own text through CollateralIntelligenceService.
check("valuation DocExtraction is synthetic over TEXT (nothing the doc-intel parser recognises)",
      val_ext.get("synthetic") is True and val_ext.get("sourceStatus") == "TEXT"
      and val_ext.get("model") == "doc-intel-synthetic",
      str({k: val_ext.get(k) for k in ("model", "synthetic", "sourceStatus")}))
st, conf = call("POST", f"/origination/api/doc-intel/extractions/{val_ext['id']}/confirm", actor="analyst.user")
must(st, conf, "confirm valuation extraction")

st, colAfter = call("GET", f"/origination/api/collateral-intel/{val_ref}/extractions")
colAfter = must(st, colAfter, "collateral exts after")
check("confirm routed a SUGGESTED CollateralExtraction (count +1)", len(colAfter) == n_col_before + 1,
      f"{n_col_before} -> {len(colAfter)}")
col = colAfter[0] if colAfter else {}
check("INVARIANT: collateral extraction is SUGGESTED with NO Collateral materialised (advisory)",
      col.get("status") == "SUGGESTED" and col.get("linkedCollateralId") is None
      and col.get("collateralType") == "PROPERTY", str(col.get("status")))

st, exts = call("GET", f"/origination/api/doc-intel/documents/{doc['id']}/extractions")
check("valuation extraction routed to COLLATERAL_EXTRACTION",
      must(st, exts, "val exts")[0].get("routedTarget") == "COLLATERAL_EXTRACTION",
      str(exts[0].get("routedTarget")))

# The human confirm is the sole gate that materialises a real Collateral.
st, created = call("POST", f"/origination/api/collateral-intel/extractions/{col['id']}/confirm",
                   actor="collateral.analyst")
created = must(st, created, "confirm collateral extraction")
check("human confirm materialises the real Collateral (marketValue 48,000,000)",
      created.get("id") is not None and abs(float(created.get("marketValue", 0)) - 48000000) < 1,
      str(created.get("marketValue")))


# ============================================================ 5. content classification (classifyByText)
print("\n== 5. CLASSIFIER: a valuation doc with NO declared type classifies from CONTENT ==")
cls_ref = make_app()
st, doc = upload(cls_ref, "document.txt", VAL_TEXT)   # no declaredType, generic filename
doc = must(st, doc, "upload undeclared valuation")
check("classifyByText types the collateral document as VALUATION_REPORT from its content",
      doc.get("classifiedType") == "VALUATION_REPORT", str(doc.get("classifiedType")))


# ============================================================ 6. SYNTHETIC extractions route nowhere
print("\n== 6. SYNTHETIC (text-less) extractions: confirm records review, routing skips every figure target ==")


def json_upload(ref, filename, declared):
    st, d = call("POST", f"/origination/api/applications/{ref}/documents",
                 {"fileName": filename, "declaredType": declared}, actor="analyst.user")
    return must(st, d, f"text-less upload {declared}")


def skipped_ok(ref, doc_id, ext_id, label):
    st, exts = call("GET", f"/origination/api/doc-intel/documents/{doc_id}/extractions")
    row = next((e for e in must(st, exts, "exts") if e["id"] == ext_id), {})
    check(f"{label}: routedTarget NONE, routedRef skipped:SYNTHETIC",
          row.get("routedTarget") == "NONE" and row.get("routedRef") == "skipped:SYNTHETIC",
          str((row.get("routedTarget"), row.get("routedRef"))))
    st, aud = call("GET", f"/origination/api/audit/subject?type=Application&id={ref}")
    ev = [e for e in (aud or []) if e.get("eventType") == "DOC_ROUTING_SKIPPED"
          and (e.get("detail") or {}).get("extractionId") == ext_id]
    check(f"{label}: DOC_ROUTING_SKIPPED is on the trail, SYSTEM/engine, reason SYNTHETIC, modelCall false",
          len(ev) == 1 and ev[0].get("actorType") == "SYSTEM" and ev[0].get("actor") == "engine"
          and (ev[0].get("detail") or {}).get("reason") == "SYNTHETIC"
          and (ev[0].get("detail") or {}).get("modelCall") is False,
          str([(e.get("actorType"), e.get("detail")) for e in ev]))


# KYC: a hash-built CIN and a sample address must never reach the counterparty as "extracted".
syn_ref = make_app()
st, sugs0 = call("GET", f"/counterparty/api/counterparties/by-reference/{CP_REF}/profile/suggestions")
n0 = len(must(st, sugs0, "suggestions before synthetic KYC"))
kdoc = json_upload(syn_ref, "kyc_scan.pdf", "KYC_ID")
kext = suggested_extraction(kdoc["id"])
check("text-less KYC upload is a SYNTHETIC placeholder (doc-intel-synthetic, NO_SOURCE_TEXT)",
      kext.get("synthetic") is True and kext.get("model") == "doc-intel-synthetic"
      and kext.get("sourceStatus") == "NO_SOURCE_TEXT",
      str({k: kext.get(k) for k in ("model", "synthetic", "sourceStatus")}))
st, kc = call("POST", f"/origination/api/doc-intel/extractions/{kext['id']}/confirm", actor="analyst.user")
check("a synthetic extraction can still be CONFIRMED (the confirm records review)",
      st == 200 and (kc or {}).get("status") == "CONFIRMED", f"{st} {kc}")
st, sugs1 = call("GET", f"/counterparty/api/counterparties/by-reference/{CP_REF}/profile/suggestions")
check("synthetic KYC routed NO profile-prefill suggestion (count unchanged)",
      len(must(st, sugs1, "suggestions after synthetic KYC")) == n0, f"{n0} -> {len(sugs1 or [])}")
skipped_ok(syn_ref, kdoc["id"], kext["id"], "synthetic KYC")

# FACILITY_DOC: no draft facility from placeholder amounts.
st, f0 = call("GET", f"/origination/api/applications/{syn_ref}/facilities")
nf0 = len(must(st, f0, "facilities before synthetic facility doc"))
fdoc = json_upload(syn_ref, "sanction_scan.pdf", "FACILITY_DOC")
fext = suggested_extraction(fdoc["id"])
must(*call("POST", f"/origination/api/doc-intel/extractions/{fext['id']}/confirm", actor="analyst.user"),
     "confirm synthetic facility doc")
st, f1 = call("GET", f"/origination/api/applications/{syn_ref}/facilities")
check("synthetic FACILITY_DOC drafted NO facility (count unchanged)",
      len(must(st, f1, "facilities after")) == nf0, f"{nf0} -> {len(f1 or [])}")
skipped_ok(syn_ref, fdoc["id"], fext["id"], "synthetic FACILITY_DOC")

# FINANCIAL_STATEMENT: no DRAFT spread from placeholder figures.
sdoc = json_upload(syn_ref, "statement_scan.pdf", "FINANCIAL_STATEMENT")
sext = suggested_extraction(sdoc["id"])
must(*call("POST", f"/origination/api/doc-intel/extractions/{sext['id']}/confirm", actor="analyst.user"),
     "confirm synthetic FS")
st, an = call("GET", f"/origination/api/applications/{syn_ref}/analysis")
check("synthetic FINANCIAL_STATEMENT drafted NO spread (grid still empty)",
      st == 200 and (an or {}).get("periods") == [], str(len((an or {}).get("periods") or [])))
skipped_ok(syn_ref, sdoc["id"], sext["id"], "synthetic FINANCIAL_STATEMENT")


print(f"\n== Doc extraction + routing e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
