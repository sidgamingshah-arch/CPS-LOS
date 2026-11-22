#!/usr/bin/env python3
"""Human-readable text from the backend — no JSON or Java toString reaches a screen.

The UI renders what the services say. Six backend sources put raw JSON or a Java collection's
toString in front of a user; this suite holds each one shut:

  A. GATEWAY CORS ON ITS OWN ENDPOINTS. globalcors reaches only the route handler mapping, so the
     gateway's own GET /auth/mode answered a cross-origin preflight 403 and a GET with no
     Access-Control-Allow-Origin: from a UI on :5173 the DEMO ENVIRONMENT banner read "Gateway auth
     mode could not be read" on every screen. Asserted: the preflight (both dev origins) is 2xx with
     ACAO, the GET carries ACAO, and a ROUTED path still carries exactly ONE ACAO value (a duplicated
     header makes the browser reject the response).
  B. AUDIT SUMMARIES. Summaries concatenated Java maps / lists ("annualised {H1FY2025=2.0}",
     "notification SENT via OUTBOX to [RM, COMPLIANCE]"). A spread with a part-year period, its CSV
     export and an obligor approval are produced here and their summaries asserted exactly; then the
     recent window of every service's /api/audit is scanned for toString artifacts and embedded JSON.
     Registered late in run_regression.py so the earlier suites have filled that window.
  C. COPILOT. The book-provision answer handed the byStage map to the formatter ("{STAGE_1=141, …}"),
     then quoted portfolio-service's per-stage and book provision as rupees although portfolio sums INR,
     AED and USD provisions without FX ('Book provision ₹250.65 Cr …; Stage 1 141 exposures, ₹83.66 Cr').
     Asserted against portfolio's own exposure list: a mixed-currency total or stage is never quoted as one
     figure (its count per currency is, equal to the list's), a single-currency stage is quoted in its own
     currency, and an AED deal's ECL answer carries no '₹'.
  D. REFUSAL MESSAGES. AiCamClient / FinExtractClient put the module's whole body in the error, and
     UpstreamClient appended RestClientResponseException.getMessage(), which Spring builds with the
     upstream's JSON body inside. An upstream's plain 404 is a 404 'origination-service has no application
     HLX-…' (it was 502 'origination-service unavailable: 404 Not Found — …'); a 5xx stays 502. The shared stack's base URLs are Spring properties (changing one
     means a restart), so the CLIENT CLASSES THEMSELVES are exercised instead: the built service jars
     are unpacked to a temp dir and a small Java harness constructs AiCamClient, FinExtractClient and
     UpstreamClient against a private stub HTTP server on an OS-assigned free port that answers with
     each upstream error shape. Then the two list-in-message refusals (unknown report dataset, unknown
     rating-modifier kind) are asserted through the gateway.

  E. DEGRADED READS AND JOINED LISTS, live. The Exceptions roll-up degraded a source to 'covenant-tracking
     source unavailable: decision unavailable: 400 Bad Request: "<!doctype html>…"'; a subject whose
     encoded '/' decision-service's container refuses (read-only) asserts 'Covenant tracking
     (decision-service) could not be read: 400 Bad Request'. The fallback notification body (no
     EMAIL_TEMPLATE) printed 'k=v' with each value's toString; one 'Label: value' line per variable is
     asserted (a list joined, a map as 'Key value' pairs). Role / type refusals that printed a Java Set
     ('needs one of [A, B], has [C]') are asserted joined: ActorDirectory (collections open), the FX
     refresh gate, the rating-reference type list.
  F. CLIENT REFUSALS, built jars + a private stub (as D). CRM and market-data live fetches, the projection
     template resolve (a config 404 now names the deal's selector), the rating-modifier structure read,
     Auto-scoring's answers request in FastAPI's validation shape, the workflow engine's spread-maker
     read, the decision approval gate on an HTML 403, the ICR expiry refusal, and HumanText itself.
  G. ROLE / GRADE / VALUE LISTS, live where a read reaches them, else built jars. The Rule Packs sign-off
     readiness reasons ('needs one of [POLICY_APPROVER], has [RM]'), a refused RATING_PD_MAP draft ('missing
     grade(s) [CC] — … ladder [AAA, …]'), the DOA_MATRIX dry-run ('not an Authorities value [ANALYST, …]'),
     an unknown application through decision (404, not 502); then the governance-control approval refusal,
     the PD source / grade-map problems, the CP config overlap, a template's formula cycle, the external
     rating scope and a rating-modifier coverage rung through their own classes; and source guards on the
     sweep sites no read or harness reaches.

Every assertion fails on the code before its change (C's two NOTE lines say when the live book holds a single
currency, so the live mixed-currency checks cannot run; the copilot harness in G5 asserts them regardless).
The java harnesses need the built jars (config-, copilot-, decision-, origination-, counterparty-, risk-,
workflow-service) — `mvn -DskipTests clean package` first (helix-common changed).
HELIX_HRT_JAR_ROOT points the harness at another checkout's jars; HELIX_HRT_SINCE (ISO-8601) bounds the
audit scan (default: the last 4 hours).
"""
import datetime as _dt
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
ROOT = Path(__file__).resolve().parents[1]
JAR_ROOT = Path(os.environ.get("HELIX_HRT_JAR_ROOT", str(ROOT)))
PASS, FAIL = 0, 0
NONCE = str(int(time.time()))

TOSTRING = re.compile(r"\{\w+=|=\[|\[[A-Z_]+, [A-Z_]+\]")
JSON_OBJ = re.compile(r"\{\s*\"")
SERVICES = ["config", "counterparty", "origination", "risk", "decision", "portfolio", "copilot",
            "limits", "workflow"]


