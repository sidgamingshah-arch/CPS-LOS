"""The grounding plan (D-19): which document text each memo model call is sent.

A document goes whole when the call's documents fit the budget. A longer one is
read in full in parts first; the call then gets that reading's facts and the
passages most relevant to the section, chosen from the whole document, never
its opening pages by default. Pure module, so it is tested directly. Synthetic
text and invented names only."""
from __future__ import annotations

import itertools
import math
import random
import re
import time

import pytest

from cam.common import grounding as G

FILL = ("The group continued to review its operating model with attention to service "
        "levels, staff training and supplier arrangements. Management noted that the "
        "transition plan remains on schedule across the regions. ")


def _report(pages: int = 120, topics: dict[int, str] | None = None, page_len: int = 2600,
            seed: int = 11) -> tuple[str, list[dict]]:
    """A synthetic report with a page map; `topics` puts a passage on a page."""
    rnd = random.Random(seed)
    words = FILL.split()
    out, page_map, pos = [], [], 0
    for n in range(1, pages + 1):
        body = []
        if topics and n in topics:
            body.append(topics[n])
        while sum(len(b) for b in body) < page_len:
            rnd.shuffle(words)
            body.append(" ".join(words[:30]) + ". ")
        txt = "\n".join(body) + "\n"
        page_map.append({"n": n, "label": "", "char_start": pos})
        out.append(txt)
        pos += len(txt)
    return "".join(out), page_map


# ------------------------------------------------------------------ tokens

def test_stems_follow_the_spec_examples():
    assert G.stem("financial") == "financial"
    assert G.stem("analysis") == "analysis"
    assert G.stem("margins") == "margin"
    assert G.stem("covenants") == "covenant"
    assert G.stem("companies") == "company"
    assert G.stem("boxes") == "box"
    assert G.stem("status") == "status"
    assert G.stem("borrowing") == "borrow"
    assert G.stem("secured") == "secur"


def test_terms_drop_stopwords_and_single_letters():
    assert G.terms("The Revenue of a company") == ["revenue", "company"]


def test_section_query_weights_title_metrics_and_prompt():
    q = G.section_query(title="Financial Analysis",
                        metric_names=["Revenue", "EBITDA", "EBITDA margin", "Net profit",
                                      "Total debt", "Interest cover"],
                        prompt_text="Write the analysis for {{borrower_name}} covering 2025 "
                                    "leverage.")
    assert q.words[:10] == ("financial", "revenue", "ebitda", "margin", "net", "profit",
                            "total", "debt", "interest", "cover")
    assert q.weights["financial"] == 3.0 and q.weights["ebitda"] == 2.0
    assert q.weights["leverage"] == 1.0
    # instruction words, placeholders and pure digits never become subject words
    for word in ("analysis", "write", "borrower_name", "borrower", "name", "2025"):
        assert word not in q.weights
    assert q.text().startswith("financial revenue ebitda")


def test_metric_names_keep_instruction_words():
    q = G.section_query(title="Summary", metric_names=["Debt service cover"], prompt_text="")
    assert "summary" not in q.weights          # an instruction word in the title
    assert q.weights["service"] == 2.0 and q.weights["cover"] == 2.0


def test_query_caps_its_words():
    prompt = " ".join(f"subject{i}" for i in range(100))
    q = G.section_query(title="Liquidity", metric_names=[], prompt_text=prompt)
    assert len(q.words) == G.MAX_QUERY_WORDS and q.words[0] == "liquidity"


def test_chat_and_names_queries():
    q = G.chat_query("Add the net leverage for FY2025", "Financial Analysis")
    assert q.weights["financial"] == 3.0 and q.weights["leverage"] == 2.0
    n = G.names_query(["Gearing ratio", "Interest cover"])
    assert n.weights == {"gear": 2.0, "ratio": 2.0, "interest": 2.0, "cover": 2.0}


# The placeholder pattern as it was before FX2U-2.
_PLACEHOLDER_BEFORE = re.compile(r"\{\{[^}]*\}\}")
# What a prompt or a chat message may hold: a run of "{" with no "}" after it,
# and two runs of "{{" that no "}}" closes. 200,000 characters each.
BRACE_RUNS = {"braces": "{" * 200_000, "x-and-two-braces": "x{{" * 66_667,
              "two-braces-and-a": "{{a" * 66_667}


@pytest.mark.parametrize("query", ["chat", "section"])
@pytest.mark.parametrize("text", list(BRACE_RUNS.values()), ids=list(BRACE_RUNS))
def test_a_long_run_of_open_braces_is_read_in_linear_time(query, text):
    """The analyst's chat message has no length limit, and a section's prompt
    comes from the masters. Before FX2U-2, a "{{" that no "}}" closed was read
    to the next "}" or to the end, and then read again from the next character,
    so a run of "{" cost the square of its length: 100,000 took about 6 s."""
    started = time.perf_counter()
    if query == "chat":
        q = G.chat_query(text, "Financial Analysis")
    else:
        q = G.section_query(title="Financial Analysis", metric_names=[], prompt_text=text)
    assert time.perf_counter() - started < 2.0
    assert q.words == ("financial",)


def test_placeholders_are_replaced_as_the_old_pattern_replaced_them():
    """Every text of up to ten characters made of "{", "}" and a letter, and
    random longer texts. A long placeholder is replaced too, as before: a bound
    on what the pattern reads after "{{" would have left it."""
    for size in range(11):
        for chars in itertools.product("{}a", repeat=size):
            text = "".join(chars)
            assert G._without_placeholders(text) == _PLACEHOLDER_BEFORE.sub(" ", text), text
    rng = random.Random(7)
    for _ in range(100_000):
        text = "".join(rng.choice("{}a b\n") for _ in range(rng.randint(0, 24)))
        assert G._without_placeholders(text) == _PLACEHOLDER_BEFORE.sub(" ", text), repr(text)
    prompt = "Cover {{" + "borrower_name_" * 40 + "}} leverage, {{x and {{y}} and {{z."
    assert G._without_placeholders(prompt) == _PLACEHOLDER_BEFORE.sub(" ", prompt) == (
        "Cover   leverage,   and {{z.")


