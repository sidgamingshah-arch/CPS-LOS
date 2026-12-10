"""The screen's vocabulary by market (`knowledge/market_words.py`): the
properties of its sets, and what its words do on the market's ordinary
phrases (ADR-0048 section 3).

A word in these sets makes the screen keep a phrase, so no set may hold a
borrower's name, an invented test name, or a word the screen itself reads as a
legal suffix, an honorific or a name connector. Every name below is invented.
"""
from __future__ import annotations

import re

import pytest

from cam.services.document.knowledge import common_words as C
from cam.services.document.knowledge import market_words as M
from cam.services.document.knowledge import screen as S

WORD_SETS = {"PLACES": M.PLACES, "INSTITUTIONS": M.INSTITUTIONS, "DESCRIPTORS": M.DESCRIPTORS,
             "BUSINESS": M.BUSINESS, "GENERAL": M.GENERAL, "ACRONYMS": M.ACRONYMS}
ALL_SETS = {**WORD_SETS, "PLACE_PHRASES": M.PLACE_PHRASES}

# the invented names of the platform's tests and probes, and the other fictional
# company names that are used the same way
INVENTED = frozenset("""
contoso northwind fabrikam tailspin example placeholder test person adatum datum litware
proseware woodgrove wingtip relecloud lamna trey tailwind southridge vanarsdel humongous coho
lucerne munson
""".split())


def _norm(text: str) -> str:
    return re.sub(r"[.'’()\[\]]", "", " ".join(text.split())).casefold()


def _lists(pattern: str) -> dict[str, tuple[str, ...]]:
    """screen.py's own word lists whose names match: the source tuples, not
    the sets derived from them."""
    return {name: value for name, value in vars(S).items()
            if re.search(pattern, name) and isinstance(value, (tuple, list))
            and value and all(isinstance(v, str) for v in value)}


def _entries(values) -> set[str]:
    return {_norm(v) for v in values}


def _all_items():
    for kind, values in ALL_SETS.items():
        for item in values:
            yield kind, item


# ------------------------------------------------------------------ the sets
@pytest.mark.parametrize("kind,least", [
    ("PLACES", 1500), ("PLACE_PHRASES", 150), ("INSTITUTIONS", 200), ("DESCRIPTORS", 40),
    ("BUSINESS", 400), ("ACRONYMS", 150)])
def test_each_set_is_at_least_as_large_as_the_ruling_asks(kind, least):
    assert len(ALL_SETS[kind]) >= least, (kind, len(ALL_SETS[kind]))


def test_words_are_lower_case_single_words_and_acronyms_capitals():
    for kind, values in WORD_SETS.items():
        for word in values:
            assert word and not any(ch.isspace() for ch in word), (kind, word)
            if kind == "ACRONYMS":
                assert word == word.upper() and any(ch.isalpha() for ch in word), word
            else:
                assert word == word.lower(), (kind, word)


def test_place_phrases_are_lower_case_single_spaced_and_two_words_or_more():
    for phrase in M.PLACE_PHRASES:
        assert phrase == " ".join(phrase.split()) == phrase.lower(), phrase
        assert len(phrase.split()) >= 2, phrase


def test_no_word_is_an_invented_test_name():
    for kind, item in _all_items():
        for word in _norm(item).split():
            assert word not in INVENTED, (kind, item)


def test_no_word_is_a_legal_suffix_of_the_screen():
    suffixes = _entries(S.LEGAL_SUFFIXES)
    assert suffixes
    for kind, item in _all_items():
        assert _norm(item) not in suffixes, (kind, item)


