"""The defaults are data now, so the guards move to the data.

Holding the masters as Python literals meant a malformed default was a syntax
error and a missing one was an ImportError — crude, but immediate. Data has no
such backstop: a JSON file with a typo'd section code loads fine and fails later
as a 422 half-way through a seed, on an item nobody edited.

So the loaders refuse rather than publish, and these tests pin what they refuse.
Each writes a deliberately broken seed tree into tmp_path and asserts the loader
stops, because a guard nobody has seen fire is a guard nobody can trust.
"""
from __future__ import annotations

import importlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEED = ROOT / "seed"


# The loaders are ordinary package modules now — they used to live in scripts/
# and needed that directory on sys.path to import at all, which is the same
# reason a deployment could not run them.
@pytest.fixture(scope="module")
def masters():
    return importlib.import_module("cam.baseline.content")


@pytest.fixture(scope="module")
def prompts():
    return importlib.import_module("cam.baseline.prompts")


# ------------------------------------------------- criticality is on the list
def test_critical_documents_come_from_the_banks_own_list(masters):
    """The ask this file exists for. `required_doc_types` used to be four codes
    typed on the template, unconnected to the document list they name — so
    withdrawing a document from the list left the platform demanding it, and
    nothing said so."""
    assert masters.CRITICAL_DOCTYPES, "no document is marked critical"
    off_list = set(masters.CRITICAL_DOCTYPES) - set(masters.BANK_DOCUMENT_LIST)
    assert off_list == set(), off_list


def test_the_template_reads_its_required_set_from_the_document_list(prompts, masters):
    """Not a copy that happens to agree — the same list."""
    assert prompts.TEMPLATE["payload"]["required_doc_types"] == masters.CRITICAL_DOCTYPES
    # ...and it is not authored on the template, so the two cannot diverge
    authored = json.loads((SEED / "template.json").read_text())
    assert "required_doc_types" not in authored


def test_the_critical_set_is_ordered_by_the_banks_own_list(masters):
    """A reader comparing the completeness panel against the list they supplied
    should find them in the same order."""
    order = {code: i for i, code in enumerate(masters.BANK_DOCUMENT_LIST)}
    positions = [order[c] for c in masters.CRITICAL_DOCTYPES]
    assert positions == sorted(positions)


def test_the_doctypes_off_the_banks_list_are_the_platforms_own(masters):
    """Two reasons a doctype exists that the bank did not name. `rac_criteria`
    because risk-acceptance criteria became an upload (ADR-0010) and an upload
    needs a doctype; the seven retrieval types because the retrieval service
    files each published document it fetches AS one, and a file with no type is
    counted nowhere. None may be critical: the bank did not ask for them, so a
    run cannot be blocked on one. `industry_report` is the industry library's
    type (ruling R7), off the list for the same reason."""
    extra = set(masters.DOCTYPES) - set(masters.BANK_DOCUMENT_LIST)
    retrieved = {"interim_report", "results_announcement", "investor_presentation",
                 "earnings_call", "governance_report", "credit_rating", "prospectus",
                 "industry_report"}
    assert extra == {"rac_criteria"} | retrieved
    assert not retrieved & set(masters.CRITICAL_DOCTYPES)
    assert "rac_criteria" not in masters.CRITICAL_DOCTYPES
    assert len(masters.BANK_DOCUMENT_LIST) == 24


# ----------------------------------------------------- the tree is coherent
def test_every_ordered_section_has_a_prompt_file_and_the_reverse(prompts):
    rows = {r["section_code"] for r in prompts.TEMPLATE["payload"]["sections"]}
    files = {p.stem for p in (SEED / "prompts").glob("*.md")}
    assert rows == files, {"ordered but no prompt": sorted(rows - files),
                           "prompt but not ordered": sorted(files - rows)}
    assert {s["section_code"] for s in prompts.SECTIONS} == rows


def test_no_prompt_file_carries_trailing_blank_lines():
    """Invisible on the page, and it travels into every diff and the prompt
    store. The loader strips it; this keeps the files themselves clean."""
    fat = [p.name for p in sorted((SEED / "prompts").glob("*.md"))
           if p.read_text() != p.read_text().rstrip("\n") + "\n"]
    assert fat == []


def test_section_subjects_come_from_the_template_rows(prompts):
    """They used to be a second dict keyed by section code, applied to the rows
    at import — so a section renamed in one place silently took the default in
    the other."""
    assert set(prompts.SECTION_SUBJECTS) == {
        r["section_code"] for r in prompts.TEMPLATE["payload"]["sections"]}
    for row in prompts.TEMPLATE["payload"]["sections"]:
        assert prompts.SECTION_SUBJECTS[row["section_code"]] == (row["subject"],
                                                                row["commentary"])


def test_the_defaults_are_not_authored_in_python(masters):
    """The point of the move. If a default creeps back into a literal, the file
    grows and this fails."""
    for path in (ROOT / "src" / "cam" / "baseline" / "content.py",
                 ROOT / "src" / "cam" / "baseline" / "prompts.py"):
        text = path.read_text()
        assert len(text) < 20_000, (f"{path.name} is {len(text)} bytes — is a default "
                                    f"authored in it?")
    # and the seed tree is where they live
    assert len(list((SEED / "prompts").glob("*.md"))) == 26
    assert (SEED / "README.md").exists()


