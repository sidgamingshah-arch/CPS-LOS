# Week 4 · lane c — Theme O at full depth: bilingual documents, the default-language switch, Arabic notices

Branch `claude/bdb-w4-c-arabic-docs`, cut from `f1cd787`. Migration block 290–299; two versions used: config `V2.290` and
decision `V99.8.290`, each with its PostgreSQL twin. **All five tiers were reached**: A, B, C and D are built, and
Tier E is written below as follow-ups, as the brief intends.
- **Documents.** Customer-facing clause text moved out of Java into the governed `DOC_CLAUSE_TEXT` master. The English
  text is byte-identical to the cut, proven by a golden captured before any code change. An opted-in template renders
  English beside Arabic, with the Arabic face embedded in the print page under its CSP. Bilingual documents are OFF as
  shipped.
- **Default language.** It moves only through one governed, maker-checker act that rewrites both LANGUAGE records
  together.
- **Notices.** Withdrawn, disbursed, closed and settled notices exist in Arabic.
- **CSS.** Every stylesheet is logical, and left to right is byte-identical to the cut.
- **SBOM.** The bundled fonts are SBOM file components.
- **Catalogue.** Three new illustrative screen namespaces.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| English golden (step 0) | `scripts/fixtures/docgen_golden_en.json`, `e2e_bilingual_documents.py --capture-golden` | Captured at the cut, before any code change, and committed alone. It covers a probe template `ZZ_GOLDEN_ALL_CLAUSES` (all 32 clause keys, one in mixed case, plus one unknown key), the sanction letter, the pre-populated documents and the English print page. |
| `DOC_CLAUSE_TEXT` master | config `LanguageMasterValidator` (`docClauseText`), `DocumentLanguageSeeder` `@Order(25)`, `i18n/doc-clause-text-en.json` (32), `doc-clause-text-ar.json` (11) | Key `<lang>:<clauseKey>`. Payload `{language, clauseKey, title?, variants: [{requires, body}], labels?, illustrative, active}`. The body allows only the closed placeholder set, is at most 4000 characters, has no markup, and a non-shipped text must be in its language's script. The `en` text of a clause an active template names cannot be retired (a template naming no clauses names `DocTemplateClauses.DEFAULT`, integration fix). A non-shipped `approved_facilities` must state `labels`, and a record with a jurisdiction is 400 at submit and at approval (integration fixes, §10). The English is the text the Java renderer produced, byte for byte. The Arabic covers the eleven SANCTION_LETTER clauses and is illustrative. |
| `DOCUMENT_LANGUAGE` master | the same validator (`documentLanguage`); seeded `ar`, `active: false` | Key: the language code. Payload `{language, templates: {KEY: {title}}, labels (7), illustrative, active}`. Refused: the shipped language, a left-to-right language (review fix), an inactive template, a label not in the script, a jurisdiction (integration fix). ACTIVE only while every clause of every listed template has an active, jurisdiction-free text in that language. |
| TNC_MASTER `texts` | the same validator (`tncTexts`) | Optional `texts {<lang>: {title?, body}}`, validated only when present. No Arabic TNC text is seeded. |
| Governed rendering | decision `ClauseTexts`, `DocGenService` (`renderTemplateClause` reads the master), `PrintFonts`, `PrintService`, `DocGenDtos`, `DocGenController`, `GeneratedDocument` + `V99.8.290` | The variant whose requires are met wins. Then, in order: escape, `**bold**`, one placeholder pass. The second column puts figures in `<bdi dir="ltr">` and values in `<bdi>`. The language is decided strictly (502 `DOCUMENT_LANGUAGE_UNREADABLE`, nothing saved): an active DOCUMENT_LANGUAGE listing the template, then the counterparty's preference, else the governed default. The shipped `en`, an inactive language or an ltr one gives English only. A missing clause text gives English only with `languageNote` and `DOCUMENT_LANGUAGE_FALLBACK`. Clause surgery works per language: an English edit marks the counterpart stale, and confirm is 409 `BILINGUAL_TEXT_INCOMPLETE`. Word / Excel are 409 `BILINGUAL_FORMAT_NOT_SUPPORTED`. The print page embeds IBM Plex Sans Arabic as a `data:` URI (CSP `font-src data:` only), copied into the jar at build time from the one vendored file and checked by sha256 at load (503 `PRINT_FONT_UNAVAILABLE`). Jurisdiction-scoped rows are ignored (review fix), and since the integration fixes neither master accepts one. |
| DocGen screen | `pages/DocGen.tsx` | A languages line and the `languageNote` Notice. Each clause shows its Arabic title (`lang dir`), with an "Arabic text to review" StatusChip when stale or missing. An "Edit Arabic" panel holds a `lang="ar" dir="rtl"` editor; a person's own text is shown exactly as stored, never parsed as HTML (review fix). Word / Excel are disabled GateButtons with their reason. The confirm gate names the incomplete clauses before the click. `GovFlow lane="det"` is unchanged. |
| Shipped vs default language | helix-common `lang/ShippedLanguage`; frontend `i18n-rules.ts` `SHIPPED_LANGUAGE` / `isShipped()`, `i18n.ts` | SHIPPED = `en`, the code's own text, never translated or retired. DEFAULT = the LANGUAGE record marked default. The validators refuse a translation, applicant template or customer text in the shipped language. |
| Default-language switch | config `LanguageDefaultSwitchService` / `Controller` (`/api/languages/default-switch`), `LanguageDefaultSwitch` + `V2.290`, `MasterDataService.applyLanguageDefaultSwitch`; helix-common `ProtectedAction.LANGUAGE_DEFAULT_SWITCH` (ACCESS_ADMIN, COMPLIANCE) | Request: a person, a reason of 10–500 characters. 409 for `LANGUAGE_NOT_ACTIVE`, `LANGUAGE_ALREADY_DEFAULT`, `LANGUAGE_SWITCH_PENDING` (unique partial index) and `LANGUAGE_SWITCH_PENDING_RECORDS`. Approve: by another holder (the requester gets 403). 409 for `NOT_PENDING`, `STALE` and `PENDING_RECORDS`. Then two new ACTIVE versions are written in one transaction under `master-records`/`all`, both are validated, and `LANGUAGE_DEFAULT_SWITCH_APPLIED` is audited. Reject needs a comment of at least 10 characters. A single-record default change is still refused, and the refusal names the switch. Coverage is shown, never a gate. |
| Governed default on notices | helix-common `NoticeMasterReader.defaultLanguageCode()`, `LifecycleNoticeService` (two anchors) | A leg with no preference is decided against the governed default; an unreadable master throws, so the notice retries. The shipped language is decided before any lookup (review fix). A leg that cannot be built in its language is sent in the shipped `en` (`<EVENT>_APPLICANT`), and the row (`; language: en`) and `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK` ("told in the shipped language (en)") say so (integration fix). |
| Switch panel | `pages/language-default-switch.tsx` on Masters › LANGUAGE; `api.ts` `languageDefault` | Shows the current default, coverage, the request form, and the pending switch with approve / reject GateButtons (SoD reason first). History in a DataTable. `loadI18n(true)` runs after apply. |
| Arabic servicing notices | config `LanguageSeeder` | Illustrative `_AR` templates for WITHDRAWN, DISBURSED, CLOSED and SETTLED, with the English counterparts' placeholders. The seeders validate only a record they are about to insert (`MasterDataService.delivered`), so a boot after a switch logs no false error (integration fix). |
| CSS | `styles.css`, `config-value-editor.css`, `pages/hub-{layout,post,pre}.css`; `scripts/rtl-css-check.mjs`, `rtl-css-baseline.json` | Every physical left / right declaration is logical. Two deliberate ones are marked `rtl-ok` with a `[dir="rtl"]` mirror: the `.table-scroll` shadows and the `.wb-tabs-row` fade. The check walks every `*.css` under `src` and treats every sheet as strict whatever the baseline lists; any baseline entry fails the check, naming the sheet (integration fix). The baseline is empty. |
| LTR parity | `frontend/e2e/rtl_ltr_parity.mjs`, `fixtures/rtl-ltr-parity.json` (captured at the cut, before any CSS edit) | LTR: each converted selector matched on 40 screens computes as at the cut. RTL: the same page is read twice in one synchronous evaluate, and each element is the mirror of itself (lengths within 0.5 px). |
| SBOM font components | `scripts/build_sbom.py` `font_components`; `e2e_airgap_check.py` §4; `sbom/` | One CycloneDX `file` component per manifest font: SHA-256, licence by name, source, and a version only where one is stated. |
| Screen catalogue | `i18n/ui-translation-ar.json` `workspace` (131), `case` (27), `docgen` (18); `i18n-pinned-labels.json`; `i18n-selftest.mjs` | New namespaces only. Texts were harvested by recording `term()`'s input in a browser over My Workspace, the Deal Workspace and the case frame (modules and case mode), less the shell and the held texts. Document Generation's came from its label points. The selftest reads its groups from the file's keys. The texts on these screens that reach no label point, and so stay English, are listed in §11 (`frontend/scripts/i18n-unreached-texts.mjs`). |
| Tests | `scripts/e2e_bilingual_documents.py`, `e2e_language_default_switch.py`, `e2e_arabic_notices.py` (registered after `e2e_arabic_rtl`; `e2e_lifecycle_rekyc` stays last); `e2e_arabic_rtl.py` (seeded sets derived); `frontend/e2e/arabic_docs_ui.mjs`, `rtl_ltr_parity.mjs` | See §4. |
| Docs | `docs/ARABIC-RTL.md`, `UI-CONTRACT.md` §10A.8–11, `DEPLOYMENT-HA-DR.md` (invariant + human-gate rows), `DEPLOYMENT-AIR-GAPPED.md` (Fonts row) | |

