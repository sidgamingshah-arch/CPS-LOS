"""Call A: turning an uploaded document's pages into evidence items.

THE GAP THIS FILLS, and it is the reason a real case scored nothing. Uploading
a document stored its pages and minted a `source_ref` per page, and stopped
there. Nothing turned page text into EVIDENCE ITEMS, so the assessment offered
the model an empty evidence list; every citation it made was refused as "not in
the evidence supplied", `minimum_evidence_items` failed on every parameter, and
all 69 came back insufficient_evidence. Each individual refusal was correct.
The aggregate was a rating engine with nothing to rate on.

Only `research_service` wrote evidence items, and only for web candidates -- so
the one document path an analyst actually uses was the one with no extraction
behind it. The fixture hid it: `--seed` inserts ready-made evidence items, so
every test and every demo had a populated ledger.

THE DISCIPLINE IS UNCHANGED. An extracted item is admissible only if its
verbatim quote is FOUND IN THE STORED PAGE, checked here before the row is
written, using the same matcher the validation chain uses on an assessment's
citations. A model that paraphrases, tidies punctuation or invents a figure
produces an item that is refused at extraction rather than one that quietly
supports a rating. That check is the whole reason this is a separate step
instead of letting the assessment read raw pages.
"""
import contextlib
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Mapping, Optional

from assessment.orchestrator import DEFAULT_CONCURRENCY
from assessment.validation import _quote_matches
from ledger.models import EvidenceKind, SourceTier

from . import db, repo, service
from .service import NotFound, ServiceError, new_id

#: Pages per model call. A whole annual report in one prompt is cheaper but
#: makes one failure lose everything, and a long page list encourages the
#: model to summarise across pages -- which is how a quote ends up attributed
#: to the wrong page and fails verification for the right reason.
PAGES_PER_CALL = 4
#: Items kept from any one page. Enforced, having been declared and unused --
#: which on a real annual report is the difference between a ledger and a
#: flood. A page that yields thirty "items" has been summarised rather than
#: read, and the surplus is the tail of that: the most granular restatements
#: of what the first few already say. Kept in FILE ORDER, not by some quality
#: score we do not have, so which twelve survive is reproducible.
MAX_ITEMS_PER_PAGE = 12

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["page_no", "kind", "claim", "quote"],
                "properties": {
                    "page_no": {"type": "integer"},
                    "kind": {"type": "string",
                             "enum": [k.value for k in EvidenceKind]},
                    "claim": {"type": "string"},
                    "quote": {"type": "string"},
                    "as_of_date": {"type": "string"},
                },
            },
        },
    },
}

SYSTEM = """You extract EVIDENCE from a borrower's documents for a credit \
rating. You do not rate anything and you do not judge the borrower.

An evidence item is ONE fact, with the exact words the document used for it.

RULES, and the first is absolute:

1. `quote` MUST BE COPIED CHARACTER FOR CHARACTER from the page text you are \
given. Do not tidy spacing, do not fix a typo, do not shorten with an \
ellipsis, do not join text from two places. Every quote is checked against \
the stored page and a quote that cannot be found is DISCARDED. A paraphrase \
is worse than no item.
2. `page_no` must be the page the quote is on. A quote attributed to the wrong \
page is discarded.
3. `claim` is your one-sentence statement of the fact, in your own words. It \
is what a reader sees; the quote is what proves it.
4. Extract facts that bear on credit: operations, capacity, customers, \
suppliers, management, ownership, litigation, regulatory standing, financial \
figures, covenants, related parties, contingencies. Skip boilerplate, page \
furniture, and the table of contents.
5. Prefer SPECIFIC over general. "Capacity utilisation averaged 81 per cent \
in FY25" is evidence; "the company performed well" is not.
6. If a page carries nothing of credit relevance, return no items for it. An \
empty answer is a correct answer.
7. Do not infer. If the document does not say it, it is not evidence."""