# --------------------------------------------- the guards actually fire
def _broken_seed(tmp_path: pathlib.Path, mutate) -> subprocess.CompletedProcess:
    """Copy the real seed tree, break it, and import the loaders in a subprocess.

    A subprocess because both loaders read their data at import: reloading them
    in-process would leave whichever module imported first holding the real tree.
    """
    shutil.copytree(SEED, tmp_path / "seed")
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    mutate(tmp_path / "seed")
    script = textwrap.dedent("""
        import sys
        sys.path.insert(0, sys.argv[1] + "/scripts")
        sys.path.insert(0, sys.argv[2] + "/src")
        import cam.baseline.content, cam.baseline.prompts   # noqa: F401
        print("LOADED")
    """)
    # CAM_BASELINE_DATA_DIR is what points the loader at the BROKEN copy. Without
    # it the packaged loader resolves the real tree relative to its own file and
    # every mutation below would load cleanly — the tests would pass by reading
    # data they had not broken.
    env = {**os.environ, "CAM_BASELINE_DATA_DIR": str(tmp_path / "seed")}
    return subprocess.run([sys.executable, "-c", script, str(tmp_path), str(ROOT)],
                          capture_output=True, text=True, timeout=120, env=env)


def _mark_critical(seed: pathlib.Path, code: str) -> None:
    path = seed / "doctypes.json"
    data = json.loads(path.read_text())
    for d in data["doctypes"]:
        if d["code"] == code:
            d["critical"] = True
    path.write_text(json.dumps(data))


def _edit_validities(seed: pathlib.Path, change) -> None:
    path = seed / "validities.json"
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


@pytest.mark.parametrize("label,mutate,expected", [
    ("a critical document that is not on the bank's list",
     lambda seed: _mark_critical(seed, "rac_criteria"),
     "must come from the bank's own document list"),
    ("nothing marked critical",
     lambda seed: seed.joinpath("doctypes.json").write_text(json.dumps({
         **json.loads(seed.joinpath("doctypes.json").read_text()),
         "doctypes": [{**d, "critical": False} for d in
                      json.loads(seed.joinpath("doctypes.json").read_text())["doctypes"]]})),
     "marks no document critical"),
    ("a prompt file deleted from under an ordered section",
     lambda seed: seed.joinpath("prompts/p2_financial_analysis.md").unlink(),
     "seed data missing"),
    ("a section ordered with no prompt master",
     lambda seed: seed.joinpath("template.json").write_text(json.dumps({
         **json.loads(seed.joinpath("template.json").read_text()),
         "sections": json.loads(seed.joinpath("template.json").read_text())["sections"]
         + [{"order": 99, "section_code": "p9_invented", "part": "PART I",
             "mandatory": True, "include_if_doctype": None, "length_guidance": "",
             "fixed_format": False, "depends_on": [], "depends_on_all": False,
             "subject": "transaction", "commentary": "combined"}]})),
     "no prompt master"),
    ("a section grounding on a document type that does not exist",
     lambda seed: seed.joinpath("sections.json").write_text(json.dumps(
         [{**s, "source_doc_types": s["source_doc_types"] + ["nonexistent_doc"]}
          if s["section_code"] == "p2_financial_analysis" else s
          for s in json.loads(seed.joinpath("sections.json").read_text())])),
     "document types that do not exist"),
    ("a dependency on a section the template does not carry",
     lambda seed: seed.joinpath("template.json").write_text(json.dumps({
         **json.loads(seed.joinpath("template.json").read_text()),
         "sections": [{**r, "depends_on": ["p9_ghost"]} if r["order"] == 1 else r
                      for r in json.loads(
                          seed.joinpath("template.json").read_text())["sections"]]})),
     "depend on sections the template does not carry"),
    ("a product naming a segment the code list does not carry",
     lambda seed: seed.joinpath("codelists.json").write_text(json.dumps(
         [{**c, "entries": c["entries"] + [{"code": "x", "label": "X",
                                            "parent_code": "no_such_segment"}]}
          if c["name"] == "product" else c
          for c in json.loads(seed.joinpath("codelists.json").read_text())])),
     "segments that the segment code list does not carry"),
    ("sector metrics for an industry the taxonomy does not carry",
     lambda seed: seed.joinpath("kpis.json").write_text(json.dumps({
         **json.loads(seed.joinpath("kpis.json").read_text()),
         "sectors": {**json.loads(seed.joinpath("kpis.json").read_text())["sectors"],
                     "not_an_industry": [{"name": "X", "formula": "a/b", "unit": "x"}]}})),
     "industries the taxonomy does not carry"),
    ("a retired doctype re-pointed at a code that does not exist",
     lambda seed: seed.joinpath("doctypes.json").write_text(json.dumps({
         **json.loads(seed.joinpath("doctypes.json").read_text()),
         "superseded": {**json.loads(
             seed.joinpath("doctypes.json").read_text())["superseded"],
             "old_thing": "vanished_doctype"}})),
     "re-pointed at codes that do not exist"),
    ("malformed JSON",
     lambda seed: seed.joinpath("industries.json").write_text("[{,]"),
     "industries.json"),
    ("a validity rule for a document type that does not exist",
     lambda seed: _edit_validities(seed, lambda v: v["rules"].append(
         {"doctype_code": "no_such_doc", "valid_for": 1, "unit": "years",
          "measured_from": "received", "note": ""})),
     "validities.json names document types that do not exist"),
    ("a document type given two validity rules",
     lambda seed: _edit_validities(seed, lambda v: v["rules"].append(
         {**next(r for r in v["rules"] if r["doctype_code"] == "industry_report"),
          "valid_for": 2})),
     "validities.json gives these document types more than one rule"),
    ("a document type given both a validity rule and no rule",
     lambda seed: _edit_validities(seed, lambda v: v["no_rule"].update(
         {"industry_report": "contradicts the rule"})),
     "validities.json gives these document types both a rule and no rule"),
])
def test_the_loader_refuses_a_broken_seed_tree(tmp_path, label, mutate, expected):
    result = _broken_seed(tmp_path, mutate)
    assert "LOADED" not in result.stdout, f"{label}: loaded a broken tree"
    assert expected in result.stderr, f"{label}: unexpected failure\n{result.stderr[-2000:]}"


