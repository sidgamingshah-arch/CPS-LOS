"""master-config service — the four+one business-administered masters
(BRD §6.1): prompts, templates, document types, industry taxonomy, KPI sets.
All changes are maker-checker controlled; only published versions resolve at
runtime; every lifecycle step is audited (FR-F03).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Literal, get_args, get_origin
from urllib.parse import urlsplit

from fastapi import Depends, Query, Response, UploadFile
from pydantic import BaseModel, Field, StrictBool, ValidationError, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from cam.baseline.install import install_baseline
from cam.common import audit, limits
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.db import ensure_columns, iso, make_engine, make_session_factory, utcnow
from cam.common.errors import ApiError
from cam.common.http import gateway_client, gateway_headers, genai_headers, raise_for_error
from cam.common.placeholders import resolve_placeholders
from cam.common.security import Principal, make_auth_dependencies

from . import engine as eng
from . import impact
from . import prompt_store
from .csv_io import parse_kpi_csv, render_kpi_csv
from .models import DEFAULT_SETTINGS, MTYPES, MasterItem, MasterVersion, Setting
from .schemas import (AGENT_RULE_KEYS, GENERIC_KEY, GLOBAL_PROMPT_KEY, is_section_prompt,
                      validate_payload)
from .variants import ANY, candidate_keys, is_variant, parse_key
from .xlsx_io import (TYPE_SHEETS, build_template_workbook, build_type_workbook,
                      parse_type_workbook, parse_workbook)

XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

settings = get_settings("master-config")
engine = make_engine(settings.resolved_db_url())
SessionLocal = make_session_factory(engine)
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM master-config service")


@app.on_event("startup")
def startup() -> None:
    from .models import Base
    Base.metadata.create_all(engine)
    # Additive only (ADR-0002): create_all never alters an existing table, so the
    # retirement fields are added here for a database seeded before ADR-0010.
    ensure_columns(engine, "master_versions",
                   {"retire_requested_by": "VARCHAR(64)",
                    "retire_requested_at": "TIMESTAMP",
                    "retire_reason": "TEXT"})
    # The configuration the product ships with (ADR-0023). Runs on every start and
    # installs only masters that have NEVER existed, so an administrator's own
    # versions and their deliberate withdrawals both survive a restart and an
    # upgrade. `_validate` is handed in so the baseline passes exactly the checks
    # an administrator's publish passes — a second validation path would let the
    # product ship a payload its own API refuses.
    if settings.install_baseline_masters:
        install_baseline(SessionLocal, _validate, settings)


def _mtype(mtype_segment: str) -> str:
    if mtype_segment not in MTYPES:
        raise ApiError.not_found(f"master type '{mtype_segment}'")
    return MTYPES[mtype_segment]


def _codelist_codes(db, list_key: str) -> set[str]:
    """Codes defined in a code-list master's latest version (empty if the list
    doesn't exist yet). Used to validate template segment/relationship references."""
    item = eng.get_item(db, "codelist", list_key)
    if not item:
        return set()
    versions = eng.versions_of(db, item)
    if not versions:
        return set()
    latest = max(versions, key=lambda v: v.version_no)
    return {e["code"] for e in (latest.payload or {}).get("entries", []) if e.get("code")}


def _all_codelist_codes(db) -> dict[str, set[str]]:
    """{list_key: codes} for every code-list master — lets any list validate its
    parent_code references (e.g. product -> segment) without hard-coding pairs."""
    return {key: _codelist_codes(db, key) for key in eng.item_keys(db, "codelist")}


def _sector_codes(db) -> set[str]:
    """The taxonomy's first level as codes: every sector an industry names, in any
    of its versions. On screen a sector is an "Industry" and an industry a
    "Sub-industry" (D-24); a prompt variant, a KPI set or a case may name either."""
    codes: set[str] = set()
    for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "industry")).all():
        for v in eng.versions_of(db, item):
            code = (v.payload or {}).get("sector_code")
            if isinstance(code, str) and code:
                codes.add(code)
    return codes


def _published_taxonomy(db) -> tuple[dict[str, dict], dict[str, dict]]:
    """``(industries, sectors)`` of the published industry masters:
    ``{industry_code: payload}`` and ``{sector_code: {sector_code, sector_name}}``."""
    industries: dict[str, dict] = {}
    sectors: dict[str, dict] = {}
    for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "industry")).all():
        v = eng.published_version(db, item)
        if not v:
            continue
        payload = v.payload or {}
        industries[item.key] = payload
        code = payload.get("sector_code")
        if isinstance(code, str) and code and code not in sectors:
            sectors[code] = {"sector_code": code, "sector_name": payload.get("sector_name") or code}
    return industries, sectors


def _parent_of(db, code: str) -> str:
    """The industry (sector) above a sub-industry (industry) code; "" for a code
    that is itself the first level, or unknown (D-24)."""
    item = eng.get_item(db, "industry", code) if code else None
    v = eng.published_version(db, item) if item else None
    parent = ((v.payload or {}).get("sector_code") if v else "") or ""
    return parent if parent != code else ""


def _catalogue(db) -> dict:
    lists = _all_codelist_codes(db)
    return {"doctype_codes": eng.item_keys(db, "doctype"),
            "prompt_keys": eng.item_keys(db, "prompt"),
            # a prompt variant or KPI set may name an industry or a sub-industry (D-24)
            "industry_codes": eng.item_keys(db, "industry") | _sector_codes(db),
            "segment_codes": lists.get("segment", set()),
            "relationship_codes": lists.get("relationship", set()),
            "codelist_codes": lists}


def _taxonomy_collisions(db, key: str, payload: dict) -> list[str]:
    """An industry's two codes may not be one another's (D-24): a case, a prompt
    variant or a KPI set names either level by its code alone."""
    errors: list[str] = []
    sector = (payload or {}).get("sector_code") or ""
    others = eng.item_keys(db, "industry") - {key}
    if sector and (sector == key or sector in others):
        errors.append(f"sector_code '{sector}' is already a sub-industry code; the two levels "
                      "need codes of their own")
    if key in (_sector_codes(db) - {sector}):
        errors.append(f"industry_code '{key}' is already an industry code; the two levels "
                      "need codes of their own")
    return errors


def _validate(db, mtype: str, key: str, payload: dict) -> dict:
    normalised, errors = validate_payload(mtype, key, payload, **_catalogue(db))
    if mtype == "industry":
        errors = list(errors) + _taxonomy_collisions(db, key, payload)
    if errors:
        raise ApiError.validation("payload validation failed", errors)
    return normalised


def _audit(action: str, mtype: str, key: str, version_no: int, principal: Principal,
           detail: dict | None = None) -> None:
    audit.emit(settings, action=action, entity_type=f"master:{mtype}", entity_id=key,
               # A master's KEY is what an administrator calls it — `exec_summary`,
               # `cbuae-full-review` — so it is the searchable label as well as
               # the id (ADR-0029). Carried explicitly rather than left to the id,
               # so the resolver has a heading to print instead of a blank.
               entity_label=key,
               principal=principal, detail={"version_no": version_no, **(detail or {})})


# ---------------------------------------------------------------- specific routes
# (registered before the generic /{mtype} routes so they never shadow-match)

def _llm_info() -> dict:
    """Read-only view of the LLM egress config. Sourced from the genai-gateway
    (the authoritative single egress, NFR-10) so it is correct even when the
    endpoint/key live only on that service; falls back to this service's own env
    if the gateway is unreachable. The API key value is NEVER returned — only
    whether the configured env var is populated (NFR-06)."""
    import os
    try:
        with gateway_client(settings, timeout=5.0) as client:
            resp = client.get("/api/genai/config", headers=gateway_headers(settings))
            if resp.status_code < 400:
                return resp.json()
    except Exception:  # fail-soft: gateway down -> show this service's own view
        pass
    return {
        "provider": settings.llm_provider,
        "model": settings.genai_model,
        "base_url": settings.genai_base_url or None,
        # no reply ceiling of the platform's (D-23)
        "max_tokens": None,
        "api_key_env": settings.genai_api_key_env,
        "api_key_configured": bool(os.environ.get(settings.genai_api_key_env)),
        "embed_provider": settings.genai_embed_provider,
        "embed_model": settings.genai_embed_model or None,
        "embed_base_url": (settings.genai_embed_base_url or settings.genai_base_url) or None,
        "embed_dim": settings.genai_embed_dim,
        "embed_api_key_env": settings.genai_embed_api_key_env,
        "embed_api_key_configured": bool(os.environ.get(settings.genai_embed_api_key_env)),
        "azure_endpoint": settings.azure_openai_endpoint or None,
        "azure_api_version": settings.azure_openai_api_version,
        "azure_reasoning": settings.azure_openai_reasoning,
        "azure_api_key_env": settings.azure_openai_api_key_env,
        "azure_api_key_configured": bool(os.environ.get(settings.azure_openai_api_key_env)),
    }


def _settings_rev(rows) -> str:
    """A revision for the settings document as a whole.

    These values (the keys of DEFAULT_SETTINGS) govern which agents
    run, the consistency scope, the retrieval mode, the concurrency for every
    memo in the bank and whether documents are fetched from the internet at
    all — and they were the only unversioned, last-write-wins governed surface
    in the product: two business admins on this tab silently reverted each
    other, because the tab's PUT sends the ones it edits from the snapshot
    loaded on mount and applies them unconditionally.
    Derived from the stored rows rather than held in a column, so it needs no
    migration and cannot drift from what it describes. The PUT returns it too:
    returned without it, the screen's next save sent none, skipped the check,
    and could silently undo another admin's flip of a switch.

    The same rows give the same revision whatever session they came from. A
    session keeps its objects past a commit, so a row it has just updated
    holds `onupdate`'s timezone-aware stamp where a fresh read gets the naive
    one the column stores: hashed as they came, the revision a save returned
    was not the one the next save was checked against, and every second save
    on the screen was refused as stale. Each stamp is taken as the UTC instant
    it is, a naive one as UTC already.

    Of these settings' rows only, the keys of DEFAULT_SETTINGS, and of nothing
    else the table holds. The LLM egress keys are kept in it too, saved by a
    form of their own: hashed with them, another admin's save of the LLM
    endpoint, which changes none of these, made every open Settings screen
    stale. The GET, the PUT and its check all take the revision from here.
    """
    import hashlib

    def stamp(at: datetime | None) -> str:
        if at is None:
            return ""
        if at.tzinfo is not None:
            at = at.astimezone(timezone.utc).replace(tzinfo=None)
        return at.isoformat()

    material = sorted((r.key, str(r.value.get("value")), stamp(r.updated_at)) for r in rows
                      if r.key in DEFAULT_SETTINGS)
    return hashlib.sha256(repr(material).encode()).hexdigest()[:16]


