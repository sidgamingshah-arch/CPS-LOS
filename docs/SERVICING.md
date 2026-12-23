# Servicing (Theme Q)

Helix's post-sanction servicing of a facility. It covers the repayment schedule of record, the stateless repayment
simulator, the settlement quote, the servicing amendments (settlement, deferral, postponement), the cancellation of a
facility's limit and the closure of a repaid or settled facility. Every figure is deterministic. Every write is a named
person's act, and maker-checker where it changes a record. No figure of record outside the servicing records moves:
rating, capital, pricing and exposure / ECL are untouched, and origination's facility is untouched except a
POSTPONEMENT's approved tenor.

Built this week: tiers **A1** (engine, policy, schedule of record, simulator), **A2** (limit cancel, facility closure
REPAID), **A3** (settlement quote, SETTLEMENT amendment, closure SETTLED), **A4** (DEFERRAL, POSTPONEMENT) and **A5**
(restructure linkage, closure RESTRUCTURED; its UI is the closure fold only — see *Gaps*).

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

- An amendment type may be switched on only once it is built (`ServicingPolicy.BUILT_TYPES`: SETTLEMENT, DEFERRAL,
  POSTPONEMENT). Any other `enabled: true` is 400 `SERVICING_TYPE_NOT_BUILT`, so no switch can be turned on ahead of
  its safety net. All three ship `enabled: false`; turning one on is a maker-checker edit of this record.
- AMENDMENT_REASON codes `AR_DEFERRAL`, `AR_POSTPONEMENT` and `AR_SETTLEMENT` are seeded absent-only.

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
  - `{reason: SETTLED, settlementAmendmentId}` needs an APPROVED SETTLEMENT amendment of this facility (409
    `SETTLEMENT_NOT_APPROVED`, checked at request, inside the transaction and again at approval);
    `settlementAmendmentId` on any other reason is 400;
  - `RESTRUCTURED` needs an ACTIVE restructure link taking the facility out (409 `RESTRUCTURE_LINK_REQUIRED`); any
    other reason is 400 `CLOSURE_REASON_NOT_BUILT`.
- **Approve** `POST /decision/api/servicing/closures/{id}/approve` (`facility-closure-approve`: CAD_HEAD /
  CREDIT_ADMIN / CREDIT_HEAD, not the requester). Approve and reject of one facility's closure run under a
  `ClusterLock` (`decision.facility-closure-decide/<ref>/<fac>`), because the limit cancellation is irreversible and
  outside the write transaction: a reject cannot commit while an approval's cancellation is in flight.
  1. the closure is re-read as REQUESTED and every check is re-run fresh;
  2. the limit is cancelled through the SERVICE door, naming both persons;
  3. under the lock, the closure is stored APPROVED with the cancellation ref and the checks.
  A retry finds the same cancellation by its closure ref.