def test_the_real_seed_tree_loads(tmp_path):
    """The control. Without it every case above would pass on a copy step that
    silently failed."""
    result = _broken_seed(tmp_path, lambda seed: None)
    assert "LOADED" in result.stdout, result.stderr[-2000:]


def test_a_tree_without_validities_json_loads_with_no_rules(tmp_path):
    """A bank's own CAM_BASELINE_DATA_DIR written before document validity
    existed has no such file. Refusing to start would make every upgrade break
    that bank's starting configuration (ADR-0023 §3); absent means no rules
    shipped, so nothing expires until the bank publishes one."""
    shutil.copytree(SEED, tmp_path / "seed")
    (tmp_path / "seed" / "validities.json").unlink()
    script = ("import cam.baseline.content as fm; "
              "print('RULES', len(fm.VALIDITY_RULES), len(fm.NO_VALIDITY_RULE))")
    env = {**os.environ, "CAM_BASELINE_DATA_DIR": str(tmp_path / "seed"),
           "PYTHONPATH": str(ROOT / "src")}
    result = subprocess.run([sys.executable, "-c", script], capture_output=True,
                            text=True, timeout=120, env=env)
    assert "RULES 0 0" in result.stdout, result.stderr[-2000:]


# ---------------------------------------------- document validity defaults
def _validities():
    return json.loads((SEED / "validities.json").read_text())


def test_industry_reports_ship_valid_for_one_year_from_their_period(masters):
    """The user's own example, and the rule the industry library's staleness
    follows once the retrieval hook is in."""
    rule = next(r for r in masters.VALIDITY_RULES if r["doctype_code"] == "industry_report")
    assert (rule["valid_for"], rule["unit"], rule["measured_from"]) == (1, "years", "period_end")


def test_every_document_type_is_classified_exactly_once(masters):
    """A doctype in neither list is not refused by the loader (Decided D8), but it
    is a decision nobody made: "never expires" by omission looks the same as
    "never expires" by policy. So it fails here, and check_seed prints it."""
    ruled = [r["doctype_code"] for r in masters.VALIDITY_RULES]
    deliberate = list(masters.NO_VALIDITY_RULE)
    assert sorted(ruled + deliberate) == sorted(masters.DOCTYPES), {
        "unclassified": sorted(set(masters.DOCTYPES) - set(ruled) - set(deliberate))}
    assert all(reason.strip() for reason in masters.NO_VALIDITY_RULE.values())


def test_every_shipped_rule_says_it_is_illustrative():
    """The defaults are a starting point, not the bank's credit policy. A note that
    did not say so would read, on the workbench, as a policy someone approved."""
    for rule in _validities()["rules"]:
        assert rule["note"].startswith("Illustrative default — set to the bank's credit "
                                       "policy."), rule["doctype_code"]
        assert len(rule["note"]) <= 500, (rule["doctype_code"], len(rule["note"]))
    readme = " ".join((SEED / "README.md").read_text().split())   # wrapping is not wording
    assert "## Document validity" in readme
    assert "illustrative defaults the bank should set to its own credit policy" in readme


# ------------------------------------------------- the offline validator
def test_the_seed_checker_accepts_the_shipped_defaults():
    """`make seed-check` runs the API's own validator over every payload. If the
    shipped defaults do not pass it, `make seed` fails part-way through."""
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_seed.py")],
                            capture_output=True, text=True, cwd=ROOT, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "every payload validates exactly as the API would accept it" in result.stdout
    assert "document validity: 12 rules; 21 types deliberately never expire" in result.stdout
    assert "not yet classified" not in result.stdout
