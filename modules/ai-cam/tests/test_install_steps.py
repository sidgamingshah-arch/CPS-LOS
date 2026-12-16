"""The documented systemd install completes, and the notes beside it are true.

The service is installed by one of three step lists: DEPLOYMENT.md section 2,
the unit's own header and OFFLINE_INSTALL.md. Each made the `cam` user with
`useradd --system --home /opt/cam`, which makes no home without `-m`, copied the
tree into /opt/cam as root, then ran the venv and pip steps as `cam`: the copy
had no parent to go into, and `cam` could not write in a copy root owned. Each
now makes /opt/cam for `cam` before the copy, and gives `cam` the copy before
any step runs as `cam`. The offline install runs from the same place, so the
unit finds what it runs. The copy leaves behind what trying the platform out
leaves in a tree, its data above all, and removes nothing; cp -r, where rsync
cannot be had, is offered only for a tree that holds none of those folders.

The notes say what the services keep in the data directory, what the unit's
`StateDirectory=` can name, where each log is, and how an install made before
this release moves its data, which the stack's refusal points to: through a
data directory or a .data-dev that is a link, overwriting nothing, and never
giving `cam` what a link inside it points to. The offline kit is built inside
the clone. Read as text, as `tests/test_dev_mode.py` reads the scripts.
"""
from __future__ import annotations

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEPLOYMENT = ROOT / "docs" / "DEPLOYMENT.md"
OFFLINE = ROOT / "deploy" / "OFFLINE_INSTALL.md"
UNIT = ROOT / "deploy" / "systemd" / "cam-platform.service"
ENV_FILE = ROOT / "deploy" / "systemd" / "cam-platform.env.example"
RUN_STACK = ROOT / "scripts" / "run_stack.py"

STEP_LISTS = ("DEPLOYMENT.md", "the unit's header", "OFFLINE_INSTALL.md")


def _between(text: str, start: str, end: str) -> str:
    at = text.index(start)
    return text[at:text.index(end, at + len(start))]


def _shell(markdown: str) -> str:
    """The shell blocks of a piece of markdown, one after another."""
    return "\n".join(re.findall(r"```bash\n(.*?)```", markdown, flags=re.S))


def _commands(block: str) -> list[str]:
    """The commands of a shell block, one to a line, without their comments."""
    commands = []
    for line in block.splitlines():
        line = re.split(r"\s+#", line.strip(), maxsplit=1)[0].strip()
        if line and not line.startswith("#"):
            commands.append(line)
    return commands


def _prose(text: str) -> str:
    """Text as it reads: comment marks, backticks and line breaks taken out."""
    return " ".join(text.replace("#", " ").replace("`", "").split())


def _region(where: str) -> str:
    """The part of each file that holds its step list, comments included."""
    if where == "DEPLOYMENT.md":
        return _between(DEPLOYMENT.read_text(), "## 2. Linux production (systemd)", "\n## 3.")
    if where == "OFFLINE_INSTALL.md":
        return _between(OFFLINE.read_text(), "## 2. On the air-gapped SERVER", "\n## Notes")
    return _between(UNIT.read_text(), "# Install:", "# Data:")


def _steps(where: str) -> list[str]:
    if where == "the unit's header":
        header = _region(where)
        return _commands("\n".join(line.lstrip("#") for line in header.splitlines()[1:]))
    return _commands(_shell(_region(where)))


def _copy_comment(where: str) -> str:
    """The comment above each step list's copy, as it reads."""
    lines = _region(where).splitlines()
    if where == "the unit's header":
        lines = [line.lstrip("#") for line in lines[1:]]
    lines = [line.strip() for line in lines]
    at = next(n for n, line in enumerate(lines) if line.startswith("sudo rsync "))
    top = at
    while top > 0 and lines[top - 1].startswith("#"):
        top -= 1
    return _prose("\n".join(lines[top:at]))


