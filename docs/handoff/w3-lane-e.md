# Week 3 · Lane e hand-off: Theme T Islamic finance (one Murabaha deal end to end) and Theme S AWS / performance

Branch `claude/bdb-w3-e-islamic-aws`, cut from `5d5377f`. No pull request was opened and nothing was merged.
Every commit below is pushed.

Tiers reached: **T1 (must) done · T2 (must) done · S1 (should) done · S2 (should) done, one measured run · S3 (cut first) CUT**
(section 7).

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Islamic contract vocabulary | helix-common `facility/IslamicContract` | MURABAHA (sale), IJARA (lease), MUSHARAKA (partnership): the canonical facility types, each with its nature. `Composition` of a deal's facilities and sublimits is NONE / ISLAMIC / MIXED. The Islamic types are canonical in `FacilityTypeRegistry`. They are NOT added to CODE_VALUE (section 6). |
| Facility and CP masters | config `MasterSeeder` (FACILITY_MASTER and CP_MASTER rows), `IslamicFacilityMasterValidator` (one call in `MasterController.gate()`) | A Murabaha / Ijara / Musharaka FACILITY_MASTER record must be FUND_BASED with its contract nature. Anything else is 400 at submit and again at the checker's approve of a pending record. |
| Sharia-board vote | helix-common `ProtectedAction.SHARIA_BOARD_VOTE` (role `SHARIA_BOARD`) | A distinct action, so a committee member cannot vote on a Sharia round and a scholar cannot vote on a credit committee. The seed gives NO ONE `SHARIA_BOARD`: a bank grants it through ACTOR_ROLE maker-checker. |
| Stage approval declaration | config `ConfigService.stageApprovalProblems`; workflow `WorkflowEngine`, `WorkflowStageState`, `DirectoryPin` (V1.250) | A WORKFLOW_DEFINITION stage may declare `approval: {action, minQuorum}`. An unknown action or a quorum below 2 is 400 at draft and 409 at sign-off. The engine materialises the stage with that action, so `recordApproval` checks `SHARIA_BOARD_VOTE` instead of `COMMITTEE_VOTE`. A stage without the key is byte-identical to before. |
| Sharia review | decision `ShariaReviewService`, `ShariaController` `GET /api/sharia/{ref}`, `POST /convene`, `POST /opinions` (V99.8.250: `sharia_reviews`, `sharia_opinions`, unique indexes) | The verdict is NOT_APPLICABLE / NOT_CONVENED / IN_REVIEW / APPROVED / REJECTED / STALE, with a `refusal` code (a MIXED deal reads NOT_CONVENED with `ISLAMIC_DEAL_MIXED`). **Convene**: X-Actor 400; a person holding WORKFLOW_ADVANCE; only after the price of record is accepted (409 otherwise). It runs under `ClusterLock decision.sharia-convene` (it calls workflow between its read and its write), then `KeyedLock sharia-review`. **Opinion**: a person holding `SHARIA_BOARD_VOTE`; never the RM of record or the convener (403 `forbiddenAutonomy`); one opinion per scholar per round. It is cast through the engine's gate, then projected. The round pins the accepted price of record (its pricing id) and a fingerprint (`sharia-fingerprint/2`) over every facility and sublimit (id, type, amount, currency, tenor); either moving makes it STALE. A dissent is REJECTED, and REJECTED takes precedence over STALE. Only opinions recorded through this service count; a vote cast directly on the engine is listed as `uncountedEngineVotes` and is never counted. **A voided round** (a send-back to or before the stage moves the engine's entry stamp off the round's) reads NOT_CONVENED with `roundVoided` and `voidedRound` (its opinions listed, never counted); an opinion on it is 409 `SHARIA_ROUND_VOIDED` before the engine write, and convening again opens the next round, which is also how a STALE round is re-reviewed (on a stage the workflow entered again only the engine's last convener convenes, stated as `voidedRound.reconveneOnlyBy`; anyone else is 403). A projection is matched to its engine vote by `engineApprovalId` in any round, so a vote the engine recorded on the stage's next entry counts there. A dissent stands across a void and wherever the engine holds it (REJECTED, `standingDissents`; convene 409 `SHARIA_REJECTED`). The verdict reads the price of record strictly for an Islamic deal (an outage with a round is the 502 naming risk-service, never a false STALE; before a round, `currentPricing: NOT_STATED` with the reason), and states `stageInFlow` and `engineStageStatus` for the screen. Convene and opinion answer the verdict read afterwards, or NOT_STATED with the act as recorded when that read fails. |
| Routing gate | decision `DecisionService.shariaGate` (the one `readRoute` line) | An ISLAMIC deal routes only when the verdict is APPROVED (409 `SHARIA_APPROVAL_REQUIRED` / `SHARIA_REJECTED` / `SHARIA_REVIEW_STALE`). A MIXED deal is 409 `ISLAMIC_DEAL_MIXED`. This covers every route: automated, human, and an H.4 override or appeal. A passing route records `routingBasis.sharia`. A conventional deal has no `sharia` key and is byte-identical. |
| Amendment refusal | decision `FacilityAmendmentService` | An amendment touching an Islamic facility is 409 `SHARIA_REREVIEW_REQUIRED`: one Sharia round per deal this week. |
| Profit-rate pricing | helix-common `IslamicPricingSchema`; config PRICING draft 400 / sign-off 409; risk `IslamicPricingService` (the `RiskService.price` hook) | A PRICING pack's optional `islamic` block names the contracts it prices and their terms. An Islamic deal's pricing gains `detail.islamic` with `profitRate == recommendedRate`. Murabaha: installment by annuity `(pv − fv/(1+r)^n)·r/(1−(1+r)^−n)`, profit and sale price, rounded HALF_UP to the currency's minor units (BHD 3). Ijara: the rental schedule. Musharaka: the profit-sharing ratio is **Not stated**. `recommendedRate`, `raroc`, `breakdown`, capital and the D-L2 accept are untouched. MIXED and unconfigured deals are 409. |
| BH-CBB content | `config/jurisdiction-packs/BH-CBB/islamic-finance.json`; `docs/JURISDICTION-PACK-BH-CBB.md` row | The PRICING `islamic` block, the WORKFLOW_DEFINITION with the SHARIA_REVIEW stage (`approval: SHARIA_BOARD_VOTE`, quorum 2), and the FACILITY_MASTER rows. It ships illustrative, unsigned and inactive, like the rest of BH-CBB. |
| UI | `pages/ShariaBoardCard.tsx` (Deal Workspace `#ws-sharia`), `pages/IslamicContractPanel.tsx` (Pricing Lab, only with `detail.islamic`), `api.ts` `sharia` namespace | The card shows the verdict StatusChip, the round, the opinions table, uncounted engine votes as a warning, and three GateButtons (Convene, Approve, Reject). Each states its SoD reason before the click: RM of record, convener, or not a Sharia-board member, and on a stage the workflow entered again anyone but the workflow's last convener (Convene); and its state reason: a voided round (the chip reads "round N voided"), a lifecycle without the stage, an unread price of record, a standing dissent, a STALE review (naming the send-back that voids it), an engine round already complete. It refreshes when the workspace's pricing or facilities change. `ShariaBoardCardBody` renders the card for a verdict already read (so the stack-free suite renders it). The panel is DETERMINISTIC: the profit rate, the schedule table, and Not stated for Musharaka. |
| HA / DR notes | `docs/DEPLOYMENT-HA-DR.md` §4 (invariant row, gate row), §8 (the per-module table, the week-4 cache path) | One Sharia round per (reference, round); the per-module table for FinExtract, AI CAM (and its ten services) and Auto-scoring. Each module has 1 instance, EFS restore, RTO / RPO Not stated, and the owning service's behaviour while it is down. |
| AWS acceptance criteria | `docs/DEPLOYMENT-AWS.md` | Network N1–N5, edge E1–E6, data D1–D5 and secrets / supply chain S1–S6, as acceptance criteria for the cut S3 templates, plus known gaps. |
| Load suite | `scripts/perf_load_suite.py`, `config/perf/targets.json` (`helix.perf.targets/1`) | Standard library only. It boots a private PostgreSQL 16 and a `PerfStack` (`-Xms1g -Xmx1g`, private gateway on the shipped Theme L limits) on OS-assigned ports, with principals rotating per virtual user. Gates: p90 and p95 per class at nominal and peak load, zero unexpected statuses, and correctness (figures byte-identical after the run). Degradation is reported, not gated. Exit codes: 0 pass, 1 gate failure, 2 not run. `--selftest`: 29 checks. It is NOT in `run_regression.py`. |
| CI | `.github/workflows/ci.yml` job `deploy-perf-static` (after `supply-chain`, before `backend`) | The SHA-pinned checkout with `persist-credentials: false` and a 5-minute timeout. One step: `python3 scripts/perf_load_suite.py --selftest`. `check_deploy_templates.py` did not land (S3 cut), so there is no step for it. |

