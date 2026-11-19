"""EDINET: Japan's Financial Services Agency disclosure system, through its
API version 2.

Two documented calls, both keyed by a Subscription-Key query parameter:

    api.edinet-fsa.go.jp/api/v2/documents.json?date=YYYY-MM-DD&type=2
        every document submitted on that date, with its docID, the filer's
        edinetCode, secCode and JCN (corporate number), and its docTypeCode
    api.edinet-fsa.go.jp/api/v2/documents/{docID}?type=2
        that document as a PDF

WHAT IT CARRIES:

    120        有価証券報告書, the annual securities report: annual_report and
               audited_financials in one document (it contains the audited
               statements and the auditor's report)
    160, 140   半期報告書 / 四半期報告書, semi-annual and quarterly securities
               reports: interim_report. Quarterly reports were abolished for
               periods from April 2024, so 140 matters for older filers only.

Amended reports (130 and friends) are not picked, for the same reason as a
10-K/A: an amendment can be the corrected pages alone.

THE SCAN. The API lists documents by submission DATE and has no search by
company, so finding a filer's latest report means walking back a day at a
time. The walk is bounded by `edinet_scan_days` and stops as soon as every
group asked for has been found, and the fetcher spaces requests to the host, so
a full scan takes about that many seconds. A report submitted before the window
is not found, and the kind goes to an analyst as missing from the feed: a
bounded scan that misses is a fallback, an unbounded one is a load on a public
service nobody agreed to.

The filer is matched on an identifier, never a name: secCode (the four-digit
stock code plus its check digit), edinetCode, or the 13-digit corporate number
that GLEIF records as the registration number for Japanese entities. filerName
is in Japanese and the analyst's legal name usually is not.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from ..fetcher import PoliteFetcher
from .base import (ANNUAL_KINDS, FeedDocument, FeedUnavailable, get, key_from_env,
                   read_json, wanted)

POLICY = (
    "EDINET API version 2, operated by the Financial Services Agency of Japan. EDINET "
    "publishes statutory disclosure documents for public inspection; the API is "
    "built for programmatic retrieval and requires a Subscription-Key issued on "
    "registration, sent as a query parameter. Documented in the EDINET API "
    "specification published on the EDINET site (https://disclosure2.edinet-fsa.go.jp/), "
    "under EDINET's terms of use.")

_ANNUAL, _INTERIM = "annual", "interim"
_DOC_TYPES = {"120": _ANNUAL, "160": _INTERIM, "140": _INTERIM}
_GROUP_KINDS = {_ANNUAL: ANNUAL_KINDS, _INTERIM: ("interim_report",)}
CARRIES = frozenset(kind for kinds in _GROUP_KINDS.values() for kind in kinds)

# A year and a late filer: see retrieval_edinet_scan_days in common/config.py.
DEFAULT_SCAN_DAYS = 400
# More than a year and a half of daily lists is not a lookup, it is a crawl.
MAX_SCAN_DAYS = 550

# EDINET's dates are Japan's dates. Japan keeps no daylight saving time, so a
# fixed offset is exact and needs no time-zone database in the container.
_JST = timezone(timedelta(hours=9))


def _today_in_japan() -> date:
    return datetime.now(_JST).date()


class EdinetFeed:
    name = "edinet"
    policy = POLICY
    confirmed = True
    carries = CARRIES

    def __init__(self, *, settings_like: dict,
                 api_base: str = "https://api.edinet-fsa.go.jp/api/v2",
                 today: Callable[[], date] = _today_in_japan):
        self._settings_like = settings_like
        self.api_base = api_base.rstrip("/")
        self.today = today
        days = settings_like.get("edinet_scan_days")
        try:
            days = int(days) if days not in (None, "") else DEFAULT_SCAN_DAYS
        except (TypeError, ValueError):
            raise ValueError(f"edinet_scan_days must be a whole number of days, not {days!r}") from None
        if not 1 <= days <= MAX_SCAN_DAYS:
            raise ValueError(f"edinet_scan_days must be between 1 and {MAX_SCAN_DAYS}, not {days}")
        self.scan_days = days

    def fetch(self, fetcher: PoliteFetcher, entity: dict, kinds: list[str]) -> list[FeedDocument]:
        asked = wanted(kinds, self.carries)
        groups = {group for group, group_kinds in _GROUP_KINDS.items()
                  if any(kind in asked for kind in group_kinds)}
        if not groups:
            return []
        key, where = key_from_env(self._settings_like, "edinet")
        if not key:
            raise FeedUnavailable(f"no EDINET API key: {where} is empty or unset")
        match = _matcher(entity)
        if match is None:
            return []

        picks: dict[str, dict] = {}
        start = self.today()
        for offset in range(self.scan_days):
            day = (start - timedelta(days=offset)).isoformat()
            body = read_json(get(fetcher, f"{self.api_base}/documents.json", what="EDINET document list",
                                 params={"date": day, "type": "2", "Subscription-Key": key},
                                 headers={"Accept": "application/json"}),
                             what="EDINET document list")
            for group, row in _matches_on(body, match, groups - picks.keys(), key).items():
                picks[group] = row
            if groups <= picks.keys():
                break

        documents: list[FeedDocument] = []
        for group in (_ANNUAL, _INTERIM):
            if group in picks:
                kinds_here = [kind for kind in _GROUP_KINDS[group] if kind in asked]
                documents.append(self._download(fetcher, picks[group], kinds_here, key, documents))
        return documents

    def _download(self, fetcher: PoliteFetcher, row: dict, kinds: list[str], key: str,
                  done: list[FeedDocument]) -> FeedDocument:
        doc_id = row["docID"]
        url = f"{self.api_base}/documents/{doc_id}"
        fetched = get(fetcher, url, what=f"EDINET document {doc_id}", done=done,
                      params={"type": "2", "Subscription-Key": key})
        if fetched.content_type != "application/pdf":
            # EDINET answers a document it cannot serve with a JSON status body,
            # not always with an error status. Filed as "the annual report" it
            # would be a few bytes of JSON in a credit file.
            raise FeedUnavailable(f"EDINET document {doc_id} came back as "
                                  f"{fetched.content_type or 'no content type'}, not a PDF", done)
        return FeedDocument(
            kinds=kinds, url=f"{url}?type=2", filename=f"{doc_id}.pdf",
            content=fetched.content, content_type=fetched.content_type,
            period=str(row.get("periodEnd") or ""), filed_at=str(row.get("submitDateTime") or ""),
            form=str(row.get("docTypeCode") or ""), feed=self.name, reference=doc_id,
            final_url=fetched.final_url, title=str(row.get("docDescription") or ""))


def _matcher(entity: dict) -> Callable[[dict], bool] | None:
    """A test for "this row is the entity's filing", or None when the entity
    carries no identifier EDINET records."""
    sec_codes: set[str] = set()
    edinet_codes: set[str] = set()
    jcns: set[str] = set()
    code = _clean(entity.get("stock_code"))
    number = _clean(entity.get("registration_number"))
    for value in (code, number):
        if re.fullmatch(r"E\d{5}", value):
            edinet_codes.add(value)
    if re.fullmatch(r"\d{13}", number):
        jcns.add(number)
    if re.fullmatch(r"[0-9A-Z]{4}", code):
        # EDINET appends the check digit "0" to the four-character code every
        # exchange and every analyst writes ("7203" is "72030").
        sec_codes.add(code + "0")
    elif re.fullmatch(r"[0-9A-Z]{5}", code) and not code.startswith("E"):
        sec_codes.add(code)
    if not (sec_codes or edinet_codes or jcns):
        return None

    def match(row: dict) -> bool:
        return (str(row.get("secCode") or "").upper() in sec_codes
                or str(row.get("edinetCode") or "").upper() in edinet_codes
                or str(row.get("JCN") or "") in jcns)
    return match


def _clean(value: object) -> str:
    return re.sub(r"[\s\-]", "", str(value or "")).upper()


def _matches_on(body: object, match: Callable[[dict], bool], groups: set[str],
                key: str) -> dict[str, dict]:
    """The entity's latest qualifying document per group on one day's list."""
    if not isinstance(body, dict):
        raise FeedUnavailable("EDINET document list is not a JSON object")
    metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
    status = str(metadata.get("status") or body.get("StatusCode") or "")
    if status != "200":
        # The status is in the body, and EDINET reports a bad key or a bad
        # request there as well as, or instead of, in the HTTP status. Read past,
        # a refused list is a day with no filings, and a whole scan of refusals
        # is an entity that "files nothing on EDINET".
        message = str(metadata.get("message") or body.get("message") or "")
        message = message.replace(key, "***")[:160]
        raise FeedUnavailable(f"EDINET answered status {status or 'missing'}"
                              + (f": {message}" if message else ""))
    results = body.get("results")
    if not isinstance(results, list):
        raise FeedUnavailable("EDINET document list has no results array")
    best: dict[str, dict] = {}
    for row in results:
        # The docID goes into a URL path; EDINET's are eight letters and digits.
        if not isinstance(row, dict) or not re.fullmatch(r"[A-Za-z0-9]{6,16}", str(row.get("docID") or "")):
            continue
        group = _DOC_TYPES.get(str(row.get("docTypeCode") or ""))
        if group not in groups or not match(row):
            continue
        # Withdrawn documents stay in the list with withdrawalStatus set, and a
        # document with no PDF cannot be fetched as one.
        if str(row.get("withdrawalStatus") or "0") != "0" or str(row.get("pdfFlag") or "") != "1":
            continue
        if group not in best or str(row.get("submitDateTime") or "") > str(best[group].get("submitDateTime") or ""):
            best[group] = row
    return best