def test_no_word_is_an_honorific_of_the_screen():
    """An honorific takes the name after it whatever the vocabulary says. An
    ambiguous one ("Gen", "Capt") is also an everyday word; a legal-structure
    descriptor stands before a legal form, never before a person's name, so
    "general" ("a General Trading LLC") may be one (FIX3 V3-2 and V3-5). An
    acronym may spell an honorific that counts only with its full stop
    ("SDR" and "Sdr."): in capitals it is the acronym, and it ends a sentence
    as acronyms do (test_an_acronym_spelt_like_an_honorific_ends_a_sentence)."""
    strong = _lists(r"HONORIFIC|AFTER_NAME")
    ambiguous = _lists(r"AMBIGUOUS")
    strong = {k: v for k, v in strong.items() if k not in ambiguous}
    assert strong and ambiguous
    strong_entries = _entries(w for v in strong.values() for w in v)
    ambiguous_entries = _entries(w for v in ambiguous.values() for w in v)
    dotted = _entries(S._HONORIFICS_DOTTED)
    for kind, item in _all_items():
        if kind == "ACRONYMS" and _norm(item) in dotted:
            continue
        assert _norm(item) not in strong_entries, (kind, item)
        if kind != "DESCRIPTORS":
            assert _norm(item) not in ambiguous_entries, (kind, item)


def test_no_word_is_a_name_connector_or_particle_of_the_screen():
    connectors = set(re.findall(r"[a-z]+", S._CONN)) | set(S._PARTICLES)
    for kind, values in WORD_SETS.items():
        for word in values:
            assert word.casefold() not in connectors, (kind, word)


def test_common_words_joins_every_set():
    """common_words.py also adds the few words its own rules name (FIX3, the
    work split), so each of its sets holds the market's set."""
    assert M.PLACES <= C.PLACES <= C.BUSINESS
    assert M.BUSINESS <= C.BUSINESS and M.GENERAL <= C.GENERAL and M.ACRONYMS <= C.ACRONYMS
    assert M.PLACE_PHRASES <= C.PLACE_PHRASES and M.INSTITUTIONS <= C.INSTITUTIONS
    assert M.DESCRIPTORS <= C.DESCRIPTORS


def test_the_sets_cover_each_market():
    """A sample of each market's places, institutions and finance words."""
    for word in ("jubail", "yanbu", "sohar", "duqm", "dhofar", "morbi", "jamnagar", "vapi",
                 "dahej", "mundra", "klang", "johor", "labuan", "jurong", "cikarang",
                 "rayong", "haiphong", "batangas", "sialkot", "narayanganj", "biyagama",
                 "birgunj", "gebze", "izmir", "mersin", "aqaba", "sokhna", "mombasa", "lagos",
                 "rotterdam", "texas", "ningbo", "ulsan"):
        assert word in M.PLACES or word in C.PLACES, word
    for phrase in ("jebel ali", "kuala lumpur", "ras al khaimah", "port klang", "tamil nadu",
                   "hong kong", "laem chabang"):
        assert phrase in M.PLACE_PHRASES, phrase
    for word in ("sebi", "secp", "bnm", "ojk", "bddk", "tadawul", "bursa", "adgm", "isdb",
                 "aaoifi", "nclt"):
        assert word in M.INSTITUTIONS, word
    for word in ("mainland", "offshore", "dormant", "shelf", "orphan", "nominee"):
        assert word in M.DESCRIPTORS, word
    for word in ("takaful", "sukuk", "murabaha", "waqf", "mudaraba", "kirana", "mandi",
                 "kharif", "khadi", "hawala", "bumiputera", "koperasi", "kredi", "sanayi"):
        assert word in M.BUSINESS or word in C.BUSINESS, word
    for word in ("SECP", "OJK", "BDDK", "PMEGP", "GECL", "CPO", "KDV"):
        assert word in M.ACRONYMS or word in C.ACRONYMS, word


# ------------------------------------------- what the words do on the base rules
@pytest.mark.parametrize("line", [
    # V3-9: Islamic finance, Malaysian, Pakistani and Indian sector words before a
    # weak suffix are guidance, not names
    "Takaful Companies keep the participants' fund apart from the operator's.",
    "Bumiputera Companies get a share of government contracts.",
    "Modaraba Companies are floated under a Pakistani ordinance.",
    "Waqf Trust land cannot usually be mortgaged.",
    "Kirana Traders buy on short credit from distributors.",
    "Khandsari Mills buy cane outside the sugar mill zones.",
    "Hawala Traders sit outside the formal banking system.",
    "Sahakari Society loans are common in rural districts.",
    "Koperasi Society members save and borrow together.",
    "Sukuk Holdings in the portfolio are marked to market.",
    # a kind of company in a place of the markets (one-word places)
    "A Labuan Ltd company is an offshore vehicle.",
    "A Johor Sdn Bhd can bid for state contracts.",
    "A Sohar LLC can lease land from the free zone.",
])
def test_ordinary_phrases_of_the_markets_stay(line):
    out, removed = S.screen_text(line, "s", None)
    assert out == line and not removed


