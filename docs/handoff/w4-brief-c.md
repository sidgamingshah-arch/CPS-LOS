# BDB fast build, week 4, lane c: brief

Read `docs/handoff/w4-brief-common.md` first; its rules bind this lane.

**Lane c: Theme O at full depth. Customer-facing documents are rendered from governed clause text per language: the
English text moves out of Java into a master and stays byte-identical, and an opted-in template renders bilingual
(English and Arabic side by side), with the Arabic face embedded in the print page under its CSP. Also: the
default-language switch as one governed, atomic maker-checker act; the rest of the logical-CSS conversion; the
vendored fonts in the SBOM; more illustrative screen translations; Arabic applicant notices for the remaining events,
with a regression for the spaced-placeholder fix. Digits stay Western and dates Gregorian. Built in a fixed priority
order with cut lines.**
Branch `claude/bdb-w4-c-arabic-docs`. Migration block `290`–`299`: config `V2.290` and decision `V99.8.290`, each with
its PostgreSQL twin. Today's highest on both lines are config `2.230` and decision `99.8.260`; `ls` both lines first.
Handoff `docs/handoff/w4-lane-c.md`. The diff touches `helix-common/`, so always build with
`mvn -DskipTests -Dmaven.compiler.release=21 clean package`.

**Scope.** The Theme O row of `docs/RFP-ROADMAP-PLAN.md`, the week-3 lane c cuts (`w3-lane-c.md` §7) and its review
finding #1 (the "exactly one active default" check runs per record, so neither half of a switch can pass). Build on:
- **decision `DocGenService`:** `generate` / `generatePrepopulated` / `generateSanctionLetter` → `generateInternal`;
  `enrichSanctionVars`; `selectVariant` (409 `TEMPLATE_VARIANT_UNEVALUABLE`); the loop line
  `String body = renderTemplateClause(key, vars);`; `renderTemplateClause(String key, Map<String, Object> vars)` (32
  keys; default branch `"[Clause '" + h(key) + "' — populate from template]."`); the helpers `renderFacilitiesTable`,
  `renderConditions`, `renderHtml`, `fmt`, `percent`, `escape`, `h`; surgery and the lock: `addClause` (TNC_MASTER
  `text`, or custom text `llmPolishClause` may polish, capability `docgen-clause`), `removeClause`, `editClause`,
  `confirm` (DRAFT only; generator ≠ confirmer 403), `withdraw`, `CONFIRM_LOCKED_STATUS`.
- **The rest of decision-service:** `DocGenDtos` (`AddClauseRequest`, `EditClauseRequest`), `DocGenController`
  (`/api/docs`), `DecisionController` `POST /{reference}/sanction-letter`, the `GeneratedDocument` entity;
  `PrintService` `renderDocument`, `documentHtml(d, confirmed)` and `standalone(...)`, whose first head element is the
  nonce CSP `default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'nonce-…'; base-uri 'none';
  form-action 'none'`; `OfficeRenderer` (RTF / SpreadsheetML / CSV); `UpstreamClient` `masters` / `mastersStrict` /
  `counterpartyRefForApplication`.
- **config:** `MasterDataService` `submit`, `approve` (under `keyedLock.lock("master-records","all")`, re-running
  `new LanguageMasterValidator(this).validate(...)`), `reject`, `seedIfAbsent(type, key, jur, payload, auditDelivery)`
  (never rewrites a delivered record), `findActive`, `hasAny`; `LanguageMasterValidator` (already called in
  `MasterController.gate()`); `DecisioningMasterValidator` (`customerTexts`); `LanguageSeeder` `@Order(23)`
  (`i18n/ui-translation-ar.json`, three `_AR` templates); `LifecycleNotificationSeeder` `@Order(27)` (the English
  `LIFECYCLE_<EVENT>_APPLICANT` templates); `PreferenceService.defaultCode()`; `AccessAdminAuthority.requirePerson` /
  `require` (roles in-process, plus step-up).
- **helix-common:** `notify/LifecycleNoticeService` (`LegLanguage`, `legLanguage(...)`, `REASON_PLACEHOLDER`,
  `APPLICANT_VARS`, `NOTICE_LANGUAGE_FALLBACK`); `notify/NoticeMasterReader` (`applicantPreference` READ / ABSENT /
  UNREADABLE, `language(code)`, `customerReasonText`); `rbac/ProtectedAction`; `lang/LanguageDetector`.
- **frontend:** `pages/DocGen.tsx` (`GovFlow lane="det"`, the print buttons, `GateButton`), `pages/Masters.tsx`,
  `config-forms.tsx`, the `api.ts` `docs` / `printing` / `preferences` namespaces; `i18n-rules.ts` (`isDefault`,
  `htmlAttributes`, `compileCatalogue`) and `i18n.ts` (lines 77 and 98); the `studio.css` IBM Plex Sans Arabic
  `@font-face` (its `unicode-range`); `src/assets/fonts/fonts-manifest.json`; `scripts/rtl-css-check.mjs` +
  `rtl-css-baseline.json` (54 `styles.css` entries); `scripts/i18n-selftest.mjs` + `i18n-pinned-labels.json`.
