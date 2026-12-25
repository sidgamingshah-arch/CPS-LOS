# Arabic and right to left (Theme O)

Helix can show its screens in Arabic, right to left, tell an applicant about a decision or a servicing event in
Arabic, and print a customer-facing document side by side in English and Arabic. Week 3 delivered the shell, the
navigation, onboarding's form, the Deal Pipeline's headers and the applicant decision notices. Week 4 adds:
- governed bilingual documents (section 5);
- the default-language switch (section 6);
- Arabic servicing notices (section 3);
- every stylesheet in logical properties (section 2);
- the vendored fonts in the SBOM (section 4);
- three more screen namespaces (section 1).

Everything else stays in English until a translator adds it. Two things are kept apart throughout: the SHIPPED
language (`en`, the code's own text, fixed in code) and the governed DEFAULT (the `LANGUAGE` record with
`default: true`, moved only by the switch in section 6). Every rule below acts only when the language in play is not
the shipped `en`. With `en` as the default and no language chosen, every screen, export, notice and document is what
it was, byte for byte.

## 1. What a bank configures

| Master (maker-checker) | Key | Payload | Rules (`LanguageMasterValidator`) |
|---|---|---|---|
| `LANGUAGE` | ISO 639-1, lower case (`en`, `ar`) | `label`, `nativeLabel`, `direction` `ltr`/`rtl`, `script`, `default`, `active` | exactly one ACTIVE default, which cannot be retired; the script is one `LanguageDetector` reads. Not the E3 `TRANSLATION_LANGUAGE` list. |
| `UI_TRANSLATION` | `<language>:<namespace>` | `language`, `namespace`, `entries` {English text → translation}, `illustrative` | an active language other than the shipped `en` (whichever is the default); ≤ 500 entries; key and text ≤ 200 characters; no `<`, `>` or `{{`; each text in the language's script unless it equals its key (an acronym kept as is); a source text translated once per language across active records |
| `EMAIL_TEMPLATE` `<EVENT>_APPLICANT_<LANG>` | e.g. `LIFECYCLE_DECLINED_APPLICANT_AR` | `subject`, `body` | a governed language other than the shipped `en` (active, or retired so its wording can still be corrected); only the applicant variables (`LifecycleNoticeService.APPLICANT_VARS`) and `channel`; no markup; in the language's script |
| `DECLINE_REASON` | the reason code | adds optional `customerTexts` {`<lang>`: text} | an active language other than the shipped `en` (its text is `customerText`), its script, ≤ 400 characters, no markup (`ReasonCodes`, `DecisioningMasterValidator`) |
| `APPLICANT_CHANNEL_PREFERENCE` | the counterparty reference | adds optional `language` | an active language; empty = the governed default (`NotificationGovernanceValidator`) |
| `DOC_CLAUSE_TEXT` (week 4) | `<language>:<clauseKey>` | `language`, `clauseKey`, `title?`, `variants` [{`requires`, `body`}], `labels?` (the facilities table's), `illustrative`, `active` | the language governed; the body ≤ 4000 characters with only the closed placeholder set (`{{borrower}}`, `{{currency}}`, `{{amount}}`, `{{tenorMonths}}`, `{{grade}}`, `{{rate}}`, `{{raroc}}`, `{{jurisdiction}}`, `{{facilitiesTable}}`, `{{conditionsList}}`); no markup; a non-shipped text in its language's script; a non-shipped `approved_facilities` states `labels` (the table's headers); global: a record with a jurisdiction is refused; the `en` record of a clause a template names cannot be retired (a template naming no clauses names the default list, `DocTemplateClauses.DEFAULT`) |
| `DOCUMENT_LANGUAGE` (week 4) | the language code it opts in | `language`, `templates` {`<TEMPLATE_KEY>`: {`title`}}, `labels` (borrower, amount, tenor, months, footerTemplate, footerModel, governingNote), `illustrative`, `active` | never the shipped language; global (a jurisdiction is refused); every template an ACTIVE `DOC_TEMPLATE_MASTER`; ACTIVE only while every clause of every listed template has an ACTIVE, jurisdiction-free text in that language |
| `TNC_MASTER` (week 4 key) | the clause | adds optional `texts` {`<lang>`: {`title?`, `body`}} | validated only when present: a governed non-shipped language, its script, no markup |

Shipped: `en` (default) and `ar` (rtl, ARABIC). The `ar` namespaces are seeded from the one resource
`config-service/src/main/resources/i18n/ui-translation-ar.json`:
- week 3: `shell`, `common`, `onboarding`, `pipeline`;
- week 4: `workspace` (My Workspace and the Deal Workspace), `case` (the case frame) and `docgen` (Document
  Generation);
- U2: `committee` (Committee Meetings).

The `_AR` applicant templates: approved, conditionally approved and declined (week 3); withdrawn, disbursed, closed and
settled (week 4). Also seeded: `customerTexts.ar` on the eight seeded decline reasons, and the clause texts (section 5).
**All of it is `illustrative: true`**: machine-quality wording for the demonstration, to be replaced or confirmed by
the bank's translators. No model wrote or suggested any of it. `LanguageSeeder` and `DocumentLanguageSeeder` seed each
record only if absent, and validate a record only when they are about to insert it: a record already delivered is
governed data and is not re-checked at boot (after a switch, the shipped `LANGUAGE/en` with `default: true` would fail
the one-default rule and log a false error).

A NEW namespace is the only way to add screens: a shipped namespace is never extended, because `seedIfAbsent` would
not reach a deployment that already holds it. Each namespace holds at most 500 entries, only texts that reach a
`term()` label point, and no text that another namespace holds. `npm run i18n:selftest` fails a text held twice, and
a pinned label (`frontend/scripts/i18n-pinned-labels.json`, one group per namespace) with no Arabic.

An existing deployment's `DECLINE_REASON` records keep what they hold: the seeder does not rewrite a record, so
`customerTexts.ar` reaches them only through Master Data. Until then an Arabic decline falls back to the shipped
language, English (section 3), and says so.

## 2. The screens

- `term()` (`frontend/src/nomenclature.ts`) is NOMENCLATURE, then an exact whole-text lookup (`i18n-rules.ts`): the
  renamed text, then the shipped one, else the renamed English. In the shipped `en` nothing is looked up, whether or
  not it is the default; any other language shown — the person's choice, or the governed default after a switch — is
  looked up in its catalogue.
- The person picks a language in the account menu. It is their own preference
  (`GET/PUT /config/api/preferences/me`, table `user_preferences`), read at sign-in, so it follows them to another
  browser. PUT needs a named person (no X-Actor 400, a service or AI principal 403, an inactive language 400 naming the
  active ones), takes `KeyedLock("user-preference", actor)` first and is audited `USER_LANGUAGE_SET`.
- Right to left: `<html lang dir>` from the record, logical CSS, one mirrored glyph class, bidi isolation of figures,
  `:lang(ar)` type resets and the bundled IBM Plex Sans Arabic (UI-CONTRACT §10A has the rules).
- **Every stylesheet is logical (week 4).** `npm run rtl:selftest` reads every `*.css` under `frontend/src` (a new sheet
  is strict the day it lands): a physical left / right declaration fails unless its line says `/* rtl-ok: <why> */`.
  The deliberate ones are edge fades and scroll shadows with a `[dir="rtl"]` mirror beside them (`.table-scroll`,
  `.wb-tabs-row`, the stage bar in `case-frame.css`). `frontend/scripts/rtl-css-baseline.json` is empty: a sheet
  listed there is still strict, and the check fails, naming the sheet, while the baseline lists any entry.
- **Left to right is unchanged.** `frontend/e2e/rtl_ltr_parity.mjs` was captured at the cut, before any conversion,
  over 40 screens (`fixtures/rtl-ltr-parity.json`). It shows that each converted selector it can find computes the
  same physical values under ltr, byte for byte. It also shows, on the same page with `dir` flipped, that the rtl page
  is the mirror. Selectors that match nothing on those screens are reported, not asserted.
- Exports under right to left: the print page is `dir="rtl"` with every figure cell isolated left to right
  (`<bdi dir="ltr">`, so "-1234.5" prints as on screen) and every text cell `dir="auto"`, the `.xlsx` sheets
  `rightToLeft="1"`, the CSV starts with a UTF-8 BOM so Excel reads Arabic. Outside right to left each is unchanged.

## 3. Applicant notices

The applicant leg of a lifecycle notice is decided against a language: the counterparty's preference, else the governed
default. When that is the shipped `en`, the leg is the code's own `<EVENT>_APPLICANT` template, as before week 4. Any
other language is used through `<EVENT>_APPLICANT_<LANG>` only when all three hold: it is an active language, that
template resolves, and every reason code on the decision states `customerTexts.<lang>` (joined with the Arabic
semicolon `؛ `). Otherwise the leg falls back to the SHIPPED language — the unsuffixed English `<EVENT>_APPLICANT`
template, whatever the default is — the row's `applicantOutcome` gains `; language fallback: <why>; language: en` and
`LIFECYCLE_NOTICE_LANGUAGE_FALLBACK` is stamped (engine): "the applicant was told in the shipped language (en) — <why>".
The
choice is made once, in `resolve()`, and carried on the plan, so a retry or a released hold (H.4) sends the same words.
An unreadable LANGUAGE master throws, so the notice is retried, never sent in a guessed language. The internal notice,
the dedupe keys and the H.4 applicant hold are unchanged.

**Servicing notices (week 4).** The same rule covers every lifecycle event whose applicant leg a route enables:
withdrawn, disbursed, relationship closed and facility settled each have an illustrative `_AR` template. An event with
no `_AR` template falls back to the shipped English and says so (`; language fallback: …; language: en`). The leg
language is decided against the GOVERNED default (`NoticeMasterReader.defaultLanguageCode()`, which throws when
unreadable), so after a switch (section 6) a person with no preference is written to in the new default, and a leg
that cannot be built in it goes in English, recorded as English. The shipped `en` always renders the code's own
`<EVENT>_APPLICANT` template, never a `_EN` one.

## 4. Air-gapped

The Arabic face is vendored (`frontend/src/assets/fonts/ibm-plex-sans-arabic-arabic-{400,500,600,700}-normal.woff2`,
with its OFL text) and listed in `fonts-manifest.json` with family, weight, subset, licence, source, version and sha256,
beside DM Sans and Manrope (their versions NOT STATED). `scripts/airgap_check.py` FONTS fails a remote `@font-face`
src (in a stylesheet or an inline `<style>` of `index.html`), any `@import` of an absolute URL, any `<link>` in
`index.html` that fetches a stylesheet or a font from an absolute URL (whatever its host), an unlisted or unlicensed file
and a hash mismatch (`--frontend-src` checks another copy and the `index.html` beside it).

**SBOM (week 4).** `scripts/build_sbom.py` lists each manifest entry in `sbom/helix-frontend.cdx.json` as a CycloneDX
`file` component: name, SHA-256, licence by name, source, and a version only where the manifest states one (NOT STATED
is left out, never guessed). `scripts/e2e_airgap_check.py` §4 recomputes each hash from the bytes.

**Print pages.** A bilingual document's print page embeds the Arabic face it needs as a `data:` URI. Its nonce
Content-Security-Policy allows `font-src data:` and nothing else, so nothing is fetched. The English print page is
unchanged.

## 5. Bilingual customer documents (week 4)

A customer-facing document's text is governed data, not Java strings. The ENGLISH text of every clause is a
`DOC_CLAUSE_TEXT` record `en:<clauseKey>`, byte-identical to what `DocGenService` rendered before week 4
(`scripts/fixtures/docgen_golden_en.json`, captured at the cut, is the proof). The Arabic of the eleven sanction-letter
clauses is `ar:<clauseKey>`, illustrative.

- **Opting in.** A document is bilingual only when an ACTIVE `DOCUMENT_LANGUAGE` record with `active: true` lists its
  template. As shipped, `DOCUMENT_LANGUAGE/ar` lists SANCTION_LETTER and is `active: false`, so every document is
  English only. The language is then the counterparty's `APPLICANT_CHANNEL_PREFERENCE.language`, else the governed
  default. If that is the shipped `en`, a language not active, or one the record does not list, the document is
  English only. The layout follows the language (U3, §5a): the second column is written in the LANGUAGE record's
  direction, but only when its script has a bundled print face of that direction.
- **Rendering.** `ClauseTexts` picks the first variant whose `requires` are present, escapes, applies `**bold**`, then
  substitutes the placeholders in one pass. Each placeholder is the helper the Java renderer used, with the same
  absent-value default. In the Arabic column every figure is `<bdi dir="ltr">` (Western digits) and every data value
  (legal name, codes, condition titles) is `<bdi>`, quoted verbatim, never translated. The two columns sit side by side.
- **What the document records.** `generated_documents.languages` (["en","ar"]) and `language_note`. When a clause has
  no Arabic, the document is generated in English only, the note says which clauses lacked it, and a notification
  says so. An English document's JSON gains no key.
- **Editing.** Clause surgery edits one language at a time (`POST /decision/api/docs/{id}/clauses/{ref}/edit`
  `{text, language?, title?}`). Editing the English marks the Arabic counterpart TO REVIEW, and the screen shows
  "Arabic text to review" on that clause. Confirm-lock is 409 `BILINGUAL_TEXT_INCOMPLETE`, naming the clauses, while any
  clause's second text is stale or missing.
- **Formats.** A bilingual document prints to PDF only. Word / Excel are 409 `BILINGUAL_FORMAT_NOT_SUPPORTED`, and the
  screen disables them with that reason.
- **Failure.** An unreadable master or counterparty is 502 `DOCUMENT_LANGUAGE_UNREADABLE`, and nothing is saved.
- **Provenance.** Generation stays SYSTEM / engine: no model reads or writes a clause text, and the screen's
  `GovFlow lane="det"` is unchanged.

## 5a. Left-to-right document languages (U3)

- **The face rule.** A second column prints only in a face the platform bundles (helix-common `PrintFaces`: ARABIC
  right to left, DEVANAGARI left to right), and only when the LANGUAGE record's `direction` is the face's. A
  `DOCUMENT_LANGUAGE` record for any other script (LATIN included) or direction is refused 400 at draft and at
  approval. While a `DOCUMENT_LANGUAGE` is active, its LANGUAGE cannot be edited to a script or direction the face
  cannot set (400 naming the document language: retire it first). Should a renderer meet one anyway, that language's
  documents are English only, with `languageNote` and `DOCUMENT_LANGUAGE_FALLBACK` saying why. A preferred language with
  no `DOCUMENT_LANGUAGE` of its own stays silent English, as before.
- **Upgrading over a record the face rule would refuse.** Before U3 any right-to-left language could be opted in,
  whatever its script. Such an ACTIVE `DOCUMENT_LANGUAGE` (for example an rtl language recorded in LATIN) prints English
  only after the upgrade, and its LANGUAGE cannot be edited while it is active. Retiring it is always accepted (the face
  check is skipped only for the retirement of an ACTIVE record); then correct or retire its LANGUAGE. Re-activating it
  is refused until its LANGUAGE has a bundled face of its direction.
- **Hindi, shipped inactive.** `LANGUAGE/hi` (ltr, DEVANAGARI), the eleven sanction-letter clauses as `hi:<clauseKey>`
  and `DOCUMENT_LANGUAGE/hi` listing SANCTION_LETTER are all seeded `active: false`; the texts are illustrative
  placeholder wording, not a legal translation, for the bank's translators to replace under maker-checker. Figures are
  Western digits.
- **Pinned on the document.** The column's direction and script are stored in `variables.documentTexts.<lang>` at
  generation, only off the legacy (rtl, ARABIC) pair: an Arabic document's JSON is unchanged, and an absent value reads
  rtl / ARABIC. A re-render (clause surgery) keeps the direction it was generated under; the print page embeds the
  pinned script's face (IBM Plex Sans Devanagari 400 / 700 for Hindi) as `data:` under the same nonce CSP.
- **On screen.** Elements marked `lang="hi"` (the DocGen clause titles and editor, and Hindi's own name in the account
  menu) use the bundled Devanagari face after DM Sans; the DocGen preview frame carries a copy of it for a Hindi
  document (and of the Arabic face for an Arabic one).
- **Isolation kept.** Figures sit in `<bdi dir="ltr">` and values in `<bdi>` in every second column, left to right too.
- **Charges stay English.** There is no `hi:charges_schedule` (refused, as for Arabic): a template naming
  `charges_schedule` is English only with the fallback stated.
- **How a bank switches Hindi documents on.** Activate `LANGUAGE/hi` (maker ≠ checker), then each `hi:` clause text,
  then `DOCUMENT_LANGUAGE/hi`; a counterparty preferring `hi` then gets the bilingual letter. An ACTIVE `LANGUAGE/hi`
  is also a screen language: the account menu lists Hindi, and a person who picks it gets the English screens under
  `<html lang="hi">` (no `hi:` catalogue is shipped). That is the LANGUAGE master's rule for every active language; no
  "documents only" flag exists.

## 6. The default-language switch (week 4)

"Exactly one active default" holds at every moment, so the default moves only through ONE approved act that rewrites
both `LANGUAGE` records together. A save of either record alone is still refused, and the refusal names the switch.

- `GET /config/api/languages/default-switch` returns the current default, each active language with its coverage
  (UI_TRANSLATION entries and namespaces, `_APPLICANT_<LANG>` templates present / missing, decline reasons with no
  customer text; `basis: SHIPPED` for `en`) and the switch history.
- `POST` `{to, reason}` (reason 10–500 characters) requests a switch. It needs a person holding
  `LANGUAGE_DEFAULT_SWITCH` (ACCESS_ADMIN, COMPLIANCE), and refuses with:
  - 409 `LANGUAGE_NOT_ACTIVE` / `LANGUAGE_ALREADY_DEFAULT`;
  - 409 `LANGUAGE_SWITCH_PENDING` (one pending switch at a time, a unique partial index on both migration lines);
  - 409 `LANGUAGE_SWITCH_PENDING_RECORDS` (either LANGUAGE record has a pending master edit).
- `/{id}/approve` is decided by a DIFFERENT person holding the same action (the requester gets 403). It refuses with
  409 `NOT_PENDING`, `STALE` (either record moved since the request) or `PENDING_RECORDS`. It then writes the two new
  ACTIVE versions under the master-records lock, validates both, and audits `LANGUAGE_DEFAULT_SWITCH_APPLIED`.
  `/{id}/reject` needs a comment of at least 10 characters.
- **What it changes.** A person with no language preference sees the new default at their next catalogue load. An
  applicant with no `language` is written to, and documented, in it. The shipped `en` is never retired and never
  translated: it is the code's own text, so switching back to `en` restores the shipped UI byte for byte.
- **Where.** Master Data › LANGUAGE carries the panel: current default, coverage, request form, the pending switch with
  approve / reject `GateButton`s showing the segregation-of-duties reason first, and the history.

## 7. Not yet
- Arabic-Indic digits, the Hijri calendar, an Arabic legal-name field.
- Hindi screens, Hindi applicant notices and Hindi decline-reason texts (U3 ships Hindi documents only); Devanagari
  digits; Hindi for any template other than the sanction letter.
- Screens beyond the shell, onboarding, the Deal Pipeline, My Workspace, the Deal Workspace, the case frame,
  Document Generation and Committee Meetings show English until a new namespace holds their texts. A text holding a
  live count (for example "Accepted (3)") cannot be translated whole: the screen would have to pass the label and the
  count separately.
- On those screens too, a text written outside a `term()` label point (JSX text, a Card / Notice title, a button, a
  placeholder) stays English even when a namespace holds it. `node frontend/scripts/i18n-unreached-texts.mjs` lists
  them per screen and component from the source; the week-4 list is in `docs/handoff/w4-lane-c.md` §11.
- Documents other than the sanction letter have English text only. A bank adds `ar:<clauseKey>` records and lists the
  template on `DOCUMENT_LANGUAGE/ar`.

## 8. Tests

- `scripts/e2e_arabic_rtl.py`: the masters, the preference, the notices, H.4, figures of record unchanged, no AI event;
  with `HELIX_I18N_UI=1` also the browser suite.
- `scripts/e2e_bilingual_documents.py` (week 4): the English golden, bilingual generation, clause surgery and the stale
  marker, the confirm and format refusals, the masters' validation, figures of record unchanged.
- `scripts/e2e_hindi_documents.py` (U3): the Hindi seeds, the face rule, the Arabic golden
  (`scripts/fixtures/docgen_golden_ar_bilingual.json`, captured at the U3 cut), the Hindi letter and its print face,
  the pinned direction, charges English only, the fallbacks, figures of record unchanged.
- `scripts/e2e_language_default_switch.py` (week 4): request / approve / reject, SoD, every 409, the single-record
  refusals, notices and documents after a switch, the restore.
- `scripts/e2e_arabic_notices.py` (week 4): the servicing notices in Arabic and their fallbacks.
- `frontend/e2e/arabic_rtl_ui.mjs`: stack-free harness; `--stack` for the live shell.
- `frontend/e2e/arabic_docs_ui.mjs` (week 4): the bilingual document screen and the switch panel, live.
- `frontend/e2e/rtl_ltr_parity.mjs` (week 4): ltr byte-identical to the cut, rtl the mirror.
- `npm run i18n:selftest`: the catalogue, the pinned groups, the rtl print page and the switched default.
- `npm run rtl:selftest`: every sheet strict, one fixture per kind of physical declaration.
- `scripts/e2e_airgap_check.py`: FONTS plants and the font SBOM components.
