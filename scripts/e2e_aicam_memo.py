#!/usr/bin/env python3
"""
AI CAM writes the credit memo's narrative around CPS's figures of record — e2e (module step 4).

AI CAM (modules/ai-cam, gateway :8092) drafts the memo NARRATIVE; CPS's figures of record go in as a
structured input (cps_input), figure sections are SKIPPED at the module and rendered by CPS itself, and
each imported narrative section is an advisory draft a named person other than the requester (and other
than its last editor) approves. Only approved, still-fresh narrative reaches a credit proposal.

  A. STATUS names the primary path (AICAM, or BUILT_IN_FALLBACK when the module is down).
  B. FIGURES PACKAGE (both branches): read-only and repeatable; every figure resolves byte-for-byte at its
     own endpoint + JSON pointer; displays follow the exact-decimal rule from an INDEPENDENT unit table (a
     template ratio CPS does not define, fin-mfg's ASSET_TURNOVER, is unit NUMBER — a plain number, no 'x');
     fifteen figure sections (Theme A5 added limits existing / proposed / aggregate and projections vs actuals; D2 added
     account conduct; U1 lane b added the assessment of record, the prior deal's conditions and projection validation),
     each row equal to its package figure; the text lists the value first.
  C. FIGURE-CHECK VECTORS (both branches): the deterministic number check, through the read-only API.
  OFFLINE (module down): a memo request is 502 naming the built-in drafter; nothing is persisted; the
     fallback drafts are SYSTEM/modelCall=false and labelled; the drafter cannot approve; the woven label
     says "built-in fallback: AI CAM was unreachable"; figures byte-identical.
  ONLINE (module up): N1 request/poll; N2 the module's acknowledgement + skips; N3 the memo view (figure
     sections equal the package, no table survives import, model use from the module's own record);
     N4 the stray-figure flag the offline composer produces; N5 gates (requester 403, editor cannot
     approve 403, reject needs a note, legacy endpoint 409); N6 only approved narrative reaches a
     proposal; N7 fallback for a rejected slot (SYSTEM, labelled); N8 audit truth; N9 byte-identical
     figures of record; N10 freshness (a changed figure withholds the narrative); N11 cancel guard.

NOTE: the modules run during the standard regression, so the OFFLINE branch executes only when the
integration gate runs this suite with AI CAM down. Against the gateway on :8080; binds no ports.
"""
import hashlib
import json
import os
import random
import re
import string
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-8:]


def mark():
    # letters only, so a mark never adds a figure to a narrative
    return "e2emark" + "".join(random.choice(string.ascii_lowercase) for _ in range(10))


def _send(req, timeout=120):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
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


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:400]}")


