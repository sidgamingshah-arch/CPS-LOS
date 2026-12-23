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

Standard library only. Whether a network file system honours the lock across hosts is not proven here.
"""
import argparse
import errno
import fcntl
import os
import sys
import time

EX_TEMPFAIL = 75
EX_OSERR = 71
HELD = (errno.EACCES, errno.EAGAIN)   # what lockf answers while another process holds the lock
LOCK_NAME = ".helix-single-writer.lock"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run a module only while it is the one writer of its store.")
    ap.add_argument("--store", required=True, help="the module's store directory")
    ap.add_argument("--wait-seconds", type=float, default=180.0, help="how long a held lock is waited for")
    ap.add_argument("--poll-seconds", type=float, default=0.5, help=argparse.SUPPRESS)
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd:
        print("module_single_writer: no command after --", file=sys.stderr)
        return 2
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
