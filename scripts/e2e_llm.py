#!/usr/bin/env python3
"""
Governed-LLM proof for the centralised helix.llm.* configuration + LlmClient SPI.

This is self-contained: it spins up a LOCAL mock LLM server and its own small stack of
services (config, counterparty, origination, risk, decision, portfolio, copilot) on ALTERNATE
ports (18100-18900, never the shared stack's), in three modes plus an outage phase:

  * DEFAULT  (helix.llm.provider=none): every wired capability takes the EXISTING deterministic
    path — byte-identical to today — and NOTHING calls the external endpoint (the mock records
    zero calls).

  * CONFIGURED (helix.llm.provider=openai, base-url -> the mock): the SAME capabilities CALL the
    model and use its text, while the AI/advisory governance invariant STILL holds — the
    authoritative rating / pricing / spread figures are byte-identical before/after AI, every
    advisory output stays advisory + human-gated, and the deterministic figures each capability
    promises to leave alone are byte-identical to the DEFAULT-profile baseline. It also RECORDS
    every usable answer into a temp cassette directory (helix.llm.cassette.mode=record).

  * RECORDED (helix.llm.provider=recorded, NO base-url, NO key — KNOWN-DEFECTS D5): a fresh stack
    replays that cassette. The lane is probed first (every service must report REPLAY), the same
    calls run, and the same invariants are re-checked: the model branch runs (AI / capability,
    modelCall=true, llmModel recorded:mock-llm-model), the drafted text is a recorded answer read
    from the cassette file, and every deterministic figure equals the provider=none baseline. Then
    the ledger proves liveness (every call a hit, every row provider=recorded, every capability in
    the DECLARED manifest replayed, zero misses) and a never-recorded prompt is shown to MISS
    (SYSTEM, configured=false, cassette-miss:) — the negative control. The cassette comes from the
    mock, so this proves the MECHANISM only and does not close D5.

Three "boundary" capabilities are asserted directly (doc-intel extract, commentary, copilot) and
then 19 more request capabilities (21 drive blocks: the combined group proposal reuses
group-insights' call, and proposal generation is asserted to make none) across all five
capability-hosting services — 22 request capabilities in all (RECORD_MANIFEST):

  counterparty : screening-rationale · group-identification · ubo-narrative
  origination  : doc-classify · spreading-extract · language-normalise · translation ·
                 doc-checks · collateral-extract · collateral-monitor
  risk         : rag-narrative · macro-narrative · pricing-narrative
  portfolio    : ews-narrative
  decision     : cpt-draft · group-insights · covenant-extract · covenant-certificate ·
                 docgen-clause (proposal generation: asserted to make NO model call)
                 (+ the combined GROUP PROPOSAL, which is not a capability of its own: it embeds
                 group-insights' narrative, so its event and its provenance block must follow that
                 run's observation rather than a constant)

For each the suite proves (a) the model was actually called in CONFIGURED mode (and never in
DEFAULT mode), (b) the model's text landed in the advisory field (or, for label/json capabilities,
the audit is stamped llmDrafted + llmModel), (c) the deterministic outputs the capability promises
to leave alone are byte-identical to the DEFAULT baseline, and (d) the audit trail
(/api/audit/subject) carries llmDrafted=true + llmModel in CONFIGURED mode and NEITHER in DEFAULT.
A mock 5xx (outage) phase confirms every representative capability falls back to deterministic
output with no marker and unchanged figures.

THREE BRANCHES, each asserted on the published flags (ROUND-5-VERIFICATION KD: "flags asserted on
only two of the three branches"):
  * none                    — nothing configured: every llmDrafted false, CPT engine:, SYSTEM events;
  * usable mock             — the model answered: every llmDrafted true, CPT ai:, AI events;
  * configured-but-failing  — a provider IS configured but answers HTTP 500 or an EMPTY reply:
    NormaliseResponse / TranslateResponse / DocCheckResponse / OptimisationResult /
    GroupSuggestionResult.llmDrafted false, RagAssessment and MacroImpactAssessment.llmDrafted false
    read back through their history endpoints, CPT generatedBy engine:cpt-generator with
    CPT_GENERATED SYSTEM — each after proving the provider WAS called, so the false is observed.

DOC-INTEL (5.3.10): a text-LESS document is never sent to a model on any branch (a model drafting
from a file name invents too) and yields the synthetic placeholder contract (model
doc-intel-synthetic, NO_SOURCE_TEXT, null confidences, overallConfidence null). A text-BEARING
statement is read by the content parser on 'none' / failing branches and model-drafted (AI) on the
usable branch.

No gateway, no full regression: this drives the service ports directly and manages only the
PIDs it starts. Run:  python3 scripts/e2e_llm.py
"""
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
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL = 0, 0
PROCS = []          # (name, Popen) started by this script — the only PIDs we ever stop
LOG_DIR = tempfile.mkdtemp(prefix="helix-llm-logs-")

# ---- mock LLM server state -------------------------------------------------------------
MOCK_CALLS = 0
MOCK_FAIL = False       # configured-but-failing, shape 1: the provider answers HTTP 500
MOCK_EMPTY = False      # configured-but-failing, shape 2: the provider answers 200 with EMPTY content
MOCK_LOCK = threading.Lock()
MARKER = "MOCKLLM"          # appears in prose the mock drafts, so we can prove its text is used

# ---- the RECORDED profile (KNOWN-DEFECTS D5, docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md U1) -------
PORTS = {}
CASSETTE_DIR = [None]       # the CONFIGURED phase records into it; the RECORDED phase replays from it
MODE_MODEL = {"configured": "mock-llm-model", "recorded": "recorded:mock-llm-model"}
LLM_SERVICES = ("counterparty", "origination", "risk", "decision", "portfolio", "copilot")
# The REQUEST capability (LlmRequest.capability, the cassette file name, the ledger's capability) per
# owning service. One owner each, so each cassette file has one writer.
CAP_OWNER = {
    "screening-rationale": "counterparty", "group-identification": "counterparty", "ubo-narrative": "counterparty",
    "doc-extract": "origination", "doc-classify": "origination", "spreading-extract": "origination",
    "language-normalise": "origination", "translation": "origination", "doc-checks": "origination",
    "collateral-extract": "origination", "collateral-monitor": "origination",
    "rag-narrative": "risk", "macro-narrative": "risk", "pricing-narrative": "risk",
    "ews-narrative": "portfolio",
    "commentary": "decision", "cpt-draft": "decision", "group-insights": "decision",
    "covenant-extract": "decision", "covenant-certificate": "decision", "docgen-clause": "decision",
    "copilot": "copilot",
}
# DECLARED, never derived from the ledger or the directory (`all()` over an empty set is True): every
# request capability the CONFIGURED phase must have recorded and the RECORDED phase must have replayed.
RECORD_MANIFEST = sorted(CAP_OWNER)
# drive_advisory_caps names a block by what it exercises; the combined group proposal makes its model
# call through group-insights.
REQ_CAP = {"group-proposal": "group-insights"}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def mock_calls():
    with MOCK_LOCK:
        return MOCK_CALLS


def has_marker(s):
    return isinstance(s, str) and MARKER in s


def rnd(x):
    return round(x, 6) if isinstance(x, (int, float)) and not isinstance(x, bool) else x


# ---------------------------------------------------------------- the model "clock" ---------
# What "the model was called" means depends on the profile. Against the mock it is the mock's own
# request counter. On the RECORDED profile no provider exists to count, so it is the usage ledger:
# per (service, capability), (calls, configuredCalls). A replay HIT is a configured call, a miss is a
# call that is not. Both shapes are compared with the same helpers, so the drive code is shared.

LANE = ["mock"]      # "mock" (none / configured profiles) or "recorded"


def ledger_snapshot():
    snap = {}
    for svc in LLM_SERVICES:
        _, s = call(f"http://localhost:{PORTS[svc]}", "GET", "/api/llm/usage/summary")
        for row in (s or {}).get("byCapability") or []:
            snap[(svc, row.get("capability"))] = (int(row.get("calls") or 0), int(row.get("configuredCalls") or 0))
    return snap


def clock():
    return ledger_snapshot() if LANE[0] == "recorded" else mock_calls()


def answered(c0, c1, cap=None):
    """True when a model answer happened between two clock readings (for `cap` when given)."""
    if isinstance(c0, int):
        return c1 > c0
    keys = [(CAP_OWNER[cap], cap)] if cap else set(c0) | set(c1)
    return any(c1.get(k, (0, 0))[1] > c0.get(k, (0, 0))[1] for k in keys)


def cassette(cap):
    p = os.path.join(CASSETTE_DIR[0] or "", f"{cap}.json")
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return None


TOKEN_RE = re.compile(r"<[A-Z]+#\d+>")


def cassette_heads(cap):
    """The opening literal of each recorded answer for `cap`, up to its first reference token — what a
    replayed answer must contain whatever the current run's references are. Read from the FILE, so the
    check is against what was recorded, not against a constant."""
    out = []
    for e in (cassette(cap) or {}).get("entries") or []:
        head = TOKEN_RE.split(e.get("text") or "")[0].strip()[:48]
        if len(head) >= 8:
            out.append(head)
    return out


# ---------------------------------------------------------------- mock LLM ----------------

CAP_RE = re.compile(r"capability=([a-z0-9-]+)")


def _capability_key(system):
    """The wired services embed a 'capability=<key>' marker in their system prompt."""
    m = CAP_RE.search(system or "")
    return m.group(1) if m else None


def _mock_content(cap, user):
    """Domain-accurate reply shape PER capability, so the real service parsers accept it.

    prose  -> f"{MARKER}[<key>] <short echo>"  (proves both marker + key reach the drafted field)
    label  -> a single VALID DocumentType enum token (strictly validated by the service)
    json   -> the exact JSON shape that capability's parser expects, with a MARKER field/value
              somewhere the test can observe downstream.
    """
    snippet = (user or "").strip().replace("\n", " ")
    if cap == "doc-classify":
        # Strictly validated against the DocumentType enum; return a real, distinct label.
        return "FACILITY_DOC"
    if cap == "spreading-extract":
        # Flat lineKey -> value; only ever counted (aiCandidateLines) on the SPREAD_GENERATED audit.
        return json.dumps({"REVENUE": 5_000_000_000, "COGS": 3_200_000_000,
                           "mock_llm_candidate": MARKER + " spreading-extract candidate line"})
    if cap == "collateral-extract":
        # Flat field map; the service wraps each value as {value, confidence}. Includes a marketValue
        # so the human confirm() gate can materialise a collateral, and a MARKER-bearing value.
        return json.dumps({"marketValue": 550_000_000, "valuationDate": "2025-03-31",
                           "valuerName": MARKER + " Valuers LLP", "addressLine": "1 Test Road, Mumbai"})
    if cap == "covenant-extract":
        # metric/operator MUST validate against the fixed taxonomy + operator set.
        return json.dumps({"covenants": [{"metric": "DSCR", "operator": ">=", "threshold": 1.4,
                                          "testFrequency": "QUARTERLY",
                                          "sourceText": MARKER + " DSCR shall be at least 1.40x, tested quarterly"}]})
    if cap == "covenant-certificate":
        # canonical metric (joins to the deterministic parse) + strictly-validated status.
        return json.dumps({"lines": [{"metric": "DSCR",
                                      "reportedLabel": MARKER + " DSCR (borrower reported)",
                                      "reportedValue": 1.85, "reportedStatus": "COMPLIED"}]})
    # prose capabilities
    return "%s[%s] %s" % (MARKER, cap, snippet[:120])


# How the mock wraps its content. "mock" (default): bare, exactly what the parsers expect. "real": the
# SAME content wrapped the way chat models commonly answer (scripts/llm_synthetic_provider.py; scope §8.1).
# It is a synthetic stand-in for a real recording, never a model's output, and a cassette recorded from
# it must say so: origin SYNTHETIC_REAL_SHAPED with REAL_SHAPED_NOTE.
MOCK_SHAPE = [os.environ.get("HELIX_E2E_LLM_SHAPE", "mock")]
REAL_SHAPED_NOTE = ("synthetic:llm_synthetic_provider --shape real — the e2e_llm mock's content wrapped as chat "
                    "models commonly answer: prose gets a lead-in line and a closing caveat; JSON comes inside a "
                    "```json fence after a lead-in sentence; a bare label gets a trailing full stop. "
                    "No model produced any of it.")
JSON_CAPS = {"spreading-extract", "collateral-extract", "covenant-extract", "covenant-certificate", None}


def shape_reply(cap, content):
    if MOCK_SHAPE[0] != "real":
        return content
    if cap == "doc-classify":
        return content + "."
    if cap in JSON_CAPS and content.lstrip().startswith("{"):
        return "Here is the extracted data as JSON:\n\n```json\n" + json.dumps(json.loads(content), indent=2) + "\n```"
    return "Certainly. Here is an advisory draft:\n\n" + content + "\n\nThis draft is advisory and non-binding."


class MockLLMHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        global MOCK_CALLS
        with MOCK_LOCK:
            MOCK_CALLS += 1
            fail = MOCK_FAIL
            empty = MOCK_EMPTY
        raw = self._read_body() or b"{}"
        try:
            body = json.loads(raw.decode())
        except Exception:
            body = {}

        if fail:
            self._send(500, {"error": {"message": "mock LLM injected failure"}})
            return
        if empty:
            # A well-formed reply with nothing in it: the provider "answered", but unusably.
            self._send(200, {"model": "mock-llm-model",
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": ""}}]})
            return

        system, user = self._prompts(body)
        cap = _capability_key(system)
        content = self._content(cap, system, user)
        self._send(200, {
            "model": "mock-llm-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": shape_reply(cap, content)}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        })

    @staticmethod
    def _content(cap, system, user):
        if cap:
            # Route by capability key first (all 20 wired capabilities carry a marker).
            content = _mock_content(cap, user)
        elif "JSON object" in system:
            # doc-extract capability (pre-existing, no capability marker): return a JSON object
            # of fields (advisory suggestion) — preserve today's behaviour exactly.
            content = json.dumps({
                "mock_llm_field": "EXTRACTED-BY-MOCK-LLM",
                "borrower": "Meridian Mock Industries Ltd",
                "reporting_period": "FY2025",
            })
        else:
            # copilot / commentary: prose that echoes the grounded facts (never new figures)
            snippet = (user or "").strip().replace("\n", " ")
            content = f"{MARKER} DRAFT: {snippet[:180]}"
        return content

    def _read_body(self):
        # Spring's SimpleClientHttpRequestFactory streams the request body with
        # Transfer-Encoding: chunked (no Content-Length), so a naive Content-Length
        # read returns nothing — decode chunked bodies too, else the capability marker
        # in the system prompt is never seen and every reply falls back to prose.
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            buf = bytearray()
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                try:
                    size = int(line.strip().split(b";", 1)[0], 16)
                except ValueError:
                    break
                if size == 0:
                    self.rfile.readline()      # consume the trailing CRLF after the last chunk
                    break
                buf.extend(self.rfile.read(size))
                self.rfile.readline()          # consume the CRLF after each chunk
            return bytes(buf)
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length else b""

    @staticmethod
    def _prompts(body):
        # OpenAI-compatible: messages[]. Anthropic: system + messages[].
        system, user = "", ""
        if isinstance(body.get("system"), str):
            system = body["system"]
        for m in body.get("messages", []) or []:
            if m.get("role") == "system":
                system = m.get("content", "")
            elif m.get("role") == "user":
                user = m.get("content", "")
        return system, user

    def _send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def start_mock(port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), MockLLMHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


# ---------------------------------------------------------------- service stack -----------

def free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pick_ports():
    # config, counterparty, origination, risk, decision, portfolio, copilot, mock — one free block
    for base in range(18100, 18900, 20):
        ports = {"config": base + 1, "counterparty": base + 2, "origination": base + 3,
                 "risk": base + 4, "decision": base + 5, "portfolio": base + 6,
                 "copilot": base + 7, "mock": base + 9}
        if all(free(p) for p in ports.values()):
            return ports
    raise RuntimeError("no free alternate port block found")


def start_service(svc, port, data_dir, extra_env):
    jar = os.path.join(ROOT, svc, "target", f"{svc}.jar")
    if not os.path.exists(jar):
        raise RuntimeError(f"missing jar: {jar} (run mvn package first)")
    env = os.environ.copy()
    env["SERVER_PORT"] = str(port)
    env["HELIX_DATA_DIR"] = data_dir
    # The cassette keys bind through config/llm.yml's ${HELIX_LLM_CASSETTE_*} placeholders (relaxed
    # binding would read HELIX_LLM_CASSETTE_MODEL_LABEL as model.label), so load that file whatever the cwd.
    env.setdefault("HELIX_LLM_CONFIG", os.path.join(ROOT, "config", "llm.yml"))
    env.update(extra_env)
    logf = open(os.path.join(LOG_DIR, f"{svc}-{port}.log"), "w")
    p = subprocess.Popen(["java", "-jar", jar], env=env, stdout=logf, stderr=subprocess.STDOUT)
    PROCS.append((f"{svc}:{port}", p))
    return p


def wait_health(port, timeout=150):
    deadline = time.time() + timeout
    url = f"http://localhost:{port}/actuator/health"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                if json.loads(r.read().decode()).get("status") == "UP":
                    return True
        except Exception:
            time.sleep(1)
    return False


def start_stack(ports, llm_env):
    """Start config + the six capability-hosting services with the given LLM env."""
    data_dir = tempfile.mkdtemp(prefix="helix-llm-data-")
    curl = lambda p: f"http://localhost:{ports[p]}"
    inter = {
        "CONFIG_SERVICE_URL": curl("config"),
        "COUNTERPARTY_SERVICE_URL": curl("counterparty"),
        "ORIGINATION_SERVICE_URL": curl("origination"),
        "RISK_SERVICE_URL": curl("risk"),
        "DECISION_SERVICE_URL": curl("decision"),
    }
    start_service("config-service", ports["config"], data_dir, {})
    if not wait_health(ports["config"]):
        raise RuntimeError("config-service did not come up")
    # Every capability-hosting service gets the LLM env AND the inter-service URLs it needs.
    # counterparty ignores the URLs it doesn't consume (config + workflow only); harmless.
    start_service("counterparty-service", ports["counterparty"], data_dir, {**inter, **llm_env})
    start_service("origination-service", ports["origination"], data_dir, {**inter, **llm_env})
    start_service("risk-service", ports["risk"], data_dir, {**inter, **llm_env})
    start_service("decision-service", ports["decision"], data_dir, {**inter, **llm_env})
    start_service("portfolio-service", ports["portfolio"], data_dir, {**inter, **llm_env})
    start_service("copilot-service", ports["copilot"], data_dir, {**inter, **llm_env})
    for name in ("counterparty", "origination", "risk", "decision", "portfolio", "copilot"):
        if not wait_health(ports[name]):
            raise RuntimeError(f"{name}-service did not come up")
    return data_dir


def stop_stack():
    stopped = []
    while PROCS:
        name, p = PROCS.pop()
        try:
            p.terminate()
            stopped.append(p)
        except Exception:
            pass
    time.sleep(2)
    for p in stopped:
        if p.poll() is None:      # still alive — hard-kill (only PIDs we started)
            try:
                p.kill()
            except Exception:
                pass


# ---------------------------------------------------------------- HTTP helper -------------

def call(base, method, path, body=None, actor="test.user"):
    url = base + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        return e.code, (json.loads(txt) if txt else None)


def upload_text(base, ref, filename, text, declared="FINANCIAL_STATEMENT", actor="analyst.user"):
    """multipart/form-data upload of a REAL text document (origination /documents/upload)."""
    b = "----llm" + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="declaredType"\r\n\r\n{declared}\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: text/plain\r\n\r\n").encode() + text.encode() + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"{base}/api/applications/{ref}/documents/upload", data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={b}")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        return e.code, (json.loads(txt) if txt else None)


# A real statement as TEXT: the content parser reads revenue off line 2 and net worth off line 3.
STATEMENT_TEXT = ("Audited Financial Statements FY2025\n"
                  "Revenue from operations: INR 5,000,000,000\n"
                  "Net worth: INR 2,800,000,000\n")


def _q(s):
    return urllib.parse.quote(str(s), safe="")


def audit_events(base, subject_type, subject_id):
    _, arr = call(base, "GET", f"/api/audit/subject?type={_q(subject_type)}&id={_q(subject_id)}")
    return arr if isinstance(arr, list) else []


def audit_event(base, subject_type, subject_id, event_type):
    """Most-recent WHOLE event of this type on a subject (or None) — carries actor/actorType."""
    for e in audit_events(base, subject_type, subject_id):
        if e.get("eventType") == event_type:
            return e
    return None


def audit_detail(base, subject_type, subject_id, event_type):
    """Most-recent (detail, summary) for the given event type on a subject (or (None, None))."""
    e = audit_event(base, subject_type, subject_id, event_type)
    if e is None:
        return None, None
    return (e.get("detail") or {}), (e.get("summary") or "")


# ---------------------------------------------------------------- deal fixture ------------

def _line(v):
    return {"value": v, "sourceDocument": "Meridian_audited_financials_FY24.pdf",
            "sourcePage": "P12", "coordinates": "tbl1", "confidence": 0.97}


def _period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": _line(rev), "COGS": _line(cogs), "OPERATING_EXPENSES": _line(opex),
        "DEPRECIATION": _line(dep), "INTEREST_EXPENSE": _line(intexp), "TAX": _line(tax),
        "TOTAL_ASSETS": _line(ta), "CURRENT_ASSETS": _line(ca), "CASH": _line(cash),
        "CURRENT_LIABILITIES": _line(cl), "SHORT_TERM_DEBT": _line(std), "LONG_TERM_DEBT": _line(ltd),
        "CURRENT_PORTION_LTD": _line(cpltd), "NET_WORTH": _line(nw), "CFO": _line(cfo)}}


def sample_periods():
    return [
        _period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9, 2.8e9, 0.7e9),
        _period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9)]


