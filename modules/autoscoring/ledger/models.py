"""Evidence ledger types.

The ledger is append-only. Corrections supersede; they never update. An assessment
cites evidence_item ids, so citation verification is a lookup plus a string match
rather than a judgement call, and cross-parameter contradiction detection is a query.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Sequence


class EvidenceKind(str, Enum):
    FACT = "fact"
    FIGURE = "figure"
    EVENT = "event"
    REPRESENTATION = "representation"   # management says
    OPINION = "opinion"                 # analyst or third party judges


class SourceTier(int, Enum):
    REGULATORY = 1      # filing, exchange, court, registry
    AUDITED = 2         # audited accounts, official company disclosure
    REPUTABLE = 3       # recognised news or industry publication
    GENERAL = 4         # directory, aggregator -- lead generation only
    UNVERIFIED = 5      # anonymous or social -- excluded by default


@dataclass(frozen=True)
class Document:
    id: str
    case_id: str
    entity_id: str
    doc_type: str
    filename: str
    content_hash: str
    reporting_date: Optional[str] = None
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    consolidation: Optional[str] = None
    status: str = "active"


@dataclass(frozen=True)
class DocPage:
    id: str
    document_id: str
    page_no: int
    text: str


@dataclass(frozen=True)
class SourceRef:
    id: str
    case_id: str
    kind: str                     # doc | web
    document_id: Optional[str] = None
    page_no: Optional[int] = None
    section: Optional[str] = None
    url: Optional[str] = None
    publisher: Optional[str] = None
    published_at: Optional[str] = None
    accessed_at: Optional[str] = None


@dataclass(frozen=True)
class EvidenceItem:
    id: str
    case_id: str
    entity_id: str
    kind: EvidenceKind
    claim_text: str
    verbatim_quote: str
    source_ref_id: str
    source_tier: SourceTier
    doc_type: str
    observed_date: Optional[str] = None   # when published / reported
    as_of_date: Optional[str] = None      # what period the fact describes
    admissible: bool = True
    admissibility_reason: str = ""
    extraction_run_id: str = ""
    superseded_by: Optional[str] = None
