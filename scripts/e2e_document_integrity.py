#!/usr/bin/env python3
"""
E1 — document integrity on the ONE document store every service shares (helix-common DMS).

SELF-CONTAINED: a private stack (config, counterparty, origination) on OS-assigned ports over its own temp
HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C `Stack` harness) — it never touches the shared stack. The
test documents are built here in pure Python (text files and hand-written PDFs with exact cross-reference tables);
no fixture, no new dependency.

  origination   the built-in malware check (default) and the UDIN CONTRACT STUB (helix.dms.udin.provider=stub) that
                knows one UDIN; the validity rules' cache is short so a governed master edit is seen at once.
  counterparty  the HTTP malware scanner pointed at an UNLISTED host (127.0.0.2, not on the SCAN egress allow-list)
                and no UDIN provider: proves an unscanned file is never "clean" and an unverified UDIN says so.

What is asserted:
  1. EICAR is detected on both services (the shared store): INFECTED, quarantined, never served (download, copy,
     doc-intel), its text never read (extraction QUARANTINED); a matched signature cannot be accepted, only rejected,
     and only by someone other than the uploader.
  2. A clean upload: NO_KNOWN_SIGNATURE under the built-in check, labelled "not an antivirus engine"; an HTTP scanner
     on an unlisted host never receives a byte, the file is NOT_SCANNED (quarantined, fail-closed), SCAN_EGRESS_REFUSED
     is audited.
  3. Tamper indicators, each with evidence: a PDF with an incremental-update revision (text added by the update, the
     producer changed, modified months after creation); a single-revision PDF whose modification date precedes its
     creation and whose XMP disagrees with its Info dictionary; text typed over a white-out; a page image behind an
     invisible text layer. None of them blocks the document.
  4. UDIN: extracted beside its label; VERIFIED by the contract stub (labelled as the stub), NOT_FOUND for an unknown
     one, NOT VERIFIED where no provider is configured, a membership mismatch, a CA certificate with no UDIN.
  5. The gap report: a stale valuation report, an expired insurance policy, a lapsed sanction letter, a valuation
     report whose date is not stated (NOT ASSESSABLE, never valid); the report moves with its as-of date and with a
     maker-checker edit of the DOCUMENT_VALIDITY_RULE master (and a bad rule is refused 400).
  6. Disposition: X-Actor required, a reason required, a SYSTEM principal refused, the uploader refused (SoD), a role
     recognised outside the control set refused; accept closes the finding, reject closes the document for good.
  7. The original bytes never change: every download is byte-identical to the upload and /verify is intact; the
     watermarked copy carries uploader / time / reference and the ORIGINAL's sha256, and is refused for a non-PDF.
  8. Advisory: the deal's application of record is byte-identical after every check and disposition.

Run:  python3 scripts/e2e_document_integrity.py        (needs: mvn -DskipTests clean package)
"""
import base64
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

R = H.Results()
check = R.check

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
KNOWN_UDIN = "25123456BKCDEF7890"
UNKNOWN_UDIN = "24123456ZZZZZZ0001"


# ---------------------------------------------------------------- HTTP helpers

def raw_get(base, path, actor="credit.ops"):
    req = urllib.request.Request(base + path, method="GET")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)
    except Exception as e:  # noqa: BLE001
        return 0, str(e).encode(), {}


def dms_store(base, subject_type, subject_ref, filename, content, ctype, actor):
    return H.call(base, "POST", "/api/documents", {
        "subjectType": subject_type, "subjectRef": subject_ref, "filename": filename, "contentType": ctype,
        "contentBase64": base64.b64encode(content).decode()}, actor=actor)


def integrity(base, stored_id):
    return H.call(base, "GET", f"/api/documents/{stored_id}/integrity")[1] or {}


def codes(rep):
    return [f.get("code") for f in (rep.get("findings") or [])]


def finding(rep, code):
    for f in rep.get("findings") or []:
        if f.get("code") == code:
            return f
    return None


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- PDF builders (exact xref tables)

def _obj(num, body):
    return f"{num} 0 obj\n".encode() + body + b"\nendobj\n"


def _stream(dict_extra, data):
    return f"<< {dict_extra} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"


def pdf(objs, root=1, info=None, header=b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"):
    out = bytearray(header)
    offs = {}
    for num, body in objs:
        offs[num] = len(out)
        out += _obj(num, body)
    xref = len(out)
    size = max(offs) + 1
    out += f"xref\n0 {size}\n".encode() + b"0000000000 65535 f \n"
    for i in range(1, size):
        out += (f"{offs[i]:010d} 00000 n \n" if i in offs else "0000000000 65535 f \n").encode()
    tr = f"trailer\n<< /Size {size} /Root {root} 0 R" + (f" /Info {info} 0 R" if info else "") + " >>\n"
    out += tr.encode() + f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out), xref, size


