# Week 3 · lane c — Theme O: Arabic and right to left

Branch `claude/bdb-w3-c-arabic-rtl`, cut from `5d5377f`. Migration block 230–239; one version used: config `V2.230`.
One path is real end to end: the shell and navigation, counterparty onboarding's form and the Deal Pipeline headers
are in Arabic and laid out right to left, and the applicant decision notices are sent in Arabic. The default language
is unchanged byte for byte: the browser suite proves the markup is identical, and every existing suite passes.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| `LANGUAGE` master | config `LanguageMasterValidator` (wired after `reportSchedules` in `MasterController.gate`), `LanguageSeeder` | Key: ISO 639-1 in lower case. Payload: `label`, `nativeLabel`, `direction` ltr / rtl, `script` (one `LanguageDetector.scripts()` reads), `default`, `active`. Exactly one ACTIVE default, and it cannot be retired; checked at submit and again at approval under the master lock (G1). Seeded `en` (default, ltr) and `ar` (rtl, ARABIC). It is separate from `TRANSLATION_LANGUAGE`. |
| `UI_TRANSLATION` master | the same validator; seeded from the one resource `config-service/src/main/resources/i18n/ui-translation-ar.json` | Key `<lang>:<namespace>`. Refused: a language that is not an active non-default one (a retirement, `active: false`, may name a retired language; its script is still checked); more than 500 entries; a key or text over 200 characters; `<`, `>` or `{{`; a text not in the language's script unless it equals its key; a source text that another active record of the same language already holds (checked again at approval under the master lock, so two pending records cannot both activate it). Seeded `ar:shell` (151 entries: every navigation, workbench and stage label, plus the shell strings), `ar:common` (4), `ar:onboarding` (14), `ar:pipeline` (5). All are `illustrative: true`. |
| Applicant wording | helix-common `ReasonCodes`, `NoticeMasterReader`; config `DecisioningMasterValidator`, `NotificationGovernanceValidator` (now constructor-injected with MasterDataService), `DecisioningSeeder`, `LanguageSeeder` | `DECLINE_REASON.customerTexts` {lang: text}: shape-checked in helix-common, and the language must be active, non-default and in its own script (retiring a reason code may name a retired language). `APPLICANT_CHANNEL_PREFERENCE.language` is optional and must be an active language. `*_APPLICANT_<LANG>` EMAIL_TEMPLATEs may use only the applicant variables and must be in the language's script; the language may be retired (the resolver ignores `active`, so the body is still checked). Seeded: the three `_AR` templates (approved, conditionally approved, declined), plus `customerTexts.ar` on the eight seeded decline reasons. |
| Language-aware notices | helix-common `LifecycleNoticeService` (`legLanguage`, `Plan.legLanguage`, `APPLICANT_VARS` public) | The applicant leg uses `<EVENT>_APPLICANT_<LANG>` only when all three hold: the preference names a non-default language, the template resolves, and every reason code states `customerTexts.<lang>` (joined with `؛ `). Otherwise it uses the default language: `applicantOutcome` gains `; language fallback: <why>` and `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK` is stamped (engine). An unreadable LANGUAGE master throws, so the notice is retried. The choice is made once in `resolve()`, so a retry or an H.4 release sends the same words. The internal notice, the dedupe keys and the H.4 hold are unchanged. |
| Per-person preference | config `PreferenceService`, `PreferenceController`, `UserPreference`, `V2.230` | `GET` / `PUT /config/api/preferences/me`: 400 with no X-Actor; 403 for a non-person (`AccessAdminAuthority.requirePerson`); 400 for an inactive language, naming the active list. `KeyedLock.register("user-preference")` is taken as the first statement. Unique index `uq_user_preferences_actor`; audited `USER_LANGUAGE_SET`. The answer states `source`: USER or DEFAULT. |
| i18n layer | frontend `i18n-rules.ts` (pure), `i18n.ts` (state), `nomenclature.ts` (`setTranslator`), `api.ts` `preferences` (between `masters` and `copilot`) | `term()` = NOMENCLATURE, then an EXACT whole-text lookup (the renamed text, then the shipped one), else the renamed English. In the default language nothing is looked up. `<html lang dir>` follows the record's `direction`. The preference is read at sign-in; a slower answer for an earlier person is dropped. |
| Shell + account menu | frontend `App.tsx` | The shell strings go through `term()`. The account menu gains a Language group (`nativeLabel`, `aria-pressed`, `useAction`) and an "Illustrative translation" note. No new screen. |
| Master Data screens | `pages/Masters.tsx`, `config-forms.tsx` | `LANGUAGE` and `UI_TRANSLATION` rows (after BRANDING) and schemas (`entries` is `json` / `mapValue: "str"`); `loadI18n(true)` after an approval; the `language` field on APPLICANT_CHANNEL_PREFERENCE. |
| Bidi (only under RTL) | `ui.tsx` | Field: text controls get `dir=auto`; number / date / email / tel get `dir=ltr`; a control's own `dir` is kept. DataTable: text cells `dir=auto`; right-aligned cells `dir=ltr`, aligned to the page's end like their header. Figures go in `<bdi dir="ltr">` (`ltrFigure`): ValueView numbers, and Stat / KeyValue values only when the value is a figure. |
| Direction glyphs | `ui.tsx` `Fwd`, App crumb, GovFlow / GovSplit, case-frame links; `styles.css` | ONE class, `dir-glyph`, mirrored under `[dir="rtl"]`, rendered ONLY under RTL (`dirGlyph(cls)`; `Fwd` is the bare `→` in the default language), so the default markup is the shipped one. Only `ui.tsx` writes the class (`i18n:selftest` fails any other source file that does). It is never on a figure, logo, chart or status icon. The stepper mirrors through logical CSS. |
| CSS | `studio.css`, `case-frame.css` (all of them); `styles.css` (the shell and primitive rules) | Logical properties throughout. `:lang(ar)` resets letter-spacing and `text-transform` (an element marked `lang="en"` keeps its own). `scripts/rtl-css-check.mjs` (`npm run rtl:selftest`) runs strict on studio / case-frame and against a shrink-only baseline on styles.css (54 entries), with fixtures. It reads sided properties and values, four-value shorthands whose right and left differ, and `to left` / `to right` gradients in a mask or background. |
| Exports (only under RTL) | `table-export.ts`, `ui.tsx` | The print page gets `<html lang dir="rtl">`, each figure cell's value in `<bdi dir="ltr">` and each text cell `dir="auto"` (as on screen); the xlsx gets `rightToLeft="1"`, and the CSV gets a UTF-8 BOM. |
| Font | `frontend/src/assets/fonts/` | IBM Plex Sans Arabic 400–700, Arabic subset, with its OFL text (fontsource 5.2.8). `@font-face` is in studio.css. `fonts-manifest.json` lists all 18 woff2 files with family, weight, subset, licence, source, version and sha256. DM Sans and Manrope are back-filled with version NOT STATED. |
| Air-gap FONTS check | `scripts/airgap_check.py` (`--frontend-src`), `scripts/e2e_airgap_check.py` | FAILs on: a remote `@font-face` src (in a stylesheet or an inline `<style>` of `index.html`); any `@import` of an absolute URL; any `<link>` in `index.html` that fetches a stylesheet or a font from an absolute URL, whatever its host; an src outside `assets/fonts`; an unlisted or unlicensed file; a hash mismatch. The e2e plants each in a temporary copy (with its `index.html`). |
| Tests | `scripts/e2e_arabic_rtl.py` (registered after `e2e_reporting_exports`; `e2e_lifecycle_rekyc` stays last), `frontend/e2e/arabic_rtl_ui.mjs` + `e2e/stackfree/harness-i18n.{html,tsx}` + `harness-i18n.shipped.json` (the scene as 5d5377f rendered it), `frontend/scripts/i18n-selftest.mjs` + `i18n-pinned-labels.json` | See §4. |
| Docs | `docs/ARABIC-RTL.md` (new); `docs/UI-CONTRACT.md` §10A; `docs/DEPLOYMENT-HA-DR.md` §4 row; `docs/DEPLOYMENT-AIR-GAPPED.md` §1 Fonts row + §6 | |