# ---------------------------------------------------------- the install
@pytest.mark.parametrize("where", STEP_LISTS)
def test_each_install_makes_opt_cam_for_cam_and_gives_it_the_copy(where):
    steps = _steps(where)

    def first(pattern: str) -> int:
        found = [n for n, step in enumerate(steps) if re.search(pattern, step)]
        assert found, (where, pattern, steps)
        return found[0]

    user = first(r"^sudo useradd --system --home /opt/cam .*\bcam$")
    parent = first(r"^sudo install -d -o cam -g cam -m 0755 /opt/cam$")
    copy = first(r"^sudo rsync -a .* \S+/ /opt/cam/cam-platform/$")
    owner = first(r"^sudo chown -R cam:cam /opt/cam/cam-platform$")
    as_cam = first(r"^sudo -u cam ")
    assert user < parent < copy < owner < as_cam, (where, steps)


# what a copy leaves behind: trial data, the tree's own venv, its node modules
EXCLUDED = ("--exclude='/.data*'", "--exclude='/.venv'", "--exclude='node_modules'")


@pytest.mark.parametrize("where", STEP_LISTS)
def test_each_install_copies_the_tree_without_what_trying_it_out_left_in_it(where):
    """The README's quick start and `make stack` leave a .data-dev of trial data
    in the checkout. Copied whole into a new install, it was refused as if it
    were the install's own data, and moved in as told, its users meant that the
    first admin the env file names was never made, so nobody could sign in. The
    copy leaves behind the trial data, the tree's own .venv and its
    node_modules, deletes nothing and can be run again; where rsync cannot be
    had, cp -r is for a tree that holds none of those folders. No step removes
    a .data* folder: run again on an install, that could delete its data."""
    steps = _steps(where)
    (copy,) = [s for s in steps if re.match(r"sudo (rsync|cp) ", s)
               and s.split()[-1].rstrip("/") == "/opt/cam/cam-platform"]
    words = copy.split()
    assert words[:3] == ["sudo", "rsync", "-a"], copy
    assert [flag for flag in EXCLUDED if flag not in words] == [], copy
    assert not [w for w in words if w.startswith(("--del", "--remove"))], copy
    # the tree's contents into the install, so a second run updates it in place
    assert words[-2].endswith("cam-platform/") and words[-1] == "/opt/cam/cam-platform/", copy
    removals = [s for s in steps if {"rm", "rmdir", "-delete"} & set(s.split())]
    assert removals == [], (where, removals)
    text = _prose(_region(where))
    assert "rsync may need installing" in text, (where, text)
    assert "cp -r is only for a tree that holds none of .data*, .venv and frontend/node_modules" \
        in text, (where, text)


@pytest.mark.parametrize("where", STEP_LISTS)
def test_each_install_offers_cp_r_only_for_a_tree_that_holds_none_of_those_folders(where):
    """cp -r was offered for "a fresh clone in which nothing has been built or
    installed (no make install, no npm ci)", and a reader checks that against
    the examples beside it. The guide's own way of trying the platform out was
    not among them: ./start-linux.sh runs scripts/launch.py, which makes .venv,
    runs npm install and makes .data-dev; `make frontend` runs npm install, and
    `make stack` makes .data-dev. A .venv copied that way is the one the venv
    step then keeps, and the install's pip runs the checkout's interpreter, or
    nothing once the checkout is gone. The condition is the folders themselves,
    with what leaves each of them."""
    said = _copy_comment(where)
    assert ("cp -r is only for a tree that holds none of .data*, .venv and frontend/node_modules, "
            "such as a fresh clone: make install, ./start-linux.sh, make stack, make frontend, "
            "npm ci and npm install each leave one of them") in said, (where, said)
    text = _prose(_region(where))
    for gone in ("(no make install, no npm ci)", "nothing has been built or installed",
                 "never been started"):
        assert gone not in text, (where, gone, text)
    # each command named leaves one of those folders in the tree it is run in
    launch = (ROOT / "scripts" / "launch.py").read_text()
    make = (ROOT / "Makefile").read_text()
    assert "scripts/launch.py" in (ROOT / "start-linux.sh").read_text()
    assert 'VENV = ROOT / ".venv"' in launch and 'DATA_DIR = ROOT / ".data-dev"' in launch
    assert '_run([npm, "install"]' in launch
    assert "python3 -m venv .venv" in make and "cd frontend && npm install" in make
    assert "scripts/run_stack.py --dev" in make and 'ROOT / ".data-dev"' in RUN_STACK.read_text()


