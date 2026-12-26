# Fast build, week U3, lane a: brief

Read `docs/handoff/u3-brief-common.md` first; its rules bind this lane, and where this brief and it differ, it wins. It carries forward `docs/handoff/u2-brief-common.md` ("Ground rules", "Coordination", "Verification before handoff", "Handoff", "Revision 2").

**Lane a: customer self-service application.** A customer applies on the bank's own page. The application goes through the `helix.intake/1` door as a FIRST-PARTY channel, `PORTAL`. The lane covers:
- **The channel in governed data.** `CODE_VALUE/CHANNEL` gains `PORTAL`. `CHANNEL_INTAKE_POLICY/PORTAL` ships OFF, with no principal and no jurisdiction, and is illustrative. The shared validator adds first-party rules: never an instant decision, and only the platform's own portal principal.
- **The door.** Origination serves four anonymous endpoints under `/api/portal/applications`: the form facts, a check question, submit and status. Submit builds the canonical envelope and runs the EXISTING intake in-process, as the portal principal. The helix-common `CaptchaGate` is required: with no CAPTCHA provider the door is closed. Uploads are E1-scanned by the existing intake path.
- **The credential.** The browser draws a 256-bit tracking code. It is the only credential, sent only in request bodies and never stored in clear by the server. It doubles as the idempotency key.
- **Safety net.**
  - A self-asserted identifier never links an application to an existing customer.
  - An unadopted portal prospect never captures another channel's delivery.
  - No API client can deliver, read or decide as `PORTAL`.
- **The page.** `#/portal/apply` is an external shell, like the RFI portal's. The customer sees statuses only, and the bank adopts the prospect through the existing Channel Intake register.

**Nothing moves.** Every figure of record is byte-identical before and after every portal act: rating, pricing, spread, decision, limit and exposure of existing deals, and the record of an existing obligor whose identifiers a portal applicant typed. The API channels (ONLINE / PARTNER / API) behave byte-identically, except for one rule: an identifier match on an UNADOPTED portal prospect is no longer linked (item 4).

**Branch, block, handoff.**
- Branch `claude/ubi-u3-a-customer-portal`. Handoff `docs/handoff/u3-lane-a.md`.
- Services: origination, counterparty, frontend portal. The lane also touches helix-common `ingest/`, config (one seeder), and the gateway's `AuthGlobalFilter`. The diff touches helix-common, so build with `mvn -DskipTests clean package`.
- Block: origination `V106.460`–`V106.469`. This lane expects to use **none**. Nothing new is persisted: the tracking code's digest is the existing `channel_intakes.external_ref`. An unused number is lost, so do not claim one "to be safe".
- Config seeder `@Order(44)` is **reserved and expected unused**. The two seeds extend `ChannelIntakeSeeder` (`@Order(29)`), because the `CODE_VALUE/CHANNEL` record they amend is seeded there. Lanes c, e and f hold 46, 48 and 49.
- Suites: `scripts/e2e_portal_application.py` (new, API) and `frontend/e2e/portal_application_ui.mjs` (new, stack-free browser).
- Depends on nothing. No U2a / U2d file is touched (see "Do not touch").

**Migrations.** `ls` both lines first. At HEAD `18e1a05e` the highest are origination `V106.390__loan_application_branch_code.sql` (both lines) and counterparty `V109.390__counterparty_home_branch.sql` (both lines), so `460` is above every floor. If a need for a table appears mid-lane, it takes `V106.460` plus its PostgreSQL twin, and is written up in handoff §6 before it is built. Personal data is a G3 decision first (open question 2). `check_migration_parity.py` must pass unchanged.

**What this lane builds on.** The anchors were measured in the U2 integration tree at `18e1a05e`; `e280987e` after it changed no file this lane anchors in. Re-check each one verbatim at `<cut>`. In U3 this lane is the only editor of `AuthGlobalFilter.java`, `ChannelIntakePolicy.java`, `ChannelIntakeSeeder.java`, both `ChannelIntakeService.java`, `OriginationService.java`, `App.tsx`, `Deals.tsx`, `ApiClientScopes.java`, `ChannelIntake.tsx`, `screens.ts` and `e2e_channel_intake.py` (common brief, "Co-edited files").

