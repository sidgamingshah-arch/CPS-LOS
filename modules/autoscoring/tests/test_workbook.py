"""The parameter workbook: the xlsx layer, the mapping, and the revision flow.

The mapping tests are the ones that matter. A workbook is a round trip through
a spreadsheet and a person, and the two ways it can go wrong are both silent:
an edit that vanishes, and a structural change that is accepted. Almost every
test here is one of those two.
"""
import copy
import json
import os
import sys
import threading
import unittest

from tests.helpers import ROOT, ApiClient, raw_config, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import config_service, db, repo, server, service           # noqa: E402
from api.service import ServiceError                                # noqa: E402
from assessment import ScriptedClient                               # noqa: E402
from config.loader import config_hash, freeze                       # noqa: E402
from configio import workbook, xlsx                                 # noqa: E402
from financials.accounts import ACCOUNTS                            # noqa: E402
from seed_db import seed                                            # noqa: E402

NOW = "2026-09-09T10:00:00Z"
WORKBOOK_TYPE = ("application/vnd.openxmlformats-officedocument."
                 "spreadsheetml.sheet")


def edit(blob, overrides):
    """Rewrite a workbook with {(sheet, row, column): value} overrides.

    Row numbers are the ones a person sees in Excel: row 1 is the header.
    """
    book = xlsx.read_workbook(blob)
    for (sheet, row, column), value in overrides.items():
        rows = book[sheet]
        index = [str(h).strip().casefold()
                 for h in rows[0]].index(column.casefold())
        rows[row - 1][index] = value
    return xlsx.write_workbook([xlsx.Sheet(name, rows)
                                for name, rows in book.items()])


def drop_row(blob, sheet, row):
    book = xlsx.read_workbook(blob)
    del book[sheet][row - 1]
    return xlsx.write_workbook([xlsx.Sheet(name, rows)
                                for name, rows in book.items()])


def row_of(blob, sheet, code, option=None):
    """The spreadsheet row number for a parameter (and option), 1-based."""
    rows = xlsx.read_workbook(blob)[sheet]
    header = [str(h).strip().casefold() for h in rows[0]]
    pcol = header.index("parameter code")
    ocol = header.index("option code") if option else None
    for number, row in enumerate(rows[1:], start=2):
        if row[pcol] == code and (option is None or row[ocol] == option):
            return number
    raise AssertionError("no row for %s %s on %s" % (code, option, sheet))


# ── the xlsx layer ───────────────────────────────────────────────────────────
class XlsxRoundTrip(unittest.TestCase):
    def test_values_survive_a_round_trip_as_text(self):
        data = xlsx.write_workbook([xlsx.Sheet("S", [
            ["h1", "h2", "h3"],
            ["a, b \"quoted\" & <tagged>", 42, True],
            ["  leading and trailing  ", 1.5, False],
        ])])
        rows = xlsx.read_workbook(data)["S"]
        self.assertEqual(rows[1], ['a, b "quoted" & <tagged>', "42", "TRUE"])
        self.assertEqual(rows[2], ["  leading and trailing  ", "1.5", "FALSE"])

    def test_a_newline_inside_a_cell_survives(self):
        """Rating guidance is written in sentences and people press Enter."""
        data = xlsx.write_workbook([xlsx.Sheet("S", [["h"], ["one\ntwo"]])])
        self.assertEqual(xlsx.read_workbook(data)["S"][1][0], "one\ntwo")

    def test_control_characters_are_stripped_rather_than_breaking_the_file(self):
        """Text pasted out of a PDF carries them, and XML 1.0 forbids them."""
        data = xlsx.write_workbook([xlsx.Sheet("S", [["h"], ["a\x07b"]])])
        self.assertEqual(xlsx.read_workbook(data)["S"][1][0], "ab")

    def test_sheets_keep_their_order_and_names(self):
        data = xlsx.write_workbook([xlsx.Sheet(n, [["h"]])
                                    for n in ("Parameters", "Options", "About")])
        self.assertEqual(list(xlsx.read_workbook(data)),
                         ["Parameters", "Options", "About"])

    def test_a_bad_sheet_name_is_refused_at_write_time(self):
        for name in ("", "x" * 32, "a/b", "a:b"):
            with self.assertRaises(xlsx.XlsxError):
                xlsx.Sheet(name, [["h"]])

    def test_two_sheets_with_one_name_are_refused(self):
        with self.assertRaises(xlsx.XlsxError):
            xlsx.write_workbook([xlsx.Sheet("S", [["h"]]),
                                 xlsx.Sheet("s", [["h"]])])

    def test_column_letters_round_trip(self):
        for index in (0, 1, 25, 26, 27, 51, 52, 701, 702):
            self.assertEqual(
                xlsx.column_index(xlsx.column_letter(index)), index)


