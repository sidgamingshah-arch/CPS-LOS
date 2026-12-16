"""The proof test (spec §3): is this site, and this document, the entity's own?

"The site must show the entity's exact legal name and its stock code or
registration number, and the report inside must name the same entity. Names
may be in a non-Latin script; match on the registration number rather than the
spelling. This rejects lookalike and unofficial sites, and catches a wrong link."

THE IDENTIFIER DOES THE WORK. Anyone can put "Acme Holdings plc" on a page; a
lookalike or a fan site rarely carries the company number as well, and a link
to the wrong Acme carries a different one. So the identifier is required on the
page in every case, and the name is required alongside it wherever the name
and the page are in a script the comparison can be trusted on.

"Exact" means exact as the company writes it, read through typography: case,
spacing, curly quotes, "&" for "and", and the legal-form abbreviations the
company acts allow interchangeably ("Limited"/"Ltd", "Public Limited
Company"/"PLC"). It does not mean a fuzzy match. "Acme Holding" is not "Acme
Holdings", and a site that writes one when the register says the other fails.

Pure throughout: no database, no network.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass
class ProofResult:
    ok: bool
    name_found: bool
    identifier_found: str | None
    reason: str


def normalise_identifier(value: str) -> str:
    """Upper-case, separators removed: "CIN: L17110-MH1973" style noise gone.

    "49 004 028 077", "49-004-028-077" and "49004028077" are one ABN, and a
    page writes whichever its designer liked. A label the caller left on the
    value ("CIN:", "Reg. No.") is NOT stripped here — a caller should pass the
    identifier — but separators always are.
    """
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"[^0-9A-Za-z]", "", text).upper()


# Below this an identifier proves nothing: "5" or "AB" is on every page.
_MIN_IDENTIFIER = 3
# A purely numeric identifier is matched with or without leading zeros only
# when the digits that remain are this many or more. "00445790" and "445790"
# are both Tesco's company number as printed; "0005" and "5" are not usefully
# the same stock code, because "5" is everywhere.
_MIN_SIGNIFICANT_DIGITS = 4


def _identifier_pattern(norm: str) -> re.Pattern[str] | None:
    if len(norm) < _MIN_IDENTIFIER:
        return None
    if norm.isdigit():
        core = norm.lstrip("0")
        if len(core) >= _MIN_SIGNIFICANT_DIGITS:
            body = r"(?:0[\s\-./]?)*" + r"[\s\-./]?".join(map(re.escape, core))
        else:
            body = r"[\s\-./]?".join(map(re.escape, norm))
    else:
        body = r"[\s\-./]?".join(map(re.escape, norm))
    return re.compile(rf"(?<![0-9A-Za-z]){body}(?![0-9A-Za-z])", re.I)


def _find_identifier(text: str, identifiers: list[str]) -> tuple[str | None, bool]:
    """(the identifier found, whether any identifier was usable at all)."""
    page = unicodedata.normalize("NFKC", text or "")
    usable = False
    for raw in identifiers or []:
        pattern = _identifier_pattern(normalise_identifier(raw))
        if pattern is None:
            continue
        usable = True
        if pattern.search(page):
            return str(raw), True
    return None, usable


# ------------------------------------------------------------------- names

# Longest first: they are applied in order, and "limited" -> "ltd" run before
# "public company limited" would leave the long form unrecognisable.
_LEGAL_FORMS = [
    (r"public company limited", "pcl"),
    (r"public limited company", "plc"), (r"private limited company", "pvt ltd"),
    (r"private limited", "pvt ltd"), (r"pvt\.? ltd", "pvt ltd"), (r"limited", "ltd"),
    (r"incorporated", "inc"), (r"corporation", "corp"), (r"company", "co"),
    (r"aktiengesellschaft", "ag"), (r"gesellschaft mit beschränkter haftung", "gmbh"),
    (r"société anonyme", "sa"), (r"sociedad anónima", "sa"), (r"societ[àa] per azioni", "spa"),
    (r"naamloze vennootschap", "nv"), (r"aktiebolag", "ab"),
    (r"berhad", "bhd"), (r"tbk\.?", "tbk"),
]
_FORM_RES = [(re.compile(rf"\b{pattern}\b"), short) for pattern, short in _LEGAL_FORMS]
_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
                         "\u2010": "-", "\u2011": "-", "\u2013": "-", "\u2014": "-",
                         "\u00a0": " "})


def _name_tokens(text: str) -> str:
    """A name reduced to its comparable words, space-joined and space-padded."""
    text = unicodedata.normalize("NFKC", text or "").translate(_QUOTES).casefold()
    # Dots, slashes and apostrophes go without a space: "S.A.", "N.V." and
    # "A/S" are the legal forms "SA", "NV" and "AS", and a space would make
    # them two one-letter words that match nothing.
    text = text.replace("&", " and ")
    text = re.sub(r"[./']", "", text)
    text = re.sub(r"[^\w]+", " ", text)
    for pattern, short in _FORM_RES:
        text = pattern.sub(short, text)
    return f" {' '.join(text.split())} "


def _name_present(text: str, legal_name: str) -> bool:
    name = _name_tokens(legal_name)
    if not name.strip():
        return False
    return name in _name_tokens(text)


_LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
_LETTER = re.compile(r"[^\W\d_]")


def latin_share(text: str) -> float:
    """Share of the letters in `text` that are Latin script; 0.0 with no letters."""
    letters = _LETTER.findall(text or "")
    return (len(_LATIN.findall(text or "")) / len(letters)) if letters else 0.0


def _non_latin(text: str) -> bool:
    """Whether a name comparison in this text cannot be trusted.

    For a NAME, any non-Latin letter at all: "トヨタ自動車株式会社" and the
    register's romanised "TOYOTA MOTOR CORPORATION" are one company that no
    string comparison will ever equate. For a PAGE, a majority: a Japanese
    investor page with the English name in its footer is still a Japanese page.
    """
    letters = _LETTER.findall(text or "")
    return bool(letters) and latin_share(text) < 0.5


def _name_is_non_latin(name: str) -> bool:
    letters = _LETTER.findall(name or "")
    return bool(letters) and len(_LATIN.findall(name or "")) < len(letters)


def page_proves_entity(text: str, *, legal_name: str,
                       identifiers: list[str]) -> ProofResult:
    """Does this page prove it belongs to the entity (§3)?

    The identifier is required. The exact legal name is required too, unless
    the name or the page is in a non-Latin script — there §3 says to match on
    the registration number rather than the spelling.
    """
    found, usable = _find_identifier(text, identifiers)
    name_found = _name_present(text, legal_name)
    if not usable:
        return ProofResult(False, name_found, None,
                           "no registration number or stock code long enough to prove "
                           "the entity was supplied")
    if found is None:
        return ProofResult(False, name_found, None,
                           "the page does not show the entity's registration number or "
                           "stock code")
    if name_found:
        return ProofResult(True, True, found,
                           f"the page shows the legal name and identifier {found}")
    if _name_is_non_latin(legal_name) or _non_latin(text):
        return ProofResult(True, False, found,
                           f"the page shows identifier {found}; the name is in a non-Latin "
                           "script, so the identifier alone proves it (§3)")
    return ProofResult(False, False, found,
                       f"the page shows identifier {found} but not the exact legal name "
                       f"'{legal_name}'")


def document_names_entity(text: str, *, legal_name: str,
                          identifiers: list[str]) -> ProofResult:
    """Does the downloaded document name the same entity (§3, "the report
    inside must name the same entity")? The legal name or an identifier is
    enough: a report names itself on its cover, and a filing carries the
    number it was filed under."""
    found, _usable = _find_identifier(text, identifiers)
    name_found = _name_present(text, legal_name)
    if name_found or found:
        what = (f"the legal name and identifier {found}" if name_found and found
                else "the legal name" if name_found else f"identifier {found}")
        return ProofResult(True, name_found, found, f"the document names the entity by {what}")
    return ProofResult(False, False, None,
                       "the document names the entity by neither its legal name nor an "
                       "identifier")
