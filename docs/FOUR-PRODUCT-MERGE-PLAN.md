# Four-product merge plan: one audit trail, one OCR/LLM boundary, one front end

The owner decided three things on 2026-12-02 (`ALIGNMENT-DECISIONS.md`, "Decided (owner, 2026-12-02)"):

1. The other products' audit events land in Helix's append-only trail, each keeping its own attribution.
2. The four products share one OCR/LLM provider boundary.
3. The four React front ends merge into Helix's one SPA.

This page scopes each one against what exists today, then names the order, the safety rules and the open questions.
Nothing on this page is built yet.

## 0. What exists today

**Module backends are in this repository and editable here.**
- `modules/finextract`, `modules/ai-cam` and `modules/autoscoring` are tracked copies. Each `PROVENANCE.md` says the
  copy "is part of the CPS product and evolves here".
- `scripts/run-all.sh` starts them through `modules/<m>/cps-run.sh`, and docker-compose builds them from source.
- The source repositories are not touched.

**Module front ends were not imported.**
- `modules/ai-cam/PROVENANCE.md` lists the SPA as "Not imported". FinExtract and Auto-scoring brought only their
  backends.
- The three UIs exist only in the source clones next to this repository:

| UI | Source clone | Pinned commit |
|---|---|---|
| FinExtract | `finextract/frontend` | `cc3f4bc` |
| AI CAM | `ai-credit-memo/cam-platform/frontend` | `8befae0` |
| Auto-scoring | `ai-model-scoring/frontend` | `48f5fb2` |

  Each commit is the one that module's PROVENANCE names. A merge copies the UI in; the clone stays untouched.

**Helix shows the modules through its own panels.** These call Helix services, which call the modules server to
server:
- FinExtract — Spreading and FinExtractPanel.
- AI CAM — Commentary.
- Auto-scoring — Risk Lab and PD Calibration Import.

The gateway already proxies `/finextract/**`, `/aicam/**` and `/autoscoring/**`, but no screen calls those routes.

## 1. Audit → one trail by ingress

### Today
- **Helix keeps nine trails, not one.**
  - Each service has its own `audit_events` table (`helix-common` `AuditEvent`), and the Audit Log screen fans out
    across all nine.
  - `actorType` is a string: HUMAN, AI, SYSTEM or EXTERNAL.
  - `occurredAt` is set at insert, so a source's own timestamp cannot be stored.
  - There is no source or origin column, and no write API.
- **Helix records its own side of every module interaction**, for example `FINEXTRACT_BATCH_ADOPTED`,
  `AICAM_MEMO_DRAFTED` and `AUTOSCORING_ANSWERS_RECEIVED`. It never records the module's internal events.
- **The modules record their own events:**

| | Where | What it is | Read API | Push |
|---|---|---|---|---|
| FinExtract | `audit_log` | One row per extraction run (provider, model, tokens, status); actor nullable | `GET /api/v1/audit` (admin) | none |
| AI CAM | `audit_events` | A general trail: actor and roles, dotted actions, a sha256 hash chain | `GET /api/audit/events`, `/verify-chain`, `/export` | fail-open HTTP, no outbox |
| Auto-scoring | `audit_event` | A general trail: actor, action, before / after JSON; plus `llm_call` | `GET /api/audit` (admin), per case | none |

  None of the three records an actor TYPE. AI CAM writes a service actor as `svc:<service>`.

### Design
1. **Where an ingested event lands.** In the trail of the Helix service that owns the module:
   - FinExtract → origination
   - AI CAM → decision
   - Auto-scoring → risk

   The module's events then sit beside Helix's own events for the same act, under the same per-service retention. The
   Audit Log fan-out already shows all nine trails as one list. A separate tenth trail would need its own read path and
   would split one act across two places.
