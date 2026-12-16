"""The product ships a usable configuration, and installing it never overwrites.

The bug this closes: a bank installed the platform and got a masters store with
NOTHING in it. The transaction form showed four silently empty pickers and a
Create button that could never enable; there was no CAM format to run against.
The defaults existed — as a repository script that signs in as two dev-mode
admin accounts, which a deployment has neither of.

These tests are about the shipped configuration only. What a MEMO says under it
is every other suite's business.

Nearly every other suite runs with the install OFF (see tests/conftest.py):
they publish the masters they are about and assert on exactly those, and 167
shipped masters would change what "the published templates" means in a hundred
assertions. This file turns it on deliberately, against its own database.
"""
from __future__ import annotations

import ast
import json
import pathlib
import subprocess
import sys
import tempfile
import textwrap

import pytest

from cam.baseline.install import (BASELINE_PRINCIPAL, CHANGE_NOTE, baseline_masters,
                                  install_baseline)
from cam.common.db import make_engine, make_session_factory
from cam.services.master_config import engine as eng
from cam.services.master_config.main import _validate
from cam.services.master_config.models import Base, MasterItem, MasterVersion
from cam.services.master_config.schemas import AGENT_RULE_KEYS, GLOBAL_PROMPT_KEY

ROOT = pathlib.Path(__file__).resolve().parents[1]

# The lists the transaction form cannot be submitted without. Spelled out rather
# than derived from the shipped data, so dropping one from the data files fails
# here instead of quietly shrinking what this test checks.
INTAKE_LISTS = ("segment", "relationship", "exposure_country", "product")


@pytest.fixture
def store(tmp_path):
    """An isolated masters database with the shipped configuration installed."""
    engine = make_engine(f"sqlite:///{tmp_path / 'mc.db'}")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    tally = install_baseline(factory, _validate)
    return factory, tally


def _published(factory, mtype: str, key: str) -> dict | None:
    with factory() as db:
        item = eng.get_item(db, mtype, key)
        if not item:
            return None
        v = eng.published_version(db, item)
        return v.payload if v else None


def _versions(factory, mtype: str, key: str) -> list[tuple[int, str]]:
    with factory() as db:
        item = eng.get_item(db, mtype, key)
        if not item:
            return []
        return sorted((v.version_no, v.status) for v in eng.versions_of(db, item))


