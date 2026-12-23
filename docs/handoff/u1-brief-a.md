# Fast build, week U1, lane a: brief

Read `docs/handoff/u1-brief-common.md` first; its rules bind this lane.

**This brief is normative for every shared artefact it defines:**
- the overlay format `helix.overlay/1`, the tool `scripts/apply_overlay.py`, its step kinds, roles, receipt, identity, modes and exit codes;
- the policy file `scripts/client_content_policy.json` (contract `helix.content-policy/1`), `scripts/check_client_content.py`, `scripts/check_overlay_thin.py` and the CI job `content-guard`;
- the client suite hook (`client/<name>/regression.json`) and `perf_load_suite.py --targets`;
- the `JURISDICTION_AVAILABILITY` master, its validator and `JurisdictionAvailabilitySeeder`;
- the suite names `e2e_base_posture`, `e2e_jurisdiction_availability`, `e2e_reason_text_languages` and `e2e_overlay_applier`.

A client branch's plan refers to these definitions and never restates them. If you must change one, change it here and in `docs/OVERLAYS.md`, and list the change in your handoff §6.

**Lane a: base posture, guards and the overlay tool.** It covers:
- **Guards.** A client-content check, a thin-overlay check, a client suite hook in `run_regression.py`, a perf `--targets` option and the CI wiring.
- **Reason-text languages.** A generic fix for a validator trap: once a language is retired, every edit of a seeded reason code is refused.
- **Onboarding availability.** A governed `JURISDICTION_AVAILABILITY` master replaces the hard-coded onboarding exclusion. BH-CBB is hidden from onboarding.
- **A neutral identity-type order** in the seeded identity policy.
- **The base-posture audit.** A read-only suite that classifies every seeded record.
- **The overlay tool.** `scripts/apply_overlay.py` (format `helix.overlay/1`) and its proof on a private ENFORCED stack.

**The lane never moves a figure of record.** It changes no seed payload except the identity-type order and the new records listed here.

**Branch, block, handoff.**
- Branch `claude/ubi-u1-a-posture`, created from the cut commit your session prompt names.
- Block `340`–`349` on every service; no migration is expected.
- Handoff `docs/handoff/u1-lane-a.md`.
- The diff touches helix-common, so always build with `clean`.
- Besides the single-owner files in the common brief, lane a alone edits `config-service/.../service/MasterDataService.java`, at the two `requireGlobal` sites only (item 8).

**What this lane builds on.** These were verified on `product/base` at `16ad25b8`. Re-check each one verbatim at `<cut>`.
- **Rule packs** (`config-service/.../api/ConfigController.java`, `@RequestMapping("/api")` `:26`):
  - `GET /rulepacks` `:55` (the active pack by jurisdiction and type);
  - `/rulepacks/history` `:60`;
  - `/rulepacks/lookup?code=&version=` `:69`;
  - `GET /rulepacks/{id}` `:80`;
  - `POST /rulepacks/{id}/signoff?control=` `:89`;
  - `POST /rulepacks/{id}/preview-ack` `:104`;
  - `POST /rulepacks` `:114` (create a draft);
  - `/rulepacks/drafts` `:171`.
- **What a draft records.**
  - `CreateRulePackRequest(jurisdiction, type, code, payload, effectiveFrom, rationale)` (`:177-179`) has NO `basedOnVersion`, so a client cannot pass one.
  - The server stamps it. `ConfigService.doCreateDraft` takes `KeyedLock("rule-packs", "all")`, sets the version to max + 1 on the (jurisdiction, type) line, and sets `basedOnVersion` to the line's head.
  - The head is `headVersion` (`ConfigService.java:108`): the highest ACTIVE version of (jurisdiction, type), else 0.
  - The stale guard `staleReason` (`:844`) refuses a draft whose `basedOnVersion` is no longer the head. It runs only at the ACTIVATING sign-off (`:740`), the second of the two signatures.
  - `RulePack.basedOnVersion` (`RulePack.java:88`) is serialised on every pack read.
- **The 16 BH-CBB packs.**
  - `seedCbb` (`RulePackSeeder.java:174-201`) seeds them through `unsignedPack` (`:1007`): v1, `active=false`, `createdBy "seed"`, `basedOnVersion 0`, and only on an empty line.
  - Every BH-CBB line therefore has head 0 and no version in force.
  - The payloads carry no marker. The comment at `:171-173` says "illustrative" is only in the pack code (`cbb_*_illustrative`, `workflow_mid_corp_cbb_illustrative`).
  - `RulePackSeeder` is `@Component` with no `@Order` (`:26`).
- **Masters** (`MasterController.java`):
  - field pairs: `reportSchedules` `:66-67`, `language` `:68-69`, `security` `:70-71`;
  - `gate(masterType, recordKey, payload)` `:99`, which receives NO jurisdiction; the `reportSchedules` gate line is `:148`;
  - `POST /{type}` `:184` (body `recordKey`, `jurisdiction`, `payload`, `comment`);
  - `GET /{type}/{key}?jurisdiction=` `:163`;
  - `/queue/pending` `:178`;
  - `POST /records/{id}/approve` `:223`.
- **Master records** (`MasterDataService.java`):
  - `submit` `:88` calls `LanguageMasterValidator.requireGlobal` (`:94`) and `CbsEndpointPolicy.requireGlobal` (`:96`) with the jurisdiction;
  - `bulkSubmit` `:126` calls `submit` per row;
  - `approve` `:143` calls both `requireGlobal`s again at `:162-163`;
  - `findActive(type, key)` `:391` returns an `Optional`: the null-jurisdiction ACTIVE record first, else any ACTIVE record of that type and key;
  - `seedIfAbsent` (`:336`, `:354`) does not validate.
- **Governance types.** `GovernanceControlAuthority.java:68-71` lists GOVERNANCE_POSTURE, ACTOR_ROLE, ACTION_ROLE, ASSIGNMENT_POOL, LOGIN_POLICY and API_CLIENT. Their maker and their checker must both hold ACCESS_ADMIN (`:74`).
- **Authorities** (helix-common `rbac/ProtectedAction.java`):
  - `RULEPACK_SIGNOFF_POLICY` `:147` (POLICY_APPROVER);
  - `RULEPACK_SIGNOFF_MODEL_RISK` `:149` (MODEL_RISK);
  - `LANGUAGE_DEFAULT_SWITCH` `:350` (ACCESS_ADMIN, COMPLIANCE).
  - FX proposal and approval need TREASURY_OPS or MARKET_DATA: `FxRefreshAuthority.java:53`, enforced for the maker at `EodService.java:120` and for the checker at `:133`.