class XlsxReadingForeignFiles(unittest.TestCase):
    """Other writers use shared strings, sparse cells and out-of-order rows."""

    def _foreign(self, sheet_xml, shared=None):
        import io
        import zipfile
        main = xlsx.MAIN_NS
        rel = xlsx.REL_NS
        pkg = xlsx.PKG_REL_NS
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("xl/workbook.xml",
                        '<workbook xmlns="%s" xmlns:r="%s"><sheets>'
                        '<sheet name="Parameters" sheetId="1" r:id="rId1"/>'
                        '</sheets></workbook>' % (main, rel))
            zf.writestr("xl/_rels/workbook.xml.rels",
                        '<Relationships xmlns="%s"><Relationship Id="rId1" '
                        'Type="x" Target="/xl/worksheets/sheet1.xml"/>'
                        '</Relationships>' % pkg)
            if shared is not None:
                zf.writestr("xl/sharedStrings.xml", shared)
            zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        return buf.getvalue()

    def test_shared_strings_and_runs_are_read(self):
        main = xlsx.MAIN_NS
        shared = ('<sst xmlns="%s"><si><t>Parameter code</t></si>'
                  '<si><r><t>split </t></r><r><t>run</t></r></si></sst>' % main)
        sheet = ('<worksheet xmlns="%s"><sheetData>'
                 '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'
                 '<row r="2"><c r="A2" t="s"><v>1</v></c></row>'
                 '</sheetData></worksheet>' % main)
        rows = xlsx.read_workbook(self._foreign(sheet, shared))["Parameters"]
        self.assertEqual(rows, [["Parameter code"], ["split run"]])

    def test_sparse_and_out_of_order_rows_land_in_the_right_places(self):
        main = xlsx.MAIN_NS
        sheet = ('<worksheet xmlns="%s"><sheetData>'
                 '<row r="3"><c r="C3" t="inlineStr"><is><t>c3</t></is></c></row>'
                 '<row r="1"><c r="A1" t="inlineStr"><is><t>a1</t></is></c></row>'
                 '</sheetData></worksheet>' % main)
        rows = xlsx.read_workbook(self._foreign(sheet))["Parameters"]
        self.assertEqual(rows, [["a1", "", ""], ["", "", ""], ["", "", "c3"]])

    def test_a_shared_string_index_out_of_range_says_which_cell(self):
        main = xlsx.MAIN_NS
        sheet = ('<worksheet xmlns="%s"><sheetData><row r="1">'
                 '<c r="A1" t="s"><v>9</v></c></row></sheetData></worksheet>'
                 % main)
        with self.assertRaises(xlsx.XlsxError) as caught:
            xlsx.read_workbook(self._foreign(sheet, '<sst xmlns="%s"/>' % main))
        self.assertIn("A1", str(caught.exception))

    def test_a_non_zip_upload_says_what_to_do_about_it(self):
        with self.assertRaises(xlsx.XlsxError) as caught:
            xlsx.read_workbook(b"code,guidance\nA,b\n")
        message = str(caught.exception)
        self.assertIn("not an .xlsx", message)
        self.assertIn("Excel Workbook", message)

    def test_an_empty_upload_is_refused(self):
        with self.assertRaises(xlsx.XlsxError):
            xlsx.read_workbook(b"")

    def test_a_zip_bomb_is_refused_before_the_xml_parser_sees_it(self):
        """A small upload can claim to expand to gigabytes."""
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("xl/workbook.xml", b"\0" * (xlsx.MAX_ENTRY_BYTES + 1))
        with self.assertRaises(xlsx.XlsxError) as caught:
            xlsx.read_workbook(buf.getvalue())
        self.assertIn("limit", str(caught.exception))


class XlsxTables(unittest.TestCase):
    def setUp(self):
        self.rows = xlsx.read_workbook(xlsx.write_workbook([xlsx.Sheet("S", [
            ["Parameter code", " Rating  Guidance ", "My own notes"],
            ["A", "keep", "ignore me"],
            ["B", "", ""],
        ])]))["S"]

    def test_headers_match_case_and_whitespace_insensitively(self):
        rows = xlsx.table(self.rows, ["parameter code", "rating guidance"])
        self.assertEqual(rows[0].get("Parameter code"), "A")
        self.assertEqual(rows[0].get("Rating guidance"), "keep")

    def test_an_extra_column_is_kept_rather_than_failing_the_upload(self):
        rows = xlsx.table(self.rows, ["Parameter code"])
        self.assertEqual(rows[0].get("My own notes"), "ignore me")

    def test_a_missing_column_names_it_and_what_was_found(self):
        with self.assertRaises(xlsx.XlsxError) as caught:
            xlsx.table(self.rows, ["Parameter code", "Score"])
        self.assertIn("Score", str(caught.exception))
        self.assertIn("Parameter code", str(caught.exception))

    def test_rows_carry_the_spreadsheet_row_number(self):
        rows = xlsx.table(self.rows, ["Parameter code"])
        self.assertEqual([r.number for r in rows], [2, 3])
        self.assertEqual(rows[0].where("Parameters"), "Parameters row 2")


# ── the mapping ──────────────────────────────────────────────────────────────
class WorkbookRoundTrip(unittest.TestCase):
    def setUp(self):
        self.raw = raw_config()
        self.data = workbook.export(self.raw, revision=1,
                                    config_hash=config_hash(self.raw),
                                    exported_at=NOW)

    def test_export_then_import_changes_nothing_at_all(self):
        """The property everything else rests on. If a round trip drifted, every
        upload would carry phantom changes and the diff would be unreadable."""
        merged = workbook.merge(self.raw, self.data, expect_revision=1)
        self.assertEqual(merged.problems, [])
        self.assertEqual(merged.changes, [])
        self.assertEqual(merged.config, self.raw)

    def test_the_config_hash_is_unchanged_by_a_round_trip(self):
        """The hash is what a case freezes, so an idle re-upload must not move
        it."""
        merged = workbook.merge(self.raw, self.data, expect_revision=1)
        self.assertEqual(config_hash(merged.config), config_hash(self.raw))

    def test_an_optional_field_the_model_never_set_stays_absent(self):
        """It exports as a blank cell; coming back as [] or 0 would rewrite the
        config on every download-and-upload."""
        merged = workbook.merge(self.raw, self.data, expect_revision=1)
        for _, param in workbook._parameters(merged.config):
            if param["parameter_code"] == "COMPETITIVE_POSITION":
                self.assertNotIn("escalate_if_option_in", param["review"])

    def test_every_sheet_is_present_with_a_row_per_parameter(self):
        book = xlsx.read_workbook(self.data)
        self.assertEqual(sorted(book),
                         ["About", "Evidence", "Options", "Parameters",
                          "Review", "Sub-parameters"])
        params = [p for _, p in workbook._parameters(self.raw)]
        self.assertEqual(len(book["Parameters"]), len(params) + 1)
        options = sum(len(p["answer_options"]) for p in params)
        self.assertEqual(len(book["Options"]), options + 1)

    def test_the_about_sheet_carries_the_revision_it_was_exported_from(self):
        about = workbook.read_about(xlsx.read_workbook(self.data))
        self.assertEqual(about["config revision"], "1")
        self.assertEqual(about["model code"], "CORP_V1")
        self.assertEqual(about["config hash"], config_hash(self.raw))


