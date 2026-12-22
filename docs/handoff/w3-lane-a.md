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
  - else exactly one identifier match held in the policy's jurisdictions (two or more in scope are 409; a match held
    outside them is never linked and never counted — round-2 fix a-r2-1, §11);
  - else a NEW PROSPECT with no RM of record.

  A replay of the door whose prior resolution can no longer be linked (closed, out of scope, gone) is resolved afresh
  under the same locks (round-2 fix a-r2-2, §11); `INTAKE_NOT_RECEIVABLE` is gone.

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
  - A repeat on the same facts within the repeat window → REFER citing the earlier request (`REPEAT_OF_REQUEST`).
  - Another request for the same deal running on this instance past the gate wait → BUSY, answered IN_REVIEW (§11).
  - Not ready → REFER, nothing routed. Readiness has nine items, each MET / NOT_MET / NOT_STATED with its source.
  - Ready → ONLY the automated lane, through `DecisionService.routeAutomatedOnly`: one guarded line in
    `routeUnlocked` plus one method at the class end, under the credit-route lock.
    - AUTO_DECLINE is the decision of record, delivered by the lifecycle outbox.
    - AUTO_APPROVE (lane b's approving lane, a pack in APPROVE_AND_DECLINE) is the decision of record, delivered the
      same way (`ChannelDecisionService.runLane`); the channel is held from it like a decline (owner decision 16, §6).
    - Anything else is REFER, and routing is left to the RM of record exactly as today.
- **The channel's projection:** statuses only. An automated outcome is shown only when lane b's
  `AutomatedDeclineNoticeGate` would not hold the applicant's notice of it: the gate's verdict on the decision's own
  decided notice (`holdReason`); the gate's decision-row verdict (`applicantHoldReason`) when no notice row states the
  decision; for an approval, `automatedApprovalHold` re-checks it (under review first, then the stating notice's
  verdict or the decision-row verdict); IN_REVIEW while the decision is under review
  (superseded, or an override / appeal OPEN or ROUTED), or when the notice store or the gate cannot be read. A shown
  decline also needs its DECLINE_REASON customer text. Facts are `APPLICANT_VARS` only.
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
| `e2e_channel_instant_decision` (new) | 54 / 0 (AUTO_APPROVE section SKIP at that run; it runs since, §6 item 16) |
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
`vite build` and strict lint (197 files) clean. The automated-approval hold was not exercised end to end at that
point; it is now, by `e2e_channel_instant_decision` §12 on lane b's harness (§6 item 16, §12).

## 5. Independent review

A two-lens review (backend; frontend + tests), each finding checked by a separate verifier before acting.

**Confirmed and fixed (`01429ce`):**

1. *CDD sign-off maker-checker was void for a channel prospect* (its creator is the API client, so "signer ≠ creator"
   always held). Now a channel prospect's CDD sign-off is 403 until adoption, and the adopter counts as the maker
   (the adopter cannot sign off).
2. *Two channels delivering the same PAN / registration number at once could create two prospects on PostgreSQL.*
   Resolution now takes one `KeyedLock.lockAll` over the customer ref and every identifier (sorted).
3. *A per-customer idempotency key replayed an old resolution* (stale negative check). The key is per intake now.
4. *A customer ref matching a DROPPED / DISCARDED prospect re-used it.* The fix of this round made it 409
   `INTAKE_COUNTERPARTY_CLOSED`. **Superseded by owner decision 15 (§6); as shipped:** such a prospect is reopened as
   a DRAFT and the new application attaches to it; the 409 (neutral words) stays only for a customer the negative list
   hits now (a strict read) and for a record that is no longer a prospect. The same rule now also runs when the door
   replays an earlier resolution of an intake ref (§11, a-r2-2).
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
   `holdReason` covers declines; an automated APPROVE is now held by the projection itself (item 16). **Reconciled
   (§10):** lane b's gate now holds approvals too, and the projection defers to it.
10. **p95 load-gate candidate (for lane e):** `POST /decision/api/channel-decisions/{ref}` against the policy budget
    of 5000 ms. Measured here: p50 ≈ 390 ms, p95 ≈ 530–610 ms on SQLite (single-instance, not a load test).
11. **The seeded caps:** 5 documents × 5 MiB = 25 MiB of bytes, which is ≈ 33.4 MiB of base64. That is under the
    gateway's 50 MiB `max-bytes`.
12. **Review-fix choices, each the stricter option:** a channel prospect's CDD sign-off waits for adoption and the
    adopter is the maker; resolution locks every identifier, not just the ref; a closed prospect is refused (409),
    never revived (**superseded by owner decision 15**: reopened, except the two refusals that item names); the card is hidden unless the reader holds `channel-intake-review` (the UI's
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
16. **An automated approval is held from the channel like a decline.** `ChannelDecisionService.automatedApprovalHold`
    DEFERS to lane b's `AutomatedDeclineNoticeGate`, so the channel shows APPROVED exactly when the applicant notice
    would be (or was) sent — except that a decided-notice row that does not state the automated decision is held on
    the channel's side until a person's release, although the gate would send it (fail closed, round 4, a-r4-2; it
    cannot occur on the shipped notice writer, which always states decisionMode and the decision id): IN_REVIEW while the decision is superseded or a reversal is OPEN / ROUTED (`underReview`);
    otherwise the gate's own verdict on the decided notice (`holdReason`, which honours the jurisdiction's
    `holdApplicantWhenAutomated` route flag and a recorded release); with no decided-notice row for the decision, or
    a row that does not state it — an automated decline as well as an approval (round 3, a-r3-1; round 4, a-r4-2) —
    the gate's decision-row verdict
    (`applicantHoldReason`), which holds until a person records a release (the release path records one even with no
    notice row, outcome NO_NOTICE) unless the flag is false. A notice store that cannot be read is told apart from an
    absent row and holds (IN_REVIEW); a gate that cannot be read is IN_REVIEW. With `holdApplicantWhenAutomated=false`
    the approval is shown once decided (the gate does not hold it), never IN_REVIEW forever. Read-only; it moves no
    decision. Lane b's `…/auto/release-notice` accepts an automated approval, so open question 3 is answered (§8).
    **Exercised end to end** by `e2e_channel_instant_decision` §12 on lane b's harness
    (`scripts/_auto_decision_harness.py`): held (IN_REVIEW, the notice's applicant leg HELD, nothing sent), a pack
    signer's release 403, a named person's release 200, then APPROVED with the decision's amount and currency and the
    applicant told; and the flag-false path (APPROVED at once, nothing held). §12 SKIPs only when the harness cannot be
    imported. The no-notice-row branch is not driven live (round 3, §13).
17. **The test-only budget override stays** (owner: keep the switch). **The CRM-pull prospect does not need
    adoption** (owner: no — unchanged).

## 7. What was cut

- `e2e_postgres_profile.py` section 4a (channel intake on two origination instances) was not written. The PostgreSQL
  guarantees are documented in DEPLOYMENT-HA-DR §4, and the SQLite concurrency assertions cover the same invariants
  on one instance.
- ~~The AUTO_APPROVE section of `e2e_channel_instant_decision` SKIPs.~~ **No longer cut:** lane b's
  `_auto_decision_harness` is on this branch and §12 runs on it (held, release, APPROVED, the flag-false path); it
  SKIPs only when the harness cannot be imported (§6 item 16).

## 8. Open questions

Questions 1, 3, 5, 6 and 7 of the first draft were answered by the owner on 2026-12-22 (§6 items 14–17). Still open:

1. Should OFF requests be recorded? (Decision 4.)
2. Is RM_HEAD the right fallback recipient of a `CHANNEL_DUPLICATE` when the matched counterparty has no RM?
3. ~~Lane b: what releases the applicant notice of an automated APPROVAL?~~ **Answered** on the integration branch by
   lane b's release path: `POST /decision/api/decisions/{ref}/auto/release-notice` accepts an automated approval, and
   the channel's projection defers to lane b's gate (§6 item 16).
4. Should a prospect dropped for a reason the negative list does not capture (e.g. fraud noted in free text) also stay
   refused on reopening? Today only a current negative-list hit keeps it refused. (Item 15.)
5. **The refusal's code name** (recorded as open by owner decision 15). A reopening that stays refused answers 409
   `INTAKE_COUNTERPARTY_CLOSED` with neutral words ("cannot be received automatically … the bank will contact the
   customer"), but the code name itself still tells the channel the bank closed that customer (the concern of review
   finding a-governance-4). The same 409 now also answers a door replay whose prior record stays refused (§11,
   a-r2-2). The owner should confirm the name, or rename it to a neutral one (e.g. `INTAKE_NOT_RECEIVED`) — a channel
   contract change.
6. ~~A replay after the record closed.~~ **Answered by round-2 fix a-r2-2 (§11)** under owner decision 15: the door's
   replay re-resolves a prior resolution that can no longer be linked; `INTAKE_NOT_RECEIVABLE` is gone.
7. ~~One in-scope beside one out-of-scope identifier match.~~ **Answered by round-2 fix a-r2-1 (§11):** an
   out-of-scope match is ignored when counting, so the in-scope one links.
8. **AMBIGUOUS is still an existence signal.** Two or more in-scope identifier matches answer the channel 409
   `INTAKE_COUNTERPARTY_AMBIGUOUS` (neutral words), an answer an unknown customer never gets, so a channel that sees it
   learns the bank holds at least two records with that identifier. a-r2-1 removed the out-of-scope route to it; it
   can still arise from two in-scope records (for example a reopened prospect beside a later prospect with the same
   identifier). Kept as the lane designed it (refusing is the conservative act: nothing is linked or created). Should
   it answer like a clean receipt and create a prospect instead, with the ambiguity on the bank's record only?
9. **Not asserted live (round 2).** The BUSY → REPLAYED path of a-r2-3 (a request waiting at the gate while the holder
   decides) and the stale-pack race of a-r2-5 case (1) (the pack changing between the lane's read and the channel's)
   are covered in code but not driven deterministically by a suite (§11). A full-budget BUSY answer IS driven now
   (round 3, a-r3-3: `e2e_channel_decision_safeguards` §1b holds the gate with `X-Helix-Test-Gate-Hold-Ms`).
10. **The channel decision gate is per instance** (§11, DEPLOYMENT-HA-DR §8). Two instances can each run one lane for
    the same deal; the cluster-wide credit-route lock keeps it to one decision. Is per-instance load shedding enough,
    or should the gate become cluster-wide (`ClusterLock`, at the cost of a pooled connection per waiting request)?
11. **Three test-only headers.** `X-Helix-Test-Hold-Ms` (round 2) and `X-Helix-Test-Gate-Hold-Ms` (round 3, a-r3-3)
    sit beside `X-Helix-Test-Budget-Ms` under the same switch (`helix.decision.channel.test-budget-override-enabled`,
    off as shipped, on only in `run-all.sh`); owner decision 17 kept the switch, and each header widens what it admits:
    a capped 15 s pause before readiness is read, and a capped 15 s pause while the per-reference gate is held. Is a
    third header acceptable under the switch, or should the gate hold be a separate switch?
12. **A channel delivery that matches a CLOSED relationship** (round 3, a-r3-5). An identifier match to a counterparty
    whose relationship the bank closed (lifecycle CLOSED) is linked as before and the channel's answer is unchanged
    (the shape of a clean receipt); the bank's record now says so — a `RELATIONSHIP_CLOSED` warning on the intake row
    and `relationshipClosed: true` on `INTAKE_COUNTERPARTY_RESOLVED` and `CHANNEL_INTAKE_ACCEPTED`. What should such a
    delivery do: attach to the closed relationship (today), reopen it, create a new prospect, or be held for a person
    before anything attaches? Whatever is chosen, the channel must learn nothing new.
13. **The no-notice-row case is covered in code only** (round 3, a-r3-1). An AUTOMATED decision with no decided-notice
    row, or with one that does not state it (round 4, a-r4-2), now defers to the gate's decision-row verdict (§6 item
    16), but no shared-stack API can produce such a decision. Should a private-boot suite (lifecycle notices switched off) drive it, or is the code path plus lane b's
    own release-without-notice coverage enough?

## 9. Proposed CLAUDE.md text

- **A sales channel is an API client, never a person, and its application is a prospect the bank adopts** (Theme I,
  origination `intake/`, counterparty `ChannelIntakeService`, docs/INTEGRATIONS.md §2e).
  - **The door.** A channel delivers only through `POST /origination/api/intake/applications`, a canonical
    `helix.intake/1` envelope.
  - **Who may call it.** Its principal is an `apiclient.<id>` named on the maker-checker `CHANNEL_INTAKE_POLICY/<CHANNEL>`
    (validated at submit, approval and read; shipped OFF). A person or `system.*` is 403.
  - **Idempotency.** It is idempotent on (channel, external ref): the local write is one transaction whose first
    statement is the guard key's `KeyedLock` (no lock held across the counterparty call; the counterparty door is
    idempotent on its own guard per intake ref). Every refusal writes nothing.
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
  - **Showing an automated outcome.** It is shown only when `AutomatedDeclineNoticeGate` would send (or sent) the
    applicant notice, for a decline and an approval alike: the gate's verdict on the decided notice, its decision-row
    verdict when no notice row states the decision (fail closed); otherwise, under review or when either cannot be
    read, the channel sees IN_REVIEW. Facts are `APPLICANT_VARS` only.
  - **The record.** Every request is a `channel_decisions` row with latency against the policy's budget; over budget
    changes no outcome.
  - **Never add** a decide or route door for a channel principal.
  - Suite: `e2e_channel_instant_decision`.

