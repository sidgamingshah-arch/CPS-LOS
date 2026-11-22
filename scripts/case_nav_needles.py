#!/usr/bin/env python3
"""
case_nav_needles — the case navigator's per-unit label needles (docs/CASE-NAV-PLAN.md §11, P9).

Each unit of the case-navigation round owns ONE JSON file under scripts/case_nav_needles/ so file
ownership stays disjoint:

    { "min": <int>,                                   # the unit's minimum number of REQUIRED needles
      "required": [[<path under frontend/src>, <needle>, <name>], ...],
      "banned":   [[<path under frontend/src>, <needle>, <name>], ...] }

    python3 scripts/case_nav_needles.py                       # every unit, against frontend/src (exit 1 on a failure)
    python3 scripts/case_nav_needles.py --unit=foundation     # one unit
    python3 scripts/case_nav_needles.py --src=/tmp/base/frontend/src --unit=foundation --expect-fail
                                                              # every REQUIRED needle must FAIL on the base

A missing file counts as a failed needle (absent text), never a crash — so `--expect-fail` against the
base proves each needle is new with the unit, and a needle that already passed on the base is reported.
Read-only: it reads source files and makes no HTTP call.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEEDLE_DIR = ROOT / "scripts" / "case_nav_needles"
DEFAULT_SRC = ROOT / "frontend" / "src"


def load_units(unit=None):
    """{unit: spec} for every JSON under scripts/case_nav_needles (or just `unit`). A bad file is reported, not raised."""
    out = {}
    files = sorted(NEEDLE_DIR.glob("*.json")) if unit is None else [NEEDLE_DIR / f"{unit}.json"]
    for f in files:
        try:
            spec = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:  # a missing / malformed unit file is itself a failure
            spec = {"min": 1, "required": [], "banned": [], "_error": f"{f.name}: {e}"}
        spec.setdefault("min", 0)
        spec.setdefault("required", [])
        spec.setdefault("banned", [])
        out[f.stem] = spec
    return out


def _read(src: Path, rel: str):
    try:
        return (src / rel).read_text(encoding="utf-8")
    except Exception:
        return None


def run(src=DEFAULT_SRC, unit=None, expect_fail=False):
    """→ list of (unit, name, ok, detail). Normal mode: required present, banned absent, required count >= min.
    expect_fail: every required needle is ABSENT on `src` (a missing file counts as absent)."""
    src = Path(src)
    results = []
    for u, spec in load_units(unit).items():
        if spec.get("_error"):
            results.append((u, "unit file readable", False, spec["_error"]))
            continue
        if expect_fail:
            for rel, needle, name in spec["required"]:
                text = _read(src, rel)
                present = text is not None and needle in text
                results.append((u, f"[fails on base] {name}", not present,
                                f"{rel} already contains {needle!r} on the base" if present else ""))
            continue
        for rel, needle, name in spec["required"]:
            text = _read(src, rel)
            ok = text is not None and needle in text
            results.append((u, name, ok, "" if ok else (f"{rel} is missing" if text is None else f"{needle!r} not in {rel}")))
        for rel, needle, name in spec["banned"]:
            text = _read(src, rel)
            ok = text is None or needle not in text
            results.append((u, f"[banned] {name}", ok, "" if ok else f"{needle!r} found in {rel}"))
        n = len(spec["required"])
        results.append((u, f"{u}: at least {spec['min']} required needle(s)", n >= int(spec["min"]), f"{n} < {spec['min']}"))
    return results


def main(argv):
    opts = {a.split("=", 1)[0]: (a.split("=", 1)[1] if "=" in a else True) for a in argv if a.startswith("--")}
    src = Path(opts.get("--src") or DEFAULT_SRC)
    unit = opts.get("--unit") if isinstance(opts.get("--unit"), str) else None
    expect_fail = bool(opts.get("--expect-fail"))
    res = run(src, unit, expect_fail)
    bad = [r for r in res if not r[2]]
    for u, name, ok, detail in res:
        print(f"  {'PASS' if ok else 'FAIL'}  [{u}] {name}{'' if ok or not detail else '  — ' + detail}")
    mode = "expect-fail (every required needle absent on the base)" if expect_fail else "present / banned absent"
    print(f"\ncase_nav_needles [{mode}] src={src}: {len(res) - len(bad)} passed, {len(bad)} failed")
    return 1 if bad or not res else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