# ------------------------------------------------- a fresh platform is usable
class TestAFreshPlatformIsUsable:
    def test_every_list_the_transaction_form_needs_has_entries(self, store):
        """The reported blocker, as a test. Every one of these answered 200 with
        zero entries on a platform nobody had seeded."""
        factory, _ = store
        for key in INTAKE_LISTS:
            payload = _published(factory, "codelist", key)
            assert payload, f"no published '{key}' code list on a fresh platform"
            active = [e for e in payload["entries"] if e.get("active", True)]
            assert active, f"'{key}' is published but has no active entries"

    def test_the_dependent_product_list_resolves_against_the_shipped_segments(self, store):
        """A product whose segment does not exist disappears from the dependent
        dropdown, so the form offers a segment and then no products under it."""
        factory, _ = store
        segments = {e["code"] for e in _published(factory, "codelist", "segment")["entries"]}
        products = _published(factory, "codelist", "product")
        assert products["parent_list"] == "segment"
        orphans = sorted({e["parent_code"] for e in products["entries"]
                          if e.get("parent_code")} - segments)
        assert not orphans, f"shipped products name segments that are not shipped: {orphans}"

    def test_there_is_a_format_to_run_against(self, store):
        """Populated dropdowns with no template is still a platform that cannot
        produce a memo."""
        factory, _ = store
        with factory() as db:
            keys = eng.item_keys(db, "template")
        assert keys, "the product ships no CAM template"
        for key in keys:
            payload = _published(factory, "template", key)
            assert payload["sections"], f"template '{key}' has no sections"

    def test_every_section_the_template_names_has_a_prompt(self, store):
        """A template section with no published prompt is a section the pipeline
        cannot draft."""
        factory, _ = store
        with factory() as db:
            template_keys = eng.item_keys(db, "template")
        for tkey in template_keys:
            for row in _published(factory, "template", tkey)["sections"]:
                code = row["section_code"]
                if code.startswith("_"):
                    continue  # auto-generated trailers are built, not drafted
                assert _published(factory, "prompt", code), \
                    f"template '{tkey}' names section '{code}', which has no published prompt"

    def test_the_house_rules_and_all_seven_agents_rules_are_published(self, store):
        """Every model role's rules are a governed master (ADR-0022). Shipping six
        of seven is how the editor came to be the one ungoverned agent."""
        factory, _ = store
        assert _published(factory, "prompt", GLOBAL_PROMPT_KEY), \
            "the bank's standing rules are not published"
        for role, key in AGENT_RULE_KEYS.items():
            assert _published(factory, "prompt", key), \
                f"the {role} agent's rules are not published"

    def test_the_document_validity_rules_are_published_with_names(self, store, monkeypatch):
        """ADR-0041. Read through the service's own route, because that is what
        the document service reads: a rule that installed but did not reach the
        published read would date nothing."""
        from fastapi.testclient import TestClient

        import cam.services.master_config.main as mc
        from cam.baseline import content as fm
        from tests.conftest import make_service_headers

        factory, _ = store
        monkeypatch.setattr(mc, "SessionLocal", factory)
        with TestClient(mc.app) as c:
            rows = c.get("/api/masters/published/validities",
                         headers=make_service_headers("document")).json()
        assert len(rows) == len(fm.VALIDITY_RULES) == 12
        by_code = {r["doctype_code"]: r for r in rows}
        assert by_code["industry_report"]["doctype_name"] == "Industry Report"
        assert (by_code["industry_report"]["valid_for"], by_code["industry_report"]["unit"],
                by_code["industry_report"]["measured_from"]) == (1, "years", "period_end")
        assert all(r["doctype_name"] != r["doctype_code"] for r in rows), \
            "a warning must name a document a credit officer can read"
        assert all(r["version"] == 1 for r in rows)

    def test_the_industry_dropdown_offers_names_not_slugs(self, store):
        factory, _ = store
        with factory() as db:
            codes = eng.item_keys(db, "industry")
        assert len(codes) > 1
        for code in sorted(codes)[:5]:
            payload = _published(factory, "industry", code)
            assert payload["industry_name"] and payload["industry_name"] != code
            assert payload["sector_name"]


# ------------------------------------------- nobody approved what was shipped
class TestTheRecordSaysNobodyApprovedIt:
    def test_a_shipped_version_names_no_maker_and_no_checker(self, store):
        """Maker-checker records that one named human proposed a change and a
        different named human approved it. No human did either here, and stamping
        a plausible admin name on it would forge the one fact the control exists
        to establish."""
        factory, _ = store
        with factory() as db:
            item = eng.get_item(db, "codelist", "exposure_country")
            v = eng.published_version(db, item)
            assert v.version_no == 1
            assert v.status == "published"
            assert v.created_by == BASELINE_PRINCIPAL
            assert v.approved_by is None, "a shipped default must name no approver"
            assert v.submitted_by is None, "a shipped default must name no submitter"

    def test_the_principal_can_never_collide_with_a_username(self):
        assert ":" in BASELINE_PRINCIPAL

    def test_the_change_note_tells_an_admin_what_to_do_with_it(self, store):
        factory, _ = store
        with factory() as db:
            v = eng.published_version(db, eng.get_item(db, "codelist", "segment"))
        assert v.change_note == CHANGE_NOTE
        assert "maker-checker" in v.change_note

    def test_provenance_marks_it_so_the_workbench_can_say_so(self, store):
        """`approved_by` empty renders as a dash, which reads as a hole in the
        record rather than the accurate statement. The flag is what lets the
        workbench print the statement instead."""
        factory, _ = store
        with factory() as db:
            v = eng.published_version(db, eng.get_item(db, "codelist", "segment"))
            assert v.provenance.get("baseline"), "no baseline provenance on a shipped version"
            assert v.meta()["shipped_baseline"] is True

    def test_a_version_an_admin_publishes_is_not_marked_shipped(self, store):
        factory, _ = store
        with factory() as db:
            item = eng.get_item(db, "codelist", "segment")
            v = eng.add_version(db, item, _published(factory, "codelist", "segment"),
                                "the bank's own wording", "admin1")
            assert v.meta()["shipped_baseline"] is False
            db.rollback()