def test_the_offline_install_says_its_ui_build_leaves_node_modules_the_server_does_not_need():
    """Section 1's optional UI build runs `npm ci` in the tree that is carried to
    the server, so that tree holds a frontend/node_modules without ever having
    been started; the gateway serves the built frontend/dist."""
    build = _between(OFFLINE.read_text(), "## 1. On an internet-connected BUILD host", "\n## 2.")
    assert "cd frontend && npm ci && npm run build" in build
    text = _prose(_region("OFFLINE_INSTALL.md"))
    assert "section 1's UI build leaves frontend/node_modules, which the server does not need" \
        in text, text


def test_the_offline_install_says_what_to_do_where_rsync_cannot_be_installed():
    """Section 1's UI build leaves frontend/node_modules in the tree carried to
    the server, so a server where rsync cannot be installed had no copy step it
    could use once the UI was built. The server never needs node_modules:
    removed from the transferred tree before the copy, that tree meets the
    condition for cp -r. No removal of .data* or .venv is named, and nothing is
    removed in the install."""
    said = _copy_comment("OFFLINE_INSTALL.md")
    removal = ("where it cannot be, remove frontend/node_modules from the transferred tree "
               "before the copy, since the server never needs it.")
    assert removal in said, said
    assert said.index(removal) < said.index("cp -r is only for a tree that holds none of"), said
    assert re.findall(r"\b(?:remove|delete|rm)\s+(\S+)", said) == ["frontend/node_modules"], said
    steps = _steps("OFFLINE_INSTALL.md")
    assert [s for s in steps if {"rm", "rmdir", "-delete"} & set(s.split())] == [], steps


def test_the_offline_install_runs_its_venv_and_pip_as_cam_where_the_unit_looks():
    """It made `.venv` in whatever directory it was run from, while the unit
    runs /opt/cam/cam-platform/.venv/bin/python from /opt/cam/cam-platform."""
    steps = _steps("OFFLINE_INSTALL.md")
    assert [s for s in steps if " -m venv " in s] == [
        "sudo -u cam python3 -m venv /opt/cam/cam-platform/.venv"]
    pip = [s for s in steps if re.search(r"\bpip install\b", s)]
    assert pip, steps
    for step in pip:
        assert step.startswith("sudo -u cam /opt/cam/cam-platform/.venv/bin/pip install "
                               "--no-index --find-links /opt/cam/cam-platform/deploy/wheelhouse "), step
    unit = UNIT.read_text()
    assert "WorkingDirectory=/opt/cam/cam-platform\n" in unit
    assert "ExecStart=/opt/cam/cam-platform/.venv/bin/python scripts/run_stack.py\n" in unit
    # what is copied into place comes from the installed tree, wherever the
    # commands are run from
    for step in steps:
        if "deploy/systemd/" in step:
            assert "/opt/cam/cam-platform/deploy/systemd/" in step, step


# ------------------------------------------------------ the data directory
# What the services keep in the data directory, as each list of it names it
KEPT = ("uploaded documents and their text", "unless Azure Blob Storage holds them",
        "the industry library", "the repository drop directory", "each service's log",
        "a SQLite database per service when CAM_DB_URL is left out")


def _data_lists() -> dict[str, str]:
    unit = UNIT.read_text()
    return {"the unit's header": _prose(_between(unit, "# Data:", "\n#\n")),
            "OFFLINE_INSTALL.md": _prose(_between(OFFLINE.read_text(), "The data lives in",
                                                  "\n\n")),
            "run_stack.py": _prose(_between(RUN_STACK.read_text(), "class Stack",
                                            "self.data_dir"))}


