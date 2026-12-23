# Week 4 · Lane e hand-off: Theme T Islamic finance in depth (T1–T6)

Branch `claude/bdb-w4-e-islamic`, cut from `f1cd787`. No pull request was opened and nothing was merged. Every commit
below is pushed.

Tiers reached: **T1 done · T2 done · T3 done · T4 done · T5 done · T6 done.** Nothing is switched on whose safety net
is missing: the broker is unseeded and unreachable until a bank approves a record AND its host, the capital block and
the Islamic picker values ship unsigned / unscoped, and the Musharaka ratio stays Not stated until two people confirm
a term.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| T1a · the engine's Sharia vote door | workflow `WorkflowEngine.recordApprovalInTx`, `WorkflowController`, `WorkflowApproval.recorded_by` (V1.310); decision `ApprovalGateClient.recordApprovalOnBehalf` | On a stage that declares `approval.action: SHARIA_BOARD_VOTE` the engine records a vote only from a principal on `helix.workflow.sharia-vote.recorders` (default `system.decision-service`) that is a SERVICE by `principalKind`, on behalf of a named scholar (`onBehalfOf`, 400 when absent). The scholar must be a person (403 "is not a person") holding the declared action. A scholar, an unlisted service or an AI agent posting straight to the engine is 403 `SHARIA_VOTE_THROUGH_DECISION_ONLY`, naming the decision door; nothing is written. A committee stage is byte-identical, and `onBehalfOf` there is 400 `ON_BEHALF_NOT_ACCEPTED`. A week-3 row (`recorded_by` NULL) stays `uncountedEngineVotes`. |
| T1b · strict classification and the alias guard | helix-common `FacilityTypeResolver.canonicalForStrict`, `IslamicContract.ofStrict` / `compositionStrict`; config `IslamicFacilityMasterValidator` (FACILITY_TYPE_REGISTRY) | Every Islamic gate (verdict, route gate, convene, opinion, the T3 rounds, amendments, the T2 money gates and trades, T5 capital) classifies strictly: an unreadable vocabulary is 502 `FACILITY_VOCABULARY_UNAVAILABLE`, never conventional. Pricing stays cached (a price is not a gate). An Islamic contract name is never an alias, and an alias of an Islamic type must target its canonical code (400 at submit and approve). |
| T1c · Islamic picker values, scoped | config `CodeValueController`, `CodeValueReader`; origination `OriginationMasterClient.codeValueCodesStrict`; UI `CodeSelect jurisdiction`, `code-values.ts`, `deal-jurisdiction.ts`, `Deals.tsx`, `DealWorkspace.tsx` | A CODE_VALUE value may carry `jurisdictions: [..]`; an Islamic value must (400 `ISLAMIC_TYPE_UNSCOPED`). `/api/code-values?jurisdiction=` offers scoped values only there. Nothing is seeded. Channel intake skips any scoped value, so a channel cannot submit an Islamic type (section 6). The new-deal form clears a facility type when the counterparty's jurisdiction changes (review F3). |
| T2 · the commodity-broker adapter | decision `commodity/` (`CommodityMurabahaService`, `CommodityBrokerRegistry`, `CommodityBrokerHttp`, `CommodityConfirmationConnector`, `ShariaMoneyGate`, `CommodityMurabahaController` `/api/commodity-murabaha/**`), V99.8.310; helix-common `SourceSystem.COMMODITY_BROKER`, `LlmEgressPolicy` BROKER channel, `ProtectedAction.COMMODITY_MURABAHA_TRADE / _SELL`; `scripts/commodity_broker_stub.py` | Pull contract `helix.commodity-broker/1`. Purchase: a person holding the trade action, never the RM of record; only under an APPROVE / CONDITIONAL_APPROVE decision, an APPROVED Sharia verdict and a completed CAD checklist; only to an APPROVED broker record whose exact host is on the BROKER egress channel. Every refusal is audited and sends nothing. The order is recorded first, then sent with an idempotent `clientOrderId`. The broker's answer is stored in the DMS (E1 scanned) BEFORE it is parsed; confirmations land once each through `IngestionGuard`. An identical re-delivery is a REPLAY, compared at the precision a step keeps (review B3). A differing one is CONFIRMATION_DIFFERS: recorded, not applied, and the trade is FROZEN — or, on a SOLD trade, the trade keeps SOLD (review B2). Sale: confirmed ownership, a different person than the purchaser and the RM, the acceptance stored after ownership, priced only from the accepted price's deferred sale price. CAD limit release and drawdown release wait for an APPROVED verdict on every Islamic deal and for the sale on a Murabaha facility (`ShariaMoneyGate`). |
| T2 · UI | `pages/CommodityMurabahaCard.tsx` (Deal Workspace `#ws-sharia`) | Each step, its preconditions with their sources, the evidence documents, and every SoD reason before the click. Cancel is not offered once ownership passed, a later freeze included (review F5). |
| T3 · re-review as round N+1 | decision `ShariaReviewService` (`conveneAmendment`, `rereview`, `opinionLocal`, `localView`, `amendmentVerdict`, `requireAmendmentApproved`), `ShariaController`, `FacilityAmendmentService`, V99.8.311; config `SHARIA_REVIEW_POLICY` validation | Before a DECIDED decision week 3 stands (send-back + engine). After it, rounds are decision-local `sharia_reviews` rows of kind AMENDMENT or REREVIEW: one open per deal, a person holding WORKFLOW_ADVANCE convenes, quorum max(standing, 2), pinned to the price of record, the post-amendment fingerprint and the concessions. A concession approved after a review makes it STALE. An Islamic amendment proposes (week 3 refused it) and is approved only on its own APPROVED round on unmoved pins and with no live commodity trade on a Murabaha (re-checked at approve, review B1). A dissent on an amendment round blocks that amendment for good: it is not convened again (409 `SHARIA_REJECTED`) and a later round cannot override it (review B0). A dissent on a re-review rejects the deal. Under `SHARIA_REVIEW_POLICY.rereviewScholarsMustDiffer`, a scholar of the standing round is 403. |
| T3 · UI | `ShariaBoardCard.tsx`, `ShariaLocalRounds.tsx`, `ShariaAmendmentStatus.tsx` (one import, one mount in `Structuring.tsx`) | Local rounds, the standing round, the policy, the re-review action. Every reason the server applies is shown before the click: the re-review only after the credit decision (read from `GET /decision/api/decisions/{ref}`; unreadable blocks it), the post-decision convene route, the standing round's scholars under the policy, an amendment's convene on a deal review that is not APPROVED or on a live trade (review F0, F1, F2, F6). |
| T4 · the PostgreSQL proof | `scripts/e2e_postgres_profile.py` section 4j and section 6; `scripts/_islamic_fixture.py`; `docs/DEPLOYMENT-HA-DR.md` §4 | Concurrent convenes, opinions, purchases and re-reviews over two decision instances on PostgreSQL; the unique indexes refuse a duplicate round and a duplicate one-time step. The HA / DR rows for one open trade per facility, one step of each one-time kind and one open local round per deal. |
| T5 · Islamic capital | helix-common `IslamicCapitalSchema`; config `ConfigService` (draft 400, sign-off 409); risk `IslamicCapitalService` (before `capitalResults.save` in `RiskService.computeCapital`); content `islamic-finance.json`, `JURISDICTION-PACK-BH-CBB.md` | An optional CAPITAL_SA `islamic` block: MURABAHA `COUNTERPARTY`, IJARA with a stated residual share and weight, MUSHARAKA `EQUITY` weight. Absent = byte-identical. A mixed deal is 409. The content values are illustrative and unsigned. |
| T6 · the Musharaka profit-sharing ratio | origination `IslamicTermService`, `IslamicTermController`, `FacilityIslamicTerm`, V106.310; risk `IslamicPricingService` + `OriginationClient.islamicTerms` (strict); decision `ShariaReviewService.fingerprint` + `UpstreamClient.islamicTerms` | Entered by a person holding `ISLAMIC_TERM_ENTER` from a served DMS document of the application (bank + customer shares in (0, 1), at most four decimals, summing to exactly 1; any key naming "loss" 400), confirmed by another person holding `ISLAMIC_TERM_CONFIRM` (the enterer 403); only the latest ENTERED row is confirmable; a confirm supersedes the prior confirmed row; both locked past the structure lock. Pricing states the ratio with its source only from a confirmed term (else the week-3 Not stated text, unchanged); the terms read is strict (502, nothing priced). The Sharia fingerprint is `sharia-fingerprint/3` only when a term is confirmed (else `/2`, byte-identical), so a later confirm makes the review STALE. |
| T6 · UI | `IslamicContractPanel.tsx` | A stated ratio reads "Bank 65.00% · Customer 35.00%" with its source line (it used to read Not stated for an object). |
| Tests | `scripts/e2e_sharia_vote_door.py`, `e2e_islamic_vocabulary.py`, `e2e_commodity_murabaha.py`, `e2e_sharia_rereview.py`, `e2e_islamic_capital.py`, `e2e_musharaka_terms.py` (registered in that order after `e2e_islamic_finance`); `frontend/e2e/stackfree_islamic_depth.mjs` (`npm run e2e:stackfree:islamic-depth`) | Section 4. |