## 10. Reconciliation (week-3 fix round, branch `w3fx-a5`)

The fix round's three fixers worked on the lane as reviewed (`b4ab09a`) while the owner answered the open questions on
`22b9746` (§6 items 14–17). This branch merges both; where an owner decision and a review fix disagree, the owner
decision holds.

**Conflicts and how they were resolved:**

- *counterparty `ChannelIntakeService`.* a1's strict negative read, customer digest, canonical jurisdiction and
  out-of-scope rule (a-channelsecurity-3) kept; the lane's reopening kept. Order: a record under the customer ref held
  outside the policy's jurisdictions is never linked or reopened (new prospect, `MATCH_OUT_OF_SCOPE`); a closed one is
  refused when the negative list hits now or it is no longer a prospect, else reopened. A refusal rolls the
  transaction back and is recorded afterwards as `INTAKE_COUNTERPARTY_REFUSED` (SYSTEM, the internal reason
  `NEGATIVE_LIST_HIT` / `NOT_A_PROSPECT`, `appliedNothing`); the channel sees only the neutral 409. The guard summary
  says `reopened=true` on a reopening.
- *origination `ChannelIntakeService`.* a1's transaction shape (no `ClusterLock`; one transaction led by the guard's
  `KeyedLock`) kept, with the lane's type correction under `KeyedLock("channel-intake-doc-type", ref)` as its first
  statement; the policy read moved BEFORE that write transaction (the lane read it inside). The neutral mapping of
  `INTAKE_COUNTERPARTY_CLOSED` (dropped by a1, untouched by the lane, so lost by the auto-merge) restored.
