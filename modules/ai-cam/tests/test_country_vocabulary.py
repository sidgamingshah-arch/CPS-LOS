"""One vocabulary for the country a transaction is exposed to.

The platform used to call it three things: the form said Exposure country, the
code list was keyed `booking_country`, and the credit-policy master validated its
key against that list — so an admin publishing a country policy read "booking"
in the masters workbench and in the validation error, for a field the analyst had
been shown as exposure. The code list, the validation and every label now say
exposure.

There was one deliberate exception: `Case.booking_country`, the derived primary.
It is gone too. Derived or not, it was a second place the same fact lived, and it
kept a word the bank had stopped using alive in the schema, the API, the masters
workbench and every audit record. The first entry of the list is the primary
because the analyst put it first, and nothing stores that separately, so there is
nothing for it to disagree with.
"""
from __future__ import annotations

import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIST_NAME = "exposure_country"


def _seed_codelists() -> list[dict]:
    return json.loads((ROOT / "seed" / "codelists.json").read_text())


# ------------------------------------------------------- the list is renamed
def test_the_seeded_code_list_is_exposure_country():
    names = [c["name"] for c in _seed_codelists()]
    assert LIST_NAME in names
    assert "booking_country" not in names


def test_the_policy_master_validates_its_key_against_that_list():
    """A policy is keyed by a country code. If validation looks up a list that no
    longer exists, every country policy silently loses its key check — the codes
    set comes back empty and nothing is compared."""
    source = (ROOT / "src" / "cam" / "services" / "master_config" / "schemas.py").read_text()
    assert f'lists.get("{LIST_NAME}", set())' in source
    assert 'lists.get("booking_country"' not in source
    # and the error a publisher reads names the list they must add the code to
    assert f"'{LIST_NAME}' code list" in source


def test_the_policy_key_check_actually_fires_against_the_renamed_list():
    """Not just that the string changed — that the validator still rejects a
    policy whose country is not on the list, and accepts one that is."""
    from cam.services.master_config.schemas import validate_payload

    payload = {"country_code": "ae", "name": "UAE country credit policy",
               "description": "", "items": [
                   {"code": "kyc", "requirement": "KYC must be complete",
                    "severity": "breach"}]}
    common = dict(doctype_codes=set(), prompt_keys=set(), industry_codes=set())
    _p, ok = validate_payload("policy", "ae", payload,
                              codelist_codes={LIST_NAME: {"ae", "generic"}}, **common)
    assert ok == [], ok

    _p, bad = validate_payload("policy", "ae", payload,
                               codelist_codes={LIST_NAME: {"sa", "generic"}}, **common)
    assert any(LIST_NAME in e for e in bad), bad


def test_withdrawing_the_list_still_blocks_on_the_policies_it_governs():
    """The retire guard maps a code list to the master type it validates. Renaming
    the list without renaming the guard's key would make the list freely
    retirable and turn every later policy save into one that cannot be checked."""
    source = (ROOT / "src" / "cam" / "services" / "master_config" / "main.py").read_text()
    governs = source[source.index('governs = {"segment"'):]
    governs = governs[:governs.index("}")]
    assert f'"{LIST_NAME}": "policy"' in governs
    assert "booking_country" not in governs


@pytest.mark.parametrize("path,needle", [
    ("frontend/src/pages/cases/NewTransactionPage.tsx", f"loadList('{LIST_NAME}')"),
    ("frontend/src/pages/masters/forms/PolicyForm.tsx",
     f"/api/masters/published/codelist/{LIST_NAME}"),
])
def test_the_front_end_reads_the_renamed_list(path, needle):
    text = (ROOT / path).read_text()
    assert needle in text
    assert "booking_country" not in text


