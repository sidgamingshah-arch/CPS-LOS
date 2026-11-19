# CAM Platform — Detailed Technical Architecture (v2)

AI-Assisted Credit Assessment Memo (CAM) generation platform. Companion to the
BRD, to [contracts.md](contracts.md) (full API surface), and
[traceability.md](traceability.md) (requirement → implementation). Design
decisions with alternatives are in [adr/](adr/).

> **One-line mental model.** A React SPA talks to a single API gateway, which
> fronts ten small FastAPI services. Business logic (prompts, KPIs, templates,
> document types) lives in *versioned masters*, not in code. A run resolves and
> **snapshots** those masters, queues one job per memo section, and a worker pool
> drives a four-agent LLM pipeline per section through a locked-down GenAI
> gateway — grounded on the case's own documents, whole or read in full in parts (§7),
> and optional external **connectors** — then assembles the memo with a data-gap
> trailer and hands it to an editor/export service. Everything is snapshotted,
> hash-chain audited, and correlation-id traced end to end. A separate retrieval
> service fetches an entity's PUBLISHED documents into a case — from an official
> feed or the entity's own site, only where the source permits automated access —
> and hands everything else to an analyst (§6b).

---

## 1. Principles

1. **Configuration over code (FR-A\*).** Generation behaviour is authored by
   business admins as masters and evolves without a vendor release.
2. **Everything through the gateway (NFR-04).** No point-to-point service calls;
   the gateway is the local stand-in for the bank's APIM and carries the same
   policies (authN, throttling, correlation, access logs).
3. **The model plane is closed (NFR-10).** Only service identities may reach
   `/api/genai`; the gateway rejects end-user tokens at the edge. The SPA can
   never reach a model endpoint.
4. **Reproducibility by snapshot.** A run freezes every master version, the
   preference profile, the resolved bundle, and any external context — replaying
   a run does not depend on masters staying still.
5. **Grounded, not fabricated (FR-D03/D04).** Sections are drafted only from
   attributed source facts; a deterministic backstop flags any number/date that
   cannot be traced to supplied material.
6. **Fail-open at the edges, fail-safe at the core.** Optional subsystems
   (connectors, the embedding ranking, email, master-config lookups) degrade
   gracefully and never break a run, and none degrades by cutting a document to
   its first part (ADR-0049); security gates (auth, model-plane closure) fail closed.
7. **Auditable end to end.** Hash-chained audit events + one correlation id from
   upload → generation → edit → export.

---

## 2. Component & topology view

```mermaid
flowchart LR
    subgraph POP["Presentation"]
        FE["React SPA (CAM Studio)<br/>relative /api calls"]
    end
    subgraph EDGE["API gateway :8080 (APIM stand-in)"]
        GW["authN · path routing · throttle<br/>correlation-id · access log<br/>model-plane closed to users<br/>serves built SPA (single origin)"]
    end
    subgraph POD["Application services (FastAPI)"]
        AUTH["auth :8101<br/>IdP stub → OIDC"]
        MC["master-config :8102<br/>masters + maker-checker"]
        DOC["document :8103<br/>cases · VAF · extract · retrieve"]
        TAG["tagging :8104<br/>auto-classification"]
        ORCH["orchestration :8105<br/>runs · queue · workers · notify"]
        GENAI["genai :8106<br/>prompt assembly · providers · trace-check"]
        OUT["output :8107<br/>CAM editor · chat · exports"]
        AUD["audit :8108<br/>hash-chained trail"]
        RUL["rules :8109<br/>rule-composition engine"]
        RET["retrieval :8110<br/>public documents · permission gate<br/>register · receipts"]
    end
    LLM["Approved model endpoint<br/>Anthropic · OpenAI-compat · Azure OpenAI · mock"]
    EMB["Embedding endpoint<br/>(OpenAI-compat · Azure · local hash)"]
    SEARCH["Azure AI Search<br/>(optional retrieval backend)"]
    CONN["Client connectors<br/>negative-news · web/search<br/>(third-party, OUT of gateway)"]
    PUB["Public sources<br/>GLEIF · SEC EDGAR · Companies House<br/>EDINET · OpenDART · SerpApi<br/>companies' own sites"]
    SMTP["SMTP relay<br/>(completion email)"]
    PG[("PostgreSQL / SQLite<br/>system of record")]
    BLOB[("Object store / Azure Blob<br/>binaries + text extracts")]

    FE -->|HTTPS, JWT| GW
    GW --> AUTH & MC & DOC & TAG & ORCH & OUT & AUD & RET
    DOC -->|via gw| TAG & MC
    ORCH -->|via gw| MC & DOC & GENAI & OUT & AUTH
    OUT -->|via gw| GENAI & DOC
    RET -->|via gw| DOC & GENAI
    RET -. "GET only, PoliteFetcher" .-> PUB
    MC -->|sandbox test| GENAI
    GENAI --> LLM
    DOC --> EMB & SEARCH
    ORCH -. "direct egress, key-scoped" .-> CONN
    ORCH -. "best-effort" .-> SMTP
    POD --> PG
    DOC --> BLOB
    AUTH & MC & DOC & TAG & ORCH & OUT & RET -. audit via gw .-> AUD
```

Ports are the local-dev layout (`scripts/run_stack.py`); in containers each
service is the same image with a per-container `SERVICE_MODULE` (ADR-0001) and
the gateway routes by env (`CAM_ROUTE_*`). The SPA uses **relative `/api` paths**,
so when the gateway serves the built `frontend/dist` the whole app is one origin.

### The six planes

The arrows above belong to six distinct planes, each with its own trust and
egress rules — this separation is the backbone of the security model:

| Plane | Who initiates | Path | Auth carried | Egress |
|---|---|---|---|---|
| **Control** | SPA → services | via gateway | end-user JWT | internal |
| **Model** | services → genai | via gateway | **service token only** | genai → LLM |
| **Retrieval** | document svc | direct to embed/search backend | backend key (env) | embeddings / index |
| **Connector** | orchestration | **direct, out-of-gateway** | **connector key only** | third-party feeds |
| **Storage** | document svc | adapter | backend conn string (env) | blob store |
| **Public document** | retrieval svc | **direct, out-of-gateway, through `PoliteFetcher` only** | a feed's or SerpApi's own key, by env-var name; never a platform token | public registers, regulators' feeds, companies' own sites — GET only |

---

## 3. The masters model (FR-A\*, ADR-0003)

Master types, one generic versioned engine (`master-config`):

- **Templates** — ordered section list; each section references a section-prompt
  and may be *conditional* (`include_if_doctype`) or *fixed-format*, and may
  declare `depends_on` (section interlinking), `part` (structural grouping) and
  `uses_external_context` (connector opt-in).
- **Section prompts** — the per-section instructions, with `{{placeholders}}`
  and the `{{industry_kpis}}` marker.
- **Global standing rules** — house style + guardrails prepended to every prompt.
- **Document types** — the doctypes used for classification and section mapping.
- **KPI sets** — per-industry KPI definitions rendered into the prompt.
- **Code lists** — managed code-value reference lists (`segment`, `relationship`,
  `exposure_country`, `product`, …) of `{code, label, active, parent_code}`. The
  front end reads the published entries to populate dropdowns; a list naming a
  `parent_list` is **dependent** (each entry's `parent_code` names its parent
  entry), which is how `product` is filtered by the selected `segment`. A
  template's `segment`/`relationship` are codes validated against these lists,
  and its `products` are the product codes it serves (empty = all in the
  segment), which is what makes a product selectable on a transaction. Each
  master type also has its own Excel template download + upload, and admin form
  fields carry inline info tooltips.
