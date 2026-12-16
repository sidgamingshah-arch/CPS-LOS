"""Check 1 of the permission gate: do the site's terms of use forbid robots?

Spec §4: "The site's terms of use do not forbid robots or automated access", and
"Unclear means no". So the reading has three outcomes, and only one of them
lets a download happen:

    permitted   the terms do not forbid automated access
    forbidden   they do — the entity goes to the analyst
    unclear     the reader cannot tell — and that is a fail, never a guess

TWO READERS, ONE OF THEM IN CHARGE. The deterministic reader here is the floor.
It is cheap, the same on every run, and it says why. A model reading (the
genai `read-terms` endpoint) exists for spec §6 layer 1 — "make unclear rare" —
because genuinely permissive terms in a language or a phrasing these patterns
cannot place would otherwise all land on an analyst's desk. `combine` is where
the two meet, and it is written so the model can only ever do two things:

  * turn a SOFT unclear into permitted, and only at confidence >= the floor;
  * make anything stricter.

It can never upgrade a forbidden reading, and never upgrade a HARD unclear.
A hard unclear is a reading that found the words the spec itself names as a
fail — "personal use only" (§4) — or a restriction of the same kind, and no
amount of model confidence turns those words into permission.

A RESTRICTION ON COMMERCIAL USE IS NOT A CHECK. §4's note records that the
commercial-use check was removed by decision: the analyst takes the company's
own copy and compliance decides whether a licence is needed. So "non-commercial
use only" neither fails nor passes a site here. It is named in the reason, so
the receipt shows compliance what the terms said.

Pure throughout: no database, no network.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

PERMITTED, FORBIDDEN, UNCLEAR = "permitted", "forbidden", "unclear"
VERDICTS = (PERMITTED, FORBIDDEN, UNCLEAR)


@dataclass
class TermsReading:
    verdict: str        # "permitted" | "forbidden" | "unclear"
    reason: str
    quote: str
    method: str         # "deterministic" | "model" | "combined"
    confidence: float
    hard: bool          # True: the model may NOT upgrade this reading


# ------------------------------------------------------------ normalisation

_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u02bc": "'", "\u201c": '"',
                         "\u201d": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-",
                         "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u00a0": " ",
                         "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": ""})


def _normalise(text: str) -> str:
    """NFKC, straight quotes, one kind of hyphen, no invisible characters.

    Without it "can\u2019t" is not "can't", "non\u2011commercial" is not
    "non-commercial", and a full-width Japanese digit is not a digit — each a
    prohibition, or a restriction, the patterns below would read straight past.
    """
    text = unicodedata.normalize("NFKC", text or "").translate(_QUOTES)
    lines = (re.sub(r"[ \t\f\v]+", " ", ln).strip() for ln in text.splitlines())
    return "\n".join(lines).strip()


_LIST_ITEM = re.compile(r"^(?:[-*•·▪◦‣]|\(?[a-z]\)|\(?[ivx]{1,4}\)"
                        r"|\d{1,2}[.)]|[a-z][.)])\s+", re.I)
_LIST_TAIL = re.compile(r"(?:;|; or|; and|, or|, and|,)$", re.I)
_ABBREVIATIONS = re.compile(r"\b(?:e\.g|i\.e|etc|incl|inc|ltd|no|co|corp|cf|viz)\.", re.I)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])")
# A clause boundary inside one sentence. "Search engine robots may index the
# site, but you must not republish it" is a permission and an unrelated
# prohibition; read as one window, the robots and the "must not" meet and a
# permissive site reads as forbidden.
#
# Only at a comma or semicolon followed by a conjunction that starts a new
# clause. A bare "provided" or a parenthetical ", however," is not one: split
# there, "use of robots to access the information provided is prohibited" loses
# its "prohibited" to the next window and a ban reads as silence.
_CLAUSE_BREAK = re.compile(r"[,;]\s+(?:but|whereas|although|provided\s+that|except\s+that)\s+"
                           r"|;\s+however,?\s+", re.I)


def _windows(text: str) -> list[str]:
    """Clauses to read, each with the context that governs it.

    A legal list puts the prohibition in its lead-in and the object in the items:

        You agree that you will not:
        - use any robot, spider or other automatic device ...

    Read item by item, the item has the robot and no "not"; read as one
    paragraph, the next unrelated clause inherits the "not". So a lead-in ending
    in a colon is carried onto the list items that follow it, and stops at the
    first line that is not one.
    """
    paragraphs: list[list[str]] = [[]]
    for line in text.split("\n"):
        if not line:
            paragraphs.append([])
        else:
            paragraphs[-1].append(line)
    units: list[tuple[str, bool]] = []
    for para in paragraphs:
        buffer: list[str] = []
        for line in para:
            if _LIST_ITEM.match(line) or _LIST_TAIL.search(line) or line.endswith(":"):
                if buffer:
                    units.extend((s, False) for s in _sentences(" ".join(buffer)))
                    buffer = []
                units.append((line, bool(_LIST_ITEM.match(line) or _LIST_TAIL.search(line))))
            else:
                buffer.append(line)
        if buffer:
            units.extend((s, False) for s in _sentences(" ".join(buffer)))

    windows: list[str] = []
    lead = ""
    for unit, is_item in units:
        if is_item and lead:
            windows.append(f"{lead} {unit}")
            continue
        lead = unit if unit.rstrip().endswith((":", "：")) else ""
        windows.extend(_CLAUSE_BREAK.split(unit) if not lead else [unit])
    return [w for w in windows if w.strip()]


def _sentences(paragraph: str) -> list[str]:
    protected = _ABBREVIATIONS.sub(lambda m: m.group(0)[:-1] + "\u2024", paragraph)
    return [s.replace("\u2024", ".").strip() for s in _SENTENCE_END.split(protected)
            if s.strip()]


# --------------------------------------------------------------- vocabulary

# Words that are about software visiting a site, whatever the sentence says.
_EN_STRONG = (r"\b(?:robots?|spiders?|spidering|web[-\s]?crawl\w*|crawl(?:er|ers|ing)"
              r"|crawl|scrap(?:e|er|ers|ing)|screen[-\s]?scrap\w*|page[-\s]?scrap\w*"
              r"|web[-\s]?scrap\w*|bots?|web[-\s]?harvest\w*|offline\s+(?:readers?|browsers?)"
              r"|(?:mass|bulk)\s+download\w*"
              r"|(?:automated|automatic)\s+(?:access\w*|requests?|quer(?:y|ies)|retrieval"
              r"|download\w*|agents?|collection|extraction|data\s+(?:collection|gathering"
              r"|extraction))"
              r"|(?:data|content)\s+(?:extraction|gathering)\s+tools?)\b")
# Words that only matter with a prohibition: "automated systems" is as likely to
# describe the site's own fraud screening as the reader's tools, and "we do not
# engage in data mining of your personal data" is a privacy promise.
_EN_GENERIC = (r"\b(?:any\s+(?:other\s+)?(?:automated|automatic)\b"
               r"|data[-\s]?mining|text\s+and\s+data\s+mining|data[-\s]?harvest\w*"
               r"|(?:automated|automatic)\s+(?:means|tools?|systems?|software|scripts?"
               r"|process(?:es)?|programs?|methods?|methodolog\w+|devices?|technolog\w+"
               r"|mechanisms?|services?))")

# One alternation per language: the robots-and-automation vocabulary, and the
# words that forbid. A prohibition caught in German is as binding as one in
# English, and forbidden is the safe direction to be right in — so the reader
# looks for prohibitions in every language it has words for, while it only ever
# grants permission on English it can read with confidence.
_FOREIGN_TERMS = "|".join([
    # de
    r"\broboter\w*|\bspider\w*|\bcrawler\w*|\bscraper\w*|\bscraping\b|\bdata[-\s]?mining\b"
    r"|\bautomatisiert\w*\s+(?:verfahren|mittel|programm\w*|abfrage\w*|system\w*|zugriff\w*"
    r"|software|werkzeug\w*|tools?)|\bautomatisch\w*\s+(?:verfahren|mittel|programm\w*"
    r"|abfrage\w*|system\w*|zugriff\w*|auslesen)",
    # fr
    r"\baraign[ée]es?\b|\baspirateurs?\s+de\s+sites?|\bmoissonnage\b"
    r"|\b(?:moyens?|logiciels?|outils?|proc[ée]d[ée]s?|syst[èe]mes?|extraction|collecte)"
    r"\s+automatis\w+|\bfouille\s+de\s+textes?",
    # es / pt / it
    r"\bara[ñn]as?\b|\brastreador\w*|\bmedios?\s+automatizad\w+|\bherramientas?\s+automatizad\w+"
    r"|\bsistemas?\s+automatizad\w+|\bprogramas?\s+automatizad\w+|\bminer[íi]a\s+de\s+datos"
    r"|\brob[ôo]s\b|\braspagem\b|\bmeios\s+automatizad\w+|\bferramentas\s+automatizad\w+"
    r"|\bminera[çc][ãa]o\s+de\s+dados|\bmezzi\s+automatizzati|\bstrumenti\s+automati\w+"
    r"|\bsistemi\s+automatizzati|\bprogrammi\s+automatici|\bestrazione\s+automatica",
    # nl / pl / sv / da / fi / cs / ro
    r"\bgeautomatiseerde\s+\w+|\bscrapen\b|\bdatamining\b|\bautomatyczn\w+|\broboty\b"
    r"|\brobotar\b|\bautomatiserade?\b|\brobotter\b|\bautomatiserede\b|\brobotit\b"
    r"|\bautomaattis\w+|\bautomatizovan\w+|\brobo[țt]i\b|\bautomatizat\w*",
    # ja / zh / ko / ar — no word boundaries in these scripts
    r"ロボット|クローラ|スクレイピング|スパイダー|自動化された|自動的に(?:取得|収集|アクセス)"
    r"|プログラム等による|データマイニング|ボット"
    r"|机器人|機器人|爬虫|爬蟲|网络蜘蛛|網絡蜘蛛|蜘蛛程序|自动化|自動化|自动抓取|自動抓取"
    r"|抓取|数据挖掘|數據挖掘|資料探勘"
    r"|로봇|크롤러|크롤링|스크래핑|스파이더|자동화된|데이터\s?마이닝"
    r"|الروبوتات|روبوت|برامج الزحف|الزواحف|العناكب|الوسائل الآلية|وسائل آلية|أدوات آلية"
    r"|البرامج الآلية|التنقيب عن البيانات",
])
_FOREIGN_PROHIBIT = "|".join([
    r"\buntersagt\b|\bverboten\b|\bunzul[äa]ssig\b|\bnicht\s+(?:gestattet|erlaubt|zul[äa]ssig)"
    r"|\bohne\s+(?:\w+\s+){0,3}(?:zustimmung|genehmigung|einwilligung|erlaubnis)|\bkeine?[nr]?\b",
    r"\binterdit\w*|\bprohib\w*|\bn'est\s+pas\s+(?:autoris|permis)\w*"
    r"|\bne\s+sont\s+pas\s+(?:autoris|permis)\w*|\bsans\s+(?:l')?(?:\w+\s+){0,2}"
    r"(?:autorisation|accord|consentement)|\bs'engage\s+[àa]\s+ne\s+pas",
    r"\bprohibid\w*|\bse\s+proh[íi]be\b|\bno\s+(?:est[áa]n?|se)\s+permit\w*"
    r"|\bno\s+(?:podr[áa]n?|deber[áa]n?)\b|\bsin\s+(?:la\s+)?(?:\w+\s+){0,2}"
    r"(?:autorizaci[óo]n|consentimiento|permiso)",
    r"\bproibid\w*|\bvedad\w*|\bn[ãa]o\s+(?:[ée]|s[ãa]o)\s+(?:permitid|autorizad)\w*"
    r"|\bsem\s+(?:a\s+)?(?:\w+\s+){0,2}(?:autoriza[çc][ãa]o|consentimento)",
    r"\bvietat\w*|\bproibit\w*|\bnon\s+(?:[èe]|sono)\s+(?:consentit|permess)\w*"
    r"|\bsenza\s+(?:la\s+|il\s+)?(?:\w+\s+){0,2}(?:autorizzazione|consenso)",
    r"\bverboden\b|\bniet\s+toegestaan\b|\bzonder\s+(?:\w+\s+){0,2}(?:toestemming|goedkeuring)",
    r"\bzabronion\w*|\bzakazan\w*|\bniedozwolon\w*|\bf[öo]rbjud\w*|\binte\s+till[åa]t\w*"
    r"|\bforbudt\b|\bikke\s+tilladt\b|\bkielletty\b|\bkielletään\b|\bei\s+sallittu\b"
    r"|\bzak[áa]z[áa]n\w*|\bnen[íi]\s+povolen\w*|\binterzis\w*|\bnu\s+este\s+permis\w*",
    r"禁止|禁じ|行わないで|しないで|してはなりません|してはいけません|お断り|ご遠慮"
    r"|不得|严禁|嚴禁|不允许|不允許|不准|未经|未經"
    r"|금지|금합니다|안\s?됩니다|허용되지\s?않|허용하지\s?않|사용할\s?수\s?없"
    r"|يحظر|يُحظر|محظور|ممنوع|لا يجوز|لا يسمح|لا يُسمح|غير مسموح",
])

_STRONG = re.compile(_EN_STRONG, re.I)
_ANY_TERM = re.compile(f"{_EN_STRONG}|{_EN_GENERIC}|{_FOREIGN_TERMS}", re.I)

_EN_PROHIBIT = re.compile(
    r"\b(?:prohibit(?:s|ed|ion)?|forbid(?:s|den)?|ban(?:s|ned)?|disallow(?:s|ed)?"
    r"|unauthori[sz]ed|not\s+(?:be\s+)?(?:permitted|allowed|authori[sz]ed|tolerated)"
    r"|agrees?\s+not\s+to|undertakes?\s+not\s+to|refrain\s+from"
    # A ban that lifts only with the site's consent is a ban: the tool has none.
    r"|(?:without|requires?|subject\s+to|only\s+with|unless\s+(?:you\s+have\s+)?"
    r"(?:obtained|received|have))\s+(?:the\s+)?(?:our|its|their|[\w&.-]+'s)?\s*"
    r"(?:(?:express|explicit|prior|advance|specific|written)\s+){0,3}(?:consent|permission"
    r"|authori[sz]ation|approval|agreement|licen[cs]e))\b", re.I)
# Negated modals are prohibitions when they bind the reader. "We do not ..." is
# the site describing itself — "we do not engage in data mining of your personal
# data" is a privacy promise, not a ban — unless it is "we do not permit".
_EN_NEGATED = re.compile(
    r"\b(?:(?:may|must|shall|will|should|can|could|do|does)\s+not|cannot|can't|couldn't"
    r"|don't|doesn't|won't|mustn't|shouldn't|shan't|never)\b", re.I)
_WE_BEFORE = re.compile(r"\bwe\s+(?:\w+\s+)?$", re.I)
_WE_PERMIT_AFTER = re.compile(r"^\s+(?:permit|allow|authori[sz]e|tolerate|accept|consent)",
                              re.I)
_NO_DETERMINER = re.compile(
    r"\bno\s+(?:(?:other|further|third[-\s]party|such|automated|automatic)\s+){0,2}"
    r"(?:robots?|spiders?|crawlers?|scrapers?|bots?|automated|automatic|data[-\s]?mining"
    r"|scraping|crawling|spidering)\b", re.I)
# "We do not prohibit crawlers that respect robots.txt" — a negated ban is a grant.
_NEGATED_BAN = re.compile(
    r"\b(?:(?:do|does|will|shall)\s+not|don't|doesn't)\s+(?:prohibit|forbid|ban|restrict"
    r"|object\s+to)\b|\b(?:is|are)\s+not\s+(?:prohibited|forbidden|banned|restricted)\b",
    re.I)
_EN_PERMIT = re.compile(
    r"\b(?:is|are)\s+(?:expressly\s+|hereby\s+|generally\s+)?(?:permitted|allowed|welcome[d]?"
    r"|authori[sz]ed)\b|\bmay\s+(?:freely\s+)?(?:use|access|index|crawl|download|retrieve"
    r"|visit)\b|\bmay\s+be\s+(?:freely\s+)?(?:accessed|crawled|indexed|retrieved|downloaded)\b"
    r"|\bwe\s+(?:welcome|permit|allow)\b|\bfree\s+to\s+(?:use|access|download)\b",
    re.I)
_FOREIGN_PROHIBIT_RE = re.compile(_FOREIGN_PROHIBIT, re.I)

# The spec names this one (§4): a "personal use only" line is unclear, and a fail.
_PERSONAL = re.compile("|".join([
    r"\b(?:for|to)\s+(?:your\s+|their\s+|the\s+user's\s+)?(?:own\s+)?(?:personal|private)"
    r"\s*(?:(?:,|and|or|/)\s*(?:non-?\s?commercial|private|personal|internal|informational"
    r"|information|individual|household|educational|domestic)\s*)*\s*(?:use|purposes?"
    r"|reference|viewing|consumption|information\s+only)\b",
    r"\b(?:personal|private)(?:\s*(?:,|and|or|/)\s*(?:non-?\s?commercial|private|personal"
    r"|individual))*\s+(?:use|viewing|purposes?)\s+only\b",
    r"\b(?:solely|only|strictly|purely|exclusively)\s+(?:for|as)\s+(?:your\s+)?(?:own\s+)?"
    r"(?:personal|private)\b",
    # the retail-site licence: "a limited licence to access and make personal use"
    r"\b(?:make|making)\s+(?:only\s+)?personal\s+use\b",
    # de fr es it nl pt
    r"\b(?:pers[öo]nlich\w*|privat\w*)\s+(?:und\s+nicht[-\s]?kommerziell\w*\s+)?"
    r"(?:gebrauch|nutzung|verwendung)\b",
    r"\busage\s+(?:strictement\s+)?(?:personnel|priv[ée])|\butilisation\s+(?:strictement\s+)?"
    r"(?:personnelle|priv[ée]e)|\bfins?\s+(?:strictement\s+)?(?:personnelles|priv[ée]es)",
    r"\buso\s+(?:exclusivamente\s+|esclusivamente\s+|estrictamente\s+)?(?:personal|privado"
    r"|personale|privato|pessoal)\b|\bfin[ie]s?\s+(?:personales|privados|personali|privati"
    r"|pessoais)\b",
    r"\b(?:persoonlijk|priv[ée])\s*gebruik\b",
    # ja zh ko ar
    r"個人的(?:な)?(?:利用|使用|目的)|私的(?:な)?(?:利用|使用)|個人利用"
    r"|个人(?:使用|用途|非商业)|個人(?:使用|用途|非商業)|私人(?:使用|用途)"
    r"|개인적(?:인)?\s?(?:용도|이용|사용)|개인\s?(?:용도|이용)|사적\s?(?:용도|이용)"
    r"|للاستخدام الشخصي|الاستخدام الشخصي",
]), re.I)

# Restrictions of the same kind as "personal use only": explicit, aimed at how
# the site is used, and not something a model reading may talk its way past.
_INTERFACE_ONLY = re.compile(
    r"\bby\s+any\s+means\s+other\s+than\s+(?:through|via)\s+(?:the|our)\s+(?:\w+\s+){0,3}"
    r"(?:interface|browser)\b|\bother\s+than\s+(?:through|via)\s+(?:a|the|our)\s+(?:\w+\s+)"
    r"{0,3}(?:interface|web\s+browser|browser)\b|\bonly\s+(?:through|via|using|with)\s+(?:a\s+)?"
    r"(?:standard\s+|conventional\s+|commercially\s+available\s+)?(?:web\s+)?browser\b"
    r"|\b(?:human|manual)\s+(?:visitors?|users?|use|access)\s+only\b", re.I)
_SYSTEMATIC = re.compile(
    r"\bsystematic(?:ally)?\s+(?:\w+\s+){0,2}?(?:retriev|extract|download|collect|cop(?:y|ie)"
    r"|harvest|re-?utili[sz])\w*", re.I)
_AUP = re.compile(r"\bacceptable\s+use\s+polic(?:y|ies)\b", re.I)
_COMMERCIAL = re.compile(
    r"\bnon-?\s?commercial\b|\bcommercial\s+(?:use|purposes?|exploitation|gain|re-?use"
    r"|redistribution)\b|\bfor\s+(?:any\s+)?commercial\b", re.I)
_ROBOTS_FILE = re.compile(r"\brobots(?:\.txt|\s+exclusion\s+(?:standard|protocol)"
                          r"|\s+meta\s+tags?|\s+file)\b", re.I)

# What makes text read as terms of use rather than a homepage, a 404 page or a
# cookie banner that a "terms" link redirected to.
_LEGAL_VOCABULARY = re.compile(
    r"terms\s+(?:of\s+use|and\s+conditions|&\s+conditions|of\s+service)|conditions\s+of\s+use"
    r"|liabil|warrant|governing\s+law|jurisdiction|indemn|intellectual\s+property|copyright"
    r"|trade\s?marks?|\bagree\b|disclaim|by\s+(?:using|accessing)", re.I)
_EN_STOPWORDS = frozenset(
    "the of and to in a is you that for this or by be on with any are as not may we our "
    "your it its from at an which all such these will shall have has use site website "
    "terms if no other without must only been their they those there than into about "
    "information content materials".split())
_MIN_WORDS = 60
_LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
_LETTER = re.compile(r"[^\W\d_]")


def _latin_share(text: str) -> float:
    letters = _LETTER.findall(text)
    return (len(_LATIN.findall(text)) / len(letters)) if letters else 0.0


def _confidently_english(text: str) -> bool:
    if _latin_share(text) < 0.85:
        return False
    words = re.findall(r"[a-z']+", text.lower())
    if not words:
        return False
    return sum(1 for w in words if w in _EN_STOPWORDS) / len(words) >= 0.25


def _prohibits(clause: str) -> bool:
    if _EN_PROHIBIT.search(clause) or _NO_DETERMINER.search(clause):
        return True
    if _FOREIGN_PROHIBIT_RE.search(clause):
        return True
    for m in _EN_NEGATED.finditer(clause):
        if _WE_BEFORE.search(clause[:m.start()]) and not _WE_PERMIT_AFTER.match(
                clause[m.end():]):
            continue
        return True
    return False


def _quote(text: str, limit: int = 400) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def _reading(verdict: str, reason: str, quote: str, confidence: float, hard: bool,
             method: str = "deterministic") -> TermsReading:
    return TermsReading(verdict=verdict, reason=reason, quote=_quote(quote),
                        method=method, confidence=confidence, hard=hard)


def read_terms_deterministic(text: str) -> TermsReading:
    """The rule-based reading of one site's terms of use.

    Order is severity: a prohibition anywhere decides before a personal-use
    line does, and either decides before the question of whether the rest of
    the text could be read at all — so a German ban is caught even though
    German terms are never PERMITTED by this reader.
    """
    body = _normalise(text)
    if not body:
        return _reading(UNCLEAR, "no terms-of-use text to read", "", 0.0, False)

    windows = _windows(body)
    for window in windows:
        clause = _ROBOTS_FILE.sub(" ", window)
        cleaned = _NEGATED_BAN.sub(" ", clause)
        if _ANY_TERM.search(cleaned) and _prohibits(cleaned):
            return _reading(FORBIDDEN, "the terms forbid robots or automated access",
                            window, 0.95, True)

    for window in windows:
        if _PERSONAL.search(window):
            return _reading(UNCLEAR, "the terms limit use to personal use only, which the "
                            "spec treats as unclear and so as a fail (§4)", window, 0.9, True)
        if _INTERFACE_ONLY.search(window):
            return _reading(UNCLEAR, "the terms restrict access to the site's own interface, "
                            "which does not permit automated access", window, 0.9, True)
        if _SYSTEMATIC.search(window) and _prohibits(window):
            return _reading(UNCLEAR, "the terms restrict systematic retrieval without "
                            "permission", window, 0.9, True)

    if not _confidently_english(body):
        return _reading(UNCLEAR, "the terms are not in a language this reader can read "
                        "with confidence", "", 0.0, False)
    if len(re.findall(r"\w+", body)) < _MIN_WORDS:
        return _reading(UNCLEAR, "too little text to be terms of use", "", 0.0, False)
    if len({m.group(0).lower() for m in _LEGAL_VOCABULARY.finditer(body)}) < 3:
        return _reading(UNCLEAR, "the text does not read as terms of use", "", 0.0, False)

    commercial = next((w for w in windows if _COMMERCIAL.search(w)), "")
    note = ("; it restricts commercial use, which is not an automated check — compliance "
            "decides whether a licence is needed (§4)") if commercial else ""

    for window in windows:
        clause = _ROBOTS_FILE.sub(" ", window)
        if not _STRONG.search(clause):
            continue
        if _NEGATED_BAN.search(clause) or _EN_PERMIT.search(clause):
            return _reading(PERMITTED, "the terms expressly allow automated access" + note,
                            window, 0.95, False)
    for window in windows:
        if _STRONG.search(_ROBOTS_FILE.sub(" ", window)):
            return _reading(UNCLEAR, "the terms mention automated access without saying "
                            "whether it is allowed", window, 0.0, False)
    aup = next((w for w in windows if _AUP.search(w)), "")
    if aup:
        return _reading(UNCLEAR, "the terms incorporate a separate acceptable-use policy "
                        "that was not read", aup, 0.0, False)
    return _reading(PERMITTED, "the terms do not forbid robots or automated access" + note,
                    commercial, 0.85, False)


# ----------------------------------------------------------- licence notes

# The user's decision 4 for industry reports (ruling R6): RECORD, DON'T BLOCK.
# A publisher's terms often restrict what may be done with its reports once
# they are read — no commercial use without a licence, no redistribution, no
# reproduction without written permission. None of that is about whether a
# robot may fetch them, which is the only question check 1 asks, so none of it
# is a check. It is quoted, sentence by sentence, onto the receipt, the
# library entry and the filed document, so compliance reads what the publisher
# said instead of a summary of it.
#
# Each pattern needs a RESTRICTION, not a mention: "all content is protected by
# copyright" restricts nothing, and quoted it would put a note on every site in
# the world and make the real ones unreadable.
_LICENCE_PATTERNS = (
    _COMMERCIAL,
    re.compile(r"\b(?:re-?distribut\w*|re-?sell\w*|re-?sale|re-?publish\w*|sub-?licen[cs]\w*"
               r"|share\s+(?:it|them|the\s+\w+)\s+with\s+(?:any\s+)?third\s+part)", re.I),
    re.compile(r"\b(?:no\s+part\s+of|may\s+not\s+be|must\s+not\s+be|shall\s+not\s+be)\b[^.]{0,120}"
               r"\b(?:reproduc\w*|copied|transmitted|distributed|stored)\b"
               r"|\bwithout\s+(?:the\s+)?(?:express\s+|explicit\s+)?(?:prior\s+)?written\s+"
               r"(?:consent|permission|authori[sz]ation)\b|\ball\s+rights\s+reserved\b", re.I),
)
# Enough for compliance to see every kind of restriction a page carries, and
# few enough that a page written as a list of thirty prohibitions does not fill
# the receipt with them.
MAX_LICENCE_NOTES = 6


def licence_notes(text: str) -> list[str]:
    """Quotes of the clauses in `text` that restrict commercial use,
    redistribution or reproduction: each a sentence as the publisher wrote it,
    at most 400 characters, distinct, in the order they appear. Never a
    verdict: nothing here is read by `read_terms_deterministic` or `combine`."""
    body = _normalise(text)
    if not body:
        return []
    notes: list[str] = []
    for window in _windows(body):
        if any(p.search(window) for p in _LICENCE_PATTERNS):
            quote = _quote(window)
            if quote not in notes:
                notes.append(quote)
        if len(notes) >= MAX_LICENCE_NOTES:
            break
    return notes


# ----------------------------------------------------------------- combine

# The lowest floor `combine` will apply. A configured floor below one half would
# let a model that thinks permission LESS likely than not grant it, which is a
# guess, and §4 says the tool never proceeds on a guess.
MIN_FLOOR = 0.5


def _clamp(value: object) -> float:
    """A confidence in [0, 1]; anything that is not a finite number is 0.0.

    The same rule the endpoint applies, repeated because a reading can be
    built by hand: `True` is an int, and infinity clamped would arrive here as
    certainty.
    """
    if isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, number)) if math.isfinite(number) else 0.0


def _floor(value: object) -> float:
    """The configured floor, or the default when it is not a number at all.

    Not `_clamp`: a garbled setting clamped to 0.0 would then be lifted only to
    MIN_FLOOR, silently loosening the gate below what anybody configured.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.8
    return 0.8 if math.isnan(number) else min(1.0, number)


