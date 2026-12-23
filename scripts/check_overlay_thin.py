#!/usr/bin/env python3
"""Thin-overlay guard (rule R2): a client branch adds data under client/<name>/ only.

Usage
  python3 scripts/check_overlay_thin.py --ref client/<name> --base origin/product/base
  python3 scripts/check_overlay_thin.py --selftest

It fails (exit 1) when `git diff --name-only --no-renames <base>...HEAD`
  * lists a path outside client/<name>/, or
  * lists a .java, .sql, .ts, .tsx, .css, .yml or .yaml file inside it,
and, when client/<name>/overlay/manifest.json exists, when
`python3 scripts/apply_overlay.py --validate <that file>` exits non-zero.

Exit 2, with a plain message, when <base> is not available (a shallow clone), when --ref
names no client, or when a manifest exists but scripts/apply_overlay.py does not.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CODE_SUFFIXES = (".java", ".sql", ".ts", ".tsx", ".css", ".yml", ".yaml")


def git(root, *args, check=False):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, check=check)


def check(root: str, ref: str, base: str, out=sys.stdout) -> int:
    parts = ref.split("/")
    if len(parts) < 2 or parts[0] != "client" or not parts[1]:
        print(f"check_overlay_thin: --ref {ref} is not client/<name>", file=out)
        return 2
    name = parts[1]
    if git(root, "rev-parse", "--verify", "--quiet", base + "^{commit}").returncode != 0:
        print(f"check_overlay_thin: the base {base} is not available here (a shallow clone? fetch it with "
              f"fetch-depth: 0)", file=out)
        return 2
    # --no-renames: a base file moved into client/<name>/ lists its (deleted) source path too, so a move out of
    # base is never hidden behind its destination.
    d = git(root, "diff", "--name-only", "--no-renames", f"{base}...HEAD")
    if d.returncode != 0:
        print(f"check_overlay_thin: git diff against {base} failed: {d.stderr.strip()}", file=out)
        return 2
    paths = [p for p in d.stdout.splitlines() if p]
    prefix = f"client/{name}/"
    problems = []
    for p in paths:
        if not p.startswith(prefix):
            problems.append(f"{p}: outside {prefix} (a client branch changes nothing of base; R2)")
        elif p.lower().endswith(CODE_SUFFIXES):
            problems.append(f"{p}: a {os.path.splitext(p)[1]} file in an overlay (a client adds no code, "
                            f"migration or configuration file; R2)")
    manifest = os.path.join(root, prefix, "overlay", "manifest.json")
    if os.path.isfile(manifest):
        tool = os.path.join(root, "scripts", "apply_overlay.py")
        if not os.path.isfile(tool):
            print(f"check_overlay_thin: {prefix}overlay/manifest.json exists but scripts/apply_overlay.py "
                  f"does not", file=out)
            return 2
        v = subprocess.run([sys.executable, tool, "--validate", manifest], capture_output=True, text=True)
        if v.returncode != 0:
            msg = (v.stdout + v.stderr).strip().splitlines()
            problems.append(f"{prefix}overlay/manifest.json: apply_overlay.py --validate exited {v.returncode}"
                            + (f": {msg[-1][:160]}" if msg else ""))
    for p in problems:
        print(p, file=out)
    print(f"check_overlay_thin: {len(paths)} changed path(s) against {base}, {len(problems)} problem(s)", file=out)
    return 1 if problems else 0


def selftest() -> int:
    import io
    fails = []
    tool_src = os.path.join(HERE, "apply_overlay.py")
    tmp = tempfile.mkdtemp(prefix="cot-selftest-")
    try:
        def w(rel, text):
            p = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)

        def commit(msg):
            git(tmp, "add", "-A", check=True)
            git(tmp, "-c", "user.email=selftest@example.invalid", "-c", "user.name=selftest",
                "commit", "-q", "--allow-empty", "-m", msg, check=True)

        subprocess.run(["git", "init", "-q", "-b", "product/base", tmp], check=True)
        w("README.md", "base\n")
        if os.path.isfile(tool_src):
            os.makedirs(os.path.join(tmp, "scripts"))
            shutil.copy(tool_src, os.path.join(tmp, "scripts", "apply_overlay.py"))
        commit("base")
        git(tmp, "checkout", "-q", "-b", "client/acme", check=True)

        def expect(code, label, want):
            buf = io.StringIO()
            got = check(tmp, "client/acme", "product/base", buf)
            if got != want:
                fails.append(f"{label}: exit {got}, expected {want} ({buf.getvalue().strip()[-200:]})")

        w("client/acme/README.md", "overlay\n")
        commit("thin")
        expect(None, "data only under client/acme/ passes", 0)

        w("docs/extra.md", "outside\n")
        commit("outside")
        expect(None, "a path outside client/acme/ fails", 1)
        git(tmp, "rm", "-q", "docs/extra.md", check=True)
        commit("revert outside")
        expect(None, "reverting it passes again", 0)

        git(tmp, "mv", "README.md", "client/acme/moved.md", check=True)
        commit("move a base file into the overlay")
        expect(None, "moving a base file into client/acme/ fails (its source path is listed)", 1)
        git(tmp, "mv", "client/acme/moved.md", "README.md", check=True)
        commit("revert move")
        expect(None, "moving it back passes again", 0)

        w("client/acme/src/Hack.java", "class Hack {}\n")
        commit("java")
        expect(None, "a .java inside client/acme/ fails", 1)
        git(tmp, "rm", "-q", "client/acme/src/Hack.java", check=True)
        commit("revert java")

        valid = {"contract": "helix.overlay/1", "name": "selftest", "description": "synthetic",
                 "illustrative": True,
                 "steps": [{"id": "n1", "kind": "master", "type": "NOMENCLATURE", "recordKey": "probe",
                            "payload": {"term": "probe", "label": "Probe"}}]}
        w("client/acme/overlay/manifest.json", json.dumps(valid))
        commit("valid manifest")
        if os.path.isfile(tool_src):
            expect(None, "a valid manifest passes", 0)
            invalid = dict(valid, contract="helix.overlay/0")
            w("client/acme/overlay/manifest.json", json.dumps(invalid))
            commit("invalid manifest")
            expect(None, "an invalid manifest fails", 1)
            os.unlink(os.path.join(tmp, "scripts", "apply_overlay.py"))
            commit("tool removed")
        expect(None, "a manifest with no scripts/apply_overlay.py is exit 2", 2)
        buf = io.StringIO()
        if check(tmp, "client/acme", "no-such-base", buf) != 2:
            fails.append("an unavailable base is exit 2")
        if check(tmp, "product/base", "product/base", buf) != 2:
            fails.append("a --ref that is not client/<name> is exit 2")
        if not os.path.isfile(tool_src):
            fails.append("scripts/apply_overlay.py is missing, so the manifest plants did not run")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for f in fails:
        print(f"selftest FAIL: {f}")
    print(f"check_overlay_thin selftest: {'FAIL' if fails else 'PASS'} ({len(fails)} failure(s))")
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ref")
    ap.add_argument("--base", default="origin/product/base")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.ref:
        print("check_overlay_thin: --ref client/<name> is required")
        return 2
    root = git(HERE, "rev-parse", "--show-toplevel").stdout.strip()
    return check(root, a.ref, a.base)


if __name__ == "__main__":
    sys.exit(main())
