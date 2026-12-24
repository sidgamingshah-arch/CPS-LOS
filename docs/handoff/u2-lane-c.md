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

*Superseded in part by Round 2 below: the `requireGlobal` lines are wired, the `e2e_scanned_ocr` block is rewritten (not one check flipped), and the CLAUDE.md bullet is revised.*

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

## Round 2 — integration review (U2)

Review `review-c.json`: ten findings (U2C-1 medium, U2C-2..6 low, U2C-7..10 nit), all CONFIRMED, none missed. The
owner's decisions were applied as given. Everything is uncommitted on `u2fx-c` (the integrator commits). Line numbers
are at this worktree's state.

### Findings

- **U2C-1 (medium): a jurisdiction-scoped `OCR_LANGUAGES` record is refused at submit, bulk and approval.**
  `MasterDataService.java:98` (submit; bulk submits each row through it, in one transaction) and `:166` (approve) call
  `com.helix.common.lang.OcrLanguages.requireGlobal(...)` right after the `CbsEndpointPolicy.requireGlobal` line, as
  that wiring does. `OcrLanguages.java:76-88`: the javadoc says where it is called; it had been attached to
  `validate()`'s doc, which was moved back to `:90`. `decide()` is unchanged: the optional "ignore an `active:false`
  jurisdiction record" would relax a refusal, so it was not applied. Remediation for a record held from before the
  guard is below.
- **U2C-2: the part-B block is rewritten, not one check flipped** (`e2e_scanned_ocr.py:296-353`, helpers `:136-186`).
  - 400 at submit; 400 at bulk (a global row plus a jurisdiction row, the whole bulk refused, the record's history
    unchanged).
  - 400 at approval: a PENDING global record is given a jurisdiction in the private config's database, and the row
    stays PENDING_APPROVAL.
  - The governed list is unchanged (GOVERNED, `[ta]`, `tam`), and the next upload calls the stub once more with
    `-l tam`.
  - A record planted ACTIVE, as held before the guard, reads AMBIGUOUS naming `IN-RBI`: no process runs, and the audit
    note says why.
  - Setting it INACTIVE (the remediation) restores GOVERNED `tam`.
- **U2C-3: the request deadline is what is left after the egress check.** `HttpCertificateVerifier.java:143` `open()`
  runs the SCAN egress check once per document. `:177` `verify(udin, member, gate, deadlineNanos)` reads the time left
  AFTER it: under 1 ms is BUDGET_SPENT, and the timeout is `min(left, readTimeout)`.
  - `CertificateCheck.java:127` / `:156` takes the document's deadline first and opens the gate at the first UDIN that
    passed the local checks. A document whose UDINs all fail locally makes no egress read.
  - The single-lookup `verify(udin, member)` (`:166`) takes its deadline before `open()`.
  - The old `verify(udin, member, Duration)` is gone. Nothing outside these two classes used it.
- **U2C-4: a duplicate key is unusable** (`HttpCertificateVerifier.java:195-209`). The answer is parsed with
  `StreamReadFeature.STRICT_DUPLICATE_DETECTION` + `FAIL_ON_READING_DUP_TREE_KEY` + `FAIL_ON_TRAILING_TOKENS`. A key
  named twice at any depth is NOT VERIFIED, "the UDIN verifier's answer named a key twice" (`:60`), never last-wins.
  - Stub mode `duplicate` (`udin_stub.py:14`, `:119`) sends `{"status":"NOT_FOUND","status":"VERIFIED"}`.
  - Suite: `e2e_udin_verification.py:152` plus the check that no `UDIN_VERIFIED` comes back.
  - A scratch test against Jackson 2.21 confirmed that a duplicate and a nested duplicate both raise "Duplicate field".
