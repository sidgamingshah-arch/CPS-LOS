"""Which template a run lays its spread out on when the caller pins none.

NOW: the ONE template with a line-item set in force, else the run is refused (`template_required`).
The history below is why the default stopped being the shipped template; it has since stopped
being "the latest one stored" too, because that let an unconfigured upload become every run's spread.

THE DEFAULT USED TO BE THE SHIPPED TEMPLATE, and that is the defect this module exists for. A run
that pinned nothing resolved against ``shipped_template_key()``, so an uploaded template never became
the default — it had to be pinned on every single run, and any run where that was forgotten laid the
figures out on the shipped HKFRS grid instead. It succeeded, so nothing said otherwise.

Reported by the person it happened to: a template and a 400-concept rulebook uploaded and tested
against for days, while runs that omitted the pin were reading neither.

WHY THIS IS A DEFAULT AND NOT THE SUBSTITUTION THIS CODEBASE REMOVED. ``_template_for_run`` has no
read-time fallback, deliberately: a payload that serves template-derived findings above a band saying
"no template was attached" is self-contradictory, and findings attributed to a template the analyst
never chose are worse than absent ones. That invariant is untouched and the tests below hold it.

What changed is WHEN the question is answered. The template is resolved once, when the run is
created, and PINNED ON THE RUN — the same standard the rulebook default already meets. So the run
records which template shaped its spread, the rulebook record names that template, the screen shows
it, and the analyst can pin a different one. Nothing is guessed at read time.
"""
from __future__ import annotations

import json

import pytest

from tests.fixtures.generate import make_unmapped_row_pdf

pytest.importorskip("fitz")
pytest.importorskip("reportlab")


@pytest.fixture(autouse=True)
def _leave_no_template_behind():
    """Remove every template this module publishes, after each test.

    NOT HOUSEKEEPING — the suite's database is session-scoped, and the behaviour under test here is
    that THE LATEST STORED TEMPLATE IS THE DEFAULT. A template left behind is therefore the default
    for every test that runs afterwards, and this module's first draft broke 35 unrelated tests
    exactly that way.

    Worth stating plainly, because it is a property of the feature and not of the tests: the default
    is global mutable state. Publishing a template changes what the next run of every OTHER document
    lays its spread out on. That is what "latest wins" means, and it is the reason a run pins the
    resolved id at creation rather than resolving it again at read time — an existing spread keeps
    the template it was built on no matter what is published later.
    """
    from app.db.base import SessionLocal
    from app.db.models import TemplateVersion

    with SessionLocal() as session:
        before = {r.id for r in session.query(TemplateVersion).all()}
    yield
    with SessionLocal() as session:
        for row in session.query(TemplateVersion).all():
            if row.id not in before:
                session.delete(row)
        session.commit()


def _publish_template(client, key: str, *, name: str = "") -> dict:
    """A second template under its own key, cloned from the shipped definition.

    Cloned rather than hand-built because the point is which template is CHOSEN, not whether an
    unusual definition parses — and ``POST /templates`` validates what it is given, so a skeleton
    would be refused at the door for reasons that have nothing to do with this module.
    """
    shipped = client.get("/api/v1/templates").json()[0]
    definition = json.loads(json.dumps(
        client.get(f"/api/v1/templates/{shipped['id']}").json()["definition"]))
    definition["template_key"] = key
    definition["name"] = name or key
    r = client.post("/api/v1/templates",
                    json={"template_key": key, "name": name or key, "definition": definition})
    assert r.status_code == 201, r.text
    return r.json()


def _run(client, options: dict | None = None) -> dict:
    doc_id = client.post("/api/v1/documents",
                         files={"file": ("bs.pdf", make_unmapped_row_pdf(),
                                         "application/pdf")}).json()["id"]
    client.post(f"/api/v1/documents/{doc_id}/extractions", json=options or {})
    return client.get(f"/api/v1/documents/{doc_id}/run").json()


def _stored(run_id: str) -> tuple:
    """(column, option, template_key) for a run, read off the ROW.

    The served payload does not expose either id — deliberately, it serves the template's CONTENT
    (`statements`) rather than its identity — so the contract this module is about lives on the row,
    which is exactly where ``_run_template_id`` reads it.
    """
    from app.db.base import SessionLocal
    from app.db.models import ExtractionRun, TemplateVersion

    with SessionLocal() as session:
        run = session.get(ExtractionRun, run_id)
        col = run.template_version_id
        opt = (run.options or {}).get("template_version_id")
        row = session.get(TemplateVersion, col) if col else None
        return col, opt, (row.template_key if row is not None else None)


# --- the default -----------------------------------------------------------------------------------