- **Reject** `POST …/closures/{id}/reject {reason}`.
- **Notice.** An APPROVED REPAID or SETTLED closure records one `LIFECYCLE_SETTLED` notice (dedupe `closure:<id>`, in the
  approval's transaction, delivered after commit). Its vars are the reference, facility, closure ref, reason and a
  customer-safe sentence ("settled and closed on …" / "repaid in full and closed on …") — no amount, currency or
  concession.
- **Interest.** Helix holds no interest receivable, so a closure states `interestReceivable: NOT_STATED`, never 0.
- **After APPROVED** these are 409 `FACILITY_CLOSED`; while REQUESTED they are 409 `FACILITY_CLOSURE_PENDING`. Each
  guard takes the `facility-servicing` lock inside the act's transaction:
  - amendment propose;
  - drawdown request;
  - repayment record;
  - the core-banking repayment ingest (nothing written, no guard record: a re-delivery is refused again);
  - a schedule proposal.
- **What a closure leaves untouched.** Origination's facility amount stays, and `DoaExposure` still counts the facility.

## The settlement quote (decision V99.8.272)

- `POST /decision/api/servicing/{ref}/facilities/{fac}/settlement-quotes {settlementDate?}` (`settlement-quote`, a
  person; X-Actor 400). The date defaults to today; a past date or one beyond `quote.maxSettlementDays` is 400.
- It needs the ACTIVE schedule of record (409 `SCHEDULE_OF_RECORD_REQUIRED`) and one currency. Nothing owed is 409
  `NOTHING_OUTSTANDING`.
- A date on or after the next due date is 409 `SETTLEMENT_DATE_PAST_DUE_DATE` (the instalment falls due first).
- A ledger behind its schedule (outstanding above the scheduled balance, or confirmed interest below the interest due)
  is 409 `SETTLEMENT_ARREARS_NOT_STATED`: Helix holds no arrears figure, so it quotes none.
- **Figures** (`settlement-quote/1`, BigDecimal, HALF_UP to minor units):
  - principal = the outstanding principal;
  - accrued interest = principal × the schedule's rate × days / `dayCountBasis`, from the later of the schedule's
    interest start and the last due date on or before the settlement date;
  - prepayment fee = principal × `prepaymentFeeRate`; total = their sum.
- The row `SQ-<id>` pins the schedule version, policy version, price of record, rate source, engine and the ledger
  fingerprint; it is append-only. A quote is valid to the end of its settlement date.
- `GET …/settlement-quotes`, `GET /decision/api/servicing/settlement-quotes/{id}`, `…/{id}/replay` (recompute;
  `inputsMoved` true / false; writes nothing) and `…/{id}/print` (X-Actor; nonce CSP first; headed SETTLEMENT QUOTE —
  FOR <date>, NOT A CLOSURE; audited `SETTLEMENT_QUOTE_RENDERED`).

## Servicing amendments (decision V99.8.273)

`POST /decision/api/servicing/{ref}/facilities/{fac}/amendments {type, reasonCode, reason, terms}` (`FACILITY_AMEND_PROPOSE`,
a person); `GET` the same path lists them. Approve / reject are the existing `/decision/api/amendments/{id}/approve|reject`.

- **Before anything is written:** X-Actor 400; reason code required (400 `REASON_CODE_REQUIRED`) and governed
  (`AMENDMENT_REASON`); the type enabled (409 `SERVICING_TYPE_NOT_ENABLED`); an Islamic facility 409
  `SERVICING_ISLAMIC_NOT_SUPPORTED`; the facility open, with no PROPOSED amendment, under the `facility-servicing` lock.
- **Routing** is the TENOR_EXTENSION shape: the deal total at current amounts (no override), the FX pin when FX is
  used, the scoped DoA level when the matrix has one, then the committee-class rule. No exposure norm is evaluated.
  The `FACILITY_AMENDMENT_PROPOSED` event carries the same detail keys. A committee-class route stays unapprovable.
- **Approval and rejection** both run under the `facility-servicing` lock and re-read the amendment's status as stored
  (a decision another person committed first is 409, never overwritten). Approval also applies the `SERVICING_POLICY` in
  force THEN: a type switched off since the proposal is 409 `SERVICING_TYPE_NOT_ENABLED`; DEFERRAL / POSTPONEMENT terms
  outside the caps as they now stand (count, months, recovery, the facility tenor within `schedule.maxTenorMonths`) are
  409 `SERVICING_POLICY_MOVED`. The amendment stays PROPOSED; reject it and propose again.
- **UI.** The Servicing card's Settlement and Deferral / postponement folds offer each proposal only when the policy in
  force enables its type and no amendment of any type on the facility awaits a decision; otherwise the button is
  disabled and says why. Every act in any fold re-reads every fold.
- **SETTLEMENT** `{quoteId, waive {ACCRUED_INTEREST?, PREPAYMENT_FEE?}}`:
  - the quote must be this facility's (400), unexpired (409 `SETTLEMENT_QUOTE_EXPIRED`) and unmoved (409
    `SETTLEMENT_QUOTE_MOVED`), checked at proposal and again at approval;
  - a principal waiver is 409 `SETTLEMENT_PRINCIPAL_CONCESSION` (the collections write-off is its path); a component
    not in `waivable` is 409 `SETTLEMENT_WAIVER_NOT_ALLOWED`; a waiver above the quote's figure, an unknown component or
    term is 400; no concession is 400 `SETTLEMENT_NO_CONCESSION`;
  - the route is lifted to the authority the concession routes to on its own (as a fresh exposure with a deviation),
    never below it;
  - approval moves nothing: no facility, limit or schedule write. The payment is an ordinary repayment and the closure
    SETTLED is a second act.
