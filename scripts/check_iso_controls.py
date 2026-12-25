#!/usr/bin/env python3
"""
U5 lane b: the ISO/IEC 27001 / 42001 control map (docs/ISO-CONTROLS.md) is complete and honest. Standard library only.

  python3 scripts/check_iso_controls.py             # exit 0 clean, 1 with one `docs/ISO-CONTROLS.md:<line>: <reason>` each
  python3 scripts/check_iso_controls.py --selftest  # plants each failure in an in-memory copy

It checks:
  * each part's control ids are EXACTLY the pinned set, in order, with no duplicate;
  * owner in PRODUCT / BANK / SHARED, status in EVIDENCED / PARTLY_EVIDENCED / NOT_EVIDENCED;
  * the label is at most eight words;
  * every evidence token resolves: a path exists (its `:line` within the file, its `§n` a `## n.` heading), an
    `e2e_*` suite has scripts/<name>.py, a `ci:<job>` is a job of a workflow under .github/workflows;
  * an EVIDENCED row carries an executable token: a suite registered in scripts/run_regression.py, a scripts/<x>.py
    a workflow `run:` line names, or a CI job (documentation alone caps a row at PARTLY_EVIDENCED);
  * a NOT_EVIDENCED row cites nothing and says in its note who holds the evidence.
A map that passes is consistent, not correct: whether a cited suite proves a control is a reviewer's judgement.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC = "docs/ISO-CONTROLS.md"
PART_27001 = "## ISO/IEC 27001:2022 Annex A"
PART_42001 = "## ISO/IEC 42001:2023 Annex A"


def _ids(prefix, ranges):
    return [f"{prefix}{a}.{n}" for a, lo, hi in ranges for n in range(lo, hi + 1)]


IDS_27001 = _ids("", [(5, 1, 37), (6, 1, 8), (7, 1, 14), (8, 1, 34)])
IDS_42001 = (_ids("A.", [(2, 2, 4), (3, 2, 3), (4, 2, 6), (5, 2, 5)]) + _ids("A.6.", [(1, 2, 3), (2, 2, 8)])
             + _ids("A.", [(7, 2, 6), (8, 2, 5), (9, 2, 4), (10, 2, 4)]))
OWNERS = {"PRODUCT", "BANK", "SHARED"}
STATUSES = {"EVIDENCED", "PARTLY_EVIDENCED", "NOT_EVIDENCED"}
HEADER = "| Control | Label | Owner | Status | Evidence | Note |"
HOLDER = re.compile(r"\b(bank|hosting provider|vendor|HR|holds?)\b", re.I)


class Facts:
    """What the tokens resolve against, read once from the tree."""

    def __init__(self, root):
        self.root = root
        reg = open(os.path.join(root, "scripts", "run_regression.py"), encoding="utf-8").read()
        lane = re.search(r"^LANE_SUITES\s*=\s*\[(.*?)^\]", reg, re.M | re.S)
        self.registered = set(re.findall(r'^\s+\("(e2e_[a-z0-9_]+)"', reg, re.M))
        if lane:
            self.registered |= set(re.findall(r'"(e2e_[a-z0-9_]+)"', lane.group(1)))
        self.jobs, self.ci_scripts = set(), set()
        wf = os.path.join(root, ".github", "workflows")
        for name in sorted(os.listdir(wf)) if os.path.isdir(wf) else []:
            if not name.endswith((".yml", ".yaml")):
                continue
            text = open(os.path.join(wf, name), encoding="utf-8").read()
            m = re.search(r"^jobs:\s*\n(.*)", text, re.M | re.S)
            if m:
                self.jobs |= set(re.findall(r"^  ([A-Za-z0-9_-]+):\s*$", m.group(1), re.M))
            self.ci_scripts |= set(re.findall(r"python3?\s+(scripts/[A-Za-z0-9_]+\.py)", text))

    def path(self, rel):
        return os.path.join(self.root, *rel.split("/"))


def parse(text):
    """{part: [(lineno, cells)]} for the two parts' tables, plus structural problems."""
    parts, probs, cur = {PART_27001: [], PART_42001: []}, [], None
    seen_header = set()
    for n, line in enumerate(text.split("\n"), 1):
        if line.startswith("## "):
            cur = line.strip() if line.strip() in parts else None
            continue
        if cur is None or not line.startswith("|"):
            continue
        if line.strip() == HEADER:
            seen_header.add(cur)
            continue
        if re.fullmatch(r"\|(\s*-+\s*\|)+", line.strip()):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 6:
            probs.append((n, f"a row has {len(cells)} cells, want 6 ({HEADER})"))
            continue
        parts[cur].append((n, cells))
    for p in parts:
        if p not in seen_header:
            probs.append((0, f"the part {p!r} or its header {HEADER} is missing"))
    return parts, probs


