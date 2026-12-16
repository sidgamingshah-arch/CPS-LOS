#!/usr/bin/env python3
"""
CAM Annexure engine (CLoM R1-09) — e2e.

decision-service gained ONE governed authoring engine for every CAM-annexure type
(CRI sheet · industry-scenario · ESG · exchange-risk · project-deferment · group-analysis),
driven by the ANNEXURE_TYPE master (config-as-data — a new type is a new master row, NOT a
code change; the six rows are also seeded additively by config-service's MasterSeeder). An
annexure is an advisory authoring artefact attached to a deal/proposal: an author drafts the
sections (optionally with a governed AI draft at the LLM boundary), then the workflow routes
DRAFT -> SUBMITTED -> REVIEWED -> APPROVED (or -> REJECTED) with maker-checker SoD at each gate.
It NEVER moves the subject deal's authoritative grade / PD / spread.

Proves:
  - the ANNEXURE_TYPE master types are listed (seeded / master-driven, NOT code);
  - creating EACH of the six types materialises its section skeleton from the master, with the
    master version pinned (typeVersion >= 1);
  - DRAFT -> SUBMITTED -> REVIEWED -> APPROVED works end-to-end;
  - review BY AUTHOR -> 403 (SoD reviewer != author), annexure untouched;
  - approve BY AUTHOR -> 403 (SoD approver != author), annexure untouched;
  - reject without a reason -> 400; reject with a reason -> REJECTED;
  - CRUCIALLY: the subject application's authoritative grade / PD / spread is BYTE-IDENTICAL
    before vs after the whole annexure lifecycle;
  - the create / submit / review / approve gates each stamp an audit HUMAN event;
  - PERSISTED SECTION PROVENANCE (section 7, shared stack, provider none): an untouched annexure
    states none; the section an author changes is {source AUTHOR, llmDrafted false, by the author,
    at} and ONLY that section, though the save re-posts every section; a whole-form save that
    changes nothing leaves provenance byte-identical; aiDraft=true writes no AI entry and no
    ANNEXURE_AI_DRAFTED event; a section cleared to empty loses its entry;
  - WITH A MOCK MODEL (section 8, a PRIVATE decision-service on a free port over a scratch DB, its
    config-service a local mock, its grounding reads on the shared stack): the sections the model
    filled are {source AI, llmDrafted true, by ai:cam-annexure, model, at}, exactly the ones the
    ANNEXURE_AI_DRAFTED event names; a whole-form save of the unchanged form KEEPS them (model text
    is never re-attributed to the author); rewriting one flips only that section to AUTHOR;
  - and the subject deal's authoritative rating / pricing stays byte-identical throughout.

This suite is registered in run_regression (runs against the live gateway). Section 8 needs the
decision-service jar built from this tree (decision-service/target/decision-service.jar).
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
PASS, FAIL = 0, 0
NONCE = str(int(time.time()))

AUTHOR = "rm.user"
REVIEWER = "credit.officer"
APPROVER = "credit.committee"
M_MAKER = "annexure.master.maker"
M_CHECKER = "annexure.master.checker"

ANNEXURE_TYPES = {
    "CRI_SHEET": ["borrower_profile", "exposure_summary", "rating_summary", "key_risks", "recommendation"],
    "INDUSTRY_SCENARIO": ["industry_overview", "demand_supply", "regulatory_landscape", "outlook", "borrower_positioning"],
    "ESG_ASSESSMENT": ["environmental", "social", "governance", "esg_risk_rating", "mitigants"],
    "EXCHANGE_RISK": ["fx_exposure", "hedging_policy", "natural_hedge", "stress_scenario", "residual_risk"],
    "PROJECT_DEFERMENT": ["project_status", "deferment_reason", "revised_timeline", "cost_overrun", "impact_on_repayment"],
    "GROUP_ANALYSIS": ["group_structure", "intra_group_exposure", "group_financials", "related_party", "group_risk_assessment"],
}


def call(method, path, body=None, actor="ops.admin"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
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


def msg_of(b):
    return (b.get("message") if isinstance(b, dict) else str(b)) or ""


def seed_annexure_type(key, section_keys):
    """Submit + approve (maker != checker) so the ANNEXURE_TYPE row is ACTIVE for runtime reads.
    Idempotent enough for a shared DB: re-seeding an existing key simply advances its version."""
    payload = {"label": key.replace("_", " ").title(),
               "sections": [{"key": sk, "title": sk.replace("_", " ").title()} for sk in section_keys]}
    st, rec = call("POST", "/config/api/masters/ANNEXURE_TYPE", {"recordKey": key, "payload": payload}, actor=M_MAKER)
    rec = must(st, rec, f"seed ANNEXURE_TYPE/{key}")
    st, ap = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=M_CHECKER)
    must(st, ap, f"approve ANNEXURE_TYPE/{key}")


def line(v):
    return {"value": v, "sourceDocument": "anx.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def rated_deal(suffix, amount):
    """cp -> app -> spread -> confirm -> rate -> rating/confirm; returns the app ref."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Annexure {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"ANX{suffix}{NONCE}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    ref = must(st, app, "app")["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    return ref


# ============================================================ 0. seed + list the ANNEXURE_TYPE master
print("== 0. ANNEXURE_TYPE master (config-as-data): seed the six types + list them ==")
for key, secs in ANNEXURE_TYPES.items():
    seed_annexure_type(key, secs)
st, listed = call("GET", "/config/api/masters/ANNEXURE_TYPE")
listed = must(st, listed, "list ANNEXURE_TYPE")
listed_keys = {r.get("recordKey") for r in listed}
check("all six ANNEXURE_TYPE master types are listed",
      set(ANNEXURE_TYPES).issubset(listed_keys), sorted(listed_keys))

# ============================================================ 1. a rated deal (authoritative figures)
print("\n== 1. Setup: a rated deal with an authoritative grade / PD / spread ==")
REF = rated_deal("R1", 500_000_000)
st, risk0 = call("GET", f"/risk/api/risk/{REF}")
risk0 = must(st, risk0, "risk summary before")
st, env0 = call("GET", f"/origination/api/applications/{REF}/envelope")
env0 = must(st, env0, "envelope before")
RISK_SNAP = json.dumps(risk0, sort_keys=True)
ENV_SNAP = json.dumps(env0, sort_keys=True)
check("authoritative grade present on the subject deal",
      risk0.get("rating") and risk0["rating"].get("finalGrade") is not None, str(risk0.get("rating"))[:120])
check("authoritative spread ratios present on the subject deal",
      env0.get("ratios") is not None, str(env0.get("ratios"))[:120])

# ============================================================ 2. create each type -> DRAFT + sections
print("\n== 2. Create EACH annexure type -> DRAFT with sections materialised + version pinned ==")
created = {}
for key, expected_secs in ANNEXURE_TYPES.items():
    st, a = call("POST", "/decision/api/annexures",
                 {"annexureType": key, "subjectType": "APPLICATION", "subjectRef": REF,
                  "title": f"{key} for {REF}"}, actor=AUTHOR)
    a = must(st, a, f"create {key}")
    created[key] = a["annexureRef"]
    ok_ref = a["annexureRef"].startswith("ANX-") and len(a["annexureRef"]) == 10
    ok_draft = a["status"] == "DRAFT"
    ok_author = a["author"] == AUTHOR
    ok_ver = a.get("typeVersion", 0) >= 1
    ok_adv = a.get("advisory") is True
    ok_secs = set((a.get("sections") or {}).keys()) == set(expected_secs)
    check(f"{key}: ANX-* ref · DRAFT · author=X-Actor · advisory · typeVersion pinned · sections materialised",
          ok_ref and ok_draft and ok_author and ok_ver and ok_adv and ok_secs,
          f"ref={a['annexureRef']} status={a['status']} v={a.get('typeVersion')} secs={list((a.get('sections') or {}).keys())}")

CRI = created["CRI_SHEET"]

# ============================================================ 3. full lifecycle + SoD on CRI_SHEET
print("\n== 3. CRI_SHEET: edit -> submit -> review (author->403) -> approve (author->403) -> APPROVED ==")
# author edits a section
st, a = call("PUT", f"/decision/api/annexures/{CRI}/sections",
             {"sections": {"recommendation": {"title": "Recommendation", "content": "Recommend approval within appetite."}}},
             actor=AUTHOR)
must(st, a, "edit sections")

# a non-author cannot edit (author-only edit gate)
st, b = call("PUT", f"/decision/api/annexures/{CRI}/sections",
             {"sections": {"key_risks": {"title": "Key risks", "content": "hijack"}}}, actor=REVIEWER)
check("edit by a non-author -> 403 (author-only)", st == 403, f"HTTP {st} {b}")

st, a = call("POST", f"/decision/api/annexures/{CRI}/submit", actor=AUTHOR)
a = must(st, a, "submit")
check("submit -> SUBMITTED", a["status"] == "SUBMITTED", a["status"])

# SoD: reviewer must differ from author.
st, b = call("POST", f"/decision/api/annexures/{CRI}/review", {"notes": "self"}, actor=AUTHOR)
check("review by author -> 403 (SoD reviewer != author)", st == 403, f"HTTP {st} {b}")
check("...403 is a segregation-of-duties denial",
      "segregation of duties" in msg_of(b) or "differ from the author" in msg_of(b), msg_of(b))
st, chk = call("GET", f"/decision/api/annexures/{CRI}")
check("annexure untouched by the forbidden review", chk["status"] == "SUBMITTED", chk["status"])

st, a = call("POST", f"/decision/api/annexures/{CRI}/review", {"notes": "looks good"}, actor=REVIEWER)
a = must(st, a, "review by reviewer")
check("review by a non-author -> REVIEWED", a["status"] == "REVIEWED", a["status"])
check("reviewer stamped", a.get("reviewer") == REVIEWER, str(a.get("reviewer")))

# SoD: approver must differ from author.
st, b = call("POST", f"/decision/api/annexures/{CRI}/approve", {"notes": "self"}, actor=AUTHOR)
check("approve by author -> 403 (SoD approver != author)", st == 403, f"HTTP {st} {b}")
st, chk = call("GET", f"/decision/api/annexures/{CRI}")
check("annexure untouched by the forbidden approve", chk["status"] == "REVIEWED", chk["status"])

st, a = call("POST", f"/decision/api/annexures/{CRI}/approve", {"notes": "approved"}, actor=APPROVER)
a = must(st, a, "approve")
check("approve by a non-author -> APPROVED", a["status"] == "APPROVED", a["status"])
check("approvedBy stamped", a.get("approvedBy") == APPROVER, str(a.get("approvedBy")))

# ============================================================ 4. reject flow (mandatory reason)
print("\n== 4. ESG_ASSESSMENT: submit -> reject (reason mandatory) ==")
ESG = created["ESG_ASSESSMENT"]
must(*call("POST", f"/decision/api/annexures/{ESG}/submit", actor=AUTHOR)[:2], "submit ESG")
st, b = call("POST", f"/decision/api/annexures/{ESG}/reject", {"reason": ""}, actor=REVIEWER)
check("reject without a reason -> 400 (reason mandatory)", st == 400, f"HTTP {st} {b}")
st, b = call("POST", f"/decision/api/annexures/{ESG}/reject", {"reason": "insufficient ESG data"}, actor=AUTHOR)
check("reject by author -> 403 (SoD)", st == 403, f"HTTP {st} {b}")
st, r = call("POST", f"/decision/api/annexures/{ESG}/reject", {"reason": "insufficient ESG data"}, actor=REVIEWER)
r = must(st, r, "reject ESG")
check("reject with a reason -> REJECTED", r["status"] == "REJECTED" and r.get("rejectReason") == "insufficient ESG data",
      f"{r['status']} / {r.get('rejectReason')}")

# ============================================================ 5. listing + audit HUMAN on the gates
print("\n== 5. Listing + audit HUMAN on the gates ==")
st, bysubj = call("GET", f"/decision/api/annexures?subjectRef={REF}")
bysubj = must(st, bysubj, "list by subject")
check("subject listing returns all six annexures", len(bysubj) >= 6, len(bysubj))
st, byapproved = call("GET", "/decision/api/annexures?status=APPROVED")
byapproved = must(st, byapproved, "list by status")
check("status=APPROVED listing returns the CRI_SHEET", any(x["annexureRef"] == CRI for x in byapproved),
      [x["annexureRef"] for x in byapproved][:8])

st, aud = call("GET", f"/decision/api/audit/subject?type=Annexure&id={CRI}")
aud = must(st, aud, "audit subject")
types = [x.get("eventType") for x in aud]
check("ANNEXURE_CREATED + SUBMITTED + REVIEWED + APPROVED audited",
      {"ANNEXURE_CREATED", "ANNEXURE_SUBMITTED", "ANNEXURE_REVIEWED", "ANNEXURE_APPROVED"}.issubset(set(types)), types)
check("every annexure audit event on the gates is actorType HUMAN",
      all(x.get("actorType") == "HUMAN" for x in aud), [(x.get("eventType"), x.get("actorType")) for x in aud])

# ============================================================ 6. the advisory invariant
print("\n== 6. INVARIANT: subject deal grade / PD / spread BYTE-IDENTICAL after the annexure lifecycle ==")
st, risk1 = call("GET", f"/risk/api/risk/{REF}")
risk1 = must(st, risk1, "risk summary after")
st, env1 = call("GET", f"/origination/api/applications/{REF}/envelope")
env1 = must(st, env1, "envelope after")
check("authoritative grade / PD / capital / pricing byte-identical before/after the annexure lifecycle",
      json.dumps(risk1, sort_keys=True) == RISK_SNAP, "risk summary mutated")
check("authoritative spread / ratios byte-identical before/after the annexure lifecycle",
      json.dumps(env1, sort_keys=True) == ENV_SNAP, "spread mutated")


# ============================================================ 7. persisted section provenance
print("\n== 7. Section provenance is PERSISTED per section, and moves only when content moves ==")
# The screen used to show AI only for sections it had watched a model fill in THIS browser session,
# because the record carried no per-section provenance at all. It now does — and it must follow what
# the content BECAME, not what the request carried: the screen posts EVERY section on every save
# (and again on the draft call), so a key's presence is not an author's edit.
st, llm_cfg = call("GET", "/config/api/governance/llm/config")
provider = (llm_cfg or {}).get("provider") if st == 200 and isinstance(llm_cfg, dict) else None
check("the effective LLM provider is readable", provider is not None, f"{st} {llm_cfg}")

PROV = created["INDUSTRY_SCENARIO"]          # a DRAFT no earlier section touched
PROV_KEYS = ANNEXURE_TYPES["INDUSTRY_SCENARIO"]
st, p0 = call("GET", f"/decision/api/annexures/{PROV}")
p0 = must(st, p0, "untouched annexure")
check("an untouched annexure states NO provenance for any section (no entry = NOT STATED), rather "
      "than claiming an author or a model wrote empty template sections",
      not (p0.get("sectionProvenance") or {}), str(p0.get("sectionProvenance")))


def whole_form(contents):
    """What the screen sends: EVERY section, keyed as the record keys them."""
    return {k: {"title": k.replace("_", " ").title(), "content": contents.get(k, "")} for k in PROV_KEYS}


EDITED = "outlook"
TEXT = "Demand outlook stable; capacity additions absorbed within the forecast window."
st, p1 = call("PUT", f"/decision/api/annexures/{PROV}/sections",
              {"sections": whole_form({EDITED: TEXT})}, actor=AUTHOR)
p1 = must(st, p1, "author edits one section through a whole-form save")
prov1 = p1.get("sectionProvenance") or {}
e1 = prov1.get(EDITED) or {}
check("the section the author actually changed is stamped {source AUTHOR, llmDrafted false, by the "
      "author, at}", e1.get("source") == "AUTHOR" and e1.get("llmDrafted") is False
      and e1.get("by") == AUTHOR and bool(e1.get("at")), str(e1))
check("...and ONLY that section: the four sections the whole-form save re-posted EMPTY get no entry "
      "(an empty string is never attributed to the author)",
      set(prov1) == {EDITED}, str(sorted(prov1)))

# Re-post the whole form unchanged, with whitespace noise on the edited section.
st, p2 = call("PUT", f"/decision/api/annexures/{PROV}/sections",
              {"sections": whole_form({EDITED: "  " + TEXT.replace(" ", "  ") + "\n"})}, actor=AUTHOR)
p2 = must(st, p2, "whole-form save, nothing changed")
check("a whole-form save that changes nothing (whitespace aside) leaves provenance byte-identical — "
      "same entry, same timestamp, no new keys",
      json.dumps(p2.get("sectionProvenance"), sort_keys=True) == json.dumps(prov1, sort_keys=True),
      f"{prov1} -> {p2.get('sectionProvenance')}")

st, aud_before = call("GET", f"/decision/api/audit/subject?type=Annexure&id={PROV}")
aud_before = must(st, aud_before, "annexure trail before the draft call")
st, p3 = call("PUT", f"/decision/api/annexures/{PROV}/sections",
              {"sections": whole_form({EDITED: TEXT}), "aiDraft": True}, actor=AUTHOR)
p3 = must(st, p3, "aiDraft=true")
st, aud_after = call("GET", f"/decision/api/audit/subject?type=Annexure&id={PROV}")
aud_after = must(st, aud_after, "annexure trail after the draft call")
new_ai = [e for e in aud_after if e.get("eventType") == "ANNEXURE_AI_DRAFTED"
          and e.get("id") not in {x.get("id") for x in aud_before}]
prov3 = p3.get("sectionProvenance") or {}
ai_entries = {k: v for k, v in prov3.items() if (v or {}).get("source") == "AI"}
if provider == "none":
    check("aiDraft=true on provider none writes NO AI entry — no model answered, so no section may "
          "claim one did", not ai_entries and set(prov3) == {EDITED}, str(prov3))
    check("...and no ANNEXURE_AI_DRAFTED event — the trail and the per-section record agree",
          not new_ai, str([(e.get("eventType"), e.get("detail")) for e in new_ai]))
    check("...and the empty sections are still empty for the author to write",
          all(not str(((p3.get("sections") or {}).get(k) or {}).get("content") or "").strip()
              for k in PROV_KEYS if k != EDITED), "an empty section was filled")
else:
    print(f"  NOTE  provider is {provider!r}: asserting the AI entries against this run's own "
          f"ANNEXURE_AI_DRAFTED event instead of the provider-none value")
    drafted = set((new_ai[0].get("detail") or {}).get("sections") or []) if new_ai else set()
    check("the AI entries are exactly the sections this run's ANNEXURE_AI_DRAFTED event names",
          set(ai_entries) == drafted, f"{sorted(ai_entries)} vs {sorted(drafted)}")

st, p4 = call("PUT", f"/decision/api/annexures/{PROV}/sections",
              {"sections": whole_form({})}, actor=AUTHOR)
p4 = must(st, p4, "author clears the section")
check("an author who clears a section to empty leaves no entry for it — there is no text left to "
      "attribute, so it reads NOT STATED again",
      EDITED not in (p4.get("sectionProvenance") or {}), str(p4.get("sectionProvenance")))

st, risk7 = call("GET", f"/risk/api/risk/{REF}")
risk7 = must(st, risk7, "risk summary after the provenance section")
# Non-vacuous on what this subject actually has: rated_deal() rates and confirms the deal but never
# prices it, so the summary's pricing is legitimately empty — the invariant below is still a real
# comparison as long as a rating of record (grade + PD) is present in both snapshots.
_r7 = risk7.get("rating") or {}
check("non-vacuous: the subject deal's risk summary carries a rating of record (grade + PD)",
      bool(_r7.get("finalGrade") or _r7.get("grade")) and _r7.get("pd") is not None, str(risk7)[:160])
check("INVARIANT: the authoritative rating / pricing is byte-identical after every provenance step",
      json.dumps(risk7, sort_keys=True) == RISK_SNAP, "risk summary mutated")


# ============================================================ 8. a model draft survives a re-save
print("\n== 8. With a (mock) model: AI entries for exactly what it filled, surviving a whole-form "
      "save, and only the section the author rewrites flips to AUTHOR ==")
# The shared stack runs provider none, and switching its LLM_CONFIG would change every other suite.
# So this runs against a PRIVATE decision-service on an OS-assigned free port (never 8080-8093 /
# 8101-8110), over a scratch database, whose config-service is a local mock that serves one
# ANNEXURE_TYPE record and nothing else (so the boot helix.llm.* config — the mock model — is the
# effective one), and whose origination / risk reads go to the shared stack for grounding only.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOCK_TYPE = f"HXANXMOCK{NONCE}"
MOCK_SECTIONS = [("alpha", "Alpha"), ("beta", "Beta"), ("gamma", "Gamma")]
MOCK_MODEL = "mock-annexure-model"
MOCK_CALLS = [0]
MOCK_TEXT = "MOCKLLM advisory draft, grounded in the supplied facts and quoting no new figure."


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class MockUpstream(BaseHTTPRequestHandler):
    """GET  /api/masters/ANNEXURE_TYPE/<MOCK_TYPE> -> one annexure type; any other GET -> 404.
       POST .../chat/completions                    -> an OpenAI-shaped chat completion.
       Any other POST                               -> 404 (and is not counted as a model call)."""

    def log_message(self, *args):
        pass

    def _send(self, status, obj):
        raw = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _drain(self):
        # Spring's client streams the body chunked (no Content-Length); read it either way.
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            while True:
                size_line = self.rfile.readline()
                try:
                    size = int(size_line.strip().split(b";", 1)[0], 16)
                except ValueError:
                    return
                if size == 0:
                    self.rfile.readline()
                    return
                self.rfile.read(size)
                self.rfile.readline()
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length:
            self.rfile.read(length)

    def do_GET(self):
        if self.path.split("?")[0] == f"/api/masters/ANNEXURE_TYPE/{MOCK_TYPE}":
            self._send(200, {"id": 1, "masterType": "ANNEXURE_TYPE", "recordKey": MOCK_TYPE,
                             "version": 1, "payload": {"sections": [
                                 {"key": k, "title": t} for k, t in MOCK_SECTIONS]}})
        else:
            self._send(404, {"message": "not served by the annexure mock"})

    def do_POST(self):
        self._drain()
        if not self.path.split("?")[0].endswith("/chat/completions"):
            self._send(404, {"message": "not served by the annexure mock"})
            return
        MOCK_CALLS[0] += 1
        self._send(200, {"model": MOCK_MODEL, "choices": [
            {"index": 0, "message": {"role": "assistant", "content": MOCK_TEXT}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}})


def private_call(base, method, path, body=None, actor=AUTHOR):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, txt
    except Exception as e:
        return 0, str(e)


jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
check("the decision-service jar is built (the private instance runs THIS build)", os.path.exists(jar), jar)
if os.path.exists(jar):
    mock_port, svc_port = _free_port(), _free_port()
    mock = ThreadingHTTPServer(("127.0.0.1", mock_port), MockUpstream)
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    scratch = tempfile.mkdtemp(prefix="helix-annexure-mock-")
    env = dict(os.environ, SERVER_PORT=str(svc_port), HELIX_DATA_DIR=scratch,
               HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"),
               CONFIG_SERVICE_URL=f"http://127.0.0.1:{mock_port}",
               HELIX_LLM_PROVIDER="openai", HELIX_LLM_BASE_URL=f"http://127.0.0.1:{mock_port}",
               HELIX_LLM_API_KEY="test-key-not-a-secret", HELIX_LLM_MODEL=MOCK_MODEL,
               HELIX_LLM_TIMEOUT_MS="8000")
    log_path = os.path.join(scratch, "decision.log")
    log = open(log_path, "w")
    proc = subprocess.Popen(["java", "-jar", jar], env=env, stdout=log, stderr=subprocess.STDOUT,
                            cwd=scratch)
    base = f"http://127.0.0.1:{svc_port}"
    try:
        up = False
        deadline = time.time() + 150
        while time.time() < deadline and proc.poll() is None:
            try:
                with urllib.request.urlopen(base + "/actuator/health", timeout=3) as r:
                    if r.status == 200:
                        up = True
                        break
            except Exception:
                time.sleep(1.5)
        check("the private decision-service came up on its free port", up, f"see {log_path}")
        if up:
            st, m = private_call(base, "POST", "/api/annexures",
                                 {"annexureType": MOCK_TYPE, "subjectType": "APPLICATION",
                                  "subjectRef": REF, "title": "provenance probe"})
            check("create on the private service materialises the mock type's three sections",
                  st == 200 and isinstance(m, dict)
                  and list((m.get("sections") or {}).keys()) == [k for k, _ in MOCK_SECTIONS],
                  f"{st} {m}")
            mref = m.get("annexureRef") if isinstance(m, dict) else None

            def form(contents):
                return {k: {"title": t, "content": contents.get(k, "")} for k, t in MOCK_SECTIONS}

            # The author writes alpha and asks for a draft of the rest — one whole-form call, as
            # the screen sends it.
            calls0 = MOCK_CALLS[0]
            st, m1 = private_call(base, "PUT", f"/api/annexures/{mref}/sections",
                                  {"sections": form({"alpha": "Author-written alpha."}),
                                   "aiDraft": True})
            pv1 = (m1 or {}).get("sectionProvenance") or {} if st == 200 else {}
            check("the mock model was actually called for the empty sections",
                  st == 200 and MOCK_CALLS[0] - calls0 == 2, f"{st} calls={MOCK_CALLS[0] - calls0}")
            check("the author's section is AUTHOR, by the author",
                  (pv1.get("alpha") or {}).get("source") == "AUTHOR"
                  and (pv1.get("alpha") or {}).get("by") == AUTHOR, str(pv1.get("alpha")))
            check("each section the model filled is {source AI, llmDrafted true, by ai:cam-annexure, "
                  "model, at}",
                  all((pv1.get(k) or {}).get("source") == "AI"
                      and (pv1.get(k) or {}).get("llmDrafted") is True
                      and (pv1.get(k) or {}).get("by") == "ai:cam-annexure"
                      and (pv1.get(k) or {}).get("model") == MOCK_MODEL
                      and bool((pv1.get(k) or {}).get("at")) for k in ("beta", "gamma")),
                  str(pv1))
            st, maud = private_call(base, "GET", f"/api/audit/subject?type=Annexure&id={mref}")
            drafted_events = [e for e in (maud or []) if e.get("eventType") == "ANNEXURE_AI_DRAFTED"]
            check("...and they are exactly the sections the ANNEXURE_AI_DRAFTED event names, stamped AI",
                  len(drafted_events) == 1 and drafted_events[0].get("actorType") == "AI"
                  and set((drafted_events[0].get("detail") or {}).get("sections") or [])
                  == {"beta", "gamma"}, str([(e.get("actorType"), e.get("detail")) for e in drafted_events]))

            # THE CORRECTION: the screen re-posts every section on the next save. Model text the
            # author did not touch must not become the author's.
            cur = {k: str(((m1 or {}).get("sections") or {}).get(k, {}).get("content") or "")
                   for k, _ in MOCK_SECTIONS}
            st, m2 = private_call(base, "PUT", f"/api/annexures/{mref}/sections",
                                  {"sections": form(cur)})
            pv2 = (m2 or {}).get("sectionProvenance") or {} if st == 200 else {}
            check("a whole-form save of the unchanged form keeps the AI entries — model text is never "
                  "re-attributed to the author because the screen re-posted it",
                  st == 200 and json.dumps(pv2, sort_keys=True) == json.dumps(pv1, sort_keys=True),
                  f"{pv1} -> {pv2}")

            cur["beta"] = "The author rewrote beta in their own words."
            st, m3 = private_call(base, "PUT", f"/api/annexures/{mref}/sections",
                                  {"sections": form(cur)})
            pv3 = (m3 or {}).get("sectionProvenance") or {} if st == 200 else {}
            check("an author edit over an AI section flips THAT section to AUTHOR, by the author",
                  (pv3.get("beta") or {}).get("source") == "AUTHOR"
                  and (pv3.get("beta") or {}).get("llmDrafted") is False
                  and (pv3.get("beta") or {}).get("by") == AUTHOR, str(pv3.get("beta")))
            check("...and ONLY that section: alpha and gamma keep their entries byte-identical",
                  pv3.get("alpha") == pv1.get("alpha") and pv3.get("gamma") == pv1.get("gamma"),
                  f"{pv1} -> {pv3}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except Exception:
            proc.kill()
        log.close()
        mock.shutdown()
        shutil.rmtree(scratch, ignore_errors=True)

st, risk8 = call("GET", f"/risk/api/risk/{REF}")
risk8 = must(st, risk8, "risk summary after the mock-model section")
check("INVARIANT: the subject deal's authoritative rating / pricing (read by the private instance for "
      "grounding only) is byte-identical after the model-drafted annexure",
      json.dumps(risk8, sort_keys=True) == RISK_SNAP, "risk summary mutated")

print(f"\nannexures e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
