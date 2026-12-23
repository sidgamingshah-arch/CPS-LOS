# Week 4 · Lane e hand-off: Theme T Islamic finance in depth (T1–T6)

Branch `claude/bdb-w4-e-islamic`, cut from `f1cd787`. No pull request was opened and nothing was merged. Every commit
below is pushed.

Tiers reached: **T1 done · T2 done · T3 done · T4 done · T5 done · T6 done.** Nothing is switched on whose safety net
is missing: the broker is unseeded and unreachable until a bank approves a record AND its host, the capital block
ships unsigned, the Islamic picker values are not seeded (the BH-CBB content file carries them scoped to `BH-CBB` as an
illustrative CODE_VALUE edit for the bank's maker-checker; an unscoped Islamic value is refused 400
`ISLAMIC_TYPE_UNSCOPED`), and the Musharaka ratio stays Not stated until two people confirm a term.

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
| `60ffb69f` … `3a610353` (branch `w4fx-e`) | The week-4 integration review fixes, listed per finding in "Integration review fixes" below |

## 3. Migrations (both lines)

All inside the lane's 310–319 block, each with its PostgreSQL twin of the same version and description.
`check_migration_parity.py`: OK.

| Service | SQLite | PostgreSQL twin | What |
|---|---|---|---|
| workflow-service | `V1.310__t_sharia_vote_recorder.sql` | `V1.310__t_sharia_vote_recorder.sql` | `workflow_approvals.recorded_by` (nullable) |
| decision-service | `V99.8.310__t_commodity_murabaha.sql` | `V99.8.310__t_commodity_murabaha.sql` | `commodity_trades` (unique trade number per facility, unique broker order reference), `commodity_trade_steps` (`once_key` unique: one step of each one-time kind); one open trade per facility is the service's `KeyedLock` check |
| decision-service | `V99.8.311__t_sharia_rereview.sql` | `V99.8.311__t_sharia_rereview.sql` | `sharia_reviews.kind`, `amendment_id`, `concession_fingerprint` (nullable) + index on `amendment_id`; a week-3 row reads as a LIFECYCLE round |
| origination-service | `V106.310__t_islamic_terms.sql` | `V106.310__t_islamic_terms.sql` | `facility_islamic_terms` + index on (application_reference, facility_ref) |
| decision-service | `V99.8.312__t_commodity_ordered_buyer.sql` | `V99.8.312__t_commodity_ordered_buyer.sql` | `commodity_trades.ordered_buyer_id` (nullable; review e-r2-2): the buyerId the order named; NULL on a trade ordered before it, which reads the broker record |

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

Three sentences of the merged CLAUDE.md are false against this code. Replace each, exactly. The line numbers are
those of CLAUDE.md at `f1cd787` (unchanged on this branch), in the Theme T bullet "An Islamic deal routes only on an
approved Sharia review" and the bullet after it; the quoted text is the line as it stands, so a moved line is found by
its text:

(a) Lines 783-784, the "Opinion" sub-bullet. Replace

```
  - Opinion: `SHARIA_BOARD_VOTE`, never the RM of record or the convener. A vote cast directly on the engine is
    `uncountedEngineVotes`, never counted.
```

with

```
  - Opinion: `SHARIA_BOARD_VOTE`, never the RM of record or the convener. A vote cast directly on the engine is 403
    `SHARIA_VOTE_THROUGH_DECISION_ONLY` (T1a); a week-3 engine-only row still reads `uncountedEngineVotes`, never
    counted.
```

(b) Line 796, the last sentence of the "The round pins" sub-bullet. Replace

```
    STALE. REJECTED beats STALE. An amendment touching an Islamic facility is 409 `SHARIA_REREVIEW_REQUIRED`.
```

with

```
    STALE. REJECTED beats STALE. An amendment touching an Islamic facility proposes; it is approved only on its own
    APPROVED decision-local round (409 `SHARIA_AMENDMENT_REVIEW_REQUIRED`).
```

(c) Lines 801-803, in "Islamic profit-rate pricing is a figure beside the price". Replace

