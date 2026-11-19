"""Every route states what it is gated on, and the gate is the right one.

Two holes shipped, and both were found by reading route signatures rather than by
any test — the suite passed identically before and after closing them, which is
the tell that it was never testing authorisation at all:

  - `POST /api/audit/events` accepted ANY authenticated principal. It had a branch
    stopping a user spoofing another ACTOR, which defended the wrong thing: an end
    user could not forge someone else's name but could append events under their
    own with any action, entity, case, run, cam and detail they chose — fabricate a
    `cam.finalised` against another case, or bury a real event under noise. Each
    row then hashes into the chain and verifies as intact, because the chain proves
    nothing changed AFTER the fact, not that what went in was true.

  - `GET /api/runs/{id}` and its section-evidence endpoint carried no capability at
    all. That admitted an it_admin, which holds no read capability over credit, and
    formed the middle link in a chain from an MRM sample's run id to a cam id to
    the memo.

The last test here is the one that matters most: it walks every route in every
service and fails on a new one that is neither capability-gated, service-gated,
nor on an explicit list of deliberately open or self-scoped routes. Finding two by
accident is not a strategy.
"""
from __future__ import annotations

import ast
import pathlib

import pytest
from fastapi.testclient import TestClient

import cam.services.audit.main as audit
import cam.services.orchestration.main as orch
import cam.services.output.main as output
import cam.services.tagging.main as tagging
from cam.common.errors import ApiError
from cam.common.security import Principal
from tests.conftest import make_service_headers, make_user_headers

# registers the shared orchestration fakes (`wired`) so a run can be created
from tests.test_orchestration import wired  # noqa: F401
from tests.test_output_service import create_cam

ROOT = pathlib.Path(__file__).resolve().parents[1]

EVERY_ROLE = ["business_admin", "it_admin", "analyst", "reviewer", "auditor"]
CREDIT_READERS = ["analyst", "reviewer", "auditor"]


def _event(**over) -> dict:
    return {"action": "cam.finalised", "entity_type": "cam", "entity_id": "cam-x",
            "case_id": None, "run_id": None, "cam_id": "cam-x", "detail": {}, **over}


# ------------------------------------------------- the audit trail is write-closed
@pytest.mark.parametrize("role", EVERY_ROLE)
def test_no_end_user_can_append_to_the_audit_trail(role):
    with TestClient(audit.app) as c:
        r = c.post("/api/audit/events", json=_event(),
                   headers=make_user_headers(f"{role}1", [role]))
        assert r.status_code == 403, (role, r.status_code, r.text)
        assert "service" in r.text.lower()


def test_a_user_cannot_append_even_under_their_own_name():
    """The old branch's whole defence was that a user could not name another actor.
    Naming yourself was never the risk — the row's CONTENT was."""
    with TestClient(audit.app) as c:
        r = c.post("/api/audit/events",
                   json=_event(actor="analyst1", detail={"forged": True}),
                   headers=make_user_headers("analyst1", ["analyst"]))
        assert r.status_code == 403, r.text


def test_a_service_still_writes_and_may_name_the_user_it_acts_for():
    """Ingest is service-mediated: a service emits on a user's behalf and says
    whose behalf in the body. Closing the endpoint must not close that."""
    with TestClient(audit.app) as c:
        r = c.post("/api/audit/events",
                   json=_event(actor="analyst1", **{"actor_roles": ["analyst"]}),
                   headers=make_service_headers("orchestration"))
        assert r.status_code == 201, r.text
        got = c.get("/api/audit/events?limit=5",
                    headers=make_user_headers("auditor1", ["auditor"])).json()["events"]
        mine = next(e for e in got if e["entity_id"] == "cam-x")
        assert mine["actor"] == "analyst1" and mine["actor_roles"] == ["analyst"]


def test_the_only_writer_in_the_codebase_presents_a_service_token():
    """`cam.common.audit.emit` is the one legitimate caller, and it must keep using
    service credentials or every service loses its audit trail at once."""
    source = (ROOT / "src" / "cam" / "common" / "audit.py").read_text()
    assert "gateway_headers(settings)" in source
    assert 'client.post("/api/audit/events"' in source


