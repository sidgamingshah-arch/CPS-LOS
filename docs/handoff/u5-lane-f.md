# Week U5, lane f: image forensics and the optional PROPENSITY factor — handoff

Branch `claude/ubi-u5-f-image-forensics-propensity`, cut from `80885914c1bf5ffd876694b0dc70fb57743a67e4`. The lane
depends on no other lane; it shares `OpportunityScoringPolicy.java` and `OpportunityService.java` with U3 lane c at
distinct anchors (merge order only). Tiers 1 and 2 are built and verified. Tier 3 (double-compression detection) is
cut (§7). Round 2 (the integration review of `fe8d874`: every finding, the re-run mutation table, the committed
regression report and the measured sizes) is §10; product/base `6dd3a81b` is merged (`93c60dd`).

**Advisory and deterministic throughout.** No image finding blocks or quarantines anything; the analyser reads bytes
(markers, chunks, TIFF directories, XMP as text), decodes no pixel and calls no model. PROPENSITY is absent as
shipped, so every book, score, band, suggestion and action snapshot is byte-identical until a bank adds it by
maker-checker.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| The image analyser | helix-common `dms/integrity/ImageForensics.java` (new) | Chosen by the bytes' magic (JPEG `FFD8FF`, PNG's 8-byte signature), never the declared type. JPEG: a marker walk (at most 4096 segments), EXIF / XMP / Photoshop APP13 / MPF read, SOF dimensions, the DQT tables. PNG: a chunk walk with CRC32 per chunk, tEXt / zTXt / iTXt (inflate capped per chunk and per file, the bytes inflated stated as `inflatedBytes`; a personal keyword is listed even when its body does not inflate), tIME, eXIf. Findings (all `audit.engine`, all `blocking: false`): `IMG_EDITOR_SOFTWARE` INFO (a listed editor named as a whole word in Software / CreatorTool / a history agent, or a Photoshop block), `IMG_MODIFIED_AFTER_CAPTURE` WARN (over 24 h), `IMG_MODIFIED_BEFORE_CAPTURE` WARN (JPEG: over a 60 s allowance; PNG, or a JPEG pair of one zoned and one zone-less date (`dateZones: MIXED`): over the 24 h zone tolerance), `IMG_DATA_AFTER_END` WARN (unless an MPF index, an XMP container, a motion-photo offset, a Samsung SEF trailer — alone, or after the MPF / container items — or ≤ 4096 bytes of padding accounts for it, labelled `trailerDeclaredBy`; the trailing bytes are never quoted), `IMG_CHUNK_CRC_MISMATCH` WARN, `IMG_STRUCTURE_ANOMALY` WARN (IDAT not consecutive, PLTE after IDAT, a duplicate IHDR, an unknown critical chunk), `IMG_TYPE_MISMATCH` INFO, and — Tier 2 — `IMG_QUANT_TABLES_SOFTWARE` INFO (every table equals an IJG-scaled Annex K table AND an EXIF Make / Model names a device) and `IMG_THUMBNAIL_MISMATCH` INFO (the EXIF thumbnail's aspect ratio differs by more than 3 %, Orientation 5–8 allowing the swap). A walk that cannot be followed is ONE INFO `IMG_STRUCTURE_UNREADABLE`, coverage INCOMPLETE, the walk's other findings dropped. The summary is capped to the 1400-character tamper budget (`summaryTruncated`), strings to 160 characters, lists to 12. |
| The metadata reader | helix-common `dms/integrity/ImageMetadataReader.java` (new) | Bounded TIFF IFD reader (IFD0 / Exif / GPS / IFD1, at most 512 entries per IFD, loops refused); Make / Model / Software / DateTime only from IFD0, DateTimeOriginal never from IFD1; personal tags (Artist, Copyright, owner / body / lens / camera serial numbers, …) reported by NAME only, their values never read; XMP scanned as bounded text with no XML parser (no entity resolution, no fetch); PNG text chunks with a capped inflate. |
| The branch | helix-common `DocumentIntegrityService.java` `:41-47` (javadoc) and `:152-193` (the text read at `:152`, the image arm `:154-183`, then the PDF and NOT_APPLICABLE arms; inside the `try` at `:150`) | `ImageForensics.detect(content)` first; an image the platform may read as a PDF (round 4: `DocumentText.isPdf(name, type, content)` — `%PDF-` in the first 1024 bytes, or declared a PDF by name or content type) is ALSO read by `PdfForensics`; where PDFBox read the bytes with a page (round 5, `pdfboxRead`: the text read's method PDFBOX and text or a scanned page) or PdfForensics finds PDF structure (an object, or a `%PDF-` / `%FDF-` header — `pdfStructure`) its findings are added, one `IMG_EMBEDDED_PDF` WARN (non-blocking) and `checks.tamper.pdf {coverage}` (round 2, u5f-forensics-1); then the PDF path unchanged; otherwise NOT_APPLICABLE naming PDF, JPEG and PNG. |
| The PROPENSITY grammar | helix-common `policy/OpportunityScoringPolicy.java` | `PROPENSITY? {weight, lookbackMonths, components {REPEAT_BORROWING? {share, fullAtApplications}, APPROACH_RESPONSE? {share, minApproaches}}}`: closed keys at every level; weight a finite 0..100 that counts in the 100; `lookbackMonths` a whole 1..120; each share finite, in (0, 1], the shares summing to 1; each limit a whole 1..50; at least one component. Each fault is named alone (no "sum to 100" beside it). Absent from `defaults()` and the seed. |
| The scorer | decision `service/OpportunityPropensity.java` (new); `OpportunityService.java` one statement after `walletShare` and one private method `propensity` | REPEAT_BORROWING: sanctioned applications (APPROVED / CONDITIONALLY_APPROVED / DISBURSED) created in the lookback, `min(1, n / fullAtApplications)`, every other status listed and not counted. APPROACH_RESPONSE: converted ÷ TAKEN actions of the counterparty in the lookback (every actor's rows), NOT_STATED below `minApproaches` (a DISMISSED is listed apart, never an approach). Signal = Σ share × component signal over the STATED components — never renormalised. An origination outage is NOT_STATED with the upstream's reason, never 0. The factor carries `actionable: false` and no suggestion; `TYPES` is unchanged (an action of type PROPENSITY is 400). The extra reads run only while the factor is in force, outside any transaction. |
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
| `fe8d874` | Round 1 handoff |
| `177eef1` | Round 2, u5f-forensics-1: an image whose bytes also carry the PDF magic is checked as a PDF too |
| `a47f807` | Round 2, the image analyser group (u5f-forensics-2, -4, -5, -6, -7) and every image suite case (u5f-tests-docs-1, -2, -3, -5, -7, -8) |
| `93c60dd` | Merge of `origin/product/base` `6dd3a81b` |
| `3ed914a` | Round 2, the propensity suite cases (u5f-propensity-1, -3, u5f-tests-docs-11 part 4) |
| `4602d5e` | Round 2, the suite docstring, the `e2e_image_forensics` run_regression description and the FEATURE-COVERAGE E1 row (207 checks) |
| `f74b156` | Round 2, the final regression report `regression-reports/20261225T211659` |
| (last) | Round 2 handoff: §1, §2, §4, §5, §6, §8, §9 updated and §10 added |

## 3. Migrations

None, on either line. Decision `V99.8.630`–`V99.8.639` (the lane's block) is unused and lost; config seeder
`@Order(62)` is unused. Nothing is seeded: PROPENSITY is absent from the seed and the editor list is a code constant.
The seeder writes no type.

## 4. Verification

**This section is round 1's record, at `fe8d874`.** Its mutation table and its regression totals belong to the
round-1 suites and were assembled from a run with reruns (u5f-tests-docs-9, -10). The final code's figures — one
committed regression report, the mutation table re-run row by row, the measured sizes — are in §10.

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

**Test honesty.** Findings fixed in `649eab8`: "nothing" cases now read both dates back; an `up()` helper records a failure when a report has no status or no `checks.tamper` (it used to pass vacuously); the canary gets a positive control; each WARN case has a counter-case; the per-RM filter check that proved nothing was removed; the outage case E prints an explicit "SKIP … NOT RUN" off the dev gateway and records a failure if the jar is missing. Noted in round 1 as not exercised: the `lookbackMonths` window. That reason did not hold (round 2, u5f-propensity-1): case E's origination proxy now answers planted applications and the private service's own store takes a back-dated action row, so the window is exercised (§10). The private decision-service of case E writes nothing shared (its startup hooks act on its own empty store; its notify sweep is off).

**Adversarial verifier.** Confirmed every fix except two, then fixed: the "shares" fault (0.7 + 0.2 printed `0.8999999999999999`; now 0.05, "they sum to 0.75") and a lifecycle-outbox race on P's second deal (now a poll of up to 90 s until origination reads it sanctioned). Residual, noted: a PARTIAL walk still states `gpsPresent`; `fitBudget` may drop `personalFieldsPresent` while keeping `gpsPresent`; a glued "PhotoshopCS6" is not matched; `budget_png`'s margin under 1400 is about 60 characters.

**Co-edited anchors, quoted so a moved line is easy to place.**
- `DocumentIntegrityService.java` `:41-42` (javadoc) and `:146-157` (the image branch inside the `try` at `:145`), before the PDF path and the `NOT_APPLICABLE` line "the tamper indicators read PDF, JPEG and PNG structure; this is …".
- `OpportunityScoringPolicy.java` hunks at `@@ -19`, `-38`, `-73`, `-91`, `-121` and `-156` (the two private methods under `// ---- PROPENSITY (U5 lane f)` at the end of the class); `defaults()` and `:130-135` untouched.
- `OpportunityService.java`: one line after `factors.add(walletShare(cpt, ref, policy));` and the private `propensity(...)` after the method ending `facts, null, suggestion);`. `score(...)`'s signature and visibility unchanged.
- `Opportunities.tsx` `:41` (filter) and `:4-6` (comment); `doc-integrity.tsx` `:5` (comment).
- `run_regression.py`: one entry after `("e2e_document_integrity", …)` (`:274` after the merge). The `e2e_rm_opportunities` line (`:278` at the cut, `:279` at the tip) untouched.
- `docs/FEATURE-COVERAGE.md`: the E1 row.
- `e2e_rm_opportunities.py`: hunks at `@@ -25` (docstring), `-63` (the §6b block) and `-230` (the call).

## 6. Decisions taken

The brief's D1–D12 stand as written, with D5 sharpened in round 2. Added or sharpened while building:

- **D5, sharpened (round 2, u5f-forensics-1).** The analyser is still chosen by the bytes' magic, but bytes that also
  carry the PDF magic in their first 1024 bytes, and any image file declared a PDF (round 4), are read by
  `PdfForensics` too, because the rest of the platform (PDFBox in `DocumentText`, origination's extraction) reads them
  as one — PDFBox 3 loads a declared PDF leniently, needing no `%PDF-` header at all. Its findings count where PDFBox
  read the bytes with a page, or where it finds PDF structure (an object, or a `%PDF-` / `%FDF-` header) (round 5), so
  a plain image merely named `.pdf` adds nothing. A disagreeing declaration, or a second format in the
  same bytes, is never a reason to skip a check. On the cut, such bytes went to PdfForensics only; at `fe8d874` to the
  image walk only; now to both.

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
- (round 2) bytes carrying an image magic and the PDF magic get the PDF findings the cut gave them, plus
  `IMG_EMBEDDED_PDF` WARN and `checks.tamper.pdf {coverage}` beside the image's `{coverage, summary}`; (round 4) every
  image declared a PDF is read by PdfForensics, its findings added where PDFBox reads at least one page of the bytes or it finds
  PDF structure (an object, or a `%PDF-` / `%FDF-` header; round 5) — the cut read every declared PDF with PdfForensics; this restores
  that reach wherever the platform reads the bytes as a PDF;
- (round 2) a JPEG ending in a Samsung SEF trailer that tiles exactly no longer reads `IMG_DATA_AFTER_END`
  (`trailerDeclaredBy` `SAMSUNG_SEF`, `MPF+SAMSUNG_SEF` or `XMP_CONTAINER+SAMSUNG_SEF`);
- (round 2) a JPEG whose dates pair one zoned and one zone-less value compares them with the 24 h tolerance both
  ways (`dateZones: MIXED` in the summary and evidence), so a 30-second save no longer reads before-capture WARN;
- (round 2) a PNG summary states `inflatedBytes` when a compressed text chunk was inflated, and a personal keyword
  whose compressed body does not inflate is listed in `personalFieldsPresent`;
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
WebP). Q-f2's accounted trailers are now: an MPF index reaching the end of the file, an XMP container whose
lengths sum to the trailer, a motion photo's `MicroVideoOffset` equal to it, a Samsung SEF trailer whose directory
tiles the bytes exactly (alone, or after the MPF / container items), and ≤ 4096 bytes of padding; anything else is
WARN. Added:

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

  > JPEG / PNG files are read by helix-common `ImageForensics` (chosen by the bytes' magic, never the declared type; bytes that also carry `%PDF-` in their first 1024 bytes, and any image file declared a PDF, are checked by `PdfForensics` too; its findings, `IMG_EMBEDDED_PDF` WARN and `checks.tamper.pdf` are added where PDFBox reads the bytes with a page or it finds PDF structure (an object, or a `%PDF-` / `%FDF-` header)): EXIF / XMP / Photoshop APP13 editor and date indicators (an editor is named only as a whole word, a version may follow; one zoned and one zone-less date compare with the zone tolerance both ways), data after the image end unless the file itself declares it (an MPF index, an XMP container, a motion-photo offset, a Samsung SEF trailer, alone or after MPF / container items) or it is padding, PNG CRC and chunk-order anomalies, a declared-vs-detected type note, and two INFO notes, standard (IJG) quantisation tables on a device-named image and an EXIF thumbnail whose aspect differs from the image's. A structure the walk cannot follow is one INFO `IMG_STRUCTURE_UNREADABLE` (coverage INCOMPLETE), never clean, never a tamper finding, and states no absence. No image finding blocks; GPS / owner / serial / author metadata is reported only as present; XMP is scanned as text, never parsed as XML. `e2e_image_forensics`.

- After "need `value-chain-lead-approve` ≠ the proposer." in the bullet beginning "**RM next-best-action is deterministic, governed, and contacts no one**":

  > An optional `PROPENSITY` factor (absent as shipped; closed grammar, finite numbers only; its weight counts in the 100) combines governed shares of repeat borrowing (applications origination holds that were CREATED within `lookbackMonths` and are APPROVED / CONDITIONALLY_APPROVED / DISBURSED, signal min(1, n ÷ `fullAtApplications`)) and approach response (verified conversions ÷ TAKEN actions acted within `lookbackMonths`, whoever acted, `minApproaches`); an unstated component contributes 0 and is never renormalised, an outage is NOT_STATED, and it is never an opportunity type (`actionable: false`). `e2e_rm_opportunities` §6b.

**The `e2e_rm_opportunities` entry of `run_regression.py`, its new description.** Append to the existing text, before the closing quote:

> `; §6b PROPENSITY (optional, absent as shipped): grammar 400s (unknown component / key, shares not summing to 1, weight / share NaN or out of range, lookback / fullAtApplications out of range), a rejected draft leaves no pending record; with a probe in force REPEAT_BORROWING = min(1, sanctioned / fullAtApplications) against an origination oracle, APPROACH_RESPONSE = converted ÷ TAKEN over every actor's rows (an RM head's approach counted), the factor signal = Σ share × component, an unstated component NOT_STATED and contributing 0 (never renormalised), the cap at fullAtApplications, an action of type PROPENSITY refused 400; on a private decision-service behind an origination proxy, origination down NOT_STATED, then the lookback window (planted applications 30 months old / undated / zone-less, and a three-year-old converted TAKEN row, outside or counted apart); the shipped policy restored and the book read after the restore byte-equal to the read before the probe (policy version scrubbed)`

**`docs/FEATURE-COVERAGE.md`, the F4 row** (as U3 lane c leaves it). After "`e2e_rm_opportunities` (47 checks)" and before the full stop:

> `; an optional governed PROPENSITY factor (absent as shipped; repeat borrowing and approach response at governed shares, never renormalised, NOT_STATED on an outage, never an opportunity type) — `e2e_rm_opportunities` §6b (110 checks in all)`

(The row's own "(47 checks)" is the cut's count of the F4 suite; with §6b the suite runs 110.)

**Other rows.** No `docs/DEPLOYMENT-HA-DR.md` row (no lock, sweep, cache or in-JVM state). No `airgap_check.py` row (no outbound path). No `HTTP-CLIENT-INVENTORY` change (no new client). No suite for the 1800 s set: `e2e_rm_opportunities` measured well under 600 s (§4).

**Integrator note.** `origin/product/base` at `6dd3a81b` was merged into the branch at `93c60dd` (clean; the only file
both sides touch is `scripts/run_regression.py`). product/base is the integration line, not another lane's branch, so
the common brief's "never merge another lane" does not apply to it (round-2 integrator ruling). The merged tree
registers 263 suites, with `e2e_image_forensics` directly after `e2e_document_integrity`. The tip was re-fetched before
the final regression and had not moved. Nothing was merged into product/base or client/bdb.

## 10. Round 2 — integration review

The integration review of `fe8d874` (round 2) listed 19 findings to fix and 5 refuted or deferred. Every one to fix is
fixed below, on the branch, with its proof. No finding was judged wrong. The analyser stays advisory: nothing added
blocks, quarantines or changes a malware verdict.

### 10.1 Findings, changes and proofs

| Finding | Change | Commit | Proof (suite case → mutation) |
|---|---|---|---|
| **u5f-forensics-1** (high) — bytes carrying an image magic AND the PDF magic skipped PdfForensics | Confirmed on the cut first: a polyglot PNG (`%PDF-` at byte 41, a white-out PDF in a `pdFx` chunk) went to PdfForensics there and read `PDF_TEXT_OVER_WHITEOUT` WARN; at `fe8d874` it read the image walk only. Now, inside the image arm, `DocumentText.isPdf(null, null, content)` (the magic test alone) also runs `PdfForensics.analyse`, adds its findings, one `IMG_EMBEDDED_PDF` TAMPER WARN (non-blocking) and `checks.tamper.pdf {coverage}` (no PDF summary, so `checks` stays under 2000) | `177eef1` | G: the polyglot uploaded as statement.pdf / application/pdf and as photo.png / image/png — each `PDF_TEXT_OVER_WHITEOUT` WARN + `IMG_EMBEDDED_PDF` WARN, FINDINGS_OPEN, format PNG, `tamper.pdf` stated → R1 (both fail) |
| **u5f-forensics-2** (medium) — a Samsung SEF trailer read FINDINGS_OPEN | Built the accounting (not the documentation-only alternative). The layout was checked against exiftool's published Samsung trailer reader (`Image::ExifTool::Samsung::ProcessSamsung`): the file ends with a u32 little-endian directory length and `SEFT`; the directory starts `SEFH`, a u32 version and a u32 count; each 12-byte entry holds a type, an offset back from the directory and a size; each block starts with its type and name. `samsungSef(b, start)` accepts it only when the directory reads that way, the count is 1–64 and the blocks, sorted, tile `[start, directory)` exactly. `start` is the EOI, the end of the MPF items (`mpfCovers` became `mpfEnd`, returning the items' end) or of the container items. Labels `SAMSUNG_SEF`, `MPF+SAMSUNG_SEF`, `XMP_CONTAINER+SAMSUNG_SEF` | `a47f807` | D: SEF only and MPF + SEF read no finding with their labels; a directory whose first block is one byte short is WARN, `trailerDeclaredBy` None → R2 (SEF only fails), R2b (MPF + SEF fails), R2c (any `SEFT` footer accepted: MPF + SEF and the short one fail). The fixtures are synthetic (no Samsung photo is in the repository); `--selftest` checks their structure and tiling and that Pillow opens them |
| **u5f-tests-docs-1** (medium) — no motion-photo case | D: a `GCamera:MicroVideoOffset` equal to the trailer reads no finding (`MOTION_PHOTO`); one byte short is WARN, `trailerDeclaredBy` None | `a47f807` | R3b (branch dropped: the first fails), R3 (offset accepted whatever its value: the counter-case fails) |
| **u5f-tests-docs-2** (medium) — XMP editor, APP13 and XMP date paths had no case | B: XMP CreatorTool "Adobe Photoshop 25.0", an `xmpMM:History` agent "GIMP 2.10", an APP13 "Photoshop 3.0" block and a PNG iTXt `XML:com.adobe.xmp` naming GIMP each give INFO; counter-cases ("Pixel Camera 9.1", a non-editor agent, "Photoshop 2.0", "Scanner Utility 1.0") none. C: XMP dates 3 days apart WARN (source XMP), 2 hours none | `a47f807` | R4 (CreatorTool: creator_jpeg and itxt_png fail), R4b (history), R5 (APP13), R18 (XMP date fallback: 4 fail) |
| **u5f-forensics-4** (low) — a zoned beside a zone-less XMP date raised a false WARN | `dates()` records whether each date carries an offset; when exactly one does, the 24 h tolerance applies both ways and `dateZones: MIXED` goes in the summary and evidence. PNG unchanged | `a47f807` | C: zone-less CreateDate + `+05:30` ModifyDate 30 s later reads no finding with `dateZones` MIXED; both zoned and 2 minutes before reads WARN, `allowanceSeconds` 60 → R6 |
| **u5f-forensics-5** (low, narrow part) — an uninflatable personal zTXt dropped out of `personalFieldsPresent` | The keyword is read and a personal one listed before the `unreadable` branch | `a47f807` | H: zTXt `Author` with a non-zlib body reads PARTIAL, zTXt in `notInspected`, Author listed → R7. The broad part is Q-f7 (§8), unchanged |
| **u5f-forensics-6** (low) — the per-file inflate budget was unproven | `inflatedBytes` (the budget the walk started with minus what is left) is stated in the PNG summary when anything was inflated — required, as the integrator chose | `a47f807` | E: six zTXt chunks of 70 000 zeros: PARTIAL, truncated, under 10 s, `inflatedBytes` exactly 262 144 → R8 (budget `Integer.MAX_VALUE`), R9 (key not stated) |
| **u5f-tests-docs-3** (low) — the GPS check looked for one literal | The fixture's rationals are (37, 1), (41, 1), (23456, 1000); H asserts none of `23456`, `37.6898`, `23.456`, `41'23` in the report or the audit detail | `a47f807` | R10 (the GPS rationals put in the summary as decimals) |
| **u5f-tests-docs-5** (low) — the disposition audit check passed on any HUMAN event | Two checks: on sid `INTEGRITY_FINDING_ACCEPTED` HUMAN by credit.ops; on sid2 `DOCUMENT_REJECTED_ON_INTEGRITY` HUMAN by credit.ops | `a47f807` | R11 (`audit.engine` for the accept) |
| **u5f-tests-docs-7** (low) — the no-device fixture had no EXIF | `q75_plain_jpeg` carries EXIF IFD0 Software "Ver.1.00" and DateTime only | `a47f807` | R12 (`device = exif != null`), M19 |
| **u5f-tests-docs-8** (low) — four detector branches had no case | F: a JPEG with its final `FF D9` removed; C: PNG tIME 3 days before its eXIf capture WARN, `toleranceHours` 24; E: PLTE after IDAT and a second IHDR; E: 13 bad CRCs give `mismatches` 13 beside 12 listed | `a47f807` | R13 (`eoi = n; break;`), R14 (`!png &&`), R15, R16, R17. R13's first mutant (set `eoi` and fall through) survived because the walk's next pass still refused at the end of the file; it was not the shape the finding names, so it was rewritten to end the walk and then failed |
| **u5f-forensics-7** (low) — the `IMAGE_EDITORS` javadoc stated the old rule | "Lower case; matched as a whole word by {@link #namesWord} (neither neighbour a letter; a version may follow, e.g. "gimp2.10")." | `a47f807` | docs only |
| **u5f-propensity-1** (low) — the lookback window was untested | Case E's origination proxy gained a planted mode: after the 503 read, P's applications are four planted rows (30 months old, 1 month old, undated, a zone-less one 2 months old). A recent TAKEN is recorded through the private service's own API first (the positive control), then a CONVERTED TAKEN three years old is written to its `decision.db` in exactly the stored form of that row (every column copied, `acted_at` moved back three years in its own representation) | `3ed914a` | E2: REPEAT_BORROWING `applicationsInLookback` 2, `sanctionedInLookback` 2, `undated` 1; APPROACH_RESPONSE `approaches` 1, `converted` 0 → P1, P2, P3 |
| **u5f-propensity-3** (low; covers u5f-tests-docs-6) — "every actor's rows" was untested | In C, before the probe, `rm.head` records a TAKEN on P; the `/actions` oracle holds it; approaches 3, converted 1, signal round(1/3, 3); D's `minApproaches` is 4 ("3 approaches < 4") | `3ed914a` | P4 (only `actedBy == rmId` rows kept: 2 approaches) |
| **u5f-propensity-5 + u5f-tests-docs-11 + u5f-tests-docs-4** (low) — §9's texts | §9 rewritten: `fullAtApplications`, the window on `createdAt`, every actor; the image sentence names MPF, an XMP container, a motion-photo offset, a Samsung SEF trailer and the polyglot rule; the run_regression text says "an action of type PROPENSITY refused 400" and names the lookback and every-actor cases; the F4 row sentence added. Part 4 made true: RM A's book is read just before the probe goes in force and again after the restore, and compared canonically with `policy.source` / `policy.version` scrubbed — and each obligor's `policySource` copy of the same label, which the first run showed was the only other difference. A run crossing midnight leaves out the renewal factor's dated figures (and what they move) instead of failing; that branch was exercised offline on the two recorded books | `3ed914a`, this commit | F: "the book read after the restore is byte-equal to the read before the probe" → P5 (the cached WALLET_SHARE weight) |
| **u5f-tests-docs-9** (low) — the mutation table was stale | Re-run whole on the final code: §10.2 | — | — |
| **u5f-tests-docs-10** (low) — no committed report | One run, under the stack's `HELIX_DATA_DIR`, committed: §10.3 | — | — |
| **u5f-tests-docs-12** (low) — sizes not recorded | §10.4 | — | — |

### 10.2 Mutation table, re-run on the final code

Every row ran on `3ed914a` (the final product code and suites; `4602d5e` and the commits after it change only
descriptions and docs). For each row the driver applied the edit, rebuilt the affected jars (`clean package`),
restarted the affected service where the suite uses the shared stack, ran the suite and restored the file with
`git checkout --`. "Line reverted" is the line the edit replaced, in the final source. Every row was killed. Image
rows ran `e2e_image_forensics` (207 checks); propensity and validator rows `e2e_rm_opportunities` (110 checks); M11 on
a fresh store booted from mutated jars.

| Proof | Mutation | Line reverted | Suite result | Checks that failed (up to six listed) |
|---|---|---|---|---|
| R1 | u5f-forensics-1: the new `if (DocumentText.isPdf(null, null, content))` dropped (`if (false)`) | `DocumentIntegrityService.java:158` | 205 passed, 2 failed | polyglot_as_pdf: a PNG carrying a white-out PDF is also checked as a PDF — PDF_TEXT_OVER_WHITEOUT WARN and IMG_EMBEDDED_PDF WARN, report FINDINGS_OPEN, the tamper map states the PDF's coverage, nothing blocking; polyglot_as_png: a PNG carrying a white-out PDF |
| R2 | u5f-forensics-2: the `samsungSef(b, eoi)` branch dropped | `ImageForensics.java:319` | 206 passed, 1 failed | sef_jpeg: the file's own trailer declaration accounts for the bytes after EOI — no finding, trailerDeclaredBy SAMSUNG_SEF |
| R2b | u5f-forensics-2: the `MPF+SAMSUNG_SEF` branch dropped | `ImageForensics.java:320` | 206 passed, 1 failed | mpf_sef_jpeg: the file's own trailer declaration accounts for the bytes after EOI — no finding, trailerDeclaredBy MPF+SAMSUNG_SEF |
| R2c | u5f-forensics-2: `samsungSef` accepts any `SEFT` footer (no directory / tiling check) | `ImageForensics.java:531` | 205 passed, 2 failed | mpf_sef_jpeg: the file's own trailer declaration accounts for the bytes after EOI — no finding, trailerDeclaredBy MPF+SAMSUNG_SEF; a Samsung SEF directory whose first block is one byte short of the trailer: IMG_DATA_AFTER_END WARN, nothing declares it |
| R3 | u5f-tests-docs-1: the motion-photo offset accepted whatever its value | `ImageForensics.java:317` | 206 passed, 1 failed | a MicroVideoOffset one byte short of the bytes after EOI: IMG_DATA_AFTER_END WARN, nothing declares it |
| R3b | u5f-tests-docs-1: the motion-photo branch dropped | `ImageForensics.java:317` | 206 passed, 1 failed | motion_jpeg: the file's own trailer declaration accounts for the bytes after EOI — no finding, trailerDeclaredBy MOTION_PHOTO |
| R4 | u5f-tests-docs-2: `f.creatorTool` not added to `said` | `ImageForensics.java:850` | 205 passed, 2 failed | creator_jpeg: the only editor signal (XMP CreatorTool / an xmpMM:History agent / an APP13 Photoshop 3.0 block / a PNG iTXt XMP CreatorTool) gives IMG_EDITOR_SOFTWARE INFO naming photoshop; itxt_png: the only editor signal (XMP CreatorTool / an xmpMM:History ag |
| R4b | u5f-tests-docs-2: the XMP history agents not added to `said` | `ImageForensics.java:851` | 206 passed, 1 failed | history_jpeg: the only editor signal (XMP CreatorTool / an xmpMM:History agent / an APP13 Photoshop 3.0 block / a PNG iTXt XMP CreatorTool) gives IMG_EDITOR_SOFTWARE INFO naming gimp |
| R5 | u5f-tests-docs-2: the Photoshop APP13 fallback dropped | `ImageForensics.java:859` | 206 passed, 1 failed | app13_jpeg: the only editor signal (XMP CreatorTool / an xmpMM:History agent / an APP13 Photoshop 3.0 block / a PNG iTXt XMP CreatorTool) gives IMG_EDITOR_SOFTWARE INFO naming photoshop |
| R18 | u5f-tests-docs-2: the JPEG XMP date fallback dropped | `ImageForensics.java:298-301` (the XMP fallback; round 3 corrected from `:297`, the EXIF branch) | 203 passed, 4 failed | no EXIF dates, XMP CreateDate / ModifyDate 3 days apart: IMG_MODIFIED_AFTER_CAPTURE WARN, source XMP; ...2 hours apart: no finding, both XMP dates read; a zone-less XMP CreateDate and a +05:30 ModifyDate 30 s later: no finding (two clocks: the zone tolerance b |
| R6 | u5f-forensics-4: the mixed-zone branch removed (`mixed = false`) | `ImageForensics.java:783` | 206 passed, 1 failed | a zone-less XMP CreateDate and a +05:30 ModifyDate 30 s later: no finding (two clocks: the zone tolerance both ways), dateZones MIXED in the summary |
| R7 | u5f-forensics-5: the personal-keyword check moved back below the `unreadable` branch | `ImageForensics.java:698` + `ImageForensics.java:704` | 206 passed, 1 failed | a zTXt 'Author' whose body is not zlib: PARTIAL, zTXt not inspected, Author still named as present |
| R8 | u5f-forensics-6: the per-file inflate budget `Integer.MAX_VALUE` | `ImageForensics.java:682` | 206 passed, 1 failed | six zTXt chunks of 70 000 zeros: PARTIAL, textChunkTruncated, within 10 s, and inflatedBytes exactly the per-file budget 262144 (never 6 x 65536) |
| R9 | u5f-forensics-6: the `inflatedBytes` key not stated | `ImageForensics.java:727` | 206 passed, 1 failed | six zTXt chunks of 70 000 zeros: PARTIAL, textChunkTruncated, within 10 s, and inflatedBytes exactly the per-file budget 262144 (never 6 x 65536) |
| R10 | u5f-tests-docs-3: the GPS rationals read and put in the summary as decimals | `ImageMetadataReader.java:131` | 206 passed, 1 failed | '23.456' appears in neither the report nor the audit detail |
| R11 | u5f-tests-docs-5: `INTEGRITY_FINDING_ACCEPTED` stamped with `audit.engine` | `DocumentIntegrityService.java:525` | 206 passed, 1 failed | ...the ACCEPT is audited INTEGRITY_FINDING_ACCEPTED, HUMAN, by credit.ops |
| R12 | u5f-tests-docs-7: `device = exif != null` | `ImageForensics.java:412` | 206 passed, 1 failed | the same tables with EXIF present but no Make / Model (Software and DateTime only): nothing raised, the summary still states them |
| R13 | u5f-tests-docs-8: the walk ends at the end of the file (`eoi = n; break;`) instead of refusing a missing EOI | `ImageForensics.java:274` | 205 passed, 2 failed | noeoi_jpeg: exactly one finding, IMG_STRUCTURE_UNREADABLE INFO NOTED, coverage INCOMPLETE, report NOTES_ONLY; noeoi_jpeg: an incomplete walk states no gpsPresent / personalFieldsPresent (no absence it did not read) |
| R14 | u5f-tests-docs-8: the before-capture branch skipped for a PNG (`!png &&`) | `ImageForensics.java:799` | 206 passed, 1 failed | PNG tIME 3 days BEFORE its eXIf capture: IMG_MODIFIED_BEFORE_CAPTURE WARN, toleranceHours 24 |
| R15 | u5f-tests-docs-8: the PLTE_AFTER_IDAT line dropped | `ImageForensics.java:664` | 206 passed, 1 failed | plte_after_png: IMG_STRUCTURE_ANOMALY with PLTE_AFTER_IDAT |
| R16 | u5f-tests-docs-8: the DUPLICATE_IHDR line dropped | `ImageForensics.java:657` | 206 passed, 1 failed | dup_ihdr_png: IMG_STRUCTURE_ANOMALY with DUPLICATE_IHDR |
| R17 | u5f-tests-docs-8: the `bad.size() < MAX_LIST` test dropped | `ImageForensics.java:624` | 206 passed, 1 failed | 13 chunks with wrong CRCs: mismatches 13, the evidence lists the first 12 |
| P1 | u5f-propensity-1: `if (created.isBefore(from)) continue;` dropped | `OpportunityPropensity.java:110` | 109 passed, 1 failed | E2. REPEAT_BORROWING over the planted applications counts only the two created inside the 24 months (one zone-less, read at UTC); the 30-month-old one is outside and the undated one is counted apart |
| P2 | u5f-propensity-1: the actions' `isBefore(from)` test dropped | `OpportunityPropensity.java:134` | 109 passed, 1 failed | E2. APPROACH_RESPONSE counts the recent approach (1) and not the three-year-old converted one (converted 0) |
| P3 | u5f-propensity-1: the zone-less LocalDateTime fallback dropped (`return null`) | `OpportunityPropensity.java:173` | 109 passed, 1 failed | E2. REPEAT_BORROWING over the planted applications counts only the two created inside the 24 months (one zone-less, read at UTC); the 30-month-old one is outside and the undated one is counted apart |
| P4 | u5f-propensity-3: only rows whose `actedBy` equals their `rmId` kept | `OpportunityService.java:497` | 109 passed, 1 failed | C. APPROACH_RESPONSE: 3 approaches (RM A's two and rm.head's), 1 converted, equal to the recorded actions, signal 1/3 |
| P5 | u5f-tests-docs-11 part 4: the WALLET_SHARE weight of the first policy naming PROPENSITY cached in a static field | `OpportunityService.java:413` + `OpportunityService.java:412` | 109 passed, 1 failed | F. the book read after the restore is byte-equal to the read before the probe (policy version scrubbed) |
| M1c | PNG CRC mismatches kept as findings beside an unreadable walk | `ImageForensics.java:603` + `ImageForensics.java:173` | 204 passed, 3 failed | one flipped byte inside IDAT: IMG_CHUNK_CRC_MISMATCH WARN, chunk IDAT, stored != computed; 13 chunks with wrong CRCs: mismatches 13, the evidence lists the first 12; malformed_png: exactly one finding, IMG_STRUCTURE_UNREADABLE INFO NOTED, coverage INCOMPLETE, |
| M2 | `IMG_STRUCTURE_UNREADABLE` never added | `ImageForensics.java:174` | 203 passed, 4 failed | malformed_png: exactly one finding, IMG_STRUCTURE_UNREADABLE INFO NOTED, coverage INCOMPLETE, report NOTES_ONLY; zero_png: exactly one finding, IMG_STRUCTURE_UNREADABLE INFO NOTED, coverage INCOMPLETE, report NOTES_ONLY; cut_jpeg: exactly one finding, IMG_STRU |
| M3 | `IMG_DATA_AFTER_END` made blocking | `ImageForensics.java:902` | 203 passed, 4 failed | ...non-blocking, the report FINDINGS_OPEN (never QUARANTINED), served and intact; every image not rejected is served byte-identical; no document row's extraction method is QUARANTINED (78 rows checked, at least 4); no integrity report is QUARANTINED and no ima |
| M4 | personal tag values written beside their names | `ImageMetadataReader.java:127` | 203 passed, 4 failed | 'Example Person' appears in neither the report nor the audit detail; 'SN-PRIVATE-123' appears in neither the report nor the audit detail; 'LENS-SN-99' appears in neither the report nor the audit detail; summary.gpsPresent true and personalFieldsPresent names t |
| M5 | a declared PDF skips the image path | `DocumentIntegrityService.java:150` | 203 passed, 4 failed | a JPEG uploaded as statement.pdf / application/pdf: analysed as an image (format JPEG), no PDF_ code; ...IMG_TYPE_MISMATCH INFO, detected JPEG, declaredContentType application/pdf; polyglot_as_pdf: a PNG carrying a white-out PDF is also checked as a PDF — PDF_ |
| M6 | MPF and XMP-container accounting switched off | `ImageForensics.java:315` + `ImageForensics.java:316` | 205 passed, 2 failed | an MPF index covering a second JPEG: no finding, mpfImages 2, trailerDeclaredBy MPF; an XMP Container:Directory whose item length equals the trailer: no finding, trailerDeclaredBy XMP_CONTAINER |
| M7 | XMP parsed as XML | `ImageMetadataReader.java:236` | 206 passed, 1 failed | the XMP DOCTYPE entity was never resolved: nothing fetched from the canary |
| M8 | the 60-second allowance replaced by the 24 h tolerance | `ImageForensics.java:786` | 205 passed, 2 failed | DateTime 2 minutes before the original: IMG_MODIFIED_BEFORE_CAPTURE WARN (the 60-second allowance); both XMP dates at +05:30, the modification 2 minutes before the capture: IMG_MODIFIED_BEFORE_CAPTURE WARN, source XMP, the 60-second allowance, no dateZones |
| M8b | the 60-second allowance replaced by zero | `ImageForensics.java:786` | 204 passed, 3 failed | DateTime 2 minutes before the original: IMG_MODIFIED_BEFORE_CAPTURE WARN (the 60-second allowance); 30 seconds before: no finding, both dates read; both XMP dates at +05:30, the modification 2 minutes before the capture: IMG_MODIFIED_BEFORE_CAPTURE WARN, sourc |
| M9 | any Software value counts as an editor | `ImageForensics.java:854` | 184 passed, 23 failed | clean_jpeg: NO_FINDINGS, no IMG_ code; PNG tEXt Software 'GIMP 2.10': IMG_EDITOR_SOFTWARE INFO quoting 'gimp'; a camera firmware Software 'Firmware 2.3.1' raises nothing; Software 'Canvas Camera 2.1' raises nothing: the listed 'canva' inside a longer word is n |
| M10 | no inflate cap on zTXt / iTXt (per chunk and per file) | `ImageMetadataReader.java:378` | 205 passed, 2 failed | a zTXt of 10 MB of zeros: answered within 10 s, coverage PARTIAL, textChunkTruncated true; six zTXt chunks of 70 000 zeros: PARTIAL, textChunkTruncated, within 10 s, and inflatedBytes exactly the per-file budget 262144 (never 6 x 65536) |
| M18 | the image branch disabled, every file read as a PDF | `DocumentIntegrityService.java:150` + `DocumentIntegrityService.java:167` | 27 passed, 15 failed | clean_jpeg: checks.tamper is {coverage FULL, summary} with the format and dimensions; clean_png: checks.tamper is {coverage FULL, summary} with the format and dimensions; EXIF Software 'Adobe Photoshop 25.0 (Windows)': IMG_EDITOR_SOFTWARE INFO, NOTED, report N |
| M19 | `IMG_QUANT_TABLES_SOFTWARE` without a device | `ImageForensics.java:413` | 206 passed, 1 failed | the same tables with EXIF present but no Make / Model (Software and DateTime only): nothing raised, the summary still states them |
| M20 | no Orientation 5–8 swap | `ImageForensics.java:460` | 206 passed, 1 failed | an 8x16 thumbnail under Orientation 6: nothing (the swap is allowed), the thumbnail read, coverage FULL |
| M21 | every table compared with luminance | `ImageForensics.java:381` | 204 passed, 3 failed | standard q 75 tables with an EXIF Make / Model: IMG_QUANT_TABLES_SOFTWARE INFO, NOTED, NOTES_ONLY; ...the summary states standard true, estimated quality 75; the same tables with EXIF present but no Make / Model (Software and DateTime only): nothing raised, th |
| M22 | `namesWord` → `contains` | `ImageForensics.java:854` | 206 passed, 1 failed | Software 'Canvas Camera 2.1' raises nothing: the listed 'canva' inside a longer word is not that tool |
| M23 | presence keys always stated | `ImageForensics.java:943` | 203 passed, 4 failed | malformed_png: an incomplete walk states no gpsPresent / personalFieldsPresent (no absence it did not read); zero_png: an incomplete walk states no gpsPresent / personalFieldsPresent (no absence it did not read); cut_jpeg: an incomplete walk states no gpsPrese |
| M24 | IFD1 Software overrides IFD0 (`kind != 2`) | `ImageMetadataReader.java:138` | 206 passed, 1 failed | IFD0 Software Photoshop with the thumbnail's IFD1 Software 'Ver.1.00': still IMG_EDITOR_SOFTWARE, the summary names the main image's software |
| M25 | only table 0 compared | `ImageForensics.java:380` | 206 passed, 1 failed | a standard table 0 with a camera-like table 1: standard false (every table must match), nothing raised |
| M26 | no padding cap | `ImageForensics.java:888` | 206 passed, 1 failed | 4097 zero bytes (over the 4096-byte padding limit): IMG_DATA_AFTER_END WARN, nothing declares it |
| M27 | the MPF rule accepts items ending anywhere past the EOI (`mpfEnd > eoi`) | `ImageForensics.java:315` | 205 passed, 2 failed | an MPF index that does not cover the extra bytes after its second image: IMG_DATA_AFTER_END WARN, nothing declares it; mpf_sef_jpeg: the file's own trailer declaration accounts for the bytes after EOI — no finding, trailerDeclaredBy MPF+SAMSUNG_SEF |
| M11 | PROPENSITY put into the shipped `defaults()` (WALLET_SHARE 10 + PROPENSITY 10), on a fresh store | `OpportunityScoringPolicy.java:69` | 73 passed, 36 failed | A. the §1 policy names no PROPENSITY; A: P's factors are exactly the five shipped ones; A: no factor carries `actionable` …; F: P's factors are exactly the five shipped ones; F. the book read after the restore is byte-equal …; and the B / C / D cases whose probe base no longer sums to 100 |
| M12 | an unstated component renormalised away | `OpportunityPropensity.java:57` + `OpportunityPropensity.java:75` + `OpportunityPropensity.java:84` | 109 passed, 1 failed | D. the factor's signal is 0.7 × 1.0, never renormalised to 1.0 |
| M13 | an outage read as READ 0 | `OpportunityPropensity.java:92` | 108 passed, 2 failed | E. REPEAT_BORROWING is NOT_STATED with the upstream's own reason, never READ 0; E. ...the factor is NOT_STATED with contribution 0 (no actions on the private store) |
| M14 | a DISMISSED counted as an approach | `OpportunityPropensity.java:139` | 109 passed, 1 failed | C. Q: APPROACH_RESPONSE NOT_STATED (its DISMISSED is not an approach); the factor READ with signal 0 |
| M15 | every application counted as sanctioned | `OpportunityPropensity.java:114` | 105 passed, 5 failed | C. REPEAT_BORROWING: the two decided deals are sanctioned (stated, and equal to the oracle over origination); C. ...signal 2/3 (fullAtApplications 3, not a fixed divisor); C. Q: REPEAT_BORROWING READ with 1 application and 0 sanctioned; C. Q: APPROACH_RESPONSE |
| M17 | PROPENSITY accepted as an action type | `OpportunityService.java:65` | 105 passed, 5 failed | C. an action of type PROPENSITY is refused 400; D. P's APPROACH_RESPONSE is NOT_STATED (3 approaches < 4); D. the factor's signal is 0.7 × 1.0, never renormalised to 1.0; F: no factor carries `actionable`, and the book's JSON names no PROPENSITY; F. the book r |
| M28 | no `min(1, …)` cap | `OpportunityPropensity.java:124` | 108 passed, 2 failed | D. REPEAT_BORROWING is capped: 2 sanctioned over fullAtApplications 1 is signal 1.0, never 2; D. the factor's signal is 0.7 × 1.0, never renormalised to 1.0 |
| M16 | share sum unchecked (validator) | `OpportunityScoringPolicy.java:246` | 108 passed, 2 failed | B. shares: refused 400 naming that fault alone (no 'sum to 100', no other case's message); B. no OPPORTUNITY_SCORING record is left pending |
| M17b | weight range check dropped | `OpportunityScoringPolicy.java:188` | 106 passed, 4 failed | B. weight: refused 400 naming that fault alone (no 'sum to 100', no other case's message); B. weight negative: refused 400 naming that fault alone (no 'sum to 100', no other case's message); B. weight NaN: refused 400 naming that fault alone (no 'sum to 100', |
| M29 | share `isFinite` dropped | `OpportunityScoringPolicy.java:235` | 108 passed, 2 failed | B. share NaN: refused 400 naming that fault alone (no 'sum to 100', no other case's message); B. no OPPORTUNITY_SCORING record is left pending |

Notes on the table:
- R2 alone fails only the SEF-only case because the MPF + SEF case has its own branch, which R2b proves; R2c proves
  that a footer alone is not accepted (the directory and the tiling are what count).
- M9 fails 23 checks; the six listed are the first six. M18 fails 15.
- M11 needs a fresh store (the seed is written from `defaults()`): all jars were rebuilt with the edit, a stack booted
  on a new `HELIX_DATA_DIR`, the suite run, then the edit reverted and everything rebuilt clean.
- M1 and M1b, the two round-1 survivors that were the wrong shape, were not re-run; M1c replaces them.

### 10.3 The final regression

**Build and deploy.** `mvn -o -DskipTests -Dmaven.compiler.release=21 clean package` on `4602d5e` (the release flag on
the command line only). The CLAUDE.md `javap` recipe on origination's embedded `helix-common-0.1.0.jar` lists
`ImageForensics.samsungSef`, `hasOffset` and `mpfEnd`, and `DocumentIntegrityService` carries `IMG_EMBEDDED_PDF`.
A fresh stack (`run-all.sh`) on a new `HELIX_DATA_DIR`; `run_regression.py` started under the SAME `HELIX_DATA_DIR`.

**The lane's suites alone, first:** `e2e_image_forensics` 207 / 0 (23 s), `--selftest` 52 / 0,
`e2e_rm_opportunities` 110 / 0 (21 s).

**The run:** report `regression-reports/20261225T211659` (JSON + MD, committed; `git_sha` `4602d5ed`), Overall PASS.

| | Reference `20261225T150144` (product/base `cdaf1a0e`) | This branch (`4602d5ed`) |
|---|---|---|
| Suites | 262 | 263 |
| Passed | 21,436 | 21,709 |
| Failed | 0 | 0 |
| Duration | 6,092 s | 5,331 s |

Per-suite deltas (every other suite is identical in passed and failed):

| Suite | Reference | This run | Why |
|---|---|---|---|
| `e2e_image_forensics` | — | 207 | this lane's new suite |
| `e2e_rm_opportunities` | 47 | 110 | this lane's §6b (63 checks) |
| `e2e_projection_validation` | 54 | 55 | product/base `fd312574` adds one check (expected) |
| `e2e_auto_decision_monitoring` | 126 | 128 | not this lane (the suite is unchanged on the branch): its QA sample is chosen by a hash of each decision's id, and the ids differ on a fresh store, so the number of per-sample checks varies (this run sampled 4 of 6, the reference 5 of 6) |

21,436 + 207 + 63 + 1 + 2 = 21,709. `e2e_postgres_profile` ran: 142 / 0 (201 s). `e2e_scanned_ocr` 45 / 0 with part C
NOT RUN (tesseract is not installed here; parts A and B ran). `e2e_channel_intake_safeguards` (the known flake)
passed first time, 83 / 0. Nothing was rerun.

The frontend was not re-run in round 2: no frontend file changed since round 1 (§4).

### 10.4 Measured sizes

- `e2e_image_forensics`' printed figures on the final run: **largest measured: checks 1052 characters, tamper 616,
  evidence 1168** (limits 2000, 1400, 4000).
- The other three `checks` entries (malware, certificate, validity), `len(compact(checks)) - len(compact(checks.tamper))`
  on the suite's clean fixtures stored through the shared stack's DMS: **436 characters on the clean JPEG** (checks 991,
  tamper 555) and **435 on the clean PNG** (checks 681, tamper 246). So with the 1400 tamper budget full, the column
  holds about 1835 of 2000 characters; a fifth `checks` entry has about 165 characters left. The polyglot's
  `tamper.pdf` key adds `"pdf":{"coverage":"FULL"}` (24 characters) where it applies and is inside the measured
  largest figures above. (The probe documents sit on that stack's store under subject `Measure / SIZE-PROBE`.)

### 10.5 Refuted or deferred (no change; the integrator's reasons)

- **u5f-forensics-3** (the container and motion-photo accounting trust one self-declared number): the brief
  prescribes that rule (`u5-brief-f.md:278`); a magic check on the payload would not stop a forger who can write an
  XMP attribute; and the polyglot evasion it names is closed by u5f-forensics-1, which runs PdfForensics whatever the
  trailer accounting says — on the round-5 condition (`DocumentText.isPdf`, the test that sends bytes to PDFBox):
  `%PDF-` in the first 1024 bytes, or any file declared a PDF, header or none, kept where PDFBox reads at least one
  page of it or PdfForensics finds PDF structure. A PDF hidden in a declared trailer of a file declared an image is not read as a PDF by PDFBox anywhere in
  the platform either (origination's `kind()` and `DocumentText` choose PDFBox only by the declaration or the leading
  magic), so nothing reads it as a statement.
- **u5f-propensity-2** (every raw TAKEN row is an approach; one application can be linked to many TAKEN rows): the
  brief prescribes this counting rule verbatim (`u5-brief-f.md:461`); one conversion per application would be an F4
  change to `convert`, outside this lane.
- **u5f-propensity-4** (one serial origination read per obligor): the pattern predates the lane (`score()` already
  reads limits serially per obligor with the same bound); the brief accepts the extra read; §6 "Cost" states it; the
  factor is absent as shipped.
- **u5f-tests-docs-6**: a duplicate of u5f-propensity-3, fixed there.
- **u5f-forensics-5, broad part** (a PARTIAL walk still states presence keys): open owner question Q-f7 (§8),
  unchanged. The narrow part is fixed.

### 10.6 Left for the owner

Nothing in round 2 needed an approval that was not available. The proposed CLAUDE.md sentences, the
`e2e_rm_opportunities` entry's description in `run_regression.py` and the FEATURE-COVERAGE F4 row sentence are in §9 for
the integrator, since this lane may not edit those lines.

## 11. Round 3

The integrator's round-3 review (NOT_READY on NEW-1). Fixes are new commits on the branch; product/base was not
merged in. Built with `mvn -DskipTests clean package` (`-Dmaven.compiler.release=21` on the command line only); the
CLAUDE.md javap recipe on `origination-service/target/origination-service.jar` lists
`public static boolean carriesPdf(java.lang.String, java.lang.String, byte[]);` in the embedded helix-common.

### 11.1 Items

| Item | Change | Commit |
|---|---|---|
| **NEW-1** (high) — the PDF check in the image arm ran only on `%PDF-` in the first 1024 bytes | New public `DocumentText.carriesPdf(fileName, contentType, bytes)`: true when the magic is in the first 1024 bytes, or when the file is declared a PDF (name `.pdf` or a content type naming pdf) and `%PDF-` occurs anywhere. `DocumentIntegrityService:156` uses it. G adds `deep_pdf_png` (a 1100-byte text chunk first, `%PDF-` at byte 1161), `deep_pdf_jpeg` (a comment, 1125) and `motion_pdf_jpeg` (a motion-photo trailer holding the PDF, 1646): as `statement.pdf` each reads PDF_TEXT_OVER_WHITEOUT WARN + IMG_EMBEDDED_PDF WARN (non-blocking), FINDINGS_OPEN, `tamper.pdf` stated; `deep_pdf_png` as `photo.png` / `image/png` reads no PDF_ code, no IMG_EMBEDDED_PDF, no `pdf` key. `DocumentText` was on the round-1 do-not-edit list; the round-3 review asks for the method there, so it is the one edit to that file (a new method and a private scan, `isPdf` unchanged). | `dae48e7` |
| **NEW-2** (low) — `XMP_CONTAINER+SAMSUNG_SEF` had no case | D: `container_jpeg + sef_trailer(SEF_BLOCKS)` no finding, trailerDeclaredBy `XMP_CONTAINER+SAMSUNG_SEF`; the `short=True` version IMG_DATA_AFTER_END WARN, trailerDeclaredBy None. | `89d8921` |
| **NEW-3** (nit) — `fitBudget` capped the summary before `pdf` was added | `ImageForensics.analyse(bytes, name, type, extra)` (the 3-argument form passes `Map.of()`); `fitBudget` measures the map AS STORED — `{coverage, summary + summaryTruncated, ...extra}` — and the arm passes `{pdf: {coverage}}` as `extra`. The `pdf` key with its comma is **26** characters (`,"pdf":{"coverage":"FULL"}`), not the 24 §10.4 states; §10.4 is left as measured. E adds `budget_pdf_png` (the pdFx chunk first, a 400-character Software, 30 long text keywords, 30 ancillary chunks), tuned so the round-2 rule stores **exactly 1400**; now stored **556** characters, under 1400 with `pdf` a dict and `summaryTruncated` true. | `dae48e7` |
| **NEW-4** (nit) — §10.2 R18 named `ImageForensics.java:297` | Corrected in place to `:298-301` (the XMP fallback). | this commit |
| **NEW-5** (nit) — `run_regression.py:279` named in §9 and §10.6 | Both now name the `e2e_rm_opportunities` entry, no line number. | this commit |
| Docs | §1 branch row, §6 D5 and the D9 bullet, §9's CLAUDE.md sentence (the integrator's wording), §10.5's u5f-forensics-3 refutation restated on the new condition; the suite docstring, its `run_regression.py` description and the FEATURE-COVERAGE E1 row (224 checks). | `25bd615`, this commit |

Q-f2 (with its widened default) and Q-f7 to Q-f11 stay with the owner; no behaviour of theirs changed.

### 11.2 Suites (own private stacks, final jars)

| Suite | Result |
|---|---|
| `e2e_image_forensics --selftest` | 52 passed, 0 failed |
| `e2e_image_forensics` | **224 passed, 0 failed** (207 at round 2; largest measured checks 1052, tamper 616, evidence 1168) |
| `e2e_document_integrity` | **68 passed, 0 failed** |

No full regression was run in round 3 (not asked); §10.2's round-2 figures stand as measured.

### 11.3 Mutations (same driver as §10.2: build `helix-auth,helix-common,counterparty-service,origination-service` clean, run `e2e_image_forensics`, `git checkout --`)

| Row | Line changed | Result | Failing checks | `git diff --quiet` after revert |
|---|---|---|---|---|
| N1 (NEW-1) | `DocumentIntegrityService.java:156` `DocumentText.carriesPdf(doc.getFilename(), doc.getContentType(), content)` → `DocumentText.isPdf(null, null, content)` (the round-2 magic-only condition) | 221 passed, **3 failed** | `deep_pdf_png`, `deep_pdf_jpeg`, `motion_pdf_jpeg` as statement.pdf (each NOTES_ONLY, no PDF code). The byte-41 polyglot cases still pass. | 0 |
| N2 (NEW-2) | `ImageForensics.java:329` (the `XMP_CONTAINER+SAMSUNG_SEF` else-if) deleted | 223 passed, **1 failed** | `container_sef_jpeg` (IMG_DATA_AFTER_END raised) | 0 |
| N3 (NEW-3) | `ImageForensics.java:971` the loop measures `oldSize(coverage, summary, truncated)` (round 2's body: `{coverage, summary}` + 25 while not truncated, extra keys ignored) | 222 passed, **2 failed** | `budget_pdf_png` shape (tamper 1400, checks 1812) and "the map AS STORED … is under 1400" (1400) | 0 |

### 11.4 Left for the owner

Nothing in round 3 needed an approval that was not available. The CLAUDE.md sentence in §9 (now with the round-3
wording) is still for the integrator to place.

## 12. Round 4

The integrator's round-4 review (NOT_READY on NEW-R3-1). The fix is a new commit on the branch; product/base was not
merged in. Built with `mvn -DskipTests clean package` (`-Dmaven.compiler.release=21` on the command line only); the
CLAUDE.md javap recipe on `origination-service/target/origination-service.jar` lists
`static boolean pdfStructure(com.helix.common.dms.integrity.PdfForensics$Report, byte[]);` in the embedded
helix-common's `DocumentIntegrityService`, and `carriesPdf` no longer in `DocumentText`.

### 12.1 The fix (`13cb9cf`; docs `7bf1d7e`, this commit)

The preferred fix. In the image arm (`DocumentIntegrityService.java:152-165`) PdfForensics runs on
`DocumentText.isPdf(name, type, content)` — declared a PDF, or `%PDF-` in the first 1024 bytes: the test that sends
the bytes to PDFBox (`DocumentText.java:106`). Its findings, `IMG_EMBEDDED_PDF` and `checks.tamper.pdf` are added only
when `pdfStructure` holds: the summary's `objects` > 0, or `%PDF-` / `%FDF-` anywhere in the bytes. The gate is decided
before `ImageForensics.analyse`, so `extra` and the stored-map budget are as in round 3 (`budget_pdf_png` still stores
556 characters). `DocumentText.carriesPdf` had no other caller and is retired: `DocumentText.java` is byte-identical
to the cut again. The class javadoc and the arm's comment state the rule.

G adds `fdf_pdf_png` (a pdFx chunk whose PDF starts `%FDF-1.4`, at byte 41; no `%PDF-`) and `headless_pdf_png` (a
1100-byte text chunk, then the PDF body from its first `1 0 obj`, at byte 1161; no `%PDF-` / `%FDF-`), each checked
for those offsets. As statement.pdf / application/pdf each reads PDF_TEXT_OVER_WHITEOUT WARN + IMG_EMBEDDED_PDF WARN
(not blocking), FINDINGS_OPEN, `tamper.pdf` stated; as photo.png / image/png no PDF_ code, no IMG_EMBEDDED_PDF, no
`pdf` key. The `jpeg_as_pdf` check adds: no IMG_EMBEDDED_PDF and no `tamper.pdf`.

### 12.2 The premise, live

Uploaded as statement.pdf on the suite's private stack (printed by the suite on every run):

| Fixture | Origination `extractionMethod` | Extracted text holds "Debt service coverage ratio" | Integrity `textMethod` / `textNote` |
|---|---|---|---|
| `fdf_pdf_png` | PDFBOX | yes | PDFBOX / none |
| `headless_pdf_png` | PDFBOX | yes | PDFBOX / none |

So PDFBox reads both as statements; the residual was real, and the fix closes it.

### 12.3 Suites (own private stacks, final jars)

| Suite | Result |
|---|---|
| `e2e_image_forensics --selftest` | 52 passed, 0 failed |
| `e2e_image_forensics` | **235 passed, 0 failed** (224 at round 3) |
| `e2e_document_integrity` | **68 passed, 0 failed** |

### 12.4 Mutations (the §10.2 driver: `helix-auth,helix-common,counterparty-service,origination-service` clean, `e2e_image_forensics`, `git checkout --`)

| Row | Line changed | Result | Failing checks | `git diff --quiet` after revert |
|---|---|---|---|---|
| M1 (driver id Z1) | `DocumentIntegrityService.java:158` `DocumentText.isPdf(doc.getFilename(), doc.getContentType(), content)` → round 3's `carriesPdf` rule inlined: `DocumentText.isPdf(null, null, content) \|\| (DocumentText.isPdf(name, type, null) && contains(content, "%PDF-"))` | 233 passed, **2 failed** | `fdf_pdf_png` as statement.pdf, `headless_pdf_png` as statement.pdf — nothing else | 0 |
| M2 (driver id Z2) | `DocumentIntegrityService.java:160` `if (pdfStructure(probe, content))` → `if (true)` (the structure gate dropped) | 234 passed, **1 failed** | `jpeg_as_pdf` "...and no PDF structure in it: no IMG_EMBEDDED_PDF and no tamper.pdf" | 0 |

A note on the record: the driver's first two runs used the ids M1 / M2, which round 1's rows already hold, so they
re-ran those older rows (the later dict entry wins) and gave figures that are not these mutations. Renamed Z1 / Z2;
the table is from that run, and M1 was also reproduced by hand (the same 2 failures). The final jars were rebuilt
clean after the driver.

### 12.5 Left for the owner

Nothing in round 4 needed an approval that was not available. §9's CLAUDE.md sentence now carries the round-4 wording
for the integrator to place. Q-f2 and Q-f7 to Q-f11 are unchanged.

## 13. Round 5

The integrator's round-5 review (READY_WITH_FOLLOWUPS at `5337019`). Follow-ups are new commits; product/base was
not merged in. Built with `mvn -DskipTests clean package` (`-Dmaven.compiler.release=21` on the command line only); the
CLAUDE.md javap recipe on `origination-service/target/origination-service.jar` lists
`static boolean pdfboxRead(com.helix.common.dms.DocumentText$Pages);` beside `pdfStructure` in the embedded
helix-common's `DocumentIntegrityService`.

### 13.1 Items

| Item | Change | Commit |
|---|---|---|
| **NEW-R4-1** (low) — the gate dropped PdfForensics' raw-byte findings on a declared-PDF image PDFBox reads | Widened, never narrowed (the preferred option). `DocumentText.pages` is read once at `DocumentIntegrityService.java:152`, before the arms, and reused for the certificate / validity reads below. The image arm keeps the probe when `pdfboxRead(pages) \|\| pdfStructure(probe, content)` (`:165`): `pdfboxRead` is `"PDFBOX".equals(pages.method()) && (pages.hasText() \|\| pages.scanned())`. Why this one: it is exactly "a PDF the platform reads as one" (the `IMG_EMBEDDED_PDF` text), with no new false positive (a JPEG with `/JS ` in a comment is not called a PDF, as the any-finding option would) and no change to `PdfForensics`' object pattern, which serves every PDF. Cost: a PDFBox load with no page reads false here (and so falls to `pdfStructure` alone). The gate is decided before `ImageForensics.analyse`, so `budget_pdf_png` still stores 556 characters. G adds `nul_js_png` (objects 1-6, NUL between the `N G obj` tokens) and `big_js_png` (objects 10000001-10000006), both a headerless white-out PDF with a JavaScript OpenAction at byte 41 of a PNG, built by `js_pdf(nums, sep)` beside `whiteout_pdf()`, each checked to hold no `%PDF-` / `%FDF-` and no object a port of PdfForensics' pattern finds. Restated: javadoc `:41-47`, the arm comment, G's docstring, the `run_regression.py` entry, D5, D9, §1, §9's sentence, the E1 row (245 checks). | `3ca7955`, `332b0b2`, this commit |
| **NEW-R4-2** (nit) — §1 'The branch' row's anchors | Now `:41-47` (javadoc) and `:152-193` (the text read `:152`, the image arm `:154-183`, then the PDF and NOT_APPLICABLE arms), inside the `try` at `:150`, at `3ca7955`. | this commit |

### 13.2 Premise, live (printed by the suite)

| Fixture as statement.pdf | Origination `extractionMethod` | Text holds the DSCR line | Integrity `textMethod` / `textNote` | Findings |
|---|---|---|---|---|
| `nul_js_png` | PDFBOX | yes | PDFBOX / none | PDF_ACTIVE_CONTENT WARN, IMG_EMBEDDED_PDF WARN, FINDINGS_OPEN |
| `big_js_png` | PDFBOX | yes | PDFBOX / none | the same |

As photo.png neither has a PDF_ code, IMG_EMBEDDED_PDF or a `pdf` key.

### 13.3 Suites (own private stacks, final jars)

| Suite | Result |
|---|---|
| `e2e_image_forensics --selftest` | 52 passed, 0 failed (PASS count not read in round 5; see §14.1; 52 / 0 re-run in round 6) |
| `e2e_image_forensics` | **245 passed, 0 failed** (235 at round 4) |
| `e2e_document_integrity` | **68 passed, 0 failed** |

### 13.4 Mutations (the §10.2 driver; fresh ids, checked unique in the driver's table)

| Row | Line changed | Result | Failing checks | `git diff --quiet` after revert |
|---|---|---|---|---|
| Q5a | `DocumentIntegrityService.java:165` `pdfboxRead(pages) \|\| pdfStructure(probe, content)` → `pdfStructure(probe, content)` (round 4's gate) | 243 passed, **2 failed** | `nul_js_png` and `big_js_png` as statement.pdf — nothing else | 0 |
| Q5b | `:165` → `if (true)` (the gate dropped) | 244 passed, **1 failed** | `jpeg_as_pdf` "...and no PDF structure in it: no IMG_EMBEDDED_PDF and no tamper.pdf" | 0 |

The final jars were rebuilt clean after the driver (round 7: that rebuild and the suites after it are not evidenced by a log — see §14.1 — and are superseded by round 6's logged runs).

### 13.5 Left for the owner

Nothing in round 5 needed an approval that was not available. Q-f2 and Q-f7 to Q-f11 are unchanged.

## 14. Round 6

The integrator's round-6 review (READY_WITH_FOLLOWUPS at `f23b936` for its code): an auditable record of the round-5
runs, and NEW-R5-1 (text). Product/base was not merged in.

### 14.1 The round-5 runs, as they happened

All five ran in this session, but on round 5 only their closing lines were read back (through `grep`), and no log was
committed, so the branch could not show them. What the session's scratch files and printed lines give:

| Run (§13) | Ran on | When (UTC) | Closing line as printed then |
|---|---|---|---|
| Clean reactor build (`-q`) and javap | the uncommitted tree that became `3ca7955` (no code change between) | build started 01:57:19 (the `-q` log's only lines are the JVM's start-up echo, written at start) | `build=0`; javap `static boolean pdfboxRead(com.helix.common.dms.DocumentText$Pages);` |
| `--selftest`, `e2e_image_forensics`, `e2e_document_integrity` | the same tree | 01:57–01:59 | `0` FAIL lines; `== e2e_image_forensics: 245 passed, 0 failed ==`; `== e2e_document_integrity: 68 passed, 0 failed ==` |
| Q5a, Q5b (driver) | `3ca7955` | finished 02:00:35 (driver log mtime) | `243 passed, 2 failed` / `244 passed, 1 failed`, `git diff --quiet` 0 each |
| Final rebuild + suites | `3ca7955` | build STARTED 02:00:40 (the `-q` log holds only the JVM's start-up echo, so its time is the start, not the end) | `245 passed, 0 failed` / `68 passed, 0 failed` as printed — **not evidenced** (no log of the build's end or of the suites); superseded by round 6 (§14.2) |

The round-5 selftest was counted then only as "0 FAIL lines" (its PASS count, 52, comes from round 4's count on the
same selftest). No round-5 run is unaccounted for, but because those logs are not on the branch, every one was run
again for round 6, with full logs (on the branch since round 7, §15). Nothing is marked NOT RUN.

### 14.2 Round-6 runs, logs (committed in round 7, §15)

All on `20a92d5` (the round-6 text commit; `commit.txt` holds the full id), logs in
`regression-reports/20261226T-u5f-round6/`:

| Run | Log | When (UTC) | Closing line |
|---|---|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | `build.log` | finished 02:56:49 | `[INFO] BUILD SUCCESS`, `[INFO] Finished at: 2026-12-26T02:56:49Z` |
| javap (CLAUDE.md recipe, origination-service.jar) | `javap.log` | 02:56:49 | `static boolean pdfboxRead(com.helix.common.dms.DocumentText$Pages);` and `static boolean pdfStructure(com.helix.common.dms.integrity.PdfForensics$Report, byte[]);` |
| `e2e_image_forensics --selftest` | `selftest.log` | 02:56 | 52 PASS lines, 0 FAIL lines, `exit 0` |
| `e2e_image_forensics` | `e2e_image_forensics.log` | 02:56:55–02:57:22 | `== e2e_image_forensics: 245 passed, 0 failed ==` |
| `e2e_document_integrity` | `e2e_document_integrity.log` | 02:57:22–02:57:49 | `== e2e_document_integrity: 68 passed, 0 failed ==` |
| Q5a, Q5b (the §10.2 driver) | `mutations.log`, `mutations-result.json` | 02:57:54–02:59:19 | Q5a `== e2e_image_forensics: 243 passed, 2 failed ==` (nul_js_png, big_js_png as statement.pdf); Q5b `== e2e_image_forensics: 244 passed, 1 failed ==` (jpeg_as_pdf); `git diff --quiet after revert: 0` each |
| Rebuild after the driver | `build-after-mutations.log` | finished 02:59:52 | `[INFO] BUILD SUCCESS` |

The premise prints, from `e2e_image_forensics.log`:

> `premise nul_js_png as statement.pdf: origination extractionMethod PDFBOX, text holds the DSCR line: True; integrity textMethod PDFBOX, textNote None`
>
> `premise big_js_png as statement.pdf: origination extractionMethod PDFBOX, text holds the DSCR line: True; integrity textMethod PDFBOX, textNote None`

Every result equals §13's, so neither the code nor §13 changes. (The two build logs had the JVM's one-line "Picked up JAVA_TOOL_OPTIONS / _JAVA_OPTIONS" echo of
this sandbox's proxy settings removed before commit; nothing else was edited in any log.)

### 14.3 NEW-R5-1 (`20a92d5`, text only)

"With at least one page" is now in the javadoc item (`DocumentIntegrityService.java:46`), G's docstring, D9 and the
FEATURE-COVERAGE E1 row; §10.5 states the round-5 condition ("kept where PDFBox reads at least one page of it or
PdfForensics finds PDF structure"). A PDF PDFBox loads with no page (`/Kids [] /Count 0`) keeps only `pdfStructure`'s
arm, as §13.1 intends.

### 14.4 Left for the owner

Nothing in round 6 needed an approval that was not available. Q-f2 and Q-f7 to Q-f11 are unchanged.

## 15. Round 7

The integrator's round-7 check of `e7a1ba0`. Docs and logs only: no code, no build, no run.

- **The round-6 logs are now on the branch.** `.gitignore:37` (`*.log`) had kept the seven `.log` files of
  `regression-reports/20261226T-u5f-round6/` out of `e7a1ba0` (only `commit.txt` and `mutations-result.json` went in).
  They were still in the container, unchanged since round 6, and are added with `git add -f` under their names. Before
  adding, each closing line §14.2 quotes was found in its file (`Finished at: 2026-12-26T02:56:49Z` and BUILD SUCCESS in
  `build.log`, BUILD SUCCESS in `build-after-mutations.log`, both javap lines, the selftest's 52 PASS / 0 FAIL /
  `exit 0`, `245 passed, 0 failed` and both premise prints, `68 passed, 0 failed`, the Q5a / Q5b lines and
  `git diff --quiet after revert: 0` twice), and none holds a credential or proxy setting (the JVM's proxy echo was
  removed in round 6, as §14.2 says). §14's heading and §14.1 now say when they were committed.
- **Stated but not evidenced, left as pushed.** `e7a1ba0`'s commit message and §14 as pushed said "full logs
  committed"; at that commit they were not. The commit is pushed, so its message stays as it is; this section is the
  correction.
- **Round 5's final rebuild (02:00:40).** Both round-5 build logs were written with `mvn -q`, so the only lines in them
  are the JVM's start-up echo and their times are when each build STARTED: 01:57:19 and 02:00:40. Nothing shows the end
  of the post-driver rebuild or the suites after it; §14.1's row and §13.4's sentence now say "not evidenced",
  superseded by round 6's logged runs.
- **§13.3's selftest row** now notes that round 5 did not read the PASS count (52 / 0 re-run in round 6).

Q-f2 and Q-f7 to Q-f11 are unchanged. Nothing needed an approval that was not available.