- **The other doors:**
  - FX: `EodController.java` (`/api/limits/eod` `:23`): GET `fx/proposals` `:58`, POST `:64`, approve `:71`, reject `:79`;
  - the default switch: `LanguageDefaultSwitchController.java` (`/api/languages/default-switch` `:20`): request `:33-34`, approve `:40`, reject `:47`;
  - previews: `CalibrationController.java:29` / `:40` (`/api/risk/calibration/preview`); `StagingPreviewController.java:14` / `:23` (`/api/provisioning/staging/preview`, optional `packCode` and `version` `:24-25`); `AutoDecisionController.java:37` (`/auto-decision/preview`);
  - the AI CAM module settings: `modules/ai-cam/src/cam/services/master_config/main.py:427-428` (`masters:settings`).
- **Identity:**
  - `AuthController.java` (`/api/auth`): `GET /whoami` `:186` returns `{actor}`, the identity the gateway put on the request;
  - `ActorRbacCacheController.java:65`: `GET /api/governance/rbac/principal?actor=` returns `principalKind`, `human` and `roles`;
  - `docker-compose.yml:291`: `HELIX_AUTH_MODE` defaults to PERMISSIVE.

**Priority and cut lines.** Build the tiers in order. Each ends regression-green and committed before the next starts. Cut from the bottom.
- **Tier 1 (must):** items 1–6, the guards and CI.
- **Tier 2 (must):** items 7–10, the reason-text fix, availability, identity order and base posture.
- **Tier 3:** item 11, the overlay tool and its proof.
  - Tier 3b: the `staging` and `auto-decision` preview-ack kinds (assertion 16) and the `module-setting` kind (assertion 17).
  - A kind the suite does not prove is refused by the tool with exit 2 `NOT_PROVED`, by `--validate` as well as by a run. It is never shipped unproved.
  - **Why Tier 3b matters to a client branch.** Every NPA_STAGING sign-off needs `preview-ack staging` (the model-risk sign-off is 409 without it, `ConfigService.java:768-775`), and an AUTO_DECISION_POLICY above SHADOW needs `preview-ack auto-decision` (`:741-748`). A client manifest that signs either uses those kinds (`docs/rfp/BUILD-PLAN-U1-U5.md` §4.6).
  - **If you cut Tier 3b,** say so in handoff §7. The documented fallback, which `docs/OVERLAYS.md` states: the manifest carries no step of a cut kind, and before the `--role model-risk-signer` run the model-risk signer reads the preview and records the ack through the API (`POST /config/api/rulepacks/{id}/preview-ack`, `ConfigController.java:104`). The tool's `signoff` step then passes, because the server sees the ack.
- **Tier 4 (first to cut):** item 12, the demo overlay and `docs/DEMO-POSTURE.md`.

### Tier 1: guards

1. **`scripts/client_content_policy.json`.** Write exactly this shape:
   ```
   {
     "contract": "helix.content-policy/1",
     "deny": [ <the two entries of docs/rfp/BUILD-PLAN-U1-U5.md §0.4, verbatim> ],
     "ownerSupplied": {"legalNames": [], "domains": [], "note": <the note of §0.4, verbatim>},
     "excludeLines": [
       "data:[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+;base64,",
       "[A-Za-z0-9+/]{200,}",
       "\"integrity\": \"sha(256|384|512)-[A-Za-z0-9+/=]+\""
     ],
     "allow": [
       <62 rows {"path": "<exact path>", "why": "applied migration: name and checksum immutable"}>,
       {"path": "regression-reports/**", "why": "recorded runs"},
       {"path": "docs/handoff/*-perf/report.json", "why": "recorded runs"},
       {"path": "docs/rfp/**", "why": "one bank's RFP material; allowed until its client branch holds it"},
       {"path": "scripts/client_content_policy.json", "why": "this file"}
     ]
   }
   ```
   - **The deny entries.** Each is `{pattern, why}`: a case-sensitive whole-word pattern for one client label. The plan holds the literal text, because this brief may not.
   - **The three line exclusions.** Each skips one kind of encoded line:
     - a `data:` URI (`docs/helix-pitch-demo-standalone.html:175-193`, 19 lines, 18 of which hold a label as a substring);
     - an unanchored base64 run of 200 or more characters, such as the 2.1 MB recording inside `<script id="helix-recording" type="application/octet-stream">` at `docs/demo-case/offline/helix-demo-app.html:35`. That line is not a `data:` URI, and a `^…$` anchor would not skip it;
     - a lockfile integrity hash (`frontend/package-lock.json`, one line).

     A case-sensitive substring of a client label occurs today only inside these encodings, never as a whole word. A regenerated encoding could make it one.
   - **The 62 allow rows** are these 31 versions on both migration lines. Write the exact paths with `git ls-files '<svc>/src/main/resources/db/migration*/V<ver>__*'`.

     | Service | Versions |
     |---|---|
     | config-service | V2.160, V2.190, V2.230, V2.290 |
     | counterparty-service | V109.180, V109.240, V109.300, V109.301 |
     | decision-service | V99.8.110, V99.8.150, V99.8.160, V99.8.210, V99.8.220, V99.8.250, V99.8.260, V99.8.270, V99.8.271, V99.8.272, V99.8.273, V99.8.274, V99.8.290, V99.8.310, V99.8.311, V99.8.312, V99.8.330 |
     | limit-service | V2.270 |
     | origination-service | V106.110, V106.270, V106.310 |
     | workflow-service | V1.250, V1.310 |

     They name a client label or the word Bahrain, and an applied migration's name and checksum never change.
   - In the handoff, state which of the 31 carry a deny token and which name only the jurisdiction.