def _no_reading(model: TermsReading | None) -> bool:
    """True when the model did not, in substance, read the terms.

    The endpoint reports every failure — offline provider, unparseable reply,
    a verdict outside the closed set — as unclear at confidence 0.0. Read as a
    downgrade, that would turn every permitted site into a fallback whenever the
    model is down, so it is treated as the absence of a reading it is.
    """
    if model is None:
        return True
    if model.verdict not in VERDICTS:
        return True
    return model.verdict == UNCLEAR and _clamp(model.confidence) <= 0.0


def combine(det: TermsReading, model: TermsReading | None, *,
            floor: float = 0.8) -> TermsReading:
    """The one verdict the gate acts on.

        det \\ model      none     permitted≥floor   permitted<floor   unclear>0   forbidden
        permitted        det      permitted         permitted         unclear     forbidden
        unclear (soft)   det      PERMITTED         unclear           unclear     forbidden
        unclear (hard)   det      unclear (hard)    unclear (hard)    unclear     forbidden
        forbidden        det      forbidden         forbidden         forbidden   forbidden

    The single cell where the model raises the answer is a soft unclear met by a
    confident permitted. Every other cell is the stricter of the two.
    """
    floor = max(_floor(floor), MIN_FLOOR)

    if det.verdict not in VERDICTS:
        # A stored or hand-built reading with a verdict outside the set is not
        # a reading anybody can act on, and must not be upgradable either.
        det = TermsReading(verdict=UNCLEAR, reason=f"unrecognised reading '{det.verdict}'",
                           quote="", method=det.method or "deterministic",
                           confidence=0.0, hard=True)
    if det.verdict == FORBIDDEN and not det.hard:
        det = replace(det, hard=True)

    if _no_reading(model):
        return det
    assert model is not None
    confidence = _clamp(model.confidence)
    model_note = model.reason.strip() if model.reason else ""

    def merged(verdict: str, reason: str, quote: str, conf: float, hard: bool) -> TermsReading:
        return TermsReading(verdict=verdict, reason=reason, quote=_quote(quote),
                            method="combined", confidence=conf, hard=hard)

    if det.verdict == FORBIDDEN:
        return merged(FORBIDDEN, det.reason, det.quote, det.confidence, True)
    if model.verdict == FORBIDDEN:
        return merged(FORBIDDEN, "the model reading found a prohibition"
                      + (f": {model_note}" if model_note else ""),
                      model.quote or det.quote, confidence, True)
    if det.verdict == UNCLEAR and det.hard:
        return merged(UNCLEAR, det.reason, det.quote, det.confidence, True)
    if model.verdict == UNCLEAR:
        return merged(UNCLEAR, "the model reading could not confirm permission"
                      + (f": {model_note}" if model_note else ""),
                      model.quote or det.quote, confidence, False)
    # model.verdict == PERMITTED from here
    if det.verdict == PERMITTED:
        return merged(PERMITTED, det.reason, det.quote or model.quote,
                      max(_clamp(det.confidence), confidence), False)
    if confidence >= floor:
        return merged(PERMITTED, "the model reading found the terms permit automated access "
                      f"(confidence {confidence:.2f})" + (f": {model_note}" if model_note
                                                          else ""),
                      model.quote, confidence, False)
    return merged(UNCLEAR, f"{det.reason}; the model reading leaned towards permitted at "
                  f"{confidence:.2f}, below the {floor:.2f} floor", det.quote,
                  _clamp(det.confidence), False)


