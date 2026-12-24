#!/usr/bin/env python3
"""
U2c — governed OCR languages (OCR_LANGUAGES, passed to tesseract as -l) and a scanned-document accuracy measurement.

  A. Stack-free (scripts/ocr/OcrLanguagesSelfCheck.java, mode ocr, against the helix-common embedded in
     origination-service.jar): every validator refusal, hostile codes, the argument built from the closed table only,
     and every state of the pure decision (UNREADABLE, AMBIGUOUS for a jurisdiction and for two global records,
     NOT_GOVERNED, INVALID, GOVERNED) — INVALID and "two global records" cannot be reached through the API.
  B. A private config + counterparty + origination (HELIX_OCR_PROVIDER=tesseract, HELIX_OCR_TESSERACT_CMD = a RECORDING
     stub copied to a temp dir, scripts/ocr/tesseract_stub.py):
       - with the shipped (inactive) record the argv is exactly today's: <input> <outbase>, no -l;
       - the seeded payload re-submitted passes the gate (PENDING_APPROVAL) and is rejected: the store is unchanged;
       - activation by maker-checker gives `-l eng+hin` as two arguments, then `tam`; bad payloads are 400;
       - the upload's DOCUMENT_UPLOADED audit carries ocrLanguages (eng+hin@v<n>) only when -l was passed;
       - GET /api/doc-intel/ocr states the provider, state, codes, argument, version and reason;
       - the stub's "Failed loading language" exit gives the existing no-output note (and keeps the provenance);
       - a scanned (image-only) PDF goes to tesseract as its own bytes (the input starts %PDF) — today's path;
       - OCR_LANGUAGES is one global list: a record for a jurisdiction is 400 at submit, at bulk (the whole bulk, nothing
         written) and at approval (a pending row given a jurisdiction underneath the API), and the governed list is
         unchanged (still GOVERNED tam, the stub called once more); a jurisdiction record held from before the guard
         (planted ACTIVE in the private config's database) reads AMBIGUOUS naming it and no process runs, until it is
         set INACTIVE (the remediation);
       - config-service stopped LAST: the view reads UNREADABLE, and an image upload is refused 502
         OCR_LANGUAGES_UNREADABLE before anything is written (no document, no stored file, no upload event, no process);
         an image upload to a deal Helix does not hold is still its own 404 (the deal is looked up before the list);
         a text upload, which needs no OCR, is still stored; the application of record is byte-identical throughout.
  C. With the REAL tesseract (on PATH) and Pillow >= 10.1: synthetic statement pages drawn here (no repo font), two
     strata CLEAN and NOISY (fixed-seed noise, a 0.8 degree rotation, a JPEG round trip), uploaded through the real
     upload on a private config + origination. CER, WER and figure recall (a figure counts only as a whole number
     token of the OCR text, never inside a longer number), each with numerator and denominator, pooled and per stratum;
     every figure found or missing. Each metric is assessed with the evaluation harness's own rules
     (eval_harness.stratum_verdict / metric_verdict: pooled AND per stratum, a stratum below minStratumSize pages
     INSUFFICIENT and the metric INCONCLUSIVE, no record NOT_ASSESSED, REPORT reported) against EVAL_ACCEPTANCE records
     ocr_cer / ocr_wer (at most) and ocr_figure_recall (at least) on that private config: none ships, so each is
     NOT_ASSESSED. The threshold comparison path is proven with a probe record (ocr_cer <= 1, maker-checker): PASS, then
     INCONCLUSIVE with minStratumSize 4 (three pages a stratum), PASS again with perStratum false, then retired (a REPORT
     version). A bank's own ocr_* records are not read here (the stack is private). The application of record is
     byte-identical after the uploads. Without tesseract or Pillow part C is NOT RUN with the reason — neither a pass
     nor a fail.

Run:  python3 scripts/e2e_scanned_ocr.py        (needs: mvn -DskipTests clean package)
"""
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import e2e_indic_documents as IND  # noqa: E402  (the stack-free self-check runner)
import eval_harness as EH  # noqa: E402  (Theme C5's verdict rules, reused for part C — never a second copy)

R = H.Results()
check = R.check
IND.check = check  # the self-check runner reports into this suite's results

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82")


