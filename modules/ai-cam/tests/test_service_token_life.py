"""How long a service token lives (VD-05).

A deployment mints service tokens that live ten minutes (NFR-06). The life is
one module constant, so the test run can lengthen it: the test files mint
their tokens when they are imported, and one whole `make test` run takes
longer than ten minutes, so its last files used to fail on expired tokens.
"""
from __future__ import annotations

import os
import subprocess
import sys

import jwt

from cam.common import security
from cam.common.config import get_settings


def test_a_service_token_lives_as_long_as_the_module_constant_says(monkeypatch):
    monkeypatch.setattr(security, "SERVICE_TOKEN_MINUTES", 7)
    settings = get_settings("tests")
    token = security.create_service_token(settings, "tests")
    claims = jwt.decode(token, settings.jwt_secret, algorithms=[security.ALGORITHM])
    assert claims["exp"] - claims["iat"] == 7 * 60
    assert claims["typ"] == "service"


def test_a_deployment_mints_ten_minute_service_tokens():
    """Read in a process of its own: the test run's conftest lengthens it."""
    out = subprocess.run(
        [sys.executable, "-c",
         "from cam.common import security; print(security.SERVICE_TOKEN_MINUTES)"],
        capture_output=True, text=True, env=dict(os.environ), check=True)
    assert out.stdout.strip() == "10"


def test_the_test_run_mints_service_tokens_that_outlive_one_whole_run():
    """One `make test` run takes about 12 minutes on the reference machine."""
    assert security.SERVICE_TOKEN_MINUTES >= 180
    settings = get_settings("tests")
    claims = jwt.decode(security.create_service_token(settings, "tests"), settings.jwt_secret,
                        algorithms=[security.ALGORITHM])
    assert claims["exp"] - claims["iat"] >= 180 * 60