def model_reading(payload: dict | None) -> TermsReading | None:
    """A `read-terms` response as a TermsReading, or None when there is none.

    The endpoint already enforces the closed set; this repeats it, because the
    caller is a different service and the response crossed a network to get
    here.
    """
    if not isinstance(payload, dict):
        return None
    verdict = str(payload.get("verdict") or "").strip().lower()
    if verdict not in VERDICTS:
        verdict, confidence = UNCLEAR, 0.0
    else:
        confidence = _clamp(payload.get("confidence"))
    return TermsReading(verdict=verdict, reason=str(payload.get("reason") or "")[:300],
                        quote=str(payload.get("quote") or "")[:600], method="model",
                        confidence=confidence, hard=False)


# ------------------------------------------------------- finding the terms

_STRONG_LINK = re.compile(
    r"terms\s*(?:of|&|and)\s*(?:use|service|conditions)|website\s+terms|site\s+terms"
    r"|conditions\s+of\s+use|legal\s+terms|terms\s+and\s+conditions|nutzungsbedingungen"
    r"|conditions\s+(?:g[ée]n[ée]rales\s+)?d'utilisation|t[ée]rminos\s+(?:y\s+condiciones|de\s+uso)"
    r"|condiciones\s+de\s+uso|termini\s+(?:e\s+condizioni|di\s+(?:uso|utilizzo))"
    r"|condizioni\s+d'uso|gebruiksvoorwaarden|termos\s+(?:de\s+uso|e\s+condi[çc][õo]es)"
    r"|regulamin|warunki\s+korzystania|anv[äa]ndarvillkor|brugsbetingelser|k[äa]ytt[öo]ehdot"
    r"|podm[íi]nky\s+u[žz][íi]v[áa]n[íi]|termeni\s+[șs]i\s+condi[țt]ii"
    r"|利用規約|ご利用(?:にあたって|条件|上の注意)|サイトのご利用|使用条款|使用條款|服务条款"
    r"|服務條款|网站条款|網站條款|이용약관|사이트\s?이용|الشروط والأحكام|شروط الاستخدام", re.I)
