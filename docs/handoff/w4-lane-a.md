# BDB fast build, week 4, lane a: handoff — Theme Q servicing

**Last tier reached: A2 (both "must" tiers), built and verified.** A3 (settlement), A4 (DEFERRAL / POSTPONEMENT) and
A5 (restructure link) were cut, following the brief's rule to finish and verify the earlier tiers rather than half-build
the later ones. Every amendment type in `SERVICING_POLICY` ships disabled, and the validator refuses to enable any of
them (`SERVICING_TYPE_NOT_BUILT`), so no switch is ON ahead of its safety net. Branch `claude/bdb-w4-a-servicing`, cut
`f1cd787bbb1109c941c5e1ac3e03d839a5098de4`. `docs/SERVICING.md` is the functional description.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Servicing policy | helix-common `facility/ServicingPolicy`; config `MasterController.gate()`, `ServicingSeeder` (`@Order(30)`) | `SERVICING_POLICY/DEFAULT` (illustrative, jurisdiction null). Holds the methods, frequencies, the tenor / moratorium caps and the amendment types. One validator runs at submit, at approval and on every read. `enabled: true` is 400 `SERVICING_TYPE_NOT_BUILT` for every type, because `BUILT_TYPES` is empty. Seeds `AR_DEFERRAL`, `AR_POSTPONEMENT` and `AR_SETTLEMENT` absent-only. |
| Schedule engine | decision `RepaymentScheduleEngine` | Deterministic `servicing-schedule/1`. Methods EMI / EQUAL_PRINCIPAL / BULLET; frequencies MONTHLY / QUARTERLY. Interest is periodic (rate × period / 12) and the moratorium is interest-only. Rounding is HALF_UP to the currency's minor units, with the residue on the last row, so the closing balance is exactly 0. No model call. |
| Schedule of record | decision `ServicingScheduleService`, `RepaymentSchedule(Row)`, V99.8.270 | Maker-checker: proposer ≠ confirmer, both persons. Each change is a new version; one ACTIVE version per facility (unique index). The rate is only the accepted price of record or benchmark + spread, never indicative. Refused for an Islamic facility (`SERVICING_ISLAMIC_NOT_SUPPORTED`) and for a closed or closing facility. |
| Simulator + print | decision `RepaymentSimulatorService`, `PrintService.repaymentSimulation` | `GET /decision/api/servicing/simulate` writes nothing. Each input states its source (ENTERED / FACILITY_OF_RECORD / POLICY_DEFAULT). The print page is escaped, its first head element is the nonce CSP, and it is headed NOT A SCHEDULE OF RECORD. |
| Servicing status | decision `ServicingStatusService`, `ServicingController` | Per facility: OPEN / CLOSURE_REQUESTED / CLOSED, the schedule of record, the ledger. |
| Limit cancellation | limit `LimitCancellationService`, `LimitCancellationController`, `LimitCancellation`, V2.270 | Maker (CREDIT_OPS / CAD_OPS) ≠ checker (CAD_HEAD / CREDIT_ADMIN / CREDIT_HEAD). Refused on an outstanding balance, an interchangeable line or a CLOSED node. On approval: reserved amounts are released (`RELEASE_RESERVE` ledger rows), the subtree is CLOSED and the ancestors are reduced by the line's sanctioned amount (one currency, else 409 `LIMIT_CANCEL_CURRENCY`). One `LimitLedgerLocks.lockAll` is the first statement of the transaction. One open request per node (unique index). |
| CLOSED guards | limit `LimitService.setStatus / extend / resyncFacility`, `UtilisationService.applyOne` | 409 `LIMIT_CLOSED` on utilise / reserve / status / extend / resync of a CLOSED node. Idempotent replays still answer. The EOD batch already skips non-ACTIVE nodes. |
| SERVICE closure door | `POST /limits/api/limits/cancellations/facility-closure` (`helix.limit.closure.writers`, default `system.decision-service`; on `ApiClientScopes.INTERNAL_ONLY`) | Idempotent on the closure ref. A node a person already cancelled answers `alreadyClosed`. |
| Facility closure REPAID | decision `FacilityClosureService`, `FacilityClosure`, V99.8.271 | Readiness reads eight blocking checks and states each one's source: outstanding, pending repayments, open drawdowns, open amendments, open collections case, open CAD items, open DOCUMENT / CONDITION MER items, and the schedule's status. Recurring MER renewals are listed as non-blocking; interest receivable is NOT_STATED. Request (LOAN_OPS / CREDIT_OPS / CAD_OPS) names every blocker in one sentence. Approval (CAD_HEAD / CREDIT_ADMIN / CREDIT_HEAD, ≠ requester, persons) re-checks, then closes the limit through the SERVICE door. Reasons other than REPAID are 400 `CLOSURE_REASON_NOT_BUILT`. One open closure per facility (unique index). |
| FACILITY_CLOSED guards | `FacilityServicingState.requireOpen`; hunks in `FacilityAmendmentService`, `RepaymentService` (record + ingest), `DisbursementService.request`, `ServicingScheduleService.propose` | Each takes `KeyedLock("facility-servicing", "<ref>/<fac>")` inside the act's transaction, then refuses 409 `FACILITY_CLOSED` / `FACILITY_CLOSURE_PENDING`. This covers every amendment type and the core-banking repayment ingest (decision 13). |
| Servicing amendment hook | decision `ServicingAmendmentService` | The propose guard. `approveServicing` is 409 `SERVICING_TYPE_NOT_BUILT`, unreachable while every type is disabled. No dependency on `FacilityAmendmentService`. |
| UI | `ServicingCard.tsx` (Deal Workspace `ws-servicing`), `RepaymentSimulator.tsx` (Pricing Lab fold), Masters row, `api.ts` `servicing` | Schedule propose / confirm / reject, the closure readiness and request / approve / reject panel, and the limit-cancellation panel. Human gates are `GateButton`s that show the SoD reason. The simulator and its print. |
| Docs | `docs/SERVICING.md`; `docs/DEPLOYMENT-HA-DR.md` §4 rows; `docs/HTTP-CLIENT-INVENTORY.md` regenerated (new `ServicingClient`) | |