class WorkbookAcceptsLanguage(unittest.TestCase):
    def setUp(self):
        self.raw = raw_config()
        self.data = workbook.export(self.raw, revision=1, config_hash="h",
                                    exported_at=NOW)

    def merged(self, overrides):
        return workbook.merge(self.raw, edit(self.data, overrides),
                              expect_revision=1)

    def test_editing_rating_guidance_is_one_change_and_no_problems(self):
        row = row_of(self.data, "Parameters", "COMPETITIVE_POSITION")
        out = self.merged({("Parameters", row, "Rating guidance"): "New text."})
        self.assertEqual(out.problems, [])
        self.assertEqual(out.changes, [{
            "parameter_code": "COMPETITIVE_POSITION",
            "field": "rating_guidance", "before": None, "after": "New text."}])

    def test_editing_a_definition_lands_on_the_right_parameter(self):
        row = row_of(self.data, "Parameters", "GOVERNANCE")
        out = self.merged({("Parameters", row, "Definition"): "What it means."})
        self.assertEqual(out.problems, [])
        index = workbook._index(out.config)
        self.assertEqual(index["GOVERNANCE"][1]["parameter_definition"],
                         "What it means.")

    def test_editing_an_option_description_lands_on_the_right_option(self):
        row = row_of(self.data, "Options", "GOVERNANCE", "C")
        out = self.merged({("Options", row, "Description"): "Some concerns."})
        self.assertEqual(out.problems, [])
        options = workbook._index(out.config)["GOVERNANCE"][1]["answer_options"]
        self.assertEqual([o["description"] for o in options if o["code"] == "C"],
                         ["Some concerns."])

    def test_blanking_guidance_clears_it_rather_than_being_ignored(self):
        """Every cell is exported filled, so a blank one is a deletion the
        author made. Ignoring it would make removing stale guidance
        impossible."""
        row = row_of(self.data, "Parameters", "MANAGEMENT_EXPERIENCE")
        out = self.merged({("Parameters", row, "Rating guidance"): ""})
        self.assertEqual(out.problems, [])
        self.assertNotIn(
            "rating_guidance",
            workbook._index(out.config)["MANAGEMENT_EXPERIENCE"][1])

    def test_evidence_rules_are_editable_and_coerced(self):
        row = row_of(self.data, "Evidence", "GOVERNANCE")
        out = self.merged({
            ("Evidence", row, "Minimum evidence items"): "3",
            ("Evidence", row, "Web search enabled"): "yes",
            ("Evidence", row, "Allowed sources"): "annual_report, credit_appraisal",
        })
        self.assertEqual(out.problems, [])
        block = workbook._index(out.config)["GOVERNANCE"][1]["evidence"]
        self.assertEqual(block["minimum_evidence_items"], 3)
        self.assertIs(block["web_search_enabled"], True)
        self.assertEqual(block["allowed_sources"],
                         ["annual_report", "credit_appraisal"])

    def test_review_rules_are_editable(self):
        row = row_of(self.data, "Review", "GOVERNANCE")
        out = self.merged({("Review", row, "Escalate if option in"): "C, D"})
        self.assertEqual(out.problems, [])
        self.assertEqual(
            workbook._index(out.config)["GOVERNANCE"][1]["review"]
            ["escalate_if_option_in"], ["C", "D"])

    def test_a_deleted_row_leaves_that_parameter_alone_and_says_so(self):
        row = row_of(self.data, "Parameters", "ROCE")
        out = workbook.merge(self.raw, drop_row(self.data, "Parameters", row),
                             expect_revision=1)
        self.assertEqual(out.problems, [])
        self.assertEqual(out.changes, [])
        self.assertTrue(any("ROCE" in n and "Parameters sheet" in n
                            for n in out.notes), out.notes)

    def test_a_deleted_option_row_is_reported_separately(self):
        """A parameter can be present on Parameters and missing from Options,
        and one note could not say that."""
        row = row_of(self.data, "Options", "GOVERNANCE", "A")
        book = xlsx.read_workbook(self.data)
        book["Options"] = [r for r in book["Options"]
                           if not (r[0] == "GOVERNANCE")]
        data = xlsx.write_workbook([xlsx.Sheet(n, r) for n, r in book.items()])
        out = workbook.merge(self.raw, data, expect_revision=1)
        self.assertEqual(out.problems, [])
        self.assertTrue(any("GOVERNANCE" in n and "Options sheet" in n
                            for n in out.notes), out.notes)


