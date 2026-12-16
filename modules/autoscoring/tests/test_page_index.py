"""The page index: which pages answer which question, decided by reading.

THE FAILURE THIS FIXES, in the real methodology's own words. MR_SUCCESSION
ranks on the 78 words of its definition and guidance -- succession, successor,
next, generation, family, promoter and the rest. An annual report usually
writes a succession plan as a board appointment: "son of the founder Chairman,
was appointed Whole-time Director ... designated to take over as Managing
Director". That sentence shares NONE of the 78 words (asserted below), so
ranking by word overlap could only ever show it by accident, and on a report
big enough for the evidence budget to bind it is withheld every time.

The model that builds the index is scripted here, as every model in this
suite is. So these tests prove the MECHANISM -- a tag the page supports is
kept and put first, a tag it does not support is thrown away, the stored
record matches the prompt, the absence of an index changes nothing -- and NOT
that a given provider tags well. That second question needs a live model and
real reports, and nothing here claims it.
"""
import json
import os
import re
import unittest

from tests.helpers import ROOT

from api import (  # noqa: E402
    assessment_service, db, extraction_service, index_service,
    intake_service, migrate, repo,
)
from api.service import ServiceError  # noqa: E402
from assessment import page_index, retrieval  # noqa: E402
from assessment.llm import LLMResponse  # noqa: E402
from assessment.prompts import (  # noqa: E402
    MAX_EVIDENCE_ITEMS, _tokens, query_terms, render_page_context,
    select_evidence,
)
from ledger import (  # noqa: E402
    DocPage, Document, EvidenceItem, EvidenceKind, LedgerStore, SourceRef,
    SourceTier,
)

NOW = "2026-11-12T10:00:00Z"
ACTOR = "analyst.a"
#: Late in the report, as the answers that matter usually are. The first
#: fixture put it on page 14 of a 20-page report of short pages, and word
#: overlap found it anyway -- not through its own item but through PAGE
#: CONTEXT, because the whole page of any item shown is sent, and twenty short
#: pages all fit. That is a real safety net and it only holds while a report
#: fits the page budget. Pages here are a realistic ~4,500 characters, so it
#: does not, and the test is about the case that matters.
TARGET_PAGE = 24
PAGES = 30
SENTENCES_PER_PAGE = 30
SUCCESSION = ("Mr Arjun Mehta, son of the founder Chairman, was appointed "
              "Whole-time Director with effect from 1 April 2026 and is "
              "designated to take over as Managing Director on the "
              "Chairman's retirement in 2027")
#: Sentences that share MR_SUCCESSION's words and say nothing about
#: succession -- the kind of text that outranks the real answer on wording.
FILLER = ("The Board of the family group reviewed management and leadership "
          "of operations line %d-%d, with professional plans for future "
          "ownership of the second generation plant")


def sme_parameter(code):
    with open(os.path.join(ROOT, "config", "models",
                           "sme_manufacturing_v1.json"),
              encoding="utf-8") as handle:
        raw = json.load(handle)
    return next(p for silo in raw["silos"] for p in silo["parameters"]
                if p["parameter_code"] == code)


def report_pages(count=PAGES):
    """`count` pages of filler at a real page's length, with the succession
    sentence on TARGET_PAGE -- more items than the evidence budget admits,
    and more text than the page-context budget does."""
    pages = []
    for n in range(1, count + 1):
        lines = [FILLER % (n, k) + "." for k in range(SENTENCES_PER_PAGE)]
        if n == TARGET_PAGE:
            lines.insert(3, SUCCESSION + ".")
        pages.append({"page_no": n, "text": "\n".join(lines)})
    return pages