def test_no_surface_names_the_old_vocabulary():
    """Swept across the PRODUCT tree, because a stale reference here does not
    fail — it quietly loads an empty list and the dropdown is simply blank, or
    reads a field that is gone and prints "none stated" for a transaction that
    declared a country.

    `tests/` is excluded on purpose: a test proving the string is absent has to
    name it, and two of them do.
    """
    # both halves: the code-list KEY and the case FIELD. A stale reference to
    # either fails silently — an empty dropdown, or a country that reads as
    # "none stated" on a transaction that declared one.
    patterns = [r"codelist/booking_country", r'"booking_country", set',
                r"loadList\('booking_country'", r'codelists", "booking_country"',
                r'"name": "booking_country"',
                r"booking_country\s*[:=]", r'"booking_country"',
                r"\.booking_country\b", r"get\(.booking_country.\)"]
    offenders = {}
    for base in ("src", "frontend/src", "scripts", "seed"):
        for path in (ROOT / base).rglob("*"):
            if path.suffix not in (".py", ".ts", ".tsx", ".json") or not path.is_file():
                continue
            if path == pathlib.Path(__file__):   # this file quotes the patterns
                continue
            # the retirement machinery must name what it retires
            # The retirement machinery has to name what it retires. These are
            # the shapes it names it in: a drop list, a retired-field map, a
            # superseded-master map, and the migration's own SQL.
            exempt = ("drop_columns", "_adopt_retired_primary_country",
                      "UPDATE cases SET", "WHERE booking_country",
                      '"booking_country": ', '"booking_country",',
                      '["booking_country"]')
            text = "\n".join(line for line in path.read_text(errors="ignore").splitlines()
                             if not any(m in line for m in exempt)
                             and not line.lstrip().startswith("#"))
            hits = [p for p in patterns if re.search(p, text)]
            if hits:
                offenders[str(path.relative_to(ROOT))] = hits
    assert offenders == {}, offenders


# --------------------------------------- nothing survives; the word is gone
def test_the_case_carries_no_primary_country_column():
    """There was one deliberate survivor — `Case.booking_country`, the derived
    primary. It is gone. Derived or not, it was a second place the same fact
    lived, and it kept a word the bank had stopped using alive in the schema, the
    API, the masters workbench and every audit record."""
    from cam.services.document.models import Case

    assert "exposure_countries" in Case.__table__.columns
    for name in ("booking_country", "primary_country", "country"):
        assert name not in Case.__table__.columns, name


def test_a_cases_response_states_only_the_list():
    from cam.services.document.models import Case
    case = Case(borrower_name="Acme", created_by="analyst1",
                exposure_countries=["sa", "ae"])
    body = case.to_dict()
    assert body["exposure_countries"] == ["sa", "ae"]
    assert "booking_country" not in body


def test_the_normaliser_takes_one_input_and_only_one():
    """The single-country shorthand is gone with the column: there is no second
    input for the list to disagree with."""
    import inspect

    from cam.services.document.main import _exposure_countries

    assert list(inspect.signature(_exposure_countries).parameters) == ["codes"]
    assert _exposure_countries(["sa", "ae", "eg"]) == ["sa", "ae", "eg"]
    assert _exposure_countries([]) == []


def test_no_backend_path_reads_a_primary_country():
    """Three places used to read the primary when the list was empty — two
    placeholder renderings and the checklist key. A fallback to a field that no
    longer exists is a silent "none stated" on a transaction that declared a
    country, so the fallbacks went with the field.

    This looks for READS, not for the word. The retirement machinery has to name
    what it retires — the column drop, the migration that reads the column before
    dropping it, the rejection that tells a legacy caller the field moved — and an
    exemption list of literal source lines would grow with every one of them and
    stop meaning anything. What actually breaks is an ATTRIBUTE or KEY read of a
    field that is gone, so that is what is asserted.
    """
    reads = [
        r"\.booking_country\b",                       # case.booking_country
        r"get\(\s*[\"']booking_country[\"']\s*\)",     # snap.get("booking_country")
        r"\[\s*[\"']booking_country[\"']\s*\]",        # snap["booking_country"]
        r"booking_country\s*=",                       # Case(booking_country=...)
        r"body\.booking_country",
    ]
    offenders = {}
    for module in ("orchestration/main.py", "orchestration/worker.py",
                   "document/main.py", "document/models.py",
                   "master_config/main.py", "master_config/schemas.py",
                   "audit/main.py", "output/main.py"):
        # The drop list is `["booking_country"]`, which is a subscript by shape
        # and a retirement by intent — the one line that must name the column and
        # is not reading it.
        text = "\n".join(line for line in
                         (ROOT / "src" / "cam" / "services" / module).read_text().splitlines()
                         if "drop_columns" not in line)
        hits = [pattern for pattern in reads if re.search(pattern, text)]
        if hits:
            offenders[module] = hits
    assert offenders == {}, offenders


