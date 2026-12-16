"""Compose passes every setting to the services (D-19, SEAM-3).

Compose has no env_file: a variable reaches a container only when its service
lists it. No CAM_KNOWLEDGE_* setting was listed, so in a compose deployment
CAM_KNOWLEDGE_EDITS_AUTO=false and CAM_KNOWLEDGE_BLOCK_ENABLED=false in .env
did nothing. Every setting the Settings class reads from a CAM_ variable now
reaches the services, with the default .env.example gives it, except the few
in NOT_PASSED, each with its reason. No container is started: each one's
environment is worked out from the compose file, as compose fills it in."""
from __future__ import annotations

import os
import pathlib
import re

import pytest
import yaml

from cam.common import limits
from cam.common.config import Settings
from tests.test_env_example import assignments

ROOT = pathlib.Path(__file__).resolve().parents[1]

# The settings no compose service is given, each with its reason.
NOT_PASSED = {
    "CAM_SERVICE_NAME": "each service passes its own name in code (get_settings), and a "
                        "variable would not change it",
    "CAM_RAG_TOP_K": "no run reads it: every run takes the business admin's rag_top_k "
                     "setting, so test_env_example keeps it out of compose",
    "CAM_KNOWLEDGE_RUN_INLINE": "a test switch, commented in .env.example: a deployment runs "
                                "the notes and merge work on a thread",
    "CAM_RETRIEVAL_RUN_INLINE": "a test switch, commented in .env.example: a deployment runs "
                                "a lookup on a thread",
    "CAM_OPIK_ENABLED": "unset means 'decide from CAM_OPIK_URL', which compose cannot pass; "
                        "a blank value is not a boolean and would stop master-config",
}

# The services whose code reads the knowledge-base settings.
KNOWLEDGE_READERS = ("document", "orchestration", "output", "genai")

# What an operator's .env must hold for compose to start at all.
REQUIRED = {"CAM_JWT_SECRET": "example-signing-key-for-a-compose-test-0123456789"}


def _services() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]


def _settings() -> set[str]:
    return {f"CAM_{name.upper()}" for name in Settings.model_fields}


_REF = re.compile(r"\$\{([A-Za-z0-9_]+)(?:(:?)([-?])([^}]*))?\}")


def _fill(value, env: dict[str, str]) -> str:
    """A compose value as the container receives it, given the operator's
    variables: `${VAR}`, `${VAR-default}`, `${VAR:-default}`, `${VAR:?error}`."""
    def one(found: re.Match) -> str:
        name, colon, kind, rest = found.groups()
        have = env.get(name)
        missing = have is None or (colon == ":" and have == "")
        if missing and kind == "?":
            raise AssertionError(f"compose refuses to start without {name}: {rest}")
        if missing and kind == "-":
            return rest
        return have or ""
    return _REF.sub(one, str(value))


def container_env(service: str, operator: dict[str, str]) -> dict[str, str]:
    block = _services()[service].get("environment") or {}
    return {name: _fill(value, operator) for name, value in block.items() if value is not None}


def settings_in(service: str, operator: dict[str, str], monkeypatch) -> Settings:
    """The settings the service's container reads: its compose environment and
    nothing else from this process."""
    for name in list(os.environ):
        if name.startswith("CAM_"):
            monkeypatch.delenv(name)
    for name, value in container_env(service, operator).items():
        monkeypatch.setenv(name, value)
    return Settings(service_name=service)


def test_every_setting_reaches_the_services_in_compose():
    given = set()
    for spec in _services().values():
        given |= {name for name, value in (spec.get("environment") or {}).items()
                  if value is not None}
    missing = sorted(_settings() - given - set(NOT_PASSED))
    assert missing == [], missing
    # the list names settings, stays short, and is true
    assert set(NOT_PASSED) <= _settings()
    assert len(NOT_PASSED) <= 6
    assert not set(NOT_PASSED) & given


