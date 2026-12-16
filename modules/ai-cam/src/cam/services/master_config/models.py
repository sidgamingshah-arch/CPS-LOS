from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cam.common.db import Base, iso, new_id, utcnow

# path segment <-> internal master type
MTYPES = {"prompts": "prompt", "templates": "template", "doctypes": "doctype",
          "industries": "industry", "kpi-sets": "kpi_set", "codelists": "codelist",
          # Credit policy is a MASTER: bank-wide or per exposure country, changed
          # rarely, and binding on people other than the memo's author — which is
          # what maker-checker over a master is for. A 'generic' entry applies to
          # every proposal.
          #
          # Risk-acceptance criteria are NOT a master any more (ADR-0010). They
          # are negotiated per obligor, so they arrive as a party-attributed
          # UPLOAD and the deviation phase extracts them from that document. The
          # 'racs' master type is gone from here, which removes its whole
          # CRUD + lifecycle surface in one line.
          "policies": "policy",
          # Document validity (ADR-0041): how long a document of one TYPE stays
          # current, keyed by the doctype code. A type with no published rule
          # never expires. Flags, never blocks: read by the document service when
          # it lists a case's documents, and by the industry library's staleness.
          "validities": "validity"}

STATUSES = ("draft", "in_review", "published", "retired", "rejected")


