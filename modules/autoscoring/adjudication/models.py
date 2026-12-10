"""Finding types.

A Finding is immutable and carries no option code, deliberately: there is no field
here through which Call C could propose an answer.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Mapping, Optional, Sequence


class Severity(str, Enum):
    HIGH = "high"          # the scorecard says two incompatible things
    MEDIUM = "medium"      # worth an analyst's attention before publishing
    LOW = "low"            # noted, no action implied

    @property
    def rank(self) -> int:
        return {"high": 3, "medium": 2, "low": 1}[self.value]


class FindingKind(str, Enum):
    # deterministic
    COHERENCE_RULE = "coherence_rule"          # config-declared, engine-evaluated
    SHARED_EVIDENCE_CONFLICT = "shared_evidence_conflict"
    STALE_CITATIONS_ONLY = "stale_citations_only"
    UNVERIFIED_QUOTE = "unverified_quote"
    NUMERIC_NARRATIVE_CONFLICT = "numeric_narrative_conflict"
    ASSESSMENT_OUT_OF_DATE = "assessment_out_of_date"
    RULES_NOT_YET_EVALUATED = "rules_not_yet_evaluated"
    # model-proposed
    NARRATIVE_INCOHERENCE = "narrative_incoherence"

    @property
    def deterministic(self) -> bool:
        return self is not FindingKind.NARRATIVE_INCOHERENCE


@dataclass(frozen=True)
class Finding:
    kind: FindingKind
    severity: Severity
    summary: str
    detail: str
    parameters: Sequence[str] = ()
    evidence_ids: Sequence[str] = ()
    rule_id: Optional[str] = None
    source: str = "deterministic"      # deterministic | model

    def key(self) -> tuple:
        return (self.kind.value, self.rule_id or "",
                tuple(sorted(self.parameters)), tuple(sorted(self.evidence_ids)))

    def as_dict(self) -> dict:
        return {
            "kind": self.kind.value, "severity": self.severity.value,
            "summary": self.summary, "detail": self.detail,
            "parameters": list(self.parameters),
            "evidence_ids": list(self.evidence_ids),
            "rule_id": self.rule_id, "source": self.source,
        }


@dataclass
class AdjudicationResult:
    findings: List[Finding] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    model_id: Optional[str] = None
    prompt_hash: Optional[str] = None
    dropped: List[str] = field(default_factory=list)

    def sorted_findings(self) -> List[Finding]:
        return sorted(
            self.findings,
            key=lambda f: (-f.severity.rank, not f.kind.deterministic,
                           f.kind.value, f.summary))

    @property
    def high(self) -> List[Finding]:
        return [f for f in self.findings if f.severity is Severity.HIGH]

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for finding in self.findings:
            out[finding.severity.value] = out.get(finding.severity.value, 0) + 1
        return out


def findings_by_parameter(findings: Sequence[Finding]) -> Dict[str, List[Finding]]:
    out: Dict[str, List[Finding]] = {}
    for finding in findings:
        for code in finding.parameters:
            out.setdefault(code, []).append(finding)
    return out