def _free_port():
    """An OS-assigned free port (8091-8093 / 8101-8110 belong to the built-in modules)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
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


def raw(method, path, headers):
    """(status, [(name, value), ...] with duplicates kept, body text)."""
    req = urllib.request.Request(GW + path, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, list(r.headers.items()), r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, list((e.headers or {}).items()), e.read().decode(errors="replace")
    except Exception as e:  # noqa: BLE001 - reported as a failed check
        return None, [], str(e)


def hvals(headers, name):
    return [v for k, v in headers if k.lower() == name.lower()]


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
        print(f"\n== human-readable text: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def msg(b):
    return (b or {}).get("message", "") if isinstance(b, dict) else str(b)


def clean(text):
    """True when a user-facing string carries no JSON object and no Java Map/List toString."""
    t = text or ""
    return not TOSTRING.search(t) and not JSON_OBJ.search(t) and "[object Object]" not in t


# ================================================================================= A. CORS
print("== A. The gateway's own /auth/mode answers CORS; a routed path keeps ONE Allow-Origin ==")
for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
    st, hs, body = raw("OPTIONS", "/auth/mode", {
        "Origin": origin, "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "x-actor,content-type"})
    acao = hvals(hs, "Access-Control-Allow-Origin")
    check(f"preflight to /auth/mode from {origin} is 2xx", st is not None and 200 <= st < 300, f"{st} {body[:120]}")
    check(f"  ...and allows that origin, exactly once", acao == [origin], str(acao))
    allow_m = ",".join(hvals(hs, "Access-Control-Allow-Methods")).upper()
    allow_h = ",".join(hvals(hs, "Access-Control-Allow-Headers")).lower()
    check("  ...and allows GET with the X-Actor / Content-Type headers the UI sends",
          "GET" in allow_m and "x-actor" in allow_h and "content-type" in allow_h, f"{allow_m} | {allow_h}")
    check("  ...with credentials allowed, like the routed paths",
          hvals(hs, "Access-Control-Allow-Credentials") == ["true"],
          str(hvals(hs, "Access-Control-Allow-Credentials")))

    st, hs, body = raw("GET", "/auth/mode", {"Origin": origin, "X-Actor": "rm.user"})
    acao = hvals(hs, "Access-Control-Allow-Origin")
    check(f"GET /auth/mode from {origin} is readable cross-origin (one Allow-Origin = the origin)",
          st == 200 and acao == [origin], f"{st} {acao}")
    try:
        mode = json.loads(body)
    except Exception:
        mode = {}
    check("  ...and still states the gateway's mode", isinstance(mode, dict) and "mode" in mode, body[:120])

st, hs, body = raw("GET", "/auth/mode", {"X-Actor": "rm.user"})
check("a same-origin GET /auth/mode (no Origin) carries no Allow-Origin — CORS only where asked",
      st == 200 and not hvals(hs, "Access-Control-Allow-Origin"), f"{st} {hvals(hs, 'Access-Control-Allow-Origin')}")

for path in ("/portfolio/api/portfolio/summary", "/config/api/masters/types"):
    st, hs, body = raw("GET", path, {"Origin": "http://localhost:5173", "X-Actor": "rm.user"})
    acao = hvals(hs, "Access-Control-Allow-Origin")
    check(f"routed GET {path} carries exactly ONE Allow-Origin value (no duplicate)",
          acao == ["http://localhost:5173"], f"{st} {acao}")
    check("  ...and exactly one Allow-Credentials value",
          len(hvals(hs, "Access-Control-Allow-Credentials")) == 1, str(hvals(hs, "Access-Control-Allow-Credentials")))
st, hs, body = raw("OPTIONS", "/decision/api/decisions", {
    "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
    "Access-Control-Request-Headers": "x-actor,content-type"})
check("routed preflight still answers with exactly ONE Allow-Origin",
      st is not None and 200 <= st < 300 and hvals(hs, "Access-Control-Allow-Origin") == ["http://localhost:5173"],
      f"{st} {hvals(hs, 'Access-Control-Allow-Origin')}")


# ======================================================================== B. audit summaries
print("\n== B. Audit summaries are sentences: no {k=v}, no [A, B], no embedded JSON ==")


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1", "coordinates": "r1c1", "confidence": 0.95}


def statement(scale=1.0):
    flows = {"REVENUE": 5.0e9, "COGS": 3.2e9, "OPERATING_EXPENSES": 0.9e9, "DEPRECIATION": 0.2e9,
             "INTEREST_EXPENSE": 0.15e9, "TAX": 0.12e9, "CFO": 0.7e9}
    stocks = {"TOTAL_ASSETS": 6.0e9, "CURRENT_ASSETS": 2.5e9, "CASH": 0.6e9, "CURRENT_LIABILITIES": 1.5e9,
              "SHORT_TERM_DEBT": 0.5e9, "LONG_TERM_DEBT": 1.2e9, "CURRENT_PORTION_LTD": 0.2e9, "NET_WORTH": 3.3e9}
    v = {k: x * scale for k, x in flows.items()}
    v.update(stocks)
    return {k: line(x) for k, x in v.items()}


st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"Readable Text {NONCE} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"HRT{NONCE}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "SERVICES", "country": "IN",
    "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False})
cp = must(st, cp, "counterparty")
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
    "collateralType": "PROPERTY", "collateralValue": 400_000_000, "secured": True})
ref = must(st, app, "application")["reference"]
st, sp = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
    {"label": "H1FY2025", "gaap": "IND_AS", "currency": "INR", "lines": statement(0.5),
     "periodStart": "2024-04-01", "periodEnd": "2024-09-30"},
    {"label": "FY2024", "gaap": "IND_AS", "currency": "INR", "lines": statement(),
     "periodStart": "2023-04-01", "periodEnd": "2024-03-31"}]}, actor="analyst.user")
must(st, sp, "spread with a 6-month stub")
req = urllib.request.Request(f"{GW}/origination/api/applications/{ref}/spread/export", method="GET")
req.add_header("X-Actor", "rm.user")
try:
    with urllib.request.urlopen(req, timeout=60) as r:
        export_status = r.status
except urllib.error.HTTPError as e:
    export_status = e.code
check("the spread CSV export is served", export_status == 200, str(export_status))

st, trail = call("GET", f"/origination/api/audit/subject?type=Application&id={ref}")
trail = must(st, trail, "application audit trail")
gen = [e for e in trail if e.get("eventType") == "SPREAD_GENERATED"]
exp = [e for e in trail if e.get("eventType") == "SPREAD_EXPORT_GENERATED"]
gsum = (gen[-1].get("summary") if gen else "") or ""
esum = (exp[-1].get("summary") if exp else "") or ""
check("SPREAD_GENERATED states the annualisation as a sentence: '(H1FY2025 × 2)'",
      "1 part-year period(s) annualised (H1FY2025 × 2)" in gsum, gsum)
check("  ...with no Java Map toString in it", clean(gsum) and "H1FY2025=" not in gsum, gsum)
check("  ...and the structured detail still carries the factor (nothing lost)",
      gen and abs(((gen[-1].get("detail") or {}).get("annualisation") or {}).get("H1FY2025", 0) - 2.0) < 1e-9,
      str(gen[-1].get("detail") if gen else None))
check("SPREAD_EXPORT_GENERATED states it the same way: 'annualised H1FY2025 × 2'",
      "; annualised H1FY2025 × 2" in esum and clean(esum), esum)

st, prospect = call("POST", "/counterparty/api/initiation/prospects", {
    "legalName": f"Readable Notify {NONCE} Pvt Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"HRTN{NONCE}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "borrowerType": "NTB"}, actor="rm.alice")
prospect = must(st, prospect, "prospect")
st, obligor = call("POST", f"/counterparty/api/initiation/prospects/{prospect['id']}/approve", actor="credit.officer")
obligor = must(st, obligor, "approve prospect")
st, ctrail = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={obligor['reference']}")
ctrail = must(st, ctrail, "obligor audit trail")
notes = [e for e in ctrail if e.get("eventType") in ("NOTIFICATION_ENQUEUED", "NOTIFICATION_SCHEDULED")]
nsum = (notes[-1].get("summary") if notes else "") or ""
roles = (notes[-1].get("detail") or {}).get("recipientRoles") if notes else None
check("the obligor approval stamped a notification audit event", bool(notes), str([e.get("eventType") for e in ctrail]))
check("its summary names the recipient roles joined with ', ' (no [A, B])",
      bool(roles) and nsum.endswith(" to " + ", ".join(roles)) and "[" not in nsum, f"{nsum} | roles={roles}")

since = os.environ.get("HELIX_HRT_SINCE") or (
    _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
print(f"  (scanning each service's latest <=1000 audit events since {since})")
for svc in SERVICES:
    st, rows = call("GET", f"/{svc}/api/audit?from={since}&limit=1000")
    if st != 200 or not isinstance(rows, list):
        check(f"{svc}: the audit trail is readable", False, f"{st} {str(rows)[:160]}")
        continue
    bad = {}
    for e in rows:
        s = e.get("summary") or ""
        if not clean(s):
            bad.setdefault(e.get("eventType"), s[:180])
    check(f"{svc}: {len(rows)} recent audit summaries carry no toString / JSON dump",
          not bad, "; ".join(f"{k}: {v}" for k, v in list(bad.items())[:5]))


# ================================================================================ C. copilot
print("\n== C. Copilot: the book-provision answer reads 'Stage 1 n exposures, ₹x · …' ==")
st, ans = call("POST", "/copilot/api/copilot/ask", {"question": "What is the book provision?"},
               actor="portfolio.manager")
ans = must(st, ans, "copilot ask")
text = ans.get("answer") or ""
check("the question is answered as the ECL intent, grounded", ans.get("intent") == "ECL" and ans.get("grounded"),
      f"{ans.get('intent')} {ans.get('grounded')}")
check("the answer carries no map dump ('{' or '=')", "{" not in text and "=" not in text, text)
check("  ...names the stages for a human ('Stage 1'), not as codes ('STAGE_1')",
      "Stage 1" in text and "STAGE_1" not in text, text)
st, book = call("GET", "/portfolio/api/portfolio/summary")
by_stage = (book or {}).get("byStage") or {}
if by_stage:
    first = sorted(by_stage)[0]
    n = by_stage[first]
    label = first.replace("_", " ").capitalize()
    check(f"  ...and quotes the count of record verbatim ('{label} {n} exposure…')",
          f"{label} {int(n) if float(n).is_integer() else n} exposure" in text, text)


# C2. No cross-currency sum, no rupee on a non-INR amount. portfolio-service's summary adds every exposure's
# provision WITHOUT FX conversion and names no currency; the answer quoted it as rupees ('Book provision
# ₹250.65 Cr …; Stage 1 141 exposures, ₹83.66 Cr') over INR, AED and USD exposures. The currency mix is read
# here from portfolio's OWN exposure list (currency + computed stage), as the copilot now reads it.
st, exl = call("GET", "/portfolio/api/portfolio/exposures", actor=None)
exl = exl if st == 200 and isinstance(exl, list) else []
by_ccy, by_stage_ccy = {}, {}
for e in exl:
    c, sg = (e.get("currency") or "").strip().upper(), e.get("stage")
    if c and sg:
        by_ccy[c] = by_ccy.get(c, 0) + 1
        by_stage_ccy.setdefault(sg, {})
        by_stage_ccy[sg][c] = by_stage_ccy[sg].get(c, 0) + 1
consistent = (bool(exl) and len(exl) == (book or {}).get("exposureCount")
              and all(sum(by_stage_ccy.get(k, {}).values()) == v for k, v in by_stage.items()))


def stage_label(code):
    return code.replace("_", " ").capitalize()


def ccy_counts(mix):
    return ", ".join(f"{c} {n}" for c, n in sorted(mix.items(), key=lambda kv: (-kv[1], kv[0])))


segments = {}
if "Staging: " in text or "staging: " in text:
    staging = re.split(r"[Ss]taging: ", text, maxsplit=1)[1].rstrip(".")
    for seg in staging.split(" · "):
        for k in by_stage:
            if seg.startswith(stage_label(k) + " "):
                segments[k] = seg
if len(by_ccy) > 1 and consistent:
    # portfolio-service now states a mixed book's provision as ONE figure, converted into its reporting
    # currency at limit-service's governed FX (basis FX_CONVERTED), with the per-currency truth beside it.
    # The copilot quotes that stated figure, names the conversion, and never a raw cross-currency sum.
    tc = (book or {}).get("totalsCurrency")
    check("portfolio-service states the mixed book FX_CONVERTED, in one named currency",
          (book or {}).get("basis") == "FX_CONVERTED" and bool(tc), f"{(book or {}).get('basis')} {tc}")
    check("a mixed-currency book's provision is quoted as the converted figure, naming the conversion",
          text.startswith("Book provision ") and f"converted into {tc} at limit-service's governed FX" in text
          and "without FX conversion" not in text, text)
    check("  ...and names the book's currencies with the exposure count of each, as portfolio's list holds them",
          all(f"{c} ({n})" in text for c, n in by_ccy.items()), f"{by_ccy} {text}")
    raw_mix = sum(((book or {}).get("provisionByCurrency") or {}).values())
    check("  ...the quoted total is the stated (converted) one, not the raw per-currency sum",
          (book or {}).get("totalReportedProvision") is not None
          and abs((book or {}).get("totalReportedProvision") - raw_mix) > 1.0, f"{book.get('totalReportedProvision')} vs {raw_mix}")
    for k in sorted(by_stage):
        seg = segments.get(k, "")
        sym_ok = ("₹" in seg) if tc == "INR" else (f", {tc} " in seg and "₹" not in seg)
        check(f"  ...{stage_label(k)} quotes its count and its stated provision in {tc}",
              seg.startswith(f"{stage_label(k)} {by_stage[k]} exposure") and sym_ok, f"{seg!r} in {text}")
    st, pa = call("POST", "/copilot/api/copilot/ask", {"question": "Give me the portfolio book summary"},
                  actor="portfolio.manager")
    ptxt = (pa or {}).get("answer") or "" if st == 200 else ""
    check("the book-summary answer quotes the converted EAD / RWA / provision and says so, never a raw mix",
          (pa or {}).get("intent") == "PORTFOLIO" and "total EAD" in ptxt
          and f"converted into {tc} at limit-service's governed FX" in ptxt
          and "without FX conversion" not in ptxt, ptxt[:300])
else:
    print(f"  NOTE  the book holds {sorted(by_ccy) or 'no readable'} currencies "
          f"({'consistent' if consistent else 'list and summary differ'}): the mixed-currency checks need a book "
          "with more than one currency")
    if len(by_ccy) == 1 and consistent:
        only = next(iter(by_ccy))
        check(f"a single-currency ({only}) book's provision is quoted in {only}",
              text.startswith("Book provision ") and f"(all {only})" in text
              and (("₹" in text) if only == "INR" else ("₹" not in text)), text)

# A deal's ECL in a non-INR currency: the answer read 'ECL ₹1.88 L' for an AED exposure.
probe = None
for e in [x for x in exl if (x.get("currency") or "INR").strip().upper() not in ("", "INR")][:25]:
    st, el = call("GET", f"/portfolio/api/portfolio/exposures/{e['applicationReference']}/ecl/latest", actor=None)
    if st == 200 and isinstance(el, dict):
        probe = (e["applicationReference"], e["currency"].strip().upper())
        break
if probe:
    st, da = call("POST", "/copilot/api/copilot/ask", {"question": "What is the ECL provision?",
                                                       "reference": probe[0]}, actor="portfolio.manager")
    dtxt = (da or {}).get("answer") or "" if st == 200 else ""
    check(f"a {probe[1]} deal's ECL answer ({probe[0]}) quotes its amounts in {probe[1]}, never with '₹'",
          (da or {}).get("intent") == "ECL" and "₹" not in dtxt and f"ECL {probe[1]} " in dtxt
          and f"reported {probe[1]} " in dtxt, dtxt)
else:
    print("  NOTE  no non-INR exposure with a computed ECL on the book: the per-deal currency check needs one")


# ===================================================================== D. refusal messages
print("\n== D. Refusal messages quote the upstream's own message, never its body ==")

AICAM_BODY = {"error": {"code": "memo_invalid", "message": "The memo has no sections to draft",
                        "details": {"missingSections": ["p1_overview", "p3_financials"]}}}
FX_BODY = {"error": {"code": "template_required", "message": "Choose a statement template before extracting"}}
CPS_BODY = {"timestamp": "2026-11-21T00:00:00Z", "status": 404, "error": "Not Found",
            "message": "Application HLX-STUB-1 not found", "details": None}
FASTAPI_BODY = {"detail": [{"loc": ["body", "pages"], "msg": "field required", "type": "missing"}]}


class Stub(http.server.BaseHTTPRequestHandler):
    def _answer(self):
        p = self.path
        if p.startswith("/aicam-html/"):
            code, ctype, body = 503, "text/html", b"<html><body><h1>503 Service Unavailable</h1></body></html>"
        elif p.startswith("/aicam/"):
            code, ctype, body = 422, "application/json", json.dumps(AICAM_BODY).encode()
        elif p.startswith("/fx/") and "/pages/" in p:
            code, ctype, body = 404, "application/json", json.dumps(
                {"error": {"code": "page_not_found", "message": "Page 2 is not in this document"}}).encode()
        elif p.startswith("/fx/"):
            code, ctype, body = 422, "application/json", json.dumps(FX_BODY).encode()
        elif p.startswith("/cps/"):
            code, ctype, body = 404, "application/json", json.dumps(CPS_BODY).encode()
        elif p.startswith("/cps5/"):
            code, ctype, body = 500, "application/json", json.dumps(
                {"timestamp": "2026-11-21T00:00:00Z", "status": 500, "error": "Internal Server Error",
                 "message": "Ledger store unavailable", "details": None}).encode()
        else:
            code, ctype, body = 418, "application/json", json.dumps(FASTAPI_BODY).encode()
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

    def log_message(self, *a):
        pass


HARNESS_DECISION = r"""
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.decision.client.AiCamClient;
import com.helix.decision.client.UpstreamClient;
import java.util.Map;

