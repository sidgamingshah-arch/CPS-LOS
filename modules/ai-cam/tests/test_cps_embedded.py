"""CPS embedded mode (CPS_EMBEDDED=1): AI CAM as a built-in module of CPS.

At the gateway a request from the CPS gateway carrying X-Actor is authenticated
as that principal and a user token is minted for it; without X-Actor the bearer
token is required exactly as before; with CPS_EMBEDDED unset nothing changes at
all. The signing secret is held to a stricter rule in embedded mode.
"""
from __future__ import annotations

import importlib
import importlib.util
import pathlib

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from cam.common import embedded
from cam.common.app_factory import InsecureConfiguration, refuse_insecure_configuration
from cam.common.config import DEV_JWT_SECRET, Settings, get_settings
from cam.common.security import create_user_token

ROOT = pathlib.Path(__file__).resolve().parents[1]
STRONG = "s" * 20 + "-embedded-test-secret-0123456789"
LOOPBACK = ("127.0.0.1", 50000)


class FakeUpstream:
    """Stands in for the gateway's httpx.AsyncClient: records what was forwarded."""

    def __init__(self, healthy: set[str] | None = None):
        self.forwarded: list[dict] = []
        self.healthy = healthy

    async def request(self, method, url, content=None, headers=None, **kw):
        self.forwarded.append({"method": method, "url": url, "headers": dict(headers)})
        return httpx.Response(200, json={"ok": True})

    async def get(self, url, timeout=None):
        ok = self.healthy is None or any(url.startswith(b) for b in self.healthy)
        return httpx.Response(200 if ok else 500, json={})


@pytest.fixture
def gateway(monkeypatch):
    """The gateway module reloaded in embedded mode, upstream faked."""
    import cam.gateway.main as gw
    monkeypatch.setattr(get_settings("gateway"), "jwt_secret", STRONG)
    monkeypatch.setenv("CPS_EMBEDDED", "1")
    module = importlib.reload(gw)
    upstream = FakeUpstream()
    monkeypatch.setattr(module, "client", upstream)
    module.upstream = upstream
    yield module
    monkeypatch.undo()
    importlib.reload(gw)


def _claims(forwarded: dict) -> dict:
    auth = {k.lower(): v for k, v in forwarded["headers"].items()}["authorization"]
    assert auth.startswith("Bearer ")
    return jwt.decode(auth[len("Bearer "):], STRONG, algorithms=["HS256"])


def _lower(headers: dict) -> dict:
    return {k.lower(): v for k, v in headers.items()}


# ------------------------------------------------------------- X-Actor at the edge
def test_an_x_actor_request_is_authenticated_as_that_principal(gateway):
    with TestClient(gateway.app, client=LOOPBACK) as c:
        r = c.get("/api/cases", headers={"X-Actor": "analyst.user"})
    assert r.status_code == 200, r.text
    sent = gateway.upstream.forwarded[-1]
    claims = _claims(sent)
    assert claims["username"] == "analyst.user"
    assert claims["sub"] == "cps:analyst.user"
    assert claims["typ"] == "user" and claims["roles"] == ["analyst"]
    # the identity headers stop at the gateway: a service sees only the token
    assert "x-actor" not in _lower(sent["headers"])
    assert "x-cps-roles" not in _lower(sent["headers"])


@pytest.mark.parametrize("header, roles", [
    ("CREDIT_OFFICER", ["reviewer"]),
    ("credit_officer, AUDITOR", ["auditor", "reviewer"]),
    ("ROLE_RM", ["analyst"]),
    ("reviewer", ["reviewer"]),
    ("RM; MASTER_MAKER", ["analyst", "business_admin"]),
    ("UNKNOWN_ROLE, ANALYST", ["analyst"]),
    ("", ["analyst"]),
])
def test_cps_roles_map_through_one_table(gateway, header, roles):
    with TestClient(gateway.app, client=LOOPBACK) as c:
        r = c.get("/api/cases", headers={"X-Actor": "credit.officer", "X-CPS-Roles": header})
    assert r.status_code == 200, r.text
    assert _claims(gateway.upstream.forwarded[-1])["roles"] == roles


@pytest.mark.parametrize("header", ["LEGAL", "service", "ADMIN", "svc"])
def test_roles_that_map_to_nothing_are_refused_not_defaulted(gateway, header):
    with TestClient(gateway.app, client=LOOPBACK) as c:
        r = c.get("/api/cases", headers={"X-Actor": "someone", "X-CPS-Roles": header})
    assert r.status_code == 403, r.text
    assert gateway.upstream.forwarded == []


def test_the_actor_is_canonicalised_as_cps_does(gateway):
    # ASCII only: the test client re-encodes a header string as UTF-8, where a
    # real server hands the bytes over as they came (ISO-8859-1, as CPS's servlet
    # container reads them). The non-ASCII cases are held below, one level down.
    with TestClient(gateway.app, client=LOOPBACK) as c:
        r = c.get("/api/cases", headers={"X-Actor": "  analyst.user "})
        assert r.status_code == 200, r.text
        assert _claims(gateway.upstream.forwarded[-1])["username"] == "analyst.user"
        # an actor made only of invisible characters names nobody: normal auth applies
        r = c.get("/api/cases", headers={"X-Actor": "\x7f"})
        assert r.status_code == 401