2. **`scripts/check_client_content.py`.** It reads every pattern, name, exclusion and allow row from the policy, so the script itself names no client.
   - **Rule (a), base mode.** A top-level `client/` directory fails. This catches an accidental reverse merge.
   - **Rule (b).** A tracked text file fails when its content or its path matches a deny pattern, or an `ownerSupplied` name or domain, outside the allowlist.
     - `ownerSupplied` entries are matched case-sensitively, as whole phrases.
     - Content is matched through `git grep -nwI`, so binary files are skipped (`docs/demo-assets/10-docgen.png` matches only as binary).
     - A line matching an `excludeLines` pattern is skipped.
   - **Client mode** (`--ref client/<name>`).
     - The overlay root `client/<name>/` is skipped.
     - Any other `client/<other>/` directory fails.
     - The rest of the tree is held to rule (b).
   - **Mode detection.** A `--ref` value starting with `client/` is client mode, and the next path segment is the name. Any other value is base mode. CI passes `${{ github.base_ref || github.ref_name }}`; on a pull request `github.ref` is `refs/pull/N/merge`, so it cannot be used.
   - **Output and exit codes.**
     - Each hit prints as `path:line: <why>` with the line cut to 160 characters.
     - `--report` prints the hits and exits 0. This is the U1 setting.
     - Without `--report`, a hit exits 1.
     - A policy that does not parse, or a `--ref` that does not resolve, exits 2.
   - **`--selftest`.** It builds every fixture at run time, in a temporary git repository, from the policy's own patterns. The plants:
     1. a Java comment holding the token (hit);
     2. a path hit, `application-<token>.yml`;
     3. a `data:` URI line holding the token in the same case (skipped);
     4. a `<script>` line whose 200-character base64 run holds the token (skipped);
     5. an `"integrity": "sha512-…"` line holding the token (skipped);
     6. a plain prose line holding the token (hit);
     7. a pinned migration holding the token (allowed);
     8. an unpinned migration holding the token (hit);
     9. a lower-case `claude/<lower-case token>-x` ref (no hit);
     10. a `docs/rfp/` hit (allowed);
     11. a top-level `client/` directory in base mode (fails);
     12. in client mode, a hit under `client/<name>/` (skipped) and one outside it (hit);
     13. an `ownerSupplied` legal name as a whole phrase (hit), and its first word alone (no hit).
   - **Run it.** Run `--report` on your branch and list every hit in the handoff. The relabel series left none outside `docs/rfp/`. The acceptance command at `16ad25b8`, with the two tokens from the plan, printed nothing:
     ```
     git grep -nwI -e <token1> -e <token2> -- . ':!*/db/migration/*' ':!*/db/migration-postgres/*' ':!regression-reports' ':!docs/handoff/*-perf/report.json' ':!docs/rfp'
     ```
3. **`scripts/run_regression.py` client hook.**
   - **Where it reads.** After `SUITES` (`:79-321`), read every `client/*/regression.json`. Each entry is `{name, script, description}`.
   - **How entries are added.** Normalise each entry to a `(name, description)` 2-tuple, because `SUITES` is unpacked as pairs at `:482` (`next(d for s, d in SUITES …)`) and `:721` (`for name, _ in SUITES`). Insert the tuples directly BEFORE `e2e_lifecycle_rekyc`, which stays last.
   - **How a client suite runs.** `run_suite` (`:338-339`) builds `scripts/<name>.py`. Keep a name → script-path map that it consults first.
   - **Refusals.** A name that collides with a base suite, or a script path outside `client/<name>/`, is exit 2 naming it.
   - **`--list`.** There is no such flag today; argument parsing is `_arg` (`:564`) and `--render-only`. Add it: it prints every suite with its source (`base` or `client/<name>/regression.json`) and exits without starting anything.
   - **Unchanged.** With no `client/` directory, `SUITES` and every output are byte-identical. `LANE_SUITES` (`:39-57`) is the provider-lane manifest and is unrelated; leave it alone.
4. **`scripts/check_overlay_thin.py`.**
   - **Call.** `--ref client/<name> --base origin/product/base`.
   - **What fails it** (exit 1):
     - `git diff --name-only <base>...HEAD` lists a path outside `client/<name>/`;
     - it lists a `.java`, `.sql`, `.ts`, `.tsx`, `.css`, `.yml` or `.yaml` file inside it.
   - **The manifest.** When `client/<name>/overlay/manifest.json` exists, it runs `python3 scripts/apply_overlay.py --validate <that file>` (item 11) and fails if that exits non-zero.
   - **Exit 2,** with a plain message:
     - when `<base>` is not available (a shallow clone);
     - when a manifest exists but `scripts/apply_overlay.py` does not.
   - **`--selftest`** runs in a temporary repository. Its plants: a path outside the root, a `.java` inside it, a valid manifest, and an invalid one.
5. **`scripts/perf_load_suite.py`.**
   - `TARGETS` (`:55`) is fixed today. Add `--targets <file>`, defaulting to `config/perf/targets.json`.
   - `--selftest` (`:653`) also validates a second, temporary targets file.
6. **`.github/workflows/ci.yml`.** These and lane e's step are the only workflow edits.
   - **Triggers.** Today they are `pull_request:` with no filter, `push:` `branches: [main]` (`:8`) and `workflow_dispatch`. Change `:8` to `branches: [main, product/base, 'client/**']`.
   - **A new job `content-guard`,** after `deploy-perf-static` (which ends at `:41`):
     - one `actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0` step, with `persist-credentials: false` and `fetch-depth: 0`;
     - `python3 scripts/check_client_content.py --selftest`;
     - `python3 scripts/check_client_content.py --ref "$REF" --report`, with `REF: ${{ github.base_ref || github.ref_name }}` in the step's `env`;
     - `python3 scripts/check_overlay_thin.py --selftest`;
     - `python3 scripts/check_overlay_thin.py --ref "$REF" --base origin/product/base`, under `if: startsWith(github.base_ref || github.ref_name, 'client/')`;
     - `python3 scripts/run_regression.py --list`.
   - The integrator, not you, removes `--report` at the end of the week.
   - `check_pinned_supply_chain.py` must stay green.

### Tier 2: posture

