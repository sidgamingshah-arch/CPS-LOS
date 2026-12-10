"""The stack keeps its data where its environment says.

`scripts/run_stack.py` is what the shipped systemd unit and the Windows task
run, and it hands every service the data directory it chose. It chose
`.data-dev` under the install whenever `--data-dir` was not given, which the
unit never gives, so the env file's `CAM_DATA_DIR=/var/lib/cam` had no effect:
uploaded documents, their text and the services' logs, and the SQLite files
when there is no `CAM_DB_URL`, landed in the directory an upgrade replaces. It
now takes `--data-dir`, else `CAM_DATA_DIR` from its own environment, else
`.data-dev`, and the unit has systemd create that directory for the service's
user.

Nothing here starts a service: the children are recorded, not run, and every
stack is built on a temporary install, never on this checkout's data folder.
"""
from __future__ import annotations

import importlib.util
import pathlib
import runpy
import shutil
import signal
import subprocess
import sys
import types

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
UNIT = ROOT / "deploy" / "systemd" / "cam-platform.service"
ENV_FILE = ROOT / "deploy" / "systemd" / "cam-platform.env.example"


def _run_stack():
    # loaded under a private name: `run_stack` is not a package
    spec = importlib.util.spec_from_file_location("_data_dir_run_stack",
                                                  ROOT / "scripts" / "run_stack.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _record_children(monkeypatch) -> list[dict]:
    """Each child's environment, recorded where it would have been started."""
    started: list[dict] = []

    class Child:
        def __init__(self, args, **kw):
            started.append(kw["env"])
            kw["stdout"].close()

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(subprocess, "Popen", Child)
    return started


@pytest.fixture
def stack_module(monkeypatch, tmp_path):
    """`run_stack` with its children recorded instead of started, on a
    temporary install: the stack looks in the install's `.data-dev` for data
    the directory it was given may lack, and this checkout's is not a test's."""
    module = _run_stack()
    monkeypatch.setattr(module, "ROOT", tmp_path / "install")
    module.started = _record_children(monkeypatch)
    return module


def _children(module, stack) -> set[str]:
    stack.start(wait=False)
    stack.stop()
    assert len(module.started) == len(module.SERVICES)
    return {env["CAM_DATA_DIR"] for env in module.started}


def test_the_environments_data_directory_is_used_and_handed_to_every_service(
        stack_module, monkeypatch, tmp_path):
    """As the unit starts it: no `--data-dir`, and `CAM_DATA_DIR` from its env file."""
    monkeypatch.setenv("CAM_DATA_DIR", str(tmp_path / "state"))
    stack = stack_module.Stack()
    assert stack.data_dir == str(tmp_path / "state")
    assert stack.log_dir == tmp_path / "state" / "logs"
    assert _children(stack_module, stack) == {str(tmp_path / "state")}


def test_the_data_dir_argument_wins_over_the_environment(stack_module, monkeypatch, tmp_path):
    """As `e2e_demo.py`, `live_check.py` and `browser_check.py` start it."""
    monkeypatch.setenv("CAM_DATA_DIR", str(tmp_path / "state"))
    stack = stack_module.Stack(data_dir=str(tmp_path / "e2e"))
    assert stack.data_dir == str(tmp_path / "e2e")
    assert _children(stack_module, stack) == {str(tmp_path / "e2e")}


def test_with_neither_the_data_stays_in_the_development_directory(
        stack_module, monkeypatch, tmp_path):
    """A developer's `make stack` and `launch.py` pass nothing and set nothing."""
    monkeypatch.delenv("CAM_DATA_DIR", raising=False)
    # the logs are put aside, so nothing is written under the checkout
    stack = stack_module.Stack(log_dir=str(tmp_path / "logs"))
    assert stack.data_dir == str(stack_module.ROOT / ".data-dev")
    assert _children(stack_module, stack) == {str(stack_module.ROOT / ".data-dev")}


def _command_line(monkeypatch, install: pathlib.Path, *args: str) -> set[str]:
    """The data directory each service is handed when `run_stack.py` runs as its
    own command line, with `args`: from `install`, a copy, so the `.data-dev` it
    falls back to is not the checkout's. Its children are recorded instead of
    started, every health check is answered, and it is asked to stop as soon as
    it is up, as systemd's SIGTERM asks it."""
    started = _record_children(monkeypatch)

    class Healthy:
        def __init__(self, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url):
            return types.SimpleNamespace(status_code=200)

    monkeypatch.setattr(httpx, "Client", Healthy)
    # the stop handler is called as it is set
    monkeypatch.setattr(signal, "signal", lambda signum, handler: handler(signum, None))
    script = install / "scripts" / "run_stack.py"
    monkeypatch.setattr(sys, "argv", [str(script), *args])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(script), run_name="__main__")
    assert stopped.value.code == 0
    return {env["CAM_DATA_DIR"] for env in started}


def test_the_command_line_hands_every_service_the_directory_it_chose(monkeypatch, tmp_path):
    """As the unit's ExecStart runs it, with no `--data-dir`: the env file's
    `CAM_DATA_DIR`, the logs too. A `--data-dir` on the command line wins over
    it, and with neither the data stays in the install's `.data-dev`."""
    install = tmp_path / "install"
    (install / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "run_stack.py", install / "scripts")
    monkeypatch.setenv("CAM_DATA_DIR", str(tmp_path / "state"))
    assert _command_line(monkeypatch, install) == {str(tmp_path / "state")}
    assert (tmp_path / "state" / "logs" / "gateway.log").is_file()
    assert _command_line(monkeypatch, install, "--data-dir", str(tmp_path / "e2e")) == {
        str(tmp_path / "e2e")}
    monkeypatch.delenv("CAM_DATA_DIR")
    assert _command_line(monkeypatch, install) == {str(install / ".data-dev")}


def _service_lines(unit: str) -> list[str]:
    lines, section = [], None
    for line in unit.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif section == "Service" and line and not line.startswith("#"):
            lines.append(line)
    return lines


def test_the_unit_creates_the_data_directory_and_does_not_buffer_its_output():
    """systemd creates `/var/lib/cam` for the service's user before it starts,
    as the services, which run as that user, cannot create it under /var/lib.
    And the supervisor's own lines, `stack healthy` and the warnings among
    them, reach the journal as they are written, not when it exits."""
    service = _service_lines(UNIT.read_text())
    assert "StateDirectory=cam" in service
    assert "StateDirectoryMode=0750" in service
    assert "Environment=PYTHONUNBUFFERED=1" in service
    # the env file names the same directory, and the two change together
    data_dir = [line.split("=", 1)[1] for line in ENV_FILE.read_text().splitlines()
                if line.startswith("CAM_DATA_DIR=")]
    assert data_dir == ["/var/lib/cam"]
