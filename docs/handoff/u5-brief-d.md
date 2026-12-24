# Fast build, week U5, lane d: brief

Read the U5 common brief (`docs/handoff/u5-brief-common.md`) first. Its rules bind this lane, and so do the rules it carries forward from `docs/handoff/u3-brief-common.md` (ground rules, build, migrations, no client names, hot files, verification, handoff). Where this brief and the common brief differ, the common brief wins; record the difference in your handoff §6.

**Lane d: hybrid retrieval.** The policy library (F1), the decision memory's cited questions (F2) and the deal-documents Q&A (E3) rank passages with BM25 behind a coverage gate today. This lane adds a dense ranking from a LOCAL embedding and fuses it with BM25. Every answer still goes through `CitedAnswerCheck`: it cites or it abstains.
- **Where an embedding may come from.** Only from a local source that works air-gapped. There are two:
  - a **bundled, deterministic embedder** (Tier 1). It runs in process, its resource is pinned by sha256 and listed in the AI-BOM, and nothing is downloaded at run time;
  - an **OpenAI-compatible embedding endpoint** on an internal host that is on the LLM egress list (Tier 2). Redirects are never followed.
- **Two keys, both OFF as shipped.**
  - The boot embedder is `helix.retrieval.embedding.provider`, default `none`.
  - The governed `HYBRID_RETRIEVAL/DEFAULT` master is maker-checker and is seeded `enabled:false`, `illustrative:true`.
- **Provider `none` is BM25 only, byte for byte.** It reads no master, loads no resource and adds no key. Case B of item 10 PROVES this against item 1's golden, captured from `<cut>` before any edit.
- **Fusion is governed data.** The method (RRF), `k`, the two weights, the similarity floor and the candidate depth live in the master, never as literals.
- **The abstention rules do not change.** The BM25 coverage gate (`MIN_COVERAGE` 0.5) still decides whether there is anything to answer from. Dense ranking only reorders and adds passages once the gate has opened, and it never opens a closed gate (Decision D1).
- **Synthetic content only.** The suite uploads documents labelled ILLUSTRATIVE / SYNTHETIC that name no real regulator, standard or institution and quote no regulator's text. No policy content is seeded.

