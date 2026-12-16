"""An install made before this release keeps its data when it is upgraded.

Before this release `scripts/run_stack.py` handed every service the install's
`.data-dev`, whatever `CAM_DATA_DIR` said, so that is where every systemd
install keeps its data, while its env file names `/var/lib/cam`. The stack now
uses `CAM_DATA_DIR`, and such an install, upgraded as documented, stopped at
once, its old unit making no `/var/lib/cam`, or started on an empty one made by
the new unit, with every database and upload left unread. So the stack:
- resolves its directory once, a relative one against the install, where the
  services have always resolved it, and gives that path to its logs and to
  every service, from any working directory;
- refuses to start, with nothing made and nothing started, while the directory
  `CAM_DATA_DIR` names holds no data and `.data-dev` does. A folder there that
  cannot be read, such as a volume's `lost+found`, is not data, and an entry
  whose type cannot be read hides nothing listed after it; in `.data-dev`, a
  folder that cannot be read is taken for data. The refusal says what to do
  for an install made before this release, and for a new one copied with the
  `.data-dev` of a trial;
- refuses a directory it cannot make in one plain line, never a traceback,
  naming the `StateDirectory=` a folder under /var/lib needs, which the new
  unit is given for any folder but /var/lib/cam;
and its command line exits 78 on either refusal, which the unit does not retry.

`launch.py` keeps its first-run marker in `.data-dev`, and now names that
directory to the stack it starts.

Nothing here starts a service: the children are recorded, not run, and every
stack is built on a temporary install, never on this checkout's data folder.
"""
from __future__ import annotations

import errno
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
UNIT = ROOT / "deploy" / "systemd" / "cam-platform.service"
# what the command line exits with on a refusal: sysexits.h's EX_CONFIG
EX_CONFIG = 78