def blank_pdf():
    """A one-page PDF with no text layer: PDFBox strips it to blank, so it is treated as a scan."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
            b"<< /Length 0 >>\nstream\n\nendstream"]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offs:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# ---------------------------------------------------------------- the recording stub

class Stub:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="helix-tesseract-stub-")
        self.cmd = os.path.join(self.dir, "tesseract_stub.py")
        shutil.copy(os.path.join(H.ROOT, "scripts", "ocr", "tesseract_stub.py"), self.cmd)
        os.chmod(self.cmd, 0o755)
        self.mode("ok")

    def mode(self, m):
        with open(os.path.join(self.dir, "mode"), "w") as f:
            f.write(m)

    def calls(self):
        try:
            with open(os.path.join(self.dir, "calls.jsonl")) as f:
                return [json.loads(x) for x in f if x.strip()]
        except OSError:
            return []

    def stop(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def ocr_view(stack):
    return H.call(stack.url("origination"), "GET", "/api/doc-intel/ocr")


def submit(stack, payload, key="DEFAULT", jurisdiction=None):
    body = {"recordKey": key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    return H.call(stack.url("config"), "POST", "/api/masters/OCR_LANGUAGES", body, actor="config.admin")


def activate(stack, payload, jurisdiction=None):
    st, rec = submit(stack, payload, jurisdiction=jurisdiction)
    if st != 200:
        return st, rec
    return H.approve_master(stack, rec.get("id"))


def last_upload_detail(stack, ref):
    for e in H.audit(stack, "origination", "Application", ref):
        if e.get("eventType") == "DOCUMENT_UPLOADED":
            d = e.get("detail")
            return json.loads(d) if isinstance(d, str) else (d or {})
    return {}


def history(stack):
    """Every OCR_LANGUAGES/DEFAULT row, whatever its status or jurisdiction (the version line's own read)."""
    _, h = H.call(stack.url("config"), "GET", "/api/masters/OCR_LANGUAGES/DEFAULT/history")
    return h if isinstance(h, list) else []


def plant(stack, sql, args):
    """One write to the private config's database, underneath the API (a record the engine would not accept)."""
    conn = sqlite3.connect(f"file:{os.path.join(stack.data_dir, 'config.db')}?mode=rw", uri=True, timeout=30)
    try:
        n = conn.execute(sql, args).rowcount
        conn.commit()
        return n
    finally:
        conn.close()


def plant_active_jurisdiction(stack, jurisdiction):
    """An ACTIVE OCR_LANGUAGES record for a jurisdiction, copied from the ACTIVE global row: what a deployment held
    from before the U2C-1 guard. Returns its id, or None when nothing was planted."""
    conn = sqlite3.connect(f"file:{os.path.join(stack.data_dir, 'config.db')}?mode=rw", uri=True, timeout=30)
    try:
        src = conn.execute("SELECT id, version FROM master_records WHERE master_type = 'OCR_LANGUAGES' AND record_key ="
                           " 'DEFAULT' AND status = 'ACTIVE' AND jurisdiction IS NULL").fetchall()
        if len(src) != 1:
            return None
        cur = conn.execute(
            "INSERT INTO master_records (checker, checker_at, comment, created_at, jurisdiction, maker, maker_at,"
            " master_type, payload, record_key, status, updated_at, version) SELECT checker, checker_at,"
            " 'planted by e2e_scanned_ocr: a record held from before the guard', created_at, ?, maker, maker_at,"
            " master_type, ?, record_key, 'ACTIVE', updated_at, 1 FROM master_records WHERE id = ?",
            (jurisdiction, json.dumps({"languages": ["en"], "active": True}), src[0][0]))
        conn.commit()
        return cur.lastrowid if cur.rowcount == 1 else None
    finally:
        conn.close()


def app_documents(stack, ref):
    st, docs = H.call(stack.url("origination"), "GET", f"/api/applications/{ref}/documents")
    return sorted(str(x.get("id")) for x in docs) if st == 200 and isinstance(docs, list) else None


def dms_documents(stack, ref):
    st, docs = H.call(stack.url("origination"), "GET", f"/api/documents?subjectType=Application&subjectRef={H.q(ref)}")
    return sorted(str(x.get("id")) for x in docs) if st == 200 and isinstance(docs, list) else None


def upload_events(stack, ref):
    return sum(1 for e in H.audit(stack, "origination", "Application", ref) if e.get("eventType") == "DOCUMENT_UPLOADED")


def app_of_record(stack, ref):
    _, app = H.call(stack.url("origination"), "GET", f"/api/applications/{ref}")
    app = dict(app or {})
    for k in ("documents", "documentCount", "updatedAt", "lastActivityAt"):
        app.pop(k, None)
    return H.canon(app)


def part_b():
    print("\n-- B. the governed -l on a recording tesseract stub --")
    stub = Stub()
    stack = H.Stack(["counterparty", "origination", "risk"], {}, "scanned-ocr-b", per_service_env={"origination": {
        "HELIX_OCR_PROVIDER": "tesseract", "HELIX_OCR_TESSERACT_CMD": stub.cmd}})
    try:
        stack.start()
        run_b(stack, stub)
    except Exception as e:  # noqa: BLE001
        check("part B ran to completion", False, repr(e))
    finally:
        stack.stop()
        stub.stop()


def run_b(stack, stub):
    orig, cfg = stack.url("origination"), stack.url("config")
    cp = H.make_counterparty(stack, "Lipi Fabrication Pvt Ltd", "U28100KA2017PTC900003")
    ref = H.make_deal(stack, "Lipi Fabrication Pvt Ltd", "Capex", 30_000_000, cp=cp, rated=False)
    app0 = app_of_record(stack, ref)

    _, recs = H.call(cfg, "GET", "/api/masters/OCR_LANGUAGES")
    seeded = (recs or [{}])[0] if recs else {}
    check("OCR_LANGUAGES/DEFAULT is seeded once: global, en only, active:false, illustrative:true",
          len(recs or []) == 1 and seeded.get("recordKey") == "DEFAULT" and not seeded.get("jurisdiction")
          and (seeded.get("payload") or {}).get("languages") == ["en"] and (seeded.get("payload") or {}).get("active") is False
          and (seeded.get("payload") or {}).get("illustrative") is True, str(recs))
    st, v = ocr_view(stack)
    ol = (v or {}).get("ocrLanguages") or {}
    check("GET /api/doc-intel/ocr: provider tesseract, state NOT_GOVERNED, no argument, the command path not shown",
          st == 200 and v.get("provider") == "tesseract" and ol.get("state") == "NOT_GOVERNED" and ol.get("argument") is None
          and stub.cmd not in json.dumps(v) and "traineddata" in v, f"{st} {v}")

    st, d = H.upload(orig, ref, "scan_1.png", PNG, content_type="image/png", declared="OTHER")
    calls = stub.calls()
    check("inactive record: tesseract ran once", st == 200 and len(calls) == 1, f"{st} {calls}")
    check("...its argv is exactly today's: <input> <outbase>, no -l", calls and len(calls[0]["args"]) == 2
          and "-l" not in calls[0]["args"], str(calls))
    det = last_upload_detail(stack, ref)
    check("...the upload's audit has ocrUsed true and no ocrLanguages key", det.get("ocrUsed") is True
          and "ocrLanguages" not in det and det.get("extractionMethod") == "OCR_TESSERACT", str(det))
    check("...the OCR text reached the document", "Total assets 5,000" in ((d or {}).get("extractedText") or ""),
          str(d)[:300])

    st, pend = submit(stack, seeded.get("payload"))
    check("the seeded payload re-submitted passes the gate (PENDING_APPROVAL)",
          st == 200 and (pend or {}).get("status") == "PENDING_APPROVAL", f"{st} {pend}")
    st, rj = H.call(cfg, "POST", f"/api/masters/records/{(pend or {}).get('id')}/reject", actor="config.checker")
    _, recs2 = H.call(cfg, "GET", "/api/masters/OCR_LANGUAGES")
    check("...rejected by a checker: the store is unchanged", st == 200 and H.canon(recs2) == H.canon(recs), f"{st} {rj}")

    for label, payload, key in (("an untabled code", {"languages": ["de"]}, "DEFAULT"),
                                ("a hostile code eng;rm", {"languages": ["eng;rm"]}, "DEFAULT"),
                                ("a flag-shaped code -l", {"languages": ["-l"]}, "DEFAULT"),
                                ("six codes", {"languages": ["en", "hi", "mr", "ta", "te", "kn"]}, "DEFAULT"),
                                ("no languages", {"active": True}, "DEFAULT"),
                                ("an unknown field", {"languages": ["en"], "cmd": "x"}, "DEFAULT"),
                                ("a key other than DEFAULT", {"languages": ["en"]}, "IN")):
        st, b = submit(stack, payload, key=key)
        check(f"refused 400: {label}", st == 400, f"{st} {b}")

    st, b = activate(stack, {"languages": ["en", "hi"], "active": True, "label": "English and Hindi"})
    check("en + hi activated by maker-checker", st == 200 and (b or {}).get("status") == "ACTIVE", f"{st} {b}")
    ver = (b or {}).get("version")
    st, d = H.upload(orig, ref, "scan_2.png", PNG, content_type="image/png", declared="OTHER")
    calls = stub.calls()
    args = calls[-1]["args"] if len(calls) == 2 else []
    check("GOVERNED: tesseract gets -l eng+hin after <input> <outbase>", st == 200 and args[2:4] == ["-l", "eng+hin"]
          and len(args) == 4, str(args))
    det = last_upload_detail(stack, ref)
    check(f"...the audit carries ocrLanguages eng+hin@v{ver}", det.get("ocrLanguages") == f"eng+hin@v{ver}", str(det))
    st, v = ocr_view(stack)
    ol = (v or {}).get("ocrLanguages") or {}
    check("...GET /api/doc-intel/ocr: GOVERNED, codes [en, hi], argument eng+hin, the version",
          ol.get("state") == "GOVERNED" and ol.get("codes") == ["en", "hi"] and ol.get("argument") == "eng+hin"
          and ol.get("version") == ver, str(v))

    st, b = activate(stack, {"languages": ["ta"], "active": True})
    st, d = H.upload(orig, ref, "scan_3.png", PNG, content_type="image/png", declared="OTHER")
    calls = stub.calls()
    check("re-governed to ta: -l tam", len(calls) == 3 and calls[-1]["args"][2:] == ["-l", "tam"], str(calls[-1:]))

    stub.mode("fail-lang")
    st, d = H.upload(orig, ref, "scan_4.png", PNG, content_type="image/png", declared="OTHER")
    det = last_upload_detail(stack, ref)
    calls = stub.calls()
    check("a missing traineddata ('Failed loading language', exit 1) gives the existing no-output note",
          len(calls) == 4 and "Tesseract returned no output (exit 1)" in (det.get("extractionNote") or ""), str(det))
    check("...and still records which languages were asked for", (det.get("ocrLanguages") or "").startswith("tam@v"), str(det))
    stub.mode("ok")

    st, d = H.upload(orig, ref, "scanned_statement.pdf", blank_pdf(), content_type="application/pdf", declared="OTHER")
    calls = stub.calls()
    check("a scanned (image-only) PDF goes to tesseract as its own bytes (input starts %PDF), with the governed -l",
          len(calls) == 5 and calls[-1]["head"].startswith("25504446") and calls[-1]["args"][2:] == ["-l", "tam"],
          str(calls[-1:]))
    det = last_upload_detail(stack, ref)
    check("...its provenance is kept through the scanned-PDF path", (det.get("ocrLanguages") or "").startswith("tam@v"),
          str(det))

    # U2C-1 / U2C-2: OCR_LANGUAGES is one global list. A jurisdiction is refused at submit, at bulk and at approval
    # (OcrLanguages.requireGlobal beside CbsEndpointPolicy.requireGlobal), so the API can no longer make the AMBIGUOUS
    # state; a record held from before the guard still reads AMBIGUOUS, which is shown on a row planted underneath.
    hist0 = history(stack)
    st, b = submit(stack, {"languages": ["en"], "active": True}, jurisdiction="IN-RBI")
    check("a jurisdiction-scoped OCR_LANGUAGES record is refused 400 at submit, saying the list is the same in every "
          "jurisdiction", st == 400 and "same in every jurisdiction" in json.dumps(b), f"{st} {b}")
    st, b = H.call(cfg, "POST", "/api/masters/OCR_LANGUAGES/bulk", [
        {"recordKey": "DEFAULT", "payload": {"languages": ["en"], "active": True}},
        {"recordKey": "DEFAULT", "jurisdiction": "IN-RBI", "payload": {"languages": ["en"], "active": True}}],
        actor="config.admin")
    check("...and at bulk: the whole bulk is refused 400 (its global row included)",
          st == 400 and "same in every jurisdiction" in json.dumps(b), f"{st} {b}")
    check("...nothing was written by either (the record's history is unchanged)", history(stack) == hist0,
          f"{len(hist0)} -> {len(history(stack))}")

    st, pend = submit(stack, {"languages": ["en"], "active": True})
    pid = (pend or {}).get("id")
    planted = st == 200 and pid and plant(stack, "UPDATE master_records SET jurisdiction = 'IN-RBI' WHERE id = ?"
                                          " AND status = 'PENDING_APPROVAL'", (pid,)) == 1
    check("non-vacuity: a global PENDING record is given a jurisdiction underneath the API", planted, f"{st} {pend}")
    st, b = H.approve_master(stack, pid)
    row = next((r for r in history(stack) if r.get("id") == pid), {})
    check("...its approval is refused 400 (the guard runs again at approval); the row stays PENDING_APPROVAL",
          st == 400 and "same in every jurisdiction" in json.dumps(b) and row.get("status") == "PENDING_APPROVAL",
          f"{st} {b} {row.get('status')}")
    H.call(cfg, "POST", f"/api/masters/records/{pid}/reject", actor="config.checker")

    n = len(stub.calls())
    st, v = ocr_view(stack)
    ol = (v or {}).get("ocrLanguages") or {}
    check("...the governed list is unchanged: GOVERNED, codes [ta], argument tam",
          ol.get("state") == "GOVERNED" and ol.get("codes") == ["ta"] and ol.get("argument") == "tam", str(v))
    st, d = H.upload(orig, ref, "scan_5.png", PNG, content_type="image/png", declared="OTHER")
    calls = stub.calls()
    check("...and an upload calls tesseract once more, with -l tam", st == 200 and len(calls) == n + 1
          and calls[-1]["args"][2:] == ["-l", "tam"], f"{st} {calls[n:]}")

    # A record written before the guard (or past the engine): planted ACTIVE in the private config's own database.
    jid = plant_active_jurisdiction(stack, "IN-RBI")
    check("non-vacuity: a jurisdiction-scoped ACTIVE record is planted beside the global one (as held before the "
          "guard)", jid is not None, str(jid))
    st, v = ocr_view(stack)
    ol = (v or {}).get("ocrLanguages") or {}
    check("...GET /api/doc-intel/ocr reads AMBIGUOUS, naming the jurisdiction", ol.get("state") == "AMBIGUOUS"
          and "IN-RBI" in (ol.get("reason") or ""), str(v))
    n = len(stub.calls())
    st, d = H.upload(orig, ref, "scan_6.png", PNG, content_type="image/png", declared="OTHER")
    det = last_upload_detail(stack, ref)
    check("...an upload runs NO tesseract process", st == 200 and len(stub.calls()) == n, f"{st} {stub.calls()[n:]}")
    check("...the audit says why (ocrUsed false, the reason as the note, no ocrLanguages)", det.get("ocrUsed") is False
          and "IN-RBI" in (det.get("extractionNote") or "") and "ocrLanguages" not in det, str(det))
    gone = jid is not None and plant(stack, "UPDATE master_records SET status = 'INACTIVE' WHERE id = ?", (jid,)) == 1
    st, v = ocr_view(stack)
    ol = (v or {}).get("ocrLanguages") or {}
    check("...the remediation (that record set INACTIVE) restores the global list: GOVERNED tam",
          gone and ol.get("state") == "GOVERNED" and ol.get("argument") == "tam", str(v))
    check("the application of record is byte-identical", app_of_record(stack, ref) == app0, "")

    cfg_proc = next(p for s, p in stack.procs if s == "config")
    cfg_proc.terminate()
    cfg_proc.wait(timeout=30)
    st, v = ocr_view(stack)
    ol = (v or {}).get("ocrLanguages") or {}
    check("config-service stopped: GET /api/doc-intel/ocr reads UNREADABLE with the reason", st == 200
          and ol.get("state") == "UNREADABLE" and ol.get("reason"), f"{st} {v}")
    # U2C-6: the list is read BEFORE the upload's transaction; an unreadable list refuses an image / PDF upload with
    # nothing written, never a stored document whose OCR silently did not run.
    n = len(stub.calls())
    docs0, dms0 = app_documents(stack, ref), dms_documents(stack, ref)
    ups0 = upload_events(stack, ref)
    st, d = H.upload(orig, ref, "scan_7.png", PNG, content_type="image/png", declared="OTHER")
    check("...an image upload is refused 502 OCR_LANGUAGES_UNREADABLE, saying nothing was stored",
          st == 502 and "OCR_LANGUAGES_UNREADABLE" in json.dumps(d) and "not stored" in json.dumps(d), f"{st} {d}")
    check("...nothing was written: no document on the application, no stored file, no DOCUMENT_UPLOADED",
          docs0 is not None and app_documents(stack, ref) == docs0 and dms0 is not None
          and dms_documents(stack, ref) == dms0 and upload_events(stack, ref) == ups0,
          f"{docs0} {app_documents(stack, ref)} {dms0} {dms_documents(stack, ref)} {ups0} {upload_events(stack, ref)}")
    check("...and NO tesseract process ran", len(stub.calls()) == n, str(stub.calls()[n:]))
    # Round 3: the deal is looked up (read-only) before the list, so an unreadable list never hides a request's own 404.
    st, d = H.upload(orig, "APP-U2C-NO-SUCH-DEAL", "scan_8.png", PNG, content_type="image/png", declared="OTHER")
    check("...an image upload to a deal Helix does not hold is still its own 404, never the unreadable list's 502",
          st == 404 and "No application" in json.dumps(d) and len(stub.calls()) == n, f"{st} {d}")
    st, d = H.upload(orig, ref, "note.txt", "Total assets 5,000\n", content_type="text/plain", declared="OTHER")
    check("...a text upload, which needs no OCR, is still stored (the refusal is scoped to OCR)",
          st == 200 and (d or {}).get("id") and len(stub.calls()) == n, f"{st} {str(d)[:200]}")
    check("...the application of record is byte-identical", app_of_record(stack, ref) == app0, "")

# ---------------------------------------------------------------- part C: the accuracy measurement

STATEMENT = [
    ["STATEMENT OF PROFIT AND LOSS FY2025", "Revenue from operations 5,120.40", "Other income 86.25",
     "Cost of materials consumed 3,204.75", "Employee benefits expense 412.10", "Finance costs 150.60",
     "Depreciation 96.30", "Profit before tax 1,342.90"],
    ["BALANCE SHEET AS AT 31 MARCH 2025", "Share capital 250.00", "Reserves and surplus 2,550.80",
     "Long term borrowings 1,180.45", "Trade payables 640.20", "Inventories 905.35", "Trade receivables 1,214.60",
     "Cash and bank balances 312.05"],
    ["CASH FLOW STATEMENT FY2025", "Net cash from operating activities 702.15", "Purchase of fixed assets 418.90",
     "Proceeds from borrowings 300.00", "Repayment of borrowings 245.70", "Interest paid 148.35",
     "Net increase in cash 38.40", "Closing cash 312.05"],
]
FIG = re.compile(r"\d[\d,]*\.\d{2}")


def pillow():
    try:
        import PIL
        from PIL import Image, ImageDraw, ImageFont  # noqa: F401
        ver = tuple(int(x) for x in PIL.__version__.split(".")[:2])
        if ver < (10, 1):
            return None, f"Pillow {PIL.__version__} is older than 10.1 (ImageFont.load_default(size) needs 10.1)"
        return PIL.__version__, None
    except Exception as e:  # noqa: BLE001
        return None, f"Pillow is not importable ({e})"


def draw(lines, noisy):
    import random
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.load_default(size=34)
    img = Image.new("L", (1700, 120 + 64 * len(lines)), 255)
    dr = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        dr.text((80, 60 + 64 * i), line, fill=0, font=font)
    if noisy:
        rnd = random.Random(20251223)
        px = img.load()
        w, h = img.size
        for _ in range(w * h // 60):
            x, y = rnd.randrange(w), rnd.randrange(h)
            px[x, y] = rnd.choice((0, 90, 170))
        img = img.rotate(0.8, resample=Image.BICUBIC, expand=True, fillcolor=255)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=55)
        img = Image.open(io.BytesIO(buf.getvalue())).convert("L")
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def lev(a, b):
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def norm(s):
    return " ".join((s or "").split())


# A whole number token: never started inside a longer number (no digit before it, and no digit followed by a comma or
# point), and taken whole (its own grouping commas and decimals), so 250.00 is not "found" in 1,250.00 or 250.005
# (U2C-8), while a figure after a currency abbreviation's point ("Rs.250.00") is still read as 250.00 (round 3).
NUM = re.compile(r"(?<!\d)(?<!\d[.,])\d[\d,]*(?:\.\d+)?")


def number_tokens(text):
    return [t.rstrip(",") for t in NUM.findall(text or "")]


def measure(ref_lines, hyp):
    ref = norm("\n".join(ref_lines))
    h = norm(hyp)
    figs = [f for line in ref_lines for f in FIG.findall(line)]
    left = {}
    for t in number_tokens(h):
        left[t] = left.get(t, 0) + 1
    marks = []
    for f in figs:  # each occurrence of a figure is matched against one token of the OCR text's own figure list
        ok = left.get(f, 0) > 0
        if ok:
            left[f] -= 1
        marks.append((f, ok))
    return {"cer": (lev(ref, h), len(ref)), "wer": (lev(ref.split(), h.split()), len(ref.split())),
            "figure_recall": (sum(1 for _, ok in marks if ok), len(figs)),
            "figures": marks}


def thresholds(stack):
    out = {}
    for m in ("ocr_cer", "ocr_wer", "ocr_figure_recall"):
        st, rec = H.call(stack.url("config"), "GET", f"/api/masters/EVAL_ACCEPTANCE/{m}")
        out[m] = (rec or {}).get("payload") if st == 200 and rec else None
    return out



def part_c():
    print("\n-- C. the scanned-document accuracy measurement (real tesseract) --")
    tess = shutil.which("tesseract")
    pil, why = pillow()
    if not tess or not pil:
        reason = "tesseract is not on PATH" if not tess else why
        print(f"  NOT RUN  part C: {reason} (neither a pass nor a fail; parts A and B ran)")
        return
    tv = subprocess.run([tess, "--version"], capture_output=True, text=True).stdout.splitlines()[:1]
    langs = subprocess.run([tess, "--list-langs"], capture_output=True, text=True).stdout.splitlines()[1:]
    print(f"  tesseract: {' '.join(tv)}; traineddata: {', '.join(x.strip() for x in langs if x.strip())}; "
          f"Pillow {pil}")
    stack = H.Stack(["counterparty", "origination", "risk"], {}, "scanned-ocr-c",
                    per_service_env={"origination": {"HELIX_OCR_PROVIDER": "tesseract"}})
    try:
        stack.start()
        run_c(stack)
    except Exception as e:  # noqa: BLE001
        check("part C ran to completion", False, repr(e))
    finally:
        stack.stop()


def run_c(stack):
    orig, cfg = stack.url("origination"), stack.url("config")
    cp = H.make_counterparty(stack, "Akshar Paper Mills Ltd", "U21000GJ2014PLC900004")
    ref = H.make_deal(stack, "Akshar Paper Mills Ltd", "Working capital", 20_000_000, cp=cp, rated=False)
    app0 = app_of_record(stack, ref)
    results = {"CLEAN": [], "NOISY": []}
    for stratum in ("CLEAN", "NOISY"):
        for i, lines in enumerate(STATEMENT, 1):
            png = draw(lines, stratum == "NOISY")
            print(f"  image {stratum.lower()}_{i}.png sha256 {hashlib.sha256(png).hexdigest()}")
            st, d = H.upload(orig, ref, f"{stratum.lower()}_{i}.png", png, content_type="image/png", declared="OTHER")
            ok = st == 200 and (d or {}).get("id")
            check(f"{stratum} page {i} uploaded and OCR'd by the real tesseract", ok, f"{st} {str(d)[:200]}")
            if ok:
                results[stratum].append(measure(lines, d.get("extractedText") or ""))
    det = {}
    for e in H.audit(stack, "origination", "Application", ref):
        if e.get("eventType") == "DOCUMENT_UPLOADED":
            det = json.loads(e["detail"]) if isinstance(e.get("detail"), str) else (e.get("detail") or {})
            break
    check("...extraction method OCR_TESSERACT with no ocrLanguages (the shipped record is inactive)",
          det.get("extractionMethod") == "OCR_TESSERACT" and "ocrLanguages" not in det, str(det))

    # Item 5 (rendering a scanned PDF page by page) is cut: today a scanned PDF's bytes go to tesseract as they are,
    # and tesseract cannot read a PDF. The real binary's answer is the existing no-output note, never invented text.
    st, d = H.upload(orig, ref, "scanned_statement.pdf", blank_pdf(), content_type="application/pdf", declared="OTHER")
    pdet = last_upload_detail(stack, ref)
    check("a scanned (image-only) PDF through the real tesseract: today's no-output note, no text",
          st == 200 and "Tesseract returned no output" in (pdet.get("extractionNote") or "")
          and not ((d or {}).get("extractedText") or "").strip(), f"{st} {pdet}")

    check("the application of record is byte-identical after part C's uploads", app_of_record(stack, ref) == app0, "")

    def pooled(rows, metric):
        n = sum(r[metric][0] for r in rows)
        d = sum(r[metric][1] for r in rows)
        return n, d

    def report(th):
        """Each metric pooled AND per stratum under the evaluation harness's own rules (Theme C5): a stratum's size
        is its page count (an item of this measurement is a page)."""
        out = {}
        for metric, key in (("cer", "ocr_cer"), ("wer", "ocr_wer"), ("figure_recall", "ocr_figure_recall")):
            rec = th.get(key)
            strata = []
            for label in ("CLEAN", "NOISY"):
                rows = results[label]
                n, d = pooled(rows, metric)
                ratio = round(n / d, 6) if d else None
                size = len(rows) if d else 0
                strata.append({"dimension": "stratum", "value": label, "numerator": n, "denominator": d,
                               "metricValue": ratio, "size": size, "verdict": EH.stratum_verdict(rec, ratio, size)})
            n, d = pooled(results["CLEAN"] + results["NOISY"], metric)
            value = round(n / d, 6) if d else None
            verdict, why = EH.metric_verdict(rec, value, d, strata)
            out[key] = {"numerator": n, "denominator": d, "value": value, "verdict": verdict, "why": why,
                        "strata": {x["value"]: x for x in strata}}
        return out

    def show(rep):
        for key, m in rep.items():
            print(f"  {key:<18} POOLED  {m['numerator']}/{m['denominator']} = {m['value']}  {m['verdict']}"
                  + (f" ({m['why']})" if m["why"] else ""))
            for label, x in m["strata"].items():
                print(f"  {'':<18} {label:<7} {x['numerator']}/{x['denominator']} = {x['metricValue']} "
                      f"({x['size']} pages)  {x['verdict']}")

    def probe(payload, label):
        st, rec = H.call(cfg, "POST", "/api/masters/EVAL_ACCEPTANCE", {"recordKey": "ocr_cer", "payload": {
            "metric": "ocr_cer", "unit": "RATIO", "label": label, **payload}}, actor="config.admin")
        st2, b = H.approve_master(stack, (rec or {}).get("id"))
        ok = st == 200 and st2 == 200 and (b or {}).get("status") == "ACTIVE"
        rep = report(thresholds(stack))
        print(f"  probe {payload}:")
        show({"ocr_cer": rep["ocr_cer"]})
        return ok, rep, f"{st} {rec} {st2} {b}"

    def others_not_assessed(rep):
        return all(rep[k]["verdict"] == "NOT_ASSESSED" and all(x["verdict"] == "NOT_ASSESSED"
                                                                for x in rep[k]["strata"].values())
                   for k in ("ocr_wer", "ocr_figure_recall"))

    th = thresholds(stack)
    check("no OCR accuracy threshold ships (EVAL_ACCEPTANCE ocr_cer / ocr_wer / ocr_figure_recall absent)",
          all(v is None for v in th.values()), str(th))
    rep = report(th)
    show(rep)
    for stratum in ("CLEAN", "NOISY"):
        figs = [x for r in results[stratum] for x in r["figures"]]
        print(f"  figures {stratum}: " + ", ".join(f"{f} {'found' if ok else 'MISSING'}" for f, ok in figs))
    check("each metric is stated with numerator and denominator, pooled and per stratum (three pages a stratum)",
          all(m["denominator"] > 0 and all(x["denominator"] > 0 and x["size"] == len(STATEMENT)
                                           for x in m["strata"].values()) for m in rep.values()), str(rep))
    check("...and each is NOT_ASSESSED, pooled and per stratum (no threshold is governed)",
          all(m["verdict"] == "NOT_ASSESSED" and all(x["verdict"] == "NOT_ASSESSED" for x in m["strata"].values())
              for m in rep.values()), str(rep))
    check("the CLEAN stratum reads its figures (recall > 0): the measurement reads the real OCR text",
          rep["ocr_figure_recall"]["strata"]["CLEAN"]["numerator"] > 0, str(rep["ocr_figure_recall"]))

    ok, rep, why = probe({"comparator": "<=", "threshold": 1, "illustrative": True},
                         "OCR character error rate (suite probe, trivially met)")
    check("a trivially met ocr_cer <= 1 record is authored on the private config (maker-checker)", ok, why)
    cer = rep["ocr_cer"]
    check("...ocr_cer then reads PASS, pooled and in each stratum; the others stay NOT_ASSESSED",
          cer["verdict"] == "PASS" and all(x["verdict"] == "PASS" for x in cer["strata"].values())
          and others_not_assessed(rep), str(rep))

    ok, rep, why = probe({"comparator": "<=", "threshold": 1, "minStratumSize": len(STATEMENT) + 1},
                         "OCR character error rate (suite probe, thin strata)")
    cer = rep["ocr_cer"]
    check(f"...a version with minStratumSize {len(STATEMENT) + 1} (each stratum has {len(STATEMENT)} pages): each "
          "stratum INSUFFICIENT and the metric INCONCLUSIVE although the pooled value passes, never PASS",
          ok and cer["verdict"] == "INCONCLUSIVE" and all(x["verdict"] == "INSUFFICIENT" for x in cer["strata"].values())
          and "below the minimum stratum size" in (cer["why"] or ""), f"{why} {cer}")

    ok, rep, why = probe({"comparator": "<=", "threshold": 1, "minStratumSize": len(STATEMENT) + 1,
                          "perStratum": False}, "OCR character error rate (suite probe, pooled only)")
    cer = rep["ocr_cer"]
    check("...the same with perStratum false: the threshold is pooled only, so the metric reads PASS",
          ok and cer["verdict"] == "PASS", f"{why} {cer}")

    ok, rep, why = probe({"comparator": "REPORT"}, "OCR character error rate (suite probe, retired)")
    cer = rep["ocr_cer"]
    check("...retired (a REPORT version): ocr_cer is reported, pooled and per stratum, with no pass / fail",
          ok and cer["verdict"] == "REPORTED" and all(x["verdict"] == "REPORTED" for x in cer["strata"].values()),
          f"{why} {cer}")

def main():
    print("== e2e_scanned_ocr: U2c — governed tesseract languages and the scanned-document measurement ==")
    print("\n-- A. stack-free: OcrLanguages --")
    IND.selfcheck("ocr")
    if "--part" in sys.argv:
        parts = sys.argv[sys.argv.index("--part") + 1].upper()
    else:
        parts = "BC"
    if "B" in parts:
        part_b()
    if "C" in parts:
        part_c()
    print(f"\n== e2e_scanned_ocr: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