def test_a_no_break_space_does_not_make_a_second_person():
    config = embedded.load_config({})
    one = embedded.principal_for("analyst.user ", None, "127.0.0.1", config)
    two = embedded.principal_for("analyst.user", None, "127.0.0.1", config)
    assert one.username == two.username == "analyst.user" and one.sub == two.sub
    assert embedded.principal_for("­ ", None, "127.0.0.1", config) is None


def test_canonicalisation_matches_the_cps_rule():
    assert embedded.canonical_actor("alpha. maker") == "alpha.maker"   # not "alpha. maker"
    assert embedded.canonical_actor("ａlpha.maker") == "alpha.maker"   # full-width a
    assert embedded.canonical_actor("jane   doe ") == "jane doe"
    assert embedded.canonical_actor("Analyst.User") == "Analyst.User"     # case is kept
    assert embedded.canonical_actor("​‮") == ""


def test_x_actor_from_an_untrusted_client_is_refused(gateway):
    with TestClient(gateway.app, client=("10.1.2.3", 50000)) as c:
        r = c.get("/api/cases", headers={"X-Actor": "analyst.user"})
    assert r.status_code == 403
    assert gateway.upstream.forwarded == []


@pytest.mark.parametrize("actor", ["svc:orchestration", "SVC:genai", "a" * 65])
def test_an_actor_may_not_pose_as_a_service_or_overflow_the_trail(gateway, actor):
    with TestClient(gateway.app, client=LOOPBACK) as c:
        r = c.get("/api/cases", headers={"X-Actor": actor})
    assert r.status_code == 403


def test_the_model_and_rule_planes_stay_closed_to_a_cps_principal(gateway):
    with TestClient(gateway.app, client=LOOPBACK) as c:
        for path in ("/api/genai/complete", "/api/rules/evaluate"):
            r = c.post(path, headers={"X-Actor": "it.person", "X-CPS-Roles": "IT_ADMIN"})
            assert r.status_code == 403, (path, r.text)
    assert gateway.upstream.forwarded == []


