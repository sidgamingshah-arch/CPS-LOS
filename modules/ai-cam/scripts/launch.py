"""One-click local launcher for the CAM platform — cross-platform.

    Windows: double-click ``start-windows.bat``   (calls this script)
    Linux/macOS: run ``./start-linux.sh``          (calls this script)
    Direct:  python scripts/launch.py

What it does, idempotently (fast on subsequent runs thanks to marker files):
  1. create a virtualenv in ``.venv`` and ``pip install -e .`` (first run only)
  2. build the web UI (``npm install`` + ``npm run build``) if Node is available
     and no build exists yet — the gateway then serves the SPA on :8092
  3. start the whole stack (gateway + 10 services) via ``scripts/run_stack.py --dev``
  4. seed demo data (templates, KPIs, a sample case) on the very first run
  5. open the browser to http://localhost:8092 and stay up until Ctrl-C / window close

Only the Python standard library is used here, so it runs under whatever
interpreter launched it; all real work is delegated to the project venv.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
DATA_DIR = ROOT / ".data-dev"
# The CPS copy's ports (scripts/run_stack.py SERVICE_TABLE): the gateway on 8092,
# since CPS's own gateway holds 8080. Read from the same variables run_stack reads;
# this script is standard-library only, so it cannot import run_stack itself.
_PORT_ENV = [("CAM_GATEWAY_PORT", 8092), ("CAM_AUTH_PORT", 8101),
             ("CAM_MASTER_CONFIG_PORT", 8102), ("CAM_DOCUMENT_PORT", 8103),
             ("CAM_TAGGING_PORT", 8104), ("CAM_ORCHESTRATION_PORT", 8105),
             ("CAM_GENAI_PORT", 8106), ("CAM_OUTPUT_PORT", 8107), ("CAM_AUDIT_PORT", 8108),
             ("CAM_RULES_PORT", 8109), ("CAM_RETRIEVAL_PORT", 8110)]
_PORTS = [int(os.environ.get(env) or default) for env, default in _PORT_ENV]
GATEWAY = f"http://localhost:{_PORTS[0]}"
IS_WINDOWS = os.name == "nt"
# every service must answer /healthz before we seed (the gateway comes up before
# its backends, so polling only the gateway would seed against a half-ready stack)
# Every port run_stack.py starts. 8109 (rules) was missing, so the launcher seeded
# while the rules service was still coming up — and `rules_client` is fail-open, so
# the first sections were composed in-process without a word about it.
# 8110 (retrieval) likewise: the browser opens once these all answer, and a case
# page opened before retrieval is up meets a gateway 502 on its document lookup.
SERVICE_PORTS = list(_PORTS)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def _run(cmd: list[str], **kw) -> None:
    print(f"  $ {' '.join(cmd)}")
    subprocess.check_call(cmd, cwd=str(ROOT), **kw)


def _which(name: str) -> str | None:
    from shutil import which
    # npm on Windows is npm.cmd
    return which(name) or (which(name + ".cmd") if IS_WINDOWS else None)


def ensure_venv() -> Path:
    py = venv_python()
    if not py.exists():
        print("• creating virtualenv (.venv) …")
        _run([sys.executable, "-m", "venv", str(VENV)])
    marker = VENV / ".cam-installed"
    if not marker.exists():
        print("• installing the platform into the venv (first run, ~1 min) …")
        _run([str(py), "-m", "pip", "install", "--quiet", "--upgrade", "pip"])
        _run([str(py), "-m", "pip", "install", "--quiet", "-e", "."])
        marker.write_text("ok\n", encoding="utf-8")
    return py


def build_frontend() -> None:
    dist = ROOT / "frontend" / "dist" / "index.html"
    if dist.is_file():
        return  # already built — the gateway will serve it
    npm = _which("npm")
    if not npm:
        print("• Node.js/npm not found — starting API only (the web UI won't load).\n"
              "  Install Node 18+ from https://nodejs.org and re-run to get the UI.")
        return
    fe = ROOT / "frontend"
    if not (fe / "node_modules").is_dir():
        print("• installing web UI dependencies (first run) …")
        _run([npm, "install"], cwd=str(fe))
    print("• building the web UI …")
    _run([npm, "run", "build"], cwd=str(fe))


def _port_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def wait_healthy(timeout: float = 150.0) -> bool:
    """Return True once every service (not just the gateway) answers /healthz."""
    deadline = time.monotonic() + timeout
    pending = list(SERVICE_PORTS)
    while time.monotonic() < deadline:
        pending = [p for p in pending if not _port_healthy(p)]
        if not pending:
            return True
        time.sleep(0.5)
    return False


def seed_first_run(py: Path) -> None:
    """Leave one drafted CAM behind to look at.

    The bank's FORMAT is no longer seeded here. The master-config service installs
    the configuration the product ships with — the code lists, the document list,
    the industry taxonomy, the 26-section CREDIT APPLICATION - FULL REVIEW and its
    prompts — on its own first start, in every mode (ADR-0023). It used to be this
    launcher's job, which meant the format existed only for someone who ran the
    launcher: a developer starting run_stack.py directly, or a real deployment, got
    a platform with nothing published and four empty dropdowns.

    What is left here is a DEMONSTRATION: a showcase transaction with its memo
    already drafted, so the workspace, the assistant, versions and export are all
    reachable on first load. That is a fixture, and this is the only place it
    belongs.

    ``seed_demo.py`` remains the acceptance harness's fixture (``e2e_demo.py``) and
    is deliberately not run here: it publishes an 8-section demonstrator template
    that shares not one section code with the bank's format, so a first launch used
    to show a document the product does not produce.
    """
    marker = DATA_DIR / ".seeded"
    if marker.exists():
        return
    # Best-effort: a failure here leaves a perfectly usable platform — the product's
    # own configuration is already installed — so it must not stop the launch, and
    # it must not be recorded as done either. Writing the marker unconditionally
    # meant a half-seeded showcase was never retried, and every later start skipped
    # straight past it.
    print("• drafting one showcase transaction (illustrative data) …")
    try:
        _run([str(py), str(ROOT / "scripts" / "seed_showcase.py")])
    except subprocess.CalledProcessError:
        print("  (showcase did not complete — the platform is usable; run "
              "scripts/seed_showcase.py again to retry)")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    marker.write_text("ok\n", encoding="utf-8")


def main() -> int:
    # legacy Windows consoles default to a non-UTF-8 code page; make our glyphs safe
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("CAM Studio - local launcher\n" + "-" * 30)
    py = ensure_venv()
    build_frontend()

    print("• starting services …")
    # `launch.py` is the DEVELOPER one-click: it seeds the walkthrough accounts and
    # runs on the built-in signing key, so it asks for dev mode explicitly. A service
    # manager runs run_stack.py without it and gets neither. It names the data
    # directory too, so the stack keeps its data where the first-run marker and the
    # log hint below look, whatever CAM_DATA_DIR the environment holds.
    stack = subprocess.Popen([str(py), str(ROOT / "scripts" / "run_stack.py"), "--dev",
                              "--data-dir", str(DATA_DIR)],
                             cwd=str(ROOT))
    try:
        if not wait_healthy():
            print("!! services did not become healthy in time — see .data-dev/logs/*.log")
            stack.terminate()
            return 1
        seed_first_run(py)
        print(f"\n✔ CAM Studio is running at {GATEWAY}")
        print("  Log in as analyst1 / Demo#2026 (or admin1 / Demo#2026). Ctrl-C to stop.\n")
        try:
            webbrowser.open(GATEWAY)
        except Exception:
            pass
        stack.wait()
    except KeyboardInterrupt:
        print("\n• stopping …")
    finally:
        if stack.poll() is None:
            stack.terminate()
            try:
                stack.wait(timeout=10)
            except subprocess.TimeoutExpired:
                stack.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