# ------------------------------------------------------------------- units

def test_units_follow_the_page_map_and_split_long_pages():
    text = "a" * 100 + "b" * 7000 + "c" * 50
    pmap = [{"n": 1, "label": "", "char_start": 0}, {"n": 2, "label": "", "char_start": 100},
            {"n": 3, "label": "", "char_start": 7100}]
    us = G.units(text, pmap)
    assert us[0] == G.Unit(0, 100, 1, "")
    assert all(u.page == 2 for u in us[1:-1]) and len(us) == 4
    assert us[-1] == G.Unit(7100, 7150, 3, "")
    assert all(u.end - u.start <= G.UNIT_HARD_CHARS for u in us)
    # the units cover the text, in order, with no gap
    assert [u.start for u in us[1:]] == [u.end for u in us[:-1]]


def test_text_before_the_first_page_is_windows_without_a_page():
    text = "x" * 50 + "y" * 100
    us = G.units(text, [{"n": 1, "label": "Sheet1", "char_start": 50}])
    assert us[0].page is None and us[1] == G.Unit(50, 150, 1, "Sheet1")


def test_units_without_a_page_map_are_paragraph_windows():
    paragraphs = [f"Paragraph {i}. " + "word " * 300 for i in range(20)]
    text = "\n\n".join(paragraphs)
    us = G.units(text, [])
    assert all(u.page is None for u in us)
    assert all(u.end - u.start <= G.UNIT_HARD_CHARS for u in us)
    assert us[0].start == 0 and us[-1].end == len(text)
    # windows end after a paragraph break where one falls in range
    assert all(text[u.end - 2:u.end] == "\n\n" for u in us[:-1])


def test_a_window_with_no_break_ends_at_the_hard_limit():
    us = G.units("z" * 10_000, [])
    assert [u.end - u.start for u in us] == [4000, 4000, 2000]


def test_a_page_map_that_does_not_fit_is_ignored():
    text = "short text"
    pmap = [{"n": 1, "label": "", "char_start": 500}, {"n": 2, "label": "", "char_start": 900}]
    assert G.page_entries(pmap, len(text)) == []
    assert all(u.page is None for u in G.units(text, pmap))
    # entries that are not whole numbers are dropped, duplicates too
    assert G.page_entries([{"n": "x", "char_start": 0}, {"n": 1, "char_start": 0},
                           {"n": 2, "char_start": 0}], 10) == [(1, "", 0)]


# -------------------------------------------------------------------- BM25

def test_bm25_matches_a_hand_computed_score():
    text = "revenue revenue cost\nrevenue profit\nother words here"
    us = [G.Unit(0, 20, 1, ""), G.Unit(21, 35, 2, ""), G.Unit(36, 52, 3, "")]
    q = G.Query(weights={"revenue": 2.0}, words=("revenue",))
    scores = G.bm25(text, us, q)
    n, df = 3, 2
    idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
    lens = [3, 2, 3]
    avg = sum(lens) / 3

    def part(tf, dl):
        return 2.0 * idf * tf * (G.BM25_K1 + 1) / (
            tf + G.BM25_K1 * (1 - G.BM25_B + G.BM25_B * dl / avg))

    assert scores[0] == pytest.approx(part(2, 3))
    assert scores[1] == pytest.approx(part(1, 2))
    assert scores[2] == 0


def test_the_contents_rule_flags_a_contents_page_and_not_a_statement():
    contents = "Contents\n" + "\n".join(f"Chapter {i} .......... {i * 7}" for i in range(1, 12))
    statement = "\n".join(["Revenue from operations   4,210.5   3,880.0",
                           "EBITDA   612.3   540.1", "Finance costs   (118.2)   (101.0)",
                           "Profit before tax   354.1   300.2"] * 3)
    assert G.contents_like(contents)
    assert not G.contents_like(statement)
    text = contents + "\n" + "Revenue chapter. Revenue grew."
    us = [G.Unit(0, len(contents), 1, ""), G.Unit(len(contents) + 1, len(text), 2, "")]
    q = G.Query(weights={"chapter": 1.0}, words=("chapter",))
    raw = G.bm25(text, us, q)
    ruled = G.builtin_scores(text, us, q)
    assert ruled[0] == pytest.approx(raw[0] * G.CONTENTS_FACTOR)
    assert ruled[1] == pytest.approx(raw[1])


# The contents rule's pattern as it was before FX2T-1's sweep. Only whether a
# line has a match is read, and the rule's pattern must say the same of every
# line.
_LEADER_BEFORE = re.compile(r"(?:\.{2,}|…|\s{2,}|\t)\s*\d{1,4}\s*$")


@pytest.mark.parametrize("run", [" ", "\t", ".", " ", "　", "…", " \t"],
                         ids=["spaces", "tabs", "dots", "no-break-spaces", "ideographic-spaces",
                              "ellipses", "spaces-and-tabs"])
@pytest.mark.parametrize("tail", ["x", "5x", "12345", ""], ids=["word", "number-word",
                                                               "five-digits", "nothing"])
