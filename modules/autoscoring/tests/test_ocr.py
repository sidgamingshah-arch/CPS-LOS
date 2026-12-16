"""The OCR seam, and the refusal it does not remove.

The default is unchanged and that is the point of these tests: a PDF page with
no text layer is refused by name unless somebody configures a provider. Empty
pages would pass every check this system has -- the document would look
ingested and every factor resting on it would come back insufficient_evidence
with nothing to say the cause was an image.

The test that matters most is `test_an_ocr_page_is_marked_in_the_row`. Quote
verification re-finds a claimed quote in the stored page text, so against an
OCR'd page it verifies against a machine's reading of an image: a quote can
verify perfectly against text the OCR invented. Provenance therefore has to
reach the row the ledger reads, not stop at an upload message nobody keeps.
"""
import os
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))

import documents
from api import db, intake_service as intake, ledger_bridge
from documents.ocr import MIN_CHARS, ScriptedOcrProvider, apply

NOW = "2026-09-10T10:00:00Z"


class TheSeam(unittest.TestCase):
    def test_no_provider_reads_nothing(self):
        pages, read, failed, note = apply(None, b"x", [3, 4])
        self.assertEqual((pages, read, failed, note), ([], [], [3, 4], ""))

    def test_a_provider_reads_the_pages_it_knows(self):
        provider = ScriptedOcrProvider({3: "The Board comprises five members."})
        pages, read, failed, note = apply(provider, b"x", [3, 4])
        self.assertEqual(read, [3])
        self.assertEqual(failed, [4])
        self.assertEqual(pages[0]["page_no"], 3)
        self.assertEqual(pages[0]["source"], "ocr")
        self.assertEqual(pages[0]["ocr_provider"], "scripted")

    def test_a_page_it_cannot_read_stays_unread(self):
        """A provider must omit a page it could not read rather than return an
        empty string for it: an empty string is indistinguishable from a blank
        page, and a page nobody could read has to stay visibly unread."""
        pages, read, failed, _ = apply(ScriptedOcrProvider({}), b"x", [1, 2])
        self.assertEqual((pages, read, failed), ([], [], [1, 2]))

    def test_stray_marks_on_a_blank_scan_are_not_a_page(self):
        """Accepting them would put an empty page into the ledger as though it
        had been read."""
        provider = ScriptedOcrProvider({1: "." * (MIN_CHARS - 1)})
        pages, read, failed, _ = apply(provider, b"x", [1])
        self.assertEqual((pages, read, failed), ([], [], [1]))

    def test_a_provider_failure_degrades_to_the_refusal(self):
        """An OCR outage must not break an upload -- it must leave the same
        outcome as having no provider."""
        class Broken:
            name = "broken"
            def pages(self, data, page_numbers):
                raise RuntimeError("the service is down")

        pages, read, failed, note = apply(Broken(), b"x", [2])
        self.assertEqual((pages, read, failed), ([], [], [2]))
        self.assertIn("failed", note)
        self.assertIn("still unread", note)

    def test_the_note_says_what_read_it_and_what_that_means(self):
        provider = ScriptedOcrProvider({2: "A sentence long enough to keep."})
        _, _, _, note = apply(provider, b"x", [2])
        self.assertIn("scripted", note)
        self.assertIn("machine's reading of an image", note)


class TheDefaultIsStillRefusal(unittest.TestCase):
    """No provider, no change in behaviour. Asserted against the real reader
    rather than the seam, because the seam is not what an analyst meets."""

    def scan(self):
        """A one-page PDF whose page has no text at all."""
        return (b"%PDF-1.4\n"
                b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>"
                b"endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")

    def test_a_scan_is_refused_by_name(self):
        with self.assertRaises(documents.ExtractionError) as ctx:
            documents.extract(self.scan(), "scan.pdf")
        self.assertTrue(ctx.exception.message)

    def test_passing_a_provider_that_reads_nothing_changes_nothing(self):
        with self.assertRaises(documents.ExtractionError):
            documents.extract(self.scan(), "scan.pdf",
                              ocr=ScriptedOcrProvider({}))


