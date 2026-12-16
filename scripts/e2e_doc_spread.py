#!/usr/bin/env python3
"""
Doc-capture honesty + AI-EXTRACT -> GRID -> HUMAN-CONFIRM link — e2e (U-G, rebased for 5.3.2 / 5.3.10).

  A. READ, NOT INVENTED. A real statement is uploaded as TEXT through the multipart
     POST /documents/upload. The extraction's values EQUAL the statement's own numbers, and every
     field cites the 1-based LINE it was read from (sourceLine N) with sourcePage null — the text
     records no page breaks, and the line number used to be published as a page. A second deal's
     statement yields ITS numbers: values follow the document, not a per-deal hash.
     (This section used to assert that a text-LESS document produced per-deal "plausible" figures
     at 0.86-0.97 confidence — i.e. it certified the invention as a feature.)

  A2. SYNTHETIC, LABELLED, INERT. A text-less JSON upload still records the per-type keys, but as
     placeholders: model doc-intel-synthetic, synthetic true, sourceStatus NO_SOURCE_TEXT, every
     field {confidence:null, sourcePage:null, sourceLine:null, synthetic:true}, overallConfidence
     null; no model is asked to draft from a file name. It may be CONFIRMED (that records review),
     but from-extraction refuses it with 409 SYNTHETIC_EXTRACTION — by id and as the latest
     confirmed — routing skips it, and the deal's CONFIRMED spread and its rating / pricing are
     byte-identical after every refusal. The flags are derived from the PERSISTED row, so a history
     re-read carries them too. A text-bearing document the parser recognises nothing in is
     synthetic with sourceStatus TEXT.

  B. REAL, TRUTHFUL AI->GRID LINK on the text-derived extraction: confirming it auto-drafts an
     UNCONFIRMED spread; from-extraction lands a DRAFT whose cells carry the citation as
     source_coordinates "line N" with sourcePage null; derived lines are engine-computed; the
     authoritative gate flips only on spread/confirm; re-running returns to DRAFT; the source
     extraction row is byte-identical; SPREAD_DRAFTED_FROM_EXTRACTION is SYSTEM/engine.

  C. GUARDS — another deal's extraction -> 400; unknown id -> 404; a KYC extraction with no figure
     fields -> 400 (nothing invented).

Against the gateway on :8080 (this suite binds no ports). Registered in run_regression before
e2e_lifecycle_rekyc.
"""
import json
import sys
import time
import urllib.error
import urllib.request
import uuid

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-9:]


def _send(req):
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


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    return _send(req)


def upload_text(ref, filename, text, declared, actor="analyst.user"):
    """multipart/form-data POST of a real plain-text document (+ declaredType)."""
    b = "----ds" + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="declaredType"\r\n\r\n{declared}\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: text/plain\r\n\r\n").encode() + text.encode() + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(GW + f"/origination/api/applications/{ref}/documents/upload",
                                 data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={b}")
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


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:400]}")
        sys.exit(1)
    return b


def msg_of(b):
    return (b.get("message") if isinstance(b, dict) else str(b)) or ""


def fval(ext, key):
    f = (ext.get("fields") or {}).get(key)
    return f.get("value") if isinstance(f, dict) else f


def cell(analysis, key):
    for p in analysis.get("periods", []):
        for c in p.get("lines", []):
            if c.get("taxonomyKey") == key:
                return c
    return None