- *docs/INTEGRATIONS.md §2e.* a1's transaction text merged with the owner decisions.
- *`ChannelReceivedCard.tsx`.* a3's declared-by-the-channel source badge, shown-view text and "Existing …" rule kept
  beside the lane's *Correct type* column; the documents line now renders the server's verdict (`complete` / `missing`,
  `data-documents-verdict`), never a client-side recomputation.
- *`frontend/e2e/channel_intake_ui.mjs`.* a3's condition waits and checks kept; the lane's type-correction check
  added; a new check that the card's documents line equals the API verdict.

**Review fixes reshaped by an owner decision:**

- *a-governance-2* (a1: a channel document counts only once a bank person verified it) — **reversed by item 14.**
  `complete` = every required type is met by a document of that type of record (declared or corrected) that the
  integrity gate does not refuse. Kept from a1: an integrity-refused document never meets a type. `needsReview` is
  shown (document ids) and never blocks; `awaitingVerification` is gone. The suites' "verify the documents first"
  setup was removed (`e2e_channel_intake` §5, `e2e_channel_instant_decision` `make_ready`,
  `e2e_channel_intake_safeguards` §3 — which now proves an unverified statement completes the verdict and an EICAR one
  does not).
- *a-governance-4* (a1: a dropped prospect stays refused) — **replaced by item 15** as above.
  `e2e_channel_intake_safeguards` §6 now proves the reopening attaches to the same counterparty with the channel's
  answer shaped as a clean one, and that an out-of-scope record under the ref is never reopened. Open question 5
  records the code-name concern.
