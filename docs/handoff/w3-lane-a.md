# W3 lane a — channel intake (Theme I) and channel instant decision (H.7)

Branch `claude/bdb-w3-a2-channel-intake` (replaces the brief's `claude/bdb-w3-a-channel-intake`), cut from the week-3
base `5d5377f`. Delta for the integrator: **+1 screen (`channelintake`), +1 workbench tab (Integrations & Outbox)**.

## 1. What was built

**Theme I — a sales channel delivers an application.**
- **Who a channel is:** a registered API client (`apiclient.<id>`, Theme R client credentials). Its policy,
  `CHANNEL_INTAKE_POLICY/<CHANNEL>`, names its principals. A person, `system.*` or `engine.*` is never one.
- **The vocabulary and policy:** `CODE_VALUE/CHANNEL` (BRANCH default, ONLINE, PARTNER, API). The policy is
  maker-checker and validated by `ChannelIntakePolicy.validate` at submit, at approval and on every read. All three
  policies are seeded OFF, ILLUSTRATIVE, with no principals.
- **The connector:** origination `POST /api/intake/applications` takes a canonical `helix.intake/1` envelope.
  - It is idempotent on (channel, external ref).
  - Every refusal writes nothing.
  - Documents go through the DMS as SYSTEM, so E1 scans them; a quarantined document is NOT_ACCEPTED.
  - FIELD_POLICY is enforced on both forms.
- **The customer:** counterparty `POST /api/initiation/intake/resolve` (SERVICE-only) resolves it to:
  - the same (channel, customer ref);
  - else exactly one identifier match (two or more are 409);
  - else a NEW PROSPECT with no RM of record.

  A name-only match never links. It is notified as `CHANNEL_DUPLICATE` to the matched counterparty's RM, or to
  RM_HEAD when it has none.
- **Adoption:** a bank person holding originate adopts the channel prospect, with a reason (`/adopt`). The adopter is
  the maker, so a different person approves the obligor. The RM arrives only through the ownership handshake.
- **What the channel sees:** statuses only — RECEIVED, or INFORMATION_REQUIRED with `documentsRequired`. Tipping-off
  words are refused by construction.
- **Bank reads:** the register, the documents verdict and cross-channel duplicates. They are person-only, need
  `channel-intake-review`, and are on `INTERNAL_ONLY`.
- **Pipeline and reporting:** `?sourceChannel=` filter, and a PIPELINE report dimension `sourceChannel`.

**H.7 — the channel's instant decision.**
- **The endpoint:** `POST /decision/api/channel-decisions/{ref}` (the channel's principal only).
- **Outcomes:**
  - OFF → 409.
  - A decision of record → REPLAYED.
  - Not ready → REFER, nothing routed. Readiness has nine items, each MET / NOT_MET / NOT_STATED with its source.
  - Ready → ONLY the automated lane, through `DecisionService.routeAutomatedOnly`: one guarded line in
    `routeUnlocked` plus one method at the class end, under the credit-route lock.
    - AUTO_DECLINE is the decision of record, delivered by the lifecycle outbox.
    - Anything else is REFER, and routing is left to the RM of record exactly as today.
- **The channel's projection:** statuses only. An automated outcome is shown only when
  `AutomatedDeclineNoticeGate.holdReason` would send the applicant notice; otherwise the channel sees IN_REVIEW.
  Facts are `APPLICANT_VARS` only.
- **The record:** every answer states latency against the policy's budget. Every request, OFF included, is a
  `channel_decisions` row. Bank reads are `/readiness` and `/record`.

**UI.**
- **Deal Pipeline:** a Channel column and a `channel:<code>` filter, plus a Channel CodeSelect on New deal.
- **Channel Intake register:** one GateButton, "Adopt as maker".
- **Deal Workspace:** a "Received via <channel>" card with the documents, duplicates and channel decisions, plus
  `AutoDecisionProvenance`.
- **Masters:** a `CHANNEL_INTAKE_POLICY` row and form.

## 2. Commits

| Commit | Description |
|---|---|
| `13a5ee2` | scopes, APPLICATION_INTAKE, ChannelIntakePolicy, storeAsService, CHANNEL_INTAKE_REVIEW, seeder, counterparty door and adoption SoD |
| `f7a6b73` | origination intake connector, receipt, verdict, register, source channel on create, duplicate notice |
| `a626c23` | PIPELINE `sourceChannel`; verdict readable by decision-service; bank intake reads on INTERNAL_ONLY |
| `b130645` | H.7 channel instant decision |
| `2aafaeb` | `e2e_channel_intake` |
| `ec4c6de` | `e2e_channel_instant_decision`; the request answer reads IN_REVIEW; APPROVAL_ROUTED states `routedBy`; suites registered |
| `491343d` | docs |
| `0dbcb49`, `9723235` | UI and pinned nav counts / needles |
| `13e5887` | browser check |
| `a659b9c` | this handoff (draft) |
| `01429ce` | independent-review fixes (§5) |
| `cd3d5a5` | `PromptNormaliser` governs the `CHD-` request ref |
| `c3aa07f`, `83a6e12` | regression reports (first run; final run) |
| `b0616f5` | browser check waits for the lazily loaded header |
| `b4ab09a` | this handoff, first final |
| `608bc8e` | owner decisions 2026-12-22 (§6 items 14–16): document-type correction, prospect reopening, approval hold |
| (last) | this handoff, updated for the owner decisions and the third regression |

## 3. Migrations

Each migration has an identical PostgreSQL twin; `check_migration_parity` is OK.

| Service | Migration | What it adds |
|---|---|---|
| origination | `V106.210__i_channel_intake` | `loan_applications.source_channel` / `source_external_ref` with `uq_application_source_ref`; the `channel_intakes` table with `uq_channel_intake_ref` |
| counterparty | `V109.210__i_channel_intake` | `counterparties.source_channel` / `source_external_ref` / `intake_adopted_by` / `intake_adopted_at`, with `uq_counterparty_source_ref` |
| decision | `V99.8.210__h7_channel_decisions` | the `channel_decisions` table, with `ux_channel_decision_request` |

All new columns are nullable; legacy rows read Not stated.

## 4. Verification

Final build, fresh stack (SQLite, `run-all.sh`), built with `-Dmaven.compiler.release=21` on the command line only.

| Check | Result |
|---|---|
| Full regression `scripts/run_regression.py` (`regression-reports/20261222T135822`) | **PASS — 205 suites OK, 0 failed** (incl. `e2e_smoke` 549, `e2e_100_obligors`, `e2e_llm_cassette`, `e2e_client_credentials` 115) |
| `e2e_channel_intake` (new) | 87 / 0 |
| `e2e_channel_instant_decision` (new) | 54 / 0 (AUTO_APPROVE section SKIP, §7) |
| `check_migration_parity` · `check_http_client_timeouts` · `check_pinned_supply_chain` | OK · OK · OK |
| `airgap_check` | 18 pass / 0 fail |
| `gen_http_client_inventory` | produces a +4 / −2 diff (the new clients); NOT committed — the integrator regenerates |
| `build_sbom` | not committed — the integrator regenerates |
| Frontend `tsc` · `vite build` · `ui-contract-lint --strict` (196 files) | OK · OK · 0 violations |
| Selftests: case · workbench · screens · nomenclature · lint · work · session · export | 268 · 139 · 18 · 14 · 194 · 110 · 66 · 27 — all 0 failed |
| `case_nav_needles` | 444 / 0 |
| `frontend/e2e/channel_intake_ui.mjs` (new, on the regression-populated stack) | 18 / 0 |
| `frontend/e2e/ui_contract_sweep.mjs` | 88 routes, 2883 assertions, 0 failed |
| `frontend/e2e/browser_smoke.mjs` | 85 / 0, no page errors |

The first full run (`regression-reports/20261222T125122`, committed for the record) FAILED on two things that were
fixed before the final run: `e2e_llm_cassette` (the new `CHD-` ref was not in `PromptNormaliser.PREFIXES`) and two new
`e2e_channel_intake` checks run against jars built before the review fixes.

**After the owner decisions (`608bc8e`), fresh stack:** full regression `regression-reports/20261222T172826` —
**PASS, 205 suites OK, 0 failed**; `e2e_channel_intake` 108 / 0 (adds the type correction and prospect reopening),
`e2e_channel_instant_decision` 54 / 0, `e2e_client_credentials` 115 / 0, `channel_intake_ui` 19 / 0, frontend `tsc`,
`vite build` and strict lint (197 files) clean. The automated-approval hold is not exercised end to end (§6 item 16).

## 5. Independent review

A two-lens review (backend; frontend + tests), each finding checked by a separate verifier before acting.

**Confirmed and fixed (`01429ce`):**

1. *CDD sign-off maker-checker was void for a channel prospect* (its creator is the API client, so "signer ≠ creator"
   always held). Now a channel prospect's CDD sign-off is 403 until adoption, and the adopter counts as the maker
   (the adopter cannot sign off).
2. *Two channels delivering the same PAN / registration number at once could create two prospects on PostgreSQL.*
   Resolution now takes one `KeyedLock.lockAll` over the customer ref and every identifier (sorted).
3. *A per-customer idempotency key replayed an old resolution* (stale negative check). The key is per intake now.
4. *A customer ref matching a DROPPED / DISCARDED prospect re-used it.* Now 409 `INTAKE_COUNTERPARTY_CLOSED`.
5. *Scope was checked on the declared jurisdiction only.* The resolved counterparty's jurisdiction is checked too
   (409 OUT_OF_SCOPE).
6. *The Received-via card rendered on every deal and for readers without the review role.* It now shows only for an
   intake deal and a reader holding `channel-intake-review`.
7. *A raw refusal code on screen* (`CHANNEL_INSTANT_DECISION_OFF`): mapped to a sentence.
8. *Test weaknesses:* vacuous checks tightened (doc rows, every filtered pipeline row), the AUTO_APPROVE "PASS"
   became a SKIP, the FIELD_POLICY restore now waits out the cache TTL.

**Refuted by the verifier (no change):** the documents verdict trusting the declared type (it is the existing
DMS behaviour, see open question 6); orphan workflow / DMS rows on rollback (writes are after-commit or idempotent);
an "unused" origination pack read; a role comment.

## 6. Decisions taken (conservative defaults)

1. **Test-only latency override.**
   - What: `X-Helix-Test-Budget-Ms` is honoured only with `helix.decision.channel.test-budget-override-enabled`.
     It is off by default and exported only by `scripts/run-all.sh`, like the H.5 fault arm.
   - Why: the policy floor is 100 ms, and the over-budget assertion needs 1 ms.
   - Effect: it changes no outcome.
2. **Two extra INTERNAL_ONLY entries** beyond the brief's four:
   - `GET /origination/api/applications/*/intake` (the verdict);
   - `GET /origination/api/applications/*/channel-duplicates`.

   Both are bank reads; no channel client can be granted them.
3. **The verdict admits one service reader**, `helix.origination.intake.verdict-readers`, shipped as
   `system.decision-service`. H.7's readiness reads it; everyone else must be a bank person.
4. **OFF requests are recorded.** A request made while instant decision is OFF writes a `channel_decisions` row
   (outcome OFF) before the 409, so the bank sees every ask.
5. **The REFER bookkeeping row is written before any person routes.** When the lane REFERs, its REFER evaluation row
   exists before the RM routes. The RM's own route does not duplicate it (fingerprint dedupe, asserted).
6. **`APPROVAL_ROUTED.detail.routedBy` was added** — an additive key, so the trail names the RM who routed after a
   REFER. The event stays `engine`-stamped as before.
7. **`channel_intakes` and `channel_decisions` hold no personal data:** refs, codes, hashes and the channel's
   status-only view. They are therefore not declared in a `PersonalDataCatalog`. The customer's data lives on the
   counterparty record, which is already declared.
8. **A pre-existing gap, not fixed:** counterparty's CRM pull creates a prospect with `createdBy` = a service
   principal. The new adoption SoD does not apply to it; only channel prospects need adoption.
9. **The channel's projection never shows an automated outcome while the notice gate holds it.** The gate's
   `holdReason` covers declines; an automated APPROVE is now held by the projection itself (item 16).
10. **p95 load-gate candidate (for lane e):** `POST /decision/api/channel-decisions/{ref}` against the policy budget
    of 5000 ms. Measured here: p50 ≈ 390 ms, p95 ≈ 530–610 ms on SQLite (single-instance, not a load test).
11. **The seeded caps:** 5 documents × 5 MiB = 25 MiB of bytes, which is ≈ 33.4 MiB of base64. That is under the
    gateway's 50 MiB `max-bytes`.
12. **Review-fix choices, each the stricter option:** a channel prospect's CDD sign-off waits for adoption and the
    adopter is the maker; resolution locks every identifier, not just the ref; a closed prospect is refused (409),
    never revived; the card is hidden unless the reader holds `channel-intake-review` (the UI's
    `mayReviewChannelIntake` mirrors the ProtectedAction's roles — display only, the server still decides).
13. **`CHD-` added to `PromptNormaliser.PREFIXES` without a VERSION bump** (stays `pn-3`). Bumping it invalidates every
    committed cassette header, and no stored prompt carries a `CHD-` ref, so the normalised output is unchanged.

### Owner decisions, 2026-12-22 (the repo owner answered the open questions)

14. **A channel document counts without a person, and a person may correct its type.** `POST
    /origination/api/applications/{ref}/intake/documents/{id}/type {documentType, reason}`: a named person holding
    `channel-intake-review`, a reason required (400), an unknown type 400, the same type 409 `DOCUMENT_TYPE_UNCHANGED`,
    another application's document 404, a SERVICE / AI principal 403, on `INTERNAL_ONLY` (a channel token is 403). The
    channel's declared type and the first classification are kept beside the correction; the documents verdict and the
    channel's receipt follow the corrected type; the application is byte-identical. UI: *Correct type* on the
    Received-via card. Under `KeyedLock("channel-intake-doc-type", ref)`.
15. **A dropped prospect is reopened, not refused.** The channel's customer ref naming a DROPPED / DISCARDED prospect
    reopens it as a fresh DRAFT — KYC back to NOT_STARTED, the verifier, drop reason and adoption cleared (each prior
    value on `INTAKE_PROSPECT_REOPENED`, SYSTEM) — so the checks and the adoption start again; the new application
    attaches to the same counterparty. Reopening is automatic (no person agrees first): the fresh adoption is the
    person's act before anything can be approved. **Stays refused (409 `INTAKE_COUNTERPARTY_CLOSED`, neutral words):**
    a customer the negative list hits now, and a record that is no longer a prospect. The negative list is read at
    the time of the new delivery; a drop's free-text reason is not parsed.
16. **An automated approval is held from the channel like a decline.** `ChannelDecisionService.automatedApprovalHold`:
    IN_REVIEW while the decision is superseded or under review (`AutomatedDeclineNoticeGate.underReview`) and until an
    `applicant_notice_releases` row exists for it. Read-only; it moves no decision. **For the integrator / lane b:**
    today's `…/auto/release-notice` refuses a non-decline (409 `NO_AUTOMATED_DECLINE`), so until lane b gives approvals
    a release path the channel reads IN_REVIEW for an automated approval indefinitely — the conservative direction.
    Not exercised end to end here (no automated approval exists on this branch).
17. **The test-only budget override stays** (owner: keep the switch). **The CRM-pull prospect does not need
    adoption** (owner: no — unchanged).

## 7. What was cut

- `e2e_postgres_profile.py` section 4a (channel intake on two origination instances) was not written. The PostgreSQL
  guarantees are documented in DEPLOYMENT-HA-DR §4, and the SQLite concurrency assertions cover the same invariants
  on one instance.
- The AUTO_APPROVE section of `e2e_channel_instant_decision` SKIPs: lane b's `_auto_decision_harness` is not on this
  branch.

## 8. Open questions

Questions 1, 3, 5, 6 and 7 of the first draft were answered by the owner on 2026-12-22 (§6 items 14–17). Still open:

1. Should OFF requests be recorded? (Decision 4.)
2. Is RM_HEAD the right fallback recipient of a `CHANNEL_DUPLICATE` when the matched counterparty has no RM?
3. Lane b: what releases the applicant notice of an automated APPROVAL? (Item 16 holds it until one exists.)
4. Should a prospect dropped for a reason the negative list does not capture (e.g. fraud noted in free text) also stay
   refused on reopening? Today only a current negative-list hit keeps it refused. (Item 15.)

## 9. Proposed CLAUDE.md text

- **A sales channel is an API client, never a person, and its application is a prospect the bank adopts** (Theme I,
  origination `intake/`, counterparty `ChannelIntakeService`, docs/INTEGRATIONS.md §2e).
  - **The door.** A channel delivers only through `POST /origination/api/intake/applications`, a canonical
    `helix.intake/1` envelope.
  - **Who may call it.** Its principal is an `apiclient.<id>` named on the maker-checker `CHANNEL_INTAKE_POLICY/<CHANNEL>`
    (validated at submit, approval and read; shipped OFF). A person or `system.*` is 403.
  - **Idempotency.** It is idempotent on (channel, external ref), with a `ClusterLock` across the counterparty call.
    Every refusal writes nothing.
  - **Documents** go through `storeAsService` (E1 scanned; a quarantined one is NOT_ACCEPTED). They count without a
    person; a person holding `channel-intake-review` may correct a type with a reason (the declared type kept beside it).
  - **The customer** resolves by (channel, customer ref), else exactly ONE identifier match, else a NEW PROSPECT with
    no RM of record. A name-only match never links: it is a `CHANNEL_DUPLICATE` notice. A dropped / discarded prospect
    under the customer ref is reopened as a fresh draft (checks and adoption again), unless the negative list hits now.
  - **Adoption.** A channel prospect is approved only after a bank person holding originate adopts it with a reason.
    The adopter is the maker, so another person approves. The RM arrives only through the ownership handshake.
  - **What the channel sees.** Statuses only, never a negative-list, screening, KYC, eligibility, rating or RM fact.
  - **Bank reads** are person-only behind `channel-intake-review` and on `ApiClientScopes.INTERNAL_ONLY`.
  - Suite: `e2e_channel_intake`.
- **A channel's instant decision runs only the automated lane, and the channel sees only what the applicant would be
  told** (H.7, decision `ChannelDecisionService`, V99.8.210).
  - **The request.** `POST /decision/api/channel-decisions/{ref}`: the channel's principal, and no steering keys.
  - **When it routes.** It routes only when the deal is ready (nine readiness items, each with its source). Then it
    calls `DecisionService.routeAutomatedOnly`, which never routes to people: a REFER leaves routing to the RM
    byte-identical.
  - **Showing an automated outcome.** It is shown only when `AutomatedDeclineNoticeGate.holdReason` would send the
    applicant notice; otherwise the channel sees IN_REVIEW. An automated APPROVAL is held the same way, until a release
    of its notice is recorded. Facts are `APPLICANT_VARS` only.
  - **The record.** Every request is a `channel_decisions` row with latency against the policy's budget; over budget
    changes no outcome.
  - **Never add** a decide or route door for a channel principal.
  - Suite: `e2e_channel_instant_decision`.
