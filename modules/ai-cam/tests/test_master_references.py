"""Every doctype code the shipped masters name must be a doctype that exists.

A dangling reference does not fail at authoring time, and on a database that
already holds the OLD document types it does not fail at seed time either — it
fails on a clean install, or the first time a run resolves the section. That is
how re-cutting the document list (ADR-0010) left the credit-policy masters
pointing at eleven retired codes while the demonstrator database happily seeded:
the old doctypes were still published there.

So this asks the question the seed cannot: over the shipped master set alone, is
every referenced code one the shipped doctype list defines? The four places a
doctype is named all have to answer yes.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

from cam.services.master_config.schemas import (PolicyPayload, validate_payload)

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    from cam.baseline.content import (DOCTYPES, GENERIC_POLICY, INDUSTRIES, PRODUCT_CODES,
                                SEGMENT_CODES, SUPERSEDED, UAE_POLICY)
    from cam.baseline.prompts import SECTIONS, TEMPLATES
finally:
    sys.path.pop(0)

DOCTYPE_CODES = set(DOCTYPES)
POLICIES = [("generic", GENERIC_POLICY), ("ae", UAE_POLICY)]


def test_every_prompt_grounds_on_document_types_that_exist():
    """`source_doc_types` is what a section is allowed to read. An unknown code
    is not ignored — resolve/template returns 409 not_published for the whole
    run, on a section nobody edited."""
    dangling = {s["section_code"]: sorted(set(s["source_doc_types"]) - DOCTYPE_CODES)
                for s in SECTIONS if set(s["source_doc_types"]) - DOCTYPE_CODES}
    assert dangling == {}, dangling


def test_every_template_reference_is_a_document_type_that_exists():
    for t in TEMPLATES:
        payload = t["payload"]
        assert set(payload["required_doc_types"]) <= DOCTYPE_CODES, t["key"]
        conditional = {s["include_if_doctype"] for s in payload["sections"]
                       if s.get("include_if_doctype")}
        assert conditional <= DOCTYPE_CODES, (t["key"], conditional - DOCTYPE_CODES)


@pytest.mark.parametrize("key,policy", POLICIES, ids=[k for k, _ in POLICIES])
def test_every_policy_item_evidences_itself_with_a_real_document_type(key, policy):
    """The one that actually broke. `evidence_doc_types` is how an item says what
    would let it be assessed, and validation rejects an unknown code — so a stale
    reference here is a policy master that cannot be published at all on a clean
    install, which is the only install where it matters."""
    dangling = {i["code"]: sorted(set(i.get("evidence_doc_types") or []) - DOCTYPE_CODES)
                for i in policy["items"]
                if set(i.get("evidence_doc_types") or []) - DOCTYPE_CODES}
    assert dangling == {}, dangling


@pytest.mark.parametrize("key,policy", POLICIES, ids=[k for k, _ in POLICIES])
def test_each_policy_validates_exactly_as_the_server_would(key, policy):
    """Run the real validator with the real doctype catalogue, rather than
    checking set membership and hoping that is the whole rule."""
    normalised, errors = validate_payload(
        "policy", key, policy, doctype_codes=DOCTYPE_CODES, prompt_keys=set(),
        industry_codes={c for _s, _sn, c, _n in INDUSTRIES},
        codelist_codes={"exposure_country": {"generic", "ae"}})
    assert errors == [], errors
    PolicyPayload(**normalised)


def test_no_prompt_body_names_a_document_type_that_no_longer_exists():
    """Found live, and the reason this file exists twice over. `source_doc_types`
    was re-pointed when the document list was re-cut; the `{{doc:...}}` tokens in
    the prompt BODIES were not, and the bodies hold most of the references. On the
    demonstrator database it seeded because the retired doctypes were still
    published there; on a clean install the very first section prompt was rejected
    with `unknown document type in placeholder '{{doc:previous_ca}}'` and the whole
    format failed to load.

    Both files are covered, because a variant carries its own body: the base and
    the override are separate masters and either can dangle alone.
    """
    import re
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import cam.baseline.variants as fpv
    finally:
        sys.path.pop(0)
    token = re.compile(r"\{\{doc:([a-z0-9_]+)\}\}")
    bodies = [(s["section_code"], s["prompt_text"]) for s in SECTIONS]
    bodies += [(v["key"], v["payload"]["prompt_text"]) for v in fpv.all_variants()]
    dangling = {key: sorted(set(token.findall(text)) - DOCTYPE_CODES)
                for key, text in bodies
                if set(token.findall(text)) - DOCTYPE_CODES}
    assert dangling == {}, dangling
    # a variant may ground differently from its base, so its list is checked too
    variant_dangling = {v["key"]: sorted(set(v["payload"].get("source_doc_types") or [])
                                        - DOCTYPE_CODES)
                        for v in fpv.all_variants()
                        if set(v["payload"].get("source_doc_types") or []) - DOCTYPE_CODES}
    assert variant_dangling == {}, variant_dangling


def test_no_source_list_names_the_same_document_twice():
    """Two retired codes folding into one live code turns "A and B" into "X and X".
    Harmless to the validator and confusing to a reader — and the second mention is
    the tell that a fold needs a human decision rather than a mechanical rewrite."""
    import re
    token = re.compile(r"\{\{doc:([a-z0-9_]+)\}\}")
    offenders = []
    for section in SECTIONS:
        for run in re.finditer(
                r"\{\{doc:[a-z0-9_]+\}\}(?:(?:,| and| or| /)\s*\{\{doc:[a-z0-9_]+\}\})+",
                section["prompt_text"]):
            found = token.findall(run.group(0))
            if len(found) != len(set(found)):
                offenders.append((section["section_code"], run.group(0)))
    assert offenders == [], offenders


def test_the_supersession_map_points_only_at_document_types_that_exist():
    """The map is what re-points a retired code. A target that is itself missing
    would move a dangling reference rather than fix it."""
    broken = {old: new for old, new in SUPERSEDED.items()
              if new is not None and new not in DOCTYPE_CODES}
    assert broken == {}, broken
    # ...and nothing on the live list is also declared superseded
    assert set(SUPERSEDED) & DOCTYPE_CODES == set(), set(SUPERSEDED) & DOCTYPE_CODES


def test_every_document_type_is_reachable_by_some_section():
    """A doctype nothing names is uploadable, auto-taggable and read by nobody.
    That is a silent gap: the analyst attaches the file and the memo never
    mentions it. `rac_criteria` is the deliberate exception — the deviation phase
    reads it directly, not through a section's grounding (ADR-0010)."""
    named = {c for s in SECTIONS for c in s["source_doc_types"]}
    named |= {c for t in TEMPLATES for c in t["payload"]["required_doc_types"]}
    unreachable = sorted(DOCTYPE_CODES - named - {"rac_criteria"})
    assert unreachable == [], unreachable


def test_the_single_template_serves_every_segment_and_product():
    """One template (ADR-0010). `any` on both dimensions and an empty products
    list is what makes a segment added through the code-list master generatable —
    a template naming one segment leaves the others with nothing to run.

    ONE GENERAL template: the request-type formats beside it (CPS Theme A1, the
    one-page short note) each name the request types they serve, so the general
    format is still the only one that serves every request."""
    general = [t for t in TEMPLATES if not t["payload"].get("review_types")]
    assert len(general) == 1, [t["key"] for t in TEMPLATES]
    assert general[0] is TEMPLATES[0]
    payload = TEMPLATES[0]["payload"]
    assert payload["segment"] == "any" and payload["relationship"] == "any"
    assert payload["products"] == []
    # the dimensions it must cover, so this fails if the lists and the template
    # ever disagree about what "every" means
    assert len(SEGMENT_CODES) >= 3 and len(PRODUCT_CODES) >= 3
