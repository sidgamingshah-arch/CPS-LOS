# Arabic and right to left (Theme O)

Helix can show its screens in Arabic, right to left, and tell an applicant about a decision in Arabic. Week 3 delivers
one real path end to end: the shell and navigation, counterparty onboarding's form, the Deal Pipeline's headers and the
applicant decision notices. Everything else stays in English until a translator adds it, and nothing about the default
language changes: with no language chosen, every screen, export and notice is what it was, byte for byte.

## 1. What a bank configures

| Master (maker-checker) | Key | Payload | Rules (`LanguageMasterValidator`) |
|---|---|---|---|
| `LANGUAGE` | ISO 639-1, lower case (`en`, `ar`) | `label`, `nativeLabel`, `direction` `ltr`/`rtl`, `script`, `default`, `active` | exactly one ACTIVE default, which cannot be retired; the script is one `LanguageDetector` reads. Not the E3 `TRANSLATION_LANGUAGE` list. |
| `UI_TRANSLATION` | `<language>:<namespace>` | `language`, `namespace`, `entries` {English text → translation}, `illustrative` | an active non-default language; ≤ 500 entries; key and text ≤ 200 characters; no `<`, `>` or `{{`; each text in the language's script unless it equals its key (an acronym kept as is); a source text translated once per language across active records |
| `EMAIL_TEMPLATE` `<EVENT>_APPLICANT_<LANG>` | e.g. `LIFECYCLE_DECLINED_APPLICANT_AR` | `subject`, `body` | an active non-default language; only the applicant variables (`LifecycleNoticeService.APPLICANT_VARS`) and `channel`; no markup; in the language's script |
| `DECLINE_REASON` | the reason code | adds optional `customerTexts` {`<lang>`: text} | active non-default language, its script, ≤ 400 characters, no markup (`ReasonCodes`, `DecisioningMasterValidator`) |
| `APPLICANT_CHANNEL_PREFERENCE` | the counterparty reference | adds optional `language` | an active language; empty = the default (`NotificationGovernanceValidator`) |

Shipped: `en` (default) and `ar` (rtl, ARABIC); four `ar` namespaces — `shell`, `common`, `onboarding`, `pipeline` —
seeded from the one resource `config-service/src/main/resources/i18n/ui-translation-ar.json`; the three `_AR`
applicant templates (approved, conditionally approved, declined); `customerTexts.ar` on the eight seeded decline
reasons. **All of it is `illustrative: true`**: machine-quality wording for the demonstration, to be replaced or
confirmed by the bank's translators. `LanguageSeeder` seeds each record only if absent and validates it first.

An existing deployment's `DECLINE_REASON` records keep what they hold: the seeder does not rewrite a record, so
`customerTexts.ar` reaches them only through Master Data. Until then an Arabic decline falls back to the default
language (section 3), and says so.

## 2. The screens

- `term()` (`frontend/src/nomenclature.ts`) is NOMENCLATURE, then an exact whole-text lookup (`i18n-rules.ts`): the
  renamed text, then the shipped one, else the renamed English. In the default language nothing is looked up.
- The person picks a language in the account menu. It is their own preference
  (`GET/PUT /config/api/preferences/me`, table `user_preferences`), read at sign-in, so it follows them to another
  browser. PUT needs a named person (no X-Actor 400, a service or AI principal 403, an inactive language 400 naming the
  active ones), takes `KeyedLock("user-preference", actor)` first and is audited `USER_LANGUAGE_SET`.
- Right to left: `<html lang dir>` from the record, logical CSS, one mirrored glyph class, bidi isolation of figures,
  `:lang(ar)` type resets and the bundled IBM Plex Sans Arabic (UI-CONTRACT §10A has the rules).
- Exports under right to left: the print page is `dir="rtl"` with every figure cell isolated left to right
  (`<bdi dir="ltr">`, so "-1234.5" prints as on screen) and every text cell `dir="auto"`, the `.xlsx` sheets
  `rightToLeft="1"`, the CSV starts with a UTF-8 BOM so Excel reads Arabic. In the default language each is unchanged.