# --------------------------------------- run detail is a credit read, not a login
@pytest.mark.parametrize("role", ["business_admin", "it_admin"])
def test_a_role_without_credit_read_cannot_open_a_run(role, wired, analyst_headers):
    """it_admin holds no read capability over credit at all. business_admin reads
    aggregates and the audit trail, deliberately not the records behind them."""
    with TestClient(orch.app) as c:
        run_id = c.post("/api/runs", json={"case_id": "case-1", "template_key": "corp-etb",
                                           "proceed_with_gaps": True},
                        headers=analyst_headers).json()["id"]
        for path in (f"/api/runs/{run_id}",
                     f"/api/runs/{run_id}/sections/executive_summary/evidence"):
            r = c.get(path, headers=make_user_headers(f"{role}1", [role]))
            assert r.status_code == 403, (role, path, r.status_code, r.text)
            assert "case:read" in r.text


@pytest.mark.parametrize("role", CREDIT_READERS)
def test_every_credit_reader_can_still_open_a_run(role, wired, analyst_headers):
    """The gate must not shut the people whose job it is. An analyst is narrowed to
    its own runs by `_load_run`, which is a separate rule and still applies."""
    with TestClient(orch.app) as c:
        run_id = c.post("/api/runs", json={"case_id": "case-1", "template_key": "corp-etb",
                                           "proceed_with_gaps": True},
                        headers=analyst_headers).json()["id"]
        headers = analyst_headers if role == "analyst" else make_user_headers(f"{role}1", [role])
        r = c.get(f"/api/runs/{run_id}", headers=headers)
        assert r.status_code == 200, (role, r.text)
        assert r.json()["id"] == run_id


def test_an_analyst_still_cannot_open_another_analysts_run(wired, analyst_headers):
    with TestClient(orch.app) as c:
        run_id = c.post("/api/runs", json={"case_id": "case-1", "template_key": "corp-etb",
                                           "proceed_with_gaps": True},
                        headers=analyst_headers).json()["id"]
        r = c.get(f"/api/runs/{run_id}",
                  headers=make_user_headers("analyst2", ["analyst"]))
        assert r.status_code == 403, r.text


def test_an_unauthenticated_call_reaches_neither(wired, analyst_headers):
    with TestClient(orch.app) as c:
        run_id = c.post("/api/runs", json={"case_id": "case-1", "template_key": "corp-etb",
                                           "proceed_with_gaps": True},
                        headers=analyst_headers).json()["id"]
        assert c.get(f"/api/runs/{run_id}").status_code == 401
        assert c.get(f"/api/runs/{run_id}/sections/x/evidence").status_code == 401


# ------------------------------------------ no person may hold the service identity
def test_a_user_cannot_be_created_or_edited_into_the_service_role():
    """Found while deciding what `service=True` should test. Creation validated
    the role set against the five human roles; the PATCH did not validate at all,
    so an it_admin could edit any user into `roles: ["service"]` — the internal
    identity, which carries `case:read`, `internal:write` and `genai:call` and is
    supposed to exist only in tokens the services mint for each other. That is a
    privilege grant by role name, arriving through the ordinary user-admin screen.
    """
    import cam.services.auth.main as auth
    with TestClient(auth.app) as c:
        headers = make_user_headers("itadmin", ["it_admin"])
        created = c.post("/api/auth/users",
                         json={"username": "svc-impostor", "roles": ["analyst"],
                               "password": "Whatever#2026"}, headers=headers)
        assert created.status_code == 201, created.text
        user_id = created.json()["id"]

        for roles in (["service"], ["analyst", "service"]):
            r = c.patch(f"/api/auth/users/{user_id}", json={"roles": roles},
                        headers=headers)
            assert r.status_code == 422, (roles, r.status_code, r.text)
            assert "service" in r.text
        assert c.post("/api/auth/users",
                      json={"username": "svc2", "roles": ["service"],
                            "password": "Whatever#2026"},
                      headers=headers).status_code == 422

        # ...and an ordinary role change still works
        r = c.patch(f"/api/auth/users/{user_id}", json={"roles": ["reviewer"]},
                    headers=headers)
        assert r.status_code == 200 and r.json()["roles"] == ["reviewer"], r.text


