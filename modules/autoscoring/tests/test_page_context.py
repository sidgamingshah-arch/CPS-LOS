"""Page context, and assessing parameters in parallel.

WHY PAGE CONTEXT. Call A extracts one fact per evidence item with the exact
words for it. That is right for citation and wrong for judgement: "PBITDA
margin 11.2%" lifted out of its table has lost the column header saying which
year it is, the units row, and the comparative beside it -- and the model was
being asked to band a ratio from that fragment.

The control does not change. `assessment/validation.py` step 4 already accepts
a claimed quote found in the item's snippet OR in the full text of the page it
came from, so a quote lifted from the surrounding text was always going to
verify. The model just could not see the text it was allowed to quote. The test
that matters most here is `test_a_quote_from_the_context_verifies`.
"""
import re
import threading
import unittest

from assessment.prompts import (
    ELISION, MIN_CONTEXT_PAGES, PAGE_CONTEXT_CHARS, PAGE_CONTEXT_TOTAL_CHARS,
    page_scores, page_window, query_terms, render_page_context,
    render_parameter_prompt,
)

PAGE = ("STATEMENT OF PROFIT AND LOSS\nParticulars | FY2026 | FY2025\n"
        "Revenue from operations | 4,820 | 4,310\n"
        "PBITDA margin (%) | 11.2 | 10.6\n"
        "All figures in Rs lakhs unless stated otherwise.\n")
QUOTE = "PBITDA margin (%) | 11.2 | 10.6"
LONG = "A" * 500 + " " + QUOTE + " " + "B" * 500


class TheWindow(unittest.TestCase):
    def test_a_short_page_is_shown_whole(self):
        self.assertEqual(page_window(PAGE, [QUOTE]), PAGE)
        self.assertNotIn(ELISION, page_window(PAGE, [QUOTE]))

    def test_the_quote_survives_every_budget(self):
        """The window exists to give the quote its surroundings. One that cut
        the quote itself would be worse than sending nothing."""
        for budget in (80, 200, 500, 2000):
            window = page_window(LONG, [QUOTE], budget=budget)
            self.assertIn(QUOTE, window, "budget %d dropped the quote" % budget)

    def test_it_is_centred_so_both_sides_are_shown(self):
        window = page_window(LONG, [QUOTE], budget=400)
        before, after = window.split(QUOTE)
        self.assertIn("A", before)
        self.assertIn("B", after)

    def test_elision_is_marked(self):
        """An unmarked cut reads as the end of the page, and "the document says
        nothing after this" is a different claim from "we did not show you the
        rest"."""
        window = page_window(LONG, [QUOTE], budget=200)
        self.assertTrue(window.startswith(ELISION), window[:40])
        self.assertTrue(window.rstrip().endswith(ELISION), window[-40:])

    def test_it_snaps_to_whitespace_when_there_is_any(self):
        """A window that halves a number invites the model to read the half."""
        text = " ".join(["word%03d" % n for n in range(300)])
        needle = "word150"
        window = page_window(text, [needle], budget=200)
        body = window.strip(ELISION + " ")
        self.assertIn(needle, body)
        for token in body.split():
            self.assertIn(token, text.split(),
                          "%r is a fragment of a word, not a word" % token)

    def test_the_snap_cannot_blow_the_budget(self):
        """Found by this test: snapping outward to whitespace walked the whole
        way to the page edge on a page with no spaces -- a wide CSV row, a
        table rendered without them -- so the budget stopped meaning
        anything."""
        window = page_window(LONG, [QUOTE], budget=200)
        self.assertLess(len(window), 200 + 4 * 40,
                        "the window ran past its budget: %d chars" % len(window))

    def test_a_quote_that_is_not_on_the_page_still_returns_text(self):
        """The validation chain catches that mismatch on its own; returning
        nothing here would hide it behind an empty context block."""
        window = page_window(LONG, ["not on this page at all"], budget=200)
        self.assertTrue(window)

    def test_several_quotes_are_spanned(self):
        text = "X" * 200 + " first " + "Y" * 200 + " second " + "Z" * 200
        window = page_window(text, ["first", "second"], budget=500)
        self.assertIn("first", window)
        self.assertIn("second", window)


