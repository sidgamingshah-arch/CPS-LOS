"""genai-gateway — the single LLM egress point (NFR-10).

Reachable only with service identities (the APIM stand-in additionally blocks
end-user tokens at the edge). Owns prompt assembly, injection defence, style
rendering and the no-fabrication trace check; callers never talk to a model
endpoint directly.
"""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import Depends
from pydantic import BaseModel, Field

from cam.common import external_queries, limits, llm_egress
from cam.common.app_factory import create_app
from cam.common.citations import cite_figures
from cam.common.config import get_settings
from cam.common.errors import ApiError
from cam.common.http import gateway_client, gateway_headers
from cam.common.numbers import extract_numbers
from cam.common.security import Principal, make_auth_dependencies

from . import agents, document_objects, knowledge, reliability
from .assembly import (CLASSIFY_SYSTEM, HEADING_MAP_SYSTEM, KNOWLEDGE_NOTES_MAX_CHARS,
                       build_classify_user, build_edit_user, build_generate_user,
                       build_heading_map_user, memo_messages, system_with_knowledge)
from .rules_client import compose_system
from .providers import make_embedder, make_provider
from .trace import untraceable_numbers


log = logging.getLogger("cam.genai")

settings = get_settings("genai")
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM genai-gateway")
# Every model call's deadline is fixed the moment its request arrives: the
# deadline setting, or less where the caller says it waits less (ADR-0043).
app.add_middleware(reliability.CallerTimeoutMiddleware, settings=settings)

# The LLM egress config is env defaults, overlaid with admin-set overrides
# fetched from master-config (non-secret fields only; the API key is ALWAYS
# from env, NFR-06). Overrides load lazily and are refreshed by /reload, which
# master-config calls when an admin saves — so changes apply without a restart.
_provider = None
_embedder = None
_overrides: dict | None = None

# genai_max_tokens is no longer one (D-23): a ceiling saved from the old
# screen would bring a cap back.
_LLM_OVERRIDE_FIELDS = ("llm_provider", "genai_model", "genai_base_url", "genai_temperature",
                        "genai_timeout_seconds", "genai_auth_scheme",
                        "genai_api_key_env",
                        "genai_embed_provider", "genai_embed_model", "genai_embed_base_url",
                        "genai_embed_api_key_env", "genai_embed_dim",
                        "azure_openai_endpoint", "azure_openai_api_version",
                        "azure_openai_api_key_env", "azure_openai_reasoning")


def _load_overrides() -> dict:
    """Admin-set LLM overrides from master-config; {} on any failure (env only),
    so the gateway keeps working if master-config is unreachable."""
    try:
        with gateway_client(settings, timeout=5.0) as client:
            resp = client.get("/api/masters/llm-config", headers=gateway_headers(settings))
            if resp.status_code < 400:
                data = resp.json() or {}
                return {k: v for k, v in data.items()
                        if k in _LLM_OVERRIDE_FIELDS and v is not None}
    except Exception:  # fail-open to environment defaults
        pass
    return {}


def _effective_settings():
    global _overrides
    if _overrides is None:
        _overrides = _load_overrides()
    return settings.model_copy(update=_overrides) if _overrides else settings


def get_provider():
    global _provider
    if _provider is None:
        _provider = make_provider(_effective_settings())
    return _provider


def get_embedder():
    """Embedding provider singleton (built lazily from the effective config,
    independent of the chat provider — see providers.make_embedder)."""
    global _embedder
    if _embedder is None:
        _embedder = make_embedder(_effective_settings())
    return _embedder


def _provider_offline() -> bool:
    """Whether the configured provider runs a model at all.

    Reported alongside `model` on every response so a consumer can SAY that a
    verdict came from a stand-in, structurally rather than by matching a phrase in
    a note. `getattr` with a default because a provider is duck-typed here: a real
    provider that forgot the attribute is reported as a real provider, which is the
    truthful reading for every provider that actually calls a model.
    """
    return bool(getattr(get_provider(), "offline", False))


def _call_block(result) -> dict:
    """The per-call record (attempts, request id, the model asked for and the
    one that answered), on a response only when the provider made a real call.
    The offline provider makes none, so a mock response is byte-for-byte what it
    was (ADR-0043), except that its stand-in cache reports what a provider's
    cache would have served when a long prefix repeats (D-19, A6)."""
    call = getattr(result, "call", None)
    return {"call": call} if call else {}


# A prompt at least this long whose provider counted fewer than one token for
# every 8 characters was not read in full: no tokenizer gives 8 characters a
# token on memo text (3.5 to 4.5 is usual), and a server that silently keeps only
# its context window does (D-19).
READ_IN_PART_MIN_CHARS = 16_000
READ_IN_PART_CHARS_PER_TOKEN = 8


def _require_read_in_full(result, system: str, user: str) -> None:
    """Refuse an answer the model's server gave after reading only part of the
    prompt: 413 `prompt_truncated`. Only a count the provider reported is
    checked, never an estimate, so the offline provider never is.

    The call was answered and billed all the same, so the details carry what
    the provider counted: the input tokens (`tokens_counted`) and, when it
    reported them, the output tokens (`output_tokens`). Orchestration adds both
    to the step and to the job's totals (RC-VB7-RES)."""
    usage = getattr(result, "usage", None) or {}
    if usage.get("method") != "provider":
        return
    tokens = usage.get("input_tokens")
    if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
        return
    chars = len(system) + len(user)
    if chars >= READ_IN_PART_MIN_CHARS and tokens * READ_IN_PART_CHARS_PER_TOKEN < chars:
        details = {"chars_sent": chars, "tokens_counted": tokens}
        out = usage.get("output_tokens")
        if isinstance(out, int) and not isinstance(out, bool) and out > 0:
            details["output_tokens"] = out
        raise ApiError(413, "prompt_truncated",
                       "the model's server read only part of the prompt", details)


def _read_in_full(call, request: dict, system: str, user: str):
    """`call(request, system, user)`, for a call whose prompt can be long. A
    prompt the model refuses as too long (413 `prompt_too_long`) says how long
    it was: `chars_sent`, the system and user turns genai built, as a prompt
    read only in part does (FX2H-3). The caller measures the refused prompt
    by it. An answer given after reading only part of the prompt is refused
    (`_require_read_in_full`)."""
    try:
        result = call(request, system, user)
    except ApiError as exc:
        if exc.code == reliability.PROMPT_TOO_LONG:
            details = exc.details if isinstance(exc.details, dict) else {}
            exc.details = {**details, "chars_sent": len(system) + len(user)}
        raise
    _require_read_in_full(result, system, user)
    return result