def _pages(conn, case_id: str, document_id: Optional[str]) -> List[dict]:
    sql = """
        SELECT p.document_id, p.page_no, p.text, d.doc_type, d.reporting_date,
               s.id AS source_ref_id
          FROM doc_page p
          JOIN document d ON d.id = p.document_id
          LEFT JOIN source_ref s
                 ON s.document_id = p.document_id AND s.page_no = p.page_no
         WHERE d.case_id = ?
    """
    args: List[Any] = [case_id]
    if document_id:
        sql += " AND d.id = ?"
        args.append(document_id)
    return db.rows(conn, sql + " ORDER BY p.document_id, p.page_no", tuple(args))


def extract(conn, case_id: str, actor: str, now: str, client=None,
            document_id: Optional[str] = None,
            max_workers: int = DEFAULT_CONCURRENCY,
            write_lock=None) -> dict:
    """Read the case's document pages and write the evidence items found.

    Returns a report naming what was kept and what was DISCARDED and why --
    the discard count is the signal worth watching, because a model that
    paraphrases produces a high one and a rating with thin evidence for a
    reason nobody would otherwise see.

    THREE PHASES, and the split is the point. Read the pages, then call the
    model with NO database access at all, then write. Serially at four pages a
    call, a 320-page annual report is eighty round trips one after another --
    ten to fifteen minutes during which the run held the server's single write
    lock, so the whole application was frozen and any client with a timeout
    gave up before the first evidence item existed. Extraction that cannot
    finish is indistinguishable from extraction that finds nothing, and both
    end in a case that scores nothing.

    `write_lock` is the server's write lock, taken once around the writing
    phase only. Passing it in, rather than wrapping the call, is what lets the
    eighty HTTPS calls happen without holding it.
    """
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "extracting evidence")
    if client is None:
        raise ServiceError(
            501, "no_model_provider",
            "No model provider is configured, so evidence cannot be extracted "
            "from the documents. Start the server with --anthropic and "
            "ANTHROPIC_API_KEY set.")

    pages = _pages(conn, case_id, document_id)
    if not pages:
        raise ServiceError(
            409, "no_pages",
            "This case has no document pages to extract from. Attach a "
            "document first." if not document_id else
            "Document %s has no pages on this case." % document_id)
    missing_refs = [p["page_no"] for p in pages if not p["source_ref_id"]]
    if missing_refs:
        raise ServiceError(
            409, "no_source_ref",
            "Pages %s have no source_ref, so a quote from them could never be "
            "cited. That is an ingest fault, not something to work around."
            % missing_refs[:10])

    run_id = new_id("EXR")
    report = {"extraction_run_id": run_id, "pages": len(pages),
              "kept": 0, "discarded": [], "errors": [], "items": []}
    by_ref = {(p["document_id"], p["page_no"]): p for p in pages}

    chunks = [pages[start:start + PAGES_PER_CALL]
              for start in range(0, len(pages), PAGES_PER_CALL)]

    def read(chunk):
        """One model call. Touches no database and no shared state."""
        return client.complete_json(
            SYSTEM, _prompt(case, chunk), SCHEMA,
            "extraction/%s" % run_id, "extract-v1")

    workers = max(1, int(max_workers))
    if workers == 1 or len(chunks) <= 1:
        answers = [read(chunk) for chunk in chunks]
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(chunks))) as pool:
            # `map` keeps the results in CHUNK ORDER, not completion order, so
            # the evidence ids a run mints run front-to-back through the
            # document and a re-run over the same pages produces the same
            # sequence. Storing in completion order would make the ledger's
            # own ordering depend on which HTTPS call came back first.
            answers = list(pool.map(read, chunks))

    # Nothing above this line writes, and everything below it does.
    with (write_lock or contextlib.nullcontext()):
        for chunk, answer in zip(chunks, answers):
            if answer.error or not isinstance(answer.payload, Mapping):
                report["errors"].append({
                    "pages": [p["page_no"] for p in chunk],
                    "error": answer.error or "no payload"})
                continue
            per_page: Dict[int, int] = {}
            for item in (answer.payload.get("items") or ()):
                if not isinstance(item, Mapping):
                    continue
                kept = _store(conn, case_id, case, item, by_ref, chunk, run_id,
                              actor, now, report, per_page)
                if kept:
                    report["kept"] += 1
                    report["items"].append(kept)

        with db.tx(conn):
            repo.record_audit(
                conn, case_id, actor, "evidence.extracted",
                "extraction_run", run_id,
                after={"pages": len(pages), "kept": report["kept"],
                       "discarded": len(report["discarded"])}, at=now)
    report["note"] = (
        "%d item(s) kept from %d page(s); %d discarded because the quote "
        "could not be found in the stored page. A discarded item is the "
        "system refusing a paraphrase, not losing evidence."
        % (report["kept"], len(pages), len(report["discarded"])))
    return report