## 2. Commits

| Commit | What |
|---|---|
| `d29d585` | T1: the engine's Sharia vote door, strict classification, the alias guard, scoped picker values |
| `e566c34` | T1: the Islamic test fixture, `e2e_sharia_vote_door`, `e2e_islamic_vocabulary`, `e2e_islamic_finance` on the vote door |
| `83da05a` | T2: the commodity-broker adapter (V99.8.310), the BROKER egress channel, the money gates, the stub, `e2e_commodity_murabaha` |
| `1a9597d` | T2: air-gap check, integrations contract, posture row |
| `9bd35e6` | T2: the commodity Murabaha card |
| `c9e021b` | T3: decision-local rounds (V99.8.311), the amendment gate, the UI |
| `1b34e59` | T4: the PostgreSQL proof and the HA / DR rows |
| `daf0642` | T5: Islamic capital |
| `2936fdd` | T6: the Musharaka ratio as an entered, two-person term (origination V106.310) |
| `611a86f` | The stack-free Islamic depth suite; a stated ratio on the contract panel |
| `5ae635b` | npm script for the stack-free suite; AI-BOM regenerated |
| `e930653` | Review fixes, source (section 5) |
| `298e576`, `75feea4` | Review fixes, tests (section 5) |
| `744c2c5` | This hand-off (first version) |
| `5c19707` | The two regression reports cited in section 4 (`20261223T073419`, committed with `75feea4`, and `20261223T085154`) |
| (this file's last commit) | This hand-off, final |

## 3. Migrations (both lines)

All inside the lane's 310–319 block, each with its PostgreSQL twin of the same version and description.
`check_migration_parity.py`: OK.

| Service | SQLite | PostgreSQL twin | What |
|---|---|---|---|
| workflow-service | `V1.310__t_sharia_vote_recorder.sql` | `V1.310__t_sharia_vote_recorder.sql` | `workflow_approvals.recorded_by` (nullable) |
| decision-service | `V99.8.310__t_commodity_murabaha.sql` | `V99.8.310__t_commodity_murabaha.sql` | `commodity_trades` (unique trade number per facility, unique broker order reference), `commodity_trade_steps` (`once_key` unique: one step of each one-time kind); one open trade per facility is the service's `KeyedLock` check |
| decision-service | `V99.8.311__t_sharia_rereview.sql` | `V99.8.311__t_sharia_rereview.sql` | `sharia_reviews.kind`, `amendment_id`, `concession_fingerprint` (nullable) + index on `amendment_id`; a week-3 row reads as a LIFECYCLE round |
| origination-service | `V106.310__t_islamic_terms.sql` | `V106.310__t_islamic_terms.sql` | `facility_islamic_terms` + index on (application_reference, facility_ref) |

No migration touches an existing table's rows; the added columns are nullable, so `e2e_flyway_migration` /
`e2e_rebuild_migration` shapes do not apply.

## 4. Verification

Every result below was seen in this session. "Final jars" = a clean reactor build of the branch head after the
review fixes.

| Step | Code state | Result |
|---|---|---|
| `mvn -o -DskipTests -Dmaven.compiler.release=21 clean package` | final | EXIT 0 |
| Fresh `HELIX_DATA_DIR`, `run-all.sh`, full `run_regression.py` | T1–T6 jars (before the review fixes), test scripts at `298e576` | **220 suites; 217 PASS; 17,005 passed, 15 failed** (`regression-reports/20261223T073419.md`, 53 min). Every suite other than lane e's is green, so nothing that was green before broke. The 15 failures are in three lane suites, and each is a test written ahead of the jars: `e2e_commodity_murabaha` 63 / 13 — the new finer-precision replay check froze the trade on the OLD connector (the review's B3 defect, reproduced on SQLite) and the sale checks after it cascade; `e2e_islamic_capital` 14 / 1 — the new pricing step needs the PRICING `islamic` block signed first (fixed in the suite); `e2e_islamic_finance` 73 / 1 — the rewritten amendment check on a 12M deal is committee-class before the Sharia gate (label made honest, section 5). |
| Fresh `HELIX_DATA_DIR`, `run-all.sh`, full `run_regression.py` on the final jars | final (`75feea4`) | **220 suites, 220 PASS, 17,050 passed, 0 failed** (`regression-reports/20261223T085154.md`, 50 min). The week-3 head ran 214 suites / 16,714 passed; the six added are this lane's. In it: `e2e_smoke` 549 / 0, `e2e_postgres_profile` 134 / 0, `e2e_islamic_finance` 74 / 0, and the six new suites with the counts in the next row. |
| Lane suites, fresh stack, final jars | final | `e2e_sharia_vote_door` **27 / 0**, `e2e_islamic_vocabulary` **36 / 0**, `e2e_commodity_murabaha` **76 / 0**, `e2e_sharia_rereview` **80 / 0**, `e2e_islamic_capital` **39 / 0**, `e2e_musharaka_terms` **59 / 0**, `e2e_islamic_finance` **74 / 0** (week 3 ended at 52; no drop), `e2e_amendment` **36 / 0** |
| `e2e_postgres_profile.py` (private PostgreSQL 16 cluster) | final | **134 passed, 0 failed** (section 4j and section 6 included; failover, PITR and the SQLite-unchanged section green) |
| Frontend: `npm ci`, `tsc --noEmit`, `vite build` | final | OK |
| `ui-contract-lint --strict` (every `src` .ts / .tsx) | final | 0 violations in 207 files |
| Every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl) | final | all exit 0 |
| `stackfree_islamic_depth.mjs` (new) | final | **58 passed, 0 failed** (minimum 56) |
| `stackfree_islamic_finance.mjs` | final | 50 passed, 0 failed |
| `browser_smoke.mjs` (`npm run dev`, after `contract_fixtures.mjs`) | final | **85 passed, 0 failed**, 0 page errors, 0 console errors |
| `ui_contract_sweep.mjs` | final | **89 routes, 2,914 assertions, 0 failed** |
| Static guards: `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`, `airgap_check`, `gen_http_client_inventory --check` | final | all exit 0 / up to date |
| `build_sbom.py --skip-maven` | final | EXIT 0; only `generatedAt` moved, so the committed AI-BOM (`5ae635b`) stands. It was already stale at the cut (the OriginationService prompt-site hash), though that file is unchanged on this branch. |

