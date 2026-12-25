# U3 lane f — Hindi customer documents (handoff)

Branch `claude/ubi-u3-f-hindi-documents`, cut `669c599ab6e6dfa735ebf189ab1c3793f887e5bf` on `product/base`. Briefs:
`docs/handoff/u3-brief-common.md`, `docs/handoff/u3-brief-f.md`. Every tier (1–4) shipped; nothing was cut.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 0 | `scripts/fixtures/docgen_golden_ar_bilingual.json` | The Arabic bilingual letter (html, clauses, clause order, title, languages, `documentTexts`) and its print text, captured twice at the cut on a fresh store before any code change (byte-identical). `e2e_hindi_documents` §3 compares the lane's output to it. |
| 1 | helix-common `lang/PrintFaces.java` (new) | One table of bundled print faces: ARABIC (IBM Plex Sans Arabic, rtl) and DEVANAGARI (IBM Plex Sans Devanagari, ltr), with weights → files and unicode-range. `forScript`, `scripts()`, and `refusal(code, script, direction)`: null, or one sentence naming why the language cannot print a second column. No other Java class holds a family, file name or range. |
| 2 | config `LanguageMasterValidator.java` | (2a) DOCUMENT_LANGUAGE: the rtl-only rule is replaced by `PrintFaces.refusal`, at the same position (before the title / label script checks). (2b) LANGUAGE: a record that an ACTIVE DOCUMENT_LANGUAGE opts in cannot move to a script or direction its face cannot set (400 naming the document language: retire it first). This now holds for a retiring edit too (review fix, §5). |
| 3 | decision `DocGenService.java`, `PrintFonts.java`, `PrintService.java` (one line), `ClauseTexts.java` (comment), `pom.xml` | The renderer checks the face only for the opted DOCUMENT_LANGUAGE record (a preferred language with no DOCUMENT_LANGUAGE stays silent English, as at the cut). A faceless one is English only, with `languageNote` "Not bilingual: …" and `DOCUMENT_LANGUAGE_FALLBACK` carrying `reason`. The second column's direction comes from the LANGUAGE record. Direction and script are pinned in `variables.documentTexts.<lang>` only off the legacy (rtl, ARABIC) pair, so an Arabic document's JSON is unchanged. A re-render keeps the pinned direction. `PrintFonts.faceCss(lang, script)` embeds the pinned script's face (cached per lang\|script), and the Arabic 503 message is byte-identical. The pom copies the two Devanagari woff2 files and the licence. |
| 4 | `scripts/e2e_bilingual_documents.py` | The zx probe is now a TAMIL-script language ("no bundled print face"), and its docstring §2 is updated. It is 114/0. |
| 5 | `frontend/src/assets/fonts/` + `fonts-manifest.json` | IBM Plex Sans Devanagari 400 / 700 (Devanagari subset) and its OFL licence, from `@fontsource/ibm-plex-sans-devanagari@5.3.1`. The tarball's sha512 and the three sha256 values match the brief. The package was never installed and nothing from it was run. |
| 6 | config `seed/HindiDocumentsSeeder.java` (new, `@Order(49)`), `i18n/doc-clause-text-hi.json` (new) | LANGUAGE/hi (Hindi, हिन्दी, ltr, DEVANAGARI), eleven `hi:<clauseKey>` texts (illustrative, Western digits, the ar variants / requires / placeholders) and DOCUMENT_LANGUAGE/hi (SANCTION_LETTER, Devanagari title / labels / footer). All are `active: false`. Seeding is absent-only, and each record is validated before `seedIfAbsent`. |
| 7 | `frontend/src/pages/DocGen.tsx` | `secondDirection(doc, lang)` reads the pinned direction (anything but `ltr` reads rtl). The three `dir="rtl"` literals are now `dir={secondDir}`. The hint text is byte-identical. |
| 8 | `scripts/e2e_hindi_documents.py` (new), `run_regression.py`, `e2e_base_posture.py` | 88 assertions: seeds, refusals, Arabic golden, Hindi off and on, 2b, surgery, print face, charges English only, fallbacks, figures of record, and every probe restored. Registered after `e2e_charges_schedule`. Base posture also checks that DOCUMENT_LANGUAGE/hi is inactive. |
| 9a | `frontend/src/studio.css` | Two `@font-face` blocks (400 / 700, Devanagari range) after the Arabic block, and `html[data-skin="studio"] [lang="hi"]` with DM Sans first. The family is not added to `--font-sans`. It styles every `lang="hi"` element: the DocGen clause titles and editor, and Hindi's own name in the account menu. Round 2 (u3f-ui-1): `ui.tsx` `frameDoc` copies the bundled script faces into the DocGen preview frame. |
| 9b | `frontend/e2e/hindi_docs_ui.mjs` (new) | 11 checks on the `--ui-fixture` / `--ui-restore` fixture: the preview's `div[lang=hi][dir=ltr]` columns (none rtl), the on-screen Hindi titles and their face stack, the editor and title field lang=hi dir=ltr, the shell ltr, and the restore. |
| Docs | `docs/ARABIC-RTL.md` §5, §5a (new), §7, §8; `docs/DEPLOYMENT-AIR-GAPPED.md` Fonts row; `docs/UI-CONTRACT.md` 10A.5 | The face rule, Hindi shipped inactive, the pinned direction, isolation, charges English, the activation order, and the account-menu side effect. |
| SBOM | `sbom/` | Regenerated with `build_sbom.py --skip-maven`. See §6 for the AI-BOM hash. |