- **U2C-5: part C uses the harness's own C5 rules.**
  - `eval_harness.py:403` `stratum_verdict` and `:416` `metric_verdict` are pure helpers lifted out of `score()`, which
    now calls them (`:470-471`).
  - They are behaviour-identical: `score()` returns the same output as the HEAD copy on 3000 random inputs, and
    `scorer_checks()` passes 15/0 before and after.
  - `e2e_scanned_ocr.py:545` `report()` assesses each metric pooled AND per stratum:
    - a stratum's size is its page count;
    - a thin stratum is INSUFFICIENT and the metric INCONCLUSIVE;
    - `perStratum` is honoured;
    - with no record the metric is NOT_ASSESSED, and a REPORT record is REPORTED.
  - The probe now proves four paths: PASS, then INCONCLUSIVE (`minStratumSize` 4, three pages a stratum), then PASS
    with `perStratum` false, then REPORTED (`:574-630`).
  - The application of record is byte-identical after part C's uploads (`:538`). The docstring says the comparison
    path is proven with a probe record.
  - **Not done:** reading a bank's own `ocr_*` records on the bank's stack. That needs an OCR dataset in
    `helix.eval.dataset/1`, driven by `eval_harness.py`, and is recorded as a follow-up.
- **U2C-6: the strict list read is outside every upload transaction; strictness is kept.**
  - **The pre-read.** `TextExtractionService.java:58` `FileRef`, `:66` `OcrLanguagesRead`, `:72` `kind()` (ONE routing
    for `extract` and the pre-read), and `:95` `ocrLanguagesBeforeStore`.
    - It reads only on a tesseract deployment, and only when an image or PDF is among the documents.
    - UNREADABLE is 502 `OCR_LANGUAGES_UNREADABLE`, before anything is written.
    - AMBIGUOUS / INVALID are handed on: the document is stored with no OCR and a note.
  - **The extraction.** `runTesseract` (`:227`) never reads the list when handed a pre-read. If it is handed one with no
    decision, it fails closed with no read.
  - **The callers.** Each reads BEFORE its transaction:
    - `OriginationController.java:203-206` (upload);
    - `ChannelIntakeService.java:191-204`, after the replay check and before the counterparty call and the write;
    - `InboundMailController.java:106-108` with `InboundMailService.java:278` `ocrLanguagesBeforeAccept` and `:289`
      `accept(…, ocr)`.

    `OriginationService.java:547` `ocrLanguagesBeforeUpload` is not transactional. `:555` and `:586` are the entries
    that take the pre-read; the old signatures delegate with null, which reads in place.
  - **Changed output.** On a tesseract deployment with the list unreadable, these are refused 502 with nothing written:
    an image or PDF upload, a channel delivery carrying one (the channel sees the neutral "could not be received just
    now; nothing was applied"), and a mail accept promoting one.
    - Before, the document was stored with no OCR and a note.
    - A text-layer PDF is refused too, because whether a PDF is a scan is known only after the store and its
      quarantine check.
    - Provider `none` / `http` and text documents are unchanged and read nothing.
  - **Flag at merge:** `InboundMailService` is on the brief's no-edit list. It was edited minimally (one overload, one
    pre-read, one argument) because the owner's decision covers every upload transaction and the mail accept is one.
  - **Suite.** `e2e_scanned_ocr.py:355-378` asserts the 502 and that nothing was written (the application's documents,
    the DMS list, the `DOCUMENT_UPLOADED` count, no stub call), and that a text upload is still stored.
- **U2C-7: the two descriptions state only what is asserted** (`run_regression.py:278-279`, same hunk position).
  - `e2e_scanned_ocr`: "invalid" moved to part A, and the jurisdiction, unreadable and C5 wording matches the suite.
  - `e2e_udin_verification`: "provider none / stub unchanged" removed. It now asserts "not quarantined or rejected, no
    blocking UDIN finding" for VERIFIED (`:136`), NOT_FOUND (`:146`) and every NOT VERIFIED case (`:161`).
- **U2C-8: figure recall matches whole number tokens** (`e2e_scanned_ocr.py:450-473`). A token never starts inside a
  longer number and is taken whole, and each reference occurrence consumes one token of the OCR text (a multiset).
  Checked stack-free: 250.00 is not found in 1,250.00 or 250.005, 2,550.80 is not found in 12,550.80, and a trailing
  comma or full stop is not part of the figure.
- **U2C-9: one `UDIN_EGRESS_REFUSED` per document.** `open()` reports a refusal once; every UDIN through a refused gate
  is NOT VERIFIED with no call and no second event. Suite `e2e_udin_verification.py:243-251`: a five-UDIN certificate
  off the SCAN list gives five NOT VERIFIED, no stub hit, and exactly one new refusal.
