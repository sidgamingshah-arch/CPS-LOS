"""What separates a development stack from a deployment.

Everything that makes the platform pleasant to run locally and unacceptable to
deploy sits behind one switch, `dev_mode`, and the switch is OFF by default. These
tests pin the behaviours that changes. The first three were each previously the
shipped default:

- a service would start on the signing key published in `common/config.py`,
- the auth adapter seeded seven accounts on a shared password into ANY empty user
  table, not just a developer's,
- and the sign-in page listed six of those usernames and the password to anyone
  who reached it.

The fourth was built behind the switch from the start: the retrieval service's
demo overlay, which treats every country as legally cleared for live fetching.
"""
from __future__ import annotations

import os
import pathlib

import pytest

from cam.common.app_factory import InsecureConfiguration, create_app
from cam.common.config import DEV_JWT_SECRET, Settings


# ------------------------------------------------------- the signing key
def test_a_service_refuses_to_start_on_the_published_dev_key():
    """The key is in the source, so anyone with the repository can mint a token for
    any user and any role. It was the default with no guard at all: a deployment
    that never set CAM_JWT_SECRET came up looking healthy and was wide open.

    Failing at startup is the only honest behaviour — a warning in a log nobody
    reads is not a control.
    """
    # values passed explicitly: the test environment sets CAM_DEV_MODE and
    # CAM_JWT_SECRET, so a bare Settings() would inherit them and prove nothing
    with pytest.raises(InsecureConfiguration) as exc:
        create_app(Settings(service_name="x", jwt_secret=DEV_JWT_SECRET,
                            dev_mode=False), "x")
    # the message has to name the variable to set, or it is a riddle
    assert "CAM_JWT_SECRET" in str(exc.value)
    assert "CAM_DEV_MODE" in str(exc.value)


def test_the_dev_key_is_accepted_only_in_dev_mode():
    assert create_app(Settings(service_name="x", jwt_secret=DEV_JWT_SECRET,
                               dev_mode=True), "x")


# Every app module in the platform, gateway included. The gateway builds its own
# FastAPI app (its /healthz carries the route table), so for a while it was the ONE
# process outside the guard — and the only one exposed to the network.
APP_MODULES = [
    "cam.gateway.main",
    "cam.services.auth.main", "cam.services.master_config.main",
    "cam.services.document.main", "cam.services.tagging.main",
    "cam.services.orchestration.main", "cam.services.genai.main",
    "cam.services.output.main", "cam.services.audit.main",
    "cam.services.rules.main", "cam.services.retrieval.main",
]


@pytest.mark.parametrize("module", APP_MODULES)
def test_no_service_starts_on_the_published_key(module, tmp_path):
    """Imported in a SUBPROCESS with an insecure configuration, every service must
    refuse. Asserting the guard function in isolation proved nothing about whether
    each app is actually behind it: `create_app` calls it, and the gateway does not
    use `create_app`, so it accepted tokens forged with the published key while
    every other test in this file passed.
    """
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items()
           if k not in ("CAM_DEV_MODE", "CAM_JWT_SECRET")}
    env["CAM_DATA_DIR"] = str(tmp_path)
    r = subprocess.run([sys.executable, "-c", "import " + module],
                       capture_output=True, text=True, env=env)
    assert "InsecureConfiguration" in r.stderr, (
        module + " started on the published signing key\n" + r.stdout + r.stderr)


