"""A form that cannot be submitted must SAY why.

THE BUG. Every service started and nothing was published: each code list answered
HTTP 200 with zero entries, there were no industries and no template. The New
Transaction form rendered four silently empty pickers — segment, relationship,
exposure country, product — and a Create button that could never enable, because
all four are required and none has a free-text fallback. The only signal was a
line under one field reading "No published exposure_country code list — ask an
admin", which does not say the platform is unconfigured, does not say what to ask
for, and is invisible unless the reader scrolls to that field. It was reported as
"there is no master or any input for exposure country", which is exactly how it
looks from the outside.

**The product now installs these lists itself** (ADR-0023,
`tests/test_shipped_baseline.py`), so the state this banner describes is no longer
what a fresh platform looks like. It is still reachable three ways, and all three
are worth explaining rather than leaving as an empty dropdown: the bank RETIRED a
list deliberately, the install was switched off, or a payload failed validation at
install time and was skipped. What is tested here is the EXPLANATION — that the
banner names the lists, agrees with the submit gate, waits for the fetch, and
speaks to the analyst who sees it rather than to a developer.
"""
from __future__ import annotations

import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
INTAKE = ROOT / "frontend" / "src" / "pages" / "cases" / "NewTransactionPage.tsx"


def _seed_codelists() -> dict[str, list]:
    data = json.loads((ROOT / "seed" / "codelists.json").read_text())
    return {c["name"]: c["entries"] for c in data}


# --------------------------------------------------- the data exists to be seeded
def test_the_default_masters_carry_every_list_intake_requires():
    """The lists are in the shipped data, which is what made the failure a WIRING
    bug rather than a missing-data one — and why the fix was to install them rather
    than to author them. That the INSTALL publishes them is
    tests/test_shipped_baseline.py; this is the data it reads."""
    lists = _seed_codelists()
    for key in ("segment", "relationship", "exposure_country", "product"):
        assert lists.get(key), f"seed/codelists.json has no usable '{key}' list"


def test_exposure_country_is_seeded_with_real_countries():
    entries = _seed_codelists()["exposure_country"]
    codes = {e["code"] for e in entries}
    assert len(codes) >= 5, codes
    # two-letter ISO codes, lowercased, as every other country surface uses
    assert all(re.fullmatch(r"[a-z]{2}", c) for c in codes), sorted(codes)
    assert all(e.get("label") for e in entries), entries


# ------------------------------------------- the product installs them itself
def test_no_stack_script_seeds_masters_behind_a_marker_file():
    """The first fix for this bug was a dev-mode-only seed in run_stack.py, guarded
    by a marker in the data directory. It made `make stack` work and left the
    reported problem — a real installation with empty dropdowns — exactly where it
    was, because the seeder it shelled out to signs in as two accounts that only
    exist in dev mode.

    It is now the master-config service's own job, in every mode, per master
    (ADR-0023). This asserts the old shape has not crept back: a marker file is one
    flag for 167 masters, so a release that adds a list cannot install it and one
    failed payload marks the whole set done."""
    for name in ("run_stack.py", "launch.py"):
        src = (ROOT / "scripts" / name).read_text()
        assert "seed_defaults_in_dev" not in src, f"{name} seeds masters again"
        assert ".masters-seeded" not in src, f"{name} is marker-guarding a seed again"


def test_the_service_installs_the_configuration_rather_than_a_script():
    """The wiring, at its one call site. Asserted here as well as in
    test_shipped_baseline.py because this file is where the bug was reported."""
    src = (ROOT / "src" / "cam" / "services" / "master_config" / "main.py").read_text()
    assert "install_baseline(SessionLocal, _validate, settings)" in src
    startup = src[src.index("def startup()"):src.index("def _mtype(")]
    assert "install_baseline" in startup, "the install is not wired into startup"
    # in EVERY mode — the whole point is that a deployment gets it too
    assert "args.dev" not in startup and "dev_mode" not in startup


# ------------------------------------ the form explains itself when it cannot work
def test_the_form_names_every_list_it_cannot_fall_back_from():
    """The banner's list and the submit gate must agree. A required picker missing
    from the banner is a dead end with no explanation; a field IN the banner that
    is not actually required would send the reader chasing a non-problem."""
    page = INTAKE.read_text()
    missing = page[page.index("const missingLists = ("):page.index("const nothingPublished")]
    for label, key in (("Segment", "segment"), ("Relationship", "relationship"),
                       ("Exposure country", "exposure_country"), ("Product", "product")):
        assert f"['{label}', '{key}'" in missing, key

    gate = page[page.index("const canCreate ="):page.index("const create = async")]
    # every list named in the banner is genuinely required to submit
    assert "!!form.segment" in gate
    assert "!!form.relationship" in gate
    assert "form.exposure_countries.length > 0" in gate
    assert "form.products.length > 0" in gate
    # ...and industry is deliberately NOT in the banner, because it degrades to a
    # free-text code rather than blocking
    assert "'industry'" not in missing and '"industry"' not in missing
    assert "no published industries found" in page


def test_the_notice_waits_for_the_lists_to_load():
    """`[]` means both "not fetched yet" and "fetched and empty". Without a loaded
    flag the banner flashes on every page load, which teaches the reader to ignore
    it."""
    page = INTAKE.read_text()
    assert "const [listsLoaded, setListsLoaded] = useState(false)" in page
    assert "setListsLoaded(true)" in page
    assert "{listsLoaded && missingLists.length ?" in page


def test_the_notice_tells_the_reader_what_to_ask_for_and_who_to_ask():
    """The reader of this page holds `case:create`, which only an analyst has — so
    they cannot publish a master themselves. A message that does not name the
    lists leaves them unable to make a useful request."""
    page = INTAKE.read_text()
    banner = page[page.index('className="banner banner-error unconfigured"'):]
    banner = banner[:banner.index("</div>\n      ) : null}")]
    assert "No code lists are published" in banner
    assert "business administrator" in banner
    assert "Masters" in banner
    # each missing list is named with its KEY, which is what an admin searches for
    assert "{key}" in banner and "(" in banner


@pytest.mark.parametrize("phrase", [
    "make seed",
    "run_stack",
    "scripts/",
])
def test_the_notice_gives_a_bank_user_no_shell_commands(phrase):
    """A developer rarely sees this message — the product installs its own
    configuration. The reader who does see it is an analyst at a bank, for whom a
    make target is noise, and who could not run one against the deployment
    anyway."""
    page = INTAKE.read_text()
    banner = page[page.index('className="banner banner-error unconfigured"'):]
    banner = banner[:banner.index("</div>\n      ) : null}")]
    assert phrase not in banner
