# Fast build, week U2, lane c: handoff — document AI depth

Branch `claude/ubi-u2-c-document-ai`, cut from `0c88bf44de16cfc6addc92a0353600136a8dab2e` (`product/base`). No U1 code,
no other U2 lane merged, no `product/base` fix commit received.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. Indic glossary pairs | helix-common `lang/IndicGlossarySeeds.java` (new); config `seed/DocumentAiDepthSeeder.java` (new, `@Order(40)`) | 16 `TRANSLATION_GLOSSARY` records (`ta`, `bn`, `te`, `gu`, `kn`, `ml`, `pa`, `or`, each to and from `en`), 8 core credit terms each, mirrored, `illustrative:true`, `active:false`, a note that a qualified translator and the bank's credit policy review them. Seeded absent-only through `masters.seedIfAbsent(TranslationGlossary.MASTER_TYPE, …)`, each payload validated first with `active:true` (the version a bank would activate). `TranslationGlossary.defaults()` is unchanged: an outage never makes an Indic pair live. |
| 2. Governed tesseract languages | helix-common `lang/OcrLanguages.java` (new); config `MasterController.gate()` hook; origination `service/OcrLanguageReader.java`, `api/OcrLanguagesController.java` (new), `TextExtractionService.java`, `OriginationService.java` | `OCR_LANGUAGES/DEFAULT` (one global record, 1–5 ISO 639-1 codes from a closed table of 15, `active`, `label`, `note`), validated at submit / bulk / approval (400). One strict read at the top of `runTesseract`: UNREADABLE (config down), AMBIGUOUS (a jurisdiction-scoped record, or more than one), INVALID → no tesseract process, no temp file, the reason as the extraction note; NOT_GOVERNED (none, or `active:false` as shipped) → today's argv byte for byte; GOVERNED → `-l eng+hin` built from the table's values only. `ExtractedText` gains a nullable `ocrLanguages` (`eng+hin@v<n>`), carried through the scanned-PDF path and onto `DOCUMENT_UPLOADED` only when non-null. `GET /origination/api/doc-intel/ocr` states the provider and the decision (never the command path). `Masters.tsx` catalogue entry. |
| 3. UDIN `http` verifier | helix-common `dms/integrity/HttpCertificateVerifier.java` (new), `CertificateCheck.java` | `helix.dms.udin.provider=http` + `helix.dms.udin.http-url` (`HELIX_DMS_UDIN_HTTP_URL`), timeout `helix.dms.udin.timeout-ms` (5000). The relay's host must be on the SCAN egress channel, checked before any byte (`UDIN_EGRESS_REFUSED`, engine, `AiSafety`, bytesSent 0). POST `{udin, membershipNumber}` only, no credential header; redirects NEVER, no proxy, on the JDK transport via `HelixRestClients` (`common.udin-verifier`). Only an HTTP 200 single JSON object `{"status":"VERIFIED"|"NOT_FOUND"}` of at most 4 KB (a capped body subscriber, cap+1 bytes then cancel) maps to its outcome; everything else is NOT_VERIFIED with one of the verifier's own fixed sentences. One time budget per document (the timeout); a UDIN left with under 1 ms is NOT_VERIFIED "the per-document verification time was spent", no call. Evidence adds `verifierHost`. |
| Air-gap / docs | `scripts/airgap_check.py` (UDIN row), `scripts/e2e_airgap_check.py` (default PASS + plant), `docs/DEPLOYMENT-AIR-GAPPED.md` (posture row), `docs/INTEGRATIONS.md` §2h, `docs/HTTP-CLIENT-INVENTORY.md` (regenerated) | `http` passes only for an internal host on the SCAN list; `stub` is a WARN. |
| 4. Accuracy measurement | `scripts/e2e_scanned_ocr.py` part C | Real tesseract on synthetic statement pages (CLEAN / NOISY strata, fixed seed), CER / WER / figure recall with numerator and denominator, pooled and per stratum, against `EVAL_ACCEPTANCE` `ocr_cer` / `ocr_wer` / `ocr_figure_recall` — none ships (NOT_ASSESSED); a probe record is authored, assessed PASS, then retired with a REPORT version. NOT RUN (neither pass nor fail) without tesseract / Pillow ≥ 10.1. |
| 5. Scanned PDF rendering | — | **Cut** (Tier 3, cut first). See §7. |
| Suites | `scripts/e2e_indic_documents.py`, `scripts/e2e_scanned_ocr.py`, `scripts/e2e_udin_verification.py`, `scripts/ocr/OcrLanguagesSelfCheck.java`, `scripts/ocr/tesseract_stub.py`, `scripts/udin_stub.py`; registered in `run_regression.py` after `e2e_cross_lingual` (one hunk) | Each on its own private stack, OS-assigned ports, every `*_SERVICE_URL` pinned. |