- **DEFERRAL** `{fromInstalment k, count n ≤ maxInstalments, recovery SPREAD | END}` and **POSTPONEMENT**
  `{fromInstalment k, months m ≤ maxMonths, a multiple of the period}` re-cut the ACTIVE schedule (409
  `SCHEDULE_OF_RECORD_REQUIRED`) into a DRAFT version (basis DEFERRAL / POSTPONEMENT, `baseVersionId`, `amendmentId`)
  stored at proposal, so the approver decides the exact rows:
  - instalment k must fall due after today (409 `SERVICING_ROW_PAST`), at proposal and at approval; rows before k are
    copied as stored; every later row's interest is recomputed on its opening balance; the last row absorbs the
    residue;
  - DEFERRAL: rows k..k+n−1 interest only; their principal recovered equally over the rows after the block (SPREAD) or
    on the last row (END). A block that reaches the last row is 409 `DEFERRAL_NO_RECOVERY_ROWS`; a block with no
    principal 400 `DEFERRAL_NOTHING_DEFERRED`. Tenor and amount are unchanged;
  - POSTPONEMENT: m / period interest-only rows at the gap's original due dates, then rows k.. shifted by m months.
    The schedule's and the facility's tenor grow by m, both within `schedule.maxTenorMonths` (400);
  - the version is decided only through its amendment (schedule confirm / reject is 409
    `SCHEDULE_DECIDED_BY_AMENDMENT`);
  - approval re-checks that the draft is still DRAFT and its base still ACTIVE (409 `SCHEDULE_MOVED`), then activates
    it (the base becomes SUPERSEDED). A POSTPONEMENT also applies the new tenor to the facility of record and the limit
    node (absolute targets, retry-safe; a refusal rolls the approval back), after checking the facility's tenor has not
    moved since the proposal (409 `SCHEDULE_MOVED`). A tenor that already equals the target is accepted, so a retry
    after an attempt whose origination write committed before a later step failed completes rather than being refused;
  - a rejection marks the draft REJECTED;
  - an ORIGINAL draft proposed before a version became the schedule of record can no longer be confirmed (409
    `SCHEDULE_MOVED`), so a re-cut is never silently undone.

## Restructure linkage (origination V106.270, decision V99.8.274)

A restructure is a take-out by a new, separately decided deal. Nothing is transferred: the old facility's balance is
repaid by an ordinary repayment, and the old facility closes only on the new deal's decision.

- **Link** `POST /origination/api/applications/{ref}/facilities/{fac}/restructure-links {closesApplicationReference,
  closesFacilityRef, reason}` (`restructure-link`: RM, CREDIT_OPS; a person; X-Actor and reason 400). An unknown facility
  on either side is 404. 409 refusals: `RESTRUCTURE_SELF` (a facility of the deal itself),
  `RESTRUCTURE_COUNTERPARTY_MISMATCH`, `RESTRUCTURE_SOURCE_NOT_SANCTIONED` (the facility taken out is not on an
  APPROVED / CONDITIONALLY_APPROVED / DISBURSED deal), `STRUCTURE_LOCKED` (the restructuring deal is past PRICING, by
  origination's own structure lock) and `RESTRUCTURE_ALREADY_LINKED`. `KeyedLock("restructure-link",
  "<closesRef>/<closesFacility>")` first; `ux_restructure_link_active` on both lines.
- **Withdraw** `POST /origination/api/restructure-links/{id}/withdraw {reason}`: the restructuring deal's structure must
  be open; only an ACTIVE link.
- **Reads** `GET /origination/api/applications/{ref}/restructure-links` (links on either side) and
  `GET /origination/api/restructure-links/closing?applicationReference=&facilityRef=` (the ACTIVE link, or 404).
- **Closure.** decision-service reads the link strictly (404 = none; an outage 502). A facility with an ACTIVE link:
  - closes only as RESTRUCTURED (REPAID / SETTLED: the readiness check `RESTRUCTURE_LINKED` blocks);
  - only once the restructuring deal is APPROVED / CONDITIONALLY_APPROVED / DISBURSED (`RESTRUCTURE_NOT_DECIDED`
    naming its status, read strictly through `applicationStrict`);
  - and with every other check passing, outstanding 0 included.
  The closure stores `restructureLinkId` and `restructuringApplicationReference`; approval re-reads the link and refuses
  a different or withdrawn one (409 `RESTRUCTURE_LINK_REQUIRED`). Readiness states `closesAs` (REPAID / RESTRUCTURED)
  and the link. A RESTRUCTURED closure records no `LIFECYCLE_SETTLED` notice.

## Gaps (cut this week, written follow-ups)

- **Quote expiry** is asserted only by its rule (valid to the end of its settlement date); no suite drives the clock.
- **Capitalised interest and floating rates.** A DEFERRAL keeps the original principal plan (it does not re-level an
  EMI) and never capitalises interest; a floating schedule is not re-cut on a rate reset.
- **A5's link UI.** Creating and withdrawing a link has no screen yet (API only); the Servicing card shows the link and
  offers *Request closure (restructured)*. Follow-up: a *Restructure* fold on the new deal's facility (pick the
  counterparty's sanctioned facility; `POST …/restructure-links`; withdraw), with `servicing_ui` assertions.
- **A declined restructure.** Its link cannot be withdrawn (the declined deal's structure is locked), so the facility it
  named cannot close as REPAID either. Open question: should a link to a DECLINED / WITHDRAWN deal lapse, or be
  withdrawable by a person?
- **Interchangeable lines.** A line in an interchangeable group cannot be cancelled (`LIMIT_CANCEL_INTERCHANGEABLE`).
- **Pre-existing, reported only.** `resyncFacility` rolls a native-currency delta into the parent's `sanctionedAmount`.