class TheBlock(unittest.TestCase):
    def page(self, **over):
        entry = {"document_id": "DOC-1", "page_no": 3, "text": PAGE,
                 "items": ["EV-1", "EV-2"], "quotes": [QUOTE]}
        entry.update(over)
        return entry

    def test_the_page_names_the_items_that_came_off_it(self):
        """So the model knows which id to cite when it quotes the surrounding
        text rather than the snippet."""
        out = render_page_context([self.page()])
        self.assertIn('document="DOC-1"', out)
        self.assertIn('page="3"', out)
        self.assertIn('evidence="EV-1, EV-2"', out)

    def test_it_says_a_quote_from_here_is_acceptable(self):
        out = render_page_context([self.page()])
        self.assertIn("whole page", out)

    def test_no_pages_renders_nothing(self):
        self.assertEqual(render_page_context([]), "")
        self.assertEqual(render_page_context([self.page(text="")]), "")

    def test_the_budget_is_respected_and_the_shortfall_is_reported(self):
        """Silent truncation would produce an answer that looks
        evidence-based and had less evidence than the record says it was
        offered."""
        pages = [self.page(page_no=n, text=LONG) for n in range(1, 8)]
        # floor=1 because the budget now governs only the pages PAST the
        # guaranteed minimum -- see MIN_CONTEXT_PAGES. With the default floor
        # of six, six pages are admitted whatever they cost, which is the
        # point of it and would leave nothing here for the budget to do.
        out = render_page_context(pages, budget=1200, floor=1)
        self.assertLess(len(out), 3000)
        self.assertIn("not shown here", out)
        self.assertIn("still listed", out)

    def test_selection_is_by_citation_count_not_page_number(self):
        """The defect this replaced: ordering by page number and truncating
        kept the FRONT of the document -- on an 80-page report, pages 1-19
        survived and 20-80 did not, for every parameter identically. So the
        cover page was always shown and the notes to accounts never were,
        whether or not the parameter cited them."""
        pages = [
            self.page(page_no=1, text=LONG, items=["EV-1"]),
            self.page(page_no=2, text=LONG, items=["EV-2"]),
            self.page(page_no=47, text=LONG, items=["EV-3", "EV-4", "EV-5"]),
        ]
        out = render_page_context(
            pages, budget=len(page_window(LONG, [QUOTE])) + 5, floor=1)
        self.assertIn('page="47"', out, "the most-cited page was dropped")
        self.assertNotIn('page="1"', out)

    def test_survivors_are_rendered_in_document_order(self):
        """Selection and reading order are different questions. A prompt whose
        pages jump 47, 3, 12 reads as though they were unrelated."""
        pages = [
            self.page(page_no=12, text=PAGE, items=["EV-1"]),
            self.page(page_no=3, text=PAGE, items=["EV-2", "EV-3"]),
            self.page(page_no=47, text=PAGE, items=["EV-4"]),
        ]
        out = render_page_context(pages)
        order = [int(line.split('page="')[1].split('"')[0])
                 for line in out.splitlines() if line.startswith("<page ")]
        self.assertEqual(order, [3, 12, 47])

    def test_a_tie_is_broken_deterministically(self):
        """The prompt hash is part of the audit record; it must not depend on
        dict ordering."""
        pages = [self.page(page_no=n, text=LONG, items=["EV-%d" % n])
                 for n in (9, 4, 7)]
        budget = 2 * len(page_window(LONG, [QUOTE])) + 5
        first = render_page_context(pages, budget=budget, floor=1)
        for _ in range(5):
            self.assertEqual(
                render_page_context(list(pages), budget=budget, floor=1),
                first)
        # Equal citation counts -> the lower page numbers win.
        self.assertIn('page="4"', first)
        self.assertIn('page="7"', first)
        self.assertNotIn('page="9"', first)

    def test_the_dropped_count_survives_the_reordering(self):
        pages = [self.page(page_no=n, text=LONG, items=["EV-%d" % n])
                 for n in range(1, 9)]
        out = render_page_context(pages, budget=1200)
        self.assertIn("not shown here", out)
        shown = out.count("<page ")
        reported = int(re.search(r"(\d+) further page\(s\)", out).group(1))
        self.assertEqual(shown + reported, 8,
                         "the count and the blocks disagree about what was "
                         "dropped")

    def test_one_page_always_survives_the_budget(self):
        """Even a budget smaller than a single window: an empty context block
        is worse than one over-long one."""
        out = render_page_context([self.page(text=LONG)], budget=10)
        self.assertIn("<page", out)


