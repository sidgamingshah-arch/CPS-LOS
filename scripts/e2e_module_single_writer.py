#!/usr/bin/env python3
"""
Theme S F5 — one writer per module store (docker/module_single_writer.py, docs/DEPLOYMENT-HA-DR.md §8).

Stack-free: the guard is run as the module images run it (`python module_single_writer.py --store <dir>
--wait-seconds <n> -- /bin/sh -c "<script>; exec ..."`) against a temporary store. It proves:

  1  the first guard runs its command as the SAME process id (the module receives SIGTERM directly), and the lock is
     still held after the command's own shell exec()s again
  2  a second guard on the same store waits, then exits 75 with MODULE_STORE_HELD within its wait, and its command
     never ran (its marker file is absent)
  3  once the first is stopped, a new guard acquires within 1 s
  4  a guard on a DIFFERENT store is not blocked
  5  no command after -- is refused (exit 2)
  6  a lock error that is NOT contention (ENOLCK, EOPNOTSUPP, EINVAL, EIO, raised by a patched fcntl.lockf in the
     guard's own process) exits 71 at once with MODULE_STORE_LOCK_UNSUPPORTED naming the error, never waits, never
     says MODULE_STORE_HELD, never runs the command; CONTROL: EAGAIN / EACCES through the same patch still wait and
     exit 75 with MODULE_STORE_HELD
  7  the three module Dockerfiles start under the guard on their store (the lint's S7 check passes on the tree), and
     the module's own command after the guard is byte-identical to the week-4 cut's CMD, read from the vendored
     golden scripts/fixtures/module_cmd_cut_golden.json (no git history needed; an unreadable golden is a FAIL)

Whether a network file system (EFS) honours the lock across hosts is NOT proven here.
"""
import errno
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(ROOT, "docker", "module_single_writer.py")
CMD_GOLDEN = os.path.join(ROOT, "scripts", "fixtures", "module_cmd_cut_golden.json")
# The guard run in a process whose fcntl.lockf raises the given errno: the guard's own code, unchanged, meets a lock
# error the test host's file system would never give it.
PATCHED_LOCKF = """
import fcntl, os, runpy, sys
code = int(sys.argv[1])
def lockf(fd, op, *args):
    raise OSError(code, os.strerror(code))
fcntl.lockf = lockf
guard = sys.argv[2]
sys.argv = [guard] + sys.argv[3:]
runpy.run_path(guard, run_name="__main__")
"""
passed = failed = 0