## 5. Independent review

Workflow `wf_dcd4b139-8f7`: a backend lens, a frontend lens and a test-honesty lens, each followed by an adversarial
verifier told to refute every finding. 21 findings: 18 CONFIRMED, 2 PLAUSIBLE, 2 REFUTED. Every confirmed finding is
fixed, except two that are recorded as follow-ups with the reason (B4, F4).

| # | Severity · verdict | Finding | Fix |
|---|---|---|---|
| B0 | high · CONFIRMED | An amendment's dissent could be overridden by convening another round: `conveneAmendment` never looked at the amendment's earlier rounds, and the verdict read only the latest. | `conveneAmendment` refuses 409 `SHARIA_REJECTED` when any round of the amendment is REJECTED; `amendmentVerdict` reads REJECTED whenever any round is (`rejectedRoundNo`). `e2e_sharia_rereview`: the re-convene is 409 and the verdict stays REJECTED. |
| B1 | medium · CONFIRMED | `requireAmendmentApproved` did not re-check `MURABAHA_TRADE_EXISTS`, so a purchase made after the round convened let the amendment move the Murabaha's amount of record. | The approve gate re-checks it on an APPROVED Murabaha amendment. `e2e_sharia_rereview`: a trade planted after the round's approval makes the approval 409, the amendment stays PROPOSED. |
| B2 | medium · CONFIRMED | A differing re-delivery after the sale relabelled a SOLD trade FROZEN. | A SOLD (or closed) trade keeps its status; the difference is recorded beside it. `e2e_commodity_murabaha`: a `differ` fetch after the sale is DIFFERS, status SOLD. |
| B3 | medium · CONFIRMED | Replay detection compared the raw confirmation with the stored columns, so content finer than the storage precision made an identical re-delivery "differ". | The connector maps at the stored precision (time to the millisecond, six decimals) and both fingerprints use it. Stub mode `fine`; `e2e_commodity_murabaha` asserts REPLAY. The old jars FROZE the trade on that check (section 4). |
| B4 | low · PLAUSIBLE | `ShariaMoneyGate` reads origination's envelope on every limit / drawdown release, conventional deals included, inside `DisbursementService.release`'s transaction. | Not changed (section 6, decision 15; section 7). Fail-closed is kept: skipping the read on a conventional code would need the facility types from a source the act does not hold. |
| F0 | medium · CONFIRMED | The re-review button was enabled on a STALE verdict before the credit decision. | The card reads the latest decision: before it, the reason names the send-back; unreadable blocks the button. |
| F1 | medium · CONFIRMED | The local-round vote buttons ignored `rereviewScholarsMustDiffer`. | Each local round states `standingRoundBefore` / `standingRoundScholars`; the button blocks a standing-round scholar when the policy is on or not stated. |
| F2 | medium · PLAUSIBLE | The amendment convene button ignored the deal's verdict and a live trade. | `amendmentVerdict` states `dealStatus` / `dealReason` / `liveMurabahaTrade` for a PROPOSED amendment (fail-soft); the button shows them. |
| F3 | medium · CONFIRMED | A facility type chosen under one jurisdiction stayed in form state when the counterparty changed. | The new-deal form clears it when the jurisdiction changes. |
| F4 | low · CONFIRMED | Structuring's amendment Approve button does not show the Sharia reason before the click. | Not changed: the brief limits `Structuring.tsx` to one import and one mount. The status chip beside it shows the state; the server refuses. Section 7. |
| F5 | low · CONFIRMED | Cancel was offered on a trade frozen after ownership. | Ownership is read from the steps too. |
| F6 | low · CONFIRMED | After the decision, convene named the send-back. | It names the re-review / amendment route once the decision is DECIDED. |
| T0 | medium · CONFIRMED | `e2e_islamic_finance`'s rewritten amendment check also passed on `COMMITTEE_CLASS_AMENDMENT`. | The label claims only what the 12M deal can show: it proposes, reads `SHARIA_AMENDMENT_REVIEW_REQUIRED`, and stays PROPOSED. The gate's own approval 409 is `e2e_sharia_rereview`'s (a tenor amendment on a smaller deal). |
| T1 | medium · CONFIRMED | No purchase / sale on a non-APPROVED verdict; the stub's call count unchecked around most refusals. | Both are 409 `SHARIA_REVIEW_STALE` with a planted moved pin, and the call count is asserted unchanged across every precondition refusal. |
| T2 | medium · CONFIRMED | The non-person `onBehalfOf` checks passed on the role check too. | They assert "is not a person", and an AI agent that HOLDS SHARIA_BOARD is added. |
| T3 | low · CONFIRMED | "routing 502 — never read as conventional" with config down could not tell. | The label says only "nothing routes"; the strictness claim stays on the verdict / convene (both name `FACILITY_VOCABULARY_UNAVAILABLE`). |
| T4 | low · PLAUSIBLE | The T4 block restores only WORKFLOW_DEFINITION and PRICING, not every BH-CBB pack `F.setup()` signs. | Scope stated here: the block runs on `e2e_postgres_profile`'s PRIVATE cluster and stack, which the suite discards; only the two packs the block changes are restored and asserted. |
| T6 | low · CONFIRMED | "/3 differs from the stored /2" always held. | The verdict's live `currentStructureFingerprint` must EQUAL the /3 recomputed in Python (and the /2 before any term). |
| T7 | low · CONFIRMED | The week-3 deal's "unchanged" snapshot was taken after every act; the before-decision send-back path was missing. | The snapshot is taken right after the decision; a send-back of the undecided STALE deal voids its round, and the board re-convened on the workflow reaches APPROVED on a new concession pin. |
| T8 | low · CONFIRMED | "rating and pricing unchanged" in `e2e_islamic_capital` compared no pricing. | Four deals are priced and accepted first (the PRICING `islamic` block signed) and the check asserts they carry a price. |
| T5, T9 | low · REFUTED | The origination-stopped check; the stack-free IN-RBI check. | No change. |