- **scripts:** `build_sbom.py` `frontend_bom`; `e2e_airgap_check.py` §4; `e2e_arabic_rtl.py` (its strict probe-language
  pattern); `e2e_lifecycle_notifications.py` (its §4 / §5 event drivers); the document suites `e2e_docpdf`,
  `e2e_doc_office`, `e2e_docgen_versioning`, `e2e_doc_compare`, `e2e_doc_execution`, `e2e_config_dimensions`.

**Priority and cut lines.** Build the tiers in this order.
- Each tier ends regression-green and committed before the next starts; the handoff names the last tier reached.
- A cut item lands only as a written follow-up in the handoff (scope, anchors, acceptance assertions), never as a stub.

1. **A (must): governed clause text and the bilingual document.** Step 0, at the cut and before any code change:
   capture the English golden (see e2e) and commit it alone. Then build `DOC_CLAUSE_TEXT`, `DOCUMENT_LANGUAGE`, the
   bilingual render, clause surgery, the print font, decision `V99.8.290`, `e2e_bilingual_documents`, the DocGen panel
   and the document half of `arabic_docs_ui.mjs`.
2. **B (must): the default-language switch.** The shipped / default split, the act, config `V2.290`,
   `ProtectedAction.LANGUAGE_DEFAULT_SWITCH`, `e2e_language_default_switch`, the Masters panel and the switch half of
   `arabic_docs_ui.mjs`.
3. **C (should): notices, CSS and SBOM.**
   - The four `_AR` applicant templates and `e2e_arabic_notices` (with the spaced-placeholder cases).
   - The CSS conversion (every sheet strict, the baseline emptied) and `rtl_ltr_parity.mjs`.
   - The SBOM font components.
4. **D (should): the screen catalogue.** New illustrative `ar:` namespaces for the deal-worker core screens, pinned in
   `i18n:selftest`.
5. **E (cut first; written follow-ups only):** FACILITY_AGREEMENT in Arabic (its 15 clause keys) and the six keys no
   shipped template names; bilingual RTF / Word and Excel; an Arabic-only layout; a TERM_SHEET template (none exists
   today); the Arabic face inside the `DocumentFrame` preview (`ui.tsx` `frameDoc`: a `?inline` data-URI face, only for
   a document carrying `lang="ar"`); Arabic TNC_MASTER texts for the seeded library.

**Shared files: lane c's anchors.** Other lanes have their own anchors. Never move, reflow or re-punctuate a
neighbour's lines, and keep each hunk at least one unchanged line away from another lane's. An anchor the coordinator
moves binds.
- **`helix-common/.../rbac/ProtectedAction.java`**: one constant directly after the `TRANSLATION_VERIFY` entry (it
  starts `TRANSLATION_VERIFY("translation-verify",` and ends `"CREDIT_ADMIN", "COMPLIANCE", "LEGAL")),`), before the
  `DOCUMENT_QA` javadoc: `LANGUAGE_DEFAULT_SWITCH("language-default-switch", Set.of("ACCESS_ADMIN", "COMPLIANCE")),`,
  with a javadoc.
- **`frontend/src/api.ts`**: a `languageDefault` namespace directly after the `preferences` namespace, whose last
  member is `setLanguage: (language: string, actor: string) => call<any>("/config/api/preferences/me", "PUT",
  { language }, actor),` then `};`. It goes before `// ---- copilot ----`. The `docs` namespace is NOT edited: its
  bodies are `any`, so `language` and `customTexts` pass through.
- **`scripts/run_regression.py`**: three entries directly after `("e2e_arabic_rtl", ...)`, in this order:
  `e2e_bilingual_documents`, `e2e_language_default_switch`, `e2e_arabic_notices`. `e2e_lifecycle_rekyc` stays LAST.