- *H.7 approval hold* (lane, item 16) — **defers to lane b's gate**; the lane's own `applicant_notice_releases` read was
  removed from `ChannelDecisionService`.
- *Item 17* — unchanged (the test budget switch and the CRM-pull prospect).

**Merge breaks fixed:** `e2e_channel_decision_safeguards` built its ONLINE policy without the closed scheme list a1
introduced (now `ID.channel_policy(..., True)`, which lists the schemes); `run_regression.py` registers the two new
safeguard suites after `e2e_channel_instant_decision` (no other entry moved).

## 11. Round-2 review fixes (branch `w3fx-a5`, after the owner decisions)

Fourteen verifier findings on the reconciled branch (a-r2-1 … a-r2-14); the behaviour below is as shipped.

- **a-r2-1 — an out-of-scope match never changes the link** (counterparty `ChannelIntakeService`). The door links
  exactly when ONE identifier match is held in the policy's jurisdictions; a match held elsewhere is only listed for
  the bank (`notLinked`, `MATCH_OUT_OF_SCOPE`) and never counted, so one in-scope beside one out-of-scope links the
  in-scope one and the channel's answer has the shape of a clean one. `e2e_channel_intake_safeguards` §5 (the mix) and
  §5b (three deliveries of a held and an unknown customer: the same counterparty each time, the same answer shape, no
  tipping words, the held record byte-identical).
- **a-r2-2 — a door replay whose prior resolution cannot be linked is resolved afresh** (owner decision 15). The door's
  guard used to replay any prior resolution, and refused (`INTAKE_NOT_RECEIVABLE`, "deliver it again", forever) when
  that record had since closed. Now a prior record that is gone, closed, no longer a prospect or out of scope is
  re-resolved under the same `KeyedLock.lockAll`: a customer ref naming a dropped prospect reopens it as a DRAFT
  (`INTAKE_PROSPECT_REOPENED`), a negative-list hit or a non-prospect is the neutral 409 `INTAKE_COUNTERPARTY_CLOSED`,
  and with no customer ref a new prospect is created with the prior record listed for the bank as `RECORD_CLOSED` /
  `RECORD_NOT_HELD`. The guard row is re-bound (`IngestionGuard.rebind`), so the next replay answers the new
  resolution. `e2e_channel_intake_safeguards` §7b.