class WorkbookRefusesStructure(unittest.TestCase):
    """The line: language is editable, arithmetic and identity are not."""

    def setUp(self):
        self.raw = raw_config()
        self.data = workbook.export(self.raw, revision=1, config_hash="h",
                                    exported_at=NOW)

    def problems(self, overrides):
        return workbook.merge(self.raw, edit(self.data, overrides),
                              expect_revision=1).problems

    def test_a_changed_weight_is_rejected_with_the_row_number(self):
        row = row_of(self.data, "Parameters", "MANAGEMENT_EXPERIENCE")
        problems = self.problems({("Parameters", row, "Weight"): 0.9})
        self.assertEqual(len(problems), 1)
        self.assertIn("row %d" % row, problems[0])
        self.assertIn("Weight is read-only", problems[0])

    def test_a_changed_option_score_is_rejected(self):
        row = row_of(self.data, "Options", "GOVERNANCE", "A")
        problems = self.problems({("Options", row, "Score"): 99})
        self.assertEqual(len(problems), 1)
        self.assertIn("Score is read-only", problems[0])

    def test_a_renamed_option_code_is_rejected_and_says_why_it_matters(self):
        row = row_of(self.data, "Options", "GOVERNANCE", "A")
        problems = self.problems({("Options", row, "Option code"): "A1"})
        self.assertEqual(len(problems), 1)
        self.assertIn("labelled set", problems[0])

    def test_a_renamed_parameter_is_rejected_on_both_sheets(self):
        for sheet, option in (("Parameters", None), ("Options", "A")):
            row = row_of(self.data, sheet, "GOVERNANCE", option)
            problems = self.problems({(sheet, row, "Parameter name"): "Gov"})
            self.assertEqual(len(problems), 1, (sheet, problems))
            self.assertIn("Parameter name is read-only", problems[0])

    def test_a_changed_silo_or_type_or_mandatory_flag_is_rejected(self):
        row = row_of(self.data, "Parameters", "GOVERNANCE")
        for column, value in (("Silo", "LEVERAGE"), ("Silo name", "Other"),
                              ("Type", "analyst"), ("Mandatory", "FALSE")):
            problems = self.problems({("Parameters", row, column): value})
            self.assertEqual(len(problems), 1, (column, problems))
            self.assertIn("read-only", problems[0])

    def test_an_unknown_parameter_code_is_rejected(self):
        row = row_of(self.data, "Parameters", "GOVERNANCE")
        problems = self.problems({("Parameters", row, "Parameter code"): "NEW"})
        self.assertTrue(any("cannot add parameters" in p for p in problems),
                        problems)

    def test_a_duplicated_parameter_row_is_rejected(self):
        book = xlsx.read_workbook(self.data)
        book["Parameters"].append(list(book["Parameters"][2]))
        data = xlsx.write_workbook([xlsx.Sheet(n, r)
                                    for n, r in book.items()])
        problems = workbook.merge(self.raw, data,
                                  expect_revision=1).problems
        self.assertTrue(any("appears twice" in p for p in problems), problems)

    def test_an_evidence_block_cannot_be_added_to_a_numeric_parameter(self):
        book = xlsx.read_workbook(self.data)
        row = list(book["Evidence"][1])
        row[0] = "TOL_TNW"
        book["Evidence"].append(row)
        data = xlsx.write_workbook([xlsx.Sheet(n, r) for n, r in book.items()])
        problems = workbook.merge(self.raw, data, expect_revision=1).problems
        self.assertTrue(any("no evidence block" in p for p in problems),
                        problems)

    def test_a_non_numeric_evidence_figure_is_rejected(self):
        row = row_of(self.data, "Evidence", "GOVERNANCE")
        problems = self.problems({
            ("Evidence", row, "Minimum evidence items"): "two"})
        self.assertTrue(any("not a number" in p for p in problems), problems)

    def test_a_fractional_count_is_rejected_rather_than_truncated(self):
        row = row_of(self.data, "Evidence", "GOVERNANCE")
        problems = self.problems({
            ("Evidence", row, "Minimum evidence items"): "2.5"})
        self.assertTrue(any("whole number" in p for p in problems), problems)

    def test_a_nonsense_yes_no_value_is_rejected(self):
        row = row_of(self.data, "Evidence", "GOVERNANCE")
        problems = self.problems({
            ("Evidence", row, "Web search enabled"): "maybe"})
        self.assertTrue(any("yes/no" in p for p in problems), problems)


class WorkbookGuardsTheText(unittest.TestCase):
    def setUp(self):
        self.raw = raw_config()
        self.data = workbook.export(self.raw, revision=1, config_hash="h",
                                    exported_at=NOW)

    def test_an_ai_parameter_cannot_be_left_with_no_definition(self):
        row = row_of(self.data, "Parameters", "GOVERNANCE")
        out = workbook.merge(self.raw,
                             edit(self.data, {("Parameters", row,
                                               "Definition"): ""}),
                             expect_revision=1)
        self.assertTrue(any("no definition" in p for p in out.problems),
                        out.problems)

    def test_an_option_cannot_be_left_with_no_description(self):
        row = row_of(self.data, "Options", "GOVERNANCE", "B")
        out = workbook.merge(self.raw,
                             edit(self.data, {("Options", row,
                                               "Description"): ""}),
                             expect_revision=1)
        self.assertTrue(any("no description" in p for p in out.problems),
                        out.problems)

    def test_an_analyst_scored_parameter_may_have_no_definition(self):
        """ACCOUNT_CONDUCT ships without one: no model reads it, so requiring
        one would be a rule invented for its own sake."""
        self.assertEqual(workbook.text_problems(self.raw), [])


class WorkbookStalenessAndModel(unittest.TestCase):
    def setUp(self):
        self.raw = raw_config()
        self.data = workbook.export(self.raw, revision=1, config_hash="h",
                                    exported_at=NOW)

    def test_a_workbook_from_an_older_revision_is_refused(self):
        out = workbook.merge(self.raw, self.data, expect_revision=2)
        self.assertTrue(any("revision 1" in p and "revision 2" in p
                            for p in out.problems), out.problems)

    def test_a_workbook_for_another_model_is_refused(self):
        other = copy.deepcopy(self.raw)
        other["model_code"] = "OTHER"
        out = workbook.merge(other, self.data, expect_revision=None)
        self.assertTrue(any("not OTHER" in p for p in out.problems),
                        out.problems)

    def test_a_workbook_with_no_parameters_sheet_raises_rather_than_lists(self):
        data = xlsx.write_workbook([xlsx.Sheet("Sheet1", [["a"]])])
        with self.assertRaises(workbook.WorkbookError):
            workbook.merge(self.raw, data)