def _with_files(call, request: dict, build):
    """`(result, report)`: `call` on the prompt `build(docs)` makes, with each
    document the plan offered as a file sent as the PDF where it can be
    (D-25, document_objects.prepare). An endpoint that refuses the request with
    its files is sent the text instead, within the same call's time; one that
    refused a file is not sent files again until genai reloads its provider.
    `report` is None when no document was offered as a file, and such a call
    is built exactly as it always was."""
    docs = request["grounding_docs"]
    provider = get_provider()
    prepared = document_objects.prepare(
        docs, provider, _effective_settings(),
        knowledge_chars=len(request.get("knowledge_block") or ""))
    if prepared is None or not prepared.sent:
        system, user = build(docs)
        return (_read_in_full(call, request, system, user),
                prepared.report() if prepared is not None else None)
    system, user = build(prepared.docs)
    try:
        return _read_in_full(call, request, system, user), prepared.report()
    except ApiError as exc:
        why = document_objects.refusal(exc)
        if why is None:
            raise
        # codes and counts only (NFR-06): never the provider's words
        log.warning("model call: the endpoint did not take %d PDF file(s) (%s, %s); "
                    "sending their text", len(prepared.sent), exc.code,
                    (exc.details or {}).get("status") if isinstance(exc.details, dict) else "")
    system, user = build(docs)
    result = _read_in_full(call, request, system, user)
    if why == "refused":
        # the text went where the files did not: it was the files
        provider.files_refused = True
    return result, prepared.report(fallback=why)


def _files_block(report: dict | None) -> dict:
    """`{"document_objects": report}` on a response whose request offered a
    file; empty otherwise, so every other response is what it was."""
    return {"document_objects": report} if report is not None else {}


@app.post("/api/genai/reload")
def reload_provider(principal: Principal = Depends(require_service)):
    """Re-read the admin LLM config and rebuild the provider (no restart).
    master-config calls this when the config is saved."""
    global _provider, _embedder, _overrides
    _overrides = _load_overrides()
    _provider = None
    _embedder = None  # embedding config is admin-overridable too — rebuild it
    eff = _effective_settings()
    return {"reloaded": True, "provider": eff.llm_provider, "model": eff.genai_model}


@app.get("/api/genai/config")
def config(principal: Principal = Depends(require_service)):
    """Non-secret view of the EFFECTIVE LLM egress config (env overlaid with
    admin overrides). The key value is never returned — only whether the
    configured env var is populated (NFR-06)."""
    import os
    eff = _effective_settings()
    policy = reliability.Policy.from_settings(eff)
    return {
        "provider": eff.llm_provider,
        "model": eff.genai_model,
        "base_url": eff.genai_base_url or None,
        # no platform ceiling on a reply (D-23); the model's own is below
        "max_tokens": None,
        "temperature": eff.genai_temperature,
        "timeout_seconds": eff.genai_timeout_seconds,
        # the retry point (ADR-0043): the whole of one call, the attempts it may
        # make, and the longest any one attempt can run, which is the whole
        # deadline since the caps came off (D-23)
        "deadline_seconds": policy.deadline_seconds,
        "max_attempts": policy.max_attempts,
        "attempt_timeout_seconds": policy.deadline_seconds,
        "auth_scheme": eff.genai_auth_scheme,
        "api_key_env": eff.genai_api_key_env,
        "api_key_configured": bool(os.environ.get(eff.genai_api_key_env)),
        # embedding egress, for the hybrid passage ranking (ADR-0049)
        "embed_provider": eff.genai_embed_provider,
        "embed_model": eff.genai_embed_model or None,
        "embed_base_url": (eff.genai_embed_base_url or eff.genai_base_url) or None,
        "embed_dim": eff.genai_embed_dim,
        "embed_api_key_env": eff.genai_embed_api_key_env,
        "embed_api_key_configured": bool(os.environ.get(eff.genai_embed_api_key_env)),
        # Azure OpenAI (chat/embeddings when provider == azure)
        "azure_endpoint": eff.azure_openai_endpoint or None,
        "azure_api_version": eff.azure_openai_api_version,
        "azure_reasoning": eff.azure_openai_reasoning,
        "azure_api_key_env": eff.azure_openai_api_key_env,
        "azure_api_key_configured": bool(os.environ.get(eff.azure_openai_api_key_env)),
        # the reading pass's prompt version: a reading made under another one is
        # read again, never reused in a later run (D-19, A7)
        "reading_prompt_version": agents.reading_prompt_version(),
        # the model's own limits as its provider reports them (D-23): a run sizes
        # each call's documents to the window, and a reply runs to the model's
        # own maximum. Absent where the provider does not say.
        **_model_limits(),
        # whether a PDF the plan sends whole may go as the file itself, and the
        # limits the plan holds the files to (D-25)
        "document_objects": _files_status(eff),
        # the hosts the effective configuration would call, and the model egress
        # list's verdict on them, computed without building a client (CPS U4f)
        "egress": _egress_block(eff),
    }


def _egress_block(eff) -> dict:
    return {"chatHosts": llm_egress.chat_hosts(eff),
            "embedHosts": llm_egress.embed_hosts(eff),
            "refusal": llm_egress.refusal(eff, "chat") or llm_egress.refusal(eff, "embed")}


def _files_status(eff) -> dict:
    try:
        return document_objects.status(get_provider(), eff)
    except Exception:  # noqa: BLE001 - a provider that cannot be built takes no file
        return {"enabled": False, "reason": "provider"}


def _model_limits() -> dict:
    try:
        limits_found = getattr(get_provider(), "model_limits", lambda: {})() or {}
    except Exception:  # noqa: BLE001 - a lookup failure is "not reported"
        return {}
    return {k: v for k, v in limits_found.items()
            if k in ("context_window_tokens", "max_output_tokens") and isinstance(v, int)}


class DocumentFile(BaseModel):
    """A PDF the plan offers to send as the file itself (D-25): which document,
    of which case, and what the plan saw of it. genai fetches the file from the
    document service and sends it only when it is this file (`sha256`)."""
    doc_id: str = Field(min_length=1, max_length=64)
    case_id: str = Field(default="", max_length=64)
    media_type: str = Field(default="application/pdf", max_length=64)
    sha256: str = Field(default="", max_length=64)
    pages: int = Field(default=0, ge=0, le=1_000_000)
    bytes: int = Field(default=0, ge=0)
    # what the plan counted the file as, in tokens: its pages' pictures and its text
    est_tokens: int = Field(default=0, ge=0)


class GroundingDoc(BaseModel):
    doctype_code: str = "unknown"
    label: str = ""
    text: str = ""
    # How the plan sent a document that does not fit one call (D-19):
    # {"mode": "parts" | "passages" | "missing", "pages_total", "chars", "parts",
    # "unread"}. The wrapper says so in a note before the document. None for a
    # document sent whole, which is wrapped as it always was.
    reading: dict | None = None
    # Set when the plan offers the PDF as the file itself (D-25). `text` stays
    # the platform's extract: the figure checks and the fact guard read it, and
    # it is what the model is sent when the file is not.
    file: DocumentFile | None = None


class Layers(BaseModel):
    global_rules: str | None = None
    template_instructions: str | None = None
    section_prompt: str


class ModelOverrides(BaseModel):
    # bounds from the table of limits (ADR-0046), the same as a prompt master's
    model: str | None = None
    temperature: float | None = limits.field(limits.OVERRIDES, "temperature")
    max_tokens: int | None = limits.field(limits.OVERRIDES, "max_tokens")