def _hold_settings(db) -> None:
    """Hold the settings table for this transaction's writes, BEFORE it reads
    the rows it checks and writes: the revision check and the writes are then
    one compare-and-set, on every store and across every worker.

    Checked, then written with nothing held between, two saves made from one
    screen revision both passed the check, and the second, its rows read
    before the first committed, was credited in the trail with the first
    admin's flip of the switch. Held, the second waits for the first to
    commit, reads what it wrote, and is refused as stale. Not a row lock: a
    row another save is inserting, or a table with no rows yet, has no row to
    lock. PostgreSQL's SHARE ROW EXCLUSIVE conflicts with itself and with
    every write to the table, and with none of its reads. SQLite takes its
    one write lock at BEGIN IMMEDIATE, the first statement of the session's
    transaction, where a deferred BEGIN takes it at the first write, after
    the reads. Released at commit or rollback.

    SQLite waits for its write lock for the driver's busy timeout (five
    seconds), then fails "database is locked": that answered a 500, for what
    may be an admin switching it off. Refused instead as `settings_busy`, a
    409 the screen shows while keeping the admin's edit to save again, with
    nothing read or written. Any other write to this database holds the same
    lock, so the message names no save in particular. PostgreSQL waits on the
    lock as long as it is held."""
    if db.get_bind().dialect.name == "sqlite":
        try:
            db.execute(text("BEGIN IMMEDIATE"))
        except OperationalError as error:
            if "database is locked" not in str(error.orig):
                raise
            raise ApiError.conflict(
                "another configuration change was being saved at that moment; try saving again",
                code="settings_busy") from error
    else:
        db.execute(text(f"LOCK TABLE {Setting.__tablename__} IN SHARE ROW EXCLUSIVE MODE"))


@app.get("/api/masters/settings")
def get_settings_map(principal: Principal = Depends(require("masters:read"))):
    with SessionLocal() as db:
        rows = list(db.scalars(select(Setting)).all())
        stored = {s.key: s.value.get("value") for s in rows}
        rev = _settings_rev(rows)
    return {**DEFAULT_SETTINGS, **stored, "_llm": _llm_info(), "_rev": rev}


# The master switch for documents from the internet (ADR-0042).
INTERNET_DOCUMENTS = "internet_documents_enabled"


def _internet_documents_on(rows) -> bool:
    """The switch as every reader takes it: the stored row's value where there
    is one, else the default (off), and on only when that value is exactly
    True. A bundle import stored settings unchecked before this, so a row may
    hold "true" or 1, and neither is on."""
    row = next((r for r in rows if r.key == INTERNET_DOCUMENTS), None)
    if row is None:
        return DEFAULT_SETTINGS[INTERNET_DOCUMENTS] is True
    return isinstance(row.value, dict) and row.value.get("value") is True


def _internet_documents_changed(principal: Principal, before: bool, after: bool,
                                via: str, rev_before: str, rev_after: str) -> None:
    """The flip's own record, beside `settings.updated`: emitted only when the
    effective value changes, so the trail shows each switch-over and not every
    save of the Settings tab, which sends every key each time.

    With the settings revision the save was checked against and the one it
    left (`_settings_rev`). Emitted after the commit, outside the hold, two
    flips can reach the trail in the other order: an admin who switched it off
    and was slow to emit was listed after the admin who then switched it back
    on, and the trail's last flip said off while it was on. In sequence, one
    flip's `rev_after` is the next one's `rev_before`, so the trail can be put
    back in order by them. Emitted before the save's other events, whose emits
    may each take their timeout ahead of it."""
    if before != after:
        audit.emit(settings, action="settings.internet_documents_changed",
                   entity_type="settings", entity_id="global", principal=principal,
                   detail={"before": before, "after": after, "via": via,
                           "rev_before": rev_before, "rev_after": rev_after})


@app.get("/api/masters/settings/internet-documents")
def get_internet_documents(principal: Principal = Depends(require("masters:read"))):
    """The switch alone, `{"enabled": bool}`, for the retrieval and document
    services to read before they fetch, store or file (ADR-0042): the stored
    row and nothing else. Not the settings GET, which asks the genai gateway
    for its `_llm` block for up to five seconds: a reader with a three-second
    timeout, failing closed, would read every slow gateway as "off"."""
    with SessionLocal() as db:
        row = db.get(Setting, INTERNET_DOCUMENTS)
        return {"enabled": _internet_documents_on([row] if row is not None else [])}


@app.get("/api/masters/opik/status")
def opik_status(principal: Principal = Depends(require("masters:read"))):
    """Where section-prompt content is stored: the Opik prompt store when enabled
    and reachable, otherwise the local snapshot stand-in."""
    return prompt_store.status()


class SettingsPatch(BaseModel):
    # Every bound is the table of limits' row (ADR-0046), the one the bundle
    # import and the Settings screen check too. Lax, as it always was: JSON
    # `true` is 1 for a whole number and "no" is False for a switch.
    tagging_confidence_threshold: float | None = limits.field(
        limits.MASTER, "tagging_confidence_threshold")
    tagging_mode: Literal["ai_first", "keyword_first", "keyword_only"] | None = None
    agents_materiality_enabled: bool | None = None
    agents_consistency_enabled: bool | None = None
    agents_deviation_enabled: bool | None = None
    agent_revision_limit: int | None = limits.field(limits.MASTER, "agent_revision_limit")
    consistency_scope: Literal["per_section", "post_generation"] | None = None
    # Active generation concurrency (sections drafted in parallel). Clamped to the
    # worker pool ceiling by the orchestration worker; the upper bound here is a
    # sanity cap only.
    worker_concurrency: int | None = limits.field(limits.MASTER, "worker_concurrency")
    # Run-level admission queue: how many runs generate at once (FIFO; the rest queue).
    max_concurrent_runs: int | None = limits.field(limits.MASTER, "max_concurrent_runs")
    # Email the run creator on completion (in addition to the in-app notification).
    email_notifications: bool | None = None
    connectors_search_enabled: bool | None = None
    connectors_news_enabled: bool | None = None
    # Re-links the central KPI framework: injects an industry's published KPI set
    # into any section whose prompt sets uses_industry_kpis. Off by default —
    # sector metrics belong in the section's industry-specific prompt.
    kpi_injection_enabled: bool | None = None
    rag_mode: Literal["off", "keyword", "embedding"] | None = None
    rag_enabled: bool | None = None
    rag_top_k: int | None = limits.field(limits.MASTER, "rag_top_k")
    # Long documents: document text per model call, facts per call, facts per
    # section from each part, and whether a reading is reused across runs.
    grounding_budget_chars: int | None = limits.field(limits.MASTER, "grounding_budget_chars")
    grounding_max_facts: int | None = limits.field(limits.MASTER, "grounding_max_facts")
    reading_facts_per_section: int | None = limits.field(
        limits.MASTER, "reading_facts_per_section")
    reading_reuse_enabled: bool | None = None
    # The master switch for documents from the internet (ADR-0042). Strict: a
    # lenient bool takes "yes" and 1 for True, and this one is read as on only
    # when it is exactly True.
    internet_documents_enabled: StrictBool | None = None
    # The portfolio peer comparison (ADR-0050). Strict for the same reason: it
    # decides whether other borrowers' names and figures appear in a memo.
    peer_benchmark_enabled: StrictBool | None = None
    # The revision this edit was made against, from `GET /api/masters/settings`.
    # Optional so a caller written before it keeps working, in which case this
    # behaves exactly as it did: last write wins.
    rev: str | None = None

    @field_validator(*[name for name, row in limits.MASTER.items() if not row.whole],
                     mode="wrap")
    @classmethod
    def _finite(cls, value, handler, info):
        """A number that is not finite is outside every range, so it is refused
        as one, in the words the threshold's check used before the table of
        limits. The refusal keeps its code, which the bundle import reads."""
        try:
            return handler(value)
        except ValidationError as error:
            if error.errors()[0]["type"] != "finite_number":
                raise
            row = limits.MASTER[info.field_name]
            raise PydanticCustomError(
                "finite_number",
                f"{info.field_name} must be within [{row.lo:g}, {row.hi:g}]") from None


@app.put("/api/masters/settings")
def put_settings(body: SettingsPatch, principal: Principal = Depends(require("masters:settings"))):
    updates = {k: v for k, v in body.model_dump().items()
               if v is not None and k != "rev"}
    with SessionLocal() as db:
        _hold_settings(db)
        rows = list(db.scalars(select(Setting)).all())
        rev_before = _settings_rev(rows)
        if body.rev and body.rev != rev_before:
            # elsewhere: the save that won may be this admin's own, on another screen
            raise ApiError.conflict(
                "these settings were changed elsewhere (by another admin, or on another "
                "screen) since this screen loaded them; reload and re-apply your change",
                code="stale_settings")
        before = {s.key: s.value.get("value") for s in rows}
        was_on = _internet_documents_on(rows)
        for key, value in updates.items():
            row = db.get(Setting, key)
            if row:
                row.value = {"value": value}
                row.updated_by = principal.username
            else:
                db.add(Setting(key=key, value={"value": value}, updated_by=principal.username))
        # Read back as stored, as the next save's check reads them: kept in
        # the session, rows updated in one batch hold `onupdate` stamps that
        # are not the ones written (one row's for all), which no normalising
        # in `_settings_rev` mends. Read before the commit, while the table
        # is held: read after it, a save another admin made the moment this
        # one committed was in the revision returned, so this screen's next
        # save passed the check over a change it never showed, and this
        # save's flip was worked out against that save's value.
        db.flush()
        db.expire_all()
        rows = list(db.scalars(select(Setting)).all())
        is_on = _internet_documents_on(rows)
        stored = {s.key: s.value.get("value") for s in rows}
        rev = _settings_rev(rows)
        db.commit()
        _internet_documents_changed(principal, was_on, is_on, via="settings",
                                    rev_before=rev_before, rev_after=rev)
        audit.emit(settings, action="settings.updated", entity_type="settings", entity_id="global",
                   principal=principal, detail={"before": before, "after": updates})
    return {**DEFAULT_SETTINGS, **stored, "_llm": _llm_info(), "_rev": rev}


# ---- editable LLM egress config (non-secret; the API key stays env/vault-only)
LLM_CONFIG_KEYS = ("llm_provider", "genai_model", "genai_base_url", "genai_temperature",
                   "genai_timeout_seconds", "genai_auth_scheme",
                   "genai_api_key_env",
                   "genai_embed_provider", "genai_embed_model", "genai_embed_base_url",
                   "genai_embed_api_key_env", "genai_embed_dim",
                   "azure_openai_endpoint", "azure_openai_api_version",
                   "azure_openai_api_key_env", "azure_openai_reasoning")


def _reload_genai() -> None:
    """Tell the genai gateway to re-read the LLM config (no restart). Fail-open:
    the gateway also (re)loads from the DB on its own next load."""
    import logging
    try:
        with gateway_client(settings, timeout=5.0) as client:
            client.post("/api/genai/reload", headers=gateway_headers(settings))
    except Exception:
        logging.getLogger("cam.master-config").info(
            "genai reload notification failed; new LLM config applies on next genai load")