- **a-r2-3 — read-only answers before the gate** (decision `ChannelDecisionService`). A decision of record (REPLAYED)
  and a repeat on the same facts within the window (`REPEAT_OF_REQUEST`) are answered before the per-reference gate
  and again by a request that could not take it, so a follower of a decided request reads the decision rather than
  BUSY. Not driven deterministically (open question 9).
- **a-r2-4 — the gate wait is bounded.** A request waits at most min(the policy's `decisionLatencyBudgetMs`,
  `helix.decision.channel.gate-wait-ms`, 250) for the gate, then answers BUSY (IN_REVIEW, nothing routed) within its
  budget. `e2e_channel_decision_safeguards` §1b (round 3, a-r3-3: a request holds the gate and the full-budget BUSY is
  measured there).
- **a-r2-5 — the channel cites the lane's own evaluation.** `routeAutomatedOnly` hands back what the automated lane
  evaluated (pack, mode, the `auto_decisions` row and whether it already existed); a REFER cites THAT row
  (`SAME_EVALUATION_AS_RECORDED` when the lane deduplicated onto an earlier one) or states
  `AUTOMATED_LANE_NOT_DECIDING` with the lane's reason (OFF, SHADOW, taken over, not recorded); the facts key is
  recorded only when the lane's pack is the pack the channel read. `e2e_channel_decision_safeguards` §3b (suspend,
  ask, resume, ask: the second cites the first evaluation, with no SUSPENDED reason).
- **a-r2-6 — the decision safeguards prove the race.** §5 holds three requests at the gate (test-only
  `X-Helix-Test-Hold-Ms`) while five more arrive: one decision, one AUTO_DECLINE row, every other row REPLAYED or BUSY,
  at least one follower REPLAYED, none `NO_DECISION_OF_RECORD`, the figures byte-identical; `history()` /
  `auto_rows()` in `e2e_channel_instant_decision` are strict (a failed read stops the suite).
- **a-r2-7 — the decision safeguards' policy lists its schemes** (fixed at reconciliation, `8da8c4c`; no other suite
  delivers a scheme under a policy without one).