def _named_default(monkeypatch, key: str) -> None:
    """Pin ``[extraction] default_template_key`` for one test. The CPS copy's config.toml names
    one (``output_csv_indas_v1``); a test about either rule says which it is about rather than
    inherit whichever way the deployment points."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings().extraction, "default_template_key", key)


def test_a_run_that_pins_nothing_is_refused_when_several_templates_are_configured(client,
                                                                                   monkeypatch):
    """NO FALLBACK TO THE NEWEST TEMPLATE. The shipped data puts three templates in force, so an
    unpinned run has no single default — it is refused with a plain error naming them, rather than
    laid out on whichever template was stored last. (With no deployment-named default.)"""
    _named_default(monkeypatch, "")
    _publish_template(client, "my_csv_spread", name="My CSV spread")
    doc_id = client.post("/api/v1/documents",
                         files={"file": ("bs.pdf", make_unmapped_row_pdf(),
                                         "application/pdf")}).json()["id"]
    r = client.post(f"/api/v1/documents/{doc_id}/extractions", json={})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "template_required"
    assert len(detail["configured_templates"]) > 1
    assert "Choose a template" in detail["message"]


def test_an_unconfigured_template_published_last_is_not_the_default(client, monkeypatch):
    """The template stored LAST used to be every unpinned run's spread. A template with no line-item
    set in force cannot be mapped against, so it is never the default."""
    from app.api.routes.extractions import resolve_template_id
    from app.db.base import SessionLocal

    _named_default(monkeypatch, "")
    _publish_template(client, "first_spread")
    _publish_template(client, "second_spread")
    with SessionLocal() as session:
        assert resolve_template_id(session, None, None) is None


def test_a_named_default_template_decides_an_unpinned_run(client, monkeypatch):
    """``[extraction] default_template_key`` names the template an unpinned run uses when several
    have a set in force — the CPS copy ships ``output_csv_indas_v1`` — so a fresh install's first
    run is not refused, and the run, the template list and the configuration all agree on it."""
    from app.api.routes.extractions import resolve_template_id
    from app.db.base import SessionLocal
    from app.db.models import TemplateVersion

    _named_default(monkeypatch, "output_csv_indas_v1")
    _publish_template(client, "unconfigured_newest")
    with SessionLocal() as session:
        tid = resolve_template_id(session, None, None)
        assert session.get(TemplateVersion, tid).template_key == "output_csv_indas_v1"
    defaults = [r for r in client.get("/api/v1/templates").json() if r.get("is_default")]
    assert [r["id"] for r in defaults] == [tid]

    doc_id = client.post("/api/v1/documents",
                         files={"file": ("bs.pdf", make_unmapped_row_pdf(),
                                         "application/pdf")}).json()["id"]
    r = client.post(f"/api/v1/documents/{doc_id}/extractions", json={})
    assert r.status_code == 202, r.text
    assert r.json()["rulebook"]["target_template_key"] == "output_csv_indas_v1"
    col, opt, key = _stored(r.json()["run_id"])
    assert col == opt == tid and key == "output_csv_indas_v1"


def test_a_named_default_with_no_set_in_force_is_said_not_used(client, monkeypatch):
    """A named default that no line-item set targets is never a default nothing maps against: the
    rule underneath applies unchanged, and the refusal names the key that could not be used."""
    _named_default(monkeypatch, "no_such_template_v1")
    doc_id = client.post("/api/v1/documents",
                         files={"file": ("bs.pdf", make_unmapped_row_pdf(),
                                         "application/pdf")}).json()["id"]
    r = client.post(f"/api/v1/documents/{doc_id}/extractions", json={})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "template_required"
    assert detail["default_template_key"] == "no_such_template_v1"
    assert "no_such_template_v1" in detail["message"]


def test_the_one_configured_template_is_the_default(client, monkeypatch):
    """With exactly one template that has a set in force, an unpinned run uses it — its newest
    version — and the template list flags that row as the default."""
    from app.api.routes.extractions import resolve_template_id
    from app.db.base import SessionLocal
    from app.db.models import TemplateVersion
    from app.services import config_select

    real = config_select.select_for_template
    only = "output_csv_hk_v1"
    monkeypatch.setattr(config_select, "select_for_template",
                        lambda session, key: real(session, key) if key == only else None)
    _publish_template(client, "unconfigured_newest")
    with SessionLocal() as session:
        tid = resolve_template_id(session, None, None)
        assert session.get(TemplateVersion, tid).template_key == only
    defaults = [r for r in client.get("/api/v1/templates").json() if r.get("is_default")]
    assert [r["id"] for r in defaults] == [tid]


def test_a_caller_pin_always_wins(client):
    """Only the ABSENCE of a pin is filled in. Reproducing an earlier spread on an older template
    has to stay possible, or the default becomes a substitution."""
    from app.api.routes.extractions import resolve_template_id
    from app.db.base import SessionLocal

    shipped_id = client.get("/api/v1/templates").json()[0]["id"]
    _publish_template(client, "newer_spread")

    with SessionLocal() as session:
        assert resolve_template_id(session, shipped_id, None) == shipped_id


def test_a_pinned_rulebook_decides_its_own_template(client):
    """Defaulting the template must not MANUFACTURE the mismatch ``start_extraction`` refuses.

    A caller who pins a rulebook and no template has named one half of the pair. Taking the newest
    template overall would pair that rulebook with a template it is not written for — a 422 about a
    template the caller never chose. So the default is the newest version of the template the
    rulebook TARGETS, and the pair agrees by construction.
    """
    from app.api.routes.extractions import resolve_template_id
    from app.db.base import SessionLocal
    from app.db.models import TemplateVersion

    # Was the ``/ontologies`` picker. Line items is the single configuration engine, so the pinned
    # half of the pair is a ``line_item_versions`` row read off ``/line-items/versions``.
    cfg = next(c for c in client.get("/api/v1/line-items/versions").json()
               if c["line_items_key"] == "output_csv_hk")
    _publish_template(client, "unrelated_spread")      # newest overall, wrong target

    with SessionLocal() as session:
        tid = resolve_template_id(session, None, cfg["id"])
        row = session.get(TemplateVersion, tid)

    assert row.template_key == cfg["target_template_key"]
    assert row.template_key != "unrelated_spread"


def test_the_run_records_the_template_it_resolved(client):
    """WHAT MAKES THIS A DEFAULT RATHER THAN A SILENT SUBSTITUTION. The run stores the resolved id in
    both places ``_run_template_id`` reads, so no reader of one payload can answer "no template"
    while another serves findings from one."""
    from app.api.routes.documents import _run_template_id
    from app.db.base import SessionLocal
    from app.db.models import ExtractionRun

    mine = _publish_template(client, "recorded_spread")
    run = _run(client, {"template_version_id": mine["id"]})
    col, opt, key = _stored(run["run_id"])

    # BOTH places, because either can be the only one a caller populates and the two readers of
    # this question must never disagree (see ``_run_template_id``).
    assert col == mine["id"], "the column does not name the resolved template"
    assert opt == mine["id"], "the options do not name the resolved template"
    assert key == "recorded_spread"
    with SessionLocal() as session:
        assert _run_template_id(session.get(ExtractionRun, run["run_id"])) == mine["id"]


def test_the_worker_lays_the_spread_out_on_the_resolved_template(client):
    """The id has to reach the WORKER, not just the row. The worker reads
    ``options["template_version_id"]``; a run that names a template and does not use it is worse
    than one that names none."""
    mine = _publish_template(client, "worker_spread")
    run = _run(client, {"template_version_id": mine["id"]})
    col, opt, _key = _stored(run["run_id"])

    assert opt == mine["id"] == col, \
        "the worker was handed a different template from the one the run records"
    # And the rulebook the run settled on is the one in force for THAT template, so the pair the
    # run actually used cannot disagree. No rulebook targets this brand-new key, so the honest
    # answer is an empty record rather than the shipped rulebook silently paired with it.
    assert run["result"]["rulebook"]["target_template_key"] in ("worker_spread", "")


# --- the invariant this must not break -------------------------------------------------------------

def test_a_run_naming_no_template_is_still_given_none_at_read_time(client):
    """FINDING E, AND IT STANDS. The resolver runs when a run is CREATED; it is not a read-time
    fallback. A run that genuinely names no template — an older run, or one built straight from
    options, as several callers and fixtures do — must still resolve to None, so the coverage band
    and the check builders cannot disagree about whether a template was attached.
    """
    from app.api.routes.documents import _run_template_id, _template_for_run
    from app.db.base import SessionLocal
    from app.db.models import ExtractionRun

    _publish_template(client, "available_to_fall_back_to")   # so the assertion is not vacuous

    with SessionLocal() as session:
        run = ExtractionRun(id="run-no-template", document_id="doc-x", status="succeeded",
                            options={}, result={})
        session.add(run)
        session.commit()
        assert _run_template_id(run) is None
        assert _template_for_run(session, run) is None


def test_nothing_stored_resolves_to_none_rather_than_inventing_a_template(client):
    """The template is optional. With no template stored at all the answer is None, not an error and
    not a fabrication — and every caller already handles None."""
    from app.api.routes.extractions import resolve_template_id
    from app.db.base import SessionLocal
    from app.db.models import TemplateVersion

    with SessionLocal() as session:
        # THE IDS ARE PART OF THE STATE TO RESTORE, not an incidental. Recreating these rows with
        # fresh ids left the database looking correct and then emptied it anyway: the module's
        # cleanup fixture deletes every template whose id it did not see BEFORE the test, so
        # restored-with-new-ids rows were treated as this test's own litter and swept. Every test
        # after this one then ran against a product with no template at all — 35 failures, all of
        # them reading "the shipped template is not stored".
        kept = [{"id": r.id, "template_key": r.template_key, "name": r.name, "version": r.version,
                 "definition": r.definition, "is_published": r.is_published,
                 "created_at": r.created_at}
                for r in session.query(TemplateVersion).all()]
        session.query(TemplateVersion).delete()
        session.commit()
        try:
            assert resolve_template_id(session, None, None) is None
        finally:
            for row in kept:
                session.add(TemplateVersion(**row))
            session.commit()
