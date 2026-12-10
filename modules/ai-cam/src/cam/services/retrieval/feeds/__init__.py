"""The official feeds (spec §2, §7): one module per national regulator's or
registry's service built for software, and `feed_for` to pick one by the name
the countries table records for a country.

    sec_edgar         United States    SEC EDGAR
    companies_house   United Kingdom   Companies House
    edinet            Japan            EDINET (FSA)
    dart              South Korea      OpenDART (FSS)
    cvm               Brazil           CVM, unconfirmed: fetch always refuses

SETTINGS. `settings_like` is a plain dict so the feeds never import the
platform's Settings, and so a test states exactly what a feed was given:

    user_agent_contact     the operator contact; SEC requires it in the UA
    companies_house_key    the NAME of the environment variable holding the key
    edinet_key             (also accepted as <feed>_key_env, the clearer
    dart_key                spelling). Never the key: NFR-06.
    edinet_scan_days       days of EDINET's daily lists to walk back through

`settings_like_from(settings)` builds it from the platform's Settings, so the
mapping from `retrieval_*` names lives here once rather than in every caller.

Each feed module is imported when it is asked for, as the package's own
__init__ explains: a broken DART module must not make the US unreachable.
"""
from __future__ import annotations

from .base import (ANNUAL_KINDS, KINDS, MARKUP_ARCHIVE, Feed, FeedDocument, FeedUnavailable,
                   unpack_markup_archive)

FEED_NAMES = ("sec_edgar", "companies_house", "edinet", "dart", "cvm")

__all__ = ["ANNUAL_KINDS", "FEED_NAMES", "KINDS", "MARKUP_ARCHIVE", "Feed", "FeedDocument",
           "FeedUnavailable", "feed_for", "settings_like_from", "unpack_markup_archive"]


def feed_for(name: str, *, settings_like: dict) -> Feed:
    """The feed called `name`, configured from `settings_like`.

    An unknown name raises FeedUnavailable rather than KeyError: the name comes
    from a database row, and a row naming a feed this build does not have is a
    reason to hand the entity to an analyst, not to fail the lookup with a
    traceback and no fallback item."""
    settings_like = dict(settings_like or {})
    if name == "sec_edgar":
        from .sec_edgar import SecEdgarFeed
        return SecEdgarFeed(contact=str(settings_like.get("user_agent_contact") or ""))
    if name == "companies_house":
        from .companies_house import CompaniesHouseFeed
        return CompaniesHouseFeed(settings_like=settings_like)
    if name == "edinet":
        from .edinet import EdinetFeed
        try:
            return EdinetFeed(settings_like=settings_like)
        except ValueError as exc:
            # A scan window out of range is a configuration fault; the entity
            # still gets a fallback item that names it.
            raise FeedUnavailable(f"EDINET is misconfigured: {exc}") from None
    if name == "dart":
        from .dart import DartFeed
        return DartFeed(settings_like=settings_like)
    if name == "cvm":
        from .cvm import CvmFeed
        return CvmFeed()
    raise FeedUnavailable(f"no feed named {name!r} in this build; known feeds are "
                          f"{', '.join(FEED_NAMES)}")


def settings_like_from(settings) -> dict:
    """The feeds' settings from the platform's Settings: env var NAMES, never
    the keys they hold, which each feed reads at the moment it sends one."""
    return {
        "user_agent_contact": getattr(settings, "retrieval_contact", "") or "",
        "companies_house_key_env": getattr(settings, "retrieval_companies_house_key_env",
                                           "COMPANIES_HOUSE_API_KEY"),
        "edinet_key_env": getattr(settings, "retrieval_edinet_key_env", "EDINET_API_KEY"),
        "dart_key_env": getattr(settings, "retrieval_dart_key_env", "DART_API_KEY"),
        "edinet_scan_days": getattr(settings, "retrieval_edinet_scan_days", 400),
    }