- **a-r2-8 — docs.** `ChannelIntakePolicy` (the budget caps the gate wait), INTEGRATIONS §2e, DEPLOYMENT-HA-DR §4 / §8.
- **a-r2-9 — the CHANNEL_INTAKE_POLICY form** edits `schemes` (optional tags; empty = the channel sets none).
- **a-r2-11 / a-r2-12 — the Received-via card says what the channel was answered.** An ERROR row (routing unavailable
  or failed, answered a neutral 502) reads UNAVAILABLE, never REFUSED; OFF and other recorded refusals stay REFUSED; a
  BUSY row shows the IN_REVIEW it recorded. TONE_TABLE: ERROR bad, BUSY info, OFF neutral (`REPEAT_OF_REQUEST` is a
  REFER's reason, not a status). Not driven by a browser check (an ERROR row needs a routing outage).
- **a-r2-13 — kept, with the reason.** The CRO and the policy officer reach Channel Intake through role-scope.ts's
  see-all escape (invariant 1: nothing is hidden from a see-all role or an identity whose roles are all unmapped), as
  they reach every other action-gated screen (Quick decision, Data protection, Branding, API usage). They meet one
  refusal notice (`channel_intake_ui.mjs` §6). A per-screen exception to the escape would be a new navigation rule
  for one screen; the comment in role-scope.ts records the choice. Placement, the nav baseline and the browser check
  are unchanged.
- **a-r2-14 — fixture B's PAN** takes all eight digits of the run id.


## 12. Test-honesty fixes (branch `w3fx-a5`, the four channel suites)

Ten findings on the suites themselves (a-testhonesty-1 … 9, 12); no service code changed.

- **An abort is a FAIL** (a-testhonesty-1). `e2e_channel_intake.finish(main, *modules)` runs every channel suite: an
  abort from any helper (this suite's or a fixture's `must`, the client registration's `sys.exit`, the knowledge
  harness's `Abort`, an unexpected exception) prints a FAIL line, the PASS / FAIL totals are summed over the suite and
  its fixture modules, and the exit is non-zero. Before, a refused setup step after a few PASS lines exited 0.
- **Nothing-written checks can fail** (a-testhonesty-2, 3). `counts()` is strict (every read 200 and a list) and
  compares documents by the newest stored id (the DMS list without a subject is pinned at its newest 200 rows).
  `e2e_channel_instant_decision` snapshots the whole workflow view (instance, every stage's status, completion,
  attribution and block, every transition) before a REFER / SHADOW / kill-switch ask and compares it after; the
  approval-queue read is strict and the lane's REFER row must exist before "not duplicated" is compared.
- **Every refusal is checked for what it wrote** (a-testhonesty-4): a facilityType outside FACILITY_TYPE and an
  ORIGINATION_APPLICATION-required field (collateralValue) are 400s naming them, counts unchanged; §7's
  COUNTERPARTY_ONBOARDING refusals are wrapped in counts() and compared as whole bodies.
- **Every channel answer is status-only** (a-testhonesty-5): each POST answer and GET status read is checked for exactly
  the documented keys, a governed status, facts within APPLICANT_VARS and no internal word. The governed
  `customerReasonText` is set aside before the word scan (it is the bank's chosen wording, which may use any word).
- **Owner decision 16 end to end** (a-testhonesty-6), `e2e_channel_instant_decision` §12 on lane b's approval lane: an
  APPROVE_AND_DECLINE version of the suite's OWN pack line (its DECLINE_ONLY versions listed the approving scheme, so
  the rollout order holds without a second preview), an intake deal with every approval evidence item (CDD signed
  off by a second person, a scheme-scoped ELIGIBILITY_POLICY), an applicant preference so the decided notice has a leg
  to hold: AUTO_APPROVE, the channel IN_REVIEW with the reference only while the notice is HELD, a pack signer's
  release 403, a named person's release 200, then APPROVED with the decision's amount and currency and the
  applicant told; with `holdApplicantWhenAutomated` false on LIFECYCLE_APPROVED the channel reads APPROVED at once.
  SKIPPED only when `_auto_decision_harness` cannot be imported (it is on this branch, so §12 runs).
- **The internal-only doors are named** (a-testhonesty-7): each channel-token probe must be the gateway's
  `SCOPE_REFUSED … is internal to the platform (<pattern>)` (or, for /route and /decide, `… outside this API client's
  scopes`), never a service's own 403; registering an API client with each of the seven channel INTERNAL_ONLY scopes
  is 400 and never reaches the queue.
- **Cleanup recovers and is checked** (a-testhonesty-8, 12): `lift_switches` approves a pending resumption rather than
  filing a second (409) and reads the control state back; each moved master (CHANNEL_INTAKE_POLICY, NOTIFICATION_ROUTE
  LIFECYCLE_DECLINED / LIFECYCLE_APPROVED, FIELD_POLICY) is checked against its snapshot; the run's NEGATIVE_LIST watch
  entries are retired as a never-matching version (the master engine has no retire act, and the negative check reads
  every ACTIVE record whatever its payload says), as are the eligibility policy and applicant preferences.
- **BRANCH is the default channel** (a-testhonesty-9): the API read says BRANCH is the only `default: true` value and the
  only `isDefault` on the wire; the browser suite reads the New-deal Channel select's value (BRANCH / Branch).
- **Owner decisions 14 and 15** beyond 608bc8e: the type correction's refusals (no X-Actor, blank reason, unknown type,
  the channel token, a SERVICE / AI_AGENT principal, a person without the role) write nothing, and the success moves
  the verdict and the stored type but never the application; a dropped OBLIGOR re-delivered under its customer ref is
  the same neutral 409 body as the negative-list hit (`INTAKE_COUNTERPARTY_REFUSED` NOT_A_PROSPECT on the bank's
  record, nothing reopened).

Left as is at the time: `channel_intake_ui.mjs` fixture B's NEGATIVE_LIST entry was not retired (retired since, round 3
a-r3-8, §13); the run_regression timeout rule is unchanged (the instant suite is estimated well under 900 s; lane b's 1800 s rule for
e2e_auto_decision_approve edits the same line).

## 13. Round 3 (integrator)

Ten verifier findings (a-r3-1 … a-r3-10) and the two partly resolved items (a-r2-10, a-testhonesty-7), on branch
`w3fx-a5`. No migration; `ApiClientScopes` unchanged.

- **a-r3-6 / a-testhonesty-7 — the registration probe names the entry the server names** (`8bc76a0`).
  `ApiClientService` names the FIRST overlapping `INTERNAL_ONLY` entry (`ApiClientScopes.internalOverlap`), which for
  the type door is the earlier `POST|PUT|PATCH|DELETE /origination/api/applications/lifecycle/**`. `e2e_channel_intake`
  §5 now reads `INTERNAL_ONLY` from `ApiClientScopes.java` in its own order, ports `internalOverlap`, and for each of
  the seven channel scopes asserts 400, a message naming exactly that first entry, and nothing queued (plus a check that
  the list was read and holds the seven). The test changed, not the scope order. No other suite probes registration
  this way; the gateway probes already resolve each path to its own entry.
- **a-r3-1 — an automated decision with no decided-notice row** (`91702e3`). It now goes through
  `automatedApprovalHold`, so lane b's `applicantHoldReason` (the decision row: under review, the route flag, a recorded
  release) decides — for a decline as well as an approval. `decidedNotice` tells an unreadable notice store (held,
  IN_REVIEW, logged) apart from an absent row. Checked against lane b: with the flag true the case holds until a person
  releases it, and the release path records a release with no notice row (outcome NO_NOTICE), so it is never IN_REVIEW
  forever; with the flag false it is shown once decided. **No e2e case:** on the shared stack the decided notice is
  recorded in the decision's own transaction, so an AUTOMATED decision without one needs a private decision-service
  with lifecycle notices switched off or a notice that cannot be built, and no API produces either. Open question 13.