```
  the currency's minor units. The Musharaka ratio is Not stated. `recommendedRate`, `raroc`, `breakdown` and capital
  are byte-identical; a conventional deal carries no `detail.islamic`.
```

with

```
  the currency's minor units. The Musharaka ratio is Not stated until a CONFIRMED T6 term states it with its source.
  `recommendedRate`, `raroc`, `breakdown` and capital are byte-identical; a conventional deal carries no
  `detail.islamic`.
```

(d) Then insert these four bullets, in this order, directly after the "Islamic profit-rate pricing" bullet (before
"`scripts/perf_load_suite.py` is a reference measurement"):

```
- **A Sharia vote reaches the engine only through decision-service** (Theme T1a, workflow V1.310). On a stage declaring
  `approval.action: SHARIA_BOARD_VOTE` the engine records a vote only from a principal on
  `helix.workflow.sharia-vote.recorders` that is a declared SERVICE, `onBehalfOf` a named PERSON holding the action
  (`recorded_by` kept); anything else is 403 `SHARIA_VOTE_THROUGH_DECISION_ONLY`. A committee stage takes no
  `onBehalfOf` (400). Every Islamic gate classifies STRICTLY (`IslamicContract.ofStrict` / `compositionStrict`: an
  unreadable vocabulary is 502, never conventional); pricing stays cached. An Islamic CODE_VALUE value must carry
  `jurisdictions`, and so must a value a FACILITY_TYPE_REGISTRY alias would make Islamic (400 `ISLAMIC_TYPE_UNSCOPED`
  at submit and approve, on either record); the unscoped read and origination's strict read drop any value that
  classifies as Islamic, and channel intake never sees a scoped value: an authored FACILITY_TYPE list withheld to
  nothing refuses every type, and an Islamic type is refused even with no list. `e2e_sharia_vote_door`,
  `e2e_islamic_vocabulary`.
- **A Murabaha's commodity is bought and sold only through the broker adapter, and the money waits for the sale**
  (Theme T2, decision `commodity/`, V99.8.310, V99.8.312). A broker is called only with an APPROVED record AND its
  exact host on the BROKER egress channel. Every broker answer (the order's and the confirmations) goes into the DMS
  before it is parsed, and a quarantined one is read for nothing; an order answer arriving after the trade moved on
  (a cancel in flight) is an `ORDER_ANSWER_NOT_APPLIED` step, never dropped, and the caller is never told to re-send
  that trade. The order's `buyerId` is recorded with the trade and sent unchanged by every re-send. A confirmation
  lands once (a replay is compared at the stored precision); a differing one (commodity, price, currency, an owner
  other than the `buyerId` the order named, a quantity other than the purchase's) freezes the trade, never relabels
  a SOLD one; ownership lands only after the purchase. Purchase: decided, Sharia APPROVED, CAD complete, under
  `KeyedLock("commodity-trade", ref|facility)`, refused over a PROPOSED amendment (409 `MURABAHA_AMENDMENT_PENDING`)
  or a moved amount (409 `MURABAHA_AMOUNT_MOVED`); an amendment's approval and reject take the same key first, its
  key read as scalars before the amendment is. A re-send re-runs the Murabaha, decision of record, Sharia approval
  and CAD checks (a refusal sends nothing, `COMMODITY_RESEND_REFUSED`); while the trade is live no amendment of the
  facility can be approved (refused under the key), so the amount the order names cannot move. Sale: confirmed ownership, a person other than the purchaser and the RM, priced
  from the accepted deferred sale price. `ShariaMoneyGate` holds CAD limit release and drawdown release. The
  test-only purchase pause (`helix.commodity.purchase-test-pause-enabled`) is set only on a suite's private boot.
  `e2e_commodity_murabaha` (on `scripts/commodity_broker_stub.py`).
- **After the credit decision a Sharia round is decision-local** (Theme T3, V99.8.311): AMENDMENT or REREVIEW rows,
  one open per deal, pinned to the price, the post-amendment fingerprint and the concessions, convened ONLY over a
  DECIDED decision (409 `SHARIA_REREVIEW_BEFORE_DECISION`; before it a STALE or voided review is re-reviewed through a
  send-back, and a local round blocks the lifecycle convene only once the deal is DECIDED). An Islamic amendment is
  approved only on its own APPROVED round and with no live Murabaha trade; an amendment's dissent stands (never
  re-convened); a re-review's dissent rejects the deal. `e2e_sharia_rereview`.
- **Islamic capital is an optional CAPITAL_SA `islamic` block** (Theme T5, `IslamicCapitalSchema`); absent =
  byte-identical. **The Musharaka ratio is an entered, two-person term** (Theme T6, origination V106.310): stated only
  from a CONFIRMED term with its source, read strictly by pricing; a confirmed term moves the fingerprint to
  `sharia-fingerprint/3` (else `/2`). Losses are never a term. `e2e_islamic_capital`, `e2e_musharaka_terms`.
```