def _prompt(case, chunk) -> str:
    out = ["Borrower: %s" % case["borrower_name"],
           "Assessment date: %s" % case["assessment_date"],
           "Document type: %s" % (chunk[0]["doc_type"] or "unknown"),
           "",
           "Extract evidence from the following page(s). Copy every quote "
           "character for character from the text below.", ""]
    for page in chunk:
        out.append("--- PAGE %d ---" % page["page_no"])
        out.append(page["text"])
        out.append("")
    return "\n".join(out)


def _store(conn, case_id, case, item, by_ref, chunk, run_id, actor, now,
           report, per_page: Optional[Dict[int, int]] = None
           ) -> Optional[dict]:
    quote = str(item.get("quote") or "").strip()
    claim = str(item.get("claim") or "").strip()
    try:
        page_no = int(item.get("page_no"))
    except (TypeError, ValueError):
        report["discarded"].append({"reason": "page_no is not a number",
                                    "quote": quote[:90]})
        return None
    page = next((p for p in chunk if p["page_no"] == page_no), None)
    if page is None:
        report["discarded"].append({
            "page_no": page_no, "quote": quote[:90],
            "reason": "attributed to a page that was not in this call"})
        return None
    if not quote or not claim:
        report["discarded"].append({"page_no": page_no,
                                    "reason": "no quote or no claim"})
        return None

    # THE GATE. The same matcher the validation chain uses on an assessment's
    # citations, applied here so a paraphrase never enters the ledger at all.
    if not _quote_matches(quote, page["text"]):
        report["discarded"].append({
            "page_no": page_no, "quote": quote[:90],
            "reason": "the quote is not in the stored page text, so it is a "
                      "paraphrase or an invention"})
        return None

    if per_page is not None and per_page.get(page_no, 0) >= MAX_ITEMS_PER_PAGE:
        # Counted AFTER the quote check, so a page does not spend its
        # allowance on paraphrases and then drop verified facts.
        report["discarded"].append({
            "page_no": page_no, "quote": quote[:90],
            "reason": "page %d already yielded %d items, which is as many as "
                      "one page is read for" % (page_no, MAX_ITEMS_PER_PAGE)})
        return None

    try:
        kind = EvidenceKind(str(item.get("kind")))
    except ValueError:
        # An unknown kind is not worth discarding an otherwise verified quote
        # over: FACT is the conservative reading of "the document says this".
        kind = EvidenceKind.FACT

    if per_page is not None:
        per_page[page_no] = per_page.get(page_no, 0) + 1
    item_id = new_id("EV")
    with db.tx(conn):
        db.insert(conn, "evidence_item", {
            "id": item_id, "case_id": case_id,
            "entity_id": case["entity_id"], "kind": kind.value,
            "claim_text": claim[:2000], "verbatim_quote": quote[:2000],
            "source_ref_id": page["source_ref_id"],
            # A document the analyst attached is a supplied primary source.
            # A document the ANALYST attached, in a tier scheme where 1 is a
            # regulatory filing. AUDITED is the honest default for a supplied
            # annual report; it is not upgraded to REGULATORY on the strength
            # of somebody having uploaded it.
            "source_tier": int(SourceTier.AUDITED),
            "doc_type": page["doc_type"] or "",
            "observed_date": page["reporting_date"],
            "as_of_date": str(item.get("as_of_date") or "") or None,
            "extraction_run_id": run_id, "created_at": now,
        })
    return {"id": item_id, "page_no": page_no, "kind": kind.value,
            "claim": claim[:160]}