## 6. Decisions taken (the conservative defaults)

The brief's decisions 1–14 are implemented as written. Choices this lane made where the brief left them open:

1. **T1a recorder.** `system.decision-service` is the only default recorder, and it must also be a declared SERVICE; the scholar's kind is re-derived on the engine, never trusted from the caller.
2. **T1c channels.** A scoped value never reaches channel intake, so a channel cannot submit an Islamic type at all (open question 7).
3. **T2 the trade's evidence.** The broker's answer is stored before it is parsed; a quarantined answer lands nothing; `NOT_SCANNED` quarantines.
4. **T2 a sold trade.** A later differing confirmation is recorded, never a relabel (review B2).
5. **T2 replay precision.** Milliseconds and six decimals, the step columns on both lines (review B3).
6. **T3 an amendment's dissent** blocks that amendment for good (review B0); the deal is not put under review (open question 4 of the brief stays open).
7. **T3 the approve gate** re-checks the live commodity trade (review B1).
8. **T3 the screen's decision fact** comes from the decision read, not a new verdict key, so the week-3 verdict shape stays byte-identical; an unreadable decision blocks the re-review button.
9. **T6 decimals.** More than four decimals is refused, never rounded.
10. **T6 losses.** Any body key containing "loss" is refused (400): losses follow capital by law and are never a term.
11. **T6 confirm.** Only the latest ENTERED row is confirmable (409 `ISLAMIC_TERM_NOT_LATEST`); a confirmed row is never confirmed again (409 `ISLAMIC_TERM_NOT_ENTERED`).
12. **T6 codes.** `MUSHARAKA_FACILITY_REQUIRED` (not a Musharaka facility), `ISLAMIC_TERM_SOURCE_NOT_SERVED` (the source is not a served document of this application).
13. **T6 fingerprint.** `sharia-fingerprint/3` adds `term <id>|<facilityRef>|<termKey>|<bank>|<customer>` lines sorted by id, only when a confirmed term exists; with none it is the `/2` text byte for byte.
14. **T6 the verdict reads origination strictly** for a deal holding a Musharaka facility (a terms outage is 502, never "unmoved").
15. **The money gate reads the envelope on every release** (review B4): fail closed over a saved read.