# ------------------------------------------------ installed once, never again
class TestItInstallsOnceAndNeverOverwrites:
    def test_a_second_install_creates_nothing(self, store):
        factory, first = store
        second = install_baseline(factory, _validate)
        assert first["installed"] == len(baseline_masters())
        assert first["failed"] == 0, "a shipped payload failed its own validator"
        assert second == {"installed": 0, "existing": first["installed"], "failed": 0}

    def test_no_master_gains_a_second_version_from_a_restart(self, store):
        factory, _ = store
        install_baseline(factory, _validate)
        install_baseline(factory, _validate)
        with factory() as db:
            counts = {}
            for item in db.query(MasterItem).all():
                counts[(item.mtype, item.key)] = len(eng.versions_of(db, item))
        extra = {k: n for k, n in counts.items() if n != 1}
        assert not extra, f"restarting added versions to {extra}"

    def test_an_administrators_own_version_survives_a_restart(self, store):
        """The worst failure available here: reverting the bank's configuration on
        every deployment, silently, so it looks like nothing happened."""
        factory, _ = store
        theirs = {"name": "exposure_country", "description": "the bank's own list",
                  "entries": [{"code": "ae", "label": "United Arab Emirates",
                               "active": True, "order": 1}]}
        with factory() as db:
            item = eng.get_item(db, "codelist", "exposure_country")
            v = eng.add_version(db, item, _validate(db, "codelist", "exposure_country", theirs),
                                "cut to the one country the bank lends in", "admin1")
            eng.submit(db, v, "admin1")
            eng.approve(db, item, v, "admin2")
            db.commit()

        install_baseline(factory, _validate)

        published = _published(factory, "codelist", "exposure_country")
        assert [e["code"] for e in published["entries"]] == ["ae"], \
            "the shipped default overwrote the bank's own list"
        assert _versions(factory, "codelist", "exposure_country") == [(1, "retired"),
                                                                     (2, "published")]

    def test_a_list_the_bank_withdrew_does_not_come_back(self, store):
        """Existence is checked on the ITEM, not on whether anything is published.
        A retired master has an item and no published version — re-appearing after
        a restart would be the platform arguing with the bank about its own
        vocabulary."""
        factory, _ = store
        with factory() as db:
            item = eng.get_item(db, "codelist", "currency")
            v = eng.published_version(db, item)
            eng.request_retire(db, item, v, "admin1", "the bank prices in AED only")
            eng.approve_retire(db, item, v, "admin2")
            db.commit()
        assert _published(factory, "codelist", "currency") is None

        install_baseline(factory, _validate)

        assert _published(factory, "codelist", "currency") is None, \
            "the shipped default resurrected a list the bank withdrew"
        assert _versions(factory, "codelist", "currency") == [(1, "retired")]

    def test_a_master_a_later_release_adds_installs_on_its_own(self, store):
        """A key that has never existed installs; everything the bank has is left
        alone. That is what makes an upgrade need no migration."""
        factory, _ = store
        with factory() as db:
            item = eng.get_item(db, "codelist", "review_type")
            db.delete(eng.published_version(db, item))
            db.delete(item)
            db.commit()
        assert _published(factory, "codelist", "review_type") is None

        tally = install_baseline(factory, _validate)
        assert tally["installed"] == 1
        assert _published(factory, "codelist", "review_type")


