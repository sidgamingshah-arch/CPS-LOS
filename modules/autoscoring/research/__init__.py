"""Controlled public-web research.

Adverse-media search on a common company name is the highest-risk feature in this
product: a wrong hit that caps a rating is a far worse failure than a missed one.
So the pipeline is deliberately not "search the web and read what comes back".

    identity resolution  (once per case, analyst-confirmed)
        -> parameter-led query generation  (from config, never free-formed)
        -> search provider  (queries and raw responses persisted)
        -> candidate ranking
        -> fetch and snapshot  (a snippet is a lead, never evidence)
        -> passage extraction
        -> ADMISSIBILITY GATE  (identity corroboration)
        -> evidence ledger
"""
from .identity import Corroborator, EntityIdentity, corroborators_for
from .tiers import SourceTier, tier_for_url, PUBLISHER_TIERS
from .queries import QueryPlan, generate_queries
from .search import (
    BudgetExceeded, QueryBudget, ScriptedSearchClient, SearchClient, SearchResponse,
    SearchResult, SerpApiClient,
)
from .fetch import (
    FetchError, Fetcher, HttpFetcher, ScriptedFetcher, Snapshot, UrlPolicy, extract,
)
from .admissibility import Admissibility, Verdict, assess_admissibility
from .pipeline import ResearchOutcome, WebCandidate, run_research

__all__ = [
    "Corroborator", "EntityIdentity", "corroborators_for",
    "SourceTier", "tier_for_url", "PUBLISHER_TIERS",
    "QueryPlan", "generate_queries",
    "BudgetExceeded", "QueryBudget", "ScriptedSearchClient", "SearchClient",
    "SearchResponse", "SearchResult", "SerpApiClient",
    "FetchError", "Fetcher", "HttpFetcher", "ScriptedFetcher", "Snapshot",
    "UrlPolicy", "extract",
    "Admissibility", "Verdict", "assess_admissibility",
    "ResearchOutcome", "WebCandidate", "run_research",
]