@pytest.mark.parametrize("where", ["the unit's header", "OFFLINE_INSTALL.md", "run_stack.py"])
def test_each_list_of_the_data_directory_names_everything_kept_there(where):
    """Besides the uploads, their text, the logs and the SQLite files, the
    retrieval service keeps its industry library there (retrieval/library),
    and the document service reads its repository drop directory from there
    (repository/), whatever database is used."""
    text = _data_lists()[where]
    assert [kept for kept in KEPT if kept not in text] == [], (where, text)


def _comment_above(lines: list[str], at: int) -> str:
    top = at
    while top > 0 and lines[top - 1].startswith("#"):
        top -= 1
    return _prose("\n".join(lines[top:at]))


def test_the_unit_and_the_env_file_say_what_state_directory_can_name():
    """`StateDirectory=` takes a name under /var/lib, and systemd ignores an
    absolute one ("StateDirectory= path is absolute, ignoring"), so "change the
    two together" held only for a folder under /var/lib. The env file, which
    the operator edits, said nothing of the unit."""
    unit = UNIT.read_text().splitlines()
    env = ENV_FILE.read_text().splitlines()
    for where, text in (
            ("the unit", _comment_above(unit, unit.index("StateDirectory=cam"))),
            ("the env file", _comment_above(env, env.index("CAM_DATA_DIR=/var/lib/cam")))):
        assert "StateDirectory= takes a name under /var/lib" in text, (where, text)
        assert "systemd ignores an absolute path" in text, (where, text)
        assert "For another folder under /var/lib, change both" in text, (where, text)
        assert "sudo install -d -o cam -g cam -m 0750 DIR" in text, (where, text)
        assert "remove the two StateDirectory lines" in text, (where, text)


def test_the_status_step_says_where_each_log_is():
    """Each service writes its own log in the data directory's logs/; the
    journal holds only the supervisor's lines."""
    block = _prose(_shell(_between(DEPLOYMENT.read_text(),
                                   "## 2. Linux production (systemd)", "\n## 3.")))
    assert "journalctl -u cam-platform -f shows the supervisor" in block
    assert "each service's log is in the data directory's logs/" in block


# ---------------------------------------------------- the upgrade note
def test_the_upgrade_note_moves_an_older_installs_data_before_it_starts_again():
    """An install made before this release kept its data in .data-dev, and the
    stack refuses to start until the data is moved: the note the refusal points
    to says how, in order, and removes nothing until the data is seen there."""
    bullet = _between(DEPLOYMENT.read_text(), "- **Upgrade:**", "\n- **Verify a host:**")
    steps = _commands(_shell(bullet))
    order = [r"^DATA=/var/lib/cam$",
             r"^sudo systemctl stop cam-platform$",
             r"^sudo cp /opt/cam/cam-platform/deploy/systemd/cam-platform\.service "
             r"/etc/systemd/system/$",
             r"^sudo systemctl daemon-reload$",
             r'^sudo install -d -o cam -g cam -m 0750 "\$DATA"$',
             r'^sudo find -H "\$DATA" -mindepth 1 -maxdepth 1 -not -name lost\+found$',
             r"^sudo find /opt/cam/cam-platform/\.data-dev/ -mindepth 1 -maxdepth 1 "
             r'-exec mv -n -t "\$DATA" \{\} \+$',
             r'^sudo chown -R cam:cam "\$\{DATA:\?\}"/$',
             r"^sudo systemctl start cam-platform$"]
    at = [next((n for n, step in enumerate(steps) if re.search(p, step)), None) for p in order]
    assert None not in at and at == sorted(at), (at, steps)
    assert not [step for step in steps if "rmdir" in step or "rm -" in step], steps
    prose = _prose(bullet)
    assert "the CAM_DATA_DIR your env file sets, as an absolute path, which the refusal names" \
        in prose
    assert "hidden files included" in prose
    assert "sign in and check that the cases and their documents are there" in prose
    assert "only then remove the empty folder: sudo rmdir /opt/cam/cam-platform/.data-dev" in prose
    # true with PostgreSQL too: these are in the data directory whatever the database
    assert "With PostgreSQL" in prose
    for kept in KEPT[:4]:
        assert kept in prose, kept


