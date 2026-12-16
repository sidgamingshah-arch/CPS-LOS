"""SEC EDGAR: the United States securities regulator's filing service, the
spec's own example of an official feed (§2).

Three documented endpoints, in order:

    www.sec.gov/files/company_tickers.json          ticker -> CIK, and the
                                                    registrant's conformed name
    data.sec.gov/submissions/CIK##########.json     the registrant's filings,
                                                    newest first, in parallel
                                                    arrays under filings.recent
    www.sec.gov/Archives/edgar/data/<cik>/<accession without dashes>/<primaryDocument>

What the feed carries, all from the one submissions document:

    10-K, 20-F, 40-F   annual_report and audited_financials, one download
    10-Q               interim_report
    DEF 14A            governance_report (the proxy statement: board,
                       committees, executive pay)

Amendments (10-K/A and the like) are never picked. An amendment is very often
Part III alone, a few pages that add the proxy items to a 10-K filed earlier,
and as "the latest 10-K" it would replace a full annual report with a cover
page and a signature block.

A 40-F's primary document is frequently a wrapper whose annual information
form and audited statements are exhibits. Only the primary document is
fetched, so for such a filer the "full document" check fails it and the kind
goes to an analyst. That is the honest result: filing a cover form as the
annual report would be the dishonest one.

THE USER-AGENT. SEC's fair-access policy requires automated clients to declare
who is operating them and how to reach them, and blocks those that do not. The
fetcher's User-Agent is fixed when the fetcher is built, so this feed checks
that the operator contact is configured AND appears in that User-Agent before
sending anything. Without the check a missing contact would surface as a 403,
which the fetcher correctly reports as a block, and every US entity would land
in the analyst queue as "SEC blocked us" when the fix is one setting.
"""
from __future__ import annotations

from urllib.parse import quote

from ..fetcher import PoliteFetcher
from .base import (ANNUAL_KINDS, FeedDocument, FeedUnavailable, digits, get, name_key,
                   read_json, wanted)

POLICY = (
    "SEC EDGAR, operated by the U.S. Securities and Exchange Commission. Filings are "
    "public records, and EDGAR's APIs are offered for automated access without a key "
    "under SEC's fair-access policy: a client must declare a User-Agent naming its "
    "operator and an administrative contact email, and must stay at or below 10 "
    "requests per second; clients that do not are blocked. "
    "Documented at https://www.sec.gov/os/accessing-edgar-data and "
    "https://www.sec.gov/edgar/sec-api-documentation.")

# form -> the kinds one filing of that form answers. Order is the order the
# downloads happen in: the annual filing first, because it is the document a
# memo cannot be drafted without, and a later failure keeps it (FeedUnavailable
# carries what was already delivered).
_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("10-K", "20-F", "40-F"), ANNUAL_KINDS),
    (("10-Q",), ("interim_report",)),
    (("DEF 14A",), ("governance_report",)),
)
CARRIES = frozenset(kind for _forms, kinds in _GROUPS for kind in kinds)

_JSON = {"Accept": "application/json"}


