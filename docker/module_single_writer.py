#!/usr/bin/env python3
"""
One writer per module store (Theme S F5, docs/DEPLOYMENT-HA-DR.md §8).

Each built-in module (FinExtract, AI CAM, Auto-scoring) keeps its state in SQLite files under one store directory
(/data). Two instances writing the same SQLite file corrupt it, so a module runs at exactly one task; this launcher is
the guard that makes a second one refuse instead of corrupting:

  python /opt/helix/module_single_writer.py --store /data --wait-seconds 180 -- <command> [args...]

It takes an exclusive POSIX lock (fcntl.lockf) on <store>/.helix-single-writer.lock, keeps the descriptor
inheritable, and exec()s the command: the module runs as the SAME process id (it receives SIGTERM directly) and holds
the lock for as long as it lives, across any further exec (a POSIX lock is released only when its last descriptor
closes, and an inheritable descriptor survives exec). While another process holds the lock (EACCES / EAGAIN) it polls
until the wait ends (it covers the lease of a crashed task's lock on a network file system), then exits 75
(EX_TEMPFAIL) with MODULE_STORE_HELD and never runs the command. Any other error taking the lock (ENOLCK: no lock
manager; EINVAL / EOPNOTSUPP: a file system without POSIX locks; EIO) is not contention: it exits at once, 71
(EX_OSERR), with MODULE_STORE_LOCK_UNSUPPORTED naming the error, and never runs the command either.

Standby (week U5 lane a, docs/MODULE-HA.md). The mode is chosen by the environment, never by the command line, so
the module images' CMD is unchanged: HELIX_SINGLE_WRITER_MODE = single (absent or empty: the behaviour above, byte
for byte) or standby. Any other value exits 78 (EX_CONFIG) with MODULE_GUARD_CONFIG_INVALID and never runs the
command. A standby copy is the passive half of an active / passive pair on ONE store: it waits for the lock with no
deadline (--wait-seconds is not applied), does not run the command (so it does not listen on the module's port) and,
once it holds the lock, appends one line to <store>/.helix-single-writer.history (helix.single-writer-history/1: the
epoch, when, host, pid, how long it waited, whether it took over a lock that was held, the previous holder's pid),
waits HELIX_SINGLE_WRITER_SETTLE_SECONDS (default 5, only on a takeover) for the rest of the old holder's process tree
to be gone, and exec()s the command exactly as the single mode does. Its local state file HELIX_SINGLE_WRITER_STATE
(default /tmp/helix-single-writer.state, never inside the store) reads STANDBY <pid> or ACTIVE <pid> <epoch>, and
`--probe [--state <file>] -- <health command>` turns it into a health check: a live standby is healthy as a standby,
an active copy answers with the health command's own exit code. Still one writer at a time: the standby never writes
the store before it holds the lock, and a file system without POSIX locks is still refused at once (71).

Standard library only. Whether a network file system honours the lock across hosts is not proven here.
"""
import argparse
import errno
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone

EX_TEMPFAIL = 75
EX_OSERR = 71
EX_CONFIG = 78
HELD = (errno.EACCES, errno.EAGAIN)   # what lockf answers while another process holds the lock
LOCK_NAME = ".helix-single-writer.lock"
HISTORY_NAME = ".helix-single-writer.history"
HISTORY_CONTRACT = "helix.single-writer-history/1"
MODE_ENV = "HELIX_SINGLE_WRITER_MODE"
SETTLE_ENV = "HELIX_SINGLE_WRITER_SETTLE_SECONDS"
STATE_ENV = "HELIX_SINGLE_WRITER_STATE"
DEFAULT_STATE = "/tmp/helix-single-writer.state"
DEFAULT_SETTLE = 5.0
MAX_SETTLE = 120.0


def config_invalid(why):
    print(f"MODULE_GUARD_CONFIG_INVALID: {why}; the module was not started", file=sys.stderr, flush=True)
    return EX_CONFIG


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_state(path):
    """(kind, pid, epoch) from the state file, or None when it is missing, unreadable or garbled."""
    try:
        with open(path, encoding="ascii") as fh:
            parts = fh.read().split()
    except (OSError, UnicodeDecodeError):
        return None
    try:
        if len(parts) == 2 and parts[0] == "STANDBY":
            return "STANDBY", int(parts[1]), None
        if len(parts) == 3 and parts[0] == "ACTIVE":
            return "ACTIVE", int(parts[1]), int(parts[2])
    except ValueError:
        return None
    return None