def test_the_contents_rule_reads_a_line_with_a_long_run_in_linear_time(run, tail):
    """A line with a long run of spaces, tabs or dots and no page number at its
    end. The old pattern tried every split of a run of spaces between its two
    whitespace stars, from every place in the run: 800 spaces took a second,
    and the time grew with the cube of the run (FX2T-1's sweep)."""
    lines = [f"Chapter {i} .......... {i * 7}" for i in range(1, 9)]
    unit = "\n".join(lines + ["Revenue" + run * (50_000 // len(run)) + tail])
    started = time.perf_counter()
    flagged = G.contents_like(unit)
    assert time.perf_counter() - started < 2.0
    # the eight chapter lines are a contents page either way
    assert flagged


def test_the_contents_rule_finds_a_leader_where_its_old_pattern_did():
    """Every line of up to six characters made of dots, an ellipsis, spaces,
    tabs, a no-break space, a line break, digits and a letter, and random longer
    lines."""
    alphabet = [".", "…", " ", "\t", " ", "\n", "5", "٣", "x"]
    for size in range(7):
        for chars in itertools.product(alphabet, repeat=size):
            line = "".join(chars)
            assert bool(G._LEADER.search(line)) == bool(_LEADER_BEFORE.search(line)), repr(line)
    rng = random.Random(345)
    for _ in range(30_000):
        line = "".join(rng.choice(alphabet + ["1", "-", "a", "　"])
                       for _ in range(rng.randint(7, 30)))
        assert bool(G._LEADER.search(line)) == bool(_LEADER_BEFORE.search(line)), repr(line)


def test_fused_ranking_is_reciprocal_rank_fusion():
    us = [G.Unit(i * 10, i * 10 + 10, None, "") for i in range(4)]
    bm = [3.0, 0.0, 1.0, 2.0]
    hits = [{"char_start": 12, "char_end": 18, "score": 0.9},
            {"char_start": 30, "char_end": 35, "score": 0.5}]
    emb = G.embedding_scores(us, hits)
    assert emb == [None, 0.9, None, 0.5]
    f = G.fused(bm, emb)
    k = G.RRF_K
    assert f[0] == pytest.approx(1 / (k + 1))
    assert f[1] == pytest.approx(1 / (k + 1))
    assert f[2] == pytest.approx(1 / (k + 3))
    assert f[3] == pytest.approx(1 / (k + 2) + 1 / (k + 2))


# ----------------------------------------------------------- scores, choice

def test_unit_scores_put_cited_pages_first_then_scored_pages_then_bm25():
    us = [G.Unit(i, i + 1, i + 1, "") for i in range(4)]
    s = G.unit_scores(us, [5.0, 0.0, 0.0, 9.0], page_scores={2: 0.5}, cited={3})
    assert s[2] > G.CITED_SCORE - 1 and s[1] > 1 + G.PAGE_SCORE_WEIGHT * 0.5 - 1e-9
    assert s[2] > s[1] > s[3] > s[0] > 0
    assert G.unit_scores(us, [0.0] * 4, page_scores={}, cited=set()) == [0.0] * 4


def test_spread_order_is_van_der_corput():
    assert G.spread_order(8) == [4, 2, 6, 1, 5, 3, 7, 0]
    assert sorted(G.spread_order(13)) == list(range(13))
    assert G.spread_order(13)[0] != 0


def test_choose_takes_the_best_units_that_fit_then_cuts_the_next_best_to_what_is_left():
    text = "x" * 1000
    us = [G.Unit(0, 100, None, ""), G.Unit(100, 600, None, ""), G.Unit(600, 700, None, ""),
          G.Unit(700, 1000, None, "")]
    scores = [0.9, 0.8, 0.7, 0.0]
    picked, window = G.choose(text, us, scores, 450)
    # the second unit does not fit whole: the next one that fits is taken, and the
    # second is then cut to the 250 characters left, so the share is filled (VA-05)
    assert picked == [0, 1, 2] and window == (100, 350)
    passages = G.merge(us, picked, scores, window)
    assert [(p.start, p.end, p.numbers) for p in passages] == [(0, 350, (1, 2)),
                                                                (600, 700, (3,))]


def test_choose_cuts_the_last_unit_at_a_paragraph_break():
    text = "a" * 300 + "\n\n" + "b" * 300 + "\n\n" + "c" * 396
    us = [G.Unit(0, 302, None, ""), G.Unit(302, 1000, None, "")]
    picked, window = G.choose(text, us, [0.9, 0.5], 900)
    assert picked == [0, 1] and window == (302, 604)


def test_choose_spreads_when_nothing_scores_and_never_starts_at_the_top():
    text = "y" * 8000
    us = [G.Unit(i * 1000, i * 1000 + 1000, None, "") for i in range(8)]
    picked, window = G.choose(text, us, [0.0] * 8, 2500)
    # units 4 and 2 in spread order, then the next one, 6, cut to what is left
    assert picked == [2, 4, 6] and window == (6000, 6500)
    assert 0 not in picked


def test_equal_scores_are_broken_across_the_document_not_by_position():
    text = "t" * 8000
    us = [G.Unit(i * 1000, i * 1000 + 1000, i + 1, "") for i in range(8)]
    picked, window = G.choose(text, us, [0.5] * 8, 2000)
    # a tie is broken in spread order, so the opening page does not win it (VA-09)
    assert picked == [2, 4] and window is None


def test_choose_counts_each_units_header_against_the_share():
    text = "z" * 2000
    us = [G.Unit(0, 1000, None, ""), G.Unit(1000, 2000, None, "")]
    picked, window = G.choose(text, us, [0.9, 0.8], 1010, cost=[20, 20])
    # 1,000 characters and a 20-character header do not fit in 1,010
    assert picked == [0] and window == (0, 990)


def test_choose_trims_the_best_unit_when_one_scores():
    text = "a" * 5000 + "\n\n" + "b" * 5000
    us = [G.Unit(0, 3000, None, ""), G.Unit(3000, 10002, None, "")]
    picked, window = G.choose(text, us, [0.0, 0.4], 2500)
    assert picked == [1] and window == (3000, 5002)


def test_choose_trims_the_middle_unit_when_none_scores():
    text = "q" * 30_000
    us = [G.Unit(i * 10_000, i * 10_000 + 10_000, None, "") for i in range(3)]
    picked, window = G.choose(text, us, [0.0, 0.0, 0.0], 1000)
    assert picked == [1]
    start, end = window
    assert start > 0 and 10_000 <= start < end <= 20_000 and end - start <= 1000


def test_merge_joins_adjacent_units_and_numbers_passages_from_one():
    text = "p" * 500
    us = [G.Unit(i * 100, i * 100 + 100, None, "") for i in range(5)]
    passages = G.merge(us, [1, 2, 4], [0.1, 0.5, 0.3, 0.0, 0.2])
    assert [(p.start, p.end, p.numbers) for p in passages] == [(100, 300, (2, 3)),
                                                                (400, 500, (5,))]
    assert passages[0].score == 0.5
    assert G.passage_header(passages[0]) == "[passages 2–3]"
    assert G.passage_header(passages[1]) == "[passage 5]"
    paged = G.merge([G.Unit(0, 10, 84, ""), G.Unit(10, 20, 85, ""), G.Unit(20, 30, 88, "")],
                    [0, 1, 2], [1, 1, 1])
    assert G.passage_header(paged[0]) == "[pp. 84–88]"
    assert G.passage_header(G.merge([G.Unit(0, 5, 3, "Balance Sheet")], [0], [1])[0]) \
        == "[sheet Balance Sheet]"
    assert G.passages_text("abcdefghij", [G.Passage(0, 3, (7,), (), (1,), 1.0)]) \
        == "[page 7]\nabc"


# ------------------------------------------------------------------- facts

def _fact(**kw):
    base = {"item": "Revenue", "value": "4,210", "unit": "Cr", "period": "FY2025",
            "quote": "Revenue was 4,210", "source": "annual_report:FY2025"}
    return {**base, **kw}


def test_fact_line_names_the_page_sheet_or_passage():
    assert G.fact_line(_fact()) == '- [annual_report:FY2025] Revenue: 4,210 Cr — "Revenue was 4,210"'
    assert G.fact_line(_fact(page=84)).startswith("- [annual_report:FY2025 p. 84]")
    assert G.fact_line(_fact(page=2, page_label="Balance Sheet")).startswith(
        "- [annual_report:FY2025 sheet Balance Sheet]")
    assert G.fact_line(_fact(passage=13)).startswith("- [annual_report:FY2025 passage 13]")
    assert G.fact_chars(_fact()) == len(G.fact_line(_fact())) + 1


def test_quote_form_is_the_genai_one():
    from cam.services.genai import agents
    for text in ("  Revenue “grew” – to 4,210  ", "A’s  B—C"):
        assert G.quote_form(text) == agents._quote_form(text)


def test_one_quote_serving_two_sections_is_kept_for_both():
    a = _fact(section_code="p2_financial_analysis")
    b = _fact(section_code="p1_executive_summary")
    assert G.dedupe_facts([a, b], per_section=True) == [a, b]
    assert G.dedupe_facts([a, b], per_section=False) == [a]


def test_two_values_from_one_row_are_both_kept():
    row = "Revenue 4,210 3,880"
    fy25 = _fact(value="4,210", period="FY2025", quote=row)
    fy24 = _fact(value="3,880", period="FY2024", quote=row)
    again = _fact(value="4,210", period="FY2025", quote=" revenue  4,210 3,880")
    assert G.dedupe_facts([fy25, fy24, again], per_section=False) == [fy25, fy24]


def test_cap_facts_keeps_the_most_relevant_and_counts_the_rest():
    facts = [_fact(item=f"Headcount {i}", quote=f"staff numbered {i}") for i in range(5)]
    facts.insert(2, _fact(item="Gearing", quote="gearing stood at 2.1x"))
    q = G.names_query(["Gearing"])
    kept, left_out = G.cap_facts(facts, 3, 10_000, q)
    assert left_out == 3 and facts[2] in kept and len(kept) == 3
    assert kept == [f for f in facts if f in kept]          # input order kept
    assert G.cap_facts(facts, 50, 10_000, q) == (facts, 0)


# ------------------------------------------------------------ water-filling

def test_water_fill_follows_the_prototype():
    assert G.water_fill([10_000, 50_000, 900_000, 2_000_000], 200_000) == [
        10_000, 50_000, 70_000, 70_000]
    assert G.water_fill([150_000, 60_000], 200_000) == [140_000, 60_000]
    assert G.water_fill([0, 5], 3) == [0, 3]


# ----------------------------------------------------------------- the plan

def _doc(key, text, *, reading=None, page_map=None, kind="document"):
    return G.Item(key=key, kind=kind, label=f"annual_report:{key}", doctype_code="annual_report",
                  text=text, page_map=page_map or [], reading=reading)


def test_everything_that_fits_goes_whole_with_no_facts():
    # ruling G-06's case: 19 outputs of 5,000, a 20,000 term sheet and an 80,000
    # model at a 200,000 budget all fit, so every one goes whole
    items = [_doc(f"dep{i}", "d" * 5000, kind="section_output") for i in range(19)]
    items += [_doc("ts", "t" * 20_000), _doc("fm", "m" * 80_000,
                                            reading=_view("complete", facts=[_fact(doc_id="fm")]))]
    plan = G.plan_call(items, budget=200_000, max_facts=120, query=G.names_query(["x"]))
    assert all(ip.mode == "whole" for ip in plan.items)
    assert plan.facts == [] and plan.facts_chars == 0
    assert [G.item_text(i, ip) for i, ip in zip(items, plan.items)] == [i.text for i in items]


def _view(status, *, facts=None, page_scores=None, unread=None, parts=2):
    return G.ReadingView(status=status, set_id="s1", parts=parts, read=[], unread=unread or [],
                         facts=facts or [], page_scores=page_scores or {}, offline=False,
                         job_ids=["j1"])


def test_a_long_document_gets_its_facts_then_its_most_relevant_pages():
    topics = {84: "Consolidated statement of profit and loss. Revenue from operations 4,210.5; "
                  "EBITDA 612.3; EBITDA margin 14.5%; net profit 262.0.",
              101: "Note 18 Borrowings. Term loans 1,200.0 secured by a first charge."}
    text, pmap = _report(120, topics)
    fact = _fact(doc_id="ar", page=101, quote="Term loans 1,200.0")
    reading = _view("complete", facts=[fact], page_scores={88: 0.9})
    small = _doc("ts", "t" * 10_000)
    items = [_doc("ar", text, reading=reading, page_map=pmap), small]
    q = G.section_query(title="Financial Analysis", metric_names=["Revenue", "EBITDA"],
                        prompt_text="")
    plan = G.plan_call(items, budget=40_000, max_facts=120, query=q)
    ar, ts = plan.items
    assert ts.mode == "whole"
    assert ar.mode == "parts" and plan.facts == [fact]
    pages = [p for passage in ar.passages for p in passage.pages]
    # the cited page, then the page the reading scored, then BM25's page
    assert {101, 88, 84} <= set(pages)
    assert ar.page_scores_used == 1
    assert ar.sent_chars <= ar.share
    assert ar.share + ts.share + plan.facts_chars <= 40_000
    sent = G.item_text(items[0], ar)
    assert "[page 101]" in sent and sent.index("[page 84]") < sent.index("[page 101]")


def test_a_document_with_no_reading_is_sent_as_passages_and_its_unsent_pages_named():
    text, pmap = _report(60, {30: "Revenue from operations 4,210.5 for the year."})
    items = [_doc("ar", text, page_map=pmap, reading=_view("none"))]
    q = G.names_query(["Revenue"])
    plan = G.plan_call(items, budget=30_000, max_facts=120, query=q)
    ip = plan.items[0]
    assert ip.mode == "passages" and plan.facts == []
    assert any(30 in p.pages for p in ip.passages)
    assert ip.unread and all(u["reason"] == "no_reading" for u in ip.unread)
    assert ip.unread[0]["pages"].startswith("pp. 1–")
    assert ip.unread[0]["words"] == "it was not read in full for this call"


def test_the_fixed_point_counts_facts_before_sharing_the_budget():
    facts = [_fact(doc_id="big", item=f"Item {i}", quote=f"quote {i} " + "q" * 150)
             for i in range(60)]
    big = _doc("big", "b" * 300_000, reading=_view("complete", facts=facts))
    mid = _doc("mid", "m" * 70_000)
    plan = G.plan_call([big, mid], budget=150_000, max_facts=120,
                       query=G.names_query(["item"]))
    assert len(plan.facts) == 60 and plan.facts_chars > 0
    big_plan, mid_plan = plan.items
    # with the facts counted first, the middle document no longer fits whole
    assert mid_plan.mode == "passages"
    assert big_plan.share + mid_plan.share + plan.facts_chars <= 150_000


def test_a_rac_item_that_does_not_fit_is_water_filled():
    rac = G.Item(key="rac", kind="rac", label="Risk acceptance criteria", doctype_code="rac_criteria",
                 text="criterion line\n" * 20_000)
    doc = _doc("d", "d" * 50_000)
    plan = G.plan_call([rac, doc], budget=100_000, max_facts=120, query=G.names_query(["x"]))
    rac_plan, doc_plan = plan.items
    assert doc_plan.mode == "whole" and rac_plan.mode == "passages"
    assert rac_plan.share == 50_000 and rac_plan.unread == []


def test_reading_needs_ignores_dependency_outputs_and_fitting_documents():
    assert G.reading_needs({"a": 50_000, "b": 60_000}, [20_000], budget=200_000,
                           max_facts=120) == set()
    assert G.reading_needs({"a": 50_000, "b": 900_000}, [20_000], budget=200_000,
                           max_facts=120) == {"b"}


# ------------------------------------------------------------------- parts

def test_part_count():
    assert G.part_count(900_000, 200_000) == 6
    assert G.part_count(200_000, 200_000) == 1
    assert G.part_count(200_001, 200_000) == 2


@pytest.mark.parametrize("length,pages,part_chars", [
    (900_000, 300, 200_000), (205_000, 70, 200_000), (450_000, 0, 100_000),
    (120_000, 40, 20_000)])
def test_parts_cover_every_character_with_overlap(length, pages, part_chars):
    if pages:
        text, pmap = _report(pages, page_len=length // pages)
    else:
        text = ("A sentence about the borrower. " * 40 + "\n") * (length // 1240)
        pmap = []
    count = G.part_count(len(text), part_chars)
    ranges = [G.part_range(text, pmap, part_chars, k, count) for k in range(1, count + 1)]
    assert ranges[0][0] == 0 and ranges[-1][1] == len(text)
    for (a, b), (c, d) in zip(ranges, ranges[1:]):
        assert c < b and b - c >= G.PART_OVERLAP_CHARS
    assert all(b - a <= part_chars for a, b in ranges)
    # a part's start moves back at most 400 characters to a line start
    for k in range(2, count + 1):
        start = ranges[k - 1][0]
        assert start == 0 or text[start - 1] == "\n" or start >= ranges[k - 2][1] - 2_400


def test_a_text_with_no_line_break_is_still_cut_in_parts():
    text = "\n".join(["line"] * 200) + "x" * 300_000
    count = G.part_count(len(text), 200_000)
    ranges = [G.part_range(text, [], 200_000, k, count) for k in range(1, count + 1)]
    assert ranges[0][0] == 0 and ranges[-1][1] == len(text)
    assert all(b - a <= 200_000 for a, b in ranges)


def test_split_range_halves_with_overlap():
    text, pmap = _report(80)
    start, end = 1000, 150_000
    (a, b), (c, d) = G.split_range(text, pmap, start, end)
    assert a == start and d == end and c < b and b - c >= G.PART_OVERLAP_CHARS
    assert abs((b - a) - (d - c)) < 0.3 * (end - start)


def test_marks_put_the_page_that_holds_the_start_at_offset_zero():
    text = "a" * 100 + "b" * 100 + "c" * 100
    pmap = [{"n": 1, "label": "", "char_start": 0}, {"n": 2, "label": "", "char_start": 100},
            {"n": 3, "label": "", "char_start": 200}]
    assert G.marks(text, pmap, 150, 300) == [
        {"kind": "page", "n": 2, "label": "", "offset": 0},
        {"kind": "page", "n": 3, "label": "", "offset": 50}]
    plain = G.marks("w" * 9000, [], 5000, 9000)
    assert plain[0] == {"kind": "passage", "n": 2, "offset": 0}
    assert plain[1] == {"kind": "passage", "n": 3, "offset": 3000}


def test_pages_in():
    pmap = [{"n": 1, "label": "", "char_start": 0}, {"n": 2, "label": "", "char_start": 100},
            {"n": 3, "label": "", "char_start": 200}]
    assert G.pages_in(pmap, 300, 150, 250) == [2, 3]
    assert G.pages_in([], 300, 0, 300) == []


def test_reading_call_sizes():
    assert G.sections_per_call(8192, 12) == 5
    assert G.solo_limit(8192) == 70
    assert G.sections_per_call(64, 80) == 1


# ------------------------------------------------------------- reading view

def _job(job_id, part, *, status="complete", set_id="s1", created="2026-11-10T10:00:00",
         codes=("fa",), gaps=None, facts=None, answered=None, sha="sha-a", parts=2,
         page_scores=None, rng=None):
    rng = rng or ([0, 600] if part == 1 else [400, 1000])
    return {"job_id": job_id, "doc_id": "d1", "status": status, "updated_at": created,
            "facts": facts or [],
            "grounding": {"set_id": set_id, "doc_id": "d1", "part": part, "parts": parts,
                          "part_chars": 600, "doc_sha256": sha, "created_at": created,
                          "sections": [{"section_code": c} for c in codes],
                          "range": rng,
                          "answered": answered if answered is not None
                          else ([[rng[0], rng[1], list(codes)]] if status == "complete" else []),
                          "gaps": gaps or [], "page_scores": page_scores or {},
                          "calls": 1, "offline": False}}


def _rv(jobs, **kw):
    args = {"section_code": "fa", "sha256": "sha-a", "can_wait": True, "text_len": 1000,
            "page_map": [], "text": "t" * 1000}
    return G.reading_view(jobs, **{**args, **kw})


def test_a_complete_set_reads_complete_with_its_facts_and_scores():
    f1 = {**_fact(quote="q one"), "section_code": "fa", "page": 2}
    view = _rv([_job("a", 1, facts=[f1], page_scores={"fa": {"2": 0.7}}), _job("b", 2)])
    assert view.status == "complete" and view.unread == [] and view.facts == [f1]
    assert view.page_scores == {2: 0.7} and view.read == [(0, 1000)]
    assert view.job_ids == ["a", "b"]


def test_the_newest_complete_set_wins_over_a_newer_pending_one():
    old = [_job("a", 1), _job("b", 2)]
    new = [_job("c", 1, set_id="s2", status="queued", created="2026-11-10T11:00:00"),
           _job("d", 2, set_id="s2", status="queued", created="2026-11-10T11:00:00")]
    view = _rv(old + new)
    assert view.status == "complete" and view.set_id == "s1"


def test_a_reread_is_merged_per_part():
    gap = {"start": 400, "end": 1000, "codes": None, "reason": "part_failed",
           "upstream": "connection"}
    first = _job("b", 2, gaps=[gap], answered=[])
    reread = _job("b2", 2, created="2026-11-10T10:30:00")
    view = _rv([_job("a", 1), first])
    assert view.status == "partial"
    assert view.unread[0]["reason"] == "part_failed"
    assert "could not be reached" in view.unread[0]["words"]
    view = _rv([_job("a", 1), first, reread])
    assert view.status == "complete" and view.unread == []


def test_another_extract_reads_as_none():
    assert _rv([_job("a", 1), _job("b", 2)], sha256="sha-b").status == "none"


def test_a_pending_set_reads_as_partial_when_the_caller_cannot_wait():
    jobs = [_job("a", 1), _job("b", 2, status="running")]
    assert _rv(jobs).status == "pending"
    view = _rv(jobs, can_wait=False)
    assert view.status == "partial"
    assert view.unread[0]["reason"] == "reading_pending"


def test_a_job_the_cancel_skipped_is_unread_as_cancelled():
    view = _rv([_job("a", 1), _job("b", 2, status="skipped", answered=[])])
    assert view.status == "partial" and view.unread[0]["reason"] == "run_cancelled"


# ------------------------------------------------------------------- speed

def test_two_million_characters_plan_in_under_three_seconds():
    text, pmap = _report(650, {500: "Revenue from operations 4,210.5; EBITDA 612.3."},
                         page_len=3070)
    q = G.section_query(title="Financial Analysis", metric_names=["Revenue", "EBITDA"],
                        prompt_text="Present revenue and EBITDA.")
    for page_map in (pmap, []):
        t0 = time.process_time()
        us = G.units(text, page_map)
        scores = G.builtin_scores(text, us, q)
        picked, window = G.choose(text, us, G.unit_scores(us, scores, page_scores={},
                                                          cited=set()), 100_000)
        G.merge(us, picked, scores, window)
        count = G.part_count(len(text), 200_000)
        for k in range(1, count + 1):
            G.part_range(text, page_map, 200_000, k, count)
        assert time.process_time() - t0 < 3.0
        assert len(text) >= 1_990_000


# ------------------------------------------- the query probe (spec 4, 10.4)

_TOPICS = {
    "chairman": "Chairman's statement. Dear shareholders, it gives me pleasure to present the "
                "annual report of Example Fabrikam Holdings for the year. Our people, our "
                "customers and our communities remained at the heart of what we do.",
    "business": "Business overview. Fabrikam manufactures flat steel products at two plants and "
                "sells to automotive, construction and appliance customers. Products include hot "
                "rolled coil, cold rolled coil and galvanised sheet. Market share in the domestic "
                "flat products market is about 14 percent, with exports to 12 countries.",
    "governance": "Board of directors and management team. The board has nine directors, five "
                  "of them independent. Test Person, managing director, has 22 years of "
                  "experience in the steel industry. The chief financial officer joined in 2019. "
                  "Key management personnel and succession planning are reviewed by the board.",
    "income": "Consolidated statement of profit and loss. Revenue from operations 4,210.5; "
              "EBITDA 612.3; EBITDA margin 14.5%; finance costs 118.2; depreciation 140.0; "
              "profit before tax 354.1; net profit 262.0 for FY2025 against 3,880.0 revenue in "
              "FY2024.",
    "balance": "Consolidated balance sheet. Total debt 1,950.0; net debt 1,620.4; tangible net "
               "worth 2,310.9; current assets 1,480.2; current liabilities 1,105.7; current ratio "
               "1.34x; gearing 0.84x; inventories 610.0; trade receivables 520.3.",
    "cashflow": "Consolidated cash flow statement. Cash flow from operations 488.6; capital "
                "expenditure 301.2; free cash flow 187.4; interest paid 112.9; debt service "
                "cover ratio 1.62x; dividends paid 40.0.",
    "borrowings": "Note 18 Borrowings. Term loans from banks 1,200.0 secured by a first charge on "
                  "fixed assets of the Plant II; working capital facilities 650.0 secured by "
                  "hypothecation of inventories and receivables; repayment in 20 quarterly "
                  "instalments; interest at benchmark plus 2.25 percent.",
    "industry": "Industry outlook. Domestic steel demand grew 7 percent, driven by infrastructure "
                "and automotive demand; capacity additions and import pressure weigh on prices; "
                "coking coal and iron ore costs remain volatile; the sector outlook is stable.",
    "risk": "Principal risks. Raw material price volatility, foreign exchange exposure on "
            "imported coal, customer concentration with the top five customers at 38 percent of "
            "revenue, and environmental compliance for emissions.",
    "esg": "Sustainability report. Scope 1 emissions fell 6 percent; water recycling at 82 "
           "percent; lost time injury frequency rate of 0.21; the company's ESG rating is BBB.",
}
# deep pages for what matters; the opening pages are the chairman's letter
_LAYOUT = {"chairman": [1, 2], "business": [14, 15], "governance": [40, 41], "risk": [52],
           "esg": [60, 61], "industry": [66], "income": [84], "balance": [86],
           "cashflow": [88], "borrowings": [101]}
_SECTIONS = {
    "Financial Analysis": (
        "Write the Financial Analysis for {{borrower_name}}. Present revenue, EBITDA, EBITDA "
        "margin, net profit, total debt, net debt to EBITDA and interest cover for the last "
        "three audited years, and comment on the trend and any variance above 10%.",
        ["Revenue", "EBITDA", "EBITDA margin", "Net profit", "Total debt", "Interest cover"],
        {"income", "balance"}),
    "Liquidity and Cash Flow": (
        "Assess liquidity: cash flow from operations, capital expenditure, free cash flow, "
        "working capital and the debt service cover ratio. State any shortfall.",
        ["DSCR", "Current ratio"], {"cashflow"}),
    "Business Description": (
        "Describe the business of {{borrower_name}}: products, plants, customers, markets, "
        "market share and exports. Keep to three paragraphs.", [], {"business"}),
    "Management and Governance": (
        "Describe the board, the independent directors, the managing director and key "
        "management personnel, their experience and succession planning.", [], {"governance"}),
    "Security and Facilities": (
        "Summarise the existing borrowings and facilities, the security offered (charge, "
        "hypothecation, collateral), repayment terms and pricing.", [], {"borrowings"}),
    "Industry Overview": (
        "Comment on the {{industry_name}} industry: demand, capacity, imports, raw material "
        "costs, prices and the sector outlook.", [], {"industry"}),
    "Key Risks and Mitigants": (
        "List the key risks and mitigants: raw materials, foreign exchange, customer "
        "concentration and environmental compliance.", [], {"risk"}),
    "ESG Assessment": (
        "Assess environmental, social and governance factors: emissions, water, safety and "
        "the ESG rating.", [], {"esg"}),
}
_CONTENTS = "Contents\n" + "\n".join(f"{t} .......... {n}" for t, n in [
    ("Chairman's statement", 1), ("Business overview", 14),
    ("Board of directors and management", 40), ("Principal risks and risk management", 52),
    ("Sustainability and ESG report", 60), ("Industry outlook", 66),
    ("Financial analysis and review", 80), ("Financial statements", 84),
    ("Liquidity and cash flow", 88), ("Security, borrowings and facilities", 101),
    ("Governance report", 110), ("Key risks and mitigants", 115)]) + "\n"


def _ranked_pages(text: str, page_map: list[dict], title: str, prompt: str,
                  metrics: list[str]) -> list[int]:
    """The pages of the units, best first, as the section's query ranks them."""
    query = G.section_query(title=title, metric_names=metrics, prompt_text=prompt)
    us = G.units(text, page_map)
    scores = G.builtin_scores(text, us, query)
    order = sorted(range(len(us)), key=lambda i: (-scores[i], i))
    return [us[i].page for i in order]


@pytest.mark.parametrize("with_contents", [False, True])
def test_the_eight_common_sections_find_their_own_pages(with_contents):
    """Each section's own topic page ranks first in a 120-page report whose
    opening pages are a chairman's letter. A contents page that names every
    topic never outranks it; it can rank just after a topic that only one or
    two pages hold, where it costs a short page of the share."""
    topics = {n: _TOPICS[t] for t, pages in _LAYOUT.items() for n in pages}
    text, page_map = _report(120, topics)
    if with_contents:
        # page 3 becomes a contents page that names every topic
        start, end = page_map[2]["char_start"], page_map[3]["char_start"]
        text = text[:start] + _CONTENTS + text[end:]
        for entry in page_map[3:]:
            entry["char_start"] += len(_CONTENTS) - (end - start)
    for title, (prompt, metrics, wanted) in _SECTIONS.items():
        ranked = _ranked_pages(text, page_map, title, prompt, metrics)
        pages = set().union(*(set(_LAYOUT[t]) for t in wanted))
        assert ranked[0] in pages, (title, ranked[:5])


# ------------------------------------------------ fixes after the verification

def _paragraphs(chars: int, tag: str) -> str:
    """A plain document of paragraphs, `tag` making two of them differ."""
    paras, total = [f"Placeholder note {tag}."], 0
    while total < chars:
        paras.append(FILL * 3)
        total += len(paras[-1]) + 2
    return "\n\n".join(paras)[:chars]


def test_passages_and_their_headers_stay_within_the_share():
    # 300 pages of exactly 2,000 characters, every other one on topic: whole pages
    # alone would fill the share to the character, and the headers would not fit
    page = ("Revenue from operations rose in the year. " * 50)[:1_999] + "\n"
    other = ("The board met four times in the year. " * 60)[:1_999] + "\n"
    text = "".join(page if n % 2 else other for n in range(300))
    pmap = [{"n": n + 1, "label": "", "char_start": n * 2_000} for n in range(300)]
    items = [_doc("ar", text, page_map=pmap, reading=_view("complete"))]
    plan = G.plan_call(items, budget=200_000, max_facts=120, query=G.names_query(["Revenue"]))
    ip = plan.items[0]
    # the headers and blank lines between passages count against the share (VA-07)
    assert ip.sent_chars == len(G.item_text(items[0], ip)) <= ip.share == 200_000
    assert ip.sent_chars >= ip.share - 3_000


def test_many_short_documents_just_over_the_budget_fill_their_shares():
    items = [_doc(f"d{i}", _paragraphs(5_000, str(i)), reading=_view("complete"))
             for i in range(41)]
    plan = G.plan_call(items, budget=200_000, max_facts=120, query=G.names_query(["Revenue"]))
    room = 200_000 - plan.facts_chars
    sent = sum(ip.sent_chars for ip in plan.items)
    # each document is cut to its share rather than sent as one window (VA-05)
    assert sent <= room
    assert sent >= 0.95 * room
    assert sum(ip.share for ip in plan.items) <= room


def test_what_one_share_leaves_goes_to_the_documents_still_cut():
    # pages of 2,991 characters with no break: the last one that does not fit is
    # cut, and what a share still leaves goes to the other long document
    text_a = "".join("p" * 2_990 + "\n" for _ in range(10))
    map_a = [{"n": i + 1, "label": "", "char_start": i * 2_991} for i in range(10)]
    a = _doc("a", text_a, page_map=map_a, reading=_view("complete"))
    b = _doc("b", _paragraphs(60_000, "b"), reading=_view("complete"))
    plan = G.plan_call([a, b], budget=20_000, max_facts=120, query=G.names_query(["x"]))
    sent = sum(ip.sent_chars for ip in plan.items)
    assert sent <= 20_000 - plan.facts_chars
    assert sent >= 20_000 - plan.facts_chars - 2 * G.MIN_LEFT_CHARS


def test_reading_needs_plans_only_documents_long_before_the_facts_are_counted():
    sizes = {"a": 3_000, "b": 4_000, "c": 5_000, **{f"d{i}": 30_000 for i in range(9)}}
    # the three short ones go whole once the long ones are read (VA-10)
    assert G.reading_needs(sizes, [], budget=60_000, max_facts=120) == {
        f"d{i}" for i in range(9)}


def test_part_count_holds_a_part_no_longer_than_its_overlap():
    assert G.part_count(1_000, 1_500) == 1
    for part_chars in (2_500, 2_000, 1_500):
        assert G.part_count(5_000, part_chars) >= 5_000 // part_chars


def test_too_long_words_say_split_only_when_the_part_was_split():
    assert G.reason_words("prompt_too_long") == "it is too long for the model even when split"
    assert G.reason_words("prompt_too_long", split=False) == "it is too long for the model"
    assert G.reason_words("prompt_truncated", split=False) == \
        "the model's server read only part of it"


def test_unread_stretches_of_one_reason_read_as_one_locator():
    text, pmap = _report(20)
    at = {e["n"]: e["char_start"] for e in pmap}
    unread = [{"start": at[3], "end": at[5], "reason": "part_failed", "words": "w"},
              {"start": at[6], "end": at[8], "reason": "part_failed", "words": "w"},
              {"start": at[10], "end": at[11], "reason": "no_reading", "words": "v"}]
    grouped = G.group_unread(text, pmap, unread)
    assert [(g["pages"], g["reason"], g["words"]) for g in grouped] == [
        ("pp. 3–4, 6–7", "part_failed", "w"), ("p. 10", "no_reading", "v")]


def test_template_wording_is_not_a_query_word():
    q = G.section_query(
        title="Credit Structure", metric_names=[],
        prompt_text="You are drafting the Credit Structure section of a CREDIT APPLICATION - "
                    "FULL REVIEW. PART II. Emit exactly the template rows the renderer prints. "
                    "Set out the facility tenor and repayment.")
    for word in ("application", "full", "review", "part", "ii", "emit", "exactly",
                 "template", "renderer", "row", "print"):
        assert word not in q.weights, word
    assert q.weights["credit"] == 3.0 and q.weights["structure"] == 3.0
    assert {"facility", "tenor", "repayment"} <= set(q.weights)
