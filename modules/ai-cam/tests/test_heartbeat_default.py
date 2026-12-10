"""A lease alone never refuses on a heartbeat nobody set (ADR-0044, ADR-0046).

The heartbeat must be at most a third of the lease. Its default was a fixed
60 s, so `CAM_JOB_LEASE_SECONDS=120`, inside the lease's own row of 60 to
7200 s, refused to start, naming `CAM_JOB_HEARTBEAT_SECONDS=60`, a variable the
operator never set: the lease's real floor was 180 s. Unset, the heartbeat now
follows the lease, a third of it and at most 60 s, and the rule holds only a
heartbeat the operator set.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

from cam.common import limits
from tests.test_env_example import ROOT, assignments

STARTED = ("import cam.services.orchestration.main; "
           "from cam.services.orchestration import worker; "
           "print('HEARTBEAT', worker.JOB_HEARTBEAT_SECONDS)")


@pytest.fixture
def env_reads(monkeypatch):
    """The process's record of env-only reads, emptied for the test and put
    back after."""
    monkeypatch.setattr(limits, "_ENV_PROBLEMS", {})
    monkeypatch.setattr(limits, "_ENV_VALUES", {})


def _orchestration(tmp_path, **env) -> subprocess.CompletedProcess:
    environ = {k: v for k, v in os.environ.items()
               if k not in ("CAM_JOB_LEASE_SECONDS", "CAM_JOB_HEARTBEAT_SECONDS")}
    environ.update(env, CAM_DATA_DIR=str(tmp_path))
    return subprocess.run([sys.executable, "-c", STARTED], capture_output=True, text=True,
                          env=environ)


def test_unset_the_heartbeat_is_a_third_of_the_lease_and_at_most_a_minute():
    assert [limits.heartbeat_default(lease) for lease in (60, 120, 180, 181, 600, 7200)] == [
        20, 40, 60, 60, 60, 60]
    # never less than a second, whatever lease it is given
    assert limits.heartbeat_default(2) == 1
    # the shipped lease gives the heartbeat its row names
    lease = limits.ENV_ONLY["CAM_JOB_LEASE_SECONDS"].default
    assert limits.heartbeat_default(lease) == limits.ENV_ONLY["CAM_JOB_HEARTBEAT_SECONDS"].default


def test_a_lease_alone_starts_with_a_heartbeat_of_a_third_of_it(tmp_path):
    """The review's probe, inverted."""
    r = _orchestration(tmp_path, CAM_JOB_LEASE_SECONDS="120")
    assert "ConfigurationOutOfRange" not in r.stderr, r.stderr[-800:]
    assert r.returncode == 0 and "HEARTBEAT 40" in r.stdout, (r.stdout, r.stderr[-800:])
    # a blank heartbeat is an unset one: compose passes it that way
    r = _orchestration(tmp_path, CAM_JOB_LEASE_SECONDS="120", CAM_JOB_HEARTBEAT_SECONDS="")
    assert r.returncode == 0 and "HEARTBEAT 40" in r.stdout, (r.stdout, r.stderr[-800:])


def test_a_heartbeat_set_above_a_third_of_the_lease_still_refuses(tmp_path):
    r = _orchestration(tmp_path, CAM_JOB_LEASE_SECONDS="120", CAM_JOB_HEARTBEAT_SECONDS="60")
    assert "ConfigurationOutOfRange" in r.stderr, (r.stdout, r.stderr[-800:])
    assert ("CAM_JOB_HEARTBEAT_SECONDS=60 (must be at most a third of "
            "CAM_JOB_LEASE_SECONDS=120)") in r.stderr


def test_the_rule_holds_only_a_heartbeat_the_operator_set(env_reads, monkeypatch):
    monkeypatch.setenv("CAM_JOB_LEASE_SECONDS", "120")
    monkeypatch.delenv("CAM_JOB_HEARTBEAT_SECONDS", raising=False)
    lease = limits.env_number("CAM_JOB_LEASE_SECONDS", 600)
    assert limits.env_heartbeat(lease) == 40
    assert limits.env_problems() == []
    # read unset with any default at all, a heartbeat is not the operator's to answer for
    limits.env_number("CAM_JOB_HEARTBEAT_SECONDS", 60)
    assert limits.env_problems() == []
    # set, it is held to a third of the lease as it always was
    monkeypatch.setenv("CAM_JOB_HEARTBEAT_SECONDS", "60")
    assert limits.env_heartbeat(lease) == 60
    assert limits.env_problems() == [
        "CAM_JOB_HEARTBEAT_SECONDS=60 (must be at most a third of CAM_JOB_LEASE_SECONDS=120)"]
    monkeypatch.setenv("CAM_JOB_HEARTBEAT_SECONDS", "40")
    assert limits.env_heartbeat(lease) == 40
    assert limits.env_problems() == []


def test_the_env_files_say_how_the_heartbeat_follows_the_lease():
    lines = (ROOT / ".env.example").read_text().splitlines()

    def beside(name: str) -> str:
        """The comment straight above the variable's example line."""
        at = next(i for i, ln in enumerate(lines) if ln.strip().startswith(f"# {name}="))
        top = at
        while top > 0 and lines[top - 1].lstrip().startswith("#") \
                and not re.match(r"#\s*CAM_[A-Z0-9_]+=", lines[top - 1].strip()):
            top -= 1
        return " ".join(ln.strip().lstrip("#").strip() for ln in lines[top:at])

    assert ("Unless CAM_JOB_HEARTBEAT_SECONDS is set, the heartbeat is a third of the lease, "
            "and at most 60 s.") in beside("CAM_JOB_LEASE_SECONDS")
    assert ("Unset, it is a third of the lease and at most 60 s, so a lease of 120 s alone "
            "renews every 40 s.") in beside("CAM_JOB_HEARTBEAT_SECONDS")
    # compose passes the heartbeat only when the operator set it, so the lease
    # alone sets it there too
    assert assignments("docker-compose.yml")["CAM_JOB_HEARTBEAT_SECONDS"] == ""