class SecEdgarFeed:
    name = "sec_edgar"
    policy = POLICY
    confirmed = True
    carries = CARRIES

    def __init__(self, *, contact: str,
                 tickers_url: str = "https://www.sec.gov/files/company_tickers.json",
                 submissions_base: str = "https://data.sec.gov/submissions",
                 archives_base: str = "https://www.sec.gov/Archives/edgar/data"):
        self.contact = (contact or "").strip()
        self.tickers_url = tickers_url
        self.submissions_base = submissions_base.rstrip("/")
        self.archives_base = archives_base.rstrip("/")

    def fetch(self, fetcher: PoliteFetcher, entity: dict, kinds: list[str]) -> list[FeedDocument]:
        asked = wanted(kinds, self.carries)
        if not asked:
            return []
        self._check_contact(fetcher)
        cik = self._cik(fetcher, entity)
        if cik is None:
            return []
        url = f"{self.submissions_base}/CIK{cik:010d}.json"
        fetched = get(fetcher, url, what="SEC submissions", headers=_JSON, missing_ok=True)
        if fetched is None:
            return []
        rows = _recent_filings(read_json(fetched, what="SEC submissions"))

        documents: list[FeedDocument] = []
        for forms, group_kinds in _GROUPS:
            covers = [kind for kind in group_kinds if kind in asked]
            if not covers:
                continue
            row = _latest(rows, forms)
            if row is None:
                continue
            documents.append(self._download(fetcher, cik, row, covers, documents))
        return documents

    def _check_contact(self, fetcher: PoliteFetcher) -> None:
        if not self.contact:
            raise FeedUnavailable(
                "SEC EDGAR requires a User-Agent that names the operator and an "
                "administrative contact; no operator contact is configured "
                "(retrieval_contact)")
        if "@" not in self.contact:
            raise FeedUnavailable(
                "SEC EDGAR asks for an administrative contact EMAIL in the User-Agent; "
                "the configured operator contact is not an email address")
        if self.contact not in getattr(fetcher, "user_agent", ""):
            raise FeedUnavailable(
                "SEC EDGAR requires the operator contact in the User-Agent, and this "
                "fetcher's User-Agent does not carry the configured contact")

    def _cik(self, fetcher: PoliteFetcher, entity: dict) -> int | None:
        """The registrant's CIK: a stock code that is already a CIK, else the
        ticker, else a unique conformed-name match.

        A registration number is never used. For a US entity it is the state
        file number (Delaware's, say), which shares no namespace with a CIK; a
        coincidental numeric match would fetch another registrant's 10-K."""
        code = str(entity.get("stock_code") or "").strip()
        if code.isdigit() and len(code) <= 10:
            return int(code)
        fetched = get(fetcher, self.tickers_url, what="SEC company tickers", headers=_JSON)
        table = read_json(fetched, what="SEC company tickers")
        if not isinstance(table, dict):
            # A table that is not the documented object is a broken answer, not
            # an empty one: read as "no such ticker" it would send a listed
            # company to an analyst as absent from EDGAR.
            raise FeedUnavailable("SEC company tickers is not the documented object")
        rows = [row for row in table.values()
                if isinstance(row, dict) and str(row.get("cik_str", "")).isdigit()]
        if code:
            ticker = _ticker(code)
            ciks = {int(row["cik_str"]) for row in rows if _ticker(row.get("ticker")) == ticker}
            if len(ciks) == 1:
                return ciks.pop()
        name = name_key(entity.get("legal_name") or "")
        if name:
            # Unique or nothing. The table lists one row per TICKER, so a
            # registrant with three share classes appears three times under one
            # CIK; two different CIKs under one name is an ambiguity, and a
            # guess would put a stranger's filings in the case.
            ciks = {int(row["cik_str"]) for row in rows if name_key(row.get("title") or "") == name}
            if len(ciks) == 1:
                return ciks.pop()
        return None

    def _download(self, fetcher: PoliteFetcher, cik: int, row: dict, kinds: list[str],
                  done: list[FeedDocument]) -> FeedDocument:
        accession = row["accessionNumber"]
        primary = row["primaryDocument"]
        url = f"{self.archives_base}/{cik}/{digits(accession)}/{quote(primary)}"
        fetched = get(fetcher, url, what=f"SEC {row['form']} {accession}", done=done)
        return FeedDocument(
            kinds=kinds, url=url, filename=primary.rsplit("/", 1)[-1],
            content=fetched.content, content_type=fetched.content_type,
            period=row.get("reportDate") or "", filed_at=row.get("filingDate") or "",
            form=row["form"], feed=self.name, reference=accession,
            final_url=fetched.final_url, title=row.get("primaryDocDescription") or row["form"])


def _ticker(value: object) -> str:
    # EDGAR writes share classes with a hyphen ("BRK-B"); an analyst types the
    # exchange's dot or slash ("BRK.B", "BRK/B").
    return str(value or "").strip().upper().replace(".", "-").replace("/", "-")


def _recent_filings(body: object) -> list[dict]:
    """filings.recent's parallel arrays as one dict per filing.

    Parallel arrays of unequal length would pair a form with another filing's
    accession number, so the shortest length is the only safe one; the arrays
    the documentation describes are always equal, and this only matters when
    they are not."""
    recent = body.get("filings", {}).get("recent", {}) if isinstance(body, dict) else {}
    if not isinstance(recent, dict):
        raise FeedUnavailable("SEC submissions has no filings.recent object")
    columns = ("form", "accessionNumber", "filingDate", "reportDate", "primaryDocument",
               "primaryDocDescription")
    arrays = {name: recent.get(name) for name in columns}
    if not all(isinstance(arrays[name], list)
               for name in ("form", "accessionNumber", "filingDate", "primaryDocument")):
        raise FeedUnavailable("SEC submissions' filings.recent is missing a documented array")
    count = min(len(value) for value in arrays.values() if isinstance(value, list))
    return [{name: (arrays[name][i] if isinstance(arrays[name], list) else "")
             for name in columns} for i in range(count)]


def _latest(rows: list[dict], forms: tuple[str, ...]) -> dict | None:
    candidates = [row for row in rows
                  if row.get("form") in forms and row.get("primaryDocument")
                  and row.get("accessionNumber")
                  # a path in primaryDocument would climb out of the filing's folder
                  and ".." not in str(row["primaryDocument"])]
    if not candidates:
        return None
    return max(candidates, key=lambda row: (str(row.get("filingDate") or ""),
                                            str(row.get("accessionNumber"))))
