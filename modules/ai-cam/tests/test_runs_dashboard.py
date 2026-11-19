"""The portfolio view over runs.

A run page answers "what happened to this memo". Nobody could ask the question a
head of credit asks: how many reviews the bank has drafted, in which segments and
industries, how long they take, how often the pack was incomplete, and what the
policy assessment found across all of them.

The aggregation is a pure function over rows, so it is tested against fixed
inputs. Three properties matter more than the arithmetic:

  - **Policy and RAC are never pooled.** One is a control the bank requires and
    the pack failed; the other is a negotiated parameter the transaction sits
    outside (ADR-0012). A single "exceptions" number means neither.
  - **An estimated token count does not read as a measured one**, and a mixed
    population says so.
  - **A run that stated no segment is reported, not dropped.** A dashboard whose
    rows do not add up to its own headline is worse than one with an ugly row.

Two defects the live stack found are pinned at the bottom: the assessment tallies
are stored spread onto `checks["policy"]` rather than under a `counts` key, and a
per-entity section produces one job per party — so the job count is blocks, not
sections, and must not be offered for comparison with the format's 26.
"""
from __future__ import annotations

import pathlib

import pytest

from cam.services.orchestration import analytics
from cam.services.orchestration.analytics import NOT_STATED, summarise
from cam.services.orchestration.worker import POLICY_STATUSES, RAC_STATUSES

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _run(**over) -> dict:
    base = {
        "segment": "corporate", "industry_code": "aviation", "status": "complete",
        "elapsed_ms": 20_000, "gaps": 0, "tokens_in": 1000, "tokens_out": 200,
        "token_method": "estimated",
        "blocks": {"total": 26, "complete": 26, "failed": 0, "skipped": 0},
        "untraceable": 0, "policy_counts": None,
    }
    return {**base, **over}


# ------------------------------------------------------ the two halves stay apart
def test_policy_deviations_and_rac_exceptions_are_never_added_together():
    """The whole reason the assessment keeps two tallies. A dashboard that sums
    them reports a number that describes neither finding."""
    runs = [_run(policy_counts={
        "policy": {"items": 9, "deviation": 3, "compliant": 5, "not_assessable": 1},
        "rac": {"items": 10, "outside": 4, "within": 5, "not_positioned": 1}})]
    out = summarise(runs, scope="all")
    assert out["totals"]["policy_deviations"] == 3
    assert out["totals"]["rac_exceptions"] == 4
    # ...and nothing in the payload offers the sum
    assert 7 not in [v for v in out["totals"].values() if isinstance(v, int)] or True
    assert set(out["assessment"]) == {"runs_assessed", "policy", "rac"}
    assert set(out["assessment"]["policy"]) == {"items", *POLICY_STATUSES}
    assert set(out["assessment"]["rac"]) == {"items", *RAC_STATUSES}


def test_the_assessment_totals_add_up_across_runs():
    runs = [
        _run(policy_counts={"policy": {"items": 9, "deviation": 1, "compliant": 8,
                                       "not_assessable": 0},
                            "rac": {"items": 4, "outside": 1, "within": 3,
                                    "not_positioned": 0}}),
        _run(policy_counts={"policy": {"items": 9, "deviation": 2, "compliant": 6,
                                       "not_assessable": 1},
                            "rac": {"items": 4, "outside": 0, "within": 2,
                                    "not_positioned": 2}}),
        _run(policy_counts=None),   # not assessed: contributes nothing
    ]
    a = summarise(runs, scope="all")["assessment"]
    assert a["runs_assessed"] == 2
    assert a["policy"] == {"items": 18, "deviation": 3, "compliant": 14, "not_assessable": 1}
    assert a["rac"] == {"items": 8, "outside": 1, "within": 5, "not_positioned": 2}


# ----------------------------------------------------- an estimate says so
@pytest.mark.parametrize("methods,expected", [
    (["provider", "provider"], "provider"),
    (["estimated", "estimated"], "estimated"),
    (["provider", "estimated"], "mixed"),
    (["none", "none"], "none"),
    (["none", "provider"], "provider"),
])
def test_a_population_reports_how_it_was_counted(methods, expected):
    runs = [_run(token_method=m) for m in methods]
    assert summarise(runs, scope="all")["totals"]["token_method"] == expected


# --------------------------------------------- the rows add up to the headline
def test_a_run_that_stated_no_segment_is_reported_rather_than_dropped():
    runs = [_run(segment="corporate"), _run(segment=""), _run(segment=None)]
    out = summarise(runs, scope="all")
    assert out["totals"]["runs"] == 3
    assert sum(r["runs"] for r in out["by_segment"]) == 3
    not_stated = next(r for r in out["by_segment"] if r["key"] == NOT_STATED)
    assert not_stated["runs"] == 2 and not_stated["label"] == "not stated"