def test_the_upgrade_note_names_its_data_directory_once_and_moves_only_into_an_empty_one():
    """For a CAM_DATA_DIR other than /var/lib/cam, three of the note's lines had to
    change and only one said so: the directory is set once now, at the top. A
    .data-dev that is a link was not followed, so nothing moved and nothing was
    said; with the slash after it, find follows the link. And a move onto a
    directory that already holds data mixes the older data with it, so the note
    first checks that it holds nothing yet, apart from a volume's lost+found."""
    bullet = _between(DEPLOYMENT.read_text(), "- **Upgrade:**", "\n- **Verify a host:**")
    block = _shell(bullet)
    steps = _commands(block)
    # set once, at the top, with what else it may be
    assert steps[0] == "DATA=/var/lib/cam", steps
    assert [s for s in steps if s.startswith("DATA=")] == ["DATA=/var/lib/cam"], steps
    assert ("DATA=/var/lib/cam   # the CAM_DATA_DIR your env file sets, as an absolute path, "
            "which the refusal names") in block
    assert [s for s in steps if "/var/lib/cam" in s] == ["DATA=/var/lib/cam"], steps
    # the three lines that name the directory use it, and the check comes first
    made = 'sudo install -d -o cam -g cam -m 0750 "$DATA"'
    check = 'sudo find -H "$DATA" -mindepth 1 -maxdepth 1 -not -name lost+found'
    move = ('sudo find /opt/cam/cam-platform/.data-dev/ -mindepth 1 -maxdepth 1 '
            '-exec mv -n -t "$DATA" {} +')
    owned = 'sudo chown -R cam:cam "${DATA:?}"/'
    assert [s for s in (made, check, move, owned) if s not in steps] == [], steps
    assert steps.index(made) < steps.index(check) < steps.index(move) < steps.index(owned)
    assert f"{check}   # must print nothing\n" in block, block
    prose = _prose(bullet)
    assert "The first find must print nothing" in prose, prose
    assert "apart from the lost+found of a volume mounted there" in prose, prose
    assert "the move would then mix the older data with what the service has written since" \
        in prose, prose
    assert "If it prints anything, stop there and move nothing" in prose, prose
    assert "the slash after .data-dev makes it follow a link" in prose, prose


def test_the_upgrade_note_follows_a_data_directory_that_is_a_link_and_overwrites_nothing():
    """/var/lib/cam may be a link to a bigger disk, which StateDirectory= accepts.
    find and chown -R do not follow a link they are given, so the check printed
    nothing whatever the folder behind the link held, the move then overwrote
    what the service had written there, and the chown never reached the files
    moved in. -H follows it for the check, as the slash after .data-dev follows
    a linked .data-dev, and the slash after "${DATA:?}" follows it for the
    chown: a bare "$DATA"/ would follow it too, but with DATA unset would read
    `chown -R cam:cam /`. And mv -n overwrites nothing: an entry of the same
    name, a file or a folder, stays in .data-dev, and the rmdir at the end
    fails on it."""
    bullet = _between(DEPLOYMENT.read_text(), "- **Upgrade:**", "\n- **Verify a host:**")
    steps = _commands(_shell(bullet))
    check = 'sudo find -H "$DATA" -mindepth 1 -maxdepth 1 -not -name lost+found'
    move = ('sudo find /opt/cam/cam-platform/.data-dev/ -mindepth 1 -maxdepth 1 '
            '-exec mv -n -t "$DATA" {} +')
    owned = 'sudo chown -R cam:cam "${DATA:?}"/'
    assert [s for s in (check, move, owned) if s not in steps] == [], steps
    # no find or chown is given the data directory without following it
    assert [s for s in steps if s.startswith('sudo find "$DATA"')] == [], steps
    assert [s for s in steps if s.startswith("sudo chown ")] == [owned], steps
    assert '"$DATA"/' not in bullet, bullet
    prose = _prose(bullet)
    assert ("the slash after .data-dev makes it follow a link, should .data-dev be one, just as "
            "-H makes the first find follow a data directory that is a link, and the slash after "
            '"${DATA:?}" does the same for the chown.') in prose, prose
    assert ("mv -n never overwrites anything: an entry of the same name, a file or a folder, is "
            "left in .data-dev, should the check be skipped or such an entry be there somehow.") \
        in prose, prose