- **Credit policies** (`policies`) — per country, plus a `generic` bank-wide
  policy: a checklist of requirements with a severity
  (breach/deviation/advisory) and optional evidencing doc types. A transaction
  declares up to three countries of exposure and EVERY one's policy is layered on
  top of the bank-wide one — resolving only the primary would report its checks as
  the whole checklist, and an absent check reads as a satisfied one.
  Credit policy is the only half of the deviation checklist that is a master. It
  is bank-wide or per country, changes rarely, and binds people other than the
  memo's author — which is what maker-checker over a master is for.
- **Document validity** (`validities`) — per document type, how long a document
  stays current: a whole number of months or years (1 month to 10 years),
  measured from the end of the period its label names or from when the platform
  received it. A type with no published rule never expires. Validity is computed
  when a case's documents are read, from the published rule and today, and never
  stored, so a new rule re-dates every document at once. It FLAGS and never
  blocks: a chip on each tag, and warnings in the case's completeness check,
  which leave `can_proceed` and run creation untouched. A master that cannot be
  read, that publishes a row the document service cannot parse, or that answers with a
  body that is not a list of rows, leaves every tag unassessed, with a warning that says
  so, and is never read as "no rule"; the retrieval service reads an unreadable master,
  an `industry_report` row it cannot parse, a body that is not a list and a list holding
  a row that is no rule (not an object, or no string doctype) as that outage too. The `industry_report`
  rule also drives the shared industry library's staleness and the industry
  lookup's year floor in place of `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS`, which
  stays only as the fallback where no rule is published; a stale report a
  longer rule makes valid is active again only on evidence of a free release,
  and held for a reviewer otherwise. ADR-0041.
- **Risk-acceptance criteria are NOT a master** (ADR-0010). They are negotiated
  per obligor, so they arrive as a `rac_criteria` document uploaded against a
  party and are read at run creation by a governed extraction role. Party
  attribution comes free from the document service, so a guarantor is never
  judged against the borrower's sector parameters. The run snapshots the sheet's
  identity — id, sha256, party, criterion count — where it used to snapshot a
  master version. Policy items and extracted criteria merge into one checklist
  per transaction, which the deviation agent assesses the drafted memo against
  (§ security table, FR-D09).

Every master is **versioned** and governed by **maker-checker**: a maker drafts a
new version, a *different* checker approves it (`maker_checker_violation` on
self-approval), and only an **approved/published** version can be resolved by a
run (`not_published` otherwise). Masters can be exported/imported as a JSON
bundle and bulk-loaded from Excel. Operating levers (below) live as runtime
**settings** merged over `DEFAULT_SETTINGS`.

**Section prompts live in Opik.** For **section prompts** specifically, the Opik
prompt library is the **system-of-record** for the content. On publish the approved
prompt text is written to Opik (a versioned entry keyed by the prompt name) and its
commit reference is stamped on the master version's *provenance* — kept out of the
validated business payload so export/import and schema validation are unaffected.
At generation time the section prompt is read back from Opik by that reference.
master-config still owns governance (maker-checker, version numbers, status, audit)
and retains a content **snapshot**, so the platform stays reproducible and runs
**offline**. Opik engages **automatically only once its path is
provided** (`CAM_OPIK_URL`, ideally a self-hosted in-network endpoint); **until
then the normal master-config database is the store** — no switch to flip. A stray
API key alone does **not** engage Opik, so bank prompt text is never silently sent
to Comet cloud (routing to cloud without a URL takes an explicit
`CAM_OPIK_ENABLED=true`). When Opik is not configured or is unreachable, the
snapshot is read; every call is **fail-open**, so Opik can never block a publish or
a run (`CAM_OPIK_ENABLED=false` is a kill switch). The global standing rules and the agent rules remain in master-config
only. Config: `CAM_OPIK_*` (see §13); status at `GET /api/masters/opik/status`.

---

## 4. Document lifecycle (FR-C\*)

```mermaid
flowchart LR
    UP["Upload / in-chat upload / pull"] --> VAF
    VAF["VAF intake<br/>validate → AV scan (EICAR + optional ICAP) → quarantine"] -->|clean| STORE
    VAF -->|infected| Q["quarantined<br/>(visible reason; never stored/used)"]
    STORE["blob store: binary + text extract<br/>(never in DB, NFR-03)"] --> TAGGING
    TAGGING["auto-tag → doctype<br/>(AI-first via genai /classify,<br/>keyword fallback; confidence gate)"] --> INDEX
    INDEX["optional embedding index<br/>chunk → embed → vector store / Azure Search"]
```

- **VAF (Validate–AV–Fence)**: type/size validation, an AV scan (built-in EICAR
  test-signature check, plus an optional real **ICAP** AV gateway scan when
  `CAM_AV_ICAP_ENABLED` — fail-closed if the scanner is unreachable), and quarantine with a visible
  reason. Quarantined content is never stored or used as grounding.
- **Extraction**: text extract stored in blob storage alongside the binary; the
  DB holds only metadata, hashes and pointers (NFR-03). A PDF is read page by
  page; its pages with no usable text layer are recovered via **OCR** (Azure
  Document Intelligence `prebuilt-read`) page by page when `CAM_OCR_ENABLED`,
  each in its own page's place — fail-open, so an OCR outage leaves those pages
  recorded as not read rather than failing the upload. Every extract records its
  length, sha256, the cuts made at intake and the pages that gave no text
  (ADR-0049).
- **Tagging** (`tagging` svc): AI-first classification via the GenAI gateway's
  `/classify`, with a deterministic keyword fallback and a confidence threshold;
  the tagging *method* (`llm` vs `keyword`) is audited (AC-4).
- **Indexing**: if `rag_mode` is `keyword` or `embedding`, the extract is chunked
  (and, for `embedding`, embedded) into the local store or Azure AI Search, for
  the optional hybrid passage ranking (see §7). No run reads a `keyword` index.
- **Origins**: `upload`, `chat` and `repository` arrive through the routes a
  person uses; `retrieved` only through the retrieval service's service-only
  route (§6b), with the same pipeline, the fetch ceiling as its size limit, and
  the doctype its kind establishes in place of the classifier's guess.

---

## 5. The generation flow (FR-D01…D08)

```mermaid
sequenceDiagram
    participant A as Analyst (SPA)
    participant GW as Gateway
    participant O as Orchestration
    participant M as master-config
    participant D as document
    participant G as genai
    participant U as output

    A->>GW: POST /api/runs {case, template}
    GW->>O: (end-user JWT)
    O->>M: resolve published template + KPI bundle
    O->>D: case docs + required-doc gap check
    O->>O: SNAPSHOT masters, prefs, gaps, bundle,<br/>connector_context (fetched once)
    O-->>A: 202 run {status: queued}
    Note over O: run-level admission queue<br/>(max_concurrent_runs, per-user fairness)
    loop worker pool, per SectionJob (deps-gated)
        O->>D: mapped doc extracts (long ones read in full in parts first, §7)
        O->>G: extract → summarise → materiality → consistency
        G->>G: trace-check (flag untraceable numbers/dates)
        G-->>O: draft + facts + checks + tokens (agent_trace)
    end
    O->>G: memo-wide reconcile (optional)
    O->>U: assemble CAM + data-gap trailer (_gaps)
    O->>O: run.completed → in-app + email notification
    A->>GW: GET /api/runs/{id} (poll) → open memo
```

1. **Resolve** — orchestration pulls the *published* template bundle (ordered
   sections → section prompts → standing rules → doctype versions) plus the
   industry KPI set; unpublished config refuses with `not_published`.
