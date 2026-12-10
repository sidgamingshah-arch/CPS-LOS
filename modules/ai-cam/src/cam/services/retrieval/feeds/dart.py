"""DART: Korea's electronic disclosure system, through OpenDART, the
Financial Supervisory Service's API for it.

Three documented calls, all keyed by a crtfc_key query parameter:

    opendart.fss.or.kr/api/corpCode.xml     a ZIP holding CORPCODE.xml: every
                                            filer's 8-digit corp_code, its name,
                                            its English name where recorded, and
                                            its stock code if listed
    opendart.fss.or.kr/api/list.json        the filer's disclosures, filtered
                                            by pblntf_detail_ty
    opendart.fss.or.kr/api/document.xml     one disclosure as filed: a ZIP of
                                            the main document and each
                                            attachment, in DART's XML markup

WHAT IT CARRIES:

    A001         사업보고서, the business report: annual_report and
                 audited_financials (the audit report is an attachment inside
                 the same archive)
    A002, A003   반기보고서 / 분기보고서, semi-annual and quarterly reports:
                 interim_report, the later of the two

The document comes back as the archive it is, typed MARKUP_ARCHIVE so the
engine renders it with `unpack_markup_archive` rather than taking it for an
XBRL package or a single XML file.

last_reprt_at=Y asks for the final version of each report. A business report
that was corrected is listed once, as its corrected version, so "the latest
business report" is never the one the company withdrew.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from xml.etree import ElementTree

from ..fetcher import PoliteFetcher
from .base import (ANNUAL_KINDS, ARCHIVE_MAX_BYTES, MARKUP_ARCHIVE, FeedDocument,
                   FeedUnavailable, get, key_from_env, name_key, read_json,
                   unpack_markup_archive, wanted)

POLICY = (
    "OpenDART, operated by the Financial Supervisory Service of Korea. Disclosures "
    "filed to DART are public; OpenDART is the regulator's API for programmatic "
    "access and requires an API key (crtfc_key) issued free on registration, sent as "
    "a query parameter. The documented usage limit is 20,000 requests per day per "
    "key, beyond which the API answers status 020. Documented at "
    "https://opendart.fss.or.kr/.")

_ANNUAL, _INTERIM = "annual", "interim"
_DETAIL_TYPES = {_ANNUAL: ("A001",), _INTERIM: ("A002", "A003")}
_GROUP_KINDS = {_ANNUAL: ANNUAL_KINDS, _INTERIM: ("interim_report",)}
CARRIES = frozenset(kind for kinds in _GROUP_KINDS.values() for kind in kinds)

# A business report is filed once a year, within 90 days of the year end. A
# window of a year and five weeks always holds the latest one, with room for a
# filer that was late; a longer one would only ever return older reports.
LIST_WINDOW_DAYS = 400

_OK, _NO_DATA = "000", "013"
_KST = timezone(timedelta(hours=9))      # Korea keeps no daylight saving time


def _today_in_korea() -> date:
    return datetime.now(_KST).date()


class DartFeed:
    name = "dart"
    policy = POLICY
    confirmed = True
    carries = CARRIES

    def __init__(self, *, settings_like: dict, api_base: str = "https://opendart.fss.or.kr/api",
                 today: Callable[[], date] = _today_in_korea):
        self._settings_like = settings_like
        self.api_base = api_base.rstrip("/")
        self.today = today

    def fetch(self, fetcher: PoliteFetcher, entity: dict, kinds: list[str]) -> list[FeedDocument]:
        asked = wanted(kinds, self.carries)
        groups = [group for group in (_ANNUAL, _INTERIM)
                  if any(kind in asked for kind in _GROUP_KINDS[group])]
        if not groups:
            return []
        key, where = key_from_env(self._settings_like, "dart")
        if not key:
            raise FeedUnavailable(f"no OpenDART API key: {where} is empty or unset")
        corp_code = self._corp_code(fetcher, entity, key)
        if corp_code is None:
            return []

        documents: list[FeedDocument] = []
        for group in groups:
            row = self._latest(fetcher, corp_code, group, key, documents)
            if row is not None:
                kinds_here = [kind for kind in _GROUP_KINDS[group] if kind in asked]
                documents.append(self._download(fetcher, row, kinds_here, key, documents))
        return documents

    def _corp_code(self, fetcher: PoliteFetcher, entity: dict, key: str) -> str | None:
        stock = re.sub(r"\s", "", str(entity.get("stock_code") or "")).upper()
        if stock.isdigit() and len(stock) < 6:
            stock = stock.zfill(6)
        number = re.sub(r"\D", "", str(entity.get("registration_number") or ""))
        name = name_key(entity.get("legal_name") or "")
        if not (stock or len(number) == 8 or name):
            return None
        fetched = get(fetcher, f"{self.api_base}/corpCode.xml", what="OpenDART corp codes",
                      params={"crtfc_key": key})
        rows = _corp_rows(fetched.content, key)
        # Stock code, then a corp code given as the registration number, then
        # the name. Each must be unique: corpCode.xml lists every filer DART has,
        # listed or not, and a name shared by two of them is a guess either way.
        for test in (
            (lambda row: row["stock_code"] == stock) if stock else None,
            (lambda row: row["corp_code"] == number) if len(number) == 8 else None,
            (lambda row: name in (name_key(row["corp_name"]), name_key(row["corp_eng_name"])))
            if name else None,
        ):
            if test is None:
                continue
            codes = {row["corp_code"] for row in rows if test(row)}
            if len(codes) == 1:
                return codes.pop()
        return None

    def _latest(self, fetcher: PoliteFetcher, corp_code: str, group: str, key: str,
                done: list[FeedDocument]) -> dict | None:
        today = self.today()
        found: list[dict] = []
        for detail in _DETAIL_TYPES[group]:
            fetched = get(fetcher, f"{self.api_base}/list.json", what=f"OpenDART list {detail}",
                          done=done, headers={"Accept": "application/json"}, params={
                              "crtfc_key": key, "corp_code": corp_code,
                              "bgn_de": (today - timedelta(days=LIST_WINDOW_DAYS)).strftime("%Y%m%d"),
                              "end_de": today.strftime("%Y%m%d"),
                              "last_reprt_at": "Y", "pblntf_ty": "A", "pblntf_detail_ty": detail,
                              "page_no": "1", "page_count": "100"})
            body = read_json(fetched, what=f"OpenDART list {detail}", done=done)
            status, message = _status_of(body)
            if status == _NO_DATA:
                continue
            if status != _OK:
                raise FeedUnavailable(_refusal(f"OpenDART list {detail}", status, message, key), done)
            for row in body.get("list") or []:
                if (isinstance(row, dict) and re.fullmatch(r"\d{14}", str(row.get("rcept_no") or ""))
                        and str(row.get("corp_code") or corp_code) == corp_code):
                    found.append({**row, "_detail": detail})
        if not found:
            return None
        return max(found, key=lambda row: (str(row.get("rcept_dt") or ""), str(row["rcept_no"])))

    def _download(self, fetcher: PoliteFetcher, row: dict, kinds: list[str], key: str,
                  done: list[FeedDocument]) -> FeedDocument:
        rcept_no = str(row["rcept_no"])
        url = f"{self.api_base}/document.xml"
        fetched = get(fetcher, url, what=f"OpenDART document {rcept_no}", done=done,
                      params={"crtfc_key": key, "rcept_no": rcept_no})
        if not fetched.content.startswith(b"PK"):
            # A document that cannot be served comes back as a status body with
            # HTTP 200, not as an error status.
            status, message = _status_of(fetched.content)
            raise FeedUnavailable(_refusal(f"OpenDART document {rcept_no}", status, message, key), done)
        try:
            unpack_markup_archive(fetched.content)
        except ValueError as exc:
            raise FeedUnavailable(f"OpenDART document {rcept_no} is not a usable archive: {exc}",
                                  done) from None
        filed = str(row.get("rcept_dt") or "")
        period = re.search(r"\((\d{4})\.(\d{2})\)", str(row.get("report_nm") or ""))
        return FeedDocument(
            kinds=kinds, url=f"{url}?rcept_no={rcept_no}", filename=f"{rcept_no}.zip",
            content=fetched.content, content_type=MARKUP_ARCHIVE,
            period=f"{period.group(1)}-{period.group(2)}" if period else "",
            filed_at=f"{filed[:4]}-{filed[4:6]}-{filed[6:8]}" if len(filed) == 8 else filed,
            form=row["_detail"], feed=self.name, reference=rcept_no,
            final_url=fetched.final_url, title=re.sub(r"\s+", " ", str(row.get("report_nm") or "")).strip())


def _corp_rows(content: bytes, key: str) -> list[dict]:
    """CORPCODE.xml's rows, from the ZIP corpCode.xml returns."""
    if not content.startswith(b"PK"):
        # A refused key is answered with a status body, not a ZIP and not an
        # error status. Read as an empty corp-code list it would make every
        # Korean entity "not in DART".
        status, message = _status_of(content)
        raise FeedUnavailable(_refusal("OpenDART corp codes", status, message, key))
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
        member = next(info for info in archive.infolist()
                      if info.filename.rsplit("/", 1)[-1].lower() == "corpcode.xml")
    except (zipfile.BadZipFile, StopIteration):
        raise FeedUnavailable("OpenDART corp codes is not a ZIP holding CORPCODE.xml") from None
    if member.file_size > ARCHIVE_MAX_BYTES:
        raise FeedUnavailable("OpenDART corp codes expands past the archive limit")
    rows: list[dict] = []
    try:
        with archive.open(member) as handle:
            for _event, element in ElementTree.iterparse(handle):
                if element.tag != "list":
                    continue
                row = {field: (element.findtext(field) or "").strip()
                       for field in ("corp_code", "corp_name", "corp_eng_name", "stock_code")}
                if re.fullmatch(r"\d{8}", row["corp_code"]):
                    rows.append(row)
                element.clear()      # ~100,000 rows: keep memory flat
    except ElementTree.ParseError as exc:
        raise FeedUnavailable(f"OpenDART CORPCODE.xml does not parse: {exc}") from None
    return rows


def _status_of(body: object) -> tuple[str, str]:
    """(status, message) from an OpenDART status body: a parsed JSON object, or
    raw bytes holding JSON or the <result><status>…</status></result> XML."""
    if isinstance(body, (bytes, bytearray)):
        try:
            body = json.loads(body)
        except ValueError:
            try:
                root = ElementTree.fromstring(bytes(body))
            except ElementTree.ParseError:
                return "", ""
            return (root.findtext("status") or "").strip(), (root.findtext("message") or "").strip()
    if isinstance(body, dict):
        return str(body.get("status") or ""), str(body.get("message") or "")
    return "", ""


def _refusal(what: str, status: str, message: str, key: str) -> str:
    message = message.replace(key, "***")[:160] if message else ""
    text = f"{what} answered status {status or 'missing'}"
    return f"{text}: {message}" if message else text