class LexicalRanking(unittest.TestCase):
    """Which pages survive the budget, decided by the parameter's own words.

    WHY LEXICAL AND NOT EMBEDDINGS. Every other retrieval decision here is
    defensible on demand -- allowed_sources, min_source_tier and the lookback
    window each answer "why did it not see the auditor's qualification?" with
    a rule. An embedding score answers it with 0.83, which is not an answer,
    and the ranking should not be the one place the reasoning runs out.
    """

    SECTIONS = {
        1: "COVER. Widget Works Private Limited. Annual Report FY2026.",
        2: "DIRECTORS REPORT. The Board comprises five directors, of whom two "
           "are independent non-executive directors.",
        3: "MANAGEMENT DISCUSSION. Succession has not been formalised and the "
           "second generation is not yet in the business. The promoters hold "
           "61 per cent.",
        4: "PROFIT AND LOSS. Revenue from operations 4,820. PBITDA margin per "
           "cent 11.2. All figures in Rs lakhs.",
        5: "AUDITORS REPORT. We issue an unmodified opinion. No "
           "qualification, reservation or adverse remark is reported.",
    }

    def pages(self):
        """Every page carries ONE anchored item, so the anchor count is flat
        and only the words can separate them."""
        return [{"document_id": "DOC-1", "page_no": n, "items": ["EV-%d" % n],
                 "quotes": [text.split(".")[1].strip()],
                 "text": text + " " + ("filler prose. " * 160)}
                for n, text in self.SECTIONS.items()]

    def kept(self, terms, budget=4200, floor=1):
        # floor=1: these tests are about WHICH pages relevance selects when
        # the budget forces a choice. The default floor of six admits six
        # pages whatever they cost, which is the guarantee MIN_CONTEXT_PAGES
        # exists to give and would leave nothing here to choose between.
        out = render_page_context(self.pages(), budget=budget, terms=terms,
                                  floor=floor)
        return [int(line.split('page="')[1].split('"')[0])
                for line in out.splitlines() if line.startswith("<page ")]

    # ── the terms ────────────────────────────────────────────────────────────
    def test_terms_come_from_the_parameter_not_its_options(self):
        """The options are bands and statements about DEGREE ("moderately
        favourable"); their words describe how much, not what of, so including
        them ranks a page highly for containing "moderate"."""
        terms = query_terms({
            "parameter_name": "Succession planning",
            "parameter_definition": "Whether succession is formalised.",
            "answer_options": [
                {"code": "O1", "description": "Highly favourable and "
                                              "unambiguous"}],
        })
        self.assertIn("succession", terms)
        self.assertNotIn("unambiguous", terms)
        self.assertNotIn("favourable", terms)

    def test_stop_words_and_short_tokens_are_dropped(self):
        terms = query_terms({"parameter_definition":
                             "Whether the board has met with them about it."})
        for word in ("whether", "with", "them", "about", "the", "has"):
            self.assertNotIn(word, terms, word)
        self.assertIn("board", terms)

    def test_sub_parameter_dimensions_contribute(self):
        terms = query_terms({
            "parameter_name": "Governance",
            "objective_sub_parameters": [
                {"name": "Related-party transactions",
                 "what_to_look_for": "Disclosure of related-party dealings"}],
        })
        self.assertIn("disclosure", terms)
        self.assertIn("dealings", terms)

    # ── the scoring ──────────────────────────────────────────────────────────
    def test_a_term_on_every_page_counts_for_almost_nothing(self):
        """RARITY IS THE WHOLE TRICK. A plain overlap count ranks by page
        length: a long page wins on terms that discriminate nothing."""
        pages = [{"text": "widget widget widget unique_alpha"},
                 {"text": "widget widget"},
                 {"text": "widget"}]
        scores = page_scores(pages, ["widget", "unique_alpha"])
        # "widget" is on all three (1/3 each); "unique_alpha" on one (1.0).
        self.assertAlmostEqual(scores[0], 1.0 + 1 / 3, places=4)
        self.assertAlmostEqual(scores[1], 1 / 3, places=4)
        self.assertGreater(scores[0], scores[1] * 3)

    def test_repeating_a_term_does_not_raise_the_score(self):
        """Presence, not frequency: a page that says "margin" forty times is
        not forty times more about margin, and rewarding that would rank a
        table of contents above the statement."""
        once = page_scores([{"text": "margin"}], ["margin"])
        many = page_scores([{"text": "margin " * 40}], ["margin"])
        self.assertEqual(once[0], many[0])

    # ── what it changes ──────────────────────────────────────────────────────
    def test_the_right_section_survives_for_each_parameter(self):
        governance = query_terms({
            "parameter_name": "Succession",
            "rating_guidance": "Read for a documented succession arrangement "
                               "among the promoters and the generation "
                               "following them."})
        audit = query_terms({
            "parameter_name": "Accounting quality",
            "rating_guidance": "Read the auditors' opinion for a "
                               "qualification, reservation or adverse "
                               "remark."})
        self.assertIn(3, self.kept(governance))
        self.assertIn(5, self.kept(audit))

    def test_two_parameters_no_longer_see_the_same_pages(self):
        """The defect this closes: every candidate page has at least one
        anchored item -- that is how it became a candidate -- so the count was
        close to flat and the budget fell back to page order. A governance
        parameter and a margin parameter were shown the same pages in the same
        order."""
        governance = self.kept(query_terms({
            "rating_guidance": "succession among the promoters"}))
        margin = self.kept(query_terms({
            "rating_guidance": "operating PBITDA margin against revenue"}))
        self.assertNotEqual(governance, margin)

    def test_a_late_page_reaches_the_parameter_that_needs_it(self):
        """Under page ordering the budget never got past the front of the
        document, so the auditors' report was unavailable to every parameter
        however much it mattered to one."""
        audit = query_terms({"rating_guidance":
                             "unmodified opinion qualification reservation "
                             "adverse remark"})
        self.assertIn(5, self.kept(audit, budget=1200))

    def test_no_terms_falls_back_to_the_previous_order(self):
        """A parameter whose definition and guidance are both empty scores
        every page 0.0, and the order has to be exactly what it was: anchors,
        then document order."""
        self.assertEqual(self.kept(frozenset(), budget=4200),
                         self.kept((), budget=4200))
        self.assertEqual(self.kept(()), sorted(self.kept(())))

    def test_the_ranking_is_deterministic(self):
        """The prompt hash is part of the audit record."""
        terms = query_terms({"rating_guidance": "succession promoters board"})
        first = self.kept(terms)
        for _ in range(5):
            self.assertEqual(self.kept(terms), first)


