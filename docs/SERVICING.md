# Servicing (Theme Q)

Helix's post-sanction servicing of a facility. It covers the repayment schedule of record, the stateless repayment
simulator, the cancellation of a facility's limit and the closure of a repaid facility. Every figure is deterministic.
Every write is a named person's act, and maker-checker where it changes a record. No figure of record outside the
servicing records moves: rating, capital, pricing, exposure / ECL and origination's facility are untouched.

Built this week: tiers **A1** (engine, policy, schedule of record, simulator) and **A2** (limit cancel, facility closure
REPAID). Not built: A3 settlement, A4 deferral / postponement, A5 restructure linkage (see *Gaps*).

## The policy — `SERVICING_POLICY/DEFAULT`

- One maker-checker master record for every jurisdiction, seeded by config `ServicingSeeder` (illustrative).
- It is validated by helix-common `ServicingPolicy` at submit, bulk and approval (400), and again by decision-service on
  every read (409 `SERVICING_POLICY_INVALID`; an absent record is 409 `SERVICING_POLICY_NOT_STATED`, an outage 502).
- Its keys are closed at every level:

| Block | Keys |
|---|---|
| `schedule` | `methods` ⊆ {EMI, EQUAL_PRINCIPAL, BULLET}, `frequencies` ⊆ {MONTHLY, QUARTERLY}, `maxTenorMonths`, `maxMoratoriumMonths` |
| `deferral` | `enabled`, `maxInstalments`, `recovery` ⊆ {SPREAD, END} |
| `postponement` | `enabled`, `maxMonths` |
| `settlement` | `enabled`, `waivable` ⊆ {ACCRUED_INTEREST, PREPAYMENT_FEE} |
| `quote` | `dayCountBasis`, `prepaymentFeeRate`, `maxSettlementDays` |

- An amendment type may be switched on only once it is built (`ServicingPolicy.BUILT_TYPES`, empty this week). Any
  other `enabled: true` is 400 `SERVICING_TYPE_NOT_BUILT`, so no switch can be turned on ahead of its safety net.
- AMENDMENT_REASON codes `AR_DEFERRAL`, `AR_POSTPONEMENT` and `AR_SETTLEMENT` are seeded for the later tiers.

## The engine — `RepaymentScheduleEngine` (`servicing-schedule/1`)

- **Arithmetic.** BigDecimal DECIMAL128, rounded HALF_UP to the currency's minor units. A currency the JDK cannot
  state minor units for is 409 `CURRENCY_MINOR_UNITS_NOT_STATED`.
- **Period.** MONTHLY = 1 month, QUARTERLY = 3. The tenor and the moratorium must be whole multiples of the period.
  Periodic interest = opening balance × annual rate × period / 12. No day count is used in a schedule.
- **Moratorium rows** carry interest only.
- **Ceiling.** The engine refuses a tenor above 480 months (400), the highest `schedule.maxTenorMonths` the policy
  validator accepts, whoever calls it. The simulator takes no policy, so this is its bound.
- **The three methods:**
  - EMI: the level payment is rounded, and each row's principal = level − interest.
  - EQUAL_PRINCIPAL: P / the amortising rows, rounded.
  - BULLET: all principal is in the last row.
- **The last row** takes the remaining balance, so the principals sum to P exactly.
- **Due dates.** Due date k = first due date + (k − 1) × period months.

## The simulator (writes nothing)

- **Endpoints.**
  - `GET /decision/api/servicing/simulate?principal=&currency=&annualRate=&tenorMonths=&method=&frequency=&moratoriumMonths=&firstDueDate=[&applicationReference=&facilityRef=]`.
  - `GET …/simulate/print`: the standalone page headed REPAYMENT SIMULATION — NOT A SCHEDULE OF RECORD, NOT AN OFFER.
    It is escaped, its first head element is the nonce CSP, and it writes no audit event.
- **Prefill.** With a deal named, a blank input is filled from the facility of record. Each input states its `source`:
  ENTERED / FACILITY / BENCHMARK / PRICING_OF_RECORD (accepted or not, said so) / FACILITY_INDICATIVE /
  DEFAULT_NONE / DEFAULT_ONE_PERIOD.
