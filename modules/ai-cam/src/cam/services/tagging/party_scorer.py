"""Which PARTY a document belongs to (FR-C04a).

A transaction names several entities — obligors, guarantors, credit insurers —
and a document belongs to one of them. Getting this wrong is not a tagging
inconvenience: a guarantor's audited accounts filed against the obligor become
the obligor's financials in the memo's own analysis.

Deliberately deterministic, like the doc-type scorer, and for the same reason:
every attribution must be explainable to a reviewer ("the filename contains
'Al Futtaim Holding LLC'"). Matching is on the party's FULL name as a phrase,
never on its separate words, because a group proposal's entities differ only in
one token — "Emirates Steel Industries PJSC" and "Emirates Steel Trading LLC"
share every other word, and token matching would attribute a document to
whichever happened to score first. Where two parties match equally well the
result is deliberately no inference: an ambiguous attribution is worse than an
absent one, because nobody reviews a field that is already filled in.
"""
from __future__ import annotations

from .scorer import TEXT_OCCURRENCE_CAP, TEXT_WINDOW_CHARS, _normalise, _occurrences

FILENAME_HIT_SCORE = 3.0
TEXT_HIT_SCORE = 1.0
# Deliberately below TEXT_HIT_SCORE: a party's FULL name found anywhere is
# stronger evidence than another party's initials in the filename.
ACRONYM_HIT_SCORE = 0.75
SCORE_NORMALISER = 2.0     # confidence = score / (score + 2.0)
MIN_NAME_TOKENS = 2        # a one-word party name is too weak to match on

# Legal-form and generic tokens that documents routinely drop ("Al Futtaim
# Holding LLC" appearing as "Al Futtaim Holding"). Stripped only from the END of
# a name to build a secondary phrase — never from the middle, and never used to
# match on individual words.
_LEGAL_FORMS = {"llc", "pjsc", "psc", "pvt", "private", "ltd", "limited", "plc", "inc",
                "incorporated", "llp", "lp", "fze", "fzco", "fzc", "sae", "sa", "wll",
                "est", "establishment", "co", "company", "corp", "corporation", "gmbh",
                "bv", "nv", "ag", "as", "pte", "sdn", "bhd", "jsc", "ojsc", "cjsc"}


MIN_ACRONYM_LETTERS = 3


def acronym(name: str) -> str:
    """The initialism an analyst types into a filename.

    "Emirates Steel Industries PJSC" is filed as ESI_audited_FY2025.pdf, and a
    scanned PDF leaves nothing but that filename to go on. Built from the
    substantive tokens only, so the legal form does not become a letter, and
    used against the FILENAME alone — three capitals are far too common in body
    text to carry any weight there. Two parties sharing an acronym tie, and a tie
    yields no attribution.
    """
    tokens = [t for t in _normalise(name).split(" ") if t and t not in _LEGAL_FORMS]
    letters = "".join(t[0] for t in tokens)
    return letters if len(letters) >= MIN_ACRONYM_LETTERS else ""


def name_phrases(name: str) -> list[str]:
    """Matchable phrases for a party name, strongest first."""
    full = _normalise(name)
    if not full:
        return []
    phrases = [full]
    tokens = full.split(" ")
    while len(tokens) > MIN_NAME_TOKENS and tokens[-1] in _LEGAL_FORMS:
        tokens = tokens[:-1]
        phrases.append(" ".join(tokens))
    return phrases


def score_parties(filename: str, text: str, parties: list[dict]) -> dict:
    """Return ``{best: {...}|None, candidates: [...]}`` for the given parties.

    ``parties`` are ``{id, name, kind}``. ``best`` is None when nothing matched
    or when the match is ambiguous, in which case ``ambiguous`` names the tied
    parties so a reviewer is asked rather than guessed for.
    """
    filename_norm = _normalise(filename)
    text_norm = _normalise((text or "")[:TEXT_WINDOW_CHARS])

    scored: list[dict] = []
    for party in parties:
        pid, name = party.get("id"), party.get("name") or ""
        if not pid:
            continue
        best_score, matched_on, matched_phrase = 0.0, "", ""
        for phrase in name_phrases(name):
            in_filename = _occurrences(filename_norm, phrase)
            in_text = min(_occurrences(text_norm, phrase), TEXT_OCCURRENCE_CAP)
            score = in_filename * FILENAME_HIT_SCORE + in_text * TEXT_HIT_SCORE
            if score > best_score:
                best_score = score
                matched_on = "filename" if in_filename else "text"
                matched_phrase = phrase
            if in_filename:
                break  # the filename is decisive; no need for a weaker phrase
        if not best_score:
            initials = acronym(name)
            if initials and _occurrences(filename_norm, initials):
                best_score = ACRONYM_HIT_SCORE
                matched_on, matched_phrase = "filename", initials
        if best_score > 0:
            scored.append({
                "party_id": pid, "name": name, "kind": party.get("kind") or "borrower",
                "score": round(best_score, 3),
                "confidence": round(best_score / (best_score + SCORE_NORMALISER), 3),
                "rationale": f"{matched_on} contains '{matched_phrase}'"})

    scored.sort(key=lambda c: (-c["score"], c["name"].lower()))
    if not scored:
        return {"best": None, "candidates": [], "ambiguous": []}
    if len(scored) > 1 and scored[0]["score"] == scored[1]["score"]:
        tied = [c for c in scored if c["score"] == scored[0]["score"]]
        return {"best": None, "candidates": scored, "ambiguous": [c["name"] for c in tied]}
    return {"best": scored[0], "candidates": scored, "ambiguous": []}