## 2. Commits

| Commit | Subject |
|---|---|
| `50bdebb` | LANGUAGE / UI_TRANSLATION masters, user language preference, language-aware applicant notices, i18n layer over term() |
| `a641474` | bidi wrappers, RTL exports, logical CSS, RTL check, Arabic font |
| `bc7f59e` | Arabic catalogue, direction-glyph class, :lang(ar) resets, i18n selftest, Language masters on the Master Data screen |
| `1753c6b` | font manifest, airgap FONTS check with planted failures, HA-DR and air-gapped doc rows |
| `cc49e3a` | e2e_arabic_rtl, registered after e2e_reporting_exports |
| `8c955b3` | browser suite arabic_rtl_ui (stack-free harness + live shell) |
| `eb4cebd` | UI-CONTRACT §10A and docs/ARABIC-RTL.md |
| `2f40c77` | lint allow for the in-memory language signature |
| `a1ab4c3` | review fixes (§5) |
| `3afa84b` | case-nav needles follow the shell strings now passed through term() |
| `10ea8ca` | docs: figure isolation rule, the default-language switch deferred |
| this commit | handoff |

Week-3 review fixes (branch `w3fx-c`, §5b):

| Commit | Subject |
|---|---|
| `ac7a3b5` | FONTS fails any remote stylesheet or font, whatever its host text |
| `7a86004` | the default language's DOM is the shipped one; the live suite asserts the path |
| `cc2e735` | the no-Arabic-text fallback through a real reason code; Arabic notices compared byte for byte |
| `6d66f71` | e2e_arabic_rtl asserts maker != checker and that each refusal names its record |
| `bec80b2` | one translation per source text and one default language are rechecked under the approval lock |
| `455d9fa` | a retired language's dependents can be retired or corrected; the preference checks test what they say |
| `37116a2` | the right-to-left print page isolates figures left to right |
| `b779609` | rtl-css-check reads four-value shorthands and horizontal gradients |
| `c3c74e3` | docs: the week-4 list; the rtl print page and the wider CSS check |
| `4b8ef91` | the handoff update for that round |

