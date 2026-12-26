# Week U3, lane a: the bank's own application page (first-party channel PORTAL) — handoff

Branch `claude/ubi-u3-a-customer-portal`, cut from `669c599a` (`product/base`). The lane depends on no other lane.
Tier 1 (items 1–8) and Tier 2 (items 9–11) are built and verified. Tier 3 (items 12–13) is cut; §7 says why and what
must follow.

**No switch ships ON.** `CHANNEL_INTAKE_POLICY/PORTAL` is seeded OFF, with no principal, no jurisdiction, and
`illustrative: true`. With the shipped CAPTCHA provider `none` the page stays closed even once a bank enables the
record (`PORTAL_CAPTCHA_NOT_CONFIGURED`); there is no "run without a CAPTCHA" setting. No migration, no new HTTP
client, no model call site, no ProtectedAction, no new master type.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1 The first-party channel | helix-common `ingest/ChannelIntakePolicy.java` (after `TYPE`; rules in `problems`) | `PORTAL`, `FIRST_PARTY_PRINCIPAL = "apiclient.portal.first-party"`, `isFirstParty(channel)` (exact, after strip). For key PORTAL: `instantDecision` true refused; `principals` empty or exactly the first-party principal; `intakeEnabled: true` requires it; `schemes` must be empty. Every other key refuses the first-party principal. The principal contains a dot, so no API client id can produce it. |
| 1 Seeds | config `seed/ChannelIntakeSeeder.java` (after the CHANNEL values; after the per-channel loop) | `CODE_VALUE/CHANNEL` gains `PORTAL` ("Bank's application page", sortOrder 4, not default). `CHANNEL_INTAKE_POLICY/PORTAL` seeded absent-only: the loop's payload with `principals` / `jurisdictions` empty, `illustrative: true`, OFF, validated by `problems("PORTAL", …)` before `seedIfAbsent` (a refusal logs and leaves it absent). |
| 2 No one else acts as PORTAL | origination `intake/ChannelIntakeService.java`; `service/OriginationService.java` (in `createApplication`, before `requireActiveChannel`); `frontend/src/pages/Deals.tsx` | The HTTP intake refuses `vendor: PORTAL` 403 `PORTAL_FIRST_PARTY_ONLY` right after the vendor is read, before the policy is read. Package-private `intakeFirstParty` runs the same steps as the first-party principal and refuses any other vendor. The receipt answers a first-party channel with the unknown-ref `NOT_FOUND` words; `receiptFirstParty` is the in-process read. A person's create naming PORTAL is 400 `PORTAL_CHANNEL_RESERVED`, only when `!fromIntake`. The New-deal channel select drops PORTAL. |
| 3 The door | origination `intake/PortalApplicationService.java`, `intake/PortalApplicationController.java` | `GET /api/portal/applications/form`, `POST …/captcha {token}`, `POST /api/portal/applications` (closed body, `X-Captcha-Token`), `POST …/status {token}`. Token: 43 base64url characters; external ref `PA-` + the first 32 hex of SHA-256(`helix.portal-application/1|` + token); never stored, logged or echoed. Order: shape → policy (strict; closed = 409 `PORTAL_APPLICATIONS_CLOSED`, outage 502) → `captcha.required()` (409 `PORTAL_CAPTCHA_NOT_CONFIGURED`) → `captcha.check` (`CAPTCHA_*` kept, re-worded) → the intake. `payloadDiffers()` and the thrown 409 both map to 409 `INTAKE_PAYLOAD_DIFFERS`; the replay's view is never returned. Status uses the reduced check (held, valid, naming the principal; intake may be OFF), else the generic 404. The applicant's view: `{applicationRef, status, documentsRequired, documents:[{declaredType, status}], receivedAt}` (receivedAt to the millisecond). The door never reads X-Actor; the audit actor is the first-party principal. Facility types withheld to nothing refuse every type. |
| 4 Self-asserted identifiers never link | counterparty `service/ChannelIntakeService.java` (dedup loop; customer-ref check) | A first-party resolve with a customer ref is 400. In the dedup loop, every identifier match for a first-party resolve goes to `notLinked` `SELF_ASSERTED_IDENTIFIER` (always a new prospect, one answer shape); for any resolve, a first-party prospect nobody adopted goes to `notLinked` `SELF_ASSERTED_UNADOPTED` (never in scope, never counts toward AMBIGUOUS). Not in `notLinkable`, so a retry of the same tracking code resolves to its own prospect. |
| 5 Gateway prefix | gateway `AuthGlobalFilter.java`; new `src/test/…/PortalPathTest.java` | `PORTAL_APPLICATION_PREFIX = "/origination/api/portal/applications"` (exact path or followed by `/`). `isNormalPortalPath(raw, prefix, exactAllowed)`: the exact submit path is normal for the application prefix; the counterparty prefix's cases are unchanged. X-Actor and Authorization stripped as for the RFI portal. `/origination/api/portal/applicationsX` and other `/origination/api/portal/*` paths never enter the branch. Javadoc updated. |
| 6 The page `#/portal/apply` | `frontend/src/App.tsx` (`detectPortalApplication`, `PortalApplicationShell`, three-shell hash rule), `api.ts` (`portalApplication`, after the `portal` client), new `pages/PortalApplication.tsx` | Its own external shell, no identity. Two modes, Apply and Check an application, both kept mounted. Token drawn with `crypto.getRandomValues` at the first send and frozen with the body; an edit starts a new one, and a send whose body or check answer an edit made stale is discarded. Continue → Send application. The receipt shows the code once (Copy, "I have kept it"); never in the URL, hash or storage. A refusal is its sentence. A failed form read offers Try again. |
| 7 Suites | `scripts/e2e_portal_application.py` (registered after `e2e_channel_decision_safeguards`); `frontend/e2e/portal_application_ui.mjs` (stack-free); `e2e_channel_intake.py` (channel list), `e2e_base_posture.py` (PORTAL in the loop) | §4. |
| 8 Docs | `docs/INTEGRATIONS.md` §2e | PORTAL in "Channel vocabulary"; a "**The bank's own page (U3a).**" paragraph after "BRANCH has no policy."; `* /origination/api/channel-intake/**` in the internal-only list. |
| 9 Missing documents later | origination `ChannelIntakeService.moreDocumentsFirstParty`, `PortalApplicationService.moreDocuments`; `POST /api/portal/applications/more-documents`; the page's Missing documents panel | `{token, documents}` + `X-Captcha-Token`, closed keys, steps 1–4 of the submit. OCR languages read before the transaction. Then ONE transaction whose first statement is `lockAll` of `portal-application-documents/<external ref>` and `channel-intake-doc-type/<application ref>` (the reviewer's type-correction key; review fix, §5). Inside: re-read the row (it must still name that application), application INTAKE and view INFORMATION_REQUIRED (else 409 `PORTAL_DOCUMENTS_NOT_EXPECTED`), each type still required (400 `PORTAL_DOCUMENT_NOT_REQUIRED`), held + new ≤ `maxDocuments` (409 `PORTAL_DOCUMENT_CAP`). Stored through the intake's upload path, appended `receivedLater: true`. |
| 10 The bank's posture read | origination new `intake/PortalPostureController.java` (`GET /api/channel-intake/portal-posture`, X-Actor, `channel-intake-review`, a person), `ChannelIntake.tsx` card; `screens.ts` description; helix-auth `ApiClientScopes.INTERNAL_ONLY` (`* /origination/api/channel-intake/**`) | pageState OPEN / CLOSED, policyState ABSENT / INVALID / OFF / PRINCIPAL_NOT_NAMED / ON, closedReason (the CAPTCHA reason when the provider is none), channelCodeActive, captcha {provider, required} and the policy's facts. PORTAL rows in the register carry a "Self-asserted identity" chip. |
| 11 Rate limit | suite B16 | A second private gateway with capacity 5 and refill 0.01/s: the sixth anonymous request is 429 `RATE_LIMITED` with `Retry-After`, and nothing is written. No code change: the existing `RateLimitFilter` covers the prefix. |

