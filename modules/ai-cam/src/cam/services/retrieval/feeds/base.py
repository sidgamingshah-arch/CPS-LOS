"""What every official feed shares: the document kinds, the shape a feed hands
back, the one exception that means "this feed cannot be used", and the few
helpers each feed would otherwise write for itself slightly differently.

A FEED IS A SOURCE THAT IS BUILT FOR SOFTWARE (spec §2). It is the only route
the official-feed group uses for the kinds it carries (§7, AC1), so a feed has
to be exact about two answers that look alike and are not:

    []                 the request worked and the entity has no such filing
                       in the feed. The engine sends the kind to an analyst
                       as feed_not_found / feed_missing_document.
    FeedUnavailable    the feed could not be asked: no key, no contact, not
                       confirmed, a server error, a body that is not what the
                       documentation says. The engine reports feed_unavailable.

A Barrier is neither and is never turned into either. A feed that answers 401,
403 or 429 has declined us, and the engine stops the entity on it (contract
§0). Reading that as "no filing" would put a clean "nothing published" in the
case file on the strength of a refusal.

`carries` is on every feed because the routing change in contract amendment B
needs it: in a feed country a kind the feed does NOT carry falls through to the
company-site route, while a kind it DOES carry but cannot find goes to an
analyst. Both produce a kind that no FeedDocument covers, so the engine cannot
tell them apart from `fetch`'s result alone. Without `carries` it would either
send every US ESG report to an analyst, or run a market lookup for a 10-K the
feed simply did not have, which is the one thing AC1 forbids.
"""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..fetcher import FETCH_NOT_FOUND, Barrier, FetchError, Fetched, PoliteFetcher, decode_text
from ..proof import _name_tokens

KINDS = ("annual_report", "audited_financials", "interim_report",
         "results_announcement", "investor_presentation", "earnings_call",
         "esg_report", "governance_report", "credit_rating", "prospectus")

# The statutory annual filing in every feed here (10-K, 20-F, full accounts,
# 有価証券報告書, 사업보고서) contains the auditor's report and the audited
# statements inside the annual report. One download answers both kinds and is
# filed once (amendment B), not fetched twice and filed as two documents that
# then disagree about which is the original.
ANNUAL_KINDS = ("annual_report", "audited_financials")

# A ZIP whose members are the filing's own markup (DART's document.xml). Named
# rather than left as application/zip because an XBRL instance package is also
# a ZIP, and the engine must not file a bag of XBRL contexts as a "text
# rendering" of an annual report. The engine renders this type with
# `unpack_markup_archive`, which is the one place that knows the archive's limits.
MARKUP_ARCHIVE = "application/vnd.cam.markup-archive+zip"

# Bounds on unpacking a markup archive, which arrives from a third party. A
# business report with its attachments is tens of files and tens of megabytes;
# a ZIP that claims thousands of members or gigabytes uncompressed is not one,
# and reading it in full first to find out would be the denial of service.
ARCHIVE_MAX_MEMBERS = 400
ARCHIVE_MAX_BYTES = 200_000_000
_MARKUP_MEMBER = re.compile(r"\.(?:xml|xhtml|html?)$", re.IGNORECASE)


@dataclass
class FeedDocument:
    """One filing, downloaded.

    `url` is where it was asked for, with no credential in it: EDINET and DART
    take their key as a query parameter, and this URL goes into a receipt that a
    borrower or a regulator may be shown (§8). `final_url` is where the bytes
    came from after redirects, also with no credential, and with no query when
    the host answers through a signed, expiring link (Companies House hands the
    content to S3), because a signature is a capability rather than a place.

    `page_count` is the feed's own count where it publishes one, so the "full
    document" check need not trust a PDF parser over the registry.
    """
    kinds: list[str]
    url: str
    filename: str
    content: bytes
    content_type: str
    period: str
    filed_at: str
    form: str
    feed: str
    reference: str
    final_url: str = ""
    title: str = ""
    page_count: int | None = None


class FeedUnavailable(Exception):
    """The feed could not be used for this entity.

    `documents` holds what the feed had already delivered when a later request
    failed. A 10-K downloaded before the 10-Q request timed out is still the
    10-K; dropping it would send an analyst to fetch by hand a document the
    platform already holds, with a receipt.
    """

    def __init__(self, reason: str, documents: list[FeedDocument] | None = None):
        self.reason = reason
        self.documents = list(documents or [])
        super().__init__(reason)


@runtime_checkable
class Feed(Protocol):
    name: str
    policy: str          # the feed's documented access terms, to stand in a receipt
    confirmed: bool      # False for a candidate feed (spec §10, §11)
    carries: frozenset[str]

    def fetch(self, fetcher: PoliteFetcher, entity: dict,
              kinds: list[str]) -> list[FeedDocument]: ...


def wanted(kinds: list[str] | None, carries: frozenset[str]) -> set[str]:
    """The requested kinds this feed carries. No kinds means every kind, as a
    lookup with no `kinds` asks for all of them (amendment B).

    An unknown kind is refused rather than ignored: a typo such as
    "annual_reports" would otherwise read as "the feed carries none of these"
    and quietly route the entity's annual report away from its feed."""
    asked = set(KINDS if not kinds else kinds)
    unknown = asked - set(KINDS)
    if unknown:
        raise ValueError(f"unknown document kind(s) {sorted(unknown)}; expected some of {KINDS}")
    return asked & set(carries)