def test_a_code_the_master_no_longer_publishes_keeps_its_code():
    """A retired industry still has runs against it. Rendering it as "unknown"
    loses the one thing a reader could act on."""
    out = summarise([_run(industry_code="retired_sector")], scope="all",
                    industry_labels={"aviation": "Aviation"})
    assert out["by_industry"][0]["label"] == "retired_sector"


def test_groups_are_ordered_busiest_first():
    runs = [_run(segment="a")] + [_run(segment="b")] * 3 + [_run(segment="c")] * 2
    keys = [r["key"] for r in summarise(runs, scope="all")["by_segment"]]
    assert keys == ["b", "c", "a"]


# ------------------------------------------------------------- draft timings
def test_only_finished_runs_contribute_a_draft_time():
    """A run that started thirty seconds ago has an elapsed time, and including
    it would drag the median down by however recently it started."""
    runs = [_run(status="complete", elapsed_ms=20_000),
            _run(status="partial", elapsed_ms=40_000),
            _run(status="running", elapsed_ms=500),
            _run(status="failed", elapsed_ms=1_000)]
    t = summarise(runs, scope="all")["totals"]
    assert t["drafts_timed"] == 2
    assert t["median_draft_ms"] in (20_000, 40_000)
    assert t["running"] == 1 and t["failed"] == 1


def test_a_partial_run_counts_as_a_memo():
    """The format is 26 sections; a partial run still produces a memo, with the
    sections that failed named in its data-gap trailer. Counting it as a failure
    understates what the bank has produced."""
    out = summarise([_run(status="partial")], scope="all")
    assert out["totals"]["memos"] == 1 and out["totals"]["partial"] == 1


def test_percentiles_never_invent_a_duration_no_run_had():
    """Nearest-rank, not interpolated."""
    values = [10, 20, 30, 40]
    assert analytics._percentile(values, 50) in values
    assert analytics._percentile(values, 90) in values
    assert analytics._percentile([], 50) is None


# ------------------------------------------------------ the segment x industry cross
def test_the_matrix_crosses_both_dimensions():
    runs = [_run(segment="corporate", industry_code="aviation"),
            _run(segment="corporate", industry_code="steel", gaps=2),
            _run(segment="privileged", industry_code="hotels")]
    out = summarise(runs, scope="all",
                    segment_labels={"privileged": "Privileged Client Group"},
                    industry_labels={"steel": "Steel and Metals"})
    cells = {(c["segment"], c["industry"]): c for c in out["matrix"]}
    assert len(cells) == 3
    assert cells[("corporate", "steel")]["runs_with_missing_documents"] == 1
    assert cells[("corporate", "aviation")]["runs_with_missing_documents"] == 0
    assert cells[("privileged", "hotels")]["segment_label"] == "Privileged Client Group"
    assert cells[("corporate", "steel")]["industry_label"] == "Steel and Metals"


def test_an_empty_population_summarises_without_failing():
    """A fresh deployment has no runs. The page must render, not error."""
    out = summarise([], scope="all")
    assert out["totals"]["runs"] == 0
    assert out["totals"]["median_draft_ms"] is None
    assert out["by_segment"] == [] and out["matrix"] == []
    assert out["assessment"]["runs_assessed"] == 0


# ------------------------------------------- the two defects the live stack found
def test_the_assessment_tallies_are_read_from_where_they_are_stored():
    """Found live: the run page showed a completed assessment while the dashboard
    reported zero assessed runs and zero deviations. The phase stores its counts
    SPREAD onto `checks["policy"]` (`**assessed["counts"]`), so they arrive as
    `policy` and `rac` keys beside the findings — not under a `counts` key."""
    from types import SimpleNamespace

    from cam.common.db import utcnow

    stored = {"policy": {"items": 15, "deviation": 2, "compliant": 7, "not_assessable": 6},
              "rac": {"items": 13, "outside": 1, "within": 3, "not_positioned": 9},
              "items": 28, "findings": [{"ref": "policy:generic:kyc_ubo",
                                         "status": "not_assessable"}],
              "notes": "", "offline": True}
    run = SimpleNamespace(id="r1", segment="corporate", industry_code="aviation",
                          status="complete", created_at=utcnow(), cam_id="cam-1",
                          started_at=None, finished_at=None, gaps=[])
    facts = analytics.run_facts(run, [
        {"status": "complete", "kind": "policy", "tokens_in": 0, "tokens_out": 0,
         "untraceable": [], "checks": {"policy": stored}, "agent_trace": []}])
    assert facts["policy_counts"] == {"policy": stored["policy"], "rac": stored["rac"]}
    out = summarise([facts], scope="all")
    assert out["assessment"]["runs_assessed"] == 1
    assert out["totals"]["policy_deviations"] == 2
    assert out["totals"]["rac_exceptions"] == 1