## 7. What was cut, and what must follow

Nothing in T1–T6 was cut. Follow-ups, written up:

- **Murabaha early settlement** (the rebate policy) and **Ijara early termination**.
- **An inbound broker door** (a signed push) and a **confirmation sweep**; today confirmations are pulled by a named person.
- **Broker authentication**: a credential per broker record (none is sent today; the stub needs none).
- **Tawarruq** and unwinding a trade after ownership.
- **An amendment what-if** (the post-amendment price and fingerprint before the board convenes).
- **A SERVICE-only `openApprovalGate`** (the engine's gate is still armed by the convener's call through decision).
- **Review F4**: Structuring's Approve button should show the amendment's Sharia reason before the click; it needs the brief's Structuring anchor widened.
- **Review B4**: classify a release from data the act holds, and move the drawdown gate's read before `DisbursementService.release`'s transaction.
- **CI**: `stackfree_islamic_depth.mjs` (`npm run e2e:stackfree:islamic-depth`) should be added to the workflows by the integrator (lane f owns `.github/workflows/*`).
- **Personal data**: no new table holds borrower-side personal data (`facility_islamic_terms` holds shares and actor names), so no `PersonalDataCatalog` entry was added.
- **Rewritten `e2e_islamic_finance` assertions** (count 52 → 74, none dropped): "an amendment touching the Murabaha facility is 409 SHARIA_REREVIEW_REQUIRED" → "proposes, reads SHARIA_AMENDMENT_REVIEW_REQUIRED, and is not applied"; "a committee-only member (cro) straight on the engine's SHARIA_REVIEW gate is 403 (the declared action)" → "is 403 SHARIA_VOTE_THROUGH_DECISION_ONLY", plus "recorded on behalf of cro by decision-service's principal it is 403 (sharia-board-vote)"; "votes cast straight on the engine … are listed, never counted" → "each 403 SHARIA_VOTE_THROUGH_DECISION_ONLY and write nothing", with the uncounted check kept over engine-only rows. The three setup checks moved into `_islamic_fixture.py` unchanged.

