from __future__ import annotations

from datetime import datetime

from sqlalchemy import (Boolean, DateTime, Float, ForeignKey, Integer, JSON,
                        String, Text)
from sqlalchemy.orm import Mapped, mapped_column, relationship
# Case has a business column literally named ``relationship`` (etb/ntb), which
# shadows the ORM helper inside that class body — hence this alias.
orm_relationship = relationship

from cam.common.db import Base, iso, new_id, utcnow


class Case(Base):
    """The transaction: the container everything hangs off — borrowers,
    documents, runs, CAMs (FR-C01). Own-scoped for analysts via ``created_by``.

    ``borrower_name`` stays the PRIMARY borrower's name (every downstream
    consumer — run snapshots, CAM titles, the {{borrower_name}} placeholder —
    reads it), while a group proposal additionally carries one Borrower row per
    entity so documents can be attributed to the borrower they belong to.
    """

    __tablename__ = "cases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    borrower_name: Mapped[str] = mapped_column(String(256))  # primary borrower
    segment: Mapped[str] = mapped_column(String(32))
    relationship: Mapped[str] = mapped_column(String(16))
    # WHAT KIND OF APPLICATION this is — the `review_type` code list, which the
    # product has always shipped ("Nature of the credit application (drives the
    # format's conditional guidance)") and nothing used.
    #
    # `{{case_type}}` was bound to the coverage SEGMENT at all three runtime
    # sites, and the segment codelist admits only corporate/institutional/
    # privileged — so four shipped prompts branching on "annual review",
    # "renewal" or "NTB" were interrogating a value that can never contain any
    # of them. On an ETB annual review, the commonest wholesale credit file
    # there is, Section 12 Credit Structure could print "NA — not an annual
    # review" in place of the pari passu ranking the format requires.
    review_type: Mapped[str] = mapped_column(String(32), default="")
    industry_code: Mapped[str] = mapped_column(String(64))
    # WHERE THE TRANSACTION IS EXPOSED. One input, held as a list because a
    # transaction can carry country risk in more than one place, capped at
    # MAX_EXPOSURE_COUNTRIES — beyond a handful this is a portfolio breakdown, not
    # a memo input, and an uncapped list would reach the prompt as noise.
    # WHERE THE TRANSACTION IS EXPOSED, primary first. The only country field
    # there is: no separate primary, entered or derived. The first entry is the
    # primary because the analyst put it first, and it is what keys the country
    # credit policy.
    exposure_countries: Mapped[list] = mapped_column(JSON, default=list)
    group_proposal: Mapped[bool] = mapped_column(Boolean, default=False)
    products: Mapped[list] = mapped_column(JSON, default=list)  # product codes
    # Structure and third-party support. These are credit facts, not metadata:
    # they change which documents the file needs, what the memo must assess and
    # which policy checks apply, so they are captured at intake and snapshotted
    # onto every run rather than left to be inferred from the documents.
    structured_transaction: Mapped[bool] = mapped_column(Boolean, default=False)
    has_guarantor: Mapped[bool] = mapped_column(Boolean, default=False)
    has_insurance: Mapped[bool] = mapped_column(Boolean, default=False)
    # The DECLARED number of support parties is kept alongside the names because
    # the two legitimately differ at intake — an analyst may know there are three
    # guarantors and be able to name two. Storing only the names would lose that,
    # and storing only a count would lose who they are; the difference is reported
    # as a gap rather than reconciled silently.
    guarantor_count: Mapped[int] = mapped_column(Integer, default=0)
    insurer_count: Mapped[int] = mapped_column(Integer, default=0)
    # repayment relies wholly on a guarantor or insurer rather than on the
    # obligor's own cash flow — which changes what the memo is even testing
    repayment_support_dependent: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|generating|drafted|finalised
    # LEGAL / LITIGATION HOLD. Retention swept on row age and nothing else, so a
    # signed memo on a file under dispute was destroyed on its seventh birthday
    # and the only lever was switching retention off for the entire bank. Every
    # sweep in every service honours this, and the other two services read it
    # from here so there is one place a hold lives.
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    legal_hold_reason: Mapped[str] = mapped_column(Text, default="")
    legal_hold_by: Mapped[str] = mapped_column(String(64), default="")
    legal_hold_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    parties: Mapped[list["Party"]] = orm_relationship(
        "Party", back_populates="case", cascade="all, delete-orphan",
        order_by="Party.created_at", lazy="selectin")

    def parties_of(self, kind: str) -> list["Party"]:
        # a row written before ``kind`` existed is a borrower
        return [p for p in self.parties if (p.kind or PARTY_BORROWER) == kind]

    @property
    def borrowers(self) -> list["Party"]:
        return self.parties_of(PARTY_BORROWER)

    def to_dict(self) -> dict:
        return {"id": self.id, "borrower_name": self.borrower_name,
                "segment": self.segment, "relationship": self.relationship,
                "review_type": self.review_type or "",
                "industry_code": self.industry_code,
                "exposure_countries": list(self.exposure_countries or []),
                "group_proposal": bool(self.group_proposal),
                "products": list(self.products or []),
                "structured_transaction": bool(self.structured_transaction),
                "has_guarantor": bool(self.has_guarantor),
                "has_insurance": bool(self.has_insurance),
                "guarantor_count": int(self.guarantor_count or 0),
                "insurer_count": int(self.insurer_count or 0),
                # derived from the party rows, so there is one place a name lives
                "guarantors": [p.name for p in self.parties_of(PARTY_GUARANTOR)],
                "insurers": [p.name for p in self.parties_of(PARTY_INSURER)],
                "repayment_support_dependent": bool(self.repayment_support_dependent),
                "status": self.status,
                "legal_hold": bool(self.legal_hold),
                "legal_hold_reason": self.legal_hold_reason or "",
                "legal_hold_by": self.legal_hold_by or "",
                "legal_hold_at": iso(self.legal_hold_at) if self.legal_hold_at else None,
                "created_by": self.created_by, "created_at": iso(self.created_at),
                "borrowers": [b.to_dict() for b in self.borrowers],
                "parties": [p.to_dict() for p in self.parties]}


