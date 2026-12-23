# BDB fast build, week 3, lane a: brief

Read `docs/handoff/w3-brief-common.md` first; its rules bind this lane.

> **Annotation (2026-12-22): this is the brief as written, not the behaviour as shipped.** The review fixes, the
> owner decisions 14–17 and the round-2 fixes changed several points below; each is marked *As shipped* where it
> applies. The shipped behaviour is stated in `docs/handoff/w3-lane-a.md` (§5, §6, §10, §11) and
> `docs/INTEGRATIONS.md` §2e.

**Lane a: Theme I channels and intake; H.7 channel instant decisions.**
Branch `claude/bdb-w3-a-channel-intake`. Migration block `210`–`219`: origination `V106.210`, counterparty `V109.210` and decision `V99.8.210`, each with its PostgreSQL twin. Run `ls` on both lines first; today's highest are 106.120, 109.180 and 99.8.160 on both. config-service and portfolio-service need none: the masters are data, and the PIPELINE dimension is read from origination. Handoff `docs/handoff/w3-lane-a.md`. The diff touches `helix-common/` and `helix-auth/`, so always build with `mvn -DskipTests clean package`.

**Scope.** Plan Theme I, plus H.7's channel bullet. The lane builds on:
- helix-common `ingest/`: `Ingestion.Envelope` / `Connector` / `Result`, `IngestionGuard`, `SourceSystem`, `Canonical`.
- counterparty `CrmObligorPullService`, the pull-and-create precedent: a PROSPECT only, dedup first, never an approval. Do not copy how it calls `createProspect` as a service principal; see Counterparty below. Also `InitiationService.createProspect` / `dedupCandidate` / `negativeCheck` / `approveObligor`, and `RelationshipService` CLAIM / REASSIGN.
- origination `OriginationService.create` / `uploadDocumentFile`.
- decision `DecisionService.initiate` / `routeUnlocked`, `AutoDecisionService.history`, `AutomatedDeclineNoticeGate.holdReason`, `LifecycleNotifier.onDecided`, the H.4 release-notice and the H.5 control.
- Theme R: helix-auth `ApiClientScopes`, the `API_CLIENT` registry and the client-credentials token door.

Lane b owns `AutoDecisionService`, `AutoDecisionPolicyValidator`, `AutoDecisionEvaluator`, `DecisionService.routeUnlocked` and `RouteFacts`. Lane a adds exactly ONE guarded line to `routeUnlocked` and one new method at the end of the class (see H.7). It reports the outcome the lane returns. There is no bureau-only path (owner decision 3): every instant decision needs a confirmed spread.

**Principals and scopes**
- **Who a channel is.** A channel acts only as a registered API client, `apiclient.<clientId>`, with its own bearer token from client credentials.
  - The gateway refuses an `apiclient.*` X-Actor without its token in every posture (`AuthGlobalFilter`).
  - A `system.*` name can be claimed by any token-less caller on PERMISSIVE, so it is never a channel principal.
- **Channel scopes** (documented in INTEGRATIONS §2e). None of them is in `INTERNAL_ONLY`:
  - `POST /origination/api/intake/applications`
  - `GET /origination/api/intake/*/*`
  - `GET|POST /decision/api/channel-decisions/*`
- **New `ApiClientScopes.INTERNAL_ONLY` entries** (helix-auth, with a comment line):
  - `* /counterparty/api/initiation/intake/**`
  - `GET /origination/api/intake` (the exact path)
  - `GET /decision/api/channel-decisions/*/readiness`
  - `GET /decision/api/channel-decisions/*/record`
- **The bank's documents verdict** is `GET /origination/api/applications/{ref}/intake`. It is deliberately NOT under `/origination/api/intake/*/*`, because the channel's receipt scope would reach it.
- **Bank reads** (the register, the verdict, readiness and the record) are person-only: a SERVICE or AI principal is 403.
  - They sit behind a new soft gate, `ProtectedAction.CHANNEL_INTAKE_REVIEW` (`channel-intake-review`: RM, RM_HEAD, CREDIT_OPS, CREDIT_OFFICER, CREDIT_HEAD, COMPLIANCE).
  - Add it directly after `API_USAGE_READ`.

**Source channel and external reference**
- **Code list.** `CODE_VALUE/CHANNEL` is seeded BRANCH (`default: true`, which CodeSelect reads as `isDefault`), ONLINE, PARTNER and API.
- **Columns, applications.** `loan_applications.source_channel` / `source_external_ref`, where the ref is the channel's application reference.
- **Columns, counterparties.** `counterparties.source_channel` / `source_external_ref` (the optional customer ref the channel gives), plus `intake_adopted_by` / `intake_adopted_at`.
- **Column rules.**
  - All are nullable, with a unique index on each (channel, ref) pair on both lines (PostgreSQL index columns `NULLS FIRST`).
  - Legacy rows stay null and read **Not stated**.