def make_deal(suffix, amount):
    """counterparty -> application; returns (counterparty, appRef). Unique per run."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"DocSpread {suffix} {TOKEN} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"DSPREAD{TOKEN}{suffix}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "cp " + suffix)
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    ref = must(st, app, "app " + suffix)["reference"]
    return cp, ref


def newest_suggested(doc_id):
    st, exs = call("GET", f"/origination/api/doc-intel/documents/{doc_id}/extractions")
    exs = must(st, exs, f"extractions of document {doc_id}")
    sug = next((e for e in exs if e.get("status") == "SUGGESTED"), None)
    if sug is None:
        must(0, exs, f"no SUGGESTED extraction for document {doc_id}")
    return sug


def statement(lines):
    """(text, {key: (lineNo, value)}) from [(text line, key or None, expected value)]."""
    expected = {}
    for i, (_txt, key, val) in enumerate(lines, start=1):
        if key:
            expected[key] = (i, val)
    return "\n".join(t for t, _k, _v in lines) + "\n", expected


def canon(x):
    return json.dumps(x, sort_keys=True)


def snapshot(ref):
    st_a, an = call("GET", f"/origination/api/applications/{ref}/analysis")
    st_r, risk = call("GET", f"/risk/api/risk/{ref}")
    rt, pr = (risk or {}).get("rating") or {}, (risk or {}).get("pricing") or {}
    return {"status": (st_a, st_r), "analysis": canon(an), "spreadConfirmed": (an or {}).get("spreadConfirmed"),
            "risk": canon(risk),
            "figures": {"finalGrade": rt.get("finalGrade"), "pd": rt.get("pd"), "lgd": rt.get("lgd"),
                        "recommendedRate": pr.get("recommendedRate"), "raroc": pr.get("raroc")}}


def audit_of(ref):
    st, aud = call("GET", f"/origination/api/audit/subject?type=Application&id={ref}")
    return aud if st == 200 and isinstance(aud, list) else []


STMT_A, EXP_A = statement([
    ("Audited Financial Statements FY2025", "reporting_period", "FY2025"),
    ("Revenue from operations: INR 4,800,000,000", "revenue", 4_800_000_000),
    ("Cost of materials consumed: INR 2,900,000,000", "cogs", 2_900_000_000),
    ("Operating expenses: INR 700,000,000", "operating_expenses", 700_000_000),
    ("Depreciation: INR 150,000,000", "depreciation", 150_000_000),
    ("Finance costs: INR 120,000,000", "interest_expense", 120_000_000),
    ("Tax expense: INR 180,000,000", "tax", 180_000_000),
    ("Total assets: INR 6,100,000,000", "total_assets", 6_100_000_000),
    ("Total current assets: INR 2,400,000,000", "current_assets", 2_400_000_000),
    ("Cash and cash equivalents: INR 450,000,000", "cash", 450_000_000),
    ("Total current liabilities: INR 1,500,000,000", "current_liabilities", 1_500_000_000),
    ("Short-term borrowings: INR 400,000,000", "short_term_debt", 400_000_000),
    ("Long-term borrowings: INR 1,300,000,000", "long_term_debt", 1_300_000_000),
    ("Net worth: INR 2,900,000,000", "net_worth", 2_900_000_000),
    ("Net cash from operating activities: INR 800,000,000", "cfo", 800_000_000),
    ("Statutory auditor: Example & Co LLP", "auditor", "Example & Co LLP"),
])
STMT_B, EXP_B = statement([
    ("Statement of Profit and Loss FY2024", "reporting_period", "FY2024"),
    ("Net worth: INR 9,100,000,000", "net_worth", 9_100_000_000),
    ("Revenue from operations: INR 12,750,000,000", "revenue", 12_750_000_000),
])
FIGURE_KEYS_A = [k for k, (_l, v) in EXP_A.items() if isinstance(v, int)]

# ============================================================ A. read, not invented
print("\n== A. A real statement uploaded as TEXT: values EQUAL the text, each field cites sourceLine N ==")
cpA, refA = make_deal("A", 300_000_000)
cpB, refB = make_deal("B", 2_000_000_000)
st, docA = upload_text(refA, f"DocSpreadA_{TOKEN}_FY2025_statement.txt", STMT_A, "FINANCIAL_STATEMENT")
docA = must(st, docA, "upload statement A")
check("A: the statement was stored with its real text (method TEXT)", docA.get("extractionMethod") == "TEXT",
      str(docA.get("extractionMethod")))
st, extA = call("POST", f"/origination/api/doc-intel/documents/{docA['id']}/extract", actor="doc.intel")
extA = must(st, extA, "extract A")
check("A: a SUGGESTED, document-derived extraction (model doc-intel-ocr-v1, synthetic false, sourceStatus TEXT)",
      extA["status"] == "SUGGESTED" and extA.get("model") == "doc-intel-ocr-v1"
      and extA.get("synthetic") is False and extA.get("sourceStatus") == "TEXT",
      str({k: extA.get(k) for k in ("status", "model", "synthetic", "sourceStatus")}))
check("A: the extraction states its confidence (0.90 for a content parse)", extA.get("overallConfidence") == 0.9,
      str(extA.get("overallConfidence")))
fA = extA.get("fields") or {}
wrong = {k: (fA.get(k) or {}).get("value") for k, (_l, v) in EXP_A.items() if (fA.get(k) or {}).get("value") != v}
check(f"A: all {len(EXP_A)} expected fields carry EXACTLY the statement's own values", not wrong, f"wrong={wrong}")
bad_line = {k: (fA.get(k) or {}).get("sourceLine") for k, (ln, _v) in EXP_A.items()
            if (fA.get(k) or {}).get("sourceLine") != ln}
check("A: every field cites the 1-based LINE it was read from (sourceLine N)", not bad_line,
      f"expected {{k: line}}; got {bad_line}")
check("A: ...and NO field claims a page (sourcePage null — the text records no page breaks)",
      all(isinstance(fA.get(k), dict) and "sourcePage" in fA[k] and fA[k]["sourcePage"] is None for k in EXP_A),
      str({k: (fA.get(k) or {}).get("sourcePage") for k in list(EXP_A)[:4]}))
check("A: no field is flagged synthetic", all(not (fA.get(k) or {}).get("synthetic") for k in EXP_A))
st, docB = upload_text(refB, f"DocSpreadB_{TOKEN}_FY2024_statement.txt", STMT_B, "FINANCIAL_STATEMENT")
docB = must(st, docB, "upload statement B")
st, extB = call("POST", f"/origination/api/doc-intel/documents/{docB['id']}/extract", actor="doc.intel")
extB = must(st, extB, "extract B")
check("A: a second deal's statement yields ITS numbers on ITS lines — values follow the document",
      all((extB["fields"].get(k) or {}).get("value") == v and (extB["fields"].get(k) or {}).get("sourceLine") == ln
          for k, (ln, v) in EXP_B.items()),
      str({k: extB["fields"].get(k) for k in EXP_B}))
ext_ev = [e for e in audit_of(refA) if e.get("eventType") == "DOC_EXTRACTED"]
check("A: DOC_EXTRACTED records a content-derived, non-synthetic reading of TEXT",
      any((e.get("detail") or {}).get("contentDerived") is True and (e.get("detail") or {}).get("synthetic") is False
          and (e.get("detail") or {}).get("sourceStatus") == "TEXT" for e in ext_ev),
      str([(e.get("detail") or {}) for e in ext_ev][:1]))

# ============================================================ B. AI-extract -> DRAFT grid -> human confirm
print("\n== B. AI-EXTRACT -> GRID -> HUMAN-CONFIRM (extraction never auto-applies; gate on confirm) ==")
st, an0 = call("GET", f"/origination/api/applications/{refA}/analysis")
an0 = must(st, an0, "analysis(A) pre-spread")
check("fresh deal has NO spread yet (grid empty)", an0.get("periods") == [] and an0["spreadConfirmed"] is False,
      f"periods={len(an0.get('periods') or [])} confirmed={an0.get('spreadConfirmed')}")

st, r = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction", {}, actor="analyst.user")
check("from-extraction refuses when no CONFIRMED extraction exists -> 400", st == 400, f"{st} {r}")
check("...400 explains a confirmed extraction is required", "confirm" in msg_of(r).lower(), msg_of(r))

st, cext = call("POST", f"/origination/api/doc-intel/extractions/{extA['id']}/confirm",
                {"note": "reviewed for spread pre-fill"}, actor="analyst.user")
cext = must(st, cext, "confirm extraction A")
check("extraction confirmed (CONFIRMED, records the human reviewer)",
      cext["status"] == "CONFIRMED" and cext["reviewedBy"] == "analyst.user", str(cext.get("status")))

st, an1 = call("GET", f"/origination/api/applications/{refA}/analysis")
an1 = must(st, an1, "analysis(A) after extraction-confirm")
check("confirming a FINANCIAL_STATEMENT extraction AUTO-drafts a spread (advisory, not review-only)",
      len(an1.get("periods") or []) > 0, f"periods={len(an1.get('periods') or [])}")
check("the auto-drafted spread is an UNCONFIRMED DRAFT (never auto-confirmed)",
      an1.get("spreadConfirmed") is False, str(an1.get("spreadConfirmed")))
an1_rev = cell(an1, "REVENUE")
check("the auto-drafted DRAFT REVENUE equals the statement's revenue (figure carried through)",
      an1_rev is not None and abs(an1_rev["value"] - 4_800_000_000) < 1.0, f"cell={an1_rev}")

st, draft = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction", {}, actor="analyst.user")
draft = must(st, draft, "from-extraction A")
check("from-extraction produces a spread that is a DRAFT (spreadConfirmed=false, never auto-confirmed)",
      draft["spreadConfirmed"] is False, str(draft.get("spreadConfirmed")))
check("the DRAFT period is labelled from the statement's own reporting period (FY2025)",
      (draft.get("periods") or [{}])[0].get("label") == "FY2025", str((draft.get("periods") or [{}])[0].get("label")))
TAX = {"revenue": "REVENUE", "cogs": "COGS", "operating_expenses": "OPERATING_EXPENSES",
       "depreciation": "DEPRECIATION", "interest_expense": "INTEREST_EXPENSE", "tax": "TAX",
       "total_assets": "TOTAL_ASSETS", "current_assets": "CURRENT_ASSETS", "cash": "CASH",
       "current_liabilities": "CURRENT_LIABILITIES", "short_term_debt": "SHORT_TERM_DEBT",
       "long_term_debt": "LONG_TERM_DEBT", "net_worth": "NET_WORTH", "cfo": "CFO"}
mis = {}
for k, tk in TAX.items():
    c = cell(draft, tk)
    ln, v = EXP_A[k]
    if c is None or abs(c["value"] - v) >= 1.0 or c.get("sourceCoordinates") != f"line {ln}" \
            or c.get("sourcePage") is not None or c.get("sourceDocument") != f"extraction#{extA['id']}":
        mis[tk] = None if c is None else (c.get("value"), c.get("sourcePage"), c.get("sourceCoordinates"),
                                          c.get("sourceDocument"))
check("every DRAFT input cell equals the statement, cites source_coordinates 'line N' with sourcePage null, "
      "and names its extraction", not mis, f"mismatched={mis}")
td_cell = cell(draft, "TOTAL_DEBT")
check("the DERIVED TOTAL_DEBT is computed by the engine from the stated split (400M + 1,300M), never seeded",
      td_cell is not None and td_cell["derived"] is True and abs(td_cell["value"] - 1_700_000_000) < 1.0
      and not td_cell.get("sourceCoordinates"), f"cell={td_cell}")

st, exlist = call("GET", f"/origination/api/doc-intel/documents/{extA['documentId']}/extractions")
exlist = must(st, exlist, "extractions(A)")
same_row = next((e for e in exlist if e["id"] == extA["id"]), None)
check("the source extraction row is unchanged after populating the grid (still CONFIRMED, same fields)",
      same_row is not None and same_row["status"] == "CONFIRMED" and same_row["fields"] == cext["fields"],
      str(same_row and same_row.get("status")))

st, conf = call("POST", f"/origination/api/applications/{refA}/spread/confirm", actor="credit.officer")
conf = must(st, conf, "confirm spread A")
check("the authoritative figure is set only on the separate human spread/confirm (spreadConfirmed=true)",
      conf["spreadConfirmed"] is True, str(conf.get("spreadConfirmed")))

st, redraft = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction", {}, actor="analyst.user")
redraft = must(st, redraft, "re-run from-extraction A")
check("re-running from-extraction resets the deal to DRAFT (advisory, never authoritative)",
      redraft["spreadConfirmed"] is False, str(redraft.get("spreadConfirmed")))

aud = audit_of(refA)
drafted = [e for e in aud if e.get("eventType") == "SPREAD_DRAFTED_FROM_EXTRACTION"]
check("populating the grid stamped a SPREAD_DRAFTED_FROM_EXTRACTION audit event", len(drafted) >= 1, str(len(drafted)))
check("...attributed to the deterministic engine (SYSTEM/'engine') — the mapping calls no model",
      all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in drafted),
      str([(e.get("actor"), e.get("actorType")) for e in drafted]))
check("...and it still names the governed capability + records modelCall=false",
      all((e.get("detail") or {}).get("capability") == "financial-spreading"
          and (e.get("detail") or {}).get("modelCall") is False for e in drafted),
      str([(e.get("detail") or {}) for e in drafted][:1]))
check("the event records it stayed advisory (spreadConfirmed=false in the detail)",
      any((e.get("detail") or {}).get("spreadConfirmed") is False for e in drafted), str(drafted[:1]))
ext_evs = [e for e in aud if e.get("eventType") == "DOC_EXTRACTED"]
check("the deal also carries the DOC_EXTRACTED event (extraction provenance)", len(ext_evs) >= 1, str(len(ext_evs)))
check("...stamped SYSTEM/engine with modelCall=false unless a configured model actually drafted it",
      all((e.get("detail") or {}).get("capability") == "document-intelligence"
          and (((e.get("detail") or {}).get("llmDrafted") is True and e.get("actorType") == "AI")
               or (e.get("actorType") == "SYSTEM" and e.get("actor") == "engine"
                   and (e.get("detail") or {}).get("modelCall") is False)) for e in ext_evs),
      str([(e.get("actor"), e.get("actorType"), (e.get("detail") or {}).get("modelCall")) for e in ext_evs]))

# ============================================================ A2. synthetic: labelled, inert
print("\n== A2. A text-less upload is SYNTHETIC: null confidences, no citation, and it can never seed the grid ==")
must(*call("POST", f"/origination/api/applications/{refA}/spread/confirm", actor="credit.officer"), "re-confirm spread A")
must(*call("POST", f"/risk/api/risk/{refA}/rate", actor="analyst.user"), "rate A")
must(*call("POST", f"/risk/api/risk/{refA}/rating/confirm", actor="cro"), "rating confirm A")
must(*call("POST", f"/risk/api/risk/{refA}/capital", actor="credit.ops"), "capital A")
must(*call("POST", f"/risk/api/risk/{refA}/pricing", actor="rm.user"), "pricing A")
before = snapshot(refA)
check("A2: the invariant has a subject — analysis + GET /risk/api/risk/{ref} 200, spread CONFIRMED, rating and "
      "pricing non-null", before["status"] == (200, 200) and before["spreadConfirmed"] is True
      and all(v is not None for v in before["figures"].values()), f"{before['status']} {before['figures']}")

st, sdoc = call("POST", f"/origination/api/applications/{refA}/documents",
                {"fileName": f"DocSpreadA_{TOKEN}_FY2025_financials.pdf", "declaredType": "FINANCIAL_STATEMENT"},
                actor="analyst.user")
sdoc = must(st, sdoc, "text-less upload")
st, syn = call("POST", f"/origination/api/doc-intel/documents/{sdoc['id']}/extract", actor="doc.intel")
syn = must(st, syn, "extract text-less")
check("A2: model doc-intel-synthetic, synthetic true, sourceStatus NO_SOURCE_TEXT",
      syn.get("model") == "doc-intel-synthetic" and syn.get("synthetic") is True
      and syn.get("sourceStatus") == "NO_SOURCE_TEXT",
      str({k: syn.get(k) for k in ("model", "synthetic", "sourceStatus")}))
check("A2: overallConfidence is NULL — absent, never a number", syn.get("overallConfidence", "missing") is None,
      repr(syn.get("overallConfidence", "missing")))
sf = syn.get("fields") or {}
check("A2: the per-type placeholder KEYS are kept (the reviewer sees what the document should hold)",
      {"reporting_period", "revenue", "ebitda", "total_debt", "auditor"}.issubset(set(sf)), sorted(sf))
check("A2: EVERY field is {value, confidence:null, sourcePage:null, sourceLine:null, synthetic:true}",
      sf and all(isinstance(c, dict) and "value" in c and c.get("synthetic") is True
                 and all(k in c and c[k] is None for k in ("confidence", "sourcePage", "sourceLine"))
                 for c in sf.values()),
      json.dumps(sf)[:300])
check("A2: no model was asked to draft from a file name (aiStatus never APPLIED for a text-less document)",
      syn.get("aiStatus") in ("DISABLED", "UNAVAILABLE"), f"{syn.get('aiStatus')} {syn.get('aiNote')}")
syn_ev = [e for e in audit_of(refA) if e.get("eventType") == "DOC_EXTRACTED"
          and (e.get("detail") or {}).get("documentId") == sdoc["id"]]
check("A2: DOC_EXTRACTED for it is SYSTEM/engine, synthetic=true, NO_SOURCE_TEXT, modelCall=false",
      len(syn_ev) >= 1 and all(e.get("actorType") == "SYSTEM" and (e.get("detail") or {}).get("synthetic") is True
                               and (e.get("detail") or {}).get("sourceStatus") == "NO_SOURCE_TEXT"
                               and (e.get("detail") or {}).get("modelCall") is False for e in syn_ev),
      str([(e.get("actorType"), e.get("detail")) for e in syn_ev][:1]))

st, r = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction",
             {"extractionId": syn["id"]}, actor="analyst.user")
check("A2: from-extraction of the SUGGESTED synthetic extraction is 409 SYNTHETIC_EXTRACTION",
      st == 409 and "SYNTHETIC_EXTRACTION" in msg_of(r), f"{st} {msg_of(r)}")
st, csyn = call("POST", f"/origination/api/doc-intel/extractions/{syn['id']}/confirm", {"note": "reviewed"},
                actor="analyst.user")
csyn = must(st, csyn, "confirm synthetic")
check("A2: a synthetic extraction CAN be confirmed (it records review) and stays synthetic on the response",
      csyn.get("status") == "CONFIRMED" and csyn.get("synthetic") is True and csyn.get("overallConfidence") is None,
      str({k: csyn.get(k) for k in ("status", "synthetic", "overallConfidence")}))
st, r = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction",
             {"extractionId": syn["id"]}, actor="analyst.user")
check("A2: ...and once CONFIRMED, from-extraction by id is still 409 SYNTHETIC_EXTRACTION",
      st == 409 and "SYNTHETIC_EXTRACTION" in msg_of(r), f"{st} {msg_of(r)}")
st, r = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction", {}, actor="analyst.user")
check("A2: ...and as the LATEST confirmed extraction (no id), 409 SYNTHETIC_EXTRACTION",
      st == 409 and "SYNTHETIC_EXTRACTION" in msg_of(r), f"{st} {msg_of(r)}")
st, hist = call("GET", f"/origination/api/doc-intel/documents/{sdoc['id']}/extractions")
hrow = next((e for e in (hist or []) if e["id"] == syn["id"]), {})
check("A2: a history RE-READ derives the same flags from the persisted row (synthetic, NO_SOURCE_TEXT, null conf)",
      hrow.get("synthetic") is True and hrow.get("sourceStatus") == "NO_SOURCE_TEXT"
      and hrow.get("overallConfidence", "missing") is None,
      str({k: hrow.get(k, "missing") for k in ("synthetic", "sourceStatus", "overallConfidence")}))
check("A2: routing skipped it (routedTarget NONE, routedRef skipped:SYNTHETIC)",
      hrow.get("routedTarget") == "NONE" and hrow.get("routedRef") == "skipped:SYNTHETIC",
      str((hrow.get("routedTarget"), hrow.get("routedRef"))))
aud2 = audit_of(refA)
skip_ev = [e for e in aud2 if e.get("eventType") == "DOC_ROUTING_SKIPPED"
           and (e.get("detail") or {}).get("extractionId") == syn["id"]]
check("A2: the skip is on the trail, SYSTEM/engine, reason SYNTHETIC",
      len(skip_ev) == 1 and skip_ev[0].get("actorType") == "SYSTEM"
      and (skip_ev[0].get("detail") or {}).get("reason") == "SYNTHETIC",
      str([(e.get("actorType"), e.get("detail")) for e in skip_ev]))
check("A2: ...and it names WHY: syntheticCause NO_SOURCE_TEXT, sourceStatus NO_SOURCE_TEXT, '(no source text)'",
      len(skip_ev) == 1 and (skip_ev[0].get("detail") or {}).get("syntheticCause") == "NO_SOURCE_TEXT"
      and (skip_ev[0].get("detail") or {}).get("sourceStatus") == "NO_SOURCE_TEXT"
      and "(no source text)" in (skip_ev[0].get("summary") or ""),
      str([(e.get("summary"), e.get("detail")) for e in skip_ev]))
conf_ev = [e for e in aud2 if e.get("eventType") == "DOC_EXTRACTION_CONFIRMED"
           and (e.get("detail") or {}).get("extractionId") == syn["id"]]
check("A2: the HUMAN confirm names it a synthetic placeholder, not a 'deterministic' extraction",
      len(conf_ev) == 1 and conf_ev[0].get("actorType") == "HUMAN"
      and "synthetic placeholder" in (conf_ev[0].get("summary") or ""),
      str([e.get("summary") for e in conf_ev]))
after = snapshot(refA)
check("A2 INVARIANT: every cell + ratio of the CONFIRMED spread byte-identical after the refusals",
      before["analysis"] == after["analysis"] and after["spreadConfirmed"] is True)
check("A2 INVARIANT: authoritative grade / PD / LGD / rate / RAROC byte-identical",
      before["figures"] == after["figures"], f"{before['figures']} -> {after['figures']}")
check("A2 INVARIANT: the whole risk view is byte-identical", before["risk"] == after["risk"])

print("\n-- A2b. text the parser recognises NOTHING in: synthetic, but sourceStatus TEXT --")
st, udoc = upload_text(refA, f"DocSpreadA_{TOKEN}_minutes.txt",
                       "Minutes of the board meeting\nThe board noted progress at the plant.\n", "FINANCIAL_STATEMENT")
udoc = must(st, udoc, "upload unparseable text")
st, unp = call("POST", f"/origination/api/doc-intel/documents/{udoc['id']}/extract", actor="doc.intel")
unp = must(st, unp, "extract unparseable text")
if unp.get("aiStatus") == "APPLIED":
    check("A2b: (a configured model read the text) the draft is model-drafted, not synthetic, sourceStatus TEXT",
          unp.get("synthetic") is False and unp.get("sourceStatus") == "TEXT", str(unp))
else:
    check("A2b: nothing recognised -> model doc-intel-synthetic, synthetic true, sourceStatus TEXT, null confidence",
          unp.get("model") == "doc-intel-synthetic" and unp.get("synthetic") is True
          and unp.get("sourceStatus") == "TEXT" and unp.get("overallConfidence") is None,
          str({k: unp.get(k) for k in ("model", "synthetic", "sourceStatus", "overallConfidence", "aiStatus")}))
    # The document HAS text; the parser read no field from it. The review and routing events used to
    # call every synthetic row "(no source text)" — false here. They now name the cause.
    st, cunp = call("POST", f"/origination/api/doc-intel/extractions/{unp['id']}/confirm", {"note": "reviewed"},
                    actor="analyst.user")
    must(st, cunp, "confirm the unparseable-text synthetic extraction")
    aud2b = audit_of(refA)
    conf2b = [e for e in aud2b if e.get("eventType") == "DOC_EXTRACTION_CONFIRMED"
              and (e.get("detail") or {}).get("extractionId") == unp["id"]]
    check("A2b: the HUMAN confirm says the document HAS text no field could be read from — never '(no source text)'",
          len(conf2b) == 1 and conf2b[0].get("actorType") == "HUMAN"
          and "the document has text, but no field could be read from it" in (conf2b[0].get("summary") or "")
          and "(no source text)" not in (conf2b[0].get("summary") or "")
          and (conf2b[0].get("detail") or {}).get("syntheticCause") == "UNREADABLE_SOURCE_TEXT",
          str([(e.get("summary"), e.get("detail")) for e in conf2b]))
    skip2b = [e for e in aud2b if e.get("eventType") == "DOC_ROUTING_SKIPPED"
              and (e.get("detail") or {}).get("extractionId") == unp["id"]]
    check("A2b: the routing skip names the cause UNREADABLE_SOURCE_TEXT (sourceStatus TEXT), not '(no source text)'",
          len(skip2b) == 1 and skip2b[0].get("actorType") == "SYSTEM"
          and (skip2b[0].get("detail") or {}).get("reason") == "SYNTHETIC"
          and (skip2b[0].get("detail") or {}).get("syntheticCause") == "UNREADABLE_SOURCE_TEXT"
          and (skip2b[0].get("detail") or {}).get("sourceStatus") == "TEXT"
          and "the parser could not read any field from it" in (skip2b[0].get("summary") or "")
          and "(no source text)" not in (skip2b[0].get("summary") or ""),
          str([(e.get("summary"), e.get("detail")) for e in skip2b]))
    after2b = snapshot(refA)
    check("A2b INVARIANT: the CONFIRMED spread and the authoritative figures are byte-identical after the confirm",
          after2b["analysis"] == after["analysis"] and after2b["figures"] == after["figures"]
          and after2b["spreadConfirmed"] is True, f"{after['figures']} -> {after2b['figures']}")

# ============================================================ C. guards
print("\n== C. Guards: cross-deal / unknown id / non-financial extraction ==")
st, cextB = call("POST", f"/origination/api/doc-intel/extractions/{extB['id']}/confirm", {}, actor="analyst.user")
must(st, cextB, "confirm extraction B")
st, r = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction",
             {"extractionId": extB["id"]}, actor="analyst.user")
check("an extraction from another deal is rejected -> 400", st == 400, f"{st} {r}")
check("...400 says it does not belong to this application", "does not belong" in msg_of(r).lower(), msg_of(r))

st, r = call("POST", f"/origination/api/applications/{refA}/spread/from-extraction",
             {"extractionId": 999999999}, actor="analyst.user")
check("an unknown extraction id -> 404", st == 404, f"{st} {r}")

cpC, refC = make_deal("C", 500_000_000)
st, kdoc = upload_text(refC, f"DocSpreadC_{TOKEN}_incorporation.txt",
                       "Certificate of Incorporation\n"
                       f"Name of the company: DocSpread C {TOKEN} Ltd\n"
                       "Corporate Identity Number: U74999MH2015PLC123456\n"
                       "Date of incorporation: 2015-06-01\n", "KYC_ID")
kdoc = must(st, kdoc, "upload KYC text")
extC = newest_suggested(kdoc["id"])
check("C: the KYC text is READ (not synthetic) and its CIN cites its line",
      extC.get("synthetic") is False and (extC.get("fields") or {}).get("cin", {}).get("value") == "U74999MH2015PLC123456"
      and (extC.get("fields") or {}).get("cin", {}).get("sourceLine") == 3,
      str({k: extC.get(k) for k in ("model", "synthetic")}) + " " + str((extC.get("fields") or {}).get("cin")))
st, cextC = call("POST", f"/origination/api/doc-intel/extractions/{extC['id']}/confirm", {}, actor="analyst.user")
must(st, cextC, "confirm extraction C (kyc)")
st, r = call("POST", f"/origination/api/applications/{refC}/spread/from-extraction", {}, actor="analyst.user")
check("a non-financial (KYC) extraction has no mappable figure fields -> 400 (nothing invented)",
      st == 400 and "figure fields" in msg_of(r).lower(), f"{st} {msg_of(r)}")
st, anC = call("GET", f"/origination/api/applications/{refC}/analysis")
anC = must(st, anC, "analysis(C)")
check("KYC deal grid stays empty after the rejected populate (the failed populate created nothing)",
      anC.get("periods") == [], str(len(anC.get("periods") or [])))

print(f"\n== Doc-capture honesty + AI->grid e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