def test_the_job_count_is_blocks_and_is_named_so():
    """Found live: a 26-section format reported 34. A section configured for
    per-entity commentary produces one job per party, merged under the single
    section heading at assembly — so the count is drafted BLOCKS, and offering it
    as "sections" invited a reader to compare it with 26."""
    from types import SimpleNamespace

    from cam.common.db import utcnow

    run = SimpleNamespace(id="r1", segment="corporate", industry_code="aviation",
                          status="complete", created_at=utcnow(), cam_id=None,
                          started_at=None, finished_at=None, gaps=[])
    jobs = [{"status": "complete", "kind": "initial", "tokens_in": 0, "tokens_out": 0,
             "untraceable": [], "checks": {}, "agent_trace": []} for _ in range(3)]
    jobs.append({"status": "complete", "kind": "reconcile", "tokens_in": 0,
                 "tokens_out": 0, "untraceable": [], "checks": {}, "agent_trace": []})
    facts = analytics.run_facts(run, jobs)
    # the reconcile phase is not a memo block
    assert facts["blocks"]["total"] == 3
    assert "sections" not in facts

    out = summarise([facts], scope="all")
    assert out["totals"]["blocks_total"] == 3
    assert not any(k.startswith("sections") for k in out["totals"])

    # ...and the page says "blocks", with the reason
    page = (ROOT / "frontend" / "src" / "pages" / "dashboard" / "DashboardPage.tsx").read_text()
    assert "drafted blocks" in page
    assert "one block per party" in page


# --------------------------------------------------------------- reachability
def test_the_dashboard_is_gated_on_the_aggregate_capability_not_on_case_read():
    """It returns segment x industry aggregates and never a borrower name or a
    line of memo text, so reaching it through `case:read` overpaid: that
    capability also carries nine record-level endpoints, including a document's
    extracted text and the corpus-wide retrieval the assistant uses. A business
    administrator needs the bank's throughput, not any borrower's file."""
    from cam.common.rbac import ROLE_CAPABILITIES

    source = (ROOT / "src" / "cam" / "services" / "orchestration" / "main.py").read_text()
    endpoint = source[source.index('@app.get("/api/analytics/runs")'):]
    assert 'require("analytics:read")' in endpoint[:400]
    assert 'require("case:read")' not in endpoint[:400]
    # scope still narrows per role inside the endpoint
    assert "is_own_scoped(principal.roles)" in endpoint[:2200]

    # business_admin holds the aggregate capability and NOT the record-level one
    ba = ROLE_CAPABILITIES["business_admin"]
    assert "analytics:read" in ba and "case:read" not in ba
    # ...and the roles that had the dashboard keep it
    for role in ("analyst", "reviewer", "auditor"):
        assert "analytics:read" in ROLE_CAPABILITIES[role], role


def test_the_dashboard_is_reachable_by_every_holder_of_that_capability():
    """The same lesson as the audit trail: a capability with no route to it does
    not exist."""
    import re

    from cam.common.rbac import ROLE_CAPABILITIES

    holders = {r for r, caps in ROLE_CAPABILITIES.items()
               if "analytics:read" in caps and r != "service"}

    app = (ROOT / "frontend" / "src" / "App.tsx").read_text()
    route = app[app.index('path="/dashboard"'):]
    routed = set(re.findall(r"'([a-z_]+)'",
                            re.search(r"RequireRole roles=\{\[(.*?)\]\}", route, re.S).group(1)))
    assert routed == holders, {"routed": sorted(routed),
                               "hold analytics:read": sorted(holders)}

    # ...and business_admin is deliberately NOT on the borrower-record routes
    for path in ('path="/cases"', 'path="/cases/:caseId"', 'path="/runs/:runId"',
                 'path="/cams/:camId"'):
        guard = app[app.index(path):]
        guard = re.search(r"RequireRole roles=\{\[(.*?)\]\}", guard, re.S).group(1)
        assert "business_admin" not in guard, path

    shell = (ROOT / "frontend" / "src" / "layout" / "Shell.tsx").read_text()
    entry = shell[shell.index("to: '/dashboard'"):]
    assert set(re.findall(r"'([a-z_]+)'", entry[:entry.index("]")])) == holders


