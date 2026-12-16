"""`{{case_type}}` is WHAT KIND of application this is, not the coverage segment.

It bound to `case.segment` at all three runtime sites and in the prompt sandbox,
and the segment code list admits exactly `corporate | institutional |
privileged` — so it could never contain "ntb", "annual review" or "renewal",
which is precisely what four shipped prompts branch on:

    p2_credit_structure.md:25   "If {{case_type}} is an annual review or renewal
                                 ... If the case is NTB or a new-money proposal,
                                 write exactly: `NA — not an annual review.`"
    p1_proposal_request.md:5    "Decide from {{case_type}} ... NTB or annual review"
    p2_ownership_management.md:18  "where {{case_type}} is NTB ..."
    p2_business_assessment.md:5    "where {{case_type}} is NTB ..."

On an ETB annual review — the commonest wholesale credit file there is — the
credit-structure section could therefore print "NA — not an annual review" in
place of the pari passu ranking and bank-share-of-limits narrative the format
mandates, and there was no field on the intake screen to correct it with.

The fact was not missing from the product: the `review_type` code list has
shipped from the start, described as "Nature of the credit application (drives
the format's conditional guidance)", and nothing read it.
"""
from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _codelist(name: str) -> dict:
    lists = json.loads((ROOT / "seed" / "codelists.json").read_text())
    return next(x for x in lists if x["name"] == name)


def test_the_shipped_prompts_branch_on_words_the_segment_can_never_hold():
    """The original defect, stated as data rather than as an opinion."""
    segment_codes = {e["code"] for e in _codelist("segment")["entries"]}
    assert segment_codes == {"corporate", "institutional", "privileged"}
    branch_words = {"ntb", "annual review", "renewal", "new-money"}
    assert not (branch_words & segment_codes)

    branching = [
        "p2_credit_structure.md", "p1_proposal_request.md",
        "p2_ownership_management.md", "p2_business_assessment.md",
    ]
    for name in branching:
        text = (ROOT / "seed" / "prompts" / name).read_text().lower()
        assert "{{case_type}}" in text, name
        assert any(w in text for w in branch_words), name


def test_the_review_type_list_carries_exactly_those_words():
    entries = {e["code"]: e["label"] for e in _codelist("review_type")["entries"]}
    # CPS Theme A1 added the request types a memo format can be chosen by
    assert set(entries) == {"ntb", "full_review", "annual_review", "enhancement", "ad_hoc",
                            "renewal", "renewal_with_enhancement", "concession", "short_note"}
    # and the LABELS are the prose the prompts compare against, which is why
    # `{{case_type}}` resolves to the label rather than to the code
    assert "Annual Review" in entries["annual_review"]
    assert "new money" in entries["enhancement"].lower()
    assert "NTB" in entries["ntb"]


def test_every_runtime_site_binds_case_type_to_the_application_kind():
    """Three runtime sites plus the prompt sandbox, all of which read `segment`.
    Scanned out of the source, so a fourth site added later fails this test
    rather than quietly reintroducing the conflation."""
    src = ROOT / "src" / "cam"
    bindings: list[tuple[str, str]] = []
    for path in src.rglob("*.py"):
        for line in path.read_text().splitlines():
            if '"case_type"' in line and ":" in line:
                bindings.append((path.name, line.strip()))
    assert bindings, "no case_type binding found at all"
    for name, line in bindings:
        assert "segment" not in line, (name, line)
    # the sandbox default is an application kind, not a segment
    sandbox = (src / "services" / "master_config" / "main.py").read_text()
    default = re.search(r'"case_type": "([a-z_]+)"', sandbox)
    assert default, "the sandbox no longer sets a case_type default"
    assert default.group(1) in {e["code"] for e in _codelist("review_type")["entries"]}


def test_the_case_carries_the_field_and_the_snapshot_carries_its_label():
    from cam.services.document.models import Case

    assert hasattr(Case, "review_type")
    orch = (ROOT / "src" / "cam" / "services" / "orchestration" / "main.py").read_text()
    # snapshotted onto the run like every other credit fact, so re-keying the
    # case later cannot change what a finalised memo was written against
    assert '"review_type": case.get("review_type", "")' in orch
    assert '"review_type_label": review_type_label' in orch


def test_the_intake_screen_can_state_it():
    """The half with no remedy before: nothing distinguished an ETB annual
    review from an ETB new-money proposal, and `{{relationship}}` cannot — it
    carries etb/ntb, which is a different fact."""
    page = (ROOT / "frontend" / "src" / "pages" / "cases"
            / "NewTransactionPage.tsx").read_text()
    assert "loadList('review_type')" in page
    assert "form.review_type" in page
    assert "Nature of the application" in page
    relationship = {e["code"] for e in _codelist("relationship")["entries"]}
    assert relationship == {"etb", "ntb"}     # not a substitute for the above
