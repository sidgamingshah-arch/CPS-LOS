"""Run the full CAM platform locally: gateway (APIM stand-in) + 10 services.

    python scripts/run_stack.py            # start, wait healthy, block until Ctrl-C
    from run_stack import Stack            # or embed (used by e2e_demo.py)

Ports (the CPS copy): the gateway on 8092 — CPS's own gateway holds 8080 and its
services 8081-8089 — and the services on 8101-8110. Each one moves by
environment (CAM_GATEWAY_PORT, CAM_AUTH_PORT, ... CAM_RETRIEVAL_PORT; see
SERVICE_TABLE), and every service is handed the gateway and routes that were
actually started. CAM_BIND_HOST (default 127.0.0.1) is the interface they bind.

SQLite + local blob storage under .data-dev/, unless --data-dir or CAM_DATA_DIR
names another directory (a relative one is under cam-platform/, where the services
run) — production topology (PostgreSQL, object store, real APIM) is described in
docker-compose.yml and docs/.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

import httpx

ROOT = Path(__file__).resolve().parent.parent
# What the command line exits with when it refuses its data directory: sysexits.h's
# EX_CONFIG, a configuration error. The systemd unit does not restart on it
# (RestartPreventExitStatus=78), so the refusal is read once in the journal rather
# than repeated every five seconds.
EX_CONFIG = 78


def frontend_bundle_state() -> tuple[str, str]:
    """Whether the SPA the gateway will serve matches the SPA in this checkout.

    `frontend/dist` is gitignored and `run_stack` never built it, so the gateway
    served whatever bundle happened to be on the machine. Pull a branch with a
    changed screen, restart the stack, and the OLD screen came back with nothing
    said anywhere — the UI change looked unimplemented when it was simply not
    built. That is a silent wrong answer to "did my change ship", so it is
    detected and reported rather than left to be discovered.

    Returns (state, detail) where state is "missing", "stale" or "current".
    """
    dist = ROOT / "frontend" / "dist"
    index = dist / "index.html"
    if not index.is_file():
        return "missing", "frontend/dist does not exist"
    src = ROOT / "frontend" / "src"
    if not src.is_dir():
        return "current", ""
    built = index.stat().st_mtime
    newer = [p for p in src.rglob("*")
             if p.is_file() and p.stat().st_mtime > built]
    if newer:
        latest = max(newer, key=lambda p: p.stat().st_mtime)
        return "stale", (f"{len(newer)} source file(s) changed since the bundle was "
                         f"built — most recently {latest.relative_to(ROOT)}")
    return "current", ""


def report_frontend_bundle() -> None:
    """Say, before anyone opens a browser, whether the served UI is the built UI."""
    state, detail = frontend_bundle_state()
    if state == "current":
        return
    if state == "missing":
        what = ("no SPA bundle has been built, so the gateway serves the API only "
                f"and http://localhost:{GATEWAY_PORT} will not load an interface")
    else:
        what = (f"the SPA bundle is STALE: {detail}. The browser will show the "
                f"PREVIOUSLY BUILT interface, not this checkout's")
    print(f"! {what}.\n"
          f"  Build it first:  cd frontend && npm install && npm run build")


def retrieval_contact_notice(environ) -> str | None:
    """What to tell the operator when the retrieval service has no contact.

    Every request the retrieval service sends names its operator in the
    User-Agent, and without one it sends nothing at all: every lookup falls back
    to an analyst. No contact is supplied for them — one copied from an example
    names somebody else — so the person starting the stack is told to set their
    own, here, rather than reading it in each lookup's fallback reason."""
    if (environ.get("CAM_RETRIEVAL_CONTACT") or "").strip():
        return None
    return ("CAM_RETRIEVAL_CONTACT is not set, so public-document retrieval sends no "
            "request: every lookup falls back to an analyst. Set it to the operator's own "
            "mailbox or URL (it is sent in the User-Agent; SEC EDGAR requires it).")


def report_retrieval_contact() -> None:
    notice = retrieval_contact_notice(os.environ)
    if notice:
        print(f"! {notice}")