public class DecisionRefusals {
    static void out(String k, Throwable t) {
        String st = t instanceof ApiException a ? String.valueOf(a.getStatus().value()) : t.getClass().getSimpleName();
        System.out.println("RESULT\t" + k + "\t" + st + "\t" + String.valueOf(t.getMessage()).replace('\n', ' ').replace('\t', ' '));
    }
    public static void main(String[] a) {
        String base = a[0], dead = a[1];
        ObjectMapper om = new ObjectMapper();
        try { new AiCamClient(base + "/aicam", 5, om).createCase(Map.of("x", 1), "e2e.harness");
              System.out.println("RESULT\taicam_422\tNO_ERROR\t"); } catch (Throwable t) { out("aicam_422", t); }
        try { new AiCamClient(base + "/aicam-html", 5, om).run("r1", "e2e.harness");
              System.out.println("RESULT\taicam_html\tNO_ERROR\t"); } catch (Throwable t) { out("aicam_html", t); }
        UpstreamClient up = new UpstreamClient(base + "/cps", base + "/cps", base + "/cps", base + "/cps", null);
        try { up.creditInputs("HLX-STUB-1"); System.out.println("RESULT\tcps_404\tNO_ERROR\t"); }
        catch (Throwable t) { out("cps_404", t); }
        UpstreamClient five = new UpstreamClient(base + "/cps5", base + "/cps5", base + "/cps5", base + "/cps5", null);
        try { five.creditInputs("HLX-STUB-1"); System.out.println("RESULT\tcps_500\tNO_ERROR\t"); }
        catch (Throwable t) { out("cps_500", t); }
        UpstreamClient down = new UpstreamClient(dead, dead, dead, dead, null);
        try { down.creditInputs("HLX-STUB-1"); System.out.println("RESULT\tcps_down\tNO_ERROR\t"); }
        catch (Throwable t) { out("cps_down", t); }
    }
}
"""

HARNESS_ORIGINATION = r"""
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.origination.client.FinExtractClient;

public class OriginationRefusals {
    static void out(String k, Throwable t) {
        String st = t instanceof ApiException a ? String.valueOf(a.getStatus().value()) : t.getClass().getSimpleName();
        System.out.println("RESULT\t" + k + "\t" + st + "\t" + String.valueOf(t.getMessage()).replace('\n', ' ').replace('\t', ' '));
    }
    public static void main(String[] a) {
        FinExtractClient fx = new FinExtractClient(a[0] + "/fx", new ObjectMapper());
        try { fx.run("run-1", "e2e.harness"); System.out.println("RESULT\tfx_422\tNO_ERROR\t"); }
        catch (Throwable t) { out("fx_422", t); }
        try { fx.pageImage("doc-1", 1, "e2e.harness"); System.out.println("RESULT\tfx_page\tNO_ERROR\t"); }
        catch (Throwable t) { out("fx_page", t); }
    }
}
"""

# The shared helper on its own, for the shapes no client above meets (FastAPI validation list,
# plain text, an unparseable body). Compiles only against a helix-common that has UpstreamErrors.
HARNESS_HELPER = r"""
import com.helix.common.web.UpstreamErrors;

public class HelperShapes {
    public static void main(String[] a) {
        System.out.println("RESULT\tfastapi\t-\t" + UpstreamErrors.messageOf(a[0]));
        System.out.println("RESULT\tproblem\t-\t" + UpstreamErrors.refusal(409, "Conflict",
                "{\"type\":\"about:blank\",\"title\":\"Conflict\",\"detail\":\"Pack already active\"}").text());
        System.out.println("RESULT\tplain\t-\t" + UpstreamErrors.refusal(400, "Bad Request", "  amount must be positive \n").suffix());
        System.out.println("RESULT\tgarbage\t-\t" + UpstreamErrors.refusal(500, "Internal Server Error", "{\"broken\": ").text());
        System.out.println("RESULT\tvalidation\t-\t" + UpstreamErrors.messageOf(
                "{\"status\":400,\"error\":\"Bad Request\",\"message\":\"Validation failed\",\"details\":{\"requestedAmount\":\"must be positive\"}}"));
    }
}
"""

LOGBACK = """<configuration>
  <appender name="OUT" class="ch.qos.logback.core.ConsoleAppender">
    <encoder><pattern>LOG %level %logger{0} %msg%n</pattern></encoder>
  </appender>
  <root level="WARN"><appender-ref ref="OUT"/></root>
