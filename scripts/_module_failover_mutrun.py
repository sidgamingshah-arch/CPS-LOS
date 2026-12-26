#!/usr/bin/env python3
"""
Re-run one mutation row of the module failover drill (docs/handoff/u5-lane-a.md §15, §16), in one command:

  python3 scripts/_module_failover_mutrun.py <row> [--section front|autoscoring|finextract] [--list]

A row is ONE exact substitution set (each `old` must occur exactly once) applied to a COPY of docker/module_front.py or
of scripts/e2e_module_failover.py, written to a temporary file; the source tree is never touched. The drill's source
is loaded as a module without calling main(), its FRONT pointed at the mutated front when the row mutates the front,
and the one named section is run. It prints `MUTRESULT <row> <section>: N passed, M failed`. Those counts are the
section's checks only: not the clean-up check main() adds before its own RESULT: line (the groups are killed here
without being checked). Exit 0 when the row ran (whatever it counted), 2 when a substitution did not apply.

A test helper only; not registered in run_regression.py.
"""
import argparse
import os
import shutil
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "e2e_module_failover.py")
FRONT = os.path.join(ROOT, "docker", "module_front.py")

# row -> (file it mutates: "front" | "drill" | None, [(old, new), ...], the section its failing checks are in,
#         {drill module attribute: value} set before the section runs)
ROWS = {
    "control": (None, [], "front", {}),
    "m38": ("front", [
        ("        started = done = False      # set before the try: a failed connect reaches the finally too\n", ""),
        ("            keepalive(up.sock, f.a.upstream_keepalive)\n            try:\n",
         "            keepalive(up.sock, f.a.upstream_keepalive)\n            started = done = False\n            try:\n"),
    ], "front", {}),
    "m39": ("drill", [
        ("POST /api/reset HTTP/1.1\\r\\nHost: x\\r\\nContent-Length: 10000\\r\\n\\r\\nxxxxx",
         "POST /api/reset HTTP/1.1\\r\\nHost: x\\r\\nContent-Length: 10000\\r\\nContent-Length: 9999\\r\\n\\r\\nxxxxx"),
    ], "front", {}),
    "m40": ("front", [
        ("    def handle(self):", "    def handle_unused(self):"),
        ("        except (ClientGone, OSError):     # before the connect only the caller's socket is read: the caller "
         "is gone", "        except ClientGone:"),
    ], "front", {}),
    # MH-1: readline back to returning a partial line at the end of the stream.
    "m41": ("front", [
        ("            if not data:\n                raise ClientGone()\n            i = data.find(",
         "            if not data:\n                return out\n            i = data.find("),
    ], "front", {}),
    # MH-2: the failed connect's drain back to a fresh reader (both paths).
    "m42": ("front", [
        ("                release()\n                self.drain(body)\n                return self.refuse(504,",
         "                release()\n                self.drain()\n                return self.refuse(504,"),
        ("                release()\n                self.drain(body)\n                return self.refuse(502,",
         "                release()\n                self.drain()\n                return self.refuse(502,"),
    ], "front", {}),
    # MH-4: the upstream keepalive dropped, so a copy whose connection ends silently is waited on until the caller
    # gives up.
    "m44": ("front", [
        ("            keepalive(up.sock, f.a.upstream_keepalive)\n", ""),
    ], "front", {}),
    # MH-3: the plant holds one answer A gave before the kill and stamps it after the kill. p43: the plant on the
    # drill as it is (green). m43: the plant, and first_ok back to the first 2xx STAMPED after the kill (red, the
    # 0.0 s signature).
    "p43": (None, [], "autoscoring", {"PLANT_HOLD_ANSWER_ACROSS_KILL": True}),
    "m43": ("drill", [
        ("next((r[2] for r in answers if r[5] > t_kill and ok2xx(r[0])), None)",
         "next((r[2] for r in answers if r[2] > t_kill and ok2xx(r[0])), None)"),
    ], "autoscoring", {"PLANT_HOLD_ANSWER_ACROSS_KILL": True}),
}


def mutate(src, subs, out_dir, name):
    text = open(src, encoding="utf-8").read()
    for old, new in subs:
        n = text.count(old)
        if n != 1:
            print(f"MUTRUN row {name}: a substitution occurs {n} times, not once: {old[:120]!r}", file=sys.stderr)
            sys.exit(2)
        text = text.replace(old, new)
    path = os.path.join(out_dir, os.path.basename(src))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("row", nargs="?")
    ap.add_argument("--section", choices=("front", "autoscoring", "finextract"))
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--keep", action="store_true", help="keep the drill's temporary directory when a check failed")
    a = ap.parse_args()
    if a.list or not a.row:
        for k, (what, subs, sec, attrs) in ROWS.items():
            print(f"{k:8} mutates {what or 'nothing':6} {len(subs)} substitution(s), default section {sec}")
        return 0
    if a.row not in ROWS:
        print(f"unknown row {a.row!r}; --list names them", file=sys.stderr)
        return 2
    what, subs, default_section, attrs = ROWS[a.row]
    section = a.section or default_section
    scratch = tempfile.mkdtemp(prefix="helix-mutrun-")
    try:
        mutated_front = mutate(FRONT, subs, scratch, a.row) if what == "front" else None
        drill_source = mutate(SUITE, subs, scratch, a.row) if what == "drill" else SUITE
        os.chdir(ROOT)
        mod = types.ModuleType("drill")
        mod.__file__ = SUITE              # so ROOT resolves to this repository
        exec(compile(open(drill_source, encoding="utf-8").read(), SUITE, "exec"), mod.__dict__)
        if mutated_front:
            mod.FRONT = mutated_front
        for k, v in attrs.items():
            setattr(mod, k, v)
        try:
            if section == "front":
                mod.section_front()
            elif section == "autoscoring":
                mod.autoscoring_drill(lambda ph, fr: None)
            else:
                mod.finextract_drill()
        except Exception as e:             # noqa: BLE001 - a section that raises is a failed check, reported
            mod.check(False, "section raised", repr(e))
        finally:
            for g in mod.GROUPS:
                mod.kill_group(g)
            if mod.failed and a.keep:
                print(f"MUTRUN kept the drill's temporary directory: {mod.TMP}")
            else:
                shutil.rmtree(mod.TMP, ignore_errors=True)
        print(f"MUTRESULT {a.row} {section}: {mod.passed} passed, {mod.failed} failed")
        return 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