def _venv_python() -> str:
    """The project venv's interpreter, cross-platform (Windows: .venv\\Scripts,
    POSIX: .venv/bin). Falls back to the current interpreter when there is no
    venv (e.g. already running inside it)."""
    candidate = (ROOT / ".venv" / "Scripts" / "python.exe" if os.name == "nt"
                 else ROOT / ".venv" / "bin" / "python")
    return str(candidate) if candidate.exists() else sys.executable


PYTHON = _venv_python()

# name, ASGI app, the variable that moves its port, its default port, and the
# gateway route variable that must point at it (cam.gateway.main.routes).
SERVICE_TABLE = [
    ("gateway", "cam.gateway.main:app", "CAM_GATEWAY_PORT", 8092, None),
    ("auth", "cam.services.auth.main:app", "CAM_AUTH_PORT", 8101, "CAM_ROUTE_AUTH"),
    ("master-config", "cam.services.master_config.main:app", "CAM_MASTER_CONFIG_PORT", 8102,
     "CAM_ROUTE_MASTERS"),
    ("document", "cam.services.document.main:app", "CAM_DOCUMENT_PORT", 8103,
     "CAM_ROUTE_DOCUMENT"),
    ("tagging", "cam.services.tagging.main:app", "CAM_TAGGING_PORT", 8104, "CAM_ROUTE_TAGGING"),
    ("orchestration", "cam.services.orchestration.main:app", "CAM_ORCHESTRATION_PORT", 8105,
     "CAM_ROUTE_ORCHESTRATION"),
    ("genai", "cam.services.genai.main:app", "CAM_GENAI_PORT", 8106, "CAM_ROUTE_GENAI"),
    ("output", "cam.services.output.main:app", "CAM_OUTPUT_PORT", 8107, "CAM_ROUTE_OUTPUT"),
    ("audit", "cam.services.audit.main:app", "CAM_AUDIT_PORT", 8108, "CAM_ROUTE_AUDIT"),
    ("rules", "cam.services.rules.main:app", "CAM_RULES_PORT", 8109, "CAM_ROUTE_RULES"),
    ("retrieval", "cam.services.retrieval.main:app", "CAM_RETRIEVAL_PORT", 8110,
     "CAM_ROUTE_RETRIEVAL"),
]

# Ports the CPS stack itself listens on: its gateway (8080), its services
# (8081-8089) and its Vite dev server (5173). Refused in CPS embedded mode.
CPS_RESERVED_PORTS = frozenset(range(8080, 8090)) | {5173}


def _cps_embedded(environ) -> bool:
    return (environ.get("CPS_EMBEDDED") or "").strip().lower() in {"1", "true", "yes", "on"}


def resolve_ports(environ) -> tuple[list[tuple[str, str, int]], list[str]]:
    """Each service's (name, app, port) from the environment, and what is wrong
    with the ports asked for: a value that is not a port, one port asked of two
    services, or, in CPS embedded mode, a port the CPS stack holds. A bad value
    leaves that service on its default and is reported, so the refusal names
    every offender at once."""
    services, problems, seen = [], [], {}
    embedded = _cps_embedded(environ)
    for name, module, env, default, _route in SERVICE_TABLE:
        raw = (environ.get(env) or "").strip()
        port = default
        if raw:
            if raw.isdigit() and 1 <= int(raw) <= 65535:
                port = int(raw)
            else:
                problems.append(f"{env}={raw!r} is not a port (1 to 65535)")
        if port in seen:
            problems.append(f"{env}={port} is also {seen[port]}'s port")
        seen.setdefault(port, name)
        if embedded and port in CPS_RESERVED_PORTS:
            problems.append(f"{name} on {port}: in CPS embedded mode 8080-8089 and 5173 "
                            "belong to the CPS stack")
        services.append((name, module, port))
    return services, problems


SERVICES, PORT_PROBLEMS = resolve_ports(os.environ)
GATEWAY_PORT = SERVICES[0][2]
BIND_HOST = (os.environ.get("CAM_BIND_HOST") or "127.0.0.1").strip()
# Where this process and the services reach each other: loopback, unless the
# services were bound to one particular address.
CONNECT_HOST = BIND_HOST if BIND_HOST not in ("0.0.0.0", "::", "localhost") else "127.0.0.1"