def test_the_assignable_role_set_is_derived_from_the_matrix():
    """Two hardcoded copies of the human-role list existed — one in the user admin,
    one in the OIDC group mapper. A role added to the matrix and forgotten in
    either is a role nobody can be given, or one the IdP silently drops."""
    from cam.common.rbac import ASSIGNABLE_ROLES, ROLE_CAPABILITIES
    from cam.services.auth import oidc
    assert ASSIGNABLE_ROLES == set(ROLE_CAPABILITIES) - {"service"}
    assert "service" not in ASSIGNABLE_ROLES
    assert oidc.KNOWN_ROLES is ASSIGNABLE_ROLES


# ------------------------------- reading a memo, and classifying a file, on the route
#
# Both rules are DISJUNCTIONS, which is why they used to live in handler bodies:
# "may read a memo" is *can edit one, or download one, or read the audit trail*,
# and "may classify" is *a service, or the administrator who configures tagging*.
# `require` is an AND and could not say either. These tests pin the two rules to
# the same role sets they had as body checks — moving a gate must not move a line.
MEMO_READERS = ["analyst", "reviewer", "auditor", "business_admin"]


def _memo_paths(cam: dict) -> list[str]:
    section = cam["sections"][0]["id"]
    base = f"/api/cams/{cam['id']}"
    return ["/api/cams", base,
            f"{base}/sections/{section}/versions",
            f"{base}/sections/{section}/versions/1",
            f"{base}/sections/{section}/diff?from=1&to=1",
            f"{base}/chat", f"{base}/suggestions"]


@pytest.mark.parametrize("role", MEMO_READERS)
def test_every_memo_reader_still_reads_every_memo_route(role):
    """analyst and reviewer by cam:edit / cam:download, auditor and business_admin
    by audit:read. Whether business_admin SHOULD hold memo read is a live question
    (ADR-0016) — this asserts the move changed nobody's access, not that the line
    is in the right place."""
    with TestClient(output.app) as c:
        cam = create_cam(c, created_by="analyst1")
        headers = make_user_headers(f"{role}1", [role])
        for path in _memo_paths(cam):
            assert c.get(path, headers=headers).status_code == 200, (role, path)


def test_it_admin_reads_no_memo_route():
    """The one role the disjunction excludes: it_admin administers the platform
    and holds no capability over credit content."""
    with TestClient(output.app) as c:
        cam = create_cam(c, created_by="analyst1")
        headers = make_user_headers("itadmin", ["it_admin"])
        for path in _memo_paths(cam):
            r = c.get(path, headers=headers)
            assert r.status_code == 403, (path, r.status_code, r.text)
            assert "cam:edit, cam:download or audit:read" in r.text


def test_the_memo_gate_runs_before_the_handler():
    """A dependency is applied by the framework, so a refusal cannot depend on
    anything the handler does. Ask for a cam that does not exist as it_admin: 403,
    not the 404 the handler would have reached for."""
    with TestClient(output.app) as c:
        r = c.get("/api/cams/does-not-exist",
                  headers=make_user_headers("itadmin", ["it_admin"]))
        assert r.status_code == 403, r.text


def test_the_memo_read_gate_is_one_rule_not_a_copy_per_route():
    """Every memo-read route shares `require_view`, built once from
    VIEW_CAPABILITIES. Copying the three capabilities into each signature would
    make them driftable — and the count is not pinned, because pinning it means
    the next route added here fails a test instead of being gated."""
    assert output.VIEW_CAPABILITIES == ("cam:edit", "cam:download", "audit:read")
    source = (ROOT / "src" / "cam" / "services" / "output" / "main.py").read_text()
    assert source.count("require_any(*VIEW_CAPABILITIES)") == 1
    assert source.count("Depends(require_view)") >= 7
    # no route rebuilds the tuple for itself
    for cap in output.VIEW_CAPABILITIES:
        assert f'require_any("{cap}"' not in source, cap


@pytest.mark.parametrize("role", ["analyst", "reviewer", "auditor", "it_admin"])
def test_only_a_service_or_the_masters_admin_may_classify(role):
    with TestClient(tagging.app) as c:
        r = c.post("/api/tagging/classify", json={"filename": "x.pdf", "text": ""},
                   headers=make_user_headers(f"{role}1", [role]))
        assert r.status_code == 403, (role, r.status_code, r.text)
        assert "a service token or masters:settings" in r.text


