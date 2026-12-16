"""Environment-driven settings shared by every service.

All values come from the environment (prefix ``CAM_``); each service passes its
own ``service_name`` so per-service defaults (DB path) derive automatically.
Secrets are env/vault-provided only — never hardcoded, never logged (NFR-06).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The built-in signing key. It exists so a developer can start the stack with no
# configuration; `dev_mode` must be on for a service to accept it, because it
# signs every user and service token and is published in this file.
DEV_JWT_SECRET = "dev-only-secret-do-not-use-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CAM_", extra="ignore")

    service_name: str = "cam"
    # The CPS copy's gateway is on 8092, not upstream's 8080: CPS's own gateway
    # holds 8080 (its services 8081-8089) and routes /aicam/** to this one.
    # scripts/run_stack.py hands every service the gateway it actually started.
    gateway_url: str = "http://localhost:8092"
    jwt_secret: str = DEV_JWT_SECRET
    jwt_ttl_minutes: int = 60

    # DEVELOPER MODE. Off by default, and the default is what makes the rest of
    # these defaults safe: with it off a service REFUSES TO START on the built-in
    # JWT secret, the auth adapter seeds no accounts, and the sign-in page offers
    # no account list. Everything that makes the platform pleasant to run locally
    # and unacceptable to deploy lives behind this one switch, so "is this
    # deployment carrying demonstration scaffolding?" has a single answer.
    # `scripts/run_stack.py` and `scripts/launch.py` set it.
    dev_mode: bool = False

    # ---- Enterprise SSO (OpenID Connect). When auth_oidc_enabled, the
    # auth-adapter offers an OIDC authorization-code + PKCE login that
    # JIT-provisions the user and mints the SAME internal JWT as password login,
    # so the gateway and every downstream service are unchanged (NFR-05).
    # Password login stays available for break-glass/dev unless
    # auth_password_enabled=false. The client secret is read from the env var
    # NAMED by oidc_client_secret_env; its value is never stored/logged (NFR-06).
    auth_oidc_enabled: bool = False
    auth_password_enabled: bool = True
    oidc_issuer: str = ""  # discovery base, e.g. https://login.microsoftonline.com/<tenant>/v2.0
    oidc_client_id: str = ""
    oidc_client_secret_env: str = "CAM_OIDC_CLIENT_SECRET"  # env var NAME only
    oidc_redirect_uri: str = ""  # public callback, e.g. https://cam.bank/api/auth/oidc/callback
    oidc_scopes: str = "openid profile email"
    oidc_username_claim: str = "preferred_username"
    oidc_name_claim: str = "name"
    oidc_email_claim: str = "email"
    oidc_groups_claim: str = "groups"
    oidc_role_map: str = "{}"  # JSON: {"<idp-group>": ["<cam-role>", ...]}
    oidc_default_roles: str = ""  # comma-separated CAM roles when no group maps
    oidc_post_login_redirect: str = ""  # SPA URL to land on (default app_base_url)
    data_dir: str = ".data"
    db_url: str = ""  # empty -> sqlite file under data_dir

    # genai
    llm_provider: str = "mock"  # mock | anthropic | openai
    genai_model: str = "claude-opus-4-8"
    # No reply ceiling (D-23): every call asks for the model's own maximum, and
    # only a prompt that sets its own `max_tokens` has one. CAM_GENAI_MAX_TOKENS
    # left with it; an environment that still sets it starts (extra="ignore").
    # User-supplied / OpenAI-compatible endpoint (llm_provider="openai"): vLLM,
    # LiteLLM, Azure OpenAI, Ollama, a bank-hosted gateway, etc. The base URL
    # should include the version path prefix (e.g. https://llm.internal/v1);
    # "/chat/completions" is appended. The API key itself is NEVER stored on
    # Settings — only the NAME of the env var that holds it; the value is read
    # from os.environ at provider construction and never logged (NFR-06).
    genai_base_url: str = ""
    genai_api_key_env: str = "CAM_GENAI_API_KEY"
    genai_auth_scheme: str = "Bearer"  # Authorization: "<scheme> <key>"; "" -> raw key
    genai_temperature: float = 0.0
    # The longest a reply may go silent, in seconds (D-23): on a streamed call it
    # is the wait between two chunks, and a stream silent for longer is retried.
    genai_timeout_seconds: float = 120.0
    # The whole of one model call, every retry included (ADR-0043). An attempt
    # may use all of what is left of it, so a long reply is never cut while time
    # remains (D-23). Shortened by a caller that says it waits less
    # (common.http.CALLER_TIMEOUT_HEADER), and kept under the gateway's cut-off
    # for model calls so the answer always gets back. Environment only: never an
    # admin override and never in a run snapshot.
    genai_deadline_seconds: float = 1800.0
    # Attempts per model call, the first included. 1 switches retries off.
    genai_max_attempts: int = 4

    # ---- PDFs sent as the file itself (D-25, ADR-0053). A PDF that a memo
    # call sends whole goes to the model as the PDF file, so the model sees each
    # page's picture as well as its text: tables keep their columns, and a
    # scanned page is read. The platform still extracts every file, and its
    # figure checks read that text. Only where the call's budget has room for
    # the pictures, and only on a provider that takes files (Claude's own API,
    # or an OpenAI-compatible endpoint that passes `file` parts on). An
    # endpoint that refuses a file is sent the text, and is not sent files
    # again until genai reloads. False sends text only, as before.
    document_objects_enabled: bool = True
    # The largest request a model endpoint takes, in megabytes, the files
    # (base64, about a third larger than the file) and the text together.
    # Amazon Bedrock takes 20; Claude's own API takes 128.
    document_objects_max_request_mb: int = 20
    # Pages of PDF files in one request. Claude takes 100, or 600 when the
    # model's window is 1M tokens or more; the model's reported window lowers
    # this to 100 where it is smaller.
    document_objects_max_pages: int = 100
    # Files in one request. On Bedrock and Google Cloud more than 20 image or
    # document blocks bring a stricter size limit per page picture.
    document_objects_max_files: int = 20
    # What one page's picture is counted as against the call's budget, in
    # tokens: 4,784 on the newest Claude models, 1,568 on older ones. A page's
    # text is counted as its text always was.
    document_objects_page_tokens: int = 4784

    # Embedding egress, for the hybrid passage ranking (ADR-0049): with a real
    # embedding model, its ranking of a long document's indexed passages is
    # merged with the built-in keyword ranking, which only picks which pages of
    # the document are sent in full. Kept independent of
    # the chat provider because Anthropic has no embeddings API — so chat can run
    # on anthropic while embeddings run on an OpenAI-compatible endpoint.
    #   mock   -> deterministic offline hashing embedder (dev/tests/demo)
    #   openai -> POST <base_url>/embeddings (OpenAI-compatible: OpenAI, Azure,
    #             vLLM, LiteLLM, a bank-hosted embedder, ...)
    # Base URL falls back to genai_base_url when empty; the API key is read from
    # the named env var at construction and never stored/logged (NFR-06).
    genai_embed_provider: str = "mock"  # mock | openai | azure
    genai_embed_model: str = ""  # embedding model id; for azure, the embed DEPLOYMENT name
    genai_embed_base_url: str = ""  # empty -> reuse genai_base_url
    genai_embed_api_key_env: str = "CAM_GENAI_API_KEY"  # env var NAME only, never the value
    genai_embed_dim: int = 256  # mock vector dimension (live provider reports its own)

    # Passage ranking (ADR-0049). A document that fits a model call goes whole;
    # a longer one is read in full in parts, and the ranking only picks which of
    # its pages are sent in full beside the facts that reading took. Runs follow
    # the business admin's passage ranking (Masters > Settings). The mode here is
    # what the document service falls back to, to decide whether to index an
    # upload, only when master-config cannot be reached:
    #   off       -> the built-in keyword (BM25) ranking; nothing is indexed
    #   keyword   -> the built-in ranking; passages are indexed as text
    #   embedding -> the built-in ranking merged with an embedding model's
    #                (hybrid) where a real model is set up; passages are indexed
    #                with vectors
    # rag_enabled is kept for back-compat: True is read as "embedding" when
    # rag_mode is unset. rag_top_k is kept but read by no run. The chunk
    # settings shape the passages indexed.
    rag_mode: str = "off"  # off | keyword | embedding
    rag_enabled: bool = False
    rag_top_k: int = 6
    rag_chunk_size: int = 1200  # characters per chunk
    rag_chunk_overlap: int = 200  # character overlap between adjacent chunks
    rag_max_chunks: int = 4000  # per-document safety cap on chunk count

    # Retrieval index backend: local (DocumentChunk table + in-Python ranking) or
    # a managed Azure AI Search index. Deployment-level, not a per-run setting.
    retrieval_backend: str = "local"  # local | azure_search

    # ---- Azure OpenAI (chat + embeddings + reasoning), used when
    # llm_provider / genai_embed_provider == "azure". Deployment names reuse
    # genai_model (chat) and genai_embed_model (embeddings). The key is read from
    # the env var NAMED below; its value is never stored on Settings (NFR-06).
    azure_openai_endpoint: str = ""  # e.g. https://my-res.openai.azure.com
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_api_key_env: str = "AZURE_OPENAI_API_KEY"  # env var NAME only
    azure_openai_reasoning: bool = False  # chat deployment is an o-series reasoning model

    # ---- Azure AI Search (retrieval_backend == "azure_search")
    azure_search_endpoint: str = ""  # e.g. https://my-res.search.windows.net
    azure_search_api_version: str = "2024-07-01"
    azure_search_api_key_env: str = "AZURE_SEARCH_API_KEY"  # env var NAME only
    azure_search_index: str = "cam-chunks"

    # ---- Azure Blob Storage (blob_backend == "azure"): binaries + text extracts
    blob_backend: str = "local"  # local | azure
    azure_blob_connection_env: str = "AZURE_BLOB_CONNECTION_STRING"  # env var NAME
    azure_blob_account_url: str = ""  # alt to connection string (AAD/managed identity)
    azure_blob_container_blobs: str = "cam-blobs"
    azure_blob_container_extracts: str = "cam-extracts"

    # ---- Application-layer encryption at rest (NFR-08). Optional defence in
    # depth beneath the deployment's volume/disk encryption: the document
    # service encrypts binaries and text extracts here BEFORE they reach the
    # blob store, so plaintext never lands on disk or in the blob account.
    # Backward-compatible — a short header marks ciphertext, so enabling it
    # leaves already-stored plaintext readable. Fernet (AES-128-CBC + HMAC).
    # Key material comes from the env var NAMED below, never stored on Settings
    # or logged (NFR-06); set multiple comma-separated keys to rotate (the first
    # encrypts, any decrypts). Generate a key with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    encryption_at_rest_enabled: bool = False
    encryption_key_env: str = "CAM_ENCRYPTION_KEY"  # env var NAME only (NFR-06)

    # ---- Data retention / purge (data-lifecycle, NFR-08). Off by default. When
    # on, each service that holds case-scoped data (document, orchestration,
    # output) periodically purges its OWN rows older than retention_days; the
    # audit trail is EXEMPT (append-only + hash-chained, regulatory). Two
    # switches gate destruction: retention_enabled starts the sweep, and
    # retention_dry_run (default True) makes it only log/audit what it WOULD
    # delete until an operator explicitly sets it false. The anchor is row age
    # (case/run/cam created_at) — with a multi-year window only long-closed
    # cases match. retention_days <= 0 disables purging.
    retention_enabled: bool = False
    retention_days: int = 2555  # ~7 years (financial-records default); set per bank policy
    retention_dry_run: bool = True  # report only; set False to actually delete
    retention_sweep_interval_hours: int = 24

    # ---- Log redaction (NFR-06/NFR-08). On by default: every line the platform
    # logs is scrubbed of secrets/PII (bearer tokens, JWTs, emails, PAN/Aadhaar,
    # card/account/phone-length digit runs) before it reaches stdout / the log
    # file. Only logs are touched — never API responses, exports or CAM content.
    log_redaction_enabled: bool = True

    # External grounding connectors (client-provided, integrated). The endpoint
    # URL is deployment config (here); the on/off toggle is a master setting
    # (business-admin controlled). Empty URL + toggle on -> deterministic mock.
    connector_news_url: str = ""
    connector_search_url: str = ""
    connector_api_key_env: str = "CAM_CONNECTOR_API_KEY"
    connector_timeout_seconds: float = 8.0
    connector_max_items: int = 5
    # Per-run ceiling on DISTINCT external queries, across every section and both
    # kinds. 0 = NO CAP, which is the shipped default and today's behaviour.
    #
    # Provided because the exposure is real once a metered vendor is wired up: a
    # 26-section format declaring four queries each is 104 searches for one memo
    # in the worst case, and de-duplication plus `connector_max_items` bound the
    # size of each answer, not the number of questions. Off by default because a
    # cap is a commercial decision, not a platform one.
    #
    # A query the cap refuses is NOT silently dropped — it is snapshotted with the
    # stand-in that says no search was performed and why, so the memo discloses
    # the screen as outstanding (ADR-0027). A budget that quietly shrinks a credit
    # memo is worse than no budget.
    connector_max_queries_per_run: int = 0
    # WHICH backend answers a connector query, per kind (ADR-0027):
    #   endpoint -> POST the bank's own URL above. A bank with a curated
    #               intelligence feed (a licensed adverse-media service, an
    #               internal research desk) keeps using it, unchanged.
    #   serpapi  -> call SerpAPI directly, so a bank with no such feed gets a
    #               real screen without building an adapter first.
    # Per kind on purpose: buying general web search from a vendor and adverse
    # media from a specialist is the normal arrangement, not an exotic one.
    # There is no "off" here — the business-admin toggle already owns that, and a
    # second kill switch in a different layer is how a screen gets silently
    # skipped. Provider set with nothing configured behaves exactly like an
    # endpoint with no URL: the honest stand-in that says no search was run.
    connector_news_provider: str = "endpoint"    # endpoint | serpapi
    connector_search_provider: str = "endpoint"  # endpoint | serpapi
    connector_serpapi_url: str = "https://serpapi.com/search"
    connector_serpapi_engine: str = "google"
    connector_serpapi_key_env: str = "SERPAPI_API_KEY"  # env var NAME only (NFR-06)
    # Where and in which language the search is performed — SerpAPI's `gl`/`hl`.
    # Empty = the vendor's default. A UAE exposure screened on google.com and a
    # UAE exposure screened on google.ae do not return the same page.
    connector_serpapi_country: str = ""   # e.g. "ae", "in", "sg"
    connector_serpapi_language: str = ""  # e.g. "en"

    # ---- Public-document retrieval (the `retrieval` service). Fetches an
    # entity's published annual report, financials and investor material from
    # public sources ONLY where automated access is permitted, and hands the
    # entity to an analyst everywhere else. Unrelated to `retrieval_backend`
    # above, which is the passage index: that setting took the prefix first,
    # and neither reads the other.
    #
    # The product token every request names itself by, and the token a site's
    # robots.txt is matched against. Never a browser string — the fetcher refuses
    # one — because a site that treats machines differently from people is
    # entitled to know which it is talking to.
    retrieval_user_agent_product: str = "CAM-Retrieval/1.0"
    # Operator contact (a mailbox or URL) carried in the User-Agent. SEC EDGAR's
    # fair-access policy requires one and refuses anonymous traffic, and a site
    # operator who objects to our requests needs somewhere to say so. Empty = the
    # SEC feed reports itself unavailable rather than sending a nameless request.
    retrieval_contact: str = ""
    # Per request. A site slower than this is treated as unavailable, which is an
    # analyst fallback — never a retry loop against someone else's server.
    retrieval_timeout_seconds: float = 20.0
    # Ceiling on ONE fetched file, and deliberately above max_upload_mb: a large
    # listed group's annual report can exceed the 25 MB a browser upload is held
    # to, and applying that limit here would turn a permitted, receipted retrieval
    # into an analyst fallback for the size of the file alone. The document
    # service files retrieved documents against this limit for that reason.
    retrieval_max_document_mb: int = 60
    # Politeness floor between two requests to the SAME host. A small company's
    # own web server is the host least able to absorb a burst, and the first
    # thing a burst earns is a rate-limit — which is a barrier, which ends the
    # lookup for that entity. One a second stays far below any of them.
    retrieval_min_host_interval_seconds: float = 1.0
    # Spec §8: terms of use are re-read once a year or when the site changes (a
    # changed robots.txt counts). robots.txt itself is re-read on EVERY visit.
    retrieval_terms_reread_days: int = 365
    # Spec §6 layer 1. The model may lift a SOFT "unclear" terms reading to
    # "permitted" only at or above this confidence; it may never lift a hard one
    # (an explicit bot ban, "personal use only") and may always downgrade. Raising
    # it sends more sites to the review queue and never lets through a site the
    # deterministic reading refused.
    retrieval_terms_model_floor: float = 0.8
    # Whether the model reads terms at all. Off, every soft "unclear" stays
    # unclear and goes to an analyst — the safe direction. The offline provider
    # always answers "unclear", so this changes nothing until a live one is set.
    retrieval_use_terms_model: bool = True
    # Market lookup (§3 step 4) FINDS where a document lives and never visits it.
    # "" switches it off: every company-site lookup then goes to an analyst. It
    # reuses the connector_serpapi_* settings above — URL, engine, key env var,
    # gl/hl — so a bank configures one SerpApi account, not two.
    retrieval_lookup_provider: str = "serpapi"
    # The official feeds that require a registered key. Only the NAME of each env
    # var is stored (NFR-06); the value is read at call time and never placed on
    # Settings or logged. Unset = that feed is unavailable, recorded on the lookup
    # as `feed_unavailable` so the missing key is named rather than guessed at.
    retrieval_companies_house_key_env: str = "COMPANIES_HOUSE_API_KEY"  # env var NAME only
    retrieval_edinet_key_env: str = "EDINET_API_KEY"  # env var NAME only (NFR-06)
    retrieval_dart_key_env: str = "DART_API_KEY"  # env var NAME only (NFR-06)
    # EDINET lists filings by DATE and has no per-company search, so finding one
    # company's annual securities report means walking back a day at a time —
    # one request per day, so this is also the request budget of one Japanese
    # lookup. A window shorter than a year misses the filing for most of the
    # year: March year-ends file in the last week of June, and 120 days back
    # from late October stops on 30 June, so from then until the next June
    # nearly every Japanese annual report would have gone to an analyst. 400
    # covers a full year and a late filer; the walk stops at the first match, so
    # the full budget is spent only on a company EDINET does not hold.
    retrieval_edinet_scan_days: int = 400
    # Spec §10 makes receipt retention a human decision, recommended to match the
    # credit file. 0 = keep every receipt: a receipt is how the bank shows a
    # borrower or regulator the permission in force the day a document reached a
    # file (§8), so a default that deleted them would delete the evidence.
    retrieval_receipt_retention_days: int = 0
    # A lookup can take minutes (EDINET's day walk, a slow site at one request a
    # second), so POST /lookups answers 202 and runs it on a background thread.
    # Tests run it inline so they can assert on the finished lookup.
    retrieval_run_inline: bool = False
    # ---- The industry library (rulings R2, R3, R5). Industry reports come from
    # OPEN search, not a company's site, are fetched once per industry and
    # country into a shared library, and filed into every case of that industry.
    #
    # The search runs only while the library holds fewer ACTIVE reports than
    # this for the case's industry and country (global ones count). Lower, a
    # case is drafted from one publisher's view of its industry; higher, every
    # new case of a thinly covered industry sends a fresh round of requests to
    # third-party publishers for reports the library already has.
    retrieval_industry_min_reports: int = 3
    # A report whose period is older than this many years is "stale" and is not
    # filed into new cases. An industry outlook describes a market at a moment;
    # a credit memo citing a three-year-old demand forecast as the industry's
    # position cites a market that has moved. Only the FALLBACK since ADR-0041:
    # when an `industry_report` document validity rule is published, the rule
    # decides staleness and the lookup's year floor.
    retrieval_industry_max_age_years: int = 2
    # Searches per industry lookup (industry, market-in-country, sector). Each
    # one is a paid call to the search vendor, and a fourth phrasing mostly
    # returns the first three's links again.
    retrieval_industry_queries: int = 3
    # Candidates TRIED per lookup, of all the searches' links together. Each one
    # costs a publisher's robots.txt, a page, its terms and a download, so this
    # is the bound on what one lookup asks of sites that are not ours.
    retrieval_industry_max_candidates: int = 8
    # DEMO OVERLAY: every country treated as cleared for live fetching. Unset
    # (None) follows dev_mode, so a development stack can demonstrate every
    # market while a deployment — dev_mode off — clears only countries with a
    # recorded sign-off. An explicit True outside dev mode is an operator's choice
    # and is logged as a warning when the service starts.
    #
    # Applied at READ time and NEVER written to the countries table: effective =
    # stored sign-off OR overlay. Fifty fabricated sign-offs left in a database
    # would be indistinguishable from real ones on the day the overlay is turned
    # off. It waives the LEGAL sign-off only: robots.txt, the terms reading, the
    # proof test and every barrier still apply, unchanged.
    retrieval_demo_clear_all: bool | None = None

    @field_validator("retrieval_demo_clear_all", mode="before")
    @classmethod
    def _blank_is_unset(cls, value):
        # `CAM_RETRIEVAL_DEMO_CLEAR_ALL=` in an .env file, or compose's
        # `${VAR:-}` when the operator never set it, arrives as "" — and "" is
        # not a boolean, so EVERY service, not just retrieval, would refuse to
        # start over a blank line. Blank means what it says: not set.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    # ---- OCR for scanned / image-only PDFs (closes the FR-C05 text-layer-only
    # gap). Off by default: when enabled and a PDF yields no extractable text
    # layer, intake falls back to OCR. Provider 'azure_document_intelligence'
    # calls the Azure Document Intelligence prebuilt-read model over REST;
    # 'mock' returns deterministic text for dev/tests. The key is read from the
    # env var NAMED below and never stored on Settings/logged (NFR-06).
    ocr_enabled: bool = False
    ocr_provider: str = "azure_document_intelligence"  # azure_document_intelligence | mock
    ocr_endpoint: str = ""  # e.g. https://my-di.cognitiveservices.azure.com
    ocr_api_version: str = "2024-11-30"
    ocr_api_key_env: str = "AZURE_DOCUMENT_INTELLIGENCE_KEY"  # env var NAME only (NFR-06)
    ocr_model: str = "prebuilt-read"
    ocr_timeout_seconds: float = 30.0
    ocr_poll_max_seconds: float = 55.0  # bound on the async analyse polling loop

    # ---- Anti-virus scanning (VAF). The built-in EICAR test-signature check is
    # ALWAYS on. When av_icap_enabled, uploads are additionally scanned by the
    # bank's ICAP AV gateway (RFC 3507 RESPMOD — e.g. ClamAV/c-icap, Symantec,
    # McAfee). If the scanner is unreachable, av_fail_closed quarantines the file
    # (fail-safe) rather than letting it through. Off by default -> unchanged.
    av_icap_enabled: bool = False
    av_icap_host: str = ""
    av_icap_port: int = 1344
    av_icap_service: str = "avscan"  # ICAP service name/path on the gateway
    av_icap_timeout_seconds: float = 30.0
    av_fail_closed: bool = True

    # ---- Standalone rule service (the rule-composition engine). When enabled,
    # genai composes the layered system-prompt rule stack by calling the rules
    # service; if it is disabled OR unreachable, genai falls back to the
    # in-process rules engine (byte-identical output), so behaviour is unchanged
    # either way. The service is part of the standard topology (run_stack /
    # compose), hence default-on.
    rules_service_enabled: bool = True

    # ---- The configuration the product ships with (ADR-0023). On every start
    # the master-config service installs any master that has NEVER existed —
    # the reference code lists, the document list, the industry taxonomy, the
    # CAM format and its section prompts — as a published v1 authored by
    # `system:product-baseline`, so a bank that installs the platform can use
    # it. Existing masters are never touched, so an administrator's versions and
    # their deliberate withdrawals survive restarts and upgrades.
    #
    # Default ON because an empty platform is not a usable one. Turn it OFF for
    # a fixture that publishes its own conflicting vocabulary (the e2e
    # demonstrator replaces the segment list, which would orphan the shipped
    # products) and for unit tests, which assert on masters they published
    # themselves.
    install_baseline_masters: bool = True

    # PDF export font. fpdf's built-in fonts are latin-1 only, so a covenant
    # stated as "DSCR >= 1.25x" with a real >= sign, or an Arabic obligor name,
    # cannot be written with them. A Unicode TTF is looked for in the usual
    # system locations; set this to point at a specific one (the bank's own
    # brand font, or a font on an image that carries none of the defaults).
    pdf_font_path: str = ""
    # intake / generation guardrails
    max_upload_mb: int = 25
    # A document whose validity ends within this many days is "expiring soon"
    # (ADR-0041): flagged on the case's documents and in its readiness check, one
    # step before "expired". Neither blocks anything. 0 = only on its last day; a
    # negative value is read as 0.
    document_validity_warning_days: int = 30
    # Extracted-text cap (on-disk), about 1,500 pages. A longer file keeps its
    # first characters, and the cut is recorded and shown wherever the document
    # is used. The raw binary is still bounded by max_upload_mb. Knowledge-base
    # uploads keep at most 2,000,000.
    max_extract_chars: int = 5_000_000
    # Rows kept per spreadsheet sheet at intake; a cut is recorded and shown.
    xlsx_max_rows_per_sheet: int = 50_000
    # ---- Long documents. Document text per model call is the business admin's
    # setting (Masters > Settings > Long documents); this is only the fallback the
    # chat uses when orchestration does not answer. The reading pass cuts a longer
    # document into parts of that size and reads every part.
    grounding_budget_chars: int = 200_000
    # A reading call's reply runs to the model's own maximum (D-23):
    # CAM_READING_MAX_OUTPUT_TOKENS is gone.
    # ---- The sector knowledge base (D-11 to D-16, ADR-0048). One block of the
    # bank's guides is frozen on each run and sent first in every model call
    # for that memo, so the provider can cache it. No size cap (D-15).
    knowledge_block_enabled: bool = True
    # How long run creation waits for the block, in seconds. A slower or failed
    # read starts the run without it, and the memo says so.
    knowledge_block_timeout_seconds: float = 5.0
    # Characters of extracted text in one notes call. At most 30000: genai's
    # notes route takes no more (genai/assembly.py KNOWLEDGE_NOTES_MAX_CHARS).
    knowledge_chunk_chars: int = 24000
    # Largest file accepted for the knowledge base, in megabytes.
    knowledge_max_upload_mb: int = 25
    # The notes and merge calls' replies run to the model's own maximum (D-23):
    # CAM_KNOWLEDGE_MAX_OUTPUT_TOKENS is gone.
    # The template whose sections the guides follow. Empty: the first
    # published template by key.
    knowledge_template_key: str = ""
    # Tests run the notes and merge work inline instead of on a thread.
    knowledge_run_inline: bool = False
    # When a memo is finalised, what analysts changed in the model's first
    # draft is offered to the knowledge base, and an admin accepts or discards
    # the guide change the model suggests from it. False stops the offer; an
    # admin can still ask for a memo's edits to be read.
    knowledge_edits_auto: bool = True
    # Fewest changed words across a memo that make a suggestion, on either
    # path: fixing figures, typos or a phrase makes none.
    knowledge_edits_min_words: int = 40
    # Generation worker pool. worker_pool_size is the number of worker tasks
    # spawned at startup — the HARD CEILING on concurrent sections (infra sizing,
    # changing it needs a restart). worker_concurrency is the DEFAULT active
    # concurrency; the live value is an admin master setting ("worker_concurrency")
    # clamped to [1, pool_size] and applied without a restart (idle workers above
    # the active count). Back-compat: CAM_WORKER_CONCURRENCY still seeds both.
    worker_concurrency: int = 2
    worker_pool_size: int = 8
    # Run-level admission queue: bursts of run requests are all ACCEPTED (queued),
    # and at most max_concurrent_runs generate at once (FIFO, admin-tunable master
    # setting); the rest wait and start automatically as slots free.
    # max_active_runs_per_user is a per-user fairness cap on RUNNING runs so one
    # user's burst cannot occupy every slot (submission is never rejected).
    max_concurrent_runs: int = 4
    max_active_runs_per_user: int = 2

    # Email (SMTP) notifications. If smtp_host is empty the mailer LOGS the message
    # instead of sending (dev/no-op) so the feature works with zero configuration.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    # Only the NAME of the env var holding the SMTP password is stored (NFR-06); the
    # value is read from os.environ at send time and never placed on Settings/logged.
    smtp_password_env: str = "CAM_SMTP_PASSWORD"
    # Deliberately an RFC 2606 reserved domain: unset, mail must be visibly
    # unconfigured rather than plausibly from the bank. Set it, or leave
    # notifications off.
    smtp_from: str = "CAM Studio <cam-studio@bank.example>"
    smtp_starttls: bool = True  # STARTTLS on a plain connection (port 587)
    smtp_ssl: bool = False      # implicit TLS (SMTPS, port 465) — mutually exclusive
    smtp_timeout_seconds: int = 15
    # Base URL the SPA is served from (the single-origin gateway) — used to build
    # deep links back to a run in notification emails.
    app_base_url: str = "http://localhost:8092"
    # Fallback for the runtime 'email_notifications' master toggle. The shipped
    # default is ON via master DEFAULT_SETTINGS; this env-layer fallback is
    # intentionally OFF so a master-config outage fails safe (no surprise mail when
    # the toggle can't be read) rather than fail-open.
    email_notifications: bool = False

    # Opik prompt store — system-of-record for SECTION-PROMPT content (the prompt
    # masters). Opik auto-engages ONLY once its PATH (opik_url) is provided; until
    # then the normal (master-config) database is the store — no manual switch. A
    # stray API key alone does NOT engage Opik (prevents silent off-network egress
    # to Comet cloud). opik_enabled is an OPTIONAL override: unset (None) = auto
    # (path required); false = force the normal DB (kill switch); true = explicit
    # opt-in that also accepts credentials-only (e.g. Comet cloud) without a URL.
    opik_enabled: bool | None = None
    opik_url: str = ""          # self-hosted host base, e.g. https://opik.internal/api (blank = Comet cloud)
    opik_workspace: str = ""    # Comet workspace (cloud); blank for a self-hosted "default"
    opik_project: str = "cam-prompts"
    # Only the NAME of the env var holding the Opik API key is stored (NFR-06); the
    # value is read from os.environ at call time and never placed on Settings/logged.
    opik_api_key_env: str = "OPIK_API_KEY"
    opik_prompt_prefix: str = ""  # optional name prefix to namespace prompts within Opik

    def resolved_db_url(self) -> str:
        if self.db_url:
            return self.db_url
        Path(self.data_dir).mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.data_dir}/{self.service_name}.db"

    def resolved_retrieval_demo_clear_all(self) -> bool:
        """Whether the demo clearance overlay is on for this process.

        Resolved here, once, so the service, its startup warning and the SPA's
        banner cannot disagree about it. Three readers each writing
        `x or dev_mode` is how one of them ends up writing `x and dev_mode`.
        """
        if self.retrieval_demo_clear_all is None:
            return bool(self.dev_mode)
        return bool(self.retrieval_demo_clear_all)

    @property
    def blob_dir(self) -> Path:
        p = Path(self.data_dir) / "blobs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def extract_dir(self) -> Path:
        p = Path(self.data_dir) / "extracts"
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=None)
def get_settings(service_name: str) -> Settings:
    # Per-service DB override, e.g. CAM_DB_URL_MASTER_CONFIG
    override = os.environ.get(f"CAM_DB_URL_{service_name.upper().replace('-', '_')}", "")
    s = Settings(service_name=service_name)
    if override:
        s.db_url = override
    return s