@app.get("/api/masters/llm-config")
def get_llm_config(principal: Principal = Depends(require("masters:read"))):
    """Admin-set LLM egress overrides (only the keys an admin has set; absent
    keys fall back to the genai service's environment). Never a key VALUE.

    With them, `call_deadline_seconds`: this deployment's call deadline
    (ADR-0043), which a saved timeout may not exceed, so the form can say the
    number its save is held to. The deployment's, so read only: it is no
    `LlmConfigPatch` field, and sent back it changes nothing."""
    with SessionLocal() as db:
        stored = {s.key: s.value.get("value") for s in db.scalars(select(Setting)).all()}
    return {**{k: stored[k] for k in LLM_CONFIG_KEYS if k in stored},
            "call_deadline_seconds": float(settings.genai_deadline_seconds)}


class LlmConfigPatch(BaseModel):
    llm_provider: Literal["mock", "anthropic", "openai", "azure"] | None = None
    genai_model: str | None = None
    genai_base_url: str | None = None
    # bounds from the table of limits (ADR-0046), each the one the deployment
    # default it overrides is held to at startup
    genai_temperature: float | None = limits.field(limits.LLM, "genai_temperature")
    # no genai_max_tokens (D-23): a reply runs to the model's own maximum, and
    # one an older screen still sends is ignored
    # At most the call deadline's own maximum here, and at most this
    # deployment's deadline where it is saved (`put_llm_config`).
    genai_timeout_seconds: float | None = limits.field(limits.LLM, "genai_timeout_seconds")
    genai_auth_scheme: str | None = None
    genai_api_key_env: str | None = None
    # embedding egress, for the hybrid passage ranking (ADR-0049). The key
    # itself is never accepted — only the NAME
    # of the env var holding it (NFR-06), exactly like genai_api_key_env.
    genai_embed_provider: Literal["mock", "openai", "azure"] | None = None
    genai_embed_model: str | None = None
    genai_embed_base_url: str | None = None
    genai_embed_api_key_env: str | None = None
    genai_embed_dim: int | None = limits.field(limits.LLM, "genai_embed_dim")
    # Azure OpenAI egress (chat + embeddings). Deployment names reuse genai_model
    # / genai_embed_model. The key is env/vault-only (NFR-06) — never accepted here.
    azure_openai_endpoint: str | None = None
    azure_openai_api_version: str | None = None
    azure_openai_api_key_env: str | None = None
    azure_openai_reasoning: bool | None = None


# The hosts a model or embedding endpoint saved here may name (CPS U1, lane d): exact hosts, comma-separated,
# loopback only when the variable is unset. A host not on it is refused where it is written, beside the scheme
# checks, and so is an update that would leave the module calling one (a host stored before this rule), so the
# settings API can never point the module's model calls at a host the operator did not list.
LLM_EGRESS_HOSTS_ENV = "CAM_LLM_EGRESS_ALLOWED_HOSTS"
LLM_EGRESS_DEFAULT_HOSTS = "localhost,127.0.0.1,::1"


def llm_egress_allowed_hosts() -> set[str]:
    raw = os.environ.get(LLM_EGRESS_HOSTS_ENV)
    if raw is None:
        raw = LLM_EGRESS_DEFAULT_HOSTS
    return {h.strip().strip("[]").lower() for h in raw.split(",") if h.strip()}


def _refuse_unlisted_llm_host(field: str, url: str) -> None:
    try:
        host = (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        host = ""
    if not host:
        raise ApiError.validation(f"{field} names no host")
    if host not in llm_egress_allowed_hosts():
        raise ApiError.validation(
            f"{field} names the host {host}, which is not on the model egress list "
            f"({LLM_EGRESS_HOSTS_ENV}); an operator adds the exact host there first")


# The anthropic provider takes no base URL from these settings: its SDK calls the host in ANTHROPIC_BASE_URL when the
# deployment sets one, else the vendor's public default. That is the host the provider would call, so it is held to
# the same list (U1 integration): with nothing listed but loopback, switching to it is refused.
ANTHROPIC_BASE_URL_ENV = "ANTHROPIC_BASE_URL"
ANTHROPIC_DEFAULT_BASE_URL = "https://api.anthropic.com"


def anthropic_base_url() -> str:
    return (os.environ.get(ANTHROPIC_BASE_URL_ENV) or "").strip() or ANTHROPIC_DEFAULT_BASE_URL


def _refuse_unlisted_anthropic_host() -> None:
    named = (os.environ.get(ANTHROPIC_BASE_URL_ENV) or "").strip()
    try:
        host = (urlsplit(anthropic_base_url()).hostname or "").lower()
    except ValueError:
        host = ""
    if not host:
        raise ApiError.validation(
            f"{ANTHROPIC_BASE_URL_ENV} names no host, so llm_provider 'anthropic' cannot be held to the model "
            f"egress list ({LLM_EGRESS_HOSTS_ENV})")
    if host not in llm_egress_allowed_hosts():
        where = (f"the host {ANTHROPIC_BASE_URL_ENV} names" if named
                 else f"its public default host, as {ANTHROPIC_BASE_URL_ENV} is not set")
        raise ApiError.validation(
            f"llm_provider 'anthropic' would call {host} ({where}), which is not on the model egress list "
            f"({LLM_EGRESS_HOSTS_ENV}); an operator adds the exact host there first")


@app.put("/api/masters/llm-config")
def put_llm_config(body: LlmConfigPatch,
                   principal: Principal = Depends(require("masters:settings"))):
    """Persist non-secret LLM egress config and push a live reload to the
    gateway. The API key itself is never accepted or stored here (NFR-06) — set
    it via the environment/vault variable named by genai_api_key_env."""
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    # A model call never waits longer than its deadline (ADR-0043): an attempt
    # is cut to what is left of it. A longer timeout is refused where it is
    # written rather than accepted and quietly cut short where it is used
    # (D-7). Only the value being saved: one stored before this rule still
    # works, held to the deadline by design.
    deadline = float(settings.genai_deadline_seconds)
    if updates.get("genai_timeout_seconds", 0) > deadline:
        raise ApiError.validation(
            f"the timeout cannot exceed the call deadline of {deadline:g} s")
    with SessionLocal() as db:
        stored = {s.key: s.value.get("value") for s in db.scalars(select(Setting)).all()}
        merged = {**{k: stored[k] for k in LLM_CONFIG_KEYS if k in stored}, **updates}
        base_url = str(merged.get("genai_base_url") or "").strip()
        if merged.get("llm_provider") == "openai" and not base_url:
            raise ApiError.validation("genai_base_url is required when llm_provider is 'openai'")
        if updates.get("genai_base_url") and not base_url.lower().startswith(("http://", "https://")):
            raise ApiError.validation("genai_base_url must start with http:// or https://")
        if updates.get("genai_base_url"):
            _refuse_unlisted_llm_host("genai_base_url", base_url)
        # embedding egress (the hybrid passage ranking): an openai embedder needs a base URL (its own or
        # the chat base_url it falls back to) and a model.
        embed_base = str(merged.get("genai_embed_base_url") or "").strip() or base_url
        if merged.get("genai_embed_provider") == "openai":
            if not embed_base:
                raise ApiError.validation(
                    "genai_embed_base_url (or genai_base_url) is required when "
                    "genai_embed_provider is 'openai'")
            if not str(merged.get("genai_embed_model") or "").strip():
                raise ApiError.validation(
                    "genai_embed_model is required when genai_embed_provider is 'openai'")
        if updates.get("genai_embed_base_url") and not str(
                updates["genai_embed_base_url"]).lower().startswith(("http://", "https://")):
            raise ApiError.validation("genai_embed_base_url must start with http:// or https://")
        if updates.get("genai_embed_base_url"):
            _refuse_unlisted_llm_host("genai_embed_base_url", str(updates["genai_embed_base_url"]))
        # Azure OpenAI egress: chat or embeddings on 'azure' needs an endpoint and
        # a deployment name (deployments reuse genai_model / genai_embed_model).
        azure_endpoint = str(merged.get("azure_openai_endpoint") or "").strip()
        uses_azure = merged.get("llm_provider") == "azure" or merged.get("genai_embed_provider") == "azure"
        if uses_azure and not azure_endpoint:
            raise ApiError.validation("azure_openai_endpoint is required when a provider is 'azure'")
        if updates.get("azure_openai_endpoint") and not azure_endpoint.lower().startswith("https://"):
            raise ApiError.validation("azure_openai_endpoint must start with https://")
        if updates.get("azure_openai_endpoint"):
            _refuse_unlisted_llm_host("azure_openai_endpoint", azure_endpoint)
        if merged.get("llm_provider") == "azure" and not str(merged.get("genai_model") or "").strip():
            raise ApiError.validation("genai_model (chat deployment name) is required for azure chat")
        if merged.get("genai_embed_provider") == "azure" and not str(merged.get("genai_embed_model") or "").strip():
            raise ApiError.validation("genai_embed_model (embedding deployment name) is required for azure embeddings")
        # The hosts the saved configuration will CALL, whichever request stored them: a host saved before the
        # egress list existed cannot be switched on by a later update that names only the provider.
        if merged.get("llm_provider") == "openai":
            _refuse_unlisted_llm_host("genai_base_url", base_url)
        if merged.get("llm_provider") == "anthropic":
            _refuse_unlisted_anthropic_host()
        if merged.get("genai_embed_provider") == "openai":
            _refuse_unlisted_llm_host("genai_embed_base_url", embed_base)
        if uses_azure:
            _refuse_unlisted_llm_host("azure_openai_endpoint", azure_endpoint)
        before = {k: stored.get(k) for k in updates}
        for key, value in updates.items():
            row = db.get(Setting, key)
            if row:
                row.value = {"value": value}
                row.updated_by = principal.username
            else:
                db.add(Setting(key=key, value={"value": value}, updated_by=principal.username))
        db.commit()
        audit.emit(settings, action="settings.updated", entity_type="settings",
                   entity_id="llm_config", principal=principal,
                   detail={"before": before, "after": updates})
        stored = {s.key: s.value.get("value") for s in db.scalars(select(Setting)).all()}
    _reload_genai()
    return {k: stored[k] for k in LLM_CONFIG_KEYS if k in stored}


@app.get("/api/masters/published/doctypes")
def published_doctypes(principal: Principal = Depends(require("masters:read"))):
    with SessionLocal() as db:
        out = []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "doctype")).all():
            v = eng.published_version(db, item)
            if v and v.payload.get("active", True):
                out.append(v.payload)
        return out