- **The intake door** (origination `intake/`).
  - Controller: `ChannelIntakeController.java:37` `@PostMapping("/api/intake/applications")` and `:49` `@GetMapping("/api/intake/{channel}/{externalRef}")` (the channel's receipt).
  - Entry: `ChannelIntakeService.java:144` `public IntakeAnswer intake(JsonNode body, String actor) {`. The steps, in order:
    - the caller check `requireServiceCaller` (`:743`): a HUMAN is 403, and so is any non-SERVICE kind;
    - the vendor is read at `:151`;
    - the policy is read at `:155` (`policy`, `:718`; strict, `CHANNEL_INTAKE_NOT_CONFIGURED`);
    - the principal is checked at `:156` `if (!policy.admits(principal))`, then `CHANNEL_INTAKE_DISABLED` (`:161`) and `OUT_OF_SCOPE`;
    - `parse` (`:827`, the closed envelope keys `:82`, `REF` `:81`, `channels.requireActiveChannel(channel)` `:888`);
    - the guard key `:177` `"INTAKE/" + channel + "/" + p.ref()`;
    - the counterparty door `:210`, and `INTAKE_PAYLOAD_DIFFERS` (`:212-217`);
    - the write: the first statement `:259` `guard.priorIngestion(...)`, the request `:263`, `createFromIntake` `:269`, each document through `uploadDocumentFromIntake` `:273`, the audit `CHANNEL_INTAKE_ACCEPTED` (SYSTEM, the principal) `:342`.
  - The receipt is at `:371`, and `:380` `if (policy == null || !policy.admits(principal)) throw ApiException.notFound(NOT_FOUND);`.
  - The channel's view is `:590` `Map<String, Object> channelView(ChannelIntake row, LoanApplication app, ChannelIntakePolicy policy)` (package-private): channel, externalRef, applicationRef, documents (documentId, declaredType, RECEIVED / NOT_ACCEPTED), and status RECEIVED / INFORMATION_REQUIRED with `documentsRequired`, or WITHDRAWN.
  - The refusals a channel may read are `neutral` (`:792`).
- **Origination.**
  - `OriginationService.java:287` `createFromIntake`, and `:579` `uploadDocumentFromIntake`. It stores through `documentStore.storeAsService(...)` (`:596`), so E1 runs, and a quarantined document is read for nothing.
  - A person's New-deal create may name any ACTIVE channel: `:337-341` `app.setSourceChannel(channelSupport.requireActiveChannel(req.sourceChannel()));`. `ChannelSupport.java:47` is `requireActiveChannel`.
  - `References.forDeal()` (helix-common `References.java:12-13`) is `"HLX-" + year + "-" + randomBlock(6)`, so a private origination's references do not collide with the shared stack's.
- **The policy.** helix-common `ingest/ChannelIntakePolicy.java`:
  - the record `:39-42`, `TYPE` `:44`, the closed `KEYS` `:46-47`;
  - `admits` `:56`, `canonicalJurisdiction` `:79`, `validate(masterType, recordKey, payload)` `:89`;
  - `problems(recordKey, payload)` `:99` — the record key is known, so a per-channel rule fits here. The principal rule is at `:118-129` (`apiclient.<id>`, `[A-Za-z0-9._~-]+`, SERVICE by name).
  - decision-service also runs `problems` on every read (`ChannelDecisionService.java:974`), so a validator rule reaches H.7 with no decision-service edit.
- **The principal kind.** `PrincipalKind.java:43-48` `byName`: `system.*`, `engine.*` and `apiclient.*` are SERVICE by name. `ActorDirectory.java:210-212` asks `byName` first.
  - API client ids are `CLIENT_ID = Pattern.compile("[a-z0-9][a-z0-9-]{2,47}")` (`config-service/.../security/ApiClientService.java:59`), with no dot.
  - So `apiclient.portal.first-party` is a SERVICE principal that can never be a registered API client: no token can ever carry it.
- **The seeds.**
  - `ChannelIntakeSeeder.java` `@Order(29)` (`:30`) seeds the `CODE_VALUE/CHANNEL` list BRANCH, ONLINE, PARTNER, API (`:48-53`, the last value `:52`, the record `:53`).
  - It seeds one OFF policy per outside channel (`:55` `for (String channel : List.of("ONLINE", "PARTNER", "API"))`), absent-only, with no validation (`:81` `masters.seedIfAbsent(type, key, null, payload, rollout)`).
  - An existing deployment keeps its 4-value list (absent-only). PORTAL then reaches it only by a maker-checker edit of `CODE_VALUE/CHANNEL`, and until that edit the portal path is closed (fail closed, `requireActiveChannel`).
- **The counterparty door** (`counterparty-service/.../service/ChannelIntakeService.java`).
  - `ResolveRequest` `:111`; `resolve` `:165`. The channel principal must be SERVICE and start `apiclient.` (`:171`). The customer ref is read at `:195`.
  - The locked part (`resolveLocked` `:230`):
    - the first statement is `lockAll(CP_LOCK, lockKeys)` (`:235`);
    - the prior-guard replay runs `notLinkable(cp, scope)` on the record the earlier resolution named (`:246`);
    - the by-customer-ref branch is `:273`;
    - the identifier dedup is `:302` `initiation.dedupCandidate(candidate)`. At `:309` `(notLinkable(idMatch, scope) == null ? inScope : outOfScope).add(idMatch);`, then `INTAKE_COUNTERPARTY_AMBIGUOUS` when more than one is in scope (`:320`);
    - a new prospect is created at `:339`.
  - `notLinkable` is `:499`. `NOT_LINKED_OUT_OF_SCOPE` `:145`.
  - Adoption `:421`: a person holding originate, with a reason, `cp.setIntakeAdoptedBy(person)` (`:449`).
  - Dedup is advisory for a person's onboarding (`InitiationService.java:191` `dedupCandidate`; no refusal on a match), so a portal prospect cannot block the bank from onboarding the real company.
- **The CAPTCHA** (helix-common `portal/captcha/`).
  - `CaptchaGate.java:28-30`: the provider is `helix.portal.captcha.provider` (default `none`) or a bank's `CaptchaVerifier` bean; an unknown provider refuses to boot (`:40`). The accessors are `provider()` (`:45`) and `required()` (`:49`).
  - `challenge(String portalToken)` `:54` and `check(String portalToken, String answerToken)` `:70` are scoped by a SHA-256 of the token, and refuse 400 `CAPTCHA_*` (`:74`).
  - The built-in verifier's key and spent set are per instance.
  - The RFI portal's use is `PortalController.java:50-58`. Its header is `X-Captcha-Token`, which is already in the gateway's CORS `allowedHeaders` (`gateway-service/src/main/resources/application.yml:30`).
- **The open path at the services.**
  - `HelixSecurityConfig.java:69-71` `OPEN_PATHS` includes `"/api/portal/**"` under oidc / ldap, in every service.
  - helix-common `PortalController` serves `/api/portal/{token}`, `/{token}/captcha` (GET), `/{token}/respond` and `/{token}/documents` (POST) in EVERY service (`:38`, `:50`, `:68`, `:73`, `:81`, `:99`). The new literal paths must not collide with those patterns (item 3).
- **The gateway** (`AuthGlobalFilter.java`).
  - `:74` `static final String PORTAL_PREFIX = "/counterparty/api/portal/";` and `:76-77` `PORTAL_RAW_PATH`.
  - The portal branch `:205-219` runs in every posture after `isOpen`. It refuses a non-normal raw path with 400 and strips `X-Actor` and `Authorization`. `isNormalPortalPath` is `:410-419`.
  - The javadoc `:50-67` states the rule.
  - `RateLimitFilter` keys a token-less request by the caller address. The shipped buckets are generous: `HELIX_GATEWAY_LIMITS_RATE_CAPACITY` 5000 and `…_REFILL_PER_SECOND` 1000 (`application.yml:255-259`).
- **The frontend.**
  - `App.tsx:319` `detectPortalToken`; `PortalShell` is the minimal external shell (`actor: ""`, no internal identity); `App()` is `:417`, and `:429` `if (portalToken) return <PortalShell token={portalToken} />;`. A hash change between shells reloads.
  - `api.ts:230` `callAnon` (no Authorization, no X-Actor, `credentials: "omit"`); the RFI client is `export const portal = {` (`:2414`).
  - `pages/Portal.tsx` is the external RFI page (`PageHeader lanes={[]}`, `useAction`, the CAPTCHA question). `styles.css:2816` `.portal-external`.
  - The New-deal form's channel select is `Deals.tsx:353` `<CodeSelect domain="CHANNEL" …>`, and `CodeSelect` takes a `filter` prop (`ui.tsx:2093`).
  - The bank's register is `pages/ChannelIntake.tsx` (screen `channelintake`, `screens.ts:373-375`).
- **Suites to copy, never edit.**
  - `e2e_customer_portal.py:46` `_free_port`. Its §6 (from `:348`) is a private ENFORCED gateway (`HELIX_AUTH_MODE=ENFORCED`, `HELIX_AUTH_ALLOW_DEV_SECRET=true`) whose other routes point at a dead port.
  - `e2e_security_extras.py:534-575` boots a private service with `HELIX_PORTAL_CAPTCHA_PROVIDER="builtin"` on an OS port with a fresh data dir.
  - `e2e_channel_intake.py` helpers to import: `put_master` `:168`, `policy` `:189`, `client` `:202`, `revoke` `:218`, `customer` `:247`, `envelope` `:254`, `counts` `:271`, `no_tipping` `:439`, `restore_step` `:369`, `finish` `:128`.
  - `e2e_channel_instant_decision.py:336` `figures(ref)` (rating, pricing, spread).
  - `frontend/e2e/stackfree_common.mjs` `fakeGateway` (`:53`), `startVite`, `launchBrowser`, `freePort`.
- **Suites that pin today's channel list** (edited by item 1):
  - `e2e_channel_intake.py:461-462` asserts `["BRANCH", "ONLINE", "PARTNER", "API"]` exactly;
  - `e2e_base_posture.py:379` loops `("ONLINE", "PARTNER", "API")`.

**Priority and cut lines.**
- **Tier 1 (must, together):** items 1–8. Items 2, 3, 4 and 5 are one safety unit. The door (item 3) never merges without the first-party guard (2), the identifier rule (4) and the CAPTCHA requirement inside item 3, and item 5 is what lets it work under ENFORCED.
- **Tier 2:** items 9–11. **Tier 3:** items 12–13.
- **Cut order:** 13, 12, 11, 10, 9, then item 6 with `portal_application_ui.mjs`, as the LAST cut inside Tier 1.
  - The backend is safe without the page: the door ships OFF and the bank's register already shows its applications.
  - Items 1–5, 7 (the API suite) and 8 never ship apart.
  - If item 6 is cut, item 9's page panel goes with it. The handoff §7 says the page is not built, and the CLAUDE.md bullet drops `portal_application_ui`.
- No switch ships ON. `CHANNEL_INTAKE_POLICY/PORTAL` is OFF, and the door has no "run without a CAPTCHA" setting.

### Items

1. **The first-party channel, in governed data.**
   - **helix-common** `ChannelIntakePolicy.java`, after `TYPE` (`:44`):
     - `PORTAL = "PORTAL"`;
     - `FIRST_PARTY_PRINCIPAL = "apiclient.portal.first-party"`;
     - `static boolean isFirstParty(String channel)` (exact, after strip; case as the code list holds it).
   - **New rules in `problems` (`:99`) for record key PORTAL:**
     - `instantDecision` must be false: "PORTAL is the bank's own page: an instant decision is not offered";
     - `principals` is empty or exactly `[FIRST_PARTY_PRINCIPAL]`;
     - `intakeEnabled: true` requires that principal;
     - `schemes` must be empty: "PORTAL is the bank's own page: no scheme tag is taken". This matches decision 6, and the closed submit body carries no scheme. The validator rule is the safety net, because the envelope parser would otherwise accept a scheme the record listed.
   - **For every other key:** `FIRST_PARTY_PRINCIPAL` is refused ("is the portal's own principal; a channel's API client names its registered id").
   - The rules run at submit, at approval and on every read (origination `:727`, decision `:974`). Existing records are unaffected, because no existing record names PORTAL or that principal.
   - **The seeds** (`ChannelIntakeSeeder.java`):
     - add `PORTAL` to the values after `:52` (`label` "Bank's application page", `sortOrder` 4, not default);
     - add a separate PORTAL seed after the `:55` loop: the loop's payload, with `principals` and `jurisdictions` empty, `illustrative` true.
     - Run `ChannelIntakePolicy.problems("PORTAL", payload)` before `seedIfAbsent`, and leave the record absent (logged) on a refusal. A seeder validates only what it is about to insert.
   - **Base posture.** PORTAL is `SHIPPED_OFF` / `ILLUSTRATIVE`, so no `in-force.d` entry is needed. `CODE_VALUE/CHANNEL` is already declared by key (`u1-a.json:218`), and its payload change needs no new entry.
   - **Suites.**
     - `e2e_channel_intake.py:461-462`: the list becomes `["BRANCH", "ONLINE", "PARTNER", "API", "PORTAL"]`, and the check text names it.
     - `e2e_base_posture.py:379`: add `"PORTAL"` to the loop.
   - **Decision.** The code `PORTAL` and its principal are platform constants (the platform's own channel), not regime values. The bank still governs whether it is open: the policy record, and the `CODE_VALUE` entry, which it can deactivate.

2. **No API client or person acts as PORTAL** (origination). Each refusal writes nothing.
   - **The HTTP intake door.**
     - Split `intake` (`:144`) into the public HTTP entry and a package-private `intakeFirstParty(JsonNode envelope)` that runs the same steps with `FIRST_PARTY_PRINCIPAL`.
     - The HTTP entry refuses `isFirstParty(vendor)` with 403 `PORTAL_FIRST_PARTY_ONLY` right after the vendor is read (`:151`), before the policy is read, so a client learns nothing about PORTAL's state.
     - `intakeFirstParty` refuses any other vendor (an internal error, never reachable from HTTP).
   - **The receipt** (`:371`). A first-party channel answers the same `NOT_FOUND` words as an unknown ref (`:91`), never a different status.
     - Add a package-private `receiptFirstParty(String externalRef)` that mirrors `:371-384`: the policy must be held and must name the principal, else `NOT_FOUND`.
   - **A person's create.** `OriginationService.java:337-341` refuses a first-party `sourceChannel` with 400 `PORTAL_CHANNEL_RESERVED` ("is set only by the bank's application page"), and only when `!fromIntake`.
     - Those lines are inside the SHARED helper `createApplication(req, actor, externalRef, fromIntake)` (`:290`). Both `create` and `createFromIntake` (`:287`) run it, and the portal's own intake write passes `sourceChannel` PORTAL (origination `ChannelIntakeService.java:263-269`).
     - An unguarded check would therefore refuse every portal submission. The guard is `if (!fromIntake && ChannelIntakePolicy.isFirstParty(...))`, placed before `requireActiveChannel`.
     - Mutation proof 10 covers it.
   - **The New-deal form.** `Deals.tsx:353` passes a `filter` that drops `PORTAL`, so the select never offers a choice the server refuses.
   - **Instant decision.** It is not offered: the item 1 rule makes a PORTAL record with `instantDecision: true` unapprovable, and an invalid one on read. No decision-service edit.

3. **The door** (origination; new `intake/PortalApplicationController.java` and `intake/PortalApplicationService.java`, in the `intake` package so they can call the package-private methods above).
   - **Endpoints.** Each path is literal, so it outranks `PortalController`'s `/{token}` patterns. No path ends in `/captcha` (GET), `/respond` or `/documents`.

     | Method + path | Body | Answer |
     |---|---|---|
     | `GET /api/portal/applications/form` | none | `{jurisdictions, facilityTypes, segments, requiredDocuments, maxDocuments, maxDocumentBytes, captcha:{required, provider}}`. `facilityTypes` comes from `codeValueUnscopedStrict("FACILITY_TYPE")` (empty = free text); `segments` from `codeValueCodesStrict("SEGMENT")`. |
     | `POST /api/portal/applications/captcha` | `{token}` | `captcha.challenge(token)` |
     | `POST /api/portal/applications` | closed (below), header `X-Captcha-Token` | the applicant's view |
     | `POST /api/portal/applications/status` | `{token}` | the applicant's view |

   - **The token.**
     - Exactly 43 base64url characters (256 bits, drawn by the browser). Anything else is 400 `PORTAL_TOKEN_MALFORMED` on submit and captcha, and the generic 404 on status.
     - The external ref is `"PA-" + hex(SHA-256("helix.portal-application/1|" + token))[0..32]`, which matches `REF`. The server never stores or logs the token, and never echoes it.
     - A retry with the same token and the same body is the intake's own idempotent replay.
     - A different body is NOT an exception from the intake. When a prior intake row exists, the intake answers 200 with `IntakeAnswer.payloadDiffers() == true`. This happens through `replay` (`:346-366`), including the counterparty-side 409 path at `:212-216`. The replay writes the audit event `CHANNEL_INTAKE_REPLAYED`. The 409 `INTAKE_PAYLOAD_DIFFERS` is thrown only when no prior row exists (`:217`).
     - The door therefore maps `answer.payloadDiffers()` to 409 `INTAKE_PAYLOAD_DIFFERS` in the applicant's words, and it never returns the replay's view. The thrown 409 is mapped the same way.
     - No domain row is written. The replay's own audit row is the intake's existing behaviour and is not suppressed. Decision 10's "no refusal audit event is added" still holds: the door adds none.
   - **The submit body is closed.**
     - `{token, customer: {legalName, legalForm, registrationNo, pan, gstin, lei, cin, jurisdiction, segment, sector, country}, application: {facilityType, requestedAmount, currency, tenorMonths, purpose, collateralType, collateralValue, secured}, documents: [{fileName, declaredType, contentType, contentBase64}]}`.
     - An unknown key at any level is 400 `PORTAL_FIELD_UNKNOWN`, naming it.
     - There is no `customerExternalRef`, `scheme`, `vendor` or `idempotencyKey`, so the door never sets them.
     - The door builds the envelope (`source` APPLICATION_INTAKE, `vendor` PORTAL, `idempotencyKey` = the external ref, `payloadVersion` `helix.intake/1`) and calls `intakeFirstParty`.
   - **Order on submit** (each refusal writes nothing):
     1. body shape and token;
     2. the PORTAL policy, read strictly. Absent, invalid, OFF, not naming the principal, or the `CODE_VALUE` entry inactive: 409 `PORTAL_APPLICATIONS_CLOSED` ("Applications through this page are not open"). The staff reason goes to the log only (and to item 10's read). An unreadable config (`policyOrNull` / `policy` throwing on an outage) is 502 "could not be received just now; nothing was applied", never CLOSED: an outage is not a statement that the page is closed;
     3. `captcha.required()` false: 409 `PORTAL_CAPTCHA_NOT_CONFIGURED`, with the same customer sentence. There is no override setting (open question 1);
     4. `captcha.check(token, header)`. The `CAPTCHA_*` code is kept and re-worded: "answer the new check question and send again". The gate's own text points at a GET `/captcha` the door does not have;
     5. the intake.
     The form read applies steps 2–3 (it has no body). The captcha endpoint applies steps 1–3 with its `{token}` body: it never issues a challenge for a closed or CAPTCHA-less page.
     Status applies step 1 and a REDUCED step 2, as the receipt does (`:371-384`). The policy must be held, valid and naming the principal; `intakeEnabled` is not required. Status keeps working while intake is OFF, as long as such a record exists (decision 8).
     When status's reduced step 2 fails (absent, invalid, or not naming the principal, including the shipped record's empty `principals`), status answers the generic 404 `PORTAL_APPLICATION_NOT_FOUND`, never 409 `PORTAL_APPLICATIONS_CLOSED`. This is what A3 asserts.
     **The form's facility types.** When `codeValueUnscopedStrict("FACILITY_TYPE")` is empty because every authored value was withheld (`withheld() > 0`), the form states "no facility type can be taken through this page" and the submit refuses any type. It is never free text: CLAUDE.md's Islamic vocabulary rule says a list withheld to nothing refuses every type. Free text applies only when nothing is authored.
   - **Refusal mapping.** One sentence each, with the code kept:
     - 400 field messages from `parse` are kept (they are about the applicant's own input);
     - `OUT_OF_SCOPE` becomes "this page does not take applications for that jurisdiction";
     - `INTAKE_PAYLOAD_DIFFERS` becomes "this tracking code was used for a different application; start a new one";
     - `INTAKE_BUSY` 503 and 502 become "could not be received just now; nothing was applied; send again with the same tracking code";
     - `INTAKE_COUNTERPARTY_*` cannot arise (item 4), but is mapped to the neutral 409 anyway.
   - **The applicant's view** is a projection of `channelView`: `{applicationRef, status, documentsRequired, documents: [{declaredType, status}], receivedAt}`. There is no channel, externalRef, documentId, counterparty, warning or principal. Status for an unknown token is 404 `PORTAL_APPLICATION_NOT_FOUND`, in the same words for a malformed one.
   - **Identity.** The door never reads `X-Actor`; the audit actor is always `FIRST_PARTY_PRINCIPAL`. The existing `CHANNEL_INTAKE_ACCEPTED` is the act's record; add no second event.
   - **Locks.** None new. The intake's guard `KeyedLock` (`:259`) and counterparty's `lockAll` (`:235`) serialise a concurrent retry, and the second request replays.
   - **No HTTP client is added**, so no `HelixRestClients` entry and no inventory change.
   - **No new model call site.** An anonymous document reaches only the intake's EXISTING upload path. That path may call the existing document-classification model (`llmClassify` in `uploadDocumentBytes`), already through `GovernedLlmClient`. `e2e_ai_safety_boundary.py`'s INVENTORY lists `OriginationService.java` as `plain` / `doc-classify`: the file name and declared type, which the applicant now types, reach it through `PromptFence.plain`. Re-check that this still holds at `<cut>`. The lane adds no prompt, no INVENTORY line and no AI-BOM change, and its suites run on provider `none`. Handoff §6 states that, with a model configured, anonymous documents reach that classifier exactly as a channel's do.

4. **A self-asserted identifier never links** (counterparty `ChannelIntakeService`).
   - **A first-party resolve** (`isFirstParty(channel)`):
     - a customer ref is 400 ("the bank's application page never names a customer reference"; origination never sends one);
     - in the dedup loop (`:302-309`), every IDENTIFIER / NAME_AND_IDENTIFIER match that is not DROPPED / DISCARDED goes to `notLinked` with the new reason `NOT_LINKED_SELF_ASSERTED = "SELF_ASSERTED_IDENTIFIER"`. None is in scope, so the result is always `MATCH_NEW`: a new prospect, never `INTAKE_COUNTERPARTY_AMBIGUOUS`.
     - So the applicant cannot tell whether the bank holds the company: one answer shape.
   - **Any resolve.** In the dedup loop only, an identifier match whose `sourceChannel` is first-party and whose `intakeAdoptedBy` is blank goes to `notLinked` with `NOT_LINKED_UNADOPTED = "SELF_ASSERTED_UNADOPTED"`. It is never in scope and never counts toward AMBIGUOUS.
     - So typing a company's identifiers on the portal cannot make a partner's later delivery for that company AMBIGUOUS, or capture it.
     - After a person adopts the prospect, it links like any record.
   - **Not in `notLinkable` (`:499`).** The prior-guard replay (`:246`) and the by-ref branch (`:273`) must keep resolving a portal intake to ITS OWN prospect. Put the rule in `notLinkable` and a retry of the same tracking code creates a second prospect (mutation proof).
   - **The bank's register.** Origination's register already renders each `notLinked` entry as `MATCH_NOT_LINKED: <ref> <REASON> …` (`ChannelIntakeService.java` write, after `:273`), so both reasons reach bank users with no origination change.
   - `ResolveRequest` is unchanged (no new field). The rule follows the channel code, so a caller cannot forget to ask for it.

5. **The gateway: one more token-less prefix** (`AuthGlobalFilter.java`).
   - Add `PORTAL_APPLICATION_PREFIX = "/origination/api/portal/applications"`, matched as the exact path or that path followed by `/`.
   - Generalise `isNormalPortalPath` (`:410`) to take the prefix. The `:205-219` branch handles both prefixes identically: 400 on a non-normal raw path; `X-Actor` and `Authorization` stripped.
     - **The exact path must pass.** Today's rule returns false when nothing follows the prefix (`if (rest.isEmpty()) return false;`, `:414`). The counterparty prefix ends in `/` and always carries a token after it. The submit is the EXACT path `/origination/api/portal/applications`, so a straight reuse would refuse every submit with 400.
     - The generalised rule therefore takes the prefix and a flag `exactAllowed`:
       - true for the application prefix: an empty remainder is normal;
       - false for the counterparty prefix, whose cases are unchanged.
     - Every other test (the raw-path pattern, empty / `.` / `..` segments, `URI.normalize()` equality) applies to both prefixes.
     - The prefix test itself is `rawPath.equals(APP) || rawPath.startsWith(APP + "/")`, so `/origination/api/portal/applicationsX` never enters the branch. It falls through to the ordinary bearer check and is 401 under ENFORCED.
   - **Under oidc / ldap** the gateway returns at `:193-197` (`resourceServerMode`) before the portal branch, as it does for the RFI portal today. The service's `HelixSecurityConfig` `OPEN_PATHS` (`/api/portal/**`, `:69-71`) already admits the door token-less there. The door never reads `X-Actor` or a bearer, so identity cannot be forged in that posture either. No code change is needed. Handoff §7 records that the B-part proves ENFORCED only.
   - Never widen to `/origination/api/portal/`: origination's own RFI paths stay 401 token-less under ENFORCED, as today.
   - Update the javadoc (`:50-67`). Do not edit `application.yml`: CORS already allows `X-Captcha-Token`.
   - **The route timeout (ENG-03) is the integrator's item.**
     - The submit (and Tier 2's more-documents) runs the intake's uploads in-process: the OCR read, the E1 scan and text extraction. These can include the EXISTING document-classification model call. So the door's worst-case chain is the intake's.
     - The intake's own path `/origination/api/intake/**` sits on the `origination-service-long` route (600 s, `application.yml:78-85`). `/origination/api/portal/applications` would land on the generic `origination-service` route (`HELIX_GATEWAY_RESPONSE_TIMEOUT`, 120 s, `:19`, `:86-91`).
     - Handoff §9 asks the integrator to add `/origination/api/portal/applications,/origination/api/portal/applications/**` to the `origination-service-long` Path list. The lane does not edit `application.yml`.
     - Until that lands, a slow submit can be cut off by the gateway at 120 s. Because the submit is idempotent on the token, the applicant's retry replays it. The suite's B-part gateway is private: it routes `/origination` to the private service and sets `HELIX_GATEWAY_RESPONSE_TIMEOUT=600s` in its own environment, so the suite does not depend on the integrator's route edit.
   - **Test.** New unit test `gateway-service/src/test/java/com/helix/gateway/PortalPathTest.java`:
     - both prefixes accepted, including the EXACT application path and `…/applications/form`;
     - the bare counterparty prefix with no token still refused (unchanged);
     - `/origination/api/portal/applicationsX` and `/origination/api/portal/xyz` are outside the prefix (the branch is not entered). A `..`, `%2e%2e`, `;`, `\` and an empty segment under the application prefix are refused;
     - the counterparty prefix's cases unchanged.
     - Run it with `PathNormalFormScopeTest`: `mvn -q -pl gateway-service -am test -Dtest=PortalPathTest,PathNormalFormScopeTest -Dsurefire.failIfNoSpecifiedTests=false`. `-am` is needed because `gateway-service` alone may not resolve `helix-auth` from the local repository. If the toolchain is not 25, add `-Dmaven.compiler.release=21`, as earlier lanes did. The local `-DskipTests` build does not run them; CI's `./mvnw -B package` does.

6. **The applicant's page `#/portal/apply`** (frontend). There is no new registered screen, so `screens.ts`, the workbenches and `screen-loaders.ts` are unchanged.
   - **`App.tsx`.**
     - Add `detectPortalApplication()` next to `:319`: true when `parseHash` gives view `portal`, ref `apply` and no token.
     - In `App()` (`:417`), render a new `PortalApplicationShell` (the `PortalShell` pattern: no identity, its own toast) before `InternalApp`.
     - Extend the hash-change rule so that moving between the three shells reloads.
   - **`api.ts`.** Add `export const portalApplication = { form, captcha, submit, status }` after the `portal` client (`:2414`), all through `callAnon`. The captcha answer goes in `X-Captcha-Token`, and the token only in bodies.
   - **New `pages/PortalApplication.tsx`.**
     - It mirrors `Portal.tsx`'s external structure: one `PageHeader lanes={[]}`, `Card`, `Field`s (labels through `term()`), `useAction` for the busy submit, `StatusChip` for statuses and document states, and `MultiFileInput` with the form read's caps checked before sending (the server's caps stand).
     - It has two modes: "Apply" and "Check an application".
     - The token is drawn with `crypto.getRandomValues` (32 bytes, base64url) at the first submit and kept in component state with the frozen body. A retry resends both. Editing the form after a refusal starts a new token.
     - The receipt shows the tracking code ONCE, with a copy button and the advice to keep it. It is never put in the URL, `localStorage` or `sessionStorage`.
     - When closed, the page shows the refusal's sentence and no form. A refusal is its message (no raw JSON, UI-CONTRACT §8A).
     - Physical CSS needs `/* rtl-ok */` (`npm run rtl:selftest`). There is no new `ar:` namespace in Tier 1 (item 13).
   - Run `node frontend/scripts/ui-contract-lint.mjs --strict` on the new and edited files, plus `tsc`, `npm run screens:selftest`, `npm run i18n:selftest` and `npm run rtl:selftest`.

7. **Suites.**
   - **`scripts/e2e_portal_application.py`** (new). Register it in `run_regression.py` after `e2e_channel_decision_safeguards` (`:334`); `e2e_lifecycle_rekyc` stays last. It imports `e2e_channel_intake as CI` for its helpers. Abort = FAIL, and every read is strict. The run-unique ONLINE client is revoked and the shipped ONLINE and PORTAL policies are restored in `finally`, each through `restore_step`.
     - **Part A: the shared stack** (PERMISSIVE gateway, CAPTCHA provider `none`).
       - **A1.** The shipped posture: `CODE_VALUE/CHANNEL` ends `PORTAL`. `CHANNEL_INTAKE_POLICY/PORTAL` has intake and instant decision OFF, `principals == []`, `jurisdictions == []`, and is illustrative.
       - **A2.** The validator, at submit, with nothing written:
         - PORTAL with `instantDecision: true` is 400;
         - PORTAL naming `apiclient.someone` is 400;
         - PORTAL enabled with no principal is 400;
         - PORTAL with a non-empty `schemes` is 400;
         - ONLINE naming `FIRST_PARTY_PRINCIPAL` is 400.
       - **A3.** The form read, submit, captcha and status while OFF: 409 `PORTAL_APPLICATIONS_CLOSED` (status 404), one sentence, no policy fact, and `CI.counts()` unchanged.
       - **A4.** First-party only:
         - a run-unique ONLINE API client (its token) delivering `vendor: PORTAL` is 403 `PORTAL_FIRST_PARTY_ONLY`;
         - it is the same while PORTAL is enabled (A5's state);
         - `GET /origination/api/intake/PORTAL/<ref>` answers the same 404 words as an unknown ref;
         - a person's New-deal create with `sourceChannel: PORTAL` is 400 `PORTAL_CHANNEL_RESERVED`.
         - Nothing is written.
       - **A5.** Enable PORTAL (`CI.put_master`, the principal plus a jurisdiction). The shared origination, which has no CAPTCHA provider, still refuses with 409 `PORTAL_CAPTCHA_NOT_CONFIGURED`, and nothing is written.
     - **Part B: a private origination** (`HELIX_PORTAL_CAPTCHA_PROVIDER=builtin`, an OS port, a fresh data dir, the shared stack's URLs) behind a private ENFORCED gateway (`/origination` to the private service, every other route dead, as `e2e_customer_portal.py` §6 does). Counts on the private side read the private origination directly.
       - **B1.** Token-less through ENFORCED:
         - the form read is 200 and states `captcha.required: true`;
         - each non-normal path UNDER the prefix (`..`, `%2e%2e`, `;`, `\`, an empty segment) is 400. An encoded spelling of the prefix itself (`%61pplications`) is not the prefix, so it is 401 token-less;
         - `/origination/api/portal/xyz` and a token-less `POST /origination/api/applications` are 401.
       - **B2.** A caller's `X-Actor: e2e.forged` and a garbage bearer are stripped: the submission succeeds, and its audit actor is `FIRST_PARTY_PRINCIPAL`.
       - **B3.** CAPTCHA. No answer, a malformed one, a wrong one, another token's challenge and a replayed answer are each 400 with their `CAPTCHA_*` code, and nothing is written (private counts and the shared counterparty count).
       - **B4.** The happy path, a new company with every required document:
         - 200 `RECEIVED`;
         - the view's key set is exactly the six keys of item 3, and `CI.no_tipping` passes;
         - the bank's register (private origination, a reviewer) shows channel PORTAL, the principal and `matchKind` NEW;
         - the shared counterparty holds a PROSPECT with `sourceChannel` PORTAL, no `rmId` and adoptable;
         - `CHANNEL_INTAKE_ACCEPTED` is SYSTEM.
       - **B5.** Status by the token is the same view. An unknown token and a malformed token give identical 404 bodies (timestamp aside, `CI.no_ts`).
       - **B6.** Replay. The same token and body (a fresh challenge) is 200 with the same `applicationRef`, and nothing new on either side. The same token with another body is 409 `INTAKE_PAYLOAD_DIFFERS` in the applicant's words. Domain counts (`CI.counts()` and the shared counterparty count) are unchanged, and the stored application, intake row and prospect are byte-identical. Exactly one `CHANNEL_INTAKE_REPLAYED` audit event with `payloadDiffers: true` is the intake's existing record of the attempt; read it from the private origination's `/api/audit/subject`. The answer has none of the replay view's keys (mutation proof 11: return the replay's 200 view and B6 fails).
       - **B7.** Two parallel submits with one token (two challenges) give ONE application and ONE prospect.
       - **B8.** One required type missing: `INFORMATION_REQUIRED` names it.
       - **B9.** An EICAR document: that document is `NOT_ACCEPTED` and does not count toward the required types. The bank's verdict shows the quarantine.
       - **B10.** Self-asserted identifiers:
         - an applicant typing the registration number and PAN of an existing in-scope obligor (made by the suite) gets a NEW prospect, the register reads `MATCH_NOT_LINKED … SELF_ASSERTED_IDENTIFIER`, and the obligor's record is byte-identical;
         - with two obligors made with a SECOND, distinct identifier set (O2a and O2b share registration number and PAN), a portal submission typing that set is still a NEW prospect and never AMBIGUOUS. B11 uses the FIRST set only, which has exactly one real obligor (O1). That way the two obligors of this case never make B11's ONLINE delivery AMBIGUOUS for a reason other than the rule under test;
         - the applicant's answer has exactly the key set and status of B4's.
       - **B11.** The unadopted rule:
         - an ONLINE delivery with B10's FIRST identifier set links to the ONE real obligor O1 (not AMBIGUOUS), and its register reads `SELF_ASSERTED_UNADOPTED` for each portal prospect holding that set;
         - after a person adopts the portal prospect, a fresh ONLINE delivery with those identifiers is AMBIGUOUS, so the rule is the adoption.
       - **B12.** Adoption: a person holding originate adopts the portal prospect with a reason. The adopter cannot approve the obligor (maker ≠ checker, existing), and `rmId` stays null.
       - **B13.** Figures of record unchanged. A fixture deal on the shared stack (made and rated by the suite first) has `figures(ref)` byte-identical across Part A and Part B. The B10 obligor is byte-identical. The portal application has no rating, price or decision (each read states none; never compare two 404s).
   - **`frontend/e2e/portal_application_ui.mjs`** (new, stack-free, `fakeGateway`). Assert:
     - `#/portal/apply` renders the external shell: no sidebar, no account menu, no sign-in;
     - with a bearer seeded in `sessionStorage`, no portal request carries `Authorization` or `X-Actor`;
     - the OFF sentence, with no form;
     - the form's lists and caps; an oversize file is refused on the page and never sent;
     - the check question appears, and the answer goes in `X-Captcha-Token`;
     - the submit body's keys are exactly item 3's, and the token is 43 base64url characters;
     - the code is shown once; status sends the code in the BODY, and the URL and hash never hold it; no storage holds it after the flow;
     - a refusal renders as its sentence;
     - `INFORMATION_REQUIRED` lists the document types.
     - Record it in handoff §4 with its count. Browser suites are not in `run_regression.py`.
   - **Also run:** `e2e_channel_intake`, `e2e_channel_intake_safeguards`, `e2e_channel_instant_decision`, `e2e_channel_decision_safeguards`, `e2e_customer_portal`, `e2e_security_extras`, `e2e_base_posture`, `frontend/e2e/channel_intake_ui.mjs`, and the gateway unit tests.

8. **Docs.**
   - `docs/INTEGRATIONS.md` §2e: add PORTAL to "Channel vocabulary" (`:407`). After "The policy" (`:418-424`), add a paragraph "**The bank's own page (U3a).**" covering the first-party principal, the four endpoints, the token, the CAPTCHA requirement, the identifier rules, and "no instant decision, no scheme, no customer ref".
   - `docs/handoff/u3-lane-a.md` §1–§9. §9 carries the integrator's items:
     - the proposed CLAUDE.md bullet (below);
     - the HA-DR §8 note (below);
     - the gateway route edit: add `/origination/api/portal/applications,/origination/api/portal/applications/**` to `origination-service-long`'s Path list (item 5, ENG-03).

9. **Tier 2: missing documents later.**
   - `POST /api/portal/applications/more-documents` takes `{token, documents:[…]}` and `X-Captcha-Token`. It runs steps 1–4 of item 3.
   - **Before the transaction** it reads `origination.ocrLanguagesBeforeUpload(files)`, as the intake does at `:200`. That read calls config, and the U2C-6 rule keeps remote reads out of a locked transaction. An outage there is the 502 sentence, and nothing is written.
   - **Then** a transaction whose first statement is `KeyedLock("portal-application-documents", <external ref>)` (register it with `KeyedLock.register`). Inside it:
     - re-read the intake row;
     - refuse unless the view is `INFORMATION_REQUIRED` AND the application's status is still `INTAKE` (409 `PORTAL_DOCUMENTS_NOT_EXPECTED`). This is conservative: once the bank has moved the application on, nothing the applicant sends attaches to it. That covers WITHDRAWN and DECLINED, and also any status past intake;
     - each `declaredType` must be one of `documentsRequired` (400);
     - held plus new documents must not exceed `maxDocuments` (409 `PORTAL_DOCUMENT_CAP`);
     - store through `uploadDocumentFromIntake` (E1);
     - append each to the row's `documents` with `receivedLater: true`.
   - The page adds an upload panel to "Check an application".
   - **Suite B14:**
     - an upload meets the missing type and the status becomes `RECEIVED`;
     - a type not missing is 400;
     - over the cap is 409;
     - an EICAR upload is `NOT_ACCEPTED` and the status stays `INFORMATION_REQUIRED`;
     - eight parallel uploads stay within the cap (the lock).

10. **Tier 2: the bank's view of the portal.**
    - `GET /origination/api/channel-intake/portal-posture` is a person holding `channel-intake-review` (`requireBankPerson`, `ChannelIntakeService.java:779`). It states:
      - the policy's state and why it is closed (absent / invalid / OFF / principal not named);
      - the `CODE_VALUE` entry;
      - the CAPTCHA provider and whether it is required.
    - The path is deliberately NOT under `/api/intake/*/*`, which is a channel's grantable receipt scope.
    - Add `"* /origination/api/channel-intake/**"` to `ApiClientScopes.INTERNAL_ONLY` (`helix-auth/.../ApiClientScopes.java:57`), and add it to the "**Internal-only additions**" paragraph of `docs/INTEGRATIONS.md` §2e (`:434`) in the same commit. That paragraph lists every intake-side INTERNAL_ONLY entry, and a missing one reads as grantable.
    - The Channel Intake screen shows it as a card, and PORTAL rows carry a "Self-asserted identity" `StatusChip`. Update the screen description (`screens.ts:375`).
    - **Suite B15:** a person reads it; an API client token is 403 at the gateway (`CI.internal_refused`); it reads CLOSED with its reason in A3 and OPEN in B4.

11. **Tier 2: the anonymous door is rate-limited.** **Suite B16:** a second private gateway with `HELIX_GATEWAY_LIMITS_RATE_CAPACITY=5` AND `HELIX_GATEWAY_LIMITS_RATE_REFILL_PER_SECOND=0.01`. The shipped refill is 1000 per second (`application.yml:259`), so a capacity alone would never empty and the case could not fail. `e2e_api_platform.py:251-252` and `e2e_gateway_trusted_proxy.py:130` set both. Six token-less form reads from one address give 429 `RATE_LIMITED` with `Retry-After`. The portal branch strips `X-Actor`, so the bucket is keyed by the caller's address. Test only: no code change.

12. **Tier 3: FIELD_POLICY on the page.**
    - The form read adds the `ORIGINATION_APPLICATION` / `COUNTERPARTY_ONBOARDING` field rules (a projection; the server's `enforceRecord` stands).
    - The page renders each field through `PolicyField`.
    - **Suite:** a rule hiding a field hides it, and a required one is 400 when absent.

13. **Tier 3: the page in the screen catalogue.** A NEW `ar:portal-application` group, pinned in `i18n-pinned-labels.json`, for the texts that reach `term()`. Run `i18n-unreached-texts.mjs` for the rest.

**Shared files: lane a's anchors** (verbatim at `<cut>`; see "Coordination" in the common brief): `ChannelIntakePolicy.java` `:44`, `:99`; `ChannelIntakeSeeder.java` `:52`, `:55`; origination `ChannelIntakeService.java` `:144`, `:151`, `:371`; `OriginationService.java` `:337-341`; counterparty `ChannelIntakeService.java` `:195`, `:302-309`; `AuthGlobalFilter.java` `:74`, `:205-219`, `:410`; `App.tsx` `:319`, `:417-429`; `api.ts` after the `portal` client (`:2414`); `Deals.tsx` `:353`; `run_regression.py` after `:334`; `e2e_channel_intake.py` `:461-462`; `e2e_base_posture.py` `:379`; `INTEGRATIONS.md` `:407`, `:418-424`. Tier 2 adds `ApiClientScopes.java` `:57`, `pages/ChannelIntake.tsx` and `screens.ts` `:375`.

### Decisions taken (conservative defaults)

1. **Origination hosts the door.** The intake and its write live there and are called in-process. The gateway gains one exact prefix.
   - Hosting it in counterparty (under the already-exempt prefix) was rejected. It would add a SERVICE-only origination door (on `INTERNAL_ONLY`) and a counterparty → origination → counterparty chain with its own timeouts.
2. **The tracking code is the only credential.**
   - The browser draws it at 256 bits and sends it only in POST bodies.
   - The server keeps only its one-way digest, as the existing external ref.
   - The browser never stores it, and it is shown once.
   - A lost code cannot be recovered; the applicant quotes the application reference to the bank.
3. **A CAPTCHA is required, with no opt-out, and its scope is the tracking code.** A deployment on provider `none` cannot open the page.
4. **A principal no token can carry.** `apiclient.portal.first-party`: client ids cannot hold a dot (`ApiClientService.java:59`). The validator pins it to PORTAL and PORTAL to it.
5. **An anonymous assertion never links.** Every identifier match is a new prospect, flagged to the bank. An unadopted portal prospect never takes another channel's link. A replay of the same intake is unchanged.
6. **First-party means:**
   - no instant decision;
   - no scheme;
   - no customer ref;
   - no API client delivery, receipt or decision;
   - no person labelling a deal PORTAL.
7. **No personal data beyond today's intake.**
   - No contact details are captured, so there is no G3 category, retention rule, masking entry or migration.
   - The application carries only the intake's business fields (open question 2).
8. **Status outlives the switch.**
   - Turning intake OFF stops new submissions.
   - Status is served while a valid PORTAL record names the principal, as the channel receipt is (`:380`).
   - Retiring the record closes status too.
9. **No new internal screen.** The bank works the applications in the existing register and adoption flow.
10. **Every refusal writes nothing,** as the intake's do. No refusal audit event is added, so the suite's counts stay exact.

### Open questions

1. **Running without a CAPTCHA.** Should a bank be able to open the page with provider `none` (e.g. behind its own bot protection)? Default: no, and there is no setting.
2. **Applicant contact details** (name, e-mail, phone). They are personal data: a G3 category in `OriginationPersonalData`, a `RETENTION_RULE`, a purpose and a `PII_MASKING_POLICY` field, and probably an encrypted column (origination `V106.460`). Not captured in U3a. Should a later lane add them?
3. **Consent.** Does an anonymous application need a recorded consent? `CONSENT_RECORD` is captured by people under maker-checker. This may meet U3d's AA consent model.
4. **An identifier-matched application for an existing obligor.** Today the bank adopts or drops the new prospect, and there is no door that re-points an application to the real obligor. Should a later lane add a person-only, maker-checker "attach to existing customer" act?
5. **A work item for the reviewers.** Should a portal application raise a queue item for `channel-intake-review` holders? Today it lands on the register only.
6. **A dedicated rate bucket for the page.** That needs a gateway route in `application.yml`, which only the integrator edits.
7. **Instant decision and scheme tags for the portal** (both refused in U3a). Should either be allowed later, and under what extra evidence?

### Do not touch

- **U2a's files:** `DealSelector`, `DoaRouter`, `StageWhen`, the workflow pool code (`WorkItemService`, the `WorkflowEngine` stage-entry hook / routed owner, `WorkflowMasterClient`), `ThemeMDatasets`, `DoaMatrixValidator`, `FacilityAmendmentService`, `ServicingAmendmentService`, helix-common `org/` (`OrgUnits`), `UpstreamClient` `LoanApplicationRefDto`, the `DecisionService` lines near `:515` / `:822` / `:2186`, and `OrgStructureValidator`'s read API.
- **U2d's files:** `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`, and the PAN_VERIFY / CKYC `EXTERNAL_DATA_DOMAIN` data.
- **The RFI portal, reused unchanged:** `PortalController`, `PortalService`, `CaptchaGate`, `CaptchaVerifier`, `BuiltinCaptchaVerifier`, `HelixSecurityConfig`, `pages/Portal.tsx`.
- **Decision-service:** `ChannelDecisionService.java`, `DecisionService.java` (H.7 reaches PORTAL only through the validator).
- **Config:** `ApiClientService.java` (decision 4 relies on its client-id grammar), `MasterSeeder.java`, `MasterDataService.java`, `MasterController.java` (the validator already runs from the gate).
- **helix-common:** `DataProtectionSeeds`, `PiiMaskingPolicy`.
- **Common files:**
  - every `application.yml` (the gateway's included), `run-all.sh`, `stop-all.sh`, `docker-compose*`, `.github/workflows`;
  - CLAUDE.md, `docs/DEPLOYMENT-HA-DR.md`;
  - `airgap_check.py` (no new outbound path), `_ai_safety_harness.py`, `stackfree_common.mjs`, `e2e_customer_portal.py`, `e2e_security_extras.py`, `e2e_smoke.py`;
  - the FinExtract ICON template.

**Mutation proofs.** Plant each one, see the suite fail naming the case, then revert:
1. drop the HTTP door's first-party refusal (A4);
2. skip `captcha.check` (B3);
3. drop the first-party branch of the dedup loop (B10 links to the obligor);
4. drop the unadopted rule (B11 is AMBIGUOUS);
5. move the unadopted rule into `notLinkable` (B6 / B7 make a second prospect);
6. widen the gateway prefix to `/origination/api/portal/` (B1's RFI path answers);
7. remove the gateway prefix (B1 is 401);
8. put the code in the status URL (the browser suite fails);
9. drop the validator's `instantDecision` rule (A2);
10. drop `!fromIntake` from the `PORTAL_CHANNEL_RESERVED` guard (B4 is 400 for every portal submission);
11. return the intake's replay view on `payloadDiffers` instead of the 409 (B6);
12. drop the validator's PORTAL `schemes` rule (A2's scheme case);
13. keep `rest.isEmpty() → false` for the application prefix (B3 / B4: the exact submit path gets the gateway's "Malformed portal path" 400, not a `CAPTCHA_*` code or `RECEIVED`).

**Proposed CLAUDE.md text** (handoff §9; the integrator edits it). One bullet after "A sales channel is an API client, never a person…": "**The bank's own application page is the first-party channel PORTAL** (U3a, origination `intake/Portal*`). It has anonymous doors under `/origination/api/portal/applications` (form, captcha, submit, status; more-documents when Tier 2 ships), the only other token-less gateway prefix, on the `origination-service-long` route. The browser's 256-bit tracking code, in POST bodies only, is the credential and the idempotency key (its digest is the external ref). The submit needs a CAPTCHA: with provider `none` the page is closed (`PORTAL_CAPTCHA_NOT_CONFIGURED`). It runs the existing intake in-process as `apiclient.portal.first-party`, a principal no API client can hold, and that `ChannelIntakePolicy` pins to PORTAL. PORTAL never takes an instant decision, a scheme or a customer ref, and no API client or person delivers, reads or labels as it (`PORTAL_FIRST_PARTY_ONLY`, `PORTAL_CHANNEL_RESERVED`). An identifier the applicant typed never links (`SELF_ASSERTED_IDENTIFIER`: always a new prospect), and an unadopted portal prospect never takes another channel's link (`SELF_ASSERTED_UNADOPTED`). `e2e_portal_application`, `portal_application_ui`."

**HA-DR §8 note** (handoff §9). There is no new in-JVM state. The page reuses the built-in CAPTCHA, whose key and spent set are per instance. With more than one origination instance, a challenge must be answered on the instance that issued it (`CAPTCHA_NOT_ISSUED_HERE` otherwise), or the bank plugs in its own `CaptchaVerifier`.

### Verification notes

Adversarial pass against `/home/user/CPS-LOS-u2int` (HEAD `e280987e`). Every cited file:line was opened. The anchors hold, except where a note below says otherwise. Re-check verbatim at `<cut>`.

1. **`OriginationService.java:337-341` is in the shared `createApplication(..., fromIntake)` (`:290`).** The portal's own write passes `sourceChannel` PORTAL. Fixed: the guard is `!fromIntake`, plus mutation proof 10.
2. **A changed replay is a 200 with `payloadDiffers`, not a 409** (`replay` `:346-366`, also reached from the counterparty-side 409 at `:212-216`). It writes `CHANNEL_INTAKE_REPLAYED`. Fixed: the door maps it to 409. B6 states what is and is not written, plus mutation proof 11.
3. **`isNormalPortalPath` refuses an empty remainder (`:414`)**, which would refuse the exact submit path. Fixed: the `exactAllowed` flag, the exact prefix test, PortalPathTest cases and mutation proof 13. B1's encoded-prefix case is corrected to 401.
4. **The oidc / ldap posture returns before the portal branch (`:193-197`).** Stated. The service's `OPEN_PATHS` already covers `/api/portal/**`. Proven under ENFORCED only (residual).
5. **ENG-03.** The submit runs the intake's upload chain on the generic 120 s route, while `/origination/api/intake/**` is on the 600 s long route (`application.yml:78-91`). Lanes do not edit `application.yml`, so this is an integrator item in handoff §9. The private B-part gateway sets `HELIX_GATEWAY_RESPONSE_TIMEOUT`.
6. **B16 could not fail.** The refill defaults to 1000/s (`application.yml:259`). Fixed: refill 0.01, as `e2e_api_platform.py:251-252` does.
7. **B10's two same-identifier obligors would have made B11's ONLINE delivery AMBIGUOUS** for the wrong reason. Fixed: B10b uses a second, distinct identifier set.
8. **Item 3's order.** A config outage was folded into CLOSED; it is now 502. The form read takes steps 2–3 and the captcha endpoint steps 1–3. Status's reduced step 2 answers the generic 404, which is what A3 asserts. A FACILITY_TYPE list withheld to nothing refuses every type (it is not free text).
9. **Item 9.** The OCR-languages read moved before the locked transaction (the U2C-6 rule, `ChannelIntakeService.java:200`). Uploads are refused once the application is past `INTAKE` (conservative).
10. **Item 10.** The new INTERNAL_ONLY entry is also listed in `INTEGRATIONS.md` §2e "Internal-only additions" (`:434`).
11. **Decision 6 had no validator rule for schemes.** Added: PORTAL `schemes` must be empty, plus an A2 case and mutation proof 12.
12. **Cut order.** Item 6 (the page) and its browser suite are now the last Tier 1 cut. The backend is safe OFF without them.
13. **Gateway unit test command.** `-am` and `-Dsurefire.failIfNoSpecifiedTests=false` added; `-pl gateway-service` alone may not resolve `helix-auth`.
14. **Model calls.** Anonymous documents reach the EXISTING `doc-classify` site (`OriginationService.java:613`, INVENTORY `plain`). There is no new site, INVENTORY line or AI-BOM change. This is stated in item 3 and handoff §6.
15. **Confirmed fine:**
    - No migration (origination floor `V106.390` on both lines).
    - Seeder `@Order(44)` is free and above the highest in use, 43; 60 is the facility-type registry.
    - The base-posture classing: an illustrative record with intake OFF is ILLUSTRATIVE (`e2e_base_posture.py:131-135`).
    - `apiclient.portal.first-party` cannot be minted (`ApiClientService.java:59`, no dot).
    - The counterparty unique index admits many PORTAL prospects with a null `source_external_ref` (`InitiationService.java:125-133`).
    - Mutation 5 is caught by B6 / B7.
    - No U2a or U2d file is touched.
    - No client name and no model identifier appear in this brief.

**Residual risks.**
- The 120 s route until the integrator's edit lands.
- The oidc / ldap posture is reasoned, not run.
- The built-in CAPTCHA is per instance (HA-DR note).
- An anonymous upload can reach a configured classifier model.
- The status 404 on the shipped record hides "closed" from the applicant by design.