def write_state(path, text):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="ascii") as fh:
        fh.write(text + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def probe(state_path, cmd):
    st = read_state(state_path)
    if st is None:
        print(f"module_single_writer --probe: {state_path} is missing or unreadable", file=sys.stderr)
        return 1
    kind, pid, _ = st
    if kind == "STANDBY":
        if pid_alive(pid):
            return 0
        print(f"module_single_writer --probe: the standby {pid} named in {state_path} is not running",
              file=sys.stderr)
        return 1
    try:
        return subprocess.call(cmd)
    except OSError as e:
        print(f"module_single_writer --probe: cannot run {cmd[0]}: {e}", file=sys.stderr)
        return 1


def last_epoch(path):
    """(the last complete line's epoch, whether the last line was torn) of the history file."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return 0, False, b""
    epoch, torn = 0, False
    lines = raw.split(b"\n")
    for i, ln in enumerate(lines):
        if not ln.strip():
            continue
        last = i == len(lines) - 1          # a last line with no newline after it was never finished
        try:
            rec = json.loads(ln.decode("utf-8"))
            ok = isinstance(rec, dict) and rec.get("contract") == HISTORY_CONTRACT and isinstance(rec.get("epoch"), int)
        except (ValueError, UnicodeDecodeError):
            ok = False
        if ok:
            # A last line with no newline is flagged torn even when it parses; its epoch still counts, so an epoch
            # is never handed out twice.
            epoch = max(epoch, rec["epoch"])
        if last:
            torn = True
    return epoch, torn, raw


def append_history(store, rec, raw):
    path = os.path.join(store, HISTORY_NAME)
    line = json.dumps(rec, separators=(",", ":")) + "\n"
    if raw and not raw.endswith(b"\n"):
        line = "\n" + line                  # end the torn line, so the new one stands alone
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    dfd = os.open(store, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def history_unusable(store, e, fd):
    print(f"MODULE_STORE_HISTORY_UNWRITABLE: the history {os.path.join(store, HISTORY_NAME)} could not be read or "
          f"written: {e.strerror} (errno {e.errno}); the module was not started", file=sys.stderr, flush=True)
    os.close(fd)
    return EX_OSERR


def lock_file_unusable(path, e, fd=None):
    print(f"MODULE_STORE_LOCK_FILE_UNWRITABLE: the lock file {path} could not be opened or written: {e.strerror} "
          f"(errno {e.errno}); the module was not started", file=sys.stderr, flush=True)
    if fd is not None:
        os.close(fd)
    return EX_OSERR


def standby(a, cmd):
    raw_settle = os.environ.get(SETTLE_ENV, "")
    try:
        settle = DEFAULT_SETTLE if raw_settle.strip() == "" else float(raw_settle)
    except ValueError:
        settle = None
    if settle is None or not (0.0 <= settle <= MAX_SETTLE):
        return config_invalid(f"{SETTLE_ENV}={raw_settle!r} must be a number of seconds from 0 to {MAX_SETTLE:g}")
    state = os.path.abspath(os.environ.get(STATE_ENV, "") or DEFAULT_STATE)
    store = os.path.abspath(a.store)
    real_state = os.path.realpath(state)
    real_store = os.path.realpath(store)
    if real_state == real_store or real_state.startswith(real_store.rstrip(os.sep) + os.sep):
        return config_invalid(f"{STATE_ENV}={state} is inside the store {store}; each copy needs its own local state "
                              "file, and two copies share the store")
    me = os.getpid()
    old = read_state(state)
    if old is not None and old[1] != me and pid_alive(old[1]):
        return config_invalid(f"{state} names the running process {old[1]}, so another copy writes this state file; "
                              f"give each copy its own {STATE_ENV}")
    os.makedirs(os.path.dirname(state) or ".", exist_ok=True)
    write_state(state, f"STANDBY {me}")

    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    os.makedirs(store, exist_ok=True)
    path = os.path.join(store, LOCK_NAME)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:          # a read-only store (EROFS), a directory at the lock file's path (EISDIR), ...
        return lock_file_unusable(path, e)
    started = time.monotonic()
    takeover = False
    while True:
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError as e:
            if e.errno not in HELD:
                name = errno.errorcode.get(e.errno, "?")
                print(f"MODULE_STORE_LOCK_UNSUPPORTED: the lock on {path} could not be taken: {e.strerror} (errno "
                      f"{e.errno}, {name}); this is not another instance holding the store. Put the store on a file "
                      "system that serves POSIX locks (docs/DEPLOYMENT-HA-DR.md §8)", file=sys.stderr, flush=True)
                os.close(fd)
                return EX_OSERR
            if not takeover:
                print(f"module_single_writer: standing by on {a.store}; the module starts when this copy holds the "
                      "store", file=sys.stderr, flush=True)
                takeover = True
            time.sleep(max(0.05, a.poll_seconds))
    waited = time.monotonic() - started
    # The lock is held from here on: only this process reads or writes the history and the lock file.
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        prev = os.read(fd, 64).decode("ascii", "replace").strip()
        previous_pid = int(prev) if prev.isdigit() else None
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f"{me}\n".encode())
    except OSError as e:          # a full disk (ENOSPC), an I/O error
        return lock_file_unusable(path, e, fd)
    try:
        epoch, torn, raw = last_epoch(os.path.join(store, HISTORY_NAME))
    except OSError as e:
        return history_unusable(store, e, fd)
    rec = {"contract": HISTORY_CONTRACT, "epoch": epoch + 1,
           "acquiredAt": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
           "host": socket.gethostname(), "pid": me, "waitedSeconds": round(waited, 3), "takeover": takeover,
           "previousPid": previous_pid, "settleSeconds": settle if takeover else 0.0}
    if torn:
        rec["tornPrevious"] = True
    try:
        append_history(store, rec, raw)
    except OSError as e:
        return history_unusable(store, e, fd)
    print(f"module_single_writer: holds {a.store} (epoch {epoch + 1}"
          f"{', took over from ' + str(previous_pid) if takeover and previous_pid else ''})", file=sys.stderr,
          flush=True)
    if takeover and settle > 0:
        time.sleep(settle)
    write_state(state, f"ACTIVE {me} {epoch + 1}")
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    # Python opens descriptors close-on-exec; the lock must survive the exec, so the descriptor must not close.
    os.set_inheritable(fd, True)
    os.environ["HELIX_SINGLE_WRITER_FD"] = str(fd)
    try:
        os.execvp(cmd[0], cmd)
    except OSError as e:
        print(f"module_single_writer: cannot run {cmd[0]}: {e}", file=sys.stderr)
        return 127


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run a module only while it is the one writer of its store.")
    ap.add_argument("--store", help="the module's store directory")
    ap.add_argument("--wait-seconds", type=float, default=180.0, help="how long a held lock is waited for")
    ap.add_argument("--poll-seconds", type=float, default=0.5, help=argparse.SUPPRESS)
    ap.add_argument("--probe", action="store_true",
                    help="health check of a standby pair: exit 0 for a live standby, else the health command's code")
    ap.add_argument("--state", help="the state file --probe reads (default: $HELIX_SINGLE_WRITER_STATE)")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.probe:
        if a.store is not None:
            return config_invalid("--probe reads the local state file only and never opens a store; do not give it "
                                  "--store")
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not cmd:
            print("module_single_writer: no health command after --", file=sys.stderr)
            return 2
        return probe(os.path.abspath(a.state or os.environ.get(STATE_ENV, "") or DEFAULT_STATE), cmd)
    if a.store is None:
        ap.error("the following arguments are required: --store")
    if a.state is not None:
        return config_invalid("--state is read by --probe only; a running copy takes its state file from "
                              f"{STATE_ENV}")
    mode = os.environ.get(MODE_ENV, "")
    if mode not in ("", "single", "standby"):
        return config_invalid(f"{MODE_ENV}={mode!r} must be single or standby")
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd:
        print("module_single_writer: no command after --", file=sys.stderr)
        return 2
    if mode == "standby":
        return standby(a, cmd)
    os.makedirs(a.store, exist_ok=True)
    path = os.path.join(a.store, LOCK_NAME)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + max(0.0, a.wait_seconds)
    announced = False
    while True:
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError as e:
            if e.errno not in HELD:
                name = errno.errorcode.get(e.errno, "?")
                print(f"MODULE_STORE_LOCK_UNSUPPORTED: the lock on {path} could not be taken: {e.strerror} (errno "
                      f"{e.errno}, {name}); this is not another instance holding the store. Put the store on a file "
                      "system that serves POSIX locks (docs/DEPLOYMENT-HA-DR.md §8)", file=sys.stderr, flush=True)
                os.close(fd)
                return EX_OSERR
            if time.monotonic() >= deadline:
                print(f"MODULE_STORE_HELD: another instance holds {a.store}; one instance per module store "
                      "(docs/DEPLOYMENT-HA-DR.md §8)", file=sys.stderr, flush=True)
                os.close(fd)
                return EX_TEMPFAIL
            if not announced:
                print(f"module_single_writer: {a.store} is held by another instance; waiting up to "
                      f"{a.wait_seconds:g} s", file=sys.stderr, flush=True)
                announced = True
            time.sleep(max(0.05, a.poll_seconds))
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    # Python opens descriptors close-on-exec; the lock must survive the exec, so the descriptor must not close.
    os.set_inheritable(fd, True)
    os.environ["HELIX_SINGLE_WRITER_FD"] = str(fd)
    try:
        os.execvp(cmd[0], cmd)
    except OSError as e:
        print(f"module_single_writer: cannot run {cmd[0]}: {e}", file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(main())