## 2. Commits

```
5225dabe Theme Q A2: e2e_limit_cancel reads closedNodes as the list it is
1e751e29 Theme Q A1/A2: review fixes — own-share reservation release, closure decide lock, engine tenor ceiling, UI gates, stronger suites
8e61c93e Theme Q A1/A2: servicing browser suite, simulator reads the flat answer, SERVICING.md, HA-DR rows, inventory
5f3b9c34 Theme Q A2: facility closure and limit cancellation in the Servicing card
23b16384 Theme Q A2: e2e_facility_closure, closure guards take the facility-servicing lock, both suites registered
71837574 Theme Q A2: e2e_limit_cancel
ab23badb Theme Q A2: limit cancellation (limit V2.270) …; facility closure REPAID (decision V99.8.271) …
33dd2d04 Theme Q A1: Servicing card, repayment simulator, Pricing Lab mount, SERVICING_POLICY in Masters
99f7f21a Theme Q A1: e2e_repayment_simulator and e2e_servicing_schedule, the shared servicing fixture
324e36df Theme Q A1: servicing policy, schedule engine, schedule of record and simulator (backend)
(then this handoff)
```

## 3. Migrations

| Service | SQLite | PostgreSQL twin | Shape |
|---|---|---|---|
| decision-service | `V99.8.270__q_repayment_schedules.sql` | same version + description | new `repayment_schedules`, `repayment_schedule_rows`; unique ACTIVE per facility |
| decision-service | `V99.8.271__q_facility_closures.sql` | same | new `facility_closures`; `ux_facility_closure_open` (`status IN ('REQUESTED','APPROVED')`) |
| limit-service | `V2.270__q_limit_cancellations.sql` | same | `limit_nodes` + nullable `closed_at`, `closed_by`, `closure_ref`; new `limit_cancellations`; `ux_limit_cancel_open`, `ux_limit_cancel_source`, `idx_limit_cancel_application` |

V99.8.272 and V99.8.273 (A3) and origination V106.270 (A5) are not used. They stay free, and are the only
servicing versions above the floor that the follow-up may take.

