"""Turning an uploaded file into pages of text -- and refusing a scan.

THE REFUSAL IS THE POINT OF THIS MODULE. The evidence ledger cites
(document, page) and `assessment/validation.py` refuses a quote it cannot
locate in the stored page. A scanned PDF has no text layer, so accepting it as
empty pages would pass every check this system has: the document would sit in
the evidence base looking ingested, and every parameter relying on it would
come back insufficient_evidence with nothing to say the cause was an image
rather than a document that did not address the question.

PAGINATION IS THE OTHER HALF. A stored citation resolves only while the same
file paginates the same way, so every format's page anchor has to be stable
and the synthetic ones have to be deterministic.
"""
import io
import json
import unittest
import zipfile
import zlib

from tests.helpers import ROOT

from documents import ExtractionError, extract, sniff
from documents.pdf import PdfError, Pdf, read_pdf, read_pdf_report

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


# ── fixtures built here, so there is no binary in the repo ────────────────────
def make_pdf(pages, image_only=False, encrypted=False):
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
            3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"}
    kids = " ".join("%d 0 R" % (4 + 2 * i) for i in range(len(pages)))
    objs[2] = ("<< /Type /Pages /Count %d /Kids [%s] >>"
               % (len(pages), kids)).encode()
    streams = {}
    for i, text in enumerate(pages):
        number = 4 + 2 * i
        objs[number] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            "/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>"
            % (number + 1)).encode()
        if image_only or text is None:
            streams[number + 1] = b"q 100 0 0 100 50 700 cm /Im0 Do Q"
        else:
            parts = [b"BT /F1 11 Tf 50 780 Td 14 TL"]
            for line in text.split("\n"):
                escaped = (line.replace("\\", "\\\\")
                           .replace("(", "\\(").replace(")", "\\)"))
                parts.append(("(%s) Tj T*" % escaped).encode())
            parts.append(b"ET")
            streams[number + 1] = b"\n".join(parts)
    buf = bytearray(b"%PDF-1.5\n")
    offsets = {}
    for number in sorted(set(objs) | set(streams)):
        offsets[number] = len(buf)
        if number in objs:
            buf += b"%d 0 obj\n%s\nendobj\n" % (number, objs[number])
        else:
            raw = zlib.compress(streams[number])
            buf += (b"%d 0 obj\n<< /Length %d /Filter /FlateDecode >>\n"
                    b"stream\n" % (number, len(raw)))
            buf += raw + b"\nendstream\nendobj\n"
    start = len(buf)
    top = max(offsets) + 1
    buf += b"xref\n0 %d\n0000000000 65535 f \n" % top
    for n in range(1, top):
        buf += b"%010d 00000 n \n" % offsets.get(n, 0)
    trailer = b"<< /Size %d /Root 1 0 R" % top
    if encrypted:
        trailer += b" /Encrypt 99 0 R"
    trailer += b" >>"
    buf += b"trailer\n%s\nstartxref\n%d\n%%%%EOF" % (trailer, start)
    return bytes(buf)


def make_docx(body_xml):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml",
                    '<?xml version="1.0"?><w:document xmlns:w="%s"><w:body>'
                    '%s</w:body></w:document>' % (W, body_xml))
    return buf.getvalue()


REAL = ["ACME SPECIALITY CHEMICALS LIMITED\nAnnual Report 2025\n\n"
        "The managing director has 18 years of relevant industry experience.",
        "NOTES TO ACCOUNTS\n\nContingent liabilities: disputed tax demand of "
        "Rs 240 lakhs pending before the CIT(A)."]