- **U2C-10: the §2h docs match** (`INTEGRATIONS.md:843`). The stub modes include `trailing` and `duplicate`. `:812`
  states egress once per document, `:829` the duplicate key, and `:834` the budget (the egress check spent from it).
  The `Masters.tsx:76-77` note now says a jurisdiction record is refused and that an unreadable list refuses an image
  or PDF upload.

### Open questions: defaults applied

- **Q1 (relay authentication):** kept as built. Helix sends no credential and holds no relay secret. If one is ever
  needed, it is a network secret on the exact SCAN host only. No code change.
- **Q2 (a `NOT_SCANNED` document's UDINs):** a follow-up. The recommended default (no remote lookup for a quarantined
  document) needs a `DocumentIntegrityService` change (a no-edit file) and a new flag through `certificates.check`.
  Today's behaviour stands and is documented in §2h.
- **Q3 (global list):** kept global, with `requireGlobal` wired (U2C-1).

### Remediation for a jurisdiction record held from before the guard

The reader keeps refusing it as AMBIGUOUS (no OCR, the reason on every extraction). A governed change cannot retire
it, because approval on that line is now 400, so a DBA sets it INACTIVE:
`UPDATE master_records SET status = 'INACTIVE' WHERE master_type = 'OCR_LANGUAGES' AND jurisdiction IS NOT NULL AND status = 'ACTIVE';`
On PostgreSQL this runs in the config schema. Part B shows the effect.

### Proposed text for the integrator (do not take §9's bullet)

**CLAUDE.md**, one bullet after "**Every stored document is scanned and checked; only a quarantine changes anything**":

> **OCR languages are governed, and a UDIN leaves only to an approved relay** (U2c). Tesseract gets `-l` only from an ACTIVE `OCR_LANGUAGES/DEFAULT` (helix-common `OcrLanguages`, a closed code table); the argument is built from the table's values, never the payload. The record is global: a jurisdiction is 400 at submit, bulk and approval (`OcrLanguages.requireGlobal`, beside `CbsEndpointPolicy.requireGlobal`), and one held from before the guard reads AMBIGUOUS. The list is read strictly BEFORE the write transaction, by `TextExtractionService.ocrLanguagesBeforeStore`. It is read only on a tesseract deployment and only when an image or PDF is among the documents: the upload, a channel intake, a mail accept. An unreadable list is 502 `OCR_LANGUAGES_UNREADABLE` with nothing written. An invalid or ambiguous record stores the document with no OCR and says why; with no active record the command is today's. A NEW path that stores and extracts a document inside a transaction reads the list before it and passes it in. The Indic glossary pairs ship inactive in `IndicGlossarySeeds`, never in `defaults()`. `helix.dms.udin.provider=http` posts only `{udin, membershipNumber}`, and only to a host on the SCAN channel, checked once per document (one `UDIN_EGRESS_REFUSED`), within one time budget per document that the egress check is spent from. Redirects are never followed, and an unclear answer (a key named twice, trailing text) is NOT_VERIFIED. A document quarantined NOT_SCANNED still sends its UDINs (follow-up). `GET /origination/api/doc-intel/ocr` states the provider and the decision, never the command path. Suites: `e2e_indic_documents`, `e2e_scanned_ocr`, `e2e_udin_verification`.

**CLAUDE.md**, C5 bullet ("**Evaluation thresholds are governed configuration …**"), one sentence at its end:

> A measurement outside the harness (`e2e_scanned_ocr` part C) assesses through `eval_harness.stratum_verdict` / `metric_verdict`, never a second copy of the rules.

**`docs/DEPLOYMENT-HA-DR.md`**: no new row (no lock, scheduled job or per-instance cache). One sentence for §4's known
gaps:

> The `OCR_LANGUAGES` read runs before the upload's write transaction (U2c, U2C-6). The UDIN relay's SCAN egress decision is still read inside the document store's integrity check, once per document, as the http malware scanner's already is.

### What was compiled and run (no stack, no service started)

- `cd /home/user/CPS-LOS-u2fx-c && nice -n 10 timeout 1800 flock …/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21 -DskipTests -pl config-service,origination-service,counterparty-service -am clean package`:
  exit 0, run after the Java changes and again at the end.
  - `javap` on the helix-common embedded in `config-service.jar` shows `HttpCertificateVerifier.open()`,
    `verify(String, String, Gate, long)` and `OcrLanguages.requireGlobal`.