## 2. Commits

In order, all on `claude/bdb-w3-e-islamic-aws`:

| Commit | What |
|---|---|
| `c24e2f4` | Theme T1 backend: Islamic facility types, the stage approval declaration, the Sharia review and the routing gate |
| `c794052` | Theme T2: profit-rate pricing (`IslamicPricingSchema`, `detail.islamic`, the BH-CBB content file) |
| `c056eb5` | `e2e_islamic_finance`, the Sharia board card and the Islamic contract panel, the stack-free UI suite |
| `e412c7c` | Theme T / S1 docs: the BH-CBB row, the HA / DR rows and per-module table, `DEPLOYMENT-AWS.md` |
| `98eec54` | Theme S2: the load suite, the targets file, one measured run, the CI job |
| `e1d092f` | Fixes for the independent review's seven confirmed findings (section 5) |
| (this file's commit) | This hand-off |
| `591f538`, `dca3c3b`, `d472e09`, `c465939` | The integration review's fixes (section 5b), on the integration branch `w3fx-e` |
| `4e76f46`, `26579bf`, `583ea88`, `3db0944` | The follow-up round's fixes (section 5c), on `w3fx-e`; this file is updated in the commit after them |

## 3. Migrations (both lines)

| Service | SQLite | PostgreSQL twin | What |
|---|---|---|---|
| workflow-service | `V1.250__t_stage_approval_action.sql` | `V1.250__t_stage_approval_action.sql` | `workflow_stage_states.approval_action`, `approval_min_quorum` (nullable) |
| decision-service | `V99.8.250__t_sharia_reviews.sql` | `V99.8.250__t_sharia_reviews.sql` | `sharia_reviews` (unique on reference + round), `sharia_opinions` (unique on review + scholar) |

config `V2.25x` and risk `V109.25x` were reserved and not needed. `check_migration_parity.py`: OK.

## 4. Verification

Two code states were verified. The FIRST state is the code through `98eec54` plus the review fixes in the working
tree (frontend and test scripts current, jars built before the backend fix). The FINAL state is `e1d092f` and later
(clean rebuild, fresh stacks). Nothing after `e1d092f` touches code.

| Step | State | Result |
|---|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | final | BUILD SUCCESS (offline, `-o`) |
| Fresh `HELIX_DATA_DIR`, `run-all.sh`, full `run_regression.py` | first | **203 / 204 suites PASS, 15,596 assertions passed, 3 failed** (report `regression-reports/20261222T113626.md`). Every pre-existing suite is green, so nothing that was green before broke. The 3 failures are all in `e2e_islamic_finance`. They are exactly the three assertions written for the review fixes (the direct engine vote, the RM of record, the mixed sublimit), run against jars that did not yet contain the fix. The week-2 head ran 203 suites; this run has 204, the new one being `e2e_islamic_finance`. |
| `e2e_islamic_finance` (new) | final | **52 passed, 0 failed**. Before this run, the mixed-sublimit check was corrected to rate the deal first, so routing reaches the Sharia gate. |
| The brief's stay-green list, one fresh stack, in this order: `e2e_facility_vocabulary` 58 / 0, `e2e_facility_alias_resolution` 101 / 0, `e2e_cp_config` 160 / 0, `e2e_config_dimensions` 31 / 0, `e2e_workflow_engine` 102 / 0, `e2e_amendment` 42 / 0, `e2e_pricing_proposal_acts` 57 / 0, `e2e_bahrain_pack` 52 / 0, `e2e_auto_decisioning` 77 / 0 | final | all PASS |
| `e2e_smoke` | final | **549 / 0** on a fresh stack. When it ran LAST in the batch above it gave 547 / 2. The two failures are the book-wide checks "clean run produces no variances on freshly built book" and "ledger-consistent utilisation reconciles cleanly", which read the limit book the nine earlier suites had filled. In the full regression it runs first and gave 549 / 0. Nothing in lane e writes the limit ledger. |
| Full regression on the final jars | — | **NOT re-run.** It takes about 2.5 hours. The fix changed only `ShariaReviewService` (no other service, no migration, nothing that suites other than Islamic finance read), so the affected and stay-green suites above were re-run instead. |
| Load suite measured run (`perf_load_suite.py`) | `98eec54` | **PASS** on every gate. p95 at nominal: read 236 ms, write 217 ms, compute 202 ms. p95 at peak: 310 / 276 / 262 ms. 0 unexpected statuses, correctness OK, degradation about 1.3×, PostgreSQL 16.16, 4 CPUs. Report: `docs/handoff/w3-lane-e-perf/`. This is a reference measurement on this host, not a production capacity claim. It ran before the snapshot-status guard (B4); its snapshots carried pricing, so the correctness gate's input was usable. |
| `perf_load_suite.py --selftest` | final | PASS (29 checks) |
| Frontend: `npm ci`, `tsc --noEmit`, `vite build` | final | OK |
| `ui-contract-lint --strict` (all files) | final | 0 violations in 196 files |
| Every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens, session, export) | final | all exit 0 |
| `browser_smoke.mjs` | final | 85 passed, 0 failed, 0 page errors |
| `ui_contract_sweep.mjs` | final | 87 routes × 2 widths, 2,852 assertions, 0 failed |
| Lane suite `stackfree_islamic_finance.mjs` (`npm run e2e:stackfree:islamic`) | final | 27 passed, 0 failed |
| Static guards: `check_migration_parity`, `check_http_client_timeouts`, `gen_http_client_inventory --check`, `check_pinned_supply_chain` (14 files), `airgap_check` (18 checks) | final | all OK |
| `build_sbom.py --online` | — | Not run: no prompt and no dependency changed. |

