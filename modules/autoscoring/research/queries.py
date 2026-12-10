"""Parameter-led query generation.

Queries come from parameter configuration, not from a model improvising per run.
Two reasons: an unrestricted search per parameter creates noise, cost and
traceability problems; and a query nobody can predict is a query nobody can review.

Every query is templated, recorded, and attributable to the parameter that asked
for it.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .identity import EntityIdentity

# Query templates by intent. `{name}` is filled from the confirmed identity's
# names; `{domain}` only when an official domain is known.
TEMPLATES: Dict[str, Sequence[str]] = {
    "adverse_regulatory": (
        '"{name}" regulatory action',
        '"{name}" penalty order',
        '"{name}" show cause notice',
    ),
    "litigation": (
        '"{name}" litigation',
        '"{name}" insolvency petition',
        '"{name}" winding up',
    ),
    "default_signals": (
        '"{name}" default',
        '"{name}" debt restructuring',
        '"{name}" rating downgrade',
    ),
    "management_change": (
        '"{name}" director resignation',
        '"{name}" managing director appointed',
        'site:{domain} board of directors',
    ),
    "governance": (
        '"{name}" auditor resignation',
        '"{name}" related party transaction',
        '"{name}" corporate governance',
    ),
    "market_position": (
        '"{name}" market share',
        '"{name}" capacity expansion',
    ),

    # ── industry-level intents ────────────────────────────────────────────────
    # These ask about the SECTOR, not the borrower, so they render {industry}
    # instead of {name}. That distinction matters: an industry answer must not
    # be tied to the borrower by the identity gate, because it was never about
    # the borrower -- and equally it must never be read as a fact ABOUT the
    # borrower. `industry_scoped` below keeps the two apart.
    "policy_environment": (
        '"{industry}" India government policy',
        '"{industry}" India import duty OR export incentive change',
        '"{industry}" India regulatory notification',
    ),
    "technology_shift": (
        '"{industry}" technology disruption',
        '"{industry}" obsolescence new process',
    ),
    "demand_supply": (
        '"{industry}" India demand outlook',
        '"{industry}" India capacity addition oversupply',
    ),
    "industry_competition": (
        '"{industry}" India competitive intensity fragmented',
        '"{industry}" India number of players market structure',
    ),
    "environmental_regime": (
        '"{industry}" India pollution control norms',
        '"{industry}" environmental clearance requirement',
    ),
    "industry_lifecycle": (
        '"{industry}" India industry growth stage mature declining',
    ),
    "input_prices": (
        '"{industry}" India raw material price volatility',
        '"{industry}" input cost trend',
    ),
    "factor_availability": (
        '"{industry}" India power availability labour shortage',
        '"{industry}" India raw material availability constraint',
    ),

    # ── borrower and promoter public record ───────────────────────────────────
    "promoter_record": (
        '"{name}" promoter director background',
        '"{name}" director disqualified OR defaulter',
        '"{name}" promoter fraud OR wilful defaulter',
    ),
    "incorporation_record": (
        '"{name}" incorporated year of establishment',
        '"{name}" CIN registered office',
    ),
    "environmental_action": (
        '"{name}" pollution control board notice',
        '"{name}" environmental violation',
    ),

    # ── parent and sovereign support ──────────────────────────────────────────
    # Aimed at {parent}, which is the entity whose public posture is the
    # question. Searching the borrower's name for its parent's stated support
    # finds the borrower's own press release, which is the company's account of
    # itself and is exactly what the source hierarchy ranks lowest.
    "parent_posture": (
        '"{parent}" support "{name}" letter of comfort OR guarantee',
        '"{parent}" annual report subsidiary support statement',
    ),
    "parent_standing": (
        '"{parent}" credit rating',
        '"{parent}" shareholding "{name}"',
        '"{parent}" listed stock exchange',
    ),
    "sovereign_posture": (
        '"{name}" government shareholding disinvestment',
        '"{name}" government support budget allocation',
    ),
}

# Intents whose templates are about the INDUSTRY rather than the borrower.
# Two consequences, both enforced downstream: the identity-corroboration gate
# does not apply (there is no borrower to corroborate), and the resulting
# evidence is labelled industry-scoped so nothing reads it as a fact about
# this company.
INDUSTRY_INTENTS = frozenset({
    "policy_environment", "technology_shift", "demand_supply",
    "industry_competition", "environmental_regime", "industry_lifecycle",
    "input_prices", "factor_availability",
})

# Intents that need a parent company name and are skipped without one.
PARENT_INTENTS = frozenset({"parent_posture", "parent_standing"})

# Which intents a parameter draws on, keyed by the parameter's own code.
#
# This table is the FALLBACK. A parameter should declare its intents in its own
# `evidence.search_intents`, because a hardcoded table means adding a model is
# a code change -- which is how the SME model ended up with `web_search_enabled`
# meaning nothing: 69 parameters, not one of them in this dict, so every search
# returned "no query templates apply". The corporate fixture's four stay here so
# its stored configs keep working without a migration.
#
# A parameter with neither a declaration nor an entry gets no web search,
# whatever else is configured.
PARAMETER_INTENTS: Dict[str, Sequence[str]] = {
    "ADVERSE_DEVELOPMENTS": ("adverse_regulatory", "litigation", "default_signals"),
    "GOVERNANCE": ("governance", "management_change"),
    "MANAGEMENT_EXPERIENCE": ("management_change",),
    "COMPETITIVE_POSITION": ("market_position",),
}


def intents_for(parameter_code: str,
                evidence_config: Mapping[str, Any] = None) -> Sequence[str]:
    """The intents a parameter runs, declaration first.

    An unknown intent name is DROPPED rather than raising: config validation
    rejects one at load, so reaching here means a stored config predates the
    template. Searching nothing beats searching a template that does not exist.
    """
    declared = list((evidence_config or {}).get("search_intents") or ())
    if declared:
        return tuple(i for i in declared if i in TEMPLATES)
    return PARAMETER_INTENTS.get(parameter_code, ())


@dataclass(frozen=True)
class QueryPlan:
    parameter_code: str
    intent: str
    query: str
    location: Optional[str] = None
    # True when the question was about the SECTOR, not this borrower. The
    # identity-corroboration gate cannot apply -- there is no borrower in the
    # question to corroborate -- and downstream nothing may read the result as
    # a fact about this company.
    industry_scoped: bool = False

    @property
    def normalised(self) -> str:
        """Cache key: same question, one provider call."""
        return " ".join(self.query.split()).casefold()


def planned_query_count(parameter_code: str, identity: EntityIdentity,
                        evidence_config: Mapping[str, Any] = None) -> int:
    """Every query this parameter could run, before the cap is applied."""
    total = 0
    for intent in intents_for(parameter_code, evidence_config):
        if intent in PARENT_INTENTS and not identity.parent_name:
            continue
        if intent in INDUSTRY_INTENTS and not identity.industry:
            continue
        for template in TEMPLATES.get(intent, ()):
            if "{domain}" in template:
                total += 1 if identity.official_domain else 0
            else:
                total += 1
    return total


def generate_queries(parameter_code: str, evidence_config: Mapping[str, Any],
                     identity: EntityIdentity,
                     max_queries: int = 9) -> List[QueryPlan]:
    """The queries a parameter is allowed to run.

    Returns nothing unless the parameter opts in via `web_search_enabled` AND the
    identity has been confirmed. Both are deliberate: web search is opt-in per
    parameter, and searching before an analyst has confirmed who the borrower is
    produces candidates nothing can adjudicate.
    """
    if not evidence_config.get("web_search_enabled"):
        return []
    if not identity.confirmed:
        return []

    intents = intents_for(parameter_code, evidence_config)
    if not intents:
        return []

    # The registered name plus at most one alias: every extra name multiplies
    # provider calls and, on a generic name, multiplies false candidates too.
    names = [identity.legal_name]
    for alias in list(identity.trading_names) + list(identity.former_names):
        if alias and alias != identity.legal_name:
            names.append(alias)
            break

    # Round-robin across intents rather than depth-first. Taking templates in order
    # exhausted the first intent and dropped later ones entirely -- so a parameter
    # asking for regulatory, litigation AND default signals silently searched only
    # for regulatory ones. Coverage of each intent beats depth in the first.
    per_intent: List[List[QueryPlan]] = []
    for intent in intents:
        # An intent whose subject is missing is skipped, not rendered with a
        # blank: '"" annual report subsidiary support' is a search for the
        # internet, billed per call, and whatever came back would be attributed
        # to this parameter.
        if intent in PARENT_INTENTS and not identity.parent_name:
            continue
        if intent in INDUSTRY_INTENTS and not identity.industry:
            continue
        industry_scoped = intent in INDUSTRY_INTENTS
        queries: List[QueryPlan] = []
        for template in TEMPLATES.get(intent, ()):
            if "{domain}" in template:
                if not identity.official_domain:
                    continue
                rendered = [template.format(domain=identity.official_domain,
                                            name=identity.legal_name,
                                            industry=identity.industry or "",
                                            parent=identity.parent_name or "")]
            elif industry_scoped:
                # One query per industry, not one per name: the sector does not
                # vary with the borrower's aliases.
                rendered = [template.format(industry=identity.industry,
                                            name=identity.legal_name,
                                            parent=identity.parent_name or "")]
            else:
                rendered = [template.format(name=n,
                                            industry=identity.industry or "",
                                            parent=identity.parent_name or "")
                            for n in names]
            for query in rendered:
                queries.append(QueryPlan(
                    parameter_code, intent, query, identity.registered_city,
                    industry_scoped=industry_scoped))
        per_intent.append(queries)

    plans: List[QueryPlan] = []
    seen = set()
    dropped = 0
    round_index = 0
    while any(per_intent) and len(plans) < max_queries:
        progressed = False
        for queries in per_intent:
            if round_index >= len(queries):
                continue
            progressed = True
            plan = queries[round_index]
            if plan.normalised in seen:
                continue
            if len(plans) >= max_queries:
                break
            seen.add(plan.normalised)
            plans.append(plan)
        if not progressed:
            break
        round_index += 1

    # No silent caps: a truncated plan must say so, or a partial search reads as a
    # complete one.
    total = len({p.normalised for queries in per_intent for p in queries})
    dropped = max(0, total - len(plans))
    if dropped:
        plans[-1] = plans[-1]          # plans is returned as-is; caller reads dropped
    generate_queries.last_dropped = dropped
    return plans
    return plans