@app.get("/api/masters/published/validities")
def published_validities(principal: Principal = Depends(require("masters:read"))):
    """Published document-validity rules (ADR-0041), sorted by doctype_code:
    `[{doctype_code, doctype_name, valid_for, unit, measured_from, note, version}]`.

    Published and EFFECTIVE versions only, as every runtime read: a rule dated
    forward is absent until its day, a retired rule is absent, and a doctype with
    no entry never expires. `doctype_name` is the doctype's published name, else
    its code (a retired doctype has no published version), so a warning names a
    document a credit officer can read. Read by the document service on every
    read of a case's documents and by the retrieval service's industry library."""
    with SessionLocal() as db:
        names: dict[str, str] = {}
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "doctype")).all():
            v = eng.published_version(db, item)
            names[item.key] = ((v.payload or {}).get("name") if v else None) or item.key
        out = []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "validity")).all():
            v = eng.published_version(db, item)
            if not v:
                continue
            p = v.payload or {}
            code = p.get("doctype_code", item.key)
            out.append({"doctype_code": code, "doctype_name": names.get(code, code),
                        "valid_for": p.get("valid_for"), "unit": p.get("unit"),
                        "measured_from": p.get("measured_from"),
                        "note": p.get("note", ""), "version": v.version_no})
        return sorted(out, key=lambda r: r["doctype_code"])


@app.get("/api/masters/published/sections")
def published_sections(principal: Principal = Depends(require("masters:read"))):
    """Published section prompts, for the template editor's section dropdown:
    `[{code, name}]` (excludes the global standing rules and agent-role prompts,
    and the industry/product variants — a template section names the SECTION, and
    which variant serves a given transaction is resolved at generation time)."""
    with SessionLocal() as db:
        out = []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "prompt")).all():
            if not is_section_prompt(item.key) or is_variant(item.key):
                continue
            v = eng.published_version(db, item)
            if v:
                out.append({"code": item.key, "name": v.payload.get("section_name", item.key)})
        return sorted(out, key=lambda x: x["code"])


@app.get("/api/masters/published/standing-rules")
def published_standing_rules(agent: str | None = None,
                             principal: Principal = Depends(require("masters:read"))):
    """The bank's standing rules, and optionally ONE agent's own rules.

    Generation gets these inside the whole template resolution, which also carries
    26 section prompts and their variants. The conversational co-pilot needs the
    two rule layers and nothing else, and it needs them on every chat turn — so it
    reads them here rather than paying for a full resolution to use two fields of
    it (ADR-0022).

    Both halves carry their VERSION, because the point of governing a prompt is
    being able to say afterwards which version was in force. Either may be absent:
    an agent with no published entry runs on house defaults, which is the same
    fail-open rule the template resolution applies.
    """
    with SessionLocal() as db:
        global_item = eng.get_item(db, "prompt", GLOBAL_PROMPT_KEY)
        global_v = eng.published_version(db, global_item) if global_item else None
        out: dict = {
            "global_rules": ({"prompt_key": GLOBAL_PROMPT_KEY,
                              "version": global_v.version_no,
                              "prompt_text": global_v.payload["prompt_text"]}
                             if global_v else None),
            "agent_rules": None,
        }
        if agent:
            rule_key = AGENT_RULE_KEYS.get(agent)
            if not rule_key:
                raise ApiError.not_found(f"agent role '{agent}'")
            rule_item = eng.get_item(db, "prompt", rule_key)
            rule_v = eng.published_version(db, rule_item) if rule_item else None
            if rule_v:
                out["agent_rules"] = {"prompt_key": rule_key, "version": rule_v.version_no,
                                      "prompt_text": rule_v.payload["prompt_text"]}
        return out


@app.get("/api/masters/published/codelist/{key}")
def published_codelist(key: str, principal: Principal = Depends(require("masters:read"))):
    """Active entries of a published code list, for dropdowns (e.g. segment,
    relationship, exposure_country, product):
    `{key, parent_list, entries: [{code, label, parent_code}]}`. Empty if not
    published. ``parent_code`` lets the front end render a dependent dropdown
    (product filtered by the selected segment); an entry with an empty
    parent_code is valid under every parent."""
    with SessionLocal() as db:
        item = eng.get_item(db, "codelist", key)
        v = eng.published_version(db, item) if item else None
        payload = (v.payload or {}) if v else {}
        entries = [
            {"code": e["code"], "label": e.get("label", e["code"]),
             "parent_code": e.get("parent_code", "")}
            for e in sorted(payload.get("entries", []), key=lambda e: (e.get("order", 0), e.get("code", "")))
            if e.get("active", True)]
        return {"key": key, "parent_list": payload.get("parent_list", ""), "entries": entries}


@app.get("/api/masters/published/industries")
def published_industries(principal: Principal = Depends(require("masters:read"))):
    """Published industry masters for the transaction-intake dropdown:
    `[{sector_code, sector_name, industry_code, industry_name}]`, ordered by
    sector then industry.

    The listing endpoint (`GET /api/masters/industries`) returns item keys and
    version metadata only, so a caller that renders from it shows the analyst a
    slug ('oilfield_services') instead of the industry's name, and cannot tell a
    published industry from an unapproved draft. Both are properties of the
    payload, so the payload is what this returns.
    """
    with SessionLocal() as db:
        out = []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "industry")).all():
            v = eng.published_version(db, item)
            if not v:
                continue  # a draft industry is not selectable: generation would fail
            payload = v.payload or {}
            out.append({"sector_code": payload.get("sector_code", ""),
                        "sector_name": payload.get("sector_name", ""),
                        "industry_code": payload.get("industry_code", item.key),
                        "industry_name": payload.get("industry_name", item.key)})
        return sorted(out, key=lambda i: (i["sector_name"].lower(), i["industry_name"].lower()))


def _prompt_entry(prompt_key: str, version, payload: dict, opik_ref, considered: list[str],
                  section_code: str) -> dict:
    """One resolved section prompt, and WHY it is the one.

    ``selected`` carries the axes the prompt is dimensioned on ("" on both means
    the base prompt served) and ``considered`` — the more specific keys that were
    looked for first and did not exist, which is the difference between "the bank
    chose this wording" and "the bank has not written that wording yet".
    """
    selected_industry, selected_product = parse_key(prompt_key)[1:]
    return {"key": prompt_key, "section_code": section_code,
            "version": version.version_no,
            "payload": payload, "provenance": opik_ref,
            "selected": {"industry": selected_industry, "product": selected_product,
                         "variant": is_variant(prompt_key), "considered": considered}}


def _select_prompt(db, section_code: str, industry: str, products: list[str],
                   existing: set[str], parent: str = "") -> tuple:
    """The published prompt that serves this section for this transaction.

    Walks the specificity ladder (industry+product → industry → product → base)
    and returns the first published hit with the ladder it walked, so a run can
    show not just which prompt it used but which more-specific ones did not exist.

    ``existing`` is the prompt catalogue's key set, read once for the whole
    template: most rungs are misses (a bank authors a handful of variants, not
    the cross product), and a miss should not cost a query.
    """
    considered: list[str] = []
    for candidate in candidate_keys(section_code, industry, products, parent):
        considered.append(candidate)
        if candidate not in existing:
            continue
        item = eng.get_item(db, "prompt", candidate)
        version = eng.published_version(db, item) if item else None
        if version:
            return candidate, version, considered
    return None, None, considered


@app.get("/api/masters/resolve/template/{key}")
def resolve_template(key: str, industry: str = "", products: str = "",
                     subject_industries: str = "",
                     principal: Principal = Depends(require("masters:read"))):
    """Runtime resolution for generation (FR-D01): template → section prompts →
    doc-type versions → global standing rules, published versions only.

    ``industry`` and ``products`` (comma-separated) are the transaction's axes.
    Each section resolves to the most specific published prompt that matches them
    — an industry- or product-specific prompt where the bank has authored one,
    the base prompt otherwise. Called with neither, every section resolves to its
    base prompt, which is what an undimensioned bank gets and what the template
    editor's preview shows.

    ``subject_industries`` names the OTHER industries on the transaction: a party
    assessed in its own right may not do what the transaction does (a steel
    obligor guaranteed by a bank). Each section then also carries
    ``prompt_by_industry`` for those industries — but only where the resolution
    actually DIFFERS from the transaction's, so the snapshot grows by the variants
    a run really uses rather than by the number of parties on the file.
    """
    product_codes = [p.strip() for p in (products or "").split(",") if p.strip()]
    industry_code = (industry or "").strip()
    subject_codes = [c.strip() for c in (subject_industries or "").split(",")
                     if c.strip() and c.strip() != industry_code]
    with SessionLocal() as db:
        template_item = eng.require_item(db, "template", key)
        template_v = eng.published_version(db, template_item)
        if not template_v:
            raise ApiError(409, "not_published", f"template '{key}' has no published version")

        sections = []
        existing_prompts = eng.item_keys(db, "prompt")
        # a sub-industry's prompts fall back to its industry's (D-24)
        parents = {code: _parent_of(db, code) for code in [industry_code, *subject_codes]}
        for s in sorted(template_v.payload["sections"], key=lambda x: x["order"]):
            prompt_key, prompt_v, considered = _select_prompt(
                db, s["section_code"], industry_code, product_codes, existing_prompts,
                parents.get(industry_code, ""))
            if not prompt_v:
                raise ApiError(409, "not_published",
                               f"section '{s['section_code']}' has no published prompt")
            # Opik is the system-of-record for section-prompt content: read the
            # authoritative text back from Opik by the reference stamped on the
            # version's provenance; fall back to the master-config snapshot when
            # Opik is off/unreachable. Keyed by the RESOLVED item key — two
            # variants of one section are two prompts in Opik, not one.
            payload = dict(prompt_v.payload)
            opik_ref = (prompt_v.provenance or {}).get("opik")
            live = prompt_store.fetch(prompt_key, opik_ref)
            if live is not None:
                payload["prompt_text"] = live
            resolved = _prompt_entry(prompt_key, prompt_v, payload, opik_ref, considered,
                                     s["section_code"])
            # the same section, resolved for each further industry on the file —
            # recorded only where it lands on a DIFFERENT prompt
            by_industry: dict[str, dict] = {}
            for other in subject_codes:
                other_key, other_v, other_considered = _select_prompt(
                    db, s["section_code"], other, product_codes, existing_prompts,
                    parents.get(other, ""))
                if not other_v or other_key == prompt_key:
                    continue
                other_payload = dict(other_v.payload)
                other_ref = (other_v.provenance or {}).get("opik")
                other_live = prompt_store.fetch(other_key, other_ref)
                if other_live is not None:
                    other_payload["prompt_text"] = other_live
                by_industry[other] = _prompt_entry(other_key, other_v, other_payload,
                                                   other_ref, other_considered,
                                                   s["section_code"])
            entry = {**s, "prompt": resolved}
            if by_industry:
                entry["prompt_by_industry"] = by_industry
            sections.append(entry)

        global_item = eng.get_item(db, "prompt", GLOBAL_PROMPT_KEY)
        global_v = eng.published_version(db, global_item) if global_item else None

        # published agent-role standing rules (optional — agents run with
        # house defaults when a role has no published master entry)
        agent_rules: dict[str, dict] = {}
        for role, rule_key in AGENT_RULE_KEYS.items():
            rule_item = eng.get_item(db, "prompt", rule_key)
            rule_v = eng.published_version(db, rule_item) if rule_item else None
            if rule_v:
                agent_rules[role] = {"prompt_key": rule_key, "version": rule_v.version_no,
                                     "prompt_text": rule_v.payload["prompt_text"]}

        doctype_versions: dict[str, int] = {}
        referenced = set(template_v.payload.get("required_doc_types", []))
        for s in sections:
            referenced |= set(s["prompt"]["payload"].get("source_doc_types", []))
            if s.get("include_if_doctype"):
                referenced.add(s["include_if_doctype"])
        for code in sorted(referenced):
            dt_item = eng.get_item(db, "doctype", code)
            dt_v = eng.published_version(db, dt_item) if dt_item else None
            if not dt_v:
                raise ApiError(409, "not_published", f"document type '{code}' is not published")
            doctype_versions[code] = dt_v.version_no

        stored = {s.key: s.value.get("value") for s in db.scalars(select(Setting)).all()}
        return {
            "template_key": key, "template_version": template_v.version_no,
            "template": template_v.payload,
            "global_rules": ({"prompt_key": GLOBAL_PROMPT_KEY, "version": global_v.version_no,
                              "prompt_text": global_v.payload["prompt_text"]} if global_v else None),
            "agent_rules": agent_rules,
            "sections": sections,
            "doctype_master_versions": doctype_versions,
            "settings": {**DEFAULT_SETTINGS, **stored},
        }


