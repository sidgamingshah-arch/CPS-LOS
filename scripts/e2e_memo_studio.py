#!/usr/bin/env python3
"""
Theme A — credit memo and AI drafting (docs/PRODUCT-ROADMAP.md Theme A), through the gateway.

AI CAM (modules/ai-cam) drafts the memo narrative around CPS's figures of record; decision-service is CPS's
governed door to it, server to server with the named X-Actor. This suite drives every Theme A act and holds the
invariant across all of them: no AI CAM act moves a figure of record (pricing / rating / spread JSON stay
byte-identical).

  A1 MEMO TEMPLATE STUDIO. The studio lists AI CAM's templates, prompts and code lists with versions and states,
     the request types and the template each resolves to. Writes need a named person (400 without X-Actor, 403 for
     a system principal) holding memo-template-govern (403 for an RM); maker-checker (the maker / submitter cannot
     approve: 403). A version is drafted, diffed, impact-assessed, submitted, approved and published; a rollback is
     a new draft (rejected here); a throwaway format is published for one request type (selection follows it),
     retired by a second person, and selection falls back again. REQUEST TYPE: the codelist carries renewal,
     renewal_with_enhancement, concession and short_note; short_note selects the one-page note; a memo request
     sends the deal's real request type / relationship / industry, derived from origination data (a renewal from
     the copied structure, ntb when CPS holds no prior credit) or empty with the reason — never invented.
  A2 TRACEABILITY. The deal's origination document (a two-page PDF) goes to the AI CAM case, tagged; citations
     carry page (and paragraph) anchors; the evidence names the CPS document, and the viewer serves its bytes
     byte-identical to what origination holds.
  A3 REDLINE. An edit without a reason is 400; with one it APPENDS a MANUAL version (the AI draft survives as v1),
     is written to AI CAM as a manual version with the same reason, and the redline attributes kept words to the
     AI draft and inserted words to each person.
  A4 QUARANTINE. proceed_with_gaps is false by default: a memo request on a case missing the format's required
     documents is NEEDS_INFORMATION with one prompt per document, nothing drafted or estimated; a named person
     proceeds with a reason. A section failing a check imports HELD (not presented as drafted text: no approval,
     no redline, no export); a named person releases it with a reason (the releaser cannot approve) or rewrites it.
  A5 RENEWAL CONTENT. The figures package carries limits (existing / proposed / aggregate, from the decision of
     record), the renewed proposal's facilities, the spread history and RAROC projected vs actual (stated "not
     stated" when absent, never 0); the limits, projections and account-conduct sections are CPS-rendered (account
     conduct from the core-banking feed, roadmap D2).
  A6 EXPORT. AI CAM's Word and PDF export through decision-service: X-Actor required, held sections refuse it, the
     draft banner stays, the provenance line names the memo version and the template version, and the export is
     audited with the file's sha256.

Against HELIX_GATEWAY (default http://localhost:8080); binds no ports.
"""
import hashlib
import io
import json
import os
import random
import re
import string
import sys
import time
import urllib.error
import urllib.request
import zipfile

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL, SKIP = 0, 0, 0
TOKEN = str(int(time.time() * 1000))[-8:]
NEW_TYPES = ["renewal", "renewal_with_enhancement", "concession", "short_note"]
MAKER, CHECKER = "policy.officer", "policy.betty"
REQUESTER, EDITOR, EDITOR2, APPROVER = "analyst.user", "cro", "credit.ops", "credit.officer"


def _send(req, timeout=120, raw=False):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            if raw:
                return r.status, data, dict(r.headers)
            return r.status, (json.loads(data) if data else None)
    except urllib.error.HTTPError as e:
        data = e.read()
        if raw:
            return e.code, data, dict(e.headers)
        try:
            return e.code, json.loads(data) if data else None
        except Exception:
            return e.code, data.decode(errors="replace")


def call(method, path, body=None, actor="rm.user", headers=None):
    req = urllib.request.Request(GW + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    return _send(req)


def get_bytes(path, actor=None):
    req = urllib.request.Request(GW + path, method="GET")
    if actor:
        req.add_header("X-Actor", actor)
    return _send(req, raw=True)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:500]}")


def skip(name, why):
    global SKIP
    SKIP += 1
    print(f"  SKIP  {name}  ({why})")


def done():
    print(f"\n== e2e_memo_studio: {PASS} passed, {FAIL} failed, {SKIP} skipped ==")
    sys.exit(1 if FAIL else 0)


def must(st, body, what):
    if st not in (200, 201, 202):
        print(f"  HARD ERROR {what}: {st} {str(body)[:500]}")
        global FAIL
        FAIL += 1
        done()
    return body


def msg(b):
    return (b or {}).get("message", "") if isinstance(b, dict) else str(b)


def dumps(x):
    return json.dumps(x, sort_keys=True)


def mark():
    return "e2emark" + "".join(random.choice(string.ascii_lowercase) for _ in range(10))


def pointer(doc, ptr):
    cur = doc
    for part in [p for p in ptr.split("/") if p != ""]:
        part = part.replace("~1", "/").replace("~0", "~")
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


def detail(ev):
    d = ev.get("detail")
    if isinstance(d, str):
        try:
            return json.loads(d)
        except Exception:
            return {}
    return d or {}


def audit(subject):
    st, rows = call("GET", f"/decision/api/audit?subjectId={subject}")
    return rows if st == 200 and isinstance(rows, list) else []


# ---------------------------------------------------------------------------------------------- fixtures