@pytest.mark.parametrize("place,later", [
    ("Sohar", "The Sohar free zone offers a tax holiday."),
    ("Morbi", "Tile units in Morbi face gas price risk."),
    ("Jubail", "Crackers in Jubail buy ethane at a set price."),
    ("Mundra", "Coal imports land at Mundra."),
    ("Pithampur", "Auto suppliers cluster in Pithampur."),
    ("Sialkot", "Surgical instrument makers in Sialkot export to Europe."),
    ("Gebze", "Gebze hosts chemical plants near Istanbul."),
    ("Cikarang", "Cikarang industrial estates house Japanese plants."),
])
def test_a_place_led_company_name_teaches_its_stem_not_the_place(place, later):
    """V3-1 on the base rules: the place is an everyday word, so the name
    teaches its first distinctive word and the place stays everywhere."""
    content = {"overview": "", "sections": {
        "a": f"{place} Fabrikam Industries Pvt Ltd is an example borrower.",
        "b": "Fabrikam's margins are thin.",
        "c": later}}
    out, _removed = S.screen_content(content, None)
    assert "Fabrikam" not in out["sections"]["a"] + out["sections"]["b"]
    assert out["sections"]["c"] == later


# ------------------------------------------ the fourth verification (FIX4)
def test_a_word_market_words_keeps_in_general_is_no_place_of_common_words():
    """market_words.py keeps a place that is also a personal name in GENERAL
    only ("sabah"); common_words.py must not make it a place again (V4-25)."""
    general_only = {w for w in M.GENERAL if w not in M.PLACES and w not in M.BUSINESS}
    assert not general_only & C.PLACES, sorted(general_only & C.PLACES)


@pytest.mark.parametrize("first", ["Qassim", "Haifa", "Zarqa", "Najaf", "Anbar", "Abha", "Sohag",
                                   "Gaya", "Sabah", "Taif"])
@pytest.mark.parametrize("honorific", ["Eng.", "Prof.", "Capt.", "Col."])
def test_a_place_that_is_also_a_given_name_does_not_stop_a_name(first, honorific):
    """A place that is also a common given name is kept in GENERAL, which is
    not counted against a person's name (V4-25)."""
    out, _removed = S.screen_text(f"{honorific} {first} Placeholder signs the guarantee.", "s",
                                  None)
    assert out == "[name removed] signs the guarantee.", out


@pytest.mark.parametrize("line", [
    "The Wolfsberg Group questionnaire is standard for correspondent banks.",
    "The Egmont Group links the financial intelligence units.",
    "MONEYVAL and the Egmont Group publish typologies.",
])
def test_the_aml_standard_setters_are_sector_context(line):
    out, removed = S.screen_text(line, "s", None)
    assert out == line and not removed


@pytest.mark.parametrize("line", [
    "An SPV LLC holds the project assets.", "A JV LLC between the sponsors holds the plant.",
    "A WOS Pvt Ltd of a foreign parent needs a comfort letter.", "A PSU Ltd pays a dividend.",
    "An NBFC Ltd must register with the central bank.", "An SME LLC needs a trade licence.",
    "An MSME Pvt Ltd gets priority sector credit.", "An OPC Pvt Ltd has one member.",
    "An MNC Ltd subsidiary pays royalty.", "A GRE LLC may carry implicit state support.",
    "An SOC Ltd is state-owned.", "An SOE Ltd needs the ministry's approval.",
])
def test_a_kind_of_company_acronym_before_a_legal_form_is_a_description(line):
    """FIX4 item 2: the acronym says what kind of company, as "a Mainland LLC" does."""
    out, removed = S.screen_text(line, "s", None)
    assert out == line and not removed