def _script(name: str):
    # loaded under a private name: `run_stack` and `launch` are not packages
    spec = importlib.util.spec_from_file_location(f"_upgrade_{name}",
                                                  ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def install(monkeypatch, tmp_path):
    """`run_stack` on a temporary install, with its children recorded instead of
    started: `started` holds the data directory and the log each was handed."""
    module = _script("run_stack")
    monkeypatch.setattr(module, "ROOT", tmp_path / "install")
    module.ROOT.mkdir()
    module.started = []

    class Child:
        def __init__(self, args, **kw):
            module.started.append((kw["env"]["CAM_DATA_DIR"], kw["stdout"].name))
            kw["stdout"].close()

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(subprocess, "Popen", Child)
    return module


def _with_data(directory: pathlib.Path) -> pathlib.Path:
    """`directory` holding what a service writes there: a database and an upload."""
    (directory / "blobs").mkdir(parents=True)
    (directory / "orchestration.db").write_text("rows written before the upgrade\n")
    (directory / "blobs" / "doc-1.pdf").write_text("an uploaded document\n")
    return directory


def _entries(directory: pathlib.Path) -> list[str]:
    """Everything below `directory`, folders too; none when it does not exist."""
    return sorted(str(p.relative_to(directory)) for p in directory.rglob("*"))


def _started(module, stack) -> set[str]:
    """The data directories the services were handed, once the stack is up."""
    stack.start(wait=False)
    stack.stop()
    assert len(module.started) == len(module.SERVICES)
    return {handed for handed, _log in module.started}


# ----------------------------------------------- the data the install holds
@pytest.mark.parametrize("state", ["missing", "empty", "logs only"])
def test_the_stack_refuses_a_directory_without_the_data_the_install_holds(
        install, monkeypatch, tmp_path, state):
    """The old unit makes no /var/lib/cam ("missing"); the new one makes it empty
    ("empty"); an earlier start may have left its logs there ("logs only").
    Either way the data is still in the install's .data-dev, and starting would
    show an empty platform."""
    old = _with_data(install.ROOT / ".data-dev")
    chosen = tmp_path / "var-lib-cam"
    if state != "missing":
        chosen.mkdir()
    if state == "logs only":
        (chosen / "logs").mkdir()
        (chosen / "logs" / "gateway.log").write_text("an earlier start\n")
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    before = (_entries(old), _entries(chosen), chosen.exists())
    stack = install.Stack()
    with pytest.raises(RuntimeError) as refused:
        stack.start(wait=False)
    assert refused.type is install.UnusableDataDirectory
    assert install.started == [] and stack.procs == []
    # nothing is made in either directory
    assert (_entries(old), _entries(chosen), chosen.exists()) == before
    message = str(refused.value)
    assert str(chosen) in message and str(old) in message
    assert f"If this install was made before this release, {old} is where it kept its data" \
        in message
    assert f"move everything in it into {chosen}" in message
    assert f"If this is a new install, {old} came with the copy" in message
    assert "docs/DEPLOYMENT.md" in message
    assert "\n" not in message


def test_the_refusal_says_what_to_do_for_an_older_install_and_for_a_new_one(
        install, monkeypatch, tmp_path):
    """The stack cannot tell an install made before this release, which kept its
    data in .data-dev, from a new install copied from a checkout the platform was
    tried out in, which brings the trial's .data-dev with it. Told that the trial
    was its own, a new install moved it in: the users table was then not empty,
    so the first admin the env file names was never made, and nobody could sign
    in. So the refusal says what to do for either."""
    old = install.ROOT / ".data-dev"
    (old / "logs").mkdir(parents=True)
    (old / "auth.db").write_text("the walkthrough accounts\n")
    (old / ".seeded").write_text("the launcher's first-run marker\n")
    chosen = tmp_path / "var-lib-cam"
    chosen.mkdir()                                     # StateDirectory=cam, fresh
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    with pytest.raises(install.UnusableDataDirectory) as refused:
        install.Stack().start(wait=False)
    message = str(refused.value)
    assert "\n" not in message
    assert message.startswith(f"refusing to start: the data directory CAM_DATA_DIR names, "
                              f"{chosen}, holds no data, but {old} does. ")
    older = (f"If this install was made before this release, {old} is where it kept its "
             f"data, whatever CAM_DATA_DIR said: move everything in it into {chosen}, hidden "
             f"files included, owned by the user the service runs as, then start the service "
             f"again. The upgrade note in docs/DEPLOYMENT.md gives the commands.")
    new = (f"If this is a new install, {old} came with the copy, and holds data from trying "
           f"the platform out, not this install's: remove it and start the service again. "
           f"The platform then starts with no users, and makes its first admin as a new "
           f"install does.")
    assert older in message and new in message, message
    assert message.index(older) < message.index(new)


def test_with_data_in_both_it_starts_on_the_environments_and_says_the_other_is_not_used(
        install, monkeypatch, tmp_path, capsys):
    old = _with_data(install.ROOT / ".data-dev")
    chosen = _with_data(tmp_path / "var-lib-cam")
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    assert _started(install, install.Stack()) == {str(chosen)}
    said = [line for line in capsys.readouterr().out.splitlines() if str(old) in line]
    assert len(said) == 1, said
    assert "also holds data" in said[0] and "not used" in said[0] and str(chosen) in said[0]


def test_logs_and_empty_folders_in_the_install_are_not_data(
        install, monkeypatch, tmp_path, capsys):
    """An install whose .data-dev holds only the logs of a start, and folders a
    service made and left empty, has nothing to move."""
    old = install.ROOT / ".data-dev"
    (old / "logs").mkdir(parents=True)
    (old / "logs" / "gateway.log").write_text("the last start's log\n")
    (old / "blobs" / "extracts").mkdir(parents=True)
    chosen = tmp_path / "var-lib-cam"
    chosen.mkdir()
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    assert _started(install, install.Stack()) == {str(chosen)}
    assert str(old) not in capsys.readouterr().out


@pytest.mark.parametrize("named", ["absolute", "relative", "through a link"])
def test_the_install_directory_itself_starts(install, monkeypatch, tmp_path, capsys, named):
    """CAM_DATA_DIR may name .data-dev itself, however it is written: the paths
    are compared once resolved, and the data is where it is used."""
    old = _with_data(install.ROOT / ".data-dev")
    value = {"absolute": str(old), "relative": ".data-dev",
             "through a link": str(tmp_path / "link")}[named]
    if named == "through a link":
        (tmp_path / "link").symlink_to(old)
    monkeypatch.setenv("CAM_DATA_DIR", value)
    monkeypatch.chdir(tmp_path)
    handed = str(tmp_path / "link") if named == "through a link" else str(old)
    assert _started(install, install.Stack()) == {handed}
    assert "also holds data" not in capsys.readouterr().out


def test_what_counts_as_data(install, tmp_path):
    """A file anywhere below the directory, outside its own logs/ folder. A
    folder alone is not data, nor is a directory that does not exist."""
    holds = install.holds_data
    directory = tmp_path / "data"
    assert holds(directory) is False
    directory.mkdir()
    assert holds(directory) is False
    (directory / "blobs" / "extracts").mkdir(parents=True)
    (directory / "logs").mkdir()
    (directory / "logs" / "gateway.log").write_text("a start's log\n")
    assert holds(directory) is False
    # only the directory's own logs/ is set aside
    (directory / "retrieval" / "logs").mkdir(parents=True)
    (directory / "retrieval" / "logs" / "note").write_text("kept by a service\n")
    assert holds(directory) is True
    shutil.rmtree(directory / "retrieval")
    (directory / "blobs" / "extracts" / ".hidden").write_text("a hidden file is a file\n")
    assert holds(directory) is True


# ------------------------------------------ a folder the service cannot read
class _Listing:
    """What `os.scandir` gives, its entries in name order, so a search through
    them meets each folder at a known turn."""

    def __init__(self, entries):
        self.entries = entries

    def __enter__(self):
        return iter(self.entries)

    def __exit__(self, *exc):
        return False


def _cannot_read(monkeypatch, folder: pathlib.Path) -> None:
    """`folder` as the service's user finds a volume's lost+found, root's with
    mode 0700: listing it is refused. The tests may run as root, which can list
    any folder, so the refusal is made here."""
    scandir = os.scandir

    def listing(path="."):
        if not isinstance(path, int) and os.fspath(path) == str(folder):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(folder))
        with scandir(path) as entries:
            return _Listing(sorted(entries, key=lambda entry: entry.name))

    monkeypatch.setattr(os, "scandir", listing)