2. **Snapshot** — the run row freezes all master versions, the applied preference
   profile, the gap set against required documents, the full resolved bundle, and
   the **connector context** (fetched once here, see §6). Reproducibility is
   independent of later master edits.
3. **Queue** — one `SectionJob` per section (DB-backed queue, ADR-0004).
   Conditional sections lacking their trigger doctype become `skipped` with a
   reason.
4. **Admit** — the **run-level admission queue** promotes queued runs to
   *running* FIFO while fewer than `max_concurrent_runs` are running, with a
   per-user fairness cap (§9). A section becomes claimable only once its run is
   admitted.
5. **Execute — the four-agent pipeline (ADR-0006)** — asyncio workers claim jobs
   (`FOR UPDATE SKIP LOCKED`) and run, per section, each governed by its own
   prompt-master rules and recorded in `agent_trace`:
   - **Extraction** — source-attributed facts from *only* the section's mapped
     documents, whole or as the passages the section's plan chose (§7), plus
     opted-in connector docs;
   - **Summarisation** — drafts from those facts through the prompt layers
     (house → standing rules → template → section prompt), `{{placeholders}}`,
     the section-scoped `{{industry_kpis}}` block, and preference style
     directives (suppressed for fixed-format sections);
   - **Materiality check** — coverage verdict → bounded revision loop;
   - **Consistency check** — draft vs facts vs other completed sections'
     figures → bounded revision loop. Both checks are sent the draft and the facts,
     not the documents (§7).
6. **Check** — the GenAI gateway's deterministic backstop extracts numeric/date
   tokens from the final draft and flags any not traceable to grounding (FR-D04).
   Section interlinking (FR-D08): a dependent section is grounded on the *output*
   of the sections it depends on (e.g. an exec summary consuming all others); the
   dependency gate guarantees those are terminal first. The graph is one order of
   run, declared per template and validated acyclic on publish: the policy
   assessment's `depends_on` IS the set of sections it is assessed on, and Key
   Risks sits downstream of the assessment so it can argue the basis of risk
   acceptance from what the assessment found (ADR-0013). A graph that cannot be
   satisfied is failed with the unmet dependencies named, rather than leaving the
   run queued forever.
7. **Deliver** — when all sections are terminal, orchestration assembles the CAM
   in the output service with a generated **data-gap trailer** (`_gaps`:
   missing docs, skipped/failed sections, untraceable figures, external context
   consulted), emits `run.completed`, and notifies the creator (in-app + email).

Failures stay section-local: `failed` sections retry individually; `regenerate`
clones a job and lands a new *version* of only that section (FR-D06).

---

## 6. Connectors (external intelligence) — detailed

Connectors bring **client-provided external intelligence** (e.g. negative-news
screening, public web/market context) into grounding, without ever letting the
model call out on its own. Two kinds ship: **`news`** (→ doctype `external_news`)
and **`search`** (→ doctype `external_web`).

### 6.1 Where they sit — a separate, isolated egress plane

A connector is a **third-party host outside the bank's gateway**. So, unlike
every other cross-component call, orchestration calls it **directly** with a
plain HTTP client — *not* through the internal gateway and *not* with an internal
service token. It carries **only** its own `X-Connector-Key` (read from the env
var named by `connector_api_key_env`) plus the correlation id. Handing the
internal service token to a vendor would leak a valid platform credential
(NFR-06); the connector plane is deliberately credential-isolated.

```mermaid
flowchart TB
    subgraph run["create_run (once per run)"]
        G1{"any section has<br/>uses_external_context?"}
        G2{"master toggle<br/>connectors_news_enabled?"}
        G3{"master toggle<br/>connectors_search_enabled?"}
        F["fetch_connector_context(kind)"]
        SNAP["snapshot into<br/>run.resolution.connector_context"]
    end
    EXT["third-party connector host<br/>POST {borrower, industry, max_items}<br/>X-Connector-Key only · short timeout"]
    MOCK["deterministic MOCK item<br/>(enabled but no URL configured)"]
    SEC["opted-in sections read the<br/>snapshot as extra grounding docs"]
    TRAIL["data-gap trailer:<br/>'External intelligence consulted'"]

    G1 -->|yes| G2 & G3
    G2 -->|on| F
    G3 -->|on| F
    F -->|URL set| EXT
    F -->|no URL| MOCK
    EXT --> SNAP
    MOCK --> SNAP
    SNAP --> SEC --> TRAIL
```

### 6.2 Double gating + fetch-once

A connector call happens **only** when both are true:

1. **Per-section opt-in** — at least one template section declares
   `uses_external_context` in its prompt master (business-authored). A pure
   document-only template never triggers a connector call.
2. **Admin master toggle** — `connectors_news_enabled` / `connectors_search_enabled`
   (runtime settings, default **off**).

When both hold, `create_run` fetches each enabled connector **once per run**
(keyed by borrower + industry), and **snapshots** the results into
`run.resolution["connector_context"]`. Workers never call vendors per section —
opted-in sections just read the snapshot. This bounds vendor traffic to one call
per connector per run and keeps the run reproducible.

### 6.3 Fail-open, mock mode, and injection hardening

- **Fail-open (never blocks a run), and never fail-silent (ADR-0027):** any
  error, non-200, timeout (`connector_timeout_seconds`, default 8 s), unreadable
  body or vendor-reported error means THE SEARCH DID NOT RUN, and yields a
  deterministic stand-in document that says so and names the reason. The run
  proceeds on case documents alone either way — a connector outage can never
  fail a memo — but it can no longer silently shrink one. This used to return
  `[]`, which is also what a screen that ran and found nothing adverse returns.
- **A search that DID run** returns its documents, possibly none. Zero hits is a
  real result and a screen that found nothing adverse is a finding, so the
  stand-in must not fire on it either.
- **Nothing configured** — enabled with no endpoint URL, or a vendor provider
  with no API key — is the same case: the stand-in, labelled `NOT-PERFORMED`, so
  the "with connectors" path is demoable and testable offline and is never
  mistaken for a live feed. The label names what happened rather than how the
  item was built, because it is printed in the memo's own trailer.
- **Injection hardening (NFR-09):** connector output is untrusted. Item
  `source`/`date` are stripped of `< > " \r \n` before going into the
  `<document label="...">` fence, item count is capped (`connector_max_items`),
  and the body text is injection-sanitised and wrapped as an inert `<document>`
  data block by the GenAI gateway (same treatment as any document).
- **Transparency (FR-D05):** whatever external intelligence was consulted is
  disclosed in the memo's data-gap trailer, read deterministically from the run
  snapshot (what the worker actually used) — not scraped from model output.

### 6.4 Connector configuration

| Setting | Meaning | Default |
|---|---|---|
| `connectors_news_enabled` / `connectors_search_enabled` | master toggles (admin UI) | off |
| `CAM_CONNECTOR_NEWS_PROVIDER` / `CAM_CONNECTOR_SEARCH_PROVIDER` | which backend answers this kind: `endpoint` \| `serpapi` (ADR-0027) | `endpoint` |
| `CAM_CONNECTOR_NEWS_URL` / `CAM_CONNECTOR_SEARCH_URL` | vendor endpoints (`endpoint` provider); empty → the disclosing stand-in | "" |
| `CAM_CONNECTOR_API_KEY_ENV` | name of the env var holding the endpoint key (value never on Settings) | `CAM_CONNECTOR_API_KEY` |
| `CAM_CONNECTOR_SERPAPI_KEY_ENV` | name of the env var holding the SerpAPI key (value never on Settings) | `SERPAPI_API_KEY` |
| `CAM_CONNECTOR_SERPAPI_URL` / `_ENGINE` | vendor endpoint and engine | `https://serpapi.com/search`, `google` |
| `CAM_CONNECTOR_SERPAPI_COUNTRY` / `_LANGUAGE` | SerpAPI `gl`/`hl`; empty → vendor default | "" |
| `CAM_CONNECTOR_TIMEOUT_SECONDS` | per-call timeout | 8 |
| `CAM_CONNECTOR_MAX_ITEMS` | items kept per connector | 5 |
| `CAM_CONNECTOR_MAX_QUERIES_PER_RUN` | ceiling on DISTINCT queries per run (0 = no cap); a refused query is disclosed, not dropped | 0 |