def test_the_classifier_still_admits_a_service_token_by_its_TYPE():
    """`service=True` tests `typ`, not a capability, because being internal is a
    property of the token. A user cannot be edited into the service role either —
    `_check_roles` refuses it on create AND on patch — but the gate must not have
    to rely on that holding.

    Exercises the real dependency the route uses, not a replica of it.
    """
    dep = tagging.require_classify
    svc = Principal(sub="svc:document", username="svc:document",
                    roles=["service"], typ="service")
    assert dep(svc) is svc
    impostor = Principal(sub="u", username="sneaky", roles=["service"], typ="user")
    with pytest.raises(ApiError):
        dep(impostor)


# ------------------------------------------------------------- the standing sweep
#
# Routes that are deliberately NOT capability-gated, each with the reason. A route
# absent from here and from the capability check below fails the test, which is the
# point: the next ungated endpoint should not need to be noticed by a person.
DELIBERATELY_OPEN = {
    "GET /healthz": "liveness probe",
    "GET /{full_path:path}": "the gateway proxy — it applies the per-prefix guard itself",
    "GET /api/auth/config": "the sign-in page reads it BEFORE anyone is signed in",
    "POST /api/auth/token": "the sign-in itself",
    "GET /api/auth/oidc/login": "the OIDC redirect, pre-authentication",
    "GET /api/auth/oidc/callback": "the OIDC return leg, pre-authentication",
}

SELF_SCOPED = {
    "GET /api/auth/me": "your own identity",
    "POST /api/auth/refresh": "your own session: it mints a token for the caller "
                              "already holding a valid one, and reads the roles "
                              "from the DATABASE so a withdrawn role cannot be "
                              "renewed forever. No capability can express 'you are "
                              "already signed in', which is the whole rule",
    "GET /api/auth/preferences/org-default": "every role's preference form reads it; "
                                             "the WRITE side is org_defaults:set",
    "GET /api/notifications": "a personal inbox, filtered on principal.username",
    "POST /api/notifications/read-all": "the caller's own unread rows",
    "POST /api/notifications/{notification_id}/read": "404 unless the row is the caller's",
}

# Routes whose capability is enforced in the BODY rather than the signature, with
# the call that does it. THIS IS NOW EMPTY, and that is the point of the change
# that emptied it: eight routes used to check their capability on the first line
# of the handler, which is correct but is a line a person has to remember to type
# and which the next endpoint written alongside it inherits nothing from.
#
# `require_any` (the OR to `require`'s AND) is what let them move onto their
# signatures — the seven memo-reading routes in the output service and the tagging
# classifier all express disjunctions, which `require` could not say.
#
# The mechanism stays because a body check can be legitimate — a rule that depends
# on the REQUEST, not just the principal, cannot be a dependency. An entry here
# needs the marker call, and the test below refuses to let the list grow silently.
ENFORCED_IN_BODY: dict[str, str] = {}

GATE_FACTORIES = ("require", "require_any")


def _gate_aliases(tree: ast.Module) -> dict[str, str]:
    """Module-level `<name> = require*(...)` — a gate under another name.

    ONLY a call to one of the gate factories counts. Aliasing anything else under
    a reassuring name (`require_view = current_principal`) must stay unrecognised,
    or the sweep would launder exactly the hole it exists to find.
    """
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Call) \
                and getattr(node.value.func, "id", "") in GATE_FACTORIES:
            out[node.targets[0].id] = f"{node.value.func.id}(...)  [{node.targets[0].id}]"
    return out