def must(st, body, what):
    if st not in (200, 201, 202):
        print(f"  HARD ERROR {what}: {st} {str(body)[:400]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return body


def msg(b):
    return (b or {}).get("message", "") if isinstance(b, dict) else str(b)


def dumps(x):
    return json.dumps(x, sort_keys=True)


def pointer(doc, ptr):
    cur = doc
    for part in [p for p in ptr.split("/") if p != ""]:
        part = part.replace("~1", "/").replace("~0", "~")
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


EXPECTED = {
    "REVENUE": 6_840_000_000, "COGS": 4_380_000_000, "OPERATING_EXPENSES": 1_120_000_000,
    "DEPRECIATION": 290_000_000, "INTEREST_EXPENSE": 210_000_000, "TAX": 230_000_000,
    "TOTAL_ASSETS": 7_950_000_000, "CURRENT_ASSETS": 3_260_000_000, "CASH": 540_000_000,
    "CURRENT_LIABILITIES": 1_980_000_000, "SHORT_TERM_DEBT": 760_000_000, "LONG_TERM_DEBT": 1_420_000_000,
    "NET_WORTH": 3_610_000_000, "CFO": 960_000_000,
}
# Independent unit table (not read from the package): canonical amount lines are currency amounts.
AMOUNT_KEYS = {"REVENUE", "EBITDA", "TOTAL_DEBT", "INTEREST_EXPENSE", "PAT", "NET_WORTH", "CFO", "CASH", "EBIT",
               "PBT", "GROSS_PROFIT", "TOTAL_ASSETS", "CURRENT_ASSETS", "CURRENT_LIABILITIES", "LONG_TERM_DEBT",
               "SHORT_TERM_DEBT", "WORKING_CAPITAL", "DEBT_SERVICE", "DEPRECIATION", "TAX", "COGS",
               "OPERATING_EXPENSES"}
# Independent unit table for the STANDARD ratio set (helix-common StandardRatios.KEYS): a fraction reads
# "0.2 (20%)", a multiple "2.04x". Any other ratio code — an authored FINANCIAL_TEMPLATE ratio such as
# fin-mfg's ASSET_TURNOVER — declares no unit and reads as its plain number (never an inferred 'x').
FRACTION_RATIOS = {"EBITDA_MARGIN", "NET_MARGIN", "RETURN_ON_EQUITY", "CFO_TO_DEBT", "CASH_CONVERSION", "FCF_TO_DEBT"}
MULTIPLE_RATIOS = {"GROSS_LEVERAGE", "NET_LEVERAGE", "INTEREST_COVERAGE", "DSCR", "CURRENT_RATIO", "GEARING",
                   "CFO_DSCR"}


def plain(v):
    d = Decimal(repr(v)).normalize()
    return format(d, "f")


def expected_display(key, v, ccy):
    if key.startswith("fin."):
        k = key[4:]
        if k in AMOUNT_KEYS:
            return f"{ccy} " + format(Decimal(repr(v)).normalize(), ",f")
        if k.endswith("_DAYS"):
            return plain(v) + " days"
        return plain(v)
    if key.startswith("ratio."):
        k = key[6:]
        if k in FRACTION_RATIOS:
            return plain(v) + " (" + format((Decimal(repr(v)) * 100).normalize(), "f") + "%)"
        if k in MULTIPLE_RATIOS:
            return plain(v) + "x"
        return plain(v)
    return None


def new_deal():
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"AICAM Memo Forgings {TOKEN} Pvt Ltd", "legalForm": "PRIVATE_LTD",
        "registrationNo": f"U29300MH2011PTCA{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN", "listedEntity": False,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 1_500_000_000, "currency": "INR", "tenorMonths": 84, "purpose": "e2e aicam memo",
        "collateralType": "PROPERTY", "collateralValue": 2_250_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]
    lines = {k: {"value": float(v), "sourceDocument": "manual", "sourcePage": "1", "coordinates": "manual",
                 "confidence": None} for k, v in EXPECTED.items()}
    must(*call("POST", f"/origination/api/applications/{ref}/spread",
               {"periods": [{"label": "FY2025", "gaap": "IND_AS", "currency": "INR", "lines": lines}]},
               actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    for metric, op, thr in (("DSCR", ">=", 1.3), ("NET_LEVERAGE", "<=", 3.0)):
        must(*call("POST", f"/decision/api/decisions/{ref}/covenants", {
            "covenantType": "FINANCIAL_MAINTENANCE", "metric": metric, "operator": op, "threshold": thr,
            "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
            "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user"), f"covenant {metric}")
    must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), "route")
    return ref


SNAP_PATHS = ["/risk/api/risk/{ref}", "/risk/api/risk/{ref}/rating", "/origination/api/applications/{ref}/envelope",
              "/origination/api/applications/{ref}/analysis", "/decision/api/decisions/{ref}",
              "/decision/api/decisions/{ref}/covenants"]


def snapshot(ref):
    out = {}
    for p in SNAP_PATHS:
        st, b = call("GET", p.format(ref=ref))
        out[p] = (st, dumps(b))
    return out


def audit(ref):
    st, rows = call("GET", f"/decision/api/audit?subjectId={ref}")
    return rows if st == 200 and isinstance(rows, list) else []


def audit_subject(typ, sid):
    st, rows = call("GET", f"/decision/api/audit/subject?type={typ}&id={sid}")
    return rows if st == 200 and isinstance(rows, list) else []


def detail(ev):
    d = ev.get("detail")
    if isinstance(d, str):
        try:
            return json.loads(d)
        except Exception:
            return {}
    return d or {}


print("== AI CAM memo narrative around CPS figures of record")
ref = new_deal()
BEFORE = snapshot(ref)

# ------------------------------------------------------------------ A. status
print("-- A. status")
st, status = call("GET", "/decision/api/aicam/status")
status = must(st, status, "status")
UP = bool(status.get("available"))
if UP:
    check("status: AI CAM is reachable and is the primary path", status.get("primaryPath") == "AICAM", status)
else:
    check("status: module down -> the built-in drafter is the primary path and the message says fallback",
          status.get("primaryPath") == "BUILT_IN_FALLBACK" and "fallback" in status.get("message", "").lower(), status)

# ------------------------------------------------------------------ B. figures package
print("-- B. figures package (read-only, verbatim, sourced)")
audit_before = len(audit(ref))
st1, pk1 = call("GET", f"/decision/api/aicam/applications/{ref}/figures-package")
st2, pk2 = call("GET", f"/decision/api/aicam/applications/{ref}/figures-package")
pk = must(st1, pk1, "figures package")
check("two reads of the package are byte-identical", st2 == 200 and dumps(pk1) == dumps(pk2))
check("reading the package writes no audit row", len(audit(ref)) == audit_before)
check("textSha256 is the sha256 of the text; packageSha256 is 64 hex",
      pk["textSha256"] == hashlib.sha256(pk["text"].encode("utf-8")).hexdigest()
      and re.fullmatch(r"[0-9a-f]{64}", pk["packageSha256"] or "") is not None, pk.get("textSha256"))
live = {}
bad = []
ccy = pk["pkg"]["currency"]
for f in pk["pkg"]["figures"]:
    ep = f["endpoint"]
    if ep not in live:
        live[ep] = call("GET", ep)[1]
    try:
        lv = pointer(live[ep], f["pointer"])
    except Exception as e:
        bad.append((f["key"], "pointer", str(e)))
        continue
    if json.dumps(lv) != json.dumps(f["value"]):
        bad.append((f["key"], lv, f["value"]))
check("every figure equals the live value at its endpoint + pointer, byte-for-byte", not bad, bad[:5])
bad = []
for f in pk["pkg"]["figures"]:
    want = expected_display(f["key"], f["value"], ccy)
    if want is not None and want != f["display"]:
        bad.append((f["key"], f["display"], want))
check("every financial/ratio display follows the exact-decimal rule (independent unit table)", not bad, bad[:5])
# A ratio CPS does not define (the deal's sector MANUFACTURING resolves FINANCIAL_TEMPLATE fin-mfg, whose
# extraRatio ASSET_TURNOVER = REVENUE / TOTAL_ASSETS) declares no unit, so the memo drafter is handed a plain
# number — the old default quoted every unknown ratio code as a MULTIPLE ("0.86x"). Old code: unit MULTIPLE.
FIG = {f["key"]: f for f in pk["pkg"]["figures"]}
at = FIG.get("ratio.ASSET_TURNOVER") or {}
at_want = Decimal(EXPECTED["REVENUE"]) / Decimal(EXPECTED["TOTAL_ASSETS"])
check("a template ratio (fin-mfg ASSET_TURNOVER) is in the package with unit NUMBER and a bare display, no 'x'",
      at.get("unit") == "NUMBER" and isinstance(at.get("value"), (int, float))
      and abs(Decimal(repr(at["value"])) - at_want) < Decimal("0.001")
      and at.get("display") == plain(at["value"]) and not str(at.get("display")).endswith("x"),
      {k: at.get(k) for k in ("unit", "value", "display")} if at else sorted(FIG))
std_units = {k[6:]: f.get("unit") for k, f in FIG.items()
             if k.startswith("ratio.") and k[6:] in FRACTION_RATIOS | MULTIPLE_RATIOS}
check("the standard ratios keep their declared units (FRACTION / MULTIPLE), byte-identical to before",
      std_units and all(u == ("FRACTION" if k in FRACTION_RATIOS else "MULTIPLE") for k, u in std_units.items())
      and {"NET_LEVERAGE", "EBITDA_MARGIN"} <= set(std_units), std_units)
bad = []
for tname in ("facilities", "collateral", "covenants"):
    for row in pk["pkg"]["tables"][tname]:
        ep = row["endpoint"]
        if ep not in live:
            live[ep] = call("GET", ep)[1]
        src = pointer(live[ep], row["pointer"])
        for k, v in row["cells"].items():
            if json.dumps(src.get(k)) != json.dumps(v):
                bad.append((tname, k, src.get(k), v))
check("every table cell equals the live cell", not bad, bad[:5])
secs = pk["figureSections"]
byfig = {f["key"]: f for f in pk["pkg"]["figures"]}
bad = []
for s in secs:
    for r in s["rows"] or []:
        if dumps(r["value"]) != dumps(byfig[r["figureKey"]]["value"]) or r["display"] not in s["markdown"]:
            bad.append((s["key"], r["figureKey"]))
FIGURE_SECTION_KEYS = {"cps.key_facts", "cps.facilities", "cps.pricing", "cps.financials", "cps.rating",
                       "cps.capital", "cps.collateral", "cps.covenants", "cps.routing", "cps.limits",
                       "cps.projections_vs_actuals", "cps.account_conduct",
                       # U1 lane b: the renewal pack's three CPS-only sections, always present
                       "cps.assessment", "cps.prior_conditions", "cps.projection_validation"}
check("exactly the fifteen figure sections (Theme A5: cps.limits, cps.projections_vs_actuals; D2: cps.account_conduct; "
      "U1 lane b: cps.assessment, cps.prior_conditions, cps.projection_validation); every row equals its package figure "
      "and is printed in the section",
      len(secs) == 15 and {s["key"] for s in secs} == FIGURE_SECTION_KEYS and not bad,
      (len(secs), sorted({s["key"] for s in secs} ^ FIGURE_SECTION_KEYS), bad[:5]))
fig_lines = [ln for ln in pk["text"].splitlines() if re.search(r"\d", ln)][:12]
for want in ("Revenue INR 6,840,000,000.", "EBITDA INR 1,340,000,000.", "Total debt INR 2,180,000,000.",
             "Interest expense INR 210,000,000."):
    check(f"the text lists '{want}' value-first within the first 12 figure lines", want in fig_lines, fig_lines)

# ------------------------------------------------------------------ C. figure-check vectors
print("-- C. figure-check vectors (deterministic number check)")
audit_before = len(audit(ref))
VECTORS = [
    ("Revenue was INR 6,840,000,000 in FY2025.", [], None),
    ("Revenue was INR 684 crore.", [], None),
    ("Revenue was INR 6.84 bn.", [], None),
    ("EBITDA margin of 19.6% is healthy.", [], None),
    ("EBITDA margin of 21.4% is healthy.", ["21.4"], None),
    ("Interest cover of 6.38x is ample.", ["6.38"], None),
    ("PD of 0.05% is low.", [], None),
    ("1. Leverage peaks at 9.87x in 2027.", ["9.87"], ["2027"]),
    ("Sales of INR 2,050 were booked.", ["2,050"], None),
    # The SIGN is part of the figure: the package's margin is +19.6%, so a narrative printing it negative is
    # flagged (the tokeniser used to drop the '-' on both sides and match it), while a hyphen is not a sign.
    ("EBITDA margin of -19.6% is reported.", ["-19.6"], None),
    ("EBITDA margin (FY24-19.6%) is reported.", [], None),
]
for text, flagged, years in VECTORS:
    st, r = call("POST", "/decision/api/aicam/figure-check", {"applicationReference": ref, "text": text})
    got = [f["token"] for f in (r or {}).get("flagged", [])] if st == 200 else None
    ok = st == 200 and got == flagged and (years is None or r.get("years") == years)
    check(f"figure check: {text!r} -> flagged {flagged}", ok, f"{st} {got} {r and r.get('years')}")
st, r = call("POST", "/decision/api/aicam/figure-check", {"applicationReference": ref, "text": "As at 31 March 2025 the group"})
check("a date is reported as a date, not flagged", st == 200 and not r["flagged"] and r["dates"], r)
st, r = call("POST", "/decision/api/aicam/figure-check", {"applicationReference": ref, "text": "the borrower is rated CCC"})
grade = byfig.get("rating.finalGrade", {}).get("value")
check("a rating-scale token other than the grade of record is flagged",
      st == 200 and (grade == "CCC" or "CCC" in [f["token"] for f in r["flagged"]]), r)
check("the figure check writes no audit row", len(audit(ref)) == audit_before)

if not UP:
    # ------------------------------------------------------------------ OFFLINE
    print("-- O. module down: the built-in drafter is the labelled fallback")
    st, r = call("POST", f"/decision/api/aicam/applications/{ref}/memos", {}, actor="analyst.user")
    check("a memo request is 502 and names the built-in drafter fallback",
          st == 502 and "fallback" in msg(r).lower() and "built-in drafter" in msg(r).lower(), f"{st} {r}")
    st, ms = call("GET", f"/decision/api/aicam/applications/{ref}/memos")
    check("...and persists no memo", st == 200 and ms == [], ms)
    check("...and writes no AICAM_MEMO_REQUESTED row",
          not [e for e in audit(ref) if e.get("eventType") == "AICAM_MEMO_REQUESTED"])
    st, r = call("POST", f"/decision/api/aicam/applications/{ref}/fallback-drafts", {}, actor=None)
    check("fallback drafts need a named X-Actor (400)", st == 400, f"{st} {r}")
    st, rows = call("POST", f"/decision/api/aicam/applications/{ref}/fallback-drafts", {}, actor="analyst.user")
    rows = must(st, rows, "fallback drafts")
    check("five fallback drafts, source BUILT_IN_FALLBACK, no model, DRAFT",
          len(rows) == 5 and all(x["source"] == "BUILT_IN_FALLBACK" and x["llmDrafted"] is False
                                 and x["status"] == "DRAFT" for x in rows), rows)
    evs = [e for e in audit(ref) if e.get("eventType") == "COMMENTARY_DRAFTED" and detail(e).get("fallback")]
    check("each fallback COMMENTARY_DRAFTED is SYSTEM/engine, modelCall false, fallbackFor ai-cam",
          len(evs) >= 5 and all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine"
                                and detail(e).get("modelCall") is False and detail(e).get("fallbackFor") == "ai-cam"
                                for e in evs), evs[:2])
    fid = rows[0]["id"]
    st, r = call("POST", f"/decision/api/aicam/narratives/{fid}/review", {"approve": True}, actor=None)
    check("a header-less review of a fallback draft is 400", st == 400, f"{st} {r}")
    st, r = call("POST", f"/decision/api/commentary/{fid}/review", {"approve": True})
    check("the legacy defaulted-actor review refuses a fallback draft (409)", st == 409, f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{fid}/review", {"approve": True}, actor="analyst.user")
    check("the drafter cannot approve the fallback draft (403)", st == 403, f"{st} {r}")
    # Approving AI-drafted narrative is a PERSON's act: the principal KIND decides, not a non-blank X-Actor.
    st, r = call("POST", f"/decision/api/aicam/narratives/{fid}/review", {"approve": True}, actor="system.cam-bot")
    check("a system principal cannot approve AI narrative (403 forbiddenAutonomy naming its kind)",
          st == 403 and "SYSTEM" in str(r).upper(), f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{fid}/edit", {"narrative": "machine edit"},
                 actor="system.cam-bot")
    check("...nor edit it (403)", st == 403, f"{st} {r}")
    st, r = call("POST", f"/decision/api/commentary/{fid}/review", {"approve": True}, actor="system.cam-bot")
    check("the commentary review refuses a system principal too (403, before the row is read)", st == 403, f"{st} {r}")
    st, r = call("POST", f"/decision/api/commentary/{fid}/review", {"approve": True}, actor=None)
    check("...and a commentary review with no X-Actor is 400 (no default 'credit.officer')", st == 400, f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{fid}/review", {"approve": True}, actor="credit.officer")
    check("a different named person confirms it", st == 200 and r.get("status") == "CONFIRMED", f"{st} {r}")
    st, prop = call("POST", f"/decision/api/decisions/{ref}/credit-proposal/generate", {}, actor="credit.ops")
    prop = must(st, prop, "proposal")
    check("the proposal labels the woven fallback row",
          "deterministically composed (built-in fallback: AI CAM was unreachable), confirmed by credit.officer"
          in prop["markdown"], prop["markdown"][-1500:])
    check("...and carries no AI CAM block", "AI CAM narrative — human-approved" not in prop["markdown"])
    check("...and the proposal is not model-drafted", prop.get("llmDrafted") is False, prop.get("llmDrafted"))
    after = snapshot(ref)
    for p in SNAP_PATHS:
        check(f"byte-identical after the fallback run: {p}", BEFORE[p] == after[p])
else:
    # ------------------------------------------------------------------ ONLINE
    print("-- N1. request and poll")
    st, r = call("POST", f"/decision/api/aicam/applications/{ref}/memos", {}, actor=None)
    check("a memo request needs a named X-Actor (400)", st == 400, f"{st} {r}")
    st, proposal0 = call("POST", f"/decision/api/decisions/{ref}/credit-proposal/generate", {}, actor="credit.ops")
    proposal0 = must(st, proposal0, "proposal before")
    check("before any approval the proposal has no AI CAM block",
          "AI CAM narrative — human-approved" not in proposal0["markdown"])
    st, m0 = call("POST", f"/decision/api/aicam/applications/{ref}/memos", {}, actor="analyst.user")
    m0 = must(st, m0, "request memo (default)")
    # Theme A4: proceed_with_gaps is FALSE by default (governed AICAM_MEMO_POLICY), so a case missing the
    # format's required documents is NEEDS_INFORMATION with one prompt per document, nothing drafted. Old code:
    # CPS always sent proceed_with_gaps true and the module drafted around the gaps silently.
    check("by default a case missing required documents is NEEDS_INFORMATION (prompts, nothing drafted)",
          m0["status"] == "NEEDS_INFORMATION" and (m0.get("missingInformation") or {}).get("documents")
          and not m0.get("moduleRunId"), {k: m0.get(k) for k in ("status", "missingInformation", "moduleRunId")})
    st, memo = call("POST", f"/decision/api/aicam/applications/{ref}/memos",
                    {"proceedWithGaps": True, "gapsReason": "e2e: draft with the gaps disclosed"}, actor="analyst.user")
    memo = must(st, memo, "request memo (proceed with gaps)")
    check("the memo is DRAFTING around the same package", memo["status"] == "DRAFTING"
          and memo["packageSha256"] == pk["packageSha256"] and memo.get("moduleRunId"), memo)
    st, r = call("POST", f"/decision/api/aicam/applications/{ref}/memos", {}, actor="analyst.user")
    check("a second request while drafting is 409", st == 409, f"{st} {r}")
    mid = memo["id"]
    deadline = time.time() + 600
    while time.time() < deadline:
        st, memo = call("GET", f"/decision/api/aicam/applications/{ref}/memos/{mid}")
        if st == 200 and memo["status"] != "DRAFTING":
            break
        time.sleep(2)
    check("the memo reaches READY", memo.get("status") == "READY", memo.get("status"))
    if memo.get("status") != "READY":
        print(f"\n{PASS} passed, {FAIL} failed")
        sys.exit(1)

    print("-- N2. the module's acknowledgement")
    st, run = call("GET", f"/aicam/api/runs/{memo['moduleRunId']}", actor="analyst.user")
    run = must(st, run, "module run")
    ack = run.get("cps_input") or {}
    SKIPPED = {"p1_glcms_facts", "p1_group_credit_appetite", "p1_relationship_economics",
               "p1_financials_at_a_glance", "p2_risk_rating", "p2_cashflow_projections",
               "p2_banking_relationships", "p1_recommendation", "p1_signoff", "p2_policy_exceptions",
               "p3_attachments", "p2_account_conduct",
               # U1 lane b: rendered by CPS (cps.assessment, cps.prior_conditions)
               "p2_assessed_limits", "p2_prior_conditions"}
    check("the module echoes CPS's package and text hashes",
          ack.get("package_sha256") == memo["packageSha256"] and ack.get("text_sha256") == memo["packageTextSha256"], ack)
    check("the module skipped exactly CPS's list", set(ack.get("skipped") or []) == SKIPPED, ack.get("skipped"))
    rs = {s["section_code"]: s for s in run["sections"]}
    check("every listed section is 'skipped' at the module",
          all(rs.get(c, {}).get("status") == "skipped" for c in SKIPPED), {c: rs.get(c, {}).get("status") for c in SKIPPED})
    check("figure sections carry CPS's reason", all((rs[c].get("skip_reason") or "").startswith("rendered by CPS")
                                                    for c in ("p1_glcms_facts", "p1_group_credit_appetite",
                                                              "p1_relationship_economics", "p1_financials_at_a_glance",
                                                              "p2_risk_rating", "p2_cashflow_projections",
                                                              "p2_account_conduct", "p2_assessed_limits",
                                                              "p2_prior_conditions")))
    drafted = [s for s in run["sections"] if s.get("kind") == "initial" and s.get("status") == "complete"]
    check("every drafted section carries the module's own model record",
          drafted and all("drafted_offline" in (s.get("cps") or {}) for s in drafted), [s["section_code"] for s in drafted][:5])
    st, evs = call("GET", f"/aicam/api/audit/events?case_id={memo['moduleCaseId']}", actor="analyst.user")
    started = [e for e in (evs or {}).get("events", []) if e.get("action") == "run.started"]
    check("AI CAM's run.started names the requester and CPS's package",
          started and started[0].get("actor") == "analyst.user"
          and (started[0].get("detail") or {}).get("cps_input", {}).get("package_sha256") == memo["packageSha256"],
          started[:1])

    print("-- N3. the memo view")
    chips = [s["sourceChip"] for s in memo["sections"]]
    check("28 template sections plus 8 CPS-only (Theme A5: the proposed facilities moved beside cps.limits; U1 lane b: "
          "the assessment, the prior deal's conditions and projection validation)",
          len(memo["sections"]) == 36, len(memo["sections"]))
    check("7 CPS_FIGURES + 8 CPS-only, 14 narrative, 7 not imported (A5: projections rendered; D2: conduct rendered; "
          "U1 lane b: assessed limits and prior conditions skipped at the module, their content the CPS-only sections)",
          chips.count("CPS_FIGURES") == 15 and chips.count("AICAM_NARRATIVE") == 14 and chips.count("NOT_IMPORTED") == 7,
          (chips.count("CPS_FIGURES"), chips.count("AICAM_NARRATIVE"), chips.count("NOT_IMPORTED")))
    shown = [s["figureSection"]["key"] for s in memo["sections"] if s.get("figureSection")]
    check("no figure section is listed twice in the memo view (U1 lane b: the assessment and the prior deal's "
          "conditions appear once, as CPS-only sections)", len(shown) == len(set(shown))
          and shown.count("cps.assessment") == 1 and shown.count("cps.prior_conditions") == 1, shown)
    pk_secs = {s["key"]: s for s in pk["figureSections"]}
    bad = [s["sectionCode"] for s in memo["sections"] if s["sourceChip"] == "CPS_FIGURES"
           and (not s.get("figureSection") or s["figureSection"]["markdown"] != pk_secs[s["figureSection"]["key"]]["markdown"])]
    check("every figure section in the memo equals the package's, byte-for-byte", not bad, bad)
    st, rows = call("GET", f"/decision/api/commentary/applications/{ref}")
    nar = {r["section"]: r for r in rows if r.get("source") == "AICAM" and r.get("memoId") == mid}
    check("imported narrative == importedCount", len(nar) == memo["importedCount"], (len(nar), memo["importedCount"], memo.get("warnings")))
    check("no imported narrative carries a markdown table line",
          all(not re.search(r"(?m)^\s*\|.*\|\s*$", r["narrative"]) for r in nar.values()))
    check("each import records its raw-content sha and tables withheld",
          all(re.fullmatch(r"[0-9a-f]{64}", r.get("moduleContentSha256") or "") and r.get("tablesWithheld") is not None
              for r in nar.values()))
    check("each import's llmDrafted is the module's own record",
          all(r["llmDrafted"] == (not (rs.get(c, {}).get("cps") or {}).get("drafted_offline", False)) for c, r in nar.items()))
    check("memo.modelCalled == any imported llmDrafted", memo["modelCalled"] == any(r["llmDrafted"] for r in nar.values()))
    check("each imported head came from AI CAM's generator, not an edit inside AI CAM",
          all((r.get("sources") or {}).get("moduleHeadSource") in (None, "generated", "regeneration") for r in nar.values()))

    print("-- N4. stray figures the offline composer adds")
    if not memo["modelCalled"]:
        fin = pk["pkg"]["figures"]
        val = {f["key"]: f["value"] for f in fin}
        stray = f"{val['fin.EBITDA'] / val['fin.INTEREST_EXPENSE']:.2f}"
        flagged_any = [r for r in nar.values() if stray in [f["token"] for f in (r.get("figureCheck") or {}).get("flagged", [])]]
        check(f"the composer's EBITDA/interest ({stray}x) is flagged as not in the package", flagged_any,
              {c: (r.get("figureCheck") or {}).get("flagged") for c, r in list(nar.items())[:3]})
        lev = f"{val['fin.TOTAL_DEBT'] / val['fin.EBITDA']:.2f}"
        check(f"the composer's debt/EBITDA ({lev}) is NOT flagged (it rounds a package figure)",
              all(lev not in [f["token"] for f in (r.get("figureCheck") or {}).get("flagged", [])] for r in nar.values()))
    else:
        check("model-drafted: every flagged token is absent from the package text",
              all(f["token"].replace(",", "") not in pk["text"].replace(",", "")
                  for r in nar.values() for f in (r.get("figureCheck") or {}).get("flagged", [])))

    print("-- N5. gates")
    K, B, G, M = (nar.get("p2_key_risks_mitigants"), nar.get("p2_business_assessment"),
                  nar.get("p2_group_strategy"), nar.get("p2_ownership_management"))
    if not (K and B and G and M):
        check("the four gate sections were imported", False, list(nar))
        print(f"\n{PASS} passed, {FAIL} failed")
        sys.exit(1)
    markA, markB = mark(), mark()
    # Theme A4: a section that failed a check imports HELD; the gate walk below starts from released drafts.
    for X in (K, B, G, M):
        if X["status"] == "HELD":
            st, r = call("POST", f"/decision/api/aicam/narratives/{X['id']}/review", {"approve": True},
                         actor="credit.officer")
            check(f"a HELD section ({X['section']}) cannot be approved before release (409)", st == 409, f"{st} {r}")
            X.update(must(*call("POST", f"/decision/api/aicam/narratives/{X['id']}/release",
                                {"reason": "e2e: checked by hand"}, actor="cro"), f"release {X['section']}"))
    st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/review", {"approve": True}, actor="analyst.user")
    check("the requester cannot approve (403)", st == 403, f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit", {"narrative": "x", "reason": "x"},
                 actor="analyst.user")
    check("the requester cannot edit (403)", st == 403, f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit", {"narrative": "x"}, actor="cro")
    check("an edit needs a reason (400; Theme A3 — the edit is a version, never an overwrite)", st == 400, f"{st} {r}")
    # Reviewing / editing AI-drafted narrative is a PERSON's act: the principal KIND decides, not a non-blank X-Actor.
    st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/review", {"approve": True}, actor="system.cam-bot")
    check("a system principal cannot approve AI CAM narrative (403 forbiddenAutonomy naming its kind)",
          st == 403 and "SYSTEM" in str(r).upper(), f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit", {"narrative": "machine"},
                 actor="system.cam-bot")
    check("...nor edit it (403)", st == 403, f"{st} {r}")
    st, r = call("POST", f"/decision/api/commentary/{K['id']}/review", {"approve": True}, actor="system.cam-bot")
    check("the commentary review refuses a system principal too (403)", st == 403, f"{st} {r}")
    st, r = call("POST", f"/decision/api/commentary/{K['id']}/review", {"approve": True}, actor=None)
    check("...and a commentary review with no X-Actor is 400 (no default 'credit.officer')", st == 400, f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{G['id']}/review", {"approve": False}, actor="credit.officer")
    check("a rejection without a note is 400", st == 400, f"{st} {r}")
    st, r = call("POST", f"/decision/api/commentary/{K['id']}/review", {"approve": True})
    check("the legacy commentary review refuses an AI CAM row (409)", st == 409, f"{st} {r}")
    before_flags = K.get("flaggedCount") or 0
    st, Ke = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit",
                  {"narrative": K["narrative"] + " Leverage peaks at 9.87x. " + markA,
                   "reason": "add the leverage peak"}, actor="cro")
    check("an edit re-runs the figure check (9.87 flagged)", st == 200 and "9.87" in
          [f["token"] for f in Ke["figureCheck"]["flagged"]] and Ke["flaggedCount"] > before_flags, f"{st} {Ke}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/review", {"approve": True}, actor="cro")
    check("the last editor cannot approve their own text (403)", st == 403, f"{st} {r}")
    st, Ka = call("POST", f"/decision/api/aicam/narratives/{K['id']}/review", {"approve": True}, actor="credit.officer")
    check("a third person approves K", st == 200 and Ka["status"] == "CONFIRMED" and Ka["reviewedBy"] == "credit.officer", f"{st} {Ka}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{B['id']}/edit",
                 {"narrative": B["narrative"] + " " + markB, "reason": "add the mark"}, actor="cro")
    check("B is edited but stays DRAFT", st == 200 and r["status"] == "DRAFT", f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{G['id']}/review",
                 {"approve": False, "note": "not supported by the record"}, actor="credit.officer")
    check("G rejected with a note", st == 200 and r["status"] == "REJECTED", f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/review", {"approve": True}, actor="credit.officer")
    check("re-approving K is 409", st == 409, f"{st} {r}")

    print("-- N6. only approved narrative reaches a proposal")
    st, prop = call("POST", f"/decision/api/decisions/{ref}/credit-proposal/generate", {}, actor="credit.ops")
    prop = must(st, prop, "proposal after")
    md = prop["markdown"]
    block = md.split("AI CAM narrative — human-approved", 1)[1] if "AI CAM narrative — human-approved" in md else ""
    check("the proposal carries the AI CAM block with K's approved text", block and markA in block
          and K["moduleSectionName"] in block, md[-2000:])
    check("K's figure flag travels into the proposal",
          "Figures not in the CPS figures package (CPS figure check): " in block and "9.87" in block)
    check("K's attribution names requester, approver and editor",
          "requested by analyst.user, approved by credit.officer, edited by cro" in block)
    check("unapproved B (and its mark) and rejected G never appear", markB not in md
          and B["moduleSectionName"] not in block and G["moduleSectionName"] not in block)
    if not memo["modelCalled"]:
        check("the block says no model was called", "offline composer — no model was called" in block)
    check("citations name exactly K", (prop.get("citations") or {}).get("aicamNarrative", {}).get("narrativeIds") == [K["id"]],
          prop.get("citations"))
    check("proposal llmDrafted follows K's record", prop.get("llmDrafted") == Ka["llmDrafted"])
    gen = [e for e in audit(ref) if e.get("eventType") == "CREDIT_PROPOSAL_GENERATED"]
    if not Ka["llmDrafted"]:
        check("CREDIT_PROPOSAL_GENERATED is SYSTEM when no model drafted the woven text",
              gen and gen[0].get("actorType") == "SYSTEM", gen[:1])

    print("-- N7. fallback for a rejected slot")
    st, r = call("POST", f"/decision/api/aicam/applications/{ref}/fallback-drafts", {"sections": ["industry_outlook"]},
                 actor="analyst.user")
    check("a slot AI CAM covers is refused (409 naming p2_business_assessment)",
          st == 409 and "p2_business_assessment" in msg(r), f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{M['id']}/review",
                 {"approve": False, "note": "draft the management slot with the fallback"}, actor="credit.officer")
    must(st, r, "reject M")
    st, fb = call("POST", f"/decision/api/aicam/applications/{ref}/fallback-drafts", {"sections": ["management_quality"]},
                  actor="analyst.user")
    check("a slot whose AI CAM narrative was rejected may use the fallback", st == 200 and len(fb) == 1
          and fb[0]["source"] == "BUILT_IN_FALLBACK" and fb[0]["llmDrafted"] is False, f"{st} {fb}")
    ev = [e for e in audit(ref) if e.get("eventType") == "COMMENTARY_DRAFTED" and detail(e).get("fallback")]
    check("...stamped SYSTEM/engine, modelCall false, SECTION_UNMAPPED",
          ev and ev[0].get("actorType") == "SYSTEM" and detail(ev[0]).get("modelCall") is False
          and detail(ev[0]).get("fallbackReason") == "SECTION_UNMAPPED", ev[:1])

    print("-- N8. audit truth")
    a = audit(ref)
    req = [e for e in a if e.get("eventType") == "AICAM_MEMO_REQUESTED"]
    check("AICAM_MEMO_REQUESTED is HUMAN by the requester with the package hash",
          req and req[0]["actorType"] == "HUMAN" and req[0]["actor"] == "analyst.user"
          and detail(req[0]).get("packageSha256") == memo["packageSha256"], req[:1])
    dr = [e for e in a if e.get("eventType") == "AICAM_MEMO_DRAFTED"]
    mc = memo["modelCalled"]
    check("AICAM_MEMO_DRAFTED follows the module's own model record",
          dr and dr[0]["actorType"] == ("AI" if mc else "SYSTEM") and dr[0]["actor"] == ("commentary" if mc else "engine")
          and detail(dr[0]).get("modelCall") is mc, dr[:1])
    ka = audit_subject("ProposalCommentary", K["id"])
    kinds = {e["eventType"]: e for e in ka}
    check("K: EDITED by cro and APPROVED by credit.officer are HUMAN, approval carries the flags",
          kinds.get("AICAM_NARRATIVE_EDITED", {}).get("actor") == "cro"
          and kinds.get("AICAM_NARRATIVE_APPROVED", {}).get("actor") == "credit.officer"
          and all(kinds[k]["actorType"] == "HUMAN" for k in ("AICAM_NARRATIVE_EDITED", "AICAM_NARRATIVE_APPROVED"))
          and detail(kinds["AICAM_NARRATIVE_APPROVED"]).get("flaggedCount", 0) >= 1, ka)
    ga = audit_subject("ProposalCommentary", G["id"])
    check("G: AICAM_NARRATIVE_REJECTED is HUMAN",
          any(e["eventType"] == "AICAM_NARRATIVE_REJECTED" and e["actorType"] == "HUMAN" for e in ga), ga)
    check("every event's actorType is HUMAN, AI or SYSTEM", all(e.get("actorType") in ("HUMAN", "AI", "SYSTEM") for e in a))

    print("-- N9. figures of record byte-identical")
    after = snapshot(ref)
    for p in SNAP_PATHS:
        check(f"byte-identical after drafting, gates and two proposals: {p}", BEFORE[p] == after[p])

    print("-- N10. freshness")
    must(*call("POST", f"/decision/api/decisions/{ref}/covenants", {
        "covenantType": "FINANCIAL_MAINTENANCE", "metric": "CURRENT_RATIO", "operator": ">=", "threshold": 1.25,
        "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
        "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user"), "third covenant")
    st, m2 = call("GET", f"/decision/api/aicam/applications/{ref}/memos/{mid}")
    check("the memo reports its package is no longer current", st == 200 and m2.get("packageCurrent") is False, m2.get("packageCurrent"))
    st, r = call("POST", f"/decision/api/aicam/narratives/{B['id']}/review", {"approve": True}, actor="credit.officer")
    check("approving against changed figures is 409", st == 409 and "figures of record changed" in msg(r), f"{st} {r}")
    st, prop2 = call("POST", f"/decision/api/decisions/{ref}/credit-proposal/generate", {}, actor="credit.ops")
    prop2 = must(st, prop2, "proposal stale")
    check("a stale approved narrative is withheld with a note",
          f"AI CAM narrative for {K['moduleSectionName']} withheld from this version" in prop2["markdown"]
          and markA not in prop2["markdown"], prop2["markdown"][-1500:])

    print("-- N11. cancel guard")
    st, r = call("POST", f"/decision/api/aicam/applications/{ref}/memos/{mid}/cancel", {}, actor="analyst.user")
    check("cancelling a READY memo is 409", st == 409, f"{st} {r}")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
