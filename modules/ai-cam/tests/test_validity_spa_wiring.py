"""Document validity reaches the screens it is for (ADR-0041).

The validity of a case document is computed by the document service when the
list is read, and the readiness warnings ride on completeness. Both are worth
nothing if a screen drops them, so these are structural checks over the TSX,
as test_master_payload_view does: the render tests (frontend/tests/
validity.test.tsx) hold what the pieces SAY, and these hold that each list of
case documents and the readiness check actually USE them.

The failures they prevent: a list that shows a three-year-old bureau report
with no flag on it; readiness warnings that go stale because the card that
shows them never re-reads after an upload; an expired document quietly made
into a block on the memo, against "Record, don't block"; and an audit row
that names a master in the platform's word rather than the reader's.
"""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "frontend" / "src"
CASES = UI / "pages" / "cases"
MASTERS = UI / "pages" / "masters"


def _read(path: pathlib.Path) -> str:
    return path.read_text()


def _between(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i:text.index(end, i + len(start))]


# ----------------------------------------------------------- the documents list
def test_every_tag_row_carries_its_validity_chip():
    """The tag is what has a type and a period, so the tag is what expires. The
    chip sits in the row, outside every `readOnly` branch: an auditor reading
    the file needs to see an expired valuation as much as the analyst does."""
    card = _read(CASES / "DocumentsCard.tsx")
    row = _between(card, "doc.tags.map((tag) => (", "+ Add tag")
    assert "<ValidityChip validity={tag.validity} />" in row
    # after the period chip it is dated from, before the row's actions
    assert row.index("tag.period_label ?") < row.index("<ValidityChip") < row.index("tag-actions")
    chip_line = next(line for line in row.splitlines() if "<ValidityChip" in line)
    assert "readOnly" not in chip_line
    assert "from './validity'" in card


def test_the_period_label_field_says_it_dates_the_document():
    """An analyst types "Annual Report 2024" or "Apr 25" without knowing the
    label now decides when the document expires; a label the platform cannot
    read falls back to the received date. The hint names forms it reads."""
    card = _read(CASES / "DocumentsCard.tsx")
    field = _between(card, "<label>Period label</label>", "</div>")
    assert "Also dates the document where its type has a validity rule" in field
    for form in ("FY2025", "H1 2026", "Q3 2025", "9M 2025", "Apr 2025 - Mar 2026", "31 Mar 2026"):
        assert form in field, form


def test_the_period_label_field_says_a_year_alone_is_dated_from_31_december():
    """The hint offers "FY2025" where the analyst types the label, which is
    where the 31 December assumption matters: an Indian FY2025, the year to
    31 March 2025, is dated nine months late, and the analyst would learn it
    only from the chip after saving. Ruling 1 keeps the rule and says it."""
    card = _read(CASES / "DocumentsCard.tsx")
    field = " ".join(_between(card, "<label>Period label</label>", "</div>").split())
    assert "A year or FY label alone is dated from 31 December" in field, field
    assert "where the year ends earlier, write its end date" in field, field


def test_both_retrieval_cards_flag_a_filed_document_past_its_validity():
    """The public-document and industry-report cards list filed documents too:
    "wherever case documents are listed". A filed row shows the worst of the
    file's tags, beside its name."""
    for name in ("PublicDocumentsCard.tsx", "IndustryReportsCard.tsx"):
        card = _read(CASES / name)
        filed = _between(card, '<span className="rt-filed-name">{doc.filename}</span>', "</div>")
        assert "<ValidityChip validity={worstValidity(doc)} />" in filed, name
        assert "from './validity'" in card, name


# ------------------------------------------------------------------ readiness
def test_readiness_is_re_read_when_the_documents_change():
    """GenerationCard read completeness only when the template changed, so an
    upload, a re-tag or a removal left the warnings (and the missing list)
    describing a file that no longer exists. A second effect keyed on the
    page's documents revision refreshes it without resetting the template or
    the "proceed with gaps" tick."""
    card = _read(CASES / "GenerationCard.tsx")
    props = _between(card, "interface Props {", "\n}")
    assert re.search(r"^\s*documentsRevision\?: number;", props, re.M), props
    effects = re.findall(r"useEffect\(\(\) => \{(.*?)\n  \}, \[([^\]]*)\]\);", card, re.S)
    refresh = [body for body, deps in effects if deps.strip() == "documentsRevision"]
    assert len(refresh) == 1, [deps for _, deps in effects]
    body = refresh[0]
    assert "/completeness?template_key=" in body
    # quiet: it neither clears the form nor raises a second error toast
    for reset in ("setProceedWithGaps", "setTemplateKey", "setChecking", "toast."):
        assert reset not in body, reset