## 2. Commits

All on `claude/ubi-u2-c-document-ai`, oldest first (the handoff itself is the last):
- `869af3c5` OcrLanguages master, the Indic glossary seeds, the tesseract -l hook and its read
- `0bc2e9e3` e2e_indic_documents and the stack-free OcrLanguagesSelfCheck
- `6b1ae7d7` e2e_scanned_ocr parts A, B and C, and the recording tesseract stub
- `df067c59` the UDIN http verifier on the SCAN channel, one budget per document
- `d93e6f28` UDIN relay posture in the air-gap check, the deployment guide, INTEGRATIONS 2h and the HTTP client inventory
- `e4f0d8a7` register the three suites after e2e_cross_lingual
- `7e8e0ff7` item 5 cut; part C asserts today's no-output note for a scanned PDF
- `79a54990` review fixes (§5)
- this handoff

No `product/base` fix commit was named by the integrator; none merged.

## 3. Migrations

None, on either line (decision 5: provenance on the audit detail). Block 420–429 is unused on every service and is
lost.

## 4. Verification

**Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: BUILD SUCCESS (at the cut, after each step, and
after the review fixes).

**Full regression** (`python3 scripts/run_regression.py`, alone, FRESH `HELIX_DATA_DIR`, `bash scripts/run-all.sh`, at
`7e8e0ff7` jars): **244 suites, 19,401 assertions passed, 3 failed, 4,897 s.** The 241 suites of the reference all
green (reference: 241 / 19,267 / 0). The three failures were this lane's own suites only: the review fixes (§5) had
been written into the suite files while the run was in progress, against jars built before those fixes (the new
self-check method did not compile against the old helix-common; the new trailing-token mode was still accepted). After
the clean rebuild with the fixes, the three were re-run alone:

| Suite | Result |
|---|---|
| `e2e_indic_documents` | 49 passed, 0 failed (self-check glossary: 106 / 0) |
| `e2e_scanned_ocr` (A + B + C) | 48 passed, 0 failed (self-check ocr: 54 / 0; part C RAN: tesseract 5.3.4, traineddata eng + osd, Pillow 13.0.0) |
| `e2e_udin_verification` | 38 passed, 0 failed |

So at the head every suite is green: the 241 from the full run, and these three on the fixed jars. A full second run on the fixed jars was not made (another ~80 min); the
fixes are confined to `HttpCertificateVerifier`, `OcrLanguages` and this lane's suites, and the suites that read those
were re-run on the fixed jars on a fresh stack (next table).

Part C measurement (synthetic, illustrative — not a bank's dataset): CER CLEAN 0/666, NOISY 41/666 (pooled 41/1332);
WER CLEAN 0/96, NOISY 37/96; figure recall CLEAN 21/21, NOISY 13/21; every metric NOT_ASSESSED (no threshold ships);
the probe `ocr_cer <= 1` assessed PASS, then retired (REPORTED). Tesseract was installed in this container for the run
(`apt`); where it is absent part C prints NOT RUN and parts A and B still run.

**Re-run unchanged on the fixed jars, fresh stack:** `e2e_smoke` 549 / 0 · `e2e_document_integrity` 68 / 0 ·
`e2e_cross_lingual` 75 / 0 · `e2e_ai_safety_boundary` 61 / 0 · `e2e_report_intelligence` 70 / 0 · `e2e_airgap_check`
75 / 0.

**Frontend.** `npm ci`, `npx tsc --noEmit -p .`, `npx vite build`: all exit 0. `ui-contract-lint.mjs --strict
src/pages/Masters.tsx`: 0 violations. Every `*:selftest` (case, work, nomenclature, workbench, lint, screens, session,
export, i18n, rtl): exit 0. Browser, with `npm run dev`: `browser_smoke` 85 / 0 (0 non-benign console errors);
`ui_contract_sweep` 0 failed; `ui_chains` 109 passed, 4 FAILED — the §13.2 links "Collections case → Deal Workspace",
"CAD case (credit.officer)", "Rating review", "Inbound mail (cad.maker)", each "no link matching … on #/home|#/dashboard":
the fresh stack held no such work item. **Shown pre-existing:** the cut's own frontend (a detached worktree at
`0c88bf44`, Vite on another port) against the same stack fails exactly the same four, with the same 109 passing.