@app.get("/api/masters/resolve/template-select")
def select_template(review_type: str = "", segment: str = "", product: str = "",
                    default: str = "",
                    principal: Principal = Depends(require("masters:read"))):
    """WHICH published template drafts a memo for this request type (CPS Theme A1).

    A template that names the request type in its `review_types` wins; among
    several, the lowest key (stable, and visible in `considered`). With none, the
    GENERAL template (no `review_types`) named by `default` when it is published
    and serves the segment and product, else the lowest-keyed general template.
    A request type no published template names is not an error: the general
    format is drafted with the request type as its conditional guidance, and
    `basis` says so. `considered` lists every published template looked at and
    why it was or was not taken, so the choice is explicable.

    A read: it writes nothing and emits no audit event. 409 when no published
    template serves the segment and product at all.
    """
    rt, seg, prod, dflt = (review_type or "").strip(), (segment or "").strip(), \
        (product or "").strip(), (default or "").strip()
    with SessionLocal() as db:
        if rt and rt not in _codelist_codes(db, "review_type"):
            raise ApiError.validation(f"review_type '{rt}' is not in the 'review_type' code list")
        specific, general, considered = [], [], []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "template")
                               .order_by(MasterItem.key)).all():
            v = eng.published_version(db, item)
            if not v:
                continue
            payload = v.payload or {}
            types = list(payload.get("review_types") or [])
            row = {"key": item.key, "version": v.version_no,
                   "name": payload.get("name", item.key), "review_types": types}
            tseg = payload.get("segment", "")
            products = list(payload.get("products") or [])
            if seg and tseg not in (seg, ANY):
                considered.append({**row, "taken": False, "why": f"serves segment '{tseg}'"})
                continue
            if prod and products and prod not in products:
                considered.append({**row, "taken": False, "why": "does not serve the product"})
                continue
            if types and rt in types:
                specific.append(row)
            elif not types:
                general.append(row)
            else:
                considered.append({**row, "taken": False,
                                   "why": "names other request types: " + ", ".join(types)})
        chosen, basis = None, ""
        if rt and specific:
            chosen, basis = specific[0], "REQUEST_TYPE"
        elif general:
            named = [g for g in general if g["key"] == dflt]
            chosen = named[0] if named else general[0]
            basis = ("GENERAL_DEFAULT" if named else "GENERAL") if not rt \
                else ("GENERAL_FALLBACK_DEFAULT" if named else "GENERAL_FALLBACK")
        for row in specific + general:
            considered.append({**row, "taken": chosen is not None and row["key"] == chosen["key"],
                               "why": ("names the request type" if row in specific
                                       else "general template")})
        if chosen is None:
            raise ApiError(409, "not_published",
                           "no published template serves this segment and product"
                           + (f" for request type '{rt}'" if rt else ""))
        labels: dict = {}
        item = eng.get_item(db, "codelist", "review_type")
        pv = eng.published_version(db, item) if item else None
        if pv:
            labels = {e.get("code"): e.get("label", "") for e in
                      (pv.payload or {}).get("entries", [])}
        return {"review_type": rt, "review_type_label": labels.get(rt, "") if rt else "",
                "key": chosen["key"], "version": chosen["version"], "name": chosen["name"],
                "review_types": chosen["review_types"], "basis": basis,
                "considered": sorted(considered, key=lambda r: r["key"])}


def _published_kpi_set(db, code: str):
    item = eng.get_item(db, "kpi_set", code) if code else None
    return eng.published_version(db, item) if item else None


@app.get("/api/masters/resolve/kpi-set/{industry_code}")
def resolve_kpi_set(industry_code: str, principal: Principal = Depends(require("masters:read"))):
    """Published KPI set + industry names for runtime injection (FR-A11).

    Two levels (D-24): the code is a sub-industry (an industry master) or an
    industry (a sector those masters name). A sub-industry's own KPI set wins,
    else its industry's; ``kpi_set_code`` says which was used. For an industry
    code the ``industry`` names it at both levels, so every reader that names a
    transaction's industry names the industry, and ``level`` says which it is."""
    with SessionLocal() as db:
        industry_item = eng.get_item(db, "industry", industry_code)
        industry_v = eng.published_version(db, industry_item) if industry_item else None
        if industry_v:
            industry = {**industry_v.payload, "level": "sub_industry"}
        else:
            sector = _published_taxonomy(db)[1].get(industry_code)
            industry = ({**sector, "industry_code": industry_code,
                         "industry_name": sector["sector_name"], "level": "industry"}
                        if sector else None)
        parent = (industry or {}).get("sector_code") or ""
        kpi_code, kpi_v = industry_code, _published_kpi_set(db, industry_code)
        if not kpi_v and parent and parent != industry_code:
            kpi_code, kpi_v = parent, _published_kpi_set(db, parent)
        return {"industry": industry,
                "kpi_set_code": kpi_code if kpi_v else None,
                "kpi_set_version": kpi_v.version_no if kpi_v else None,
                "kpis": kpi_v.payload["kpis"] if kpi_v else []}


@app.post("/api/masters/kpi-sets/bulk")
async def kpi_bulk_upload(file: UploadFile,
                          principal: Principal = Depends(require("masters:draft"))):
    grouped, errors = parse_kpi_csv(await file.read())
    created, updated = [], []
    with SessionLocal() as db:
        for industry_code, kpis in grouped.items():
            payload = {"industry_code": industry_code, "kpis": kpis}
            normalised, verrors = validate_payload("kpi_set", industry_code, payload,
                                                   **_catalogue(db))
            if verrors:
                errors.append({"row": 0, "message": f"{industry_code}: " + "; ".join(verrors)})
                continue
            item = eng.get_item(db, "kpi_set", industry_code)
            if item:
                v = eng.add_version(db, item, normalised, "bulk CSV upload", principal.username)
                updated.append({"industry_code": industry_code, "version_no": v.version_no})
            else:
                _, v = eng.create_item(db, "kpi_set", industry_code, normalised,
                                       "bulk CSV upload", principal.username)
                created.append({"industry_code": industry_code, "version_no": v.version_no})
            _audit("master.version_created", "kpi_set", industry_code, v.version_no, principal,
                   {"source": "bulk_csv"})
        db.commit()
    return {"created": created, "updated": updated, "errors": errors}


@app.get("/api/masters/kpi-sets/export.csv")
def kpi_export(principal: Principal = Depends(require("masters:read"))):
    with SessionLocal() as db:
        payloads = []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "kpi_set")).all():
            v = eng.published_version(db, item)
            if v:
                payloads.append(v.payload)
    return Response(render_kpi_csv(payloads), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=kpi_sets.csv"})


class SandboxRequest(BaseModel):
    sample_docs: list[dict] = []
    placeholders: dict = {}


def call_genai_generate(payload: dict) -> dict:
    """Monkeypatchable in tests; sandbox runs go through the gateway like any
    other GenAI call (NFR-10). Tells genai it waits 110 s, inside this client's
    own 120 s."""
    with gateway_client(settings) as client:
        resp = client.post("/api/genai/generate", json=payload,
                           headers=genai_headers(settings, 110))
        raise_for_error(resp, "genai generate")
        return resp.json()


@app.post("/api/masters/prompts/{key}/sandbox-test")
def sandbox_test(key: str, body: SandboxRequest,
                 principal: Principal = Depends(require("masters:draft"))):
    """FR-A05: test-run the LATEST version (draft included) before publishing."""
    with SessionLocal() as db:
        item = eng.require_item(db, "prompt", key)
        version = max(eng.versions_of(db, item), key=lambda v: v.version_no)
        global_item = eng.get_item(db, "prompt", GLOBAL_PROMPT_KEY)
        global_v = eng.published_version(db, global_item) if global_item else None

    # Stand-in values for a prompt tested with no transaction behind it. RETURNED
    # to the caller as well as used: the sandbox output reads like a memo section,
    # and an author who cannot see that "Sample Borrower Ltd" came from here has no
    # way to tell a placeholder that resolved from one that was never substituted.
    # `case_type` is the KIND of application (review_type), not the coverage
    # segment; the sandbox hardcoded the same conflation the runtime had.
    defaults = {"borrower_name": "Sample Borrower Ltd", "case_type": "annual_review",
                "relationship": "etb", "industry_name": "Sample Industry",
                "industry_kpis": "(sandbox: no KPI set injected)",
                "today": iso(utcnow()) or ""}
    resolved, _ = resolve_placeholders(version.payload["prompt_text"],
                                       {**defaults, **body.placeholders})
    try:
        result = _sandbox_generate(version, global_v, resolved, defaults, body)
    except ApiError as error:
        # The pasted text is sent whole (D-19). A paste longer than the model
        # takes is answered in plain words, not as a model failure.
        if error.code in SANDBOX_TOO_LONG_CODES:
            raise ApiError(413, error.code, SANDBOX_TOO_LONG_MESSAGE) from None
        raise
    _audit("master.sandbox_tested", "prompt", key, version.version_no, principal)
    substituted = {**defaults, **body.placeholders}
    return {"content": result.get("content", ""), "model": result.get("model", ""),
            "usage": result.get("usage", {}), "version_tested": version.version_no,
            # what every placeholder resolved to, and which of them the sandbox
            # supplied rather than the caller
            "placeholders_used": substituted,
            "sandbox_defaults": sorted(k for k in defaults if k not in body.placeholders)}


SANDBOX_TOO_LONG_CODES = ("prompt_too_long", "prompt_truncated")
SANDBOX_TOO_LONG_MESSAGE = ("The sample text is longer than the model accepts. Shorten it and "
                            "test again.")


def _sandbox_generate(version, global_v, resolved: str, defaults: dict,
                      body: SandboxRequest) -> dict:
    """One sandbox draft through genai: the pasted sample text whole, as pasted."""
    return call_genai_generate({
        "mode": "section",
        "layers": {"global_rules": global_v.payload["prompt_text"] if global_v else None,
                   "template_instructions": None, "section_prompt": resolved},
        "placeholders": defaults | body.placeholders,
        "grounding_docs": [{"doctype_code": d.get("doctype_code", "sample"),
                            "label": d.get("doctype_code", "sample"),
                            "text": d.get("text", "")} for d in body.sample_docs],
        "preferences": None, "fixed_format": False, "length_guidance": None,
        "model_overrides": version.payload.get("model_overrides"),
    })


# ------------------------------------------------------- configuration portability

@app.get("/api/masters/published/templates")
def published_templates(segment: str | None = None, product: str | None = None,
                        principal: Principal = Depends(require("masters:read"))):
    """Published templates, optionally filtered by segment and/or product — the
    front end uses this to offer only product combinations a template can serve
    (a template with an empty ``products`` list serves every product in its
    segment)."""
    with SessionLocal() as db:
        out = []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == "template")
                               .order_by(MasterItem.key)).all():
            v = eng.published_version(db, item)
            if not v:
                continue
            payload = v.payload or {}
            products = list(payload.get("products") or [])
            # An `any`-segment template serves every segment, the way an empty
            # products list already serves every product. Filtering it out here
            # is what would make a newly added segment un-generatable.
            template_segment = payload.get("segment", "")
            if segment and template_segment not in (segment, ANY):
                continue
            if product and products and product not in products:
                continue
            out.append({"key": item.key, "name": payload.get("name", item.key),
                        "segment": template_segment,
                        "relationship": payload.get("relationship", ""),
                        "products": products, "version": v.version_no,
                        # CPS Theme A1: the request types it serves; empty = general
                        "review_types": list(payload.get("review_types") or []),
                        "serves_all_products": not products,
                        "serves_all_segments": template_segment == ANY})
        return out