2. **Shape** (helix-common, all nullable; a migration per owning service, numbered above that service's floor):
   - `source_system` — FINEXTRACT, AI_CAM or AUTOSCORING; NULL means a Helix-native event.
   - `source_event_id` — the module's own id.
   - `source_occurred_at` — the module's timestamp. `occurredAt` stays the ingest time.
   - `source_actor` — the module's actor string, verbatim.
   - `source_hash` — AI CAM's chain hash.
   - A unique index on (`source_system`, `source_event_id`).
3. **Path.** Use the canonical connector contract (`Envelope` → `Connector` → `IngestionGuard`), idempotent on
   (`source_system`, `source_event_id`).
   - It is a PULL sweep with a per-source high-water mark, since no module has an outbox and AI CAM's emission is
     fail-open.
   - It runs as `system.<service>` and stamps one `AUDIT_INGESTED` line per batch. Add `FINEXTRACT` and `AI_CAM` to
     `SourceSystem`.
4. **Attribution: the rule that matters.** `actorType` is a fact about what happened on that run, so it is never
   guessed:

   | The source records | `actorType` |
   |---|---|
   | A service actor (`svc:*`, `system`, `config`) | SYSTEM |
   | A model call (a FinExtract run with a provider and model; an Auto-scoring `llm_call`) | AI |
   | A person whose username maps to a CPS identity through the D-A4 identity spine | HUMAN, naming the CPS person |
   | Any other actor | EXTERNAL, with `source_actor` kept verbatim |

   An unmapped username is NOT stamped HUMAN. Until D-A4 maps identities, most module events read EXTERNAL, and that
   is the honest reading.
5. **Integrity.**
   - AI CAM's chain is verified on ingest (`/verify-chain` plus a recomputation over the batch). A break is ingested
     and flagged, never dropped.
   - A count reconciliation per source per day is stamped on the trail.
6. **Screen.** The Audit Log gets a source badge and a source filter. Rows keep their own actor and type.
7. **Tests (`e2e_audit_ingress`):**
   - Ingest twice; the second run adds nothing.
   - A service actor reads SYSTEM, an unmapped username EXTERNAL, a mapped one HUMAN.
   - A tampered AI CAM chain is flagged.
   - The source timestamp survives.
   - The authoritative figures are unchanged.

### Cost and risk
- helix-common changes, so the build needs `clean`, and there are three migrations.
- Reading a module's audit API needs a service credential. FinExtract's and Auto-scoring's readers are admin-only
  today, so the module copies need a SERVICE read scope.

## 2. One OCR / LLM provider boundary

### Today
| | Default | Providers | Configuration |
|---|---|---|---|
| Helix | `none` | openai, anthropic, azure-openai | `config/llm.yml` and the `LLM_CONFIG` master (`GovernedLlmClient`, metered per call in `llm_usage`). It is a client only: Helix serves no LLM endpoint. |
| FinExtract | `stub` | anthropic, bedrock_gateway, openai / openai_compatible (`base_url`), azure_openai | `config.toml [llm]`. OCR: stub, docling, azure DI or paddleocr. |
| AI CAM | `mock` (forced by `cps-run.sh`) | anthropic, openai (`CAM_GENAI_BASE_URL`), azure | Calls go through its genai service on :8106. Embeddings are separate. OCR (Azure DI) is off. |
| Auto-scoring | `fixture` | anthropic, called directly with urllib; openai-compatible (built in U5c, own egress list) | `AUTOSCORING_LLM`. No OCR engine ships. |

**D5 (KNOWN-DEFECTS)** applies to all four. Every advisory-invariant assertion runs with `provider: none`, and no
recorded-provider lane exists.

### Design
1. **The recorded lane comes first** (D5; `docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md`).
   - Add a `recorded` provider to `GovernedLlmClient`: record against a real provider once, then replay the cassettes
     offline.
   - Add a regression lane that re-runs the advisory-invariant suites under it.

   Until that lane is green, pointing four products at one boundary only widens a surface that nothing exercises.

   **Status (2026-12-03): the mechanism is BUILT; the lane is not yet green, so step 2 does not start.**
   - Built: the `recorded` provider in `GovernedLlmClient` (replay from cassettes, a record mode against a real
     provider, fenced and boot-only), `GET /api/governance/llm/effective`, `scripts/_llm_lane.py`, and
     `run_regression.py --lane record|recorded` (probe-and-refuse, ledger liveness against a declared manifest,
     misses fail loudly, provenance first in the report).
   - Proven on Tier A only: `e2e_llm` replays its 22 capabilities with no provider and the invariant and attribution
     hold. The cassettes are mock-sourced, so this proves the mechanism, not real-model behaviour.
   - Left before step 2: the Tier-B lane run, its lane-aware assertions (U3) and a real-provider recording (U4,
     the owner's key). Detail: `docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md`, Status; `docs/KNOWN-DEFECTS.md` D5.
   - For step 2: `llm-service` routes through `GovernedLlmClient`, so the same `recorded` provider and cassette
     format cover the modules' calls with no second mechanism.
2. **The boundary.** A small Helix service, `llm-service`, on a free port outside 8091-8093 and 8101-8110 (8090 is
   free).
   - It serves an OpenAI-compatible `POST /v1/chat/completions` and `POST /v1/embeddings`.
   - It routes every call through `GovernedLlmClient`, so one configuration (`LLM_CONFIG`), one usage ledger per
     calling product and capability, one model allow-list per capability, and one recorded lane cover all four
     products.
   - It is reached service to service, never through the public gateway.
3. **Pointing the modules at it:**
   - FinExtract: `provider = "openai_compatible"`, `base_url` set to llm-service. No code change.
   - AI CAM: `CAM_LLM_PROVIDER=openai`, `CAM_GENAI_BASE_URL` set to llm-service, and the embeddings likewise. No code
     change.
   - Auto-scoring: a small adapter in the module copy, an OpenAI-compatible client in `assessment/llm.py` (built in
     U5c; the container image's value is a follow-up).
4. **OCR.**
   - llm-service also serves `POST /ocr` (raw bytes in, text and layout out), with the engine in one configuration
     (tesseract, Azure DI, …).
   - Helix's own `helix.ocr.provider=http` already posts bytes to a URL.
   - Each module gets an `http` OCR adapter at its plug point (`app/ports/ocr.py`, `document/ocr.py`,
     `documents/ocr.py`).
5. **Unchanged.** Every module output stays advisory, and Helix's adoption gates and snapshots do not change. The
   boundary moves no figure of record.
6. **Tests:**
   - The D5 lane: every advisory-invariant suite under `recorded`.
   - `e2e_llm_boundary`: each module's call reaches llm-service, is metered under its product, and a disallowed model
     is refused.

### Cost and risk
- One new service, with run-all, compose and gateway exclusions.
- One module code change (Auto-scoring).
- Cassette fixtures.
- Model-name drift. The modules name their own defaults, so the allow-list must decide which model serves each
  capability.

## 3. Merge the four front ends

### Today
| | Size | Stack | Auth |
|---|---|---|---|
| Helix | 137 files, ~71k lines | React 18, Vite 5, hash routing from the `screens.ts` registry, plain CSS tokens | X-Actor (mode none) or OIDC PKCE |
| FinExtract | 17 screens, ~28.6k lines | React 18, Vite 5, react-router 6, react-query 5, zustand | own login, token in localStorage |
| AI CAM | 62 pages in 11 areas, ~32.5k lines | React 18, Vite 5, react-router 6, a context, marked + dompurify | own JWT + OIDC callback |
| Auto-scoring | 12 screens, ~8.8k lines | React 18, **Vite 8**, custom path router | session cookie + CSRF |

### Design
1. **Where the code goes.** Each UI comes in as `frontend/src/modules/<product>/`, copied from the pinned commit with
   its provenance recorded.
2. **One identity.** The merged screens use Helix's session (X-Actor / OIDC). The module logins go.
   - The module backends must accept the identity the gateway forwards. Their copies are editable here; this is the
     same identity problem as D-A4.
   - The gateway's existing exclusions stay: `/finextract/api/v1/auth/**` and `/autoscoring/api/cps/**` are 403.
3. **One registry.** Every merged screen is a `screens.ts` entry with roles, so the rail, the All-screens panel,
   nomenclature (`term()`), field policy and `canOpen` cover it.
   - Phase 1 mounts a module's routes inside its screen under a `MemoryRouter`, which keeps its internals.
   - Phase 2 flattens the routes into Helix screens with `focus` params.
4. **One vocabulary.** Every model-drafted output on a merged screen states its provenance from the object's own flag
   (`ProvenanceBadge` / `GovFlow` / `GovSplit`), or "PROVENANCE NOT STATED". `ui-contract-lint --strict` and the
   contract sweep run on the merged files: no raw tables, no raw JSON, no native dialogs, statuses through
   `StatusChip`. Styling moves to Helix's tokens.
5. **No duplicate flows.** Where Helix already owns the act, the merged screen links to Helix's gate rather than
   offering a second one:
   - FinExtract batch adoption → Spreading.
   - AI CAM narrative approval → Commentary.
   - Auto-scoring adoption → Risk Lab.

   The figure of record has one write path.
6. **Order, smallest first:**
   - Auto-scoring (12 screens; first bring it down from Vite 8 to Helix's Vite 5)
   - FinExtract (17 screens; react-query and zustand stay inside its folder)
   - AI CAM (62 pages, the largest)
7. **Tests.**
   - `ui_contract_sweep`, `ui_chains` and `browser_smoke` cover the new screens, and `e2e_frontend_labels` adds needles.
   - One browser chain per product: open → act → adopt in Helix.

### Cost and risk
- This is the largest of the three, about 70k lines of UI to bring under one contract.
- AI CAM alone is several rounds.
- Auth unification touches all three module backends.

## 4. Recommended order

1. **The D5 recorded lane, then the LLM / OCR boundary.** It is the safety-relevant one: it proves that a real-shaped
   model output cannot reach a figure of record, and it is a precondition for consolidating.
2. **Audit ingress.** Self-contained. It needs a SERVICE read scope in two module copies, and its attribution waits on
   D-A4 (unmapped identities read EXTERNAL until then).
3. **Front-end merge**, one product per round: Auto-scoring, then FinExtract, then AI CAM. It needs identity
   unification, which it shares with D-A4.

## 5. Open questions for the owner

- **Retention.** Ingested module events follow the owning service's retention. Should they?
- **AI CAM hash chain.** Should a broken chain also block AI CAM memo import, or only be flagged?
- **Model allow-list.** Which model serves each capability once all four go through one boundary? Today the module
  defaults name their own models.
- **Module screens that duplicate a Helix gate.** Keep them read-only with a link to the Helix gate (the recommendation
  above), or drop them?
