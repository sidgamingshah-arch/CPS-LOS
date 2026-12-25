# U5 lane d: hybrid retrieval (handoff)

Branch `claude/ubi-u5-d-hybrid-retrieval`, cut `80885914c1bf5ffd876694b0dc70fb57743a67e4` on `product/base`. Briefs:
`docs/handoff/u5-brief-common.md` (wins where they differ) and `docs/handoff/u5-brief-d.md`. Tier 1 (items 1–11) is
built and verified. Tier 2 (items 12–15) and Tier 3 (items 16–17) are cut, and §7 says what must follow. Round 2
(the integration review of `92ea275b`) built the separate `retrieval-embedding` capability and answered every finding;
see "Round 2 — integration review" at the end.

What it does, in plain terms: a credit officer asking the policy library, the decision memory or a deal's documents a
question still gets only verbatim passages and an answer that cites them, or an abstention. When a bank switches the
new `HYBRID_RETRIEVAL` master on, switches the new `retrieval-embedding` AI capability on, and boots the embedder as
`bundled`, a passage that says the same thing in other
words can now be shown beside the keyword hits. Example: asked "What is the interest rate on the term loan?", the
deal-documents Q&A can also show "The coupon on the advance resets quarterly." Keyword search alone can never find
that sentence, because it shares none of the question's words. What decides whether the platform answers at all is
unchanged: if no passage holds half the question's words, it abstains exactly as before. As shipped (`none`, master
`enabled:false`, capability off), nothing differs from the cut, byte for byte.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1 Golden from `<cut>` | `scripts/fixtures/hybrid_retrieval_golden_none.json` (commit `91817d2`, before any product edit) | 15 results (5 scenarios × 3 features): response, persisted row, audit event and normalised prompt hashes; `capturedAt` = the cut SHA; capture refuses to overwrite without `--force` |
| 2 Grammar | helix-common `retrieval/HybridRetrievalPolicy.java`; config `AiMeasurementMasterValidator` (one `else if` after the EVAL branch) | Closed payload at every level; `mode` SHADOW / ON; `embedder.kind` BUNDLED only (HTTP and `dense.timeBudgetSeconds` refused as not built); label regex; dimensions 8–4096; RRF `k` 1–1000; `weights.bm25` > 0 (dense never opens the gate), `weights.dense` ≥ 0; `minSimilarity` (0, 1]; depth 6–500; `maxEmbedPerQuestion` 1–20000; `features` ⊆ the three, no repeats; `note` ≤ 500; `requireGlobal` (for the integrator's §9 lines) |
| 3 Seed, catalogue, posture | config `seed/HybridRetrievalSeeder.java` (`@Order(59)`); `Masters.tsx` entry after EVAL_ACCEPTANCE | `HYBRID_RETRIEVAL/DEFAULT`, global, `enabled:false`, `illustrative:true`, mode SHADOW; the seeder runs `problems` first and seeds only if absent; not declared in base posture (illustrative and off). Round 2: the seeded AI_GOVERNANCE record `retrieval-embedding` (enabled false) is SHIPPED_OFF, so it is not declared either (see the round-2 note on `u5-d.json`) |
| 4 Policy read | decision `retrieval/HybridRetrievalPolicyClient.java` (named client `decision.hybrid-retrieval.config`) | Read / NOT_STATED / NOT_GLOBAL / INVALID / UNREADABLE, each labelled `HYBRID_POLICY_*`; WARN on INVALID / UNREADABLE; fail-soft (BM25 only, answered 200) |
| 5 Embedders | decision `retrieval/RetrievalEmbedder`, `ConceptHashEmbedder`, `RetrievalEmbedders`; resource `retrieval/concept-lexicon-v1.json` (64 concepts, sha256 `582eb61f…1032`) | `helix.retrieval.embedding.provider` = `none` (shipped) or `bundled`; `http` refuses to boot `RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT`, anything else `RETRIEVAL_EMBEDDING_PROVIDER_UNKNOWN`; the lexicon is pinned by sha256 (`RETRIEVAL_EMBEDDER_RESOURCE_MISMATCH` / `_INVALID` / `_MISSING`); `helix-concept-hash/1`, 256 dimensions, deterministic, no weights trained |
| 6 Engine | `PolicyRetrieval` (`rank` now loops over a private `bm25()`, the gate decided on the unrounded values as before; new public `scored`); decision `retrieval/HybridRetrieval.java` | `none` → `PolicyRetrieval.rank`, nothing read; then the `retrieval-embedding` capability (off or unreadable → exactly `PolicyRetrieval.rank`, no block, no policy read); else the gated BM25 list first (empty → GATE_CLOSED, nothing embedded), then the policy label / HYBRID_DISABLED / FEATURE_NOT_LISTED / EMBEDDER_NOT_GOVERNED, then embed (BM25 score desc, id asc, up to the budget), dense list (similarity desc, id asc, floor, depth), RRF (BM25 term first; fused desc, BM25 score desc, id asc; a fused 0 dropped; cut at the feature's K); SHADOW shows BM25's list and states what fusion would have shown; `retrievedBy` follows gate membership (round 2) |
| 7 Call sites | `PolicyAnswerService`, `DecisionMemoryAnswerService`, `DealDocumentQaService` | One `hybrid.retrieve(…)` each in place of `rank`, before any transaction. Its capability supplier reads `AiCapability.RETRIEVAL_EMBEDDING` (round 2; before, the feature's drafted-answer capability), lazily: it is asked only once the boot embedder is not `none`. It is fail-closed twice: an exception in the read is OFF, and `retrieval-embedding` is on helix-common's default fail-closed list, so with AI_GOVERNANCE unreadable and no snapshot held it reads OFF. The drafted-answer capability still gates only the model draft. `retrieval.method` suffix, `retrieval.hybrid`, per-passage `hybrid` and audit `detail.hybrid` only when present |
| 8 AI-BOM | `scripts/ai_bom.py` `embedders()` | The bundled embedder by label, its algorithm, dimensions, resource sha256 and the Java pin; `none` as the default |
| 9 UI | new `frontend/src/pages/hybrid-retrieval.tsx`; `PolicyLibrary.tsx`, `DecisionMemory.tsx`, `doc-translation.tsx` | Only under APPLIED: a `RETRIEVAL · BM25 + CONCEPT EMBEDDING` deterministic badge (only when the answer's own `embedder.kind` is DETERMINISTIC) and a "Found by" column. A one-sentence note renders for EVERY non-null status: APPLIED (the method and the embedding-only count), SHADOW (the passages are BM25's, a fused ranking was recorded) and NOT_APPLIED (BM25 only, with the reason). With no `hybrid` block (provider `none`, or the capability off) nothing renders and each panel shows the cut's badge and columns |
| 10 Suite | `scripts/e2e_hybrid_retrieval.py`, `scripts/_hybrid_twin.py`; `run_regression.py` after `e2e_cross_lingual` | Cases N, A–M and C0 on two private stacks run one at a time (Stack A `none`, Stack B `bundled`), an independent Python twin of BM25, `helix-concept-hash/1` and RRF; 329 assertions in round 1, 384 in round 2 |
| 11 Docs | `docs/HYBRID-RETRIEVAL.md` §1–6; `docs/DEPLOYMENT-AIR-GAPPED.md` (one §1 row, the §5 AI-BOM row); `docs/HTTP-CLIENT-INVENTORY.md` regenerated; this handoff | §5 states the http contract as not built this week |

Also in the airgap suite: `scripts/e2e_airgap_check.py` checks the AI-BOM's bundled entry against the resource and
the Java pin, and (round 2) its label against the lexicon's and the seeded label, and the committed
`sbom/helix-ai-bom.json` embedders against a fresh render.

## 2. Commits

```
91817d2 U5 lane d: hybrid-retrieval suite skeleton and the provider-none golden captured from the cut
8b3196e U5 lane d: HYBRID_RETRIEVAL grammar, its validator hook, the seeder and the bundled concept lexicon
16483dd U5 lane d: hybrid retrieval engine (policy read, bundled concept-hash embedder, RRF) behind the three cited-answer call sites
3bbb94f U5 lane d: hybrid retrieval in the three answer panels (badge, Found-by column and note only under APPLIED) and the masters catalogue entry
6280076 U5 lane d: AI-BOM lists the local embedders, the airgap suite checks the lexicon pin, the air-gapped row, the inventory and the suite's registration
1788e6a U5 lane d: e2e_hybrid_retrieval cases A-M and docs/HYBRID-RETRIEVAL.md
55f6986 U5 lane d: e2e_hybrid_retrieval gains a similarity-tie deal (so a changed tie-break is caught) and states the exposures it compares
3e4b504 U5 lane d: the APPLIED retrieval badge follows the answer's own embedder kind
927124e U5 lane d: e2e_hybrid_retrieval tightened after the test-honesty review
(two handoff commits: a draft, then D23; the last commit is this handoff with the counts)
(this handoff is the last commit)
```

No fix commit was named by the integrator, so none was merged.

## 3. Migrations

None. Decision `V99.8.610` was reserved for the Tier 2 vector cache (item 15), which is cut. The whole block 610–619
is unused on every service and both migration lines, and is therefore lost. `check_migration_parity.py` passes
unchanged.

## 4. Verification

All runs were on the branch head after a `mvn -DskipTests -Dmaven.compiler.release=21 clean package`. The javap
recipe confirmed that the deployed decision-service jar embeds the helix-common holding `HybridRetrievalPolicy`.

- **Stack.** A fresh `HELIX_DATA_DIR`, then `bash scripts/run-all.sh`, and 90 s for the seeders to settle. The seeded
  `HYBRID_RETRIEVAL/DEFAULT` read back ACTIVE, global, `enabled:false`, `illustrative:true`.
- **`e2e_base_posture --live`** on the untouched stack: 31 passed, 0 failed (reference 31 / 0).
- **Full regression** (`python3 scripts/run_regression.py`, run alone on the stack): **259 suites, 21,123 assertions
  passed, 0 failed, 4,692 s (78 min), Overall PASS.** Report: `regression-reports/20261225T024136.md` / `.json`.
  - **Suites, against the reference** (256 suites, 20,639 passed, 0 failed, at `a2b8c7a4`). The cut's own list
    already holds 258 suites, adding U2 lane a's `e2e_org_routing` (109 / 0) and `e2e_org_rollups` (52 / 0). This
    lane adds one suite, `e2e_hybrid_retrieval` (329 / 0), for 259.
  - **Assertions.** The expected total is 20,639 + 109 + 52 + 329, plus the one new `e2e_airgap_check` assertion:
    21,130. The measured 21,123 is 7 fewer, from run-to-run variation in other suites' counts. No suite failed.
  - **The flaky suites.** `e2e_channel_intake_safeguards` passed in the run (83 / 0), so no rerun was needed.
    `rtl_ltr_parity` is not a regression suite.
- **The lane's own suites**, from the same run:
  - `e2e_hybrid_retrieval` 329 / 0 (103 s): case B passed against the golden captured at the cut, in commit
    `91817d2`;
  - `e2e_policy_library` 41 / 0, `e2e_decision_memory` 47 / 0, `e2e_cross_lingual` 75 / 0;
  - `e2e_rationale_precedent` 128 / 0, `e2e_airgap_check` 85 / 0, `e2e_postgres_profile` 142 / 0.
- **Frontend.**
  - `npm ci`, `tsc -b` clean, `vite build` OK.
  - The strict UI lint on the five changed files: 0 violations.
  - Every selftest passes: case 268, workbench 139, nomenclature 14, lint 194, screens 18, session 66, export 27,
    i18n 433, rtl 0 failures.
  - Against `vite` and the stack: `browser_smoke` 86 / 0 (0 page errors, 0 non-benign console errors);
    `ui_contract_sweep` 90 routes, 2,945 assertions, 0 failed (M1 included); `ui_chains` 129 pass, 0 fail, 4 skip.
- **Static guards**, all OK:
  - `check_migration_parity.py`, `check_http_client_timeouts.py`, `check_pinned_supply_chain.py`;
  - `check_masters_catalogue.py` (96 seeded types, `HYBRID_RETRIEVAL` among them);
  - `airgap_check.py` (23 checks, 0 failed), `gen_http_client_inventory.py --check`;
  - `check_client_content.py` (base mode, 0 hits), and the commit-message deny-pattern check (0 hits);
  - `ai_bom.py`'s `embedders`: the bundled entry with label `helix-concept-hash-v1`, 256 dimensions and the resource
    sha256, then `none` as the default.

**Mutation proofs.** Each mutation reverted or changed one guarding line, rebuilt decision-service (helix-common and
config-service with `clean` for M18), ran the suite, then restored the line and rebuilt. Every one failed its named
case.

| Mutation | Line changed | Expected case | Failed cases | Caught |
|---|---|---|---|---|
| M1 | `rank` returns the ungated `scored` list | B | B (golden diff, e.g. `DEAL_DOCUMENTS/abstained_uncited` passages 1 → 6), C–F, H, J–L | yes |
| M1b | `coverage >= MIN_COVERAGE` → `>` | E | E (the boundary block, coverage exactly 0.5, is no longer shown: `[2, 4, 6]` vs twin `[2, 8, 4, 6]`) | yes |
| M2 | the `none` path emits a `hybrid` block | B | B, F | yes |
| M3 | the `none` path reads the master | B | B (Stack A's proxy count is no longer 0) | yes |
| M4 | dense candidates are added when the gate is closed | F | C, F | yes |
| M5 | the capability is ignored | H | C, H | yes |
| M6 | the `features` list is ignored | J | J | yes |
| M6b | the list is ignored for DEAL_DOCUMENTS only | J | J (the new deal-documents FEATURE_NOT_LISTED check) | yes |
| M7 | the label / dimensions compare is dropped | J | J | yes |
| M8 | the NOT_GLOBAL check is dropped | K | K (the planted scoped-only row) | yes |
| M9 | weights and `k` replaced by literals | E | E (dense 0, skewed weights, `k` 10, `k` 1) | yes |
| M10 | the dense id tie-break reversed | E | E (the similarity-tie deal) | yes |
| M10b | the fused BM25-score tie-break dropped | E | E (the fused tie: `[2, 4, 8, 6]` vs twin `[2, 8, 4, 6]`) | yes |
| M10c | the embed-order id tie-break reversed | E | E (the `maxEmbedPerQuestion 6` run: `[2, 8, 6]` vs twin `[2, 8, 4]`) | yes |
| M11 | the lexicon sha check dropped, one lexicon term edited | boot | shown by demonstration (below) | yes |
| M12 | the scoped memory pool replaced by the unscoped one | L | L | yes |
| M18 | the validator accepts `weights.bm25: 0` | A, K | A (its 400 plant), K (the planted row is no longer `HYBRID_POLICY_INVALID`) | yes |

M13–M17 and M19 belong to Tier 2 and were not run, because what they guard was not built.

M11 is a demonstration, not a suite case. The suite cannot see it: the twin reads the lexicon from the working tree,
so an edited lexicon with the check dropped agrees with itself. Three steps were shown:
- the pinned resource loads;
- with one term edited, loading fails `RETRIEVAL_EMBEDDER_RESOURCE_MISMATCH`;
- with the check dropped as well, the edited lexicon loads.

M1, M2–M10 and M12 ran on the suite before the test-honesty fixes; M1b, M6b, M10b and M10c ran after them. The checks
M1–M12 failed are unchanged by those fixes.

**The book reads.** The fixture books 0 exposures, so case M's portfolio reads (`/portfolio/api/portfolio/exposures`
and `/summary`, each 200) compare the book as it stands. There is no ECL check, and none is claimed. Case M's
non-vacuity is proved for the rating and the decided history only. `figures_of_record`'s pricing, capital, covenant,
proposal and limit reads do not check their HTTP status (the shared harness, which this lane imports only).

**What did not run.** The Tier 2 cases N–S, the http embedder's boot refusals (it is refused at boot as not built),
and the Tier 3 browser check `hybrid_retrieval_ui.mjs`.

## 5. Independent review

Three reviewers ran: a backend lens, a frontend lens and a test-honesty lens. None of them wrote the code, and each
read the diff `80885914..HEAD` through git only. They ran as separate agents rather than a Workflow: a Workflow needs
the user's opt-in, and nobody is watching this session. Each finding was then checked against the code before it was
acted on, which stood in for the adversarial verifier.

- **Backend:** no defects. It confirmed:
  - `none` is unchanged, and the `rank` refactor is semantically identical;
  - the coverage gate is the only abstention gate;
  - the read is fail-soft and every result is deterministic (no `HashMap` iteration reaches an output);
  - the retrieval path has no transaction, lock or write;
  - the edge cases are safe (budget 1, empty texts, dense-only hits, unique ids).
- **Frontend:** no defects. Its two notes:
  1. The note texts are English only (no `ar:` namespace this week, as the common brief says).
  2. The APPLIED badge assumed the bundled embedder. Fixed in `3e4b504`: it now follows the answer's own
     `embedder.kind`.
- **Test honesty:** findings and fixes:

| Finding | Verdict | Fix |
|---|---|---|
| M10: only the dense tie is exercised; the fused and embed-order tie-breaks are not, and every BM25 list holds one passage | confirmed | Case E's tie deal gains a fourth document. It holds a block at exactly coverage 0.5 (BM25 rank 2, below the similarity floor) whose fused score ties a dense-only block's exactly, so the BM25-score tie-break decides. A `maxEmbedPerQuestion 6` run embeds two zero-score blocks chosen by id. Non-vacuity checks show each tie exists. M10b and M10c are now caught |
| M11 has no suite case | confirmed | stated as a demonstration above |
| M1's `>` variant is not caught, and the twin gated on rounded values while the Java gates on unrounded ones | confirmed | the twin now gates on unrounded values; the boundary block catches M1b |
| Case G does not prove the citation check ran | confirmed | each bad draft must abstain MISSING_INFORMATION, with the rule's own failure text in the reason (no citation / `[P42]` not retrieved / the figure not in the passage) |
| Case M non-vacuity is partial | confirmed | stated honestly in §4; the shared harness is import-only |
| Case B: `capturedAt` only truthy, the result count unasserted, and nothing proves the proxy is on Stack A's path | confirmed | `capturedAt` must equal the cut SHA and the golden must hold 15 results. New positive control: the proxy saw decision-service's config requests during the run |
| Case J checks FEATURE_NOT_LISTED only for POLICY_LIBRARY | confirmed | DEAL_DOCUMENTS is unlisted too (M6b now caught) |
| Case L has no counterfactual for rejected / superseded / quarantined | accepted as stated | the own-book check (M12) does have one |
| Smaller points (substring match, a loose `or has_key`, the budget never exercised) | partly fixed | the budget is exercised now; the others are noted |

**The co-edited hunks.** Each anchor is quoted as text:
- `scripts/run_regression.py`: one entry after `("e2e_cross_lingual",    "Cross-lingual document AI (E3; …`.
  `e2e_lifecycle_rekyc` is still last.
- `scripts/ai_bom.py`:
  - `def embedders():` after the end of `def cassettes():`, before `def aicam_templates():`;
  - `"embedders": embedders(),` after `"cassettes": cassettes(),`.
- `scripts/e2e_airgap_check.py`: one hunk (three checks after round 2) after
  `check("the no-learning statement is part of the AI-BOM", "No autonomous learning" in bom.get("learning", ""), "")`;
  no import hunk (`hashlib` was already imported).
- `docs/DEPLOYMENT-AIR-GAPPED.md`:
  - one row after `| LLM egress allow-list | \`localhost,127.0.0.1,::1\` | loopback + the internal model host only | \`EGRESS_LLM\` |`;
  - the `sbom/helix-ai-bom.json` row of §5 gains "the local retrieval embedders, by label, with the bundled
    resource's sha256".
- `frontend/src/pages/Masters.tsx`: one entry after the EVAL_ACCEPTANCE entry, whose note line reads
  `note: "One record per evaluation metric; the evaluation harness reads its pass marks from here. Shipped values are illustrative." },`.
- `config-service/…/AiMeasurementMasterValidator.java`: one `else if` after `eval(recordKey, p);`.
- `docs/HTTP-CLIENT-INVENTORY.md`: regenerated (the one new named client).

## 6. Decisions taken

The brief's D1–D16 stand as written, with these readings:
- **D1:** dense never opens the gate. The grammar enforces it: `weights.bm25` must be > 0.
- **D2 / D14:** under `none`, every output is the cut's byte for byte (case B against the golden).
- **D13:** in round 1 `sbom/` was not regenerated. Round 2 regenerated it (`scripts/build_sbom.py --skip-maven`, as
  the integrator asked): the AI-BOM gains the `embedders` key and the `retrieval-embedding` capability, and the three
  answer services' prompt-site hashes change because they are hashed per whole file, although no prompt text did. The
  frontend SBOM is unchanged; the Maven SBOM was not re-rendered (no dependency changed).
- **D14:** the changed outputs, all absent under `none`:
  - the `hybrid` block and per-passage `hybrid`;
  - the `retrieval.method` suffix under APPLIED;
  - the audit `detail.hybrid`;
  - the AI-BOM `embedders` key;
  - the three files' AI-BOM hashes.
  - The `SELECTION_BASIS` change was Tier 2 and is not made: no vector is stored, so the precedent prose stays true.

Taken on this branch, each the more conservative choice:
- **D17:** per-passage `similarityExact` is added beside the brief's `similarity` (4 dp). It is the unrounded value,
  so the suite compares within 1e-9 instead of guessing at a rounding boundary. It is display data only.
- **D18:** the gate is decided inside `PolicyRetrieval.bm25()` on the UNROUNDED score and coverage, exactly as `rank`
  decided it at the cut; `scored()` returns the rounded hits. The suite's twin now does the same.
- **D19:** the embedding budget orders candidates by the ROUNDED BM25 score (the value shown), then id. This matches
  `rank`'s own sort.
- **D20:** the tie, boundary and budget fixtures sit on their own deal (Epsilon) and run last, so they move nothing
  that the other cases compare.
- **D21:** the APPLIED badge names the concept embedding only when the answer's own `embedder.kind` is DETERMINISTIC.
  Otherwise the panel keeps its own label rather than claim a provenance.
- **D22:** Tier 2 and Tier 3 are cut whole (§7), so no switch can be set ON without its safety net:
  - `http` refuses to boot;
  - the validator refuses `embedder.kind: HTTP` and `dense.timeBudgetSeconds`;
  - the air-gap scripts carry no `EMBEDDING` check, because there is no such egress.

- **D23 (built in round 2, as the integrator chose).** Meaning-based ranking has its own AI_GOVERNANCE capability,
  `retrieval-embedding` ("Meaning-based (embedding) passage ranking beside BM25 — ranks, never answers"), shipped OFF.
  Exactly what holds, each with its proof in the suite:
  - **Shipped OFF.** `AiCapability` gains a per-capability `defaultEnabled()` (true for every existing capability, so
    their records and resolved views are unchanged; false for this one). `MasterSeeder` seeds the AI_GOVERNANCE record
    with that default, and `AiGovernanceClient.resolveFrom` / `flag` and the config `AiGovernanceController`'s resolved
    fallback use it when no record governs the capability. Case C0 reads the seeded record (`enabled: false`) and the
    resolved view (only this capability off). `e2e_base_posture` classes the record SHIPPED_OFF, so it is NOT declared in `in-force.d` (a declaration may name
    only an in-force seed; `u5-d.json` was added, failed `--live` as stale, and was removed).
  - **Fail-closed.** `retrieval-embedding` is on the default `helix.ai-governance.fail-closed-capabilities`, so with
    AI_GOVERNANCE unreadable and no snapshot held it reads OFF, and an exception inside the read is OFF too. Case H's
    fail-closed step: decision's governance cache invalidated, AI_GOVERNANCE answering 503, every answer is BM25 with no
    `hybrid` key and no policy read.
  - **OFF is BM25 byte for byte.** The engine reads the capability right after the `none` check and BEFORE any policy
    read. Off, it returns exactly `PolicyRetrieval.rank(...)` with `hybrid == null`: no block, no audit key, no note,
    no config read. Under `bundled` with the capability off, every answer, persisted row, audit event and prompt hash
    equals Stack A's golden UN-stripped (cases C0 and H; the proxy counts zero HYBRID_RETRIEVAL reads).
  - **Neither switch turns the other on.** The drafted-answer capability still gates only the model draft, and the
    retrieval capability only the ranking. Drafted answers OFF with retrieval ON is APPLIED, PASSAGES_ONLY, in the fused
    order. Drafted ON with retrieval OFF is the golden. Each switch's write leaves the other's AI_GOVERNANCE rows
    untouched (case H).
  - **What changed in what case C shows.** With the capability ON and the master off, case C is `HYBRID_DISABLED`
    (previously its PASSAGES_ONLY scenario read `CAPABILITY_OFF`, because the drafted-answer capability was the switch).
    The `CAPABILITY_OFF` label no longer exists.
  - **Not claimed.** The bundled embedder makes no model call, so nothing here touches `GovernedLlmClient`; a model
    embedder (Tier 2, still cut) must go through it (`docs/HYBRID-RETRIEVAL.md` §5, §7 below).
  - Mutations: reading the drafted-answer capability again in the three lambdas (R1), and dropping the key from the
    fail-closed default (R2); see the round-2 table.

- **D24 (the golden rule, round 2).** The common brief's rule governs the golden. A case B failure after another lane
  merges (for example U4 lane f's change to `PromptSafety`) is a review finding. The golden is not re-captured unless
  review decides so. If it is re-captured, that same commit also moves `CUT_SHA` in the suite to the tree it was
  captured on, because case B checks `capturedAt == CUT_SHA`. `capture()` is unchanged. The suite's docstring says the
  same.

## 7. What was cut, and what must follow

The seeder writes ONE type: `HYBRID_RETRIEVAL` (record `DEFAULT`, global, `enabled:false`, `illustrative:true`). It
is not declared in `config/base-posture/in-force.d/` because it is illustrative and off; §9 proposes a base-posture
switch line.

- **Item 12, the http embedder** (decision `retrieval/HttpEmbeddingClient.java`).
  - Scope: `provider=http` with `endpoint` / `label` / `dimensions` / `model` required (each missing one refuses to
    boot `RETRIEVAL_EMBEDDING_<NAME>_MISSING`), an optional `apikey`, a named client `decision.retrieval-embedding`
    built through `HelixRestClients` with redirects never followed, and `LlmEgressPolicy` checked on the LLM channel
    before any byte leaves.
  - Anchors: `RetrievalEmbedders` (the `http` branch now throws `RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT`);
    `HybridRetrievalPolicy` `KINDS` (add `HTTP`, and lift the `timeBudgetSeconds` refusal).
  - Assertions: cases N–S of the brief, and M13–M16 and M19.
- **Item 13, the stub:** `scripts/embedding_stub.py` on an OS-assigned port, with a modes switch (redirect, short
  vector, delay, 5xx).
- **Item 14, the air-gap `EMBEDDING` check:** in `airgap_check.py` and `e2e_airgap_check.py`, at the U5 anchors; the
  `DEPLOYMENT-AIR-GAPPED.md` row's third and fourth cells gain `http` and `EMBEDDING`.
- **Item 15, the policy-passage vector cache:**
  - decision `V99.8.610`, both lines, unique index `(embedder_key, text_sha256)`;
  - a `KeyedLock("retrieval-embedding", label|dimensions)`;
  - the `SELECTION_BASIS` clause and the two javadocs;
  - the `FEATURE-COVERAGE.md:102` wording;
  - the HA-DR §4 key-map row;
  - M17. The two-instance PostgreSQL proof goes in `e2e_postgres_profile`.
- **The separate capability (D23)** is built in round 2 (§6). What follows it is only Tier 2's: a model embedder
  goes through `GovernedLlmClient` — fenced, screened, a ledger row per call, its call site in
  `e2e_ai_safety_boundary.py`'s INVENTORY and its label in the AI-BOM, its host on the LLM egress channel with
  redirects never followed — and only behind `retrieval-embedding` (Q-d4). `http` still refuses to boot.
- **Item 16, hybrid in the decision-memory entry search** (`DecisionMemoryService.search`): the same engine, at
  entry level.
- **Item 17, the browser check** `frontend/e2e/hybrid_retrieval_ui.mjs`: stack-free, with seeded responses. With no
  `hybrid`, each panel renders the cut's badge and columns; with APPLIED, the Found-by column and the note.

## 8. Open questions for the owner

The brief's Q-d1–Q-d7 stand. Q-d1 and Q-d2 stay with the owner and neither is built. The ones that would change an
answer now:
- **Q-d1.** Should a dense match be allowed to open the gate, so that a synonym-only question is answered? Example:
  "When must a mortgage encumbrance be perfected?" abstains today when the policy says "charge … registered". Allowing
  it would change the abstention rule this lane keeps. What would change: the gate in `HybridRetrieval` step 3 would
  admit a dense candidate above a governed floor, and case F's synonym-only question would be answered, not abstained.
- **Q-d2.** Should approving `HYBRID_RETRIEVAL` with `enabled:true` need a model-risk checker rather than the generic
  second person? It changes which passages a credit officer sees. What would change: `HYBRID_RETRIEVAL` approval would
  check a model-risk role (a `ProtectedAction`, which this lane may not edit) before `masters.approve`, and case A would
  assert the refusal of an ordinary checker.
- **Q-d5 (answered and built).** Retrieval embedding has its own capability, `retrieval-embedding`, shipped OFF
  (D23). Nothing about it is open.
- **Q-d4, Q-d3, Q-d6, Q-d7.** These matter only once Tier 2 (a model embedder, a stored cache) ships.

## 9. Proposed text for the files the integrator edits

**CLAUDE.md**, after the bullet "**One citation rule for every cited answer**" (Tier 1 as shipped; the http and
cache sentences follow with Tier 2):

```
- **Hybrid retrieval ranks, it never answers** (U5 d, decision `retrieval/`, helix-common `retrieval/HybridRetrievalPolicy`).
  - The policy library, the decision memory's questions and the deal-documents Q&A may fuse BM25 with a LOCAL embedding
    (RRF), only under three keys:
    - the boot embedder `helix.retrieval.embedding.provider` (`none` as shipped | `bundled`, the pinned deterministic
      `helix-concept-hash/1`, its lexicon checked by sha256 at boot; `http` refuses to boot as not built);
    - the AI_GOVERNANCE capability `retrieval-embedding` (OFF as shipped, fail-closed; off = BM25 byte for byte, no
      policy read; separate from each feature's drafted-answer capability, which gates only the model draft);
    - the maker-checker `HYBRID_RETRIEVAL/DEFAULT` (global; `enabled` false as shipped; mode SHADOW | ON; the fusion
      method, `k`, weights with `bm25` > 0, similarity floor, depth and embedding budget).
  - The BM25 coverage gate is still the only abstention gate: dense ranking never opens it, and every answer passes
    `CitedAnswerCheck` or abstains.
  - `none` reads nothing and adds no key.
  - An unreadable, absent, scoped or invalid policy, an unlisted feature or an unmatched embedder is BM25 only,
    labelled, never a refusal. A model embedder (not built) goes through `GovernedLlmClient`.
  - No vector is stored.
  - A new feature that ranks passages reuses `HybridRetrieval.retrieve`. `e2e_hybrid_retrieval`.
```

**`MasterDataService` `requireGlobal` lines** (D9):
- `submit`, after `com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(masterType, recordKey, jurisdiction);`:
  `com.helix.common.retrieval.HybridRetrievalPolicy.requireGlobal(masterType, recordKey, jurisdiction);`
- `approve`, after the same call with `m.getMasterType(), m.getRecordKey(), m.getJurisdiction()`:
  `com.helix.common.retrieval.HybridRetrievalPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());`
- Once they are applied, case K's "a scoped record is accepted and never read" step becomes a 400 at submit. Update
  that step to assert the 400.

**`e2e_base_posture.py`** switch list: the shipped-OFF line `HYBRID_RETRIEVAL/DEFAULT enabled false`.

The AI_GOVERNANCE record `retrieval-embedding` (enabled false) is SHIPPED_OFF and needs no `in-force.d` entry. A
shipped-OFF switch line for `e2e_base_posture.py` (beside the `HYBRID_RETRIEVAL` one): `AI_GOVERNANCE/retrieval-embedding
enabled false`.

**`docs/DEPLOYMENT-HA-DR.md`:** no row. There is no KeyedLock namespace this week: the item-15 namespace
(`KeyedLock("retrieval-embedding", label|dimensions)`, §7) ships with Tier 2, which is cut.

**`FEATURE-COVERAGE.md:102`:** unchanged this week. No vector store exists, so "there is no full-text index and no
vector store in the platform" stays true.

**1800 s timeout set:** not needed. The suite measured 103 s inside the regression (98–137 s across runs), under the 900 s default.

## Round 2 — integration review

The integrator reviewed `92ea275b` against the reference (product/base report 20261225T031019 at `3bced540`: 260
suites, 20,973 passed, 0 failed). `origin/product/base` at `3c0195e4` was merged first (`b46a8c9`). Each finding below
was fixed in its own commit, or is answered with the reason it was judged wrong.

### The findings, their changes and proofs

| Finding | Change (commit) | Proof |
|---|---|---|
| D23 / Q-d5: build the separate capability | `AiCapability.RETRIEVAL_EMBEDDING` (`retrieval-embedding`), `defaultEnabled()` false, used by `MasterSeeder`, `AiGovernanceClient.resolveFrom` / `flag` and `AiGovernanceController`'s fallback; on the default fail-closed list; the three lambdas read it; the engine checks it right after `none`, before any policy read (`202d980`) | C0 (seeded off, golden UN-stripped, zero policy reads); H both ways, rows untouched, the fail-closed outage; C now `HYBRID_DISABLED`. Mutations R1, R2 |
| `u5-d.json` base-posture declaration | added in `202d980`, removed in a later commit: the record ships `enabled:false`, which `e2e_base_posture` classes SHIPPED_OFF, and a declaration naming no in-force seed fails `--live` as stale | `--live` 30 / 1 with it ("every declaration matches an in-force seed"), 31 / 0 without. This is the one point where the instruction was not followed literally; the format's rule (README: "A lane adds ONLY its own file, listing every seed it adds that is in force") decides it |
| u5d-core-5: `retrievedBy` by gate membership | BOTH or BM25 for any gated passage, DENSE (and `denseOnly`) only for an ungated one (`d35dc13`) | E's depth case: candidateDepth 6, eight gated blocks, the BM25-rank-7 block the most similar, shown BOTH, `bm25Rank` null, coverage 0.5, not counted. Mutations R3 and R4 (relabelled in round 3) |
| u5d-suite-3: the depth cut is visible | same commit | non-vacuity: 8 dense candidates over the floor unbounded, 6 at depth 6; the fused list differs with and without the cut. Mutation R12 (round 3: `candidateDepth` replaced by `GATED_DEPTH` at the dense and BM25 cuts) |
| u5d-suite-2: top K and the BM25 id tie-break | a separate deal with nine gated blocks, two byte-identical; provider none (Stack A) and bundled with retrieval OFF (Stack B) (`82ab3ac`) | ids == `T.rank(...6)`, `len == 6`, `len(T.rank(…500)) = 9 > 6`, the tied pair adjacent in ascending id order. Mutations R5 (no k cut), R6 (reversed id tie-break) |
| approval gate | case A plants a PENDING_APPROVAL row (`fusion.weights.bm25: 0`, maker `config.admin`) (`257e340`) | `config.checker`'s approval is 400 naming the field, the row stays PENDING_APPROVAL, the rows equal the snapshot once it is deleted. Mutation R7 (the approval gate skips HYBRID_RETRIEVAL; removing `aiMeasurement.validate` itself would also break submit, so the approval-only variant is the honest test) |
| u5d-suite-4: the ledger | from before C to after L (`c35ca5f`) | decision's model-call rows (84) equal the drafting requests (84), every new row a drafting capability's; during every ask the provider saw only drafting capabilities. Uploads make origination's own extraction requests (`doc-extract`, `spreading-extract`), which land in origination's ledger, so the per-ask window is used. Mutation R8 (a row per embedding) |
| u5d-suite-5: SHADOW never reaches the model | case D (`92bb89d`) | the drafted prompt's hash equals C's; `cite:<DENSE_TEXT>` abstains by the MODEL ("was not sent"), the text in no fenced passage. Mutation R9 (the fused list fed to the prompt) |
| u5d-suite-6: boot refusals, the label, the committed AI-BOM | case N; `e2e_airgap_check` compares the AI-BOM label with the lexicon's and the seeded label, and the COMMITTED `sbom/helix-ai-bom.json` embedders with a fresh render; `sbom/` regenerated (`cf623fb`) | N: `http` and `bogus` each exit non-zero naming `RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT` / `_UNKNOWN`; airgap 87 / 0. Mutation R10 (`http` resolves to `none`: the boot runs to the 240 s timeout) |
| u5d-suite-8: the WARN lines | case K reads `decision.log` (`85657b7`) | a `HYBRID_POLICY_INVALID:` WARN naming `fusion.k`, one naming `fusion.weights.bm25`, a `HYBRID_POLICY_UNREADABLE:` WARN; the planted note text absent. Mutation R11 |
| u5d-suite-9: the row check | `rec.get('row') is not None and hybrid_of(row) == h` (in `202d980`) | case C passes with the strict check |
| u5d-suite-10 | §5 now says "one hunk after the no-learning check; no import hunk" | — |
| u5d-docs-http-outside-governed-client | `docs/HYBRID-RETRIEVAL.md` §1 three keys, §3 the step and a pointer to §5, §5 a model embedder through `GovernedLlmClient` (`f53fffd`); §7 here agrees | — |
| u5d-core-2 + d23-byte-identical | D23 rewritten to say exactly what holds (§6); item 9 corrected (the note renders for every non-null status) | — |
| u5d-core-4 | §1 item 7 reworded: which capability it reads, and why it is fail-closed | — |
| minSimilarity | §1 item 2 now `(0, 1]` | — |
| golden rule | D24, the suite's docstring | `grep -n "lane f\|re-captur" docs/handoff/u5-lane-d.md` finds D24 |
| Q-d1, Q-d2 | not built; each keeps one sentence in §8 on what would change | — |

**Refuted, no action:** u5d-core-1, d23-capability-not-separate (superseded: the capability is now separate),
suite-1, core-3, as the review itself concluded.

### Mutations (round 2)

Each changed one guarding line, rebuilt the module it touched, ran the whole suite, then restored the line and rebuilt
that module again. A first pass rebuilt only the mutated module, so R6's decision change leaked into R7's run and R7's
config change into R8–R11's (extra A / top-K failures); R7–R11 were re-run with the restore build, and those runs are
the ones below.

| Mutation | Line changed | Expected | Failed cases | Caught |
|---|---|---|---|---|
| R1 | the three lambdas read the drafted-answer capability again | C0, H | C, C0, H (17 checks) | yes |
| R2 | `retrieval-embedding` dropped from the fail-closed default | H | H (the outage answers APPLIED) | yes |
| R3 | `retrievedBy` from the BM25 candidate list again | E | E (the rank-7 block DENSE, denseOnly 1) | yes |
| R4 | the gated list read at topK instead of `GATED_DEPTH` (a u5d-core-5 mutation: for deal documents topK == candidateDepth == 6, so it only drops the rank-7 block from the gate) | E | E | yes |
| R5 | `PolicyRetrieval.rank` returns every hit (no k cut) | top-K | top-K on both stacks (9 shown) | yes |
| R6 | the BM25 id tie-break reversed | top-K | top-K (the tied pair 18 before 4) | yes |
| R7 | the approval gate skips HYBRID_RETRIEVAL | A | A (approved 200, the row not PENDING) | yes |
| R8 | a ledger row per embedding | ledger | ledger (`retrieval-embedding` rows) | yes |
| R9 | SHADOW returns the fused list to the prompt | D | D (passages, prompt hash, the dense citation drafted) | yes |
| R10 | `http` resolves to `none` | N | N (the boot does not exit) | yes |
| R11 | the policy client's WARN lines removed | K | K (no INVALID / UNREADABLE lines) | yes |

### Counts

All on the branch head after `mvn -DskipTests -Dmaven.compiler.release=21 clean package`, a fresh `HELIX_DATA_DIR`,
`bash scripts/run-all.sh` and 90 s for the seeders. The integrator says the owner paused all work at 06:10 UTC; this
session did not learn of the pause until the resume, and the regression it had already queued ran from 06:52 UTC to
completion. Its results are reported as measured.

- **`e2e_base_posture --live`:** 31 passed, 0 failed (reference 31 / 0); `--selftest` 26 / 0.
- **Full regression** (`python3 scripts/run_regression.py`, run alone on the stack, 101 min): report
  `regression-reports/20261225T065209.md` / `.json` at `f986fb36`. **261 suites; 260 passed, 1 failed in the run,
  21,187 assertions passed.**
  - The one failure, `e2e_cbs_writeback` (0 / 1), never started: its private config-service could not bind its
    OS-assigned port ("Port 38777 was already in use", the free-port race between choosing a port and binding it).
    Re-run alone at once on the same stack: **173 passed, 0 failed**. No assertion of that suite failed, and this lane
    touches nothing it covers.
  - With the re-run: **261 suites, 21,360 passed, 0 failed.** Against the reference (260 suites, 20,973 passed, 0
    failed at `3bced540`): one suite more (`e2e_hybrid_retrieval`, 384 / 0), and 20,973 + 384 + 3 (the three
    `e2e_airgap_check` checks this lane adds) = 21,360, exactly.
- **The suites the integrator named**, from the same run: `e2e_hybrid_retrieval` 384 / 0; `e2e_policy_library` 41 / 0;
  `e2e_decision_memory` 47 / 0; `e2e_cross_lingual` 75 / 0; `e2e_airgap_check` 87 / 0; `e2e_ai_safety_boundary` 63 / 0;
  `e2e_base_posture` 31 / 0; `e2e_ai_telemetry` 58 / 0. The suites that read AI_GOVERNANCE records, among them
  `e2e_ai_governance` 44 / 0, `e2e_llm` 608 / 0, `e2e_ai_abstention` 52 / 0 and the rest listed in the report, all
  passed: the new capability's `enabled:false` record moves none of them.
- **Static:** `check_client_content.py` 0 hits and the commit-message deny check 0 hits before every push;
  `sbom/` regenerated with `scripts/build_sbom.py --skip-maven`.
- **Frontend:** no frontend file changed in round 2, so the round-1 browser runs stand.
- **Needs nobody's approval:** nothing in round 2 waits on an approval this session could not give.

## Round 3 — integration review

The integrator verified round 2 at `ce89da5c` and named four low items, all in the suite, the regression description
and this handoff. It accepted the declined `u5-d.json` declaration. `origin/product/base` is still `3c0195e4`, so there
was no merge. No product code changed this round; the two product mutations were built into decision-service, then
restored and rebuilt, and `git status` showed no Java change before the final run.

### The items, their changes and proofs

| Item | Change (commit) | Proof |
|---|---|---|
| u5d-r2-1: the top-K case's "no hybrid block" could not fail | `hybrid_of(body) is None and not has_key(rec, "hybrid")`: the response, the persisted row and the audit detail (`5ad2858`) | both legs pass (Stack A provider none, Stack B retrieval OFF). Mutation R13 |
| u5d-r2-2: case N's private boot inherited the environment | `_boot_env` builds it as `Stack._env` does: no inherited `HELIX_*` / `*_SERVICE_URL`, the twelve URLs pinned to one released port, `HELIX_LLM_CONFIG` set; a new check runs it on a planted base (`2e83c88`) | N's two refusals still pass; the planted-base check passes. Mutation R14 |
| u5d-r2-3: the registered description named the removed `CAPABILITY_OFF`; §9 read as if the capability were not built | `run_regression.py`'s description now states retrieval-embedding OFF = BM25 byte for byte with no policy read (C0, H), the fail-closed outage, drafted OFF + retrieval ON = PASSAGES_ONLY; §9 names the item-15 KeyedLock namespace (`8c0c2c2`) | `grep -n CAPABILITY_OFF scripts/run_regression.py` prints nothing; report 20261225T145526.md prints the new description |
| u5d-r2-4: R4 did not exercise `dense.candidateDepth` | R12 run; R4 relabelled a core-5 mutation, suite-3's row names R12 (`4d8d48e`) | R12 caught (below) |

### Mutations (round 3)

Each was put in place, decision-service rebuilt (`mvn -q -pl decision-service -am package -DskipTests
-Dmaven.compiler.release=21`) where it touched product code, the whole suite run, then the line restored and
decision-service rebuilt the same way.

| Mutation | Line changed | Expected | Failed checks | Caught |
|---|---|---|---|---|
| R13 (u5d-r2-1) | the capability-OFF return (`HybridRetrieval` step 2) adds a `NOT_APPLIED CAPABILITY_OFF` block only when the gated list exceeds topK | top-K | 1: "top-K [bundled, retrieval OFF]: … no hybrid block in the response, the persisted row or the audit detail" (384 / 1). C0 and H stayed green, as the review read: none of their fixtures has more gated hits than K | yes |
| R12 (u5d-r2-4) | `p.candidateDepth()` → `GATED_DEPTH` at the dense cut (both uses) and the BM25 candidate list | E | 4 (381 / 4): "E DEAL_DOCUMENTS [candidateDepth 6]" fused order (`[2, 4, 6, 14, 8, 10]` vs twin `[2, 4, 6, 8, 10, 14]`), its per-passage facts (`bm25Rank` 7 instead of null), its dense block (candidates 8 instead of 6), and "E depth: the BM25-rank-7 block is shown … with no BM25 candidate rank" | yes |
| R14 (u5d-r2-2, the case N environment) | `_boot_env` starts from `dict(base)` and pins no URL | N | 1: the planted-base check (`CONFIG_SERVICE_URL` stays 8081, the URLs not pinned) (384 / 1) | yes |
| R4 (relabelled) | the gated list read at topK instead of `GATED_DEPTH` | E | as round 2 | yes — now listed as a u5d-core-5 mutation |

### Counts

`regression-reports/20261225T145526.md` / `.json`, run with the integrator's named-suite runner on the committed head
`4d8d48e0`, the shared stack up (fresh `HELIX_DATA_DIR`, `run-all.sh`, 90 s for the seeders): **2 suites, 558 passed,
0 failed, Overall PASS.**
- `e2e_cbs_writeback` **173 / 0**, equal to the product/base reference report 20261225T031019 at `3bced540`. It
  started its private stack this time; round 2's start failure (a free-port race) did not recur.
- `e2e_hybrid_retrieval` **385 / 0**: round 2's 384 plus the one planted-environment check in case N (u5d-r2-1
  tightened an existing check and added none).
- The integrator's post-merge regression is the record for every other suite.

Nothing this round waits on an approval.