def check(cond, what, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {what}", flush=True)
    else:
        failed += 1
        print(f"  FAIL  {what}  {detail}", flush=True)


def guard(store, script, wait=1.0):
    return subprocess.Popen([sys.executable, GUARD, "--store", store, "--wait-seconds", str(wait), "--poll-seconds",
                             "0.05", "--", "/bin/sh", "-c", script],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def patched_guard(code, store, script, wait):
    t0 = time.time()
    p = subprocess.run([sys.executable, "-c", PATCHED_LOCKF, str(code), GUARD, "--store", store, "--wait-seconds",
                        str(wait), "--poll-seconds", "0.05", "--", "/bin/sh", "-c", script],
                       capture_output=True, text=True, timeout=60)
    return p, time.time() - t0


def wait_file(path, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(path) and open(path).read().strip():
            return True
        time.sleep(0.02)
    return False


tmp = tempfile.mkdtemp(prefix="helix-single-writer-")
store = os.path.join(tmp, "data")
other = os.path.join(tmp, "other")
first = second = third = None
try:
    print("== 1. the first guard execs its command as the same process")
    pid1 = os.path.join(tmp, "pid1")
    # The script's own `exec` mirrors the module CMDs (sh -c "...; exec python ..."): the lock must survive it too.
    first = guard(store, f"echo $$ > {pid1}; exec {sys.executable} -c 'import time; time.sleep(120)'", wait=1)
    check(wait_file(pid1), "the first guard ran its command")
    child_pid = int(open(pid1).read().strip()) if os.path.exists(pid1) else None
    check(child_pid == first.pid, f"guard PID == child PID ({first.pid} == {child_pid})")
    check(os.path.exists(os.path.join(store, ".helix-single-writer.lock")), "the lock file is in the store")
    time.sleep(0.3)
    check(first.poll() is None, "the module is running (after its own exec)")

    print("== 2. a second guard on the same store refuses")
    marker = os.path.join(tmp, "second-ran")
    t0 = time.time()
    second = guard(store, f"touch {marker}", wait=1.5)
    out, err = second.communicate(timeout=20)
    took = time.time() - t0
    check(second.returncode == 75, f"the second guard exits 75 (EX_TEMPFAIL) (exit {second.returncode})", err)
    check(1.4 <= took < 6.0, f"after waiting its 1.5 s ({took:.2f} s)")
    check("MODULE_STORE_HELD: another instance holds" in err and "one instance per module store" in err,
          "it says MODULE_STORE_HELD in a sentence naming the rule", err)
    check(not os.path.exists(marker), "its command never ran (no marker)")
    check(first.poll() is None, "the first is untouched")

    print("== 3. once the first is stopped a new guard acquires within 1 s")
    first.send_signal(signal.SIGTERM)
    first.wait(timeout=10)
    check(first.returncode == -signal.SIGTERM, f"SIGTERM reached the module directly (exit {first.returncode})")
    marker3 = os.path.join(tmp, "third-ran")
    t0 = time.time()
    third = guard(store, f"touch {marker3}", wait=5)
    third.communicate(timeout=20)
    took = time.time() - t0
    check(third.returncode == 0 and os.path.exists(marker3), f"a new guard ran its command (exit {third.returncode})")
    check(took < 1.0, f"within 1 s ({took:.2f} s)")

    print("== 4. another store is independent")
    holder = guard(store, f"exec {sys.executable} -c 'import time; time.sleep(60)'", wait=1)
    time.sleep(0.5)
    marker4 = os.path.join(tmp, "other-ran")
    p = guard(other, f"touch {marker4}", wait=1)
    p.communicate(timeout=20)
    check(p.returncode == 0 and os.path.exists(marker4), "a guard on a different store runs while the first is held")
    holder.terminate()
    holder.wait(timeout=10)

    print("== 5. no command")
    p = subprocess.run([sys.executable, GUARD, "--store", store, "--"], capture_output=True, text=True, timeout=20)
    check(p.returncode == 2 and "no command" in p.stderr, f"no command after -- is exit 2 ({p.returncode})", p.stderr)

    print("== 6. a lock error that is not contention exits at once")
    for code in (errno.ENOLCK, errno.EOPNOTSUPP, errno.EINVAL, errno.EIO):
        name = errno.errorcode[code]
        mk = os.path.join(tmp, f"ran-{name}")
        p, took = patched_guard(code, os.path.join(tmp, f"store-{name}"), f"touch {mk}", wait=5)
        check(p.returncode == 71, f"{name}: the guard exits 71 (EX_OSERR) (exit {p.returncode})", p.stderr)
        check(took < 2.0, f"{name}: at once, not after its 5 s wait ({took:.2f} s)")
        check("MODULE_STORE_LOCK_UNSUPPORTED" in p.stderr and f"errno {code}, {name}" in p.stderr
              and "this is not another instance holding the store" in p.stderr,
              f"{name}: it says MODULE_STORE_LOCK_UNSUPPORTED naming the error", p.stderr)
        check("MODULE_STORE_HELD" not in p.stderr and "waiting up to" not in p.stderr,
              f"{name}: it never claims another instance holds the store, never waits", p.stderr)
        check(not os.path.exists(mk), f"{name}: its command never ran (no marker)")
    for code in (errno.EAGAIN, errno.EACCES):
        name = errno.errorcode[code]
        mk = os.path.join(tmp, f"ran-{name}")
        p, took = patched_guard(code, os.path.join(tmp, f"store-{name}"), f"touch {mk}", wait=1.0)
        check(p.returncode == 75 and "MODULE_STORE_HELD: another instance holds" in p.stderr
              and "waiting up to" in p.stderr and 0.9 <= took < 6.0 and not os.path.exists(mk),
              f"CONTROL {name} through the same patch: waits its 1 s, exits 75 with MODULE_STORE_HELD, never runs "
              f"(exit {p.returncode}, {took:.2f} s)", p.stderr)

    print("== 7. the module Dockerfiles")
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import check_deploy_templates as L  # noqa: E402
    t = L.Tree(ROOT)
    try:
        with open(CMD_GOLDEN, encoding="utf-8") as fh:
            golden = json.load(fh)
        cut_cmds = golden["commands"] if golden.get("contract") == "helix.module-cmd-golden/1" else None
    except (OSError, ValueError, KeyError) as e:
        cut_cmds, why = None, str(e)
    else:
        why = "" if cut_cmds else "no helix.module-cmd-golden/1 commands"
    check(isinstance(cut_cmds, dict) and set(cut_cmds) == set(L.MODULE_DOCKERFILES.values()),
          f"the week-4 cut's module commands are readable from {os.path.relpath(CMD_GOLDEN, ROOT)}", why)
    for k, dfile in L.MODULE_DOCKERFILES.items():
        probs = L.guard_problems(t, dfile)
        check(not probs, f"docker/{dfile} starts under the guard on its store", "; ".join(probs))
        _, _, cmd = L._module_cmd(t, dfile)
        was_cmd = (cut_cmds or {}).get(dfile)
        check(isinstance(cmd, list) and cmd[7:9] == ["/bin/sh", "-c"] and len(cmd) == 10 and was_cmd is not None
              and cmd[7:] == was_cmd,
              f"{k}: the module's own command follows byte-identical to the week-4 cut",
              "no cut command to compare with" if was_cmd is None else "")
    waits = L.guard_waits(t)
    check(set(waits.values()) == {180.0}, f"every module waits 180 s ({waits})")
finally:
    for p in (first, second, third):
        if p and p.poll() is None:
            p.kill()
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nRESULT: {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
