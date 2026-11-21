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
  C. COPILOT. The book-provision answer handed the byStage map to the formatter ("{STAGE_1=141, …}").
  D. REFUSAL MESSAGES. AiCamClient / FinExtractClient put the module's whole body in the error, and
     UpstreamClient appended RestClientResponseException.getMessage(), which Spring builds with the
     upstream's JSON body inside. The shared stack's base URLs are Spring properties (changing one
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

Every assertion fails on the code before its change. The java harnesses need the built jars
(decision-, origination-, counterparty-, risk-, workflow-service) — `mvn -DskipTests clean package`
first (helix-common changed).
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
        check("the decision harness ran", {"aicam_422", "aicam_html", "cps_404", "cps_down"} <= set(res),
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
        check("a CPS upstream's 404 reads 'origination-service unavailable: 404 Not Found — <its message>'",
              stc == "502" and "origination-service unavailable: 404 Not Found — Application HLX-STUB-1 not found" in m,
              f"{stc} {m}")
        check("  ...with no ApiError JSON, timestamp or request URL in it",
              clean(m) and "timestamp" not in m and "http://" not in m, m)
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

print(f"\n== human-readable text: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