class AMixedDocumentGoesThroughTheRealPath(unittest.TestCase):
    """The integration the other tests here do not cover.

    They check the seam (documents/ocr.py) and the storage (doc_page) in
    isolation. This drives `documents.extract` on a PDF whose first page has a
    text layer and whose second is an image -- which is what a real scanned
    appendix looks like -- and asserts the two pages come back with DIFFERENT
    provenance from one call.

    That is the case where a bug would matter most and show least: if the OCR
    branch overwrote the text-layer pages, or marked all of them 'ocr', every
    quote in the document would carry a warning it did not earn, and a warning
    on everything is a warning on nothing.
    """

    def mixed(self):
        """Page 1 carries text; page 2 has no content stream at all."""
        return (b"%PDF-1.4\n"
                b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                b"2 0 obj<</Type/Pages/Kids[3 0 R 4 0 R]/Count 2>>endobj\n"
                b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
                b"/Contents 5 0 R/Resources<</Font<</F1 6 0 R>>>>>>endobj\n"
                b"4 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>"
                b"endobj\n"
                b"5 0 obj<</Length 84>>stream\n"
                b"BT /F1 12 Tf 72 700 Td (DIRECTORS REPORT page one has a "
                b"real text layer here.) Tj ET\n"
                b"endstream endobj\n"
                b"6 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
                b"endobj\n"
                b"trailer<</Root 1 0 R>>\n%%EOF\n")

    def test_without_a_provider_the_image_page_is_skipped_and_reported(self):
        out = documents.extract(self.mixed(), "mixed.pdf")
        self.assertEqual([p["page_no"] for p in out.pages], [1])
        self.assertEqual(out.empty_pages, [2])
        self.assertEqual(out.ocr_pages, [])
        self.assertIn("no text layer", " ".join(out.notes))

    def test_with_a_provider_both_pages_arrive_with_their_own_provenance(self):
        provider = ScriptedOcrProvider({
            2: "APPENDIX C. The Board comprises five directors, of whom two "
               "are independent."})
        out = documents.extract(self.mixed(), "mixed.pdf", ocr=provider)

        self.assertEqual([p["page_no"] for p in out.pages], [1, 2])
        self.assertEqual(out.empty_pages, [])
        self.assertEqual(out.ocr_pages, [2])

        by_page = {p["page_no"]: p for p in out.pages}
        self.assertEqual(by_page[1]["source"], "text_layer")
        self.assertIsNone(by_page[1].get("ocr_provider"))
        self.assertEqual(by_page[2]["source"], "ocr")
        self.assertEqual(by_page[2]["ocr_provider"], "scripted")
        # The text layer is not overwritten by the OCR pass.
        self.assertIn("DIRECTORS REPORT", by_page[1]["text"])
        self.assertIn("APPENDIX C", by_page[2]["text"])

    def test_the_pages_come_back_in_document_order(self):
        """OCR'd pages are recovered separately and merged, so the order has
        to be restored -- a citation names a page and the list is read as
        sequential."""
        provider = ScriptedOcrProvider({2: "APPENDIX C, long enough to keep."})
        out = documents.extract(self.mixed(), "mixed.pdf", ocr=provider)
        numbers = [p["page_no"] for p in out.pages]
        self.assertEqual(numbers, sorted(numbers))

    def test_the_note_says_which_pages_were_read_that_way(self):
        provider = ScriptedOcrProvider({2: "APPENDIX C, long enough to keep."})
        out = documents.extract(self.mixed(), "mixed.pdf", ocr=provider)
        notes = " ".join(out.notes)
        self.assertIn("read by OCR", notes)
        self.assertIn("scripted", notes)
        self.assertNotIn("no text layer and were skipped", notes)


class EveryPageSaysHowItWasObtained(unittest.TestCase):
    """Uniform across every reader, not only the OCR branch.

    Found by the mixed-document test above: `source` was set on OCR'd pages
    and nowhere else, so a text-layer page had no key at all and each consumer
    had to decide for itself what absent meant. `intake_service` normalised it
    to 'text_layer' on the way into the database, so the stored row was right
    and the object handed to everything else was inconsistent -- which is
    exactly how an OCR'd page reached through one code path comes to look like
    a read one through another.
    """

    SAMPLES = {
        "txt": b"Page one of a plain text file, long enough to keep.",
        "csv": b"account,fy2026,fy2025\nrevenue,4820,4310\npbitda,540,457\n",
        "html": b"<html><body><h1>Directors report</h1><p>The Board "
                b"comprises five directors.</p></body></html>",
        "json": b'[{"page_no": 1, "text": "A page supplied as JSON."}]',
    }

    def test_every_reader_tags_its_pages(self):
        for name, data in sorted(self.SAMPLES.items()):
            out = documents.extract(data, "sample." + name)
            self.assertTrue(out.pages, name)
            for page in out.pages:
                self.assertEqual(page.get("source"), "text_layer",
                                 "%s page %s has no source"
                                 % (name, page.get("page_no")))

    def test_the_pdf_reader_tags_its_pages(self):
        pdf = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
               b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
               b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
               b"/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
               b"4 0 obj<</Length 70>>stream\n"
               b"BT /F1 12 Tf 72 700 Td (A page with a real text layer on "
               b"it.) Tj ET\nendstream endobj\n"
               b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
               b"endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
        out = documents.extract(pdf, "one.pdf")
        self.assertTrue(out.pages)
        for page in out.pages:
            self.assertEqual(page["source"], "text_layer")

    def test_no_page_construction_site_omits_it(self):
        """Read from the source, because the bug was one site out of six."""
        import re

        for name in ("extract.py", "pdf.py", "ocr.py"):
            with open(os.path.join(ROOT, "documents", name),
                      encoding="utf-8") as handle:
                source = handle.read()
            # Each dict literal that sets page_no must also set source; the
            # two can sit on different lines, so whitespace is collapsed.
            flat = re.sub(r"\s+", " ", source)
            for match in re.finditer(r'\{ ?"page_no":[^}]*\}', flat):
                self.assertIn('"source"', match.group(0),
                              "%s builds a page without a source: %s"
                              % (name, match.group(0)[:90]))