def test_the_upgrade_notes_data_directory_is_the_absolute_path_the_refusal_names():
    """The note's DATA line invited the CAM_DATA_DIR the env file sets. A
    relative one, as .env.example's `.data`, was then taken against the
    operator's working directory, while the stack takes it against the install:
    the data left .data-dev for the wrong folder, and the next start met no
    refusal and ran on an empty directory. It then named only the directory the
    refusal names, but the note is run in place of the restart, so that refusal
    may never have been seen: with an env file naming /srv/cam-data and DATA
    kept as written, the data went to /var/lib/cam and the stack started on an
    empty /srv/cam-data, where nobody could sign in. It names the env file's
    value again, as the absolute path the refusal names."""
    block = _shell(_between(DEPLOYMENT.read_text(), "- **Upgrade:**", "\n- **Verify a host:**"))
    (line,) = [ln.strip() for ln in block.splitlines() if ln.strip().startswith("DATA=")]
    assert line == ("DATA=/var/lib/cam   # the CAM_DATA_DIR your env file sets, as an absolute "
                    "path, which the refusal names (a relative one is under "
                    "/opt/cam/cam-platform)"), line


def test_the_upgrade_note_says_how_to_remove_a_data_dev_that_is_a_link():
    """Its last step, `sudo rmdir /opt/cam/cam-platform/.data-dev`, fails on a
    link ("Not a directory"). The note had the link removed first, and once it
    was gone nothing named the folder it pointed to, whose rmdir fails on an
    entry mv -n left there: that folder is removed first, named through the
    link, and only then the link. And rmdir says only "Directory not empty", so
    `ls -A` shows what was left."""
    prose = _prose(_between(DEPLOYMENT.read_text(), "- **Upgrade:**", "\n- **Verify a host:**"))
    folder = "only then remove the empty folder: sudo rmdir /opt/cam/cam-platform/.data-dev."
    behind = ('If .data-dev is a link, first remove the folder it points to, sudo rmdir '
              '"$(readlink -f /opt/cam/cam-platform/.data-dev)", which fails if anything is left '
              'in it,')
    link = "and only then remove the link, sudo rm /opt/cam/cam-platform/.data-dev."
    assert [part for part in (folder, behind, link) if part not in prose] == [], prose
    assert prose.index(folder) < prose.index(behind) < prose.index(link), prose
    assert prose.count("sudo rm /opt/cam/cam-platform/.data-dev") == 1, prose
    assert ("If so, the rmdir at the end fails, and sudo ls -A on that folder shows what was "
            "left.") in prose, prose
    assert "fails and shows it" not in prose, prose