## Integration review fixes

Branch `w4fx-e`, fixing the 15 findings of the week-4 integration review of this lane (key `e`). Each fix is minimal and
in the style of the code around it; a conventional deal's paths are unchanged. No migration was needed (the floors
stay decision V99.8.311, origination V106.310, workflow V1.310, risk V109.120, config V2.290).

| Finding | Fix | The check that proves it | Commit |
|---|---|---|---|
| e-correctness-1 (medium) · an amendment round before the decision blocked the lifecycle convene for good | decision `ShariaReviewService`: `conveneAmendment` refuses 409 `SHARIA_REREVIEW_BEFORE_DECISION` unless the deal's latest decision is DECIDED (the same refusal as `rereview`, naming the send-back; new `requireDecided`); `convene` treats a local round as blocking only once a DECIDED decision exists | `e2e_sharia_rereview` "before the decision an amendment round is not convened": the amendment round is 409 with the round count unchanged; a local round PLANTED on an undecided deal (test-only SQL, the path that made one being closed) no longer blocks: a send-back, a lifecycle convene 200, two opinions, APPROVED again | `60ffb69f`, `6f222d21` |
| e-correctness-2 (medium) · a purchase and an amendment approval could interleave, leaving a trade at the old amount | decision `FacilityAmendmentService.approve` takes `KeyedLock("commodity-trade", ref\|facility)` as its first statement (then the servicing lock: the one order everywhere; the purchase takes only `commodity-trade`); `CommodityMurabahaService.purchase`, under the lock, refuses a PROPOSED amendment (409 `MURABAHA_AMENDMENT_PENDING`) and re-reads the amount of record (409 `MURABAHA_AMOUNT_MOVED`); a test-only purchase pause (`CommodityPurchaseTestPause`, `helix.commodity.purchase-test-pause-enabled`, on the deploy lint's C8 list) holds a purchase between its reads and its write | `e2e_commodity_murabaha`: a purchase over a PROPOSED amendment is 409 naming it, no trade, no order sent; a purchase held by the pause while the amendment is approved (200, origination's amount moved) is 409 `MURABAHA_AMOUNT_MOVED`, no trade, no order; a fresh purchase goes out at the amended amount. On SQLite the approve-side lock is a no-op (one writer); the purchase-side re-read is what the suite proves, and the PostgreSQL interleaving has no concurrency proof yet (DEPLOYMENT-HA-DR §4 says so) | `3882f2d6`, `f9eca51d` |
| e-governance-1 (medium) · a re-send skipped the money preconditions | `resend` re-runs `requireMurabaha`, `requireSanction`, `requireShariaApproved` and `requireCadCompleted`; a refusal is audited `COMMODITY_RESEND_REFUSED`, sends nothing, and names the cancel | `e2e_commodity_murabaha`: SEND_FAILED, then a STALE verdict planted, then the re-send is 409 `SHARIA_REVIEW_STALE`, the stub's order count unchanged, the trade still SEND_FAILED, the refusal audited; restored, the re-send is ACCEPTED | `3882f2d6`, `f9eca51d` |
| e-correctness-3 · the ownership's owner and quantity were never compared | `land()` records `CONFIRMATION_DIFFERS` when OWNERSHIP_TRANSFERRED names an owner other than the broker record's `buyerId` (or the record has none), or a quantity / unit other than the landed PURCHASE_CONFIRMED step's; the stub names the order's `buyerId`; the contract states it (INTEGRATIONS §2g) | `e2e_commodity_murabaha`: the landed owner is `BANK-ILLUSTRATIVE-1` with the purchase's quantity; stub `wrong_owner` freezes the trade naming both owners; `partial_ownership` freezes it naming 50 of 100 TONNE | `3882f2d6`, `f9eca51d` |
| e-governance-2 · an order answer after a cancel was dropped | the recording transaction keeps the silent no-op for a true duplicate only; any other answer to a trade no longer ORDERED / SEND_FAILED appends an `ORDER_ANSWER_NOT_APPLIED` step (status, broker reference, evidence) and audits `COMMODITY_ORDER_ANSWER_NOT_APPLIED`; the status is unchanged | `e2e_commodity_murabaha` (stub `delay`): a cancel commits while the order is in flight; the broker's ACCEPTED answer is an `ORDER_ANSWER_NOT_APPLIED` step naming `BRK-…` with its evidence, the trade stays CANCELLED, the event is audited | `3882f2d6`, `f9eca51d` |
| e-governance-3 · the order answer was parsed without being stored | `send()` stores the answer's bytes in the DMS (subject `CommodityTrade`) before parsing and checks `notServedBecause`; a quarantine is SEND_FAILED with the evidence on the step, audit `COMMODITY_EVIDENCE_QUARANTINED`, 409, nothing read; ORDER_ACCEPTED / ORDER_REJECTED carry the document id and sha256; an empty 2xx body is a failure | `e2e_commodity_murabaha`: ORDER_REJECTED and ORDER_ACCEPTED each carry their own stored answer; stub `eicar_order`: 409 quarantined, SEND_FAILED with the evidence, no broker reference, audited; the re-send is ACCEPTED on a clean answer | `3882f2d6`, `f9eca51d` |
| e-governance-4 · an alias could make an unscoped code value Islamic | config `IslamicFacilityMasterValidator.validateRegistry` refuses 400 `ISLAMIC_TYPE_UNSCOPED` (submit and approve) an alias whose end target is Islamic while the active CODE_VALUE FACILITY_TYPE record holds that code without jurisdictions; defence in depth: config `CodeValueController`'s unscoped read and origination `codeValueCodesStrict` drop any FACILITY_TYPE value that classifies as Islamic under the live registry | `e2e_islamic_vocabulary`: the alias over an unscoped value is refused at submit and at the checker's approve; an alias PLANTED into the active registry leaves the value off the unscoped and IN-RBI reads and a channel intake naming it is 400 | `05dceb1f`, `6f222d21` |
| e-conformance-1 · the content file had no CODE_VALUE edit; hand-off line 8 wrong | `islamic-finance.json` gains the CODE_VALUE FACILITY_TYPE `masters` entry (the shipped values unchanged, MURABAHA / IJARA / MUSHARAKA scoped to BH-CBB, illustrative, the bank's maker-checker named); JURISDICTION-PACK-BH-CBB.md rows for it, SHARIA_REVIEW_POLICY and the LIMIT recommendation; line 8 corrected | `e2e_islamic_vocabulary`: the content file's entry equals the live shipped list plus the three scoped values, and it is the record approved through maker-checker | `e1b92c7a` |
| e-conformance-2 (medium) · the CLAUDE.md proposal named no lines to replace | section 9 quotes each false line and gives its exact replacement (a) the opinion line, (b) the amendment sentence, (c) the Musharaka ratio sentence, then the four new bullets ready to paste, updated for these fixes | read against CLAUDE.md lines 783-784, 796 and 801-803 (unchanged since `f1cd787`) | this file |
| e-conformance-3 · the PRICING note denied the T6 ratio; a comma lost | the note reads "stated only from a term entered from a served document and confirmed by a second person (Theme T6); until then it reads Not stated"; the comma after "WORKFLOW_DEFINITION" restored | the suites that draft the block from the file (`_islamic_fixture`) still sign it | `e1b92c7a` |
| e-conformance-4 · the card printed money and times raw | `CommodityMurabahaCard`: the facility amount through `fmt.money` in its currency (Not stated without one); a trade's amount and a step's price as the exact grouped figure with the currency (`exactMoney`, never rounded); `recordedAt` / `brokerStatedAt` through `fmt.dateTime`; plain labels for SEND_FAILED and ORDER_ANSWER_NOT_APPLIED | `stackfree_islamic_depth.mjs`: the facility amount is `fmt.money`'s text and not the raw figure, `2,000,000.000 BHD` / `2,120,000.000 BHD`, the step times are `fmt.dateTime`'s text and no raw ISO time is on the owned card; the two step labels | `ce566e63` |
| e-conformance-5 · no HA-DR row for the T6 term gate | DEPLOYMENT-HA-DR: the §4 invariant row (`islamic-term`, `e2e_musharaka_terms` on SQLite, no PostgreSQL proof yet) and the human-gate row; the commodity rows name the approval's lock; the test-switch row names the purchase pause | doc review | `3a610353` |
| e-testhonesty-1 · the stub always answered in order, once | stub modes `ownership_only`, `ownership_first`, `duplicate` | `e2e_commodity_murabaha`: ownership only is NOT_LANDED ("lands on a later fetch"), the trade stays ACCEPTED, no OWNERSHIP_TRANSFERRED step, the sale 409; ownership first lands PURCHASE_CONFIRMED then OWNERSHIP_TRANSFERRED, OWNED; duplicate lands the purchase once, its copy a REPLAY | `f9eca51d` |
| e-testhonesty-2 · Cancel was only ever asserted absent | positive controls | `stackfree_islamic_depth.mjs`: Cancel offered on SEND_FAILED and ACCEPTED as treasury, and on a FROZEN trade with no OWNERSHIP_TRANSFERRED step | `ce566e63` |
| e-testhonesty-3 · the re-review consequence check could not fail | `ShariaLocalRounds` exports `localRejectConsequence(round)`; the button uses it | `stackfree_islamic_depth.mjs` asserts it per kind (REREVIEW rejects the deal, AMENDMENT rejects the amendment, each without the other's text); the `\|Reject…` alternation dropped | `ce566e63` |

**Mutation proofs** (each guard reverted on a build of decision-service, the suite run on its private stack, then
restored and rebuilt clean):

| Mutant | Guard reverted | Suite | Result |
|---|---|---|---|
| M1a | `convene`: a local round blocks the lifecycle convene whatever the decision (`&& decidedDecision(reference) != null` removed) | `e2e_sharia_rereview` | 83 passed, **2 failed**: the convene over the planted local round is 409 `SHARIA_ALREADY_CONVENED`, so the deal never reaches APPROVED again |
| M1b | `conveneAmendment`: the `requireDecided` call removed | `e2e_sharia_rereview` | 84 passed, **1 failed**: the amendment round on an undecided deal is 200 instead of 409 `SHARIA_REREVIEW_BEFORE_DECISION` |
| M2 | `purchase`: the PROPOSED-amendment refusal and the amount re-read disabled; `resend`: the four preconditions skipped | `e2e_commodity_murabaha` | 91 passed, **5 failed**: the re-send under a STALE verdict is 200 (no refusal, nothing audited, and the trade is ACCEPTED so the restored re-send is 409); the purchase over a PROPOSED amendment is 200; the held purchase after the approval places a trade at the old amount |
| F | the card's Cancel never rendered, `localRejectConsequence` one text for both kinds, `recordedAt` raw, the facility amount through the exact figure instead of `fmt.money` | `stackfree_islamic_depth.mjs` | 59 passed, **7 failed**: the three positive Cancel controls, the facility-amount, recorded-time and owned-card format checks, and the per-kind consequence |
| (restored) | the source restored (`git diff` clean), `mvn clean package` | all three | the final runs below |

**Final verification** (clean build `mvn -DskipTests clean package`, then each suite on its own private stack, one at a
time under the stack lock):

| Step | Result |
|---|---|
| `mvn -DskipTests clean package` (after the mutants, source restored) | EXIT 0 |
| `e2e_commodity_murabaha` | **96 passed, 0 failed** (was 76) |
| `e2e_sharia_rereview` | **85 passed, 0 failed** (was 80) |
| `e2e_islamic_vocabulary` | **43 passed, 0 failed** (was 36) |
| `e2e_islamic_finance` | 74 passed, 0 failed |
| `e2e_sharia_vote_door` | 27 passed, 0 failed |
| `e2e_islamic_capital` | 39 passed, 0 failed |
| `e2e_musharaka_terms` | 59 passed, 0 failed |
| `e2e_airgap_check` | 73 passed, 0 failed |
| `e2e_postgres_profile` (private PostgreSQL 16) | **134 passed, 0 failed**: e2e_smoke on PostgreSQL 549 / 0; section 4j's 6 parallel purchases over TWO instances still one trade, the rest 409 `MURABAHA_TRADE_OPEN`, no 5xx (the purchase now reads the amendments and the amount under the lock); failover and point-in-time restore green |
| `stackfree_islamic_depth.mjs` | **66 passed, 0 failed** (was 58; the floor raised from 56 to 66) |
| `stackfree_islamic_finance.mjs` | 50 passed, 0 failed |
| `tsc --noEmit`, `ui-contract-lint --strict` on the two changed screens | 0 errors, 0 violations |
| `check_migration_parity`, `check_deploy_templates` (38 checks; `--selftest` 116), `check_http_client_timeouts`, `airgap_check` (22 checks) | all clean |
| `gen_http_client_inventory --check` | out of date, but only by other lanes' clients already on the integration base (`config.staging-preview`, `decision.servicing-*`, `portfolio.cbs-delivery`, `portfolio.feed.origination`); this lane added no client, so the file is left to the integrator |

### Round 2

Branch `w4fx-e2`, fixing the five findings of the round-2 integration review of this lane (key `e2`). A conventional
deal's paths, and every successful response, are unchanged. One migration: decision `V99.8.312` (both lines, in the
lane's 310–319 block, strictly above V99.8.311; `check_migration_parity.py` OK). Section 9's proposed T1a and T2
bullets are updated to match (the buyer of record, the amendment reject's lock, the re-send's checks, the intake
refusals).

| Finding | Fix | The check that proves it | Commit |
|---|---|---|---|
| e-r2-1 (medium) · an amendment approval loaded the amendment before it took the facility's `commodity-trade` lock | decision `FacilityAmendmentService.approve` reads only the amendment's (reference, facility) as scalars (`FacilityAmendmentRepository.facilityOf`; 404 when there is none), takes `KeyedLock("commodity-trade", ref\|facility)`, and only then loads the amendment and checks PROPOSED (the servicing lock after it, the one order). `reject` takes the same key the same way first (the finding's "approval racing a reject"), then its servicing `lockForReject` as before. Refusal texts unchanged; the proposer comparisons untouched (lane a's round-2 edit). DEPLOYMENT-HA-DR §4: the row names approve / reject and the scalar read, and section 4k as its proof | `e2e_postgres_profile` section 4k (new): on two decision instances over one PostgreSQL, with the facility's key held from psql, two approvals of one amendment both WAIT; released, one is 200 and the other 409 `Amendment is APPROVED`, ONE `FACILITY_AMENDMENT_APPROVED` event, the row APPROVED, the facility at the amended amount; then an approval and a reject of a second amendment: both wait, exactly one decides, the other 409 naming it, one event, the facility amount following the winner | `229a0c0f` |
| e-r2-2 · the ownership's owner was compared with the broker record's buyerId as it stands | decision `CommodityTrade.orderedBuyerId` (`commodity_trades.ordered_buyer_id`, V99.8.312, nullable, not in the trade view): set from the broker record when the order is recorded; every send of the order (the first and each re-send) names it, and `land()` compares OWNERSHIP_TRANSFERRED's owner with it. A trade ordered before V99.8.312 (NULL) reads the record as it stands, as before. INTEGRATIONS §2g says so | `e2e_commodity_murabaha`: the STUB record re-approved with another buyerId while the trade is open, the ownership naming the order's buyer still LANDS (no CONFIRMATION_DIFFERS, OWNED); a re-send after the same edit sends the order's buyerId with the same clientOrderId; `wrong_owner` still freezes | `19b8c038` |
| e-r2-3 · a FACILITY_TYPE list the bank authored, withheld to nothing, read as "no list" at channel intake | origination `OriginationMasterClient.codeValueUnscopedStrict` returns the unscoped codes AND how many authored values it withheld (scoped, or Islamic under the live registry); `ChannelIntakeService`: a non-empty list is the membership check as before; an empty list with values withheld refuses every type (400 naming the FACILITY_TYPE list); with no list at all an Islamic type (`IslamicContract.ofStrict`, a registry outage 502) is refused 400 naming the contract, and any other type passes as before. The shipped list (nine conventional values) takes the first branch, byte-identical | `e2e_islamic_vocabulary`: a FACILITY_TYPE record holding only an unscoped MURABAHA is planted (past the validator, which refuses it): a channel intake of TERM_LOAN is 400 naming the list ("none of them"), and of MURABAHA 400; a record with no values is planted: MURABAHA is 400 "an Islamic contract"; the record restored and the shipped list read back unchanged | `70c0beb3` |
| e-r2-4 · a late answer to a cancelled order was answered with the quarantine 409 or "Nothing was bought; re-send it" | decision `CommodityMurabahaService.send`: the recording transaction reports whether the trade had moved while the order was in flight and what it recorded beside it. Then a quarantined or unusable answer recorded as ORDER_ANSWER_NOT_APPLIED is 409 `COMMODITY_ORDER_ANSWER_NOT_APPLIED` quoting the step (the status the trade keeps, the clientOrderId, the evidence document); no answer at all is the broker's 502 saying the trade became `<status>` and is not re-sent. A usable late answer is the trade view as before; a trade that did not move answers exactly as before | `e2e_commodity_murabaha` (stub `delay+<mode>`, new `unstated`): an order cancelled in flight and answered QUEUED is 409 `COMMODITY_ORDER_ANSWER_NOT_APPLIED` "stays CANCELLED" with no re-send hint, the step recorded with its evidence, no SEND_FAILED; answered with EICAR the same, naming the quarantine; answered 503, a 502 "became CANCELLED", no hint, nothing recorded; the ACCEPTED-after-cancel case still 200 | `4793dec4` |
| e-r2-5 (nit) · "a re-send re-runs every purchase precondition" overstated the code | the class javadoc, the `resend` comment, INTEGRATIONS §2g and section 9's T2 bullet list the checks a re-send re-runs (Murabaha, decision of record, Sharia approval, CAD completed) and say why the two amendment checks are not repeated: no amendment of the facility is proposed (`MURABAHA_TRADE_EXISTS`) or approved while its trade is live | doc review against `resend()` and `ShariaReviewService.requireNoLiveMurabahaTrade` (called at propose and at approval) | `4793dec4`, this file |

**Mutation proofs** (the four guards reverted together on one build of decision-service and origination-service — the
amendment service and the intake as they were before this round, `orderBuyer` reading the broker record, the moved-trade
answer skipped — each suite run on its own private stack, then the source restored, `git diff` clean, and
`mvn -DskipTests clean package`):

| Mutant | Guard reverted | Suite | Result |
|---|---|---|---|
| M1 (e-r2-1) | `approve` loads the amendment before the lock; `reject` takes no `commodity-trade` lock | `e2e_postgres_profile` (`HELIX_G1_SMOKE=0`) | 138 passed, **3 failed**: the two queued approvals BOTH 200 with two `FACILITY_AMENDMENT_APPROVED` events (the second acted on its stale PROPOSED copy; the waits themselves still pass, the lock being taken after the read); the reject does not wait on the held key, and the queued approval then approves the REJECTED amendment (both 200, two events, the row APPROVED, the facility amended) |
| M2 (e-r2-2) | the order and the ownership read the record's buyerId as it stands | `e2e_commodity_murabaha` | with M4: 80 passed, **22 failed**; M2's 19: the ownership after the record's buyerId was edited is CONFIRMATION_DIFFERS and FREEZES the trade (and every later step of that trade — replay, sale gates, the sale, the money release, the deal read — fails behind it), and the re-send names `BANK-ILLUSTRATIVE-2` |
| M3 (e-r2-3) | the intake's FACILITY_TYPE check as it was (an empty unscoped list = no list) | `e2e_islamic_vocabulary` | 45 passed, **3 failed**: TERM_LOAN and MURABAHA are ACCEPTED (200) under the list withheld to nothing, and MURABAHA is ACCEPTED with no list |
| M4 (e-r2-4) | the moved-trade answer skipped | `e2e_commodity_murabaha` | M4's 3: the QUEUED and 503 answers after a cancel are 502 "Nothing was bought; re-send it with …/resend", the EICAR answer the generic `COMMODITY_EVIDENCE_QUARANTINED` 409 |
| (restored) | the source restored (`git diff` clean), `mvn clean package` | all | the final runs below |

**Final verification** (`mvn -DskipTests clean package` after the mutants, then each suite once; the shared-stack suites
on one fresh `run-all.sh` stack, the rest on their private stacks, all under the stack lock):

| Step | Result |
|---|---|
| `mvn -DskipTests clean package` (source restored) | EXIT 0 |
| `e2e_commodity_murabaha` | **102 passed, 0 failed** (was 96) |
| `e2e_islamic_vocabulary` | **48 passed, 0 failed** (was 43) |
| `e2e_postgres_profile` (private PostgreSQL 16, two decision instances) | **142 passed, 0 failed** (was 134): e2e_smoke on PostgreSQL 549 / 0; section 4k's 8 checks (new): the two queued approvals both waited, then one 200 and one 409 `Amendment is APPROVED` with ONE event; the queued approval and reject both waited, then one decided (the approval, in this run) and the other 409 naming it, ONE event; section 4j, failover and point-in-time restore green |
| `e2e_amendment` (shared stack) | 42 passed, 0 failed |
| `e2e_servicing_amendments` (shared stack; the servicing reject / approve under both locks) | 155 passed, 0 failed |
| `e2e_collections`, `e2e_restructure_link`, `e2e_facility_closure` (shared stack; amendments approved through the same path) | 32 / 59 / 88 passed, 0 failed |
| `e2e_channel_intake`, `e2e_channel_intake_safeguards` (shared stack; the shipped FACILITY_TYPE path) | 144 / 83 passed, 0 failed |
| `e2e_islamic_finance`, `e2e_sharia_rereview`, `e2e_musharaka_terms`, `e2e_sharia_vote_door` | 74 / 85 / 59 / 27 passed, 0 failed (unchanged) |
| `check_migration_parity` (decision tip V99.8.312 on both lines), `check_deploy_templates` (38 checks), `check_http_client_timeouts`, `airgap_check` (22 checks), `check_pinned_supply_chain` | all clean |
| `gen_http_client_inventory --check` | out of date only by the same other lanes' clients as in round 1 (`config.staging-preview`, `decision.servicing-*`, `portfolio.cbs-delivery`, `portfolio.feed.origination`); this round added no client |

Notes for the integrator: a re-send now sends the buyerId recorded with the order (the same `clientOrderId`), which
differs from before only when the broker record's buyerId was edited after the order; an amendment REJECT now takes
the facility's `commodity-trade` key before the servicing lock, like the approval; lane a's round-2 edit of the two
proposer comparisons in `approve` / `reject` touches lines this round left unchanged.

---

- **ASSUMPTIONS:** the integrator merges lane f's CI changes and adds the stack-free depth suite there; the illustrative BH-CBB values stay unsigned until the bank's owner supplies them.
- **UNVERIFIED ITEMS:** none beyond what section 4 states as not run.
- **OPEN QUESTIONS:** section 8.