Second review round (branch `w3fx-c`, §5c):

| Commit | Subject |
|---|---|
| `219786f` | the direction-glyph class only through `dirGlyph()` / `<Fwd />`, under rtl (UI-CONTRACT §10A.3, `i18n:selftest`) |
| `a5dda36` | e2e_arabic_rtl rejects the race test's refused records |
| `1fddc55` | e2e_arabic_rtl always leaves the probe language retired |
| `b6de040` | this handoff update |
| `2499abd` | (integrator) both cleanup checks fail on an unreadable read; the zz authoring inside the try; CI runs the export, i18n and rtl selftests; §10A.3 lets a `ui.tsx` primitive write the class behind `isRtl()` |
| the last `w3fx-c` commit | this handoff update (third round) |

## 3. Migrations (both lines)

| Service | SQLite | PostgreSQL twin | Content |
|---|---|---|---|
| config-service | `db/migration/V2.230__o_user_preferences.sql` | `db/migration-postgres/V2.230__o_user_preferences.sql` | New table `user_preferences` (actor, language, updated_at, updated_by) and unique index `uq_user_preferences_actor`. No existing table is touched. |

## 4. Verification

| Step | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | EXIT 0, run twice (before the regression, and after the review fixes). javap on decision-service's embedded helix-common shows `legLanguage` and `NOTICE_LANGUAGE_FALLBACK`. |
| Fresh `HELIX_DATA_DIR`, `run-all.sh`, full `run_regression.py` | **204 suites: 203 OK, 1 FAIL** (`e2e_frontend_labels`: 4 source-text needles still held the shell strings from before `term()`). Fixed in `3afa84b`; the re-run gives 799 passed, 0 failed. |
| After the review fixes: rebuild, fresh stack, the affected suites | `e2e_arabic_rtl` with `HELIX_I18N_UI=1` (browser suite included) 63/0; `e2e_lifecycle_notifications` 68/0; `e2e_auto_decision_override` 93/0; `e2e_airgap_check` 50/0; `e2e_frontend_labels` 799/0. |
| Frontend | `npm ci`, `tsc` and `vite build` clean. `ui-contract-lint --strict`: 0 violations in 196 files. All ten `*:selftest` pass, including the new `i18n:selftest` (197) and `rtl:selftest`. `browser_smoke` 85/0. `ui_contract_sweep` failed 0, pageFailed 0. `arabic_rtl_ui.mjs --stack`: stack-free part 26/0, live part included, 35/0 before the last fix. |
| Static guards | `check_migration_parity`, `check_http_client_timeouts`, `gen_http_client_inventory --check`, `check_pinned_supply_chain`, `airgap_check` (19 checks, FONTS PASS): all pass. |