**The integration-review fixes (section 5b, branch `w3fx-e`)** were verified without a stack: the clean reactor build
(`mvn -DskipTests -Dmaven.compiler.release=21 clean package`), `tsc --noEmit`, `ui-contract-lint --strict` on every
screen, every `npm run *:selftest`, `stackfree_islamic_finance.mjs` (36 passed, 0 failed; the two new card-body checks
mutation-tested), `py_compile` of the suite and `check_migration_parity` (no migration: the schema already allowed a
round per (reference, round)). The live suites were NOT run here: `e2e_islamic_finance` (its counts above predate the
new checks) and the stay-green list must be re-run on the merged jars.

**The follow-up round's fixes (section 5c, branch `w3fx-e`)** were verified without a stack as well: the clean
reactor build, `tsc --noEmit`, `ui-contract-lint --strict` on the changed screen and types, every `npm run *:selftest`,
`stackfree_islamic_finance.mjs` (38 passed, 0 failed; the convener-only and STALE reasons mutation-tested: with either
branch removed its check fails), `py_compile` of the suite and `check_migration_parity` (no migration: the projection's
`engine_approval_id` and the per-deal index were already there). The live suites were NOT run here.
`e2e_islamic_finance` now carries the new checks (the race's end state, the convener-only re-convening, the STALE
re-review, the engine down) and must be run, with the committee suites that read the engine's gate view
(`e2e_workflow_engine` above all) and the stay-green list, on the merged jars.

