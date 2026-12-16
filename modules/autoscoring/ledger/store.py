"""Case-scoped ledger access.

Every read goes through a CaseLedger bound to one case_id. There is deliberately no
method that queries evidence without a case scope -- cross-case contamination is
prevented by the shape of the API, not by remembering to add a filter.
tests/test_boundary.py asserts no unscoped accessor exists.
"""
from typing import Dict, Iterable, List, Optional, Sequence

from .models import Document, DocPage, EvidenceItem, SourceRef, SourceTier


class CaseLedger:
    """A read/write view over exactly one case."""

    def __init__(self, store: "LedgerStore", case_id: str):
        self._store = store
        self.case_id = case_id

    # -- writes ----------------------------------------------------------
    def add_document(self, doc: Document) -> Document:
        self._require_case(doc.case_id, "document")
        self._store._documents[doc.id] = doc
        return doc

    def add_page(self, page: DocPage) -> DocPage:
        if page.document_id not in self._store._documents:
            raise KeyError("unknown document %r" % page.document_id)
        self._require_case(self._store._documents[page.document_id].case_id, "page")
        self._store._pages[page.id] = page
        return page

    def add_source_ref(self, ref: SourceRef) -> SourceRef:
        self._require_case(ref.case_id, "source_ref")
        self._store._refs[ref.id] = ref
        return ref

    def add_evidence(self, item: EvidenceItem) -> EvidenceItem:
        self._require_case(item.case_id, "evidence_item")
        if item.source_ref_id not in self._store._refs:
            raise KeyError("evidence cites unknown source_ref %r" % item.source_ref_id)
        if self._store._refs[item.source_ref_id].case_id != self.case_id:
            raise ValueError("evidence cites a source_ref from another case")
        if item.id in self._store._evidence:
            raise ValueError("evidence ledger is append-only; %r already exists" % item.id)
        self._store._evidence[item.id] = item
        return item

    def supersede(self, old_id: str, new_item: EvidenceItem) -> EvidenceItem:
        old = self.evidence(old_id)
        self.add_evidence(new_item)
        self._store._evidence[old_id] = _replace(old, superseded_by=new_item.id)
        return new_item

    # -- reads -----------------------------------------------------------
    def documents(self) -> List[Document]:
        return [d for d in self._store._documents.values() if d.case_id == self.case_id]

    def document(self, doc_id: str) -> Document:
        doc = self._store._documents[doc_id]
        self._require_case(doc.case_id, "document")
        return doc

    def pages(self, document_id: str) -> List[DocPage]:
        self.document(document_id)
        return sorted((p for p in self._store._pages.values()
                       if p.document_id == document_id), key=lambda p: p.page_no)

    def page_text(self, source_ref_id: str) -> Optional[str]:
        ref = self.source_ref(source_ref_id)
        if ref.document_id is None or ref.page_no is None:
            return None
        for page in self._store._pages.values():
            if page.document_id == ref.document_id and page.page_no == ref.page_no:
                return page.text
        return None

    def source_ref(self, ref_id: str) -> SourceRef:
        ref = self._store._refs[ref_id]
        self._require_case(ref.case_id, "source_ref")
        return ref

    def source_ref_ids(self) -> set:
        return {r.id for r in self._store._refs.values() if r.case_id == self.case_id}

    def evidence(self, item_id: str) -> EvidenceItem:
        item = self._store._evidence[item_id]
        self._require_case(item.case_id, "evidence_item")
        return item

    def all_evidence(self) -> List[EvidenceItem]:
        return [e for e in self._store._evidence.values()
                if e.case_id == self.case_id and e.superseded_by is None]

    def slice_for(self, allowed_doc_types: Sequence[str], min_source_tier: int,
                  lookback_months: Optional[int] = None,
                  assessment_date: Optional[str] = None) -> List[EvidenceItem]:
        """The evidence a parameter is allowed to see.

        Explicit filtering by document type, source tier and recency -- not semantic
        similarity. An analyst asking "why did it not see the auditor's
        qualification?" gets a checkable answer.
        """
        allowed = set(allowed_doc_types)
        out = []
        for item in self.all_evidence():
            if allowed and item.doc_type not in allowed:
                continue
            if int(item.source_tier) > int(min_source_tier):
                continue
            if lookback_months and assessment_date and item.observed_date:
                if _months_between(item.observed_date, assessment_date) > lookback_months:
                    continue
            out.append(item)
        return sorted(out, key=lambda e: (int(e.source_tier), e.id))

    # -- internals -------------------------------------------------------
    def _require_case(self, case_id: str, what: str) -> None:
        if case_id != self.case_id:
            raise ValueError(
                "%s belongs to case %r, not %r -- cross-case access refused"
                % (what, case_id, self.case_id))


class LedgerStore:
    """In-memory backing store. Swap for Postgres without changing CaseLedger."""

    def __init__(self):
        self._documents: Dict[str, Document] = {}
        self._pages: Dict[str, DocPage] = {}
        self._refs: Dict[str, SourceRef] = {}
        self._evidence: Dict[str, EvidenceItem] = {}

    def for_case(self, case_id: str) -> CaseLedger:
        return CaseLedger(self, case_id)


def _replace(item: EvidenceItem, **changes) -> EvidenceItem:
    from dataclasses import replace
    return replace(item, **changes)


def _months_between(start_iso: str, end_iso: str) -> int:
    sy, sm = int(start_iso[0:4]), int(start_iso[5:7])
    ey, em = int(end_iso[0:4]), int(end_iso[5:7])
    return (ey - sy) * 12 + (em - sm)
