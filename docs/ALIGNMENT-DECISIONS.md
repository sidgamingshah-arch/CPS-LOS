# Four-product alignment — decisions of record

Helix, FinExtract, AI CAM and Auto-scoring are converging. The seams between them were mapped
earlier in this programme; four of the open questions have now been **decided by the repo owner**
and are recorded here before any code is built on them, so a later reader can tell a decision from
a default.

Three of the seven remain open and are listed at the end.

---

## D-A1 — A model-derived figure may reach a figure of record only through a human adoption, and that adoption may be made **per batch**

**Decided: adoptable in bulk, per batch.**

A named human adopts a whole FinExtract batch in one governed act rather than field by field. The
machinery already exists and is already asserted — `ModelEngine`'s recommendation path holds
machine-sourced values out of the scored set, withholds the composite while any is unadopted, and
bars the adopter from confirming the composite they fed.

**What this decision trades, stated plainly.** Per-batch adoption records that *someone accepted
four hundred numbers*, not that *someone checked this one*. That is a weaker claim than per-figure
adoption and the trail must not dress it up as the stronger one. So the implementation obligation
that comes with this decision is:

* the adoption event names the BATCH and its size, and says in terms that it is a batch acceptance;
* every figure carries its batch's adoption reference, so a reader of any single figure can see it
  was accepted as one of N rather than individually;
* the adopter is still barred from confirming anything the batch feeds — bulk adoption changes the
  granularity of the act, not its segregation of duties.

Rejected alternative worth recording: *trusted source, audited only*. It was the cheapest and would
have ended the property the e2e asserts today — that no model output reaches an authoritative figure
without a named human. That property is the product.

---

## D-A2 — origination-service remains the SOLE owner of period length and annualisation

**Decided: origination stays sole owner.** FinExtract supplies raw periods; origination computes
`periodMonths` and the annualisation factor exactly as it does now.

This preserves a property the platform already depends on in two places: the rolling-TTM path scales
origination's own `annualisedValues` rather than reconstructing a factor, and `ModuleSourceResolver`
quotes the ratio set origination published rather than re-deriving it. A second owner of the factor
would make both of those a guess about which owner was right.

FinExtract's own period figures become INPUTS, not answers. Where they disagree with origination's,
that is data to surface, not a figure to choose between — and nothing in this decision authorises
silently preferring either.

---

## D-A3 — FinExtract's chart of accounts is authored as a governed `FINANCIAL_TEMPLATE`

**Decided: FinExtract authors a FINANCIAL_TEMPLATE.**

Rather than a new concept, FinExtract's chart becomes a master record in config-service and inherits
the machinery that already exists around templates: maker-checker with SoD, the payload gate that
refuses a formula which would silently resolve to 0, `StandardRatios`' undefined-denominator rules,
and the authoring validator. No mapping layer, and no second vocabulary to drift.

Rejected alternative worth recording: *a mapping layer at the seam*. It ships fastest and it is the
wrong shape here — a mapping between two charts of accounts drifts, and drift in a chart of accounts
is a **wrong figure**, not a wrong label.

The known cost: FinExtract's chart must be expressible in the template grammar. Where it is not,
that is a gap to report against the grammar — not a reason to keep a private chart.

---

## D-A4 — build the FULL shared identity spine

**Decided: full shared identity spine**, not the minimal step.

The minimal option on the table was "take CAM's one additive column now, leave Workbench alone, and
write FinExtract's scoping question down". The owner chose the complete spine instead, so obligor
identity is unified across all four products.

**This is the largest single change in the programme and must not be started blind.** It touches
every product's persistence, and Helix alone resolves obligor identity through
`Counterparty.groupId` / `CounterpartyGroup`, the dedup and negative-check masters, the
`SourcedProfileField` provenance rows and the initiation lifecycle. The next step is therefore a
written scope — what identity means in each product, which product owns a minted identifier, what
happens to the identifiers already issued, and what the migration does to rows that exist — and not
a first commit.

Recorded as the decision; the scope is the deliverable that follows it.

---

## Decided (owner, 2026-12-02): the three that were still open

The owner answered all three. The scope, order and open questions of each are in
[`FOUR-PRODUCT-MERGE-PLAN.md`](FOUR-PRODUCT-MERGE-PLAN.md); none is built yet.

* **Audit → ONE trail, by ingress.** The other products' audit events land in Helix's append-only trail, and each
  keeps its source's own attribution. The constraint this programme learned still binds: an event's `actorType` must
  be a fact about what happened on that run. An ingested event therefore carries the source's actor string verbatim
  and is never stamped HUMAN unless the identity maps to a CPS person (the D-A4 identity spine); a source that records
  no actor type is not given one by guesswork.