@pytest.mark.parametrize("unreadable", [True, False])
def test_a_folder_that_cannot_be_read_is_data_only_when_the_reading_says_so(
        install, monkeypatch, tmp_path, unreadable):
    """.data-dev is read failing closed: a folder there that cannot be read may
    hold the install's data. The directory the services are about to use is
    not: there a folder that cannot be read is not data, and the search goes on
    past it to what can be read."""
    volume = tmp_path / "volume"
    (volume / "lost+found").mkdir(parents=True)
    _cannot_read(monkeypatch, volume / "lost+found")
    assert install.holds_data(volume) is True                  # by default, failing closed
    assert install.holds_data(volume, unreadable=unreadable) is unreadable
    # a file seen is data either way, past the folder that cannot be read
    (volume / "blobs").mkdir()
    (volume / "blobs" / "doc-1.pdf").write_text("an uploaded document\n")
    assert install.holds_data(volume, unreadable=unreadable) is True


def test_an_empty_volume_whose_lost_and_found_cannot_be_read_is_refused(
        install, monkeypatch, tmp_path):
    """A volume mounted on the data directory brings a lost+found that only root
    can read. Taken for data, it started the platform on the empty volume, with
    every database and upload left in .data-dev."""
    old = _with_data(install.ROOT / ".data-dev")
    chosen = tmp_path / "var-lib-cam"
    (chosen / "lost+found").mkdir(parents=True)
    _cannot_read(monkeypatch, chosen / "lost+found")
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    before = (_entries(old), _entries(chosen))
    stack = install.Stack()
    with pytest.raises(RuntimeError) as refused:
        stack.start(wait=False)
    assert refused.type is install.UnusableDataDirectory
    assert install.started == [] and stack.procs == []
    # nothing is made in either directory
    assert (_entries(old), _entries(chosen)) == before
    message = str(refused.value)
    assert message.startswith(f"refusing to start: the data directory CAM_DATA_DIR names, "
                              f"{chosen}, holds no data, but {old} does. ")


def test_a_volume_that_holds_a_file_besides_its_lost_and_found_is_started_on(
        install, monkeypatch, tmp_path, capsys):
    """A file seen in the directory is data, whatever else in it cannot be read."""
    old = _with_data(install.ROOT / ".data-dev")
    chosen = tmp_path / "var-lib-cam"
    (chosen / "lost+found").mkdir(parents=True)
    (chosen / "auth.db").write_text("the users of this install\n")
    _cannot_read(monkeypatch, chosen / "lost+found")
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    assert install.holds_data(chosen, unreadable=False) is True
    assert _started(install, install.Stack()) == {str(chosen)}
    said = [line for line in capsys.readouterr().out.splitlines() if str(old) in line]
    assert len(said) == 1 and "also holds data, and is not used" in said[0], said


