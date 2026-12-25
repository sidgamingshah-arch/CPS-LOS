# Week U5, lane f: image forensics and the optional PROPENSITY factor — handoff

Branch `claude/ubi-u5-f-image-forensics-propensity`, cut from `80885914c1bf5ffd876694b0dc70fb57743a67e4`. The lane
depends on no other lane; it shares `OpportunityScoringPolicy.java` and `OpportunityService.java` with U3 lane c at
distinct anchors (merge order only). Tiers 1 and 2 are built and verified. Tier 3 (double-compression detection) is
cut (§7).

**Advisory and deterministic throughout.** No image finding blocks or quarantines anything; the analyser reads bytes
(markers, chunks, TIFF directories, XMP as text), decodes no pixel and calls no model. PROPENSITY is absent as
shipped, so every book, score, band, suggestion and action snapshot is byte-identical until a bank adds it by
maker-checker.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| The image analyser | helix-common `dms/integrity/ImageForensics.java` (new) | Chosen by the bytes' magic (JPEG `FFD8FF`, PNG's 8-byte signature), never the declared type. JPEG: a marker walk (at most 4096 segments), EXIF / XMP / Photoshop APP13 / MPF read, SOF dimensions, the DQT tables. PNG: a chunk walk with CRC32 per chunk, tEXt / zTXt / iTXt (inflate capped per chunk and per file), tIME, eXIf. Findings (all `audit.engine`, all `blocking: false`): `IMG_EDITOR_SOFTWARE` INFO (a listed editor named as a whole word in Software / CreatorTool / a history agent, or a Photoshop block), `IMG_MODIFIED_AFTER_CAPTURE` WARN (over 24 h), `IMG_MODIFIED_BEFORE_CAPTURE` WARN (JPEG: over a 60 s allowance; PNG: over the 24 h zone tolerance), `IMG_DATA_AFTER_END` WARN (unless an MPF index, an XMP container, a motion-photo offset or ≤ 4096 bytes of padding accounts for it; the trailing bytes are never quoted), `IMG_CHUNK_CRC_MISMATCH` WARN, `IMG_STRUCTURE_ANOMALY` WARN (IDAT not consecutive, PLTE after IDAT, a duplicate IHDR, an unknown critical chunk), `IMG_TYPE_MISMATCH` INFO, and — Tier 2 — `IMG_QUANT_TABLES_SOFTWARE` INFO (every table equals an IJG-scaled Annex K table AND an EXIF Make / Model names a device) and `IMG_THUMBNAIL_MISMATCH` INFO (the EXIF thumbnail's aspect ratio differs by more than 3 %, Orientation 5–8 allowing the swap). A walk that cannot be followed is ONE INFO `IMG_STRUCTURE_UNREADABLE`, coverage INCOMPLETE, the walk's other findings dropped. The summary is capped to the 1400-character tamper budget (`summaryTruncated`), strings to 160 characters, lists to 12. |
| The metadata reader | helix-common `dms/integrity/ImageMetadataReader.java` (new) | Bounded TIFF IFD reader (IFD0 / Exif / GPS / IFD1, at most 512 entries per IFD, loops refused); Make / Model / Software / DateTime only from IFD0, DateTimeOriginal never from IFD1; personal tags (Artist, Copyright, owner / body / lens / camera serial numbers, …) reported by NAME only, their values never read; XMP scanned as bounded text with no XML parser (no entity resolution, no fetch); PNG text chunks with a capped inflate. |
| The branch | helix-common `DocumentIntegrityService.java` `:41-42` (javadoc) and `:146-157` (inside the `try` at `:145`) | `ImageForensics.detect(content)` first; then the PDF path unchanged; otherwise NOT_APPLICABLE naming PDF, JPEG and PNG. |
| The PROPENSITY grammar | helix-common `policy/OpportunityScoringPolicy.java` | `PROPENSITY? {weight, lookbackMonths, components {REPEAT_BORROWING? {share, fullAtApplications}, APPROACH_RESPONSE? {share, minApproaches}}}`: closed keys at every level; weight a finite 0..100 that counts in the 100; `lookbackMonths` a whole 1..120; each share finite, in (0, 1], the shares summing to 1; each limit a whole 1..50; at least one component. Each fault is named alone (no "sum to 100" beside it). Absent from `defaults()` and the seed. |
| The scorer | decision `service/OpportunityPropensity.java` (new); `OpportunityService.java` one statement after `walletShare` and one private method `propensity` | REPEAT_BORROWING: sanctioned applications (APPROVED / CONDITIONALLY_APPROVED / DISBURSED) created in the lookback, `min(1, n / fullAtApplications)`, every other status listed and not counted. APPROACH_RESPONSE: converted ÷ TAKEN actions of the counterparty in the lookback, NOT_STATED below `minApproaches` (a DISMISSED is listed apart, never an approach). Signal = Σ share × component signal over the STATED components — never renormalised. An origination outage is NOT_STATED with the upstream's reason, never 0. The factor carries `actionable: false` and no suggestion; `TYPES` is unchanged (an action of type PROPENSITY is 400). The extra reads run only while the factor is in force, outside any transaction. |
| The screen filter | `frontend/src/pages/Opportunities.tsx:41` (+ the comment `:4-6`) | The opportunity-type picker leaves out a factor with `actionable: false`. `doc-integrity.tsx:5` comment names image indicators. |
| The suites | `scripts/e2e_image_forensics.py` (new, registered after `e2e_document_integrity`); `scripts/e2e_rm_opportunities.py` §6b | §4. |
| Coverage | `docs/FEATURE-COVERAGE.md` (the E1 row) | Names the image indicators and the suite. |

## 2. Commits

Oldest first, on the cut `80885914`:

In order, on top of the cut `80885914`:

| Commit | What it holds |
|---|---|
| `4719647` | `ImageForensics` + `ImageMetadataReader` (Tier 1), the image branch in `DocumentIntegrityService`, the PROPENSITY grammar in `OpportunityScoringPolicy`, `OpportunityPropensity` + the scorer hook in `OpportunityService`, the `actionable` filter in `Opportunities.tsx`, `e2e_image_forensics` A–L |
| `a0e5b2d` | `run_regression.py`: `e2e_image_forensics` registered directly after `e2e_document_integrity` |
| `066bcc5` | `e2e_rm_opportunities` §6b (A–F) at the three anchors |
| `9926600` | Tier 2: quantisation-table estimate (`IMG_QUANT_TABLES_SOFTWARE`) and EXIF thumbnail mismatch (`IMG_THUMBNAIL_MISMATCH`), suite cases M and N |
| `827f911` | `docs/FEATURE-COVERAGE.md` E1 row names the image tamper indicators |
| `649eab8` | Review fixes (§5): whole-word editor match, IFD0-only device fields, no stated absence on an incomplete walk, MPF listed once, finite PROPENSITY numbers, two more serial tags; stronger suite cases |
| `b361270` | The PROPENSITY validators moved to the end of `OpportunityScoringPolicy` (away from U3 lane c's `:130-135`); FEATURE-COVERAGE says 148 checks |
| (last) | This handoff |

## 3. Migrations

None, on either line. Decision `V99.8.630`–`V99.8.639` (the lane's block) is unused and lost; config seeder
`@Order(62)` is unused. Nothing is seeded: PROPENSITY is absent from the seed and the editor list is a code constant.
The seeder writes no type.

## 4. Verification

**Build.** `mvn -Dmaven.compiler.release=21 -DskipTests clean package` (the diff touches helix-common). `javap` on origination's embedded helix-common confirmed `ImageForensics.namesWord` was deployed.

**Full regression** (`run_regression.py`, the stack from that clean build on a fresh data directory, `e2e_base_posture --live` first: **31 / 0**).

- **Raw result: 259 suites, 20,480 passed, 50 failed** (5,129 s).
- **The 50 failures are the harness, not the change.** The run's stack used a scratch `HELIX_DATA_DIR`, but `run_regression.py` was started without that variable. So 12 suites that plant rows straight into a SQLite file (`e2e_amendment`, `e2e_collections`, `e2e_decisioning`, `e2e_notings`, `e2e_perfection`, `e2e_org_routing`, `e2e_docgen_versioning`, `e2e_icr_country_review`, `e2e_eligibility`, `e2e_arabic_rtl`, `e2e_individuals`, `e2e_individuals_lifecycle`) wrote to `./data` instead of the live store. Every failure is a "planted" or "at rest" check, and `e2e_individuals_lifecycle` says so itself ("…/data/counterparty.db is not the live store").
- **All 12 rerun with `HELIX_DATA_DIR` set: 0 failed.** `e2e_icr_country_review` cannot run twice on one store (its SG review gathers the first run's institutions), so it was rerun alone on a second fresh stack: 147 / 0.
- **Corrected: 259 suites, 20,809 passed, 0 failed.** Against the reference (256 suites / 20,639 passed, `a2b8c7a4`), the three extra suites are `e2e_image_forensics` (this lane) and lane a's `e2e_org_routing` / `e2e_org_rollups`, both already at the cut.
- `e2e_channel_intake_safeguards` (the known flake) passed first time, 83 / 0.
- **An earlier full run** (jars from `827f911`, suite scripts edited during the run) had 9 failures. Each was one of the new review-fix cases (canvas, editor thumbnail, three presence checks, LensSerialNumber, weight NaN, share NaN, pending record left) running against the old jars and showing the old behaviour. That run is the proof that those new checks fail on the code before the fix. Every other suite passed there.

**The lane's suites** (the final regression): `e2e_image_forensics` 148 / 0 (28 s), `e2e_rm_opportunities` 102 / 0 (15 s), `e2e_document_integrity` 68 / 0, `e2e_base_posture` 31 / 0. The image-uploading suites the brief lists all passed in the same run. `e2e_image_forensics --selftest` (offline, the fixture builders): 33 / 0. A reference decoder (Pillow) opens the clean fixtures and reads the q = 75 tables back in natural order.

**Duration of `e2e_rm_opportunities`:** 2.4 s at the cut (47 checks), 16.3 s on this branch (102 checks). That is far under 600 s, so it is not proposed for the 1800 s set.

**Frontend.** `npm ci`; `tsc` 0; `vite build` 0; `ui-contract-lint --strict` on `Opportunities.tsx` and `doc-integrity.tsx` 0; all ten `npm run *:selftest` pass. On `npm run dev`:
- `browser_smoke`: 47 / 0.
- `ui_contract_sweep`: 2,945 assertions, 0 failed, 90 routes.
- `ui_chains`: on a fresh store with only `contract_fixtures.mjs`, 16 drill / link chains failed with "no exposure / EWS / CAD row on the page" (the store had none). Rerun on the store the full regression populated: **130 passed, 0 failed, 3 skipped.** No chain touches a file this lane changed.
- `rtl_ltr_parity`: exit 2 (not run), as on the reference.

**Manual check (brief item 7).** The §C probe policy (PROPENSITY 10, WALLET_SHARE 10) was put in force by maker-checker on the dev stack. On `rm.user`'s My Book Opportunities, Explain shows the row "Propensity (repeat borrowing, approach response; last 24 months)" with weight 10 and its two components. The Take up dialog's Opportunity picker offers Renewal due, Utilisation headroom, Cross-sell whitespace, Wallet share and General, and **not** Propensity. The API answers `actionable: false` on that factor alone. The shipped payload was then restored by maker-checker (master v17, no PROPENSITY, nothing pending). `rm.user` was used because the sign-in persona list does not offer the suite's per-run RMs.

**Static guards.** `check_migration_parity` OK, `check_http_client_timeouts` OK, `check_pinned_supply_chain` OK, `check_masters_catalogue` OK, `airgap_check` 23 / 0, `gen_http_client_inventory --check` up to date, `check_client_content` 0 hits, `check_deploy_templates` 38 / 0, and the commit-message deny grep 0 hits. All were rerun before the last push.

**Mutation proofs.** One per guard. Each mutation was made to the code, the affected service's jar rebuilt and restarted, the lane's suite run, and the file restored with `git checkout --`. All but the two noted below were killed.

| Proof | Mutation (file) | Result |
|---|---|---|
| M1c | PNG CRC mismatches reported as findings alongside an unreadable walk (`ImageForensics`) | 2 fail: the flipped-IDAT case and its counterpart |
| M2 | `IMG_STRUCTURE_UNREADABLE` never added | 3 fail (malformed_png …) |
| M3 | `IMG_DATA_AFTER_END` made blocking | 4 fail (QUARANTINED, not served) |
| M4 | personal field values written beside their names (`ImageMetadataReader`) | 3 fail (the values appear) |
| M5 | a declared PDF skips the image path (`DocumentIntegrityService`) | 2 fail (JPEG named statement.pdf) |
| M6 | MPF and XMP-container accounting switched off | 2 fail |
| M7 | XMP parsed as XML | 1 fail (the canary saw the entity fetch) |
| M8 / M8b | the 60-second allowance replaced (PNG tolerance / zero) | 1 / 2 fail |
| M9 | any Software value counts as an editor | 8 fail |
| M10 | no inflate cap on zTXt / iTXt | 1 fail (10 MB zeros) |
| M18 | the image branch disabled, every file read as PDF | 9 fail |
| M19 | `IMG_QUANT_TABLES_SOFTWARE` without a device | 1 fail |
| M20 | no Orientation 5–8 swap | 1 fail |
| M21 | every table compared with luminance | 3 fail |
| M22 | `contains` instead of `namesWord` | 1 fail (canvas) |
| M23 | presence keys always stated | 3 fail (F) |
| M24 | IFD1 Software overrides IFD0 | 1 fail (editor_thumb) |
| M25 | only table 0 compared | 1 fail (mixed tables) |
| M26 | no padding cap | 1 fail (4097 zeros) |
| M27 | `mpfCovers` accepts `at <= b.length` | 1 fail (mpf_extra) |
| M11 | PROPENSITY in the shipped defaults, fresh store (`OpportunityScoringPolicy`) | A / F fail, 80 / 5 |
| M12 | an unstated component renormalised away (`OpportunityPropensity`) | 1 fail: the factor reads 1.0, not 0.7 (rerun on the final suite) |
| M13 | an outage read as READ 0 | 3 fail (E) |
| M14 | a DISMISSED counted as an approach | 1 fail (C, Q's APPROACH_RESPONSE) |
| M15 | every application counted as sanctioned | 3 fail (C, the oracle) |
| M16 | share sum unchecked (validator) | 2 fail (B shares) |
| M17 | PROPENSITY accepted as an action type | 4 fail (C) |
| M17b | weight range check dropped | 4 fail ("sum to 240" instead of the fault) |
| M28 | no `min(1, …)` cap | 2 fail (D cap) |
| M29 | share `isFinite` dropped | 2 fail (share NaN, a pending record left) |

**Two survivors, then replaced.** M1 (all walk findings kept on an unreadable walk) and M1b (a truncated chunk read as a CRC mismatch) both passed the suite. Each was the wrong shape: it changed nothing the suite reads. M1c replaced them and was killed. M12, M14, M15 and M17 first failed together on a faulty D check (0.5 vs 0.5). After the check was fixed, M14 / M15 / M17 were rerun and killed on their own cases, and M12 was rerun on the final suite and killed. In one restart the driver recorded the wrong process id; that proof was rerun after the driver was changed to find the process by its port.

**What did not run.** `e2e_scanned_ocr` part C (tesseract is not installed here; parts A / B ran and passed). The PostgreSQL profile was not rerun: the lane adds no migration, lock or query (reference 142 / 0).

## 5. Independent review

Three independent reviewers (backend, frontend, test honesty) and one adversarial verifier ran as separate agents over the diff from the cut. They were not run through the Workflow tool, which needs the owner's opt-in. Each reviewer was given the code and the brief, not my conclusions.

**Backend.**

| Finding | Verdict | Outcome |
|---|---|---|
| PNG `tIME` formatted with the default locale | Confirmed | Fixed: `Locale.ROOT` (`649eab8`) |
| An incomplete walk stated `gpsPresent: false` / an empty `personalFieldsPresent` (a stated absence it never read) | Confirmed | Fixed: both keys only when the walk completed; suite F asserts they are absent |
| An IFD1 (thumbnail) Software / DateTime overrode IFD0's | Confirmed | Fixed: Make / Model / Software / DateTime from IFD0 only, DateTimeOriginal never from IFD1; suite `editor_thumb_jpeg` |
| MPF could be listed twice in `notInspected` | Confirmed | Fixed |
| Camera / lens serial tags not in the personal list | Confirmed | Fixed: `0xC62F`, `0xA435`; suite checks LensSerialNumber |
| Editor match was a substring ("canva" in "Canvas Camera") | Confirmed | Fixed: `namesWord` whole-word match, a version may follow; suite `canvas_jpeg` |
| PROPENSITY weight / share accepted NaN | Confirmed | Fixed: `Double.isFinite` on both; suite weight "NaN" / share "NaN" |
| The 4096-segment cap, XMP GPS not read, NaN on the shipped factors, an in-flight deal counted, per-obligor cost | Noted | Q-f8–Q-f11, §6 cost |

**Frontend.** One nit (comment wording in `doc-integrity.tsx`), accepted. The `actionable !== false` filter at `Opportunities.tsx:41` was judged correct: the factor list renders every factor, the type picker only actionable ones.

**Test honesty.** Findings fixed in `649eab8`: "nothing" cases now read both dates back; an `up()` helper records a failure when a report has no status or no `checks.tamper` (it used to pass vacuously); the canary gets a positive control; each WARN case has a counter-case; the per-RM filter check that proved nothing was removed; the outage case E prints an explicit "SKIP … NOT RUN" off the dev gateway and records a failure if the jar is missing. Noted and not exercised: the `lookbackMonths` window (no fixture can back-date an application). The private decision-service of case E writes nothing shared (its startup hooks act on its own empty store; its notify sweep is off).

**Adversarial verifier.** Confirmed every fix except two, then fixed: the "shares" fault (0.7 + 0.2 printed `0.8999999999999999`; now 0.05, "they sum to 0.75") and a lifecycle-outbox race on P's second deal (now a poll of up to 90 s until origination reads it sanctioned). Residual, noted: a PARTIAL walk still states `gpsPresent`; `fitBudget` may drop `personalFieldsPresent` while keeping `gpsPresent`; a glued "PhotoshopCS6" is not matched; `budget_png`'s margin under 1400 is about 60 characters.

**Co-edited anchors, quoted so a moved line is easy to place.**
- `DocumentIntegrityService.java` `:41-42` (javadoc) and `:146-157` (the image branch inside the `try` at `:145`), before the PDF path and the `NOT_APPLICABLE` line "the tamper indicators read PDF, JPEG and PNG structure; this is …".
- `OpportunityScoringPolicy.java` hunks at `@@ -19`, `-38`, `-73`, `-91`, `-121` and `-156` (the two private methods under `// ---- PROPENSITY (U5 lane f)` at the end of the class); `defaults()` and `:130-135` untouched.
- `OpportunityService.java`: one line after `factors.add(walletShare(cpt, ref, policy));` and the private `propensity(...)` after the method ending `facts, null, suggestion);`. `score(...)`'s signature and visibility unchanged.
- `Opportunities.tsx` `:41` (filter) and `:4-6` (comment); `doc-integrity.tsx` `:5` (comment).
- `run_regression.py`: one entry after `("e2e_document_integrity", …)`. `:278` untouched.
- `docs/FEATURE-COVERAGE.md`: the E1 row.
- `e2e_rm_opportunities.py`: hunks at `@@ -25` (docstring), `-63` (the §6b block) and `-230` (the call).

## 6. Decisions taken

The brief's D1–D12 stand as written. Added or sharpened while building:

- **D13. The editor list matches a whole word.** A listed name counts only when neither neighbour is a letter, so
  "Canvas Camera" is not Canva while "gimp2.10" is GIMP. Cost: a glued form such as "PhotoshopCS6" or
  "AdobePhotoshop" is missed by the string rule (a Photoshop APP13 block still names Photoshop).
- **D14. Device fields come from the main image only.** Make / Model / Software / DateTime are read from IFD0 and
  never overridden by the thumbnail's IFD1; DateTimeOriginal is never read from IFD1.
- **D15. No absence is stated that was not read.** An INCOMPLETE walk's summary carries no `gpsPresent` /
  `personalFieldsPresent`. (A PARTIAL walk still states them: §8.)
- **D16. The tables rule needs every table.** Standard means EVERY stored table equals the IJG-scaled Annex K table at
  one quality (table 0 against luminance, every other against chrominance); the lowest matching quality is reported.
  Otherwise the summary names a sha256-8 per table.
- **D17. A malformed thumbnail is not a finding.** An unparsable thumbnail reads coverage PARTIAL with
  `notInspected: THUMBNAIL`.
- **D18. The PNG chunk cap is the segment cap.** A PNG of more than 4096 chunks reads INCOMPLETE (§8).
- **D19. Non-finite numbers are refused for PROPENSITY only.** A numeric string "NaN" parses to NaN through
  `number()` and passed every range check; the PROPENSITY weight and shares now refuse it. The shipped factors'
  weights, `CONDUCT_EWS.penalty`, `minHeadroomPct` and the bands keep the pre-existing behaviour (outside the lane's
  anchors: §8).

**Changed outputs (D9), every answer that is not byte-identical:**
- a stored file starting with a JPEG / PNG signature gets `checks.tamper` = `{coverage, summary}` instead of the
  NOT_APPLICABLE string (with the Tier 2 summary keys `quantTables` and, where present, `thumbnail`);
- a malformed image reads `NOTES_ONLY` (one INFO) instead of `NO_FINDINGS`, its summary without the presence keys —
  every malformed fixture of `e2e_scanned_ocr` (part A), `e2e_cross_lingual`, `e2e_doc_ocr`, `e2e_collateral_upload`,
  `e2e_policy_library`, `e2e_prompt_injection`, `e2e_dms_crm` and `e2e_cam_guardrails`; none asserts it, all green;
- an image declared as a PDF is analysed as an image;
- the NOT_APPLICABLE wording names PDF, JPEG and PNG;
- the unknown-factor refusal lists PROPENSITY.

**Cost.** With PROPENSITY in force, one origination read (`/api/applications/by-counterparty/{ref}`) and one query of
decision's own actions per obligor per book read; U3 lane b's unit book (up to 200 obligors) pays the same per
obligor. With it absent, nothing extra is read.

**Fixtures.** Every image is synthetic, built in the suite (struct + zlib). The JPEG fixtures use one-code Huffman
tables (not Annex K's); Pillow, used only in `--selftest` as an independent decoder, opens them and reads the q 75
tables back as the IJG values.

## 7. What was cut

- **Tier 3, double-compression detection** (`IMG_DOUBLE_COMPRESSION`): not built; no code names it. A follow-up
  would decode Huffman data only, bounded, and read the DCT coefficient histograms for the periodic gaps a second
  quantisation leaves; INFO, with its own fixtures produced by two encodes at different qualities.
- The seeder writes no type; no master type is added.

## 8. Open questions for the owner

The brief's Q-f1 … Q-f6 stand with their defaults (editor list a code constant; undeclared trailer WARN; tables and
thumbnail INFO; repeat borrowing counts sanctioned applications only; PROPENSITY absent as shipped; no HEIC / TIFF /
WebP). Added:

- **Q-f7.** Should a PARTIAL walk also withhold `gpsPresent` / `personalFieldsPresent` (an EXIF directory cut at its
  entry cap, or an unreadable segment, can hide a GPS IFD)? Default: stated (only INCOMPLETE withholds them).
- **Q-f8.** Should the shipped factors refuse a non-finite number too (a "NaN" string passes their range checks and
  the sum-to-100 rule today)? Default: unchanged (outside the lane's anchors); a fix touches `validate`.
- **Q-f9.** Should an in-flight application of the counterparty (the deal the RM is working now) count toward repeat
  borrowing? Default: no — only sanctioned ones (Q-f4's reading).
- **Q-f10.** Should XMP GPS (`exif:GPSLatitude` in XMP) set `gpsPresent`? Default: no; only the EXIF GPS IFD is read.
- **Q-f11.** Should a PNG of more than 4096 chunks be walked further (it reads INCOMPLETE today)? Default: no.

## 9. Proposed text for the integrator

**CLAUDE.md, two sentences** (the brief's text, extended for Tier 2 and the review's whole-word rule):

- After "a matched signature can only be rejected." in the bullet beginning "**Every stored document is scanned and checked; only a quarantine changes anything**":

  > JPEG / PNG files are read by helix-common `ImageForensics` (chosen by the bytes' magic, never the declared type): EXIF / XMP editor and date indicators (an editor is named only as a whole word, a version may follow), data after the image end unless the file itself declares it (MPF, XMP container) or it is padding, PNG CRC and chunk-order anomalies, a declared-vs-detected type note, and two INFO notes, standard (IJG) quantisation tables on a device-named image and an EXIF thumbnail whose aspect differs from the image's. A structure the walk cannot follow is one INFO `IMG_STRUCTURE_UNREADABLE` (coverage INCOMPLETE), never clean, never a tamper finding, and states no absence. No image finding blocks; GPS / owner / serial / author metadata is reported only as present; XMP is scanned as text, never parsed as XML. `e2e_image_forensics`.

- After "need `value-chain-lead-approve` ≠ the proposer." in the bullet beginning "**RM next-best-action is deterministic, governed, and contacts no one**":

  > An optional `PROPENSITY` factor (absent as shipped; closed grammar, finite numbers only; its weight counts in the 100) combines governed shares of repeat borrowing (sanctioned applications origination holds in `lookbackMonths`, capped at `fullAt`) and approach response (verified conversions ÷ TAKEN actions, `minApproaches`); an unstated component contributes 0 and is never renormalised, an outage is NOT_STATED, and it is never an opportunity type (`actionable: false`). `e2e_rm_opportunities` §6b.

**`run_regression.py:278`, the new `e2e_rm_opportunities` description.** Append to the existing text, before the closing quote:

> `; §6b PROPENSITY (optional, absent as shipped): grammar 400s (unknown component / key, shares not summing to 1, weight / share NaN or out of range, lookback / fullAt out of range), a rejected draft leaves no pending record; with a probe in force REPEAT_BORROWING = min(1, sanctioned / fullAt) against an origination oracle, APPROACH_RESPONSE = converted ÷ TAKEN, the factor signal = Σ share × component, an unstated component NOT_STATED and contributing 0 (never renormalised), the cap at fullAt, origination down NOT_STATED (a private decision-service), the factor never offered as an action type; the shipped policy restored and every book byte-identical`

**Other rows.** No `docs/DEPLOYMENT-HA-DR.md` row (no lock, sweep, cache or in-JVM state). No `airgap_check.py` row (no outbound path). No `HTTP-CLIENT-INVENTORY` change (no new client). No suite for the 1800 s set: `e2e_rm_opportunities` measured well under 600 s (§4).

**Integrator note.** A scheduled trigger during this lane said product/base had moved to `d94c71d7` and asked for a merge of `origin/product/base`. It was **not merged**: this lane's brief forbids merging other lanes, and the branch stays cut from `80885914`. The integrator merges.
