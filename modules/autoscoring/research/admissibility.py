"""The admissibility gate.

This is the control the rest of the pipeline exists to serve. A fetched page becomes
admissible evidence only if it corroborates that it is about THIS borrower —
official domain, registration number, or the registered name together with the
registered city, a named director, or the group name.

Everything else is a CANDIDATE: stored, shown to the analyst flagged as an
unverified match, and excluded from `minimum_evidence_items`. Not discarded, because
a human may recognise a genuine hit the rule cannot; not admissible, because a
wrong adverse-media hit that caps a rating is a far worse failure than a missed one.

The gate is deliberately conservative and deliberately dumb. Every rule is a string
or an address comparison a reviewer can check. Nothing here asks a model whether a
page "seems to be about" the borrower.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Sequence

from .identity import Corroborator, EntityIdentity, corroborators_for, name_appears
from .tiers import SourceTier, tier_for_url


class Verdict(str, Enum):
    ADMISSIBLE = "admissible"
    CANDIDATE = "candidate"          # shown, flagged, not counted
    EXCLUDED = "excluded"            # not shown as evidence at all


@dataclass(frozen=True)
class Admissibility:
    verdict: Verdict
    tier: SourceTier
    corroborators: Sequence[Corroborator]
    reason: str
    counts_toward_minimum: bool

    @property
    def admissible(self) -> bool:
        return self.verdict is Verdict.ADMISSIBLE


def assess_admissibility(
    identity: EntityIdentity,
    url: str,
    text: str,
    host: Optional[str] = None,
    min_source_tier: int = 3,
    require_identity_corroboration: bool = True,
    industry_scoped: bool = False,
) -> Admissibility:
    tier = tier_for_url(url, identity.official_domain)
    found = corroborators_for(identity, text, host or None)

    # An industry-scoped question -- "what is the policy environment for
    # specialty chemicals" -- has no borrower in it, so there is nothing to
    # corroborate and demanding corroboration would reject every correct
    # answer. The publisher tier still applies in full, and the reason says
    # plainly that this rests on the publisher alone and is about the SECTOR,
    # so nothing downstream reads it as a fact about this company.
    if industry_scoped:
        if tier >= SourceTier.UNVERIFIED:
            return Admissibility(
                Verdict.EXCLUDED, tier, found,
                "unverified or unlisted publisher (tier %d): excluded by "
                "default" % int(tier),
                counts_toward_minimum=False)
        if tier >= SourceTier.GENERAL:
            return Admissibility(
                Verdict.CANDIDATE, tier, found,
                "directory or aggregator (tier %d): lead generation only"
                % int(tier),
                counts_toward_minimum=False)
        if int(tier) > int(min_source_tier):
            return Admissibility(
                Verdict.CANDIDATE, tier, found,
                "tier %d is below this parameter's required tier %d"
                % (int(tier), int(min_source_tier)),
                counts_toward_minimum=False)
        return Admissibility(
            Verdict.ADMISSIBLE, tier, found,
            "tier %d source on an INDUSTRY question. Identity corroboration "
            "does not apply: the query was about the sector, not this "
            "borrower, so this evidences the industry and must not be read as "
            "a fact about this company." % int(tier),
            counts_toward_minimum=True)

    # ── tier 5: excluded outright ───────────────────────────────────────
    if tier >= SourceTier.UNVERIFIED:
        return Admissibility(
            Verdict.EXCLUDED, tier, found,
            "unverified or unlisted publisher (tier %d): excluded by default, "
            "because defaulting an unknown host to 'reputable' would make the "
            "allowlist decorative" % int(tier),
            counts_toward_minimum=False)

    # ── identity corroboration ──────────────────────────────────────────
    if require_identity_corroboration and not found:
        named = any(name_appears(n, text) for n in identity.all_names)
        return Admissibility(
            Verdict.CANDIDATE, tier, found,
            ("the borrower's name appears but nothing ties this page to THIS "
             "company — no registration number, official domain, registered city, "
             "director or group name. A similarly named company is the likeliest "
             "explanation." if named else
             "no reference to the borrower found on the page at all"),
            counts_toward_minimum=False)

    # ── tier 4: leads only, even when corroborated ──────────────────────
    if tier >= SourceTier.GENERAL:
        return Admissibility(
            Verdict.CANDIDATE, tier, found,
            "directory or aggregator (tier %d): lead generation only, even with "
            "identity corroborated" % int(tier),
            counts_toward_minimum=False)

    # ── the parameter's own tier floor ──────────────────────────────────
    if int(tier) > int(min_source_tier):
        return Admissibility(
            Verdict.CANDIDATE, tier, found,
            "tier %d is below this parameter's required tier %d"
            % (int(tier), int(min_source_tier)),
            counts_toward_minimum=False)

    if found:
        strongest = max(found, key=lambda c: c.strength)
        reason = "identity corroborated by %s (tier %d)" % (strongest.value,
                                                            int(tier))
    else:
        # Only reachable when a parameter explicitly waives corroboration. Say so
        # in the reason, so the scorecard shows this item rests on the publisher's
        # tier alone rather than on anything tying it to this borrower.
        reason = ("tier %d source, admitted WITHOUT identity corroboration because "
                  "this parameter waives it" % int(tier))
    return Admissibility(Verdict.ADMISSIBLE, tier, found, reason,
                         counts_toward_minimum=True)