## 2. Commits

Oldest first, on the cut `669c599a`:

- `531234f` U3a: the first-party channel PORTAL, its anonymous door and the identifier rules
- `ca78514` U3a: e2e_portal_application, and the channel-list pins name PORTAL
- `5149bca` U3a: the bank's application page #/portal/apply in its own external shell
- `06d55c2` U3a: the applicant's time is stated to the millisecond; suite fixes from its first run
- `7eae199` U3a: the page shows a refusal as its own sentence; stack-free browser suite portal_application_ui
- `b514585` U3a: INTEGRATIONS §2e — the bank's own application page (PORTAL)
- `6f9197d` U3a Tier 2: later documents, the bank's posture read, rate-limit case
- `127be20` U3a: the posture names OFF before a missing principal
- `1bf96f1` U3a: review fixes — more-documents takes the type-correction lock, the page keeps its state
- `02215f5` U3a: handoff draft (verification pending)
- `2f832ca` U3a: the portal's external ref is built by format, as lane d's reference is
- `5afbdb7` U3a: the posture card stays off for a reader the register refuses
- This handoff, the last commit on the branch.

No fix commit was named by the integrator; none was merged.

## 3. Migrations

None, on either line of any service. Block 460–469 is unused and is lost. Seeder `@Order(44)` was not used (the PORTAL
records go in the existing `ChannelIntakeSeeder`).

## 4. Verification

All on JDK 21 (`-Dmaven.compiler.release=21` on the command line only).

**Build and unit tests.** `mvn -DskipTests clean package`: OK (twice: once before the mutation stack, once after the
mutations and before the regression stack, so no mutated bytes could survive). Gateway and helix-auth unit tests
(`mvn -q -pl gateway-service,helix-auth -am test`): OK; `PortalPathTest` 4/0, `PathNormalFormScopeTest` 6/0.

**Fresh stack** (`HELIX_DATA_DIR=/home/user/helix-data-u3a-reg`, `bash scripts/run-all.sh`, seeders settled):
- `e2e_base_posture --live` first, on the untouched stack: **32 passed, 0 failed** (reference 31; +1 is the PORTAL
  record in the CHANNEL_INTAKE_POLICY loop).