**Not a connector toggle: `internet_documents_enabled`.** The Settings tab's
"Documents from the internet" switch (ADR-0042, §6b) governs public-document
retrieval: every request the retrieval service sends, and keeping and filing what it
fetches. It is independent of the two toggles above in both directions. Orchestration
never reads it, so the connectors run with it off; and switching a connector on fetches
no document. Both connectors and retrieval's market lookup read the same
`CAM_CONNECTOR_SERPAPI_*` settings, and the documents switch keys off none of them.

The `endpoint` contract is a simple `POST {borrower, industry, max_items[, query,
recency_days]}` → `{items: [{title, source, date, text|summary}]}`; adapting a
specific vendor is a matter of pointing the URL at a thin adapter that speaks
this shape. `query` and `recency_days` are sent only where the section declared
them (ADR-0025), so an existing adapter is untouched.

`serpapi` needs no adapter: the section's declared query goes to the vendor with
an exact date window from its `recency_days`, and both `news_results` and
`organic_results` are read.

**A search that did not happen is disclosed, not dropped** (ADR-0027). Nothing
configured, a refused request, an outage, an unreadable body, a vendor-reported
error: each yields a stand-in document naming the reason, so the memo's Data Gaps
trailer says the screen is outstanding. Only a search that RAN returns its
documents — including none, which is a real finding. The fetch is still
fail-open: it never raises and never blocks a run.

---

## 6b. Public-document retrieval (ADR-0039)

The eleventh process, `retrieval` on :8110 (gateway prefix `/api/retrieval`).
An analyst names one entity on a case. The service returns its published annual
report, audited financials and whatever else it publishes, filed into that case,
**only from sources that permit automated access**. Every other document is
handed to an analyst, together with the reason and the links found. It is
unrelated to §7's passage ranking: §7's index setting took the `retrieval_` prefix first.

```mermaid
flowchart TB
    IN["POST /lookups — one entity<br/>(name · LEI? · country? · reg no? · stock code? · kinds)"]
    SW{"master switch<br/>internet_documents_enabled?<br/>(ADR-0042)"}
    REF["refused: 409 off · 503 unreadable<br/>nothing written, nothing sent"]
    G0{"country gate<br/>cleared? group?"}
    REG{"link register hit?"}
    ID["identify — GLEIF"]
    FEED["official feed<br/>SEC · Companies House · EDINET · OpenDART"]
    ML["market lookup — SerpApi<br/>links only, never visited"]
    GATE{"prove the entity<br/>+ the four checks"}
    DL["download → AV scan → confirm<br/>year · full document · entity"]
    FILE["file via document svc<br/>origin=retrieved · receipt"]
    FB["analyst fallback<br/>+ review item for the site"]

    IN --> SW
    SW -->|"off / unreadable"| REF
    SW -->|on| G0
    G0 -->|"not cleared / on hold /<br/>unclassified / unknown"| FB
    G0 -->|ok, or country not given| REG
    REG -->|"hit: saved verdict,<br/>robots re-read"| DL
    REG -->|miss| ID --> G0b{"gate on GLEIF's<br/>country"}
    G0b -->|refused| FB
    G0b -->|feed group| FEED
    G0b -->|company-site group| ML --> GATE
    FEED -->|"kinds it carries"| DL
    FEED -. "kinds it does not carry" .-> ML
    GATE -->|all pass| DL
    GATE -->|"any fail or unknown"| FB
    DL -->|confirmed| FILE
    DL -->|not confirmed| FB
```

**One admin switch comes first (ADR-0042).** `internet_documents_enabled`, a
master setting a business admin turns on under Masters > Settings, ships off on a new
installation and on an upgrade. While it is off, or cannot be read (read as off), the
service fetches, stores and serves nothing:

- both lookup routes refuse before anything is written (`409 internet_documents_off`,
  or `503 upstream_unavailable` when it cannot be read);
- a lookup already running asks it before every request it sends (`_Guarded.get`,
  before the fetcher, and again before every redirect hop) and before anything is stored
  or filed, and stops with the reason `internet_documents_off`: no analyst fallback, no
  review item, no barrier record, a receipt (`refused`) for every request it did send. A
  halt raised inside a hop's screen is raised again as the switch's, never a refused URL.
  Each row it stops, each receipt's check and the lookup itself say which read stopped it,
  `"off"` or `"unreadable"` (`switch`, `state`, `stopped_by_switch`);
- the industry library keeps what it holds but files, opens, approves and rejects
  none of it, and its list does not run the validity rule;
- the document service refuses `POST /documents/retrieved` on its own reading.

The switch is read from master-config's own route
(`GET /api/masters/settings/internet-documents`, the stored row alone) with a 3-second
timeout, one read answering for 10 seconds, so switching it off reaches a running
lookup within about ten seconds (plus the host's pacing wait, which follows the question;
ADR-0042 gives the whole bound). The case page reads `GET /api/retrieval/status` once for
both cards, on load and on either banner's "Check again", and the library tab its list's
`internet_documents`. A settings save holds the settings table from its revision check to
its commit, so two saves from one revision cannot both pass; on SQLite one kept waiting past
the five-second busy timeout is refused `409 settings_busy`, and each flip of the switch is
audited with the settings revisions it was made between.
Case copies already filed, an analyst's own uploads, the records (receipts, register,
queue) and startup are untouched; so are the memo connectors (§6.4).

**One fetcher is the boundary.** Every request to anything outside the platform
goes through `PoliteFetcher`. It sends GET only, keeps and sends no cookies, uses
an honest User-Agent that names the operator (a browser string is refused when it
is built, and with `CAM_RETRIEVAL_CONTACT` unset nothing is sent at all, as with the
switch off), adds no
header but Accept and Authorization, and refuses internal and non-web targets on
every redirect hop. The engine also hands it a screen for every fetch from a
site, asked about each hop before it is sent: a redirect onto an exchange, into a
path robots.txt shuts, or onto a host that is not the site's own is refused as if
it had been linked directly. The first login, human check, block or rate limit bars that
host for the rest of the lookup, with no second attempt. A captcha widget counts as a
barrier according to what was asked for: on a long page read as a page it guards a form,
and in answer to a request for a document or for robots.txt it is the gate. The barrier
also outlives the lookup. It is recorded, and later lookups send the site nothing until
a reviewer decides its review item, and send a feed, GLEIF or the search vendor nothing
until a cool-down ends. On shared hosting the site is the tenant, not the platform. A
static test fails the build if any other module in the package opens a client. The engine builds the
fetcher on first use, so a lookup whose stated country the gate refuses never
builds one. It raises a barrier rather than returning it, so no loop can send one
more request after a site has said no.