# ── the service ──────────────────────────────────────────────────────────────
class ConfigRevisions(unittest.TestCase):
    def setUp(self):
        self.raw = raw_config()
        self.conn = db.open_db(":memory:")
        self.seeded = config_service.seed_from_file(self.conn, "CORP_V1",
                                                    self.raw, NOW)

    def tearDown(self):
        self.conn.close()

    def workbook_bytes(self):
        data, _ = config_service.export_workbook(self.conn, "CORP_V1", NOW)
        return data

    def edited(self, text="Sharper guidance."):
        row = row_of(self.workbook_bytes(), "Parameters",
                     "COMPETITIVE_POSITION")
        return edit(self.workbook_bytes(),
                    {("Parameters", row, "Rating guidance"): text})

    def draft(self, data=None, actor="head.b"):
        return config_service.create_draft_from_workbook(
            self.conn, "CORP_V1", data or self.edited(), "edited.xlsx",
            "a note", actor, NOW)["draft"]

    def test_the_seeded_revision_hashes_exactly_as_the_file_does(self):
        """Cases already seeded froze the file's hash, and the golden snapshot
        pins it. A seeded revision that re-serialised differently would move
        it."""
        self.assertEqual(self.seeded["revision"], 1)
        self.assertEqual(self.seeded["config_hash"], config_hash(self.raw))
        self.assertEqual(self.seeded["source"], "file")

    def test_seeding_twice_does_nothing(self):
        self.assertIsNone(config_service.seed_from_file(
            self.conn, "CORP_V1", self.raw, NOW))
        self.assertEqual(len(config_service.history(self.conn, "CORP_V1")), 1)

    def test_effective_config_prefers_the_published_revision_over_the_file(self):
        draft = self.draft()
        config_service.attach_shadow_run(self.conn, draft["id"], "EVR-x",
                                         "head.b", NOW)
        config_service.publish(self.conn, "CORP_V1", draft["id"], "head.b", NOW)
        effective = config_service.effective_config(self.conn, "CORP_V1",
                                                    self.raw)
        self.assertEqual(config_hash(effective), draft["config_hash"])
        self.assertNotEqual(config_hash(effective), config_hash(self.raw))

    def test_a_preview_writes_nothing(self):
        before = len(config_service.history(self.conn, "CORP_V1"))
        out = config_service.preview_workbook(self.conn, "CORP_V1",
                                              self.edited())
        self.assertEqual(out["problems"], [])
        self.assertEqual(len(out["changes"]), 1)
        self.assertEqual(len(config_service.history(self.conn, "CORP_V1")),
                         before)

    def test_an_identical_upload_is_refused_as_a_no_op(self):
        with self.assertRaises(ServiceError) as caught:
            config_service.create_draft_from_workbook(
                self.conn, "CORP_V1", self.workbook_bytes(), "same.xlsx", "",
                "head.b", NOW)
        self.assertEqual(caught.exception.code, "no_changes")

    def test_a_rejected_workbook_creates_no_draft(self):
        row = row_of(self.workbook_bytes(), "Parameters", "GOVERNANCE")
        bad = edit(self.workbook_bytes(), {("Parameters", row, "Weight"): 0.9})
        with self.assertRaises(ServiceError) as caught:
            config_service.create_draft_from_workbook(
                self.conn, "CORP_V1", bad, "bad.xlsx", "", "head.b", NOW)
        self.assertEqual(caught.exception.code, "workbook_rejected")
        self.assertEqual(len(config_service.history(self.conn, "CORP_V1")), 1)

    def test_publishing_without_a_shadow_run_is_refused(self):
        draft = self.draft()
        with self.assertRaises(ServiceError) as caught:
            config_service.publish(self.conn, "CORP_V1", draft["id"],
                                   "head.b", NOW)
        self.assertEqual(caught.exception.code, "shadow_run_required")

    def test_the_uploaded_file_is_kept_byte_for_byte(self):
        """The diff and the stored config are derived. An auditor is entitled to
        the artefact, not our reading of it."""
        data = self.edited()
        draft = self.draft(data)
        blob, name = config_service.uploaded_workbook(self.conn, draft["id"])
        self.assertEqual(blob, data)
        self.assertEqual(name, "edited.xlsx")

    def test_a_published_revision_cannot_be_edited(self):
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE model_config SET notes = 'x' WHERE id = ?",
                              (self.seeded["id"],))

    def test_a_published_revision_cannot_be_deleted(self):
        with self.assertRaises(Exception):
            self.conn.execute("DELETE FROM model_config WHERE id = ?",
                              (self.seeded["id"],))

    def test_a_draft_published_after_this_one_makes_it_stale(self):
        """Two authors, two drafts. Publishing the older one would silently
        revert the newer, because a revision is a whole config and not a
        patch."""
        first = self.draft(self.edited("First author."))
        second = self.draft(self.edited("Second author."))
        for draft in (first, second):
            config_service.attach_shadow_run(self.conn, draft["id"], "EVR-x",
                                             "head.b", NOW)
        config_service.publish(self.conn, "CORP_V1", second["id"], "head.b",
                               NOW)
        with self.assertRaises(ServiceError) as caught:
            config_service.publish(self.conn, "CORP_V1", first["id"], "head.b",
                                   NOW)
        self.assertEqual(caught.exception.code, "stale_draft")
        self.assertTrue(config_service.diff(self.conn, "CORP_V1",
                                            first["id"])["stale"])