def test_the_retirement_is_wired_in_the_right_order():
    """The column is dropped only AFTER its value has been adopted into the list.
    Reversed, the drop destroys a governed credit fact on any database that
    predates the list — silently, with no way back."""
    doc = (ROOT / "src" / "cam" / "services" / "document" / "main.py").read_text()
    assert doc.index("_adopt_retired_primary_country()") < doc.index('drop_columns(engine, "cases"')
    assert 'drop_columns(engine, "cases", ["booking_country"])' in doc
    # ...and a legacy caller is refused rather than silently obeyed
    assert "RETIRED_CASE_FIELDS" in doc


def test_the_superseded_code_list_is_retired_not_merely_replaced():
    """Renaming a master publishes a NEW key; the old item stays published unless
    it is retired — still listed in the workbench, still carried by the export
    bundle, which the import path accepts. So a rename that only publishes brings
    the old word back in every environment built from a bundle."""
    seeder = (ROOT / "scripts" / "seed_cbuae_format.py").read_text()
    assert "SUPERSEDED_CODELISTS" in seeder
    assert '"booking_country"' in seeder[seeder.index("SUPERSEDED_CODELISTS"):
                                        seeder.index("SUPERSEDED_CODELISTS") + 500]
    assert 'retire(client, a1, a2, "codelists", key, reason)' in seeder
    # the retirement goes through maker-checker like every other governed change
    import ast

    tree = ast.parse((ROOT / "scripts" / "seed_demo.py").read_text())
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == "retire"), None)
    assert fn is not None, "seed_demo has no retire() helper"
    body = ast.unparse(fn)
    assert "/retire'" in body or "/retire\"" in body, "must call the retire route"
    assert "/approve" in body, "must call the checker half"
    assert "maker" in body and "checker" in body


# ------------------------------------------------------ the segment relabel
def test_the_privileged_segment_carries_both_the_new_code_and_the_new_label():
    """Renamed in both halves. The label is what a person reads; the code is
    identity — stored on every case and the parent of ten products — so the two
    moving together is the thing to hold, and the old spelling surviving in
    either half is the failure."""
    segments = next(c for c in _seed_codelists() if c["name"] == "segment")
    labels = {e["code"]: e["label"] for e in segments["entries"]}
    assert labels == {"corporate": "Corporate Banking",
                      "institutional": "Institutional Banking",
                      "privileged": "Privileged Client Group"}


def test_every_privileged_product_follows_the_segment_to_its_new_code():
    """A product whose parent_code still said `priority` would be invisible in
    the dependent dropdown: the segment it names would no longer exist, so the
    Privileged Client Group would offer no products at all."""
    lists = {c["name"]: c for c in _seed_codelists()}
    segment_codes = {e["code"] for e in lists["segment"]["entries"]}
    assert segment_codes == {"corporate", "institutional", "privileged"}
    parents = {e.get("parent_code") for e in lists["product"]["entries"]}
    assert parents <= segment_codes, parents - segment_codes
    assert sum(1 for e in lists["product"]["entries"]
               if e.get("parent_code") == "privileged") == 10


def test_the_old_segment_code_is_gone_from_the_seed_tree():
    import json as _json
    text = (ROOT / "seed" / "codelists.json").read_text()
    assert '"priority"' not in text
    # ...and nothing else in the seed tree resurrects it
    for name in ("template.json", "sections.json"):
        assert "priority" not in _json.dumps(
            _json.loads((ROOT / "seed" / name).read_text()))