**The four checks** run in this order: robots.txt for the page, then the page,
then the proof test (the exact legal name and an identifier on the page), then
the terms. The order means a site that refuses machines is asked as little as
possible. Every check answers pass, fail or unknown, and unknown is a fail. The
terms are read deterministically first. The genai `read-terms` rung may lift only
a SOFT "unclear" (a language or phrasing the reader could not place) to
"permitted", at confidence ≥ 0.8. It may never lift a prohibition or a reading the
specification names as a fail, such as "personal use only".

**Human decisions are data.** The countries table is seeded from the
specification's §7 once and never overwritten. A country is cleared only by
`PATCH /countries/{iso2}` with a sign-off reference, and none is cleared by
default. Flagged sites go to a review queue. A reviewer's verdict is kept in the
link register and reused for every later entity on that site. It settles an
unclear reading of the terms the reviewer read, matched by hash, and may widen the
own-site check to a CDN. It never covers terms that forbid robots (the queue refuses
`allowed` there), and never robots.txt or a barrier, which are re-read on every visit.
Terms that later permit robots close their own "terms forbid" items.

**What arrives is evidence.** A confirmed document is filed through the document
service's internal route (`POST /api/cases/{id}/documents/retrieved`, which is
service-only and refused for a person at the gateway). It goes through the full
VAF pipeline with `origin: retrieved` and is typed by its kind. One **permission
receipt** is written per download, filed or not, with an `outcome` saying which.
It records robots.txt as read that day, the terms as last read with the date of
that reading (`terms_read_at`), the source and final URL, the original's and the
filed bytes' SHA-256, the four checks and the clearance. HTML or XML filings are filed as a `.txt` rendering
with the original's hash. Unlike connector material (§6), these are case
documents, and figures in them can be cited (ADR-0026, as amended by ADR-0039).

**Egress.** This is the one service whose job is outbound traffic. Companies'
own sites are arbitrary hosts, so its egress is general outbound HTTPS through
the bank's proxy, given to this container alone, with private ranges kept closed
by the network. The fetcher resolves each name just before sending and refuses a
non-public answer, which narrows DNS rebinding but cannot close it (the connection
resolves again), so the network's egress policy is the real control. The fixed hosts and the key env-var names are listed
in the README.

**Lookups run on a thread of their own** (202, then poll). A lookup can take
minutes at one request a second per host, or a full EDINET day-walk. A lookup
still `running` at startup is marked failed, because its thread no longer exists.

**Industry reports (ADR-0040).** The same service also fetches reports about a
case's industry, found by open web search, into a **shared library**. The industry
run is a subclass of the entity run, so the fetcher, the site screen, robots.txt,
the terms reading and the barrier memory are the same code, and so is the master
switch, which the route reads before anything below. The order is:

1. the country gate, on one of the case's countries of exposure (or, for a
   "global" lookup, the first of them);
2. the library, whose active entries covering that country are planned, to be filed
   with no request, once staleness is brought up to date by the document validity
   master's `industry_report` rule (ADR-0041, read once per lookup with no session
   open; the age setting only where none is published, and, when the master cannot be
   read, its rule row cannot be parsed or its body is no list of rows or holds a row that
   is no rule, the setting's age limit on what is filed, with nothing marked). An active
   entry the library will not file (one predicate, `will_not_file`: bytes a wall recorded,
   bytes withdrawn under another entry, or bytes a reviewer rejected for another industry
   with no approval of its own) is neither planned nor counted toward the minimum, and is
   no later edition of a report the search finds, an approval or a revival. A stale entry a longer rule makes valid is revived only on evidence
   of a free release, and held otherwise; what the rule changes, the editions a revival
   supersedes included, is logged and audited as a configuration action
   (`settings.retrieval_library_validity_applied`);
3. the search (SerpApi, links only), only below `CAM_RETRIEVAL_INDUSTRY_MIN_REPORTS`
   or on a refresh. It stops early only when every report found came through a page
   that names it; otherwise every query runs, its pages read for a wall only;
4. per candidate, the four checks for a publisher's own site: never a re-upload
   host, and never a paid report. A paywall is the skip reason `paywalled`, kept in the
   library's own memory (`industry_paywalls`), never as a barrier record; it covers the
   reports its page sells, by any of the title stems a report is known by, and a
   landing page whose wording sells is followed to no file it links;