def test_a_data_dev_folder_that_cannot_be_read_keeps_the_stack_off_an_empty_directory(
        install, monkeypatch, tmp_path):
    """.data-dev is read failing closed: a folder there that the service's user
    cannot read may hold the install's data, so the stack does not start on an
    empty directory while it might. Read as the directory the services are
    about to use is read, it would start there, with that data left unread."""
    old = install.ROOT / ".data-dev"
    (old / "blobs").mkdir(parents=True)
    (old / "blobs" / "doc-1.pdf").write_text("an uploaded document\n")
    _cannot_read(monkeypatch, old / "blobs")
    chosen = tmp_path / "var-lib-cam"
    chosen.mkdir()
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    before = (_entries(old), _entries(chosen))
    stack = install.Stack()
    with pytest.raises(RuntimeError) as refused:
        stack.start(wait=False)
    assert refused.type is install.UnusableDataDirectory
    assert install.started == [] and stack.procs == []
    # nothing is made in either directory
    assert (_entries(old), _entries(chosen)) == before
    assert str(refused.value).startswith(f"refusing to start: the data directory CAM_DATA_DIR "
                                         f"names, {chosen}, holds no data, but {old} does. ")


class _TypeUnreadable:
    """A folder's entry whose type cannot be read: its stat is refused, as for a
    link whose target lies in a folder the service's user cannot search."""

    def __init__(self, entry):
        self.name, self.path = entry.name, entry.path

    def is_dir(self, *, follow_symlinks=True):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), self.path)


def _type_cannot_be_read(monkeypatch, folder: pathlib.Path, name: str) -> None:
    """`folder` lists its entry `name` first, and that entry's type cannot be
    read. The tests may run as root, which can stat anything, so the refusal is
    made here."""
    scandir = os.scandir

    def listing(path="."):
        with scandir(path) as entries:
            entries = list(entries)
        if not isinstance(path, int) and os.fspath(path) == str(folder):
            entries = ([_TypeUnreadable(entry) for entry in entries if entry.name == name]
                       + [entry for entry in entries if entry.name != name])
        return _Listing(entries)

    monkeypatch.setattr(os, "scandir", listing)


@pytest.mark.parametrize("name", ["logs", "cache"])
def test_an_entry_whose_type_cannot_be_read_hides_no_file_listed_after_it(
        install, monkeypatch, tmp_path, name):
    """Read with unreadable=False, an entry whose type cannot be read, such as a
    link whose target cannot be reached, ended the reading of its whole folder:
    a file listed after it was not seen, and a directory holding data read as
    holding none. Now that entry alone is passed over. Read failing closed, as
    .data-dev is, it is still taken for data."""
    directory = tmp_path / "var-lib-cam"
    directory.mkdir()
    (directory / name).symlink_to(tmp_path / "unreachable" / name)
    _type_cannot_be_read(monkeypatch, directory, name)
    assert install.holds_data(directory, unreadable=False) is False    # nothing else is there
    assert install.holds_data(directory) is True
    (directory / "auth.db").write_text("the users of this install\n")
    assert install.holds_data(directory, unreadable=False) is True
    assert install.holds_data(directory) is True