## 4. Verification

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | BUILD SUCCESS, both before and after the review fixes |
| Full `run_regression.py`, fresh `HELIX_DATA_DIR`, `run-all.sh` | **218 suites, 16,949 passed, 0 failed** (Overall PASS, 52 min). The week-3 head ran 214 suites and 16,714 assertions; the four new suites are included. This run used the jars built at `8e61c93e`, before the review fixes. |
| After the review fixes: clean package, a second fresh `HELIX_DATA_DIR`, `run-all.sh`, then the four servicing suites | `e2e_repayment_simulator` 73/0 · `e2e_servicing_schedule` 53/0 · `e2e_limit_cancel` 77/0 · `e2e_facility_closure` 69/0 |
| Frontend: `npm ci`, `tsc --noEmit`, `vite build`, `ui-contract-lint --strict` (170 files) | OK, OK, OK, 0 violations |
| Every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl) | all exit 0 |
| `frontend/e2e/servicing_ui.mjs` (fixed build) | 28 passed, 0 failed |
| `frontend/e2e/browser_smoke.mjs` (fixed build) | 46 passed, 0 failed, 0 non-benign console errors |
| `frontend/e2e/ui_contract_sweep.mjs` (fixed build, after `contract_fixtures.mjs`) | 89 routes × 2 widths, 2,914 assertions, 0 failed |
| `check_migration_parity` · `check_http_client_timeouts` · `check_pinned_supply_chain` · `airgap_check` · `gen_http_client_inventory --check` | OK · OK · OK · 19 checks, 0 failed · up to date |
| `e2e_flyway_migration.py --service limit-service --version 2.270 --base <populated dir>` | **34 passed, 0 failed.** The base is a data dir built by the cut's own jar (worktree at `f1cd787`, limit at V2.120) and populated through its API (3 trees, 9 nodes). Every pre-existing column of every row is byte-identical; the three new columns are NULL on legacy rows; the full jar boots over it (schema self-check 24/24). |

Not run, and why:
- The decision-service harness run for V99.8.271 was not done. The migration creates one new table and touches no existing one, and the brief's decision run targets V99.8.273, which is A3 and was not built.
- The full regression was not repeated on the fixed jars. The fixes touch only lane a's own services (`LimitCancellationService`, `FacilityClosureService`, `RepaymentScheduleEngine`), two screens and lane a's suites. No helix-common change. The affected suites were re-run, as the brief asks.
- No PostgreSQL run (see §7).
- `build_sbom.py` was not re-run: no prompt, prompt-site file or dependency changed.
- No failure needed proving pre-existing against the cut.

## 5. Independent review

A Workflow ran three reviewer lenses that did not write the code: backend, frontend and test honesty. Each was
followed by an adversarial verifier that tried to refute every finding. All 15 findings were confirmed real, and all
15 are fixed. The affected suites were re-run on the fixed build (§4).