* **OCR / LLM → ONE provider boundary** shared by the four products. KNOWN-DEFECTS D5 makes the order binding: the
  recorded-provider lane comes FIRST, so that the one boundary is exercised under a real-shaped provider before the
  modules are pointed at it. Consolidating with no recorded lane would widen a surface nothing exercises.
* **Front ends → MERGE** into Helix's one SPA. Helix's governance vocabulary (`AiBadge` / `HumanBadge` /
  `DeterministicBadge` / `GovFlow` / `ProvenanceBadge`) is the part that survives: every merged screen states which
  outputs a model touched from the object's own flag, under `docs/UI-CONTRACT.md` and its lint.

---

## Replacement decisions (owner, 2026-11-19): your products replace Helix's counterparts

- **Auto-scoring → answers only.** Auto-scoring (AI-Model-scoring) supplies the per-question answers with evidence and citations behind Risk Lab's auto-score. A named human adopts each answer. Helix's deterministic rating engine stays the grade of record.
- **AI CAM → Helix figures go in as input.** Helix passes its figures of record to AI CAM as input. Sections that are purely figures stay deterministic, rendered by Helix and never re-typed by a model. AI CAM writes the narrative around them.
- **Built-ins → offline fallback (owner revised the same day).** The imported module is the primary path. Helix's existing counterpart stays only as the offline fallback when the module is unreachable. The fallback is clearly labelled and audited as such (SYSTEM / modelCall=false), never presented as the module's output.
- **FinExtract basis → the analyst picks per deal.** The person adopting a FinExtract run as a batch (D-A1; one run is one batch) chooses consolidated or standalone. The choice is recorded with the adoption.

Blockers found in the products themselves, to be fixed upstream or with a thin sidecar:
- Auto-scoring only accepts requests from localhost and uses session-cookie sign-in with CSRF.
- AI CAM's gateway uses port 8080, which is Helix's.
- None of the three accepts Helix's user identity, so each records a service account. Helix's own audit trail keeps the named human.

- **Auto-scoring's configuration engine → PD modelling (owner, 2026-11-19).** Auto-scoring's configuration engine, the governed authoring of model structure, weights, grade scale and grade-to-PD calibration, is brought in for PD modelling in CPS. Read together with the "answers only" decision, CPS's deterministic engine still computes the grade and PD of record. The configuration engine becomes where the PD model is authored and versioned. Design in progress: how a published configuration enters CPS's governed MODEL_DEFINITION / RATING_PD_MAP under maker-checker and dual sign-off, and how the version is pinned on every rating.

---

## Step 2 delivered (2026-11-19): FinExtract replaces financial-statement extraction

How the decisions above are carried out in code (origination `FinExtractService`, `/api/applications/{ref}/fin-extract`):

- **Server-side pull.** Origination sends the statement to the module and reads the run itself. The browser never posts a figure, so the figures a human adopts are the figures the module produced.
- **Advisory snapshot.** A finished run becomes a READY snapshot: CPS's own hashed copy of the module's figures, mapped onto the canonical chart, with each figure's page and position. It writes no period, cell or ratio. The e2e proves a confirmed spread and its rating are byte-identical after a run is snapshotted and rejected.
- **D-A1, one run is one batch.** The adoption event names the batch and its size and says it is a batch acceptance. Every drafted cell carries `batch#<id> k/N`. The adopter is the spread version's maker, so `confirmSpread` refuses them.
- **Basis, the analyst's call.** The adopter picks STANDALONE or CONSOLIDATED. Only figures the module stated on that basis are adopted; a basis it did not state is refused (409).
- **D-A2, period length.** The module's period end is passed through; no month count is asserted. One reporting date reaches the module as an ISO date, "for the year ended …" and "as at …", and is grouped as one period by that date.
- **No silent choices.** Several module lines mapped to one spread line are summed and listed. The same module line printed twice in a period is held back as a conflict. A figure with its own unit or scale flag is held back rather than guessed. Printed derived lines (EBITDA, PBT, profit) are never adopted; they are shown beside the engine's own figure as a cross-check.
- **Offline fallback.** With the module down, the endpoints answer 502 and name Doc Intelligence's built-in extraction. The spread version that path creates is labelled DOC_INTEL, not FINEXTRACT.

**D-A3 is only partly met, and this is a decision for the owner.** The mapping from FinExtract's chart keys (`is_pl__sales_revenues`, `bs_cl__borrowings`, …) to CPS's spread lines lives in two places:
- a built-in default in `FinExtractService.DEFAULT_MAP`;
- any entry of FinExtract key shape in the governed FINANCIAL_TEMPLATE master's `extractionMap`, which is maker-checked and overrides the default.

