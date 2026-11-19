"""The proposed submission: what extraction hands over for gating.

Two rules are enforced at parse time because a payload that breaks them cannot be
meaningfully gated later:

  * a line carries EITHER a value OR a not_reported_reason, never both and never
    neither. Treating an unreported account as 0 is a contract breach, not a
    rounding convenience -- 0 is a legal value (a company with no debt).
  * every declaration carries a declaration_source that is a page citation or an
    explicit analyst confirmation. There is no inferred path: a model that guesses
    "probably lakhs" reintroduces a 100x error with an audit trail certifying it.
"""
import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, List, Mapping, Optional, Sequence


class PeriodType(str, Enum):
    ANNUAL = "annual"
    INTERIM = "interim"
    STUB = "stub"


class Basis(str, Enum):
    STANDALONE = "standalone"
    CONSOLIDATED = "consolidated"


class AuditStatus(str, Enum):
    AUDITED = "audited"
    PROVISIONAL = "provisional"
    ESTIMATED = "estimated"
    RESTATED = "restated"


class DeclarationKind(str, Enum):
    HEADER_CITATION = "header_citation"
    ANALYST_CONFIRMED = "analyst_confirmed"


class ContractError(Exception):
    def __init__(self, problems: List[str]):
        self.problems = problems
        super().__init__("submission malformed:\n  - " + "\n  - ".join(problems))


@dataclass(frozen=True)
class DeclarationSource:
    kind: DeclarationKind
    source_ref_id: Optional[str] = None
    quote: Optional[str] = None
    confirmed_by: Optional[str] = None


@dataclass(frozen=True)
class Line:
    account_code: str
    value: Optional[float] = None
    source_ref_id: Optional[str] = None
    not_reported_reason: Optional[str] = None
    extracted_quote: Optional[str] = None

    @property
    def reported(self) -> bool:
        return self.value is not None


@dataclass(frozen=True)
class Period:
    period_start: str
    period_end: str
    period_type: PeriodType
    basis: Basis
    audit_status: AuditStatus
    currency: str
    scale: float
    declaration_source: DeclarationSource
    lines: Sequence[Line]

    def line(self, account_code: str) -> Optional[Line]:
        for ln in self.lines:
            if ln.account_code == account_code:
                return ln
        return None

    @property
    def months(self) -> int:
        sy, sm, _ = (int(x) for x in self.period_start.split("-"))
        ey, em, _ = (int(x) for x in self.period_end.split("-"))
        return (ey - sy) * 12 + (em - sm) + 1


@dataclass(frozen=True)
class ProposedSubmission:
    submission_id: str
    case_id: str
    document_id: str
    extraction_run_id: str
    entity_ref: Mapping[str, Any]
    periods: Sequence[Period]
    payload_hash: str = ""

    # ── consolidation basis ──────────────────────────────────────────────
    # A statement set often carries both a standalone and a consolidated
    # column. Before this, the basis the model declared was a hard gate and a
    # mismatch was rejected -- which meant a borrower whose statements only came
    # standalone could not be rated at all. The rule is now a preference, and it
    # is stated once, here: CONSOLIDATED WHEN BOTH ARE AVAILABLE, otherwise
    # whichever one is.
    #
    # It has to be resolved before any figure is read, not after. Picking the
    # latest period_end first and then reading its lines would silently mix the
    # two columns whenever both exist for the same period end.
    @property
    def bases(self) -> List[Basis]:
        return sorted({p.basis for p in self.periods}, key=lambda b: b.value)

    def select_basis(self) -> Optional[Basis]:
        if not self.periods:
            return None
        if Basis.CONSOLIDATED in self.bases:
            return Basis.CONSOLIDATED
        return self.bases[0]

    def periods_on(self, basis: Basis) -> List[Period]:
        return [p for p in self.periods if p.basis is basis]

    def latest_on(self, basis: Basis) -> Optional[Period]:
        candidates = self.periods_on(basis)
        return max(candidates, key=lambda p: p.period_end) if candidates else None

    def period_ending(self, period_end: str) -> Optional[Period]:
        for p in self.periods:
            if p.period_end == period_end:
                return p
        return None

    @property
    def latest(self) -> Period:
        return max(self.periods, key=lambda p: p.period_end)