## 5. Independent review

Workflow `wf_d9f00528-170`: a backend lens and a frontend lens, each followed by an adversarial verifier told to
refute every finding. All seven findings were CONFIRMED and all seven are fixed in `e1d092f`.

| # | Lens | Severity | Finding | Fix |
|---|---|---|---|---|
| B0 | backend | important | The verdict counted every approval on the engine's gate, including a vote a scholar posted directly to `/workflow/.../approval-gates/SHARIA_REVIEW/record`, which skips the RM-of-record and convener checks. | An engine vote counts only when a projected `ShariaOpinion` exists for that voter with the same outcome. Any other vote is listed in `uncountedEngineVotes` and is not counted. The UI shows it as a warning. The e2e casts one directly: the verdict stays IN_REVIEW, approvals 0, routing 409. |
| B1 | backend | important | The duplicate-round probe in the e2e inserted a row missing NOT NULL columns, so it "passed" on a NOT NULL error rather than the unique index. | The probe fills every NOT NULL column and asserts the error names UNIQUE. |
| B2 | backend | important | No assertion reached the engine's declared-action check (a committee member posting directly to the Sharia gate, or a scholar to the credit committee gate). | Two direct engine posts, both 403: `cro` on SHARIA_REVIEW, and the scholar on APPROVAL. The suite also asserts the decision's `decision_mode == COMMITTEE` and a 403 for the scholar on `/decide`. |
| B3 | backend | nit | Composition and the fingerprint ignored sublimits, so a conventional OVERDRAFT sublimit under a Murabaha read ISLAMIC. | `withSublimits` adds sublimit product types to the composition, and the fingerprint (now `/2`) includes them. The e2e adds an OVERDRAFT sublimit: `ISLAMIC_DEAL_MIXED`, routing 409. |
| B4 | backend | nit | The load suite's correctness snapshot ignored the read's status, so two failed reads compared equal. | `snapshot()` raises on a non-200 or a pricing-less read, and the correctness gate is False when a snapshot is unusable. The measured report predates this guard; its snapshots carried pricing, so it stands. |
| F0 | frontend | important | The Sharia card did not reload when the workspace reloaded after a re-price or a facility edit, so it could show APPROVED for a deal that is now STALE. | `ShariaBoardCard` takes a `refreshKey` built from the pricing id, its acceptor and each facility's id / type / amount / tenor / sublimit count. |
| F1 | frontend | nit | The vote buttons did not state the RM-of-record refusal before the click. | The verdict carries a fail-soft `rmOfRecord` (or `rmOfRecordReason`). `voteBlock` states "RM ≠ SHARIA VOTER" before the click. `opinion()` still re-reads it strictly. |

### 5b. The integration review (fixed on `w3fx-e`)

A second review ran on the merged tree. Six of its ten findings were already closed by `e1d092f` (B0, B1, B2, F0,
F1); each was re-verified against the code and only the remaining gaps were fixed. Four were new.

| Id | Severity | Finding | Fix |
|---|---|---|---|
| e-correctness-1 | high | A send-back voids the engine's round, but the verdict kept the first round's stamp for good: a re-entered stage ran a round decision never saw, convene was 409 for ever, and the projection could hit its unique index after the engine accepted the vote. The deal could be stuck with no remedy, or route on a round the engine voided. | The verdict compares the round's stamp with the engine's live stage. A voided round reads NOT_CONVENED with `voidedRound`, never counts (B0's projected-opinion rule is unchanged; a round's projections never carry over), an opinion on it is 409 `SHARIA_ROUND_VOIDED` before the engine write, and convene opens round N+1 under the same lock and rules. A dissent stands across a void. The projection looks up (round, scholar) first. Decision in section 6. |
| e-correctness-3 | medium | A risk-service outage read as a false STALE: the verdict read risk fail-soft and took the null as "the price is no longer accepted", so a vote was refused 409 STALE. | The verdict reads risk strictly for an Islamic deal: with a round, an outage is the 502 naming risk-service; before a round, `currentPricing: NOT_STATED` with the reason (a 404 is still a true "no price"). The card states the reason before the click. |
| e-correctness-6 | low | Convene and opinion returned a fresh verdict read after the act was committed, so a transient read failure answered 502 / 404 for an act that was recorded. | Each act answers the verdict read afterwards, or 200 with `status: NOT_STATED`, the act as recorded and the upstream's reason. |
| e-conformance-6 | low | The stack-free suite claimed the HUMAN GATE badge and the empty render for a conventional deal, but never rendered the card that holds them. | `ShariaBoardCardBody` (the card for a verdict already read) is rendered: empty for NOT_APPLICABLE, the HUMAN GATE badge for IN_REVIEW. Both checks were mutation-tested (they fail when the branch or the badge is removed). |
| e-governance-1 | high | Votes cast on the engine directly bypassed the opinion gate's SoD. | Closed by B0. Remaining gap was coverage: the suite now casts direct votes as the RM of record, and as the convener after re-arming the empty round with `excludedActor: null` (the engine lets its convener change an empty round's terms); none counts, even when they meet the engine's own quorum, and routing stays 409. |
| e-correctness-4 | medium | The duplicate-round probe was vacuous. | Closed by B1. The check now also requires the error to name `round_no`, and a control inserts the same row as round 2 (accepted, rolled back). |
| e-conformance-3 | medium | No suite reached the engine's declared-action and minimum-quorum checks. | Closed by B2 for the action; the 403s must now name `sharia-board-vote` / `committee-vote` and the committee gate must be armed. Added: opening SHARIA_REVIEW at quorum 1 on the engine is 409. A stage without the block keeps accepting COMMITTEE_VOTE holders (every committee suite). |
| e-conformance-4 | low | The scholar-on-committee check did not assert committee mode. | Closed by B2 (`decision_mode == COMMITTEE` in the same check). |
| e-correctness-5 | low | The card did not refresh after a re-price in the workspace. | Closed by F0 (`refreshKey`). |
| e-conformance-7 | low | The vote buttons did not state the RM-of-record reason; convene could not state SHARIA_STAGE_NOT_IN_FLOW. | Closed by F1 for the RM. Added: the verdict states `stageInFlow` (fail-soft) and convene shows the reason before the click. |