That is a governed key map, not "FinExtract's chart **is** the template". Making the chart itself the FINANCIAL_TEMPLATE needs the template grammar to express FinExtract's full chart (about 110 lines with notes and sub-items). Until then, the default map is the drift risk D-A3 warned about, held to 17 one-for-one or leaf-to-sum entries.

Found and fixed on the way: the built-in reader double-counted short-term debt whenever a statement printed "Total borrowings" as well as the split (total debt = ST + total). It also misread three Schedule III captions: "Profit before tax" as tax, "Total non-current assets" as current assets, and "Other current assets" as current assets. The Kestrel demo case's net leverage was 1.79x because of the double count; the correct figure is 1.22x.


---

## Step 3b (config half) delivered (2026-11-19): governed PD calibration import from Auto-scoring

How "Auto-scoring's configuration engine comes in for PD modelling" is carried out in config-service (`/api/rulepacks/import/autoscoring`, design REVIEW-ASSESSMENT (f) with corrections (i)#13 and #14). Three roles, never merged: Auto-scoring authors and versions the calibration; config-service is the only activation point; risk-service stays the only engine. Nothing on this path is AI.

- **(i)#13 first.** X-Actor is required, with no default, on rule-pack draft creation and sign-off (header-less or invisible-only is 400; the old defaults invented `config.author` / `policy.officer`). Each sign-off control is a ProtectedAction: `RULEPACK_SIGNOFF_POLICY` needs POLICY_APPROVER, `RULEPACK_SIGNOFF_MODEL_RISK` needs MODEL_RISK. The roles are resolved in-process from ACTOR_ROLE (config-service has no ActorDirectory). Signer ≠ author/importer, signer ∉ the revision's upstream authors, policy ≠ model-risk. System principals and AI_AGENT holders are refused as makers and as signers. All are 403 `forbiddenAutonomy`.
- **PdCalibrationValidator on every RATING_PD_MAP draft**, imported or hand-made, at draft time (400) and again at sign-off (409): every grade of the ladder priced, no unknown key, every PD a number in (0, 1], non-decreasing as the grade worsens, D = 1.0. An imported pack also needs an explicit, total CPS-grade → source-grade map (many-to-one allowed and disclosed, never interpolated), a source that publishes PDs, and a published, non-superseded revision. Whole-pack rejection happens at draft and sign-off only; an already-active partial pack keeps per-grade behaviour and is only reported (startup WARN, `GET /api/rulepacks/pd-calibration/status`).
- **The import.** Pulled server-side, verified by fetching twice, idempotent through IngestionGuard (`SourceSystem.AUTOSCORING`, a helix-common change). It lands an INACTIVE, UNSIGNED draft whose payload keeps the flat PD map and adds the `calibration` provenance the risk half pins (`source`, `modelCode`, `revisionId`, `revisionHash`, `gradeMap`, `importedBy`, `upstreamAuthors`).
- **Stale guard.** Each version records `based_on_version` (config V2). The activating signature is 409 when the line's head has moved since, which closes the last-signer-wins revert. Pre-V2 rows fall back to version order and activation time.
- **Evidence.** The model-risk signer must record risk-service's Calibration Impact Preview before signing (`POST /api/rulepacks/{id}/preview-ack`; only an eligible model-risk signer may record it; the preview body's sha256 is stored).
- **Real source.** The real CORP_V1 revision imports with the explicit map CCC/CC/C → `C` (0.22). Auto-scoring gained one read-only route, `GET /api/models/{code}/config/{id}/cps-calibration` (analyst role, published revisions only, writes nothing).
- **Offline fallback.** With Auto-scoring down (or too old to serve the route), every import read is a 502 that names the hand path. A RATING_PD_MAP authored by hand passes the same validator and dual sign-off, and is labelled `calibrationSource: HAND_AUTHORED` with `moduleAvailable` on the trail.

**Owner decisions (REVIEW-ASSESSMENT (h) 12-22): what was taken, pending your confirmation.**