- `java -cp <origination-service.jar BOOT-INF/lib/*> scripts/ocr/OcrLanguagesSelfCheck.java ocr`: 54 passed, 0 failed.
  The `glossary` mode: 106 passed, 0 failed.
- `e2e_eval_harness.scorer_checks()`, stack-free: 15 passed, 0 failed, before and after the refactor. A scratch
  comparison of old and new `score()` over 3000 random inputs found them identical.
- `python3 scripts/check_migration_parity.py`: OK. No migration was added.
- `python3 scripts/check_http_client_timeouts.py`: OK.
- `python3 scripts/gen_http_client_inventory.py --check`: up to date.
- `python3 scripts/airgap_check.py`: 23 checks, 0 failed.
- `node frontend/scripts/ui-contract-lint.mjs --strict src/pages/Masters.tsx`: 0 violations. It ran with the main
  checkout's `node_modules` on `NODE_PATH`; nothing was installed.
- `python3 -m py_compile` on `e2e_scanned_ocr.py`, `e2e_udin_verification.py`, `udin_stub.py`, `eval_harness.py` and
  `run_regression.py`: OK.
- The new figure tokeniser was spot-checked stack-free (U2C-8 examples above).
- **Not run (the rules):** `e2e_scanned_ocr` parts B / C, `e2e_udin_verification`, and every other suite against a
  stack.

### For the integrator

- `mvn -DskipTests clean package`, because helix-common changed (`OcrLanguages`, `HttpCertificateVerifier`,
  `CertificateCheck`). Then the javap check.
- **Suites to run on the merged jars:**
  - `e2e_scanned_ocr` (both private stacks; part C needs tesseract plus Pillow ≥ 10.1, and is NOT RUN otherwise);
  - `e2e_udin_verification` and `e2e_indic_documents`;
  - `e2e_eval_harness` (the `eval_harness.py` refactor);
  - `e2e_document_integrity`;
  - `e2e_channel_intake` and `e2e_channel_intake_safeguards` (the intake pre-read);
  - `e2e_collateral_inbound` (mail accept);
  - `e2e_cross_lingual` and `e2e_prompt_injection` (OCR `http`: the pre-read must read nothing there);
  - the master suites that submit and approve records (`requireGlobal` in submit and approve).