class GenerateRequest(BaseModel):
    mode: Literal["section"] = "section"
    layers: Layers
    placeholders: dict = {}
    grounding_docs: list[GroundingDoc] = []
    preferences: dict | None = None
    fixed_format: bool = False
    length_guidance: str | None = None
    model_overrides: ModelOverrides | None = None
    # agentic pipeline (summarisation role): extraction-agent facts as primary
    # grounding, check-agent feedback for bounded revision loops, governed rules
    extracted_facts: list[dict] = []
    feedback: dict | None = None
    agent_rules: str | None = None
    # whose rules those are, for the label in the assembled prompt. Generation's
    # own agent is summarisation, which is the default when a caller says nothing.
    agent_role: str = "summarisation"
    # The memo's knowledge-base block, frozen on its run and sent unchanged first
    # in every one of its model calls, so the provider can cache it. Guidance,
    # never evidence, and with no size cap (ADR-0048, D-15). The other memo
    # routes below take the same field.
    knowledge_block: str = ""
    # The figures of the stretches the reading pass read of each document sent in
    # parts, as `extract_numbers` gives them: a figure among them is traced (D-19).
    source_numbers: list[str] = Field(default=[], max_length=500_000)


class EditRequest(BaseModel):
    current_content: str
    instruction: str = Field(min_length=1)
    scope: Literal["document", "section"] = "section"
    grounding_docs: list[GroundingDoc] = []
    preferences: dict | None = None
    # The two GOVERNED rule layers, resolved by the caller from the prompt masters
    # and passed through — the same two the generation request carries. Optional so
    # a caller that cannot reach master-config still gets an answer, on house
    # defaults alone; the caller says which versions were in force (ADR-0022).
    global_rules: str | None = None
    agent_rules: str | None = None
    knowledge_block: str = ""
    # What a full reading of the attached documents took from them (D-19), in
    # the reading's fact shape; rendered before the documents.
    facts: list[dict] = []


@app.post("/api/genai/generate")
def generate(body: GenerateRequest, principal: Principal = Depends(require_service)):
    request = body.model_dump()
    instructions = compose_system(request["layers"], request["preferences"],
                                  request["fixed_format"], request["length_guidance"],
                                  agent_rules=request.get("agent_rules"),
                                  agent_role=request.get("agent_role") or "summarisation")
    result, files = _with_files(get_provider().generate, request, lambda docs: memo_messages(
        request.get("knowledge_block") or "", instructions, docs,
        lambda with_documents: build_generate_user(
            request["layers"]["section_prompt"], docs,
            request.get("extracted_facts"), request.get("feedback"),
            with_documents=with_documents)))

    # FR-D04: numbers in the draft must trace to grounding or case context
    # (KPI benchmarks and placeholder values are legitimate context). A figure
    # in a fact's quote, or in a stretch of a document the reading pass read
    # (`source_numbers`), is traced too (D-19).
    context = " ".join(str(v) for v in request["placeholders"].values())
    grounding_texts = [d["text"] for d in request["grounding_docs"]]
    fact_texts = [f"{f.get('value', '')} {f.get('quote', '')}"
                  for f in request.get("extracted_facts") or [] if isinstance(f, dict)]
    read_numbers = set(request.get("source_numbers") or [])
    flagged = [n for n in untraceable_numbers(result.content, grounding_texts + fact_texts,
                                              context) if n not in read_numbers]
    # Figure-level citations, computed here for the same reason the backstop is:
    # this is where the draft and the evidence behind it are both in hand. The
    # backstop says which figures are unsupported; the citations say what supports
    # the rest, and a computed ratio cites the statements it is computed FROM.
    grounding_numbers = set(read_numbers)
    for text in [*grounding_texts, *fact_texts, context]:
        grounding_numbers |= extract_numbers(text)
    # Numbers whose ONLY appearance is in material from outside the bank's file.
    # Passed so an unattributed figure can say it came from the web rather than
    # reading as an extraction shortfall — the two are different findings and a
    # reviewer acts on them differently (ADR-0026).
    external_numbers: set[str] = set()
    internal_numbers: set[str] = set()
    for doc in request["grounding_docs"]:
        target = (external_numbers
                  if external_queries.is_external(doc.get("doctype_code", ""))
                  else internal_numbers)
        target |= extract_numbers(doc["text"])
    external_numbers -= internal_numbers | extract_numbers(context)
    citations = cite_figures(result.content, request.get("extracted_facts") or [],
                             grounding_numbers, external_numbers)
    return {"content": result.content, "model": result.model, "usage": result.usage,
            "offline": _provider_offline(),
            "untraceable_numbers": flagged, "citations": citations, **_call_block(result),
            **_files_block(files)}


class ExtractRequest(BaseModel):
    section_prompt: str
    grounding_docs: list[GroundingDoc] = []
    placeholders: dict = {}
    agent_rules: str | None = None
    model_overrides: ModelOverrides | None = None
    knowledge_block: str = ""


@app.post("/api/genai/extract")
def extract(body: ExtractRequest, principal: Principal = Depends(require_service)):
    """EXTRACTION AGENT: structured, source-attributed facts for one section.

    EXTERNAL GROUNDING IS WITHHELD FROM THIS AGENT (ADR-0026). Its facts are what
    `cite_figures` traces a printed figure to, so a number lifted from a news
    snippet used to become a `quoted` fact — and in the evidence panel a reviewer
    could not tell it from a figure traced to the audited accounts. A document the
    bank holds is evidence: received, hashed, tagged, attributed. A web snippet is
    context.

    Withheld HERE, at the boundary, rather than by the caller. Any caller of this
    route gets the guarantee, and it is deterministic — an alternative that kept
    the docs and marked the resulting facts would rest on a model reporting its own
    source honestly, which is exactly the thing that must not be load-bearing.

    The web text is NOT withheld from the summarisation agent: prose may quote a
    sector outlook, and the no-fabrication backstop needs the same text in its
    grounding or it would flag a figure genuinely present in a snippet as invented.

    With a knowledge-base block in the prompt, a fact is kept only when its quote
    is in one of the documents the extractor was shown (ADR-0048): the block is
    guidance on how memos are written, and a fact it alone supports is not
    evidence about this borrower.
    """
    request = body.model_dump()
    withheld = [d for d in request["grounding_docs"]
                if external_queries.is_external(d.get("doctype_code", ""))]
    request["grounding_docs"] = [d for d in request["grounding_docs"]
                                 if not external_queries.is_external(d.get("doctype_code", ""))]
    if withheld:
        log.info("extraction: withheld %d external grounding doc(s) from the fact "
                 "extractor (%s)", len(withheld),
                 ", ".join(sorted({d.get("doctype_code", "") for d in withheld})))
    block = request.get("knowledge_block") or ""
    instructions = agents.role_system(agents.EXTRACTION_SYSTEM, request.get("agent_rules"))
    result, files = _with_files(get_provider().extract, request, lambda docs: memo_messages(
        block, instructions, docs,
        lambda with_documents: agents.build_extract_user(
            request["section_prompt"], docs, with_documents=with_documents)))
    parsed = agents.parse_agent_json(result.content, "facts")
    facts = [f for f in (parsed or {}).get("facts", []) if isinstance(f, dict)]
    dropped = 0
    if block.strip():
        facts, dropped = agents.facts_from_grounding(facts, request["grounding_docs"])
        if dropped:
            log.info("extraction: dropped %d fact(s) whose quote is in no source document",
                     dropped)
    return {"facts": facts, "parse_ok": parsed is not None,
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(),
            # so a caller can record that this section HAD external grounding the
            # fact extractor was not shown, rather than inferring it from silence
            "external_docs_withheld": len(withheld),
            # only when there were any, so a response without a block is unchanged
            **({"facts_dropped": dropped} if dropped else {}), **_call_block(result),
            **_files_block(files)}