class Model:
    """Extracts one item per sentence, indexes as told, records assessments.

    `tags` maps page_no -> [(code, grade, phrase)]. An assessment call is
    recorded and refused, because only what the prompt WAS matters here.
    """
    model_id = "scripted"

    def __init__(self, tags=None, fail_index=False):
        self.tags = tags or {}
        self.fail_index = fail_index
        self.prompts = {}
        self.index_calls = 0

    def complete_json(self, system, user, schema, phash, version):
        if phash.startswith("extraction/"):
            items = []
            for block in user.split("--- PAGE ")[1:]:
                page = int(block.split(" ---")[0])
                body = block.split("---", 1)[1]
                for sentence in [s.strip() for s in body.split(".")
                                 if len(s.strip()) > 45]:
                    items.append({"page_no": page, "kind": "fact",
                                  "claim": sentence[:80], "quote": sentence})
            return LLMResponse({"items": items}, "{}", self.model_id,
                               version, phash)
        if version == page_index.PROMPT_VERSION:
            self.index_calls += 1
            if self.fail_index:
                return LLMResponse(None, "", self.model_id, version, phash,
                                   error="provider unavailable")
            pages = []
            for block in user.split("--- PAGE ")[1:]:
                page_no = int(block.split(" ---")[0])
                pages.append({
                    "page_no": page_no,
                    "section": ("Directors' report"
                                if page_no == TARGET_PAGE else ""),
                    "summary": "",
                    "questions": [
                        {"code": c, "grade": g, "phrase": ph,
                         "reason": "names the successor"}
                        for c, g, ph in self.tags.get(page_no, [])]})
            payload = {"pages": pages}
            return LLMResponse(payload, json.dumps(payload), self.model_id,
                               version, phash)
        code = re.search(r"Parameter: .*?\(([A-Za-z0-9_.\-]+)\)", user)
        self.prompts[code.group(1)] = user
        return LLMResponse(None, "", self.model_id, version, phash,
                           error="recording only")


def a_case(conn, name="Succession Test Limited"):
    case_id = intake_service.create_case(conn, {
        "borrower_name": name, "model_code": "SME_MANUFACTURING_V1",
        "assessment_date": "2026-11-08"}, ACTOR, NOW)["case"]["id"]
    intake_service.add_document(conn, case_id, {
        "doc_type": "annual_report", "filename": "ar.pdf",
        "reporting_date": "2026-03-31", "pages": report_pages()},
        ACTOR, NOW)
    return case_id


SUCCESSION_TAG = {TARGET_PAGE: [("MR_SUCCESSION", "direct",
                                 "designated to take over as Managing "
                                 "Director")]}


# ── the motivating failure, stated as a fact about the real config ──────────
class TheMismatchIsReal(unittest.TestCase):

    def test_the_succession_sentence_shares_no_word_with_the_question(self):
        """If this ever fails, the fixture no longer demonstrates anything:
        word overlap would find the sentence on its own."""
        shared = _tokens(SUCCESSION) & query_terms(
            sme_parameter("MR_SUCCESSION"))
        self.assertEqual(shared, frozenset(), shared)

    def test_the_filler_does_share_them(self):
        shared = _tokens(FILLER % (1, 1)) & query_terms(
            sme_parameter("MR_SUCCESSION"))
        self.assertGreaterEqual(len(shared), 6, shared)