| # | Lens | Severity | Finding | Fix |
|---|---|---|---|---|
| B1 | backend | important | A cancellation released every subtree node's whole `reserved`. A reservation rolls up the parent chain, so a sublimit's reservation came off the root twice: the root's reservations were understated (a sibling's earmark lost) and `releasedReserved` was overstated. | `LimitCancellationService.execute` releases each node's OWN share (its reserved less its direct children's, taken before any release). `e2e_limit_cancel` §8 puts 1,000,000 on a sublimit and 2,000,000 on a sibling, then asserts one release of 1,000,000, the root left at 2,000,000 and the sibling line byte-identical. |
| B2 | backend | important | Closure approval cancelled the limit (irreversible, a remote call) before re-checking REQUESTED under a lock. A concurrent reject could commit, leaving the facility OPEN with its limit CLOSED. | Approve and reject of one facility's closure run under a `ClusterLock` (`decision.facility-closure-decide/<ref>/<fac>`), the pattern CLAUDE.md names for a critical section that calls another service. Approval re-reads the closure as REQUESTED under it before calling limit-service. |
| B3 | backend | important | The simulator never applied the policy caps, so `tenorMonths=2000000000` made the engine build an unbounded row list (a denial of service on decision-service). | `RepaymentScheduleEngine.MAX_TENOR_MONTHS = 480` (the validator's own ceiling), checked first in `compute`, so every caller is covered. `e2e_repayment_simulator` asserts 400 at once on the JSON and print paths. |
| U1 | frontend | minor | The draft's Reject was a plain button, so the proposer was not told beforehand that they cannot reject. | `GateButton` with the SoD reason; `servicing_ui` asserts it is disabled with the reason. |
| U2 | frontend | minor | Propose schedule was offered on a closed or closing facility. | Gated on `servicingStatus` with the reason. |
| U3 | frontend | minor | The Pricing Lab simulator had no facility to fill blank inputs from. | `RepaymentSimulatorFold` reads the deal's facilities itself, so the Pricing Lab mount line is unchanged. `servicing_ui` asserts the Facility field is there. |
| U4 | frontend | minor | Print / PDF used the form as edited after Simulate, not the simulation on screen. | It prints the parameters that produced the shown simulation. `servicing_ui` edits the tenor after Simulate and asserts the print still has 12 rows. |
| U5 | frontend | minor | On a deal with no limit tree, the closure panel showed an error. | A `LIMIT_NODE_NOT_FOUND` refusal reads as an info notice. |
| T1 | tests | important | Limit-cancel SoD was never exercised: the 403 came from the role gate. | §8: a person holding both roles requests, and their approve and reject are each 403 "Segregation of duties". |
| T2 | tests | important | No sibling line was compared (single-facility trees, `keep_nodes=set()`). | §8: a sibling line compared byte for byte. |
| T3 | tests | minor | The "writes nothing" checks could pass on failed calls. | Each prefilled call must answer 200 with rows first. |
| T4 | tests | minor | CAD_ITEMS_OPEN was never shown to block. | §2 opens a CAD case: eight blockers named, the item's code in the refusal, cleared by complying. |
| T5 | tests | minor | A schedule proposal on a closing or closed facility was untested. | §3 asserts 409 PENDING and §5 asserts 409 CLOSED, with no version written. |
| T6 | tests | minor | LIMIT_UTILISED at approval was untested. | §8: utilised after the request, refused at approval, still REQUESTED; then released and approved. `LIMIT_CANCEL_CURRENCY` is still not driven: a facility in a currency that is neither its parent's nor the base cannot be built through origination today. |
| T7 | tests | minor | No declared SERVICE or AI principal was tried, and the checks matched any 403. | Declared SERVICE and AI_AGENT identities holding the approve roles are refused 403 naming their kind on limit-cancel request / approve / reject and closure approve / reject. The by-name SERVICE check now asserts the kind. |

## 6. Decisions taken

The brief's thirteen stand as written. Where a decision covers a cut tier, it is the follow-up's rule.
1. Every servicing amendment type ships disabled, and the validator refuses enabling an unbuilt one. **Built; today that is every type.**
2. The schedule's rate is the accepted price of record or benchmark + spread, and interest is periodic. **Built.**
3. The schedule of record is maker-checker, and every change is a new version. **Built.**
4. A settlement concession may waive only accrued interest and the prepayment fee. *A3, cut.*
5. A quote is stated only on a current ledger. *A3, cut.*
6. Closure blockers are deal-level CAD and DOCUMENT / CONDITION MER items. Renewals are listed, and no interest receivable is stated. **Built.**
7. A closed facility still counts in the deal total, and origination's facility amount is untouched. **Built (nothing changed there).**
8. The facility closure and the limit cancel are operational maker-checker acts, not DoA-routed decisions. **Built.**
9. Servicing on an Islamic facility is refused, but a REPAID closure is allowed. **Built for the schedule.** The quote and amendments are cut.
10. A restructure is a take-out by a new deal. *A5, cut.*
11. `LIFECYCLE_SETTLED` goes out on REPAID and SETTLED closures. *The brief places the notice in A3, so it was cut with A3: an approved REPAID closure records NO notice today.*
12. There is one `SERVICING_POLICY/DEFAULT`. **Built.**
13. A core-banking repayment on a closed or closing facility is 409 with nothing written. **Built and asserted.**

Taken by this lane:
14. **Stop after A2.** A3–A5 are written follow-ups (§7), not partial code.
15. **A limit cancellation needs a zero outstanding balance on the whole subtree.** A reserved amount is released, not refused. An interchangeable line is refused (409); its group's shared headroom has no single owner to reduce.
16. **The ancestors are reduced by the cancelled line's sanctioned amount, in its own currency.** A currency mismatch on the path is 409 `LIMIT_CANCEL_CURRENCY`, with nothing converted and nothing written.
17. **The closure's limit step is the SERVICE door, called after the closure's checks and before the APPROVED write.** A refusal there leaves the closure REQUESTED (502 / 409 quoted). A retry is idempotent on the closure ref, and a line a person cancelled first is accepted as `alreadyClosed`.
18. **The PostgreSQL twin of V2.270 uses plain `numeric`** for the money columns, as the existing limit twins do.
19. **`PREFIXES` gains `FCL`, `LCN` and `SQ`, as the brief lists them.** `SQ` has no generator until A3. It is harmless: it only normalises `SQ-<n>` text in a prompt.

## 7. What was cut, and what must follow

The cut tiers, in follow-up order. The anchors are the brief's, and each was verified at the cut.
- **A3 settlement**
  - **Build:**
    - `SettlementQuoteService`: append-only `settlement_quotes` (`SQ-<id>`, decision V99.8.272), with the quote's print page at the `PrintService` anchor;
    - the SETTLEMENT amendment (V99.8.273): add `SETTLEMENT` to `ServicingPolicy.BUILT_TYPES` and implement `ServicingAmendmentService.approveServicing` for it;
    - `FacilityClosureService.REASONS_BUILT` += `SETTLED`, which needs the approved settlement amendment;
    - `LifecycleNotices.settled(FacilityClosure c)`, recorded in the approve transaction with dedupe `closure:<id>` on REPAID **and** SETTLED (decision 11), placed directly after `writtenOff(...)`.
  - **Assert** (`e2e_servicing_amendments` settlement half, `e2e_facility_closure` §7):
    - exactly one `LIFECYCLE_SETTLED` row, with no `amount` in the applicant vars;
    - the quote refuses a stale ledger;
    - the concession waives only interest and fee;
    - nothing moves a figure.
  - **Add a REPAID notice assertion to the existing §3–§4.**
- **A4 DEFERRAL / POSTPONEMENT**
  - **Build:** the amendment re-cuts the schedule of record as a new version, through the same confirm gate. Add the types to `BUILT_TYPES` only with their suite.
  - **Assert** (`e2e_servicing_amendments`): no edit of a confirmed version, and the totals reconcile.
- **A5 restructure link**
  - **Build:** origination V106.270 and closure RESTRUCTURED, with no notice and no automatic balance transfer.
  - **Assert:** suite `e2e_restructure_link`.

Not done inside the built tiers, and to be done:
- The PostgreSQL concurrency of the three new unique invariants was not exercised on a private PostgreSQL cluster. They are KeyedLock-first plus a unique index on both lines, and `check_migration_parity` passes. `e2e_postgres_profile.py` is lane e's file.
- A CAD open-item blocker is read and reported by readiness, but the suite does not drive a deal with an open CAD item into a closure refusal. The other seven blockers are driven end to end.
- Pre-existing, not changed: `LimitService.resyncFacility` applies a facility amount delta in the node's own currency without conversion. It now refuses a CLOSED node first.

## 8. Open questions for the owner

The brief's six, restated:
1. Should a closed facility leave the routing deal total and origination's view? Today it is counted (decision 7).
2. Are arrears allocation and penal interest in a settlement quote needed? Should accrued interest use a day count in the schedule itself?
3. Should DEFERRAL also allow capitalised interest, and should a floating schedule re-cut on a rate reset?
4. Should the CAD / MER closure blockers be per facility rather than per deal?
5. Should the policy be per jurisdiction, and should a reason code map to one servicing type?
6. Should a core-banking event on a closed facility be accepted (for example a late interest credit) rather than refused (decision 13)?

This lane's:

7. Should a REPAID closure notify the applicant before the settlement tier lands? It does not today (decision 11 was cut with A3). Without that, the borrower learns of the closure only from the bank's own channels.
8. Should a limit with a reserved amount be cancellable by releasing the reservation (today), or should cancellation be refused until the product processor releases it?
9. Should cancelling a line inside an interchangeable group be possible (today 409), and if so, which line of the group gives up headroom?

## 9. Proposed CLAUDE.md text

> - **Servicing is governed, deterministic and closes in two acts** (Theme Q, decision `Servicing*` / `FacilityClosureService`, limit `LimitCancellationService`, decision V99.8.270–271, limit V2.270). `SERVICING_POLICY/DEFAULT` (helix-common `ServicingPolicy`, one validator at submit, approval and read) holds the schedule vocabulary and the amendment types; a type is enabled only when its implementation is in `ServicingPolicy.BUILT_TYPES` (else 400 `SERVICING_TYPE_NOT_BUILT`) — never turn one on ahead of its suite. The schedule of record is `RepaymentScheduleEngine` (`servicing-schedule/1`, HALF_UP to minor units, no model), maker ≠ confirmer, every change a new version, rate only the accepted price of record or benchmark + spread; the simulator writes nothing and says so. A facility closes only through `FacilityClosureService` (REPAID today): readiness names every blocker with its source, requester ≠ approver (both persons), and the limit leaves the book only through limit-service's SERVICE door `POST /api/limits/cancellations/facility-closure` (idempotent on the closure ref). Every servicing write on a facility — amendment propose, repayment record and core-banking ingest, drawdown request, schedule propose — calls `FacilityServicingState.requireOpen` first (`KeyedLock("facility-servicing", "<ref>/<fac>")`, 409 `FACILITY_CLOSED` / `FACILITY_CLOSURE_PENDING`); a NEW servicing write does the same. A CLOSED limit node refuses utilise / reserve / status / extend / resync (409 `LIMIT_CLOSED`); a cancellation takes `LimitLedgerLocks` for the tree, obligor, its own refs and every subtree line in ONE `lockAll`, releases reservations, closes the subtree and reduces the ancestors in one currency. `e2e_repayment_simulator`, `e2e_servicing_schedule`, `e2e_limit_cancel`, `e2e_facility_closure`, `frontend/e2e/servicing_ui.mjs`.
