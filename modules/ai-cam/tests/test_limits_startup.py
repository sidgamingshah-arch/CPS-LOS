"""A service refuses to start on a value outside its limit (ADR-0046).

As it refuses on the published signing key (ADR-0014), and for the same
reason: a warning in a log nobody reads is not a control. A non-number already
stopped every service at `Settings()`; an out-of-range number started it, and
was found later, where it was used, if at all. The refusal names every
offender, `CAM_X=value (allowed lo to hi)`, and comes after the security
refusal, never before it, in every service and the gateway.
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from cam.common import limits
from cam.common.app_factory import (InsecureConfiguration, create_app,
                                    refuse_out_of_range_configuration)
from cam.common.config import DEV_JWT_SECRET, Settings
from tests.test_dev_mode import APP_MODULES
from tests.test_env_example import ENV_FILES, assignments


def _settings(**values) -> Settings:
    # values passed explicitly: the test environment's own would prove nothing
    return Settings(service_name="limits", jwt_secret="an-operator-secret", dev_mode=False,
                    **values)


def _refusal(settings: Settings) -> str:
    with pytest.raises(limits.ConfigurationOutOfRange) as exc:
        create_app(settings, "limits")
    return str(exc.value)


def _import(module: str, tmp_path, *, drop: tuple[str, ...] = (), **env) -> subprocess.CompletedProcess:
    environ = {k: v for k, v in os.environ.items() if k not in drop}
    environ.update(env, CAM_DATA_DIR=str(tmp_path))
    return subprocess.run([sys.executable, "-c", f"import {module}; print('STARTED')"],
                          capture_output=True, text=True, env=environ)


@pytest.fixture
def env_reads(monkeypatch):
    """The process's record of env-only reads, emptied for the test and put back
    after, so a value this test refuses cannot stop a service imported later."""
    monkeypatch.setattr(limits, "_ENV_PROBLEMS", {})
    monkeypatch.setattr(limits, "_ENV_VALUES", {})


# ------------------------------------------------------- in one process
def test_a_service_refuses_to_start_on_an_out_of_range_setting():
    message = _refusal(_settings(jwt_ttl_minutes=0))
    # the message names the variable, the value and the range, or it is a riddle
    assert "CAM_JWT_TTL_MINUTES=0 (allowed 1 to 1440)" in message
    # every offender, not the first one found
    message = _refusal(_settings(jwt_ttl_minutes=0, smtp_port=70000,
                                 retrieval_terms_model_floor=0.3))
    for part in ("CAM_JWT_TTL_MINUTES=0 (allowed 1 to 1440)",
                 "CAM_SMTP_PORT=70000 (allowed 1 to 65535)",
                 "CAM_RETRIEVAL_TERMS_MODEL_FLOOR=0.3 (allowed 0.5 to 1)"):
        assert part in message, message
    # a value inside its range starts, as it always did
    assert create_app(_settings(jwt_ttl_minutes=1440), "limits")


def test_the_call_deadline_and_its_attempts_are_checked():
    assert "CAM_GENAI_DEADLINE_SECONDS=5 (allowed 10 to 1800)" in _refusal(
        _settings(genai_deadline_seconds=5, genai_timeout_seconds=5))
    assert "CAM_GENAI_DEADLINE_SECONDS=1900 (allowed 10 to 1800)" in _refusal(
        _settings(genai_deadline_seconds=1900))
    assert "CAM_GENAI_MAX_ATTEMPTS=0 (allowed 1 to 8)" in _refusal(_settings(genai_max_attempts=0))
    assert "CAM_GENAI_MAX_ATTEMPTS=9 (allowed 1 to 8)" in _refusal(_settings(genai_max_attempts=9))
    # one attempt is how an operator switches retries off
    assert create_app(_settings(genai_max_attempts=1), "limits")


def test_the_timeout_cannot_exceed_the_deadline_at_startup():
    """An attempt never outlives the call's deadline, so a longer timeout is a
    number that buys nothing: the environment is held to the same rule as the
    LLM endpoint form."""
    message = _refusal(_settings(genai_timeout_seconds=155, genai_deadline_seconds=150))
    assert "CAM_GENAI_TIMEOUT_SECONDS=155 (must be at most CAM_GENAI_DEADLINE_SECONDS=150)" \
        in message
    assert create_app(_settings(genai_deadline_seconds=100, genai_timeout_seconds=100), "limits")


def test_the_deadline_stays_under_the_gateways_cut_off(monkeypatch):
    from cam.gateway import main as gateway
    # one constant: the gateway's client waits exactly what the rule says
    assert gateway.PROXY_TIMEOUT_SECONDS == limits.PROXY_TIMEOUT_SECONDS
    assert gateway.client.timeout.read == limits.PROXY_TIMEOUT_SECONDS
    # the model plane has its own, longer cut-off (D-23), and the rule names it
    assert gateway.MODEL_PROXY_TIMEOUT_SECONDS == limits.MODEL_PROXY_TIMEOUT_SECONDS
    monkeypatch.setattr(limits, "MODEL_PROXY_TIMEOUT_SECONDS", 1800.0)
    assert "CAM_GENAI_DEADLINE_SECONDS=1800 (must leave 15 s under the gateway's 1800 s " \
           "cut-off for model calls)" in _refusal(_settings())


def test_overlap_not_below_chunk_size_refuses_to_start():
    """The chunker clamped it silently into 0..size-1, so an operator who set
    the overlap to the size got chunks they did not ask for."""
    message = _refusal(_settings(rag_chunk_size=1200, rag_chunk_overlap=1200))
    assert "CAM_RAG_CHUNK_OVERLAP=1200 (must be less than CAM_RAG_CHUNK_SIZE=1200)" in message
    assert create_app(_settings(rag_chunk_size=1200, rag_chunk_overlap=1199), "limits")


def test_the_range_check_runs_in_dev_mode():
    """The signing-key guard steps aside in dev mode, because the published key
    is what a development stack runs on. A range is about the value, not about
    who is running it: a 0-minute token is as broken on a laptop."""
    message = _refusal(Settings(service_name="limits", jwt_secret=DEV_JWT_SECRET,
                                dev_mode=True, jwt_ttl_minutes=0))
    assert "CAM_JWT_TTL_MINUTES=0" in message


def test_settings_objects_below_a_floor_still_build():
    """The bounds are checked when a service starts, never by `Settings` itself:
    the tests and the retrieval harness build settings below the floors and rely
    on what those values do where they are used."""
    built = Settings(service_name="limits", retrieval_min_host_interval_seconds=0.0,
                     max_upload_mb=0, retrieval_max_document_mb=0,
                     document_validity_warning_days=-4, rag_chunk_size=10, jwt_ttl_minutes=0)
    assert (built.retrieval_min_host_interval_seconds, built.max_upload_mb,
            built.retrieval_max_document_mb, built.document_validity_warning_days,
            built.rag_chunk_size, built.jwt_ttl_minutes) == (0.0, 0, 0, -4, 10, 0)
    named = " ".join(limits.check_settings(built))
    for name in ("CAM_RETRIEVAL_MIN_HOST_INTERVAL_SECONDS", "CAM_MAX_UPLOAD_MB",
                 "CAM_RETRIEVAL_MAX_DOCUMENT_MB", "CAM_RAG_CHUNK_SIZE", "CAM_JWT_TTL_MINUTES"):
        assert name in named, name
    # a negative warning window keeps its documented reading, as 0
    assert "CAM_DOCUMENT_VALIDITY_WARNING_DAYS" not in named


def test_an_env_only_knob_is_read_without_raising(env_reads, monkeypatch):
    """Read at import, before any app exists, so a bad value cannot raise there:
    it would come before the security refusal. It is read as its default, noted,
    and refused by the startup check."""
    monkeypatch.setenv("CAM_JOB_LEASE_SECONDS", "0")
    assert limits.env_number("CAM_JOB_LEASE_SECONDS", 600) == 600
    monkeypatch.setenv("CAM_MAX_SECTION_ATTEMPTS", "3.5")
    assert limits.env_number("CAM_MAX_SECTION_ATTEMPTS", 3) == 3
    monkeypatch.setenv("CAM_TAGGING_CACHE_TTL_SECONDS", "nan")
    assert limits.env_number("CAM_TAGGING_CACHE_TTL_SECONDS", 60.0) == 60.0
    with pytest.raises(limits.ConfigurationOutOfRange) as exc:
        refuse_out_of_range_configuration(_settings())
    for part in ("CAM_JOB_LEASE_SECONDS=0 (allowed 60 to 7200)",
                 "CAM_MAX_SECTION_ATTEMPTS=3.5 (allowed 1 to 10)",
                 "CAM_TAGGING_CACHE_TTL_SECONDS=nan (allowed 0 to 3600)"):
        assert part in str(exc.value), str(exc.value)
    # a good value read again replaces the problem, and keeps its type
    monkeypatch.setenv("CAM_JOB_LEASE_SECONDS", "900")
    monkeypatch.setenv("CAM_MAX_SECTION_ATTEMPTS", " 4 ")
    monkeypatch.setenv("CAM_TAGGING_CACHE_TTL_SECONDS", "30")
    assert limits.env_number("CAM_JOB_LEASE_SECONDS", 600) == 900
    assert limits.env_number("CAM_MAX_SECTION_ATTEMPTS", 3) == 4
    monkeypatch.setenv("CAM_JOB_LEASE_SECONDS", "900.0")
    lease = limits.env_number("CAM_JOB_LEASE_SECONDS", 600)
    assert lease == 900 and isinstance(lease, int)
    ttl = limits.env_number("CAM_TAGGING_CACHE_TTL_SECONDS", 60.0)
    assert ttl == 30.0 and isinstance(ttl, float)
    # blank means unset
    monkeypatch.setenv("CAM_JOB_LEASE_SECONDS", "")
    assert limits.env_number("CAM_JOB_LEASE_SECONDS", 600) == 600
    refuse_out_of_range_configuration(_settings())


def test_the_heartbeat_fits_three_times_in_the_lease(env_reads, monkeypatch):
    """A running job renews its lease (ADR-0044); a beat less often than a third
    of the lease leaves one late beat between a live job and its requeue."""
    monkeypatch.setenv("CAM_JOB_HEARTBEAT_SECONDS", "300")
    limits.env_number("CAM_JOB_LEASE_SECONDS", 600)
    limits.env_number("CAM_JOB_HEARTBEAT_SECONDS", 60)
    with pytest.raises(limits.ConfigurationOutOfRange) as exc:
        refuse_out_of_range_configuration(_settings())
    assert "CAM_JOB_HEARTBEAT_SECONDS=300 (must be at most a third of " \
           "CAM_JOB_LEASE_SECONDS=600)" in str(exc.value)
    monkeypatch.setenv("CAM_JOB_HEARTBEAT_SECONDS", "200")
    limits.env_number("CAM_JOB_HEARTBEAT_SECONDS", 60)
    refuse_out_of_range_configuration(_settings())


# ------------------------------------------------------- each service, as started
@pytest.mark.parametrize("module", APP_MODULES)
def test_every_service_refuses_an_out_of_range_setting(module, tmp_path):
    """Imported in a SUBPROCESS, as test_dev_mode does: a guard proven in
    isolation says nothing about whether each app is behind it."""
    r = _import(module, tmp_path, CAM_JWT_TTL_MINUTES="0")
    assert "ConfigurationOutOfRange" in r.stderr, module + r.stdout + r.stderr
    assert "CAM_JWT_TTL_MINUTES=0 (allowed 1 to 1440)" in r.stderr
    assert "STARTED" not in r.stdout


@pytest.mark.parametrize("module, name, value, says", [
    ("cam.services.orchestration.main", "CAM_JOB_LEASE_SECONDS", "0", "(allowed 60 to 7200)"),
    ("cam.services.orchestration.main", "CAM_MAX_SECTION_ATTEMPTS", "abc", "(allowed 1 to 10)"),
    ("cam.services.orchestration.main", "CAM_JOB_HEARTBEAT_SECONDS", "300",
     "(must be at most a third of CAM_JOB_LEASE_SECONDS=600)"),
    ("cam.services.orchestration.main", "CAM_BLOCKED_RUN_GRACE_SECONDS", "-1",
     "(allowed 0 to 3600)"),
    ("cam.gateway.main", "CAM_GATEWAY_RATE_LIMIT_PER_MINUTE", "0", "(allowed 10 to 100000)"),
    ("cam.gateway.main", "CAM_GATEWAY_SERVICE_RATE_LIMIT_PER_MINUTE", "5",
     "(allowed 10 to 1000000)"),
    ("cam.services.tagging.main", "CAM_TAGGING_CACHE_TTL_SECONDS", "-1", "(allowed 0 to 3600)"),
])
def test_an_env_only_knob_out_of_range_refuses_to_start(module, name, value, says, tmp_path):
    r = _import(module, tmp_path, **{name: value})
    assert "ConfigurationOutOfRange" in r.stderr, module + r.stdout + r.stderr
    assert f"{name}={value} {says}" in r.stderr, r.stderr[-800:]


@pytest.mark.parametrize("module", ["cam.gateway.main", "cam.services.orchestration.main",
                                    "cam.services.tagging.main",
                                    "cam.services.master_config.main"])
def test_a_range_error_never_precedes_the_security_refusal(module, tmp_path):
    """The values out of range here are read at import, before any app exists.
    Read with a plain int(), a bad one raised there, ahead of the refusal that
    says the deployment is signing tokens with a published key."""
    r = _import(module, tmp_path, drop=("CAM_DEV_MODE", "CAM_JWT_SECRET"),
                CAM_JWT_TTL_MINUTES="0", CAM_JOB_LEASE_SECONDS="0",
                CAM_MAX_SECTION_ATTEMPTS="abc", CAM_GATEWAY_RATE_LIMIT_PER_MINUTE="lots",
                CAM_TAGGING_CACHE_TTL_SECONDS="soon")
    assert "InsecureConfiguration" in r.stderr, module + r.stdout + r.stderr
    assert "ConfigurationOutOfRange" not in r.stderr
    assert "ValueError" not in r.stderr


@pytest.mark.parametrize("rel", ENV_FILES)
def test_every_service_starts_on_the_values_the_env_examples_ship(rel, tmp_path):
    """Every number each file sets, set at once, and every service imported
    under it in one process."""
    numbers = {name: raw for name, raw in assignments(rel, commented=False).items()
               if raw != "" and (name[len("CAM_"):].lower() in limits.SETTINGS
                                 or name in limits.ENV_ONLY)}
    assert numbers, rel
    code = "; ".join(f"import {m}" for m in APP_MODULES) + "; print('STARTED')"
    environ = {**os.environ, **numbers, "CAM_DATA_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=environ)
    assert r.returncode == 0 and "STARTED" in r.stdout, (rel, numbers, r.stderr[-1500:])
