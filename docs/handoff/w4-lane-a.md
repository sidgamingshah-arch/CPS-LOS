# BDB fast build, week 4, lane a: handoff — Theme Q servicing

**Last tier reached: A5. All five tiers are built and verified.** The week-4 integration review's 17 findings are all
fixed; see *Integration review fixes* at the end (it supersedes §9's earlier draft and adds decisions 36–40).
- **What A5 does not have:** a screen to create or withdraw a restructure link. That is API only today; the Servicing
  card shows the link and offers *Request closure (restructured)*. This is the one written cut (§7).
- **Policy switches:** SETTLEMENT, DEFERRAL and POSTPONEMENT are in `ServicingPolicy.BUILT_TYPES`, each with its suite.
  All three ship `enabled: false`; turning one on is a maker-checker edit of `SERVICING_POLICY/DEFAULT`. No switch is
  ON.
- **Where it lives:** branch `claude/bdb-w4-a-servicing`, cut `f1cd787bbb1109c941c5e1ac3e03d839a5098de4`.
  `docs/SERVICING.md` is the functional description.

## 1. What was built

| Tier | Item | Where | Summary |
|---|---|---|---|
| A1 | Servicing policy | helix-common `facility/ServicingPolicy`; config `MasterController.gate()`, `ServicingSeeder` | `SERVICING_POLICY/DEFAULT`: one validator at submit, approval and every read. A type can be enabled only when it is in `BUILT_TYPES` (400 `SERVICING_TYPE_NOT_BUILT` otherwise). Seeds `AR_DEFERRAL`, `AR_POSTPONEMENT` and `AR_SETTLEMENT`. |
| A1 | Schedule engine | decision `RepaymentScheduleEngine` | Deterministic `servicing-schedule/1`: EMI / EQUAL_PRINCIPAL / BULLET, MONTHLY / QUARTERLY. Rounds HALF_UP to minor units; the last row absorbs the residue. Tenor ceiling 480. No model. |
| A1 | Schedule of record | decision `ServicingScheduleService`, V99.8.270 | Maker ≠ confirmer, both persons. Each change is a new version, with one ACTIVE version per facility. The rate is the accepted price of record or benchmark + spread. Refused for an Islamic facility and for a closed or closing one. |
| A1 | Simulator + print | `RepaymentSimulatorService`, `PrintService.repaymentSimulation` | Writes nothing. Each input states its source. The print has the nonce CSP first and is headed NOT A SCHEDULE OF RECORD. |
| A2 | Limit cancellation | limit `LimitCancellationService`, V2.270 | Maker ≠ checker. Releases each node's own reservation, closes the subtree, reduces the ancestors (one currency). One `LimitLedgerLocks.lockAll`. CLOSED guards on utilise / reserve / status / extend / resync. A SERVICE closure door is idempotent on the closure ref. |
| A2 | Facility closure REPAID | decision `FacilityClosureService`, V99.8.271 | Readiness states eight blocking checks, each with its source. Requester ≠ approver, both persons. Approval closes the limit through the SERVICE door under a `ClusterLock`. `FacilityServicingState.requireOpen` guards every servicing write. |
| A3 | Settlement quote | decision `SettlementQuoteService`, `SettlementQuote`, V99.8.272; `PrintService.settlementQuote` | Append-only `SQ-<id>`: outstanding principal + interest accrued from the last due date (or the schedule's start) + the prepayment fee, on the schedule of record. Stated only on a current ledger: arrears are 409 `SETTLEMENT_ARREARS_NOT_STATED`. A date on or after the next due date is 409. A fingerprint covers schedule, policy, pricing, ledger and figures. The print has the nonce CSP first and is headed NOT A CLOSURE. |
| A3 | SETTLEMENT amendment | `ServicingAmendmentService`, V99.8.273 | Waives only accrued interest and / or the fee (a principal waiver is 409; the collections write-off is its path). Routing is the TENOR_EXTENSION shape, lifted to the concession's own tier (a fresh exposure with a deviation). The quote is re-checked at proposal and approval. Approval moves nothing. |
| A3 | Closure SETTLED + notice | `FacilityClosureService`, `LifecycleNotices.settled` | SETTLED needs an APPROVED settlement amendment on the facility, checked at request, in the transaction and at approval. REPAID and SETTLED approvals record exactly one `LIFECYCLE_SETTLED` (dedupe `closure:<id>`); the applicant vars carry no amount. |
| A4 | DEFERRAL / POSTPONEMENT | `ServicingAmendmentService` (`cut`, `proposeRecut`), V99.8.273 | Re-cuts the ACTIVE schedule into a DRAFT version stored at proposal, so the approver decides the exact rows. That version is decided only through its amendment. DEFERRAL: rows k..k+n−1 interest only, recovered SPREAD or END. POSTPONEMENT: interest-only gap rows, then the remaining rows shifted; the facility of record and limit node tenor grow by m (absolute targets, idempotent on the amendment ref). |
| A5 | Restructure link | origination `RestructureLinkService`, `RestructureLinkController`, V106.270 | A person with `RESTRUCTURE_LINK`. Same counterparty; the source sanctioned; the new deal's structure open. `KeyedLock("restructure-link")` first, plus a partial unique index on (closes app, closes facility) WHERE ACTIVE. Withdraw needs a reason and an open structure. |
| A5 | Closure RESTRUCTURED | `FacilityClosureService`, `ServicingClient.restructureLinkClosing`, V99.8.274 | A linked facility closes only as RESTRUCTURED (REPAID / SETTLED: 409 `RESTRUCTURE_LINKED`), and only once the new deal is APPROVED / CONDITIONALLY_APPROVED / DISBURSED. The closure stores the link id and the restructuring deal; approval re-reads the link. No notice and no balance transfer. |
| A3–A5 | UI | `ServicingCard.tsx` | **A3 — Settlement fold:** quote, list with VALID chip, print, propose concession, approve / reject. **A4 — Deferral / postponement fold:** propose either, approve / reject, the re-cut draft shown. **A5 — Closure fold:** offers *Request closure (restructured)* when linked. One revision re-reads every fold after any act. Proposals are disabled, naming why, when the policy does not enable the type or any amendment on the facility is PROPOSED. |
| — | Docs | `SERVICING.md`; `DEPLOYMENT-HA-DR.md` §4 rows; `HTTP-CLIENT-INVENTORY.md` regenerated (A5 adds the `decision.servicing-origination` client) | |

## 2. Commits

```
d1acd2d Theme Q A3-A5: review fixes — reject under the servicing lock, retry-safe postponement, policy re-read at approval, card-wide refresh and policy gates, stronger suites
c797b77 Theme Q A5: restructure linkage (origination V106.270) and closure RESTRUCTURED (decision V99.8.274)
ac8415f Theme Q A4: DEFERRAL and POSTPONEMENT through the servicing amendment path
7a94f84 Theme Q A3: servicing_ui covers the settlement fold and the quote's print
c16b412 Theme Q A3: settlement quote, SETTLEMENT amendment, closure SETTLED
b326c0a Theme Q lane a: week-4 handoff (A1 + A2 built and verified; A3-A5 cut as follow-ups)
5225dab … 324e36d  A1 / A2 (ten commits, including their review fixes 1e751e2)
(then this handoff)
```

## 3. Migrations

Each SQLite migration has a PostgreSQL twin with the same version and description.

| Service | Migration | Shape |
|---|---|---|
| decision | `V99.8.270__q_repayment_schedules` | new `repayment_schedules`, `repayment_schedule_rows`; unique ACTIVE per facility |
| decision | `V99.8.271__q_facility_closures` | new `facility_closures`; `ux_facility_closure_open` |
| decision | `V99.8.272__q_settlement_quotes` | new `settlement_quotes` (append-only) |
| decision | `V99.8.273__q_servicing_amendment_terms` | `facility_amendments` + nullable `servicing_terms`, `settlement_quote_id`, `schedule_version_id` (the schedule's `base_version_id` / `amendment_id` and the closure's `settlement_amendment_id` were already in V99.8.270 / .271) |
| decision | `V99.8.274__q_closure_restructure_link` | `facility_closures` + nullable `restructure_link_id`, `restructuring_application_reference` (V99.8.271 lacked them) |
| decision | `V99.8.330__q_closure_limit_in_doubt` | `facility_closures` + nullable `limit_in_doubt_at` (integration review round 2, a-r2-3; lane a's integration-fix block 330–334) |
| limit | `V2.270__q_limit_cancellations` | `limit_nodes` + nullable `closed_at`, `closed_by`, `closure_ref`; new `limit_cancellations` |
| origination | `V106.270__q_restructure_links` | new `facility_restructure_links`; partial unique `ux_restructure_link_active` WHERE status = 'ACTIVE' |

## 4. Verification

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | BUILD SUCCESS at c797b77 and again with the review fixes |
| Full `run_regression.py`, fresh `HELIX_DATA_DIR`, `run-all.sh` (jars at c797b77) | **Overall PASS: 220 suites, 17,148 passed, 0 failed (58.6 min).** The week-3 head ran 214 suites / 16,714; this lane's A1/A2 run had 218 / 16,949. `e2e_lifecycle_rekyc` ran last. |
| After the review fixes: clean package, a second fresh `HELIX_DATA_DIR`, then every suite the fixes touch | `e2e_servicing_amendments` 137/0 · `e2e_restructure_link` 54/0 · `e2e_facility_closure` 74/0 · `e2e_servicing_schedule` 54/0 · `e2e_amendment` 36/0 · `e2e_repayment_simulator` 73/0 · `e2e_limit_cancel` 77/0 · `e2e_collections` 26/0 |
| `frontend/e2e/servicing_ui.mjs` (fixed build) | 41 passed, 0 failed; the policy is restored to all-disabled afterwards |
| `frontend/e2e/browser_smoke.mjs` (fixed build) | 85 checks passed, 0 failed; 0 uncaught page errors; 0 non-benign console errors |
| `frontend/e2e/ui_contract_sweep.mjs` after `contract_fixtures.mjs` (fixed build) | 89 routes × 2 widths, 2,914 assertions, 0 failed |
| Frontend: `tsc --noEmit`, `vite build`, `ui-contract-lint --strict` (170 files) | OK, OK, 0 violations |
| `npm run *:selftest`: case, nomenclature, workbench, lint, screens, session, export, i18n, rtl, work | all exit 0 |
| Static guards: `check_migration_parity` · `check_http_client_timeouts` · `check_pinned_supply_chain` · `airgap_check` · `gen_http_client_inventory --check` | OK · OK · OK · 19 checks, 0 failed · up to date |
| `e2e_flyway_migration.py`, decision V99.8.273, base populated with live rows | **28 passed, 0 failed.** The base is a live decision.db rolled back one version: columns dropped, the history row deleted, and the lane's SETTLEMENT / DEFERRAL / POSTPONEMENT rows deleted. Every pre-existing column of every row is byte-identical; the new columns are NULL on legacy rows; the jar boots over it. |
| `e2e_flyway_migration.py`, decision V99.8.274, the same method | **26 passed, 0 failed** |
| `e2e_flyway_migration.py`, limit V2.270 (A2; base built by the cut's own jar) | 34 passed, 0 failed |

Not run, and why:
- **The full regression was not repeated on the review-fix jars.** The fixes touch only:
  - lane a's own decision-service classes;
  - the amendment reject path (two lines: the servicing lock, for servicing types only);
  - one screen and lane a's suites.

  Every affected suite was re-run on the fixed build, together with `e2e_amendment`, which owns the shared reject path.
- **No PostgreSQL run.** Lane a does not own `e2e_postgres_profile.py` (§7). The regression's `e2e_postgres_profile` passed on the c797b77 jars, which include every migration twin.
- **No Flyway harness for V99.8.270 / .271 / .272 or V106.270.** Each creates new tables only. V106.270's index is partial on a new table.
- **`build_sbom.py` was not re-run.** No prompt, prompt-site file or dependency changed.
- **No failure needed proving pre-existing against the cut.**

## 5. Independent review (A3–A5)

**How it ran.** A Workflow ran three reviewer lenses over `b326c0a..HEAD`: backend, frontend and test honesty. Each
was followed by an adversarial verifier.
- 19 findings came back and 18 were confirmed. All 18 are fixed (d1acd2d).
- The one refuted finding (B4) was fixed anyway, as the more conservative behaviour (decision 30).
- The A1/A2 review (15 findings, all fixed in 1e751e2) is recorded in that commit and in the earlier handoff version.

| # | Lens | Finding | Fix |
|---|---|---|---|
| B1 | backend | **Failure:** a POSTPONEMENT approval could fail after origination committed the new tenor (a limit-service outage, or a local failure). It could then never be retried: every retry was 409 SCHEDULE_MOVED, leaving the facility of record moved while the limit and the schedule were not. | The approval accepts a facility tenor equal to either the proposal's base or the target. Both writes are absolute and idempotent on the amendment ref, so a retry completes. |
| B2 | backend | **Race (PostgreSQL, pool 10):** a reject running alongside an approval could overwrite APPROVED with REJECTED. The reject read the status without the lock, and `onRejected` returned silently on an ACTIVE version. | `FacilityAmendmentService.reject` calls `ServicingAmendmentService.lockForReject` first for a servicing type: it takes the facility lock and re-reads the status as stored (409 if it moved). |
| B3 | backend | **Garbled audit text:** the `SETTLEMENT_QUOTED` detail was unformatted, because `.formatted` bound only to the last literal. The quote ref sat in the fee's place and no figure was in the trail. | The format string is parenthesised whole. |
| B4 | backend (refuted, fixed) | **Stale policy at approval:** approval did not re-read SERVICING_POLICY. The verifier judged this by design; fixed as the conservative choice. | A type switched off since the proposal is 409 `SERVICING_TYPE_NOT_ENABLED`. Terms outside the current caps (count, months, recovery, facility tenor) are 409 `SERVICING_POLICY_MOVED`. Asserted in `e2e_servicing_amendments` §9. |
| U1 | frontend | **Stale closure fold:** approving a settlement did not refresh the closure fold. *Request closure (settled)* never appeared and readiness kept a stale blocker until reload. | One card-wide revision: any act in any fold re-reads every fold. |
| U2 | frontend | **Stale schedule list:** a re-cut proposal or approval did not refresh the schedule list. The draft the approver decides was not shown, and the schedule of record contradicted the facility table. | The same revision. |
| U3 | frontend | **Gate too narrow:** the concession gate saw only a pending settlement. Any PROPOSED amendment refuses it server-side, an ordinary tenor change included. | `gateFor` reads the deal's amendments (`/api/amendments/{ref}`) and disables every proposal while one on the facility is PROPOSED, naming it. |
| U4 / T6 | frontend / tests | **Cannot fail:** the quote row's VALID / currency check matched the column header and other folds' INR. | It is scoped to the quote's own row: the exact `CUR total` text and the `status-chip[data-status=VALID]`. |
| T1 | tests | **Guard never reached:** "not re-confirmed while a SETTLEMENT is PROPOSED" confirmed an ACTIVE version, so the DRAFT-status check refused it first. | A fresh ORIGINAL draft is confirmed while the settlement is PROPOSED: 409 `AMENDMENT_PENDING`; sx stays of record. |
| T2 | tests | **Wrong refusal:** "SETTLED is refused too" was refused for the missing amendment, not for the link. | A drawn linked deal (OLDS) with a settlement APPROVED: SETTLED is 409 `RESTRUCTURE_LINKED` and no closure is written. |
| T3 | tests | **Lift never exercised:** the concession lift was never driven, and its expected values came from the same response. | §7b, a 20M deal: the probe routes RM_HEAD, the concession routes CREDIT_OFFICER, `liftedByConcession` is true, the rule text names it, and an RM_HEAD approval is 403. Fails rather than skips. |
| T4 | tests | **Incomplete comparison:** POSTPONEMENT "moves only the tenor" compared only a few fields, and the tenor cap was untested. | Every facility field (only `tenorMonths` + `updatedAt` move), every limit line (only the facility line's tenor), the base SUPERSEDED, the tenor cap 400. |
| T5 | tests | **No snapshot:** no figures-of-record snapshot around the link or the RESTRUCTURED closure. | Both deals are compared byte for byte around link / withdraw / concurrent re-link. NEW is byte-identical around the closure. On OLD only the closed line and its ancestors' sanctioned amounts move. |
| T7 | tests | **Live-looking buttons:** on the shipped policy the proposals looked live and every click was 409. | The proposals are gated on the policy with the reason. `servicing_ui` asserts disabled on the shipped policy, then enables it, asserts the buttons are offered, and restores the policy in `finally`. |
| T8 | tests | **Uncovered refusals:** SETTLEMENT_WAIVER_NOT_ALLOWED, the quote re-check at approval, accrual from a paid instalment and DEFERRAL_NOTHING_DEFERRED were not driven. Y was missing from the "nothing written" check. | §7c drives the waiver refusal, `SETTLEMENT_QUOTE_MOVED` at approval (status still PROPOSED) and `DEFERRAL_NOTHING_DEFERRED` on a BULLET schedule. §3b pays Z's first instalment and recomputes the accrual from its due date. Y is in the check. |

Not driven by a suite: B1 needs a failure injected between two remote writes, and B2 needs two writers on PostgreSQL.
Both fixes are re-read-under-lock patterns already used elsewhere in the service.

## 6. Decisions taken

The brief's thirteen decisions stand as built:
1. Types ship disabled.
2. Rate of record.
3. Maker-checker schedule.
4. Concession waives interest and fee only.
5. A quote is stated only on a current ledger.
6. Deal-level CAD / MER closure blockers.
7. A closed facility stays in the deal total.
8. Closure and cancel are operational maker-checker acts.
9. Islamic facilities: servicing refused, REPAID allowed.
10. A restructure is a take-out by a new deal.
11. `LIFECYCLE_SETTLED` on REPAID and SETTLED.
12. One policy.
13. Core-banking events on a closed facility are 409.

Taken by this lane, each conservative (decisions 14–19 are A1/A2's, unchanged: limit cancel needs a zero subtree
balance; ancestors reduced in one currency; the closure's limit step is the SERVICE door; plain `numeric` twins; PREFIXES
`FCL` / `LCN` / `SQ`):

**A3, settlement**

20. "Current ledger" is outstanding ≤ the scheduled balance at the settlement date AND the interest confirmed on
    repayments value-dated after the schedule's `interestFrom` ≥ scheduled interest due (integration review
    a-correctness-3: like with like). Otherwise 409 (no arrears allocation, no penal interest).
21. A quote is valid to the end of its settlement date (UTC). It is re-verified by fingerprint at proposal and at
    approval; at approval an expired quote is refused.
22. A waiver of a component the policy does not list is 409 `SETTLEMENT_WAIVER_NOT_ALLOWED` (a policy refusal), not 400.
23. SETTLED is re-checked at request, inside the transaction and at approval.
24. The REPAID notice ships with A3 (decision 11), so the open question 7 of the earlier handoff is answered.

**A4, deferral and postponement**

25. A DEFERRAL block may not reach the last row, for END recovery too. A block with no principal is 400.
26. Row k must fall due after today at proposal and again at approval.
27. A POSTPONEMENT approval refuses a facility tenor that moved since the proposal, but accepts the target itself
    (retry). Facility tenor + m is capped by `schedule.maxTenorMonths`.
28. Confirming an ORIGINAL draft cut before a newer version became of record is 409 `SCHEDULE_MOVED`.
29. A DEFERRAL keeps the original principal plan (no EMI re-level). No arrears check on a re-cut.

**A3 / A4, approval**

30. Approval re-reads SERVICING_POLICY (review B4): a disabled type or a lowered cap refuses a PROPOSED amendment.
31. The reject of a servicing amendment takes the facility lock and re-reads its status (review B2).

**A5, restructure**

32. V99.8.274 adds the closure's link columns, because V99.8.271 lacks them. The version is the next free one above the
    lane's floor.
33. `RESTRUCTURE_SELF` means the same application, not only the same facility.
34. Readiness evaluates a linked facility as RESTRUCTURED (`closesAs`).
35. A link to a DECLINED deal cannot be withdrawn, because the declined deal's structure is locked. The facility it
    names therefore stays closable only as RESTRUCTURED, which can never be decided. This is the conservative reading;
    see open question 10.

## 7. What was cut, and what must follow

- **A5's link UI.**
  - **The gap:** creating and withdrawing a link is API only.
  - **To build:** a *Restructure* fold on the new deal's facility in `ServicingCard` (or the deal workspace). It picks
    one of the counterparty's sanctioned facilities through `POST /origination/api/applications/{ref}/facilities/{fac}/restructure-links`,
    lists the links (`GET …/restructure-links`), and withdraws with a reason. A `GateButton` names the
    `RESTRUCTURE_LINK` role and the structure lock.
  - **To assert:** `servicing_ui` creates, lists and withdraws, and shows the refusal on a locked deal.
  - **Already there:** the three client calls, in `api.ts`'s `servicing` namespace (`restructureLinks`,
    `createRestructureLink`, `withdrawRestructureLink`; integration review a-conformance-4). The fold uses them; no
    second namespace.
- **PostgreSQL concurrency of the new invariants.** These are:
  - the ACTIVE schedule;
  - the open closure;
  - the open cancellation;
  - the ACTIVE restructure link;
  - the reject / approve lock (B2).

  Each is KeyedLock-first plus, where it is a uniqueness, a unique index on both migration lines. `e2e_restructure_link`
  races two links on SQLite, and `e2e_facility_closure` §6b races approve against reject. A two-writer drill belongs in
  `e2e_postgres_profile.py` (lane e's file). One PostgreSQL drill exists since the integration review:
  `e2e_limit_ledger_partition` g races a UTILISE against a limit cancellation's approval on one tree.
- **Quote expiry is not clock-driven** in any suite (no clock control). The rule is asserted by reading it; at approval
  an expired quote is refused.
- **Capitalised interest, EMI re-levelling and floating-rate re-cuts** are not built (open question 3).
- **Interchangeable lines** cannot be cancelled (409).
- **Pre-existing, not changed:** `LimitService.resyncFacility` applies a facility amount delta in the node's own
  currency without conversion. It refuses a CLOSED node first.

## 8. Open questions for the owner

**The brief's six**

1. Should a closed facility leave the routing deal total and origination's view? Today it is counted.
2. Are arrears allocation and penal interest needed in a settlement quote, so a quote can be stated on a ledger in
   arrears (today 409)? Should accrued interest use the schedule's own day count?
3. Should DEFERRAL allow capitalised interest or re-level an EMI? Should a floating schedule re-cut on a rate reset?
4. Should the CAD / MER closure blockers be per facility rather than per deal?
5. Should the policy be per jurisdiction, and should a reason code map to one servicing type?
6. Should a late core-banking credit on a closed facility be accepted rather than refused?

**From the A1/A2 work**

7. Should a reserved limit be cancellable by releasing the reservation (today), or should cancellation be refused until
   the product processor releases it?
8. Should a line inside an interchangeable group be cancellable, and which line gives up headroom?

**This lane's A3–A5**

9. Should a settlement quote's validity be a policy value (days after quoting) rather than the end of its settlement
   date (decision 21)?
10. Should a restructure link to a DECLINED or WITHDRAWN deal lapse on its own, or be withdrawable by a person despite
    the structure lock (decision 35)? Today the facility it names cannot close at all until the link is resolved.
11. Should approval re-apply the policy in force (decision 30, today) or decide the terms under the policy of the
    proposal?
12. Should a POSTPONEMENT also move the facility's maturity date where origination states one, or only its tenor (today)?

## 9. Proposed CLAUDE.md text

Complete and exact as of the integration review's round 2 (§ Integration review fixes, Round 2); it replaces every earlier draft.

> - **Servicing is governed, deterministic and closes in two acts** (Theme Q, decision `Servicing*` / `SettlementQuoteService` / `FacilityClosureService`, limit `LimitCancellationService`, origination `RestructureLinkService`; decision V99.8.270–274 and V99.8.330, limit V2.270, origination V106.270).
>   - **Policy.** `SERVICING_POLICY/DEFAULT` (helix-common `ServicingPolicy`, one validator at submit, approval and read) holds the schedule vocabulary and the amendment types.
>     - A type is enabled only when it is in `ServicingPolicy.BUILT_TYPES` (SETTLEMENT, DEFERRAL, POSTPONEMENT; else 400 `SERVICING_TYPE_NOT_BUILT`). All ship disabled; never add a type ahead of its suite.
>     - Approval re-reads the policy (409 `SERVICING_TYPE_NOT_ENABLED` / `SERVICING_POLICY_MOVED`). An amendment's approver and rejecter differ from its proposer by `ActorIdentity.same`.
>   - **Schedule of record.** `RepaymentScheduleEngine` (`servicing-schedule/1`, HALF_UP to minor units, no model). Maker ≠ confirmer by `ActorIdentity.same` (trimmed, case-insensitive), both persons, and every change is a new version.
>     - An ORIGINAL version states a schedule, it never defers one (`requireBounds`, at propose and again at confirm): the first instalment at most one period after today (409 `SCHEDULE_FIRST_DUE_TOO_LATE`); the last on or before the first RELEASED drawdown's date + the facility's tenor (409 `SCHEDULE_PAST_MATURITY`; no release date is `SCHEDULE_MATURITY_NOT_STATED`); over an ACTIVE version no longer period, no first instalment after the record's next one, and no more principal left scheduled on any date from today than the record leaves plus what was released since, beyond the engine's rounding allowance on that date `u × (s(k_t) + s(j_t))` (the rows of each schedule due by `t`, the record's counted from its first row), `s(n) = ((1+r)^n − 1) / r` at the record's periodic rate (409 `SCHEDULE_RECUT_DEFERS`, pointing to a DEFERRAL / POSTPONEMENT). When the re-cut's rate is the server's CURRENT rate of record (a moved benchmark, a newly accepted price; no request carries a rate) and differs from the record's, that test runs on the proposed terms recomputed at the record's rate — never skipped.
>     - A DEFERRAL / POSTPONEMENT re-cut is a DRAFT version stored at proposal and decided only through its amendment (409 `SCHEDULE_DECIDED_BY_AMENDMENT`).
>     - A POSTPONEMENT also moves the facility and limit tenor by absolute, retry-safe targets.
>   - **Settlement.** A settlement quote (`SQ-<id>`) is stated only on a current ledger (409 `SETTLEMENT_ARREARS_NOT_STATED`): the outstanding at most the scheduled balance, and the interest CONFIRMED on repayments value-dated after the schedule's `interestFrom` at least its interest due — interest paid before the schedule never masks an unpaid instalment. It is re-verified by fingerprint at proposal and approval. Its print is a person's act (a SERVICE / AI principal is 403; the render is audited HUMAN). A SETTLEMENT waives only accrued interest / the fee, is lifted to the concession's own tier (converted into the DOA_MATRIX currency at limit-service's governed FX), and moves nothing.
>   - **Closure.**
>     - A facility closes only through `FacilityClosureService` (REPAID; SETTLED on an APPROVED settlement; RESTRUCTURED when an ACTIVE origination restructure link names it, its take-out facility is still on the new deal (`RESTRUCTURE_TAKEOUT_MISSING`) and the new deal is sanctioned — a linked facility closes no other way).
>     - Readiness names every blocker with its source; requester ≠ approver.
>     - The limit leaves the book only through limit-service's SERVICE door. Approve and reject of one closure share `ClusterLock decision.facility-closure-decide/<ref>/<fac>`, and a reject is 409 `CLOSURE_LIMIT_ALREADY_CANCELLED` once limit-service holds a CANCELLED cancellation sourced from the closure (the approval is re-run; the door is idempotent on the closure ref; the refusal names the blockers the approval meets now).
>     - A door call answered 502 (outage, timeout, 5xx; its client reads 45 s) is in doubt: the closure is marked `limitInDoubtAt` and a reject is 409 `CLOSURE_LIMIT_IN_DOUBT` until `helix.servicing.closure.limit-in-doubt-seconds` (120) have passed, then decided by the strict read; a completed approval or reject clears the mark. A door refusal (4xx) marks nothing.
>     - REPAID / SETTLED record one `LIFECYCLE_SETTLED`.
>   - **Status.** `GET /decision/api/servicing/{ref}` states per facility `servicingStatus` CLOSED / CLOSURE_REQUESTED from the closure of record, else `LIMIT_CANCELLED` (with `limitCancellationRef`) when the limit line is CLOSED, else OPEN; `limitStatus` is read fail-soft (`NO_LIMIT_NODE`, or `NOT_STATED` with its reason).
>   - **Guards.**
>     - Every servicing write calls `FacilityServicingState.requireOpen` first INSIDE its transaction (`KeyedLock("facility-servicing", "<ref>/<fac>")`, then the closure re-read) — schedule propose AND confirm included. So do the approve AND reject of a servicing amendment; a new servicing write does the same.
>     - A CLOSED limit node refuses utilise / reserve / status / extend / resync, and a sub-limit under it or under any CLOSED ancestor (409 `LIMIT_CLOSED`). `LimitCancellationService` takes its ENG-04 keys from scalar projections only (`idOfFacility`, `rootIdOfFacility`) and reads nodes after `lockAll`.
>     - A facility an ACTIVE restructure link names on either side is never removed (409 `RESTRUCTURE_LINKED_FACILITY`); the link and the removal share the `restructure-link` key `takeout/<ref>/<fac>`, built from the records' own references (a link stores those, never the path's spelling).
>   - **Suites:** `e2e_repayment_simulator`, `e2e_servicing_schedule`, `e2e_limit_cancel`, `e2e_facility_closure`, `e2e_servicing_amendments`, `e2e_restructure_link`, `e2e_limit_ledger_partition` (g), `frontend/e2e/servicing_ui.mjs`. The fixture books each deal's exposure and ECL, so a figures-of-record snapshot never compares two 404s.

## Integration review fixes

**How it ran.** The week-4 integration review read lane a's diff (`f1cd787..2365e982`) on the merged tree through four
lenses: correctness, governance, conformance and test honesty. It returned 17 findings: 1 high, 6 medium, 10 low; one
of them (a-governance-1) PLAUSIBLE, the rest CONFIRMED. All 17 are fixed on branch `w4fx-a`. No migration was needed
(no schema change), so both migration lines are as in §3.

The high finding and every medium one carry a mutation proof: the guarded line reverted, the service rebuilt, the suite
run on a fresh `HELIX_DATA_DIR`, then the source restored from the commit and rebuilt. The counts are in the table after
the findings.

| Finding | Fix | Proof |
|---|---|---|
| **a-correctness-1** (high) — the limit cancellation read the facility node ENTITY before `lockAll`, so after the lock the persistence context handed back the line as it was before a concurrent UTILISE, and the full-column save closed it over the draw | `LimitCancellationService.lockFacility` takes the facility id from the scalar `LimitNodeRepository.idOfFacility`; every node read (`facilityNode`, subtree, ancestors) is after the lock (2d3b5c54) | `e2e_limit_ledger_partition` g (PostgreSQL): with the tree held, a UTILISE of 5 000 000 queues first and the approval second; the approval is 409 `LIMIT_UTILISED` naming 5 000 000, the line stays ACTIVE with its outstanding = the ledger = the root's, the cancellation stays REQUESTED |
| **a-correctness-2** — a reject could land after the approval's limit cancellation committed and before its APPROVED did | `reject`, under the decide lock and before its transaction, reads limit-service's cancellations of the deal strictly; a CANCELLED one sourced from this closure is 409 `CLOSURE_LIMIT_ALREADY_CANCELLED` naming it (the approval is re-run and completes on it) (895d8779). The verifier's second form (the cancellation's `sourceRef`), not "the node is CLOSED": a person's own earlier cancellation of the line must not block a reject | `e2e_facility_closure` §6c: the SERVICE door called directly as decision-service (the approval's step 2 with no step 3); the reject is 409 naming the LCN, the closure still REQUESTED; the re-run approval is 200 with the same `limitCancellationRef`, and exactly one FACILITY_CLOSURE cancellation exists |
| **a-correctness-3** (medium) — the arrears test compared the facility's whole history of confirmed interest with one schedule's interest due | Only interest CONFIRMED on a repayment value-dated after the schedule's `interestFrom` counts (a repayment with no value date does not) (26c7ffbe) | `e2e_servicing_amendments` §7d: 500 000 of interest confirmed two months ago, then a BULLET schedule whose first interest instalment fell due ten days ago, unpaid: the quote is 409 `SETTLEMENT_ARREARS_NOT_STATED` stating "since <interestFrom> (0.00)" and the instalment due, no quote written; once that interest is paid the quote is stated, accruing from the paid due date |
| **a-correctness-4** — a link's take-out facility could be removed, leaving an ACTIVE link that takes nothing out | Origination refuses removing a facility an ACTIVE link names on either side (409 `RESTRUCTURE_LINKED_FACILITY` naming the link); the link's `lockAll` and the removal share the key `takeout/<ref>/<fac>`, and the link re-reads the facility under it (25f158a8). Readiness adds `RESTRUCTURE_TAKEOUT_MISSING` (the take-out facility no longer on the new deal) (895d8779) | `e2e_restructure_link` §5: the linked second facility's DELETE is 409 naming `#<link id>`, the facility kept; once the link is withdrawn the DELETE succeeds |
| **a-governance-1** (medium, PLAUSIBLE) — an ORIGINAL re-proposal could move every due date years out: a deferral by two operations people, outside DoA | `ServicingScheduleService.requireBounds`, at propose and again at confirm (36e3cf27): `SCHEDULE_FIRST_DUE_TOO_LATE` (first instalment more than one period after today, UTC); `SCHEDULE_PAST_MATURITY` (last instalment after the first RELEASED drawdown's date + the facility's tenor; `SCHEDULE_MATURITY_NOT_STATED` with no release date); over an ACTIVE version `SCHEDULE_RECUT_DEFERS` (a longer period, a first instalment after the record's next one, or more principal left scheduled on any date from today than the record leaves plus what was released since), each pointing to DEFERRAL / POSTPONEMENT. Maturity is release + tenor because origination states no maturity date and the limit nodes carry no expiry. "Moves an unpaid instalment later" is read as those three tests, which a re-cut that pays principal no later than the record passes | `e2e_servicing_schedule` §1 (two `SCHEDULE_FIRST_DUE_TOO_LATE`, one a BULLET three years out, nothing written), §3b (a BULLET, a longer moratorium, a QUARTERLY and a later first instalment, each `SCHEDULE_RECUT_DEFERS` naming its reason and the DEFERRAL path, no version written), §4 (an EMI back over the EQUAL_PRINCIPAL of record refused), §8 (a 60-month DRAFT, then a TENOR amendment to 36: confirm is `SCHEDULE_PAST_MATURITY` naming the maturity, nothing activated; a fresh one is `SCHEDULE_TENOR_EXCEEDS_FACILITY`; a re-cut after a second tranche is allowed). `e2e_servicing_amendments` §7c: a BULLET over the ACTIVE EMI is refused |
| **a-governance-2** (medium) — `addChild` created an ACTIVE sub-limit under a CLOSED line | `LimitService.addChild` walks the parent and every ancestor after `requireTree`; a CLOSED one is 409 `LIMIT_CLOSED` naming the line and its cancellation, nothing written (b3dfab9d) | `e2e_limit_cancel` §4: a BG sub-limit under the cancelled line is 409 `LIMIT_CLOSED` naming the line and the LCN; no child written |
| **a-governance-3** — the schedule SoD compared names case-sensitively | `ActorIdentity.same` in confirm and reject (36e3cf27) | `e2e_servicing_schedule` §2–§3: a maker and the same name upper-cased, each registered with LOAN_OPS (the directory matches a name exactly, so the second spelling needs its own record to reach the SoD check); confirm and reject as either spelling are 403, the draft stays DRAFT |
| **a-governance-4** — the quote print stamped any principal HUMAN | `printPage` calls `PersonGate.requirePerson` (26c7ffbe) | `e2e_servicing_amendments` §3: the print as `system.decision-service` is 403 naming SERVICE; the person's render is audited with actorType HUMAN, and no render is audited for the service |
| **a-conformance-1** (medium) — the servicing status never said LIMIT_CANCELLED | `ServicingStatusService` reads the facility's limit line fail-soft: `servicingStatus` LIMIT_CANCELLED with `limitCancellationRef` when the line is CLOSED and no closure of record exists; `limitStatus` NO_LIMIT_NODE / NOT_STATED with `limitStatusReason` (98c929c8). `ServicingCard` shows the closure reason beside CLOSED and the reference beside LIMIT_CANCELLED, and treats both as closing (f4c6758a) | `e2e_limit_cancel` §4: the cancelled facility reads LIMIT_CANCELLED with the LCN, `limitStatus` CLOSED, no closure ref; the other facility OPEN / ACTIVE |
| **a-conformance-2** — the schedule proposal checked the closure outside its transaction | `FacilityServicingState.requireOpen` inside the propose AND the confirm transaction (the lock-free call before the transaction kept as a fast path) (36e3cf27) | By code. The interleaving needs two writers (PostgreSQL); on SQLite the existing `FACILITY_CLOSURE_PENDING` / `FACILITY_CLOSED` cases in `e2e_servicing_schedule` and `e2e_facility_closure` pass through the in-transaction call |
| **a-conformance-4** — `api.ts` had no restructure-link calls | `servicing.restructureLinks` / `createRestructureLink` / `withdrawRestructureLink` (f4c6758a), and §7 names them | `tsc --noEmit` and `ui-contract-lint --strict` clean; no screen calls them yet (§7) |
| **a-testhonesty-1** (medium) — no suite booked an exposure, so the exposure / ECL comparison compared two 404s | `build_deal` registers the exposure and computes its ECL (both `must`), before the release, so an unreleased deal is booked too; `snapshot()` turns an unreadable exposure / ECL into a value no other snapshot equals (2d579439) | No `NOTE snapshot` line in any of the six suites' logs: every comparison read a booked exposure and ECL |
| **a-testhonesty-2** (medium) — the FX checks compared None with None on single-currency deals | `e2e_servicing_amendments` §5b: a 2M USD facility on a 30M INR-matrix deal. The TENOR_EXTENSION probe, a DEFERRAL and a SETTLEMENT on the USD facility each pin the same `fxSnapshot` (both legs at the governed rate), route on 30M + 2M × USD/INR, and the concession is converted (`concessionInMatrixCurrency` = concession × USD/INR); the single-currency checks now assert both snapshots are absent (1c7140a8) | the section itself, live |
| **a-testhonesty-3** (medium) — no suite raced approve against reject on one closure | `e2e_facility_closure` §6b: four rounds, a barrier fires approve and reject (both credit.head) on a fresh REQUESTED closure; exactly one 200 and one 409, and APPROVED ⇔ the line CLOSED with one FACILITY_CLOSURE cancellation sourced from the closure, REJECTED ⇔ the line open with none (2d579439) | the section itself, live |
| **a-testhonesty-4** — "only the closed line and its ancestors moved" accepted any reduction | `cancel_deltas` (fixture): the subtree CLOSED with every figure kept; each ancestor's sanctioned amount less exactly the line's (its base amount across currencies), base amount and reservation less the line's, every other field equal; every other node identical; a line with no ancestor is a failure. Used around the RESTRUCTURED closure (`e2e_restructure_link` §3) and the REPAID approval (`e2e_facility_closure` §4) | both sections, live |
| **a-testhonesty-5** — LIMIT_UTILISED was checked only for the line ref | Both checks (the person's request and the SERVICE door) require the line ref, `50000000` and `INR` (a7b2d7c9) | `e2e_limit_cancel` §2 and the door section |
| **a-testhonesty-6** — the browser suite asserted only the schedule gates | `servicing_ui` §3c: a closure (loan.ops), a limit cancellation on the second facility (credit.ops, the facility picked in the card first), a DEFERRAL (rm.user) and a SETTLEMENT (rm.user, on a second drawn deal under a 1% prepayment fee, so there is a fee to waive) requested through the gateway; each gate is disabled for its requester with the exact SoD text and enabled, with no reason shown, for another person (credit.head / credit.head / credit.officer / credit.officer); each request is rejected in `finally`, a non-200 being a failure, and the policy restored (383b7134) | `servicing_ui` §3c, live |

**Mutation proofs.** Each line below was reverted alone in its service (several at once only where they are read by
different suites or different, named checks), the jar rebuilt, and the suite run on a fresh stack.

| Finding | Mutation | Suite | Result with the mutation |
|---|---|---|---|
| a-correctness-1 | `lockFacility` reads `findByApplicationRefAndFacilityRef(...).map(LimitNode::getId)` again | `e2e_limit_ledger_partition` (PostgreSQL) | **28 passed, 2 failed** (g): the queued approval was 200 CANCELLED, and the line ended CLOSED with outstanding 0.0 against a confirmed ledger of 5 000 000, the root still at 5 000 000 — the reviewer's scenario exactly. Unmutated: 30 / 0 |
| a-governance-1 | `requireBounds` returns at once | `e2e_servicing_schedule` | **52 passed, 17 failed**: both `SCHEDULE_FIRST_DUE_TOO_LATE`, all four `SCHEDULE_RECUT_DEFERS` and their "nothing written", the §4 EMI-back refusal and `SCHEDULE_PAST_MATURITY` at confirm, plus the version counts they leave |
| a-governance-2 | `addChild`'s CLOSED walk disabled | `e2e_limit_cancel` | 2 failed: the sub-limit was 200 (`LMT-…` under the CLOSED line), and "no sub-limit was written" |
| a-conformance-1 | `limitClosed` forced false | `e2e_limit_cancel` | 1 failed: "the servicing status reads LIMIT_CANCELLED"; with the line above, **78 passed, 3 failed** in one run |
| a-testhonesty-3 | `reject` under another decide-lock key | `e2e_facility_closure` | **84 passed, 4 failed**: in all four rounds the closure ended REJECTED with the line CLOSED and a FACILITY_CLOSURE cancellation |
| a-correctness-3 | the arrears test uses `l.confirmedInterest()` (the whole history) | `e2e_servicing_amendments` | 2 failed (§7d): the quote was stated (200) over the unpaid instalment, and a quote was written |
| a-testhonesty-2 | the servicing route pins no `fxSnapshot`, and the concession is not converted | `e2e_servicing_amendments` | 3 failed (§5b): the DEFERRAL's and the SETTLEMENT's `fxSnapshot` were null, and the USD concession routed unconverted; with the line above, **150 passed, 5 failed** in one run |
| a-testhonesty-1 | the fixture as it was (no exposure booked), run from a scratch copy of the scripts | `e2e_limit_cancel` | **77 passed, 4 failed**: every figures-of-record comparison failed (each exposure / ECL read 404, noted as such) instead of passing as two equal 404s |

Every source was restored from its commit, `git diff` showed no Java change, and the jars were rebuilt clean before
the final run.

**Decisions taken by the fixes** (each the conservative reading; owner may revisit):

36. A schedule's maturity is the first RELEASED drawdown's date + the facility of record's tenor (origination states no
    maturity date; the limit lines carry none). With the first-due bound and the tenor check, `SCHEDULE_PAST_MATURITY`
    is reached at propose only when the first release is in the past; at confirm it also catches a tenor cut after the
    draft.
37. An ORIGINAL re-cut over an ACTIVE version may pay no later than the record: same or shorter period, first
    instalment no later than the record's next, and on every date from today no more principal outstanding than the
    record plus what was released since its ORIGINAL version was proposed — beyond the engine's rounding allowance, and
    with the proposed terms tested at the record's rate when the rate of record has moved (round 2, decisions 41–42).
    Anything else is a DEFERRAL / POSTPONEMENT.
38. A closure reject is refused only on a cancellation sourced from that closure; a person's own cancellation of the
    line does not block it.
39. The servicing status reads the limit line fail-soft (a read-only view); an outage is NOT_STATED with its reason and
    the status rests on the closure of record.
40. The fixture books the exposure before the release branch, so an unreleased deal is booked too (the verifier placed
    it after the release; both deals are booked either way).

**Verification**

| Check | Result |
|---|---|
| `mvn -B -DskipTests -Dmaven.compiler.release=21 clean package` (all modules) | BUILD SUCCESS, before the live runs and again at the end (56 s; every source restored from its commit first, the clean jars checked with `javap` for the restored lines) |
| Round 1, fresh `HELIX_DATA_DIR`, `run-all.sh` | `e2e_servicing_schedule` 71/0 · `e2e_limit_cancel` 81/0 · `e2e_facility_closure` 88/0 · `e2e_servicing_amendments` 155/0 · `e2e_restructure_link` 59/0 · `e2e_repayment_simulator` 73/0 · `servicing_ui` 50/3 (the limit-cancellation gate looked in the first facility's folds; the suite now picks the second facility first) |
| Final round, fresh `HELIX_DATA_DIR`, clean jars | `e2e_servicing_schedule` 71/0 · `e2e_limit_cancel` 81/0 · `e2e_facility_closure` 88/0 · `e2e_servicing_amendments` 155/0 · `e2e_restructure_link` 59/0 · `e2e_repayment_simulator` 73/0 · `servicing_ui` 57/0 (Vite on a free port, not 5173). No `NOTE snapshot` line in any log: every figures-of-record comparison read a booked exposure and ECL |
| `e2e_limit_ledger_partition` (private PostgreSQL 16) | 30 passed, 0 failed |
| `check_migration_parity` · `check_http_client_timeouts` | OK · OK |
| Frontend `tsc --noEmit -p .` · `ui-contract-lint --strict` (`ServicingCard.tsx`, `api.ts`) · `node --check e2e/servicing_ui.mjs` | 0 errors · 0 violations · OK |

Not run, and why:
- **The full regression.** The fixes touch lane a's own classes, limit-service's `addChild` and the cancellation's lock
  keys, and origination's facility removal; every suite that drives them ran. `e2e_limit_ledger_partition` covers the
  ENG-04 keys on PostgreSQL.
- **`gen_http_client_inventory --check` fails on the merged tree, not from these fixes.** The merge lost rows of lane a
  (`decision.servicing-config` / `-limit` / `-origination`) and of lane b (`config.staging-preview`,
  `portfolio.cbs-delivery`, `portfolio.feed.origination`). Regenerate once every lane is merged, so the generated file
  is cut once.
- **A two-writer drill for a-conformance-2 and the closure race on PostgreSQL.** `e2e_postgres_profile.py` is lane e's
  file (§7); §6b races on SQLite, where the decide lock is what serialises approve and reject.

**Commits** (on `w4fx-a`, above 5f5e3ea3):

```
2d3b5c54 Limit cancellation derives its lock keys from a scalar facility id
b3dfab9d addChild refuses a sub-limit under a CLOSED line (LIMIT_CLOSED)
895d8779 Facility closure: no reject once its limit was cancelled; take-out facility checked
98c929c8 Servicing status states LIMIT_CANCELLED from the facility's limit line
36e3cf27 Schedule of record: date bounds, closure guard in the transaction, SoD by identity
26c7ffbe Settlement quote: arrears compare interest over the schedule's own scope
25f158a8 A facility an ACTIVE restructure link names is never removed
f4c6758a Servicing card: LIMIT_CANCELLED and the closure reason; restructure-link client calls
2d579439 Servicing suites: booked exposure, exact cancel deltas, the closure decide race
a7b2d7c9 e2e_limit_cancel: the outstanding in the refusal, no sub-limit under a CLOSED line, LIMIT_CANCELLED
e15909ed e2e_servicing_schedule: date bounds, the re-cut that defers, SoD across letter case
1c7140a8 e2e_servicing_amendments: a two-currency deal's FX pin, the arrears interest scope, a person prints
d577ed5d e2e_limit_ledger_partition g: a UTILISE racing a limit cancellation on PostgreSQL
383b7134 servicing_ui: every maker-checker gate, for its requester and for another person
(then this handoff and the docs)
```

### Round 2

**How it ran.** The review's second round read the round-1 fixes on the merged tree (`w4fx-a`, merged at b888ddde)
and returned 7 findings: 1 medium (a-r2-1, CONFIRMED), 5 low (a-r2-2 to a-r2-6; a-r2-3 PLAUSIBLE, fixed the way its
verifier proposed) and 1 nit (a-r2-7). All 7 are fixed on branch `w4fx-a2`. One migration, in lane a's
integration-fix block: decision `V99.8.330__q_closure_limit_in_doubt` on both lines (one nullable column; §3).

| Finding | Fix | Proof |
|---|---|---|
| **a-r2-1** (medium) — decision 37's exact balance test refused ORIGINAL re-cuts that defer nothing: an EMI re-levelled on the same terms (its balances re-spread the record's rounding residue and can sit a few minor units above the record's), and any re-cut of a FLOATING facility after its benchmark rose (a higher rate re-levels every balance upward) | `requireBounds` (2b5336d9). (1) A **rounding allowance** `u × (s(N_record) + s(N_proposed))`, `s(n) = ((1+r)^n − 1) / r` (`n` at `r` = 0) at the record's periodic rate, rounded up to the minor unit; the refusal states it. The verifier's "rows × one minor unit" was measured too small: the drift compounds as the residue is re-spread. With the real engine (`RepaymentScheduleEngine`, run from the built classes), 10 000 random same-terms re-levels of a record paid on schedule (EMI and EQUAL_PRINCIPAL, MONTHLY and QUARTERLY, moratoria, rates 0–30 %, tenors to 480 months, INR / JPY / BHD / USD) were all admitted, the largest excess 0.54 of the allowance; the exact test refused 2 990 of them. (2) **A moved rate of record is not a deferral**: only when the re-cut's rate is the server's CURRENT rate of record (`ServicingInputs.rateOfRecord`, read again inside `requireBounds`; no request carries a rate) and differs from the ACTIVE version's rate, the balance test runs on the proposed TERMS recomputed at the RECORD's rate — never skipped (the verifier's skip would admit a BULLET or a longer moratorium on any moved rate). The refusal then says the terms were tested at the record's rate and names the rate of record | `e2e_servicing_schedule` §9 (058e58a6). (a) Deal SCHR at its accepted price: the suite searches tenor `n` 24–60 and paid instalments `k` 1–12 for the first same-terms EMI re-level whose excess over the record is above 0 and within the allowance (precondition, both stated), proposes and confirms the record with its first due `k` months back, repays instalments 1..k as the schedule states, then the re-level (first due the record's next, last the record's last, same period): **200 DRAFT, then ACTIVE**, its rows equal to the Python recompute. (b) A private benchmark `SVB<hex>` driven through the governed `BENCHMARK` master's maker-checker path — `POST /config/api/masters/BENCHMARK {recordKey, payload {currency INR, currentRate, displayName}}` as `config.admin`, `POST /config/api/masters/records/{id}/approve` as `config.checker` — at 0.08; deal SCHF made FLOATING on it at +200 bps (`POST /origination/api/applications/{ref}/facilities/{fac}/rate-type`, before the spread); v1 at 0.10, `rateSource` `BENCHMARK:<code>…`, confirmed. The benchmark is then moved to 0.095 by the same two calls (rate of record 0.115; precondition: at 0.115 the plain test's excess is far above the allowance). A BULLET and a 3-month moratorium are each **409 `SCHEDULE_RECUT_DEFERS`** saying "tested at the record's rate of 0.1 … moved to 0.115" and pointing to DEFERRAL, no version written; the same EMI terms are **200** at 0.115 from the benchmark, rows equal to the recompute, confirmed ACTIVE with v1 SUPERSEDED. The earlier refusals (§3b BULLET / moratorium / QUARTERLY / later first due, §4 EMI back over EQUAL_PRINCIPAL, `e2e_servicing_amendments` §7c) still refuse. Mutations: the allowance off fails (a); the exemption off fails (b)'s admitted case and both refusal texts; the balance test dropped admits every deferring case (§3b, §4, §9(b), `e2e_servicing_amendments` §7c) — see the table below |
| **a-r2-2** — the suites took the host's local date while the server bounds dates on its UTC day | `_servicing_fixture.utc_today()`; every bound-sensitive date in `e2e_servicing_schedule`, `e2e_servicing_amendments`, `e2e_facility_closure` and `e2e_restructure_link` is computed from it (ef5a9c3e). `servicing_ui.mjs` already used UTC | The four suites, live |
| **a-r2-3** (PLAUSIBLE) — the door call used the default 30 s read while limit-service's KeyedLock may wait 30 s: an approval could time out, a reject commit REJECTED, and limit-service then cancel the line | (615ae5b0) The door has its own client `decision.servicing-limit-door`, read 45 s. A door call answered 502 (outage, timeout, 5xx) marks the closure `limitInDoubtAt` in its own transaction (an engine audit event `FACILITY_CLOSURE_LIMIT_IN_DOUBT` naming the approver) and the 502 says so; a reject is **409 `CLOSURE_LIMIT_IN_DOUBT`** until `helix.servicing.closure.limit-in-doubt-seconds` (120) have passed since the mark, then the strict read of limit-service's cancellations decides (a CANCELLED one sourced from the closure keeps it refused; none lets it commit). A completed approval or reject clears the mark; `limitInDoubtAt` is in the closure view only while set, so every path where the door answers is byte-identical. Not airtight; the residual is stated in SERVICING.md (a request still running or undelivered more than the window after the approval gave up; a decision-service that stops before it records the mark) | `e2e_facility_closure` §6d (dd5fae44, a4c03efe, 92113712): a private decision-service on a free port, empty data dir, window 8 s, every service URL the stack's except limit-service, reached through a forwarding proxy; one REJECTED floor row in its private database numbers its closures above the shared stack's (limit-service's door is idempotent on the closure reference, so a private FCL-1 would meet the shared FCL-1's cancellation). **late**: the proxy answers the door 503 and forwards it 3 s later: the approval is 502 "marked in doubt", the closure REQUESTED with `limitInDoubtAt`; a reject at once is 409 `CLOSURE_LIMIT_IN_DOUBT` (limit-service had not cancelled yet); the held request then cancels the line; after the window the reject is 409 `CLOSURE_LIMIT_ALREADY_CANCELLED` naming the LCN, and the approval re-run is 200 APPROVED on that LCN with no `limitInDoubtAt`; the event is on the trail. **drop**: the door never reaches limit-service: in-window reject 409; after the window the reject commits REJECTED (mark cleared), the line open with no cancellation for the closure. Mutation: `refuseInDoubt` removed, the in-window rejects commit and, in **late**, limit-service then cancels the line under the REJECTED closure (the reported split) — see the table below |
| **a-r2-4** — once the door had committed, an approval refused on a blocker and the reject refused on the cancellation, and neither said how to get out | (615ae5b0) The reject's `CLOSURE_LIMIT_ALREADY_CANCELLED` adds "it is approved once its blockers clear: <each blocker with its value>"; an approval refused on a blocker adds that limit-service has already cancelled the limit under the closure (the LCN), so it can no longer be rejected and is approved again once they clear. Both reads fail-soft (unreadable: the refusal as before); with no blocker the reject's text is unchanged | `e2e_facility_closure` §6c: after the door was called alone, an MER DOCUMENT item is raised: the reject names `MER_ITEMS_OPEN` and the item; the approval is 409 `MER_ITEMS_OPEN` naming the closure's cancellation and "can no longer be rejected"; the closure stays REQUESTED; once the item is waived the approval re-run completes on the same LCN. Mutation: both notes off, both texts fail — see the table below |
| **a-r2-5** — `RestructureLinkService.create` stored the path's `ref` / `facilityRef` as given and keyed the take-out lock on them | The resolved application's and facility's own references are stored, used for the structure-lock check, the audit and the `lockAll` keys (aed3c04f); a facility removal keys on the facility's own reference, so the two now always meet | `e2e_restructure_link` §2: a link through a path padded with spaces (`%20<ref>%20` / `%20<fac>%20`) stores the deal's and the facility's own references and is listed on the take-out deal; it is withdrawn before the concurrent-link race. Mutation: the path's spelling stored again, the two checks fail and the withdrawal is 404 — see the table below |
| **a-r2-6** — `FacilityAmendmentService.approve` / `reject` compared the decider with the proposer by `String.equals` | `ActorIdentity.same` in exactly those two comparisons (fully qualified, so no import moves: lane e's branch edits the top of `approve()`) (adbbd14b) | `e2e_servicing_amendments` §5 (adbbd14b, b0a1079e): `amd.maker.<hex>` (RM) proposes a TENOR_EXTENSION; its upper-case twin is its own directory record holding CRO (preconditions: decision-service reads the twin as a person holding CRO, and the amendment's authority is an individual tier CRO meets, so only the comparison can refuse it). The twin is 403 "different from the proposer" on approve and on reject, and the amendment stays PROPOSED (then rejected by credit.officer). Mutation: `String.equals` back, the twin APPROVES the amendment (200) — see the table below |
| **a-r2-7** (nit) — `asPerson()` never closed a context | `servicing_ui.mjs` closes the previous person's context before opening the next, and the last one in `finally` (620e8f33) | `servicing_ui` live; `node --check` |

**Mutation proofs.** Each guarded line was reverted on a clean build (`mvn … clean package`), the suite run on a fresh
`HELIX_DATA_DIR`, then the source restored from HEAD (`git show HEAD:<file> > <file>`) and rebuilt clean. Mutations
read by different suites, or by different named checks, shared one build: rA (M1, M4, M6), rB (M2, M4, M5), rC (M3,
M7), rD (M6). rA's M4 result is not used: it showed the private closures' references meeting the shared stack's at
limit-service (fixed in 92113712, then M4 re-run in rB); rA's M6 is superseded by rD (the twin's authority, b0a1079e).
The bracketed counts are the final unmutated run.

| Finding | Mutation | Suite | Result with the mutation (unmutated in brackets) |
|---|---|---|---|
| a-r2-1 | M1: the allowance removed from the comparison (`proposed > allowed`) | `e2e_servicing_schedule` (rA) | 83 passed, 1 failed: §9(a) the same-rate EMI re-level is 409 `SCHEDULE_RECUT_DEFERS` ("leaves 265231568.79 INR … above the 265231568.78 the record leaves"), one minor unit over; the 3 checks on the admitted version not reached (87 / 0) |
| a-r2-1 | M2: the moved-rate rule off (`rateMoved = false && …`) | `e2e_servicing_schedule` (rB) | 81 passed, 3 failed: §9(b) the same EMI terms at 0.115 are 409 (the plain test: 288822905.41 against the record's 288656522.1, allowance 0.53); the BULLET and the moratorium are still 409 but no longer say "tested at the record's rate of 0.1 … moved to 0.115"; the 3 checks on the admitted version not reached (87 / 0) |
| a-r2-1 | M3: the balance test dropped (the loop over no dates) | `e2e_servicing_schedule`, `e2e_servicing_amendments` (rC) | schedule 77 passed, 10 failed: §3b the BULLET and the longer moratorium are 200 DRAFT (versions written, numbering and ACTIVE checks follow), §4 the EMI back over EQUAL_PRINCIPAL 200, §9(b) the BULLET and the moratorium after the move 200 and versions written (87 / 0); amendments 158 passed, 2 failed: §7c the BULLET re-cut over L's EMI is 200 and a version written (160 / 0) |
| a-r2-3 | M4: `refuseInDoubt(current)` removed from the reject | `e2e_facility_closure` (rB) | 101 passed, 6 failed: **late** the in-window reject commits REJECTED (200), the closure is not REQUESTED, the held request then cancels the line under it (the precondition passes: a REJECTED closure beside a CLOSED line), after the window the reject and the approval re-run are 409 `FACILITY_CLOSURE_DECIDED`; **drop** the in-window reject commits 200 and the after-window one is 409 (107 / 0) |
| a-r2-4 | M7: both way-out notes off (`blockersNote` returns "", `withCancelledNote` returns the refusal as it was) | `e2e_facility_closure` (rC) | 105 passed, 2 failed: §6c the reject's `CLOSURE_LIMIT_ALREADY_CANCELLED` no longer names `MER_ITEMS_OPEN` and the item; the approval's `MER_ITEMS_OPEN` no longer names the cancellation under the closure (107 / 0) |
| a-r2-5 | M5: origination stores the path's `ref` / `facilityRef` again | `e2e_restructure_link` (rB) | 23 passed, 2 failed, then stopped: the link stored `' HLX-… '` / `' FAC-… '` and is not listed on the take-out deal; its withdrawal is 404 "No application:  HLX-… " (61 / 0) |
| a-r2-6 | M6: `String.equals` back in both comparisons | `e2e_servicing_amendments` (rD) | 51 passed, 3 failed, then stopped: the twin's approval is **200 APPROVED** (tenor 60 → 72 applied), its reject 409 "Amendment is APPROVED", the amendment no longer PROPOSED, the clean-up reject 409 (160 / 0). On the first run (rA, the twin then holding CREDIT_HEAD, off the ladder) the twin was still 403 for its rank and only the message check failed; the twin now holds CRO (b0a1079e) |

**Behaviour changes** (what an existing caller sees differently):
- An ORIGINAL re-cut whose balances exceed the record's by no more than the rounding allowance is now admitted (it was
  409 `SCHEDULE_RECUT_DEFERS`); the refusal text now states the allowance.
- **Floating rate (and a newly accepted price).** When the rate of record has moved since the ACTIVE version, an
  ORIGINAL re-cut at the new rate is admitted if its terms, recomputed at the record's rate, defer nothing; the version
  stored is computed at the new rate. A re-cut that defers (BULLET, longer moratorium, later plan) is still 409, its
  refusal naming both rates. The rate is always the server's own; a maker cannot enter one.
- A closure approval whose door call is answered 502 now marks the closure `limitInDoubtAt` and says so in the 502; a
  reject within 120 s of the mark is 409 `CLOSURE_LIMIT_IN_DOUBT`. The door's read timeout is 45 s (was 30 s).
- `CLOSURE_LIMIT_ALREADY_CANCELLED` names the approval's current blockers; an approval's blocker refusal names a
  cancellation already made under the closure.
- A restructure link created through a path with surrounding spaces stores the records' references.
- A facility amendment's proposer in another letter case can no longer approve or reject it (403).

**Decisions taken by the round-2 fixes** (each the conservative reading; the owner may revisit):

41. The rounding allowance is `u × (s(k_t) + s(j_t))` at the record's periodic rate, set per tested date `t` from the
    rows of each schedule due by then (the record's counted from its first row), not rows × one minor unit: measured,
    the drift compounds, and the smaller bound still refused most same-terms re-levels. (Integration, after round 2:
    the round-2 allowance was flat, `u × (s(N_record) + s(N_proposed))` at every date, which admitted an interest-only
    moratorium month on a small balance — INR 100 at 10 % over 60 months with a 1-month moratorium leaves 1.29 more
    on its first date, under a flat 1.55. The per-date allowance is two minor units there; 16 660 same-terms re-levels
    at seven rates, four principals and tenors 12–60 all stay within it, the largest at 0.54 of it.
    `e2e_servicing_schedule` §9(c) refuses the INR 100 case.)
42. A moved rate of record changes what is compared, never whether it is compared: the proposed terms are recomputed at
    the record's rate and tested. The exemption applies only when the proposal's rate equals the server's current rate
    of record and differs from the ACTIVE version's.
43. The in-doubt window is 120 s from the mark (the door's read is 45 s, limit-service's KeyedLock wait 30 s). A door
    refusal (400 / 403 / 404 / 409) is limit-service's answer and marks nothing; only a 502 does. The mark is written in
    its own transaction; if that write fails it is logged and the 502 answered unmarked (residual, SERVICING.md).
44. The way-out texts read fail-soft: they add guidance to a refusal that already stands and never change its status.
45. No gateway route change. The approval's own chain is the checks' reads plus the door's 45 s, inside the 120 s
    `decision-service` route; only a second decision on the same closure already holding the decide lock (a wait of up
    to 60 s, as before this round) can stretch it past the route, and then the server still completes and the closure
    view shows the outcome.

**Verification**

| Check | Result |
|---|---|
| Build while iterating: `mvn -B -q -DskipTests -Dmaven.compiler.release=21 -pl decision-service,origination-service -am package` | OK |
| Clean full build (`… clean package`) before every live run (r0, rA–rD, the final run) and after restoring the last mutation | OK each time; `git diff HEAD` shows no Java / SQL / suite change before the final run |
| `python3 scripts/check_migration_parity.py` (V99.8.330 on both lines) | `migration parity: OK` |
| `python3 scripts/check_http_client_timeouts.py` (the new `decision.servicing-limit-door` client) | OK |
| The rounding allowance against the real engine: 10 000 random same-terms re-levels (EMI / EQUAL_PRINCIPAL, MONTHLY / QUARTERLY, moratoria, 0–30 %, tenors to 480, INR / JPY / BHD / USD) run on the built classes | all admitted, largest excess 0.54 of the allowance; the exact test refused 2 990 |
| `npx tsc --noEmit -p .` (frontend) | exit 0 |
| `node scripts/ui-contract-lint.mjs --strict e2e/servicing_ui.mjs` | 48 violations, the same 48 (36 no-fabricated-actor, 9 no-swallowed-read, 3 no-raw-json) as the file at b888ddde: the lint is for `src/` screens; none added |
| `node --check frontend/e2e/servicing_ui.mjs`; `py_compile` of every changed suite and `_servicing_fixture.py` | OK |
| Final live run: clean jars, fresh stack, fresh `HELIX_DATA_DIR`, Vite on a free port | `e2e_servicing_schedule` 87 / 0 · `e2e_servicing_amendments` 160 / 0 · `e2e_facility_closure` 107 / 0 · `e2e_restructure_link` 61 / 0 · `e2e_repayment_simulator` 73 / 0 · `e2e_amendment` 42 / 0 · `e2e_limit_cancel` 81 / 0 · `servicing_ui` 57 / 0 |
| First live run (r0, before the 6d proxy and floor fixes) | the same suites green except `e2e_facility_closure` 103 / 3 (the proxy read a chunked body as empty, a4c03efe) |

Not run, and why:
- **The full regression.** The fixes touch lane a's own classes (`ServicingScheduleService`, `FacilityClosureService`,
  `ServicingClient`), two comparisons in `FacilityAmendmentService` (`e2e_amendment` ran too), and origination's
  `RestructureLinkService.create`; every suite that drives them ran.
- **`gen_http_client_inventory --check`** still fails on the merged tree (round 1: the merge lost lane a and lane b
  rows); this round adds `decision.servicing-limit-door`. Regenerate once every lane is merged.
- **PostgreSQL.** The in-doubt mark adds no invariant of the check-then-act shape: it is read under the decide lock
  (`ClusterLock`, session advisory lock on PostgreSQL) that already serialises approve and reject. The column's twin
  is checked by `check_migration_parity.py`; `e2e_postgres_profile` (about 20 minutes, its own cluster) was not run.

**Commits** (on `w4fx-a2`, above b888ddde):

```
ef5a9c3e Servicing suites compute every bound-sensitive date on the server's UTC day
2b5336d9 Schedule re-cut: a rounding allowance, and a moved rate of record is not a deferral
058e58a6 e2e_servicing_schedule §9: a re-cut that defers nothing is admitted, one that defers is not
615ae5b0 Facility closure: a door call that fails without an answer marks the closure in doubt
aed3c04f Restructure link: store and lock on the records' own references, never the path's spelling
adbbd14b Facility amendments: the proposer in another letter case cannot approve or reject
620e8f33 servicing_ui: close each signed-in person's browser context
dd5fae44 e2e_facility_closure: the in-doubt door call (6d) and the refusals' way out (6c)
0cd66db5 SERVICING.md: the re-cut allowance and moved-rate rule, the in-doubt closure, canonical link refs
a4c03efe e2e_facility_closure 6d: the proxy reads a chunked request body
92113712 e2e_facility_closure 6d: number the private closures above the shared stack's
b0a1079e e2e_servicing_amendments 5: the letter-case twin holds an authority above the amendment's tier
(and the commit carrying this section, SERVICING.md's allowance wording and DEPLOYMENT-HA-DR's two rows)
```
