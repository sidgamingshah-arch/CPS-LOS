"""Step 6 of the lookup (spec §3): confirm the correct year, the full report,
and the matching entity — before anything reaches a credit file.

Spec §2 defines the documents as the entity's most recent annual report and
audited financial statements "in full published form, not summaries". A
summary annual report, an "Annual Review", a highlights brochure, abridged
accounts and a results announcement are all published by the same company, on
the same site, often under the same link text — and a credit memo drafted from
one of them is drafted from figures selected for a shareholder audience. So
`full` is a check of its own, and it fails rather than passes when the document
announces itself as anything less.

Each check is pass / fail / unknown, and only three passes confirm a document.
A year the text does not state is unknown, which is a fail: "unclear means no"
(§4) applies here as much as at the gate.

`html_to_text` lives here because the documents that arrive as HTML — a 10-K,
a DART filing — are confirmed, and then filed, as their text rendering.

Pure throughout: no database, no network.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser

from .proof import document_names_entity

# ---------------------------------------------------------------- html text

# Not rendered text. `ix:header` is the inline-XBRL block of a 10-K: thousands
# of contexts and units that read, as text, like a column of noise ahead of page
# one, and that would drown the cover the year and summary checks read.
_DROP = frozenset({"script", "style", "template", "svg", "math", "iframe", "object",
                   "ix:header"})
_BLOCK = frozenset({"p", "div", "section", "article", "header", "footer", "nav", "aside",
                    "main", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "dl", "dt", "dd",
                    "blockquote", "table", "thead", "tbody", "tfoot", "caption", "form",
                    "fieldset", "figure", "figcaption", "address", "hr", "br", "li", "tr",
                    "pre", "title", "body", "center", "details", "summary", "legend"})
_VOID = frozenset({"br", "hr", "img", "input", "meta", "link", "area", "base", "col",
                   "embed", "param", "source", "track", "wbr"})
# Whitespace inside <pre> is layout: an old EDGAR filing is a <pre> block whose
# columns line up only as long as its spaces survive. Carried through the
# whitespace collapse as private-use characters, then restored.
_PRE_SPACE, _PRE_TAB, _PRE_NEWLINE = "\ue000", "\ue001", "\ue002"
# The same separator the docx and xlsx extractors put between cells, so a
# filing rendered from HTML reads to downstream extraction as a Word table does.
_CELL = " | "


class _TextParser(HTMLParser):
    def __init__(self, blocks: frozenset = frozenset()) -> None:
        super().__init__(convert_charrefs=True)
        # tags a caller reads as blocks besides `_BLOCK` (`html_to_text`)
        self._blocks = _BLOCK | blocks
        self.out: list[str] = []
        self._skip: str | None = None
        self._skip_depth = 0
        self._pre = 0
        self._cell_depth = 0
        self._rows: list[int] = []      # cells emitted in the current row, per open table

    def handle_starttag(self, tag, attrs):
        if self._skip is not None:
            if tag == self._skip:
                self._skip_depth += 1
            return
        if tag in _DROP:
            self._skip, self._skip_depth = tag, 1
            return
        if tag == "table":
            self._rows.append(0)
        if tag == "tr":
            # A row outside any <table> (a fragment, or markup the parser lost
            # the table of) still separates its cells.
            if not self._rows:
                self._rows.append(0)
            self._rows[-1] = 0
            self.out.append("\n")
            return
        if tag in ("td", "th"):
            if self._rows and self._rows[-1] > 0:
                self.out.append(_CELL)
            if self._rows:
                self._rows[-1] += 1
            self._cell_depth += 1
            return
        if tag == "pre":
            self._pre += 1
        if tag == "li":
            self.out.append(" " if self._cell_depth else "\n- ")
        elif tag in self._blocks:
            # Inside a cell a block is a space, not a line: <td><p>1,234</p></td>
            # broken onto its own line separates a figure from its row label.
            self.out.append(" " if self._cell_depth else "\n")

    def handle_startendtag(self, tag, attrs):
        if self._skip is None and tag in ("br", "hr"):
            self.out.append(" " if self._cell_depth else "\n")

    def handle_endtag(self, tag):
        if self._skip is not None:
            if tag == self._skip:
                self._skip_depth -= 1
                if self._skip_depth <= 0:
                    self._skip = None
            return
        if tag in ("td", "th"):
            self._cell_depth = max(0, self._cell_depth - 1)
            return
        if tag == "table" and self._rows:
            self._rows.pop()
        if tag == "pre":
            self._pre = max(0, self._pre - 1)
        # A row or an item ends where the next begins. Closing them with a line
        # break as well put a blank line between every row of a table, and a
        # table whose rows are not adjacent is no longer read as one table.
        if tag in ("tr", "li"):
            return
        if tag in self._blocks and tag not in _VOID:
            self.out.append(" " if self._cell_depth else "\n")

    def handle_data(self, data):
        if self._skip is not None:
            return
        if self._pre:
            self.out.append(data.replace(" ", _PRE_SPACE).replace("\t", _PRE_TAB)
                            .replace("\r\n", "\n").replace("\n", _PRE_NEWLINE))
        else:
            self.out.append(re.sub(r"\s+", " ", data.replace("\u00a0", " ")))


def html_to_text(html: str, *, blocks: frozenset = frozenset()) -> str:
    """Readable text from HTML, using only the standard-library parser.

    Hidden is NOT dropped. A terms page that folds its clauses into accordions
    hides them with `display:none` until clicked, and a reader that skipped
    hidden text would skip the ban on robots with it.

    `blocks`: tags read as blocks too, by a reader that needs their ends (the
    industry library's amount reader reads a button as one); every other
    reader's text is the same without them.
    """
    parser = _TextParser(blocks)
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # malformed markup: keep what was parsed
        pass
    text = "".join(parser.out)
    lines = []
    for line in text.split("\n"):
        # A row's empty first cell stays as a leading "|": it is the column a
        # header row's years sit over, and dropping it shifts every figure left.
        lines.append(re.sub(r"[ \t]{2,}", " ", line).strip())
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return (text.replace(_PRE_SPACE, " ").replace(_PRE_TAB, "\t")
            .replace(_PRE_NEWLINE, "\n"))


# ------------------------------------------------------------------ confirm

@dataclass
class Confirmation:
    ok: bool
    year: int | None
    checks: dict = field(default_factory=dict)   # {"year","full","entity"}: {"pass","detail"}
    reasons: list[str] = field(default_factory=list)


# Smallest a FULL document of each kind can plausibly be: pages when the page
# count is known, characters otherwise. A summary annual report or a highlights
# brochure runs to a few pages; the shortest full annual reports in scope run
# to several dozen. A floor is a backstop for the summary that does not call
# itself one, not the main test — that is the wording check below.
#
# One floor per kind (amendment B), because one floor for all of them is wrong
# in both directions at once: a results announcement or a rating agency's press
# release is legitimately two pages, and an annual report's floor would send
# every one of them to an analyst, while an ESG "highlights" leaflet clears any
# floor low enough to admit the press release. Judgement values, not measured
# against a corpus of real filings; each is set below the shortest full
# document of its kind an analyst would accept.
FULL_FLOORS: dict[str, tuple[int, int]] = {
    "annual_report": (40, 60_000),
    "audited_financials": (12, 25_000),
    "interim_report": (6, 8_000),
    "results_announcement": (1, 1_500),
    "investor_presentation": (8, 2_500),
    "earnings_call": (3, 8_000),
    "esg_report": (12, 20_000),
    "governance_report": (4, 8_000),
    "credit_rating": (1, 1_200),
    "prospectus": (30, 60_000),
    # Ruling R2: an industry report from open search. Eight pages is below the
    # shortest outlook or sector review a credit analyst would cite, and above
    # the one- and two-page flyers, press releases and "key findings" sheets a
    # publisher posts beside the report to sell it. Confirmed by
    # `confirm_industry_report`, never `confirm_document`: it has no entity.
    "industry_report": (8, 16_000),
}

# The kinds whose year is read from a date or a results label as well as from a
# period-end phrase: a presentation, an announcement, a call and a rating action
# are dated rather than titled with a period, and an interim report is titled
# with its quarter.
_DATED_KINDS = frozenset({"investor_presentation", "results_announcement", "earnings_call",
                          "credit_rating", "interim_report"})

_MONTHS = (r"(?:january|february|march|april|may|june|july|august|september|october"
           r"|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)")
_Y = r"((?:19|20)\d{2})"
_Y2 = r"(?:\s*[/-]\s*((?:19|20)?\d{2}))?"   # "2024/25", "2024-2025": the later year
_REPORT_WORDS = (r"(?:annual\s+report(?:\s+and\s+accounts)?|annual\s+financial\s+report"
                 r"|report\s+and\s+accounts|annual\s+accounts|integrated\s+(?:annual\s+)?report"
                 r"|universal\s+registration\s+document|form\s+10-k|form\s+20-f"
                 r"|gesch[äa]ftsbericht|jahresbericht|jahresabschluss|konzernabschluss"
                 r"|rapport\s+(?:financier\s+)?annuel|document\s+d'enregistrement\s+universel"
                 r"|informe\s+(?:financiero\s+)?anual|cuentas\s+anuales"
                 r"|relazione\s+(?:finanziaria\s+)?annuale|jaarverslag|jaarrekening"
                 r"|[åa]rsredovisning|[åa]rsrapport|[åa]rsberetning|vuosikertomus"
                 r"|relat[óo]rio\s+(?:e\s+contas|anual)|raport\s+(?:roczny|anual)"
                 r"|v[ýy]ro[čc]n[íi]\s+zpr[áa]va|التقرير السنوي)")

# (pattern, weight). Period-end and title phrases are what a report says about
# its own year; "FY26" is as often guidance as a title, so it counts for less.
_YEAR_PATTERNS: list[tuple[re.Pattern[str], float]] = [
    (re.compile(rf"\b(?:financial\s+|fiscal\s+)?(?:year|period|months)\s+ended\s+(?:on\s+)?"
                rf"(?:(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?)?{_MONTHS}\.?,?\s*"
                rf"(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s*)?)?{_Y}\b", re.I), 1.0),
    (re.compile(rf"\bas\s+(?:at|of)\s+(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?{_MONTHS}\.?\s*"
                rf"(?:\d{{1,2}},?\s*)?{_Y}\b", re.I), 1.0),
    (re.compile(rf"{_REPORT_WORDS}\s*(?:for\s+(?:the\s+)?(?:year\s+)?)?(?:fy\s?)?{_Y}{_Y2}",
                re.I), 1.0),
    (re.compile(rf"\b(?:fy\s?)?{_Y}{_Y2}\s+{_REPORT_WORDS}", re.I), 1.0),
    (re.compile(rf"\bgesch[äa]ftsjahr(?:es)?\s+{_Y}{_Y2}", re.I), 1.0),
    (re.compile(rf"{_Y}\s*年\s*(?:度|年度报告|年度報告|年报|年報|\d{{1,2}}\s*月期)"), 1.0),
    (re.compile(rf"(?:至|截至|截止)\s*{_Y}\s*年\s*\d{{1,2}}\s*月\s*\d{{1,2}}\s*日"), 1.0),
    (re.compile(rf"{_Y}\s*[.년]\s*\d{{1,2}}\s*[.월]\s*\d{{1,2}}\s*일?\s*까지"), 1.0),
    (re.compile(rf"للسنة المنتهية في[^\n]{{0,30}}?{_Y}"), 1.0),
    (re.compile(r"\bfy\s?'?((?:19|20)?\d{2})(?:\s*[/-]\s*((?:19|20)?\d{2}))?\b", re.I), 0.5),
]
# A presentation is dated rather than titled with a period, so for that kind
# alone a date and a results label count.
_PRESENTATION_YEAR = [
    (re.compile(rf"\b(?:q[1-4]|[1-4]q|h[12]|[12]h|9m|full[-\s]year|half[-\s]year|interim"
                rf"|annual|preliminary)\s*(?:results\s*)?'?{_Y}\b", re.I), 1.0),
    (re.compile(rf"\b(?:fy\s?)?{_Y}\s+(?:full[-\s]year\s+|annual\s+|interim\s+|half[-\s]year\s+)?"
                rf"(?:results|investor\s+presentation|investor\s+day|capital\s+markets\s+day"
                rf"|earnings)", re.I), 1.0),
    (re.compile(rf"\b\d{{1,2}}\s+{_MONTHS}\.?\s+{_Y}\b|\b{_MONTHS}\.?\s+\d{{1,2}},\s*{_Y}\b",
                re.I), 0.5),
]


def _year_value(first: str | None, second: str | None) -> int | None:
    """The later year of a span ("2024/25", "2024-2025"), else the year.

    A second number counts only as the year after the first. Otherwise
    "Annual Report 2025-03-31" would read "03" as the end of a span and report
    on 2003.
    """
    if not first:
        return None
    year = int("20" + first if len(first) == 2 else first)
    if second:
        later = int(str(year)[:2] + second if len(second) == 2 else second)
        if later == year + 1:
            return later
    return year


def report_year(text: str, kind: str, *, now: datetime | None = None) -> int | None:
    """The year a document reports on, or None when it does not say.

    The most supported year, the later one on a tie. A financial statement
    names its own year and the comparative year about equally often, and the
    later of the two is the year being reported; a year past next year is not a
    reporting year at all, it is a target ("Vision 2030").
    """
    ceiling = (now or datetime.now(timezone.utc)).year + 1
    votes: Counter[int] = Counter()
    patterns = list(_YEAR_PATTERNS)
    if kind in _DATED_KINDS:
        patterns += _PRESENTATION_YEAR
    for pattern, weight in patterns:
        for match in pattern.finditer(text):
            groups = [g for g in match.groups() if g is not None]
            first = groups[0] if groups else None
            second = groups[1] if len(groups) > 1 else None
            year = _year_value(first, second)
            if year is not None and 1990 <= year <= ceiling:
                votes[year] += weight
    if not votes:
        return None
    best = max(votes.values())
    return max(year for year, count in votes.items() if count == best)


# A document that calls ITSELF a summary, checked on its title lines only:
# "Annual Review" and "Highlights" are also headings inside every full report,
# so read anywhere they would reject the reports they are meant to protect.
_SUMMARY_TITLE = re.compile("|".join([
    r"\bsummary\s+(?:annual\s+)?(?:report|financial\s+statements?|accounts)\b",
    r"\b(?:annual\s+report|report\s+and\s+accounts)\s*(?:(?:19|20)\d{2}(?:\s*/\s*\d{2,4})?)?"
    r"\s*[-:|\u2013\u2014]?\s*(?:summary|highlights|in\s+brief|at\s+a\s+glance)\b",
    r"\bhighlights\s+(?:of\s+the\s+)?(?:annual\s+)?report\b",
    r"\bannual\s+review\b(?!\s+of\b)",
    r"\b(?:abridged|condensed|summari[sz]ed)\s+(?:consolidated\s+)?(?:interim\s+)?"
    r"(?:annual\s+report|financial\s+statements?|accounts|report)\b",
    r"\byear\s+in\s+review\b",
    r"\bkurzbericht\b|\bkurzfassung\b|\bl'essentiel\b",
    r"決算短信|要約|摘要|요약",
]), re.I)
# Not the annual report at all, unless the title also says it is one.
_OTHER_DOCUMENT = re.compile("|".join([
    r"\binterim\s+(?:report|results|financial\s+(?:statements|report))\b",
    r"\bhalf[-\s]?year(?:ly)?\s+(?:report|results|financial)\b|\bquarterly\s+report\b",
    r"\bform\s+10-q\b|\bpreliminary\s+(?:results|announcement)\b",
    r"\b(?:sustainability|esg|corporate\s+(?:social\s+)?responsibility|csr|remuneration)"
    r"\s+report\b|\bproxy\s+statement\b|\bnotice\s+of\s+(?:the\s+)?annual\s+general\s+meeting\b",
    r"\bhalbjahresfinanzbericht\b|\bzwischenbericht\b|\bquartalsmitteilung\b"
    r"|\brapport\s+(?:financier\s+)?semestriel\b|\binforme\s+(?:semestral|trimestral)\b"
    r"|\brelazione\s+(?:finanziaria\s+)?semestrale\b|\bresoconto\s+intermedio\b"
    r"|\bhalfjaar(?:bericht|verslag)\b|\brelat[óo]rio\s+semestral\b",
    r"四半期報告書|半期報告書|半年度报告|季度报告|中期報告|中期报告|분기보고서|반기보고서",
]), re.I)
_ANNUAL_TITLE = re.compile(rf"{_REPORT_WORDS}|\b10-k\b|\b20-f\b|有価証券報告書|年度报告|年度報告"
                           rf"|年报|年報|사업보고서|\bfinancial\s+statements\b", re.I)
# Said by a summary about itself, anywhere in it.
_SUMMARY_BODY = re.compile("|".join([
    r"\b(?:does|do)\s+not\s+contain\s+sufficient\s+information\s+to\s+allow\s+(?:as\s+)?"
    r"(?:a\s+)?full\s+(?:an\s+)?understanding",
    r"\bthis\s+(?:is\s+(?:a|an|the)\s+)?(?:summary|abridged|condensed)\s+(?:annual\s+report"
    r"|report|financial\s+statements?|accounts|version)\b",
    r"\babridged\s+(?:accounts|financial\s+statements|balance\s+sheet)\b",
    r"\bfull\s+annual\s+report\b[^.\n]{0,80}\b(?:available|obtained|downloaded|accessed"
    r"|found)\b",
    # "annual" required: a full report says "for the full report of the
    # auditors, see page 120", and that is a cross-reference, not a confession.
    r"\b(?:for|see)\s+the\s+full\s+annual\s+report\b",
    r"摘要来自年度报告全文|摘要來自年度報告全文",
]), re.I)
_AUDITOR = re.compile("|".join([
    r"independent\s+auditor'?s'?\s+report|report\s+of\s+(?:the\s+)?independent\s+"
    r"(?:registered\s+public\s+accounting\s+firm|auditors?)|auditor'?s'?\s+report"
    r"|report\s+of\s+the\s+auditors?",
    r"best[äa]tigungsvermerk|rapport\s+des\s+commissaires\s+aux\s+comptes"
    r"|informe\s+de\s+auditor[íi]a|relazione\s+(?:della\s+societ[àa]\s+)?di\s+revisione"
    r"|controleverklaring|revisionsber[äa]ttelse|revisionsp[åa]tegning|tilintarkastuskertomus"
    r"|relat[óo]rio\s+(?:do\s+auditor|de\s+auditoria)|sprawozdanie\s+(?:niezale[żz]nego\s+)?"
    r"bieg[łl]ego\s+rewidenta|zpr[áa]va\s+(?:nez[áa]visl[ée]ho\s+)?auditora"
    r"|raportul\s+auditorului",
    r"監査報告書|审计报告|審計報告|核數師報告|감사보고서|تقرير مراجع الحسابات|تقرير المراجع المستقل",
]), re.I)

# Each further kind's own "less than the document" titles, read on the title
# lines only, for the reason given above: every full sustainability report has a
# "Highlights" page, so the word alone rejects nothing — the title has to say
# the DOCUMENT is the highlights. "Condensed" is deliberately absent for interim
# reports: condensed interim statements are the full interim report IAS 34
# describes, not a summary of one.
_LESS_THAN_TITLE: dict[str, re.Pattern[str]] = {
    "interim_report": re.compile(
        r"\b(?:interim|half[-\s]?year(?:ly)?|quarterly|q[1-4]|h[12])\s+(?:results\s+)?"
        r"(?:highlights|at\s+a\s+glance|in\s+brief|presentation)\b", re.I),
    "esg_report": re.compile(
        r"\b(?:sustainability|esg|responsibility|impact|climate)\s+(?:report\s+)?"
        r"(?:(?:19|20)\d{2}\s*)?[-:|–—]?\s*(?:highlights|summary|at\s+a\s+glance"
        r"|in\s+brief|fact\s?sheet)\b"
        r"|\bhighlights\s+(?:of\s+(?:the|our)\s+)?(?:sustainability|esg)\s+report\b", re.I),
    "governance_report": re.compile(
        r"\bgovernance\s+(?:report\s+)?(?:highlights|summary|at\s+a\s+glance|in\s+brief)\b",
        re.I),
    "earnings_call": re.compile(
        r"\b(?:call|earnings)\s+(?:summary|highlights|recap)\b|\bkey\s+takeaways\b"
        r"|\bsummary\s+of\s+(?:the\s+)?(?:earnings\s+|conference\s+)?call\b", re.I),
    "prospectus": re.compile(
        r"\bsummary\s+(?:of\s+the\s+)?prospectus\b|\bprospectus\s+summary\b", re.I),
    # What a publisher posts BESIDE the report to sell it, titled as what it is.
    # A teaser runs to twenty glossy pages often enough that the page floor
    # alone lets it through.
    "industry_report": re.compile(
        r"\bexecutive\s+summary\b|\bkey\s+(?:findings|highlights|takeaways)\b|\bhighlights\b"
        r"|\bat\s+a\s+glance\b|\bin\s+brief\b|\bbrochure\b|\bflyer\b|\bleaflet\b"
        r"|\binfographic\b|\bfact\s?sheet\b|\bpress\s+release\b|\bmedia\s+release\b"
        r"|\bnews\s+release\b|\bfor\s+immediate\s+release\b|\bsample\s+pages?\b"
        r"|\bpreview\b|\bteaser\b|\bsummary\s+(?:report|version|edition)\b", re.I),
}
# Said by a teaser about the report it is selling, anywhere in its first pages:
# the full report is somewhere else, for a price or a form.
_INDUSTRY_TEASER_BODY = re.compile(
    r"\b(?:purchase|buy|order)\s+(?:the|a|this|our)\s+(?:full|complete)\s+(?:report|study)\b"
    r"|\b(?:download|request|access|get)\s+(?:the|a|your)\s+(?:full|complete)\s+(?:report|study)\b"
    r"|\b(?:an?\s+)?(?:extract|excerpt)\s+(?:from|of)\s+(?:the|our)\s+(?:full|complete)\s+"
    r"(?:report|study)\b|\bsample\s+pages\b|\bthe\s+full\s+report\s+is\s+available\b"
    r"|\bavailable\s+(?:only\s+)?to\s+(?:paying\s+)?(?:subscribers|members|clients)\b", re.I)
# What the text must show to be the kind it was fetched as. A search for an
# earnings call transcript finds the call's slide deck as often as the
# transcript, and a deck filed as a transcript hands the memo slides where it
# expected management's answers to analysts' questions.
_READS_AS: dict[str, tuple[re.Pattern[str], str]] = {
    "interim_report": (re.compile(
        r"\binterim\b|\bhalf[-\s]?year|\bquarter(?:ly)?\b|\b(?:three|six|nine)\s+months\s+"
        r"ended\b|\bform\s+10-q\b|\bq[1-4]\b|\bh1\b|四半期|半期|半年度|季度|中期|분기|반기",
        re.I), "an interim or quarterly report"),
    "results_announcement": (re.compile(
        r"\bresults?\b|\bannounce\w*|\bearnings\b|決算|业绩|業績|실적", re.I),
        "a results announcement"),
    "earnings_call": (re.compile(
        r"\btranscript\b|^\s*operator\s*[:\-]|question[-\s]and[-\s]answer|\bq\s*&\s*a\b",
        re.I | re.M), "a call transcript"),
    "credit_rating": (re.compile(
        r"\b(?:rating|ratings)\b[^\n]{0,200}\b(?:outlook|affirm\w*|upgrad\w*|downgrad\w*"
        r"|assign\w*|watch)\b|\b(?:outlook|affirm\w*|upgrad\w*|downgrad\w*|assign\w*)\b"
        r"[^\n]{0,200}\b(?:rating|ratings)\b", re.I), "a credit rating report"),
}

# The cover, not the contents page. A full report's contents list "Directors'
# remuneration report" and "Sustainability report" a few lines further down,
# and reading those as the title would reject the report for its own chapters.
_TITLE_LINES = 12


def _title_region(text: str) -> list[str]:
    lines = [ln.strip()[:200] for ln in text[:6000].splitlines() if ln.strip()]
    return lines[:_TITLE_LINES]


_CONTENTS_LINE = re.compile(r"^(?:table\s+of\s+)?contents?$|^inhalt(?:sverzeichnis)?$|^sommaire$",
                            re.I)
# The cover of an industry report: its first lines, up to its contents page.
_COVER_LINES = 4


def _industry_cover(text: str) -> list[str]:
    """An industry report's own title lines, which end where its contents
    begin. Its contents list "Executive summary" and "Key findings" as the
    report's first chapters; read as the title, every full report would be
    rejected as the summary it contains."""
    cover: list[str] = []
    for line in _title_region(text):
        if _CONTENTS_LINE.match(line.strip()):
            break
        cover.append(line)
        if len(cover) >= _COVER_LINES:
            break
    return cover


def _full_check(text: str, kind: str, page_count: int | None) -> tuple[bool, str]:
    if kind in ("annual_report", "audited_financials"):
        title = _title_region(text)
        for line in title:
            if _SUMMARY_TITLE.search(line):
                return False, f"the document calls itself a summary ('{line[:120]}')"
        if not any(_ANNUAL_TITLE.search(line) for line in title):
            other = next((line for line in title if _OTHER_DOCUMENT.search(line)), None)
            if other:
                return False, f"the document is not an annual report ('{other[:120]}')"
        m = _SUMMARY_BODY.search(text)
        if m:
            return False, f"the document says it is not the full report ('{m.group(0)[:120]}')"
    if kind == "audited_financials" and not _AUDITOR.search(text):
        return False, "no auditor's report found, so these are not the audited statements"
    less = _LESS_THAN_TITLE.get(kind)
    if less is not None:
        title = _industry_cover(text) if kind == INDUSTRY_KIND else _title_region(text)
        for line in title:
            if less.search(line):
                return False, f"the document calls itself less than the full document ('{line[:120]}')"
    if kind == INDUSTRY_KIND:
        m = _INDUSTRY_TEASER_BODY.search(text[:20_000])
        if m:
            return False, f"the document says the full report is elsewhere ('{m.group(0)[:120]}')"
    reads_as = _READS_AS.get(kind)
    if reads_as is not None and not reads_as[0].search(text[:200_000]):
        return False, f"the document does not read as {reads_as[1]}"
    pages, chars = FULL_FLOORS[kind]
    if page_count is not None:
        if page_count < pages:
            return False, (f"{page_count} pages, under the {pages}-page floor for a full "
                           f"{kind.replace('_', ' ')}")
        return True, f"{page_count} pages"
    size = len(text)
    if size < chars:
        return False, (f"{size:,} characters, under the {chars:,}-character floor for a full "
                       f"{kind.replace('_', ' ')}")
    return True, f"{size:,} characters"


def confirm_document(text: str, *, kind: str, legal_name: str, identifiers: list[str],
                     min_year: int, page_count: int | None) -> Confirmation:
    """Year, full report, matching entity — all three must pass (§3 step 6)."""
    if kind not in FULL_FLOORS:
        # Loud, not a fallback: a misspelt kind would otherwise send every
        # document of that kind to an analyst and nobody would know why.
        raise ValueError(f"unknown document kind '{kind}'")
    if kind == INDUSTRY_KIND:
        # An industry report names no entity, so the entity check would fail
        # every one of them, quietly, as "not the document".
        raise ValueError("an industry report has no entity to match; confirm it with "
                         "confirm_industry_report")
    body = unicodedata.normalize("NFKC", text or "")

    year = report_year(body, kind)
    if year is None:
        year_check = {"pass": None, "detail": "the document does not state the year it reports "
                                              "on"}
    elif year < int(min_year):
        year_check = {"pass": False, "detail": f"the document is for {year}; {min_year} or "
                                               "later is required"}
    else:
        year_check = {"pass": True, "detail": f"reports on {year}"}

    full_pass, full_detail = _full_check(body, kind, page_count)
    proof = document_names_entity(body, legal_name=legal_name, identifiers=identifiers)
    checks = {"year": year_check,
              "full": {"pass": full_pass, "detail": full_detail},
              "entity": {"pass": proof.ok, "detail": proof.reason}}
    reasons = [c["detail"] for c in checks.values() if c["pass"] is not True]
    return Confirmation(ok=not reasons, year=year, checks=checks, reasons=reasons)


# ------------------------------------------------------- an industry report

INDUSTRY_KIND = "industry_report"

# How far into a report its subject is looked for: the cover, the contents and
# the opening chapter. A report ABOUT steel says so there; one that mentions
# steel on page 40 is about something else.
_FIRST_PAGES_CHARS = 12_000
# Words a name is made of that say nothing about which industry it is: the
# joining words, and the words every industry's or sector's name and every
# report's title share. A judgement list, extended from the review's examples:
# on one of these a "Global Business Outlook" was filed as a Security Services
# report and a "Higher Education Outlook" as a Hospitals and Clinics one.
_NAME_STOPWORDS = frozenset({
    "and", "the", "of", "for", "other", "general", "services", "service", "industry",
    "industries", "sector", "sectors", "products", "related", "activities", "allied", "misc",
    "miscellaneous", "business", "businesses", "global", "market", "markets", "outlook",
    "report", "reports", "review", "group", "groups", "international", "national", "world",
    "regional", "solutions", "management", "development", "manufacturing", "production",
    "distribution", "trading", "data", "entity", "holding", "holdings", "investment",
    "investments", "professional", "support", "listed",
    # The adjectives and nouns a name shares with macroeconomic text. "Real"
    # filed a Global Economic Outlook as a Real Estate Development report on
    # the words "real GDP"; "higher" a steel outlook as a Higher Education one.
    "real", "higher", "public", "private", "new", "total", "gross", "net", "domestic",
    "foreign", "retail", "wholesale", "primary", "secondary", "light", "heavy", "basic",
    "special", "speciality", "specialty", "commercial", "consumer", "industrial",
    # The words a publisher's or a place's name ends in. Folded to its
    # singular, "Dubai International Financial Centre" on a cover was a word of
    # Data Centres, and "Gulf Publishing House" one of Exchange Houses.
    "centre", "centres", "center", "centers", "house", "houses", "hub", "hubs", "office",
    "offices", "park", "parks", "zone", "zones", "city", "cities"})


def plain_words(text: str) -> str:
    """Lower-case, "&" read as "and", punctuation and runs of space folded, so
    "Oil & Gas" and "oil and gas" are one phrase."""
    text = unicodedata.normalize("NFKC", text or "").lower().replace("&", " and ")
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


_plain = plain_words


def topic_phrases(name: str) -> str:
    """An industry or sector name as it is looked for: "Power Generation (IPP)"
    is looked for as "power generation", the bracket being the master's gloss."""
    return _plain(re.sub(r"\([^)]*\)", " ", name or ""))


def name_keywords(*names: str) -> list[str]:
    """The words of the industry and sector names that say which industry it
    is: four letters or more, none of the words every name shares. The
    industry master holds names only, so these stand in for its keywords.
    A word the name NEGATES is none of them: "Non-food Retail" is told apart
    by "food" alone otherwise, and took a food retail report."""
    words: list[str] = []
    for name in names:
        phrase = topic_phrases(name)
        negated = set(re.findall(r"\bnon\s+(\w+)", phrase))
        for word in phrase.split():
            if len(word) >= 4 and word not in _NAME_STOPWORDS and word not in negated \
                    and word not in words:
                words.append(word)
    return words


def fold_word(word: str) -> str:
    """A word in its singular, so "hotel" and "hotels", "clinic" and "clinics",
    "industry" and "industries", "glass" and "glasses" are one word: "UAE
    Hotel Market Review 2026" was refused for Hotels and Resorts on its
    singular. Applied to both sides of every comparison, so a fold that is
    not English ("series" to "sery") still compares equal with itself. Not
    an "ss" ending ("glass" stays "glass") and nothing of three letters or
    fewer ("gas" stays "gas"). A few industry words are folded by name
    (`_FOLD_ALIASES`): "telecoms" is "telecom", "rail" "railway"."""
    if len(word) <= 3 or not word.isalpha():
        return word
    if word in _FOLD_ALIASES:
        return _FOLD_ALIASES[word]
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("sses"):
        word = word[:-2]
    elif word.endswith(("ches", "shes", "xes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    return _FOLD_ALIASES.get(word, word)


def _without_ing(word: str) -> str:
    """A REPORT's folded word without its "-ing", when four letters or more
    are left (round 4): "banking" is "bank", so a "UAE Banking Sector Outlook"
    is a Banks report again — off topic by its title word, its body's "banks"
    no longer counting, it was refused. Read on the report's side only: an
    industry's own "-ing" word stays whole, or "Cleaning and Support Services"
    would be a word of every "Clean Energy" title and "Civil Contracting" of
    every "Contract Logistics" one. "Mining" and "rating" stay whole."""
    if word.endswith("ing") and len(word) - 3 >= 4 and word.isalpha():
        word = word[:-3]
    return _FOLD_ALIASES.get(word, word)


# The industry words whose forms no ending rule joins (round 4), each folded to
# one: "refining" is not "refinery" by its ending, and "rail" not "railway".
_FOLD_ALIASES = {"telecommunications": "telecom", "telecommunication": "telecom",
                 "telecoms": "telecom", "railways": "railway", "rail": "railway",
                 "rails": "railway", "refinery": "refinery", "refineries": "refinery",
                 "refining": "refinery"}


def _folded(text: str) -> str:
    return " ".join(fold_word(w) for w in _plain(text).split())


def _topic_check(text: str, *, industry_name: str, sector_name: str,
                 keywords: list[str], publisher: str = "",
                 publisher_names: tuple[str, ...] = ()) -> tuple[bool, str]:
    """R2: ABOUT the industry. The INDUSTRY's own name of two words or more,
    as a phrase, in the title or the first pages; or one word — a
    distinctive word of the name, or a name that is one word — on the
    report's TITLE LINE, or the subtitle line under it (`read_cover`). A
    single word is held to that line because a word such as "power",
    "security" or "bank" is in the body of reports about almost anything:
    "real GDP" on page three filed a Global Economic Outlook as a Real Estate
    Development report, "the central bank" one as a Banks report, and read
    anywhere in the twelve-line title region, "World Bank Group" under the
    title and "Food security" on a contents line did the same. A publisher's,
    banner or imprint line never counts. The sector's name is never enough
    on its own: a sector holds many industries, and one word of "Healthcare
    and Education" in its title filed a higher-education outlook into a
    hospital's case. `keywords` count only where they are words of the
    industry's own name (the master holds names, so those are its keywords).
    Singular and plural are one word throughout (`fold_word`)."""
    cover = read_cover(text, publisher, publisher_names)
    title = "" if cover.fallback else _folded(f"{cover.title}\n{cover.subtitle}")
    # the title's words again without their "-ing" (`_without_ing`): one word
    # of the name may be read in either form, never the name's own made shorter
    title = f"{title}\n{' '.join(_without_ing(w) for w in title.split())}" if title else ""
    opening = _folded(text[:_FIRST_PAGES_CHARS])
    phrase = _folded(topic_phrases(industry_name))
    if phrase and len(phrase.split()) >= 2 and re.search(rf"\b{re.escape(phrase)}\b", opening):
        return True, f"names the industry ({industry_name}) in its title or first pages"
    if phrase and len(phrase.split()) == 1 and re.search(rf"\b{re.escape(phrase)}\b", title):
        return True, f"names the industry ({industry_name}) in its title"
    # folded word -> the word as the industry's name spells it, for the detail
    own = {fold_word(w): w for w in name_keywords(industry_name)}
    words = [w for w in dict.fromkeys([*own, *(fold_word(_plain(k)) for k in keywords)])
             if w in own]
    for word in words:
        if re.search(rf"\b{re.escape(word)}\b", title):
            return True, f"'{own[word]}', a word of the industry's name, is in its title"
    return False, (f"neither the industry's name ({industry_name}) is in its title or first "
                   "pages, nor a distinctive word of it in its title, so it is not about the "
                   "industry"
                   + (f" (the sector, {sector_name}, alone is not enough)" if sector_name
                      else ""))


# The year a report FORECASTS, never the one it was published in: an outlook
# names its target year more often than its own, and counted by votes a 2019
# outlook's "forecast for 2026" filed it as a 2026 report. Removed before any
# year is read.
_FORECAST_YEAR = re.compile(
    rf"\b(?:forecasts?|forecasted|projections?|projected|predicted|expected|estimated"
    rf"|estimates?|outlook|targets?|targeted|scenarios?|horizon)\s+(?:[a-z]+\s+){{0,2}}?"
    rf"(?:for|to|until|till|through|in|by|of)\s+(?:the\s+)?(?:year\s+|end\s+of\s+)?{_Y}"
    rf"(?:\s*[/-]\s*(?:19|20)?\d{{2}})?\b"
    rf"|\b(?:by|until|till|through|towards?|out\s+to|up\s+to)\s+(?:the\s+)?"
    rf"(?:year\s+|end\s+of\s+)?{_Y}\b"
    rf"|\b{_Y}(?:[ef](?![\w-])|\s?\((?:e|f|est\.?|estimated?|forecast|projected|p)\))",
    re.I)
# A report's own imprint: where its publication is dated. Read on the cover
# lines whatever they say, and elsewhere in the first pages only on a line
# that begins as an imprint does — "published by the agency in 2024" in a
# chapter's second sentence is somebody else's publication.
_IMPRINT_COVER = re.compile(r"©|\(c\)|\bcopyright\b|\bpublished\b|\bpublication\s+date\b"
                            r"|\bdate\s+of\s+publication\b|\bissued\b|\breleased\b|\bdated\b",
                            re.I)
_IMPRINT_LINE = re.compile(r"^\s*(?:©|\(c\)|copyright\b|first\s+published\b"
                           r"|published\s+(?:by|in|on)\b|publication\s+date\b"
                           r"|date\s+of\s+publication\b)", re.I)
_ANY_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def _years(text: str, ceiling: int) -> list[int]:
    return [y for y in (int(m) for m in _ANY_YEAR.findall(text)) if 1990 <= y <= ceiling]


def publication_year(text: str, *, metadata_years: list[int] | tuple = (),
                     now: datetime | None = None) -> tuple[int | None, str]:
    """An industry report's period: the year it was PUBLISHED (R2 "recent"),
    and what said so. In this order, each only when the one before it says
    nothing: the file's own metadata dates; a copyright or publication line;
    a year in its title; the latest year it mentions. Never a year in the
    future, and never a year in a forecast phrasing ("forecast for 2026", "by
    2030", "outlook to 2028", "2026E"): what a report forecasts is not when
    it was written. (None, "") when it says nothing."""
    ceiling = (now or datetime.now(timezone.utc)).year
    for year in metadata_years or ():
        if 1990 <= int(year) <= ceiling:
            return int(year), "the date the file itself records"
    plain = _FORECAST_YEAR.sub(" ", text or "")
    cover = _title_region(plain)
    for line in [*(ln for ln in cover if _IMPRINT_COVER.search(ln)),
                 *(ln for ln in plain[:_FIRST_PAGES_CHARS].splitlines()
                   if _IMPRINT_LINE.match(ln))]:
        years = _years(line, ceiling)
        if years:
            return max(years), f"its publication line ('{' '.join(line.split())[:120]}')"
    years = [y for line in _industry_cover(plain) for y in _years(line, ceiling)]
    if years:
        return max(years), "the year in its title"
    years = _years(plain, ceiling)
    if years:
        return max(years), "the latest year it mentions"
    return None, ""


# Words a publisher's own name is made of beside its domain's: a line, or a
# page's title, made of these and the domain's words is the publisher's name,
# and names no report.
CORPORATE_WORDS = frozenset({"the", "group", "ltd", "limited", "inc", "llc", "plc", "gmbh", "co",
                             "company", "partners", "and", "of"})
# The words an ORGANISATION's name ends in, whoever's host it is: "World Bank
# Group", "Kuwait Financial Centre", "Gulf Commercial Bank". On a cover such a
# line is whose report it is, not what it is about: as the subtitle, "World
# Bank Group" made an economic outlook a Banks report.
_ORGANISATION_END = frozenset({
    "group", "ltd", "limited", "inc", "llc", "plc", "pjsc", "psc", "gmbh", "company", "partners",
    "corporation", "corp", "centre", "center", "bank", "authority", "ministry", "council",
    "chamber", "agency", "fund", "institute", "association", "foundation", "commission"})
# A cover line that says who published the report, or when: never its title.
_IMPRINT_TITLE = re.compile(
    r"^\s*(?:©|\(c\)|copyright\b|(?:first\s+)?published\b|publication\s+date\b|date\s+of\s+"
    r"publication\b|prepared\s+by\b|printed\s+(?:by|in)\b|produced\s+by\b|issued\s+by\b"
    r"|an?\s+(?:report|study|publication)\s+by\b|by\s)", re.I)
# A series or banner line: this short, with no year, in capitals or run as a
# header across the opening pages ("INDUSTRY INSIGHT", "SECTOR REPORT").
_BANNER_WORDS = 3
# A PUBLISHER's name, whatever its domain spells (round 4, F9): a cover line
# of `_PUBLISHER_LINE_WORDS` words or fewer ending in one of these. Judged
# by its domain's words alone, "Ferrum Research" at frx.example was the
# report's title, every page whose title ended in the publisher's name then
# "named" the report, no landing check was made, and it was filed.
_PUBLISHER_END = frozenset({
    "research", "consulting", "partners", "advisors", "advisory", "analytics", "insights",
    "intelligence", "group", "ltd", "limited", "inc", "llc", "llp", "plc", "associates",
    "capital", "institute", "council", "association", "federation", "ministry", "authority",
    "bank", "fund", "centre", "center", "agency", "bureau", "office"})
_PUBLISHER_LINE_WORDS = 4
# A DATE line (round 4, F1 and F5): a calendar date — a month and its year,
# with or without the day; or a numeric one, "2026-03", "15/03/2026" — with no
# other words beside it than a header's or the publisher's. Never the title:
# preferred for its year, "Sector Report | March 2026" above the cover's real
# title was the title, the landing check searched "sector report march", and
# the page selling "Global Steel Outlook 2026" was never asked for.
_DATE_IN_LINE = re.compile(
    rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?)?{_MONTHS}\.?,?\s+"
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s+)?(?:19|20)\d{{2}}(?!\d)"
    r"|(?<![\d/.-])(?:19|20)\d{2}[-/.](?:0?[1-9]|1[0-2])(?:[-/.]\d{1,2})?(?![\d/])"
    r"|(?<![\d/.-])\d{1,2}[-/.]\d{1,2}[-/.](?:19|20)\d{2}(?!\d)"
    r"|(?<![\d/.-])(?:0?[1-9]|1[0-2])[-/](?:19|20)\d{2}(?![\d/-])", re.I)
# The words a dated header carries beside its date.
_HEADER_WORDS = frozenset({
    "report", "reports", "sector", "sectoral", "industry", "industries", "market", "markets",
    "research", "insight", "insights", "update", "updates", "edition", "issue", "briefing",
    "bulletin", "note", "notes", "monthly", "quarterly", "weekly", "daily", "annual", "special",
    "commentary", "flash", "alert", "newsletter", "analysis", "series", "paper", "brief",
    "digest", "snapshot", "published", "publication", "date", "dated", "released", "issued",
    "updated", "as", "at", "of", "on", "the", "in", "for", "and", "no", "vol", "volume"})
# A SENTENCE: a cover line that runs on into the report's body. With nothing
# above it reading as a title, the opening sentence ("The central bank kept
# its policy rate unchanged...") was the title, and its one word "bank" put a
# Global Economic Outlook on topic for Banks (round 4, F10).
_SENTENCE_END = re.compile(r"[a-z]{3,}[.!?](?=\s+[A-Z]|\s*$)")
_SENTENCE_WORDS = 6


def publisher_words(host: str) -> frozenset[str]:
    """The words a publisher's name is written in, from its host: the first
    label of its registrable domain's words ("ferrum-research.example" reads
    "ferrum", "research"), with the corporate words beside them. Empty when the
    host is not known, and then no line is judged the publisher's by them."""
    label = (host or "").lower().removeprefix("www.").split(".", 1)[0]
    words = frozenset(_plain(label.replace("-", " ")).split())
    return words | CORPORATE_WORDS if words else frozenset()


# A cover line longer than this is the report's first sentence, not its title.
_TITLE_MAX_WORDS = 20


def _title_like(line: str) -> bool:
    return 2 <= len(re.findall(r"[^\W\d_]{2,}", line)) <= _TITLE_MAX_WORDS


def _publisher_line(line: str, publisher: frozenset[str]) -> bool:
    """The publisher's name alone, by its host's words (the rule
    `industry.page_title_stems` judges a page's title by)."""
    words = set(_plain(line).split())
    return bool(publisher and words and words <= publisher)


def _organisation_line(line: str) -> bool:
    """An organisation's name, by the word it ends in: short, with no year."""
    words = _plain(line).split()
    return 0 < len(words) <= 6 and not _ANY_YEAR.search(line) and words[-1] in _ORGANISATION_END


def _named_publisher(line: str, names: frozenset[str] = frozenset()) -> bool:
    """A publisher's name whatever its domain spells (F9): four words or
    fewer ending in a word publishers' names end in, or one of the names the
    publisher's own pages give it (`names`: its og:site_name, the suffix its
    page titles repeat), in plain words."""
    words = _plain(line).split()
    if not words or _ANY_YEAR.search(line):
        return False
    if " ".join(words) in names:
        return True
    return len(words) <= _PUBLISHER_LINE_WORDS and words[-1] in _PUBLISHER_END


def _date_line(line: str, publisher: frozenset[str],
               names: frozenset[str] = frozenset()) -> bool:
    """A calendar date, alone or beside a header's or the publisher's words:
    "March 2026", "Sector Report | March 2026", "Ferrum Research — 2026-03"."""
    if not _DATE_IN_LINE.search(line):
        return False
    rest = " ".join(w for w in _plain(_DATE_IN_LINE.sub(" ", line)).split() if not w.isdigit())
    if not rest or all(w in _HEADER_WORDS or w in publisher for w in rest.split()):
        return True
    return _named_publisher(rest, names)


def _sentence_line(line: str) -> bool:
    return len(line.split()) > _TITLE_MAX_WORDS or (
        len(line.split()) >= _SENTENCE_WORDS and bool(_SENTENCE_END.search(line)))


def _banner_line(line: str, text: str) -> bool:
    words = re.findall(r"[^\W_]+", line)
    if not words or len(words) > _BANNER_WORDS or _ANY_YEAR.search(line):
        return False
    letters = [ch for ch in line if ch.isalpha()]
    if letters and all(ch.isupper() for ch in letters):
        return True
    same = " ".join(line.split()).casefold()
    return sum(1 for ln in text[:_FIRST_PAGES_CHARS].splitlines()
               if " ".join(ln.split()).casefold() == same) >= 2


@dataclass(frozen=True)
class CoverReading:
    """An industry report's cover, read line by line (K-H4, round 4 F1):
    `title`, the line its title is read from (with the title-like line above
    it in the title block, when its title wraps over two); `subtitle`, the
    cover line after it when that is neither a publisher's, an
    organisation's, a banner, a date nor an imprint line; `others`, the
    title block's other title lines and its banners, which a landing check
    searches for after the title; `known`, every cover line that reads as a
    title and is neither an imprint line nor the publisher's name by its
    host's words — what a wall may know the report by, since a stem only
    widens what a wall covers; `publishers`, the lines read as a publisher's
    name (F9), whose words name no report; and `fallback`, true when nothing
    in the title block reads as a title or a banner and the title is only a
    name for the report, never read for its topic."""
    title: str = ""
    subtitle: str = ""
    others: tuple[str, ...] = ()
    fallback: bool = False
    known: tuple[str, ...] = ()
    publishers: tuple[str, ...] = ()


def read_cover(text: str, publisher: str = "",
               names: tuple[str, ...] | frozenset[str] = ()) -> CoverReading:
    """The cover of an industry report, its title chosen as K-H4 rule 1 and
    round 4's F1 say. Imprint lines, the publisher's name — by its host's
    words, by the word a publisher's name ends in, or by `names`, those its
    own pages give it (F9) — an organisation's, a date line and a series
    banner are not a title line. The TITLE BLOCK runs from the cover's first
    title or banner line to the first imprint, date or sentence line after
    it, and the title is never taken from beyond it: of its title lines, the
    first carrying a year, else the first; with none, its longest banner of
    two words or more. Taken from beyond it, a cover title in capitals
    ("STEEL OUTLOOK", a banner by the rule) left the report known by its
    subtitle or its first body sentence alone, and the page selling "Steel
    Outlook 2026" covered nothing. A title line preceded in the block by a
    title-like line with no year, not a banner, is a title wrapped over two
    lines, and read as one (both lines' words count): read as the line with
    the year alone, "The Global Steel Industry" / "Outlook for 2026 and
    Beyond" was not a steel report."""
    text = text or ""
    cover = [" ".join(line.split())[:300] for line in _industry_cover(text)]
    words = publisher_words(publisher)
    known_names = frozenset(_plain(n) for n in names if _plain(n))
    kinds: list[str] = []
    for line in cover:
        if _IMPRINT_TITLE.match(line):
            kinds.append("imprint")
        elif _publisher_line(line, words):
            kinds.append("publisher")
        elif _named_publisher(line, known_names):
            kinds.append("named_publisher")
        elif _organisation_line(line):
            kinds.append("organisation")
        elif _date_line(line, words, known_names):
            kinds.append("date")
        elif _sentence_line(line):
            kinds.append("sentence")
        elif _banner_line(line, text):
            kinds.append("banner")
        else:
            kinds.append("title" if _title_like(line) else "plain")
    start = next((i for i, kind in enumerate(kinds) if kind in ("title", "banner")), len(cover))
    # A dated header, or a year alone, ABOVE the first title line is a header,
    # skipped; below it, the block's end. An imprint line or a sentence ends
    # the block wherever it stands: nothing after one is the cover's title.
    end = next((i for i, (line, kind) in enumerate(zip(cover, kinds))
                if kind in ("imprint", "sentence") or (i > start and (
                    kind == "date" or (kind == "plain" and _ANY_YEAR.search(line))))),
               len(cover))
    block = range(start, end) if start < end else range(0)
    titles = [i for i in block if kinds[i] == "title"]
    banners = [i for i in block if kinds[i] == "banner" and _title_like(cover[i])]
    dated = [i for i in titles if _ANY_YEAR.search(cover[i])]
    chosen = dated[0] if dated else (titles[0] if titles else None)
    if chosen is None and banners:
        # only banners in the block: the longest is the title, so "STEEL
        # OUTLOOK" over its subtitle-less imprint is a steel report's title
        chosen = max(banners, key=lambda i: (len(cover[i].split()), -i))
    fallback = False
    if chosen is None:
        # nothing in the block reads as a title: the first line before the
        # block's end that does is taken as the report's NAME only, never
        # read for its topic, so it still has one to be walled and searched by
        head = [i for i in range(min(end, len(cover))) if kinds[i] != "imprint"
                and _title_like(cover[i])]
        chosen = next(iter(head), None)
        fallback = chosen is not None
    known = tuple(line for line, kind in zip(cover, kinds)
                  if kind not in ("imprint", "publisher") and _title_like(line))
    publishers = tuple(line for line, kind in zip(cover, kinds)
                       if kind in ("publisher", "named_publisher"))
    if chosen is None:
        return CoverReading(known=known, publishers=publishers)
    title = cover[chosen]
    if not fallback and chosen - 1 in block and kinds[chosen - 1] == "title" and \
            not _ANY_YEAR.search(cover[chosen - 1]):
        title = f"{cover[chosen - 1]} {cover[chosen]}"
    after = chosen + 1
    subtitle = (cover[after] if after < end and kinds[after] in ("title", "plain")
                and re.search(r"[^\W\d_]", cover[after]) else "")
    others = tuple(cover[i] for i in sorted({*titles, *banners}) if i != chosen)
    return CoverReading(title=title, subtitle="" if fallback else subtitle,
                        others=() if fallback else others, fallback=fallback, known=known,
                        publishers=publishers)


def industry_title(text: str, publisher: str = "") -> str:
    """An industry report's title as its cover gives it (`read_cover`), or ""."""
    return read_cover(text, publisher).title


def confirm_industry_report(text: str, *, industry_name: str, sector_name: str,
                            keywords: list[str], min_year: int,
                            page_count: int | None, metadata_years: list[int] | tuple = (),
                            now: datetime | None = None, publisher: str = "",
                            publisher_names: tuple[str, ...] = ()) -> Confirmation:
    """Ruling R2's three checks for a report found by open search, all of which
    must pass: it is ABOUT the industry (`topic`), RECENT (`year`: the year it
    was published, at or after `min_year`, and a period it does not state is
    unknown, which is a fail), and a FULL report (`full`: the industry floor,
    and no summary, flyer, press release or teaser that says so). Its "proof"
    is confirmation of what it is, never of an entity: there is none."""
    body = unicodedata.normalize("NFKC", text or "")
    year, basis = publication_year(body, metadata_years=metadata_years, now=now)
    if year is None:
        year_check = {"pass": None, "detail": "the report does not state when it was published"}
    elif year < int(min_year):
        year_check = {"pass": False, "detail": f"the report was published in {year} ({basis}); "
                                               f"{min_year} or later is required"}
    else:
        year_check = {"pass": True, "detail": f"its period is {year}, from {basis}"}
    full_pass, full_detail = _full_check(body, INDUSTRY_KIND, page_count)
    topic_pass, topic_detail = _topic_check(body, industry_name=industry_name,
                                            sector_name=sector_name, keywords=keywords,
                                            publisher=publisher,
                                            publisher_names=publisher_names)
    checks = {"topic": {"pass": topic_pass, "detail": topic_detail},
              "year": year_check,
              "full": {"pass": full_pass, "detail": full_detail}}
    reasons = [c["detail"] for c in checks.values() if c["pass"] is not True]
    return Confirmation(ok=not reasons, year=year, checks=checks, reasons=reasons)