def _published_payload(db, mtype: str, key: str) -> tuple[dict | None, int | None]:
    item = eng.get_item(db, mtype, key)
    if not item:
        return None, None
    v = eng.published_version(db, item)
    return (dict(v.payload or {}), v.version_no) if v else (None, None)


@app.get("/api/masters/resolve/checklist")
def resolve_checklist(country: str = "", products: str = "", industry: str = "",
                      principal: Principal = Depends(require("masters:read"))):
    """The MASTER half of a transaction's deviation checklist (FR-A20/FR-D09):
    the bank-wide 'generic' credit policy plus the policy of EVERY country the
    transaction is exposed to.

    `country` accepts a comma-separated list, because a transaction can declare up
    to three countries of exposure and each one's country policy applies to it.
    Resolving only the first would silently drop the others' requirements — an
    absent check reads as a satisfied one. A single code still works unchanged.

    Risk-acceptance criteria are no longer resolved here. They used to be masters
    keyed by product and industry; they are now read out of the RAC sheet a
    relationship team uploads against a party (ADR-0010), which is orchestration's
    job because it is the side that holds the case's documents. `products` and
    `industry` are still accepted so the caller's signature is unchanged and a
    future policy dimensioned on either needs no contract change.

    Published versions only; a missing master simply contributes nothing, so the
    checklist degrades gracefully while the bank populates it.
    """
    policy_items: list[dict] = []
    versions: dict[str, dict] = {"policy": {}}

    # Lower-cased, because policy keys are lower-case code-list codes and a
    # case-sensitive lookup made `country=IN` resolve the bank-wide policy ONLY,
    # silently dropping India's — an absent check reads as a satisfied one.
    # GENERIC_KEY is excluded because it is prepended below: passing it as a
    # country assessed and counted the bank-wide policy twice, so one breach
    # reported as two deviations.
    countries = [c for c in dict.fromkeys(
        c.strip().lower() for c in (country or "").split(",") if c.strip())
        if c != GENERIC_KEY]
    with SessionLocal() as db:
        # policy: the bank-wide one first, then each country of exposure in the
        # order the analyst declared them
        for key, source in ([(GENERIC_KEY, "generic")]
                            + [(c, f"country:{c}") for c in countries]):
            if not key:
                continue
            payload, version = _published_payload(db, "policy", key)
            if not payload:
                continue
            versions["policy"][key] = version
            for item in payload.get("items") or []:
                policy_items.append({**item, "source": source, "source_key": key,
                                     "policy_name": payload.get("name", key)})

    return {"policy_items": policy_items, "master_versions": versions,
            "resolved_for": {"country": country, "countries": countries,
                             "products": [p.strip() for p in products.split(",") if p.strip()],
                             "industry": industry},
            # `empty` is about the MASTER half only. A transaction with no policy
            # published can still have criteria from an uploaded RAC sheet, so the
            # caller must not read this as "nothing to assess".
            "empty": not policy_items}


class BundleEntry(BaseModel):
    # internal type name:
    # codelist|doctype|industry|prompt|kpi_set|template|policy|validity
    mtype: str
    key: str
    payload: dict


class BundleImport(BaseModel):
    masters: list[BundleEntry]
    settings: dict | None = None  # optional: restore org/runtime settings (round-trips export-bundle)


# import order honours referential validation: doc types and taxonomy first,
# then prompts (validated against doc types), KPI sets (against taxonomy),
# templates (against prompts + doc types), policies, and document validity last
# (against doc types). A type missing here is refused as "unknown master type"
# by the bundle, Excel and bulk imports alike.
_IMPORT_ORDER = {"codelist": 0, "doctype": 1, "industry": 2, "prompt": 3, "kpi_set": 4,
                 "template": 5, "policy": 6, "validity": 7}


@app.get("/api/masters/export-bundle")
def export_bundle(principal: Principal = Depends(require("masters:read"))):
    """Environment portability (deploy-time configuration swap): every
    currently-published master as one JSON bundle, plus settings."""
    if not (principal.can("masters:settings") or principal.can("audit:export")
            or principal.is_service):
        raise ApiError.forbidden("bundle export is for business-admin/auditor roles")
    with SessionLocal() as db:
        masters = []
        for item in db.scalars(select(MasterItem).order_by(MasterItem.mtype,
                                                           MasterItem.key)).all():
            version = eng.published_version(db, item)
            if version:
                masters.append({"mtype": item.mtype, "key": item.key,
                                "version": version.version_no, "payload": version.payload})
        stored = {s.key: s.value.get("value") for s in db.scalars(select(Setting)).all()}
    audit.emit(settings, action="master.bundle_exported", entity_type="masters",
               entity_id="bundle", principal=principal, detail={"count": len(masters)})
    return {"platform": "cam-platform", "bundle_version": 1,
            "masters": masters, "settings": {**DEFAULT_SETTINGS, **stored}}


def _import_entries(db, entries: list[dict], principal: Principal,
                    change_note: str) -> dict:
    """Land a list of {mtype,key,payload} dicts as DRAFTS, in dependency order.
    Shared by the JSON bundle import and the Excel bulk upload. Entries that
    match the current published payload are skipped (idempotent, no 409).
    Caller commits."""
    created, updated, unchanged, errors = [], [], [], []
    # Within a master type as well as across them: an industry/product prompt
    # variant is rejected unless the section it overrides already has a base
    # prompt, so the base has to land first. Lexicographic order happens to put
    # it first (the variant key is the base key plus a suffix), but a hand-edited
    # or re-serialised bundle should not depend on that.
    ordered = sorted(entries, key=lambda e: (_IMPORT_ORDER.get(e["mtype"], 9),
                                             is_variant(e["key"])))
    for entry in ordered:
        mtype, key, payload = entry["mtype"], entry["key"], entry["payload"]
        ref = f"{mtype}:{key}"
        if mtype not in _IMPORT_ORDER:
            errors.append({"entry": ref, "message": "unknown master type"})
            continue
        item = eng.get_item(db, mtype, key)
        # Exactly what is published is unchanged, and is decided before the
        # rules: a version an older release published under a rule added since
        # is still this system's own, and its export must import back (VF-04).
        # Anything else is validated, as a new version is.
        if item:
            published = eng.published_version(db, item)
            if published and published.payload == payload:
                unchanged.append(ref)
                continue
        normalised, verrors = validate_payload(mtype, key, payload, **_catalogue(db))
        if verrors:
            errors.append({"entry": ref, "message": "; ".join(verrors)})
            continue
        if item:
            published = eng.published_version(db, item)
            if published and published.payload == normalised:
                unchanged.append(ref)
                continue
            version = eng.add_version(db, item, normalised, change_note, principal.username)
            updated.append({"entry": ref, "version_no": version.version_no})
        else:
            _, version = eng.create_item(db, mtype, key, normalised, change_note,
                                         principal.username)
            created.append({"entry": ref, "version_no": version.version_no})
        db.flush()  # catalogue grows as entries import (ordering above)
    return {"created": created, "updated": updated, "unchanged": unchanged, "errors": errors}


# Why a bundle's settings key was not restored, as its sentence in the note.
_REFUSED = {
    "below_min": "was below its minimum of {lo:g}",
    "above_max": "was above its maximum of {hi:g}",
    "not_a_number": "was not a number",
    "not_a_whole_number": "was not a whole number",
    "not_finite": "was not a finite number",
    "not_allowed": "was not {allowed}",
    "not_true_or_false": "was not true or false",
    "no_value": "had no value",
}
# The settings save's own validation errors, by the code a refusal reports.
_REFUSAL_CODES = {
    "greater_than_equal": "below_min", "less_than_equal": "above_max",
    "finite_number": "not_finite", "int_from_float": "not_a_whole_number",
    "int_parsing": "not_a_number", "int_type": "not_a_number",
    "float_parsing": "not_a_number", "float_type": "not_a_number",
    "literal_error": "not_allowed",
    "bool_parsing": "not_true_or_false", "bool_type": "not_true_or_false",
}


def _allowed(key: str) -> str:
    """What a settings key takes, in words."""
    if key in limits.MASTER:
        return limits.MASTER[key].allowed()
    choices = [choice for arg in get_args(SettingsPatch.model_fields[key].annotation)
               if get_origin(arg) is Literal for choice in get_args(arg)]
    if choices:
        return ", ".join(choices[:-1]) + " or " + choices[-1] if len(choices) > 1 else choices[0]
    return "true or false"