**Static guards:** `check_migration_parity.py` OK · `check_http_client_timeouts.py` OK · `check_pinned_supply_chain.py`
OK · `airgap_check.py` 23 checks, 0 failed (UDIN: PASS for none, WARN for stub, PASS for http on loopback, FAIL planted
for a non-internal host) · `gen_http_client_inventory.py --check` up to date · client-name grep over every changed
file and every commit message: 0 hits.

**Mutation proofs** (each applied to the source, rebuilt, run, reverted; the restored code then passed):

| Guard | Mutation | Check that failed |
|---|---|---|
| SCAN egress before any byte | `if (d == null \|\| !d.allowed())` → `if (false)` | udin: "localhost is not on the SCAN list", "…nothing reached the relay", "UDIN_EGRESS_REFUSED is audited", "a DATA approval … does not open" (5 failed) |
| No redirect | `Redirect.NEVER` → `ALWAYS` | udin: "redirect: UDIN_NOT_VERIFIED — answered HTTP 302", "…target never requested" (2) |
| Non-2xx is NOT_VERIFIED | non-200 → `NOT_FOUND` | udin: "error500 …", "nocontent …", "redirect …" (3) |
| 4 KB cap | capped subscriber → `ofByteArray()`, size check removed | udin: "oversize: … larger than 4 KB" (1) |
| Body read inside the deadline | `HelixRestClients.send(...)` → `client.send(...)` | udin: "slowbody: … did not answer in time", "…bounded", the five-UDIN slowbody pair (4) |
| One budget per document | remaining → `relay.budget()` per UDIN | udin: "ONE call reached the relay …" ×2, "the upload took 7.6 s …" ×2 (4) |
| One JSON value only (review) | `FAIL_ON_TRAILING_TOKENS` removed | udin: "trailing: UDIN_NOT_VERIFIED — was not a JSON object" (1) |
| `-l` from the table only | `String.join("+", tess)` → `codes` | self-check ocr: "args are exactly [-l, eng+hin]", "provenance eng+hin@v3", "[-l, tam]" … (5) |
| Inactive = today's argv | `cmd.addAll(use.args())` → always `-l eng` | scanned_ocr B: "its argv is exactly today's … no -l", "GOVERNED …" (4) |
| AMBIGUOUS refuses | AMBIGUOUS → NOT_GOVERNED | self-check ocr: 3 failed |
| UNREADABLE refuses | UNREADABLE → NOT_GOVERNED | self-check ocr: 2 failed |
| INVALID refuses | INVALID → NOT_GOVERNED | self-check ocr: 3 failed |
| Exact record key (review) | `equals(recordKey)` → `equals(recordKey.strip())` | self-check ocr: "the key is exact: 'DEFAULT ' and 'default' are refused" |
| Indic pairs never in `defaults()` | `ta-en` added to `defaults()` | self-check glossary: "defaults() holds exactly the shipped five", "no Indic pair ta-en in defaults()" (2) |
| Seeded inactive | `p.put("active", false)` → `true` | self-check glossary: 16 failed ("… ships active:false") |

Not proven by a mutation: the review's sub-millisecond budget fix (C-BE-1) — the window is under 1 ms and cannot be
hit deterministically from a suite; it is covered by the five-UDIN "ONE call" checks, which would fail intermittently
without it.

**What did not run:** a second full regression on the post-review jars (see above); part C on a host without tesseract
is NOT RUN by design.

## 5. Independent review

Workflow with three lenses (backend, frontend, test honesty), each followed by an adversarial verifier.