# --------------------------------------------- a bad default is not fatal
class TestAFailureIsSkippedNotFatal:
    def test_a_payload_the_api_would_refuse_is_skipped_and_the_rest_install(
            self, tmp_path, monkeypatch):
        """A service that refuses to start because one payload is malformed takes
        the whole platform down; the gap it would have left is visible on the
        intake screen, which names the missing lists."""
        good = baseline_masters()
        monkeypatch.setattr("cam.baseline.install.baseline_masters",
                            lambda: [*good, ("codelist", "broken", {"entries": "not a list"})])
        engine = make_engine(f"sqlite:///{tmp_path / 'mc.db'}")
        Base.metadata.create_all(engine)
        factory = make_session_factory(engine)

        tally = install_baseline(factory, _validate)

        assert tally["failed"] == 1
        assert tally["installed"] == len(good)
        assert _published(factory, "codelist", "broken") is None
        for key in INTAKE_LISTS:
            assert _published(factory, "codelist", key), \
                f"one bad payload cost us '{key}'"

    def test_every_shipped_payload_passes_the_api_s_own_validator(self, store):
        """`make seed-check` as a test, so a malformed default is caught in CI
        rather than as a warning in one deployment's log."""
        _factory, tally = store
        assert tally["failed"] == 0


# ------------------------------------------------- the switch actually works
class TestTheSwitch:
    def test_the_service_installs_at_startup_and_a_restart_adds_nothing(self, tmp_path):
        """Drives the REAL app in a subprocess with its own data directory.

        A subprocess because the service resolves its database from the
        environment at import: in-process this would either install 167 masters
        into the shared test database or test a hand-built session factory rather
        than the service's own wiring. Asserting on `install_baseline` alone would
        pass with the call removed from `startup()` — which is the whole feature.
        """
        script = textwrap.dedent("""
            import json, os, sys, warnings
            warnings.filterwarnings("ignore")
            os.environ["CAM_DATA_DIR"] = sys.argv[1]
            os.environ["CAM_JWT_SECRET"] = "a-test-secret-of-sufficient-length"
            os.environ["CAM_INSTALL_BASELINE_MASTERS"] = sys.argv[2]
            from fastapi.testclient import TestClient
            from cam.services.master_config import main as mc
            from cam.common.security import create_user_token
            tok, _ = create_user_token(mc.settings, sub="u", username="admin1",
                                       display_name="a", roles=["business_admin"])
            h = {"Authorization": f"Bearer {tok}"}
            out = []
            for _ in range(2):                      # start, then restart
                with TestClient(mc.app) as c:
                    lists = {k: len(c.get(f"/api/masters/published/codelist/{k}",
                                          headers=h).json()["entries"])
                             for k in ("segment", "relationship", "exposure_country",
                                       "product")}
                    templates = [t["key"] for t in
                                 c.get("/api/masters/published/templates",
                                       headers=h).json()]
                    items = c.get("/api/masters/codelists", headers=h).json()
                out.append({"lists": lists, "templates": templates,
                            "versions": {i["key"]: i["latest_version"] for i in items},
                            "on_baseline": {i["key"]: i["on_shipped_baseline"]
                                            for i in items}})
            print("RESULT" + json.dumps(out))
        """)

        def run(data_dir: str, flag: str) -> list[dict]:
            proc = subprocess.run([sys.executable, "-c", script, data_dir, flag],
                                  capture_output=True, text=True, timeout=300,
                                  cwd=str(ROOT))
            assert "RESULT" in proc.stdout, f"subprocess failed:\n{proc.stdout}\n{proc.stderr}"
            return json.loads(proc.stdout.split("RESULT", 1)[1].splitlines()[0])

        on = run(str(tmp_path / "on"), "true")
        assert all(n > 0 for n in on[0]["lists"].values()), on[0]["lists"]
        assert on[0]["templates"], "the app started with no template published"
        assert all(v == 1 for v in on[0]["versions"].values())
        assert all(on[0]["on_baseline"].values()), "the workbench cannot see the defaults"
        # the restart is the point: same versions, nothing added
        assert on[1]["versions"] == on[0]["versions"], "a restart re-published the defaults"

        off = run(str(tmp_path / "off"), "false")
        assert all(n == 0 for n in off[0]["lists"].values()), \
            f"the install ran with the switch off: {off[0]['lists']}"
        assert off[0]["templates"] == []