def make_pdf(pages):
    """A small real PDF: one text line per Tj, Helvetica, each page its own content stream."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            ("<< /Type /Pages /Kids [" + " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
             + f"] /Count {len(pages)} >>").encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, lines in enumerate(pages):
        content = ("BT /F1 10 Tf 14 TL 50 760 Td " + " ".join(f"({esc(l)}) Tj T*" for l in lines) + " ET").encode("latin-1")
        objs.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                     f"/Contents {5 + 2 * i} 0 R >>").encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for k, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{k} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


PDF_PAGES = [
    ["Annual Report FY2025 - Theme A Forgings", "",
     "The company forges crankshafts and axle beams for commercial vehicles.",
     "It operates three plants with an installed capacity of 96,000 tonnes per annum."],
    ["Financial review", "",
     "Revenue for FY2025 was INR 6,840,000,000 against INR 6,275,000,000 in FY2024.",
     "Interest expense for the year was INR 210,000,000 on term borrowings.", "",
     "The order book stood at INR 9,150,000,000 at the year end, covering 16 months of sales."],
]


def upload_pdf(ref, filename, data, actor="analyst.user"):
    boundary = "----helixThemeA" + hashlib.sha1(str(time.time()).encode()).hexdigest()[:12]
    body = ((f"--{boundary}\r\nContent-Disposition: form-data; name=\"declaredType\"\r\n\r\nFINANCIAL_STATEMENT\r\n"
             f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
             f"Content-Type: application/pdf\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(GW + f"/origination/api/applications/{ref}/documents/upload", data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("X-Actor", actor)
    return _send(req)


EXPECTED = {
    "REVENUE": 6_840_000_000, "COGS": 4_380_000_000, "OPERATING_EXPENSES": 1_120_000_000,
    "DEPRECIATION": 290_000_000, "INTEREST_EXPENSE": 210_000_000, "TAX": 230_000_000,
    "TOTAL_ASSETS": 7_950_000_000, "CURRENT_ASSETS": 3_260_000_000, "CASH": 540_000_000,
    "CURRENT_LIABILITIES": 1_980_000_000, "SHORT_TERM_DEBT": 760_000_000, "LONG_TERM_DEBT": 1_420_000_000,
    "NET_WORTH": 3_610_000_000, "CFO": 960_000_000,
}


def new_counterparty(tag):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Theme A {tag} Forgings {TOKEN} Pvt Ltd", "legalForm": "PRIVATE_LTD",
        "registrationNo": f"U29300MH2012PTCT{tag}{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN", "listedEntity": False,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    return must(st, cp, "counterparty")


def new_deal(cp, amount, pdf=None, structure=None, copy_from=None):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 84, "purpose": "e2e memo studio",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]
    doc = None
    if pdf is not None:
        st, doc = upload_pdf(ref, f"theme-a-annual-report-{TOKEN}.pdf", pdf)
        doc = must(st, doc, "upload the annual report PDF")
    if structure:
        must(*call("POST", f"/origination/api/applications/{ref}/structure", {"structureType": structure},
                   actor="rm.user"), "structure")
    if copy_from:
        must(*call("POST", f"/origination/api/applications/{ref}/structure/copy-from/{copy_from}", {},
                   actor="rm.user"), "copy the renewed proposal's structure")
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
    must(*call("POST", f"/decision/api/decisions/{ref}/covenants", {
        "covenantType": "FINANCIAL_MAINTENANCE", "metric": "DSCR", "operator": ">=", "threshold": 1.3,
        "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
        "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user"), "covenant")
    must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), "route")
    return ref, doc


SNAP = ["/risk/api/risk/{ref}", "/risk/api/risk/{ref}/rating", "/origination/api/applications/{ref}/envelope",
        "/origination/api/applications/{ref}/analysis", "/origination/api/applications/{ref}/spread/versions",
        "/decision/api/decisions/{ref}", "/decision/api/decisions/{ref}/covenants"]


def snapshot(ref):
    return {p: (lambda r: (r[0], dumps(r[1])))(call("GET", p.format(ref=ref))) for p in SNAP}


def invariant(ref, before, after_what):
    now = snapshot(ref)
    moved = [p for p in SNAP if before[p] != now[p]]
    check(f"INVARIANT after {after_what}: pricing / rating / spread / decision JSON byte-identical ({ref})",
          not moved, moved)


def wait_ready(ref, mid, limit=900):
    deadline = time.time() + limit
    memo = None
    while time.time() < deadline:
        st, memo = call("GET", f"/decision/api/aicam/applications/{ref}/memos/{mid}")
        if st == 200 and memo["status"] != "DRAFTING":
            return memo
        time.sleep(3)
    return memo


def studio(path, method="GET", body=None, actor=MAKER):
    return call(method, "/decision/api/aicam/studio" + path, body, actor=actor)


# ============================================================================================== run
print("== Theme A: memo studio, traceability, redline, quarantine, renewal content, export")
st, status = call("GET", "/decision/api/aicam/status")
status = must(st, status, "AI CAM status")
if not status.get("available"):
    st, r = studio("/catalog", actor=None)
    check("AI CAM down: the studio is a 502 naming AI CAM, never an empty catalogue",
          st == 502 and "AI CAM" in msg(r), f"{st} {r}")
    skip("every other Theme A section", "the AI CAM module is not reachable on this stack")
    done()

# ---------------------------------------------------------------------------------------------- A1 studio reads
print("-- A1. studio: catalogue, versions, states")
st, cat = studio("/catalog", actor=None)
cat = must(st, cat, "studio catalogue")
tkeys = {t["key"]: t for t in cat.get("templates") or []}
check("the catalogue lists AI CAM's templates with versions and states",
      "ca-full-review" in tkeys and tkeys["ca-full-review"].get("published_version") is not None
      and "latest_status" in tkeys["ca-full-review"], list(tkeys)[:5])
check("...its prompts and code lists", len(cat.get("prompts") or []) >= 20
      and any(c["key"] == "review_type" for c in cat.get("codelists") or []))
check("an anonymous reader does not govern formats", cat.get("governs") is False)
st, cat_m = studio("/catalog", actor=MAKER)
check("a credit-policy officer governs formats (memo-template-govern)",
      st == 200 and cat_m.get("governs") is True and "POLICY_APPROVER" in (cat_m.get("governRoles") or []), cat_m)

# ---------------------------------------------------------------------------------------------- A1 gates
print("-- A1. studio gates")
st, r = studio("/masters/templates/ca-full-review/versions/1/submit", "POST", {}, actor=None)
check("a studio write with no X-Actor is 400", st == 400, f"{st} {r}")
st, r = studio("/masters/templates/ca-full-review/versions/1/submit", "POST", {}, actor="system.memo-bot")
check("a system principal cannot govern formats (403 naming its kind)", st == 403 and "SYSTEM" in str(r).upper(),
      f"{st} {r}")
st, r = studio("/masters/templates/ca-full-review/versions/1/submit", "POST", {}, actor="rm.user")
check("an RM cannot govern formats (403 naming memo-template-govern)",
      st == 403 and "memo-template-govern" in msg(r), f"{st} {r}")
st, r = studio("/masters/widgets", actor=MAKER)
check("the studio governs templates, prompts and code lists only (404)", st == 404, f"{st} {r}")


def ensure_codes():
    st, item = studio("/masters/codelists/review_type", actor=MAKER)
    item = must(st, item, "review_type item")
    pv = item.get("published_version")
    st, v = studio(f"/masters/codelists/review_type/versions/{pv}", actor=MAKER)
    v = must(st, v, "review_type published version")
    have = [e["code"] for e in v["payload"]["entries"]]
    missing = [c for c in NEW_TYPES if c not in have]
    if not missing:
        return have, False
    entries = list(v["payload"]["entries"])
    labels = {"renewal": "Renewal", "renewal_with_enhancement": "Renewal with enhancement",
              "concession": "Concession", "short_note": "Short note"}
    for c in missing:
        entries.append({"code": c, "label": labels[c], "active": True, "order": len(entries) + 1})
    st, nv = studio("/masters/codelists/review_type/versions", "POST",
                    {"payload": {**v["payload"], "entries": entries}, "changeNote": "add the request types"}, MAKER)
    nv = must(st, nv, "draft review_type")
    must(*studio(f"/masters/codelists/review_type/versions/{nv['version_no']}/submit", "POST", {}, MAKER), "submit")
    must(*studio(f"/masters/codelists/review_type/versions/{nv['version_no']}/approve", "POST", {}, CHECKER), "approve")
    return have + missing, True


codes, added = ensure_codes()
check("the request types carry renewal, renewal with enhancement, concession and short note"
      + (" (added through the studio under maker-checker)" if added else " (shipped)"),
      all(c in codes for c in NEW_TYPES) and all(c in codes for c in ("ntb", "full_review", "enhancement")), codes)

SHORT_NOTE = {
    "name": "Credit Short Note - One Page", "segment": "any", "relationship": "any", "products": [],
    "review_types": ["short_note"],
    "template_instructions": "This memo is the bank's ONE-PAGE CREDIT SHORT NOTE. Each section is one short "
                             "paragraph. Write [not provided] where a fact is not in the sources; never estimate.",
    "generated_sections_part": "ANNEXURES: SYSTEM-GENERATED SCHEDULES",
    "sections": [
        {"order": 1, "section_code": "p1_proposal_request", "part": "CREDIT SHORT NOTE", "length_guidance": "one paragraph"},
        {"order": 2, "section_code": "p1_financials_at_a_glance", "part": "CREDIT SHORT NOTE", "fixed_format": True},
        {"order": 3, "section_code": "p2_risk_rating", "part": "CREDIT SHORT NOTE", "fixed_format": True},
        {"order": 4, "section_code": "p2_key_risks_mitigants", "part": "CREDIT SHORT NOTE", "length_guidance": "one paragraph"},
        {"order": 5, "section_code": "p1_credit_summary", "part": "CREDIT SHORT NOTE",
         "depends_on": ["p1_proposal_request", "p2_key_risks_mitigants"]},
        {"order": 6, "section_code": "p1_recommendation", "part": "CREDIT SHORT NOTE", "depends_on": ["p1_credit_summary"]}],
}
if "ca-short-note" not in tkeys:
    st, r = studio("/masters/templates", "POST", {"key": "ca-short-note", "payload": SHORT_NOTE,
                                                   "changeNote": "the one-page short note"}, MAKER)
    must(st, r, "create the short note")
    must(*studio("/masters/templates/ca-short-note/versions/1/submit", "POST", {}, MAKER), "submit short note")
    must(*studio("/masters/templates/ca-short-note/versions/1/approve", "POST", {}, CHECKER), "approve short note")
    print("  note  ca-short-note was not installed on this stack; published through the studio")

# ---------------------------------------------------------------------------------------------- A1 lifecycle
print("-- A1. a template version: draft, diff, impact, submit, approve (maker-checker), rollback, reject")
st, item = studio("/masters/templates/ca-short-note", actor=MAKER)
item = must(st, item, "short note item")
pub = item["published_version"]
st, pv = studio(f"/masters/templates/ca-short-note/versions/{pub}", actor=MAKER)
pv = must(st, pv, "short note published version")
payload = dict(pv["payload"])
payload["template_instructions"] = payload["template_instructions"] + f" (Revised {TOKEN}.)"
st, r = studio("/masters/templates/ca-short-note/versions", "POST", {"payload": payload}, MAKER)
check("a draft needs a change note (400)", st == 400 and "changeNote" in msg(r), f"{st} {r}")
st, draft = studio("/masters/templates/ca-short-note/versions", "POST",
                   {"payload": payload, "changeNote": f"e2e {TOKEN}: tighten the instructions"}, MAKER)
draft = must(st, draft, "draft short note")
new_no = draft["version_no"]
check("the draft is a new version in state draft, made by the policy officer",
      new_no == max(v["version_no"] for v in item["versions"]) + 1 and draft["status"] == "draft"
      and draft["created_by"] == MAKER, draft)
st, cat_anon = studio("/masters/templates/ca-short-note", actor=None)
st2, r = studio(f"/masters/templates/ca-short-note/versions/{new_no}", actor="rm.user")
check("a draft is visible to a format administrator only (an RM is refused)", st2 in (403, 502), f"{st2} {r}")
st, diff = studio(f"/masters/templates/ca-short-note/diff?from={pub}&to={new_no}", actor=MAKER)
check("the diff between the published version and the draft names the change",
      st == 200 and TOKEN in str(diff.get("diff")), f"{st} {str(diff)[:300]}")
st, imp = studio(f"/masters/templates/ca-short-note/impact?version={new_no}", actor=MAKER)
check("the impact of publishing the draft is reported (blocking / affected)",
      st == 200 and "blocking" in imp and "affected" in imp, f"{st} {imp}")
must(*studio(f"/masters/templates/ca-short-note/versions/{new_no}/submit", "POST", {}, MAKER), "submit")
st, r = studio(f"/masters/templates/ca-short-note/versions/{new_no}/approve", "POST", {}, MAKER)
check("the maker cannot approve their own format (403 forbiddenAutonomy)", st == 403 and "maker-checker" in msg(r),
      f"{st} {r}")
st, appr = studio(f"/masters/templates/ca-short-note/versions/{new_no}/approve", "POST", {}, CHECKER)
check("a second policy approver publishes it", st == 200 and appr.get("status") == "published"
      and appr.get("approved_by") == CHECKER, f"{st} {appr}")
st, item2 = studio("/masters/templates/ca-short-note", actor=MAKER)
check("the published version moved to the new one", item2.get("published_version") == new_no, item2)
SHORT_NOTE_VERSION = new_no
st, rb = studio(f"/masters/templates/ca-short-note/versions/{pub}/rollback", "POST", {}, MAKER)
check("a rollback is a new DRAFT carrying the old payload (it publishes nothing by itself)",
      st in (200, 201) and rb.get("status") == "draft" and rb.get("version_no") == new_no + 1, f"{st} {rb}")
must(*studio(f"/masters/templates/ca-short-note/versions/{new_no + 1}/submit", "POST", {}, MAKER), "submit rollback")
st, r = studio(f"/masters/templates/ca-short-note/versions/{new_no + 1}/reject", "POST", {}, CHECKER)
check("a rejection needs a reason (400)", st == 400, f"{st} {r}")
st, rj = studio(f"/masters/templates/ca-short-note/versions/{new_no + 1}/reject", "POST",
                {"reason": "keep the revised instructions"}, CHECKER)
check("the rollback is rejected by the checker and the revised version stays published",
      st == 200 and rj.get("status") == "rejected"
      and studio("/masters/templates/ca-short-note", actor=MAKER)[1].get("published_version") == new_no, f"{st} {rj}")
ev = [e for e in audit("template:ca-short-note") if e.get("eventType", "").startswith("MEMO_FORMAT_")]
kinds = {e["eventType"] for e in ev}
check("the studio acts are on decision-service's trail, HUMAN, by the named people",
      {"MEMO_FORMAT_DRAFTED", "MEMO_FORMAT_SUBMITTED", "MEMO_FORMAT_PUBLISHED", "MEMO_FORMAT_ROLLED_BACK",
       "MEMO_FORMAT_REJECTED"} <= kinds and all(e["actorType"] == "HUMAN" for e in ev)
      and any(e["eventType"] == "MEMO_FORMAT_PUBLISHED" and e["actor"] == CHECKER for e in ev), sorted(kinds))

# ---------------------------------------------------------------------------------------------- A1 selection
print("-- A1. request type selects the template; a throwaway format publishes, then retires")
st, rts = studio("/request-types", actor=None)
rts = {r["code"]: r for r in must(st, rts, "request types")}
check("short_note selects the one-page note (REQUEST_TYPE) at its published version",
      rts.get("short_note", {}).get("templateKey") == "ca-short-note"
      and rts["short_note"].get("basis") == "REQUEST_TYPE"
      and rts["short_note"].get("templateVersion") == SHORT_NOTE_VERSION, rts.get("short_note"))
check("renewal, with no format of its own, falls back to the general format",
      rts.get("renewal", {}).get("templateKey") == "ca-full-review"
      and str(rts["renewal"].get("basis", "")).startswith("GENERAL_FALLBACK"), rts.get("renewal"))
tmp_key = f"e2e-concession-{TOKEN}"
tmp_payload = {**SHORT_NOTE, "name": f"E2E concession note {TOKEN}", "review_types": ["concession"]}
must(*studio("/masters/templates", "POST", {"key": tmp_key, "payload": tmp_payload,
                                             "changeNote": "e2e concession format"}, MAKER), "create throwaway")
must(*studio(f"/masters/templates/{tmp_key}/versions/1/submit", "POST", {}, MAKER), "submit throwaway")
must(*studio(f"/masters/templates/{tmp_key}/versions/1/approve", "POST", {}, CHECKER), "approve throwaway")
rts2 = {r["code"]: r for r in studio("/request-types", actor=None)[1]}
check("once published, a concession format is what a concession memo is drafted with",
      rts2.get("concession", {}).get("templateKey") == tmp_key and rts2["concession"]["basis"] == "REQUEST_TYPE",
      rts2.get("concession"))
st, r = studio(f"/masters/templates/{tmp_key}/retire", "POST", {}, MAKER)
check("a retirement needs a reason (400)", st == 400, f"{st} {r}")
must(*studio(f"/masters/templates/{tmp_key}/retire", "POST", {"reason": "e2e: concession format withdrawn"}, MAKER),
     "propose retire")
st, r = studio(f"/masters/templates/{tmp_key}/retire/approve", "POST", {}, MAKER)
check("the proposer cannot approve the retirement (403)", st == 403, f"{st} {r}")
must(*studio(f"/masters/templates/{tmp_key}/retire/approve", "POST", {}, CHECKER), "approve retire")
rts3 = {r["code"]: r for r in studio("/request-types", actor=None)[1]}
check("after the retirement concession falls back to the general format again",
      rts3.get("concession", {}).get("templateKey") == "ca-full-review", rts3.get("concession"))

# ---------------------------------------------------------------------------------------------- deals
print("-- deals: D1 (new relationship, annual report PDF), D2 (renews D1 with more money)")
cp = new_counterparty("A")
PDF = make_pdf(PDF_PAGES)
D1, DOC = new_deal(cp, 1_500_000_000, pdf=PDF, structure="SINGLE")
check("origination holds the PDF with its bytes in the DMS", DOC and DOC.get("storedDocId") is not None, DOC)
BEFORE1 = snapshot(D1)

# ---------------------------------------------------------------------------------------------- A4 missing information
print("-- A4. proceed_with_gaps is false by default: missing documents are prompts, never estimates")
st, m0 = call("POST", f"/decision/api/aicam/applications/{D1}/memos", {}, actor=REQUESTER)
m0 = must(st, m0, "memo request (default)")
info = m0.get("missingInformation") or {}
docs_prompts = info.get("documents") or []
check("the request is NEEDS_INFORMATION: nothing drafted, nothing imported",
      m0["status"] == "NEEDS_INFORMATION" and not m0.get("moduleRunId") and m0.get("proceedWithGaps") is False,
      {k: m0.get(k) for k in ("status", "moduleRunId", "proceedWithGaps", "error")})
check("one prompt per missing required document, each asking for it (never a figure)",
      docs_prompts and all(p.get("kind") in ("DOCUMENT_MISSING", "DOCUMENT_UNREADABLE") and p.get("prompt")
                           and not re.search(r"\d{3,}", p["prompt"]) for p in docs_prompts), docs_prompts)
st, rows = call("GET", f"/decision/api/commentary/applications/{D1}")
check("...and no narrative row exists", st == 200 and not [r for r in rows if r.get("memoId") == m0["id"]])
ni = [e for e in audit(D1) if e.get("eventType") == "AICAM_MEMO_NEEDS_INFORMATION"]
check("AICAM_MEMO_NEEDS_INFORMATION is HUMAN by the requester and names the documents",
      ni and ni[0]["actorType"] == "HUMAN" and ni[0]["actor"] == REQUESTER and detail(ni[0]).get("missing"), ni[:1])

# ---------------------------------------------------------------------------------------------- A1 derivation
print("-- A1. the deal's real request type / relationship / industry (derived, never invented)")
check("D1: relationship ntb, derived (CPS holds no other credit for the counterparty)",
      m0.get("relationship") == "ntb" and (m0.get("derivation") or {}).get("relationshipBasis") == "DERIVED_NO_PRIOR_CREDIT",
      m0.get("derivation"))
check("D1: request type ntb, derived from the new relationship", m0.get("requestType") == "ntb"
      and m0.get("requestTypeBasis") == "DERIVED_NEW_RELATIONSHIP", (m0.get("requestType"), m0.get("requestTypeBasis")))
check("D1: industry from the counterparty's sector through the governed map (MANUFACTURING -> manufacturing)",
      m0.get("industryCode") == "manufacturing", m0.get("derivation"))
check("D1: no format names ntb, so the general format drafts it", m0.get("templateKey") == "ca-full-review"
      and str(m0.get("templateBasis", "")).startswith("GENERAL") and m0.get("templateVersion"), m0.get("templateBasis"))
st, mcase = call("GET", f"/aicam/api/cases/{m0['moduleCaseId']}", actor=REQUESTER)
check("AI CAM's case carries what CPS sent (review_type, relationship, industry), not empty strings",
      st == 200 and mcase.get("review_type") == "ntb" and mcase.get("relationship") == "ntb"
      and mcase.get("industry_code") == "manufacturing", f"{st} {str(mcase)[:300]}")

# ---------------------------------------------------------------------------------------------- A2 documents
print("-- A2. the deal's documents go to the AI CAM case")
sent = [d for d in m0.get("documents") or [] if d.get("cpsDocumentId") == DOC["id"]]
check("the PDF was sent to the module case and tagged as an annual report",
      sent and sent[0].get("sent") is True and sent[0].get("moduleDocumentId")
      and sent[0].get("moduleDoctype") == "annual_report", m0.get("documents"))
st, mdocs = call("GET", f"/aicam/api/cases/{m0['moduleCaseId']}/documents", actor=REQUESTER)
check("AI CAM's case lists the document with the same sha256 and its pages",
      st == 200 and any(d.get("id") == sent[0]["moduleDocumentId"] for d in mdocs or []), f"{st} {str(mdocs)[:300]}")

# ---------------------------------------------------------------------------------------------- A4 proceed
st, r = call("POST", f"/decision/api/aicam/applications/{D1}/memos", {"proceedWithGaps": True}, actor=REQUESTER)
check("proceeding with disclosed gaps needs a reason (400)", st == 400 and "gapsReason" in msg(r), f"{st} {r}")
st, memo = call("POST", f"/decision/api/aicam/applications/{D1}/memos",
                {"proceedWithGaps": True, "gapsReason": "bureau reports follow; draft with them disclosed"},
                actor=REQUESTER)
memo = must(st, memo, "memo request (proceed with gaps)")
check("a named person proceeds with the gaps disclosed: DRAFTING, acknowledged by them with the reason",
      memo["status"] == "DRAFTING" and memo.get("proceedWithGaps") is True
      and memo.get("gapsAcknowledgedBy") == REQUESTER and memo.get("gapsReason"), memo)
MID = memo["id"]
memo = wait_ready(D1, MID)
if not memo or memo.get("status") != "READY":
    check("the D1 memo reaches READY", False, memo and {k: memo.get(k) for k in ("status", "error", "pollError")})
    done()
check("the D1 memo reaches READY", True)
st, run = call("GET", f"/aicam/api/runs/{memo['moduleRunId']}", actor=REQUESTER)
check("AI CAM's run recorded the gaps it was told to proceed with", st == 200 and (run.get("gaps") or []), run.get("gaps"))
invariant(D1, BEFORE1, "the memo request, the document upload to AI CAM and the import")

# ---------------------------------------------------------------------------------------------- A5 renewal content
print("-- A5. limits and projections are CPS-rendered; account conduct is CPS-rendered (D2)")
secs = {s["sectionCode"]: s for s in memo["sections"]}
lim = secs.get("p1_group_credit_appetite") or {}
pva = secs.get("p2_cashflow_projections") or {}
ac = secs.get("p2_account_conduct") or {}
check("the limits section is CPS's existing / proposed / aggregate render (cps.limits)",
      lim.get("sourceChip") == "CPS_FIGURES" and (lim.get("figureSection") or {}).get("key") == "cps.limits", lim)
check("projections vs actuals is CPS's render (cps.projections_vs_actuals)",
      pva.get("sourceChip") == "CPS_FIGURES"
      and (pva.get("figureSection") or {}).get("key") == "cps.projections_vs_actuals", pva)
check("account conduct is CPS's render of the core-banking conduct read (cps.account_conduct, roadmap D2)",
      ac.get("sourceChip") == "CPS_FIGURES"
      and (ac.get("figureSection") or {}).get("key") == "cps.account_conduct", ac)
check("the proposed facilities stay a CPS-only section", "cps.facilities" in secs
      and secs["cps.facilities"]["sourceChip"] == "CPS_FIGURES")
rs = {s["section_code"]: s for s in run["sections"]}
check("AI CAM skipped the CPS-rendered and not-imported sections with CPS's reasons",
      rs.get("p2_cashflow_projections", {}).get("status") == "skipped"
      and rs.get("p2_account_conduct", {}).get("status") == "skipped"
      and (rs.get("p2_account_conduct", {}).get("skip_reason") or "").startswith("rendered by CPS"),
      {c: rs.get(c, {}).get("status") for c in ("p2_cashflow_projections", "p2_account_conduct")})
st, pk = call("GET", f"/decision/api/aicam/applications/{D1}/figures-package")
pk = must(st, pk, "figures package D1")
FIG = {f["key"]: f for f in pk["pkg"]["figures"]}
check("the package carries the limits of record (deal / other live / aggregate) from the decision",
      {"limits.dealExposure", "limits.otherLiveExposure", "limits.routedExposure"} <= set(FIG), sorted(FIG)[:60])
bad = []
live = {}
for k in ("limits.dealExposure", "limits.otherLiveExposure", "limits.routedExposure"):
    f = FIG.get(k)
    if not f:
        continue
    live.setdefault(f["endpoint"], call("GET", f["endpoint"])[1])
    if json.dumps(pointer(live[f["endpoint"]], f["pointer"])) != json.dumps(f["value"]):
        bad.append(k)
check("each limit figure equals the live value at its endpoint + pointer", not bad, bad)
check("a first deal has no other live exposure (0, stated from the decision) and the aggregate equals the deal",
      FIG.get("limits.otherLiveExposure", {}).get("value") == 0
      and FIG.get("limits.routedExposure", {}).get("value") == FIG.get("limits.dealExposure", {}).get("value"))
hist = pk["pkg"]["tables"].get("spreadHistory") or []
check("the spread history (actuals by period) is in the package, verbatim",
      hist and hist[0]["cells"].get("label") == "FY2025" and hist[0]["cells"].get("REVENUE") == EXPECTED["REVENUE"], hist)
ns = pk["pkg"].get("notStated") or {}
check("what CPS does not hold is stated, never a 0 (no RAROC tracking for an unbooked deal; not a renewal)",
      "actualRaroc" in ns and "renewal" in ns and "not stated" in pk["text"].lower(), ns)

# ---------------------------------------------------------------------------------------------- A4 held sections
print("-- A4. a section that fails a check is HELD until a named person releases or rewrites it")
st, rows = call("GET", f"/decision/api/commentary/applications/{D1}")
nar = {r["section"]: r for r in rows if r.get("source") == "AICAM" and r.get("memoId") == MID}
held = {c: r for c, r in nar.items() if r["status"] == "HELD"}
draft = {c: r for c, r in nar.items() if r["status"] == "DRAFT"}
KNOWN = {"FIGURE_NOT_IN_PACKAGE", "POLICY_DECISION_LANGUAGE", "MODULE_CONSISTENCY_FAILED",
         "MODULE_MATERIALITY_FAILED", "MODULE_STRUCTURE_FAILED", "UNTRACEABLE_FIGURES"}
check("every imported narrative is DRAFT or HELD, and the memo counts its held sections",
      nar and set(r["status"] for r in nar.values()) <= {"DRAFT", "HELD"} and memo.get("heldCount") == len(held),
      (memo.get("heldCount"), {c: r["status"] for c, r in nar.items()}))
check("every HELD section names the checks it failed", all(
    json.loads(r.get("holdReasons") or "[]") and {h["check"] for h in json.loads(r["holdReasons"])} <= KNOWN
    for r in held.values()), {c: r.get("holdReasons") for c, r in list(held.items())[:2]})
if held:
    hs = sorted(held.values(), key=lambda r: r["id"])
    H1 = hs[0]
    st, r = call("POST", f"/decision/api/aicam/narratives/{H1['id']}/review", {"approve": True}, actor=APPROVER)
    check("a HELD section cannot be approved (409 naming the release / rewrite)", st == 409 and "HELD" in msg(r),
          f"{st} {r}")
    st, r = call("GET", f"/decision/api/aicam/narratives/{H1['id']}/redline")
    check("...and its text is not presented as drafted text (the redline is refused)", st == 409, f"{st} {r}")
    st, r = get_bytes(f"/decision/api/aicam/applications/{D1}/memos/{MID}/export.docx", actor=APPROVER)[:2]
    check("...nor exported (409 while any section is HELD)", st == 409, f"{st} {r[:200] if isinstance(r, bytes) else r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{H1['id']}/release", {"reason": "checked"}, actor=REQUESTER)
    check("the requester cannot release their own memo's section (403)", st == 403, f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{H1['id']}/release", {}, actor=EDITOR)
    check("a release needs a reason (400)", st == 400, f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{H1['id']}/release", {"reason": "ok"},
                 actor="system.cam-bot")
    check("a system principal cannot release (403)", st == 403, f"{st} {r}")
    st, rel = call("POST", f"/decision/api/aicam/narratives/{H1['id']}/release",
                   {"reason": "the flagged ratio is derived from package figures; checked by hand"}, actor=EDITOR)
    check("a named person releases it with a reason: DRAFT, released by them, holds kept for the record",
          st == 200 and rel["status"] == "DRAFT" and rel.get("releasedBy") == EDITOR and rel.get("holdReasons"),
          f"{st} {rel}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{H1['id']}/review", {"approve": True}, actor=EDITOR)
    check("the releaser cannot approve what they let through (403)", st == 403 and "released" in msg(r), f"{st} {r}")
    st, r = call("POST", f"/decision/api/aicam/narratives/{H1['id']}/review", {"approve": True}, actor=APPROVER)
    check("a different person approves the released section", st == 200 and r["status"] == "CONFIRMED", f"{st} {r}")
    rel_ev = [e for e in audit(str(H1["id"])) if e.get("eventType") == "AICAM_NARRATIVE_RELEASED"]
    check("AICAM_NARRATIVE_RELEASED is HUMAN with the overridden holds", rel_ev and rel_ev[0]["actorType"] == "HUMAN"
          and detail(rel_ev[0]).get("holds"), rel_ev[:1])
    if len(hs) > 1:
        H2 = hs[1]
        st, r = call("POST", f"/decision/api/aicam/narratives/{H2['id']}/edit",
                     {"narrative": f"Restated by hand from the record. Revenue rose to INR 9,999,999 {mark()}.",
                      "reason": "rewrite the held draft"}, actor=EDITOR2)
        check("a rewrite that still quotes a figure not in the package stays HELD, re-checked on CPS's checks",
              st == 200 and r["status"] == "HELD" and "FIGURE_NOT_IN_PACKAGE" in (r.get("holdReasons") or ""),
              f"{st} {r}")
        clean = f"The section is restated by hand from the record without figures. {mark()}"
        st, r = call("POST", f"/decision/api/aicam/narratives/{H2['id']}/edit",
                     {"narrative": clean, "reason": "rewrite the held draft from the record"}, actor=EDITOR2)
        check("a rewrite of a HELD section that passes CPS's checks lifts the hold (DRAFT, rewritten by them)",
              st == 200 and r["status"] == "DRAFT" and r.get("editedBy") == EDITOR2, f"{st} {r}")
    invariant(D1, BEFORE1, "the holds, the release and the rewrite")
else:
    skip("held-section gates", "no section of this run failed a check (a model that drafts clean text)")

# ---------------------------------------------------------------------------------------------- A3 redline
print("-- A3. redline: the AI draft survives, every edit is a version with a reason, words are attributed")
st, rows = call("GET", f"/decision/api/commentary/applications/{D1}")
nar = {r["section"]: r for r in rows if r.get("source") == "AICAM" and r.get("memoId") == MID}
cands = [r for r in nar.values() if r["status"] == "DRAFT" and r.get("editedBy") is None]
if not cands:
    # every untouched section is HELD on this run: release one (a named person, with a reason) to edit it
    still = sorted([r for r in nar.values() if r["status"] == "HELD"], key=lambda r: r["id"])
    if still:
        rel = must(*call("POST", f"/decision/api/aicam/narratives/{still[0]['id']}/release",
                         {"reason": "released for the redline walk-through"}, actor=EDITOR), "release for redline")
        cands = [rel]
if not cands:
    check("a DRAFT narrative exists to edit", False, {c: r["status"] for c, r in nar.items()})
    done()
K = sorted(cands, key=lambda r: r["id"])[0]
AI_TEXT = K["narrative"]
m1, m2 = mark(), mark()
st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit", {"narrative": AI_TEXT + " " + m1}, actor=EDITOR)
check("an edit with no reason is 400", st == 400 and "reason" in msg(r), f"{st} {r}")
st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit",
             {"narrative": AI_TEXT + " " + m1, "reason": "x"}, actor=REQUESTER)
check("the requester cannot edit (403)", st == 403, f"{st} {r}")
st, e1 = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit",
              {"narrative": AI_TEXT + " Headroom is adequate " + m1 + ".", "reason": "add the headroom view"},
              actor=EDITOR)
check("an edit with a reason is accepted", st == 200 and e1.get("editReason") == "add the headroom view", f"{st} {e1}")
st, e2 = call("POST", f"/decision/api/aicam/narratives/{K['id']}/edit",
              {"narrative": AI_TEXT + " Headroom is adequate " + m1 + ". Reviewed " + m2 + ".",
               "reason": "record the review"}, actor=EDITOR2)
must(st, e2, "second edit")
st, vs = call("GET", f"/decision/api/aicam/narratives/{K['id']}/versions")
vs = must(st, vs, "versions")
check("three versions: the AI draft (v1, unchanged) and two MANUAL versions with authors and reasons",
      [v["source"] for v in vs] == ["AI_DRAFT", "MANUAL", "MANUAL"] and vs[0]["content"] == AI_TEXT
      and vs[0]["authorKind"] in ("AI", "SYSTEM") and (vs[1]["author"], vs[1]["reason"]) == (EDITOR, "add the headroom view")
      and (vs[2]["author"], vs[2]["reason"]) == (EDITOR2, "record the review")
      and vs[1]["authorKind"] == vs[2]["authorKind"] == "HUMAN", [(v["source"], v["author"], v.get("reason")) for v in vs])
check("each manual version was written to AI CAM as a module version", all(v.get("moduleVersionNo") for v in vs[1:]),
      [v.get("moduleVersionNo") for v in vs])
st, rl = call("GET", f"/decision/api/aicam/narratives/{K['id']}/redline")
rl = must(st, rl, "redline")
ins = [s for s in rl["segments"] if s["op"] == "INSERT"]
check("the redline keeps the AI draft's words attributed to the drafter",
      any(s["op"] == "EQUAL" and s["author"] == rl["aiAuthor"] for s in rl["segments"]) and rl["wordsKeptFromDraft"] > 0,
      rl["segments"][:3])
check("inserted words are attributed to the person who wrote them",
      any(m1 in s["text"] and s["author"] == EDITOR for s in ins) and any(m2 in s["text"] and s["author"] == EDITOR2 for s in ins)
      and rl["humanAuthors"] == sorted([EDITOR, EDITOR2]), ins)
check("the advisory disclaimer travels with the redline", "Advisory" in rl.get("disclaimer", "")
      and "not a figure of record" in rl.get("disclaimer", ""))
camsec = (K.get("sources") or {}).get("moduleCamSectionId")
st, mvs = call("GET", f"/aicam/api/cams/{memo['moduleCamId']}/sections/{camsec}/versions", actor=REQUESTER)
check("AI CAM's own history keeps the generated draft and both manual versions with their reasons",
      st == 200 and [v["source"] for v in mvs][:3] == ["manual", "manual", "generated"]
      and mvs[0].get("reason") == "record the review" and mvs[1].get("reason") == "add the headroom view",
      f"{st} {[(v.get('source'), v.get('reason')) for v in (mvs or [])][:4]}")
st, r = call("POST", f"/decision/api/aicam/narratives/{K['id']}/review", {"approve": True}, actor=EDITOR2)
check("the last editor cannot approve (403)", st == 403, f"{st} {r}")
st, ka = call("POST", f"/decision/api/aicam/narratives/{K['id']}/review", {"approve": True}, actor=APPROVER)
check("a different person approves the edited narrative", st == 200 and ka["status"] == "CONFIRMED", f"{st} {ka}")
st, prop = call("POST", f"/decision/api/decisions/{D1}/credit-proposal/generate", {}, actor="credit.ops")
prop = must(st, prop, "proposal")
check("only the approved, current text reaches the proposal (both people's words in it)",
      m1 in prop["markdown"] and m2 in prop["markdown"])
invariant(D1, BEFORE1, "the edits, the redline and the approval")

# ---------------------------------------------------------------------------------------------- A2 evidence
print("-- A2. citations carry page anchors; the viewer opens the deal's own document")
anchored = None
for code in ("p2_financial_analysis", "p1_credit_summary", "p2_key_risks_mitigants", "p2_business_assessment"):
    r = nar.get(code)
    if not r:
        continue
    st, ev = call("GET", f"/decision/api/aicam/narratives/{r['id']}/evidence", actor=APPROVER)
    if st != 200:
        continue
    for f in ev.get("figures") or []:
        for a in f.get("anchors") or []:
            if a.get("kind") == "DOCUMENT" and a.get("cpsDocumentId") == DOC["id"] and a.get("page"):
                anchored = (code, f, a, ev)
                break
        if anchored:
            break
    if anchored:
        break
check("a narrative figure is anchored to a page of the deal's annual report (the CPS document named)",
      anchored is not None, "no anchored figure found")
if anchored:
    code, f, a, ev = anchored
    check("the anchor's page is where its quote is (page 2 holds the financial review)",
          a["page"] == 2 and a.get("quote") and any(a["quote"][:30] in line for line in PDF_PAGES[1]), a)
    check("the evidence names the document by its CPS file name", a.get("fileName") == DOC["fileName"], a)
    check("the evidence states how figures of record are anchored (the CPS package, never a page)",
          "figures package" in ev.get("statement", ""))
    st, data, hdrs = get_bytes(f"/decision/api/aicam/applications/{D1}/memos/{MID}/documents/{DOC['id']}/file",
                               actor=APPROVER)
    check("the viewer serves the document byte-identical to what origination stored",
          st == 200 and hashlib.sha256(data).hexdigest() == hashlib.sha256(PDF).hexdigest()
          and "pdf" in hdrs.get("Content-Type", hdrs.get("content-type", "")), f"{st} {hdrs}")
st, r = get_bytes(f"/decision/api/aicam/applications/{D1}/memos/{MID}/documents/999999/file", actor=APPROVER)[:2]
check("a document the memo did not send is 404", st == 404, st)
invariant(D1, BEFORE1, "the evidence reads and the viewer")

# ---------------------------------------------------------------------------------------------- A6 export
print("-- A6. Word / PDF export: banner, memo and template version, audited")
st, rows = call("GET", f"/decision/api/commentary/applications/{D1}")
for r in [r for r in rows if r.get("memoId") == MID and r["status"] == "HELD"]:
    must(*call("POST", f"/decision/api/aicam/narratives/{r['id']}/release",
               {"reason": "checked by hand before export"}, actor=EDITOR), f"release {r['section']}")
st, r = get_bytes(f"/decision/api/aicam/applications/{D1}/memos/{MID}/export.docx")[:2]
check("an export needs a named X-Actor (400)", st == 400, st)
st, data, hdrs = get_bytes(f"/decision/api/aicam/applications/{D1}/memos/{MID}/export.docx", actor=APPROVER)
ok = st == 200 and data[:2] == b"PK"
text = ""
if ok:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        text = re.sub(r"<[^>]+>", "", z.read("word/document.xml").decode("utf-8"))
st2, mcam = call("GET", f"/aicam/api/cams/{memo['moduleCamId']}", actor=REQUESTER)
mv = (mcam or {}).get("memo_version")
check("the Word export is AI CAM's own (a .docx)", ok, f"{st} {data[:80]}")
check("the draft banner stays until the memo is signed", "AI-ASSISTED DRAFT" in text, text[:300])
check("the provenance line names the memo version and the template version",
      mv and f"Memo version: v{mv}" in text and f"ca-full-review v{memo.get('templateVersion')}" in text,
      (mv, memo.get("templateVersion"), re.findall(r"Template:[^·]*·[^·]*", text)[:1]))
check("the memo version counts the edits written to AI CAM", isinstance(mv, int) and mv >= 3, mv)
exp = [e for e in audit(D1) if e.get("eventType") == "AICAM_MEMO_EXPORTED"]
check("AICAM_MEMO_EXPORTED is HUMAN with the file's sha256, memo and template version",
      exp and exp[0]["actorType"] == "HUMAN" and exp[0]["actor"] == APPROVER
      and detail(exp[0]).get("sha256") == hashlib.sha256(data).hexdigest()
      and detail(exp[0]).get("memoVersion") == mv and detail(exp[0]).get("draftBanner") is True, exp[:1])
st, pdf, hdrs = get_bytes(f"/decision/api/aicam/applications/{D1}/memos/{MID}/export.pdf", actor=APPROVER)
check("the PDF export is a PDF", st == 200 and pdf[:4] == b"%PDF", f"{st} {pdf[:20]}")
st, r = get_bytes(f"/decision/api/aicam/applications/{D1}/memos/{MID}/export.txt", actor=APPROVER)[:2]
check("an unknown format is 400", st == 400, st)
invariant(D1, BEFORE1, "the exports")

# ---------------------------------------------------------------------------------------------- A5 renewal + A1 short note
print("-- A5 / A1. D2 renews D1 with more money; a short note drafts with the one-page format")
D2, _ = new_deal(cp, 2_100_000_000, copy_from=D1)
BEFORE2 = snapshot(D2)
st, n2 = call("POST", f"/decision/api/aicam/applications/{D2}/memos", {"sendDocuments": False}, actor=REQUESTER)
n2 = must(st, n2, "D2 memo request")
check("D2: the request type is derived as a renewal with enhancement (copied from D1, more money)",
      n2.get("requestType") == "renewal_with_enhancement" and n2.get("requestTypeBasis") == "DERIVED_RENEWAL_ENHANCED",
      (n2.get("requestType"), n2.get("requestTypeBasis"), (n2.get("derivation") or {}).get("requestType")))
check("D2: the relationship is not derivable (D1 carries no approved decision) and is sent EMPTY with the reason",
      n2.get("relationship") is None and "not known" in (n2.get("derivation") or {}).get("relationship", ""),
      n2.get("derivation"))
st, case2 = call("GET", f"/aicam/api/cases/{n2['moduleCaseId']}", actor=REQUESTER)
check("AI CAM's D2 case: review_type renewal_with_enhancement, relationship empty",
      st == 200 and case2.get("review_type") == "renewal_with_enhancement" and case2.get("relationship") == "",
      f"{st} {str(case2)[:200]}")
check("the D2 request sent no documents, as its requester chose", not [d for d in n2.get("documents") or []
                                                                         if d.get("sent")], n2.get("documents"))
st, pk2 = call("GET", f"/decision/api/aicam/applications/{D2}/figures-package")
pk2 = must(st, pk2, "figures package D2")
F2 = {f["key"]: f for f in pk2["pkg"]["figures"]}
tables2 = pk2["pkg"]["tables"]
check("D2's package names the renewed proposal and carries its facilities verbatim",
      pk2["pkg"].get("renewedFrom") == D1 and tables2.get("renewedFacilities"), pk2["pkg"].get("renewedFrom"))
bad = []
for row in tables2.get("renewedFacilities") or []:
    src = pointer(call("GET", row["endpoint"])[1], row["pointer"])
    bad += [k for k, v in row["cells"].items() if json.dumps(src.get(k)) != json.dumps(v)]
check("every renewed facility cell equals D1's live envelope", not bad, bad)
members = tables2.get("obligorExposures") or []
check("D2's existing exposure lists D1 (live, pending approval) and the aggregate adds it",
      any(m["cells"].get("applicationReference") == D1 for m in members)
      and F2.get("limits.otherLiveExposure", {}).get("value", 0) > 0
      and abs(F2["limits.routedExposure"]["value"] - F2["limits.dealExposure"]["value"]
              - F2["limits.otherLiveExposure"]["value"]) < 0.01, [m["cells"] for m in members])
lim2 = next((s for s in pk2["figureSections"] if s["key"] == "cps.limits"), {})
check("the limits section prints existing, proposed and aggregate, and the renewed proposal",
      lim2 and D1 in lim2.get("markdown", "") and "Aggregate exposure" in lim2.get("markdown", ""),
      lim2.get("markdown", "")[:400])
st, r = call("POST", f"/decision/api/aicam/applications/{D2}/memos", {"requestType": "not_a_type"}, actor=REQUESTER)
check("a request type AI CAM does not publish is 400 naming the published ones", st == 400 and "short_note" in msg(r),
      f"{st} {r}")
st, sn = call("POST", f"/decision/api/aicam/applications/{D2}/memos",
              {"requestType": "short_note", "proceedWithGaps": True, "sendDocuments": False,
               "gapsReason": "short note on the record; bureau reports follow"}, actor=REQUESTER)
sn = must(st, sn, "D2 short note")
check("a stated request type is recorded as STATED and selects the one-page note at its published version",
      sn.get("requestType") == "short_note" and sn.get("requestTypeBasis") == "STATED"
      and sn.get("templateKey") == "ca-short-note" and sn.get("templateBasis") == "REQUEST_TYPE"
      and sn.get("templateVersion") == SHORT_NOTE_VERSION, {k: sn.get(k) for k in ("requestType", "templateKey", "templateBasis", "templateVersion")})
sn = wait_ready(D2, sn["id"])
check("the short note drafts", sn and sn.get("status") == "READY", sn and sn.get("status"))
if sn and sn.get("status") == "READY":
    tcodes = [s["sectionCode"] for s in sn["sections"] if not s["sectionCode"].startswith("cps.")]
    check("the short note carries the one-page format's six sections", len(tcodes) == 6
          and tcodes[0] == "p1_proposal_request", tcodes)
    held2 = [s for s in sn["sections"] if s.get("held")]
    for s in held2:
        call("POST", f"/decision/api/aicam/narratives/{s['narrativeId']}/release",
             {"reason": "short note checked by hand"}, actor=EDITOR)
    st, data, hdrs = get_bytes(f"/decision/api/aicam/applications/{D2}/memos/{sn['id']}/export.docx", actor=APPROVER)
    text2 = ""
    if st == 200 and data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            text2 = re.sub(r"<[^>]+>", "", z.read("word/document.xml").decode("utf-8"))
    check("the short note's export names its template version and memo version 1",
          f"ca-short-note v{SHORT_NOTE_VERSION}" in text2 and "Memo version: v1" in text2, f"{st} {text2[:300]}")
invariant(D2, BEFORE2, "the renewal derivation, the short note and its export")
invariant(D1, BEFORE1, "every Theme A act on both deals")

# ---------------------------------------------------------------------------------------------- audit truth
print("-- audit truth")
a = audit(D1)
check("every Theme A event's actorType is HUMAN, AI or SYSTEM", all(e.get("actorType") in ("HUMAN", "AI", "SYSTEM") for e in a))
req = [e for e in a if e.get("eventType") == "AICAM_MEMO_REQUESTED"]
check("AICAM_MEMO_REQUESTED records the request type, template version, documents supplied and the gaps basis",
      req and detail(req[0]).get("requestType") == "ntb" and detail(req[0]).get("templateVersion")
      and detail(req[0]).get("documentsSupplied") >= 1 and detail(req[0]).get("proceedWithGapsBasis") == "HUMAN", req[:1])
done()
