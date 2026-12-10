"""Reading a case's financial statements off the document it already holds.

THE GAP THIS FILLS, and it is the reason the financial parameters never
scored. Six of the SME model's parameters are `numeric_derived` -- past
operating margin, interest coverage, ROCE, total debt to tangible net worth,
NCA to total debt and tangible net worth. The engine computes those from
CONFIRMED FINANCIALS, not from evidence and not from the model. Between them
they need nine accounts: EBITDA, EBIT, REVENUE, INTEREST_EXPENSE,
DEPRECIATION, PROFIT_AFTER_TAX, TOTAL_DEBT, TOTAL_EQUITY and
TANGIBLE_NET_WORTH.

There were two ways for a case to acquire those, and neither was reachable:
`--seed` wrote a submission straight into the database, and
`financials/correct` SUPERSEDES an existing one. The front end called only
the second. `financials/extraction.py` had the prompt, the schema and a
`ScriptedExtractor` used by `scripts/demo.py`, and no live extractor. So
every case opened through New assessment had no financials, no way to get
any, and six parameters that came back `insufficient_evidence` with the
rationale "resolved from confirmed financials" -- accurate and useless, since
there were none.

WHAT THIS DOES NOT DO IS CONFIRM. It proposes, and stops. The proposal runs
through the contract and the twelve ingest gates so the person reviewing it
sees exactly what the submission will be judged by, and the figures reach the
engine only when an analyst posts them. That is not ceremony: these are the
most consequential numbers in a rating, the extractor is a language model
mapping line items to a chart of accounts, and a mis-mapped TOTAL_DEBT moves
the grade without failing any check that exists. The prompt forbids
arithmetic, the contract refuses an uncited scale, and a person confirms.
"""
from typing import Any, Dict, List, Mapping, Optional

from financials.extraction import (
    ExtractionFailed, LlmExtractor, MAX_STATEMENT_PAGES, statement_pages,
)

from . import db, intake_service, repo, service
from .service import NotFound, ServiceError, new_id


def _pages(conn, case_id: str, document_id: Optional[str]) -> List[dict]:
    """Document pages with the source_ref each one is cited through.

    A page with no source_ref is excluded rather than sent: gate 4 checks
    every citation against the case's known source_refs, so a figure read off
    such a page would be extracted, cited, and then rejected -- spending a
    call to produce a finding about our own ingest.
    """
    sql = """
        SELECT p.document_id, p.page_no, p.text, s.id AS source_ref_id,
               d.doc_type, d.filename
          FROM doc_page p
          JOIN document d ON d.id = p.document_id
          JOIN source_ref s
                ON s.document_id = p.document_id AND s.page_no = p.page_no
         WHERE d.case_id = ? AND d.status = 'active'
    """
    args: List[Any] = [case_id]
    if document_id:
        sql += " AND d.id = ?"
        args.append(document_id)
    return db.rows(conn, sql + " ORDER BY p.document_id, p.page_no", tuple(args))


def propose(conn, case_id: str, actor: str, now: str, client=None,
            document_id: Optional[str] = None) -> dict:
    """Read the statements and return a submission for an analyst to confirm.

    Writes nothing to the case beyond an audit line saying it was run.
    """
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "reading the financials")
    if client is None:
        raise ServiceError(
            501, "no_model_provider",
            "No model provider is configured, so the financial statements "
            "cannot be read from the document. Start the server with "
            "--anthropic or --openrouter, or post the figures to "
            "/api/cases/%s/financials directly." % case_id)

    existing = db.one(conn, """
        SELECT id FROM financial_submission
        WHERE case_id = ? AND status = 'confirmed'
          AND NOT EXISTS (SELECT 1 FROM financial_submission n
                          WHERE n.supersedes_id = financial_submission.id)
    """, (case_id,))
    if existing:
        raise ServiceError(
            409, "already_submitted",
            "case %s already has a confirmed submission (%s). A figure is "
            "changed through a CORRECTION, which supersedes the whole "
            "submission and re-runs the gates." % (case_id, existing["id"]))

    pages = _pages(conn, case_id, document_id)
    if not pages:
        raise ServiceError(
            409, "no_pages",
            "This case has no document pages with a citable source_ref, so "
            "there is nothing to read the financials from. Attach the audited "
            "statements or the annual report first.")

    # The statements are a dozen pages of a 320-page annual report, and they
    # are at the BACK of it. Which pages were read is returned, because "why
    # did it not find total debt?" is answerable only against that list.
    chosen = statement_pages(pages)
    by_document = {}
    for page in chosen:
        by_document.setdefault(page["document_id"], []).append(page)
    # One document per submission: `financial_submission.document_id` is a
    # single column, and a period assembled from two documents could not say
    # which one it came from. The document contributing the most statement
    # pages wins, ties on document id so a re-run picks the same one.
    target = min(by_document, key=lambda doc: (-len(by_document[doc]), doc))
    read = by_document[target]

    run_id = new_id("FXR")
    extractor = LlmExtractor(client)
    try:
        proposal = dict(extractor.extract(
            [{"page_no": p["page_no"], "source_ref_id": p["source_ref_id"],
              "text": p["text"]} for p in read],
            case["borrower_name"], case_id, target))
    except ExtractionFailed as exc:
        raise ServiceError(502, "extraction_failed", str(exc))

    proposal["submission_id"] = new_id("FSUB")
    proposal["extraction_run_id"] = run_id
    proposal.setdefault("entity_ref", {
        "reg_no": case["reg_no"], "legal_name": case["borrower_name"]})

    # The gates the submission will actually face, run now so the person
    # confirming sees what confirming will be judged by. Same implementation,
    # never a second copy -- see intake_service.validate_financials.
    problems: List[str] = []
    report: List[dict] = []
    rejected: List[str] = []
    missing: List[str] = []
    try:
        parsed, required, report, rejections = intake_service.validate_financials(
            conn, case_id, case, proposal)
        rejected = ["%s: %s" % (f.gate, f.message) for f in rejections]
        reported = {line.account_code for period in parsed.periods
                    for line in period.lines if line.value is not None}
        missing = sorted(required - reported)
    except ServiceError as exc:
        # A malformed proposal is reported, not raised: the point of a preview
        # is to show what is wrong with it. Raising here would hand back an
        # error and discard the figures the person could have corrected.
        problems = list(exc.detail or [str(exc)])

    with db.tx(conn):
        repo.record_audit(
            conn, case_id, actor, "financials.proposed",
            "financial_extraction_run", run_id,
            after={"document_id": target,
                   "pages_read": [p["page_no"] for p in read],
                   "periods": len(proposal.get("periods") or ()),
                   "gate_rejections": len(rejected)}, at=now)

    return {
        "extraction_run_id": run_id,
        "proposal": proposal,
        "document_id": target,
        "pages_available": len(pages),
        "pages_read": [p["page_no"] for p in read],
        "page_limit": MAX_STATEMENT_PAGES,
        "validation_report": report,
        "gate_rejections": rejected,
        "contract_problems": problems,
        "missing_required_accounts": missing,
        "confirmed": False,
        "note": (
            "Nothing is stored yet. These figures reach the engine when they "
            "are posted to /api/cases/%s/financials, which re-runs the same "
            "gates and records who confirmed them. %d of %d page(s) were "
            "read: the statements are a small part of an annual report, and "
            "the pages are chosen by how much they look like a statement "
            "rather than by position." % (case_id, len(read), len(pages))),
    }
