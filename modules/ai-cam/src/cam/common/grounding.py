"""What document text each memo model call is sent, and how a long document is
read in parts (D-19).

The rule this serves: a section's documents go to the model whole when they fit
the call's document budget. A document that does not fit is read in full first,
part by part, by the reading pass; the call then gets the facts that reading took
from every part, plus the passages most relevant to the section, chosen from the
whole document. Nothing is ever cut to its opening part, and a document that
matches nothing is sampled across its whole length.

Pure: the standard library only. No I/O, no settings, no model calls. The
orchestration worker and the output chat path both import it; genai does not.
"""
from __future__ import annotations

import bisect
import math
import re
import unicodedata
from dataclasses import dataclass, field, replace

UNIT_TARGET_CHARS = 2_400      # a window without a page map aims at this
UNIT_HARD_CHARS = 4_000        # and is never longer
LONG_PAGE_CHARS = 6_000        # a page longer than this is split into windows
BM25_K1 = 1.2
BM25_B = 0.75
CONTENTS_FACTOR = 0.1          # BM25 score of a unit that looks like a contents or index page
RRF_K = 60                     # reciprocal rank fusion
PAGE_SCORE_WEIGHT = 1_000      # a page the reading scored outranks any BM25 or fused score
CITED_SCORE = 3_000            # a page a section fact cites outranks every other unit
MAX_PAGE_SCORES = 20           # page scores kept per section per part
MIN_LEFT_CHARS = 200           # stop filling a share when less than this is left
FACTS_MAX_SHARE = 0.5          # facts take at most half of a call's budget
FACT_CHARS_ESTIMATE = 220      # a fact line, for the run-start pre-plan only
PART_OVERLAP_CHARS = 2_000     # the reading pass's overlap between parts
PART_FILL = 0.9                # parts aim at 90 percent of the part size
PART_SNAP = 0.1                # a cut may move back by up to 10 percent of a part
PART_BACK_CHARS = 400          # a part's start moves back at most this far to a line start
MIN_PART_CHARS = 20_000        # the smallest part a reading is cut into, and the smallest
                               # piece a timeout or a section with more facts splits to
MIN_SPLIT_CHARS = 4_000        # the smallest piece a part the provider rejects as too long
                               # is split to: a piece is split only when longer than twice it
SPLIT_LEVELS = 3               # at most three halvings of one part
READING_FILL = 0.8             # a reading reply is planned at 80 percent of its output cap
READING_TOKENS_PER_FACT = 90   # measured about 85 with cam.common.tokens.heuristic_count
READING_TOKENS_PER_SECTION = 200   # page scores and keys, per section
MAX_QUERY_WORDS = 40

# A run's document text per call is the model's own window (D-23), turned into
# characters at this rate. Low on purpose: a figure-dense annual report runs
# nearer 3 characters a token than prose's 4, and a prompt the model still
# refuses as too long halves its budget and reads the rest in parts.
CHARS_PER_TOKEN = 3.0
# What a call keeps back from the window for the instructions, the facts and the
# reply, in tokens.
WINDOW_RESERVE_TOKENS = 48_000


def window_budget_chars(context_window_tokens: int, knowledge_chars: int = 0) -> int:
    """Document text one call may carry, in characters: the model's window less
    the knowledge-base block and the reserve, never under the smallest part."""
    room = (int(context_window_tokens) - WINDOW_RESERVE_TOKENS) * CHARS_PER_TOKEN
    return max(MIN_PART_CHARS, int(room) - int(knowledge_chars or 0))


# The version of what the worker asks a reading call for: the request's shape,
# the sections' focus lines and how the reply is read. A stored reading is
# reused by a later run only when this is unchanged (A7).
READING_PROMPT_VERSION = 1

# What genai's prompt holds beside the fields the worker sends it, in characters
# (FX2H-3): a reading call's fixed words (the reading instructions, the lines
# that name and fence the part, the section list's heading and the reminder),
# and the preamble and fence the knowledge-base block is wrapped in. The worker
# counts them in a refused prompt only when genai does not say how long the
# prompt it built was (`chars_sent`), as a genai older than this one does not.
# A test holds them to genai's own.
READING_FIXED_CHARS = 1_734
KNOWLEDGE_WRAP_CHARS = 566

_EN_DASH = "–"

# ------------------------------------------------------------------ tokens

TOKEN = re.compile(r"[a-z0-9]+")
# A template placeholder, "{{name}}", or a "{{" that no "}}" closes (FX2U-2).
# Such a "{{" is matched with the text up to the next "}" and given back as it
# is: no "{{" that starts before that "}" can be closed either, since its run
# ends at the same "}". So each character is read once, and the placeholders
# replaced are the ones `\{\{[^}]*\}\}` replaced, on every text. That pattern
# read a "{{" that failed to the next "}" or the end, then tried again from the
# next character, so a run of "{" cost the square of its length: 100,000 took
# about 6 seconds. It runs on a section's prompt and on an analyst's chat
# message, which has no length limit.
_PLACEHOLDER = re.compile(r"\{\{[^}]*+(\}\})?")


def _without_placeholders(text: str) -> str:
    """`text` with each placeholder replaced by a space."""
    return _PLACEHOLDER.sub(lambda m: " " if m.group(1) else m.group(0), text)

STOPWORDS = frozenset("""a an and are as at be been but by for from has have he her his i if in
into is it its of on or our she so than that the their them then there these they this to was
we were which who will with would you your not no can could may might shall should must also any
all each such other more most less per via about above after before below between during over
under up down out off again further once here when where why how both few some only own same too
very just now do does did done being had having am""".split())

# Words of instruction, never of subject: left out of a section's query.
INSTRUCTION_WORDS = frozenset("""write draft drafting section sections memo cam paragraph
paragraphs bullet bullets table tables heading headings markdown format formatted words word
sentence sentences include including includes describe description provide state stating
explain summarise summarize summary cite citing source sources document documents analyst use
using ensure must do not never always only short concise clear clearly present presenting set
out outline give note mention discuss comment comments assess assessment analyse analyze
analysis cover covering key relevant following below above where available applicable data gap
gaps disclose disclosed borrower""".split())

# The wording a bank's prompt template repeats in every section's prompt (the
# form's name, its parts and the rules of the output), never the subject of one
# section. Left out of a prompt's words, but not of a section's title.
TEMPLATE_WORDS = frozenset("""application full review part ii iii iv template appear appears
row rows govern governed governing prompt prompts mandatory mandat renderer render rendered
master masters suppli supplied commentary twice print printed restatement inside english uk
sub output else override overrid emit emitted begin preamble instruction instructions omit
infer content evidenc evidence written noth nothing anyth anything cell cells directly exactly
invent neutral analytical verbatim skeleton forbidden""".split())


def fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold()


_STEMS: dict[str, str] = {}
_STEMS_MAX = 200_000


def stem(token: str) -> str:
    """A light suffix stemmer: enough to meet "margins" with "margin"."""
    known = _STEMS.get(token)
    if known is not None:
        return known
    w = token
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif w.endswith(("sses", "xes", "ches", "shes", "zes")):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    if len(_STEMS) >= _STEMS_MAX:
        _STEMS.clear()  # a long-lived worker reads many documents; the memo stays bounded
    _STEMS[token] = w
    return w


def _pairs(text: str) -> list[tuple[str, str]]:
    return [(t, stem(t)) for t in TOKEN.findall(fold(text))
            if len(t) >= 2 and t not in STOPWORDS]


def terms(text: str) -> list[str]:
    return [s for _t, s in _pairs(text)]


def _instruction(token: str, stemmed: str) -> bool:
    return token in INSTRUCTION_WORDS or stemmed in INSTRUCTION_WORDS


def _template_word(token: str, stemmed: str) -> bool:
    return _instruction(token, stemmed) or token in TEMPLATE_WORDS or stemmed in TEMPLATE_WORDS