def gateway_url() -> str:
    return f"http://{CONNECT_HOST}:{GATEWAY_PORT}"


def routing_environment() -> dict[str, str]:
    """The gateway and route variables every service is handed, so a moved port
    moves with them. Anything the operator set explicitly is kept as set."""
    env = {"CAM_GATEWAY_URL": gateway_url(), "CAM_APP_BASE_URL": gateway_url()}
    for (_name, _module, _env, _default, route), (_n, _m, port) in zip(SERVICE_TABLE, SERVICES):
        if route:
            env[route] = f"http://{CONNECT_HOST}:{port}"
    return {k: v for k, v in env.items() if not os.environ.get(k)}


class UnusablePorts(RuntimeError):
    """Refusal to start on ports the stack cannot use."""


class UnusableDataDirectory(RuntimeError):
    """Refusal to start on a data directory the services cannot use: one that
    would leave this install's data unread, or one that cannot be made."""


def holds_data(directory: Path, *, unreadable: bool = True) -> bool:
    """Whether `directory` holds data: a file anywhere below it outside its own
    `logs/` folder, where the services' logs are kept. The search ends at the
    first one. A folder alone is not data, and a directory that does not exist
    holds none.

    A folder that cannot be read counts as data only when `unreadable` is true.
    .data-dev is read that way, failing closed: a folder there that cannot be
    read may hold the install's data, and the stack does not start elsewhere
    while it might. The directory the services are about to use is read with
    `unreadable=False`, so it holds data only when a file is actually seen in
    it: a volume mounted there brings a lost+found that only root can read, and
    taken for data it would start the platform on the empty volume, with every
    database and upload left in .data-dev. Read that way, an entry whose type
    cannot be read is passed over on its own, so a file listed after it in the
    same folder is still seen."""
    top = os.fspath(directory)
    pending = [top]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if folder == top and entry.name == "logs" and entry.is_dir():
                            continue
                        if not entry.is_dir(follow_symlinks=False):
                            return True
                    except OSError:
                        if unreadable:
                            raise
                        # this entry alone goes unseen: the rest of its folder is read
                        continue
                    pending.append(entry.path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            if unreadable:
                return True
    return False


def _cannot_make(directory: str, error: OSError) -> str:
    """The one line a data directory that cannot be made or written to is refused
    with. The error is named in its code's own words, never by its message.

    systemd makes a folder under /var/lib for the service's user when the unit's
    StateDirectory= names it by its path below /var/lib, so the line names the
    value this directory needs; one elsewhere is made by hand. The new unit
    names cam, so for any other folder the line says to set it there too."""
    why = os.strerror(error.errno).lower() if error.errno else type(error).__name__
    refused = (f"refusing to start: the data directory {directory} cannot be made or "
               f"written to ({why}).")
    var_lib, state = PurePosixPath("/var/lib"), PurePosixPath(os.path.normpath(directory))
    if state != var_lib and state.is_relative_to(var_lib):
        name = state.relative_to(var_lib)
        # copied in as it is, the new unit's StateDirectory=cam makes /var/lib/cam
        set_it = "" if str(name) == "cam" else f", set its StateDirectory= to {name},"
        return (f"{refused} Under systemd the unit must carry "
                f"StateDirectory={name}, which makes {state} for the "
                f"service's user, and a unit installed before this release has no "
                f"StateDirectory= at all: copy the new unit to /etc/systemd/system{set_it} "
                f"and run systemctl daemon-reload.")
    return (f"{refused} A data directory outside /var/lib must be created first, owned "
            f"by the user the service runs as.")


class Stack:
    def __init__(self, data_dir: str | None = None, log_dir: str | None = None,
                 dev: bool = False, log_prefix: str = ""):
        # Where the services keep their files: uploaded documents and their text
        # (unless Azure Blob Storage holds them), the industry library, the
        # repository drop directory, each service's log, and a SQLite database per
        # service when CAM_DB_URL is left out. `--data-dir`, else CAM_DATA_DIR from
        # this process's own environment, else .data-dev; a relative one is under
        # ROOT, where the services, which run there, have always read it. It is
        # resolved once, here, so the logs and every child are given one path from
        # any working directory. The shipped systemd unit passes no `--data-dir`
        # and sets CAM_DATA_DIR in its env file. This used to fall straight back to
        # .data-dev and then overwrite CAM_DATA_DIR in every child, so a
        # deployment's data landed in the install directory, which an upgrade
        # replaces.
        chosen = Path(data_dir or os.environ.get("CAM_DATA_DIR") or ROOT / ".data-dev")
        self.data_dir = str(chosen if chosen.is_absolute() else ROOT / chosen)
        # only a directory the environment names is checked against the data
        # .data-dev may still hold; one given on the command line is used as given
        self._from_environment = not data_dir and bool(os.environ.get("CAM_DATA_DIR"))
        self.log_dir = Path(log_dir or (Path(self.data_dir) / "logs"))
        # each service logs to <log_dir>/<log_prefix><name>.log
        self.log_prefix = log_prefix
        # DEVELOPER MODE IS OPT-IN, and that is the whole point. This script used to
        # default CAM_DEV_MODE=1, and the shipped systemd unit and Windows task both
        # run this script — so the documented production install turned the switch ON
        # and shipped seven accounts on a published password, including it_admin.
        # Callers that ARE a development context (`launch.py`, `make stack`,
        # `e2e_demo.py`) pass dev=True or `--dev`; a service manager does not.
        self.dev = dev
        self.procs: list[subprocess.Popen] = []

    def start(self, wait: bool = True) -> None:
        if PORT_PROBLEMS:
            raise UnusablePorts("refusing to start: " + "; ".join(PORT_PROBLEMS) + ".")
        # nothing is made or started until the data is known to be where the
        # services will look for it
        self._keep_the_data_where_it_is()
        logs = self._open_logs()
        # Dev mode lets the services accept the built-in signing key (they refuse to
        # start on it otherwise) and lets the auth adapter seed its walkthrough
        # accounts. Only set when the CALLER says it is a development context; an
        # explicit CAM_DEV_MODE in the environment still wins either way.
        env = {**os.environ, **routing_environment(), "CAM_DATA_DIR": self.data_dir,
               "PYTHONUNBUFFERED": "1",
               "CAM_LOG_LEVEL": os.environ.get("CAM_LOG_LEVEL", "info")}
        if self.dev and "CAM_DEV_MODE" not in os.environ:
            env["CAM_DEV_MODE"] = "1"
        for (name, module, port), log in zip(SERVICES, logs):
            args = [PYTHON, "-m", "uvicorn", module, "--port", str(port),
                    "--host", BIND_HOST, "--log-level", "warning"]
            if name == "gateway" and _cps_embedded(os.environ):
                # The gateway trusts X-Actor from listed client addresses only
                # (CAM_CPS_TRUSTED_CLIENTS), so the client it sees must be the
                # real peer: uvicorn would otherwise replace it with the
                # X-Forwarded-For value CPS's gateway forwards from the browser.
                args.append("--no-proxy-headers")
            self.procs.append(subprocess.Popen(
                args, cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT))
        if wait:
            self.wait_healthy()

    def _keep_the_data_where_it_is(self) -> None:
        """Refuse the directory CAM_DATA_DIR names while it holds no data and this
        install's .data-dev does.

        Before this release every service was given .data-dev, whatever
        CAM_DATA_DIR said, so an install made before it keeps its data there while
        its env file names another directory: /var/lib/cam, which the old unit
        never made and the new one makes empty. Started there, the platform would
        come up empty, with every database and upload left unread. So the data is
        used where it is until it is moved, and the refusal says how.

        A new install copied from a tree the platform was tried out in brings that
        trial's .data-dev with it, which cannot be told from an install's own data.
        Moved in, its users would keep the env file's first admin from being made,
        so the refusal also says what a new install does: remove it."""
        if not self._from_environment:
            return
        chosen, old = self.data_dir, str(ROOT / ".data-dev")
        if os.path.realpath(chosen) == os.path.realpath(old) or not holds_data(Path(old)):
            return
        # only a file seen there is data, whatever else in it cannot be read
        if holds_data(Path(chosen), unreadable=False):
            print(f"! {old} also holds data, and is not used: the services keep their "
                  f"data in {chosen}, which CAM_DATA_DIR names.")
            return
        raise UnusableDataDirectory(
            f"refusing to start: the data directory CAM_DATA_DIR names, {chosen}, holds "
            f"no data, but {old} does. If this install was made before this release, "
            f"{old} is where it kept its data, whatever CAM_DATA_DIR said: move "
            f"everything in it into {chosen}, hidden files included, owned by the user "
            f"the service runs as, then start the service again. The upgrade note in "
            f"docs/DEPLOYMENT.md gives the commands. If this is a new install, {old} "
            f"came with the copy, and holds data from trying the platform out, not this "
            f"install's: remove it and start the service again. The platform then starts "
            f"with no users, and makes its first admin as a new install does.")

    def _open_logs(self) -> list:
        """Each service's log, opened before any service starts, so a data
        directory that cannot be made or written to is refused in one plain line
        with nothing started."""
        logs = []
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            for name, _, _ in SERVICES:
                logs.append(open(self.log_dir / f"{self.log_prefix}{name}.log", "w"))
        except OSError as error:
            for log in logs:
                log.close()
            raise UnusableDataDirectory(_cannot_make(self.data_dir, error)) from None
        return logs

    def wait_healthy(self, timeout: float | None = None) -> None:
        # generous default (env-overridable) so a cold first start on a slow/AV-scanned
        # Windows box isn't torn down prematurely by the inner gate
        if timeout is None:
            timeout = float(os.environ.get("CAM_STACK_HEALTH_TIMEOUT", "120"))
        deadline = time.monotonic() + timeout
        with httpx.Client(timeout=2.0) as client:
            for name, _, port in SERVICES:
                while True:
                    try:
                        if client.get(f"http://{CONNECT_HOST}:{port}/healthz").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    if time.monotonic() > deadline:
                        self.stop()
                        raise RuntimeError(f"service '{name}' failed to become healthy "
                                           f"(see {self.log_dir}/{self.log_prefix}{name}.log)")
                    time.sleep(0.3)
        print(f"stack healthy: {len(SERVICES)} services up, gateway on :{GATEWAY_PORT}")

    def stop(self) -> None:
        for proc in self.procs:
            proc.terminate()
        for proc in self.procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.procs = []

    def __enter__(self) -> "Stack":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


if __name__ == "__main__":
    import argparse
    import signal

    parser = argparse.ArgumentParser(description="Run the CAM platform locally.")
    parser.add_argument(
        "--dev", action="store_true",
        help="developer mode: accept the built-in signing key and seed the "
             "walkthrough accounts. Required for a local stack with no "
             "CAM_JWT_SECRET set; never pass it in a deployment.")
    parser.add_argument("--data-dir", default=None,
                        help="where the services keep their databases and blobs "
                             "(default: CAM_DATA_DIR, else .data-dev; a relative one "
                             "is under cam-platform/)")
    parser.add_argument("--log-dir", default=None,
                        help="where each service's log goes (default: <data-dir>/logs)")
    parser.add_argument("--log-prefix", default="",
                        help="prefix for each service's log file name, e.g. cps-aicam-")
    args = parser.parse_args()

    stack = Stack(data_dir=args.data_dir, dev=args.dev, log_dir=args.log_dir,
                  log_prefix=args.log_prefix)
    if args.dev:
        print("• developer mode: built-in signing key accepted, walkthrough "
              "accounts seeded — never use this for a deployment")
    _stopping = {"flag": False}

    def _graceful(signum, _frame):
        # SIGTERM (systemd/service stop) and SIGINT both tear the stack down cleanly
        _stopping["flag"] = True

    signal.signal(signal.SIGTERM, _graceful)
    report_frontend_bundle()
    report_retrieval_contact()
    try:
        stack.start()
    except (UnusableDataDirectory, UnusablePorts) as refusal:
        # one plain line, never a traceback, and a status the unit does not
        # restart on: what it names needs the operator, not another try
        print(refusal, file=sys.stderr)
        sys.exit(EX_CONFIG)
    print(f"CAM platform running — gateway {gateway_url()} · Ctrl-C to stop")
    try:
        while not _stopping["flag"]:  # cross-platform block (signal.pause is POSIX-only)
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stack.stop()
        sys.exit(0)
