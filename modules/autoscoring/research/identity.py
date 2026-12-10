"""Borrower identity resolution.

Runs once per case, before any parameter search, and is confirmed by an analyst.
Everything downstream depends on it: the admissibility gate has nothing to check
against without a corroborator set, and an unconfirmed identity is how a different
company's litigation ends up capping this borrower's rating.
"""
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Sequence


class Corroborator(str, Enum):
    """What a page can carry that ties it to this borrower, best first."""
    REGISTRATION_NUMBER = "registration_number"   # CIN / LEI — unambiguous
    OFFICIAL_DOMAIN = "official_domain"           # the company's own site
    NAME_AND_CITY = "name_and_city"               # registered name + registered city
    NAME_AND_DIRECTOR = "name_and_director"       # registered name + a named director
    NAME_AND_PARENT = "name_and_parent"           # registered name + group name

    @property
    def strength(self) -> int:
        return {
            "registration_number": 4, "official_domain": 3,
            "name_and_city": 2, "name_and_director": 2, "name_and_parent": 2,
        }[self.value]


@dataclass(frozen=True)
class EntityIdentity:
    """The confirmed identity of the borrower under assessment."""
    case_id: str
    legal_name: str
    registration_number: Optional[str] = None
    lei: Optional[str] = None
    official_domain: Optional[str] = None
    registered_city: Optional[str] = None
    trading_names: Sequence[str] = ()
    former_names: Sequence[str] = ()
    parent_name: Optional[str] = None
    director_names: Sequence[str] = ()
    # The sector, carried from the CASE rather than typed on this form: it is
    # not part of who the borrower is, it is what industry-scoped queries
    # render. Industry-level intents are skipped when it is absent, because
    # searching for the policy environment of "" returns the internet.
    industry: Optional[str] = None
    confirmed_by: Optional[str] = None
    confirmed_at: Optional[str] = None

    @property
    def confirmed(self) -> bool:
        return bool(self.confirmed_by)

    @property
    def all_names(self) -> List[str]:
        names = [self.legal_name, *self.trading_names, *self.former_names]
        return [n for n in names if n]

    def available_corroborators(self) -> List[Corroborator]:
        out = []
        if self.registration_number or self.lei:
            out.append(Corroborator.REGISTRATION_NUMBER)
        if self.official_domain:
            out.append(Corroborator.OFFICIAL_DOMAIN)
        if self.registered_city:
            out.append(Corroborator.NAME_AND_CITY)
        if self.director_names:
            out.append(Corroborator.NAME_AND_DIRECTOR)
        if self.parent_name:
            out.append(Corroborator.NAME_AND_PARENT)
        return out


# ── name matching ────────────────────────────────────────────────────────────
# Suffixes carry no distinguishing information: "Acme Limited" and "Acme Private
# Limited" are the same company, while "Acme Steel" is a different one. Stripping
# them is what makes a name comparison mean anything.
_SUFFIXES = (
    "private limited", "pvt limited", "pvt ltd", "private ltd", "limited", "ltd",
    "llp", "plc", "incorporated", "inc", "corporation", "corp", "company", "co",
    "gmbh", "s a", "sa", "nv", "bv", "ag", "pte", "pty",
)
_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACE = re.compile(r"\s+")


def normalise_name(name: str) -> str:
    text = _PUNCT.sub(" ", (name or "").casefold())
    text = _SPACE.sub(" ", text).strip()
    changed = True
    while changed:
        changed = False
        for suffix in _SUFFIXES:
            if text.endswith(" " + suffix):
                text = text[: -(len(suffix) + 1)].strip()
                changed = True
    return text


def name_tokens(name: str) -> List[str]:
    return [t for t in normalise_name(name).split(" ") if t]


def name_appears(name: str, haystack: str) -> bool:
    """Whole-token match of a normalised company name in normalised text.

    Substring matching would make "Acme" match "Acmegen Pharma", which is exactly
    the collision the gate exists to stop.
    """
    needle = name_tokens(name)
    if not needle:
        return False
    hay = name_tokens(haystack)
    if not hay:
        return False
    for i in range(len(hay) - len(needle) + 1):
        if hay[i:i + len(needle)] == needle:
            return True
    return False


def registration_appears(identity: EntityIdentity, haystack: str) -> bool:
    text = _SPACE.sub("", (haystack or "").casefold())
    for value in (identity.registration_number, identity.lei):
        if value and _SPACE.sub("", value.casefold()) in text:
            return True
    return False


def corroborators_for(identity: EntityIdentity, text: str,
                      url_host: Optional[str] = None) -> List[Corroborator]:
    """Which corroborators a page actually carries."""
    found: List[Corroborator] = []
    if registration_appears(identity, text):
        found.append(Corroborator.REGISTRATION_NUMBER)

    if identity.official_domain and url_host:
        official = identity.official_domain.casefold().lstrip(".")
        host = url_host.casefold()
        # Suffix match on a label boundary, so "notacme.com" does not match
        # "acme.com" and "evil-acme.com.attacker.net" does not either.
        if host == official or host.endswith("." + official):
            found.append(Corroborator.OFFICIAL_DOMAIN)

    named = any(name_appears(n, text) for n in identity.all_names)
    if named:
        if identity.registered_city and name_appears(identity.registered_city, text):
            found.append(Corroborator.NAME_AND_CITY)
        if any(name_appears(d, text) for d in identity.director_names):
            found.append(Corroborator.NAME_AND_DIRECTOR)
        if identity.parent_name and name_appears(identity.parent_name, text):
            found.append(Corroborator.NAME_AND_PARENT)
    return found