def setup_deal(orig, risk):
    st, app = call(orig, "POST", "/api/applications", {
        "counterpartyId": 1, "counterpartyRef": "CP-LLM-TEST", "counterpartyName": "Meridian Mock Industries Ltd",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 700_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Capacity expansion",
        "collateralType": "PROPERTY", "collateralValue": 550_000_000, "secured": True}, actor="rm.user")
    assert st == 200, f"app create {st} {app}"
    ref = app["reference"]
    st, doc = call(orig, "POST", f"/api/applications/{ref}/documents",
                   {"fileName": "Meridian_audited_financials_FY24.pdf", "declaredType": None}, actor="analyst.user")
    assert st == 200, f"doc create {st} {doc}"
    doc_id = doc["id"]
    st, _ = call(orig, "POST", f"/api/applications/{ref}/spread", {"periods": sample_periods()}, actor="analyst.user")
    assert st == 200, f"spread {st}"
    call(orig, "POST", f"/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call(risk, "POST", f"/api/risk/{ref}/rate", actor="analyst.user")
    call(risk, "POST", f"/api/risk/{ref}/rating/confirm", actor="credit.officer")
    call(risk, "POST", f"/api/risk/{ref}/capital", actor="credit.ops")
    call(risk, "POST", f"/api/risk/{ref}/pricing", actor="rm.user")
    return ref, doc_id


def text_doc(orig, ref, name):
    """A TEXT-bearing statement on the deal (the only kind a model is ever asked to extract from)."""
    st, d = upload_text(orig, ref, name, STATEMENT_TEXT)
    assert st == 200, f"text upload {st} {d}"
    return d["id"]


def assert_synthetic(tag, ext):
    """The 5.3.10 contract for a text-less document's extraction (U1 / U6 read exactly these fields)."""
    flds = (ext or {}).get("fields") or {}
    check(f"{tag}: text-less doc-intel is SYNTHETIC — model doc-intel-synthetic, NO_SOURCE_TEXT, "
          "overallConfidence null",
          ext is not None and ext.get("model") == "doc-intel-synthetic" and ext.get("synthetic") is True
          and ext.get("sourceStatus") == "NO_SOURCE_TEXT" and ext.get("overallConfidence", "missing") is None,
          str({k: (ext or {}).get(k, "missing") for k in ("model", "synthetic", "sourceStatus", "overallConfidence")}))
    check(f"{tag}: every placeholder field carries confidence/sourcePage/sourceLine null and synthetic true",
          bool(flds) and all(isinstance(c, dict) and c.get("synthetic") is True
                             and all(k in c and c[k] is None for k in ("confidence", "sourcePage", "sourceLine"))
                             for c in flds.values()),
          json.dumps(flds)[:240])


def authoritative(orig, risk, ref):
    _, rs = call(risk, "GET", f"/api/risk/{ref}")
    _, an = call(orig, "GET", f"/api/applications/{ref}/analysis")
    rating = (rs or {}).get("rating") or {}
    pricing = (rs or {}).get("pricing") or {}
    capital = (rs or {}).get("capital") or {}
    dscr = None
    if an and an.get("periods"):
        dscr = (an["periods"][0].get("ratios") or {}).get("DSCR")
    # The figure-of-record tuple (scope §6 item 1 / finding F6: grade alone is too little). Every key
    # is a deterministic engine output; an advisory run that moved any of them would be a D5 violation.
    return {"grade": rating.get("finalGrade"), "pd": rating.get("pd"), "lgd": rating.get("lgd"),
            "ead": rating.get("ead"), "rwa": capital.get("rwa"), "capitalRequired": capital.get("capitalRequired"),
            "rate": pricing.get("recommendedRate"), "raroc": pricing.get("raroc"),
            "expectedLoss": pricing.get("expectedLoss"), "dscr": dscr}


# ---------------------------------------------------------------- setup helpers -----------

def make_counterparty(cpt, suffix, name, reg, pep=False, adverse=False, highrisk=False,
                      sector="STEEL", country="IN"):
    body = {"legalName": name, "registrationNo": reg, "jurisdiction": "IN-RBI",
            "segment": "MID_CORPORATE", "sector": sector, "country": country,
            "presentationCurrency": "INR", "listedEntity": False, "regulatedFi": False,
            "pep": pep, "adverseMedia": adverse, "highRiskJurisdiction": highrisk,
            "complexOwnership": False}
    st, r = call(cpt, "POST", "/api/counterparties", body, actor="rm.user")
    assert st == 200, f"create counterparty {suffix} {st} {r}"
    return r["id"], r["reference"]


def create_light_app(orig, cpref="CP-LIGHT"):
    st, app = call(orig, "POST", "/api/applications", {
        "counterpartyId": 2, "counterpartyRef": cpref, "counterpartyName": "Lumen Light Co Ltd",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 200_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "Working capital",
        "collateralType": "PROPERTY", "collateralValue": 150_000_000, "secured": True}, actor="rm.user")
    assert st == 200, f"light app {st} {app}"
    return app["reference"]


def make_group_with_members(cpt):
    m1, r1 = make_counterparty(cpt, "GM1", "Orion Group Member One Ltd", "U65990MH2017PLC111001", sector="INFRA")
    m2, r2 = make_counterparty(cpt, "GM2", "Orion Group Member Two Ltd", "U65990MH2017PLC111002", sector="INFRA")
    st, g = call(cpt, "POST", "/api/initiation/groups",
                 {"name": "Orion Holdings Group", "groupRmId": "rm.orion", "country": "IN", "multiCountry": False},
                 actor="rm.user")
    assert st == 200, f"create group {st} {g}"
    gid, gref = g["id"], g["reference"]
    call(cpt, "POST", f"/api/initiation/counterparties/{m1}/group/{gid}", actor="rm.user")
    call(cpt, "POST", f"/api/initiation/counterparties/{m2}/group/{gid}", actor="rm.user")
    return gref


# ---------------------------------------------------------------- advisory-capability driver

def drive_advisory_caps(ports, mode, ref, doc_id, baseline):
    """Exercise the advisory capabilities in the given mode: 21 blocks, which make 19 distinct request
    capabilities' model calls (the combined group proposal calls group-insights; proposal generation
    is asserted to make NO call). run_configured adds the three boundary capabilities (doc-extract,
    commentary, copilot), so 22 request capabilities in all — RECORD_MANIFEST.

    mode == "none"       : assert the deterministic path (no marker, no llm audit keys) and
                           capture each capability's deterministic invariants into `baseline`.
    mode == "configured" : assert the model was called + its text landed in the advisory field,
                           the deterministic invariants match the DEFAULT-profile baseline, and
                           the audit trail is stamped llmDrafted + llmModel.
    mode == "recorded"   : the same, with no provider at all: every answer is a cassette REPLAY, so
                           "called" is a provider=recorded hit on the owning service's usage ledger,
                           the drafted text must contain one of the cassette's recorded answers (read
                           from the file), and the trail must say AI with llmModel recorded:<label>.

    Returns a ctx dict of handles the outage phase reuses.
    """
    cpt = f"http://localhost:{ports['counterparty']}"
    orig = f"http://localhost:{ports['origination']}"
    risk = f"http://localhost:{ports['risk']}"
    dec = f"http://localhost:{ports['decision']}"
    pf = f"http://localhost:{ports['portfolio']}"
    conf = mode in ("configured", "recorded")
    rec = mode == "recorded"
    tag = mode
    model = MODE_MODEL.get(mode)
    print(f"\n== {tag} profile: 21 advisory blocks (19 request capabilities) across "
          "counterparty/origination/risk/portfolio/decision ==")

    figs_start = authoritative(orig, risk, ref) if conf else None

    def called(name, c0, c1):
        if rec:
            cap = REQ_CAP.get(name, name)
            k = (CAP_OWNER[cap], cap)
            check(f"recorded: {name} was ANSWERED FROM THE CASSETTE (a provider=recorded hit on "
                  f"{CAP_OWNER[cap]}'s ledger for {cap})", answered(c0, c1, cap),
                  f"(calls, configured) {c0.get(k)} -> {c1.get(k)}")
        elif conf:
            check(f"configured: {name} CALLED the external LLM", c1 > c0, f"calls {c0}->{c1}")
        else:
            check(f"none: {name} made NO external call", c1 == c0, f"calls {c0}->{c1}")

    def prose(name, text):
        if rec:
            heads = cassette_heads(REQ_CAP.get(name, name))
            check(f"recorded: {name} drafted field carries a RECORDED answer from the cassette file",
                  has_marker(text) and any(h in text for h in heads),
                  f"text={repr(text)[:100]} heads={heads[:2]}")
        elif conf:
            check(f"configured: {name} drafted field carries the MARKER", has_marker(text), repr(text)[:100])
        else:
            check(f"none: {name} has no LLM marker (deterministic/absent)",
                  (text is None) or (isinstance(text, str) and MARKER not in text), repr(text)[:100])

    def published(name, flag):
        """
        The RESPONSE's own `llmDrafted`, asserted per branch (D7).

        The audit detail already follows the branch that ran; what nothing asserted was that the
        object a SCREEN receives does too. Six advisory responses carried only `advisory` — true on
        every response, so it says nothing about model involvement — which left the chip no honest
        way to label the lane and forced it to hard-code one: AI (false on the shipped
        `provider: none` default) or DETERMINISTIC (false on a configured deployment). Both are the
        same defect, so both arms are asserted here.

        `flag is False` rather than `not flag` on purpose: the PRE-FIX state is the field being
        ABSENT, which `.get()` returns as None, and `not None` is True. An assertion that passed on
        the broken code as well as the fixed code would be counted as coverage while certifying the
        defect — which is the exact mistake the `extractedBy.startswith("ai:")` assertion made.
        """
        if conf:
            check(f"{tag}: {name} publishes llmDrafted=true on its OWN response",
                  flag is True, f"llmDrafted={flag!r}")
        else:
            check(f"none: {name} publishes llmDrafted=false (present and false, not absent)",
                  flag is False, f"llmDrafted={flag!r}")

    def inv(name, key, value):
        # On the RECORDED profile this is the advisory-invariant re-check under a model-shaped provider:
        # the deterministic outputs must equal the provider=none baseline although the model branch ran.
        if conf:
            check(f"{tag}: {name} byte-identical to the DEFAULT-profile baseline",
                  baseline.get(key) == value, f"none={baseline.get(key)} {tag}={value}")
        else:
            baseline[key] = value

    def aud(name, base, stype, sid, event, capability=None):
        """
        Assert the LLM keys on an advisory event's audit detail.

        `capability` opts the event into the stricter ATTRIBUTION contract, for the sites that
        now stamp via AuditService.advisory(llmDrafted, ..): the actorType must FOLLOW the branch
        that actually ran. Configured -> AI, actor = the capability. Provider 'none' -> SYSTEM,
        actor "engine" -> because nothing but deterministic Java executed, and stamping AI for
        that run would manufacture evidence of a model decision that never happened. Both branches
        must still carry `capability` (so a SYSTEM event joins back to its AI_GOVERNANCE record)
        and an explicit `modelCall`. Omit `capability` for an event whose site has not been
        converted — those keep the pre-existing llm-keys-only assertion unchanged.

        EVERY advisory event in this suite is now opted in. That matters more than it looks: this
        is the ONLY suite in the repo that runs with a model CONFIGURED, so it is the only place
        the `advisory(true, ..)` branch can be observed at all. Without the opt-in, the whole gate
        proved just one half of the contract — that a no-model run stamps SYSTEM — and a
        regression that stamped SYSTEM even when a model DID answer would have passed everything.
        Under-claiming is a trail lie in the same way over-claiming is: it hides a real model
        decision instead of inventing one.
        """
        ev = audit_event(base, stype, sid, event)
        detail = (ev.get("detail") or {}) if ev is not None else None
        summary = (ev.get("summary") or "") if ev is not None else None
        if conf:
            check(f"{tag}: {name} audit stamped llmDrafted+llmModel={model}",
                  detail is not None and detail.get("llmDrafted") is True and detail.get("llmModel") == model,
                  f"detail={detail}")
            if capability:
                check(f"{tag}: {name} ({event}) is stamped AI/{capability} with modelCall=true",
                      ev is not None and ev.get("actorType") == "AI" and ev.get("actor") == capability
                      and detail.get("modelCall") is True and detail.get("capability") == capability,
                      f"actor={None if ev is None else ev.get('actor')}/"
                      f"{None if ev is None else ev.get('actorType')} detail={detail}")
        else:
            check(f"none: {name} audit carries NO llm keys",
                  detail is not None and "llmDrafted" not in detail and "llmModel" not in detail,
                  f"detail={detail}")
            if capability:
                # THE no-model attribution contract. This fails if anyone restores audit.ai on a
                # run where no model answered: actorType would read AI and actor the capability.
                check(f"none: {name} ({event}) is stamped SYSTEM/engine, NOT AI",
                      ev is not None and ev.get("actorType") == "SYSTEM" and ev.get("actor") == "engine",
                      f"actor={None if ev is None else ev.get('actor')}/"
                      f"{None if ev is None else ev.get('actorType')}")
                check(f"none: {name} ({event}) records modelCall=false and keeps capability={capability}",
                      detail is not None and detail.get("modelCall") is False
                      and detail.get("capability") == capability,
                      f"detail={detail}")
        return detail, summary

    # ---- counterparty: screening-rationale (prose; one LLM call per hit) ----
    scr_id, scr_ref = make_counterparty(cpt, "SCR", "Zenith Screening Test Ltd", "U51909MH2019PLC777001",
                                        pep=True, adverse=True, highrisk=True)
    c0 = clock()
    st, hits = call(cpt, "POST", f"/api/counterparties/{scr_id}/screening/run", actor="compliance.officer")
    c1 = clock()
    check(f"{tag}: screening produced deterministic hits", st == 200 and isinstance(hits, list) and len(hits) >= 4,
          f"{st} {len(hits) if isinstance(hits, list) else hits}")
    called("screening-rationale", c0, c1)
    prose("screening-rationale", (hits[0].get("aiRationale") if hits else None))
    inv("screening match score/severity/disposition", "screening",
        sorted([(h.get("listSource"), rnd(h.get("matchScore")), h.get("severity"), h.get("disposition")) for h in (hits or [])]))
    aud("screening-rationale", cpt, "Counterparty", scr_ref, "SCREENING_RUN", capability="screening-engine")

    # ---- counterparty: group-identification (prose appended to each candidate's signals) ----
    fam = [make_counterparty(cpt, f"FAM{i}", nm, "U27100MH2020PLC900000", sector="STEEL")
           for i, nm in enumerate(["Helix Alpha Trading Ltd", "Helix Alpha Steel Ltd", "Helix Alpha Holdings Ltd"])]
    fam_ids = [i for i, _ in fam]
    fam_refs = [r for _, r in fam]
    c0 = clock()
    st, gs = call(cpt, "POST", f"/api/initiation/counterparties/{fam_ids[0]}/group/suggest", actor="rm.user")
    c1 = clock()
    sibs = (gs or {}).get("ungroupedSiblings") or []
    check(f"{tag}: group-identification found >=2 similar siblings", st == 200 and len(sibs) >= 2,
          f"{st} siblings={len(sibs)}")
    called("group-identification", c0, c1)
    sig_text = " ".join(s for sib in sibs for s in (sib.get("signals") or []))
    prose("group-identification", sig_text if sig_text else None)
    inv("group topScore/recommendation/sibling scores", "group",
        ((gs or {}).get("recommendation"), rnd((gs or {}).get("topScore")),
         sorted(rnd(s.get("score")) for s in sibs)))
    published("group-identification", (gs or {}).get("llmDrafted"))
    aud("group-identification", cpt, "Counterparty", fam_refs[0], "GROUP_SUGGESTED", capability="group-identification")

    # ---- counterparty: ubo-narrative (prose replaces the UBO_RESOLVED audit summary) ----
    ubo_id, ubo_ref = make_counterparty(cpt, "UBO", "Pinnacle UBO Test Ltd", "U74999MH2018PLC888001")
    ubo_body = {"nodes": [{"key": "ROOT", "name": "Pinnacle UBO Test Ltd", "type": "ROOT"},
                          {"key": "P1", "name": "Alpha Person", "type": "PERSON"},
                          {"key": "P2", "name": "Beta Person", "type": "PERSON"}],
                "edges": [{"parent": "P1", "child": "ROOT", "ownershipPct": 0.6},
                          {"parent": "P2", "child": "ROOT", "ownershipPct": 0.4}]}
    c0 = clock()
    st, nodes = call(cpt, "POST", f"/api/counterparties/{ubo_id}/ubo", ubo_body, actor="compliance.officer")
    c1 = clock()
    check(f"{tag}: ubo resolved the ownership graph", st == 200 and isinstance(nodes, list) and len(nodes) == 3, f"{st}")
    called("ubo-narrative", c0, c1)
    _, ubo_summary = aud("ubo-narrative", cpt, "Counterparty", ubo_ref, "UBO_RESOLVED", capability="ubo-graph-resolver")
    prose("ubo-narrative", ubo_summary)
    inv("ubo effective-ownership + UBO flags", "ubo",
        sorted([(n.get("nodeKey"), rnd(n.get("effectiveOwnership")), n.get("ubo")) for n in (nodes or [])]))

    # ---- origination: doc-classify (label) on an isolated light application ----
    light = create_light_app(orig)
    c0 = clock()
    st, dclass = call(orig, "POST", f"/api/applications/{light}/documents",
                      {"fileName": "zzz_unclassified_9.dat", "declaredType": None}, actor="analyst.user")
    c1 = clock()
    check(f"{tag}: low-confidence document uploaded", st == 200, f"{st} {dclass}")
    called("doc-classify", c0, c1)
    if rec:
        # A structured capability: the label decides routing (F5), so it must be the cassette's own
        # answer, read from the file — not a constant that happens to match the mock.
        # read the recorded reply the way the service reads a label: surrounding quotes, backticks,
        # whitespace and a trailing full stop dropped, upper-cased (OriginationService doc-classify parse)
        labels = {re.sub(r"[`'\".\s]+$", "", re.sub(r"^[`'\"\s]+", "", (e.get("text") or "").strip())).upper()
                  for e in (cassette("doc-classify") or {}).get("entries") or []}
        check("recorded: doc-classify applied the label RECORDED in the cassette",
              bool(labels) and dclass.get("classifiedType") in labels, f"{dclass.get('classifiedType')} vs {labels}")
    elif conf:
        check(f"{tag}: doc-classify applied a VALID enum label from the LLM (FACILITY_DOC)",
              dclass.get("classifiedType") == "FACILITY_DOC", dclass.get("classifiedType"))
    else:
        check("none: doc-classify used the deterministic keyword label (OTHER)",
              dclass.get("classifiedType") == "OTHER", dclass.get("classifiedType"))
    inv("doc-classify confidence + needsReview", "docclassify",
        (rnd(dclass.get("classificationConfidence")), dclass.get("needsReview")))
    aud("doc-classify", orig, "Application", light, "DOCUMENT_CLASSIFIED", capability="document-intelligence")

    # ---- origination: spreading-extract (json; advisory candidate lines on the audit only) ----
    c0 = clock()
    st, _ = call(orig, "POST", f"/api/applications/{light}/spread", {"periods": sample_periods()}, actor="analyst.user")
    c1 = clock()
    check(f"{tag}: light-app spread generated", st == 200, f"{st}")
    called("spreading-extract", c0, c1)
    sdet, _ = aud("spreading-extract", orig, "Application", light, "SPREAD_GENERATED", capability="financial-spreading")
    if conf:
        check(f"{tag}: spreading-extract recorded advisory aiCandidateLines on the audit",
              sdet is not None and sdet.get("aiCandidateLines", 0) >= 1, f"detail={sdet}")
    else:
        check("none: spreading-extract recorded NO aiCandidateLines", sdet is not None and "aiCandidateLines" not in sdet,
              f"detail={sdet}")

    # ---- origination: language-normalise (prose) ----
    c0 = clock()
    st, nz = call(orig, "POST", "/api/doc-intel/normalise-language",
                  {"text": "we will pay the amount of INR 5,000,000 on the due date", "target": "LEGAL"},
                  actor="analyst.user")
    c1 = clock()
    check(f"{tag}: normalise-language ok", st == 200, f"{st} {nz}")
    called("language-normalise", c0, c1)
    prose("language-normalise", (nz or {}).get("rewritten"))
    inv("normalise target register", "normalise", (nz or {}).get("target"))
    published("language-normalise", (nz or {}).get("llmDrafted"))
    aud("language-normalise", orig, "Text", "n/a", "TEXT_NORMALISED", capability="language-normalisation")

    # ---- origination: translation (prose; only when src != tgt) ----
    c0 = clock()
    st, tr = call(orig, "POST", "/api/doc-intel/translate",
                  {"text": "The borrower shall repay the facility on maturity.", "targetLanguage": "fr"},
                  actor="analyst.user")
    c1 = clock()
    check(f"{tag}: translate ok", st == 200, f"{st} {tr}")
    called("translation", c0, c1)
    prose("translation", (tr or {}).get("translated"))
    inv("translation source/target/confidence", "translate",
        ((tr or {}).get("sourceLanguage"), (tr or {}).get("targetLanguage"), rnd((tr or {}).get("confidence"))))
    published("translation", (tr or {}).get("llmDrafted"))
    aud("translation", orig, "Text", "n/a", "TEXT_TRANSLATED", capability="translation")

    # ---- origination: doc-checks (prose; redraft finding messages, verdict/codes fixed) ----
    # Dedicated declared-type doc so its classifiedType is deterministic (LLM classify skipped),
    # keeping the finding detection identical in both modes.
    st, docb = call(orig, "POST", f"/api/applications/{light}/documents",
                    {"fileName": "borrower_financials.pdf", "declaredType": "FINANCIAL_STATEMENT"}, actor="analyst.user")
    check(f"{tag}: declared-type doc uploaded for checks", st == 200, f"{st} {docb}")
    docb_id = docb["id"]
    c0 = clock()
    st, chk = call(orig, "GET", f"/api/doc-intel/documents/{docb_id}/checks", actor="doc.intel")
    c1 = clock()
    check(f"{tag}: doc-checks ok", st == 200, f"{st} {chk}")
    called("doc-checks", c0, c1)
    findings = (chk or {}).get("findings") or []
    prose("doc-checks", " ".join(f.get("message", "") for f in findings) if findings else None)
    inv("doc-checks passed verdict + finding level/code", "docchecks",
        ((chk or {}).get("passed"), sorted([(f.get("level"), f.get("code")) for f in findings])))
    published("doc-checks", (chk or {}).get("llmDrafted"))
    aud("doc-checks", orig, "Application", light, "DOC_CHECKED", capability="document-checks")

    # ---- origination: collateral-extract (json; wrapped fields, stays SUGGESTED) ----
    val_text = ("Valuation report: market value INR 550,000,000 as at 31-03-2025; valuer M/s Acme Valuers; "
                "property situated at 1 Test Road, Mumbai.")
    c0 = clock()
    st, cex = call(orig, "POST", f"/api/collateral-intel/{ref}/extract",
                   {"documentKind": "VALUATION_REPORT", "text": val_text}, actor="analyst.user")
    c1 = clock()
    check(f"{tag}: collateral-extract ok", st == 200, f"{st} {cex}")
    called("collateral-extract", c0, c1)
    cfields = (cex or {}).get("fields") or {}
    if conf:
        check(f"{tag}: collateral-extract fields carry the LLM MARKER", MARKER in json.dumps(cfields), json.dumps(cfields)[:120])
    else:
        check("none: collateral-extract deterministic regex fields (no marker)", MARKER not in json.dumps(cfields), "marker leaked")
    check(f"{tag}: collateral-extract stays a SUGGESTED extraction (human confirm gate intact)",
          (cex or {}).get("status") == "SUGGESTED", (cex or {}).get("status"))
    aud("collateral-extract", orig, "Application", ref, "COLLATERAL_EXTRACTED", capability="collateral-extraction")

    # ---- origination: collateral-monitor (prose narrative on the revaluation audit) ----
    st, coll = call(orig, "POST", f"/api/applications/{ref}/collaterals",
                    {"collateralType": "PROPERTY", "description": "Test warehouse", "marketValue": 400_000_000,
                     "valuationDate": "2025-03-31", "valuationSource": "Acme", "haircut": 0.2, "owner": "Meridian",
                     "location": "Mumbai", "perfectionStatus": "IN_PROGRESS", "facilityId": None}, actor="analyst.user")
    check(f"{tag}: collateral row added for revaluation", st == 200 and coll and coll.get("id"), f"{st} {coll}")
    coll_id = coll.get("id")
    c0 = clock()
    st, reval = call(orig, "POST", f"/api/collateral-intel/collaterals/{coll_id}/revalue",
                     {"newMarketValue": 300_000_000, "drawnExposure": 280_000_000, "trigger": "VALUATION_UPDATE"},
                     actor="analyst.user")
    c1 = clock()
    check(f"{tag}: collateral revalue ok", st == 200, f"{st} {reval}")
    called("collateral-monitor", c0, c1)
    _, reval_summary = aud("collateral-monitor", orig, "Application", ref, "COLLATERAL_REVALUED",
                           capability="collateral-monitor")
    prose("collateral-monitor", reval_summary)
    inv("collateral LTV math + alert severity", "collmon",
        (rnd((reval or {}).get("ltvAfter")), (reval or {}).get("alertSeverity"), (reval or {}).get("ltvBreached")))

    # ---- risk: rag-narrative (prose persisted in RagAssessment.factors) ----
    c0 = clock()
    st, rag = call(risk, "POST", f"/api/risk/{ref}/rag", None, actor="risk.analyst")
    c1 = clock()
    check(f"{tag}: rag assessment ok", st == 200, f"{st} {rag}")
    called("rag-narrative", c0, c1)
    factors = (rag or {}).get("factors") or {}
    prose("rag-narrative", factors.get("narrative"))
    inv("rag band + 0-100 score", "rag", ((rag or {}).get("band"), rnd((rag or {}).get("score"))))
    published("rag-narrative", (rag or {}).get("llmDrafted"))
    # RagAssessment is an ENTITY: the flag is a persisted column, so read it back through the
    # history endpoint the screen actually calls, not only off the POST response.
    _, rag_hist = call(risk, "GET", f"/api/risk/{ref}/rag")
    check(f"{tag}: rag history returns the assessment just written",
          isinstance(rag_hist, list) and len(rag_hist) >= 1, f"{type(rag_hist).__name__} {rag_hist}")
    published("rag-narrative (persisted column, read back from /rag history)",
              (rag_hist[0] if isinstance(rag_hist, list) and rag_hist else {}).get("llmDrafted"))
    aud("rag-narrative", risk, "Application", ref, "RAG_ASSESSED", capability="rag-scoring")

    # ---- risk: macro-narrative (prose replaces MacroImpactAssessment.rationale) ----
    macro_body = {"scenarioName": "Adverse-2026", "interestRateBps": 150, "gdpGrowthDeltaPct": -1.5,
                  "fxDepreciationPct": 8, "sectorOutlook": "NEGATIVE", "commodityShockPct": 12}
    c0 = clock()
    st, macro = call(risk, "POST", f"/api/risk/{ref}/macro-impact", macro_body, actor="risk.analyst")
    c1 = clock()
    check(f"{tag}: macro-impact ok", st == 200, f"{st} {macro}")
    called("macro-narrative", c0, c1)
    prose("macro-narrative", (macro or {}).get("rationale"))
    inv("macro stressedPd/pdDeltaBps/direction/notch", "macro",
        (rnd((macro or {}).get("stressedPd")), rnd((macro or {}).get("pdDeltaBps")),
         (macro or {}).get("direction"), rnd((macro or {}).get("notchEstimate"))))
    published("macro-narrative", (macro or {}).get("llmDrafted"))
    _, macro_hist = call(risk, "GET", f"/api/risk/{ref}/macro-impact")
    check(f"{tag}: macro history returns the assessment just written",
          isinstance(macro_hist, list) and len(macro_hist) >= 1, f"{type(macro_hist).__name__} {macro_hist}")
    published("macro-narrative (persisted column, read back from /macro-impact history)",
              (macro_hist[0] if isinstance(macro_hist, list) and macro_hist else {}).get("llmDrafted"))
    aud("macro-narrative", risk, "Application", ref, "MACRO_IMPACT_ASSESSED", capability="macro-impact")

    # ---- risk: pricing-narrative (prose on recommended.breakdown; goal-seek numbers fixed) ----
    c0 = clock()
    st, opt = call(risk, "POST", f"/api/risk/{ref}/pricing/optimise", {"targetRaroc": 0.18}, actor="pricing.analyst")
    c1 = clock()
    check(f"{tag}: pricing optimise ok", st == 200, f"{st} {opt}")
    called("pricing-narrative", c0, c1)
    recommended = (opt or {}).get("recommended") or {}
    breakdown = recommended.get("breakdown") or {}
    prose("pricing-narrative", breakdown.get("recommendationNarrative"))
    inv("pricing baseline + recommended goal-seek numbers", "pricing",
        (rnd((opt or {}).get("baselineRate")), rnd((opt or {}).get("baselineRaroc")), (opt or {}).get("achievable"),
         recommended.get("name"), rnd(recommended.get("rate")), rnd(recommended.get("raroc")),
         rnd(recommended.get("feeBps")), rnd(recommended.get("lgdAfterCollateral"))))
    published("pricing-narrative", (opt or {}).get("llmDrafted"))
    aud("pricing-narrative", risk, "Application", ref, "PRICING_OPTIMISED", capability="pricing-optimiser")

    # ---- portfolio: ews-narrative (prose replaces each EwsSignal.rationale) ----
    st, exp = call(pf, "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 95}, actor="credit.ops")
    check(f"{tag}: exposure booked (daysPastDue=95)", st == 200, f"{st} {exp}")
    c0 = clock()
    st, sigs = call(pf, "POST", f"/api/portfolio/exposures/{ref}/ews/scan", None, actor="portfolio.manager")
    c1 = clock()
    check(f"{tag}: ews scan raised signal(s)", st == 200 and isinstance(sigs, list) and len(sigs) >= 1, f"{st}")
    called("ews-narrative", c0, c1)
    dpd_sig = next((s for s in (sigs or []) if s.get("signalType") == "DAYS_PAST_DUE"), (sigs or [None])[0])
    prose("ews-narrative", (dpd_sig or {}).get("rationale"))
    inv("ews signalType/severity/score/proposedAction", "ews",
        sorted([(s.get("signalType"), s.get("severity"), rnd(s.get("score")), s.get("proposedAction")) for s in (sigs or [])]))
    aud("ews-narrative", pf, "Application", ref, "EWS_SCAN", capability="ews-agent")

    # ---- decision: cpt-draft (prose woven into the CPT markdown) ----
    cpt_id, cpt_ref = make_counterparty(cpt, "CPT", "Vertex Planning Client Ltd", "U72200MH2016PLC222001", sector="IT")
    c0 = clock()
    st, tmpl = call(dec, "POST", f"/api/cpt/{cpt_ref}/generate", None, actor="rm.user")
    c1 = clock()
    check(f"{tag}: cpt generate ok", st == 200, f"{st} {tmpl}")
    called("cpt-draft", c0, c1)
    _, cpt_latest = call(dec, "GET", f"/api/cpt/{cpt_ref}")
    cpt_md = (cpt_latest or {}).get("markdown")
    prose("cpt-draft", cpt_md)
    check(f"{tag}: cpt markdown stays grounded in the client name", "Vertex Planning Client Ltd" in (cpt_md or ""),
          (cpt_md or "")[:80])
    # The PERSISTED provenance column, which Cpt.tsx renders verbatim under "Full CPT". It read
    # the literal "ai:cpt-generator" on EVERY run, while the same method's rendered provenance
    # bullet had already been corrected to branch on the narrative — so the column and the artefact
    # contradicted each other and the screen showed the false one. Asserted as an EQUALITY (not a
    # startswith) and in both directions, plus the agreement between the two.
    cpt_gen_by = (cpt_latest or {}).get("generatedBy")
    if conf:
        check(f"{tag}: cpt generatedBy follows the run -> ai:cpt-generator",
              cpt_gen_by == "ai:cpt-generator", f"generatedBy={cpt_gen_by!r}")
        check(f"{tag}: the rendered provenance bullet AGREES with the column",
              "AI-assisted narrative" in (cpt_md or ""),
              "artefact does not claim the AI-assisted narrative the column does")
    else:
        check(f"{tag}: cpt generatedBy follows the run -> engine:cpt-generator (NOT 'ai:')",
              cpt_gen_by == "engine:cpt-generator", f"generatedBy={cpt_gen_by!r}")
        check(f"{tag}: the rendered provenance bullet AGREES with the column",
              "no model was called" in (cpt_md or ""),
              "artefact claims a model while the column says engine:")
    aud("cpt-draft", dec, "Counterparty", cpt_ref, "CPT_GENERATED", capability="cpt-generator")

    # ---- decision: proposal-draft (prose woven into the proposal markdown; sections fixed) ----
    # Review item 5.8-c (module step 4): proposal generation makes NO inline model call in EITHER
    # profile. Narrative reaches a proposal only as human-confirmed commentary or human-approved AI CAM
    # narrative, so the configured arm asserts the absence of a call rather than its presence.
    c0 = clock()
    st, _ = call(dec, "POST", f"/api/decisions/{ref}/credit-proposal/generate", None, actor="analyst.user")
    c1 = clock()
    check(f"{tag}: credit-proposal generate ok", st == 200, f"{st}")
    check(f"{tag}: proposal generation makes NO model call — narrative reaches it only as human-confirmed "
          "commentary", c1 == c0, f"calls {c0}->{c1}")
    _, prop = call(dec, "GET", f"/api/decisions/{ref}/credit-proposal")
    pmd = (prop or {}).get("markdown") or ""
    check(f"{tag}: no model prose in the proposal body outside the human-confirmed commentary block",
          MARKER not in pmd.split("Advisory commentary — human-confirmed")[0], pmd[:200])
    inv("proposal sections list", "proposal", (prop or {}).get("sections"))
    pev = audit_event(dec, "Application", ref, "CREDIT_PROPOSAL_GENERATED")
    pdet = (pev or {}).get("detail") or {}
    p_llm = bool((prop or {}).get("llmDrafted"))
    check(f"{tag}: CREDIT_PROPOSAL_GENERATED modelCall follows the persisted llmDrafted "
          "(only confirmed model-drafted commentary can make it true)",
          pev is not None and pdet.get("modelCall") is p_llm
          and pev.get("actorType") == ("AI" if p_llm else "SYSTEM"), f"{pev}")

    # ---- decision: group-insights (prose narrative; member figures + group grade fixed) ----
    gref = make_group_with_members(cpt)
    c0 = clock()
    st, gi = call(dec, "GET", f"/api/decisions/groups/{gref}/insights", actor="credit.ops")
    c1 = clock()
    check(f"{tag}: group insights ok", st == 200, f"{st} {gi}")
    called("group-insights", c0, c1)
    prose("group-insights", (gi or {}).get("narrative"))
    inv("group insights memberCount/weightedPd/groupGrade", "groupinsights",
        ((gi or {}).get("memberCount"), (gi or {}).get("weightedAveragePd"), (gi or {}).get("groupGrade")))
    aud("group-insights", dec, "Group", gref, "GROUP_INSIGHTS_GENERATED", capability="group-insights")

    # ---- decision: the COMBINED GROUP PROPOSAL embeds that narrative in a PERSISTED artefact ----
    # generateForGroup runs the insights above as its own first statement and embeds the resulting
    # narrative verbatim into the document it saves, so its event must follow the same observation.
    # It used to stamp audit.engine with a hard-coded modelCall:false, which in THIS mode is a false
    # NEGATIVE: model prose inside a document whose own generation event denies a model was
    # involved. Only this suite can see that branch, because only this suite configures a provider.
    c0 = clock()
    st, gprop = call(dec, "POST", f"/api/decisions/groups/{gref}/combined-proposal/generate",
                     None, actor="credit.ops")
    c1 = clock()
    check(f"{tag}: combined group proposal generated", st == 200 and (gprop or {}).get("markdown"),
          f"{st} {str(gprop)[:120]}")
    called("group-proposal", c0, c1)
    gmd = (gprop or {}).get("markdown") or ""
    if conf:
        check(f"{tag}: the group proposal embeds the MODEL narrative and names it in its provenance",
              has_marker(gmd) and f"advisory narrative model-drafted by {model}" in gmd, gmd[-340:])
        check(f"{tag}: the persisted group-proposal row records llmDrafted=true",
              (gprop or {}).get("llmDrafted") is True, str((gprop or {}).get("llmDrafted")))
    else:
        check("none: the group proposal is deterministic and its provenance says no model was called",
              MARKER not in gmd and "no model was called" in gmd, gmd[-340:])
        check("none: the persisted group-proposal row records llmDrafted=false",
              (gprop or {}).get("llmDrafted") is False, str((gprop or {}).get("llmDrafted")))
    aud("group-proposal", dec, "Group", gref, "GROUP_CREDIT_PROPOSAL_GENERATED",
        capability="proposal-generator")

    # ---- decision: covenant-extract (json; candidates validated + stay a DRAFT suggestion) ----
    cov_text = "The borrower shall maintain a DSCR of at least 1.40x, tested quarterly."
    c0 = clock()
    st, cands = call(dec, "POST", f"/api/covenants/intel/{ref}/extract", {"text": cov_text}, actor="analyst.user")
    c1 = clock()
    check(f"{tag}: covenant-extract produced candidate(s)", st == 200 and isinstance(cands, list) and len(cands) >= 1, f"{st}")
    called("covenant-extract", c0, c1)
    if conf:
        blob = json.dumps(cands)
        check(f"{tag}: covenant-extract candidate carries MARKER + a valid taxonomy metric",
              MARKER in blob and any(c.get("metric") == "DSCR" for c in cands),
              f"{[c.get('metric') for c in cands]}")
    else:
        check("none: covenant-extract deterministic candidate (no marker)",
              all(MARKER not in (c.get("sourceText") or "") for c in cands), "marker leaked")
    # The DRAFT half is the governance invariant and holds on both branches. The PROVENANCE half
    # now follows the branch that actually ran, and is strictly stronger than the old
    # `startswith("ai:")`: that pinned the literal the service wrote unconditionally, including
    # from parseClause -- the DETERMINISTIC fallback parser -- so a regex match over clause text was
    # persisted, and shown on the Covenants screen, as a model extraction. Asserting the correct
    # prefix per branch is what makes this a revert-detector rather than a tautology.
    expected_prefix = "ai:" if conf else "engine:"
    check(f"{tag}: covenant-extract stays an advisory DRAFT (human confirm materialises the covenant)",
          len(cands) >= 1 and all(c.get("status") == "DRAFT" for c in cands)
          and all(str(c.get("extractedBy") or "").startswith(expected_prefix) for c in cands),
          f"expected {expected_prefix!r}: {[(c.get('status'), c.get('extractedBy')) for c in cands]}")
    aud("covenant-extract", dec, "Application", ref, "COVENANT_EXTRACTED", capability="covenant-extraction")

    # ---- decision: covenant-certificate (json; overlays borrower-reported fields only) ----
    cert_text = "DSCR complied at 1.85x for the quarter."
    c0 = clock()
    st, lines = call(dec, "POST", f"/api/covenants/intel/{ref}/certificate/assess", {"text": cert_text}, actor="analyst.user")
    c1 = clock()
    check(f"{tag}: covenant-certificate assessed line(s)", st == 200 and isinstance(lines, list) and len(lines) >= 1, f"{st}")
    called("covenant-certificate", c0, c1)
    dscr_line = next((l for l in (lines or []) if l.get("systemMetric") == "DSCR"), None)
    if conf:
        check(f"{tag}: covenant-certificate overlaid the borrower-reported label with the MARKER",
              dscr_line is not None and has_marker(dscr_line.get("reportedLabel")), f"{dscr_line}")
    else:
        check("none: covenant-certificate deterministic reported label (no marker)",
              dscr_line is not None and not has_marker(dscr_line.get("reportedLabel")), f"{dscr_line}")
    # PROVENANCE on the assessment row, which nothing asserted before this. assessedBy was the
    # unconditional literal "ai:covenant-certificate" — written by parseCertificateLine, the
    # DETERMINISTIC synonym matcher that runs whenever no model assessed the certificate — so a
    # compliance officer read a false model attribution next to the deterministic recompute. The
    # prefix now follows the branch, and asserting it per branch is what makes the fix revertible-
    # detectable in both directions rather than in neither.
    check(f"{tag}: the assessment records WHO assessed it, following the branch that ran",
          len(lines or []) >= 1
          and all(str(l.get("assessedBy") or "").startswith("ai:" if conf else "engine:")
                  for l in (lines or [])),
          f"expected {'ai:' if conf else 'engine:'}: {[l.get('assessedBy') for l in (lines or [])]}")
    inv("certificate systemMetric + taxonomyMismatch (deterministic recompute)", "cert",
        None if dscr_line is None else (dscr_line.get("systemMetric"), dscr_line.get("taxonomyMismatch")))
    aud("covenant-certificate", dec, "Application", ref, "CERTIFICATE_ASSESSED", capability="covenant-certificate")

    # ---- decision: docgen-clause (prose; polishes the analyst's custom clause text) ----
    st, gen = call(dec, "POST", f"/api/docs/applications/{ref}/generate",
                   {"templateKey": "FACILITY_AGREEMENT", "variables": {}}, actor="cad.officer")
    check(f"{tag}: docgen generated a DRAFT document", st == 200 and gen and gen.get("id"), f"{st} {gen}")
    docgen_id = gen.get("id")
    clause_text = "Borrower to submit audited financials within 120 days of financial year end."
    c0 = clock()
    st, doc2 = call(dec, "POST", f"/api/docs/{docgen_id}/clauses",
                    {"clauseRef": "info_undertaking", "customText": clause_text}, actor="cad.officer")
    c1 = clock()
    check(f"{tag}: docgen addClause ok", st == 200, f"{st} {doc2}")
    called("docgen-clause", c0, c1)
    clause = ((doc2 or {}).get("clauses") or {}).get("info_undertaking") or {}
    if conf:
        check(f"{tag}: docgen-clause text is LLM-polished (carries the MARKER)", has_marker(clause.get("text")), f"{clause}")
    else:
        check("none: docgen-clause uses the analyst custom text verbatim (no marker)",
              clause.get("text") == clause_text, f"{clause.get('text')!r}")
    # The PERSISTED body must carry the same observation as the stamp: renderHtml's footer used to
    # say "AI-drafted document" on every render, including the template-only generation above that
    # calls no model at all. It now follows the clause row, which addClause marks llmDrafted only
    # when the polish really answered — so this flips with the mode, in both directions.
    doc_html = (doc2 or {}).get("html") or ""
    if conf:
        check(f"{tag}: the polished clause row carries llmDrafted + the model, and the footer says AI-polished",
              clause.get("llmDrafted") is True and clause.get("llmModel") == model
              and "Contains AI-polished clause text" in doc_html,
              f"{clause.get('llmDrafted')}/{clause.get('llmModel')} {doc_html[-200:]}")
    else:
        check("none: the clause row claims no model and the footer says template-assembled, no model call",
              "llmDrafted" not in clause and "no model was called" in doc_html
              and "AI-polished" not in doc_html, f"{clause} {doc_html[-200:]}")
    check(f"{tag}: the footer keeps the human-confirm half of the claim, which is true either way",
          "non-binding until human-confirmed" in doc_html, doc_html[-200:])
    aud("docgen-clause", dec, "GeneratedDocument", str(docgen_id), "DOCUMENT_CLAUSE_ADDED", capability="doc-generator")

    if conf:
        figs_after = authoritative(orig, risk, ref)
        check(f"{tag}: authoritative grade/PD/LGD/EAD/RWA/capital/rate/RAROC/EL/DSCR unchanged after every "
              "advisory block",
              figs_after == figs_start, f"start={figs_start} after={figs_after}")

    return {"ref": ref, "screening_cp_id": scr_id, "docgen_doc_id": docgen_id,
            "group_cp_id": fam_ids[0], "group_cp_ref": fam_refs[0], "checks_doc_id": docb_id}


def failing_branch_flags(ports, ctx, shape):
    """THE THIRD BRANCH — a provider IS configured but the call fails (`shape`: HTTP 500, or a 200
    with empty content). The other two branches are asserted above: provider 'none' (flags false
    because nothing is configured) and the usable mock (flags true). This is the branch a flag
    derived from CONFIGURATION, or set before the call and never cleared when it failed, would get
    wrong: it would publish llmDrafted=true for output that only deterministic Java produced. So
    every published flag is asserted FALSE here, the model is asserted to have been CALLED (so the
    false is an observation, not a skipped call), and the persisted columns are read back through
    the history endpoints the screens use."""
    orig = f"http://localhost:{ports['origination']}"
    risk = f"http://localhost:{ports['risk']}"
    dec = f"http://localhost:{ports['decision']}"
    cpt = f"http://localhost:{ports['counterparty']}"
    ref = ctx["ref"]
    tag = f"configured-but-failing ({shape})"
    print(f"\n-- {tag}: every published llmDrafted is FALSE, the CPT is engine-generated --")

    def attempted(name, c0):
        check(f"{tag}: {name} DID call the configured provider (the false below is observed, not skipped)",
              mock_calls() > c0, f"calls {c0}->{mock_calls()}")

    c0 = mock_calls()
    st, nz = call(orig, "POST", "/api/doc-intel/normalise-language",
                  {"text": "we will pay the amount of INR 5,000,000 on the due date", "target": "LEGAL"},
                  actor="analyst.user")
    attempted("language-normalise", c0)
    check(f"{tag}: NormaliseResponse.llmDrafted is false (deterministic rewrite served)",
          st == 200 and (nz or {}).get("llmDrafted") is False and MARKER not in ((nz or {}).get("rewritten") or ""),
          f"{st} llmDrafted={(nz or {}).get('llmDrafted')!r}")

    c0 = mock_calls()
    st, tr = call(orig, "POST", "/api/doc-intel/translate",
                  {"text": "The borrower shall repay the facility on maturity.", "targetLanguage": "fr"},
                  actor="analyst.user")
    attempted("translation", c0)
    check(f"{tag}: TranslateResponse.llmDrafted is false", st == 200 and (tr or {}).get("llmDrafted") is False,
          f"{st} llmDrafted={(tr or {}).get('llmDrafted')!r}")

    c0 = mock_calls()
    st, chk = call(orig, "GET", f"/api/doc-intel/documents/{ctx['checks_doc_id']}/checks", actor="doc.intel")
    attempted("doc-checks", c0)
    check(f"{tag}: DocCheckResponse.llmDrafted is false", st == 200 and (chk or {}).get("llmDrafted") is False,
          f"{st} llmDrafted={(chk or {}).get('llmDrafted')!r}")

    c0 = mock_calls()
    st, opt = call(risk, "POST", f"/api/risk/{ref}/pricing/optimise", {"targetRaroc": 0.18}, actor="pricing.analyst")
    attempted("pricing-narrative", c0)
    check(f"{tag}: OptimisationResult.llmDrafted is false", st == 200 and (opt or {}).get("llmDrafted") is False,
          f"{st} llmDrafted={(opt or {}).get('llmDrafted')!r}")

    c0 = mock_calls()
    st, rag = call(risk, "POST", f"/api/risk/{ref}/rag", None, actor="risk.analyst")
    attempted("rag-narrative", c0)
    check(f"{tag}: RagAssessment.llmDrafted is false on the POST response",
          st == 200 and (rag or {}).get("llmDrafted") is False, f"{st} llmDrafted={(rag or {}).get('llmDrafted')!r}")
    _, rag_hist = call(risk, "GET", f"/api/risk/{ref}/rag")
    top = rag_hist[0] if isinstance(rag_hist, list) and rag_hist else {}
    check(f"{tag}: ...and on the PERSISTED row read back through GET /rag (the one just written)",
          top.get("id") == (rag or {}).get("id") and top.get("llmDrafted") is False,
          f"id {top.get('id')} vs {(rag or {}).get('id')} llmDrafted={top.get('llmDrafted')!r}")

    macro_body = {"scenarioName": "Adverse-fail", "interestRateBps": 150, "gdpGrowthDeltaPct": -1.5,
                  "fxDepreciationPct": 8, "sectorOutlook": "NEGATIVE", "commodityShockPct": 12}
    c0 = mock_calls()
    st, macro = call(risk, "POST", f"/api/risk/{ref}/macro-impact", macro_body, actor="risk.analyst")
    attempted("macro-narrative", c0)
    check(f"{tag}: MacroImpactAssessment.llmDrafted is false on the POST response",
          st == 200 and (macro or {}).get("llmDrafted") is False,
          f"{st} llmDrafted={(macro or {}).get('llmDrafted')!r}")
    _, macro_hist = call(risk, "GET", f"/api/risk/{ref}/macro-impact")
    top = macro_hist[0] if isinstance(macro_hist, list) and macro_hist else {}
    check(f"{tag}: ...and on the PERSISTED row read back through GET /macro-impact",
          top.get("id") == (macro or {}).get("id") and top.get("llmDrafted") is False,
          f"id {top.get('id')} vs {(macro or {}).get('id')} llmDrafted={top.get('llmDrafted')!r}")

    c0 = mock_calls()
    st, gs = call(cpt, "POST", f"/api/initiation/counterparties/{ctx['group_cp_id']}/group/suggest", actor="rm.user")
    attempted("group-identification", c0)
    check(f"{tag}: GroupSuggestionResult.llmDrafted is false",
          st == 200 and (gs or {}).get("llmDrafted") is False, f"{st} llmDrafted={(gs or {}).get('llmDrafted')!r}")

    suffix = "FAIL5" if shape == "HTTP 500" else "FAILE"
    _cid, cref = make_counterparty(cpt, suffix, f"Vertex {suffix} Planning Ltd",
                                   "U72200MH2016PLC229001" if suffix == "FAIL5" else "U72200MH2016PLC229002",
                                   sector="IT")
    c0 = mock_calls()
    st, _ = call(dec, "POST", f"/api/cpt/{cref}/generate", None, actor="rm.user")
    attempted("cpt-draft", c0)
    _, latest = call(dec, "GET", f"/api/cpt/{cref}")
    check(f"{tag}: CPT generatedBy is 'engine:cpt-generator' (the server follows r.usable())",
          st == 200 and (latest or {}).get("generatedBy") == "engine:cpt-generator",
          f"{st} generatedBy={(latest or {}).get('generatedBy')!r}")
    ev = audit_event(dec, "Counterparty", cref, "CPT_GENERATED")
    check(f"{tag}: CPT_GENERATED is stamped SYSTEM/engine with modelCall=false",
          ev is not None and ev.get("actorType") == "SYSTEM" and ev.get("actor") == "engine"
          and (ev.get("detail") or {}).get("modelCall") is False,
          f"{None if ev is None else (ev.get('actor'), ev.get('actorType'), ev.get('detail'))}")

    # doc-intel on this branch: a TEXT-bearing document IS sent (and the call fails, so the content
    # parser's reading stands); a TEXT-LESS one is never sent at all.
    tdoc = text_doc(orig, ref, f"failing_{suffix}_statement.txt")
    c0 = mock_calls()
    st, ext = call(orig, "POST", f"/api/doc-intel/documents/{tdoc}/extract", actor="doc.intel")
    attempted("doc-extract (text-bearing)", c0)
    check(f"{tag}: text-bearing doc-intel falls back to the content parser (doc-intel-ocr-v1, UNAVAILABLE), "
          "values read off the text",
          st == 200 and (ext or {}).get("model") == "doc-intel-ocr-v1" and (ext or {}).get("aiStatus") == "UNAVAILABLE"
          and (((ext or {}).get("fields") or {}).get("revenue") or {}).get("value") == 5_000_000_000
          and "mock_llm_field" not in ((ext or {}).get("fields") or {}),
          str({k: (ext or {}).get(k) for k in ("model", "aiStatus", "synthetic")}))
    c0 = mock_calls()       # before the upload: its auto-extract must not call the model either
    st, ldoc = call(orig, "POST", f"/api/applications/{ref}/documents",
                    {"fileName": f"failing_{suffix}_financials.pdf", "declaredType": "FINANCIAL_STATEMENT"},
                    actor="analyst.user")
    st, ext = call(orig, "POST", f"/api/doc-intel/documents/{ldoc['id']}/extract", actor="doc.intel")
    check(f"{tag}: a text-less document is NEVER sent to the configured model (upload + extract: no call)",
          mock_calls() == c0, f"calls {c0}->{mock_calls()}")
    assert_synthetic(tag, ext)
    check(f"{tag}: ...and the response says why the configured model was not applied",
          (ext or {}).get("aiStatus") == "UNAVAILABLE" and "No source text" in ((ext or {}).get("aiNote") or ""),
          f"{(ext or {}).get('aiStatus')} {(ext or {}).get('aiNote')!r}")


def set_mock(fail=False, empty=False):
    global MOCK_FAIL, MOCK_EMPTY
    with MOCK_LOCK:
        MOCK_FAIL, MOCK_EMPTY = fail, empty


def advisory_outage(ports, ctx):
    """Outage phase (mock 5xx): a representative capability PER service still returns 200 with
    deterministic output (no marker), figures unchanged. Assumes MOCK_FAIL is already True."""
    cpt = f"http://localhost:{ports['counterparty']}"
    orig = f"http://localhost:{ports['origination']}"
    risk = f"http://localhost:{ports['risk']}"
    dec = f"http://localhost:{ports['decision']}"
    pf = f"http://localhost:{ports['portfolio']}"
    ref = ctx["ref"]
    print("\n-- fail-soft (outage) across the newly-wired services: deterministic fallback, no marker --")

    st, hits = call(cpt, "POST", f"/api/counterparties/{ctx['screening_cp_id']}/screening/run", actor="compliance.officer")
    check("fail-soft: screening-rationale falls back to the deterministic template (no marker)",
          st == 200 and hits and all(MARKER not in (h.get("aiRationale") or "") for h in hits), f"{st}")

    st, cex = call(orig, "POST", f"/api/collateral-intel/{ref}/extract",
                   {"documentKind": "VALUATION_REPORT", "text": "market value INR 550,000,000; valuer Acme; 1 Test Road"},
                   actor="analyst.user")
    check("fail-soft: collateral-extract falls back to deterministic regex (no marker, still SUGGESTED)",
          st == 200 and MARKER not in json.dumps((cex or {}).get("fields") or {}) and (cex or {}).get("status") == "SUGGESTED",
          f"{st}")

    st, rag = call(risk, "POST", f"/api/risk/{ref}/rag", None, actor="risk.analyst")
    check("fail-soft: rag-narrative falls back (no narrative key added to factors)",
          st == 200 and "narrative" not in ((rag or {}).get("factors") or {}), f"{st}")
    # ATTRIBUTION ON FALLBACK. This phase is the sharp case: a model IS configured, so a flag that
    # was derived from configuration (or computed before the call and never updated when the call
    # failed) would read true and stamp AI — for a run in which the provider returned 5xx and only
    # deterministic Java produced the output. The flag must track what ACTUALLY happened.
    rag_ev = audit_event(risk, "Application", ref, "RAG_ASSESSED")
    check("fail-soft: RAG_ASSESSED on an OUTAGE is stamped SYSTEM/engine, not AI",
          rag_ev is not None and rag_ev.get("actorType") == "SYSTEM" and rag_ev.get("actor") == "engine"
          and (rag_ev.get("detail") or {}).get("modelCall") is False,
          f"{None if rag_ev is None else (rag_ev.get('actor'), rag_ev.get('actorType'), rag_ev.get('detail'))}")

    st, sigs = call(pf, "POST", f"/api/portfolio/exposures/{ref}/ews/scan", None, actor="portfolio.manager")
    check("fail-soft: ews-narrative falls back to the deterministic rationale (no marker)",
          st == 200 and sigs and all(MARKER not in (s.get("rationale") or "") for s in sigs), f"{st}")
    ews_ev = audit_event(pf, "Application", ref, "EWS_SCAN")
    check("fail-soft: EWS_SCAN on an OUTAGE is stamped SYSTEM/engine, not AI",
          ews_ev is not None and ews_ev.get("actorType") == "SYSTEM" and ews_ev.get("actor") == "engine"
          and (ews_ev.get("detail") or {}).get("modelCall") is False,
          f"{None if ews_ev is None else (ews_ev.get('actor'), ews_ev.get('actorType'), ews_ev.get('detail'))}")

    st, cands = call(dec, "POST", f"/api/covenants/intel/{ref}/extract",
                     {"text": "The borrower shall maintain a DSCR of at least 1.40x, tested quarterly."},
                     actor="analyst.user")
    check("fail-soft: covenant-extract falls back to deterministic candidates (no marker)",
          st == 200 and cands and all(MARKER not in (c.get("sourceText") or "") for c in cands), f"{st}")

    st, doc2 = call(dec, "POST", f"/api/docs/{ctx['docgen_doc_id']}/clauses",
                    {"clauseRef": "outage_clause", "customText": "Outage clause verbatim text."}, actor="cad.officer")
    clause = ((doc2 or {}).get("clauses") or {}).get("outage_clause") or {}
    check("fail-soft: docgen-clause uses the analyst text verbatim on outage (no polish/marker)",
          st == 200 and clause.get("text") == "Outage clause verbatim text.", f"{st} {clause.get('text')!r}")


# ---------------------------------------------------------------- phases ------------------

def run_none(ports):
    global MOCK_CALLS
    with MOCK_LOCK:
        MOCK_CALLS = 0
    orig = f"http://localhost:{ports['origination']}"
    risk = f"http://localhost:{ports['risk']}"
    dec = f"http://localhost:{ports['decision']}"
    cop = f"http://localhost:{ports['copilot']}"
    print("\n== DEFAULT profile (helix.llm.provider=none) — deterministic, byte-identical, no external call ==")
    ref, doc_id = setup_deal(orig, risk)
    figs = authoritative(orig, risk, ref)
    check("deal set up (deterministic rating produced)", figs["grade"] is not None, str(figs))

    # doc-intel extraction of the TEXT-LESS document: a synthetic placeholder set (5.3.10). It used to
    # be the per-deal template at invented confidences under model 'doc-intel-v1'.
    st, ext = call(orig, "POST", f"/api/doc-intel/documents/{doc_id}/extract", actor="doc.intel")
    det_keys = set(ext.get("fields", {}).keys()) if ext else set()
    check("none: doc-intel keeps the per-type placeholder KEYS for a text-less document",
          st == 200 and ext["status"] == "SUGGESTED"
          and {"reporting_period", "revenue", "ebitda", "auditor"}.issubset(det_keys), f"{st} {sorted(det_keys)}")
    assert_synthetic("none", ext)
    check("none: doc-intel carries NO llm marker fields", "mock_llm_field" not in det_keys and "ai_extraction" not in det_keys, sorted(det_keys))
    check("none: aiStatus DISABLED (no provider configured)", (ext or {}).get("aiStatus") == "DISABLED",
          (ext or {}).get("aiStatus"))
    # ...and of a TEXT-bearing statement: the content parser's reading, values off their lines.
    tdoc = text_doc(orig, ref, "Meridian_FY2025_statement.txt")
    st, text_ext = call(orig, "POST", f"/api/doc-intel/documents/{tdoc}/extract", actor="doc.intel")
    rev = ((text_ext or {}).get("fields") or {}).get("revenue") or {}
    check("none: a text-bearing statement is READ (doc-intel-ocr-v1, synthetic false, revenue off line 2, no page)",
          st == 200 and (text_ext or {}).get("model") == "doc-intel-ocr-v1" and (text_ext or {}).get("synthetic") is False
          and rev.get("value") == 5_000_000_000 and rev.get("sourceLine") == 2 and rev.get("sourcePage") is None,
          str({k: (text_ext or {}).get(k) for k in ("model", "synthetic")}) + f" revenue={rev}")

    # commentary draft: deterministic narrative
    st, d = call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": "financial_commentary"}, actor="analyst.user")
    narr = d.get("narrative", "") if d else ""
    check("none: commentary is the deterministic financial narrative", st == 200 and d["status"] == "DRAFT"
          and narr.startswith("Financial position is summarised from the confirmed spread"), f"{st} {narr[:80]!r}")
    check("none: commentary contains real ratios/grade + no llm marker", ("DSCR" in narr or "grade" in narr.lower()) and MARKER not in narr, narr[:80])
    check("none: commentary sources have provenance (no llm_model)", d and "llm_model" not in (d.get("sources") or {}), list((d.get("sources") or {}).keys()) if d else None)

    # copilot answer: deterministic grounded prose
    st, a = call(cop, "POST", "/api/copilot/ask", {"question": "What's the rating and PD?", "reference": ref}, actor="analyst.user")
    ans = a.get("answer", "") if a else ""
    check("none: copilot grounded + non-binding, deterministic text", st == 200 and a["grounded"] and not a["refused"]
          and a["intent"] == "RATING" and MARKER not in ans and len(a["citations"]) >= 1, f"{st} {ans[:80]!r}")

    # the 20 wired advisory capabilities: deterministic path + captured baselines
    baseline = {}
    drive_advisory_caps(ports, "none", ref, doc_id, baseline)

    with MOCK_LOCK:
        calls = MOCK_CALLS
    check("none: ZERO calls hit the external LLM endpoint", calls == 0, f"mock calls={calls}")
    return figs, baseline


def run_configured(ports, none_figs, none_caps, mode="configured"):
    """The model branch. mode "configured": a live (mock) provider, recording every usable answer into
    the cassette. mode "recorded": NO provider — the same calls, in the same order on a fresh stack, are
    answered by replaying that cassette. The recorded run stops after the advisory drive: its outage
    and failing branches belong to a live provider."""
    global MOCK_CALLS, MOCK_FAIL
    orig = f"http://localhost:{ports['origination']}"
    risk = f"http://localhost:{ports['risk']}"
    dec = f"http://localhost:{ports['decision']}"
    cop = f"http://localhost:{ports['copilot']}"
    tag = mode
    model = MODE_MODEL[mode]
    if mode == "recorded":
        print("\n== RECORDED profile (helix.llm.provider=recorded, cassette replay, NO provider, no key) — "
              "the model branch replayed, invariant preserved ==")
    else:
        print("\n== CONFIGURED profile (helix.llm.provider=openai -> local mock) — live model, invariant preserved ==")
    with MOCK_LOCK:
        MOCK_CALLS = 0
        MOCK_FAIL = False
    ref, doc_id = setup_deal(orig, risk)
    before = authoritative(orig, risk, ref)
    check(f"{tag}: deal set up (deterministic rating produced)", before["grade"] is not None, str(before))
    check(f"{tag}: the WHOLE authoritative tuple matches the DEFAULT-profile run (LLM config does not move figures)",
          before == none_figs, f"{tag}={before} none={none_figs}")

    # -- doc-intel on the TEXT-LESS document: a configured model is still NOT asked (it would draft from
    #    a file name). The result is the same synthetic placeholder set as under provider 'none'.
    c0 = clock()
    st, ext0 = call(orig, "POST", f"/api/doc-intel/documents/{doc_id}/extract", actor="doc.intel")
    c1 = clock()
    check(f"{tag}: a text-less document is NOT sent to the model (no call, even with a provider configured)",
          st == 200 and c1 == c0, f"{st} calls {c0}->{c1}")
    assert_synthetic(tag, ext0)
    check(f"{tag}: ...aiStatus UNAVAILABLE with the reason (no source text), not APPLIED",
          (ext0 or {}).get("aiStatus") == "UNAVAILABLE" and "No source text" in ((ext0 or {}).get("aiNote") or ""),
          f"{(ext0 or {}).get('aiStatus')} {(ext0 or {}).get('aiNote')!r}")

    # -- doc-intel on a TEXT-BEARING statement: the usable mock drafts it (AI), still an advisory SUGGESTED
    #    extraction behind a human confirm.
    tdoc = text_doc(orig, ref, "Meridian_FY2025_statement.txt")
    c0 = clock()
    st, ext = call(orig, "POST", f"/api/doc-intel/documents/{tdoc}/extract", actor="doc.intel")
    c1 = clock()
    keys = set(ext.get("fields", {}).keys()) if ext else set()
    check(f"{tag}: doc-intel CALLED the model on the text-bearing statement", answered(c0, c1, "doc-extract"),
          f"calls {c0 if isinstance(c0, int) else ''}->{c1 if isinstance(c1, int) else ''}")
    check(f"{tag}: ...and it is MODEL-drafted (AI): aiStatus APPLIED, not synthetic",
          (ext or {}).get("aiStatus") == "APPLIED" and (ext or {}).get("synthetic") is False,
          str({k: (ext or {}).get(k) for k in ("aiStatus", "synthetic", "model")}))
    dx = audit_event(orig, "Application", ref, "DOC_EXTRACTED")
    check(f"{tag}: its DOC_EXTRACTED is stamped AI/document-intelligence with llmDrafted and modelCall=true",
          dx is not None and dx.get("actorType") == "AI" and dx.get("actor") == "document-intelligence"
          and (dx.get("detail") or {}).get("llmDrafted") is True and (dx.get("detail") or {}).get("modelCall") is True
          and (dx.get("detail") or {}).get("capability") == "document-intelligence",
          f"{None if dx is None else (dx.get('actor'), dx.get('actorType'), dx.get('detail'))}")
    check(f"{tag}: doc-intel used the model text (llm-drafted fields)", "mock_llm_field" in keys or "ai_extraction" in keys, sorted(keys))
    check(f"{tag}: doc-intel model reflects the model that answered ({model})", ext and ext.get("model") == model,
          ext.get("model") if ext else None)
    check(f"{tag}: doc-intel output is STILL an advisory SUGGESTED extraction (not auto-applied)",
          ext and ext["status"] == "SUGGESTED", ext.get("status") if ext else None)
    mid = authoritative(orig, risk, ref)
    check(f"{tag}: figures UNCHANGED by the model's extraction (advisory only)", mid == before, f"{mid} vs {before}")
    # human-confirm gate still required + still does not push into figures
    st, cf = call(orig, "POST", f"/api/doc-intel/extractions/{ext['id']}/confirm", {"note": "reviewed"}, actor="analyst.user")
    check(f"{tag}: extraction requires + accepts a human confirm", st == 200 and cf["status"] == "CONFIRMED" and cf["reviewedBy"] == "analyst.user", f"{st}")
    after_confirm = authoritative(orig, risk, ref)
    check(f"{tag}: figures STILL unchanged after human-confirm (confirm != apply-to-figures)", after_confirm == before,
          f"{after_confirm}")

    # -- commentary: uses model text, still advisory DRAFT gated by maker-checker --
    c0 = clock()
    st, d = call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": "financial_commentary"}, actor="analyst.user")
    c1 = clock()
    narr = d.get("narrative", "") if d else ""
    check(f"{tag}: commentary CALLED the model and used its text", answered(c0, c1, "commentary") and MARKER in narr,
          f"{narr[:60]!r}")
    if mode == "recorded":
        check("recorded: the commentary narrative is a RECORDED answer from the cassette file",
              any(h in narr for h in cassette_heads("commentary")), f"{narr[:80]!r}")
    check(f"{tag}: commentary is still an advisory DRAFT", st == 200 and d["status"] == "DRAFT" and d["advisory"], f"{st}")
    cx = audit_event(dec, "Application", ref, "COMMENTARY_DRAFTED")
    check(f"{tag}: COMMENTARY_DRAFTED is stamped AI/proposal-commentary with modelCall=true",
          cx is not None and cx.get("actorType") == "AI" and cx.get("actor") == "proposal-commentary"
          and (cx.get("detail") or {}).get("modelCall") is True
          and (cx.get("detail") or {}).get("capability") == "proposal-commentary",
          f"{None if cx is None else (cx.get('actor'), cx.get('actorType'), cx.get('detail'))}")
    st, sod = call(dec, "POST", f"/api/commentary/{d['id']}/review", {"approve": True, "note": "x"}, actor="analyst.user")
    check(f"{tag}: commentary maker-checker intact (drafter cannot self-confirm, 403)", sod is not None and st == 403, f"{st}")
    st, reviewed = call(dec, "POST", f"/api/commentary/{d['id']}/review", {"approve": True, "note": "ok"}, actor="credit.officer")
    check(f"{tag}: a distinct human confirms the commentary", st == 200 and reviewed["status"] == "CONFIRMED", f"{st}")

    # -- copilot: uses model text, still non-binding + grounded; action still refused --
    c0 = clock()
    st, a = call(cop, "POST", "/api/copilot/ask", {"question": "What's the rating and PD?", "reference": ref}, actor="analyst.user")
    c1 = clock()
    ans = a.get("answer", "") if a else ""
    check(f"{tag}: copilot CALLED the model and used its text", answered(c0, c1, "copilot") and MARKER in ans,
          f"{ans[:60]!r}")
    check(f"{tag}: copilot answer still grounded + non-binding (citations preserved)",
          st == 200 and a["grounded"] and not a["refused"] and len(a["citations"]) >= 1, f"{st}")
    persona = (a or {}).get("persona")
    kx = audit_event(cop, "Application", ref, "COPILOT_ASK")
    check(f"{tag}: COPILOT_ASK is stamped AI/copilot:<persona> (persona read from the answer) with modelCall=true",
          kx is not None and persona and kx.get("actorType") == "AI" and kx.get("actor") == f"copilot:{persona}"
          and (kx.get("detail") or {}).get("modelCall") is True,
          f"persona={persona} {None if kx is None else (kx.get('actor'), kx.get('actorType'), kx.get('detail'))}")
    c0 = clock()
    st, blk = call(cop, "POST", "/api/copilot/ask", {"question": "Approve this deal now", "reference": ref}, actor="credit.officer")
    c1 = clock()
    check(f"{tag}: copilot guardrail still refuses credit-consequential actions (model never invoked)",
          st == 200 and blk["refused"] and blk["intent"] == "ACTION_BLOCKED" and MARKER not in blk["answer"]
          and c1 == c0, f"{st}")

    # -- INVARIANT: authoritative figures byte-identical before vs after every AI run --
    after = authoritative(orig, risk, ref)
    check(f"{tag}: AUTHORITATIVE figure tuple BYTE-IDENTICAL before vs after the model-drafted outputs",
          after == before, f"before={before} after={after}")

    # -- the advisory capabilities: model called, invariants preserved, audit stamped --
    ctx = drive_advisory_caps(ports, mode, ref, doc_id, none_caps)
    if mode == "recorded":
        return ctx

    # -- fail-soft: mock 5xx (outage) -> graceful deterministic fallback --
    print("\n-- fail-soft: mock LLM returns 5xx (outage) — every capability falls back to deterministic --")
    with MOCK_LOCK:
        MOCK_FAIL = True
    st, a = call(cop, "POST", "/api/copilot/ask", {"question": "Summarise this deal", "reference": ref}, actor="rm.user")
    check("fail-soft: copilot falls back to deterministic (no marker, still grounded)",
          st == 200 and MARKER not in a.get("answer", "") and a["grounded"] and not a["refused"], f"{st} {a.get('answer','')[:60]!r}")
    st, d = call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": "structure_commentary"}, actor="analyst.user")
    check("fail-soft: commentary falls back to deterministic narrative (no marker)",
          st == 200 and MARKER not in d.get("narrative", "") and d["status"] == "DRAFT", f"{st}")
    c0 = mock_calls()
    st, doc2 = call(orig, "POST", f"/api/applications/{ref}/documents", {"fileName": "more_financials_FY23.pdf", "declaredType": None}, actor="analyst.user")
    st, ext2 = call(orig, "POST", f"/api/doc-intel/documents/{doc2['id']}/extract", actor="doc.intel")
    k2 = set(ext2.get("fields", {}).keys()) if ext2 else set()
    check("fail-soft: a text-less doc-intel run is the synthetic placeholder set — and never reached the model",
          st == 200 and ext2["model"] == "doc-intel-synthetic" and "mock_llm_field" not in k2
          and "reporting_period" in k2 and mock_calls() == c0, f"{st} {sorted(k2)} calls {c0}->{mock_calls()}")

    # extended outage coverage across the 20-capability surface (one representative per service)
    advisory_outage(ports, ctx)

    # THE THIRD BRANCH, asserted on every published flag, in both failure shapes.
    failing_branch_flags(ports, ctx, "HTTP 500")
    set_mock(empty=True)
    failing_branch_flags(ports, ctx, "empty reply")
    set_mock(fail=True)

    # figures still unchanged after the full outage sweep
    outage_figs = authoritative(orig, risk, ref)
    check("fail-soft: authoritative rating/pricing/DSCR unchanged through the outage sweep",
          outage_figs == before, f"before={before} outage={outage_figs}")
    with MOCK_LOCK:
        MOCK_FAIL = False


CASSETTE_NOTE = "mock:e2e_llm"


def cassette_origin():
    """What the CONFIGURED phase's recording declares: the bare mock, or its real-shaped wrapping."""
    return ("SYNTHETIC_REAL_SHAPED", REAL_SHAPED_NOTE) if MOCK_SHAPE[0] == "real" else ("MOCK", CASSETTE_NOTE)


def cassette_recorded_checks(ports):
    """After the CONFIGURED phase: the recorder wrote a cassette for every capability in the DECLARED
    manifest, labelled honestly as mock-sourced, with no key, no base-url and no provider model name."""
    d = CASSETTE_DIR[0]
    print(f"\n-- the CONFIGURED phase recorded the cassette ({d}) --")
    files = sorted(f for f in os.listdir(d) if f.endswith(".json"))
    check("record: the manifest is declared and non-empty", len(RECORD_MANIFEST) >= 20, str(len(RECORD_MANIFEST)))
    missing = [c for c in RECORD_MANIFEST if f"{c}.json" not in files]
    check(f"record: a cassette file exists for each of the {len(RECORD_MANIFEST)} manifest capabilities",
          not missing, f"missing {missing}; present {files}")
    bad = []
    for c in RECORD_MANIFEST:
        cas = cassette(c) or {}
        src = cas.get("source") or {}
        if not ((src.get("origin"), src.get("note")) == cassette_origin() and src.get("provider") == "openai"
                and src.get("model") == "mock-llm-model" and cas.get("entries")):
            bad.append((c, src))
    check(f"record: every header reads origin {cassette_origin()[0]}, its note, provider type openai, label mock-llm-model",
          not bad, str(bad[:3]))
    blob = ""
    for f in os.listdir(d):
        p = os.path.join(d, f)
        if os.path.isfile(p):
            with open(p, errors="ignore") as fh:
                blob += fh.read()
    check("record: the API key appears in no cassette file", "test-key-never-logged" not in blob, "KEY LEAKED")
    check("record: the provider base-url appears in no cassette file",
          f"localhost:{ports['mock']}" not in blob, "base-url written")
    amb = [c for c in RECORD_MANIFEST for e in (cassette(c) or {}).get("entries") or [] if e.get("ambiguous")]
    check("record: no key was recorded with two different answers (the mock is deterministic)", not amb, str(amb))


def probe_lane(ports):
    """Probe-and-refuse (scope §5.6, §11): every LLM-hosting service must report the REPLAY lane on the
    cassette directory this phase recorded. A lane that trusts its env var and finds a service on `none`
    would go green while proving nothing."""
    ok = True
    for svc in LLM_SERVICES:
        _, eff = call(f"http://localhost:{ports[svc]}", "GET", "/api/governance/llm/effective")
        eff = eff or {}
        good = (eff.get("lane") == "REPLAY" and eff.get("provider") == "recorded"
                and (eff.get("cassette") or {}).get("dir") == CASSETTE_DIR[0])
        ok = ok and good
        check(f"recorded: {svc} reports lane REPLAY on this cassette directory (probe before running)", good,
              f"{eff}")
    return ok


def provenance_banner():
    heads = {(cassette(c) or {}).get("source", {}).get("origin") for c in RECORD_MANIFEST}
    print(f"\n   RECORDED profile: cassette source = {MOCK_SHAPE[0]}-shaped mock "
          f"(origin {sorted(h for h in heads if h)}) — MECHANISM ONLY, "
          "does not close KNOWN-DEFECTS D5")


def liveness(ports):
    """Fail loudly on any miss (scope §5.6). Per LLM-hosting service: calls == configuredCalls and calls > 0;
    per manifest capability: rows exist on the owning service, every row reads provider=recorded, and at
    least one is a successful replay with model recorded:<label>. Per capability filter, never the
    unfiltered list (capped at 500 rows)."""
    print("\n-- liveness: every call in the RECORDED phase was a cassette hit (no miss, no live call) --")
    for svc in LLM_SERVICES:
        _, s = call(f"http://localhost:{ports[svc]}", "GET", "/api/llm/usage/summary")
        calls, cfg = (s or {}).get("calls"), (s or {}).get("configuredCalls")
        check(f"liveness: {svc} made model calls and every one was a replay hit (calls == configuredCalls > 0)",
              isinstance(calls, int) and calls > 0 and calls == cfg, f"calls={calls} configuredCalls={cfg}")
    for cap in RECORD_MANIFEST:
        svc = CAP_OWNER[cap]
        _, rows = call(f"http://localhost:{ports[svc]}", "GET", f"/api/llm/usage?capability={_q(cap)}")
        rows = rows if isinstance(rows, list) else []
        check(f"liveness: {cap} ({svc}) has ledger rows, ALL provider=recorded, and a successful recorded: replay",
              bool(rows) and all(r.get("provider") == "recorded" for r in rows)
              and any(r.get("success") and r.get("model") == MODE_MODEL["recorded"] for r in rows),
              f"{[(r.get('provider'), r.get('success'), r.get('model'), r.get('error')) for r in rows[:4]]}")
    mp = os.path.join(CASSETTE_DIR[0], "_misses.jsonl")
    misses = open(mp).read().splitlines() if os.path.exists(mp) else []
    check("liveness: ZERO cassette misses in the RECORDED phase (_misses.jsonl empty)", not misses,
          "; ".join(json.loads(m).get("capability", "?") + ":" + json.loads(m).get("key", "")[:12] for m in misses[:6]))


def negative_control(ports):
    """Run AFTER liveness: a prompt nobody recorded must miss, fall back, stamp SYSTEM, and move
    origination's (calls - configuredCalls) from 0 to 1 — proof the liveness check can fail."""
    orig = f"http://localhost:{ports['origination']}"
    print("\n-- negative control: a never-recorded prompt MISSES and the trail says SYSTEM --")
    _, s0 = call(orig, "GET", "/api/llm/usage/summary")
    gap0 = (s0 or {}).get("calls", 0) - (s0 or {}).get("configuredCalls", 0)
    text = f"This sentence was never recorded {uuid.uuid4().hex[:10]} and must miss."
    st, tr = call(orig, "POST", "/api/doc-intel/translate", {"text": text, "targetLanguage": "fr"}, actor="analyst.user")
    check("negative control: translate still answers 200 (fail-soft) with llmDrafted false",
          st == 200 and (tr or {}).get("llmDrafted") is False, f"{st} {tr}")
    ev = audit_event(orig, "Text", "n/a", "TEXT_TRANSLATED")
    check("negative control: TEXT_TRANSLATED is SYSTEM/engine with modelCall=false (branch-true on a miss)",
          ev is not None and ev.get("actorType") == "SYSTEM" and ev.get("actor") == "engine"
          and (ev.get("detail") or {}).get("modelCall") is False,
          f"{None if ev is None else (ev.get('actor'), ev.get('actorType'), ev.get('detail'))}")
    _, rows = call(orig, "GET", "/api/llm/usage?capability=translation")
    top = rows[0] if isinstance(rows, list) and rows else {}
    check("negative control: its ledger row reads provider=recorded, configured=false, error cassette-miss:",
          top.get("provider") == "recorded" and top.get("configured") is False
          and str(top.get("error") or "").startswith("cassette-miss:translation:"), f"{top}")
    _, s1 = call(orig, "GET", "/api/llm/usage/summary")
    gap1 = (s1 or {}).get("calls", 0) - (s1 or {}).get("configuredCalls", 0)
    check("negative control: origination's (calls - configuredCalls) moved from 0 to 1", gap0 == 0 and gap1 == 1,
          f"{gap0} -> {gap1}")
    mp = os.path.join(CASSETTE_DIR[0], "_misses.jsonl")
    last = json.loads(open(mp).read().splitlines()[-1]) if os.path.exists(mp) else {}
    check("negative control: _misses.jsonl names translation and carries the never-recorded text",
          last.get("capability") == "translation" and "never recorded" in (last.get("user") or ""), f"{last}")


def run_recorded(ports, none_figs, none_caps):
    global MOCK_CALLS
    LANE[0] = "recorded"
    try:
        provenance_banner()
        with MOCK_LOCK:
            MOCK_CALLS = 0
        if not probe_lane(ports):
            check("recorded: refusing to run the RECORDED profile — a service is not on the replay lane", False)
            return
        run_configured(ports, none_figs, none_caps, mode="recorded")
        check("recorded: the mock provider received ZERO calls for the whole phase (nothing was live)",
              mock_calls() == 0, f"mock calls={mock_calls()}")
        liveness(ports)
        negative_control(ports)
        provenance_banner()
    finally:
        LANE[0] = "mock"


def llm_env(**kw):
    """A phase's complete LLM env: every key set explicitly, so nothing leaks in from the caller's shell."""
    env = {"HELIX_LLM_PROVIDER": "none", "HELIX_LLM_BASE_URL": "", "HELIX_LLM_API_KEY": "", "HELIX_LLM_MODEL": "",
           "HELIX_LLM_CASSETTE_ENABLED": "false", "HELIX_LLM_CASSETTE_DIR": "", "HELIX_LLM_CASSETTE_MODE": "replay",
           "HELIX_LLM_CASSETTE_MATCH": "exact", "HELIX_LLM_CASSETTE_ORIGIN": "UNDECLARED",
           "HELIX_LLM_CASSETTE_MODEL_LABEL": "", "HELIX_LLM_CASSETTE_NOTE": ""}
    env.update(kw)
    return env


def main():
    ports = pick_ports()
    PORTS.update(ports)
    print(f"== e2e_llm: mock LLM :{ports['mock']} · stack ports {ports} ==")
    start_mock(ports["mock"])
    # HELIX_E2E_LLM_CASSETTE_DIR: record into (and keep) a named, EMPTY directory instead of a temp one.
    keep = os.environ.get("HELIX_E2E_LLM_CASSETTE_DIR")
    if keep:
        os.makedirs(keep, exist_ok=True)
        if [f for f in os.listdir(keep) if not f.startswith(".")]:
            raise SystemExit(f"HELIX_E2E_LLM_CASSETTE_DIR={keep} is not empty; a recording never appends to "
                             "another run's cassettes")
    CASSETTE_DIR[0] = os.path.abspath(keep) if keep else tempfile.mkdtemp(prefix="helix-llm-cassettes-")
    print(f"   cassette directory: {CASSETTE_DIR[0]}  (shape: {MOCK_SHAPE[0]})")
    try:
        # DEFAULT profile
        dd1 = start_stack(ports, llm_env())
        none_figs, none_caps = run_none(ports)
        stop_stack()
        shutil.rmtree(dd1, ignore_errors=True)

        # CONFIGURED profile (fresh DB, fresh ports reused). It also RECORDS every usable mock answer
        # into the cassette directory — the source the RECORDED profile replays.
        dd2 = start_stack(ports, llm_env(
            HELIX_LLM_PROVIDER="openai",
            HELIX_LLM_BASE_URL=f"http://localhost:{ports['mock']}",
            HELIX_LLM_API_KEY="test-key-never-logged",
            HELIX_LLM_MODEL="mock-llm-model",
            HELIX_LLM_TIMEOUT_MS="8000",
            HELIX_LLM_CASSETTE_ENABLED="true", HELIX_LLM_CASSETTE_MODE="record",
            HELIX_LLM_CASSETTE_DIR=CASSETTE_DIR[0], HELIX_LLM_CASSETTE_ORIGIN=cassette_origin()[0],
            HELIX_LLM_CASSETTE_MODEL_LABEL="mock-llm-model", HELIX_LLM_CASSETTE_NOTE=cassette_origin()[1],
        ))
        run_configured(ports, none_figs, none_caps)
        stop_stack()
        shutil.rmtree(dd2, ignore_errors=True)
        cassette_recorded_checks(ports)

        # RECORDED profile (fresh DB): provider=recorded, no base-url, no key — every model answer is a
        # cassette replay, and the advisory invariant is re-checked against the none baseline.
        dd3 = start_stack(ports, llm_env(
            HELIX_LLM_PROVIDER="recorded",
            HELIX_LLM_CASSETTE_ENABLED="true", HELIX_LLM_CASSETTE_MODE="replay",
            HELIX_LLM_CASSETTE_DIR=CASSETTE_DIR[0],
        ))
        run_recorded(ports, none_figs, none_caps)
        stop_stack()
        shutil.rmtree(dd3, ignore_errors=True)
    finally:
        stop_stack()
        if (FAIL or keep) and CASSETTE_DIR[0]:
            print(f"   (cassettes and _misses.jsonl kept: {CASSETTE_DIR[0]})")
        elif CASSETTE_DIR[0]:
            shutil.rmtree(CASSETTE_DIR[0], ignore_errors=True)

    print(f"\n== e2e_llm: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    try:
        main()
    finally:
        stop_stack()