**After the week-3 review fixes (`w3fx-c`, no stack started):** `mvn -DskipTests -Dmaven.compiler.release=21 clean
package` EXIT 0; `check_migration_parity` OK (no migration added); `py_compile` of the changed suites; `tsc` clean;
`ui-contract-lint --strict` 0 violations in 199 files; all ten `*:selftest` pass (`i18n:selftest` 206 with the rtl print
page, `rtl:selftest` 12 fixture checks + the sheets, `export:selftest` 27 and unchanged); `arabic_rtl_ui.mjs` stack-free
27/0 against `harness-i18n.shipped.json`; `e2e_airgap_check` 55/0. The live suites (`e2e_arabic_rtl` with
`HELIX_I18N_UI=1`, so `arabic_rtl_ui --stack` with its 53 checks, and the suites listed in §5b) are for the integrator's
run.

**After the second review round (`w3fx-c`, no stack started):** `mvn -DskipTests -Dmaven.compiler.release=21 clean
package` EXIT 0; `check_migration_parity` OK (no migration added); `py_compile` of `e2e_arabic_rtl`; `i18n:selftest`
207/0 (and 1 FAIL with a planted literal `dir-glyph` file); the suite's two new cleanup paths were exercised offline
against an in-memory master engine (an abort in 3b leaves nothing live; a refused retirement or a lost reject fails
the new checks). `e2e_arabic_rtl` itself is for the integrator's live run.

**After the integrator's follow-up (`2499abd`):** verified RESOLVED by an independent verifier (offline fake engine:
a lost reject plus an unreadable queue now FAILS naming the unverified ids; an unreadable listing in the 3b `finally`
FAILS naming the type / key). Live on the week-3 integration stack: `e2e_arabic_rtl` with `HELIX_I18N_UI=1` (which
runs `arabic_rtl_ui.mjs --stack`) 83 passed, 0 failed.

The full regression ran on the build before the review fixes. Those fixes touched only `LanguageSeeder` (the
roll-out audit flag), one placeholder match in `LifecycleNoticeService`, and frontend alignment and isolation. Every
suite they can reach was re-run green on a rebuilt, fresh stack (see above). The regression report is not committed
(the integrator commits reports); a copy was kept with the run.

## 5. Independent review

A Workflow ran a backend reviewer and a frontend reviewer over `git diff 5d5377f..HEAD`, each followed by an
adversarial verifier. It confirmed 6 findings and refuted 1.

| # | Finding | Verdict | Action |
|---|---|---|---|
| 1 | The default language can never move off `en`: "exactly one active default" is checked per record against the live set, so each half of a switch is refused, and the master engine has no two-record act. | confirmed | **Deferred**, recorded in ARABIC-RTL §5 and §7 below. The fix needs an atomic two-record act in MasterController / MasterDataService (shared hot files, beyond an additive anchor edit). Week 3 ships one default, `en` (owner question 5). |
| 2 | `LanguageSeeder` used LANGUAGE (a new type) as its roll-out signal, so an upgraded installation got active Arabic templates and catalogues with no `MASTER_SEEDED` audit. | confirmed | Fixed: `rollout = masters.hasAny()`, as the other seeders do. |
| 3 | A `{{ customerReasonText }}` with spaces skipped the "no reason code, so fall back" guard, which mixed English placeholder text into an Arabic notice. | confirmed | Fixed: the regex matches the renderer's whitespace rule. |
| 4 | Under RTL a figure column's header and its values sat on opposite edges; the print page differed from the screen. | confirmed | Fixed: a `dir=ltr` figure cell aligns to the page's end (studio.css, marked `rtl-ok`). The browser suite asserts it. |
| 5 | `ltrFigure` wrapped EVERY Stat / KeyValue value, so Arabic text and status chips were forced left to right. | confirmed | Fixed: `ltrIfFigure` wraps only a number, or a string with a digit and no right-to-left letter. The browser suite asserts that a text Stat is not wrapped. |
| 6 | A slower preference answer for a previous persona could overwrite the current one's language. | confirmed | Fixed: a sequence number drops a stale answer; a choice also bumps it. |
| 7 | FONTS fails when `frontend/src` is absent. | refuted | No change: the script runs from the source tree like its other checks, and `--frontend-src` points it at a copy. |

## 5b. Week-3 review (integration)

