# U4 lane b: e-sign adapter (e-stamp not built)

Branch `claude/ubi-u4-b-esign-estamp`, cut from `0e5bdbc1c06049d3b3d9c59c5b2ce07e77fe12e0` (`product/base`).

**The lane ships OFF.** `ESIGN_POLICY/DEFAULT` is seeded `enabled: false` and `illustrative: true`, no
`ESIGN_PROVIDER` record ships, and the `ESIGN` egress list is loopback. Every request is refused `ESIGN_DISABLED`, and
the readiness read says `legalReviewRequired: true`. Enabling waits for the bank's legal review (Q7 / B1).

What is built:
- A confirmed generated document can be sent for e-sign through an approved, licensed provider on the closed
  `helix.esign/1` contract.
- Its state is polled by a named person or by the refresh sweep.
- The signed artefact lands as a NEW DMS document, and only when the document hash, the signers and the artefact's
  recomputed sha256 all match.
- e-stamp (Tier 2 item 13), the apply-to-tracker step (Tier 3 item 16) and the screens (Tier 4 item 17) are cut (§7).

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1 Governance classes | helix-common `dms/esign/` `EsignContract`, `EsignProviderPolicy`, `EsignPolicy` (new package, no existing `dms/` file edited) | **`EsignContract`:** the `helix.esign/1` contract. Closed key sets (send answer, status answer, required keys, signer keys), the methods `REMOTE_ONE_TIME_CODE` / `CERTIFICATE_TOKEN`, sides, statuses, `REFERENCE`, base64 sha256 `digest`, `foldName` and a 20 MB artefact ceiling. Its `IDENTIFIER_RUN` (12+ digits, one space or hyphen allowed between two) matches any script's digits and JSON `\u` escapes (review fix). **`EsignProviderPolicy`:** the ONE `ESIGN_PROVIDER` schema (key `[A-Z][A-Z0-9_]{2,31}`; https except to loopback; host = the baseUrl's host; licence reference + expiry on an approved record; no credential field; capabilities `ESIGN` / `ESTAMP`). **`EsignPolicy`:** the ONE `ESIGN_POLICY` schema (key `DEFAULT` only; `STAMP_BUILT = false`, so `stamp.enabled: true` and a non-empty `stampBeforeSign` are refused). |
| 2 ESIGN egress channel | helix-common `llm/LlmEgressPolicy` (four hunks, §5) | `Channel.ESIGN`, its boot list `helix.llm.egress.esign-allowed-hosts` / `HELIX_ESIGN_EGRESS_ALLOWED_HOSTS` (loopback by default) or an `LLM_EGRESS_ALLOWLIST` record naming ESIGN. A BROKER or DATA approval never opens it. |
| 3 The action | helix-common `rbac/ProtectedAction` | `ESIGN_REQUEST("esign-request", Set.of("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"))`: a HARD, person-only gate on request, re-send, refresh and cancel. The sweep's run-now is any named person's act (403 for a SERVICE or AI principal, through helix-common `OperatorGate`), as brief item 14 says; it does not check `esign-request` (round 2, u4b-backend-5). |
| 4 The seeder | config `seed/EsignSeeder` (`@Order(51)`, absent-only) | Writes `ESIGN_POLICY/DEFAULT` only: global, `enabled: false`, `illustrative: true`, `templates: []`, both methods, `maxSigners` 4, `maxAttempts` 3, `maxAnswerBytes` 65536, `maxArtefactBytes` 10485760, stamp off. Seeds no provider, template or route. |
| 5 Migration | decision `V99.8.530__u4b_esign_requests.sql` + PostgreSQL twin | `esign_requests` and `esign_steps` (§3). |
| 6 Registry and HTTP | decision `esign/EsignRegistry`, `esign/EsignProviderHttp` | **Registry:** reads `ESIGN_PROVIDER` / `ESIGN_POLICY` strictly through its own named client `decision.esign.config`, with version pins. A jurisdiction-carrying ACTIVE line is `ESIGN_RECORD_NOT_GLOBAL`, a global line plus a jurisdiction line `RECORD_AMBIGUOUS`. A licence past expiry is `ESIGN_PROVIDER_LICENCE_EXPIRED`. **HTTP:** a named client with a 3 s connect and a 10 s exchange, redirects NEVER, answers read to a byte cap. |
| 7 The signing request | decision `esign/EsignService.request`, `EsignController` `POST /api/esign/requests` | **Checks:** a person holding `esign-request`; the typed provider code and method checked against their closed shapes before anything is audited (review fix); the policy enabled; the provider approved, `ESIGN`-capable and on the ESIGN channel; the method allowed by both the policy and the provider. **In ONE transaction** (`lockAll` of `esign-document` + `generated-document` on the generated document id): the document CONFIRMED / ISSUED; the template listed; signatories present, at most `maxSigners`, all PENDING, no 12-digit run in a name, a known side; no open request (plus the unique index); never a second request on a COMPLETED document. The confirmed html's UTF-8 bytes are pinned by sha256 and stored as the signing copy (`EsignSource`, under the person). A quarantined copy commits FROZEN with its report kept. **The send** happens after commit, with no transaction open: Idempotency-Key = the request ref; names, sides and method only. |
| 8 Refresh and landing | `EsignService.refresh`, the steps R1 → D1 → R2 → S → D2 | **Before parsing:** every answer is screened for a 12-digit run before a byte is kept, then stored `storeAsService` as `system.esign-adapter` (`EsignEvidence`), then checked with `notServedBecause`. Only then is it parsed against the closed schema. **A mismatch** of the document hash or the signers (seq, folded name, side, method, the pinned list's hash) FREEZES the request. **The artefact** is fetched to the policy's cap. Its recomputed sha256 must equal the stated one, it lands as a NEW `EsignSigned` document (E1) through `IngestionGuard` (`SourceSystem.ESIGN_PROVIDER`, key `ESIGN/<provider>/<envelopeRef>/<sha256>`), and a quarantined artefact is held (`ARTEFACT_QUARANTINED`, never downloaded again). DECLINED / EXPIRED are terminal. A differing re-delivery after COMPLETED is recorded (`redeliveryDiffers`, `ESIGN_REDELIVERY_DIFFERS`), never relabelled. **Re-checked at every refresh:** the source is re-read under the lock at D1 and D2 (a withdrawn document is `SOURCE_WITHDRAWN`, a moved one FROZEN), and the egress is re-checked. |
| 9 Reads | `EsignController` `GET /api/esign/requests/{ref}`, `?generatedDocumentId=`, `/readiness/{genId}` | Read-only. The rows hold refs, codes, hashes and timestamps only. The readiness read names every blocker with its source. |
| 10 The stub | `scripts/esign_provider_stub.py` | 127.0.0.1 on an OS-assigned port (it refuses 8080–8093 and 8101–8110). Idempotent on the `Idempotency-Key` header alone (a missing header is 400, review fix). Its modes plant every refusal the suite proves, including the 12-digit run in ASCII and as JSON-escaped Devanagari digits. It names no real provider. |
| 11 The suite | `scripts/e2e_esign_estamp.py`, registered after `e2e_doc_execution` | Runs on its own private six-service stack, every URL pinned. Sections 0–10, 13 and 13b (§4). |
| 12 Static and generated edits | `run_regression.py`, `Masters.tsx`, `check_masters_catalogue.py`, `config/base-posture/in-force.d/u4-b.json`, `airgap_check.py` (`EGRESS_ESIGN`, `LIVE_ESIGN_PROVIDER`), `e2e_airgap_check.py` (presence + plant), `DEPLOYMENT-AIR-GAPPED.md` (one row), `INTEGRATIONS.md` §2i, `HTTP-CLIENT-INVENTORY.md` (regenerated) | At the anchors the brief names (§5). |
| 14 Cancel and the refresh sweep (Tier 2) | `EsignService.cancel`, `esign/EsignRefreshSweep` (`esign-refresh-sweep`, `ScheduledSweepRunner`) | **Cancel:** a person with a reason of at least 10 characters. It is screened for a 12-digit run (400, round 2), recorded locally first, then the provider is told, only while the policy is enabled. The step states the provider's answer: `PROVIDER_TOLD` (a 2xx of the closed cancel shape), `PROVIDER_REFUSED` (4xx), `PROVIDER_NOT_TOLD` (5xx, unanswered, lane off, provider not callable) or `ANSWER_INVALID` (another 2xx). A cancelled request whose provider was not told is cancelled again by a person (`ESIGN_CANCEL_RETRIED`) until told (round 2). It is refused 409 `ESIGN_SEND_IN_PROGRESS` while a send is in flight and not yet in doubt (review fix). **Sweep:** refreshes ACCEPTED / ARTEFACT_QUARANTINED rows as `system.esign-adapter`, and refreshes nothing while the policy is disabled. |
| 15 The withdraw guard (Tier 2) | `esign/EsignWithdrawGuard` + one line in `DocGenService.withdraw` | A document with an open request is 409 `ESIGN_REQUEST_OPEN`, naming the request, until the request is cancelled. `SOURCE_WITHDRAWN` stays as defence in depth (mutation M18). |

## 2. Commits

- `2f625e2` U4 lane b: e-sign governance classes, ESIGN egress channel, action, seeder, migration pair
- `ea8fa28` U4 lane b: e-sign adapter (registry, provider client, request/send/refresh/landing, cancel, sweep, withdraw guard)
- `01d0528` U4 lane b: the e-sign contract stub and e2e_esign_estamp (90 checks); null-safe membership in the adapter
- `e8a41ae` U4 lane b: register e2e_esign_estamp; masters catalogue, base posture, air-gap checks and docs for e-sign
- `3aebbae` U4 lane b: e2e_esign_estamp to the brief's section plan (121 checks)
- `1a718a2` U4 lane b: a cancel whose provider is no longer callable records PROVIDER_NOT_TOLD; the refresh egress re-check proved
- `c8db440` U4 lane b: review fixes for the e-sign adapter
- this handoff (the last commit)

No integrator fix commit was named, and none was merged. No other lane was merged.

## 3. Migrations

- decision-service `V99.8.530__u4b_esign_requests` on BOTH lines (`db/migration`, `db/migration-postgres`), above the
  floor `V99.8.450`. `check_migration_parity.py` passes.
  - `esign_requests`, with indexes `ux_esign_requests_ref`, `ux_esign_requests_open (open_document_key)` (the
    one-open-request invariant; the key is NULL once terminal) and `idx_esign_requests_document`.
  - `esign_steps`, with `request_kind` (`ESIGN`; `ESTAMP` reserved) and `ux_esign_steps_seq (request_kind,
    request_id, seq)`.
  - Both are new tables; no existing table is touched.
- **Unused and lost:** `V99.8.531` (reserved for e-stamp, which was cut) and `V99.8.532`–`V99.8.539`.
- **Personal data:** no new table holds borrower-side personal data. The rows carry refs, codes, hashes, timestamps
  and the pinned signatory ids. The names stay in the existing `signatories` table, which is undeclared today (brief,
  Risks). The provider's answers and the signed artefact echo signer names, and they live in the DMS as
  `EsignEvidence` / `EsignSigned` (B3, B9).

## 4. Verification

- **Build:** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`, 12 jars. `javap` on the deployed jars shows
  `Channel.ESIGN`, `SourceSystem.ESIGN_PROVIDER` and `EsignPolicy` in decision and config.
- **The lane suite:** `e2e_esign_estamp` **141 passed, 0 failed** on the final code (`c8db440`), after a clean build.
  It runs on its own private stack in about 3 minutes, under `run_suite`'s 900 s budget.
- **Base posture:** `e2e_base_posture --live` **31 / 0** on a fresh `HELIX_DATA_DIR` before any suite.
  `--selftest` 26 / 0.
- **Full regression** on the final code (`c8db440`), fresh `HELIX_DATA_DIR`, after `e2e_base_posture --live`:
  **259 suites, 20,936 passed, 0 failed, 5,525 s**, Overall PASS (`regression-reports/20261225T043934.md`).
  - Against the reference (256 suites, 20,639 passed, 0 failed): +3 suites and +297 assertions. This lane adds ONE
    entry (`e2e_esign_estamp`, 141). Why the run counts 259 rather than 257 is not established here. The figure was the
    same in this lane's first run at `e8a41ae` (259 suites, 20,885 passed, 0 failed, 5,763 s; `regression-reports/20261225T015358.md`).
  - The known-flaky suites passed first time: `e2e_channel_intake_safeguards` 83 / 0 and `ui_chains` 129 / 0.
  - Not run: `e2e_postgres_profile`. It is the integrator's after the merge; this lane adds one migration pair, which
    passes the parity check.
- **Frontend (`Masters.tsx` entry):**
  - `npm ci`, `npx tsc --noEmit -p .` and `npx vite build` all OK.
  - Selftests `rtl`, `i18n`, `case`, `workbench`, `screens` and `lint`: all exit 0.
  - `ui-contract-lint --strict` on `Masters.tsx`: 0 violations.
  - Against the regression's stack and `npm run dev`:
    - `browser_smoke` 86 / 0, with 0 page errors.
    - `ui_contract_sweep`: 2,945 assertions over 90 routes at two widths, 0 failed.
    - `ui_chains`: 129 passed, 0 failed, 4 skipped (the sweep's own skips: no subject on this stack).
  - No lane browser suite, since the screens (item 17) are cut.
- **Static guards:** all pass.
  - `check_client_content.py` (hard): 0.
  - `check_migration_parity.py`, `check_http_client_timeouts.py`, `check_pinned_supply_chain.py` and
    `check_masters_catalogue.py`: OK.
  - `airgap_check.py`: `EGRESS_ESIGN` PASS. `e2e_airgap_check` 86 / 0.
  - `gen_http_client_inventory.py --check`: up to date.

### Mutation proofs

Each mutation was applied alone to the final code (`c8db440`), rebuilt (the driver checked that the jar was newer
than the mutation), run through `e2e_esign_estamp` on its own private stack, then reverted. The last step was a clean
build of the shipped code.

**Driver defect, stated:** the config jar is rebuilt only for the seed mutation (M5). M5's mutated config jar
therefore stayed in place for M6–M21. Those runs also fail the two section 0 seed checks ("seeded global, illustrative
and disabled" and "the seeded payload is one the API accepts"), which are M5's own proof. The table lists only each
mutation's own failing check. M22's clean build restored the config jar.

| # | Mutation (the line reverted) | Failing check |
|---|---|---|
| M1 | refresh reads the provider without the egress check (`registry.provider` for `callableProvider`) | [2] once the channel no longer lists the host, a refresh is 409 `ESIGN_PROVIDER_EGRESS_REFUSED` and the provider is not called |
| M2 | `EsignRegistry` reads `approved` without the licence expiry | [2] EXPIRED: 409 `ESIGN_PROVIDER_LICENCE_EXPIRED`, nothing sent (it sent; later cases cascade) |
| M3 | store the answer before the identifier screen | [6] idrun: `ANSWER_REFUSED` before storing (the EsignEvidence count grew); [6] the escaped run, likewise |
| M4 | `HttpClient.Redirect.NORMAL` | [6] a redirect: `ANSWER_REDIRECT`; [6] the redirect target was never hit (hit once); [7] a redirected send is SEND_FAILED |
| M5 | the seeder writes `enabled: true` | [0] ESIGN_POLICY/DEFAULT is seeded disabled (no record: the seeder's own validation refuses it); [0] the seeded payload is accepted |
| M6 | parse the answer without the quarantine check | [6] a malware test string: `ANSWER_QUARANTINED` |
| M7 | accept an unknown answer key | [6] an unknown key: `ANSWER_INVALID` (it COMPLETED) |
| M8 | compare signers without the side (the side compare line AND the side in the signer hash) | [6] the sides swapped: FROZEN `ESIGN_SIGNER_MISMATCH` (it COMPLETED). Round 2 restates it: with the side compare line deleted ALONE the signer hash still freezes the request, so the round-1 check passed whatever that line did; it now asserts "side differs" and is caught (R8, §10) |
| M9 | skip the `documentSha256` check | [6] another document hash: FROZEN `ESIGN_DOCUMENT_HASH_MISMATCH` (it COMPLETED) |
| M10 | the item 15 withdraw guard returns at once | [8] (item 15 built) the withdraw is 409 `ESIGN_REQUEST_OPEN` naming the request (it was 200) |
| M11 | the artefact sha is taken from the answer, not recomputed | [6] artefact_sha_differs: nothing lands (it COMPLETED) |
| M12 | the signing copy is pointed at the signed bytes | [5] byte-identical: the generated document, the signing copy, the execution row and its signatories |
| M13 | skip the signatory-name screen on the request | [3] a signatory name holding a 12-digit run is 409 `ESIGN_SIGNATORY_NAME_NOT_SENDABLE` (it sent) |
| M14 | a fresh Idempotency-Key per attempt | [7] the re-send carries the SAME Idempotency-Key; [4] the signers sent (the check also asserts the key equals the request ref) |
| M15 | the signer name in `ESIGN_REQUESTED`'s audit detail | [10] no e-sign audit summary, subject or detail holds a signer name |
| M16 | drop `ux_esign_requests_open` | **Not caught, as the brief predicts for SQLite.** The single writer serialises the two concurrent requests, so the in-transaction read decides (suite 4's comment). The index is what decides on the PostgreSQL profile, where this suite does not run; the integrator's `e2e_postgres_profile` compares the schemas. |
| M17 | skip the source re-read at landing, with the guard disabled and the suite's Tier 1 branch | [8] (Tier 1) the refresh ends `SOURCE_WITHDRAWN`, no artefact downloaded (it COMPLETED on a withdrawn document) |
| M18 | the guard disabled and the suite's Tier 1 branch, re-read intact | **Green by design:** the defence in depth holds, and the Tier 1 branch ends `SOURCE_WITHDRAWN` with nothing landed |
| M19 | allow a cancel while the send is in flight (review fix 1) | [13b] a cancel while the send is in flight is 409 `ESIGN_SEND_IN_PROGRESS` (it was 200) |
| M20 | the typed provider code unchecked (review fix 2) | [3] a typed providerCode is 400 (it was 404 quoting the value); [3] no typed value reaches the trail; [10] no run of 12+ digits in the trail |
| M21 | re-send without the signatory reads (review fix 4) | [13b] a re-send after a pinned signatory signed elsewhere is 409 `ESIGN_SIGNATORY_ALREADY_SIGNED` |
| M22 | the screen without decoding JSON escapes (review fix 5; helix-common, clean build) | [6] the run in another script's digits, JSON-escaped: `ANSWER_REFUSED` before storing (it was stored and FROZEN) |

**A first, batched run was discarded.** It applied five mutations per build and caught only one of its first five.
The batch did not rebuild the config jar, and one combined failure cannot name which mutation it proves. Every result
above comes from the one-at-a-time run. Not run, with reasons: §7.

## 5. Independent review

A Workflow ran two lenses, backend and test honesty, each followed by an adversarial verifier; neither had written the
code. No UI lens ran, because the only UI change is two catalogue rows in `Masters.tsx`. The suite was re-run after the
fixes (141 / 0).

**Backend (6 findings, 6 confirmed):**
1. *Important.* A cancel accepted a PENDING_SEND request whose send was in flight. The late ACCEPTED answer was marked
   ALREADY_DECIDED without its envelope, so the provider was never told and a second envelope could be opened.
   **Fixed:** cancel is 409 `ESIGN_SEND_IN_PROGRESS` until the send is answered or in doubt (120 s, beyond the 10 s
   exchange). A cancel of a request with no envelope recorded writes `PROVIDER_NOT_TOLD` ("a send whose answer was not
   recorded may have opened one"). A late answer's step names the envelope it carried. Suite 13b.
2. *Important.* The typed `providerCode` and `method` reached the trail unscreened (`ESIGN_REFUSED` summary, detail
   and subject). **Fixed:** both are checked against their closed shapes (the `ESIGN_PROVIDER` code pattern plus the
   identifier screen; `METHODS` membership) before any audit, and a bad one is a 400 that never echoes it. Suite 3.
3. *Nit.* A re-send claimed the row (used an attempt) before reading the signing copy, so a refused copy left it
   PENDING_SEND. **Fixed:** the copy is read before the claim; a refused or moved copy freezes the request
   (`ESIGN_SOURCE_MOVED`, `ESIGN_RESEND_REFUSED`) and uses no attempt. Not proved by a live case: planting it needs a
   quarantined signing copy (the item 14 mutation's EICAR problem, below) or a tampered DMS file.
4. *Nit.* A re-send did not re-run the signatory reads. **Fixed:** every pinned signatory must still be PENDING with
   no digit run, and the pinned list's hash must still match (`ESIGN_SIGNATORY_ALREADY_SIGNED` /
   `ESIGN_SIGNERS_MOVED`, audited `ESIGN_RESEND_REFUSED`). Suite 13b and mutation M21.
5. *Nit.* The identifier screen matched ASCII digits in the raw bytes only. **Fixed:** it matches any script's digits
   (`UNICODE_CHARACTER_CLASS`) and also screens the text with JSON `\u` escapes decoded. Suite 6 `idrun_escaped` and
   mutation M22.
6. *Nit.* Two overlapping refreshes of one COMPLETED ceremony (a person's and the sweep's) can each store an
   `EsignSigned` copy; the second is `ANSWER_NOT_APPLIED` and only one is linked. **Not fixed; a follow-up (§7):** it
   needs a per-request `ClusterLock` around R2 → S.

**Tests (14 findings, 13 confirmed, 1 refuted):**
- **Fixed:**
  - The disabled-sweep check (13) now runs over a real ACCEPTED request, with the stub answering COMPLETED.
  - The held-artefact check (6) now has the stub answering COMPLETED.
  - The SERVICE-principal check (3) now asserts the person rule's own refusal.
  - The policy half of the method rule now has its own case (3).
  - Section 10 now reads summaries and subjects too, and every e-sign event type.
  - The jurisdiction case (1) accepts a 400 only when it names the jurisdiction.
  - The section 0 sweep label now states its scope.
  - The send body (4) is now checked as a closed key set.
  - The validators (1) must now name the field at submit AND at approve (every policy refusal planted at approve).
  - The withdraw-guard check (8) now matches the request ref as a word.
  - The signed sha (5) is now compared with the provider-stated artefact's sha.
  - The stub now de-duplicates on the header alone.
- **Stated, not changeable on SQLite:** the concurrency check (4) is decided by the single writer on SQLite. The
  comment says so; the unique index decides it on the PostgreSQL profile (mutation M16, below).
- **Refuted:** the "figures-of-record snapshot is weak" finding. A new figure written would be caught.

**Co-edited hunks, with their anchor text:**

- **`helix-common/.../llm/LlmEgressPolicy.java`** (four hunks):
  - *javadoc:* after `broker of decision-service's commodity-Murabaha adapter, also an approved {@code COMMODITY_BROKER}.`
    add `ESIGN (U4 lane b) is an e-sign / e-stamp provider …`.
  - *enum:* `public enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER, ESIGN }`. The integrator resolves it with lane a
    to `{ LLM, OCR, SCAN, DATA, CBS, BROKER, FILING, ESIGN }`.
  - *initializer + setter:* the block `boot.put(Channel.ESIGN, hosts(LOOPBACK_DEFAULT));` and
    `void setEsignHosts(...)`, inserted after the line that ends the BROKER setter (`:144-145` at the cut) and before
    the next `/*` comment.
  - *switch:* `case ESIGN -> "helix.llm.egress.esign-allowed-hosts";` directly after `return switch (channel) {` and
    before `case BROKER ->`.
- **`helix-common/.../rbac/ProtectedAction.java`:** `ESIGN_REQUEST(...)` with its javadoc, after
  `"RISK_OFFICER", "ANALYST")),` (the end of `DOCUMENT_INTEGRITY_DISPOSITION`) and before `POLICY_LIBRARY_GOVERN`'s
  javadoc.
- **`helix-common/.../ingest/SourceSystem.java`:** `ESIGN_PROVIDER,` with its javadoc, after `APPLICATION_INTAKE,`.
- **`config-service/.../web/MasterController.java` `gate()`:** `EsignProviderPolicy.validate(...)` and
  `EsignPolicy.validate(...)`, after `ProjectionValidationPolicy.validate`.
- **`decision-service/.../service/DocGenService.java` `withdraw`:**
  `com.helix.decision.esign.EsignWithdrawGuard.refuseIfOpen(docId);   // U4 lane b: an open e-sign request blocks it`,
  directly after `keyedLock.lock("generated-document", docId);   // G1: confirm / withdraw of one document never
  interleave`.
- **`scripts/run_regression.py`:** the `e2e_esign_estamp` entry directly after the `e2e_doc_execution` entry and before
  `e2e_doc_compare`. The timeout block is not touched.
- **`frontend/src/pages/Masters.tsx`:** `ESIGN_POLICY` and `ESIGN_PROVIDER` after
  `{ key: "NOTING_TYPE", label: "Noting types", family: "Documents, CAD & CAM" },`.
- **`scripts/check_masters_catalogue.py`:** `"ESIGN_PROVIDER": …` in `AUTHORED_ONLY`, after `"AICAM_SECTION_MAP"`.
- **`scripts/airgap_check.py`, `scripts/e2e_airgap_check.py`, `docs/DEPLOYMENT-AIR-GAPPED.md`:** before the broker
  anchors, as the brief places them. The docstring line is `EGRESS_ESIGN / LIVE_ESIGN_PROVIDER`.
- **`docs/INTEGRATIONS.md`:** `### 2i. An e-sign / e-stamp provider → document execution (U4 lane b; e-stamp not
  built)`, before the brief's `:846` anchor.

## 6. Decisions taken

The brief's Decisions 1–16 stand as written: OFF as shipped; no national identifier anywhere; the confirmed html's
UTF-8 bytes are what is signed; the signed artefact is a new document; provider bytes are stored `storeAsService`;
store-then-quarantine-check before parse; refs-only tables; polling only; no SoD on sending beyond the gate; the
provider's own ceremony expiry; no notice; terminal statuses free the document; one provider per request with no
fallback; JSON with no auth header; no AI path.

Also taken, each the most conservative option (each is listed in §8 where it could change an answer):
1. **A COMPLETED document is never re-sent** (409 `ESIGN_ALREADY_SIGNED`), even after its request has ended. A second
   signing of the same document would make two artefacts of record.
2. **A refresh of a COMPLETED request is allowed**, to detect a differing re-delivery. It never relabels and never
   lands a second artefact (but see review nit 6).
3. **A disabled policy blocks refresh and the sweep**, not only new requests. Switching the lane off stops all
   provider traffic; open requests wait.
4. **Cancel is recorded locally first, then the provider is told**, and the provider's answer never reopens the
   request. A refusal before any byte leaves (the provider no longer approved, or off the channel) is recorded
   `PROVIDER_NOT_TOLD`. A cancel is refused while a send is in flight (review fix 1). Round 2: the step is marked by
   the provider's answer (PROVIDER_TOLD only for a matching 2xx), a switched-off lane calls no provider, and a
   CANCELLED request the provider was not told of may be cancelled again by a person (decision 9).
5. **The withdraw guard is one static call** (`EsignWithdrawGuard.refuseIfOpen`) in one hunk, so the integrator merges
   one line beside U3 lane f.
6. **`system.esign-adapter` is a service by name** (the `system.` rule), so it needs no ACTOR_ROLE record. It is used
   only for the provider's evidence and artefact (`storeAsService`) and the sweep's refreshes.
7. **An identifier-shaped run anywhere in an answer refuses the whole answer**, including one the provider writes as
   escaped or non-ASCII digits. A real provider whose references hold 12+ digits cannot be onboarded on this contract
   (brief, Risks).
8. **A typed value that is not its closed shape is a 400 that echoes nothing.** It was previously possible to reach
   the trail.
9. **A cancelled request may be cancelled again, only to tell the provider** (round 2, u4b-backend-1). This widens
   cancel: before, every cancel of a non-open request was 409. Now a CANCELLED request holding an envelope reference
   and no `PROVIDER_TOLD` cancel step is accepted from a person with `esign-request` and a screened reason: the local
   cancel (reason, person, time, status) is never rewritten, the provider is called once more and the step records
   its answer, audited `ESIGN_CANCEL_RETRIED` (HUMAN). It is the conservative choice because the alternative leaves an
   envelope possibly open at the provider with no way, inside Helix, to try again. Once told, a cancel is 409
   `ESIGN_NOT_CANCELLABLE` naming why; a request with no envelope reference cannot be retried (the message says the
   envelope, if any, must be cancelled at the provider).

There are no changed outputs: every existing read, figure, document and suite is byte-identical. `DocGenService.withdraw`
is unchanged for a document with no open e-sign request.

## 7. What was cut, and what must follow

**Seeder:** `EsignSeeder` writes `ESIGN_POLICY/DEFAULT` only. `MasterSeeder`'s existing `ProtectedAction` loop writes
`ACTION_ROLE/esign-request`, which is declared in `config/base-posture/in-force.d/u4-b.json`.

**Tier 2 item 13, e-stamp, is cut.** The safety net holds: `EsignPolicy.STAMP_BUILT = false` refuses `stamp.enabled:
true` and a non-empty `stampBeforeSign` at submit, at approval and on every read (suite 1). It must follow with:
- migration `V99.8.531__u4b_estamp_requests.sql` and its twin (`estamp_requests`, its own `open_document_key`; steps in
  `esign_steps` under `request_kind = ESTAMP`);
- the two maker-checker actions;
- the duty entered by one person and authorised by another, never computed (B6);
- `STAMP_BUILT` set to true only in that commit;
- suite sections 11 and 12, with mutations for maker = authoriser and for comparing the duty after rounding.

**Tier 3 item 16, apply to the execution tracker, is cut.** The tracker stays manual. A follow-up needs:
- two NEW `DocumentExecutionService` methods (mark the pinned signatories SIGNED; record the signed artefact as
  received);
- `POST /api/esign/requests/{ref}/apply {reason}`: COMPLETED only, once, by a person;
- suite section 14, with `e2e_doc_execution` unchanged.

**Tier 4 item 17, screens, is cut.** The lane is API only. The `Execution.tsx` "E-sign" fold would need a browser
suite of its own.

**Follow-ups found in review:**
- *A stated artefact timeout (round 3, nd-4; an owner question).* `EsignProviderHttp.EXCHANGE` (10 s) now bounds the
  artefact GET body included, while `maxArtefactBytes` ships at 10 MB (ceiling 20 MB): a 10 MB signed PDF over a link
  of about 5 Mbit/s needs about 16 s, so every refresh of that ceremony would end ARTEFACT_UNUSABLE and the artefact
  never land. The follow-up is a separate, stated artefact timeout (for example a named client
  `decision.esign-provider-artefact`) sized to `maxArtefactBytes`, never an unbounded read. Unchanged this round.
- *The broker's body read (round 2, u4b-backend-4).* `CommodityBrokerHttp` reads its answers the way
  `EsignProviderHttp` did (`ofInputStream`, then a bare read), so a broker that stalls after its headers is not
  bounded by the exchange deadline. It is not this lane's file; the fix is the same bounded subscriber.
- *Overlapping refreshes (nit 6).* A per-request `ClusterLock` (`esign-request/<ref>`) around R2 → S, so overlapping
  refreshes of one COMPLETED ceremony store one artefact.
- *Re-send of a refused signing copy (fix 3).* A live case, once a quarantined signing copy can be planted.

**Mutations not run, with the reason:**
- *"accept a docRef that names no GeneratedDocument."* `generatedId` is the only path from a `docRef` to a document,
  and its refusal is the only branch, so there is no separate line to revert. Suite 3 proves both shapes (an external
  text ref, and a number naming no document) are refused with nothing sent.
- *"roll back on a quarantined signing copy instead of committing FROZEN."* It needs a confirmed document whose html
  carries the EICAR string, which only a clause text can give, and `ClauseTexts` is off limits. The FROZEN branch is in
  the request transaction, not proved live.
- The Tier 2 e-stamp mutations, because e-stamp is not built.

## 8. Open questions for the owner

The defaults above apply until each is answered.
- **B1 / Q7. Legal review.** Which provider class, which methods and which documents may be signed electronically?
  Until then the lane stays OFF. Enabling is a policy record (`enabled`, `templates`, `methods`) plus one approved
  provider and its host on the ESIGN channel. No code change is needed.
- **B2. HTML or PDF.** Will the provider sign the HTML signing copy, or must Helix render a PDF? A renderer is a new
  dependency (SBOM, air-gap) and a reproducibility rule for the pin.
- **B4. The certificate.** Does the chosen provider's certificate profile carry a national ID in clear inside the
  signed PDF? Helix cannot screen compressed artefact bytes.
- **B7. Callbacks or polling?** Polling and the sweep are built. A webhook would be a SERVICE-only door on
  `ApiClientScopes.INTERNAL_ONLY`.
- **B8. Provider authentication.** No auth header is sent. A real provider needs a secret REFERENCE resolved from the
  deployment's store, never a master field.
- **B3 / B9. Signer contact details and retention.** Should Helix send contact details, which would be personal data
  needing a decision-service `PersonalDataCatalog`? And should `EsignEvidence` / `EsignSigned` carry a retention rule?
- **B10. Roles.** Are `CAD_OPS`, `CAD_HEAD` and `CREDIT_ADMIN` the right set to send?
- **Decision 1 above.** Should a document that is already signed ever be re-signed (for example, after a provider
  revocation)? Today it never is.
- **Decision 7 above.** Should a governed, per-field exemption to the identifier screen exist for a provider whose
  references hold 12+ digits? Today there is none.
- **B5 and B6** stand as in the brief. B6 matters only once e-stamp is built.

## 9. Proposed text for the files the integrator edits

**`requireGlobal` lines** (`MasterDataService.java`, in `submit` and in `approve`, after U3 d's `AaConsentPolicy` and
lane a's `FilingEndpointPolicy` / `ChargeFilingRulePolicy` lines, which follow
`CommitteeMeetingPolicy.requireGlobal(...)`):

```java
        // submit (after :112's CommitteeMeetingPolicy line and the U3 d / lane a lines)
        com.helix.common.dms.esign.EsignProviderPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        com.helix.common.dms.esign.EsignPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // approve (after :183's CommitteeMeetingPolicy line and the U3 d / lane a lines)
        com.helix.common.dms.esign.EsignProviderPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.dms.esign.EsignPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
```

Both methods exist and refuse a jurisdiction with a 400 naming the type. Until they are wired, the registry refuses a
jurisdiction line when it reads it (`ESIGN_RECORD_NOT_GLOBAL` / `RECORD_AMBIGUOUS`; suite 1–2, whose jurisdiction case
then reads the 400).

**`docs/DEPLOYMENT-HA-DR.md` rows:**
- §4 (invariants and their keys):
  - `esign-document` / `<generatedDocumentId>`: one open e-sign request per generated document. It is taken with
    `generated-document` / `<generatedDocumentId>` in ONE `lockAll`, as the first statement of the request
    transaction, and backed by the unique index `ux_esign_requests_open (open_document_key)` on both migration lines.
  - `esign-request` / `<request_ref>`: a send, refresh or cancel mark never overwrites a status decided meanwhile. It
    is taken with `generated-document` in ONE `lockAll`, so a landing and `DocGenService.withdraw` serialise on the
    document.
  - No HTTP call is made while either is held.
- §7 (scheduled jobs): `decision.esign-refresh-sweep`, through `ScheduledSweepRunner` (`ClusterLock.runIfFree`), one
  instance per tick. It refreshes ACCEPTED / ARTEFACT_QUARANTINED requests and refreshes nothing while
  `ESIGN_POLICY/DEFAULT` is disabled.
- §8: no new in-JVM state.

**CLAUDE.md bullet**, after "A Murabaha's commodity is bought and sold only through the broker adapter, and the money
waits for the sale":

> - **A generated document is signed only through an approved provider, and the signed copy is a new document** (U4
>   lane b, decision `esign/`, helix-common `dms/esign/`, decision V99.8.530; e-stamp is not built).
>   - **Two keys.** An APPROVED, licensed, global `ESIGN_PROVIDER` (`EsignProviderPolicy`, checked at submit,
>     approval and every read) and its exact host on the `ESIGN` egress channel (`HELIX_ESIGN_EGRESS_ALLOWED_HOSTS`,
>     loopback by default). `ESIGN_POLICY/DEFAULT` ships `enabled: false` and no provider ships: enabling waits for the
>     bank's legal review.
>   - **The request** is a person's act (`esign-request`) on a CONFIRMED / ISSUED document, one open per document
>     (`KeyedLock("esign-document")` with the document's `generated-document` key in one `lockAll`, plus a unique
>     index). The typed provider code and method are checked against their closed shapes before anything is audited.
>     The confirmed html's UTF-8 bytes are pinned by sha256 and stored as the signing copy. A cancel waits for a send
>     in flight (`ESIGN_SEND_IN_PROGRESS`); a cancel's step states the provider's answer (only a matching 2xx is
>     `PROVIDER_TOLD`), and a cancelled request the provider was not told of is cancelled again by a person.
>   - **No national identifier** is sent, stored or audited. An answer with a run of 12+ digits (any script, JSON
>     escapes decoded) is refused before a byte is kept. Every other answer is DMS evidence, checked for quarantine
>     before it is parsed against a closed schema.
>   - **Landing.** The signed artefact lands only when the document hash, the signers and its recomputed sha256 match,
>     as a NEW StoredDocument (E1), idempotent through `IngestionGuard` (`SourceSystem.ESIGN_PROVIDER`). A differing
>     re-delivery is recorded, never relabelled. An open request blocks the document's withdrawal.
>   - **Unchanged:** the `GeneratedDocument`, the execution tracker and every figure of record (`e2e_esign_estamp`).

**`docs/FEATURE-COVERAGE.md` row:** `| E-sign of generated documents (U4 lane b) | decision esign/, helix-common
dms/esign/ | Built, shipped OFF (legal review); e-stamp, apply-to-tracker and screens not built |
e2e_esign_estamp |`.

**Timeout tuple:** none. The suite fits the default 900 s.

## 10. Round 2 — integration review

The integration review of `3ce70ca` (round 2) found one product defect (backend-1), three smaller backend findings,
two text findings and a set of suite checks that passed whatever the code did. Each fix is its own commit on this
branch, after `origin/product/base` (`d94c71d7`: U2 lane d, U3 lane d) was merged in (`a04adc1`). Lane a is not merged.

### Findings and what changed

| Finding | Verdict | Change | Commit | Proof |
|---|---|---|---|---|
| **u4b-backend-1** a cancel step read PROVIDER_TOLD whenever the exchange did not fail (a 409, a 500 or a non-cancel 200 included), and a cancelled request could never tell the provider again | Fixed | The step is marked by the answer: `PROVIDER_TOLD` only for a 2xx of the closed cancel shape (`EsignContract.CANCEL_ANSWER_KEYS`, this request and envelope, status CANCELLED); `PROVIDER_REFUSED` (4xx); `PROVIDER_NOT_TOLD` (5xx, unanswered); `ANSWER_INVALID` (another 2xx). A CANCELLED request with an envelope and no PROVIDER_TOLD step is cancelled again by a person (`ESIGN_CANCEL_RETRIED`, decision 9); once told, 409 `ESIGN_NOT_CANCELLABLE` | `1dc60ff`, docs `9128d2c` | [13 cancel]: four outcomes in turn, each with its HTTP status, the provider called once each, the first cancel's reason and person kept; a fifth cancel 409; three retries audited HUMAN. R1a, R1b |
| **u4b-backend-2** cancel called the provider while the lane was switched off | Fixed | `cancel()` reads the enabled policy before the provider; off, the step is PROVIDER_NOT_TOLD naming ESIGN_DISABLED | `50bcb18` | [13 disabled]: off, nothing called; on again, the retry is PROVIDER_TOLD. R2 |
| **u4b-backend-3** the cancel reason was not screened for an identifier-shaped run | Fixed | 400 before anything is read or written | `89cd5b9` | [13]: 400, still open, provider not called, the run in no answer, view or event. R3 |
| **u4b-backend-4** a provider stalling its body after the headers was not bounded by the exchange deadline (`ofInputStream`, bare read) | Fixed | A bounded body subscriber (portfolio's `CbsHttp.Bounded`, copied) collects at most cap + 1 bytes inside the exchange | `6fb689c` | [6] body_stall: answered within 12 s, REFRESH_FAILED `ESIGN_PROVIDER_UNREACHABLE`, still ACCEPTED, no evidence. R4 (15.0 s with the old read) |
| **u4b-backend-5** handoff item 3 said `esign-request` gates the sweep's run-now | Text corrected, no code | Item 3 now says run-now is any named person's act (403 for a SERVICE or AI principal, `OperatorGate`), as brief item 14 says | this commit | — |
| **u4b-backend-6** the screen allows only an ASCII space or hyphen between digits | Refuted by the integrator | None: the brief prescribes that pattern; a wider set is a brief change | — | — |
| **u4b-backend-7 / u4b-suites-docs-1** the `airgap_check.py` `run()` anchor | The integrator's, at merge | None | — | — |
| **u4b-suites-docs-2** no case for a principal DECLARED SERVICE under an ordinary dotted name | Fixed, with one change from the review's example | `esign.integration` is declared SERVICE and given CAD_OPS in [3]; request and run-now as it are 403 by kind. **The example `powerbi.reader` cannot prove it:** helix-common `ReadOnlyPrincipalGuard` refuses its every write 403 `READ_ONLY_PRINCIPAL` before the e-sign gate runs, so the check would pass with the person rule removed | `4880541` | R5 (16 failures: the declared principal sends, then later cases cascade) |
| **u4b-suites-docs-3** the sweep's own timer could refresh between the suite's steps, and run-now's answer was not read | Fixed | `HELIX_ESIGN_REFRESH_SWEEP_SECONDS=86400` on the private boot; [13] asserts `ran`, `RAN`, `refreshed >= 1`; disabled `refreshed == 0` and "switched off" | `4880541` | R6 |
| **u4b-suites-docs-4** section 9's figures snapshot compared two empty reads | Fixed | `deal()` spreads, confirms, rates, confirms, prices capital and pricing; [4] asserts a grade and a PD (and a rate when pricing answered). `EsignService` holds no risk, origination, limit or portfolio client | `4880541` | R7 (suite mutation: the rating steps dropped) |
| **u4b-suites-docs-5** side_swap passed via the signer hash with the side line deleted | Fixed | [6] asserts "side differs"; new method_differs asserts "method differs"; M8 restated (§4) | `4880541` | R8 |
| **u4b-suites-docs-6** the catalogue entries had no note | Fixed | A note on each, per the review's text | `17c2045` | lint, catalogue check, tsc, vite |
| **u4b-suites-docs-7** artefact refusals, envelope / contract mismatches, method mismatch and the second egress check were unproved | Fixed | Stub modes `artefact_over_cap`, `artefact_not_pdf`, `envelope_ref_differs`, `contract_differs`, `method_differs` and a status hook; EsignSigned counts; the ESIGN channel dropped during the status GET | `4880541` | R9, R10, R11 |

The suite and stub changes are one commit (`4880541`) because the cases of several findings share hunks; its message
lists them per finding.

### Mutation proofs (round 2)

Driver: `mutate3.py` in the session scratchpad, one mutation at a time on the round-2 code, the decision jar checked
newer than the mutation, the suite on its own private stack, then reverted. R7 changes only the suite, so it needs no
build: its first run used the jar R6 left behind and also failed R6's check; it was re-run alone after a clean build
of the shipped code, and that run is the row below. The suite on the shipped code: **167 passed, 0 failed**.

| # | Mutation | Result | Failing check(s) |
|---|---|---|---|
| R1a | mark the cancel PROVIDER_TOLD whenever the exchange did not fail (the old mark) | 162 / 5 | [13 cancel] cancel_refused expected PROVIDER_REFUSED; then no retry, so cancel_error, cancel_replay, accept and the retry audit fail |
| R1b | refuse every cancel of a non-open request (no retry) | 162 / 5 | [13 cancel] cancel_error, cancel_replay, accept (409); the retry audit; [13 disabled] the told retry |
| R2 | no policy read in `cancel()` | 165 / 2 | [13 disabled] the cancel while off called the provider; the retry after (already told, 409) |
| R3 | no screen on the cancel reason | 164 / 3 | [13] the run reason is 400 (it cancelled); then the next two [13] checks on the same request |
| R4 | `ofInputStream` and a bare `readNBytes` | 166 / 1 | [6] body_stall answered in 15.0 s, not within 12 s |
| R5 | the person rule by name only (`system.*`) | 151 / 16 | [3] the declared SERVICE principal sent (200); the open request it left cascades through [3] and [4] |
| R6 | the sweep without its disabled early return | 166 / 1 | [13] disabled: `refreshed` 0 but a per-request failure instead of "switched off" |
| R7 | (suite) `deal()` without its rating, capital and pricing steps | 166 / 1 | [4] the figures-of-record snapshot is vacuous (grade, PD and rate null) |
| R8 | the signer side compare line deleted alone | 166 / 1 | [6] the sides swapped: FROZEN, but "side differs" absent (the hash froze it) |
| R9 | no `%PDF-` test on the artefact | 166 / 1 | [6] an artefact that is not a PDF COMPLETED |
| R10 | store `EsignSigned` before the sha check | 164 / 3 | [6] artefact_sha_differs stored an EsignSigned; [5] complete and replay (a second stored artefact) |
| R11 | the artefact GET on R1's provider (no second egress check) | 166 / 1 | [6 egress] the artefact was fetched after the host left the channel |

### Verification (round 2)

- **Build:** `mvn -o -DskipTests -Dmaven.compiler.release=21 clean package` (the flag on the command line only), 12
  jars, after the last code change and before the regression.
- **The lane suite:** `e2e_esign_estamp` **167 passed, 0 failed** (141 in round 1), on its own private stack.
- **Static checks:** `check_client_content.py` 0 hits; `check_migration_parity.py` OK; `check_masters_catalogue.py`
  OK (97 seeded types, 110 entries); `check_http_client_timeouts.py` OK; `gen_http_client_inventory.py --check` up to
  date; `check_pinned_supply_chain.py` OK. No migration in this round (`esign_steps.outcome` is `varchar(60)`).
- **Frontend:** `ui-contract-lint --strict` on `Masters.tsx` 0 violations; `tsc --noEmit` and `vite build` OK.
- **Base posture:** `e2e_base_posture --live` **31 / 0** on a fresh `HELIX_DATA_DIR`, before any suite.
- **Full regression** at `ce585e6`, the same fresh store, after the base-posture run: **262 suites, 21,369 passed,
  0 failed, 5,705 s**, Overall PASS (`regression-reports/20261225T153807.md`).
  - Against the reference `20261225T093652` at `fbbfb684` (261 suites, 21,200 passed, 0 failed): +1 suite
    (`e2e_esign_estamp`, 167) and +169 assertions. The only other suite whose count differs is `e2e_airgap_check`,
    84 → 86: this lane's own two checks (the `EGRESS_ESIGN` presence and its plant, §1 item 12). Every other suite's
    count is identical. 21,200 + 167 + 2 = 21,369.
  - The neighbour suites in that run: `e2e_doc_execution` 35 / 0, `e2e_doc_compare` 25 / 0,
    `e2e_document_integrity` 68 / 0, `e2e_commodity_murabaha` 102 / 0, `e2e_cbs_writeback` 173 / 0,
    `e2e_airgap_check` 86 / 0, `e2e_base_posture` 31 / 0, `e2e_postgres_profile` 142 / 0.

### Follow-ups added in round 2

- `CommodityBrokerHttp` reads like the old `EsignProviderHttp` (§7); not this lane's file.
- Nothing waits for an approval: no step of this round needed one.

## 11. Round 3 — integration review

Round 2 was verified READY_WITH_FOLLOWUPS at `414bb4a`. Round 3's items, on top of it (product/base not merged again):

| Item | Change | Proof |
|---|---|---|
| **nd-1** a retried cancel screened its reason and dropped it, and its summary said "Told the provider again" before the provider was called | `ESIGN_CANCEL_RETRIED` carries `detail(live)` plus `retryReason` (cut to 1000, already screened) and reads "Asked to tell the provider again of the cancel of e-sign request <ref>"; the CANCEL step after it states the outcome. The recorded reason is the default until the owner answers whether the trail keeps it | [13 cancel]: the three retry events carry the reasons sent for cancel_error, cancel_replay and accept, and none says "Told the provider again". Mutation N1 |
| **nd-3** artefact_over_cap passed through the "not a PDF" test with the over-cap branch deleted | Each artefact mode asserts its own note on the last ARTEFACT step ("longer than" / "not a PDF"); the product's notes are unchanged | Mutation N2 |
| **nd-4** the 10 s exchange now bounds a 10 MB artefact GET | No code change (owner question); a follow-up in §7 | — |
| **nd-5** the contract block showed `Idempotency-Key` only on the send | INTEGRATIONS §2i: the header on the cancel POST, and the per-operation de-duplication sentence | Text only |
| **nd-2** a double-submitted cancel of an ACCEPTED request is recorded as a retry | **Residual, not changed.** The second call waits on the lock, then sees CANCELLED with an envelope and no PROVIDER_TOLD step (the first call's POST runs after its commit), audits `ESIGN_CANCEL_RETRIED` and posts a second `/cancel` under the same key. It is harmless: the provider de-duplicates and both steps are recorded. An in-flight marker would need its own window, a new 409 and a stalling stub mode to prove it | — |

**Mutations** (one at a time; decision-service rebuilt with each in place, then restored):

| # | Mutation | Result | Failing check |
|---|---|---|---|
| N1 | the old retry audit line (summary "Told the provider again", `detail(live)` only) | 166 / 1 | [13 cancel] each retry is audited … keeps the reason it was sent with, and none claims the provider was told |
| N2 | the over-cap branch deleted (the HTTP-status test becomes the first) | 166 / 1 | [6] an artefact over maxArtefactBytes: ARTEFACT_UNUSABLE ('longer than') — the note read "not a PDF" |

The driver restores a mutated file from the last commit, so its first N2 run (made before the nd-1 fix was committed)
also failed N1's check; N2 was re-run alone after the commit, and that run is the row above.

**Verification:** `mvn -q -o -pl decision-service -am package -DskipTests -Dmaven.compiler.release=21` on the restored
code (`git status` shows no Java change); `e2e_esign_estamp` live on its own private stack **167 passed, 0 failed**
(the same count as round 2: two checks were made stricter, none added); `python3 -m py_compile
scripts/e2e_esign_estamp.py` OK; `check_client_content.py` 0 hits. The full regression is the integrator's at merge.
