"""Install the configuration the product ships with, once, on first start.

A bank that installs this platform must be able to use it. Before this module
the masters store came up EMPTY: the intake form showed four silently empty
pickers and a Create button that could never enable, there was no CAM format to
run against, and the only way to fill any of it was to run a repository script
against the running gateway signed in as two dev-mode admin accounts. That made
the product's own defaults a development convenience, which is the wrong
category for them — they are the product's fields.

## What is installed, and what is deliberately not

Everything under ``baseline_data``: the twelve reference code lists (segment,
relationship, exposure country, product, currency, ORR grade, IFRS 9 stage and
the rest), the industry taxonomy, the bank document list, the house standing
rules, the seven agents' rules, the twenty-six section prompts of the CREDIT
APPLICATION — FULL REVIEW format with their industry and product variants, the
sector metric sets, the format itself as a template, the credit policy
checklists, and the document validity rules.

Not installed: anything about a transaction. No parties, no documents, no runs,
no memos, no user accounts. Those are a demonstration fixture's business
(``scripts/seed_demo.py``, ``scripts/seed_showcase.py``) and they stay there.

## Installed ONCE, per item, and never again

The unit of "already there" is the individual master, not a marker file and not
a global flag. For each key: if a ``MasterItem`` with that type and key exists,
this module does nothing to it, ever. That single rule buys three properties
that matter more than it looks:

- **An administrator's edits survive.** They amend the exposure-country list,
  publish v2 under maker-checker, restart the service — v2 is still what is
  published. Overwriting on start would silently revert the bank's own
  configuration on every deployment, which is the worst failure available here:
  it looks like nothing happened.
- **A deliberate withdrawal stays withdrawn.** A bank that retires a code list
  it does not use has an item with no published version. The item still exists,
  so the baseline does not resurrect it. Re-appearing after a restart would be
  the platform arguing with the bank about its own vocabulary.
- **A later release can add to it.** A new code list in a future version is a
  key that has never existed, so it installs; every key the bank already has is
  untouched. No migration, no version stamp to compare, no ordering problem.

## Nobody approved these, and the record says so

A baseline version is written directly as ``status="published"`` with
``created_by`` = ``system:product-baseline`` and **``approved_by`` left null**.
That is not a hole in the audit trail — it is the accurate entry. Maker-checker
records that one named human proposed a change and a different named human
approved it. No human did either here: the configuration arrived with the
software. Stamping a plausible admin name on it would forge the one fact
maker-checker exists to establish, and there is no admin account to borrow in a
deployment anyway.

``provenance.baseline`` carries the same statement in a form the API and the
workbench can read, so an administrator can see which masters are still on the
shipped defaults and which their own bank has since reviewed. The FIRST edit to
any of them goes through ordinary maker-checker and produces a v2 with a real
maker and a real checker.

## Failure is not fatal to startup

A service that refuses to start because one payload failed validation is worse
than a service that starts with a gap: the gap is visible on the intake screen,
which names the missing lists, whereas a service that will not boot takes the
whole platform down. Each item is installed in its own transaction and a failure
is logged with the key that caused it, then skipped.
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from cam.services.master_config import engine as eng
from cam.services.master_config.models import MasterItem, MasterVersion
from cam.services.master_config.schemas import AGENT_RULE_KEYS, GLOBAL_PROMPT_KEY
from cam.common.db import new_id, utcnow

from . import content as fm
from . import prompts as fp
from . import variants as fpv

log = logging.getLogger(__name__)

#: Author of record for a version that arrived with the software. Namespaced so
#: it can never collide with a username: usernames have no colon.
BASELINE_PRINCIPAL = "system:product-baseline"

CHANGE_NOTE = ("shipped with the product — the bank's starting configuration. "
               "Amend it under maker-checker to make it the bank's own.")


def _payload_codelist(spec: dict) -> dict:
    """A code list as the master expects it: ordered, active, parent-aware.

    `order` is the position in the data file, so the bank's own ordering is what
    the dropdown shows rather than an alphabetical re-sort of it.
    """
    entries = []
    for order, entry in enumerate(spec["entries"], start=1):
        row = {"code": entry[0], "label": entry[1], "active": True, "order": order}
        if len(entry) > 2:  # dependent list: (code, label, parent_code)
            row["parent_code"] = entry[2]
        entries.append(row)
    payload = {"name": spec["name"], "description": spec.get("description", ""),
               "entries": entries}
    if spec.get("parent_list"):
        payload["parent_list"] = spec["parent_list"]
    return payload


def _prompt_payload(section: dict) -> dict:
    """A section prompt master.

    `uses_rac_parameters` and `checks` are spelled out rather than left to a
    default. Both have been dropped from a publish body before: the payload
    schema defaults an absent `checks` to None, so omitting it publishes every
    section with the generic critics and NO structural verification, and nothing
    complains — the memo is simply never checked against its contract.
    """
    return {"section_code": section["section_code"],
            "section_name": section["section_name"],
            "scope": "section",
            "prompt_text": section["prompt_text"],
            "source_doc_types": section.get("source_doc_types", []),
            "uses_industry_kpis": bool(section.get("uses_industry_kpis")),
            "uses_external_context": bool(section.get("uses_external_context")),
            "uses_rac_parameters": bool(section.get("uses_rac_parameters")),
            "rendering_hints": section.get("rendering_hints", ""),
            **({"checks": section["checks"]} if section.get("checks") else {}),
            # Same trap as `checks` and `uses_rac_parameters` before it: the
            # payload defaults an absent list to empty, so omitting it here would
            # ship every section consulting the run-level default instead of what
            # its own master declares — silently.
            **({"external_queries": section["external_queries"]}
               if section.get("external_queries") else {})}


def _global_prompt(key: str, name: str, text: str) -> dict:
    return {"section_code": key, "section_name": name, "scope": "global",
            "prompt_text": text, "source_doc_types": [], "uses_industry_kpis": False}


def baseline_masters() -> list[tuple[str, str, dict]]:
    """Every master the product ships, as ``(mtype, key, payload)``.

    Ordered so a master that REFERENCES another comes after it: `segment` before
    the `product` list that names it as a parent, base section prompts before the
    industry and product variants that override them. Validation is real — a
    variant whose base does not exist is refused — so the order is load-bearing,
    not cosmetic.

    Pure: it reads the data files and builds payloads, touching no database. That
    is what lets a test assert on the whole shipped set without a service.
    """
    out: list[tuple[str, str, dict]] = []

    # code lists — parents first, so a dependent list's parent_code resolves
    for spec in sorted(fm.CODELISTS, key=lambda c: 1 if c.get("parent_list") else 0):
        out.append(("codelist", spec["name"], _payload_codelist(spec)))

    for sector_code, sector_name, industry_code, industry_name in fm.INDUSTRIES:
        out.append(("industry", industry_code,
                    {"sector_code": sector_code, "sector_name": sector_name,
                     "industry_code": industry_code, "industry_name": industry_name}))

    # the bank's document list. `critical` is not published here: the template's
    # required set is READ from the flag on this list, so criticality is a
    # property of the list rather than a second list maintained beside it.
    for code, (name, synonyms, keywords) in fm.DOCTYPES.items():
        out.append(("doctype", code,
                    {"code": code, "name": name, "description": name,
                     "synonyms": synonyms, "keywords": keywords, "active": True}))

    # how long each document type stays current (ADR-0041). After the document
    # list, because a rule is validated against the doctype it names.
    for rule in fm.VALIDITY_RULES:
        out.append(("validity", rule["doctype_code"],
                    {"doctype_code": rule["doctype_code"], "valid_for": rule["valid_for"],
                     "unit": rule["unit"], "measured_from": rule["measured_from"],
                     "note": rule.get("note", "")}))

    out.append(("prompt", GLOBAL_PROMPT_KEY,
                _global_prompt(GLOBAL_PROMPT_KEY, "Global Standing Rules", fm.GLOBAL_RULES)))
    for role, text in fm.AGENT_RULES.items():
        key = AGENT_RULE_KEYS.get(role, f"agent_{role}_rules")
        out.append(("prompt", key, _global_prompt(key, f"Agent rules — {role}", text)))

    for section in fp.SECTIONS:
        out.append(("prompt", section["section_code"], _prompt_payload(section)))
    for variant in fpv.all_variants():
        out.append(("prompt", variant["key"], variant["payload"]))

    # Only industries the bank has written metrics for get a set: a KPI set must
    # carry at least one metric, and one master per taxonomy entry would be 73
    # masters saying nothing. An industry without metrics resolves to the
    # section's generic prompt, which is the right answer rather than a gap.
    for _sector, _sname, industry_code, _iname in fm.INDUSTRIES:
        kpis = [dict(k) for k in fm.SECTOR_KPIS.get(industry_code, [])]
        if kpis:
            out.append(("kpi_set", industry_code,
                        {"industry_code": industry_code, "kpis": kpis}))

    for template in fp.TEMPLATES:
        out.append(("template", template["key"], template["payload"]))

    out.append(("policy", "generic", fm.GENERIC_POLICY))
    out.append(("policy", "ae", fm.UAE_POLICY))
    return out


def _install_one(db: Session, mtype: str, key: str, payload: dict, validate) -> bool:
    """Create one master as a published v1. Returns False if it already exists.

    Existence is checked on the ITEM, not on whether a version is published: a
    master the bank has retired has an item and no published version, and must
    stay retired.
    """
    if eng.get_item(db, mtype, key):
        return False
    now = utcnow()
    item = MasterItem(id=new_id(), mtype=mtype, key=key)
    db.add(item)
    db.flush()
    db.add(MasterVersion(
        id=new_id(), item_id=item.id, version_no=1, status="published",
        payload=validate(db, mtype, key, payload), change_note=CHANGE_NOTE,
        created_by=BASELINE_PRINCIPAL, created_at=now,
        # approved_by/submitted_by stay NULL: no human proposed this and no human
        # approved it. See the module docstring — a plausible name here would
        # forge the one fact maker-checker exists to record.
        approved_at=now, effective_from=now,
        provenance={"baseline": {"installed_at": now.isoformat(),
                                 "source": "product"}}))
    return True


def _upgrade_codelist(db: Session, key: str, payload: dict, validate) -> bool:
    """Add a later release's NEW entries to a shipped code list nobody has edited.

    The one exception to "installed once, never again", and a narrow one. A code
    list the bank still runs on exactly as shipped — its in-force version is a
    baseline version (`provenance.baseline`) and is the latest version of the
    item — gains the entries this release adds, as a further baseline version.
    Nothing is removed, relabelled or reordered: every entry already published
    is kept as it stands, and the new ones are appended after it. A list the
    bank has made its own (any later version, a draft in review, a retirement)
    is left alone forever, exactly as before; there an administrator adds the
    codes through maker-checker if the bank wants them.

    Why at all: without it a request type added by a release (CPS Theme A1:
    renewal, concession, short note) never reaches an install that came up on
    an earlier release, and a format naming it could not be published there.
    Returns True when a version was added.
    """
    item = eng.get_item(db, "codelist", key)
    if item is None:
        return False
    versions = eng.versions_of(db, item)
    if not versions:
        return False
    latest = max(versions, key=lambda v: v.version_no)
    if latest.status != "published" or not (latest.provenance or {}).get("baseline") \
            or latest.retire_requested_by:
        return False
    published = list((latest.payload or {}).get("entries") or [])
    have = {e.get("code") for e in published}
    added = [e for e in payload.get("entries") or [] if e.get("code") not in have]
    if not added:
        return False
    order = max([int(e.get("order") or 0) for e in published] or [0])
    entries = [dict(e) for e in published]
    for e in added:
        order += 1
        entries.append({**e, "order": order})
    new_payload = {**(latest.payload or {}), "entries": entries}
    now = utcnow()
    latest.status = "retired"
    db.add(MasterVersion(
        id=new_id(), item_id=item.id, version_no=latest.version_no + 1, status="published",
        payload=validate(db, "codelist", key, new_payload),
        change_note=(CHANGE_NOTE + " Added by a later release: "
                     + ", ".join(e["code"] for e in added) + "."),
        created_by=BASELINE_PRINCIPAL, created_at=now, approved_at=now, effective_from=now,
        provenance={"baseline": {"installed_at": now.isoformat(), "source": "product",
                                 "upgraded_from": latest.version_no,
                                 "added": [e["code"] for e in added]}}))
    return True


def _audit_install(settings, tally: dict[str, int]) -> None:
    """One event, not 167.

    167 masters appearing at once is the largest configuration change the
    platform will ever record, and it belongs in the configuration trail. Per
    item it would bury every real maker-checker entry on a fresh install under
    a page of noise on the one screen a maker-checker participant reads.

    The trail is best effort here and the version rows are not: at first boot
    the audit service may not have finished starting, and `audit.emit` is
    fail-open by design. Each master carries `provenance.baseline` in the
    masters store regardless, which is what the workbench reads and what
    survives whether or not this event landed.
    """
    from cam.common import audit
    from cam.common.security import Principal
    audit.emit(settings, action="master.baseline_installed",
               entity_type="master:baseline", entity_id="product",
               principal=Principal(sub=BASELINE_PRINCIPAL, username=BASELINE_PRINCIPAL,
                                   display_name="product baseline", roles=["system"],
                                   typ="service", svc="baseline"),
               detail={**tally, "note": CHANGE_NOTE})


def install_baseline(session_factory, validate, settings=None) -> dict[str, int]:
    """Install every shipped master that has never existed. Idempotent.

    ``validate`` is the service's own payload validator, passed in rather than
    imported, so the baseline goes through EXACTLY the checks an administrator's
    publish goes through. A separate path would let the product ship a payload
    the API would refuse — the shape drifts, and the drift only surfaces when a
    bank edits the master and discovers it cannot save what it was given.

    ``settings`` is optional and only used to emit the one summary audit event;
    a caller with nothing to audit against (a test asserting on the install
    itself) leaves it out.

    Returns ``{"installed": n, "existing": n, "failed": n}``. A run that
    installed nothing new — every start after the first — emits no event and
    logs nothing, so a restart is silent.
    """
    tally = {"installed": 0, "existing": 0, "failed": 0}
    upgraded = 0
    for mtype, key, payload in baseline_masters():
        # One transaction per master: a payload that fails validation is skipped
        # with its key named, and the rest still install. All-or-nothing would
        # mean one bad entry ships an empty platform.
        try:
            with session_factory() as db:
                if _install_one(db, mtype, key, payload, validate):
                    db.commit()
                    tally["installed"] += 1
                else:
                    tally["existing"] += 1
                    if mtype == "codelist" and _upgrade_codelist(db, key, payload, validate):
                        db.commit()
                        upgraded += 1
                        log.info("product baseline: code list '%s' gained this release's "
                                 "new entries (it was still as shipped)", key)
        except Exception as exc:
            tally["failed"] += 1
            log.warning("baseline master not installed: %s '%s' (%s: %s)",
                        mtype, key, type(exc).__name__, exc)
    if upgraded:
        # only on a start that upgraded something, so an ordinary restart's
        # tally is unchanged
        tally["upgraded"] = upgraded
    if tally["installed"]:
        log.info("product baseline installed: %(installed)d master(s) created, "
                 "%(existing)d already present, %(failed)d failed", tally)
    elif tally["failed"]:
        log.warning("product baseline: %(failed)d master(s) failed to install", tally)
    if settings is not None and (tally["installed"] or tally["failed"] or upgraded):
        _audit_install(settings, tally)
    return tally