_MEDIUM_LINK = re.compile(
    r"legal|disclaimer|mentions\s+l[ée]gales|aviso\s+legal|note\s+legali|rechtliche\s+hinweise"
    r"|haftungsausschluss|juridisch|informa[çc][õo]es\s+legais|法律声明|法律聲明|免责声明"
    r"|免責聲明|免責事項|법적\s?고지|إخلاء المسؤولية", re.I)
_WEAK_LINK = re.compile(r"\bterms\b|\bconditions\b|copyright|impressum|imprint", re.I)
_HREF_HINT = re.compile(
    r"terms|conditions|legal|disclaimer|nutzungsbedingungen|mentions-legales|aviso-legal"
    r"|note-legali|rechtliche|kiyaku|riyou", re.I)
_PRIVACY_LINK = re.compile(r"privacy|cookie|data\s+protection|datenschutz|confidentialit"
                           r"|privacidad|プライバシー|隐私|隱私|개인정보", re.I)


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.base: str | None = None
        self.anchors: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base" and attrs.get("href") and self.base is None:
            self.base = attrs["href"]
        elif tag == "a":
            self._close()
            self._href = attrs.get("href")
            self._text = [attrs.get("title") or "", attrs.get("aria-label") or ""]

    def handle_endtag(self, tag):
        if tag == "a":
            self._close()

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def _close(self):
        if self._href is not None:
            self.anchors.append((self._href, " ".join(" ".join(self._text).split())))
        self._href, self._text = None, []