# The named entities of a transaction. Documents are attributed to one of these,
# and analysis is written about them, so a guarantor's audited accounts are never
# read as though they were the obligor's.
PARTY_BORROWER = "borrower"
PARTY_GUARANTOR = "guarantor"
PARTY_INSURER = "insurer"
PARTY_KINDS = (PARTY_BORROWER, PARTY_GUARANTOR, PARTY_INSURER)


class Party(Base):
    """One named entity of a transaction: a borrowing obligor, a guarantor or a
    credit insurer / ECA.

    Every uploaded document may be attributed to the party it belongs to, which
    is what keeps a guarantor's financials out of the obligor's analysis. The
    table is still called ``borrowers`` because it began as borrowers-only and
    the platform's schema changes are additive; ``kind`` is what distinguishes
    them, and an existing row with no kind is a borrower.
    """

    __tablename__ = "borrowers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(String(36), ForeignKey("cases.id"), index=True)
    name: Mapped[str] = mapped_column(String(256))
    kind: Mapped[str] = mapped_column(String(16), default=PARTY_BORROWER, index=True)
    # only meaningful for a borrower: the obligor the memo is titled after
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    # WHAT THIS PARTY DOES, which is not always what the transaction does. A
    # steel obligor may be guaranteed by a bank and insured by an ECA; assessing
    # all three under the steel framework measures a bank on metal spread. Blank
    # means "not stated", and the transaction's own industry stands in — which is
    # exactly the behaviour before this column existed.
    industry_code: Mapped[str] = mapped_column(String(64), default="")
    # THE BANK'S OWN IDENTIFIER for this customer (its CIF or customer number),
    # optional. Names drift between memos ("Alpha Trading LLC", "Alpha Trading
    # L.L.C."); this does not. The portfolio peer comparison (ADR-0050) tells
    # one borrower from another by it where both carry one, so a borrower is not
    # its own peer and is not listed twice. Blank means not given.
    customer_ref: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    case: Mapped["Case"] = relationship("Case", back_populates="parties")

    def to_dict(self) -> dict:
        return {"id": self.id, "case_id": self.case_id, "name": self.name,
                "kind": self.kind or PARTY_BORROWER,
                "is_primary": bool(self.is_primary),
                "industry_code": self.industry_code or "",
                "customer_ref": self.customer_ref or "",
                "created_at": iso(self.created_at)}