class AScanIsRefused(unittest.TestCase):
    def test_an_image_only_pdf_is_refused_by_name(self):
        with self.assertRaises(ExtractionError) as caught:
            extract(make_pdf(["a", "b"], image_only=True), "scan.pdf")
        self.assertEqual(caught.exception.code, "pdf_is_a_scan")
        message = caught.exception.message
        self.assertIn("2 page(s)", message, "the page count must be reported")
        self.assertIn("no text layer", message)
        self.assertIn("OCR", message, "the remedy must be named")

    def test_it_is_not_accepted_as_empty_pages(self):
        """The failure this whole module exists to prevent."""
        with self.assertRaises(ExtractionError):
            extract(make_pdf([None, None]), "scan.pdf")

    def test_a_bare_image_upload_is_refused(self):
        with self.assertRaises(ExtractionError) as caught:
            extract(b"\x89PNG\r\n\x1a\n" + b"0" * 64, "page1.png")
        self.assertEqual(caught.exception.code, "image_no_ocr")

    def test_a_partial_scan_keeps_the_readable_pages(self):
        """A born-digital report with scanned annexures is the common shape of
        a real credit file. Refusing the whole file would lose the 12 readable
        pages; accepting it silently would hide that 2 are missing."""
        data = make_pdf([REAL[0], None, REAL[1], None])
        out = extract(data, "mixed.pdf")
        self.assertEqual([p["page_no"] for p in out.pages], [1, 3])
        self.assertEqual(out.empty_pages, [2, 4])
        self.assertTrue(any("no text layer" in n for n in out.notes),
                        out.notes)
        self.assertTrue(any("2, 4" in n for n in out.notes), out.notes)

    def test_the_empty_page_numbers_are_the_real_ones(self):
        """Page 3 must still be page 3 after page 2 was dropped -- a citation
        to page 3 has to keep resolving."""
        out = extract(make_pdf([None, None, REAL[0]]), "x.pdf")
        self.assertEqual([p["page_no"] for p in out.pages], [3])


class APdfWithTextIsRead(unittest.TestCase):
    def test_the_text_comes_back_per_page(self):
        out = extract(make_pdf(REAL), "annual.pdf")
        self.assertEqual(out.kind, "pdf")
        self.assertEqual(out.pagination, "pdf page numbers")
        self.assertEqual(len(out.pages), 2)
        self.assertIn("ACME SPECIALITY CHEMICALS", out.pages[0]["text"])
        self.assertIn("18 years", out.pages[0]["text"])
        self.assertIn("240 lakhs", out.pages[1]["text"])

    def test_a_quote_is_locatable_in_the_stored_page(self):
        """The actual requirement: validation.py must be able to find it."""
        out = extract(make_pdf(REAL), "annual.pdf")
        quote = "disputed tax demand of Rs 240 lakhs"
        page = next(p for p in out.pages if quote in p["text"])
        self.assertEqual(page["page_no"], 2)

    def test_parentheses_and_backslashes_survive(self):
        out = extract(make_pdf(["Demand before the CIT(A) \\ appeal stage, "
                                "pending as at 31 March 2025."]), "x.pdf")
        self.assertIn("CIT(A)", out.pages[0]["text"])

    def test_an_encrypted_pdf_is_refused_rather_than_bypassed(self):
        with self.assertRaises(ExtractionError) as caught:
            extract(make_pdf(REAL, encrypted=True), "locked.pdf")
        self.assertEqual(caught.exception.code, "pdf_encrypted")
        self.assertIn("will not attempt to bypass", caught.exception.message)

    def test_a_truncated_pdf_says_so(self):
        with self.assertRaises(ExtractionError):
            extract(b"%PDF-1.5\ngarbage with no objects at all", "x.pdf")

    def test_binary_content_named_pdf_is_refused_as_not_text(self):
        """`latin-1` decodes EVERY byte, so a binary file fell through to the
        text reader and produced pages of mojibake -- a document in the
        evidence base that cannot support any quote."""
        with self.assertRaises(ExtractionError) as caught:
            extract(b"\x00\x01\x02\x03" * 64, "report.pdf")
        self.assertEqual(caught.exception.code, "not_text")
        self.assertIn("Supported:", caught.exception.message)

    def test_real_text_with_accents_is_not_mistaken_for_binary(self):
        out = extract("Société Générale — résumé of the façade, "
                      "long enough to count as a page.".encode("utf-8"),
                      "note.txt")
        self.assertIn("Société", out.pages[0]["text"])

    def test_objects_are_found_without_a_usable_xref(self):
        """An incremental update or a broken xref is common in the wild."""
        data = bytearray(make_pdf(REAL))
        start = data.find(b"xref")
        data[start:start + 4] = b"xxxx"
        out = extract(bytes(data), "damaged.pdf")
        self.assertEqual(len(out.pages), 2)