class InThePrompt(unittest.TestCase):
    PARAM = {
        "parameter_code": "FR_MARGIN", "parameter_name": "Operating margin",
        "parameter_type": "ai_measurement",
        "parameter_definition": "PBITDA / revenue.",
        "rating_guidance": "Band the margin.",
        "formula": "ratio.x",
        "answer_options": [{"code": "O1", "description": ">24%"},
                           {"code": "O2", "description": "<=24%"}],
    }
    EVIDENCE = [{"id": "EV-1", "kind": "fact", "source_tier": 2,
                 "doc_type": "annual_report", "observed_date": "2026-03-31",
                 "verbatim_quote": QUOTE}]

    def render(self, page_context=None):
        return render_parameter_prompt(
            self.PARAM, "Widget Works", "2026-09-10", self.EVIDENCE,
            page_context=page_context)

    def test_without_context_the_prompt_is_unchanged(self):
        """The argument is optional, so every existing caller keeps working."""
        self.assertNotIn("<page", self.render())

    def test_with_context_the_evidence_block_carries_it(self):
        out = self.render([{"document_id": "DOC-1", "page_no": 3,
                            "text": PAGE, "items": ["EV-1"],
                            "quotes": [QUOTE]}])
        self.assertIn("<evidence id=\"EV-1\"", out)
        self.assertIn("<page document=\"DOC-1\"", out)
        self.assertIn("Revenue from operations", out)
        # The evidence items come first: the snippet is what must be cited.
        self.assertLess(out.index("<evidence"), out.index("<page"))

    def test_no_evidence_means_no_context_either(self):
        out = render_parameter_prompt(
            self.PARAM, "Widget Works", "2026-09-10", [],
            page_context=[{"document_id": "D", "page_no": 1, "text": PAGE,
                           "items": [], "quotes": []}])
        self.assertNotIn("<page", out)
        self.assertIn("no admissible evidence", out)


