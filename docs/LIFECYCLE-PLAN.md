# LIFECYCLE-PLAN: the lifecycle derived from domain evidence (P0-1 / P0-1a / P0-1b)

**Basis.** This is the winning design (`design-minimal-safe.md`) with the judge's eight grafts and nine
corrections applied. Where the two disagree, this file wins. Code references were re-checked at HEAD
`99cc05d`.

**Binding: REVIEW-ASSESSMENT (i)#1 Correction.** Every section below is written against it:
- no caller types a status;
- origination re-reads the decision of record and fails closed (502);
- the target status is derived and a mismatched event is refused (409);
- the endpoint is SERVICE-only;
- EVIDENCED closure and reconcile re-fetch evidence from the owner and stamp `audit.engine`;
- a forged `{event:DECIDED,outcome:APPROVE}` on a pending deal is 403/409 and the status does not move;
- reconcile given a fabricated `evidenceRef` closes nothing.

(i)#3 (the rework path) is applied in full.

**Floor correction to the brief.** The decision-service floor is **V99.7.47**
(`V99.7.47__document_version_authorship.sql`, from 55b0cde), not V99.7.40. This round adds **no**
decision migration. The ledger's Phase-1 slot V99.10 stays free and is still above the floor.

---

## 0. What changes, in one screen

| Record | Today (verified) | After this round |
|---|---|---|
| Application status | Three writers only:<br>- `create` → INTAKE (`OriginationService.java:279`)<br>- `spread` → SPREADING (`:1281`)<br>- the unguarded `updateStatus` (`:354-366`), via `PATCH /status` (`OriginationController.java:116`). Its X-Actor defaults to `system` and the write is stamped `audit.human`.<br><br>Nothing in the product moves a deal past PRICING. | After commit, decision-service tells origination **that** a route or decide happened. Origination re-reads decision-service's history and **derives** the status. The body can never choose it.<br><br>The PATCH is narrowed to WITHDRAWN. A fenced, test-only ADMIN mode keeps the suites' fixtures working. |
| Engine stages | `WorkflowClient.record` has no production caller (`WorkflowEngine.java:524-531`, `:783`). Instances sit at INTAKE/IN_PROGRESS with the SLA breached. `mirrorClose` closes stage-entry rows but "the engine's stage state is NOT moved" (`WorkItemService.java:432`). | decision-service and origination post the **act** to a SERVICE-only evidence endpoint. Workflow re-fetches the act and the earlier stages' evidence from their owners. It closes stages COMPLETE with basis `EVIDENCED`, keeping `attributedTo` (the domain human) and `completedBy` (the SYSTEM recorder) separate.<br><br>Whenever the engine closes a stage, by any path, it closes that stage's own `STAGE_<key>` rows. |
| Case header | The owner comes only from a domain item, and engine items are counted, never used (`case-header.ts:242`, `OWNER_NOT_TRACKED`). The stage SLA reads NOT STATED, and the tracker strip is hidden (`DealWorkspace.tsx:497`). | Workflow-service computes the **owner verdict** and the **stage SLA** (one rule, with a stated basis). The case view quotes them, and the header quotes the case view. |
| My Workspace | Folds STALE engine rows (`work-items.ts:470`). | Rows close on the act (and on every engine close path), and reconcile closes legacy rows. The fold remains only as a legacy backstop. |

---

## 1. Goals and non-goals

### Goals

1. The application status has one source: the decision of record for PENDING_APPROVAL, APPROVED,
   CONDITIONALLY_APPROVED, DECLINED and RETURNED, and origination's own acts for the rest. No caller can type a status
   that the lifecycle owns.
2. The engine's stages move on real domain acts, through a re-fetched evidence closure. The recorder
   (SYSTEM) and the attributed human are separate fields, so no row ever reads HUMAN for a SYSTEM write.
3. The case header can name an owner and a stage SLA from server-side facts (P0-1b), whenever the
   tracker really follows the deal.