| # | Default taken | Basis |
|---|---|---|
| 12 | Jurisdiction-wide RATING_PD_MAP for phase 1. MODEL_PD_CALIBRATION is phase 2. | Stated in the brief. |
| 13 | The CPS ladder is the only target, but the ladder authority is the RATING ENGINE's (risk `MasterScale.GRADES` = AAA..C + D), not the single-checker CODE_VALUE/GRADE_SCALE vocabulary. A GRADE_SCALE that differs from it is "ladder drift" and refuses drafts and sign-offs until restored. Model ladders come in only through the explicit, total map stored as `calibration.gradeMap`. | Recommended option; ladder authority per the adversarial review. |
| 14 | SME import refused 409 (the SME scale publishes no PD; the module serves it truthfully with `publishes_pd: false`). **Flag for you:** with 12 = jurisdiction-wide, SME deals price from whatever RATING_PD_MAP is active in their jurisdiction. Activating a CORP_V1 import therefore moves SME, FI and project PDs too. "SME keeps its built-in pack" is only true while no import is active. The import response and the dialog disclose this every time. | Stated in the brief; the interplay corrected. |
| 15 | No cut-points from Auto-scoring; `MasterScale.fromScore` untouched; the package's `min_score` is display-only. | No recommendation stated; status quo kept pending you. |
| 16 | Overrides and modifiers remap through the PINNED pack. This is the risk half's job; config supplies `GET /api/rulepacks/lookup?code=&version=` (additive; `/rulepacks/drafts` also lists half-signed drafts). | Recommended option. |
| 17 | MODEL_DEFINITION version stays floating (no change). | No recommendation stated; status quo kept pending you. |
| 18 | Auto-scoring is extended now with the read-only route serving published revisions; the PD-only calibration revision kind with deterministic replay is phase 3. | Stated in the brief. |
| 19 | Auto-scoring's publish stays off the CPS path; CPS only reads, sends no role header, and the gateway keeps stripping `X-CPS-Roles`. | Recommended option. |
| 20 | No grammar extensions in this unit (phase 2b). | No recommendation stated; nothing built pending you. |
| 21 | No retroactive movement: activation touches no rating or exposure; the e2e asserts an existing rating byte-identical after activation. | Recommended option. |
| 22 | D = 1.0 always: yes. Signers distinct from Auto-scoring's author and publisher: yes. Impact preview mandatory before model-risk sign-off: yes, for EVERY inactive RATING_PD_MAP, hand-authored included, so the labelled fallback is not a weaker gate than the primary path. Consequence: while risk-service is down, no RATING_PD_MAP can complete its model-risk signature (a module outage does not block the hand path). | Recommended option, applied universally. |

**Other choices made, for you to confirm.**
- The idempotency key is `model:revisionId:revisionHash@jurisdiction/base-vHEAD/map-<sha8>`. The map hash makes a corrected map a new draft (rule-pack drafts have no withdraw), and the stale guard lets only one activate.
- For the two rule-pack sign-off actions, config-service honours the ProtectedAction enum's roles and ignores an ACTION_ROLE override (logged). An override is a single maker-checker edit and must not widen a dual-signed gate. The ACTION_ROLE records are still seeded to mirror the enum.
- The regression signers (policy.betty, modelrisk.carol, wf.policy, wf.modelrisk, and dual.control, which holds both roles so its dual-control 403 is genuine) are seeded with sign-off roles, like the e2e_100_obligors bots. They must move behind the deployment profile when P0-2c lands. demo.user gets no sign-off role; the personas policy.officer and model.risk.officer do (with logins).
- Refusal order at sign-off: identity (principal, maker, upstream author, dual control, role), then for an inactive pack the validator and source re-verification, the stale guard, and the preview gate. The stale refusal comes before the preview, so nobody records evidence for a draft that can never activate.
- The importer may be any named human (no RULEPACK_AUTHOR role yet, P0-2e). An import into a jurisdiction with no JurisdictionProfile is allowed, as for hand-made drafts.

**Still open.**
- (i)#12: MODEL_DEFINITION versions that set `ratingModelOfRecord`, carry cut-points or feed a calibration still pass a single maker-checker. Dual sign-off for them is deferred to phase 2 / 2b, together with the e2e it calls for.
- (i)#11: structure, weights and grade scale translation (phase 2b) is committed scope and not started. The grammar must first express tree paths, multipliers, `parameter_refs`, exclusive band bounds and option codes, with byte-identity tests.
- ~~P0-3c principalKind (HUMAN / SERVICE / AI_AGENT) is not built.~~ **Built.** helix-common `PrincipalKind` + `ActorDirectory.principalKind` (`fbab895`) resolve the name rule, then the ACTOR_ROLE record's declared `payload.principalKind`, then the AI_AGENT role (a declared HUMAN does not override it), else HUMAN; every service exposes `GET /api/governance/rbac/principal?actor=`. Read by: decision credit authority (`fbab895`), workflow's `ActorTypeResolver` (`0317814`) and its system-mirror close (SERVICE only, `f8c5295` / `9bdc8e1`), config rule-pack sign-off (`a86914a`, in-process), limit release (`76a215a`) and the governance-control maker / checker (`d3519f9`, in-process). Each refuses a declared SERVICE / AI_AGENT with 403 naming the kind (`e2e_rbac` §7, `e2e_decisioning` §0, `e2e_workflow` §14, `e2e_pd_calibration` B5c, `e2e_limit_sanctioned` C, `e2e_governance_posture` §1b(e)). **Not decided here:** which seeded integration identities (e.g. the `credit.officer.bot` quorum filler, KNOWN-DEFECTS refute minor 3) should be DECLARED SERVICE — that changes who can fill a committee quorum, and is an owner call.
- Upstream-author SoD compares Auto-scoring usernames (`config` for file-seeded revisions). Until the D-A4 identity spine maps them to CPS identities, a human who published there under another username is not caught.
- Re-signing a control that is already signed still overwrites the earlier signer (pre-existing, and e2e_smoke 1b depends on it for active packs).
- Rule-pack drafts have no withdraw / reject transition, so stale or refused drafts stay in the queue (shown STALE).