class OnePageEntryPerPage(unittest.TestCase):
    """Not one per item. Several evidence items commonly come off the same
    page, and repeating that page once per item is where the token cost of
    page context would actually have gone."""

    def build(self, items):
        from assessment.orchestrator import _page_context

        class Ref:
            def __init__(self, doc, page):
                self.document_id, self.page_no = doc, page

        class Item:
            def __init__(self, id_, ref, quote):
                self.id, self.source_ref_id, self.verbatim_quote = id_, ref, quote

        class Ledger:
            refs = {"SR-1": Ref("DOC-1", 1), "SR-2": Ref("DOC-1", 1),
                    "SR-3": Ref("DOC-1", 2), "SR-URL": Ref(None, None)}
            def source_ref(self, rid):
                return self.refs[rid]
            def page_text(self, rid):
                ref = self.refs[rid]
                return None if ref.page_no is None else "page %s text %s" % (
                    ref.page_no, QUOTE)

        return _page_context(Ledger(), items)

    def item(self, id_, ref):
        class Item:
            pass
        it = Item()
        it.id, it.source_ref_id, it.verbatim_quote = id_, ref, QUOTE
        return it

    def test_two_items_on_one_page_produce_one_entry(self):
        out = self.build([self.item("EV-1", "SR-1"), self.item("EV-2", "SR-2")])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["items"], ["EV-1", "EV-2"])

    def test_two_pages_produce_two_entries_in_document_order(self):
        out = self.build([self.item("EV-3", "SR-3"), self.item("EV-1", "SR-1")])
        self.assertEqual([p["page_no"] for p in out], [1, 2])

    def test_an_item_with_no_page_is_skipped_not_fatal(self):
        """A web-research item cites a URL. It is still offered with its own
        quote; it just has no page to show."""
        out = self.build([self.item("EV-W", "SR-URL"),
                          self.item("EV-1", "SR-1")])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["items"], ["EV-1"])

    def test_a_missing_anchor_is_skipped_not_fatal(self):
        out = self.build([self.item("EV-X", "SR-GONE")])
        self.assertEqual(out, [])


