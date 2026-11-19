"""Application configuration.

Settings are layered, highest precedence first:

  1. Environment variables (prefix ``FINEX_``; nested keys use ``__``, e.g.
     ``FINEX_FEATURES__UI_LOCALIZATION``).
  2. ``.env`` file.
  3. ``config.local.toml`` at the backend root — THIS MACHINE'S values, never committed
     (gitignored). Any table or key in it overrides ``config.toml``; it is where the LLM gateway
     address and model live, so internal hostnames stay out of the repository. Copy
     ``config.local.example.toml`` to create it.
  4. ``config.toml`` at the backend root — the human-editable, git-safe config file
     for LLM / OCR / extraction / auth / feature settings (see that file's comments).
  5. Built-in defaults below.

**THE LLM IS THE EXCEPTION: it is defined in ONE place, the ``[llm]`` table** — of
``config.local.toml`` for this machine's gateway address and model, over ``config.toml`` for the
shared settings.
Layers 1 and 2 are not read for it — a ``FINEX_LLM__*`` variable is ignored and named in a
startup WARNING — and nothing at run time (no Settings screen, no stored override) can change
it. Four places used to be able to, each overriding the next: a value saved from the Settings
screen, then ``FINEX_LLM__*``, then ``.env``, then ``config.toml``; the file said one gateway
while the process called another. Only the API key lives elsewhere — in the environment (or
``.env``), under the variable NAME that ``[llm].api_key_env`` gives. Tests and offline scripts
that need a different provider say so in code with ``pin_llm``.

Everything infra-specific (database URL, object store, which OCR/LLM adapters to
use) can therefore be deferred to deployment. Defaults are chosen so the app runs
locally with zero external services (SQLite + local object store + stub engines).

Secrets (API keys, DB passwords) are NEVER read from ``config.toml`` — the LLM key is
read at call time from the environment variable named by ``llm.api_key_env``.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

_LOG = logging.getLogger(__name__)

# config.toml lives at the backend root (two levels up from this file: app/config.py).
_CONFIG_TOML = Path(__file__).resolve().parent.parent / "config.toml"
# …and beside it this machine's own values, gitignored: the gateway address and the model name.
_LOCAL_TOML = _CONFIG_TOML.with_name("config.local.toml")
BACKEND_DIR = _CONFIG_TOML.parent


class AuthSettings(BaseModel):
    """Authentication / session behaviour."""

    # Accept the X-Role header as a dev/service credential when there is no session.
    # OFF by default (a real session token is the only way in); enable explicitly for
    # local dev / CI only. A valid session always takes precedence over this header.
    allow_role_header: bool = False
    # Passwordless quick-login for the seeded demo users. Set False in production.
    demo_mode: bool = True
    # Session token lifetime in minutes.
    session_ttl_minutes: int = 480


class FeatureSettings(BaseModel):
    """Admin-configurable feature flags."""

    # Localize the whole UI (not just extracted financial output). Startup default;
    # an admin can flip it at runtime from the Settings screen.
    ui_localization: bool = False
    # Require a second-person reviewer SIGN-OFF on the analyst's output. When False the
    # workflow closes at the analyst (they finalize & export directly). This governs the
    # sign-off/hand-off only — the human-in-the-loop Review Queue (unplaced face figures, failed
    # validation rules, subtotals that do not match) stays available to the analyst either way.
    # Admin-flippable at runtime.
    review_required: bool = True
    # Load the seeded sample project at startup. Off by default → the app starts
    # greenfield (empty); an admin can load/clear the sample at runtime from Settings.
    seed_demo: bool = False
    default_output_locale: str = "en"
    supported_locales: list[str] = Field(default_factory=lambda: ["en", "zh", "ar", "fr"])


class LlmSettings(BaseModel):
    """Configuration for the selected LLM adapter (used for mapping disambiguation).

    Set in ONE place: the ``[llm]`` table — ``config.toml``, which in the CPS copy ships the offline
    ``stub`` provider, with ``config.local.toml`` (gitignored) switching one machine onto a real
    provider key by key. An empty
    address or model is reported at startup (`warn_if_llm_unconfigured`), and so is a key that is
    not in the environment (`warn_if_llm_key_missing`). The KEY is never configuration: only the
    NAME of the environment variable holding it is, so a credential cannot end up in a file.
    """

    # THE CPS COPY DEFAULTS TO NO MODEL AT ALL. The source repository defaulted to its owner's
    # internal Bedrock gateway; embedded in CPS, a process started with no configuration must not
    # reach for a network endpoint, so the built-in default is the offline `stub` provider and a
    # real provider exists only when config.toml / config.local.toml names one explicitly.
    provider: str = "stub"  # azure_openai | anthropic | bedrock_gateway | openai | openai_compatible | stub
    model: str = ""   # e.g. the Bedrock model id a gateway serves; empty with the stub provider
    # NO `temperature` here, deliberately. It used to be a field, admin-editable, persisted and
    # echoed back by GET /settings — and passed to NOTHING: none of the nine `complete_structured`
    # call sites forwarded it, so `ports.llm.LlmProvider.complete_structured`'s own
    # `temperature: float = 0.0` won on every call and the Settings screen confirmed a change that
    # no provider request ever carried. Sampling temperature is fixed at that port default for
    # determinism: this is structured financial extraction against a Pydantic schema, and two
    # adapters discard the parameter outright (anthropic_llm.py, bedrock_gateway_llm.py) while
    # azure_openai_llm.py drops it adaptively when the deployment rejects it. Wiring it up would
    # have made a non-zero value reachable, which no use case here wants; the knob is gone instead.
    # Per-call completion ceiling for the FREE-FORM calls (gap routing, contingent-liabilities
    # narrative, commentary/analysis, netting): each of those passes this through as the requested
    # allocation, so it replaces the callee's own default. Mapping ignores it and derives its own
    # budget — see `llm_batch_response_floor_tokens` below for why sending a shared ceiling to a
    # gateway is the wrong number. This was 4096000, which is that same failure with the numbers
    # filled in: the gateway replied "max_tokens is too large: 4096000. This model supports at most
    # 128000 completion tokens". 32768 is above every callee default (largest: run_analysis's 4096)
    # and below any advertised completion ceiling, so no reply is truncated and none is rejected.
    # Bounded, so a value no model can serve fails at startup naming the field instead of being
    # sent to the gateway on every call.
    max_tokens: int = Field(default=32768, ge=256, le=262144)
    # SECONDS ONE ATTEMPT MAY WAIT FOR A REPLY, AT MOST 120. It was 600: one stalled request held
    # its lines for ten minutes and then lost them (Madrigal's 10-K, ReadTimeout on the eight
    # current-liability lines). Capped rather than merely defaulted, so a larger value fails at
    # startup naming the field instead of silently waiting longer.
    timeout_seconds: int = Field(default=120, ge=1, le=120)
    # …EXCEPT A REQUEST THAT CARRIES THE PDF ITSELF (`extraction.whole_pdf_to_model`): the model
    # reads every page sent — up to a hundred, text and picture — before it writes a word, and the
    # first request of a run also fills the prompt cache with them. Those requests wait this long;
    # every other request still waits `timeout_seconds`. Read by the four adapters through
    # `adapters._structured.request_timeout`. 600 (it was 300): a statement's lines go in one
    # request, and the largest reply measured — the balance sheet of 688411, 212 lines — is about
    # 8,000 output tokens. `retries` applies to these too, so a request that truly stalls holds its
    # lines for up to twice this.
    document_timeout_seconds: int = Field(default=600, ge=1, le=900)
    # ATTEMPTS AFTER THE FIRST, for a timeout, a dropped connection or a busy gateway (429/5xx) —
    # read by the Bedrock gateway adapter (`adapters.bedrock_gateway_llm._post`). One retry.
    retries: int = Field(default=1, ge=0, le=3)
    base_url: str = ""   # the gateway's address; no internal hostname is built in
    api_key_env: str = "LLM_GATEWAY_TOKEN"  # env var the key is read from (not the key)
    # The request header the key is sent in. The CRISIL gateway reads it from `token`; "Authorization"
    # sends `Authorization: Bearer <key>` instead, for a gateway that expects that.
    auth_header: str = "token"
    reasoning_effort: str = "low"      # low | medium | high (provider/gateway dependent)
    # >0 sends OpenRouter's `reasoning.max_tokens` to CAP reasoning. Needed for free models where
    # reasoning is mandatory (cannot be disabled) and would otherwise spend the whole completion
    # budget thinking, leaving no JSON (finish_reason=length, empty content). 0 = don't send it.
    reasoning_max_tokens: int = Field(default=0, ge=0, le=262144)
    # PROMPT CACHING on the Anthropic-format adapters (`anthropic`, `bedrock_gateway`): the system
    # text, and the whole annual report an `anywhere` line is asked with, are sent with a
    # `cache_control` breakpoint, so the requests after the first read them from the provider's
    # cache at the cached rate (`adapters._structured.messages_body`). The run log shows each
    # request's input, cached and cache-write tokens. Off sends the plain body, for a gateway that
    # refuses the field. The OpenAI-format adapters cache by prefix on their own and ignore it.
    prompt_cache: bool = True
    # TLS VERIFICATION IS ON unless a deployment explicitly turns it off for a gateway it controls.
    # The source repository shipped `true` here and in config.toml; the CPS copy never does — a
    # default that accepts any certificate would hand every request, key included, to whoever can
    # intercept the connection.
    disable_ssl_verify: bool = False

    # Azure OpenAI only. Azure does not address a model by name on a shared endpoint the way OpenAI
    # does — it addresses a DEPLOYMENT on your own resource, at
    # {azure_endpoint}/openai/deployments/{deployment}/chat/completions?api-version=...
    # so the resource and the api-version are part of the address and cannot be inferred.
    azure_endpoint: str = ""          # e.g. https://<resource>.openai.azure.com
    azure_api_version: str = "2024-12-01-preview"
    # The deployment NAME, which an operator chooses when deploying and which is frequently not the
    # model name. Left empty it falls back to `model`, which is the common case where someone named
    # the deployment after the model it serves.
    azure_deployment: str = ""

    def azure_deployment_name(self) -> str:
        return (self.azure_deployment or self.model or "").strip()


class OcrSettings(BaseModel):
    # docling = recommended free, pip-only engine (layout + OCR + tables, no system binary);
    # azure = Azure AI Document Intelligence (cloud layout+OCR+tables); paddleocr / tesseract
    # are alternatives. Default stays "stub" so the app runs offline with zero external
    # services; set the engine (and provide its config/extra) for scanned docs.
    engine: str = "stub"              # docling | azure | paddleocr | stub
    # WHERE DOCLING'S MODELS ARE, for fully offline operation. Relative paths are taken from the
    # backend folder. Filled once by `scripts/fetch_docling_models.py` (or baked into the image);
    # Docling then never reaches the network — `adapters.docling_ocr` sets it as the pipeline's
    # `artifacts_path` and turns the Hugging Face client offline. Empty = Docling's own cache,
    # which downloads on first use and so is NOT offline.
    docling_models_dir: str = "models/docling"
    languages: list[str] = Field(default_factory=lambda: ["en"])
    dpi: int = 300

    # Azure AI Document Intelligence (used when engine = "azure"). The resource endpoint
    # and model are config; the key is read at call time from the env var named below, so
    # the secret never lives in config or the UI (same policy as the LLM key).
    azure_endpoint: str = ""                          # e.g. https://<resource>.cognitiveservices.azure.com
    azure_model: str = "prebuilt-layout"              # prebuilt-layout | prebuilt-read
    azure_api_version: str = "2024-11-30"
    azure_api_key_env: str = "AZURE_DI_KEY"


class DocumentEngineSettings(BaseModel):
    """A hosted DOCUMENT extraction engine (Kensho Extract), read once per filing.

    Where the `[ocr]` engines read one rendered page at a time, a document engine is sent the
    whole PDF and returns every page's text and table cells with their positions; the pipeline
    turns those into the same positioned words the native-text and OCR paths produce, so the
    readers downstream do not know which one read a page. WHETHER it is used, and for which pages,
    is the admin's choice on the Settings screen (`extraction.document_reader`,
    `extraction.document_reader_pages`); HOW to reach it is here, in config.toml — like the LLM,
    an address is not something to change from a browser.

    No secret lives here: the token is read at call time from the environment variable named
    below, and the Settings screen reports only whether that variable is set.
    """

    # Kensho Extract. The submit and result addresses come from Kensho's API documentation for
    # your account (docs.kensho.com/extract); `{request_id}` in the result address is replaced by
    # the id the submit call returns.
    kensho_submit_url: str = ""
    kensho_result_url: str = ""
    # A ready access token, sent as `Authorization: Bearer <token>`…
    kensho_token_env: str = "KENSHO_ACCESS_TOKEN"
    # …or, when `kensho_token_url` is set, an OAuth refresh token exchanged there for one
    # (grant_type=refresh_token, plus `kensho_client_id` when your account issues one). Kensho
    # access tokens are short-lived; a refresh token lets a server keep running unattended.
    kensho_token_url: str = ""
    kensho_refresh_token_env: str = "KENSHO_REFRESH_TOKEN"
    kensho_client_id: str = ""
    # Sent with the PDF. `structured_document_with_locations` is what returns each block's
    # position — without it there is nothing to place a figure in its column by.
    kensho_params: dict[str, str] = Field(default_factory=lambda: {
        "output_format": "structured_document_with_locations",
        "enhanced_table_extraction": "true",
    })
    kensho_file_field: str = "file"
    kensho_poll_seconds: float = 3.0
    kensho_timeout_seconds: float = 900.0


class ExtractionSettings(BaseModel):
    """Pipeline tuning: native/scanned detection, the mapping ensemble, reconciliation."""

    # Native-vs-scanned page detection (ingest.py:106). A page is NATIVE/MIXED when it clears BOTH
    # floors below — extracted character count and extracted-text area coverage. That is the whole
    # of the configurable rule: page DPI is deliberately NOT part of it. A `low_dpi_threshold: int
    # = 150` used to sit here under a comment naming ingest.py, which made these two read as a
    # third of a rule, but nothing anywhere read it (repo-wide grep: exactly one hit, its own
    # declaration) and it could not have worked — PageSource.dpi (core/models/document.py:27) is
    # never assigned, since ingest.py:114-123 constructs PageSource without it. Reviving it would
    # mean deriving a per-page DPI first, and would reclassify currently-NATIVE pages as SCANNED
    # into an OCR engine that defaults to "stub". Deleted instead.
    native_min_chars: int = 100
    native_min_text_coverage: float = 0.02
    # Mapping ensemble thresholds (see services/mapping.py).
    #
    # THERE IS NO STRING-SIMILARITY TIER: nothing maps a row on wording alone (the rulebook's own
    # ``binding.order`` never declared one). What remains is a MEASUREMENT of how nearly a caption
    # is an authored alias, on the coverage-weighted scale ``mapping._alias_similarity`` reports —
    # not a raw rapidfuzz ratio. Two guards read it and neither can map anything: whether the
    # deterministic evidence dissents from the model's choice, and whether a caption is the printed
    # name of a concept the framework COMPUTES (which must then not be re-homed onto a neighbour).
    #
    # 0.55 is measured, not guessed, and was measured while it was still an accept bar: swept
    # against a real 270-page filing with the template's own subtotals as the oracle, 0.70 → 0.55
    # changed not one mapping and every rollup kept tying, while 0.48 broke three subtotals and 0.40
    # broke five — and the extra mappings those bought were all wrong ("Loss on disposal of
    # investment properties" → ADDITIONS to investment properties). That sweep is why the tier is
    # gone rather than retuned: a looser bar never rescued an unmapped line, it stole a
    # correctly-routed one and asserted something false about it.
    evidence_floor: float = 0.55
    # …and the caption must also explain this much of the alias it is being compared to, so a
    # heading merely contained in a longer concept name is not read as that concept.
    alias_coverage_floor: float = 0.45
    mapping_margin: float = 0.08      # winner must beat runner-up by this margin
    # Confidence + reconciliation.
    auto_accept_confidence: float = 0.80
    recon_abs_tolerance: float = 1.0
    recon_rel_tolerance: float = 0.005
    # How close a note total must come to the face figure before we accept that the note really
    # is a BREAKDOWN of it. Beyond this the note is graded "unconfirmed" rather than asserted as
    # a mismatch — most cited notes are analyses or segment tables, not decompositions. Raising
    # it turns more near-misses into review items; lowering it reports fewer.
    recon_corroboration_rel: float = 0.05
    # Mapping strategy. When an LLM provider is configured, mapping is DESCRIPTION-BASED:
    # the model chooses the canonical concept by meaning (using each candidate's
    # description), not string similarity. The lexical/fuzzy tiers only pre-shortlist
    # candidates. Set false to force the deterministic ensemble even with an LLM present.
    llm_mapping: bool = True
    # How many candidate concepts a REVIEWED row carries, and how many of them are named to the
    # model as the deterministic tiers' own reading.
    #
    # THESE WERE HARDCODED SLICES (`ranked[:5]`, `ranked[:4]`, `primary[:5]`,
    # `candidates[:3]`) and the reason given for leaving them in code was measured and correct at
    # the time: with no string-similarity tier the deterministic pool held at most ONE candidate,
    # so every slice was the whole list and exposing them would have advertised four knobs that
    # could not change an answer. `test_threshold_homes.py` pinned exactly that, and said what to
    # do when it stopped being true — "it starts failing the day a tier is added that can propose
    # a third candidate, at which point the slice becomes a real decision and needs a real home".
    #
    # THAT DAY ARRIVED when `confusable_with` was authored on output_csv_hk (40 mutual pairs over
    # the measured equal-priority collisions, including a 5-concept `is_oci__*` clique). A refused
    # confusable tie returns every tied concept as a candidate, so the pool now reaches 8 and the
    # slice truncates — and `review_candidate_cap` decides what a reviewer sees of it.
    #
    # ITS TWIN IS RETIRED. `llm_deterministic_candidate_cap` (3) decided how much of that same
    # deterministic reading was NAMED TO THE MODEL, on the one call that could have resolved the
    # tie. There is no such call: a confusable tie is now reported rather than resolved (both
    # concepts emitted, the row routed to review), so the only consumer of the shortlist is the
    # reviewer, and one cap serves them.
    #
    # The default is the literal it replaces, so shipped behaviour is unchanged.
    review_candidate_cap: int = 5
    # Worked examples ride in the SYSTEM message, so every request of a run pays for them. The cap
    # bites on exactly one shipped rulebook: hkfrs_hk_china authors 8 (the two this drops are 1,023
    # characters, 16% of that ontology's 6,389-character system prompt) and output_csv_hk authors
    # none. So 6 is not the authored length of anything — raising it to 8 changes what one rulebook
    # tells the model, which is why the default is the literal it replaces and not len(examples).
    #
    # THE ONE PAYLOAD CAP THAT SURVIVED THE ROW REQUEST, because it was never about a row: worked
    # examples are the rulebook's own judgement, they ride in the system prompt, and
    # `services.mapping.authored_guidance` still assembles that for every line-item request.
    llm_worked_examples_cap: int = 6
    # ── THE REQUEST-PAYLOAD CAPS WENT WITH THE ROW REQUEST ──────────────────────────────────────
    #
    # Seven settings stood here. `llm_deterministic_candidate_cap` (3) decided how much of the
    # deterministic reading a row was shown; `llm_example_aliases_cap` (4) how many of each
    # candidate concept's aliases travelled with it; and the five `llm_context_*` settings —
    # `notes_cap` (3), `face_cap` (3), `char_budget` (1200), `min_score` (0.22) and
    # `criteria_boilerplate_fraction` (0.6) — chose which notes and face rows to attach to each
    # printed row, by IDF-weighted cosine against a probe assembled from that row's rival
    # candidates.
    #
    # EVERY ONE WAS A BUDGET FOR A ROW'S SHARE OF A CALL, and a row no longer has one. The model is
    # asked about LINE ITEMS, and the notes a line carries are the ones ITS OWN CONFIGURATION
    # selected — `note_source.note_title_any` plus, where `note_selection` is `semantic`, the notes
    # its authored prose scores against the headings (`services.line_item_notes`). That is a
    # stronger statement of relevance than any per-row score, so there is nothing for a cap to
    # ration: a request carries a handful of named lines and the notes they asked for.
    #
    # THE MEASUREMENTS ARE WORTH KEEPING EVEN THOUGH THE KNOBS ARE NOT, and they are in git
    # history in full: 0.22 sat in a measured gap (correct notes 0.451 worst / 0.605 median,
    # unrelated pairs 0.000 in 43 of 63 cases), and 0.6 isolated the 25 tokens that appear in
    # 76%-99.6% of the shipped rulebook's machine-generated definitions. Both describe scoring a
    # ROW against notes. `ContextPool.select` and `note_context.build_pool` still implement it and
    # are now read by tests only — if a line-item request ever needs to widen beyond what its
    # configuration named, that is the mechanism, and it will need its own measurement rather than
    # these numbers.
    # WHICH LINE ITEMS A RUN ASKS ABOUT. Empty (the default) = all of them.
    #
    # It used to name concepts whose ROWS were forwarded to the model while every other row kept
    # its deterministic answer — a routing gate over printed rows, with a deterministic fallback
    # underneath it for the rows it forwarded. None of that survives: rows are not offered to a
    # model at all (see the retired settings above), so there is nothing to route.
    #
    # What the setting means now is the thing a focus run was always trying to say — ASK ABOUT
    # THESE LINE ITEMS AND NOT THE OTHERS — and it is read at that level, beside
    # `llm_request_grouping`, by `services.line_item_requests`. A key names a line item either way.
    #
    # THE LIVE VALUE IS THE FOCUS LINE ITEMS MASTER'S (`services.focus_master`): an admin keeps the
    # list on the Settings screen, it is stored in the `focus_line_items` table, and it is applied
    # onto this field at startup and on every change, which is what `stages.line_item_llm` reads per
    # run. config.toml's value is the SHIPPED list: the master is seeded from it once, when its table
    # is created, and "Restore the shipped list" puts it back.
    llm_focus_keys: list[str] = Field(default_factory=list)
    # …and the switch that turns the above on, separated from it because the two answer different
    # questions. WHICH lines are in focus is the master's list; WHETHER to restrict this run to them
    # is an operational choice an admin flips from the Settings screen.
    #
    # OFF, IN CODE AND IN THE SHIPPED config.toml ALIKE, at the user's instruction: a run asks the
    # model about every line item `line_item_requests.asked_about` admits, not only the focus list.
    # It shipped ON for a while, so that a second machine — whose database, where an admin's switch
    # is stored, is not in git — would not spend a whole provider budget on its first run; off, a
    # run sends more requests, one group of lines a request. An admin turns it on from the Settings
    # screen, and WHICH lines are in focus is the Focus line items master beside it
    # (`services.focus_master`), seeded from `llm_focus_keys` above, which is the shipped list.
    #
    # A test about focus routing pins the value it needs (tests/test_binding_order.py pins False,
    # the focus tests pin True) rather than inheriting whichever way a deployment points.
    llm_focus_only: bool = False

    # Refuse to ask the model about a note row whose caption is PROSE rather than a line-item name.
    #
    # map_line_items' per-line pass runs over every LINE row of every extracted note, and on a real
    # filing that means sentences: measured on a 367-page HKEX filing, 587 of 627 note rows reached
    # no concept and the longest run to 419 characters ("HK$237,892,000 and HK$222,784,000,
    # respectively, mainly represented sales proceeds rec…"). Each becomes its own paid call asking
    # which balance-sheet concept a sentence fragment is, and two such calls failed on truncated
    # JSON because the reply could not fit.
    #
    # ON BY DEFAULT, at the user's instruction, having been shown what it costs. Measured across
    # the two reference filings:
    #
    #   Chinese 210pp — 15 of 869 note rows skipped (2%), NO mapped row lost; all 15 are prose.
    #   English 367pp — 57 of 627 skipped (9%), 54 of them rows that reached no concept anyway,
    #                   and THREE that map today and no longer will.
    #
    # Two of those three are wrong today and worth losing: bs_nca__land bound to "Pursuant to the
    # PRC Corporate Income Tax Law, a 10% withholding tax is levied…" and to "withholding tax rate
    # may be applied if there is a tax treaty…", i.e. withholding-tax paragraphs mapped to LAND.
    #
    # THE THIRD IS THE PRICE, and it is recorded here so it is not rediscovered as a mystery:
    # bs_nca__goodwill bound to "Goodwill of HK$229,119,000 (2024: HK$215,950,000) arising from the
    # acquisition…" is plausibly CORRECT, and with this on, that row reaches no concept. It is
    # reported in the run log (map_line_items:prose_captions_skipped names the rows and the reason),
    # so the loss is visible rather than silent. Set to false to restore it.
    skip_prose_captions: bool = True
    # ── REMOVED: THE TWO-PATH PRECEDENCE KNOBS ──────────────────────────────────────────────────
    #
    # Four settings stood here — `complex_path_enabled`, `complex_path_services`,
    # `computed_path_precedence` ("complex"/"generic"/"corroborate") and the per-key override
    # `computed_path_by_key`. They arbitrated between TWO ways of reaching the same eight
    # concepts: the rulebook's own reading of a printed caption, and five hand-written
    # derivations (deprec_impairment ~208 enumerated entries, contingent_liabilities ~172,
    # secur_fincl_assets ~91, related_party_receivables ~73, sales_revenues ~18 — ~562 note
    # titles, row captions and formula variants in all) that assembled a figure from note-level
    # datasets through a priority cascade. `services/computed_paths.py` (269 lines) was the single
    # place that arbitration was applied; these four switched it.
    #
    # The derivations are gone, and computed_paths.py with them. There is now ONE path to a
    # figure — the configuration: an alias names the printed caption, the section banner scopes
    # it, the template's rollups check it. With one path there is no precedence to set, nothing to
    # gate per service, and nothing to corroborate, so all four settings are removed rather than
    # left inert. Any concept those derivations used to compute must now be reached by describing
    # its caption in the rulebook; until it is, the cell is blank by design.

    # Publish only notes a face row cites (see stages/prune_notes.py). False publishes every
    # extracted note table regardless of whether any face figure references it.
    prune_unreferenced_notes: bool = True
    # HOW LINE ITEMS ARE GROUPED INTO REQUESTS, when requests are driven by the line item rather
    # than by the printed row.
    #
    #   "none"      one request per line item. The baseline, and the only mode whose answers are
    #               attributable to a single line: nothing else shares the call, so nothing else can
    #               have influenced the answer.
    #   "identical" line items sharing the EXACT SAME selected note set share one request. Safe by
    #               construction — no line item ever receives a note it did not ask for, which is
    #               how a wrong answer acquires a plausible-looking source.
    #   "similar"   line items whose note sets OVERLAP enough share one request
    #               (`llm_group_similarity`). Bigger savings, and the trade is real: some line items
    #               then see notes they did not select.
    #
    # WHY GROUPING SAVES ANYTHING AT ALL. The note context is what a request pays for — measured,
    # `identified_notes` was 22,597 of a 30,407-token request, 74% of it. So line items needing the
    # same notes amortise one copy of that block instead of paying for it each. Measured on the 12
    # depreciation parts that all resolve to one note: 12 separate calls carry ~125,000 characters,
    # one batch of 12 carries ~22,000 — about 5.7x.
    #
    # DEFAULT "identical", IN CODE AND IN THE SHIPPED config.toml ALIKE, at the user's instruction
    # ("why would you want to have over 500 calls, is there a way to be smart about it"). It was
    # "none", and with the focus list off (`llm_focus_only`) that was one request per line: measured
    # on the six reference filings, 431-433 model calls a filing, 349 of them a single face line
    # each sent its whole statement (the balance sheet's rows went out 186 times on 688411). Under
    # "identical", capped at `llm_lines_per_request`, the same lines go in 50-63 line-item requests,
    # and a run makes 60-75 model calls in all.
    #
    # WHAT IT GIVES UP, and why that is now accepted: lines sharing a call can influence each
    # other's answers — sometimes it helps (a subtotal seen beside its components), sometimes it
    # bleeds (one figure reused for two questions) — and a shared answer is not attributable to one
    # line the way a lone one is. The whole-PDF route (`whole_pdf_lines_per_request`) already asks a
    # statement's whole line list in one request, because a model that sees every line of a
    # section can put each printed row on exactly one of them; "identical" asks less together than
    # that (one section, or one note set, at most `llm_lines_per_request` lines). Every per-line
    # fence is unchanged: a line may cite only the notes ITS configuration selected, an answer
    # about a line the request did not ask about is refused, and two lines citing one printed row
    # are settled after the run (`stages.line_item_llm._settle_shared_printed_rows`). "none" is
    # still there, on the Settings screen, as the per-line baseline to compare a run against.
    #   "manual"    the groups the line-item set declares in `request_groups`, and one
    #               request each for every asked-about line the master does not name. For
    #               the cases a score cannot see: a subtotal better judged beside its
    #               components, or two lines whose DISTINCTION is what the model keeps
    #               getting wrong. Read by `services.line_item_requests.plan_requests`.
    llm_request_grouping: Literal["none", "identical", "similar", "manual"] = "identical"
    # THE MOST LINE ITEMS ONE GROUPED REQUEST ASKS ABOUT ("identical" and "similar"; "none" asks
    # one, and the cap does not cut an authored "manual" group). A larger group is asked in
    # consecutive parts of even size (`services.line_item_requests.capped`), cut by the stage after
    # the focus list, the text lines and the `anywhere` lines have taken theirs. Each part is sent
    # the group's notes, and the statement rows its own lines may read on the face — so a part of
    # note lines only carries no statement block.
    #
    # 20, BECAUSE THE REPLY HAS TO ARRIVE INSIDE ONE WAIT. A line-item request carries no file, so
    # it waits `llm.timeout_seconds` (120, the field's most), and a reply is written at the model's
    # speed: the recorded answers of the HK filings run 125 tokens at the median and 379 at the
    # 99th percentile, so 20 lines is a reply of about 2,500 tokens, and its budget
    # (`stages.line_item_llm._max_tokens`, 9,024) leaves room for twenty long ones. Uncapped, one
    # group on 688411 sent 77 income-statement lines, a budget of 31,824 tokens. A smaller cap is
    # more requests and less lost when one fails (its lines fall to the rules); a larger one fewer.
    llm_lines_per_request: int = Field(default=20, ge=1, le=100)
    # WHAT THE MODEL READS BESIDE EACH LINE-ITEM QUESTION, cheapest first.
    #   "selected"  each request's own notes and statements — only what its lines selected. No
    #               line is sent the whole annual report, an `anywhere` line included.
    #   "anywhere"  the same, and every line whose route is `anywhere` is asked with the WHOLE
    #               annual report (`line_item_llm.build_report`: every page's text, every note,
    #               every statement), in batches of its own. The default.
    #   "full"      the whole annual report with EVERY question, in one block that is identical
    #               on every request of the run and is sent BEFORE the question, so a provider's
    #               prompt cache serves it after the first call.
    # The model is told the same thing in each — where each figure is printed — and its citations
    # are checked against the same extracted rows and pages, under the same route fences.
    # Read by `stages.line_item_llm`; an admin can change it from the Settings screen.
    llm_document_context: Literal["selected", "anywhere", "full"] = "anywhere"
    # SEND THE NOTES MANY REQUESTS SHARE ONCE, CACHED. A request's question carries the notes its
    # lines selected, and a provider caches no question, so a note ten requests need was paid for
    # ten times. On, a note carried by enough requests to be cheaper cached
    # (`line_item_llm.shared_note_ids`) is sent in one block before the question, the same bytes on
    # every request that needs one of them, and cached; every other note stays in its question. A
    # line may still cite only the notes it selected. Applies only where the provider caches
    # (`prompt_cache_prices` — the Anthropic and Bedrock gateway adapters with `llm.prompt_cache`),
    # and not where the whole report already goes in front of the question. Off sends every note
    # in its question, as before.
    llm_shared_notes: bool = True
    # A SHARED LIST OF ACCOUNTING SYNONYMS IN THE HEADING SEARCH. The search that picks each line's
    # notes counts the words a heading shares with the line's note terms, so "fixed assets" and
    # "property, plant and equipment" share none. On, every spelling of one concept that
    # `services.heading_synonyms` lists — English, Simplified and Traditional Chinese — is searched
    # beside the line's own, plurals folded, except a spelling a sibling part of the same figure
    # names. It changes which notes a model request is shown and nothing else; off searches each
    # line's own words only, as before.
    llm_note_synonyms: bool = True
    # ONE MODEL CALL PER FILING THAT READS THE NOTE HEADINGS FOR EVERY LINE ASKED ABOUT
    # (`services.note_router`). The model is shown the headings and each line's configuration —
    # definition, note terms, row terms — and names the notes that print the line's figure. Its
    # picks are ADDED to what the configuration and the synonyms found, at most two per line, only
    # notes this filing holds, none about another entity; they never replace a note. A call that
    # fails is logged and the run carries on without it. Needs a provider; off makes no call.
    llm_note_router: bool = True
    # A SUGGESTED LINE FOR EVERY ROW THAT REACHED NONE (`services.row_suggestions`). One model call
    # per filing, after the checks: each printed row raising an `unmapped` card is shown with its
    # statement, heading, figures and neighbours beside the template's lines for that statement,
    # and the model names the line it belongs on, or none. The suggestion is shown on the card with
    # its reason and applied only by a person, through the card's remap; nothing is mapped by it.
    # Needs a provider; off makes no call.
    llm_row_suggestions: bool = True
    # THE DISCLOSURES SCREEN, READ BY THE MODEL (`services.disclosure_reading`). One call per topic
    # the presence scan knows (auditor's opinion, going concern, contingent liabilities, guarantees,
    # commitments, related parties, subsequent events, litigation), each with its own prompt, on the
    # passages where the filing's words touch the topic. Every point must quote the passage it
    # cites or it is dropped; a finding with no point left is withheld. Up to eight calls per
    # filing, none for a topic the filing never mentions. Needs a provider; off makes no call and
    # the screen shows the scan.
    llm_disclosures: bool = True
    # READ SCANNED PAGES WITH OCR. A page with a text layer is always read from that layer — OCR
    # would only re-guess characters the file already holds — so this decides what happens to a
    # page WITHOUT one: on, it is rasterised and read by the `[ocr]` engine (Docling, offline); off,
    # it is skipped and the run log says so. An admin can flip it from the Settings screen.
    ocr_scanned_pages: bool = True
    # A HOSTED DOCUMENT ENGINE (`[document_engine]`, e.g. Kensho Extract). "off" reads pages as
    # before: the text layer, or the `[ocr]` engine for a page without one. "kensho" sends the PDF
    # to Kensho once per filing and reads the pages chosen below from its answer; a page it does
    # not return, or a run where it fails, falls back to the usual reading and the log says so.
    document_reader: Literal["off", "kensho"] = "off"
    # "scanned": only pages with no text layer (in place of OCR). "all": every page read, the
    # engine's text replacing the PDF's own — for filings whose text layer is unreliable.
    document_reader_pages: Literal["scanned", "all"] = "scanned"
    # THE WHOLE PDF TO THE MODEL, IN PLACE OF THE EXTRACTION (`stages.whole_pdf`). Off, a filing is
    # read as always: rows rebuilt from the page, mapped to the template's lines by the rules, the
    # model asked only where a line's figure is printed. On, the pages are classified as before
    # (cheap, and what the Page Scope screen shows), and then the PDF itself — not text the app
    # read out of it — is sent to the model with the template's lines, and the model returns each
    # line's figures with the page it read them on. The row reconstruction, the note tables, the
    # mapping and every stage that works on them are skipped; units, signs and the template's
    # checks run on the model's figures as on the rules'. Every figure is looked for on the page
    # it cites, in the PDF's own text, and says whether it was found. If the provider cannot take a
    # file, or no request succeeds, the run is read by the rules and the log says why. Needs a
    # provider that takes files (anthropic, bedrock_gateway, openai, azure_openai).
    #
    # OFF IN CODE, ON IN THE SHIPPED config.toml — the value a fresh clone and "restore defaults"
    # get. A Settings built without that file (or with a file that does not set it) stays off.
    whole_pdf_to_model: bool = False
    # Which pages go: "statements" — the pages the classifier found to be statements and notes
    # (or the pages a person chose on the Page Scope screen); "all" — every page.
    whole_pdf_pages: Literal["statements", "all"] = "statements"
    # The most pages one request carries; a longer selection is sent in consecutive parts, each
    # asked every line. Claude reads at most 600 pages a request, and 100 on a model whose window
    # is under a million tokens.
    whole_pdf_pages_per_request: int = Field(default=100, ge=1, le=600)
    # The largest request the provider takes, in megabytes, counting the PDF in base64. A part
    # over it is halved. Claude's own API takes 32 MB; Amazon Bedrock is lower, hence 20.
    whole_pdf_max_request_mb: int = Field(default=20, ge=1, le=128)
    # Template lines asked in one request — at most; a request never mixes two statements. 250 so a
    # statement's whole line list goes in one request (202 on the HK balance sheet): the model can
    # only put each printed row on exactly one line, and the rows no line describes into the
    # section's "other" line, when it sees every line of the statement. At 60 the balance sheet
    # went in four requests, none of which knew what the others' lines would claim. Each request
    # sends the same file, cached after the first.
    whole_pdf_lines_per_request: int = Field(default=250, ge=5, le=300)
    # HOW MANY LINE-ITEM REQUESTS ARE IN FLIGHT AT ONCE. The first request of a run is always
    # sent on its own (it is the one that fills the provider's prompt cache), then up to this many
    # together. Replies are processed in plan order either way, so the figures a run writes do not
    # depend on it — only how long the run takes. 1 is one request at a time. The shipped
    # config.toml sends 4 at once. READ BY THREE STAGES: the line-item figure requests
    # (`stages.line_item_llm`, the first of each prompt prefix alone) and the whole-PDF requests
    # (`stages.whole_pdf`, the first of each part alone), and the disclosure readings
    # (`stages.disclosure_reading`, which had a fixed 4 of its own; they share no prompt beginning,
    # so they go this many at once from the start). The line-item stage's text and narrative
    # requests — two or so a filing — still go one at a time.
    llm_parallel_requests: int = Field(default=1, ge=1, le=16)
    # MAY AN AUTHORED EXCLUSION REFUSE A MODEL'S CITATION?
    #
    # `note_source.row_caption_none` and `row_terms_none` are the author's statement of rows that
    # must NEVER count — 14,943 entries across the 77 parts, against 4,211 positive terms. They are
    # enforced on the deterministic row and prose routes and, until this setting existed, on nothing
    # else: an LLM answer was checked only for POSITIVE agreement with `row_terms`, so a caption the
    # author had explicitly excluded was accepted whenever it shared one discriminating word.
    # Measured on `sub__pbt_oper_exp_depreciation`: "Opening balance of accumulated depreciation",
    # "Depreciation on disposal" and "Depreciation transferred out" are each vetoed and each were
    # accepted — all three real rows of a PP&E movement schedule, sitting beside the wanted one.
    #
    # ON BY DEFAULT, because an exclusion an author wrote and the engine ignores is worse than no
    # exclusion: it reads as a control. A switch rather than a constant because it changes which
    # figures publish — turning it on refuses citations that previously produced numbers, and a
    # deployment mid-review may want to see the before and after against the same filing.
    #
    # A REFUSED CITATION IS NOT DISCARDED. It is counted, named as unverified and the line is sent
    # to review (`stages.line_item_llm`), so enabling this narrows what is TRUSTED rather than what
    # is published — which is why it is safe to ship on.
    llm_vetoes_bind_model_answers: bool = True
    # The overlap two note sets need to share a request under "similar", as a Jaccard index —
    # |A n B| / |A u B|. 1.0 is "identical" by another name. Read only in "similar" mode.
    #
    # 0.70, DOWN FROM 0.80, BECAUSE 0.80 MADE THE MODE INERT. Swept over both reference filings
    # (`scripts/sweep_group_similarity.py`), every value from 0.80 to 1.00 produces grouping
    # byte-identical to `identical` — so an operator choosing "similar" and expecting a saving got
    # none, and nothing said so. The reason is the shape of the real sets: after
    # `notes_for_line_item`'s cap a line carries one to three notes, and Jaccard on small sets is
    # coarse — {7} vs {7,12} is 0.50, {7,12} vs {7,19} is 0.33. No such pair ever reaches 0.80, so
    # at 0.80 only IDENTICAL sets merge, which is the other mode.
    #
    # 0.70 IS THE FIRST VALUE THAT BINDS, AND THE ONLY ONE THAT HELPS FOR FREE. Measured on laisun
    # over all 518 asked-about lines:
    #
    #                requests   ~tokens   LARGEST request
    #   identical         214   810,058            74,750
    #   similar 0.70      195   760,996            74,750     -9% requests, -6% tokens
    #   similar 0.60      144   635,872           113,254     largest +51%
    #   similar 0.30       42   547,255           261,113
    #
    # THE LARGEST REQUEST IS THE CONSTRAINT, not the total, because a gateway refuses per request
    # and a refused request loses its lines to the deterministic route. At 0.70 it does not move at
    # all while the request count falls; below 0.70 every further saving is bought by making one
    # request bigger, which is the wrong trade. suncreate behaves the same way with smaller
    # margins (445 -> 439 requests, largest unchanged).
    llm_group_similarity: float = 0.70
    # THERE IS NO REGISTRY SWITCH HERE ANY MORE. `mapping_engine` used to stand at this spot,
    # a Literal["ontology", "line_items"] defaulting to "ontology", and it selected between two
    # registries: the ontology rulebook and the merged line-item configuration. The line-item set
    # is now the SINGLE configuration engine — there is no second registry to point at, so there
    # is nothing to select and the setting is gone rather than pinned. Do not reinstate it: a
    # switch is what let the merged configuration ship inert, with what a user configured on the
    # Line Items screen affecting nothing.

    # ── SEVEN SETTINGS STOOD HERE AND ARE RETIRED WITH THE ROW-DRIVEN LLM PATH ──────────────────
    #
    # `mapping_scope` ("per_statement" | "per_line") chose between batching printed rows into one
    # call and asking about them one at a time. `llm_batch_max_items` (25) cut a batch into chunks
    # and, because `_match_chunk` derived its section tokens from the rows in the chunk, also
    # decided how much vocabulary each call could choose from. `llm_batch_response_floor_tokens`
    # (8192) and `llm_line_max_tokens` (512) were the completion allocations for a batch reply and
    # a single-caption reply. `llm_candidate_cap` (60) bounded how many concepts one row was
    # offered. `llm_max_concurrency` (6) sized the thread pool the chunks were dispatched on.
    # `llm_only_keys` restricted the candidate list to named concepts.
    #
    # EVERY ONE OF THEM DESCRIBED A CALL ABOUT A PRINTED ROW, and no such call is made. Concept
    # mapping is settled by the deterministic ensemble (`services.mapping.match` — exact
    # normalised alias, then the rule tier); the model is asked about LINE ITEMS and the notes
    # they name, planned and grouped by `services.line_item_requests` under
    # `llm_request_grouping` below. A chunk size, a per-row candidate cap and a batch response
    # floor have no meaning at that level: the unit is a line item and the payload is its notes.
    #
    # Do NOT reinstate one of these to size a line-item request. The numbers were measured against
    # row payloads (a 25-decision envelope, a 60-concept shortlist for one caption) and carrying
    # them over would put a row-shaped bound on a differently shaped request while looking
    # justified. Declare what the line-item path actually needs, with its own measurement.
    # `llm_note_structuring` STOOD HERE AND WAS DELETED. It declared that "multi-column notes are
    # structured by the configured LLM before they can enter ontology mapping", it shipped `true`
    # in config.toml, and it had ZERO readers — no stage among the 21 in app/stages, no service, no
    # test. The capability it advertised lived in app/services/note_structure_llm.py, which had no
    # importer either and was deleted with it. Worse than dead, it CONTRADICTED the code it named:
    # `services.notes_extract.extract_note_tables` documents that note tables "are reconstructed
    # exclusively from positioned source tokens" and that its `llm_provider`/`ai_required`
    # parameters survive only for caller compatibility.
    #
    # Deleted rather than wired, because wiring it would have shipped two defects: the module's
    # `structure_note_matrix` set `period_label`/`period_display` to CATEGORY headers ("Buildings",
    # "Total") instead of periods — a different semantic from what link_notes and reconcile read —
    # and its `provider.complete_structured` call had no try/except, so it could not honour this
    # declaration's own promise that a failed call "drops the unsupported matrix".
    #
    # Gap closing. When a section subtotal computed from the template's lines differs from the
    # one the document printed, offer the model the extracted lines that reached no statement and
    # ask which belong in that section's "Others". Arithmetic bounds the choice — an option must
    # close the difference in BOTH periods — but the placement is the model's judgement. Off, or
    # with no provider configured, the difference stays a review item instead.
    llm_gap_routing: bool = True
    # ONE PRINTED FIGURE MAPPED ONTO TWO LINE ITEMS — ask which line it belongs on. Measured:
    # `sub__ppe_depreciation` and `sub__fixed_asset_depreciation` both read 366,943,014.10 from one
    # note, and their parent's rung adds all five asset lines, so the charge published doubled at
    # 237,254,155.34 against a true 118,627,077.67. Detection needs no knowledge of the concepts —
    # it is the same page, box and amount in one slot — but whether the figure belongs on both
    # (different cuts of one disclosure) or on one alone is a judgement, so it is asked.
    #
    # ON BY DEFAULT AND SAFE OFF. With this false, or no provider configured, every contest is
    # recorded and flagged for review and no figure moves, so the deterministic result is
    # unchanged — the stage can only ever remove a figure on an explicit answer naming the line
    # that keeps it.
    llm_shared_figure_tiebreak: bool = True
    # THE CONFIDENCE AN ANSWER NEEDS BEFORE IT REMOVES A FIGURE. The stage removes a figure from a
    # line only when the model's answer carries at least this confidence (0 to 1); below it the
    # contest is flagged `shared_figure_unresolved`, as with no provider, and every figure stays.
    llm_shared_figure_min_confidence: float = 0.6
    # Contingent Liabilities' narrative. The deterministic pass in services.contingent_liabilities
    # always classifies every item and computes every total from the filing's own figures — the
    # model never sees a number it was not given and never changes one. Enabled, it only rewrites
    # the summary paragraph and each unclassified item's short statement in clearer English; off,
    # or with no provider configured, the deterministic prose is what is shown.
    llm_contingent_liabilities: bool = True
    # THE TEMPLATE A RUN USES WHEN THE CALLER PINS NONE, by template KEY. Empty (the built-in) keeps
    # the rule `routes.extractions.default_template_id` states: the one template with a line-item
    # set in force, else the run is refused with `template_required`. The shipped reference data
    # puts four in force, so without this every unpinned run on a fresh install is refused — and a
    # caller such as CPS cannot pin by id, because template ids are minted per database. Named
    # here, the key is used whenever that template has a set in force; when it has none the rule
    # above applies unchanged, and the refusal says so.
    default_template_key: str = ""


# The FinExtract roles a CPS role can be mapped to (``security.rbac.Role`` values). Plain strings
# here so this module does not import the security package.
CPS_FINEX_ROLES = ("admin", "reviewer", "analyst")


class CpsSettings(BaseModel):
    """FinExtract embedded in CPS as a built-in service — how a CPS caller is identified.

    CPS's own services take the acting human from the ``X-Actor`` header (the gateway sets it from
    a verified CPS token when one is presented, and otherwise passes it through). Embedded, this
    module does the
    same — see ``security.rbac.current_principal`` — but ONLY when the process was started with
    ``CPS_EMBEDDED=1`` in its environment (:func:`cps_embedded`). That switch is deliberately not a
    field here: a value in config.toml, ``FINEX_*`` or a stored setting cannot turn header trust on.

    ``role_map`` translates the CPS roles a caller sends in ``X-CPS-Roles`` (a comma list) into the
    three FinExtract roles; the FIRST role in the header that maps decides, so the caller states
    the priority. A FinExtract role name itself (``analyst`` …) is always accepted. ``default_role``
    is used only when the header is absent; a header naming no mappable role is refused rather than
    given the default.
    """

    default_role: str = "analyst"
    role_map: dict[str, str] = Field(default_factory=lambda: {
        "ADMIN": "admin",
        "CREDIT_OFFICER": "reviewer", "CREDIT_HEAD": "reviewer", "RISK_OFFICER": "reviewer",
        "CRO": "reviewer",
        "ANALYST": "analyst", "CREDIT_ANALYST": "analyst", "RM": "analyst", "RM_HEAD": "analyst",
        "CREDIT_OPS": "analyst",
    })

    # A role this module does not have fails AT STARTUP, naming the field — not on the first CPS
    # request, as a 500 inside authentication.
    @field_validator("default_role")
    @classmethod
    def _known_default(cls, value: str) -> str:
        role = str(value or "").strip().lower()
        if role not in CPS_FINEX_ROLES:
            raise ValueError(f"[cps] default_role must be one of {', '.join(CPS_FINEX_ROLES)}")
        return role

    @field_validator("role_map")
    @classmethod
    def _known_targets(cls, value: dict[str, str]) -> dict[str, str]:
        bad = sorted(k for k, v in value.items() if str(v or "").strip().lower() not in CPS_FINEX_ROLES)
        if bad:
            raise ValueError(f"[cps.role_map] maps {', '.join(bad)} to a role that is not one of "
                             f"{', '.join(CPS_FINEX_ROLES)}")
        return {str(k).strip(): str(v).strip().lower() for k, v in value.items()}


def cps_embedded() -> bool:
    """Whether this process runs as CPS's built-in FinExtract service (``CPS_EMBEDDED=1``).

    Read from the PROCESS ENVIRONMENT on every call and from nowhere else: ``cps-run.sh`` sets it,
    and nothing a request, config.toml or the Settings screen can reach turns it on.
    """
    return os.environ.get("CPS_EMBEDDED", "").strip().lower() in ("1", "true", "yes", "on")


def _unbound_toml_keys(values: Mapping[str, Any], model: type[BaseModel]) -> list[str]:
    """Dotted paths of every ``config.toml`` key that binds to no field on ``model``.

    Recurses into a key whose field is itself a ``BaseModel`` (``[auth]``, ``[llm]``, …), so a
    misspelt key INSIDE a real table is reported as ``llm.temprature`` rather than the table
    being reported as fine. Names are compared lowercased because pydantic-settings matches
    fields case-insensitively by default, and a report must not accuse a key that does bind.

    Pure and separate from the logging so it can be asserted on directly.
    """
    fields = model.model_fields
    lowered = {name.lower(): field for name, field in fields.items()}
    unbound: list[str] = []
    for key, value in values.items():
        field = lowered.get(str(key).lower())
        if field is None:
            unbound.append(str(key))
            continue
        annotation = field.annotation
        if (isinstance(annotation, type) and issubclass(annotation, BaseModel)
                and isinstance(value, Mapping)):
            unbound.extend(f"{key}.{sub}" for sub in _unbound_toml_keys(value, annotation))
    return unbound


_TOML_KEYS_REPORTED = False


def _report_unbound_toml_keys(
    source: TomlConfigSettingsSource, settings_cls: type[BaseSettings]
) -> None:
    """One WARNING naming every ``config.toml`` key that was loaded and then thrown away.

    WHY THIS EXISTS. ``config.toml``'s own header says "It is read at startup by
    app/config.py", and a reader reasonably assumes that means every key in it. It does not:
    ``Settings`` sets ``extra="ignore"``, so a key that matches no field is discarded in
    silence. That is exactly what happened to the shipped ``[app]`` table — `Settings` has no
    ``app`` field (``app_name`` and ``api_prefix`` are top-level), so
    ``TomlConfigSettingsSource(Settings)()`` handed back an ``app`` key and BOTH values under it
    were dropped. It went unnoticed for as long as it did only because the two shipped values
    equalled the built-in defaults; a deployment setting ``api_prefix = "/api/v2"`` got a server
    still mounted at /api/v1 and no indication why. Both keys are now bare top-level keys and
    bind — and this reports the next one that does not.

    ``extra="forbid"`` would be the tempting fix and is the wrong one: ``extra`` governs the
    whole ``Settings`` model, which is fed by the environment and ``.env`` as well as this file,
    so any stray ``FINEX_*`` variable in a deployment's shell would become a hard startup crash.
    A WARNING is the right severity for "you wrote a knob that does nothing" — and WARNING is
    also the floor that actually reaches stderr, since this app configures no logging and only
    WARNING and above gets through ``logging.lastResort``.

    Called from ``settings_customise_sources`` (rather than from ``get_settings``) so it fires
    for any ``Settings()`` — scripts and tests construct one directly — but guarded to fire ONCE
    per process, because ``Settings()`` is constructed many times over a run and the file cannot
    change underneath it.
    """
    global _TOML_KEYS_REPORTED
    if _TOML_KEYS_REPORTED:
        return
    _TOML_KEYS_REPORTED = True
    try:
        values = source()
    except Exception as exc:  # noqa: BLE001 - a bad/missing config.toml is the loader's error to raise
        _LOG.warning("config.toml could not be re-read to check for unbound keys: %s", exc)
        return
    if not isinstance(values, Mapping):
        return
    unbound = sorted(_unbound_toml_keys(values, settings_cls))
    if unbound:
        # Name the file the SOURCE read, not `_CONFIG_TOML`: a subclass or a test can point
        # `toml_file` elsewhere, and a warning that names the wrong file sends the reader to a
        # file whose keys are all fine.
        _LOG.warning(
            "%s: %d key(s) bind to no setting and are IGNORED: %s. Check the name and the "
            "nesting against Settings in app/config.py — a whole table listed here means the "
            "table itself is not a settings group, and every key under it was dropped.",
            getattr(source, "toml_file_path", _CONFIG_TOML), len(unbound), ", ".join(unbound))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FINEX_",
        env_file=".env",
        env_nested_delimiter="__",
        toml_file=str(_CONFIG_TOML),
        extra="ignore",
    )

    app_name: str = "FinExtract Extraction API"
    api_prefix: str = "/api/v1"

    # Persistence — SQLite by default; point at Postgres in prod (portable via SQLAlchemy).
    database_url: str = "sqlite:///./finex.db"

    # Object storage — local filesystem by default (portable via the ObjectStore port).
    object_store_backend: str = "local"  # local | s3 | minio
    object_store_root: Path = Path("./_object_store")

    # Grouped, file-driven configuration (sections in config.toml).
    auth: AuthSettings = AuthSettings()
    features: FeatureSettings = FeatureSettings()
    llm: LlmSettings = LlmSettings()
    ocr: OcrSettings = OcrSettings()
    document_engine: DocumentEngineSettings = DocumentEngineSettings()
    extraction: ExtractionSettings = ExtractionSettings()
    cps: CpsSettings = CpsSettings()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Precedence (first wins): init args > env > .env > config.local.toml > config.toml >
        # file secrets. The two TOML files merge table by table, so config.local.toml need only
        # hold the keys this machine changes.
        toml_settings = TomlConfigSettingsSource(settings_cls)
        # …and say so when a key in that file binds to nothing. See _report_unbound_toml_keys:
        # extra="ignore" drops an unknown key without a word, which is how the shipped `[app]`
        # table was read and discarded on every boot.
        _report_unbound_toml_keys(toml_settings, settings_cls)
        local = []
        if _LOCAL_TOML.is_file():
            local_settings = TomlConfigSettingsSource(settings_cls, toml_file=_LOCAL_TOML)
            _report_unbound_toml_keys(local_settings, settings_cls)
            local = [local_settings]
        return (
            init_settings,
            _PinnedLlm(settings_cls),
            _WithoutLlm(settings_cls, env_settings, "environment"),
            _WithoutLlm(settings_cls, dotenv_settings, ".env"),
            *local,
            toml_settings,
            file_secret_settings,
        )


# --- the LLM has one home ------------------------------------------------------------------------

_PINNED_LLM: dict[str, Any] = {}
_WARNED_LLM_SOURCES: set[str] = set()


def pin_llm(**fields: Any) -> None:
    """Pin LLM fields IN CODE, over config.toml — for the test suite and offline scripts only.

    Not a configuration location: nothing an operator edits reaches it. The suite pins the offline
    ``stub`` provider so no test calls a real model; a script that probes one model pins that
    model for its own process. Applied to every ``Settings()`` built afterwards and to the cached
    one. ``pin_llm()`` with no fields clears the pins.
    """
    if not fields:
        _PINNED_LLM.clear()
    _PINNED_LLM.update(fields)
    if get_settings.cache_info().currsize:
        live = get_settings().llm
        base = LlmSettings(**{**_toml_llm(), **_PINNED_LLM})
        for name in LlmSettings.model_fields:
            setattr(live, name, getattr(base, name))


def _toml_llm() -> dict[str, Any]:
    """The ``[llm]`` table as the two TOML files give it — config.local.toml over config.toml."""
    import tomllib
    out: dict[str, Any] = {}
    for path in (_CONFIG_TOML, _LOCAL_TOML):
        try:
            with open(path, "rb") as fh:
                out.update(dict(tomllib.load(fh).get("llm") or {}))
        except FileNotFoundError:
            continue
    return out


def warn_if_llm_unconfigured(settings: "Settings") -> list[str]:
    """Say, once at startup, that the LLM gateway address or model is missing — and where to set it.

    Both are deliberately absent from the repository, so a fresh checkout has neither until
    `config.local.toml` is created. Returned as well as logged, so the caller can print it.
    """
    llm = settings.llm
    if str(llm.provider or "").lower() in ("stub", ""):
        return []
    missing = [name for name, value in (("base_url", llm.base_url), ("model", llm.model))
               if not str(value or "").strip()]
    if llm.provider in ("anthropic", "openai") and missing == ["base_url"]:
        return []        # these two have a public default address
    if not missing:
        return []
    message = (f"LLM not configured: [llm] {' and '.join(missing)} not set. Copy "
               f"{_LOCAL_TOML.with_name('config.local.example.toml').name} to {_LOCAL_TOML.name} "
               f"(it is gitignored) and fill in the gateway address and model. Until then every "
               f"model call fails and extraction runs on the deterministic route only.")
    _LOG.warning(message)
    return [message]


def warn_if_llm_key_missing(settings: "Settings") -> list[str]:
    """Say, once at startup, that the LLM key is not in the environment — naming the variable.

    The gateway address and model ship in config.toml, so the key is the one thing a machine has
    to supply; without it every model call is refused and extraction runs deterministically."""
    llm = settings.llm
    if str(llm.provider or "").lower() in ("stub", ""):
        return []
    if os.environ.get(llm.api_key_env):
        return []
    message = (f"LLM key not set: put the gateway key in the {llm.api_key_env} environment "
               f"variable (or in the gitignored backend/.env). Until then every model call fails "
               f"and extraction runs on the deterministic route only.")
    _LOG.warning(message)
    return [message]


class _PinnedLlm(PydanticBaseSettingsSource):
    def get_field_value(self, field, field_name):  # pragma: no cover - __call__ is used instead
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        return {"llm": dict(_PINNED_LLM)} if _PINNED_LLM else {}


class _WithoutLlm(PydanticBaseSettingsSource):
    """An env / .env source with the ``llm`` table removed, and a WARNING naming what was dropped.

    A ``FINEX_LLM__MODEL`` that silently lost to config.toml would be the same trap as the one this
    removes, so it is named once per process rather than ignored in silence.
    """

    def __init__(self, settings_cls, inner: PydanticBaseSettingsSource, where: str) -> None:
        super().__init__(settings_cls)
        self._inner, self._where = inner, where

    def get_field_value(self, field, field_name):  # pragma: no cover - __call__ is used instead
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        data = dict(self._inner())
        dropped = data.pop("llm", None)
        if dropped and self._where not in _WARNED_LLM_SOURCES:
            _WARNED_LLM_SOURCES.add(self._where)
            names = ", ".join(f"FINEX_LLM__{k.upper()}" for k in sorted(dropped))
            _LOG.warning(
                "LLM settings in the %s are IGNORED (%s): the LLM is defined only in %s [llm]. "
                "Move the values there and delete these.", self._where, names,
                f"{_LOCAL_TOML.name} / {_CONFIG_TOML.name}")
        return data


def _export_provider_keys(settings: Settings) -> None:
    """Publish the API keys named by ``*_api_key_env`` from ``.env`` into ``os.environ``.

    WHY THIS IS NEEDED AND WAS NOT OBVIOUS. Every adapter reads its key at CALL time with
    ``os.environ.get(cfg.api_key_env)`` — ``anthropic_llm.py:48``, ``azure_doc_intelligence.py:92``
    — deliberately, so the key is never held in a settings object, never persisted, and never
    reaches the settings API that the admin UI reads. But pydantic-settings loads ``.env`` into the
    MODEL, not into the process environment, so a key placed in ``.env`` was read by nothing:
    ``"OPENROUTER_API_KEY" in os.environ`` stayed False both before and after ``get_settings()``.
    The only thing that ever worked was an ad-hoc ``export`` in the shell that launched uvicorn —
    which is invisible, unshared, and silently lost on the next restart, taking LLM extraction with
    it while every other route kept answering.

    So: the VALUE still only ever lives in the environment, and ``.env`` becomes a place to put it
    that survives a restart. ``.env`` is gitignored (``.gitignore:35``), and this reads only the
    variables the configuration actually names as key-holders — not everything in the file.

    A REAL ENVIRONMENT VARIABLE ALWAYS WINS. Someone who exported a key for one run must not have
    it overridden by a stale line in a file, which is the same precedence ``settings_customise_sources``
    already gives env over .env.
    """
    named = {settings.llm.api_key_env, settings.ocr.azure_api_key_env,
             settings.document_engine.kensho_token_env,
             settings.document_engine.kensho_refresh_token_env}
    from_dotenv = DotEnvSettingsSource(Settings, env_file=".env", env_prefix="")
    try:
        values = from_dotenv()
    except Exception:                      # a missing or unreadable .env is not an error here
        return
    # DotEnvSettingsSource lowercases keys for field matching, so compare case-insensitively.
    lowered = {str(k).lower(): v for k, v in values.items()}
    for var in sorted(n for n in named if n):
        if os.environ.get(var):
            continue                       # an exported key wins over the file
        found = lowered.get(var.lower())
        if isinstance(found, str) and found.strip():
            os.environ[var] = found.strip()


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    _export_provider_keys(settings)
    return settings