</configuration>
"""


def unpack(jar, into):
    with zipfile.ZipFile(jar) as z:
        for n in z.namelist():
            if n.startswith("BOOT-INF/classes/") or (n.startswith("BOOT-INF/lib/") and n.endswith(".jar")):
                z.extract(n, into)
    return f"{into}/BOOT-INF/classes{os.pathsep}{into}/BOOT-INF/lib/*"


def run_harness(cp, workdir, name, source, args):
    src = Path(workdir) / f"{name}.java"
    src.write_text(source)
    proc = subprocess.run(["java", f"-Dlogback.configurationFile={workdir}/logback.xml", "-cp", cp,
                           str(src)] + args, capture_output=True, text=True, timeout=180)
    results = {}
    for ln in (proc.stdout or "").splitlines():
        if ln.startswith("RESULT\t"):
            parts = ln.split("\t", 3) + [""] * 4
            results[parts[1]] = (parts[2], parts[3])
    return results, (proc.stdout or "") + (proc.stderr or ""), proc.returncode


port = _free_port()
server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Stub)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{port}"
dead = f"http://127.0.0.1:{_free_port()}"     # bound and released: nothing listens there
work = tempfile.mkdtemp(prefix="hrt-")
try:
    Path(work, "logback.xml").write_text(LOGBACK)
    djar = JAR_ROOT / "decision-service" / "target" / "decision-service.jar"
    ojar = JAR_ROOT / "origination-service" / "target" / "origination-service.jar"
    check("decision-service jar is built (the client harness runs its classes)", djar.exists(), str(djar))
    check("origination-service jar is built", ojar.exists(), str(ojar))
    if djar.exists():
        dcp = unpack(djar, f"{work}/decision")
        res, log, rc = run_harness(dcp, work, "DecisionRefusals", HARNESS_DECISION, [base, dead])
        check("the decision harness ran", {"aicam_422", "aicam_html", "cps_404", "cps_500", "cps_down"} <= set(res),
              f"rc={rc} {log[-600:]}")
        stc, m = res.get("aicam_422", ("", ""))
        check("AI CAM 422 passes through as 422", stc == "422", stc)
        check("  ...naming the module, the step, the status and the module's code",
              m.startswith("AI CAM refused to create the memo case (422 · memo_invalid)"), m)
        check("  ...with the module's own message and its readable details",
              "The memo has no sections to draft" in m and "p1_overview, p3_financials" in m, m)
        check("  ...and none of the raw JSON body", clean(m) and '"' not in m and "error" not in m, m)
        check("  ...while the raw body is still logged at WARN for the operator",
              re.search(r"LOG WARN UpstreamErrors AI CAM answered 422 with body: .*memo_invalid", log) is not None,
              log[-400:])
        stc, m = res.get("aicam_html", ("", ""))
        check("an HTML error page is reported by status alone (502, no markup)",
              stc == "502" and "AI CAM refused to read run r1 (503 Service Unavailable)" in m and "<" not in m,
              f"{stc} {m}")
        stc, m = res.get("cps_404", ("", ""))
        check("a reachable CPS upstream's plain 404 is a 404 'origination-service has no application HLX-STUB-1'"
              " (not 'unavailable' / 502; its message only restates that, so it is not repeated)",
              stc == "404" and m == "origination-service has no application HLX-STUB-1", f"{stc} {m}")
        check("  ...with no ApiError JSON, timestamp or request URL in it",
              clean(m) and "timestamp" not in m and "http://" not in m, m)
        stc, m = res.get("cps_500", ("", ""))
        check("a CPS upstream's 5xx stays 502 'origination-service unavailable: 500 Internal Server Error — <its "
              "message>'", stc == "502" and m == "origination-service unavailable: 500 Internal Server Error — "
                                                 "Ledger store unavailable", f"{stc} {m}")
        stc, m = res.get("cps_down", ("", ""))
        check("an upstream that is down reads 'not reachable'", stc == "502" and "not reachable" in m and clean(m),
              f"{stc} {m}")
        res, log, rc = run_harness(dcp, work, "HelperShapes", HARNESS_HELPER, [json.dumps(FASTAPI_BODY)])
        check("the UpstreamErrors helper is on the classpath", {"fastapi", "problem", "plain"} <= set(res),
              f"rc={rc} {log[-400:]}")
        check("a FastAPI validation list reads 'pages: field required'",
              res.get("fastapi", ("", ""))[1] == "pages: field required", str(res.get("fastapi")))
        check("a problem document reads '409 Conflict — Pack already active'",
              res.get("problem", ("", ""))[1] == "409 Conflict — Pack already active", str(res.get("problem")))
        check("a plain-text body is quoted trimmed, after the status",
              res.get("plain", ("", ""))[1] == "(400): amount must be positive", str(res.get("plain")))
        check("an unparseable JSON body is never echoed",
              res.get("garbage", ("", ""))[1] == "500 Internal Server Error", str(res.get("garbage")))
        check("a CPS validation refusal keeps its field reasons, humanised",
              res.get("validation", ("", ""))[1] == "Validation failed (Requested amount: must be positive)",
              str(res.get("validation")))
    if ojar.exists():
        ocp = unpack(ojar, f"{work}/origination")
        res, log, rc = run_harness(ocp, work, "OriginationRefusals", HARNESS_ORIGINATION, [base])
        check("the origination harness ran", {"fx_422", "fx_page"} <= set(res), f"rc={rc} {log[-600:]}")
        stc, m = res.get("fx_422", ("", ""))
        check("FinExtract 422 reads 'FinExtract refused to read the run (422 · template_required): <message>'",
              stc == "422" and m == "FinExtract refused to read the run (422 · template_required): "
                                    "Choose a statement template before extracting", f"{stc} {m}")
        stc, m = res.get("fx_page", ("", ""))
        check("a page the module cannot render reads 'could not render page 2 (404 · page_not_found): …'",
              stc == "404" and m == "FinExtract could not render page 2 (404 · page_not_found): "
                                    "Page 2 is not in this document", f"{stc} {m}")
finally:
    server.shutdown()
    shutil.rmtree(work, ignore_errors=True)

st, b = call("POST", "/portfolio/api/reports/definitions/validate",
             {"title": "Readable text probe", "dataset": "NO_SUCH_DATASET", "dimensions": [], "measures": []},
             actor="credit.ops")
check("an unknown report dataset is 400 listing the allowed datasets joined with ', '",
      st == 400 and "allowed: EXPOSURE_BOOK" in msg(b) and "[" not in msg(b), f"{st} {msg(b)}")
st, b = call("POST", f"/risk/api/rating-modifiers/HLX-HRT-{NONCE}/propose", {"kind": "NOT_A_KIND"},
             actor="analyst.user")
check("an unknown rating-modifier kind is 400 listing the kinds joined with ', '",
      st == 400 and "one of PARENT_SUPPORT, GOVERNMENT_SUPPORT" in msg(b) and "[" not in msg(b), f"{st} {msg(b)}")

# ====================================================== E. degraded reads + joined lists (live)
print("\n== E. A degraded read names its source in words; refusals and bodies never print [A, B] ==")

# E1. The Exceptions roll-up. An encoded '/' in a path variable is refused by decision-service's servlet
# container itself (400 with an HTML error page), so a subject carrying one degrades the covenant and MER
# sources for real, read-only. The old warning was 'covenant-tracking source unavailable: decision
# unavailable: 400 Bad Request: "<!doctype html>…"'.
bad_subject = urllib.parse.quote(f"HLX/HRT-{NONCE}", safe="")
st, roll = call("GET", f"/portfolio/api/exceptions/rollup?subjectRef={bad_subject}", actor="credit.ops")
roll = must(st, roll, "exceptions roll-up for a subject decision-service refuses")
warns = roll.get("warnings") or []
cov = [w for w in warns if w.startswith("Covenant tracking")]
mer = [w for w in warns if w.startswith("MER register")]
check("the roll-up degrades the covenant source to one warning naming the source and the service",
      len(cov) == 1 and cov[0] == "Covenant tracking (decision-service) could not be read: 400 Bad Request",
      str(warns))
check("  ...and the MER source the same way",
      len(mer) == 1 and mer[0] == "MER register (decision-service) could not be read: 400 Bad Request", str(warns))
check("  ...and no warning carries markup, a quoted body, JSON or 'X unavailable: Y unavailable'",
      bool(warns) and all(clean(w) and "<" not in w and '"' not in w and "unavailable" not in w for w in warns),
      str(warns))

# E2. The fallback notification body (no EMAIL_TEMPLATE for the key). It was 'EVENT for REF — k=v, …' with
# each value's toString ('roles=[RM, CREDIT_OFFICER]', 'limits={sanctioned=100, utilised=50}').
st, note = call("POST", "/decision/api/notifications/_test-enqueue", {
    "eventType": "HRT_FALLBACK_PROBE", "templateKey": f"HRT_NO_TEMPLATE_{NONCE}",
    "subjectType": "Application", "subjectRef": ref, "dedupeKey": f"hrt-fallback-{NONCE}",
    "recipientRoles": ["E2E_HRT"],
    "vars": {"counterpartyName": f"Readable Text {NONCE} Ltd", "approverRoles": ["RM", "CREDIT_OFFICER"],
             "limits": {"sanctioned": 100, "utilised": 50},
             "facilities": [{"code": "FAC-1", "amount": 5}, {"code": "FAC-2", "amount": 7}]}}, actor="e2e.hrt")
check("a notification enqueued for a key with no EMAIL_TEMPLATE is accepted (the fallback body renders)",
      st == 200 and isinstance(note, dict), f"{st} {note}")
body = (note.get("renderedBody") or "") if st == 200 and isinstance(note, dict) else ""
blines = body.split("\n")
check("the fallback body opens with the event and its subject", blines[0] == f"HRT FALLBACK PROBE for {ref}", body)
check("  ...then a scalar variable as one 'Label: value' line",
      f"Counterparty name: Readable Text {NONCE} Ltd" in blines, body)
check("  ...a list variable joined with ', '", "Approver roles: RM, CREDIT_OFFICER" in blines, body)
check("  ...a map variable as 'Key value' pairs", "Limits: Sanctioned 100, Utilised 50" in blines, body)
check("  ...a list of maps as one parenthesised group per item",
      "Facilities: (Code FAC-1, Amount 5), (Code FAC-2, Amount 7)" in blines, body)
check("  ...and nothing in it reads k=v, [..] or {..}",
      "=" not in body and "[" not in body and "{" not in body and clean(body), body)

# E3-E5. Refusals that listed values with a Java Set/List toString.
st, b = call("POST", f"/risk/api/risk/{ref}/rating/references",
             {"referenceType": "NOT_A_TYPE", "referenceValue": "X", "justification": "readable-text probe"},
             actor="credit.officer")
check("an unknown rating-reference type is 400 listing the types joined with ', '",
      st == 400 and "expected one of " in msg(b) and "EXTERNAL_RATING" in msg(b) and "[" not in msg(b),
      f"{st} {msg(b)}")
st, b = call("POST", f"/decision/api/collections/{ref}/open",
             {"facilityRef": "FAC-HRT", "daysPastDue": 30, "overdueAmount": 1000}, actor="rm.user")
check("a role refusal (ActorDirectory) reads 'needs one of COLLECTIONS_OPS, CREDIT_OPS; has RM' — no [..]",
      st == 403 and "(needs one of COLLECTIONS_OPS, CREDIT_OPS; has RM)" in msg(b) and "[" not in msg(b),
      f"{st} {msg(b)}")
st, b = call("POST", "/limits/api/limits/eod/fx/refresh", {"currency": "USD", "rate": 83.0}, actor="rm.user")
check("the FX-refresh role refusal reads 'needs one of MARKET_DATA, TREASURY_OPS; has RM'",
      st == 403 and "(needs one of MARKET_DATA, TREASURY_OPS; has RM)" in msg(b) and "[" not in msg(b),
      f"{st} {msg(b)}")

# ===================================================== F. client refusals (built jars, private stub)
print("\n== F. Live-fetch / upstream-read refusals quote the upstream's message, never its body ==")

VENDOR_403 = {"error": {"code": "scope_missing", "message": "The API key lacks the profile scope"}}
FASTAPI_500 = {"detail": "quote engine is down"}
FASTAPI_422 = {"detail": [{"loc": ["body", "case", "documents"], "msg": "field required", "type": "missing"}]}
CPS_404_TPL = {"timestamp": "2026-11-21T00:00:00Z", "status": 404, "error": "Not Found",
               "message": "No ACTIVE PROJECTION_TEMPLATE matches", "details": None}
CPS_500 = {"timestamp": "2026-11-21T00:00:00Z", "status": 500, "error": "Internal Server Error",
           "message": "Structure store unavailable", "details": None}


class Stub2(http.server.BaseHTTPRequestHandler):
    ROUTES = {
        "/vendor-json/": (403, "application/json", json.dumps(VENDOR_403).encode()),
        "/fastapi-500/": (500, "application/json", json.dumps(FASTAPI_500).encode()),
        "/fastapi-422/": (422, "application/json", json.dumps(FASTAPI_422).encode()),
        "/cps404/": (404, "application/json", json.dumps(CPS_404_TPL).encode()),
        "/cps500/": (500, "application/json", json.dumps(CPS_500).encode()),
        "/html403/": (403, "text/html", b"<html><body><h1>403 Forbidden</h1><p>denied</p></body></html>"),
    }

    def _answer(self):
        code, ctype, body = 418, "text/plain", b"no route"
        for prefix, answer in self.ROUTES.items():
            if self.path.startswith(prefix):
                code, ctype, body = answer
                break
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = _answer

    def log_message(self, *a):
        pass


HARNESS_OUT = r"""
    static void out(String k, Throwable t) {
        String st = t instanceof com.helix.common.web.ApiException a ? String.valueOf(a.getStatus().value())
                : t.getClass().getSimpleName();
        System.out.println("RESULT\t" + k + "\t" + st + "\t" + String.valueOf(t.getMessage()).replace('\n', ' ').replace('\t', ' '));
    }
    static void none(String k) { System.out.println("RESULT\t" + k + "\tNO_ERROR\t"); }