# ------------------------------------------- one directory, resolved once
@pytest.mark.parametrize("given", ["environment", "argument"])
def test_a_relative_directory_is_the_installs_from_any_working_directory(
        install, monkeypatch, tmp_path, given):
    """`.env.example` sets CAM_DATA_DIR=.data, "relative to cam-platform/", and
    the services, which run there, have always read it there. The supervisor
    made its logs against its own working directory, so started from another
    one it split the logs from the data."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    if given == "environment":
        monkeypatch.setenv("CAM_DATA_DIR", ".data")
        stack = install.Stack()
    else:
        monkeypatch.delenv("CAM_DATA_DIR", raising=False)
        stack = install.Stack(data_dir=".data")
    data = install.ROOT / ".data"
    assert stack.data_dir == str(data)
    assert _started(install, stack) == {str(data)}
    assert {pathlib.Path(log).parent for _handed, log in install.started} == {data / "logs"}
    assert list(elsewhere.iterdir()) == []


def test_the_stack_refuses_a_directory_it_cannot_make_in_one_plain_line(
        install, monkeypatch, tmp_path):
    """Below a regular file nothing can be made, whoever runs it, root too."""
    (tmp_path / "a-file").write_text("not a directory\n")
    chosen = tmp_path / "a-file" / "cam"
    monkeypatch.setenv("CAM_DATA_DIR", str(chosen))
    stack = install.Stack()
    with pytest.raises(RuntimeError) as refused:
        stack.start(wait=False)
    assert refused.type is install.UnusableDataDirectory
    assert install.started == []
    message = str(refused.value)
    assert "\n" not in message and str(chosen) in message
    assert "not a directory" in message.lower()


@pytest.mark.parametrize("directory, state_directory", [
    ("/var/lib/cam", "cam"), ("/var/lib/cam-data", "cam-data"), ("/srv/cam-data", None)])
def test_the_line_names_what_a_directory_that_cannot_be_made_needs(
        install, directory, state_directory):
    """systemd makes a folder under /var/lib for the service's user when the
    unit's StateDirectory= names it, by its path below /var/lib. The line always
    named StateDirectory=cam, so for CAM_DATA_DIR=/var/lib/cam-data it told the
    operator to copy a unit they already had, and never named the fix. A folder
    elsewhere is made by hand. Only the paths are built here: nothing is made."""
    error = PermissionError(errno.EACCES, "an exception's own message", directory)
    line = install._cannot_make(directory, error)
    assert "\n" not in line and "an exception's own message" not in line
    assert line.startswith(f"refusing to start: the data directory {directory} cannot be "
                           f"made or written to (permission denied). ")
    if state_directory:
        assert (f"Under systemd the unit must carry StateDirectory={state_directory}, which "
                f"makes {directory} for the service's user, and a unit installed before this "
                f"release has no StateDirectory= at all: copy the new unit to "
                f"/etc/systemd/system") in line, line
        assert line.endswith(" run systemctl daemon-reload."), line
        assert "created first" not in line
    else:
        assert line.endswith("A data directory outside /var/lib must be created first, owned "
                             "by the user the service runs as."), line
        assert "StateDirectory" not in line and "daemon-reload" not in line


def test_for_another_folder_under_var_lib_the_line_says_to_set_the_new_units_state_directory(
        install):
    """The new unit carries StateDirectory=cam, which makes /var/lib/cam. Copied
    in for CAM_DATA_DIR=/var/lib/cam-data, as the line said, and reloaded, it
    still made no /var/lib/cam-data, so the next start was refused again."""
    error = PermissionError(errno.EACCES, "an exception's own message", "/var/lib/cam-data")
    other = install._cannot_make("/var/lib/cam-data", error)
    assert other.endswith("a unit installed before this release has no StateDirectory= at "
                          "all: copy the new unit to /etc/systemd/system, set its "
                          "StateDirectory= to cam-data, and run systemctl daemon-reload."), other
    cam = install._cannot_make("/var/lib/cam", error)
    assert cam.endswith("a unit installed before this release has no StateDirectory= at all: "
                        "copy the new unit to /etc/systemd/system and run systemctl "
                        "daemon-reload."), cam
    assert "set its StateDirectory=" not in cam


# ------------------------------------------------------- the command line
# A copy of run_stack.py run as its own command line, its children recorded
# instead of started, every health check answered and its stop asked for as
# soon as it is up, as systemd's SIGTERM asks it: its exit status, its output
# and its traceback, if any, are its own.
DRIVER = '''\
import runpy
import signal
import subprocess
import sys
import types

import httpx


class Child:
    def __init__(self, args, **kw):
        print("child:", kw["env"]["CAM_DATA_DIR"], kw["stdout"].name)
        kw["stdout"].close()

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0


class Healthy:
    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        return types.SimpleNamespace(status_code=200)


subprocess.Popen, httpx.Client = Child, Healthy
signal.signal = lambda signum, handler: handler(signum, None)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def _command_line(tmp_path, env: dict, *args: str) -> subprocess.CompletedProcess:
    """`run_stack.py` of a temporary install, run from another working directory
    with `env` over this process's environment, less its CAM_DATA_DIR."""
    install = tmp_path / "install"
    (install / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "scripts" / "run_stack.py", install / "scripts")
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(exist_ok=True)
    environ = {k: v for k, v in os.environ.items() if k != "CAM_DATA_DIR"}
    return subprocess.run(
        [sys.executable, str(driver), str(install / "scripts" / "run_stack.py"), *args],
        cwd=elsewhere, env={**environ, **env}, capture_output=True, text=True, timeout=60)


def _children(out: subprocess.CompletedProcess) -> set[str]:
    return {line.split()[1] for line in out.stdout.splitlines() if line.startswith("child:")}