4. No new STALE stage rows appear, and legacy ones are reconciled away.
5. The rework path works (Correction #3): REFER → RETURNED → edit → re-route → PENDING_APPROVAL.
6. Every posture change sits behind a property. Where the owner has not decided, the default keeps today's
   behaviour. (D-L2 was decided on 2026-12-03 as option (d) for PRICING and CREDIT_PROPOSAL; see §13 item 1.)
7. No authoritative figure moves. Rating, pricing and capital are byte-identical across every lifecycle,
   evidence and reconcile call, and the e2e asserts this.

### Non-goals (this round), with the reason for each

- **P0-3f (every decision through the engine gate)** is deferred. The design is forward-compatible: once
  a single-signatory APPROVAL closes as the human's own gate vote, the DECIDED evidence finds it
  ALREADY complete. Bringing it in would add a workflow dependency to every decide, plus a router ≠ signer
  rule on about 25 route-using suites.
- **Origination and risk emitters** (spread posted / confirmed, rating confirmed). There is no new semantics: their
  evidence is pulled by catch-up at the next act. Until they exist, a pre-route deal does not report
  `followsEvidence`.
- **PRICING and CREDIT_PROPOSAL fetchers.** PRICING has no recorded human act. Attributing it to the router
  is explicitly **not** done (judge).
- **Not built here:**
  - DISBURSED from a drawdown act, book gating, SANCTIONED limits (P0-1d/e);
  - ROUTE_VOIDED (decision-service has no void act);
  - P0-1c full chips, the "In appraisal" relabel and the fallback chip;
  - P0-1f packs.
- **"Advance only where no evidence source exists"** (`helix.workflow.evidence.exclusive`, future). It would
  403 the human advances that `e2e_workflow` §4/§4b/§13 make. A human advance stays labelled MANUAL under
  the human's own name.
- **Real service authentication** (P0-2c). The `helix.gateway.refuse-service-principals` filter is
  documented here as the hardening option (default false, owner call at P0-2c). It is not built: the suites send
  `system` through the gateway today (`e2e_deal_edit.py:233`).
- **The S3-NAV-1 My Work tabs.** This round only makes stage SLA available to them.

---

## 2. The status graph and who may move it

`helix-common Enums.ApplicationStatus` gains **RETURNED**. That is a helix-common change, so the build
must be `mvn -DskipTests clean package`, followed by the javap check.

### 2.1 Writers and basis (new column `status_basis`)

| Status | Writer | `status_basis` |
|---|---|---|
| DRAFT / INTAKE | `create` | `ORIGINATION` |
| SPREADING | `spread` | `ORIGINATION` |
| RATING / CAPITAL / PRICING | nobody in the product (ADMIN mode only, as a fixture) | `ADMIN_PATCH` |
| PENDING_APPROVAL / APPROVED / CONDITIONALLY_APPROVED / DECLINED / RETURNED | `POST /lifecycle`, derived from the decision of record | `LIFECYCLE` |
| DISBURSED | ADMIN mode only (P0-1d/e owns the real act) | `ADMIN_PATCH` |
| WITHDRAWN | the PATCH (either mode), by a named human | `ORIGINATION` (WITHDRAW_ONLY) / `ADMIN_PATCH` |
| legacy row | — | `NULL`, meaning unknown and stated as such |

### 2.2 `StatusOfRecord.derive(history)` (origination, one function)

It reads the **whole** `GET decision-service /api/decisions/{ref}/history` (newest first). This is the same reason
`lockingDecision` (`OriginationService.java:648`) reads the history: read alone, the latest row lets
"re-route, then REFER" talk a standing APPROVE out of existence. The history is a superset of the
Correction's `GET /api/decisions/{ref}`, so the guarantee holds.

```
derive(history):
  empty                                          -> NO_DECISION (the status is not lifecycle-owned)
  newest DECIDED row with outcome APPROVE | CONDITIONAL_APPROVE | DECLINE (binding)
                                                 -> APPROVED | CONDITIONALLY_APPROVED | DECLINED, basis that row
     (a later PENDING re-route or REFER never lifts a binding decision: the lock reader's rule)
  else latest row PENDING_APPROVAL               -> PENDING_APPROVAL, basis latest; expected event ROUTED
  else latest row DECIDED REFER                  -> RETURNED, basis latest;         expected event DECIDED
  else (status/outcome not recognised)           -> 409 UNRECOGNISED_DECISION (fail closed)
  binding basis: decidedBy must resolve PrincipalKind HUMAN (ActorDirectory.principalKind), or be
     "COMMITTEE" on a decisionMode=COMMITTEE row; otherwise 409 DECIDER_NOT_HUMAN.
     A directory that cannot answer gives 502 LIFECYCLE_UNVERIFIABLE.
```

### 2.3 Legal moves

An illegal move is a 409 `ILLEGAL_TRANSITION`, and the status is unchanged.

```
 {DRAFT, INTAKE, SPREADING, RATING, CAPITAL, PRICING, RETURNED}
     ── ROUTED ──►  PENDING_APPROVAL ── DECIDED ──► APPROVED | CONDITIONALLY_APPROVED | DECLINED
     ── DECIDED ─►  (route implied by the decided row; a stale-but-true ROUTED after DECIDED converges too)
 PENDING_APPROVAL ── ROUTED (new decision id: re-route while pending) ──► PENDING_APPROVAL  (REBASED)
 PENDING_APPROVAL ── DECIDED REFER ──► RETURNED ── ROUTED ──► PENDING_APPROVAL         (Correction #3 rework)
 {DRAFT … PRICING, RETURNED, PENDING_APPROVAL} ── WITHDRAWN (PATCH, human) ──► WITHDRAWN (graft: PENDING allowed)
 binding status ── a newer binding row ──► that row's status (re-route over a sanction, then a new decide)
 WITHDRAWN : terminal. Every lifecycle event is 409 APPLICATION_WITHDRAWN; route/decide are refused (§4.2).
 DISBURSED : sticky. A derived APPROVED/CONDITIONALLY_APPROVED is NO_CHANGE; anything else is 409 ILLEGAL_TRANSITION.
 basis ADMIN_PATCH : the decision of record wins (the audit detail carries overrodeAdminStatus=true).
 same target, same basis row : 200 NO_CHANGE, nothing written, no audit row.
 WITHDRAWN after any binding DECIDED row in the history : 409 DECIDED_CANNOT_WITHDRAW (Correction #3).
```

### 2.4 Who may move it

| Path | Who | Gate |
|---|---|---|
| `POST /api/applications/{ref}/lifecycle` | `system.decision-service` only | The new `ProtectedAction.APPLICATION_LIFECYCLE` ("application-lifecycle") has an **empty role set**. Origination enforces it as `PrincipalKind == SERVICE` **and** actor ∈ `helix.origination.lifecycle.callers` (default `system.decision-service`). The key is never resolved through `ActorDirectory.require`, so no ACTION_ROLE record can widen it. A HUMAN or AI_AGENT gets 403 `forbiddenAutonomy` naming `application-lifecycle`. |
| PATCH, mode `WITHDRAW_ONLY` (default) | a HUMAN holding the new `ProtectedAction.APPLICATION_WITHDRAW` ("application-withdraw": RM, RM_HEAD, CREDIT_OPS), checked through `ActorDirectory.require` (hard, fail-closed) | The target must be WITHDRAWN; a same-status PATCH is a 200 no-op; any other value is 409 `STATUS_IS_DERIVED`, naming the event that would produce it. The history is re-read first (502 when unreadable), and a binding decision gives 409 `DECIDED_CANNOT_WITHDRAW`. The RM-**owner** check is an open item; see the owner questions and ALIGNMENT-DECISIONS. |
| PATCH, mode `ADMIN` (test launcher only) | anyone, as today, over any status whose basis is **not** `LIFECYCLE` (the gate is basis-only on purpose: the §7.1(b) fixtures type a lifecycle-owned status while decision-service is unreadable, so a history re-read would either 502 them or fail open); never out of WITHDRAWN (409 `APPLICATION_WITHDRAWN`, review fix) | (1) It **refuses to start** unless `helix.security.mode` is `none` (fence, correction 5).<br>(2) Over a `LIFECYCLE` basis it may only re-send the same value (no-op) or WITHDRAWN (same rule as above). Any other value is 409 `STATUS_IS_DERIVED`, so even the test stack can never relabel a derived status.<br>(3) The audit is stamped with the caller's **real kind**: `system` gives `audit.engine` (SYSTEM), a human gives `audit.human`. This fixes the pre-existing forged HUMAN line now.<br>(4) `status_basis=ADMIN_PATCH`, plus detail `path=ADMIN_STATUS_PATCH, principalKind`. |

**Under `security.mode=none`, stated plainly.** Anyone can send `X-Actor: system.decision-service`, and the kind
gate only narrows the field. **The re-read is the load-bearing control**: a forger who passes the gate can
only make origination re-derive what decision-service already records, so a forged call is a reconcile.
The documented hardening option is the gateway filter `helix.gateway.refuse-service-principals` (default
false, owner call at P0-2c).

---

## 3. Origination endpoints and the evidence re-read

New classes: `api/ApplicationLifecycleController`, `service/ApplicationLifecycleService` (an orchestrator with
**no** transaction of its own), `service/StatusOfRecord`, `dto/LifecycleDtos`, and
`config/StatusPatchModeGuard` (the startup fence).

### 3.1 `POST /api/applications/{ref}/lifecycle` (SERVICE-only)

The body is a `Map<String,Object>`. Only `event` (ROUTED | DECIDED) and `decisionId` are read. Every other
key, `outcome` and `status` included, is **ignored** and echoed back in `ignoredFields`.

1. **Guard (§2.4).** On failure: 403. `audit.engine("APPLICATION_LIFECYCLE_REFUSED", …)` is stamped
   `{refusal: FORBIDDEN, caller, callerKind}` in its own short `TransactionTemplate`. This is not REQUIRES_NEW,
   because the orchestrator holds no transaction.
2. **Read the application** (404 when unknown) as `before`.
3. **Re-read the history outside any transaction** with the existing fail-closed `decisionService` RestClient
   (3 s connect / 5 s read). On any failure (404 included, as in `lockingDecision`) return **502**, write nothing,
   and log WARN.
4. **Derive (§2.2).** An empty history is 409 `NO_DECISION_OF_RECORD`.
5. **Handle `decisionId`** (graft 1 and correction 6). Every failure below is 409 with nothing written, plus a REFUSED line:
   - **Missing or non-numeric:** 409 `LIFECYCLE_EVENT_MISMATCH`. The message names the decision of record and the
     event it supports, for example: "decisionId is required; the decision of record is #N (PENDING_APPROVAL), whose event
     is ROUTED". An event is never accepted blind.
   - **Not in this deal's history:** 409 `LIFECYCLE_EVENT_MISMATCH` ("#X is not a credit decision of REF").
   - **Event does not fit the row:** 409 `LIFECYCLE_EVENT_MISMATCH`. ROUTED needs the named row to exist in the history (a stale-but-true
     route is accepted). DECIDED needs the named row to be DECIDED.
   - **Unknown event:** 409.
6. **Run the move check (§2.3).** Then, in **one short transaction**, re-read the application. If its status or basis differs from
   `before`, return 409 `STATUS_MOVED`. Otherwise set `status`, `status_basis=LIFECYCLE`, `status_decision_id`,
   `status_changed_at` and `status_attributed_to` (routedBy | decidedBy), and stamp
   `audit.engine("APPLICATION_STATUS_DERIVED", "Application", ref, …)` with `{from, to, event, basisDecisionId,
   basisStatus, basisOutcome, attributedTo, attributedToKind, recordedBy, overrodeAdminStatus}`.
7. **Response:** `{outcome: MOVED | REBASED | NO_CHANGE, from, to, basisDecisionId, ignoredFields}`.

### 3.2 `GET /api/applications/{ref}/lifecycle` (read; the twin of `/locks`)

Returns `{status, statusBasis, statusDecisionId, statusChangedAt, statusAttributedTo, derivedStatus,
derivedBasisDecisionId, inSync, rule}`, computed by the same `derive`. An unreadable history is a 502, exactly as `/locks`.
It writes nothing.

### 3.3 `POST /api/applications/lifecycle/reconcile[?ref=]`

- **Who:** a named X-Actor (recorded as `requestedBy`). Which role may call reconcile is an owner question.
- **No steering:** a `status`, `outcome`, `decisionId` or `evidenceRef` in the query or body is **400
  `RECONCILE_DERIVES_STATUS`**, and nothing is read or written.
- **What it does:** for each application (or `ref`), it applies the same derivation and move check.
- **Report:** `{examined, moved[], unchanged, drift[], failures[]}`, plus `audit.engine("APPLICATION_LIFECYCLE_RECONCILED")`.
- **Drift is reported, never invented:**
  - `DRIFT_NO_DECISION`: the status is past PRICING with an empty history (the PATCH-typed "44 of 94"; the fix is the P0-1e re-seed);
  - `ILLEGAL_TRANSITION`.
- A second run moves 0.

### 3.4 The narrowed PATCH and the WITHDRAWN emitters

- The mode comes from an **explicit placeholder**:
  `helix.origination.status-patch.mode: ${HELIX_ORIGINATION_STATUS_PATCH_MODE:WITHDRAW_ONLY}`.
  Relaxed binding alone would map that env name to the wrong key.
- **WITHDRAWN while PENDING_APPROVAL is allowed** (graft 2). After the write commits, in either mode, origination makes two calls, both outside any transaction. Both are
  fail-soft but never silent (WARN, plus `LIFECYCLE_SYNC_FAILED` on origination's trail, plus the response header
  `X-Helix-Lifecycle`):
  1. **Workflow:** `WorkflowClient.evidence(ref, APPLICATION_WITHDRAWN, "application:<ref>")` as
     `system.origination-service`. Correction 8 says to use one path only, so this is the **only** engine call. The existing `POST /instances/{ref}/withdraw` is
     not called.
  2. **Decision-service:** `POST /api/decisions/{ref}/lifecycle/withdrawn` as `system.origination-service` (§4.3).
- `frontend/src/api.ts:499-500` `origination.status` has no caller and is renamed `withdraw(ref, actor)` (U3).

### 3.5 Locks: no message churn (correction 3; Correction #3)

- `RETURNED` joins `STRUCTURE_EDITABLE_STATUSES` (`OriginationService.java:140`), which is also the
  financials-editable set.
- **A status with basis `LIFECYCLE` keeps its status half, but as the in-transaction guard.**
  - **Pre-transaction order.** For a `LIFECYCLE` basis, the pre-transaction checks run the **decision half first**:
    `assertFinancialsLockOpen` (`:877`), `assertStructureLockOpen` (`:2695`), `financialsLockReason` (`:753`) and `locks()` (`:792`).
    Its message, `financialsLockMessage` or `structureLockMessage`, is the one returned, byte-identical to today.
    If that read is a 502, the status half answers instead (409, worded as below), so a status-frozen deal is still
    a 409 during a decision-service outage. That property is the one stated in the `assertFinancialsLockOpen` javadoc (`:870`).
  - **Inside the write transaction.** `assertFinancialsEditable` and `assertStructureEditable` re-check the status. For a
    `LIFECYCLE` basis the message is worded from `status_decision_id`:
    `"FINANCIALS_LOCKED: deal %s has credit decision #%s (%s) — …"` and
    `"STRUCTURE_LOCKED: deal %s has credit decision #%s (%s) — …"`. The label comes from the status (PENDING_APPROVAL;
    "DECIDED, APPROVE"; …). This is the race guard: a route that commits between the decision read and the write
    is still refused.
  - **`LockVerdict`.** When `status_basis=LIFECYCLE` and the decision half locks, the status half adds no
    reason and the verdict reports **basis `DECISION`**. With a LIFECYCLE status but no locking row
    (contradiction), or an unreadable history, it reports basis `STATUS` with the LIFECYCLE-worded reason
    and `decisionRecordRead` stated.
  - **Other bases** (`ADMIN_PATCH`, `ORIGINATION`, NULL) keep today's order and texts exactly.
- **Result.** The following asserts stay byte-compatible:
  - `e2e_deal_edit` refuse_every_structure_write (`:361-362`, used at `:383`/`:395`);
  - `e2e_spread_versions` §8 `:351` ("financials are locked past PRICING", ADMIN-patched), §9 `:376`, §12 `:587/:609/:619`;
  - `e2e_case_view` B `:1088` (basis DECISION) and L (basis STATUS).
- **A RETURNED deal** is editable by status, and a REFER does not lock, so the rework edit is a 200.

### 3.6 Startup fence

`StatusPatchModeGuard` is an `ApplicationRunner`, or a `@PostConstruct` on the controller. It throws at boot when
`mode=ADMIN` and `helix.security.mode` ≠ `none`, with the message: "the ADMIN status PATCH is a test-stack fixture
and cannot run with real authentication". U4 proves this with a private boot.

---

## 4. decision-service: the emitter, the withdrawn endpoint and the WITHDRAWN guard

### 4.1 `LifecycleNotifier`

A new component, shaped like `DecisionQueueMirror`. It is called by the controllers **after** the service
returns and after `queue.onRouted/onDecided`. It refuses to run inside a transaction
(`TransactionSynchronizationManager.isActualTransactionActive()`: WARN, then skip), so the single SQLite connection
is never held across the decision → origination → decision `/history` callback. It never rolls back a decision.

| Controller act | Calls (as `system.decision-service`) |
|---|---|
| `POST /decisions/{ref}/route`, row PENDING_APPROVAL | origination `POST /lifecycle {event: ROUTED, decisionId}`; workflow `evidence CREDIT_DECISION_ROUTED decision:<id>` |
| `POST /decisions/{ref}/decide`, row DECIDED (a vote that does not close the round is skipped, as in `onDecided`) | origination `{event: DECIDED, decisionId}`; workflow `CREDIT_DECISION_DECIDED decision:<id>` |
| `POST /cad/cases/{id}/complete` | workflow `CAD_COMPLETED cad:<id>` (no application status: the graph has no documentation state) |
| `POST /cad/cases/{id}/limit-release` | workflow `CAD_LIMIT_RELEASED cad:<id>` |

**Fail-loud, not fail-rollback.** The decision commits first and is the authority.

- **On failure:** the response gets the header
  `X-Helix-Lifecycle: application=MOVED:PENDING_APPROVAL; workflow=EVIDENCED:APPROVAL`, or `…=FAILED(502 …)` / `REFUSED(409 …)`.
  The JSON body stays a byte-identical `CreditDecision`. decision-service also stamps
  `audit.engine("LIFECYCLE_SYNC_FAILED", "Application", ref, {target, act, decisionId, httpStatus, message})` and logs WARN.
  Both reconciles heal the gap.
- **On success:** nothing is added to decision's trail; the record lives on the owners' trails.
- **Kill switch:** `helix.decision.lifecycle-sync.enabled` (default true). Setting it to false gives today's
  never-moving status and engine, and also switches off the §4.2 guard.

### 4.2 Route and decide refuse a WITHDRAWN application (graft 2)

| Act | Read | WITHDRAWN status | Read fails |
|---|---|---|---|
| `DecisionService.initiate` (route) | `GET origination /api/applications/{ref}` (`LoanApplicationRefDto` already carries `status`, `UpstreamClient.java:537`), next to its existing strict origination reads | **409 `APPLICATION_WITHDRAWN`** before anything is written | already fails closed today |
| `admit` (decide) | the same read, in a non-transactional admission (`decide` at `:656` is not `@Transactional`) | **409 `APPLICATION_WITHDRAWN`** | **502** (new availability dependency; see Risks) |

### 4.3 `POST /api/decisions/{ref}/lifecycle/withdrawn` (SERVICE-only; new `api/DecisionLifecycleController`)

- **Caller.** It must be `PrincipalKind SERVICE` and `system.origination-service`. Otherwise 403 `forbiddenAutonomy`.
- **Re-read.** It **re-reads origination** `GET /api/applications/{ref}`, outside any transaction. If the status is not WITHDRAWN it returns 409
  `APPLICATION_NOT_WITHDRAWN` and closes nothing. If origination is unreadable it returns 502.
- **Close.** It closes the open `DEC:<id>` approval row WITHDRAWN through helix-common
  `TaskClient.closeMirrorAfterCommit`: as `system.decision-service`, `onBehalfOf` = origination's
  `statusAttributedTo`, `domainAct=APPLICATION_WITHDRAWN`. The **decision row is unchanged**.
- **Audit.** It stamps `audit.engine("APPROVAL_MIRROR_WITHDRAWN", "CreditDecision", id, {onBehalfOf, basis: ORIGINATION_REREAD})`.
- **Repeats.** It is idempotent: a second call is `ALREADY_CLOSED`.

There is no decision migration. Reconcile for decision rows is not added; both reconciles pull from decision-service.

---

## 5. Engine wiring per domain act (workflow-service)

### 5.1 `LifecycleRole` (closed enum, workflow-service)

The enum lists these roles: INTAKE, KYC_CDD, SPREADING, SPREAD_CONFIRM, RATING, CAPITAL_PROJECTION, PRICING, CREDIT_PROPOSAL, APPROVAL,
DOCUMENTATION, LIMIT_SETUP_BOOKING, MONITORING, **ECL_PROVISIONING, RAROC_TRACKING** (correction 2, from
`RulePackSeeder.java:639-655`). The last three of these are **never evidence-closed** (ongoing stages).

How a stage gets its role:
- **At `materialise`** (`WorkflowEngine.java:161`), the role is the pack stage's declared `lifecycleRole` if it is in the vocabulary.
  Failing that, it is the stage key, if that is in the vocabulary. Failing that, it is null: the stage is not evidence-driven and is human-advanced as today.
- **For `fallback_workflow`,** `DefinitionClient.fallback` declares `CAD` → DOCUMENTATION and `BOOKING` →
  LIMIT_SETUP_BOOKING.
- **For existing rows,** the V1.20 migration backfills them (§8). No pack is re-seeded.

### 5.2 `POST /api/workflow/instances/{ref}/evidence {act, evidenceRef}` (new `api/EvidenceController`, `service/EvidenceService`)

- **Kind gate.** The caller must be `PrincipalKind SERVICE` **and** the act's owner:
  - `system.decision-service` for CREDIT_DECISION_ROUTED, CREDIT_DECISION_DECIDED, CAD_COMPLETED and CAD_LIMIT_RELEASED;
  - `system.origination-service` for APPLICATION_WITHDRAWN.

  Otherwise 403. The body never supplies an `attributedTo`, an outcome or a time; any such key is ignored and echoed in `ignoredFields`.
- **Re-fetch first, outside any transaction.** An upstream failure is 502 with nothing changed. A ref that does not resolve
  to that act **on this application** is 409 `EVIDENCE_NOT_FOUND`, with nothing closed. That covers:
  - a decision id that is not in this deal's history;
  - another deal's CAD case;
  - a case that is not COMPLETED.
- **Refusal trail.** Every 403/409 stamps `audit.engine("WORKFLOW_EVIDENCE_REFUSED")` in its own short transaction.
- **Apply in one short `TransactionTemplate`.** This is the auto-movement sweep's pattern, and the instance is re-read inside it.
- **Missing instance.** The service reads origination's application (jurisdiction, segment) and calls `materialise` as SYSTEM, as
  `ensureInstance` already does.
- **Terminal instance.** A COMPLETED, WITHDRAWN or DECLINED instance gives 409 `INSTANCE_TERMINAL`, unless the call is the idempotent re-delivery of
  the act that ended it.
- **Role absent from the pack** (graft 7): **200 `NO_STAGE_FOR_ROLE`**, with nothing written and the outcome reported. Examples:
  - CAD_COMPLETED / CAD_LIMIT_RELEASED on an SME deal (the SME pack has no DOCUMENTATION);
  - any act whose role the instance's pack lacks.
- **Kill switch.** `helix.workflow.evidence.enabled=false` gives 409 `EVIDENCE_DISABLED`, which the notifier reports.

### 5.3 Per act

`completedBy` is always the recording caller, with `completedByType=SYSTEM`. `attributedTo` and `attributedToKind`
live in their own columns and are **never** copied into `completedBy`. `completedAt` is the act's `occurredAt`, and
`evidenced_at` is when it was recorded.

| Act | Re-fetched from the owner | Stage closed (basis EVIDENCED) | attributedTo | Cursor / rows |
|---|---|---|---|---|
| CREDIT_DECISION_ROUTED | decision `/api/decisions/{ref}/history`: the row exists for this ref (`createdAt` = occurredAt) | none directly. Catch-up (§5.4) runs for every stage before APPROVAL. | `routedBy`, on the transition | Enter APPROVAL (`enteredAt` = occurredAt). An APPROVAL that is already COMPLETE under a **different** decision's evidence is a re-route of a single-signatory deal: it is sent back to APPROVAL as SYSTEM (the engine's re-do vocabulary, as `convene` uses) and re-entered. An IN_PROGRESS APPROVAL (a convened committee) is left alone. |
| CREDIT_DECISION_DECIDED APPROVE / CONDITIONAL_APPROVE | the history row is DECIDED with that outcome (`decidedAt`) | APPROVAL, unless the committee gate's HUMAN votes already closed it (left untouched; `e2e_decisioning` asserts `completedByType HUMAN`) | `decidedBy`, which must resolve HUMAN | DOCUMENTATION entered, with a fresh SLA and its entry row |
| …DECLINE | as above | APPROVAL, evidenceKind `CREDIT_DECISION_DECLINED` | `decidedBy` | instance → **DECLINED** (terminal; fits `varchar(20)`); open STAGE_* rows closed WITHDRAWN |
| …REFER | as above | none | `decidedBy` (on the transition) | Send back as SYSTEM to the rework stage: CREDIT_PROPOSAL if present, else the ordinal before APPROVAL (PRICING in SME). APPROVAL is re-armed. Idempotent with the committee gate's own `sendBackToGate`. |
| CAD_COMPLETED | decision `GET /api/cad/cases?applicationRef=`: that case is COMPLETED or LIMIT_RELEASED | DOCUMENTATION | the actor and timestamp of that case's `CAD_COMPLETED` line on decision `GET /api/audit/subject` (the case records no completer; the queue reconcile already reads it this way) | LIMIT_SETUP_BOOKING entered |
| CAD_LIMIT_RELEASED | the case is LIMIT_RELEASED | LIMIT_SETUP_BOOKING | the actor and time of `CAD_LIMIT_RELEASE` | MONITORING entered (no SLA, §5.7) |
| APPLICATION_WITHDRAWN | origination `GET /api/applications/{ref}`: status WITHDRAWN | none | `statusAttributedTo` (the new column) | instance → WITHDRAWN (the engine's own withdraw transition, SYSTEM-evidenced, no stage completed); open STAGE_* rows closed WITHDRAWN. `DEC:` rows are decision-service's own rows (§4.3), never closed here. |

### 5.4 Catch-up fetchers (graft 6) and the closable set

Catch-up runs for each stage before the act's stage, in pack order, that is still PENDING or IN_PROGRESS. It pulls that
role's evidence, one read per role:

| Role | Read (owner) | attributedTo / occurredAt | Closable when |
|---|---|---|---|
| INTAKE | origination `/api/applications/{ref}/spread/versions` (extend `SpreadMakerClient`): the **earliest** version | `createdBy` / `createdAt` | always on MID_CORP and SME (autonomy A, ungated); a HUMAN `createdBy` is required on `fallback_workflow` (humanGate) |
| KYC_CDD | origination app gives `counterpartyId`; counterparty `GET /api/counterparties/{id}`: `kycStatus == VERIFIED` (new `CounterpartyEvidenceClient`) | `verifiedBy` / `verifiedAt` (the engine resolves the kind) | `verifiedBy` resolves HUMAN (humanGate) |
| SPREADING | the latest spread version | `createdBy` / `createdAt` | ungated |
| SPREAD_CONFIRM | the latest version, confirmed | `confirmedBy` / `confirmedAt` | HUMAN **and** confirmer ≠ maker (the `requireRoutedOwnerIsNotMaker` rule, re-checked on the evidence) |
| RATING | risk `GET /api/risk/{ref}`: `rating.confirmed` (new `RiskEvidenceClient`) | `rating.confirmedBy` / `confirmedAt` | HUMAN (autonomy D, humanGate) |
| CAPITAL_PROJECTION | the same risk read: `capital` non-null | none (`attributedToKind SYSTEM`, the engine's own computation) / `capital.createdAt` | always (autonomy "—", ungated: SYSTEM may close it) |
| PRICING (D-L2 (d), 2026-12-03) | the same risk read: `pricing.acceptedBy` set on the **current** pricing row (`POST /api/risk/{ref}/pricing/accept`), evidence `PRICING_ACCEPTED` / `pricing:<id>` | `pricing.acceptedBy` / `acceptedAt` | HUMAN (closed only on a person's act, whatever the gate flags declare). A re-price is a new, unaccepted row: no evidence until it is accepted |
| CREDIT_PROPOSAL (D-L2 (d), 2026-12-03) | decision `GET /api/decisions/{ref}/credit-proposal` (the **latest** version, `DecisionEvidenceClient.creditProposal`): `signedOffBy` set (`POST /api/decisions/{ref}/credit-proposal/sign-off`), evidence `CREDIT_PROPOSAL_SIGNED_OFF` / `proposal:<ref>:v<n>` | `signedOffBy` / `signedOffAt` | HUMAN **and** signer ≠ the version's `generatedBy` (the owner's SoD, re-checked on the evidence). A re-generate is a new, unsigned version |
| MONITORING, ECL_PROVISIONING, RAROC_TRACKING | never evidence-closed | — | — |

The steps, in order:

1. **Staleness** (graft 5). Evidence whose `occurredAt` predates the stage's **current arming**
   (`enteredAt` of a re-entered stage, or the new `rearmed_at` stamped by `sendBack` on downstream stages) is
   `STALE_EVIDENCE`. It does not close the stage; a new act does. A stage that was never re-armed has no staleness
   bound, so a counterparty KYC verified before the deal existed still closes KYC_CDD.
2. **Close** the closable set in ordinal order (COMPLETE/EVIDENCED). Each closed stage's `slaBreached` is judged at
   the act's `occurredAt` against its `slaDueAt`, never at "now".
3. **Gaps** are evidence that is absent, stale or not attributable. They follow `helix.workflow.evidence.catch-up`
   (`${HELIX_WORKFLOW_EVIDENCE_CATCH_UP:OFF}`):
   - **`OFF` (property default):** the gap stays open. The cursor waits at the **first gap**, and that stage is entered with
     `slaDueAt = null` and `sla_basis = GAP_BEHIND_ACT`, so it has no clock and raises no false breach. The instance reports
     `followsEvidence=false, gapStageKey`. Stages after the gap that are evidenced still close.
   - **`NOT_RECORDED` (run-all.sh only; D-L2 was decided as (d), which this mode does not implement):** the gap is retired `SKIPPED` with basis `NOT_RECORDED`
     ("passed without a recorded act"), on behalf of the act's attributed human, and the cursor moves to the act's stage.
     This claims that **no completion was recorded**. It never claims that the gate's check happened or was waived, and it is written only
     behind a re-fetched, later, human-attributed act.
4. **BLOCKED** stops catch-up in both modes (409 `STAGE_BLOCKED`). A human hold is never overridden.
5. **Only the resulting cursor stage is entered**, so `fireStageEntryHook` runs once. A stage closed in the same
   catch-up never mints a throwaway row.

**What OFF means on the compose stack (correction 4).** Before D-L2 was decided, PRICING (autonomy D) had no recorded
human act, so with `OFF` no MID_CORP or SME deal reached `followsEvidence`. Since D-L2 (d) (2026-12-03) PRICING and
CREDIT_PROPOSAL have explicit human acts (the price of record accepted, the proposal signed off), so a deal whose KYC is
verified, spread and rating confirmed, price accepted and proposal signed off follows the evidence under `OFF` too, and
shows its owner card and stage SLA. A deal where any of those acts is missing still waits at its first gap
(`GAP_BEHIND_ACT`): typically an unverified KYC (KYC_CDD is unchanged by the decision), an unaccepted price or an
unsigned proposal. Evidenced stages still close and their rows still close, so the STALE problem is fixed regardless.
`docker-compose.yml` keeps the shipped `OFF`; run-all.sh keeps `NOT_RECORDED` (test stack only), which still retires
those remaining gaps for the suites whose deals record neither act.

### 5.5 Engine-owned stage rows close on every close path (graft 4)

Whenever the engine closes or skips a stage by **any** path, it closes that stage's own open
`STAGE_<key>` entry rows for the instance **in the same transaction**, through `WorkItemService` (same DB).

- **Paths covered:** `advance` (target and carry), `record`, gate completion, join retire, the auto-movement sweep, evidence, NOT_RECORDED, decline and withdraw.
- **Row status:** COMPLETED for COMPLETE, and WITHDRAWN for SKIPPED or for an instance that has ended.
- **Row fields:** `completedBy=system.workflow-service`, plus `onBehalfOf` (the human who acted, or the attributed human).
- **Payload:** `completionPath=ENGINE_STAGE_CLOSED`, `domainAct`, `stageCompletionBasis`.

`mirrorClose(...stagesThrough...)` is unchanged and idempotent with this: whichever runs second sees
`ALREADY_CLOSED`. The STALE fold becomes a legacy-only backstop.

### 5.6 Completion basis on every path (additive)

New closes stamp `completion_basis`:

| Value | Written by |
|---|---|
| `MANUAL` | `advance` / `record` by a human |
| `GATE` | committee quorum |
| `CARRIED` | a carry-skip |
| `JOIN` | a join retire |
| `SWEEP` | auto-movement |
| `EVIDENCED` / `NOT_RECORDED` | the evidence path |

Legacy rows stay NULL, which means unknown. `WorkflowTransition.kind` gains `EVIDENCED` and `NOT_RECORDED` (both fit `varchar(20)`).

### 5.7 SLA rules

- **No SLA.** `slaHours <= 0` gives `slaDueAt = null` and `sla_basis = NO_SLA`, never "due now". Seeded MONITORING,
  ECL_PROVISIONING and RAROC_TRACKING are 0, so the first MONITORING entry would otherwise breach on arrival.
- **Evidence-driven entry.** `enteredAt` = the act's `occurredAt`, and `slaDueAt = enteredAt + slaHours`.
- **Sweep.** The SLA sweep already skips a null `slaDueAt`: `findBySlaDueAtBeforeAndStatusIn` (`:1519`) cannot match NULL. U2 keeps it that way.

### 5.8 Guard contract clause 5 (WorkflowEngine javadoc; clauses 1-4 unchanged)

- An evidence closure is the only way a non-HUMAN principal completes a humanGate or autonomy=D stage.
- It is admitted only when all of the following hold:
  - the engine itself re-fetched the act from its owner;
  - the engine-resolved `attributedToKind` is HUMAN;
  - for SPREAD_CONFIRM, confirmer ≠ maker;
  - an open approval gate on the stage is closed by the gate, never by evidence.
- Otherwise the stage is left open as `EVIDENCE_NOT_ATTRIBUTABLE`, and §5.4 decides it.
- `advance` and `record` keep D8's WORKFLOW_ADVANCE gate and the routed-owner door unchanged.

### 5.9 Idempotency

- A COMPLETE or SKIPPED stage is never rewritten.
- The same act and ref again returns `ALREADY_EVIDENCED`, with no write and no audit.
- Re-entering APPROVAL is keyed on the closing decision's `evidence_ref`.
- Entry rows keep their entry-stamp dedupe key (`WorkflowEngine.java:1997`).
- `sendBack` clears the evidence columns of every re-armed stage and stamps `rearmed_at`.
- Stamps:
  - `audit.engine("WORKFLOW_STAGE_EVIDENCED")` and `audit.engine("WORKFLOW_STAGE_NOT_RECORDED")`, each with
    `{attributedTo, attributedToKind, evidenceKind, evidenceRef, occurredAt, recordedBy}`;
  - `WORKFLOW_EVIDENCE_STALE` for stale evidence.
- There is never an `audit.human` for an evidence close.

### 5.10 Reconcile: `POST /api/workflow/evidence/reconcile[?ref=]`

- **Who:** a named X-Actor (`requestedBy`). The role question is an owner question.
- **No evidence accepted:** an `evidenceRef` or `act` in the query or body is **400 `RECONCILE_DERIVES_EVIDENCE`**, and
  closes nothing.
- **What it derives:** for each ACTIVE instance (or `ref`), the acts come from their owners alone: decision history, then the deal's CAD cases,
  then the application status. They are applied in lifecycle order through §5.3/§5.4, with staleness honoured.
- **Legacy rows:** it closes legacy open `STAGE_<key>` rows whose stage is COMPLETE or SKIPPED, or whose instance has ended
  (`ENGINE_STAGE_CLOSED`, `stageCompletionBasis=LEGACY_RECONCILE`).
- **Report:** `audit.engine("WORKFLOW_EVIDENCE_RECONCILED")` with `{examined, stagesEvidenced, stagesNotRecorded, stale,
  rowsClosed, failures}`.
- **Repeat runs:** a second run is 0.

This is how existing installs, and every `LIFECYCLE_SYNC_FAILED`, are healed.

### 5.11 The instance view: `tracking` and the owner verdict (graft 3, placed in the owning service)

`view()` (`WorkflowEngine.java:1461`) gains a `tracking` key, which the engine computes and readers only quote:

```
tracking: {
  followsEvidence,          // ≥ 1 act received AND no stage before the cursor PENDING/IN_PROGRESS
  gapStageKey, gapReason,   // when not following
  lastEvidenceAct, lastEvidenceAt, catchUpMode,
  stageSla: {stageKey, lifecycleRole, enteredAt, slaHours, slaDueAt, slaBreached, slaBasis: DECLARED|NO_SLA|GAP_BEHIND_ACT},
  owner:   {basis, assignee, queueKey, taskRef, taskType, subjectType, stageKey, lifecycleRole, gate?, reason}
}
```

The owner verdict rules, in order (graft 3). Each row in the table carries its own basis:

| Condition | Owner basis |
|---|---|
| not `followsEvidence` | `NOT_TRACKED`, with `gapReason` ("the tracker waits at PRICING: no completion is recorded for it, while the deal's latest act is CREDIT_DECISION_ROUTED"); no owner is chosen |
| instance has ended | `CLOSED` (its status) |
| (1) live approval gate on the cursor | `LIVE_GATE`: the open `DEC:` row (`CREDIT_DECISION_APPROVAL`, subject CreditDecision): assignee, else `approval.queue`; plus `gate {mode, quorum, votesCast}` |
| (2) open domain mirror row for the cursor role | `DOMAIN_ROW`: APPROVAL → `CREDIT_DECISION_APPROVAL`; DOCUMENTATION → `CAD_DOCUMENTATION` |
| (3) open `STAGE_<cursor>` row | `STAGE_ROW`: its assignee, else its queue |
| (4) cursor stage's `queueKey` | `STAGE_QUEUE` ("cad.queue, no item open yet") |
| (5) nothing applies | `NONE`: "stage <key> declares no queueKey and no open item names an owner" |

**Why this lives in workflow-service, not `CaseViewService`.** The judge's graft named `CaseViewService`. It is placed
in workflow-service because every input lives there: the instance, the stages, the gates, and all work items, `DEC:` and `CAD:`
included. The case view stays a pure quote, as its contract requires ("derives nothing"). The rule still
runs server-side, once, and the frontend only quotes it.

---

## 6. Case view and UI effects

### 6.1 Case view (`CaseViewService`): two new sections, one source each (correction 7)

- **`lifecycle`**
  - Source: origination `GET /api/applications/{ref}/lifecycle`, quoted verbatim.
  - Failure: an unknown ref is origination's 404, giving NOT_STATED, like every other origination section.
  - Suite: it is added to `e2e_case_view` `ORIGINATION_SECTIONS`.
- **`tracker`**
  - Source: workflow `GET /api/workflow/instances/{ref}`.
  - It quotes `instance.{status, currentStageKey, definitionCode, definitionVersion}`, `tracking.*`, and `stages[]` with
    `{stageKey, lifecycleRole, status, completionBasis, completedBy, completedByType, attributedTo, attributedToKind,
    evidenceKind, evidenceRef, enteredAt, slaDueAt, slaBreached, slaBasis}`.
  - Failure: a workflow 404 is **NONE** ("No workflow instance for <ref>"); any other failure is NOT_STATED with the reason.
  - Suite: on the unknown-ref probe (`e2e_case_view:972`), `notStatedSections` stays exactly the origination sections.
- **Placement:** both are appended at the end of the `all` map, so the order is stable.

### 6.2 Frontend

- **Case header owner card** (`case-header.ts`):
  - The card quotes `tracker.facts.tracking.owner` with its basis, as in "Owner: credit.officer · from the open approval item (DEC:41)".
  - When the basis is `NOT_TRACKED` (or the section is NONE / NOT_STATED), today's domain-item display stays, **unchanged code**, labelled
    "from an open queue item". Its "not tracked" reason is re-worded from the verdict's `gapReason`, so no "(P0-1b)" copy remains.
  - An engine item is never the owner unless the server says the tracker follows evidence.
- **Stage SLA** (`case-frame.tsx`):
  - When `followsEvidence`, it shows `tracking.stageSla`: due date and breach, or "no SLA declared" for `NO_SLA`.
  - Otherwise it shows `NOT STATED` with the reason.
  - The instance-level `slaBreached` roll-up stays hidden, because it is sticky history (the "91 of 94").
- **Tracker strip** (`DealWorkspace.tsx:497`):
  - It is re-shown only when `followsEvidence`.
  - Each stage is labelled EVIDENCED · attributed to X / NOT_RECORDED / MANUAL / GATE / gap.
  - DECLINED is shown in bad tone and never as ✓.
- **My Workspace** (`pages/work-items.ts`, `pages/RoleDashboard.tsx`):
  - `engineStale` and the fold stay as the legacy backstop, with the copy rewritten ("tracker rows close when their stage closes").
  - `DEAL_STATUS_TO_CASE` gains `RETURNED: "evidence"`.
  - Note: a single-signatory routed deal now carries a STAGE_APPROVAL row beside its DEC row, as committee deals already do. The engine row
    stays in its fold.
- **Status tones and types:**
  - `statusTone` (`ui.tsx`, statusTone only) gains RETURNED (warn), NOT_RECORDED (warn), EVIDENCED (ok), DECLINED (bad) and GAP_BEHIND_ACT
    (warn).
  - `case-view-facts.ts` and `api.ts` carry the two section types.
  - `origination.status` is renamed `withdraw`.
- **Copy needles:**
  - `scripts/e2e_frontend_labels.py` `:277` and `:1305-1314`, and `scripts/case_nav_needles/mywork.json:14`, are re-pinned to the new rule.
  - The `SLA BREACHED` ban on DealWorkspace stays.

---

## 7. The PATCH posture and the suites

### 7.1 Census (correction 1, verified by grep)

There are **15 call lines and 17 invocations across 14 files.** `e2e_cp_lifecycle` has one `set_status` at `:203`, called at `:405`, `:407` and `:427`. Ten of the 155 registered suites
make the call.

| Class | Sites | Effect |
|---|---|---|
| (a) PATCH APPROVED right after a real APPROVE | Suites: `e2e_smoke:495`, `e2e_ai_off:224`, `e2e_exports_extended:205`, `e2e_rating_reports:207`, `e2e_reporting:218`.<br>Drivers: `seed_demo_data:497`, `demo_one_obligor:275`, `docs/demo-case/run_case.py:317`, `frontend/e2e/contract_fixtures.mjs:107` | Same status, so a 200 no-op in **both** modes. `rating_reports` / `reporting` tolerate a failed decide and use `call` without `must`, so ADMIN types APPROVED there as today, or answers 409 over a CONDITIONAL, which is tolerated. **The four drivers are deleted** (they must not type a status; in the CONDITIONAL case the ADMIN rule would refuse them). The suite lines stay as no-ops, and their deletion is P0-1e. |
| (b) fixtures with no decision | `e2e_deal_edit:233` (APPROVED as `system`)<br>`e2e_cp_lifecycle:203` (×3)<br>`e2e_spread_versions:347` (PENDING_APPROVAL), `:359` (PRICING)<br>`e2e_case_view:1524` (private origination, dead decision URL)<br>`e2e_collateral_marketdata:463` (WITHDRAWN on a rated, un-routed deal) | **Retired (P0-2c):** each now reaches its status through the real acts (route / decide as the route's authority) or WITHDRAWN by a holder of `application-withdraw`, and `run-all.sh` no longer exports `ADMIN`. Only the `e2e_case_view` L private boot (and coherence's private M boots) set it themselves. |

`frontend/src/api.ts:499-500` `origination.status` has no caller and is renamed `withdraw`.

### 7.2 What keeps the suites working

- `run-all.sh` exports `HELIX_ORIGINATION_STATUS_PATCH_MODE=ADMIN` and `HELIX_WORKFLOW_EVIDENCE_CATCH_UP=NOT_RECORDED`
  next to the two existing test-only hooks (`run-all.sh:12-17`), with the same comment pattern.
- `docker-compose.yml` and `setup-local.ps1` take the defaults (`WITHDRAW_ONLY`, `OFF`). compose gains the workflow
  `DECISION_SERVICE_URL`, `RISK_SERVICE_URL` and `COUNTERPARTY_SERVICE_URL`.
- **Only the assertions that pin the defect, or the new close paths, change:**
  1. **`e2e_deal_edit`**
     - §5a precondition `:370-374` becomes `PENDING_APPROVAL` with `statusBasis LIFECYCLE`;
     - update the `run_regression` description ("while the status never moves");
     - the 20 lock checks are unchanged (§3.5).
  2. **`e2e_queue_truth`** (§3 non-vacuity `:385-390`, the stage-row closes `:419-421`, and `:472`):
     - STAGE_INTAKE is closed at ROUTE (`ENGINE_STAGE_CLOSED`, on behalf of the router);
     - STAGE_APPROVAL / STAGE_DOCUMENTATION are accepted closed by either path (`ENGINE_STAGE_CLOSED` or `SYSTEM_MIRROR`), with
       `onBehalfOf` = the closing member or checker. This is done by widening `mirror_closed` with an `either_path` variant, about 20 lines;
     - the made-up-identity probe keeps its open STAGE_APPROVAL row.
  3. **`e2e_case_view`**
     - add `lifecycle` and `tracker` to `SECTIONS`, and `lifecycle` to `ORIGINATION_SECTIONS`;
     - E's expected `notStatedSections` becomes `["limits", "workItems", "tracker"]` (workflow is dead there);
     - the L private boot env gets `HELIX_ORIGINATION_STATUS_PATCH_MODE=ADMIN`;
     - add `compare_all` comparators for the two sections.
  4. **Frontend needles:** `e2e_frontend_labels` and `mywork.json` (U3).
- **No change expected** in `e2e_spread_versions`, `e2e_cp_lifecycle`, `e2e_collateral_marketdata` or `e2e_smoke`.
  This is verified against §3.5 and §7.1, and confirmed by the full regression.

### 7.3 Retiring ADMIN (P0-2c) — DONE (the shared test stack runs `WITHDRAW_ONLY`; the sizing below is kept for the record)

| Change | Size |
|---|---|
| Class (a): delete 5 lines in suites | small |
| `e2e_cp_lifecycle`: a rated, routed, decided fixture | about 40 lines |
| `e2e_spread_versions`: PENDING from its §12 route; PRICING becomes an INTAKE fixture | about 12 lines |
| `e2e_deal_edit:233`: its own §5 route and decide | about 10 lines |
| `e2e_collateral_marketdata`: a role-holding actor | 1 line |
| `e2e_case_view` L: keeps ADMIN in its **private** boot only. A status lock without decision-service has no real flow, and the fence permits it there under `security.mode=none`. | none |

Total: about 70 lines in 5 files, about 1 dev-day.

---

## 8. Migrations (nullable ADD COLUMN; derived backfill only)

Floors were checked with `ls` at `99cc05d`:

| Service | Floor |
|---|---|
| origination | V106 |
| workflow | V1.10 |
| decision | V99.7.47 |

| Service | New | Contents |
|---|---|---|
| origination | **`V106.5__application_status_basis.sql`** (above V106; below the ledger's V106.10 for 3a, so nothing is burned) | `loan_applications` ADD `status_basis varchar(20)`, `status_decision_id bigint`, `status_changed_at timestamp`, `status_attributed_to varchar(80)`. No backfill: legacy rows stay NULL, and reconcile stamps them from evidence. |
| workflow | **`V1.20__lifecycle_evidence.sql`** (the ledger's P0-1b slot; V1.30 stays for 4B) | `workflow_stage_states` ADD `lifecycle_role varchar(40)`, `completion_basis varchar(20)`, `attributed_to varchar(80)`, `attributed_to_kind varchar(10)`, `evidence_kind varchar(40)`, `evidence_ref varchar(120)`, `evidenced_at timestamp`, `rearmed_at timestamp`, `sla_basis varchar(20)`.<br>`workflow_instances` ADD `last_evidence_act varchar(40)`, `last_evidence_at timestamp`.<br>**Backfill:** `UPDATE workflow_stage_states SET lifecycle_role = stage_key WHERE stage_key IN (<the 14 vocabulary keys>)`, plus `'DOCUMENTATION'` for `stage_key='CAD'` and `'LIMIT_SETUP_BOOKING'` for `'BOOKING'`, each only `WHERE instance_id IN (SELECT id FROM workflow_instances WHERE definition_code='fallback_workflow')`. `completion_basis` stays NULL (unknown, which is honest). No index changes. |
| decision, config, risk, limit, portfolio, counterparty | none | — |

**Harness `scripts/e2e_lifecycle_migration.py`** (standalone, modelled on `e2e_cpt_backfill_migration.py` /
`e2e_flyway_migration.py`; it is run as part of the gate). For each of workflow and origination:

1. Boot a private service on `_free_port()` with `--spring.flyway.target=1.10` / `106` over an empty scratch dir, then stop it.
2. **Populate with sqlite3:**
   - workflow: seeded-pack and `fallback_workflow` instances, with CAD/BOOKING keys, a non-vocabulary key, and BLOCKED, COMPLETE and
     open stages, plus open STAGE_* work items;
   - origination: applications in every status.
3. Boot without a target.
4. Assert:
   - every pre-existing column of every row is byte-identical, with ids preserved;
   - the backfill is exactly the derived set (CAD/BOOKING mapped only on fallback instances; unknown keys stay NULL);
   - the new columns are otherwise NULL;
   - `/api/schema/health` is OK;
   - an evidence post and a lifecycle post (the latter against an in-harness stub decision-service) both work on a migrated row;
   - origination reconcile moves a legacy PRICING row with a stub PENDING history to PENDING_APPROVAL/LIFECYCLE, and a second run moves 0.

A fresh-stack regression cannot see this failure class.

---

## 9. Flags (reversibility)

| Property (env placeholder) | Default | Test stack (`run-all.sh`) / compose | Other value means | Decided by |
|---|---|---|---|---|
| `helix.origination.status-patch.mode` (`HELIX_ORIGINATION_STATUS_PATCH_MODE`) | `WITHDRAW_ONLY` | run-all: `ADMIN`; compose: default | `ADMIN`: today's typed write over any non-`LIFECYCLE` basis (never out of WITHDRAWN). It refuses to start unless `helix.security.mode=none`. | P0-1a "Narrow the PATCH to WITHDRAWN" (adopted). One-line reversal: default `ADMIN`. |
| `helix.origination.lifecycle.callers` | `system.decision-service` | — | who may post lifecycle events | code contract |
| `helix.decision.lifecycle-sync.enabled` | `true` | `true` | `false`: today's never-moving status and engine, and no WITHDRAWN guard on route/decide | P0-1a (adopted) |
| `helix.workflow.evidence.enabled` | `true` | `true` | `false`: 409 `EVIDENCE_DISABLED`, giving today's engine | P0-1b (adopted) |
| `helix.workflow.evidence.catch-up` (`HELIX_WORKFLOW_EVIDENCE_CATCH_UP`) | `OFF` | run-all: `NOT_RECORDED`; **compose: `OFF`** | `NOT_RECORDED`: a labelled SYSTEM retirement of unevidenced gated stages behind a later human act | D-L2 decided 2026-12-03 as (d): PRICING / CREDIT_PROPOSAL gained their acts; the flag now decides only the gaps that remain (KYC, an unaccepted price, an unsigned proposal) |
| `helix.gateway.refuse-service-principals` | not built (documented) | — | the gateway refuses external `system.*` / `engine.*` X-Actor | owner call at P0-2c |
| `helix.workflow.evidence.exclusive` | not built | — | advance only where no evidence source exists | future (after `e2e_workflow` moves) |

---

## 10. Tests

### 10.1 New suite `scripts/e2e_lifecycle_coherence.py`

It is registered in `run_regression.py` **before** `e2e_lifecycle_rekyc`, which must stay last (155 → 156).

| § | Asserts |
|---|---|
| A route (MID_CORP, KYC VERIFIED) | **Origination:** PENDING_APPROVAL, `statusBasis LIFECYCLE`, `statusDecisionId` = the routed id. `APPLICATION_STATUS_DERIVED` is stamped SYSTEM with `recordedBy system.decision-service` and `attributedTo = routedBy`. The `X-Helix-Lifecycle` header is present.<br>**Engine evidence:** INTAKE, KYC_CDD, SPREADING, SPREAD_CONFIRM, RATING and CAPITAL_PROJECTION are COMPLETE/EVIDENCED, attributed to **the actors the owners record**: spread `createdBy`, counterparty `verifiedBy`, `confirmedBy`, rating `confirmedBy`, and SYSTEM for capital. PRICING and CREDIT_PROPOSAL are SKIPPED/NOT_RECORDED.<br>**Engine cursor:** APPROVAL IN_PROGRESS with `slaDueAt = enteredAt + 72h/48h` and `slaBasis DECLARED`.<br>**No stage reads COMPLETE with `completedByType HUMAN` unless a human wrote it.**<br>**Rows and owner:** the STAGE_INTAKE row is COMPLETED `ENGINE_STAGE_CLOSED`. `tracking.followsEvidence` is true, and `owner.basis` is `DOMAIN_ROW` naming the `DEC:` row. |
| B lock texts | The routed deal's `/locks` reads basis `DECISION` and names `credit decision #id`. A spread write is 409 with today's exact text. A facility add is 409 `STRUCTURE_LOCKED … credit decision #id (`. |
| **C forged lifecycle (Correction, literal)** | On the routed, pending deal, the Correction's literal body `{"event":"DECIDED","outcome":"APPROVE"}` with **no decisionId**:<br>- as `rm.user`: **403**, naming `application-lifecycle`;<br>- as `system.risk-service`: **403**;<br>- as `system.decision-service`: **409 `LIFECYCLE_EVENT_MISMATCH`**, whose message names the decision of record #id (PENDING_APPROVAL) and the derived event **ROUTED**.<br>Then, also 409: `decisionId=<the pending id>` (the row is not DECIDED), a fabricated id, another deal's DECIDED APPROVE id, and `"abc"`.<br>After every attempt: the status is **still PENDING_APPROVAL**, the basis and decision id are unchanged, no new `APPLICATION_STATUS_DERIVED` line exists, there is one `APPLICATION_LIFECYCLE_REFUSED` line per attempt, and the rating and pricing JSON are byte-identical.<br>`{"event":"ROUTED","decisionId":<id>,"outcome":"APPROVE","status":"APPROVED"}` as decision-service is 200 `NO_CHANGE` with `ignoredFields ⊇ [outcome, status]`. |
| D decide APPROVE (officer ≠ router) | **Status:** APPROVED.<br>**Engine:** APPROVAL is EVIDENCED with `attributedTo` the decider (HUMAN), `completedBy system.decision-service` and `completedByType SYSTEM`. The cursor is DOCUMENTATION with a fresh 48 h SLA and a STAGE_DOCUMENTATION row. The owner is `STAGE_ROW`; after the CAD case opens it becomes `DOMAIN_ROW` (`CAD:`).<br>**Body outcome ignored:** `{event: DECIDED, outcome: DECLINE, decisionId}` is 200 `NO_CHANGE`, the status stays APPROVED, and `ignoredFields ∋ outcome`. |
| **E forged and fabricated evidence (Correction)** | **Evidence endpoint:**<br>- `CAD_COMPLETED cad:999999` as decision-service: **409 `EVIDENCE_NOT_FOUND`**;<br>- another deal's CAD case: 409;<br>- as a human: 403;<br>- an `attributedTo` in the body is ignored.<br>**Reconcile:** `POST /workflow/api/workflow/evidence/reconcile?ref=…` with `evidenceRef=decision:999999999` is **400**. **Every stage row and every STAGE_* work item is byte-identical before and after**, and no `WORKFLOW_STAGE_EVIDENCED` line is added. Reconcile *without* an evidenceRef on an un-routed deal closes nothing either. |
| F CAD → limits; SME | CAD complete gives DOCUMENTATION EVIDENCED, attributed to the checker on decision's `CAD_COMPLETED` line. Limit release gives LIMIT_SETUP_BOOKING EVIDENCED. The cursor is MONITORING with `slaDueAt` null, `slaBasis NO_SLA`, `slaBreached` false, and owner `NONE`. **An SME deal's `CAD_COMPLETED` is 200 `NO_STAGE_FOR_ROLE`**, with the stage list unchanged. |
| G REFER rework (Correction #3) | route → REFER gives status RETURNED, and a facility edit is 200. A re-route gives PENDING_APPROVAL. APPROVAL is re-armed and re-entered. Grade, PD, LGD and pricing are byte-identical throughout. |
| H DECLINE | The status is DECLINED, the instance is DECLINED, and the deal has no open STAGE_* row. |
| I WITHDRAWN while pending (graft 2) | `rm.user` PATCHes WITHDRAWN on a PENDING deal (rules identical in both modes) and gets 200.<br>**Decision side:** the `DEC:` row is WITHDRAWN (`completedBy system.decision-service`, `onBehalfOf rm.user`, `domainAct APPLICATION_WITHDRAWN`). The decision row is byte-identical. decide is **409 `APPLICATION_WITHDRAWN`**, and so is route.<br>**Engine:** the instance is WITHDRAWN and its STAGE rows are closed.<br>**Forged withdrawn endpoint:** on another PENDING deal, `POST /decision/api/decisions/{ref}/lifecycle/withdrawn` as `system.origination-service` is **409 `APPLICATION_NOT_WITHDRAWN`** (re-read), and its `DEC:` row is still open. As `rm.user` it is 403.<br>WITHDRAWN on a DECIDED APPROVE deal is 409 `DECIDED_CANNOT_WITHDRAW`. |
| J fail-loud | A fresh deal is ADMIN-PATCHed to DISBURSED, then routed. The decision is routed (the authority). The header reads `application=REFUSED(409 ILLEGAL_TRANSITION)`, decision-service stamps `LIFECYCLE_SYNC_FAILED`, and the status is still DISBURSED. |
| K committee | The gate's HUMAN votes close APPROVAL. The DECIDED evidence is `ALREADY` and leaves `completedBy` untouched. STAGE_APPROVAL is closed `ENGINE_STAGE_CLOSED` on behalf of the closing member. |
| L reconcile and staleness (graft 5) | **Origination reconcile:** it reports J as `ILLEGAL_TRANSITION` and a PATCHed APPROVED with no decision as `DRIFT_NO_DECISION`, both unchanged. A second run moves 0.<br>**Workflow staleness:** on the D deal, a WORKFLOW_ADVANCE human sends it back to INTAKE. Workflow reconcile then finds every old act **`STALE_EVIDENCE`**: nothing re-closes, and the cursor stays at the re-entered INTAKE. A second run is 0. |
| M private boots (`_free_port()`) | (1) **Dead decision URL:** origination's lifecycle POST as decision-service is **502**, with the status unchanged.<br>(2) **`WITHDRAW_ONLY` against an in-suite stub decision-service** (an `http.server` thread):<br>- PATCH APPROVED: 409 `STATUS_IS_DERIVED`;<br>- a same-status PATCH: 200 no-op;<br>- WITHDRAWN by a compliance-only actor: 403;<br>- WITHDRAWN while the stub answers PENDING: 200, and the stub records the post-commit `…/lifecycle/withdrawn` call;<br>- WITHDRAWN while the stub answers DECIDED APPROVE: 409;<br>- a stub `decidedBy: system.bot`: lifecycle 409 `DECIDER_NOT_HUMAN`;<br>- a stub PENDING history over a PRICING row: reconcile MOVED, then 0.<br>(3) **The fence:** origination with `ADMIN` plus `HELIX_SECURITY_MODE=oidc` exits non-zero and names the fence.<br>(4) **Workflow with `catch-up=OFF`**, its own data dir and the live upstreams: a ROUTED evidence closes the evidenced stages. The cursor waits at **PRICING** with `slaDueAt` null and `slaBasis GAP_BEHIND_ACT`. Nothing is SKIPPED, `followsEvidence` is false, and the owner is `NOT_TRACKED` naming PRICING. |
| N ADMIN rules (correction 5) | An ADMIN PATCH as `system` is audited `actorType SYSTEM`; as `rm.user` it is HUMAN. An ADMIN PATCH of a different value over a LIFECYCLE status is 409 `STATUS_IS_DERIVED`. |
| O queue truth | For every deal this suite touched, no open STAGE_* row belongs to a COMPLETE or SKIPPED stage, or sorts before its instance's cursor. |
| P safety contract | The authoritative rating, pricing and capital JSON are byte-identical across every lifecycle POST, evidence POST and reconcile in the suite. |

### 10.2 Gates before the round is called verified

1. `mvn -DskipTests clean package` (helix-common is touched), then the CLAUDE.md javap recipe on:
   - `Enums$ApplicationStatus` (RETURNED) in `origination-service.jar`;
   - `WorkflowClient.evidence` in `decision-service.jar` and `origination-service.jar`.
2. A fresh stack (`run-all.sh`), then `e2e_lifecycle_coherence`, then the edited suites (`e2e_deal_edit`, `e2e_queue_truth`,
   `e2e_case_view`), then `e2e_decisioning`, `e2e_workflow`, `e2e_workflow_engine`, `e2e_auto_movement`, `e2e_deal_queue`,
   `e2e_spread_versions`, `e2e_cp_lifecycle`, `e2e_smoke` and `e2e_100_obligors` (watch the route/decide latency).
3. The full `python3 scripts/run_regression.py`.
4. `e2e_lifecycle_migration.py`, `e2e_flyway_migration.py` and `e2e_rebuild_migration.py`.
5. Frontend:
   - `npm run build`;
   - `npm run case:selftest`;
   - `node frontend/scripts/ui-contract-lint.mjs --strict <touched files>`;
   - `ui_contract_sweep.mjs`, `case_nav.mjs`, `case_header.mjs` and `browser_smoke.mjs` against Vite;
   - `python3 scripts/e2e_frontend_labels.py`.

---

## 11. Units (disjoint file ownership; 4 units)

U1 lands first, because U3 compiles against its helix-common. U2 needs only HTTP contracts and builds in parallel with
U1. U3 follows U1. U4 runs on the integrated stack. **No file is owned by two units.** Each `application.yml` belongs to
its own service's unit. `run-all.sh`, `docker-compose.yml` and `run_regression.py` are U4's. `ui.tsx` is U3's.

### U1: helix-common and origination (about 4 dd)

**Owns:**
- **helix-common:** `model/Enums.java` (RETURNED); `rbac/ProtectedAction.java` (`APPLICATION_LIFECYCLE` with an empty role set, `APPLICATION_WITHDRAW` RM/RM_HEAD/CREDIT_OPS); `workflow/WorkflowClient.java` (`evidence(ref, act, evidenceRef, servicePrincipal)` returning `EvidenceOutcome`, which is never swallowed).
- **origination-service:**
  - new: `api/ApplicationLifecycleController.java`, `service/ApplicationLifecycleService.java`, `service/StatusOfRecord.java`, `dto/LifecycleDtos.java`, `config/StatusPatchModeGuard.java`, `db/migration/V106.5__application_status_basis.sql`;
  - changed: `service/OriginationService.java` (basis on create/spread; RETURNED in the editable set; the lock ordering and LIFECYCLE wording of §3.5; `updateStatus` → the modes; the shared history read); `api/OriginationController.java` (PATCH modes, WITHDRAWN emitters after commit, `X-Helix-Lifecycle`); `entity/LoanApplication.java`; `src/main/resources/application.yml` (explicit placeholders, callers).

### U2: workflow-service evidence engine (about 7 dd)

**Owns:**
- new: `service/EvidenceService.java`, `service/LifecycleRole.java`, `service/OwnerVerdict.java`, `api/EvidenceController.java` (evidence + reconcile), `client/DecisionEvidenceClient.java`, `client/RiskEvidenceClient.java`, `client/CounterpartyEvidenceClient.java`, `db/migration/V1.20__lifecycle_evidence.sql`;
- changed:
  - `service/WorkflowEngine.java`: role at materialise; zero-hour SLA; `GAP_BEHIND_ACT`; evidenced, not-recorded and re-entry helpers; completion_basis on every path; stage-row close on every path; `rearmed_at` in `sendBack`; DECLINED; `view().tracking`; javadoc clause 5;
  - `service/WorkItemService.java`: the engine stage-row close helper, `ENGINE_STAGE_CLOSED`;
  - `client/SpreadMakerClient.java`: earliest and latest versions, confirmer;
  - `client/DefinitionClient.java`: fallback roles;
  - `entity/WorkflowStageState.java`, `entity/WorkflowInstance.java`, `entity/WorkflowTransition.java` (if the kind is enumerated);
  - `src/main/resources/application.yml`: decision, risk and counterparty base-urls; flags with explicit placeholders.

### U3: decision-service emitter, case view and frontend (about 5 dd)

**Owns:**
- **decision-service:**
  - new: `service/LifecycleNotifier.java`, `client/ApplicationLifecycleClient.java`, `api/DecisionLifecycleController.java`;
  - changed: `api/DecisionController.java`, `api/CadController.java`, `service/DecisionService.java` (the WITHDRAWN guard in `initiate` / `admit` only), `client/UpstreamClient.java` (a strict application-status read), `service/CaseViewService.java`, `dto/CaseViewDtos.java`, `src/main/resources/application.yml` (the kill switch).
- **frontend:** `src/api.ts`, `src/case-header.ts`, `src/case-frame.tsx`, `src/case-state.ts`, `src/case-view-facts.ts`, `src/pages/work-items.ts`, `src/pages/DealWorkspace.tsx`, `src/pages/RoleDashboard.tsx`, `src/ui.tsx` (`statusTone` only), `scripts/case-rules-selftest.mjs`, `e2e/case_oracle.mjs`, `e2e/case_view_fixture.mjs`, `e2e/case_header.mjs`, `e2e/contract_fixtures.mjs` (delete the PATCH; assert the derived APPROVED).
- **repo scripts:** `scripts/e2e_frontend_labels.py`, `scripts/case_nav_needles/mywork.json`.

### U4: suites, launchers and docs (about 3.5 dd)

**Owns:**
- **new scripts:** `scripts/e2e_lifecycle_coherence.py`, `scripts/e2e_lifecycle_migration.py`.
- **changed scripts and launchers:** `scripts/run_regression.py`, `scripts/run-all.sh`, `docker-compose.yml`, `scripts/e2e_deal_edit.py`, `scripts/e2e_queue_truth.py`, `scripts/e2e_case_view.py`, `scripts/seed_demo_data.py`, `scripts/demo_one_obligor.py`, `docs/demo-case/run_case.py`.
- **docs:**
  - `docs/KNOWN-DEFECTS.md`: close "the unguarded status PATCH (P0-1a)"; amend the `:390` claim to "no non-HUMAN principal closes a gated or autonomy=D stage on its own authority; the only SYSTEM closures are EVIDENCED (re-fetched act, HUMAN attributedTo) and, under catch-up NOT_RECORDED, the labelled retirement"; add a ledger entry;
  - `docs/ALIGNMENT-DECISIONS.md`: D-L2 and the RM-owner withdrawal check as named open items, plus the reconcile-role extension;
  - `docs/REVIEW-ASSESSMENT.md`: status rows for P0-1a and P0-1b;
  - `CLAUDE.md`: one footgun bullet.

**Total: about 19 dev-days (18-20)**, plus the integration gate.

---

## 12. Risks

1. **Latent behaviour goes live once statuses move.** Counterparty `SEGMENT_RECLASS_POLICY` now *blocks*
   reclassification for a routed deal, because PENDING_APPROVAL is in `blockingApplicationStatuses`. Decided deals raise REVIEW
   flags. RETURNED is in no policy list, which the policy treats as a conservative RE_RATE. This was intended by P0-1a, and only the full regression shows it.
2. **There are two commits per act.** A crash or outage between the decision and the sync leaves the status or engine lagging. **Resolved (item 401/402):** both emitters write a transactional OUTBOX row in the act's own transaction; delivery after commit is retried by a sweep until delivered, refused (4xx) or failed past max attempts — a crash no longer loses the sync (`e2e_lifecycle_outbox`).
   It is made loud through the header, `LIFECYCLE_SYNC_FAILED`, origination's `inSync` and both reconciles, but it is not transactional, and cannot be
   without dropping the Correction's re-read.
3. **The callback loops** (decision → origination → decision `/history`; decision → workflow → decision, origination,
   risk and counterparty) are safe only because the notifier runs after commit with no connection held. OSIV is false in every
   service. A future caller from inside a transaction would deadlock the one-connection pool, and the notifier's own guard refuses it.
4. **Decide gains an origination dependency** for the WITHDRAWN guard: 502 when origination is down. The kill switch
   reverts it.
5. **Route and decide latency** grows by two synchronous calls with up to five upstream reads in total. Every emitter is
   bounded (review fix #25): origination lifecycle post connect 3 s / read 10 s; workflow evidence connect 3 s / read 20 s;
   the route / decide WITHDRAWN guard connect 3 s / read 5 s; the withdrawn callback's re-read 1 s / 3 s plus its approval-row
   close 1 s / 3 s (8 s worst case, inside origination's 15 s wait). A timeout is `FAILED(502 ...)` on `X-Helix-Lifecycle`
   plus `LIFECYCLE_SYNC_FAILED`, never a hang and never a rollback; failures are reported, not retried. The two post-commit emitter posts (origination lifecycle, workflow evidence) run CONCURRENTLY, so a decide's worst
   case with every upstream hung is the mirror close plus the larger emitter bound (about 36 s at the defaults), not their sum. `e2e_100_obligors`
   measures the healthy path (59.9 s for the 100-obligor book at the integrated round, unchanged from before it).
6. **New engine close paths (graft 4) change who closes STAGE rows.** That breaks `e2e_queue_truth`'s path asserts, which are rebased in U4.
   Assertion pins elsewhere may exist that grep did not find, and only the full regression proves there are none.
7. **NOT_RECORDED** is a SYSTEM retirement of human-gated stages. It stays confined to the test stack (D-L2 was decided as
   (d), which adds the missing acts rather than adopting (a)). With OFF, the compose stack shows an owner and stage SLA
   only on deals whose pre-APPROVAL acts are all recorded — since D-L2 (d) that includes the price accepted and the
   proposal signed off (§5.4).
8. **Duplicate approval-queue items.** A single-signatory routed deal now carries a STAGE_APPROVAL row beside its DEC row. My Workspace keeps the
   engine row in its fold, and the owner verdict names the DEC row.
9. **Re-routing a sanctioned deal** keeps the status APPROVED, while the engine re-enters APPROVAL. This is honest about the
   standing sanction, but it reads oddly until the amendment path owns post-sanction change.
10. **ADMIN mode is still a typed-status door on the test stack**, over any status not on a `LIFECYCLE` basis (a typed lifecycle-owned status reads `inSync=false` until the next event or reconcile derives it). It is fenced to
    `security.mode=none`, it can never relabel a derived status, and it is audited under the caller's real kind.

---

## 13. Owner questions (policy only)

1. **D-L2: unevidenced stages behind a later human act — DECIDED 2026-12-03: option (d) for PRICING and
   CREDIT_PROPOSAL; KYC_CDD unchanged.** PRICING had no recorded human act; CREDIT_PROPOSAL usually didn't, and KYC_CDD
   doesn't when the counterparty is not VERIFIED. The options were:
   - (a) Retire them `SKIPPED/NOT_RECORDED`. This is a labelled SYSTEM retirement of human-gated / autonomy-D stages, behind a re-fetched human act. It is what the test stack runs.
   - (b) Move the cursor forward and leave them open as listed gaps. This extends the committee gate's existing FORWARD rule, retires nothing, and leaves STAGE rows behind the cursor.
   - (c) Keep OFF, the shipped default. No deal on the compose stack shows an owner or stage SLA.
   - (d) Add an explicit human "pricing accepted" act, as new scope.

   **Built:**
   - **Pricing accepted** (risk-service `POST /api/risk/{ref}/pricing/accept {pricingId?}`). A named HUMAN accepts the
     current `PricingResult` of record. X-Actor is required (400); a SERVICE or AI_AGENT principal is 403; the role gate is
     the new `ProtectedAction.PRICING_ACCEPT` (`pricing-accept`: RM, CREDIT_OFFICER; hard, fail-closed). It is 409 when there is
     no pricing (`NO_PRICING_OF_RECORD`), when the stated `pricingId` was superseded by a re-price (`PRICING_SUPERSEDED`),
     when the row is already accepted (`PRICING_ALREADY_ACCEPTED`), and while any concession on the deal is PENDING_L1 /
     PENDING_L2 (`PRICING_EXCEPTION_PENDING`; a concession records no pricing row, so the guard is per deal). The acceptance
     is on the pricing row (risk V109.18 `accepted_by` / `accepted_at`, a targeted UPDATE that rewrites no figure column);
     a re-price is a new, unaccepted row. `audit.human("PRICING_ACCEPTED")`; `GET /api/risk/{ref}` serves
     `pricing.accepted / acceptedBy / acceptedAt`.
   - **Credit proposal signed off** (decision-service `POST /api/decisions/{ref}/credit-proposal/sign-off {version?}`). A
     named HUMAN signs off the latest version. X-Actor is required; SERVICE / AI_AGENT are 403; the version's generator is
     403 (maker ≠ checker). It is 409 with no proposal (`NO_CREDIT_PROPOSAL`), a superseded `version`
     (`PROPOSAL_SUPERSEDED`), or a version already signed (`PROPOSAL_ALREADY_SIGNED_OFF`). Decision V99.7.52
     (`signed_off_by` / `signed_off_at`, a targeted UPDATE); a re-generate is a new, unsigned version.
     `audit.human("CREDIT_PROPOSAL_SIGNED_OFF")`; the proposal reads serve `signedOff / signedOffBy / signedOffAt`.
   - **Workflow evidence.** Catch-up fetchers (§5.4), not new evidence-endpoint acts: like RATING and SPREAD_CONFIRM, the two
     stages sit before APPROVAL, so the engine re-fetches them behind the next posted act (ROUTED / DECIDED) and the
     reconcile, with the staleness rule unchanged (a sign-off older than a REFER's re-arm of CREDIT_PROPOSAL is
     `STALE_EVIDENCE`; a fresh version signed off closes it). PRICING ← `PRICING_ACCEPTED` (`pricing:<id>`), CREDIT_PROPOSAL ←
     `CREDIT_PROPOSAL_SIGNED_OFF` (`proposal:<ref>:v<n>`), attributedTo the human, completedBy the SYSTEM recorder. One
     risk read still serves RATING, CAPITAL_PROJECTION and PRICING.
   - **Screens.** Pricing Lab: *Accept price of record* (the role / pending-concession reason before the click, the
     accepted state after). Credit Proposal: *Sign off proposal* (blocked for the generator, the signed state after).
   - **Not changed:** routing is NOT gated on either act (that would be a new owner call); KYC_CDD; the catch-up defaults
     (`OFF` shipped and compose, `NOT_RECORDED` on run-all.sh), which now decide only the gaps that remain.
   - **Test:** `e2e_pricing_proposal_acts`.
2. **Withdrawal authority — DECIDED 2026-12-02.** Only the deal's own RM withdraws: `helix.origination.withdraw.owner-only`
   is ON by default with no override role (RM_HEAD and CREDIT_OPS do not withdraw a deal they do not own). An absent or
   departed RM is handled by RM REASSIGN in counterparty-service, accepted by the receiving RM. The Workflow Tracker's
   process-level *Withdraw case* follows the same rule since 2026-12-03 (`helix.workflow.withdraw.owner-only`, ON; the
   owner is read before the engine's write transaction; a SYSTEM principal is refused). See `ALIGNMENT-DECISIONS.md`,
   "Withdrawal authority".
3. **Reconcile role.** This extends the existing open owner call in KNOWN-DEFECTS. The two new reconciles accept no status or
   evidence and cannot be steered. Should they stay callable by any named X-Actor (as shipped), or be restricted to a SERVICE principal or a
   named ops role?
