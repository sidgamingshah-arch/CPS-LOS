"""Tighten a section's structural contract from what a live model actually writes.

    make structure

No arguments. Point it at a local stack with real drafted memos and it reports,
per section and per constraint the contract does NOT yet declare, whether every
draft agreed (PIN — safe to add), whether they differed (VARIES — adding it would
fire on correct output), or whether there are too few drafts to say (NO EVIDENCE).
Then it prints the `checks` JSON to paste into the section's prompt master.

Eleven sections carry a contract already (ADR-0018), pinned as far as each
section's own PROMPT licenses. This answers the different and larger question:
what does a real model reliably produce? Only drafts can answer that, which is why
this is a separate tool and not a test.

IT CHANGES NOTHING, and it never proposes REMOVING a constraint. What the bank
mandates is a credit-format decision that a sample of drafts cannot license;
what a model reliably delivers is the only thing measured here. Every proposal
goes through the masters workbench under maker-checker like any other change.

A draft from the OFFLINE stand-in provider is treated as an ANOMALY, not a normal
condition: the stand-in writes generic prose and no tables, so its drafts cannot
support any constraint, and a run that produced them means the model is not
configured (`CAM_LLM_PROVIDER` / the key named by `CAM_GENAI_API_KEY_ENV`) rather
than that the sections are unpinnable. The report says so at the top instead of
quietly returning nothing.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from cam.common import structure  # noqa: E402

# Below this many usable drafts, agreement is coincidence rather than evidence.
# One draft agreeing with itself is not a finding.
MIN_DRAFTS = 3

# The walkthrough password, which only exists when the stack runs with
# CAM_DEV_MODE=1. Named here so the script needs no arguments locally; a real
# deployment has no such account and the sign-in fails with a 401 the caller can
# read, which is the right outcome — better than this script inventing a token.
DEV_PASSWORD = "Demo#2026"

# Every way a contract can already speak about a table's columns / rows. An exact
# pin is refused beside ANY of them, so a candidate is only open when none is set.
COLUMN_FORMS = ("columns", "columns_start", "columns_end", "column_count")
ROW_FORMS = ("rows", "rows_required", "rows_prefixed", "row_count", "min_rows")


class Api:
    def __init__(self, base: str, token: str = ""):
        self.base, self.token = base.rstrip("/"), token

    def __call__(self, path: str, method: str = "GET", body: dict | None = None):
        req = urllib.request.Request(self.base + path, method=method)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, data, timeout=60) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> {e.code}: {e.read()[:300].decode(errors='replace')}")
        except urllib.error.URLError as e:
            raise SystemExit(f"cannot reach {self.base}: {e.reason}")


def collect(api: Api, limit: int) -> tuple[dict[str, list[str]], Counter]:
    """section_code -> the bodies a REAL model drafted for it, plus a tally of
    what was skipped and why (so a thin report explains itself)."""
    bodies: dict[str, list[str]] = {}
    skipped: Counter = Counter()

    runs = api("/api/runs")
    runs = runs if isinstance(runs, list) else runs.get("runs", [])
    for run in runs[:limit]:
        if not run.get("cam_id"):
            skipped["run had no memo assembled"] += 1
            continue
        detail = api(f"/api/runs/{run['id']}")
        cam = api(f"/api/cams/{run['cam_id']}")
        content = {s["section_code"]: s.get("content") or "" for s in cam.get("sections", [])}
        for job in detail.get("sections", []):
            verdict = (job.get("checks") or {}).get("structure")
            if verdict is None:
                continue  # no structural contract on this section
            if verdict.get("drafted_offline"):
                skipped["draft came from the offline stand-in"] += 1
                continue
            body = content.get(job["section_code"], "")
            if not body.strip():
                skipped["section had no content"] += 1
                continue
            bodies.setdefault(job["section_code"], []).append(body)
    return bodies, skipped


# --------------------------------------------------------------- the candidates
class Finding(NamedTuple):
    """One constraint the contract does not declare, and what the drafts say.

    `field`/`table`/`value` are what a PIN would SET, carried on the finding so
    the pasteable JSON is built from the same numbers the table printed rather
    than re-derived from the drafts a second time.
    """
    name: str
    verdict: str                      # PIN | VARIES | NO EVIDENCE
    detail: str
    table: int | None = None          # index into table_specs, None = section level
    field: str = ""                   # "" = pinnable in principle but not expressible
    value: object = None


def _tables(bodies: list[str]) -> list[list[dict]]:
    return [structure.parse_tables(b) for b in bodies]


def _agree(values: list) -> tuple[bool, list]:
    """Whether every draft produced the same thing, and the distinct values seen.
    Lists are compared as tuples so they can go in a set."""
    seen = {json.dumps(v, sort_keys=True) for v in values}
    return len(seen) == 1, [json.loads(v) for v in sorted(seen)]


def propose(code: str, bodies: list[str], declared: dict,
            min_drafts: int = MIN_DRAFTS) -> list[Finding]:
    """Every constraint this section does NOT already declare, with what the drafts
    say about it. Only ever suggests ADDING one: what the bank mandates is a
    credit-format decision a sample of drafts cannot license."""
    out: list[Finding] = []
    tables = _tables(bodies)
    specs = declared.get("table_specs") or []

    def note(name: str, agreed: bool, distinct: list, render=lambda v: v,
             *, table: int | None = None, field: str = "", value=None) -> None:
        if len(bodies) < min_drafts:
            out.append(Finding(name, "NO EVIDENCE",
                               f"only {len(bodies)} usable draft(s), need {min_drafts}"))
        elif agreed:
            out.append(Finding(name, "PIN", f"all {len(bodies)} drafts: {render(distinct[0])}",
                               table=table, field=field,
                               value=distinct[0] if value is None else value))
        else:
            shown = " | ".join(str(render(d))[:70] for d in distinct[:3])
            out.append(Finding(name, "VARIES",
                               f"{len(distinct)} distinct across {len(bodies)}: {shown}"))

    if declared.get("tables") is None:
        note("tables", *_agree([len(t) for t in tables]), field="tables")

    for i in range(max((len(t) for t in tables), default=0)):
        present = [t[i] for t in tables if len(t) > i]
        if len(present) < len(bodies):
            continue  # not every draft has this table; a count check comes first
        spec = specs[i] if i < len(specs) else {}
        # An EXACT pin is illegal beside any weaker form of the same constraint —
        # the API refuses `rows` next to `min_rows` as redundant-or-contradictory.
        # So a candidate is open only when NOTHING about that axis is declared;
        # checking just `columns`/`columns_end` proposed contracts the API would
        # reject, which reads as a proposal and behaves as a trap.
        if not any(spec.get(k) is not None and spec.get(k) != []
                   for k in COLUMN_FORMS):
            note(f"table {i + 1} columns", *_agree([t["header"] for t in present]),
                 table=i, field="columns")
        if not any(spec.get(k) is not None and spec.get(k) != []
                   for k in ROW_FORMS):
            note(f"table {i + 1} rows",
                 *_agree([[r[0] if r else "" for r in t["rows"]] for t in present]),
                 table=i, field="rows")
        if spec.get("decimals") is None and declared.get("decimals") is None:
            places = []
            for t in present:
                seen = {structure.decimal_places(c)
                        for r in t["rows"] for c in r[1:]}
                seen.discard(None)
                places.append(sorted(seen))
            # A single decimal place across every figure is the only pinnable
            # form. Two different ones in one table means the column mixes units,
            # and NONE at all means the table holds no figures — a ratings or
            # attachments table — where the candidate does not apply rather than
            # agreeing vacuously. "PIN: []" told the reader nothing.
            if any(places):
                note(f"table {i + 1} decimals", *_agree(places), table=i,
                     field="decimals" if all(len(x) == 1 for x in places) else "",
                     value=places[0][0] if len(places[0]) == 1 else None)
        if not (spec.get("no_empty_cells") or declared.get("no_empty_cells")):
            blanks = [sum(1 for r in t["rows"] for c in r[1:] if not c) for t in present]
            note(f"table {i + 1} empty cells", *_agree(blanks),
                 render=lambda n: "none" if n == 0 else f"{n} blank cell(s)",
                 table=i, field="no_empty_cells" if blanks and blanks[0] == 0 else "",
                 value=True)

    if declared.get("max_extra_lines") is None:
        counts = []
        for b in bodies:
            counts.append(sum(1 for line in b.split("\n")
                              if line.strip() and not line.strip().startswith("|")
                              and not line.strip().startswith("#")
                              and not structure.is_separator(line)))
        agreed, _distinct = _agree(counts)
        if len(bodies) < min_drafts:
            out.append(Finding("max_extra_lines", "NO EVIDENCE",
                               f"only {len(bodies)} usable draft(s), need {min_drafts}"))
        else:
            # a CAP does not need every draft to agree — it needs a ceiling the
            # drafts stay under, which is a weaker and more useful claim
            out.append(Finding("max_extra_lines", "PIN",
                               f"highest seen across {len(bodies)} drafts: {max(counts)}"
                               + ("" if agreed else f" (range {min(counts)}-{max(counts)})"),
                               field="max_extra_lines", value=max(counts)))
    return out


def as_checks(findings: list[Finding], declared: dict) -> dict:
    """The PIN findings, merged onto the section's existing contract.

    Emitted so the output is something to PASTE rather than something to
    transcribe: the workbench's structural-contract box and the workbook's
    `checks` cell both take exactly this JSON. Declared values are never
    overwritten — a finding only exists for a field the contract left open.
    """
    proposal = json.loads(json.dumps(declared))       # never mutate the caller's
    specs = proposal.setdefault("table_specs", [])
    for f in findings:
        if f.verdict != "PIN" or not f.field:
            continue
        if f.table is None:
            proposal[f.field] = f.value
            continue
        while len(specs) <= f.table:
            specs.append({})
        specs[f.table][f.field] = f.value
    if not specs:
        proposal.pop("table_specs", None)
    # a contract is only ever emitted with the verifier on; the API refuses one
    # declared with `structure` off, and a paste that would be rejected is not a
    # proposal, it is a trap
    if structure.declares_a_check(proposal):
        proposal["structure"] = True
    return proposal


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    # Every argument has a working default so `make structure` needs nothing. The
    # credentials fall back to the environment and then to the walkthrough
    # password, which only exists in dev mode — on a real deployment the sign-in
    # fails loudly rather than this script guessing.
    p.add_argument("--base", default=os.environ.get("CAM_BASE_URL", "http://localhost:8092"))
    p.add_argument("--user", default=os.environ.get("CAM_ANALYSE_USER", "analyst1"))
    p.add_argument("--password",
                   default=os.environ.get("CAM_DEV_PASSWORD", DEV_PASSWORD))
    p.add_argument("--token", default=os.environ.get("CAM_ANALYSE_TOKEN", ""),
                   help="a bearer token, instead of signing in")
    p.add_argument("--runs", type=int, default=50, help="how many recent runs to read")
    p.add_argument("--min-drafts", type=int, default=MIN_DRAFTS,
                   help=f"drafts that must agree before a constraint is proposed "
                        f"(default {MIN_DRAFTS})")
    p.add_argument("--no-json", action="store_true",
                   help="skip the pasteable `checks` JSON and print only the table")
    args = p.parse_args()

    api = Api(args.base, args.token)
    if not args.token:
        api.token = Api(args.base)("/api/auth/token", "POST",
                                   {"username": args.user, "password": args.password})["access_token"]

    sections = {s["section_code"]: s
                for s in json.loads((ROOT / "seed" / "sections.json").read_text())}
    bodies, skipped = collect(api, args.runs)
    contracted = [c for c, s in sections.items() if (s.get("checks") or {}).get("structure")]

    print(f"read the {args.runs} most recent run(s) from {args.base}")

    # The model not being configured is an ANOMALY here, not a normal condition:
    # this tool exists to measure what a live model writes. Saying so at the top,
    # loudly, beats a thin report the reader has to diagnose.
    offline = skipped.get("draft came from the offline stand-in", 0)
    if offline:
        print(f"\n!! {offline} draft(s) came from the OFFLINE STAND-IN and cannot support any\n"
              f"   constraint — the stand-in writes generic prose and no tables. Set\n"
              f"   CAM_LLM_PROVIDER (anthropic | openai | azure) and the key named by\n"
              f"   CAM_GENAI_API_KEY_ENV, regenerate, and run this again.")
    other = {r: n for r, n in skipped.items() if r != "draft came from the offline stand-in"}
    if other:
        print("\nnot counted as evidence:")
        for reason, n in sorted(other.items(), key=lambda kv: -kv[1]):
            print(f"  {n:4}  {reason}")

    usable = {c: bodies.get(c, []) for c in contracted}
    if not any(usable.values()):
        print("\nNothing to measure: no section with a contract was drafted by a live model\n"
              "in these runs. Nothing here can be tightened on this evidence.")
        return 0

    proposals: dict[str, dict] = {}
    print()
    for code in contracted:
        drafts = usable[code]
        print(f"── {code}  ({len(drafts)} usable draft(s))")
        if not drafts:
            print("     NO EVIDENCE — not drafted by a live model in these runs\n")
            continue
        rows = propose(code, drafts, sections[code]["checks"], args.min_drafts)
        for f in rows:
            print(f"     {f.verdict:12} {f.name:26} {f.detail}")
        if not rows:
            print("     already pins everything this tool knows how to check")
        pins = [f for f in rows if f.verdict == "PIN" and f.field]
        if pins:
            proposals[code] = as_checks(rows, sections[code]["checks"])
        print()

    print("PIN     = every usable draft agreed; safe to add to the contract\n"
          "VARIES  = the drafts differ; adding it would fire on correct output\n"
          "NO EVIDENCE = too few usable drafts to conclude anything")

    if not proposals:
        print("\nNo new constraint is supported by this evidence. The contracts already pin\n"
              "everything the drafts agree on.")
        return 0

    print(f"\n{len(proposals)} section(s) could be tightened.")
    if args.no_json:
        return 0
    print("\nPaste each block into the section's Checks > structural contract in the\n"
          "masters workbench (or the `checks` cell of the masters workbook). It goes in\n"
          "as a DRAFT and still needs a second approver, like any master change.")
    for code, proposal in proposals.items():
        print(f"\n───── {code}")
        print(json.dumps(proposal, indent=2))
    print("\nA PIN is a proposal from a sample, not a proof: it says these drafts agreed,\n"
          "not that the bank mandates it. Read each one before you paste it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
