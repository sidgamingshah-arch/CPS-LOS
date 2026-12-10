"""The test run's data folder is removed when its process exits normally (F5-2).

`tests/conftest.py` makes one folder for each test session with
`tempfile.mkdtemp(prefix="cam-tests-")` and points `CAM_DATA_DIR` at it, so the
services' databases and stored files land there. It was never removed: one
machine held about 12,000 of them, 4.4 GB. It is removed now when the
session's process exits normally, as it does when the tests pass or fail or
Ctrl-C stops them, and no other folder is touched. A process killed by a
signal, such as SIGTERM, still leaves it.

The check runs a short child process that loads the conftest, as pytest does
when a session starts, and uses its folder. The child is given a temp folder of
the test's own, so nothing lands in the shared one."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent

# Loads the conftest, writes into its folder as a service would, and says what
# it saw before it ends.
CHILD = r"""
import json, os, runpy, sys
ns = runpy.run_path(sys.argv[1], run_name="conftest_under_test")
folder = ns["_TMP"]
os.makedirs(os.path.join(folder, "blobs"))
with open(os.path.join(folder, "blobs", "example.bin"), "wb") as f:
    f.write(b"placeholder")
with open(os.path.join(folder, "documents.db"), "wb") as f:
    f.write(b"placeholder")
print(json.dumps({"folder": folder, "exists": os.path.isdir(folder),
                  "data_dir": os.environ.get("CAM_DATA_DIR")}))
"""


def test_the_data_folder_the_conftest_makes_is_gone_once_its_process_ends(tmp_path):
    # a folder another run left behind, with the same prefix: it must stay
    other = tmp_path / "cam-tests-left-by-another-run"
    other.mkdir()
    (other / "keep.txt").write_text("placeholder")
    env = {**os.environ, "TMPDIR": str(tmp_path), "PYTHONPATH": str(ROOT / "src")}
    out = subprocess.run([sys.executable, "-c", CHILD, str(TESTS / "conftest.py")],
                         capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=300)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout.strip().splitlines()[-1])
    folder = Path(seen["folder"])
    # while the child ran, the folder was there, under the temp folder it was
    # given, and the services were pointed at it
    assert seen["exists"]
    assert seen["data_dir"] == str(folder)
    assert folder.parent == tmp_path and folder.name.startswith("cam-tests-")
    # once it ended, the folder and what was written in it are gone
    assert not folder.exists(), sorted(p.name for p in folder.rglob("*"))
    # and the other run's folder is untouched
    assert (other / "keep.txt").read_text() == "placeholder"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cam-tests-left-by-another-run"]
