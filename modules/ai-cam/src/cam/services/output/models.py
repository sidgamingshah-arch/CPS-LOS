"""Output/editor service models: CAM documents, per-section version history,
AI suggestions (human-in-the-loop) and the CAM chat transcript.

SQLite + PostgreSQL compatible column types only (NFR-03).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cam.common.db import Base, iso, new_id, utcnow


class Cam(Base):
    """One generated CAM document per completed run (FR-E01)."""

    __tablename__ = "cams"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    run_id: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(256))
    template_key: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | final
    # WHAT WROTE THIS DOCUMENT, carried at hand-off rather than looked up. An
    # export must name its model, and it must be able to do so without the
    # orchestration service being reachable — a memo is read and signed long after
    # the run that produced it. Empty on a CAM created before the column existed.
    model_identity: Mapped[str] = mapped_column(String(128), default="")
    # THE DEAL'S OWN FACTS, as the run resolved them. The bank's standing rules
    # reference {{presentation_currency}}, {{exchange_rates}}, {{guarantors}},
    # {{insurers}} and {{repayment_support_dependent}}; generation substitutes them
    # from the run, and the conversational assistant runs days later in THIS
    # service, which knows the memo and not the run. Snapshotted so the assistant
    # resolves the same rules against the same values — and so the memo stays
    # explicable after the run's resolution is purged by retention (ADR-0022).
    placeholders: Mapped[dict] = mapped_column(JSON, default=dict)
    # What the sign-off sweep found (ADR-0024): every section whose text no
    # deterministic check had seen, re-verified at the moment the memo was signed.
    # Stored rather than only returned — "was this checked when it was signed, and
    # what did it find" is asked of a signed memo long after the response that
    # carried the answer is gone.
    verification: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(64), index=True)  # analyst who ran generation
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finalised_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    finalised_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # THE MEMO THIS ONE REPLACES. Every run titles its CAM `f"CAM — {borrower}"`,
    # so two drafts of one memo were byte-identical on the case page, and after a
    # correction re-run two rows were both chipped `final` with nothing to tell
    # them apart — no date, no run link, and an export filename of `CAM_<8 hex>`.
    # "Which memo did committee approve" was unanswerable.
    #
    # The memo is still immutable once signed (`output/main.py` refuses every
    # edit path and there is no reopen, which is right). What was missing is the
    # RECORD that a later one replaced it.
    supersedes: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # THE KNOWLEDGE-BASE BLOCK the memo was drafted with (ADR-0048), handed over
    # with it, so the memo's chat sends the same block as its drafting calls did
    # (D-15) without asking orchestration. NULL on a memo drafted without one,
    # or before the column existed. Never in `to_dict`: no memo response grows.
    knowledge_block: Mapped[str | None] = mapped_column(Text, nullable=True)
    # WHICH VERSION of the template drafted it (CPS Theme A6), handed over with
    # the memo so the export's provenance line can print it without asking
    # orchestration. NULL on a memo created before the column existed, and the
    # export then says the version was not recorded rather than inventing one.
    template_version: Mapped[int | None] = mapped_column(Integer, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "case_id": self.case_id, "run_id": self.run_id,
            "title": self.title, "template_key": self.template_key, "status": self.status,
            "template_version": self.template_version,
            "model_identity": self.model_identity or "",
            "created_by": self.created_by, "created_at": iso(self.created_at),
            "finalised_by": self.finalised_by, "finalised_at": iso(self.finalised_at),
            "supersedes": self.supersedes,
            "verification": self.verification or {},
        }


class CamSection(Base):
    """A section slot within a CAM; content lives in SectionVersion rows.

    Three codes are the pipeline's own and are rendered and exported but never
    editable: ``_gaps``, the data-gap trailer (FR-D05); ``_deviations``, the
    policy & RAC annexure; and ``_sources``, which names the documents each
    drafted section rests on and where in each of them.
    """

    __tablename__ = "cam_sections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    cam_id: Mapped[str] = mapped_column(String(36), index=True)
    section_code: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(256))
    order_no: Mapped[int] = mapped_column(Integer, default=0)
    # structural grouping label from the template (e.g. "PART I: ..."); the
    # exporters print it once above the first section that carries it
    part: Mapped[str] = mapped_column(String(256), default="")
    fixed_format: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version_no: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self, content: str | None = None,
                head: "SectionVersion | None" = None) -> dict:
        """The section, and optionally WHO the text on it came from.

        The head version's authorship travels with the section because the caller
        that renders the memo has already loaded that version to get its content —
        and without it, "which sections did a person rewrite" costs one request per
        section to answer.
        """
        return {
            "id": self.id, "section_code": self.section_code, "name": self.name,
            "order": self.order_no, "part": self.part or "",
            "fixed_format": self.fixed_format,
            "current_version_no": self.current_version_no,
            "content": content, "updated_at": iso(self.updated_at),
            # generated | manual | chat_suggestion | regeneration — whether the
            # text a committee will read was written by the model or by a person
            "head_source": head.source if head else "",
            "head_by": head.created_by if head else "",
            "head_name": (head.name or "") if head else "",
        }


class SectionVersion(Base):
    """Version history per section (FR-E03), and an analyst's way back.

    ONE mutation is ever applied: while an editing SESSION is open, autosave
    overwrites the content of that session's own unnamed manual head version
    instead of minting a row per keystroke-save. Everything else appends.

    A session is bounded, and that boundary is the whole point. It used to be
    unbounded — the head stayed writable for as long as it was the same author's
    unnamed manual version, so an analyst who edited on Monday and came back on
    Tuesday overwrote Monday's text in the same row, and Monday was gone. Whether
    a version survives is not a detail of coalescing: it decides whether "refer
    back to what it said before" is a thing the product can do at all.

    Hence `updated_at`: `created_at` is when the session STARTED and never moves,
    `updated_at` is its last write. The pair is the session's span, which is what
    the history drawer shows, and the gap between `updated_at` and now is what
    closes the session.
    """

    __tablename__ = "section_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    section_id: Mapped[str] = mapped_column(String(36), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text, default="")
    name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # generated | manual | chat_suggestion | regeneration
    source: Mapped[str] = mapped_column(String(24), default="manual")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # last write to THIS version — moves only while its editing session is open.
    # Nullable because rows written before the column existed have no session
    # span to report; the reader falls back to created_at.
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    base_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # WHICH CLIENT wrote it. The editing session was keyed on the author, and the
    # extend branch does not advance `current_version_no` — so one analyst with
    # the same section open in two tabs passed the optimistic-lock check in both,
    # and the later save silently overwrote the earlier paragraph with no
    # conflict and no version. ADR-0021 closed this in the TIME dimension; this
    # is the writer dimension. Empty on a row written before the column existed,
    # which then behaves exactly as it did.
    created_by_client: Mapped[str] = mapped_column(String(64), default="")
    # For a version created by ACCEPTING a proposal: what the deterministic checks
    # said about the text at the moment it entered the memo (ADR-0024). Empty on a
    # manually typed version — autosave fires 1.2s after a keystroke and a gateway
    # hop per save would be absurd — and on a generated one, whose verdicts live
    # on the run's job where the pipeline recorded them.
    verification: Mapped[dict] = mapped_column(JSON, default=dict)
    # WHY a person wrote this version (CPS Theme A3): the reason a caller gives
    # with a manual edit. CPS requires one on every edit it makes on a person's
    # behalf, so the redline it shows can say why each change was made. Empty on
    # a generated version and on an edit made without a reason (the module's own
    # editor does not ask for one).
    reason: Mapped[str] = mapped_column(Text, default="")

    def to_dict(self) -> dict:
        """Contract ``SectionVersion`` meta shape (no content)."""
        return {
            "section_id": self.section_id, "version_no": self.version_no,
            "name": self.name, "source": self.source,
            "created_by": self.created_by, "created_at": iso(self.created_at),
            # equal to created_at for a version written in one go, later for one
            # typed over an editing session — the drawer reads the pair as a span
            "updated_at": iso(self.updated_at or self.created_at),
            "verification": self.verification or {},
            "reason": self.reason or "",
        }


class Suggestion(Base):
    """AI-proposed revision (FR-E06): NEVER touches the document except via
    the explicit accept endpoint — human-in-the-loop discipline.

    A suggestion is a revision OF A PARTICULAR TEXT, and `base_version_no` records
    which. Without it, accepting was a blind overwrite: an analyst who asked for a
    proposal, then improved the section by hand while thinking about it, then
    accepted, lost their own edit — the stored content is the model's revision of
    the text as it stood BEFORE the edit, and the diff a reviewer approved was
    computed against a version that no longer exists. `edit_section` has refused a
    stale base since FR-E09; this path had no equivalent.
    """

    __tablename__ = "suggestions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    cam_id: Mapped[str] = mapped_column(String(36), index=True)
    section_id: Mapped[str] = mapped_column(String(36), index=True)
    chat_message_id: Mapped[str] = mapped_column(String(36), default="")
    instruction: Mapped[str] = mapped_column(Text, default="")
    proposed_content: Mapped[str] = mapped_column(Text, default="")
    diff: Mapped[str] = mapped_column(Text, default="")
    # the section version this was proposed against. Nullable: rows written before
    # the column exists cannot say, and are accepted rather than stranded
    # unacceptable — but every new row states it.
    base_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # WHAT GOVERNED THIS PROPOSAL. The point of publishing a prompt under
    # maker-checker is being able to say afterwards which version was in force, and
    # a suggestion that carries none cannot answer it. NULL on
    # `standing_rules_version` means the assistant ran on the built-in house rules
    # because master-config was unreachable — a real state, and one a reviewer
    # must be able to tell from "the bank's rules applied" (ADR-0022).
    model_identity: Mapped[str] = mapped_column(String(128), default="")
    standing_rules_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    copilot_rules_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # What the DETERMINISTIC checks say about this proposal (ADR-0024): the
    # section's structural contract re-verified against the proposed text, and the
    # figures the proposal introduces that match no extracted fact. Computed when
    # the proposal is made, so the card can show it BEFORE the analyst accepts —
    # a verdict recorded only afterwards is archaeology, not a control.
    verification: Mapped[dict] = mapped_column(JSON, default=dict)
    # The revision as BLOCKS of the memo, each saying what happened to it
    # (ADR-0028): changed / added / removed, with the exact table cells that
    # differ and the word runs that moved. Snapshotted beside `diff` and for the
    # same reason — both describe this proposal against `base_version_no`, and
    # the section moves on. Empty on rows written before it existed, which the
    # reader falls back to the unified diff for rather than being stranded.
    block_review: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending|accepted|rejected
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "cam_id": self.cam_id, "section_id": self.section_id,
            "status": self.status, "instruction": self.instruction,
            "proposed_content": self.proposed_content, "diff": self.diff,
            # the structured, block-level form a reviewer actually reads
            # (ADR-0028); `diff` remains for the line-exact view and for a row
            # written before this existed
            "block_review": self.block_review or [],
            "created_at": iso(self.created_at), "decided_by": self.decided_by,
            "decided_at": iso(self.decided_at), "reject_reason": self.reject_reason,
            # published so a reader can see the proposal is STALE before clicking
            # accept, rather than discovering it in a 409
            "base_version_no": self.base_version_no,
            "model_identity": self.model_identity or "",
            "standing_rules_version": self.standing_rules_version,
            "copilot_rules_version": self.copilot_rules_version,
            # ...and so a reader can see what the revision would BREAK before
            # clicking accept, rather than discovering it in a 422 or, worse, not
            # at all (ADR-0024)
            "verification": self.verification or {},
        }


class ChatMessage(Base):
    """CAM conversation transcript (FR-E05): document-level advisory chat and
    section-level revision chat that yields Suggestions."""

    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    cam_id: Mapped[str] = mapped_column(String(36), index=True)
    scope: Mapped[str] = mapped_column(String(16), default="document")  # document | section
    section_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    attached_document_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "cam_id": self.cam_id, "scope": self.scope,
            "section_id": self.section_id, "role": self.role, "content": self.content,
            "attached_document_ids": list(self.attached_document_ids or []),
            "created_at": iso(self.created_at),
        }


class HouseTemplate(Base):
    """The bank's OWN CAM template (.docx), uploaded once and used by every export.

    The bytes live in the row rather than in a blob store. A template is one file
    of a few hundred kilobytes, changed rarely and read on every export, so keeping
    it with its own metadata makes the upload atomic, keeps the hash and the content
    provably the same object, and works identically on SQLite and PostgreSQL. That
    reasoning does NOT extend to a transaction's documents, which are many, large,
    and already have a blob store.

    Replacement is by supersession, never by overwrite: the previous row stays with
    `active=False`. A memo exported last quarter was produced by a particular
    template, and an auditor asking which one must be able to be told — the export
    event records the sha256, and this is where that hash resolves to a file.
    """

    __tablename__ = "house_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # which CAM template master this house document renders. '' serves every one,
    # which is the single-format case the bank actually runs today.
    template_key: Mapped[str] = mapped_column(String(128), default="", index=True)
    filename: Mapped[str] = mapped_column(String(256))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    # the headings found at upload, so the workbench can show what the template
    # offers without re-parsing a binary on every page load
    headings: Mapped[list] = mapped_column(JSON, default=list)
    # section_code -> the heading that anchors it, resolved ONCE at upload and
    # consulted at every export (ADR-0032). Text matching where that was enough;
    # a model choosing from THIS template's own headings where it was not; an
    # administrator's correction over either. An empty string is a deliberate
    # "append this section" and is honoured as an answer, not re-guessed.
    #
    # Stored on the template row rather than recomputed per export, which is
    # what keeps `house.py`'s claim true: no model is consulted during an
    # export, so two exports of one finalised memo cannot place content
    # differently.
    mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    # How each entry was arrived at, plus the identity of the model that
    # proposed any of it. The provenance is the review surface: a mapping an
    # administrator cannot see the source of is one nobody can check.
    mapping_meta: Mapped[dict] = mapped_column(JSON, default=dict)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    uploaded_by: Mapped[str] = mapped_column(String(64))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        """Metadata only — never the bytes. A JSON response carrying a base64
        .docx is a response nobody wants and a log nobody can read."""
        return {
            "id": self.id, "template_key": self.template_key or "",
            "filename": self.filename, "sha256": self.sha256,
            "size_bytes": self.size_bytes, "headings": self.headings or [],
            "active": bool(self.active), "uploaded_by": self.uploaded_by,
            "uploaded_at": iso(self.uploaded_at),
            "mapping": dict(self.mapping or {}),
            "mapping_meta": dict(self.mapping_meta or {}),
        }


class PeerCapture(Base):
    """Whether a signed memo's Financial Analysis has been read for portfolio peers
    (ADR-0050), one row per memo.

    `captured` holds rows; `skipped` is final, because a signed memo never changes;
    `failed` means a lookup it needed was down, and it is read again later. The
    row exists so a memo is read once, not once per run that asks for peers."""

    __tablename__ = "peer_captures"

    cam_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))  # captured | skipped | failed
    reason: Mapped[str] = mapped_column(String(128), default="")
    rows: Mapped[int] = mapped_column(Integer, default=0)
    # [{party_name, reason}] for each obligor's block that gave no figures
    skipped: Mapped[list] = mapped_column(JSON, default=list)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PeerFigure(Base):
    """One obligor's latest audited figures, as signed in one memo (ADR-0050).

    The owner's decisions make these named and readable by everyone who reads a
    memo they appear in. They are read only by orchestration, through a
    service-only route, and go when their memo goes (retention)."""

    __tablename__ = "peer_figures"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    cam_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    party_name: Mapped[str] = mapped_column(String(256))
    party_key: Mapped[str] = mapped_column(String(256), index=True)
    party_kind: Mapped[str] = mapped_column(String(16), default="borrower")
    # the bank's customer identifier of the party, where the case gave one: what
    # tells one borrower from another before its name does (ADR-0050)
    customer_ref: Mapped[str] = mapped_column(String(64), default="", index=True)
    industry_code: Mapped[str] = mapped_column(String(64), default="", index=True)
    sector_code: Mapped[str] = mapped_column(String(64), default="", index=True)
    basis: Mapped[str] = mapped_column(String(16), default="")
    column_label: Mapped[str] = mapped_column(String(128), default="")
    fiscal_year: Mapped[int] = mapped_column(Integer)
    # the month the financial year ends in, and whether a source `stated` it or it
    # is `assumed` to be December; and the currency the table's amounts are in
    year_end_month: Mapped[int] = mapped_column(Integer, default=12)
    year_end_basis: Mapped[str] = mapped_column(String(16), default="assumed")
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    # {measure: "decimal as text"}, exact as read: see cam.common.peers.METRICS
    figures: Mapped[dict] = mapped_column(JSON, default=dict)
    # when the memo was signed, for "the latest signed memo per borrower"
    signed_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        return {"cam_id": self.cam_id, "case_id": self.case_id,
                "party_name": self.party_name, "party_key": self.party_key,
                "party_kind": self.party_kind, "customer_ref": self.customer_ref or "",
                "industry_code": self.industry_code,
                "sector_code": self.sector_code, "basis": self.basis,
                "column": self.column_label, "fiscal_year": self.fiscal_year,
                "year_end_month": int(self.year_end_month or 12),
                "year_end_basis": self.year_end_basis or "assumed",
                "currency": self.currency or "USD",
                "figures": dict(self.figures or {}), "signed_at": iso(self.signed_at)}
