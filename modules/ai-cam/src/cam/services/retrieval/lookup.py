"""Step 4 of the lookup (spec §3): the market lookup, which FINDS where a
document lives and does nothing else.

One SerpApi search per kind, built from the entity's legal name, its
identifier and the words a publisher titles that kind with. What comes back is
a list of candidate links. Not one of them is requested here: §5 says the
market lookup is never pointed at a document's site, and "finding a link is
not visiting the restricted site" stays true only while the code that finds
links has no way to visit one. Whether a candidate is the entity's own site,
whether it proves the entity, and whether its terms and robots file let us in
are all decided later, by the engine and the gate, through the same fetcher
and the same four checks as everything else.

The request mirrors the platform's existing SerpApi client
(orchestration/resolver.py, `_serpapi_items`): the same parameters, the key as
the vendor's `api_key` parameter because that is its only auth mechanism, and
the same refusal to read "could not search" as "searched and found nothing".
It differs in one way on purpose: it goes through PoliteFetcher, so the key is
masked in every URL the fetcher records, and a SerpApi refusal (401, 403, 429)
is a Barrier like any other, which is never caught here.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from .feeds.base import KINDS
from .fetcher import FetchError, PoliteFetcher

# The words each kind is published under (contract amendment B). Alternatives
# are OR-ed into ONE search, so asking for an ESG report costs one search
# whichever name the company gave it, rather than one per synonym.
PHRASES: dict[str, tuple[str, ...]] = {
    "annual_report": ("annual report",),
    "audited_financials": ("audited financial statements",),
    "interim_report": ("quarterly report", "half-year report"),
    "results_announcement": ("results announcement", "results press release"),
    "investor_presentation": ("investor presentation",),
    "earnings_call": ("earnings call transcript",),
    "esg_report": ("sustainability report", "ESG report"),
    "governance_report": ("corporate governance report",),
    "credit_rating": ("credit rating",),
    "prospectus": ("offering circular", "prospectus"),
}

DEFAULT_RESULTS = 10


@dataclass
class Candidate:
    url: str
    title: str
    host: str
    is_pdf: bool


class LookupUnavailable(Exception):
    """The search did not run: no key, no URL, the vendor unreachable or
    reporting an error. Never "no results", which is an empty list."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def build_query(legal_name: str, identifier: str, kind: str) -> str:
    """The search string: the exact legal name, the identifier, the kind.

    Quoted, because the proof test will demand the exact name and the
    identifier on the page (§3), and a search that does not ask for them spends
    its ten results on pages that cannot pass."""
    if kind not in PHRASES:
        raise ValueError(f"unknown document kind {kind!r}; expected one of {KINDS}")
    name = _phrase(legal_name)
    if not name:
        raise ValueError("a market lookup needs the entity's legal name")
    parts = [f'"{name}"']
    ident = _phrase(identifier)
    if ident:
        parts.append(f'"{ident}"')
    phrases = [f'"{phrase}"' for phrase in PHRASES[kind]]
    parts.append(phrases[0] if len(phrases) == 1 else "(" + " OR ".join(phrases) + ")")
    return " ".join(parts)


def industry_queries(industry_name: str, sector_name: str, country_name: str, year: int,
                     limit: int = 3) -> list[str]:
    """The industry library's searches (ruling R5), most specific first: the
    industry's outlook, its market in the case's country, the sector's review.
    `filetype:pdf` because what the library files is a report, and a search
    that spends its ten results on news pages about one finds none. The
    master's gloss in brackets ("Power Generation (IPP)") is dropped: quoted,
    it asks for the bracket too. Distinct, in order, at most `limit`."""
    industry = _phrase(re.sub(r"\([^)]*\)", " ", industry_name or ""))
    sector = _phrase(re.sub(r"\([^)]*\)", " ", sector_name or ""))
    country = _phrase(country_name)
    if not industry:
        raise ValueError("an industry search needs the industry's name")
    queries = [f'"{industry}" industry outlook {year} filetype:pdf']
    if country:
        queries.append(f'"{industry}" market report {country} {year} filetype:pdf')
    if sector:
        queries.append(f"{sector} sector review {year} filetype:pdf")
    return list(dict.fromkeys(queries))[:max(0, int(limit))]