def test_the_upgrade_notes_chown_changes_a_link_inside_never_what_it_points_to():
    """With -R and -H, GNU chown acts on the target of every link it meets
    inside the tree: its default, --dereference, is turned off for -R only when
    the traversal is -P. So a link that anything running as cam left in
    .data-dev was carried in by the move, and the note's `chown -RH`, run as
    root, gave its target to cam: /etc/passwd, or the unit file in
    /etc/systemd/system. -R alone changes each link inside as a link. The slash
    after "${DATA:?}" follows a data directory that is a link, and ${DATA:?}
    stops the line when DATA is unset or empty, so it never reads
    `chown -R cam:cam /`."""
    text = DEPLOYMENT.read_text()
    bullet = _between(text, "- **Upgrade:**", "\n- **Verify a host:**")
    steps = _commands(_shell(bullet))
    assert [s for s in steps if s.startswith("sudo chown ")] == [
        'sudo chown -R cam:cam "${DATA:?}"/'], steps
    # a bare "$DATA"/ never appears: the only slash after DATA is behind the guard
    assert re.findall(r'\$\{?DATA\b[^\s"/]*"?/', text) == ['${DATA:?}"/'], bullet
    prose = _prose(bullet)
    assert "The chown gives them all to cam." in prose, prose
    assert ("With -R alone it changes a link inside the data directory, never what it points "
            "to, and ${DATA:?} stops the line if DATA is unset or empty.") in prose, prose
    assert "and the chown follow" not in prose, prose


def _chowns(text: str) -> list[str]:
    """Each chown in a text, with what is given to it on its line."""
    return re.findall(r"\bchown\b[^\n`;&|]*", text)


def _follows_links(chown: str) -> bool:
    """Whether a chown's options make it act on what links point to."""
    for option in chown.split()[1:]:
        if option.startswith("--"):
            if len(option) > 2 and "--dereference".startswith(option):
                return True
        elif option.startswith("-") and {"H", "L"} & set(option[1:]):
            return True
    return False


def test_no_chown_in_the_install_docs_follows_the_links_inside_what_it_is_given():
    """-H or -L makes `chown -R` act on what each link inside points to, and
    --dereference asks for that too. The chowns in these docs run as root over
    trees that `cam` writes."""
    found = {where: _chowns(path.read_text()) for where, path in (
        ("DEPLOYMENT.md", DEPLOYMENT), ("the unit", UNIT), ("OFFLINE_INSTALL.md", OFFLINE))}
    assert all(found.values()), found
    assert [(where, chown) for where, chowns in found.items() for chown in chowns
            if _follows_links(chown)] == [], found


def test_the_upgrade_note_says_what_follows_a_check_that_prints():
    """The note's second line stops the service, so "stop there and move
    nothing" left it stopped, with no word of what next. Started again, it runs
    on the data directory as it is, and .data-dev keeps the older data."""
    bullet = _between(DEPLOYMENT.read_text(), "- **Upgrade:**", "\n- **Verify a host:**")
    steps = _commands(_shell(bullet))
    check = 'sudo find -H "$DATA" -mindepth 1 -maxdepth 1 -not -name lost+found'
    assert steps.index("sudo systemctl stop cam-platform") < steps.index(check), steps
    assert ("If it prints anything, stop there and move nothing: sudo systemctl start "
            "cam-platform then starts the service again on the data directory as it is, and "
            ".data-dev keeps the older data.") in _prose(bullet), bullet


def test_the_offline_install_points_an_older_install_to_the_upgrade_note():
    note = _prose(_between(OFFLINE.read_text(), "An install made before this release", "\n\n"))
    assert "kept its data in /opt/cam/cam-platform/.data-dev" in note, note
    assert "refuses to start until that data is moved" in note, note
    assert "upgrade note" in note and "DEPLOYMENT.md" in note, note


# ------------------------------------------------------ the offline kit
def test_the_offline_kit_is_built_inside_the_clone():
    """`git clone <repo>` makes a folder named after the repository, and
    cam-platform is a folder inside it, so the `cd cam-platform` that followed
    the clone failed: a documented step that did not run."""
    block = _shell(_between(OFFLINE.read_text(), "## 1. On an internet-connected BUILD host",
                            "\n## 2."))
    (clone,) = [s for s in _commands(block) if s.startswith("git clone ")]
    assert re.fullmatch(r"git clone <repo> (\S+) && cd \1/cam-platform", clone), clone
