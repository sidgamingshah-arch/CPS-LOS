"""Words → line items, shared by the native-PDF and OCR paths.

Both the native text layer (PyMuPDF words) and the scanned path (OCR words) produce the
same thing: positioned words with a normalized bounding box. This module groups them into
rows, separates label / note-ref / value columns, and emits ``LineItem``s whose
``ExtractedValue.provenance`` carries the page + normalized bbox — so click-to-source works
identically whether the value came from a text layer or from OCR. Values are read here
(deterministically); semantic mapping to canonical concepts happens later.

Two layouts are handled. Most statement faces are *two-column comparatives* (current / prior,
optionally × consolidated / standalone). A statement of changes in equity is a *matrix*: its
columns are equity components (share capital, share premium, each reserve, retained profits,
total, non-controlling interests, total equity) and its rows are movements. Reading a matrix
with the two-column reconstruction produces nonsense — the columns are attributed to periods
that do not exist and the movement date is read as a value — so it gets its own path
(``_detect_matrix`` … ``_matrix_items``) that names every column from the header band.
"""
from __future__ import annotations

import json
import bisect
import re
import statistics
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from itertools import pairwise

from app.core.models.confidence import ConfidenceVector
from app.core.models.enums import Basis, LineRole, ValueSource
from app.core.models.geometry import BBox, Provenance
from app.core.models.line_item import ExtractedValue, LineItem, NoteRef, UnitContext
# The two block MODELS. They live under `schemas.ontology` only because that is where the module
# still is; they are the very classes `LineItemSet.scope_selection` / `.normalisation` are typed
# with, so this is the line-item set's own declaration being validated, not an ontology's.
from app.schemas.ontology import Normalisation, ScopeSelection
from app.services import page_spread
from app.services.han import to_simplified
from app.services.line_item_config import SEED as _LINE_ITEM_SEED
# The section vocabulary is a property of how statements are PRINTED, not of any ontology, so
# reading a banner here uses the same function mapping does rather than a second copy of it.
from app.services.mapping import (
    HEADING_ROW_SECTIONS,
    normalize_label,
    numbered_face_heading,
    section_of_banner,
    section_of_banner_only,
)

# The five sections a balance sheet prints, and the whole of them. Used to refuse a data-less row
# that names one of the OTHER statements' sections as this statement's banner.
_BALANCE_SHEET_SECTIONS = frozenset({
    "non_current_assets", "current_assets", "non_current_liabilities", "current_liabilities",
    "equity",
})

_NUM = re.compile(r"^\(?-?[\d,]*\.?\d+\)?$")
# A 10-K FIGURE MAY PRINT ITS DOLLAR SIGN TIGHT AGAINST IT: "$169,998", "$(12,829)", "($1,216)".
# BlackRock's 2025 statements do, on every total and first row, and the sign made the figure no
# number: "Total assets $169,998 $138,615" was a caption with no figures, folded onto the rows
# under it ("Total assets $169,998 $138,615 Liabilities Accrued compensation and benefits $"), and
# total assets were read as the 3,830 of accrued compensation. The sign comes off a token shaped
# that way and nothing else; an amount written INTO a caption — "$0.01 par value", "of $1,692 and
# $1,553 at December 31" — is kept in it by the tests that keep any number there
# (`_number_inside_the_caption`, `_words_follow_in_the_cell`). Read on a 10-K only (`_US_10K_ROWS`),
# where it was measured; an HKEX report prints its dollar as "HK$".
_DOLLAR_SET_TIGHT = re.compile(r"^(\(?)\$(?=\(?-?[\d.])")
_NOTE = re.compile(r"^note[s]?\.?$", re.IGNORECASE)
# A column header for the note-reference column (English + Chinese). Real statements print it
# once at the top; the cells beneath it hold bare note numbers, not monetary values.
_NOTE_HDR = re.compile(r"^(notes?|附註|附注)$", re.IGNORECASE)


# The shape of a printed note reference: a small integer, optionally with the sub-note letter the
# filing prints beside it ("16(b)", "8a"), and optionally carrying the separator that followed it
# because a row can cite several ("14, 16(b)"). Deliberately NOT "anything numeric": a monetary
# amount carries thousands separators, a decimal part or accounting parentheses, and reading one as
# a note reference DELETES a reported figure — see :func:`_scan_row`.
# A note reference token is a bare 1-2 digit note number, optionally with a suffix like "(b)".
# Three-digit bare numbers are far more likely to be real amounts on note detail rows, and the
# broad 1-3 digit form was swallowing them before the row could reach the value parser.
_NOTE_REF_TOKEN = re.compile(r"^\d{1,2}(?:\s*\([a-z]{1,3}\)|[a-z]{1,2})?[.,;]?$",
                             re.IGNORECASE)
_CHINESE_CHAPTER_NOTE_REF = re.compile(
    r"^[一二三四五六七八九十]{1,3}\s*[、,，.]\s*(?P<no>\d{1,2})[.,;]?$"
)

# How close a word has to sit to the one before it to be the NEXT WORD OF THE SAME CAPTION rather
# than the first word of a cell. A word space at statement type sizes is well under 0.01 of the page
# width and the gap to a note column is upwards of 0.1, so the threshold only has to tell
# "guaranteed notes" from "…            Note 14".
#
# Deliberately not named _CAPTION_GAP: that name is already taken further down this module, for the
# clear air between two COLUMN CAPTIONS (0.03), and a second module-level assignment of it silently
# rebound this one — which is exactly the kind of collision a one-word name invites.
_WORD_GAP = 0.02


def _is_note_ref_token(t: str) -> bool:
    """Is this token shaped like a note reference (and therefore not an amount)?"""
    s = t.strip()
    return bool(s) and bool(_NOTE_REF_TOKEN.match(s) or _CHINESE_CHAPTER_NOTE_REF.match(s))


def _note_ref_value(t: str) -> str | None:
    """Normalize a printed note-reference cell to the note's own subsection identifier.

    THE CHAPTER IS PART OF THE IDENTITY AND WAS BEING DISCARDED. A mainland balance sheet prints
    its 附注 column as 七、9 — chapter seven, note nine — and this returned "9". A CSRC filing
    numbers its notes WITHIN each chapter (七、合并财务报表项目注释 runs 1..80,
    十九、母公司财务报表主要项目注释 restarts at 1), so on 澜起科技 688008 fifteen of forty-eight
    numbers named two different notes and a face citation could not say which it meant. Keeping
    the chapter makes the citation match the note; ``notes_extract.qualified_note_number`` forms
    the same identity on the other side.

    The separator is normalised to 、 so "七 、 9" and "七,9" cite the same note as "七、9" — a
    filing sets the character it likes and the two sides must agree on one spelling.

    NOTHING ABOUT COLUMN DETECTION CHANGES. Every other caller reaches this through
    :func:`_is_note_number`, which only asks whether a token is note-reference SHAPED; what the
    token is WORTH was only ever read here and stored. So a figure cannot start being read as a
    note reference, or a note reference as a figure, because of this.
    """
    s = t.strip().strip(".,;")
    if _NOTE_REF_TOKEN.match(s):
        return s
    match = _CHINESE_CHAPTER_NOTE_REF.match(s)
    if match is None:
        return None
    return re.sub(r"\s*[、,，.]\s*", "\u3001", match.group(0))


def _tight_after(prev: Word, w: Word) -> bool:
    """Is ``w`` printed as the next word of ``prev``'s caption, rather than in a column of its own?"""
    return (w.bbox.x0 - prev.bbox.x1) <= _WORD_GAP


def _is_note_number(t: str) -> bool:
    """A bare 1–2 digit integer — the shape of a note reference (never a formatted amount).

    A row often cites several notes ("14, 16(b)", "8, 13"), so the token carries the separator
    that followed it; it is still a note reference, not an amount.
    """
    return _note_ref_value(t) is not None


def _is_money_like(t: str, fmt=None) -> bool:
    """A numeric token that is NOT a bare note number (has a separator/decimal/sign, or ≥3 digits
    — i.e. a real amount). Used to confirm a leading small integer is a note ref, not a value."""
    return _num(t, fmt) is not None and not _is_note_number(t)


# A FIGURE PRINTED WITHOUT A SEPARATOR OR A DECIMAL PART: "42", "259", "(18)". The shape a small
# amount takes on a statement in millions, and the shape a bare note number takes too.
_PLAIN_INTEGER = re.compile(r"^\(?-?\d+\)?$")
# A nil cell: the dash a statement prints for "nothing this year", including the full-width one a
# bilingual HKEX face sets ("－", BYD Electronic).
_NIL_DASH = re.compile(r"^[-–—−－]{1,2}$")


def _outside_the_note_column(w: Word, note_x: float | None) -> bool:
    """Whether the page HAS a note column (`_detect_note_column`) and this word is not in it.

    Where the column was found, it is the evidence, and a bare integer standing anywhere else is a
    figure. 佳明's cash-flow statement prints its Notes column at x≈0.66 and "Interest received
    30  8,127" with the 30 in the 2026 column at x≈0.79; `_scan_row` took it as note 30 on shape
    alone (8,127 is money-like), and `_resolve_note_column`, handed a reference already read,
    kept it — the current year's interest received was deleted on a page whose note column said
    plainly where the notes were. The same tolerance as the column's own test (0.03)."""
    return note_x is not None and abs((w.bbox.x0 + w.bbox.x1) / 2 - note_x) > 0.03


def _small_figure_beside_its_comparative(cand: str, after: list[Word], fmt=None) -> bool:
    """Whether a leading bare integer is the row's FIRST FIGURE and not its note reference.

    The note fallback (`_scan_row`'s bare-number branch, `_resolve_note_column`'s last clause)
    reads a 1-2 digit integer standing before a real amount as the note: "Revenue  6  45,230".
    A row printing TWO SMALL FIGURES has the same shape. PetroChina's IFRS cash-flow statement
    (RMB millions, no note column on the page) prints "Impairment of other non-current assets
    42  259"; 259 has three digits, so it passed the money-like lookahead, 42 was taken as note
    42, and the current-year figure was deleted — operating cash flow summed to 406,490 against
    a printed 406,532, and the amortisation-and-impairment line read 3,110 against 3,152.

    So the integer is refused as a note when the only CELL after it is a figure of the SAME SHAPE
    — a plain integer, no thousands separator, no decimal part. Two figures of one shape are the
    two columns of one row; a note number beside a formatted amount ("6  45,230") is still a note,
    and so is one before two or more cells ("6  259  300"), where the columns are full without it.
    A NIL DASH IS A CELL: "Impairment of right-of-use assets  7  –  218" (Far East Horizon) and
    "Dividends paid  33  –  (1)" (佳明) print note, nil, comparative, and counting only the figures
    read each as a two-figure row — measured on the corpus, seven of the twelve rows this rule
    first refused were of that kind. A sub-note letter ("16(b)") or a chapter ("七、9") is never a
    figure and is untouched."""
    if not cand.strip().isdigit():
        return False
    cells = [w for w in after if _num(w.text, fmt) is not None or _NIL_DASH.match(w.text.strip())]
    return len(cells) == 1 and bool(_PLAIN_INTEGER.match(cells[0].text.strip()))


# A running-header / statement-title / period-caption label. These carry the entity or the
# statement name + a period date, not a financial line — and the only "number" on them is a
# date fragment (a year or a day-of-month).
_RUNNING_HDR = re.compile(r"annual report|interim report|年報|年度報告|中期報告|年报|年度报告|中期报告",
                          re.IGNORECASE)
_HDR_LABEL = re.compile(
    r"statement of|year ended|for the (year|period)|as at\b|as of\b|period ended|"
    # The notes pages' own running header. It belongs in THIS list rather than with the structural
    # page-chrome test, because `page_chrome` is never handed to services.notes_extract — so for a
    # row that leaked out of a NOTE page the chrome set is empty and only this label test can see
    # it. Still gated (below) on every extracted value being a date fragment, which is exactly the
    # shape of the leak: the label keeps the words and "31"/"2025" go to the value columns.
    r"notes to (the )?financial statements|財務報表附註|财务报表附注|"
    r"截至|止年度|財務狀況|现金流量|現金流量|權益變動|权益变动|全面收益|損益及其他|损益及其他|"
    r"綜合.{0,8}表|综合.{0,8}表|"
    # A MAINLAND FACE'S OWN TWO CHROME LINES. Every CSRC statement is headed by its title
    # (1、合并资产负债表) and then by its column header (项目 附注 2024年12月31日 2023年12月31日),
    # and both land on a figure's baseline: the title keeps "2024" and the column header keeps
    # "2024" and "2023", so each was published as a line item whose amount was a year — swept,
    # on 688008, into bs_ca__other_current_assets on four separate pages. 综合.{0,8}表 above is
    # 综合 and does not reach 合并; the mainland titles are spelled out. Still gated on every
    # value being a date fragment, so 资产负债表日后事项 with real figures keeps them.
    r"项目\s*附注|項目\s*附註|期末余额|期初余额|本期金额|上期金额|"
    # …AND THE SAME COLUMN HEADER ON A STATEMENT WITH NO NOTE-REFERENCE COLUMN, where the whole
    # caption is the one word 项目 ("Item") and "2024"/"2023" go to the value columns. Anchored,
    # because 项目 is a common tail of real captions (递延收益项目, 非经常性损益项目) and only the
    # bare word is a header. 300319 published it twice, once per basis, and the residual sweep put
    # an amount of 2024 into the income statement's catch-all.
    r"^\s*项目\s*$|^\s*項目\s*$|"
    # THE OTHER CSRC CHROME LINE: every mainland face is headed 编制单位：<company name>, which
    # lands on a figure's baseline and keeps the year. No financial caption contains the phrase,
    # and this one is not in `_page_chrome` because the entity name makes each statement's copy of
    # it a different text line at a different depth. 000709 published it as
    # bs_ca__other_current_assets with an amount of 2024.
    r"编制单位|編制單位|编制单位|"
    r"资产负债表|資產負債表|利润表|利潤表|所有者权益变动表|股东权益变动表",
    re.IGNORECASE)


def _chrome_key(text: str) -> str:
    """The page-chrome spelling of a caption — imported from the detector that builds the set, so
    the key a row is tested with and the key the set was keyed on cannot drift apart."""
    from app.services.pdf_extract import _chrome_key as key

    return key(text)


def _is_date_ish(d) -> bool:
    """A value that is really a date fragment: a year (1990–2099) or a day-of-month (1–31),
    with no fractional part (so a real figure like 0.45 or 12,345 never qualifies)."""
    try:
        iv = int(d)
    except (TypeError, ValueError):
        return False
    if iv != d:
        return False
    a = abs(iv)
    return 1 <= a <= 31 or 1990 <= a <= 2099


# The MIXED date form — Arabic numerals under the CJK date suffix: "2023年", "2024年12月31日". A
# bilingual HK/PRC filing heads its comparative columns this way as often as it does in CJK
# numerals, and the suffix is exactly what hid it: "2023年" is not a bare year (the digits are not
# word-final, so `\b(19|20)\d{2}\b` does not match — 年 is a word character) and it is not a CJK
# date either. Read as neither, the column had no heading a date could be parsed from, so which of
# the two columns was the current period fell back to position — a year out on every filing that
# prints the comparative first, which is the mis-load `period_selection` is declared against.
_MIXED_DATE = r"(?:\d{1,4}\s*[年月日])+"
# A period caption written in CJK numerals — "二零二三年" (2023), "二零二二年" (2022) — is how
# HK/PRC filings head their comparative columns. Also the plain Arabic-numeral year, and the mixed
# form above.
# THE ENGLISH MONTH NAMES. ``_MIXED_DATE`` above reads a date written with 年月日 and the branch
# below reads a four-digit year, so "31 December 2024" reduced to "31 December" — a residue, which
# reads as substantive, so an English filing's own date heading was never a period-only label. The
# names are struck as tokens, not as a whole-label pattern, so a caption that merely mentions a
# month ("Dividends declared in December") keeps the rest of itself and is kept.
_EN_MONTH = (r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)"
             r"(?:uary|ruary|ch|il|e|y|ust|tember|ober|ember)?\.?")
# The DAY comes off with the month it belongs to, never on its own: "31 December" has to reduce to
# nothing, and a bare 31 struck anywhere would take the 31 out of "Note 31" and out of any caption
# that happens to carry a small number.
_EN_DATE = (rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_EN_MONTH}\b"
            rf"|\b{_EN_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b")
_PERIOD_TOKEN = re.compile(rf"[〇零一二三四五六七八九十]{{2,6}}年|{_MIXED_DATE}|"
                           rf"{_EN_DATE}|\b(19|20)\d{{2}}\b|\b{_EN_MONTH}\b|"
                           r"[〇零一二三四五六七八九十]{1,2}月|[〇零一二三四五六七八九十]{1,3}日",
                           re.IGNORECASE)


# THE UNITS OR AUDIT-STATUS ANNOTATION a filing prints INSIDE its period caption — "(expressed in
# Hong Kong dollars)", "（以港元列示）", "（以人民幣千元列示）", "RMB'000", "（未經審核）". It decorates
# the caption and says nothing about what the row is, so `_is_period_only_label` has to look past
# it exactly as it looks past the period tokens themselves.
#
# MEASURED ON 佳明集團 2025/26. Its balance sheet is headed 於二零二六年三月三十一日（以港元列示）
# with the years 2026 and 2025 landing in the value columns. Every other part of that caption is a
# period token, so removing them left "以港元列示" — a substantive word — and the header was
# published as a line item whose amounts were two years, swept into
# `bs_ca__other_current_assets` and `bs_cl__other_current_liabilities`. The filing's other heading
# form, 截至…止年度（以港元列示）, was already caught by `_HDR_LABEL`'s 截至/止年度; only the
# balance sheet's 於… form had nothing else to be recognised by.
_UNITS_ANNOTATION = re.compile(
    r"以[^）)]{0,12}列示|expressed\s+in\s+[^)）]{0,40}"
    r"|[’\'`]0{3}|千元|百萬元|百万元|億元|亿元|thousands?|millions?|billions?"
    r"|rmb|hk\$|us\$|人民幣|人民币|港元|港幣|美元"
    r"|未經審核|未经审核|unaudited|audited", re.IGNORECASE)
# The preposition that INTRODUCES a period caption and says nothing else — the CJK counterpart of
# the "as at" / "as of" `_HDR_LABEL` already lists. 於二零二六年三月三十一日 is "as at 31 March
# 2026", and with the date and the units annotation removed a bare 於 was the substantive word that
# kept the heading looking like a caption.
#
# Removed only HERE, where the question is already "is this label nothing BUT a period caption".
# It cannot widen anything on its own: "Balance as at 1 January" still keeps "Balance", and
# "As at 31 December" still keeps "December", because neither 1 nor 31 is a period token.
_PERIOD_PREPOSITION = re.compile(r"^\s*(?:於|于|as\s+at\b|as\s+of\b)", re.IGNORECASE)


def _is_period_only_label(label: str) -> bool:
    """True when the label is nothing but period captions (a column-header row).

    "二零二三年 二零二二年" heads the comparative columns; it is not a line item, whatever
    numbers happen to land on its baseline. Requires that removing the period tokens — and the
    units or audit-status annotation printed with them, see :data:`_UNITS_ANNOTATION` — leaves no
    substantive word, so "Profit for the year ended 2023" is never mistaken for a header.
    """
    if not label or not label.strip():
        return False
    rest = _PERIOD_PREPOSITION.sub(" ", label)
    rest = _PERIOD_TOKEN.sub(" ", rest)
    rest = _UNITS_ANNOTATION.sub(" ", rest)
    rest = re.sub(r"[\s\-–—/、,，.。()（）:：'\u2019\"]+", " ", rest).strip()
    return not rest


# A NOTE'S DATED BALANCE ROW, which reads exactly like a column header once its date is given back.
# f1's right-of-use and intangible notes print "Net carrying amount" over "As at 31 March 2024" and
# "As at 31 March 2025", each with its class amounts; the label is nothing but a period caption,
# so the second row was dropped as a header line and the request never carried the closing year.
# Latin "As at <day> <Month> <year>" only, in a note, and only with a figure that is not a date
# fragment — a header band "As at 31 March 2025  As at 31 March 2024" carries nothing but 31s and
# years.
# A NOTE'S DATED CAPTION AS AN HKEX NOTE PRINTS IT, for the one use of dropping the date's digits
# from the row's figures (below, `if not on_face …`). `_DATED_BALANCE_LABEL` asks for "As at …" and
# nothing after the year, so China SCE's PP&E note — "At 1 January 2023 於二零二三年一月一日", a
# caption with its translation — kept 1 and 2023 as two figures in two columns of their own (notes
# 14, 32 and 34 of hkex_1966_ar). Here: "As at" or "At", one date or two ("At 31 December 2022 and
# 1 January 2023"), and the same caption in another script before or after it. Kept apart from
# `_DATED_BALANCE_LABEL`, which `_dated_balance_with_figures` reads for another purpose.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_ONE_DATE = rf"\d{{1,2}}\s+{_MONTH},?\s+(?:19|20)\d{{2}}"
_NOTE_DATED_CAPTION = re.compile(
    rf"^\s*(?:[^\x00-\x7f][^a-z]*\s+)?(?:balance\s+)?(?:as\s+)?at\s+{_ONE_DATE}"
    rf"(?:\s*(?:,|and|&)\s*(?:as\s+at\s+|at\s+)?{_ONE_DATE})*,?"
    r"(?:\s+[^\x00-\x7f].*)?\s*$", re.I)

_DATED_BALANCE_LABEL = re.compile(
    r"^\s*(?:balance\s+)?as\s+at\s+\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"[a-z]*,?\s+(?:19|20)\d{2}\s*$", re.IGNORECASE)


def _dated_balance_with_figures(label: str, vals: list) -> bool:
    return (bool(_DATED_BALANCE_LABEL.match(label or ""))
            and any(not _is_date_ish(v) for v in vals))


def _is_heading_with_note_only(label: str, vals: list) -> bool:
    """A section heading whose only "value" is a note reference that drifted into the row.

    Statement sections ("EQUITY HOLDERS OF THE PARENT", "NON-CURRENT ASSETS") carry no amount;
    when the sole number on the line is note-sized, it is the note column, not a figure.
    Restricted to labels with no lower-case letters so a real caption keeps its value.
    """
    if not vals or not label:
        return False
    letters = [c for c in label if c.isalpha() and c.isascii()]
    if not letters or any(c.islower() for c in letters):
        return False
    return all(_is_date_ish(v) for v in vals)


def _is_noise_row(label: str, vals: list,
                  steps: tuple[tuple[str, object], ...] = (),
                  signals: tuple[tuple[Basis, str], ...] = (),
                  page_chrome: frozenset[str] = frozenset()) -> bool:
    """A title / running-header / period-caption line that leaked in as a row. Dropped only when
    the label is header-like AND every extracted value is a date fragment — so a genuine line that
    merely mentions a statement name (its value being a real amount) is never removed.

    The caption is normalised with the rulebook's pipeline first, which is what makes the
    DECORATED forms of a column-header row recognisable: "2024 RMB'000" and
    "二零二三年（未經審核）" print a year as their only "value", but the inline unit annotation and
    the audit-status note left them looking like captions, so each was emitted as a line item
    whose amount was a year.
    """
    if _RUNNING_HDR.search(label):
        return True
    # THE FILING'S OWN RUNNING HEADER, whatever it says. The regex above is a word list and a
    # filing whose header is just its own name matches none of it; ``pdf_extract._page_chrome``
    # answers the same question structurally, from the caption being printed at the top of page
    # after page. Unlike every other rule here this one does NOT require the values to be date
    # fragments: a header that landed on a figure's baseline carries that figure, and the figure
    # is exactly what made it publishable as a line item.
    if page_chrome and _chrome_key(label) in page_chrome:
        return True
    # …AND THE SAME HEADER WITH ITS DATE SPLIT OFF. The chrome set is keyed on the whole
    # top-of-page text line ("Notes to Financial Statements 31 July 2025"), but when that header
    # lands on a figure's baseline the row keeps only the words in its LABEL and sends "31" and
    # "2025" to its value columns — so the label's key is a strict PREFIX of the chrome key and the
    # equality test above misses it. Gated on every value being a date fragment, the same
    # condition the rules below already apply, so a genuine caption that merely opens like the
    # header keeps its figures.
    if page_chrome and vals and all(_is_date_ish(v) for v in vals):
        key = _chrome_key(label)
        if key and any(c.startswith(key) for c in page_chrome):
            return True
    norm = apply_pipeline(label, steps)
    if _is_period_only_label(norm or label):
        return True
    # Nothing but annotations: after the declared strips the row has no caption at all, and its
    # only figures are date fragments — a units/period header line, not a financial line.
    if not norm and bool(vals) and all(_is_date_ish(v) for v in vals):
        return True
    if _is_heading_with_note_only(label, vals):
        return True
    if _is_basis_caption_row(label, vals, signals):
        return True
    # THE NOTE COLUMN'S HEADER, split over two lines: "Note" over "No.", the second on the same
    # baseline as the period headers' years. f1's profit and loss face sent "No." with 2025 and
    # 2024 as a line, and the Ind AS residual swept the year 2025 into other operating expenses.
    if bool(vals) and _NOTE_NO_HEADER.match(label) and all(_is_date_ish(v) for v in vals):
        return True
    if bool(vals) and all(_is_date_ish(v) for v in vals) and _is_dated_note_column_header(norm or label):
        return True
    if cut_sentence_figures(label, vals):
        return True
    # A SIGNATORY'S IDENTIFIER UNDER THE FACE. An Indian face is signed on the page, and the
    # signature block prints each director's DIN and the auditor's membership and firm numbers
    # under the value columns: Laurus Labs' standalone balance sheet read "DIN: 01424180" as a row
    # whose current figure was 1,424,180, and the sweep put it in other current liabilities —
    # 1,424,559.26 where the three face rows swept there sum to 379.26 (crore).
    if bool(vals) and _SIGNATORY_ID.match(label):
        return True
    if _signature_block_identifiers(label, vals):
        return True
    return bool(vals) and bool(_HDR_LABEL.search(label)) and all(_is_date_ish(v) for v in vals)


# …AND THE SAME IDENTIFIERS WHEN THE BLOCK'S NAMES AND TITLES ARE READ AS THEIR CAPTION. The
# signature block prints its people in columns, so a line of it is several names and titles at
# once — "Partner Chairman Managing Director Chairman - Audit Committee Membership No." — with the
# membership number under a value column. Measured on Chemplast Sanmar 2024-25: the auditor's
# membership number 203491 and the company secretary's ACS 06248 became rows of the standalone
# balance sheet, and the sweep put both in Other current liabilities (6,248 is most of the 6,280.57
# its prior year failed by). JSW Steel's and IndiGo's blocks print the same shape.
#
# AN AMOUNT IS NOT PRINTED THAT WAY. Every figure the caption carries must be a bare run of four to
# eight digits — no thousands separator, no decimals, no sign — which is how an identifier is
# printed and how no statement prints a figure of a thousand or more.
_SIGNATURE_WORDS = re.compile(
    r"membership\s+no|\bdin\b|\budin\b|firm'?s?\s+registration|\bfrn\b|\bplace\s*:|\bdate\s*:|"
    r"chartered\s+accountants|company\s+secretary|chief\s+(?:financial|executive)\s+officer|"
    r"\bpartner\b|managing\s+director|\bchairman\b|\bchairperson\b", re.IGNORECASE)
_BARE_IDENTIFIER = re.compile(r"^\d{4,8}$")


def _signature_block_identifiers(label: str, vals: list) -> bool:
    return (bool(vals) and bool(_SIGNATURE_WORDS.search(label or ""))
            and all(_BARE_IDENTIFIER.match(str(v).strip()) for v in vals))


_NOTE_NO_HEADER = re.compile(r"^\s*(?:notes?\s*)?no\.?\s*$", re.I)
# THE COLUMN HEADER BAND WITH THE NOTE COLUMN'S TITLE IN IT. An English face heads its columns
# "Notes | December 31, 2024 | December 31, 2023", and when the band is printed over two lines the
# words land on one baseline and the day-and-year on another: PetroChina 2024's statement of
# financial position read "December December Notes" as a row whose current figure was 2024, and the
# sweep put it in Other non-current assets (2,163,931 published against a printed 2,161,907).
# `_is_period_only_label` keeps it, because the note column's title is a substantive word there.
# Here it is not: a caption that is nothing but period words and the note column's title is the
# header, and — as every rule here — only when each of its figures is a date fragment.
_NOTE_COLUMN_TITLE = re.compile(r"\b(?:notes?(?:\s+no\.?)?)\b|附注|附註", re.I)


def _is_dated_note_column_header(label: str) -> bool:
    if not label or not _PERIOD_TOKEN.search(label) or not _NOTE_COLUMN_TITLE.search(label):
        return False
    return _is_period_only_label(_NOTE_COLUMN_TITLE.sub(" ", label))
_SIGNATORY_ID = re.compile(
    r"^\s*(?:DIN|PAN|CIN|M\.?\s*No|Membership\s+No|(?:ICAI\s+)?Firm\s+Registration\s+(?:No|Number)"
    r"|FRN|F\.\s*R\.\s*N)\.?\s*[:：.]?\s*$", re.IGNORECASE)


# A SENTENCE CUT AT A DATE OR A CROSS-REFERENCE IS NOT A ROW. Prose that wraps over a date — "…
# have been fully redeemed on | 30 June 2024", "…the circular of the Company dated | 25 May 2023",
# "At 31 December 2023 and | 1 January 2024" — leaves the sentence as a caption and the date's day
# and year as its "figures"; "…are set out in note | 9" does the same with a note number. Measured:
# BYD Electronic's cash flow footnote "2023 and the circular of the Company dated" current=25 was
# mapped to other financing cash flows and moved the published financing total by 25.
#
# Only the LATIN tail of the caption is read: a bilingual HKEX caption prints its Chinese after it.
_CUT_TAIL = re.compile(
    r"(?:\b(?:and|or|on|dated|of|at|to|from|since|by|before|after|between|until|ended|ending|"
    r"date|dates|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)|[,:])$", re.I)
_CROSS_REF_TAIL = re.compile(r"\b(?:notes?|refer(?:\s+to)?(?:\s+notes?)?)$", re.I)
_NON_LATIN_TAIL = re.compile(r"[^A-Za-z0-9,:)]+$")
# "Level | 1 2 3", "Stage | 1 2 3": a column header's numbering read as a row's figures.
_NUMBERED_HEADER = re.compile(r"^[A-Za-z]+s?$")


def cut_sentence_figures(label: str, vals: list) -> bool:
    """Whether a row is a cut sentence or a header carrying only a date's day and year, a note
    number, or a header's 1, 2, 3 — see `_CUT_TAIL`. Every value must be such a fragment: a
    sentence ending "on" that carries 1,234,567 is not decided here."""
    if not vals or not label:
        return False
    ints = []
    for v in vals:
        try:
            iv = int(v)
        except (TypeError, ValueError):
            return False
        if iv != v or iv < 0:
            return False
        ints.append(iv)
    tail = _NON_LATIN_TAIL.sub("", label.strip()).rstrip()
    if len(ints) >= 2 and ints == list(range(1, len(ints) + 1)) and _NUMBERED_HEADER.match(tail) \
            and tail == label.strip():
        return True
    if len(tail.split()) < 2:
        return False
    if all(_is_date_ish(v) for v in ints) and _CUT_TAIL.search(tail):
        return True
    return all(1 <= v <= 99 for v in ints) and bool(_CROSS_REF_TAIL.search(tail))


@dataclass
class Word:
    text: str
    bbox: BBox   # normalized [0,1] in READING space — what row/column logic uses
    # Where the word actually sits on the rendered page, when that differs from reading space
    # (a page whose text runs sideways — see ``services.pdf_extract._reading_space``). Provenance
    # and therefore click-to-source must use THIS box: the viewer highlights the page as drawn,
    # so a reading-space box would land the highlight in the wrong place.
    page_bbox: BBox | None = None

    @property
    def source_bbox(self) -> BBox:
        return self.page_bbox or self.bbox


def _num(t: str, fmt=None) -> Decimal | None:
    """Parse a token to a MONETARY Decimal. With no ``fmt`` this uses the fast US-format path
    (comma thousands, dot decimal); when a locale ``NumberFormat`` is supplied it delegates to
    ``services.numbers.parse_number`` so EU decimal-comma (``1.234,56``), Indian grouping
    (``1,23,456``) and Arabic-Indic digits parse correctly (Req 12).

    A PERCENTAGE IS NOT A FIGURE THIS READS. ``_NUM`` used to end in ``%?`` and the body stripped
    the sign, so "45.2%" became the amount 45.2 and "(3.1)%" the amount -3.1 — filed on a template
    line, summed into a subtotal, and exported as money. Filings print percentages in their own
    columns ("% of revenue", effective tax rate, gearing), and nothing downstream can tell such a
    figure from a real one once it is a bare Decimal on a line item. Refused at the door, before
    either path, so the locale parser cannot let "45,2%" through the other side.
    """
    if "%" in t:
        return None
    if _US_10K_ROWS.get() and "$" in t:
        t = _DOLLAR_SET_TIGHT.sub(r"\1", t.strip(), count=1)
    if fmt is not None:
        from app.services.numbers import parse_number

        p = parse_number(t, fmt)
        return p.value_raw if p.ok else None
    if not _NUM.match(t.strip()):
        return None
    s = t.strip().replace(",", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        d = Decimal(s)
        return -d if neg else d
    except InvalidOperation:
        return None


# One line height on A4 at 10pt, give or take — which is the problem with it as a row tolerance.
# Kept as the default for inexact geometry only; see :func:`row_tolerance`.
_DEFAULT_Y_TOL = 0.012


def row_tolerance(words: list[Word], source_kind: str) -> float:
    """How far apart two words may sit vertically and still be one printed row.

    DERIVED FROM THE PAGE when the coordinates are exact, generous when they are not. The axis is
    whether the geometry can be trusted — not what kind of table it is.

    WHY A FIXED FRACTION OF THE PAGE CANNOT WORK. ``_DEFAULT_Y_TOL`` is about ONE line height, so it
    lands inside the range of leadings a filing actually uses: measured on real output, the centres
    of consecutive lines sit 0.0107 apart at 9pt leading and 0.0166 at 14pt, with the tolerance at
    0.012 in between. Everything tighter than about 11pt merges.

    AND THE MERGE IS NOT A NEAR MISS. ``_group_rows`` orders a row left to right, so two printed
    lines folded into one row come back with their words INTERLEAVED BY X. "Reversal of impairment
    of property, plant and" over "equipment, net" reads out as "Reversal equipment, of impairment
    net of property, plant and" — a caption that matches no alias in any rulebook, and one that
    reaches the analyst looking like an extraction curiosity rather than a geometry bug. Half a
    line height separates the same lines with room to spare: words of ONE line overlap vertically
    by 100%, and the tightest leading measured still sits 1.5x the tolerance away.

    OCR KEEPS THE GENEROUS DEFAULT, for the opposite reason. There a word's y comes from a
    recognised image, and residual skew after deskewing moves a word by a real fraction of a line
    across the width of a table — so the tolerance has to absorb drift WITHIN a line. Tightening it
    there would split one row into two and strand the figures away from their caption, which is a
    worse failure than a merged caption.
    """
    return _line_tol(words) if source_kind == "native" else _DEFAULT_Y_TOL


# `_group_rows`' default: decide the fold of a 2-up spread from the words it is handed.
DETECT_FOLD = object()


def _group_rows(words: list[Word], y_tol: float = _DEFAULT_Y_TOL, *,
                fold=DETECT_FOLD) -> list[list[Word]]:
    """Cluster words into visual rows by vertical position, then order left→right.

    ``y_tol`` is the caller's, because only the caller knows how exact its coordinates are — see
    :func:`row_tolerance`.

    A ROW NEVER SPANS THE FOLD OF A 2-UP SPREAD. Two printed pages side by side share their
    baselines, so clustering by vertical position alone folded a balance sheet row together with
    the profit-and-loss row printed at the same height — measured on Asian Paints' 2025-26 report,
    "Property, Plant and Equipment 2A 6,040.18 6,285.40 30,621.70 29,270.69", where the last two
    figures are Revenue from Sale of Products'. Four value columns on a page that prints two also
    collapses the inferred column geometry for the whole page, and captions fuse across the gutter
    into text no rulebook can match ("Financial Assets EARNING BEFORE INTEREST, TAX,").

    DETECTED HERE RATHER THAN PASSED IN, so every one of this module's ten callers is fixed by the
    one change and none of their signatures moves. `page_spread.gutter_x` returns None for a single
    printed page — including a genuinely wide single table, which it must never split — so this is
    inert on every filing that is not a spread.

    ``fold`` IS FOR A CALLER HOLDING PART OF A PAGE. A spread is a property of the PRINTED PAGE,
    and its four tests are tests of one — a blank band down the middle, two halves each with its
    own caption column, the band clear on nearly every row. A note SECTION is a few rows of a page
    and can pass all four: 河钢股份 000709's 计入当期损益的政府补助情况 prints its two figure columns
    either side of a blank band, with a 其他收益 column down the right, and once the section ended
    at the chapter heading beneath it rather than running on into that chapter's prose, it was read
    as two printed pages — every 上期 figure torn off its row. A caller that has decided the page
    passes the page's fold (a float, or None for one printed page) and it is used as given.
    """
    gutter = page_spread.gutter_x(words) if fold is DETECT_FOLD else fold
    if gutter is not None:
        left, right = page_spread.halves(words, gutter)
        # EACH HALF GROUPED IN ISOLATION AND THE RESULTS CONCATENATED, left page first. Sorting the
        # union back into one list by y would re-interleave the two pages' rows, which is the
        # reading order of neither. A half is one printed page, so it is not asked again.
        return (_group_rows(left, y_tol, fold=None) if left else []) + \
               (_group_rows(right, y_tol, fold=None) if right else [])
    ordered = sorted(words, key=lambda w: (w.bbox.y0, w.bbox.x0))
    rows: list[list[Word]] = []
    for w in ordered:
        yc = (w.bbox.y0 + w.bbox.y1) / 2
        placed = False
        for row in rows:
            ryc = sum((x.bbox.y0 + x.bbox.y1) / 2 for x in row) / len(row)
            if abs(yc - ryc) <= y_tol:
                row.append(w)
                placed = True
                break
        if not placed:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w.bbox.x0)
    rows.sort(key=lambda r: min(w.bbox.y0 for w in r))
    return rows


def _is_banner_line(text: str, steps: tuple[tuple[str, object], ...]) -> bool:
    """Whether a label-only PRINTED LINE is a section banner rather than part of a caption.

    Two conditions, and the second is what makes the first safe to act on. The line must name a
    section, and it must not be a single English word: "Equity" is both the equity banner and the
    first word of "Equity investments designated at FVOCI", and when that caption wraps across two
    lines the two are the same text on the same geometry — nothing can tell them apart, and guessing
    banner truncates the caption to "investments designated at FVOCI" and scopes a non-current asset
    to equity. Multi-word banners ("Current assets", "Operating activities") and CJK ones
    ("流動資產", "權益") carry no such ambiguity, because a CJK caption that merely begins with a
    section compound is written as one unbroken run and never appears as a line of its own.

    The cost is a title-case one-word English banner, which stays unrecognised. ALL-CAPS "EQUITY"
    is already a banner to ``_looks_like_header``, so the gap is narrow and it errs toward keeping a
    caption whole — a truncated caption maps to whatever its tail resembles, which is worse than a
    missing section.
    """
    head = _CONTINUED_MARK.sub("", text).strip()
    if head and head != text.strip():
        return _is_continued_banner(head, steps)
    if _numbered_banner(text) is None and section_of_banner_only(apply_pipeline(text, steps)) is None:
        return False
    return len(text.split()) >= 2 or bool(_HAN.search(text))


def _numbered_banner(text: str) -> str | None:
    """The section a NUMBERED face line is the banner of — "XII Other comprehensive income /
    (loss)", "IV. Expenses" — read on the line as printed, or None.

    Asked of the printed text because the rulebook's normalisation folds the case before the
    banner test sees it, and "xii" is no longer a number: JSW Steel's OCI heading was left with
    "xii" and "(loss)" over, which no section phrase accounts for, and it was folded onto the
    heading under it. The heading a numbered line names is its own (`numbered_face_heading`), so
    exhaustion is asked of that.
    """
    if numbered_face_heading(text) is None:
        return None
    return section_of_banner_only(text)


def _is_continued_banner(head: str, steps: tuple[tuple[str, object], ...]) -> bool:
    """Whether a line that ends in a continuation marker is a banner repeated over its section.

    The marker is the evidence the exhaustive test otherwise has to supply: no caption ends in
    "(continued)", so a marked line that names one of the sections a statement prints as a heading
    row is that heading, worded however the filing words it — "CASH FLOWS FROM OPERATING ACTIVITIES"
    is not exhausted by the section vocabulary ("operating activities") and is a banner all the
    same. A statement's own title continued ("Consolidated statement of changes in equity
    (continued)") names a statement, not a section of one, and stays what it was.
    """
    folded = apply_pipeline(head, steps)
    if _STATEMENT_TITLE.search(folded):
        return False
    if section_of_banner_only(folded) is not None:
        return True
    return (section_of_banner(folded) in HEADING_ROW_SECTIONS
            and (len(head.split()) >= 2 or bool(_HAN.search(head))))


_STATEMENT_TITLE = re.compile(r"\bstatements?\b|报表|報表|表$", re.IGNORECASE)


# A BANNER REPEATED AT THE TOP OF A CONTINUATION PAGE says so: "CASH FLOWS FROM OPERATING ACTIVITIES
# (continued)", "(cont'd)", "（續）". The marker names no section and leaves the banner a banner, but
# the exhaustive test (`section_of_banner_only`) read it as a word the section vocabulary does not
# cover, so the repeated banner merged into the first caption beneath it was not split off.
# MEASURED on Lai Sun 2024/25 (answer-free, c2e2daf): 'CASH FLOWS FROM OPERATING ACTIVITIES
# (continued) Gain on lease modification' left page 191's rows with no section, and 'Interest
# received' 150,273 / 195,375, printed under "Cash generated from operations", bound to the
# INVESTING concept — Net cash flows from operating activities published 142,127 against 292,696.
_CONTINUED_MARK = re.compile(
    r"\s*[(（]\s*(?:continued|cont(?:'|’)?d\.?|續|续)\s*[)）]\s*$", re.IGNORECASE)


def _label_sub_lines(label_words: list[Word]) -> list[list[Word]]:
    """The PRINTED lines a row's label words came from, in print order.

    ``_group_rows`` clusters with a deliberately generous tolerance so a slightly skewed scan still
    groups (see its docstring), and that generosity merges a section banner printed immediately
    ABOVE its first line item into that item's row. The words keep their own y, so the printed lines
    are still recoverable here — and a caption printed on ONE line always yields exactly one of
    them, which is what makes acting on a two-line split safe.
    """
    if not label_words:
        return []
    tol = max(0.45 * _median([w.bbox.y1 - w.bbox.y0 for w in label_words]), 0.001)
    lines: list[list[Word]] = []
    for w in sorted(label_words, key=lambda x: ((x.bbox.y0 + x.bbox.y1) / 2, x.bbox.x0)):
        yc = (w.bbox.y0 + w.bbox.y1) / 2
        if lines:
            prev = sum((x.bbox.y0 + x.bbox.y1) / 2 for x in lines[-1]) / len(lines[-1])
            if abs(yc - prev) <= tol:
                lines[-1].append(w)
                continue
        lines.append([w])
    for line in lines:
        line.sort(key=lambda w: w.bbox.x0)
    return lines


def _any_banner_line(label_words: list[Word], steps: tuple[tuple[str, object], ...]) -> bool:
    """Whether any PRINTED LINE of these label words is a section banner.

    Per line and not over the joined text, because row clustering sorts a row by x: a bilingual
    banner whose English and Chinese halves share the left margin comes back interleaved —
    "Current 流動資產 assets" — and no exhaustive test can see a banner in that. Splitting back into
    printed lines recovers "Current assets" and "流動資產", each of which is one.

    This subsumes a narrower rule that used to live in ``_is_wrapped_head`` (a bilingual pair naming
    the same section is one banner, not a caption wrapping into its translation). That rule was
    needed while ``_is_banner_line`` matched a section phrase as a SUBSTRING, since the interleaved
    join still contained one; under the exhaustive test it does not, and reading the printed lines
    answers the question where it is actually decidable. ``_is_wrapped_head`` is about whether a
    caption wraps, and it is better off not also deciding what a banner is.
    """
    return any(_is_banner_line(_join_words(line), steps) for line in _label_sub_lines(label_words))


def _split_banner_prefix(label_words: list[Word], steps: tuple[tuple[str, object], ...]
                         ) -> tuple[str | None, list[Word]]:
    """``(banner, caption words)`` when a valued row's label begins with section banners printed on
    their own line(s) above the caption; ``(None, label_words)`` when it does not.

    THE DEFECT THIS CLOSES, off a real HKFRS condensed balance sheet: the section banner is printed
    directly above the first line item of its section, close enough that row clustering merges the
    two. The row then carries a value, so the label-only banner branch never sees it, and the
    same-line split above it is gated on a colon this format does not print. ``section`` therefore
    stayed on the PREVIOUS banner — "Non-current assets" — and every current asset and current
    liability inherited it, which sent them all to ``bs_non_current_assets__others``.

    Geometry decides it, not the words, and there are two geometries. The banner may sit on its own
    PRINTED LINE above the caption (row clustering then merges the two), or BESIDE it on one baseline
    separated by clear air. Both are handled below; the second is why the whole-label text is never
    tested on its own.

    Requiring the banner to occupy a whole line, or a whole horizontally-separated run of one, is
    what keeps this from firing on the many real captions that merely begin with a section phrase —
    "Equity investments designated at FVOCI" (a non-current asset), "Total current assets",
    "长期负债的流动部分" (current portion of long-term debt), "Revenue", "Taxation". Seventy-three
    captions in the shipped rulebook start with a section phrase; every one of them is printed on a
    single line, so none of them reaches the banner test at all.
    """
    lines = _label_sub_lines(label_words)
    if not lines:
        return None, label_words
    banner: str | None = None
    i = 0
    while i < len(lines) - 1:
        text = _join_words(_regroup_scripts(lines[i]))
        # A ONE-WORD BANNER ("Equity") IS ONE WHERE THE NEXT LINE STARTS A CAPTION OF ITS OWN —
        # "Equity" over "Equity share capital" (Laurus, Asian Paints), which was read as one
        # caption, "Equity Equity share capital". Over "investments designated at FVOCI" it is the
        # first word of that caption, and still not a banner (`_is_banner_line`).
        if not (_is_banner_line(text, steps)
                or (_is_one_word_banner(text, steps) and _opens_a_caption(lines[i + 1]))):
            break
        # A banner does not wrap into the line beneath it; a long caption does. Reuse the grammar
        # test that already tells those apart — without it "Equity" printed above "investments
        # designated at FVOCI" reads as the equity banner and the caption is truncated to its tail.
        if _is_wrapped_head(lines[i], lines[i + 1], steps):
            break
        banner = text                      # the NEAREST banner wins, as elsewhere
        i += 1
    # The banner may also sit BESIDE the caption on one printed line, which is the shape a filing
    # produces when it prints the heading and its first item on a single baseline rather than on
    # consecutive lines. The sub-line walk above cannot see that — one baseline is one sub-line — so
    # the remaining line is split by horizontal WHITESPACE instead, the same way `_basis_bands` tells
    # two column captions apart from one sentence naming both. Measured on this shape: the gap
    # between "流動資產" and "Inventories" is 0.085 of the page width while spacing inside either
    # phrase is 0.004, so `_CAPTION_GAP` separates them with two orders of magnitude to spare, and
    # "Equity investments designated at FVOCI" stays a single run.
    #
    # Per printed LINE, never over the whole label: `_x_runs` welds across a line break, because the
    # x of a following line's first word is far to the LEFT of the previous line's last word and a
    # negative gap trivially satisfies its threshold.
    caption_lines = lines[i:]
    if caption_lines:
        runs = _x_runs(caption_lines[0], _CAPTION_GAP)
        if len(runs) >= 2:
            head = _join_words(_regroup_scripts(runs[0]))
            if _is_banner_line(head, steps):
                banner = head
                caption_lines = [[w for run in runs[1:] for w in run], *caption_lines[1:]]
    if banner is None:
        return None, label_words
    caption = [w for line in caption_lines for w in line]
    return (banner, caption) if caption else (None, label_words)


# A ROW OPENED BY ITS OWN ENUMERATOR — Schedule III's "(1) Current tax", "(2) Deferred tax", or "1.
# Revenue" — where the numeral is part of the caption and not a figure. Read as a figure, "(1)" is the
# amount -1, the words after it are neither caption nor figure, and the row is dropped with its tax
# charge. A figure is never printed BEFORE its caption, so a bracketed or dotted one- or two-digit
# numeral that opens a row and is followed by a word is the caption's. Switched on for an Indian
# filing only (`services.regime`, set by `stages.extract` through `enumerated_rows`).
_ENUMERATED_ROWS: ContextVar[bool] = ContextVar("enumerated_rows", default=False)
_ROW_ENUMERATOR = re.compile(r"^(?:\(\d{1,2}\)|\d{1,2}[.)])$")
_OPENS_A_WORD = re.compile(r"^[^\W\d_]", re.UNICODE)


@contextmanager
def enumerated_rows(on: bool):
    """Read a row-opening "(1)" / "1." as part of the caption for the rows reconstructed inside."""
    token = _ENUMERATED_ROWS.set(bool(on))
    try:
        yield
    finally:
        _ENUMERATED_ROWS.reset(token)


# A US 10-K's readings (`services.regime.is_us_10k_filing`), switched on by `stages.extract` for
# that filing only — see `us_10k_rows`.
_US_10K_ROWS: ContextVar[bool] = ContextVar("us_10k_rows", default=False)


@contextmanager
def us_10k_rows(on: bool):
    """Read a 10-K note's footnotes and column-heading line as no rows, for the rows inside.

    Alphabet's 2025 debt note sent the model three rows that are not rows:

    * "Maturity Coupon Rate Rate" of 2,024 and 2,025 — the COLUMN-HEADING LINE, which prints the
      terms columns' names left of the years, so the words made it a captioned row and the years
      its figures. A note row whose only figures are bare, consecutive years is that line.
    * "Financing Rate (SOFR) plus 0.52%, reset quarterly." of -2, and "exchange rates." of 7 —
      FOOTNOTES. "(2) Principal, unamortized discount, …" opens on its marker, read as the figure
      -2 and given the line above as its caption; "(3) … See Note 7 for further details" was -3
      and then 7. A line that opens on "(n)" and runs on as a sentence with no amount, with the
      lines set under its text after it, is a footnote, and its words are taken out before the
      rows are built (`_without_footnotes`). Taken out, not read as text: read as text (the Indian
      `enumerated_rows` reading) the footnote at the foot of a page was carried onto the next one
      as its table's heading, and Alphabet's accrued-expenses table lost its column headings.

    Measured on 10-K pages only, so on for a 10-K only.
    """
    token = _US_10K_ROWS.set(bool(on))
    try:
        yield
    finally:
        _US_10K_ROWS.reset(token)


# A YEAR THAT IS A ROW'S CAPTION, not a figure. A 10-K debt note prints its future principal
# payments one row per fiscal year — "2026  $ 10,950" / "2027  12,342" / … / "Thereafter  51,160" —
# and a retailer's prints "Fiscal 2027  $ 2,598". Read token by token the year is a number, so it
# went to the values: "2026" left its row with no caption at all (the row was then dropped, or took
# the column heading "Amount" above it as a wrapped caption) and "Fiscal 2027" came back "Fiscal".
# Measured on three synthetic 10-K notes, northwind's maturity table lost 2027–2030 outright, and
# bluegate's five year rows all read "Fiscal".
#
# DECIDED BY GEOMETRY, in `build_line_items`, where the page's value columns are known — see
# `_caption_years` — and handed to `_scan_row` through this variable, because the wrap merge and
# every helper it calls scan rows on their own and must read the same caption. The words are held
# BY IDENTITY (id -> the word itself), so a stale entry can only ever match the very word it was
# decided for, never a later word that happens to reuse its id.
_CAPTION_YEARS: ContextVar[dict[int, Word] | None] = ContextVar("caption_years", default=None)


# A FOOTNOTE'S MARKER: "(1)" … "(99)" opening its line.
_FOOTNOTE_MARKER = re.compile(r"^\(\d{1,2}\)$")
# How many words of text a footnote runs to after its marker: a sentence, never a caption.
_FOOTNOTE_MIN_WORDS = 6


def _without_footnotes(words: list[Word], log=None, page_index: int = 0) -> list[Word]:
    """The words, less every 10-K note footnote — see `us_10k_rows`.

    A footnote is a line that opens on its marker ("(2)") and runs on as a sentence of
    `_FOOTNOTE_MIN_WORDS` words or more with no printed amount (no thousands separator, no decimal
    point) — "(3) … See Note 7 for further details." keeps its 7, which is a note's number — and
    every line after it set at the footnote's text edge, which is how its sentence wraps. A row
    captioned "(1) Amounts due from affiliates  1,234" prints an amount and is not one.
    """
    rows = sorted(_group_rows(words, _line_tol(words)), key=lambda r: min(w.bbox.y0 for w in r))
    drop: set[int] = set()
    text_x0: float | None = None
    for row in rows:
        row = sorted(row, key=lambda w: w.bbox.x0)
        amounts = any(_AMOUNT_SHAPED.match(w.text.strip()) for w in row)
        if (len(row) > _FOOTNOTE_MIN_WORDS and _FOOTNOTE_MARKER.match(row[0].text.strip())
                and not amounts
                and sum(1 for w in row[1:] if re.search(r"[A-Za-z]{2,}", w.text))
                >= _FOOTNOTE_MIN_WORDS):
            drop.update(id(w) for w in row)
            text_x0 = row[1].bbox.x0
            continue
        if (text_x0 is not None and not amounts
                and abs(row[0].bbox.x0 - text_x0) <= 0.006):
            drop.update(id(w) for w in row)          # the footnote's sentence, wrapped
            continue
        text_x0 = None
    if drop and log:
        log(f"extract:page={page_index}:footnote_words_dropped={len(drop)}")
    return [w for w in words if id(w) not in drop] if drop else words


def _years_only(value_words: list[Word]) -> bool:
    """Whether a row's figures are two or more bare years running one by one ("2024  2025")."""
    years = [w.text.strip() for w in value_words]
    if len(years) < 2 or not all(re.match(r"^(?:19|20)\d{2}$", y) for y in years):
        return False
    nums = sorted(int(y) for y in years)
    return all(b == a + 1 for a, b in zip(nums, nums[1:]))
_CAPTION_YEAR = re.compile(r"^(?:19|20)\d{2}$")
# A 10-K FACE PRINTS ITS UNITS LINE BESIDE ITS YEAR HEADINGS: "(Dollars in millions)  2026  2025
# 2024" on Nike's FY2026 cash flow, "(in millions, except shares and per share data)  2025  2024"
# on BlackRock's balance sheet. Read as a row, the years were its figures, and Nike's swept into
# other operating items — 2,026 added to the operating cash flow. On a face, a years-only row is
# that line where its caption is a units line; a face caption with years beside it is otherwise
# left alone, as before.
_UNITS_CAPTION = re.compile(
    r"^\(\s*(?:(?:dollars|amounts|\$)\s+)?in\s+(?:millions|thousands|billions)\b[^)]*\)$",
    re.IGNORECASE)


def _is_caption_year(w: Word) -> bool:
    """Whether ``w`` was decided to be a year printed as its row's caption (`_caption_years`)."""
    held = _CAPTION_YEARS.get()
    return bool(held) and held.get(id(w)) is w


def _bare_subtotal_of(value_words: list[Word],
                      recent: list[tuple[int, float, list[tuple[float, Decimal]]]],
                      headings: list[tuple[str, float, int]],
                      fmt=None) -> tuple[str, list[int]] | None:
    """The caption and components of a figure-only note line that TOTALS the rows above it.

    f1 note 17 prints "Secured" over "Term loans from banks" (State Bank of India and HDFC Bank
    Limited, indented beneath it) and "Vehicle loans from banks", then 8,946.34 / 9,248.90 on a line
    of its own — the Secured subtotal — before "Less: Current maturities". No colon group is open,
    so the block promotion gave it no caption and the line was dropped: the model saw the total and
    the deduction, and not the figure the deduction is taken from.

    THE ARITHMETIC IS THE EVIDENCE: the shortest run (two rows or more) of the valued rows directly
    above, since the last total, whose figures in every one of the line's columns — matched on the
    right edge, where a column of figures is aligned — add up to the line's figures exactly. Its
    caption is the heading the run is printed under: the latest one opened before the run's first
    row and set outboard of every row in it. With no such heading there is nothing to caption it
    with, and the line stays dropped rather than being given an invented name.
    """
    bare: list[tuple[float, Decimal]] = []
    for w in value_words:
        v = _num(w.text, fmt)
        if v is None:
            return None
        bare.append((w.bbox.x1, v))
    if not bare or len(recent) < 2:
        return None
    for k in range(2, len(recent) + 1):
        run = recent[-k:]
        adds_up = True
        for x1, target in bare:
            total, hits = Decimal(0), 0
            for _o, _x0, vals in run:
                for vx1, v in vals:
                    if abs(vx1 - x1) <= _COLUMN_EDGE_SLACK:
                        total += v
                        hits += 1
                        break
            if hits < 2 or total != target:
                adds_up = False
                break
        if not adds_up:
            continue
        first = run[0][0]
        inboard = min(x0 for _o, x0, _v in run)
        for caption, x0, opened in reversed(headings):
            if opened <= first and x0 + _INDENT_MIN < inboard and caption:
                return caption, [o for o, _x, _v in run]
        return None
    return None


def _totals_its_section(label: str, section: str | None) -> bool:
    """Whether a captioned row is printed as the total of the section in force: a "Total" caption
    naming that section's banner — "Total - Current assets (B)" under "Current assets"."""
    if not label or not section or not _TOTAL_LABEL.search(label):
        return False
    banner = normalize_label(section)
    return bool(banner) and banner in normalize_label(label)


def _face_section_total(value_words: list[Word], rows: list[list[tuple[float, Decimal]]],
                        fmt=None) -> bool:
    """Whether a bare figure line totals the face rows above it: two rows or more, and in each of
    its columns — matched on the right edge — the sum of their figures is exactly its own."""
    if len(rows) < 2:
        return False
    bare = [(w.bbox.x1, _num(w.text, fmt)) for w in value_words]
    if not bare or any(v is None for _x, v in bare):
        return False
    for x1, target in bare:
        hits = [v for vals in rows for vx1, v in vals if abs(vx1 - x1) <= _COLUMN_EDGE_SLACK]
        if len(hits) < 2 or sum(hits, Decimal(0)) != target:
            return False
    return True


def _open_brackets(words: list[Word]) -> int:
    """How many round brackets the words open and leave unclosed."""
    text = " ".join(w.text for w in words)
    return text.count("(") + text.count("\uff08") - text.count(")") - text.count("\uff09")


def _scan_row(row: list[Word], fmt=None, *, extract_note_refs: bool = True,
              note_x: float | None = None) -> tuple[list[Word], str | None, list[Word]]:
    """Split one visual row into (label words, note-ref, value words).

    A "Note"/"Notes" token printed in a cell of its own, plus the *single* following number, is a
    note reference and not a value — the value lives in the far-right column, so it must not be
    consumed as one.

    BUT "notes" is also an ordinary word of the balance sheet's own vocabulary: guaranteed notes,
    convertible notes, promissory notes, notes payable. Firing on the word alone read "Interest on
    guaranteed notes 201,551 221,188" as the caption "Interest on guaranteed", a note reference of
    "201,551", and one figure — the other was consumed and DELETED, which is the worst outcome
    available here. Two things have to hold before the word is read as a keyword:

    * the token after it is shaped like a note reference (:func:`_is_note_ref_token`) — never an
      amount. A token that is not is left where it is, so a figure can no longer be swallowed even
      if everything else about the row misleads; and
    * the word is not printed tight against the caption it would otherwise belong to
      (:func:`_tight_after`). "Guaranteed notes 36 3,877,188" keeps its caption whole and lets the
      note column place the 36 geometrically (:func:`_resolve_note_column`), which is the better
      evidence anyway; "Cash and cash equivalents        Note 14  1,000" still reads as a keyword.
    """
    label_words: list[Word] = []
    note_ref: str | None = None
    value_words: list[Word] = []
    i = 0
    if (_ENUMERATED_ROWS.get() and len(row) > 1 and _ROW_ENUMERATOR.match(row[0].text.strip())
            and _OPENS_A_WORD.match(row[1].text.strip())):
        label_words.append(row[0])
        i = 1
    while i < len(row):
        tok = row[i].text.strip()
        # A YEAR PRINTED AS THE ROW'S CAPTION — "2026", "Fiscal 2027" — see `_CAPTION_YEARS`.
        if not value_words and _is_caption_year(row[i]):
            label_words.append(row[i])
            i += 1
            continue
        if (extract_note_refs and _NOTE.match(tok) and i + 1 < len(row) and _is_note_ref_token(row[i + 1].text)
                and not (i and _tight_after(row[i - 1], row[i]))):
            note_ref = _note_ref_value(row[i + 1].text)
            i += 2
            continue
        # A BARE NOTE NUMBER STANDING BETWEEN THE LABEL AND THE FIGURES, as in
        # "Revenue  6  45,230  40,110" — where 6 is note 6 and not the current-year amount.
        #
        # THE MONEY-LIKE LOOKAHEAD IS WHAT MAKES THAT SAFE, and without it this branch ate the
        # first value column of any row whose figures are small: in "Costs 50 40 41" it took 50
        # as a note reference. Worse than losing one cell, it collapsed the page's column
        # geometry — with two of three rows down to two figures, the inferred columns became two,
        # and a row that HAD kept three then had its leftmost figure fall outside them and
        # dropped too. A three-column statement came back as two, with the years relabelled.
        #
        # `_resolve_note_column` already carries this rule with the guard (see its final clause),
        # but it cannot help here: it returns early once `note_ref` is set, so a token taken on
        # shape alone is never reconsidered. The guard therefore belongs on both.
        if (extract_note_refs and note_ref is None and label_words and not value_words
                and _is_note_ref_token(tok) and not _no_note_column_on_a_10k(note_x)
                and any(_is_money_like(w.text, fmt) for w in row[i + 1:])
                and not _small_figure_beside_its_comparative(tok, row[i + 1:], fmt)
                and not _outside_the_note_column(row[i], note_x)
                and not _tight_after(row[i - 1], row[i])):
            note_ref = _note_ref_value(tok)
            i += 1
            continue
        # …AND A CHAPTER-NUMBERED NOTE REFERENCE THAT OPENS THE LINE. A caption that wraps onto two
        # lines is set so that its figures sit on the baseline BETWEEN them, and the note column
        # with them: 688008 prints 公允价值变动收益（损失以“－”号填 / 列） with 七、70 and both
        # figures between. The figures' line then opens on 七、70, which was read as its caption —
        # the row came out "七、70", and the caption's tail 列） was welded onto the next row,
        # "列） 信用减值损失…". Shaped 七、70, it cannot be an amount or a word of a caption; taken
        # as the note, the line is a figures-only line, which is what the straddle rejoin reads.
        #
        # NOR IS IT A WORD OF THE CAPTION BEFORE IT, however tight it is set: 600990 prints the
        # wrapped 信用减值损失（损失以“-”号填 so that it runs right up to the note column, and 七、71
        # was read as the caption's next word — "信用减值损失（损失以“-”号填七、71 列）".
        if (extract_note_refs and note_ref is None and not value_words
                and _CHINESE_CHAPTER_NOTE_REF.match(tok)
                and any(_is_money_like(w.text, fmt) for w in row[i + 1:])):
            note_ref = _note_ref_value(tok)
            i += 1
            continue
        # AN AGEING BUCKET'S NUMBER IS PART OF ITS CAPTION. "1 年以内（含1 年）", "1 至2 年", "3 年以上"
        # open on a bare integer set tight against the unit that follows it, and read as a figure
        # that integer took the row's first value slot and — text after a figure being neither
        # label nor value — the rest of the caption went with it. 澜起科技 688008's 应付账款 and
        # 预收款项 ageing tables came out captioned with their HEADER ("项目期末余额期初余额",
        # merged down onto a row left with no caption) and a current-period figure of 1.
        if (not value_words and _REPORT_YEAR.match(tok) and i + 1 < len(row)
                and _REPORT_TAIL.match(row[i + 1].text.strip())
                and _tight_after(row[i], row[i + 1])):
            label_words.append(row[i]); i += 1; continue
        # A STANDARD'S NUMBER IS PART OF ITS NAME. "Revenue from contract with customers within
        # the scope of HKFRS 15" is a HEADING with no figures, and read as a figure its 15 became
        # the row's current amount — 佳明's revenue note published a revenue of 15.
        if (not value_words and label_words and _STANDARD_NUMBER.match(tok)
                and _names_a_standard(label_words)):
            label_words.append(row[i]); i += 1; continue
        if (not value_words and _AGE_COUNT.match(tok) and i + 1 < len(row)
                and _AGE_UNIT.match(row[i + 1].text.strip())
                and _tight_after(row[i], row[i + 1])):
            label_words.append(row[i])
            i += 1
            continue
        # THE CLOSE OF A BRACKET THE CAPTION OPENED — "(included in note 21)" wrapped onto a second
        # line, where "21)" parses as a number because `_NUM`'s brackets are each optional. A figure
        # printed as a negative brackets BOTH sides; a lone closing bracket after an open "(" in
        # the caption ends the caption's own aside, and reading it as a value dropped it as a stray.
        #
        # ONLY AFTER "note"/"notes": the aside is a cross-reference, and its number is the note's.
        # A bracketed column heading — 1966's "Quoted prices in active market (Level 1)" — is read
        # by the header reader, which needs its "1)" where it always was.
        if (not value_words and label_words and tok.endswith(")") and not tok.startswith("(")
                and label_words[-1].text.strip().lstrip("(（").lower() in ("note", "notes")
                and _open_brackets(label_words) > 0):
            label_words.append(row[i])
            i += 1
            continue
        if (not value_words and label_words and _num(tok, fmt) is not None
                and _number_inside_the_caption(row, i, label_words)):
            label_words.append(row[i])
            i += 1
            continue
        if (not value_words and _num(tok, fmt) is not None
                and _words_follow_in_the_cell(row, i, fmt)):
            label_words.append(row[i])
        elif (value_words and _US_10K_ROWS.get() and _num(tok, fmt) is not None
              and _words_follow_in_the_cell(row, i, fmt)):
            # …AND AFTER THE FIGURES, A TEXT CELL'S NUMBER: Welltower's 2024 Schedule III ends
            # every row with the property's address, "2625 N Adrian Highway", and its street
            # number made a figure column of its own beside "Year Built", so the printed header
            # no longer fitted the figures one to one and no column was named. Text after a
            # figure is no figure, and neither is the number that opens it.
            pass
        elif _US_10K_ROWS.get() and _dollar_amount_in_a_text_row(row, i, fmt):
            # …AND A DOLLAR AMOUNT IN A ROW THAT GOES ON IN WORDS is one of its text cells, as it
            # was before `_DOLLAR_SET_TIGHT`: Walmart's FY2025 debt note prints its issuances as
            # "April 18, 2024  $750  April 15, 2027  Fixed  3.900%  746", and read as a figure the
            # principal broke the row — four issuances and two repayments left the note. A face's
            # "Total assets $169,998 $138,615" goes on in figures only, and is read as it is.
            if not value_words:
                label_words.append(row[i])
        elif _num(tok, fmt) is not None:
            # …and the currency word between that colon and the figure marks the FIGURE, not the
            # caption: kept on the label it made every caption end in ": INR" and none of them
            # matched an alias (`_currency_after_a_closed_caption`).
            if not value_words and _currency_after_a_closed_caption(label_words):
                label_words.pop()
            value_words.append(row[i])
        elif not value_words:   # text before any number is part of the label
            label_words.append(row[i])
        i += 1
    return label_words, note_ref, value_words


def _dollar_amount_in_a_text_row(row: list[Word], i: int, fmt=None) -> bool:
    """Whether ``row[i]`` is a dollar amount set tight against its sign ("$750") with a word of
    text printed after it on the row — a cell of a table of terms, not a figure column."""
    tok = row[i].text.strip()
    if not tok.lstrip("(").startswith("$") or _num(tok, fmt) is None:
        return False
    return any(re.search(r"[A-Za-z]{2,}", w.text) and _num(w.text.strip(), fmt) is None
               for w in row[i + 1:])


_CURRENCY_WORD = re.compile(r"^(?:₹|Rs\.?|INR)$")
_MONTH_WORD = re.compile(r"^(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
                         r"|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)$",
                         re.I)
_DAY = re.compile(r"^\d{1,2}$")
_BRACKETED_YEAR = re.compile(r"^(?:19|20)\d{2}\)?[,;:]?$")


def _currency_after_a_closed_caption(label_words: list[Word]) -> bool:
    """Whether the label ends ``<caption ending in a colon> <currency word>``, outside any bracket.

    "Revenue from operations: INR 6,840,000,000" — a summary page printed as "caption: currency
    amount", with no figure column of its own. The colon closes the caption, so the currency word
    after it belongs to the figure that follows and the figure is the row's value. A colon inside
    an open bracket is still the caption's own ("(previous year: ₹ 3.00 per share …)"), which is
    why the bracket count is part of the test.
    """
    return (len(label_words) >= 2 and bool(_CURRENCY_WORD.match(label_words[-1].text.strip()))
            and label_words[-2].text.rstrip().endswith((":", "\uff1a"))
            and _open_brackets(label_words) <= 0)


def _number_inside_the_caption(row: list[Word], i: int, label_words: list[Word]) -> bool:
    """Whether the number at ``row[i]`` is written INTO the caption the label words have begun.

    f1 note 36 prints its dividends as sentences: "Interim dividend for the year ended 31 March
    2025 of ₹ 1.50" / "per share (previous year: nil)   273.60   -", and "(previous year: ₹ 3.00 per
    share for the year ended 31 March 2024)   364.80   547.20". Read token by token, the per-share
    rate was the row's current figure, and the date in the bracket filled two figure slots before
    the real ones — the model was shown {current: 31, prior: 2024, col2: 364.80, col3: 547.20}.

    Two shapes, both Latin and both set tight against the caption's own words:

    * a RATE: the number directly after a currency word that itself follows a word of the caption
      ("of ₹ 1.50", "of Rs. 10") — a figure column may print its currency, but not tight after
      the caption's last word;
    * a DATE INSIDE AN OPEN BRACKET: the day before a month name, and the year after one, while
      the caption has a bracket open — "(previous year: … ended 31 March 2024)". Outside a
      bracket a dated caption keeps its date through `_label_keeping_its_date`, which this leaves
      alone.
    """
    w = row[i]
    tok = w.text.strip()
    prev = label_words[-1]
    if not _tight_after(prev, w):
        return False
    # A 10-K AMOUNT WITH ITS DOLLAR SIGN TIGHT AGAINST IT, set tight after the caption's last word,
    # is the caption's own: Alphabet's 2025 balance sheet wraps "Class A, Class B, and Class C
    # stock and additional paid-in capital, $0.001" / "par value per share: …", and read as a figure
    # the par value made the line a row of its own and the stock's 93,126 lost its caption. A figure
    # stands in its column with clear air before it (`_DOLLAR_SET_TIGHT`).
    if _US_10K_ROWS.get() and tok.lstrip("(").startswith("$"):
        return True
    if _CURRENCY_WORD.match(prev.text.strip()):
        # A CAPTION THAT ENDS IN A COLON HAS ENDED. "Revenue from operations: INR 6,840,000,000"
        # is a labelled figure — a summary page printed as "caption: currency amount" with no
        # column of its own — not a rate written into a sentence ("of ₹ 1.50"). Read as a rate,
        # every line of such a page was caption only and the page produced no rows at all. A colon
        # inside an open bracket is still the caption's ("(previous year: ₹ 3.00 per share …)"),
        # so the bracket rule below keeps that case.
        if _currency_after_a_closed_caption(label_words):
            return False
        return (len(label_words) >= 2 and _tight_after(label_words[-2], prev)
                and bool(re.search(r"[A-Za-z]{2,}", label_words[-2].text)))
    if _open_brackets(label_words) <= 0:
        return False
    if _DAY.match(tok):
        return (i + 1 < len(row) and _tight_after(w, row[i + 1])
                and bool(_MONTH_WORD.match(row[i + 1].text.strip(",.;:"))))
    return (bool(_BRACKETED_YEAR.match(tok)) and bool(_MONTH_WORD.match(prev.text.strip(",.;:")))
            and len(label_words) >= 2 and bool(_DAY.match(label_words[-2].text.strip("("))))


# AN ACCOUNTING STANDARD NAMED IN A CAPTION, and the number that follows it. Upper-case only, so
# the English word "as" in "such as 15" is never a standard; "Ind AS" needs its "Ind".
def _words_follow_in_the_cell(row: list[Word], i: int, fmt=None) -> bool:
    """Whether the number at ``row[i]`` is followed, in the same run of tightly set words, by a
    word — so it is a count written INTO the caption, not a figure in a column.

    f1's share-capital note prints its captions as "2,50,00,000 (31 March 2024: 2,50,00,000)
    equity shares" / "of ₹ 10 each   2,500.00   2,500.00". Read token by token, the share count
    and the "10" were figures, and the note reached the model laid out as a table of columns
    called "Particulars Authorised" and "at 31 March 2024" with a row captioned "of ₹". A figure
    stands in a column with clear air to its right; a word set tight after it is still the caption.
    Latin words only: a CJK caption has its own rules for counts it carries (see `_AGE_COUNT`).
    """
    j = i + 1
    while j < len(row) and _tight_after(row[j - 1], row[j]):
        t = row[j].text.strip()
        # A month is not such a word: "at 31 March 2024  486.20" is a dated caption whose numerals
        # `_label_keeping_its_date` already gives back to it, and they must stay where it finds them.
        if (_num(t, fmt) is None and re.search(r"[A-Za-z]{2,}", t)
                and not DATE_TOKEN.match(t.strip("(),:;"))):
            return True
        j += 1
    return False


_STANDARD_NUMBER = re.compile(r"^\d{1,3}[A-Z]?[,.;:)）]?$")
_STANDARD_NAME = re.compile(r"^(?:HK)?(?:IFRS|FRS|IAS|AS|IFRIC|SIC)$|^HK\(IFRIC\)$|^HKAS$|^SFRS$")


def _names_a_standard(label_words: list[Word]) -> bool:
    last = label_words[-1].text.strip()
    if not _STANDARD_NAME.match(last):
        return False
    if last in ("AS", "FRS"):
        # Bare "AS"/"FRS" only as "Ind AS" / "Ind FRS"-style names, never on their own.
        return len(label_words) > 1 and label_words[-2].text.strip() == "Ind"
    return True


# The count that opens an ageing bucket, and the unit it is tight against. See `_scan_row`.
_AGE_COUNT = re.compile(r"^\d{1,3}$")
# THE REPORT'S OWN YEAR IN A RUNNING HEADER: "澜起科技股份有限公司 2024 年年度报告". The year is set
# tight against 年…报告, and read as the row's first figure it took the rest of the header with it
# — the caption became the company name and its amount 2024, a row inside every note that page
# carried (688008's 七、2 and 七、15 each gained one). Kept in the caption, the header is a header.
_REPORT_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_REPORT_TAIL = re.compile(r"^年?(?:年度|半年度|中期)?(?:报告|報告|年报|年報|报|報)")
_AGE_UNIT = re.compile(r"^(?:年|个月|個月|月|天|日|周|週|至)")


# A TOKEN THAT IS PART OF A DATE, not a figure.
#
# OWNED HERE because `_scan_row` above is what mis-reads one, and this module is the lower of the
# two — `services.notes_extract` imports from it and not the other way round. It lived there, next
# to `_period_anchors`, with the mechanism already written down: "a date's own numerals are read as
# values: on right-of-use note 16 the row 'As at 31 December 2024' reaches `_scan_row` as the label
# 'As at' and the values 31 and 2024, so the caption loses its year". That note described the bug
# and the anchor pass worked around it locally; the caption itself was left broken.
DATE_TOKEN = re.compile(
    r"^(?:\d{1,2}(?:st|nd|rd|th)?|(?:19|20)\d{2}"
    r"|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?"
    r"|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
    r"|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|年|月|日)$", re.I)

# A LABEL THAT IS NOTHING BUT A PERIOD PREFIX — the state a date-bearing caption is left in.
#
# FULLY ANCHORED ON PURPOSE. "At" and "As at" are what survive when the date is eaten; "At 1 January
# 2023" would not reach here because nothing was lost from it. So this fires only where the label
# stops exactly where a date begins, which is the one shape the repair is for.
_PERIOD_ONLY_LABEL = re.compile(
    r"^\s*(?:as\s+at|at|balance\s+(?:at|as\s+at)|for\s+the\s+(?:year|period)\s+ended?"
    r"|(?:year|period)\s+ended?)\s*[:\-–]?\s*$"
    r"|^\s*(?:於|于|截至)\s*$", re.I)


# THE SAME CAPTION UNDER A BLOCK HEADING SET BESIDE IT. f1's right-of-use and intangible notes
# print the block heading in the label column on the balance row's own line ("Gross carrying
# amount" wrapped beside "Balance as at 1 April 2023"), so the label reads "Gross carrying amount
# Balance as at" and the anchored test above does not see the prefix. Latin movement-schedule
# headings only, and only where the label then stops exactly where the date began.
_HEADED_PERIOD_LABEL = re.compile(
    r"^\s*(?:gross\s+carrying\s+amount|gross\s+block|net\s+carrying\s+amount|net\s+block"
    r"|accumulated\s+(?:depreciation|amortisation|amortization|impairment)"
    r"(?:\s+and\s+impairment)?)\s+(?:as\s+at|balance\s+(?:at|as\s+at))\s*$", re.I)


# THE HEADING OF ONE BLOCK OF A MOVEMENT SCHEDULE, printed on a line of its own at the label
# column's edge — flush with the rows under it, not over them. Latin movement-schedule headings
# only: the `_HEADED_PERIOD_LABEL` vocabulary, alone on its line.
_MOVEMENT_HEAD = re.compile(
    r"^\s*(?:gross\s+carrying\s+(?:amount|value)|gross\s+block|net\s+carrying\s+(?:amount|value)"
    r"|net\s+block|accumulated\s+(?:depreciation|amortisation|amortization|impairment)"
    r"(?:\s+and\s+(?:impairment|amortisation|amortization))?)\s*:?\s*$"
    # …AND A CAS MOVEMENT TABLE'S, numbered 一、 to 四、 at the label column's edge: 一、账面原值 /
    # 二、累计折旧 / 三、减值准备 / 四、账面价值. Not read as a heading before, the first block's
    # colon-ended 一、账面原值： stayed the group of every row under it — 000883's 七、21 sent
    # 累计折旧's and 减值准备's "（1）计提" both under 一、账面原值：, so the depreciation charge
    # 2,927,435,003.23 and the impairment charge 48,994,007.22 could not be told apart. A wrapped
    # 二、累计折旧和累计 / 摊销 is joined into one line before this is asked.
    r"|^\s*[一二三四五六七八九十]{1,2}\s*[、.．]\s*(?:账面原值|原值|原价|账面余额"
    r"|累计(?:折旧|摊销)[\u3400-\u9fff]*|减值准备|账面价值)\s*[:：]?\s*$", re.I)
# …over the block's first row, which opens on its balance — "Balance as at", or a CAS "1.期初余额",
# "1.期末账面价值".
_OPENS_ON_A_BALANCE = re.compile(
    r"^\s*(?:balance\s+(?:as\s+)?at|as\s+at)\b"
    r"|^\s*(?:[0-9０-９]{1,2}\s*[.．、]\s*)?(?:期初|期末|年初|年末|上年年末|本年年初)"
    # …or a block's first numbered row cut in its cell: 688411 prints "1.期" / "初余" / "额".
    r"|^\s*[1１]\s*[.．、]\s*[\u3400-\u9fff]", re.I)


# THE NUMBERING OF A SCHEDULE III STATEMENT FACE: "IV.", "X." for its lines, "A." for a part of one.
_FACE_NUMBER = re.compile(r"^(?:[IVX]{1,5}|[A-H])\.$")
_ROMAN_NUMBER = re.compile(r"^[IVX]{1,5}\.$")
# …AND THE SAME ROMAN NUMERAL PRINTED WITHOUT ITS DOT, on an Indian filing (`enumerated_rows`). JSW
# Steel 2024-25 numbers its consolidated profit and loss "IV Expenses", "X Tax expense/(credit)",
# "XII Other comprehensive income / (loss)", and the face read none of them as numbered: "IV
# Expenses" was folded onto "Cost of materials consumed", "X Tax expense/(credit) 26(a)" onto
# "Current tax" — which then reached no line — and with no tax heading the whole statement was one
# section, whose check took total tax as the total of every line above it. Its standalone face
# prints "IV Expenses:" with a colon, which the colon test already read. Only on an Indian filing,
# where the numbering is Schedule III's: a bare "I", "V" or "X" opening a line elsewhere is not
# known to be one, and letters stay dotted — "A" opening a line is as likely an article.
_DOTLESS_ROMAN_NUMBER = re.compile(r"^[IVX]{1,5}$")


def _is_face_number(token: str) -> bool:
    """Whether a face line's first word is its Schedule III number (`_FACE_NUMBER`)."""
    return bool(_FACE_NUMBER.match(token)
                or (_ENUMERATED_ROWS.get() and _DOTLESS_ROMAN_NUMBER.match(token)))


def _is_roman_number(token: str) -> bool:
    """Whether a face line's first word is a roman Schedule III number (`_ROMAN_NUMBER`)."""
    return bool(_ROMAN_NUMBER.match(token)
                or (_ENUMERATED_ROWS.get() and _DOTLESS_ROMAN_NUMBER.match(token)))


def _heads_numbered_face_block(head: list[Word], nxt_label: list[Word]) -> bool:
    """Whether a figure-less line on a statement face is the numbered heading of the indented rows
    under it rather than the first line of their caption.

    f1's profit and loss prints "IV. Expenses" over "Cost of materials consumed" (indented), and
    "X. Other comprehensive income" over "A. (i) Items that will not be reclassified to profit or
    loss" over "Remeasurements of the defined benefit plans" (each indented under the last). The
    wrap merge joined all of them, and the model was shown "X. Other comprehensive income A. (i)
    Items that will not be reclassified to profit or loss Remeasurements of the defined benefit
    plans" as one caption holding the remeasurement's figures.

    Narrow on purpose — faces keep the captions the mapper's aliases were written against: the
    head opens on a Schedule III number ("IV.", "X.", "A."), is Latin, reads as a finished phrase,
    and the next line starts inboard of it. "XII. Earnings per equity share (face value of ₹" over
    a flush "10 each)" is a caption that wraps and is still joined.
    """
    if not head or not nxt_label:
        return False
    first = min(head, key=lambda w: w.bbox.x0)
    if not _is_face_number(first.text.strip()):
        return False
    text = " ".join(w.text for w in head).strip()
    if _HAN.search(text) or not _LATIN.search(text) or _HEAD_INCOMPLETE.search(text):
        return False
    if text.endswith((",", ";")) or _open_brackets(head) > 0:
        return False
    return min(w.bbox.x0 for w in nxt_label) - first.bbox.x0 > _INDENT_MIN


def _heads_a_movement_block(head: list[Word], nxt_label: list[Word]) -> bool:
    """Whether a figure-less line is the heading of a movement schedule's block rather than the
    first line of the caption below it.

    f1's right-of-use and intangible notes print "Gross carrying amount" over "Balance as at 1
    April 2023", "Accumulated amortisation" over the next block's opening balance and "Net
    carrying amount" over "As at 31 March 2024" — all flush at the label column's edge, so
    `_heads_indented_rows` does not see a heading and the wrap merge joined them: the model got
    "Gross carrying amount Balance as at 1 April 2023" as one caption, and the block's other rows
    with nothing to say which block they were in. The heading is the rows' group instead.
    """
    if not head or not nxt_label:
        return False
    head_text = " ".join(w.text for w in head)
    tail_text = " ".join(w.text for w in sorted(nxt_label, key=lambda w: w.bbox.x0))
    if _MOVEMENT_HEAD.match(head_text) and _OPENS_ON_A_BALANCE.match(tail_text):
        return True
    # A CAS CAPTION IS READ IN PRINTED ORDER, not by left edge: the block's first row wraps in its
    # cell ("1.期末账面" over "价值"), and sorted by x the second line comes first.
    return (bool(_HAN.search(head_text))
            and bool(_MOVEMENT_HEAD.match(_join_words(head).replace(" ", "")))
            and bool(_OPENS_ON_A_BALANCE.match(_join_words(nxt_label).replace(" ", ""))))


# A QUALIFIER PRINTED AS A HEADING over a note's rows, and nothing else on its line: "Current",
# "Non-current", "Unsecured, considered good", "Current (unsecured, considered good)". Schedule III's
# own vocabulary for the classification of a balance; a fixed list.
_QUALIFIER_HEAD = re.compile(
    r"^\s*(?:(?:non[-\s]?current|current)\b\s*)?"
    r"(?:\(?\s*(?:(?:un)?secured\b\s*,?\s*)?(?:considered\s+(?:good|doubtful)\b)?\s*\)?)?"
    r"\s*:?\s*$", re.I)
_CAPTION_OPENS = re.compile(r"^[A-Z][a-z]")


def _heads_a_qualifier_block(head: list[Word], nxt_label: list[Word]) -> bool:
    """Whether a figure-less line is a QUALIFIER heading over the rows below rather than the first
    line of the caption under it.

    f1 prints "Current (unsecured, considered good)" over "Loans to employees", "Unsecured,
    considered good" over "Advances to suppliers" and "Current" over "Interest accrued but not due
    on borrowings", all flush with their rows and tightly set, so the wrap merge joined each onto
    the caption below: the model was sent "Unsecured, considered good Advances to suppliers". The
    qualifier is the rows' group. The heading must be nothing but the qualifier and the next line
    must open a caption of its own (a capital, then a lower-case letter)."""
    if not head or not nxt_label:
        return False
    head_text = " ".join(w.text for w in sorted(head, key=lambda w: w.bbox.x0)).strip()
    tail_text = " ".join(w.text for w in sorted(nxt_label, key=lambda w: w.bbox.x0)).strip()
    return (bool(head_text.strip(" :()")) and bool(_QUALIFIER_HEAD.match(head_text))
            and bool(_CAPTION_OPENS.match(tail_text)))


def _label_keeping_its_date(row: list[Word], label_words: list[Word],
                            value_words: list[Word], fmt=None) -> list[Word]:
    """Give a period-prefixed caption its date back, leaving the VALUES untouched.

    THE DEFECT, measured. `_scan_row` sends every numeric token to the values and DROPS any
    non-numeric token that follows one, because text after the first number is neither label nor
    value. On the Level 3 reconciliation of 2025041600195 note 51 that turns three distinct rows
    into three identical ones:

        printed                     caption   values
        At 1 January 2023           'At'      7,939   340,135   348,074
        At 31 December 2023         'At'      7,731   1,637,000  402,563  2,047,294
        At 31 December 2024         'At'      7,478   1,637,000  240,542  1,885,020

    ("December" is not merely misfiled, it is discarded: it is non-numeric and the values have
    already started.)

    WHY THAT IS WORSE THAN COSMETIC. A model answer is a CITATION — "Do NOT state a figure. You are
    locating a printed number, not reporting one" — and `note_sourced.resolve_sources` matches the
    cited caption back against these rows by containment either way after punctuation is stripped.
    `At 31 December 2024` normalises to `at31december2024`, the row's caption to `at`, and `at` is
    contained in it, so a CORRECT citation resolves to the FIRST of the three and publishes 348,074,
    the opening balance of the comparative year. It resolves, so it is not reported as unresolved:
    the answer is wrong and confident. Measured before this change, no citation reached 1,885,020.
    The same truncation disarms the guard written against it — `sub__fa_cp_level_3_total` refuses a
    closing balance with `^\\s*at\\s+\\d`, which a bare "At" cannot match.

    THE VALUES ARE DELIBERATELY NOT TOUCHED. Only the label's TEXT is rebuilt, so the value list,
    the column geometry inferred from it, and `notes_extract._is_heading`'s `if values: return None`
    guard all see exactly what they saw before. That is what bounds this change: a date numeral
    still travels in `value_words` and is still dropped downstream by the column bands, as it
    already was.

    THE RULE IS `_period_anchors`', APPLIED WHERE IT WAS MISSING. That function already had to solve
    this to find a note's period blocks, and its comment states the rule: "THE CAPTION IS THE ROW
    WITHOUT ITS FIGURES — and WITH its date, wherever the date landed. Reading the whole row would
    put a closing balance's six class amounts in the caption ...; reading only the label words would
    drop the date on a narrow table ... Excluding exactly the real figures is the one rule that
    holds for both." It used that to read an anchor and threw the caption away. This keeps it.
    """
    if not label_words or not value_words:
        return label_words
    joined = _join_words(label_words)
    headed = not _PERIOD_ONLY_LABEL.match(joined) and bool(_HEADED_PERIOD_LABEL.match(joined))
    if not headed and not _PERIOD_ONLY_LABEL.match(joined):
        return label_words
    figures = [w for w in value_words
               if not DATE_TOKEN.match(w.text.strip().strip(",.()"))]
    if len(figures) == len(value_words):
        # Nothing among the values was part of a date, so nothing was lost and there is no repair
        # to make. A row reading "At  7,939" keeps the caption it already had.
        return label_words
    if headed:
        # The heading's words interleave with the caption's by x, so the row is not re-read in x
        # order: the label stays as read and the date tokens it lost follow it, in printed order.
        taken = {id(w) for w in label_words} | {id(w) for w in figures}
        date = [w for w in sorted(row, key=lambda w: w.bbox.x0)
                if id(w) not in taken and DATE_TOKEN.match(w.text.strip().strip(",.()"))]
        return list(label_words) + date if date else label_words
    skip = {id(w) for w in figures}
    # A NIL DASH SET AMONG THE FIGURES IS A CELL, NOT A WORD OF THE CAPTION. f1 note 3's ageing
    # schedule prints "As at 31 March 2025  1,186.25  177.15  -  -  1,363.40"; rebuilt from every
    # non-figure word, the caption was "As at 31 March 2025 - -", which no dated-balance test reads
    # as a date, and both rows were dropped as header lines. Only a dash to the RIGHT of the first
    # figure is left out, so a dash inside a caption ("Disputed dues - MSME") is untouched.
    first_x = min((w.bbox.x0 for w in figures), default=None)
    if first_x is not None:
        skip |= {id(w) for w in row
                 if w.bbox.x0 > first_x and _NIL_MARK.match(w.text.strip())}
    kept = [w for w in sorted(row, key=lambda w: w.bbox.x0) if id(w) not in skip]
    return kept or label_words


def _row_box(row: list[Word]) -> BBox:
    b = row[0].bbox
    for w in row[1:]:
        b = b.union(w.bbox)
    return b


def _looks_like_header(label_words: list[Word],
                       steps: tuple[tuple[str, object], ...] = ()) -> bool:
    """A section header (e.g. "Non-current assets", "ASSETS") is a standalone label line,
    NOT a wrapped continuation — never fold it into a neighbouring valued row.

    The caption is put through the rulebook's normalisation first (minus the case fold, which
    would erase the ALL-CAPS shape being tested) so the printed decorations do not hide the
    shape: a footnote-marked banner ("ASSETS*"), a caption carrying a zero-width space, and a
    CJK sub-heading ending in the FULLWIDTH colon ("其他全面收益：") are all headers, and the
    last of those used to be read as a wrapped continuation and glued onto the row below it.
    """
    text = apply_pipeline(" ".join(w.text for w in label_words), steps,
                          exclude=("case_fold", "trailing_colon"))
    if not text:
        return True
    if text.rstrip(":").isupper():          # ALL-CAPS banners
        return True
    if text.endswith(":"):                  # "Represented by:" style headers
        return True
    return False


# Words that cannot END a finished caption ("TOTAL ASSETS LESS CURRENT …") or that can only
# CONTINUE one ("… AND CASH EQUIVALENTS", "… FOR THE YEAR"). Their presence is what separates a
# wrapped ALL-CAPS label from a genuine ALL-CAPS section banner ("ASSETS", "EQUITY").
# Bare adjectives and connectives cannot end a finished caption, so a line ending in one is a
# wrapped head. "TOTAL COMPREHENSIVE" / "LOSS FOR THE YEAR" is the case that matters most: losing
# the head leaves the tail to be mapped as the profit-or-loss bottom line it is not.
_HEAD_INCOMPLETE = re.compile(
    r"\b(less|in|and|or|of|for|to|from|with|net|total|other|that|which|current|non"
    r"|comprehensive|gross|accumulated|retained|attributable)\s*$",
    re.IGNORECASE)
_CONT_STARTS = re.compile(r"^\s*(and|or|of|for|to|in|from|with|that|which|upon)\b",
                          re.IGNORECASE)
# A line that ends on an article has the noun it introduces still to come.
_ENDS_ON_AN_ARTICLE = re.compile(r"\b(?:the|a|an)\s*$", re.IGNORECASE)
_HAN = re.compile(r"[㐀-䶿一-鿿豈-﫿]")


def _CJK_ONLY(text: str) -> bool:  # noqa: N802 - reads as a predicate at call sites
    """Text that carries Han characters and no Latin words — a translation line."""
    return bool(_HAN.search(text)) and not re.search(r"[A-Za-z]{2,}", text)


def _translates(head_words: list[Word], label_words: list[Word]) -> bool:
    """Whether a Han-only line is the translation of an English-only caption printed above it:
    one bilingual caption printed as two lines, the figures on the Chinese line.

    BYD Electronic 2024 prints its cash flow captions that way, page index 89::

        Depreciation of property, plant and equipment
        物業、廠房及設備折舊                     6   4,875,202   2,787,817

    'Depreciation of property, plant and equipment' is a caption the rulebook knows, and a known
    caption on a line of its own is a line item with no figures (the CSRC layout's empty lines —
    see `_merge_wrapped_labels`'s ``known``). So the English was emitted alone and dropped, and the
    figures were filed under 物業、廠房及設備折舊, which no line's aliases name: the cash flow's
    Depreciation line missed 4,875,202 / 2,787,817 and they were swept into Other Non-Cash Adjs.

    A CJK-only line under an English-only line is the translation of THAT line, never a caption
    of its own: a bilingual face gives every caption both scripts. A CSRC face is all Han, so its
    empty lines are untouched.
    """
    head, label = _join_words(head_words), _join_words(label_words)
    return (bool(re.search(r"[A-Za-z]{2,}", head)) and not _HAN.search(head)
            and _CJK_ONLY(label))


_OPENS_ON_A_SHARE_COUNT = re.compile(r"(?i)^\(?\d[\d,.]*\)?\s+(?:million\s+|thousand\s+|billion\s+)?shares\b")


def _is_wrapped_head(head: list[Word], cont: list[Word],
                     steps: tuple[tuple[str, object], ...] = ()) -> bool:
    """Whether an ALL-CAPS label-only line is the first line of a WRAPPED caption.

    Statement faces print both: banners that head a group ("ASSETS", "NON-CURRENT
    LIABILITIES") and long captions that wrap ("TOTAL ASSETS LESS CURRENT" / "LIABILITIES",
    "NET DECREASE IN CASH" / "AND CASH EQUIVALENTS"). Treating every ALL-CAPS line as a banner
    discards the head and leaves the valued row labelled with a meaningless tail — which then
    maps to whatever concept that tail resembles. Grammar tells them apart: a wrapped head ends
    mid-phrase, or its continuation begins with a connective.
    """
    head_text = " ".join(w.text for w in head).strip()
    cont_text = " ".join(w.text for w in cont).strip()
    if not head_text or not cont_text:
        return False
    # A caption ending in a colon INTRODUCES the rows beneath it and never wraps into them —
    # the same statement `_heads_indented_block` makes on the matrix path. Tested through the
    # rulebook's fullwidth→halfwidth fold, because a CJK sub-heading ends in "：": untested, it
    # fell to the bilingual rule below and the heading was glued onto the first row under it.
    # …UNLESS THE LINE BELOW OPENS ON A SHARE COUNT. A US balance sheet prints its share capital
    # as one caption that breaks after the par value: Apple's "Common stock and additional paid-in
    # capital, $0.00001 par value:" over "50,400,000 shares authorized; 15,116,786 and 15,550,061
    # shares" over "issued and outstanding, respectively  83,276  73,812". A count of shares is
    # never a caption's first word, so the colon introduces the rest of THIS caption, not rows.
    if _ends_with_colon(head_text, steps):
        return bool(_OPENS_ON_A_SHARE_COUNT.match(cont_text))
    # A bilingual filing prints the translation of the SAME caption on the next line. A
    # CJK-only continuation is therefore never a new banner — and without this the Chinese
    # line breaks the chain between an English wrap and the row carrying the figures.
    if _CJK_ONLY(cont_text):
        return True
    # In a bilingual filing the translation is appended to the SAME row, so the head's last
    # English word is not the row's last word. Grammar is judged on the Latin portion only.
    head_latin = re.sub(r"\s+", " ", _HAN.sub(" ", head_text)).strip()
    return bool(_HEAD_INCOMPLETE.search(head_latin)) or bool(_CONT_STARTS.match(cont_text))


# A HEADING A FACE PRINTS OVER THE ROWS BENEATH IT, with no colon and in sentence case, so neither
# `_looks_like_header` nor the banner test sees it: Lai Sun's "Equity attributable to owners of the
# Company" over "Share capital" and "Reserves". It names no section, and read as a wrapped caption it
# was glued onto the first row under it — "Equity attributable to owners of the Company Share
# capital" — which then mapped to nothing.
#
# A SCHEDULE III "Financial assets" / "Financial liabilities" heading is the same shape: printed
# alone over "(i) Investments", "(ii) Trade receivables", "(i) Borrowings", it was glued onto the
# first row under it ("Financial assets Investments", "Financial liabilities Borrowings") and the
# rows after it carried no sub-heading at all. Only the bare heading line is one: "Financial assets
# at fair value through profit or loss" (Lai Sun, PetroChina) is a caption, and `$` refuses it.
#
# Division II prints the heading NUMBERED, over numbered rows: "(b) Financial assets" over "(i)
# Investments". The heading's own enumerator is allowed for it (and only for it), and the row under
# it opens a caption of its own after its enumerator (`_opens_a_caption`, ``numbered``).
#
# The split waited on the ICON set, whose aliases were written against the joined caption: split
# off alone, "Investments" was refused by the non-current sweep as `bs_icon__group_investments`'s
# own label, reached no line, and Total assets lost it (Laurus 10511.19 -> 10201.92, Asian Paints
# 34534.49 -> 34414.67). `captions.json` now excludes the bare caption from that line, so the sweep
# takes it into {Others} exactly as it took the joined one; the bare "Trade receivables",
# "Borrowings", "Lease liabilities", "Loans" and "Other financial ..." rows already reached the same
# lines as the joined ones.
_SCHEDULE_III_FINANCIAL_HEADING = re.compile(
    r"(?i)^\W*(?:(?:[ivxl]{1,6}|[a-h])[.)]\s*)?financial\s+(?:assets|liabilities)$")
_FACE_GROUP_HEADING = re.compile(
    r"(?i)^\W*(?:(?:equity|capital\s+and\s+reserves)\s+attributable\s+to\s+(?:the\s+)?"
    r"(?:owners|equity\s+holders|shareholders|holders|ordinary\s+shareholders)\b.*)$")
# A 10-K NAMES ITS EQUITY BLOCKS THE SAME WAY, figure-less over their rows: BlackRock's 2025 balance
# sheet prints "Permanent equity", then "BlackRock, Inc. stockholders' equity", then "Common stock,
# $0.01 par value;  2  2", and both headings were glued onto the common stock's caption — no line
# matched it. A line NAMING stockholders' equity with no figure is the block's heading (its total
# prints "Total …"); one with figures is a caption, and never reaches this test.
_EQUITY_BLOCK_HEADING = re.compile(
    r"(?i)^\W*(?:(?:permanent|temporary|mezzanine)\s+equity"
    r"|(?!total\b)(?!.*\bliabilit)[A-Z0-9][\w.,&'’ -]{0,60}?\s(?:stock|share)holders['’]?\s+equity"
    r"(?:\s*\(deficit\))?)$")
# THE TWO HALVES OF AN IND AS OCI SECTION are headed the same way: "Items that will not be
# reclassified to profit or loss" over the remeasurements, "Items that will be reclassified to
# profit or loss" over the hedges and translation differences. With no colon, each was glued onto
# the first row under it — "Items that will not be reclassified to profit or loss Remeasurements of
# the net defined benefit plans" (Hindustan Unilever, both statements), the same on IndiGo, Chemplast
# Sanmar's wrapped "…profit or loss in / subsequent periods" over "- Remeasurement of defined benefit
# plans", JSW's "A (i) Items that will not be reclassified…" over "a) Remeasurement gain/(loss)…" —
# and that row reached no line. The heading is only ever printed alone; a line that also carries the
# block's figures is its subtotal, and has them beside it on the same line.
_OCI_BLOCK_HEADING = re.compile(
    r"(?i)^\W*(?:[a-h](?:[.)]\s*|\s+))?(?:\(?[ivx]{1,4}[.)]\s*)?"
    r"items?\s+that\s+(?:will|would|may)\s+(?:not\s+)?(?:subsequently\s+)?(?:be\s+)?"
    r"(?:subsequently\s+)?reclassified\s+(?:subsequently\s+)?(?:in)?to\s+(?:the\s+)?"
    r"(?:statement\s+of\s+)?profit\s+(?:or|and|&)\s+loss"
    r"(?:\s+in\s+subsequent\s+(?:periods?|years?))?\s*:?$")
# AND SCHEDULE III'S "Income", printed alone over "Revenue from operations", "Other income" and
# "Total income" (Chemplast Sanmar, IndiGo). It is the income half of the statement, but no section
# word can say so: "income" ends "Other income" and opens "Income tax", and the section vocabulary
# is matched inside captions (`services.mapping.SECTION_WORDS`). Not a heading, it was the first
# line of "Income Revenue from operations", which reached no line on either statement. A heading of
# the rows under it, as "Financial assets" is, it names no section — the rows read where they did
# when the filing printed no "Income" at all. "Expenses" is a section word, and was already split.
_SCHEDULE_III_INCOME_HEADING = re.compile(r"(?i)^\W*(?:(?:[ivxl]{1,6}|[a-h])[.)]\s*)?income$")
# …AND A FACE'S BARE "Assets", "Liabilities" OR "Expense" over the first row of its block. None is a
# section word: the section words are matched inside captions, where "assets" ends "Total assets",
# "liabilities" "Other liabilities" and "expense" "Interest expense" ("Expenses" is one, and is
# split as a banner). An unclassified balance sheet prints no current / non-current banner under
# them: BlackRock's 2025 prints "Assets" over "Cash and cash equivalents", "Liabilities" over
# "Accrued compensation and benefits", and "Expense" over "Employee compensation and benefits" in
# its statement of income; each read as the first words of the caption under it, and cash and
# compensation reached no line. A heading naming no section: the rows read where they did.
_LONE_STATEMENT_HEADING = re.compile(r"(?i)^\W*(?:assets|liabilities|expense)$")


def _is_face_group_heading(text: str) -> bool:
    """Whether a figure-less face line is a heading of the rows printed under it (see above).
    Judged on its Latin words, so a bilingual heading's translation does not hide it."""
    latin = re.sub(r"\s+", " ", _HAN.sub(" ", text or "")).strip()
    return bool(latin) and bool(_FACE_GROUP_HEADING.match(latin)
                                or _EQUITY_BLOCK_HEADING.match(latin)
                                or _SCHEDULE_III_FINANCIAL_HEADING.match(latin)
                                or _OCI_BLOCK_HEADING.match(latin)
                                or _SCHEDULE_III_INCOME_HEADING.match(latin)
                                or _LONE_STATEMENT_HEADING.match(latin)) and not (
        latin.endswith((",", "-", "–")))


def _is_numbered_face_heading(text: str) -> bool:
    """A Schedule III financial heading (`_SCHEDULE_III_FINANCIAL_HEADING`) or an OCI block heading
    (`_OCI_BLOCK_HEADING`), over rows that may be numbered themselves — "(i) Investments", "a)
    Remeasurement gain/(loss)…", "- Remeasurement of defined benefit plans"."""
    latin = re.sub(r"\s+", " ", _HAN.sub(" ", text or "")).strip()
    return bool(_SCHEDULE_III_FINANCIAL_HEADING.match(latin) or _OCI_BLOCK_HEADING.match(latin))


# The enumerator a Schedule III row opens with: "(i)", "(ii)", "(a)", "i.", "1.".
_ROW_ENUMERATOR = re.compile(r"(?i)^\(?(?:[ivxl]{1,6}|[a-h]|\d{1,2})[.)]$")
# …or the dash a filing lists a block's rows with: "- Remeasurement of defined benefit plans" under
# Chemplast Sanmar's OCI heading. Read by `_opens_a_caption` only; `_ROW_ENUMERATOR` is also what
# decides whether a row-opening token is a figure, and a dash may be one.
_ROW_BULLET = re.compile(r"^[-–•]$")


def _opens_a_caption(words: list[Word], numbered: bool = False) -> bool:
    """Whether a printed line starts a caption of its own: its first word opens with a capital
    letter and is not a connective. "Share capital" under "Equity attributable to owners of the
    Company" does; "investments designated at FVOCI" under "Equity" — the tail of one caption
    wrapped after its first word — does not. ``numbered``: the line may open with its own
    enumerator ("(i) Investments" under "(b) Financial assets") or list dash, and the word after it
    is judged — after two enumerators where Schedule III nests them: Asian Paints prints "(i) (a)
    Remeasurement of defined benefit plans" under "A. Items that will not be reclassified…"."""
    if not words:
        return False
    ordered = sorted(words, key=lambda w: w.bbox.x0)
    for _ in range(2):
        if numbered and len(ordered) > 1 and (_ROW_ENUMERATOR.match(ordered[0].text.strip())
                                              or _ROW_BULLET.match(ordered[0].text.strip())):
            ordered = ordered[1:]
    first = ordered[0].text.strip()
    text = " ".join(w.text for w in ordered)
    return bool(first[:1]) and first[:1].isupper() and not _CONT_STARTS.match(text)


def _is_one_word_banner(text: str, steps: tuple[tuple[str, object], ...]) -> bool:
    """A single-word English section banner ("Equity") — the one shape `_is_banner_line` refuses
    on its own, because it is also the first word of a wrapped caption."""
    t = (text or "").strip()
    return (len(t.split()) == 1 and not _HAN.search(t)
            and section_of_banner_only(apply_pipeline(t, steps)) is not None)


def _split_face_heading_prefix(label_words: list[Word]) -> tuple[str | None, list[Word]]:
    """``(heading, caption words)`` when a valued face row's label opens with a heading printed
    on its own line above the caption (`_is_face_group_heading`) and the next line starts a
    caption of its own; ``(None, label_words)`` otherwise. Row clustering merges a heading printed
    tight above its first row into that row, as it does a section banner (`_split_banner_prefix`)."""
    lines = _label_sub_lines(label_words)
    # …AND A HEADING NESTED IN ANOTHER: "Permanent equity" over "BlackRock, Inc. stockholders'
    # equity" over the common stock. Each is peeled off while the line under it opens a caption;
    # the innermost names the rows.
    heading = None
    while len(lines) >= 2:
        head = _join_words(_regroup_scripts(lines[0]))
        if not _is_face_group_heading(head) or not _opens_a_caption(
                lines[1], numbered=_is_numbered_face_heading(head)):
            break
        heading, lines = head, lines[1:]
    if heading is None:
        return None, label_words
    return heading, [w for line in lines for w in line]


def _continues_a_heading(held: tuple[str, list[Word]], label_words: list[Word], label: str,
                         steps: tuple[tuple[str, object], ...]) -> bool:
    """Whether a colon-ended heading line is the SECOND line of a heading whose first line was
    printed, figure-less, directly above it: "Other comprehensive income/(expense) that may be
    reclassified to" over "profit or loss in subsequent periods:". The first line names nothing
    the tests here recognise, so it was dropped and the heading was the tail alone — the same tail
    for "may be reclassified" and "will not be reclassified", so the two blocks of an OCI section
    could not be told apart. Grammar, as `_is_wrapped_head` judges it: the head ends mid-phrase,
    or the tail opens in lower case or with a connective."""
    head, head_words = held
    if not head or not label or _ends_with_colon(head, steps) or not head_words:
        return False
    if not _wrap_adjacent(_row_box(head_words), _row_box(label_words), label_words):
        return False
    head_latin = re.sub(r"\s+", " ", _HAN.sub(" ", head)).strip()
    if not head_latin:
        return False
    tail = label.strip()
    return (tail[:1].islower() or bool(_HEAD_INCOMPLETE.search(head_latin))
            or bool(_CONT_STARTS.match(tail)))


def _continues_a_banner(held: tuple[str, list[Word]] | None, label_words: list[Word], label: str,
                        steps: tuple[tuple[str, object], ...]) -> str | None:
    """The whole banner, as printed, when this figure-less face line is the SECOND line of a
    section banner whose first line was printed, figure-less, directly above it; None otherwise.

    China SCE sets every cash flow banner in a narrow caption column, so each wraps:

        CASH FLOWS FROM FINANCING   融資活動現金流量
          ACTIVITIES

    Each line was read as a banner of its own, the second replacing the first, so all three
    sections were named "ACTIVITIES" — which names no section. The mapper had no section to gate
    on (the investing rows were swept into other financing cash flows), and the request text could
    not tell the three apart: the investing total closed "ACTIVITIES", and the financing rows after
    it, read under the same name, were sent under no section at all.

    The vocabulary decides it, not the case: the two lines TOGETHER name a section, while neither
    line's English names one on its own. A tail that is a banner itself ("ASSETS" over "NON-CURRENT
    ASSETS") opens a section of its own, and a head that already names its section is complete, so
    neither is joined. A colon-ended head introduces what follows and is never continued, and the
    tail must be set tight beneath the head in the label column (`_wrap_adjacent`). Judged on the
    Latin words, because the head carries the whole Chinese banner on its own line."""
    if not held or not label or not label_words:
        return None
    head, head_words = held
    if not head or not head_words or _ends_with_colon(head, steps):
        return None
    if not _wrap_adjacent(_row_box(head_words), _row_box(label_words), label_words):
        return None

    def latin(text: str) -> str:
        return re.sub(r"\s+", " ", _HAN.sub(" ", text)).strip()

    head_latin, tail_latin = latin(head), latin(label)
    if not head_latin or not tail_latin:
        return None
    if section_of_banner(tail_latin) is not None or section_of_banner(head_latin) is not None:
        return None
    if section_of_banner(f"{head_latin} {tail_latin}") is None:
        return None
    return _join_words(_regroup_scripts([*head_words, *label_words]))


_ARABIC =re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
_LATIN = re.compile(r"[A-Za-z]")


def _script_of(text: str) -> str | None:
    """Which script a token is written in, or None for digits/punctuation that belong to
    whichever script surrounds them."""
    if _HAN.search(text):
        return "han"
    if _ARABIC.search(text):
        return "arabic"
    if _LATIN.search(text):
        return "latin"
    return None


def _label_lines(words: list[Word]) -> list[list[Word]]:
    """A label's words split back into the physical lines they were printed on.

    A merged caption arrives as line-one's words followed by line-two's, so consecutive words
    with the same vertical centre are one printed line.
    """
    if not words:
        return []
    heights = sorted(max(w.bbox.y1 - w.bbox.y0, 1e-6) for w in words)
    tol = heights[len(heights) // 2] * 0.6
    lines: list[list[Word]] = []
    cur = [words[0]]
    ref = (words[0].bbox.y0 + words[0].bbox.y1) / 2
    for w in words[1:]:
        yc = (w.bbox.y0 + w.bbox.y1) / 2
        if abs(yc - ref) <= tol:
            cur.append(w)
        else:
            lines.append(cur)
            cur = [w]
            ref = yc
    lines.append(cur)
    return lines


def _regroup_scripts(words: list[Word]) -> list[Word]:
    """Keep each language contiguous in a caption that wrapped across printed lines.

    A bilingual filing sets the two languages side by side in the label column and lets the pair
    wrap together::

        Share of other comprehensive      應佔合營公司其他
        income of joint ventures          全面收益

    Reading that in printed order — which is what merging the two lines does — splices the
    languages into each other: "Share of other comprehensive 應佔合營公司其他 income of joint
    ventures 全面收益". The figures are right and the caption is complete, but neither language is
    a phrase any more, so an alias cannot match it and a model reading it has to reassemble two
    interleaved sentences before it can decide what the line is. Grouping the runs by script
    restores both: "Share of other comprehensive income of joint ventures" followed by
    "應佔合營公司其他全面收益".

    Applied only to a caption that genuinely spans more than one line, and only when the scripts
    actually alternate more than once. A single line reading "Goodwill (商譽) impairment" is in the
    order it was written, and reordering it would be the mistake this avoids.
    """
    if len(_label_lines(words)) < 2:
        return words
    runs: list[tuple[str | None, list[Word]]] = []
    for w in words:
        s = _script_of(w.text)
        if runs and (s is None or s == runs[-1][0]):
            runs[-1][1].append(w)
        else:
            runs.append((s, [w]))
    # A leading run of digits or punctuation belongs to whatever script follows it.
    if len(runs) > 1 and runs[0][0] is None:
        runs[1][1][:0] = runs[0][1]
        runs.pop(0)
    scripts = [s for s, _ in runs if s is not None]
    # Two runs is one language after the other — already contiguous, nothing to regroup.
    if len(set(scripts)) < 2 or len(runs) <= 2:
        return words
    order: list[str] = []
    for s in scripts:
        if s not in order:
            order.append(s)
    out: list[Word] = []
    for script in order:
        for s, ws in runs:
            if s == script:
                out.extend(ws)
    return out if len(out) == len(words) else words


def _join_words(words: list[Word]) -> str:
    """Words as a caption. No space is inserted between two Han tokens: Chinese is not written
    with spaces, and one inserted between "應佔合營公司其他" and "全面收益" stops the caption
    matching the alias an ontology actually lists."""
    parts: list[str] = []
    for w in words:
        if parts and _HAN.search(w.text) and _HAN.search(parts[-1][-1:]):
            parts[-1] = parts[-1] + w.text
        else:
            parts.append(w.text)
    return " ".join(parts).strip()


# A FACE CAPTION MAY RUN TO FIVE CONTINUATION LINES before its figures. A US balance sheet prints the
# share capital as one caption carrying the par value, the shares authorised per class and the
# shares issued and outstanding per class at both dates — Alphabet 2025 sets "Class A, Class B, and
# Class C stock and additional paid-in capital, $0.001" over four more lines, the figures beside the
# last. With three, the first line was let go as a row of its own and the line was published as
# "par value per share: 300,000 shares authorized…", which names no concept. A note keeps three:
# its pages are mostly prose, and a paragraph must not be glued onto the first figure below it.
_FACE_WRAP_LINES = 5


def _wrap_reaches_a_value(rows: list[list[Word]], idx: int, fmt=None,
                          steps: tuple[tuple[str, object], ...] = (), max_lines: int = 3,
                          nil_ends: bool = False) -> bool:
    """Whether the label-only line at ``idx`` begins a caption that reaches a valued row (or, with
    ``nil_ends`` — a note — a row printed nil in every column).

    THE DEFECT THIS CLOSES, reported off the notes to a real filing: a caption that wraps over MORE
    THAN TWO lines lost everything but its tail. "Deposits paid for acquisition of" / "land use
    rights in the" / "PRC  2,500" was published as "land use rights in the PRC" — a note detail a
    reader cannot identify and the mapper cannot place.

    The wrap test required the IMMEDIATE next row to carry values, which is true of the last
    continuation line and false of every earlier one. So on a three-line caption the first line
    failed the test, was emitted as a label-only row, and was skipped.

    Bounded at ``max_lines`` continuation lines, and each STEP is still checked for tight spacing and
    label-column alignment by the caller as it walks — a note page is mostly prose, and an unbounded
    look-ahead would glue a paragraph onto the first figure beneath it.
    """
    for step in range(1, max_lines + 1):
        j = idx + step
        if j >= len(rows):
            return False
        label_words, _note, value_words = _scan_row(rows[j], fmt)
        if value_words or (nil_ends and _nil_row(label_words)):
            return True
        if not label_words:
            return False
        # A banner or a colon sub-heading introduces what follows; it never continues a caption, so
        # the chain stops here rather than reaching past it for a figure.
        text = _join_words(label_words)
        if _looks_like_header(label_words, steps) or _is_banner_line(text, steps):
            return False
        if not _wrap_adjacent(_row_box(rows[j - 1]), _row_box(rows[j]), label_words):
            return False
    return False


def _is_page_title(label_words: list[Word], page_title: str | None) -> bool:
    """Is this label line (part of) the statement TITLE the classifier matched on this page?

    A title is a label-only line sitting directly above the first item, which is the shape of a
    wrapped caption — so a filing that prints "Balance Sheet" in title case had its title folded
    onto its first line item ("Balance Sheet Cash and cash equivalents") and that row then mapped
    to nothing. ALL-CAPS titles never showed it, because ``_looks_like_header`` already refuses
    those, which is why this survived a real 367-page filing.

    Matched by containment, because the classifier reports the title as ONE string even when the
    page prints it over two lines ("Consolidated Statement of" / "Financial Position"), so each
    printed line is a fragment of it. The caller only applies this ABOVE the first valued row — the
    zone a title can occupy — so a body caption that happens to echo a word of the title is
    untouched.
    """
    if not page_title or not label_words:
        return False
    from app.services.mapping import normalize_label

    text = normalize_label(_join_words(label_words))
    return bool(text) and text in normalize_label(page_title)


#: A notes page's running header — the company and report, or the notes' own title.
_NOTES_CHROME = re.compile(
    _RUNNING_HDR.pattern + r"|notes\s+(?:forming\s+part\s+of|to)\b", re.IGNORECASE)

#: The first caption of a note table's column header ("Particulars | As at 31 March 2025 | …").
_COLUMN_HEADER_LEAD = re.compile(r"^\s*particulars\b", re.IGNORECASE)


def _titles_the_table(head: list[Word], nxt_label: list[Word]) -> bool:
    """Whether a figure-less line in a NOTE is the title of the table whose column header is
    printed directly under it — "(a) Payment to auditors", "Current (unsecured, considered good)"
    over "Particulars | As at …". Every row of that table is printed under it."""
    if not head or not nxt_label:
        return False
    text = " ".join(w.text for w in head).strip()
    lead = " ".join(w.text for w in sorted(nxt_label, key=lambda w: w.bbox.x0))
    return (bool(text) and not text.endswith((".", ",", ";")) and len(text.split()) <= 12
            and not _HAN.search(text) and bool(_LATIN.search(text))
            and not _COLUMN_HEADER_LEAD.match(text) and bool(_COLUMN_HEADER_LEAD.match(lead)))


#: A row that ENDS the block printed above it rather than starting the next: its total, or the
#: closing balance of a movement ("Balance at the end of the year").
_CLOSES_A_BLOCK = re.compile(
    r"^\s*(?:sub-?\s*total|total|closing\b"
    r"|balance\s+(?:at|as\s+at)\s+(?:the\s+)?(?:end|close)\b)", re.IGNORECASE)


def _closes(label: str, heading: str) -> bool:
    """Whether ``label`` is the closing line of the block ``heading`` heads. A closing balance is;
    a total is when it names what the heading names ("Total sale of products" under "(a) Sale of
    products") — a bare "Total", or "Total income tax expense" after a "Deferred tax" block, is
    the table's, not the block's."""
    m = _CLOSES_A_BLOCK.match(label)
    if not m:
        return False
    if not re.match(r"(?i)\s*(?:sub-?\s*)?total", m.group(0)):
        return True
    words = lambda t: {w for w in re.findall(r"[a-z]{4,}", t.lower())} - {"total"}  # noqa: E731
    return bool(words(label[m.end():]) & words(heading))


def _under_sub_heading(stack: list[tuple[float, str]], label_words: list[Word], label: str,
                       promoted: bool) -> str:
    """The sub-heading a valued note row is printed under, popping from ``stack`` (the open
    headings of `_heads_indented_rows`, outermost first) every block the row has left.

    A row indented inboard of the innermost heading is in its block. A row set flush with it is
    the block's closing line when its caption closes one — "Total sale of products", "Balance at
    the end of the year", a bare subtotal under the block — and then the block ends after it;
    otherwise it is the next line at the heading's own level ("(b) Sale of services", "Vehicle
    loans from banks" beside "Term loans from banks"), outside the block, under whatever encloses
    it. The empty string when no heading encloses the row: none is printed over it. The heading
    is the path of every open one — see `heading_path`.
    """
    if promoted or not label_words:
        under = heading_path(stack)
        if stack:
            stack.pop()
        return under
    x0 = min(w.bbox.x0 for w in label_words)
    while stack and x0 <= stack[-1][0] + _INDENT_MIN:
        if abs(x0 - stack[-1][0]) <= _INDENT_MIN and _closes(label, stack[-1][1]):
            under = heading_path(stack)
            stack.pop()
            return under
        stack.pop()
    return heading_path(stack)


class OpenHeadings(str):
    """The sub-heading still open at the foot of a page — the string `carry_group` always was —
    carrying the headings `_heads_indented_rows` had open, so the next page continues the blocks
    rather than only their caption. f1's payment-to-auditors table breaks after "As auditor": on
    the next page "In other capacity" closes that block and the table's "Total" is the title's,
    "(a) Payment to auditors", which only the open headings know."""

    stack: tuple[tuple[float, str], ...]

    def __new__(cls, text: str, stack) -> "OpenHeadings":
        obj = super().__new__(cls, text)
        obj.stack = tuple(stack)
        return obj


def heading_path(stack: list[tuple[float, str]]) -> str:
    """The open headings as ONE caption, outermost first: "Non-current (unsecured, considered
    good) / Provision for employee benefits". The innermost alone would send note 19's two
    "Gratuity" rows — one per table, each under the same "Provision for employee benefits" —
    with nothing to tell them apart."""
    return " / ".join(text for _x, text in stack)


# A CAPTION LINE THAT IS ONLY A BRACKETED NOTE REFERENCE: "(refer note 11)", "(Note 6)".
_REFERENCE_ONLY = re.compile(r"^[(（]\s*(?:(?:refer|see)\s+)?notes?\b[^()（）]*[)）]$",
                             re.IGNORECASE)


def _continues_as_a_reference(prev: list[Word], row: list[Word], label_words: list[Word],
                              fmt, steps) -> bool:
    """Whether a valued row captioned only by a bracketed note reference is the last line of the
    caption printed, without figures, directly above it.

    f1's cash flow statement prints "Cash and cash equivalents at the end of the year" over
    "(refer note 11)   1,023.13   824.56". The first line is a complete caption, so the wrap
    merge (rightly) refuses to fold it forward as an unfinished head, and the figures were filed
    under "(refer note 11)" alone — which the residual swept into other financing cash flows
    (-1,375.77 against the (2,398.90) the statement prints). A reference names no line item of its
    own, so a valued row captioned by nothing else belongs to the figure-less caption above it, when
    that caption is a line (not a banner) set directly above it.
    """
    if not _REFERENCE_ONLY.match(_join_words(label_words).strip()):
        return False
    prev_labels, prev_note, prev_values = _scan_row(prev, fmt)
    if prev_values or not prev_labels or prev_note is not None:
        return False
    if _looks_like_header(prev_labels, steps) or _any_banner_line(prev_labels, steps):
        return False
    return _wrap_adjacent(_row_box(prev), _row_box(row), label_words)


def _caption_above_figures(above: list[Word], row: list[Word], fmt=None) -> bool:
    """Whether `above` is a caption-only line whose figures are `row`, set half a line below it.

    The wrapped-caption layout: the figures sit on the baseline between a caption's two lines, so
    they are lower than its first line by LESS than a line's height. A caption one full line up is
    an empty line item of its own and is left alone.
    """
    # A NOTE REFERENCE ON THE CAPTION'S FIRST LINE DOES NOT MAKE IT A HEADING. An Indian face prints
    # the note number on a wrapped caption's FIRST line and the figures between its two lines:
    # Hindustan Unilever 2024-25 sets "Total outstanding dues of creditors other than micro
    # enterprises  22" / "10,767  9,926" / "and small enterprises" in both balance sheets, and the
    # row was lost whole — its figures had no caption, and the second line was folded onto "Other
    # financial liabilities" (825). `row` is figures alone, so a heading whose items print captions
    # of their own never reaches this test.
    # This pass scans a row without the page's note column, so the note number arrives as a
    # "figure": it is one when it is note-shaped and printed left of every figure of `row`, in the
    # column the note numbers of the face stand in.
    label_words, note_ref, value_words = _scan_row(above, fmt)
    if not label_words:
        return False
    if value_words:
        figures_from = min((w.bbox.x0 for w in row if _num(w.text, fmt) is not None), default=None)
        if figures_from is None or not all(_is_note_number(w.text) and w.bbox.x1 < figures_from
                                           for w in value_words):
            return False
    head, figures = _row_box(above), _row_box(row)
    line_h = max(head.y1 - head.y0, 1e-4)
    return 0 < figures.y0 - head.y0 < 0.9 * line_h


def _merge_wrapped_labels(rows: list[list[Word]], fmt=None,
                          steps: tuple[tuple[str, object], ...] = (),
                          page_title: str | None = None,
                          known: frozenset[str] = frozenset(),
                          on_face: bool = True) -> list[list[Word]]:
    """Fold a label-only line into the following valued row when the two are clearly one
    wrapped label: tight vertical spacing *and* left-alignment inside the label column.

    Conservative on purpose — a wrong merge corrupts a label. A label-only line that reads
    like a section header, that is the page's own statement title, or that is loosely spaced /
    mis-aligned, is left untouched (the main loop then simply skips it, as before).

    ``known`` IS WHAT SEPARATES A WRAP FROM AN EMPTY LINE ITEM, and geometry cannot. A CSRC
    balance sheet prints every template line whether the filer uses it or not, so 衍生金融资产
    and 应收票据 stand there with no figures at all — and on that filing the intra-cell leading
    equals the row pitch, so a label-only row a full row above the figures is spaced exactly like
    a caption's continuation. Both merged into the next valued row and the mapper was handed
    "衍生金融资产应收票据应收账款" holding 应收账款's figures: three captions read as one, and the
    two empty lines silently gone.

    What tells them apart is MEANING, not shape. A wrapped first line is an incomplete fragment —
    "Property, plant and", "负债和所有者权益（或" — while an empty line item is a complete caption
    the rulebook recognises. English already has a grammar test for the same question
    (:func:`_is_wrapped_head`); Chinese has no whitespace to reason about, so the rulebook's own
    vocabulary is the evidence (``services.mapping.known_captions``).

    Empty by default, which is exactly the behaviour that was here before: a caller with no
    rulebook merges on geometry alone. The failure direction is also the safe one — a complete
    caption wrongly refused a merge is emitted as its own valueless row, which is what every
    unmergeable label-only row already becomes, whereas a wrong merge destroys a caption and
    files a figure under it.
    """
    out: list[list[Word]] = []
    pending: list[Word] = []
    seen_value = False
    # IN A NOTE, THE PAGE'S OWN CAPTIONS ARE VOCABULARY TOO, for one question only: whether a short
    # fragment under a valued row is the rest of that row's caption. A CAS note sets a three-line
    # caption in a narrow cell with its figures on the MIDDLE line — 600990's bills receivable,
    # 商业 / 承兑 75,207,545.19 / 汇票 — so the third line stands between two rows and was folded
    # forward: "商业承兑", "汇票银行承兑", "汇票合计". The same page prints 商业承兑汇票 and 银行承兑汇票
    # whole, in the next table. Lines of four Han characters or more, so a bare fragment such as
    # 汇票 is never itself the evidence.
    page_vocab: frozenset[str] = frozenset()
    if not on_face:
        lines: set[str] = set()
        for r in rows:
            text = _join_words(_scan_row(r, fmt)[0])
            if len(_HAN.findall(text)) >= 4:
                norm = normalize_label(apply_pipeline(text, steps))
                if norm:
                    lines.add(norm)
        page_vocab = frozenset(lines)
    # THE CAPTION LAST FOLDED ONTO A ROW THAT PRINTS NO CAPTION OF ITS OWN, with that row's box — a
    # caption that STRADDLES its figures. See the branch after the valued-row one.
    straddle: tuple[list[Word], BBox] | None = None
    for idx, row in enumerate(rows):
        label_words, note_ref, value_words = _scan_row(row, fmt)
        # ON A MAINLAND FACE, A LINE SET RIGHT OF THE PENDING CAPTION'S LAST LINE STARTS A CAPTION
        # OF ITS OWN — the layout wraps to the left; see `_HANG_MIN`.
        if (on_face and pending and label_words
                and _indented_past_the_pending_line(pending, label_words)):
            out.append(pending)
            pending = []
        # THE PAGE'S FOLIO ENDS A PENDING CAPTION; it is not that caption's figure. 000685's parent
        # income statement printed 以摊余成本计量的金融资产终止确认收益（损失以“-”号填列） blank at the
        # foot of the page, and its page number "143" was read as the line's prior-year figure.
        if pending and not label_words and _is_folio_row(row, fmt):
            out.append(pending)
            out.append(row)
            pending = []
            straddle = None
            continue
        # IN A NOTE, A ROW PRINTED NIL IN EVERY COLUMN ENDS ITS CAPTION as a row of figures does:
        # f1 note 10's "(ii) Undisputed trade / receivables - which have / significant increase
        # in credit / risk  -  -  -" is one row, and its head is no longer lost. See `_nil_row`.
        if value_words or (not on_face and pending and _nil_row(label_words)):
            # A ROW THAT OPENS ITS OWN LINE DOES NOT INHERIT A PENDING FRAGMENT — see
            # `_opens_its_own_line`. Its enumeration says it starts a line of the statement, so
            # whatever label-only text is still pending above it belongs to something else.
            #
            # This is where the vocabulary runs out. `known`/`_CAS_FACE_CAPTIONS` stops a
            # recognised caption from being eaten, and cannot stop 7.其他 — "other" is too generic
            # to admit to that list. So 7.其他, printed with no figure because the statutory layout
            # prints every line, was read as a wrapped head and folded onto the line beneath:
            # 7.其他六、综合收益总额 on all three mainland filings, and
            # 7.其他归属于少数股东的其他综合收益的税后净额七、综合收益总额 on 300319.
            #
            # DECIDED ON THE VALUED ROW, not by refusing the fragment a forward fold. An enumerated
            # caption may legitimately wrap forward — 四、汇率变动对现金及现金等价物的影 / 响 sets
            # its figures beside the TAIL — and vetoing that cost
            # `cf_financing__net_foreign_exchange_difference` all four of its slots on 300319.
            # Asking the row that HAS the figures keeps both: the fragment still reaches a caption
            # that needs it, and a caption that does not need it no longer takes it.
            # When the row beneath is NOT enumerated (归属于少数股东的其他综合收益的税后净额 under
            # 7.其他), this cannot fire; a face then recognises the catch-all itself — see
            # `_is_enumerated_other`.
            if pending and _opens_its_own_line(label_words):
                out.append(pending)
                pending = []
            # A FACE HEADING STILL PENDING when the first row under it arrives is that row's
            # heading, not its caption's first line. A one-line heading never gets here — the wrap
            # test below refuses to fold one over a row that opens a caption of its own — but a
            # heading that itself wraps does: Chemplast Sanmar's "Items that will not be
            # reclassified to profit or loss in" / "subsequent periods" is only a heading once its
            # two lines are joined, and was folded whole onto "- Remeasurement of defined benefit
            # plans". Not when the heading reads unfinished: "Equity attributable to" / "owners of
            # the" over "Parent 12,345" is one caption.
            if on_face and pending and label_words:
                held = _join_words(_scan_row(pending, fmt)[0])
                if (_is_face_group_heading(held) and not _HEAD_INCOMPLETE.search(held)
                        and not _ENDS_ON_AN_ARTICLE.search(held)
                        and _opens_a_caption(label_words,
                                             numbered=_is_numbered_face_heading(held))
                        and not _translates(_scan_row(pending, fmt)[0], label_words)):
                    out.append(pending)
                    pending = []
            # A PENDING CAPTION THAT IS ALREADY COMPLETE is a line item of its own, not the head of
            # this row's caption. The known-caption test above runs on each printed line; a blank
            # caption that itself WRAPS — 处置子公司及其他营业单位收到的 / 现金净额 on 300319 — is only
            # complete once its two halves are joined, and was then folded onto the next row:
            # "处置子公司及其他营业单位收到的现金净额收到其他与投资活动有关的现金".
            # …UNLESS THIS ROW IS ITS TRANSLATION. A bilingual HKEX face prints the English caption
            # on one line and the Chinese beneath it, beside the figures: the pair is ONE caption,
            # and an English half the vocabulary knows is still only half of it. MEASURED on BYD
            # Electronic 2024 once 'Purchases of items of property, plant and equipment' became an
            # alias: the English line was let go as a row of its own and the figures kept only
            # 購買物業、廠房及設備項目.
            if (pending and label_words
                    and (_is_known_caption(_scan_row(pending, fmt)[0], steps, known)
                         or (on_face and _is_enumerated_other(_scan_row(pending, fmt)[0]))
                         # …or one the CAS sign note closes — see `_closed_by_its_sign_note`.
                         or _complete_by_its_sign_note(pending, fmt))
                    and not _translates(_scan_row(pending, fmt)[0], label_words)):
                out.append(pending)
                pending = []
            # A BRACKETED NOTE REFERENCE PRINTED AS THE LAST LINE of a caption that is already
            # complete on the line above — see `_continues_as_a_reference`.
            if (not pending and out and label_words
                    and _continues_as_a_reference(out[-1], row, label_words, fmt, steps)):
                pending = out.pop()
            # FIGURES WITH NO CAPTION OF THEIR OWN, half a line below a caption that has none: the
            # caption's first line, its figures set between it and its second line. A complete
            # caption is let go into `out` above — `_is_known_caption` cannot tell 公允价值变动收益
            # （损失以“－”号填 from the complete caption it opens — and without it the figures had
            # no caption at all and the row was lost.
            if (not pending and out and not label_words
                    and _caption_above_figures(out[-1], row, fmt)):
                pending = out.pop()
            straddle = ((list(pending), _row_box(row))
                        if pending and not label_words else None)
            out.append(pending + row if pending else row)
            pending = []
            seen_value = True
            continue
        # A CAPTION WRAPPED AROUND ITS OWN FIGURES. A table cell whose caption runs to two lines
        # sets its figures on the line BETWEEN them, and the second line was folded FORWARD onto
        # the next row's caption: 迈捷 300319 printed 深圳市特发信息技术服务有 / figures / 限公司, and
        # the payables table came out with "深圳市特发信息技术服务有" and "限公司深圳特发东智科技有限
        # 公司". The line below belongs to the caption above when that caption was folded onto a row
        # printing none of its own, it starts where that caption starts, and it sits as close below
        # the figures as the caption sits above them — the geometry of one cell, centred.
        if (straddle is not None and label_words and note_ref is None and out and not pending
                and not _opens_its_own_line(label_words)
                and not _is_known_caption(label_words, steps, known)):
            head, figures_box = straddle
            head_box, tail_box = _row_box(head), _row_box(row)
            above = figures_box.y0 - head_box.y0
            below = tail_box.y0 - figures_box.y0
            line_h = max(head_box.y1 - head_box.y0, 1e-4)
            # BETWEEN two consecutive lines, not a line of its own: the figures sit less than a line
            # below the head. Prose is left-aligned and evenly spaced too, and without this bound
            # a policy paragraph on 1966 took the heading printed under it ("…the Group of
            # Investment properties").
            # …OR IT STARTS LEFT OF THE HEAD, INSIDE THE HEAD'S CELL. A CAS movement table sets a
            # bracketed caption in a narrow first column, the bracket indented and the cell's second
            # line at the column's edge: 000883 printed "（1）计" at x 0.156, its figures, then "提"
            # at x 0.095 — and the model was sent "（1）计" twice (depreciation and impairment), with
            # nothing to tell 计提 from anything else. A note only: a face's captions are what the
            # mapper's aliases were written against.
            aligned = abs(tail_box.x0 - head_box.x0) <= 0.01 or (
                not on_face and tail_box.x0 < head_box.x0 and tail_box.x1 <= head_box.x1 + 0.01)
            if (aligned and 0 < below and 0 < above < 0.9 * line_h
                    and abs(below - above) <= 0.5 * line_h):
                consumed = {id(w) for w in head}
                rest = [w for w in out[-1] if id(w) not in consumed]
                out[-1] = head + label_words + rest
                straddle = None
                continue
        straddle = None
        if not seen_value and _is_page_title(label_words, page_title):
            out.append(pending + row if pending else row)   # chrome: never a caption's head
            pending = []
            continue
        # A TAIL FOLDS THE OTHER WAY. Everything below folds a label-only line FORWARD into the
        # valued row beneath it, which is the shape of a caption whose figures are printed beside
        # its LAST line. The mainland equity block is the other shape — the figures are beside the
        # FIRST line and the caption's remainder is printed under them:
        #
        #     归属于母公司所有者权益        11,403,438,067.08   10,191,406,155.95
        #     （或股东权益）合计
        #     少数股东权益                  -6,932,502.17        15,213,296.92
        #     所有者权益（或股东权          11,396,505,564.91   10,206,619,452.87
        #     益）合计
        #
        # Folded forward, the tail of one caption was glued onto the head of the next and the
        # mapper was handed "（或股东权益）合计少数股东权益" holding the minority interest, while the
        # parent's equity total kept the truncated 归属于母公司所有者权益 and matched nothing. Both
        # shapes have IDENTICAL geometry, so a tail is recognised on its own words and never on
        # spacing — see :func:`_looks_like_wrapped_tail`.
        tail = bool(label_words) and note_ref is None and _looks_like_wrapped_tail(
            apply_pipeline(_join_words(label_words), steps))
        # …OR THE CAPTION ABOVE IT IS INCOMPLETE WITHOUT IT — see
        # `_completes_the_caption_above`. Asked only where the row above already HAS its figures
        # (the mainland shape, where the caption's remainder is printed under them) and only with
        # nothing pending, so this cannot pre-empt the forward-fold of a caption still waiting for
        # a value of its own.
        if not tail and label_words and note_ref is None and out and not pending:
            prev_label, _prev_note, prev_values = _scan_row(out[-1], fmt)
            tail = bool(prev_values and prev_label) and _wrap_adjacent(
                _row_box(out[-1]), _row_box(row), label_words) and (
                    _completes_the_caption_above(prev_label, label_words, steps, known)
                    or (bool(page_vocab) and len(_HAN.findall(_join_words(label_words))) <= 3
                        and _completes_the_caption_above(prev_label, label_words, steps,
                                                         known | page_vocab)))
        # …OR, ON A FACE, THE CAPTION ABOVE IS PLAINLY UNFINISHED IN ENGLISH — see
        # `_english_tail_of_the_row_above`. The vocabulary test above cannot see it: the joined
        # caption of a Schedule III subtotal is rarely a known alias.
        if not tail and on_face and label_words and note_ref is None and out and not pending:
            prev_label, _prev_note, prev_values = _scan_row(out[-1], fmt)
            # A caption ending on a semicolon is no column header, whose dates are what
            # `_prints_an_amount` keeps out, so its figures may be as small as BlackRock's
            # common stock, "2 2".
            figures = _prints_an_amount(prev_values, fmt) or (
                bool(prev_values) and _join_words(prev_label).strip().endswith((";", "；")))
            tail = figures and bool(prev_label) and _wrap_adjacent(
                _row_box(out[-1]), _row_box(row), label_words) and _english_tail_of_the_row_above(
                    prev_label, label_words, steps, known)
        # A FACE HEADING IS NO CAPTION'S TAIL, whichever test above took it for one: it heads the
        # rows printed under it. JSW Steel's standalone profit and loss prints "Total (A) (44)
        # 2,174" and then "B i) Items that will be reclassified to profit or loss", and the heading
        # was spliced into the total's caption — "Total (A) B i) Items that will be reclassified…".
        if tail and on_face and _is_face_group_heading(_join_words(label_words)):
            tail = False
        if tail and pending and _wrap_adjacent(_row_box(pending), _row_box(row), label_words):
            # The head is still in `pending`, waiting for figures that are printed further down.
            # Completing the caption HERE is what lets the known-caption veto below see it whole:
            # 所有者权益（或股东权 alone is no caption anyone recognises, so it folded forward onto
            # the next line item and took 益）合计 with it — "所有者权益（或股东权益）合计实收资本
            # （或股本）", one row where the filing printed two.
            pending = pending + row
            if _is_known_caption(pending, steps, known) or _complete_by_its_sign_note(pending, fmt):
                out.append(pending)
                pending = []
            continue
        if tail and not pending and out:
            prev_labels, _prev_note, prev_values = _scan_row(out[-1], fmt)
            if (prev_values and prev_labels
                    and _wrap_adjacent(_row_box(out[-1]), _row_box(row), label_words)):
                # SPLICED IN AFTER THE PREVIOUS LABEL, not appended to the row. ``_scan_row`` reads
                # a row in LIST order and stops treating words as label once the value columns
                # begin, so a tail appended at the end lands past them and is silently dropped —
                # which is what happened to （或股东权益）合计 and 益）合计 the first time this was
                # written: the glue was gone and so was the caption's other half.
                consumed = {id(w) for w in prev_labels}
                rest = [w for w in out[-1] if id(w) not in consumed]
                out[-1] = prev_labels + label_words + rest
                continue

        # ON A MAINLAND FACE, THE LINE HUNG UNDER A VALUED CAPTION IS ITS SECOND LINE — see
        # `_hung_tail_of_the_row_above`: "支付其他与经营活动有关现" over "金", which otherwise took the
        # next caption ("金经营活动现金流出小计").
        if (on_face and not pending and out and label_words and note_ref is None
                and _hung_tail_of_the_row_above(out[-1], label_words,
                                                rows[idx + 1] if idx + 1 < len(rows) else None,
                                                fmt, steps, known)):
            prev_labels = _scan_row(out[-1], fmt)[0]
            consumed = {id(w) for w in prev_labels}
            rest = [w for w in out[-1] if id(w) not in consumed]
            out[-1] = prev_labels + label_words + rest
            continue
        # A TAIL BETWEEN TWO TOP-ALIGNED ROWS OF A NOTE. A CAS note whose captions wrap in a narrow
        # cell sets each row's figures beside its caption's FIRST line, so the second line stands
        # alone between two valued rows — 600990's 坏账准备的情况 prints 按单项计提坏 / 账准备 /
        # 按组合计提坏 / 账准备 / 其中：账龄组 / 合 / 合计, and folded forward each tail joined the
        # NEXT caption: "账准备按组合计提坏", "账准备其中：账龄组", "合合计". It is the row above's
        # when both rows print their own caption on their figures' line, the three captions start
        # at one edge, and the line is a Han fragment that opens no line of its own.
        if (not on_face and not pending and out and label_words and note_ref is None
                and _tail_between_top_aligned_rows(out[-1], row, label_words,
                                                   rows[idx + 1] if idx + 1 < len(rows) else None,
                                                   fmt, steps, known)):
            prev_labels = _scan_row(out[-1], fmt)[0]
            consumed = {id(w) for w in prev_labels}
            rest = [w for w in out[-1] if id(w) not in consumed]
            out[-1] = prev_labels + label_words + rest
            continue
        if pending and _opens_its_own_line(label_words):
            out.append(pending)
            pending = []
        # …and the same on a label-only line: a pending caption that is complete does not take the
        # next caption's first line as its continuation.
        if (pending and label_words
                and (_is_known_caption(_scan_row(pending, fmt)[0], steps, known)
                     or (on_face and _is_enumerated_other(_scan_row(pending, fmt)[0]))
                     or _complete_by_its_sign_note(pending, fmt))):
            out.append(pending)
            pending = []
        # Label-only (or note-only) line: candidate wrapped-label continuation.
        nxt = rows[idx + 1] if idx + 1 < len(rows) else None
        is_wrap = (
            nxt is not None
            and label_words
            and note_ref is None
            # A COMPLETE CAPTION IS A LINE ITEM, not the head of a wrap — see ``known`` — unless
            # the next line is its Chinese translation, printed beside the figures (`_translates`).
            and (not _is_known_caption(label_words, steps, known)
                 or _translates(label_words, _scan_row(nxt, fmt)[0]))
            # …and on a face, an enumerated 其他 is one too — see `_is_enumerated_other`.
            and not (on_face and _is_enumerated_other(label_words))
            # …and so is a caption the CAS sign note closes — see `_closed_by_its_sign_note`.
            and not _closed_by_its_sign_note(_join_words(label_words))
            # A LINE THAT CLOSES A BRACKET IT NEVER OPENED IS A TAIL, and a tail is never the head of
            # the caption beneath it. Where the rules above found it no caption to finish, it stands
            # alone: 600990's supplement breaks 经营性应付项目的增加（减少以 / “－”号填列） across a page,
            # and the tail opening the next page was folded onto 其他（合同资产）, which then mapped
            # nothing while the payables movement kept its truncated head. Standing alone, it is the
            # page's first body row, where `_caption_continued_from_the_previous_page` looks for it.
            and not _closes_a_bracket_it_never_opened(
                apply_pipeline(_join_words(label_words), steps))
            # An ALL-CAPS banner is not a continuation — unless grammar shows the caption
            # actually wraps into the next line (see `_is_wrapped_head`).
            # `_looks_like_header` accepts only ALL-CAPS or a trailing colon, so a filing that
            # prints "Current assets" in title case — or the CJK half of a bilingual banner — was
            # taken for a wrapped-label continuation and folded into the first item beneath it,
            # losing the section for the whole block. A recognised banner is not a continuation.
            and (not (_looks_like_header(label_words, steps)
                      or _any_banner_line(label_words, steps))
                 or _is_wrapped_head(label_words, _scan_row(nxt, fmt)[0], steps))
            # …AND A NOTE TABLE'S COLUMN HEADER IS NOT A CAPTION'S HEAD — see
            # `_is_note_column_header`. Unconditional, with no `_is_wrapped_head` escape: a header
            # naming the measure columns is never the first line of a line item's name.
            and not _is_note_column_header(label_words, steps)
            # …and is not a row of nil dashes, which is a whole row — see `_nil_row`.
            and not _nil_row(label_words)
            # …and the caption reaches a figure. Not necessarily on the NEXT row: a caption may
            # wrap over three or more lines, and requiring the value immediately dropped every line
            # but the last two (see `_wrap_reaches_a_value`).
            and _wrap_reaches_a_value(rows, idx, fmt, steps, nil_ends=not on_face,
                                      max_lines=_FACE_WRAP_LINES if on_face else 3)
            and (_wrap_adjacent(_row_box(row), _row_box(nxt), _scan_row(nxt, fmt)[0])
                 # …or, on a bilingual face, each script's halves are — see
                 # `_wrap_adjacent_by_script`.
                 or (on_face and _wrap_adjacent_by_script(label_words, _scan_row(nxt, fmt)[0])))
            # IN A NOTE, A HEADING OVER INDENTED ROWS is not their caption's first line — see
            # `_heads_indented_rows`. Faces are left as they were: their captions are what the
            # mapper's aliases were written against.
            # ON A FACE, A NUMBERED HEADING OVER INDENTED ROWS — see `_heads_numbered_face_block`.
            and not (on_face and _heads_numbered_face_block(pending + label_words,
                                                            _scan_row(nxt, fmt)[0]))
            # ON A FACE, A HEADING OF THE ROWS BENEATH IT — see `_is_face_group_heading`.
            and not (on_face and not pending
                     and _is_face_group_heading(_join_words(label_words))
                     and _opens_a_caption(
                         _scan_row(nxt, fmt)[0],
                         numbered=_is_numbered_face_heading(_join_words(label_words))))
            and (on_face or not (_heads_indented_rows(label_words, _scan_row(nxt, fmt)[0])
                                 or _titles_the_table(label_words, _scan_row(nxt, fmt)[0])
                                 or _heads_a_movement_block(label_words,
                                                            _scan_row(nxt, fmt)[0])
                                 or _heads_a_qualifier_block(label_words,
                                                             _scan_row(nxt, fmt)[0])))
        )
        # …AND A BLANK CAPTION WHOSE SECOND LINE HANGS LEFT OF IT is one caption, whether or not a
        # figure follows within reach — see `_blank_head_hung_over`.
        if (not is_wrap and on_face and label_words and note_ref is None
                and _blank_head_hung_over(label_words, rows, idx, fmt, steps, known)):
            is_wrap = True
        if is_wrap:
            pending = pending + row
        else:
            out.append(pending + row if pending else row)
            pending = []
    if pending:                                          # trailing label-only text, no value
        out.append(pending)
    return out


# ── A MAINLAND FACE WRAPS ITS CAPTIONS TO THE LEFT ────────────────────────────────────────────
#
# A CAS statement indents each caption by its level (收到其他与投资活动有关的现金 under its banner,
# 以摊余成本计量的金融资产终止确认收益 under 其中：) and sets every caption's SECOND line back at the
# caption column's left edge — a hanging indent the other way round from an English one:
#
#     处置子公司及其他营业单位                       ← first line, indented (x 0.169)
#   收到的现金净额                                   ← its second line, at the edge (x 0.151)
#     收到其他与投资活动有关的                       ← the NEXT caption, indented again
#   现金
#       投资活动现金流入小计      9,174,713.00
#
# The merge judged a wrap by left alignment within 0.06 and by whether the caption reached a figure
# in three lines, and neither is the layout's own rule: a blank two-line caption above a blank
# two-line caption reaches no figure, so its head was dropped and its tail folded onward —
# 600990 and 000685 published "收到的现金净额收到其他与投资活动有关的现金投资活动现金流入小计"
# holding the subtotal's figures; 688411's parent statement put 净敞口套期收益's figures under
# "融资产终止确认收益净敞口套期收益" and swept them into other operating expenses; 000685 dropped the
# head 以摊余成本计量 (0.124 left of its tail, past the 0.06) and the page number took its place.
#
# The rule, read by POSITION: a line set LEFT of the line above it (by more than a character's
# slack and less than a few indent steps) continues it; a line set RIGHT of a continuation line
# starts a caption of its own. Han captions only — a bilingual HKFRS face (1966) wraps to the RIGHT,
# "Changes in fair value of investment 投資物業公允值變動" over "properties, net 淨額" — and never a
# known caption, an enumerated line or a banner, which say for themselves where a line starts.
_HANG_MIN = 0.008
_HANG_MAX = 0.15


def _han_line(words: list[Word]) -> bool:
    """A caption line in Han script alone — the layout `_HANG_MIN` describes."""
    # No Latin and no ASCII digits: a face caption's own lines are words, and a line carrying
    # "年03 009、" is a table's cell text on a page read as a face (000685's related-party pages).
    text = _join_words(words)
    return bool(_HAN.search(text)) and not _LATIN.search(text) and not re.search(r"[0-9]", text)


def _last_line(words: list[Word]) -> list[Word]:
    """The bottom printed line of a (possibly wrapped) caption's words."""
    if not words:
        return []
    bottom = max(w.bbox.y0 for w in words)
    height = max(w.bbox.y1 - w.bbox.y0 for w in words)
    return [w for w in words if w.bbox.y0 >= bottom - 0.5 * height]


def _hangs_left_of(above: list[Word], below: list[Word]) -> bool:
    """Whether ``below`` is set as the hanging continuation of ``above``: the next printed line,
    starting left of it by a hanging indent, both in Han script."""
    if not above or not below or not (_han_line(above) and _han_line(below)):
        return False
    dx = min(w.bbox.x0 for w in above) - min(w.bbox.x0 for w in below)
    return _HANG_MIN < dx <= _HANG_MAX and _tight_below(_row_box(above), _row_box(below))


def _indented_past_the_pending_line(pending: list[Word], label_words: list[Word]) -> bool:
    """Whether this line starts a new caption because it is set RIGHT of the pending caption's
    last line — see `_HANG_MIN`. Measured over the eleven mainland filings' faces before this rule:
    every Han line the merge had joined onto a Han line set left of it was the next caption or a
    column-header fragment of an equity statement, never the same caption's continuation."""
    last = _last_line(pending)
    if not last or not label_words or not (_han_line(last) and _han_line(label_words)):
        return False
    dx = min(w.bbox.x0 for w in label_words) - min(w.bbox.x0 for w in last)
    return _HANG_MIN < dx <= _HANG_MAX


def _starts_by_itself(label_words: list[Word], steps, known) -> bool:
    """A line that says for itself it starts a line of the statement."""
    # A COLUMN HEADER is no caption's head: "项目 本期发生额 上期发生额" over a cash-flow note's
    # first row, on a page read as a face.
    if any(w.text.strip() in ("项目", "項目") or _opens_with_period(w.text) for w in label_words):
        return True
    return (_is_known_caption(label_words, steps, known) or _opens_its_own_line(label_words)
            or _is_enumerated_other(label_words) or _looks_like_header(label_words, steps)
            or _any_banner_line(label_words, steps) or _is_note_column_header(label_words, steps))


def _blank_head_hung_over(row_label: list[Word], rows: list[list[Word]], idx: int,
                          fmt, steps, known) -> bool:
    """Whether a figure-less caption line at ``idx`` and the line(s) hung under it are ONE caption:
    the next line hangs left of it, and the caption ends where a line is set back to the right, a
    line carries figures, or nothing more is printed — at most three continuation lines."""
    if idx + 1 >= len(rows):
        return False
    nxt_label, nxt_note, nxt_values = _scan_row(rows[idx + 1], fmt)
    if nxt_note is not None or not _hangs_left_of(row_label, nxt_label):
        return False
    # A lone character is no caption's first line: an equity statement's column header prints
    # 其 / 他 one character a line.
    if len(_join_words(row_label).strip()) < 2:
        return False
    if _starts_by_itself(row_label, steps, known) or _starts_by_itself(nxt_label, steps, known):
        return False
    if nxt_values:
        return True
    edge = min(w.bbox.x0 for w in nxt_label)
    above = nxt_label
    for j in range(idx + 2, min(idx + 5, len(rows))):
        label, _note, values = _scan_row(rows[j], fmt)
        if not label:
            return True
        x0 = min(w.bbox.x0 for w in label)
        if x0 - edge > _HANG_MIN:
            return True
        if abs(x0 - edge) > _HANG_MIN or not _tight_below(_row_box(above), _row_box(label)):
            return False
        if values:
            return True
        above = label
    return idx + 2 >= len(rows)


def _hung_tail_of_the_row_above(prev: list[Word], label_words: list[Word],
                                after: list[Word] | None, fmt, steps, known) -> bool:
    """Whether a figure-less line is the hanging second line of the valued caption above it —
    "支付其他与经营活动有关现 89,365,652.61" over "金", the next caption indented again."""
    prev_label, _pn, prev_values = _scan_row(prev, fmt)
    if not (prev_label and prev_values):
        return False
    head = _last_line(prev_label)
    if len(head) != len(prev_label):
        return False                              # the caption above already wrapped
    if not _hangs_left_of(head, label_words) or len(_join_words(label_words)) > 16:
        return False
    if _starts_by_itself(label_words, steps, known) or _is_known_caption(prev_label, steps, known):
        return False
    if after is None:
        return True
    after_label, _an, after_values = _scan_row(after, fmt)
    if not after_label and after_values:
        return False          # figures set under this line: it is the head of a straddled caption
    return not after_label or (min(w.bbox.x0 for w in after_label)
                               - min(w.bbox.x0 for w in label_words) > _HANG_MIN)


def _tail_between_top_aligned_rows(prev: list[Word], row: list[Word], label_words: list[Word],
                                   nxt: list[Word] | None, fmt=None,
                                   steps: tuple[tuple[str, object], ...] = (),
                                   known: frozenset[str] = frozenset()) -> bool:
    """Whether a label-only line of a NOTE is the second line of the caption above it, in a table
    that sets each row's figures beside the caption's first line — see the call site."""
    if nxt is None:
        return False
    prev_label, _pn, prev_values = _scan_row(prev, fmt)
    nxt_label, _nn, nxt_values = _scan_row(nxt, fmt)
    if not (prev_label and prev_values and nxt_label and nxt_values):
        return False
    text = _join_words(label_words).strip()
    if (not text or not re.fullmatch(r"[\u3400-\u9fff]+", text) or len(text) > 8
            or _opens_its_own_line(label_words)
            or _is_known_caption(label_words, steps, known)):
        return False
    if not (_HAN.search(_join_words(prev_label)) and _HAN.search(_join_words(nxt_label))):
        return False
    edge = min(w.bbox.x0 for w in prev_label)
    # …the next caption at that edge too, or a total set off it ("合计" centred under the column):
    # a fragment over INDENTED rows is their heading, not a tail.
    nxt_x0 = min(w.bbox.x0 for w in nxt_label)
    if (abs(min(w.bbox.x0 for w in label_words) - edge) > 0.01
            or not (abs(nxt_x0 - edge) <= 0.01
                    or (nxt_x0 > edge and _CAS_TOTAL_LINE.search(_join_words(nxt_label))))):
        return False
    # Each valued row prints its caption on its figures' own line: top-aligned, not straddled.
    def top_aligned(label: list[Word], values: list[Word]) -> bool:
        h = max(w.bbox.y1 - w.bbox.y0 for w in label)
        return abs(min(w.bbox.y0 for w in label) - min(w.bbox.y0 for w in values)) <= 0.5 * h
    if not (top_aligned(prev_label, prev_values) and top_aligned(nxt_label, nxt_values)):
        return False
    return _wrap_adjacent(_row_box(prev_label), _row_box(label_words), label_words)


# ── The line items a CAS face statement PRINTS ────────────────────────────────────────────────
#
# WHY A LIST AND NOT THE RULEBOOK. The wrap test asks "is this a complete caption?", which is a
# different question from "does this bind to a concept?". A CSRC filing prints every line of the
# standard statement layout whether the filer uses it or not, so a page carries 衍生金融资产 and
# 应收票据 with no figures beside them — and the template has no concept for some of those at all.
# Recognising the caption is what stops the wrap merge eating it; binding it is finding 3's
# separate business, and conflating the two here would mean rushing a mapping decision per line.
#
# WHAT IT COST. On 688008's consolidated balance sheet the merge produced
# "衍生金融资产应收票据应收账款" holding 应收账款's figures, "应收款项融资预付款项",
# "其中：应收利息应收股利存货" and "合同资产持有待售资产一年内到期的非流动资产其他流动资产" — four
# rows carrying eleven captions, and the ten line items that had no figures this year gone.
#
# GROUNDED IN TWO FILINGS, not invented: every entry below is printed on the face of both
# 澜起科技 688008 (STAR/上交所) and 河钢股份 000709 (深交所). Header words and fragments the same
# scan turned up — 项目, 小计, 准备, 列）, 单位：元 — are deliberately absent: each is a piece of a
# caption or a column header, and admitting one would stop a legitimate wrap from merging.
# NORMALISED AT CONSTRUCTION, because the comparison in `_is_known_caption` is against text that
# has been through `normalize_label` — which folds case, Traditional-to-Simplified AND punctuation.
# Written raw and compared raw, every entry carrying a bracket was dead on arrival: the STAR Market
# form of the equity captions is 所有者权益（或股东权益）合计, which normalises to
# "所有者权益 或股东权益 合计" and matched no literal in this set.
_CAS_FACE_CAPTIONS: frozenset[str] = frozenset(normalize_label(_c) for _c in {
    # 流动资产
    "货币资金", "结算备付金", "拆出资金", "交易性金融资产", "衍生金融资产", "应收票据",
    "应收账款", "应收款项融资", "预付款项", "应收保费", "应收分保账款", "其他应收款",
    "应收股利", "应收利息", "买入返售金融资产", "存货", "合同资产", "持有待售资产",
    "一年内到期的非流动资产", "其他流动资产",
    # 非流动资产
    "债权投资", "其他债权投资", "长期应收款", "长期股权投资", "其他权益工具投资",
    "其他非流动金融资产", "投资性房地产", "固定资产", "在建工程", "生产性生物资产",
    "油气资产", "使用权资产", "无形资产", "开发支出", "商誉", "长期待摊费用",
    "递延所得税资产", "其他非流动资产",
    # 流动负债
    "短期借款", "向中央银行借款", "拆入资金", "交易性金融负债", "衍生金融负债", "应付票据",
    "应付账款", "预收款项", "合同负债", "应付职工薪酬", "应交税费", "其他应付款",
    "应付股利", "应付利息", "持有待售负债", "一年内到期的非流动负债", "其他流动负债",
    # 非流动负债
    "长期借款", "应付债券", "永续债", "租赁负债", "长期应付款", "长期应付职工薪酬",
    "预计负债", "递延收益", "递延所得税负债", "其他非流动负债",
    # 所有者权益
    "实收资本", "股本", "其他权益工具", "优先股", "资本公积", "库存股", "其他综合收益",
    "专项储备", "盈余公积", "一般风险准备", "未分配利润", "归属于母公司所有者权益",
    "少数股东权益",
    # 利润表
    "营业总收入", "营业收入", "营业总成本", "营业成本", "税金及附加", "销售费用",
    "管理费用", "研发费用", "财务费用", "利息费用", "利息收入", "其他收益", "投资收益",
    "公允价值变动收益", "信用减值损失", "资产减值损失", "资产处置收益", "营业利润",
    "营业外收入", "营业外支出", "利润总额", "所得税费用", "净利润",
    "其他综合收益的税后净额", "综合收益总额", "基本每股收益", "稀释每股收益",
    # THE NET-PROFIT AND OCI SUB-BLOCK, which the scan that built this list stopped short of.
    #
    # Every entry below is printed on the face of BOTH grounding filings, measured the same way
    # the rest of the list was — and all but two on 300319 as well. The block runs from 五、净利润
    # to 八、每股收益 and is about a dozen captions deep, so leaving it out was not a small gap: on
    # 688008 not ONE of the template's seven `is_oci__*` columns received a figure, and on 000709
    # and 300319 two slots each out of 28.
    #
    # WHAT THE OMISSION DID. `_merge_wrapped_labels` folds a label-only line FORWARD unless it is a
    # recognised caption, so each of these — printed with no figure of its own, or with its figure
    # on the next baseline — was eaten and welded to whatever came next. The mapper was handed
    # 的税后净额（一）不能重分类进损益的其他, （一）按经营持续性分类1.持续经营净利润（净亏损以"－"号填列）,
    # 合收益的金额4.其他债权投资信用减值准备5.现金流量套期储备6.外币财务报表折算差额 — four captions in
    # one row — and 7.其他归属于少数股东的其他综合收益的税后净额七、综合收益总额 holding 330,011,283.77.
    "按经营持续性分类", "持续经营净利润", "终止经营净利润", "按所有权归属分类",
    "归属于母公司股东的净利润", "少数股东损益",
    "归属母公司所有者的其他综合收益的税后净额", "归属于少数股东的其他综合收益的税后净额",
    "不能重分类进损益的其他综合收益", "将重分类进损益的其他综合收益",
    "重新计量设定受益计划变动额", "权益法下不能转损益的其他综合收益",
    "其他权益工具投资公允价值变动", "企业自身信用风险公允价值变动",
    "权益法下可转损益的其他综合收益", "其他债权投资公允价值变动",
    "金融资产重分类计入其他综合收益的金额", "其他债权投资信用减值准备",
    "现金流量套期储备", "外币财务报表折算差额",
    "归属于母公司所有者的综合收益总额", "归属于少数股东的综合收益总额",
    # …and the four P&L lines the same block prints beside the ones already listed.
    "以摊余成本计量的金融资产终止确认收益", "汇兑收益", "净敞口套期收益",
    "对联营企业和合营企业的投资收益", "每股收益",
    # the statements' own totals
    "流动资产合计", "非流动资产合计", "资产总计", "流动负债合计", "非流动负债合计",
    "负债合计", "所有者权益合计", "股东权益合计", "负债和所有者权益总计",
    # …and the STAR Market form of the same captions, which names each of the two owner
    # vocabularies where the Shenzhen form names one. Printed exactly this way on 688008.
    "实收资本（或股本）", "所有者权益（或股东权益）合计", "归属于母公司所有者权益（或股东权益）合计",
    "负债和所有者权益（或股东权益）总计",
    "经营活动产生的现金流量净额", "投资活动产生的现金流量净额", "筹资活动产生的现金流量净额",
    "期末现金及现金等价物余额",
    # THE CASH FLOW STATEMENT'S OWN LINES. The standard layout prints every one whether the filer
    # used it or not, so a blank 处置子公司及其他营业单位收到的现金净额 was folded onto the next row:
    # 000709 came out with "取得子公司及其他营业单位支付的现金净额支付其他与投资活动有关的现金"
    # holding 19,025,416,852.11 — the OUTFLOW SUBTOTAL's figures, a second time. Every entry is
    # printed on 688008, 000709 and 300319 (the employee line in the two spellings they use).
    "销售商品、提供劳务收到的现金", "收到的税费返还", "收到其他与经营活动有关的现金",
    "经营活动现金流入小计", "购买商品、接受劳务支付的现金", "支付给职工以及为职工支付的现金",
    "支付给职工及为职工支付的现金", "支付的各项税费", "支付其他与经营活动有关的现金",
    "经营活动现金流出小计", "收回投资收到的现金", "取得投资收益收到的现金",
    "处置固定资产、无形资产和其他长期资产收回的现金净额", "处置子公司及其他营业单位收到的现金净额",
    "收到其他与投资活动有关的现金", "投资活动现金流入小计",
    "购建固定资产、无形资产和其他长期资产支付的现金", "投资支付的现金",
    "取得子公司及其他营业单位支付的现金净额", "支付其他与投资活动有关的现金", "投资活动现金流出小计",
    "吸收投资收到的现金", "子公司吸收少数股东投资收到的现金", "取得借款收到的现金",
    "收到其他与筹资活动有关的现金", "筹资活动现金流入小计", "偿还债务支付的现金",
    "分配股利、利润或偿付利息支付的现金", "子公司支付给少数股东的股利、利润",
    "支付其他与筹资活动有关的现金", "筹资活动现金流出小计",
    "汇率变动对现金及现金等价物的影响", "现金及现金等价物净增加额", "期初现金及现金等价物余额",
    # The one exception to "printed on all three": a statutory line of the financial-enterprise
    # layout that 300319 prints blank between 投资支付的现金 and 取得子公司…, and that otherwise
    # welds onto the caption below it. A complete caption, not a fragment.
    "质押贷款净增加额",
    # …AND THE REST OF THE FINANCIAL-ENTERPRISE LINES OF THE OPERATING SECTION, which a general
    # enterprise prints blank in the same template. Not in the list, four of them were welded onto
    # 300319's 支付给职工以及为职工支付的现金 as one caption holding its figures:
    # 拆出资金净增加额支付利息、手续费及佣金的现金支付保单红利的现金支付给职工以及为职工支付的现金.
    "客户存款和同业存放款项净增加额", "向中央银行借款净增加额", "向其他金融机构拆入资金净增加额",
    "收到原保险合同保费取得的现金", "收到再保业务现金净额", "保户储金及投资款净增加额",
    "收取利息、手续费及佣金的现金", "拆入资金净增加额", "回购业务资金净增加额",
    "代理买卖证券收到的现金净额", "客户贷款及垫款净增加额", "存放中央银行和同业款项净增加额",
    "支付原保险合同赔付款项的现金", "拆出资金净增加额", "支付利息、手续费及佣金的现金",
    "支付保单红利的现金",
    # …AND THE FINANCIAL-ENTERPRISE LINES OF THE BALANCE SHEET AND THE INCOME STATEMENT, which the
    # combined general/financial layout prints blank on a general enterprise in exactly the same
    # way. 四创电子 600990 and 海博思创 688411 print the full combined layout, and not in the list,
    # runs of them were welded onto the next caption WITH figures:
    #
    #   提取保险责任准备金净额保单红利支出分保费用税金及附加   holding 税金及附加's 10,584,581.75
    #   应收分保合同准备金其他应收款 / 代理承销证券款应付职工薪酬 / 保险合同准备金长期借款
    #
    # — and each glued caption bound nothing it named: 税金及附加 was swept into other operating
    # expenses, 其他应收款 into other current assets, 应付职工薪酬 into other current liabilities,
    # 长期借款 into other non-current liabilities. Every entry is printed on the face of both.
    "应收分保合同准备金", "发放贷款和垫款", "卖出回购金融资产款", "吸收存款及同业存放",
    "代理买卖证券款", "代理承销证券款", "应付手续费及佣金", "应付分保账款", "保险合同准备金",
    "已赚保费", "手续费及佣金收入", "利息支出", "手续费及佣金支出", "退保金", "赔付支出净额",
    "提取保险责任准备金净额", "保单红利支出", "分保费用",
    # THE 2024 DATA-RESOURCE LINES (财会〔2023〕11号): 其中：数据资源 under 存货, 无形资产 and 开发支出,
    # printed blank by every filer that has none. Matched bare, as `_is_known_caption` strips the
    # 其中： it carries. Not in the list, 000709, 600990, 688008 and 688411 printed
    # "其中：数据资源商誉" / "其中：数据资源开发支出" / "其中：数据资源合同资产": goodwill, development
    # expenditure and contract assets bound to an unclassified row instead of their own lines.
    "数据资源",
    # THE STATEMENT OF CHANGES IN EQUITY, which the same scan also stopped short of. Its caption
    # column is the narrowest on the face — a dozen value columns share the page — so almost every
    # one of these wraps, and with none of them recognised the forward-fold ate them in runs:
    # 688008 produced 加：会计政策变更前期差错更正其他二、本年期初余额,
    # 普通股2．其他权益工具持有者投入资本3．股份支付计入所有者权益的金额 and
    # 股东）的分配4．其他（四）所有者权益 — three captions welded per row.
    #
    # Each is printed on the face of BOTH grounding filings, the same bar as the rest of the list.
    "会计政策变更", "前期差错更正", "本年期初余额", "本期增减变动金额",
    "所有者投入和减少资本", "所有者投入的普通股", "其他权益工具持有者投入资本",
    "股份支付计入所有者权益的金额", "利润分配", "提取盈余公积", "提取一般风险准备",
    "对所有者（或股东）的分配", "所有者权益内部结转", "资本公积转增资本",
    "盈余公积转增资本", "盈余公积弥补亏损", "设定受益计划变动额结转留存收益",
    "其他综合收益结转留存收益", "本期提取", "本期使用", "本期期末余额",
})


# AN ENUMERATED 其他 IS A WHOLE LINE OF THE STATEMENT. The CAS layout closes each enumerated OCI
# and equity block with a catch-all — 6.其他 / 7.其他 under 将重分类进损益的其他综合收益, 4．其他 under
# 利润分配 — printed blank by nearly every filer. "Other" is too generic for `_CAS_FACE_CAPTIONS`
# (其他 alone heads 其他应收款, 其他收益, 其他综合收益…), and `_opens_its_own_line` catches the
# glue only when the row beneath it is enumerated too. Under 7.其他 the layout prints
# 归属于少数股东的其他综合收益的税后净额, which is not, so on 000883, 002273, 300319, 300391 and
# 301577 the blank catch-all was still welded onto it: "7.其他归属于少数股东的其他综合收益的税后净额"
# holding the minority share of OCI, bound to an unclassified row.
#
# The enumeration AND the bare 其他 together are what make it complete: a numbered caption whose
# printed line ends exactly at 其他 has no words left to wrap. A face only — inside a note "（三）其他"
# can title the rows indented beneath it, which `_heads_indented_rows` reads for itself.
_ENUMERATED_OTHER = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+\s*、|[(（]\s*[一二三四五六七八九十0-9０-９]+\s*[)）]"
    r"|[0-9０-９]+\s*[.．、])\s*其他\s*$")


def _is_enumerated_other(label_words: list[Word]) -> bool:
    return bool(label_words) and bool(_ENUMERATED_OTHER.match(_join_words(label_words)))


def _is_known_caption(label_words: list[Word], steps: tuple[tuple[str, object], ...],
                      known: frozenset[str]) -> bool:
    """Whether these label words are a caption the rulebook recognises, whole.

    Tested on the WHOLE line and on each of its printed sub-lines, because a bilingual caption
    comes back interleaved — the same reason :func:`_any_banner_line` splits them — and either
    script's half alone is a complete caption.

    Normalised through the rulebook's own pipeline first, then through ``normalize_label``, so the
    comparison is the one the alias index was built with: the same folding of case, punctuation
    and Traditional-to-Simplified. A caption that only matches after a different normalisation is
    not a match this reader may claim.
    """
    from app.services.mapping import normalize_label

    if not label_words:
        return False
    for line in (label_words, *_label_sub_lines(label_words)):
        raw = _join_words(line)
        text = normalize_label(apply_pipeline(raw, steps))
        if text and (text in known or text in _CAS_FACE_CAPTIONS):
            return True
        # …and the caption as PRINTED, because `apply_pipeline` applies the rulebook's declared
        # strips and a CAS caption carries the 其中：/减：/加： prefix those are written for. The
        # bare form is what the list holds.
        stripped = normalize_label(re.sub(r"^(?:其中|加|减|其他)?[:：]\s*", "", raw.strip()))
        if stripped and (stripped in known or stripped in _CAS_FACE_CAPTIONS):
            return True
    return False


def _tight_below(cur: BBox, nxt: BBox) -> bool:
    """True when `nxt` is the next printed line of the same text block as `cur` — the vertical
    half of the wrap test, also used to walk a stacked column-header band line by line."""
    gap = nxt.y0 - cur.y1
    line_h = max(cur.y1 - cur.y0, 1e-4)
    return -0.5 * line_h <= gap <= 0.6 * line_h


def _figures_beside(caption: BBox, figures: BBox) -> bool:
    """Whether a line of FIGURES with no caption of its own is set beside the caption line above
    it — dropped half a line, so that it straddles the caption's first and second lines.

    A CAS movement table prints its captions in a column so narrow that "1.期初余额" takes two
    lines, and the row's figures are centred on the pair: on 688008's 固定资产 note (page index
    199) "2.本期增" ends at y 0.5063 and its figures start at 0.4990, an overlap of exactly half
    the caption's height — which `_tight_below`'s "-0.5 line" bound refuses by a rounding error.
    The caption was dropped, and with it every captioned movement of the matrix but four: the
    depreciation charge 68,916,729.12 among them. A figure line overlapping the caption line is
    MORE tightly bound to it than one below it, so up to a full line of overlap is allowed.
    """
    gap = figures.y0 - caption.y1
    line_h = max(caption.y1 - caption.y0, 1e-4)
    return -line_h < gap <= 0.6 * line_h


def _wrap_adjacent(cur: BBox, nxt: BBox, nxt_label: list[Word]) -> bool:
    """True when `cur` sits directly above `nxt`'s label with paragraph-tight spacing.

    A NEXT ROW WITH NO LABEL AT ALL HAS NOTHING TO ALIGN TO, and comparing the caption's left edge
    against the row's own box then compares it against the first FIGURE — half a page to the right,
    so the test could only fail. That is a real printed shape, not an edge case: a table cell whose
    caption wraps over two lines has its figures set on the line BETWEEN them, which is how

        中电科技（合肥）博微信息发展有限责任公
                    95,239.27   28,571.78   68,604.36   20,581.31
        司

    is drawn. The caption row and the bare-figure row were emitted separately, the figure row had
    no caption, and reconstruction dropped it — measured on Sun Create Electronics 11077098, note
    6(1), where it lost exactly one party of a nine-party block and with it 95,239.27 of a
    757,464.77 period-end balance. The vertical tightness `_tight_below` already required IS the
    whole test here, and the caller's other vetoes (a banner is not a continuation, the caption has
    to reach a figure) are unchanged.
    """
    if not _tight_below(cur, nxt):                       # tight spacing (same text block)
        return False
    if not nxt_label:
        return True
    label_x0 = min(w.bbox.x0 for w in nxt_label)
    return abs(cur.x0 - label_x0) <= 0.06                # left-aligned in the label column


def _wrap_adjacent_by_script(cur_label: list[Word], nxt_label: list[Word]) -> bool:
    """Whether two BILINGUAL label lines are one caption wrapped, judged script by script.

    A bilingual face that sets its Chinese in a taller type than its English interleaves the two
    wraps of one caption. 佳明 2025/26 prints, page index 67::

        y 0.685 ─ 外幣匯率變動對現金及                 (Han, 0.685–0.717)
        y 0.694 ─ Effect of foreign exchange rate change (Latin, 0.694–0.708)
        y 0.698 ─   現金等價物的影響                    (Han, 0.698–0.730)
        y 0.708 ─   on cash and cash equivalents    21    (32)

    Row clustering puts each Han line with the English line it overlaps, so the second row's box
    begins 0.018 ABOVE the first row's bottom — more than half a line of overlap, which
    `_tight_below` reads as two rows on top of one another, not a wrap. The English halves are
    directly one under the other (a gap of 0.0001) and so are the Chinese halves; it is the union
    of the two scripts that is not. The head was then dropped as a label-only row and the tail
    'on cash and cash equivalents 現金等價物的影響' (21 / -32) was read as a row of its own and swept
    into Other Financing Cash Flows.

    Both lines must carry both scripts, the English halves must pass the ordinary wrap test, and
    the second line's Chinese must begin below the first line's Chinese — the translation runs on
    the same way the English does.
    """
    def split(words: list[Word]) -> tuple[list[Word], list[Word]]:
        return ([w for w in words if _script_of(w.text) == "latin"],
                [w for w in words if _script_of(w.text) == "han"])

    cur_latin, cur_han = split(cur_label)
    nxt_latin, nxt_han = split(nxt_label)
    if not (cur_latin and cur_han and nxt_latin and nxt_han):
        return False
    if not _wrap_adjacent(_row_box(cur_latin), _row_box(nxt_latin), nxt_latin):
        return False
    return _row_box(nxt_han).y0 > _row_box(cur_han).y0


def _heads_indented_rows(head: list[Word], nxt_label: list[Word], *,
                         complete: bool = False) -> bool:
    """Whether a figure-less line in a NOTE is the sub-heading of the indented rows printed under
    it, rather than the first line of a caption that wraps into the next row.

    f1 prints its notes as a heading at the label column's edge and its rows indented beneath it:

        Inventories at the end of the year
            Work-in-progress                 3,412.20   3,108.77
            Finished goods                   2,805.45   2,544.10
        Inventories at the beginning of the year
            Work-in-progress                 3,108.77   2,876.40
            Finished goods                   2,544.10   2,301.55

    `_wrap_adjacent` allows a continuation to start up to 0.06 to the right — a hanging indent —
    so the heading was folded into the first row ("Inventories at the end of the year
    Work-in-progress") and the second "Finished goods" reached the model with nothing to say it
    was the opening stock. Likewise "Retained earnings" / "Balance at the beginning of the year",
    "As auditor" / "Statutory audit fee", "(a) Sale of products" / "Domestic".

    A hanging continuation reads as one: the head ends mid-phrase ("Property, plant and") or the
    tail opens with a connective or in lower case ("equipment", "and cash equivalents"). A heading
    is a finished phrase over a caption that begins one of its own.

    ``complete`` says the head is a caption the rulebook knows whole, so the wrap merge has already
    refused to fold it forward: then a capitalised connective opening the row beneath is that row's
    own first word, not the head's continuation. f2's note 22 prints "Dividend income" over
    "From subsidiary company" / "From current investments"; read as a continuation, the heading
    was neither merged nor opened, the rows stayed under "Interest income" above it, and interest
    received read 35.32 against the 18.65 + 4.12 the note prints.
    """
    if not head or not nxt_label:
        return False
    indent = min(w.bbox.x0 for w in nxt_label) - min(w.bbox.x0 for w in head)
    if indent <= _INDENT_MIN:          # inboard of the heading, as a block member is
        return False
    head_text = " ".join(w.text for w in head).strip()
    tail_text = " ".join(w.text for w in sorted(nxt_label, key=lambda w: w.bbox.x0)).strip()
    if not head_text or not tail_text or head_text.endswith((".", ",", ";")):
        return False
    # LATIN CAPTIONS ONLY. A mainland note's figure-less lines over indented rows are its column
    # header (项目名称 / 关联方) and its colon groups, which `notes_extract` reads as categories.
    if _HAN.search(head_text) or not _LATIN.search(head_text):
        return False
    # A heading the reader already knows — a colon sub-heading, an ALL-CAPS banner — keeps the
    # scope it always had: a colon block's `group` runs on past its subtotal, by design (see
    # `test_note_block_subtotal`), where this one's ends with its block.
    if _looks_like_header(head) or head_text.endswith(("：", "﹕")):
        return False
    if not complete and (_HEAD_INCOMPLETE.search(head_text) or _CONT_STARTS.match(tail_text)):
        return False
    return not tail_text[0].islower()


# ── The line-item set's scope_selection / normalisation blocks ───────────────────────────────
#
# WHY reconstruction reads the configuration at all. ``scope_selection`` is a statement about how a
# printed PAGE is read — which column is the Group's, which column is the current period, what
# scale the figures are in — and every one of those decisions is taken here, before mapping has a
# configuration in hand. Left to the engine's own regexes the declared block was decoration: a
# filing headed "Group | Company" (the HKEX house style) got NO basis bands at all, so every
# Company figure was filed as consolidated and quietly added to the Group's.
#
# The blocks are read from the SHIPPED LINE-ITEM SET, because ``stages.extract`` runs before the
# run's configuration version is attached to it. A caller that does hold the version the run is
# pinned to passes the blocks instead (``build_line_items(scope=…, normalisation=…)``).
#
# WHAT WAS HERE BEFORE, so nobody reinstates it: this named
# ``sample/templates/hkfrs_hk_china_ontology.json`` and read the two blocks off an ONTOLOGY file.
# Line items is now the single configuration engine, so the path is ``line_item_config.SEED`` — the
# one place that knows the set's location — and no page read touches an ontology file. THE REPOINT
# CHANGES NO PAGE'S READING, measured: ``scope_selection`` and ``normalisation`` are deep-equal
# across ``output_csv_hk_line_items.json``, ``output_csv_hk_ontology.json`` and
# ``hkfrs_hk_china_ontology.json`` — which is why the projection could carry them over verbatim.
#
# Only the two blocks are validated, off the raw JSON, rather than through
# ``line_item_config.load_shipped_set()``: this is consulted for every page, the set's 475 items and
# its ``residual_framework`` say nothing about how a page is read, and a ``ResidualFrameworkDrift``
# raised out of the full loader would take every page's rules down over a block none of them reads.
#
# The name is kept because it is the file-in-force HOOK: ``tests/test_scope_selection.py`` pins a
# different file here to prove that the shipped file really is what the default reads.
_RULEBOOK_IN_FORCE = _LINE_ITEM_SEED


class MissingConfigurationError(RuntimeError):
    """The shipped line-item set this module reads its page rules from is not on disk."""


@lru_cache(maxsize=1)
def in_force_rules() -> tuple[ScopeSelection | None, Normalisation | None]:
    """``(scope_selection, normalisation)`` of the configuration in force, or ``(None, None)``.

    Only those two blocks are validated, not the whole set: this is consulted for every page,
    and nothing else in the configuration says anything about how a page is read. A block that will
    not VALIDATE governs nothing rather than stopping the extraction — the run still produces
    figures, and the log records which rules were applied.

    A MISSING FILE is a different thing and is now raised. It used to return ``(None, None)`` beside
    the invalid-block case, which is how consolidating the two rulebook generations into one file
    silently switched off every declared page rule: the path here still named the old filename, the
    read failed, and Group/Company banding, period selection and unit resolution all reverted to
    engine defaults. Extraction went on succeeding — every Company figure filed as consolidated and
    added into the Group's. Thirteen tests caught it, and each one reported a wrong basis rather than
    a missing rulebook, so the cause took finding. An absent shipped file is a packaging defect, and
    ``sample/reference.py`` already treats one as a startup failure for the same reason. The file
    the rules come from is now the line-item SET; the defect it guards against is the same one.
    """
    if not _RULEBOOK_IN_FORCE.exists():
        raise MissingConfigurationError(
            f"the shipped line-item set {_RULEBOOK_IN_FORCE} is missing, so the scope_selection "
            f"and normalisation rules every page is read under would silently not apply")
    try:
        raw = json.loads(_RULEBOOK_IN_FORCE.read_text(encoding="utf-8"))
    except ValueError:
        return None, None
    scope = norm = None
    if isinstance(raw.get("scope_selection"), dict):
        try:
            scope = ScopeSelection.model_validate(raw["scope_selection"])
        except Exception:                       # noqa: BLE001 — see the docstring
            scope = None
    if isinstance(raw.get("normalisation"), dict):
        try:
            norm = Normalisation.model_validate(raw["normalisation"])
        except Exception:                       # noqa: BLE001
            norm = None
    return scope, norm


# ── normalisation.pipeline ───────────────────────────────────────────────────────────────────
#
# The rulebook authors the text pipeline as an ORDERED list of steps in prose. Each declared step
# is matched to an implementation by the words it uses and they are applied in the order declared,
# so a step the rulebook adds, reorders or deletes changes what the engine does. That is the only
# way the list can be read as a specification: an unimplemented step is a policy a reviewer can
# look up and the engine ignores.
#
# The steps are used for COMPARISON only — never to rewrite ``source_label``, which has to stay
# exactly as printed for provenance.
_ZERO_WIDTH = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")
# ``╱ ／ ⁄ → /``, ``（） → ()``, ``、 → ,`` and the fullwidth colon are named by the declared step;
# NFKC alone leaves ╱ and 、 untouched.
_WIDTH_MAP = {ord(c): "/" for c in "╱／⁄"} | {
    ord("（"): "(", ord("）"): ")", ord("、"): ",", ord("："): ":", ord("﹕"): ":",
    ord("；"): ";", ord("，"): ",", ord("　"): " ",
}
_SUPERSCRIPT = re.compile("[*\u2020\u2021#\u00b9\u00b2\u00b3\u2070-\u209f]+")
# EVERY FORM IS DELIMITED. With both brackets optional and no anchor this matched a bare
# "notes <digits>" anywhere, and the digit cap then ate a four-digit year only PARTLY:
# "Senior notes 2025" became "Senior 5" — the head noun deleted and a token fabricated, on a
# caption the shipped rulebook carries four aliases for. The rulebook's own footnote step names
# only bracketed forms and the bare CJK marker ("trailing digits in parentheses, superscripts,
# '(note 12)', '附註12', '(附注12)'"), so those are what this recognises, plus a citation leading a
# caption with the colon that delimits it. ``(?!\d)`` refuses a digit run too long to be a note
# number instead of taking a prefix of it. Duplicated in ``mapping._NOTE_CITATION`` — a note
# reference is one shape and both copies must recognise it, so a change to either belongs in both.
#: `(?:refer(?:\s+to)?\s+)?` IS THE INDIAN FORM OF THE SAME MARKER. An Indian annual report
#: points at its notes as "(Refer note 36)" or "(Refer Note 2A)" rather than the bare
#: "(note 36)" an HKEX filing prints, and without the prefix the marker survived the footnote
#: step: measured on Asian Paints' statement of changes in equity, "Changes on account of
#: amalgamation (Refer note 36)" kept its bracket and matched no alias in any rulebook, while
#: the same caption without the reference matches. The digits are still required, so the
#: ordinary English words "refer" and "note" cannot strip anything on their own.
#:
#: A DELIBERATE DUPLICATE of `mapping._NOTE_CITATION` — see that constant for why the copy
#: exists — so the change is made in both and `test_normalisation_vocabulary` holds the two
#: to byte equality.
_NOTE_MARKER = re.compile(
    r"[(（]\s*(?:refer(?:\s+to)?\s+)?(?:notes?|附註|附注)\s*\.?\s*\d{1,3}(?!\d)[a-z]?"
    r"(?:\s*[(（][a-z0-9]{1,3}[)）])?\s*[)）]"
    r"|(?:附註|附注)\s*\d{1,3}(?!\d)"
    r"|^\s*notes?\s*\.?\s*\d{1,3}(?!\d)[a-z]?\s*[:：]"
    r"|[(（]\s*(?:refer(?:\s+to)?\s+)?(?:notes?|附註|附注)\s*$",
    re.IGNORECASE)
_TRAILING_PAREN_DIGITS = re.compile(r"\s*[(（]\s*\d{1,3}[a-z]?\s*[)）]\s*$")
_LEADING_NUMBERING = re.compile(
    r"^\s*(?:[(（]\s*(?:\d{1,3}|[a-z]|[ivx]{1,4}|[一二三四五六七八九十]{1,3})\s*[)）]"
    # The comma is in the delimiter set because the declared width step has already mapped 、 to
    # it by the time this runs — the rulebook lists the steps in that order.
    r"|(?:\d{1,3}|[一二三四五六七八九十]{1,3})\s*[.、,，·)]"
    r"|[-－–—•·‧])\s*")
_TRAILING_SUBCAPTION = re.compile(r"[\s:;\-－–—]+$")
_AUDIT_STATUS = re.compile(
    r"[(（]?\s*(?:un)?audited\s*[)）]?"
    r"|[(（]?\s*(?:未經審核|未经审核|經審核|经审核|未經審計|未经审计)\s*[)）]?", re.IGNORECASE)
# The literal examples a declared step names ('(a)', "RMB'000", '（未經審核）') are the step's own
# vocabulary; harvesting them means the rulebook, not this module, lists the tokens.
_QUOTED_EXAMPLE = re.compile(r"'([^']{1,24})'|\"([^\"]{1,24})\"|“([^”]{1,24})”")


def _quoted_examples(step: str) -> tuple[str, ...]:
    out: list[str] = []
    for m in _QUOTED_EXAMPLE.finditer(step):
        tok = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if tok:
            out.append(tok)
    return tuple(out)


def _fold_for_match(text: str) -> str:
    """Whitespace- and apostrophe-insensitive form, so "RMB '000" matches the declared "RMB'000".

    Han is folded to Simplified on this side too. The rulebook writes its signals in Traditional
    (人民幣千元) because that is how a Hong Kong filing prints them, and by the time the annotation
    step runs the declared t2s fold has already turned the caption Simplified — so comparing the
    two unfolded matched nothing at all.
    """
    t = to_simplified(unicodedata.normalize("NFKC", text)).translate(_WIDTH_MAP).lower()
    for q in "’‘`´":
        t = t.replace(q, "'")
    return re.sub(r"\s+", "", t)


_EMPTY_BRACKETS = re.compile(r"[(（\[]\s*[)）\]]")


def _drop_empty_brackets(text: str) -> str:
    """Remove the brackets a stripped annotation was printed inside: "（附註12）" reaches the note
    pattern already emptied by the literal strip, and "其他應付款項( )" is not a caption."""
    return _EMPTY_BRACKETS.sub(" ", text)


# Any glyph a filing may print where the declared literal writes a straight apostrophe. The units
# annotation is the case that matters: a rulebook declares "RMB'000" and a real PDF prints RMB’000
# with the typographic quote, which is a different codepoint.
_APOSTROPHES = "'’‘`´"


def _strip_literals(text: str, literals: tuple[str, ...]) -> str:
    """Remove each declared literal, matched insensitively to spacing and apostrophe glyph.

    THE APOSTROPHE INSENSITIVITY HAS TO BE IN THE PATTERN, not only in the fold. ``_fold_for_match``
    normalises the LITERAL's quote to a straight one, and the pattern built from it was then matched
    against the caption UNFOLDED — so the declared "RMB'000" stripped a caption printing the straight
    quote and left one printing the typographic quote exactly as it was. Since a typographic quote is
    what a typeset filing actually prints, the rulebook's declared unit-and-currency annotation step
    was inert on the documents it exists for: "RMB’000" survived normalisation as a caption, and
    being ALL-CAPS with no colon it was then read as a section banner and scoped every row beneath
    it. Matching a character CLASS at the apostrophe's position is what makes the declared step do
    what it says.
    """
    for lit in literals:
        folded = _fold_for_match(lit)
        if not folded:
            continue
        # Rebuilt as a spacing-tolerant pattern rather than a plain replace: the printed caption
        # sets "RMB '000" and "人民幣 千元" with the space the alias does not carry.
        pat = r"\s*".join(f"[{re.escape(_APOSTROPHES)}]" if ch == "'" else re.escape(ch)
                          for ch in folded)
        text = re.sub(pat, " ", text, flags=re.IGNORECASE)
    return text


_PIPELINE_IMPL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("nfkc", re.compile(r"\bnfkc\b", re.IGNORECASE)),
    ("t2s", re.compile(r"simplified", re.IGNORECASE)),
    ("case_fold", re.compile(r"case[\s-]?fold|lower\s?case", re.IGNORECASE)),
    ("width", re.compile(r"full-?width|half-?width", re.IGNORECASE)),
    ("footnote", re.compile(r"footnote", re.IGNORECASE)),
    ("numbering", re.compile(r"leading numbering|bullet", re.IGNORECASE)),
    ("trailing_colon", re.compile(r"trailing colon", re.IGNORECASE)),
    ("annotation", re.compile(r"unit and currency annotation", re.IGNORECASE)),
    ("whitespace", re.compile(r"whitespace|zero-width|soft hyphen", re.IGNORECASE)),
    # The wrapped-caption step is structural, not lexical: `_merge_wrapped_labels` reassembles the
    # caption from the printed lines before any of this runs, which is what the step asks for.
    ("wrapped_caption", re.compile(r"wrapped caption", re.IGNORECASE)),
)


def _pipeline_steps(norm: Normalisation | None,
                    scope: ScopeSelection | None = None) -> tuple[tuple[str, object], ...]:
    """The declared pipeline as (step id, callable) pairs, in the order the rulebook lists them.

    A declared step no implementation recognises is skipped rather than guessed at; an
    implementation whose step the rulebook drops stops running. Both directions matter — the
    rulebook is the specification, and this is the list of it that is actually in force.
    """
    if norm is None or not norm.pipeline:
        return ()
    unit_words = tuple(s for s in ((scope.units_and_currency.signals if scope else []) or [])
                       if s and s.strip())
    out: list[tuple[str, object]] = []
    for declared in norm.pipeline:
        for sid, pat in _PIPELINE_IMPL:
            if not pat.search(declared):
                continue
            examples = _quoted_examples(declared)
            if sid == "nfkc":
                out.append((sid, lambda t: unicodedata.normalize("NFKC", t)))
            elif sid == "t2s":
                out.append((sid, to_simplified))
            elif sid == "case_fold":
                out.append((sid, str.lower))
            elif sid == "width":
                out.append((sid, lambda t: t.translate(_WIDTH_MAP)))
            elif sid == "footnote":
                out.append((sid, lambda t, lits=examples: _drop_empty_brackets(
                    _TRAILING_PAREN_DIGITS.sub(
                        "", _SUPERSCRIPT.sub("", _NOTE_MARKER.sub(" ",
                                                                  _strip_literals(t, lits)))))))
            elif sid == "numbering":
                out.append((sid, lambda t: _LEADING_NUMBERING.sub("", t)))
            elif sid == "trailing_colon":
                out.append((sid, lambda t: _TRAILING_SUBCAPTION.sub("", t)))
            elif sid == "annotation":
                # The declared units_and_currency signals are the same annotations printed inline
                # over a column, so one list serves both jobs.
                lits = examples + unit_words
                out.append((sid, lambda t, lits=lits: _drop_empty_brackets(
                    _AUDIT_STATUS.sub(" ", _strip_literals(t, lits)))))
            elif sid == "whitespace":
                out.append((sid, lambda t: re.sub(r"\s+", " ", _ZERO_WIDTH.sub("", t))))
            else:                                # wrapped_caption — see _PIPELINE_IMPL
                out.append((sid, lambda t: t))
            break
    return tuple(out)


def apply_pipeline(text: str, steps: tuple[tuple[str, object], ...] = (), *,
                   exclude: tuple[str, ...] = ()) -> str:
    """Run the declared pipeline over a caption, skipping the ``exclude``d step ids.

    ``exclude`` exists for the two places where a step would destroy the very property being
    tested: ``case_fold`` erases the ALL-CAPS shape ``_looks_like_header`` reads, and
    ``trailing_colon`` erases the colon that separates a sub-heading from a section banner.
    """
    for sid, fn in steps:
        if sid in exclude:
            continue
        text = fn(text)                          # type: ignore[operator]
    return text.strip()


# Words that can only CONTINUE a caption, never open one. The mirror of ``_HEAD_INCOMPLETE``, which
# catches a wrapped caption's HEAD ("TOTAL COMPREHENSIVE" / "LOSS FOR THE YEAR"); this catches its
# TAIL. A statement title that wraps is the case that matters: "CONSOLIDATED STATEMENT OF PROFIT OR
# LOSS" / "AND OTHER COMPREHENSIVE INCOME" prints a second line which, read on its own, IS the other
# comprehensive income banner — so the title's leftovers scoped an entire income statement into OCI
# and re-homed its tax line. Nothing in a financial statement opens a section with "and".
_TAIL_CONTINUATION = re.compile(r"^\s*(and|or|及|与|與|和)\b", re.IGNORECASE)


# A PARENTHETICAL ALTERNATIVE, which always attaches to text before it. The mainland equity block
# names each of its lines twice — 所有者权益（或股东权益）合计 — and in the narrow caption column of
# a CSRC balance sheet that wraps, leaving （或股东权益）合计 on a line of its own. It reads as a
# complete caption and is not one: 或 is "or", and nothing it could be an alternative TO is on the
# line.
_PARENTHETICAL_ALTERNATIVE = re.compile(r"^\s*[(（]\s*(或|or)", re.IGNORECASE)

# An enumerator, which opens a caption rather than continuing one: "1)", "a)", "iii)". Excluded
# from the bracket test below, whose whole subject is a bracket with no opener on the line.
_ENUMERATOR = re.compile(r"^\s*[0-9a-z]{1,3}[)）]", re.IGNORECASE)

_OPENS = "(（[［【"
_CLOSES = ")）]］】"


def _closes_a_bracket_it_never_opened(caption: str) -> bool:
    """Whether the caption closes a bracket that was opened on an earlier printed line.

    The structural half of the same defect. A caption too long for its column breaks INSIDE the
    parenthetical — 所有者权益（或股东权 / 益）合计, 负债和所有者权益（或 / 股东权益）总计 — and the
    second line then carries a closing bracket with nothing open. That is not something a complete
    caption does, in any language, so it is evidence independent of the vocabulary.
    """
    if _ENUMERATOR.match(caption):
        return False
    depth = 0
    for ch in caption:
        if ch in _OPENS:
            depth += 1
        elif ch in _CLOSES:
            if depth == 0:
                return True
            depth -= 1
    return False


# THE CAS SIGN NOTE THAT CLOSES A CAPTION: （损失以“－”号填列）, （收益以“－”号填列）, （减少以“－”号填列）.
# The statutory layout prints it as the LAST words of a caption, so a caption ending in it is
# complete whatever the vocabulary knows of it.
_CLOSING_SIGN_NOTE = re.compile(r"[(（][^()（）]{0,16}[号號]\s*填\s*列\s*[)）]\s*$")


def _closed_by_its_sign_note(caption: str) -> bool:
    """Whether a caption ends with the CAS sign note and leaves no bracket open or unopened.

    A CAS statement prints every line of its layout, so a blank line stands above a valued one:
    600990's cash-flow supplement prints 公允价值变动损失（收益以“－”号 / 填列） with no figures and
    财务费用（收益以“－”号填列） beneath it with its own. The blank caption is not in the vocabulary in
    that shape, so it was taken for the head of the next and the two were read as one caption
    holding the finance costs' 63,190,779.45. The sign note is the layout saying the caption has
    ended.
    """
    return (bool(caption) and _CLOSING_SIGN_NOTE.search(caption) is not None
            and not opens_a_bracket_it_never_closes(caption)
            and not _closes_a_bracket_it_never_opened(caption))


def _complete_by_its_sign_note(words: list[Word], fmt=None) -> bool:
    return _closed_by_its_sign_note(_join_words(_scan_row(words, fmt)[0]))


def opens_a_bracket_it_never_closes(caption: str) -> bool:
    """Whether the caption leaves a bracket open — the head of a caption whose remainder is
    printed somewhere this reader did not reach.

    The one place that happens after the wrap merge has run is a caption broken across a PAGE: on
    澜起科技 688008 the consolidated balance sheet's last line is printed
    负债和所有者权益（或 with its figures, and 股东权益）总计 is the first text on the next page, above
    that page's own running header. Nothing on either page can put them back together.

    A row captioned with a fragment names no concept, and the consequence of leaving it to the
    residual sweep is not a missing row: 12,218,911,386.38 — the balance sheet's balancing total —
    was summed into bs_ca__other_current_assets. Public so ``stages.residual`` can refuse it
    through the framework's own eligibility list rather than spelling out brackets a second time.
    """
    depth = 0
    for ch in caption:
        if ch in _OPENS:
            depth += 1
        elif ch in _CLOSES:
            depth = max(0, depth - 1)
    return depth > 0


def _looks_like_wrapped_tail(caption: str) -> bool:
    """Whether a normalised caption is the TAIL of a caption that wrapped, not a line of its own."""
    if not caption:
        return False
    return (_TAIL_CONTINUATION.match(caption) is not None
            or _PARENTHETICAL_ALTERNATIVE.match(caption) is not None
            or _closes_a_bracket_it_never_opened(caption))


def _completes_the_caption_above(prev_label: list[Word], label_words: list[Word],
                                 steps: tuple[tuple[str, object], ...],
                                 known: frozenset[str]) -> bool:
    """Whether this fragment is the rest of the caption printed above it — decided by whether the
    TWO TOGETHER are a caption the vocabulary knows, while the fragment alone is not.

    THE SHAPE THE WORD TESTS CANNOT SEE. ``_looks_like_wrapped_tail`` recognises a tail by a
    leading connective, a parenthetical alternative, or a bracket closed that was never opened. A
    mainland OCI block prints tails with none of those: its caption column is narrow, so the
    caption breaks mid-noun and the remainder is a bare fragment — 的税后净额, 综合收益, 变动, 额 —
    printed BELOW the figures, because the figures are set beside the caption's FIRST line:

        归属母公司所有者的其他综合收益        -10,758,236.29    -305,285.33
        的税后净额
        （一）不能重分类进损益的其他           -10,825,600.00    -284,303.92
        综合收益
        1.重新计量设定受益计划变动
        额

    Read as a wrapped HEAD instead — which is what a fragment the vocabulary does not recognise
    becomes — each one folded forward onto the caption beneath it, so the mapper saw
    的税后净额（一）不能重分类进损益的其他 and the middle caption's own tail was lost with it.

    WHY THE VOCABULARY AND NOT THE GEOMETRY. Measured on the corpus, the tails are OUTDENTED
    relative to the head above them, and so is almost everything else: 240 of the PRC filings'
    label-only lines start left of the line above, and most are complete captions —
    合同资产 under 其中：数据资源, （二）按所有权归属分类 under 2.终止经营净利润. An indent rule
    glues those. What separates a tail from a caption is not where it starts but whether it IS
    one, which is the same evidence ``known`` already supplies to the forward-fold.

    TESTED ON THE JOIN AS ONE STRING, deliberately NOT through ``_is_known_caption``: that helper
    tests the whole line AND each of its printed sub-lines — a bilingual caption comes back
    interleaved — so handing it ``prev + fragment`` answers True whenever PREV ALONE is known,
    which is nearly every valued row on a CAS face. Written that way first, the rule fired on
    every label-only line in the corpus and spliced it backward: 000709 lost every section total
    it had, and ``bs_cl__other_current_liabilities`` went from 6,249,186,163.04 to
    275,352,930,469.57.
    """
    if not prev_label or not label_words:
        return False
    if _is_known_caption(label_words, steps, known):
        return False                     # a complete caption is a line of its own, never a tail
    # …NOR IS A LATIN HEADING, a line ending in a colon, as `_english_tail_of_the_row_above` already
    # holds: it heads the rows under it. Madrigal's 10-K prints "Total liabilities  656,900" over
    # "Stockholders' equity:", and the two read as the known "Total liabilities [and] stockholders'
    # equity": the total liabilities bound total liabilities and equity beside the printed one, the
    # balance sheet put out by 656,900, and every equity row lost its banner.
    fragment = _join_words(label_words).strip()
    if fragment.endswith((":", "：")) and _LATIN.search(fragment) and not _HAN.search(fragment):
        return False
    joined = _join_words(list(prev_label) + list(label_words))
    for text in (normalize_label(apply_pipeline(joined, steps)),
                 # …and the caption as PRINTED, for the same reason `_is_known_caption` tries it:
                 # the declared strips are written for the 其中：/减：/加： prefix a CAS caption
                 # carries, and the list holds the bare form.
                 normalize_label(re.sub(r"^(?:其中|加|减|其他)?[:：]\s*", "", joined.strip()))):
        if text and (text in known or text in _CAS_FACE_CAPTIONS):
            return True
    return False


# A CAPTION THAT ENDS ON A WORD NO CAPTION ENDS ON: a conjunction, a preposition, an ampersand or a
# comma. "…from associates and", "…EXCEPTIONAL ITEMS AND" name nothing until their next line is read.
# NOT AFTER A SEMICOLON: Schedule III prints its enumerated trade-payables pair as "(A) total
# outstanding dues of micro enterprises and small enterprises; and" / "(B) …", where "; and" joins
# two complete items of a list and the line below is the next item, not the rest of this one.
_HANGING_CONNECTIVE = re.compile(
    r"(?:(?<![;；])\s(?:and|or|of|in|for|to|from|with|by|on|at|the|less|including|excluding)"
    r"|[&,])\s*$", re.IGNORECASE)
# A line that opens on its own enumerator — "(B)", "(ii)", "VII.", "b)", "1." — starts an item.
_OPENS_ENUMERATED = re.compile(
    r"^\s*(?:\(\s*(?:[A-Za-z]|[ivxIVX]{1,5}|\d{1,2})\s*\)|(?:[A-Za-z]|[ivxIVX]{1,5}|\d{1,2})[.)])\s")
# The arithmetic a Schedule III total prints after its caption — "(IV-V)", "(I-II)", "(VI-VII)" —
# with an operator, so a bare "(I)" (which also closes "Total income (I)") is not read as one.
_SCHEDULE_III_ARITHMETIC_TAIL = re.compile(
    r"\(\s*[IVX]{1,5}(?:\s*[-+]\s*[IVX]{1,5})+\s*\)\s*$")


def _prints_an_amount(value_words: list[Word], fmt=None) -> bool:
    """Whether a row's figures include an AMOUNT, not only the dates of a column header.

    PetroChina's continuation balance sheet prints its column heads "December 31, 2024 …" on the
    baseline of "LIABILITIES AND", so the header line reads as a caption ending on AND with four
    figures — 31, 2024, 31, 2023 — and its second line "SHAREHOLDERS' EQUITY Notes The Group …"
    would be its tail. A year or a day of the month is a date; a caption's figures are amounts."""
    for w in value_words:
        t = w.text.strip().strip(",.;")
        if _num(t, fmt) is None or _REPORT_YEAR.match(t) or re.fullmatch(r"\d{1,2}", t):
            continue
        return True
    return False


def _english_tail_of_the_row_above(prev_label: list[Word], label_words: list[Word],
                                   steps: tuple[tuple[str, object], ...],
                                   known: frozenset[str]) -> bool:
    """Whether a label-only line on a FACE is the rest of the valued caption printed above it.

    THE INDIAN FACE SETS ITS FIGURES BESIDE A CAPTION'S FIRST LINE. Laurus Labs 2025-26 prints

        VI. Profit for the year before share of profit/(loss) from associates and   889.85  354.41
        joint venture (IV-V)
        VII. Share of profit/(loss) from associates and joint venture, net of tax      0.29    3.93

    and Asian Paints "PROFIT BEFORE SHARE OF PROFIT IN ASSOCIATES, EXCEPTIONAL ITEMS AND  5,995.46"
    over "TAX", "EARNING BEFORE INTEREST, TAX, DEPRECIATION AND AMORTISATION  7,419.72" over
    "(EBITDA) (I-II)", "(b) Income tax … on investment in equity  3.97" over "instruments through
    OCI". Every one of those second lines was folded FORWARD onto the caption beneath it — "joint
    venture (IV-V) VII. Share of profit…", "of tax" carrying the subtotal 2.84 — and the cut first
    line reached the model as a caption, with its tail read as the section of every row below it
    ("under": "TAX", "under": "(EBITDA) (I-II)").

    Three signs, any one of which settles it, all of them English and all of them on the words:

    * the caption above ENDS ON A CONNECTIVE ("…associates and", "…ITEMS AND") — it cannot be
      complete, so the line under it is its remainder whatever that line says;
    * the line ENDS ON SCHEDULE III ARITHMETIC ("joint venture (IV-V)", "(EBITDA) (I-II)") — the
      close of a total's caption, and a line printing no figure of its own;
    * the line OPENS IN LOWER CASE ("of tax", "instruments through OCI", "operations") — no
      caption of a statement starts that way, so it continues one.

    The caller has already required what makes the two lines one cell: the row above carries
    figures and a caption, nothing is pending, and the line sits tight under it in the caption
    column (`_wrap_adjacent`). A line that is itself a caption the vocabulary knows is refused on
    the third sign alone; a heading — a line ending in a colon — and a line that opens on its own
    enumerator ("(B) total outstanding dues of creditors…", "B. Items that will be reclassified")
    are never a tail. No Han text: a mainland face's tails are `_completes_the_caption_above`'s.
    And the row above must print an AMOUNT (`_prints_an_amount`), not a header's dates.
    """
    text = _join_words(label_words).strip()
    head = _join_words(prev_label).strip()
    if not text or not head or _HAN.search(text) or _HAN.search(head):
        return False
    if not _LATIN.search(text) or text.endswith((":", "：")) or _OPENS_ENUMERATED.match(text):
        return False
    if _HANGING_CONNECTIVE.search(head):
        return True
    # …or ENDS ON A SEMICOLON: the caption is a list still running. BlackRock's 2025 balance sheet
    # prints "Common stock, $0.01 par value;  2  2" over "Shares authorized: 500,000,000 at December
    # 31, 2025 and 2024;", "Shares issued: …;" and "Shares outstanding: …", and those three lines
    # were folded FORWARD onto "Additional paid-in capital 19,748 13,446" — a caption no line
    # matches, so paid-in capital reached no line and the stockholders' equity check failed by it.
    if head.endswith((";", "；")):
        return True
    if _SCHEDULE_III_ARITHMETIC_TAIL.search(text):
        return True
    return text[0].islower() and not _is_known_caption(label_words, steps, known)


# The enumeration `_CAS_SUB_LINE`/`_CAS_STATEMENT_LINE` recognise, as something to STRIP. The
# two-column path gets this from the rulebook's declared `numbering` normalisation step; the matrix
# path is handed no steps at all, so it has to strip its own.
_CAS_NUMBERING = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+、"
    r"|[(（]\s*[一二三四五六七八九十0-9０-９]+\s*[)）]"
    r"|[0-9０-９]+\s*[.．、])\s*")


def _completes_the_matrix_caption(prev_label: list[Word], label_words: list[Word]) -> bool:
    """:func:`_completes_the_caption_above`, for the statement of changes in equity.

    The same question and the same evidence — the two printed lines together are a caption
    ``_CAS_FACE_CAPTIONS`` knows while the fragment alone is not — tested on the join as ONE
    normalised string for the same reason spelled out there.

    TWO DIFFERENCES, both from this path being handed neither the rulebook's pipeline nor its
    aliases. The numbering is stripped here rather than by a declared step, so
    ``1．所有者投入的`` + ``普通股`` is compared as ``所有者投入的普通股`` against a list that holds the
    bare form. And the vocabulary is ``_CAS_FACE_CAPTIONS`` alone, which is what
    ``_is_known_caption(label_words, (), frozenset())`` already consults everywhere in this path.
    """
    if not prev_label or not label_words:
        return False
    if _is_known_caption(label_words, (), frozenset()):
        return False                    # a complete caption is a movement row, never a tail
    joined = _join_words(list(prev_label) + list(label_words))
    return normalize_label(_CAS_NUMBERING.sub("", joined.strip())) in _CAS_FACE_CAPTIONS


def _caption_continued_from_the_previous_page(
        rows: list[list[Word]], fmt, steps: tuple[tuple[str, object], ...],
        known: frozenset[str], carry_caption: str, page_chrome: frozenset[str],
        entity_signals: tuple[tuple[Basis, str], ...],
        ) -> tuple[list[Word], str] | None:
    """The completed caption when this page OPENS with the rest of the previous page's last one.

    Row reconstruction runs per PAGE, so the head is gone by the time the tail is read. On 300319
    the consolidated income statement's OCI block ends page index 102 with

        归属母公司所有者的其他综合收益        -10,758,236.29    -305,285.33

    and page index 103 opens — under the running header — with 的税后净额. The caption stayed
    truncated at 归属母公司所有者的其他综合收益, bound nothing, and its figures sat in
    `engine_unclassified_face__profit_and_loss__unresolved_section__*`.

    THE SAME EVIDENCE `_completes_the_caption_above` USES — the two together are a caption the
    vocabulary knows while the fragment alone is not — with the page boundary's own conditions
    added. It is deliberately the strictest test in this module, because a wrong splice destroys a
    caption and files a figure under it, which is worse than a truncation:

      * the fragment is this page's FIRST body row, so nothing was stepped over to reach it —
        above it only chrome, which `_is_noise_row` is the module's own test for;
      * it is label-only and carries no note reference;
      * it has PRINTABLE caption text. 000709's statement of changes in equity opens two pages
        with a row of nil dashes, and `- - - -` normalises AWAY — so without this it "completes"
        二、本年期初余额 and 1．提取盈余公积, which are complete captions already;
      * the previous page's last captioned row already HAD its figures, which is the only
        condition the caller can check: `carry_caption` is passed only then;
      * and the join is in the vocabulary while the fragment alone is not.

    MEASURED over all 1079 pages of the five filings, every (previous page's last captioned row
    with figures, this page's first label-only row) pair: FOUR satisfy the vocabulary and exactly
    ONE satisfies every condition — the one above. Two of the other three are 000709's nil-dash
    rows, refused by the printable-text condition. The fourth,
    `2．其他权益工具持有者投入资` + `本` on 300319's equity statement, is read by the MATRIX path,
    which this does not touch.
    """
    if not carry_caption:
        return None
    for row in rows:
        label_words, note_ref, value_words = _scan_row(row, fmt)
        if not label_words and not value_words:
            continue
        label = apply_pipeline(_join_words(label_words), steps)
        if _is_noise_row(label, [v.text for v in value_words], steps, entity_signals,
                         page_chrome):
            continue
        # the first BODY row, and everything below decides about THIS row alone
        if value_words or note_ref is not None or not label_words:
            return None
        text = _join_words(label_words)
        if not (_HAN.search(text) or _LATIN.search(text)):
            return None                  # a row of nil dashes is not a caption's tail
        if _is_known_caption(label_words, steps, known):
            return None                  # a complete caption is a line of its own
        joined = _join_words(list(label_words))
        whole = normalize_label(apply_pipeline(carry_caption + joined, steps))
        if whole and (whole in known or whole in _CAS_FACE_CAPTIONS):
            return row, carry_caption + joined
        # …OR THE BRACKETS SAY SO ON BOTH SIDES OF THE BREAK: the previous page's caption leaves a
        # bracket open, this fragment closes one it never opened, and together they balance. That
        # is punctuation, independent of the vocabulary, and a complete caption does neither — so
        # it cannot glue two of them. 600990's cash-flow supplement: 经营性应付项目的增加（减少以
        # holds -242,203,660.48 at the foot of page index 165, and page 166 opens “－”号填列）.
        tail = apply_pipeline(joined, steps)
        if (opens_a_bracket_it_never_closes(carry_caption)
                and _closes_a_bracket_it_never_opened(tail)
                and not opens_a_bracket_it_never_closes(carry_caption + joined)
                and not _closes_a_bracket_it_never_opened(carry_caption + joined)):
            return row, carry_caption + joined
        return None
    return None


# THE COLUMN HEADER OF A CAS NOTE TABLE, which is a label-only row and therefore folds forward
# like a caption's head. `_looks_like_header` cannot see it — that test accepts ALL-CAPS or a
# trailing colon, and a Chinese header has neither — and `_HDR_LABEL` is consulted only by
# `_is_noise_row`, which runs AFTER the fold and requires every value on the row to be a date.
#
# MEASURED on 澜起科技 688008's related-party note (page index 242). Its ②应付项目 table prints one
# header row, 项目名称 关联方 期末账面余额 期初账面余额, and it was folded onto the first data row:
#
#     项目名称关联方期末账面余额期初账面余额应付账款英特尔公司 -    1,403,741.56
#
# so the group heading 应付账款 — which is the caption, the row's own text being a counterparty
# NAME — no longer starts the label and no anchored `row_caption_any` pattern could reach it. The
# ①应收项目 table above it escaped only because its header is split over three rows.
#
# WHY 期末账面余额 AND NOT 期末余额. `_HDR_LABEL` already carries 期末余额|期初余额, which is why the
# same header reads correctly on 河钢股份 000709 — that filing prints the plain form. 期末账面余额 is
# the 账面 variant and contains neither 期末余额 nor 期初余额 as a substring, so nothing matched it.
#
# 项目名称 IS A HEADER WORD AND NEVER A LINE ITEM — it is "item name", the caption OF the caption
# column — which is the same ground on which `_CAS_FACE_CAPTIONS` excludes 项目 and `_HDR_LABEL`
# anchors it.
_NOTE_COLUMN_HEADER = re.compile(
    r"项目名称|項目名稱"
    r"|期末账面余额|期初账面余额|期末賬面餘額|期初賬面餘額|期末帳面餘額|期初帳面餘額")


def _is_note_column_header(label_words: list[Word],
                           steps: tuple[tuple[str, object], ...]) -> bool:
    """Whether this label-only row is a note table's column header rather than a caption."""
    return bool(_NOTE_COLUMN_HEADER.search(apply_pipeline(_join_words(label_words), steps)))


def _is_units_caption(label_words: list[Word]) -> bool:
    """Whether a label-only row is the column-units caption rather than a section banner.

    A units caption is printed once per value column, so a two-period statement prints
    "RMB'000 RMB'000" and its bilingual twin "人民幣千元 人民幣千元". The banner branch drops a
    caption that NORMALISES AWAY, which catches the single form and not the repeated one — and the
    repeated one then scoped every row beneath it to a unit. Every word has to be a units token, so
    a genuine banner that merely mentions one ("TOTAL, in thousands") is untouched.
    """
    words = [w.text.strip() for w in label_words if w.text.strip()]
    return bool(words) and all(_UNITS_TOKEN.search(w) for w in words)


def _ends_with_colon(text: str, steps: tuple[tuple[str, object], ...]) -> bool:
    """Whether a caption ends in a colon, fullwidth one included.

    A bilingual filing writes "其他全面收益：" with the FULLWIDTH colon, which a bare
    ``endswith(":")`` does not see — so the sub-heading was taken for a section banner and
    displaced the section for every row beneath it. The rulebook's fullwidth→halfwidth step is
    what makes it count.
    """
    return apply_pipeline(text, steps, exclude=("case_fold", "trailing_colon")).endswith(":")


# ── scope_selection.entity_scope ─────────────────────────────────────────────────────────────
#
# Which side of a two-basis column header a declared signal names. ``entity_scope.signals`` is one
# flat list ("Group", "Consolidated", 本集團, 綜合, "Company", 本公司), so the side has to be read
# off the wording — but the VOCABULARY is the rulebook's: a signal it does not declare is not
# detected, and one it adds is.
_GROUP_WORDS = re.compile(r"group|consolidat|集團|集团|綜合|综合|合併|合并", re.IGNORECASE)
_COMPANY_WORDS = re.compile(r"company|standalone|separate|公司|單獨|单独", re.IGNORECASE)
# Read with the v2 signal list alone, a statement headed "Consolidated | Standalone" would lose
# its Company side ("Standalone"/"Separate" are not declared) and the both-or-nothing rule would
# then refuse the whole header. These are the two words the engine read before any rulebook
# declared one, kept as a compatibility vocabulary — not as a widening of it.
_LEGACY_SIGNALS = ("Consolidated", "Standalone", "Separate")


def _norm_signal(text: str) -> str:
    """A header cell reduced to its bare word, for an ANCHORED comparison against a signal."""
    t = unicodedata.normalize("NFKC", text).translate(_WIDTH_MAP).strip()
    return t.strip("()[]{}:;,.'\"“”‘’*†‡#-–—_ ").lower()


def _entity_signals(scope: ScopeSelection | None) -> tuple[tuple[Basis, str], ...]:
    declared = list((scope.entity_scope.signals if scope else []) or [])
    out: list[tuple[Basis, str]] = []
    for sig in declared + [s for s in _LEGACY_SIGNALS if s not in declared]:
        word = _norm_signal(sig)
        if not word:
            continue
        if _GROUP_WORDS.search(word):
            out.append((Basis.CONSOLIDATED, word))
        elif _COMPANY_WORDS.search(word):
            out.append((Basis.STANDALONE, word))
    return tuple(dict.fromkeys(out))


def _signal_side(token: str, signals: tuple[tuple[Basis, str], ...]) -> Basis | None:
    """The basis a header CELL names, or None.

    Anchored on the whole cell, and deliberately not sharing ``_CONSOL``/``_STANDALONE`` with
    ``_matrix_basis``: that one scans whole-page text, where "the Company" and "… Company
    Limited" appear constantly. Here the cell must BE the signal, so a running header and a note
    sentence about the Company cannot define a band.
    """
    word = _norm_signal(token)
    if not word:
        return None
    return next((b for b, s in signals if s == word), None)


def _is_basis_caption_row(label: str, vals: list,
                          signals: tuple[tuple[Basis, str], ...]) -> bool:
    """The two-basis BAND ROW itself — a caption made of nothing but basis signals, over "amounts"
    that are all date fragments.

    "Group" / "Company" is printed paragraph-tight above the year captions, so
    ``_merge_wrapped_labels`` folds the two lines together and the column header reaches the main
    loop as a row labelled "Group Company" carrying 2024, 2023, 2024, 2023. The row that DECLARES
    the banding is furniture; emitted as data it files the column YEARS as figures, and a year read
    as a figure is the worst kind of wrong number — 2,024 is a plausible amount, it sits in a real
    value column under a real basis, and no downstream total contradicts it.

    Recognised from the same declared ``entity_scope.signals`` that define the banding: EVERY token
    of the caption has to be one of them. That is what keeps a sentence naming both entities ("The
    Group and the Company had no material contingent liabilities") and a genuine line whose figures
    merely happen to be small ("Number of employees  28  25") reporting their values.
    """
    if not vals or not all(_is_date_ish(v) for v in vals):
        return False
    tokens = [t for t in re.split(r"[\s/|·、,，()（）:：]+", label) if t]
    if not tokens:
        return False
    return all(_signal_side(t, signals) is not None for t in tokens)


# The page classifier's own verdict on whose figures a page presents, as a basis.
#
# ``classify._scope_of`` resolves this from the page TITLE ("consolidated statement of financial
# position" vs "statement of financial position") and, for a face-titled page with no consolidation
# token, from whether the page sits after the notes — which is where an HKEX filing prints the
# Company's own statement. It is written to ``PageSource.scope`` and, until this mapping existed,
# read by nothing: the reconstructor was never told, so a Company-only page with no two-basis column
# header read as consolidated and its figures were ADDED to the Group's under the same keys.
#
# "mixed" is deliberately absent. A page captioned for both entities is exactly the case
# :func:`_basis_bands` exists for, and only the caption geometry can say which COLUMNS are whose; a
# page-wide basis would file half of them wrongly. A page whose scope is mixed but where no band
# survived the geometric guards keeps the consolidated default rather than guessing.
_PAGE_SCOPE_BASIS: dict[str, Basis] = {
    "consolidated": Basis.CONSOLIDATED,
    "company": Basis.STANDALONE,
}


def _company_only_stems(scope: ScopeSelection | None) -> tuple[tuple[str, ...], ...]:
    """Caption stems for each declared ``company_only_markers`` entry.

    The marker is declared as a canonical_key inside a sentence ("Presence of
    bs_non_current_assets__investments_in_subsidiaries on the face is strong evidence the column
    is company-only, since consolidation eliminates it"), so the stems come from the key's own
    tail: ``investments_in_subsidiaries`` → "investment" + "subsidiar".
    """
    stop = {"in", "of", "and", "to", "the", "for", "on", "at", "a"}
    out: list[tuple[str, ...]] = []
    for marker in ((scope.entity_scope.company_only_markers if scope else []) or []):
        for tail in re.findall(r"[a-z][a-z0-9_]*__([a-z0-9_]+)", marker):
            stems = []
            for tok in tail.split("_"):
                if tok in stop or len(tok) < 3:
                    continue
                stems.append(tok[:-3] if tok.endswith("ies") else tok.rstrip("s"))
            if stems:
                out.append(tuple(stems))
    return tuple(out)


def _names_company_only(label: str, stems: tuple[tuple[str, ...], ...]) -> bool:
    low = label.lower()
    return any(all(s in low for s in group) for group in stems)


# THE CAS FACE FORMAT'S OWN ENUMERATION of its top-level lines: 一、营业总收入, 二、营业总成本,
# 三、营业利润, 四、利润总额, 五、净利润, 六、其他综合收益的税后净额, 七、综合收益总额, 八、每股收益.
# A mainland statement numbers its statement-level lines and nothing else — a component is
# prefixed 其中： or 加： or 减：, or carries no prefix at all — so this is structural evidence of
# a total, not a phrase test on the wording.
#
# THE DISTINCTION MATTERS BECAUSE A CAPTION TEST WAS ALREADY REFUSED HERE, and rightly: a test
# broad enough to catch "Total current tax" also catches "Total return on funds", which is a
# detail line. An enumerated caption cannot be a detail line: the enumeration is the statement's
# spine and a filing prints at most eight of them.
#
# The negative lookahead for a digit is load-bearing. The same page prints its NOTE REFERENCES in
# the same form — 七、61, 七、70 — and one of those arrives as a row's whole label when the
# caption beside it is lost. A note reference is not a subtotal of anything.
_CAS_STATEMENT_LINE = re.compile(r"^[一二三四五六七八九十]+、\s*(?![0-9０-９])[^\s]")

# THE SAME SPINE ONE LEVEL DOWN: （一）… / 1.… / （1）… / 1、…, which a mainland face uses for the
# lines nested under an enumerated one. `_CAS_STATEMENT_LINE` covers 一、…十、 only.
#
# WHY THE ENUMERATION AND NOT THE WORDING. `known`/`_CAS_FACE_CAPTIONS` answers "is this line a
# caption?" from the vocabulary, and it cannot answer for a line captioned 其他 — "other" is too
# generic to admit to the list, which states that fragments and header words are "deliberately
# absent". But a mainland statement NUMBERS its lines and nothing else, so `7.` is proof this line
# starts one. That is the same structural reading `_CAS_STATEMENT_LINE` already makes of 七、.
#
# WHAT IT LEAVES GLUED WITHOUT IT. 7.其他 and （7）其他 are printed with no figure — the statutory
# layout, whether the filer used it or not — so each was read as a wrapped caption's HEAD and
# folded onto the line beneath: 7.其他六、综合收益总额 on all three mainland filings, and on the
# equity statement 2．提取一般风险准备3．对所有者（或 and
# 普通股2．其他权益工具持有者投入资本3．股份支付计入所.
#
# THE ARABIC FORM REQUIRES A CJK CAPTION after the marker, so a bare "1." stays a note reference
# and an English "1. Revenue" is untouched — no HKEX filing enumerates its face this way.
_CAS_SUB_LINE = re.compile(
    r"^[(（]\s*[一二三四五六七八九十0-9０-９]+\s*[)）]\s*[^\s0-9０-９]"
    r"|^[0-9０-９]+\s*[.．、]\s*[\u3400-\u9fff]")


def _opens_its_own_line(label_words: list[Word]) -> bool:
    """Whether this printed line's own enumeration shows it STARTS a line of the statement.

    Read on the raw words rather than a normalised caption, because the rulebook's declared
    pipeline strips exactly the numbering this is reading (`numbering` in ``normalisation``).
    """
    text = _join_words(label_words).strip()
    return bool(text) and bool(_CAS_STATEMENT_LINE.match(text) or _CAS_SUB_LINE.match(text)
                               or _AGE_BUCKET.match(text))


# AN AGEING BUCKET IS A LINE OF ITS OWN — "1 年以内", "1 至2 年", "3 年以上". A table breaking an
# ageing band down prints the band's name on a line of its own and its sub-heading under it
# (1 年以内 / 其中：1 年以内分项 / 1 年以内 222,936,138.65), and without this both label-only lines
# were folded onto the bucket's own caption: "1 年以内其中：1 年以内分项 1 年以内".
_AGE_BUCKET = re.compile(r"^\d{1,3}\s*(?:[-–—~至]\s*\d{1,3}\s*)?(?:年|个月|個月|月|天|日)")

# AND ITS TOTALS, which carry no enumeration. The balance sheet is not enumerated at all — its
# spine is 流动资产合计 / 非流动资产合计 / 资产总计 / 流动负债合计 / 负债合计 /
# 所有者权益合计 / 负债和所有者权益总计 — and the cash flow statement's activity subtotals are
# 经营活动现金流入小计 and its siblings. Measured on 688008, all eleven were swept into a
# section's residual bucket, so bs_nca__other_non_current_assets carried 资产总计 (12.2bn) and
# 负债合计 added on top of the assets it is meant to be the residual of.
#
# 合计 / 总计 / 小计 END the caption; they are never the whole of it and never in the middle. A
# component of a total reads 其中：… and a detail line carries none of them, so — unlike the
# English "Total …" test this deliberately does not spell — there is no caption on a mainland face
# that ends this way and is a detail. Traditional forms included for a Hong Kong printing of the
# same statement. ``on_face`` at the call site: inside a NOTE, 合计 is the note table's own total
# and the note→face tie already reads it as one.
# A FACE ROW THAT ENDS THE SUB-HEADING BLOCK ABOVE IT rather than belonging to it: a total and the
# statement's own bottom lines (profit before tax, profit for the year, operating profit, gross
# profit). Not a "Net …" line: "Net gain on disposal of …" is a row of an "Adjustments for:" block.
# See "WHERE A FACE SUB-HEADING'S BLOCK ENDS" in `build_line_items`.
_CLOSES_A_FACE_BLOCK = re.compile(
    r"(?i)^\W*total\b|\bbefore\s+(?:income\s+)?tax(?:ation)?\b"
    r"|\bfor\s+the\s+(?:year|period)\b|^\W*gross\s+profit|^\W*operating\s+(?:profit|loss)"
    r"|^\W*(?:profit|loss)\s+from\s+operati|(?:合计|合計|总计|總計|小计|小計|总额|總額)\s*$")
_CAS_TOTAL_LINE = re.compile(r"(合计|合計|总计|總計|小计|小計)\s*$")

# A SCHEDULE III FACE PRINTS ITS TOTALS WITH THEIR ARITHMETIC: "III. Total income (I + II)",
# "Total expenses (IV)", "V. Profit before exceptional items and tax (III - IV)". The bracket of
# upper-case roman numerals is the face saying the line is computed from the lines it names, which
# is what a total is — read as a line, f1's Ind AS run swept III, IV, V and VII into the
# other-operating-expenses residual once "IX. Profit for the year" stopped being refused.
_SCHEDULE_III_TOTAL_LINE = re.compile(r"\(\s*[IVX]{1,5}(?:\s*[-+]\s*[IVX]{1,5})*\s*\)\s*$")

# TWO STATEMENTS, ONE PAGE, TWO ENTITIES. A mainland filing prints its primary statements in
# numbered pairs — 1、合并资产负债表 then 2、母公司资产负债表, 5、合并现金流量表 then
# 6、母公司现金流量表 — and a short statement pair FITS ON ONE PAGE. Every other way this module
# decides a basis is per-page or per-COLUMN: a two-basis header band attributes columns
# (`_basis_bands`, the HKEX "Group | Company" layout), `PageSource.scope` covers a whole page, and
# `company_only_markers` infers one entity for a whole page. None of them can change the answer
# part-way DOWN a page, so on the page holding both cash-flow statements the classifier saw 合并
# first — it is tested first, deliberately, so "the Company and its subsidiaries" is not read as
# the Company — and filed the PARENT-COMPANY statement as the Group's.
#
# Measured on 000709, page 88, which carries both: 销售商品、提供劳务收到的现金 was emitted twice
# as `consolidated|current`, once at 113,973,832,889.31 (the Group's) and once at
# 92,143,224,538.02 (the Company's), and a concept reached by two rows is SUMMED — so the
# consolidated cash receipts published 206 billion against a printed 114 billion. Every line of
# both statements was affected, and 收到的税费返还 the same way.
#
# THE TITLE IS THE EVIDENCE and it is printed on its own line, which is why this is a y-ordered
# switch rather than a fourth guess: the row naming the entity precedes the rows it governs, and
# it names it explicitly. Recognised only when the title is EXHAUSTED by the pattern — a numbered
# prefix, the entity, the statement — so that a note captioned 母公司现金流量表补充资料 does not
# move the basis of the note it belongs to.
_CAS_STATEMENT_TITLE_ENTITY = re.compile(
    r"^\s*(?:[0-9０-９]{1,2}\s*[、.．]\s*)?(合并|合並|合併|母公司|本公司)\s*"
    r"(?:资产负债表|資產負債表|利润表|利潤表|现金流量表|現金流量表|综合收益表|綜合收益表"
    r"|所有者权益变动表|所有者權益變動表|股东权益变动表|股東權益變動表)\s*$")
_CAS_TITLE_BASIS: dict[str, Basis] = {
    "合并": Basis.CONSOLIDATED, "合並": Basis.CONSOLIDATED, "合併": Basis.CONSOLIDATED,
    "母公司": Basis.STANDALONE, "本公司": Basis.STANDALONE,
}


def _title_entity_basis(label: str) -> Basis | None:
    """The entity a mainland statement TITLE names, or None when the row is not such a title."""
    m = _CAS_STATEMENT_TITLE_ENTITY.match(label or "")
    return _CAS_TITLE_BASIS.get(m.group(1)) if m else None


_CONSOL = re.compile(r"consolidat", re.IGNORECASE)
_STANDALONE = re.compile(r"standalone|separate", re.IGNORECASE)
# No column header is printed in the lower half of a page. This bounds the region below when the
# page reports no figure at all (a page of prose), which is the only case the value block cannot.
_HDR_PAGE_FRACTION = 0.5
# Clear air between two column captions. Word spacing inside one phrase is an order of magnitude
# tighter, which is what separates a two-caption band row from a sentence naming both entities.
_CAPTION_GAP = 0.03


def _carries_amounts(row: list[Word], fmt=None) -> bool:
    """Whether a row reports a real figure (a year or a day-of-month is not one)."""
    for w in row:
        tok = w.text.strip()
        d = _num(tok, fmt)
        if d is not None and _is_money_like(tok, fmt) and not _is_date_ish(d):
            return True
    return False


def _header_region(rows: list[list[Word]], fmt=None) -> list[list[Word]]:
    """The rows that make up the statement's column-header band, bounded by GEOMETRY.

    A basis caption, a period caption, a units caption and a restatement marker are all parts of one
    printed thing — the header band over the value columns — so they share one bound. That bound
    used to be a count of eight printed rows, which is a bound on the wrong quantity: a bilingual
    filing stacks a running header in two languages, a statement title in two languages, a
    "for the year ended …" caption in two languages and a units line before it reaches the basis
    captions, which then land on row 9 and the Group|Company banding was lost — on exactly the
    filings this corpus is made of.

    The geometry that DOES bound the band is the value block: every column caption is printed ABOVE
    the first figure of the statement (the first row is included, because a units caption is
    sometimes set on it). The page fraction is the fallback bound for a page that reports no figure
    at all, where "above the figures" says nothing. Widening the region cannot loosen detection:
    every guard in :func:`_basis_bands` is geometric and each one is a veto.

    THE PAGE FRACTION IS THE FALLBACK, NOT A SECOND BOUND, and applying it as both discarded real
    headers. A mainland annual report prints several notes to a page — 688008's page 219 carries
    notes 59, 60 and 61 — and note 61's own header band sits at y=0.68/0.70, so every caption over
    its columns was thrown away by a 0.5 cut-off while "above this table's first figure" had
    already bounded the band correctly. What was lost is the two-level grid: the note prints
    本期发生额 | 上期发生额 over 收入 | 成本 | 收入 | 成本, and with the header invisible the four
    columns fell back to positional labels — so the CURRENT period's cost was published as the
    PRIOR period's revenue. Sales (Revenues) read 1,516,811,244.12 for 2023 against a printed
    2,278,141,066.50, and the figure it took is this year's cost of sales.
    """
    first = next((i for i, r in enumerate(rows) if _carries_amounts(r, fmt)), None)
    if first is not None:
        return rows[:first + 1]
    # No figure anywhere, so "above the figures" says nothing and the page fraction is all there is.
    return [r for r in rows if _row_box(r).y0 <= _HDR_PAGE_FRACTION]


def _column_header_region(rows: list[list[Word]], fmt=None) -> list[list[Word]]:
    """`_header_region`, starting at the last row that captions both periods in words.

    A HEADER THAT NAMES BOTH PERIODS IN WORDS IS THE COLUMN HEADER, and what is printed above it is
    not. 000883's consolidated balance sheet opens halfway down the page its audit report ends on:
    the report's signing date 二〇二五年四月二十三日 was read as the period over both columns, and
    its sentence "…对本期财务报表审计最为重要…" as a one-period header that declared no columns, so
    the page's two figure rows showed no columns and 交易性金融资产 — printed under 期初余额 only —
    was filed as the current year's. Rows below that header still count.
    """
    region = _header_region(rows, fmt)
    worded = [i for i, row in enumerate(region) if _names_both_periods(row)]
    return region[worded[-1]:] if worded else region


_YEAR_CELL = re.compile(r"^(?:19|20)\d{2}$")


def _bands_with_a_figure(value_bands: list[float], col_xs: list[list[tuple[float, str]]],
                         fmt=None) -> list[float]:
    """``value_bands`` less any band whose members are all date fragments.

    Membership by nearest band, the same assignment `_nearest_col` makes when a value is placed,
    so a band is judged on exactly the tokens that will be filed under it.
    """
    if len(value_bands) < 2:
        return value_bands
    has_figure = [False] * len(value_bands)
    year_rows = [0] * len(value_bands)
    for row in col_xs:
        years_here: set[int] = set()
        for xc, text in row:
            col = _nearest_col(xc, value_bands)
            value = _num(text, fmt)
            if col is not None and value is not None and not _is_date_ish(value):
                has_figure[col] = True
            elif col is not None and _YEAR_CELL.match(text.strip()):
                years_here.add(col)
        for col in years_here:
            year_rows[col] += 1
    # A COLUMN OF YEARS ON EVERY ROW IS A COLUMN. A title's or a header's date fragments are a
    # row or two; Welltower's 2024 Schedule III prints "Year Acquired" and "Year Built" on each of
    # its 1,800-odd property rows, and with both bands dropped as dates the two years of a row fell
    # into one band and one of them was dropped as a duplicate — 4,104 figures over 48 pages. A
    # band of bare years is kept where most of the page's figure rows print one, and it stands
    # right of a figure column: a year printed as a row's CAPTION is at the left (`_caption_years`).
    #
    # 10-K ONLY, as `_one_figure_per_row`: measured where it was built (Welltower) and nowhere
    # else it was needed.
    first_figure = next((i for i, ok in enumerate(has_figure) if ok), None)
    need = max(_COL_MIN_ROWS + 2, len(col_xs) // 2)
    for col, rows in enumerate(year_rows):
        if (_US_10K_ROWS.get() and not has_figure[col] and rows >= need
                and first_figure is not None and col > first_figure):
            has_figure[col] = True
    kept = [x for x, ok in zip(value_bands, has_figure) if ok]
    # No band qualifies on a filing that prints its figures ungrouped, and dropping every column
    # would lose the page. Today's answer is better than none.
    return kept or value_bands


# The page's own folio, printed as "150 / 256". A row of it is not a statement row and its two
# numbers are not figures — and they are neither years nor days of the month, so a date-fragment
# test cannot see them. On 688008's balance sheet the folio's 150 and 256 were the only
# non-date numbers supporting the phantom column the title's and the header's date fragments had
# created, so without this the column survived and every current-year figure on the page was
# filed under a slot nothing reads.
_FOLIO_SEP = re.compile(r"^[/／]$")
# Where a page's foot begins, as a fraction of its height — a bare folio is printed below it.
_FOLIO_FOOT = 0.9


def _is_folio_row(row: list[Word], fmt=None) -> bool:
    """Whether this row is the page's folio and nothing else.

    Three conditions together, because each alone is a real statement row somewhere: the row
    carries a bare separator, every other token on it is a number, and none of those numbers is
    grouped or fractional. "Total assets 12,218,911,386.38" fails the first, a two-column
    comparative fails the first, and "6 / 12" as a ratio row — were a filing to print one — has
    no caption either and is the case this deliberately also refuses.

    AND A BARE PAGE NUMBER AT THE FOOT. 000883 prints its folio as "107" alone under the last
    line, with no separator; counted as a figure under no column, it vetoed the header's own
    column reading (`_header_declared_bands`) on the page where the balance sheet opens two rows
    from the bottom. One token, an ungrouped integer of at most three digits, in the bottom
    tenth of the page: a statement line carries its caption beside its figure.
    """
    tokens = [w for w in row if w.text.strip()]
    if (len(tokens) == 1 and re.fullmatch(r"\d{1,3}", tokens[0].text.strip())
            and tokens[0].bbox.y0 >= _FOLIO_FOOT):
        return True
    if not any(_FOLIO_SEP.match(w.text.strip()) for w in row):
        return False
    for w in row:
        text = w.text.strip()
        if _FOLIO_SEP.match(text):
            continue
        value = _num(text, fmt)
        if value is None or value != int(value) or any(m in text for m in (",", ".")):
            return False
    return True


def _value_area(value_bands: list[float],
                col_xs: list[list[tuple[float, str]]]) -> tuple[float, float] | None:
    """The horizontal extent of the page's figures, from the detected columns when there are any
    and from the figures themselves when the page is too sparse to have columns."""
    xs = list(value_bands) or sorted(x for row in col_xs for x, _ in row)
    return (xs[0], xs[-1]) if len(xs) >= 2 else None


def _over_value_columns(xc: float, area: tuple[float, float] | None) -> bool:
    """Whether a caption stands OVER the figures it would band.

    Prose mentioning the Group and the Company sits in the label column; a column caption sits
    above the numbers. Without this test one sentence on a notes page defines the page's bands.
    """
    if area is None:
        return False
    lo, hi = area
    pad = max(0.05, (hi - lo) * 0.25)
    return lo - pad <= xc <= hi + pad


def _nearest_col(x: float, value_bands: list[float]) -> int | None:
    if not value_bands:
        return None
    return min(range(len(value_bands)), key=lambda i: abs(value_bands[i] - x))


def _basis_bands(rows: list[list[Word]], value_bands: list[float] | None = None,
                 area: tuple[float, float] | None = None, *,
                 signals: tuple[tuple[Basis, str], ...] = (), fmt=None, log=None,
                 page_index: int | None = None) -> list[tuple[Basis, float]]:
    """Detect a two-basis column header (Group | Company, Consolidated | Standalone) and return
    each basis caption's horizontal centre, so value columns can be attributed to a basis.

    Every guard here answers a way the previous version got it wrong, and each of them is why the
    result is empty (single-basis, everything consolidated) rather than approximate:

    * It scanned EVERY row, so any prose row mentioning one of the words could define the bands —
      on a notes page "The Group and the Company had no material contingent liabilities" is such
      a row. Bounded now to the header REGION (see :func:`_header_region`), which narrows the
      existing Consolidated/Standalone detection too: that is the intent, a basis caption is part
      of the column header.
    * It ran on the MERGED rows, where a wrapped basis caption has been glued onto the period
      line — the geometry the tests below rely on then describes the merged block, not the print.
      The caller passes the unmerged rows.
    * ``_basis_for`` returns the NEAREST band, so ONE stray caption relabels a whole page. Both
      sides must be present (both-or-nothing) and each must sit over the value columns.
    * A false positive does not merely mislabel: it SPLITS a two-column comparative, so last
      year's figures are read as this year's for another entity. Corrupting the periods is worse
      than leaving the Group/Company gap open, so every test is a veto.
    """
    signals = signals or _entity_signals(None)
    for row in _header_region(rows, fmt):
        # A band row captions columns; a row that also reports an amount is a statement line, or
        # prose citing one.
        if _carries_amounts(row, fmt):
            continue
        hits: list[tuple[Basis, float, int]] = []
        for ri, run in enumerate(_x_runs(row, _CAPTION_GAP)):
            for w in run:
                side = _signal_side(w.text, signals)
                if side is not None and _over_value_columns(_xc(w), area):
                    hits.append((side, _xc(w), ri))
        if len({b for b, _, _ in hits}) < 2:
            continue                              # both-or-nothing
        group = [(x, ri) for b, x, ri in hits if b is Basis.CONSOLIDATED]
        company = [(x, ri) for b, x, ri in hits if b is Basis.STANDALONE]
        if {ri for _, ri in group} & {ri for _, ri in company}:
            # One contiguous phrase naming both ("The Group and the Company had no…") is a
            # sentence. Two captions stand apart, each over its own columns.
            continue
        cols_g = {_nearest_col(x, value_bands or []) for x, _ in group}
        cols_c = {_nearest_col(x, value_bands or []) for x, _ in company}
        if value_bands and cols_g & cols_c:
            continue                              # both captions over one column: nothing to split
        if not value_bands and min(abs(gx - cx) for gx, _ in group for cx, _ in company) < 0.08:
            continue                              # too close together to be separate columns
        bands = [(b, x) for b, x, _ in hits]
        if log:
            named = ",".join(f"{b.value}@{x:.2f}" for b, x in bands)
            log(f"extract:page={page_index}:entity_scope=two_basis_header({named})")
        return bands
    return []


def _basis_for(x: float, bands: list[tuple[Basis, float]]) -> Basis:
    """The basis nearest to a figure that sits under no detected column — the fallback. Columns
    themselves are assigned by :func:`_basis_of_columns`, which does not use distance alone."""
    if not bands:
        return Basis.CONSOLIDATED
    return min(bands, key=lambda b: abs(b[1] - x))[0]


def _basis_of_columns(value_bands: list[float],
                      bands: list[tuple[Basis, float]]) -> dict[int, Basis]:
    """Which basis each value column belongs to.

    A basis caption governs a CONTIGUOUS run of columns — that is what a band is — and it may be
    anchored anywhere over that run: left-aligned in one filing, centred in another. Nearest-
    caption assignment therefore breaks on the middle columns of a four-column page: with "Group"
    printed over its first column and "Company" over its own, the Group's comparative comes out
    0.001 nearer the Company caption, and last year's Group figures are read as the Company's
    current year. Equal runs when the columns divide evenly by the number of captions — a
    two-basis comparative prints the same periods for each entity — and otherwise the nearest
    caption, made monotonic so the runs stay contiguous.
    """
    if not value_bands:
        return {}
    if not bands:
        return {i: Basis.CONSOLIDATED for i in range(len(value_bands))}
    ordered = [b for b, _ in sorted(bands, key=lambda b: b[1])]
    # A basis can be captioned twice ("Group" and "Consolidated" over the same pair); dedupe
    # keeping printed order, or the run count would exceed the number of bands.
    ordered = list(dict.fromkeys(ordered))
    n, k = len(value_bands), len(ordered)
    if k == 1:
        return {i: ordered[0] for i in range(n)}
    if n % k == 0:
        width = n // k
        return {i: ordered[min(i // width, k - 1)] for i in range(n)}
    centres = sorted({b[1] for b in bands})
    out: dict[int, Basis] = {}
    seen = 0
    for i, x in enumerate(value_bands):
        idx = min(range(len(centres)), key=lambda j: abs(centres[j] - x))
        seen = max(seen, min(idx, k - 1))
        out[i] = ordered[seen]
    return out


# Value columns are printed on a tight vertical alignment — every figure in the current-period
# column shares an x-centre to within a fraction of the column gap. This is the width within
# which two figures are taken to be in the same column.
#
# It is measured on x-CENTRES, and a centre drifts with the width of the number printed in a
# right-aligned column: "1,204,500" and "980" in one column are ~0.025 of the page apart. So the
# tolerance has to be wider than that drift and narrower than the gap between two comparative
# columns (~0.12 of the page). The matrix path clusters right EDGES instead, which do not drift, and
# its columns are pitched several times closer together — so it needs its own, much tighter value
# (`_MATRIX_COL_TOL`). Both used to be spelled `_COL_TOL`: the matrix definition came second and
# silently governed this path too, at 0.012, where a right-aligned column of mixed-width figures
# fragments into clusters too small to survive `_COL_MIN_ROWS` — the page then had no columns at
# all and every row fell back to positional order, which is the mis-load `_value_column_bands`
# exists to prevent.
_COL_TOL = 0.035
# A column has to be used by several rows to be a column at all, so a stray figure in a footnote
# or a page number never becomes one.
_COL_MIN_ROWS = 3


def _value_column_bands(value_xs: list[list[tuple[float, str]]],
                        nil_xs: list[float] | None = None) -> list[float]:
    """The x-centres of the statement's value columns, from the figures on the page.

    A row's period CANNOT be taken from the order of its own values. When a filing reports a line
    in one period only — "Pledged deposits" with a prior-year figure and no current one — the
    single figure sits under the PRIOR column, and reading it as "the first value, therefore
    current" files real money against the wrong year. It is silent: the row looks fine, and only
    the section subtotal reveals it, over-stating one period and under-stating the other by the
    same amount.

    A note-reference column is excluded, because it is not a period. Statements print note refs
    in their own narrow column, and where enough rows carry one it aligns as tightly as any money
    column — so taken as column 0 it makes every real figure on the page one period too late, and
    a whole page of current-year figures is filed against the prior year. What distinguishes it is
    its contents: bare 1–2 digit integers, never formatted amounts.

    Returns [] when the page has no columnar structure to speak of, and the caller falls back to
    positional order.
    """
    flat = sorted((x, t) for xs in value_xs for x, t in xs)
    if not flat:
        return []
    clusters: list[list[tuple[float, str]]] = [[flat[0]]]
    for item in flat[1:]:
        if item[0] - clusters[-1][-1][0] <= _COL_TOL:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    if _US_10K_ROWS.get():
        clusters = _one_figure_per_row(clusters, value_xs)

    def is_note_column(cluster: list[tuple[float, str]]) -> bool:
        notes = sum(1 for _, t in cluster if _is_note_number(t))
        return notes >= max(2, int(0.8 * len(cluster)))

    # SEVERAL ROWS, OR EVERY ROW THERE IS. `_COL_MIN_ROWS` exists to refuse a STRAY figure — a
    # footnote's number, a page folio — which is used by ONE row out of many. A note table two
    # rows deep is not a stray: 河钢股份 000709 note 6(2) prints its 账面余额 | 坏账准备 | 账面价值
    # grid over exactly two GRID rows (the item and its 合计), so all three clusters held two
    # members, all three were refused, the page had no columns, and the positional fallback read
    # the bad-debt provision as the PRIOR PERIOD and the net carrying amount as `col2`. That is how
    # `bs_ca__other_receivables_cp` came to publish 2,407,734,161.14 against a printed net of
    # 683,092,791.26 — a part summing "current" added the net, the gross and last year's gross.
    #
    # THE TABLE'S SIZE IS COUNTED IN ROWS THAT USE MORE THAN ONE COLUMN, so the page's own folio
    # ("131", one bare number on a line of its own) is not mistaken for a third row of the grid.
    #
    # RELAXED ONLY WHEN THE CLUSTERS AGREE WITH THE WIDEST ROW. N clusters against a widest row of
    # N figures is a grid and every column is accounted for; anything else means a cluster that no
    # row's geometry explains, so the bar stays where it was and the stray is refused with it. A
    # long table is untouched either way: its real columns already carry `_COL_MIN_ROWS` members
    # from the rows reporting a single period, which is the case this must not disturb.
    # NEVER BELOW TWO, so "a column is used by more than one row" holds absolutely. A SINGLE grid
    # row says nothing that its own printed order does not already say, and letting it define bands
    # is actively worse: `_bands_with_a_figure` then drops whichever of its cells is date-shaped —
    # a bare "1" is a day of the month — and the remaining cells collapse onto one label, so a
    # three-cell row arrives as two values. That is what
    # `test_a_three_column_note_matrix_is_not_flattened_into_detail_rows` measures.
    wide = [xs for xs in value_xs if len(xs) >= 2]
    need = _COL_MIN_ROWS
    if len(wide) > 1 and len(wide) < _COL_MIN_ROWS:
        candidate = [c for c in clusters if len(c) >= len(wide) and not is_note_column(c)]
        if len(candidate) == max(len(xs) for xs in wide):
            need = len(wide)
    # A PRINTED NIL IS A CELL OF ITS COLUMN. Madrigal's 10-K statement of comprehensive income
    # prints its 2024 column as "—" on every other-comprehensive-income row (there was none that
    # year), so only two rows put a FIGURE there — Net loss and Comprehensive loss — and the column
    # fell short of `_COL_MIN_ROWS`. Refused, it took both figures with it, and every 2023 figure on
    # the page was filed as 2024: Net loss read (288,284) | (373,630). A dash on a row that prints a
    # figure counts toward the column it stands in — support for a column of figures, never a
    # column of its own: a cluster with no figure in it is not here to be counted.
    def nil_support(cluster: list[tuple[float, str]]) -> int:
        if not nil_xs:
            return 0
        lo, hi = cluster[0][0] - _COL_TOL, cluster[-1][0] + _COL_TOL
        return sum(1 for x in nil_xs if lo <= x <= hi)

    kept = [c for c in clusters if len(c) + nil_support(c) >= need and not is_note_column(c)]
    if len(kept) < 2:
        return []                       # nothing to disambiguate; order is as good as position
    return [sorted(x for x, _ in c)[len(c) // 2] for c in kept]   # median resists one outlier


def _one_figure_per_row(clusters: list[list[tuple[float, str]]],
                        value_xs: list[list[tuple[float, str]]]) -> list[list[tuple[float, str]]]:
    """`clusters`, each split at its widest gap while rows print two figures in it.

    A COLUMN HOLDS ONE FIGURE PER ROW. Clusters are chained centre to centre within `_COL_TOL`, so
    two narrow columns set close together chain into one: Welltower's 2024 Schedule III prints
    "Accumulated Depreciation" and "Year Acquired" side by side, a right-aligned "554" centred at
    0.655 of the width and "2024" at 0.690, and the two became one column — every row's year of
    acquisition then shared a slot with its depreciation and was dropped as a duplicate. Split only
    where `_COL_MIN_ROWS` rows or more print two figures in the cluster, which one stray cannot
    cause, and at the widest gap, which is the gutter between the two columns.

    10-K ONLY (`_value_column_bands` asks it only there). Off a 10-K it counted a header's years
    ("2026 2025 2026") and a caption's date ("1 April 2025": "1", "2025") as a row's two figures:
    on Kaming's fixed-asset note it split the "Sub-total" and "Total" columns' cluster, the eight
    bands then fitted no printed header, and the note's 68 figures lost every column heading. It
    also kept figures the note pages of Asian Paints, HUL, JSW and Laurus had dropped as
    duplicates, and lost others — a change to those filings' notes to be measured on its own."""
    out: list[list[tuple[float, str]]] = []
    pending = list(clusters)
    while pending:
        cluster = pending.pop(0)
        if len(cluster) >= 2 * _COL_MIN_ROWS:
            lo, hi = cluster[0][0], cluster[-1][0]
            doubled = sum(1 for xs in value_xs
                          if sum(1 for x, _t in xs if lo <= x <= hi) >= 2)
            if doubled >= _COL_MIN_ROWS:
                gaps = [(cluster[i + 1][0] - cluster[i][0], i) for i in range(len(cluster) - 1)]
                _gap, at = max(gaps)
                pending[:0] = [cluster[:at + 1], cluster[at + 1:]]
                continue
        out.append(cluster)
    return out


def _column_index(x: float, bands: list[float]) -> int | None:
    """Which value column a figure sits in, or None when it is nowhere near one."""
    if not bands:
        return None
    idx = min(range(len(bands)), key=lambda i: abs(bands[i] - x))
    return idx if abs(bands[idx] - x) <= _COL_TOL * 2 else None


# A NOTE COLUMN'S HEADER GLUED TO THE HEADER BESIDE IT. Text extraction joins two cells into one
# word when the PDF sets no space between them: "2023Note", "Notes2024", "附注2024年", "项目附注".
# `_NOTE_HDR` is anchored and missed every one, so no note column was found on such a page.
_GLUED_NOTE_HDR = re.compile(
    r"^(?P<pre>(?:19|20)\d{2}(?:年度?)?|项目|項目)(?P<hdr>notes?|附註|附注)$"
    r"|^(?P<hdr2>notes?|附註|附注)(?P<post>(?:19|20)\d{2}.*|项目|項目)$", re.IGNORECASE)


def _glued_note_header_x(w: Word) -> float | None:
    """The x-centre of the 'Note'/'附注' PART of a word that glues it to a neighbouring header,
    placed by its share of the word's characters; None when the word is not such a header."""
    m = _GLUED_NOTE_HDR.match(w.text.strip())
    if m is None:
        return None
    text = w.text.strip()
    start, end = m.span("hdr") if m.group("hdr") else m.span("hdr2")
    width = w.bbox.x1 - w.bbox.x0
    return w.bbox.x0 + width * (start + end) / (2 * len(text))


def _detect_note_column(rows: list[list[Word]]) -> float | None:
    """The x-centre of the note-reference column, if the statement has one. Found from a
    'Notes'/'附註' column header that is BACKED by a vertical run of bare note numbers beneath
    it (≥2), so an inline 'Note 14' mention in prose isn't mistaken for a column. Returns None
    when there's no such column (then a per-row heuristic handles a leading note number).

    A HEADER GLUED TO ITS NEIGHBOUR ("2023Note", `_GLUED_NOTE_HDR`) is a candidate too, with one
    more condition, because the same glued word is printed for another reason: PetroChina sets a
    superscript "Note" — a footnote marker, "comparatives restated, see Note 42" — on the 2023
    heading of its IFRS statements, and it extracts as "2023Note" OVER THE 2023 FIGURES. A small
    comparative there ("43") is note-number shaped, and two of them would make the prior-year column
    a note column. So a glued header is believed only when what stands beneath it is a column OF
    NOTE NUMBERS: at least 80% of the rows with a figure within reach of it hold a note number there."""
    header_xs: list[tuple[float, bool]] = []
    for row in rows:
        for w in row:
            if _NOTE_HDR.match(w.text.strip()):
                header_xs.append(((w.bbox.x0 + w.bbox.x1) / 2, False))
            elif (gx := _glued_note_header_x(w)) is not None:
                header_xs.append((gx, True))
    best, best_n = None, 0
    for cx, glued in header_xs:
        n = 0
        amounts = 0         # rows with an AMOUNT within reach instead (a year heading is neither)
        for row in rows:
            near = [w for w in row if abs((w.bbox.x0 + w.bbox.x1) / 2 - cx) <= 0.03]
            if any(_is_note_number(w.text) for w in near):
                n += 1
            elif any(_is_money_like(w.text) and not _YEAR_ONLY.fullmatch(w.text.strip())
                     for w in near):
                amounts += 1
        if glued and n < 0.8 * (n + amounts):
            continue
        if n > best_n:
            best, best_n = cx, n
    return best if best_n >= 2 else None


# WHAT ELSE A NOTE COLUMN HOLDS, besides a bare "14" or "16(b)": a Schedule III face numbers its
# notes in sections and cites several at once. Laurus Labs 2025-26 prints "Other equity  11.6",
# "Summary of material accounting policies  2.2" and "Depreciation and amortisation expense
# 3,4 & 39A" in its Note column; none is note-number SHAPED, so each was read as a FIGURE — the
# model was sent {"current_col0": "34"}, {"current_col1": "11.6"}, a policies row carrying 2.2 that
# the mapper filed under other current liabilities, and a column legend "current_col1" for a
# column of note numbers. A sectioned note ("11.6") or a list of one- or two-digit notes ("3,4")
# is never a formatted amount in a column the header names Note, so it is read as the reference.
#
# ONLY INSIDE A DETECTED NOTE COLUMN (`_detect_note_column`): elsewhere a "2.2" is a figure.
_SECTIONED_NOTE_REF = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,2}[A-Za-z]?)[.,;]?$")
_NOTE_REF_LIST = re.compile(r"^(\d{1,2}[A-Za-z]{0,2})(?:,\s*\d{1,2}[A-Za-z]{0,2})+[.,;]?$")


def _note_column_ref(t: str) -> str | None:
    """The reference a token printed in the note column cites, or None when it is not one.

    A list ("3,4") cites its first note, as "14, 16(b)" read token by token always has."""
    s = t.strip()
    if (ref := _note_ref_value(s)) is not None:
        return ref
    m = _SECTIONED_NOTE_REF.match(s) or _NOTE_REF_LIST.match(s)
    return m.group(1) if m else None


def _resolve_note_column(note_ref: str | None, value_words: list[Word],
                         note_x: float | None, fmt=None) -> tuple[str | None, list[Word]]:
    """Separate the note-reference cell from the monetary values. When a note column was detected,
    a value token sitting in it (and shaped like a note number) is the reference. Otherwise, a
    leading bare 1–2 digit integer followed by a real amount is treated as the note ref — the
    common ``Revenue  6  45,230  40,110`` layout, where '6' is Note 6, not the current-year value.

    EVERY TOKEN IN THE NOTE COLUMN IS PART OF THE REFERENCE, not only the first. A row citing
    several notes prints them all there — Laurus Labs' standalone "3, 4 & 39A" — and once `_scan_row`
    had taken "3," as the note, this returned early and the "4" stayed a figure of the row
    ({"current_col0": "4"}). With a note column detected, a note-shaped token standing in it is
    removed from the figures whether or not a reference was already read; the first one read
    remains the row's reference."""
    if not value_words:
        return note_ref, value_words
    if note_x is not None:
        kept: list[Word] = []
        for vw in value_words:
            xc = (vw.bbox.x0 + vw.bbox.x1) / 2
            ref = _note_column_ref(vw.text) if abs(xc - note_x) <= 0.03 else None
            if ref is not None:
                note_ref = note_ref if note_ref is not None else ref
            else:
                kept.append(vw)
        return note_ref, kept
    if note_ref is not None:
        return note_ref, value_words
    if (len(value_words) >= 2 and _is_note_number(value_words[0].text)
            and not _no_note_column_on_a_10k(note_x)
            and any(_is_money_like(w.text, fmt) for w in value_words[1:])
            and not _small_figure_beside_its_comparative(value_words[0].text, value_words[1:], fmt)):
        return _note_ref_value(value_words[0].text), value_words[1:]
    return note_ref, value_words


def _no_note_column_on_a_10k(note_x: float | None) -> bool:
    """Whether a bare integer before an amount must be read as a figure, not a note reference.

    A 10-K STATEMENT CITES NO NOTES ON ITS ROWS. The note fallback reads a 1-2 digit integer
    before an amount as the row's note ("Revenue  6  45,230"), which is how an HKEX or Ind AS face
    with no detected note column still loses its references; a 10-K prints none, and its small
    figures read as notes and were deleted. BlackRock's 2025 cash flow prints three years with no
    note column — "Accounts payable and accrued liabilities  75  259  (26)" and "Other financing
    activities  (5)  (18)  26" — and both rows lost their 2025 figure to notes 75 and 5: operating
    cash flow summed to 3,927 against a printed 3,852, financing to -1,127 against -1,132. On a
    10-K only (`_US_10K_ROWS`), and only where no note column was found on the page."""
    return _US_10K_ROWS.get() and note_x is None


_MONTHS = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
           r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
# A CJK date, written without spaces: 二零二三年, 十二月三十一日, 二零二三年十二月三十一日.
_CJK_DATE = r"(?:[〇零一二三四五六七八九十]{1,4}[年月日])+"
# A single word that can belong to a date-column header phrase.
_DATEISH_WORD = re.compile(
    rf"^(?:{_MONTHS}|{_CJK_DATE}|{_MIXED_DATE}|\d{{1,4}}(?:st|nd|rd|th)?|"
    r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|(?:19|20)\d{2}[-/]\d{2}(?:\d{2})?|"    # "2025-26": a financial year
    r"as|at|year|years?|period|ended|ending|for|the|fy|q[1-4]|h[12]|,)$", re.IGNORECASE)
# A phrase only counts as a period header if it actually carries a year or month name. The CJK
# year belongs here too: without it the comparative columns of a Chinese filing carried no
# heading at all, so which of them was the current period fell back to position — and a filing
# printing the comparative first had every figure read a year out.
_DATE_PHRASE = re.compile(rf"(?:19|20)\d{{2}}|{_MONTHS}|[〇零一二三四五六七八九十]{{2,4}}年",
                          re.IGNORECASE)


# The Latin words a period heading opens with, and a bare year.
_PHRASE_START = re.compile(r"^(?:as|year|for)$", re.IGNORECASE)
_YEAR_ONLY = re.compile(r"(?:19|20)\d{2}")
# A word a date ends on — a year, "31.03.2026", a financial year "2025-26" — and a word one opens
# with: a month, a day, or a whole numeric date or year standing alone ("31.03.2026  31.03.2025",
# "2025-26  2024-25" on Asian Paints' faces).
_ENDS_A_DATE = re.compile(r"(?:19|20)\d{2}(?:[-/]\d{2,4})?$")
_DATE_OPENER = re.compile(rf"^(?:{_MONTHS}|\d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{2,4}}"
                          r"|(?:19|20)\d{2}(?:[-/]\d{2,4})?)$", re.IGNORECASE)


def _period_bands(rows: list[list[Word]], fmt=None) -> list[tuple[str, float]]:
    """Detect date-like column headers (e.g. '31 March 2025' / '2024' / 'FY2025') in the statement's
    header band and return each period phrase's (label, x-centre). Used to give value columns a real
    period-end DATE for display; empty when no dated header is found (native PDFs without a parsable
    header fall back to positional Current/Prior).

    Bounded by the same header region the basis captions are, because they are parts of one printed
    band: a tall bilingual header pushed the year captions past a fixed eight-row bound, and the
    periods then fell back to column position on the filings that most need the date read.
    """
    best: list[tuple[str, float]] = []
    region = _column_header_region(rows, fmt)
    best_at = -1
    for at, row in enumerate(region):
        phrases: list[list[Word]] = []
        run: list[Word] = []
        for w in row:
            # A token the PDF set with a space inside it ("ended 31") is date-ish when each of
            # its parts is: read whole it matched nothing and broke "Year ended 31 March" in two.
            dateish = all(_DATEISH_WORD.match(part.strip(" .,") or part)
                          for part in (w.text.split() or [w.text]))
            # A wide horizontal gap means a new column — flush the current phrase even between
            # two date-ish words (e.g. "…2025    31 March 2024" are two separate headers).
            gap = run and (w.bbox.x0 - run[-1].bbox.x1) > 0.05
            # …and so does a phrase's opening word once the run already holds a month or a year:
            # f1's faces set "As at 31 March 2025  As at 31 March 2024" closer than that gap, and
            # the two headings were read as one, given to both columns.
            if (dateish and run and _PHRASE_START.match(w.text.strip(" ."))
                    and any(_DATE_PHRASE.search(r.text) for r in run)):
                gap = True
            # …and so does a DATE'S OPENING WORD — a month or a day — straight after a year: a date
            # phrase ends on its year. Laurus Labs sets "March 31, 2026  March 31, 2025" 0.023 of
            # the page apart under "As at | As at", the two were read as one heading, and the title
            # line's date ("as at March 31, 2026") headed every column — current and prior alike.
            if (dateish and run and _ENDS_A_DATE.search(run[-1].text.strip(" .,"))
                    and _DATE_OPENER.match(w.text.strip(" .,"))):
                gap = True
            if dateish and not gap:
                run.append(w)
            else:
                if run:
                    phrases.append(run); run = []
                if dateish:
                    run.append(w)
        if run:
            phrases.append(run)
        bands: list[tuple[str, float]] = []
        for ph in phrases:
            text = " ".join(w.text for w in ph).strip(" ,.")
            if _DATE_PHRASE.search(text):         # keep only phrases with a real year/month
                xc = sum((w.bbox.x0 + w.bbox.x1) / 2 for w in ph) / len(ph)
                bands.append((text, xc))
        if len(bands) > len(best):
            best, best_at = bands, at
        if len(bands) >= 2:                        # a two-column header is a confident match
            break
    # A HEADING WRAPPED BEFORE ITS YEAR — "Year ended 31 March" over "2025 | 2024" (f1's profit and
    # loss and cash flow faces). The years are the next header line's, one under each heading.
    if (len(best) >= 2 and not any(_YEAR_ONLY.search(t) for t, _x in best)
            and 0 <= best_at < len(region) - 1):
        years = [w for w in region[best_at + 1] if _YEAR_ONLY.fullmatch(w.text.strip(" ."))]
        if len(years) == len(best):
            ordered = sorted(best, key=lambda b: b[1])
            ys = sorted(years, key=lambda w: w.bbox.x0)
            best = [(f"{t} {y.text.strip(' .')}", x) for (t, x), y in zip(ordered, ys)]
    return best


def _bands_from_a_sentence(rows: list[list[Word]], bands: list[tuple[str, float]],
                           figures_from: float) -> bool:
    """Whether a note's period bands were read off ONE RUN OF PROSE, set wholly left of its figures.

    A note section is everything from its heading down, so its header region holds the note's
    prose as well as the table's header — and the wrapped last line of a sentence naming two years
    is read as a two-column header and wins, being printed first. Alphabet's 2025 10-K, note 7:
    "The allowance for credit losses on accounts receivable was $879 million and $924 million as of
    December 31," / "2024 and 2025, respectively." stands above the property and equipment table
    headed "As of December 31," over "2024 | 2025". Both value columns took the nearer of the
    sentence's two years, "2025", so no heading told them apart, the order fell back to position,
    and the 2024 column — printed first — was read as the current year: accumulated depreciation
    published current -79,390 (2024's) and prior -98,485 (2025's).

    Two column headings stand apart, each over its own figures; a sentence's two years are joined
    by its words ("2024 and 2025"). The same test `_basis_bands` makes of "The Group and the
    Company…". Held to the shape measured: every band's phrase is a word of one tight run
    (`_x_runs`), the run carries a word that is no part of a date, and the whole row stands left of
    the figures (``figures_from``, the value area's left edge). No note of the five reference
    filings or the two Ind AS ones has its bands read this way.
    """
    for row in rows:
        ordered = sorted(row, key=lambda w: w.bbox.x0)
        runs = _x_runs(ordered, _CAPTION_GAP)
        hit_runs = set()
        for text, x in bands:
            parts = set(text.split())
            idx = [k for k, run in enumerate(runs) for w in run
                   if w.text.strip(" .,") in parts and abs(_xc(w) - x) <= 0.06]
            if not idx:
                break
            hit_runs.add(idx[0])
        else:
            if len(hit_runs) != 1:
                continue
            run = runs[hit_runs.pop()]
            if max(w.bbox.x1 for w in ordered) >= figures_from:
                continue
            return any(not _DATEISH_WORD.match(w.text.strip(" .,") or w.text) for w in run)
    return False


def _period_for(x: float, bands: list[tuple[str, float]]) -> str | None:
    """The detected period label whose column is nearest this value's x-centre, or None."""
    if not bands:
        return None
    return min(bands, key=lambda b: abs(b[1] - x))[0]


# ── THE TWO-LEVEL COLUMN GRID: a period band over a measure band ─────────────────────────────
#
# A PRC note's column header is TWO printed rows, not one, and both of them name something:
#
#     项目    |      本期发生额      |      上期发生额          ← the PERIOD band
#             |   收入   |   成本   |   收入   |   成本        ← the MEASURE band
#
# Everything above this point models exactly two axes — basis x period — and labels a period by
# POSITION unless every column carries a parseable DATE (`_DATE_PHRASE`, `_period_date`). Neither
# half of that header carries a date, so on the filing this was measured against (Sun Create
# Electronics, 11077098, 210pp, locale=zh) note 61 came out as four positional columns:
#
#     current = 1,589,859,743.31   ← 本期 收入, correct by luck
#     prior   = 1,389,417,976.40   ← 本期 成本. A COST PUBLISHED AS A REVENUE.
#     col2    = 1,920,773,532.54   ← 上期 收入, unreachable by anything reading "prior"
#     col3    = 1,590,200,224.12   ← 上期 成本
#
# `is_pl__sales_revenues` therefore served this year's COST as last year's revenue, and the same
# shape in the related-party note 6(1) (期末余额{账面余额|坏账准备} / 期初余额{...}) put a bad-debt
# PROVISION in the "prior" slot, so no service could compute gross-minus-provision for one period.
#
# THE MEASURE IS EXPRESSED AS A SUFFIX ON THE PERIOD LABEL, the way this file already spells a
# variant of a period ("current_restated", f"{base}_col{c}" below). `ValueKey` gains no dimension:
#
#   * the PRIMARY measure of a period keeps the BARE label — "current" / "prior". Primary is the
#     amount itself (收入, 账面余额, 金额, 期末余额), so `periods.split_current_prior` and every
#     consumer that reads "current"/"prior" receives the RIGHT column with no edit at all;
#   * every OTHER measure is addressable as "<period>:<slug>" — "current:cost",
#     "current:allowance", "current:ratio" — so a service that needs the second measure can now
#     ask for it by name.
#
# A cost can never again occupy a revenue slot: the two now have different keys.

# The standard DATELESS PRC period captions, and which slot each one is: 0 is the period being
# reported, 1 is the comparative. Slot comes from the CAPTION'S OWN SEMANTICS and never from
# x-position, for the same reason `_column_periods` prefers the heading date over position — a
# filing may print the comparative on the left, and then position files every figure a year out.
#
# Longest first, because the test is containment: 本期发生额 has to be decided before 本期, and
# 上年同期数 before 上年. Both scripts are listed rather than folded through `to_simplified`,
# which is a no-op when the opencc converter is not installed.
_PRC_PERIOD_CAPTIONS: tuple[tuple[str, int], ...] = (
    ("上年同期数", 1), ("上期发生额", 1), ("上期發生額", 1),
    ("本期发生额", 0), ("本期發生額", 0),
    ("期末余额", 0), ("期末餘額", 0), ("期初余额", 1), ("期初餘額", 1),
    ("上年同期", 1), ("本期数", 0), ("本年数", 0),
    ("本期", 0), ("上期", 1), ("本年", 0), ("上年", 1),
    ("期末", 0), ("期初", 1), ("年末", 0), ("年初", 1),
)

# The measure captions printed in the band UNDER a period caption, and the slug each one takes.
# An empty slug means PRIMARY — the amount itself, which keeps the bare period label.
_MEASURE_CAPTIONS: tuple[tuple[str, str], ...] = (
    ("账面余额", ""), ("賬面餘額", ""), ("帳面餘額", ""),
    ("坏账准备", "allowance"), ("壞賬準備", "allowance"), ("壞帳準備", "allowance"),
    # THE PROVISION AN INVENTORY OR ASSET TABLE PRINTS IN THE SAME PLACE: 存货跌价准备 (wrapped
    # "存货跌价准备 / 或合同履约成 / 本减值准备"), 在建工程's and 长期股权投资's 减值准备. Unread, a
    # 期末余额 | 期初余额 table over 账面余额 | 跌价准备 | 账面价值 kept its positional reading — this
    # year's provision in `prior` and last year's gross in `col3` — and a lone 期初余额 table (000709
    # 七、7, printed under （续）) published the opening gross as `current`.
    ("跌价准备", "impairment"), ("跌價準備", "impairment"),
    ("减值准备", "impairment"), ("減值準備", "impairment"),
    # THE NET CARRYING AMOUNT, and NOT the primary. 账面余额 keeps the bare period label even
    # when this column is printed beside it, because a part that reads the primary and deducts
    # 坏账准备 from it (`sub__rp_find_3`, `sub__cp_other_receivables_gross`) would otherwise
    # deduct the allowance from a figure that is already net of it. The net is addressable as
    # "<period>:net" instead, which is what an explicit-net part asks for by name.
    ("账面价值", "net"), ("賬面價值", "net"), ("帳面價值", "net"),
    ("期末余额", ""), ("期末餘額", ""),
    ("收入", ""), ("收益", ""), ("金额", ""), ("金額", ""),
    ("成本", "cost"),
    ("比例", "ratio"), ("占比", "ratio"), ("佔比", "ratio"),
    ("数量", "quantity"), ("數量", "quantity"),
)


def _caption_text(run: list[Word]) -> str:
    """One header phrase, folded for matching against the caption tables above."""
    return unicodedata.normalize("NFKC", "".join(w.text for w in run)).strip(" ,.:;（）()")


def _prc_period_slot(text: str) -> int | None:
    """Which period a dateless PRC caption names — 0 reported, 1 comparative — or None."""
    for caption, slot in _PRC_PERIOD_CAPTIONS:
        if caption in text:
            return slot
    return None


def _names_both_periods(row: list[Word]) -> bool:
    """Whether a header row captions the reported AND the comparative period in words — 期末余额 and
    期初余额, 本期发生额 and 上期发生额 — each as a phrase of its own."""
    slots = {_prc_period_slot(w.text) for w in row if _opens_with_period(w.text)}
    return {0, 1} <= slots


def _opens_with_period(text: str) -> bool:
    """Whether a header phrase IS a period caption — 期末余额, 本期发生额, 上年年末余额, 期末公允价值
    — rather than a longer heading that merely contains one, wrapped into a tight column
    ("应收账款期末余", "同资产期末余额")."""
    folded = unicodedata.normalize("NFKC", text).strip()
    return any(folded.startswith(caption) for caption, _slot in _PRC_PERIOD_CAPTIONS)


def _measure_slug(text: str) -> str | None:
    """The measure a caption names: "" for the primary amount, a slug otherwise, None for a
    caption that names no measure this reader knows."""
    for caption, slug in _MEASURE_CAPTIONS:
        if caption in text:
            return slug
    return None


@dataclass
class ColumnGrid:
    """A page's value columns read as PERIOD x MEASURE rather than period alone.

    ``slot_of`` is the period slot (0 reported, 1 comparative) and ``measure_of`` the measure slug
    ("" = primary) per value column; ``captions`` carries what was actually printed over each
    column, for the log line and for ``period_display``. ``columns`` is the column count the grid
    was read against, so a continuation page whose figures cluster into a different number of
    columns cannot inherit it (see ``build_line_items(column_grid=…)``).
    """
    columns: int
    slot_of: dict[int, int]
    measure_of: dict[int, str]
    captions: dict[int, tuple[str, str]]

    @property
    def two_level(self) -> bool:
        """Whether a MEASURE band was actually read. False for the plain dateless comparative
        (`本期发生额 | 上期发生额` over two columns), which gains a period ORDER from its captions
        and nothing else — there is no interpretation for a reviewer to be told about."""
        return any(self.measure_of.values())

    def describe(self) -> str:
        return ",".join(f"{self.captions[c][0]}/{self.captions[c][1] or 'primary'}"
                        for c in sorted(self.captions))


def _runs_of_columns(value_bands: list[float], centres: list[float]) -> dict[int, int]:
    """Which caption each value column belongs to, by the same rules as :func:`_basis_of_columns`.

    A band caption governs a CONTIGUOUS run of columns and may be anchored anywhere over it, so
    nearest-caption assignment breaks on the middle columns of a four-column page — which is
    exactly the shape a two-level PRC header has. Equal runs when the columns divide evenly by the
    number of captions (a period x measure grid prints the same measures under each period), and
    otherwise the nearest caption made monotonic so the runs stay contiguous.
    """
    n, k = len(value_bands), len(centres)
    if not n or not k:
        return {}
    if k == 1:
        return {i: 0 for i in range(n)}
    ordered = sorted(range(k), key=lambda j: centres[j])
    if n % k == 0:
        width = n // k
        return {i: ordered[min(i // width, k - 1)] for i in range(n)}
    out: dict[int, int] = {}
    seen = 0
    for i, x in enumerate(value_bands):
        j = min(range(k), key=lambda t: abs(centres[t] - x))
        seen = max(seen, min(ordered.index(j), k - 1))
        out[i] = ordered[seen]
    return out


def _prc_period_row(rows: list[list[Word]], value_bands: list[float],
                    area: tuple[float, float] | None, fmt=None
                    ) -> tuple[int, list[tuple[str, int, float]]] | None:
    """The header row that captions the value columns with dateless PRC period captions, as
    ``(index within the header region, [(caption, slot, x-centre), …])``.

    ACCEPTED ONLY AS A CLEAN PARTITION: either exactly the reported period and its comparative,
    one caption each, or a SINGLE caption banding the whole table. A movement schedule captions its
    columns 期初余额 | 本期增加 | 本期减少 | 期末余额 on ONE row — three of those contain 本期/期末
    and would land in slot 0 together — and there the printed order is the only thing that means
    anything, so it keeps the positional reading it has today rather than being forced into two
    periods it does not have. Four captions is neither one nor two, so that row is still refused.

    WHY ONE CAPTION COUNTS. A PRC note states the period ONCE and then divides its columns by
    measure, printing the comparative as a SEPARATE TABLE on the next page:

        期末余额                                    ← the whole table is the closing balance
        项目    | 账面余额  | 坏账准备  | 账面价值   ← and its columns are three measures

    Requiring two captions read that as three positional periods, so on 河钢股份 000709 note 6(2)
    the gross landed in `current`, the bad-debt provision in `prior` and the net in `col2`, and the
    next page's opening-balance table repeated the trick — which is how `bs_ca__other_receivables_cp`
    came to publish 2,407,734,161.14 for a printed net of 683,092,791.26: a part summing "current"
    added this year's net, this year's GROSS and last year's gross together.

    A lone caption over a lone column cannot be wrong in an interesting way, and a lone caption
    over several needs the measure band to say what they are — :func:`_period_measure_grid` vetoes
    the grid outright when it does not, so this only ever widens what can be READ, never what can
    be guessed.
    """
    region = _header_region(rows, fmt)
    # HALF A COLUMN'S WIDTH OF A COLUMN IS OVER IT. The area is measured between the columns'
    # figure CENTRES, and a two-column table's figures are right-aligned under captions set wider
    # than they are: 迈捷 300319's 应付项目 prints 期末账面余额 centred at 0.60 over figures centred
    # at 0.66, just past the area's pad, so only 期初账面余额 was read and the grid was refused.
    half_pitch = _pitch(sorted(value_bands)) / 2 if len(value_bands) >= 2 else 0.0
    for idx, row in enumerate(region):
        if _carries_amounts(row, fmt):
            continue
        hits: list[tuple[str, int, float]] = []
        for run in _x_runs(row, _CAPTION_GAP):
            xc = sum(_xc(w) for w in run) / len(run)
            if not (_over_value_columns(xc, area)
                    or (half_pitch and min(abs(b - xc) for b in value_bands) <= half_pitch)):
                continue
            text = _caption_text(run)
            slot = _prc_period_slot(text)
            if slot is not None:
                hits.append((text, slot, xc))
        if len(hits) == 2 and {s for _, s, _ in hits} == {0, 1}:
            return idx, hits
        if len(hits) == 1:
            return idx, hits
        continue
    return None


def _measure_band(region: list[list[Word]], after: int, value_bands: list[float],
                  area: tuple[float, float] | None, fmt=None) -> dict[int, tuple[str, str]] | None:
    """The measure caption per value column, read from the header row(s) BELOW the period band.

    Only the next two printed rows are considered: the measure band is the second line of one
    printed header block, and looking further down reaches the note's own first data row.
    """
    # THE BAND MAY WRAP OVER BOTH LINES: an inventory note prints 账面余额 | 存货跌价准备… | 账面价值
    # with the provision's caption a line ABOVE the other two ("项目 存货跌价准备 存货跌价准备" over
    # "账面余额 或合同履约成 账面价值 …"). A line that names only a PROVISION is therefore read
    # together with the next one; a line naming any other measure is the band, as it always was.
    # …AND A PROVISION NAMES ONLY A COLUMN NO OTHER MEASURE CLAIMS. A table whose 减值准备 column is
    # empty throughout has no figures under it, so its caption stands between the 账面余额 and
    # 账面价值 bands and must not take either (300257 七、22 在建工程情况).
    found: dict[int, tuple[str, str]] = {}
    for row in region[after + 1:after + 3]:
        if _carries_amounts(row, fmt):
            continue
        # MEASURED AGAINST THE COLUMN PITCH, not a fixed fraction of the page. A band is a median
        # x-CENTRE of right-aligned figures while a caption is set over the column's own width, so
        # the offset between the two scales with how wide the columns are. On 000709 note 6(2) the
        # three columns are ~0.21 apart and 账面余额 sits 0.0603 left of its figures' centre while
        # 账面价值 sits 0.0624 left of its own — both a whisker past a flat 0.06, so the band read
        # one measure of three, the grid was vetoed for an unnamed column, and the page kept its
        # positional reading. Two fifths of the pitch keeps the reason the bound exists: a caption
        # HALFWAY to the next column still names neither. Never tighter than the 0.06 it replaces.
        tol = max(0.06, 0.4 * _pitch(sorted(value_bands)))
        named: list[tuple[int, str, str]] = []
        for run in _x_runs(row, _CAPTION_GAP):
            xc = sum(_xc(w) for w in run) / len(run)
            if not _over_value_columns(xc, area):
                continue
            text = _caption_text(run)
            slug = _measure_slug(text)
            if slug is None:
                continue
            col = _nearest_col(xc, value_bands)
            if col is not None and abs(value_bands[col] - xc) <= tol:
                named.append((col, text, slug))
        for provision in (False, True):
            for col, text, slug in named:
                if (slug == "impairment") == provision and col not in found:
                    found[col] = (text, slug)
        if any(slug != "impairment" for _t, slug in found.values()):
            return found
    return found or None


def _period_measure_grid(rows: list[list[Word]], value_bands: list[float],
                         area: tuple[float, float] | None, fmt=None) -> ColumnGrid | None:
    """Read the page's value columns as PERIOD x MEASURE, or None to keep today's behaviour.

    Every condition below is a veto, because the failure direction matters: a missed grid leaves
    the positional reading that is already there, while a false grid would relabel a column that
    is genuinely a period as a measure of another one — and then two periods' figures share a key.

    A PERIOD SPAN WITH ONE COLUMN KEEPS TODAY'S BEHAVIOUR EXACTLY, save for one thing it can only
    gain: `项目 | 本期发生额 | 上期发生额` over two columns is an ordinary comparative, and the
    grid then carries the period ORDER its captions state and no measure at all. That is the half
    of `period_selection` a dateless filing had no way to express — a note printing the
    comparative first read every figure a year out, and nothing downstream could see it.
    """
    if not value_bands:
        return None
    found = _prc_period_row(rows, value_bands, area, fmt)
    if found is None:
        return None
    idx, hits = found
    region = _header_region(rows, fmt)
    slot_by_caption = _runs_of_columns(value_bands, [x for _, _, x in hits])
    if not slot_by_caption:
        return None
    spans: dict[int, list[int]] = {}
    for col, which in slot_by_caption.items():
        spans.setdefault(which, []).append(col)
    if not any(len(cols) > 1 for cols in spans.values()):
        # One column per period caption: a plain comparative. Order from the captions, no measures.
        return ColumnGrid(
            columns=len(value_bands),
            slot_of={c: hits[which][1] for c, which in slot_by_caption.items()},
            measure_of={c: "" for c in slot_by_caption},
            captions={c: (hits[which][0], "") for c, which in slot_by_caption.items()},
        )
    measures = _measure_band(region, idx, value_bands, area, fmt)
    if measures is None:
        return None
    for which, cols in spans.items():
        if len(cols) == 1:
            continue
        # EVERY column of a multi-column span must be captioned, and exactly one of them must be
        # the primary amount. A span with two primaries has nothing to give the bare period label
        # to, and a span with an unread column would silently keep a positional label beside two
        # suffixed ones — a worse mixture than the positional reading it replaced.
        if any(c not in measures for c in cols):
            return None
        if sum(1 for c in cols if measures[c][1] == "") != 1:
            return None
    return ColumnGrid(
        columns=len(value_bands),
        slot_of={c: hits[which][1] for c, which in slot_by_caption.items()},
        measure_of={c: (measures[c][1] if c in measures else "")
                    for c in slot_by_caption},
        captions={c: (hits[which][0], measures[c][0] if c in measures else "")
                  for c, which in slot_by_caption.items()},
    )


# ── WHAT EACH VALUE COLUMN IS CALLED, as printed ──────────────────────────────────────────────
#
# A table's figures are keyed by POSITION — current, prior, col2, col3 … — which is what every
# deterministic reader keys on and must keep keying on. What position cannot say is what a column
# IS once a table is wider than a comparative: China SCE 1966's property note prints nine columns
# (land and buildings, leasehold improvements, furniture, transport, subtotal, leasehold land,
# buildings, subtotal, total), and the model was shown "current", "prior", "col2" … "col8" — the
# first two named as two YEARS. The printed headings reached it only as the note's prose, with the
# English and Chinese lines of nine headings run together.
#
# READ, NOT INFERRED. The header band is the lines between the table's title and its first row of
# figures; each word is given to the value column it stands over, so a heading stacked over three
# English lines and two Chinese ones comes back as one heading per column with each language kept
# together. A phrase standing over words of TWO OR MORE columns below it is a heading OVER columns
# ("Property and equipment | Right-of-use assets"): it is returned as a column group, in printed
# order, and never attached to one column it does not name. Units ("RMB'000", "人民幣千元") are not
# a heading. Display only: nothing keys on it.
_HEADING_UNIT = re.compile(
    # A BARE "$’000" IS A UNIT TOO: 佳明 kaming prints its fair-value hierarchy in "$’000 千元",
    # and without the bare dollar the units line was read as a heading over every column.
    r"^(?:(?:RMB|HK\$|US\$|USD|HKD|EUR|S\$|NT\$|MOP|\$)?\s*[’'‘]?000|'000|"
    r"千份|千股|"
    r"人民[幣币](?:千|百萬|百万|万|萬)?元|港[幣币](?:千|百萬|百万)?元|(?:千|万|萬|百萬|百万)?元|%|"
    r"\(?(?:RMB|HK\$|US\$)?\s*(?:million|thousand)s?\)?|"
    r"(?:单位|單位|币种|幣種)[:：]\S*)$", re.IGNORECASE)
# What a caption column may hold on a header line without ending the header: the column's own name.
_HEADING_LABEL_WORD = re.compile(r"^(?:项目|項目|附注|附註|注释|註釋|notes?|items?)$", re.IGNORECASE)
_HEADING_PHRASE_GAP = 0.012
_HEADING_MAX_LINES = 12


def column_headings(rows: list[list[Word]], value_bands: list[float], fmt=None,
                    page_chrome: frozenset[str] = frozenset(),
                    spans_out: dict[int, tuple[float, float]] | None = None,
                    ) -> tuple[dict[int, str], list[str]]:
    """``({column: printed heading}, [column groups])`` for one table, or ``({}, [])``.

    ``rows`` are the table's UNMERGED printed lines, top to bottom; ``value_bands`` its value
    columns' x-centres, left to right — the same bands the figures are placed by, so heading ``i``
    is the heading of the figures filed under column ``i``.

    ``spans_out``, when given, receives the printed x-extent of each heading's own words, so a
    caller can test that a heading actually stands OVER the figures it was given to — see
    :func:`_headings_over_their_figures`.
    """
    if len(value_bands) < 2:
        return {}, []
    first = next((i for i, row in enumerate(rows) if _carries_amounts(row, fmt)), None)
    if not first:
        return {}, []
    pitch = _pitch(value_bands)
    label_edge = value_bands[0] - 0.6 * pitch
    lines: list[list[Word]] = []
    for row in reversed(rows[max(0, first - _HEADING_MAX_LINES):first]):
        words = [w for w in row if w.text.strip() and not _HEADING_UNIT.match(w.text.strip())]
        if not words:
            continue                                    # a units line, or nothing at all
        text = _join_words(words)
        # THE PAGE'S OWN FURNITURE is never a heading: the running header ("河钢股份有限公司2024
        # 年年度报告全文") stands over the value columns on every page of a statement.
        if _RUNNING_HDR.search(text) or (page_chrome and _chrome_key(text) in page_chrome):
            break
        caption_side = [w for w in words if _xc(w) < label_edge]
        over_columns = [w for w in words if _xc(w) >= label_edge]
        if any(not _HEADING_LABEL_WORD.match(w.text.strip()) for w in caption_side):
            # A SUB-HEADING under the band ("At 1 January 2023:") is skipped; any other caption
            # with no figures is a ROW of the table — a statement prints its blank lines — so the
            # band is above it, and on a continuation page there is none.
            if not over_columns and not lines and (
                    text.rstrip().endswith((":", "：")) or _looks_like_header(words, ())
                    or _any_banner_line(words, ())):
                continue
            break               # the table's title, or its body: the band ends here
        if over_columns:
            lines.append(over_columns)
    lines.reverse()
    if not lines:
        return {}, []

    # ONE PHRASE = WORDS AT ORDINARY SPACING. Scaled to the header's own type: a word space is about
    # a third of the letter height, and two headings set side by side in tight columns stand barely
    # wider apart than that (1966 prints "building" and "improvements", of two columns, 0.011 apart).
    heights = sorted(w.bbox.y1 - w.bbox.y0 for line in lines for w in line)
    gap = min(_HEADING_PHRASE_GAP, 0.6 * heights[len(heights) // 2]) if heights else _HEADING_PHRASE_GAP

    def phrases(line: list[Word]) -> list[list[Word]]:
        out: list[list[Word]] = []
        for w in sorted(line, key=lambda w: w.bbox.x0):
            if out and w.bbox.x0 - out[-1][-1].bbox.x1 <= gap:
                out[-1].append(w)
            else:
                out.append([w])
        return out

    reach = 0.25 * pitch
    by_column: dict[int, list[Word]] = {}
    # (line, phrase) pairs each column took — two separate phrases from ONE printed line in one
    # column means two headings were read into it (narrow CJK headings wrapping inside tight
    # columns), and that column's heading cannot be trusted.
    sources: dict[int, set[tuple[int, int]]] = {}
    groups: list[str] = []
    period_groups: list[tuple[float, str]] = []           # (centre, caption) of 期末余额-style groups
    period_spans: list[tuple[float, float]] = []          # …and each one's printed extent
    group_centres: dict[int, list[tuple[float, bool]]] = {}

    def centre_of(phrase: list[Word]) -> float:
        return sum(_xc(w) for w in phrase) / len(phrase)

    for i, line in enumerate(lines):
        below = [w for later in lines[i + 1:] for w in later]
        for p_idx, phrase in enumerate(phrases(line)):
            text = _join_words(_regroup_scripts(phrase))
            x0 = min(w.bbox.x0 for w in phrase) - reach
            x1 = max(w.bbox.x1 for w in phrase) + reach
            # OVER COLUMNS when the words standing under it belong to two or more of them — read
            # off their centres, because tightly set columns print one heading's words almost
            # touching the next one's.
            under = {_nearest_col(_xc(w), value_bands) for w in below if x0 <= _xc(w) <= x1}
            # …and a mainland PERIOD caption (期末余额, 期初余额, 本期发生额 …) with headings under
            # it is a group over the measures below, however narrowly it is printed.
            period = below and _prc_period_slot(_caption_text(phrase)) is not None
            # …and a line set directly under such a heading, aligned with it and in the OTHER script,
            # is its translation ("Property and equipment" / "物業及設備"), whose narrower extent may
            # cover only one column. A translation does not itself open a heading over columns.
            han = bool(_HAN.search(text))
            above = group_centres.get(i - 1, ())
            if len(under) >= 2 or period:
                groups.append(text)
                group_centres.setdefault(i, []).append((centre_of(phrase), han))
                if period:
                    period_groups.append((centre_of(phrase), text))
                    period_spans.append((min(w.bbox.x0 for w in phrase),
                                         max(w.bbox.x1 for w in phrase)))
                continue
            if any(abs(c - centre_of(phrase)) <= 0.5 * pitch and h != han for c, h in above):
                groups.append(text)
                continue
            cols = {_nearest_col(_xc(w), value_bands) for w in phrase}
            pieces = [[w] for w in phrase] if len(cols) > 1 else [phrase]
            for piece in pieces:
                centre = centre_of(piece)
                col = _nearest_col(centre, value_bands)
                if col is not None and abs(value_bands[col] - centre) <= 0.5 * pitch:
                    by_column.setdefault(col, []).extend(piece)
                    sources.setdefault(col, set()).add((i, p_idx))
    headings = {}
    for col, words in by_column.items():
        if len({line for line, _p in sources.get(col, ())}) < len(sources.get(col, ())):
            continue                                    # two phrases of one line: not one heading
        ordered = sorted(words, key=lambda w: (round(w.bbox.y0, 3), w.bbox.x0))
        text = _join_words(_regroup_scripts(ordered)).strip()
        if len(text) >= 2:                              # a lone character is a fragment, not a name
            headings[col] = text
            if spans_out is not None:
                spans_out[col] = (min(w.bbox.x0 for w in words), max(w.bbox.x1 for w in words))
    # THE PERIOD OVER ITS MEASURES. A mainland two-level header prints 期末余额 | 期初余额 over the
    # same measures under each (账面余额 | 跌价准备 | 账面价值), so where the columns divide evenly
    # between the period captions each column is named with its period first.
    if period_groups and len(value_bands) % len(period_groups) == 0:
        run = len(value_bands) // len(period_groups)
        ordered = [t for _c, t in sorted(period_groups)]
        for col in list(headings):
            headings[col] = f"{ordered[col // run]} · {headings[col]}"
        spans = [x for _c, x in sorted(zip([c for c, _t in period_groups], period_spans))]
        for col in range(len(value_bands)):
            if run == 1 and col not in headings:
                headings[col] = ordered[col]
                if spans_out is not None:
                    spans_out[col] = spans[col]
    return headings, groups


def _declared_value_columns(rows: list[list[Word]], fmt=None) -> list[float]:
    """The x-centres of the value columns a table's OWN HEADER declares, left to right, or [].

    The leaf level of a dateless PRC header: the measure band when one is printed under the period
    band (期末余额 over 账面余额 | 坏账准备), the period captions themselves when it is not
    (期末账面余额 | 期初账面余额). Held to the same clean partition as :func:`_prc_period_row` —
    the reported period and its comparative, or a single period caption — so a movement schedule's
    期初余额 | 本期增加 | 本期减少 | 期末余额 declares nothing and keeps its printed order.
    """
    region = _column_header_region(rows, fmt)
    for idx, row in enumerate(region):
        if _carries_amounts(row, fmt):
            continue
        periods: list[tuple[float, int]] = []
        for run in _x_runs(row, _CAPTION_GAP):
            slot = _prc_period_slot(_caption_text(run))
            if slot is not None:
                periods.append((sum(_xc(w) for w in run) / len(run), slot))
        if not periods:
            continue
        if not (len(periods) == 1 or (len(periods) == 2 and {s for _, s in periods} == {0, 1})):
            return []
        for below in region[idx + 1:idx + 3]:
            if _carries_amounts(below, fmt):
                break
            # A PROVISION'S CAPTION DECLARES NO COLUMN OF ITS OWN: printed over a column that is
            # empty throughout (300257 七、22's 减值准备), it would make the page six columns wide
            # where its figures and the next page's show four, and the continuation page could not
            # take the grid. Where the provision has figures, the figures show its column.
            measures = sorted(sum(_xc(w) for w in run) / len(run)
                              for run in _x_runs(below, _CAPTION_GAP)
                              if _measure_slug(_caption_text(run)) not in (None, "impairment"))
            if measures:
                return measures if len(measures) >= 2 else []
        return sorted(x for x, _ in periods) if len(periods) == 2 else []
    return []


def _printed_header_bands(printed, figure_rows: list[list[Word]], fmt=None) -> list[float]:
    """Value columns placed by the PRINTED header's own column extents, or [] when the figures do
    not fit them.

    The same contract as `_header_declared_bands`, read from `read_printed_columns` instead — the
    reader that splits an ageing header into its buckets. Every money figure must stand under
    exactly one heading's extent (with a quarter of the narrowest pitch of slack), no two of a
    row's figures under the same one, and each heading must hold at least one figure; a column is
    placed at its figures' median centre.
    """
    cols = list(getattr(printed, "columns", None) or ())
    if len(cols) < 2:
        return []
    centres = [(c.x0 + c.x1) / 2 for c in cols]
    slack = 0.25 * min(b - a for a, b in zip(centres, centres[1:])) if len(cols) > 1 else 0.0
    members: list[list[float]] = [[] for _ in cols]
    for figures in figure_rows:
        taken: set[int] = set()
        for w in figures:
            text = w.text.strip()
            value = _num(text, fmt)
            if (value is None or not _is_money_like(text, fmt)
                    or (_is_date_ish(value) and not _AMOUNT_SHAPED.match(text))):
                continue
            hits = [k for k, c in enumerate(cols) if c.x0 - slack <= _xc(w) <= c.x1 + slack]
            if len(hits) != 1 or hits[0] in taken:
                return []
            taken.add(hits[0])
            members[hits[0]].append(_xc(w))
    if any(not m for m in members):
        return []
    return [sorted(m)[len(m) // 2] for m in members]


def _header_declared_bands(rows: list[list[Word]], figure_rows: list[list[Word]],
                           fmt=None) -> list[float]:
    """The value columns of a table TOO SHORT TO SHOW THEM, as its own header declares them.

    :func:`_value_column_bands` establishes columns from the figures alone, and it refuses to on a
    table with fewer than two rows that use more than one column — rightly, because one row of
    figures says nothing its printed order does not. A PRC related-party note is exactly that
    table: 澜起科技 688008 prints 应收项目, 应付项目 and 其他项目 as three tables ONE ROW deep, and
    迈捷 300319 its 应收项目 the same. With no columns there is no grid, so the four figures under
    期末余额{账面余额 | 坏账准备} 期初余额{账面余额 | 坏账准备} went out as current, prior, col2,
    col3 — the model was shown this year's 坏账准备 of 431.30 as LAST YEAR'S balance with 英特尔公司,
    and 1,914,028.85, the real opening balance, under a label nothing reads. And 应付账款 英特尔公司,
    which prints a nil current balance and 1,403,741.56 at the opening date, published the opening
    figure as the CURRENT one, because a lone figure is the first figure.

    The header states where the columns are, so the header is read — and held to the figures
    (``figure_rows``, each row's value words), under three vetoes. Every figure must sit under
    exactly one declared caption, with no two of a row's figures under the same one. The figures
    under one caption must line up as a printed column does, on their right edges or on their
    centres, so a footnote's figure standing between two columns does not join either. And the
    columns must stay in their printed order once placed. Anything else returns [] and the table
    keeps the reading it has today. Each column is placed at its own figures' median centre (the
    grid's measure tolerance is measured from there, as it is for every other table), or at its
    caption when it prints no figure.

    A bare year or day-of-month is not a figure here, as it is not in `_bands_with_a_figure`; a
    token printed with a separator or a decimal point is one, whatever its value — "12.00" is an
    amount, not the twelfth.
    """
    declared = _declared_value_columns(rows, fmt)
    if len(declared) < 2:
        return []
    tol = max(0.06, 0.4 * _pitch(declared))
    members: list[list[Word]] = [[] for _ in declared]
    for figures in figure_rows:
        taken: set[int] = set()
        for w in figures:
            text = w.text.strip()
            value = _num(text, fmt)
            if (value is None or not _is_money_like(text, fmt)
                    or (_is_date_ish(value) and not _AMOUNT_SHAPED.match(text))):
                continue
            col = min(range(len(declared)), key=lambda i: abs(declared[i] - _xc(w)))
            if abs(declared[col] - _xc(w)) > tol or col in taken:
                return []
            taken.add(col)
            members[col].append(w)
    if not any(members):
        return []
    for column in members:
        if len(column) > 1 and not (
                max(w.bbox.x1 for w in column) - min(w.bbox.x1 for w in column) <= _COL_TOL
                or max(map(_xc, column)) - min(map(_xc, column)) <= _COL_TOL):
            return []
    bands = [_median([_xc(w) for w in m]) if m else declared[i] for i, m in enumerate(members)]
    if any(b >= nxt for b, nxt in zip(bands, bands[1:])):
        return []
    if any(_nearest_col(_xc(w), bands) != i for i, m in enumerate(members) for w in m):
        return []
    return bands


# ── EVERY COLUMN A TABLE PRINTS, read header-first ────────────────────────────────────────────
#
# `column_headings` names the figure BANDS: it starts from the columns the figures make and looks
# up for the words over each. A column that prints no figure therefore has no heading, and the
# heading of such a column was either attached to the nearest figure band or ended the climb
# altogether. Measured on the five reference filings, every fair-value hierarchy table reached the
# model with NO headings at all:
#
#   * 河钢股份 000709 note 十三、1 prints 期末公允价值 over 第一层次 | 第二层次 | 第三层次 | 合计 and
#     its figures under the last two only. The row banner 一、持续的公允价值计量 between the header
#     and the figures ended the climb, and the two blank columns' headings stood left of the label
#     edge the figure bands imply, which ended it again.
#   * 迈捷 300319 note 十二、1 prints the same header with its figures under 第二层次 — and the
#     heading 第三层次 is within half a pitch of that band, so nearest-band assignment, had its
#     two-phrase veto not fired, would have named a Level 2 figure Level 3.
#
# So the header is read FIRST, as printed, and the figures are then placed into it:
#
#   1. CLIMB from the first figure row, skipping the rows of the table's BODY that stand between it
#      and the header — wrapped captions, banners, enumerated and colon sub-headings and block
#      anchors at the caption margin, nil-only rows, units lines — until a header line is found;
#      then collect header lines until the running header, the table's title, prose, or another
#      row at the caption margin.
#   2. STACK the header's phrases bottom-up into LEAF columns by x-overlap. A phrase over two or
#      more stacks is a GROUP heading, as is a mainland period caption centred over two or more
#      measures, a phrase on the same printed line as a group, and a group's other-script
#      translation set directly beneath it.
#   3. NAME each leaf with its words in printed order and each script kept together, the period
#      caption first where a line of period captions divides the leaves between them — the naming
#      `column_headings` has always used.
#   4. PLACE each figure band in the leaf CELL its figures stand in — bounds at the midpoints
#      between neighbouring leaves, the outer cells half a pitch wide — and refuse the whole
#      reading unless the placement is one-to-one, in printed order, with every figure of a band in
#      one cell (`_place_bands`). A false header is worse than none: it renames a figure.
#
# ANNOTATION ONLY. The figure bands, and therefore every positional key — current, prior, col2 … —
# are untouched: the model names the columns the figures are already in, lists the ones they are
# not in, and says which period the header states over each.

_NIL_MARK = re.compile(r"^[-–—−]{1,2}$")
# A currency printed on a units line of its own ("‘000 | HK$", "港元"). Not a unit by itself — a
# currency breakdown heads its columns RMB | HK$ | 美元 — so a line is skipped as units only when
# every word on it is one.
_CURRENCY_TOKEN = re.compile(r"^(?:RMB|HK\$|US\$|USD|HKD|S\$|NT\$|\$|人民[幣币]|港[幣币]|港元|美元)$",
                             re.IGNORECASE)
# What a heading line never is. A Han sentence carries its own punctuation; an English one is told
# by its function words, three of which no column heading measured on the corpus contains.
_HEADER_HAN_SENTENCE = re.compile(r"[，。；！？]")
_HEADER_FUNCTION_WORD = re.compile(
    r"\b(?:the|and|of|which|are|is|was|were|to|for|by|with|that|this|has|have|been)\b",
    re.IGNORECASE)
# …and a line ending a sentence ("…of the financial asset.") is the last line of a paragraph.
_HEADER_SENTENCE_END = re.compile(r"\b[a-z]{4,}\.\s*$")
# A heading names something: a word, a Han character, or a year. ".00" or "(1)" is not one.
_HEADER_NAMES_SOMETHING = re.compile(r"[A-Za-z]|(?:19|20)\d{2}|[㐀-䶿一-鿿豈-﫿]")
_HEADER_LATIN_MAX = 40        # characters of one Latin heading phrase on one printed line
_HEADER_HAN_MAX = 16          # Han characters of one heading phrase on one printed line
_HEADER_MAX_LINES = 16
# Header lines are set solid; this many line-heights of clear air between two lines ends the header.
_HEADER_LINE_GAP = 2.5
_CAPTION_MARGIN_SLACK = 0.02
# A caption-column heading printed on a header line beside the value columns' headings: 账龄,
# 单位名称, "Name". Short, no digits, not an enumerated or colon sub-heading, not a date anchor.
_CAPTION_HEADING_HAN_MAX = 8
_CAPTION_HEADING_WORDS_MAX = 3
# What a MEASURE column under a mainland period caption is called: the amount, its allowance, its
# carrying value, its share, its movement. Wider than `_MEASURE_CAPTIONS`, whose slugs key figures;
# this only says a column is a measure a period caption may head.
_MEASURE_LIKE = re.compile(
    r"余额|餘額|金额|金額|准备|準備|价值|價值|比例|占比|佔比|收入|成本|数量|數量|增加|减少|減少|"
    r"转回|轉回|转销|轉銷|计提|計提|变动|變動|发生额|發生額|追加|处置|處置|转入|轉入|转出|轉出|"
    r"计入|計入|确认|確認")
_ENUMERATED_CAPTION = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十\d]{1,3}[）)]|\d{1,2}[.．、)）]|"
    r"[①-⑳]|\(?[a-z]{1,3}\))", re.IGNORECASE)


@dataclass
class PrintedColumn:
    """One column a table's header PRINTS, whether or not a figure stands in it."""
    heading: str
    x0: float
    x1: float
    #: The group headings printed over this column, outermost first.
    groups: tuple[str, ...] = ()
    #: The period the header STATES over this column — "current" / "prior" — read from its own
    #: heading or from a group over it; None when the header states none (a fair-value level, an
    #: asset class), which is not the same as "current".
    period: str | None = None

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class HeaderModel:
    """A table's printed columns, left to right, read from its header alone."""
    columns: list[PrintedColumn]
    groups: list[str]
    #: Where the figures of each printed column were printed — the median RIGHT edge of the
    #: figures named into it, by column index — on the table the header was validated against. A
    #: header carried to a section that prints none of its own is held to these: the continuation
    #: of a table prints its figures where the table did.
    anchors: dict[int, float] = field(default_factory=dict)

    @property
    def headings(self) -> list[str]:
        return [c.heading for c in self.columns]

    def cells(self) -> list[tuple[float, float]]:
        """Each column's CELL: bounded at the midpoints between neighbouring columns' centres, the
        outer two half a pitch beyond their centres. Never wider, because an unbounded outer cell
        is how a header's last heading would reach figures printed beyond it."""
        cs = [c.xc for c in self.columns]
        if len(cs) == 1:
            only = self.columns[0]
            half = max(0.06, (only.x1 - only.x0) / 2 + 0.01)
            return [(cs[0] - half, cs[0] + half)]
        half = _pitch(cs) / 2
        return [((cs[k - 1] + c) / 2 if k else c - half,
                 (c + cs[k + 1]) / 2 if k + 1 < len(cs) else c + half)
                for k, c in enumerate(cs)]

    def cell_of(self, x: float) -> int | None:
        for k, (lo, hi) in enumerate(self.cells()):
            if lo <= x < hi:
                return k
        return None


def _header_phrase_gap(lines: list[list[Word]]) -> float:
    """ONE PHRASE = WORDS AT ORDINARY SPACING, scaled to the header's own type — the rule
    `column_headings` uses."""
    heights = sorted(w.bbox.y1 - w.bbox.y0 for line in lines for w in line)
    return (min(_HEADING_PHRASE_GAP, 0.6 * heights[len(heights) // 2]) if heights
            else _HEADING_PHRASE_GAP)


def _header_phrases(line: list[Word], gap: float) -> list[list[Word]]:
    out: list[list[Word]] = []
    for w in sorted(line, key=lambda w: w.bbox.x0):
        if out and w.bbox.x0 - out[-1][-1].bbox.x1 <= gap:
            out[-1].append(w)
        else:
            out.append([w])
    return out


def _header_reads_as_prose(words: list[Word]) -> bool:
    """Whether a printed line is a sentence rather than column headings."""
    if not words:
        return False
    ordered = sorted(words, key=lambda w: w.bbox.x0)
    text = _join_words(ordered)
    if (_HEADER_HAN_SENTENCE.search(text) or len(_HEADER_FUNCTION_WORD.findall(text)) >= 3
            or _HEADER_SENTENCE_END.search(text)):
        return True
    # A Han sentence is extracted as ONE long word; two table cells set close together are two
    # words that only join into one phrase ("唐山钢铁集团有限责 | 宣化钢铁集团有限责"), so Han length is
    # judged per word and Latin length per phrase.
    if any(len(_HAN.findall(w.text)) > _HEADER_HAN_MAX for w in ordered):
        return True
    for phrase in _header_phrases(ordered, _HEADING_PHRASE_GAP):
        t = _join_words(phrase)
        if len(t) - len(_HAN.findall(t)) > _HEADER_LATIN_MAX:
            return True
    return False


def _names_the_caption_column(words: list[Word]) -> bool:
    """Whether the caption-side words of a header line are the caption column's own heading
    (账龄, 单位名称, "Name") rather than a row of the table's body."""
    text = _join_words(sorted(words, key=lambda w: w.bbox.x0)).strip()
    if not text or re.search(r"\d", text) or text.endswith((":", "：")):
        return False
    if _ENUMERATED_CAPTION.match(text) or _PERIOD_PREPOSITION.match(text):
        return False
    han = len(_HAN.findall(text))
    if han:
        return han <= _CAPTION_HEADING_HAN_MAX and len(text) - han <= 4
    return len(text.split()) <= _CAPTION_HEADING_WORDS_MAX


def _names_caption_columns(words: list[Word]) -> bool:
    """Whether every phrase of a line's caption-side words is a column's own heading — the caption
    column's, or the text columns' beside it ("委托方名称 | 受托/承包资产类型 | 受托起始日")."""
    runs = _header_phrases(words, _header_phrase_gap([words]))
    return bool(runs) and all(_names_the_caption_column(run) for run in runs)


def _first_figure_row(rows: list[list[Word]], fmt=None) -> int | None:
    return next((i for i, row in enumerate(rows)
                 if _carries_amounts(row, fmt) and not _is_folio_row(row, fmt)), None)


def _caption_geometry(body: list[list[Word]], fmt=None) -> tuple[float | None, float | None]:
    """``(caption margin, caption column's right edge)`` of a table's body.

    The MARGIN is the left edge the body's captions are set from; the RIGHT EDGE how far the
    caption column of a figure row reaches. Both are read from the rows nearest the header, before
    any prose below the table can widen them, and a nil cell set before a row's first figure
    ("– – 344,135") is not caption.

    A LINE WITH NO FIGURE counts towards the margin only when it stands wholly left of every
    figure: 迈捷 300319 wraps its captions over the line its figures are printed on, so that is
    where its margin is, while 1966's share-option table prints no caption column at all and its
    repeated header ("Number of options", "二零二二年") is not one.
    """
    figure_rows: list[tuple[list[Word], list[Word]]] = []
    plain: list[list[Word]] = []
    for row in body:
        if len(figure_rows) >= 12:
            break
        labels, _nr, values = _scan_row(row, fmt, extract_note_refs=False)
        labels = [w for w in labels if not _NIL_MARK.match(_cell_text(w.text))]
        if labels and (_header_reads_as_prose(labels) or _RUNNING_HDR.search(_join_words(labels))):
            continue
        if values and _carries_amounts(row, fmt):
            figure_rows.append((labels, [w for w in values if _is_placed_amount(w, fmt)]))
        elif labels:
            plain.append(labels)
    figures = [w for _l, vs in figure_rows for w in vs]
    if not figures:
        return None, None
    left_of_figures = min(w.bbox.x0 for w in figures)
    margin: float | None = None
    right: float | None = None
    for labels, _vs in figure_rows:
        if labels:
            margin = min(margin if margin is not None else 1.0, min(w.bbox.x0 for w in labels))
            right = max(right if right is not None else 0.0, max(w.bbox.x1 for w in labels))
    for labels in plain:
        if max(w.bbox.x1 for w in labels) < left_of_figures:
            margin = min(margin if margin is not None else 1.0, min(w.bbox.x0 for w in labels))
    return margin, right


def _caption_side(words: list[Word], margin: float | None, right: float | None) -> set[int]:
    """The ids of the words of one printed line that stand in the CAPTION column: a run set from
    the caption margin, or a word within the reach of the body's captions."""
    side: set[int] = set()
    for run in _x_runs(sorted(words, key=lambda w: w.bbox.x0), _CAPTION_GAP):
        at_margin = margin is not None and run[0].bbox.x0 <= margin + _CAPTION_MARGIN_SLACK
        for w in run:
            if at_margin or (right is not None and _xc(w) <= right):
                side.add(id(w))
    return side


def _header_lines(rows: list[list[Word]], fmt=None, page_chrome: frozenset[str] = frozenset()
                  ) -> tuple[list[list[Word]], int | None, float | None]:
    """The printed header lines over a table's value columns, top to bottom, the index of the
    table's first figure row and the right edge of its caption column — ``([], …)`` when no header
    is printed above the first figure row."""
    first = _first_figure_row(rows, fmt)
    if first is None:
        # A HEADER WITH NO FIGURES UNDER IT YET: a table titled and headed at a page's foot, its
        # rows on the next page — 000883's 固定资产情况 ends page 188 on "项目 房屋及建筑物 机器设备
        # 运输工具 其他 合计". Only the line that NAMES the caption column (项目, Items) and prints
        # two or more columns beside it is read, so a section of prose yields nothing.
        for row in reversed(rows):
            words = [w for w in row if w.text.strip()]
            if (len(words) >= 3 and _HEADING_LABEL_WORD.match(words[0].text.strip())
                    and not _carries_amounts(row, fmt)
                    and not _header_reads_as_prose(words[1:])):
                return [words[1:]], len(rows), None
        return [], first, None
    if not first:
        return [], first, None
    margin, right = _caption_geometry(rows[first:], fmt)
    lines: list[list[Word]] = []
    for row in reversed(rows[:first]):
        words = [w for w in row if w.text.strip() and not _HEADING_UNIT.match(w.text.strip())]
        if not words or all(_CURRENCY_TOKEN.match(w.text.strip()) for w in words):
            continue                                    # a units line, or nothing at all
        text = _join_words(words)
        if _RUNNING_HDR.search(text) or (page_chrome and _chrome_key(text) in page_chrome):
            break                                       # the page's own furniture
        words = [w for w in words if not _HEADING_LABEL_WORD.match(w.text.strip())]
        if not words:
            continue                                    # 项目 / Notes alone, on a line of its own
        if _carries_amounts(row, fmt) or _header_reads_as_prose(words):
            break                                       # a figure or a sentence: above the table
        if lines and _row_box(lines[-1]).y0 - _row_box(words).y1 > _HEADER_LINE_GAP * max(
                (w.bbox.y1 - w.bbox.y0 for w in words), default=0.01):
            break                                       # clear air: the header has ended
        side_ids = _caption_side(words, margin, right)
        side = [w for w in words if id(w) in side_ids]
        over = [w for w in words if id(w) not in side_ids]
        if not over:
            # A caption-margin row with nothing over the columns: below the header it is a row of
            # the body (a wrapped caption, a banner, a sub-heading, a block anchor) and is skipped;
            # above a header line already read, it is the table's title and the header ends —
            # unless it is the caption column's own heading (类别, 账龄) set on a line of its own
            # between two of the header's lines.
            if lines and not _names_caption_columns(side):
                break
            continue
        if all(_NIL_MARK.match(_cell_text(w.text)) for w in over):
            if lines:
                break
            continue                                    # a nil row of the body: "-- -- -- --"
        if side and not _names_caption_columns(side):
            # A row of the body whose other half stands over the columns — 1966's block anchor
            # "As at 31 December 2023 於二零二三年十二月三十一日" — or, above the header, its title.
            if lines:
                break
            continue
        lines.append(over)
        if len(lines) >= _HEADER_MAX_LINES:
            break
    lines.reverse()
    return lines, first, right


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return min(a1, b1) - max(a0, b0)


def _stack_header(lines: list[list[Word]]) -> tuple[list[dict], list[dict]]:
    """Leaf stacks and group headings, read bottom-up from the header lines."""
    gap = _header_phrase_gap(lines)
    stacks: list[dict] = []          # {"x0", "x1", "parts": [(line, words)]}
    groups: list[dict] = []          # {"line", "x0", "x1", "words", "stacks", "translation"}

    def attach(s: dict, li: int, words: list[Word]) -> None:
        s["parts"].append((li, words))
        s["x0"] = min(s["x0"], min(w.bbox.x0 for w in words))
        s["x1"] = max(s["x1"], max(w.bbox.x1 for w in words))

    def over(x0: float, x1: float) -> list[int]:
        return [k for k, s in enumerate(stacks) if _overlap(x0, x1, s["x0"], s["x1"]) > 0.002]

    for li in range(len(lines) - 1, -1, -1):
        centres = sorted((s["x0"] + s["x1"]) / 2 for s in stacks)
        reach = 0.25 * _pitch(centres) if len(centres) > 1 else 0.0
        phrases = _header_phrases(lines[li], gap)
        decided = []
        for p in phrases:
            x0, x1 = min(w.bbox.x0 for w in p), max(w.bbox.x1 for w in p)
            hit = over(x0, x1)
            strict = sorted({k for k, s in enumerate(stacks) for _l, q in s["parts"]
                             for w in q if x0 <= _xc(w) <= x1})
            wide = sorted({k for k, s in enumerate(stacks) for _l, q in s["parts"]
                           for w in q if x0 - reach <= _xc(w) <= x1 + reach})
            group = len(hit) >= 2 or len(strict) >= 2
            pieces = None
            if group and len(p) > 1:
                # Two columns' headings set so tight they read as one phrase ("observable
                # unobservable"): every word stands over one stack, and they are not the same one.
                per = [over(w.bbox.x0, w.bbox.x1) for w in p]
                if all(len(h) == 1 for h in per) and len({h[0] for h in per}) > 1:
                    pieces, group = per, False
            decided.append({"p": p, "x0": x0, "x1": x1, "hit": hit, "strict": strict,
                            "wide": wide, "group": group, "pieces": pieces, "band": False,
                            "period": _opens_with_period(_caption_text(p))})
        # A MAINLAND PERIOD BAND OVER ITS MEASURES, however narrowly each caption is printed:
        # 000709's 应收项目 sets 期末余额 in the gap between 账面余额 and 坏账准备, over neither. The
        # period captions of one line divide the columns below between them, each taking the
        # columns nearer to it than to the next — and the line is a BAND only when every one of its
        # period captions is a group by that reading or by its own extent. 688008's equity-investment
        # note wraps 期初/余额 and 本期计入其/他综合收益 in tight columns: each of those captions
        # stands over one column of its own, so none is a band and each stays in its column's name.
        captions = [d for d in decided if d["period"] and d["pieces"] is None]
        if captions and stacks:
            region: dict[int, list[int]] = {}
            for k_s, s in enumerate(stacks):
                sc = (s["x0"] + s["x1"]) / 2
                near = min(range(len(captions)),
                           key=lambda c: abs((captions[c]["x0"] + captions[c]["x1"]) / 2 - sc))
                region.setdefault(near, []).append(k_s)
            tol = 0.3 * (_pitch(centres) if len(centres) > 1 else 0.1)

            def stack_text(k: int) -> str:
                return "".join(w.text for _l, q in sorted(stacks[k]["parts"], key=lambda t: t[0])
                               for w in q)

            def wraps_onto(d: dict) -> bool:
                """Whether the caption is the first line of ONE column's own heading, wrapped in a
                tight column (期初 / 余额): set over that column alone, flush with it."""
                if len(d["hit"]) != 1:
                    return False
                s = stacks[d["hit"][0]]
                return (abs(d["x0"] - s["x0"]) <= 0.004
                        or abs((d["x0"] + d["x1"]) / 2 - (s["x0"] + s["x1"]) / 2) <= 0.004)

            def governed(c: int, measures_only: bool) -> list[int]:
                """The widest run of columns in the caption's share that it is CENTRED over — a
                period caption is set over the middle of the measures it heads."""
                members = sorted(region.get(c, ()), key=lambda k: stacks[k]["x0"])
                cc = (captions[c]["x0"] + captions[c]["x1"]) / 2
                best: list[int] = []
                for i in range(len(members)):
                    for j in range(i + 1, len(members)):
                        run = members[i:j + 1]
                        lo = min(stacks[k]["x0"] for k in run)
                        hi = max(stacks[k]["x1"] for k in run)
                        if (abs((lo + hi) / 2 - cc) <= tol and len(run) > len(best)
                                and (not measures_only
                                     or all(_MEASURE_LIKE.search(stack_text(k)) for k in run))):
                            best = run
                return best
            # A CLEAN PARTITION: every period caption of the line centred over the whole of its
            # share, and each share two columns or more — 期末余额 | 上年年末余额 over 美元 | 其他外币
            # | 合计 each. That is a band however each caption happens to sit over its middle column.
            partition = all(len(region.get(c, ())) >= 2
                            and governed(c, measures_only=False) == sorted(
                                region.get(c, ()), key=lambda k: stacks[k]["x0"])
                            for c in range(len(captions)))
            for c, d in enumerate(captions):
                if d["group"]:
                    # Over two columns by its own extent: it heads its whole share of the line.
                    d["wide"] = sorted(set(d["wide"]) | set(region.get(c, ())))
                    continue
                # Set flush over one column, it is that column's own first line unless the columns
                # it is centred over are all MEASURES (期末余额 centred over 账面余额 | 坏账准备 |
                # 账面价值 stands flush over the middle one), or the line partitions cleanly.
                run = governed(c, measures_only=wraps_onto(d) and not partition)
                if len(run) >= 2:
                    d["group"] = True
                    d["wide"] = sorted(set(d["wide"]) | set(run))
            # A BAND when every period caption of the line heads columns: only then are its
            # columns named period first.
            if all(d["group"] for d in captions):
                for d in captions:
                    d["band"] = True
        # THE SAME PRINTED LINE AS A GROUP — "Property and equipment | Right-of-use assets" — is a
        # line of groups. Not for a mainland period band, whose line also carries top-aligned leaf
        # headings.
        group_line = any(d["group"] and not d["period"] for d in decided)
        for d in decided:
            p, x0, x1, hit, strict, wide = d["p"], d["x0"], d["x1"], d["hit"], d["strict"], d["wide"]
            if d["pieces"] is not None:
                for w, h in zip(p, d["pieces"]):
                    attach(stacks[h[0]], li, [w])
                continue
            if d["group"] or (group_line and wide and not d["period"]):
                groups.append({"line": li, "x0": x0, "x1": x1, "words": p,
                               "stacks": set(hit) | set(strict) | set(wide),
                               "translation": False, "band": d["band"]})
                continue
            if len(hit) == 1:
                attach(stacks[hit[0]], li, p)
            else:
                stacks.append({"x0": x0, "x1": x1, "parts": [(li, p)]})
    if not stacks:
        return [], groups

    # A TRANSLATION SET DIRECTLY UNDER A GROUP, aligned with it and in the other script, is the
    # group's — "Property and equipment" / "物業及設備" — however narrowly it is printed. Only when
    # every phrase on its line aligns with a group above, so a line of leaf headings under a group
    # (kaming's "Level 1 | Level 2 | Level 3" under 公平值計量分類為) is never taken for one.
    pitch = _pitch(sorted((s["x0"] + s["x1"]) / 2 for s in stacks)) if len(stacks) > 1 else 0.1

    def centre(words: list[Word]) -> float:
        return (min(w.bbox.x0 for w in words) + max(w.bbox.x1 for w in words)) / 2

    def is_han(words: list[Word]) -> bool:
        return bool(_HAN.search("".join(w.text for w in words)))

    primaries = list(groups)
    for g in primaries:
        target = g["line"] + 1
        if target >= len(lines):
            continue
        above = [q for q in primaries if q["line"] == g["line"]]
        line_ok = all(any(abs(centre(ph) - centre(q["words"])) <= 0.5 * pitch
                          and is_han(ph) != is_han(q["words"]) for q in above)
                      for ph in _header_phrases(lines[target], gap))
        if not line_ok:
            continue
        for s in stacks:
            for part in list(s["parts"]):
                li, q = part
                if (li == target and len(s["parts"]) > 1
                        and abs(centre(q) - centre(g["words"])) <= 0.5 * pitch
                        and is_han(q) != is_han(g["words"])):
                    s["parts"].remove(part)
                    groups.append({"line": li, "x0": min(w.bbox.x0 for w in q),
                                   "x1": max(w.bbox.x1 for w in q), "words": q,
                                   "stacks": set(g["stacks"]), "translation": True,
                                   "band": False})
    kept = [k for k, s in enumerate(stacks) if s["parts"]]
    for k in kept:
        s = stacks[k]
        ws = [w for _l, q in s["parts"] for w in q]
        s["x0"], s["x1"] = min(w.bbox.x0 for w in ws), max(w.bbox.x1 for w in ws)
    order = sorted(kept, key=lambda k: (stacks[k]["x0"], stacks[k]["x1"]))
    index = {k: j for j, k in enumerate(order)}
    for g in groups:
        g["stacks"] = sorted(index[k] for k in g["stacks"] if k in index)
    groups.sort(key=lambda g: (g["line"], g["x0"]))
    return [stacks[k] for k in order], groups


_PERIOD_PHRASE_FILLER = re.compile(
    r"(?:19|20)\d{2}|[〇零一二三四五六七八九十]+\s*[年月日]|\d{1,2}\s*[年月日]|"
    rf"{_MONTHS}|\b\d{{1,2}}(?:st|nd|rd|th)?\b|"
    r"\bas\s+(?:at|of)\b|\bat\b|\bfor\s+the\b|\b(?:years?|period|ended|ending|end|months?|six|"
    r"twelve|the|group|company|restated)\b|"
    r"年度|止|截至|於|于|集團|集团|本集團|本集团|公司|本公司|經重列|经重列|重列|"
    r"rmb|hk\$|us\$|[’']000|千元|人民[幣币]|港[幣币]|元|[\s,./()（）·:：\-–]",
    re.IGNORECASE)


def _period_phrase_year(text: str) -> int | None:
    """The year a heading NAMES AS ITS PERIOD — "2023 二零二三年", "31 December 2022",
    "2024年12月31日" — or None. A heading that merely contains a year ("Senior notes due 2024",
    an investee founded in 2019) names something else, and is not a period."""
    date = _period_date(text)
    if date is None:
        return None
    rest = _PERIOD_PHRASE_FILLER.sub("", unicodedata.normalize("NFKC", text))
    return date[0] if len(rest) <= 1 else None


def _stated_period(text: str, newest: int | None) -> str | None:
    """"current" / "prior" when a heading states the period, else None.

    A dateless mainland caption says so itself (期末 / 本期 → current, 期初 / 上年 → prior, through
    `_prc_period_slot`); a date is placed against the newest year the table or the filing prints,
    and a year that is neither of the two periods is no period this reader can name."""
    if not text:
        return None
    slot = _prc_period_slot(unicodedata.normalize("NFKC", text))
    if slot is not None:
        return "current" if slot == 0 else "prior"
    year = _period_phrase_year(text)
    if year is None or newest is None:
        return None
    return "current" if year == newest else "prior" if year == newest - 1 else None


def read_printed_columns(rows: list[list[Word]], fmt=None,
                         page_chrome: frozenset[str] = frozenset(), *,
                         reporting_year: int | None = None) -> HeaderModel | None:
    """The columns a table's header prints, left to right — blank ones included — or None when no
    header is printed above its first figure row.

    ``rows`` are the table's UNMERGED printed lines, top to bottom. ``reporting_year`` is the
    filing's own year when the caller knows it; otherwise a dated heading is placed against the
    newest year the header itself prints, and only when it prints two.
    """
    lines, first, right = _header_lines(rows, fmt, page_chrome)
    if not lines:
        return None
    stacks, groups = _stack_header(lines)
    # THE CAPTION COLUMN'S OWN HEADING IS NOT A VALUE COLUMN: "单位名称" centred over a caption
    # column wider than its captions starts inside it, and stands left of every figure.
    if right is not None:
        figures = [w for row in rows[first:] for w in row if _is_placed_amount(w, fmt)]
        left_of_figures = min((w.bbox.x0 for w in figures), default=1.0)
        kept = [k for k, s in enumerate(stacks)
                if not (s["x0"] < right - 0.004 and s["x1"] < left_of_figures)]
        if len(kept) != len(stacks):
            index = {k: j for j, k in enumerate(kept)}
            stacks = [stacks[k] for k in kept]
            for g in groups:
                g["stacks"] = [index[k] for k in g["stacks"] if k in index]

    def text_of(words: list[Word]) -> str:
        return _join_words(_regroup_scripts(words)).strip()

    leaves = []
    for s in stacks:
        ordered = [w for _l, q in sorted(s["parts"], key=lambda part: part[0])
                   for w in sorted(q, key=lambda w: w.bbox.x0)]
        leaves.append(text_of(ordered))
    if not stacks or not all(_HEADER_NAMES_SOMETHING.search(t) for t in leaves):
        return None                                     # a fragment is no header to trust
    group_text = [text_of(g["words"]) for g in groups]
    # THE PERIOD OVER ITS MEASURES, named first — `column_headings`' naming, over the printed
    # leaves: each period band's caption over the columns its line divided to it, then any measure
    # group printed between the band and the column (300319's 期末余额 over 账面余额 over 金额 |
    # 比例). A column whose own heading states a period keeps it and is not renamed.
    period_over: dict[int, tuple[str, int]] = {}
    for g, t in zip(groups, group_text):
        if not g["band"]:
            continue
        for j in g["stacks"]:
            if _prc_period_slot(unicodedata.normalize("NFKC", leaves[j])) is None:
                period_over.setdefault(j, (t, g["line"]))
    years = sorted({y for y in (_period_phrase_year(t) for t in leaves + group_text) if y})
    newest = reporting_year if reporting_year else (years[-1] if len(years) >= 2 else None)
    columns: list[PrintedColumn] = []
    for j, (s, leaf) in enumerate(zip(stacks, leaves)):
        # The groups over this column, outermost first: its period band's caption, then every
        # other group printed over it.
        band = period_over.get(j)
        over_it = [t for g, t in zip(groups, group_text)
                   if j in g["stacks"] and not (band and t == band[0])]
        heading = leaf
        if band is not None:
            between = [t for g, t in zip(groups, group_text)
                       if j in g["stacks"] and not g["band"] and not g["translation"]
                       and g["line"] > band[1] and _MEASURE_LIKE.search(t)]
            over_it.insert(0, band[0])
            heading = " · ".join([band[0], *between, leaf])
        # THE PERIOD THE HEADER STATES: the column's own heading first, then the groups over it
        # from the innermost out.
        stated = (_stated_period(t, newest) for t in [leaf, *reversed(over_it)])
        period = next((p for p in stated if p is not None), None)
        columns.append(PrintedColumn(heading=heading, x0=s["x0"], x1=s["x1"],
                                     groups=tuple(over_it), period=period))
    return HeaderModel(columns=columns, groups=group_text)


def face_reporting_year(line_items) -> int | None:
    """The year a filing's statements print over their CURRENT column, by the most of them, or None.

    What a note's dated column heading is placed against: "2023 | 2022" in a 2023 report is current
    and prior, and a lone "2022" printed over a note's comparative table is the prior year, which
    the note's own header cannot say on its own."""
    counts: dict[int, int] = {}
    for li in line_items:
        for ev in (li.values or {}).values():
            if ev.period_label != "current" or ev.column_index is not None:
                continue
            date = _period_date(ev.period_display or "")
            if date:
                counts[date[0]] = counts.get(date[0], 0) + 1
    return max(sorted(counts), key=lambda y: counts[y]) if counts else None


def _is_placed_amount(w: Word, fmt=None) -> bool:
    """A figure that is evidence of where a column is: an amount, not a year or a day."""
    text = w.text.strip()
    value = _num(text, fmt)
    return (value is not None and _is_money_like(text, fmt)
            and (not _is_date_ish(value) or bool(_AMOUNT_SHAPED.match(text))))


@dataclass
class _Placed:
    """One figure as it was PLACED on a row: the row it went to, the band it went under (None when
    it was placed by printed order), and the word itself."""
    row: int
    col: int | None
    word: Word
    fact: ExtractedValue | None = None


def _place_bands(model: HeaderModel, value_bands: list[float], placed: list[_Placed],
                 fmt=None) -> tuple[dict[int, int] | None, str]:
    """``({figure band: printed column}, "ok")``, or ``(None, why)`` — by CONTAINMENT.

    Every figure placed under a band must stand in ONE printed column's cell, the bands must take
    distinct columns, and in printed order. Anything else refuses the whole placement: a band whose
    figures stand in two cells (a "straddle") is a band defect the header cannot repair, and a
    header that cannot hold the figures one-to-one is not this table's header. Only the figures
    actually PLACED count — a page folio standing beside the last column is not one of them.

    NEVER NEAREST-WITHIN-A-PITCH. On 300319 page 176 the Level 3 heading is within half a pitch of
    the band its Level 2 figures make; containment puts them in the Level 2 cell, where they are
    printed.
    """
    if len(model.columns) < len(value_bands):
        return None, f"fewer_columns({len(model.columns)}<{len(value_bands)})"
    out: dict[int, int] = {}
    for i, band in enumerate(value_bands):
        cells = {model.cell_of(_xc(p.word)) for p in placed
                 if p.col == i and _is_placed_amount(p.word, fmt)} or {model.cell_of(band)}
        if None in cells:
            return None, f"outside(band{i})"
        if len(cells) > 1:
            return None, f"straddle(band{i}:{'+'.join(str(c) for c in sorted(cells))})"
        out[i] = cells.pop()
    taken = [out[i] for i in range(len(value_bands))]
    if len(set(taken)) != len(taken) or taken != sorted(taken):
        return None, "not_one_to_one"
    return out, "ok"


def _place_unbanded(model: HeaderModel, placed: list[_Placed], fmt=None) -> tuple[bool, str]:
    """For a table too short to have figure bands, whose figures were placed by printed order:
    every figure must stand in a printed column's cell, and each row's in distinct cells, in
    printed order."""
    by_row: dict[int, list[Word]] = {}
    for p in placed:
        if _is_placed_amount(p.word, fmt):
            by_row.setdefault(p.row, []).append(p.word)
    if not by_row:
        return False, "no_figures"
    for words in by_row.values():
        cells = [model.cell_of(_xc(w)) for w in sorted(words, key=lambda w: w.bbox.x0)]
        if None in cells:
            return False, "outside"
        if cells != sorted(set(cells)):
            return False, "not_one_to_one"
    return True, "ok"


# A carried header's figures may stand this far from where the table printed them, all by the same
# amount (a page with a mirrored margin), and no further — and no two columns' shifts may differ by
# more than the second figure.
_CARRY_SHIFT_MAX = 0.03
_CARRY_SHIFT_SPREAD = 0.012


def _figures_where_the_table_printed_them(model: HeaderModel, mapping: dict[int, int],
                                          value_bands: list[float], placed: list[_Placed],
                                          fmt=None) -> tuple[bool, str]:
    """Whether a CARRIED header's figures are printed where the table printed its own.

    Containment alone is too weak a test for a header that is not printed over the figures: a note
    that runs several tables of different shapes — 000709's related-party note prints a two-column
    settlement table and, three sections on, a trust-income table — can put one table's figures
    inside another's cells. A continuation of the same table prints its figures in the same places,
    so each column's figures must sit on the right edge the table's own figures did, all shifted by
    one amount at most (a facing page's margin). A section none of whose figures falls in a column
    the table printed figures in has nothing to show it is the same table, and is refused."""
    shifts: list[float] = []
    by_column: dict[int, list[float]] = {}
    for p in placed:
        if not _is_placed_amount(p.word, fmt):
            continue
        j = mapping.get(p.col) if value_bands else model.cell_of(_xc(p.word))
        if j is not None:
            by_column.setdefault(j, []).append(p.word.bbox.x1)
    for j, xs in by_column.items():
        if j in model.anchors:
            shifts.append(_median(xs) - model.anchors[j])
    if not model.anchors and placed:
        # A HEADER PRINTED OVER NO FIGURES — the foot of a page, the rows on the next (see
        # `_header_lines`) — has no figure edges to hold the continuation to. It is held to the
        # header itself instead, and more strictly: every column it prints receives figures, and
        # every figure falls inside the cell of the column it was named into.
        if len(by_column) == len(model.columns) and all(
                model.cell_of(_xc(p.word)) == (mapping.get(p.col) if value_bands
                                               else model.cell_of(_xc(p.word)))
                for p in placed if _is_placed_amount(p.word, fmt)):
            return True, "header_only"
        return False, "header_only_does_not_fit"
    if not shifts:
        return False, "no_figure_column_in_common"
    if max(shifts) - min(shifts) > _CARRY_SHIFT_SPREAD or max(abs(x) for x in shifts) > _CARRY_SHIFT_MAX:
        return False, f"figures_moved({min(shifts):+.3f}..{max(shifts):+.3f})"
    return True, "ok"


def _headings_over_their_figures(headings: dict[int, str], spans: dict[int, tuple[float, float]],
                                 placed: list[_Placed], fmt=None) -> dict[int, str]:
    """The headings of :func:`column_headings` that stand OVER the figures they were given to.

    Kept only where no header model could be read. Nearest-band assignment hands a blank column's
    heading to the figure band beside it; a heading whose printed extent does not overlap its own
    band's figures was printed over a different column, and is dropped rather than shown."""
    extent: dict[int, tuple[float, float]] = {}
    for p in placed:
        if p.col is None or not _is_placed_amount(p.word, fmt):
            continue
        lo, hi = extent.get(p.col, (p.word.bbox.x0, p.word.bbox.x1))
        extent[p.col] = (min(lo, p.word.bbox.x0), max(hi, p.word.bbox.x1))
    out: dict[int, str] = {}
    for col, text in headings.items():
        span, figs = spans.get(col), extent.get(col)
        if span is not None and figs is not None and _overlap(*span, *figs) > 0:
            out[col] = text
    return out


def _newest_year(texts) -> int | None:
    """The newest year a set of headings names as a period, when they name two or more."""
    years = sorted({y for y in (_period_phrase_year(t) for t in texts if t) if y})
    return years[-1] if len(years) >= 2 else None


def _name_note_columns(items: list[LineItem], placed_at: dict[int, _Placed],
                       value_bands: list[float], own: HeaderModel | None,
                       carried: HeaderModel | None, headings: dict[int, str],
                       spans: dict[int, tuple[float, float]], *, fmt=None,
                       reporting_year: int | None = None, log=None,
                       page_index: int | None = None) -> HeaderModel | None:
    """Name every placed figure's column from the printed header, and list the printed columns.

    The table's OWN header first. A table with no header of its own — a continuation page, or a
    section the note walk split off below its header — may use the header CARRIED to it, but only
    when its figures fit that header by the same containment test; a table that printed a header
    of its own never borrows one. Where no header holds, a heading read the old way is kept only
    where it stands over its own figures. Returns the header the figures were named by, or None.
    """
    records = [(ev, placed_at[id(ev)]) for li in items for ev in li.values.values()
               if id(ev) in placed_at and placed_at[id(ev)].fact is ev]
    placed = [p for _ev, p in records]
    if not any(_is_placed_amount(p.word, fmt) for p in placed):
        # NOTHING TO HOLD A HEADER TO: a section of prose, or of dates. It names nothing, and a
        # header carried to it passes on untouched to the next section of the same note — still to
        # be validated there against figures.
        #
        # …AND SO DOES A HEADER THE SECTION PRINTS OVER NO FIGURES: a table titled and headed at the
        # foot of a page whose rows start on the next. 000883's 固定资产情况 prints 项目 房屋及建筑物
        # 机器设备 运输工具 其他 合计 as page 188's last line, and its 1.期初余额 … rows went out
        # keyed current / prior / col2 / col3 / col4 with no heading. Passed on, it is still fitted
        # to the figures where it is used.
        return carried if own is None else own
    used: HeaderModel | None = None
    mapping: dict[int, int] = {}
    for model, source in ((own, "header"), (carried if own is None else None, "carried")):
        if model is None:
            continue
        if value_bands:
            found, why = _place_bands(model, value_bands, placed, fmt)
            ok = found is not None
        else:
            ok, why = _place_unbanded(model, placed, fmt)
            found = {}
        if ok and source == "carried":
            ok, why = _figures_where_the_table_printed_them(model, found, value_bands, placed, fmt)
        if log:
            log(f"extract:page={page_index}:printed_columns="
                f"{source}({len(model.columns)}cols/{len(value_bands)}bands:{why})")
        if ok:
            used, mapping = model, found or {}
            break
    if used is not None:
        edges: dict[int, list[float]] = {}
        for ev, p in records:
            j = mapping.get(p.col) if value_bands else used.cell_of(_xc(p.word))
            if value_bands and p.col is None:
                j = None                                # placed by order: no column to name
            if j is not None:
                ev.column_heading = used.columns[j].heading or None
                ev.column_period = used.columns[j].period
                if _is_placed_amount(p.word, fmt):
                    edges.setdefault(j, []).append(p.word.bbox.x1)
        for li in items:
            li.printed_columns = list(used.headings)
            if li.values:
                li.column_groups = list(used.groups)
        anchors = {j: _median(xs) for j, xs in sorted(edges.items())}
        return HeaderModel(columns=used.columns, groups=used.groups,
                           anchors={**anchors, **used.anchors})
    kept = _headings_over_their_figures(headings, spans, placed, fmt) if value_bands else {}
    if log and len(kept) != len(headings):
        log(f"extract:page={page_index}:printed_columns=headings_not_over_their_figures"
            f"({len(headings) - len(kept)})")
    newest = reporting_year or _newest_year(t for text in kept.values()
                                            for t in _heading_parts(text))
    for ev, p in records:
        text = kept.get(p.col) if p.col is not None else None
        if text:
            ev.column_heading = text
            ev.column_period = _joined_heading_period(text, newest)
    return None


def _heading_parts(text: str) -> list[str]:
    """A `column_headings` heading split back into its printed phrases, the column's own first:
    it joins them outermost first with " · " ("期末余额 · 账面余额")."""
    return [t.strip() for t in text.split(" · ")][::-1]


def _joined_heading_period(text: str, newest: int | None) -> str | None:
    """The period a `column_headings` heading states, read in a header model's order — the
    column's own phrase first, then the groups over it from the innermost out. Read whole, a
    group's PRC caption outvoted the column's own date: 1966 p212's
    "於報告期末，貿易應收款項的賬齡分析 · 2022" was "current" in a 2023 report."""
    return next((s for s in (_stated_period(t, newest) for t in _heading_parts(text))
                 if s is not None), None)


# The flag a value carries when its column was read from a two-level header. Raised on
# ``ExtractedValue.confidence.flags`` — the mechanism `stages/confidence.py` already uses for
# ``balance_mismatch`` / ``note_untied`` and that ``_serialize_rows`` already serves per value —
# so a reviewer is told the column was INTERPRETED from a period band over a measure band rather
# than read straight off one caption.
GRID_FLAG = "column_grid:period_x_measure"

# The flag a MATRIX BALANCE ROW carries, with the date it is the balance at appended
# ("equity_matrix_balance:2023-12-31"). Raised on the LineItem's own flags rather than on a value's
# because it describes the ROW — every cell of it is a balance at the same date. Read by
# `services.equity_matrix`, which is the only consumer; see `_matrix_items` for why the transpose
# cannot be done on the page that finds it.
EQUITY_BALANCE_FLAG = "equity_matrix_balance"

# THE FLAGS A FACT CARRIES FOR HOW ITS PERIOD WAS DECIDED, on ``confidence.flags`` like
# ``GRID_FLAG``. ``restated``: the column is headed as restated (``restatement_rule``: "set
# restated: true"). ``period_by_position``: no heading date and no period caption said which of the
# columns is which year, so the order on the page did. The ORIGINAL comparative kept beside a
# restated one carries its own label as its flag ("prior_original"), so a reader of the flags alone
# knows the figure is not the comparative the spread shows.
RESTATED_FLAG = "restated"
BY_POSITION_FLAG = "period_by_position"
# A FACE SUBTOTAL CAPTIONED WITH THE ROWS IT TOTALS ("Share capital + Reserves"): the caption is
# composed here, from the rows' own words, and is not printed anywhere. Nothing maps by it
# (`stages.map_ontology`): Lai Sun 2024-25's bare current-assets subtotal, captioned "Properties
# under development + Completed properties for sale + …", bound inventories by its second part and
# added the whole of current assets, 13,991,585, to the 40,904 the filing prints.
COMPOSED_CAPTION_FLAG = "caption_composed_of_its_rows"
# A NOTE ROW PRINTED WITH A NIL MARK IN EVERY COLUMN ("(iii) Disputed dues - MSME  -  -  -"): kept
# as a row so the request can say it was printed, and carrying no figure at all.
NIL_ROW_FLAG = "printed_nil"
ORIGINAL_SUFFIX = "_original"


@dataclass(frozen=True)
class ColumnPeriod:
    """What `_column_periods` knew about one column besides its label: the date its heading prints,
    when it prints a whole one, and the flags above that its facts carry."""
    period_end: date | None = None
    flags: tuple[str, ...] = ()


def _printed_date(parsed: tuple[int, int, int] | None) -> date | None:
    """A heading's date as a ``date`` — only when it printed a year, a month AND a day. "2024" is a
    year, not a period end, and is left without one."""
    if not parsed or not all(parsed):
        return None
    try:
        return date(*parsed)
    except ValueError:
        return None


# ── scope_selection.period_selection ─────────────────────────────────────────────────────────
#
# "Identify the current period from the column heading date, not from column position; HKEX
# filings are not consistently current-first." Reading position instead files every figure a year
# out on any filing that prints the comparative on the left — and nothing downstream can see it,
# because each column is internally consistent.
_CJK_DIGIT = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CJK_NUM = re.compile(r"^[〇零一二三四五六七八九十]{1,4}$")
_MONTH_NAMES = ("jan", "feb", "mar", "apr", "may", "jun",
                "jul", "aug", "sep", "oct", "nov", "dec")


def _cjk_number(text: str) -> int | None:
    """A CJK numeral as an integer: 二零二三 → 2023, 十二 → 12, 三十一 → 31."""
    if not _CJK_NUM.match(text):
        return None
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CJK_DIGIT.get(left, 1) if left else 1
        ones = _CJK_DIGIT.get(right, 0) if right else 0
        return tens * 10 + ones
    out = 0
    for ch in text:
        out = out * 10 + _CJK_DIGIT[ch]
    return out


def _period_date(text: str) -> tuple[int, int, int] | None:
    """``(year, month, day)`` read from a column heading, or None when it names no year.

    Month and day default to 0 so "2024" ranks below "31 December 2024" only when the two are
    genuinely different periods; what matters is that the ORDER is the printed dates' order.
    """
    if not text:
        return None
    t = unicodedata.normalize("NFKC", text)
    year = month = day = 0
    m = re.search(r"(?:19|20)\d{2}", t)
    if m:
        year = int(m.group(0))
    else:
        m = re.search(r"([〇零一二三四五六七八九十]{2,4})年", t)
        if m:
            year = _cjk_number(m.group(1)) or 0
    if not year:
        return None
    mn = re.search(r"([〇零一二三四五六七八九十]{1,3})月", t)
    if mn:
        month = _cjk_number(mn.group(1)) or 0
    else:
        low = t.lower()
        for i, name in enumerate(_MONTH_NAMES, start=1):
            if name in low:
                month = i
                break
    # The mixed form: a bilingual filing writes "2024年12月31日" with Arabic digits under the CJK
    # suffixes, so the month and day are there to be read even though neither the CJK numeral nor
    # the English month name is.
    if not month:
        am = re.search(r"(\d{1,2})\s*月", t)
        if am:
            month = int(am.group(1))
    dn = re.search(r"([〇零一二三四五六七八九十]{1,3})日", t)
    ad = re.search(r"(\d{1,2})\s*日", t)
    if dn:
        day = _cjk_number(dn.group(1)) or 0
    elif ad:
        day = int(ad.group(1))
    else:
        dm = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?=[a-z])", t, re.IGNORECASE)
        if dm:
            day = int(dm.group(1))
    # A numeric date ("31/12/2024", "2024-12-31") carries month and day in its own separators.
    nd = re.search(r"\b(\d{1,4})[./-](\d{1,2})[./-](\d{1,4})\b", t)
    if nd and not month:
        a, b, c = (int(g) for g in nd.groups())
        if a > 31:                     # y-m-d
            month, day = b, c
        else:                          # d-m-y
            month, day = b, a
    return year, month, day


def _restated_markers(scope: ScopeSelection | None) -> tuple[str, ...]:
    """The captions ``restatement_rule`` says mark a restated comparative.

    Harvested from the declared sentence ("Where a comparative column is labelled restated / 重列
    / 經重列, load it as the comparative and set restated: true") rather than listed here, so a
    filing spelling it a fourth way is closed by editing the rulebook. Nothing is assumed when the
    sentence names nothing: restatement handling then simply does not apply.
    """
    rule = (scope.period_selection.restatement_rule if scope else "") or ""
    m = re.search(r"labelled\s+([^,.;]+)", rule, re.IGNORECASE)
    if not m:
        return ()
    return tuple(t for t in (p.strip().lower() for p in m.group(1).split("/")) if t)


def _is_restated(head: str, markers: tuple[str, ...]) -> bool:
    low = to_simplified(unicodedata.normalize("NFKC", head or "")).lower()
    return any(to_simplified(mk) in low for mk in markers)


def _restated_columns(rows: list[list[Word]], value_bands: list[float],
                      markers: tuple[str, ...], fmt=None) -> set[int]:
    """Value columns whose header carries a restatement marker.

    Read from the header region directly rather than from ``_period_bands``, because the marker is
    not a date: "(restated)" / "經重列" is printed on its own line under the year, so the period
    phrase never contains it and the column looked like an ordinary comparative.
    """
    out: set[int] = set()
    if not markers or not value_bands:
        return out
    for row in _header_region(rows, fmt):
        for w in row:
            if not _is_restated(_norm_signal(w.text), markers):
                continue
            col = _nearest_col(_xc(w), value_bands)
            if col is not None and abs(value_bands[col] - _xc(w)) <= 0.06:
                out.add(col)
    return out


def _column_support(col_xs: list[list[tuple[float, str]]], value_bands: list[float]
                    ) -> dict[int, int]:
    """How many rows print a figure in each value column."""
    out: dict[int, int] = {}
    for row in col_xs:
        for c in {_column_index(x, value_bands) for x, _t in row}:
            if c is not None:
                out[c] = out.get(c, 0) + 1
    return out


def _columns_printed_together(col_xs: list[list[tuple[float, str]]], value_bands: list[float],
                              fmt=None) -> set[frozenset[int]]:
    """Every pair of value columns some row prints a figure in both of. A date's fragments are no
    figures: the header's "31 March 2024", centred over two columns, puts its day over one and its
    year over the other (`_is_date_ish`, as `_bands_with_a_figure` reads them)."""
    out: set[frozenset[int]] = set()
    for row in col_xs:
        cols = sorted({c for c, value in ((_column_index(x, value_bands), _num(t, fmt))
                                          for x, t in row)
                       if c is not None and value is not None and not _is_date_ish(value)})
        out.update(frozenset((a, b)) for i, a in enumerate(cols) for b in cols[i + 1:])
    return out


def _column_periods(basis_cols: dict[Basis, list[int]], value_bands: list[float],
                    period_bands: list[tuple[str, float]], *,
                    restated: tuple[str, ...] = (), restated_cols: set[int] | None = None,
                    grid: ColumnGrid | None = None,
                    log=None, page_index: int | None = None,
                    meta_out: dict[tuple[Basis, int], ColumnPeriod] | None = None,
                    support: dict[int, int] | None = None,
                    together: set[frozenset[int]] | None = None,
                    ) -> dict[tuple[Basis, int], str]:
    """The period label for every (basis, value column).

    Ordering is by the column HEADING DATE when every column of a basis carries one, then by the
    dateless PRC period caption when the header states one (``grid``), and by printed position
    otherwise — a page whose header cannot be read offers nothing better, and guessing would be
    the mistake this exists to prevent. A basis whose two or more columns were ordered by position
    says so: each of them is flagged ``period_by_position`` and the log names the page.

    ``grid`` also carries the MEASURE band, and a non-primary measure becomes a SUFFIX on the
    period label: "current:cost", "current:allowance". See :class:`ColumnGrid` for why the suffix
    rather than a new dimension on ``ValueKey``, and for the cost figure that was published as a
    revenue until it existed.

    ``restatement_rule``: "Where a comparative column is labelled restated, load it as the
    comparative and set restated: true. Do not overwrite a previously loaded original comparative;
    keep both with a restatement flag." So when the original is printed BESIDE the restated column
    and the two share a slot, the RESTATED one is labelled first and takes the bare "prior" that
    the spread, the exports and the checks read; the original is kept as "prior_original" and
    flagged so. Every fact of a restated column is flagged ``restated``. Before, the original kept
    "prior" and the restated figures sat in "prior_restated", which nothing reads — the spread
    showed the comparative the filing had replaced.

    ``meta_out`` receives, per (basis, column), the heading's printed date (``ValueKey.period_end``)
    and the flags above (:class:`ColumnPeriod`).
    """
    out: dict[tuple[Basis, int], str] = {}
    for basis, cols in basis_cols.items():
        heads = {c: (_period_for(value_bands[c], period_bands) or "") for c in cols}
        dates = {c: _period_date(heads[c]) for c in cols}
        flags = {c: _is_restated(heads[c], restated) or c in (restated_cols or set())
                 for c in cols}
        groups = sorted({d for d in dates.values() if d}, reverse=True)
        by_date = len(groups) > 1 and all(dates[c] for c in cols)
        by_position = False
        # The measure suffix per column; empty for every column that is a primary amount, and for
        # every page with no grid at all.
        suffix = {c: "" for c in cols}
        if by_date:
            slot_of = {c: groups.index(dates[c]) for c in cols}
            # Within a slot the RESTATED column first, so it is the one that takes the slot's label;
            # then the column holding MORE FIGURES. Two columns land in one slot when a sparse one
            # sits nearest the same heading — a sub-note reference ("Other equity 11.6"), a second
            # note number ("3, 4"), a signatory's DIN — and the leftmost took the bare label: on
            # Laurus Labs' balance sheet that was the stray, and every real current-year figure was
            # sent as `current_col2`, a key the model has to guess the period of.
            counts = support or {}
            order = sorted(cols, key=lambda c: (slot_of[c], not flags[c], -counts.get(c, 0)))
            by_heading = sorted(cols, key=lambda c: slot_of[c])
            if by_heading != sorted(cols) and log:
                log(f"extract:page={page_index}:period_selection=by_heading_date"
                    f"({'|'.join(heads[c] for c in by_heading)})")
        elif grid is not None and all(c in grid.slot_of for c in cols):
            # The caption's own semantics, not the column's x-position: a filing may print the
            # comparative on the left, and 本期/上期 says which is which where no date does.
            slot_of = {c: grid.slot_of[c] for c in cols}
            suffix = {c: grid.measure_of.get(c, "") for c in cols}
            # Sorted so the PRIMARY measure of a slot is labelled first and therefore keeps the
            # bare "current"/"prior" that every existing consumer reads.
            order = sorted(cols, key=lambda c: (slot_of[c], suffix[c] != "", not flags[c], c))
        else:
            slot_of = {c: i for i, c in enumerate(sorted(cols))}
            order = sorted(cols, key=lambda c: (slot_of[c], not flags[c]))
            # ONE COLUMN IS NOT ORDERED BY ANYTHING: it is the basis's only figure, whatever its
            # heading. Two or more are, and nothing on the page said which year each is.
            by_position = len(cols) > 1
            if by_position and log:
                log(f"extract:page={page_index}:period_selection=by_position"
                    f"({basis.value}:{len(cols)}_columns,no_heading_date_or_period_caption)")
        used: set[str] = set()
        # The column each label went to first.
        owner: dict[str, int] = {}
        # The labels a restated column took, so the original printed beside it is named as such.
        restated_took: set[str] = set()
        counts = support or {}
        for c in order:
            i = slot_of[c]
            base = "current" if i == 0 else "prior" if i == 1 else f"col{i}"
            label = f"{base}:{suffix[c]}" if suffix[c] else base
            col_flags: list[str] = [RESTATED_FLAG] if flags[c] else []
            held_by = owner.get(label)
            if (label in used and by_date and together is not None and held_by is not None
                    and abs(c - held_by) == 1 and not flags[c] and not flags[held_by]
                    and frozenset((c, held_by)) not in together
                    and min(counts.get(c, 0), counts.get(held_by, 0)) >= _COL_MIN_ROWS):
                # TWO COLUMNS OF ONE PERIOD, side by side under its heading: an Ind AS cash flow
                # prints each year's adjustments in an inner column and its subtotals in an outer
                # one. JSW Steel 2024-25 sets depreciation, inventories and the other adjustments
                # under "31 March 2025" at the inner column and profit before tax, taxes paid and
                # the net cash from operations at the outer; the inner was kept as `current_col0`,
                # a period nothing reads, and every operating check saw profit before tax and the
                # tax paid alone. No row prints a figure in both, and each holds a column's worth
                # of rows, so both are the period. Columns a row prints in both (a gross and a net
                # amount) or a stray beside the heading (a note number, a DIN) keep their own.
                if log:
                    log(f"extract:page={page_index}:period_selection=one_period_two_columns"
                        f"({basis.value}/{label}:{held_by}+{c})")
                used.add(label)
                out[(basis, c)] = label
                if meta_out is not None:
                    meta_out[(basis, c)] = ColumnPeriod(period_end=_printed_date(dates[c]),
                                                        flags=tuple(col_flags))
                continue
            if label in used:
                held = label
                if flags[c]:
                    label = f"{base}_restated"
                elif held in restated_took:
                    label = (f"{base}{ORIGINAL_SUFFIX}:{suffix[c]}" if suffix[c]
                             else f"{base}{ORIGINAL_SUFFIX}")
                    col_flags.append(f"{base}{ORIGINAL_SUFFIX}")
                    if log:
                        log(f"extract:page={page_index}:period_selection=restated_over_original"
                            f"({basis.value}/{held};original_kept_as={label})")
                else:
                    label = f"{base}_col{c}"
                if log:
                    log(f"extract:page={page_index}:period_selection=kept_both"
                        f"({basis.value}/{label})")
            elif flags[c]:
                restated_took.add(label)
                if log:
                    log(f"extract:page={page_index}:period_selection=restated"
                        f"({basis.value}/{base})")
            if by_position:
                col_flags.append(BY_POSITION_FLAG)
            used.add(label)
            owner.setdefault(label, c)
            out[(basis, c)] = label
            if meta_out is not None:
                meta_out[(basis, c)] = ColumnPeriod(period_end=_printed_date(dates[c]),
                                                    flags=tuple(col_flags))
    return out


# ── scope_selection.units_and_currency ───────────────────────────────────────────────────────
#
# "Resolve currency and scale from the statement header, not the cover page, and re-resolve per
# statement. Persist unit on every fact; never normalise scale silently." Reconstruction runs per
# PAGE, so the header it reads is the statement's own — a cover-page banner cannot reach it — and
# the resolved unit is written onto every fact rather than onto the document.
from app.services.units import UNITS_WORD  # noqa: E402

_SCALE_WORDS: tuple[tuple[re.Pattern[str], Decimal, str], ...] = (
    (re.compile(r"'0{3}|thousand", re.IGNORECASE), Decimal(1_000), "thousand"),
    (re.compile(r"千元|千"), Decimal(1_000), "thousand"),
    (re.compile(r"million", re.IGNORECASE), Decimal(1_000_000), "million"),
    (re.compile(r"百萬元|百万元|百萬|百万"), Decimal(1_000_000), "million"),
    (re.compile(r"billion", re.IGNORECASE), Decimal(1_000_000_000), "billion"),
    (re.compile(r"億元|亿元|億|亿"), Decimal(100_000_000), "hundred million"),
    # THE MAINLAND UNITS LINE. Every CAS statement is headed 单位：元 (or 万元 / 千元) beside
    # 币种：人民币, and none of it was vocabulary: the faces of all eleven mainland filings went out
    # "CNY, scale not stated" while the page states its scale in two characters. 元 is a scale of
    # one and is still a scale READ — `units.scale_declared` — which is what lets a note printed
    # in 万元 be told from a face printed in 元.
    (re.compile(r"万元|萬元"), Decimal(10_000), "ten thousand"),
    (re.compile(r"^(?:单位|單位)\s*[:：]?\s*(?:人民币|人民幣)?元$"), Decimal(1), UNITS_WORD),
)
# THE CURRENCY A UNITS SIGNAL NAMES, tried in this order. A LATIN CODE IS A WORD OF ITS OWN, as
# `stages.normalize` already reads one: matched as a bare substring, "rs" was found at the end of
# "Dollars", and every 10-K statement headed "(Dollars in millions, except per share data)" — the
# US GAAP rulebook declares that signal — had its figures stamped INR. Measured on Nike's FY2026
# 10-K: 166 figures went out INR beside a document unit of USD millions, and Welltower's 2024
# report read its Schedule III "(Dollars in thousands)" the same way. "Dollars" and a bare "$" are
# US dollars where no other dollar is named: Hong Kong's is named ("HK$", "Hong Kong dollars") and
# tried first, and "S$" / "A$" / "NT$" are not a bare "$".
def _latin_code(code: str) -> str:
    return rf"(?<![a-z]){code}(?![a-z])"


_CURRENCY_WORDS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), code) for pattern, code in (
        (_latin_code("(?:rmb|cny)") + r"|人民幣|人民币", "CNY"),
        (r"hk\$|" + _latin_code("hkd") + r"|hong\s*kong\s+dollars?|港幣|港币|港元", "HKD"),
        (r"us\$|" + _latin_code("usd") + r"|美元|(?<![a-z])\$|" + _latin_code("dollars?"), "USD"),
        (_latin_code("eur(?:os?)?") + r"|€", "EUR"),
        (_latin_code("gbp") + r"|£", "GBP"),
        (r"₹|" + _latin_code(r"(?:inr|rs\.?|rupees?)"), "INR"),
    ))


def _unit_signals(scope: ScopeSelection | None) -> tuple[tuple[str, str, Decimal, str], ...]:
    """``(folded signal, currency, scale, scale word)`` for every declared units signal.

    Longest first, so "RMB million" is tested before a signal that is a prefix of it. A currency
    or scale the rulebook does not declare is not read off the page: the signal list is the
    vocabulary, and adding to it is how a filing in a new currency is supported.
    """
    out: list[tuple[str, str, Decimal, str]] = []
    for sig in ((scope.units_and_currency.signals if scope else []) or []):
        folded = _fold_for_match(sig)
        if not folded:
            continue
        ccy = next((c for rx, c in _CURRENCY_WORDS if rx.search(sig)), "")
        scale = next(((s, w) for rx, s, w in _SCALE_WORDS if rx.search(sig)), None)
        if not ccy and scale is None:
            continue
        out.append((folded, ccy, scale[0] if scale else Decimal(1), scale[1] if scale else ""))
    return tuple(sorted(out, key=lambda t: -len(t[0])))


def _unit_context(unit: tuple[str, Decimal, str] | None, page_index: int) -> UnitContext:
    """The resolved unit as it is persisted on a fact. An unresolved unit stays EMPTY — the scale
    is never guessed, because "never normalise scale silently" cuts both ways."""
    if unit is None:
        return UnitContext()
    return UnitContext(currency=unit[0], scale_factor=unit[1], units_label=unit[2],
                       source_bbox_page=page_index)


def _statement_unit(rows: list[list[Word]], signals: tuple[tuple[str, str, Decimal, str], ...],
                    fmt=None) -> tuple[str, Decimal, str] | None:
    """``(currency, scale, printed label)`` declared in this statement's header, or None.

    "From the statement header, not the cover page" is a statement about GEOMETRY, so the region is
    the one the column captions come from: the units caption is printed with the column heads, never
    among the figures.
    """
    for row in _header_region(rows, fmt):
        blob = _fold_for_match(" ".join(w.text for w in row))
        for folded, ccy, scale, word in signals:
            if folded in blob:
                return ccy, scale, word or folded
    return None


_TOTAL_LABEL = re.compile(r"^\s*(?:total|sub-?total)\b|總額|总额|合計|合计|總計|总计|小計|小计",
                          re.IGNORECASE)


def _conflict_factor(scope: ScopeSelection | None) -> Decimal | None:
    """The factor ``units_and_currency.conflict`` calls inconsistent, from the declared sentence
    ("inconsistent by a factor of 1,000"). No factor declared, no check."""
    text = (scope.units_and_currency.conflict if scope else "") or ""
    m = re.search(r"factor of\s+([\d,]+)", text, re.IGNORECASE)
    if not m:
        return None
    try:
        return Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None


def _scale_conflict(rows: list[list[Word]], factor: Decimal, fmt=None,
                    steps: tuple[tuple[str, object], ...] = (),
                    signals: tuple[tuple[Basis, str], ...] = ()) -> str | None:
    """A printed subtotal inconsistent with the lines it totals by exactly ``factor``.

    That is the shape of the conflict the rulebook describes: the header declares one scale and a
    figure on the page is printed in another. Trusting either half silently mis-states the
    statement by three orders of magnitude, so the caller drops the unit and routes the statement
    to review — the one case where reporting nothing is the correct answer.
    """
    run: list[Decimal] = []
    for row in rows:
        label_words, _, value_words = _scan_row(row, fmt)
        label = apply_pipeline(_join_words(label_words), steps)
        vals = [d for d in (_num(w.text, fmt) for w in
                            sorted(value_words, key=lambda w: w.bbox.x0)) if d is not None]
        # A header or running-header row that leaked in would corrupt the sum, and a year is
        # indistinguishable from an amount once it is in it — so the same noise test the main loop
        # applies decides what counts as a line here, with the same declared basis signals (a
        # "Group Company 2024 2023" band row would otherwise add a year to the running total).
        if not label or not vals or _is_noise_row(label, vals, steps, signals):
            continue
        first = vals[0]
        if _TOTAL_LABEL.search(label):
            total = sum(run)
            if len(run) >= 2 and total and first:
                ratio = abs(first / total)
                for probe in (factor, Decimal(1) / factor):
                    if probe and abs(ratio - probe) <= probe / 100:
                        return f"subtotal({first})/sum({total})~{probe}"
            run = []
            continue
        run.append(first)
    return None


# ── scope_selection.column_guard ─────────────────────────────────────────────────────────────


_GUARD_DIMS = ("entity_scope", "period", "currency", "unit")


def guard_dimensions(scope: ScopeSelection | None) -> tuple[str, ...]:
    """The dimensions the rulebook says identify a fact, read off ``column_guard`` itself:
    "Every fact carries the resolved (entity_scope, period, currency, unit). Two facts for the
    same canonical_key that differ on any of these are distinct facts, not duplicates."
    """
    text = (scope.column_guard if scope else "") or ""
    m = re.search(r"\(([^)]*)\)", text)
    if not m:
        return ()
    named = [d.strip().lower().replace(" ", "_") for d in m.group(1).split(",")]
    return tuple(d for d in named if d in _GUARD_DIMS)


def _fact_identity(ev: ExtractedValue, dims: tuple[str, ...]) -> tuple:
    parts: list[object] = []
    for d in dims:
        if d == "entity_scope":
            parts.append(ev.basis.value)
        elif d == "period":
            parts.append((ev.period_end, ev.period_label, ev.period_display))
        elif d == "currency":
            parts.append(ev.unit_ctx.currency)
        elif d == "unit":
            parts.append(str(ev.unit_ctx.scale_factor))
    return tuple(parts)


def _slot_value(li: LineItem, basis: Basis, label: str | None) -> ExtractedValue | None:
    """The row's value for one (basis, period label), whatever date its key carries."""
    return next((v for v in li.values.values()
                 if v.basis == basis and v.period_label == label), None)


def store_fact(li: LineItem, ev: ExtractedValue, dims: tuple[str, ...] = (), *,
               log=None, where: str = "") -> None:
    """Store a fact on a row, keeping two facts apart when the rulebook says they are distinct.

    ``LineItem.values`` is keyed by (basis, period_end, period_label), which cannot express a
    difference in currency or scale — so a second fact differing only there used to REPLACE the
    first in silence, which is the duplicate-collapse ``column_guard`` forbids. It is kept under a
    distinguished period_label instead.

    And when two facts agree on every declared dimension they really are one fact read twice, so
    the FIRST is kept: a printed figure is not improved by a second reading of the same column,
    and overwriting it means the row silently reports whichever cell the geometry happened to
    visit last. Either way the collision is logged rather than hidden.

    A SLOT IS ITS BASIS AND LABEL. The key also carries the heading's printed date
    (``period_end``), and a figure read under no column has none — so the collision is looked up
    by basis and label, or a second "current" would sit beside the first under a different key.
    """
    existing = _slot_value(li, ev.basis, ev.period_label)
    if existing is None:
        li.set_value(ev)
        return
    if not dims or _fact_identity(existing, dims) == _fact_identity(ev, dims):
        if log:
            log(f"extract:{where}duplicate_fact_dropped({ev.basis.value}/{ev.period_label})")
        return
    base = ev.period_label or "col"
    label, n = f"{base}#2", 2
    while _slot_value(li, ev.basis, label) is not None:
        n += 1
        label = f"{base}#{n}"
    li.set_value(ev.model_copy(update={"period_label": label}))
    if log:
        log(f"extract:{where}distinct_fact({ev.basis.value}/{label})")


# ── Matrix statements (consolidated statement of changes in equity) ──────────────────────
#
# A matrix face has one value column per equity COMPONENT, captioned by a bilingual header band
# ("Share" / "premium" / "account" / "股份" / "溢價賬" stacked over the column). Detection is
# geometric so a mis-classified page still parses: ≥5 value columns on ≥3 rows is a layout no
# two-column comparative produces (four columns is the maximum there — 2 bases × 2 periods).
_MATRIX_MIN_COLS = 5
_MATRIX_MIN_ROWS = 3
# Value cells are RIGHT-aligned in a printed statement, so a column's right edge is its stable
# anchor (a cell's centre drifts with the width of the number in it). Distinct from `_COL_TOL`,
# which is the comparative path's CENTRE tolerance: one name per meaning, or the file's last
# definition governs both paths and the other constant is dead.
_MATRIX_COL_TOL = 0.012
# Footnote markers hang off reserve columns ("(3,596,236)*", "–*"). Left in place the token
# simply fails to parse and the column silently loses its value.
_FOOTMARK = re.compile(r"[*†#‡]+$")
_NIL_CELL = re.compile(r"^[-–—−]$")
# Header tokens that caption the units or the note reference for a column, not the component.
_UNITS_TOKEN = re.compile(r"[’'`]0{3}|千元|百萬元|億元|亿元|thousands?|millions?|billions?|"
                          r"lakhs?|crores?", re.IGNORECASE)
_NOTE_TOKEN = re.compile(r"note|附註|附注", re.IGNORECASE)


def _xc(w: Word) -> float:
    return (w.bbox.x0 + w.bbox.x1) / 2


def _median(xs: list[float]) -> float:
    return statistics.median(xs) if xs else 0.0


def _line_tol(words: list[Word]) -> float:
    """Row-clustering tolerance for a matrix, derived from the page's own line height.

    The default tolerance is deliberately generous so a slightly skewed scan still groups; in a
    matrix that generosity merges *adjacent* movement lines, which interleaves two captions and
    shifts every figure onto the wrong row. Half a line height keeps the lines apart.
    """
    hs = [w.bbox.y1 - w.bbox.y0 for w in words]
    return max(0.45 * _median(hs), 0.001)


def _nil_row(label_words: list[Word]) -> bool:
    """Whether a figure-less line ends in a nil dash per column: a ROW whose every figure is nil.

    f1 note 10 prints "Trade receivables considered good - Secured  -  -" and an ageing schedule
    whose dispute rows read "-" in all seven buckets. `_scan_row` takes a dash for a caption word,
    so the line looked label-only — a wrapped caption's first line — and was folded into the caption
    of the row beneath it: "Trade receivables considered good - Secured - - Trade receivables
    considered good - Unsecured". Two dashes in a row end no caption.
    """
    trailing = 0
    for w in reversed(label_words):
        text = _cell_text(w.text)
        # A 10-K prints its dollar sign before a nil cell as before a figure: Welltower 2024's
        # "Unsecured credit facility and commercial paper  $ —  $ —" was read as a caption's first
        # line and folded onto "Senior unsecured notes 13,162,102", which then matched nothing.
        if text == "$" and trailing and _US_10K_ROWS.get():
            continue
        if not _NIL_CELL.match(text):
            break
        trailing += 1
    return trailing >= 2


def _cell_text(t: str) -> str:
    return _FOOTMARK.sub("", t.strip())


def _matrix_cells(row: list[Word], fmt=None) -> list[Word]:
    """The value-shaped tokens of a row. A nil dash counts: it carries no amount but it does
    mark a column position, which is what the column geometry is derived from."""
    out: list[Word] = []
    for i, w in enumerate(row):
        t = _cell_text(w.text)
        if _NIL_CELL.match(t) and _dash_inside_a_caption(row, i):
            continue
        if _NIL_CELL.match(t) or _num(t, fmt) is not None:
            out.append(w)
    return out


def _dash_inside_a_caption(row: list[Word], i: int) -> bool:
    """Whether the dash at ``row[i]`` joins two words of a caption rather than standing in a column.

    f1 note 22's ageing schedule captions its dispute rows "(iii) Disputed dues - MSME", and read
    as a nil cell that dash made a column of its own in the label area (it is on two rows of five,
    enough support). The first real bucket then started there, so "MSME" and "Others" fell right of
    the label column's edge and the rows reached the model captioned "(i)" and "(ii)". A dash set
    tight between two Latin words, on both sides, is the caption's own punctuation.
    """
    if i == 0 or i + 1 >= len(row):
        return False
    before, after = row[i - 1], row[i + 1]
    return (_tight_after(before, row[i]) and _tight_after(row[i], after)
            and bool(re.search(r"[A-Za-z]{2,}", before.text))
            and bool(re.search(r"[A-Za-z]{2,}", after.text)))


# One end of a printed range: a year ("2027", "2060") or a rate ("0.80%", "5.70%").
_RANGE_END = re.compile(r"^(?:(?:19|20)\d{2}|\d{1,3}(?:\.\d+)?%)$")


def _ranges_read_as_cells(rows: list[list[Word]]) -> bool:
    """Whether a row prints a RANGE whose dash the matrix test counts as a nil cell: a dash set
    tight between two years or two rates ("2027 - 2060", "0.80% - 2.25%"). Alphabet's 2025 debt
    note prints three such rows, which is what made a terms table pass for a matrix."""
    for row in rows:
        for i in range(1, len(row) - 1):
            w = row[i]
            if (_NIL_CELL.match(_cell_text(w.text)) and _tight_after(row[i - 1], w)
                    and _tight_after(w, row[i + 1])
                    and _RANGE_END.match(row[i - 1].text.strip())
                    and _RANGE_END.match(row[i + 1].text.strip())):
                return True
    return False


def _strong_cells(cells: list[Word], fmt=None) -> int:
    """How many cells are a real amount or a nil dash — i.e. not a bare 1–2 digit integer.
    A footnote line that prints a figure one digit per glyph ("9 , 3 5 8 , 6 1 1 , 0 0 0",
    as bilingual filings do) lands digits in the value columns; requiring a majority of real
    amounts keeps that line out of the matrix."""
    return sum(1 for w in cells
               if _NIL_CELL.match(_cell_text(w.text))
               or _is_money_like(_cell_text(w.text), fmt))


def _widest_valued_row(rows: list[list[Word]], fmt=None) -> int:
    """The most value-shaped cells any ONE row of the page prints.

    :func:`_detect_matrix` asks a different question — it wants ``_MATRIX_MIN_ROWS`` rows this wide
    before it will believe in a grid, which is right for ESTABLISHING column geometry out of a
    page's own figures. This answers the narrower question a CONTINUATION page has to answer: is
    any row wider than a comparative could print? A comparative's widest row is four figures, two
    bases by two periods (which
    ``test_four_column_two_basis_statement_is_not_treated_as_a_matrix`` pins), so
    ``_MATRIX_MIN_COLS`` cells on a single row already say the page is a matrix.
    """
    best = 0
    for row in rows:
        cells = _matrix_cells(row, fmt)
        if cells and _strong_cells(cells, fmt) * 2 >= len(cells):
            best = max(best, len(cells))
    return best


@dataclass
class _Matrix:
    rows: list[list[Word]]
    bands: list[tuple[float, float]]     # (left, right) x-extent of each component column
    first_data: int                      # row index of the first movement row
    pitch: float                         # median column pitch, the scale for header heuristics


def _pitch(edges: list[float]) -> float:
    return _median([edges[i + 1] - edges[i] for i in range(len(edges) - 1)]) or 1.0


# A PRINTED AMOUNT, as distinct from a bare integer: it carries a thousands separator or a
# decimal point. `_is_money_like` asks only for digits, which a YEAR also is.
_AMOUNT_SHAPED = re.compile(
    r"^[(（]?\s*[-−–]?\s*\d{1,3}(?:[,，]\d{3})+(?:\.\d+)?\s*[)）]?$"
    r"|^[(（]?\s*[-−–]?\s*\d*\.\d+\s*[)）]?$")


def _amount_shaped(tokens: list[str]) -> bool:
    """Whether every member of an edge cluster is a FIGURE rather than a bare integer.

    The discriminator the trim below needs, and it is aimed at the trim's own named failure —
    "a date fragment in a label ('At 1 January 2022')". On China SCE 1966's senior-notes note
    (page index 220) EVERY caption ends in a year: "Senior Notes due in April 2024",
    "…due in 二零二三年四月到期 2023". That cluster is therefore supported by every data row and
    support alone cannot tell it from a column. A thousands separator or a decimal point is what
    a printed amount carries and a year does not.
    """
    toks = [t.strip() for t in tokens if t and t.strip()]
    return bool(toks) and all(_AMOUNT_SHAPED.match(t) for t in toks)


def _detect_matrix(rows: list[list[Word]], fmt=None) -> _Matrix | None:
    """Geometry of a matrix face, or None when the page is not one.

    Columns come from the value rows themselves (clustered right edges) rather than from the
    header, because the header is what we then have to *attribute* to them — deriving both from
    the header would let a missing caption invent a column.
    """
    data_idx: list[int] = []
    cells_by_row: dict[int, list[Word]] = {}
    for i, row in enumerate(rows):
        cells = _matrix_cells(row, fmt)
        if len(cells) >= _MATRIX_MIN_COLS and _strong_cells(cells, fmt) * 2 >= len(cells):
            data_idx.append(i)
            cells_by_row[i] = cells
    if len(data_idx) < _MATRIX_MIN_ROWS:
        return None

    groups: list[list[tuple[float, str]]] = []
    for e, t in sorted((w.bbox.x1, w.text) for i in data_idx for w in cells_by_row[i]):
        if groups and e - groups[-1][-1][0] <= _MATRIX_COL_TOL:
            groups[-1].append((e, t))
        else:
            groups.append([(e, t)])
    # A column of the matrix appears on most rows. A one-off cluster is a date fragment in a
    # label ("At 1 January 2022") or an inline note reference, not a column.
    min_support = max(2, (len(data_idx) + 2) // 3)
    kept = [(_median([e for e, _ in g]), len(g), _amount_shaped([t for _, t in g]))
            for g in groups if len(g) >= min_support]
    if len(kept) < _MATRIX_MIN_COLS:
        return None
    full = len(data_idx)

    def _is_a_component_column(cluster: tuple[float, int, bool]) -> bool:
        """Whether a cluster standing off on its own is a COLUMN all the same.

        THE TRIM IS CORRECT ON ITS OWN TERMS AND THE LAYOUT DEFEATS IT. A CAS equity statement
        prints 其他权益工具 as three sub-columns — 优先股 / 永续债 / 其他 — between 实收资本 and
        资本公积, and the parent-company statement uses none of them, so nothing clusters there.
        The gap from 实收资本 to 资本公积 is then genuinely wide: measured on 澜起科技 688008 page
        index 161, edges[1]-edges[0] = 0.2239 against 2.5 x pitch = 0.2193 — OVER THE LIMIT BY
        0.0048 OF PAGE WIDTH, about 3.4pt on A4 — so the real share-capital column was popped.
        `value_left` then fell to 0.4064 and the share-capital figure, drawn at x 0.1931-0.2679,
        was read as CAPTION TEXT: '一、上年年末余额 1,138,740,286.00',
        '（二）所有者投入 6,048,987.00' and three more, five figures that never became values. It
        also defeated the tail splice, because a caption carrying a number matches no vocabulary.

        TWO CONDITIONS, because either alone admits something. FULL SUPPORT — a figure on every
        data row — is what a component column has and a stray does not: measured across the
        corpus, every genuine stray this trim drops is PARTIAL (1966 page 266 at 4/7, 佳明 page
        115 at 5/14, pages 151 and 152 at 8/12, 688008 page 100 at 4/6), and the two clusters
        that should survive are 3/3 and 4/4. But support alone keeps a YEAR: 1966's senior-notes
        note prints one at the end of all ten of its captions — see `_amount_shaped`, which is
        the second condition.
        """
        _edge, support, amounts = cluster
        return support >= full and amounts

    while (len(kept) > _MATRIX_MIN_COLS
           and kept[1][0] - kept[0][0] > 2.5 * _pitch([e for e, _s, _a in kept])
           and not _is_a_component_column(kept[0])):
        kept.pop(0)
    while (len(kept) > _MATRIX_MIN_COLS
           and kept[-1][0] - kept[-2][0] > 2.5 * _pitch([e for e, _s, _a in kept])
           and not _is_a_component_column(kept[-1])):
        kept.pop()
    edges = [e for e, _s, _a in kept]
    pitch = _pitch(edges)
    bands = [(edges[0] - pitch if k == 0 else edges[k - 1], edges[k])
             for k in range(len(edges))]
    return _Matrix(rows=rows, bands=bands, first_data=data_idx[0], pitch=pitch)


def _band_of(w: Word, bands: list[tuple[float, float]]) -> int | None:
    """The component column this word sits in, by x-centre — the same banding idea
    ``_period_bands``/``_basis_bands`` use for periods and bases."""
    xc = _xc(w)
    for k, (left, right) in enumerate(bands):
        if left < xc <= right:
            return k
    return None


def _x_runs(row: list[Word], gap: float) -> list[list[Word]]:
    """Split a header row into horizontally contiguous phrases. A caption sits inside one
    column with clear air on both sides; a *spanner* ("Attributable to owners of the parent")
    is one tight phrase laid across several columns and must not be read as any of their names.
    """
    runs: list[list[Word]] = []
    for w in row:
        if runs and w.bbox.x0 - runs[-1][-1].bbox.x1 <= gap:
            runs[-1].append(w)
        else:
            runs.append([w])
    return runs


def _caption_words(row: list[Word], m: _Matrix) -> dict[int, list[Word]]:
    """The words of one header row that genuinely caption a single column, keyed by column."""
    out: dict[int, list[Word]] = {}
    # Word spacing scales with the column width, so the "clear air" that separates two captions
    # is measured against the pitch rather than a fixed fraction of the page.
    for run in _x_runs(row, max(0.004, 0.15 * m.pitch)):
        spanned = {b for b in (_band_of(w, m.bands) for w in run) if b is not None}
        if len(spanned) >= 2 and len(run) >= 3:      # a group spanner, not a column caption
            continue
        # A phrase that STARTS in the label column is a heading running out into the columns
        # ("(A) Property, plant and equipment" over f1 note 3), not the caption of one of them.
        if _xc(run[0]) <= m.bands[0][0]:
            continue
        for w in run:
            # Too wide to belong to one column. With some slack: a long caption word set in a
            # narrow schedule ("installations" under "Electrical", f1 note 3) overhangs its
            # column's left edge by a few characters and still captions that column alone.
            if w.bbox.x1 - w.bbox.x0 > 1.25 * m.pitch:
                continue
            if _UNITS_TOKEN.search(w.text) or _NOTE_TOKEN.search(w.text):
                continue
            # A GROUP HEADING printed as one word: 归属于母公司所有者权益 over a CAS equity
            # statement's parent columns is set compactly enough to pass the width test, and once
            # the band walks through the overlapping header lines it was read into whichever
            # column it is centred over (河钢's 减：库存股).
            if _GROUP_SPANNER.match(w.text.strip()):
                continue
            k = _band_of(w, m.bands)
            if k is not None:
                out.setdefault(k, []).append(w)
    return out


def _join_caption(parts: list[str]) -> str:
    """Join caption fragments, honouring the hyphen a printed column header wraps on
    ("Non-" / "controlling" / "interests" is one word plus two, not three) — and the Han line break,
    which is no word break: 减：库存 / 股 is 减：库存股, never "减：库存 股", which no alias matches."""
    text = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if text and not text.endswith("-") and not (_HAN.match(text[-1]) and _HAN.match(p[0])):
            text += " "
        text += p
    return text.strip()


def _x_stacks(words: list[Word], gap: float) -> list[list[Word]]:
    """Header words grouped by horizontal extent: words whose x-ranges overlap, or sit within
    ``gap`` of each other, are one stack — the lines of one heading. Printed order kept within."""
    order = sorted(range(len(words)), key=lambda i: words[i].bbox.x0)
    groups: list[list[int]] = []
    reach = None
    for i in order:
        w = words[i]
        if groups and w.bbox.x0 - reach <= gap:
            groups[-1].append(i)
            reach = max(reach, w.bbox.x1)
        else:
            groups.append([i])
            reach = w.bbox.x1
    return [[words[i] for i in sorted(g)] for g in groups]


_GROUP_SPANNER = re.compile(r"^(?:归属于|歸屬於|归属|歸屬)(?:母公司|本公司|本行)", re.I)
_BLOCK_YEAR = re.compile(r"^(?:(?:19|20)\d{2}\s*年?度?|年度)$")


def _stacked_below(cur: BBox, nxt: BBox) -> bool:
    """`_tight_below`, allowing the next line to OVERLAP this one by up to a full line — the way a
    header band centres each heading in its own cell. See `_matrix_column_names`."""
    gap = nxt.y0 - cur.y1
    line_h = max(cur.y1 - cur.y0, 1e-4)
    return -line_h < gap <= 0.6 * line_h


def _matrix_column_names(m: _Matrix) -> list[str] | None:
    """Name every component column from the header band, or None if that cannot be done.

    Returns None rather than a partial answer: a column we cannot name is a column whose figures
    we cannot attribute, and a made-up or duplicated name would silently merge two components.
    """
    per_row = [_caption_words(m.rows[i], m) for i in range(m.first_data)]
    # The header band is anchored by the rows that caption most columns at once (the last line
    # of the English captions, the Chinese line, the units line).
    anchor = [i for i, caps in enumerate(per_row)
              if len(caps) >= max(3, (len(m.bands) + 1) // 2)]
    if not anchor:
        return None
    start, end = min(anchor), max(anchor)
    # A three-line caption ("Share" / "premium" / "account") puts its first line ABOVE the row
    # that names every column, so extend upward through tightly spaced lines that caption
    # something — but no further, or the statement title and the group spanner join the names.
    #
    # A CAS EQUITY STATEMENT STACKS ITS HEADINGS OVER LINES THAT OVERLAP. Each heading is centred in
    # its own cell, so 减：库存 / 股, 其他综合 / 收益 and 少数股东权 / 益 start half a line above or
    # below their neighbours, and consecutive header "rows" overlap by most of a line — which
    # `_tight_below`'s half-line bound refuses. The walk stopped one line out from the anchor, and
    # 湖北能源's columns were named 股, 收益, 益 and 合计. Up to a full line of overlap is the same
    # text block (as in `_figures_beside`).
    while (start > 0 and per_row[start - 1]
           and _stacked_below(_row_box(m.rows[start - 1]), _row_box(m.rows[start]))):
        start -= 1
    # …and DOWNWARD through the lines the caption wraps on. An Ind AS PP&E schedule puts the first
    # word or two of every class on the line that names every column and the rest beneath it
    # ("Plant and" / "machinery", "Office" / "equipment" / "and" / "computers"), so a band read from
    # the anchor alone named the columns 'Plant and', 'Office', 'Freehold'. The walk stops at the
    # first line that captions nothing — the group label ("Gross carrying amount") sits in the label
    # column, not under a component — and never reaches the first movement row.
    while (end + 1 < m.first_data and per_row[end + 1]
           and _stacked_below(_row_box(m.rows[end]), _row_box(m.rows[end + 1]))):
        end += 1

    names: list[str] = []
    for k in range(len(m.bands)):
        words = [w for i in range(start, end + 1) for w in per_row[i].get(k, [])]
        # A HEADING OVER A COLUMN NO FIGURE FILLS IS NOT THIS COLUMN'S. A column's band runs left to
        # the figures of the column before it, so where the statement prints columns the filing
        # leaves empty — a CAS 其他权益工具 / 优先股 / 永续债 / 其他, a 一般风险准备 — their headings
        # sit inside the next band and were read into its name: 湖北能源's capital reserve column
        # came out "其 资本公积 先 续 他 股 债" and its retained profits "风险 未分配利润 准备". A
        # heading belongs to the column whose figures it stands over, so in a band wider than the
        # columns' pitch only the words within a pitch of its figures' right edge name it. A column
        # left with nothing keeps what it had: an unnamed column refuses the whole matrix.
        left, right = m.bands[k]
        if right - left > 1.25 * m.pitch:
            own = [w for w in words if _xc(w) > right - m.pitch]
            words = own or words
        # …AND WHERE THE BAND'S HEADING WORDS STAND IN SEPARATE STACKS, the one over the figures.
        # An empty column's heading in a narrow cell is printed a character a line — 专 / 项 / 储 /
        # 备 — beside the next column's 盈余公积, inside its band, and the two read interleaved:
        # "专项储盈余公积备" on 688008, "其他专综项盈余公积合储收备益" on 600990. Words whose x-extents
        # touch are one stack (the lines of one heading overlap; the words of one English line are
        # a space apart); the stack centred nearest the figures — set against the band's right
        # edge — names the column.
        stacks = _x_stacks(words, gap=0.15 * m.pitch)
        if len(stacks) > 1:
            target = right - 0.4 * m.pitch
            words = min(stacks, key=lambda st: abs(
                (min(w.bbox.x0 for w in st) + max(w.bbox.x1 for w in st)) / 2 - target))
        # …and a year over the columns titles the block, not one column: "2024 年度" is printed
        # over the middle of a CAS equity statement and was read into 其他综合收益's name.
        words = [w for w in words if not _BLOCK_YEAR.match(w.text.strip())] or words
        # THE UNITS LINE IS NOT A HEADING: 600990 prints "单位：元 币种：人民币" directly over its
        # 固定资产情况 header, and its columns came out "单位：元 其他设备" and "币种：人民币 合计".
        words = [w for w in words if not _HEADING_UNIT.match(w.text.strip())] or words
        latin = [w.text for w in words if re.search(r"[A-Za-z]", w.text)]
        # Prefer the English caption as the key; a Chinese-only filing keeps its own wording.
        name = _join_caption(latin) or _join_caption([w.text for w in words])
        if not name:
            return None
        names.append(name)
    return names if len(set(names)) == len(names) else None


def _heads_indented_block(words: list[Word]) -> bool:
    """A caption that HEADS the indented rows beneath it rather than wrapping into the next
    valued row — "Other comprehensive income/(loss) for the year:" and its CJK twin ending in
    the fullwidth colon. Gluing such a caption onto the first row below it corrupts that label.
    """
    if _looks_like_header(words):
        return True
    return " ".join(w.text for w in words).strip().endswith(("：", "﹕"))


def _matrix_basis(words: list[Word], page_scope: str | None = None) -> Basis:
    """One basis for the whole matrix. Its columns are components, so the Consolidated/Standalone
    banding used for comparatives would read them as bases and split the row apart.

    ``page_scope`` — the page classifier's verdict on WHOSE statement the page is — decides it when
    there is one, for the same reason it does in :func:`build_line_items` and one more besides: a
    matrix has no basis header band to outrank it, and its own words are the WORST evidence
    available. The word scan below only ever sees the component captions and the movement rows,
    which name no entity at all; on a sideways page it does not even see the title, because the
    title is printed upright and dropped as chrome. A statement of changes in equity printed past
    the notes for the Company alone — which is what the reserve note of an HKEX filing is — carries
    nothing for the scan to catch, so without the page's scope it defaulted to CONSOLIDATED and the
    Company's reserves were served as the Group's.
    """
    if page_scope in _PAGE_SCOPE_BASIS:
        return _PAGE_SCOPE_BASIS[page_scope]
    text = " ".join(w.text for w in words)
    if _STANDALONE.search(text) and not _CONSOL.search(text):
        return Basis.STANDALONE
    return Basis.CONSOLIDATED


def _is_matrix_noise(label: str, row_text: str, vals: list) -> bool:
    """A running header / page footer / statement title whose stray year landed in a value column.

    Deliberately laxer than ``_is_noise_row`` in one respect: a period-only label is *not* noise
    here, because "At 1 January 2023" / "於二零二三年一月一日" IS the opening-balance movement
    row. Chrome is recognised instead from the whole printed line — the page footer's company
    name sits in the label column while its "Annual Report 2023" sits over the value columns.
    """
    if _RUNNING_HDR.search(row_text):
        return True
    if not vals or not all(_is_date_ish(v) for v in vals):
        return False
    return bool(_HDR_LABEL.search(label)) or _is_period_only_label(label)


def _matrix_items(m: _Matrix, names: list[str], *, page_index: int, document_id: str | None,
                  source_kind: str, ordinal_start: int, fmt=None,
                  unit_ctx: UnitContext | None = None, dims: tuple[str, ...] = (),
                  log=None, page_scope: str | None = None,
                  on_face: bool = True) -> tuple[list[LineItem], int]:
    """One LineItem per MOVEMENT ROW, its values keyed by component-column name.

    Why one item per row rather than one per cell: ``LineItem.values`` is already a dict keyed by
    ``ValueKey(basis, period_end, period_label)``, so a single row holds as many named values as
    it has columns, and ``_serialize_rows`` ships ``period_label`` + ``period_display`` per value
    — the API and the statement view therefore render named component columns with no change
    downstream (``excel_extract`` already puts real column-header text in ``period_label``).
    One item per cell would multiply a 14-column statement into ~200 rows, destroy the row
    ordering the statement view relies on, and flood mapping with duplicate labels.

    The positional "current"/"prior" keys are deliberately NOT used: a component is not a period,
    and labelling it so would feed equity components into period-over-period arithmetic.
    """
    items: list[LineItem] = []
    ordinal = ordinal_start
    basis = _matrix_basis([w for row in m.rows for w in row], page_scope)
    value_left = m.bands[0][0]
    pending: list[Word] = []                 # label lines waiting for the row that has figures
    tail: BBox | None = None                 # box of the LAST pending line, for the wrap test
    spliced: set[int] = set()                # rows already consumed as a caption's TAIL
    # THE BLOCK OF THE MOVEMENT SCHEDULE the rows are in — "Gross carrying amount", "Accumulated
    # depreciation" — sent as their group and not joined into the first row's caption: see
    # `_heads_a_movement_block`. The heading over the first block is printed above the first
    # movement row, so it is read from there.
    block = ""
    if m.first_data > 0:
        above = [w for w in m.rows[m.first_data - 1] if _xc(w) <= value_left]
        first = [w for w in m.rows[m.first_data] if _xc(w) <= value_left]
        if above and not _matrix_cells(m.rows[m.first_data - 1], fmt) \
                and _heads_a_movement_block(above, first):
            block = _join_words(above)
        elif (above and not first and not _matrix_cells(m.rows[m.first_data - 1], fmt)
              and _opens_its_own_line(above)):
            # THE FIRST MOVEMENT'S CAPTION, printed above its figures: "1.期初余" over a figure
            # line that carries no caption of its own (see `_figures_beside`).
            pending, tail = list(above), _row_box(above)
    for i in range(m.first_data, len(m.rows)):
        if i in spliced:
            continue
        row = m.rows[i]
        label_words = [w for w in row if _xc(w) <= value_left]
        cells = [w for w in _matrix_cells(row, fmt) if _band_of(w, m.bands) is not None]
        if (not cells and label_words and i + 1 < len(m.rows)
                and _heads_a_movement_block(label_words,
                                            [w for w in m.rows[i + 1] if _xc(w) <= value_left])):
            block, pending, tail = _join_words(label_words), [], None
            continue

        # A movement in equity always touches at least its component and a total column, so a
        # lone figure on a line is chrome (a page footer's year), not a row of the matrix.
        if len(cells) < 2 or _strong_cells(cells, fmt) * 2 < len(cells):
            # No amounts on this line. Either the first line of a wrapped movement caption, or
            # a footnote whose glyph-split digits fell in the columns (cells but no amounts).
            if cells or not label_words:
                pending, tail = [], None
                continue
            box = _row_box(label_words)
            # Only vertical adjacency is required: the label column of a matrix holds nothing
            # else, and a bilingual continuation line is indented to sit under the *Chinese*
            # caption ("十二月三十一日" beneath "於二零二三年"), so the left-edge test
            # ``_wrap_adjacent`` applies to a two-column face would reject a genuine wrap.
            if tail is not None and not _tight_below(tail, box):
                pending = []                       # not a continuation, a new block
            # A COMPLETE CAPTION IS A MOVEMENT ROW, not the head of a wrap — the same question the
            # two-column path answers with `known`/`_CAS_FACE_CAPTIONS`, and this path was not
            # asking it at all. A mainland equity statement has the narrowest caption column on
            # the face (a dozen value columns share the page) and prints its statutory layout
            # whether the filer used it or not, so runs of valueless captions stack up and folded
            # forward together: 688008 produced
            # 加：会计政策变更前期差错更正其他二、本年期初余额 holding 1,138,740,286.00 and
            # 普通股2．其他权益工具持有者投入资本3．股份支付计入所有者权益的金额 — three captions per row.
            #
            # Read without the rulebook's pipeline or its aliases, because neither is threaded
            # this far; `_is_known_caption` still tests `_CAS_FACE_CAPTIONS` and still strips the
            # 加：/减：/其中： prefix a CAS caption carries, which is what these rows need.
            if _is_known_caption(label_words, (), frozenset()):
                pending, tail = [], None
                continue
            if _opens_its_own_line(label_words):
                # ITS ENUMERATION SAYS IT STARTS A CAPTION, so it cannot continue the one pending
                # above it — but it is still the head of ITS OWN row, whose figures are printed on
                # the line below. Dropped instead of kept, 688008's
                # 三、本期增减变动金额（减少以“－”号填列） lost its first line and the figures were
                # captioned 金额（减少以.
                pending, tail = list(label_words), box
                continue
            pending, tail = pending + label_words, box
            if _heads_indented_block(pending):
                pending, tail = [], None
            continue

        if tail is not None and not (_tight_below(tail, _row_box(label_words or row))
                                     or (not label_words and _figures_beside(tail, _row_box(row)))):
            pending = []
        # A ROW THAT OPENS ITS OWN LINE DOES NOT INHERIT THE FRAGMENT ABOVE IT — the veto the
        # label-only branch above already applies, which this branch was missing entirely. So a row
        # that HAS figures and announces itself with 二、/（一）/1． still took whatever was pending:
        # 688008 published 其他二、本年期初余额, 号填列） （一）综合收益总 and 额（二）所有者投入.
        if pending and _opens_its_own_line(label_words):
            pending = []
        # …AND ITS OWN TAIL IS PRINTED BELOW ITS FIGURES. The caption column of a mainland equity
        # statement is the narrowest on the face — a dozen value columns share the page — so a
        # caption is drawn over THREE lines with the figures on the middle one:
        #
        #     （一）综合收益总    66,341,399.44   1,411,778,923.59   …
        #     额
        #
        # Taken by look-ahead rather than amended onto the emitted row, so the caption is whole
        # before the LineItem and its provenance snippets are built.
        label_words, pending, tail = pending + label_words, [], None
        # ASKED OF THE CAPTION SO FAR, not of this row's own words. A three-line caption sets its
        # figures on the MIDDLE line, so the row that has them may carry no label at all and hold
        # its head entirely in `pending` — 688008's 3．股份支付计入所 / 有者权益的金额 on the parent
        # statement is drawn that way. Gated on the row's own label instead, that row never reached
        # its tail.
        nxt = m.rows[i + 1] if i + 1 < len(m.rows) else None
        if label_words and nxt is not None:
            nxt_label = [w for w in nxt if _xc(w) <= value_left]
            # NEVER A ROW THAT HAS FIGURES OF ITS OWN: consuming one would delete a movement.
            nxt_cells = [w for w in _matrix_cells(nxt, fmt) if _band_of(w, m.bands) is not None]
            if (nxt_label and not nxt_cells
                    and _tight_below(_row_box(label_words), _row_box(nxt_label))
                    and (_looks_like_wrapped_tail(_join_words(nxt_label))
                         or _completes_the_matrix_caption(label_words, nxt_label))):
                label_words = label_words + nxt_label
                spliced.add(i + 1)
        label = _join_words(_regroup_scripts(label_words))
        if not label:
            continue
        vals = [d for d in (_num(_cell_text(w.text), fmt) for w in cells) if d is not None]
        if _is_matrix_noise(label, " ".join(w.text for w in row), vals):
            continue

        # No section_hint, deliberately. A statement of changes in equity has no section banners on
        # its ROW axis — its rows are movements and its sections are the component COLUMNS — and the
        # rulebook declares no equity-statement concepts or section scopes for one to be compared
        # against. A sticky banner here would be a mechanism with nothing to gate.
        li = LineItem(source_label=label, ordinal=ordinal, role=LineRole.LINE,
                      group_hint=block, source=ValueSource.MACHINE)
        label_bbox = _union([w.source_bbox for w in label_words])
        for cw in cells:
            # A nil dash is printed for "no movement"; it is not a figure, so no value is
            # emitted for it — the same reason the two-column path never invents a zero.
            dec = _num(_cell_text(cw.text), fmt)
            if dec is None:
                continue
            k = _band_of(cw, m.bands)
            prov = Provenance(
                # source_bbox, not the reading-space box: a sideways page is reconstructed in
                # reading space but RENDERED as drawn, so the viewer's highlight has to be given
                # the box on the page. (The two are the same box on an upright page.)
                document_id=document_id, page_index=page_index, bbox=cw.source_bbox,
                value_bbox=cw.source_bbox, label_bbox=label_bbox, text_snippet=label,
                source_kind=source_kind, producer=f"extract:{source_kind}@0.1.0",
            )
            store_fact(li, ExtractedValue(
                value_raw=dec, value=dec, basis=basis,
                # The component name is both the key and the column header shown in the UI.
                period_label=names[k], period_display=names[k],
                # Which column it is, left to right as printed. Kept because the printed order
                # cannot be recovered from the page box once that box is page-space: on a sideways
                # page the columns advance down the page's y, not across its x.
                column_index=k,
                unit_ctx=unit_ctx or UnitContext(), provenance=prov,
            ), dims, log=log, where=f"page={page_index}:matrix:")
        if li.values:
            # A BALANCE ROW, MARKED FOR THE TRANSPOSE. Everything above files a movement's figures
            # under the COMPONENT columns they were printed in, which is the only honest reading of
            # a matrix and is unreachable by anything asking for a period. The opening and closing
            # BALANCE rows are the exception worth naming: each one restates the equity section of
            # a balance sheet, so its cells are a period's figures for a set of concepts — and
            # `services.equity_matrix` turns them round, one row per component, once every page of
            # the document has been read. Marked and not transposed here because THIS function sees
            # ONE PAGE: China SCE prints a page per year, so the latest balance on page 106 is the
            # PRIOR year's close and only the whole document says so.
            #
            # TWO CONDITIONS, because either alone has a real counter-example on this corpus. A
            # FULL DATE, month and day included: "2021 final dividend" parses to the year 2021 and
            # is a movement. AND A ROW SPANNING MOST OF THE COLUMNS: a balance touches every
            # component a filing has (13 of 13 on SCE, 8 of 9 on 佳明), where the widest movement
            # touches 6 and 5 — and a movement that happened to carry a date would still be
            # refused by this.
            when = _period_date(label)
            if (when and when[1] and when[2]
                    and len(li.values) * 3 >= len(m.bands) * 2):
                li.confidence.flags.append(
                    f"{EQUITY_BALANCE_FLAG}:{when[0]:04d}-{when[1]:02d}-{when[2]:02d}")
            items.append(li)
            ordinal += 1
        elif (not on_face and cells
              and all(_NIL_CELL.match(_cell_text(w.text)) for w in cells)):
            # A NOTE ROW PRINTED NIL IN EVERY COLUMN is still a printed row — see `NIL_ROW_FLAG`.
            li.confidence.flags.append(NIL_ROW_FLAG)
            items.append(li)
            ordinal += 1
    return items, ordinal


# A SUB-TABLE'S OWN HEADING: "(B) Capital work-in-progress", "(ii) Movement in …", "4A. …" — an
# enumerator and a short capitalised title on a line with no figures.
# …AND A MAINLAND ONE: "（4） 以净额列报现金流量的说明", "79、现金流量表补充资料". 000685 prints its
# financing-liability movement (six columns wide) and, beneath it on the same page, note 七、79's
# indirect reconciliation; with only Latin headings recognised the matrix ran to the foot of the
# page and the reconciliation's rows — 固定资产折旧 among them — were lost.
_SUB_TABLE_HEADING = re.compile(r"^\s*(?:(?:[(（](?:[A-Za-z]|[ivx]{1,4}|\d{1,2})[)）]|\d{1,2}[A-Za-z]?[.)])"
                                r"\s+[A-Z]"
                                r"|(?:[(（]\d{1,2}[)）]|\d{1,3}[、.．])\s*[\u4e00-\u9fff])")


def _sub_table_cut(m: _Matrix, fmt=None) -> int | None:
    """The row at which a SECOND table printed under the matrix begins, or None.

    f1 note 3 prints (A) its PP&E schedule, eight classes wide, and beneath it (B) the capital
    work-in-progress movement, two years wide, and its ageing. The matrix ran to the foot of the
    page, so the CWIP figures fell in its right-hand bands and went out keyed 'Vehicles' / 'Total'
    for 2025 / 2024. The cut is the first enumerated sub-heading BELOW the matrix's last full-width
    row (figures in two thirds of its columns — the CWIP ageing's five do not make it one), so a banner inside the matrix (an equity statement's year banner) never ends it; a long
    line is a footnote that happens to open with "(a)", not a heading.
    """
    wide = [i for i in range(m.first_data, len(m.rows))
            if sum(1 for w in _matrix_cells(m.rows[i], fmt)
                   if _band_of(w, m.bands) is not None) * 3 >= len(m.bands) * 2]
    if not wide:
        return None
    for i in range(wide[-1] + 1, len(m.rows)):
        row = m.rows[i]
        if _matrix_cells(row, fmt):
            continue
        text = " ".join(w.text for w in row)
        if _SUB_TABLE_HEADING.match(text) and len(text.split()) <= 8:
            return i
    return None


def _maybe_matrix(words: list[Word], *, statement: str | None,
                  fmt=None, page_fold=DETECT_FOLD) -> tuple[_Matrix | None, list[str] | None]:
    """Matrix geometry + column names for a matrix page, else (None, None).

    Skips the (re-)grouping entirely for pages that cannot be a matrix, so the two-column
    reconstruction of every other statement face costs exactly what it did before.
    """
    if statement != "changes_in_equity":
        numeric = sum(1 for w in words if _num(_cell_text(w.text), fmt) is not None
                      or _NIL_CELL.match(_cell_text(w.text)))
        if numeric < _MATRIX_MIN_COLS * _MATRIX_MIN_ROWS:
            return None, None
    m = _detect_matrix(_group_rows(words, _line_tol(words), fold=page_fold), fmt)
    if m is None:
        return None, None
    return m, _matrix_column_names(m)


# How far a figure's RIGHT EDGE may sit from a column's, as a fraction of page width, and still be
# the same column. Financial columns are right-aligned, so the right edge is the stable one — the
# left edge moves with every digit.
#
# THE THIRD SAME-COLUMN TOLERANCE IN THIS FILE, and named separately on purpose, because it answers
# a different question from the other two. `_COL_TOL` is the comparative path's CENTRE tolerance;
# `_MATRIX_COL_TOL` (0.012) is the matrix path's right-edge tolerance, for clustering the cells of a
# grid whose columns are already known to exist. This one asks whether ONE figure belongs to a
# column established by two or three rows above it, with no grid to fall back on, so it is
# deliberately looser: 0.02 of an A4 width is about 12pt — wider than the drift between two
# right-aligned numbers, and far narrower than the gap between two period columns of a statement
# (the measured filing's are 0.08 apart). One name per meaning, as `_MATRIX_COL_TOL`'s own comment
# insists; tuning one of the three says nothing about the others.
_COLUMN_EDGE_SLACK = 0.02

# How far inboard of its heading a row must start to be INSIDE that heading's block, as a fraction
# of page width. A block's details are indented; a row set flush with the caption has left it. The
# measured filing indents by 12pt against an A4 width, so ~0.02 — this is half of that, small enough
# that a filing indenting less still parses and large enough that sub-pixel drift on a row that is
# genuinely flush does not read as an indent.
_INDENT_MIN = 0.01
# Where a movement schedule's block heading is placed on the open-headings stack: left of every
# printed row, right of a table's title (``-inf``). See `build_line_items`' ``block_heads``.
_BLOCK_HEAD_X0 = -1e9


# A 其中 ("OF WHICH") BREAKDOWN ON A STATEMENT FACE, BEYOND ITS FIRST LINE.
#
# A mainland face itemises a line with 其中：, and only the FIRST line of the breakdown carries the
# marker. The rest are set under it, aligned to the caption after 其中：
#
#     其他权益工具                        7,001,608,333.33
#       其中：优先股
#             永续债                     7,001,608,333.33
#     资本公积                           21,990,801,392.04
#
# The amount on 永续债 is ALREADY INSIDE 其他权益工具 — the row is a breakdown of the row above it,
# not a line of its own. `stages/residual` refuses a breakdown by its caption (`_OF_WHICH`), and the
# caption here is a bare 永续债: the 其中：优先股 line above it printed no figure and never became a
# row, so nothing downstream could tell. MEASURED ON 000709 (河钢股份): 永续债 7,001,608,333.33 was
# swept into the equity residual (`bs_equity__other_reserves`) BESIDE 其他权益工具 on
# `bs_equity__other_equity`, both sheets, so the published Equity & Reserves counted the perpetual
# bonds twice: 29,744,807,996.29 where the template's own definition gives 22,743,199,662.96. The
# same shape put 应收股利 (230,806,800.00 consolidated, 794,688,800.00 parent) into other current
# assets beside the 其他应收款 that contains it, and 应付股利 23,255,582.94 into other current
# liabilities beside its 其他应付款; 688008's parent sheet 应收股利 40,000,000.00 the same way.
#
# WHY GEOMETRY HERE, when `_completes_the_caption_above` refuses an indent rule. That rule asks
# whether a fragment is the TAIL of a caption, and the indent of a tail says nothing. This asks
# something narrower that the indent DOES answer: having seen a 其中： line, is the next line still
# inside that breakdown? A breakdown's further lines are aligned to the caption after the marker —
# measured on all three mainland filings, 3 characters inboard of the 其中： line's own start — and the
# line that ends it returns to the parent's margin. The edge is taken from the 其中： line ITSELF, so
# a filing that sets 其中： flush with its parent (688008) and one that indents it a character
# (000709) are read the same way, and a 加： line one character in (688008's 加：其他收益, under the
# 其中：营业成本 breakdown of 营业总成本) is correctly outside it. The edge is the marker's own width
# and not something looser on purpose: 688008 sets its 加： group's further lines two characters in
# (投资收益 under 加：其他收益), so a looser edge would read a 加： sibling as a breakdown. The cost is
# that a breakdown set narrower than its marker is not recognised — measured once, 688008's
# cash-composition note (p227: 可随时用于支付的银行存款 two characters in under 其中：库存现金), whose
# parent 一、现金 is a spine line and keeps its components either way.
#
# RECORDED, NOT ACTED ON. The row keeps its caption, its figures and its mapping; `parent_id` names
# the row it is a breakdown of, and the reader that would add the two together — the residual sweep —
# decides what that means. A concept may still map a breakdown line by its caption (利息收入 under
# 财务费用 is `is_pl__interest_income`), exactly as for a 其中：-captioned one.
#
# MAINLAND ONLY. An HKEX face writes "of which", and an English caption's character widths say
# nothing about where the caption after "of which:" begins.
_BREAKDOWN_LINE = re.compile(r"^\W*(?:其中|內中|内中)\s*[:：]")


@dataclass
class _Breakdown:
    """An open 其中 breakdown: the row it breaks down, and where its lines are set."""
    parent: LineItem
    line_x0: float      # where the 其中： line itself starts
    body_x0: float      # where the caption after 其中： starts — the edge its further lines share
    # The breakdown's lines summed so far, per (basis, period) — see `_fits_the_breakdown`.
    used: dict = field(default_factory=dict)


def _breakdown_body_x0(label_words: list[Word]) -> float | None:
    """Where the caption after 其中： starts on this line, or None if the line does not open one.

    The marker may be a word of its own ("其中：" "优先股") or the head of one ("其中：优先股"); a run
    of CJK carries no spaces, so the second is the usual case and the edge is interpolated by the
    word's own character width. A bare "其中：" line gives the end of the marker.
    """
    consumed = ""
    for i, w in enumerate(label_words):
        text = w.text or ""
        m = _BREAKDOWN_LINE.match(consumed + text)
        if m is None:
            consumed += text
            if len(consumed) > 8:           # the marker is at the head of the line or nowhere
                return None
            continue
        cut = m.end() - len(consumed)        # how much of THIS word the marker takes
        if cut >= len(text):
            nxt = label_words[i + 1] if i + 1 < len(label_words) else None
            return nxt.bbox.x0 if nxt is not None else w.bbox.x1
        return w.bbox.x0 + (w.bbox.x1 - w.bbox.x0) * cut / max(len(text), 1)
    return None


def _fits_the_breakdown(open_breakdowns: list[_Breakdown], li: LineItem) -> bool:
    """Whether this row's figures still fit inside the 其中 breakdown it was read into.

    THE ARITHMETIC BOUND ON THE INDENT. An "of which" itemises PART of its parent, so its lines
    together never exceed it in any column. The running total is kept on the breakdown; a row that
    would take it past the parent's figure is not one of its lines.
    """
    if not open_breakdowns:
        return True
    bd = open_breakdowns[-1]
    parent_by_slot = {(ev.basis, ev.period_label): abs(ev.value) for ev in bd.parent.values.values()
                      if ev.value is not None}
    used = bd.used
    for ev in li.values.values():
        if ev.value is None:
            continue
        slot = (ev.basis, ev.period_label)
        cap = parent_by_slot.get(slot)
        if cap is None:
            continue
        if used.get(slot, 0) + abs(ev.value) > cap * Decimal("1.0005") + 1:
            return False
    for ev in li.values.values():
        if ev.value is not None:
            slot = (ev.basis, ev.period_label)
            used[slot] = used.get(slot, 0) + abs(ev.value)
    return True


def _breakdown_parent(open_breakdowns: list[_Breakdown], label_words: list[Word], label: str,
                      above: LineItem | None, *, has_figures: bool = True) -> LineItem | None:
    """The row this printed line is a 其中 breakdown of, if any — and the bookkeeping for that.

    ``open_breakdowns`` is the stack of breakdowns still open on this page, innermost last (财务费用's
    其中：利息费用 is opened inside 营业总成本's 其中：营业成本), and is updated in place. ``above`` is the
    row emitted for the line DIRECTLY above this one, or None when that line produced no row — a
    其中： line under a caption with no figure has nothing to be a breakdown of.
    """
    if not label_words:
        return None
    # WHERE THE CAPTION STARTS IS ITS FIRST LINE. A wrapped caption's later lines are set back at
    # the margin (see `_HANG_MIN`), so the edge of the whole caption is the margin: once 600990's
    # 以摊余成本计量的金融 / 资产终止确认收益 was read as one caption, its edge was the tail's and it
    # left the breakdown it is printed in, and its -1,300,261.11 was swept a second time.
    top = min(w.bbox.y0 for w in label_words)
    height = max(w.bbox.y1 - w.bbox.y0 for w in label_words)
    x0 = min(w.bbox.x0 for w in label_words if w.bbox.y0 <= top + 0.5 * height)
    # A line set outboard of the innermost breakdown's captions has left that breakdown — if it
    # prints a figure. A FIGURE-LESS LINE CLOSES NOTHING: it becomes no row, and on a face it is
    # most often the wrapped tail of the caption above, which a filing sets back at the margin.
    # 600990 prints 其中：对联营企业和合营企业 / 的投资收益 over two lines, the tail at the statement's
    # margin, and the tail closed the breakdown before its second line, 以摊余成本计量的金融资产终止
    # 确认收益 -1,300,261.11, was read. A line that prints figures at the margin still ends it.
    closed: _Breakdown | None = None
    while (open_breakdowns and (has_figures or _BREAKDOWN_LINE.match(label))
           and x0 < open_breakdowns[-1].body_x0 - _INDENT_MIN):
        closed = open_breakdowns.pop()
    if _BREAKDOWN_LINE.match(label):
        body = _breakdown_body_x0(label_words)
        # A SECOND 其中： line at the first one's margin continues the same breakdown; any other
        # 其中： line breaks down the row printed directly above it.
        parent = (closed.parent if closed is not None
                  and abs(x0 - closed.line_x0) <= _INDENT_MIN else above)
        if parent is None or body is None:
            return None
        open_breakdowns.append(_Breakdown(parent=parent, line_x0=x0, body_x0=body))
        return parent
    return open_breakdowns[-1].parent if open_breakdowns else None


# AN AGEING BUCKET'S OWN NUMBERS. "Less than 6 months", "6 months - 1 year", "1-2 years", "More than
# 3 years": the digits are part of the label, and the header line that prints them carries nothing
# else a number could be.
_BUCKET_NUMBER = re.compile(r"^\d{1,2}(?:\s*[-–]\s*\d{1,2})?$")
_BUCKET_UNIT = re.compile(r"^(?:days?|months?|years?|yrs?)[,.;:]?$", re.IGNORECASE)


def _fuse_bucket_numbers(words: list[Word], fmt=None) -> list[Word]:
    """Words with each ageing-bucket number fused onto the word it belongs to.

    f1 note 10 prints its receivables ageing header over two lines — "Not due | Less than 6 | 6
    months - | 1-2 years | 2-3 years | More than | Total" and beneath it "months | 1 year | 3 years" —
    and the "6", "1-2", "2-3", "1" and "3" in it made both lines FIGURE rows: `column_headings` found
    its first figure on the header itself and named no column, the bands were laid over the
    bucket digits, and the header went out to the model as two rows carrying 6 and 1.

    A line qualifies only when every number on it is a bucket number (one or two digits, or a
    range of them) and it names a bucket unit at least twice; any amount on the line — "less than
    three months 450.00" — leaves it alone. Each number is joined to its nearer alphabetic
    neighbour on the line ("than 6", "6 months", "1-2 years"), which keeps every printed word and
    takes the digits out of the figure count.
    """
    if not any(_BUCKET_NUMBER.match(w.text.strip()) for w in words):
        return words
    fused: dict[int, Word] = {}
    dropped: set[int] = set()
    for row in _group_rows(words):
        texts = [w.text.strip() for w in row]
        numbers = [k for k, t in enumerate(texts) if _BUCKET_NUMBER.match(t)]
        if not numbers or sum(1 for t in texts if _BUCKET_UNIT.match(t)) < 2:
            continue
        if any(k not in numbers and (_num(t, fmt) is not None or re.search(r"\d", t))
               for k, t in enumerate(texts)):
            continue
        ordered = sorted(row, key=lambda w: w.bbox.x0)
        for k, w in enumerate(ordered):
            if not _BUCKET_NUMBER.match(w.text.strip()):
                continue
            cands = []
            for j in (k - 1, k + 1):
                if 0 <= j < len(ordered) and re.search(r"[A-Za-z]", ordered[j].text):
                    o = ordered[j]
                    gap = o.bbox.x0 - w.bbox.x1 if j > k else w.bbox.x0 - o.bbox.x1
                    cands.append((max(gap, 0.0), j))
            if not cands:
                continue
            _gap, j = min(cands)
            host = fused.get(id(ordered[j]), ordered[j])
            pair = sorted([host, w], key=lambda x: x.bbox.x0)
            fused[id(ordered[j])] = Word(
                text=f"{pair[0].text} {pair[1].text}", bbox=pair[0].bbox.union(pair[1].bbox),
                page_bbox=(pair[0].source_bbox.union(pair[1].source_bbox)
                           if host.page_bbox or w.page_bbox else None))
            dropped.add(id(w))
    if not fused:
        return words
    return [fused.get(id(w), w) for w in words if id(w) not in dropped]


# A FIGURE WRAPPED IN ITS CELL. A CAS movement table with six or seven asset-class columns gives
# each figure less width than "479,980,535.24" takes, and the PDF sets the overflow on the next
# line, right-aligned in the same cell:
#
#     19,966,240.8   479,980,535.2          <- line 1
#     2.本期增加金额 112,401,721.00 …          <- the row's caption line
#                6              4          <- line 2
#
# Read line by line, "479,980,535.2" was a figure of the row above and "4" a figure of nothing:
# 002273's depreciation charge 479,980,535.24 was printed nowhere in the note's rows, and 000685's
# whole 累计折旧 block ("273,504,7" over "05.14") arrived as 273,504,7 and 0.40-style fragments.
_WRAP_HEAD = re.compile(r"^\(?-?\d[\d,]*(?:\.\d?)?$")
_WRAP_TAIL = re.compile(r"^[,.]?\d[\d,]{0,7}(?:\.\d{1,2})?\)?$")
_WHOLE_AMOUNT = re.compile(r"^\(?-?\d{1,3}(?:,\d{3})*\.\d{2}\)?$")


# A MATURITY COLUMN PRINTS YEARS, NOT AMOUNTS. A borrowings note sets "Effective interest rate (%)
# | Maturity | RMB'000" for each year, and the maturity cell of a current loan is a bare "2025".
# A year is a figure to the row reader, so Far East Horizon's note 32 published "2025" as every
# current borrowing's 2024 amount and lost the amount beside it: 5,754,196 and 58,403,121, the
# current portion of its long-term bank loans, were in no row. A year (or a span of them) set under
# a printed "Maturity" heading is that column's, and is taken out before the rows are read.
_MATURITY_HEADING = re.compile(r"^(?:maturity|maturities|到期日?|到期日期|到期時間|到期时间)$",
                               re.IGNORECASE)
_MATURITY_CELL = re.compile(r"^(?:19|20)\d{2}(?:\s*[~\-–—至]\s*(?:19|20)\d{2})?$")


def _same_line(a: Word, b: Word) -> bool:
    """Whether two words are printed on one line: they share at least half of ``a``'s height."""
    h = max(a.bbox.y1 - a.bbox.y0, 1e-4)
    return min(a.bbox.y1, b.bbox.y1) - max(a.bbox.y0, b.bbox.y0) >= 0.5 * h


#: The one word a schedule may print before its year: "Fiscal 2027", "FY 2027", "Year 2027".
_YEAR_LEAD = re.compile(r"^(?:fiscal|fy|year)$", re.IGNORECASE)


def _captions_its_row(w: Word, words: list[Word]) -> bool:
    """Whether a year is printed as its ROW'S CAPTION — the first word of its line, or the year of
    "Fiscal 2027" set tight after its one lead word (`_YEAR_LEAD`) — rather than in a cell beside a
    caption."""
    before = [o for o in words if o is not w and o.bbox.x1 <= w.bbox.x0 + 1e-6 and _same_line(w, o)]
    if not before:
        return True
    return (len(before) == 1 and bool(_YEAR_LEAD.match(before[0].text.strip()))
            and _tight_after(before[0], w))


def _without_maturity_years(words: list[Word]) -> list[Word]:
    """Words with every year printed under a "Maturity" column heading removed — see
    `_MATURITY_HEADING`. A word is that column's when its centre is inside the heading's span
    (with a little slack for a right-aligned cell) and it sits below the heading.

    A MATURITY CELL STANDS BESIDE ITS ROW'S CAPTION, never in place of it — Far East Horizon prints
    a caption and a rate before each. Two 10-K maturity tables put their year CAPTIONS under a
    "maturities" that heads no column, and lost them to this: bluegate's "Fiscal 2027" … "Fiscal
    2031" under the word in the sentence introducing the table ("Annual maturities of long-term
    debt during the next five years …"), which left five rows captioned "Fiscal"; and cascade's
    "2026" … "2030" under the table's own title "Maturities", which left the rows with no caption
    and every figure but the first dropped. Under a Latin heading, a year that captions its row
    (`_captions_its_row`) is kept. Every other year is removed as before — including a dated
    caption's ("As at 31st March 2026") under such a sentence, which Asian Paints prints and which
    this deliberately leaves as it was read.
    """
    heads = [w for w in words if _MATURITY_HEADING.match(w.text.strip())]
    if not heads:
        return words
    drop: set[int] = set()
    for w in words:
        if not _MATURITY_CELL.match(w.text.strip()):
            continue
        xc = (w.bbox.x0 + w.bbox.x1) / 2
        under = [h for h in heads
                 if h.bbox.x0 - 0.03 <= xc <= h.bbox.x1 + 0.03 and w.bbox.y0 > h.bbox.y1 - 1e-6]
        if not under:
            continue
        if all(_LATIN.search(h.text) for h in under) and _captions_its_row(w, words):
            continue
        drop.add(id(w))
    return [w for w in words if id(w) not in drop] if drop else words


def _caption_years(rows: list[list[Word]], value_bands: list[float], fmt=None,
                   note_x: float | None = None) -> dict[int, Word]:
    """The years printed in a note table's CAPTION column, as ``{id(word): word}`` — see
    `_CAPTION_YEARS` for the 10-K maturity tables this reads.

    THE SHAPE IS A SCHEDULE OF YEARS, and every condition is a veto:

    * the year is the row's first figure-shaped word, a bare four-digit year, and either opens the
      row or follows one lead word set tight before it ("Fiscal 2027", `_YEAR_LEAD`). A dated
      caption — "As at March 31, 2025", "Balance as at 1st April 2025", "Income Tax Act, 1961" —
      is not a schedule row, and keeps the reading `_label_keeping_its_date` gives it;
    * it stands under NO value column and wholly left of the first one — the caption column — so a
      column heading "Fiscal 2026 | Fiscal 2025" printed over the figures is never one;
    * the row prints a real amount (grouped, or of three digits or more, and no date fragment)
      under one of the value columns, and is not the page's folio;
    * there are two such rows or more, and their years run on one by one in printed order
      (2026, 2027, …) — a caption fragment "2021" stranded on a line of its own is no schedule;
    * NOTHING handed in carries Han text. A mainland note prints the same schedule (688008's
      可抵扣亏损 by year of expiry), and is left exactly as it has been read; this is the Latin
      layout only.
    """
    if not value_bands or any(_HAN.search(w.text) for row in rows for w in row):
        return {}
    first_band = min(value_bands)
    found: list[tuple[float, int, Word]] = []
    for row in rows:
        if _is_folio_row(row, fmt):
            continue
        label_words, _ref, value_words = _scan_row(row, fmt, extract_note_refs=False,
                                                   note_x=note_x)
        if len(value_words) < 2 or not _CAPTION_YEAR.match(value_words[0].text.strip()):
            continue
        year = value_words[0]
        if label_words and not (len(label_words) == 1
                                and _YEAR_LEAD.match(label_words[0].text.strip())
                                and _tight_after(label_words[0], year)):
            continue
        if (_column_index(_xc(year), value_bands) is not None
                or year.bbox.x1 > first_band - _COL_TOL):
            continue
        # …AND AN AMOUNT PRINTED WITH A THOUSANDS SEPARATOR IS NO DATE, whatever its value:
        # Alphabet's first maturity is "2026 $ 2,000", and 2,000 read as the year 2000 vetoed the
        # row, so its schedule began at 2027 and the first year's principal was nowhere.
        amounts = [w for w in value_words[1:]
                   if _column_index(_xc(w), value_bands) is not None
                   and _is_money_like(w.text, fmt)
                   and (_AMOUNT_SHAPED.match(w.text.strip())
                        or not _is_date_ish(_num(w.text, fmt)))]
        if amounts:
            found.append((year.bbox.y0, int(year.text.strip()), year))
    found.sort(key=lambda f: f[0])
    years = [y for _top, y, _w in found]
    if len(years) < 2 or any(b != a + 1 for a, b in pairwise(years)):
        return {}
    return {id(w): w for _top, _y, w in found}


def _fuse_wrapped_numbers(words: list[Word]) -> list[Word]:
    """Words with each figure that wrapped inside its cell put back together — see
    `_WRAP_HEAD`. A pair is joined only when the upper word is NOT a whole amount on its own, the
    lower one sits on the next line under its right part, and the two read together as one
    grouped amount with two decimals ("479,980,535.2" + "4", "273,504,7" + "05.14",
    "17,524,355" + ".40"). The joined word spans both lines, so it is read on the caption line
    between them, which is where the cell is centred."""
    heads = [w for w in words if _WRAP_HEAD.match(w.text.strip())
             and not _WHOLE_AMOUNT.match(w.text.strip())]
    if not heads:
        return words
    # Sorted by top edge, so each head scans only the tails a line or two below it: a page of
    # integer amounts (an HKEX note in thousands) makes every figure a head and a tail.
    tails = sorted((w for w in words if _WRAP_TAIL.match(w.text.strip())), key=lambda w: w.bbox.y0)
    tops = [w.bbox.y0 for w in tails]
    fused: dict[int, Word] = {}
    used: set[int] = set()
    for h in heads:
        line = max(h.bbox.y1 - h.bbox.y0, 1e-4)
        best = None
        lo = bisect.bisect_left(tops, h.bbox.y1 - 0.3 * line)
        hi = bisect.bisect_right(tops, h.bbox.y1 + 2.2 * line)
        for t in tails[lo:hi]:
            if id(t) in used or t is h:
                continue
            if t.bbox.y0 <= h.bbox.y0 + 0.5 * line:
                continue
            if not (h.bbox.x0 - 0.005 <= t.bbox.x0 and t.bbox.x1 <= h.bbox.x1 + 0.015):
                continue
            if not _WHOLE_AMOUNT.match(h.text.strip() + t.text.strip()):
                continue
            if best is None or t.bbox.y0 < best.bbox.y0:
                best = t
        if best is None:
            continue
        used.add(id(best))
        fused[id(h)] = Word(text=h.text.strip() + best.text.strip(), bbox=h.bbox.union(best.bbox),
                            page_bbox=(h.source_bbox.union(best.source_bbox)
                                       if h.page_bbox or best.page_bbox else None))
    if not fused:
        return words
    return [fused.get(id(w), w) for w in words if id(w) not in used]


# A FIGURE WRAPPED IN ITS CELL ACROSS THE PAGE BREAK — the same wrap as above, with the page's foot
# between the two halves. 000685's ten-column lessee table (关联租赁情况) ends page 266 on the row
# 中山投资控股 土地使用权 with "530,09" and "703,66", and page 267 opens with "1.75" and "9.73" under
# them: read page by page, 530,091.75 and 703,669.73 were in no row, and the related-party leases
# total was short by exactly them. A figure-like word at the bottom of a page or the top of the next
# is common, so the join is held to all of: every figure on the page's LAST figure row is a head
# (no whole amount beside it) and nothing but a folio sits below that row; every figure on the next
# page's FIRST figure row is a tail, with no figure above it; the counts match; each tail sits
# inside one head's column; and each pair reads as one grouped two-decimal amount.
_FIGURE_WORD = re.compile(r"^\(?-?[\d,.]*\d[\d,.]*\)?$")
_FOLIO = re.compile(r"^\d{1,4}$")


def _figure_rows(words: list[Word]) -> list[list[Word]]:
    """The figure words of a page grouped into printed lines, top to bottom."""
    figures = sorted((w for w in words if _FIGURE_WORD.match(w.text.strip())),
                     key=lambda w: w.bbox.y0)
    rows: list[list[Word]] = []
    for w in figures:
        if rows:
            ref = rows[-1][0]
            line = max(ref.bbox.y1 - ref.bbox.y0, 1e-4)
            if abs(w.bbox.y0 - ref.bbox.y0) <= 0.4 * line:
                rows[-1].append(w)
                continue
        rows.append([w])
    return rows


def fuse_figures_wrapped_over_the_page(words: list[Word], next_words: list[Word]
                                       ) -> tuple[list[Word], list[Word], list[str]]:
    """``(words, next_words, joined)`` with each figure that wrapped from this page's last row onto
    the next page's first put back together on THIS page — see `_FIGURE_WORD`. The joined word
    keeps the head's box (the row it belongs to is printed here); the tail leaves the next page.
    Unchanged, with ``joined`` empty, unless every condition holds."""
    rows, next_rows = _figure_rows(words), _figure_rows(next_words)
    if not rows or not next_rows:
        return words, next_words, []
    # The page's folio is the only figure that may sit below the heads' row.
    if len(rows) >= 2 and len(rows[-1]) == 1 and _FOLIO.match(rows[-1][0].text.strip()):
        rows = rows[:-1]
    heads = sorted(rows[-1], key=lambda w: w.bbox.x0)
    tails = sorted(next_rows[0], key=lambda w: w.bbox.x0)
    if len(heads) != len(tails) or len(heads) > 12:
        return words, next_words, []
    low = max(h.bbox.y1 for h in heads)
    if any(w.bbox.y0 > low and not _FOLIO.match(w.text.strip()) for w in words):
        return words, next_words, []
    joined: list[str] = []
    for h, t in zip(heads, tails):
        head, tail = h.text.strip(), t.text.strip()
        if (not _WRAP_HEAD.match(head) or _WHOLE_AMOUNT.match(head)
                or not _WRAP_TAIL.match(tail)
                or not (h.bbox.x0 - 0.005 <= t.bbox.x0 and t.bbox.x1 <= h.bbox.x1 + 0.015)
                or not _WHOLE_AMOUNT.match(head + tail)):
            return words, next_words, []
        joined.append(head + tail)
    by_head = {id(h): text for h, text in zip(heads, joined)}
    dropped = {id(t) for t in tails}
    return ([Word(text=by_head[id(w)], bbox=w.bbox, page_bbox=w.page_bbox)
             if id(w) in by_head else w for w in words],
            [w for w in next_words if id(w) not in dropped], joined)


def build_line_items(words: list[Word], *, page_index: int, document_id: str | None,
                     source_kind: str, ordinal_start: int = 0,
                     number_format=None, statement: str | None = None,
                     log=None, scope: ScopeSelection | None = None,
                     normalisation: Normalisation | None = None,
                     on_face: bool = True,
                     page_scope: str | None = None,
                     page_title: str | None = None,
                     page_chrome: frozenset[str] = frozenset(),
                     column_grid: ColumnGrid | None = None,
                     grid_out: list[ColumnGrid | None] | None = None,
                     carry_group: str | None = None,
                     group_out: list[str] | None = None,
                     # THE PRINTED COLUMNS, in and out — the same shape as `column_grid`/`grid_out`.
                     # `header_carry` is the header an earlier section of the same table was read
                     # with, used only when these rows print no header of their own and their
                     # figures fit it; `header_out` receives the header these rows were named by
                     # (None included). `reporting_year` places a dated heading. Notes only.
                     header_carry: HeaderModel | None = None,
                     header_out: list[HeaderModel | None] | None = None,
                     reporting_year: int | None = None,
                     # THE BASES A TWO-BASIS HEADER BAND NAMED over these rows' columns — empty
                     # when none was found and every column took the consolidated default. Out
                     # only, so `notes_extract` can record that a note's bases were PRINTED.
                     bands_out: list[tuple[str, ...]] | None = None,
                     # WHY THE FACE'S FIGURES TOOK THEIR ENTITY, out only: one dict per call —
                     # {"rule": "band" | "page_scope" | "company_marker" | "default", ...} — which
                     # `pdf_extract` records on the page as `reader_scope` (see `classify`'s
                     # `scope_reason` for the classifier's half of the same question).
                     scope_out: list[dict] | None = None,
                     # A CAPTION BROKEN ACROSS THE PAGE, in and out — the same in/out shape
                     # `carry_group`/`group_out` uses for the note-continuation carry.
                     # `carry_caption` is the previous page's last captioned row, passed only when
                     # that row HAD its figures; `spliced_out` receives the completed caption when
                     # this page opened with the rest of it, and the caller amends the row it came
                     # from. See `_caption_continued_from_the_previous_page`.
                     carry_caption: str | None = None,
                     spliced_out: list[str] | None = None,
                     # THE PREVIOUS PAGE'S LAST ROW, for a 其中 breakdown that opens this page: the
                     # row it breaks down was printed on the page before. Passed under the same
                     # conditions as `carry_caption` (same statement, the page immediately before).
                     # See `_breakdown_parent`.
                     carry_above: LineItem | None = None,
                     known_captions: frozenset[str] | None = None,
                     # THE PAGE'S FOLD, for a caller handing over PART of a page — see
                     # `_group_rows`. Left to detect, it is decided from ``words`` as before.
                     page_fold=DETECT_FOLD) -> tuple[list[LineItem], int]:
    """Reconstruct line items from positioned words. Returns (items, next_ordinal).

    Both bases are extracted in one pass: a two-basis header band (Group | Company,
    Consolidated | Standalone — from ``scope_selection.entity_scope.signals``) attributes each
    value column to its basis, and within a basis the column HEADING DATE decides which period a
    column is (``scope_selection.period_selection``). ``number_format`` (a locale
    ``NumberFormat``) makes value parsing locale-correct; omit for the US default.

    ``statement`` is the page classifier's verdict; ``"changes_in_equity"`` selects the matrix
    path, which a matrix layout also selects on its own so a mis-classified page still parses.
    ``log`` (``ctx.log``) records why a matrix page was skipped or fell back, and every scope
    decision taken from the rulebook — which basis header was found, which column was read as the
    current period, the unit resolved for the statement, and each conflict that routed it to
    review.

    ``scope``/``normalisation`` override the rulebook in force (see :func:`in_force_rules`), and
    ``on_face`` says whether these rows are a statement FACE: the ``company_only_markers`` rule is
    declared about the face, and a note listing the Company's investments in subsidiaries must not
    relabel the basis of a note that belongs to the consolidated statements.

    ``page_scope`` is the page classifier's ``PageSource.scope`` ("consolidated" / "company" /
    "mixed" / None). It is the third and weakest way a basis is decided, and the three are ranked:
    a two-basis header band on the page wins, because caption geometry attributes each COLUMN and
    nothing else can; the page scope comes next, because a title naming the entity is direct
    evidence about the whole page; ``company_only_markers`` is last, because it infers the entity
    from one line item being present. See :data:`_PAGE_SCOPE_BASIS`. On a MATRIX page the same
    verdict is instead the first thing consulted, because a matrix has no basis band to outrank it
    and its own words name no entity — see :func:`_matrix_basis`.

    ``column_grid`` is a :class:`ColumnGrid` read from an EARLIER page of the same note, used only
    when these rows carry no header of their own and cluster into the same number of columns. A
    PRC related-party note runs over eight pages and prints its two-level header once, on the
    first: without the carry, page two onward reads four columns positionally again — which is the
    defect the grid exists to close, reappearing three rows later. ``grid_out``, when given, is
    appended the grid these rows were actually read with, so the caller can carry it forward."""
    _call_args = dict(locals())
    words = _fuse_wrapped_numbers(_fuse_bucket_numbers(words, number_format))
    if not on_face:
        words = _without_maturity_years(words)
    if not on_face and _US_10K_ROWS.get():
        words = _without_footnotes(words, log=log, page_index=page_index)
    if scope is None or normalisation is None:
        in_force_scope, in_force_norm = in_force_rules()
        scope = scope if scope is not None else in_force_scope
        normalisation = normalisation if normalisation is not None else in_force_norm
    steps = _pipeline_steps(normalisation, scope)
    dims = guard_dimensions(scope)
    unit_signals = _unit_signals(scope)

    matrix, names = _maybe_matrix(words, statement=statement, fmt=number_format,
                                  page_fold=page_fold)
    if matrix is not None and names is not None:
        if log:
            log(f"extract:page={page_index}:equity_matrix_columns={len(names)}")
        if not on_face and header_out is not None and len(names) == len(matrix.bands):
            # A NOTE READ AS A MATRIX STILL REPORTS THE HEADER IT WAS NAMED BY, so the page that
            # continues it — which prints no header and reads as a two-column table — can name its
            # columns. 300319's 固定资产情况 named page 151's figures 房屋及建筑物 … 合计 and sent page
            # 152's 累计折旧 and 减值准备 rows as current / prior / col2 / col3 / col4.
            header_out.append(HeaderModel(
                columns=[PrintedColumn(heading=n, x0=lo, x1=hi)
                         for n, (lo, hi) in zip(names, matrix.bands)],
                groups=[], anchors={j: hi for j, (_lo, hi) in enumerate(matrix.bands)}))
        cut = _sub_table_cut(matrix, number_format)
        # …ONLY WHEN THE READ AGAIN IS SHORTER. A cut at a row that starts no lower than every word
        # handed in (a matrix whose header band the words begin under) re-reads the same words and
        # finds the same cut, without end: a half of a 2-up spread page read by the notes reader
        # did exactly that, and the run died of recursion.
        if cut is not None and not any(
                w.bbox.y0 < min(x.bbox.y0 for x in matrix.rows[cut]) - 1e-6 for w in words):
            cut = None
        if not on_face and group_out is not None and cut is None:
            # …AND THE MOVEMENT BLOCK STILL OPEN at the page's foot, as the two-column path
            # reports its open headings: 688411's 固定资产情况 ends page 239 on 二、累计折旧, and
            # page 240's "（1）计提" had no group to tell the depreciation charge from the
            # impairment one.
            heads = [_join_words(r).replace(" ", "")
                     for r in _group_rows(words, _line_tol(words), fold=page_fold)
                     if r and not _scan_row(r, number_format)[2]
                     and _MOVEMENT_HEAD.match(_join_words(r).replace(" ", ""))
                     and _HAN.search(_join_words(r))]
            if heads:
                group_out.append(OpenHeadings(heads[-1], [(_BLOCK_HEAD_X0, heads[-1])]))
        if cut is not None:
            # A SUB-TABLE PRINTED UNDER THE MATRIX IS ITS OWN TABLE. The matrix is read down to its
            # heading; the rows from the heading on are read again as the table they are.
            y_cut = min(w.bbox.y0 for w in matrix.rows[cut])
            if log:
                log(f"extract:page={page_index}:matrix_ends_at_sub_table={cut}")
            items, ordinal = _matrix_items(
                replace(matrix, rows=matrix.rows[:cut]), names, page_index=page_index,
                document_id=document_id, source_kind=source_kind, ordinal_start=ordinal_start,
                fmt=number_format,
                unit_ctx=_unit_context(_statement_unit(matrix.rows, unit_signals,
                                                       number_format), page_index),
                dims=dims, log=log, page_scope=page_scope if on_face else None,
                on_face=on_face)
            rest_args = {**_call_args, "ordinal_start": ordinal}
            rest_args.pop("words")
            more, ordinal = build_line_items(
                [w for w in words if w.bbox.y0 >= y_cut - 1e-6], **rest_args)
            return items + more, ordinal
        # A matrix face declares its unit in its own header like any other statement, and
        # "persist unit on every fact" is not qualified by layout.
        read = _matrix_items(matrix, names, page_index=page_index, document_id=document_id,
                             source_kind=source_kind, ordinal_start=ordinal_start,
                             fmt=number_format,
                             unit_ctx=_unit_context(_statement_unit(matrix.rows, unit_signals,
                                                                   number_format), page_index),
                             dims=dims, log=log,
                             # FACE ONLY, exactly as the two-column path applies it below.
                             page_scope=page_scope if on_face else None, on_face=on_face)
        # A NOTE THE MATRIX READER MAKES NOTHING OF IS READ AS ROWS. A US debt note prints each
        # issue's terms as ranges beside its balances — "2020 US dollar notes  2027 - 2060
        # 0.80% - 2.25%  0.93% - 2.33%  10,000  9,000" — and the ranges' dashes, nil cells to the
        # matrix test, gave three rows of eight "columns": the page passed for a matrix and came
        # out with no rows at all. Alphabet's 2025 note 6 lost "Total face value of long-term debt
        # 12,000 49,085", and the header it reported was carried onto the next page's maturity
        # schedule. A matrix that reads rows is kept; one that reads none was never one, and its
        # header is withdrawn with it. ONLY THAT CASE: a matrix that reads no rows for another
        # reason is left as it was (`_ranges_read_as_cells`).
        if read[0] or on_face or not _ranges_read_as_cells(matrix.rows):
            return read
        if log:
            log(f"extract:page={page_index}:matrix_read_no_rows(read as rows)")
        if header_out is not None and len(names) == len(matrix.bands) and header_out:
            header_out.pop()
    if statement == "changes_in_equity":
        # A named matrix we cannot attribute is worse than nothing: every figure would be filed
        # under a period that does not exist. Report it and emit no rows for the page. A page
        # with no matrix layout at all is a genuinely two-column equity statement (small
        # entities present one), so that one falls through to the normal reconstruction.
        if matrix is not None:
            if log:
                log(f"extract:page={page_index}:equity_matrix_unnamed_columns"
                    f"={len(matrix.bands)}(skipped)")
            return [], ordinal_start
        # NO GRID, AND STILL NOT A COMPARATIVE. `_detect_matrix` needs `_MATRIX_MIN_ROWS` rows
        # `_MATRIX_MIN_COLS` wide before it will believe in one, and the CONTINUATION page of a
        # statutory CAS statement of changes in equity does not have them: most movements touch
        # two components, so only the balance rows are wide. The page is a matrix all the same —
        # 澜起科技 688008 p160's widest row prints NINE component figures — and falling through
        # reads those components as PERIODS, which is exactly what `_matrix_items` refuses to do
        # ("a component is not a period, and labelling it so would feed equity components into
        # period-over-period arithmetic"). Measured on that filing: 12 rows over two pages, among
        # them the 2023 consolidated closing 资本公积 of 5,432,387,416.86 stored as the CURRENT
        # period's figure, whose real 2024 value is 5,625,969,898.50 and is printed on the same
        # page.
        #
        # The width of ONE row decides it, because that is the only evidence a header-less
        # continuation page carries. A genuinely two-column equity statement — which small
        # entities do present — prints two amounts per row and still falls through below.
        if _widest_valued_row(_group_rows(words, _line_tol(words), fold=page_fold),
                              number_format) >= _MATRIX_MIN_COLS:
            if log:
                log(f"extract:page={page_index}:equity_matrix_continuation_no_header(skipped)")
            return [], ordinal_start
        if log:
            log(f"extract:page={page_index}:equity_no_matrix_layout(two_column_path)")

    items: list[LineItem] = []
    ordinal = ordinal_start
    # ALL the page geometry is read from the UNMERGED rows. `_merge_wrapped_labels` folds a
    # label-only line into the next valued line, so after it a basis caption no longer sits where
    # it was printed: merged into a statement line, the caption row carries that line's AMOUNTS and
    # `_basis_bands` correctly refuses it — the page then reads as single-basis and the Company's
    # column is added to the Group's. (Value words are untouched by the merge, so the note column
    # and the value columns come out the same either way.)
    raw_rows = _group_rows(words, row_tolerance(words, source_kind), fold=page_fold)
    entity_signals = _entity_signals(scope)
    # real period-end dates for column headers, if any
    period_bands = _period_bands(raw_rows, number_format)
    note_x = _detect_note_column(raw_rows)      # x of the note-ref column, so it isn't read as a value
    # Where the value columns actually are. A first pass over the page's figures (after the note
    # column is removed, so note references never look like a column) so a row reporting only one
    # of two periods still files that figure under the period it is printed in.
    col_xs: list[list[tuple[float, str]]] = []
    # Where the printed nil marks stand, on rows that print a figure (`_value_column_bands`).
    nil_xs: list[float] = []
    # The same figures as WORDS, row by row, for the one reader that needs their edges.
    col_words: list[list[Word]] = []
    for row in raw_rows:
        _lw, _nr, _vw = _scan_row(row, number_format, extract_note_refs=on_face, note_x=note_x)
        if on_face:
            _nr, _vw = _resolve_note_column(_nr, _vw, note_x, number_format)
        figures = [w for w in _vw if _num(w.text, number_format) is not None]
        if figures and not _is_folio_row(row, number_format):
            col_xs.append([((w.bbox.x0 + w.bbox.x1) / 2, w.text) for w in figures])
            col_words.append(figures)
            # From the ROW's words: `_scan_row` drops a dash that follows a figure. Only a dash
            # to the right of the row's first figure — one inside a caption is not a cell.
            first = min(w.bbox.x0 for w in figures)
            nil_xs.extend((w.bbox.x0 + w.bbox.x1) / 2 for w in row
                          if w.bbox.x0 > first and _NIL_MARK.match(w.text.strip()))
    value_bands = _value_column_bands(col_xs, nil_xs)
    # A COLUMN NEEDS A FIGURE IN IT. The statement's title and its own column-header row print a
    # period — "合并资产负债表 2024 年12 月31 日", "项目 附注 2024 年12 月31 日 2023 年12 月31 日" —
    # and "2024", "12" and "31" all read as numbers, so those two rows contribute x-centres of
    # their own. On 688008's consolidated balance sheet they clustered into a THIRD band left of
    # the real ones: the current-year column became column 1 and every figure in it was labelled
    # `current_col1`, a slot no screen and no export reads, while the two title fragments held
    # `current`. 21 of 23 rows lost their current-year figure, and Other Receivables (CP)
    # published 2,484,202,211.08 against a printed 4,143,856.36.
    #
    # The date fragments are NOT dropped from the bands they land in — the header row's dates sit
    # over the real value columns and are how `_column_periods` tells which column is which year,
    # so removing them reverses the periods on a filing that prints the comparative first. What is
    # refused is a whole band with no GROUPED figure behind it: a column of nothing but years,
    # day-of-month numbers and the page's own folio is a caption, not a column.
    value_bands = _bands_with_a_figure(value_bands, col_xs, number_format)
    if not value_bands:
        # Too few rows for the figures to show their columns — see `_header_declared_bands`.
        value_bands = _header_declared_bands(raw_rows, col_words, number_format)
        if value_bands and log:
            log(f"extract:page={page_index}:value_columns=header_declared({len(value_bands)})")
    elif not on_face:
        # …AND A WIDE NOTE TABLE WHOSE SPARSE COLUMNS THE FIGURES CANNOT SHOW. An ageing schedule
        # prints most of its rows as nil dashes, so its "Not due" and "More than 3 years" columns
        # hold two figures each and fall under `_COL_MIN_ROWS`: f1 note 10 read three columns of
        # seven, and 10,486.15 not yet due was filed nowhere. The header declares all seven, and
        # the declared reading is taken only when every figure sits under exactly one of them.
        declared = (_header_declared_bands(raw_rows, col_words, number_format)
                    or _printed_header_bands(read_printed_columns(
                        raw_rows, number_format, page_chrome, reporting_year=reporting_year),
                        col_words, number_format))
        if len(declared) > len(value_bands):
            if log:
                log(f"extract:page={page_index}:value_columns=header_declared"
                    f"({len(declared)}>{len(value_bands)})")
            value_bands = declared
    bands = _basis_bands(raw_rows, value_bands, _value_area(value_bands, col_xs),
                         signals=entity_signals, fmt=number_format,
                         log=log, page_index=page_index)
    if bands_out is not None:
        bands_out.append(tuple(sorted({b.value for b, _x in bands})))
    reader_scope: dict = ({"rule": "band", "band": sorted({b.value for b, _x in bands})}
                          if bands else {})
    # A YEAR PRINTED AS A ROW'S CAPTION — a 10-K maturity table's "2026" / "Fiscal 2027" — is read
    # as caption from here on, by the wrap merge and by the row loop alike (`_CAPTION_YEARS`).
    # Decided now that the value columns are known, and only in a note. Cleared again before the
    # rows are returned.
    caption_years = ({} if on_face else
                     _caption_years(raw_rows, value_bands, number_format, note_x))
    _CAPTION_YEARS.set(caption_years)
    if caption_years:
        # The years were read as figures above, and the period bands took the first row's year for
        # a column's date. Re-read without them: the column a maturity table prints its amounts
        # in is headed "Amount", not "2026".
        period_bands = _period_bands(
            [[w for w in r if id(w) not in caption_years] for r in raw_rows], number_format)
        if log:
            log(f"extract:page={page_index}:caption_years={len(caption_years)}")
    # A SENTENCE NAMING TWO YEARS IS NOT A NOTE'S COLUMN HEADER — see `_bands_from_a_sentence`.
    # The bands are read again from the words that stand over the figures, and taken only when that
    # finds one heading per value column.
    figure_area = (_value_area(value_bands, col_xs)
                   if not on_face and len(period_bands) >= 2 and len(value_bands) >= 2 else None)
    if (figure_area is not None
            and _bands_from_a_sentence(raw_rows, period_bands, figure_area[0])):
        over = [[w for w in r if _over_value_columns(_xc(w), figure_area)
                 and id(w) not in caption_years] for r in raw_rows]
        reread = _period_bands([r for r in over if r], number_format)
        if len(reread) == len(value_bands):
            if log:
                log(f"extract:page={page_index}:period_headings_over_the_figures="
                    f"{'|'.join(t for t, _x in reread)}"
                    f"(not the sentence's {'|'.join(t for t, _x in period_bands)})")
            period_bands = reread
    rows = _merge_wrapped_labels(raw_rows, number_format, steps, page_title=page_title,
                                 known=known_captions or frozenset(), on_face=on_face)
    if carry_caption:
        joined = _caption_continued_from_the_previous_page(
            rows, number_format, steps, known_captions or frozenset(), carry_caption,
            page_chrome, _entity_signals(scope))
        if joined is not None:
            orphan, whole = joined
            rows = [r for r in rows if r is not orphan]
            if spliced_out is not None:
                spliced_out.append(whole)
            if log:
                log(f"extract:page={page_index}:caption_continued_from_previous_page={whole!r}")
    if not bands and on_face and page_scope in _PAGE_SCOPE_BASIS:
        # The classifier read the entity off the page's own title (or off its position past the
        # notes, which is what an untitled Company statement is). No column header names an entity
        # here — that is why no band was found — so the verdict covers the whole page: one band,
        # and `_basis_of_columns` gives every column that basis.
        #
        # FACE ONLY, for the same reason `company_only_markers` is: ``PageSource.scope`` is assigned
        # inside the classifier's ``if state == _FACE`` branch and describes a STATEMENT. A note
        # listing the Company's investments in subsidiaries belongs to the consolidated statements
        # it is a note to, and relabelling its basis would break the note-to-face tie.
        bands = [(_PAGE_SCOPE_BASIS[page_scope], 0.5)]
        reader_scope = {"rule": "page_scope", "entity": page_scope}
        if log:
            log(f"extract:page={page_index}:entity_scope=page_scope({page_scope})")
    if not bands and on_face:
        # company_only_markers: "Presence of …__investments_in_subsidiaries on the face is strong
        # evidence the column is company-only, since consolidation eliminates it." A single-basis
        # page carrying that line is the Company's statement, and filing it as the Group's adds
        # the Company's investment in its own subsidiaries to the consolidated balance sheet.
        stems = _company_only_stems(scope)
        for row in rows:
            lw, _nr, vw = _scan_row(row, number_format)
            if vw and _names_company_only(_join_words(lw), stems):
                # One band covers the page: `_basis_for` returns the nearest of one.
                bands = [(Basis.STANDALONE, 0.5)]
                reader_scope = {"rule": "company_marker", "entity": "company",
                                "text": _join_words(lw)}
                if log:
                    log(f"extract:page={page_index}:entity_scope=company_only"
                        f"(marker:{_join_words(lw)!r})")
                break
    if scope_out is not None and on_face:
        scope_out.append(reader_scope or {"rule": "default", "entity": "consolidated"})
    # units_and_currency: resolved from THIS statement's header (a page cannot see the cover), and
    # written onto every fact below rather than onto the document.
    unit = _statement_unit(raw_rows, unit_signals, number_format)
    factor = _conflict_factor(scope)
    if unit is not None and factor:
        clash = _scale_conflict(rows, factor, number_format, steps, entity_signals)
        if clash:
            # "Trust neither: route the statement to review." Dropping the unit is what makes that
            # visible downstream — a fact with no unit is not converted by anything.
            if log:
                log(f"extract:page={page_index}:units_conflict={clash}"
                    f"(header={unit[2]}):review")
            unit = None
    if unit is not None and log:
        log(f"extract:page={page_index}:units={unit[0] or 'unknown_ccy'}/{unit[2]}")
    unit_ctx = _unit_context(unit, page_index)
    # Group the value columns by basis (via the header band) once for the page, then let each
    # column's own heading date say which period it is.
    col_basis = _basis_of_columns(value_bands, bands)
    basis_cols: dict[Basis, list[int]] = {}
    for i in range(len(value_bands)):
        basis_cols.setdefault(col_basis[i], []).append(i)
    restated = _restated_markers(scope)
    # THE TWO-LEVEL COLUMN GRID (see :class:`ColumnGrid`). Read from the UNMERGED rows for the same
    # reason the basis bands are: after `_merge_wrapped_labels` a caption row no longer sits where
    # it was printed. A page with no such header keeps the grid its note's first page established,
    # provided its figures cluster into the same number of columns.
    # WHAT EACH COLUMN IS CALLED, as printed — display only (see `column_headings`).
    heading_spans: dict[int, tuple[float, float]] = {}
    headings, heading_groups = column_headings(raw_rows, value_bands, number_format,
                                               page_chrome=page_chrome, spans_out=heading_spans)
    # EVERY COLUMN THE TABLE PRINTS, read header-first (see `read_printed_columns`). Notes only:
    # a statement face keeps the headings it has always had. Applied after the rows are built,
    # from the figures as they were actually placed — see `_name_note_columns`.
    printed = (None if on_face else
               read_printed_columns(raw_rows, number_format, page_chrome,
                                    reporting_year=reporting_year))
    placed_at: dict[int, _Placed] = {}
    grid = _period_measure_grid(raw_rows, value_bands,
                                _value_area(value_bands, col_xs), number_format)
    if grid is None and column_grid is not None and column_grid.columns == len(value_bands):
        grid = column_grid
        if log and grid.two_level:
            log(f"extract:page={page_index}:column_grid=carried({grid.describe()})")
    elif grid is not None and grid.two_level and log:
        # ONCE PER PAGE, naming every (period/measure) pair that was read. The reviewer's second
        # signal is per value — see `GRID_FLAG` where the facts are stored below.
        log(f"extract:page={page_index}:column_grid=period_x_measure({grid.describe()})")
    if grid_out is not None:
        grid_out.append(grid)
    # What each column's heading said about its period besides the label — its printed date and
    # the restated / by-position flags — written onto every fact placed in it below.
    col_meta: dict[tuple[Basis, int], ColumnPeriod] = {}
    col_periods = _column_periods(
        basis_cols, value_bands, period_bands, restated=restated,
        restated_cols=_restated_columns(raw_rows, value_bands, restated, number_format),
        grid=grid, log=log, page_index=page_index, meta_out=col_meta,
        support=_column_support(col_xs, value_bands),
        # A STATEMENT FACE ONLY: a note prints a year's non-current and current amounts, or its
        # gross and net, side by side under one date, and those are two measures of one period.
        together=(_columns_printed_together(col_xs, value_bands, number_format)
                  if on_face and statement else None))
    # Where the value columns stand, for telling a nil cell from the caption beside it. None on a
    # page without columns, where there is nothing to stand over.
    value_area = _value_area(value_bands, col_xs) if value_bands else None
    section: str | None = None
    # THE SUB-HEADING WITHIN THE SECTION, kept separately from it and for a different job.
    #
    # The banner branch below deliberately refuses to let a colon sub-heading DISPLACE the section,
    # and that is right — the rows under "Adjustments for:" are still operating-activities rows. But
    # refusing to let it displace the section is not the same as throwing it away, and throwing it
    # away loses the only thing that gives some rows a meaning at all: a tax note printing
    #
    #     Under-provision in prior years, net:
    #       Mainland China                          136,626
    #
    # has a row whose caption is a GEOGRAPHY. "Mainland China" is not a tax concept and no alias,
    # rule or model should make it one; what makes that figure an under-provision of current tax is
    # the line above it. So the sub-heading is carried as its own field, available to a reader that
    # has failed on the caption, and it never touches the section gate.
    # SEEDED FROM THE PAGE BEFORE, when the caller says the note continues. A sub-heading is
    # printed ONCE and the rows under it run until the next one — across a page break like any
    # other, and a long mainland note breaks pages constantly. The heading was page-local, so the
    # rows on the far side of the break lost the only thing that gives them a meaning.
    #
    # MEASURED ON 000709's related-party note, whose ②应付项目 table prints `长期应付款：` at the
    # foot of one page and its single counterparty row, 河钢融资租赁有限公司 856,059,679.92, at
    # the top of the next. That row reached `sub__rp_payable_ltp` by neither its caption (a company
    # name) nor its group (empty), so the long-term payable to related parties published nothing.
    # The same break loses 其他应收款 118,850.00 on the receivable side.
    #
    # `group_out`, when given, reports the heading still open when the page ended, the same way
    # `grid_out` reports the grid — and the caller resets both on the same boundary that ends the
    # note, so a page belonging to a different note cannot inherit a heading.
    group: str = str(carry_group or "")
    # WHICH VALUED ROWS THIS SUB-HEADING HAS GATHERED — their ordinals, not just a count. An
    # uncaptioned figure below them is readable as their subtotal, and the row that gets promoted
    # CARRIES THIS LIST so nothing downstream has to guess which rows it totals. Guessing was a
    # defect: a sub-heading's scope is not closed at the end of its block, so a reader re-deriving
    # the members from `group_hint` pooled in rows printed after the block and called a correct note
    # broken.
    #
    # Two is the bar. One detail row plus a figure underneath it is just as likely a wrapped value or
    # a comparative printed on its own line, and there is nothing for a subtotal to be a subtotal OF.
    #
    # MEMBERSHIP IS BY INDENT, measured against the heading's own left edge. A block's details are
    # printed inboard of the caption that introduces them, and a row set flush with it has left the
    # block whatever `group` still says — which is the difference between "Hong Kong 1,000" and the
    # top-level "Deferred tax 5,000" two lines further down. Without it a flush row joined the sum.
    block_ordinals: list[int] = []
    # The RIGHT EDGES of the figures already filed under this sub-heading, which is what an
    # uncaptioned figure has to line up with to be read as their total. See the promotion below.
    block_value_x1s: list[float] = []
    # The sub-heading's own left edge and label box: the first decides membership by indent, the
    # second becomes the promoted row's `label_bbox`, since the caption it is given is the heading's.
    # FOR A BARE SUBTOTAL NO OPEN BLOCK CLAIMS — see `_bare_subtotal_of`: every heading so far, as
    # (caption, left edge, the ordinal the next row takes), and the valued rows since the last total.
    heading_trail: list[tuple[str, float, int]] = []
    recent_rows: list[tuple[int, float, list[tuple[float, Decimal]]]] = []
    # The face's valued rows printed under the section banner in force, for `_face_section_total`.
    face_section: tuple[str | None, list[list[tuple[float, Decimal]]]] = (None, [])
    # …the captions of those rows, in step with them, and the bare total last promoted in the
    # section with the captions of the rows it totals — see "A SUBTOTAL STANDS FOR ITS ROWS" below.
    face_captions: list[LineItem] = []
    face_partial: tuple[LineItem, list[LineItem]] | None = None
    face_total_now: list[LineItem] | None = None
    group_x0: float | None = None
    group_label_bbox: BBox | None = None
    # See `_title_entity_basis`: the entity named by the most recent statement TITLE on this page,
    # which governs every row below it until the next title. None until one is seen, so a page
    # printing one statement behaves exactly as before.
    title_basis: Basis | None = None
    # The 其中 breakdowns open at this point of the page, innermost last — see `_breakdown_parent`.
    # Face only. ``above_emitted`` says whether the line just read produced a row, because a 其中：
    # line breaks down the row printed DIRECTLY above it and nothing further up.
    open_breakdowns: list[_Breakdown] = []
    above_emitted = False
    # A 其中 BREAKDOWN ACROSS THE PAGE BREAK. 600990 (四创电子) ends page index 73 with
    # 投资收益（损失以“-”号填列） 6,592,631.61 and opens page index 74 with its breakdown:
    #
    #     其中：对联营企业和合营企业的投资收益
    #         以摊余成本计量的金融资产终止确认收益                     -1,300,261.11
    #
    # The 其中： line had nothing above it on THIS page, so the breakdown was never opened, the
    # second line got no `parent_id`, and the residual sweep put the -1,300,261.11 — already inside
    # 投资收益 — into Other Operating Expenses: prior-year profit before tax 1,300,261.11 off. The
    # previous page's last row stands directly above a 其中： line that is this page's first body line.
    carry_open = carry_above is not None and on_face
    # Rows whose figures took their periods from the order they are printed in — said once per
    # page, after the rows are read.
    rows_by_order = 0
    # THE FIGURE-LESS LINES THAT HEAD INDENTED ROWS, in a note — see `_heads_indented_rows`. They
    # are kept apart from a wrap by `_merge_wrapped_labels`; here each becomes the `group` of the
    # rows printed under it, where before it was not a heading by any test below and was dropped.
    sub_heads: set[int] = set()
    titles: set[int] = set()
    # THE HEADINGS OF A MOVEMENT SCHEDULE'S BLOCKS, flush with their rows — see
    # `_heads_a_movement_block`. Each encloses every row up to the next one, whatever its indent.
    block_heads: set[int] = set()
    # The ones still open, outermost first, as (left edge, caption): "Secured" over "Term loans
    # from banks" over the banks. See `_under_sub_heading` for when a row leaves one.
    sub_stack: list[tuple[float, str]] = list(getattr(carry_group, "stack", ()) or ())
    sub_open = bool(sub_stack)
    # A HEADING THAT FOLLOWS A CLOSED BLOCK heads the rows indented beneath it: (its left edge,
    # whether its first row has been read). See where it is set.
    inset_head: tuple[float, bool] | None = None
    if not on_face:
        for i, row in enumerate(rows[:-1]):
            lw, nref, vw = _scan_row(row, number_format, extract_note_refs=False)
            if not lw or vw or nref is not None:
                continue
            # THE PAGE'S RUNNING HEADER IS NOT A HEADING of the rows under it, though it is a
            # figure-less line set over them: "DEVGIRI AUTOCOMP LIMITED  Annual Report 2024-25".
            if _NOTES_CHROME.search(_join_words(lw)):
                continue
            nxt = _scan_row(rows[i + 1], number_format, extract_note_refs=False)[0]
            if _titles_the_table(lw, nxt):
                titles.add(id(row))
            elif _heads_a_movement_block(lw, nxt):
                block_heads.add(id(row))
            elif _heads_indented_rows(lw, nxt, complete=_is_known_caption(
                    lw, steps, known_captions or frozenset())):
                sub_heads.add(id(row))
            elif _heads_a_qualifier_block(lw, nxt):
                # Flush with its rows, like a movement block's heading, and held open the same way.
                block_heads.add(id(row))
    # THE NUMBERED HEADINGS OF A SCHEDULE III FACE, kept apart from the rows under them by
    # `_heads_numbered_face_block`: a roman-numbered one ("X. Other comprehensive income") is the
    # section of the rows under it, a lettered one ("A. (i) Items that will not be reclassified to
    # profit or loss") the sub-heading of the rows indented beneath it.
    face_sections: set[int] = set()
    if on_face:
        for i, row in enumerate(rows[:-1]):
            lw, nref, vw = _scan_row(row, number_format)
            if not lw or vw:
                continue
            nxt = _scan_row(rows[i + 1], number_format)[0]
            if _heads_numbered_face_block(lw, nxt):
                lead = min(lw, key=lambda w: w.bbox.x0).text.strip()
                (face_sections if _is_roman_number(lead) else sub_heads).add(id(row))
    # THE FIGURE-LESS FACE LINE PRINTED DIRECTLY ABOVE, when nothing below took it for a heading —
    # the first line of a heading that wraps onto a second, colon-ended one (`_continues_a_heading`).
    held_head: tuple[str, list[Word]] | None = None
    # THE FIGURE-LESS FACE LINE PRINTED DIRECTLY ABOVE, whatever was made of it — the first line of
    # a section banner that wraps onto a second (`_continues_a_banner`).
    held_line: tuple[str, list[Word]] | None = None
    # The face sub-heading whose block the rows are being read in, and whether its first row was
    # set inboard of it — see "WHERE A FACE SUB-HEADING'S BLOCK ENDS" below.
    face_group_seen: tuple[str, float | None] | None = None
    face_group_inset = False
    for row in rows:
        held, held_head = held_head, None
        above, held_line = held_line, None
        label_words, note_ref, value_words = _scan_row(
            row, number_format, extract_note_refs=on_face, note_x=note_x)
        if on_face:
            note_ref, value_words = _resolve_note_column(
                note_ref, value_words, note_x, number_format)
        # A LINE OF FIGURES WHOSE ONLY TEXT IS ITS NOTE REFERENCE, where no wrapped caption above
        # claimed it (`_merge_wrapped_labels`), keeps the reference as its caption: an uncaptioned
        # row is dropped below, and the figures are better sent under "七、70" than not at all.
        if on_face and value_words and not label_words and note_ref is not None:
            label_words = [w for w in row if _CHINESE_CHAPTER_NOTE_REF.match(w.text.strip())][:1]
            if label_words:
                note_ref = None
        # A NIL CELL IS A CELL, NOT THE END OF THE CAPTION. `_scan_row` files text before the first
        # figure as label, and a dash printed for "nothing this period" is text — so 688008's
        # "应付账款 英特尔公司 - 1,403,741.56" was captioned "应付账款英特尔公司 -". Only a dash standing
        # over the value columns, and only on a row that reports a figure beside it.
        while (value_words and label_words and value_area is not None
               and _NIL_CELL.match(_cell_text(label_words[-1].text))
               and _over_value_columns(_xc(label_words[-1]), value_area)):
            label_words = label_words[:-1]
        # IN A NOTE, two or more trailing dashes are nil cells wherever the bands put them: an ageing
        # schedule's second table can be read with no value area of its own, and "(iii) Undisputed
        # trade receivables - credit impaired - - -" reached the model with its three nil buckets in
        # the caption. One dash is left alone — "Trade receivables - Secured" ends no caption.
        if value_words and not on_face and _nil_row(label_words):
            while label_words and _NIL_CELL.match(_cell_text(label_words[-1].text)):
                label_words = label_words[:-1]
        # A 10-K NOTE'S COLUMN-HEADING LINE IS NOT A ROW — see `us_10k_rows`.
        if (label_words and _US_10K_ROWS.get() and _years_only(value_words)
                and (not on_face or _UNITS_CAPTION.match(_join_words(label_words).strip()))):
            if log:
                log(f"extract:page={page_index}:column_heading_line({_join_words(label_words)[:40]!r})")
            continue

        if value_words:
            # Only for a VALUED row: a label-only row is already handled by the banner branch
            # below, and splitting one there would hand that branch the caption instead of the
            # banner it is looking for.
            merged_banner, label_words = _split_banner_prefix(label_words, steps)
            if merged_banner:
                section = merged_banner
                group = ""
                open_breakdowns.clear()     # a new section ends every breakdown above it
            # …AND A HEADING OF THE ROWS BENEATH IT, merged the same way: it is their sub-heading,
            # not the first words of this row's caption — see `_split_face_heading_prefix`.
            if on_face:
                whole = label_words
                merged_head, label_words = _split_face_heading_prefix(label_words)
                if merged_head:
                    group = merged_head
                    kept = {id(w) for w in label_words}
                    group_x0 = min((w.bbox.x0 for w in whole if id(w) not in kept), default=None)
        # AFTER the banner split, so a banner just merged out of the label cannot be pulled back in
        # by rebuilding from the whole row; BEFORE the join, because it is the label's WORDS this
        # repairs. See `_label_keeping_its_date` for the measurement.
        # A ROW OF NIL DASHES carries no figure and is no heading: read as one it would open a
        # section over the rows beneath it. See `_nil_row`.
        if not value_words and _nil_row(label_words):
            # IN A NOTE THE ROW IS STILL PRINTED, and it is read as a row with no figure: f1 note
            # 22's ageing schedule prints "(iii) Disputed dues - MSME  -  -  -  -  -  -", and a
            # request that leaves it out says nothing about whether the filing printed it nil or
            # did not print it at all. No figure is made of the dashes — `NIL_ROW_FLAG` says what
            # was printed, and the arithmetic still sees nothing. A face is left as it was.
            if not on_face:
                caption = list(label_words)
                while caption and _NIL_CELL.match(_cell_text(caption[-1].text)):
                    caption.pop()
                text = _join_words(caption)
                if _HAN.search(text) or _LATIN.search(text):
                    nil = LineItem(source_label=text, ordinal=ordinal, role=LineRole.LINE,
                                   section_hint=section,
                                   group_hint=group, source=ValueSource.MACHINE)
                    nil.confidence.flags.append(NIL_ROW_FLAG)
                    items.append(nil)
                    ordinal += 1
            continue
        label_words = _label_keeping_its_date(row, label_words, value_words, number_format)
        label = _join_words(_regroup_scripts(label_words))
        # IN A NOTE, A DATED BALANCE'S DATE IS ITS CAPTION'S AND NOT ITS FIGURES'. The date tokens
        # the caption took back stayed among the values, to be dropped by the column bands; an
        # ageing schedule whose bucket headings ("Less than 1 year", "1-2 years") are not read as
        # bands kept them, and f1 note 3's "As at 31 March 2025" row was sent {31, 2025, 1186.25 …}.
        if not on_face and (_DATED_BALANCE_LABEL.match(label)
                            or _NOTE_DATED_CAPTION.match(label)):
            in_label = {id(w) for w in label_words}
            if any(id(w) in in_label for w in value_words):
                value_words = [w for w in value_words if id(w) not in in_label]
        # WHICH ROW THIS LINE IS A 其中 BREAKDOWN OF, read before any branch below can drop the line:
        # the 其中：优先股 line that opens 永续债's breakdown has no figure and is dropped as a row.
        above_row = items[-1] if above_emitted and items else None
        if (above_row is None and carry_open and not items
                and _BREAKDOWN_LINE.match(label)):
            above_row = carry_above
        breakdown_of = (_breakdown_parent(open_breakdowns, label_words, label, above_row,
                                          has_figures=bool(value_words))
                        if on_face else None)
        above_emitted = False
        if carry_open and label and not _is_noise_row(
                label, [d for d in (_num(w.text, number_format) for w in value_words)
                        if d is not None], steps, entity_signals, page_chrome):
            carry_open = False          # the page's first body line has been read

        # A FIGURE WITH NO CAPTION, DIRECTLY UNDER A BLOCK IT TOTALS.
        #
        # A note prints an intermediate subtotal on a bare line. The real filing's tax note is the
        # measured case: "Current tax:" heads two detail rows, and the block's total is printed
        # under them with no caption of its own, because the caption is the sub-heading two rows up
        # and a typesetter does not repeat it.
        #
        # It was DROPPED, and by the first arm of the predicate below. That predicate was written
        # for the label-only banner case (`not value_words`); the `not label` arm swept in the
        # OPPOSITE shape — numeric columns, no caption — into a branch whose only escape is guarded
        # by `label and caption`, both empty here, so control always reached the bare `continue`.
        # The figure was never parsed, never given a `Provenance`, never appended: after that line
        # it did not exist.
        #
        # It was recovered only INCIDENTALLY, and by coincidence. `map_ontology`'s §20 split
        # re-derives the same number from `group_hint` by summing the block's detail rows, so on
        # this one note the printed figure and the computed one agree — but that is a sum of
        # components, not the figure the filing printed, it carries no box of its own to click, and
        # it only happens at all for an aggregate the rulebook marks `decomposition_allowed`. Every
        # other uncaptioned block subtotal in every other note was simply gone.
        #
        # THE ROLE IS THE LOAD-BEARING HALF, not the recovery. Filed as a `LINE` — the value both
        # construction sites here hardcode — this row is a detail of its own block, and two live
        # readers act on that:
        #
        #   * `stages/reconcile.py` excludes SUBTOTAL/TOTAL from a note's details precisely so a
        #     note's own total is not added to the rows it totals. As a LINE the 3,000 joins the
        #     1,000 and 2,000 it sums, and the note tie regrades to `unconfirmed`.
        #   * `map_ontology`'s decomposition skips anything whose role is not LINE. As a LINE this
        #     row ALSO resolves through the `group_hint` fallback, `_summed_columns` doubles, the
        #     orientation search finds a column unaccounted for, and the whole §20 split declines.
        #
        # So "stop dropping it" on its own destroys the recovery it was meant to make principled.
        # `notes_extract` already honours a builder role other than LINE, and it has to come from
        # here: the synthesised caption cannot be re-read to recover it.
        #
        # NARROW ON PURPOSE. Notes only (`on_face` false) — a note is where an uncaptioned block
        # subtotal is printed, while a bare number on a statement face is far likelier a stray. A
        # block must actually be open, and have gathered at least two valued rows. The figure must
        # sit under one of the page's own value columns, so a note reference in a narrow left
        # column is not promoted into a total. And `_is_noise_row` still runs, so a date fragment
        # or page chrome under an open block is refused like any other row.
        promoted = False
        # `group` is not tested here: members only accumulate under a heading, so two of them imply
        # one. Testing both would be a guard that cannot fire, which this file has removed before.
        if value_words and not label and not on_face and len(block_ordinals) >= 2:
            # IN THE SAME COLUMN AS THE ROWS IT TOTALS, measured against those rows rather than
            # against the page. Financial columns are right-aligned, so the RIGHT edge is what a
            # column shares and the left edge is not (it moves with the digit count).
            #
            # Compared to the BLOCK's own figures, not to the page's `value_bands`, and that is what
            # makes it a guard rather than a decoration: the bands need several rows of agreeing
            # evidence before they report a column at all, so on a short table they are empty and a
            # test written against them is inert exactly where a note is smallest. (A band test was
            # written here first and then removed — deleting it left the whole suite green, which is
            # the definition of a guard that is not one. Its stated job, rejecting a figure that
            # shares an edge but sits outside every column, is unreachable in any case: the band
            # tolerance is wider than this slack, so anything passing here is already inside a
            # band.) A note reference printed in its own narrow column to the left has no edge in
            # common with the block and is refused.
            aligned = any(abs(w.bbox.x1 - x1) <= _COLUMN_EDGE_SLACK
                          for w in value_words for x1 in block_value_x1s)
            # A PERIOD HEADER THAT LEAKED IN AS A ROW is the one thing an open block above it must
            # not turn into a total, and the general noise test cannot be used for it here: called
            # with the empty label this row still has, `_is_noise_row`'s label-less arm fires on
            # ANY row whose every figure is 1-31 or 1990-2099 — so it silently refused legitimate
            # subtotals of 30, or of 1,995 in thousands, which is routine in a note reported in
            # millions. Narrowed to the bare year, which is what a leaked column heading actually
            # is. The row still faces the full noise test below, under the caption it ends up with.
            bare_vals = [d for d in (_num(w.text, number_format) for w in value_words)
                         if d is not None]
            all_years = bool(bare_vals) and all(1990 <= abs(int(v)) <= 2099
                                                for v in bare_vals if int(v) == v)
            # Not under a heading `_heads_indented_rows` opened: those blocks were never promoted
            # on alignment alone, and a bare figure under one is left to `_bare_subtotal_of`,
            # which promotes it only when it adds up.
            if aligned and not all_years and group.rstrip(":：") and not sub_stack:
                # THE BLOCK'S OWN CAPTION, AS THE FILING PRINTED IT, and nothing appended. An
                # earlier version appended the English word "subtotal", which put untranslated
                # English inside a caption whose other half is the filing's words — "本年度即期稅項
                # — subtotal" on a Chinese filing, shipped verbatim to a screen rendering in zh.
                # Every other note row's label is the filing's own text and this one is too. What
                # says the row is a total is its ROLE, and what says the caption was taken from
                # elsewhere on the page is `caption_borrowed`; neither needs a word in one language.
                label = group.rstrip(":：")
                promoted = True
        # NO BLOCK, OR ONE WHOSE HEADING IS A SECTION AND NOT A COLON GROUP (so `group` is empty
        # and the promotion above has no caption to give): the bare line is a subtotal only where
        # the arithmetic says so — see `_bare_subtotal_of`.
        bare_components: list[int] = []
        if value_words and not label and not on_face and not promoted:
            found = _bare_subtotal_of(value_words, recent_rows, heading_trail, number_format)
            if found is not None:
                label, bare_components = found
                promoted = True
        # AN UNCAPTIONED SECTION TOTAL ON A FACE. Asian Paints prints its balance sheet's current
        # assets and current liabilities totals on bare lines — "20,184.64 | 16,991.68" under Other
        # Current Assets, before TOTAL ASSETS — and the line was dropped: a total current assets was
        # reachable only by adding eight rows, four of whose captions recur elsewhere. On a face a
        # bare figure is far likelier a stray, so the arithmetic is the evidence: it is the
        # section's total only when, in every column it prints, it is exactly the sum of the rows
        # printed under the banner in force. Its caption is that banner, as printed.
        if value_words and not label and on_face and not promoted and section:
            if face_section[0] == section and _face_section_total(
                    value_words, face_section[1], number_format):
                label = section
                promoted = True
                # A SUBTOTAL STANDS FOR ITS ROWS. Kaming prints "Fixed assets" over investment
                # properties and PPE, their bare subtotal 7,550,503, three more rows and then the
                # bare total of non-current assets 7,670,734; Lai Sun prints share capital and
                # reserves, their bare subtotal, non-controlling interests and the bare total equity.
                # The first bare line added up and took the banner; the members were then emptied,
                # so the real total added up to nothing and was dropped. The members now restart
                # with the subtotal itself, and when a later bare line closes over it, THAT line is
                # the section's total: it takes the banner, and the earlier one is captioned with
                # the rows it totals ("Share capital + Reserves"), in the filing's own words, so
                # two rows never carry the one banner.
                if face_partial is not None and face_section[1] and face_partial[0].values:
                    partial, parts = face_partial
                    partial.source_label = " + ".join(
                        c for c in (str(r.source_label or "").strip() for r in parts) if c)
                    if COMPOSED_CAPTION_FLAG not in partial.confidence.flags:
                        partial.confidence.flags.append(COMPOSED_CAPTION_FLAG)
                    if log:
                        log(f"extract:page={page_index}:face_subtotal_recaptioned("
                            f"{partial.source_label[:60]!r})")
                face_total_now = list(face_captions)
                if log:
                    log(f"extract:page={page_index}:face_section_total({section!r})")

        if not label or not value_words:
            # EVERY CAPTION-ONLY NOTE LINE IS A HEADING TO `_bare_subtotal_of`, whether or not the
            # tests below recognise it as one: "Secured" over a block of loans is neither a banner
            # nor a colon group, and is still the caption the block's printed subtotal goes by.
            # One entry per PRINTED line: two caption-only lines can arrive here joined ("Secured"
            # over "Term loans from banks"), and each heads its own indent.
            if label and not value_words and not on_face and label_words:
                for line in _group_rows(label_words, _line_tol(label_words), fold=None):
                    heading_trail.append((_join_words(line).rstrip(":："),
                                          min(w.bbox.x0 for w in line), ordinal))
            # A MAINLAND STATEMENT TITLE NAMING ITS ENTITY comes first, before the banner tests.
            # It is a label-only row like a banner, but it scopes the BASIS rather than the
            # section, and `_is_noise_row` below would otherwise drop it as a statement title with
            # nothing recorded. On the face only: inside a note the same words are a cross
            # reference, and relabelling a note's basis would break its tie to the face.
            if on_face:
                named = _title_entity_basis(label)
                if named is not None:
                    title_basis = named
                    if log:
                        log(f"extract:page={page_index}:entity_scope=statement_title"
                            f"({named.value}:{label!r})")
                    continue
            # A label-only banner ("NON-CURRENT LIABILITIES", 流動負債) carries no amount, but it
            # scopes every row beneath it — the same caption under two banners is two different
            # concepts. Remember it before dropping the row.
            #
            # A sub-heading ending in a colon usually introduces a group WITHIN the section
            # rather than a new one, so by default it must not displace it: the rows under
            # "Adjustments for:" are still operating-activities rows, and losing that scope is
            # what lets an operating add-back resolve to an investing concept.
            #
            # Unless the sub-heading names a section in its own right. The income statement
            # splits both profit and total comprehensive income with "Attributable to:" /
            # "Total comprehensive income attributable to:", printing the same two captions
            # under each — so that colon heading is the only thing distinguishing them.
            #
            # A banner is recognised whatever its CASE. `_looks_like_header` accepts only
            # ALL-CAPS or a trailing colon, so a filing that prints "Non-operating expenses" in
            # title case set NO section at all — and the section gate then had nothing to tell
            # that section's captions apart from the ones printed identically elsewhere.
            #
            # A row that normalises to NOTHING is not a banner either: the units caption
            # ("RMB'000") and an audit-status note ("（未經審核）") are label-only rows that scope
            # no concept, and taking one as the section put a unit where a section belongs.
            # EXHAUSTED BY THE SECTION PHRASE, not merely containing it. A mainland face prints
            # the whole statutory caption list whether or not the entity has the balance, so a
            # dozen rows per statement arrive with no figures — and a substring test read three
            # of them as the banner for the section they name a member of:
            #
            #   一年内到期的非流动资产  ("non-current assets falling due within one year") contains
            #                        非流动资产, so every current asset printed after it — and
            #                        其他流动资产 and 流动资产合计 are printed after it — was
            #                        scoped to non-current assets;
            #   其他权益工具投资        ("other equity instrument investments") contains 权益, so on
            #                        the parent-company sheet, where it has no balance, the whole
            #                        asset side below it declared the EQUITY section;
            #   其他综合收益            is the OCI banner on an income statement and an equity LINE
            #                        ITEM on a balance sheet, and exhaustion cannot tell those
            #                        apart — see the ``HEADING_ROW_SECTIONS`` test below.
            #
            # Each mis-section then cascaded, because the section gate restricts the matcher to
            # that section's concepts: 投资性房地产 and 固定资产 mapped on the consolidated sheet
            # and reached NO concept on the parent's, having been offered only equity concepts.
            caption = apply_pipeline(label, steps)
            heading = _looks_like_header(label_words, steps) or id(row) in face_sections
            banner = section_of_banner_only(caption) or (_numbered_banner(label) if on_face
                                                         else None)
            if banner is None:
                # A BANNER REPEATED OVER A CONTINUATION PAGE — see `_CONTINUED_MARK`. Its marker is
                # in lower case, so the ALL-CAPS test misses it too, and the page's rows were read
                # under no section at all.
                continued = _CONTINUED_MARK.sub("", label).strip()
                if continued and continued != label.strip() \
                        and _is_continued_banner(continued, steps):
                    banner = section_of_banner(apply_pipeline(continued, steps))
            if banner is None and _ends_with_colon(label, steps):
                # A TRAILING COLON IS THE GEOMETRY EXHAUSTION STANDS IN FOR. ``section_of_banner``
                # matches a section phrase anywhere in the text, which its own docstring calls
                # right "where geometry has already established that the text is a standalone
                # heading" — and a data-less line printed with a colon is that. The mainland equity
                # banner needs it: 所有者权益（或股东权益）： names the section twice with an
                # alternative between the two, so 权益 does not exhaust it and no reading of the
                # words alone can, yet it is unmistakably the heading of the equity block.
                banner = section_of_banner(caption)
            if banner is not None and statement == "balance_sheet" \
                    and banner not in _BALANCE_SHEET_SECTIONS:
                # AND A SECTION THIS STATEMENT COULD NOT PRINT IS NOT ITS BANNER. Exhaustion is
                # not enough for 其他综合收益: it is the whole of the OCI banner an income
                # statement prints AND the whole of a caption a mainland BALANCE SHEET prints in
                # its equity block, where the parent company has no balance for it. Read as the
                # banner there, it scoped 盈余公积 and 未分配利润 — the two rows printed after it —
                # to the OCI section of a balance sheet, which no concept lives in.
                #
                # Scoped to the balance sheet on purpose. The other statements' families overlap
                # each other legitimately (a cash flow statement's indirect reconciliation is
                # spelled in profit-and-loss captions), and no defect is known there; the balance
                # sheet's five sections are closed, so anything else named on one is a caption.
                banner = None
            sub_head = id(row) in sub_heads or id(row) in titles or id(row) in block_heads
            # A HEADING WRAPPED ONTO A SECOND LINE is read as the whole of what it prints, the
            # first line included; which kind of heading it is is still decided on the line that
            # ends it, as before. See `_continues_a_heading`.
            shown = label
            if (on_face and held is not None and label and not value_words
                    and _ends_with_colon(label, steps)
                    and _continues_a_heading(held, label_words, label, steps)):
                shown = f"{held[0].strip()} {label.strip()}"
            # A SECTION BANNER WRAPPED ONTO A SECOND LINE is the banner both lines print, and it is
            # a banner however its tail alone reads. See `_continues_a_banner`.
            wrapped_banner = (_continues_a_banner(above, label_words, label, steps)
                              if on_face and label and not value_words else None)
            wrapped_section = section_of_banner(wrapped_banner) if wrapped_banner else None
            if statement == "balance_sheet" and wrapped_section not in _BALANCE_SHEET_SECTIONS:
                wrapped_banner = None       # as for a one-line banner, above
            if wrapped_banner is not None:
                shown, banner = wrapped_banner, wrapped_section
                if log:
                    log(f"extract:page={page_index}:wrapped_banner({shown[:60]!r})")
            if on_face and label and not value_words and label_words:
                held_line = (label, label_words)
            if label and caption and not value_words and (heading or banner is not None
                                                          or sub_head):
                if _is_units_caption(label_words):
                    # A units caption is not a section, whatever it is printed in. The declared
                    # unit-and-currency annotation step strips the currencies the RULEBOOK NAMES,
                    # and it is now apostrophe-insensitive so it reaches the typographic quote a
                    # real filing prints — but it can only strip what it was told about, and a
                    # caption it has not been told about ("HK$'000") still arrives here ALL-CAPS
                    # with no colon and would be read as a banner. This is the backstop for that,
                    # and it is about the TOKENS rather than about the rulebook's vocabulary.
                    continue
                if _looks_like_wrapped_tail(caption) and wrapped_banner is None:
                    # The leftovers of a caption that wrapped, which is not a section even when it
                    # reads as one on its own line — see ``_TAIL_CONTINUATION``.
                    continue
                inset_head = None       # every heading starts its own scope; see below
                if banner is not None or (heading and not _ends_with_colon(label, steps)):
                    section = shown
                    group = ""          # a new section ends the sub-heading's scope
                    open_breakdowns.clear()     # …and every 其中 breakdown above it
                else:
                    group = shown
                if sub_head:
                    # A banner phrase heading an indented block in a note — "Other comprehensive
                    # income" over its own movement — still scopes as a banner, AND names the rows
                    # under it, which only `group` reaches the model with. A heading at this one's
                    # level or outboard of it ends the blocks it was nested in.
                    # A table's title encloses every row of the table, whatever its indent.
                    # A block heading is flush with its rows, so it is set just inboard of a
                    # title: it ends the block heading before it and no row ends it.
                    x0 = (float("-inf") if id(row) in titles
                          else _BLOCK_HEAD_X0 if id(row) in block_heads
                          else min(w.bbox.x0 for w in label_words))
                    while sub_stack and sub_stack[-1][0] >= x0 - _INDENT_MIN:
                        sub_stack.pop()
                    sub_stack.append((x0, shown))
                    group = heading_path(sub_stack)
                else:
                    sub_stack.clear()
                    # …AND THE BLOCK THE STACK HELD IS OVER, so its end is not still pending. Left
                    # pending, it fired on the first row under THIS heading and emptied `group`
                    # after it: Alphabet's tax note prints "Current:" (an indented block) and then
                    # "Deferred:", and only "Federal and state" kept "Deferred:" — "Foreign" and
                    # "Total" lost it, so the deferred total could not be cited by its group. The
                    # heading now heads the rows indented beneath it and ends at the first row set
                    # back to its own edge (`inset_head`), which is where the pending end used to
                    # cut it when the first row is flush. Only here: a heading after no block keeps
                    # its group as it always has.
                    if sub_open:
                        inset_head = (min(w.bbox.x0 for w in label_words), False)
                    sub_open = False
                # THE ONE BOUNDARY THAT DECIDES ANYTHING, and three others were removed for saying
                # so falsely: a promotion needs members, and members only accumulate under a
                # heading, so a reset paired with `group = ""` is code a reader reasons about for
                # nothing (each was deleted individually and the suite stayed green). A new block
                # starts with no rows behind it, no column edges, and this heading's geometry.
                block_ordinals, block_value_x1s = [], []
                group_label_bbox = _union([w.source_bbox for w in label_words])
                group_x0 = min((w.bbox.x0 for w in (
                    [*above[1], *label_words] if wrapped_banner is not None and above
                    else [*held[1], *label_words] if shown != label and held
                    else label_words)), default=None)
            elif on_face and label and not value_words and _is_face_group_heading(label):
                # A FACE HEADING WITH NO COLON over the rows beneath it — see
                # `_is_face_group_heading`. It heads them as a colon heading would.
                group = label
                group_x0 = min((w.bbox.x0 for w in label_words), default=None)
            elif on_face and label and not value_words:
                held_head = (label, label_words)
            continue

        # Drop running-header / statement-title / period-caption lines that leaked in as rows
        # (their only "value" is a date fragment) — never a genuine financial line.
        row_vals = [d for d in (_num(w.text, number_format) for w in value_words) if d is not None]
        if (_is_noise_row(label, row_vals, steps, entity_signals, page_chrome)
                and not (not on_face and _dated_balance_with_figures(label, row_vals))
                # A ROW CAPTIONED BY ITS YEAR ("2026  $ 10,950") reads as nothing but a period
                # caption — which is what it is, of a ROW — and its figure is real. Only that
                # reason is waived: a running header or page chrome stays noise.
                and not (caption_years and any(_is_caption_year(w) for w in label_words)
                         and _is_period_only_label(apply_pipeline(label, steps) or label))):
            continue

        # A heading is often printed on the SAME line as its first figure, so it never appears as
        # a label-only row: "Total comprehensive loss attributable to: … Owners of the parent"
        # is one row carrying the owners' amount. The heading still scopes this row and the rows
        # under it — without that, the second "Non-controlling interests" of the income statement
        # stays under the profit split and is added to the first, which is meaningless.
        # A ROMAN-NUMBERED LINE OF A FACE OPENS ITS OWN SECTION AND CLOSES THE ONE BEFORE IT, figures
        # or none. Only the figure-less ones did, so f1's "V. Profit before exceptional items and
        # tax (III - IV)" was read inside "IV. Expenses" and "IX. Profit for the year (VII - VIII)"
        # inside "VIII. Tax expense:". The section it names is the one its heading IS
        # (`numbered_face_heading`): none, for those two. Lettered parts ("A.") stay inside theirs.
        # …AND SO DOES A TOTAL THAT PRINTS ITS SCHEDULE III ARITHMETIC WITHOUT THE NUMBER. Asian
        # Paints 2025-26 numbers nothing on its face, and "EARNING BEFORE INTEREST, TAX,
        # DEPRECIATION AND AMORTISATION (EBITDA) (I-II)" is computed from the income and expense
        # blocks and belongs to neither: read under EXPENSES, the rows after it — share of profit
        # in associates among them — were offered only expense lines. Laurus prints the same total
        # as "III. Earnings … (EBITDA) (I-II)" and the roman numeral already opened its section.
        if on_face and value_words and label_words and (_is_roman_number(
                min(label_words, key=lambda w: w.bbox.x0).text.strip())
                or _SCHEDULE_III_ARITHMETIC_TAIL.search(label)) and not promoted:
            section = label
            group = ""
            open_breakdowns.clear()
            sub_stack.clear()
        head = re.split(r"[:：]", label)[0] if re.search(r"[:：]", label) else ""
        if head and section_of_banner(head) is not None:
            section = head.strip()
            group = ""

        # SUBTOTAL only for the row this builder itself promoted. Deliberately not inferred from
        # the caption: a caption test broad enough to catch "Total current tax" also catches
        # "Total return on funds", which is a detail line, and demoting a detail out of a note's
        # details breaks the note→face tie it belongs to. The promoted row is the one case where
        # this function KNOWS, because it is the one it synthesised the caption for.
        # A STATEMENT-LEVEL LINE OF A MAINLAND FACE IS A TOTAL, and saying so is what keeps it out
        # of a section's residual bucket: the residual framework's eligibility list already
        # excludes "a section subtotal, statement total, …", and that guard reads `role`. Untagged,
        # 三、营业利润 / 四、利润总额 / 五、净利润 were swept into is_pl__other_operating_expenses —
        # measured on TWO filings, so an expense bucket carried the operating profit, the
        # pre-tax profit and the net profit added together. `on_face` because inside a NOTE the
        # same numbering is a sub-note enumeration and means nothing about totals.
        statement_line = on_face and (bool(_CAS_STATEMENT_LINE.match(label))
                                     or bool(_CAS_TOTAL_LINE.search(label))
                                     or bool(_SCHEDULE_III_TOTAL_LINE.search(label)))
        # WHERE A FACE SUB-HEADING'S BLOCK ENDS. On a face a colon heading ("Share of net profits
        # of:", "Receivables financing:", "Cash flow hedges:") was the `group` of every row after
        # it until the next section banner, so Far East Horizon's profit before tax, income tax and
        # profit for the year were sent "under" the share of profits of associates, and BYD's total
        # comprehensive income under "Receivables financing:". The block ends where the page says
        # it does: at a row set back to the heading's own edge when the block's rows are indented
        # beneath it, and at a total, which is the block's end and not one of its rows. A bare
        # subtotal promoted under the heading totals the block: it keeps the heading, and ends it.
        close_group_after = False
        if on_face and group and not sub_stack:
            x0 = min((w.bbox.x0 for w in label_words), default=None)
            if face_group_seen != (group, group_x0):
                face_group_seen = (group, group_x0)
                face_group_inset = (x0 is not None and group_x0 is not None
                                    and x0 > group_x0 + _INDENT_MIN)
            elif (face_group_inset and x0 is not None and group_x0 is not None
                  and x0 <= group_x0 + _INDENT_MIN):
                group = ""
            if group and not promoted and (statement_line or _CLOSES_A_FACE_BLOCK.search(label)):
                group = ""
            if group and promoted:
                # It totals the rows of its SECTION since the last total; it is the heading's own
                # subtotal only when every one of those rows was printed under the heading. BYD's
                # bare operating total adds profit before tax to the adjustments, and is not "Fair
                # value gains, net:", the last sub-heading above it.
                if not face_captions or any(m.group_hint != group for m in face_captions):
                    group = ""
                close_group_after = True
        if sub_stack:
            group = _under_sub_heading(sub_stack, label_words, label, promoted)
            sub_open = True
            inset_head = None
        end_inset_after = False
        if inset_head is not None and group and label_words and not on_face:
            inboard = min(w.bbox.x0 for w in label_words) > inset_head[0] + _INDENT_MIN
            if not inset_head[1]:
                inset_head = (inset_head[0], True)
                end_inset_after = not inboard      # a flush first row: the heading's alone
            elif not inboard:
                group = ""                          # set back to the heading's edge: the block ended
                inset_head = None
        li = LineItem(source_label=label, ordinal=ordinal,
                      role=(LineRole.SUBTOTAL if promoted
                            else LineRole.TOTAL if statement_line else LineRole.LINE),
                      caption_borrowed=promoted,
                      component_ordinals=(list(bare_components or block_ordinals)
                                          if promoted else []),
                      section_hint=section, group_hint=group, source=ValueSource.MACHINE,
                      parent_id=breakdown_of.id if breakdown_of is not None else None)
        if sub_open and not sub_stack:
            group = ""          # the last block a printed heading opened has ended
            sub_open = False
        if close_group_after:
            group = ""
        if end_inset_after:
            group = ""
            inset_head = None
        # THE HEADING'S BOX FOR A BORROWED CAPTION. A promoted row has no label words of its own, so
        # this was None — and `_prov_anchor` then falls back to the value box's vertical band alone,
        # which two sub-tables printed on one baseline share. The judgement layer refuses to attribute
        # an acceptance to a shared anchor, so the one note row a reviewer is most likely to correct
        # would have been the one whose verdict could not be recorded. The caption is the heading's,
        # so the heading's box is the honest one to cite.
        label_bbox = (group_label_bbox if promoted
                      else _union([w.source_bbox for w in label_words]))
        # Place each value in its own column within its basis — by the column's period when the
        # page has columns, else by the order the figures are printed in.
        per_basis: dict[Basis, int] = {}
        # The figures of this row whose period came from the ORDER they are printed in, because no
        # column (or no column of their basis) was there to say. Two or more of them are a
        # positional reading, and are flagged so once the row is built.
        by_order: list[Provenance] = []
        # Once the page's value columns are known, a figure that sits under NONE of them is not
        # a figure: it is a note reference the note-column heuristics did not catch, printed in
        # its own narrow column to the left. Taken as a value it claims the current period and
        # displaces the row's real figures. Only dropped when the row has at least one figure
        # that IS under a column, so a row the bands do not describe still reports positionally.
        in_col = {id(w): _column_index((w.bbox.x0 + w.bbox.x1) / 2, value_bands)
                  for w in value_words}
        drop_outliers = bool(value_bands) and any(v is not None for v in in_col.values())
        for vw in sorted(value_words, key=lambda w: w.bbox.x0):
            dec = _num(vw.text, number_format)
            if dec is None:
                continue
            if drop_outliers and in_col[id(vw)] is None:
                continue
            xc = (vw.bbox.x0 + vw.bbox.x1) / 2
            col = _column_index(xc, value_bands)
            basis = col_basis[col] if col is not None else _basis_for(xc, bands)
            # THE TITLE OUTRANKS A SINGLE-BASIS PAGE VERDICT AND NEVER A TWO-BASIS BAND. A band
            # with two bases IS the HKEX "Group | Company" layout, where each column is attributed
            # by caption geometry and titles do not stack; overriding that would throw away the
            # only evidence that distinguishes those columns. A page with one basis for every
            # column is the mainland layout, where the verdict came from the page as a whole and
            # the title below it is the more specific statement of the same fact.
            if title_basis is not None and len(set(col_basis.values()) | {
                    b for b, _ in bands}) <= 1:
                basis = title_basis
            # The column this figure is printed in decides its period, and the column's HEADING
            # decides which period that is. Order is the fallback for a page with no columnar
            # structure, and for a figure that sits under no column.
            k = per_basis.get(basis, 0)
            if col is not None and col in basis_cols.get(basis, []):
                k = basis_cols[basis].index(col)
            per_basis[basis] = max(per_basis.get(basis, 0), k) + 1
            period_label = col_periods.get(
                (basis, col) if col is not None else (basis, -1),
                "current" if k == 0 else "prior" if k == 1 else f"col{k}")
            meta = col_meta.get((basis, col)) if col is not None else None
            placed_by_order = (basis, col if col is not None else -1) not in col_periods
            prov = Provenance(
                document_id=document_id, page_index=page_index, bbox=vw.source_bbox,
                value_bbox=vw.source_bbox, label_bbox=label_bbox, text_snippet=label,
                source_kind=source_kind, producer=f"extract:{source_kind}@0.1.0",
            )
            display = _period_for(xc, period_bands)      # display-only date, if detected
            conf = ConfidenceVector()
            if meta is not None:
                conf.flags.extend(meta.flags)
            if grid is not None and grid.two_level and col is not None and col in grid.captions:
                # THE REVIEW CALL-OUT, on the existing per-value signal: this figure's column was
                # INTERPRETED from a period band over a measure band, not read off one caption.
                # `stages/confidence.py` raises `balance_mismatch`/`note_untied` the same way and
                # `_serialize_rows` already serves `values[].confidence.flags` to every screen.
                conf.flags.append(GRID_FLAG)
                period_cap, measure_cap = grid.captions[col]
                # The printed header, both levels of it, so the reviewer reads "本期发生额 成本"
                # rather than an internal token whose suffix they would have to decode.
                display = display or " ".join(t for t in (period_cap, measure_cap) if t) or None
            fact = ExtractedValue(
                value_raw=dec, value=dec, basis=basis,
                period_label=period_label,
                # THE DATE THE COLUMN'S HEADING PRINTS, where it prints a whole one. Part of the
                # value's key; `store_fact` and `LineItem.get_value` still find a slot by its label.
                period_end=meta.period_end if meta is not None else None,
                period_display=display,
                # A note's headings are named once its rows are built — see `_name_note_columns`.
                column_heading=(headings.get(col) if col is not None and on_face else None),
                unit_ctx=unit_ctx, provenance=prov, confidence=conf,
            )
            placed_at[id(fact)] = _Placed(row=ordinal, col=col, word=vw, fact=fact)
            store_fact(li, fact, dims, log=log, where=f"page={page_index}:")
            if placed_by_order:
                by_order.append(prov)
        if len(by_order) > 1:
            for ev in li.values.values():
                if (any(ev.provenance is p for p in by_order)
                        and BY_POSITION_FLAG not in ev.confidence.flags):
                    ev.confidence.flags.append(BY_POSITION_FLAG)
            rows_by_order += 1
        if note_ref:
            li.note_refs.append(NoteRef(raw=note_ref, numbers=[note_ref]))
            li.note_number = note_ref
        if heading_groups and li.values:
            li.column_groups = list(heading_groups)
        # BALANCE SHEET ONLY: a balance's "of which" is part of it, while a P&L line may be net —
        # 财务费用 is 利息费用 less 利息收入, and its 其中：利息费用 legitimately exceeds it.
        if (breakdown_of is not None and statement == "balance_sheet"
                and not _fits_the_breakdown(open_breakdowns, li)):
            # MORE THAN THE ROW IT WOULD BREAK DOWN: not part of it. Indent alone cannot see a
            # breakdown end on a layout whose later lines never return to the parent's margin, and
            # every line after it would be counted as already inside the parent.
            li.parent_id = None
            open_breakdowns.clear()
        items.append(li)
        # …AND WHEN THE SECTION'S TOTAL IS PRINTED AFTER IT WITH A CAPTION, the bare line is the
        # subtotal of the rows above it, not the section's total. Hindustan Unilever 2024-25 prints
        # its current assets bare (20,876) after Other current assets, then Assets held for sale
        # (23) and "Total - Current assets (B)" (20,899): both carried the total, and the residual
        # read the section as 41,775 — 20,876 short, on both entities and both years.
        if (on_face and face_partial is not None and face_total_now is None and label
                and value_words and _totals_its_section(label, section)):
            partial, parts = face_partial
            if partial is not li and partial.values and parts:
                partial.source_label = " + ".join(
                    c for c in (str(r.source_label or "").strip() for r in parts) if c)
                if COMPOSED_CAPTION_FLAG not in partial.confidence.flags:
                    partial.confidence.flags.append(COMPOSED_CAPTION_FLAG)
                if log:
                    log(f"extract:page={page_index}:face_subtotal_recaptioned("
                        f"{partial.source_label[:60]!r}, total={label[:40]!r})")
            face_partial = None
        if face_total_now is not None:
            face_partial = (li, face_total_now) if face_total_now else None
            face_total_now = None
        above_emitted = True
        ordinal += 1
        # A BLOCK'S MEMBERS END AT ITS SUBTOTAL, but `group` IS LEFT ALONE.
        #
        # Clearing it was tried and reverted. It looked right — the tax note prints "Deferred tax"
        # straight after the current-tax subtotal with no sub-heading of its own — but the same
        # assignment fires for a row that is still INDENTED under the heading, and `group_hint` is
        # the only thing that gives such a row a meaning (a bare "Mainland China" is a geography
        # until the line above it makes it a tax figure; see the comment where `group` is declared).
        # Stripping it there would have taken the mapper's fallback away from exactly the rows that
        # need it, so this change alters no row's scope. Whether a row after the subtotal is still in
        # the block is a question about INDENT, and it is answered below for membership only.
        #
        # Emptying the member list is what stops a second bare figure promoting against a block that
        # has already been totalled. On a face the list restarts with the promoted subtotal itself,
        # so a later bare total of the section can close over it (`face_partial`).
        if on_face:
            vals = [(w.bbox.x1, v) for w in value_words
                    if (v := _num(w.text, number_format)) is not None]
            if promoted or face_section[0] != section:
                face_section = (section, [])
                face_captions = []
                if not promoted:
                    face_partial = None
            if vals:
                # The promoted subtotal is its section's first member from here on.
                face_section[1].append(vals)
                face_captions.append(li)
        if promoted or li.role is not LineRole.LINE:
            recent_rows = []
        elif not on_face and label_words:
            recent_rows.append((ordinal - 1, min(w.bbox.x0 for w in label_words),
                                [(w.bbox.x1, v) for w in value_words
                                 if (v := _num(w.text, number_format)) is not None]))
        if promoted:
            block_ordinals, block_value_x1s = [], []
        elif not on_face and group_x0 is not None and label_words:
            # A MEMBER OF THE BLOCK ONLY IF IT IS INDENTED INBOARD OF THE HEADING. A block's details
            # are printed inside the caption that introduces them; a row set flush with it has left
            # the block whatever `group` still says. Without this test the top-level "Deferred tax
            # 5,000" two lines below a "Current tax:" block joined that block's sum, and the bare
            # figure underneath was then reported as not adding up — a break invented by the reader,
            # in a note that is correct.
            #
            # A flush-set block layout therefore recovers nothing, and that is the intended trade:
            # accepting the first detail row's own edge as the block's indent would fix it and
            # immediately reintroduce the worse failure, since there would be no outdent left to end
            # the block on and it would swallow the next category.
            #
            # Nothing at all on a statement FACE, which is where nearly every row in a filing is:
            # the promotion cannot fire there, so this bookkeeping is work for a closed branch.
            if min(w.bbox.x0 for w in label_words) > group_x0 + _INDENT_MIN:
                block_ordinals.append(ordinal - 1)      # `ordinal` was incremented just above
                block_value_x1s.extend(w.bbox.x1 for w in value_words)
    if rows_by_order and log:
        log(f"extract:page={page_index}:period_selection=by_position"
            f"(rows={rows_by_order},figures_in_printed_order)")
    if group_out is not None:
        group_out.append(OpenHeadings(group, sub_stack) if sub_stack else group)
    if not on_face:
        named = _name_note_columns(items, placed_at, value_bands, printed, header_carry,
                                   headings, heading_spans, fmt=number_format,
                                   reporting_year=reporting_year, log=log,
                                   page_index=page_index)
        if header_out is not None:
            header_out.append(named)
    _CAPTION_YEARS.set(None)
    return items, ordinal


def _union(boxes: list[BBox]) -> BBox | None:
    if not boxes:
        return None
    b = boxes[0]
    for o in boxes[1:]:
        b = b.union(o)
    return b