# ── what the model returns is checked, not trusted ──────────────────────────
class WhatTheModelSaysIsChecked(unittest.TestCase):

    PAGES = [{"page_no": 3, "text": "Claims against the company not "
                                    "acknowledged as debts: Rs 420 lakhs."},
             {"page_no": 4, "text": "The Board met five times in the year."}]
    CODES = {"FR_CONTINGENT_LIAB", "MR_SUCCESSION", "IR_GOV_POLICY"}

    def run_with(self, *questions, page_no=3):
        payload = {"pages": [{"page_no": page_no, "section": "Note 34",
                              "summary": "contingencies",
                              "questions": list(questions)}]}
        return page_index.validate(payload, self.PAGES, self.CODES)

    def q(self, code="FR_CONTINGENT_LIAB", grade="direct",
          phrase="not acknowledged as debts", reason="contingent claims"):
        return {"code": code, "grade": grade, "phrase": phrase,
                "reason": reason}

    def test_a_supported_tag_is_kept_with_its_reason(self):
        notes, tags, discarded = self.run_with(self.q())
        self.assertEqual(discarded, [])
        self.assertEqual(tags, [{"page_no": 3, "code": "FR_CONTINGENT_LIAB",
                                 "grade": "direct",
                                 "phrase": "not acknowledged as debts",
                                 "reason": "contingent claims"}])
        self.assertEqual(notes[0]["section"], "Note 34")

    def test_a_phrase_that_is_not_on_the_page_is_discarded(self):
        _, tags, discarded = self.run_with(
            self.q(phrase="bank guarantees of Rs 900 crore"))
        self.assertEqual(tags, [])
        self.assertIn("not on the page", discarded[0]["reason"])

    def test_whitespace_alone_does_not_fail_a_phrase(self):
        """The same normalising matcher the validation chain uses."""
        _, tags, _ = self.run_with(self.q(phrase="not  acknowledged\nas debts"))
        self.assertEqual(len(tags), 1)

    def test_an_invented_code_is_discarded(self):
        _, tags, discarded = self.run_with(self.q(code="FR_MADE_UP"))
        self.assertEqual(tags, [])
        self.assertIn("not a question this case asks", discarded[0]["reason"])

    def test_a_phrase_too_short_to_show_anything_is_discarded(self):
        _, tags, discarded = self.run_with(self.q(phrase="Claims"))
        self.assertEqual(tags, [])
        self.assertIn("too short", discarded[0]["reason"])

    def test_a_page_that_was_not_in_the_call_is_discarded(self):
        _, tags, discarded = self.run_with(self.q(), page_no=99)
        self.assertEqual(tags, [])
        self.assertIn("not in this call", discarded[0]["reason"])

    def test_a_grade_outside_the_two_is_discarded(self):
        _, tags, discarded = self.run_with(self.q(grade="maybe"))
        self.assertEqual(tags, [])
        self.assertIn("direct or supporting", discarded[0]["reason"])

    def test_a_repeated_code_keeps_the_stronger_grade(self):
        _, tags, _ = self.run_with(self.q(grade="supporting"), self.q())
        self.assertEqual([t["grade"] for t in tags], ["direct"])

    def test_too_many_tags_on_one_page_keep_the_direct_ones(self):
        codes = {"Q%d" % i for i in range(12)}
        questions = ([{"code": "Q%d" % i, "grade": "supporting",
                       "phrase": "not acknowledged as debts"}
                      for i in range(6)]
                     + [{"code": "Q%d" % i, "grade": "direct",
                         "phrase": "not acknowledged as debts"}
                        for i in range(6, 12)])
        _, tags, discarded = page_index.validate(
            {"pages": [{"page_no": 3, "questions": questions}]},
            self.PAGES, codes)
        self.assertEqual(len(tags), page_index.MAX_TAGS_PER_PAGE)
        self.assertEqual(sum(1 for t in tags if t["grade"] == "direct"), 6)
        self.assertEqual(len(discarded), 12 - page_index.MAX_TAGS_PER_PAGE)

    def test_an_empty_list_is_a_correct_answer(self):
        notes, tags, discarded = self.run_with()
        self.assertEqual((tags, discarded), ([], []))
        self.assertEqual(len(notes), 1)

    def test_a_reply_with_no_pages_is_reported_not_raised(self):
        for payload in (None, {}, {"pages": "no"}, "text"):
            notes, tags, discarded = page_index.validate(
                payload, self.PAGES, self.CODES)
            self.assertEqual((notes, tags), ([], []))
            self.assertTrue(discarded)


# ── what the indexer is asked ───────────────────────────────────────────────
class TheQuestionList(unittest.TestCase):

    def test_it_carries_what_a_question_is_about_not_how_to_band_it(self):
        entry = page_index.catalogue([sme_parameter("IR_GOV_POLICY")])[0]
        rendered = page_index.render_system([entry])
        self.assertIn("Three-year government-policy impact", rendered)
        self.assertIn("Policy direction and explicit measures", rendered)
        guidance = sme_parameter("IR_GOV_POLICY")["rating_guidance"]
        self.assertNotIn(guidance[:60], rendered,
                         "the banding guidance is the assessment's job and "
                         "most of a call's cost if repeated here")

    def test_a_measurement_question_names_its_inputs(self):
        entry = page_index.catalogue([sme_parameter("FR_FUT_INT_COVER")])[0]
        self.assertIn("needs:", page_index.render_system([entry]))

    def test_every_question_is_listed_once(self):
        params = [sme_parameter(c) for c in
                  ("IR_GOV_POLICY", "MR_SUCCESSION", "IR_GOV_POLICY")]
        listed = page_index.CODE_PATTERN.findall(
            page_index.render_system(page_index.catalogue(params)))
        self.assertEqual(listed, ["IR_GOV_POLICY", "MR_SUCCESSION"])

    def test_the_rules_come_before_the_list(self):
        """The static part is the prefix a provider can cache."""
        rendered = page_index.render_system(
            page_index.catalogue([sme_parameter("MR_SUCCESSION")]))
        self.assertTrue(rendered.startswith(page_index.SYSTEM))

    def test_the_pages_carry_their_numbers(self):
        user = page_index.render_pages("B", "annual_report",
                                       [{"page_no": 7, "text": "x"},
                                        {"page_no": 8, "text": "y"}])
        self.assertIn("--- PAGE 7 ---\nx", user)
        self.assertIn("--- PAGE 8 ---\ny", user)


