"""Search provider access.

A snippet is a LEAD, never evidence. This layer returns candidates; nothing here
produces anything the rating can rest on. Every query and its raw response are
persisted so a reviewer can see what was asked and what came back.

ScriptedSearchClient replays fixtures, so the pipeline and its tests run with no
network and no API key — which is also what makes the name-collision test set
possible.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .queries import QueryPlan


@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str
    position: int
    published_at: Optional[str] = None
    provider_meta: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class SearchResponse:
    plan: QueryPlan
    results: Sequence[SearchResult]
    raw: str
    provider: str
    error: str = ""
    from_cache: bool = False

    @property
    def ok(self) -> bool:
        return not self.error


class BudgetExceeded(Exception):
    pass


class QueryBudget:
    """Per-case and per-day caps.

    An unbounded search loop is a cost incident and a rate-limit incident at the
    same time, and the failure mode is silent: nobody notices until the invoice.
    """

    def __init__(self, per_case: int = 40, per_day: int = 2000):
        self.per_case = per_case
        self.per_day = per_day
        self._case_spend: Dict[str, int] = {}
        self._day_spend = 0

    def charge(self, case_id: str, n: int = 1) -> None:
        spent = self._case_spend.get(case_id, 0)
        if spent + n > self.per_case:
            raise BudgetExceeded(
                "case %s has used its search budget of %d queries"
                % (case_id, self.per_case))
        if self._day_spend + n > self.per_day:
            raise BudgetExceeded("the daily search budget of %d queries is spent"
                                 % self.per_day)
        self._case_spend[case_id] = spent + n
        self._day_spend += n

    def spent(self, case_id: str) -> int:
        return self._case_spend.get(case_id, 0)


class SearchClient:
    provider = "abstract"

    def search(self, plan: QueryPlan) -> SearchResponse:
        raise NotImplementedError


class ScriptedSearchClient(SearchClient):
    """Replays fixture results keyed by the normalised query."""

    provider = "scripted"

    def __init__(self, responses: Mapping[str, Sequence[Mapping[str, Any]]]):
        self._responses = {" ".join(k.split()).casefold(): v
                           for k, v in responses.items()}
        self.calls: List[str] = []

    def search(self, plan: QueryPlan) -> SearchResponse:
        self.calls.append(plan.normalised)
        raw_results = self._responses.get(plan.normalised, [])
        results = [SearchResult(
            url=r["url"], title=r.get("title", ""), snippet=r.get("snippet", ""),
            position=i + 1, published_at=r.get("published_at"))
            for i, r in enumerate(raw_results)]
        return SearchResponse(plan, results, json.dumps(raw_results),
                              self.provider)


class SerpApiClient(SearchClient):
    """Minimal SerpApi client over urllib.

    Results are a structured lead list. The pipeline fetches the page itself; it
    never treats `snippet` as a fact.
    """

    provider = "serpapi"
    ENDPOINT = "https://serpapi.com/search.json"

    def __init__(self, api_key: Optional[str] = None, timeout: int = 20,
                 engine: str = "google", country: str = "in"):
        self.api_key = api_key or os.environ.get("SERPAPI_API_KEY", "")
        self.timeout = timeout
        self.engine = engine
        self.country = country

    def search(self, plan: QueryPlan) -> SearchResponse:
        if not self.api_key:
            return SearchResponse(plan, [], "", self.provider,
                                  error="SERPAPI_API_KEY is not set")
        params = {
            "engine": self.engine, "q": plan.query, "api_key": self.api_key,
            "gl": self.country, "num": "10",
        }
        if plan.location:
            params["location"] = plan.location
        url = self.ENDPOINT + "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
            return SearchResponse(plan, [], "", self.provider,
                                  error="transport: %s" % exc)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            return SearchResponse(plan, [], raw, self.provider,
                                  error="unparseable response: %s" % exc)
        if parsed.get("error"):
            return SearchResponse(plan, [], raw, self.provider,
                                  error=str(parsed["error"]))
        results = []
        for i, item in enumerate(parsed.get("organic_results") or []):
            if not item.get("link"):
                continue
            results.append(SearchResult(
                url=item["link"], title=item.get("title", ""),
                snippet=item.get("snippet", ""), position=item.get("position", i + 1),
                published_at=item.get("date")))
        # The API key is in the request URL, so the stored raw response is fine but
        # the URL itself must never be logged or persisted.
        return SearchResponse(plan, results, raw, self.provider)