class Concurrency(unittest.TestCase):
    def test_the_default_is_ten(self):
        from assessment.orchestrator import DEFAULT_CONCURRENCY
        self.assertEqual(DEFAULT_CONCURRENCY, 10)

    def test_the_usage_counter_is_guarded(self):
        """Every += on that dict is a read-modify-write from several threads at
        once. The GIL does not make it atomic, and the failure is silent: the
        run works and reports having cost less than it did, which is the wrong
        direction for a number somebody bills against."""
        from assessment.llm import AnthropicClient

        client = AnthropicClient(api_key="x")
        threads = [threading.Thread(
            target=lambda: [client._count(calls=1, input_tokens=2)
                            for _ in range(500)]) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(client.usage["calls"], 4000)
        self.assertEqual(client.usage["input_tokens"], 8000)

    def test_a_parameter_reused_across_silos_is_assessed_once(self):
        """`config.all_parameters` yields it twice, and the serial loop wrote
        it twice with the LAST silo winning -- the silo matters, because tier 2
        may carry a per-silo prompt override. Run those two writes
        concurrently and the winner becomes whichever call returns first, so
        the same case could score differently on a re-run for no reason a
        person could see. Deduplicated to the last occurrence, which is what
        the serial version produced."""
        import inspect

        from assessment import orchestrator

        source = inspect.getsource(orchestrator.assess_case)
        self.assertIn("work[param.parameter_code] = (silo, param)", source)
        # Dispatch is over the deduplicated list, never over all_parameters.
        dispatch = source.split("jobs.append")[1]
        self.assertNotIn("all_parameters", dispatch)

    def test_one_worker_keeps_the_serial_path(self):
        """The setting to reach for when debugging, and it makes the call
        order reproducible."""
        import inspect

        from assessment import orchestrator

        source = inspect.getsource(orchestrator.assess_case)
        self.assertIn("if workers == 1 or len(jobs) <= 1:", source)

    def test_a_failure_in_a_worker_is_not_swallowed(self):
        """An exception there is a bug in our own code, not a provider failure
        -- those come back as an LLMResponse carrying an error. Swallowing it
        would return a case scored on fewer parameters than it claims."""
        import inspect

        from assessment import orchestrator

        source = inspect.getsource(orchestrator.assess_case)
        # Comments stripped first. The rule is explained in a comment that
        # contains the words "try/except", and matching the comment that
        # explains a rule instead of the code that implements it is a guard
        # that passes while the rule is broken.
        code = "\n".join(line.split("#")[0] for line in source.splitlines())
        block = code.split("as_completed(futures)")[1]
        self.assertNotIn("except", block)
        self.assertIn("future.result()", block)


if __name__ == "__main__":
    unittest.main()


class PagesArriveWhole(unittest.TestCase):
    """The page count was never the problem. Completeness was.

    Measured on a 40-page report with pages of 3,600-4,400 characters, under
    PAGE_CONTEXT_CHARS=3000 and a 24,000 total: a parameter was shown 14 pages
    at a mean of 42 per cent of each, every one elided, and NOT ONE page
    whole. The count read as generous and each page in it had its middle cut
    out -- the window is centred on the quotes, and a page's quotes rarely
    span it end to end. So "more context" meant raising the PER-PAGE window,
    not only the total: a bigger total alone buys more fragments.
    """

    # A dense real page: 4,400 characters is the largest measured.
    DENSE = ("CORPORATE GOVERNANCE REPORT\n"
             + ("The Board comprises nine directors of whom four are "
                "independent, and the Audit Committee met five times during "
                "the year under review. ") * 30)

    def setUp(self):
        self.assertGreater(len(self.DENSE), 4000, "fixture is not a real page")

    def page(self, page_no=1, text=None, quote=None):
        text = text or self.DENSE
        return {"document_id": "DOC-1", "page_no": page_no, "text": text,
                "items": ["EV-%d" % page_no],
                "quotes": [quote or text[2000:2060]]}

    @staticmethod
    def bodies(rendered):
        """The text inside the <page> blocks.

        Not the whole rendering: the head always contains the elision marker,
        because it explains what the marker means. Asserting on the whole
        string tests the explanation rather than the pages.
        """
        return re.findall(r"<page [^>]*>\n(.*?)\n</page>", rendered, re.S)

    def test_a_dense_real_page_is_shown_complete(self):
        out = page_window(self.DENSE, [self.DENSE[2000:2060]])
        self.assertEqual(out.rstrip(), self.DENSE.rstrip(),
                         "a real page still arrives with its middle cut out")
        self.assertNotIn(ELISION, out)

    def test_six_dense_pages_all_arrive_whole(self):
        pages = [self.page(page_no=n) for n in range(1, 7)]
        out = render_page_context(pages)
        self.assertEqual(out.count("<page "), 6)
        for body in self.bodies(out):
            self.assertNotIn(ELISION, body)
            self.assertEqual(body.rstrip(), self.DENSE.rstrip())
        self.assertNotIn("not shown here", out)

    def test_the_floor_admits_six_pages_however_long_they_are(self):
        """A budget cannot promise a page COUNT, because what it spends per
        page depends on how long the pages are -- so a dense document quietly
        bought fewer pages than a sparse one, for every parameter, with
        nothing on the page saying so."""
        pages = [self.page(page_no=n) for n in range(1, 13)]
        out = render_page_context(pages, budget=1)
        self.assertEqual(out.count("<page "), MIN_CONTEXT_PAGES)

    def test_past_the_floor_the_budget_still_governs(self):
        """The floor is a minimum, not a licence to ignore the budget."""
        pages = [self.page(page_no=n) for n in range(1, 13)]
        out = render_page_context(pages, budget=1)
        self.assertLess(out.count("<page "), 12)
        self.assertIn("not shown here", out)

    def test_the_head_says_how_many_pages_are_shown(self):
        pages = [self.page(page_no=n) for n in range(1, 8)]
        out = render_page_context(pages)
        self.assertIn("from the 7 page(s)", out)

    def test_one_page_is_still_shown_when_it_alone_exceeds_the_budget(self):
        """The older guarantee, kept underneath the new one: an empty context
        block is worse than a single over-long one."""
        out = render_page_context([self.page()], budget=1, floor=0)
        self.assertEqual(out.count("<page "), 1)

    def test_the_budget_alone_already_covers_the_floor(self):
        """THE INVARIANT THAT KEEPS THE FLOOR HONEST. As shipped, the total
        budget divided by the per-page cap is well above the floor, so the
        floor never binds in practice -- it is a backstop against a later
        retuning of the total, not what delivers the six pages today. If this
        ever fails, the shipped budget is quietly promising fewer pages than
        MIN_CONTEXT_PAGES and the floor is carrying the guarantee alone.
        """
        self.assertGreaterEqual(
            PAGE_CONTEXT_TOTAL_CHARS // PAGE_CONTEXT_CHARS, MIN_CONTEXT_PAGES,
            "the character budget can no longer fit %d pages at the per-page "
            "cap, so the page count now depends on how long the pages are"
            % MIN_CONTEXT_PAGES)

    def test_the_per_page_cap_clears_a_real_page(self):
        """The number that was wrong. 3,000 cut a 4,400-character page."""
        self.assertGreater(PAGE_CONTEXT_CHARS, len(self.DENSE))
