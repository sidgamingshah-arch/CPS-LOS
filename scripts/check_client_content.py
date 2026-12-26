#!/usr/bin/env python3
"""Content guard: no client label in the product tree (contract helix.content-policy/1).

Every pattern, owner-supplied name, line exclusion and allow row is read from
scripts/client_content_policy.json, so this script names no client.

Rules
  (a) base mode: a top-level client/ directory fails (an accidental reverse merge).
  (b) a tracked text file fails when its content or its path matches a deny pattern,
      or an ownerSupplied legal name / domain (case-sensitive, whole phrase), outside
      the allowlist. Content is matched through `git grep -nwI` (binary files are
      skipped). The spans an excludeLines pattern matches (a data: URI with its
      base64 body, a long base64 run, a lockfile integrity hash) are blanked before
      the line is matched again: a token inside such a span is skipped, a token
      beside it on the same line is still a hit.
  Client mode (--ref client/<name>): client/<name>/ is skipped, any other
  client/<other>/ fails, and the rest of the tree is held to rule (b).

Usage
  python3 scripts/check_client_content.py [--ref <ref>] [--report] [--policy <file>]
  python3 scripts/check_client_content.py --selftest

Exit codes: 0 clean (or --report), 1 a hit, 2 a policy that does not parse or a
--ref that does not resolve.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

CONTRACT = "helix.content-policy/1"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_POLICY = os.path.join(HERE, "client_content_policy.json")
CUT = 160


class PolicyError(Exception):
    pass


class RefError(Exception):
    pass


def load_policy(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            pol = json.load(fh)
    except (OSError, ValueError) as e:
        raise PolicyError(f"the policy {path} could not be read: {e}")
    if not isinstance(pol, dict) or pol.get("contract") != CONTRACT:
        raise PolicyError(f"the policy {path} is not a {CONTRACT} document")
    deny = pol.get("deny")
    if not isinstance(deny, list) or not deny:
        raise PolicyError("the policy has no deny list")
    for d in deny:
        if not isinstance(d, dict) or not isinstance(d.get("pattern"), str) or not d.get("why"):
            raise PolicyError("every deny entry needs a pattern and a why")
        try:
            re.compile(d["pattern"])
        except re.error as e:
            raise PolicyError(f"deny pattern {d['pattern']!r} does not compile: {e}")
    owner = pol.get("ownerSupplied", {})
    if not isinstance(owner, dict):
        raise PolicyError("ownerSupplied must be an object")
    for k in ("legalNames", "domains"):
        v = owner.get(k, [])
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            raise PolicyError(f"ownerSupplied.{k} must be a list of non-empty strings")
    ex = pol.get("excludeLines", [])
    if not isinstance(ex, list):
        raise PolicyError("excludeLines must be a list")
    for p in ex:
        try:
            re.compile(p)
        except (re.error, TypeError) as e:
            raise PolicyError(f"excludeLines pattern {p!r} does not compile: {e}")
    allow = pol.get("allow", [])
    if not isinstance(allow, list) or not all(isinstance(a, dict) and a.get("path") and a.get("why") for a in allow):
        raise PolicyError("every allow row needs a path and a why")
    return pol


def glob_to_regex(glob: str) -> re.Pattern:
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def git(root: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, check=check)


def resolve_mode(root: str, ref: str | None) -> str | None:
    """Return the client name in client mode, None in base mode. Raise RefError if --ref
    does not resolve."""
    if ref is None:
        return None
    candidates = [ref, f"origin/{ref}", f"refs/remotes/origin/{ref}"]
    if not any(git(root, "rev-parse", "--verify", "--quiet", c + "^{commit}", check=False).returncode == 0
               for c in candidates):
        raise RefError(f"--ref {ref} does not resolve to a commit here (tried {', '.join(candidates)})")
    if ref.startswith("client/"):
        name = ref.split("/")[1] if len(ref.split("/")) > 1 else ""
        if not name:
            raise RefError(f"--ref {ref} names no client")
        return name
    return None


def _grep(root: str, flag: str, pattern: str) -> list[tuple[str, int, str]]:
    p = git(root, "grep", "-nwI", "-z", flag, "-e", pattern, check=False)
    if p.returncode not in (0, 1):
        raise PolicyError(f"git grep refused the pattern {pattern!r}: {p.stderr.decode(errors='replace').strip()}")
    out = []
    for rec in p.stdout.split(b"\n"):
        if not rec:
            continue
        parts = rec.split(b"\0", 2)
        if len(parts) != 3:
            continue
        out.append((parts[0].decode(errors="replace"), int(parts[1]), parts[2].decode(errors="replace")))
    return out


def mask_excluded(text: str, excl: list[re.Pattern]) -> str:
    """The line with every excludeLines span blanked, so a token INSIDE an encoded span (a data: URI, a long base64
    run, a lockfile integrity hash) is skipped while the plain text BESIDE it is still matched. Spans are found on the
    original line (one pattern never sees another's mask); each character of a span becomes '_' when it is a word
    character and a space otherwise, so a deny token next to a span keeps the word boundary it had."""
    spans = [(m.start(), m.end()) for e in excl for m in e.finditer(text) if m.end() > m.start()]
    if not spans:
        return text
    out = list(text)
    for s, e in spans:
        for i in range(s, e):
            out[i] = "_" if (out[i].isalnum() or out[i] == "_") else " "
    return "".join(out)


def scan(root: str, pol: dict, client: str | None) -> list[str]:
    allow = [glob_to_regex(a["path"]) for a in pol.get("allow", [])]
    excl = [re.compile(p) for p in pol.get("excludeLines", [])]
    files = [f for f in git(root, "ls-files", "-z").stdout.decode(errors="replace").split("\0") if f]
    hits: list[str] = []

    def skipped(path: str) -> bool:
        if client is not None and path.startswith(f"client/{client}/"):
            return True
        return any(r.match(path) for r in allow)

    # Rule (a) / client mode's other-client rule.
    tops = sorted({f.split("/")[1] if f.count("/") >= 2 else f for f in files if f.startswith("client/")})
    if client is None and tops:
        hits.append(f"client/:-: a top-level client/ directory is not allowed on base "
                    f"(an accidental reverse merge?): {', '.join(tops)[:CUT]}")
    elif client is not None:
        others = [t for t in tops if t != client]
        if others:
            hits.append(f"client/:-: only client/{client}/ belongs on this branch, found: {', '.join(others)[:CUT]}")

    def in_scope(path: str) -> bool:
        if path.startswith("client/") and not (client is not None and path.startswith(f"client/{client}/")):
            return True  # already failed by rule (a); still held to rule (b)
        return not skipped(path)

    rules: list[tuple[str, str, str, re.Pattern]] = []
    for d in pol["deny"]:
        rules.append(("-E", d["pattern"], d["why"], re.compile(d["pattern"])))
    owner = pol.get("ownerSupplied", {})
    for name in owner.get("legalNames", []):
        rules.append(("-F", name, "owner-supplied legal name", re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)")))
    for dom in owner.get("domains", []):
        rules.append(("-F", dom, "owner-supplied domain", re.compile(r"(?<!\w)" + re.escape(dom) + r"(?!\w)")))

    for _flag, _pat, why, rx in rules:
        for f in files:
            if in_scope(f) and rx.search(f):
                hits.append(f"{f}:-: {why} (in the path)")
    seen = set()
    for flag, pat, why, rx in rules:
        for path, n, text in _grep(root, flag, pat):
            if not in_scope(path) or not rx.search(mask_excluded(text, excl)):
                continue
            key = (path, n, why)
            if key in seen:
                continue
            seen.add(key)
            hits.append(f"{path}:{n}: {why}: {text.strip()[:CUT]}")
    return hits


def run(root: str, policy_path: str, ref: str | None, report: bool, out=sys.stdout) -> int:
    try:
        pol = load_policy(policy_path)
        client = resolve_mode(root, ref)
        hits = scan(root, pol, client)
    except (PolicyError, RefError) as e:
        print(f"check_client_content: {e}", file=out)
        return 2
    mode = f"client mode (client/{client}/ skipped)" if client else "base mode"
    for h in hits:
        print(h, file=out)
    print(f"check_client_content: {mode}, {len(hits)} hit(s){' (report only)' if report and hits else ''}", file=out)
    if hits and not report:
        return 1
    return 0


# ---------------------------------------------------------------------- selftest

def _literal_tokens(pol: dict) -> list[str]:
    toks = []
    for d in pol["deny"]:
        lit = d["pattern"].replace("\\b", "")
        if re.fullmatch(r"[A-Za-z0-9_]+", lit):
            toks.append(lit)
    return toks


def selftest(policy_path: str) -> int:
    import io
    pol = load_policy(policy_path)
    toks = _literal_tokens(pol)
    if not toks:
        print("selftest: no deny pattern reduces to a literal word to plant")
        return 2
    tok = toks[0]
    legal = "Example Mercantile Trust Company"
    failures: list[str] = []
    tmp = tempfile.mkdtemp(prefix="ccc-selftest-")
    try:
        def w(rel: str, text: str):
            p = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)

        b64 = ("A" * 120) + "+" + tok + "+" + ("Q" * 120)
        tpol = {
            "contract": CONTRACT,
            "deny": pol["deny"],
            "ownerSupplied": {"legalNames": [legal], "domains": [], "note": "selftest"},
            "excludeLines": pol.get("excludeLines", []),
            "allow": [{"path": "svc/db/migration/V9__pinned.sql", "why": "pinned"},
                      {"path": "docs/rfp/**", "why": "rfp"},
                      {"path": "policy.json", "why": "this file"}],
        }
        w("policy.json", json.dumps(tpol))
        w("src/A.java", f"class A {{ // owned by {tok}\n}}\n")                          # 1 hit
        w(f"config/application-{tok}.yml", "x: 1\n")                                    # 2 path hit
        w("web/uri.html", f'<img src="data:image/png;base64,iVBOR+{tok}+AAAA">\n')       # 3 skip
        w("web/rec.html", f'<script id="r" type="application/octet-stream">{b64}</script>\n')  # 4 skip
        w("web/lock.json", f'  "integrity": "sha512-abc+{tok}/xyz==",\n')                # 5 skip
        w("web/uri_beside.html", f'<img src="data:image/png;base64,iVBORw0KGgo="> made for {tok}\n')  # 3a hit
        w("web/rec_beside.txt", ("Q" * 200) + f" {tok} \n")                              # 4a hit
        w("web/lock_beside.json", f'  "integrity": "sha512-abc+xyz==", "by": "{tok}",\n')  # 5a hit
        w("docs/prose.md", f"This was written for {tok} only.\n")                       # 6 hit
        w("svc/db/migration/V9__pinned.sql", f"-- {tok}\n")                              # 7 allowed
        w("svc/db/migration/V10__new.sql", f"-- {tok}\n")                                # 8 hit
        w("docs/branches.md", f"see claude/{tok.lower()}-x\n")                           # 9 no hit
        w("docs/rfp/scorecard.md", f"{tok} scorecard\n")                                 # 10 allowed
        w("docs/legal.md", f"Signed by {legal}.\nAn {legal.split()[0]} only.\n")         # 13
        for i, t in enumerate(toks[1:], start=2):
            w(f"src/T{i}.java", f"// {t}\n")
        subprocess.run(["git", "init", "-q", tmp], check=True)
        git(tmp, "add", "-A")
        git(tmp, "-c", "user.email=selftest@example.invalid", "-c", "user.name=selftest",
            "commit", "-q", "-m", "fixtures")
        git(tmp, "branch", "-q", "client/acme")
        git(tmp, "branch", "-q", "product/base")
        tp = os.path.join(tmp, "policy.json")

        def hits_for(ref=None):
            return scan(tmp, load_policy(tp), resolve_mode(tmp, ref))

        h = hits_for()

        def has(prefix):
            return any(x.startswith(prefix) for x in h)

        def expect(cond, label):
            if not cond:
                failures.append(label)

        expect(has("src/A.java:1:"), "1 a Java comment with the token is a hit")
        expect(has(f"config/application-{tok}.yml:-:"), "2 a path with the token is a hit")
        expect(not has("web/uri.html"), "3 a data: URI line is skipped")
        expect(not has("web/rec.html"), "4 a 200-character base64 run is skipped")
        expect(not has("web/lock.json"), "5 a lockfile integrity hash is skipped")
        expect(has("web/uri_beside.html:1:"), "3a a token in plain text after a short data: URI is a hit")
        expect(has("web/rec_beside.txt:1:"), "4a a token after a 200-character base64 run on the same line is a hit")
        expect(has("web/lock_beside.json:1:"), "5a a token beside a lockfile integrity hash is a hit")
        expect(has("docs/prose.md:1:"), "6 a prose line is a hit")
        expect(not has("svc/db/migration/V9__pinned.sql"), "7 a pinned migration is allowed")
        expect(has("svc/db/migration/V10__new.sql:1:"), "8 an unpinned migration is a hit")
        expect(not has("docs/branches.md"), "9 a lower-case claude/<token>-x ref is no hit")
        expect(not has("docs/rfp/"), "10 docs/rfp/ is allowed")
        expect(has("docs/legal.md:1:"), "13 an owner-supplied legal name is a hit")
        expect(not has("docs/legal.md:2:"), "13 its first word alone is no hit")
        for i, t in enumerate(toks[1:], start=2):
            expect(has(f"src/T{i}.java:1:"), f"every deny pattern is a hit (pattern {i})")
        expect(not has("client/"), "base mode with no client/ directory has no rule (a) hit")

        # 11: a top-level client/ directory in base mode fails.
        w("client/acme/notes.md", f"{tok} overlay notes\n")
        w("client/other/x.md", "other client\n")
        git(tmp, "add", "-A")
        git(tmp, "-c", "user.email=selftest@example.invalid", "-c", "user.name=selftest",
            "commit", "-q", "-m", "client")
        h = hits_for("product/base")
        expect(has("client/:-:"), "11 a top-level client/ directory fails in base mode")
        # 12: client mode skips client/<name>/, still hits outside it, fails client/<other>/.
        h = hits_for("client/acme")
        expect(not has("client/acme/"), "12 client mode skips client/<name>/")
        expect(has("docs/prose.md:1:"), "12 client mode still hits outside client/<name>/")
        expect(has("client/:-: only client/acme/"), "12 client mode fails another client/<other>/")

        # exit codes
        buf = io.StringIO()
        expect(run(tmp, tp, None, False, buf) == 1, "a hit exits 1")
        expect(run(tmp, tp, None, True, buf) == 0, "--report exits 0")
        expect(run(tmp, tp, "no/such/ref", True, buf) == 2, "an unresolved --ref exits 2")
        w("bad.json", "{not json")
        expect(run(tmp, os.path.join(tmp, "bad.json"), None, True, buf) == 2, "a policy that does not parse exits 2")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for f in failures:
        print(f"selftest FAIL: {f}")
    print(f"check_client_content selftest: {'FAIL' if failures else 'PASS'} "
          f"({len(failures)} failure(s), {len(toks)} deny pattern(s) planted)")
    return 1 if failures else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ref")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--policy", default=DEFAULT_POLICY)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        try:
            return selftest(a.policy)
        except PolicyError as e:
            print(f"check_client_content: {e}")
            return 2
    root = git(HERE, "rev-parse", "--show-toplevel").stdout.decode().strip()
    return run(root, a.policy, a.ref, a.report)


if __name__ == "__main__":
    sys.exit(main())