def market_lookup(fetcher: PoliteFetcher, *, api_url: str, api_key: str, engine: str,
                  legal_name: str, identifier: str, kind: str, gl: str = "", hl: str = "",
                  num: int = DEFAULT_RESULTS) -> list[Candidate]:
    """Candidate links for one kind of document, from one SerpApi search.

    The caller decides whether the entity's country permits a market lookup
    at all (§9 AC4); this function performs the search it is given. `api_key`
    is the key itself, read by the caller from the environment variable the
    settings NAME, held for this call only and never stored or logged."""
    return search(fetcher, api_url=api_url, api_key=api_key, engine=engine,
                  query=build_query(legal_name, identifier, kind), gl=gl, hl=hl, num=num)


def search(fetcher: PoliteFetcher, *, api_url: str, api_key: str, engine: str, query: str,
           gl: str = "", hl: str = "", num: int = DEFAULT_RESULTS) -> list[Candidate]:
    """One SerpApi search for `query`, as candidate links: the market lookup's
    for an entity's kind, and the industry library's for an industry's reports
    (ruling R5). The same client for both, so the industry search is a Barrier
    on a vendor refusal and LookupUnavailable on "could not search", and finds
    links without visiting one, exactly as the entity search does."""
    if not api_key:
        raise LookupUnavailable("no SerpApi key is configured, so no market lookup was performed")
    if not api_url:
        raise LookupUnavailable("no SerpApi URL is configured, so no market lookup was performed")
    params = {"api_key": api_key, "q": query, "num": str(max(1, int(num))),
              "engine": engine or "google"}
    if gl:
        params["gl"] = gl
    if hl:
        params["hl"] = hl
    try:
        fetched = fetcher.get(api_url, params=params, headers={"Accept": "application/json"})
    except FetchError as exc:
        # The kind and the status only, as the resolver does: the URL carries
        # the key, and although the fetcher masks it, a reason that never holds
        # a URL cannot leak one.
        status = f" (HTTP {exc.status})" if exc.status else ""
        raise LookupUnavailable(f"SerpApi could not be searched: {exc.kind}{status}") from None
    try:
        body = json.loads(fetched.content)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        # An HTML page from a proxy, a plain-text error: not an outage and not a
        # result set, and certainly not a search that found nothing.
        raise LookupUnavailable("SerpApi returned a body that is not a result set")
    if body.get("error"):
        # SerpApi reports a search that ran and matched nothing as an `error`
        # with search_metadata.status "Success"; an exhausted plan or a bad
        # query is an `error` without it. The first is a real, empty result.
        # The second, read as one, would be "no candidate" for a search that
        # never ran. Its message stays out of the reason, as the resolver keeps
        # it out of its log, so that nothing here repeats a request back.
        if (body.get("search_metadata") or {}).get("status") == "Success":
            return []
        raise LookupUnavailable("SerpApi reported an error instead of results")
    return candidates_from(body)


def candidates_from(body: dict) -> list[Candidate]:
    """SerpApi's organic results as candidates, in rank order, one per URL.

    Separate from the call so the shape reading is testable without a
    transport. Only http(s) links with a host survive: anything else could not
    be fetched by the fetcher anyway, and listing it would offer an analyst a
    link that leads nowhere."""
    results = body.get("organic_results")
    seen: set[str] = set()
    out: list[Candidate] = []
    for hit in (results if isinstance(results, list) else []):
        if not isinstance(hit, dict):
            continue
        link = str(hit.get("link") or "").strip()
        try:
            parts = urlsplit(link)
        except ValueError:
            continue
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme not in ("http", "https") or not host:
            continue
        url = parts._replace(fragment="").geturl()
        if url in seen:
            continue
        seen.add(url)
        out.append(Candidate(url=url, title=str(hit.get("title") or "").strip(), host=host,
                             is_pdf=parts.path.lower().endswith(".pdf")))
    return out


def _phrase(value: str) -> str:
    # A double quote inside the name would close the quoted phrase early and
    # turn the rest of the name into loose words.
    return " ".join(str(value or "").replace('"', " ").split())