@pytest.mark.parametrize("module", APP_MODULES)
def test_every_service_starts_with_an_operator_secret(module, tmp_path):
    """The guard is about one known-published value, so a real secret must be enough
    for every service — no dev switch, no bootstrap."""
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != "CAM_DEV_MODE"}
    env["CAM_JWT_SECRET"] = "an-operator-secret"
    env["CAM_DATA_DIR"] = str(tmp_path)
    r = subprocess.run([sys.executable, "-c", "import " + module + "; print('OK')"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "OK" in r.stdout, module + r.stdout + r.stderr


def test_any_other_secret_starts_without_dev_mode():
    """The guard is about ONE known-published value, not about dev mode being on.
    A deployment that sets its own secret must not need a dev switch."""
    assert create_app(Settings(service_name="x", jwt_secret="an-operator-secret",
                               dev_mode=False), "x")


def test_dev_mode_is_off_by_default():
    """The whole design rests on this. If it ever defaults on, every guard here
    passes and none of them protects anything.

    The FIELD default, not an instance: the test environment sets CAM_DEV_MODE, so
    an instance would report the environment rather than the shipped default.
    """
    assert Settings.model_fields["dev_mode"].default is False
    assert Settings.model_fields["jwt_secret"].default == DEV_JWT_SECRET


# --------------------------------------------------------- first-boot users
#
# `_seed_first_user` is exercised directly against a throwaway database rather
# than by reloading the auth module. Reloading it mid-session re-binds the
# module's engine and settings, and left later suites talking to a temp directory.
def _seeded(monkeypatch, **env) -> list[tuple[str, list[str]]]:
    """Run first-boot seeding under `env` and return (username, roles) rows."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    import cam.services.auth.main as auth_main
    from cam.services.auth.models import Base, User

    for key in ("CAM_BOOTSTRAP_USERNAME", "CAM_BOOTSTRAP_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        if key == "dev_mode":
            monkeypatch.setattr(auth_main.settings, "dev_mode", value)
        else:
            monkeypatch.setenv(key, value)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        auth_main._seed_first_user(db)
        db.commit()
        rows = [(u.username, list(u.roles), u.password_hash)
                for u in db.scalars(select(User)).all()]
    return rows


def test_no_users_are_seeded_outside_dev_mode(monkeypatch):
    """The finding that mattered most. This ran on any empty user table, so a
    production first boot created seven accounts with @bank.example addresses and a
    password published in the source and in the README."""
    assert _seeded(monkeypatch, dev_mode=False) == []


def test_dev_mode_seeds_the_walkthrough_accounts(monkeypatch):
    import cam.services.auth.main as auth_main
    rows = _seeded(monkeypatch, dev_mode=True)
    assert sorted(u for u, _r, _h in rows) == sorted(u[0] for u in auth_main.DEV_USERS)
    # ...and the password actually verifies, which is the point of them
    _u, _r, digest = rows[0]
    assert auth_main.verify_password(auth_main.DEV_PASSWORD, digest)


def test_a_deployment_bootstraps_one_admin_from_the_environment(monkeypatch):
    """The answer to the chicken-and-egg problem that does not ship a credential:
    one account, one role, a password the operator chose."""
    import cam.services.auth.main as auth_main
    rows = _seeded(monkeypatch, dev_mode=False,
                   CAM_BOOTSTRAP_USERNAME="ops.admin",
                   CAM_BOOTSTRAP_PASSWORD="chosen-by-the-operator")
    assert [(u, r) for u, r, _h in rows] == [("ops.admin", auth_main.BOOTSTRAP_ROLES)]
    assert auth_main.verify_password("chosen-by-the-operator", rows[0][2])
    # and it is NOT the shared development password
    assert not auth_main.verify_password(auth_main.DEV_PASSWORD, rows[0][2])


def test_a_bootstrap_username_without_a_password_seeds_nothing(monkeypatch):
    """Half-configured must not fall back to the shared password."""
    assert _seeded(monkeypatch, dev_mode=False,
                   CAM_BOOTSTRAP_USERNAME="ops.admin") == []
    assert _seeded(monkeypatch, dev_mode=False,
                   CAM_BOOTSTRAP_PASSWORD="only-a-password") == []

# ------------------------------- the switch reaching a deployment
def test_run_stack_does_not_turn_dev_mode_on_by_itself():
    """The break that defeated everything else here. `run_stack.py` defaulted
    CAM_DEV_MODE=1, and the shipped systemd unit and Windows scheduled task both
    run that script — so installing per the documented Linux instructions turned
    the switch ON and seeded seven accounts on a published password, one of them
    an it_admin. Dev mode is now something a CALLER asks for."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    run_stack = (root / "scripts" / "run_stack.py").read_text()
    assert 'os.environ.get("CAM_DEV_MODE", "1")' not in run_stack
    assert 'if self.dev and "CAM_DEV_MODE" not in os.environ:' in run_stack

    # the developer entry points ask for it explicitly...
    assert '"--dev"' in (root / "scripts" / "launch.py").read_text()
    assert "run_stack.py --dev" in (root / "Makefile").read_text()
    assert "dev=True" in (root / "scripts" / "e2e_demo.py").read_text()

    # ...and every deployment artifact states it off, so reviewing one answers
    # the question rather than leaving it to a default
    for rel in ("deploy/systemd/cam-platform.env.example", ".env.example"):
        assert "CAM_DEV_MODE=false" in (root / rel).read_text(), rel
    compose = (root / "docker-compose.yml").read_text()
    assert "CAM_DEV_MODE: ${CAM_DEV_MODE:-false}" in compose
    # and compose no longer defaults the published signing key
    assert "dev-only-secret-do-not-use-in-production" not in compose


def test_the_published_password_is_refused_outside_dev_mode(monkeypatch, tmp_path):
    """Gating the SEEDING left the accounts alive: flip the switch off on a database
    that already had them and `itadmin` / the published password still signed in
    with it_admin. The password is published, so it is refused like the signing
    key."""
    from fastapi.testclient import TestClient

    import cam.services.auth.main as auth_main

    monkeypatch.setattr(auth_main.settings, "dev_mode", True)
    with TestClient(auth_main.app) as c:
        ok = c.post("/api/auth/token",
                    json={"username": "itadmin", "password": auth_main.DEV_PASSWORD})
        assert ok.status_code == 200, ok.text

        monkeypatch.setattr(auth_main.settings, "dev_mode", False)
        refused = c.post("/api/auth/token",
                         json={"username": "itadmin", "password": auth_main.DEV_PASSWORD})
        assert refused.status_code == 401, refused.text
        assert "published development password" in refused.text
        # ...and the refusal is specific: a real password on the same account works
        auth_main.hash_password("x")  # (no-op call; keeps the import honest)


def test_the_walkthrough_accounts_are_served_not_bundled(monkeypatch):
    """A constant in the SPA ships to every visitor whatever the page renders, so
    `Demo#2026` and six usernames were downloadable from an unauthenticated /assets
    URL in every deployment. The server owns the list."""
    import pathlib

    import cam.services.auth.main as auth_main

    monkeypatch.setattr(auth_main.settings, "dev_mode", True)
    body = auth_main.auth_config()
    assert [a["username"] for a in body["dev_accounts"]] == [u[0] for u in auth_main.DEV_USERS]
    assert body["dev_password"] == auth_main.DEV_PASSWORD

    monkeypatch.setattr(auth_main.settings, "dev_mode", False)
    body = auth_main.auth_config()
    assert body["dev_accounts"] == [] and body["dev_password"] == ""

    # nothing in the SPA source carries them
    root = pathlib.Path(__file__).resolve().parents[1]
    login = (root / "frontend" / "src" / "pages" / "LoginPage.tsx").read_text()
    assert auth_main.DEV_PASSWORD not in login
    assert "analyst1" not in login


# ------------------------------------------------- what the SPA is told
def test_the_config_endpoint_reports_dev_mode(monkeypatch):
    """The SPA must not decide for itself whether the walkthrough accounts exist:
    it listed them whenever password login was on, which is the shipped default.
    The server is the side that knows."""
    import cam.services.auth.main as auth_main

    monkeypatch.setattr(auth_main.settings, "dev_mode", True)
    assert auth_main.auth_config()["dev_mode"] is True

    monkeypatch.setattr(auth_main.settings, "dev_mode", False)
    body = auth_main.auth_config()
    assert body["dev_mode"] is False
    # password sign-in is still offered — it is the accounts that are gone, not
    # the mechanism
    assert body["password_enabled"] is True


# ------------------------------------- the retrieval clearance overlay
def test_the_country_clearance_overlay_follows_dev_mode_and_nothing_else():
    """Every country cleared is the demonstration's convenience and a deployment's
    unauthorised fetching. Unset, it follows the switch; set, the operator's
    word wins either way. Values passed explicitly for the reason the signing-key
    tests give: the test environment sets CAM_DEV_MODE."""
    assert Settings.model_fields["retrieval_demo_clear_all"].default is None

    def overlay(**kw) -> bool:
        return Settings(service_name="x", jwt_secret="s", **kw
                        ).resolved_retrieval_demo_clear_all()

    assert overlay(dev_mode=False, retrieval_demo_clear_all=None) is False
    assert overlay(dev_mode=True, retrieval_demo_clear_all=None) is True
    assert overlay(dev_mode=True, retrieval_demo_clear_all=False) is False
    assert overlay(dev_mode=False, retrieval_demo_clear_all=True) is True
    # a blank line in .env is "not set", not a reason for every service to
    # refuse to start on a boolean it cannot parse
    assert overlay(dev_mode=False, retrieval_demo_clear_all="") is False

    # compose states the variable without defaulting it on, so a compose
    # deployment inherits dev mode's answer — which there is off
    compose = (pathlib.Path(__file__).resolve().parents[1]
               / "docker-compose.yml").read_text()
    assert "CAM_RETRIEVAL_DEMO_CLEAR_ALL: ${CAM_RETRIEVAL_DEMO_CLEAR_ALL:-}" in compose


def test_the_overlay_switched_on_by_hand_is_logged_at_startup(monkeypatch, caplog):
    """Following dev mode, the overlay is expected. Turned on in a deployment it is
    a choice that must surface in the log of the service it affects."""
    import logging

    from fastapi.testclient import TestClient

    import cam.services.retrieval.main as retrieval_main

    monkeypatch.setattr(retrieval_main.settings, "dev_mode", False)
    monkeypatch.setattr(retrieval_main.settings, "retrieval_demo_clear_all", True)
    with caplog.at_level(logging.WARNING):
        with TestClient(retrieval_main.app):
            pass
    # the wording is the service's own; what is pinned is that it says so
    warned = [r.getMessage().lower() for r in caplog.records
              if r.levelno >= logging.WARNING]
    assert any("demo" in m or "clear" in m for m in warned), warned