## 2. Commits

`3ef19ab` golden at the cut · `9b42641` print faces, validator, renderer, print plumbing, fonts, seeds · `556c6b1` DocGen
direction · `197e2cf` the suite, registration, base posture · `d11c8c8` SBOM · `ae4310e` docs · `ac38fb5` studio.css
and `hindi_docs_ui` · `8f1cb16` review fixes · this handoff. No fix commit was named by the integrator; nothing was merged.

## 3. Migrations

None. The block 510–519 is unused on both lines (lost).

## 4. Verification

- **Build:** `mvn -DskipTests -Dmaven.compiler.release=21 clean package` OK. With the javap recipe, `PrintFaces` (`refusal`, `forScript`) is deployed in both `config-service.jar` and `decision-service.jar`.
- **Fresh store** (`HELIX_DATA_DIR` new and empty), `run-all.sh`, seeders settled, then `e2e_base_posture --live` on the untouched stack: **32 passed, 0 failed** (the cut has 31; +1 is the DOCUMENT_LANGUAGE/hi check).
- **Full regression:** **Overall PASS: 257 suites, 20,721 assertions passed, 0 failed, 77 min** (sum of suite times; report `total_duration_sec` 4,619 s, run on `8f1cb16`). The run was alone on the fresh store, after `e2e_base_posture --live`. The reference on the cut is 256 suites and 20,639 passed. The +1 suite is `e2e_hindi_documents` (88). `e2e_base_posture` gained 1 assertion (32). That would give 20,728, so the total is 7 short of a plain sum. No per-suite count from the cut run was available to attribute that difference. Several suites' counts depend on the stack's state (for example `e2e_smoke` 549 here). No suite failed, so nothing needed a demo against the cut. Neighbour suites: `e2e_language_default_switch` 59/0, `e2e_arabic_rtl` 83/0, `e2e_arabic_notices` 45/0, `e2e_charges_schedule` 209/0, `e2e_bilingual_documents` 114/0, `e2e_channel_intake_safeguards` 83/0 (in the run, not alone). Reference on the cut: 256 suites, 20,639 assertions passed, 0 failed.
- **Lane suites:** `e2e_hindi_documents` 88/0 (run repeatedly; it can be rerun), `e2e_bilingual_documents` 114/0, `e2e_base_posture` 32/0 live and seeded.
- **Frontend:** `npm ci`, `tsc --noEmit` OK, `vite build` OK, strict ui-contract lint on `DocGen.tsx` 0 violations. Selftests: rtl 13/0 (check 0 failures), i18n 433/0, screens 18/0, lint 194/0, nomenclature 14/0, case 268/0, workbench 139/0. Browser suites (Vite on :5173): `hindi_docs_ui` 11/0, `arabic_docs_ui` 35/0, `arabic_rtl_ui` 27/0, `browser_smoke` 86/0, and `ui_contract_sweep` exit 0 with pageFailed 0. `ui_chains`: the first run failed one check (§13.2 "Pending master approval → Master Data", no Review link on My Workspace: the stack held no pending master record at that moment). It was re-run on the restarted fresh-store stack after the regression: 129 passed, 0 failed (the known flaky-click / state-dependent suite in the reference). `rtl_ltr_parity` exit 2, NOT RUN: its fixture deal is not on this stack, as in the reference.
- **Static guards:** `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`, `check_masters_catalogue` all OK; `airgap_check` 23/0 (FONTS: 20 files, 20 referenced once studio.css names them); `gen_http_client_inventory --check` up to date; `e2e_airgap_check` 84/0; `check_client_content` 0 hits before every push; commit messages checked against the deny patterns with 0 hits.
- **Mutation proofs** (each reverted afterwards; tree clean):
  - M1. `pair` hard-codes `dir="rtl"`: hindi 81/6 (ltr column count, no dir=rtl, facilities, conditions, hostile, re-render).
  - M2. Face check moved before the opted-record loop: 85/2 (§9c's silent case gains a languageNote).
  - M3. Direction / script stored always: 85/2 (§3 variables, `documentTexts.ar` keys vs golden).
  - M4. Arabic face served for DEVANAGARI: 84/3 (§7 faces, range, rule).
  - M6. Face rule dropped from the validator: hindi 84/3 (zw, zv ×2), bilingual 113/1 (zx).
  - M7. Direction check dropped from `PrintFaces.refusal` (clean build): 84/3 (zv ltr / rtl, 2b rtl).
  - M8. `hi:fees_summary` without `active`: a private config-service on a fresh store and an OS-assigned port seeded 10 texts and logged the refusal, so §1's "exactly 11" fails. This was shown on the private boot, not through the gateway.
  - M9. 2b disabled: hindi 85/2 (LANGUAGE/hi TAMIL / rtl edits 200); bilingual unchanged 114/0.
  - M10. LANGUAGE/hi restore dropped: hindi 86/1, and `e2e_base_posture --live` 30/2 (LANGUAGE/hi undeclared in force). Restored: 32/0.
  - M11 (review fix). 2b back under `if (mineActive)`: hindi fails "LANGUAGE/hi edited to retired and right to left … is 400" (got 200).
  - M12 (Tier 4). `DocGen.tsx` `secondDir = "rtl"`: `hindi_docs_ui` 7/4 (titles, face stack, editor, title field).
  - M13 (Tier 4). studio.css `[lang="hi"]` rule disabled: `hindi_docs_ui` 10/1 (the face stack check; the computed stack fell back to `--font-sans`).
- **Not run / not asserted live:**
  - 503 `PRINT_FONT_UNAVAILABLE` for Devanagari: it needs a jar without the face.
  - 502 `DOCUMENT_LANGUAGE_UNREADABLE`: it needs config down mid-render.
  - The renderer's faceless fallback for an opted record (`DocGenService.documentLanguage`, the `notBilingual` branch) cannot be reached through the API, because 2a / 2b refuse every way in. It is covered by M2's sibling reasoning only.
  - A mutation of "render reads the LANGUAGE's current direction instead of the pinned one" was not run. It needs a new upstream read in the render path. M1 and M3 cover the pinned value.
  - `e2e_postgres_profile` was not run: the lane adds no migration and no SQL.

## 5. Independent review

A workflow with three reviewers (backend, frontend, test honesty) that had not written the code, each followed by an adversarial verifier.
- **Backend, confirmed → fixed.** 2b ran only for an ACTIVE LANGUAGE edit. A single edit could retire LANGUAGE/hi and move its direction while DOCUMENT_LANGUAGE/hi was active. After that, DOCUMENT_LANGUAGE/hi could not be retired: its check reads the retired language, so the remedy the error names failed. 2b now runs on every LANGUAGE edit. The suite gains the case "retired and right to left", and M11 proves it.
- **Test honesty, confirmed → fixed.** `run()` kept DOCUMENT_LANGUAGE/hi's live payload as the restore target. After a killed UI run left it ACTIVE, the restore wrote nothing. The target is now the live payload with `active=False`.
- **Test honesty, refuted.** `hindi_docs_ui`'s "loads from the app's own bundle" does not inspect the src URL. The no-CDN rule is enforced by `airgap_check` FONTS and the manifest's sha256. The name claims more than the check proves; the check is kept.
- **Frontend:** no findings.
- After the fixes: `e2e_hindi_documents` 88/0 and `e2e_bilingual_documents` 114/0. Both are included in the full regression above.

**Co-edited hunks, by anchor text:**
- `scripts/run_regression.py`: the new entry after `("e2e_charges_schedule", …` and before `("e2e_language_default_switch", …`. The `e2e_base_posture` description reads "DOCUMENT_LANGUAGE/ar and /hi inactive".
- `scripts/e2e_base_posture.py`: the docstring line "DOCUMENT_LANGUAGE/ar and DOCUMENT_LANGUAGE/hi are inactive;". The `dl_hi` check sits after the check "DOCUMENT_LANGUAGE/ar is inactive".
- `PrintService.java`: the single line `printFonts.faceCss(DocGenService.secondLanguage(d), DocGenService.documentScript(d))`. It stays one long line.
- `fonts-manifest.json`: two entries appended at the end of the list. The file has no trailing newline, as at the cut.
- `decision-service/pom.xml`: the two Devanagari woff2 includes and `IBM-Plex-Sans-Devanagari-OFL.txt`, after the Arabic includes.
- `frontend/src/studio.css`: after the Arabic 700 face (`ibm-plex-sans-arabic-arabic-700-normal.woff2`).

## 6. Decisions taken

- Brief decisions 1–14 as written: bundled faces only (LATIN refused); face direction = LANGUAGE direction; `<bdi>` kept in every second column; direction / script pinned off the legacy pair; Western digits; SANCTION_LETTER only; no Hindi screens, notices or reason texts; weights 400 / 700; nothing on; faceless-at-render is English with note + fallback (only for an opted record); illustrative wording; print page `<html lang="en">`; charges English; the table in helix-common.
- **Not byte-identical, with reasons:**
  - The AI-BOM's `docgen-clause` prompt-site sha256 and `generatedAt` changed. `build_sbom.py` hashes the whole `DocGenService.java` file, and no prompt text moved.
  - The frontend CycloneDX file gains the two font `file` components.
  - The zx probe's text in `e2e_bilingual_documents` changed.
  - A faceless opted language now carries `languageNote` / `DOCUMENT_LANGUAGE_FALLBACK.reason`, which was unreachable before.
  - Arabic documents, the print page and the English output are byte-identical (golden, §3, §4).
- The §8 charges probe (TAX_RATE `ZZ_HI_TAX`, CHARGE_SCHEDULE `ZZ_HI_FEE`) is scoped by `when` to TERM_LOAN × LARGE_CORPORATE, the suite deal's segment, and retired in the finally. The probe templates `ZZ_HI_CHARGES` / `ZZ_HI_CHARGES_LATE` are left ACTIVE and inert, as other suites leave theirs.
- M8 was proved on a private boot, because a seeder runs only at startup.

## 7. What was cut / what must follow

Nothing was cut. The seeder writes these types: **LANGUAGE** (`hi`), **DOC_CLAUSE_TEXT** (eleven `hi:<clauseKey>`), **DOCUMENT_LANGUAGE** (`hi`), all inactive. To follow: a live proof of the two unreachable error paths in §4, if the owner wants them (a fault switch would be needed, which this lane did not add).

## 8. Open questions for the owner

- **Q-f1.** Should the Hindi seeds stay on base (inactive) or move to a client overlay? Default: base, inactive.
- **Q-f2.** Should a LATIN-script second language print in the system face? Default: refused.
- **Q-f3.** Should the Hindi column use Devanagari digits? Default: no.
- **Q-f4.** Should Hindi cover templates beyond the sanction letter? Default: no.
- **Q-f5.** Should Marathi or Nepali be seeded? Default: no. They are configuration only now.

## 9. Proposed text for the integrator

**CLAUDE.md**, in the bullet "**Screen language is governed data; …**", sub-bullet "**Customer documents are governed text.**": replace "(right-to-left languages only; shipped `ar` inactive)" with:

> (either direction, but only for a language whose script has a bundled print face of that direction — helix-common `PrintFaces`: ARABIC rtl, DEVANAGARI ltr; the direction and script are pinned on the document, absent = rtl / ARABIC; shipped `ar` and `hi` inactive)

In the same bullet's sub-bullet "**Fonts.**", append:

> a print face is added to `PrintFaces`, the decision-service pom includes and the manifest together

Nothing else: no HA-DR row (no lock, job or in-JVM state beyond `PrintFonts`' read-only per-face CSS cache, which is derived from the jar), no `requireGlobal` line, and no `PromptNormaliser.PREFIXES` entry.

## Round 2 — integration review

The integration review ran at `a02be7ba`. Its seven CONFIRMED / PLAUSIBLE findings were all fixed. One finding is one
commit, except where the integrator grouped them. Each fix is proved by a mutation: the product was made wrong, the
case failed, and the product was restored.

| Finding | Change (commit) | Proof |
|---|---|---|
| u3f-server-2 + u3f-test-1 (pinned direction / script untested) | `e2e_hindi_documents` §6b (`1318972`). A fresh Hindi draft is generated. Then DOCUMENT_LANGUAGE/hi is retired and LANGUAGE/hi is moved to rtl TAMIL, which 2b allows with no active DOCUMENT_LANGUAGE/hi. An English edit re-renders the draft. The suite asserts `<div lang="hi" dir="ltr">` with no `dir="rtl"`, `documentTexts.hi` still ltr / DEVANAGARI, and a print with exactly the two manifest Devanagari faces. The finally restores LANGUAGE/hi first, then DOCUMENT_LANGUAGE/hi. | **R2a**: `renderBilingual` reads the LANGUAGE master's current direction → 99/1 (the §6b re-render check). **R2b**: `PrintService` passes the master's current script → 99/1 (§6b print: 503 `PRINT_FONT_UNAVAILABLE: the TAMIL print face …`). |
| u3f-server-3 (upgrade trap) | `LanguageMasterValidator.documentLanguage` (`5d7f0eb`): the face check is skipped only for a retirement (`active:false`) of a record that is ACTIVE now. Every other payload keeps it, so the zx / zw / zv needles are unchanged. ARABIC-RTL §5a states the case and its remedy (`94b1ff6`). | **Upgrade proof** on private config-service boots (OS-assigned ports, fresh stores). The cut's jar plants LANGUAGE/zu (rtl, LATIN), the eleven `zu:` texts and an ACTIVE DOCUMENT_LANGUAGE/zu (all 200); then this lane's jar boots on the same store. Before the fix (`8f1cb16`'s validator): the retirement is 400 for its face, retiring LANGUAGE/zu is 400 "retire DOCUMENT_LANGUAGE/zu first", and so is a relabel. That is the trap. With the fix: the retirement is 200, then retiring LANGUAGE/zu is 200, and re-activation is still 400. This is a recorded proof, not an automated case. config-service has no JUnit runner, the state cannot be reached through today's API on a fresh store, and the proof needs the cut's jar. |
| u3f-server-4 (where the face applies) | UI-CONTRACT 10A.5 and ARABIC-RTL §5a now name every `lang="hi"` element, the menu's own name included (`94b1ff6`). No code. | Docs only. The optional menu-label assertion was not added. |
| u3f-ui-1 (face never reached the preview) | **Option A** (`c1daaef`). `ui.tsx` `frameDoc` copies the bundled `@font-face` rules for each script the document marks (`lang="ar"` / `lang="hi"`), each `url()` resolved against its own stylesheet, plus `[lang]` family rules with DM Sans first. A document marking neither gets a byte-identical frame. `hindi_docs_ui` checks inside the frame: the computed family and a face whose status is loaded, with no `load()` call (polled from the runner, because the frame is sandboxed with no scripts and its timers never fire). | **Mutation**: `scriptFaceCss` returns "" → `hindi_docs_ui` 11/2 (both frame checks). `arabic_docs_ui` 35/0 and `arabic_rtl_ui` 27/0 after the change. `rtl_ltr_parity` is exit 2, NOT RUN: its fixture deal exists only on the database it was captured on, as in the reference. It could not be proved unchanged here; by construction an English (ltr) preview's frame is byte-identical, because `scriptFaceCss` returns "" for a document marking no `ar` / `hi`. An Arabic preview's frame now carries the Arabic face too, which is the brief's purpose. Option B was not needed. |
| u3f-test-4 (fallback detail unpinned) | `fallback_detail` in §8 and §9a (`1318972`): the newest `DOCUMENT_LANGUAGE_FALLBACK`'s detail keys are exactly documentId / language / missingClauses / templateKey, with language hi and missingClauses `["charges_schedule"]` / `["validity"]`. | **R2c**: an unconditional `fb.put("reason", …)` → 98/2 (both). |
| u3f-test-5 (charges probe scope, no §0 check) | The docstring now says what the probe matches (TERM_LOAN × LARGE_CORPORATE, the closest the `when` grammar allows; the Arabic deal is MID_CORPORATE). §0 calls `retire_charges()` first and checks that neither `CHARGE_SCHEDULE/ZZ_HI_FEE` nor `TAX_RATE/ZZ_HI_TAX` is in force (`1318972`). | Run green (both §0 checks pass). The leftover case is cleared by the retire that precedes the check. |

Refuted by the integrator, with no action: u3f-server-1, u3f-test-2, u3f-test-3.

`ui.tsx` is on the common brief's no-edit list. It was edited at `frameDoc` only, because the integrator chose
Option A for u3f-ui-1, which names that function. The anchor text is `function frameDoc(html: string): string {`: the new
`SCRIPT_FACES` / `scriptFaceCss` sit directly above it, and its `style` line gains `${scriptFaceCss(html, font)}`
before `</style>`.

**Merge.** `origin/product/base` `0e5bdbc1` (U2 lane a: org placement in DoA routing, helix-common `org/`) was
merged `--no-ff` (`3db4492`). It merged cleanly: `check_migration_parity` OK, `check_client_content` 0 hits, and
`e2e_hindi_documents` still registered.

**Counts after round 2.**
- `e2e_hindi_documents` 100/0.
- `hindi_docs_ui` 13/0, `arabic_docs_ui` 35/0, `arabic_rtl_ui` 27/0, `browser_smoke` 86/0; `rtl_ltr_parity` NOT RUN (exit 2).
- Clean build OK (`-Dmaven.compiler.release=21`).
- Fresh store: `e2e_base_posture --live` 32/0, then the full regression, run alone on `3db4492` (this lane merged with `0e5bdbc1`): **Overall PASS, 259 suites, 20,898 assertions passed, 0 failed, 99.5 min** (sum of suite times). Round 1 had 257 / 20,721. The +2 suites are the merged base's `e2e_org_routing` (109) and `e2e_org_rollups` (52), and `e2e_hindi_documents` grew to 100. Neighbour suites: `e2e_bilingual_documents` 114/0.
- Browser suites on the merged code (Vite :5173, the same store, after the regression): `hindi_docs_ui` 13/0, `arabic_docs_ui` 35/0, `ui_contract_sweep` exit 0 (pageFailed 0), `ui_chains` 129/0.
- Static: `check_migration_parity` OK and `check_client_content` 0 hits after the merge; strict ui-contract lint on `ui.tsx` 0 violations; `tsc`, `vite build`, and the i18n / screens / lint / rtl selftests green.