- `python3 scripts/run_regression.py`, alone on that stack: **257 suites, 20,743 passed, 1 failed, 5,920 s**, at
  `02215f5` (reference: 256 suites, 20,639 passed, 0 failed). +1 suite and +104 assertions are
  `e2e_portal_application`.
  - The one failure was this lane's: `e2e_llm_cassette` 14/1, "every one of the 45 generator prefixes is governed by
    the normaliser" — the `"PA-" +` external-ref generator. Fixed in `2f832ca` (built with `String.format`, as lane
    d builds `AAC-`; the ref never reaches a prompt) and re-run alone: **15 passed, 0 failed**;
    `e2e_portal_application` re-run alone after it: **104 passed, 0 failed**. So the branch tip is 257 suites,
    20,744 passed, 0 failed by those two re-runs; the full regression was not repeated.
- The lane's own and neighbouring suites in that run: `e2e_portal_application` 104/0, `e2e_channel_intake` 144/0,
  `e2e_channel_intake_safeguards` 83/0, `e2e_channel_instant_decision` 131/0, `e2e_channel_decision_safeguards` 42/0,
  `e2e_customer_portal` 63/0, `e2e_security_extras` 86/0, `e2e_smoke` 549/0.

**Frontend.** `npm ci`, `npx tsc --noEmit -p .`, `npx vite build`: OK. `ui-contract-lint --strict` on
`PortalApplication.tsx`, `App.tsx`, `Deals.tsx`, `ChannelIntake.tsx`: 0 violations. Every selftest passed (case,
export, i18n, lint, nomenclature, rtl, screens, session, work, workbench). Against `npm run dev` and the regression
stack: `browser_smoke` 86/0; `ui_contract_sweep` 2,945 assertions, 0 failed (re-run after the last fix);
`ui_chains` 129 pass, 0 fail, 4 skip (the suite's own skips); `channel_intake_ui` **58/0** — its first run was 57/1:
a reader without `channel-intake-review` saw two refusal notices (the new posture card's and the register's); fixed in
`5afbdb7` (a refused posture read drops the card) and re-run; `portal_application_ui` (stack-free) **36/0**
(minimum 25). Browser suites are not in `run_regression.py`. `rtl_ltr_parity` was not run (exits 2 on this
environment, as on the cut).

**Static guards.** `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`,
`check_masters_catalogue`, `airgap_check` (23 checks), `gen_http_client_inventory --check`: all pass.
`check_client_content.py` (base mode, hard): 0 hits; the commit-message check: 0 hits.

**Not run:** `e2e_postgres_profile` (the lane adds no migration; the integrator runs it once after the merge).

### Mutation proofs

Each planted alone in the source, the affected modules rebuilt and their shared services restarted (a rebuilt jar is
never left under its running JVM), `e2e_portal_application` run, then reverted, rebuilt and restarted. Every one
failed the suite; the check named is the first that failed.

| # | Line reverted (guard removed) | Where | Check that failed |
|---|---|---|---|
| 1 | `if (ChannelIntakePolicy.isFirstParty(channel))` → `if (false)` before `PORTAL_FIRST_PARTY_ONLY` | origination `ChannelIntakeService.intake` | A4 "an API client delivering vendor PORTAL is 403 PORTAL_FIRST_PARTY_ONLY" (OFF and ON) |
| 2 | `captchaGate.getObject().check(token, answer)` skipped | `PortalApplicationService` | B3 "no answer: 400 CAPTCHA_REQUIRED", malformed / wrong / other code's / spent answer, and "nothing was written by any refusal" |
| 3 | the first-party branch of the dedup loop → `if (false)` | counterparty `ChannelIntakeService` | B10 "typing an existing obligor's identifiers is a NEW prospect", "two obligors sharing the typed set: … never AMBIGUOUS" |
| 4 | the unadopted rule → `if (false && …)` | the same | B11 "an ONLINE delivery with the first set links to the ONE real obligor (not AMBIGUOUS)" |
| 5 | the unadopted rule moved into `notLinkable` | the same | B6 / B7 "one application and one prospect were made" (a retry made a second prospect) and the register's `SELF_ASSERTED_UNADOPTED` |
| 6 | the prefix widened to `/origination/api/portal/` | gateway `isPortalApplicationPath` | B1 "`/origination/api/portal/xyz`, `…/applicationsX`, `%61pplications` are 401 token-less (outside the prefix)" |
| 7 | the prefix test → `return false` | the same | B1 "the form read is 200 token-less", the non-normal-path 400s, B3's CAPTCHA codes |
| 8 | the page puts the code in the status URL | `api.ts` `portalApplication.status` | browser "status sends the code in the BODY, never the URL" |
| 9 | the PORTAL `instantDecision` rule → `if (false)` | helix-common `ChannelIntakePolicy.problems` | A2 "the validator refuses PORTAL with an instant decision (400, naming the rule)" |
| 10 | `!fromIntake &&` dropped from `PORTAL_CHANNEL_RESERVED` | `OriginationService.createApplication` | B4 "a forged X-Actor and a garbage bearer are stripped: 200 RECEIVED" (every portal submit refused 400) |
| 11 | `payloadDiffers()` → the replay view returned | `PortalApplicationService.submit` | B6 "the same code with another body is 409 INTAKE_PAYLOAD_DIFFERS", "carries none of the replay view's keys" |
| 12 | the PORTAL `schemes` rule → `if (false)` | helix-common `ChannelIntakePolicy.problems` | A2 "the validator refuses PORTAL with a scheme tag" |
| 13 | `rest.isEmpty() → false` kept for the application prefix | gateway `isNormalPortalPath` | A3 / A5 / B3 / B4: the exact submit path gets "Malformed portal path" 400 instead of its own answer |
| 14 | the "type still required" check → `if (false)` | origination `moreDocumentsFirstParty` | B14 "a type not missing is 400 PORTAL_DOCUMENT_NOT_REQUIRED, nothing written" |
| 15 | the INFORMATION_REQUIRED check → `|| false` | the same | B14 "once RECEIVED, a further upload is 409 PORTAL_DOCUMENTS_NOT_EXPECTED" |
| E | the page's edit-generation check on the check answer removed | `PortalApplication.tsx` | browser section E "an edit while a send is in flight is never sent stale" |

**Not provable here:** the more-documents `lockAll` (R1). On SQLite KeyedLock is a no-op beside the single writer, so
removing either key changes no observable result; the PostgreSQL two-instance case is a follow-up (§7).


## 5. Independent review

Workflow run `wf_9424fde2-ea4`: a backend lens, a frontend lens and a test-honesty lens, each followed by an
adversarial verifier.

| # | Lens | Finding | Verdict | Fix |
|---|---|---|---|---|
| R1 | backend | more-documents and the reviewer's `correctDocumentType` could interleave: the late upload took only `portal-application-documents`, the correction only `channel-intake-doc-type`. | CONFIRMED | The application ref is read first in its own transaction; the write's first statement is one `lockAll` of both keys, and the row is re-read and must still name that application (`1bf96f1`). |
| R2 | frontend | Switching to Check an application unmounted Apply and lost the receipt (the only showing of the code). | CONFIRMED | Both modes stay mounted in `hidden` wrappers; browser case "tab switch keeps the receipt". |
| R3 | frontend | An edit while a send was awaiting the check question could send a stale body or answer. | CONFIRMED | An edit generation bumped on every edit, file pick and type change; a send whose generation moved is discarded; browser section E (slow check question). |
| R4 | frontend (nit) | A failed form read had no retry. | CONFIRMED | "Try again". |
| R5 | test-honesty | B13 compares two 404s. | REFUTED | The private origination points at the shared risk / decision services, so the figures are real reads. |
| R6 | test-honesty | A4's receipt read used a never-delivered ref, so it could not distinguish the first-party receipt guard. | CONFIRMED | Part B reads a REAL PORTAL external ref on the private origination as the portal's own principal (same words as an unknown ref) and as a vendor client. The vendor case is refused by the policy's own admission before the guard, so it shows only that a vendor reads nothing; the first-party-principal case is the one that singles out the guard. |
| R7 | test-honesty | The B10 obligor snapshot was not re-checked after B11 / B12. | CONFIRMED | Re-checked at the end of Part B. |
| R8 | test-honesty | The browser RECEIVED check was too weak. | CONFIRMED | Scoped to `[data-check-mode]`. |
| R9 | test-honesty | The form's lists were not checked. | CONFIRMED | Browser check of the jurisdiction list. |
| R10 | test-honesty | The "no sign-in" check could not fail. | CONFIRMED | C2 asserts no Sign in with no session. |
| R11 | test-honesty | B14's parallel-cap case is labelled as a lock proof, but SQLite serialises writers and KeyedLock is a no-op there. | CONFIRMED | Relabelled; the two-instance PostgreSQL proof is a follow-up (§7). |
| R12 | test-honesty (nit) | A2's "nothing written" reads only ACTIVE records. | CONFIRMED, not fixed | A refused submit stores no PENDING record either (the validator runs before the write), but the suite checks only ACTIVE. Follow-up. |

**Co-edited hunks, by anchor text:**
- `docs/INTEGRATIONS.md` §2e: the Channel vocabulary line gains PORTAL; the new paragraph follows the line "BRANCH has no policy."; the internal-only list gains `* /origination/api/channel-intake/**` after `* /config/api/auth/**`.
- `frontend/src/api.ts`: `portalApplication` after the `portal` client (`export const portal = {`…`};`); `portalPosture` inside `channelIntake`.
- `scripts/run_regression.py`: `e2e_portal_application` on the line after `e2e_channel_decision_safeguards`; `e2e_lifecycle_rekyc` stays last.
- `scripts/e2e_base_posture.py`: `"PORTAL"` added to the CHANNEL_INTAKE_POLICY loop (`for ch in ("ONLINE", "PARTNER", "API", "PORTAL"):`).
- helix-auth `ApiClientScopes.java`: `"* /origination/api/channel-intake/**"` after `"* /config/api/auth/**"` in `INTERNAL_ONLY`.

## 6. Decisions taken

1. **The applicant's view has five keys**, as item 3 lists them (`applicationRef, status, documentsRequired,
   documents, receivedAt`). The brief's suite text (B-part, "exactly the six keys of item 3") counts six; item 3 is
   the definition, so the suite asserts five. Open question 3.
2. **`receivedAt` is truncated to the millisecond** in the applicant's view, so that a submit and a later status read
   state the same instant (the stored value carries nanoseconds on one path and milliseconds on the other). The bank's
   own reads are unchanged.
3. **The posture names OFF before a missing principal.** The shipped record is OFF with no principal; reading it as
   PRINCIPAL_NOT_NAMED would tell staff the wrong first step.
4. **More-documents takes both locks** (its own key and the reviewer's type-correction key) in one `lockAll`, so the
   two acts on one application serialise. On SQLite both are no-ops beside the single writer.
5. **The receipt guard returns NOT_FOUND, never 403**, for any caller of the first-party receipt over HTTP, so nothing
   distinguishes a PORTAL ref from an unknown one.
6. **No refusal audit event** is added by the door (decision 10 of the brief). The intake's own replay event stays.
7. **Outputs that are not byte-identical:** `CODE_VALUE/CHANNEL` has one more value (PORTAL, sortOrder 4) and
   `CHANNEL_INTAKE_POLICY` one more record (PORTAL, OFF), both shipped off and illustrative; the channel lists in
   `e2e_channel_intake` and `e2e_base_posture` name it. The New-deal channel select is unchanged (PORTAL filtered).
   The Channel Intake screen gains the posture card and the chip on PORTAL rows; its `screens.ts` description names
   the page. `INTERNAL_ONLY` gains `/origination/api/channel-intake/**`, which closes the posture read, the register
   and the bank reads under it to API clients (they were person-only already). Nothing else moves.
8. **Model calls.** Anonymous documents reach only the EXISTING `doc-classify` site through the intake's upload path.
   No new site, no INVENTORY line, no AI-BOM change.

## 7. What was cut, and what must follow

- **Tier 3, item 12 (FIELD_POLICY on the page) — cut.** The server already enforces FIELD_POLICY on every intake
  (`enforceRecord` runs on the application and counterparty the intake creates), so a governed rule already refuses a
  portal submission; only the page's projection (`PolicyField` rendering, required markers before sending) is missing.
  Follow-up: render the `ORIGINATION_APPLICATION` / `COUNTERPARTY_ONBOARDING` rules on `PortalApplication.tsx` through
  `PolicyField`, and add a browser case that a required field is marked and a hidden one absent.
- **Tier 3, item 13 (`ar:portal-application`) — cut.** The external shell loads no language preference and no
  catalogue today (it has no signed-in person), so a namespace would not be reached without new shell work, and the
  Arabic text needs a reviewer. Follow-up: load the governed default language in `PortalApplicationShell`, add
  `ar:portal-application` pinned as a group in `i18n-pinned-labels.json`, with texts that reach `term()` only.
- **PostgreSQL proof of the more-documents locks** (R11): a two-instance case in `e2e_postgres_profile` — eight
  parallel uploads across two origination instances stay within the cap, and a type correction racing an upload
  leaves one consistent row.
- **A2's PENDING records** (R12): assert no PENDING `CHANNEL_INTAKE_POLICY` record after each refused submit.
- **The seeder writes** `CODE_VALUE` (the `CHANNEL/PORTAL` value) and `CHANNEL_INTAKE_POLICY` (the `PORTAL` record).
  No new type.

## 8. Open questions for the owner

1. Should a bank be able to open the page with no CAPTCHA (for example behind its own WAF)? The lane ships none; the
   page is closed under provider `none`.
2. Contact details: the page captures none (the brief's Q2), so the applicant learns the outcome only by checking with
   the tracking code. Should a later lane add a governed contact channel?
3. The applicant's view: five keys (item 3) or six (the suite text)? If six, which key is the sixth?

## 9. Proposed text for the files the integrator edits

**CLAUDE.md** — one bullet after "A sales channel is an API client, never a person, and its application is a
prospect the bank adopts":

> - **The bank's own application page is the first-party channel PORTAL** (U3a, origination `intake/Portal*`). It has
>   anonymous doors under `/origination/api/portal/applications` (form, captcha, submit, status, more-documents), the
>   only other token-less gateway prefix, on the `origination-service-long` route. The browser's 256-bit tracking code,
>   in POST bodies only, is the credential and the idempotency key (its digest is the external ref). The submit needs a
>   CAPTCHA: with provider `none` the page is closed (`PORTAL_CAPTCHA_NOT_CONFIGURED`). It runs the existing intake
>   in-process as `apiclient.portal.first-party`, a principal no API client can hold, and that `ChannelIntakePolicy`
>   pins to PORTAL. PORTAL never takes an instant decision, a scheme or a customer ref, and no API client or person
>   delivers, reads or labels as it (`PORTAL_FIRST_PARTY_ONLY`, `PORTAL_CHANNEL_RESERVED`). An identifier the applicant
>   typed never links (`SELF_ASSERTED_IDENTIFIER`: always a new prospect), and an unadopted portal prospect never takes
>   another channel's link (`SELF_ASSERTED_UNADOPTED`), nor a CRM pull's (`pull-borrower` / `pull-batch` set it aside
>   as an advisory candidate). A missing document is sent later only while the application is INTAKE and reads
>   INFORMATION_REQUIRED, only a type still required, within the cap, under `KeyedLock`
>   `portal-application-documents` + `channel-intake-doc-type`. The bank reads the page's state at
>   `GET /origination/api/channel-intake/portal-posture` (`channel-intake-review`, a person). `e2e_portal_application`,
>   `portal_application_ui`.

**`docs/DEPLOYMENT-HA-DR.md` §4** (key map) — one row beside `channel-intake-doc-type`:

> | `portal-application-documents` | `<external ref>` (`PA-…`) | origination `ChannelIntakeService.moreDocumentsFirstParty`, taken in one `lockAll` with `channel-intake-doc-type/<application ref>` | a late upload from the bank's page cannot exceed the cap or race a reviewer's type correction |

**`docs/DEPLOYMENT-HA-DR.md` §8** (in-JVM state) — a note:

> The bank's application page adds no in-JVM state. It reuses the built-in CAPTCHA, whose key and spent set are per
> instance: with more than one origination instance, a challenge must be answered on the instance that issued it
> (`CAPTCHA_NOT_ISSUED_HERE` otherwise), or the bank plugs in its own `CaptchaVerifier`.

**`gateway-service/src/main/resources/application.yml`** (ENG-03) — add
`/origination/api/portal/applications,/origination/api/portal/applications/**` to the `origination-service-long`
route's Path list, so the submit and more-documents (the intake's upload chain in-process) get the 600 s timeout.
Until then a slow submit can be cut at 120 s; the applicant's retry with the same tracking code replays it.

**`requireGlobal`:** none proposed. `CHANNEL_INTAKE_POLICY/PORTAL` scopes itself through its payload's
`jurisdictions`; the page's posture (`PortalApplicationService.posture`) reads only a record with no record-level
jurisdiction and ignores any other, so a jurisdiction-carrying PORTAL record can never open the page.

**`PromptNormaliser.PREFIXES`:** none needed. The `PA-` external ref is built with `String.format("PA-%s", …)`
(`PortalApplicationService.externalRef`) and never reaches a prompt (the page adds no model call; the existing
`doc-classify` call sees only the file name and declared type). If the integrator prefers a literal, `PREFIXES` needs
`PA` (between `"OWB"` and `"RC"` on the existing last line, no re-wrap); note the ref's hex is lower case, which the
normaliser's `[A-Z0-9_]` token never matches.

## 10. Round 2 — integration review (review at `0d6ee9e2`)

Every finding was fixed on `claude/ubi-u3-a-customer-portal`, one commit per finding or tight group. Each suite
finding has a case that fails under a planted mutation and passes when restored. Two findings were refuted. The
branch merged `origin/product/base` twice: `3c0195e4` at `b44da1f` (no conflicts), then `d94c71d7` (U3 lane d) at
`f210b2e` (no conflicts), as the later trigger asked, because the final regression had not started.
`e2e_portal_application` stays after `e2e_channel_decision_safeguards`, and `e2e_lifecycle_rekyc` stays last.

### 10.1 Findings and their changes

| Finding | Commit | Change | Proof |
|---|---|---|---|
| u3a-backend-1 (`portal` / `Portal` / ` Portal ` passed the reserved-channel guard) | `407057f` | `ChannelIntakePolicy.isFirstParty` is `PORTAL.equalsIgnoreCase(channel.strip())`, as `admits` compares. `intakeFirstParty` passes the `PORTAL` constant. | A4: a person's create with `portal` or ` Portal ` is 400 `PORTAL_CHANNEL_RESERVED`, PORTAL ON and OFF, nothing written. HTTP deliveries with vendor `portal` / `Portal` are 400 (vendor shape), and ` PORTAL ` is 403 `PORTAL_FIRST_PARTY_ONLY`. Mutation M21. |
| u3a-backend-2 (the CRM pull auto-linked an unadopted portal prospect) | `a62af2f` | `CrmObligorPullService`: every dedup match that is a first-party prospect with a blank `intakeAdoptedBy` is set aside. It is named `<ref> SELF_ASSERTED_UNADOPTED` in the result message and in the `CRM_BORROWER_PULLED` detail (`notLinkedSelfAsserted`, present only when non-empty). The pull proceeds as if that match were absent. INTEGRATIONS §2e names it. | B4c: an applicant types a CRM borrower's name and registration number. The pull creates the bank's own prospect and names the portal prospect as an advisory candidate. The portal prospect and its CRM read are byte-identical, and a re-pull is idempotent. Mutation M22. |
| u3a-backend-3 (staff wording on the more-documents door) | `cf3f6b6` | `PortalApplicationService.moreDocumentsRefusal`: a 400 passes through. So do a 409 `PORTAL_DOCUMENTS_NOT_EXPECTED` / `PORTAL_DOCUMENT_CAP`. Every other refusal (a policy that moved between the reads, a 403) is the closed sentence, logged at info. An upstream 5xx is 502. | `PortalMoreDocumentsRefusalTest` (JUnit + Mockito, 4 tests). Under the bare `throw e;` two fail (`aPolicyThatMovedBetweenTheReadsIsTheClosedSentence`, `aForbiddenFromTheIntakeIsTheClosedSentence`); restored, 4/0. |
| u3a-suites-ui-docs-1 (status's reduced step 2 had no case) | `2f23325` | B5b. (a) PORTAL OFF with the principal kept: status by the code is 200 and equals the earlier view, while the form and a submit are 409 CLOSED. (b) A record naming no principal: status is 404, the same body as an unknown code. Then the policy is restored and the form reads 200. | M23 fails (b) (200, not 404). M24 fails (a) (404, not the view). |
| u3a-suites-ui-docs-2 (the unadopted exclusion tested only beside another match) | `2f23325` | B11b: the unadopted portal prospect is the ONLY holder of the identifiers that an ONLINE delivery then sends. | M25 fails two checks: the delivery linked to it, and the register lost `SELF_ASSERTED_UNADOPTED`. |
| u3a-suites-ui-docs-3 (no check that the code is stored or logged nowhere) | `2f23325` | B17: every tracking code the run drew is searched in the private origination and gateway logs (four), the private audit for the application, the stored application, the private register, and the shared prospect and its audit. It runs with a control check that the search reads text. | M27 (`log.info("portal submit {}", token)`) fails it, naming `origination.log`. |
| u3a-suites-ui-docs-5 (the strip inferred from a 200) | `2f23325` | An echo upstream behind a private ENFORCED gateway. The `X-E2E-Probe` header arriving is the control; `X-Actor` and `Authorization` must be absent upstream. B4's check is relabelled "the submit succeeds with a forged X-Actor and a garbage bearer". | M29 (the `h.remove("Authorization")` line deleted) fails it: `authorization` was forwarded. |
| u3a-suites-ui-docs-6 (B13 read stores that never held the deal) | `2f23325` | B13 reads the private origination's `GET /api/applications/{app4}`: status INTAKE, statusBasis ORIGINATION. | M28 (the suite reads `HLX-0000-XXXXXX`) fails it (404); the old risk / decision reads passed for any ref. |
| u3a-suites-ui-docs-7 (only the top-level body keys were checked) | `4e1d31d` | `portal_application_ui.mjs` holds the door's CUSTOMER / APPLICATION / DOCUMENT key sets. It asserts the body uses only them, with `legalName` and `requestedAmount` present. Its fake door refuses an unknown nested key with 400 `PORTAL_FIELD_UNKNOWN`, as the real one does. | Adding `scheme: "X"` to the page's application block: 10 passed, 1 failed (the refused submit never reaches the receipt); restored, 37/0. |
| u3a-suites-ui-docs-8 (PORTAL absent from New deal, and the chip, unasserted) | `11f3fa9` | `channel_intake_ui.mjs` §1 reads the CHANNEL codes (they hold PORTAL) and asserts New deal offers ONLINE / PARTNER / API, never PORTAL. §3 answers the register read (`page.route`) with one extra PORTAL row: its Resolved as reads "Self-asserted identity", and a non-PORTAL row's never does. | Deals filter deleted: 61/1 (`["","BRANCH","ONLINE","PARTNER","API","PORTAL"]`). Chip deleted: 61/1 ("New prospect"). Restored, 62/0. |
| u3a-suites-ui-docs-9 (the INTAKE leg of more-documents had no case) | `2f23325` | The private origination boots with `HELIX_ORIGINATION_STATUS_PATCH_MODE=ADMIN` (its security mode is none). B14 PATCHes the deal to SPREADING. Status still reads INFORMATION_REQUIRED, and a KYC_ID sent now is 409 `PORTAL_DOCUMENTS_NOT_EXPECTED` with nothing written. The finding said KYC_CDD, which is not an application status (the PATCH answers 400 naming the statuses). SPREADING is the one after INTAKE. | M26 (INTAKE condition deleted) fails it: the document was RECEIVED. |
| u3a-suites-ui-docs-10 (INTEGRATIONS §2e) | `22d1072` | "The doors" names `POST …/more-documents {token, documents}` (`X-Captcha-Token`). A new bullet states its conditions: INTAKE and INFORMATION_REQUIRED, a type still required (400 `PORTAL_DOCUMENT_NOT_REQUIRED`), else 409 `PORTAL_DOCUMENTS_NOT_EXPECTED`, the cap 409 `PORTAL_DOCUMENT_CAP`, and an unknown code 404. The customer-reference line now says that only an instant decision and a scheme are the validator's (400 at submit and approval). A customer reference is refused by the door's closed body (400 `PORTAL_FIELD_UNKNOWN`) and by counterparty-service's resolve (400). | No mutation needed (documentation). |

Refuted, no change:

- **u3a-suites-ui-docs-4.** The claim: B1's non-normal-path checks assert only 400, so a deleted gateway block would
  be masked by origination's own firewall. The portal branch runs on the raw path before StripPrefix, which rebuilds
  the path from its non-empty segments. With the block deleted, `GET {PREFIX}//form` is forwarded as the normal form
  and answered 200, so B1's `st == 400` fails and the named mutation is caught. Pinning the refusal's message in
  all five cases would be optional; it was not added.
- **u3a-suites-ui-docs-11.** The claim: the token-less prefix also reaches helix-common's RFI `PortalController`
  with the token `applications`. Brief item 5 prescribes the prefix subtree. Those paths reach `PortalService`,
  which refuses the unknown token with a 404 before any write, and the RFI captcha reads `context(token)` before it
  mints. Nothing is exposed today; what remains is a hypothetical future change.

Fixed along the way: B4c's CRM read compared a 404 body that carries a timestamp, so it could never equal itself. It
now compares the status and the body without its timestamp.

### 10.2 Mutation table (round 2)

Each mutation was planted, rebuilt and restarted, then the suite was run and the mutation reverted (`git status` clean
each time). Runner: the round-1 `mutate.py` (it restarts the module's own service, so no jar is rebuilt under a
running JVM).

| # | Mutation | Where | Caught by | Result |
|---|---|---|---|---|
| M21 | `isFirstParty` case-sensitive again (`PORTAL.equals(channel)`) | helix-common `ChannelIntakePolicy` | A4 person-create spellings, PORTAL OFF and ON | 6 FAIL |
| M22 | the CRM pull's set-aside filter off | counterparty `CrmObligorPullService` | B4c | 3 FAIL (linked, message, byte-identical) |
| M23 | `receiptFirstParty`'s principal guard deleted | origination `ChannelIntakeService` | B5b (b) | 1 FAIL (200, not 404) |
| M24 | `|| !policy.intakeEnabled()` added to that guard | the same | B5b (a) | 1 FAIL (404, not the view) |
| M25 | the unadopted exclusion only when `inScope` already holds a match | counterparty `ChannelIntakeService` | B11b | 2 FAIL |
| M26 | the INTAKE condition of more-documents deleted | origination `ChannelIntakeService` | B14 INTAKE leg | 1 FAIL |
| M27 | `log.info("portal submit {}", token)` in `submit` | origination `PortalApplicationService` | B17 | 1 FAIL (`origination.log`) |
| M28 | B13 reads `HLX-0000-XXXXXX` | `e2e_portal_application.py` (suite) | B13 | 1 FAIL (404) |
| M29 | `h.remove("Authorization")` deleted on the portal branch | gateway `AuthGlobalFilter` | B1 echo | 1 FAIL (`authorization` forwarded) |
| B3 | bare `throw e;` in more-documents | origination `PortalApplicationService` | `PortalMoreDocumentsRefusalTest` | 2 of 4 fail |
| B7 | `scheme: "X"` in the page's application block | `PortalApplication.tsx` | `portal_application_ui` | 1 FAIL |
| B8a | Deals' `filter={(code) => code !== "PORTAL"}` deleted | `Deals.tsx` | `channel_intake_ui` §1 | 1 FAIL |
| B8b | the Self-asserted identity chip deleted | `ChannelIntake.tsx` | `channel_intake_ui` §3 | 1 FAIL |

Under M21 the delivery spellings still refuse. The HTTP door strips and shape-checks the vendor (`[A-Z0-9_]{2,40}`)
before `isFirstParty` sees it, so `portal` / `Portal` are 400 on shape, and ` PORTAL ` reaches the guard already
`PORTAL`. The person-create spellings are the cases that single out the fix.

### 10.3 Counts

On a fresh clean build (`mvn -DskipTests clean package -Dmaven.compiler.release=21`), with seeders settled, on the
tip merged with `3c0195e4`:

| Run | Result |
|---|---|
| `e2e_base_posture --live`, untouched stack (and again after the `d94c71d7` merge and a fresh clean build) | 32 passed, 0 failed (both) |
| `e2e_portal_application` | 135 passed, 0 failed (104 in round 1) |
| `e2e_channel_intake` | 144 / 0 |
| `e2e_channel_intake_safeguards` | 83 / 0 |
| `e2e_channel_instant_decision` | 131 / 0 |
| `e2e_channel_decision_safeguards` | 42 / 0 |
| `e2e_crm_obligor` | 37 / 0 |
| `e2e_deployment_defaults` | 208 / 0 |
| `mvn -q -pl origination-service,gateway-service,helix-auth -am test -Dmaven.compiler.release=21` | 6 classes, 31 tests, 0 failures, 0 errors |
| `portal_application_ui` (stack-free) | 37 / 0 |
| `channel_intake_ui` | 62 / 0 (58 in round 1) |

Full regression (`scripts/run_regression.py`), fresh clean build, fresh stack: report `20261225T144500` at
`319ec152` (the `d94c71d7` merge `f210b2e` plus this handoff's draft, documentation only): **262 suites, 21,336
passed, 0 failed**, Overall PASS, 6,277 s. The product/base reference (`fbbfb684`, U3 lane d merged) is 261 suites,
21,200 passed, 0 failed. This lane adds one suite (`e2e_portal_application`, 135) and 136 passed in all; the one
pass beyond the new suite was not traced to a suite. The report is committed under `regression-reports/`.

### 10.4 Follow-up

- **u3a-backend-2 follow-up (no code, outside this lane).** The CRM pull still auto-links a CRM borrower onto an
  existing counterparty on a NAME-only dedup match. That is pre-existing behaviour: a name is a weaker key than an
  identifier, and the intake resolve never links on a name (`CHANNEL_DUPLICATE`). The owner should decide whether the
  CRM pull should auto-link on a name-only match at all, or set such a match aside as an advisory candidate, as it now
  does for an unadopted portal prospect.