| Id | Finding | Verdict | Fix |
|---|---|---|---|
| C-BE-1 | A remaining budget under 1 ms passed the "spent" guard; the send waits in whole ms, so a call was dispatched that could only time out (TIMED_OUT, not BUDGET_SPENT, and a relay hit) | Confirmed | Under 1 ms is spent; the request timeout is whole milliseconds |
| C-BE-2 | `readTree` accepts trailing tokens: `{"status":"VERIFIED"} <html>` read VERIFIED | Confirmed | `FAIL_ON_TRAILING_TOKENS`; new stub mode `trailing` + suite case + mutation proof |
| C-BE-3 | The key check stripped: `"DEFAULT "` passed and opened a second version line (→ AMBIGUOUS, OCR stops) | Confirmed (nit) | Exact `DEFAULT`; self-check case + mutation proof |
| C-BE-4 | A non-positive timeout silently becomes 5000 ms | Refuted (the sibling scanners' pattern) | — (recorded in §6) |
| Frontend | No findings on the `Masters.tsx` entry | — | — |
| F1 | The UNREADABLE upload check passed on any non-200 upload | Confirmed | The upload must be stored, no process, ocrUsed false, the "could not be read" note |
| F2 | The EICAR check passed vacuously when nothing was stored | Confirmed | Asserts 200, a stored id, INFECTED / QUARANTINED, the signature finding |
| F3 | Suite descriptions claimed provider-none / http-unchanged / "-l before -c" without asserting them | Confirmed (nit) | Descriptions and docstrings now state only what is asserted; "every other pair byte-identical across activation and restore" ADDED as a real check |
| F4 | The timing bound could exceed the 4 s stall on a cold JVM | Confirmed (nit) | Warm baseline (min of two uploads), stall 8 s, the bound itself asserted below the stall |

After the fixes: clean build, the three suites re-run green (§4), and the two new guards proven by mutation.

## 6. Decisions taken, and changed outputs

The brief's seven decisions, as built:
1. The Indic pairs are in the new `IndicGlossarySeeds`, never `defaults()` (self-check: `defaults()` is exactly the shipped five).
2. An untrusted `OCR_LANGUAGES` record (unreadable, invalid, jurisdiction-scoped, or more than one) runs no tesseract and says why; there is no fallback to an unstated language. A config-service outage on a tesseract deployment therefore stops OCR (the note says the list could not be read).
3. The UDIN relay uses the SCAN channel; a DATA approval does not open it (asserted).
4. No accuracy threshold in code, none seeded.
5. No migration.
6. One UDIN budget per document.
7. `OCR_LANGUAGES` is global: a jurisdiction record is read AMBIGUOUS; the `requireGlobal` lines are in §9.

Conservative choices of my own:
- **An egress policy that cannot be resolved refuses the call.** `CertificateCheck` gets `LlmEgressPolicy` through `ObjectProvider.getIfAvailable(bootOnly)`; with no decision the verifier answers NOT_VERIFIED "not on the SCAN egress allow-list", never a call.
- **The record key is exact.** `DEFAULT` only — `"DEFAULT "` / `"default"` are 400 (review finding C-BE-3), so a second version line cannot be opened.
- **A trailing token after the JSON object is malformed** (review finding C-BE-2).
- **`GET /api/doc-intel/ocr` reads the record even under provider `none`** (it is a read the admin asks for, and says `appliesNow: false`); no extraction reads it unless the provider is `tesseract`, so the shared stack makes no new call on any upload.
- **The part-C probe threshold is retired with a REPORT version**, not deleted, so the private config ends with no assessed OCR threshold.
- **`scripts/gen_http_client_inventory.py`** (owned by no lane's list) got a two-line fallback naming the 5000 ms default of `helix.dms.udin.timeout-ms`, as it already has for the scan timeout; without it the inventory showed the 30 s service default for the new client. The integrator re-runs the generator after the merge.
- The UDIN timeout keeps the sibling scanners' pattern: a non-positive value is replaced by the documented 5000 ms default (review finding C-BE-4, refuted as the established pattern of `HttpMalwareScanner` / `CommandMalwareScanner`).

**Changed outputs.** None byte-changing on a stack with nothing switched on: the seeded records are inactive, OCR
`none` / UDIN `none` read nothing new on any extraction. Two additive shapes: `ExtractedText` has a sixth component
(internal record; the 5-argument constructor keeps every other call unchanged), and `CertificateCheck.describe()` adds
`host` only when the provider is `http`. Item 5 (the one deliberate exception the brief allows) was not built, so a
scanned PDF under `tesseract` still ends with "Tesseract returned no output".

## 7. What was cut, and what must follow

- **Item 5, scanned-PDF rendering, cut.** Today a scanned PDF's bytes go to tesseract as they are and end with the
  no-output note: part B asserts the stub received `%PDF` bytes with the governed `-l`; part C asserts the real
  binary's no-output note and no text. To build it: at `TextExtractionService` the scanned-PDF branch, render each page
  with PDFBox `PDFRenderer` at 300 DPI to a temp PNG, OCR it, delete it; read `OCR_LANGUAGES` ONCE before the loop (a
  refusal renders nothing) and hand every page the same decision; name a page PDFBox cannot render in the note; record
  it in §6 as the changed output; part C then asserts recovered text on a rendered scanned PDF.
- **The masters catalogue must list `TRANSLATION_GLOSSARY`.** Not added here (brief): the integrator adds one
  `Masters.tsx` entry after the merge if U1 e did not.
- **Types this lane's seeder writes** (for `check_masters_catalogue.py`'s static parse): `TRANSLATION_GLOSSARY` ×16
  (through the constant `TranslationGlossary.MASTER_TYPE`) and `OCR_LANGUAGES` ×1 (through `OcrLanguages.MASTER_TYPE`).
  Both are constants, not string literals: if the check parses literals only, it must resolve them.
- **The inbound-mail path records no `ocrLanguages`** (`InboundMailService` is no-edit); a follow-up adds it to that
  path's extraction detail.
- **A fail-closed `NOT_SCANNED` quarantine still sends its UDINs to the relay** (`DocumentIntegrityService` runs
  `certificates.check` before the quarantine applies). Refusing them needs a `DocumentIntegrityService` change (no-edit
  this week). See §8.
- **`requireGlobal` for `OCR_LANGUAGES`** waits for U1 a's `MasterDataService` sites (§9).
- No `config/base-posture/in-force.d/` file: nothing seeded here is in force.
- Nothing waits for other U1 code.

## 8. Open questions for the owner

1. **Relay authentication.** The UDIN relay is called with no credential header. If the bank's relay needs one, is it a
   network secret on the SCAN host (the D3 pattern), or does the relay sit behind mTLS on the internal network?
2. **A `NOT_SCANNED` document's UDINs.** Should a document quarantined because the scan could not run still have its
   UDINs (two pattern-checked strings, never bytes or text) sent to the relay? Today: yes. The conservative answer would
   be no, which needs the `DocumentIntegrityService` change in §7.
3. **Global `OCR_LANGUAGES`.** One list for every jurisdiction (as built). A bank with jurisdiction-specific scans
   would need per-jurisdiction lists, which would reverse decision 7.

## 9. Proposed text for the integrator

**CLAUDE.md**, one bullet after "**Every stored document is scanned and checked; only a quarantine changes anything**":

> **OCR languages are governed, and a UDIN leaves only to an approved relay** (U2c). Tesseract gets `-l` only from an ACTIVE `OCR_LANGUAGES/DEFAULT` (helix-common `OcrLanguages`, a closed code table). The argument is built from the table's values, never the payload. An unreadable, invalid or jurisdiction-scoped record runs no OCR and says why; with no active record, the command is today's. The Indic glossary pairs ship inactive in `IndicGlossarySeeds`, never in `defaults()`. `helix.dms.udin.provider=http` posts only `{udin, membershipNumber}`, and only to a host on the SCAN channel (`UDIN_EGRESS_REFUSED`), within one time budget per document. Redirects are never followed, and an unclear answer is NOT_VERIFIED. Suites: `e2e_indic_documents`, `e2e_scanned_ocr`, `e2e_udin_verification`.

**`requireGlobal` lines** (U1 a's `MasterDataService` sites; the method `OcrLanguages.requireGlobal` ships on this
branch, unit-checked by `OcrLanguagesSelfCheck` "requireGlobal: 400 for a jurisdiction …", but is not called):
- `submit`, after `com.helix.common.export.CbsEndpointPolicy.requireGlobal(masterType, recordKey, jurisdiction);`
  (`:96` at the cut):
  `        com.helix.common.lang.OcrLanguages.requireGlobal(masterType, recordKey, jurisdiction);`
- `approve`, after `com.helix.common.export.CbsEndpointPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());`
  (`:163` at the cut):
  `        com.helix.common.lang.OcrLanguages.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());`
- Suite case to flip at the same time: `e2e_scanned_ocr` part B "a jurisdiction-scoped OCR_LANGUAGES record is accepted
  by the engine (the reader refuses it)" then expects 400 at submit. The reader's AMBIGUOUS refusal stays as the second
  key (it also covers a record approved before the line existed).

**`docs/DEPLOYMENT-HA-DR.md`**: no row. The lane adds no lock, no scheduled job and no per-instance cache (the
`OCR_LANGUAGES` read is uncached, one strict read per OCR run).