def find_terms_links(html: str, base_url: str) -> list[str]:
    """Absolute links on a page that look like its terms of use, best first.

    Scored on the link's words, then its path, so "Terms of use" beats "Legal"
    beats a footer "Terms" — and a privacy or cookie policy is left out unless
    the same link also names the terms, because reading a privacy policy as the
    terms would find no ban on robots and call the site permitted.
    """
    parser = _AnchorParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # malformed markup: use what was parsed
        pass
    parser._close()
    # A page's <base href> is what its relative links resolve against. Ignored,
    # "legal/terms" on a page with a base would resolve to a different URL.
    base = urljoin(base_url, parser.base) if parser.base else base_url

    scored: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for index, (href, text) in enumerate(parser.anchors):
        href = (href or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        absolute = urljoin(base, href)
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            continue
        absolute = urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
        words = _normalise(text).lower()
        score = (3 if _STRONG_LINK.search(words) else 2 if _MEDIUM_LINK.search(words)
                 else 1 if _WEAK_LINK.search(words) else 0)
        if _HREF_HINT.search(parts.path):
            score = max(score, 2 if score else 1)
        if score == 0 or (score < 3 and _PRIVACY_LINK.search(f"{words} {parts.path}")
                          and not _WEAK_LINK.search(words)):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        scored.append((-score, index, absolute))
    return [url for _s, _i, url in sorted(scored)[:10]]