def _restorable(key: str, value) -> tuple[object, dict | None]:
    """A bundle's value for one settings key as the settings save would store it,
    or the refusal `{key, code, allowed}` (ADR-0046).

    The save's own model, one key at a time, with its lax coercion: JSON `true`
    restores as 1 for a whole number and "no" as False for a switch, exactly as
    the PUT stores them, and a value it refuses is never restored by the back
    door. A null is refused here: the save reads it as "leave unchanged"."""
    if value is None:
        # the switch's own sentence, kept from before this check: a null is
        # not true or false either
        code = "not_true_or_false" if key == INTERNET_DOCUMENTS else "no_value"
        return None, {"key": key, "code": code, "allowed": _allowed(key)}
    try:
        checked = SettingsPatch.model_validate({key: value})
    except ValidationError as error:
        code = _REFUSAL_CODES.get(error.errors()[0]["type"], "not_allowed")
        return None, {"key": key, "code": code, "allowed": _allowed(key)}
    return getattr(checked, key), None


def _refused_sentence(refusal: dict) -> str:
    row = limits.MASTER.get(refusal["key"])
    words = _REFUSED[refusal["code"]].format(lo=row.lo if row else 0, hi=row.hi if row else 0,
                                             allowed=refusal["allowed"])
    return f" ({refusal['key']} {words}, so it was not restored)"


@app.post("/api/masters/import-bundle")
def import_bundle(body: BundleImport,
                  principal: Principal = Depends(require("masters:draft"))):
    """Import a bundle as DRAFTS — maker-checker still governs publication.
    Entries identical to the current published payload are skipped."""
    with SessionLocal() as db:
        restoring = bool(body.settings) and principal.can("masters:settings")
        if restoring:
            # held before anything is read, as the settings save holds it
            # (`_hold_settings`): read before a save that flipped the switch
            # committed, and written after, the import recorded that flip a
            # second time, as its own
            _hold_settings(db)
        result = _import_entries(db, [e.model_dump() for e in body.masters],
                                 principal, "bundle import")
        # Round-trip the settings block from export-bundle. Settings changes need
        # masters:settings (stronger than the masters:draft this endpoint requires),
        # so only a holder restores them; only known keys are accepted (no arbitrary
        # injection). Masters still land as drafts — settings apply immediately, as
        # the dedicated settings endpoint does.
        #
        # Each key is checked as the settings save checks it (`_restorable`).
        # Stored unchecked, an agent revision limit of 99, a top-k of 0 and "no"
        # for a switch were each restored and reported as restored. A refused
        # key is named, with why, and the rest of the bundle still restores.
        restored: list[str] = []
        refused: list[dict] = []
        not_restored: list[dict] = []
        flipped: tuple[bool, bool] | None = None
        if restoring:
            rows = list(db.scalars(select(Setting)).all())
            was_on, rev_before = _internet_documents_on(rows), _settings_rev(rows)
            for key in DEFAULT_SETTINGS:
                if key in body.settings:
                    # The switch is strict (ADR-0042): restored as given, a dev
                    # bundle's "yes" was a row a lenient reader takes for on.
                    value, refusal = _restorable(key, body.settings[key])
                    if refusal is not None:
                        refused.append(refusal)
                        continue
                    row = db.get(Setting, key)
                    if row:
                        row.value, row.updated_by = {"value": value}, principal.username
                    else:
                        db.add(Setting(key=key, value={"value": value},
                                       updated_by=principal.username))
                    restored.append(key)
            # The LLM endpoint is never set from a bundle: its egress is the
            # deployment's to approve. Said, with the keys nothing reads.
            not_restored = [{"key": key, "why": "llm_config" if key in LLM_CONFIG_KEYS
                             else "unknown"}
                            for key in body.settings if key not in DEFAULT_SETTINGS]
            # read back as stored, as the settings save reads them: the revision
            # the flip says it left is the one the next save is checked against
            db.flush()
            db.expire_all()
            rows = list(db.scalars(select(Setting)).all())
            flipped = (was_on, _internet_documents_on(rows))
            rev_after = _settings_rev(rows)
        db.commit()
    if flipped is not None:
        _internet_documents_changed(principal, *flipped, via="bundle",
                                    rev_before=rev_before, rev_after=rev_after)
    audit.emit(settings, action="master.bundle_imported", entity_type="masters",
               entity_id="bundle", principal=principal,
               detail={**{k: len(result[k]) for k in ("created", "updated", "unchanged", "errors")},
                       "settings_restored": len(restored), "settings_refused": len(refused)})
    if restored:
        audit.emit(settings, action="settings.updated", entity_type="settings",
                   entity_id="global", principal=principal,
                   detail={"restored_from_bundle": restored,
                           **({"refused_from_bundle": [r["key"] for r in refused]}
                              if refused else {})})
    note = "imported versions are drafts; submit + approve to publish"
    if body.settings and not principal.can("masters:settings"):
        note += " (settings in the bundle were ignored — needs masters:settings)"
    note += "".join(_refused_sentence(refusal) for refusal in refused)
    return {**result, "settings_restored": restored, "settings_refused": refused,
            "settings_not_restored": not_restored, "note": note}


@app.get("/api/masters/bulk-template")
def bulk_template(principal: Principal = Depends(require("masters:read"))):
    """Download the Excel bulk-upload template (one sheet per master type,
    worked example rows, README)."""
    return Response(build_template_workbook(), media_type=XLSX_MEDIA,
                    headers={"Content-Disposition":
                             "attachment; filename=cam-masters-template.xlsx"})


@app.post("/api/masters/bulk-upload")
def bulk_upload(file: UploadFile,
                principal: Principal = Depends(require("masters:draft"))):
    """Bulk-create/update masters from a filled-in template workbook. Every
    entry lands as a DRAFT (maker-checker unchanged); returns a per-entry report.
    Sync def (like import_bundle) so the synchronous DB work runs in the
    threadpool rather than blocking the event loop."""
    entries, parse_errors = parse_workbook(file.file.read())
    with SessionLocal() as db:
        result = _import_entries(db, entries, principal, "bulk workbook upload")
        db.commit()
    result["errors"] = parse_errors + result["errors"]
    audit.emit(settings, action="master.bulk_uploaded", entity_type="masters",
               entity_id="bulk", principal=principal,
               detail={k: len(result[k]) for k in ("created", "updated", "unchanged", "errors")})
    return {**result, "note": "imported versions are drafts; submit + approve to publish"}


# ---- per-master-type Excel (declared before the /{key} routes so the literal
# 'xlsx-template'/'xlsx-upload' segments are not captured as a {key}) -----------

@app.get("/api/masters/{mtype_segment}/xlsx-template")
def xlsx_type_template(mtype_segment: str,
                       principal: Principal = Depends(require("masters:read"))):
    """Download a single master type's Excel template (per-master upload)."""
    _mtype(mtype_segment)
    if mtype_segment not in TYPE_SHEETS:
        raise ApiError.not_found(f"Excel template for '{mtype_segment}'")
    return Response(build_type_workbook(mtype_segment), media_type=XLSX_MEDIA,
                    headers={"Content-Disposition":
                             f"attachment; filename=cam-{mtype_segment}-template.xlsx"})


@app.post("/api/masters/{mtype_segment}/xlsx-upload")
def xlsx_type_upload(mtype_segment: str, file: UploadFile,
                     principal: Principal = Depends(require("masters:draft"))):
    """Bulk-create/update ONE master type from its Excel template. Every entry
    lands as a DRAFT (maker-checker unchanged); returns a per-entry report."""
    _mtype(mtype_segment)
    if mtype_segment not in TYPE_SHEETS:
        raise ApiError.not_found(f"Excel upload for '{mtype_segment}'")
    entries, parse_errors = parse_type_workbook(mtype_segment, file.file.read())
    with SessionLocal() as db:
        result = _import_entries(db, entries, principal, f"{mtype_segment} Excel upload")
        db.commit()
    result["errors"] = parse_errors + result["errors"]
    audit.emit(settings, action="master.bulk_uploaded", entity_type="masters",
               entity_id=mtype_segment, principal=principal,
               detail={k: len(result[k]) for k in ("created", "updated", "unchanged", "errors")})
    return {**result, "note": "imported versions are drafts; submit + approve to publish"}


# ---------------------------------------------------------------- generic master routes

class ItemCreate(BaseModel):
    key: str
    payload: dict
    change_note: str = ""
    # FR-A06: schedule the first version too. Runtime resolution reads published
    # versions honouring `effective_from` (ADR-0003), so a version dated forward
    # is approved now and takes effect on the day.
    effective_from: datetime | None = None


class VersionCreate(BaseModel):
    payload: dict
    change_note: str = ""
    effective_from: datetime | None = None


class RejectBody(BaseModel):
    reason: str