7. **The reason-text language fix** (a generic validator fix). Its suite is `e2e_reason_text_languages`. `scripts/e2e_arabic_rtl.py` is NOT edited.
   - **The trap.**
     - `DecisioningMasterValidator.customerTextLanguages` (`config-service/.../service/DecisioningMasterValidator.java:122-142`, called from `:32`) requires every `customerTexts` language of a DECLINE_REASON to be ACTIVE unless the record is retiring.
     - `DecisioningSeeder.java:89-93` seeds `customerTexts.ar` without validation.
     - So a bank that retires `ar` can no longer edit any seeded reason code (400 "is not an active Language").
   - **The fix.**
     - Pass `recordKey` from `validate(masterType, recordKey, payload)` (`:27`) into `customerTextLanguages`.
     - Read the live record with `MasterDataService.findActive(masterType, recordKey)` (`MasterDataService.java:391`). The rule reads "the live ACTIVE record of that type and key, as `findActive` resolves it": the null-jurisdiction record first, else any ACTIVE one. The validator receives no jurisdiction, and the seeded reason codes are global records, so this is the rule to implement. Do not invent a jurisdiction match.
     - `DecisioningMasterValidator` already injects `MasterDataService` (`masters`, `:21-25`); use that field. `customerTextLanguages` already builds its `LanguageMasterValidator` from it (`:126`).
     - On such a record, a `customerTexts` language that the live record already carries may be a governed but retired LANGUAGE (`languages.languageRecord(lang)`, `LanguageMasterValidator.java:131`). Its text may be kept or corrected. The script and shipped-language checks still apply.
     - A language key the live record does not carry, and every key on a NEW record, must still be ACTIVE (`activeLanguage`, `:123`). The message is unchanged ("is not an active Language").
     - An unknown language is still 400.
   - **Why this rule.** It mirrors the rule `scripts/e2e_arabic_rtl.py` §3b (`:371-462`) pins: a retired language's dependents are retired or corrected, never newly translated. Its EMAIL_TEMPLATE precedent is `LanguageMasterValidator.java:291-295`.
   - **Must stay green, unmodified:**
     - `e2e_arabic_rtl.py:461-462`: a NEW code with a retired-language text is refused;
     - `:447-448`: retiring a code that keeps such a text is accepted.
   - **Rejected alternative.** Changing the retirement path instead. It would block a language's retirement, or need cascade edits.
   - **Suite `scripts/e2e_reason_text_languages.py`,** on the shared stack, following §3b's probe pattern. Use your own probe code (not `zz`, which §3b uses at `:50`), Latin script, a run suffix, and maker ≠ checker through `/config/api/masters/records/{id}/approve`. The steps:
     1. Create LANGUAGE `<probe>` active, and DECLINE_REASON `DR_TXT_<suffix>` with `customerTexts` `{<probe>: …}`.
     2. Retire `<probe>`.
     3. Submit and approve an edit of `DR_TXT_<suffix>` that is not a retirement and keeps the `<probe>` text: both 200. This is the mutation-proof case.
     4. Correct the `<probe>` text in Latin script: accepted.
     5. The same key with a non-Latin text: refused, needle "script".
     6. A second retired probe language key, not on the live record: refused, needle "not an active".
     7. A NEW code carrying `<probe>`: refused, needle "not an active".
     8. An unknown language key: 400.
     9. Read-only: the seeded DECLINE_REASON records carry `customerTexts.ar`, which is the trap's precondition.
     10. `finally`: retire the probe code, and leave nothing pending.
8. **`JURISDICTION_AVAILABILITY`.** It is a governed onboarding flag, as strong as today's literal; it blocks nothing at the API.
   - **Record.** `JURISDICTION_AVAILABILITY/<profileCode>`. Its payload is exactly `{onboarding: boolean}`; any other key, a missing key or a non-boolean is 400.
   - **Global only.** A jurisdiction is 400, through a static `JurisdictionAvailabilityValidator.requireGlobal(masterType, recordKey, jurisdiction)`.
     - It is called beside the two existing calls in `MasterDataService.submit` (`:94-96`), which bulk reaches through `:126`, and in `approve` (`:162-163`).
     - It is NOT in `gate()`, which never sees the jurisdiction.
   - **Validator.** `config-service/.../service/JurisdictionAvailabilityValidator.java`, a config bean that reads the jurisdiction profiles. The key must name an existing profile, and the payload rules above apply.
     - Field: a new `@Autowired(required = false)` pair after the `security` pair (`MasterController.java:70-71`).
     - Call: `if (jurisdictionAvailability != null) jurisdictionAvailability.validate(masterType, recordKey, payload);` after the `reportSchedules` gate line (`:148`).
   - **Seed.** `JurisdictionAvailabilitySeeder` `@Order(32)` seeds `AE-CBUAE {onboarding:false}` and `BH-CBB {onboarding:false}`, both ACTIVE and global. There is no IN-RBI record: an absent record means the jurisdiction is offered.
     - It uses `masters.seedIfAbsent`, which does not validate. The profiles are created later by the unordered `RulePackSeeder`, so a validating seeder would refuse both records on a fresh store.
     - Absent-only seeding also adds these records to an existing store on its next boot. That is intended: it hides BH-CBB there too.
     - Copy `ServicingSeeder.java` (`@Order(30)`).
   - **UI.** In `frontend/src/pages/onboarding-shared.tsx:9-28`:
     - replace `NOT_ONBOARDABLE` (`:15`) and its `allow raw-vocab` comment (`:14`) with a read of `masters.list("JURISDICTION_AVAILABILITY")` (`api.ts:2507-2508`), excluding every code whose ACTIVE record says `onboarding: false`;
     - while either read fails, the hook reports its error and offers nothing, never a guessed list;
     - rewrite the comment `:9-13`.
     - The consumers (`Counterparties.tsx`, `IpNotes.tsx`) are unchanged.
   - **Catalogue.** A `Masters.tsx` entry after the two `BRANDING` lines (`:137-138`), family "Reference / Generic", with a note naming the payload.
   - **Doc.** `docs/JURISDICTION-PACK-BH-CBB.md` "How a bank brings it into force" (steps 1–6, `:58-72`) gains step 7: a maker submits, and a second person approves, `JURISDICTION_AVAILABILITY/BH-CBB {onboarding:true}`, once the packs are in force. Until then BH-CBB is not offered at onboarding.
   - **`frontend/e2e/browser_smoke.mjs:186-200`.**
     - `want` (`:190-193`, today "every active profile except AE-CBUAE") becomes the active profiles less those whose `JURISDICTION_AVAILABILITY` says `onboarding:false`, read from the gateway.
     - Rewrite the comment `:187-189`, which says BH-CBB is offered.
     - Add a check that neither BH-CBB nor AE-CBUAE is offered.
     - The "RBI-only" check at `:186` stays.
   - **Suite `scripts/e2e_jurisdiction_availability.py`.** It asserts:
     - the validator's 400s (an unknown profile, a non-boolean, an extra key, a missing key);
     - a submit carrying a jurisdiction is 400, through `/masters/{type}` and through bulk;
     - maker = checker is 403;
     - the seeded posture;
     - a maker-checker toggle of BH-CBB to `true` appears in `masters.list`, and is restored in `finally`;
     - the seeded payloads, re-submitted through the API, are accepted.