- **Shared files to merge:**
  - `MasterDataService.java` (U1 a's sites, beside the CBS line);
  - `OriginationService.java`, `OriginationController.java` and `ChannelIntakeService.java` (near U1 f's create-path
    and intake edits);
  - `InboundMailService.java` / `InboundMailController.java` (no-edit list; see U2C-6);
  - `eval_harness.py` (pure refactor; re-run the equivalence if another lane changed `score()`);
  - `run_regression.py` (the lane's one hunk).
- **Behaviour change to carry in the PR text:** on a tesseract deployment, an unreadable OCR list now refuses image and
  PDF uploads, intake and mail accepts with 502 and nothing written (U2C-6).
- **Follow-ups:**
  - item 5 (scanned-PDF page rendering);
  - Q2 (a NOT_SCANNED document's UDINs);
  - the mail path's extraction still records no `ocrLanguages` and no note for AMBIGUOUS / INVALID;
  - a channel intake refused for the OCR list has no server-side log line (the class has no logger; the channel sees
    the neutral 502);
  - a governed retire path for a pre-guard jurisdiction record (today a DBA step);
  - bank-side OCR thresholds through an `eval_harness` OCR dataset.

## Round 3 — the verifier's residual items (uncommitted, for the integrator)

Round 2's line numbers for U2C-6 above are superseded by these. No stack, service or suite was run.

- **Item 1 (low): the OCR pre-read never hides a request's own refusal. Fixed.**
  - **Mail accept.** `InboundMailService.java:267` `ocrLanguagesBeforeAccept(mailItemId, req, actor)` reads the mail
    (read-only, outside the transaction) first. It skips the list read and returns the "not read" value when the mail
    is absent, not RECEIVED, delivered by the accepter, or names no deal Helix holds. The accept then gives its own
    404 / 409 / 403 / 400 / 404.
    - The SoD rule and the deal resolution are ONE function each, shared by the accept and its pre-read: `:287`
      `deliveredBy` and `:292` `acceptReference`, used at `:321` and `:328`.
    - `deliveredBy` is `ActorIdentity.same` (trimmed, canonical, case-insensitive). Before, the accept compared with
      `equalsIgnoreCase`. That is a strict superset for any named actor, so every accept refused before is still
      refused. It also keeps the pre-read and the gate from disagreeing on a canonically equal name.
    - `InboundMailController.java:109` passes the accepter.
  - **Upload.** `OriginationController.java:204` calls `origination.get(reference)` (its own read-only transaction, closed before the pre-read and the write transaction) before the
    pre-read, so an unknown deal is its own 404.
  - **Wording.** `TextExtractionService.java:76` `StoreAct` is passed into `ocrLanguagesBeforeStore` (`:116`, message
    `:128`).
    - `UPLOAD` keeps the upload's text byte for byte. It is used by the upload and by the channel intake
      (`OriginationService.java:523`); `ChannelIntakeService` is unchanged and still answers the channel neutrally.
    - `MAIL_ACCEPT` (`InboundMailService.java:280`) reads "…; the mail was not accepted, an attachment that may need
      OCR was not stored and nothing was written — accept it again once the list can be read".
  - **Suite.** `e2e_scanned_ocr.py:376-379`: with config-service stopped, an image upload to an unknown deal is 404
    "No application" and no tesseract process runs. Not run here. The docstring and the `run_regression.py:278`
    description say so.
  - **Follow-up:** a suite case for the mail accept's own refusals with the list unreadable. It needs a mail ingested
    on the private stack, and was not written blind.
- **Item 2 (nit): the unused `@Transactional` overloads are deleted. Fixed.**
  - `git grep` over the whole repository (every service, helix-common, scripts, frontend, docs) found no caller of
    `OriginationService.uploadDocumentFile` (4 args), `uploadDocumentFromIntake` (6 args) or `InboundMailService.accept`
    (3 args). The only hits were the overloads themselves, the frontend's own `uploadDocumentFile` API client (HTTP,
    not the Java method), handoff prose and a comment in `e2e_doc_ocr.py`. All three were deleted.
  - Their javadoc moved onto the remaining entries: `OriginationService.java:551` and `:575`, and
    `InboundMailService.java:314`.
  - **Hardening beside it.** The remaining in-transaction entry `TextExtractionService.extract(…, ocr)` (`:181`) now
    treats a null `ocr` as the "not read" value (`:70` `NOT_READ`), never as a read in place. So no strict config read
    can run inside a write transaction even if a future caller passes null: a document that would need tesseract runs
    no OCR, with the existing note. Only the 3-argument `extract` (`:172`, no caller, outside a transaction) reads in
    place. The Round 2 sentence "the old signatures delegate with null, which reads in place" no longer holds.
- **Item 3 (nit): the figure-recall token rule reads a figure after a currency point. Fixed.**
  - `e2e_scanned_ocr.py:456` is now `NUM = re.compile(r"(?<!\d)(?<!\d[.,])\d[\d,]*(?:\.\d+)?")`.
  - Proof, a `python3 -c` over `number_tokens`:
    ```
    'Rs.250.00' -> ['250.00'] | 250.00 found: True
    '1,250.00' -> ['1,250.00'] | 250.00 found: False
    '250.005' -> ['250.005'] | 250.00 found: False
    'Share capital 250.00' -> ['250.00'] | 250.00 found: True
    'Rs.1,250.00, Rs.250.00' -> ['1,250.00', '250.00'] | 250.00 found: True
    ```
    The old pattern gave `[]` for 'Rs.250.00'.
- **Proposed CLAUDE.md text (Round 2):** after "reads the list before it and passes it in", optionally add: "The
  pre-read never hides the request's own refusal: an unknown deal is 404, and a mail the accept refuses is not read
  for."
- **Checks run.**
  - `nice -n 19 timeout 1800 flock …/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21 -DskipTests -pl origination-service -am compile`:
    exit 0, no ERROR lines, and `TextExtractionService$StoreAct.class` is freshly written.
  - `py_compile` of `e2e_scanned_ocr.py` and `run_regression.py` (pycache prefixed to the scratchpad): OK.
  - `check_http_client_timeouts.py`, `gen_http_client_inventory.py --check` and `check_migration_parity.py`: all OK.
  - A stale `scripts/__pycache__` (git-ignored, left by an earlier round) was removed.
