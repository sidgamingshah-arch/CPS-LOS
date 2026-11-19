"""Audit read authorization (contracts.md roles matrix).

Closes the functional-review finding that audit reads were under-scoped: analyst
= own cases, reviewer = case-level, business_admin = masters domain, auditor =
all; the CAM lineage view is own-case gated; mrm/sample is auditor/business_admin
only; export requires audit:export.
"""
from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

import cam.services.audit.main as audit
from tests.conftest import make_service_headers, make_user_headers


def _emit(client, headers, *, action, entity_type="x", entity_id="x",
          case_id=None, run_id=None, cam_id=None, actor=None, detail=None):
    body = {"action": action, "entity_type": entity_type, "entity_id": entity_id,
            "case_id": case_id, "run_id": run_id, "cam_id": cam_id, "detail": detail or {}}
    if actor is not None:
        body["actor"] = actor
    r = client.post("/api/audit/events", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _svc():
    return make_service_headers("orchestration")


def _seed_two_analysts_cases(client):
    """analyst1 owns case A (+ a CAM), analyst2 owns case B. Service emits the
    case-scoped events with the owning analyst as actor, as the real flow does."""
    svc = _svc()
    _emit(client, svc, action="case.created", entity_type="case", entity_id="caseA",
          case_id="caseA", actor="analyst1")
    _emit(client, svc, action="run.started", entity_type="run", entity_id="runA",
          case_id="caseA", run_id="runA", actor="analyst1")
    _emit(client, svc, action="cam.created", entity_type="cam", entity_id="camA",
          case_id="caseA", run_id="runA", cam_id="camA", actor="analyst1")
    _emit(client, svc, action="case.created", entity_type="case", entity_id="caseB",
          case_id="caseB", actor="analyst2")
    _emit(client, svc, action="cam.created", entity_type="cam", entity_id="camB",
          case_id="caseB", cam_id="camB", actor="analyst2")
    _emit(client, svc, action="master.approved", entity_type="master", entity_id="tmpl1",
          actor="admin1")


def test_analyst_sees_only_own_cases():
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        got = c.get("/api/audit/events?limit=500",
                    headers=make_user_headers("analyst1", ["analyst"])).json()["events"]
        cases = {e["case_id"] for e in got}
        assert "caseA" in cases and "caseB" not in cases      # own case only
        # service-emitted events on the owned case are now visible (finding [2] fix)
        assert {e["action"] for e in got} >= {"case.created", "run.started", "cam.created"}
        assert all(e["action"] != "master.approved" for e in got)


def test_reviewer_is_case_level_not_masters():
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        got = c.get("/api/audit/events?limit=500",
                    headers=make_user_headers("reviewer1", ["reviewer"])).json()["events"]
        cases = {e["case_id"] for e in got}
        assert {"caseA", "caseB"} <= cases                    # all cases (case-level)
        assert all(e["case_id"] for e in got)                 # only case-scoped events
        assert all(not e["action"].startswith("master.") for e in got)


def test_business_admin_sees_everything_except_user_administration():
    """It used to see the masters domain only, which meant the run it had just
    watched was absent from the trail. It now reads the whole stream bar `user.*`.

    That exclusion is a control, not tidiness: a business admin is a maker-checker
    participant (masters:submit AND masters:approve, checker ≠ maker), and
    `user.updated` carries the before/after role sets while `user.login` carries
    sign-in times. A maker who can read who holds approver rights, and when they
    are at their desk, is what maker-checker exists to prevent."""
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        got = c.get("/api/audit/events?limit=500",
                    headers=make_user_headers("admin1", ["business_admin"])).json()["events"]
        actions = {e["action"] for e in got}
        # the generation domain it could not see before
        assert "cam.created" in actions and "case.created" in actions
        # its own domain, still there
        assert "master.approved" in actions
        # and not one event from the IT administrator's domain
        assert not any(a.startswith("user.") for a in actions), actions


def test_the_it_administrator_reads_its_own_domain_and_only_its_own_domain():
    """The other half of that exclusion. `user.*` is withheld from a business
    admin because user administration belongs to it_admin — and it_admin held no
    audit capability, so the events recording role grants and sign-ins were
    readable by nobody who administers users. `audit:users` reaches them.

    Deliberately NOT `audit:read`: that capability is also one of the three that
    open every memo-read route in the output service, so granting it here would
    hand the platform administrator every borrower's credit memo."""
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        _emit(c, _svc(), action="user.created", entity_type="user", entity_id="analyst9",
              actor="itadmin", detail={"roles": ["analyst"]})
        _emit(c, _svc(), action="user.login", entity_type="user", entity_id="analyst9",
              actor="analyst9")
        headers = make_user_headers("itadmin", ["it_admin"])
        got = c.get("/api/audit/events?limit=500", headers=headers).json()["events"]
        actions = {e["action"] for e in got}
        assert actions == {"user.created", "user.login"}, actions
        # no transaction, no memo, no master
        assert all(not e["case_id"] for e in got)
        # the integrity answer is given to every reader; the COUNT is not, since
        # the difference from its own total measures what is withheld from it
        chain = c.get("/api/audit/verify-chain", headers=headers).json()
        assert chain["intact"] is True and chain["checked"] is None
        # and a memo's lineage is outside its domain by construction
        assert c.get("/api/audit/lineage/cam/camA", headers=headers).status_code == 403


def test_the_user_domain_is_withheld_even_when_it_is_all_there_is():
    """A filter for the withheld prefix returns nothing rather than erroring, and
    cannot be used to confirm an event exists."""
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        c.post("/api/audit/events", json={
            "action": "user.updated", "entity_type": "user", "entity_id": "u1",
            "actor": "itadmin", "actor_roles": ["it_admin"],
            "detail": {"before": {"roles": ["analyst"]}, "after": {"roles": ["business_admin"]}}},
            headers=make_service_headers())
        body = c.get("/api/audit/events?action=user.updated&limit=50",
                     headers=make_user_headers("admin1", ["business_admin"])).json()
        assert body["events"] == [] and body["total"] == 0
        # ...while an auditor sees it
        seen = c.get("/api/audit/events?action=user.updated&limit=50",
                     headers=make_user_headers("auditor1", ["auditor"])).json()
        assert seen["total"] == 1


def test_a_business_admin_can_open_a_lineage_it_can_see_events_for():
    """Withholding the lineage view from a role that reads the whole stream would
    leave the trail's own CAM links 403ing on a page that renders them."""
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        events = c.get("/api/audit/events?action=cam.created&limit=5",
                       headers=make_user_headers("auditor1", ["auditor"])).json()["events"]
        assert events, "fixture must create a CAM"
        cam_id = events[0]["cam_id"]
        r = c.get(f"/api/audit/lineage/cam/{cam_id}",
                  headers=make_user_headers("admin1", ["business_admin"]))
        assert r.status_code == 200, r.text


def test_auditor_sees_everything():
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        got = c.get("/api/audit/events?limit=500",
                    headers=make_user_headers("auditor1", ["auditor"])).json()["events"]
        actions = {e["action"] for e in got}
        assert "master.approved" in actions and "cam.created" in actions


def test_lineage_blocked_for_non_owning_analyst():
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        # analyst2 does not own camA's case -> forbidden (the HIGH finding)
        r = c.get("/api/audit/lineage/cam/camA",
                  headers=make_user_headers("analyst2", ["analyst"]))
        assert r.status_code == 403
        # the owning analyst can see it
        r2 = c.get("/api/audit/lineage/cam/camA",
                   headers=make_user_headers("analyst1", ["analyst"]))
        assert r2.status_code == 200 and r2.json()["cam_id"] == "camA"
        # auditor can see any lineage
        r3 = c.get("/api/audit/lineage/cam/camB",
                   headers=make_user_headers("auditor1", ["auditor"]))
        assert r3.status_code == 200


def test_mrm_sample_restricted_to_auditor_business_admin():
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        assert c.get("/api/audit/mrm/sample",
                     headers=make_user_headers("analyst1", ["analyst"])).status_code == 403
        assert c.get("/api/audit/mrm/sample",
                     headers=make_user_headers("reviewer1", ["reviewer"])).status_code == 403
        assert c.get("/api/audit/mrm/sample",
                     headers=make_user_headers("auditor1", ["auditor"])).status_code == 200
        assert c.get("/api/audit/mrm/sample",
                     headers=make_user_headers("admin1", ["business_admin"])).status_code == 200


def test_export_requires_audit_export_capability():
    with TestClient(audit.app) as c:
        _seed_two_analysts_cases(c)
        # analyst holds audit:read but NOT audit:export -> 403
        assert c.get("/api/audit/export?format=csv",
                     headers=make_user_headers("analyst1", ["analyst"])).status_code == 403
        # auditor holds audit:export
        assert c.get("/api/audit/export?format=csv",
                     headers=make_user_headers("auditor1", ["auditor"])).status_code == 200


# =========================================================== the two families
#
# The trail was ONE stream: master approvals interleaved with tagging,
# generation, edits and exports. Reviewing what somebody changed in the bank's
# configuration and reconstructing what happened on one transaction are different
# jobs, done by different people — and interleaved, a hundred run events bury the
# one prompt approval a reviewer came to check. So the page is now the
# configuration change log and a transaction's history has its own screen
# (ADR-0021), which makes the SPLIT itself a thing to get right: an action in
# neither family is an event no screen shows.


def _seed_both_families(client):
    svc = _svc()
    for action in ("master.created", "master.submitted", "master.approved",
                   "settings.updated"):
        _emit(client, svc, action=action, entity_type="master", entity_id="k", actor="admin1")
    for action in ("case.created", "document.uploaded", "tag.auto_applied",
                   "run.started", "cam.finalised"):
        _emit(client, svc, action=action, entity_type="case", entity_id="caseA",
              case_id="caseA", actor="analyst1")
    _emit(client, svc, action="user.login", entity_type="user", entity_id="u", actor="admin1")


def test_the_configuration_scope_is_masters_and_settings_and_nothing_else():
    with TestClient(audit.app) as c:
        _seed_both_families(c)
        got = c.get("/api/audit/events?scope=configuration&limit=500",
                    headers=make_user_headers("auditor1", ["auditor"])).json()["events"]
        actions = {e["action"] for e in got}
        assert actions >= {"master.created", "master.submitted", "master.approved",
                           "settings.updated"}
        # Literals, not `audit.CONFIGURATION_PREFIXES`: asserting against the
        # constant under test widens with it, so adding "cam." to it would leave
        # this green while the screen filled with memo events.
        assert all(a.startswith(("master.", "settings.")) for a in actions), actions


def test_the_case_scope_is_the_transaction_and_nothing_else():
    with TestClient(audit.app) as c:
        _seed_both_families(c)
        got = c.get("/api/audit/events?scope=case&limit=500",
                    headers=make_user_headers("auditor1", ["auditor"])).json()["events"]
        actions = {e["action"] for e in got}
        assert actions >= {"case.created", "document.uploaded", "tag.auto_applied",
                           "run.started", "cam.finalised"}
        assert all(a.startswith(("case.", "document.", "tag.", "run.", "cam."))
                   for a in actions), actions
        assert not any(a.startswith(("master.", "settings.", "user.", "prefs."))
                       for a in actions)


def test_an_absent_scope_still_returns_the_whole_trail():
    """A caller written before the split asked for everything and must still get
    it — the lineage view and the MRM sample among them."""
    with TestClient(audit.app) as c:
        _seed_both_families(c)
        got = c.get("/api/audit/events?limit=500",
                    headers=make_user_headers("auditor1", ["auditor"])).json()["events"]
        actions = {e["action"] for e in got}
        assert "master.approved" in actions and "cam.finalised" in actions
        assert "user.login" in actions


def test_an_unknown_scope_is_refused_rather_than_ignored():
    """Silently ignoring it would answer a question nobody asked: a typo in
    `scope=configuraton` would return the whole trail on a screen titled
    "Configuration changes"."""
    with TestClient(audit.app) as c:
        r = c.get("/api/audit/events?scope=masters",
                  headers=make_user_headers("auditor1", ["auditor"]))
        assert r.status_code == 422, r.text
        assert "configuration" in r.text


def test_the_export_honours_the_scope_it_was_taken_at():
    """An export that does not match the screen it came from is a file nobody can
    reconcile against what they saw."""
    with TestClient(audit.app) as c:
        _seed_both_families(c)
        auditor = make_user_headers("auditor1", ["auditor"])
        rows = c.get("/api/audit/export?format=json&scope=configuration",
                     headers=auditor).json()
        assert rows and all(r["action"].startswith(("master.", "settings."))
                            for r in rows)
        assert c.get("/api/audit/export?format=csv&scope=nonsense",
                     headers=auditor).status_code == 422


def test_the_row_filter_still_applies_inside_a_scope():
    """Scope narrows the ACTION family; it must not widen what a principal may
    read. An analyst asking for the configuration scope gets their own slice of
    it, which is empty — not the bank's."""
    with TestClient(audit.app) as c:
        _seed_both_families(c)
        got = c.get("/api/audit/events?scope=configuration&limit=500",
                    headers=make_user_headers("analyst1", ["analyst"])).json()["events"]
        assert got == []


def test_every_action_the_platform_emits_belongs_to_exactly_one_family():
    """The guard that makes the split safe to extend.

    An action in NEITHER family is an event no screen shows, and one in BOTH is an
    event that appears twice. Scanned out of the source rather than listed here,
    so adding an emission to a service fails this test rather than quietly
    disappearing from the product.

    `user.*` and `prefs.updated` are deliberately in neither: they are about
    PEOPLE, belong to the IT administrator, and appear only in the unscoped view.
    """
    # The one extractor, shared with the catalogue tests. This scanned for
    # `action="literal"` with a regex, so it could not see an action passed
    # through a variable — and the retention sweeps pass a ternary. This test
    # therefore PASSED while `retention.purged` belonged to no family at all,
    # which under ADR-0021's own rule is an event no screen shows.
    from tests.test_audit_trail import _emitted_actions

    emitted = _emitted_actions()
    emitted.discard("unsupported.unsupported")

    config = {a for a in emitted if a.startswith(audit.CONFIGURATION_PREFIXES)}
    case = {a for a in emitted if a.startswith(audit.CASE_PREFIXES)}
    assert not (config & case), sorted(config & case)
    neither = emitted - config - case
    assert neither == {"user.login", "user.created", "user.updated",
                       "user.password_reset", "prefs.updated"}, sorted(neither)
    assert len(config) >= 13 and len(case) >= 30, (len(config), len(case))
    # and the destruction events are in the family a person would look in
    assert {"retention.scan", "retention.purged"} <= case


# ==================================== the screens, and what they ask the API for
#
# Three couplings between this split and the SPA are invisible at compile time:
# which scope each page requests, which roles can reach each page, and whether a
# page that can no longer show anything is still in the navigation. Each fails
# quietly — a permanently empty screen, or a screen showing the wrong family.
def _frontend(path: str) -> str:
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src"
    return (root / path).read_text()


def test_the_audit_page_asks_for_the_configuration_scope():
    page = _frontend("pages/audit/AuditPage.tsx")
    assert "{ key: 'configuration'" in page
    # `configuration` unless the route pins a family — /audit/users pins `users`
    # so an it_admin is not shown a toggle over families it cannot read
    assert "useState<Scope>(pinnedScope ?? 'configuration')" in page
    # and the export goes out at the same scope as the screen
    assert "new URLSearchParams({ format, scope })" in page


def test_only_an_auditor_can_widen_the_trail_to_everything():
    """The whole stream is the statutory view: a hash chain verified over a
    filtered slice is not a verification. Every other role reads the
    configuration log — and a route that pins a family offers no toggle at all."""
    page = _frontend("pages/audit/AuditPage.tsx")
    toggle = page[page.index("{hasRole('auditor') && !pinnedScope ? ("):]
    assert "chip-toggle" in toggle[:900]


def test_the_two_screens_are_reachable_by_the_roles_that_can_use_them():
    """An analyst and a reviewer change no master, so leaving them on the
    configuration log would give them a permanently empty page. Their
    transaction history is on Case activity."""
    import re

    app = _frontend("App.tsx")

    def roles_for(path: str) -> str:
        """The route's own roles array — not its comment, which explains WHY a
        role is absent and would otherwise satisfy a substring search for it."""
        block = app[app.index(f'path="{path}"'):]
        block = block[:block.index("/>")]
        return re.search(r"roles=\{(\[[^\]]*\])\}", block).group(1)

    assert roles_for("/audit") == "['auditor', 'business_admin']"
    activity = roles_for("/activity")
    assert "'analyst'" in activity and "'reviewer'" in activity

    nav = _frontend("layout/Shell.tsx")
    assert "to: '/activity'" in nav
    assert "label: 'Configuration changes'" in nav
    audit_item = nav[nav.index("to: '/audit'"):]
    assert "roles: ['auditor', 'business_admin']" in audit_item[:400]


def test_the_case_timeline_asks_for_the_case_scope():
    page = _frontend("pages/activity/CaseActivityPage.tsx")
    assert "/api/audit/events?scope=case&case_id=" in page