class StructuralDelta(unittest.TestCase):
    """The belt-and-braces check, on the config that would be published."""

    def setUp(self):
        self.raw = raw_config()

    def moved(self, mutate):
        other = copy.deepcopy(self.raw)
        mutate(other)
        return config_service.structural_delta(self.raw, other)

    def test_an_unchanged_config_has_no_delta(self):
        self.assertEqual(config_service.structural_delta(self.raw,
                                                         copy.deepcopy(self.raw)),
                         [])

    def test_text_only_edits_are_not_structural(self):
        def mutate(raw):
            raw["silos"][2]["parameters"][0]["rating_guidance"] = "New."
            raw["silos"][2]["parameters"][0]["answer_options"][0][
                "description"] = "New."
            raw["silos"][2]["parameters"][0]["evidence"][
                "minimum_evidence_items"] = 9
        self.assertEqual(self.moved(mutate), [])

    def test_a_moved_weight_is_structural(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["weight"] = 0.9
        self.assertTrue(self.moved(mutate))

    def test_a_moved_band_is_structural(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["bands"][0]["max_exclusive"] = 9
        self.assertTrue(self.moved(mutate))

    def test_a_changed_option_score_is_structural(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["answer_options"][0]["score"] = 90
        self.assertTrue(self.moved(mutate))

    def test_a_removed_option_is_structural_and_says_why(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["answer_options"].pop()
        problems = self.moved(mutate)
        self.assertTrue(any("eval label" in p for p in problems), problems)

    def test_a_removed_parameter_or_silo_is_structural(self):
        self.assertTrue(self.moved(
            lambda raw: raw["silos"][0]["parameters"].pop()))
        self.assertTrue(self.moved(lambda raw: raw["silos"].pop()))

    def test_a_changed_rule_pipeline_is_structural(self):
        def mutate(raw):
            raw["rule_pipeline"] = []
        self.assertTrue(self.moved(mutate))

    def test_publish_refuses_a_draft_that_moved_structure_behind_our_back(self):
        """The workbook importer refuses this; publish re-checks the stored
        config rather than trusting that it did."""
        conn = db.open_db(":memory:")
        try:
            seeded = config_service.seed_from_file(conn, "CORP_V1", self.raw,
                                                   NOW)
            # Weights SWAPPED, not changed: they still sum to 1.0, so the
            # loader is content and only the structural check can catch it.
            tampered = copy.deepcopy(self.raw)
            params = tampered["silos"][0]["parameters"]
            params[0]["weight"], params[1]["weight"] = (
                params[1]["weight"], params[0]["weight"])
            draft = config_service._insert(
                conn, "CORP_V1", tampered, status="draft", revision=2,
                source="workbook", notes="", actor="head.b", now=NOW,
                supersedes_id=seeded["id"], shadow_run_id="EVR-x")
            with self.assertRaises(ServiceError) as caught:
                config_service.publish(conn, "CORP_V1", draft["id"], "head.b",
                                       NOW)
            self.assertEqual(caught.exception.code, "structural_change")
        finally:
            conn.close()


class OverlayText(unittest.TestCase):
    """What a shadow run applies to a case's own frozen config."""

    def setUp(self):
        self.raw = raw_config()

    def test_applying_a_config_to_itself_changes_nothing(self):
        out, notes = config_service.overlay_text(self.raw, self.raw)
        self.assertEqual(out, self.raw)
        self.assertEqual(notes, [])

    def test_only_text_crosses_over_and_the_arithmetic_stays_the_cases_own(self):
        candidate = copy.deepcopy(self.raw)
        candidate["silos"][2]["parameters"][0]["rating_guidance"] = "New."
        frozen = copy.deepcopy(self.raw)
        frozen["silos"][0]["parameters"][0]["weight"] = 0.5
        frozen["silos"][0]["parameters"][1]["weight"] = 0.3
        out, _ = config_service.overlay_text(frozen, candidate)
        self.assertEqual(out["silos"][2]["parameters"][0]["rating_guidance"],
                         "New.")
        self.assertEqual(out["silos"][0]["parameters"][0]["weight"], 0.5)

    def test_a_case_whose_options_differ_keeps_its_own_descriptions(self):
        candidate = copy.deepcopy(self.raw)
        candidate["silos"][2]["parameters"][0]["answer_options"][0][
            "description"] = "New."
        frozen = copy.deepcopy(self.raw)
        frozen["silos"][2]["parameters"][0]["answer_options"].pop()
        out, notes = config_service.overlay_text(frozen, candidate)
        self.assertEqual(
            out["silos"][2]["parameters"][0]["answer_options"][0]
            ["description"],
            self.raw["silos"][2]["parameters"][0]["answer_options"][0]
            ["description"])
        self.assertTrue(any("option codes" in n for n in notes), notes)

    def test_a_parameter_the_draft_does_not_have_is_reported(self):
        candidate = copy.deepcopy(self.raw)
        candidate["silos"][2]["parameters"].pop(0)
        _, notes = config_service.overlay_text(self.raw, candidate)
        self.assertTrue(any("not in the draft revision" in n for n in notes),
                        notes)


class TheRevisionIsLoadBearing(unittest.TestCase):
    """A published revision has to reach a new case, or the whole screen is
    decorative."""

    def test_a_newly_seeded_case_freezes_the_published_revision(self):
        path = os.path.join(ROOT, "var", "test_workbook_seed.db")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
        conn = db.open_db(path)
        try:
            raw = raw_config()
            config_service.seed_from_file(conn, "CORP_V1", raw, NOW)
            data, _ = config_service.export_workbook(conn, "CORP_V1", NOW)
            row = row_of(data, "Parameters", "COMPETITIVE_POSITION")
            edited = edit(data, {("Parameters", row, "Rating guidance"):
                                 "Only a defined addressable market counts."})
            draft = config_service.create_draft_from_workbook(
                conn, "CORP_V1", edited, "e.xlsx", "", "head.b", NOW)["draft"]
            config_service.attach_shadow_run(conn, draft["id"], "EVR-x",
                                             "head.b", NOW)
            published = config_service.publish(conn, "CORP_V1", draft["id"],
                                               "head.b", NOW)

            case_id = seed(conn)
            case = repo.get_case(conn, case_id)
            self.assertEqual(case["config_hash"], published["config_hash"])

            # And it reaches the prompt, which is the point of editing it.
            from assessment.prompts import render_parameter_prompt
            config, raw_frozen = service.frozen(conn, case_id)
            param = next(p for _, p in
                         config_service._walk(raw_frozen)
                         if p["parameter_code"] == "COMPETITIVE_POSITION")
            prompt = render_parameter_prompt(param, "Acme", "2026-04-17", [])
            self.assertIn("Only a defined addressable market counts.", prompt)
        finally:
            conn.close()


# ── over HTTP ────────────────────────────────────────────────────────────────
def scripted_client():
    import acme_case as fx
    return ScriptedClient(fx.MODEL_RESPONSES, model_id="scripted-b")


class WorkbookApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_workbook_api.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        cls.case_id = seed(conn)
        seed_users(conn)
        conn.close()
        server.set_assessment_client(scripted_client())
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.analyst = ApiClient(cls.port, "analyst.a")
        cls.approver = ApiClient(cls.port, "head.b")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.set_assessment_client(None)

    def download(self, client=None):
        status, data, headers = (client or self.analyst).get_bytes(
            "/api/models/CORP_V1/config/workbook")
        self.assertEqual(status, 200)
        return data, headers

    def test_an_analyst_can_read_the_published_revision(self):
        status, body = self.analyst.call("GET", "/api/models/CORP_V1/config")
        self.assertEqual(status, 200)
        self.assertEqual(body["published"]["revision"], 1)
        self.assertNotIn("config", body["published"],
                         "the whole config would bloat every page load")

    def test_the_download_is_a_workbook_with_a_filename(self):
        data, headers = self.download()
        self.assertEqual(headers["Content-Type"], WORKBOOK_TYPE)
        self.assertIn("corp_v1-parameters-r1.xlsx",
                      headers["Content-Disposition"])
        self.assertEqual(sorted(xlsx.read_workbook(data)),
                         ["About", "Evidence", "Options", "Parameters",
                          "Review", "Sub-parameters"])

    def test_an_analyst_cannot_upload_or_publish(self):
        data, _ = self.download()
        status, body = self.analyst.upload(
            "/api/models/CORP_V1/config/preview", data)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "forbidden")

    def test_an_upload_without_the_csrf_header_is_refused(self):
        data, _ = self.download()
        status, body = self.approver.upload(
            "/api/models/CORP_V1/config/preview", data, csrf=False)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "csrf_missing")

    def test_a_body_that_is_not_a_workbook_is_a_400_that_explains_itself(self):
        status, body = self.approver.upload(
            "/api/models/CORP_V1/config/preview", b"code,guidance\nA,b\n")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "unreadable_workbook")
        self.assertIn("not an .xlsx", body["error"]["message"])

    def test_an_empty_body_is_refused_rather_than_read_as_a_workbook(self):
        status, body = self.approver.upload(
            "/api/models/CORP_V1/config/preview", b"")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "empty_body")

    def test_an_oversized_upload_is_refused_before_it_is_read(self):
        status, body = self.approver.upload(
            "/api/models/CORP_V1/config/preview",
            b"\0" * (server.MAX_UPLOAD + 1))
        self.assertEqual(status, 413)
        self.assertEqual(body["error"]["code"], "body_too_large")

    def test_the_whole_loop_over_http(self):
        """Download, edit, preview, draft, shadow, publish, and the published
        revision is what the next download hands back."""
        data, _ = self.download(self.approver)
        row = row_of(data, "Parameters", "ADVERSE_DEVELOPMENTS")
        edited = edit(data, {("Parameters", row, "Rating guidance"):
                             "A live regulatory action caps this at D."})

        status, preview = self.approver.upload(
            "/api/models/CORP_V1/config/preview", edited)
        self.assertEqual(status, 200)
        self.assertEqual(preview["problems"], [])
        self.assertEqual(len(preview["changes"]), 1)
        self.assertEqual(preview["would_be_revision"], 2)

        status, out = self.approver.upload(
            "/api/models/CORP_V1/config/drafts?filename=e.xlsx&notes=tighten",
            edited)
        self.assertEqual(status, 200)
        draft_id = out["draft"]["id"]
        self.assertEqual(out["draft"]["notes"], "tighten")
        self.assertEqual(out["draft"]["workbook_name"], "e.xlsx")

        status, body = self.approver.call(
            "POST", "/api/models/CORP_V1/config/drafts/%s/publish" % draft_id)
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "shadow_run_required")

        set_id = self._labelled_set()
        status, run = self.approver.call(
            "POST", "/api/models/CORP_V1/config/drafts/%s/shadow" % draft_id,
            {"set_id": set_id})
        self.assertEqual(status, 200, run)
        self.assertTrue(run["report"]["caveats"][0].startswith("SHADOW RUN"))
        self.assertEqual(run["report"]["prompt_versions"],
                         ["shadow:config-r2"])

        status, published = self.approver.call(
            "POST", "/api/models/CORP_V1/config/drafts/%s/publish" % draft_id)
        self.assertEqual(status, 200, published)
        self.assertEqual(published["status"], "published")
        self.assertEqual(published["published_by"], "head.b")

        again, headers = self.download()
        self.assertIn("r2", headers["Content-Disposition"])
        about = workbook.read_about(xlsx.read_workbook(again))
        self.assertEqual(about["config revision"], "2")

        status, blob, headers = self.analyst.get_bytes(
            "/api/models/CORP_V1/config/%s/upload" % draft_id)
        self.assertEqual(status, 200)
        self.assertEqual(blob, edited, "the uploaded file must be verbatim")
        self.assertIn("e.xlsx", headers["Content-Disposition"])

    def _labelled_set(self):
        """A frozen set of three labelled parameters, decided by an analyst."""
        for code in ("COMPETITIVE_POSITION", "GOVERNANCE",
                     "MANAGEMENT_EXPERIENCE"):
            status, body = self.analyst.call(
                "POST", "/api/cases/%s/decisions" % self.case_id,
                {"parameter_code": code, "decision": "modify", "option": "B",
                 "rationale": "the appraisal memo supports B"})
            self.assertEqual(status, 200, body)
        status, out = self.approver.call("POST", "/api/evals/sets",
                                        {"name": "wb", "description": ""})
        self.assertEqual(status, 200, out)
        set_id = out["id"]
        status, body = self.approver.call(
            "POST", "/api/evals/sets/%s/members" % set_id,
            {"case_id": self.case_id,
             "parameter_codes": ["COMPETITIVE_POSITION", "GOVERNANCE",
                                 "MANAGEMENT_EXPERIENCE"]})
        self.assertEqual(status, 200, body)
        status, body = self.approver.call(
            "POST", "/api/evals/sets/%s/freeze" % set_id)
        self.assertEqual(status, 200, body)
        return set_id


