# Hybrid retrieval (week U5, lane d)

Three cited-answer features may rank their passages with BM25 **fused with a local embedding**: the policy library's
questions (F1, `POST /decision/api/policy-library/ask`), the decision memory's questions (F2,
`POST /decision/api/decision-memory/ask`) and the questions across a deal's documents (E3,
`POST /decision/api/deal-documents/{ref}/ask`). Code: decision-service `com.helix.decision.retrieval`
(`HybridRetrieval`, `HybridRetrievalPolicyClient`, `RetrievalEmbedders`, `ConceptHashEmbedder`), helix-common
`com.helix.common.retrieval.HybridRetrievalPolicy` (the master's one schema). Suite: `scripts/e2e_hybrid_retrieval.py`.

## 1. Guarantees

- **The gate is unchanged.** The BM25 coverage gate (`PolicyRetrieval.MIN_COVERAGE`, a passage must hold at least half
  of the question's distinct terms) is still the only abstention gate. A dense match never opens it: a question whose
  terms no passage holds abstains exactly as before, and no embedding is computed for it (`GATE_CLOSED`).
- **Cites or abstains.** Every drafted answer still passes `CitedAnswerCheck`: every sentence cites a passage that was
  retrieved and sent, every figure is in a passage the sentence cites, otherwise the platform abstains and the draft is
  discarded. A passage the embedding found reaches the model through the same `PromptFence.document` path as any other.
- **`none` is byte-identical.** With the boot provider `none` (as shipped) the three features run exactly
  `PolicyRetrieval.rank`: no master is read, no resource is loaded, no key is added to any answer, persisted row or
  audit event. The suite compares every answer with a golden captured from the cut before any product edit.
- **Three keys.** Fusion applies only when (1) the boot embedder is `bundled`, (2) the AI_GOVERNANCE capability
  `retrieval-embedding` is on — it ships OFF and is fail-closed: when AI_GOVERNANCE cannot be read and no earlier
  snapshot is held, it reads off — and (3) the maker-checker master `HYBRID_RETRIEVAL/DEFAULT` is enabled, lists the
  feature and names the boot embedder exactly. The feature's own drafted-answer capability (`policy-answer`,
  `decision-memory-answer`, `document-qa`) gates only the model draft; neither switch turns the other on (drafted
  answers off with retrieval on is PASSAGES_ONLY over the hybrid ranking).
- **Fail-soft.** An absent, scoped, invalid or unreadable policy or an unmatched embedder means BM25 only, labelled
  on the answer; the `retrieval-embedding` capability off (or unreadable) means BM25 byte for byte, with no `hybrid`
  block and no policy read. Either way the question is answered 200 as before. Nothing is refused because of it.
- **Nothing of record moves.** Retrieval is a pure read outside any transaction: no lock, no sweep, no write. It
  writes no figure, status, decision, library document or memory entry.

**What fusion may do.** Under `ON`, a passage only the embedding found (`retrievedBy: DENSE`, its coverage under the
gate's share) can displace a BM25 hit from the top K. With a dense weight well above the BM25 weight, every passage
shown may be dense-only. The gate still decides whether anything is answered at all, and every sentence still cites.

## 2. `helix-concept-hash/1` (normative)

The bundled embedder is DETERMINISTIC: a hashed bag of tokens and concept groups, no model, no trained weights. It
finds only the synonyms its lexicon lists.

- **Lexicon.** `decision-service/src/main/resources/retrieval/concept-lexicon-v1.json`: a header
  `{algorithm: "helix-concept-hash/1", label: "helix-concept-hash-v1", dimensions: 256, conceptWeight: 2.0,
  illustrative: true, contentNote}` and `concepts: [{id, terms: [...]}]` (64 groups of generic credit vocabulary; it
  quotes no regulator, standard or vendor and names no institution). Its sha256 is pinned in
  `ConceptHashEmbedder.LEXICON_SHA256`; with `bundled` a mismatch refuses to boot
  (`RETRIEVAL_EMBEDDER_RESOURCE_MISMATCH`, naming both hashes). Every surface term must tokenise to exactly one token
  under both feature tokenizers (`RETRIEVAL_EMBEDDER_RESOURCE_INVALID` otherwise). A changed lexicon is a new label.
- **Tokens.** The feature's own tokenizer: `PolicyRetrieval.terms` for the policy library and the decision memory,
  `PolicyRetrieval.unicodeTerms` for deal documents.
- **Features.** For each token `t`: the feature `t:<t>` with weight 1.0, and for each concept id `c` the lexicon lists
  for `t`, the feature `c:<c>` with weight `conceptWeight`.
- **Weight.** Count each feature over the text, then weight it `w × (1 + ln(count))`, with `StrictMath.log`.
- **Hash.** 64-bit FNV-1a over the feature's UTF-8 bytes (offset basis `0xcbf29ce484222325`, prime
  `0x100000001b3`). Index `Long.remainderUnsigned(h, dimensions)`; sign − when bit 63 is set, else +.
- **Accumulate** into a `double[dimensions]`, features in ascending `String` order (UTF-16 code units).
- **Normalise.** Sum of squares in index order, `Math.sqrt`, divide each component, store it as float32. A zero
  vector stays zero (similarity 0 with everything).
- **Similarity.** The dot product, accumulated in a double over the float32 components widened to double, in index
  order 0..d−1. Reported rounded to 4 dp (`similarity`) and unrounded (`similarityExact`); every comparison uses the
  unrounded value.

`scripts/_hybrid_twin.py` is a Python twin of the tokenizers, BM25, this algorithm and the fusion. Java and the twin
agree within 1e-9 (in practice to the last bit; `math.log` and `StrictMath.log` may differ in the last bit).

## 3. The master and the labels

`HYBRID_RETRIEVAL/DEFAULT`, ONE global record, maker-checker, validated at submit, bulk and approval
(`AiMeasurementMasterValidator` → `HybridRetrievalPolicy.validate`, 400 naming every problem) and again on every read:

```
{enabled, mode SHADOW|ON, embedder {kind BUNDLED, label, dimensions},
 fusion {method RRF, k 1-1000, weights {bm25 (0,10], dense [0,10]}},
 dense {minSimilarity (0,1], candidateDepth 6-500},
 features [POLICY_LIBRARY, DECISION_MEMORY, DEAL_DOCUMENTS], maxEmbedPerQuestion 1-20000, illustrative?, note? (≤ 500)}
```

The payload is closed at every level. The BM25 weight is never 0: with it, an open-gate question with no dense
candidate would fuse to an empty list and abstain. `embedder.kind: HTTP` and `dense.timeBudgetSeconds` are refused
(the http embedder is not built). Seeded (`HybridRetrievalSeeder`, `@Order(59)`) ACTIVE, global, `enabled: false`,
`mode: SHADOW`, `illustrative: true`, k 60, weights 1 / 1, floor 0.35, depth 50, the three features, 2000 embeddings
per question. The numbers are illustrative; a bank reviews SHADOW results before it switches ON.

Boot key `helix.retrieval.embedding.provider` (`HELIX_RETRIEVAL_EMBEDDING_PROVIDER`): `none` (default), `bundled`;
`http` refuses to boot `RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT`; anything else `RETRIEVAL_EMBEDDING_PROVIDER_UNKNOWN`.
A model embedder, when built, goes through the one LLM boundary (§5).

The steps, in order, and their labels (`hybrid.status` + the code that opens `hybrid.reason`):

| Step | Outcome |
|---|---|
| provider `none` | no `hybrid` block; exactly `PolicyRetrieval.rank` |
| the `retrieval-embedding` capability is off (as shipped) or unreadable | no `hybrid` block; exactly `PolicyRetrieval.rank`; no policy read |
| the gate (BM25 at depth 500) is empty | `NOT_APPLIED GATE_CLOSED`, no passage, no policy read, no embedding |
| the policy read | `NOT_APPLIED HYBRID_POLICY_NOT_STATED` (404 / no ACTIVE record), `_NOT_GLOBAL` (only a scoped record is ACTIVE), `_INVALID` (the schema refuses the stored payload; WARN logged), `_UNREADABLE` (config-service outage; WARN logged) |
| `enabled: false` | `NOT_APPLIED HYBRID_DISABLED` |
| the feature is not listed | `NOT_APPLIED FEATURE_NOT_LISTED` |
| kind / label / dimensions differ from the boot embedder | `NOT_APPLIED EMBEDDER_NOT_GOVERNED`, naming both |
| `mode: SHADOW` | `SHADOW`: BM25's top K shown, the fused ranking listed beside it as refs |
| `mode: ON` | `APPLIED`: the fused top K shown |

Embedding: the question, then the docs by BM25 score descending, id ascending, at most `maxEmbedPerQuestion − 1`
(the rest `skipped`). Dense candidates: similarity ≥ `minSimilarity`, similarity descending then id ascending, at most
`candidateDepth`. BM25 list: the gated hits, at most `candidateDepth`. RRF: `fused(d) = w_bm25/(k + rank_bm25(d)) +
w_dense/(k + rank_dense(d))`, 1-based ranks, a missing list adds nothing, the BM25 term added first; a fused 0 is dropped;
sorted by fused descending, BM25 score descending, id ascending; the top K (each feature's own constant: 5 / 6 / 6).

A scoped (jurisdiction) record is accepted by the gate this week and never read while the global record is ACTIVE;
`requireGlobal` lines for `MasterDataService` are proposed in the handoff.

## 4. The answer shapes

Only when the boot provider is not `none`, `retrieval.hybrid`:

```
{status APPLIED|SHADOW|NOT_APPLIED, reason "CODE: one sentence",
 policy {recordId, version} | null, embedder {kind, label, dimensions},
 fusion {method, k, weights {bm25, dense}} | null,
 dense {minSimilarity, candidateDepth, embedded, skipped, candidates} | null,
 denseOnly, methodLabel | null, shadow? [{ref, retrievedBy, bm25Rank, denseRank, similarity, similarityExact, fusedScore}]}
```

Under APPLIED each passage view carries `hybrid {retrievedBy BM25|DENSE|BOTH, bm25Rank, denseRank, similarity,
similarityExact, fusedScore}`. `retrievedBy` follows the gate: a passage the BM25 gate passed is `BOTH` (also a dense
candidate) or `BM25`, even when it lies below the BM25 candidate depth (its `bm25Rank` is then null); `DENSE` is only a
passage the gate did not pass, and `denseOnly` counts those and `retrieval.method` ends with ` + <methodLabel>`, for example "BM25 fused with the
bundled concept embedding (RRF k 60, weights 1 / 1)". A shadow `ref` is the passage key the feature's view already
carries (`passageId`; for deal documents `<documentId>/<blockId>`). The answer's audit event detail gains
`hybrid {status, reasonCode, policyVersion, embedderLabel, denseOnly}`. Attribution is unchanged: AI only for a drafted
answer. The UI shows the embedding badge and the "Found by" column only under APPLIED; under SHADOW and NOT_APPLIED the
passages are BM25's and the screen's own badge stands, with a one-sentence note.

## 5. The http embedder

Not built this week. `helix.retrieval.embedding.provider=http` refuses to boot, and the master refuses
`embedder.kind: HTTP`. When a model embedder is built it goes through `GovernedLlmClient`, like every other model call:
the text it sends is fenced (`PromptFence.document`) and its answer screened, each call is a row on the `llm_usage`
ledger, its call site is added to `INVENTORY` in `e2e_ai_safety_boundary.py` and its model label to the AI-BOM, its host
must be on the LLM egress channel with redirects never followed, and it runs only behind the `retrieval-embedding`
capability.

## 6. What is not done

- No `llm_usage` ledger row and no price for an embedding (the bundled embedder makes no model call).
- No stored vector of any kind: nothing is cached, so no personal-data declaration or retention rule is needed.
- No use in precedent selection (`PrecedentRetrievalService` is unchanged) and none in the decision-memory entry search.
- No learning: nothing an answer or a review says is written back into the lexicon or the master.