def test_without_x_actor_normal_auth_applies(gateway):
    settings = get_settings("gateway")
    token, _ = create_user_token(settings, sub="u1", username="analyst1",
                                 display_name="A", roles=["analyst"])
    with TestClient(gateway.app, client=LOOPBACK) as c:
        assert c.get("/api/cases").status_code == 401
        assert c.get("/api/cases", headers={"Authorization": "Bearer forged"}).status_code == 401
        r = c.get("/api/cases", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert _lower(gateway.upstream.forwarded[-1]["headers"])["authorization"] == f"Bearer {token}"


def test_x_actor_wins_over_a_bearer_it_arrives_with(gateway):
    settings = get_settings("gateway")
    token, _ = create_user_token(settings, sub="u1", username="analyst1",
                                 display_name="A", roles=["analyst"])
    with TestClient(gateway.app, client=LOOPBACK) as c:
        r = c.get("/api/cases", headers={"Authorization": f"Bearer {token}",
                                         "X-Actor": "analyst.user"})
    assert r.status_code == 200
    sent = gateway.upstream.forwarded[-1]["headers"]
    assert [k for k in sent if k.lower() == "authorization"] == ["Authorization"]
    assert _claims(gateway.upstream.forwarded[-1])["username"] == "analyst.user"


def test_with_embedded_mode_unset_x_actor_authenticates_nobody(monkeypatch):
    """The guard that matters most: the shipped gateway, CPS_EMBEDDED unset."""
    import cam.gateway.main as gw
    monkeypatch.delenv("CPS_EMBEDDED", raising=False)
    module = importlib.reload(gw)
    try:
        assert module.EMBEDDED is None
        upstream = FakeUpstream()
        monkeypatch.setattr(module, "client", upstream)
        with TestClient(module.app, client=LOOPBACK) as c:
            r = c.get("/api/cases", headers={"X-Actor": "analyst.user",
                                             "X-CPS-Roles": "CRO"})
        assert r.status_code == 401
        assert upstream.forwarded == []
    finally:
        monkeypatch.undo()
        importlib.reload(gw)


# ---------------------------------------------------------------- /health
def test_health_is_200_only_when_every_service_answers(gateway, monkeypatch):
    with TestClient(gateway.app) as c:
        r = c.get("/health")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "ok" and body["cps_embedded"] is True
        assert set(body["services"]) == set(gateway.SERVICE_PREFIXES)
        down = FakeUpstream(healthy={v for k, v in gateway.ROUTE_TABLE.items()
                                     if k != "/api/audit"})
        monkeypatch.setattr(gateway, "client", down)
        r = c.get("/health")
    assert r.status_code == 503
    assert r.json()["services"]["audit"] != "ok"


# -------------------------------------------------------------- the signing secret
def _settings(secret: str, dev: bool) -> Settings:
    return Settings(service_name="t", jwt_secret=secret, dev_mode=dev)


@pytest.mark.parametrize("secret", [DEV_JWT_SECRET, "change-me", "test-secret", "short"])
@pytest.mark.parametrize("dev", [False, True])
def test_embedded_mode_refuses_a_published_or_short_secret(monkeypatch, secret, dev):
    monkeypatch.setenv("CPS_EMBEDDED", "1")
    with pytest.raises(InsecureConfiguration):
        refuse_insecure_configuration(_settings(secret, dev))


def test_embedded_mode_accepts_a_strong_secret(monkeypatch):
    monkeypatch.setenv("CPS_EMBEDDED", "1")
    refuse_insecure_configuration(_settings(STRONG, False))


def test_unset_embedded_mode_keeps_the_original_guard(monkeypatch):
    monkeypatch.delenv("CPS_EMBEDDED", raising=False)
    refuse_insecure_configuration(_settings("test-secret", True))      # as before
    with pytest.raises(InsecureConfiguration):
        refuse_insecure_configuration(_settings(DEV_JWT_SECRET, False))  # as before


# ---------------------------------------------------------------- configuration
@pytest.mark.parametrize("env", [
    {"CAM_CPS_ROLE_MAP": "{not json"},
    {"CAM_CPS_ROLE_MAP": '{"LEGAL": "service"}'},
    {"CAM_CPS_ROLE_MAP": '["auditor"]'},
    {"CAM_CPS_DEFAULT_ROLES": "superuser"},
    {"CAM_CPS_DEFAULT_ROLES": " , "},
    {"CAM_CPS_TRUSTED_CLIENTS": "cps-gateway.local"},
])
def test_a_bad_embedded_setting_stops_the_gateway(env):
    with pytest.raises(embedded.EmbeddedConfigError):
        embedded.load_config(env)


def test_the_role_map_extends_by_configuration():
    config = embedded.load_config({"CAM_CPS_ROLE_MAP": '{"LEGAL": ["auditor"]}',
                                   "CAM_CPS_DEFAULT_ROLES": "reviewer",
                                   "CAM_CPS_TRUSTED_CLIENTS": "172.16.0.0/12"})
    assert embedded.map_roles("legal", config) == ["auditor"]
    assert embedded.map_roles(None, config) == ["reviewer"]
    assert embedded.client_trusted("172.18.0.5", config)
    assert not embedded.client_trusted("127.0.0.1", config)


def test_ipv4_mapped_loopback_is_loopback():
    assert embedded.client_trusted("::ffff:127.0.0.1", embedded.load_config({}))


def test_only_an_explicit_switch_enables_it():
    for value in ("1", "true", "YES", "on"):
        assert embedded.enabled({"CPS_EMBEDDED": value})
    for value in ("", "0", "false", "no", "cps"):
        assert not embedded.enabled({"CPS_EMBEDDED": value})
    assert not embedded.enabled({})


# ------------------------------------------------------------- the auth service
def test_me_describes_a_cps_principal_from_its_token(monkeypatch):
    import cam.services.auth.main as auth
    settings = get_settings("tests")
    token, _ = create_user_token(settings, sub="cps:analyst.user", username="analyst.user",
                                 display_name="analyst.user", roles=["analyst"])
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(auth.app) as c:
        monkeypatch.delenv("CPS_EMBEDDED", raising=False)
        assert c.get("/api/auth/me", headers=headers).status_code == 404   # as before
        monkeypatch.setenv("CPS_EMBEDDED", "1")
        r = c.get("/api/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["username"] == "analyst.user" and body["source"] == "cps"
    assert body["roles"] == ["analyst"] and "case:create" in body["capabilities"]


# ----------------------------------------------------------------- run_stack ports
def _run_stack():
    spec = importlib.util.spec_from_file_location("_cps_run_stack",
                                                  ROOT / "scripts" / "run_stack.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_cps_copy_listens_on_8092_and_moves_by_environment():
    rs = _run_stack()
    services, problems = rs.resolve_ports({})
    assert problems == []
    assert services[0] == ("gateway", "cam.gateway.main:app", 8092)
    assert [p for _n, _m, p in services[1:]] == list(range(8101, 8111))
    services, problems = rs.resolve_ports({"CAM_GATEWAY_PORT": "9092", "CAM_AUDIT_PORT": "9108"})
    assert problems == [] and services[0][2] == 9092
    assert dict((n, p) for n, _m, p in services)["audit"] == 9108


@pytest.mark.parametrize("env", [
    {"CPS_EMBEDDED": "1", "CAM_GATEWAY_PORT": "8080"},
    {"CPS_EMBEDDED": "1", "CAM_AUTH_PORT": "5173"},
    {"CAM_GATEWAY_PORT": "eighty"},
    {"CAM_AUTH_PORT": "8102"},          # master-config's
])
def test_unusable_ports_are_refused(env):
    _services, problems = _run_stack().resolve_ports(env)
    assert problems, env