class Document(Base):
    """Intake record. Binary content and text extracts live in blob storage
    (``.data/blobs`` / ``.data/extracts``), never in the DB (NFR-03).
    Quarantined uploads keep the record (so the user sees the reason) but
    their content is never stored."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    filename: Mapped[str] = mapped_column(String(512))
    content_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="ready")  # quarantined|ready|no_text
    quarantine_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(String(16), default="upload")  # upload|chat|repository|retrieved
    duplicate_of: Mapped[str | None] = mapped_column(String(36), nullable=True)
    extraction: Mapped[str] = mapped_column(String(16), default="unsupported")  # ok|empty|unsupported|ocr
    # WHERE IN THIS FILE the extracted text came from: one entry per page,
    # ``[{"n": 1, "label": "", "char_start": 0}, ...]``, the offsets indexing the
    # stored extract. It is what lets a drafted section cite "pp. 4-7" instead of
    # naming the document and stopping there. NULL or [] when the format has no
    # pages at all (docx, csv, txt) — the locator then says "whole document",
    # because a page number this file does not have is worse than none.
    page_map: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # What the stored extract records about itself (D-19): its length, the
    # sha256 of its text (a reading of the document is tied to it), every cut
    # made at intake (`{"kind": "chars" | "rows" | "rows_old" |
    # "formulas_uncomputed" | "decode", ...}`), the PDF pages that gave no
    # usable text (`{"page", "reason"}`), and why a file holds no text. NULL on
    # a row stored before these existed: the case listing fills them in once.
    text_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extract_cuts: Mapped[list | None] = mapped_column(JSON, nullable=True)
    empty_pages: Mapped[list | None] = mapped_column(JSON, nullable=True)
    extract_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    no_text_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # which PARTY of the transaction this document belongs to — an obligor, a
    # guarantor or an insurer; NULL = the transaction as a whole. The column
    # keeps its original name because schema changes here are additive only.
    party_id: Mapped[str | None] = mapped_column("borrower_id", String(36),
                                                 nullable=True, index=True)
    # Whether `party_id` was INFERRED from the text (party scoring) rather than
    # chosen by the analyst. An inferred party is taken back when the analyst
    # tags the document an industry report, which belongs to no party; a
    # chosen one is the analyst's word and stays. NULL on a row written before
    # this column existed: read as chosen, so nothing is taken back unasked.
    party_inferred: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    uploaded_by: Mapped[str] = mapped_column(String(64), index=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    tags: Mapped[list["DocumentTag"]] = relationship(
        "DocumentTag", back_populates="document", cascade="all, delete-orphan",
        order_by="DocumentTag.created_at", lazy="selectin")
    # The document's passages in the passage index, which the hybrid ranking
    # reads (ADR-0049). Lazy 'select' (NOT selectin) so listing documents
    # never eager-loads the potentially large embedding vectors; cascade so
    # deleting a document removes its chunks.
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        "DocumentChunk", back_populates="document", cascade="all, delete-orphan")

    def to_dict(self) -> dict:
        return {"id": self.id, "case_id": self.case_id, "party_id": self.party_id,
                "filename": self.filename,
                "content_type": self.content_type, "size_bytes": self.size_bytes,
                "sha256": self.sha256, "status": self.status,
                "quarantine_reason": self.quarantine_reason, "origin": self.origin,
                "duplicate_of": self.duplicate_of, "extraction": self.extraction,
                # always a list on the wire: None and [] both mean "no pages",
                # and no consumer should have to tell them apart
                "page_map": list(self.page_map or []),
                "text_chars": self.text_chars,
                "extract_cuts": list(self.extract_cuts or []),
                "empty_pages": list(self.empty_pages or []),
                "extract_sha256": self.extract_sha256,
                "no_text_reason": self.no_text_reason,
                "uploaded_by": self.uploaded_by, "uploaded_at": iso(self.uploaded_at),
                "tags": [t.to_dict() for t in self.tags]}


class DocumentTag(Base):
    """Doc-type assignment: auto (tagging service, carries confidence and a
    needs_review flag) or user (always confirmed)."""

    __tablename__ = "document_tags"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id"), index=True)
    doctype_code: Mapped[str] = mapped_column(String(64), index=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(8), default="user")  # auto|user
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    period_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    seq_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_range: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    document: Mapped["Document"] = relationship("Document", back_populates="tags")

    def to_dict(self) -> dict:
        return {"id": self.id, "doctype_code": self.doctype_code,
                "confidence": self.confidence, "source": self.source,
                "needs_review": self.needs_review, "period_label": self.period_label,
                "seq_order": self.seq_order, "page_range": self.page_range}


class DocumentChunk(Base):
    """A passage of a document's extracted text plus its embedding vector, for
    the hybrid ranking, which only picks which pages of a long document are
    sent in full (ADR-0049). The vector is stored as a JSON list
    of floats — portable across SQLite (dev) and PostgreSQL (prod), no pgvector
    dependency; similarity is a bounded in-Python cosine scan (see retrieval.py).
    Embeddings can be large, so this is never eager-loaded (see Document.chunks).
    """

    __tablename__ = "document_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    char_start: Mapped[int] = mapped_column(Integer, default=0)
    char_end: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    # list[float] for embedding mode; NULL for keyword mode (lexical, no vector)
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)
    dim: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    document: Mapped["Document"] = relationship("Document", back_populates="chunks")