- **UI create.** `CreateApplicationRequest` gains an optional `sourceChannel`, which must be an ACTIVE CHANNEL code (else 400).
  - Update the only positional constructor call, in `IpNoteService`.
  - The UI create never takes an external ref: only the intake writes `source_external_ref`.
  - The server defaults nothing.
- **Reads.** `GET /origination/api/applications?sourceChannel=` filters (additive). The PIPELINE dataset in portfolio `ThemeMDatasets` gains a `sourceChannel` dimension; edit the PIPELINE spec only.

**Channel policy**
- **The master.** `CHANNEL_INTAKE_POLICY/<CHANNEL>`, maker-checker.
  - One helix-common static validator (`ChannelIntakePolicy.validate`) runs at submit and at approval: ONE line in `MasterController.gate()` directly after `if (security != null) security.validate(...)`, with no new field.
  - It runs again on every read. The read is strict: 502 on an outage.
  - Closed keys (an unknown key is 400): `intakeEnabled`, `instantDecision`, `principals[]`, `jurisdictions[]`, `requiredDocuments[]`, `decisionLatencyBudgetMs`, `maxDocuments`, `maxDocumentBytes`, `illustrative`. *As shipped (a-channelsecurity-5):* also `schemes[]`, the closed list of schemes a channel may set (none when absent).
  - `assignToRm` is dropped: ownership moves only through the transfer handshake.
- **Validation.**
  - Each principal must be `apiclient.<id>`. A person, `system.*` / `engine.*` or a blank is 400.
  - `requiredDocuments` must be values of `Enums.DocumentType`.
  - The budget must be an integer from 100 to 60000.
  - Both caps must be positive.
- **Seeds.** ONLINE, PARTNER and API, each with intake and instant decision OFF, no principals, budget 5000 ms, ILLUSTRATIVE.
  - Choose the seeded caps to fit under the gateway's `helix.gateway.limits.size.max-bytes` after base64. The validator cannot read gateway config, so give the arithmetic in the handoff.
  - BRANCH gets no policy: it is a person's channel, so an intake on it is 409 `CHANNEL_INTAKE_NOT_CONFIGURED`.

**Intake API**

`POST /origination/api/intake/applications`. This is the APPLICATION_INTAKE connector on the canonical contract. Append `,/origination/api/intake/**` to the gateway's `origination-service-long` Path list.

- **Envelope.** The body is an `Ingestion.Envelope`:
  - `source` is `APPLICATION_INTAKE`, a new `SourceSystem` value.
  - `vendor` is the channel code.
  - `idempotencyKey` is the channel's application reference: at most 120 characters, pattern-checked, 400 otherwise, never truncated.
  - `payloadVersion` is `helix.intake/1`.
- **Payload.** A closed `Canonical.ApplicationIntake`:
  - a `customer` record: legal name, form, identifiers, jurisdiction, segment, sector, country and an optional customer external ref. Its components carry `CreateCounterpartyRequest`'s own names;
  - the fields of `CreateApplicationRequest`;
  - base64 documents within the policy's caps.
  - It takes no individual's personal data (Theme P owns persons). An unknown key is 400.
- **Refusals, in this order, before anything is written.**
  1. X-Actor missing: 400.
  2. A HUMAN or AI_AGENT principal, by `ActorDirectory.principalKind`: 403 (people use the New-deal form).
  3. The policy cannot be read: 502.
  4. No policy for the channel: 409 `CHANNEL_INTAKE_NOT_CONFIGURED`.
  5. A principal not on the policy, `system.*` included: 403.
  6. Intake off: 409 `CHANNEL_INTAKE_DISABLED`.
  7. A jurisdiction outside the policy: 409 `OUT_OF_SCOPE`.
  8. Payload, code-list, FIELD_POLICY `ORIGINATION_APPLICATION` or `COUNTERPARTY_ONBOARDING` failures (see Counterparty): 400, naming the field.