# ---------------------------------------------- one source of shipped content
class TestOneSourceOfTruth:
    def test_the_data_files_travel_inside_the_wheel(self):
        """Without this the files stay in `seed/`, which is not in the wheel, and
        a deployment installs a platform that cannot find its own defaults. The
        entry is asserted literally rather than read from a constant, so removing
        it fails here."""
        text = (ROOT / "pyproject.toml").read_text()
        assert "[tool.hatch.build.targets.wheel.force-include]" in text
        assert '"seed" = "cam/baseline_data"' in text

    def test_the_loader_prefers_the_packaged_copy(self):
        """A source checkout reads `seed/`; a wheel reads `cam/baseline_data`.
        Order matters: a deployment that happened to sit beside a checkout must
        run on what it shipped."""
        source = (ROOT / "src" / "cam" / "baseline" / "content.py").read_text()
        packaged_at = source.index('"baseline_data"')
        repo_at = source.index('/ "seed"')
        assert packaged_at < repo_at

    def test_the_seeder_and_the_checker_publish_what_the_service_installs(self):
        """All three used to derive the payloads separately, and it cost two real
        bugs: `uses_rac_parameters` and then `checks` were each absent from the
        seeder's body while present in the loader, and because both default to a
        benign value the sections published silently without them — every section
        with the generic critics and no structural verification."""
        for name in ("scripts/seed_cbuae_format.py", "scripts/check_seed.py"):
            text = (ROOT / name).read_text()
            assert "baseline_masters" in text, f"{name} does not use the shipped list"
            # Dict KEYS, not a substring of the file: both scripts discuss the two
            # bugs in prose, and a text search would fire on the explanation.
            keys = {k.value for node in ast.walk(ast.parse(text))
                    if isinstance(node, ast.Dict)
                    for k in node.keys
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            rebuilt = keys & {"uses_rac_parameters", "uses_industry_kpis", "prompt_text",
                              "industry_name", "synonyms"}
            assert not rebuilt, \
                f"{name} builds a master payload of its own again: {sorted(rebuilt)}"

    def test_the_shipped_set_has_no_duplicate_keys(self):
        """Two entries for one key means the second silently loses: the first
        installs, and the second is skipped as already existing."""
        seen = [(mtype, key) for mtype, key, _p in baseline_masters()]
        duplicates = {k for k in seen if seen.count(k) > 1}
        assert not duplicates, f"the shipped set names these twice: {duplicates}"

    def test_a_reference_is_shipped_before_whatever_names_it(self):
        """Validation is real, so the order is load-bearing: a dependent code list
        is refused before its parent exists, and a prompt variant before the
        section it overrides."""
        order = [(mtype, key) for mtype, key, _p in baseline_masters()]
        positions = {k: i for i, k in enumerate(order)}
        for mtype, key, payload in baseline_masters():
            if mtype == "codelist" and payload.get("parent_list"):
                assert positions[("codelist", payload["parent_list"])] < positions[(mtype, key)], \
                    f"'{key}' is shipped before its parent list"
            if mtype == "validity":
                # a rule is validated against the doctype it names
                assert positions[("doctype", payload["doctype_code"])] < positions[(mtype, key)], \
                    f"the validity rule '{key}' is shipped before its document type"