def tokens(cell):
    rest = re.sub(r"`[^`]*`", "", cell).strip()
    return re.findall(r"`([^`]+)`", cell), rest


def check_token(tok, facts):
    """(problem or None, executable)."""
    if tok.startswith("ci:"):
        job = tok[3:]
        return (None if job in facts.jobs else f"{tok}: no such job in .github/workflows"), job in facts.jobs
    if re.fullmatch(r"e2e_[a-z0-9_]+", tok):
        if not os.path.isfile(facts.path(f"scripts/{tok}.py")):
            return f"{tok}: no scripts/{tok}.py", False
        return None, tok in facts.registered
    m = re.fullmatch(r"([A-Za-z0-9_./-]+?)(?::(\d+)|§(\d+))?", tok)
    if not m:
        return f"{tok}: not a path, an e2e_* suite or a ci:<job>", False
    rel, line, sec = m.group(1), m.group(2), m.group(3)
    p = facts.path(rel)
    if not os.path.exists(p):
        return f"{tok}: {rel} does not exist", False
    if line:
        if not os.path.isfile(p):
            return f"{tok}: a line of a directory", False
        count = open(p, encoding="utf-8", errors="replace").read().count("\n") + 1
        if int(line) < 1 or int(line) > count:
            return f"{tok}: line {line} is past the end of {rel} ({count} lines)", False
    if sec:
        body = open(p, encoding="utf-8", errors="replace").read() if os.path.isfile(p) else ""
        if not re.search(r"^##\s+%s\.\s" % sec, body, re.M):
            return f"{tok}: {rel} has no section {sec}", False
    return None, rel in facts.ci_scripts


def lint_text(text, facts):
    out = []
    parts, probs = parse(text)
    out += probs
    for part, want in ((PART_27001, IDS_27001), (PART_42001, IDS_42001)):
        rows = parts[part]
        got = [cells[0] for _, cells in rows]
        dup = sorted({i for i in got if got.count(i) > 1})
        if dup:
            out.append((rows[0][0] if rows else 0, f"{part[3:]}: duplicate control(s) {dup}"))
        missing = [i for i in want if i not in got]
        extra = [i for i in got if i not in want]
        if missing:
            out.append((0, f"{part[3:]}: missing control(s) {missing}"))
        if extra:
            out.append((0, f"{part[3:]}: control(s) not in the pinned set {sorted(set(extra))}"))
        if not dup and not missing and not extra and got != want:
            out.append((0, f"{part[3:]}: controls out of order"))
        for n, (cid, label, owner, status, evidence, note) in rows:
            if len(label.split()) > 8:
                out.append((n, f"{cid}: the label has {len(label.split())} words (at most eight, our own words)"))
            if not label:
                out.append((n, f"{cid}: no label"))
            if owner not in OWNERS:
                out.append((n, f"{cid}: owner {owner!r} is not one of {sorted(OWNERS)}"))
            if status not in STATUSES:
                out.append((n, f"{cid}: status {status!r} is not one of {sorted(STATUSES)}"))
            toks, rest = tokens(evidence)
            if rest:
                out.append((n, f"{cid}: evidence holds text outside backticked tokens ({rest!r})"))
            executable = False
            for tok in toks:
                prob, ex = check_token(tok, facts)
                if prob:
                    out.append((n, f"{cid}: {prob}"))
                executable = executable or ex
            if status == "EVIDENCED" and not executable:
                out.append((n, f"{cid}: EVIDENCED needs an executable token (a registered suite, a script CI runs, "
                               "or a CI job); documentation alone is PARTLY_EVIDENCED"))
            if status == "PARTLY_EVIDENCED" and not toks:
                out.append((n, f"{cid}: PARTLY_EVIDENCED cites nothing"))
            if status == "NOT_EVIDENCED":
                if toks or evidence:
                    out.append((n, f"{cid}: NOT_EVIDENCED cites nothing (it cites {evidence!r})"))
                if not HOLDER.search(note):
                    out.append((n, f"{cid}: a NOT_EVIDENCED note names who holds the evidence"))
    return out