# ── ranking: the index first, wording second ────────────────────────────────
def a_ledger():
    """The report as an in-memory ledger: one item per sentence."""
    store = LedgerStore()
    ledger = store.for_case("CASE-1")
    ledger.add_document(Document("DOC-1", "CASE-1", "ENT-1", "annual_report",
                                 "ar.pdf", "sha256:x"))
    target = None
    count = 0
    for page in report_pages():
        ledger.add_page(DocPage("PG-%d" % page["page_no"], "DOC-1",
                                page["page_no"], page["text"]))
        ref = ledger.add_source_ref(SourceRef(
            "SR-%d" % page["page_no"], "CASE-1", "doc",
            document_id="DOC-1", page_no=page["page_no"]))
        for sentence in page["text"].split("\n"):
            count += 1
            item = ledger.add_evidence(EvidenceItem(
                "EV-%03d" % count, "CASE-1", "ENT-1", EvidenceKind.FACT,
                sentence[:60], sentence.rstrip("."), ref.id,
                SourceTier.AUDITED, "annual_report",
                observed_date="2026-03-31"))
            if sentence.startswith("Mr Arjun"):
                target = item.id
    return ledger, target


class RankingPutsTaggedPagesFirst(unittest.TestCase):

    def setUp(self):
        self.ledger, self.target = a_ledger()
        self.param = sme_parameter("MR_SUCCESSION")
        self.index = page_index.PageIndex(
            tags=[page_index.Tag("DOC-1", TARGET_PAGE, "MR_SUCCESSION",
                                 "direct", "designated to take over",
                                 "names the successor")],
            documents=["DOC-1"])

    def test_the_budget_really_binds(self):
        offer = retrieval.offer(self.ledger, self.param, "2026-11-08")
        self.assertGreater(offer.admissible, MAX_EVIDENCE_ITEMS)
        self.assertGreater(offer.withheld, 0)

    def test_by_wording_alone_the_answer_is_withheld(self):
        """THE FAILURE: the one sentence that answers the question is the one
        word overlap ranks last."""
        offer = retrieval.offer(self.ledger, self.param, "2026-11-08")
        self.assertNotIn(self.target, offer.ids)
        self.assertEqual(offer.basis, "words")

    def test_with_the_index_it_is_shown(self):
        offer = retrieval.offer(self.ledger, self.param, "2026-11-08",
                                index=self.index)
        self.assertIn(self.target, offer.ids)
        self.assertEqual(offer.basis, "index")

    def test_the_index_ranks_and_does_not_admit(self):
        """A tag cannot bring in what the methodology's filters exclude: a
        lookback that rules the document out rules it out, tagged or not."""
        param = dict(self.param, evidence=dict(self.param["evidence"],
                                               lookback_period_months=1))
        offer = retrieval.offer(self.ledger, param, "2026-11-08",
                                index=self.index)
        self.assertEqual(offer.ids, [])

    def test_a_question_the_index_is_silent_on_says_so(self):
        offer = retrieval.offer(self.ledger, sme_parameter("IR_GOV_POLICY"),
                                "2026-11-08", index=self.index)
        self.assertEqual(offer.basis, "index_none")

    def test_an_empty_index_is_exactly_no_index(self):
        empty = page_index.PageIndex()
        self.assertEqual(
            retrieval.offer(self.ledger, self.param, "2026-11-08",
                            index=empty).ids,
            retrieval.offer(self.ledger, self.param, "2026-11-08").ids)

    def test_selection_reads_priority_before_wording(self):
        items = [{"verbatim_quote": "succession successor generation"},
                 {"verbatim_quote": "nothing shared at all here"}]
        kept, withheld = select_evidence(
            items, terms=("succession", "successor", "generation"),
            limit=1, priority=[0, 2])
        self.assertEqual([k["verbatim_quote"] for k in kept],
                         ["nothing shared at all here"])
        self.assertEqual(withheld, 1)

    def test_page_context_spends_its_budget_on_tagged_pages_first(self):
        words = {"document_id": "D", "page_no": 1, "items": ["A", "B"],
                 "quotes": [], "text": "succession successor " * 40,
                 "priority": 0}
        tagged = {"document_id": "D", "page_no": 2, "items": ["C"],
                  "quotes": [], "text": "take over as Managing Director",
                  "priority": 2}
        out = render_page_context([words, tagged], budget=10, floor=1,
                                  terms=("succession", "successor"))
        self.assertIn('page="2"', out)
        self.assertNotIn('page="1"', out)