**No figure moves.** The rating, pricing, capital, ECL, exposure, routing, decisions, limits and statuses are byte-identical. So are the library's documents and passages and the decision memory's entries. Retrieval decides only which verbatim passages are shown and sent to the existing drafting call.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u5-d-hybrid-retrieval`, cut from `<cut>`.
- **Services:**
  - decision (the engine, the three call sites, the embedders);
  - config (a validator hook and a seeder);
  - helix-common (the new `retrieval/` grammar; needs `clean`).
  - counterparty, origination and the other services get no source edit.
- **Migration block:** decision `V99.8.610`–`V99.8.619`. Only `V99.8.610` is used, and only by Tier 2 item 15, with its PostgreSQL twin.
  - At the cut the decision floor is `V99.8.450` on BOTH lines (`ls decision-service/src/main/resources/db/migration{,-postgres}/`). Re-check both lines before you add it.
- **Config seeder order:** `@Order(59)`, U5 lane d's slot, used by `HybridRetrievalSeeder` (item 3).
- **Suite:** `e2e_hybrid_retrieval` (new).
- **Depends on:** nothing.
- **Handoff:** `docs/handoff/u5-lane-d.md`, with sections 1–9 of the U3 common brief's "Handoff".
- The session prompt gives `<cut>`, the reference green count and the commit trailer. Use those; do not invent them.

## What exists already

All anchors are at `cd91fc72`. Line numbers move; the QUOTED TEXT is the anchor.

**BM25 and the gate** (`decision-service/src/main/java/com/helix/decision/service/PolicyRetrieval.java`, 339 lines):
- Constants: `K1 = 1.2` (`:30`), `B = 0.75` (`:31`), `MIN_COVERAGE = 0.5` (`:33`) and `TOP_K = 5` (`:34`). `STOP` is a `Set.of` used only for `contains` (`:37-44`).
- Tokens:
  - `terms` (`:52`) lower-cases, splits on `[^a-z0-9%]+`, drops stop words and applies `stem` (`:64-70`, a light plural strip);
  - `queryTerms` (`:134`, `:139`) gives the distinct terms in order;
  - `unicodeTerms` (`:148`) handles any script (E3).
- `rank(question, docs, k, tokenizer)` (`:170-210`):
  - it computes BM25 per doc;
  - it keeps a doc only `if (score > 0 && coverage >= MIN_COVERAGE)` (`:204`);
  - it sorts by score descending, then id (`:208`), and returns at most `k` (`:209`);
  - `round` gives 4 dp (`:212`).
- `record Doc(long id, String text)` and `record Hit(long id, double score, double coverage, List<String> matched)`.

**The citation rule** (`CitedAnswerCheck.java`, 73 lines):
- `check(String draft, int passageCount, IntFunction<String> passageText)` (`:35`) returns `Outcome(sentences, failure)` (`:29`).
- It refuses a draft in four cases: it has no sentence; a sentence has no `[Pn]` marker; a marker is outside `1..passageCount`; a figure is not in the cited passages.
- **This lane does not edit it.**

**F1, the policy library** (`PolicyAnswerService.java`, 341 lines):
- A question with a blocking PromptSafety signal ABSTAINS before retrieval (`:107-116`).
- The in-force pool is built at `:118-125`.
- The rank call:
  ```java
  List<PolicyRetrieval.Hit> hits = PolicyRetrieval.rank(q,
          pool.stream().map(p -> new PolicyRetrieval.Doc(p.getId(), (p.getSection() == null ? "" : p.getSection() + " ") + p.getText())).toList(),
          PolicyRetrieval.TOP_K);
  ```
  It is at `:126-128`.
- No hit gives an ABSTAINED answer with no model call (`:137-143`).
- The capability is checked with `governance.isEnabled(AiCapability.POLICY_ANSWER, null)` (`:149`), and `llm.enabled()` (`:153`) decides between DRAFTED and PASSAGES_ONLY.
- `finish` (`:234-280`) saves `PolicyAnswer.result` (`@Column(length = 60000)`, `entity/PolicyAnswer.java:62`) and stamps `audit.advisory(llmDrafted, …, "POLICY_QUESTION_ANSWERED", …)`.
- `retrievalInfo` (`:282-290`) gives `method` ("BM25 (k1 1.2, b 0.75) over published, in-force passages"), `minCoverage`, `topK`, `documentsInForce` and `passagesSearched`. `questionTerms` is added at `:136`.

**F2, decision-memory questions** (`DecisionMemoryAnswerService.java`, 384 lines):
- `TOP_K = 6` (`:43`).
- The SCOPED pool comes from `memory.pool(f, actorHeader)` (`:73`), and blocking signals are checked at `:84-92`.
- Docs are built per passage as `header(e) + " " + p.getLabel() + " " + p.getText()` (`:94-106`).
- `List<PolicyRetrieval.Hit> hits = PolicyRetrieval.rank(q, docs, TOP_K);` is at `:107`.
- The passage views are built at `:108-121`, and an empty result abstains at `:124-130`.
- The capability `DECISION_MEMORY_ANSWER` is checked inside `draftAndCheck` (`:239`).
- `retrievalInfo` is at `:359-368`.
- `analyticsNarrative` (`:159-213`) is drafted from counts, not retrieval, and is OUT of scope.

**E3, deal documents** (`DealDocumentQaService.java`, 363 lines):
- `TOP_K = 6` (`:57`), and `record Passage` has `searchText()` = the original plus its latest un-rejected translation.
- The strict corpus read is at `:122-124`. A quarantined or textless document is listed as not searched.
- The retrieval map is built at `:159-166`.
- The rank call:
  ```java
  List<PolicyRetrieval.Hit> hits = PolicyRetrieval.rank(q,
          pool.stream().map(p -> new PolicyRetrieval.Doc(p.id(), p.searchText())).toList(), TOP_K,
          PolicyRetrieval::unicodeTerms);
  ```
  It is at `:168-170`.
- On abstention it calls `llm.recordAbstention` (`:180`).
- The capability `DOCUMENT_QA` is checked at `:188`.

**Out of scope:**
- `DecisionMemoryService.search` (`:202-254`, an entry-level `PolicyRetrieval.rank` at `:214`) is Tier 3 item 16.
- `CompanyIntelService` checks citations over facts, not retrieval. It is U3 lane c's file, and this lane does not touch it.

**Precedents stay non-semantic.**
- The `PrecedentRetrievalService` javadoc (`:49-53`) and `SELECTION_BASIS` (`:97-103`) say: "No text similarity, no semantic search, no embedding and no vector retrieval is performed: the decision and audit stores carry no full-text index and no vector store…".
- `scripts/e2e_rationale_precedent.py:681` keeps `BANNED_WORDS = ("similarity", "relevance", "semantic", "embedding", "vector", "cosine", "score")` over the KEYS of precedent payloads. It checks only `len(selectionBasis) > 80` and the word "canonical" in the prose (`:658`, `:948`).
- This lane never touches precedent selection. Tier 2 item 15 corrects one clause of the prose, because it adds a stored vector table.

**Egress and the model boundary** (helix-common `llm/`, U4 lane f's ground: call it, never edit it):
- `LlmEgressPolicy` (`@Component`, `:52`) has `enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER }` (`:69`).
- `check(Channel, endpoint)` (`:183-213`) matches the exact host against the boot list or an approved `LLM_EGRESS_ALLOWLIST` record.
  - **A blank endpoint answers ALLOWED** ("no endpoint configured", `:184-186`). So the http embedder must refuse to boot without one (item 12).
- decision-service already injects it: `commodity/CommodityMurabahaService.java:142`, `:1183`.
- `HttpLlmClient.java:103-115` builds its client with `HelixRestClients.named("llm.provider").jdk(hcb -> hcb.followRedirects(HttpClient.Redirect.NEVER).proxy(...))`. Copy that shape.

**Masters and seeding:**
- `MasterController.gate()` calls `aiMeasurement.validate(masterType, recordKey, payload);` (`:122`).
- `AiMeasurementMasterValidator.validate` (`config-service/.../service/AiMeasurementMasterValidator.java:41-50`) dispatches `LLM_PRICE` / `EVAL_ACCEPTANCE` with `if (PRICE.equals(t)) … else if (EVAL.equals(t)) …` (`:45-49`). Its `LABEL` pattern is `^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$` (`:36`).
- The pattern to copy:
  - `CommitteeMeetingSeeder` (`@Order(43)`, `:25`) validates first, then calls `seedIfAbsent(TYPE, RECORD_KEY, null, payload, populatedBeforeThisBoot())` (`:46-47`);
  - helix-common `committee/CommitteeMeetingPolicy` provides `validate` (`:43`), `requireGlobal` (`:55`), `problems` iterating `new TreeSet<>(payload.keySet())` (`:64-73`), `parse` (`:103`) and `seed` (`:109`).
- The decision-side strict read to copy is `committee/CommitteeMeetingPolicyClient.java:35-75`:
  - an absent record is 404 `*_NOT_STATED`;
  - a jurisdiction-scoped record is `*_NOT_GLOBAL`;
  - an invalid record is `*_INVALID`;
  - an outage is 502.
- **What `GET /api/masters/{t}/{k}` returns** (no `jurisdiction` parameter, `MasterController.java:185-193` → `MasterDataService.active`, `:428-432`): the ACTIVE null-jurisdiction record first, and only when there is none, ANY ACTIVE record of the key. So a jurisdiction-scoped record is read (and labelled NOT_GLOBAL) only when no global ACTIVE record exists; while the seeded global record is ACTIVE, a scoped one is never read at all. `e2e_committee_meetings.py:1239-1254` reaches its NOT_STATED / NOT_GLOBAL / INVALID labels the only way that works: by planting rows in the private stack's `config.db` underneath the API.
- `KeyedLock` (helix-common `db/KeyedLock.java`) is a bean: `lock(namespace, key)` `:152`, `lockAll(namespace, keys)` `:158`; `KeyedLock.register(namespace)` `:116` is static.
- The catalogue entry `{ key: "EVAL_ACCEPTANCE", … family: "AI & Reporting" }` is at `frontend/src/pages/Masters.tsx:159-160`.
- `scripts/check_masters_catalogue.py` (CI, `.github/workflows/ci.yml:92`) fails a seeded type with no catalogue entry.
- **Base posture.** `e2e_base_posture.py` `master_class` (`:131-135`) classes a master whose payload says `enabled: false` as ILLUSTRATIVE when it is `illustrative: true`. Such a record is not declared (`config/base-posture/README.md`). The shipped-OFF switch list (`:367-390`) is a hot file; this lane does not edit it.

**Capabilities and RBAC** (unchanged by this lane):
- `AiCapability.POLICY_ANSWER` (`:37`), `DECISION_MEMORY_ANSWER` (`:41`) and `DOCUMENT_QA` (`:59`).
- `ProtectedAction.POLICY_LIBRARY_ASK` (`:251`), `DECISION_MEMORY_BANKWIDE` / `_OWN_BOOK` (`:261`, `:270`) and `DOCUMENT_QA` (`:367`).

**HTTP clients:**
- Named clients go through `HelixRestClients` (`named` `:106`, `build` `:111`).
- `docs/HTTP-CLIENT-INVENTORY.md` is checked in CI (`gen_http_client_inventory.py --check`, `ci.yml:90`).
- The gateway already sends all three ask paths on `decision-service-long` (`gateway-service/.../application.yml:115-122`, `response-timeout: 900000`). There is no gateway edit.

**Air gap and AI-BOM:**
- `scripts/airgap_check.py`:
  - the docstring check list is at `:1-38`;
  - `check_llm` (`:161-184`) passes `none` and fails a host that is off the LLM list or not internal;
  - `run()` (`:620-633`) calls `check_llm(env, internal, lists, rep)` and then `check_ocr_scan(...)`.
- `scripts/e2e_airgap_check.py`:
  - section 1 (`:70-85`) checks the report's ids;
  - the planted failures are at `:88-127`;
  - section 3 "the AI-BOM" (`:243-274`) builds `ai_bom.build()` live, NOT from the committed file.
- `scripts/ai_bom.py`:
  - `prompt_sites()` (`:60-79`) hashes each WHOLE file that builds an `LlmRequest`;
  - `model_labels()` is at `:82-88`;
  - `build()` (`:128-157`) holds the key `"cassettes": cassettes(),`.
  - Nothing in CI checks that `sbom/` is fresh.
- `docs/DEPLOYMENT-AIR-GAPPED.md` §1 table: the "LLM egress allow-list" row is at `:18`, and §5's AI-BOM row is at `:145`. U3 lane f edits `:35`.

**Test harnesses** (import, never edit):
- `_ai_safety_harness.py`:
  - `free_port` (`:76`), `second_loopback()` (`:86-96`, a loopback spelling that is NOT on the default egress list) and `upload` (`:124`);
  - `Stack(services, llm_env, label, per_service_env)` (`:168-197`) strips every `HELIX_*` from the parent, pins all twelve `*_SERVICE_URL`s and applies `per_service_env` last, so a decision-only `CONFIG_SERVICE_URL` override works;
  - `ScriptedProvider` (`:305`).
- `_knowledge_harness.py`: `make_cp`, `make_deal`, `route_and_decide`, `figures_of_record` (`:199`), `seed_actor`, and the scripted shapes cited / uncited / badcite / wrongfigure / abstain (`:237-266`).
- `e2e_policy_library.py:201-207` boots `H.Stack(["decision"], …)`, a light stack that includes config.
- **Not reused as content:** its fixtures name a real regulator (`:154`, `:235`), and no such content is copied.

**What does not exist** (grep at the cut): `HYBRID_RETRIEVAL`, `helix.retrieval`, `RetrievalEmbedder` and `retrieval_embeddings` have no hits outside `modules/ai-cam`. AI CAM has its own embedders (`providers.py:1312-1490`), and this lane does not touch them.
- decision-service has no `src/test`.
- Its `pom.xml` re-declares `src/main/resources` (`:82-86`), so a new resource directory is packaged with no pom edit.
- Entities and repositories are scanned under `com.helix` (`DecisionServiceApplication.java:9-11`).

## Priority and cut lines

- **Tier 1 (must ship):**
  - item 1: the golden from `<cut>` (FIRST commit, before any product edit);
  - items 2–4: the master grammar, the seeder and the catalogue entry, and the decision-side read;
  - items 5–7: the bundled embedder, the fusion engine and the wiring into the three features;
  - items 8–9: AI-BOM `embedders` and the UI;
  - item 10: `e2e_hybrid_retrieval` cases A–M;
  - item 11: docs and handoff.
- **Tier 2:**
  - items 12–14 ship TOGETHER or not at all: the http embedder, its stub and suite cases N–S, and `airgap_check.py` `EMBEDDING` with its planted failures. The air-gap check is the http embedder's safety net.
    - If they are cut, `http` is refused at boot (`RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT`), the validator refuses `embedder.kind: HTTP` and `dense.timeBudgetSeconds` (400), and `airgap_check.py` / `e2e_airgap_check.py` are not edited.
  - item 15 ships on its own, after 12–14: the policy-passage vector cache (`V99.8.610` + twin), with suite case T and the `SELECTION_BASIS` clause. If it is cut, no migration is added and the precedent prose is untouched.
- **Tier 3 (cut first):**
  - item 16: hybrid in the decision-memory entry search;
  - item 17: a browser check.
- **Never** leave a switch ON without its safety net. Nothing ships ON:
  - the boot provider is `none`;
  - the master is `enabled: false`;
  - the payload is closed, so a key whose reader was cut is refused 400, never accepted and ignored.

## Items

### Tier 1

1. **The golden from `<cut>`** (`scripts/e2e_hybrid_retrieval.py --capture-golden` writes `scripts/fixtures/hybrid_retrieval_golden_none.json`).
   - **Order.** Write the suite's fixture builder and capture mode first. Build `<cut>` unchanged (`mvn -DskipTests -Dmaven.compiler.release=21 clean package`), capture, and commit the suite skeleton with the golden as your FIRST commit. Only then edit product code.
   - **What the capture uses.** Capture mode uses only APIs that exist at the cut. It boots **Stack A**:
     - config, counterparty, origination, risk, decision, limit, workflow, portfolio and a gateway;
     - embedding provider unset, so `none`;
     - a scripted OpenAI-compatible LLM provider from the suite, answering `policy-answer`, `decision-memory-answer` and `document-qa` by shape.
   - **What it records** for each of the three features:
     - a DRAFTED answer (cited);
     - an ABSTAINED answer (uncited draft);
     - an out-of-scope question (ABSTAINED, no model call);
     - an instruction-carrying question (POLICY_BLOCK);
     - a PASSAGES_ONLY answer, made by switching the feature's capability off through the AI governance master and restoring it in a `finally`. Copy `set_capability` (`scripts/e2e_cross_lingual.py:209-216`): a maker-checker `AI_GOVERNANCE` record, then `POST /api/governance/ai/cache/invalidate` on decision. Without the invalidate, decision's cached capability answer stays on and the answer is DRAFTED, not PASSAGES_ONLY. Cases H and M switch and restore it the same way.
   - **For each answer it stores:**
     - the whole response body;
     - the persisted row read back (`/api/policy-library/answers`, and the memory / deal-document history reads);
     - the answer's audit event (type, actorType and detail);
     - the sha256 of every prompt the scripted provider received.
   - **Normalisation.** Ids become first-seen ordinals (passage, document, entry, answer, decision), timestamps are dropped, ISO dates become `<date±N>` relative to the run day, and suffix-derived references become placeholders. Nothing else is touched. The rule is one function, used by both capture and compare.
     - The capture and the compare run on different days, so nothing may depend on the calendar: every policy question passes an explicit `asOf` (the run day), and every fixture date (a document's effective dates, a decision's dates) is stated relative to the run day.
     - A prompt is hashed AFTER the same normalisation (the decision-memory prompts quote decision dates and references). A raw-prompt hash would differ on the next day and prove nothing.
   - **Safeguards.** The file records `capturedAt: "<cut sha>"`. Capture refuses to overwrite an existing golden unless `--force`. The handoff §4 names the commit that holds the golden.
   - **If an in-flight lane moves the golden.** U4 lane f deepens `PromptSafety.scan` (its "who inherits the deeper scan" list names the three call sites' blocking filters). If case B fails at the merge for a reason outside this lane, the integrator re-captures with `--capture-golden --force` on the merged tree WITHOUT this lane's product commits (the merged base plus this lane's first commit), records that in the merge notes, and then runs case B. The lane never edits the golden by hand.
   - **Content.** All fixture text is SYNTHETIC and labelled, for example a document titled "SYNTHETIC — ILLUSTRATIVE credit policy: security and margins" with issuer "Illustrative Policy Office (synthetic)" and number `SYN-HR-001`. The synthetic conditions and covenants in the decision-memory fixture, and a synthetic deal document, are labelled the same way. No real regulator, institution or person is named, and no regulator's text is quoted.

2. **`HYBRID_RETRIEVAL` grammar** (new helix-common `com.helix.common.retrieval.HybridRetrievalPolicy`, in the shape of `CommitteeMeetingPolicy`; `clean` build).
   - **Constants.** `TYPE = "HYBRID_RETRIEVAL"`, `RECORD_KEY = "DEFAULT"`, and `FEATURES = List.of("POLICY_LIBRARY", "DECISION_MEMORY", "DEAL_DOCUMENTS")` (a `List`, never a `Set.of`: order is rendered).
   - **The payload is closed:**
     ```
     {enabled, mode, embedder {kind, label, dimensions},
      fusion {method, k, weights {bm25, dense}},
      dense {minSimilarity, candidateDepth, timeBudgetSeconds? (Tier 2)},
      features [..], maxEmbedPerQuestion, illustrative?, note?}
     ```
   - **Refused 400** by `validate(masterType, recordKey, payload)`, which throws `ApiException.badRequest(TYPE + " '" + key + "': " + HumanText.list(problems))` with problems in `TreeSet` key order:
     - a record key other than `DEFAULT`;
     - an unknown key at any level;
     - `enabled` that is not a boolean;
     - `mode` outside `SHADOW | ON`;
     - `embedder.kind` outside `BUNDLED` (and `HTTP` once item 12 ships);
     - a `label` not matching `^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$`;
     - `dimensions` not an integer in 8–4096;
     - `fusion.method` other than `RRF`, or `k` not an integer in 1–1000;
     - `weights.bm25` that is not a number in (0, 10]. It may never be 0. With a BM25 weight of 0, a question whose gate opened but which has no dense candidate over `minSimilarity` would fuse to an EMPTY list, and an open-gate question would abstain. The abstention rule would then change, which D1 forbids. With `bm25 > 0`, every gated hit has a fused score above 0, so the fused list is never empty while the gate is open;
     - `weights.dense` that is not a number in [0, 10];
     - `minSimilarity` not in (0, 1];
     - `candidateDepth` not an integer in 6–500;
     - `features` empty, duplicated or outside `FEATURES`;
     - `maxEmbedPerQuestion` not an integer in 1–20000;
     - `illustrative` that is not a boolean;
     - a `note` over 500 characters;
     - `timeBudgetSeconds` before item 12 ships; after it, an integer in 1–120.
   - **Two helpers.** `parse(payload)` returns a typed `Policy` record. `requireGlobal(masterType, recordKey, jurisdiction)` is offered for the integrator (D9).
   - **Where it hooks.** Add ONE `else if (HybridRetrievalPolicy.TYPE.equals(t)) { HybridRetrievalPolicy.validate(t, recordKey, p); }` after the `EVAL` branch of `AiMeasurementMasterValidator.validate` (`:47-49`). Submit, bulk and approve all go through `gate()` (`MasterController.java:122`), so there is no `MasterController` edit.
   - Maker ≠ checker is the master engine's (403). There is no new role gate (D10, Q-d2).

3. **The seed, the catalogue, the posture** (config `seed/HybridRetrievalSeeder.java`, `@Order(59)`, the `CommitteeMeetingSeeder` shape).
   - **The seeded record.** `HYBRID_RETRIEVAL/DEFAULT`, global, ACTIVE:
     ```
     {enabled:false, mode:"SHADOW", illustrative:true,
      embedder:{kind:"BUNDLED", label:"helix-concept-hash-v1", dimensions:256},
      fusion:{method:"RRF", k:60, weights:{bm25:1.0, dense:1.0}},
      dense:{minSimilarity:0.35, candidateDepth:50},
      features:["POLICY_LIBRARY","DECISION_MEMORY","DEAL_DOCUMENTS"],
      maxEmbedPerQuestion:2000,
      note:"Illustrative values, off as shipped. A bank switches it on by maker-checker after reviewing SHADOW results."}
     ```
     It is built in a `LinkedHashMap`. The numbers are illustrative.
   - The seeder runs `HybridRetrievalPolicy.problems` BEFORE `seedIfAbsent` and leaves the record absent with an ERROR log when it fails.
   - **Catalogue.** `Masters.tsx` gets `{ key: "HYBRID_RETRIEVAL", label: "Hybrid retrieval", family: "AI & Reporting", note: "Whether cited answers also rank passages with a local embedding, and how the two rankings are fused. Off as shipped." }` directly after the `EVAL_ACCEPTANCE` entry (`:159-160`).
   - **Posture.** No `config/base-posture/in-force.d/` file: the record is ILLUSTRATIVE (`enabled:false`, `illustrative:true`) and is not declared. The handoff §7 names the type. Proposed for the integrator (§9): a shipped-OFF line in `e2e_base_posture.py`'s switch list (`:367-390`), `HYBRID_RETRIEVAL/DEFAULT enabled false`.

4. **The policy read** (new decision `com.helix.decision.retrieval.HybridRetrievalPolicyClient`, copying `CommitteeMeetingPolicyClient`).
   - **The client.** Its own named client is `HelixRestClients.build("decision.hybrid-retrieval.config", configUrl)`, so regenerate `docs/HTTP-CLIENT-INVENTORY.md` (`gen_http_client_inventory.py`; `--check` must pass).
   - **It reads `/api/masters/HYBRID_RETRIEVAL/DEFAULT` on every hybrid-eligible question.** There is no cache, so there is no HA-DR §8 row. It answers one sealed result:
     - `Read(recordId, version, Policy)`;
     - `NotStated(reason)`: 404, or not ACTIVE;
     - `NotGlobal(reason)`: jurisdiction-scoped;
     - `Invalid(reason)`: `problems` non-empty;
     - `Unreadable(reason)`: outage, through `UpstreamErrors.reason("config-service", e)`.
   - **Fail-soft, never fail-closed** (D3). The read gates nothing a person relies on. Any result other than `Read` means BM25 only, labelled `HYBRID_POLICY_NOT_STATED` / `_NOT_GLOBAL` / `_INVALID` / `_UNREADABLE`, and the question is answered 200 as today. `_INVALID` and `_UNREADABLE` also log a WARN naming the reason, never the payload: the CLAUDE.md fallback rule is "never silently swallow".
   - It is never called when the boot provider is `none` or the gate is closed (item 6).

5. **The embedders** (new decision `com.helix.decision.retrieval`).
   - **Selection.** `RetrievalEmbedder` is an interface: `kind()` DETERMINISTIC | MODEL, `label()`, `dimensions()`, `embed(List<String>) → List<float[]>`, `cacheable()` (false for the bundled embedder; item 15). `RetrievalEmbedders` (`@Component`) reads `@Value("${helix.retrieval.embedding.provider:none}")`. Do not edit `application.yml`.
     - `none` builds nothing and loads nothing.
     - `bundled` builds `ConceptHashEmbedder`.
     - `http` is item 12; while item 12 is not built, it refuses to boot with `RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT`.
     - Any other value refuses to boot with `RETRIEVAL_EMBEDDING_PROVIDER_UNKNOWN`, naming the three values. This follows the `SECURITY_MODE_UNKNOWN` pattern.
     - Property names use single-word segments (`provider`, `endpoint`, `label`, `model`, `dimensions`, `apikey`, `batch`). The relaxed-binding trap CLAUDE.md describes for `…_MODEL_LABEL` must not apply.
   - **`ConceptHashEmbedder` implements the published algorithm `helix-concept-hash/1`.** Write the spec in `docs/HYBRID-RETRIEVAL.md` §2 so that a Python twin reproduces it:
     - **Tokens.** Use the FEATURE's tokenizer: `PolicyRetrieval::terms` for F1 / F2, `PolicyRetrieval::unicodeTerms` for E3. The embedder takes it as an argument.
     - **Features per token `t`.** Emit `t:<t>` with weight 1.0. For each concept id `c` the lexicon lists for `t`, emit `c:<c>` with the lexicon's `conceptWeight`.
     - **Count, then weight.** Count each feature, then weight it as `w × (1 + ln(count))`. Use `StrictMath.log` (fdlibm), not `Math.log`, whose intrinsic may differ in the last bit.
     - **Hash.** Take the 64-bit FNV-1a of the UTF-8 feature string (offset basis `0xcbf29ce484222325`, prime `0x100000001b3`). The index is `Long.remainderUnsigned(h, dimensions)`, and the sign is `−` when bit 63 is set.
     - **Normalise.** Accumulate into a `double[]` in feature order (sorted by feature string), then L2-normalise. Each component is then stored as a float32 (`(float) v`), the type `embed` returns. A zero vector has similarity 0 with everything.
     - **Similarity** is the dot product, accumulated in a `double` over the float32 components widened to double, in index order 0..d−1. It is reported rounded to 4 dp (the `PolicyRetrieval.round` rule), and every comparison uses the unrounded value.
     - **The spec states all of this,** so the Python twin can reproduce it bit for bit. The twin rounds each component through `struct.unpack("<f", struct.pack("<f", v))[0]` and accumulates in the same order.
     - The suite still compares each unrounded similarity within `1e-9` of the twin's, and the 4-dp figure for equality, except when the twin's value lies within `1e-9` of a rounding boundary (stated in the check's detail). A last-bit difference in `log` between Java and the platform's C library would otherwise make a 4-dp equality flaky.
   - **The lexicon** is `decision-service/src/main/resources/retrieval/concept-lexicon-v1.json`:
     - header: `{algorithm:"helix-concept-hash/1", label:"helix-concept-hash-v1", dimensions:256, conceptWeight:2.0, illustrative:true, contentNote}`;
     - then `concepts: [{id, terms:[…]}]`: at least 60 groups of generic English credit vocabulary, for example security / collateral / pledge / hypothecation / lien / charge and repayment / instalment / amortisation;
     - it quotes no regulator, standard or vendor, and names no institution.
     - **Loading.** Each surface term goes through the same tokenizer at load, and a term that tokenises to more than one token is refused at boot (single terms only). The result is held in sorted structures (`TreeMap` / sorted lists, never `Map.of` / `Set.of`: F7).
   - **The pin.** `ConceptHashEmbedder.LEXICON_SHA256` is a constant. With `bundled`, the resource's sha256 is checked at boot, and a mismatch refuses to boot (`RETRIEVAL_EMBEDDER_RESOURCE_MISMATCH`, naming both hashes).
   - **Not state.** The loaded lexicon is immutable code-like data, not per-instance state. There is no HA-DR §8 row (D13).

6. **The engine** (`PolicyRetrieval` helper + new decision `retrieval/HybridRetrieval.java`).
   - **`PolicyRetrieval`.**
     - Extract the BM25 loop of `rank` (`:172-207`) into `static List<Hit> scored(String question, List<Doc> docs, Function<String, List<String>> tokenizer)`. Copy it VERBATIM except for one change: the gate `if (score > 0 && coverage >= MIN_COVERAGE)` (`:204`) moves out to `rank`, and `scored` adds every doc's `Hit`. It returns every `Hit` (rounded as today) in input order, ungated and unsorted.
     - `scored` keeps `rank`'s early return word for word (`if (q.isEmpty() || docs.isEmpty()) return List.of();`, `:173`). Without it, a question with no terms divides by `q.size()` 0 and gives every doc a NaN coverage.
     - `rank` becomes `scored(...)` filtered by the IDENTICAL condition `score > 0 && coverage >= MIN_COVERAGE`, sorted by the IDENTICAL comparator and limited to `k`.
     - No constant, the tokenizer and the rounding do not move. Item 10 case B, the golden and mutation proof M1 hold this.
   - **`HybridRetrieval.retrieve(feature, question, docs, topK, tokenizer, capabilityOn)`** returns `(List<Hit> hits, Map<String,Object> hybrid or null, Map<Long, Map<String,Object>> perPassage)`. The steps, in order:
     1. Boot provider `none` → `PolicyRetrieval.rank(question, docs, topK, tokenizer)` and `hybrid = null`. Nothing else runs (D2).
     2. `gated = rank(question, docs, candidateDepthCeiling = 500, tokenizer)`.
        - If it is empty, return no hits and `hybrid = {status: NOT_APPLIED, reason: "GATE_CLOSED: …"}`. There is no policy read and no embedding (D1).
        - Otherwise `base = gated.subList(0, min(topK, n))`, which is exactly today's answer.
     3. `capabilityOn` is false → `base` plus `NOT_APPLIED CAPABILITY_OFF` (D4).
     4. The policy read (item 4). Anything but `Read` → `base` plus `NOT_APPLIED HYBRID_POLICY_*`.
     5. The record's checks, each giving `base` plus its label:
        - `enabled` false → `NOT_APPLIED HYBRID_DISABLED`;
        - the feature not in `features` → `NOT_APPLIED FEATURE_NOT_LISTED`;
        - `embedder.kind/label/dimensions` ≠ the boot embedder's → `NOT_APPLIED EMBEDDER_NOT_GOVERNED`, naming both, never the provider's model identifier.
     6. **Embed.**
        - The query, plus the docs in a deterministic order: `scored` BM25 score descending, then id ascending, up to `maxEmbedPerQuestion − 1`. The rest are `skipped`, a stated count.
        - A dense candidate has similarity ≥ `minSimilarity`. Sort by similarity descending, then id ascending, and keep at most `candidateDepth`.
        - BM25 list = `gated`, at most `candidateDepth`.
     7. **Fuse (RRF).**
        - `fused(d) = Σ w_list / (k + rank_list(d))`, with 1-based ranks; a list that lacks `d` adds nothing. The sum is formed in a fixed order, the BM25 term first and then the dense term, so the twin's double arithmetic matches.
        - A doc whose fused score is 0 is dropped before the sort. Only a dense-only doc under a dense weight of 0 can score 0, because the BM25 weight is never 0 (item 2). Otherwise, with the dense weight 0 and fewer BM25 hits than `topK`, dense-only docs would fill the tail at score 0 and case E's "dense weight 0 equals BM25's order" would be false.
        - Sort by fused descending, then BM25 score descending (a dense-only doc's `scored` value), then id ascending.
        - Take `topK`. A dense-only doc's `Hit` is its `scored` Hit: real BM25 numbers, possibly 0, with coverage under the gate.
     8. **Mode.**
        - `ON` → the fused list, `status: APPLIED`.
        - `SHADOW` → `base`, `status: SHADOW`, with `hybrid.shadow` listing the fused top-K as `{ref, retrievedBy, bm25Rank, denseRank, similarity, fusedScore}`. A ref is the passage key the feature's view already carries; refs only, no text.
   - **The `hybrid` block** (only when the boot provider is not `none`):
     ```
     {status, reason, policy {recordId, version} | null,
      embedder {kind, label, dimensions},
      fusion {method, k, weights}, dense {minSimilarity, candidateDepth, embedded, skipped, candidates},
      denseOnly, methodLabel, shadow?}
     ```
     - Every `reason` is `CODE: one sentence`.
     - `methodLabel` reads, for example, "BM25 fused with the bundled concept embedding (RRF k 60, weights 1 / 1)".
   - **Per passage** (APPLIED only): `hybrid {retrievedBy BM25 | DENSE | BOTH, bm25Rank, denseRank, similarity, fusedScore}`.
   - **Locks, sweeps and writes.** There is no lock, no sweep and no write here: retrieval is a pure read outside any transaction.

7. **The three call sites** (one call each; the rest of each method is untouched).
   - **Replace the rank calls:**
     - `PolicyAnswerService.java:126-128` → `HybridRetrieval.retrieve(POLICY_LIBRARY, q, <the same docs>, PolicyRetrieval.TOP_K, PolicyRetrieval::terms, …)`;
     - `DecisionMemoryAnswerService.java:107` → `retrieve(DECISION_MEMORY, q, docs, TOP_K, PolicyRetrieval::terms, …)`, over the docs built at `:94-106` from the SCOPED pool. U3 lane b's scope code (`DecisionMemoryScope`, `DecisionMemoryService.pool`) is untouched;
     - `DealDocumentQaService.java:168-170` → `retrieve(DEAL_DOCUMENTS, q, …, TOP_K, PolicyRetrieval::unicodeTerms, …)`.
   - **The capability value.** `capabilityOn` comes from the SAME `governance.isEnabled(AiCapability.<X>, null)` call the service already makes (`:149`, `:239`, `:188`). It is evaluated a second time, with the service's own try / catch (an exception reads as off), only when the boot provider is not `none`, so the none path makes no extra call.
   - **Shapes.**
     - Each service puts `hybrid` into its `retrieval` map, and each passage view into the per-passage map, ONLY when they are non-null.
     - When `status` is APPLIED, `retrieval.method` gets the suffix `" + " + methodLabel`.
     - The audit detail of `POLICY_QUESTION_ANSWERED` / the memory event / `DEAL_DOCUMENT_QUESTION_ANSWERED` gains `hybrid {status, reasonCode, policyVersion, embedderLabel, denseOnly}`, only when non-null.
     - Attribution (`audit.advisory(llmDrafted, …)`) is unchanged (D5).
   - **Prompts.** The `draft` methods are untouched. Dense passages reach the model through the SAME `PromptFence.document` path as BM25 passages. `CitedAnswerCheck` sees the passages that were sent, so an answer citing a dense passage resolves like any other.
   - **The AI-safety inventory.** No new `LlmRequest.of(` site, so `e2e_ai_safety_boundary.py`'s `INVENTORY` is unchanged. Do not edit it.

8. **The AI-BOM** (`scripts/ai_bom.py`).
   - Add a new `embedders()` defined directly after `cassettes()`, and the key `"embedders": embedders(),` directly after `"cassettes": cassettes(),` in `build()`.
   - It lists:
     - `{provider: "bundled", algorithm, label, dimensions, resource: "decision-service/src/main/resources/retrieval/concept-lexicon-v1.json", sha256, pinnedIn: "ConceptHashEmbedder.LEXICON_SHA256", learning: "none: deterministic, no weights trained"}`;
     - `{provider: "none", default: true}`;
     - after item 12, `{provider: "http", label: "deployment-supplied (HELIX_RETRIEVAL_EMBEDDING_LABEL); none ships", egressChannel: "LLM", boundary: …}`. The `boundary` text says that this call does NOT go through `GovernedLlmClient`, the boundary that `bom.boundary.client` calls "the one LLM boundary". It is egress-checked by `LlmEgressPolicy` on the LLM channel and never follows a redirect. It is not fenced or screened (D7), and it is not on the ledger (D6). The AI-BOM must not claim otherwise.
   - It names labels only, never a model identifier.
   - `e2e_airgap_check.py` section 3 gains ONE check after the no-learning check (`:274`): the bundled embedder is listed, and its sha256 equals both the resource's sha256 and the Java constant (read from source).
   - **`sbom/` is NOT regenerated on this branch** (D13). The integrator regenerates it once after the merge. The three edited prompt-site files change their file hashes while their prompt text does not; the handoff §6 says so.

9. **UI** (UI contract binding; no new screen, no registry change, no new `ar:` namespace).
   - **The shared helper.** New `frontend/src/pages/hybrid-retrieval.tsx` exports three things:
     - `RetrievalBadge({hybrid, fallbackLabel})`. With no `hybrid`, OR with `hybrid.status` other than APPLIED, it renders exactly `<DeterministicBadge label={fallbackLabel} />`, the screen's current label. So the provider-none UI is unchanged.
       - Under SHADOW and NOT_APPLIED the passages shown ARE BM25's. A "BM25 + EMBEDDING" badge there would be a false provenance claim; `HybridNote` says what happened instead.
       - Only under APPLIED does the badge come from the object's own `hybrid.embedder.kind`: DETERMINISTIC → `DeterministicBadge` "RETRIEVAL · BM25 + CONCEPT EMBEDDING"; MODEL → `AiBadge` "RANKING · MODEL EMBEDDINGS". It is never a literal flag.
       - The strict UI lint flags every `<AiBadge>` (`ai-badge-needs-reason`, `frontend/scripts/ui-contract-lint.mjs:57`, `:681`). The MODEL branch therefore carries `// ui-contract: allow ai-badge — driven by the answer's own hybrid.embedder.kind (MODEL)`, as `ProvenanceBadge` does (`ui.tsx:647`).
       - The MODEL branch exists only with Tier 2 item 12. If Tier 2 is cut, the file has no `AiBadge` at all.
     - `foundByColumn()`, a DataTable column `"Found by"` (BM25 / Embedding / Both, with the similarity), included in a table's columns ONLY when `hybrid.status` is APPLIED. Per-passage `hybrid` exists only then, so under SHADOW the column would be empty.
     - `HybridNote({hybrid})`. It shows one plain sentence for APPLIED / SHADOW / NOT_APPLIED with the reason, through `term()` label points. SHADOW says the passages shown are BM25's.
   - **The three screens:**
     - `PolicyLibrary.tsx`: the passages panel badge (`:144`), the PASSAGES_ONLY chip (`:100`), the passage columns (`:82-94`, built conditionally) and the method line (`:147`). With hybrid APPLIED the line must also say "or found by the embedding at similarity ≥ x", so it stays true for a dense-only passage under the coverage share.
     - `DecisionMemory.tsx`: the answer's chip (`:276`) and passage table (`:285`).
     - `doc-translation.tsx`: the Q&A passage table (`:246-247`).
   - **Rules.** No raw JSON. Values go through `ValueView`. New texts stay English (`i18n-unreached-texts.mjs` lists them).
   - **The catalogue entry** (item 3).
   - **Not edited:** `api.ts`, since the ask responses are read as they are.

10. **`e2e_hybrid_retrieval`** (new `scripts/e2e_hybrid_retrieval.py`; registered directly after the `("e2e_cross_lingual", …)` entry in `run_regression.py` (`:285`); `e2e_lifecycle_rekyc` stays LAST).
    - **Stacks.** Private stacks only, on OS-assigned ports through `_ai_safety_harness.Stack`:
      - **Stack A** (item 1's services, embedding `none`) for case B;
      - **Stack B** (the same services, `HELIX_RETRIEVAL_EMBEDDING_PROVIDER=bundled` on decision) for cases A and C–M.
      - The stacks run ONE AT A TIME: Stack A is stopped before Stack B boots (each is nine JVMs). Case C compares against case B's normalised results, kept in memory.
      - **Time.** Two nine-JVM boots plus decided-deal fixtures can pass the 900 s default. Measure the whole suite. If it is over 900 s, state the measured time in handoff §4 and propose it for the 1800 s set in handoff §9 (U5 common brief, `run_regression.py`); never edit the timeout block.
      - On both stacks, decision's `CONFIG_SERVICE_URL` (through `per_service_env`) points at a path-selective proxy in the suite. It forwards everything to config and counts the `/api/masters/HYBRID_RETRIEVAL…` reads. When broken, it answers 503 only for those, so RBAC and the AI governance reads keep working.
    - **Python twins** in the suite:
      - `PolicyRetrieval.terms` / `stem` / `unicodeTerms` (Latin) and BM25 with the gate;
      - `helix-concept-hash/1`, reading the committed lexicon;
      - RRF with the tie-breaks of item 6.
    - **Master changes.** Every change goes through maker-checker (`config.admin` → `config.checker`). The seeded payload is restored in a `finally`, and the restoration is asserted.
    - **Cases:**
      - **A. The master.**
        - Each 400 of item 2, one plant per rule, each naming its field.
        - Maker = checker is 403.
        - An invalid bulk row is refused by the same gate.
        - The seeded payload re-submitted through the API is accepted (`seedIfAbsent` does not validate).
        - The seed reads back ACTIVE, global, `enabled:false`, `illustrative:true`.
      - **B. Provider `none` is byte-identical** (Stack A).
        - Every golden answer, persisted row, audit event and prompt hash from item 1 is equal after normalisation.
        - No `hybrid` key appears anywhere in any body, view or audit detail.
        - `retrieval`'s key set and each passage view's key set equal the cut's, written as literals in the suite from the code at `<cut>`.
        - The ranking equals the BM25 twin.
        - With the master switched `enabled:true, mode:ON` through maker-checker, every answer is STILL equal to the golden, and Stack A's proxy counted ZERO `HYBRID_RETRIEVAL` reads across the whole case. `none` reads no master.
      - **C. Bundled, master OFF:** `hybrid.status` NOT_APPLIED `HYBRID_DISABLED`; with `hybrid` stripped, the passages and the drafted answer equal Stack A's for the same fixture (normalised).
      - **D. SHADOW:** the passages shown are BM25's (equal to C); `hybrid.shadow` equals the RRF twin's fused order.
      - **E. ON.**
        - A question with literal terms (gate open) gains a passage that only the lexicon's synonyms reach: `retrievedBy: DENSE`, coverage < 0.5.
        - Every similarity equals the twin's under item 5's comparison rule: within `1e-9` unrounded, and equal to 4 dp away from a rounding boundary.
        - The fused order and `fusedScore` equal the RRF twin's.
        - `retrieval.method` ends with the `methodLabel`.
        - With the dense weight set to 0 the order equals BM25's. With the weights skewed, for example `bm25 0.01` / `dense 10`, the dense candidates come first in the dense order, followed by the BM25-only hits in the twin's predicted order. With `k` changed, the scores move as the twin predicts. So no literal is in play.
        - This is shown for all three features.
      - **F. Abstention unchanged.**
        - A synonym-only question (no literal term reaches the gate) is ABSTAINED exactly as on Stack A, with `GATE_CLOSED` and `policy: null`. The fault proxy counts ZERO `HYBRID_RETRIEVAL` reads for it.
        - An out-of-scope question abstains with no model call.
        - An instruction-carrying question is POLICY_BLOCK.
      - **G. Cites or abstains.**
        - With the scripted provider citing the dense-only passage, the DRAFTED answer's citation resolves to it.
        - The provider saw that passage inside its `<document source=…>` fence (the harness's `PASSAGE` pattern, `_knowledge_harness.py:233`).
        - An uncited draft, a bad marker and a wrong figure each ABSTAIN with the draft discarded.
        - The model's `ABSTAIN` is kept.
      - **H. The capability is off:** `NOT_APPLIED CAPABILITY_OFF`, and the passages equal BM25's.
      - **J. Governance labels:**
        - a feature removed from `features` → `FEATURE_NOT_LISTED` for that feature only;
        - `embedder.label` changed → `EMBEDDER_NOT_GOVERNED`;
        - `dimensions` changed → `EMBEDDER_NOT_GOVERNED`.
      - **K. Policy read failures**, each answered 200 with BM25 passages. Three of them cannot be made through the API: the gate refuses an invalid payload, and while the seeded global record is ACTIVE the read never returns a scoped one ("What exists already", masters). So they are PLANTED in Stack B's `config.db` (`<data_dir>/config.db`, `sqlite3`), as `e2e_committee_meetings.py:1239-1254` does:
        - snapshot every `master_records` row of `HYBRID_RETRIEVAL` first;
        - no ACTIVE row (every row set INACTIVE) → `HYBRID_POLICY_NOT_STATED`;
        - only a jurisdiction-scoped ACTIVE row (the global rows INACTIVE, one scoped row inserted) → `HYBRID_POLICY_NOT_GLOBAL`;
        - an ACTIVE global row whose payload the grammar refuses (for example `fusion.k: 0`) → `HYBRID_POLICY_INVALID`, naming the field. Plant `weights.bm25: 0` the same way too: it must read `HYBRID_POLICY_INVALID` with BM25 passages, never an empty fused list or an abstention (item 2);
        - then restore the snapshot row for row and assert the restored rows equal it;
        - the fault proxy broken → `HYBRID_POLICY_UNREADABLE`.
        - Last, through the API, to state the gap honestly: a scoped record approved through maker-checker while the global one is ACTIVE is accepted and is never read (the answer still carries the global record's `policy.recordId`). This is why §9 proposes the `requireGlobal` lines (D9). The scoped line cannot be retired through the API, so the suite then sets that one row INACTIVE in `config.db` and asserts the global row is unchanged; case M's master comparison excludes `HYBRID_RETRIEVAL`.
      - **L. Scope and in-force rules hold for dense:**
        - an RM reading `OWN_BOOK` never receives another book's passage that carries the synonym. `dense.embedded` is at most the scoped pool's passage count;
        - a REJECTED version and a superseded version outside the as-of date are never dense-retrieved;
        - a quarantined deal document (EICAR) holding the synonym is listed as not searched and never retrieved.
      - **M. Nothing of record moves.**
        - Before and after cases C–L: `_knowledge_harness.figures_of_record` for every fixture deal is byte-identical. It reads rating, pricing, capital, the application status, the decision history (routing included), covenants, proposal versions and limits.
          - It does NOT check HTTP statuses (`_, rs = call(...)`, `:199-219`), so two failed reads would compare equal. The suite therefore re-issues each of those reads itself and requires a 200 with a non-empty body (a rating with a `finalGrade`, a decision history with the fixture's decision) before it compares.
          - It reads no ECL or exposure. Add the book reads `GET /portfolio/api/portfolio/exposures` and `GET /portfolio/api/portfolio/summary` (each 200), byte-identical before and after. If the fixture books no exposure, say so in handoff §4 rather than claim an ECL check.
        - So are the library documents and passages, the decision-memory entries, the rule packs and every master type except `HYBRID_RETRIEVAL` and the AI governance toggle (both restored).
        - A precedent read for a fixture deal still carries no key containing a `BANNED_WORDS` word.
    - **Mutation proofs:** see the list below.

11. **Docs and handoff.**
    - New `docs/HYBRID-RETRIEVAL.md`:
      - §1 the guarantees (gate unchanged, cites-or-abstains, none byte-identical, two keys), and what fusion may do. Under ON, dense-only passages can displace BM25 hits from the top K. With a dense weight well above the BM25 weight, every passage shown may be dense-only, below the coverage share;
      - §2 `helix-concept-hash/1`, normative;
      - §3 the master and every label;
      - §4 the answer shapes;
      - §5 the http contract (Tier 2);
      - §6 what is not done (no ledger row, no precedent use, no learning).
    - `docs/DEPLOYMENT-AIR-GAPPED.md` §1: ONE new row directly after the "LLM egress allow-list" row (`:18`): "Retrieval embeddings (U5) | `HELIX_RETRIEVAL_EMBEDDING_PROVIDER=none` | `none`, or `bundled` (in process, pinned resource; nothing leaves) | in process, no check needed". Item 14 adds `http` to an internal OpenAI-compatible server on the LLM list to the third cell, and `EMBEDDING` to the last.
    - §5's AI-BOM row (`:145`) gains "the local embedders, by label, with the bundled resource's sha256".
    - The handoff `docs/handoff/u5-lane-d.md` (§1–9). Its §9 proposes:
      - the CLAUDE.md bullet below;
      - the `requireGlobal` lines;
      - the `e2e_base_posture.py` switch line;
      - with Tier 2 item 15 only, the `docs/DEPLOYMENT-HA-DR.md` §4 key-map row for `retrieval-embedding` (D13), and the `FEATURE-COVERAGE.md:102` wording (item 15).

### Tier 2

12. **The http embedder** (new decision `retrieval/HttpEmbeddingClient.java`).
    - **Boot.**
      - `provider=http` needs `endpoint`, `label`, `dimensions` and `model` (`HELIX_RETRIEVAL_EMBEDDING_ENDPOINT` / `_LABEL` / `_DIMENSIONS` / `_MODEL`). A missing one refuses to boot (`RETRIEVAL_EMBEDDING_<NAME>_MISSING`). The `LlmEgressPolicy` note under "What exists already" shows why a blank endpoint must never reach `check`.
      - `apikey` is optional, sent as `Authorization: Bearer`, and never logged, audited or answered.
      - `model` is the provider's identifier. It goes only in the request body, never in a master, an answer, the audit, a log line or the AI-BOM; `label` stands in.
    - **The client** is `HelixRestClients.named("decision.retrieval-embedding")` with the `HttpLlmClient.java:103-115` shape: `.jdk(hcb -> hcb.followRedirects(HttpClient.Redirect.NEVER).proxy(ProxySelector.getDefault()))`, and `.defaults(Duration.ofSeconds(2), Duration.ofSeconds(10))` (connect 2 s, read 10 s; `helix.http.clients.decision.retrieval-embedding.*` overrides them). Regenerate the inventory.
    - **Every call:**
      - `LlmEgressPolicy.check(Channel.LLM, endpoint)` runs FIRST. A refusal sends nothing: `NOT_APPLIED EMBEDDING_EGRESS_REFUSED` with the policy's reason;
      - then `POST {endpoint}/embeddings` with `{"model", "input": [≤ batch texts]}` (`batch` default 16, boot);
      - the answer must have `data` with one entry per input, each `index` present once, each `embedding` of exactly `dimensions` finite numbers. Anything else → `EMBEDDING_UNUSABLE`;
      - a 3xx, 4xx, 5xx, a timeout or no answer → `EMBEDDING_UNAVAILABLE` with `UpstreamErrors.reason`.
        - Check the status EXPLICITLY, for example `.onStatus(HttpStatusCode::is3xxRedirection, …)` before `body(...)`. With redirects NEVER followed, the JDK client hands the 302 back as an ordinary response. RestClient's default handler treats only 4xx / 5xx as errors, so a 302 would otherwise reach the body parser and be read as `EMBEDDING_UNUSABLE` or an empty body.
      - **The time budget.** The whole question's embedding stays inside `dense.timeBudgetSeconds` (seed absent = 20 s; the key is now accepted). The budget is a deadline measured from the first batch. It is checked before each batch is sent and again after each answer.
        - An answer that arrives after the deadline is discarded. Dense is then NOT applied at all (`EMBEDDING_TIME_BUDGET_EXCEEDED`), never a partial list.
        - A batch that itself fails (timeout, status) is `EMBEDDING_UNAVAILABLE`, whatever the budget.
        - So the overrun is at most one call's connect + read timeout (2 s + 10 s). docs §5 states that bound.
      - Every failure answers 200 with BM25 passages, as today.
    - **The validator** now accepts `embedder.kind: HTTP` and `dense.timeBudgetSeconds`. `EMBEDDER_NOT_GOVERNED` compares the label and dimensions against the boot values.
    - **No fence, no screen** (D7). The texts are embedded as they are, because a vector carries no directive. An instruction-carrying question has already abstained (POLICY_BLOCK) before retrieval, so it never reaches the embedder (case S).
    - **No ledger row** (D6). Each answer's `hybrid.dense` states `remoteCalls`, `embeddedTexts` and `latencyMs`.

13. **The stub and the http cases** (new `scripts/embedding_stub.py`, on an OS-assigned port; a twin of `helix-concept-hash/1` in Python with a modes switch).
    - **The modes:**
      - `ok`;
      - `wrongdims`, `wrongcount`, `nan`;
      - `status500`, `slow` (beyond the read timeout);
      - `delay` (each answer correct but sent after a set delay BELOW the read timeout, for example 1.5 s). This is the only way to reach `EMBEDDING_TIME_BUDGET_EXCEEDED` separately from `EMBEDDING_UNAVAILABLE`: `slow` times out first and is UNAVAILABLE;
      - `redirect` (302 to a second stub that counts what it receives).
    - It counts every request and every input text.
    - **Stack C** is `H.Stack(["decision"], …)` with `provider=http`, the endpoint the stub on `127.0.0.1`, a label and dimensions matching a maker-checker record of kind HTTP.
    - **Stack D** is the same, but the endpoint host is `second_loopback()`'s, which is not on the default list.
    - **Cases on the policy library:**
      - **N.** An approved host gives `embedder.kind` MODEL, similarities computed from the stub's vectors, and the passage still cites or abstains. The stub received exactly the query and the embedded passages, and no header carries the key in a log line (read the stack's log).
      - **P.** Stack D gives `EMBEDDING_EGRESS_REFUSED`, and the second-loopback stub counted ZERO requests.
      - **Q.** `status500` / `slow` give `EMBEDDING_UNAVAILABLE`. `redirect` gives `EMBEDDING_UNAVAILABLE`, and the redirect target counted ZERO requests. `wrongdims` / `wrongcount` / `nan` give `EMBEDDING_UNUSABLE`. All are answered 200 with BM25 passages equal to case C's.
      - **R.** With `maxEmbedPerQuestion` below the pool, `skipped` equals pool + 1 − budget, and the embedded ones are the deterministic order of item 6. With a 1 s `timeBudgetSeconds` against `delay` (1.5 s), the result is `EMBEDDING_TIME_BUDGET_EXCEEDED` and BM25 only, and the stub counted exactly ONE request: the next batch was never sent. Against `slow` with a 1 s budget, the result is `EMBEDDING_UNAVAILABLE` (the precedence rule of item 12).
      - **S.** An instruction-carrying question is POLICY_BLOCK, and the stub counted ZERO texts for it.
    - **Case M on Stack C**, narrowed to what that stack holds. Stack C is config + decision only, with no gateway, risk, origination, limit or portfolio, so `figures_of_record` there would read nothing, and the status rule of case M would fail it, or pass it vacuously.
      - On Stack C, case M compares the library documents and passages, the rule packs and every master type except `HYBRID_RETRIEVAL`, each read 200, before and after cases N–S (and T).
      - The figure-of-record half of case M is Stack B's. The http embedder changes only how a ranking's vectors are made; the ranking and answer code is item 6's, exercised on Stack B. Handoff §4 says so.

14. **The air-gap check** (`scripts/airgap_check.py`, `scripts/e2e_airgap_check.py`).
    - **The check.** A new `check_embedding(env, internal, lists, rep)` is defined directly after `check_llm`, and called directly after `check_llm(env, internal, lists, rep)` in `run()`. It reports `EMBEDDING`:
      - `none` → PASS;
      - `bundled` → PASS, "in process, pinned resource";
      - `http` with no endpoint → FAIL;
      - a host that is not on `HELIX_LLM_EGRESS_ALLOWED_HOSTS`, or not loopback / declared internal → FAIL;
      - otherwise PASS;
      - an unknown provider → FAIL.
    - One docstring line goes after the `LLM_BASE_URL` lines (`:7-8`).
    - **The tests** in `e2e_airgap_check.py`:
      - the `EMBEDDING` id is in section 1's PASS set on the shipped defaults, as a NEW check after the UDIN check (`:83-85`);
      - three plants go directly after the second `LLM_BASE_URL` plant (`:94-95`): http with no endpoint; http to `https://embed.vendor.example`; http to an internal host that is not on the list;
      - one PASS case goes after the "local model on a declared internal host" check (`:135-137`): an internal host on the list.
    - `DEPLOYMENT-AIR-GAPPED.md`'s row now names `EMBEDDING`.
    - **Neighbours** (U4 common brief, co-edited files). U4 lanes a and b insert their channel checks BEFORE `check_llm(...)` in `run()` (after `:622` / `:623`). In `e2e_airgap_check.py`, U4a adds a step-1 check after the BROKER check (`:80-82`) and a plant after the EGRESS_BROKER plant (`:97`); U4b adds a plant after the EGRESS_CBS plant (`:92`). Lane d's hunks are after `check_llm(...)` (`:624`), after `:85`, after `:95` and after `:137`, so an unchanged line always separates them (`:93-94` from U4b's, `:96-97` from U4a's).
    - The U5 common brief assigns lanes c and d these two files at the anchors above (it does not keep them integrator-owned), so write the hunks on the branch. Items 12–14 are one set: the http embedder is not registered as shippable until its check and its plants are written and run locally.

15. **The policy-passage vector cache** (independent of 12–14 once they ship).
    - **Migration** `V99.8.610__u5d_retrieval_embedding_cache.sql` on BOTH lines.
      - **SQLite:** `CREATE TABLE retrieval_embeddings (id integer, embedder_key varchar(140) not null, text_sha256 varchar(64) not null, dimensions integer not null, vector varchar(40000) not null, created_at timestamp, primary key (id));`, plus `CREATE UNIQUE INDEX ux_retrieval_embeddings_key on retrieval_embeddings (embedder_key, text_sha256);`.
      - **PostgreSQL twin:** the `V99.8.450` twin's style: `id bigint GENERATED BY DEFAULT AS IDENTITY`, `text` columns, `timestamp(6) with time zone`, and the same unique index.
      - New table only, so no rows-present proof is needed. `check_migration_parity.py` must pass.
    - **What may be stored.** `embedder_key` = `label|dimensions`. The vector is base64 little-endian float32. There is NO text, subject, passage id or reference.
    - **Only `POLICY_LIBRARY` passages** are cached: published bank policy text, never borrower-side text (D8). Memory and deal-document texts are embedded per question and never stored. There is no `PersonalDataCatalog` entry: decision-service has none, and the table holds no personal data, like `ChannelDecision.java:19-24`.
    - **Writes.**
      - Write in one `tx.execute` whose FIRST statement is the `KeyedLock` bean's `lock("retrieval-embedding", <embedder key>)`, with `KeyedLock.register("retrieval-embedding")`. ONE key per embedder, never one per text: a question may write up to `maxEmbedPerQuestion` (2000) rows, and one PostgreSQL advisory lock per row in one transaction can exhaust the shared lock table (`max_locks_per_transaction` × connections).
      - Re-read, then insert the absent rows. The unique index on both lines stays the uniqueness guarantee.
      - **No HTTP inside the transaction.** The order is fixed:
        1. read the cache with no transaction open;
        2. embed the misses through item 12, still with no transaction open;
        3. only then open the one write `tx.execute`.

        A remote call inside it would hold the single SQLite connection (pool 1) and the advisory lock for up to the time budget.
      - **The label names the model.** `embedder_key` carries no model identifier (by rule). A deployment that changes the model behind the endpoint must therefore change `HELIX_RETRIEVAL_EMBEDDING_LABEL`, and the master's `embedder.label` by maker-checker. Otherwise the cache serves the old model's vectors beside the new one's. docs §5 says so.
      - On PostgreSQL, a loser's 23505 is a cache miss, never an error.
      - The bundled embedder never uses the cache (`cacheable()` false).
    - **The precedent prose.** In the same commit, `SELECTION_BASIS` (`PrecedentRetrievalService.java:97-103`) changes only its last clause, to keep it true: "…the decision and audit records carry no full-text index and no vector; the only stored vectors are the policy library's passage embeddings, which precedent selection never reads, so rationale cannot be ranked by meaning and is not." No key changes, and the handoff §6 records the changed output.
      - Three other texts say the platform holds "no vector store" and become false with this table: the `PrecedentRetrievalService` class javadoc (`:49-53`), the `RationaleDtos` javadoc (`dto/RationaleDtos.java:14`) and `docs/FEATURE-COVERAGE.md:102` ("there is no full-text index and no vector store in the platform"). Correct the two javadocs in the same commit (comments only, no output change). `FEATURE-COVERAGE.md` is a shared file: propose the `:102` wording in handoff §9 for the integrator. `docs/ROUND-2-REBUILD.md:129` is a historical record and stays.
    - **Suite case T** (Stack C):
      - the same question twice: the second embeds only the query (the stub counts 1 text);
      - `retrieval_embeddings` in Stack C's `decision.db` (read-only `sqlite3`) holds exactly the sha256 of the policy passages embedded, and no hash of a memory or deal-document text, nor of the question;
      - `e2e_rationale_precedent`'s two prose checks still hold on the new text.
    - **Not proven here.** The two-instance PostgreSQL proof of the lock is a follow-up in `e2e_postgres_profile` (handoff §7).

### Tier 3

16. **Hybrid in the decision-memory entry search** (`DecisionMemoryService.search`, rank at `:214`). It is the same engine, at entry level, feature `DECISION_MEMORY`, with the `RANKED · BM25` badge at `DecisionMemory.tsx:139`.
    - Cut first. U3 lane b does NOT edit `DecisionMemoryService.java`: its "Do not touch" list names it, and its OWN_UNIT scope lives in `DecisionMemoryScope.java`. But U3b changes what `pool()` (`:105-138`) returns, and this search ranks that pool. If you build it, touch only `:214-227`, never `pool()`, and run case U again after U3b merges.
    - Add suite case U: the entry order equals the twins, scope is held, and figures are unchanged.
17. **Browser check** `frontend/e2e/hybrid_retrieval_ui.mjs` (stack-free, seeded responses). With no `hybrid`, the three panels render the cut's badge and columns. With APPLIED they render the Found-by column and the note. It is not in `run_regression.py`.

## Suites

- `e2e_hybrid_retrieval` (new): Tier 1 cases A–M; Tier 2 cases N–S and T.
- Edited (Tier 2 only): `e2e_airgap_check` (item 14; the section-3 AI-BOM check is Tier 1, item 8).
- Not edited: `e2e_policy_library`, `e2e_decision_memory`, `e2e_cross_lingual` and `e2e_rationale_precedent`. Each must stay green unchanged. They run with embedding `none`, and on `run-all.sh` the provider is `none`.

## Shared files: lane d's anchors

| File | Anchor | Edit |
|---|---|---|
| `helix-common/.../retrieval/HybridRetrievalPolicy.java` | new | grammar (item 2) |
| `config-service/.../service/AiMeasurementMasterValidator.java` | after the `else if (EVAL.equals(t))` branch (`:47-49`) | one `else if` (item 2) |
| `config-service/.../seed/HybridRetrievalSeeder.java` | new, `@Order(59)` | item 3 |
| `frontend/src/pages/Masters.tsx` | directly after `{ key: "EVAL_ACCEPTANCE", …` (`:159-160`) | one entry |
| `decision-service/.../service/PolicyRetrieval.java` | `rank(…, tokenizer)` body (`:170-210`) | extract `scored`, rank unchanged in effect |
| `decision-service/.../service/PolicyAnswerService.java` | the rank call `:126-128`; `retrievalInfo` use after `:136` | one call; `hybrid` only when non-null |
| `decision-service/.../service/DecisionMemoryAnswerService.java` | `:107` only | one call |
| `decision-service/.../service/DealDocumentQaService.java` | `:168-170` | one call |
| `decision-service/.../retrieval/*` | new package | items 4–6, 12, 15 |
| `decision-service/src/main/resources/retrieval/concept-lexicon-v1.json` | new | item 5 |
| `frontend/src/pages/PolicyLibrary.tsx` | `:82-94`, `:100`, `:144-147` | item 9 |
| `frontend/src/pages/DecisionMemory.tsx` | `:276`, `:285` (and `:139` only for item 16) | item 9 |
| `frontend/src/pages/doc-translation.tsx` | `:246-247` | item 9 |
| `scripts/ai_bom.py` | after `def cassettes()`; after `"cassettes": cassettes(),` | item 8 |
| `scripts/e2e_airgap_check.py` | after `:274`; (T2) after `:83-85`, after `:94-95`, after `:135-137` | items 8, 14 |
| `scripts/airgap_check.py` (T2) | after `def check_llm`; after `check_llm(env, internal, lists, rep)` in `run()`; docstring after `:7-8` | item 14 |
| `scripts/run_regression.py` | directly after `("e2e_cross_lingual", …)` (`:285`) | register the suite |
| `docs/DEPLOYMENT-AIR-GAPPED.md` | after the `:18` row; `:145` row | item 11 |
| `docs/HTTP-CLIENT-INVENTORY.md` | regenerated | items 4, 12 |
| `PrecedentRetrievalService.java` (T2) | `SELECTION_BASIS` last clause (`:101-103`); the class javadoc (`:49-53`) | item 15 |
| `decision-service/.../dto/RationaleDtos.java` (T2) | the javadoc sentence (`:14`) | item 15 |
| decision `db/migration{,-postgres}/V99.8.610__u5d_retrieval_embedding_cache.sql` (T2) | new | item 15 |

## Do not touch

- `CitedAnswerCheck.java`, the `PolicyRetrieval` constants / tokenizers / gate, and every `draft` method and system prompt in the three services.
- `DecisionMemoryScope.java`, `DecisionMemoryService.pool()` and any scope code (U3 lane b). `CompanyIntelService.java` (U3 lane c).
- Precedent selection (`PrecedentRetrievalService` logic; only item 15's prose and javadoc), and `e2e_rationale_precedent.py`.
- helix-common `llm/` (U4 lane f): `LlmEgressPolicy` (U4 lanes a and b add channels), `GovernedLlmClient`, `LlmUsageRecorder`, `PromptFence`, `PromptSafety`, `PromptNormaliser`.
- `AiCapability`, `ProtectedAction`, `MasterController`, `MasterDataService`, `DecisionService.java`.
- The integrator's files: `CLAUDE.md`, every `application.yml`, `run-all.sh`, the compose files, `docs/DEPLOYMENT-HA-DR.md` and `.github/workflows/*`.
- Shared harnesses and suites: `e2e_smoke.py`, `_ai_safety_harness.py`, `_knowledge_harness.py` (import only), `e2e_ai_safety_boundary.py`, `e2e_base_posture.py`.
- The content-policy files, and `sbom/` (integrator regenerates).
- `screens.ts`, `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts`.
- `modules/ai-cam` (its own embedders), the FinExtract ICON template, `config/jurisdiction-packs/IN-RBI/` and `docs/JURISDICTION-PACK-IN-RBI.md` (U2 lane d).
- Any U4 lane's new channel, screen, master or route.

## Mutation proofs

Revert the guarding line, show the named case fails, restore it. Name each in handoff §4.
- **M1.** `rank` sorted by `scored` without the gate (or with `>` for `>=`) → case B (twin and golden).
- **M2.** The none path emits `hybrid` → case B.
- **M3.** The none path reads the master → case B (Stack A's proxy count is no longer zero).
- **M4.** Dense opens a closed gate → case F.
- **M5.** The capability is ignored → case H.
- **M6.** The feature list is ignored → case J.
- **M7.** The label / dimensions compare is dropped → case J.
- **M8.** The `NOT_GLOBAL` check is dropped → case K (its planted scoped-only row).
- **M9.** Any weight or `k` is a literal → case E.
- **M10.** A tie-break is changed → case E.
- **M11.** The lexicon sha check is dropped, with one lexicon term edited → the boot no longer refuses (show both).
- **M12.** The scoped pool is replaced by the unscoped one → case L.
- **M13** (T2). The egress check is skipped → case P.
- **M14** (T2). Redirects are followed → case Q.
- **M15** (T2). The vector-length check is dropped → case Q.
- **M16** (T2). The time budget yields a partial list → case R.
- **M17** (T2). The cache stores a memory text → case T.
- **M18.** The validator accepts `weights.bm25: 0` → case A (its 400 plant), and case K's planted row is no longer `HYBRID_POLICY_INVALID`.
- **M19** (T2). The budget is checked only between batches and never after an answer → case R (`delay` is no longer `EMBEDDING_TIME_BUDGET_EXCEEDED`).

## Decisions taken (conservative defaults)

- **D1.** Dense never opens the gate. The BM25 coverage gate stays the only abstention gate; a synonym-only question abstains as at `<cut>`, with no embedding computed.
- **D2.** `none` is inert. It reads no master, loads no resource and adds no key, so the shipped stack is the cut's byte for byte (case B).
- **D3.** An unreadable, absent, scoped or invalid policy means BM25 only, labelled, answered 200. The read gates nothing, and BM25 is what is in force; refusing the question would be a new failure mode.
- **D4.** Dense runs only while the feature's EXISTING AI capability is on. There is no new `AiCapability` (Q-d5).
- **D5.** Attribution is unchanged. Passages are verbatim quotes, and `audit.advisory(llmDrafted, …)` still stamps AI only for a drafted answer. The embedder's kind is shown on the answer and in the UI (Q-d3).
- **D6.** Embedding calls are not on the `llm_usage` ledger this week, because `llm/` is U4 lane f's. They are stated on each answer and its audit detail (Q-d4).
- **D7.** Embedding input is not fenced or screened: a vector carries no directive, and an instruction-carrying question abstains before retrieval.
- **D8.** The cache holds only policy-library passages: no borrower-side text becomes a stored vector, so there is no catalog or retention work (Q-d6).
- **D9.** The validator hooks into `AiMeasurementMasterValidator` (no `MasterController` field pair). On the branch a jurisdiction record is not refused at submit: it is labelled `HYBRID_POLICY_NOT_GLOBAL` on read when it is the only ACTIVE one, and it is never read while the global record is ACTIVE (case K states both). The `requireGlobal` lines that refuse it at submit and approval are proposed in §9:
  - `MasterDataService.submit`: after `com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(masterType, recordKey, jurisdiction);` (`:112`), add `com.helix.common.retrieval.HybridRetrievalPolicy.requireGlobal(masterType, recordKey, jurisdiction);`;
  - `approve`: after the same call with `m.getMasterType(), m.getRecordKey(), m.getJurisdiction()` (`:183`), the same with `m.get…`.
- **D10.** Approval is the generic maker-checker, with no MODEL_RISK gate (Q-d2).
- **D11.** The bundled embedder is DETERMINISTIC: a hashed concept lexicon, not a learned model. It finds only the synonyms it lists, and the docs say so.
- **D12.** `topK` stays each feature's constant. Only the fusion, the weights, the similarity floor, the depth and the budgets are governed.
- **D13.** `docs/HTTP-CLIENT-INVENTORY.md` is regenerated on the branch (CI checks it). `sbom/` is regenerated only by the integrator. There is no per-instance state, so there is no HA-DR §8 row. Tier 2's `retrieval-embedding` KeyedLock namespace does need a `docs/DEPLOYMENT-HA-DR.md` §4 key-map row (namespace, key shape `<embedder key>` = `label|dimensions`, the unique index `(embedder_key, text_sha256)` on both lines): propose it in handoff §9, and only if Tier 2 item 15 ships.
- **D14.** The changed outputs, all absent under `none`:
  - the `hybrid` block and per-passage `hybrid`;
  - the `retrieval.method` suffix under APPLIED;
  - the audit detail's `hybrid`;
  - Tier 2's `SELECTION_BASIS` clause;
  - the AI-BOM hashes of the three edited files (their prompt text is unchanged).
- **D15.** No policy content is seeded. The suite's content is SYNTHETIC, labelled, and names no regulator. Bank policy content arrives only by upload at the bank.
- **D16.** The seed is SHADOW-ready but `enabled:false`. A bank runs SHADOW first, by maker-checker, before ON.

## Open questions

- **Q-d1.** Should a dense match be allowed to open the gate, so that a synonym-only question is answered? That would change the abstention rule, which this lane keeps.
- **Q-d2.** Should approving `HYBRID_RETRIEVAL` with `enabled:true` need a MODEL_RISK checker? It changes which passages a credit officer sees.
- **Q-d3.** Should a PASSAGES_ONLY answer ranked with MODEL embeddings be stamped AI rather than SYSTEM?
- **Q-d4.** Should embedding calls be on the AI ledger and priced through `LLM_PRICE` once U4 lane f merges?
- **Q-d5.** Should there be a separate capability control, so that retrieval embedding can be switched off without switching off the drafted answers?
- **Q-d6.** Should the cache also hold memory and deal-document vectors? That needs a personal-data declaration and a retention rule.
- **Q-d7.** Should illustrative, synthetic policy content be authored for a jurisdiction pack (labelled as such) in a later week?

## Proposed CLAUDE.md text (handoff §9; after the bullet "**One citation rule for every cited answer**")

- **Hybrid retrieval ranks, it never answers** (U5 d, decision `retrieval/`, helix-common `retrieval/HybridRetrievalPolicy`).
  - The policy library, the decision memory's questions and the deal-documents Q&A may fuse BM25 with a LOCAL embedding (RRF), only under two keys:
    - the boot embedder `helix.retrieval.embedding.provider` (`none` as shipped | `bundled`, the pinned deterministic `helix-concept-hash/1` | `http`, an OpenAI-compatible server whose host is on the LLM egress list, redirects never followed);
    - the maker-checker `HYBRID_RETRIEVAL/DEFAULT` (global; `enabled` false as shipped; mode SHADOW | ON; the fusion method, `k`, weights, similarity floor, depth and budgets).
  - The BM25 coverage gate is still the only abstention gate: dense ranking never opens it, and every answer passes `CitedAnswerCheck` or abstains.
  - `none` reads nothing and adds no key.
  - An unreadable, absent or invalid policy, an off capability or an unmatched embedder is BM25 only, labelled, never a refusal.
  - Only policy-library passage vectors are ever stored.
  - A new feature that ranks passages reuses `HybridRetrieval.retrieve`. `e2e_hybrid_retrieval`.

## Verification notes

- Build with `clean` (helix-common changed). Check what is deployed with the CLAUDE.md `javap` recipe on `HybridRetrievalPolicy`.
- `python3 scripts/run_regression.py --list` shows `e2e_hybrid_retrieval` after `e2e_cross_lingual` and `e2e_lifecycle_rekyc` last.
- The static checks must pass:
  - `check_migration_parity.py` (Tier 2 adds one pair);
  - `gen_http_client_inventory.py --check`;
  - `check_masters_catalogue.py`;
  - `check_http_client_timeouts.py`;
  - `airgap_check.py` (shipped defaults PASS);
  - `python3 scripts/ai_bom.py | python3 -c "import json,sys; print(json.load(sys.stdin)['embedders'])"`;
  - `check_client_content.py` and the commit-message check.
- The frontend checks: `tsc`, `vite build`, the strict UI lint on the five changed TSX files (`hybrid-retrieval.tsx`, `PolicyLibrary.tsx`, `DecisionMemory.tsx`, `doc-translation.tsx`, `Masters.tsx`), every `*:selftest`, then the browser smoke, the contract sweep and the chains.
- Case B is the contract for "none is byte-identical". If it fails, stop and fix before any later tier.
- **Verifier's notes** (adversarial check against `cd91fc72`; every anchor above was opened):
  - Confirmed as stated: the `PolicyRetrieval` constants, tokens and `rank` body; `CitedAnswerCheck`; the three call sites and their capability checks; `finish` / `retrievalInfo`; no `@Transactional` on any `ask` (retrieval runs outside the write transaction); `LlmEgressPolicy` (`:52`, `:69`, blank endpoint ALLOWED `:184-186`); `HttpLlmClient.java:103-115`; `MasterController.java:122`; `AiMeasurementMasterValidator.java:36`, `:41-50`; `CommitteeMeetingSeeder` / `CommitteeMeetingPolicy` / `CommitteeMeetingPolicyClient`; `MasterDataService` `requireGlobal` lines `:112` / `:183`; `@Order(59)` free; the decision floor `V99.8.450` on both lines; the frontend anchors; `run_regression.py:285`; the airgap and AI-BOM anchors; the precedent prose and `BANNED_WORDS`.
  - Fixed: case K could not reach NOT_GLOBAL (the read prefers the global record and there is no delete), so the labels are now planted in `config.db` with a snapshot and restore, and NOT_STATED / INVALID are tested too; the golden normalisation now covers dates and normalised prompt hashes, and the integrator re-captures if U4 lane f moves it; `scored` keeps the early return; a fused-0 doc is dropped; the two stacks run one at a time, with the 900 s rule; case M checks HTTP statuses (the harness's `figures_of_record` does not) and names what it really reads, adding the portfolio book reads; the Tier 2 cache lock is one key per embedder, not one advisory lock per text; three more "no vector store" texts are kept true with Tier 2; the `commodity/` package path; the U4 airgap neighbours.
  - Residual: U4 lane f's deeper `PromptSafety.scan` may change a blocking verdict in the golden (integrator re-capture, item 1); a scoped `HYBRID_RETRIEVAL` record stays accepted and silently unread until the integrator applies the `requireGlobal` lines (D9); `sbom/` is stale until the integrator regenerates it.
- **Second adversarial pass** (against `cd91fc72`; every anchor was re-opened):
  - Re-confirmed:
    - the three call sites, their blocking filters (`PolicyAnswerService:107-116`, `DecisionMemoryAnswerService:84-92`, `DealDocumentQaService:112-120`) and their capability reads (`:149`, `:239`, `:188`);
    - none of the three `ask` paths is `@Transactional`;
    - `CitedAnswerCheck:29`, `:35`; `PolicyAnswer.java:62`;
    - `LlmEgressPolicy:52`, `:69`, `:183-186`;
    - `MasterController:122` (`aiMeasurement.validate`), `:185-193`; `MasterDataService:112`, `:183`, `:428-432`; `AiMeasurementMasterValidator:36`, `:41-50`;
    - `CommitteeMeetingSeeder` `@Order(43)`, `:46-47`; `CommitteeMeetingPolicy:43`, `:55`, `:64`, `:103`, `:109`; `CommitteeMeetingPolicyClient:35-75`; `e2e_committee_meetings.py:1239-1254`;
    - `KeyedLock:116`, `:152`, `:158`;
    - `Masters.tsx:159-160`, `PolicyLibrary.tsx:82-94` / `:100` / `:144-147`, `DecisionMemory.tsx:139` / `:276` / `:285`, `doc-translation.tsx:246-247`;
    - `ci.yml:90` / `:92`; `e2e_base_posture.py:65` (OFF_KEYS holds `enabled`), `:131-135`;
    - `AiCapability` / `ProtectedAction` lines;
    - `HelixRestClients:106` / `:111`; `decision pom.xml:82-86`; `DecisionServiceApplication:9-11`; `ChannelDecision.java:19-24`;
    - the harness anchors; `e2e_policy_library.py:201-207`;
    - `airgap_check.py:7-8`, `:161-184`, `:620-633`; `e2e_airgap_check.py:70-85`, `:88-127`, `:131-137`, `:164-165`, `:243-274`; `ai_bom.py:60-79`, `:82-88`, `:91-111`, `:128-157`;
    - `DEPLOYMENT-AIR-GAPPED.md:18` / `:145`; `run_regression.py:285`;
    - the precedent texts (`PrecedentRetrievalService:49-53`, `:97-103`; `RationaleDtos:14`; `FEATURE-COVERAGE.md:102`; `e2e_rationale_precedent.py:658`, `:681`, `:948`);
    - the decision floor `V99.8.450` on both lines; `@Order(59)` free; and no hit for `HYBRID_RETRIEVAL` / `helix.retrieval` / `RetrievalEmbedder` / `retrieval_embeddings` outside `modules/ai-cam`.
  - Fixed:
    - **BM25 weight 0.** It is now refused. With it, an open-gate question that has no dense candidate fused to an EMPTY list and abstained, which broke "the abstention rules do not change". Covered by case A, a case K plant and M18. Case E's "BM25 weight 0" leg is replaced by a skewed-weights leg.
    - **Twin determinism.** The spec now fixes `StrictMath.log`, the FNV constants, float32 components with double accumulation in index order, and the RRF summation order. Similarities are compared within `1e-9`, with the 4-dp equality outside a rounding boundary, because a bare 4-dp equality could flake on a last-bit `log` difference.
    - **UI provenance.** The embedding badge and the Found-by column only under APPLIED. Under SHADOW / NOT_APPLIED the passages are BM25's, and the badge would have claimed otherwise. The `AiBadge` MODEL branch needs the strict lint's `allow ai-badge` reason and exists only with Tier 2.
    - **Capability toggles.** They need decision's `/api/governance/ai/cache/invalidate` after the `AI_GOVERNANCE` approval (the `e2e_cross_lingual.py:209-216` pattern), or PASSAGES_ONLY / case H never happen.
    - **The time budget.** It now has a defined deadline and precedence: a failed batch is UNAVAILABLE, a late answer is TIME_BUDGET_EXCEEDED, and the overrun is bounded by one call. A new stub mode `delay` makes case R reachable (against `slow` the read timeout fires first, so the old case R could not pass). M19 added.
    - **The 3xx status.** It is checked explicitly: RestClient treats only 4xx / 5xx as errors, so a 302 would have reached the body parser.
    - **Case M on Stack C.** It is narrowed to what a config + decision stack holds; on that stack `figures_of_record` reads nothing.
    - **The cache.** No HTTP call inside the cache-write transaction. The label must change with the model (the cache key holds no model identifier).
    - **The AI-BOM.** Its http entry says the call is outside `GovernedLlmClient`.
    - **Fail-soft reads.** An invalid or unreadable policy read logs a WARN.
    - **Item 6 wording.** `scored` is verbatim except for the gate, which moves to `rank`.
    - **Tier 3.** It wrongly said U3 lane b edits `DecisionMemoryService.java`; U3b's own brief lists it under "Do not touch". `search` ends at `:254`.
  - Residual:
    - the http embedder is a second model path outside the one LLM boundary (not fenced, screened or on the ledger) until a later week moves it under `GovernedLlmClient` (Q-d4);
    - under ON with a dense weight well above the BM25 weight, the top K may hold only dense-only passages, none of which meets the coverage share. The gate still decides whether anything is answered, and every sentence still cites; docs §1 says so;
    - Tier 2 sends deal-document and memory texts to the internal embedding host, the same boundary as the drafting model (LLM channel).