- **Idempotent on (channel, external ref).** Three guards:
  - **The guard key** `INTAKE/<CHANNEL>/<ref>`.
  - **The unique index.**
  - **`ClusterLock`** `origination.channel-intake.<CHANNEL>.<h>`, where `h` is the first hex digit of sha256(ref). That gives 16 names per channel: the same ref always takes the same lock, and different refs mostly run in parallel. Why not one name per ref: `ClusterLock` keeps a `ReentrantLock` per name for the life of the JVM, and on PostgreSQL each holder takes a pooled connection. `KeyedLock` cannot span the HTTP call.
  - **What the lock spans.** It is held across the counterparty call and the local write. No transaction spans the HTTP call. On PostgreSQL the `ClusterLock` itself holds one pooled connection, by design.
  - **A loser** that gets past the lock is stopped by the unique index: 409, per the G1 rule.
  - *As shipped (review fix a-correctness-2):* there is no `ClusterLock`. Ten parallel deliveries holding a session
    lock each beside their transaction's own connection could starve a pool of ten on PostgreSQL. The counterparty
    call runs first, outside any transaction; the application and documents are then ONE transaction whose first
    statement is the guard key's `KeyedLock` (`IngestionGuard.priorIngestion`), and the unique index still stops a
    loser.
  - **A replay** answers the first intake (`duplicate: true`), creates nothing and puts `CHANNEL_INTAKE_REPLAYED` on the trail.
  - **A changed payload.** A replay whose payload sha256 differs says `payloadDiffers` and applies nothing.
- **Counterparty.** Resolved through a NEW SERVICE-only door, `POST /counterparty/api/initiation/intake/resolve`.
  - **Door basics.**
    - Writers: `helix.counterparty.intake.writers` = `system.origination-service`.
    - `KeyedLock("channel-intake-cp", <CHANNEL>/<customer ref, else intake ref>)` is the first statement of its transaction.
    - It is idempotent on its own guard key.
  - **FIELD_POLICY `COUNTERPARTY_ONBOARDING`** runs on EVERY intake's `customer` record, outside the transaction and before anything is written, whether or not the customer matches. That way the answer never reveals whether the customer is known.
  - **Resolution order:**
    1. an existing counterparty with the same (channel, customer external ref);
    2. else exactly one IDENTIFIER or NAME_AND_IDENTIFIER match from `dedupCandidate` that is not DROPPED or DISCARDED;
       *as shipped (a-r2-1):* exactly one such match held in the policy's jurisdictions — a match held elsewhere is
       never linked and never counted;
    3. else a NEW PROSPECT through `InitiationService.createProspectFromIntake`.
  - **The new prospect.**
    - `createProspectFromIntake` shares `createProspect`'s field mapping through ONE extracted private builder (no copy).
    - It sets `createdBy` to the channel principal, `rmId` null and the source channel / customer ref, and stamps `PROSPECT_CREATED` SYSTEM.
    - `createProspect` itself is unchanged.
  - **Matching rules.**
    - A name-only match never links: the prospect is created and the possible duplicates are listed for bank users.
    - Two or more identifier matches are 409 `INTAKE_COUNTERPARTY_AMBIGUOUS`, with nothing created (*as shipped:*
      two or more in scope).
    - *As shipped (owner decision 15, a-r2-2):* a customer ref naming a DROPPED / DISCARDED prospect reopens it as a
      DRAFT; a customer the negative list hits now, or a record no longer a prospect, is the neutral 409
      `INTAKE_COUNTERPARTY_CLOSED`. A replay of the door whose prior record can no longer be linked is resolved
      afresh by the same rules and the guard re-bound.
    - The negative check runs and its result is recorded internally only.
    - The door never approves an obligor and never writes an existing counterparty.
  - **Adoption (the person maker).** `POST /counterparty/api/initiation/intake/{counterpartyId}/adopt {reason}`.
    - Allowed for a person holding ORIGINATE, on a channel prospect only.
    - A non-person is 403, no reason is 400, and a second adoption is 409.
    - It stamps `intake_adopted_by` / `intake_adopted_at` and `INTAKE_PROSPECT_ADOPTED` HUMAN.
  - **`approveObligor`.** For a counterparty with a `source_channel`, the maker is `intake_adopted_by`:
    - none recorded: 403, naming adoption;
    - the approver is the adopter: 403;
    - every other prospect: unchanged.
    - Why: `createdBy` is the service, so today ONE person could approve the prospect. Report the same gap in the CRM pull (`createdBy` a service) as pre-existing; it is not fixed here.
  - **Ownership.** A channel prospect is unowned, and the intake never sets `rmId`.
    - ASSIGN on an unowned counterparty is already 409 `OWNER_NOT_RECORDED`.
    - So an RM CLAIMs it (decided by an RM head, never the claimer), or an RM head REASSIGNs it and the receiving RM accepts.