# ── building it, through the service ────────────────────────────────────────
class BuildingTheIndex(unittest.TestCase):

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = a_case(self.conn)
        self.model = Model(tags=SUCCESSION_TAG)

    def build(self, **kw):
        return index_service.build(self.conn, self.case_id, ACTOR, NOW,
                                   client=kw.pop("client", self.model), **kw)

    def test_a_build_stores_the_tag_and_the_page_it_is_on(self):
        report = self.build()
        self.assertEqual(report["tags"], 1)
        self.assertEqual(report["pages_read"], PAGES)
        index = index_service.current(self.conn, self.case_id)
        doc = repo.documents(self.conn, self.case_id)[0]["id"]
        self.assertEqual(index.grade(doc, TARGET_PAGE, "MR_SUCCESSION"), 2)
        self.assertEqual(index.note(doc, TARGET_PAGE)["section"],
                         "Directors' report")

    def test_eight_pages_a_call(self):
        self.build()
        self.assertEqual(self.model.index_calls, 4)    # 30 pages: 8, 8, 8, 6

    def test_a_call_never_spans_two_documents(self):
        intake_service.add_document(self.conn, self.case_id, {
            "doc_type": "credit_appraisal", "filename": "cam.pdf",
            "reporting_date": "2026-03-31",
            "pages": [{"page_no": 1, "text": "Account conduct is regular."}]},
            ACTOR, NOW)
        report = self.build()
        self.assertEqual(self.model.index_calls, 5)    # the memo is its own
        self.assertEqual(len(report["runs"]), 2)

    def test_every_call_is_on_the_record(self):
        self.build()
        calls = [c for c in repo.llm_calls(self.conn, self.case_id)
                 if c["prompt_template_version"] == page_index.PROMPT_VERSION]
        self.assertEqual(len(calls), 4)

    def test_missing_only_reads_nothing_twice(self):
        self.build()
        again = self.build(missing_only=True)
        self.assertEqual(again["runs"], [])
        self.assertEqual(self.model.index_calls, 4)

    def test_a_build_whose_calls_all_failed_writes_no_run(self):
        """A run with no tags would claim the pages bear on nothing. The
        truth is that nobody read them."""
        report = self.build(client=Model(fail_index=True))
        self.assertIsNone(report["runs"][0]["run_id"])
        self.assertTrue(report["runs"][0]["errors"])
        self.assertFalse(index_service.current(self.conn, self.case_id))

    def test_without_a_provider_it_says_so(self):
        with self.assertRaises(ServiceError) as raised:
            index_service.build(self.conn, self.case_id, ACTOR, NOW,
                                client=None)
        self.assertEqual(raised.exception.status, 501)

    def test_a_published_case_is_closed_to_it(self):
        self.conn.execute("UPDATE rating_case SET status = 'published' "
                          "WHERE id = ?", (self.case_id,))
        with self.assertRaises(ServiceError):
            self.build()

    def test_the_index_is_append_only(self):
        self.build()
        for table in ("page_index_run", "page_note", "page_tag"):
            with self.assertRaises(Exception, msg=table):
                self.conn.execute("UPDATE %s SET document_id = 'X'" % table)
            with self.assertRaises(Exception, msg=table):
                self.conn.execute("DELETE FROM %s" % table)

    def test_a_rebuild_supersedes_without_erasing(self):
        self.build()
        index_service.build(self.conn, self.case_id, ACTOR, NOW,
                            client=Model())
        runs = self.conn.execute("SELECT COUNT(*) FROM page_index_run"
                                 ).fetchone()[0]
        self.assertEqual(runs, 2)
        self.assertFalse(index_service.current(
            self.conn, self.case_id).covers("MR_SUCCESSION"),
            "the latest run is the current index")


