"""Source tiers, assigned by publisher allowlist — never by a model.

Letting an LLM judge how reliable a source is would put the most consequential
classification in the pipeline inside the least auditable component. A registry is
boring, reviewable, and wrong in ways you can see.
"""
import re
from enum import IntEnum
from typing import Dict, Optional
from urllib.parse import urlsplit


class SourceTier(IntEnum):
    REGULATORY = 1      # regulator, exchange, court, government registry
    AUDITED = 2         # audited accounts, official company disclosure
    REPUTABLE = 3       # recognised news or industry publication
    GENERAL = 4         # directory, aggregator — LEAD GENERATION ONLY
    UNVERIFIED = 5      # anonymous, social, user-generated — excluded by default


# Suffix-matched against the host. Kept small and explicit; extending it is a
# governance act, not a code change someone slips in.
PUBLISHER_TIERS: Dict[str, SourceTier] = {
    # tier 1 — regulators, exchanges, courts, registries
    "sebi.gov.in": SourceTier.REGULATORY,
    "rbi.org.in": SourceTier.REGULATORY,
    "mca.gov.in": SourceTier.REGULATORY,
    "nseindia.com": SourceTier.REGULATORY,
    "bseindia.com": SourceTier.REGULATORY,
    "nclt.gov.in": SourceTier.REGULATORY,
    "ibbi.gov.in": SourceTier.REGULATORY,
    "indiankanoon.org": SourceTier.REGULATORY,
    "sec.gov": SourceTier.REGULATORY,
    # tier 3 — recognised press
    "business-standard.com": SourceTier.REPUTABLE,
    "livemint.com": SourceTier.REPUTABLE,
    "economictimes.indiatimes.com": SourceTier.REPUTABLE,
    "thehindubusinessline.com": SourceTier.REPUTABLE,
    "moneycontrol.com": SourceTier.REPUTABLE,
    "reuters.com": SourceTier.REPUTABLE,
    "ft.com": SourceTier.REPUTABLE,
    "bloomberg.com": SourceTier.REPUTABLE,
    # tier 4 — aggregators and directories: leads only
    "zaubacorp.com": SourceTier.GENERAL,
    "tofler.in": SourceTier.GENERAL,
    "indiamart.com": SourceTier.GENERAL,
    "crunchbase.com": SourceTier.GENERAL,
    # tier 5 — explicitly excluded
    "x.com": SourceTier.UNVERIFIED,
    "twitter.com": SourceTier.UNVERIFIED,
    "facebook.com": SourceTier.UNVERIFIED,
    "reddit.com": SourceTier.UNVERIFIED,
    "medium.com": SourceTier.UNVERIFIED,
    "blogspot.com": SourceTier.UNVERIFIED,
    "quora.com": SourceTier.UNVERIFIED,
}

BLOCKED_HOSTS = frozenset({
    "x.com", "twitter.com", "facebook.com", "reddit.com", "quora.com",
})


def host_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").casefold()
    return host[4:] if host.startswith("www.") else host


def tier_for_url(url: str, official_domain: Optional[str] = None) -> SourceTier:
    """The tier of a URL.

    An unlisted publisher is tier 5, not tier 3: defaulting an unknown host to
    "reputable" would make the allowlist decorative, since anything absent would
    still qualify as corroborative evidence.
    """
    host = host_of(url)
    if not host:
        return SourceTier.UNVERIFIED
    if official_domain:
        official = official_domain.casefold().lstrip(".")
        if host == official or host.endswith("." + official):
            return SourceTier.AUDITED      # the company's own disclosure
    for publisher, tier in PUBLISHER_TIERS.items():
        if host == publisher or host.endswith("." + publisher):
            return tier
    return SourceTier.UNVERIFIED


def is_blocked(url: str) -> bool:
    host = host_of(url)
    return any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS)
