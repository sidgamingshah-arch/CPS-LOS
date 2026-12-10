"""Research orchestration.

Runs the whole §6.4 sequence for one parameter and returns candidates with an
explicit verdict each. Nothing is written to the evidence ledger here — the caller
does that, and only for admissible items — so this module cannot accidentally
promote a candidate.
"""
import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .admissibility import Admissibility, Verdict, assess_admissibility
from .fetch import FetchError, Fetcher, Snapshot
from .identity import EntityIdentity
from .queries import QueryPlan, generate_queries
from .search import BudgetExceeded, QueryBudget, SearchClient, SearchResponse
from .tiers import SourceTier, host_of, is_blocked

PASSAGE_CHARS = 480


@dataclass
class WebCandidate:
    url: str
    title: str
    parameter_code: str
    intent: str
    query: str
    snapshot: Optional[Snapshot]
    admissibility: Optional[Admissibility]
    passage: str = ""
    error: str = ""

    @property
    def admissible(self) -> bool:
        return bool(self.admissibility and self.admissibility.admissible)

    @property
    def verdict(self) -> str:
        if self.error:
            return "error"
        return self.admissibility.verdict.value if self.admissibility else "unknown"


@dataclass
class ResearchOutcome:
    parameter_code: str
    queries: List[QueryPlan] = field(default_factory=list)
    responses: List[SearchResponse] = field(default_factory=list)
    candidates: List[WebCandidate] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def admissible(self) -> List[WebCandidate]:
        return [c for c in self.candidates if c.admissible]

    @property
    def unverified(self) -> List[WebCandidate]:
        return [c for c in self.candidates
                if c.admissibility
                and c.admissibility.verdict is Verdict.CANDIDATE]

    def summary(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for candidate in self.candidates:
            counts[candidate.verdict] = counts.get(candidate.verdict, 0) + 1
        return counts


def passage_for(snapshot: Snapshot, plan: QueryPlan,
                identity: EntityIdentity) -> str:
    """The span of the page the assessment would rely on.

    Anchored on the first occurrence of one of the borrower's names, so the passage
    is about the borrower rather than the top of the page's navigation.
    """
    text = snapshot.text
    if not text:
        return ""
    lowered = text.casefold()
    anchor = -1
    for name in identity.all_names:
        first = (name or "").split(" ")[0].casefold()
        if first:
            anchor = lowered.find(first)
            if anchor >= 0:
                break
    if anchor < 0:
        anchor = 0
    start = max(0, anchor - PASSAGE_CHARS // 4)
    return text[start:start + PASSAGE_CHARS].strip()


def run_research(
    parameter_code: str,
    evidence_config: Mapping[str, Any],
    identity: EntityIdentity,
    search_client: SearchClient,
    fetcher: Fetcher,
    now: str,
    budget: Optional[QueryBudget] = None,
    max_fetch_per_parameter: int = 5,
    seen_urls: Optional[set] = None,
) -> ResearchOutcome:
    outcome = ResearchOutcome(parameter_code)
    seen_urls = seen_urls if seen_urls is not None else set()

    plans = generate_queries(parameter_code, evidence_config, identity)
    if not plans:
        if not evidence_config.get("web_search_enabled"):
            outcome.notes.append("web search is not enabled for this parameter")
        elif not identity.confirmed:
            outcome.notes.append(
                "borrower identity is not confirmed, so no search was run — "
                "candidates could not be adjudicated without it")
        else:
            outcome.notes.append("no query templates apply to this parameter")
        return outcome
    outcome.queries = plans
    dropped = getattr(generate_queries, "last_dropped", 0)
    if dropped:
        outcome.notes.append(
            "%d further query template(s) were not run because this parameter's "
            "query cap was reached — the search is partial, not exhaustive"
            % dropped)
    intents_covered = sorted({p.intent for p in plans})
    outcome.notes.append("intents searched: %s" % ", ".join(intents_covered))

    min_tier = int(evidence_config.get("min_source_tier", 3))
    require_corroboration = bool(
        evidence_config.get("require_identity_corroboration", True))

    fetched = 0
    for plan in plans:
        if budget is not None:
            try:
                budget.charge(identity.case_id)
            except BudgetExceeded as exc:
                outcome.notes.append(str(exc))
                break
        response = search_client.search(plan)
        outcome.responses.append(response)
        if not response.ok:
            outcome.notes.append("query %r failed: %s" % (plan.query, response.error))
            continue

        for result in response.results:
            if fetched >= max_fetch_per_parameter:
                outcome.notes.append(
                    "stopped after %d fetches for this parameter; %d further "
                    "result(s) not opened"
                    % (max_fetch_per_parameter, len(response.results)))
                break
            if result.url in seen_urls:
                continue
            seen_urls.add(result.url)

            if is_blocked(result.url):
                outcome.candidates.append(WebCandidate(
                    result.url, result.title, parameter_code, plan.intent,
                    plan.query, None,
                    Admissibility(Verdict.EXCLUDED, SourceTier.UNVERIFIED, (),
                                  "blocklisted publisher", False)))
                continue

            # A snippet is a lead. The page itself is what gets read, so that the
            # passage is quotable and the snapshot survives link rot.
            try:
                snapshot = fetcher.fetch(result.url, now)
                fetched += 1
            except FetchError as exc:
                outcome.candidates.append(WebCandidate(
                    result.url, result.title, parameter_code, plan.intent,
                    plan.query, None, None, error=exc.reason))
                continue

            verdict = assess_admissibility(
                identity, snapshot.final_url or snapshot.url, snapshot.text,
                host=snapshot.host, min_source_tier=min_tier,
                require_identity_corroboration=require_corroboration,
                industry_scoped=plan.industry_scoped)
            outcome.candidates.append(WebCandidate(
                url=result.url, title=snapshot.title or result.title,
                parameter_code=parameter_code, intent=plan.intent,
                query=plan.query, snapshot=snapshot, admissibility=verdict,
                passage=passage_for(snapshot, plan, identity)))
    return outcome