# ── end to end: what the assessment is shown, and what is recorded ─────────
class TheAssessmentIsShownWhatTheIndexFound(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.conn = db.open_db(":memory:")

        cls.indexed = a_case(cls.conn, "Indexed Limited")
        model = Model(tags=SUCCESSION_TAG)
        extraction_service.extract(cls.conn, cls.indexed, ACTOR, NOW,
                                   client=model)
        index_service.build(cls.conn, cls.indexed, ACTOR, NOW, client=model)
        assessment_service.assess(cls.conn, cls.indexed, ACTOR, NOW,
                                  client=model)
        cls.with_index = model

        cls.plain = a_case(cls.conn, "Unindexed Limited")
        model = Model()
        extraction_service.extract(cls.conn, cls.plain, ACTOR, NOW,
                                   client=model)
        assessment_service.assess(cls.conn, cls.plain, ACTOR, NOW,
                                  client=model)
        cls.without_index = model

    def stored(self, case_id, code):
        run = repo.latest_run(self.conn, case_id)
        return repo.parameter_assessments(self.conn, case_id,
                                          run["id"])[code]

    def target_id(self, case_id):
        return next(e["id"] for e in repo.evidence(self.conn, case_id)
                    if e["verbatim_quote"].startswith("Mr Arjun"))

    def test_with_the_index_the_prompt_carries_the_answer(self):
        prompt = self.with_index.prompts["MR_SUCCESSION"]
        self.assertIn("designated to take over as Managing Director", prompt)
        self.assertIn('page="%d"' % TARGET_PAGE, prompt)

    def test_without_it_the_prompt_does_not(self):
        """Neither as an item nor through page context: the page budget is
        spent on the pages word overlap ranked first, and this is not one."""
        prompt = self.without_index.prompts["MR_SUCCESSION"]
        self.assertNotIn("designated to take over", prompt)
        self.assertNotIn('page="%d"' % TARGET_PAGE, prompt)

    def test_the_record_matches_the_prompt(self):
        """One retrieval, two callers: the offered ids are computed again for
        the record, and must be computed from the SAME index."""
        row = self.stored(self.indexed, "MR_SUCCESSION")
        prompt_ids = re.findall(r'<evidence id="([^"]+)"',
                                self.with_index.prompts["MR_SUCCESSION"])
        self.assertEqual(sorted(row["offered_ids"]), sorted(prompt_ids))
        self.assertIn(self.target_id(self.indexed), row["offered_ids"])

    def test_each_answer_records_what_chose_its_context(self):
        self.assertEqual(
            self.stored(self.indexed, "MR_SUCCESSION")["retrieval_basis"],
            "index")
        self.assertEqual(
            self.stored(self.indexed, "IR_GOV_POLICY")["retrieval_basis"],
            "index_none")
        self.assertEqual(
            self.stored(self.plain, "MR_SUCCESSION")["retrieval_basis"],
            "words")

    def test_a_computed_factor_records_none(self):
        """No retrieval ran for it, and 'words' would say one did."""
        self.assertIsNone(
            self.stored(self.indexed, "FR_PAST_OP_MARGIN")["retrieval_basis"])

    def test_the_screen_can_say_why_a_page_was_shown(self):
        index = index_service.current(self.conn, self.indexed)
        doc = repo.documents(self.conn, self.indexed)[0]["id"]
        pages = index_service.tags_for_pages(index, [(doc, TARGET_PAGE),
                                                     (doc, 1)])
        entry = pages["%s#%d" % (doc, TARGET_PAGE)]
        self.assertEqual(entry["tags"]["MR_SUCCESSION"]["grade"], "direct")
        self.assertEqual(entry["section"], "Directors' report")
        self.assertNotIn("%s#1" % doc, pages, "a page the index says nothing "
                                              "about adds nothing to send")


class TheMigration(unittest.TestCase):

    def test_it_adds_the_column_once_and_invents_nothing(self):
        """Against a table as version 16 left it. (Not by DROP COLUMN on a
        fresh one: sqlite cannot drop the LAST column of a table whose
        definition carries a comment before it, and would fail here for a
        reason that has nothing to do with the migration.)"""
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE parameter_assessment (id INTEGER "
                     "PRIMARY KEY, carried_from_run_id TEXT)")
        self.assertEqual(len(migrate._to_17(conn)), 2)
        self.assertEqual(len(migrate._to_17(conn)), 1, "not idempotent")
        columns = {r["name"]: r for r in conn.execute(
            "PRAGMA table_info(parameter_assessment)")}
        self.assertIsNone(columns["retrieval_basis"]["dflt_value"])

    def test_a_fresh_database_has_the_tables(self):
        conn = db.open_db(":memory:")
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in ("page_index_run", "page_note", "page_tag"):
            self.assertIn(table, tables)


if __name__ == "__main__":
    unittest.main()