@dataclass(frozen=True)
class Query:
    weights: dict                  # stemmed term -> weight
    words: tuple                   # the terms, highest weight first, at most MAX_QUERY_WORDS

    def text(self) -> str:
        return " ".join(self.words)


def _query(pairs: list[tuple[str, float]]) -> Query:
    weights: dict[str, float] = {}
    for term, weight in pairs:
        if weight > weights.get(term, 0.0):
            weights[term] = weight
    order = sorted(weights, key=lambda t: -weights[t])   # stable: first seen first
    return Query(weights=weights, words=tuple(order[:MAX_QUERY_WORDS]))


def section_query(*, title: str, metric_names: list[str], prompt_text: str,
                  subject_name: str = "") -> Query:
    """The section's subject: its title (3.0), its metric names (2.0), the
    subject's name (1.0) and the content words of its prompt (1.0). Never the
    prompt's instruction wording, the template wording every prompt repeats, its
    placeholders or bare numbers."""
    pairs: list[tuple[str, float]] = []
    pairs += [(s, 3.0) for t, s in _pairs(title) if not _instruction(t, s)]
    for name in metric_names or []:
        pairs += [(s, 2.0) for _t, s in _pairs(str(name))]
    pairs += [(s, 1.0) for _t, s in _pairs(subject_name)]
    pairs += [(s, 1.0) for t, s in _pairs(_without_placeholders(prompt_text or ""))
              if not t.isdigit() and not _template_word(t, s)]
    return _query(pairs)


def chat_query(instruction: str, heading: str) -> Query:
    pairs = [(s, 3.0) for t, s in _pairs(heading) if not _instruction(t, s)]
    pairs += [(s, 2.0) for t, s in _pairs(_without_placeholders(instruction or ""))
              if not t.isdigit() and not _instruction(t, s)]
    return _query(pairs)


def names_query(names: list[str]) -> Query:
    return _query([(s, 2.0) for name in names or [] for _t, s in _pairs(str(name))])


# ------------------------------------------------------------------- units

@dataclass(frozen=True)
class Unit:
    start: int
    end: int
    page: int | None       # 1-based page number from the page map; None without one
    label: str             # "" for a PDF page; the sheet title for a workbook page


def _whole(value) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


# A page's label (a workbook sheet's title) is at most this long: the document
# service's `locators.LABEL_CHARS`, which a test holds this copy to.
LABEL_CHARS = 120


def plain_label(text: object) -> str:
    """A stored page label as one plain line: control and format characters
    dropped, each run of spaces and line breaks one space, at most
    `LABEL_CHARS` characters. The document service's `locators.plain_label`,
    which a test holds this copy to. A sheet title stored before the
    document service applied the rule (RC-VB4-RES) is read the same way, so
    an old page map never puts a line break or a heading into the sources,
    the memo or the trace."""
    raw = str(text or "")[:LABEL_CHARS * 32]
    if not raw.isprintable():
        raw = "".join(ch for ch in raw
                      if ch.isspace() or unicodedata.category(ch)[0] != "C")
    return " ".join(raw.split())[:LABEL_CHARS]


def page_entries(page_map: list[dict], text_len: int) -> list[tuple[int, str, int]]:
    """`(n, label, char_start)` of every usable entry, by offset, each label
    one plain line (`plain_label`). An entry that does not fit the text is not
    used, so a map of another text maps nothing."""
    out: list[tuple[int, str, int]] = []
    for entry in page_map or []:
        if not isinstance(entry, dict):
            continue
        n, start = entry.get("n"), entry.get("char_start")
        if not (_whole(n) and _whole(start)):
            continue
        n, start = int(n), int(start)
        if n < 1 or not 0 <= start < text_len:
            continue
        out.append((n, plain_label(entry.get("label")), start))
    out.sort(key=lambda e: e[2])
    seen: set[int] = set()
    kept = []
    for e in out:
        if e[2] in seen:
            continue
        seen.add(e[2])
        kept.append(e)
    return kept