"""

HARNESS_COUNTERPARTY = r"""
import com.helix.counterparty.service.CrmFetchSource;

public class CounterpartyFetch {
""" + HARNESS_OUT + r"""
    public static void main(String[] a) {
        CrmFetchSource crm = new CrmFetchSource(a[0] + "/vendor-json", "/crm/profile", "/crm/borrower",
                "/crm/borrowers", "CRM", "1.0");
        try { crm.fetch("Acme", "S-1"); none("crm_403"); } catch (Throwable t) { out("crm_403", t); }
    }
}
"""

HARNESS_ORIGINATION2 = r"""
import com.helix.origination.service.MarketDataFetchSource;

public class OriginationFetch {
""" + HARNESS_OUT + r"""
    public static void main(String[] a) {
        MarketDataFetchSource md = new MarketDataFetchSource(a[0] + "/fastapi-500", "/quote", "MARKET_DATA", "1.0", "INR");
        try { md.fetch("TCS"); none("md_500"); } catch (Throwable t) { out("md_500", t); }
    }
}
"""

HARNESS_RISK = r"""
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.risk.client.AutoscoringClient;
import com.helix.risk.client.ProjectionTemplateClient;
import com.helix.risk.client.RatingModifierUpstreamClient;
import java.util.Map;

public class RiskReads {
""" + HARNESS_OUT + r"""
    public static void main(String[] a) {
        try { new ProjectionTemplateClient(a[0] + "/cps404").resolve("IN-RBI", "SERVICES", "MID_CORPORATE"); none("tpl_404"); }
        catch (Throwable t) { out("tpl_404", t); }
        try { new RatingModifierUpstreamClient(a[0] + "/cps500").structure("HLX-STUB-1"); none("structure_500"); }
        catch (Throwable t) { out("structure_500", t); }
        try { new AutoscoringClient(a[0] + "/fastapi-422", 5, new ObjectMapper()).answers(Map.of("caseId", "c1")); none("autoscoring_422"); }
        catch (Throwable t) { out("autoscoring_422", t); }
    }
}
"""

HARNESS_WORKFLOW = r"""
import com.helix.workflow.client.SpreadMakerClient;

public class WorkflowReads {
""" + HARNESS_OUT + r"""
    public static void main(String[] a) {
        try { new SpreadMakerClient(a[0] + "/cps500", 2000, 5000).makersOf("HLX-STUB-1"); none("makers_500"); }
        catch (Throwable t) { out("makers_500", t); }
    }
}
"""

HARNESS_DECISION2 = r"""
import com.helix.decision.client.ApprovalGateClient;
import com.helix.decision.service.IcrCountryReviewService;
import java.lang.reflect.Method;

public class DecisionReads {
""" + HARNESS_OUT + r"""
    public static void main(String[] a) throws Exception {
        try { new ApprovalGateClient(a[0] + "/html403", "APPROVAL").gate("HLX-STUB-1", "APPROVAL"); none("gate_html_403"); }
        catch (Throwable t) { out("gate_html_403", t); }
        Method m = null;
        for (Method x : IcrCountryReviewService.class.getDeclaredMethods()) if (x.getName().equals("resolveProposedExpiry")) m = x;
        try { m.setAccessible(true); m.invoke(null, "21/11/2026", null, null); none("icr_expiry"); }
        catch (java.lang.reflect.InvocationTargetException t) { out("icr_expiry", t.getCause()); }
        catch (Throwable t) { out("icr_expiry", t); }
    }
}
"""

# HumanText on its own (decision-service's classpath); compiles only against a helix-common that has it.
HARNESS_HUMANTEXT = r"""
import com.helix.common.web.HumanText;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