if __name__ == "__main__":
    unittest.main()


class SubParameterSheet(unittest.TestCase):
    """The dimensions are tier-3 prompt text, so the workbook carries them.

    What it cannot do is add or remove one: the code list is the closed set the
    validation chain checks a model's findings against, and changing it changes
    what the parameter means rather than how it reads.
    """

    def setUp(self):
        import os
        with open(os.path.join(ROOT, "config", "models",
                               "sme_manufacturing_v1.json"),
                  encoding="utf-8") as handle:
            self.raw = json.load(handle)
        self.data = workbook.export(self.raw, revision=1, config_hash="h",
                                    exported_at=NOW)

    def merged(self, overrides):
        return workbook.merge(self.raw, edit(self.data, overrides),
                              expect_revision=1)

    def row_of(self, sub_code):
        rows = xlsx.read_workbook(self.data)[workbook.SUB_PARAMETERS]
        for number, row in enumerate(rows[1:], start=2):
            if row[1] == sub_code:
                return number
        raise AssertionError("no row for %s" % sub_code)

    def test_the_sheet_carries_every_live_dimension(self):
        """200 in the config, 40 of them under the hidden project silos.

        Those 40 are not exported: a hidden silo is not part of the scorecard
        anyone is authoring, and 40 dimension rows of a branch that does not
        score is noise in the one artefact whose job is to be reviewable.
        """
        book = xlsx.read_workbook(self.data)
        self.assertEqual(len(book[workbook.SUB_PARAMETERS]) - 1, 160)
        hidden = workbook.hidden_codes(self.raw)
        self.assertTrue(hidden, "the SME model should have a hidden branch")
        leaked = sorted({row[0] for row in book[workbook.SUB_PARAMETERS][1:]
                         if row[0] in hidden})
        self.assertEqual(leaked, [], leaked)

    def test_a_round_trip_with_no_edits_changes_nothing(self):
        out = workbook.merge(self.raw, self.data, expect_revision=1)
        self.assertEqual(out.problems, [])
        self.assertEqual(out.changes, [])
        self.assertEqual(out.config, self.raw)

    def test_a_hand_added_project_row_is_refused(self):
        """The only way a hidden parameter reaches an upload is a hand edit.

        Refused by name, and before anything is applied: an upload that quietly
        wrote into a branch the methodology owner has switched off is a change
        nobody reviewed. Nothing is deleted either -- the parameter keeps the
        text it has.
        """
        hidden = sorted(workbook.hidden_codes(self.raw))
        self.assertTrue(hidden)
        code = hidden[0]
        book = xlsx.read_workbook(self.data)
        rows = [list(r) for r in book[workbook.PARAMETERS]]
        smuggled = list(rows[1])
        smuggled[2] = code
        rows.append(smuggled)
        sheets = [xlsx.Sheet(name, [list(r) for r in book[name]])
                  for name in book]
        sheets = [xlsx.Sheet(workbook.PARAMETERS, rows) if s.name ==
                  workbook.PARAMETERS else s for s in sheets]
        out = workbook.merge(self.raw, xlsx.write_workbook(sheets),
                             expect_revision=1)
        self.assertTrue(any(code in p and "hidden" in p for p in out.problems),
                        out.problems)
        self.assertEqual(out.config, self.raw, "a refused upload still wrote")

    def test_the_about_sheet_says_what_was_withheld(self):
        """A shorter sheet must not read as rows having gone missing."""
        about = dict((str(r[0]).strip(), str(r[1]))
                     for r in xlsx.read_workbook(self.data)[workbook.ABOUT]
                     if r and r[0])
        line = about.get("Withheld from this workbook", "")
        self.assertIn("15 parameter(s)", line)
        self.assertIn("6 hidden silo(s)", line)
        self.assertIn("PIR_CONSTRUCTION", line)

    def test_a_model_with_no_hidden_branch_says_nothing_about_it(self):
        """corp_v1 hides nothing; the row would be noise."""
        import json, os
        from tests.helpers import ROOT
        with open(os.path.join(ROOT, "config", "models", "corp_v1.json"),
                  encoding="utf-8") as handle:
            corp = json.load(handle)
        self.assertEqual(workbook.hidden_silo_codes(corp), [])
        data = workbook.export(corp, revision=1, config_hash="c" * 16,
                               exported_at="2026-09-16T00:00:00Z")
        first = [str(r[0]).strip()
                 for r in xlsx.read_workbook(data)[workbook.ABOUT] if r]
        self.assertNotIn("Withheld from this workbook", first)

    def test_a_code_in_both_a_live_and_a_hidden_silo_is_not_withheld(self):
        """The engine allows one parameter in several silos, so a code can be
        hidden at the project level and live at the company level at once. The
        live use is what an author edits; withholding it would refuse an
        ordinary edit."""
        import copy
        raw = copy.deepcopy(self.raw)
        live_code = raw["silos"][0]["parameters"][0]["parameter_code"]
        hidden = next(s for s in raw["silos"] if s.get("hidden")
                      and s.get("parameters"))
        hidden["parameters"].append(
            copy.deepcopy(raw["silos"][0]["parameters"][0]))
        self.assertNotIn(live_code, workbook.hidden_codes(raw))

    def test_editing_a_measurement_is_one_change(self):
        row = self.row_of("POLICY_DIRECTION")
        out = self.merged({(workbook.SUB_PARAMETERS, row, "Measurement"):
                           "Read the notified tariff schedule."})
        self.assertEqual(out.problems, [])
        self.assertEqual(len(out.changes), 1)
        self.assertEqual(out.changes[0]["field"],
                         "sub_parameter.POLICY_DIRECTION.measurement")

    def test_a_blank_measurement_is_refused(self):
        """Unlike rating guidance, this cannot be cleared: it is the whole of
        what the model is told to look for on that dimension."""
        row = self.row_of("POLICY_DIRECTION")
        out = self.merged({(workbook.SUB_PARAMETERS, row, "Measurement"): ""})
        self.assertTrue(any("cannot be blank" in p for p in out.problems),
                        out.problems)

    def test_weights_that_no_longer_sum_to_one_are_refused(self):
        row = self.row_of("POLICY_DIRECTION")
        out = self.merged({(workbook.SUB_PARAMETERS, row, "Weight"): 0.9})
        self.assertTrue(any("sum to" in p and "1.0" in p
                            for p in out.problems), out.problems)

    def test_a_dimension_code_cannot_be_renamed(self):
        row = self.row_of("POLICY_DIRECTION")
        out = self.merged({(workbook.SUB_PARAMETERS, row,
                            "Sub-parameter code"): "POLICY_DIR"})
        self.assertTrue(any("cannot add or rename dimensions" in p
                            for p in out.problems), out.problems)

    def test_a_dimension_cannot_be_added(self):
        book = xlsx.read_workbook(self.data)
        book[workbook.SUB_PARAMETERS].append(
            ["IR_GOV_POLICY", "INVENTED", "New", 0.0, "something"])
        data = xlsx.write_workbook([xlsx.Sheet(n, r)
                                    for n, r in book.items()])
        out = workbook.merge(self.raw, data, expect_revision=1)
        self.assertTrue(any("has no dimension INVENTED" in p
                            for p in out.problems), out.problems)
