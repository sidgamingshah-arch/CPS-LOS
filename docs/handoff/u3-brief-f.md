# Fast build, week U3, lane f: brief

Read `docs/handoff/u3-brief-common.md` first; its rules bind this lane, and where this brief and it differ, it wins. It carries forward `docs/handoff/u2-brief-common.md` ("Ground rules", "Coordination", "Verification before handoff", "Handoff").

**Lane f: Hindi bilingual documents, on base.** Rule R1 forbids code in an overlay, so the code is generic and lives on base. The lane covers:
- **The bilingual layout follows the language.** Today the rule is "right to left only". After this lane, a second column may be written in either direction, but only when the language's script has a bundled print face whose direction matches the LANGUAGE record. Every right-to-left-only site is listed below, and each one changes or is kept deliberately.
- **A Devanagari print face.** IBM Plex Sans Devanagari (OFL 1.1), weights 400 and 700. Each file has its sha256 pinned in `fonts-manifest.json`, is in the SBOM and is checked by `airgap_check.py` FONTS. It is embedded in the print page as `data:`, exactly as the Arabic face is.
- **Hindi seeds, all inactive and illustrative:**
  - `LANGUAGE/hi` (ltr, DEVANAGARI);
  - eleven `DOC_CLAUSE_TEXT hi:<clauseKey>` records for the sanction letter;
  - `DOCUMENT_LANGUAGE/hi` listing SANCTION_LETTER.
  With these seeds a fresh install is byte-identical to today's.

**Nothing moves.** These stay byte-identical: every figure of record, every English document and print page (`docgen_golden_en.json`, `docgen_golden_charges_en.json`), and every Arabic bilingual document and print page (a NEW golden captured at `<cut>`, item 0). A charges document stays English only. Screen bidi stays right to left only. The shipped language rules (`ShippedLanguage`) are unchanged. `rtl_ltr_parity.mjs` is unchanged and green.

**Branch, block, handoff.**
- Branch `claude/ubi-u3-f-hindi-documents`.
- Block `510`–`519` on every service. This lane uses **none**: no entity changes, so no migration (and an unused number is lost).
- Config seeder `@Order(49)`.
- Handoff `docs/handoff/u3-lane-f.md`.
- Depends on no U3 lane. It builds on U2 lane e's charges clause, which is merged at `<cut>`.

**What this lane builds on.** The anchors were measured on the U2 integration tree at `e280987e`. Re-check each one verbatim at `<cut>`.

- **Floors (both lines, Flyway order).** None of these is touched; all are below 510:
  - config `V2.290__o_language_default_switches.sql`;
  - decision `V99.8.450__u2f_committee_meetings.sql`;
  - counterparty `V109.390`, origination `V106.390`, limit `V2.410`, portfolio `V1.281`, risk `V109.120`, workflow `V1.310`, copilot `V1.120`.
- **Seeder orders.**
  - In use: 20–37, 40 `DocumentAiDepthSeeder`, 42 `ChargesSeeder`, 43 `CommitteeMeetingSeeder` and 60 (`FacilityTypeRegistry.java:92`).
  - Reserved by U2: 38 (a) and 41 (d). 39 was left unused.
  - U3 claims 44 and up in lane order: a 44, b 45, c 46, d 47, e 48, **f 49** (confirmed by the common brief). Lane f must only run after 23 (`LanguageSeeder`) and 25 (`DocumentLanguageSeeder`).
- **The right-to-left-only sites.** This is the complete list. Each is grep-verified (`"rtl"` and `dir="rtl"` across `decision-service`, `config-service`, `helix-common` and `frontend/src`).
  1. **Validator.** `LanguageMasterValidator.java:518-521` `if (!"rtl".equalsIgnoreCase(String.valueOf(langRec.get("direction")))) {` … `"is built for a right-to-left language only");`. It runs on every DOCUMENT_LANGUAGE record, active or not, after `:515-517` (`requireGoverned(t, key, "language", lang, !activating)`; `String script = String.valueOf(langRec.get("script"));`) and before the templates check (`:522`).
  2. **Renderer filter.** `DocGenService.java:1209-1214` `boolean rtl = languages.stream().anyMatch(… "rtl".equalsIgnoreCase(String.valueOf(r.payload().get("direction"))));` / `if (!rtl) return null;`. It is silent: no `languageNote`. Note where it sits: AFTER the preference / shipped / active checks (`:1204-1208`) but BEFORE the loop that finds the opted DOCUMENT_LANGUAGE record for the preferred code (`:1215-1221`). So today a counterparty preferring ANY active non-shipped ltr language (e.g. a LATIN `fr`) gets a silent English document whenever some other DOCUMENT_LANGUAGE lists the template — item 3 must keep that silent case silent.
  3. **Renderer column.** `DocGenService.java:1296-1299` `private static String pair(String en, String lang, String other) {` … `"</div><div lang=\"" + lang + "\" dir=\"rtl\">"`.
  4. **Isolation flag.** `ClauseTexts.java:108` `boolean rtlColumn = !ShippedLanguage.is(lang);`, used at `:110`, `:126-127` and `:132`, and in `DocGenService.java:1048-1053` / `:1062-1068` / `:1091-1096` (`rtl` parameters). These name every second column "rtl", but they only isolate figures (`<bdi dir="ltr">`) and values (`<bdi>`). That is harmless under ltr and is **kept** (decision 3).
  5. **Print face.** `PrintFonts.java:31` `FAMILY = "IBM Plex Sans Arabic"`, `:33-35` FACES, `:37-38` UNICODE_RANGE, `:46` `faceCss()`, and `:72-73` the `[lang="ar"]` rule (hard-coded `ar`). `:111-116` the static `unavailable(…)` with the 503 text "the Arabic print face". `PrintService.java:391-393` (the `return d.getLanguages() != null && d.getLanguages().size() > 1 ? standalone(…, printFonts.faceCss()) : standalone(…)` expression) calls `printFonts.faceCss()` for any document with `languages.size() > 1`.
  6. **Build.** `decision-service/pom.xml:91-96` includes only the two Arabic woff2 files, `fonts-manifest.json` and `IBM-Plex-Sans-Arabic-OFL.txt` (targetPath `print-fonts`, `:89`).
  7. **Screen.** `DocGen.tsx:347` `<div className="mt-4" lang={second} dir="rtl">`, `:386` `<input type="text" lang={second} dir="rtl" …>` and `:390` `<textarea lang={second} dir="rtl" …>`. The hint at `:389` reads "Template text, never a model's. Figures and names stay left to right." — that exact text is a key of the shipped `ar:docgen` catalogue (`ui-translation-ar.json:367`).
  8. **The suite probe.** `e2e_bilingual_documents.py:422-435` authors LANGUAGE `zx` (`"direction": "ltr", "script": "LATIN"`). It expects refusal with the needle `"left to right"` and retires it in a `finally`. The docstring (`:1-39`; section 2 at `:17-18`) says the same.
  9. **CLAUDE.md** `:950-959`, "Customer documents are governed text": "(right-to-left languages only; shipped `ar` inactive)". Lanes do not edit it; the replacement text is below.

  **Kept deliberately:**
  - screen bidi: `i18n-rules.ts:93` (`lang.direction === "rtl" && !isShipped(lang)`), `:119`, `table-export.ts:242`, the `ui.tsx` primitives;
  - `LanguageSeeder.java:61-62` (the `ar` record itself);
  - `LanguageMasterValidator.java:182` ("ltr or rtl").