- **Refusals (400).** An unknown parameter; no rate (`SIMULATION_RATE_NOT_STATED`, never a default); a rate above 1.
- **UI.** `pages/RepaymentSimulator.tsx`, in Pricing Lab (folded) and in the Deal Workspace Servicing section.

## The schedule of record

- **Endpoints** under `/decision/api/servicing`:
  - `POST /{ref}/facilities/{fac}/schedules {method, frequency, firstDueDate, tenorMonths?, moratoriumMonths?}`
    (`servicing-schedule-propose`: LOAN_OPS / CREDIT_OPS) → DRAFT;
  - `POST /schedules/{id}/confirm` (`servicing-schedule-confirm`, a different person) → ACTIVE, the prior ACTIVE
    version SUPERSEDED;
  - `POST /schedules/{id}/reject {reason}`;
  - `GET /{ref}/facilities/{fac}/schedules`, `GET /{ref}/facilities/{fac}/schedule-of-record` (404 when none),
    `GET /{ref}` (per-facility servicing status).
- **What it is computed on.**
  - The principal is the outstanding: released drawdowns less confirmed principal.
  - The rate is the rate of record: benchmark + spread for a floating facility, else the ACCEPTED price of record.
    Otherwise 409 `SCHEDULE_RATE_NOT_STATED`; an indicative or default rate is never used.
  - Every version pins its policy record + version, the engine version and a fingerprint of its inputs.
- **Refusals (409).**
  - `NOTHING_OUTSTANDING`; `SCHEDULE_TENOR_EXCEEDS_FACILITY`; a method / frequency / tenor / moratorium outside the policy.
  - `SERVICING_CURRENCY_MIXED`; `SERVICING_ISLAMIC_NOT_SUPPORTED`.
  - `AMENDMENT_PENDING` (a servicing amendment is open).
  - On confirm: `SCHEDULE_NOT_LATEST_DRAFT`; `SCHEDULE_INPUTS_MOVED` (the ledger or rate moved since the proposal);
    `SCHEDULE_DECIDED_BY_AMENDMENT` (an amendment's version is decided by its amendment).
  - `FACILITY_CLOSED` / `FACILITY_CLOSURE_PENDING`.
- **Gates.** X-Actor is 400 when absent. A SERVICE / AI principal is 403 naming its kind. Maker = checker is 403.
  Under the `facility-servicing` lock, at most one ACTIVE version per facility (partial unique index).

## Limit cancellation (limit-service)

- **Endpoints** under `/limits/api/limits/cancellations`:
  - `POST {applicationRef, facilityRef, reason}` (`limit-cancel-request`: CREDIT_OPS / CAD_OPS) → REQUESTED `LCN-<id>`;
  - `POST /{id}/approve` (`limit-cancel-approve`: CAD_HEAD / CREDIT_ADMIN / CREDIT_HEAD, not the requester) → CANCELLED;
  - `POST /{id}/reject {reason}`;
  - `GET ?applicationRef=`, `GET /{id}`.
- **Execution** (one transaction, nothing written on any refusal):
  1. every reservation in the facility's subtree is released through `UtilisationService.apply` (RELEASE_RESERVE,
     txnRef `<LCN or FCL ref>/<line>`). Each node releases only its OWN share: its `reserved` less its direct
     children's, taken before any release. A reservation rolls up the parent chain, so this takes each one off the
     ancestors exactly once.
  2. every node of the subtree becomes CLOSED with `closed_at`, `closed_by` and `closure_ref`;
  3. the facility's base amount comes off every ancestor, and its sanctioned amount too (in the ancestor's currency, or
     its base amount for a base-currency ancestor).
- **Refusals (409).** `LIMIT_UTILISED` (outstanding > 0 on any line of the subtree, at request and at execution);
  `LIMIT_CLOSED`; `LIMIT_CANCEL_INTERCHANGEABLE`; `LIMIT_CANCEL_PENDING` (one REQUESTED per line);
  `LIMIT_CANCEL_CURRENCY` (an ancestor in a third currency); `LIMIT_CANCEL_DECIDED`.
- **The SERVICE door** `POST …/facility-closure {applicationRef, facilityRef, closureRef, requestedBy, approvedBy, reason}`:
  - callers on `helix.limit.closure.writers` only (default `system.decision-service`; anyone else 403);
  - on `ApiClientScopes.INTERNAL_ONLY`;
  - idempotent on `closureRef`; a line already closed by a person's cancellation answers that row `alreadyClosed: true`.