- **Hot files lane c does NOT edit:** `ui.tsx`, `App.tsx`, `screens.ts`, `screen-loaders.ts`, `case-stages.ts`,
  `workbenches.ts`, `DealWorkspace.tsx` (no new screen, so the nav counts do not move); `MasterController.java` (the
  gate already calls `if (language != null) language.validate(masterType, recordKey, payload);`, and lane c extends
  the validator); `MasterSeeder.java` (its stale comment "each has a render case in
  DocGenService.renderTemplateClause" is left alone and named in the handoff); `ConfigService.java`,
  `DecisionService.java`, `FacilityAmendmentService.java`, `PromptNormaliser.PREFIXES`, `ApiClientScopes` (no
  service-only door), `airgap_check.py` (no outbound path; the print fonts are the manifest's own files) and the
  gateway `application.yml` (the routes exist).
- **Co-edited files that are not hot** (keep each edit to its anchor):
  - `pages/Masters.tsx`: two TYPES rows directly after `{ key: "TNC_MASTER", label: "T&C master", ...`
    (`DOC_CLAUSE_TEXT` "Document clause text", `DOCUMENT_LANGUAGE` "Document languages", family "Documents, CAD &
    CAM"), and the switch panel directly after `{focusNote && <Notice kind="warn">{focusNote}</Notice>}`, for type
    `LANGUAGE` only;
  - `config-forms.tsx`: two entries directly after `TNC_MASTER: {...}`;
  - `MasterDataService.java`: one package-private method directly before `public MasterRecord seedActive(`;
  - `LifecycleNoticeService.java`, two places only: the statement that spans TWO lines in the file,
    `        LegLanguage legLanguage = legs.isEmpty() || preferredLanguage == null ? LegLanguage.DEFAULT` /
    `                : legLanguage(m, n, preferredLanguage, codes);` (coordinator: quoted as it stands at the cut), and
    `if (lang.isDefault()) return LegLanguage.DEFAULT;` inside `legLanguage(...)`. Lane c is this file's only editor
    this week (lanes a, b and d only call `record(...)`; `settlementText` is already in `APPLICANT_VARS`);
  - `LanguageSeeder.java` is lane c's. No other lane adds an applicant event this week (lane a's `LIFECYCLE_SETTLED`
    already ships its English applicant template; lanes b and d add internal notices only);
  - `build_sbom.py` (`frontend_bom` only) and `e2e_airgap_check.py` (§4 only);
  - docs: `DEPLOYMENT-HA-DR.md`, one row directly after `| one language preference row per person (Theme O) |`;
    `DEPLOYMENT-AIR-GAPPED.md`, the Fonts row; `UI-CONTRACT.md`, inside `## 10A. Language and right to left` before
    `## 11. Terminology`; `docs/ARABIC-RTL.md`.
- **Generated files.** Regenerate `sbom/helix-frontend.cdx.json` and `sbom/helix-ai-bom.json` with
  `python3 scripts/build_sbom.py --skip-maven`. `DocGenService.java` is a prompt site, and its whole-file hash moves
  even though its prompt does not. Never `helix-maven.cdx.json`: no dependency changes. The integrator regenerates
  after the merge.

**Coordinator's cross-lane resolution (binding; see also "Coordination" in the common brief).** Every anchor above was
checked verbatim at the cut (one was re-quoted: the two-line `LegLanguage` statement) and is distinct from every other
lane's.
- **`PrintService.java`** (lane a adds `repaymentSimulation(...)` / `settlementQuote(...)` between the
  `section(StringBuilder body, String title, List<String> items)` method and `/** Escapes a value for text or an
  attribute (quotes too). */`; never touch those lines). Lane c's anchors:
  - `renderDocument`: the bilingual office refusal (409 `BILINGUAL_FORMAT_NOT_SUPPORTED`) is ONE block directly after
    `        GeneratedDocument d = docGen.get(id);`, before `        if (fmt == Fmt.HTML) {`;
  - `documentHtml`: only its last statement, `        return standalone(d.getTitle(), gov.toString(), meta.toString(), flow, d.getHtml());`,
    changes (to the overload when the document carries `languages`);
  - the font-aware `standalone` overload (and any helper) goes directly after the closing `    }` of
    `private String standalone(String title, String govChips, String metaRows, String flow, String bodyHtml)`, before
    `    private static final String PRINT_CSS =`. The five-argument signature stays, and its output stays
    byte-identical (it may delegate to the overload with no faces): lane a's new print pages call it.
- **Neighbours.** `ProtectedAction`: lanes a, b, d insert mid-enum at their own constants and lane e appends at
  `SHARIA_BOARD_VOTE`. `api.ts`: lane a's `servicing` namespace goes before `// ---- client planning template (CPT) ----`,
  50 lines above yours. `Masters.tsx`: lane a's row follows `VALUATION_AGENCY` (five lines above `TNC_MASTER`).
  `run_regression.py`: lane f inserts after `e2e_fx_persistence` and lane e after `e2e_islamic_finance`; the
  `("e2e_data_sources_config", ...)` line between your block and lane e's must stay unchanged, so edit the
  `e2e_arabic_rtl` description on its own line only. `DEPLOYMENT-AIR-GAPPED.md`: lanes b, e and f add rows around
  the D3 and Document store rows, ten lines above the Fonts row. `DEPLOYMENT-HA-DR.md` §4: lane b's row follows the
  export-batch row (two lines above yours) and lane e's the Sharia row; a human-gate row of yours, if any, goes in
  "The human gates" table directly after `| document confirm-lock, withdraw, add / remove / edit clause | \`DocGenService\` | …`.
- **Seeds.** `DocumentLanguageSeeder` `@Order(25)` stands (lane a has 30, lane b 31). `MasterSeeder` is lane d's alone.
- **Overlaps.** Lane c owns every `_AR` template, `LIFECYCLE_SETTLED_APPLICANT_AR` included, and every
  `LifecycleNoticeService` change. Lane a owns the `LIFECYCLE_SETTLED` emitter: your suites never drive a settlement
  (it is not on your branch); after the merge the integrator adds the Arabic settled-notice case. Lane d's ID-expiry
  notices have no applicant leg: do not build `_AR` templates for them. Lane d owns every counterparty form / KYC
  change (`Counterparties.tsx`, `FIELD_POLICY` `INDIVIDUAL`).
- **Catalogue.** Lanes a and e add Deal Workspace labels (Servicing, the commodity card) on their branches. Your
  `ar:workspace` namespace covers the cut's labels only; their new labels are REPORTED (unpinned), never FAIL, and the
  integrator lists them for a later namespace.
- **Styles.** Lane c is the only editor of existing `frontend/src/**/*.css`. `rtl_ltr_parity.mjs` captures ONLY
  screens no other lane edits this week: never the Deal Workspace, Pricing Lab, Counterparties, Structuring or Masters
  (lanes a, d, e add elements there). Compare each converted selector's property VALUES, never a count of matching
  elements, so a new element of the same class added by another lane cannot fail it.

**O1. Governed clause text: `DOC_CLAUSE_TEXT`** (Tier A)
- **The record.** Key `<lang>:<clauseKey>`, jurisdiction null. Closed payload keys:
  `{language, clauseKey, title?, variants: [{requires: [<var>...], body}], labels?, illustrative?, active?}`.
  - `labels` is only on `approved_facilities`: the five table headers. The `en:` labels are today's Facility / Type /
    Amount / Tenor (months) / Indicative rate.
- **Rendering.** `renderTemplateClause` reads `<lang>:<key>`. The first variant whose `requires` are all present wins.
  - "Present" mirrors today's Java test exactly (non-null scalar; non-empty `facilities` / `conditions`). Risk: the
    switch matches `key.toLowerCase()` and `getOrDefault` yields a PRESENT null; keep both. The golden proves it all.
  - Processing order: escape `&`, `<` and `>` in the body (raw apostrophes stay, as today); then `**x**` becomes
    `<b>x</b>`; then the placeholders are substituted in ONE pass, so a value is never expanded again.
- **Placeholders** (a closed set): `{{borrower}} {{currency}} {{amount}} {{tenorMonths}} {{grade}} {{rate}}
  {{raroc}} {{jurisdiction}} {{facilitiesTable}} {{conditionsList}}`.
  - Each is today's helper expression, unchanged (`fmt`, `percent`, `h`), with today's absent-value defaults ("the
    Borrower", "INR", "India", "—", 0). `{{facilitiesTable}}` is `renderFacilitiesTable` with the record's labels;
    `{{conditionsList}}` is `renderConditions`' list.
  - A body needing another value adds it with the exact Java expression it replaces. Never compute a new value.
- **Missing text.** A key with no ACTIVE `en:` record renders today's default text
  `[Clause '<key>' — populate from template].` byte for byte, as an unknown key does today. It is one rule, not a code
  list of keys.
- **The read** is strict (`mastersStrict`: 502 with the upstream's reason, nothing saved), in the same request as the
  template read.
- **Validator** (`LanguageMasterValidator`; submit, bulk and approval). Each refusal is a 400 naming the record:
  - `<` / `>` in a body, title or label; an unknown `{{…}}`; a `requires` entry outside the set;
  - a key whose `<lang>` differs from `language`, or is not an ACTIVE LANGUAGE;
  - for a non-shipped language: text that is not in its script (the UI_TRANSLATION script check; figures and
    punctuation allowed), or a missing `title`;
  - retiring (`active: false`) an `en:` record whose clause key an ACTIVE DOC_TEMPLATE_MASTER record names.
- **Seeds.** `config-service/src/main/resources/i18n/doc-clause-text-en.json` holds all 32 keys, byte-identical to
  the Java. `doc-clause-text-ar.json` holds the 11 SANCTION_LETTER keys, `illustrative: true`.
  A NEW `seed/DocumentLanguageSeeder` `@Order(25)` (free today) validates first, then calls `seedIfAbsent(...,
  rollout)`, as `LanguageSeeder` does. Then delete the Java bodies; `renderTemplateClause` keeps the helpers.
- **Invariants.** Every English document's `html`, `clauses` and `clauseOrder` are byte-identical to the golden; no
  clause row gains a key; `DOCUMENT_GENERATED` keeps `capability: doc-generator, modelCall: false`.

**O2. Document language and the bilingual document: `DOCUMENT_LANGUAGE`** (Tier A)
- **The opt-in.** `DOCUMENT_LANGUAGE/<lang>` (maker-checker). Closed payload keys:
  `{language, templates: {<TEMPLATE_KEY>: {title}}, labels: {borrower, amount, tenor, months, footerTemplate,
  footerModel, governingNote}, illustrative?, active?}`.
  - Shipped as `ar`, listing `SANCTION_LETTER`, `illustrative: true` and **`active: false`**: bilingual documents are
    OFF as shipped.
  - The validator refuses (400): a key that is the shipped language or not an ACTIVE LANGUAGE; a template that is not
    an ACTIVE DOC_TEMPLATE_MASTER record; a label not in the script; and `active: true` while a listed template's
    clause key lacks an ACTIVE `<lang>:` record (naming the missing keys).
- **Which language.** `generateInternal` first reads `DOCUMENT_LANGUAGE` strictly.
  - No ACTIVE record with `active` true lists the template (the shipped state): nothing else is read (no preference or
    counterparty read). The document is English only and byte-identical. Read it after `findTemplate`.
  - Otherwise the second language is the counterparty's `APPLICANT_CHANNEL_PREFERENCE.language`, read through
    `NoticeMasterReader.applicantPreference(counterpartyRefForApplication(ref))`. ABSENT, or no language, means the
    governed default language.
  - The shipped language, or a language whose record does not list the template: English only.
  - UNREADABLE, or a null counterparty ref: 502 `DOCUMENT_LANGUAGE_UNREADABLE`, nothing saved.
  - The request carries no language (owner question 2).
- **Fallback.** If any clause of the run lacks ACTIVE text in the language, the document is English only.
  `language_note` names the language and the clauses, and the act stamps
  `audit.engine("DOCUMENT_LANGUAGE_FALLBACK", …)`. A column never mixes languages.
- **Shape.** Bilingual only; `renderHtml`'s English branch is untouched.
  - The document gets `languages: ["en","ar"]`, and each clause row gets
    `texts: {ar: {title, body, source, trustedHtml, stale: false}}`.
  - Each block (the title, the meta line, each section, the footer) is a two-column `div` with an inline grid style:
    `<div lang="en" dir="ltr">` beside `<div lang="ar" dir="rtl">`, with the same section numbering.
  - In the Arabic column, every figure sits in `<bdi dir="ltr">` (Western digits) and every Latin data value in
    `<bdi>`.
  - Data values (the legal name, facility type codes, condition titles, references) are verbatim, never translated.
  - The pre-populated schedules render once, full width, in English. The Arabic footer carries `governingNote`
    (illustrative: the English text prevails).
- **Invariants.** Every value is escaped by the same `h()` in both columns. The stored `html` holds no font data.
  Nothing here writes a figure, status or decision, and no model sees Arabic text.

**O3. Clause surgery and confirm on a bilingual document** (Tier A; English documents are unchanged)
- **TNC_MASTER texts.** TNC_MASTER gains an optional `texts: {<lang>: {title, body}}`, validated like a clause body.
  `addClause` from a TNC record copies `texts.ar`; without it, the Arabic counterpart is missing.
- **Custom clauses.** `AddClauseRequest` gains an optional `customTexts: {ar}`. Arabic never reaches a model, and
  polishing the English (`llmPolishClause`) marks the Arabic counterpart `stale`.
- **Edits.** `EditClauseRequest` gains an optional `language`.
  - Absent: edits English (today's path) and marks the Arabic counterpart stale.
  - `"ar"`: edits the Arabic column (`trustedHtml` false, source `+ " · edited"`) and clears its stale flag.
  - A `language` on an English-only document, or one it does not carry, is 400. The audit gains `language` only
    when given.
- **Confirm.** The existing checks run first, in order: the actor, the lock, DRAFT only (409), generator ≠ confirmer
  (403). Only then is a missing or stale counterpart 409 `BILINGUAL_TEXT_INCOMPLETE`, naming the clauses.
- **Unchanged.** Remove, withdraw and `CONFIRM_LOCKED_STATUS`.

**O4. Print: the Arabic face under the CSP** (Tier A)
- **CSP and faces.** Only for a document with `languages`, a `standalone` overload adds `font-src data:` after
  `img-src data:;`. The CSP stays the FIRST head element.
  - It appends two `@font-face` rules (IBM Plex Sans Arabic 400 and 700, `url(data:font/woff2;base64,…)`, with
    `studio.css`'s `unicode-range`) and `[lang="ar"]{font-family: …}`.
  - `<html lang="en">` stays. An English print page is byte-identical apart from today's nonce and timestamp.
- **Font files.** Classpath `print-fonts/`. The decision-service pom gains a `<resources>` block copying the two
  woff2 files, `fonts-manifest.json` and `IBM-Plex-Sans-Arabic-OFL.txt` from
  `${project.basedir}/../frontend/src/assets/fonts`. Never a second copy in git.
  - **Footgun:** a `<resources>` block replaces Maven's default, so it must re-declare `src/main/resources`
    (unfiltered). Otherwise the migrations and `application.yml` silently leave the jar.
  - The Docker image copies only the jar (built from the repo root), so the fonts must be inside it.
- **Integrity.** A new `PrintFonts` loads each file once, checks its sha256 against the manifest and caches the base64.
  A missing or mismatched file makes a bilingual print 503 `PRINT_FONT_UNAVAILABLE`. An English print never loads
  them.
- **Office formats.** RTF, SpreadsheetML and CSV of a bilingual document are 409 `BILINGUAL_FORMAT_NOT_SUPPORTED`,
  naming Print / PDF (`OfficeRenderer` has no right-to-left paragraphs). English documents are unchanged.

**O5. The default-language switch** (Tier B)
- **Shipped and default are two things.**
  - New helix-common `lang/ShippedLanguage` (`CODE = "en"`, `is(code)`) and frontend `SHIPPED_LANGUAGE`.
  - *Shipped* is the code's own text. It is never looked up, never a UI_TRANSLATION / `customerTexts` /
    `_APPLICANT_<LANG>` target, and never retired.
  - *Default* is governed: what a person, or a counterparty whose preference names no language, gets.
- **What changes.**
  - `LanguageMasterValidator`: the "is the default language" refusals (UI_TRANSLATION, applicant template) test the
    shipped language; "the default language cannot be retired" stays, beside a new "the shipped language can never
    be retired"; the "exactly one active default" message names the remedy, the default-language switch.
  - `DecisioningMasterValidator`: the `customerTexts` refusal tests the shipped language.
  - `LifecycleNoticeService`: a preference with no language resolves to the default language, from the reader's
    cached snapshot. Unreadable means the notice is retried, never sent in a guessed language. The leg is
    `LegLanguage.DEFAULT` exactly when that language is shipped, and `legLanguage(...)` tests `ShippedLanguage.is`.
  - Frontend: `i18n-rules.ts` / `i18n.ts` look up, and set `dir`, by `isShipped`, never by `isDefault`.
  - With the shipped default `en`, every output is byte-identical.
- **Request** (config `LanguageDefaultSwitchService` + controller): `POST /config/api/languages/default-switch {to,
  reason}`.
  - `AccessAdminAuthority.requirePerson` (400 with no X-Actor, 403 for a non-person), then
    `require(LANGUAGE_DEFAULT_SWITCH)` (403; step-up as the policy says). A reason under 10 characters is 400.
  - 409 refusals: `LANGUAGE_NOT_ACTIVE`, `LANGUAGE_ALREADY_DEFAULT`, `LANGUAGE_SWITCH_PENDING` (one pending switch),
    `LANGUAGE_SWITCH_PENDING_RECORDS` (a PENDING_APPROVAL LANGUAGE record for either code).
  - It pins both LANGUAGE records' versions and states coverage (UI_TRANSLATION entries, applicant templates present
    / missing, reason codes lacking `customerTexts.<lang>`): shown, never a gate. Audit
    `LANGUAGE_DEFAULT_SWITCH_REQUESTED` (HUMAN).
- **Approve.** `POST .../{id}/approve {comment?}`: a person holding the action, ≠ the requester (403
  `forbiddenAutonomy`).
  - 409 refusals: `LANGUAGE_SWITCH_NOT_PENDING`; `LANGUAGE_SWITCH_STALE` (a pinned version moved; nothing changes, so
    reject and request again); `LANGUAGE_SWITCH_PENDING_RECORDS`.
  - ONE transaction, first statement `keyedLock.lock("master-records","all")`. The new package-private
    `MasterDataService` method writes both new ACTIVE versions (each prior payload verbatim with `default` flipped,
    maker = requester, checker = approver); the prior versions go INACTIVE; each gets a `MASTER_APPROVED` with
    `switchId`; the pair's end state is validated (exactly one active default); then
    `LANGUAGE_DEFAULT_SWITCH_APPLIED`.
- **Reject and list.** `POST .../{id}/reject {comment}` (a person holding the action, ≠ the requester;
  `LANGUAGE_DEFAULT_SWITCH_REJECTED`), and `GET .../default-switch`.
- **Unchanged.** The generic single-record flip stays refused (finding #1); its message points at the act.
- **Concurrency.** Request, approve and reject each take the `master-records` lock first. A unique partial index
  (`WHERE status = 'PENDING'`) enforces one pending switch on both lines.
- **Caches.** Notices may keep the old default for the `NoticeMasterReader` TTL; the handoff states it, the suite polls.

**O6. Arabic applicant notices and the spaced placeholder** (Tier C)
- **Templates.** `LanguageSeeder` seeds `LIFECYCLE_WITHDRAWN_APPLICANT_AR`, `LIFECYCLE_DISBURSED_APPLICANT_AR`,
  `LIFECYCLE_CLOSED_APPLICANT_AR` and `LIFECYCLE_SETTLED_APPLICANT_AR`: `{subject, body, language: "ar",
  illustrative: true}`, plain text, each naming exactly its English counterpart's placeholders. No act records
  `LIFECYCLE_SETTLED` today (lane a's settlement may add one).
- **The regression.**
  - A probe language `zy` is authored and then retired in a strict `finally` (`e2e_arabic_rtl`'s `PROBE_LANG`
    pattern; never `zz`, which that suite retires).
  - Its probe `LIFECYCLE_DECLINED_APPLICANT_ZY` quotes `{{ customerReasonText }}` with spaces.
  - `REASON_PLACEHOLDER` is only the no-reason-code guard: case 3 must fail if it loses its `\s*`; cases 1 and 2 prove
    the renderer substitutes the spaced placeholder (they cannot fail on that regex):
    1. a reason code with `customerTexts.zy`: its text stands in the placeholder's place, and no `{{` is left;
    2. a code without one: the default language, with `; language fallback: …` and
       `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK`;
    3. no reason code: the "quotes a reason but the notice names no reason code" fallback.
  - An unspaced control template behaves the same.

**O7. CSS and SBOM** (Tier C)
- **Capture first.** Before the first edit to any sheet, capture `frontend/e2e/fixtures/rtl-ltr-parity.json`.
- **Convert.** Convert the 54 baselined `styles.css` declarations and the physical sides of `config-value-editor.css`,
  `pages/hub-layout.css`, `pages/hub-post.css` and `pages/hub-pre.css` to logical properties. A side that must stay
  physical carries `/* rtl-ok: <why> */`; direction glyphs go through `<Fwd />` / `dirGlyph`.
- **The check.** `rtl-css-check.mjs` `readSheets()` makes EVERY `*.css` under `frontend/src` strict, by glob, so
  `case-header.css` and any new sheet are included. `rtl-css-baseline.json` becomes
  `{"_comment": …, "styles.css": []}`, and the selftest's fixtures stay.
- **SBOM.** `frontend_bom` appends one `type: "file"` component per manifest entry: name = the file, `hashes` the
  manifest's SHA-256, `licenses` from `licence`, `version` only when stated. `e2e_airgap_check` §4 counts and
  purl-checks only `type == "library"` against package-lock, and checks each manifest file is a file component + sha256.

**O8. Screen catalogue** (Tier D; all illustrative)
- **New namespaces only:** `ar:workspace` (My Workspace, the Deal Workspace), `ar:case` (the case frame) and
  `ar:docgen`. A shipped namespace is never extended: `seedIfAbsent` would not reach a deployment that holds it.
- **Rules.** At most 500 entries each; no text repeated across namespaces (the selftest fails it); only texts that
  reach a `term()` label point. No screen code is edited; texts that reach no label point are listed in the handoff.
- **Pinned labels.** `i18n-pinned-labels.json` gains the groups `workspace`, `case` and `docgen`, and `i18n-selftest.mjs`
  reads its group list from the file's keys (minus `_about`). A pinned label with no Arabic FAILS; an unpinned live
  label is REPORTED.
- **English stays:** badges and status chips.

**UI** (no new screen; the UI contract applies)
- **`pages/DocGen.tsx`, bilingual document:**
  - a languages line (the LANGUAGE `label`s) and `language_note` as a Notice;
  - per clause, an Arabic editor (`lang="ar" dir="rtl"`) and a `StatusChip` "Arabic text to review" when the
    counterpart is stale or missing;
  - Word / Excel disabled, with the reason "Bilingual documents print to PDF only";
  - the confirm `GateButton` names the incomplete clauses before the click, from the document's own `texts`;
  - `GovFlow lane="det"` is unchanged: the Arabic is template text, never AI.
- **`pages/language-default-switch.tsx`** (Masters › LANGUAGE):
  - the current default and the coverage, the request form (reason), and the pending switch with approve / reject
    `GateButton`s, the SoD reason shown first;
  - the history in a `DataTable`, and `void loadI18n(true)` after apply.

**Data model and migrations**
- **config `V2.290__o_language_default_switches.sql`** (+ twin): `language_default_switches`.
  - Columns: `id`, `from_language`, `to_language`, `from_version`, `to_version`, `reason` (500), `status` (PENDING /
    APPLIED / REJECTED), `requested_by`, `requested_at`, `decided_by`, `decided_at`, `decision_comment`. All are NOT
    NULL except the decision fields.
  - Unique partial index `ux_language_default_switch_pending` on both lines. No borrower personal data.
- **decision `V99.8.290__o_document_languages.sql`** (+ twin): `generated_documents.languages` (nullable,
  `StringListConverter`) and `language_note` (nullable, 500).
  - Both are `@JsonInclude(NON_NULL)`, so an English document's JSON gains no key; legacy rows stay null.
- **No migration** for the masters (`DOC_CLAUSE_TEXT`, `DOCUMENT_LANGUAGE`, TNC_MASTER `texts`): they are payload.
- **Checks.** `check_migration_parity.py`, and `e2e_flyway_migration.py --service decision-service --version 99.8.290
  --base <a populated decision data dir from BEFORE V99.8.290>` (rows exist; never its PROBE mode: it binds 8086).

**e2e** (through the gateway). Each suite restores what it changed in a strict `finally`. A restore that fails is a
loud FAIL.
- **`e2e_bilingual_documents`**:
  - **Golden capture.** `--capture-golden` writes `scripts/fixtures/docgen_golden_en.json` at the cut. It covers:
    - a probe DOC_TEMPLATE_MASTER `ZZ_GOLDEN_ALL_CLAUSES` (all 32 keys, one of them in mixed case, plus one unknown key)
      under five variable sets: full; rate only; none (empty `facilities` / `conditions`); present but null
      (`borrower`, `rate`); hostile (a borrower `<img src=x onerror=…>&"'`, a string amount, a string rate);
    - SANCTION_LETTER and FACILITY_AGREEMENT on a real deal, with the counterparty name and references normalised.
  - **English unchanged.** Each English document's `html` / `clauses` / `clauseOrder` is byte-identical, with no
    `languages` / `language_note` key. The English print CSP equals today's (nonce normalised), with no `font-src` and
    no `@font-face`.
  - **Masters.** Every DOC_CLAUSE_TEXT and DOCUMENT_LANGUAGE refusal is 400 naming the record, and a self-approval is
    403. The seeds: 32 `en:` and 11 `ar:` ACTIVE, and `DOCUMENT_LANGUAGE/ar` inactive.
  - **Opt-in OFF.** An `ar`-preferring counterparty's sanction letter is English only.
  - **Opt-in ON** (authored, then restored): every section has both columns; the Arabic is the `ar:` record rendered
    with the deal's values; figures sit in `<bdi dir="ltr">` with Western digits; the legal name is verbatim in both
    columns; the hostile borrower is escaped in both (`<img` absent).
  - **Fallback.** A retired `ar:` clause gives an English-only document, with `language_note` and
    `DOCUMENT_LANGUAGE_FALLBACK`.
  - **Surgery:** a TNC clause with and without `texts.ar`; an English edit marks its counterpart stale, and confirm is
    then 409 `BILINGUAL_TEXT_INCOMPLETE` (a generator's confirm is still 403 first); an Arabic edit clears it;
    `language` on an English document is 400; a second person confirms, and the lock holds.
  - **Print:** the CSP is first, with `font-src data:`; each embedded face decodes to the manifest's sha256; there is
    no `http:` / `https:` / `//` URL; RTF / xlsx / csv of a bilingual document are 409 naming Print / PDF.
  - **Invariants.** The stored `html` holds no font data. The figures of record (rating, pricing, decisions, limits)
    are byte-identical, and there is no AI event.
- **`e2e_language_default_switch`**:
  - the single-record flip is still 400 naming the act, and every request / approve / reject refusal holds;
  - concurrent requests leave one PENDING;
  - apply: two new ACTIVE versions in one act, exactly one default, two `MASTER_APPROVED` with `switchId`;
  - under default `ar`:
    - `preferences/me` for a person with no preference is `ar`, source DEFAULT;
    - `ar` texts are still accepted and `en` texts still refused, and `en` cannot be retired;
    - a preference with no language gets the `_AR` notice;
  - the switch back through the act restores byte-identical behaviour; the figures of record are unchanged.
- **`e2e_arabic_notices`**:
  - the four templates are seeded, in Arabic script, with their English counterparts' placeholders;
  - WITHDRAWN, DISBURSED and CLOSED are driven live for an `ar`-preferring counterparty. The drivers are copied
    minimally from `e2e_lifecycle_notifications` §4 / §5, which has no `__main__` guard: never import it, never edit
    it;
  - each is the `_AR` body byte for byte, the internal notice is in English, and a re-sweep sends nothing twice;
  - SETTLED is asserted as seeded only, named in the handoff;
  - the three spaced-placeholder cases and the control.
- **`e2e_arabic_rtl`**: derive its seeded sets (the `ar` namespaces, the `_AR` templates) from the seed resources, not
  literal counts, and update its `run_regression.py` description.
- **Not asserted live.** The 502 / 503 paths cannot be isolated on the shared stack, because config serves the
  template and the preference alike. Name them in the handoff.

**Browser checks** (stack + `npm run dev`)
- **`frontend/e2e/arabic_docs_ui.mjs`**:
  - DocGen on an opted-in deal: the two columns, the stale chip, Word / Excel disabled with their reason, and the
    confirm gate's reason;
  - the print popup: the CSP is the first `<head>` child, `document.fonts.check('16px "IBM Plex Sans Arabic"', 'م')`
    is true, and no request leaves the app's origin;
  - the switch panel: A requests; A's approve gate is disabled with the SoD reason; B approves; a person with no
    preference gets `<html dir="rtl">`; then the switch back.
- **`frontend/e2e/rtl_ltr_parity.mjs`**: fixed screens under LTR, where for each converted selector the
  `getComputedStyle` physical properties of every matching element equal the cut's fixture. A selector matching
  nothing is REPORTED by name. Under RTL, a sample of left / right pairs is mirrored.
- **Staying green:** `arabic_rtl_ui.mjs`, `browser_smoke.mjs` and `ui_contract_sweep.mjs`.

**Decisions taken** (each conservative; each is also an open question, below or inherited)
1. Bilingual (English beside Arabic) is the only non-English layout; Arabic-only is cut.
2. Bilingual documents are OFF as shipped, opted in per template (`DOCUMENT_LANGUAGE/ar` seeded `active: false`).
3. A document's second language comes only from the counterparty preference, else the default; no per-request choice.
4. Missing Arabic gives an English-only document, stated (`language_note`, audit): never mixed, never held.
5. The English column is the text of record, and the Arabic footer says so (illustrative wording).
6. Data values are never translated. Digits Western, dates Gregorian, badges and status chips English.
7. All seeded Arabic is illustrative, and no Arabic TNC text is seeded.
8. Clause text is global (jurisdiction null).
9. Bilingual Word / Excel / CSV are refused (409), never degraded.
10. The print face is copied into the jar at build time from the one vendored file, and checked by sha256 at load.
11. The shipped language is the code constant `en`; the shipped default stays `en`; BH-CBB is unchanged.
12. The switch is ACCESS_ADMIN / COMPLIANCE, maker ≠ checker; coverage is shown, never a gate; a stale switch is refused.
13. New screen texts go only in new namespaces.
14. An applicant event added later falls back to English until its `_AR` template is seeded (none is added this week).
15. Customer-facing Arabic stays maker-checker only, with no extra Compliance approver.

**Inherited week-3 open questions** (`w3-lane-c.md` §8) and how lane c treats each
1. English fallback versus hold: kept. Notices fall back as shipped; documents fall back to English only, stated.
2. Digits and calendar: Western digits and Gregorian dates, in documents too.
3. Badges: English.
4. Bilingual or Arabic-only: bilingual is built and OFF as shipped; Arabic-only is cut (Tier E).
5. Default `en`, or Arabic for Bahrain: the switch is built. The shipped default stays `en`, and no pack changes it.
6. A Compliance second approver: not added. The question now extends to clause text (new question 6).
7. An Arabic legal-name field: not built. The legal name is verbatim in both columns.
8. LANGUAGE versus TRANSLATION_LANGUAGE: kept separate. `DOCUMENT_LANGUAGE` is keyed BY a LANGUAGE code: it is an
   opt-in, not a third vocabulary.

**New owner questions** (answer-changing only)
1. Turn bilingual sanction letters ON as shipped for counterparties who prefer Arabic?
2. Should the CAD officer choose each document's language, beside or instead of the counterparty preference?
3. Should a switch to a non-shipped default be refused while its coverage is incomplete?
4. Which text prevails in a bilingual document: English (as built), Arabic, or the governing-law language?
5. Is bilingual Word output needed? It needs a right-to-left-aware writer.
6. Must customer-facing Arabic clause text be checked by LEGAL or COMPLIANCE, beyond maker-checker?
7. Per-jurisdiction clause text (Bahrain versus India wording), or one global text with placeholders?
8. Are ACCESS_ADMIN and COMPLIANCE the right holders of the default-language switch?