5. confirmation: about the industry (its own name, or one word of it on the title
   line, read from the cover's title block, never a date line, a sentence or a
   publisher's name), recent (the year it was published, at or after the validity
   rule's floor) and a full report, then its
   scope (the countries and regions its title line names, else those its opening names
   twice);
6. the landing check: a report no page in front of it named is searched for by its
   own page (`site:<domain> "<phrase>"`, once per distinct title phrase and at most
   three times, up to five of its domain's pages read per search), for a wall, a doubt,
   and a clean page that links its exact file;
7. evaluate, then decide: once every candidate is decided and checked, entries a
   paywall met on this lookup covers are withdrawn, and each report gets one outcome on
   the **outcome lattice**. A clear wall refuses it. A doubt short of a wall, or no
   positive evidence at all, holds it for a reviewer as a `held` library entry filed
   into no case. It is filed only on positive evidence that its publisher releases it
   free: a clean page of the publisher's that links the exact file at its own host and
   path, a directory page of its address included and a server's automatic listing
   never (E1), or the file's own release under a named open licence (E2). Ambiguity
   holds: an amount, a marker or a listing the reader cannot place is held, never filed
   past and never refused. An amount is clean only counted in a market's units, or as a
   zero in a shop's basket, cart or total, and no market verb makes one clean; a stamp's
   words that miss its label form are a licence conflict, held. A reading that matches
   on loose wording only holds: it never refuses, walls or withdraws, which is kept for
   the strict forms (a clear wall, a strict stamp, members narrowed by a subscription's
   own words, a sale under a price label). A wall met on this lookup withdraws a stale or superseded entry
   too, and a doubt holds a stale one, a download refused once its bytes were read (too
   old, off topic, out of scope) included, so a longer validity rule cannot revive what
   the lookup met. A download refused under any lookup's wall withdraws every entry of
   its bytes, in every industry, and bytes any wall recorded are refused for good,
   however old the record, so none of them is filed from the library. Then the planned
   entries are filed. The lookup's completion event names every entry it withdrew,
   held, superseded or staled (`withdrawn`, `library_held`, `library_superseded`,
   `library_stale`).

A report is its bytes across the whole library: a reviewer's rejection, a withdrawal or
a hold for a doubt in one industry holds in every industry. A reviewer clears the held
queue in the library: every entry says whether a wall refused its bytes
(`bytes_refused`), `GET /library/{id}/file` serves the held copy (audited; `410` for
a withdrawn paid copy and for any bytes a wall records, "Refused as a paid report" for
every such entry but a withdrawn one), `POST /library/{id}/approve` (refused with a `409` for bytes any wall
records, whatever the record's age, naming the wall and its day when its record has run
out)
makes an entry active (or keeps it superseded beside a later edition, or stale when the
published validity rule, or with none published the age setting, has expired it,
answering `503` while that master cannot be read, its rule row cannot be parsed or its
body is no list of rows or holds a row that is no rule), and
every case of the industry is filed it on its next lookup; retiring a held
entry rejects it and deletes its bytes. At every start the
service reads the library again: an entry whose own bytes read as a licensed copy is
withdrawn and walled, stale and superseded ones included, and one filed without
evidence of a free release is held.

A report's bytes are kept once, sha256-named, under
`<data_dir>/retrieval/library/`. Each case is filed its own copy through the same
service-only route, as doctype `industry_report` with no party (the document
service runs no party inference for that kind, nor for any document typed
`industry_report`, an upload included), labelled with its period, its publisher's
host, its title and its hash. Each case's retention and legal hold govern exactly
what it holds. `industry_report` is not an external type: by the user's decision
its figures can be cited, which amends ADR-0026 for these reports.

---

## 7. Long documents (ADR-0049, D-19)

A memo call never sees a borrower document cut to its first part. Each call has a document
budget, "Document text per model call" (`grounding_budget_chars`, 200,000 characters by
default, a business admin's setting snapshotted on each run).

```mermaid
flowchart LR
    DOCS["a section's documents,<br/>dependency outputs, RAC block"] --> FIT{"all fit<br/>the budget?"}
    FIT -->|yes| WHOLE["sent whole"]
    FIT -->|no| READ["reading pass: each long document<br/>read in full, part by part<br/>(one job per part)"]
    READ --> FACTS["facts with quotes and pages,<br/>page scores per section"]
    FACTS --> PLAN["facts first, then the budget<br/>water-filled over the items"]
    PLAN --> PASS["long documents as passages:<br/>cited pages, page scores, BM25"]
    WHOLE --> CALL["extraction · drafting<br/>one stable, cached prefix"]
    CALL --> CHECKS["checks: the draft and the facts,<br/>no documents"]
    PASS --> CALL
```

- **Whole when it fits.** When a call's items fit the budget, all go whole and nothing else
  happens: no ranking, no index, no reading.
- **The reading pass.** A document longer than its share for a section is read in full before
  that section drafts. Orchestration cuts it into parts of the budget's size (on page or paragraph
  breaks, 2,000 characters of overlap) and queues one **reading job** per part, leased and retried
  like any job. One call to `POST /api/genai/read-part` reads a part for up to five sections at
  the defaults, and takes for each the facts it needs (item, value, unit, period, an exact quote
  of at most 160 characters, and the page where the quote sits) and scores of the part's pages.
  A section with more facts gets follow-up calls of its own. A reading call sends the part first,
  in its fence, then the list of sections, so every call on one part sends the same bytes through
  the end of the part, and a part's calls run back to back. Sections that need the document wait
  for its reading; a later run of the same case reuses a reading when nothing it depends on has
  changed (A7), and says which parts came from which run.
- **Passages.** The section then gets those facts first, and the rest of its budget water-filled
  over its items. A long document is sent as passages chosen from its whole length: first the
  pages its facts cite, then the pages the reading scored, then the rest by a built-in BM25 ranking
  over the document's own pages, computed on the fly with no index. The query is the section's
  subject (title, metric names, prompt content words), never its instruction wording. Ties go in
  spread order, so the opening pages never win one.
- **The hybrid ranking (optional).** With `rag_mode: embedding` and an OpenAI-compatible or Azure
  embedding model set up, the document service chunks, embeds and indexes each upload, and an
  indexed document's BM25 and embedding rankings are merged by reciprocal rank fusion (k = 60).
  The index only picks which pages of a long document are sent in full. With the ranking off,
  nothing is indexed. The mock embedder never ranks (A5). Embedding egress is still
  centralised at `/api/genai/embed`, and the index backend (`CAM_RETRIEVAL_BACKEND`: `local` or
  `azure_search`) is behind the same `/api/documents/retrieve` contract.
- **No fallback to a slice.** A retrieval outage, an unindexed document or a provider error never
  sends a document's first part. A prompt the provider rejects as too long (`413
  prompt_too_long`), or reads only in part (`413 prompt_truncated`), halves the section's budget
  (at most three times) or splits the reading part. When the knowledge block (§7b) is more than
  half of a prompt still refused at its smallest size, no split can help: the reading stops and
  the section's error names the guides and their size for an admin to shorten. A page, part or
  file that still cannot be read is named, with its reason, in the section's sources, the run
  trace, the memo's Sources appendix and gap trailer, and the run page's long-documents panel,
  which says "read in full" only when every part was read with no gap.
- **One stable prefix (A6).** A section's extraction and drafting calls start with the knowledge
  block (§7b), one fixed task line and the section's documents block, in a fixed order, before
  anything that differs by call type, so a provider can serve them from its cache; Anthropic gets
  a cache marker on each. The checks are sent no documents: they work from the draft and the
  facts, laid out as before D-19, and share only the knowledge block. A reading call marks its
  part for the cache only when a later call will read it (another group's call on the same part,
  or a smaller piece of a part refused as too long) or when an earlier call on it sent the mark
  and was not refused. A part that one group reads, even with a follow-up or a retry, is never
  written: a write costs 1.25 times the input, and no later call would read it. The run records
  the cache-read and cache-write tokens and shows the share of input served from the cache.
- **Intake (L8).** Word tables stay in place; spreadsheets keep every row up to
  `CAM_XLSX_MAX_ROWS_PER_SHEET` (50,000), read one row at a time and no further than the cap and
  one row more, and a cut sheet ends with a note of the rows not kept and, when the file states
  it, the sheet's size; PDF pages are read one by one, and scanned pages go to
  OCR page by page when OCR is on. Every extract records its length, hash, cuts and empty pages.
  The intake cap (`CAM_MAX_EXTRACT_CHARS`, 5,000,000) is the one leading cut left on a borrower
  document, and it is disclosed wherever the document is used.
- **What may read the start.** Classification and party inference read a document's first 6,000
  characters: they name a document, they do not write the memo.

---

## 7b. The sector knowledge base (ADR-0048)

The bank's own guidance on how its memos are written: one running guide per sector, plus one
general guide (D-14). It is a package of the document service (`services/document/knowledge/`,
gateway prefix `/api/knowledge`), which already holds intake and every party name. Its routes are
in [contracts.md](contracts.md) §3.

```mermaid
flowchart LR
    IN["business admin<br/>uploads a file, or names a finalised memo"]
    MEM["text read in memory<br/>never stored"]
    NOTES["genai knowledge-notes<br/>generic notes per section, screened"]
    FIN["memo finalised, or an admin names one<br/>what analysts changed in the first draft"]
    EDITS["genai knowledge-edit-notes<br/>general lessons, screened"]
    MERGE["genai knowledge-merge<br/>into the guide, screened again"]
    REV["admin review<br/>before and after"]
    VER["new guide version<br/>every version kept"]
    RUN["POST /api/runs<br/>block read once, frozen on the run"]
    CALLS["every model call of the memo<br/>block first, so it can be cached"]
    IN --> MEM --> NOTES --> MERGE --> REV -->|accept| VER --> RUN --> CALLS
    FIN --> EDITS --> MERGE
```

- **Writing a guide.** A business admin, alone (D-12), uploads a past proposal, a sector study or
  a note, or names a finalised memo. The file is read in memory and never written anywhere. The
  model writes generic notes per section of the memo template, in its own words, and merges them
  into the sector's guide one section per call. A pure screen takes out the names, identifiers
  and amounts it can recognise in everything the model wrote (ADR-0048 §9 lists what it cannot),
  and the admin reads the proposal before accepting it. The screen is a backstop, not a complete
  list (D-17): its words cover the bank's markets (`market_words.py`, joined by
  `common_words.py`), and a name that stays once is left to the admin's review. An admin's edit
  is screened in the sections it changed, and the answer names any other section that still
  holds a name the admin listed. The notes and the proposal are cleared once the upload is
  accepted or discarded, and the file, its text, its filename and the names an admin listed are
  never stored (D-13).
- **Learning from analysts' edits** (D-18). When a memo is finalised, the output service sends
  its id, best effort and on a thread, to the knowledge base, which reads what analysts changed
  in the model's first draft from a route for service tokens only. A pure module
  (`knowledge/edits.py`) cuts the changes down to one model call, and only a memo whose changes
  pass `CAM_KNOWLEDGE_EDITS_MIN_WORDS` (40 words) makes a suggestion, at most one per memo. The
  model writes general lessons from them, and the existing screen, merge and admin review do the
  rest. An admin can also read an earlier memo's edits from the Uploads tab. The edits are never
  kept, and `CAM_KNOWLEDGE_EDITS_AUTO=false` turns the offer at finalise off.
- **Using it.** When a run is created, orchestration reads the block of the memo's guides once
  (the general guide, then each of the memo's sectors) and freezes it on the run. Every model
  call for that memo, the chat included, starts with the same bytes, so the provider can cache
  them: Anthropic gets a `cache_control` marker on the block, and OpenAI-compatible endpoints
  may cache a repeated start of a prompt on their own. There is no size cap (D-15). A block that
  cannot be read never stops a run: the memo is drafted without it and its trailer says so. The
  trailer and the run record name the guides only once a section's calls were sent them.
- **Guidance, never evidence.** A preamble tells the model the block is guidance, not evidence
  about the borrower. With a block present, the extractor keeps a fact only when its quote is in
  one of the documents, a figure found only in the block is flagged as untraceable, and the block
  is never cited or listed as a source.

---

## 7c. The portfolio peer comparison (ADR-0050, D-20)

Each obligor's Financial Analysis block can end with its latest audited figures beside named
borrowers from the bank's own signed memos. Three services take part, and the switch
(`peer_benchmark_enabled`, on by default) decides only the last two steps.

```mermaid
flowchart LR
    SIGN["a memo is signed"] --> READ["output: read its Financial Analysis<br/>one row per obligor (thread)"]
    READ --> STORE[("peer_figures<br/>peer_captures")]
    RUN["orchestration: a run is created"] -->|"POST /api/cams/peer-candidates"| STORE
    RUN --> FROZEN["resolution.peers<br/>frozen per obligor"]
    FROZEN --> WORKER["worker: after the section's checks<br/>table + one commentary call"]
    WORKER --> MEMO["the block, as drafted,<br/>then its comparison"]
```

- **Reading.** At sign-off, on a thread, and for older memos before each request for peers (25
  at a time): the right-most plainly audited column of each obligor's table headed by a currency
  and unit, by row label, with the month its year ends (from the memo or the facts behind it),
  its currency, and the party's customer identifier. A memo is read once; two reads at once leave
  one record.
- **Choosing.** Once, at run creation: this case's memos and parties out (by customer identifier
  where both carry one, else by name), each borrower's latest signed memo, its audited year ending
  within 24 months; the industry with at least 3, else the sector as master-config maps it now,
  else none. Frozen on the run, like the knowledge block.
- **Writing.** The platform's table (up to 8 peers nearest in revenue, medians where 3 have the
  figure) and one genai call for the commentary, kept only when genai traces every figure in it
  to the table and every comparison it makes is true of the table; else the platform's sentences.
- **Kept apart.** The structure check, the memo-level reconcile and the figure checks at accept
  and sign-off read the section without its comparison; the run's agent count leaves out the step
  that calls no model. The comparison is held instead to the one the platform wrote: a figure
  changed by hand in it, or a comparison its obligor's table has moved away from, is shown before
  signing and written into the annexure.

---

## 8. LLM providers & the GenAI gateway (ADR-0005)

The GenAI gateway is the **only** component that talks to a model, and it accepts
**service identities only** (the API gateway also blocks end-user tokens at the
edge, NFR-10). It owns:

- **Prompt assembly** — the layered prompt (house → standing rules → template →
  section prompt), placeholder + `{{industry_kpis}}` substitution, and wrapping
  all grounding (documents, their chosen passages, connector items) in inert
  `<document>` data blocks.
- **Provider abstraction** — `mock` (deterministic, offline, honest with the
  trace-check), `anthropic`, `openai` (any OpenAI-compatible endpoint: vLLM,
  LiteLLM, Ollama, bank gateway), and `azure` (Azure OpenAI, incl. reasoning
  models). Provider + model + endpoint are admin-editable at runtime
  (`/api/masters/llm-config` → `/api/genai/reload`); **the API key is only ever
  referenced by env-var name**, never stored or returned.
- **Task endpoints** — `generate`, `extract`, `materiality`, `consistency`,
  `reconcile`, `classify`, `embed`, `edit` — each returning token counts that
  roll up into per-agent, per-section usage (FR observability).
- **The trace-check backstop** — deterministic numeric/date traceability flags
  that no prompt can disable.
- **The evidence boundary (ADR-0026)** — `extract` DROPS grounding documents
  whose doctype is external (`external_*`, what the news and search connectors
  return) before calling the fact extractor, and reports how many it withheld.
  Those facts are the only thing a printed figure can be traced to, so this is
  what keeps a number in a news snippet from becoming a `quoted` citation
  indistinguishable from one traced to the audited accounts. `generate` keeps
  them — prose may quote a sector outlook, and the backstop needs the same text
  or it flags a figure genuinely present in a snippet as invented — and instead
  partitions its grounding numbers by doctype so a figure resting on external
  material alone is disclosed as such. Withheld at the ROUTE, so every caller
  gets the guarantee, and deterministically rather than by asking a model to
  report its own sources.

---

## 9. Run-level queue & concurrency (FR-D07)

Two independent levers, both admin-tunable at runtime:

- **Section concurrency** (`worker_concurrency`, 1 to 64, then held to `CAM_WORKER_POOL_SIZE`; a clamp is recorded as
  `settings.limit_clamped`, ADR-0046)
  — how many sections draft in parallel within the running set.
- **Run concurrency** (`max_concurrent_runs`, default 4, 1 to 64) — the run-level
  admission queue. A burst of `POST /api/runs` is **all accepted and queued**
  (never 429'd); the worker admits queued runs FIFO while fewer than the cap are
  running, with a **per-user fairness cap** (`CAM_MAX_ACTIVE_RUNS_PER_USER`) so
  one user's burst can't take every slot. As running runs finish, queued ones
  start automatically.

Claims are serialised in-process by a lock and, across processes on PostgreSQL,
by `SELECT … FOR UPDATE SKIP LOCKED` (ADR-0004), so workers never double-process.
A running job renews its lease from a heartbeat thread (ADR-0044). The reaper queues a job
again only when its heartbeat is older than the lease, through a conditional update that a
live beat or a newer claim defeats, and a worker writes its results only while its own claim
stands, so a job is never written twice. Every model call a job makes goes through genai's
one retry point under one deadline (ADR-0043), and a run's audit record can be checked
against what the run did (`GET /api/runs/{id}/audit-completeness`, ADR-0045).

---

## 10. Human-in-the-loop editing (FR-E\*)

The output service owns the working copy: per-section versions (autosave
coalescing, named versions, diffs, optimistic locking); a conversational panel
whose section-scoped replies always land as **pending suggestions** with a diff —
accepted or rejected explicitly, never auto-applied (FR-E06); and in-chat uploads
that pass the same VAF + auto-tag pipeline before becoming grounding (FR-E05).
Finalisation is blocked while any suggestion is pending; exports (DOCX/PDF) carry
an "AI-ASSISTED DRAFT" watermark until final (FR-E08).

---

## 11. Notifications & email

On any terminal run state the creator is told twice, both best-effort and never
gating finalisation:

- **In-app** — a `Notification` row (per-user, `run_complete` / `run_partial` /
  `run_failed`) surfaced by a header bell that polls unread and deep-links to the
  memo (the run, when the row carries no `cam_id` — a hand-off that failed, where
  the run page is where the recovery is).
- **Email** — gated by the `email_notifications` master toggle (shipped on; env
  fallback off = fail-safe when master-config is unreadable). The contact address
  is resolved via a **service-only** auth endpoint; the SMTP send (STARTTLS or
  SSL) runs in a **background thread** so a slow relay never stalls the worker or
  holds the finalize lock. With no SMTP host configured the mailer **logs** the
  message instead of sending, so the feature works with zero config. The SMTP
  password is read from the env var named by `CAM_SMTP_PASSWORD_ENV` at send time
  — never on Settings, never logged (NFR-06).

---

## 12. Security model

| Concern | Mechanism |
|---|---|
| Identity | Password login (dev) and built-in enterprise SSO both issue short-lived HS256 JWTs; enable OIDC (authorization-code + PKCE, JWKS-verified id_token, group→role mapping, JIT provisioning) with `CAM_AUTH_OIDC_ENABLED` and optionally disable password login — no other service changes |
| Authorisation | Single role→capability matrix (`cam/common/rbac.py`) enforced in every service; analysts are own-scoped |
| Model-plane closure (NFR-10) | `/api/genai` accepts `typ=service` tokens only; the gateway also rejects end-user tokens at the edge |
| Service-to-service | Short-lived service tokens minted per call; vault-backed secret in production |
| **Connector isolation** | Third-party connectors are called out-of-gateway with **only** their `X-Connector-Key`; the internal service token is never exposed to a vendor (§6.1) |
| **Public-document fetching** | One fetcher for every outbound request of the retrieval service: GET only, no cookies, honest User-Agent, no second attempt after a barrier, internal targets refused on every hop; a static test fails the build if another module opens a client. No platform token ever leaves; a feed's key travels only to its own host and is dropped on a cross-host redirect. A document filed as `retrieved` can only be filed by the service identity (§6b, ADR-0039) |
| Secrets (NFR-06) | Env/vault only; API keys / SMTP password referenced by env-var **name**, never stored on Settings, never in responses or logs |
| Log redaction (NFR-06/08) | Every log line is scrubbed of secrets/PII (bearer tokens, JWTs, emails, PAN/Aadhaar, card/account/phone-length digit runs) via a redacting formatter on the `cam` logger + a filter on uvicorn's; structural ids (UUIDs, hashes, short numbers) are kept for debuggability. On by default (`CAM_LOG_REDACTION_ENABLED`); logs only — never responses/exports/CAM content |
| Prompt injection (NFR-09) | All grounding (documents, their chosen passages, connector items) sanitised and wrapped in inert `<document>` blocks; standing rules mark documents as data; connector labels stripped of fence-breaking chars |
| Policy/RAC deviations (FR-D09) | ONE assessment per run feeds both policy surfaces — the format's Policy Exception table and the non-editable `_deviations` annexure — so the memo cannot contradict itself (ADR-0011). The two halves keep separate vocabularies (ADR-0012): credit-policy CONTROLS from the `policies` master are compliant/deviation/not_assessable, and a control that cannot be assessed is a gap; TM-RAC PARAMETERS from the party's uploaded sheet are outside/within/not_positioned, where a departure is an exception for the committee to accept on stated grounds and being unpositioned is a disclosure. An unrecognised outcome falls to the inconclusive end, never the favourable one. The assessment's evidence is the policy section's DECLARED `depends_on` rather than whatever had finished, and Key Risks is drafted after it so the exceptions found become the basis-of-risk-acceptance argument (ADR-0013). Snapshotted with each policy version and each sheet's document identity. Note the control trade: uploading a sheet needs `docs:manage`, which the memo's author has, where authoring a master needed `masters:approve` |
| Malware | VAF: validate → AV scan (built-in EICAR + optional ICAP gateway) → quarantine with visible reason; quarantined content never stored or used |
| Encryption at rest (NFR-08) | TLS in transit + encrypted volumes; optional app-layer encryption of binaries + text extracts (Fernet; key by env-var name, MultiFernet rotation) at the storage chokepoint, so plaintext never reaches disk/blob. Backward-compatible and off by default (`CAM_ENCRYPTION_AT_REST_ENABLED`) |
| Data retention (NFR-08) | Optional per-service purge: document, orchestration and output each sweep their own case-scoped data past `CAM_RETENTION_DAYS` (no cross-DB cascade — each store is authoritative for its own purge). The audit trail is never swept (append-only, regulatory). Two-switch safety: `CAM_RETENTION_ENABLED` + `CAM_RETENTION_DRY_RUN` (default dry-run); every sweep is itself audited |
| Tamper evidence | Audit events hash-chained `sha256(prev + canonical(event))` with a `verify-chain` endpoint |

---

## 13. Persistence, config & observability

- **Persistence (ADR-0004).** SQLite per service in dev; PostgreSQL in
  containers/production (shared DB in compose, per-service schemas in the bank
  target). Table ownership is strictly per service. Binaries + extracts live in
  blob storage (local dirs or Azure Blob via `CAM_BLOB_BACKEND`), never the DB.
- **Configuration.** Two layers: **env** (`CAM_*`, secrets, deployment shape) and
  **runtime master settings** (operating levers, admin UI, no restart). Settings
  are read `{**DEFAULT_SETTINGS, **stored}` so new levers have safe defaults.
  `internet_documents_enabled` (ADR-0042) ships off, and so an upgrade, which has no
  stored row for it, is off too. It is the one setting that stops a whole service's
  outbound traffic, and the retrieval and document services read it from its own route.
- **Observability (NFR-11).** The gateway mints `X-Correlation-ID`; every service
  adopts it (contextvar + middleware), forwards it on outbound calls (including
  to connectors), stamps it on audit events, and the run stores it — one id spans
  upload → generation → edit → export. Gateway access logs carry method, path,
  status, latency, principal, correlation id.

---

## 14. Deployment

- **Local (one click).** Windows: double-click `start-windows.bat`; Linux/macOS:
  `./start-linux.sh` → venv + UI build + seed + all services + browser at
  `http://localhost:8080` (the gateway serves the built SPA — single origin). Under
  the hood: `scripts/launch.py` → `scripts/run_stack.py` (11 uvicorn processes,
  SQLite, local blobs, mock LLM — zero external deps).
- **Single-host service.** Linux: a `systemd` unit (`deploy/systemd/`); Windows: a
  boot Scheduled Task (`deploy/windows/`). Both supervise `run_stack.py`. See
  [DEPLOYMENT.md](DEPLOYMENT.md).
- **Containerised.** `docker compose up --build` — PostgreSQL 16 + one image per
  service (`SERVICE_MODULE`), gateway on :8080. Orchestration scales horizontally
  (queue claims safe under `FOR UPDATE SKIP LOCKED`).
- **Cloud / Azure.** Azure OpenAI (chat + embeddings + reasoning), Azure AI Search
  (retrieval), Azure Blob (storage) — each selected by env, no code change.
- **Bank target.** Services behind the real APIM; bank IdP; enterprise document
  repository behind the storage adapter; approved model endpoint in the GenAI
  gateway; real SMTP relay; RTO/RPO + sizing per bank NFR standards.

---

## 15. What v1 defers

Rich-text WYSIWYG (markdown editor shipped), one-pager export, a per-user cost
UI (API exists), and a formal MRM workflow (sampling endpoint + versioned
artifacts exist). (OCR for scanned PDFs is now shipped behind `CAM_OCR_ENABLED`.) Also noted
for hardening: a cross-process finalize guard for the multi-process PostgreSQL
mode (the default in-process deployment is already serialised). Full list with
pointers in [traceability.md](traceability.md).