## 2. Commits

| Commit | Subject |
|---|---|
| `4c440a2e` | capture the English document golden at the cut |
| `40f83462` | governed bilingual customer documents (Tier A backend) |
| `18130b6a` | bilingual documents on screen (Tier A UI) |
| `ea55fef4` | the default-language switch (Tier B) |
| `5efae589` | Arabic servicing notices; the LTR parity fixture (Tier C) |
| `5ddf99ca` | fonts as SBOM file components; e2e_arabic_rtl reads its seeded sets |
| `6baa5113` | the screen catalogue (Tier D) — ar:workspace, ar:case, ar:docgen |
| `77837038` | docs — ARABIC-RTL, UI-CONTRACT §10A, HA-DR rows, air-gapped Fonts |
| `7748ce83` | every stylesheet in logical properties; the baseline emptied |
| `9be3ddb5` | independent-review fixes |
| (this) | handoff; AI-BOM prompt-site hash refreshed; parity deal-presence read fixed; arabic_docs_ui re-opens the focused document; the regression report |

## 3. Migrations (both lines)

| Service | Version | SQLite | PostgreSQL twin |
|---|---|---|---|
| config-service | `V2.290__o_language_default_switches` | `db/migration/` — table `language_default_switches` + unique partial index `ux_language_default_switch_pending` (`WHERE status = 'PENDING'`) | `db/migration-postgres/` (same version and description) |
| decision-service | `V99.8.290__o_document_languages` | `generated_documents.languages varchar(255)`, `language_note varchar(500)`, both nullable | twin, `text` |

`check_migration_parity.py`: OK. `e2e_flyway_migration.py --service decision-service --version 99.8.290 --base
/home/user/helix-data-cut-base` (a decision data dir populated BEFORE V99.8.290, 14 generated_documents rows): 26
passed, 0 failed.

## 4. Verification

All on the final code, the review fixes included (`9be3ddb5`), unless a row says otherwise.

