"""Rebuild an in-memory CaseLedger from the persisted rows.

The assessment orchestrator and the validation chain take a `CaseLedger`, which is
the right dependency: it is the type that enforces case scoping, and quote
verification needs the stored page text at a cited anchor. Rather than teach those
modules SQL, the rows are loaded back into the same structure the pipeline used
when the evidence was first written.

Loaded per call and never cached. A cached ledger would answer from a snapshot
taken before the last supersession, which is exactly the failure the
forward-only ledger design exists to prevent.
"""
from typing import Optional

from ledger import (
    DocPage, Document, EvidenceItem, EvidenceKind, LedgerStore, SourceRef,
    SourceTier,
)

from . import db, repo


def case_ledger(conn, case_id: str):
    """A CaseLedger holding this case's current evidence, pages and source refs."""
    store = LedgerStore()
    ledger = store.for_case(case_id)

    for row in repo.documents(conn, case_id):
        ledger.add_document(Document(
            row["id"], case_id, row["entity_id"], row["doc_type"],
            row["filename"], row["content_hash"]))

    for row in db.rows(conn, """
        SELECT p.* FROM doc_page p
        JOIN document d ON d.id = p.document_id
        WHERE d.case_id = ? ORDER BY p.document_id, p.page_no
    """, (case_id,)):
        ledger.add_page(DocPage(row["id"], row["document_id"], row["page_no"],
                                row["text"]))

    for row in db.rows(conn, "SELECT * FROM source_ref WHERE case_id = ?",
                       (case_id,)):
        ledger.add_source_ref(SourceRef(
            row["id"], case_id, row["kind"], document_id=row["document_id"],
            page_no=row["page_no"], section=row["section"], url=row["url"],
            publisher=row["publisher"], published_at=row["published_at"],
            accessed_at=row["accessed_at"]))

    # Current evidence only -- repo.evidence already excludes superseded rows, so
    # nothing here reads a row the ledger considers replaced.
    for row in repo.evidence(conn, case_id):
        ledger.add_evidence(EvidenceItem(
            row["id"], case_id, row["entity_id"], EvidenceKind(row["kind"]),
            row["claim_text"], row["verbatim_quote"], row["source_ref_id"],
            SourceTier(row["source_tier"]), row["doc_type"],
            observed_date=row["observed_date"], as_of_date=row["as_of_date"],
            admissible=bool(row["admissible"]),
            admissibility_reason=row["admissibility_reason"],
            extraction_run_id=row["extraction_run_id"]))
    return ledger