def name_key(name: str) -> str:
    """A legal name reduced for comparison, exactly as the proof test reduces it.

    Shared with proof.py rather than rewritten, so that a feed's name match and
    the proof test cannot disagree about whether "MICROSOFT CORPORATION" and
    "Microsoft Corp" are one name: an entity resolved by one rule and then
    rejected by the other would be a fallback with no visible reason."""
    return _name_tokens(name).strip()


def key_from_env(settings_like: dict, feed: str) -> tuple[str, str]:
    """(key, env var name) for a feed whose key the settings name.

    Settings carry the NAME of the environment variable, never the key itself
    (NFR-06), and the key is read here, at the moment it is needed, so it is
    never held in a dict a caller might log or persist. `<feed>_key` and
    `<feed>_key_env` are both read as that name; the second spelling is the
    clearer one.

    The name is only returned for messages when it has the upper-case shape
    every variable here has. A caller that put the key itself under
    `<feed>_key` would otherwise have it echoed into a fallback reason, which is
    stored and shown to analysts, and OpenDART's and EDINET's keys are
    lower-case hex that a looser "looks like an identifier" test lets through."""
    name = str(settings_like.get(f"{feed}_key_env") or settings_like.get(f"{feed}_key") or "")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return "", "the environment variable configured for it"
    key = os.environ.get(name, "").strip()
    if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", name):
        return key, "the environment variable configured for it"
    return key, f"the environment variable {name}"


def get(fetcher: PoliteFetcher, url: str, *, what: str, params: dict | None = None,
        headers: dict | None = None, missing_ok: bool = False,
        done: list[FeedDocument] | None = None) -> Fetched | None:
    """One feed request. A FetchError becomes FeedUnavailable naming `what`;
    a Barrier is never turned into anything else: it propagates, carrying in
    `documents` what the feed had already delivered, as FeedUnavailable does.
    A 10-K downloaded before the 10-Q request met a rate limit was fetched
    under the feed's policy; the barrier stops what is asked next, and losing
    the 10-K with it would send an analyst for a document the platform holds.

    `missing_ok` turns a 404 into None, for the endpoints where 404 is the
    documented answer for "no such company" rather than a broken URL."""
    try:
        return fetcher.get(url, params=params, headers=headers)
    except Barrier as barrier:
        barrier.documents = list(done or [])
        raise
    except FetchError as exc:
        if missing_ok and exc.kind == FETCH_NOT_FOUND:
            return None
        # str(exc) carries the URL with every credential parameter masked by
        # the fetcher, which is what makes it safe to store as a reason.
        raise FeedUnavailable(f"{what} failed: {exc}", done) from exc


def read_json(fetched: Fetched, *, what: str, done: list[FeedDocument] | None = None):
    """The body as JSON, or FeedUnavailable. Parsed from the bytes rather than
    from `Fetched.text`, which is empty for a content type it does not know to
    be textual: a feed that labels its JSON application/octet-stream would
    otherwise read as an empty answer, and an empty answer as "not found"."""
    try:
        return json.loads(fetched.content)
    except ValueError:
        raise FeedUnavailable(f"{what} did not return JSON (content type "
                              f"{fetched.content_type or 'none'})", done) from None


def unpack_markup_archive(content: bytes) -> list[tuple[str, str]]:
    """(member name, text) for each markup member of a MARKUP_ARCHIVE, the main
    document first and its attachments after it in name order.

    DART names the main document "<rcept_no>.xml" and each attachment (the
    audit report among them) "<rcept_no>_<n>.xml", so a name without the suffix
    sorts first. Nothing is written to disk, so a member named "../../x" is
    only ever a name. Raises ValueError for anything that is not a bounded ZIP
    of markup."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"not a ZIP archive: {exc}") from None
    members = [info for info in archive.infolist() if not info.is_dir()]
    if len(members) > ARCHIVE_MAX_MEMBERS:
        raise ValueError(f"the archive has {len(members)} members; the limit is {ARCHIVE_MAX_MEMBERS}")
    markup = [info for info in members if _MARKUP_MEMBER.search(info.filename)]
    if not markup:
        raise ValueError("the archive holds no markup document")
    if sum(info.file_size for info in markup) > ARCHIVE_MAX_BYTES:
        raise ValueError(f"the archive expands past {ARCHIVE_MAX_BYTES:,} bytes")
    markup.sort(key=lambda info: ("_" in info.filename.rsplit("/", 1)[-1], info.filename))
    out: list[tuple[str, str]] = []
    total = 0
    for info in markup:
        with archive.open(info) as handle:
            # Read to the declared size plus one byte: a member whose header
            # understates its size is caught here, not after it has filled memory.
            data = handle.read(info.file_size + 1)
        total += len(data)
        if len(data) > info.file_size or total > ARCHIVE_MAX_BYTES:
            raise ValueError(f"{info.filename} expands past its declared size")
        out.append((info.filename, decode_text(data)))
    return out


def digits(value: object) -> str:
    return re.sub(r"\D", "", str(value or ""))