### 5c. The follow-up round (fixed on `w3fx-e`)

The verifier of section 5b's fixes found them RESOLVED and raised four new findings. Every earlier fix is kept.

| Id | Severity | Finding | Fix | Commit |
|---|---|---|---|---|
| e-r2-1 | medium | An opinion that passed the IN_REVIEW check on round N could have its engine write land on the stage's NEXT entry (a send-back re-entered it in between), while its projection was stored on round N: the vote never counted, and a dissent was dropped with the voided round. | The verdict matches each engine vote to its projection by the engine approval id, across the deal's rounds (a projection with no id still matches by voter, in its own round). An approval so recorded counts in the round convened on that entry; a dissent stands wherever the workflow holds it (`standingDissents`, REJECTED). `opinion()` refuses a scholar already projected on the round before the engine write. When the vote lands on a new entry, the act answers 200 with a `recorded` note and both entry stamps on the audit, not the 409 the finding suggested: the engine recorded the vote, and lane e never answers an act the engine recorded as a refusal (section 5b, e-correctness-6). `e2e_islamic_finance` drives the race's end state (an engine vote, then its projection on the earlier round), with a control that the engine vote alone never counts. | `4e76f46` |
| e-r2-3 | medium | On a re-entered stage, re-convening a voided round was a 403 for anyone but the engine's last convener, and neither the card nor the server's reason said so. | The engine's gate view states `lastConvener` on a stage that declares its vote action (null elsewhere, so the committee views are unchanged but for the key). The verdict states `voidedRound.engineConvener` and `reconveneOnlyBy` and says so in its reason; decision refuses anyone else's convening 403 before any write, naming the convener and the send-back that leaves the stage PENDING; the card blocks Convene before the click with the same reason. | `26579bf` |
| e-r2-2 | low | A verdict whose gate read failed (and `stageInFlowReason`) quoted the shared client's "the action was NOT recorded" clause, also after an act the engine had recorded. | The fix is at the root: `ApprovalGateClient`'s two reads (`gate`, `history`) fail with the read's own message and no write clause; every write keeps its message byte-identical. The e2e stops the workflow engine in its last section and asserts the 502 and the `stageInFlowReason` name the failed read. | `583ea88` |
| e-r2-4 | low | The hand-off said a STALE round is not re-reviewed (week 4), but the code voids a STALE round on a send-back and convenes round 2. | The integrator's decision: keep the code, correct the docs (section 6, question 1a) and add the e2e. The texts that stated the old rule state this one too: the STALE reason, the `SHARIA_ALREADY_CONVENED` refusal, the convene javadoc, and the card's Convene reason for a STALE review (it said "one round per deal"). The e2e: STALE, convene 409 naming STALE, a send-back to before the stage, NOT_CONVENED with `voidedRound` on the old price, round 2 convened by another person on the re-accepted price, its votes alone counted, APPROVED, routed on round 2. | `3db0944` |

### 5d. The third round (fixed on `w3fx-e`)

The verifier of section 5c's fixes found them RESOLVED and raised one defect and three nits. Every earlier fix is kept.