- **Application and documents**, in one origination transaction (`maxDocuments` bounds its length):
  - **Application.** `OriginationService.createFromIntake` shares `create`'s body through one extracted helper: status INTAKE, with the channel and ref set, and `APPLICATION_CREATED` stamped SYSTEM with the channel principal. `create` is unchanged for the UI and for `IpNoteService`.
  - **Documents.** Extract a bytes overload of `uploadDocumentFile` and have the multipart path call it, byte-identical for a person. The intake's call stores through a new narrow helix-common `DocumentStoreService.storeAsService(...)` that stamps `DOCUMENT_STORED` SYSTEM. Its `DOCUMENT_UPLOADED` is SYSTEM too. `store` and its existing callers (InboundMailService, PortalService, ExternalDataHub, SourceDocumentIngestionService) are unchanged.
  - **Quarantine.** A quarantined document is kept, not read, and listed as NOT_ACCEPTED.
  - **Records.**
    - `IngestionGuard.record`, whose `summary` holds refs only.
    - A `channel_intakes` row. It holds the payload sha256, the application and counterparty refs, the channel and external ref, the match kind, the possible-duplicate counterparty refs, the negative-check flag, each document's id and verdict, and the warnings.
    - The row NEVER holds a name, an identifier or the raw payload. So it holds no personal data and needs no PersonalDataCatalog entry; say so in the handoff.
    - `CHANNEL_INTAKE_ACCEPTED` on the trail.
- **Answers and reads.**
  - **The intake's answer.** `Ingestion.Result` plus a channel view:
    - the application ref;
    - each document as RECEIVED or NOT_ACCEPTED (no forensic detail);
    - a status of RECEIVED, or INFORMATION_REQUIRED with `documentsRequired` (document types).
    - The status is computed from origination's own documents verdict, with no cross-service read.
  - **Receipt.** `GET /origination/api/intake/{channel}/{externalRef}`, for that channel's principals only. Another channel's ref or an unknown ref is 404, with the same words for both.
  - **Bank documents verdict.** `GET /origination/api/applications/{ref}/intake`, for a person holding CHANNEL_INTAKE_REVIEW.
  - **Internal register.** `GET /origination/api/intake`, for a person holding CHANNEL_INTAKE_REVIEW. It shows the match kind, the possible duplicates, the negative-check flag, the adoption state and the warnings. Names are read live from counterparty-service for display, never stored.
- **Cross-channel duplicate**, checked on intake AND on UI create.
  - It means the same counterparty has an open application (not DECLINED, WITHDRAWN or DISBURSED) under another or an unstated channel.
  - `GET /origination/api/applications/{ref}/channel-duplicates` serves it to bank users. The channel is never told.
  - One `CHANNEL_DUPLICATE` lifecycle notice goes to the RM of record:
    - the dedupe key is `dup:<ref>:<otherRef>`;
    - a new origination `LifecycleNoticeEnricher` reads the RM live; an outage throws and the notice is retried;
    - with no RM of record, the seeded route's RM_HEAD receives it;
    - its EMAIL_TEMPLATE and NOTIFICATION_ROUTE are internal only, with no `_APPLICANT` template.
- **Channel-safe text (AML tipping-off).**
  - Nothing the channel receives names a negative-list, screening, KYC, eligibility, rating, spread or pricing state, a readiness item, another customer or an RM.
  - An upstream refusal is mapped to neutral text for a SERVICE caller.

**H.7 channel instant decision** (decision-service)
- **Internal readiness.** `GET /decision/api/channel-decisions/{ref}/readiness` is read-only, person-only (CHANNEL_INTAKE_REVIEW) and in `INTERNAL_ONLY`.
  - Each item quotes its owner's read and the path it came from. An unreadable item is NOT_STATED with the reason, and readiness is then not met.
  - The items:
    - `COUNTERPARTY_APPROVED`: an ACTIVE OBLIGOR.
    - `RM_OF_RECORD`: the counterparty has an `rmId`. Only the RM of record appeals an automated decline (H.4), and the 15-day window must not run on an unowned case.
    - `DOCUMENTS_COMPLETE`: origination's verdict.
    - `SPREAD_CONFIRMED`: the credit inputs.
    - `RATING_PRESENT` and `RATING_CONFIRMED`.
    - `PRICING_ACCEPTED`: risk's accepted price of record. The route itself is NOT gated on it (CLAUDE.md D-L2), so this is the channel lane's own conservative precondition.
    - `NO_DECISION_OF_RECORD` and `NOT_WITHDRAWN`.