def test_every_knowledge_setting_reaches_its_readers_with_the_env_example_default():
    example = assignments(".env.example")
    knowledge = sorted(name for name in _settings() if name.startswith("CAM_KNOWLEDGE_"))
    # nine before the output cap left (D-23)
    assert len(knowledge) >= 8, knowledge
    services = _services()
    for service in KNOWLEDGE_READERS:
        block = services[service]["environment"]
        for name in knowledge:
            if name in NOT_PASSED:
                assert name not in block, (service, name)
                continue
            # .env.example's value, or its commented example where it gives none
            assert block.get(name) == f"${{{name}:-{example[name]}}}", (service, name)
    # the template key is empty, which is what leaving it unset means
    assert example["CAM_KNOWLEDGE_TEMPLATE_KEY"] == ""


def test_the_knowledge_switches_in_env_reach_a_compose_deployment(monkeypatch):
    """The case the finding names: both switches set off in .env, and every
    service still read them as on."""
    operator = {**REQUIRED, "CAM_KNOWLEDGE_EDITS_AUTO": "false",
                "CAM_KNOWLEDGE_BLOCK_ENABLED": "false",
                "CAM_KNOWLEDGE_TEMPLATE_KEY": "example-contoso-template",
                "CAM_KNOWLEDGE_EDITS_MIN_WORDS": "120"}
    for service in KNOWLEDGE_READERS:
        read = settings_in(service, operator, monkeypatch)
        assert read.knowledge_edits_auto is False, service
        assert read.knowledge_block_enabled is False, service
        assert read.knowledge_template_key == "example-contoso-template", service
        assert read.knowledge_edits_min_words == 120, service
    # and with nothing set, each service reads the defaults it always had
    for service in KNOWLEDGE_READERS:
        read = settings_in(service, dict(REQUIRED), monkeypatch)
        assert (read.knowledge_edits_auto, read.knowledge_block_enabled,
                read.knowledge_template_key, read.knowledge_run_inline) == (True, True, "", False)


def test_the_connectors_vendor_reaches_the_service_that_calls_it(monkeypatch):
    """Orchestration runs the connectors. With a connector set to the SerpApi
    provider, it needs the vendor's address and key as well as the choice."""
    operator = {**REQUIRED, "CAM_CONNECTOR_SEARCH_PROVIDER": "serpapi",
                "SERPAPI_API_KEY": "example-vendor-key"}
    env = container_env("orchestration", operator)
    assert env["SERPAPI_API_KEY"] == "example-vendor-key"
    read = settings_in("orchestration", operator, monkeypatch)
    assert read.connector_search_provider == "serpapi"
    assert read.connector_serpapi_url == "https://serpapi.com/search"
    assert env[read.connector_serpapi_key_env] == "example-vendor-key"


def test_auth_lands_a_single_sign_on_at_the_configured_address(monkeypatch):
    """Auth sends a user back to CAM_APP_BASE_URL after single sign-on when no
    landing page is set, so it gets the address the emails link to."""
    operator = {**REQUIRED, "CAM_APP_BASE_URL": "https://cam.example.internal"}
    for service in ("auth", "orchestration"):
        assert settings_in(service, operator, monkeypatch).app_base_url == \
            "https://cam.example.internal", service


@pytest.mark.parametrize("service", sorted(set(_services()) - {"postgres"}))
def test_each_container_reads_its_compose_environment(service, monkeypatch):
    """With only the signing key set, every container's settings parse and are
    inside their limits: a blank default for a boolean or a number would stop
    the service at startup."""
    read = settings_in(service, dict(REQUIRED), monkeypatch)
    assert limits.check_settings(read) == [], service


def test_a_default_compose_gives_is_the_one_env_example_gives():
    example = assignments(".env.example")
    for service, spec in _services().items():
        for name, value in (spec.get("environment") or {}).items():
            found = re.fullmatch(r"\$\{(CAM_[A-Z0-9_]+):-(.+)\}", str(value))
            if found and found.group(1) == name and name in example:
                assert found.group(2) == example[name], (service, name)
