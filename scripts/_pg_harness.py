#!/usr/bin/env python3
"""
A PRIVATE PostgreSQL 16 cluster for the G1 suites (scripts/e2e_postgres_profile.py).

initdb's a throwaway cluster in a temp dir, starts it on an OS-assigned port bound to 127.0.0.1 only (its Unix socket
in the same temp dir), creates the platform database with the C collation (byte-order string sorting, as SQLite
sorts) and tears everything down on stop(). It never touches a system PostgreSQL, a shared stack or a fixed port.

initdb refuses to run as root; when this process is root the binaries run as the unprivileged `postgres` user (or
the user named by HELIX_PG_RUN_AS) through runuser, and the temp dir is handed to that user.

Importing this module starts nothing.
"""
import glob
import os
import pwd
import shutil
import socket
import subprocess
import tempfile
import time

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))


def find_bin():
    """The directory holding initdb / pg_ctl / psql for PostgreSQL 16 (or newer), else None."""
    cands = []
    if os.environ.get("HELIX_PG_BIN"):
        # An explicit directory is the ONLY one consulted (HELIX_PG_BIN=/nonexistent exercises the skip path).
        d = os.environ["HELIX_PG_BIN"]
        ok = os.path.exists(os.path.join(d, "initdb")) and os.path.exists(os.path.join(d, "pg_ctl"))
        return d if ok else None
    cands += sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
    cands += ["/usr/local/pgsql/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
    for d in cands:
        if os.path.exists(os.path.join(d, "initdb")) and os.path.exists(os.path.join(d, "pg_ctl")):
            return d
    return None


def free_port():
    for _ in range(50):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            p = s.getsockname()[1]
        if p not in RESERVED:
            return p
    raise RuntimeError("no free port")


class PgCluster:
    def __init__(self, label="g1", database="helix", user="helix"):
        self.bin = find_bin()
        if self.bin is None:
            raise RuntimeError("no PostgreSQL binaries found")
        self.label = label
        self.database = database
        self.user = user
        self.port = None
        self.dir = None
        self.run_as = None
        if os.geteuid() == 0:
            name = os.environ.get("HELIX_PG_RUN_AS", "postgres")
            try:
                pwd.getpwnam(name)
            except KeyError:
                raise RuntimeError(f"running as root and there is no '{name}' user to run PostgreSQL as "
                                   "(set HELIX_PG_RUN_AS)")
            self.run_as = name

    # ------------------------------------------------------------ process helpers

    def _cmd(self, args):
        exe = [os.path.join(self.bin, args[0])] + list(args[1:])
        if self.run_as:
            return ["runuser", "-u", self.run_as, "--"] + exe
        return exe

    def run(self, *args, check=True, timeout=120):
        return subprocess.run(self._cmd(args), check=check, timeout=timeout, capture_output=True, text=True)

    @property
    def data(self):
        return os.path.join(self.dir, "data")

    @property
    def jdbc_url(self):
        return f"jdbc:postgresql://127.0.0.1:{self.port}/{self.database}"

    def start(self, extra_conf=""):
        self.dir = tempfile.mkdtemp(prefix=f"helix-pg-{self.label}-")
        if self.run_as:
            pw = pwd.getpwnam(self.run_as)
            os.chown(self.dir, pw.pw_uid, pw.pw_gid)
        self.run("initdb", "-D", self.data, "-U", self.user, "--auth=trust", "--locale=C", "--encoding=UTF8")
        self.port = free_port()
        conf = os.path.join(self.data, "postgresql.conf")
        # Settings of the production profile that matter to behaviour (docs/DEPLOYMENT-HA-DR.md §4), plus
        # enough connections for every service's pool at the governed default and a second instance.
        extra = ("\n# helix G1 private test cluster\nlisten_addresses = '127.0.0.1'\nmax_connections = 300\n"
                 "shared_buffers = 64MB\nfsync = off\nsynchronous_commit = off\nfull_page_writes = off\n"
                 "wal_level = replica\nmax_wal_senders = 4\n")
        self._append(conf, extra + extra_conf)
        self.run("pg_ctl", "-D", self.data, "-l", os.path.join(self.dir, "postgres.log"), "-w", "-t", "60",
                 "-o", f"-p {self.port} -k {self.dir}", "start")
        self.psql("postgres", f"CREATE DATABASE {self.database} TEMPLATE template0 ENCODING 'UTF8' "
                              "LC_COLLATE 'C' LC_CTYPE 'C'")
        return self

    def _append(self, path, text):
        if self.run_as:
            subprocess.run(["runuser", "-u", self.run_as, "--", "sh", "-c", f"cat >> '{path}'"], input=text,
                           text=True, check=True)
        else:
            with open(path, "a") as fh:
                fh.write(text)

    def psql(self, db, sql, tuples=True):
        """Run SQL through psql over TCP; returns stdout (tuples-only, unaligned, '|' separated)."""
        args = [os.path.join(self.bin, "psql") if os.path.exists(os.path.join(self.bin, "psql")) else "psql",
                "-h", "127.0.0.1", "-p", str(self.port), "-U", self.user, "-d", db, "-v", "ON_ERROR_STOP=1",
                "-X", "-q"]
        if tuples:
            args += ["-tA"]
        p = subprocess.run(args + ["-c", sql], capture_output=True, text=True, timeout=120)
        if p.returncode != 0:
            raise RuntimeError(f"psql failed: {p.stderr.strip()} :: {sql[:200]}")
        return p.stdout

    def rows(self, sql, db=None):
        out = self.psql(db or self.database, sql)
        return [line.split("|") for line in out.splitlines() if line.strip()]

    # ------------------------------------------------------------ HA / DR drills

    def mkdir(self, name):
        """A directory inside this cluster's temp dir, owned by the server's user (e.g. a WAL archive)."""
        path = os.path.join(self.dir, name)
        os.makedirs(path, exist_ok=True)
        if self.run_as:
            pw = pwd.getpwnam(self.run_as)
            os.chown(path, pw.pw_uid, pw.pw_gid)
        return path

    @classmethod
    def clone_of(cls, primary, label, standby=True, extra_conf="", recovery=False):
        """A new cluster from a pg_basebackup of `primary`: a streaming hot standby (standby=True: -R writes
        standby.signal + primary_conninfo), or a restore that replays archived WAL (recovery=True: recovery.signal,
        with the restore_command / recovery_target_* the caller puts in extra_conf)."""
        c = cls(label=label, database=primary.database, user=primary.user)
        c.dir = tempfile.mkdtemp(prefix=f"helix-pg-{label}-")
        if c.run_as:
            pw = pwd.getpwnam(c.run_as)
            os.chown(c.dir, pw.pw_uid, pw.pw_gid)
        c.basebackup_from(primary, c.data, standby=standby)
        c.port = free_port()
        conf = os.path.join(c.data, "postgresql.conf")
        c._append(conf, f"\n# helix G1 {label}\nport = {c.port}\n" + extra_conf)
        if recovery:
            c._append(os.path.join(c.data, "recovery.signal"), "")
        c.run("pg_ctl", "-D", c.data, "-l", os.path.join(c.dir, "postgres.log"), "-w", "-t", "120",
              "-o", f"-p {c.port} -k {c.dir}", "start")
        return c

    def basebackup_from(self, primary, target, standby=False):
        args = ["pg_basebackup", "-h", "127.0.0.1", "-p", str(primary.port), "-U", primary.user, "-D", target,
                "-X", "stream", "-c", "fast"]
        if standby:
            args.append("-R")
        self.run(*args, timeout=300)

    def promote(self):
        self.run("pg_ctl", "-D", self.data, "-w", "-t", "60", "promote")

    def crash(self):
        """Stop as a power loss would (immediate: no checkpoint, connections cut)."""
        self.run("pg_ctl", "-D", self.data, "-m", "immediate", "-w", "-t", "60", "stop", check=False)

    def stop(self):
        if self.dir and os.path.exists(self.data):
            try:
                self.run("pg_ctl", "-D", self.data, "-m", "fast", "-w", "-t", "60", "stop", check=False)
            except Exception:
                pass
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
        self.dir = None


def wait_until(pred, timeout=60, step=0.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(step)
    return False