- **a-r3-2 / a-r2-10 — the handoff** (this commit). §6 item 16 and §7 now say §12 runs on lane b's harness and asserts
  held, the signer's 403, the release, APPROVED and the flag-false path, SKIPping only on ImportError; §4, §8 items 9
  and 11 and §12's last paragraph were brought up to date.
- **a-r3-3 — a full-budget BUSY is driven and measured** (`10f2da8`). New test-only header `X-Helix-Test-Gate-Hold-Ms`
  (same switch as the other two, capped at 15 s) pauses a request WHILE it holds the per-reference gate.
  `e2e_channel_decision_safeguards` §1b holds the gate for 8 s on a fresh deal and asks once more with the policy's own
  budget: that request is answered first, BUSY, IN_REVIEW, within its full budget (≥ 1000 ms); at least one
  full-budget BUSY row must exist or the check FAILs; the deal has no decision and one evaluation. §11's "a-r2-4 … §1"
  now lives in §1b. Open question 11 records the third header.
- **a-r3-4 — the first classification survives a null** (`20baab1`): `containsKey`, not `putIfAbsent`. On the intake
  path the classified type is never null, so no live case can drive it; the stored map keeps nulls, so the guard holds
  across reloads.
- **a-r3-5 — a match to a CLOSED relationship** (`54a35f1`). The behaviour and the channel's answer are unchanged (it
  still links). The bank's record says so: counterparty's resolution carries `relationshipClosed`, the intake row gets
  a `RELATIONSHIP_CLOSED` warning naming the counterparty, and `INTAKE_COUNTERPARTY_RESOLVED` /
  `CHANNEL_INTAKE_ACCEPTED` carry `relationshipClosed: true` (absent on a clean delivery). `e2e_channel_intake_safeguards`
  §5c closes a counterparty, delivers under its PAN and checks the link, the warning, both events, the clean shape and
  no tipping words; INTEGRATIONS §2e says the same. Open question 12.
- **a-r3-7 — every restore step survives any exception** (`c7503ae`). `CI.restore_step` runs a step whatever failed
  before it: a must()'s SystemExit is passed (that must already counted its FAIL), and any other exception (a URLError,
  a socket timeout, a KeyError in a helper) becomes a FAIL check, so every later restore and its readback still run. Used in all four channel suites' `finally` blocks, per key inside
  `retire_watch_entries`, `retire_preferences` and `lift_switches`.
- **a-r3-8 — the browser fixture's watch entry is retired** (`264c5b1`). Fixture B's `finally` approves a
  never-matching, inactive version of `ui-chi-<RUN>` and reads every NEGATIVE_LIST record; the suite FAILs unless the
  retirement landed and no record carries the name. The screen's HIT checks read the intake's recorded result, so the
  retirement does not change them.
