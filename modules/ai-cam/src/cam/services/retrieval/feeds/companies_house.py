"""Companies House: the United Kingdom's register of companies, through its
public data API and its Document API.

Three documented calls:

    api.company-information.service.gov.uk
        /company/{number}/filing-history?category=accounts
                                        the accounts filings, each with a
                                        links.document_metadata pointer
    document-api.company-information.service.gov.uk
        /document/{id}                  the document's metadata: which formats
                                        it is held in, and its page count
        /document/{id}/content          the document itself. Answers with a
                                        redirect to a signed link on another
                                        host, where the bytes are.

The key is sent by HTTP Basic, the key as the username and no password, as the
API documents. The redirect matters for it: the fetcher drops Authorization on
any redirect to a different host, so the key never reaches the storage host the
content is served from. That is the fetcher's rule, not this module's, which is
why it holds for every feed and not only the one that remembered.

WHAT IT CARRIES: accounts only (amendment B). Full and group accounts are
annual_report and audited_financials in one document. For a public company the
filed accounts ARE the annual report as published: the strategic report, the
directors' report, the auditor's report and the audited statements. Micro-
entity, dormant, small, abridged and audit-exempt filings are not picked for
either kind. They are lawful and complete for what they are, but they are not
"audited financial statements in full published form" (§2), and taking one as
the latest annual report would hand the memo a balance sheet without a profit
and loss account or an auditor.

The company number is required. The register's name search would find "Acme
Holdings Limited" and "ACME HOLDINGS LTD" as two companies, and choosing between
them is the proof test's job on a company site, not a guess to make here.
"""
from __future__ import annotations

import base64
import re

from ..fetcher import PoliteFetcher
from .base import (ANNUAL_KINDS, FeedDocument, FeedUnavailable, get, key_from_env,
                   read_json, wanted)

POLICY = (
    "Companies House public data API and Document API, operated by Companies House "
    "(UK). Filing history and filed documents are public records. Access is free and "
    "requires an API key from a registered developer account, sent by HTTP Basic "
    "authentication; the documented rate limit is 600 requests per five-minute "
    "period per key, and excess requests receive HTTP 429. "
    "Documented at https://developer.company-information.service.gov.uk/.")

CARRIES = frozenset(ANNUAL_KINDS)

# The filing-history description codes for complete, audited accounts. An
# amended set is included because under UK law amended accounts replace the
# originals in full; skipping it would file the set the company withdrew.
_FULL_ACCOUNTS = re.compile(r"^accounts-(?:amended-)?with-accounts-type-(?:full|group)$")
_DOCUMENT_ID = re.compile(r"/document/([A-Za-z0-9_\-]+)")
# PDF first: it is the registry's page image, the thing a reviewer compares to
# the company's own copy. The iXBRL rendering is taken only when no PDF is held,
# and then it is filed as a text rendering like any other markup document.
_FORMATS = ("application/pdf", "application/xhtml+xml")