class MasterItem(Base):
    """One configurable object (a prompt, a template, ...) identified by
    (master_type, key). All content lives in versions."""

    __tablename__ = "master_items"
    __table_args__ = (UniqueConstraint("mtype", "key", name="uq_master_item"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    mtype: Mapped[str] = mapped_column(String(16), index=True)
    key: Mapped[str] = mapped_column(String(80), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MasterVersion(Base):
    """FR-A03/A19: full version lifecycle with maker-checker approval.
    Rows are never edited after leaving draft; publish retires the predecessor."""

    __tablename__ = "master_versions"
    __table_args__ = (UniqueConstraint("item_id", "version_no", name="uq_master_version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    item_id: Mapped[str] = mapped_column(String(36), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    change_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    submitted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rejected_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Retiring the ITEM (not superseding it with a new version) is itself a
    # governed change, so it carries a proposer and a reason and waits for a
    # different approver — the same discipline as publishing. Recorded on the
    # published version because that is the thing being withdrawn.
    retire_requested_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retire_requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    retire_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # system-managed provenance, kept OUT of the validated business payload so it
    # never affects schema validation or export/import round-trips (e.g. the Opik
    # prompt-store reference {opik: {backend, name, commit}} stamped on publish).
    provenance: Mapped[dict] = mapped_column(JSON, default=dict)

    def meta(self) -> dict:
        return {
            "version_no": self.version_no, "status": self.status,
            "created_by": self.created_by, "created_at": iso(self.created_at),
            "submitted_by": self.submitted_by, "approved_by": self.approved_by,
            "approved_at": iso(self.approved_at), "rejected_reason": self.rejected_reason,
            "effective_from": iso(self.effective_from), "change_note": self.change_note,
            "provenance": self.provenance or {},
            # This version ARRIVED WITH THE SOFTWARE and nobody approved it
            # (ADR-0023). A caller that shows an approver must say that instead of
            # rendering the empty `approved_by` as a dash, which reads as a hole in
            # the maker-checker record rather than as the accurate statement that
            # there was no maker and no checker.
            "shipped_baseline": bool((self.provenance or {}).get("baseline")),
            # a retirement awaiting its second approver — the SPA shows this as a
            # pending governance action, the same way an in_review version is
            "retire_requested_by": self.retire_requested_by,
            "retire_requested_at": iso(self.retire_requested_at),
            "retire_reason": self.retire_reason,
        }

    def to_dict(self) -> dict:
        return {**self.meta(), "payload": self.payload}


class Setting(Base):
    """Small admin-managed operating parameters (e.g. auto-tag threshold)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)  # {"value": ...} wrapper for scalar safety
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


DEFAULT_SETTINGS: dict[str, object] = {
    "tagging_confidence_threshold": 0.55,
    # ai_first: LLM classifies, keyword scorer corroborates (disagreement flags
    # review). keyword_first: LLM only when keyword matching is weak/absent.
    # keyword_only: never call the model.
    "tagging_mode": "ai_first",
    # agentic generation pipeline (extraction/summarisation always run)
    "agents_materiality_enabled": True,
    "agents_consistency_enabled": True,
    # policy/RAC deviation agent: checks the drafted memo against the resolved
    # policy + RAC checklist and writes the deviations section (FR-D09)
    "agents_deviation_enabled": True,
    "agent_revision_limit": 1,
    # WHEN the consistency-check agent runs:
    #   per_section     -> once per section during its pipeline (sees only the
    #                      sibling sections already complete at that moment)
    #   post_generation -> once for the whole memo AFTER every section is drafted
    #                      (sees all sections together) and re-drafts ONLY the
    #                      sections it flags. Requires agents_consistency_enabled.
    "consistency_scope": "post_generation",
    # Active generation concurrency (number of sections drafted in parallel).
    # Runtime-tunable; clamped to the worker pool ceiling (CAM_WORKER_POOL_SIZE)
    # and applied without a restart.
    "worker_concurrency": 2,
    # Run-level admission queue: how many runs generate at once. Bursts beyond
    # this queue and start automatically (FIFO) as running runs finish.
    "max_concurrent_runs": 4,
    # Email the run's creator when generation finishes (in addition to the in-app
    # notification). Requires SMTP configured at deploy time (CAM_SMTP_*); with no
    # SMTP host the mailer logs the message instead of sending.
    "email_notifications": True,
    # external grounding connectors (client-provided, integrated). Off by
    # default so runs work exactly as before until an admin enables them; a
    # section only consults a connector when its prompt sets uses_external_context.
    "connectors_search_enabled": False,
    "connectors_news_enabled": False,
    # Documents from the internet (ADR-0042): ONE switch for every request the
    # retrieval service sends — GLEIF, the registry feeds, the searches that
    # find documents, robots.txt, terms, company and publisher pages and files
    # — and for keeping what it fetches in the industry library and filing it,
    # or the library's copies, into cases. Off on a new install and on an
    # upgrade alike, until a business admin turns it on. Independent of the two
    # connector switches above, which fetch no document.
    "internet_documents_enabled": False,
    # DELINKED. The central KPI framework used to be injected into a section's
    # prompt as {{industry_kpis}} — one generic prompt made sector-aware at
    # runtime. Sector metrics now live in the section's own industry-specific
    # prompt, which is where a credit-policy team can see and version them
    # together with the wording that uses them, so the injection is off.
    #
    # Everything behind it is retained: the KPI-set masters, their CSV import,
    # /api/masters/resolve/kpi-set, render_kpi_block and the {{industry_kpis}}
    # placeholder. Setting this True restores the old behaviour for any section
    # whose prompt still sets uses_industry_kpis.
    "kpi_injection_enabled": False,
    # The passage ranking (ADR-0049). A document that fits a call is sent whole
    # in every mode; the ranking only picks which pages of a longer one, read in
    # full in parts, are sent in full beside the reading's facts.
    #   off | keyword -> the built-in keyword (BM25) ranking, no index needed
    #   embedding     -> the built-in ranking merged with an embedding model's
    #                    (hybrid) where a real model is set up
    # It also decides whether the document service indexes an upload: off
    # indexes nothing, keyword the passages' text, embedding their vectors.
    "rag_mode": "off",
    "rag_enabled": False,  # legacy alias; True is read as "embedding"
    # Read by no run: passages are chosen by the built-in ranking now. Kept so
    # bundles, snapshots and saves that carry it keep working.
    "rag_top_k": 6,
    # Long documents. A document that fits in one model call is sent whole; a
    # longer one is read in full, in parts of this many characters, before the
    # memo is drafted.
    "grounding_budget_chars": 200_000,
    # The most facts one model call is given.
    "grounding_max_facts": 120,
    # The most facts the reading pass's first call on a part takes for one
    # section; a section with more is read again alone.
    "reading_facts_per_section": 12,
    # A document already read in an earlier run, with the same text, the same
    # parts, the same section subjects, the same model and the same reading
    # prompt, is not read again: that reading is reused.
    "reading_reuse_enabled": True,
    # The portfolio peer comparison (ADR-0050): each Financial Analysis block is
    # set beside the latest audited figures of other borrowers with a signed memo
    # in its industry, or its sector when the industry has too few. On by the
    # owner's decision (D-22); a business admin turns it off when a memo must not
    # print other borrowers' names and signed figures, and the change is
    # recorded. Read once, when a run is created.
    "peer_benchmark_enabled": True,
}