- **Decision.** `POST /decision/api/channel-decisions/{ref}`.
  - **Caller checks.**
    - X-Actor missing: 400.
    - A person or AI principal: 403.
    - Another channel's application, or one that did not come through intake: 404, with the same words as an unknown ref.
    - A body naming `outcome`, `status` or `decision` is 400: this is a request for the automated lane, never "decide as system".
    - Instant decision off: 409 `CHANNEL_INSTANT_DECISION_OFF`, nothing routed.
    - A deal that already has a decision of record gets it back (`replayed`) and is never routed again.
  - **Not ready:** REFER, with nothing routed. The internal record names every missing item.
  - **Ready:** call `DecisionService.routeAutomatedOnly(ref, principal)`, a NEW method at the END of the class, below lane e's `shariaGate`.
    - **Locking.** It takes the route lock exactly as `initiate` does; do not refactor `initiate`.
    - **The hook.** It sets a private `AUTOMATED_ONLY` ThreadLocal, declared beside the method, and calls `routeUnlocked`.
      - The hook is ONE line in `routeUnlocked`, immediately after `if (auto.decided() != null) return auto.decided();`: `if (AUTOMATED_ONLY.get() != null) return null;`.
      - Lane b leaves that line and `routeUnlocked`'s parameter list alone.
    - **Afterwards.** It clears the ThreadLocal in `finally` and releases the lock. For an AUTOMATED result it then calls `autoDecisionQa.consider`, as `initiate` does.
    - **Effect.**
      - Every `readRoute` refusal applies unchanged, and the automated lane runs unchanged.
      - On REFER nothing past the lane is written: no credit decision, approval-queue item, committee, workflow or lifecycle.
      - SHADOW records no shadow row here; it is recorded against the person's route.
      - `resolveRoute`'s eligibility block is not reached; the lane reads eligibility as its own evidence.
      - Lane b's `refer` bookkeeping row IS written (idempotent on the evaluation fingerprint). Note in the handoff that its `routedToPeople` text is written before any person has routed.
  - **Why REFER never routes.** The router of record is the SoD exclusion:
    - `convene(..., actor, actor)` makes `routedBy` the gate's `excludedActor`;
    - committee finalise refuses the router;
    - `WorkflowEngine.requireRole` returns early for a non-HUMAN actor.
    - A channel-routed deal would therefore exclude no person and skip WORKFLOW_ADVANCE. On REFER the RM of record routes the deal as today, as a person.
  - **Outcome**, read only from the returned `CreditDecision` and `AutoDecisionService.history`:
    - DECIDED + AUTOMATED + DECLINE → AUTO_DECLINE.
    - DECIDED + AUTOMATED + APPROVE / CONDITIONAL_APPROVE → AUTO_APPROVE (lane b's path, once merged).
    - null → REFER, with the lane's `referReasons` (or OFF / `SUSPENDED:`).
    - *As shipped (a-r2-5):* `routeAutomatedOnly` also hands back what the lane evaluated (pack, mode, its
      `auto_decisions` row), and the REFER cites THAT row, never the latest one in the history, or states
      `AUTOMATED_LANE_NOT_DECIDING` with the lane's reason.
    - An automated decided result's lifecycle is delivered through `LifecycleNotifier.onDecided`, as `DecisionController.route` does: the lane enqueued it in its own transaction. There is never a second outbox, and no queue item.
  - **Route refusals and outages.**
    - **A 409:** re-read the decision of record. If one now exists (a concurrent request won), answer it as `replayed`; otherwise REFER, naming the refusal internally.
    - **An outage:** 502 with neutral text, nothing routed.
- **What the channel sees.**
  - **Statuses only:** RECEIVED / INFORMATION_REQUIRED (with `documentsRequired`) / IN_REVIEW / APPROVED / DECLINED / WITHDRAWN.
  - **Also:** the request id and the latency fields. No outcome code, readiness item, refer reason or authority.
  - **Facts:** only `LifecycleNoticeService.APPLICANT_VARS`. Make the list public with the byte-identical one-token edit (`public static final`) that lane c also makes. Do not touch `Plan` / `resolve` / `sendApplicantLegs`.
  - **The hold.** For EVERY AUTOMATED decided outcome, ask `AutomatedDeclineNoticeGate.holdReason(notice, vars)` about the decision's own recorded applicant-facing lifecycle notice row. This is the instance method the notice path asks; it also reads release rows and open overrides / appeals, which no static rule can see.
    - Not held: APPROVED, or DECLINED with `customerReasonText` from `NoticeMasterReader.customerReasonText`.
    - Held, unreadable, or no notice row: IN_REVIEW.
    - Today the gate covers declines. Lane a assumes lane b's hold on automated approvals lands in the same method, or in one it delegates to. If lane b exposes a separate predicate instead, the integrator repoints lane a's one call.
  - **Person-decided outcomes** are shown once DECIDED; their applicant notice is not held.
  - **Status reads.**
    - The channel's: `GET /decision/api/channel-decisions/{ref}` serves the same projection to that channel's principals (anyone else 404).
    - Bank persons: `GET .../{ref}/record` (CHANNEL_INTAKE_REVIEW) gives the rows with the internal outcome, missing items, refusal, refer reasons, decision id and the projection the channel was shown.
- **Latency budget.**
  - Measured server side, from receipt to answer. Every answer states `latencyMs`, `budgetMs` (the policy's) and `withinBudget`.
  - Over budget: the answer is unchanged and `CHANNEL_DECISION_OVER_BUDGET` goes on the trail.
  - A route is never interrupted to meet the budget.
  - *As shipped (a-channelsecurity-2, a-r2-3, a-r2-4):* a per-reference gate (one lane run per deal per instance)
    stands in front of the route lock. A decision of record (REPLAYED) or a repeat on the same facts within the repeat
    window (REFER, `REPEAT_OF_REQUEST`) is answered before it; a request waits for it at most min(budget,
    `helix.decision.channel.gate-wait-ms`), then reads the record again and otherwise answers BUSY (IN_REVIEW, nothing
    routed).
- **Records and locks.**
  - Each request is an append-only `channel_decisions` row (refs and codes only, no personal data), with `CHANNEL_DECISION_ANSWERED` (SYSTEM) on the trail.
  - `KeyedLock("channel-decision", ref)`, registered, is the first statement of its write.
  - The route lock serialises concurrent requests; the second gets the first one's decision through the 409 re-read.

**Not in this lane** (say so in the handoff)
- **The per-channel status-out webhook** (signed, retried, a `CHANNEL` egress channel) moves to week 4 with Theme Q's outbound adapter. It needs a new egress channel and an owner decision on signing-key custody. No new outbound path is added, so `airgap_check.py` is unchanged.
- **The calculator quote** is lane b's.
- **Arabic customer text** is lane c's.
- **A p95 load gate** is not in the default regression. Name the endpoint and its budget in the handoff as a candidate target for lane e's load suite; edit none of lane e's files.

**Docs**
- `docs/INTEGRATIONS.md`: a new §2e directly after §2d. It covers the intake contract, the channel vocabulary, API_CLIENT registration through client credentials, the three channel scopes and the `INTERNAL_ONLY` additions.
- `docs/DEPLOYMENT-HA-DR.md` §4: rows directly after the `IngestionGuard` row for:
  - one application per (channel, external ref);
  - one counterparty resolution per (channel, customer ref / intake ref);
  - one adoption per channel prospect.

**UI**
- **Deal Pipeline** (`Deals.tsx`):
  - a Channel column showing the CODE_VALUE label (null reads Not stated), filterable;
  - a `channel:<code>` filter;
  - on the New-deal modal, a Channel `CodeSelect` that pre-selects the list's default.
- **Channel intake register**, screen `channelintake` in `wb-integrations` (lane b owns the `wb-pipeline` WANT row).
  - **Registry anchors:**
    - `screens.ts`: directly after `integrationhub`'s entry;
    - `screen-loaders.ts`: after `integrationhub`;
    - `workbenches.ts`: after `T("integrationhub")`;
    - `case-stages.ts`: `channelintake: "modules"`, beside `integrationhub`;
    - `role-scope.ts`: a FALLBACK item for the ORIGINATE and CHANNEL_INTAKE_REVIEW roles.
  - **Content.** A DataTable with StatusChip and links to the case (`ctx.openCase`) and to the prospect.
  - **One gate.** One `GateButton`, "Adopt as maker" (a person holding ORIGINATE). It shows its SoD reason: another person approves the obligor. There are no other gates.
- **Deal Workspace card** "Received via <channel>", mounted directly after `<LifecycleCard … />`:
  - the external ref, the documents, the cross-channel duplicate Notice, and the channel decisions from `/record` with latency against budget and the projection the channel was shown;
  - an automated outcome is rendered through `EligibilityCard`'s `AutoDecisionProvenance` (reused, not edited): `DETERMINISTIC · POLICY <code> v<n>`, never an AI badge.
- **Registry and master anchors:**
  - `api.ts`: a `channelIntake` namespace directly after `inboundMail`, never at the end of the file.
  - `CODE_DOMAINS`: `"CHANNEL"` between `"BUREAU_NAME"` and `"COLLATERAL_TYPE"`.
  - `Masters.tsx`: a `CHANNEL_INTAKE_POLICY` row in "Initiation, KYC & Screening", directly after `RELEND_POLICY`, not at the family tail.
  - `config-forms.tsx`: one row directly after `RELEND_POLICY`'s entry. Lane c owns the layout.
- `term()` on every new label.
- **Pinned nav counts, for this branch only.**
  - `workbench-selftest.mjs`: the `wb-integrations` WANT row, and 86 → 87 at lines 119, 121 and 275.
  - `case-rules-selftest.mjs`: 89 → 90 at lines 111 and 113.
  - `nav-baseline.json`: the persona lists plus an `_about` note (10).
  - `foundation.json`: wherever its needles name the count.
  - The PR states the delta (+1 screen, +1 tab). The integrator recomputes the merged totals and regenerates these files.

**Shared files and anchors**
- **DecisionService:** the one hook line, and the method at the class end.
- **MasterController:** one `gate()` line after the security line.
- **MasterSeeder is untouched.** Use your own `ChannelIntakeSeeder`, `@Order(29)`, with `masters.seedIfAbsent` (the `AutoDecisionMonitoringSeeder` pattern). It seeds CHANNEL, the three policies, and the CHANNEL_DUPLICATE template and route.
- **ProtectedAction:** after `API_USAGE_READ`.
- **`run_regression.py`:** both suites directly after `e2e_client_credentials`; `e2e_lifecycle_rekyc` stays last.
- **`e2e_postgres_profile.py`:** its own `section("4a. channel intake on two origination instances")`, directly before section 5.
- **HTTP clients:** new ones only through `HelixRestClients`.
- **Generated files:** run `gen_http_client_inventory.py` / `build_sbom.py` locally to verify only. The integrator regenerates them.

**e2e**
- **`e2e_channel_intake.py`.**
  - **Setup.** Register two API_CLIENTs (ONLINE and PARTNER) with the `e2e_client_credentials` helpers (`register` / `issue` / `token`: maker-checker, a person owner). Name them on the policies (maker-checker). At exit, restore the policies and revoke the clients.
  - **It must assert:**
    - **Refusals.** Every refusal above writes nothing: the counts of applications, counterparties, documents and ingestion records are unchanged. This covers a `system.*` X-Actor (403), a person (403) and an `apiclient.*` X-Actor with no token (refused at the gateway).
    - **New customer.** It lands as a PROSPECT with `rmId` null, `createdBy` the channel principal and `PROSPECT_CREATED` SYSTEM.
    - **Application.** It is INTAKE with its channel and ref, and `APPLICATION_CREATED` is SYSTEM.
    - **Documents.** They are in the DMS with sha256 and integrity, and `DOCUMENT_STORED` is SYSTEM. A person's multipart upload still stamps HUMAN. An EICAR document is quarantined and NOT_ACCEPTED.
    - **Replay.** It returns the same refs and creates nothing; a changed payload says `payloadDiffers`. The same ref on another channel is a separate application.
    - **Matching.** An identifier match attaches to the existing obligor and leaves its record byte-identical. A name-only match does not link and is listed in the register. Two identifier matches are 409, with nothing created.
    - **FIELD_POLICY.** A missing `COUNTERPARTY_ONBOARDING`-required field is 400 with the same body whether or not the customer matches.
    - **Tipping-off.** A negative-list prospect is accepted, and its channel view has the same keys as a clean one. No tipping-off words appear in it (negative, screening, sanction, KYC, eligib, rating, RM, another customer's name).
    - **No personal data.** `channel_intakes` holds no payload name or identifier (checked through the register and `/api/schema/entity-columns`).
    - **Duplicate.** A cross-channel duplicate gives a warning and exactly one notice to the RM of record, or to the RM_HEAD when there is none.
    - **Pipeline.** The filter works, the PIPELINE dataset has the dimension, and legacy rows read Not stated.
    - **Access.** Another channel's receipt is 404. The register and verdict are refused for the channel token and are 200 for a person holding the role.
    - **Obligor SoD.**
      - Approval before adoption is 403.
      - Adoption by a non-person is 403, with no reason 400, and a second adoption 409.
      - The adopter's own approval is 403; a second person's is 200.
    - **Ownership.**
      - ASSIGN is 409 `OWNER_NOT_RECORDED`.
      - A CLAIM decided by an RM head moves `rmId`.
      - The intake never set `rmId`.
    - **Concurrency.** Two parallel deliveries create one application and one prospect.
- **`e2e_channel_instant_decision.py`.**
  - **Setup.**
    - Sign a DECLINE_ONLY pack with its preview-ack, as `e2e_auto_decision_override.activate` does. Set up the API_CLIENTs.
    - Make a deal ready: adopted, approved by a second person, owned through a CLAIM, spread confirmed, rated and confirmed, priced and accepted.
    - At exit, restore the pack to OFF and every master to its original state, and revoke the clients.
  - **It must assert:**
    - **OFF and not ready.**
      - OFF is 409 and routes nothing.
      - Not ready: the channel sees only INFORMATION_REQUIRED (documents) or IN_REVIEW. `/record` names every missing item, and nothing is routed.
    - **Bank reads.** `/readiness` and `/record` are 200 for a person holding the role. The channel token is refused at the gateway (`INTERNAL_ONLY`), and a SERVICE X-Actor at the service is 403.
    - **Ready, and a decline rule fires:** AUTO_DECLINE, synchronously.
      - The decision and its pins match `/auto-decisions/{id}/replay`.
      - The channel sees IN_REVIEW until a named person releases the notice, then DECLINED with the DECLINE_REASON `customerText`.
      - With `holdApplicantWhenAutomated` false, the channel sees DECLINED immediately.
    - **Ready, and no rule fires:** REFER.
      - Nothing is written to credit decisions, the approval queue or workflow, and the channel sees IN_REVIEW.
      - The RM of record then routes as today: `routedBy` is the RM, APPROVAL_ROUTED names the RM, and `requiredAuthority` equals the `GET /decision/api/decisions/{ref}/exposure-norms` preview read just before.
      - The lane's REFER row for the same facts is not duplicated by that route.
    - **SHADOW:** the channel call records no shadow row, and the RM's route records one.
    - **Kill switch:** with the H.5 kill switch suspended, `/record` shows REFER with `SUSPENDED:` and the channel sees IN_REVIEW.
    - **Callers.** A person is 403. Another channel is 404, with the same body as an unknown ref. A steering body is 400.
    - **Repeats.** A repeat request gets the decision of record back. Two concurrent requests give one decision, and the second is `replayed`.
    - **Scopes.** The channel token on `/route` and `/decide` is 403 `SCOPE_REFUSED`.
    - **Latency.**
      - Every answer states `latencyMs` / `budgetMs` / `withinBudget`, with `withinBudget == (latencyMs <= budgetMs)`.
      - A 1 ms budget gives `false` and `CHANNEL_DECISION_OVER_BUDGET`, with the outcome unchanged.
      - The p95 is printed as a measured figure and NOT asserted.
    - **Figures.** Rating, pricing and spread stay byte-identical.
    - **AUTO_APPROVE section.** Import lane b's `scripts/_auto_decision_harness.py` (`activate_policy`, `make_ready_deal`) inside try/except.
      - When the import fails or the APPROVE_AND_DECLINE draft is refused (400 at the week-2 head), the section is SKIPPED with that reason.
      - Otherwise it asserts AUTO_APPROVE synchronously, and IN_REVIEW while the notice is held.
      - The mandatory assertions stay on DECLINE_ONLY and SHADOW. The integrator makes this section mandatory after the merge.
- **Browser.** `frontend/e2e/channel_intake_ui.mjs`: the pipeline column and filter, the register and its adopt gate, the workspace card, and no raw JSON. Seed `sessionStorage`.
- **PostgreSQL race.** In section 4a, two origination instances deliver one (channel, ref) and get one application and one prospect. Run it if time allows; otherwise state that it did not run.

**Decisions taken** (conservative defaults; list each as an open question for the owner)
1. Every channel policy ships OFF, with no principals.
2. Only an `apiclient.*` principal named on the policy, presenting its own token, may submit or ask for a decision.
3. The intake never approves an obligor. A channel prospect needs a named person's adoption (the maker) and a different person's approval. It stays unowned until a CLAIM or REASSIGN is accepted.
4. A counterparty is linked only on exactly one identifier match.
5. What the channel sees is tipping-off-safe: documents still required and a generic status. Internal readiness is a bank person's read.
6. An automated outcome reaches the channel only when the applicant-notice gate would send it. It is held by default, so the default answer is IN_REVIEW.
7. An approval sent to the channel carries only APPLICANT_VARS facts (no conditions).
8. The latency budget is measured and stated, never enforced by abandoning a route. It is seeded at 5 s as an illustrative figure; the owner should give the real one. The default regression reports the p95; it does not gate on it.
9. A channel REFER never routes; the RM of record routes it as a person. Open question: should a REFER also open a WorkItem in the RM's queue?
10. The intake takes business fields only.
11. `COUNTERPARTY_ONBOARDING` is enforced on every intake, matched or not.
12. Instant readiness also requires an RM of record and an accepted price of record. That is stricter than the route itself.
13. `channel_intakes` and `channel_decisions` hold refs and codes only, no personal data.