class CompaniesHouseFeed:
    name = "companies_house"
    policy = POLICY
    confirmed = True
    carries = CARRIES

    def __init__(self, *, settings_like: dict,
                 api_base: str = "https://api.company-information.service.gov.uk",
                 document_base: str = "https://document-api.company-information.service.gov.uk"):
        self._settings_like = settings_like
        self.api_base = api_base.rstrip("/")
        self.document_base = document_base.rstrip("/")

    def fetch(self, fetcher: PoliteFetcher, entity: dict, kinds: list[str]) -> list[FeedDocument]:
        asked = wanted(kinds, self.carries)
        if not asked:
            return []
        key, where = key_from_env(self._settings_like, "companies_house")
        if not key:
            raise FeedUnavailable(f"no Companies House API key: {where} is empty or unset")
        number = company_number(entity.get("registration_number"))
        if not number:
            return []
        auth = {"Authorization": "Basic " + base64.b64encode(f"{key}:".encode()).decode("ascii")}

        history = get(fetcher, f"{self.api_base}/company/{number}/filing-history",
                      what="Companies House filing history", missing_ok=True,
                      params={"category": "accounts", "items_per_page": "100"},
                      headers={"Accept": "application/json", **auth})
        if history is None:
            return []                          # no company with this number
        item = _latest_full_accounts(read_json(history, what="Companies House filing history"))
        if item is None:
            return []
        found = _DOCUMENT_ID.search(str((item.get("links") or {}).get("document_metadata") or ""))
        if not found:
            # A filing with no metadata link has no image the Document API can
            # serve, so the register cannot hand it to software.
            return []
        # The id is taken from the link and asked of the DOCUMENTED Document API
        # host, rather than following the link's own host, so the key is only
        # ever sent where Companies House says it belongs.
        doc_id = found.group(1)
        metadata = read_json(get(fetcher, f"{self.document_base}/document/{doc_id}",
                                 what="Companies House document metadata",
                                 headers={"Accept": "application/json", **auth}),
                             what="Companies House document metadata")
        resources = metadata.get("resources") if isinstance(metadata, dict) else None
        held = next((fmt for fmt in _FORMATS if isinstance(resources, dict) and fmt in resources), None)
        if held is None:
            raise FeedUnavailable(f"Companies House holds document {doc_id} in no format "
                                  "this platform can file")

        url = f"{self.document_base}/document/{doc_id}/content"
        fetched = get(fetcher, url, what="Companies House document content",
                      headers={"Accept": held, **auth})
        if fetched.content_type != held:
            raise FeedUnavailable(f"Companies House document content came back as "
                                  f"{fetched.content_type or 'no content type'}, not {held}")
        made_up = str((item.get("description_values") or {}).get("made_up_date") or "")
        pages = item.get("pages") if isinstance(item.get("pages"), int) else metadata.get("pages")
        extension = "pdf" if held == "application/pdf" else "xhtml"
        return [FeedDocument(
            kinds=[kind for kind in ANNUAL_KINDS if kind in asked],
            url=url, filename=f"{number}-accounts-{made_up or item.get('date', '')}.{extension}",
            content=fetched.content, content_type=fetched.content_type,
            period=made_up, filed_at=str(item.get("date") or ""),
            form=str(item.get("type") or "AA"), feed=self.name,
            reference=str(item.get("transaction_id") or doc_id),
            # The signed storage link's query is its signature and its expiry: a
            # capability that lapses in minutes, not an address a reviewer can
            # revisit. The receipt records the host and path it came from.
            final_url=fetched.final_url.split("?", 1)[0],
            title=_title(item, made_up),
            page_count=pages if isinstance(pages, int) else None)]


def company_number(value: object) -> str:
    """A Companies House number as the register writes it, or "".

    Eight characters. England and Wales numbers are digits and are printed
    with and without their leading zeros ("445790" is "00445790"); Scottish,
    Northern Irish and LLP numbers carry a two-letter prefix ("SC", "NI", "OC")
    and are never padded."""
    text = re.sub(r"[\s\-]", "", str(value or "")).upper()
    if text.isdigit() and len(text) < 8:
        text = text.zfill(8)
    return text if re.fullmatch(r"[A-Z0-9]{8}", text) else ""


def _latest_full_accounts(body: object) -> dict | None:
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list):
        raise FeedUnavailable("Companies House filing history has no items array")
    full = [item for item in items if isinstance(item, dict)
            and _FULL_ACCOUNTS.match(str(item.get("description") or ""))]
    if not full:
        return None
    # The latest period first, then the latest filing for it: an amended set
    # filed after the original for the same year is the one in force.
    return max(full, key=lambda item: (
        str((item.get("description_values") or {}).get("made_up_date") or ""),
        str(item.get("date") or "")))


def _title(item: dict, made_up: str) -> str:
    description = str(item.get("description") or "")
    kind = "Group accounts" if description.endswith("group") else "Full accounts"
    if "-amended-" in description:
        kind = f"Amended {kind[0].lower()}{kind[1:]}"
    return f"{kind} made up to {made_up}" if made_up else kind
