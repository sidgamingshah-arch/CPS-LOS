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
  6  the three module Dockerfiles start under the guard on their store (the lint's S7 check passes on the tree)

Whether a network file system (EFS) honours the lock across hosts is NOT proven here.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(ROOT, "docker", "module_single_writer.py")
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

    print("== 6. the module Dockerfiles")
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import check_deploy_templates as L  # noqa: E402
    t = L.Tree(ROOT)
    for k, dfile in L.MODULE_DOCKERFILES.items():
        probs = L.guard_problems(t, dfile)
        check(not probs, f"docker/{dfile} starts under the guard on its store", "; ".join(probs))
        _, _, cmd = L._module_cmd(t, dfile)
        cut = subprocess.run(["git", "show", f"f1cd787bbb1109c941c5e1ac3e03d839a5098de4:docker/{dfile}"], cwd=ROOT,
                             capture_output=True, text=True)
        import json as _json
        was = [ln for ln in cut.stdout.split("\n") if ln.startswith("CMD ")]
        was_cmd = _json.loads(was[0][4:]) if cut.returncode == 0 and len(was) == 1 else None
        check(cmd[7:9] == ["/bin/sh", "-c"] and len(cmd) == 10 and (was_cmd is None or cmd[7:] == was_cmd),
              f"{k}: the module's own command follows byte-identical to the week-4 cut"
              + ("" if was_cmd is not None else " (cut not readable: shape only)"))
    waits = L.guard_waits(t)
    check(set(waits.values()) == {180.0}, f"every module waits 180 s ({waits})")
finally:
    for p in (first, second, third):
        if p and p.poll() is None:
            p.kill()
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nRESULT: {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