def _windows(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Paragraph-bounded windows over `text[start:end]`, none longer than
    UNIT_HARD_CHARS."""
    out = []
    pos = start
    lo_off = UNIT_TARGET_CHARS // 2
    hi_off = (UNIT_TARGET_CHARS + UNIT_HARD_CHARS) // 2
    while pos < end:
        if end - pos <= UNIT_HARD_CHARS:
            out.append((pos, end))
            break
        cut = None
        for sep in ("\n\n", "\n", ". "):
            k = text.rfind(sep, pos + lo_off, pos + hi_off)
            if k >= 0:
                cut = k + len(sep)
                break
        if cut is None:
            cut = pos + UNIT_HARD_CHARS
        out.append((pos, cut))
        pos = cut
    return out


def units(text: str, page_map: list[dict]) -> list[Unit]:
    """The document's units: its pages (long pages split into windows), or
    paragraph-bounded windows when it has no page map. A unit's passage number
    is its index plus 1, stable for a given text."""
    text = text or ""
    n = len(text)
    entries = page_entries(page_map, n)
    if not entries:
        return [Unit(s, e, None, "") for s, e in _windows(text, 0, n)]
    out: list[Unit] = []
    if entries[0][2] > 0:
        out += [Unit(s, e, None, "") for s, e in _windows(text, 0, entries[0][2])]
    for i, (page, label, start) in enumerate(entries):
        end = entries[i + 1][2] if i + 1 < len(entries) else n
        if end <= start:
            continue
        if end - start > LONG_PAGE_CHARS:
            out += [Unit(s, e, page, label) for s, e in _windows(text, start, end)]
        else:
            out.append(Unit(start, end, page, label))
    return out


def has_pages(unit_list: list[Unit]) -> bool:
    return any(u.page is not None for u in unit_list)


def unit_key(unit_list: list[Unit], i: int, paged: bool | None = None) -> int | None:
    """What a page score or a fact names a unit by: its page, or its passage
    number for a document without pages."""
    paged = has_pages(unit_list) if paged is None else paged
    return unit_list[i].page if paged else i + 1


# -------------------------------------------------------------------- BM25

def bm25(text: str, unit_list: list[Unit], query: Query) -> list[float]:
    """BM25 with IDF over the document's own units, for this query."""
    q = query.weights
    if not unit_list or not q:
        return [0.0] * len(unit_list)
    counts: list[dict[str, int]] = []
    lens: list[int] = []
    df: dict[str, int] = {}
    get = _STEMS.get
    for u in unit_list:
        toks = TOKEN.findall(fold(text[u.start:u.end]))
        lens.append(len(toks) or 1)
        c: dict[str, int] = {}
        for t in toks:
            s = get(t)
            if s is None:
                s = stem(t)
            if s in q:
                c[s] = c.get(s, 0) + 1
        for s in c:
            df[s] = df.get(s, 0) + 1
        counts.append(c)
    n = len(unit_list)
    avgdl = sum(lens) / n
    idf = {t: math.log(1 + (n - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5)) for t in q}
    out = []
    for i, c in enumerate(counts):
        norm = BM25_K1 * (1 - BM25_B + BM25_B * lens[i] / avgdl)
        out.append(sum(q[t] * idf[t] * tf * (BM25_K1 + 1) / (tf + norm) for t, tf in c.items()))
    return out


# A line that ends in a dot leader or a wide gap, then a page number. Only
# whether a line has one is read. Each run is read once (FX2T-1's sweep): a
# leader of dots needs only its last two, a gap is tried from its first
# character only, and every star is possessive. The pattern before,
# `(?:\.{2,}|…|\s{2,}|\t)\s*\d{1,4}\s*$`, tried every split of a run of spaces
# between its two stars, from every place in the run, so its time grew with the
# cube of the run (800 spaces took a second). It finds a leader in the same lines.
_LEADER = re.compile(r"(?:\.\.|…|(?<!\s)(?:\s\s|\t))\s*+\d{1,4}+\s*+$")


def contents_like(unit_text: str) -> bool:
    """A contents or index page: at least 8 lines, half of them ending in a dot
    leader or a wide gap and a page number."""
    lines = [ln for ln in (unit_text or "").splitlines() if ln.strip()]
    return len(lines) >= 8 and 2 * sum(1 for ln in lines if _LEADER.search(ln)) >= len(lines)


def builtin_scores(text: str, unit_list: list[Unit], query: Query) -> list[float]:
    """The built-in ranking: BM25, with a contents page scored down."""
    raw = bm25(text, unit_list, query)
    return [s * CONTENTS_FACTOR if s > 0 and contents_like(text[u.start:u.end]) else s
            for s, u in zip(raw, unit_list)]


def embedding_scores(unit_list: list[Unit], hits: list[dict]) -> list[float | None]:
    """The best embedding score of the hits that overlap each unit."""
    spans = []
    for h in hits or []:
        try:
            spans.append((int(h.get("char_start") or 0), int(h.get("char_end") or 0),
                          float(h.get("score") or 0.0)))
        except (TypeError, ValueError):
            continue
    out: list[float | None] = []
    for u in unit_list:
        best = None
        for s, e, score in spans:
            if s < u.end and e > u.start and (best is None or score > best):
                best = score
        out.append(best)
    return out


def _ranks(scores: list[float | None], keep) -> dict[int, int]:
    order = sorted((i for i, s in enumerate(scores) if keep(s)), key=lambda i: (-scores[i], i))
    return {i: r + 1 for r, i in enumerate(order)}


def fused(bm25_scores: list[float], emb_scores: list[float | None]) -> list[float]:
    """Reciprocal rank fusion of the BM25 and the embedding rankings."""
    rb = _ranks(bm25_scores, lambda s: s is not None and s > 0)
    re_ = _ranks(emb_scores, lambda s: s is not None)
    return [(1 / (RRF_K + rb[i]) if i in rb else 0.0) + (1 / (RRF_K + re_[i]) if i in re_ else 0.0)
            for i in range(len(bm25_scores))]


# ----------------------------------------------------------- scores, choice

def unit_scores(unit_list: list[Unit], fill: list[float], *, page_scores: dict[int, float],
                cited: set[int], is_fused: bool = False) -> list[float]:
    """A page a section fact cites first, then every page the reading scored,
    then the rest by the ranking (`fill`). A unit with no score has 0."""
    paged = has_pages(unit_list)
    out = []
    for i in range(len(unit_list)):
        f = fill[i] if i < len(fill) else 0.0
        f = f if f and f > 0 else 0.0
        t = min(0.999999, 30 * f) if is_fused else f / (1 + f)
        key = unit_key(unit_list, i, paged)
        if key is not None and key in cited:
            out.append(CITED_SCORE + t)
        elif key is not None and (page_scores or {}).get(key, 0) > 0:
            out.append(1 + PAGE_SCORE_WEIGHT * page_scores[key] + t)
        else:
            out.append(t)
    return out


def _vdc(i: int) -> float:
    v, d = 0.0, 1.0
    while i:
        d *= 2
        v += (i & 1) / d
        i >>= 1
    return v


def spread_order(n: int) -> list[int]:
    """Indexes spread across 0..n-1 (van der Corput), the first one last."""
    seen: set[int] = set()
    out = []
    for i in range(1, 4 * n + 1):
        idx = int(_vdc(i) * n)
        if idx not in seen:
            seen.add(idx)
            out.append(idx)
    out += [i for i in range(n) if i not in seen]
    return out


def _cut_end(text: str, start: int, room: int, limit: int) -> int:
    """Where a piece of at most `room` characters from `start` ends: the last
    paragraph break, else line break, else sentence end in its last tenth;
    else the last paragraph or line break in its second half; else at the
    room. So a cut wastes little of the room and rarely splits a sentence."""
    limit = min(limit, start + room)
    for lo, seps in ((start + room - room // 10, ("\n\n", "\n", ". ")),
                     (start + room // 2, ("\n\n", "\n", ". "))):
        for sep in seps:
            k = text.rfind(sep, lo, limit)
            if k >= 0:
                return k + len(sep)
    return limit


def choose(text: str, unit_list: list[Unit], scores: list[float], share: int,
           cost: list[int] | None = None) -> tuple[list[int], tuple[int, int] | None]:
    """The units that fill `share`: the best first (a tie broken in spread order,
    so the opening pages do not win it), skipping any that does not fit; then,
    if room is left, the unscored units spread across the document; then the
    best unit not taken, cut at a paragraph break to what is left, so the share
    is filled. `cost` is what each unit adds besides its text, its passage
    header and the blank line before it. When no unit fits at all, one window
    cut from the best unit (or from the middle of the document when none
    scores). Never the opening pages by default.

    Returns the chosen indexes in document order and, when one of them is cut,
    its `(start, end)`."""
    if share <= 0 or not unit_list:
        return [], None
    n = len(unit_list)
    cost = list(cost) if cost is not None else [0] * n
    rank = {idx: r for r, idx in enumerate(spread_order(n))}
    left = share
    picked: list[int] = []
    scored = sorted((i for i in range(n) if scores[i] > 0), key=lambda i: (-scores[i], rank[i]))
    for i in scored:
        if left < MIN_LEFT_CHARS:
            break
        size = unit_list[i].end - unit_list[i].start + cost[i]
        if size <= left:
            picked.append(i)
            left -= size
    rest = [i for i in range(n) if not scores[i] > 0]
    spread = [rest[j] for j in spread_order(len(rest))]
    if left >= MIN_LEFT_CHARS:
        for i in spread:
            if left < MIN_LEFT_CHARS:
                break
            size = unit_list[i].end - unit_list[i].start + cost[i]
            if size <= left:
                picked.append(i)
                left -= size
    if picked:
        taken = set(picked)
        nxt = next((i for i in scored + spread if i not in taken), None)
        if nxt is not None and left - cost[nxt] >= MIN_LEFT_CHARS:
            u = unit_list[nxt]
            end = _cut_end(text, u.start, left - cost[nxt], u.end)
            if end > u.start:
                return sorted(picked + [nxt]), (u.start, end)
        return sorted(picked), None
    if scored:
        i = scored[0]
        u = unit_list[i]
        room = max(1, share - cost[i])
        start = u.start
    else:
        i = spread_order(n)[0]
        u = unit_list[i]
        room = max(1, share - cost[i])
        start = max(u.start, (u.start + u.end) // 2 - room // 2)
    return [i], (start, _cut_end(text, start, room, u.end))


@dataclass(frozen=True)
class Passage:
    start: int
    end: int
    pages: tuple
    labels: tuple
    numbers: tuple                 # passage numbers, for a document without pages
    score: float                   # the best unit's score


def _distinct(values) -> tuple:
    out = []
    for v in values:
        if v not in out:
            out.append(v)
    return tuple(out)


def merge(unit_list: list[Unit], picked: list[int], scores: list[float],
          window: tuple[int, int] | None = None) -> list[Passage]:
    """The chosen units as passages, adjacent stretches joined, in document
    order. `window` is the stretch of the one chosen unit that was cut: it
    joins the unit before it, and never the one after."""
    segments: list[tuple[int, int, int]] = []
    for i in sorted(picked):
        u = unit_list[i]
        if window is not None and u.start <= window[0] < u.end:
            segments.append((window[0], window[1], i))
        else:
            segments.append((u.start, u.end, i))
    groups: list[list[tuple[int, int, int]]] = []
    for seg in segments:
        if groups and groups[-1][-1][1] == seg[0]:
            groups[-1].append(seg)
        else:
            groups.append([seg])
    return [Passage(g[0][0], g[-1][1],
                    _distinct(unit_list[i].page for _s, _e, i in g
                              if unit_list[i].page is not None),
                    _distinct(unit_list[i].label for _s, _e, i in g if unit_list[i].label),
                    tuple(i + 1 for _s, _e, i in g), max(scores[i] for _s, _e, i in g))
            for g in groups]


def unit_cost(unit_list: list[Unit], i: int) -> int:
    """What a unit adds to the text sent besides its own characters: its
    passage header, the line break after it and the blank line before it. A
    passage of several units has one header, never longer than theirs added
    up, so the sum of these bounds what the headers take."""
    u = unit_list[i]
    alone = Passage(u.start, u.end, (u.page,) if u.page is not None else (),
                    (u.label,) if u.label else (), (i + 1,), 0.0)
    return len(passage_header(alone)) + 3


def passage_header(p: Passage) -> str:
    if p.labels:
        return f"[sheet {p.labels[0]}]" if len(p.labels) == 1 \
            else f"[sheets {', '.join(p.labels)}]"
    if p.pages:
        lo, hi = min(p.pages), max(p.pages)
        return f"[page {lo}]" if lo == hi else f"[pp. {lo}{_EN_DASH}{hi}]"
    if len(p.numbers) == 1:
        return f"[passage {p.numbers[0]}]"
    return f"[passages {p.numbers[0]}{_EN_DASH}{p.numbers[-1]}]"


def passages_text(text: str, passages: list[Passage]) -> str:
    return "\n\n".join(f"{passage_header(p)}\n{text[p.start:p.end].strip()}"
                       for p in sorted(passages, key=lambda p: p.start))


# ---------------------------------------------------------------- locators

def compress(numbers) -> str:
    """`13–15, 20` for 13, 14, 15, 20."""
    nums = sorted({int(n) for n in numbers})
    runs: list[list[int]] = []
    for n in nums:
        if runs and runs[-1][-1] == n - 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    return ", ".join(str(r[0]) if len(r) == 1 else f"{r[0]}{_EN_DASH}{r[-1]}" for r in runs)


def render_pages(pages) -> str:
    pages = sorted({int(p) for p in pages})
    if not pages:
        return ""
    return f"p. {pages[0]}" if len(pages) == 1 else f"pp. {compress(pages)}"


def render_passages(numbers) -> str:
    numbers = sorted({int(n) for n in numbers})
    if not numbers:
        return ""
    return f"passage {numbers[0]}" if len(numbers) == 1 else f"passages {compress(numbers)}"


def render_sheets(labels) -> str:
    labels = list(_distinct(lb for lb in labels if lb))
    if not labels:
        return ""
    return f"sheet {labels[0]}" if len(labels) == 1 else f"sheets {', '.join(labels)}"


def range_locator(text: str, page_map: list[dict], ranges: list[tuple[int, int]]) -> str:
    """The pages, sheets or passages a set of character ranges covers, as a
    reader names them: `pp. 121–180`, `sheet Balance Sheet`, `passages 13–15`."""
    text = text or ""
    entries = page_entries(page_map, len(text))
    if entries:
        pages: list[int] = []
        labels: list[str] = []
        by_n = {n: label for n, label, _s in entries}
        for s, e in ranges:
            for n in pages_in(page_map, len(text), s, e):
                pages.append(n)
                if by_n.get(n):
                    labels.append(by_n[n])
        if labels and len(labels) == len(pages):
            return render_sheets(labels)
        if pages:
            return render_pages(pages)
    us = units(text, page_map)
    numbers = [i + 1 for i, u in enumerate(us)
               if any(u.start < e and u.end > s for s, e in ranges)]
    if entries and not numbers:
        return ""
    return render_passages(numbers) if not entries else render_passages(numbers)


def group_unread(text: str, page_map: list[dict], unread: list[dict]) -> list[dict]:
    """Unread stretches with the same reason as one entry, their pages under one
    prefix (`pp. 101–103, 105–108`, not `pp. 101–103, pp. 105–108`), in the
    order the reasons first appear. Each entry keeps `reason`, `words`, the
    rendered `pages` and the `ranges` it covers."""
    order: list[tuple[str, str]] = []
    ranges: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for u in unread or []:
        key = (u.get("reason") or "", u.get("words") or "")
        if key not in ranges:
            order.append(key)
            ranges[key] = []
        ranges[key].append((int(u.get("start") or 0), int(u.get("end") or 0)))
    out = []
    for key in order:
        spans = union(ranges[key])
        out.append({"reason": key[0], "words": key[1], "ranges": spans,
                    "pages": range_locator(text, page_map, spans)})
    return out


# ------------------------------------------------------------ reason words

UPSTREAM_WORDS = {
    "timeout": "did not answer in time",
    "connection": "could not be reached",
    "refusal": "declined",
    "status": "returned an error",
    "unreadable": "answered with something unreadable",
}

REASON_WORDS = {
    "part_failed": "the model could not read this part ({upstream})",
    "prompt_too_long": "it is too long for the model even when split",
    # rendered by `knowledge_words`, from the gap's `knowledge_chars` and `guides`
    "knowledge_too_long": ("the knowledge-base guides sent with every model call{guides} hold "
                           "{knowledge_chars} characters, more than half of {prompt}. An admin "
                           "should shorten them in the knowledge base"),
    "prompt_truncated": "the model's server read only part of it, even when split",
    "unparsed": "the model's answer for this section could not be read",
    "more_than_limit": ("it holds more facts for this section than one reading call takes, "
                        "so not all were taken"),
    "call_limit": "the reading of this part stopped at its call limit",
    "document_unavailable": "the document service did not return its text",
    "text_changed": "the stored text changed after the reading was planned",
    "no_reading": "it was not read in full for this call",
    "reading_pending": "it was still being read when this section was drafted",
    "run_cancelled": "the run was cancelled before this part was read",
    "no_text_layer": "it is a scanned image with no text, and OCR is off",
    "low_text": "it looks like a scanned image with little text, and OCR is off",
    "ocr_failed": "it is a scanned image and OCR could not read it",
    "extract_failed": "its text could not be read from the file",
    "extract_limit": "the file is longer than the text the platform stores ({kept} characters)",
    "rows_limit": "rows after {kept} of sheet {sheet} were not stored",
    "rows_limit_old": ("rows after 200 of a sheet were not stored when the file was uploaded. "
                       "Upload it again to read every row"),
    "formulas_uncomputed": ("{cells} formula cells in sheet {sheet} had no saved value, so "
                            "their formulas were read instead"),
    "decode": "{replaced} characters could not be read and were replaced",
    "password": "the file is protected by a password",
    "parse_error": "the file could not be opened to read its text",
    "no_text": "no text could be read from the file",
    "quarantined": "the file is held by the virus check",
}

# Reasons a later reading may clear: the part is read again for them.
PASSABLE_REASONS = ("part_failed", "unparsed", "call_limit", "document_unavailable")


# A part the provider rejected before any split was tried (too short to split).
UNSPLIT_WORDS = {
    "prompt_too_long": "it is too long for the model",
    "prompt_truncated": "the model's server read only part of it",
}


def knowledge_words(knowledge_chars, guides="",
                    prompt: str = "the prompt the model refused as too long") -> str:
    """Why a stretch was not read when the knowledge-base block is most of a
    prompt the model refused as too long (SEAM-4): the guides by name, their
    size in characters, and who can shorten them."""
    names = " ".join(str(guides or "").split())
    try:
        chars = int(knowledge_chars or 0)
    except (TypeError, ValueError):
        chars = 0
    return REASON_WORDS["knowledge_too_long"].format(
        guides=f" ({names})" if names else "", knowledge_chars=chars, prompt=prompt)


def reason_words(reason: str, **fields) -> str:
    """The plain words for a reason code, rendered by the server so every place
    that names a gap says the same thing. `split=False` on a too-long reason
    says no split was tried."""
    template = REASON_WORDS.get(reason)
    if template is None:
        return reason.replace("_", " ")
    if reason in UNSPLIT_WORDS and fields.get("split") is False:
        return UNSPLIT_WORDS[reason]
    if reason == "knowledge_too_long":
        return knowledge_words(fields.get("knowledge_chars"), fields.get("guides"))
    if reason == "part_failed":
        upstream = UPSTREAM_WORDS.get(str(fields.get("upstream") or ""), "")
        return f"the model could not read this part ({upstream})" if upstream \
            else "the model could not read this part"
    values = {"kept": "", "sheet": "", "cells": "", "replaced": ""}
    values.update({k: v for k, v in fields.items() if v is not None and k != "split"})
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


# ------------------------------------------------------------------- facts

_QUOTE_FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                             "–": "-", "—": "-"})


def quote_form(text: str) -> str:
    """Case folded, whitespace collapsed, curly quotes and dashes made plain:
    genai's `agents._quote_form`, which a test holds this copy to."""
    return " ".join(text.translate(_QUOTE_FOLD).casefold().split())


def fact_line(f: dict) -> str:
    """The line genai renders for a fact. One with no page, sheet or passage
    renders exactly as before."""
    if f.get("page_label"):
        loc = f" sheet {f['page_label']}"
    elif f.get("page") not in (None, ""):
        loc = f" p. {f['page']}"
    elif f.get("passage") not in (None, ""):
        loc = f" passage {f['passage']}"
    else:
        loc = ""
    return (f"- [{f.get('source', '?')}{loc}] {f.get('item', '')}: {f.get('value', '')} "
            f"{f.get('unit', '')} — \"{str(f.get('quote', ''))[:160]}\"")


def fact_chars(f: dict) -> int:
    return len(fact_line(f)) + 1


def fact_key(f: dict, *, per_section: bool) -> tuple:
    quote = f.get("quote")
    quote = quote_form(quote) if isinstance(quote, str) else ""
    if quote:
        key = (quote, fold(str(f.get("value") or "")), fold(str(f.get("period") or "")))
    else:
        key = (fold(str(f.get("item") or "")), fold(str(f.get("value") or "")),
               fold(str(f.get("unit") or "")), fold(str(f.get("period") or "")))
    return ((f.get("section_code") or ""),) + key if per_section else key


def dedupe_facts(facts: list[dict], *, per_section: bool) -> list[dict]:
    seen: set = set()
    out = []
    for f in facts or []:
        if not isinstance(f, dict):
            continue
        key = fact_key(f, per_section=per_section)
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def cap_facts(facts: list[dict], limit: int, max_chars: int, query: Query
              ) -> tuple[list[dict], int]:
    """At most `limit` facts in at most `max_chars`: all of them when they fit,
    otherwise the ones most relevant to the query, in their own order. Returns
    `(kept, left_out)`; the caller says how many were left out."""
    facts = list(facts or [])
    sizes = [fact_chars(f) for f in facts]
    if len(facts) <= limit and sum(sizes) <= max_chars:
        return facts, 0
    weights = query.weights if query else {}

    def relevance(f: dict) -> float:
        found = set(terms(f"{f.get('item', '')} {f.get('quote', '')}"))
        return sum(weights.get(t, 0.0) for t in found)

    order = sorted(range(len(facts)), key=lambda i: (-relevance(facts[i]), i))
    kept: set[int] = set()
    used = 0
    for i in order:
        if len(kept) >= limit:
            break
        if used + sizes[i] > max_chars:
            continue
        kept.add(i)
        used += sizes[i]
    out = [facts[i] for i in sorted(kept)]
    return out, len(facts) - len(out)


def fact_cites(f: dict, paged: bool) -> int | None:
    """The page (or passage) a fact names, as the unit keys name them."""
    value = f.get("page") if paged else f.get("passage")
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------ water-filling

def water_fill(sizes: list[int], budget: int) -> list[int]:
    """Items under an even share go whole; the rest of the budget is shared
    evenly by the larger ones."""
    shares = [0] * len(sizes)
    open_ = [i for i, s in enumerate(sizes) if s > 0]
    left = max(0, int(budget))
    while open_:
        even = left // len(open_)
        small = [i for i in open_ if sizes[i] <= even]
        if not small:
            for i in open_:
                shares[i] = even
            break
        for i in small:
            shares[i] = sizes[i]
            left -= sizes[i]
        gone = set(small)
        open_ = [i for i in open_ if i not in gone]
    return shares


# ---------------------------------------------------------------- the plan

@dataclass
class ReadingView:
    """What the run's reading pass gave one document, for one section."""
    status: str                        # "complete" | "partial" | "pending" | "none"
    set_id: str
    parts: int
    read: list                         # character ranges read for this section
    unread: list                       # [{"start", "end", "reason", "words"}] for this section
    facts: list                        # this section's, deduplicated
    page_scores: dict                  # page (or passage number) -> best score for this section
    offline: bool                      # every call was the offline stand-in
    job_ids: list
    reused_from: list = field(default_factory=list)   # runs whose reading was reused (A7)
    part_chars: int = 0
    # each run's reused parts: [{"run_id", "parts": [1-based part numbers]}],
    # in the order of their first part (RC-REUSE-LINE)
    reused_parts: list = field(default_factory=list)


NO_READING = ReadingView(status="none", set_id="", parts=0, read=[], unread=[], facts=[],
                         page_scores={}, offline=False, job_ids=[])


@dataclass
class Item:
    key: str                           # doc_id, "dep:<section_code>:<subject>", "rac", "ext:<i>"
    kind: str                          # "document" | "section_output" | "rac" | "external" | "cps" (ADR-0054)
    label: str
    doctype_code: str
    text: str
    page_map: list = field(default_factory=list)
    reading: ReadingView | None = None             # documents only
    hits: list | None = None                       # embedding hits, when the hybrid ranker answered


@dataclass
class ItemPlan:
    key: str
    kind: str
    mode: str                          # "whole" | "parts" | "passages"
    chars: int                         # the item's length
    share: int
    sent_chars: int
    passages: list
    ranker: str                        # "builtin" | "hybrid" | "" for whole
    page_scores_used: int              # pages ranked by the reading's scores
    trimmed: bool
    facts: int                         # reading facts this item gave the call
    unread: list                       # [{"start", "end", "pages", "reason", "words"}]


@dataclass
class Plan:
    budget: int
    facts: list
    facts_chars: int
    facts_left_out: int
    items: list


def _subtract(ranges: list[tuple[int, int]], minus: list[tuple[int, int]]
              ) -> list[tuple[int, int]]:
    out = []
    cuts = sorted((int(s), int(e)) for s, e in minus if e > s)
    for s, e in ranges:
        pos = s
        for cs, ce in cuts:
            if ce <= pos or cs >= e:
                continue
            if cs > pos:
                out.append((pos, cs))
            pos = max(pos, ce)
            if pos >= e:
                break
        if pos < e:
            out.append((pos, e))
    return out


def union(ranges) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for s, e in sorted((int(a), int(b)) for a, b in ranges if b > a):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _whole_plan(item: Item) -> ItemPlan:
    n = len(item.text or "")
    return ItemPlan(key=item.key, kind=item.kind, mode="whole", chars=n, share=n, sent_chars=n,
                    passages=[], ranker="", page_scores_used=0, trimmed=False, facts=0,
                    unread=[])


def _usable(view: ReadingView | None) -> bool:
    return view is not None and view.status in ("complete", "partial")


def plan_call(items: list[Item], *, budget: int, max_facts: int, query: Query) -> Plan:
    """What one model call is sent: every item whole when they all fit;
    otherwise the reading facts of the long documents first, then the budget
    water-filled over the items, each long one sent as its most relevant
    passages."""
    budget = max(0, int(budget))
    if sum(len(i.text or "") for i in items) <= budget:
        return Plan(budget=budget, facts=[], facts_chars=0, facts_left_out=0,
                    items=[_whole_plan(i) for i in items])

    facts: list[dict] = []
    facts_chars = 0
    left_out = 0
    long_prev: set[str] | None = None
    shares: dict[str, int] = {}
    for _round in range(len(items) + 1):
        avail = budget - facts_chars
        shares = {}
        others: list[Item] = []
        room = avail
        for it in items:
            size = len(it.text or "")
            if it.kind in ("rac", "cps") and size <= room:
                shares[it.key] = size
                room -= size
            else:
                others.append(it)
        for it, share in zip(others, water_fill([len(o.text or "") for o in others],
                                                max(0, room))):
            shares[it.key] = share
        long_docs = {it.key for it in items
                     if it.kind == "document" and len(it.text or "") > shares.get(it.key, 0)}
        pool = [f for it in items if it.key in long_docs and _usable(it.reading)
                for f in it.reading.facts]
        facts, left_out = cap_facts(dedupe_facts(pool, per_section=False), max_facts,
                                    int(budget * FACTS_MAX_SHARE), query)
        facts_chars = sum(fact_chars(f) for f in facts)
        if long_docs == long_prev:
            break
        long_prev = long_docs

    plans: list[ItemPlan] = []
    for it in items:
        size = len(it.text or "")
        share = shares.get(it.key, 0)
        if size <= share:
            plans.append(_whole_plan(it))
            continue
        plans.append(_passage_plan(it, share, facts, query))
    plans = _hand_on_unspent(items, plans, facts, query)
    return Plan(budget=budget, facts=facts, facts_chars=facts_chars, facts_left_out=left_out,
                items=plans)


def _hand_on_unspent(items: list[Item], plans: list[ItemPlan], facts: list[dict],
                     query: Query) -> list[ItemPlan]:
    """What the items sent as passages left of their shares, water-filled over
    those items by what each still has to send, once: an item that gains at
    least MIN_LEFT_CHARS is planned again with its larger share. Every item
    keeps at least what it sent, so the shares still add up to the room the
    budget left them."""
    cut = [k for k, ip in enumerate(plans) if ip.mode != "whole"]
    spare = sum(plans[k].share - plans[k].sent_chars for k in cut)
    if len(cut) < 2 or spare < MIN_LEFT_CHARS:
        return plans
    extra = water_fill([max(0, plans[k].chars - plans[k].sent_chars) for k in cut], spare)
    out = list(plans)
    for k, more in zip(cut, extra):
        new_share = plans[k].sent_chars + more
        if new_share - plans[k].share >= MIN_LEFT_CHARS:
            out[k] = _passage_plan(items[k], new_share, facts, query)
        else:
            out[k] = replace(plans[k], share=min(plans[k].share, new_share))
    return out


def _passage_plan(it: Item, share: int, facts: list[dict], query: Query) -> ItemPlan:
    text = it.text or ""
    us = units(text, it.page_map)
    paged = has_pages(us)
    ranked = builtin_scores(text, us, query)
    is_fused = bool(it.hits)
    fill = fused(ranked, embedding_scores(us, it.hits)) if is_fused else ranked
    view = it.reading if _usable(it.reading) else None
    page_scores = dict(view.page_scores) if view else {}
    own = [f for f in facts if f.get("doc_id") == it.key] if it.kind == "document" else []
    cited = {k for k in (fact_cites(f, paged) for f in own) if k is not None}
    scores = unit_scores(us, fill, page_scores=page_scores, cited=cited, is_fused=is_fused)
    # the headers and blank lines between passages count against the share
    picked, window = choose(text, us, scores, share,
                            cost=[unit_cost(us, i) for i in range(len(us))])
    passages = merge(us, picked, scores, window)
    sent = len(passages_text(text, passages)) if passages else 0
    keys = {unit_key(us, i, paged) for i in range(len(us))}
    used = sum(1 for k, v in page_scores.items() if v > 0 and k in keys)
    mode = "parts" if it.kind == "document" and view is not None else "passages"
    unread: list[dict] = []
    if it.kind == "document":
        sent_ranges = [(p.start, p.end) for p in passages]
        if view is not None:
            for gap in view.unread:
                for s, e in _subtract([(int(gap["start"]), int(gap["end"]))], sent_ranges):
                    unread.append({"start": s, "end": e, "reason": gap.get("reason", ""),
                                   "words": gap.get("words", "")})
        else:
            for s, e in _subtract([(0, len(text))], sent_ranges):
                unread.append({"start": s, "end": e, "reason": "no_reading",
                               "words": reason_words("no_reading")})
        for u in unread:
            u["pages"] = range_locator(text, it.page_map, [(u["start"], u["end"])])
    return ItemPlan(key=it.key, kind=it.kind, mode=mode, chars=len(text), share=share,
                    sent_chars=sent, passages=passages, ranker="hybrid" if is_fused else "builtin",
                    page_scores_used=used, trimmed=window is not None, facts=len(own),
                    unread=unread)


def item_text(item: Item, ip: ItemPlan) -> str:
    if ip.mode == "whole":
        return item.text or ""
    return passages_text(item.text or "", ip.passages)


# ---- PDFs sent as the file itself (D-25, ADR-0053) -----------------------------
# A PDF the plan sends whole may go to the model as the file, so the model sees
# each page's picture as well as its text. The file costs what its text costs,
# and its pages' pictures besides: each picture is counted at the provider's
# `page_tokens`, in characters at CHARS_PER_TOKEN, against the call's budget.
# A file is chosen only while the budget has room for its pictures, so a call
# never carries more than the text plan allowed for. genai fetches the file,
# and sends the text when it cannot send the file.

# A request's text as bytes, beside its files: a share of its characters (JSON
# writes some characters as several bytes) and a fixed part for the
# instructions and the facts. genai checks a request by the same figures.
FILE_TEXT_BYTES_PER_CHAR = 1.2
FILE_TEXT_BYTES_FIXED = 256 * 1024


def base64_len(size: int) -> int:
    """How long `size` bytes are in base64, as a file is sent."""
    return 4 * ((max(0, int(size)) + 2) // 3)


def file_tokens(pages: int, text_chars: int, page_tokens: int) -> int:
    """What a PDF sent as the file is counted as, in tokens: each page's
    picture, and its text as the budget counts text."""
    return max(0, int(pages)) * max(0, int(page_tokens)) + int(max(0, text_chars) / CHARS_PER_TOKEN)


def choose_files(items: list[Item], plan: Plan, offers: dict[str, dict], *, budget: int,
                 page_tokens: int, max_pages: int, max_request_bytes: int, max_files: int,
                 fixed_chars: int = 0, only: set[str] | None = None) -> dict[str, int]:
    """The documents a call sends as the PDF file itself, each with what it is
    counted as in tokens: a document the plan sends whole and `offers` names
    (`{"pages", "bytes"}`), in the items' order, while the budget has room for
    its pages' pictures and the request's files, pages and bytes stay within
    their limits. `fixed_chars` is the call's text beyond its items (the
    knowledge block). `only`, when given, is the set a document must be in: the
    files a call reported it sent, so a plan made again says what was sent."""
    by_key = {ip.key: ip for ip in plan.items}
    sent_chars = sum(ip.sent_chars for ip in plan.items) + int(plan.facts_chars)
    spare = int(budget) - sent_chars
    text_bytes = (FILE_TEXT_BYTES_FIXED
                  + FILE_TEXT_BYTES_PER_CHAR * (sent_chars + max(0, int(fixed_chars))))
    chosen: dict[str, int] = {}
    pages = files_b64 = 0
    for it in items:
        offer = offers.get(it.key)
        ip = by_key.get(it.key)
        if offer is None or ip is None or it.kind != "document" or ip.mode != "whole":
            continue
        if only is not None and it.key not in only:
            continue
        n = _int(offer.get("pages"))
        size = _int(offer.get("bytes"))
        if n < 1 or size < 1:
            continue
        pictures = n * int(page_tokens) * CHARS_PER_TOKEN
        text_len = len(it.text or "")
        rest = text_bytes - FILE_TEXT_BYTES_PER_CHAR * text_len
        if (pictures > spare or len(chosen) >= int(max_files) or pages + n > int(max_pages)
                or rest + files_b64 + base64_len(size) > int(max_request_bytes)):
            continue
        chosen[it.key] = file_tokens(n, text_len, page_tokens)
        spare -= pictures
        pages += n
        files_b64 += base64_len(size)
        text_bytes = rest
    return chosen


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def reading_note(text: str, page_map: list[dict], ip: ItemPlan,
                 view: ReadingView | None) -> dict:
    """The `reading` field of a document sent in parts or as passages, which
    genai turns into the line before it (2.13): its size, its parts, the pages
    not read under one prefix (`pp. 6–7, 9–10`), `status` (`complete`, or
    `partial` when pages were not read) for a reading in parts, and
    `page_unit: "sheet"` for a workbook, whose pages are its sheets."""
    unread = range_locator(text or "", page_map,
                           [(u["start"], u["end"]) for u in ip.unread]) if ip.unread else ""
    entries = page_entries(page_map, len(text or ""))
    note = {"mode": ip.mode, "pages_total": len(entries) or None, "chars": len(text or ""),
            "parts": view.parts if ip.mode == "parts" and view is not None else 0,
            "unread": unread[:400]}
    if ip.mode == "parts" and view is not None:
        note["status"] = "complete" if view.status == "complete" and not ip.unread \
            else "partial"
    if entries and all(label for _n, label, _s in entries):
        note["page_unit"] = "sheet"
    return note


def reading_needs(doc_sizes: dict[str, int], other_sizes: list[int], *, budget: int,
                  max_facts: int) -> set[str]:
    """The documents a section will need read in parts, on lengths alone: none
    when everything fits; otherwise those longer than their water-filled share
    of the whole budget. A document that would only be pushed out of its share
    by the reading's facts is not planned here: the facts are not known yet,
    and an estimate of them made short documents look long, so they were read
    and then sent whole. When the real facts push one out at claim time, the
    section plans its reading then (3.1 item 2). `max_facts` is kept for the
    callers."""
    keys = list(doc_sizes)
    sizes = [int(doc_sizes[k] or 0) for k in keys] + [int(s or 0) for s in other_sizes]
    if sum(sizes) <= budget:
        return set()
    shares = water_fill(sizes, budget)
    return {k for k, s, share in zip(keys, sizes, shares) if s > share}


# ------------------------------------------------------------------- parts

def part_count(length: int, part_chars: int, overlap: int = PART_OVERLAP_CHARS) -> int:
    """How many parts a text of `length` is read in. The overlap counts for at
    most a quarter of a part, so a part no longer than the overlap still
    advances (the reading pass never plans one below MIN_PART_CHARS)."""
    part_chars = max(1, int(part_chars))
    if length <= part_chars:
        return 1
    overlap = min(int(overlap), part_chars // 4)
    return math.ceil(length / (PART_FILL * (part_chars - overlap)))


def _snap_back(text: str, starts: list[int], pos: int, room: int, floor: int = 0) -> int:
    """`pos` moved back, by at most `room`, to a page start, else a paragraph
    break, a line break or a sentence end; else left where it is."""
    lo = max(floor, pos - room)
    i = bisect.bisect_right(starts, pos) - 1
    if i >= 0 and lo <= starts[i] <= pos and starts[i] > floor:
        return starts[i]
    for sep in ("\n\n", "\n", ". "):
        k = text.rfind(sep, lo, pos)
        if k >= 0 and k + len(sep) > floor:
            return k + len(sep)
    return pos


def _line_start(text: str, pos: int, floor: int = 0) -> int:
    j = text.rfind("\n", max(floor, pos - PART_BACK_CHARS), pos)
    return j + 1 if j >= 0 else pos


def part_range(text: str, page_map: list[dict], part_chars: int, k: int, count: int,
               overlap: int = PART_OVERLAP_CHARS) -> tuple[int, int]:
    """Part `k` (from 1) of `count`. Pure in its arguments, so two jobs reading
    neighbouring parts agree on their cut."""
    n = len(text or "")
    if count <= 1:
        return (0, n)
    k = min(max(1, int(k)), count)
    starts = [s for _n, _l, s in page_entries(page_map, n)]
    room = int(PART_SNAP * n / count)

    def cut(j: int) -> int:
        if j <= 0:
            return 0
        if j >= count:
            return n
        return _snap_back(text, starts, round(j * n / count), room)

    end = cut(k)
    if k == 1:
        return (0, end)
    s0 = max(0, cut(k - 1) - overlap)
    start = _line_start(text, s0)
    if end - start > part_chars:
        start = end - part_chars
    return (start, end)


def split_range(text: str, page_map: list[dict], start: int, end: int,
                overlap: int = PART_OVERLAP_CHARS) -> list[tuple[int, int]]:
    """The range in two halves, cut the same way, with the same overlap."""
    length = end - start
    starts = [s for _n, _l, s in page_entries(page_map, len(text or ""))]
    mid = _snap_back(text, starts, start + length // 2, int(PART_SNAP * length / 2),
                     floor=start)
    if mid <= start or mid >= end:
        mid = start + length // 2
    second = _line_start(text, max(start, mid - overlap), floor=start)
    return [(start, mid), (second, end)]


def pages_in(page_map: list[dict], text_len: int, start: int, end: int) -> list[int]:
    entries = page_entries(page_map, text_len)
    out: list[int] = []
    for i, (n, _label, s) in enumerate(entries):
        e = entries[i + 1][2] if i + 1 < len(entries) else text_len
        if s < end and e > start and n not in out:
            out.append(n)
    return out


def marks(text: str, page_map: list[dict], start: int, end: int) -> list[dict]:
    """Where the reading route puts its markers, as offsets into
    `text[start:end]`: every page start in the range, and the page that holds
    `start` at offset 0; passage starts for a document without pages."""
    n = len(text or "")
    entries = page_entries(page_map, n)
    out: list[dict] = []
    if entries:
        for i, (page, label, s) in enumerate(entries):
            e = entries[i + 1][2] if i + 1 < len(entries) else n
            if s < start < e:
                out.append({"kind": "page", "n": page, "label": label[:120], "offset": 0})
            elif start <= s < end:
                out.append({"kind": "page", "n": page, "label": label[:120],
                            "offset": s - start})
        return out
    for i, u in enumerate(units(text, [])):
        if u.start < start < u.end:
            out.append({"kind": "passage", "n": i + 1, "offset": 0})
        elif start <= u.start < end:
            out.append({"kind": "passage", "n": i + 1, "offset": u.start - start})
    return out


def sections_per_call(output_cap: int, facts_per_section: int) -> int:
    return max(1, math.floor(READING_FILL * output_cap / (
        facts_per_section * READING_TOKENS_PER_FACT + READING_TOKENS_PER_SECTION)))


def solo_limit(output_cap: int) -> int:
    return max(1, math.floor((READING_FILL * output_cap - READING_TOKENS_PER_SECTION)
                             / READING_TOKENS_PER_FACT))


# ------------------------------------------------------------- reading view

_SETTLED = ("complete", "failed", "skipped")


def _g(job: dict) -> dict:
    g = job.get("grounding")
    return g if isinstance(g, dict) else {}


def _names(job: dict, code: str) -> bool:
    return any(isinstance(s, dict) and s.get("section_code") == code
               for s in _g(job).get("sections") or [])


def _job_order(job: dict) -> tuple:
    g = _g(job)
    return (str(g.get("created_at") or ""), str(job.get("updated_at") or ""))


def _part_rng(job_list: list[dict], k: int, count: int, part_chars: int, text: str,
              page_map: list, text_len: int) -> tuple[int, int]:
    for j in job_list:
        rng = _g(j).get("range")
        if isinstance(rng, (list, tuple)) and len(rng) == 2:
            return int(rng[0]), int(rng[1])
    if text:
        return part_range(text, page_map, part_chars or len(text), k, count)
    return (round((k - 1) * text_len / max(1, count)), round(k * text_len / max(1, count)))


def _gaps_for(job: dict, code: str, rng: tuple[int, int]) -> list[dict]:
    """This section's unread stretches of a settled job's part, with reasons.
    A stretch the job neither answered nor recorded as a gap is unread too: a
    job the reaper failed, or one the cancel skipped, wrote nothing."""
    g = _g(job)
    gaps = []
    for gap in g.get("gaps") or []:
        if not isinstance(gap, dict):
            continue
        codes = gap.get("codes")
        if codes is not None and code not in codes:
            continue
        gaps.append({"start": int(gap.get("start", rng[0])), "end": int(gap.get("end", rng[1])),
                     "reason": gap.get("reason") or "part_failed",
                     "upstream": gap.get("upstream") or "", "split": gap.get("split"),
                     "knowledge_chars": gap.get("knowledge_chars"),
                     "guides": gap.get("guides")})
    answered = [(int(a[0]), int(a[1])) for a in g.get("answered") or []
                if isinstance(a, (list, tuple)) and len(a) == 3 and code in (a[2] or [])]
    missing = _subtract([rng], union(answered + [(x["start"], x["end"]) for x in gaps]))
    reason = "run_cancelled" if job.get("status") == "skipped" else "part_failed"
    gaps += [{"start": s, "end": e, "reason": reason, "upstream": "", "split": None}
             for s, e in missing]
    for gap in gaps:
        gap["words"] = reason_words(gap["reason"], upstream=gap.get("upstream"),
                                    split=gap.pop("split", None),
                                    knowledge_chars=gap.pop("knowledge_chars", None),
                                    guides=gap.pop("guides", None))
    return gaps


def _set_view(set_id: str, jobs: list[dict], code: str, can_wait: bool, text_len: int,
              page_map: list, text: str) -> ReadingView:
    parts = max(int(_g(j).get("parts") or 1) for j in jobs)
    part_chars = max(int(_g(j).get("part_chars") or 0) for j in jobs)
    by_part: dict[int, list[dict]] = {}
    for j in jobs:
        by_part.setdefault(int(_g(j).get("part") or 1), []).append(j)
    facts: list[dict] = []
    scores: dict[int, float] = {}
    read: list[tuple[int, int]] = []
    unread: list[dict] = []
    pending = False
    for k in range(1, parts + 1):
        pj = sorted(by_part.get(k, []), key=_job_order)
        rng = _part_rng(pj, k, parts, part_chars, text, page_map, text_len)
        for j in pj:
            facts += [f for f in j.get("facts") or []
                      if isinstance(f, dict) and f.get("section_code") == code]
            for key, value in ((_g(j).get("page_scores") or {}).get(code) or {}).items():
                try:
                    key, value = int(key), float(value)
                except (TypeError, ValueError):
                    continue
                if value > scores.get(key, 0.0):
                    scores[key] = value
        settled = [j for j in pj if j.get("status") in _SETTLED]
        waiting = [j for j in pj if j.get("status") in ("queued", "running")]
        clean = [j for j in settled if not _gaps_for(j, code, rng)]
        if waiting and not clean:
            if can_wait:
                pending = True
                continue
            if not settled:
                unread.append({"start": rng[0], "end": rng[1], "reason": "reading_pending",
                               "words": reason_words("reading_pending"), "part": k})
                continue
        if not settled:
            unread.append({"start": rng[0], "end": rng[1], "reason": "no_reading",
                           "words": reason_words("no_reading"), "part": k})
            continue
        newest = clean[-1] if clean else settled[-1]
        gaps = _gaps_for(newest, code, rng)
        unread += [{"start": x["start"], "end": x["end"], "reason": x["reason"],
                    "words": x["words"], "part": k} for x in gaps]
        read += _subtract([rng], [(x["start"], x["end"]) for x in gaps])
    with_calls = [j for j in jobs if _g(j).get("calls") or _g(j).get("reused_from")]
    status = "pending" if pending else ("partial" if unread else "complete")
    reused = sorted({str((_g(j).get("reused_from") or {}).get("run_id") or "")
                     for j in jobs if isinstance(_g(j).get("reused_from"), dict)} - {""})
    return ReadingView(status=status, set_id=set_id, parts=parts, read=union(read),
                       unread=sorted(unread, key=lambda u: u["start"]),
                       facts=dedupe_facts(facts, per_section=False), page_scores=scores,
                       offline=bool(with_calls) and all(_g(j).get("offline") for j in with_calls),
                       job_ids=[j.get("job_id") for j in sorted(jobs, key=_job_order)],
                       reused_from=reused, part_chars=part_chars,
                       reused_parts=_reused_parts(jobs))


def _reused_parts(jobs: list[dict]) -> list[dict]:
    """Each run a set's parts were reused from, with those parts, by the same
    jobs `reused_from` is read from: `[{"run_id", "parts": [1, 3, 4]}]`, in the
    order of each run's first part."""
    by_run: dict[str, set[int]] = {}
    for j in jobs:
        source = _g(j).get("reused_from")
        if not isinstance(source, dict) or not source.get("run_id"):
            continue
        try:
            part = int(_g(j).get("part") or 1)
        except (TypeError, ValueError):
            continue
        by_run.setdefault(str(source["run_id"]), set()).add(part)
    entries = [{"run_id": run_id, "parts": sorted(parts)} for run_id, parts in by_run.items()]
    return sorted(entries, key=lambda e: (e["parts"][0], e["run_id"]))


def _number_ranges(numbers: list[int]) -> str:
    """`1, 3–4`: the numbers in order, each run of consecutive ones as one range,
    written with an en dash as a range of pages is (`pp. 1–3`)."""
    nums = sorted(set(numbers))
    out: list[str] = []
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}{_EN_DASH}{nums[j]}")
        i = j + 1
    return ", ".join(out)


def reuse_words(reused_parts: list, parts: int) -> str:
    """What a reading reused from earlier runs says (A7, RC-REUSE-LINE):
    `reused from run <id>` when every one of its `parts` parts came from that
    one run; otherwise one clause per run, `parts 1, 3–4 reused from run <id>`
    (`part 2 reused from run <id>` for a single part), joined by "; ". ""
    when nothing was reused. The source line, the reading line and the trace
    line all say these words."""
    entries = []
    for entry in reused_parts or []:
        if not isinstance(entry, dict) or not entry.get("run_id"):
            continue
        nums = sorted({int(p) for p in entry.get("parts") or []
                       if isinstance(p, int) and not isinstance(p, bool)})
        if nums:
            entries.append((str(entry["run_id"]), nums))
    if not entries:
        return ""
    count = int(parts or 0)
    if len(entries) == 1 and count > 0 and entries[0][1] == list(range(1, count + 1)):
        return f"reused from run {entries[0][0]}"
    return "; ".join(f"{'part' if len(nums) == 1 else 'parts'} {_number_ranges(nums)} "
                     f"reused from run {run_id}" for run_id, nums in entries)


def reading_view(jobs: list[dict], *, section_code: str, sha256: str | None, can_wait: bool,
                 text_len: int, page_map: list, text: str = "") -> ReadingView:
    """What the run's reading pass gave this document for this section. `jobs`
    are the run's reading jobs for the document, as `{"job_id", "doc_id",
    "status", "updated_at", "grounding", "facts"}`. The newest complete set
    is used, else the newest partial one, else the newest pending one. A
    caller that cannot wait reads a pending set as partial."""
    cands = []
    for j in jobs or []:
        if not isinstance(j, dict) or not _names(j, section_code):
            continue
        known = _g(j).get("doc_sha256")
        if sha256 and known and known != sha256:
            continue
        cands.append(j)
    if not cands:
        return ReadingView(status="none", set_id="", parts=0, read=[], unread=[], facts=[],
                           page_scores={}, offline=False, job_ids=[])
    sets: dict[str, list[dict]] = {}
    for j in cands:
        sets.setdefault(str(_g(j).get("set_id") or ""), []).append(j)
    views = []
    for set_id, sj in sets.items():
        view = _set_view(set_id, sj, section_code, can_wait, text_len, page_map, text)
        views.append((min(_job_order(j) for j in sj), view))
    views.sort(key=lambda v: v[0])
    for wanted in ("complete", "partial", "pending"):
        found = [v for _o, v in views if v.status == wanted]
        if found:
            return found[-1]
    return views[-1][1]