- **a-r3-9 — no type correction on a refused document** (`b9092e1`). On the Received-via card, *Correct type* on a
  NOT_ACCEPTED document is a blocked GateButton with the reason printed before the click ("A document the integrity
  check refused never meets a required type; ask the channel to send it again."). UI only; the endpoint is unchanged.
  The browser suite's negative-list intake now carries an EICAR document beside its statement and checks the refused
  row is blocked with that reason and the accepted row is open.
- **a-r3-10 — the workflow snapshot compares real fields** (`d16dbcd`). `wf_state` snapshots the instance's
  `applicationReference`, `currentStageKey`, `status`, `completedAt`, `slaBreached`, `lastEvidenceAct`,
  `lastEvidenceAt`, and each stage's own fields; a key the view does not answer is a FAIL, not a None compared with a
  None. (`status` and `attributedTo` are entity fields — `WorkflowInstance.status`, `WorkflowStageState.attributedTo` —
  so they stay.)

**New open questions:** §8 item 12 (what a channel delivery for a CLOSED relationship should do, a-r3-5) and item 13
(whether a private-boot suite should drive the no-notice-row case, a-r3-1); item 11 now asks whether a third test-only
header is acceptable under the switch (a-r3-3). Each fix took the conservative option where no owner decision settled
it: the channel's answer is unchanged everywhere, the closed relationship is recorded only on the bank's record, and an
unreadable notice store holds.

## 14. Round 4 (integrator)

Seven verifier findings (a-r4-1 … a-r4-7) and the partly resolved a-r2-10, on branch `w3fx-a5`. No migration;
everything the channel sees is byte-identical.

- **a-r4-1 / a-r2-10 — the handoff matches the code.** §1 lists AUTO_APPROVE among the H.7 outcomes (held from the
  channel like a decline, owner decision 16) and states the projection rule as it is: the gate's verdict on the decided
  notice, the decision-row verdict (`applicantHoldReason`) when no row states the decision (and for an approval
  always), IN_REVIEW under review or when the notice store / gate cannot be read. §11's a-r2-4 bullet points at
  `e2e_channel_decision_safeguards` §1b, where the full-budget BUSY is measured.
- **a-r4-2 — a notice that does not state the decision fails closed** (`26fab14`). `ChannelDecisionService.statesDecision`
  (a held event, `decisionMode` AUTOMATED, the dedupe key naming this decision) is the one test, used by
  `automatedApprovalHold` and by the projection: an automated DECLINE whose notice row exists but does not state it now
  goes through `automatedApprovalHold` too (the decision-row verdict), as INTEGRATIONS §2e already said. Every other path
  is unchanged. The class and projection Javadoc cover the no-row and non-stating cases. Not driven live: the shared
  stack always writes `decisionMode` and the `decision:<id>` key on the decided notice (as a-r3-1, open question 13).
- **a-r4-3 — the clean delivery's events are counted** (`5725fb7`). `e2e_channel_intake_safeguards` §5c binds the clean
  delivery's `CHANNEL_INTAKE_ACCEPTED` and its `INTAKE_COUNTERPARTY_RESOLVED` (by intake ref) and requires exactly one of
  each before asserting neither carries `relationshipClosed`; a failed audit read is a FAIL.
- **a-r4-4 — the card keys on the live integrity state** (`2742136`). origination's verdict read keeps each document's
  `verdict` (recorded at intake, what the channel was told) and adds `liveVerdict` / `liveRefusal` from the very
  integrity read `documentsVerdict` counts (`refusalOf`: one helper for the intake record, the verdict and the live
  state). The Received-via card keys the Accepted chip and *Correct type* on `liveVerdict` (Not stated → blocked with
  its reason) and, when it differs, shows "The channel was told <chip> at intake …". The channel's receipt, status read
  and delivery answer are unchanged. `e2e_channel_intake_safeguards` §3 checks the quarantine both ways; new §3b
  delivers a statement with an incremental-update revision (served, an advisory finding), has `credit.ops` REJECT it on
  that finding, and checks `verdict` RECEIVED / `liveVerdict` NOT_ACCEPTED with the reason, the verdict no longer
  complete, and the channel's receipt documents exactly as told. The other direction (a NOT_SCANNED quarantine a person
  ACCEPTS) is not driven: the shared stack runs the built-in scanner, which always runs, and an EICAR match can only be
  rejected; `e2e_document_integrity` drives that disposition on its private stack. Not changed: the Channel Intake
  register's "n of m accepted" still counts the intake-time verdicts.
- **a-r4-5 — a refused revocation is a FAIL** (`5fa4a2f`). `CI.revoke` checks the answer is 200 for every client the run
  registered (`CI.client` records it once its registration is approved); a client the run never registered (its setup
  already failed) has nothing to revoke and is not a second FAIL. The browser suite's fixtures A and B print a `REVOKE`
  line that `channel_intake_ui.mjs` checks.
- **a-r4-6 — §13's a-r3-7 bullet** says what `restore_step` does: a must()'s SystemExit is passed (already counted), any
  other exception is a FAIL check.
- **a-r4-7 — header text is matched case-insensitively** (`a9ec57a`). `styles.css` uppercases `th` text, so the
  register's thead innerText reads NEGATIVE CHECK / WARNINGS; the check is `/…/i` like the pipeline's `/Channel/i`. A
  sweep of this suite and the other week-3 browser suites (arabic_rtl_ui, auto_decision_quote, auto_decision_ui,
  auto_decision_monitoring, individuals_ui, stackfree_individuals, stackfree_islamic_finance) found no other
  case-sensitive match of mixed-case text against CSS-uppercased header, eyebrow or badge text read through innerText
  (the rest read textContent, KeyValue keys, cells, notices or text already upper-case in the source).

## 15. Round 4 follow-ups (integrator)

- **The register counts live** (verifier's low item after round 4). `GET /origination/api/intake` now returns each
  document's `liveVerdict` / `liveRefusal` beside the intake-time `verdict`, through the same `refusalOf` read the
  documents verdict counts (`liveRefusals`), and the Channel Intake register's Documents column counts on the live
  state, naming the count when received if a person's disposition has moved it since. The channel's own reads are
  unchanged. `e2e_channel_intake_safeguards` §3b asserts the register after the rejection.
- **Wording.** §1, §6 item 16, §9 and the `ChannelDecisionService` Javadoc now say that for an approval
  `automatedApprovalHold` re-checks (under review, then the stating notice's verdict or the decision-row verdict), and
  that a decided-notice row that does not state the automated decision is held on the channel's side until a release
  (fail closed, a-r4-2) although lane b's gate would send it.