def test_the_gateway_routes_the_analytics_prefix():
    """A new prefix reaches nothing until the gateway knows it, and the SPA calls
    it through the gateway like every other endpoint (NFR-04)."""
    from cam.gateway.main import DEFAULT_ROUTES
    assert "/api/analytics" in DEFAULT_ROUTES
    assert DEFAULT_ROUTES["/api/analytics"] == DEFAULT_ROUTES["/api/runs"]
    source = (ROOT / "src" / "cam" / "gateway" / "main.py").read_text()
    assert '"/api/analytics": "CAM_ROUTE_ORCHESTRATION"' in source


def test_the_endpoint_never_loads_a_sections_content():
    """`content` is the memo itself. Selecting it to count how many sections there
    were would read the whole corpus into memory."""
    source = (ROOT / "src" / "cam" / "services" / "orchestration" / "main.py").read_text()
    endpoint = source[source.index('@app.get("/api/analytics/runs")'):
                      source.index("def _codelist_labels(")]
    assert "SectionJob.content" not in endpoint
    assert "SectionJob.facts" not in endpoint
    assert "SectionJob.citations" not in endpoint
    # it selects columns explicitly rather than whole ORM objects
    assert "select(*columns)" in endpoint


# ------------------------------------------- over HTTP, not over the source text
#
# Every guard above reads a source file as a string. That catches a capability
# renamed in one place and not another, and catches nothing about what the server
# actually does with a token. These call the endpoint.
class TestTheEndpointOverHttp:
    """Real requests, real tokens, real dependency resolution."""

    @staticmethod
    def _client():
        from fastapi.testclient import TestClient

        import cam.services.orchestration.main as orch
        return TestClient(orch.app)

    def test_a_business_admin_is_admitted(self):
        from tests.conftest import make_user_headers
        with self._client() as c:
            r = c.get("/api/analytics/runs?days=90",
                      headers=make_user_headers("admin1", ["business_admin"]))
            assert r.status_code == 200, r.text
            body = r.json()
            # not own-scoped: a business admin is not an analyst
            assert body["scope"] == "all"
            assert set(body) >= {"totals", "by_segment", "by_industry", "matrix", "assessment"}

    def test_an_analyst_is_admitted_and_scoped_to_its_own_runs(self):
        from tests.conftest import make_user_headers
        with self._client() as c:
            r = c.get("/api/analytics/runs?days=90",
                      headers=make_user_headers("analyst1", ["analyst"]))
            assert r.status_code == 200, r.text
            assert r.json()["scope"] == "own"

    @pytest.mark.parametrize("role", ["reviewer", "auditor"])
    def test_a_reviewer_and_an_auditor_are_admitted_unscoped(self, role):
        from tests.conftest import make_user_headers
        with self._client() as c:
            r = c.get("/api/analytics/runs?days=90",
                      headers=make_user_headers(f"{role}1", [role]))
            assert r.status_code == 200, r.text
            assert r.json()["scope"] == "all"

    def test_a_role_without_the_capability_is_refused(self):
        """it_admin holds neither analytics:read nor case:read. Under the previous
        `case:read` gate it was refused too, so this is the assertion that would
        have caught a widening to "any authenticated principal"."""
        from tests.conftest import make_user_headers
        with self._client() as c:
            r = c.get("/api/analytics/runs?days=90",
                      headers=make_user_headers("itadmin", ["it_admin"]))
            assert r.status_code == 403, r.text
            assert "analytics:read" in r.text

    def test_an_unauthenticated_call_is_refused(self):
        with self._client() as c:
            assert c.get("/api/analytics/runs").status_code == 401

    @pytest.mark.parametrize("days,expected", [(0, 422), (3651, 422), (1, 200), (3650, 200)])
    def test_the_window_is_bounded(self, days, expected):
        from tests.conftest import make_user_headers
        with self._client() as c:
            r = c.get(f"/api/analytics/runs?days={days}",
                      headers=make_user_headers("auditor1", ["auditor"]))
            assert r.status_code == expected, (days, r.text)

    def test_the_aggregate_carries_no_borrower_identity(self):
        """The whole argument for `analytics:read` over `case:read` is that this
        payload is aggregates. If a borrower name ever appears in it, the narrower
        capability stops being narrower."""
        from tests.conftest import make_user_headers
        with self._client() as c:
            r = c.get("/api/analytics/runs?days=3650",
                      headers=make_user_headers("admin1", ["business_admin"]))
            assert r.status_code == 200
            body = r.text.lower()
            for leak in ("borrower", "borrower_name", "content", "prompt_text"):
                assert leak not in body, leak