class EveryFormatHasAStablePageAnchor(unittest.TestCase):
    def test_a_worksheet_is_a_page(self):
        from configio import xlsx
        data = xlsx.write_workbook([
            xlsx.Sheet("Balance Sheet", [["Item", "FY25"],
                                         ["Tangible net worth", "1842"]]),
            xlsx.Sheet("P&L", [["Net sales", "4820"], ["PBITDA", "612"]])])
        out = extract(data, "fin.xlsx")
        self.assertEqual(out.pagination, "one page per worksheet")
        self.assertEqual([p["page_no"] for p in out.pages], [1, 2])
        self.assertIn("Balance Sheet", out.pages[0]["text"])
        self.assertIn("1842", out.pages[0]["text"])

    def test_a_form_feed_is_a_page_break(self):
        """What pdftotext writes between pages."""
        out = extract("Page one, long enough to count.\fPage two, also long "
                      "enough to count.".encode(), "export.txt")
        self.assertEqual(out.pagination, "form feeds as page breaks")
        self.assertEqual(len(out.pages), 2)

    def test_word_has_no_pages_so_pagination_is_declared_synthetic(self):
        out = extract(make_docx(
            "<w:p><w:r><w:t>Directors report.</w:t></w:r></w:p>"), "r.docx")
        self.assertIn("synthetic", out.pagination)

    def test_an_explicit_word_page_break_starts_a_page(self):
        out = extract(make_docx(
            '<w:p><w:r><w:t>First.</w:t></w:r></w:p>'
            '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
            '<w:p><w:r><w:t>Second.</w:t></w:r></w:p>'), "r.docx")
        self.assertEqual(len(out.pages), 2)
        self.assertEqual(out.pages[0]["text"], "First.")

    def test_a_word_table_cell_appears_once(self):
        """root.iter() visits the table AND every paragraph inside it, which
        emitted every cell twice."""
        out = extract(make_docx(
            "<w:tbl><w:tr>"
            "<w:tc><w:p><w:r><w:t>Revenue</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>4820</w:t></w:r></w:p></w:tc>"
            "</w:tr></w:tbl>"), "r.docx")
        text = out.pages[0]["text"]
        self.assertEqual(text.count("Revenue"), 1, text)
        self.assertEqual(text, "Revenue | 4820")

    def test_synthetic_pagination_is_deterministic(self):
        """A stored citation resolves only while the file paginates the same
        way, so the same bytes must always give the same pages."""
        blocks = "\n\n".join("Paragraph %d. %s" % (i, "x" * 200)
                             for i in range(40)).encode()
        first = extract(blocks, "a.txt")
        second = extract(blocks, "a.txt")
        self.assertEqual(first.pages, second.pages)
        self.assertGreater(len(first.pages), 1)

    def test_a_block_is_never_split_across_pages(self):
        blocks = "\n\n".join(["y" * 900] * 8).encode()
        out = extract(blocks, "a.txt")
        for page in out.pages:
            for part in page["text"].split("\n\n"):
                self.assertIn(part, "y" * 900)

    def test_json_keeps_the_page_numbers_it_was_given(self):
        data = json.dumps({"pages": [{"page_no": 34, "text": "Mr R "
                                      "Venkataraman, 18 years"}]}).encode()
        out = extract(data, "pages.json")
        self.assertEqual(out.pages[0]["page_no"], 34)
        self.assertIn("as supplied", out.pagination)

    def test_a_slide_is_a_page(self):
        buf = io.BytesIO()
        ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("ppt/presentation.xml", "<p/>")
            for n in (1, 2):
                zf.writestr("ppt/slides/slide%d.xml" % n,
                            '<root xmlns:a="%s"><a:t>Slide %d body</a:t>'
                            '</root>' % (ns, n))
        out = extract(buf.getvalue(), "deck.pptx")
        self.assertEqual(out.pagination, "one page per slide")
        self.assertEqual(len(out.pages), 2)