## 3. Applicant notices

The applicant leg of a lifecycle notice uses `<EVENT>_APPLICANT_<LANG>` only when all three hold: the counterparty's
preference names a non-default language, that template resolves, and every reason code on the decision states
`customerTexts.<lang>` (joined with the Arabic semicolon `؛ `). Otherwise the default language is used, the row's
`applicantOutcome` gains `; language fallback: <why>` and `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK` is stamped (engine). The
choice is made once, in `resolve()`, and carried on the plan, so a retry or a released hold (H.4) sends the same words.
An unreadable LANGUAGE master throws, so the notice is retried, never sent in a guessed language. The internal notice,
the dedupe keys and the H.4 applicant hold are unchanged.

## 4. Air-gapped

The Arabic face is vendored (`frontend/src/assets/fonts/ibm-plex-sans-arabic-arabic-{400,500,600,700}-normal.woff2`,
with its OFL text) and listed in `fonts-manifest.json` with family, weight, subset, licence, source, version and sha256,
beside DM Sans and Manrope (their versions NOT STATED). `scripts/airgap_check.py` FONTS fails a remote `@font-face`
src (in a stylesheet or an inline `<style>` of `index.html`), any `@import` of an absolute URL, any `<link>` in
`index.html` that fetches a stylesheet or a font from an absolute URL (whatever its host), an unlisted or unlicensed file
and a hash mismatch (`--frontend-src` checks another copy and the `index.html` beside it).

## 5. Not in week 3
- **Moving the default language off `en`.** "Exactly one active default" is checked per record against what is
  active now, so neither half of a switch (the new default first, or the old one first) passes on its own, and the
  master engine has no act that changes two records at once. Week 3 ships one default, `en` (owner question 5); a
  switch needs an atomic two-record act in the master engine (a shared file), proposed for week 4.

- **Customer-facing documents** (the sanction letter, the term sheet): their clause bodies are Java strings in
  decision-service, not governed text, and the print page's Content-Security-Policy loads no font face — an Arabic
  letter would print in a fallback face with no way to govern its wording. Week 4, with owner question 4.
- Screens beyond the shell, onboarding's form and the Deal Pipeline's headers: they show English until the catalogue
  holds their texts (`npm run i18n:selftest` reports a navigation label added later).
- Arabic-Indic digits, the Hijri calendar, an Arabic legal-name field.

**Week 4 list** (what week 3 deliberately left):
- **The remaining physical declarations in `styles.css`**: the 54 entries (selector + property) of
  `frontend/scripts/rtl-css-baseline.json`. `npm run rtl:selftest` fails a new one and reports an entry no longer found,
  so the list only shrinks. Ten of them (four-value shorthands and horizontal gradients) joined when the check began
  reading those; the shell ones to convert first are `.user-menu-btn` (padding), `.wb-tabs-row` (the phone fade, which
  needs a `[dir="rtl"]` mirror like the stage bar's in `case-frame.css`) and `.nav-panel-head` (overridden by the
  Studio skin's own rule, which is logical).
- **The sheets not converted** (the check does not read them): `frontend/src/config-value-editor.css`,
  `frontend/src/pages/hub-layout.css`, `frontend/src/pages/hub-post.css`, `frontend/src/pages/hub-pre.css`.
- **The vendored fonts in the SBOM**: the faces in `frontend/src/assets/fonts/fonts-manifest.json` are not listed in
  `sbom/` (`scripts/build_sbom.py` is unchanged in week 3); `airgap_check.py` FONTS is what checks them today.
- Documents and digits / calendar, above.

## 6. Tests

`scripts/e2e_arabic_rtl.py` (the masters, the preference, the notices, H.4, figures of record unchanged, no AI event;
with `HELIX_I18N_UI=1` also the browser suite), `frontend/e2e/arabic_rtl_ui.mjs` (stack-free harness; `--stack` for the
live shell), `npm run i18n:selftest` (also the rtl print page), `npm run rtl:selftest` (one fixture per kind of physical
declaration), `scripts/e2e_airgap_check.py` (FONTS plants).