@dataclass(frozen=True)
class ConfirmedLine:
    """What confirmation writes. canonical_value is in minor units."""
    account_code: str
    period_start: str
    period_end: str
    period_type: PeriodType
    basis: Basis
    audit_status: AuditStatus
    canonical_value: Optional[int]
    canonical_currency: str
    declared_scale: float
    declaration_source: DeclarationSource
    source_ref_id: Optional[str]
    not_reported_reason: Optional[str] = None
    proposed_value: Optional[float] = None
    corrected_by: Optional[str] = None

    @property
    def reported(self) -> bool:
        return self.canonical_value is not None


def payload_hash(raw: Mapping[str, Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def parse_submission(raw: Mapping[str, Any]) -> ProposedSubmission:
    problems: List[str] = []
    periods: List[Period] = []

    for idx, p in enumerate(raw.get("periods") or []):
        where = "period[%d]" % idx
        missing = [k for k in ("period_start", "period_end", "period_type", "basis",
                               "audit_status", "currency", "scale") if p.get(k) is None]
        if missing:
            problems.append("%s: missing mandatory declaration(s) %s"
                            % (where, ", ".join(missing)))
            continue

        ds_raw = p.get("declaration_source")
        if not ds_raw:
            problems.append("%s: no declaration_source -- scale and period must be "
                            "cited or analyst-confirmed, never inferred" % where)
            continue
        try:
            kind = DeclarationKind(ds_raw.get("kind"))
        except ValueError:
            problems.append("%s: declaration_source.kind %r is not one of %s"
                            % (where, ds_raw.get("kind"),
                               [k.value for k in DeclarationKind]))
            continue
        if kind is DeclarationKind.HEADER_CITATION and not ds_raw.get("source_ref_id"):
            problems.append("%s: header_citation needs a source_ref_id" % where)
        if kind is DeclarationKind.ANALYST_CONFIRMED and not ds_raw.get("confirmed_by"):
            problems.append("%s: analyst_confirmed needs confirmed_by" % where)

        lines: List[Line] = []
        for ln in p.get("lines") or []:
            code = ln.get("account_code")
            has_value = ln.get("value") is not None
            has_reason = bool(ln.get("not_reported_reason"))
            if has_value and has_reason:
                problems.append("%s %s: has both a value and a not_reported_reason"
                                % (where, code))
            if not has_value and not has_reason:
                problems.append("%s %s: has neither a value nor a not_reported_reason "
                                "-- an unreported account is not zero" % (where, code))
            lines.append(Line(
                account_code=code,
                value=float(ln["value"]) if has_value else None,
                source_ref_id=ln.get("source_ref_id"),
                not_reported_reason=ln.get("not_reported_reason"),
                extracted_quote=ln.get("extracted_quote"),
            ))

        try:
            periods.append(Period(
                period_start=p["period_start"], period_end=p["period_end"],
                period_type=PeriodType(p["period_type"]), basis=Basis(p["basis"]),
                audit_status=AuditStatus(p["audit_status"]),
                currency=p["currency"], scale=float(p["scale"]),
                declaration_source=DeclarationSource(
                    kind=kind, source_ref_id=ds_raw.get("source_ref_id"),
                    quote=ds_raw.get("quote"), confirmed_by=ds_raw.get("confirmed_by")),
                lines=tuple(lines)))
        except ValueError as exc:
            problems.append("%s: %s" % (where, exc))

    if not periods and not problems:
        problems.append("submission contains no periods")
    if problems:
        raise ContractError(problems)

    return ProposedSubmission(
        submission_id=raw["submission_id"], case_id=raw["case_id"],
        document_id=raw["document_id"], extraction_run_id=raw["extraction_run_id"],
        entity_ref=raw.get("entity_ref") or {}, periods=tuple(periods),
        payload_hash=payload_hash(raw))