class FormatComesFromContentNotTheName(unittest.TestCase):
    def test_a_pdf_named_txt_is_still_a_pdf(self):
        self.assertEqual(sniff(make_pdf(REAL), "report.txt"), "pdf")

    def test_a_docx_named_pdf_is_still_a_docx(self):
        self.assertEqual(sniff(make_docx("<w:p/>"), "report.pdf"), "docx")

    def test_a_zip_that_is_not_an_office_file_is_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("a.txt", "hello")
        with self.assertRaises(ExtractionError) as caught:
            extract(buf.getvalue(), "docs.zip")
        self.assertEqual(caught.exception.code, "unsupported_zip")

    def test_a_truncated_zip_says_so(self):
        with self.assertRaises(ExtractionError) as caught:
            extract(b"PK\x03\x04" + b"0" * 64, "x.docx")
        self.assertEqual(caught.exception.code, "bad_zip")

    def test_the_old_binary_office_formats_name_the_fix(self):
        with self.assertRaises(ExtractionError) as caught:
            extract(b"\xd0\xcf\x11\xe0" + b"0" * 64, "old.doc")
        self.assertEqual(caught.exception.code, "legacy_office")
        self.assertIn(".docx", caught.exception.message)


class AnUploadIsUntrustedInput(unittest.TestCase):
    def test_a_doctype_in_an_office_file_is_refused(self):
        """Entity expansion in a file a stranger uploaded is a real
        denial-of-service vector, and a document never needs a DOCTYPE."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml",
                        '<?xml version="1.0"?>'
                        '<!DOCTYPE x [<!ENTITY a "AAAA">]>'
                        '<w:document xmlns:w="%s"><w:body><w:p><w:r>'
                        '<w:t>&a;</w:t></w:r></w:p></w:body>'
                        '</w:document>' % W)
        with self.assertRaises(ExtractionError) as caught:
            extract(buf.getvalue(), "bomb.docx")
        self.assertEqual(caught.exception.code, "doctype_refused")

    def test_an_empty_file_says_so(self):
        with self.assertRaises(ExtractionError) as caught:
            extract(b"", "x.pdf")
        self.assertEqual(caught.exception.code, "empty")

    def test_an_oversized_file_is_refused_by_size(self):
        from documents.extract import MAX_BYTES
        with self.assertRaises(ExtractionError) as caught:
            extract(b"a" * (MAX_BYTES + 1), "big.txt")
        self.assertEqual(caught.exception.code, "too_large")

    def test_malformed_office_xml_says_so_rather_than_raising_raw(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", "<w:document><unclosed>")
        with self.assertRaises(ExtractionError) as caught:
            extract(buf.getvalue(), "bad.docx")
        self.assertEqual(caught.exception.code, "bad_xml")


class TheEndpointIsWired(unittest.TestCase):
    def test_the_route_exists_and_refuses_a_scan_with_422(self):
        import re
        with open("%s/api/server.py" % ROOT, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn('/api/cases/{case_id}/documents/file', source)
        self.assertIn("documents.ExtractionError", source)
        self.assertIn("ServiceError(422", source)

    def test_the_formats_endpoint_states_what_is_not_available(self):
        with open("%s/api/server.py" % ROOT, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn('/api/documents/formats', source)
        self.assertIn("There is no OCR", source)


if __name__ == "__main__":
    unittest.main()