public class HumanTextShapes {
    public static void main(String[] a) {
        Map<String, Object> limits = new LinkedHashMap<>();
        limits.put("sanctioned", 100);
        limits.put("utilised", 50);
        System.out.println("RESULT\tht_list\t-\t" + HumanText.list(List.of("RM", "CREDIT_OFFICER")));
        System.out.println("RESULT\tht_sorted\t-\t" + HumanText.sorted(Set.of("TREASURY_OPS", "MARKET_DATA")));
        System.out.println("RESULT\tht_pairs\t-\t" + HumanText.pairs(limits));
        System.out.println("RESULT\tht_empty\t-\t" + HumanText.list(List.of()));
        Map<String, Object> vars = new LinkedHashMap<>();
        vars.put("counterpartyName", "Acme");
        vars.put("limits", limits);
        System.out.println("RESULT\tht_lines\t-\t" + HumanText.lines(vars).replace("\n", " | "));
    }
}
"""

JAR_SETS = {
    "counterparty": ("counterparty-service", "CounterpartyFetch", HARNESS_COUNTERPARTY),
    "origination": ("origination-service", "OriginationFetch", HARNESS_ORIGINATION2),
    "risk": ("risk-service", "RiskReads", HARNESS_RISK),
    "workflow": ("workflow-service", "WorkflowReads", HARNESS_WORKFLOW),
    "decision": ("decision-service", "DecisionReads", HARNESS_DECISION2),
}

port2 = _free_port()
server2 = http.server.ThreadingHTTPServer(("127.0.0.1", port2), Stub2)
threading.Thread(target=server2.serve_forever, daemon=True).start()
base2 = f"http://127.0.0.1:{port2}"
work2 = tempfile.mkdtemp(prefix="hrt-f-")
res = {}
try:
    Path(work2, "logback.xml").write_text(LOGBACK)
    for key, (svc, name, source) in JAR_SETS.items():
        jar = JAR_ROOT / svc / "target" / f"{svc}.jar"
        check(f"{svc} jar is built (the client harness runs its classes)", jar.exists(), str(jar))
        if not jar.exists():
            continue
        cp = unpack(jar, f"{work2}/{key}")
        r, log, rc = run_harness(cp, work2, name, source, [base2])
        check(f"the {key} harness ran", bool(r), f"rc={rc} {log[-600:]}")
        res.update(r)
        if key == "decision":
            r, log, rc = run_harness(cp, work2, "HumanTextShapes", HARNESS_HUMANTEXT, [])
            check("the HumanText harness ran (helix-common has HumanText)", bool(r), f"rc={rc} {log[-400:]}")
            res.update(r)
        shutil.rmtree(f"{work2}/{key}", ignore_errors=True)
finally:
    server2.shutdown()
    shutil.rmtree(work2, ignore_errors=True)


def got(k):
    return res.get(k, ("", ""))


stc, m = got("crm_403")
check("a CRM live fetch refused 403 reads '…: 403 Forbidden — <the vendor's message> (code …)'",
      stc == "502" and m == "CRM live fetch failed for S-1: 403 Forbidden — The API key lacks the profile scope "
                            "(code scope_missing)", f"{stc} {m}")
stc, m = got("md_500")
check("a market-data live fetch failing 500 quotes the vendor's FastAPI detail, not its body",
      stc == "502" and m == "Market-data live fetch failed for TCS: 500 Internal Server Error — quote engine is down",
      f"{stc} {m}")
stc, m = got("tpl_404")
check("a config-service 404 for the projection template names the deal's selector and the remedy",
      stc == "409" and m.startswith("No projection template is configured for jurisdiction IN-RBI, sector SERVICES, "
                                    "segment MID_CORPORATE — author an ACTIVE PROJECTION_TEMPLATE")
      and m.endswith("(config-service: No ACTIVE PROJECTION_TEMPLATE matches)"), f"{stc} {m}")
stc, m = got("structure_500")
check("the rating-modifier structure read quotes origination's own message",
      stc == "502" and m.startswith("origination-service unavailable for the deal structure (500 Internal Server "
                                    "Error — Structure store unavailable)") and clean(m), f"{stc} {m}")
stc, m = got("autoscoring_422")
check("an Auto-scoring refusal in FastAPI's validation shape reads 'case.documents: field required'",
      stc == "422" and m.startswith("Auto-scoring refused the answers request (422): case.documents: field required")
      and "{" not in m, f"{stc} {m}")
stc, m = got("makers_500")
check("the workflow engine's spread-maker read quotes origination's own message",
      stc == "Unverifiable" and m == "origination-service could not list the spread versions of HLX-STUB-1 "
                                     "(500 Internal Server Error — Structure store unavailable)", f"{stc} {m}")
stc, m = got("gate_html_403")
check("a workflow-engine 403 with an HTML page keeps its status and reads '403 Forbidden', no markup",
      stc == "403" and m == "Workflow engine refused to read the approval gate on APPROVAL for HLX-STUB-1: "
                            "403 Forbidden", f"{stc} {m}")
stc, m = got("icr_expiry")
check("a malformed ICR expiry is 400 'must be a calendar date written YYYY-MM-DD … got '21/11/2026''",
      stc == "400" and m == "The proposed expiry date must be a calendar date written YYYY-MM-DD (for example "
                            "2027-03-31) — got '21/11/2026'", f"{stc} {m}")
check("HumanText.list joins a list in order", got("ht_list")[1] == "RM, CREDIT_OFFICER", str(got("ht_list")))
check("HumanText.sorted joins a set alphabetically", got("ht_sorted")[1] == "MARKET_DATA, TREASURY_OPS",
      str(got("ht_sorted")))
check("HumanText.pairs reads a map as 'Key value' pairs", got("ht_pairs")[1] == "Sanctioned 100, Utilised 50",
      str(got("ht_pairs")))
check("HumanText.list of nothing is 'none'", got("ht_empty")[1] == "none", str(got("ht_empty")))
check("HumanText.lines is one 'Label: value' line per variable",
      got("ht_lines")[1] == "Counterparty name: Acme | Limits: Sanctioned 100, Utilised 50", str(got("ht_lines")))

# ============================================== G. role / grade / value lists (live, then built jars)
print("\n== G. Role, grade and value lists read 'A, B' — sign-off gates, PD / DOA problems, upstream 404s ==")

# G1. The Rule Packs sign-off gate: the readiness GET the screen calls, for a persona who may not sign.
# It printed 'needs one of [POLICY_APPROVER], has [BOARD_COMMITTEE, CAD_OPS, …]' on the GateButton.
st, drafts = call("GET", "/config/api/rulepacks/drafts", actor=None)
pid = drafts[0].get("id") if st == 200 and isinstance(drafts, list) and drafts else None
if pid is None:
    st, hist = call("GET", "/config/api/rulepacks/history?jurisdiction=IN-RBI&type=DOA_MATRIX", actor=None)
    pid = hist[0].get("id") if st == 200 and isinstance(hist, list) and hist else 1
st, rd = call("GET", f"/config/api/rulepacks/{pid}/readiness", actor="rm.user")
rd = must(st, rd, f"rule-pack {pid} readiness for rm.user")
pol = " | ".join((rd.get("policy") or {}).get("reasons") or [])
mrk = " | ".join((rd.get("modelRisk") or {}).get("reasons") or [])
check("the policy sign-off reason for an RM reads '(needs one of POLICY_APPROVER; has RM)'",
      "(needs one of POLICY_APPROVER; has RM)" in pol and "[" not in pol, pol)
check("  ...and the model-risk reason '(needs one of MODEL_RISK; has RM)'",
      "(needs one of MODEL_RISK; has RM)" in mrk and "[" not in mrk, mrk)
st, rd2 = call("GET", f"/config/api/rulepacks/{pid}/readiness", actor="demo.user")
reasons = ((rd2 or {}).get("policy") or {}).get("reasons", []) + ((rd2 or {}).get("modelRisk") or {}).get("reasons", []) \
    if st == 200 and isinstance(rd2, dict) else []
check("  ...and a many-role persona's reasons (demo.user) list its roles joined, sorted, with no [..]",
      bool(reasons) and any("(needs one of POLICY_APPROVER; has " in r for r in reasons)
      and all("[" not in r and clean(r) for r in reasons), " | ".join(reasons)[:400])
ladder = rd.get("ladder") or ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
ladder_text = ", ".join(ladder)

# G2. PD calibration. The status read the RATING_PD_MAP tab shows, then a refused hand draft (400: nothing is
# written) carrying four problems — it read 'missing grade(s) [CC] — … ladder [AAA, AA, …]'.
st, pds = call("GET", "/config/api/rulepacks/pd-calibration/status?jurisdiction=IN-RBI", actor=None)
check("the PD-calibration status read answers, and any problem it lists carries no [..] or JSON",
      st == 200 and isinstance(pds, dict) and all("[" not in x and clean(x) for x in pds.get("problems") or []),
      f"{st} {pds}")
pd_payload, prev = {}, 0.0002
for g in ladder:
    prev = 1.0 if g == "D" else min(0.9, prev * 2.5)
    pd_payload[g] = round(prev, 6)
pd_payload.pop("CC", None)
pd_payload["AAA+"] = 0.0001
pd_payload["BB"] = [0.01]
pd_payload["B"] = "0.035"
st, b = call("POST", "/config/api/rulepacks",
             {"jurisdiction": f"HRT-{NONCE}"[:20], "type": "RATING_PD_MAP", "payload": pd_payload,
              "rationale": "readable-text probe (refused: nothing is drafted)"}, actor="e2e.hrt")
m = msg(b)
check("a malformed RATING_PD_MAP draft is refused 400 (nothing drafted)", st == 400, f"{st} {m}")
check("  ...a missing grade reads 'missing grade(s) CC — … the ladder (AAA, AA, …, D)'",
      f"missing grade(s) CC — a RATING_PD_MAP must price every grade of the ladder ({ladder_text})" in m, m)
check("  ...an unknown key reads 'unknown key(s) AAA+ — not grades of the ladder (…)'",
      f"unknown key(s) AAA+ — not grades of the ladder ({ladder_text})" in m, m)
check("  ...a list PD reads 'got a list (0.01)' and a text PD \"got '0.035' (text)\" — never a toString",
      "grade BB: PD must be a number, got a list (0.01)" in m and "grade B: PD must be a number, got '0.035' (text)" in m,
      m)
check("  ...and nothing in the refusal reads [..] or JSON", "[" not in m and clean(m) and '"' not in m, m)

# G3. The DOA_MATRIX dry-run (no write, no actor): it read 'not an Authorities value [ANALYST, …]' and
# 'min_grade "ZZ" is not a grade of the ladder [AAA, …]', and 'got null' for an absent committee flag.
st, dv = call("POST", "/config/api/rulepacks/doa-matrix/validate",
              {"currency": "INR", "levels": [
                  {"max_amount": 10_000_000, "min_grade": "ZZ", "authority": "SUPER_APPROVER"},
                  {"max_amount": 1e300, "min_grade": "D", "authority": "BOARD_COMMITTEE"}]}, actor=None)
probs = (dv or {}).get("problems") or [] if st == 200 and isinstance(dv, dict) else []
joined = " | ".join(probs)
check("the DOA_MATRIX dry-run lists an unknown authority's alternatives joined, sorted: '(ANALYST, BOARD_COMMITTEE, …)'",
      re.search(r"unknown authority 'SUPER_APPROVER' — not an Authorities value \(ANALYST, BOARD_COMMITTEE, [A-Z_, ]+\)",
                joined) is not None, joined[:500])
check("  ...an off-ladder min_grade as \"'ZZ' (text) is not a grade of the ladder (AAA, …)\"",
      re.search(r"min_grade 'ZZ' \(text\) is not a grade of the ladder \(AAA, AA, A, [A-Z, ]+\)", joined) is not None,
      joined[:500])
check("  ...an absent committee flag as 'got nothing', and no problem reads [..], \"null\" or JSON",
      "(got nothing)" in joined and bool(probs) and all("[" not in x and "got null" not in x and clean(x) for x in probs),
      joined[:500])

# G4. An application no service holds, through decision (read-only): it was 502 'origination-service unavailable:
# 404 Not Found — No application: …' although origination answered.
ghost = f"HLX-HRT-{NONCE}"
st, b = call("GET", f"/decision/api/cps/{ghost}/config?facilityRef=FAC-1", actor=None)
check("an unknown application through decision is 404 'origination-service has no application …', not 502",
      st == 404 and msg(b) == f"origination-service has no application {ghost}", f"{st} {msg(b)}")

# G5. The refusals no read reaches, through their own classes (built jars; no service is touched).
HARNESS_CONFIG_TEXT = r"""
import com.helix.common.ingest.Canonical;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import com.helix.config.service.CpConfigValidator;
import com.helix.config.service.GovernanceControlAuthority;
import com.helix.config.service.PdCalibrationValidator;
import com.helix.config.service.TemplateFormulaValidator;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.*;

public class ConfigText {
""" + HARNESS_OUT + r"""
    static void val(String k, Object v) {
        System.out.println("RESULT\t" + k + "\t-\t" + String.valueOf(v).replace('\n', ' ').replace('\t', ' '));
    }
    public static void main(String[] a) throws Exception {
        MasterRecord grant = new MasterRecord();
        grant.setMasterType("ACTOR_ROLE"); grant.setRecordKey("hrt.maker"); grant.setStatus("ACTIVE");
        grant.setPayload(new LinkedHashMap<>(Map.of("roles", List.of("RM"))));
        MasterRecordRepository repo = (MasterRecordRepository) Proxy.newProxyInstance(
                MasterRecordRepository.class.getClassLoader(), new Class<?>[]{MasterRecordRepository.class},
                (px, m, args) -> {
                    if (m.getName().equals("findByMasterTypeAndStatusOrderByRecordKeyAsc")) return List.of(grant);
                    if (m.getName().equals("hashCode")) return 1;
                    if (m.getName().equals("equals")) return false;
                    if (m.getName().equals("toString")) return "stub-repo";
                    if (m.getReturnType() == Optional.class) return Optional.empty();
                    if (List.class.isAssignableFrom(m.getReturnType())) return List.of();
                    return null;
                });
        MasterRecord pending = new MasterRecord();
        pending.setMasterType("ACTION_ROLE"); pending.setRecordKey("hrt-action"); pending.setVersion(2);
        pending.setMaker("hrt.maker"); pending.setStatus("PENDING_APPROVAL");
        try { new GovernanceControlAuthority(repo).requireApprovableMaker(pending); none("gca_maker"); }
        catch (Throwable t) { out("gca_maker", t); }

        PdCalibrationValidator v = new PdCalibrationValidator(null);
        List<Canonical.PdCalibration.Grade> grades = List.of(new Canonical.PdCalibration.Grade("AAA", 0.0003, null),
                new Canonical.PdCalibration.Grade("CCC", null, null));
        Canonical.PdCalibration src = new Canonical.PdCalibration("CORP_V1", "MCFG-hrt", 1, "rh", "ch", "published",
                false, null, null, true, grades, List.of(), "a", "b", "2026-01-01", null);
        Canonical.PdCalibration none = new Canonical.PdCalibration("SME_V1", "MCFG-hrt2", 1, "rh", "ch", "published",
                false, null, null, false, List.of(), List.of(), "a", "b", "2026-01-01", null);
        val("pd_source", String.join(" | ", v.sourceProblems(src)));
        val("pd_source_empty", String.join(" | ", v.sourceProblems(none)));
        Map<String, String> gm = new LinkedHashMap<>();
        gm.put("AAA", "AAA"); gm.put("AA", "ZZZ"); gm.put("NR", "AAA");
        val("pd_gradeMap", String.join(" | ", v.gradeMapProblems(gm, src)));

        Method ov = CpConfigValidator.class.getDeclaredMethod("overlapText", Set.class, Set.class);
        ov.setAccessible(true);
        val("cp_overlap", ov.invoke(null, new TreeSet<>(Set.of("SME", "CORPORATE")), new TreeSet<>(Set.of("FI", "SME", "CORPORATE"))));

        Map<String, Object> tpl = new LinkedHashMap<>();
        tpl.put("templateKey", "HRT_CYCLE");
        tpl.put("extraDerivedLines", List.of(Map.of("key", "HRT_A", "formula", "HRT_B + 1"),
                Map.of("key", "HRT_B", "formula", "HRT_A + 1")));
        try { new TemplateFormulaValidator().validate("FINANCIAL_TEMPLATE", "HRT_CYCLE", tpl); none("tpl_cycle"); }
        catch (Throwable t) { out("tpl_cycle", t); }
    }
}
"""

HARNESS_COUNTERPARTY_TEXT = r"""
import com.helix.counterparty.dto.ExternalRatingDtos.RawExternalRatingPayload;
import com.helix.counterparty.service.ExternalRatingConnector;
import java.util.Map;