## 8. Open questions for the owner (answer-changing only)

1. **Channels and Islamic types.** May a sales channel submit an Islamic type? Today it cannot (decision 2).
2. **An amendment's dissent.** Should it also put the deal itself under review, rather than block only the amendment?
3. **Broker access.** A credential per broker, and a push door instead of the pull?
4. **The money gate's read.** Is one extra origination read per conventional release acceptable, or must it be skipped (review B4)?
5. **The Musharaka ratio's precision.** Is four decimals right for the bank's contracts?

## 9. Proposed CLAUDE.md text

Replace the Theme T bullet's last lines and add after "Islamic profit-rate pricing":

- **A Sharia vote reaches the engine only through decision-service** (Theme T1a, workflow V1.310). On a stage declaring
  `approval.action: SHARIA_BOARD_VOTE` the engine records a vote only from a principal on
  `helix.workflow.sharia-vote.recorders` that is a declared SERVICE, `onBehalfOf` a named PERSON holding the action
  (`recorded_by` kept); anything else is 403 `SHARIA_VOTE_THROUGH_DECISION_ONLY`. A committee stage takes no
  `onBehalfOf` (400). Every Islamic gate classifies STRICTLY (`IslamicContract.ofStrict` / `compositionStrict`: an
  unreadable vocabulary is 502, never conventional); pricing stays cached. An Islamic CODE_VALUE value must carry
  `jurisdictions`, and channel intake never sees a scoped value. `e2e_sharia_vote_door`, `e2e_islamic_vocabulary`.
