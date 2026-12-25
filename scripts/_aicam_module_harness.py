#!/usr/bin/env python3
"""
Private AI CAM modules and a re-pointable switch for the model-lane suite (U4 lane f).

  Module(env, label)  boots modules/ai-cam/cps-run.sh on OS-assigned ports (outside 8080-8093, 8101-8110 and 5173)
                      over its own temp data / log / PID paths, with an AICAM_ENV_FILE that does not exist and every
                      inherited CAM_* / ANTHROPIC_* / OPENAI_* / AZURE_* variable stripped first, so the caller's shell
                      can never leak a key or a host into the module. It never touches :8092 or the shared module.
  Switch              a byte-pump TCP forwarder on an OS-assigned port that reads its target per connection, so
                      decision-service (booted once with AICAM_SERVICE_URL = the switch) can be moved between the
                      answer stub and private modules without a restart or a port reuse.

Both are test harness code: nothing here is imported by a service.
"""
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_DIR = os.path.join(ROOT, "modules", "ai-cam")
CPS_RUN = os.path.join(MODULE_DIR, "cps-run.sh")
VENV_PY = os.path.join(MODULE_DIR, ".venv", "bin", "python")
RESERVED = set(range(8080, 8094)) | set(range(8101, 8111)) | {5173}
STRIPPED_PREFIXES = ("CAM_", "ANTHROPIC_", "OPENAI_", "AZURE_")
PORT_VARS = ["CAM_GATEWAY_PORT", "CAM_AUTH_PORT", "CAM_MASTER_CONFIG_PORT", "CAM_DOCUMENT_PORT", "CAM_TAGGING_PORT",
             "CAM_ORCHESTRATION_PORT", "CAM_GENAI_PORT", "CAM_OUTPUT_PORT", "CAM_AUDIT_PORT", "CAM_RULES_PORT",
             "CAM_RETRIEVAL_PORT"]


class ModuleBootError(RuntimeError):
    """A private module could not be booted (a FAIL of the suite, never a skip)."""


def free_port(taken=()):
    for _ in range(200):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            p = s.getsockname()[1]
        if p not in RESERVED and p not in taken:
            return p
    raise RuntimeError("no free port outside the reserved ranges")


def venv_missing():
    """The remedy sentence when the module's venv is absent, else None."""
    if os.path.exists(VENV_PY):
        return None
    return ("modules/ai-cam/.venv is missing: run `modules/ai-cam/cps-run.sh start` once (it creates the venv), "
            "then re-run this suite")