| Id | Severity | Finding | Fix | Commit |
|---|---|---|---|---|
| e-r3-1 | medium | e-r2-1 matched a projection to its engine vote in any round, so an approval given on round N (price P1) whose write landed on the next entry counted in the round convened there even after a re-price and re-accept had pinned P2: with one more approval the deal routed on a price the scholar never reviewed. | The verdict counts an approval projected on another round only when that round's pricing id and fingerprint are the counting round's; otherwise it is `uncountedEngineVotes` with `basis: OTHER_PINS`, `givenInRound` and a reason naming both prices and the send-back to before the stage (the engine takes no second vote from the scholar on that entry). A dissent still stands wherever it is held. A voided round states `voidedRound.heldOnEntry` (each held approval with `samePins` against the deal as it stands), and convene refuses 409 `SHARIA_ENTRY_HOLDS_OTHER_PINS` before any engine write when one was given on other pins: a round there could never hear that scholar. The way forward is a send-back to before the stage (a fresh entry); the e2e proves it routes on the new price. When the write lands after round 2 was already convened on the new price, nothing can refuse it in time, so it is listed OTHER_PINS and that entry's round can complete on the engine without it (stated IN_REVIEW, the send-back named): safe, never counted. | `f8d5965` |
| e-r3-2 | low | The race was reproduced by writing the projection into sqlite, so `opinion()`'s landedElsewhere branch (the audit's entry stamps, `recorded.note`, the 200 carrying `recorded`) never ran, and the dissent was injected onto an APPROVED round, a state the race cannot reach. | A TEST-ONLY `ShariaOpinionTestPause` holds an armed deal's opinion after every check and before its engine write. The bean and its endpoint (`/api/sharia/_test/opinion-pause`) exist only with `helix.sharia.opinion-test-pause-enabled=true`: default false, set by nothing shipped (not `run-all.sh`, not compose), listed with the other test switches in `DEPLOYMENT-AWS.md` S5; the suite sets it on its own private decision boot. `inject_projection` is gone: both races run through the real `opinion()` (the dissent checked at round 2 IN_REVIEW, 1 of 2), and the checks fail without the landedElsewhere branch (no `recorded`, no stamps, no note). | `b4557ee` |
| e-r3-3 | low | `standingDissents` was not declared on `ShariaVerdict` nor shown, and a raced opinion's `recorded.note` never reached the screen. | Declared; the card shows "Dissent held on another entry of the stage" (scholar, rationale, when) through Notice and DataTable, and the act's `recorded.note` as a Notice after the act (`recordedNoteOf`). An OTHER_PINS vote is listed with the server's reason, never as "without a Sharia board opinion". The voided reason itself now names an approval held on the same pins (it counts in the round convened there). | `ac7d9e8` |
| e-r3-4 | low | (a) conveneBlock still said "one round per deal"; (b) the raced APPROVE note promised it counts in "the round convened on next"; (c) a voided round on a stage closed again on its current entry (engine votes met its quorum) read "convened again" with Convene enabled, though the engine refuses a closed stage. | (a) "already convened on this deal — a send-back of the workflow voids this round". (b) It counts only in a round convened on that same entry on the pins its round reviewed; a further send-back leaves it uncounted and the scholar votes afresh. (c) `voidedRound.stageClosed`; the reason says no round opens there and a send-back to or before the stage re-opens it; Convene is blocked before the click with that reason; the e2e asserts the convening is 409. | `f8d5965`, `ac7d9e8` |

Verified without a stack: the clean reactor build, `tsc --noEmit`, `ui-contract-lint --strict` on the changed files,
every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens, session, export, rtl, i18n),
`stackfree_islamic_finance.mjs` (48 passed, 0 failed, on an OS-assigned port), `py_compile` of the suite and
`check_migration_parity` (no migration: nothing stored changed). The live suites were NOT run here:
`e2e_islamic_finance` carries the new checks and must be run on the merged jars, with `e2e_workflow_engine` and the
stay-green list.

The verifier found all four RESOLVED and raised one low item, fixed by the integrator: `voteBlock` consulted only the
round's own opinions, so a scholar whose vote the workflow already held on the entry but the verdict did not count
(OTHER_PINS, or cast on the gate directly) saw Approve / Reject enabled and met the engine's 403 on the click. It now
blocks that scholar before the click, naming why and (for OTHER_PINS) the send-back to before the stage; two new
stack-free checks (50 in all) fail on the old card. Left as a liveness note, not a governance defect: when a raced
approval lands after round 2 was convened on new pins, the IN_REVIEW reason could say at once that the round cannot
reach its quorum without a send-back (it says so when the engine completes the stage).

## 6. Decisions taken (the conservative defaults)