public class CounterpartyText {
    public static void main(String[] a) {
        RawExternalRatingPayload raw = new RawExternalRatingPayload("SP", "S&P", "Acme", "S-1", "BBB", "SECTOR",
                null, null, null, null, "2026-01-01", true, "2026-01-01T00:00:00Z", Map.of());
        System.out.println("RESULT\trating_scope\t-\t" + String.join(" | ", new ExternalRatingConnector().validate(raw)));
    }
}
"""

HARNESS_RISK_TEXT = r"""
import com.helix.risk.service.RatingModifierEngine;
import java.lang.reflect.Method;
import java.util.List;
import java.util.Map;

public class RiskText {
""" + HARNESS_OUT + r"""
    public static void main(String[] a) throws Exception {
        Method th = RatingModifierEngine.class.getDeclaredMethod("thresholds", Object.class);
        th.setAccessible(true);
        try { th.invoke(new RatingModifierEngine(), List.of(Map.of("notches", 1))); none("rung"); }
        catch (java.lang.reflect.InvocationTargetException t) { out("rung", t.getCause()); }
        catch (Throwable t) { out("rung", t); }
    }
}
"""

# The copilot's book answers against a private portfolio stub: a mixed-currency book (INR, AED, USD), a
# single-currency one, and one whose exposure list cannot be read — the ECL / book-summary handlers are
# invoked directly (no audit, no governance read), so the text is the handler's own.
BOOK_MIXED = {"exposureCount": 5, "totalEad": 1.0e10, "totalRwa": 5.0e9, "totalReportedProvision": 9.0e8,
              "byStage": {"STAGE_1": 3, "STAGE_2": 1, "STAGE_3": 1},
              "provisionByStage": {"STAGE_1": 3.0e8, "STAGE_2": 1.0e8, "STAGE_3": 5.0e8}, "openSignals": 0}
EXPOSURES_MIXED = [{"applicationReference": "HLX-S1-INR", "currency": "INR", "stage": "STAGE_1"},
                   {"applicationReference": "HLX-S1-AED", "currency": "AED", "stage": "STAGE_1"},
                   {"applicationReference": "HLX-S1-USD", "currency": "USD", "stage": "STAGE_1"},
                   {"applicationReference": "HLX-S2-AED", "currency": "AED", "stage": "STAGE_2"},
                   {"applicationReference": "HLX-S3-INR", "currency": "INR", "stage": "STAGE_3"}]
BOOK_SINGLE = {"exposureCount": 2, "totalEad": 4.0e9, "totalRwa": 2.0e9, "totalReportedProvision": 2.5e9,
               "byStage": {"STAGE_1": 2}, "provisionByStage": {"STAGE_1": 2.5e9}, "openSignals": 0}
EXPOSURES_SINGLE = [{"applicationReference": "HLX-A", "currency": "INR", "stage": "STAGE_1"},
                    {"applicationReference": "HLX-B", "currency": "INR", "stage": "STAGE_1"}]
BOOK_CONVERTED = {"exposureCount": 5, "totalEad": 1.5e10, "totalRwa": 7.0e9, "totalReportedProvision": 1.2e9,
                  "byStage": {"STAGE_1": 3, "STAGE_2": 1, "STAGE_3": 1},
                  "provisionByStage": {"STAGE_1": 4.0e8, "STAGE_2": 3.0e8, "STAGE_3": 5.0e8}, "openSignals": 0,
                  "reportingCurrency": "INR", "totalsCurrency": "INR", "basis": "FX_CONVERTED",
                  "exposureCountByCurrency": {"AED": 2, "INR": 2, "USD": 1},
                  "fxSnapshot": {"snapshotVersion": 3, "ratesUsed": {"AED": 22.8, "USD": 83.0}, "missingRates": []},
                  "warnings": []}
BOOK_UNAVAILABLE = dict(BOOK_CONVERTED, basis="FX_UNAVAILABLE", reportingCurrency="CHF", totalsCurrency="CHF",
                        totalEad=None, totalRwa=None, totalReportedProvision=None,
                        provisionByStage={"STAGE_1": None, "STAGE_2": None, "STAGE_3": None},
                        fxSnapshot={"snapshotVersion": 3, "ratesUsed": {}, "missingRates": ["AED", "INR", "USD"]})
COMP_CONVERTED = {"exposureCount": 5, "totalEad": 1.5e10, "bySegment": {"MID_CORPORATE": 1.5e10},
                  "byGrade": {"A": 1.0e10, "BBB": 5.0e9}, "byJurisdiction": {"AE-CBUAE": 6.0e9, "IN-RBI": 9.0e9},
                  "basis": "FX_CONVERTED", "totalsCurrency": "INR", "reportingCurrency": "INR",
                  "exposureCountByCurrency": {"AED": 2, "INR": 2, "USD": 1}, "fxSnapshot": {"snapshotVersion": 3}}
COMP_UNAVAILABLE = dict(COMP_CONVERTED, basis="FX_UNAVAILABLE", totalEad=None,
                        byGrade={"A": None, "BBB": None}, bySegment={"MID_CORPORATE": None},
                        byJurisdiction={"AE-CBUAE": None, "IN-RBI": None},
                        fxSnapshot={"snapshotVersion": 3, "missingRates": ["USD"]})
BOOK_ROUTES = {
    "/converted/api/portfolio/summary": (200, BOOK_CONVERTED),
    "/converted/api/portfolio/exposures": (200, EXPOSURES_MIXED),
    "/converted/api/portfolio/concentration": (200, {"breaches": []}),
    "/converted/api/mis/composition": (200, COMP_CONVERTED),
    "/unavailable/api/portfolio/summary": (200, BOOK_UNAVAILABLE),
    "/unavailable/api/portfolio/exposures": (200, EXPOSURES_MIXED),
    "/unavailable/api/portfolio/concentration": (200, {"breaches": []}),
    "/unavailable/api/mis/composition": (200, COMP_UNAVAILABLE),
    "/mixed/api/portfolio/summary": (200, BOOK_MIXED),
    "/mixed/api/portfolio/exposures": (200, EXPOSURES_MIXED),
    "/mixed/api/portfolio/exposures/HLX-S1-AED": (200, {"applicationReference": "HLX-S1-AED", "currency": "AED"}),
    "/mixed/api/portfolio/exposures/HLX-S1-AED/ecl/latest": (200, {
        "stage": "STAGE_1", "ecl": 188000.0, "iracProvision": 0.0, "reportedProvision": 188000.0,
        "reportedProvisionPolicy": "ecl"}),
    "/mixed/api/portfolio/concentration": (200, {"breaches": []}),
    "/single/api/portfolio/summary": (200, BOOK_SINGLE),
    "/single/api/portfolio/exposures": (200, EXPOSURES_SINGLE),
    "/broken/api/portfolio/summary": (200, BOOK_MIXED),
    "/broken/api/portfolio/exposures": (500, {"status": 500, "error": "Internal Server Error", "message": "down"}),
}


class BookStub(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        code, body = BOOK_ROUTES.get(self.path.split("?")[0], (404, {"status": 404, "message": "no route"}))
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


HARNESS_COPILOT_TEXT = r"""
import com.helix.copilot.client.BookCurrencyReads;
import com.helix.copilot.client.CopilotUpstreamClient;
import com.helix.copilot.service.CopilotService;
import java.lang.reflect.Method;