def module_env(extra):
    """The environment a private module boots with: the caller's, less every model / module variable, plus `extra`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(STRIPPED_PREFIXES)}
    env.update(extra or {})
    return env


class Module:
    def __init__(self, env, label):
        self.label = label
        self.tmp = tempfile.mkdtemp(prefix=f"aicam-{label}-")
        taken = set()
        ports = {}
        for var in PORT_VARS:
            ports[var] = free_port(taken)
            taken.add(ports[var])
        self.ports = ports
        own = {var: str(p) for var, p in ports.items()}
        own.update({
            "HELIX_DATA_DIR": os.path.join(self.tmp, "data"),
            "AICAM_DATA_DIR": os.path.join(self.tmp, "data", "aicam"),
            "AICAM_LOG_DIR": os.path.join(self.tmp, "logs"),
            "AICAM_PID_FILE": os.path.join(self.tmp, "cps-aicam.pid"),
            "AICAM_ENV_FILE": os.path.join(self.tmp, "no-such-env-file"),
            "CAM_BIND_HOST": "127.0.0.1",
        })
        own.update(env or {})
        self.env = module_env(own)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.ports['CAM_GATEWAY_PORT']}"

    def _run(self, cmd, timeout):
        return subprocess.run(["bash", CPS_RUN, cmd], env=self.env, cwd=ROOT, capture_output=True, text=True,
                              timeout=timeout)

    def start(self, timeout=420):
        why = venv_missing()
        if why:
            raise ModuleBootError(why)
        try:
            r = self._run("start", timeout)
        except subprocess.TimeoutExpired:
            self.stop()
            raise ModuleBootError(f"module {self.label} did not start within {timeout}s")
        if r.returncode != 0 or self._run("health", 60).returncode != 0:
            log = self.log_tail()
            self.stop()
            raise ModuleBootError(f"module {self.label} did not become healthy (exit {r.returncode}): "
                                  f"{(r.stdout + r.stderr)[-800:]} {log}")
        return self

    def stop(self):
        try:
            self._run("stop", 120)
        except Exception:
            pass

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def listening_ports(self):
        """The TCP ports the module's process tree (the supervisor in AICAM_PID_FILE and its descendants) listens
        on, read from /proc. Raises OSError when /proc cannot be read (a FAIL of the suite, never a skip)."""
        with open(self.env["AICAM_PID_FILE"], encoding="ascii") as f:
            root = int(f.read().strip())
        children = {}
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/stat", encoding="ascii", errors="replace") as f:
                    stat = f.read()
            except OSError:
                continue  # the process exited meanwhile
            ppid = int(stat[stat.rindex(")") + 2:].split()[1])
            children.setdefault(ppid, []).append(int(name))
        tree, todo = set(), [root]
        while todo:
            pid = todo.pop()
            if pid not in tree:
                tree.add(pid)
                todo.extend(children.get(pid, []))
        inodes = set()
        for pid in tree:
            fd_dir = f"/proc/{pid}/fd"
            try:
                fds = os.listdir(fd_dir)
            except FileNotFoundError:
                continue  # the process exited meanwhile
            for fd in fds:
                try:
                    link = os.readlink(os.path.join(fd_dir, fd))
                except OSError:
                    continue
                if link.startswith("socket:["):
                    inodes.add(link[8:-1])
        ports = set()
        for table in ("/proc/net/tcp", "/proc/net/tcp6"):
            if table.endswith("6") and not os.path.exists(table):
                continue  # a kernel with no IPv6 has no tcp6 table (tcp itself must be readable)
            with open(table, encoding="ascii") as f:
                for line in f.readlines()[1:]:
                    cols = line.split()
                    if len(cols) > 9 and cols[3] == "0A" and cols[9] in inodes:
                        ports.add(int(cols[1].rsplit(":", 1)[1], 16))
        return ports, tree

    def log_tail(self, name="cps-aicam.log", n=1500):
        p = os.path.join(self.env["AICAM_LOG_DIR"], name)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read()[-n:]
        except OSError:
            return ""

    def logs(self):
        """Every log the module wrote, concatenated (the suite greps them for a refused host)."""
        out = []
        d = self.env["AICAM_LOG_DIR"]
        for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            try:
                with open(os.path.join(d, name), encoding="utf-8", errors="replace") as f:
                    out.append(f.read())
            except OSError:
                pass
        return "\n".join(out)


class Switch:
    """A TCP forwarder whose target is read per connection (set with `point(host, port)`)."""

    def __init__(self):
        self.port = free_port()
        self.target = None
        self.lock = threading.Lock()
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", self.port))
        self.srv.listen(64)
        self.stopped = False
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def point(self, host, port):
        with self.lock:
            self.target = (host, int(port))

    def point_url(self, url):
        rest = url.split("://", 1)[1].split("/", 1)[0]
        host, port = rest.rsplit(":", 1)
        self.point(host, port)

    def _accept(self):
        while not self.stopped:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        with self.lock:
            t = self.target
        if t is None:
            c.close()
            return
        try:
            u = socket.create_connection(t, timeout=10)
        except OSError:
            c.close()
            return
        u.settimeout(None)

        def pump(a, b):
            try:
                while True:
                    d = a.recv(65536)
                    if not d:
                        break
                    b.sendall(d)
            except OSError:
                pass
            finally:
                for s in (a, b):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        threading.Thread(target=pump, args=(c, u), daemon=True).start()
        threading.Thread(target=pump, args=(u, c), daemon=True).start()

    def stop(self):
        self.stopped = True
        try:
            self.srv.close()
        except OSError:
            pass


def get_json(url, actor="analyst.user", timeout=30):
    """A GET on a private module's gateway, as the embedded-mode CPS caller does (X-Actor)."""
    import json
    req = urllib.request.Request(url, method="GET")
    if actor:
        req.add_header("X-Actor", actor)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, body
    except Exception as e:  # noqa: BLE001 — an unreachable module is a status, never a raise
        return 0, str(e)


def wait(pred, timeout, step=1.0):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()