def test_the_command_line_refuses_with_status_78_naming_both_directories(tmp_path):
    """As the unit's ExecStart runs it: no --data-dir, and the env file's
    CAM_DATA_DIR naming a directory the old unit never made."""
    old = _with_data(tmp_path / "install" / ".data-dev")
    chosen = tmp_path / "var-lib-cam"
    before = _entries(old)
    out = _command_line(tmp_path, {"CAM_DATA_DIR": str(chosen)})
    assert out.returncode == EX_CONFIG, out.stdout + out.stderr
    assert _children(out) == set()
    assert "Traceback" not in out.stderr
    (line,) = out.stderr.splitlines()
    assert str(chosen) in line and str(old) in line
    # what to do, for an install made before this release and for a new one
    assert "If this install was made before this release" in line
    assert "If this is a new install" in line
    assert not chosen.exists() and _entries(old) == before


@pytest.mark.parametrize("given", ["environment", "argument"])
def test_the_command_line_refuses_a_directory_it_cannot_make_in_one_line(tmp_path, given):
    """Under the old unit nothing makes /var/lib/cam and the service's user
    cannot: that ended in a PermissionError traceback, every five seconds."""
    (tmp_path / "a-file").write_text("not a directory\n")
    chosen = tmp_path / "a-file" / "cam"
    if given == "environment":
        out = _command_line(tmp_path, {"CAM_DATA_DIR": str(chosen)})
    else:
        out = _command_line(tmp_path, {}, "--data-dir", str(chosen))
    assert out.returncode == EX_CONFIG, out.stdout + out.stderr
    assert _children(out) == set()
    assert "Traceback" not in out.stderr
    (line,) = out.stderr.splitlines()
    assert str(chosen) in line and "not a directory" in line.lower()
    # a folder outside /var/lib is made by hand: no StateDirectory= can make it
    assert "must be created first, owned by the user the service runs as" in line
    assert "StateDirectory" not in line


def test_a_data_dir_argument_starts_whatever_the_install_holds(tmp_path):
    """`--data-dir` is chosen on the command line, as e2e_demo.py chooses it, so
    the install's data is not looked for."""
    _with_data(tmp_path / "install" / ".data-dev")
    chosen = tmp_path / "e2e"
    chosen.mkdir()
    out = _command_line(tmp_path, {}, "--data-dir", str(chosen))
    assert out.returncode == 0, out.stdout + out.stderr
    assert _children(out) == {str(chosen)}


def test_the_unit_does_not_restart_a_refusal_and_tells_an_older_install_why():
    """A refusal over the data directory is fixed by the operator, not by a
    restart every five seconds; and the unit's header says what such an install
    has to do."""
    unit = UNIT.read_text()
    service, section = [], None
    for line in unit.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif section == "Service" and line and not line.startswith("#"):
            service.append(line)
    assert f"RestartPreventExitStatus={EX_CONFIG}" in service
    header = " ".join(unit[:unit.index("[Unit]")].replace("#", " ").split())
    assert "made before this release kept its data in /opt/cam/cam-platform/.data-dev" in header
    assert "refuses to start until that data is moved" in header
    assert "docs/DEPLOYMENT.md" in header


# ------------------------------------------------------------ the launcher
def test_the_launcher_names_the_directory_its_marker_is_in(monkeypatch, tmp_path):
    """`launch.py` keeps its first-run marker and its log hint in .data-dev, and
    gives the stack that directory too, whatever the environment holds."""
    launch = _script("launch")
    assert launch.DATA_DIR == launch.ROOT / ".data-dev"
    monkeypatch.setattr(launch, "ROOT", tmp_path / "install")
    monkeypatch.setattr(launch, "DATA_DIR", tmp_path / "install" / ".data-dev")
    monkeypatch.setenv("CAM_DATA_DIR", str(tmp_path / "elsewhere"))
    built = []

    class Started:
        def __init__(self, args, **kw):
            built.append(args)

        def poll(self):
            return 0

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(subprocess, "Popen", Started)
    monkeypatch.setattr(launch, "ensure_venv", lambda: pathlib.Path("/venv/bin/python"))
    monkeypatch.setattr(launch, "build_frontend", lambda: None)
    # never healthy, so nothing is seeded and no browser is opened
    monkeypatch.setattr(launch, "wait_healthy", lambda timeout=150.0: False)
    assert launch.main() == 1
    (command,) = built
    assert command[1:3] == [str(launch.ROOT / "scripts" / "run_stack.py"), "--dev"]
    assert command[command.index("--data-dir") + 1] == str(launch.DATA_DIR)