@app.get("/api/masters/{mtype_segment}")
def list_items(mtype_segment: str, principal: Principal = Depends(require("masters:read"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        out = []
        for item in db.scalars(select(MasterItem).where(MasterItem.mtype == mtype)
                               .order_by(MasterItem.key)).all():
            versions = eng.versions_of(db, item)
            published = eng.published_version(db, item)
            latest = max(versions, key=lambda v: v.version_no) if versions else None
            out.append({"key": item.key, "item_id": item.id,
                        "latest_version": latest.version_no if latest else None,
                        "latest_status": latest.status if latest else None,
                        "published_version": published.version_no if published else None,
                        # Still on what the product shipped — the bank has not
                        # reviewed this one yet (ADR-0023). Lets the workbench show
                        # an administrator what is theirs and what is the default,
                        # which is otherwise only visible by opening each master and
                        # reading the author of v1.
                        "on_shipped_baseline": bool(
                            published is not None
                            and (published.provenance or {}).get("baseline")),
                        "updated_at": iso(max(v.created_at for v in versions)) if versions else None})
        return out


@app.post("/api/masters/{mtype_segment}", status_code=201)
def create_item(mtype_segment: str, body: ItemCreate,
                principal: Principal = Depends(require("masters:draft"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        normalised = _validate(db, mtype, body.key, body.payload)
        item, version = eng.create_item(db, mtype, body.key, normalised,
                                        body.change_note, principal.username,
                                        body.effective_from)
        db.commit()
        _audit("master.created", mtype, body.key, 1, principal,
               {"change_note": body.change_note,
                **({"effective_from": iso(body.effective_from)}
                   if body.effective_from else {})})
        return {"key": item.key, "item_id": item.id, "versions": [version.meta()],
                "published_version": None}


@app.get("/api/masters/{mtype_segment}/{key}")
def get_item(mtype_segment: str, key: str,
             principal: Principal = Depends(require("masters:read"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        published = eng.published_version(db, item)
        return {"key": item.key, "item_id": item.id,
                "versions": [v.meta() for v in eng.versions_of(db, item)],
                "published_version": published.version_no if published else None}


@app.get("/api/masters/{mtype_segment}/{key}/versions/{version_no}")
def get_version(mtype_segment: str, key: str, version_no: int,
                principal: Principal = Depends(require("masters:read"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        version = eng.get_version(db, item, version_no)
        if version.status != "published" and not principal.can("masters:draft") \
                and not principal.is_service:
            raise ApiError.forbidden("only published versions are visible to this role")
        return version.to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/versions", status_code=201)
def create_version(mtype_segment: str, key: str, body: VersionCreate,
                   principal: Principal = Depends(require("masters:draft"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        normalised = _validate(db, mtype, key, body.payload)
        version = eng.add_version(db, item, normalised, body.change_note,
                                  principal.username, body.effective_from)
        db.commit()
        _audit("master.version_created", mtype, key, version.version_no, principal,
               {"change_note": body.change_note})
        return version.to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/versions/{version_no}/submit")
def submit_version(mtype_segment: str, key: str, version_no: int,
                   principal: Principal = Depends(require("masters:submit"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        version = eng.submit(db, eng.get_version(db, item, version_no), principal.username)
        db.commit()
        _audit("master.submitted", mtype, key, version_no, principal)
        return version.to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/versions/{version_no}/approve")
def approve_version(mtype_segment: str, key: str, version_no: int,
                    principal: Principal = Depends(require("masters:approve"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        previous = eng.published_version(db, item)
        version = eng.approve(db, item, eng.get_version(db, item, version_no),
                              principal.username)
        db.commit()
        _audit("master.approved", mtype, key, version_no, principal,
               {"previous_published": previous.version_no if previous else None,
                "maker": version.created_by})
        return version.to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/versions/{version_no}/reject")
def reject_version(mtype_segment: str, key: str, version_no: int, body: RejectBody,
                   principal: Principal = Depends(require("masters:approve"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        version = eng.reject(db, eng.get_version(db, item, version_no),
                             principal.username, body.reason)
        db.commit()
        _audit("master.rejected", mtype, key, version_no, principal, {"reason": body.reason})
        return version.to_dict()


class RetireBody(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


# What is still pointing at a master, per type. Retiring something a published
# master depends on does not fail loudly — generation fails later with
# `not_published` on a section nobody changed — so the dependency is checked
# BEFORE the withdrawal rather than discovered by a failed run.
#
# Only PUBLISHED dependents count. A doctype named solely by a retired prompt is
# free to go, which is what makes retiring a whole obsolete set possible at all:
# retire the prompts, then the doctypes they named.
#
# Published means every version that is or will be in force, the scheduled ones
# included (ADR-0047). Checked against the version in force alone, a template v2
# dated next month could require a type retired today, and on v2's day every run
# of it failed. The check IS the impact report's blocking entries, read by the
# same code, so a refusal and what the approver was shown cannot disagree.
#
# The document types the platform's own code reads by their code, where no
# master names them, and what stops for new work once one is retired. A
# retirement reports it (ADR-0047) and is not refused: the guard holds masters
# only. A service does not import another's modules, so each code is spelt here
# and test_impact_effects holds the list to each reader's own constant.
READ_BY_CODE: dict[str, str] = {
    # orchestration/main.py RAC_DOCTYPE: the risk-acceptance criteria a new run
    # is assessed against are read out of the documents tagged with it
    "rac_criteria": "risk-acceptance criteria sheets are no longer read for new runs",
    # retrieval/industry.py INDUSTRY_DOCTYPE files the industry library's reports
    # as it; document/vaf.py INDUSTRY_REPORT_DOCTYPE keeps them party-less;
    # common/validity.py INDUSTRY_REPORT lets only a later edition of the same
    # report replace one; and orchestration/main.py INDUSTRY_REPORT labels them
    # for the drafter
    "industry_report": "industry reports are no longer filed or read",
    # retrieval/engine.py KIND_DOCTYPE: the type each kind of public filing the
    # platform fetches is filed as; the document service files one whose type
    # is not published without it
    "annual_report": "annual reports and audited financial statements fetched from the "
                     "internet are no longer filed as this type",
    "interim_report": "interim reports fetched from the internet are no longer filed as "
                      "this type",
    "results_announcement": "results announcements fetched from the internet are no longer "
                            "filed as this type",
    "investor_presentation": "investor presentations fetched from the internet are no longer "
                             "filed as this type",
    "earnings_call": "earnings call transcripts fetched from the internet are no longer filed "
                     "as this type",
    "esg_report": "sustainability reports fetched from the internet are no longer filed as "
                  "this type",
    "governance_report": "corporate governance reports fetched from the internet are no "
                         "longer filed as this type",
    "credit_rating": "credit ratings fetched from the internet are no longer filed as this "
                     "type",
    "prospectus": "prospectuses fetched from the internet are no longer filed as this type",
}


def _impact_catalogue(db, also: tuple[MasterItem, MasterVersion] | None = None
                      ) -> impact.Catalogue:
    """Every master's published versions, for the impact report and the retire
    guard; `also` adds the one version a publish report is about, whatever its
    status. Items are read in the order the store keeps them, as the guard
    always read them, so a refusal names its blockers in the order it did."""
    # These lists are what template and policy keys are VALIDATED against, so
    # withdrawing one turns every future save of those masters into a save
    # that cannot be checked.
    governs = {"segment": "template", "relationship": "template",
               "product": "template", "exposure_country": "policy"}
    versions: dict[str, list[MasterVersion]] = {}
    for v in db.scalars(select(MasterVersion).where(MasterVersion.status == "published")
                        .order_by(MasterVersion.version_no)).all():
        versions.setdefault(v.item_id, []).append(v)
    if also and also[1].status != "published":
        versions.setdefault(also[0].id, []).append(also[1])
    rows = [impact.VersionRow(item.mtype, item.key, v.version_no, v.status,
                              v.effective_from, v.payload or {})
            for item in db.scalars(select(MasterItem)).all()
            for v in versions.get(item.id, [])]
    # KPI changes reach a memo only while the injection is on (ADR-0047 reports
    # them with the setting as stored)
    stored = db.get(Setting, "kpi_injection_enabled")
    injection = ((stored.value or {}).get("value") if stored
                 else DEFAULT_SETTINGS["kpi_injection_enabled"])
    return impact.Catalogue(rows, now=utcnow(), governs=governs, kpi_injection=bool(injection),
                            read_by_code=READ_BY_CODE)


def _retire_blockers(db, mtype: str, key: str) -> list[str]:
    return [ref.message for ref in _impact_catalogue(db).retire_impact(mtype, key).blocking]


@app.get("/api/masters/{mtype_segment}/{key}/impact")
def change_impact(mtype_segment: str, key: str, version: int | None = None,
                  principal: Principal = Depends(require("masters:read"))):
    """What a change would affect, for the approver to see before it lands
    (ADR-0047): retiring the item, or, with `version`, publishing that version.
    `{mtype, key, change, version, replaces, effective_from, blocking, affected,
    changes, not_assessed}`, each Ref `{mtype, key, version, via, effect,
    message}`.

    A read: it writes nothing, so it emits no audit event, and it names masters,
    never a case. A draft or in-review version is its maker's until it is
    published, so the report on publishing one is held to the rule
    `GET .../versions/{n}` applies."""
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        if version is None:
            return _impact_catalogue(db).retire_impact(mtype, key).to_dict()
        candidate = eng.get_version(db, item, version)
        if candidate.status != "published" and not principal.can("masters:draft") \
                and not principal.is_service:
            raise ApiError.forbidden("only published versions are visible to this role")
        return _impact_catalogue(db, also=(item, candidate)).publish_impact(
            mtype, key, version).to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/retire")
def request_retire(mtype_segment: str, key: str, body: RetireBody,
                   principal: Principal = Depends(require("masters:submit"))):
    """Propose withdrawing a master from service (maker half).

    Superseding a master with a new version leaves something resolvable; this
    leaves nothing, which is the point — a document type the bank no longer
    accepts, a template it has replaced. There is deliberately no DELETE: the
    versions stay readable, so a memo generated last year can still be explained.
    """
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        version = eng.published_version(db, item)
        if not version:
            raise ApiError.conflict(f"{mtype} '{key}' has no published version to retire")
        blockers = _retire_blockers(db, mtype, key)
        if blockers:
            raise ApiError(409, "conflict",
                           f"{mtype} '{key}' is still in use: " + "; ".join(blockers[:5]))
        eng.request_retire(db, item, version, principal.username, body.reason)
        db.commit()
        _audit("master.retire_requested", mtype, key, version.version_no, principal,
               {"reason": body.reason})
        return version.to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/retire/approve")
def approve_retire(mtype_segment: str, key: str,
                   principal: Principal = Depends(require("masters:approve"))):
    """Withdraw it (checker half). The dependency check runs AGAIN here: an
    approval can sit for a week, and a template published in the meantime would
    otherwise be broken by an approval that was safe when it was proposed."""
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        version = eng.published_version(db, item)
        if not version:
            raise ApiError.conflict(f"{mtype} '{key}' has no published version to retire")
        blockers = _retire_blockers(db, mtype, key)
        if blockers:
            raise ApiError(409, "conflict",
                           f"{mtype} '{key}' is now in use again: " + "; ".join(blockers[:5]))
        proposer = version.retire_requested_by
        eng.approve_retire(db, item, version, principal.username)
        db.commit()
        _audit("master.retired", mtype, key, version.version_no, principal,
               {"reason": version.retire_reason, "proposed_by": proposer})
        return version.to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/retire/cancel")
def cancel_retire(mtype_segment: str, key: str,
                  principal: Principal = Depends(require("masters:approve"))):
    """Withdraw the PROPOSAL, leaving the master in service."""
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        version = eng.published_version(db, item)
        if not version:
            raise ApiError.not_found(f"published version of {mtype} '{key}'")
        proposer = version.retire_requested_by
        eng.cancel_retire(db, version)
        db.commit()
        _audit("master.retire_cancelled", mtype, key, version.version_no, principal,
               {"proposed_by": proposer})
        return version.to_dict()


@app.post("/api/masters/{mtype_segment}/{key}/versions/{version_no}/rollback", status_code=201)
def rollback_version(mtype_segment: str, key: str, version_no: int,
                     principal: Principal = Depends(require("masters:draft"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        source = eng.get_version(db, item, version_no)
        # held to today's rules, as the same payload sent as a new version is:
        # a version saved before a rule was added would otherwise come back
        # through maker-checker with what the rule refuses (VF-02)
        _validate(db, mtype, key, dict(source.payload))
        version = eng.rollback(db, item, source, principal.username)
        db.commit()
        _audit("master.rolled_back", mtype, key, version.version_no, principal,
               {"source_version": version_no})
        return version.to_dict()


@app.get("/api/masters/{mtype_segment}/{key}/diff")
def diff(mtype_segment: str, key: str,
         frm: int = Query(alias="from"), to: int = Query(),
         principal: Principal = Depends(require("masters:read"))):
    mtype = _mtype(mtype_segment)
    with SessionLocal() as db:
        item = eng.require_item(db, mtype, key)
        a = eng.get_version(db, item, frm)
        b = eng.get_version(db, item, to)
        return {"diff": eng.diff_versions(a, b)}