| Step | Result |
|---|---|
| `mvn -o -DskipTests -Dmaven.compiler.release=21 clean package` | BUILD SUCCESS |
| FRESH `HELIX_DATA_DIR` (`/home/user/helix-data-w4c-final`) + `run-all.sh` + `run_regression.py` (full) | **217 suites, 16,926 passed, 0 failed, Overall PASS** (`regression-reports/20261223T054851.{md,json}`; week-3 head: 214 / 16,714). `e2e_lifecycle_rekyc` ran last. |
| ...this lane's suites in that run | `e2e_bilingual_documents` 106 / 0 · `e2e_language_default_switch` 51 / 0 · `e2e_arabic_notices` 45 / 0 · `e2e_arabic_rtl` 83 / 0 · `e2e_airgap_check` 59 / 0 · `e2e_lifecycle_notifications` 68 / 0 |
| `e2e_flyway_migration --service decision-service --version 99.8.290 --base <pre-290 populated dir>` | 26 / 0 (run at Tier A; the migration did not change after) |
| Frontend: `npm ci`, `npx tsc --noEmit -p .`, `npx vite build` | all OK |
| `ui-contract-lint --strict` on every frontend source file changed since the cut (7) | 0 violations |
| `npm run *:selftest` | case 268 · work 110 · nomenclature 14 · workbench 139 · lint 194 · screens 18 · session 66 · export 27 · i18n 394 · rtl (12 fixtures; 0 failures, 0 stale): all 0 failed |
| `frontend/e2e/arabic_rtl_ui.mjs` (stack-free / `--stack`) | 27 / 0 · 53 / 0 |
| `frontend/e2e/arabic_docs_ui.mjs` | 33 / 0 (incl. the review-fix plant) |
| `frontend/e2e/browser_smoke.mjs` | 85 / 0 |
| `frontend/e2e/ui_contract_sweep.mjs` | foundationFailed 0, pageFailed 0 |
| `frontend/e2e/rtl_ltr_parity.mjs` (stack on the capture database `/home/user/helix-data-cut`, same jars) | 3 / 0: the mirror check can fail (self-check); LTR 16 of 16 matched selectors byte-identical to the cut; RTL 16 of 16 mirror element by element. 50 unmatched selectors reported by name. |
| Static guards | `check_migration_parity` OK · `check_http_client_timeouts` OK · `check_pinned_supply_chain` OK · `airgap_check` 19 / 0 · `gen_http_client_inventory --check` up to date (no client added) · `build_sbom.py --skip-maven` regenerated (frontend SBOM 161 components incl. the 18 fonts; the AI-BOM's DocGenService prompt-site hash moves with this lane's edits, and DocIntelligenceService's was already stale at the cut) |

Not run, and why:
- **The tier-by-tier full regression** (Decision 28): one full fresh-dir regression at the end instead.
- **The 502 / 503 paths** (Decision 22): they cannot be isolated on a shared stack.
- **`rtl_ltr_parity` on the fresh stack:** the fixture's deal is on the capture database only (review #7), so there
  the suite answers NOT RUN (exit 2) by design. It was run against the capture database
  (`/home/user/helix-data-cut`) on the same jars. Its deal-presence read was corrected during verification (it read
  the wrong field and answered NOT RUN everywhere); the green run above is on the corrected suite.
- **An earlier regression attempt** (pre-review-fix jars) was lost when the session's worker restarted. The run above
  is a complete re-run from a fresh data dir.

## 5. Independent review

A Workflow ran three lenses, none of them the author: backend, frontend and test honesty. Each was followed by an
adversarial verifier told to refute every finding. Ten findings came back; every CONFIRMED and PLAUSIBLE one was acted
on or recorded.

| # | Lens | Finding | Verdict | Outcome |
|---|---|---|---|---|
| 1 | frontend | `plainBody()` put a stored clause text into `innerHTML` on a live-document element. A person's own Arabic text could run script in the app's origin (`<img onerror>`) and lost markup-like text ("< 2%"). | CONFIRMED (important) | **Fixed.** A person's text (`trustedHtml` false) is returned as stored. The template's own HTML is reduced to text in an inert `DOMParser` document. `arabic_docs_ui` plants `<img onerror>` + "< 2%" and checks the editor shows it exactly and nothing ran. |
| 2 | backend | The bilingual layout is right to left (second column `dir="rtl"`, bidi isolation, the Arabic face), but DOCUMENT_LANGUAGE accepted any governed language, including an ltr one such as `hi`. | CONFIRMED (important) | **Fixed.** The validator refuses a left-to-right language. The renderer treats a language whose direction was later edited to ltr as English only. `e2e_bilingual_documents` refuses a probe ltr language and retires it in a strict finally. |
| 3 | frontend | The DocGen editor hard-codes `dir="rtl"`. | CONFIRMED (nit) | Resolved by #2: only an rtl language can be a document language now. |
| 4 | backend | `ClauseTexts.of` keys the unscoped master list by record key, so a jurisdiction-scoped row could replace the global text by list order. | PLAUSIBLE | **Fixed** per decision 8 (clause text is global): jurisdiction-scoped DOC_CLAUSE_TEXT / DOCUMENT_LANGUAGE rows are ignored. Per-jurisdiction text remains owner question 7. |
| 5 | backend | A leg with no preference now resolves the governed default. With no `en` LANGUAGE record, that gave "'en' is not an active Language" fallbacks where week 3 sent the shipped wording silently. | CONFIRMED (nit) | **Fixed.** `legLanguage` decides the shipped language before any lookup. |
| 6 | tests | `rtl_ltr_parity` section B compared tuple SETS (`some`), so a selector could pass without mirroring. | CONFIRMED (important) | **Fixed.** Elements are paired one-to-one in document order, with an equal-count check, plus a self-check that the comparison can fail on an asymmetric reading. |
| 7 | tests | The parity fixture pins the cut database's deal, so on another stack the LTR comparison fails for the data, not the CSS. | CONFIRMED (important) | **Fixed.** The suite answers NOT RUN (exit 2) when the deal is absent and says how to re-capture. It is a browser proof against the capture database, not a `run_regression` suite. |
| 8 | tests | Only 16 of the fixture's 66 converted selectors match on the 40 screens, and no `hub-*.css` one. | PLAUSIBLE (nit) | Recorded: the 50 unmatched are REPORTED by name on every run (Decision 23). The conversion is mechanical and the strict check covers every sheet, but those 50 have no computed-style proof. |
| 9 | tests | `e2e_arabic_notices` leaves its probe template `LIFECYCLE_DECLINED_APPLICANT_ZY` ACTIVE. | PLAUSIBLE (nit) | Recorded. The master engine has no retirement for EMAIL_TEMPLATE, and a template is used only while its language is active; its language `zy` is retired in the strict finally. |
| 10 | tests | `e2e_bilingual_documents` leaves the probe template `ZZ_GOLDEN_ALL_CLAUSES` ACTIVE, and it names all 32 clauses, so on that stack the shipped `en:` clause texts cannot be retired. | CONFIRMED (nit) | Recorded (Decision 18). The master engine has no DOC_TEMPLATE_MASTER retirement, and the golden needs the template. A test-only stack is affected; a bank deployment never runs the suite. Follow-up: a template retirement in the master engine. |

The affected suites were re-run after the fixes (see §4).

## 6. Decisions taken (no human available; the most conservative option, recorded)

The brief's 15:
1. Bilingual (English beside Arabic) is the only non-English layout; Arabic-only is cut.
2. Bilingual documents are OFF as shipped, opted in per template (`DOCUMENT_LANGUAGE/ar` seeded `active: false`).
3. A document's second language comes only from the counterparty preference, else the default; no per-request choice.
4. Missing Arabic gives an English-only document, stated (`language_note`, audit): never mixed, never held.
5. The English column is the text of record, and the Arabic footer says so (illustrative wording).
6. Data values are never translated. Digits Western, dates Gregorian, badges and status chips English.
7. All seeded Arabic is illustrative, and no Arabic TNC text is seeded.
8. Clause text is global (jurisdiction null); a jurisdiction-scoped row is ignored (review fix).
9. Bilingual Word / Excel / CSV are refused (409), never degraded.
10. The print face is copied into the jar at build time from the one vendored file, and checked by sha256 at load.
11. The shipped language is the code constant `en`; the shipped default stays `en`; BH-CBB is unchanged.
12. The switch is ACCESS_ADMIN / COMPLIANCE, maker ≠ checker; coverage is shown, never a gate; a stale switch is refused.
13. New screen texts go only in new namespaces.
14. An applicant event added later falls back to English until its `_AR` template is seeded.
15. Customer-facing Arabic stays maker-checker only, with no extra Compliance approver.

Taken in the build:
16. DocGen reads its masters through the strict `UpstreamClient.mastersStrict`, not `NoticeMasterReader`, which makes
    no HTTP call while a transaction is open.
17. A document's second-language labels and title travel in the document's variables (`documentTexts`), so the print
    page and a re-render need no master read.
18. The probe template `ZZ_GOLDEN_ALL_CLAUSES` and the probe TNC `ZZ_TNC_BILINGUAL` are left ACTIVE by
    `e2e_bilingual_documents` (no template retirement exists; the golden needs them). Review #10. The integration fixes
    add a third, `ZZ_NO_CLAUSES` (a template naming no clauses, authored once, absent-only); it names the default list,
    which `ZZ_GOLDEN_ALL_CLAUSES` already names, so it blocks no retirement that was possible before.
19. Clause edits: `EditClauseRequest` gains `title` (the second-language title can be corrected). An explicit
    `language: "en"` is 400 (omit it to edit the English), and a schedule is English only.
20. A missing Arabic text in a CUSTOM clause renders an empty numbered section in the Arabic column, and the document
    cannot be confirmed until the text is supplied.
21. TNC_MASTER `texts` are validated only when present (no existing TNC record changes meaning).
22. The 502 `DOCUMENT_LANGUAGE_UNREADABLE` / 503 `PRINT_FONT_UNAVAILABLE` paths and the notices' 502 / 503 paths are not
    asserted live. Config serves the template and the preference alike, so they cannot be isolated on the shared stack.
23. Parity matched 16 of the 66 converted selectors on its 40 screens. The rest are reported by name. `text-align` /
    `float` are compared by the side they resolve to, so `left` → `start` reads as identical.
24. The reject comment of a switch needs at least 10 characters (the reason rule).
25. The "default cannot be retired" refusal is checked before "the shipped language can never be retired", so the
    week-3 message is unchanged for `en`.
26. COMPLIANCE holds `LANGUAGE_DEFAULT_SWITCH`, but the seeded COMPLIANCE persona (`compliance.officer`) cannot open
    Master Data. It acts through the API, and the UI suite uses `config.admin` + `compliance.officer` accordingly
    (open question 9).
27. `NoticeMasterReader` caches masters for 10 s, so a suite waits 11 s after authoring.
28. A tier-by-tier full regression was deferred to one full regression on a fresh data dir at the end (time). Each tier
    ran its own suites plus the neighbouring ones (`e2e_lifecycle_notifications`, `e2e_arabic_rtl`) before commit.
29. Texts holding a live count ("Accepted (0)"), bare symbols and the empty string are left out of the catalogue. A
    whole-text lookup cannot translate a count.
30. Bilingual documents are right to left only: an ltr language is refused as a document language (review #2).
31. `MasterSeeder` carries a stale comment naming the old Java clause bodies. It is a hot file, so it was not edited
    (noted for the integrator).

## 7. What was cut, and what must follow (Tier E, written follow-ups)

- **FACILITY_AGREEMENT in Arabic** (its 15 clause keys) **and the six keys no shipped template names.** Add
  `ar:<clauseKey>` to `doc-clause-text-ar.json` (a NEW record only: `seedIfAbsent`), then list FACILITY_AGREEMENT on
  `DOCUMENT_LANGUAGE/ar`. Acceptance: the validator accepts `active: true` only once all 15 exist;
  `e2e_bilingual_documents` §4 generates a bilingual facility agreement with 15 paired clauses.
- **Bilingual RTF / Word and Excel.** `OfficeRenderer` would need a right-to-left writer (RTF `\rtlpar`, a SpreadsheetML
  `rightToLeft` sheet). Acceptance: the 409 `BILINGUAL_FORMAT_NOT_SUPPORTED` is lifted per format, and the English
  output stays byte-identical (`e2e_doc_office`).
- **An Arabic-only layout.** A DOCUMENT_LANGUAGE `layout: BILINGUAL | ONLY` key. Acceptance: ONLY renders one rtl
  column, and the English text of record is kept on the document's variables.
- **A TERM_SHEET template** (none exists today): a DOC_TEMPLATE_MASTER plus its `en:` clause texts.
- **The Arabic face inside the `DocumentFrame` preview** (`ui.tsx` `frameDoc`, a hot file): a `?inline` data-URI face
  only for a document carrying `lang="ar"`. Acceptance: `document.fonts.check` inside the frame.
- **Arabic TNC_MASTER texts** for the seeded library.
- **A DOC_TEMPLATE_MASTER / EMAIL_TEMPLATE retirement** in the master engine (review #9 / #10).
- **Selector coverage for parity:** screens that render the 50 unmatched selectors (the hub stages, the copilot dock,
  the comparison and CAD screens) with fixture data, then re-capture at a cut.

## 8. Open questions for the owner

Inherited week-3 questions, and how lane c treats each:
1. English fallback versus hold: kept. Notices fall back as shipped; documents fall back to English only, stated.
2. Digits and calendar: Western digits and Gregorian dates, in documents too.
3. Badges: English.
4. Bilingual or Arabic-only: bilingual is built and OFF as shipped; Arabic-only is cut (Tier E).
5. Default `en`, or Arabic for Bahrain: the switch is built. The shipped default stays `en`, and no pack changes it.
6. A Compliance second approver: not added. The question now extends to clause text (new question 6).
7. An Arabic legal-name field: not built. The legal name is verbatim in both columns.
8. LANGUAGE versus TRANSLATION_LANGUAGE: kept separate. `DOCUMENT_LANGUAGE` is keyed BY a LANGUAGE code.

New (answer-changing only):
1. Turn bilingual sanction letters ON as shipped for counterparties who prefer Arabic?
2. Should the CAD officer choose each document's language, beside or instead of the counterparty preference?
3. Should a switch to a non-shipped default be refused while its coverage is incomplete?
4. Which text prevails in a bilingual document: English (as built), Arabic, or the governing-law language?
5. Is bilingual Word output needed? It needs a right-to-left-aware writer.
6. Must customer-facing Arabic clause text be checked by LEGAL or COMPLIANCE, beyond maker-checker?
7. Per-jurisdiction clause text (Bahrain versus India wording), or one global text with placeholders?
8. Are ACCESS_ADMIN and COMPLIANCE the right holders of the default-language switch?
9. Should the COMPLIANCE persona see Master Data › LANGUAGE (it holds the switch but has no screen for it today)?
10. Is a left-to-right second language (e.g. Hindi) wanted in documents? Today it is refused (Decision 30).

## 9. Proposed CLAUDE.md text (for the integrator; CLAUDE.md was not edited)

Append to the **Screen language is governed data** bullet:

```
  - **Shipped vs default (week 4).** The SHIPPED language is `en`, the code's own text (helix-common
    `ShippedLanguage`, frontend `SHIPPED_LANGUAGE`): never translated, never retired, and the shipped UI byte for byte
    whatever the default is. Every language rule (catalogue lookup, bidi, `dir-glyph`, the export variants, the
    validators' "not the shipped language") tests the SHIPPED language, never `isDefault`. The DEFAULT is the LANGUAGE
    record marked default and moves ONLY through `POST /config/api/languages/default-switch` (request → a DIFFERENT
    holder of `LANGUAGE_DEFAULT_SWITCH` (ACCESS_ADMIN, COMPLIANCE) approves; no X-Actor 400, a non-person 403; one
    PENDING switch; STALE / PENDING_RECORDS 409), which rewrites both LANGUAGE records in one transaction under
    `master-records`/`all`. A single-record default change is refused. With `en` as the default the UI is the shipped UI
    byte for byte. A notice leg / document with no preference is decided against the governed default
    (`NoticeMasterReader.defaultLanguageCode()`, throws when unreadable); a leg that cannot be built in it falls back
    to the SHIPPED English `<EVENT>_APPLICANT`, and the row (`; language: en`) and `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK`
    ("told in the shipped language (en)") name the language actually sent. A seeder validates only a record it is about
    to insert. `e2e_language_default_switch`.
  - **Customer documents are governed text.** Clause text is `DOC_CLAUSE_TEXT` `<lang>:<clauseKey>`, global: a record
    of it or of `DOCUMENT_LANGUAGE` with a jurisdiction is 400 (submit and approval). The `en:` records are the
    pre-week-4 Java output byte for byte (`scripts/fixtures/docgen_golden_en.json`); a template naming no clauses renders
    helix-common `DocTemplateClauses.DEFAULT`, which the retirement guard counts too. A non-shipped
    `approved_facilities` states `labels`. A template is bilingual only while an ACTIVE `DOCUMENT_LANGUAGE/<lang>`
    (right-to-left languages only; shipped `ar` inactive) lists it; then the counterparty's preference, else the
    default. Missing text = English only with `languageNote`; an unreadable master 502 `DOCUMENT_LANGUAGE_UNREADABLE`.
    English edits mark the counterpart stale; confirm 409 `BILINGUAL_TEXT_INCOMPLETE`; Word / Excel 409
    `BILINGUAL_FORMAT_NOT_SUPPORTED`. The print page embeds its face as `data:` (CSP `font-src data:`). A person's clause
    text is never parsed as HTML in the app. `e2e_bilingual_documents`, `frontend/e2e/arabic_docs_ui.mjs`.
  - **Every sheet is strict.** `rtl-css-check.mjs` walks every `*.css` under `frontend/src` and checks each as strict
    whatever the baseline lists; a baseline entry fails the check, naming the sheet. A deliberate physical side carries
    `rtl-ok` beside a `[dir="rtl"]` mirror. `frontend/e2e/rtl_ltr_parity.mjs` proves ltr unchanged since the cut
    (re-capture with `--capture` at a cut).
  - **Catalogue.** New screens get a NEW `ar:<namespace>` (never extend a shipped one), pinned as a group in
    `i18n-pinned-labels.json`; only texts that reach `term()`, none held twice. A text written outside a label point
    stays English; `node frontend/scripts/i18n-unreached-texts.mjs` lists them per screen and component.
```

And to the air-gapped bullet: "Each bundled font is a CycloneDX `file` component in `sbom/helix-frontend.cdx.json`
(`build_sbom.py`); regenerate when a font changes."

## 10. Integration review fixes

The week-4 integration review confirmed twelve findings against this lane, and all twelve are fixed on `w4fx-c`.
Nothing that is sent or rendered changes for English: the default clause list has the same content, the shipped UI is
untouched, and the golden comparison in `e2e_bilingual_documents` §1 still applies. Live suites were not run here
(the stack was not started); the integrator runs them.

| Finding | Fix | Can its test fail? |
|---|---|---|
| c-governance-1 — after a switch, a fallback leg's trail said "told in the default language" when it was sent in English | `LifecycleNoticeService`: a fallback leg's row ends `; language fallback: <why>; language: en`, and `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK` reads "<EVENT> notice for <ref>: the applicant was told in the shipped language (en) — <why>". What is sent is unchanged. The javadocs (`LegLanguage`, `legLanguage`, `NoticeMasterReader`, `LanguageSeeder`) and ARABIC-RTL §3 are reworded. | Yes. `e2e_language_default_switch` §6 runs under default ar. It records a DECLINE with no reason code and asserts one mail through `LIFECYCLE_DECLINED_APPLICANT` (not Arabic), a row ending exactly with that suffix, and exactly one stamp whose summary equals that sentence. On the pre-fix code the suffix is absent and the summary says "default language", so both comparisons fail. `e2e_arabic_notices` 3b checks the same wording. |
| c-correctness-2 — a jurisdiction-scoped clause text passed the coverage check but was never rendered | `LanguageMasterValidator.requireGlobal`: a DOC_CLAUSE_TEXT / DOCUMENT_LANGUAGE record with a non-blank jurisdiction is 400, as a sentence naming the record. It is called from `MasterDataService.submit` (which bulk goes through) and from `approve`. The coverage loop counts only jurisdiction-free rows. `MasterController.gate()` is not edited (lanes a and b co-edit it). | Yes. `e2e_bilingual_documents` §2 submits each type with jurisdiction `IN-RBI` and needs a 400 naming the record with "no jurisdiction". Before the fix both submits were 200. The approval-side call and the coverage filter cannot be reached live once submit refuses: only a draft saved before this fix could reach them. |
| c-correctness-3 — an Arabic `approved_facilities` without `labels` rendered English headers in the Arabic column | The validator requires `labels` on a `<lang>:approved_facilities` in a language other than the shipped one (not on a retirement), with a sentence naming the five headers. | Yes. §2 submits the seeded `ar:approved_facilities` without `labels` and needs 400 "labels is required". Before the fix it was accepted. |
| c-correctness-4 — after a switch, every boot logged a false "leaving it absent" error for `LANGUAGE/en` | `MasterDataService.delivered(type, key, jurisdiction)` uses `seedIfAbsent`'s own presence rule (a version ever ACTIVE or INACTIVE). Both seeders ask it first and skip a delivered record at DEBUG; a record not yet delivered is still validated before insert. | Not asserted by a suite: it needs a config-service restart while the default is ar. Listed for the integrator: restart config-service during `e2e_language_default_switch` §6 (or after a manual switch), and the log must hold no `Could not seed shipped master LANGUAGE/` line. |
| c-governance-3 — the en-retirement guard ignored the clause list DocGen renders for a template that names none | helix-common `DocTemplateClauses.DEFAULT` (`definitions, facility, interest, covenants, events_of_default`). `DocGenService` falls back to it, with the same content as before. `LanguageMasterValidator.templateClauses` uses it when a payload has no `clauses`. | Yes. §2 authors the clause-less `ZZ_NO_CLAUSES` (Decision 18), asserts that it renders exactly the default list, and asserts that retiring `en:facility` is 400 naming `ZZ_NO_CLAUSES`. Before the fix the refusal named only FACILITY_AGREEMENT and ZZ_GOLDEN_ALL_CLAUSES, so the needle check fails. |
| c-conformance-1 — any sheet could be made lenient again by adding baseline entries for it | `rtl-css-check.mjs`: every sheet is strict, and the check fails, naming the sheet, while the baseline lists any entry. The baselined branch is gone. The selftest asserts that a baselined sheet still fails, a baseline entry fails naming the sheet, a non-list fails, and an empty baseline passes. | Yes, run here. The selftest gives 13 passed and the check 0 failures, exit 0. Planting a `studio.css` baseline entry and a `margin-left` rule gives 2 failures and exit 1. Making `baselineFailures` skip every entry gives 2 selftest failures. Both files were restored. |
| c-conformance-2 — the binding docs still said "non-default" where the code tests "shipped" | Reworded in shipped terms: UI-CONTRACT §10A (preamble, 10A.2, 10A.3, 10A.6, 10A.8); ARABIC-RTL.md (intro, §1 table, seeding, §2, §3); the `LanguageMasterValidator` javadoc; §9 above. | Documentation. Left for their owners, outside this lane's files: the UI_TRANSLATION form hint "an active, non-default Language code" in `config-forms.tsx` (changing it would change a shipped screen's text), the `DecisioningMasterValidator.customerTextLanguages` javadoc, and the `ReasonCodes.customerTextsProblems` javadoc. |
| c-conformance-3 — the handoff did not list the texts that reach no label point (brief O8) | §11, generated from the syntax tree by the new `frontend/scripts/i18n-unreached-texts.mjs`. Its header states the rules. | It is a report, not a gate. Spot check: the Stat labels and DataTable headers on My Workspace (label points) are absent from it, and DocGen's "Languages:" and the switch panel's Notice texts (the finding's examples) are present. |
| c-testhonesty-1 — nothing would fail if `i18n.ts` went back to `!isDefault` | The catalogue and `isRtl()` decisions are now the pure `catalogueFor` / `isRtlLanguage` in `i18n-rules.ts`, covered by 8 i18n-selftest checks with a default-but-not-shipped ar. `arabic_docs_ui` also asserts that the no-preference user's shell shows the ar catalogue's "My Workspace" and a `.crumb-sep.dir-glyph`. | Yes. Rewriting both helpers as `!lang.isDefault` gives 2 selftest failures (402 passed, 0 failed once restored). The browser checks need the stack. Under the old rule there is no catalogue (English text) and no `dir-glyph`, so both checks would fail. |
| c-testhonesty-2 — the Arabic facilities table and conditions list were never asserted | §4 checks, on each body inside an Arabic column: the ar labels as `<th>` in column order (no English header); each facility's reference and type in `<bdi>` and its amount (`%,.0f`, half up) in `<bdi dir="ltr">`; each of the decision's conditions (now the `DECISION_CONDITIONS` constant) as `<li><bdi>…</bdi></li>`. | Yes, run offline here: 15 of 15 on hand-built bodies. A correct body gives no fault, and each of the following gives at least one: English headers, a swapped header order, reference / type outside `<bdi>`, the amount outside `<bdi dir="ltr">`, no isolation at all, an empty body, no facilities, the list without `<bdi>`, a missing or translated condition, an unescaped condition. |
| c-testhonesty-3 — a fixture failure left DOCUMENT_LANGUAGE/ar ACTIVE | `ui_fixture` restores on any failure after it switches the language on, then re-raises (a letter that is not bilingual now aborts). `arabic_docs_ui` calls the fixture inside the try whose finally restores; a document-half failure is a failed check, and the switch half still runs. | Yes, run offline here against a stubbed harness. In both failure cases (letter not bilingual; the validity edit fails) the new `ui_fixture` raises and leaves the language inactive. The pre-fix `ui_fixture` left it ACTIVE in both (and did not raise in the first). |
| c-testhonesty-4 — approve / reject had no missing-X-Actor or non-person case | `e2e_language_default_switch` §4: approve and reject with no X-Actor are 400 naming X-Actor; by `system.engine` 403 "not a person". The switch is then still PENDING and `en` still the default. | Yes. Each is an exact status plus a needle from `AccessAdminAuthority.requirePerson`. A defaulted header, or a name-only gate that let a system principal through, would answer otherwise and fail. |

Commits: `8da14925` (the notice fallback names en) · `8f5d813c` (global clause text, `labels`, one default clause
list) · `bb3c780b` (seeders) · `e4c158ae` (strict sheets) · `fdbce380` (the switched-default catalogue and direction)
· `913afbf1` (the Arabic table and list; fixtures restore), then the docs commit (this section, §11, UI-CONTRACT §10A,
ARABIC-RTL).

§4 describes the lane before these fixes. The checks run here on the fixed code are static only:
- the `clean package` build;
- `tsc --noEmit`, and `ui-contract-lint --strict` on the changed sources;
- the npm selftests: i18n 402, rtl 13 (check: 0 failures), nomenclature 14, workbench 139, case 268, screens 18 and
  lint 194, all with 0 failed;
- `check_migration_parity`, `gen_http_client_inventory --check` and `airgap_check` (19 / 0);
- `py_compile` / `node --check` on every changed suite.

No migration was needed.

Integrator's live list for these fixes:
- the suites: `e2e_language_default_switch`, `e2e_bilingual_documents`, `e2e_arabic_notices`, `e2e_arabic_rtl`, `e2e_lifecycle_notifications`, `e2e_docgen_versioning`, `e2e_config_dimensions`;
- the browser suites: `frontend/e2e/arabic_docs_ui.mjs` and `arabic_rtl_ui.mjs --stack`;
- the config-service restart check above.

`sbom/helix-ai-bom.json` names `DocGenService.java` by file hash, and that file changed (its prompt did not), so
regenerate `sbom/` once the lanes are merged.

## 11. Texts that reach no label point (brief O8)

Each visible English text on the week-4 namespaces' screens that reaches no `term()` label point stays English under
`ar`, even where a namespace holds the same text for another position. The list below is generated from the source
by `node frontend/scripts/i18n-unreached-texts.mjs`. The rules are in its header:
- label points (excluded): Stat `label`, Field `label` / `hint`, EntityPicker, Fold, PageHeader `title`, Tabs labels,
  KeyValue keys, DataTable headers, confirm-dialog field labels, and literals passed to `term()` / `termNode()`;
- listed: JSX text, visible props of other components, literals in JSX expressions, and KeyValue values;
- not traced: text built outside JSX, such as helper return values (`case-next-action.ts` `describeStep`, for
  example).

`${…}` marks an interpolated value. Each component's texts appear in source order.

**`ar:workspace` — My Workspace** (`frontend/src/pages/RoleDashboard.tsx`)

- `countOf`: `Loading` · `Couldn't load — ${…}`
- `RoleDashboard`: `Jump to the query threads` · `Jump to the decision queue` · `Jump to the approval queues` · `Jump to the CAD inbox` · `Jump to my counterparties` · `Jump to the analysis queue` · `Jump to the early-warning watchlist` · `Jump to the master approval queue` · `Cases I am working` · `Deals among my open queue items, then live deals of counterparties I own as RM (at most 12). The stage is from the deal's recorded status; the case's own status is computed in its case frame.` · `your open items` · `The deal list` · `counterparty names and stages are not shown` · `Returned for rework` · `Open items a send-back reopened to me (rework cycle 1 or more). The returned row itself is closed; this is the fresh item it opened.` · `your returned items` · `My queries / RFIs` · `Open collaboration threads addressed to me. Open one to read the thread.` · `your query threads` · `A query thread carries no proposal-section key (plan §13)` · `Linked to the proposal section: NOT STATED` · `My collections cases` · `Open collections cases assigned to me. A case opens the deal's collections section.` · `your collections cases` · `Collections book on Portfolio Dashboard →` · `My counterparties` · `Counterparties where I am the relationship manager of record.` · `your counterparties` · `View all counterparties →` · `My book opportunities` · `Obligors I own as RM of record, scored on the governed OPPORTUNITY_SCORING policy, highest first. Advisory: nothing is sent to anyone; I decide.` · `your book opportunities` · `Explain every score →` · `In-principle notes` · `Sponsorship notes that precede a full application.` · `in-principle notes` · `View all IP notes →` · `Deals awaiting my decision` · `Deals routed for a credit decision and not yet decided. Review and decide on the Decision Cockpit.` · `the decision queue` · `View all deals →` · `Notings awaiting my approval` · `Submitted notings routed to an authority I hold. Notings I raised are not listed (SoD).` · `notings awaiting approval` · `View all notings →` · `Pricing exceptions awaiting me` · `Concessions at L1 or L2 within my authority. Ones I proposed or approved at L1 are not listed (SoD).` · `pricing exceptions` · `CAD cases` · `Credit-administration checklists in flight (limit not yet released).` · `View all on CAD →` · `CAD inbox` · `Documentation checklists, deviations and waivers (limit not yet released).` · `the CAD inbox` · `Perfection cases` · `Security / MOE perfection open or in progress.` · `perfection cases` · `View all on Security Perfection (MOE) →` · `MER inbox` · `Deferred documents and renewals I own.` · `your MER items` · `View all on Deferrals & Conditions (MER) →` · `Early-warning watchlist` · `EWS signals ranked by score. A named human dispositions each one; nothing is reclassified automatically.` · `the watchlist` · `Rationale text` · `Watchlist on Portfolio Dashboard →` · `Master approvals pending` · `Maker-checker queue across the master-data engine. Each row opens its owning screen.` · `pending master approvals` · `View all on Master Data →` · `Inbound mail to triage` · `Mail received on the monitored mailbox, awaiting a named human to accept or reject it on the deal's documents.` · `inbound mail` · `Write-offs awaiting my authority` · `Proposed write-offs whose required authority I meet. Proposals I raised are not listed (SoD).` · `write-off proposals` · `Rating reviews due` · `Ratings due, overdue or escalated for review under the rating-validity policy.` · `rating reviews` · `All rating reviews on Exceptions →` · `Open re-rate flags` · `Deals whose rating or spread basis went stale after a counterparty change.` · `re-rate flags` · `A demo identity holding many operational roles so a walkthrough needs no login switching. Its lanes are the union of the roles it holds; segregation of duties still applies on every write.` · `Portfolio Dashboard →` · `Ask Credit Intel` · `No workspace lane for your roles` · `Your identity carries no roles, so My Workspace has no lane queues. Your tasks and queries are below; other screens open from the navigation.` · `None of the roles you hold (${…}) maps to a My Workspace lane. Your tasks and queries are below; other screens open from the navigation.` · `What needs my attention?` · `Open work items across me and my direct reports (USER_HIERARCHY), each placed in its case stage with its next action.` · `Case-management work items assigned to me, each placed in its case stage with its next action.` · `Filtering the queue` · `Showing ${…} items only — click to show every stage` · `Show only ${…} items in What needs my attention?` · `your tasks` · `View all in Queues & Delegation →` · `Showing` · `items only.` · `Show every stage` · `counterparty names and deal statuses are not shown on the rows` · `Nothing needs your action` · `Nothing is waiting on others` · `Nothing is blocked` · `No open items` · `The other tabs hold the rest of your open items.` · `In ${…}; other stages are filtered out.` · `of` · `calendar days · checked in browser; business-day SLA not stated` · `Age is in calendar days, checked in this browser; the business-day SLA and the escalation owner are not stated by the server.` · `Open items the server flags slaBreached` · `Open items whose dueAt is before now, checked in this browser — not a server SLA status` · `Items whose next step the record states is held (e.g. a waiver awaiting its decision)` · `A WorkItem carries no escalation owner; none is invented (backend follow-up, plan §13)` · `The queue and the records it mirrors disagree` · `shows` · `row` · `for you; “` · `” lists` · `The queue mirror is best-effort and assigns each item to one member of its pool, so each card reads its own records — nothing is reconciled here.` · `Deals pipeline` · `Deals in origination, before a decision.` · `the deals pipeline` · `Deals to analyse` · `Deals in spreading, rating, capital or pricing.` · `the analysis queue`
- `QueueCard`: `Showing` · `of`
- `who`: `unassigned`
- `TaskSubject`: `Subject` · `Open this stage on Workflow Tracker` · `Open the deal on the Deal Workspace`
- `CaseCell`: `Subject` · `This item names no deal` · `Open the deal` · `Not on the deal list` · `Counterparty not stated`
- `NextStepHero`: `Your next step` · `My Workspace lists the work routed to you as soon as your queue is read.` · `Work routed to you appears here first. Your pipeline and your counterparties are one click away.` · `more` · `items need` · `item needs` · `your action.` · `${…} — on ${…}` · `Open` · `the screen` · `Open ${…} →` · `Open the pipeline →` · `See all` · `in What needs my attention?`
- `NextActionCell`: `${…} — on ${…}`
- `BlockedByCell`: `Nothing on the item or its record states a block`
- `DueCell`: `no due date`
- `WorkItemCell`: `Open this task on Queues & Delegation`
- `queueCols`: `Unclaimed ·` · `queue not stated`
- `returnCols`: `No reason recorded`
- `(module)`: `Open the deal` · `Counterparty not stated` · `Not stated` · `No stage is stated for this deal's recorded status` · `Full case file →` · `Open the collections section of the Deal Workspace` · `Decide on the Deal Workspace collections section` · `Decide on Pricing Lab` · `Open this case on CAD` · `Open this case on Security Perfection (MOE)` · `Open this item on Deferrals & Conditions (MER)` · `Disposition →` · `Disposition on the Deal Workspace monitor section` · `Customer-360` · `${…} · Triage →` · `Triage on the Deal Workspace documents section` · `No deal matched — pick the deal on the Deal Workspace` · `Unmatched — pick a deal →` · `Review the rating on Risk Lab` · `Re-rate on Risk Lab`
- `OpenAtStage`: `Open the case at ${…}` · `Open case →`
- `EnginePanel`: `Workflow-engine stage items (${…}): tracker rows close when their stage closes` · `The deal list could not be read, so STALE is not judged.` · `These rows are the engine's own stage-entry items. Their stage does not follow the deal, so they never place a case, set an owner or count toward the tabs above; open one on Workflow Tracker to see the engine view.` · `Counterparty not stated` · `Not stated`
- `queryCols`: `Query` · `Not a deal` · `Open thread`
- `dealCols`: `Decision Cockpit →` · `Risk Lab →`
- `MasterLink`: `Review on the owning screen` · `Review →`
- `QueryThreadModal`: `Query ${…}` · `Read-only thread` · `Close` · `Record` · `not found.` · `the query thread` · `No messages on this thread.`
- *badges, chips and provenance lanes (untranslated by design, owner question 3)*: `RoleDashboard` `NAMED HUMAN DECIDES` · `SCORE · GOVERNED POLICY` · `DoA-ROUTED` · `MAKER-CHECKER` · `SECOND HUMAN CONFIRMS` · `SoD · VERIFIER ≠ SUBMITTER` · `SEVERITY · SCORE` · `HUMAN CONFIRMS` · `SoD · APPROVER ≠ PROPOSER` · `DUE DATE · POLICY` · `DEMO SUPER-USER` · `No workspace lane` · `roles`; `StageChip` `No case stage is stated for this item`; `CaseCell` `The case stage this item's act belongs to`; `BlockedByCell` `Server code ${…}`; `DueCell` `SLA BREACHED` · `The server's SLA flag (slaBreached)` · `PAST DUE · CHECKED IN BROWSER` · `dueAt is before now in this browser's clock; the server has not flagged an SLA breach` · `Past the governed share of this task's SLA hours (SLA notice policy); the SLA sweep notifies the assignee`; `WorkItemCell` `RETURNED · CYCLE ${…}` · `Returned for rework by a send-back`; `(module)` `From the deal's recorded status${…}; the case's own status is computed in its case frame` · `RECEIVED · AWAITING REVIEW`; `EnginePanel` `${…} STALE` · `Engine items whose stage sorts before the deal's recorded status` · `ENGINE_STAGE_TO_CASE (the seeded WORKFLOW_DEFINITION's stage keys)` · `From the deal's recorded status`; `queryCols` `From the deal's recorded status (${…})` · `The deal's recorded status is not on the deal list`; `MailSource` `MAILBOX MODE NOT STATED` · `INBOUND MAIL`; `QueryThreadModal` `INBOUND`
- *accessible names (aria-label), not shown on screen*: `NextStepHero` `Your next step`

**`ar:workspace` — Deal Workspace** (`frontend/src/pages/DealWorkspace.tsx`)

- `DealWorkspace`: `Pipeline` · `deal ${…}` · `Open the pipeline`
- `WithdrawDeal`: `If ${…} is unavailable or has left, an RM head reassigns the counterparty on Counterparties` · `This records the deal as WITHDRAWN under your name. It is terminal: a withdrawn borrower returns as a new application.` · `Withdraw deal…`
- `WorkspaceBody`: `Section “` · `” not found on the Deal Workspace.` · `Ask Credit Intel about this deal` · `Scoped to your role, grounded in this deal's data, non-binding.`
- `FigureLine`: `Not stated` · `Per currency:` · `in the deal currency`
- `CaseHeaderCard`: `Loading…` · `Case header` · `Exposure, rating and who holds the deal now — each quoted from the service that owns it, with its basis.` · `Exposure` · `Proposed` · `Existing` · `Incremental` · `Not stated` · `Rating` · `Risk rating` · `the grade of record is not shown` · `Proposed (pending approval)` · `Grade of record` · `PD` · `Not rated yet` · `Confirmed by` · `Pinned to` · `Approved at sanction` · `Not sanctioned (not routed yet)` · `Not stated here: the latest decision #${…} is ${…} while the deal reads ${…} — origination's lifecycle verdict states whether an earlier sanction of record stands` · `Not sanctioned yet (the decision is pending approval)` · `Not sanctioned (decided ${…})` · `NOT STATED` · `The approving decision records no grade.` · `differs from the grade of record` · `same as the grade of record` · `The grade pinned when the decision was routed` · `; decided ${…}` · `Validity` · `Current owner · task` · `Where the owner comes from` · `The workflow tracker follows this deal's evidence; the owner is its own verdict.` · `Workflow tasks` · `the owner is unknown — the deal's queue items could not be read` · `Owner not tracked yet` · `Why no owner is shown` · `Unclaimed · queue` · `· open since ${…}` · `· due ${…}` · `From an open queue item on this deal.` · `more open queue items on this deal.` · `Not used as the owner:` · `workflow-engine stage item` · `not used: the tracker does not follow this deal's evidence, so its stage does not follow the deal.` · `Stage SLA` · `Reading the workflow tracker`
- `LifecycleCard`: `Lifecycle` · `Workflow engine` · `the engine view link opens without a stage` · `Workflow Tracker (engine view)` · `The tracker follows this deal's evidence: each stage below is closed by the domain act that evidences it.` · `The lifecycle is ${…}: no stage is current.` · `The tracker does not follow this deal's evidence${…}${…}, so its stages are not shown on the case file.` · `The tracker's stages are not shown on the case file${…}.` · `Jump to the section that clears this step` · `Next:`
- `ProposedTotalLine`: `Proposed total unavailable —` · `· per currency:` · `Proposed total` · `· converted into` · `at limit-service FX` · `not stated` · `a conversion rate is unknown` · `Proposed total basis not stated by the API`
- `FacilitiesCard`: `Facilities proposed · sublimits · interchangeability` · `Each facility may carry sublimits with optional interchangeability groups; sublimits in one group share a combined cap. The cap is enforced server-side.` · `+ New facility` · `facilities` · `Past sanction the structure changes only through a DoA-routed amendment on` · `Deal Structuring`
- `FacilityPanel`: `Edit` · `Remove` · `+ Sublimit` · `Sublimits · allocated` · `· headroom` · `Fungibility pools — utilisation may move freely within each:` · `combined cap` · `· members:`
- `FacilityModal`: `Edit facility #${…}` · `New facility` · `The amount cannot fall below what its sublimits allocate (server-enforced).` · `Cancel` · `Required: ${…}` · `Type, amount, currency and tenor are required` · `Save facility` · `Add facility` · `Select`
- `SublimitModal`: `Edit sublimit ${…}` · `New sublimit on facility #${…}` · `Currency ${…}. The facility cap is enforced server-side; an interchangeable group counts once at its shared cap.` · `Cancel` · `Code, product and amount are required` · `Save sublimit` · `Add sublimit` · `Select`
- `CollateralCard`: `pooled` · `Registry` · `Perfect` · `Edit` · `Delete` · `Collateral and security` · `Collateral items with market value, supervisory haircut and perfection. The market value moves only through the revaluation apply-gate.` · `+ New collateral` · `No collateral recorded.` · `Charge registry · holding #${…}` · `Collateral Journey`
- `CollateralModal`: `Edit collateral #${…}` · `New collateral` · `Descriptive fields only — the market value moves through the revaluation apply-gate.` · `The opening market value is the captured valuation; later movements route through the revaluation apply-gate.` · `Cancel` · `Required: ${…}` · `Type, haircut (0–1)|, market value and currency are required` · `Save collateral` · `Add collateral` · `Select` · `(pooled to deal)` · `Market value`
- `CollateralIntelBlock`: `conf` · `Confirm` · `Reject` · `Collateral intelligence` · `Type-aware extraction from a collateral document, LTV-driven revaluation alerts and the charge-Excel export. Live collateral values move only on a human apply.` · `AI Governance` · `Extracted candidates` · `No extraction yet.` · `Select` · `Pick the document kind` · `Upload & extract` · `— or paste the document text —` · `Paste the valuation report, title deed, policy… text` · `Extract from text` · `Capture revaluation` · `Pick a holding to bind it to an instrument or pull its latest quote. A pulled quote lands as a PENDING MARKET_DATA revaluation under Show revaluations.` · `Charge-Excel` · `Download CSV` · `Every collateral with registration, valuation and perfection — the pre-release file for the limit-release checklist.`
- `DocumentsCard`: `Open` · `Documents` · `Classified from the file name and content; low confidence is routed to human review.` · `Classify from content` · `Upload` · `Document Intelligence` · `No documents on this deal yet.`
- `SpreadingCard`: `Financial spreading` · `Canonical chart with figure-level provenance; derived lines computed; analyst overrides retained.` · `Load demo financials` · `Confirm spread` · `the spread` · `Financial Spreading` · `Audit trail` · `who entered the latest spread version cannot be read, so the maker pre-check on Confirm is incomplete — the server still enforces maker ≠ checker` · `A second human must confirm the spread before it feeds rating — the analyst who entered it, or overrode a cell on it, is refused. A material override re-opens this gate.` · `Benchmark flags` · `canonical spread ·` · `Line` · `Value` · `Source` · `· derived` · `· template line` · `Ratios` · `YoY` · `ADOPTER ≠ CONFIRMER`
- `RatingCard`: `Risk rating` · `Scorecard PD / LGD / EAD with per-factor contributions; overrides are notch-limited and logged.` · `Confirm the spread first` · `Re-rate` · `Rate` · `the rating` · `Confirm rating` · `Override…` · `Risk Lab` · `The rating carries no factor breakdown.`
- `explanationWithMoney`: `${…} as quoted`
- `CapitalCard`: `Capital projection (for RAROC)` · `Internal projection that drives RAROC pricing; the bank's capital engine remains the system of record. Every figure traces to inputs and the rule-pack version.` · `Rate the deal first` · `Recompute` · `Compute capital` · `Compute capital.` · `Rate the deal, then compute capital.` · `Yes` · `No` · `Capital explanation` · `the explanation is not shown` · `TEMPLATE · DETERMINISTIC` · `No trace available.` · `Per facility`
- `WhyThisRating`: `Why this rating` · `Model ${…} → grade of record ${…} · PD ${…}`
- `PricingCard`: `RAROC pricing of record` · `Risk-adjusted price from the RAROC pack; a below-hurdle price routes to a concession on Pricing Lab.` · `Compute capital first` · `Reprice` · `Compute price` · `Compute the price.` · `Compute capital first.` · `EL` · `· capital charge` · `Pricing Lab exceptions`
- `ApprovalCard`: `Approval workflow` · `DoA routing on amount × rating × deviations; the decision is a named human act — AI never approves.` · `Re-route` · `Route for approval` · `Exposure norms` · `the route refuses while limit-service cannot evaluate them` · `Couldn't load the decision` · `Deviations` · `Conditions:`
- `CovenantsBlock`: `Rate the deal first — the library suggests by grade` · `+ Add library-suggested covenants` · `No covenants yet.`
- `CommitteeNote`: `Draft committee note` · `Couldn't draft the committee note`
- `DecideForm`: `Cast your committee vote` · `Record the decision` · `Required authority:` · `· committee tier` · `— resolved from your verified roles server-side; AI cannot approve.` · `Quorum is tallied in the` · `Committee Room` · `. An outcome recorded here is your named vote.` · `vote` · `decision` · `${…} vs ${…}` · `The full decision view is on the` · `Decision Cockpit`
- `CovenantTestingCard`: `Covenant testing` · `Tests every active covenant against the latest spread ratios; observations persist to the history.` · `Add covenants first` · `Run covenant tests` · `No tests yet.` · `A covenant breached. Waivers and extensions are decided on` · `Covenants`
- `CovenantIntelBlock`: `Confirm` · `Reject` · `Covenants` · `Covenant intelligence` · `Reads covenant definitions and thresholds from CP free text, and reads compliance certificates against the deterministic recompute. Each row states what produced it; a human confirms each.` · `AI Governance` · `Extracted candidates` · `None yet.` · `Paste the covenant clauses as they appear in the CP` · `Extract covenants` · `Assessment vs deterministic recompute` · `DETERMINISTIC · ADVISORY` · `A borrower-reported status disagrees with the deterministic recompute — review it on` · `Paste the borrower's compliance certificate` · `Assess certificate`
- `CovenantScheduleSummary`: `Open` · `Covenant schedules` · `Testing schedules and their state. Waivers, extensions and their maker-checker decisions live on Covenants.` · `Covenants` · `No schedules yet — initialise them on Covenants.`
- `ProposalCard`: `Credit proposal` · `A committee memo grounded in this deal's data — every figure quoted from the engines, with section-to-source citations. A CAM format reshapes the layout, never the figures.` · `Re-generate` · `Generate proposal` · `CAM formats` · `only the standard format is offered` · `the credit proposal` · `Generated` · `by` · `Credit Proposal` · `Credit proposal ${…} v${…}` · `Citations`
- `RarocCard`: `RAROC · at origination vs actual` · `Projected at booking, actual recomputed from realised conduct; the variance feeds model-fit governance.` · `Snapshot at origination` · `Compute actual…` · `Couldn't load the RAROC history` · `Loading…` · `No snapshot at origination yet.` · `No actual observations yet.` · `The API publishes no materiality threshold, so no miss flag is shown.`
- `BookCard`: `Book, provision & monitor` · `ECL / IRAC provisioning and early-warning signals; staging and remediation are human-gated.` · `Record a decision before booking` · `Book exposure` · `Compute ECL` · `Early-warning signals` · `Run EWS scan` · `Exceptions & Reminders` · `Early-warning signal #` · `not found on this deal.` · `No early-warning signal is recorded for this deal. A scan runs only when you ask for one.`
- *badges, chips and provenance lanes (untranslated by design, owner question 3)*: `CaseHeaderCard` `QUOTED FROM RECORD` · `CONFIRMED` · `NOT CONFIRMED` · `PAST DUE` · `This queue item is past its own due date (its SLA, not the engine stage)`; `FacilitiesCard` `STRUCTURE LOCKED · AMEND VIA DEAL STRUCTURING`; `FacilityPanel` `fixed (hard cap)`; `CollateralCard` `UNCHANGED`; `CollateralModal` `UNCHANGED`; `CollateralIntelBlock` `AI-EXTRACTED` · `PARSED · DETERMINISTIC` · `SYNTHETIC` · `SYNTHETIC: not read from any document` · `COMPLETE` · `${…} MISSING` · `EXTRACTOR READS / FLAGS` · `MODEL EXTRACTS / FLAGS` · `PARSER READS / FLAGS` · `HUMAN CONFIRMS` · `capital projection untouched` · `SoD · APPLIER ≠ CAPTURER`; `DocumentsCard` `REVIEW QUEUE` · `AUTO-ROUTED` · `CLASSIFIED · RULES` · `SIMULATED CONFIDENCE` · `The classifier is a deterministic keyword matcher; its confidence is a simulated score`; `SpreadingCard` `DEMO DATA` · `CONFIRMED · FEEDS RATING / CAPITAL / PRICING` · `SoD · MAKER ≠ CHECKER` · `RATIOS · DETERMINISTIC` · `This spread holds SIMULATED sample lines` · `MATERIAL OVERRIDE` · `OVERRIDE` · `SIMULATED`; `RatingCard` `PROPOSED · PENDING APPROVAL` · `GRADE OF RECORD` · `MAKER-CHECKER`; `CapitalCard` `CAPITAL · DETERMINISTIC`; `PricingCard` `PRICING OF RECORD`; `ApprovalCard` `DoA · DETERMINISTIC`; `CommitteeNote` `TEMPLATE · DETERMINISTIC`; `DecideForm` `DoA-ROUTED`; `CovenantTestingCard` `COVENANT TESTS · DETERMINISTIC`; `CovenantIntelBlock` `AI-EXTRACTED` · `PARSED` · `TAXONOMY MISMATCH` · `AI-READ` · `EXTRACTS / READS` · `MODEL EXTRACTS / READS` · `PARSER EXTRACTS / READS` · `HUMAN CONFIRMS` · `never auto-applied to figures`; `ProposalCard` `CAM ·` · `FIGURES QUOTED · DETERMINISTIC`; `RarocCard` `RAROC · DETERMINISTIC`; `BookCard` `ECL · OF RECORD` · `SEVERITY · SCORE · DETERMINISTIC`
- *accessible names (aria-label), not shown on screen*: `WorkspaceBody` `Deal sections`; `CollateralIntelBlock` `Choose a collateral document`; `DocumentsCard` `Choose documents to upload` · `Declared document type (optional)`; `SpreadCell` `${…} value`; `ProposalCard` `CAM format`
- *components it renders from other files* (their own texts are outside this list and stay English unless they reach a label point): `PolicyField`, `CommitteeGateChip`, `RatingValidityChip`, `ReRateBanner`, `ExplainCard`, `CopilotPanel`, `CalibrationChip`, `InboundMailCard`, `ChannelReceivedCard`, `ThirdPartyReportsSummary`, `CollectionsCard`, `DecisionOutcome`, `AutoDecisionLog`, `AutoDecisionProvenance`, `EligibilityCard`, `AutoDecisionReversalCard`, `ExposureNormsTable`, `ShariaBoardCard`, `PerFacilityTable`, `ProposalCitations`, `RatioFigure`, `ChargePostureStrip`, `HoldingRegistry`, `MarketDataControls`, `PriorChargeCell`, `RegistryIdCell`, `RegistrySearchCell`, `RevaluationTable`, `GapReportCard`, `IntegrityCell`

**`ar:case` — the case frame** (`frontend/src/case-frame.tsx`)

- `CaseFrameHead`: `Case state` · `could not be read; the stages that need them read NOT STATED`
- `CaseHead`: `· requested` · `months` · `Deal ${…} not found` · `Loading the case…` · `Counterparty not stated` · `Customer-360` · `Close` · `Switch deal ▾` · `Select a deal` · `Deal status (origination)` · `Proposal` · `Group:` · `Structure` · `KYC`
- `CaseCards`: `Case facts` · `· read per endpoint (fallback)` · `Existing → proposed` · `Existing` · `Loading` · `Proposed` · `Existing and proposed exposure` · `Proposed.` · `Loading…` · `Existing.` · `Incremental.` · `Current owner · task` · `Owner` · `Stage SLA` · `Who holds this deal` · `The workflow tracker follows this deal's evidence and states the owner:` · `An open queue item on this deal names ${…}.` · `No open queue item on this deal names a person.` · `workflow-engine stage item(s) are not used: the tracker does not follow this deal's evidence.` · `Rating · validity` · `Grade` · `Grade ${…} — ${…}` · `Not rated yet` · `of record` · `proposed (pending approval)` · `Not rated` · `At sanction` · `The grade the sanction was decided on (the decision's own grade, pinned when it was routed).` · `NOT STATED` · `Validity` · `Rating and validity` · `The grade of record is shown only once confirmed; otherwise it is the proposed grade, pending approval.` · `The sanction was decided on ${…}.` · `PD`
- `NextActionStrip`: `This case` · `Next on this case` · `· BLOCKED` · `Next action` · `This records` · `Then:` · `Blocked:` · `Owner rule:` · `The next action is the rules' reading of the records; the server stays the gate.` · `more open` · `: waiting on` · `You are on the screen for this action` · `Open` · `View on` · `Go to`
- `StageTabs`: `More (`
- `CaseNavSection`: `Case` · `No case is open` · `No case open` · `Recent` · `Open ${…} at its current stage` · `Find a deal in the pipeline` · `Pick a deal` · `Close this case`
- `StageSummaryPlaceholder`: `${…} — where it stands` · `Derived from:` · `the records named above`
- *accessible names (aria-label), not shown on screen*: `CaseWideLinks` `Case-wide screens`; `CaseHead` `Switch deal`; `StageBar` `Case stages`; `NextActionStrip` `Next action`; `StageTabs` `${…} screens`; `CaseNavSection` `Case` · `Close the case ${…}`
- *components it renders from other files* (their own texts are outside this list and stay English unless they reach a label point): `CaseTabsContext`

**`ar:docgen` — Document Generation** (`frontend/src/pages/DocGen.tsx`)

- `ClauseSource`: `· added by ${…}`
- `DocGen`: `Record` · `not found.`
- `DocGenBody`: `Generate a document` · `Renders a DRAFT from the template; no model is called.` · `Select a template…` · `Generate draft` · `Couldn't load templates` · `Documents on this deal` · `documents`
- `DocumentWorkspace`: `Languages:` · `English only` · `Confirm-locked` · `confirmed this document; its clauses can no longer change. Next:` · `Document Execution →` · `Download PDF` · `Word (.rtf)` · `Excel` · `Confirm…` · `Withdraw (unwinds sign-off)…` · `Withdraw…` · `Related:` · `Document Execution` · `Document Versions` · `Document Compare` · `Clauses` · `Edit or remove clauses while the document is a DRAFT.` · `The document is no longer a draft — clauses are read-only.` · `No clauses in this document.` · `· edited by` · `Edit` · `Remove…` · `Editing “${…}”` · `Save clause` · `Cancel` · `Editing the ${…} text of “${…}”` · `Save` · `text` · `Document preview` · `Preview of ${…}` · `No preview` · `The server returned no rendered body for this document.`
- `AddClause`: `Add a clause` · `A standard clause from the T&C library, or a custom one you write.` · `T&C library unavailable` · `— only a custom clause can be added.` · `Custom clause` · `e.g. EVENTS_OF_DEFAULT` · `Override the clause title` · `Blank appends` · `The clause text` · `Add clause`
- *badges, chips and provenance lanes (untranslated by design, owner question 3)*: `ClauseSource` `AI · POLISHED CLAUSE` · `T&C LIBRARY` · `CUSTOM TEXT` · `TEMPLATE` · `EDITED`; `DocGenBody` `TEMPLATE RENDERS` · `HUMAN CONFIRMS` · `generation calls no model; a different person confirms and the document locks`; `DocumentWorkspace` `TEMPLATE · DETERMINISTIC` · `HUMAN CONFIRMS` · `${…} text to review` · `RENDERED FROM TEMPLATE`
- *accessible names (aria-label), not shown on screen*: `DocumentWorkspace` `Clause text` · `${…} clause text`; `AddClause` `Custom clause text`

**no namespace — Master Data › LANGUAGE (the default-language switch panel)** (`frontend/src/pages/language-default-switch.tsx`)

- `CoverageView`: `The shipped language: every screen and notice is written in it.` · `${…} texts (${…})`
- `LanguageDefaultSwitchPanel`: `Default language` · `What a person with no preference sees, and what an applicant with no language preference is written to.` · `Couldn't read the default-language switch` · `${…} (${…}) — the code's own text; it never changes` · `Switch ${…} awaits approval` · `, requested by` · `This records the approval and moves both Language records.` · `No one: the switch applies at once.` · `Approve…` · `Reject…` · `Choose a language…` · `Request the switch`
- *accessible names (aria-label), not shown on screen*: `LanguageDefaultSwitchPanel` `Reason for the switch`