| Finding | Action |
|---|---|
| FONTS passed a font CDN stylesheet whose host was not on its list, an `@import` and an inline `<style>` | `ac7a3b5`: any absolute-URL fetch of a stylesheet or font fails; the e2e plants each. |
| The default language's DOM was not the shipped one (a `dir-glyph` span on every `→`, the crumb and GovSplit) | `7a86004`: glyph markup only under RTL; the browser suite compares against 5d5377f's markup. |
| The live suite did not walk the path the brief names | `7a86004`: `--stack` asserts the sidebar side, onboarding in Arabic, the typed name `rtl`, the pipeline row, the money cell, reload, a new context and the English shell restored. |
| The language fallback was asserted on a synthetic case; Arabic notices were matched by fragments | `cc2e735`: a real reason code with no Arabic text drives the fallback; APPROVE / DECLINE / the H.4 release compare the mail to the rendered template byte for byte. |
| Maker-checker on the new masters was not asserted; a refusal could be anyone's | `6d66f71`: self-approval refused (403, still pending) for LANGUAGE, an `_AR` template and a reason code; each refusal names its record. |
| One translation per source text and one default were checked only at submit | `bec80b2`: re-run at approval inside the master lock; a six-way concurrent approval leaves one holder per text. |
| Retiring a language stranded its translations, `_<LANG>` templates and reason texts | `455d9fa`: their retirement (or a template correction) is allowed and still script-checked; a new one is refused. |
| The preference suite did not test an AI agent, a declared service, a retired or unknown language | `455d9fa`: each asserted; a count that cannot be read is a stated SKIP. |
| The rtl print page printed `-1234.5` as `1234.5-` | `37116a2`: figures in `<bdi dir="ltr">`, text cells `dir="auto"`, only under RTL; `i18n:selftest` checks it. |
| studio.css / case-frame.css kept four-value and gradient physical declarations the check could not see | `b779609`: converted (the phone stage-bar fade mirrored under `[dir="rtl"]`), the check reads both kinds, one fixture each; the ten styles.css ones join the baseline. |
| ARABIC-RTL.md had no week-4 list | `c3c74e3`: §5 names the baseline, the four unconverted sheets and the fonts not in `sbom/`. |

## 5c. Week-3 review, second round (`w3fx-c`)

The verifier of the first fix round raised three more; all fixed.

| Finding | Action |
|---|---|
| UI-CONTRACT §10A.3 still said a direction glyph "carries" `dir-glyph`, so a screen could write it literally and change the default language's DOM, which the browser suite (it sees only the harness scene) would miss | `219786f`: §10A.3 reworded: the class comes only from `dirGlyph(cls)` / `<Fwd />`, only under RTL; `i18n:selftest` now fails a source file outside `ui.tsx` that writes it (a planted file fails it). |
| The G1 race test left its three refused UI_TRANSLATION records PENDING, so an approval after the winner's retirement could activate a probe | `a5dda36`: `e2e_arabic_rtl` rejects every record whose approval was not 200 before it retires the winners, and asserts none is left pending. |
| Section 3b left the probe language `zz` ACTIVE if a step aborted before its retirement | `1fddc55`: the steps after authoring `zz` run in `try / finally`; the `finally` retires whatever is still live (the probe translation, the reason code, then `zz`; a retirement whose approval is refused is rejected) and asserts nothing is left live. The integrator's `2499abd` moved the `zz` authoring inside the `try`, has the `finally` reject any still-pending probe record, reads every listing strictly and FAILS naming what it could not verify (never "not live" on an outage); the race cleanup likewise requires each reject to answer 200 REJECTED and the pending queue to be readable. |

Not changed: `NomenclatureValidator` has the same submit-only shape for its own uniqueness rule; it predates Theme O and
is outside this lane.

## 6. Decisions taken (no human available; the most conservative option, recorded)

1. **Seeded Arabic is illustrative.** Every UI_TRANSLATION, `_AR` template and `customerTexts.ar` is
   `illustrative: true`, and the account menu says so. No wording is presented as reviewed.
2. **Exact whole-text lookup only.** A word is never substituted inside a sentence, so an untranslated sentence stays
   wholly English rather than mixed.
3. **Fallback, never a guess.** A missing template or reason text sends the default language with the reason on the
   row, plus an engine stamp (owner question 1). An unreadable LANGUAGE master retries the notice rather than sending.