- **A Murabaha's commodity is bought and sold only through the broker adapter, and the money waits for the sale**
  (Theme T2, decision `commodity/`, V99.8.310). A broker is called only with an APPROVED record AND its exact host on
  the BROKER egress channel; the answer goes into the DMS before it is parsed; a confirmation lands once (a replay is
  compared at the stored precision); a differing one freezes the trade, never relabels a SOLD one. Purchase: decided,
  Sharia APPROVED, CAD complete; sale: confirmed ownership, a person other than the purchaser and the RM, priced from
  the accepted deferred sale price. `ShariaMoneyGate` holds CAD limit release and drawdown release.
  `e2e_commodity_murabaha` (on `scripts/commodity_broker_stub.py`).
- **After the credit decision a Sharia round is decision-local** (Theme T3, V99.8.311): AMENDMENT or REREVIEW rows,
  one open per deal, pinned to the price, the post-amendment fingerprint and the concessions. An Islamic amendment is
  approved only on its own APPROVED round and with no live Murabaha trade; an amendment's dissent stands (never
  re-convened); a re-review's dissent rejects the deal. `e2e_sharia_rereview`.
- **Islamic capital is an optional CAPITAL_SA `islamic` block** (Theme T5, `IslamicCapitalSchema`); absent =
  byte-identical. **The Musharaka ratio is an entered, two-person term** (Theme T6, origination V106.310): stated only
  from a CONFIRMED term with its source, read strictly by pricing; a confirmed term moves the fingerprint to
  `sharia-fingerprint/3` (else `/2`). Losses are never a term. `e2e_islamic_capital`, `e2e_musharaka_terms`.

---

- **ASSUMPTIONS:** the integrator merges lane f's CI changes and adds the stack-free depth suite there; the illustrative BH-CBB values stay unsigned until the bank's owner supplies them.
- **UNVERIFIED ITEMS:** none beyond what section 4 states as not run.
- **OPEN QUESTIONS:** section 8.