- **The charges rule (U2e)** is inherited unchanged:
  - `LanguageMasterValidator.java:408-433` `chargesClauseRule` refuses any non-shipped `<lang>:charges_schedule`, plus `requires: [charges]` and `{{chargesTable}}` outside `en:charges_schedule`;
  - so `:542-558` refuses to activate a DOCUMENT_LANGUAGE listing a template that names `charges_schedule` (`"cannot be active while these clauses have no active "`);
  - and `DocGenService.java:327-356` renders such a template English only, with `languageNote` (`:354`) and `DOCUMENT_LANGUAGE_FALLBACK` (`:383-395`);
  - the weave runs first: `DocGenService.java:308-310` `weaveCharges` when `namesChargesClause(clauseKeys)`.

  No template-side guard exists: no validator other than LanguageMasterValidator reads DOCUMENT_LANGUAGE. A template that gains `charges_schedule` after activation therefore takes the fallback.
- **Where direction can be pinned.**
  - `DocGenService.java:350-352`: `docTexts` = the DOCUMENT_LANGUAGE labels plus `title`, written by `vars.put(DOCUMENT_TEXTS, …)`. That put always overwrites, so a caller cannot inject it.
  - It is read only by `documentTexts(d, lang)` (`:1290-1294`) for `renderBilingual` (`:1309-1364`).
  - Nothing else reads `documentTexts`: grep over `frontend/src`, `scripts/` and decision-service.
  - DOCUMENT_LANGUAGE keys are closed (`LanguageMasterValidator.java:75-78`: `language, templates, labels, illustrative, active`; labels exactly `borrower, amount, tenor, months, footerTemplate, footerModel, governingNote`), so `direction` / `script` cannot collide with a label.
- **Language data.**
  - `LanguageDetector.scripts()` already holds `DEVANAGARI` (the `language()` check at `LanguageMasterValidator.java:183-187`).
  - `clauseText` (`:440-468`) strips placeholders, then requires the dominant script, so Devanagari bodies with `{{borrower}}` pass.
  - `requireGoverned(…, retiredAllowed)` (`:162-165`): an ACTIVE `hi:` text or DOCUMENT_LANGUAGE needs LANGUAGE/hi ACTIVE.
  - `docClauseText` passes `retiring = active:false` (`:345-346`). So **every seeded `hi:` record must carry `"active": false`**, or the seeder's validate refuses it and the record is silently left absent. This is the plan's Q1 trap, `BUILD-PLAN-U1-U5.md:560`.
- **Seeds.**
  - `LanguageSeeder.java:59-62` seeds only `en` and `ar`.
  - `DocumentLanguageSeeder.java:40` `RESOURCES = List.of("i18n/doc-clause-text-en.json", "i18n/doc-clause-text-ar.json")`. `:80` `static Map<String, Map<String, Object>> records(String resource)` is package-private. `seed` (`:100-113`) skips a delivered record, validates, then calls `seedIfAbsent(type, key, null, payload, rollout)`. `:60-76` is the DOCUMENT_LANGUAGE/ar payload shape.
  - `MasterSeeder.java:527-530` SANCTION_LETTER lists the 11 clauses ending `"fees_summary"`. `doc-clause-text-ar.json` holds exactly those 11, with `approved_facilities.labels` `{facility, type, amount, tenor, rate}`.
- **Print.**
  - `PrintService.java:438-461`: with `faceCss` not null, the CSP (still the first head element) gains ` font-src data:;` (`:456`) and the faces are appended to the page style (`:461`). `<html lang="en">` stays.
  - `PrintFonts.load` (`:55-75`) checks each file's sha256 against the manifest and returns 503 `PRINT_FONT_UNAVAILABLE` otherwise.
  - `GeneratedDocument` `languages` / `languageNote` / `chargesFingerprint` (`:105-126`) are NON_EMPTY / NON_NULL, so an English document's JSON gains no key.
- **Fonts and supply chain.**
  - `frontend/src/assets/fonts/fonts-manifest.json` entry shape: `{file, family, weight, style, subset, licence, licenceFile, source, version, sha256}`. The Arabic entry has source "npm @fontsource/ibm-plex-sans-arabic@5.2.8 (from https://github.com/IBM/plex)".
  - `airgap_check.py:486-558` `check_fonts` is data-driven:
    - every listed file must exist with its sha256;
    - every woff2 in the folder must be listed;
    - every licence file must exist;
    - `@font-face` src must be local.
    An unreferenced listed file is fine, so it needs **no code edit**.
  - `build_sbom.py:71-100` `font_components()` reads the manifest. `--skip-maven` (`:119`) rewrites `sbom/helix-frontend.cdx.json` and `sbom/helix-ai-bom.json`; neither has a timestamp.
  - `e2e_airgap_check.py:276-299` checks every manifest font as a CycloneDX `file` component. Its FONTS plants (`:170-225`) use the Arabic 400 file as the victim.
- **Posture.**
  - `e2e_base_posture.py:321-327` expects the active LANGUAGE set `{ar, en}`, default `en`, and DOCUMENT_LANGUAGE/ar inactive; its docstring (`:26`) says the same.
  - `master_class` (`:131-135`): `active:false` with `illustrative:true` is ILLUSTRATIVE; `active:false` without it is SHIPPED_OFF. Neither is in force, so no `config/base-posture/in-force.d` file is needed. (LANGUAGE/hi carries no `illustrative` key — the LANGUAGE payload has none, like `ar` — so it classes SHIPPED_OFF; the 11 texts and DOCUMENT_LANGUAGE/hi class ILLUSTRATIVE.)
  - The menu hides itself below two languages (`App.tsx:243-246`), and `languagesFrom` drops `active:false` (`i18n-rules.ts:40-46`), so `hi` inactive is invisible.
  - **Once LANGUAGE/hi is ACTIVE, it is a screen language too.** `languagesFrom` lists it in the account menu's Language group, and choosing it sets `<html lang="hi">` with no `dir` (`htmlAttributes`, `i18n-rules.ts:116-120`) over English screens (there is no `hi:` catalogue, decision 7). That is the LANGUAGE master's existing behaviour for any active language (the `zz` / `zy` probes show it), not something this lane adds; it is stated in decision 7, in ARABIC-RTL.md §5a and in the activation order (item 8 §4), and the suite leaves LANGUAGE/hi inactive in its `finally`.
  - An APPLICANT_CHANNEL_PREFERENCE `language` must be ACTIVE (`NotificationGovernanceValidator.java:19-20`, `:72`).
- **Probe codes in use** (never reuse them):
  - `zx` (`e2e_bilingual_documents`), `zz` (`e2e_arabic_rtl.py:50`), `zy` (`e2e_arabic_notices`), `qx` / `qy` / `qz` (`e2e_reason_text_languages`);
  - `qx` is also used at `e2e_bilingual_documents.py:421`.
  - This lane takes `zw` and `zv`.