def test_an_older_readiness_read_cannot_replace_a_newer_one():
    """Both effects read completeness for the same template: the template
    choice, and a document change. Each checked only its own `cancelled`, so a
    first read that answered after the refresh put back the readiness of a file
    that had since changed. Every read is numbered as it is sent, and its
    answer is shown only if no later-sent read's answer already has been. The
    order itself is held by the render test of `newestAnswerOnly`; this holds
    that both reads use it. (renderToStaticMarkup runs no effects.)"""
    card = _read(CASES / "GenerationCard.tsx")
    assert "newestAnswerOnly" in card and "from './validity'" in card
    effects = re.findall(r"useEffect\(\(\) => \{(.*?)\n  \}, \[([^\]]*)\]\);", card, re.S)
    reads = [(body, deps) for body, deps in effects if "/completeness?template_key=" in body]
    assert sorted(deps.strip() for _, deps in reads) == ["documentsRevision", "templateKey, caseId"], reads
    for body, deps in reads:
        assert ".ask()" in body, deps
        shows = [line for line in body.splitlines() if "setCompleteness(c)" in line]
        assert shows, deps
        for line in shows:
            # last in the condition, so an answer dropped for another reason
            # does not use up the newer read's turn
            assert re.search(r"&& \w+\.take\(\w+\)\) setCompleteness\(c\)", line), line


def test_readiness_warnings_are_shown_and_never_block_generate():
    """Expiry flags; it never blocks (the user's "Record, don't block"). The
    Generate button and its "Blocked by" note depend on missing documents only,
    exactly as before, so an expired report can never stop the memo."""
    card = _read(CASES / "GenerationCard.tsx")
    assert "<ValidityWarnings warnings={completeness.warnings} />" in card
    assert ("disabled={!templateKey || starting || checking || "
            "(missing.length > 0 && !proceedWithGaps)}") in card
    assert ("{missing.length > 0 && !proceedWithGaps ? "
            "<span className=\"hint\">Blocked by missing documents.</span> : null}") in card
    actions = card[card.index('<div className="actions-row">'):]
    assert "warnings" not in actions and "validity" not in actions.lower()


def test_the_case_page_bumps_the_revision_whenever_it_reloads_documents():
    page = _read(CASES / "CaseDetailPage.tsx")
    assert "const [documentsRevision, setDocumentsRevision] = useState(0);" in page
    reload = _between(page, "const reloadDocuments = useCallback(async () => {", "}, [caseId]);")
    assert reload.index("setDocuments(") < reload.index("setDocumentsRevision((n) => n + 1);")
    generation = _between(page, "<GenerationCard", "/>")
    assert "documentsRevision={documentsRevision}" in generation


# ------------------------------------------------------------- the master
def test_the_workbench_offers_the_master_by_its_name():
    page = _read(MASTERS / "MastersPage.tsx")
    tabs = _between(page, "const TABS", "];")
    assert "{ id: 'validities', label: 'Document validity' }" in tabs
    assert tabs.index("'doctypes'") < tabs.index("'validities'")
    modal = _read(MASTERS / "VersionEditorModal.tsx")
    assert "validities: 'Document validity rule'," in modal
    assert "<ValidityForm" in modal


def test_the_rule_form_offers_document_types_by_name_and_locks_the_key():
    """A code a credit-policy author cannot read is not one they can check:
    the doctype choice is `name (code)` from the published doctypes. The code
    is the item key, so it is fixed once the rule exists."""
    form = _read(MASTERS / "forms" / "ValidityForm.tsx")
    assert "'/api/masters/published/doctypes'" in form
    assert "{d.name} ({d.code})" in form
    assert "disabled={!isNew}" in form
    assert "ruleSentence(value)" in form
    assert "A document type with no published rule never expires." in form


def test_the_rule_view_does_not_take_the_checks_views_doc_comment():
    """The rule view goes before ChecksView, because the view-fields test reads
    each view up to the next function. Dropped in between ChecksView and its doc
    comment, it takes that comment: an editor then shows "Which checks the
    section gets" over the validity view, and ChecksView has no comment."""
    view = _read(MASTERS / "PayloadView.tsx")
    doc = view.index("/** Which checks the section gets")
    after = view[view.index("*/", doc) + 2:].lstrip()
    assert after.startswith("function ChecksView("), after[:80]
    assert view.index("function ValidityView(") < view.index("function ChecksView(")


def test_the_api_types_mark_validity_optional_where_writes_omit_it():
    """Only the two list reads carry `validity` and the completeness additions;
    a write response's tag has no such key. Declared required, the type would
    promise a field the upload response never sends."""
    types = _read(UI / "api" / "types.ts")
    master_type = _between(types, "export type MasterType =", ";")
    assert "'validities'" in master_type
    tag = _between(types, "export interface Tag {", "\n}")
    assert re.search(r"^\s*validity\?: DocumentValidity \| null;", tag, re.M), tag
    completeness = _between(types, "export interface Completeness {", "\n}")
    assert re.search(r"^\s*warnings\?: ReadinessWarning\[\];", completeness, re.M)
    assert re.search(r"^\s*validity_assessed\?: boolean;", completeness, re.M)
    payloads = _between(types, "export type MasterPayload =", ";")
    assert "ValidityPayload" in payloads


# ---------------------------------------------------------------- the audit
def test_the_audit_trail_names_the_master_as_a_reader_would():
    """The generic rule prints `master:validity` as "validity master", which
    says nothing about documents. The map is consulted first."""
    page = _read(UI / "pages" / "audit" / "AuditPage.tsx")
    assert "'master:validity': 'Document validity master'," in page
    fn = _between(page, "function typeLabel(entityType: string): string {", "\n}")
    assert fn.index("TYPE_LABEL[entityType]") < fn.index("startsWith('master:')"), fn