def pdf_update(base, base_xref, base_size, objs, root=1, info=None):
    out = bytearray(base)
    offs = {}
    for num, body in objs:
        offs[num] = len(out)
        out += _obj(num, body)
    xref = len(out)
    size = max(base_size, max(offs) + 1)
    out += b"xref\n0 1\n0000000000 65535 f \n"
    for num in sorted(offs):
        out += f"{num} 1\n{offs[num]:010d} 00000 n \n".encode()
    tr = f"trailer\n<< /Size {size} /Root {root} 0 R" + (f" /Info {info} 0 R" if info else "") + f" /Prev {base_xref} >>\n"
    out += tr.encode() + f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def page_objs(content, resources="/Font << /F1 5 0 R >>", contents_ref="4 0 R"):
    return [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << {resources} >> /Contents {contents_ref} >>".encode()),
        (4, _stream("", content)),
        (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
    ]


def text_op(s, y=720):
    return f"BT /F1 12 Tf 72 {y} Td ({s}) Tj ET\n".encode()


def clean_pdf():
    objs = page_objs(text_op("Audited statement FY2025: revenue from operations INR 512 crore."))
    objs.append((6, b"<< /Producer (Microsoft Word) /Creator (Microsoft Word) /CreationDate (D:20250401100000Z) /ModDate (D:20250401100500Z) >>"))
    return pdf(objs, info=6)[0]


def incremental_pdf():
    objs = page_objs(text_op("Net worth as at 31 March 2025: INR 120 crore."))
    objs.append((6, b"<< /Producer (Microsoft Word) /Creator (Microsoft Word) /CreationDate (D:20250101100000Z) /ModDate (D:20250101100000Z) >>"))
    base, xref, size = pdf(objs, info=6)
    upd = [
        (7, _stream("", b"1 1 1 rg 70 640 300 20 re f 0 0 0 rg\n" + text_op("Net worth as at 31 March 2025: INR 920 crore.", 645))),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents [4 0 R 7 0 R] >>"),
        (8, b"<< /Producer (iLovePDF) /Creator (Microsoft Word) /CreationDate (D:20250101100000Z) /ModDate (D:20250915120000Z) >>"),
    ]
    return pdf_update(base, xref, size, upd, info=8), len(base)


def metadata_pdf():
    xmp = (b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
           b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
           b'xmlns:pdf="http://ns.adobe.com/pdf/1.3/" xmlns:xmp="http://ns.adobe.com/xap/1.0/">'
           b'<pdf:Producer>Microsoft Word</pdf:Producer><xmp:ModifyDate>2025-03-01T12:00:00Z</xmp:ModifyDate>'
           b'</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')
    objs = page_objs(text_op("Stock statement as at 31 March 2025."))
    objs[0] = (1, b"<< /Type /Catalog /Pages 2 0 R /Metadata 7 0 R >>")
    objs.append((6, b"<< /Producer (Acrobat Distiller) /Creator (Microsoft Word) /CreationDate (D:20250301120000Z) /ModDate (D:20240101120000Z) >>"))
    objs.append((7, _stream("/Type /Metadata /Subtype /XML", xmp)))
    return pdf(objs, info=6)[0]


def whiteout_pdf():
    content = (text_op("Debt service coverage ratio: 0.8x", 700)
               + b"1 1 1 rg 70 695 260 20 re f 0 0 0 rg\n" + text_op("Debt service coverage ratio: 1.8x", 700))
    objs = page_objs(content)
    objs.append((6, b"<< /Producer (Microsoft Word) /CreationDate (D:20250401100000Z) /ModDate (D:20250401100000Z) >>"))
    return pdf(objs, info=6)[0]


def scanned_pdf():
    content = b"q 612 0 0 792 0 0 cm /Im1 Do Q\nBT 3 Tr /F1 12 Tf 72 720 Td (Title deed of Plot 12 MIDC) Tj ET\n"
    objs = page_objs(content, resources="/Font << /F1 5 0 R >> /XObject << /Im1 9 0 R >>")
    objs.append((6, b"<< /Producer (Scanner OCR) /CreationDate (D:20250401100000Z) /ModDate (D:20250401100000Z) >>"))
    objs.append((9, _stream("/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8", b"\x80")))
    return pdf(objs, info=6)[0]


def d(days):
    return (dt.date.today() + dt.timedelta(days=days)).strftime("%d-%m-%Y")


# ---------------------------------------------------------------- the suite

def main():
    print("== e2e_document_integrity: E1 — scan, tamper indicators, UDIN, validity gaps, disposition, watermark ==")
    canary = H.Canary()
    per = {
        "origination": {"HELIX_DMS_UDIN_PROVIDER": "stub", "HELIX_DMS_UDIN_STUB_KNOWN": KNOWN_UDIN,
                        "HELIX_DMS_VALIDITY_CACHE_TTL_MS": "500"},
        "counterparty": {"HELIX_DMS_SCAN_PROVIDER": "http", "HELIX_DMS_SCAN_HTTP_URL": canary.base + "/scan",
                         "HELIX_DMS_VALIDITY_CACHE_TTL_MS": "500"},
    }
    stack = H.Stack(["counterparty", "origination"], {}, "integrity", per_service_env=per)
    try:
        stack.start()
        run(stack, canary)
    except Exception as e:  # noqa: BLE001
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop()
        canary.stop()
    print(f"\n== e2e_document_integrity: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


def run(stack, canary):
    orig, cpty, cfg = stack.url("origination"), stack.url("counterparty"), stack.url("config")
    cp = H.make_counterparty(stack, "Integrity Test Steel Ltd", "U27100MH2015PLC" + uuid.uuid4().hex[:6].upper())
    st, app = H.call(orig, "POST", "/api/applications", {
        "counterpartyId": cp.get("id"), "counterpartyRef": cp.get("reference"), "counterpartyName": "Integrity Test Steel Ltd",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 250_000_000,
        "currency": "INR", "tenorMonths": 60, "purpose": "working capital", "collateralType": "PROPERTY",
        "collateralValue": 200_000_000, "secured": True}, actor="rm.user")
    if st != 200:
        raise RuntimeError(f"create application: {st} {app}")
    ref = app["reference"]
    app_before = H.canon(H.call(orig, "GET", f"/api/applications/{ref}")[1])

    print("\n-- 0. providers in force --")
    _, prov = H.call(orig, "GET", "/api/documents/integrity/providers")
    ms = (prov or {}).get("malwareScan") or {}
    check("origination: the built-in check is the scanner, labelled not an antivirus engine",
          ms.get("provider") == "BUILT_IN" and "not an antivirus engine" in str(ms.get("label")), str(ms))
    check("origination: the UDIN provider is the contract stub, labelled so",
          ((prov or {}).get("certificateVerification") or {}).get("provider") == "STUB"
          and "stub" in str((prov or {}).get("certificateVerification")), str(prov))
    _, cprov = H.call(cpty, "GET", "/api/documents/integrity/providers")
    check("counterparty: the HTTP scanner is configured, fail-closed",
          ((cprov or {}).get("malwareScan") or {}).get("provider") == "HTTP"
          and ((cprov or {}).get("malwareScan") or {}).get("failClosed") is True, str(cprov))

    print("\n-- 1. EICAR is detected on the shared store, quarantined and never served --")
    payload = b"Board resolution draft\n" + EICAR + b"\n"
    st, doc = H.upload(orig, ref, "board_resolution.txt", payload, content_type="text/plain", declared="OTHER",
                       actor="analyst.user")
    check("origination: the EICAR upload is accepted as a document row (stored for evidence)", st == 200, f"{st} {doc}")
    sid = (doc or {}).get("storedDocId")
    rep = integrity(orig, sid)
    f = finding(rep, "MALWARE_SIGNATURE_MATCHED")
    check("origination: INFECTED (EICAR-Test-File), status QUARANTINED, a HIGH blocking finding",
          rep.get("scanStatus") == "INFECTED" and rep.get("status") == "QUARANTINED" and f is not None
          and f.get("severity") == "HIGH" and f.get("blocking") is True and rep.get("scanSignature") == "EICAR-Test-File",
          json.dumps(rep)[:400])
    check("...its text was never read (extraction QUARANTINED, no extracted text)",
          (doc or {}).get("extractionMethod") == "QUARANTINED" and not (doc or {}).get("extractedText"), str(doc)[:300])
    s, body, _ = raw_get(orig, f"/api/documents/{sid}")
    check("...the download is refused 409 DOCUMENT_QUARANTINED", s == 409 and b"DOCUMENT_QUARANTINED" in body, f"{s} {body[:200]}")
    s, body = H.call(orig, "POST", f"/api/doc-intel/documents/{doc.get('id')}/extract", actor="analyst.user")
    check("...doc-intel refuses to extract from it (409)", s == 409, f"{s} {body}")
    ev = H.audit(stack, "origination", "StoredDocument", str(sid))
    scanned = [e for e in ev if e.get("eventType") == "DOCUMENT_SCANNED"]
    check("...the scan is stamped DOCUMENT_SCANNED by the engine (SYSTEM)",
          scanned and scanned[0].get("actorType") == "SYSTEM", str([(e.get("eventType"), e.get("actorType")) for e in ev]))
    s, body = H.call(orig, "POST", f"/api/documents/integrity/findings/{f['id']}/disposition",
                     {"decision": "ACCEPT", "reason": "looks like a test string to me"}, actor="credit.ops")
    check("...a matched malware signature cannot be accepted (409 MALWARE_NOT_ACCEPTABLE)",
          s == 409 and "MALWARE_NOT_ACCEPTABLE" in json.dumps(body), f"{s} {body}")
    s, body = H.call(orig, "POST", f"/api/documents/integrity/findings/{f['id']}/disposition",
                     {"decision": "REJECT_DOCUMENT", "reason": "my own upload, removing it"}, actor="analyst.user")
    check("...the uploader cannot reject their own upload (403 SoD)", s == 403 and "uploader" in json.dumps(body), f"{s} {body}")
    s, body = H.call(orig, "POST", f"/api/documents/integrity/findings/{f['id']}/disposition",
                     {"decision": "REJECT_DOCUMENT", "reason": "EICAR test signature; the file is removed from the deal"},
                     actor="credit.ops")
    check("...a different person rejects it: REJECTED, never served", s == 200 and (body or {}).get("status") == "REJECTED"
          and (body or {}).get("servable") is False, f"{s} {json.dumps(body)[:300]}")
    s, body, _ = raw_get(orig, f"/api/documents/{sid}")
    check("...the download stays refused (409 DOCUMENT_REJECTED)", s == 409 and b"DOCUMENT_REJECTED" in body, f"{s} {body[:160]}")
    s, body = H.call(orig, "GET", f"/api/documents/{sid}/verify")
    check("...and its stored bytes are intact (sha256 unchanged)", s == 200 and (body or {}).get("intact") is True
          and (body or {}).get("sha256Expected") == sha(payload), str(body))

    st, cdoc = dms_store(cpty, "Counterparty", cp.get("reference"), "kyc_bundle.txt", b"KYC pack\n" + EICAR, "text/plain", "rm.user")
    crep = integrity(cpty, (cdoc or {}).get("id"))
    check("counterparty (the same shared store): EICAR is INFECTED before the HTTP scanner is even asked",
          st == 200 and crep.get("scanStatus") == "INFECTED" and crep.get("scanProvider") == "BUILT_IN"
          and crep.get("status") == "QUARANTINED", json.dumps(crep)[:300])

    print("\n-- 2. clean uploads: no known signature is not 'clean'; an unscanned file is not 'clean' either --")
    cpdf = clean_pdf()
    st, cdocrow = H.upload(orig, ref, "audited_fs_fy2025.pdf", cpdf, content_type="application/pdf",
                           declared="FINANCIAL_STATEMENT", actor="analyst.user")
    csid = (cdocrow or {}).get("storedDocId")
    crep2 = integrity(orig, csid)
    check("origination: a clean PDF is NO_KNOWN_SIGNATURE (the built-in check), status NO_FINDINGS, servable",
          crep2.get("scanStatus") == "NO_KNOWN_SIGNATURE" and crep2.get("status") == "NO_FINDINGS"
          and crep2.get("servable") is True and "not an antivirus engine" in str(crep2.get("scanLabel")), json.dumps(crep2)[:400])
    hits0 = canary.count()
    st, ndoc = dms_store(cpty, "Counterparty", cp.get("reference"), "board_minutes.txt",
                         b"Minutes of the board meeting held on 3 March 2026.\n", "text/plain", "rm.user")
    nrep = integrity(cpty, (ndoc or {}).get("id"))
    nf = finding(nrep, "NOT_SCANNED")
    check("counterparty: the HTTP scanner's host is not on the SCAN allow-list -> NOT_SCANNED, quarantined (fail-closed)",
          nrep.get("scanStatus") == "NOT_SCANNED" and nrep.get("status") == "QUARANTINED" and nf is not None
          and nf.get("blocking") is True and "egress" in str(nrep.get("scanDetail")).lower(), json.dumps(nrep)[:400])
    check("...and not one byte reached that host", canary.count() == hits0, f"{hits0} -> {canary.count()}")
    refused = [e for e in H.audit(stack, "counterparty", "AiSafety", "127.0.0.2") if e.get("eventType") == "SCAN_EGRESS_REFUSED"]
    if canary.url_host != "127.0.0.2":
        refused = [e for e in H.audit(stack, "counterparty", "AiSafety", canary.url_host) if e.get("eventType") == "SCAN_EGRESS_REFUSED"]
    check("...SCAN_EGRESS_REFUSED is audited (SYSTEM)", bool(refused) and refused[0].get("actorType") == "SYSTEM", str(refused)[:200])
    s, body = H.call(cpty, "POST", f"/api/documents/integrity/findings/{nf['id']}/disposition",
                     {"decision": "ACCEPT", "reason": "internal minutes; the scanner outage is known and logged"},
                     actor="compliance.officer")
    after = integrity(cpty, (ndoc or {}).get("id"))
    check("...a control person accepts the unscanned risk with a reason: released (REVIEWED), now served",
          s == 200 and after.get("status") == "REVIEWED" and after.get("servable") is True
          and after.get("releasedBy") == "compliance.officer", f"{s} {json.dumps(after)[:300]}")

    print("\n-- 3. tamper indicators (findings with evidence, never a block by themselves) --")
    ipdf, original_len = incremental_pdf()
    st, idoc = H.upload(orig, ref, "net_worth_certificate.pdf", ipdf, content_type="application/pdf", declared="OTHER",
                        actor="analyst.user")
    isid = (idoc or {}).get("storedDocId")
    irep = integrity(orig, isid)
    inc = finding(irep, "PDF_INCREMENTAL_UPDATE")
    check("a PDF with an incremental-update revision: PDF_INCREMENTAL_UPDATE with the revisions and the bytes appended",
          inc is not None and (inc.get("evidence") or {}).get("revisions") == 2
          and (inc.get("evidence") or {}).get("originalEndsAtByte", 0) > 0, json.dumps(inc)[:400])
    added = finding(irep, "PDF_TEXT_ADDED_IN_UPDATE")
    check("...the text the update drew is quoted (INR 920 crore)", added is not None and "920" in json.dumps(added), json.dumps(added)[:300])
    check("...the producer changed between revisions (Microsoft Word -> iLovePDF)",
          finding(irep, "PDF_PRODUCER_CHANGED") is not None and "iLovePDF" in json.dumps(finding(irep, "PDF_PRODUCER_CHANGED")), codes(irep))
    check("...modified months after it was created (PDF_METADATA_DATE_MISMATCH)", "PDF_METADATA_DATE_MISMATCH" in codes(irep), codes(irep))
    check("...an editing tool is the last producer (PDF_EDITOR_PRODUCER, informational)", "PDF_EDITOR_PRODUCER" in codes(irep), codes(irep))
    check("...the white-out in the update is reported too (PDF_TEXT_OVER_WHITEOUT)", "PDF_TEXT_OVER_WHITEOUT" in codes(irep), codes(irep))
    check("...and the document is NOT blocked: FINDINGS_OPEN, still served",
          irep.get("status") == "FINDINGS_OPEN" and irep.get("servable") is True, irep.get("status"))
    s, body, _ = raw_get(orig, f"/api/documents/{isid}")
    check("...its download is byte-identical to the upload", s == 200 and body == ipdf, f"{s} {len(body)} vs {len(ipdf)}")

    mpdf = metadata_pdf()
    st, mdoc = H.upload(orig, ref, "stock_statement_mar25.pdf", mpdf, content_type="application/pdf", declared="OTHER",
                        actor="analyst.user")
    mrep = integrity(orig, (mdoc or {}).get("storedDocId"))
    check("a metadata mismatch: the modification date precedes the creation date (PDF_MODIFIED_BEFORE_CREATED)",
          "PDF_MODIFIED_BEFORE_CREATED" in codes(mrep) and "D:2024" in json.dumps(finding(mrep, "PDF_MODIFIED_BEFORE_CREATED")),
          codes(mrep))
    check("...and the XMP packet disagrees with the Info dictionary (PDF_XMP_INFO_MISMATCH, producer named)",
          "PDF_XMP_INFO_MISMATCH" in codes(mrep) and "Acrobat Distiller" in json.dumps(finding(mrep, "PDF_XMP_INFO_MISMATCH")),
          codes(mrep))
    check("...a single-revision file shows no incremental update", "PDF_INCREMENTAL_UPDATE" not in codes(mrep), codes(mrep))

    wrep = integrity(orig, (H.upload(orig, ref, "dscr_workings.pdf", whiteout_pdf(), content_type="application/pdf",
                                     declared="OTHER", actor="analyst.user")[1] or {}).get("storedDocId"))
    wf = finding(wrep, "PDF_TEXT_OVER_WHITEOUT")
    check("text typed over a white-out is reported with the text drawn on top (1.8x)",
          wf is not None and "1.8x" in json.dumps(wf), json.dumps(wrep.get("findings"))[:300])
    srep = integrity(orig, (H.upload(orig, ref, "title_deed_scan.pdf", scanned_pdf(), content_type="application/pdf",
                                     declared="OTHER", actor="analyst.user")[1] or {}).get("storedDocId"))
    check("a page image behind an invisible text layer is reported (PDF_IMAGE_PAGE_BEHIND_TEXT_LAYER, informational)",
          "PDF_IMAGE_PAGE_BEHIND_TEXT_LAYER" in codes(srep)
          and (finding(srep, "PDF_IMAGE_PAGE_BEHIND_TEXT_LAYER") or {}).get("status") == "NOTED", codes(srep))
    trep = integrity(orig, csid)
    check("a non-tampered PDF carries no tamper finding", not [c for c in codes(trep) if str(c).startswith("PDF_")], codes(trep))

    print("\n-- 4. CA certificate: UDIN extraction and verification --")
    cert = (f"CERTIFICATE\nWe, Rao & Iyer, Chartered Accountants, certify that the tangible net worth of Integrity Test "
            f"Steel Ltd as at 31 March 2025 was INR 250 crore.\nFor Rao & Iyer, Chartered Accountants\nCA R. Iyer, Partner, "
            f"Membership No. 123456\nUDIN: {KNOWN_UDIN}\n").encode()
    urep = integrity(orig, (H.upload(orig, ref, "networth_ca_certificate.txt", cert, declared="OTHER", actor="analyst.user")[1]
                            or {}).get("storedDocId"))
    uv = finding(urep, "UDIN_VERIFIED")
    check("the UDIN is read beside its label and VERIFIED by the contract stub (labelled as the stub)",
          uv is not None and (uv.get("evidence") or {}).get("udin") == KNOWN_UDIN
          and (uv.get("evidence") or {}).get("membershipNumber") == "123456" and "stub" in json.dumps(uv).lower(),
          json.dumps(urep.get("findings"))[:400])
    cert2 = cert.replace(KNOWN_UDIN.encode(), UNKNOWN_UDIN.encode())
    nrep2 = integrity(orig, (H.upload(orig, ref, "dscr_ca_certificate.txt", cert2, declared="OTHER", actor="analyst.user")[1]
                             or {}).get("storedDocId"))
    check("an unknown UDIN is NOT_FOUND by the stub (a WARN finding to review)",
          (finding(nrep2, "UDIN_NOT_FOUND") or {}).get("severity") == "WARN", codes(nrep2))
    cert3 = cert.replace(b"Membership No. 123456", b"Membership No. 654321")
    mm = integrity(orig, (H.upload(orig, ref, "turnover_ca_certificate.txt", cert3, declared="OTHER", actor="analyst.user")[1]
                          or {}).get("storedDocId"))
    check("a UDIN whose membership number differs from the certificate's is flagged (UDIN_MEMBERSHIP_MISMATCH)",
          "UDIN_MEMBERSHIP_MISMATCH" in codes(mm), codes(mm))
    nou = integrity(orig, (H.upload(orig, ref, "stock_ca_certificate.txt",
                                    b"We, Rao & Iyer, Chartered Accountants, certify the stock as at 31 March 2025.\n"
                                    b"CA R. Iyer, Membership No. 123456\n", declared="OTHER", actor="analyst.user")[1]
                           or {}).get("storedDocId"))
    check("a CA certificate with no UDIN is a finding (CA_CERTIFICATE_WITHOUT_UDIN)", "CA_CERTIFICATE_WITHOUT_UDIN" in codes(nou), codes(nou))
    _, cc = dms_store(cpty, "Counterparty", cp.get("reference"), "ca_certificate.txt", cert, "text/plain", "rm.user")
    cnv = finding(integrity(cpty, (cc or {}).get("id")), "UDIN_NOT_VERIFIED")
    check("counterparty (no provider): the same UDIN is NOT VERIFIED, and says no provider is configured",
          cnv is not None and "no" in str(cnv.get("title")).lower() and "provider" in str(cnv.get("title")).lower()
          and cnv.get("severity") == "INFO", json.dumps(cnv)[:300])

    print("\n-- 5. the validity / expiry gap report (governed by DOCUMENT_VALIDITY_RULE) --")
    val = f"VALUATION REPORT\nProperty: Plot 12, MIDC Taloja\nDate of valuation: {d(-400)}\nFair market value: INR 45 crore\n".encode()
    vrep = integrity(orig, (H.upload(orig, ref, "valuation_report_plot12.txt", val, declared="OTHER", actor="analyst.user")[1]
                            or {}).get("storedDocId"))
    check("a valuation report dated 400 days ago is VALUATION_REPORT_STALE (max 365 days, the governed rule)",
          (finding(vrep, "VALUATION_REPORT_STALE") or {}).get("evidence", {}).get("maxAgeDays") == 365
          and vrep.get("documentKind") == "VALUATION_REPORT", json.dumps(vrep.get("findings"))[:400])
    ins = f"INSURANCE POLICY SCHEDULE\nInsured: Integrity Test Steel Ltd\nSum insured: INR 40 crore\nPeriod of insurance: {d(-375)} to {d(-10)}\n".encode()
    irep2 = integrity(orig, (H.upload(orig, ref, "insurance_policy_schedule.txt", ins, declared="OTHER", actor="analyst.user")[1]
                             or {}).get("storedDocId"))
    check("an insurance policy whose period ended 10 days ago is INSURANCE_EXPIRED (the range's END date)",
          (finding(irep2, "INSURANCE_EXPIRED") or {}).get("evidence", {}).get("daysPastExpiry") == 10, codes(irep2))
    san = (f"SANCTION LETTER\nDate: {d(-200)}\nWe are pleased to sanction the following facility to Integrity Test Steel Ltd.\n"
           f"This sanction is valid till {d(-110)}.\n").encode()
    srep2 = integrity(orig, (H.upload(orig, ref, "sanction_letter.txt", san, declared="OTHER", actor="analyst.user")[1]
                             or {}).get("storedDocId"))
    check("a sanction letter past its validity is SANCTION_LETTER_LAPSED", "SANCTION_LETTER_LAPSED" in codes(srep2), codes(srep2))
    und = integrity(orig, (H.upload(orig, ref, "valuation_report_godown.txt",
                                    b"VALUATION REPORT\nProperty: Godown 4\nFair market value: INR 3 crore\n",
                                    declared="OTHER", actor="analyst.user")[1] or {}).get("storedDocId"))
    check("a valuation report with no stated date is NOT ASSESSABLE (VALIDITY_DATE_NOT_STATED), never read as valid",
          "VALIDITY_DATE_NOT_STATED" in codes(und) and "NOT ASSESSABLE" in json.dumps(und), codes(und))
    _, gaps = H.call(orig, "GET", f"/api/documents/integrity/gaps?subjectRef={H.q(ref)}&subjectType=Application")
    by = {g.get("filename"): g for g in (gaps or {}).get("documents") or []}
    check("the gap report lists each governed document with its gap",
          by.get("valuation_report_plot12.txt", {}).get("gap") == "VALUATION_REPORT_STALE"
          and by.get("insurance_policy_schedule.txt", {}).get("gap") == "INSURANCE_EXPIRED"
          and by.get("sanction_letter.txt", {}).get("gap") == "SANCTION_LETTER_LAPSED"
          and by.get("valuation_report_godown.txt", {}).get("gap") == "VALIDITY_DATE_NOT_STATED"
          and (gaps or {}).get("gaps", 0) >= 4, json.dumps(gaps)[:500])
    past = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    _, gaps_past = H.call(orig, "GET", f"/api/documents/integrity/gaps?subjectRef={H.q(ref)}&asOf={past}")
    byp = {g.get("filename"): g for g in (gaps_past or {}).get("documents") or []}
    check("...as of 30 days ago the insurance had not yet expired (the report moves with its as-of date)",
          byp.get("insurance_policy_schedule.txt", {}).get("gap") in ("INSURANCE_EXPIRING", "NONE")
          and byp.get("valuation_report_plot12.txt", {}).get("gap") == "VALUATION_REPORT_STALE", json.dumps(byp)[:400])
    s, body = H.call(cfg, "POST", "/api/masters/DOCUMENT_VALIDITY_RULE",
                     {"recordKey": "VALUATION_REPORT", "payload": {"label": "Valuation report", "basis": "REPORT_DATE",
                                                                   "maxAgeDays": -5, "dateLabels": ["date of valuation"],
                                                                   "filenameKeywords": ["valuation"]}}, actor="config.admin")
    check("a DOCUMENT_VALIDITY_RULE with a non-positive max age is refused 400", s == 400, f"{s} {body}")
    rule = {"label": "Valuation report", "basis": "REPORT_DATE", "maxAgeDays": 500, "warnWithinDays": 30,
            "filenameKeywords": ["valuation"], "textKeywords": ["valuation report", "valuer", "fair market value"],
            "dateLabels": ["date of valuation", "valuation date", "report date"]}
    s, rec = H.call(cfg, "POST", "/api/masters/DOCUMENT_VALIDITY_RULE", {"recordKey": "VALUATION_REPORT", "payload": rule},
                    actor="config.admin")
    s2, appr = H.call(cfg, "POST", f"/api/masters/records/{(rec or {}).get('id')}/approve", actor="config.admin")
    check("the master edit is maker-checker (the maker cannot approve it)", s == 200 and s2 in (400, 403, 409), f"{s} {s2} {appr}")
    s3, _ = H.call(cfg, "POST", f"/api/masters/records/{(rec or {}).get('id')}/approve", actor="config.checker")
    time.sleep(1.2)
    _, gaps2 = H.call(orig, "GET", f"/api/documents/integrity/gaps?subjectRef={H.q(ref)}")
    by2 = {g.get("filename"): g for g in (gaps2 or {}).get("documents") or []}
    vrule = [r for r in (gaps2 or {}).get("rules") or [] if r.get("kind") == "VALUATION_REPORT"]
    check("after a second person approves a 500-day maximum, the 400-day-old report is within its validity",
          s3 == 200 and by2.get("valuation_report_plot12.txt", {}).get("gap") == "NONE"
          and vrule and vrule[0].get("maxAgeDays") == 500 and "MASTER" in str(vrule[0].get("source")),
          json.dumps({"gap": by2.get("valuation_report_plot12.txt"), "rule": vrule})[:400])

    print("\n-- 6. disposition: a named person who is not the uploader, with a reason --")
    fid = inc["id"]
    path = f"/api/documents/integrity/findings/{fid}/disposition"
    s, body = H.call(orig, "POST", path, {"decision": "ACCEPT", "reason": "re-saved by the auditor"}, actor=None)
    check("no X-Actor -> 400", s == 400, f"{s} {body}")
    s, body = H.call(orig, "POST", path, {"decision": "ACCEPT", "reason": ""}, actor="credit.ops")
    check("no reason -> 400", s == 400, f"{s} {body}")
    s, body = H.call(orig, "POST", path, {"decision": "ACCEPT", "reason": "re-saved by the auditor"}, actor="system.batch")
    check("a SYSTEM principal -> 403", s == 403, f"{s} {body}")
    s, body = H.call(orig, "POST", path, {"decision": "ACCEPT", "reason": "re-saved by the auditor"}, actor="analyst.user")
    check("the uploader -> 403 (disposer ≠ uploader)", s == 403 and "uploader" in json.dumps(body), f"{s} {body}")
    s, body = H.call(orig, "POST", path, {"decision": "ACCEPT", "reason": "re-saved by the auditor"}, actor="rm.user")
    check("a role recognised outside the control set (RM) -> 403", s == 403, f"{s} {body}")
    s, body = H.call(orig, "POST", path, {"decision": "ACCEPT",
                                          "reason": "auditor re-issued the certificate; original on file matches"},
                     actor="credit.ops")
    acc = next((x for x in (body or {}).get("findings") or [] if x.get("id") == fid), {})
    check("a control person accepts it with a reason: ACCEPTED, named, the rest still open",
          s == 200 and acc.get("status") == "ACCEPTED" and acc.get("dispositionedBy") == "credit.ops"
          and (body or {}).get("status") == "FINDINGS_OPEN", f"{s} {json.dumps(body)[:300]}")
    s, body = H.call(orig, "POST", path, {"decision": "ACCEPT", "reason": "again"}, actor="credit.officer")
    check("an accepted finding cannot be accepted twice (409)", s == 409, f"{s} {body}")
    ev = [e for e in H.audit(stack, "origination", "StoredDocument", str(isid)) if e.get("eventType") == "INTEGRITY_FINDING_ACCEPTED"]
    check("...the acceptance is a HUMAN audit event naming the person", ev and ev[0].get("actor") == "credit.ops"
          and ev[0].get("actorType") == "HUMAN", str(ev)[:200])
    s, body = H.call(orig, "POST", f"/api/documents/integrity/findings/{wf['id']}/disposition",
                     {"decision": "REJECT_DOCUMENT", "reason": "DSCR figure typed over a white-out; ask for the original"},
                     actor="compliance.officer")
    wsid = wrep.get("storedDocumentId")
    s2, _, _ = raw_get(orig, f"/api/documents/{wsid}")
    check("rejecting a document on a tamper finding: REJECTED, all its findings closed, never served again",
          s == 200 and (body or {}).get("status") == "REJECTED" and s2 == 409
          and all(x.get("status") == "DOCUMENT_REJECTED" for x in (body or {}).get("findings") or []), f"{s} {s2}")
    _, lst = H.call(orig, "GET", f"/api/documents/integrity?subjectRef={H.q(ref)}&subjectType=Application")
    statuses = {r.get("filename"): r.get("status") for r in lst or []}
    check("the list read carries every document's status chip", statuses.get("dscr_workings.pdf") == "REJECTED"
          and statuses.get("audited_fs_fy2025.pdf") == "NO_FINDINGS" and statuses.get("board_resolution.txt") == "REJECTED",
          str(statuses))

    print("\n-- 7. the original never changes; the watermarked copy carries who and when --")
    s, body, hdr = raw_get(orig, f"/api/documents/{csid}", actor="credit.officer")
    check("the original download is byte-identical to the upload", s == 200 and body == cpdf, f"{s}")
    s, copy, hdr = raw_get(orig, f"/api/documents/{csid}/watermarked", actor="credit.officer")
    hl = {k.lower(): v for k, v in hdr.items()}
    check("the watermarked copy is a different file that names the uploader, the reference and its recipient",
          s == 200 and copy != cpdf and copy.startswith(b"%PDF") and b"Uploaded by analyst.user" in copy
          and ref.encode() in copy and b"Copy issued to credit.officer" in copy, f"{s} {copy[:80]}")
    check("...its X-Document-Sha256 is the ORIGINAL's digest; X-Copy-Sha256 is the copy's",
          hl.get("x-document-sha256") == sha(cpdf) and hl.get("x-copy-sha256") == sha(copy), str(hl)[:300])
    check("...and it quotes the first characters of the original's sha256", sha(cpdf)[:16].encode() in copy, "")
    s, body = H.call(orig, "GET", f"/api/documents/{csid}/verify")
    check("after the copy, the stored original still verifies (intact)", (body or {}).get("intact") is True
          and (body or {}).get("sha256Actual") == sha(cpdf), str(body))
    s, body, _ = raw_get(orig, f"/api/documents/{csid}/watermarked", actor=None)
    check("a copy with no X-Actor is refused 400 (it names the person it is issued to)", s == 400, f"{s}")
    s, body, _ = raw_get(orig, f"/api/documents/{(H.upload(orig, ref, 'note.txt', b'plain note', declared='OTHER', actor='analyst.user')[1] or {}).get('storedDocId')}/watermarked")
    check("a non-PDF is refused 409 WATERMARK_NOT_APPLICABLE (never the original in its place)",
          s == 409 and b"WATERMARK_NOT_APPLICABLE" in body, f"{s} {body[:120]}")
    ev = [e for e in H.audit(stack, "origination", "StoredDocument", str(csid)) if e.get("eventType") == "DOCUMENT_WATERMARKED_COPY_ISSUED"]
    check("...the copy is audited (HUMAN, the recipient, with both digests)", ev and ev[0].get("actor") == "credit.officer"
          and (ev[0].get("detail") or {}).get("originalSha256") == sha(cpdf), str(ev)[:300])

    print("\n-- 8. advisory: nothing of record moved --")
    app_after = H.canon(H.call(orig, "GET", f"/api/applications/{ref}")[1])
    check("the application of record is byte-identical after every check and disposition", app_before == app_after,
          f"{app_before[:200]} vs {app_after[:200]}")
    s, nf404 = H.call(orig, "GET", "/api/documents/987654/integrity")
    check("the integrity read of a document the store does not hold is 404", s == 404, f"{s} {nf404}")


if __name__ == "__main__":
    main()