def _routes() -> list[tuple[str, str, str, str]]:
    """(module, "METHOD /path", dependency, function source) for every route."""

    def dependency(default, aliases: dict[str, str]) -> str:
        if isinstance(default, ast.Call) and \
                getattr(default.func, "id", getattr(default.func, "attr", "")) == "Depends" \
                and default.args:
            inner = default.args[0]
            if isinstance(inner, ast.Call):
                name = getattr(inner.func, "id", getattr(inner.func, "attr", ""))
                arg = (inner.args[0].value
                       if inner.args and isinstance(inner.args[0], ast.Constant) else "?")
                return f"{name}({arg})"
            name = getattr(inner, "id", getattr(inner, "attr", "?"))
            # `require_view = require_any(*VIEW_CAPABILITIES)` at module level, then
            # `Depends(require_view)` on seven routes. Naming a shared gate once is
            # better than repeating its three capabilities seven times, so resolve
            # the alias rather than force the rule to be duplicated to be visible.
            return aliases.get(name, name)
        return ""

    out = []
    for path in sorted((ROOT / "src" / "cam").rglob("main.py")):
        tree = ast.parse(path.read_text())
        aliases = _gate_aliases(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            routes = [f"{d.func.attr.upper()} {d.args[0].value}"
                      for d in node.decorator_list
                      if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                      and d.func.attr in ("get", "post", "put", "patch", "delete")
                      and d.args and isinstance(d.args[0], ast.Constant)]
            if not routes:
                continue
            args = node.args
            defaults = ([None] * (len(args.args) - len(args.defaults))) + list(args.defaults)
            deps = [dependency(d, aliases) for a, d in zip(args.args, defaults) if d is not None]
            deps += [dependency(d, aliases) for d in args.kw_defaults if d is not None]
            deps = [d for d in deps if d]
            body = ast.unparse(node)
            for route in routes:
                out.append((str(path.relative_to(ROOT)), route, ", ".join(deps), body))
    return out


def test_every_route_is_gated_or_explicitly_excused():
    """The guard that generalises. A new endpoint written without a capability is
    a hole whether or not anyone reads its signature."""
    ungated = {}
    for module, route, dep, body in _routes():
        if route in DELIBERATELY_OPEN or route in SELF_SCOPED:
            continue
        if any(f"{f}(" in dep for f in GATE_FACTORIES) or "require_service" in dep:
            continue
        marker = ENFORCED_IN_BODY.get(route)
        if marker and marker in body:
            continue
        ungated[route] = f"{module}  dep={dep or 'NONE'}"
    assert ungated == {}, ungated


def test_the_alias_resolution_cannot_launder_a_non_gate():
    """The sweep accepts `Depends(require_view)` because `require_view` is bound to
    a gate factory at module level. That resolution is the one place the sweep
    trusts a NAME, so it must trust nothing else: an alias of `current_principal`,
    of a locally-defined function, or bound inside a conditional stays unresolved
    and the route it guards is reported ungated."""
    launderers = """
current_principal, require, require_any, require_service = make_auth_dependencies(s)
real = require_any("a", "b")
also_real = require("a")
fake = current_principal
def home_made(principal=Depends(current_principal)): return principal
another_fake = home_made
if x:
    conditional = require_any("a")
"""
    aliases = _gate_aliases(ast.parse(launderers))
    assert set(aliases) == {"real", "also_real"}, aliases
    assert "require_any(" in aliases["real"] and "require(" in aliases["also_real"]


def test_the_excuse_lists_do_not_rot():
    """A route removed or renamed leaves a stale entry that silently excuses
    nothing — or worse, excuses a future route that reuses the path."""
    live = {route for _m, route, _d, _b in _routes()}
    stale = (set(DELIBERATELY_OPEN) | set(SELF_SCOPED) | set(ENFORCED_IN_BODY)) - live
    assert stale == set(), stale


def test_no_gate_hides_in_a_handler_body():
    """Two assertions, and both matter.

    An entry in the list claims "this route checks its capability in the body", so
    verify the call is really there rather than trusting that someone said so.

    Then: the list is empty, and it should stay that way. A gate on the signature
    is applied by the framework — a handler CANNOT forget it, and the next endpoint
    written alongside gets it by copying its neighbour. A gate on the first line of
    a body is a line somebody has to remember, invisible in the route table, and
    with nothing structural keeping it first: insert a "load it so we can 404
    early" above the check and a 403 becomes a 404 with every role-based test
    still green. If a rule genuinely needs the request body to decide, add it here
    with its marker — but justify it, because eight of these existed and none of
    them needed to.
    """
    bodies = {route: body for _m, route, _d, body in _routes()}
    for route, marker in ENFORCED_IN_BODY.items():
        assert marker in bodies[route], (route, marker)
    assert ENFORCED_IN_BODY == {}, (
        "a gate moved back into a handler body — see this test's docstring")


def test_the_self_scoped_routes_really_scope_to_the_caller():
    """`current_principal` is only acceptable where the handler filters on the
    caller. Assert each one names `principal.username`."""
    bodies = {route: body for _m, route, _d, body in _routes()}
    for route in SELF_SCOPED:
        if route.endswith("/api/auth/me") or route.endswith("org-default"):
            continue  # these return the caller's own record by construction
        assert "principal.username" in bodies[route], route