9. **A neutral identity-type order.**
   - In helix-common `IndividualIdentityPolicySchema.java:415-440` (`seed()`), reorder `idTypes`. PASSPORT (`:421`) goes first, then the rest by issuing country: EMIRATES_ID AE (`:422`), CPR BH (`:420`), PAN IN (`:423`).
   - Unchanged: the labels, `onlineChecks` (CPR → BH_EKYC, `:432-433`) and the AADHAAR note (`:437-438`).
   - This reaches fresh installs only: `IndividualsSeeder.java:45` seeds the payload absent-only.
   - The ID-type select has no default (`IndividualsPanel.tsx:102`, placeholder "Choose…"), so only the listing order moves.
   - Run `e2e_individuals`, `e2e_individuals_ekyc_config`, `e2e_individuals_lifecycle` and `frontend/e2e/individuals_ui.mjs` (it selects CPR by value). No suite indexes `idTypes`; confirm that.
10. **`scripts/e2e_base_posture.py`.** It is read-only.
    - **How it classifies.** Every seeded master record and rule pack is classified by its SEEDED version: the history version written by the seeder's principal. Find that name and state it (rule packs use `createdBy "seed"`). Its place in the run does not matter.
    - **Classes:** IN_FORCE, SHIPPED_OFF, ILLUSTRATIVE, JURISDICTION_SCOPED.
    - **Assertions:**
      - every IN_FORCE item is declared, with a reason, in `config/base-posture/in-force.d/*.json`. Write `u1-a.json` and a README for the directory;
      - LANGUAGE: the active set is `{en, ar}` and the default is `en`; `DOCUMENT_LANGUAGE/ar` is inactive;
      - no `CODE_VALUE/FACILITY_TYPE` value classifies as Islamic (`MasterSeeder.java:1599-1612`);
      - no seeded ACTOR_ROLE grants `SHARIA_BOARD`;
      - there is no `COMMODITY_BROKER` record and no approved `EXTERNAL_DATA_PROVIDER`;
      - every BH-CBB rule pack is unsigned and inactive;
      - `JURISDICTION_AVAILABILITY` hides AE-CBUAE and BH-CBB;
      - the seeded identity policy lists PASSPORT first;
      - every switch that CLAUDE.md says ships OFF is off, each read from its own record:
        - `CHANNEL_INTAKE_POLICY`;
        - `valueChainLeads.enabled`;
        - `idExpiryReminders`;
        - `kycSignOffGate` (absent);
        - LOGIN_POLICY step-up;
        - no `CBS_ENDPOINT`;
        - `ELIGIBILITY_POLICY` inactive (`EligibilitySeeds.java:38-40`).

        A switch the suite cannot read is a FAIL, never a pass;
      - no seeded payload matches a deny pattern read from `scripts/client_content_policy.json`.
    - **`--live`** audits the current ACTIVE state instead. The integrator runs it first on the merged stack.

### Tier 3: the overlay tool