class MaterialityRequest(BaseModel):
    draft: str
    facts: list[dict] = []
    industry_kpis: str = ""
    # The obligor's negotiated TM-RAC parameters, where this section was given
    # them (ADR-0012). An unaddressed departure from appetite is a MATERIAL
    # omission, so a checker that cannot see the parameters grades the draft
    # blind on exactly the point the credit committee cares about.
    rac_parameters: str = ""
    section_prompt: str = ""
    agent_rules: str | None = None
    knowledge_block: str = ""
    # No documents block (D-19, A6(a) as amended): a check works from the draft
    # and the facts, and shares the knowledge block's cached prefix only. A
    # `grounding_docs` key from an older caller is ignored, as any field this
    # model does not have is.


@app.post("/api/genai/materiality")
def materiality(body: MaterialityRequest, principal: Principal = Depends(require_service)):
    """MATERIALITY CHECK AGENT: does the draft cover everything material?

    Laid out as it was before whole-document reading: the knowledge block,
    then the check's instructions; the user turn is the section task, the KPI
    framework, the obligor's RAC parameters when they are sent (FX2H-2), the
    facts and the draft."""
    request = body.model_dump()
    system = system_with_knowledge(
        request.get("knowledge_block") or "",
        agents.role_system(agents.MATERIALITY_SYSTEM, request.get("agent_rules")))
    user = agents.build_materiality_user(request["draft"], request["facts"],
                                         request["industry_kpis"], request["section_prompt"],
                                         request["rac_parameters"])
    result = get_provider().materiality(request, system, user)
    parsed = agents.parse_agent_json(result.content, "passed")
    if parsed is None:
        # never invent a verdict: unusable reply -> explicit unchecked outcome
        parsed = {"passed": None, "omissions": [], "flags": [],
                  "notes": "materiality reply was not parseable; check skipped"}
    return {**{"passed": parsed.get("passed"),
               "omissions": [str(o) for o in parsed.get("omissions", [])][:20],
               "flags": [str(f) for f in parsed.get("flags", [])][:20],
               "notes": str(parsed.get("notes", ""))[:300]},
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class ConsistencyRequest(BaseModel):
    draft: str
    facts: list[dict] = []
    # The case's values, the KPI framework and the RAC parameters, as the worker
    # sends them (FX2H-2): what the draft may rely on that is not among the facts.
    context: str = ""
    other_sections: dict[str, list[str]] = {}
    agent_rules: str | None = None
    knowledge_block: str = ""
    # no documents block, as on the materiality check


@app.post("/api/genai/consistency")
def consistency(body: ConsistencyRequest, principal: Principal = Depends(require_service)):
    """CONSISTENCY CHECK AGENT: draft vs extracted facts vs other sections.

    The user turn starts with the context the worker sends, when it sends any
    (FX2H-2), then the facts, the other sections' figures and the draft."""
    request = body.model_dump()
    system = system_with_knowledge(
        request.get("knowledge_block") or "",
        agents.role_system(agents.CONSISTENCY_SYSTEM, request.get("agent_rules")))
    user = agents.build_consistency_user(request["draft"], request["facts"],
                                         request["other_sections"], request["context"])
    result = get_provider().consistency(request, system, user)
    parsed = agents.parse_agent_json(result.content, "passed")
    if parsed is None:
        parsed = {"passed": None, "inconsistencies": [],
                  "notes": "consistency reply was not parseable; check skipped"}
    return {**{"passed": parsed.get("passed"),
               "inconsistencies": [str(i) for i in parsed.get("inconsistencies", [])][:20],
               "notes": str(parsed.get("notes", ""))[:300]},
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class DeviationRequest(BaseModel):
    """Memo-level policy/RAC assessment. ``checklist`` items are the resolved
    policy items + RAC criteria, each with a stable ``ref`` the verdict quotes
    back so findings can be attributed to their governing master."""
    checklist: list[dict] = []
    sections: list[dict] = []
    facts: list[dict] = []
    transaction: dict = {}
    agent_rules: str | None = None
    knowledge_block: str = ""


# Two outcome vocabularies, because a credit-policy CONTROL and a target-market
# PARAMETER are not the same kind of claim (ADR-0012). A control is tested and
# either met or not; a parameter is an envelope, and a departure from it is an
# exception to justify rather than a failure.
_POLICY_OUTCOMES = {"compliant", "deviation", "not_assessable"}
_RAC_OUTCOMES = {"within", "outside", "not_positioned"}

# A model handed both halves in one prompt will sometimes answer a parameter in
# compliance words, and vice versa. Translating is strictly better than
# discarding: the judgement was made, only the label came from the wrong list.
_ACROSS_VOCABULARIES = {
    ("rac", "compliant"): "within", ("rac", "deviation"): "outside",
    ("rac", "not_assessable"): "not_positioned", ("rac", "breach"): "outside",
    ("policy", "within"): "compliant", ("policy", "outside"): "deviation",
    ("policy", "not_positioned"): "not_assessable", ("policy", "breach"): "deviation",
}


def _normalise_outcome(raw: object, kind: str | None) -> str:
    """The outcome, in the vocabulary of the half the item belongs to.

    An unrecognised outcome falls to that half's "could not conclude" — never to
    the favourable end. For a control that means `not_assessable`, never
    `compliant`, because a silent pass would mislead the committee. For a
    parameter it means `not_positioned`, never `within`, for the same reason: the
    memo would report appetite as satisfied on no evidence.
    """
    half = "rac" if kind == "rac" else "policy"
    allowed = _RAC_OUTCOMES if half == "rac" else _POLICY_OUTCOMES
    status = str(raw or "").strip().lower()
    if status in allowed:
        return status
    translated = _ACROSS_VOCABULARIES.get((half, status))
    if translated:
        return translated
    return "not_positioned" if half == "rac" else "not_assessable"


@app.post("/api/genai/deviations")
def deviations(body: DeviationRequest, principal: Principal = Depends(require_service)):
    """POLICY & RAC DEVIATION AGENT: assess the drafted memo against the bank's
    credit policy and risk-acceptance criteria (FR-D09)."""
    request = body.model_dump()
    system = system_with_knowledge(
        request.get("knowledge_block") or "",
        agents.role_system(agents.DEVIATION_SYSTEM, request.get("agent_rules")))
    user = agents.build_deviation_user(request["checklist"], request["sections"],
                                       request["facts"], request["transaction"])
    result = get_provider().deviations(request, system, user)
    parsed = agents.parse_agent_json(result.content, "findings")
    if parsed is None:
        # fail open per role semantics: an unparseable reply never invents a
        # verdict — every item is reported as not assessed.
        parsed = {"findings": [], "notes": "deviation reply was not parseable; no verdicts"}
    kinds = {str(c.get("ref")): c.get("kind") for c in request.get("checklist") or []
             if c.get("ref")}
    findings = []
    for f in parsed.get("findings", [])[:200]:
        if not isinstance(f, dict) or not f.get("ref"):
            continue
        ref = str(f["ref"])[:120]
        findings.append({"ref": ref,
                         "status": _normalise_outcome(f.get("status"), kinds.get(ref)),
                         "observed": str(f.get("observed", ""))[:300],
                         "rationale": str(f.get("rationale", ""))[:600]})
    return {"findings": findings, "notes": str(parsed.get("notes", ""))[:300],
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class RacExtractionRequest(BaseModel):
    """The uploaded RAC sheet(s) for one obligor. ``documents`` are
    {doctype_code, label, text} — the same shape section grounding uses."""
    documents: list[dict] = []
    agent_rules: str | None = None
    knowledge_block: str = ""


@app.post("/api/genai/rac-criteria")
def rac_criteria(body: RacExtractionRequest, principal: Principal = Depends(require_service)):
    """RAC EXTRACTION AGENT: read the risk-acceptance criteria out of an uploaded
    sheet (ADR-0010).

    Risk-acceptance criteria used to be a governed master, so their shape was
    guaranteed by validation. They are now read out of a document, so the shape is
    guaranteed HERE instead: an unparseable reply returns no criteria rather than a
    guess, an unrecognised operator falls to `qualitative` (still assessed, in
    prose) and an unrecognised severity falls to `deviation` — never to `advisory`,
    which would quietly downgrade a real breach.
    """
    request = body.model_dump()
    system = system_with_knowledge(
        request.get("knowledge_block") or "",
        agents.role_system(agents.RAC_EXTRACTION_SYSTEM, request.get("agent_rules")))
    user = agents.build_rac_extraction_user(request["documents"])
    result = get_provider().rac_criteria(request, system, user)
    parsed = agents.parse_agent_json(result.content, "criteria")
    if parsed is None:
        parsed = {"criteria": [],
                  "notes": "criteria reply was not parseable; no criteria extracted"}
    operators = {"gte", "lte", "eq", "range", "qualitative"}
    severities = {"breach", "deviation", "advisory"}
    bases = {"as_reported", "annualised", "ltm", "forward_12m"}
    out = []
    for c in parsed.get("criteria", [])[:RAC_MAX_CRITERIA]:
        if not isinstance(c, dict) or not str(c.get("metric", "")).strip():
            continue
        operator = str(c.get("operator", "")).strip()
        severity = str(c.get("severity", "")).strip()
        basis = str(c.get("basis") or "").strip()
        out.append({"code": _rac_code(c, len(out)),
                    "metric": str(c["metric"])[:200],
                    "operator": operator if operator in operators else "qualitative",
                    "threshold": str(c.get("threshold", ""))[:200],
                    "unit": str(c.get("unit", ""))[:32],
                    "severity": severity if severity in severities else "deviation",
                    "basis": basis if basis in bases else "",
                    "guidance": str(c.get("guidance", ""))[:600],
                    "quote": str(c.get("quote", ""))[:600]})
    return {"criteria": out, "notes": str(parsed.get("notes", ""))[:300],
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


# One obligor's RAC sheet, not a policy manual. Beyond this the deviation prompt
# cannot carry the criteria anyway, and the cap is reported rather than silent.
RAC_MAX_CRITERIA = 40


def _rac_code(criterion: dict, index: int) -> str:
    """A slug, always. The code is the identity a finding's ``ref`` is built from,
    so a criterion that arrives without one still gets a stable handle."""
    import re
    raw = str(criterion.get("code") or criterion.get("metric") or "")
    slug = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")[:40].strip("_")
    return slug or f"rac_{index + 1:02d}"


class ReconcileSection(BaseModel):
    section_code: str
    name: str = ""
    # WHO this block is about. A per-entity section is one block per party, so
    # the section code alone does not identify a block — keying on it kept only
    # the last party's and re-drafted that one to resolve a non-conflict.
    subject_name: str = ""
    content: str = ""
    figures: list[str] = []


class ReconcileRequest(BaseModel):
    sections: list[ReconcileSection] = Field(min_length=1)
    agent_rules: str | None = None
    knowledge_block: str = ""


def _reconcile_verdicts(request: dict, parsed: dict | None) -> list[dict]:
    """One verdict per BLOCK, keyed on (section_code, subject).

    A per-entity section is one block per party, and this was keyed on the
    section code alone — so several blocks collapsed to one key, only the last
    party's could be flagged, and that one was re-drafted to resolve figures
    that legitimately differ because they belong to different obligors. Pure, so
    the keying is tested without a provider.
    """
    verdicts_in = (parsed or {}).get("sections") if parsed else None
    refs = {(s["section_code"], s.get("subject_name") or "")
            for s in request["sections"]}
    by_ref: dict[tuple[str, str], dict] = {}
    for v in (verdicts_in or []):
        if not isinstance(v, dict):
            continue
        ref = (v.get("section_code"), str(v.get("subject") or ""))
        if ref not in refs:
            # A reply that echoed the code and dropped the subject still
            # resolves, on a section that has only one block. On a per-entity
            # section it does not, and guessing which party it meant is how a
            # sibling's block gets re-drafted for somebody else's figure.
            single = [r for r in refs if r[0] == v.get("section_code")]
            if len(single) != 1:
                continue
            ref = single[0]
        by_ref[ref] = {
            "section_code": ref[0], "subject": ref[1],
            # fail-open: a section absent/mis-shaped in the reply is consistent
            "consistent": bool(v.get("consistent", True)),
            "issues": [str(i) for i in (v.get("issues") or [])][:20],
            "guidance": str(v.get("guidance", ""))[:600]}
    # every input block gets a verdict; ones the model omitted default consistent
    return [by_ref.get(ref, {"section_code": ref[0], "subject": ref[1],
                             "consistent": True, "issues": [], "guidance": ""})
            for ref in ((s["section_code"], s.get("subject_name") or "")
                        for s in request["sections"])]


@app.post("/api/genai/reconcile")
def reconcile(body: ReconcileRequest, principal: Principal = Depends(require_service)):
    """CROSS-SECTION RECONCILIATION AGENT: sees every drafted section together and
    returns, per section, whether it must be revised for cross-section consistency
    and guidance on how. Unparseable/short replies fail open to all-consistent so a
    bad reply never forces a spurious rewrite."""
    request = body.model_dump()
    system = system_with_knowledge(
        request.get("knowledge_block") or "",
        agents.role_system(agents.RECONCILE_SYSTEM, request.get("agent_rules")))
    user = agents.build_reconcile_user(request["sections"])
    result = get_provider().reconcile(request, system, user)
    parsed = agents.parse_agent_json(result.content, "sections")
    sections_out = _reconcile_verdicts(request, parsed)
    return {"sections": sections_out, "parse_ok": parsed is not None,
            "notes": str((parsed or {}).get("notes", ""))[:300],
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class ClassifyDoctype(BaseModel):
    code: str
    name: str = ""
    description: str = ""
    synonyms: list[str] = []
    keywords: list[str] = []


class ClassifyRequest(BaseModel):
    filename: str = ""
    text: str = ""
    doctypes: list[ClassifyDoctype] = Field(min_length=1)


@app.post("/api/genai/classify")
def classify(body: ClassifyRequest, principal: Principal = Depends(require_service)):
    """Semantic document classification against the doc-type master — the
    fallback the tagging service uses when name/keyword matching reveals
    nothing (FR-C04). The model must pick from the supplied catalogue or
    return null; unparseable or invented codes degrade to null (fail-open)."""
    import json

    request = body.model_dump()
    user = build_classify_user(request["filename"], request["text"], request["doctypes"])
    result = get_provider().classify(request, CLASSIFY_SYSTEM, user)

    code, confidence, rationale = None, 0.0, "model reply was not parseable"
    raw = result.content.strip()
    if raw.startswith("```"):
        raw = raw.strip("`").lstrip("json").strip()
    try:
        parsed = json.loads(raw)
        valid_codes = {d["code"] for d in request["doctypes"]}
        if parsed.get("code") in valid_codes:
            code = parsed["code"]
        confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.0))))
        rationale = str(parsed.get("rationale", ""))[:300]
    except (ValueError, TypeError, AttributeError):
        pass
    return {"code": code, "confidence": confidence if code else 0.0,
            "rationale": rationale, "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class MapSection(BaseModel):
    section_code: str
    name: str = ""
    # The section's statement of purpose, from its GOVERNED prompt, bounded by
    # the caller. The bank's own configuration text — never borrower data, never
    # memo content, never a figure (ADR-0032).
    purpose: str = ""


class MapHeadingsRequest(BaseModel):
    """What is left to place, and the headings it may go to.

    Both lists are bounded: a template with three hundred headings is a template
    whose headings are not section anchors, and a request that large is a cost
    with no answer in it.
    """
    sections: list[MapSection] = Field(min_length=1, max_length=60)
    headings: list[str] = Field(min_length=1, max_length=200)


@app.post("/api/genai/map-headings")
def map_headings(body: MapHeadingsRequest,
                 principal: Principal = Depends(require_service)):
    """Map unplaced memo sections onto a bank template's unclaimed headings.

    Called ONCE, when a template is uploaded — never during an export. That is
    the whole reason this endpoint is allowed to exist: `house.py` guarantees
    that an export is a pure function of stored content plus the template, so a
    model that ran at export time would make two exports of one finalised memo
    differ with nothing in the trail saying so. Here the answer becomes stored
    configuration, reviewed and correctable (ADR-0032).

    A CHOICE FROM A CLOSED SET, enforced here rather than trusted: a heading the
    request did not offer is dropped, a heading a previous mapping in the same
    reply already took is dropped, and a section the request did not ask about is
    dropped. So the worst a confused model can do is decline — it cannot invent
    an anchor, and it cannot place two sections on one heading.

    Confidence is clamped but NOT floored here. Where the floor sits is the
    consumer's policy, not this endpoint's, and `headingmap.MIN_AI_CONFIDENCE`
    is where it lives; returning the number the model gave keeps that one
    decision in one place.
    """
    import json

    request = body.model_dump()
    user = build_heading_map_user(request["sections"], request["headings"])
    result = get_provider().map_headings(request, HEADING_MAP_SYSTEM, user)

    offered = {h for h in request["headings"]}
    asked = {s["section_code"] for s in request["sections"]}
    mappings: list[dict] = []
    seen_sections: set[str] = set()
    taken: set[str] = set()
    discarded: list[dict] = []

    raw = result.content.strip()
    if raw.startswith("```"):
        raw = raw.strip("`").lstrip("json").strip()
    try:
        parsed = json.loads(raw)
        for item in (parsed.get("mappings") or [])[:len(asked) * 2]:
            code = str(item.get("section_code") or "")
            heading = item.get("heading")
            heading = "" if heading is None else str(heading)
            try:
                confidence = max(0.0, min(1.0, float(item.get("confidence", 0.0))))
            except (TypeError, ValueError):
                confidence = 0.0
            reason = str(item.get("reason") or "")[:300]

            why = ""
            if code not in asked:
                why = "a section this request did not ask about"
            elif code in seen_sections:
                why = "a second answer for a section already answered"
            elif not heading:
                why = ""  # a declined section: correct, and not a discard
            elif heading not in offered:
                why = "a heading this template does not carry"
            elif heading in taken:
                why = "a heading another mapping in this reply already took"

            if why:
                discarded.append({"section_code": code, "heading": heading[:120],
                                  "why": why})
                continue
            seen_sections.add(code)
            if not heading:
                continue
            taken.add(heading)
            mappings.append({"section_code": code, "heading": heading,
                             "confidence": confidence, "reason": reason})
    except (ValueError, TypeError, AttributeError):
        # Fail OPEN. A template upload must not fail because a model replied with
        # prose: the deterministic ladder already placed what it could, and the
        # rest is appended and disclosed exactly as it was before this existed.
        discarded.append({"section_code": "", "heading": "",
                          "why": "the model reply was not parseable JSON"})

    return {"mappings": mappings,
            # Returned rather than only logged: "the model named a heading this
            # template does not carry" is the single most useful thing an
            # administrator can be told about a mapping that came back thin.
            "discarded": discarded[:40],
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class ReadTermsRequest(BaseModel):
    """One site's terms of use, as text, and the site they came from.

    Bounded at what the retrieval gate sends. Above it the request is refused
    rather than cut: a reading of the first part of a site's terms is a reading
    that never saw the rest, and the rest is where a ban on robots can sit.
    """
    text: str = Field(default="", max_length=60_000)
    site: str = Field(default="", max_length=500)


_TERMS_VERDICTS = ("permitted", "forbidden", "unclear")


def _comparable(text: str) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKC", text or "")
    text = text.translate(str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"',
                                         "\u201d": '"', "\u00a0": " "}))
    return " ".join(text.split()).casefold()


def _terms_reading(raw: str, terms_text: str) -> dict:
    """The model's reply, reduced to the closed set the gate can act on.

    Every way a reply can be unusable lands on the same answer — "unclear" at
    confidence 0.0 — because that is the one reading the gate treats as no
    reading at all. A verdict outside the set is not translated into the
    nearest member: "allowed" may mean permitted, and a gate that guessed so
    would be granting permission on a word the closed set never offered.

    The quote is checked against the text. It is what a permission receipt
    shows compliance as the sentence that decided, so a quote the terms do not
    contain is dropped; and a "permitted" resting on a sentence the site never
    wrote is treated as no reading, because its evidence is invented.
    """
    import math
    import re

    def none(reason: str) -> dict:
        return {"verdict": "unclear", "confidence": 0.0, "quote": "", "reason": reason,
                "language": ""}

    parsed = agents.parse_agent_json(raw, "verdict")
    if parsed is None:
        return none("the model reply was not parseable")
    verdict = str(parsed.get("verdict") or "").strip().lower()
    if verdict not in _TERMS_VERDICTS:
        return none("the model answered outside the closed set")

    value = parsed.get("confidence", 0.0)
    try:
        # bool is an int: a reply of `"confidence": true` is not a probability
        confidence = 0.0 if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        confidence = 0.0
    # Python's json reads NaN and Infinity; neither is a probability, and
    # Infinity clamped would arrive at the gate as certainty.
    confidence = max(0.0, min(1.0, confidence)) if math.isfinite(confidence) else 0.0

    reason = str(parsed.get("reason") or "")[:300]
    quote = str(parsed.get("quote") or "").strip().strip('"\u201c\u201d').strip()[:600]
    if quote and _comparable(quote) not in _comparable(terms_text):
        if verdict == "permitted":
            return none("the model quoted words these terms do not contain")
        quote = ""
        reason = (reason + "; " if reason else "") + "its quote was not found in the terms"

    language = str(parsed.get("language") or "").strip()
    if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?", language):
        language = ""
    return {"verdict": verdict, "confidence": confidence, "quote": quote,
            "reason": reason[:300], "language": language.lower()}


@app.post("/api/genai/read-terms")
def read_terms(body: ReadTermsRequest, principal: Principal = Depends(require_service)):
    """Read a site's terms of use: do they forbid robots or automated access?

    The model rung of the retrieval gate's check 1 (spec §4, §6 layer 1). The
    deterministic reader in the retrieval service decides first and this
    reading can only ever make that answer stricter — or lift a SOFT "unclear"
    to "permitted" when it is confident enough. `combine` there enforces it;
    this endpoint enforces the closed set, so a confused or manipulated model
    can at worst decline.

    Service identity only (NFR-10): the caller is the retrieval service, never
    a person, and the text is a third party's web page.
    """
    request = body.model_dump()
    if not request["text"].strip():
        # Nothing to read is not a question worth a model call, and the answer
        # is the same one every unusable reply gets.
        return {"verdict": "unclear", "confidence": 0.0, "quote": "",
                "reason": "no terms text was supplied", "language": "",
                "model": "", "usage": {}, "offline": _provider_offline()}
    user = agents.build_read_terms_user(request["site"], request["text"])
    result = get_provider().read_terms(request, agents.READ_TERMS_SYSTEM, user)
    reading = _terms_reading(result.content, request["text"])
    return {**reading, "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


# ---- the sector knowledge base (ADR-0048) ------------------------------------
# The two steps the document service calls while an admin's upload becomes part
# of a guide. They write the knowledge block, so neither carries one, and each
# reply is capped at the knowledge-base output setting.

class KnowledgeSection(BaseModel):
    """One section of the bank's memo template, as the guides follow it."""
    code: str = Field(min_length=1)
    name: str = ""
    purpose: str = ""


class KnowledgeEditChange(BaseModel):
    """One change: a passage of the first draft and the same passage signed."""
    draft: str = Field("", max_length=2000)
    signed: str = Field("", max_length=2000)


class KnowledgeEditSection(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field("", max_length=256)
    changes: list[KnowledgeEditChange] = Field(min_length=1, max_length=20)


class KnowledgeEditNotesRequest(BaseModel):
    edits: list[KnowledgeEditSection] = Field(min_length=1, max_length=100)
    sections: list[KnowledgeSection] = Field(min_length=1, max_length=100)
    sector_label: str = ""
    industry_label: str = ""


class KnowledgeNotesRequest(BaseModel):
    # one chunk of a guide; the document service cuts a guide into chunks of at
    # most this size, so no part of it goes unseen
    text: str = Field(min_length=1, max_length=KNOWLEDGE_NOTES_MAX_CHARS)
    sections: list[KnowledgeSection] = Field(min_length=1, max_length=100)
    sector_label: str = ""
    industry_label: str = ""
    kind: str = ""
    product: str = ""
    country: str = ""
    year: int | None = None


def _notes_reading(raw: str, codes: list[str]) -> dict:
    """The notes reply, cut down to what the request asked for.

    Only a text for a section the request named is kept, and every other key is
    named in `dropped_codes`: a note is never filed under a section the template
    does not have. A reply without a `sections` object cannot be read, so it is
    empty notes with `parse_ok` false, which the document service records as an
    unusable reply."""
    parsed = agents.parse_agent_json(raw, "sections")
    sections = parsed.get("sections") if parsed is not None else None
    if not isinstance(sections, dict):
        return {"notes": {"overview": "", "sections": {}}, "dropped_codes": [],
                "parse_ok": False}
    wanted = set(codes)
    overview = parsed.get("overview")
    return {"notes": {"overview": overview if isinstance(overview, str) else "",
                      "sections": {code: text for code, text in sections.items()
                                   if code in wanted and isinstance(text, str)}},
            "dropped_codes": [code for code in sections if code not in wanted],
            "parse_ok": True}


@app.post("/api/genai/knowledge-notes")
def knowledge_notes(body: KnowledgeNotesRequest,
                    principal: Principal = Depends(require_service)):
    """Generic notes, per section of the memo template, from one part of one
    source file: what a good memo covers for the sector, never the borrower."""
    request = body.model_dump()
    # no reply ceiling (D-23): the model's own maximum
    request["model_overrides"] = {}
    user = knowledge.build_notes_user(
        request["text"], request["sections"], sector_label=request["sector_label"],
        industry_label=request["industry_label"], kind=request["kind"],
        product=request["product"], country=request["country"], year=request["year"])
    result = get_provider().knowledge_notes(request, knowledge.KNOWLEDGE_NOTES_SYSTEM, user)
    reading = _notes_reading(result.content, [s["code"] for s in request["sections"]])
    return {**reading, "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


def _no_notes() -> dict:
    return {"notes": {"overview": "", "sections": {}}, "dropped_codes": [],
            "nothing_to_add": False, "parse_ok": False}


def _edit_notes_reading(raw: str, codes: list[str]) -> dict:
    """The edit-notes reply, cut down as `_notes_reading` cuts the notes reply,
    and whether the model found nothing to add: it says so, or its notes for the
    template's sections are empty. Then the notes are empty too. A reply with
    neither key cannot be read: empty notes with `parse_ok` false."""
    parsed = agents.parse_agent_json(raw, "sections")
    if parsed is None:
        parsed = agents.parse_agent_json(raw, "nothing_to_add")
    if parsed is None:
        return _no_notes()
    sections = parsed.get("sections", {})
    if not isinstance(sections, dict):
        return _no_notes()
    wanted = set(codes)
    overview = parsed.get("overview")
    notes = {"overview": overview if isinstance(overview, str) else "",
             "sections": {code: text for code, text in sections.items()
                          if code in wanted and isinstance(text, str)}}
    empty = not notes["overview"].strip() and not any(
        text.strip() for text in notes["sections"].values())
    nothing = parsed.get("nothing_to_add") is True or empty
    return {"notes": {"overview": "", "sections": {}} if nothing else notes,
            "dropped_codes": [code for code in sections if code not in wanted],
            "nothing_to_add": nothing, "parse_ok": True}


@app.post("/api/genai/knowledge-edit-notes")
def knowledge_edit_notes(body: KnowledgeEditNotesRequest,
                         principal: Principal = Depends(require_service)):
    """General lessons, per section of the memo template, from what analysts
    changed in one memo's first draft before they signed it: never about the
    borrower or the deal. "Nothing to add" when no change would hold for other
    memos of the sector."""
    request = body.model_dump()
    # held to the notes route's cap, as a chunk of a guide is: the knowledge
    # service sends at most `knowledge_chunk_chars` of changes, whose ceiling it is
    sent = sum(len(change["draft"]) + len(change["signed"])
               for section in request["edits"] for change in section["changes"])
    if sent > KNOWLEDGE_NOTES_MAX_CHARS:
        raise ApiError.validation(f"edits: at most {KNOWLEDGE_NOTES_MAX_CHARS} characters "
                                  "of changes in one call")
    # no reply ceiling (D-23): the model's own maximum
    request["model_overrides"] = {}
    user = knowledge.build_edit_notes_user(request["edits"], request["sections"],
                                           sector_label=request["sector_label"],
                                           industry_label=request["industry_label"])
    result = get_provider().knowledge_edit_notes(request, knowledge.KNOWLEDGE_EDIT_NOTES_SYSTEM,
                                                 user)
    reading = _edit_notes_reading(result.content, [s["code"] for s in request["sections"]])
    return {**reading, "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class KnowledgeMergeRequest(BaseModel):
    section: KnowledgeSection
    sector_label: str = ""
    current: str = ""
    notes: str = Field(min_length=1)


@app.post("/api/genai/knowledge-merge")
def knowledge_merge(body: KnowledgeMergeRequest,
                    principal: Principal = Depends(require_service)):
    """One guide section with new notes merged in. One section per call, so a
    reply never has to hold the whole guide under the output cap."""
    request = body.model_dump()
    # no reply ceiling (D-23): the model's own maximum
    request["model_overrides"] = {}
    user = knowledge.build_merge_user(request["section"], request["sector_label"],
                                      request["current"], request["notes"])
    result = get_provider().knowledge_merge(request, knowledge.KNOWLEDGE_MERGE_SYSTEM, user)
    parsed = agents.parse_agent_json(result.content, "text")
    text = parsed.get("text") if parsed is not None else None
    # A blank merge is no answer: the notes are never blank, so a reply that
    # kept nothing would wipe the section it was asked to add to.
    usable = isinstance(text, str) and bool(text.strip())
    return {"text": text if usable else "", "parse_ok": usable,
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result)}


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=4096)


@app.post("/api/genai/embed")
def embed(body: EmbedRequest, principal: Principal = Depends(require_service)):
    """Embed one or more texts for the hybrid passage ranking (ADR-0049), which
    only picks which pages of a long document are sent in full. Service-only
    (NFR-10 single egress): the document service calls this at intake to index
    passages and at ranking time to embed the query. Returns unit vectors."""
    result = get_embedder().embed(body.texts)
    return {"embeddings": result.vectors, "model": result.model,
            "dim": result.dim, "usage": result.usage, **_call_block(result)}


@app.post("/api/genai/edit")
def edit(body: EditRequest, principal: Principal = Depends(require_service)):
    request = body.model_dump()
    # The assistant EDITS what generation drafted, so it is bound by exactly what
    # bound the drafter: the bank's standing rules, verbatim. Passing None here —
    # which is what this did — meant the maker-checker-approved standing rules
    # governed generation and not the assistant that rewrites its output, so
    # tightening a rule after an incident changed one and left the other
    # (ADR-0022). `fixed_format` stays False and `length_guidance` None: neither is
    # a property of a conversation.
    instructions = compose_system({"global_rules": request.get("global_rules"),
                                   "template_instructions": None},
                                  request["preferences"], False, None,
                                  agent_rules=request.get("agent_rules"),
                                  agent_role="copilot", conversational=True)
    # the memo's chat carries the same frozen block as its drafting calls, and
    # attached documents long enough to cache come first, as they do there
    result, files = _with_files(get_provider().edit, request, lambda docs: memo_messages(
        request.get("knowledge_block") or "", instructions, docs,
        lambda with_documents: build_edit_user(
            request["current_content"], request["instruction"], request["scope"],
            docs, request.get("facts"), with_documents=with_documents)))
    return {"proposed_content": result.content, "rationale": result.rationale,
            "model": result.model, "usage": result.usage,
            "offline": _provider_offline(), **_call_block(result), **_files_block(files)}


# ---- the reading pass (D-19) ---------------------------------------------------
# A document too long for one model call is read in full, part by part, before
# the memo is drafted. Orchestration cuts the parts and plans the calls; this
# route reads one part for a few sections and holds the reply to the part: every
# fact is quoted from it, and its page is where the quote sits.

class ReadSection(BaseModel):
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(default="", max_length=160)
    # the section's query words, as one line
    focus: str = Field(default="", max_length=600)


class Mark(BaseModel):
    """Where a page or passage starts in the part's text."""
    kind: Literal["page", "passage"]
    n: int = Field(ge=1)
    # the sheet title for a workbook page
    label: str = Field(default="", max_length=120)
    offset: int = Field(ge=0)


class ReadPartRequest(BaseModel):
    doctype_code: str = "unknown"
    label: str = ""
    part: int = Field(ge=1)
    parts: int = Field(ge=1)
    # a part is at most the largest document text per call a bank may set
    text: str = Field(min_length=1, max_length=int(limits.MASTER["grounding_budget_chars"].hi))
    marks: list[Mark] = Field(default=[], max_length=20_000)
    sections: list[ReadSection] = Field(min_length=1, max_length=60)
    max_facts_per_section: int = Field(default=12, ge=1, le=200)
    agent_rules: str | None = None
    knowledge_block: str = ""
    # Whether a provider that caches should keep the part (FX2H-1, FX2R-1): the
    # caller sends false when this call can read nothing from the cache and no
    # later call will read what it writes, so the part is neither written nor
    # read. The prompt's bytes are the same either way.
    cache_part: bool = True


@app.post("/api/genai/read-part")
def read_part(body: ReadPartRequest, principal: Principal = Depends(require_service)):
    """READING AGENT: the facts each listed section needs from one part of a long
    document, with short exact quotes and pages, and the part's pages scored for
    each section. Service identity only: the caller is the orchestration worker.

    The knowledge block comes first, then the fixed instructions, then the part
    with its markers and a cache point, then the group's sections and the
    reminder (A6(d)): every call on one part sends the same bytes through the
    end of the part, so a provider that caches serves the part from its cache
    after the first call. A call sent with `cache_part` false has no cache
    point there, so the part is not written to the cache (FX2H-1): the caller
    sends false when no earlier call may have written the part and no later
    call is queued to read it (FX2R-1). One attempt may
    use the whole call deadline, because a long reply must not be cut while
    time is left."""
    request = body.model_dump()
    # no reply ceiling (D-23): the model's own maximum
    request["model_overrides"] = {}
    system = agents.build_read_part_system(request)
    user = agents.build_read_part_user(request)
    result = _read_in_full(get_provider().read_part, request, system, user)
    reading = agents.read_part_reply(result.content, request)
    # which version of the reading prompt read the part: a reading is reused in
    # a later run only under the same version (A7)
    return {**reading, "model": result.model, "usage": result.usage,
            "prompt_version": agents.reading_prompt_version(),
            "offline": _provider_offline(), **_call_block(result)}