4. **Badges, status chips, provenance lanes and record codes stay English** (owner question 3).
5. **Western digits, Gregorian dates** (owner question 2); figures are isolated left to right.
6. **One default, `en`** (owner question 5). Moving it is deferred (§5 #1).
7. **The direction glyphs needed a span** (`<Fwd />`) for the `→` links; two case-nav needles were updated to match. Under
   RTL only, the arrow is an `aria-hidden` span, so the link's accessible name there does not end in "→"; in the default
   language the link renders the bare `→` as before (review fix `7a86004`), so its accessible name is unchanged.
8. **An existing deployment's DECLINE_REASON records are not rewritten.** Their `customerTexts.ar` arrives only through
   Master Data; until then an Arabic decline falls back, and says so (ARABIC-RTL §1).
9. **No new screen.** The language choice lives in the account menu, as the brief says.

## 7. What was cut / week 4

- **Customer-facing documents** (the sanction letter, the term sheet). Their clause bodies are Java strings in
  decision-service, not governed text, and the print page's nonce CSP loads no font face. An Arabic letter would print
  in a fallback face, with wording nobody can govern. Week 4, with owner question 4 (bilingual or Arabic-only).
- **Switching the default language** (§5 #1): an atomic two-record act in the master engine.
- **The rest of the CSS and the SBOM** (ARABIC-RTL §5 "Week 4 list"): the 54 styles.css baseline entries, the four sheets
  not converted (`config-value-editor.css`, `pages/hub-layout.css`, `pages/hub-post.css`, `pages/hub-pre.css`), and the
  vendored fonts, which are not yet in `sbom/`.
- **More screens** beyond the shell, onboarding and the pipeline headers. `npm run i18n:selftest` reports any
  navigation label added later that the catalogue does not hold; it does not fail on them.
- No regression covers the spaced-placeholder fix (§5 #3): a test would have to replace a live seeded template on the
  shared stack. It is the same regex as the renderer's.

## 8. Open questions for the owner

1. When an Arabic text is missing, is falling back to English acceptable (as built), or must the notice be held?
2. Western digits and Gregorian dates in Arabic, or Arabic-Indic digits / a Hijri date beside them?
3. Should badges and status chips stay English?
4. Sanction letter in week 4: bilingual, or Arabic-only?
5. One default language, `en`; or should Bahrain run Arabic as its default (this needs §5 #1)?
6. Do customer-facing Arabic templates need a Compliance second approver, beyond maker-checker?
7. Is a separate Arabic legal-name field needed on the counterparty? (Not built.)
8. LANGUAGE (screens and notices) and TRANSLATION_LANGUAGE (E3 machine-translation targets) are kept separate. Confirm?

**For the integrator:** done in `2499abd`: CI's Self-tests step runs `export:selftest`, `i18n:selftest` and
`rtl:selftest`.

## 9. Proposed CLAUDE.md text (for the integrator; CLAUDE.md was not edited)

> - **Screen language is governed data; the default language is the shipped UI byte for byte** (Theme O,
>   `docs/ARABIC-RTL.md`, UI-CONTRACT §10A).
>   - **Masters.** `LANGUAGE` (ISO 639-1 key; `direction` decides `<html dir>`; exactly one active default) and
>     `UI_TRANSLATION` (`<lang>:<namespace>`, exact English text → translation, in the language's script, no markup or
>     `{{`) are maker-checker, validated by config `LanguageMasterValidator`.
>   - **`term()`.** NOMENCLATURE first, then an exact whole-text lookup, else English. A NEW label point calls `term()`;
>     never add a second lookup.
>   - **Right to left only.** Bidi (Field `dir`, DataTable cell `dir`, `ltrFigure` on figures) applies only under RTL.
>     Layout uses logical CSS (`npm run rtl:selftest`; a physical side needs `/* rtl-ok: <why> */` in a strict sheet
>     or the shrink-only baseline). A direction glyph takes the ONE class `dir-glyph` only under RTL, through
>     `dirGlyph(cls)` / `<Fwd />`; a screen never writes it literally, only `ui.tsx`'s own primitives may, behind
>     `isRtl()` (`npm run i18n:selftest`, run by CI).
>   - **Fonts.** A new font goes in `src/assets/fonts/fonts-manifest.json` with its sha256 and licence
>     (`airgap_check.py` FONTS).
>   - **Preference.** The person's language is `GET/PUT /config/api/preferences/me`: a person, `KeyedLock`
>     `user-preference`, `USER_LANGUAGE_SET`.
>   - **Applicant notices.** The applicant leg uses `<EVENT>_APPLICANT_<LANG>` only when the counterparty's
>     `APPLICANT_CHANNEL_PREFERENCE.language` is a non-default language, the template resolves and every reason code
>     states `customerTexts.<lang>`. Otherwise it uses the default language, `; language fallback: …` on the row, and
>     `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK`.
>   - **Tests.** `e2e_arabic_rtl`, `frontend/e2e/arabic_rtl_ui.mjs`.