---

## Step 3a delivered (2026-11-19): Auto-scoring answers behind /model/suggest

How "answers only" and "built-ins → offline fallback" are carried out (risk `AutoscoringAnswerService` + `ModelEngine`, config `AUTOSCORING_MAP`, module `POST /api/cps/answers`):

- **Answers only.** risk-service asks the module for the parameters a governed map names and receives one answer per parameter with its citations (verbatim quote, document, chunk or page, source tier, whether the quote was verified against the stored text). The module runs only those parameters and stores no rating for the case; its grade and PD are never requested, never returned and never read. Its rating, recompute, publish and decision routes refuse a CPS case. CPS's deterministic engine stays the grade of record: the e2e proves the rating JSON is byte-identical through suggest, replay, adoption and confirm.
- **The same human gate.** A module answer lands as source `AUTOSCORING`, a RECOMMENDATION through the existing machinery: held out of the composite, unable to satisfy a mandatory question, unable to overwrite a human answer, `/confirm` refused (403) while any is outstanding, and the human who adopted or discarded one barred from confirming. A human answering a different value over a module answer is recorded as an override (`AUTOSCORING_OVERRIDDEN`), never as having adopted what the module proposed.
- **Governed mapping, not a code table.** `AUTOSCORING_MAP` (generic master, maker-checker) keyed by the MODEL_DEFINITION record key: the module model, which CPS document types are sent as which module doc_type, and per standalone question the module parameter and option-code → label map. Refused at submit and approve: module-sourced targets (a CPS figure of record), labels the question does not have, inverted option order, identity documents (KYC_ID, UBO), and a disagreement with an Auto-scoring link the definition itself declares (the same shape, so the map can be retired once the structure import of review (f) Phase 2b carries the link). Seeded for corporate-rating-v1 and -mfg-v1 (management quality, business profile, ESG); no SME map. Single maker-checker, not dual sign-off: the map only decides which recommendation a human sees, and every one still needs a named-human adoption and a different human's confirm. Inherited weakness, not fixed here: `MasterController` defaults X-Actor to master.maker / master.checker on header-less calls (3b-config / review (i) #13 territory).
- **Per-question fallback, labelled.** Unmapped, module silent or insufficient, option without a label, foreign citation, no sendable document, map disabled, config or origination down, module unreachable, timed out or refusing: the built-in heuristic recommends that question as `HEURISTIC` with origin `BUILT_IN`, a `Built-in fallback (<CODE>):` rationale prefix (the scorer's "no model was called" clause is never cut) and the reason on the row's run. `/model/suggest` never 502s for a module outage; the outage is on the run and on a SYSTEM `AUTOSCORING_UNAVAILABLE` event. No map at all is the legacy path byte for byte.
- **Attribution.** `MODEL_SUGGESTED` is SYSTEM/engine on every path: CPS's own step is deterministic. `AUTOSCORING_ANSWERS_RECEIVED` is AI only when the module's run called a model on that request (its client reaches a model AND a response produced a payload); a replay is SYSTEM with `replayedFromModelRun`. The module's trail names CPS's service principal (`cps-risk-service`) and the requesting CPS user; CPS's trail names the human.
- **What is sent.** Origination documents of a mapped type, with text, classification not awaiting review unless verified, de-duplicated by hash; text in ~3,000-character chunks (labelled chunks, not pages, because origination records no page breaks) so Call A's twelve-items-per-page cap does not starve a long document; a document cut at origination's 40,000-character cap is flagged. CPS knows no reporting date for a document, so none is sent and the module flags each answer citing one `recency_unverified`. Numeric parameters and the module's rating are never sent or asked for: the module refuses any parameter that is not qualitative (`not_answerable_here`).
- **The offline fixture's limits, said plainly.** The module's scripted fixture now reads sentence-level evidence and resolves its scripted citations by quote, so it answers a NEW case only where the documents carry the words it was written for: the Acme probe text (`fixtures/cps_probe.py`). On a real deal's documents, in fixture mode, every mapped question shows the built-in fallback with the module's reason. Real answers need a live provider (`AUTOSCORING_LLM=anthropic`).
- **Idempotent.** The module case id is the package hash, so the same documents, parameters and day replay the issued run (no new model cost) and say so.

## Step 4 delivered (2026-11-20, build-only): AI CAM writes the memo narrative around CPS's figures of record

- **Structured input, not a generated document** (module ADR-0054). decision-service assembles a CPS FIGURES PACKAGE (`GET /decision/api/aicam/applications/{ref}/figures-package`): every figure copied verbatim from the upstream JSON with its endpoint + JSON pointer + the source record's own timestamp, hashed (package, figures/staleness key, text). AI CAM's run takes it as `cps_input`, verifies its text hash, freezes it, sends it whole to every drafted section, and SKIPS the sections CPS names — the five figure sections (CPS renders them deterministically, plus four CPS-only figure sections) and the six it does not import (recommendation, sign-off, policy exceptions, attachments, cash-flow projections, banking relationships), so no model drafts a recommendation or re-types a figure. CPS refuses a run whose acknowledgement echo does not match (cancels it, 502, nothing persisted).
- **Narrative only, advisory, two-person.** Imported sections are `ProposalCommentary` drafts with `source=AICAM`, the module's own `drafted_offline` record as `llmDrafted`, markdown tables withheld (counted, raw-content sha kept), and only heads AI CAM's generator wrote (an in-module edit is not imported as AI CAM narrative). The requester cannot edit/approve/reject (403); the last editor cannot approve/reject (403); rejection needs a note; the legacy `/api/commentary` review/edit answers 409 for AI CAM and fallback rows (fallback review needs a named X-Actor at `/api/aicam/narratives/{id}/review`).
- **Number check, never silent.** `cps-figure-check/1` flags every narrative figure not in the package (verbatim, or rounded half-up at the printed precision in the narrative's own unit), dates and years reported apart, rating-scale tokens other than the grades of record flagged. Flags travel into the approval audit and print beneath the section in the proposal. A match means "present in the package"; attribution to the right metric is not verified.
- **Freshness.** Approving against changed figures is 409; a proposal withholds stale approved narrative with a visible note. The weave is computed in the controller BEFORE the proposal transaction (no HTTP while the single SQLite connection is held).
- **Fallback.** The built-in drafter is the labelled offline fallback (`fallback-drafts`): allowed when AI CAM is unreachable, its latest run failed, or no live (non-rejected) AI CAM narrative covers the slot; deterministic composers only, SYSTEM/engine, `modelCall=false`, `source=BUILT_IN_FALLBACK`.
- **Deviation, recorded for the owner (not silent).** The legacy `POST /api/commentary/applications/{ref}/draft` stays live (e2e_smoke §39 uses it, and modules run during the regression). Its rows are woven as before, but whenever an AI CAM memo exists for the deal the proposal labels them "built-in drafter, not AI CAM", and a fresh approved AI CAM narrative supersedes them for its slot.
- **5.8-c, single-deal proposals: closed.** `CreditProposalService`'s inline `llmNarrative` / `advisoryNarrative` no longer call a model (they return unusable, so provider-none output is byte-identical); `e2e_llm` now asserts NO model call during proposal generation in both profiles. The dead prompt code is still in the file (guarded by `INLINE_MODEL_PROSE = false`) and should be deleted with the `LlmClient` injection in a cleanup.
- **Not done in this step (open).** The **5.8-c residual for groups**: `generateForGroup` still embeds GroupInsights' possibly model-drafted narrative into a persisted combined proposal with no confirm step. The module-side memo is a working copy: an analyst could still finalise/download it inside AI CAM; CPS imports once at READY and ignores later module edits. Section treatment lives in CPS's code default plus the optional `AICAM_SECTION_MAP` master (D-A3-style drift until it moves into AI CAM's template master). The OFFLINE branch of `scripts/e2e_aicam_memo.py` runs only when the integration gate runs it with AI CAM down.

## Lifecycle round (P0-1a / P0-1b) — named open items (docs/LIFECYCLE-PLAN.md §13)

The round ships a safe default for each and records the question; none is decided here.

* **D-L2 — unevidenced stages behind a later human act — DECIDED (owner, 2026-12-03) and BUILT: option (d) for PRICING
  and CREDIT_PROPOSAL; KYC_CDD unchanged.** PRICING never had a recorded human act; CREDIT_PROPOSAL usually did not;
  KYC_CDD does not when the counterparty is unverified. The options were: (a) retire them `SKIPPED/NOT_RECORDED`, a
  labelled SYSTEM retirement behind a re-fetched human act (what `run-all.sh` runs,
  `HELIX_WORKFLOW_EVIDENCE_CATCH_UP=NOT_RECORDED`); (b) move the cursor and leave them open as listed gaps; (c) keep `OFF`,
  the shipped default (compose): the cursor waits at the first gap with `slaBasis GAP_BEHIND_ACT` and no deal shows an
  owner or stage SLA; (d) add explicit human acts (new scope). The owner chose (d): the two stages now close on evidence
  of a named person's act, like SPREAD_CONFIRM and RATING.
  - **Pricing accepted** — risk-service `POST /api/risk/{ref}/pricing/accept {pricingId?}`. A named HUMAN accepts the
    current pricing of record.
    - X-Actor required (400). Person-only: a SERVICE or AI_AGENT principal is 403 whatever roles it holds.
    - Role gate `ProtectedAction.PRICING_ACCEPT` (`pricing-accept`): **RM and CREDIT_OFFICER** (the relationship manager
      who carries the price to the client, or the credit officer over the deal). Hard and fail-closed; an ACTION_ROLE
      record may remap it.
    - 409 `NO_PRICING_OF_RECORD`, `PRICING_SUPERSEDED` (the stated pricingId was replaced by a re-price),
      `PRICING_ALREADY_ACCEPTED`, `PRICING_EXCEPTION_PENDING` (any concession on the deal still PENDING_L1 / PENDING_L2 — a
      concession records no pricing row, so the guard is per deal).
    - Per row (risk V109.18 `accepted_by` / `accepted_at`): a re-price is a new, unaccepted row. The write is a targeted
      UPDATE of those two columns, so no figure moves. `audit.human("PRICING_ACCEPTED")`.
  - **Credit proposal signed off** — decision-service `POST /api/decisions/{ref}/credit-proposal/sign-off {version?}`. A
    named HUMAN signs off the latest version.
    - X-Actor required (400). Person-only (403). The version's generator is 403 (maker ≠ checker).
    - 409 `NO_CREDIT_PROPOSAL`, `PROPOSAL_SUPERSEDED`, `PROPOSAL_ALREADY_SIGNED_OFF`.
    - Per version (decision V99.7.52 `signed_off_by` / `signed_off_at`, a targeted UPDATE): a re-generate is unsigned; the
      document never changes. `audit.human("CREDIT_PROPOSAL_SIGNED_OFF")`.
  - **Workflow** — catch-up fetchers, re-fetched from the owners: PRICING ← `PRICING_ACCEPTED` (`pricing:<id>`),
    CREDIT_PROPOSAL ← `CREDIT_PROPOSAL_SIGNED_OFF` (`proposal:<ref>:v<n>`). They are attributedTo the human, completedBy
    the SYSTEM recorder, HUMAN-only, and CREDIT_PROPOSAL also requires signer ≠ generator. The staleness rule applies
    unchanged: a sign-off older than a REFER's re-arm is `STALE_EVIDENCE`. They are not new evidence-endpoint acts: like
    RATING / SPREAD_CONFIRM, they close behind the next posted act (ROUTED / DECIDED) or the reconcile.
  - **Not changed:** routing is not gated on either act (a new owner call if wanted); KYC_CDD; the catch-up defaults
    (`OFF` shipped and compose, `NOT_RECORDED` on run-all.sh), which now decide only the gaps that remain.
  - Screens: Pricing Lab *Accept price of record*; Credit Proposal *Sign off proposal*. Test: `e2e_pricing_proposal_acts`.
  - **Defaults chosen in the build, for the owner to confirm:**
    - the pricing-accept role set (RM, CREDIT_OFFICER);
    - no role gate on the proposal sign-off (person-only + SoD, as specified);
    - the per-deal pending-concession guard;
    - accepting a below-hurdle price is allowed (it is recorded as `belowHurdle` in the audit detail).
* **Withdrawal authority — DECIDED (owner, 2026-12-02) and BUILT.** "The deal's own RM can withdraw, but there has to
  be a reassign feature in case the RM is unavailable or has left the organisation."
  - `helix.origination.withdraw.owner-only` is now **ON by default**. Only the owning RM withdraws: counterparty-service's
    RM of record (`rmId`) for the deal's counterparty. A counterparty outage is a fail-closed 502.
  - `helix.origination.withdraw.override-roles` is **empty by default**, so an RM head does not withdraw either. A head
    reassigns the counterparty instead. A non-owner gets a 403 naming the owner and the REASSIGN remedy.
  - **RM reassignment** (counterparty-service `/api/initiation/ownership/*`, migration V109). The RM of record moves only
    on an ACCEPTED transfer, and nobody decides a transfer they asked for:
    - **ASSIGN** — only the owner may hand over; the receiving RM accepts.
    - **CLAIM** — decided by the owner or an RM head, never the claimer. This closes a self-accept hole: the old rule
      let `toRm` decide, and in a claim `toRm` is the claimer.
    - **REASSIGN** — `helix.counterparty.ownership.reassign-roles`, default `RM_HEAD`.
      - A reason is required: `RM_UNAVAILABLE`, `RM_LEFT_ORGANISATION` or `PORTFOLIO_REBALANCE`.
      - The head may never name themself as the receiving RM.
      - The receiving RM must be a person holding an RM role, and accepts the reassignment.
      - It supersedes a pending transfer.
    - **Book reassignment** — every counterparty of a departing RM moves as one batch. Transfers waiting on that RM are
      superseded, and the receiving RM accepts the whole batch in one act.
  - One pending transfer per counterparty (409 `OWNERSHIP_TRANSFER_PENDING`).
  - Screens:
    - Counterparties shows **Hand over… / Claim ownership… / Reassign…** on the profile, the **Reassign an RM's book…**
      action, and an **Ownership transfers awaiting you** inbox.
    - Deal Workspace shows **Withdraw deal…**, a gate that names the owner.
  - Tests: `e2e_rm_reassignment` (53 checks). `e2e_lifecycle_hardening_origination` #407 now proves the default ON (the
    flags boot sets nothing; an RM head is refused).
  - **Workflow Tracker's Withdraw case — DECIDED (owner, 2026-12-03) and BUILT: it follows the owner rule.**
    `POST /workflow/api/workflow/instances/{ref}/withdraw` used to end the workflow process for any WORKFLOW_ADVANCE
    holder. It still ends the workflow only (the application's own status is untouched), but now:
    - `helix.workflow.withdraw.owner-only` is **ON by default** and `helix.workflow.withdraw.override-roles` is
      **empty**, as origination's. The owner is the same RM of record: origination's application → its `counterpartyId`
      → counterparty-service's `rmId`.
    - The checks, in order, all before anything is written: a named actor (403); a named **person** (403
      `forbiddenAutonomy` for a SYSTEM / AI principal, by name or by declared kind); WORKFLOW_ADVANCE (403); an ACTIVE
      instance (409); then the owner. The owner is read with no transaction open. origination or counterparty-service
      unreadable is a fail-closed 502; no deal of record, or an unknown counterparty, is 404; no RM of record is 403
      ("an RM head assigns an owner first"); anyone else, an RM head included, is 403 naming the owner and the
      REASSIGN remedy.
    - **A SERVICE caller is refused, not exempt.** No service calls this endpoint: origination's deal withdrawal
      reaches the engine as `APPLICATION_WITHDRAWN` evidence. A system principal here could only be a name typed into
      `X-Actor` (unauthenticated under `helix.security.mode=none`), and exempting it would let anyone step around the
      owner rule.
    - The trail's `WORKFLOW_WITHDRAWN` line records `withdrawAuthority` (`OWNER` / `OVERRIDE_ROLE` /
      `WORKFLOW_ADVANCE` when owner-only is off) and `owningRm`.
    - Screen: the Workflow Tracker's **Withdraw case** is a gate that names the owner before the click.
    - Tests: `e2e_workflow` §12 / §13 / §13b / §14 (a system principal and a declared SERVICE are refused; a
      non-owner, another RM and an RM head are 403 naming the owner; the owner withdraws; after an accepted REASSIGN
      the old owner is refused and the new owner withdraws; no deal of record is 404). `e2e_lifecycle_hardening_workflow`
      WD proves the 502s, the 404s, the no-owner 403 and the override role on private boots, and that the owner read
      happens before the write transaction. `e2e_workflow_engine` and `e2e_decisioning` withdraw as the RM of record.
* **Reconcile role (OPEN; extends the existing reconcile-role owner call).** `POST /origination/api/applications/lifecycle/
  reconcile` and `POST /workflow/api/workflow/evidence/reconcile` accept no status and no evidence (400
  `RECONCILE_DERIVES_STATUS` / `RECONCILE_DERIVES_EVIDENCE`) and cannot be steered; shipped, any named X-Actor may call them.
  Should they be restricted to a SERVICE principal or a named ops role?
  **Built as opt-in flags (default empty = any named X-Actor, shipped):** `helix.origination.lifecycle.reconcile-roles` and
  `helix.workflow.evidence.reconcile-roles` — when set the caller must hold one of the roles (ActorDirectory, fail-closed),
  else 403 (both hardening suites, #407).
* **`helix.gateway.refuse-service-principals` (documented, not built; owner call at P0-2c).** Under
  `helix.security.mode=none` anyone can send `X-Actor: system.decision-service`; the re-read makes such a forgery a
  reconcile, never a typed status.