def lint(root=ROOT):
    return lint_text(open(os.path.join(root, *DOC.split("/")), encoding="utf-8").read(), Facts(root))


def _row(text, cid):
    m = re.search(r"^\| %s \|.*$" % re.escape(cid), text, re.M)
    if not m:
        raise AssertionError(f"selftest: no row {cid}")
    return m


def _edit(cid, fn):
    def f(text):
        m = _row(text, cid)
        cells = [c.strip() for c in m.group(0).strip().strip("|").split("|")]
        fn(cells)
        return text[:m.start()] + "| " + " | ".join(cells) + " |" + text[m.end():]
    return f


def _drop(cid):
    def f(text):
        m = _row(text, cid)
        return text[:m.start()] + text[m.end() + 1:]
    return f


def _dup(cid):
    def f(text):
        m = _row(text, cid)
        return text[:m.end()] + "\n" + m.group(0) + text[m.end():]
    return f


def _extra(after, new):
    def f(text):
        m = _row(text, after)
        return text[:m.end()] + "\n" + m.group(0).replace(f"| {after} |", f"| {new} |", 1) + text[m.end():]
    return f


def _set(i, v):
    return lambda cells: cells.__setitem__(i, v)


PLANTS = [  # (what, a substring the plant's own rule must report, the plant)
    ("a missing id", "missing control(s) ['8.12']", _drop("8.12")),
    ("an extra id", "not in the pinned set ['8.35']", _extra("8.34", "8.35")),
    ("a duplicate", "duplicate control(s) ['A.6.2.4']", _dup("A.6.2.4")),
    ("a bad status", "status 'DONE' is not one of", _edit("8.7", _set(3, "DONE"))),
    ("a bad owner", "owner 'VENDOR' is not one of", _edit("8.7", _set(2, "VENDOR"))),
    ("EVIDENCED with doc-only evidence", "EVIDENCED needs an executable token", _edit("8.26", _set(3, "EVIDENCED"))),
    ("a missing path", "does not exist",
     _edit("8.24", _set(4, "`helix-common/src/main/java/com/helix/common/util/NoSuchCipher.java`"))),
    ("a line past the end of a file", "is past the end", _edit("8.26", _set(4, "`CLAUDE.md:999999`"))),
    ("an unknown suite", "no scripts/", _edit("8.7", _set(4, "`e2e_no_such_suite`"))),
    ("an unknown job", "no such job", _edit("8.8", _set(4, "`ci:no-such-job`"))),
    ("NOT_EVIDENCED with evidence", "NOT_EVIDENCED cites nothing", _edit("6.3", _set(4, "`e2e_smoke`"))),
    ("a long label", "(at most eight, our own words)",
     _edit("5.1", _set(1, "a label of far more than eight of our own words"))),
    ("an unregistered suite as the only evidence", "EVIDENCED needs an executable token",
     _edit("8.32", _set(4, "`e2e_flyway_migration`"))),
    ("a section that does not exist", "has no section", _edit("8.13", _set(4, "`docs/DEPLOYMENT-HA-DR.md§42`"))),
    ("a NOT_EVIDENCED note naming no holder", "names who holds the evidence", _edit("7.1", _set(5, "Nothing here."))),
]


def selftest(root=ROOT):
    facts = Facts(root)
    text = open(os.path.join(root, *DOC.split("/")), encoding="utf-8").read()
    fails = 0
    clean = lint_text(text, facts)
    ok = not clean
    fails += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  the shipped map passes ({len(clean)} problems)")
    for n, r in clean[:10]:
        print(f"        {DOC}:{n}: {r}")
    for what, want, plant in PLANTS:
        got = lint_text(plant(text), facts)
        hit = [r for _, r in got if want in r]
        ok = bool(hit)
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  plant ({what}) is reported" + (f": {hit[0]}" if ok else
                                                                             f" (expected a reason containing {want!r}; "
                                                                             f"got {[r for _, r in got]})"))
    print(f"check_iso_controls selftest: {1 + len(PLANTS) - fails} passed, {fails} failed")
    return 0 if fails == 0 else 1


def main(argv):
    if "--selftest" in argv:
        return selftest()
    probs = lint()
    for n, r in probs:
        print(f"{DOC}:{n}: {r}")
    print(f"check_iso_controls: {len(IDS_27001)} + {len(IDS_42001)} controls, {len(probs)} problems")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