public class CopilotText {
    static CopilotService svc(String b) {
        return new CopilotService(new CopilotUpstreamClient(b, b, b, b, b, b, b, b), new BookCurrencyReads(b), null, null, null);
    }
    static String text(Object composed) throws Exception {
        Method t = composed.getClass().getDeclaredMethod("text");
        t.setAccessible(true);
        return String.valueOf(t.invoke(composed));
    }
    public static void main(String[] a) throws Exception {
        Method ecl = CopilotService.class.getDeclaredMethod("ecl", String.class);
        Method book = CopilotService.class.getDeclaredMethod("portfolio");
        Method exposure = CopilotService.class.getDeclaredMethod("portfolioExposure");
        ecl.setAccessible(true);
        book.setAccessible(true);
        exposure.setAccessible(true);
        CopilotService mixed = svc(a[0] + "/mixed"), single = svc(a[0] + "/single"), broken = svc(a[0] + "/broken");
        System.out.println("RESULT\tcop_mixed\t-\t" + text(ecl.invoke(mixed, (Object) null)));
        System.out.println("RESULT\tcop_deal\t-\t" + text(ecl.invoke(mixed, "HLX-S1-AED")));
        System.out.println("RESULT\tcop_book\t-\t" + text(book.invoke(mixed)));
        System.out.println("RESULT\tcop_single\t-\t" + text(ecl.invoke(single, (Object) null)));
        System.out.println("RESULT\tcop_broken\t-\t" + text(ecl.invoke(broken, (Object) null)));
        CopilotService conv = svc(a[0] + "/converted"), unav = svc(a[0] + "/unavailable");
        System.out.println("RESULT\tcop_conv_ecl\t-\t" + text(ecl.invoke(conv, (Object) null)));
        System.out.println("RESULT\tcop_conv_book\t-\t" + text(book.invoke(conv)));
        System.out.println("RESULT\tcop_conv_exp\t-\t" + text(exposure.invoke(conv)));
        System.out.println("RESULT\tcop_unav_ecl\t-\t" + text(ecl.invoke(unav, (Object) null)));
        System.out.println("RESULT\tcop_unav_book\t-\t" + text(book.invoke(unav)));
        System.out.println("RESULT\tcop_unav_exp\t-\t" + text(exposure.invoke(unav)));
    }
}
"""

G_SETS = {
    "copilot": ("copilot-service", "CopilotText", HARNESS_COPILOT_TEXT),
    "config": ("config-service", "ConfigText", HARNESS_CONFIG_TEXT),
    "counterparty": ("counterparty-service", "CounterpartyText", HARNESS_COUNTERPARTY_TEXT),
    "risk": ("risk-service", "RiskText", HARNESS_RISK_TEXT),
}
work3 = tempfile.mkdtemp(prefix="hrt-g-")
gres = {}
port3 = _free_port()
server3 = http.server.ThreadingHTTPServer(("127.0.0.1", port3), BookStub)
threading.Thread(target=server3.serve_forever, daemon=True).start()
try:
    Path(work3, "logback.xml").write_text(LOGBACK)
    for key, (svc, name, source) in G_SETS.items():
        jar = JAR_ROOT / svc / "target" / f"{svc}.jar"
        check(f"{svc} jar is built (the G harness runs its classes)", jar.exists(), str(jar))
        if not jar.exists():
            continue
        cp = unpack(jar, f"{work3}/{key}")
        r, log, rc = run_harness(cp, work3, name, source, [f"http://127.0.0.1:{port3}"])
        check(f"the G {key} harness ran", bool(r), f"rc={rc} {log[-600:]}")
        gres.update(r)
        shutil.rmtree(f"{work3}/{key}", ignore_errors=True)
finally:
    server3.shutdown()
    shutil.rmtree(work3, ignore_errors=True)


def gg(k):
    return gres.get(k, ("", ""))


m = gg("cop_mixed")[1]
check("copilot: a mixed INR / AED / USD book's provision is never one figure — counts per currency, a "
      "single-currency stage in its own currency",
      m == "Book provision is not quoted as one figure: the 5 exposures are in AED (2), INR (2) and USD (1), and "
           "portfolio-service adds their provisions without FX conversion. Staging: Stage 1 3 exposures (AED 1, "
           "INR 1, USD 1) · Stage 2 1 exposure, AED 100 Mn (all AED) · Stage 3 1 exposure, ₹50 Cr (all INR).", m)
m = gg("cop_deal")[1]
check("copilot: an AED deal's ECL reads 'AED 188,000', never '₹1.88 L'",
      m == "HLX-S1-AED: stage STAGE_1, ECL AED 188,000, IRAC AED 0, reported AED 188,000 (ecl).", m)
m = gg("cop_book")[1]
check("copilot: the mixed book's summary quotes no EAD / RWA / provision total",
      m == "Book: 5 exposures. EAD, RWA and provision are not quoted as one figure each: the 5 exposures are in "
           "AED (2), INR (2) and USD (1), and portfolio-service adds them without FX conversion. No concentration "
           "limit breaches.", m)
m = gg("cop_single")[1]
check("copilot: a single-currency (INR) book's provision is quoted, in rupees, stage by stage",
      m == "Book provision ₹250 Cr across 2 exposures (all INR); staging: Stage 1 2 exposures, ₹250 Cr.", m)
m = gg("cop_conv_ecl")[1]
check("copilot: an FX_CONVERTED book's provision is quoted as the stated INR figure and names the conversion",
      m == "Book provision ₹120 Cr across 5 exposures (AED (2), INR (2) and USD (1), converted into INR at "
           "limit-service's governed FX (rate snapshot v3)); staging: Stage 1 3 exposures, ₹40 Cr · Stage 2 1 "
           "exposure, ₹30 Cr · Stage 3 1 exposure, ₹50 Cr.", m)
m = gg("cop_conv_book")[1]
check("copilot: an FX_CONVERTED book summary quotes the converted EAD / RWA / provision, labelled",
      m == "Book: 5 exposures (AED (2), INR (2) and USD (1), converted into INR at limit-service's governed FX "
           "(rate snapshot v3)), total EAD ₹1,500 Cr, RWA ₹700 Cr, provision ₹120 Cr. No concentration limit "
           "breaches.", m)
m = gg("cop_conv_exp")[1]
check("copilot: the MIS composition answer quotes the stated INR figures with their basis",
      m.startswith("Book exposure: total EAD ₹1,500 Cr across 5 exposure(s) (AED (2), INR (2) and USD (1), "
                   "converted into INR at limit-service's governed FX (rate snapshot v3)).")
      and "By jurisdiction: IN-RBI ₹900 Cr, AE-CBUAE ₹600 Cr." in m, m)
m = gg("cop_unav_ecl")[1]
check("copilot: an FX_UNAVAILABLE book's provision is not one figure; the missing rates are named, never ₹0",
      m.startswith("Book provision is not quoted as one figure: the 5 exposures are in AED (2), INR (2) and USD (1), "
                   "and limit-service's governed FX has no rate converting AED, INR, USD into CHF")
      and "₹0" not in m and "CHF 0" not in m, m)
m = gg("cop_unav_book")[1]
check("copilot: an FX_UNAVAILABLE book summary quotes no total and says why",
      m.startswith("Book: 5 exposures. EAD, RWA and provision are not quoted as one figure each: the 5 exposures "
                   "are in AED (2), INR (2) and USD (1), and limit-service's governed FX has no rate converting")
      and "₹" not in m, m)
m = gg("cop_unav_exp")[1]
check("copilot: an FX_UNAVAILABLE composition reads 'not stated', never '₹0'",
      m.startswith("Book exposure: total EAD not stated as one figure across 5 exposure(s)")
      and "₹0" not in m and "not stated" in m, m)
m = gg("cop_broken")[1]
check("copilot: with the exposure list unreadable, no amount is attributed to a currency (counts only)",
      m == "Book provision is not quoted as one figure: the currency of each of the 5 exposures could not be read "
           "from the exposure list, and portfolio-service adds their provisions without FX conversion. Staging: "
           "Stage 1 3 exposures · Stage 2 1 exposure · Stage 3 1 exposure.", m)
stc, m = gg("gca_maker")
check("a governance-control approval whose maker lacks the role is 409 'holds none of ACCESS_ADMIN (holds RM)'",
      stc == "409" and "its maker 'hrt.maker' holds none of ACCESS_ADMIN (holds RM)" in m and "[" not in m, f"{stc} {m}")
m = gg("pd_source")[1]
check("an Auto-scoring revision with a PD-less grade reads 'publishes no PD for grade(s) CCC'",
      "CORP_V1 r1 publishes no PD for grade(s) CCC — " in m and "[" not in m, m)
m = gg("pd_source_empty")[1]
check("  ...and an empty scale 'publishes no PD for the whole scale' (it read '[the whole scale]')",
      "SME_V1 r1 publishes no PD for the whole scale — " in m and "[" not in m, m)
m = gg("pd_gradeMap")[1]
check("a partial grade map lists the missing and unknown grades and the source's own, joined in ladder order",
      "gradeMap is missing CPS grade(s) A, BBB, BB, B, CCC, CC, C, D — the map must be total over the ladder "
      "(AAA, AA, A, BBB, BB, B, CCC, CC, C, D)" in m and "gradeMap has unknown CPS grade(s) NR" in m
      and "(its grades are AAA, CCC)" in m and "[" not in m, m)
m = gg("cp_overlap")[1]
check("a CP config duplicate names the overlapping counterparty types 'CORPORATE, SME'",
      m == "counterparty type(s) CORPORATE, SME", m)
stc, m = gg("tpl_cycle")
check("a template whose derived lines form a cycle names them joined: 'extraDerivedLines HRT_A, HRT_B form …'",
      stc == "400" and re.search(r"extraDerivedLines HRT_[AB], HRT_[AB] form a circular dependency", m) is not None
      and "extraDerivedLines [" not in m, f"{stc} {m}")
m = gg("rating_scope")[1]
check("an unsupported external rating scope lists the supported ones 'ISSUER, ISSUE'",
      "unsupported ratingScope 'SECTOR' — must be one of ISSUER, ISSUE" in m and "[" not in m, m)
stc, m = gg("rung")
check("a rating-modifier coverage rung with no minCoverage quotes the rung as 'Notches 1', not '{notches=1}'",
      stc == "409" and "carries no usable minCoverage (Notches 1)" in m and "{" not in m, f"{stc} {m}")

# G6. Source guards for the sweep sites no read or harness reaches (each needs a write, a module run or a
# policy in force): the user-facing text must join its collection with HumanText, never print it raw.
SOURCE_GUARDS = [
    ("origination-service/src/main/java/com/helix/origination/service/ScfService.java",
     ".formatted(p.getProgramType(), HumanText.list(allowed))", ".formatted(p.getProgramType(), allowed)",
     "SCF eligibility: 'allowed: A, B'"),
    ("origination-service/src/main/java/com/helix/origination/service/FinExtractService.java",
     'formatted(meta.get("periodKey"), HumanText.list(labels))', 'formatted(meta.get("periodKey"), labels)',
     "FinExtract period-label warning"),
    ("risk-service/src/main/java/com/helix/risk/service/ProjectionDepthService.java",
     "HumanText.list(s.unparsedDeltas())", "t.templateKey(), s.unparsedDeltas())",
     "projection scenario: a non-numeric delta"),
    ("risk-service/src/main/java/com/helix/risk/service/ProjectionDepthService.java",
     "t.templateKey(), HumanText.list(declaredDrivers))", "t.templateKey(), declaredDrivers)",
     "projection scenario: an undeclared driver"),
    ("risk-service/src/main/java/com/helix/risk/service/RatingModifierEngine.java",
     'str(p.get("method"), ""), HumanText.sorted(METHODS))', 'str(p.get("method"), ""), METHODS)',
     "rating-modifier parentSupport.method"),
    ("decision-service/src/main/java/com/helix/decision/service/SrmService.java",
     "refs.size(), HumanText.list(refs))", "refs.size(), refs)", "SRM renewal audit summary"),
    ("counterparty-service/src/main/java/com/helix/counterparty/service/ScreeningIngestionService.java",
     "HumanText.list(h.matchedAttributes())", "prov.sourceReference(), h.matchedAttributes())",
     "screening ingestion rationale (matched fields)"),
    ("counterparty-service/src/main/java/com/helix/counterparty/service/ExternalRatingService.java",
     "HumanText.list(ctx.ladder())", "mapped, ctx.ladder())", "external rating: an off-ladder equivalence"),
    ("config-service/src/main/java/com/helix/config/service/CpConfigValidator.java",
     "HumanText.value(raw)", "declares targetDays '\" + raw", "CP config: a non-integer targetDays"),
]
for rel, needle, old, what in SOURCE_GUARDS:
    src = (ROOT / rel).read_text() if (ROOT / rel).exists() else ""
    check(f"source guard — {what} joins its values with HumanText", needle in src and old not in src, rel)

print(f"\n== human-readable text: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