- **Font availability (checked for this brief).**
  - `npm view @fontsource/ibm-plex-sans-devanagari` → 5.3.1, licence `OFL-1.1`, integrity `sha512-Dn/4xZ91tGA2z+yMOg3wwzlQ2IVALlvFYyOZH7d9/I2AIRmIas/oPU3BeGC/3zgbj1IHlwgPuZkOK9dSDBTeHw==`.
  - In that tarball:
    - `package/files/ibm-plex-sans-devanagari-devanagari-400-normal.woff2`: sha256 `4062d005210a056e8a7c05b01ee53f9be4275b21bc6243a6d2893e43d650873f`, 77,448 bytes;
    - `…-700-normal.woff2`: sha256 `cd94d4c7c18ef6d4710c2f907ecd54a97b4d97be596e48c4470d188534080fc0`, 74,132 bytes;
    - `package/LICENSE` (IBM's OFL 1.1 text, the same shape as `IBM-Plex-Sans-Arabic-OFL.txt`): sha256 `1f74a5606432f8ed7cef2b0625a54a138468c0ef031cb7c629ca103e2e955282`.
  - The devanagari subset's `unicode-range` (package `unicode.json`): `U+0900-097F,U+1CD0-1CF9,U+200C-200D,U+20A8,U+20B9,U+20F0,U+25CC,U+A830-A839,U+A8E0-A8FF,U+11B00-11B09`.
- **No name collision.** `PrintFaces`, `HindiDocumentsSeeder`, `doc-clause-text-hi.json`, `docgen_golden_ar_bilingual.json`, `e2e_hindi_documents` and the codes `zw` / `zv` appear nowhere.

**Priority and cut lines.**
- **Tier 1 (must):**
  - item 0 (the Arabic golden, captured BEFORE any code edit);
  - items 1–3 (the face table, the validator, the renderer and print plumbing);
  - item 4 (the changed bilingual probe);
  - item 8's refusal, Arabic-golden and charges sections.
- **Tier 2 (must if the font can be had):** item 5 (the Devanagari face) and item 7 (DocGen.tsx direction).
- **Tier 3:** item 6 (the `hi` seeds) and item 8's activation sections. If the owner moves Hindi content to a client overlay (Q-f1), cut the seeds only. The suite then authors its probe `hi` records itself (same payloads) and retires them in the `finally`; the code and face stay.
- **Tier 4 (cut first):** item 9 (studio.css face for the DocGen preview, and a browser suite).
- **The font cannot be had** (both download routes fail, or a sha256 differs from the pins above):
  - cut item 5, item 7's Hindi case, the `DOCUMENT_LANGUAGE/hi` seed (the validator would refuse it, and it would be silently dropped) and item 8 §5–§9;
  - `PrintFaces` then carries ARABIC only, the validator refuses DEVANAGARI for "no bundled print face", and LANGUAGE/hi plus the inactive `hi:` texts may still seed;
  - Tier 1 still ships whole;
  - say so in handoff §5.
- **Item 2b** (the LANGUAGE-side guard) may be cut. If it is, §9b of the suite proves the renderer's fallback live instead (see item 8).

### Items

0. **Arabic golden, at `<cut>`, before any code edit.**
   - Write `scripts/e2e_hindi_documents.py --capture-golden-ar` first. It must:
     - make a `decided_deal("Arabic Golden")` with an `ar`-preferring counterparty (`make_cp` builds `registrationNo` from the tag's first six characters, so the tag starts with six letters and carries no hostile text);
     - author DOCUMENT_LANGUAGE/ar active from its shipped payload, as `e2e_bilingual_documents.py` section 4 does;
     - generate SANCTION_LETTER and print it;
     - restore DOCUMENT_LANGUAGE/ar to the shipped payload in a `finally`.
   - Write `scripts/fixtures/docgen_golden_ar_bilingual.json` `{_about, document: {html, clauses, clauseOrder, title, languages, variables.documentTexts}, print}`. Names and references are normalised, and the print's nonce and time too. Import `normalise`, `normalise_print`, `doc_shape`, `decided_deal`, `set_preference` and `print_text` from `e2e_bilingual_documents` (it runs nothing at import: its dispatch sits under `if __name__ == "__main__":`).
   - **One helper builds the capture and the §3 comparison.** `normalise` numbers its tokens by the sorted position of every name and reference it is given (the English golden carries `<REF4>`), so the capture and §3 call ONE function `arabic_letter(tag)` that makes the deal, generates, prints and normalises with the same lists in the same order: names `[cp legalName]`, refs `[deal ref, cp reference, every facility reference of the letter's `variables.facilities`]`. The hostile-borrower check (§5) is a separate generate with a `{"borrower": …}` variable (the `e2e_bilingual_documents.py:526-531` pattern), never a hostile legal name on this deal.
   - Capture on a stack built from `<cut>` with a fresh `HELIX_DATA_DIR`, and commit the fixture first. Its `_about` names the cut and the command.
   - **Never re-capture after a code change.** A re-capture would bless a regression.

1. **One table of print faces** (helix-common `com.helix.common.lang.PrintFaces`, new; `clean` build).
   - `record Face(String script, String label, String family, String direction, SortedMap<Integer, String> files, String unicodeRange)`, with two entries in this order:
     - `ARABIC`: label "Arabic", family "IBM Plex Sans Arabic", `rtl`, `{400: ibm-plex-sans-arabic-arabic-400-normal.woff2, 700: …-700-normal.woff2}`, the range string of `PrintFonts.java:37-38` byte for byte;
     - `DEVANAGARI`: label "Devanagari", family "IBM Plex Sans Devanagari", `ltr`, `{400: ibm-plex-sans-devanagari-devanagari-400-normal.woff2, 700: …-700-normal.woff2}`, the range above written with ", " separators like the Arabic one.
   - `Optional<Face> forScript(String)`, `List<String> scripts()`.
   - `String refusal(String code, String script, String direction)` returns null when allowed, else ONE sentence:
     - "'<code>' is written in the <script> script, which has no bundled print face (bundled: ARABIC, DEVANAGARI): a bilingual document prints its second column only in a face the platform ships";
     - or "'<code>' is recorded as <direction>, but the <script> print face is laid out <face direction>".
   - LATIN is deliberately absent (decision 1).
   - No other Java class holds a family, a file name or a range: config reads `refusal`, and decision reads `forScript`. (The pom includes, the manifest and the Tier 4 studio.css necessarily repeat file names / the family; the "Fonts" CLAUDE.md line below says they move together.)

2. **Validator** (`LanguageMasterValidator.java`, lane f's alone in U3).
   - **(a)** Replace `:518-521` in place, keeping its position before the templates check, with `String why = PrintFaces.refusal(lang, script, String.valueOf(langRec.get("direction"))); if (why != null) throw bad(t, key, why);`. It runs on every DOCUMENT_LANGUAGE record, as today. The `ar` seed still passes (rtl, ARABIC). The position is load-bearing: the probes (`zx`, `zw`, `zv`) carry Latin labels and titles, so the face check must stay ahead of the title / label script checks (`:535`, `:541`), or they are refused with the wrong reason ("not written in the … script") and the needles miss.
   - **(b, cut-able)** In `language()` (`:174-217`), after the default rules: when an ACTIVE `DOCUMENT_LANGUAGE/<k>` with `active:true` exists and `PrintFaces.refusal(k, script, dir)` is non-null for the NEW payload, refuse with 400 "LANGUAGE '<k>': DOCUMENT_LANGUAGE/<k> is active and <reason> — retire DOCUMENT_LANGUAGE/<k> first". It reads `masters.listActive(DOCUMENT_LANGUAGE)` in-process. The validator runs at the controller's gate (`MasterController.java:168`) AND again at approval inside `MasterDataService`'s `keyedLock("master-records", "all")` (lock `MasterDataService.java:160`, re-validate `:177`), so a LANGUAGE edit and a DOCUMENT_LANGUAGE activation approved concurrently are serialised: whichever is approved second is re-checked against the first — no new lock is needed (MasterDataService is not edited). A retiring LANGUAGE (`active:false`) is not refused here: the renderer re-checks `active`. The default switch never changes script or direction, so `e2e_language_default_switch` is unaffected; check it.
   - No new key, no new master type and no seeded record change. A `hi:charges_schedule` stays refused by `chargesClauseRule`, untouched.

3. **Renderer and print plumbing** (decision-service: `DocGenService.java`, `PrintFonts.java`, one hunk in `PrintService.java`).
   - **`DocLanguage`** (`:1154`) gains `direction`, `script` and `notBilingual` (null when the language may print).
   - **`documentLanguage`**: DELETE `:1209-1214` and move the check INTO the loop at `:1215-1221`, after the opted DOCUMENT_LANGUAGE record for `code` has been found (never at the old position). It reads that LANGUAGE record's `direction` and `script` (the `languages` list already read strictly at `:1195`). With `PrintFaces.refusal(code, script, direction)` non-null it returns `new DocLanguage(code, title, labels, direction, script, <that sentence>)`. A preferred language with NO opted DOCUMENT_LANGUAGE of its own still falls out of the loop to `return null` — silent English, exactly as today (a LATIN `fr` preference while DOCUMENT_LANGUAGE/ar is active gains no note and no audit). Every other branch, and the strict 502 reads, are unchanged.
   - **The caller** (`:327`): when `docLang.notBilingual() != null`, skip the clause loop and set `languageNote` = "Not bilingual: <sentence> — the document is in English only" (well inside the column's 500 characters, `GeneratedDocument.java:105-126`); the existing audit (`:383-395`) stamps `DOCUMENT_LANGUAGE_FALLBACK` with `missingClauses` empty and ONE added key `reason` = the sentence on this path only (the missing-clause path's detail stays byte-identical). Today this case is silent; noting it is decision 10.
   - **Pinning the direction** (`:350-352`). Put `direction` and `script` into `docTexts` ONLY when the pair is not the legacy `(rtl, ARABIC)`. The absent value reads `rtl` / `ARABIC`. This keeps every new Arabic document's stored JSON byte-identical (the item 0 golden compares `variables.documentTexts`), and lets every Arabic document generated before this lane re-render as before. Two static helpers serve the renderer, PrintService and nothing else: `documentDirection(GeneratedDocument)` and `documentScript(GeneratedDocument)`.
   - **`pair`** (`:1296`) takes the column's `dir`. `renderBilingual` (`:1309`) passes `documentDirection(d)`. It never reads the LANGUAGE master: a re-render (clause surgery) keeps the direction the document was generated under.
   - **ClauseTexts / Values:** no behaviour change (decision 3). One comment at `ClauseTexts.java:108` says it isolates every second column, whatever its direction. No rename.
   - **PrintFonts:**
     - `faceCss(String lang, String script)`, cached per `lang|script` in a `ConcurrentHashMap`; a failure is never cached, as today;
     - families, files and ranges come from `PrintFaces`;
     - `lang` must match `^[a-z]{2}$` before it is woven into `[lang="…"]`, else 503;
     - the 503 text names the face's label ("the Arabic print face" stays byte-identical);
     - `faceCss("ar", "ARABIC")` must equal today's `faceCss()` byte for byte (item 0 and `e2e_bilingual_documents` §7 prove it);
     - remove the zero-argument method.
   - **PrintService** (`:391-393`, the `printFonts.faceCss()` argument at `:392`): `printFonts.faceCss(DocGenService.secondLanguage(d), DocGenService.documentScript(d))`. Widen `secondLanguage` (`:1256`, `private static`) to package-private rather than adding an alias (both classes are in `com.helix.decision.service`). No other line moves. This is PrintService's only hunk.
   - **`PrintFonts.unavailable`** (`:111-116`) is static and takes the face's label as a parameter; the Arabic text stays byte-identical.
   - **pom** (`decision-service/pom.xml:91-96`): add the two Devanagari woff2 files and `IBM-Plex-Sans-Devanagari-OFL.txt` after the Arabic ones (Tier 2). Update the comment at `:78-81` to say "the print faces".

4. **The changed bilingual probe** (`scripts/e2e_bilingual_documents.py`, three hunks only).
   - At `:422-435` the probe language `zx` becomes `"direction": "ltr", "script": "TAMIL"`, a script with no bundled face.
   - The label becomes "an ACTIVE language whose script has no bundled print face". The needle becomes `"no bundled print face"`.
   - The comment says a second column prints only in a bundled face.
   - The docstring section 2 (`:17-18`, inside the `:1-39` docstring) reads "a document language whose script has no bundled print face refused" in place of "a left-to-right document language refused".
   - The `finally` and everything else are unchanged. §7 still expects exactly the two Arabic faces.

5. **The Devanagari face** (Tier 2).
   - **Download.** In a NEW empty scratch directory, fetch the file with `curl -fsSLO https://registry.npmjs.org/@fontsource/ibm-plex-sans-devanagari/-/ibm-plex-sans-devanagari-5.3.1.tgz`, or with `npm pack @fontsource/ibm-plex-sans-devanagari@5.3.1` from that directory.
   - **Verify the tarball.** `openssl dgst -sha512 -binary <tgz> | base64` must equal the integrity above.
   - **Extract only** `package/files/ibm-plex-sans-devanagari-devanagari-{400,700}-normal.woff2` and `package/LICENSE`. Verify the three sha256 values above.
   - **Copy** the two woff2 files and the licence (renamed `IBM-Plex-Sans-Devanagari-OFL.txt`) into `frontend/src/assets/fonts/`.
   - **Never** `npm install` it: `package.json` and `package-lock.json` are unchanged. Never run anything from the package.
   - **Manifest.** Append two entries to `fonts-manifest.json` `files`: family "IBM Plex Sans Devanagari", weight 400 / 700, style normal, subset `devanagari`, licence "SIL Open Font License 1.1", licenceFile `IBM-Plex-Sans-Devanagari-OFL.txt`, source "npm @fontsource/ibm-plex-sans-devanagari@5.3.1 (from https://github.com/IBM/plex)", version "5.3.1 (fontsource package)", and the sha256.
   - **SBOM.** Regenerate with `python3 scripts/build_sbom.py --skip-maven`. Commit `sbom/helix-frontend.cdx.json`. `sbom/helix-ai-bom.json` must come out unchanged (no prompt moved); revert it if only noise differs, and say so.
   - **`airgap_check.py`:** no code edit (data-driven, `:539-558`). FONTS must PASS with two more files listed. `e2e_airgap_check.py` passes unchanged.

6. **The `hi` seeds** (Tier 3).
   - **Seeder.** `config-service/.../seed/HindiDocumentsSeeder.java` `@Order(49)`, one `CommandLineRunner`. It copies `DocumentLanguageSeeder.seed` (`:100-113`) and reads its resource through `DocumentLanguageSeeder.records(…)`, called and never edited. It seeds in this order (absent-only, each payload validated, `rollout = masters.hasAny()`):
     1. `LANGUAGE/hi` `{label "Hindi", nativeLabel "हिन्दी", direction "ltr", script "DEVANAGARI", default false, active false}`;
     2. the 11 `DOC_CLAUSE_TEXT hi:<clauseKey>` from `config-service/src/main/resources/i18n/doc-clause-text-hi.json`;
     3. `DOCUMENT_LANGUAGE/hi`.
   - **The resource** `{_about, records: {<clauseKey>: payload}}`. Each of the 11 SANCTION_LETTER clauses:
     - mirrors its `ar:` record's `variants` exactly: the same `requires` lists in the same order, and the same placeholder set in each body;
     - is written in Devanagari, with figures as Western digits;
     - carries `"illustrative": true, "active": false`, and `approved_facilities.labels` (`facility` सुविधा, `type` प्रकार, `amount` राशि, `tenor` अवधि (महीने), `rate` सांकेतिक दर).
     - No `charges_schedule`.
     - Suggested titles:
       - `sanction_summary` स्वीकृति सारांश
       - `approved_facilities` स्वीकृत सुविधाएँ
       - `pricing_terms` मूल्य निर्धारण की शर्तें
       - `conditions_precedent` पूर्ववर्ती शर्तें
       - `conditions_general` सामान्य शर्तें
       - `validity` वैधता
       - `acceptance` स्वीकरण
       - `security_summary` प्रतिभूति सारांश
       - `covenants_summary` प्रसंविदा सारांश
       - `insurance_summary` बीमा सारांश
       - `fees_summary` शुल्क सारांश
     - The `_about` must be honest. It says the text is ILLUSTRATIVE placeholder wording written with the code, not a legal translation, and that no capability of the platform wrote or suggested it. Every record ships `illustrative:true, active:false`, and the bank's legal translators replace it under maker-checker. It is used only once LANGUAGE/hi, the texts and DOCUMENT_LANGUAGE/hi are all active.
   - **`DOCUMENT_LANGUAGE/hi`** `{language "hi", templates {SANCTION_LETTER: {title "ऋण स्वीकृति पत्र"}}, labels {borrower उधारकर्ता, amount राशि, tenor अवधि, months महीने, footerTemplate, footerModel, governingNote}, illustrative true, active false}`. The three sentences are the Devanagari counterparts of the Arabic ones (`DocumentLanguageSeeder.java:65-67`). They contain no Latin letters, or the script check refuses them.
   - **No `in-force.d` file.** Every record classes ILLUSTRATIVE.
   - **No UI_TRANSLATION `hi:*`, no `_APPLICANT_HI` template, no `customerTexts.hi`** (decision 7).
   - **Posture.** In `e2e_base_posture.py`, one check after `:327`: "DOCUMENT_LANGUAGE/hi is inactive (when seeded)", with the same shape as the `ar` line, and the docstring line `:26` gains "and DOCUMENT_LANGUAGE/hi". Its `run_regression.py` description (`:313`) reads "DOCUMENT_LANGUAGE/ar and /hi inactive". (U3 lane a edits this file only at `:379`, an unchanged line away.)

7. **DocGen.tsx direction** (Tier 2; UI contract binding).
   - Add `secondDirection(doc, lang): "ltr" | "rtl"`. It reads `doc.variables.documentTexts[lang].direction` through a type guard (no `any`, no raw JSON); absent or anything but `ltr` reads `rtl`, the server's rule.
   - Replace the three literals at `:347`, `:386` and `:390` with it.
   - The hint at `:389` keeps its exact text in BOTH directions. It is a key of the shipped `ar:docgen` catalogue, and a different ltr-only text would be a new string no catalogue holds (extending a shipped namespace is forbidden by the UI contract's catalogue rule), and "Figures and names stay left to right" is true of an ltr column too.
   - No other screen and no `ui.tsx` primitive changes.
   - `npm run i18n:selftest`, `rtl:selftest`, `screens:selftest` and the strict `ui-contract-lint.mjs` on `DocGen.tsx` must stay green. `arabic_docs_ui.mjs` must pass unchanged (`:69`, `:77`, `:97-100` assert `lang=ar dir=rtl`).

8. **Suite `scripts/e2e_hindi_documents.py`** (new; through the gateway; `H.main_with`; every probe retired in a strict `finally`).
   - **§0 Before.** Two decided deals through `decided_deal` (one `hi`-preferring, one `ar`-preferring through item 0's `arabic_letter`), with plain tags whose first six characters are letters. `H.figures_of_record` on both. With nothing `hi` active, generate the `hi` deal's SANCTION_LETTER once and keep its `doc_shape` as the §4 baseline (English, no `languages` / `languageNote` key). The probe charges records absent. (Hostile text goes in a `{"borrower": …}` variable in §5, never in a legal name: `make_cp` builds `registrationNo` from the tag.)
   - **§1 Seeds (Tier 3).**
     - LANGUAGE/hi exactly as item 6 states.
     - Exactly 11 `hi:` texts, all `illustrative:true, active:false`. Each has the same `requires` lists and placeholder sets as its `ar:` and `en:` counterpart. This check catches a silently dropped record.
     - No `hi:charges_schedule`. DOCUMENT_LANGUAGE/hi inactive and listing SANCTION_LETTER only. No UI_TRANSLATION `hi:*`.
     - The active LANGUAGE set is still `{ar, en}`.
   - **§2 Refusals (400 naming the record; self-approval 403).**
     - DOCUMENT_LANGUAGE/hi `active:true` while LANGUAGE/hi is inactive ("not an active").
     - Probe `zw` (ltr, TAMIL, active) as a document language ("no bundled print face").
     - Probe `zv` (ltr, ARABIC, active) as a document language ("is recorded as ltr") — Tier 1: it proves the direction check with the Arabic face alone, so it holds even if the Devanagari face is cut. When Tier 2 ships, `zv` is re-authored (rtl, DEVANAGARI) in the same `try` and refused too ("is recorded as rtl").
     - `hi:charges_schedule` ("English only"); a `hi:` body with `{{chargesTable}}`; a `hi:` body in Latin letters ("not written in the DEVANAGARI script"); a `hi:` record or DOCUMENT_LANGUAGE/hi with a jurisdiction.
   - **§3 Arabic unchanged.** Run item 0's `arabic_letter` (the same function the capture ran) and compare with `docgen_golden_ar_bilingual.json`: html, clauses, order, title, languages, `variables.documentTexts` (no `direction` / `script` key) and the normalised print page. The print page holds exactly two `'IBM Plex Sans Arabic'` faces matching the manifest, the `[lang="ar"]` rule, and no Devanagari face. The `pair` columns are `lang="ar" dir="rtl"`.
   - **§4 Opt-in OFF.**
     - Activate LANGUAGE/hi (maker ≠ checker), set the `hi` preference, and leave DOCUMENT_LANGUAGE/hi inactive.
     - The letter is English only: no `languages` / `languageNote` key, and its `doc_shape` equals §0's baseline of the same deal byte for byte. (Not `docgen_golden_en.json`: its tokens, e.g. `<REF4>`, are numbered over the capture's own name / reference lists, which this suite does not reproduce; the English golden itself is proved by `e2e_bilingual_documents` §1 in the same regression.)
   - **§5 Opt-in ON.**
     - Activate the 11 `hi:` texts, then DOCUMENT_LANGUAGE/hi.
     - `languages == ["en","hi"]` and no `languageNote`.
     - Every pair is `<div lang="en" dir="ltr">` + `<div lang="hi" dir="ltr">`. `dir="rtl"` appears nowhere in the html.
     - Each figure in the `hi` column is in `<bdi dir="ltr">` and each value in `<bdi>`. Reuse `unwrapped_digits`, `facilities_table_faults` (headed by the `hi` labels) and `conditions_list_faults` (each condition quoted verbatim).
     - A hostile borrower (`{"borrower": "Acme <img src=x onerror=alert(1)>&\"'"}`, the `e2e_bilingual_documents.py:526-531` pattern) is escaped in both columns.
     - `variables.documentTexts.hi` has `direction "ltr"` and `script "DEVANAGARI"`.
     - `DOCUMENT_LANGUAGE_FALLBACK` is not stamped.
     - Item 2b (if shipped): with DOCUMENT_LANGUAGE/hi now active, LANGUAGE/hi edited to TAMIL, or to rtl, is 400 naming DOCUMENT_LANGUAGE/hi, and LANGUAGE/hi is unchanged afterwards.
   - **§6 Surgery and confirm.**
     - An English edit marks the `hi` text stale, and confirm is 409 `BILINGUAL_TEXT_INCOMPLETE`.
     - A `hi` edit in Devanagari clears it. The re-rendered html keeps `dir="ltr"` on the `hi` column, while the Arabic document from §3, re-rendered by an edit, keeps `dir="rtl"` (the absent value).
     - Confirm 200 by a person other than the generator.
     - Word / Excel / CSV are 409 `BILINGUAL_FORMAT_NOT_SUPPORTED`.
   - **§7 Print.**
     - Exactly two `@font-face{font-family:'IBM Plex Sans Devanagari';font-weight:(400|700);…}` faces. Each decoded base64's sha256 equals its manifest entry, and its unicode-range is the Devanagari one.
     - The `[lang="hi"]{font-family:'IBM Plex Sans Devanagari'` rule is present, and there is no Arabic face.
     - The nonce CSP is the first head element, with ` font-src data:;`. `<html lang="en">`. No `url(http`. The stored html holds no font data.
   - **§8 Charges stay English.**
     - Author a minimal global probe `CHARGE_SCHEDULE` plus `TAX_RATE` (`ZZ_HI_*`). Copy the payload helpers' shape from `e2e_charges_schedule.py:106-175` and §3 (`:564`), and retire them in the `finally`. Scope the schedule with a `when` (the `:152-175` helper shape) that matches the suite's own deal only, so no other suite's document can pick it up while it is live; a schedule is needed at all because `weaveCharges` refuses a charges clause with no lines (409 `CHARGES_NOT_STATED`). A leftover `ZZ_` record would also be retired by `e2e_charges_schedule`'s `retire_all_probes` (`:134`) on its next run, but this suite must not rely on that.
     - (a) DOCUMENT_LANGUAGE/hi active listing a probe template `ZZ_HI_CHARGES` (`sanction_summary`, `charges_schedule`, `acceptance`) is 400 "cannot be active while these clauses have no active hi:".
     - (b) With DOCUMENT_LANGUAGE/hi active listing `ZZ_HI_CHARGES_LATE` (v1: `sanction_summary`, `acceptance`), approve a v2 that adds `charges_schedule`. Generate for the `hi` deal:
       - English only, with no `languages` key;
       - `languageNote` names `hi` and `charges_schedule`, and `DOCUMENT_LANGUAGE_FALLBACK` is stamped;
       - `chargesFingerprint` is set;
       - html / clauses / order / title are byte-identical to the same template generated on the same deal with DOCUMENT_LANGUAGE/hi switched inactive (only `languageNote` differs);
       - confirm 200 (`requireChargesUnchanged` holds).
   - **§9 Fallbacks.**
     - (a) Retire one `hi:` text. The letter is English only; `languageNote` names `hi` and the clause; `DOCUMENT_LANGUAGE_FALLBACK` is stamped. Then restore the text.
     - (b) Only if item 2b is cut: edit LANGUAGE/hi to TAMIL. The letter is English only, and `languageNote` carries the "no bundled print face" sentence. Restore. If 2b ships, this path is unreachable through the API: name it in handoff §5 as "not asserted live", with its code line.
     - (c) **The silent case stays silent.** With DOCUMENT_LANGUAGE/hi active, set the `hi` deal's preference to `zw` (still ACTIVE from §2, ltr TAMIL, no DOCUMENT_LANGUAGE of its own). The letter is English only with NO `languages` / `languageNote` key, no `DOCUMENT_LANGUAGE_FALLBACK` is stamped, and its `doc_shape` equals §0's baseline. Then reset the preference to `hi`. (`zw` is retired only in the `finally`, after every preference naming it is reset.)
   - **§10 Invariants.** `H.figures_of_record` byte-identical on both deals. No `actorType: AI` event on any document generated here (`audit_of`). The English golden is unchanged.
   - **finally, in reverse.**
     1. Each probe preference is removed or reset (before its language is retired).
     2. DOCUMENT_LANGUAGE/hi back to the shipped payload.
     3. The 11 `hi:` texts back to `active:false`.
     4. LANGUAGE/hi back to `active:false`.
     5. `zw` / `zv` retired (every `zv` variant authored).
     6. The `ZZ_HI_*` charges records retired.
     7. DOCUMENT_LANGUAGE/ar back to shipped.
     Then assert the active LANGUAGE set is `{ar, en}` and DOCUMENT_LANGUAGE/hi is inactive. `e2e_base_posture --live` must still pass after this suite.
   - **Registration.** In `run_regression.py`, insert it after `e2e_charges_schedule` (`:301`) and before `e2e_language_default_switch` (`:302`). The description names Hindi documents (U3 lane f), the face rule, Arabic and English unchanged, charges English only, and figures of record unchanged.
   - **Not asserted live** (handoff §5): 503 `PRINT_FONT_UNAVAILABLE` for the Devanagari face, and 502 `DOCUMENT_LANGUAGE_UNREADABLE`, as in `e2e_bilingual_documents.py:37`.

9. **Tier 4 (cut first).**
   - (a) **studio.css.** A `[lang="hi"]` font rule plus two `@font-face` blocks (400 / 700, the Devanagari unicode-range), placed after the Arabic face block (`studio.css:113-143`; its last `@font-face` closes at `:143`, so the new text starts at `:144`). This lets the DocGen preview show the `hi` column in the bundled face on an air-gapped workstation.
     - Do NOT add the family to `--font-sans` (`:177`): a scoped rule changes nothing for any existing element.
     - Scope the rule under `html[data-skin="studio"]` like every studio.css rule, and keep DM Sans first in its stack (`"DM Sans", "IBM Plex Sans Devanagari", ui-sans-serif, system-ui, …`, the rest of `--font-sans`): the face's `unicode-range` is Devanagari only, so Latin figures and names inside a `hi` element keep DM Sans, and a person who picks Hindi as screen language (`<html lang="hi">`, see "Posture") keeps the shipped Latin face across the shell.
     - Logical properties only. `rtl-css-check.mjs` stays strict and `rtl-css-baseline.json` stays empty.
     - `airgap_check.py` FONTS then counts them as referenced.
   - (b) **Browser suite** `frontend/e2e/hindi_docs_ui.mjs`. It runs on `e2e_hindi_documents.py --ui-fixture` / `--ui-restore` (the `e2e_bilingual_documents.py:683-713` shape) and checks:
     - the preview's `div[lang="hi"][dir="ltr"]` columns;
     - the `hi` editor is `lang=hi dir=ltr` and computes ltr;
     - the screen shell stays ltr.
     `arabic_docs_ui.mjs` and `rtl_ltr_parity.mjs` are unchanged and re-run green.

**Docs** (lane f writes these; CLAUDE.md is proposed only).
- **`docs/ARABIC-RTL.md`.**
  - §5 "Opting in": the layout follows the language's direction when its script has a bundled print face.
  - A new §5a "Left-to-right document languages (U3)": the face rule; Hindi shipped inactive; the direction pinned on the document; isolation kept; charges English only; how a bank activates Hindi (the order in item 8 §4–§5), and that an active LANGUAGE/hi also lists Hindi in the account menu over English screens (decision 7).
  - §7: Hindi screens and notices are not offered.
  - §8: `e2e_hindi_documents`.
- **`docs/DEPLOYMENT-AIR-GAPPED.md:35`** (the Fonts row): IBM Plex Sans Devanagari, and "a bilingual document's print page embeds its second language's face".
- **`docs/UI-CONTRACT.md:376-378`** (10A.5): one sentence. The Devanagari face is bundled and applies only to a `lang="hi"` document column (screen bidi unchanged).
- **Handoff** `docs/handoff/u3-lane-f.md` §1–§9.

**Shared files: lane f's anchors** (verbatim; see "Coordination" in the common brief).
- `scripts/run_regression.py`: after `("e2e_charges_schedule", …` (`:301`), before `("e2e_language_default_switch", …` (`:302`), plus the `e2e_base_posture` description (`:313`).
- `PrintService.java:391-393`: one call only, the `faceCss` argument at `:392` (U2 lane f owned this file in U2).
- `scripts/e2e_bilingual_documents.py`: the docstring's section 2 (`:17-18`) and `:422-435` only.
- `scripts/e2e_base_posture.py` (U1a's): one check after `:327`, and the docstring line `:26`.
- `frontend/src/assets/fonts/fonts-manifest.json`: append at the end of `files`.
- `sbom/helix-frontend.cdx.json`: regenerated. The integrator regenerates once at the merge if any other lane moved `package-lock.json`.
- `decision-service/pom.xml:78-96`.
- `docs/ARABIC-RTL.md`, `docs/DEPLOYMENT-AIR-GAPPED.md:35`, `docs/UI-CONTRACT.md:376-378`.
- `frontend/src/studio.css` after `:143` (Tier 4 only).
- Proposed as lane f's alone in U3: `LanguageMasterValidator.java`, `DocGenService.java`, `ClauseTexts.java` (a comment), `PrintFonts.java`, `DocGen.tsx`, helix-common `lang/PrintFaces.java` (new), `HindiDocumentsSeeder.java` (new), `doc-clause-text-hi.json` (new), `docgen_golden_ar_bilingual.json` (new), `e2e_hindi_documents.py` (new), `hindi_docs_ui.mjs` (new).

**Do NOT edit:**
- **Files no lane edits:** `CLAUDE.md` (text below), `MasterSeeder.java`, `LanguageSeeder.java`, `DocumentLanguageSeeder.java` (call `records`, never change it), `DecisionService.java`, `MasterDataService.java`, `PromptNormaliser.java`, `TranslationGlossary.java`, the root `pom.xml`, any `application.yml`, `.github/workflows/*`.
- **Arabic and shipped-language artefacts:** `doc-clause-text-ar.json`, `doc-clause-text-en.json`, `doc-clause-text-charges-en.json`, `ui-translation-ar.json`, `ShippedLanguage.java`, `LanguageDetector.java`, `ChargesClauseTable.java`.
- **Goldens:** `scripts/fixtures/docgen_golden_en.json`, `docgen_golden_charges_en.json`.
- **Other suites:** `e2e_charges_schedule.py`, `e2e_arabic_rtl.py`, `e2e_arabic_notices.py`, `e2e_language_default_switch.py`, `e2e_reason_text_languages.py`, `e2e_airgap_check.py`.
- **Browser suites and fixtures:** `frontend/e2e/arabic_docs_ui.mjs`, `arabic_rtl_ui.mjs`, `rtl_ltr_parity.mjs` and `fixtures/rtl-ltr-parity.json`.
- **Frontend shared code:** `i18n-rules.ts`, `i18n.ts`, `ui.tsx`, `table-export.ts`, `frontend/package.json` / `package-lock.json` (no npm dependency).
- **U2 lane a's files:** DealSelector, DoaRouter, StageWhen, `WorkItemService.java`, `WorkflowEngine.java`, `WorkflowMasterClient.java`, ThemeMDatasets, DoaMatrixValidator, FacilityAmendmentService, ServicingAmendmentService, helix-common `org/`, UpstreamClient `LoanApplicationRefDto`, OrgStructureValidator.
- **U2 lane d's files:** `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`, the PAN_VERIFY / CKYC domain data.
- **The FinExtract ICON template.**

**Mutation proofs** (each on the lane's own stack, reverted after):
- restore the hard-coded `dir="rtl"` in `pair` (§5 fails);
- drop the face rule from the validator (the `zx` probe in `e2e_bilingual_documents` §2 and the `zw` probe in `e2e_hindi_documents` §2 fail);
- drop the direction check from `PrintFaces.refusal` (the `zv` probe fails);
- put the renderer's face check back at the old `:1209` position, before the opted-record loop (§9c fails: a note and a fallback audit on a document that is silent English today);
- store `direction` / `script` for every document, the Arabic pair included (§3's `variables` comparison fails);
- return the Arabic faces for DEVANAGARI in `PrintFonts` (§7 fails);
- read the LANGUAGE record's current direction in `renderBilingual` instead of the pinned one, then flip LANGUAGE/hi to rtl with item 2b disabled (§6's re-render check fails);
- ship one `hi:` record with `active` absent (§1's "exactly 11" fails: the silent drop);
- leave LANGUAGE/hi active in the `finally` (`e2e_base_posture --live` fails);
- in `DocGen.tsx`, read `rtl` always (`hindi_docs_ui.mjs` fails; Tier 4).

**Decisions taken (conservative defaults).**
1. **A second column prints only in a bundled face.** LATIN and every other script with no face is refused (Q-f2).
2. **The face's direction must equal the LANGUAGE record's.** It is checked at draft, at render and, with 2b, on a LANGUAGE edit.
3. **Figure and value isolation (`<bdi>`) is kept in every second column, ltr included.** It is harmless and keeps one code path.
4. **Direction and script are pinned on the document at generation.** They are stored only off the legacy `(rtl, ARABIC)` pair, and absent reads rtl / ARABIC. Nothing is migrated.
5. **Western digits** (as the Arabic Q2).
6. **SANCTION_LETTER only.**
7. **No Hindi screen language, applicant notice or decline-reason text.** Screen bidi stays right to left only. No `hi:` UI catalogue is seeded; a bank that activates LANGUAGE/hi for documents will also see Hindi listed in the account menu (the LANGUAGE master's existing rule for every active language) and get English screens under `<html lang="hi">` if a person picks it. No "documents only" flag is added (no new key); this is stated in ARABIC-RTL.md §5a.
8. **Weights 400 and 700 only.**
9. **Nothing ships on.** No `in-force.d` file.
10. **A faceless language at render is English only with `languageNote` + `DOCUMENT_LANGUAGE_FALLBACK`** (today it is silent) — only when an ACTIVE DOCUMENT_LANGUAGE of that very language lists the template. A preferred language with no DOCUMENT_LANGUAGE of its own stays silent English, as today.
11. **The illustrative Hindi wording is written with the code and labelled so.** It is not a legal translation.
12. **The print page keeps `<html lang="en">`.**
13. **Charges stay English only,** by U2e's rule, inherited with no new code.
14. **The face table lives in helix-common,** read by config and decision. It requires a `clean` build.

**Open questions** (the owner answers; each has the default above).
- **Q-f1.** The plan's Q14 put Hindi on base with `hi` inactive. Should the Hindi content (the seeds) move to a client overlay instead? Default: on base, inactive. If yes, cut item 6 only.
- **Q-f2.** Should a LATIN-script second language print in the English column's system face? Default: no; refused.
- **Q-f3.** Devanagari digits in the Hindi column? Default: no.
- **Q-f4.** Should DOCUMENT_LANGUAGE/hi list templates beyond the sanction letter? Default: no.
- **Q-f5.** Should Marathi or Nepali (also DEVANAGARI) be seeded? Default: no. After this lane each is configuration only: a LANGUAGE record, the texts, and a DOCUMENT_LANGUAGE.

**Proposed CLAUDE.md text** (handoff §9). In "Customer documents are governed text" (`CLAUDE.md:950-959`), replace "(right-to-left languages only; shipped `ar` inactive)" with:

> (either direction, but only for a language whose script has a bundled print face of that direction — helix-common `PrintFaces`: ARABIC rtl, DEVANAGARI ltr; the direction and script are pinned on the document, absent = rtl / ARABIC; shipped `ar` and `hi` inactive)

Also append to "**Fonts.**" (`:930`):

> a print face is added to `PrintFaces`, the decision-service pom includes and the manifest together

**Verification.**
- **Build:** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`. `clean` is required: helix-common changed. Check that PrintFaces is deployed with the `unzip -p … | javap` recipe on `config-service.jar` and `decision-service.jar`.
- **Regression:** a fresh `HELIX_DATA_DIR`, `run-all.sh`, then the full `run_regression.py`. `e2e_bilingual_documents`, `e2e_charges_schedule`, `e2e_hindi_documents`, `e2e_language_default_switch`, `e2e_arabic_rtl`, `e2e_arabic_notices` and `e2e_base_posture` (static and `--live`) must all be green.
- **Frontend:** `npm ci`, `tsc`, `vite build`, the strict ui-contract lint, the selftests, and the browser suites `arabic_docs_ui.mjs`, `rtl_ltr_parity.mjs`, `arabic_rtl_ui.mjs` (and `hindi_docs_ui.mjs` if shipped).
- **Static guards:** `check_client_content.py`, `check_migration_parity.py` (nothing new), `airgap_check.py`, `e2e_airgap_check.py`, `check_pinned_supply_chain.py`, `check_http_client_timeouts.py`.
- **Proofs:** the mutation proofs above.
- **Report:** in handoff §5, say plainly what did not run and why.

**Verification notes** (adversarial check of this brief against the U2 integration tree at `e280987e`; every cited file:line was opened).
1. **Regression in item 3 (fixed).** The draft replaced the renderer's rtl filter at its own position (`DocGenService.java:1209-1214`), which runs BEFORE the loop that finds the opted DOCUMENT_LANGUAGE record (`:1215-1221`). A counterparty preferring any active non-shipped language with no DOCUMENT_LANGUAGE of its own (a LATIN `fr`, the `zy` / `zz` probes) would have gained a `languageNote` and a `DOCUMENT_LANGUAGE_FALLBACK` on a document that is silent English today. The check now runs inside the loop, only for the opted record; `DocLanguage` carries `notBilingual`; §9c and a mutation proof pin the silent case.
2. **DocGen hint (fixed).** The draft shortened the `:389` hint under ltr. Its exact text is a key of the shipped `ar:docgen` catalogue (`ui-translation-ar.json:367`); a new text would be an uncatalogued string, and extending a shipped namespace is forbidden. It now stays byte-identical in both directions.
3. **§4 English comparison (fixed).** `docgen_golden_en.json` numbers its tokens over the capture's own name / reference lists (it holds `<REF4>`), and a hostile legal name is HTML-escaped in the html, so the draft's "equals the golden through `normalise`" could not hold on this suite's deal. §4 now compares with the same deal's English letter from §0; the golden stays `e2e_bilingual_documents` §1's proof.
4. **Arabic golden capture / compare (fixed).** Both now call one `arabic_letter` helper with the same name / reference lists in the same order, on a plain tag (`make_cp` builds `registrationNo` from the tag's first six characters). The hostile borrower moved to a `{"borrower": …}` variable (`e2e_bilingual_documents.py:526-531`).
5. **`zv` probe (fixed).** (rtl, DEVANAGARI) needed the Tier 2 face to reach the direction check. Tier 1 now uses (ltr, ARABIC); the Devanagari variant is added with Tier 2.
6. **Item 2b ordering in the suite (fixed).** §2 asserted 2b "after §5"; moved into §5. 2b is re-run at approval under `master-records/all` (`MasterDataService.java:160`, `:177`), so it needs no new lock; stated.
7. **Posture class (fixed).** LANGUAGE/hi has no `illustrative` key, so it classes SHIPPED_OFF, not ILLUSTRATIVE; still not in force, still no `in-force.d` file. The `e2e_base_posture.py` docstring (`:26`) is added to the anchors (and to the common brief's co-edit row).
8. **Screen-language side effect (documented).** An ACTIVE LANGUAGE/hi is listed in the account menu over English screens (`<html lang="hi">`, no catalogue). It is existing LANGUAGE behaviour; now stated in "Posture", decision 7 and ARABIC-RTL.md §5a. Tier 4's `[lang="hi"]` rule keeps DM Sans first and is scoped under `html[data-skin="studio"]`.
9. **Anchors corrected:** `PrintService.java:391-393` (was `:390-392`; also in the common brief and the co-edits file), `PrintFonts.unavailable` `:111-116`, `renderBilingual` `:1309-1364`, `studio.css` Arabic block `:113-143` (insert after `:143`, not `:141`, which is inside the 700 face), the bilingual suite's docstring `:1-39` (section 2 at `:17-18`), `build_sbom.py:71-100`. `secondLanguage` is widened rather than aliased.
10. **Charges probe (tightened).** The `ZZ_HI_*` schedule is scoped by `when` to the suite's deal; `e2e_charges_schedule`'s `retire_all_probes` (`:134`) also retires leftovers, but the suite does not rely on it.
11. **Verified as stated:** seeder order 49 free (in use 20–37, 40, 42, 43, 60; U2 reserved 38, 41); block 510–519 unused and above every floor; `DEVANAGARI` / `TAMIL` in `LanguageDetector.scripts()`; probe codes `zx` `zz` `zy` `qx` `qy` `qz` in use and `zw` / `zv` free; no collision for the new names; the font tarball's sha512 and the three sha256 values; `airgap_check.py` FONTS and `build_sbom.py` data-driven; the `run_regression.py` anchors (`:301`, `:302`, `:313`); the validator's position before the title / label script checks (`:535`, `:541`) is load-bearing for the probes; no U2a / U2d file, no migration, no model call, no new outbound path, no new human gate.
12. **Residual risks:** the font may not be fetchable at build time (Tier 2 cut path is written); the illustrative Hindi wording is not a legal translation; the "not asserted live" paths (503 `PRINT_FONT_UNAVAILABLE`, 502 `DOCUMENT_LANGUAGE_UNREADABLE`, and §9b when 2b ships) stay unproved live.