11. **`scripts/apply_overlay.py`.** It applies a `helix.overlay/1` manifest through governed public APIs only.
    - **Invocation.**
      - `python3 scripts/apply_overlay.py --validate <manifest>`;
      - `python3 scripts/apply_overlay.py <manifest> [--gateway <url>] [--inputs <file>] [--receipt <file>] [--stage uat|production] [--actor <name>] (--plan | --role <role> | --check)`. `--actor` is accepted under PERMISSIVE only ("Identity").

      `--gateway` defaults to `$HELIX_GATEWAY`, else `http://localhost:8080`. `--stage` defaults to `uat`.
    - **Manifest.**
      - Top level: `{contract: "helix.overlay/1", name, description, illustrative, steps:[…]}`.
      - Each step has `id`, `kind`, `role` (optional; the kind's default below) and the kind's fields.
      - **`after`** (optional): a list of earlier step ids.
        - The tool runs the step only once every named step is in force, read the way `--check` reads it.
        - Until then the step is reported WAITING and nothing is written for it. The run goes on with the role's next step that does not depend on it.
        - WAITING is not a refusal. The run exits 0 and lists the step, and `--check` reports it as drift (exit 3) until it is applied.
        - `--validate` refuses an `after` that names an unknown step or a later one (exit 2), so there is no cycle.
        - A client manifest uses it to order acts that different people run. For example, a record that switches a jurisdiction on waits for the sign-offs of that jurisdiction's packs.
      - **`stages`** (optional): a non-empty list drawn from `uat` and `production`, with no value twice. Absent means both.
        - A step whose `stages` does not include the run's `--stage` is reported SKIPPED_BY_STAGE. Nothing is read or written for it, `--check` does not count it, and an `after` that names it ignores it.
        - `--validate` refuses any other value, an empty list or a repeated value (exit 2).
        - A step whose content differs between the stages is written as two steps, one per stage. A later step's `after` names both, and each run waits only on the one in its own stage. For example, a uat step signs a seeded illustrative version, while its production twin drafts and signs the bank's own version.
      - A value written `{"$file": "<path>", "pointer": "<JSON pointer>"}` is read from a file under the manifest's own directory (`pointer` is optional, RFC 6901). This is how a client manifest applies a copied content file. `--validate` checks that the file exists, parses and holds the pointer (exit 2 otherwise), and refuses a path outside the manifest's directory.
      - A value written `{"$input": "<dotted key>"}` is read from `--inputs <file>`. That file is kept outside git. It holds people, hosts and rates; a secret is never in the manifest or the inputs.
    - **Step kinds** (default role in brackets).
      - `master` [`maker`]: a whole payload, through `POST /config/api/masters/{type}` (`MasterController.java:184`). An optional `jurisdiction` field is passed as given.
      - `master-patch` [`maker`]: ops over the LIVE active record (`GET /config/api/masters/{type}/{key}`, `:163`).
        - The ops are `list-add`, `list-remove` and `merge`, each with a path.
        - The merged payload is submitted as the next version, so a value a bank added since is kept.
      - `master-approve` [`master-checker`]: approves the pending records this run made (from the receipt), showing each diff.
      - `pack` [`maker`]: a whole payload, through `POST /config/api/rulepacks` (`ConfigController.java:114`), landing as an UNSIGNED draft. It carries `jurisdiction`, `type`, `code` and `effectiveFrom`.
      - `pack-patch` [`maker`]: `insert-stage` (after a named stage), `add-block` and `set-key`, applied to a BASE version of the line. The result is POSTed as a new draft.
        - **The base** is the latest version of the (jurisdiction, type) line, active or not (`/rulepacks/history`), or an explicitly named `base: {code, version}` (`/rulepacks/lookup`, `:69`).
        - **What is recorded, and when.** `--plan --receipt <file>` records three things per `pack-patch` step in that local file: the base (id, code, version), the line's latest version, and its head (the highest ACTIVE version, 0 if none). It writes nothing else: no server write and no audit event. A role run reads the three values from the receipt. It records them itself, at the start of the run, only when the receipt holds none for that step.
        - **The tool's own stale check.** The server cannot be told the base: `CreateRulePackRequest` has no `basedOnVersion`. So the role run re-reads the line's history immediately before the POST. If the latest version or the head differs from what the receipt holds, it refuses with exit 1, naming the step, and writes nothing.
        - **The read-back.** After the POST it reads the draft back (`GET /config/api/rulepacks/{id}`, `:80`) and verifies that `basedOnVersion` equals the recorded head. A mismatch is exit 1, naming the step and the draft id.
        - **The server's own guard.** A head that moves after the draft is refused by the stale guard at the activating sign-off (409, `ConfigService.java:740`, `:844`).
        - **A line with no version in force,** such as every BH-CBB line (head 0, v1 unsigned): the patch base is the seeded v1. The result is a v2 draft with `basedOnVersion 0`, and only v2 is signed. v1 stays unsigned and inactive. The stale guard runs only on the ACTIVATING signature, the second of the two (`ConfigService.java:738-740`). So a later first signature of v1 is accepted, and its activating signature is refused 409, because the head is then 2 and v1's `basedOnVersion` is 0 (`:844`). v1 stays inactive.
      - `signoff` [`policy-signer` or `model-risk-signer`, by its `control`]: `POST /config/api/rulepacks/{id}/signoff?control=policy|model-risk` (`:89`). It signs a draft this run made (from the receipt), or a named existing `{code, version}`.
      - `preview-ack` [`model-risk-signer`]: the preview GET, then `POST /config/api/rulepacks/{id}/preview-ack` (`:104`). The previews:
        - `calibration`: `GET /risk/api/risk/calibration/preview?packCode=&version=`;
        - `staging`: `GET /portfolio/api/provisioning/staging/preview?packCode=&version=` (Tier 3b; the parameters are optional, `StagingPreviewController.java:24-25`, and the server's refusal names them, `ConfigService.java:770-774`);
        - `auto-decision`: `GET /decision/api/auto-decision/preview?packCode=&version=` (Tier 3b).

        Read each endpoint's body, and say in the handoff what you found. A truncated or incomplete preview is refused by the server; the tool quotes the refusal.
      - `fx` [`treasury-maker`, then `treasury-checker`]: `POST /limits/api/limits/eod/fx/proposals`, then `…/{id}/approve` (`EodController.java:64`, `:71`).
      - `language-default` [`language-requester`, then `language-approver`]: `POST /config/api/languages/default-switch`, then `/{id}/approve` (`LanguageDefaultSwitchController.java:33-34`, `:40`).
      - `module-setting` [`module-admin`] (Tier 3b): a module's governed settings API, for example AI CAM's `PUT /api/masters/settings` (`main.py:427-428`). Find the gateway route or base URL the module is reached on, and state it.
    - **Roles.** `--role <name>` runs only the steps of that role.
      - **The roles and the authority each needs:**

        | Role | Authority required |
        |---|---|
        | `maker` | a named person; ACCESS_ADMIN for a GOVERNED type (`GovernanceControlAuthority.java:68-71`, `:74`) |
        | `master-checker` | a named person other than the maker; ACCESS_ADMIN for a GOVERNED type |
        | `policy-signer` | POLICY_APPROVER (`RULEPACK_SIGNOFF_POLICY`) |
        | `model-risk-signer` | MODEL_RISK (`RULEPACK_SIGNOFF_MODEL_RISK`): the previews, the preview-acks and the model-risk sign-off |
        | `treasury-maker` | TREASURY_OPS or MARKET_DATA (`FxRefreshAuthority.java:53`) |
        | `treasury-checker` | TREASURY_OPS or MARKET_DATA, and not the FX maker |
        | `language-requester` | ACCESS_ADMIN or COMPLIANCE (`LANGUAGE_DEFAULT_SWITCH`) |
        | `language-approver` | ACCESS_ADMIN or COMPLIANCE, and not the requester |
        | `module-admin` | the module's own `masters:settings` permission; the module refuses otherwise, and the tool quotes it |

      - **The role check.** Before any write, the tool reads `GET /config/api/auth/whoami` (`AuthController.java:186`), then `GET /config/api/governance/rbac/principal?actor=<actor>` (`ActorRbacCacheController.java:65`).
        - It refuses with exit 1 when the principal kind is not HUMAN, or when the roles lack the authority, naming the step, the role and the missing authority.
        - It also refuses a checker, approver or second signer who is the recorded maker, requester or first signer.
        - The server still enforces every rule; the tool's check only names the refusal before anything is written.
      - **The receipt.** `--receipt <file>` records the ids each step produced, so the next role finds them. Without a receipt, the tool re-discovers them from `GET /config/api/masters/queue/pending` (`:178`), `/config/api/rulepacks/drafts` (`:171`) and `fx/proposals` (`EodController.java:58`).
    - **Identity.**
      - The tool reads `GET /config/api/security/mode` first.
      - Under ENFORCED it uses the person's own bearer from `HELIX_TOKEN`. The gateway strips a client X-Actor there, so separation of duties is proved by identity.
      - `--actor` is accepted only when the mode is PERMISSIVE (private test stacks). Under ENFORCED it is exit 2.
    - **Modes.**
      - `--validate <manifest>`: offline. It checks the contract, the step kinds and fields (a `NOT_PROVED` kind is refused), the roles, `after`, `stages`, the `$file` and `$input` references and that every step id is unique, then exits 0 or 2. No stack is read. `check_overlay_thin.py` calls it.
      - `--plan`: prints add / change / same against the live stack, the recorded base of every patch, each step's `after`, every SKIPPED_BY_STAGE step, and every role the run needs. It writes nothing to the stack: no server write and no audit event. With `--receipt <file>` it writes that local file, and only that file (the values the stale check compares, above).
      - `--check`: read-only. It exits 3 unless every step of the run's stage is in force and equal:
        - masters are ACTIVE;
        - packs are signed and active;
        - the FX rate is approved;
        - the default language is as stated.

        PENDING, UNSIGNED, INACTIVE and different all fail it. For a patch, only the delta is compared against the line's version in force.
      - `--stage uat|production`. Production refuses, at plan time and before any write, with exit 1 naming the step. It checks only the steps of the production stage:
        - any payload still marked `illustrative:true`. For a `master-patch` that is the merged payload, so a patch over a seeded record that carries `illustrative:true` must set it false;
        - any `pack-patch` or `signoff` whose base is a SEEDED illustrative version (`createdBy "seed"` and a code containing `illustrative`). The tool uses the pack code (with `createdBy "seed"`), because the payloads carry no marker key (`RulePackSeeder.java:171-173`; the seeding audit event and `docs/JURISDICTION-PACK-BH-CBB.md` name it too).
    - **Behaviour.**
      - Idempotent: an equal head is SKIPPED, and a pending item from an earlier run is resumed, never duplicated.
      - It stops at the first refusal, naming the step and quoting the server's reason through its message (never the raw body).
      - **Exit codes:**
        - 0 done;
        - 1 refused (by the server, by the role check, by the stale check or read-back, or by the stage rule);
        - 2 an invalid manifest, an unsupported op, `--actor` under ENFORCED, or `NOT_PROVED`;
        - 3 drift under `--check`.
    - **Never used:** a SERVICE-only door, `/decision/api/auto-decision/control`, a `_test` switch, or `HELIX_ORIGINATION_STATUS_PATCH_MODE`.
    - **`--selftest`** covers manifest validation, `--validate` (including `after`, `stages` and `$file`), the stage filter, the patch ops on in-memory payloads, and the role table.
    - **`docs/OVERLAYS.md`** documents:
      - the format, the kinds, the roles and their authorities, and the receipt;
      - `after` and `stages`, with the two-steps-per-stage pattern;
      - the stale check, when its values are recorded, and the read-back;
      - each kind that is `NOT_PROVED` in this build, and the manual preview-ack fallback (Tier 3b);
      - the base rule for a line with no version in force;
      - the two homes: generic overlays under `config/overlays/<name>/`, and client overlays under `client/<name>/overlay/manifest.json` on that client's branch only;
      - the exit codes;
      - rules R1–R4 of the plan §0.3.
    - **Suite `scripts/e2e_overlay_applier.py`.**
      - **The stack.** A private stack (`_ai_safety_harness.Stack`, OS-assigned ports, all twelve `*_SERVICE_URL`s pinned), behind a private ENFORCED gateway (`HELIX_AUTH_ALLOW_DEV_SECRET=true`).
      - **The people.** Each role is held by a person who signs in with their own bearer. At least these must differ:
        - maker and master-checker;
        - policy-signer and model-risk-signer;
        - treasury-maker and treasury-checker;
        - language-requester and language-approver.

        Find seeded personas that can, and name them. Where no seeded persona holds an authority, grant it on the private stack through ACTOR_ROLE maker-checker (two ACCESS_ADMIN holders), and say so.
      - **The fixture.** `scripts/fixtures/overlay_synthetic/manifest.json`, labelled synthetic, with:
        - a NOMENCLATURE probe term (`master`, `master-approve`);
        - a `list-add` on `CODE_VALUE/FACILITY_TYPE` of a probe value, applied after the suite first adds a "bank" value through the API;
        - a WORKFLOW_DEFINITION `insert-stage` on a probe line (`pack-patch`);
        - a KWD `fx` proposal (a 3-decimal currency);
        - a RATING_PD_MAP probe draft with `preview-ack calibration` and dual `signoff`;
        - a `language-default` switch to `ar` and back;
        - a second NOMENCLATURE probe term with an `after` (assertion 14);
        - a third NOMENCLATURE probe term with `stages: ["uat"]` and a fourth with `stages: ["production"]` (assertion 15);
        - Tier 3b (assertion 16), on BH-CBB lines so that assertion 12's canon is untouched: a `preview-ack staging` before the model-risk `signoff` of the seeded `cbb_npa_staging_illustrative` v1 (a `signoff` of a named `{code, version}`, by both signers); and an AUTO_DECISION_POLICY `pack-patch` above SHADOW over the seeded `cbb_auto_decision_sme_illustrative` v1 (mode OFF, `RulePackSeeder.java:263`), for example `set-key mode DECLINE_ONLY`, with `preview-ack auto-decision` and dual `signoff`. If the validator needs more keys for that mode, the fixture sets them and the handoff names them;
        - a `module-setting` probe (assertion 17), if the lane can boot a private AI CAM module.
      - **Assertions:**
        1. `--plan` writes nothing to the stack (audit counts unchanged). With `--receipt`, the receipt is the only file it writes.
        2. The maker running `--role master-checker` is refused exit 1 before any write, and the tool names the step.
        3. A person without TREASURY_OPS or MARKET_DATA running `--role treasury-maker` is refused exit 1 before any write, naming the missing authority.
        4. `--actor` is refused under ENFORCED (exit 2).
        5. `--check` fails while a master is PENDING, a pack is UNSIGNED and a draft is INACTIVE. It passes after the master-checker and both signers.
        6. The bank-added value survives the `list-add`.
        7. **Stale check.** The suite runs `--plan --receipt <r>`, then drafts a competing version on the probe line through the API, then runs the maker with `--receipt <r>`. The `pack-patch` step is refused exit 1 naming the step, and nothing is drafted for it.
        8. **Read-back.** After a successful run, the draft's `basedOnVersion` equals the head recorded in the receipt.
        9. A re-run is all SKIPPED, with no new audit event.
        10. A `production`-stage run is refused exit 1 at plan time for an `illustrative:true` payload, and for a `pack-patch` whose base is a seeded illustrative version.
        11. **One BH-CBB line, before any client overlay is authored.** At stage `uat`, a `pack-patch` `set-key release_required_for_utilisation true` over `cbb_large_exposure_illustrative` (BH-CBB EXPOSURE_LIMITS, head 0) must hold these facts, in this order:
            1. it drafts v2 with `basedOnVersion 0`, and both signers activate v2;
            2. after that, v1 is unsigned and inactive;
            3. a first, non-activating sign-off of v1 is then accepted (the stale guard runs only on the activating signature, `ConfigService.java:738-740`);
            4. the second, activating sign-off of v1 is refused 409 by the stale guard (head 2, `basedOnVersion` 0, `:844`), and v1 stays inactive.
        12. The IN-RBI and AE-CBUAE pack canon (`id, code, version, payload, active`, as `e2e_bahrain_pack.py:61-67` builds it) is byte-identical before and after.
        13. A static check that the tool's source contains none of the never-used paths.
        14. **`after`.** A second NOMENCLATURE probe step whose `after` names the RATING_PD_MAP probe's model-risk `signoff`:
            - it is WAITING in the maker's first run, and nothing is submitted for it;
            - it is submitted in the maker's run after both signers;
            - `--validate` refuses a manifest whose `after` names a later step.
        15. **`stages`.**
            - At `--stage uat` the production-only probe is SKIPPED_BY_STAGE in every role run, nothing is submitted for it, and `--check` exits 0 without it.
            - Assertion 14's probe also names the production-only probe in its `after`. At uat that name is ignored, so assertion 14 holds unchanged.
            - `--plan --stage production` lists the uat-only probe as SKIPPED_BY_STAGE.
            - `--validate` refuses `stages: ["prod"]`, `stages: []` and `stages: ["uat", "uat"]` (exit 2).
        16. **Tier 3b preview-acks.**
            - Between the maker's run and the model-risk signer's run, the suite calls the model-risk sign-off of the NPA_STAGING v1 and of the AUTO_DECISION_POLICY v2 directly, and sees 409 for each (no preview recorded, `ConfigService.java:768-775`, `:741-748`).
            - After the tool's `preview-ack` steps, both model-risk `signoff` steps succeed, and each pack read shows the ack by the model-risk signer.
            - If this assertion is not built, both kinds stay `NOT_PROVED` (exit 2, `--validate` included).
        17. **`module-setting`.**
            - If the lane can boot a private AI CAM module on an OS-assigned port, a person holding `masters:settings` writes a probe setting through the step, it is read back, and it is restored in `finally`. A person without that permission is refused, and the tool quotes the module.
            - If it cannot, `module-setting` stays `NOT_PROVED` (exit 2), and the handoff says why.

### Tier 4: demo posture (first to cut)

12. **The demo overlay and its doc.**
    - `config/overlays/demo/manifest.json` (stage `uat`, `illustrative:true`) activates the illustrative ELIGIBILITY_POLICY (`EligibilitySeeds.java:38-40`) by `master-patch merge {active:true}`.
    - `docs/DEMO-POSTURE.md` describes the generic ENFORCED demo:
      - `HELIX_AUTH_MODE=ENFORCED` (the default is PERMISSIVE, `docker-compose.yml:291`);
      - a secret of 32 or more characters (`GATEWAY_SECRET_FENCE`);
      - the demo personas;
      - applying the demo overlay with two people.
    - `e2e_overlay_applier` adds a `--plan` of the demo manifest, which writes nothing.

**Shared files: lane a's anchors** (verbatim; see "Coordination" in the common brief).
- `MasterController.java`: the field pair after the `security` pair (`:70-71`), and the gate line after `reportSchedules` (`:148`).
- `MasterDataService.java`: the `requireGlobal` calls at `:94-96` and `:162-163` (lane a only).
- `Masters.tsx`: after the two `BRANDING` lines (`:137-138`).
- `run_regression.py`: after `("e2e_bahrain_pack", …)` (`:300`), in this order:
  1. `e2e_base_posture`;
  2. `e2e_jurisdiction_availability`;
  3. `e2e_reason_text_languages`;
  4. `e2e_overlay_applier`.

  Then the hook code after `SUITES`.
- `ci.yml`: `:8`, and the new job after `:41`.

**Do NOT edit:**
- `LanguageSeeder.java`, `DocumentLanguageSeeder.java`, `DecisioningSeeder.java`, `MasterSeeder.java`, `RulePackSeeder.java`;
- `LanguageMasterValidator.java` (read only);
- any `e2e_arabic_*` suite, or `e2e_bilingual_documents.py` (Arabic stays as shipped);
- `config/jurisdiction-packs/**`;
- any client branch, and any file under `client/`.

**Mutation proofs:**
- the reason-text fix: step 3 fails;
- the availability validator: an unknown profile is accepted;
- `requireGlobal` in `MasterDataService`: a record with a jurisdiction is accepted;
- the hook: an order with rekyc not last is detected;
- the guard: a planted hit passes;
- the tool's stale check: assertion 7 drafts over the moved line;
- the tool's `--check`: a PENDING record reads green;
- the tool's `after`: assertion 14's step is submitted in the maker's first run;
- the tool's `stages`: the production-only probe is submitted in a uat run.

**Proposed CLAUDE.md text** (handoff §9). One bullet after "Air-gapped is the default posture". It covers:
- the content guard and its policy file;
- the overlay tool, its roles, `after` and `stages`, its stale check and its two homes;
- `JURISDICTION_AVAILABILITY` (global, `requireGlobal` in `MasterDataService`);
- the reason-text rule.