- **CLOSED guards** (409 `LIMIT_CLOSED`):
  - every utilisation action (after the idempotency replay, so a replay still answers);
  - a single-node freeze / unfreeze;
  - extend;
  - resync;
  - the application-level freeze / unfreeze already skipped CLOSED lines.
- **The book.** A CLOSED line leaves the exposure-norm book and the EOD batch.

## Facility closure (decision-service)

- **Readiness** `GET /decision/api/servicing/{ref}/facilities/{fac}/closure-readiness` is read-only. It lists every
  check with its value and source:

| Code | Blocks when |
|---|---|
| `FACILITY_OUTSTANDING` | outstanding principal > 0 |
| `REPAYMENT_PENDING` | a RECORDED repayment |
| `DRAWDOWN_IN_FLIGHT` | a DRAFT or AUTHORIZED drawdown |
| `LIMIT_UTILISED` | the limit line's outstanding > 0 (read strictly: 404 → 409 `LIMIT_NODE_NOT_FOUND`, outage 502) |
| `CAD_ITEMS_OPEN` | a deal-level CAD item PENDING / SUBMITTED / NON_COMPLIED, or DEVIATION without an APPROVED deviation |
| `MER_ITEMS_OPEN` | a DOCUMENT / CONDITION item OPEN / SUBMITTED / OVERDUE / ESCALATED (recurring RENEWAL items are listed, not blocking) |
| `AMENDMENT_PENDING` | a PROPOSED amendment on the facility |
| `COLLECTIONS_OPEN` | a collections case OPEN or LEGAL on the facility |

- **Request** `POST …/facilities/{fac}/closure {reason: REPAID, note?}` (`facility-closure-request`: LOAN_OPS /
  CREDIT_OPS / CAD_OPS):
  - the checks run outside the transaction, and every blocker is refused in one sentence;
  - then, under the `facility-servicing` lock, the local facts are re-checked and the row is inserted REQUESTED
    `FCL-<id>` (`ux_facility_closure_open`);
  - SETTLED / RESTRUCTURED are 400 `CLOSURE_REASON_NOT_BUILT`.
- **Approve** `POST /decision/api/servicing/closures/{id}/approve` (`facility-closure-approve`: CAD_HEAD /
  CREDIT_ADMIN / CREDIT_HEAD, not the requester). Approve and reject of one facility's closure run under a
  `ClusterLock` (`decision.facility-closure-decide/<ref>/<fac>`), because the limit cancellation is irreversible and
  outside the write transaction: a reject cannot commit while an approval's cancellation is in flight.
  1. the closure is re-read as REQUESTED and every check is re-run fresh;
  2. the limit is cancelled through the SERVICE door, naming both persons;
  3. under the lock, the closure is stored APPROVED with the cancellation ref and the checks.
  A retry finds the same cancellation by its closure ref.
- **Reject** `POST …/closures/{id}/reject {reason}`.
- **Interest.** Helix holds no interest receivable, so a closure states `interestReceivable: NOT_STATED`, never 0.
- **After APPROVED** these are 409 `FACILITY_CLOSED`; while REQUESTED they are 409 `FACILITY_CLOSURE_PENDING`. Each
  guard takes the `facility-servicing` lock inside the act's transaction:
  - amendment propose;
  - drawdown request;
  - repayment record;
  - the core-banking repayment ingest (nothing written, no guard record: a re-delivery is refused again);
  - a schedule proposal.
- **What a closure leaves untouched.** Origination's facility amount stays, and `DoaExposure` still counts the facility.

## Gaps (cut this week, written follow-ups)

- **A3 settlement.**
  - The settlement quote + print (V99.8.272).
  - The SETTLEMENT amendment (V99.8.273).
  - Closure SETTLED and the `LIFECYCLE_SETTLED` notice (also owed on REPAID — not sent this week).
- **A4.** DEFERRAL and POSTPONEMENT over the schedule of record.
- **A5.** Restructure linkage (origination V106.270, closure RESTRUCTURED).
- **Interchangeable lines.** A line in an interchangeable group cannot be cancelled (`LIMIT_CANCEL_INTERCHANGEABLE`).
- **Pre-existing, reported only.** `resyncFacility` rolls a native-currency delta into the parent's `sanctionedAmount`.
