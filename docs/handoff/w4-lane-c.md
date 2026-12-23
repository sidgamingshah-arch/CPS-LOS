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
| `DOC_CLAUSE_TEXT` master | config `LanguageMasterValidator` (`docClauseText`), `DocumentLanguageSeeder` `@Order(25)`, `i18n/doc-clause-text-en.json` (32), `doc-clause-text-ar.json` (11) | Key `<lang>:<clauseKey>`. Payload `{language, clauseKey, title?, variants: [{requires, body}], labels?, illustrative, active}`. The body allows only the closed placeholder set, is at most 4000 characters, has no markup, and a non-shipped text must be in its language's script. The `en` text of a clause an active template names cannot be retired. The English is the text the Java renderer produced, byte for byte. The Arabic covers the eleven SANCTION_LETTER clauses and is illustrative. |
| `DOCUMENT_LANGUAGE` master | the same validator (`documentLanguage`); seeded `ar`, `active: false` | Key: the language code. Payload `{language, templates: {KEY: {title}}, labels (7), illustrative, active}`. Refused: the shipped language, a left-to-right language (review fix), an inactive template, a label not in the script. ACTIVE only while every clause of every listed template has an active text in that language. |
| TNC_MASTER `texts` | the same validator (`tncTexts`) | Optional `texts {<lang>: {title?, body}}`, validated only when present. No Arabic TNC text is seeded. |
| Governed rendering | decision `ClauseTexts`, `DocGenService` (`renderTemplateClause` reads the master), `PrintFonts`, `PrintService`, `DocGenDtos`, `DocGenController`, `GeneratedDocument` + `V99.8.290` | The variant whose requires are met wins. Then, in order: escape, `**bold**`, one placeholder pass. The second column puts figures in `<bdi dir="ltr">` and values in `<bdi>`. The language is decided strictly (502 `DOCUMENT_LANGUAGE_UNREADABLE`, nothing saved): an active DOCUMENT_LANGUAGE listing the template, then the counterparty's preference, else the governed default. The shipped `en`, an inactive language or an ltr one gives English only. A missing clause text gives English only with `languageNote` and `DOCUMENT_LANGUAGE_FALLBACK`. Clause surgery works per language: an English edit marks the counterpart stale, and confirm is 409 `BILINGUAL_TEXT_INCOMPLETE`. Word / Excel are 409 `BILINGUAL_FORMAT_NOT_SUPPORTED`. The print page embeds IBM Plex Sans Arabic as a `data:` URI (CSP `font-src data:` only), copied into the jar at build time from the one vendored file and checked by sha256 at load (503 `PRINT_FONT_UNAVAILABLE`). Jurisdiction-scoped rows are ignored (review fix). |
| DocGen screen | `pages/DocGen.tsx` | A languages line and the `languageNote` Notice. Each clause shows its Arabic title (`lang dir`), with an "Arabic text to review" StatusChip when stale or missing. An "Edit Arabic" panel holds a `lang="ar" dir="rtl"` editor; a person's own text is shown exactly as stored, never parsed as HTML (review fix). Word / Excel are disabled GateButtons with their reason. The confirm gate names the incomplete clauses before the click. `GovFlow lane="det"` is unchanged. |
| Shipped vs default language | helix-common `lang/ShippedLanguage`; frontend `i18n-rules.ts` `SHIPPED_LANGUAGE` / `isShipped()`, `i18n.ts` | SHIPPED = `en`, the code's own text, never translated or retired. DEFAULT = the LANGUAGE record marked default. The validators refuse a translation, applicant template or customer text in the shipped language. |
| Default-language switch | config `LanguageDefaultSwitchService` / `Controller` (`/api/languages/default-switch`), `LanguageDefaultSwitch` + `V2.290`, `MasterDataService.applyLanguageDefaultSwitch`; helix-common `ProtectedAction.LANGUAGE_DEFAULT_SWITCH` (ACCESS_ADMIN, COMPLIANCE) | Request: a person, a reason of 10–500 characters. 409 for `LANGUAGE_NOT_ACTIVE`, `LANGUAGE_ALREADY_DEFAULT`, `LANGUAGE_SWITCH_PENDING` (unique partial index) and `LANGUAGE_SWITCH_PENDING_RECORDS`. Approve: by another holder (the requester gets 403). 409 for `NOT_PENDING`, `STALE` and `PENDING_RECORDS`. Then two new ACTIVE versions are written in one transaction under `master-records`/`all`, both are validated, and `LANGUAGE_DEFAULT_SWITCH_APPLIED` is audited. Reject needs a comment of at least 10 characters. A single-record default change is still refused, and the refusal names the switch. Coverage is shown, never a gate. |
| Governed default on notices | helix-common `NoticeMasterReader.defaultLanguageCode()`, `LifecycleNoticeService` (two anchors) | A leg with no preference is decided against the governed default; an unreadable master throws, so the notice retries. The shipped language is decided before any lookup (review fix). |
| Switch panel | `pages/language-default-switch.tsx` on Masters › LANGUAGE; `api.ts` `languageDefault` | Shows the current default, coverage, the request form, and the pending switch with approve / reject GateButtons (SoD reason first). History in a DataTable. `loadI18n(true)` runs after apply. |
| Arabic servicing notices | config `LanguageSeeder` | Illustrative `_AR` templates for WITHDRAWN, DISBURSED, CLOSED and SETTLED, with the English counterparts' placeholders. |
| CSS | `styles.css`, `config-value-editor.css`, `pages/hub-{layout,post,pre}.css`; `scripts/rtl-css-check.mjs`, `rtl-css-baseline.json` | Every physical left / right declaration is logical. Two deliberate ones are marked `rtl-ok` with a `[dir="rtl"]` mirror: the `.table-scroll` shadows and the `.wb-tabs-row` fade. The check walks every `*.css` under `src`, and the baseline is empty. |
| LTR parity | `frontend/e2e/rtl_ltr_parity.mjs`, `fixtures/rtl-ltr-parity.json` (captured at the cut, before any CSS edit) | LTR: each converted selector matched on 40 screens computes as at the cut. RTL: the same page is read twice in one synchronous evaluate, and each element is the mirror of itself (lengths within 0.5 px). |
| SBOM font components | `scripts/build_sbom.py` `font_components`; `e2e_airgap_check.py` §4; `sbom/` | One CycloneDX `file` component per manifest font: SHA-256, licence by name, source, and a version only where one is stated. |
| Screen catalogue | `i18n/ui-translation-ar.json` `workspace` (131), `case` (27), `docgen` (18); `i18n-pinned-labels.json`; `i18n-selftest.mjs` | New namespaces only. Texts were harvested by recording `term()`'s input in a browser over My Workspace, the Deal Workspace and the case frame (modules and case mode), less the shell and the held texts. Document Generation's came from its label points. The selftest reads its groups from the file's keys. |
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
    `e2e_bilingual_documents` (no template retirement exists; the golden needs them). Review #10.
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
    `ShippedLanguage`, frontend `SHIPPED_LANGUAGE`): never translated, never retired. The DEFAULT is the LANGUAGE
    record marked default and moves ONLY through `POST /config/api/languages/default-switch` (request → a DIFFERENT
    holder of `LANGUAGE_DEFAULT_SWITCH` (ACCESS_ADMIN, COMPLIANCE) approves; one PENDING switch; STALE / PENDING_RECORDS
    409), which rewrites both LANGUAGE records in one transaction under `master-records`/`all`. A single-record default
    change is refused. A leg / document with no preference uses the governed default (`NoticeMasterReader
    .defaultLanguageCode()`, throws when unreadable). `e2e_language_default_switch`.
  - **Customer documents are governed text.** Clause text is `DOC_CLAUSE_TEXT` `<lang>:<clauseKey>` (global; a
    jurisdiction-scoped row is ignored); the `en:` records are the pre-week-4 Java output byte for byte
    (`scripts/fixtures/docgen_golden_en.json`). A template is bilingual only while an ACTIVE `DOCUMENT_LANGUAGE/<lang>`
    (right-to-left languages only; shipped `ar` inactive) lists it; then the counterparty's preference, else the default.
    Missing text = English only with `languageNote`; an unreadable master 502 `DOCUMENT_LANGUAGE_UNREADABLE`. English
    edits mark the counterpart stale; confirm 409 `BILINGUAL_TEXT_INCOMPLETE`; Word / Excel 409
    `BILINGUAL_FORMAT_NOT_SUPPORTED`. The print page embeds its face as `data:` (CSP `font-src data:`). A person's clause
    text is never parsed as HTML in the app. `e2e_bilingual_documents`, `frontend/e2e/arabic_docs_ui.mjs`.
  - **Every sheet is strict.** `rtl-css-check.mjs` walks every `*.css` under `frontend/src`; the baseline is empty. A
    deliberate physical side carries `rtl-ok` beside a `[dir="rtl"]` mirror. `frontend/e2e/rtl_ltr_parity.mjs` proves ltr
    unchanged since the cut (re-capture with `--capture` at a cut).
  - **Catalogue.** New screens get a NEW `ar:<namespace>` (never extend a shipped one), pinned as a group in
    `i18n-pinned-labels.json`; only texts that reach `term()`, none held twice.
```

And to the air-gapped bullet: "Each bundled font is a CycloneDX `file` component in `sbom/helix-frontend.cdx.json`
(`build_sbom.py`); regenerate when a font changes."