- **One standing Sharia round per deal** this week. An amendment touching an Islamic facility is refused (409 `SHARIA_REREVIEW_REQUIRED`) rather than reopening a round.
- **A STALE round is re-reviewed through the workflow** (the integrator's decision, follow-up round). A STALE round (the price or the facilities moved after the review) is not re-convened while it stands (409 `SHARIA_ALREADY_CONVENED`, naming the send-back). A send-back to or before `SHARIA_REVIEW` voids it like any round (the verdict checks the void before STALE), and the board then re-reviews the deal as round N+1 on the re-accepted price and the facilities as they then stand: a fresh quorum on fresh pins, no vote of the STALE round counted. The STALE reason, the convene refusal and the card name that way forward.
- **A round the workflow voided never counts, and the way forward is the ordinary convene.** A send-back to or before `SHARIA_REVIEW` voids the engine's round (and a re-entry starts a new one). The verdict then reads NOT_CONVENED with `voidedRound`, routing stays 409 `SHARIA_APPROVAL_REQUIRED`, and opinions are refused 409 `SHARIA_ROUND_VOIDED` before any engine write. A person holding WORKFLOW_ADVANCE convenes again under the same rules (an accepted price of record, the stage in the flow, `ClusterLock` + `KeyedLock` + the unique index): round N+1 is opened on the engine's live stage, pinned afresh, and scholars of the voided round may vote again. The voided round's row and opinions stay, read-only. Nothing the board approved is reused: the engine itself discarded the round. Engine rule to know: on a stage the cursor has re-entered (not PENDING), only the last convener may change the gate's terms; a send-back before the stage leaves it PENDING, where any WORKFLOW_ADVANCE holder may convene. The engine's gate view states that person (`lastConvener`, on a stage that declares its vote action), the verdict names them (`voidedRound.engineConvener`, `voidedRound.reconveneOnlyBy`, the reason), the card blocks Convene for anyone else before the click, and decision refuses anyone else's convening 403 before any engine write.
- **A dissent stands across a void, and wherever the workflow holds it.** A REJECTED round stays REJECTED after a send-back, and convene is 409 `SHARIA_REJECTED`; the RM may withdraw the deal. An opinion whose engine write landed on the stage's next entry (a send-back re-entered the stage while it was being recorded) is projected all the same, with its engine approval id, and counted where the engine holds it: an approval in the round convened on that entry, a dissent always (`standingDissents`). The act answers 200 with the verdict and a `recorded` note saying where the vote landed, not a refusal of a vote the engine holds.
- **No route of any kind until APPROVED**: automated or human, decline or approval, including an H.4 override or appeal. A REJECTED deal is left to its RM to withdraw.
- **REJECTED takes precedence over STALE**: a dissent is not erased by a later change to the deal.
- **Engine votes never count**: only opinions recorded through `ShariaReviewService`, which applies the SoD checks, move the verdict. When direct votes meet the engine's own quorum, its round closes and takes no further opinion; the verdict says so and names the way forward (a send-back voids the round; the board is convened again). Section 8 asks whether to close the engine door instead.
- **An unread price of record is never a verdict.** With a round convened, the verdict needs the price to check its pins, so a risk-service outage is a 502; before a round it is stated NOT_STATED.
- **The "Islamic window" flag (`DealStructure.islamic`) does not trigger the gate.** The verdict quotes it as a note only, because `e2e_smoke` sets it on a conventional deal.
- **Classification is by canonical facility type only.** No alias resolution is used for the gate, and the Islamic types are not added to CODE_VALUE.
- **An absent `ShariaReviewService` bean refuses Islamic deals**; it never lets them through.
- **Capital is unchanged**: CCF 1.0 funded and the standard exposure class.
- **The RM-of-record read in the verdict is fail-soft** (display only); the opinion path re-reads it strictly and fails closed.
- **The seed grants no one SHARIA_BOARD.** Remedy: an ACCESS_ADMIN maker submits an ACTOR_ROLE record adding `SHARIA_BOARD` to each scholar, a different checker approves. A FACILITY_TYPE_REGISTRY that predates the canonical types reconciles through the existing registry reconciliation (`e2e_facility_vocabulary`).
- **S3 cut whole** (Terraform and its lint land together or not at all), so CI runs only the perf selftest.

## 7. What was cut, and what week 4 must pick up

**S3, the AWS Terraform reference and `scripts/check_deploy_templates.py`, was cut entirely.** Nothing of it is in
the tree: no `.tf`, no `deploy/aws/services.json`, no stub lint. The acceptance criteria it must meet are written in
`docs/DEPLOYMENT-AWS.md` (N1–N5, E1–E6, D1–D5, S1–S6). Week 4 scope:

- `deploy/aws/` Terraform for ECS Fargate. Pin provider versions exactly; take images by a digest variable; make the region a required variable with no default and no cross-region replication. Read the `services.json` catalogue with `jsondecode` / `for_each`. It must contain:
  - the VPC (private subnets in 2+ AZs, no NAT or internet gateway, VPC endpoints);
  - RDS PostgreSQL 16 Multi-AZ (encrypted, deletion protection, 35-day backups, `rds.force_ssl=1`);
  - the S3 DMS bucket (versioned, SSE-KMS, four public-access blocks, a TLS-only and VPC-endpoint policy, no expiration);
  - the internal ALB (TLS 1.2+, `drop_invalid_header_fields`, `idle_timeout` ≥ 900 s).
- `scripts/check_deploy_templates.py` (stdlib) asserting each criterion in `DEPLOYMENT-AWS.md`, plus the catalogue against `run-all.sh` and compose. Add one step for it to `deploy-perf-static`.
- The PostgreSQL concurrency proof of "one Sharia round per (reference, round)" in `e2e_postgres_profile.py`: two concurrent convenes, one 409, one row. Lane e did not edit that file this week. Today the proof is `e2e_islamic_finance` on SQLite (the unique index refusing a duplicate).

## 8. Open questions for the owner (answer-changing only)

1. **Direct engine votes.** An engine vote is never counted. But one cast directly on the engine's gate (bypassing `ShariaReviewService`) can still meet the engine's own quorum and complete the stage, after which no real opinion can be recorded on that round. It is safe, and no longer stuck: a send-back voids the round and the board is convened again (section 6). Should the engine's `recordApproval` refuse a declared `SHARIA_BOARD_VOTE` unless it comes from the decision service (a SERVICE principal recording on behalf of the scholar), so the detour is never needed?
1a. **A re-review after a change.** A voided or STALE round is re-reviewed as round N+1 after a send-back to or before the stage (section 6); an amendment touching an Islamic facility is still refused. Must round N+1's scholars be different people from the voided / STALE round's (today they may vote again), and should week 4 let an amendment re-open the review the same way?
2. **May a decline route without the Sharia review?** Today nothing routes until APPROVED.
3. **Strict classification once week 4 adds bank aliases:** must the gate classify strictly, so that an aliased Islamic type cannot route as conventional?
4. **CODE_VALUE enablement** of the Islamic types for the facility pickers.
5. **CBB / IFSB risk weights** for Islamic exposures, Musharaka especially (capital is unchanged today).
6. **The Islamic-window flag**: should `DealStructure.islamic` trigger the gate on a conventional-type deal?
7. **The Musharaka profit-sharing ratio's source** (today Not stated).
8. **The optimiser and concessions on the profit rate** run unchanged. Is a concession on a Murabaha's profit rate acceptable without a new Sharia round?
9. **The BRD endpoint mapping** for the load suite's classes (the shipped map is a default), and **a degradation bound** (reported, not gated).
10. **k6 / Gatling** instead of the stdlib driver; **ECS vs EKS / Helm**; **data residency** (no cross-region replication); **an internal ALB by default**; **task-role S3 credentials** (`S3DocumentStore` reads static keys today); **terraform validate in CI**.

## 9. Proposed CLAUDE.md text

Add to "Conventions and footguns":

- **An Islamic deal routes only on an approved Sharia review, and only opinions recorded through the review count**
  (Theme T, decision V99.8.250, workflow V1.250). A deal whose facilities and sublimits are all MURABAHA / IJARA /
  MUSHARAKA (helix-common `IslamicContract`) is ISLAMIC; any mix is 409 `ISLAMIC_DEAL_MIXED`. The one `readRoute` line
  `shariaGate` refuses every route (automated, human, H.4) until `GET /decision/api/sharia/{ref}` is APPROVED
  (`SHARIA_APPROVAL_REQUIRED` / `SHARIA_REJECTED` / `SHARIA_REVIEW_STALE`); a conventional deal has no `sharia` key.
  - A WORKFLOW_DEFINITION stage may declare `approval: {action, minQuorum ≥ 2}` (draft 400, sign-off 409). The engine
    then checks that action on the gate, never COMMITTEE_VOTE.
  - Convene: a person with WORKFLOW_ADVANCE, after the price is accepted, under `ClusterLock decision.sharia-convene`.
  - Opinion: `SHARIA_BOARD_VOTE`, never the RM of record or the convener. A vote cast directly on the engine is
    `uncountedEngineVotes`, never counted.
  - A send-back to or before the stage voids the round (the engine's entry stamp moved), a STALE one too:
    NOT_CONVENED with `voidedRound`, opinions 409 `SHARIA_ROUND_VOIDED`, and convene opens the next round on fresh
    pins (on a re-entered stage only the engine's last convener, `voidedRound.reconveneOnlyBy`). A projection is
    matched to its engine vote by `engineApprovalId` in any round, so a vote the engine recorded on the next entry
    counts there, an approval only in a round on the pins it was given on (else `OTHER_PINS`, and convene on such an
    entry is 409 `SHARIA_ENTRY_HOLDS_OTHER_PINS` until a send-back to before the stage); a dissent stands across a
    void and wherever the engine holds it. The test-only opinion pause (`helix.sharia.opinion-test-pause-enabled`) is
    set only on a suite's private boot.
  - The verdict reads risk strictly once a round exists (an outage is 502, never STALE); an act whose read-back fails
    answers NOT_STATED with the act as recorded.
  - The round pins the accepted pricing id and `sharia-fingerprint/2` (facilities + sublimits); either moving is
    STALE. REJECTED beats STALE. An amendment touching an Islamic facility is 409 `SHARIA_REREVIEW_REQUIRED`.
  - The seed grants no one SHARIA_BOARD.
  - `DealStructure.islamic` (the Islamic-window flag) is a note, not a trigger. `e2e_islamic_finance`.
- **Islamic profit-rate pricing is a figure beside the price, never a second price** (Theme T2). A PRICING pack's optional
  `islamic` block (helix-common `IslamicPricingSchema`; draft 400, sign-off 409, engine) adds `detail.islamic` with
  `profitRate == recommendedRate` and the Murabaha installment / profit / sale price or Ijara rental, rounded HALF_UP to
  the currency's minor units. The Musharaka ratio is Not stated. `recommendedRate`, `raroc`, `breakdown` and capital
  are byte-identical; a conventional deal carries no `detail.islamic`.
- **`scripts/perf_load_suite.py` is a reference measurement, not a regression suite** (Theme S2). It runs on a private
  PostgreSQL + `PerfStack` (own JVM flags, OS-assigned ports) with targets from `config/perf/targets.json`. It is NOT
  in `run_regression.py`. CI runs `--selftest` only (`deploy-perf-static`). Exit 2 = not run.
