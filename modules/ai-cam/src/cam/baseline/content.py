"""The configuration the product SHIPS WITH, loaded from editable data files.

Nothing here is authored in Python. Every default the platform ships — the
document list, the code lists, the industry taxonomy, the sector metrics, the
credit policy checklists, the house style and the agent rules — is a JSON or
Markdown file under ``baseline_data``, so changing a default is editing data,
not code.

**These are the product's fields, not demonstration data.** A bank installing
the platform gets a working configuration: the intake form's pickers are
populated, the CAM format is there, the section prompts are there. Every one of
them is a MASTER (ADR-0003), so an administrator changes any of it later under
maker-checker, and the change is a version with a maker, a checker and a diff.
The baseline is the STARTING POSITION and the database is the source of truth
from the first edit onward — see ADR-0023 and ``cam.baseline.install``.

It used to be a seeder script run by hand, which is why it could not ship: the
script signs in as two named admin accounts that exist only in dev mode, and it
lives in ``scripts/`` which is not in the wheel. A developer who started the
services directly got a platform with nothing published and four silently empty
dropdowns; a real deployment got the same, and had no way to fix it but to run a
repo script against its own gateway.

Loading is strict. A missing file, an unknown reference or a critical document
that is not on the bank's list raises `SeedError` at import, before anything is
installed: a half-installed format is far harder to diagnose than a refusal to
start.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


class SeedError(RuntimeError):
    """The seed data is malformed or internally inconsistent.

    Raised at import, before anything is published: a half-seeded format is far
    harder to diagnose than a seeder that refuses to start.
    """


def _data_dir() -> Path:
    """Where the baseline data files are.

    Two locations, packaged first. A wheel carries the files as
    ``cam/baseline_data`` (see ``[tool.hatch.build.targets.wheel.force-include]``
    in pyproject.toml), so an installed deployment reads them from inside the
    package with no repository present. A source checkout — editable install,
    tests, ``make stack`` — has no packaged copy and reads ``seed/`` at the
    repository root, which is the one place the files are edited.

    One set of files either way. Copying them into the package would give the
    repository two answers to "what does the product ship with", and the copy
    would be the one that shipped.

    ``CAM_BASELINE_DATA_DIR`` overrides both, for a bank that maintains its own
    starting configuration outside the product and wants a fresh environment to
    come up on it. A path that is not a directory is an error rather than a
    silent fall-through to the shipped files — a typo in that variable would
    otherwise install the wrong bank's defaults and look like it worked.
    """
    override = os.environ.get("CAM_BASELINE_DATA_DIR")
    if override:
        path = Path(override).expanduser()
        if not path.is_dir():
            raise SeedError(f"CAM_BASELINE_DATA_DIR points at {path}, which is not a "
                            f"directory")
        return path
    packaged = Path(__file__).resolve().parent.parent / "baseline_data"
    if packaged.is_dir():
        return packaged
    repo = Path(__file__).resolve().parents[3] / "seed"
    if repo.is_dir():
        return repo
    raise SeedError(
        f"baseline data not found: looked in {packaged} (packaged) and {repo} (source "
        f"checkout). A wheel must be built with the force-include entry that puts "
        f"seed/ at cam/baseline_data.")


SEED = _data_dir()


def _json(name: str):
    path = SEED / name
    if not path.exists():
        raise SeedError(f"seed data missing: {path}")
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise SeedError(f"{path}: {exc}") from exc


def _text(name: str) -> str:
    path = SEED / name
    if not path.exists():
        raise SeedError(f"seed data missing: {path}")
    # One canonical trailing newline in the file, none in the prompt: trailing
    # whitespace is invisible on the page and travels into every diff and into
    # the prompt store.
    return path.read_text().rstrip("\n")


# --------------------------------------------------------------- doc types
_DOCTYPES = _json("doctypes.json")

# code -> (name, synonyms, keywords). Keywords drive auto-classification.
# Insertion order is the bank's own order, which is the order the masters UI and
# the completeness panel list them in.
DOCTYPES: dict[str, tuple[str, list[str], list[str]]] = {
    d["code"]: (d["name"], list(d["synonyms"]), list(d["keywords"]))
    for d in _DOCTYPES["doctypes"]}

# What each retired doctype was folded into, so a prompt naming an old code can
# be re-pointed rather than silently losing a source. `None` = no counterpart on
# the bank's list; the prompt keeps the analysis and loses the named source.
SUPERSEDED: dict[str, str | None] = dict(_DOCTYPES["superseded"])

# THE bank's own document list — the types it named. The entries outside it
# carry `on_bank_list: false` to say so. `rac_criteria`, because risk-acceptance
# criteria stopped being a master and became an entity-specific upload
# (ADR-0010), and without a doctype there is nothing to upload a RAC sheet AS.
# Seven more because the retrieval service files each published document it
# fetches as a type (interim report, results announcement, investor
# presentation, earnings call, governance report, credit rating, prospectus).
BANK_DOCUMENT_LIST: list[str] = [d["code"] for d in _DOCTYPES["doctypes"]
                                 if d.get("on_bank_list", True)]

# The documents a full review cannot be written without. Criticality is a
# property OF the bank's list rather than a second list maintained beside it, so
# the template's required set cannot name a document the bank does not have and
# cannot silently keep demanding one the bank withdraws.
CRITICAL_DOCTYPES: list[str] = [d["code"] for d in _DOCTYPES["doctypes"]
                                if d.get("critical")]

if not CRITICAL_DOCTYPES:
    raise SeedError("doctypes.json marks no document critical: a full review with no "
                    "required source would report every transaction as complete")
_off_list = [c for c in CRITICAL_DOCTYPES if c not in BANK_DOCUMENT_LIST]
if _off_list:
    raise SeedError(
        f"critical documents must come from the bank's own document list; {_off_list} "
        "are not on it. Mark the entry `on_bank_list` if the bank has adopted it, or "
        "drop `critical`.")
_dangling = {code: to for code, to in SUPERSEDED.items()
             if to is not None and to not in DOCTYPES}
if _dangling:
    raise SeedError(f"superseded doctypes re-pointed at codes that do not exist: {_dangling}")

# ------------------------------------------------------- document validity
# How long each document type stays current (ADR-0041). An OPTIONAL file: a
# bank's own CAM_BASELINE_DATA_DIR written before this release has none, and a
# later release must be able to add to a starting configuration without breaking
# it (ADR-0023 §3). Absent = no rules shipped, so nothing expires until the bank
# publishes a rule. `no_rule` publishes nothing: it records that a type
# deliberately never expires, so a reviewer can tell "decided" from "forgotten".
_VALIDITY_PATH = SEED / "validities.json"
_VALIDITIES = (_json("validities.json") if _VALIDITY_PATH.exists()
               else {"rules": [], "no_rule": {}})
VALIDITY_RULES: list[dict] = [dict(r) for r in _VALIDITIES.get("rules", [])]
NO_VALIDITY_RULE: dict[str, str] = dict(_VALIDITIES.get("no_rule", {}))

_named = [r.get("doctype_code") for r in VALIDITY_RULES]
_unknown = (sorted(set(_named) - set(DOCTYPES))
            + sorted(set(NO_VALIDITY_RULE) - set(DOCTYPES)))
if _unknown:
    raise SeedError(f"validities.json names document types that do not exist: {_unknown}")
# Two rules for one type: the first installs and the second is skipped as already
# existing, so the file would say one thing and the platform do another.
_twice = sorted({c for c in _named if _named.count(c) > 1})
if _twice:
    raise SeedError(f"validities.json gives these document types more than one rule: {_twice}")
_both = sorted(set(_named) & set(NO_VALIDITY_RULE))
if _both:
    raise SeedError(f"validities.json gives these document types both a rule and no rule: "
                    f"{_both}")

# --------------------------------------------------------------- code lists
# Each list is (name, entries); a dependent list also names its parent, and its
# entries carry the parent code they belong to (products depend on segment).
CODELISTS: list[dict] = [
    {"name": c["name"], "description": c.get("description", ""),
     **({"parent_list": c["parent_list"]} if c.get("parent_list") else {}),
     "entries": [tuple(x for x in (e["code"], e["label"], e.get("parent_code")) if x is not None)
                 for e in c["entries"]]}
    for c in _json("codelists.json")]

PRODUCT_CODES: list[str] = [e[0] for c in CODELISTS if c["name"] == "product"
                            for e in c["entries"]]
SEGMENT_CODES: list[str] = [e[0] for c in CODELISTS if c["name"] == "segment"
                            for e in c["entries"]]

_orphans = sorted({e[2] for c in CODELISTS if c["name"] == "product"
                   for e in c["entries"] if len(e) > 2} - set(SEGMENT_CODES))
if _orphans:
    raise SeedError(f"products declare segments that the segment code list does not "
                    f"carry: {_orphans}")

# ------------------------------------------------------------------- KPIs
_KPIS = _json("kpis.json")

# The bank-wide ratio rows. DELINKED from generation (ADR-0011): the metrics a
# section computes now sit in that section's own industry prompt. Retained for a
# bank that wants the central framework back — see the seeder's KPI step.
CORE_KPIS: list[dict] = _KPIS["core"]

# industry_code -> the sector's own metrics. Only industries the bank has written
# metrics for appear; an industry without them resolves to the generic prompt,
# which is the correct behaviour rather than a gap.
SECTOR_KPIS: dict[str, list[dict]] = _KPIS["sectors"]

# ------------------------------------------------------- policy checklists
# Credit policy IS a master: bank-wide or per exposure country, changed rarely,
# and binding on people other than the memo's author. A 'generic' entry applies
# to every proposal; a country entry adds to it.
GENERIC_POLICY: dict = _json("policies/generic.json")
UAE_POLICY: dict = _json("policies/uae.json")

# ------------------------------------------------------- industry taxonomy
# (sector_code, sector_name, industry_code, industry_name) — the format's SIC
# example is "Transport and Logistics (001) / Aviation (0012)".
INDUSTRIES: list[tuple[str, str, str, str]] = [
    (i["sector_code"], i["sector_name"], i["industry_code"], i["industry_name"])
    for i in _json("industries.json")]

_INDUSTRY_CODES = {i[2] for i in INDUSTRIES}
_unknown_kpi_industries = sorted(set(SECTOR_KPIS) - _INDUSTRY_CODES)
if _unknown_kpi_industries:
    raise SeedError(f"kpis.json defines metrics for industries the taxonomy does not "
                    f"carry: {_unknown_kpi_industries}")

# --------------------------------------------------- house style + agent rules
# Published as a `global` scope prompt and prepended to every section.
GLOBAL_RULES: str = _text("house-style.md")

# One file per checking agent, so the rule a verdict was produced under is
# versioned beside the prompt that produced the draft it judged.
AGENT_RULES: dict[str, str] = {
    path.stem: _text(f"agent-rules/{path.name}")
    for path in sorted((SEED / "agent-rules").glob("*.md"))}

if not AGENT_RULES:
    raise SeedError(f"no agent rules found under {SEED / 'agent-rules'}")