class TheProvenanceReachesTheLedger(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.initialise(self.conn)
        self.case_id = intake.create_case(self.conn, {
            "borrower_name": "Widget Works Private Limited",
            "model_code": "SME_MANUFACTURING_V1",
            "assessment_date": "2026-09-10"}, "analyst.a", NOW)["case"]["id"]

    def add(self, pages):
        return intake.add_document(self.conn, self.case_id, {
            "doc_type": "annual_report", "filename": "ar.pdf",
            "pages": pages}, "analyst.a", NOW)

    def test_a_text_layer_page_records_text_layer(self):
        self.add([{"page_no": 1, "text": "Read out of the file itself."}])
        row = db.one(self.conn, "SELECT * FROM doc_page", ())
        self.assertEqual(row["source"], "text_layer")
        self.assertIsNone(row["ocr_provider"])

    def test_an_ocr_page_is_marked_in_the_row(self):
        """The one that matters. An auditor asking "was this quote read off
        the page or guessed off an image?" answers it from the row, not from
        somebody's memory of how the case was configured."""
        self.add([{"page_no": 1, "text": "Read off an image.",
                   "source": "ocr", "ocr_provider": "scripted"}])
        row = db.one(self.conn, "SELECT * FROM doc_page", ())
        self.assertEqual(row["source"], "ocr")
        self.assertEqual(row["ocr_provider"], "scripted")

    def test_a_mixed_document_keeps_both(self):
        self.add([{"page_no": 1, "text": "From the text layer."},
                  {"page_no": 2, "text": "From an image, page two.",
                   "source": "ocr", "ocr_provider": "scripted"}])
        rows = {r["page_no"]: r["source"] for r in
                db.rows(self.conn, "SELECT * FROM doc_page ORDER BY page_no")}
        self.assertEqual(rows, {1: "text_layer", 2: "ocr"})

    def test_an_ocr_page_is_still_citable_and_still_verified(self):
        """OCR does not weaken the quote control, it changes what the control
        is checking against -- so the page still has a source_ref and a quote
        still has to be found in it."""
        self.add([{"page_no": 1, "text": "The Board comprises five directors.",
                   "source": "ocr", "ocr_provider": "scripted"}])
        ledger = ledger_bridge.case_ledger(self.conn, self.case_id)
        ref = next(iter(ledger.source_ref_ids()))
        self.assertIn("five directors", ledger.page_text(ref))


class TheSchemaSaysSo(unittest.TestCase):
    def test_the_column_is_not_nullable_and_defaults_to_text_layer(self):
        """A page that predates OCR WAS read out of a file. NULL would say
        "unknown" about provenance that is in fact certain, and an audit
        column reading unknown where it is known is worse than no column."""
        conn = db.connect(":memory:")
        db.initialise(conn)
        columns = {row["name"]: row for row in
                   conn.execute("PRAGMA table_info(doc_page)")}
        self.assertEqual(columns["source"]["notnull"], 1)
        self.assertIn("text_layer", str(columns["source"]["dflt_value"]))

    def test_migration_14_backfills_rather_than_leaving_null(self):
        from api import migrate

        versions = [step[0] for step in migrate.MIGRATIONS]
        self.assertIn(14, versions)
        self.assertEqual(versions, sorted(versions))
        self.assertEqual(max(versions), db.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()


class TheClientCannotLaunderOcrText(unittest.TestCase):
    """`pages` is a request body. A client that could set
    source='text_layer' on a page the server OCR'd would be able to launder a
    machine's reading of an image into text read off the document -- which is
    exactly the provenance this column exists to keep."""

    def setUp(self):
        self.conn = db.connect(":memory:")
        db.initialise(self.conn)
        self.case_id = intake.create_case(self.conn, {
            "borrower_name": "Widget Works Private Limited",
            "model_code": "SME_MANUFACTURING_V1",
            "assessment_date": "2026-09-10"}, "analyst.a", NOW)["case"]["id"]

    def source_of(self, page):
        intake.add_document(self.conn, self.case_id, {
            "doc_type": "annual_report", "filename": "ar.pdf",
            "pages": [page]}, "analyst.a", NOW)
        return db.one(self.conn, "SELECT * FROM doc_page ORDER BY id DESC", ())

    def test_only_ocr_and_text_layer_mean_anything(self):
        for claimed in ("hand_typed", "TEXT_LAYER", "", None, 7, {"a": 1}):
            row = self.source_of({"page_no": 1, "text": "A page of text here.",
                                  "source": claimed})
            self.assertEqual(row["source"], "text_layer", repr(claimed))

    def test_the_provider_name_is_bounded(self):
        row = self.source_of({"page_no": 1, "text": "A page of text here.",
                              "source": "ocr", "ocr_provider": "x" * 500})
        self.assertLessEqual(len(row["ocr_provider"]), 60)

    def test_a_text_layer_page_never_carries_a_provider(self):
        row = self.source_of({"page_no": 1, "text": "A page of text here.",
                              "source": "text_layer",
                              "ocr_provider": "pretend-engine"})
        self.assertEqual(row["source"], "text_layer")
        self.assertIsNone(row["ocr_provider"])


class TheFlagReachesTheAnalyst(unittest.TestCase):
    """A row nobody reads is not a control.

    The database column is the record; this is the part a person meets. The
    card beside the quote and the page viewer they open to confirm it are the
    two places an analyst decides whether to rely on a citation, so both have
    to say when the page came off an image.
    """

    def setUp(self):
        self.conn = db.connect(":memory:")
        db.initialise(self.conn)
        self.case_id = intake.create_case(self.conn, {
            "borrower_name": "Widget Works Private Limited",
            "model_code": "SME_MANUFACTURING_V1",
            "assessment_date": "2026-09-10"}, "analyst.a", NOW)["case"]["id"]

    def evidence_rows(self, page):
        from api import repo
        from ledger import EvidenceKind, SourceTier

        out = intake.add_document(self.conn, self.case_id, {
            "doc_type": "annual_report", "filename": "ar.pdf",
            "pages": [page]}, "analyst.a", NOW)
        ref = out["source_refs"][0]["source_ref_id"]
        db.insert(self.conn, "evidence_item", {
            "id": "EV-1", "case_id": self.case_id,
            "entity_id": out["document"]["entity_id"],
            "kind": EvidenceKind.FACT.value, "claim_text": "a claim",
            "verbatim_quote": "five directors", "source_ref_id": ref,
            "source_tier": int(SourceTier.AUDITED),
            "doc_type": "annual_report", "observed_date": "2026-03-31",
            "admissible": 1, "admissibility_reason": "", "created_at": NOW})
        return repo.evidence(self.conn, self.case_id)

    def test_the_payload_carries_the_provenance(self):
        rows = self.evidence_rows({
            "page_no": 1, "text": "The Board comprises five directors.",
            "source": "ocr", "ocr_provider": "scripted"})
        self.assertEqual(rows[0]["page_source"], "ocr")
        self.assertEqual(rows[0]["ocr_provider"], "scripted")

    def test_the_ordinary_case_says_text_layer_rather_than_nothing(self):
        """Carried even when it is ordinary, so the front end never has to
        read "absent" as "text layer" -- a missing field would make an OCR'd
        page from an older row look like a read one."""
        rows = self.evidence_rows({
            "page_no": 1, "text": "The Board comprises five directors."})
        self.assertEqual(rows[0]["page_source"], "text_layer")
        self.assertIsNone(rows[0]["ocr_provider"])

    def test_both_places_a_person_decides_carry_the_flag(self):
        import os

        from tests.test_frontend import FRONTEND

        import re

        for name in ("parts/FactorCard.tsx", "App.tsx"):
            with open(os.path.join(FRONTEND, name), encoding="utf-8") as fh:
                source = fh.read()
            self.assertIn('page_source === "ocr"', source, name)
            # Whitespace collapsed: the sentence wraps across JSX lines, and a
            # guard that pins where a line breaks fails on a reflow while the
            # screen still says the same thing.
            flat = re.sub(r"\s+", " ", source)
            self.assertIn("machine's reading of an image", flat, name)

    def test_the_flag_is_only_shown_for_ocr(self):
        """A badge on every ordinary citation saying "read from the file"
        would be noise, and noise is what stops a warning working."""
        import os

        from tests.test_frontend import FRONTEND

        with open(os.path.join(FRONTEND, "parts/FactorCard.tsx"),
                  encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn('if (evidence.page_source !== "ocr") return null;',
                      source)
