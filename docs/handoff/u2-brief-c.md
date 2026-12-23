# Fast build, week U2, lane c: brief

Read `docs/handoff/u2-brief-common.md` first; its rules bind this lane.

**Lane c: document AI depth (re-scoped, plan §1.1).** It covers:
- **The missing glossary pairs.** `ta`, `bn`, `te`, `gu`, `kn`, `ml`, `pa` and `or`, each to and from `en`: 16 new `TRANSLATION_GLOSSARY` records, seeded inactive.
- **A governed tesseract language list.** A new `OCR_LANGUAGES` master, passed to tesseract as `-l`.
- **A scanned-document accuracy measurement** on synthetic scans. Its thresholds are governed, and none is shipped.
- **The UDIN `http` verifier**, with its host on the SCAN egress channel. There is no detector work: `LanguageDetector` already covers the Indic scripts.

**Nothing moves until a bank switches it on.** With no record changed, every translation prompt, tesseract command line (while config-service answers; on its outage a tesseract deployment runs no OCR and says why, decision 2), integrity report and figure of record is byte-identical. The one deliberate exception is item 5, if built: under `tesseract` a scanned PDF is OCR'd page by page instead of failing; record it in handoff §6 as a changed output. The shared stack (OCR `none`, UDIN `none`) never reads the new record on any extraction and makes no new call.

**Branch, block, handoff.** Branch `claude/ubi-u2-c-document-ai`. Block `420`–`429` on every service (origination `V106.420`–`429`), none expected (the floors are origination `V106.310` and config `V2.290`, each on both lines; use `V106.420` only if something must persist, with its twin and a rows-present proof). Config seeder `@Order(40)`. Handoff `docs/handoff/u2-lane-c.md`. No U1 lane's code is needed.

**What this lane builds on** (verified on `product/base` at `3633ce64`; re-check each verbatim at `<cut>`):
- **OCR command.** origination `service/TextExtractionService.java`:
  - `:58-60` `@Value("${helix.ocr.tesseract.cmd:tesseract}")`, selected at `:138` `case "tesseract" ->`;
  - `:162` `new java.util.ArrayList<>(java.util.List.of(tesseractCmd, in.getAbsolutePath(),` / `:163` `outBase.getAbsolutePath()));`, with no `-l`;
  - `:164` the `-c preserve_interword_spaces=1` pair, then `:165` `new ProcessBuilder(cmd)` (no shell).
- **OCR result.** `:47` `record ExtractedText(String text, int pageCount, String method, boolean ocrUsed, String note)`. At `:127` a scanned PDF's bytes go to tesseract as they are (`runOcr(bytes, "Scanned/image PDF (no embedded text)")`), and `:128` rebuilds the result (`new ExtractedText(ocr.text(), pdf.pageCount(), ocr.method(), ocr.ocrUsed(), ocr.note())`). Tesseract cannot read a PDF, so this ends at `:174-176` "Tesseract returned no output". The `http` provider's egress refusal returns `ocrUsed` false (`:215`).
- **OCR callers**, inside the upload transaction: `OriginationService.java:536` `@Transactional`, `:584` `textExtraction.extract(fileName, contentType, bytes)`, `:627` `detail.put("ocrUsed", extracted.ocrUsed());`. The inbound-mail caller is `InboundMailService.java:328-330`; it audits no extraction detail.
- **Glossary.** helix-common `lang/TranslationGlossary.java`:
  - `:69-95` `defaults()` holds `hi-en`, `en-hi`, `mr-en`, `ar-en` and `en-ar`, seeded by `MasterSeeder.java:851-858`;
  - `:121` `if (Boolean.FALSE.equals(p.get("active"))) return null;`: an inactive payload is never validated.
- **Glossary reads.** In `CrossLingualService.java`:
  - an inactive record reads `NONE` (`:225`);
  - on a config outage `:229` uses `TranslationGlossary.defaults().get(key)` WITHOUT reading `active`, so a pair in `defaults()` would go live on every outage;
  - `:82` sets `GLOSSARY_TTL_MS = 5_000`.
  - `CrossLingualController.java:93-104` lists a pair only when it has terms or a MASTER source.
- **UDIN.** helix-common `dms/integrity/CertificateCheck.java`:
  - `:42-48` `"stub".equals(p) ? new ContractStub(stubKnown) : new NoProvider()`, with a bank's own bean first;
  - `:65` reads at most 5 UDINs. The mismatch and future-year checks `continue` before `:110` `v = verifier.verify(u, member);`;
  - `CertificateVerifier.java:11-31` declares `Outcome {VERIFIED, NOT_FOUND, NOT_VERIFIED}`, "Never throws";
  - the check runs in the store's transaction (`DocumentIntegrityService.java:96-98`; `:165` `drafts.addAll(certificates.check(text))`). It is NOT_RUN only for a signature match (`:140-143`, `INFECTED`); a fail-closed `NOT_SCANNED` quarantine still runs it.
- **The pattern to copy.**
  - `HttpMalwareScanner.java:65` `egress.check(LlmEgressPolicy.Channel.SCAN, url)` before any byte;
  - `:78` `HelixRestClients.named("common.malware-scanner")`, redirects NEVER, on the JDK transport; `:84` `.timeout(spec.readTimeout())`. `noProxy()` is URL_CONNECTION only and "does nothing on the JDK transport" (`HelixRestClients.java:288-294`);
  - `MalwareScanService.java:44-56` (`SCAN_EGRESS_REFUSED`, engine, `AiSafety`).
- **Egress.** `LlmEgressPolicy.java:69` `public enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER }`; `:101` the loopback SCAN boot list; an `LLM_EGRESS_ALLOWLIST` record `{host, channels, purpose}` (fixture `e2e_connector_hub.py:270`).
- **Seeding and reads.** `ServicingSeeder.java:25-26` `@Component @Order(30)`, absent-only via `masters.seedIfAbsent`, which does not validate. helix-common `privacy/ConfigMasters.java:51` `listActive(type)` is a strict read (2 s / 8 s), built as at `CrossLingualService.java:115`; it returns every ACTIVE-status record of the type, each with its jurisdiction. A non-throwing validator twin to copy: `facility/ServicingPolicy.java:92` `public static List<String> problems(String recordKey, Map<String, Object> payload) {`.

**Decided, not open** (the most conservative option each time; record each in the handoff):
1. The Indic pairs go in a NEW class, never in `defaults()`.
2. An `OCR_LANGUAGES` record that cannot be trusted runs no tesseract, and says why; it never falls back to an unstated language. That covers a record that is unreadable, invalid or jurisdiction-scoped.
3. The UDIN verifier reuses the SCAN channel (plan §1.1 and the §2 themes table).
4. No accuracy threshold is in code (CLAUDE.md, Theme C5), and none is seeded.
5. No migration. Provenance goes on the audit detail, not on the `Document` row, because the entity is the API body (`OriginationController.java:197`).
6. A UDIN relay call is bounded per document, not per UDIN: one time budget equal to the timeout for the whole document; UDINs left when it is spent are NOT_VERIFIED with no call (the check runs inside the store's transaction on the one SQLite writer).
7. `OCR_LANGUAGES` is global: this week the reader refuses a jurisdiction-carrying ACTIVE record (AMBIGUOUS), and the `requireGlobal` line for `MasterDataService` `:94-96` / `:162-163` is proposed in handoff §9 (common brief, "Global-only masters").

**Priority and cut lines.**
- **Tier 1 (must):** items 1 and 2, with `e2e_indic_documents` and `e2e_scanned_ocr` parts A and B.
- **Tier 2 (must):** item 3, with `e2e_udin_verification`, the air-gap check, the posture row and §2h.
- **Tier 3:** item 4 (part C), then item 5. Cut item 5 first. If it is cut, part B asserts that the recording stub received the scanned PDF's bytes as they are (its input starts `%PDF`), which is today's path, and part C (where real tesseract runs) asserts today's no-text note for it. A recording stub cannot show tesseract's own refusal.

### Items

1. **The Indic glossary pairs.**
   - **Data.** New helix-common `com.helix.common.lang.IndicGlossarySeeds.pairs()` holds 16 keys (`ta-en`, `en-ta` … `or-en`, `en-or`) in the `pair` shape (`:97-114`). The label comes from `LanguageDetector.nameOf`. About 8 core terms per pair (term loan, working capital, loan, borrower, collateral, guarantee, interest rate, balance sheet), mirrored in the reverse pair. `illustrative:true`, `active:false`, and a note that a qualified translator and the bank's credit policy review it. `TranslationGlossary.java` is unchanged.
   - **Seeder.** New `config-service/.../seed/DocumentAiDepthSeeder.java` `@Order(40)`, absent-only through `masters.seedIfAbsent(TranslationGlossary.MASTER_TYPE, key, null, payload, …)` (the constant, never a string literal).
   - **Validation.** Each payload is checked first as `TranslationGlossary.validate(key, <copy with active:true>)`. A refused record stays absent and is logged; the seeder is wrapped in try / `log.error`. A bank activates a pair as a maker-checker version with `active:true`.
2. **`OCR_LANGUAGES`.**
   - **Record.** `OCR_LANGUAGES/DEFAULT` `{languages: [ISO 639-1], label?, illustrative?, active?, note?}`.
   - **Validator.** helix-common `com.helix.common.lang.OcrLanguages.validate(type, key, payload)`, static, in `gate()` after `:136`.
     - Its ONE closed table: `en eng · hi hin · mr mar · ne nep · bn ben · pa pan · gu guj · or ori · ta tam · te tel · kn kan · ml mal · ar ara · ur urd · fr fra`, a subset of `LanguageDetector.supported()` (`:269-270`).
     - It returns 400 for a key other than `DEFAULT`, an unknown payload key, `languages` absent or not a list of strings, 0 or more than 5 codes, a duplicate or untabled code, a non-boolean `active` or `illustrative`, or a label / note that has markup or is over 200 characters. Inactive payloads are validated too. A non-throwing `problems(key, payload)` (as `ServicingPolicy.java:92`) backs both `validate` and the reader.
   - **Reader.** New origination `service/OcrLanguageReader.java`, read once per document on EVERY tesseract extraction with no cache (no new in-JVM state). States, decided in this order:
     - UNREADABLE (the strict read failed);
     - AMBIGUOUS (any ACTIVE-status record carrying a jurisdiction, whatever its `active` flag, or more than one global record);
     - NOT_GOVERNED (no ACTIVE-status record, or `active:false`): the command is byte-identical;
     - INVALID (`problems()` non-empty);
     - GOVERNED: `["-l", "eng+hin"]`, built from the table's constant values only, in the record's order, joined `+`, re-validated.
     - UNREADABLE, AMBIGUOUS and INVALID run no OCR: `new ExtractedText("", 0, "OCR_TESSERACT", false, <reason>)` (`ocrUsed` false, as `:215`).
     - The decision is a pure static function in helix-common `OcrLanguages` (the read's outcome and its records in, the state, argument, version and reason out). The origination reader only reads and calls it. So part A covers every state stack-free, including INVALID and "more than one global record": neither is reachable through the API, because `gate()` refuses an invalid payload and a line holds one ACTIVE record.
   - **Hook (lane-own).**
     - An `@Autowired(required = false)` field after `:64`.
     - One read at the top of `runTesseract` (`:152`), so a refusal writes no temp file (item 5 reads it once before its page loop and hands the same answer to every page).
     - `cmd.addAll(use.args())` after `:163`, so `-l` comes before `-c`.
     - A null field is byte-identical; `http` (`runHttpOcr`, `:192-247`) and `none` are untouched.
   - **Provenance.** `ExtractedText` gains a nullable `ocrLanguages` (`"eng+hin@v<version>"`) and a 5-argument constructor, so the other calls stay as they are. Every result of a run that passed `-l` carries it, failures (timeout, non-zero exit) included. One call changes: `:128` must pass `ocr.ocrLanguages()` through (a 6-argument call), or a scanned PDF loses it. `DOCUMENT_UPLOADED` adds `ocrLanguages` after `:627` only when it is non-null. The inbound-mail path records none (handoff §7 follow-up).
   - **Read.** New `OcrLanguagesController` `GET /origination/api/doc-intel/ocr`, read-only, with the readers of `/api/doc-intel/languages`. It states the provider (never the command path), the state, codes, argument, version and reason. It says it cannot see the installed traineddata.
   - **Seed** (validated first, by `DocumentAiDepthSeeder`): `["en"]`, `active:false`, `illustrative:true`. **Catalogue:** `Masters.tsx` after `:75`, family "Documents, CAD & CAM", with a payload note (the closed code table, global only); never a cut item.
3. **The UDIN `http` verifier.**
   - **Client.** New helix-common `dms/integrity/HttpCertificateVerifier`, mirroring `HttpMalwareScanner`. Client `common.udin-verifier` through `HelixRestClients` on the JDK transport: connect ≤ 2 s, read `helix.dms.udin.timeout-ms:${HELIX_DMS_UDIN_TIMEOUT_MS:5000}`, no proxy and redirects NEVER as `.jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER).proxy(HttpClient.Builder.NO_PROXY))` (`noProxy()` does nothing there). Each request's `.timeout(…)` is the document's remaining budget (decision 6), never more than `spec.readTimeout()`. It is sent through `HelixRestClients.send` (`HelixRestClients.java:127-133`), whose deadline covers the headers AND the body, with a capped body handler: keep at most 4 KB + 1 byte, then cancel the subscription and complete. Never read an `ofInputStream()` body after `send` returns: past the headers that read has no bound (`CommodityBrokerHttp.java:49-64` does this; do not copy it).
   - **Construction.** `CertificateCheck` (`:42-48`) gains `helix.dms.udin.http-url:${HELIX_DMS_UDIN_HTTP_URL:}`, the timeout, `ObjectProvider<LlmEgressPolicy>` (`getIfAvailable(LlmEgressPolicy::bootOnly)`) and `ObjectProvider<AuditService>`, all as `@Value` defaults with no `application.yml` edit. The order is a bank's bean, then `http`, then `stub`, then `none`.
   - **Egress first.** SCAN is checked before any byte. A refusal is NOT_VERIFIED ("the UDIN verifier's host is not on the SCAN egress allow-list"), audited `UDIN_EGRESS_REFUSED` (engine, `AiSafety`, host, `bytesSent 0`). `http` with no URL is NOT_VERIFIED, no call.
   - **Wire.** `POST {"udin", "membershipNumber"}` only, never the document's bytes, text, name or subject, and no credential header (an internal relay's authentication is an open question for handoff §8). Only an HTTP 200 `{"status":"VERIFIED"|"NOT_FOUND"}` of at most 4 KB maps to its outcome. Anything else is NOT_VERIFIED with a plain reason: any other status (another 2xx, 3xx never followed, 4xx, 5xx), malformed, oversize, timeout, unknown status. Each reason is one of the verifier's own fixed sentences, never an exception's message (it can carry the URL's path or query).
   - **Evidence and bounds.** Evidence holds `verifierHost` only, never path or query. `describe()` states `http` and the host; for `none`, `stub` and a bank's bean it stays byte-identical. The store transaction is bounded by decision 6: at most five UDINs (`:65`) and one budget per document, equal to the resolved read timeout. The local checks never call.
   - **Where the budget lives.** `check()` takes one deadline per call and hands the remaining time to the http verifier on each call (a budgeted method on `HttpCertificateVerifier`). The `CertificateVerifier` interface is unchanged, so a bank's bean is not budgeted. A remaining time of zero or less is NOT_VERIFIED ("the per-document verification time was spent") with no call. Keep no per-document state on the bean: it is one shared instance serving concurrent uploads.
   - **A quarantine still verifies.** A fail-closed `NOT_SCANNED` document still reaches `certificates.check` (`DocumentIntegrityService.java:140-165`), so its UDINs (two pattern-checked strings) go to the relay. Refusing them needs a `DocumentIntegrityService` change, which no lane makes. Record it in handoff §7 as a follow-up and in §8 as an open question.
   - **Docs.** Regenerate `docs/HTTP-CLIENT-INVENTORY.md`. Add a posture row after `docs/DEPLOYMENT-AIR-GAPPED.md:20`, and `### 2h. A UDIN verification relay → document integrity (U2c)` before `docs/INTEGRATIONS.md:798`, with the wire and the two keys (SCAN host, provider config).
   - **`airgap_check.py`.** Check `UDIN` after `:201`, docstring line after `:9`: `http` must be internal and on the SCAN list (else FAIL), `stub` is WARN, `none` is PASS.
4. **The accuracy measurement** (`e2e_scanned_ocr` part C).
   - **Pages.** Synthetic statement pages drawn with Pillow (`ImageFont.load_default(size)`, no repo font). Two strata: CLEAN, and NOISY (fixed-seed noise, a 0.8° rotation, a JPEG round-trip).
   - **Measures.** Through the real upload: CER, WER and figure recall, each with numerator and denominator. Every figure is reported found or missing.
   - **Thresholds.** Read from `EVAL_ACCEPTANCE` records `ocr_cer` and `ocr_wer` (at most) and `ocr_figure_recall` (at least), if a bank authored them (the key fits `AiMeasurementMasterValidator.java:38` `METRIC`), on the config-service the measurement runs against. None ships, so each is NOT_ASSESSED. To prove the comparison path, the suite authors one trivially met record on its private config (`ocr_cer`, `<=`, threshold 1, maker-checker), expects PASS for it, then retires it. Each metric is pooled AND per stratum (Theme C5). The suite prints each image's sha256 and the tesseract / traineddata versions.
   - **Stack.** Its own private config and origination with `HELIX_OCR_PROVIDER=tesseract` and the REAL binary (`HELIX_OCR_TESSERACT_CMD` unset), never part B's recording stub.
   - **When it runs.** Only with `tesseract` on PATH and Pillow 10.1 or later importable (`load_default(size)` needs it); otherwise NOT RUN, with the reason, which is neither a pass nor a fail (parts A and B still run). An Indic stratum also needs its traineddata, a system font and Pillow raqm. The lane may install tesseract in its own container only.
5. **Scanned PDF through tesseract** (cut first).
   - **Render.** At `:127` render each page with PDFBox `PDFRenderer` (already in helix-common; add no dependency) at 300 DPI to a temp PNG, OCR it and delete it. `OCR_LANGUAGES` is read once per document, before any page is rendered (a refusal renders nothing), and every page gets the same argument. A page PDFBox cannot render is named in the note.
   - **Bounds.** `helix.ocr.pdf.max-pages:10` and `helix.ocr.pdf.time-budget-seconds:120`, as `@Value` defaults. Each page's tesseract wait is the smaller of today's 60 s and the budget left, and no page starts once the budget is spent. Pages left out are named in the note.
   - **Pages.** Joined with form feeds, which the page view already splits on (`CrossLingualService.java:142` "pages on form feeds").
   - **Suite** (part B, on the recording stub): an image-only 3-page PDF gives three stub calls, each on a PNG (its input starts with the PNG signature) with the same `-l`, the pages joined with form feeds; a 12-page one stops at 10 and the note names pages 11 and 12.

**New masters:** `OCR_LANGUAGES` (plus 16 new records of the existing `TRANSLATION_GLOSSARY`).
**New create-request fields:** none.
**New ProtectedActions / model call sites / prompts:** none, so `e2e_ai_safety_boundary.py:45` `INVENTORY` and `sbom/` are unchanged.
**In force:** nothing lane c seeds.

**Suites.** Each wraps `_ai_safety_harness.Stack` (never edited): OS-assigned ports, all twelve `*_SERVICE_URL`s pinned. Registered after `e2e_cross_lingual` (`run_regression.py:276`).
- **`e2e_indic_documents`** (the `e2e_cross_lingual` services):
  - The 16 records are `active:false` and `illustrative:true`. Each payload re-submitted with `active:true` is `PENDING_APPROVAL` (the status the API answers, `MasterDataService.java:39`), then rejected by a checker.
  - `/api/doc-intel/languages` lists no Indic pair. A stack-free Java check asserts `defaults().keySet()` is exactly the shipped 5.
  - A UTF-8 page in each of the 8 scripts is detected in its language (`/pages`).
  - On a `ScriptedProvider`, an inactive `ta-en` reads `NONE`, with no rendering in the prompt. After maker-checker activation it reads `MASTER` with its renderings (wait out the 5-s TTL as `e2e_cross_lingual.py:462` does). It is then restored.
  - Figures and state of record are byte-identical.
- **`e2e_scanned_ocr`.**
  - **A** (stack-free `scripts/ocr/OcrLanguagesSelfCheck.java`, run with `java -cp <libs>/*` against the helix-common embedded in `origination-service.jar`'s `BOOT-INF/lib/`, as `e2e_ai_safety_boundary.py:194-211` does; the `e2e_indic_documents` `defaults()` check runs the same way): every validator refusal; hostile codes (`eng;rm`, `../x`, `-l`); the argument built from the table only; every state of the pure decision (UNREADABLE, AMBIGUOUS for a jurisdiction and for two global records, NOT_GOVERNED, INVALID, GOVERNED).
  - **B** (config and origination, `HELIX_OCR_PROVIDER=tesseract`, `HELIX_OCR_TESSERACT_CMD` = a recording stub copied to a temp dir):
    - with no active record the argv is exactly today's; the seeded payload re-submitted through the API passes the validator (`PENDING_APPROVAL`, then rejected by a checker so the store is unchanged); activation gives `-l eng+hin`, then `tam`; bad payloads are 400;
    - a jurisdiction record reads AMBIGUOUS and no process runs; config stopped LAST (its process from `stack.procs`) reads UNREADABLE and no process runs; the application of record is byte-identical throughout;
    - the audit detail and `GET …/doc-intel/ocr` are checked; the stub's "Failed loading language" exit gives the existing note.
  - **C**: item 4.
- **`e2e_udin_verification`** (config, counterparty, origination).
  - **Origination** points at `scripts/udin_stub.py` on 127.0.0.1, in modes VERIFIED, NOT_FOUND, 500, 204, unknown status, slow (headers late), slow body (headers at once, the body stalled), malformed, oversize and redirect. Each mode's outcome is checked; the body is exactly the two keys; a redirect target is never hit; with five UDINs of one membership number (so none is a mismatch) in slow or slow-body mode, the upload takes at most one budget (set a short `HELIX_DMS_UDIN_TIMEOUT_MS`) and the UDINs after the first are NOT_VERIFIED with no call.
  - **Counterparty** boots with `HELIX_SCAN_EGRESS_ALLOWED_HOSTS=127.0.0.1` and the verifier at `localhost:<stub>`. The call is refused and audited, and nothing reaches the stub. A DATA record does not open it; a SCAN record does (maker-checker, then `stack.invalidate_llm()` as `e2e_connector_hub.py` does after `:270`, since the egress records are cached).
  - A mismatch, a future year, no UDIN and a signature-matched (EICAR) document make no call. The bytes (sha256) and the application are byte-identical.
- **Re-run, unchanged:** `e2e_cross_lingual`, `e2e_document_integrity`, `e2e_ai_safety_boundary`, `e2e_report_intelligence`, `e2e_smoke`. `e2e_airgap_check` gains a UDIN plant after `:95` and a default-PASS check after `:82`.

**Shared files: lane c's anchors** (verbatim; see "Coordination" in the common brief).
- `MasterController.gate()` after `if (dataProtection != null) dataProtection.validate(…)` (`:136`); no field pair. Lane e hooks after `:121`, lane f after `:146`.
- `Masters.tsx` after `NOTING_TYPE` (`:75`). `TRANSLATION_GLOSSARY` is already seeded and has no entry at the cut, and it is NOT among the 12 types U1 e adds (`docs/handoff/u1-brief-e.md:20-28`). Do not add it (so the merge never holds it twice); write in handoff §7 that the merged catalogue must list it, and the integrator adds one entry after the merge if U1 e did not (common brief, "The masters catalogue").
- `run_regression.py` after `e2e_cross_lingual` (`:276`), all three suites in one hunk. Lane b inserts after `e2e_fx_persistence` (`:279`). `e2e_lifecycle_rekyc` (`:320`) stays LAST.
- `OriginationService.java` after `detail.put("ocrUsed", extracted.ocrUsed());` (`:627`). U1 f's `branchCode` is expected in the create path (`:277`, `:291`).
- `airgap_check.py` (U1 d's single-owner file; d's region is `check_modules`, `:287-312`): one docstring line after `OCR / SCAN …` (`:9`) and the `UDIN` check after the SCAN `else` row (`:201`).
- `e2e_airgap_check.py`: the default-PASS check after the `EGRESS_BROKER` check (`:80-82`) and the plant after the SCAN plant (`:95`). If U1 d adds a plant, it sits with the `MODULE_AICAM` plants (`:108-111`).
- Lane c's alone in U2: `TextExtractionService.java`, `CertificateCheck.java`, `DEPLOYMENT-AIR-GAPPED.md` (after `:20`), `INTEGRATIONS.md` (before `:798`).
- `docs/HTTP-CLIENT-INVENTORY.md`: regenerated for `common.udin-verifier`. At the merge the integrator re-runs the generator.
- No `config/base-posture/in-force.d/` file: nothing lane c seeds is in force.

**Do NOT edit:**
- `TranslationGlossary.java`, `MasterSeeder.java`, `CrossLingualService.java`, `LanguageDetector.java`, `HttpMalwareScanner.java`, `MalwareScanService.java`, `ProtectedAction.java`, `LlmEgressPolicy.java`, `InboundMailService.java`;
- `DocumentStoreService.java`, `DocumentIntegrityService.java` (common brief, "The DMS");
- `MasterDataService.java` (U1 a's `requireGlobal` sites);
- `e2e_cross_lingual.py`, `e2e_document_integrity.py`, `e2e_ai_safety_boundary.py`, `_ai_safety_harness.py`;
- `DEPLOYMENT-HA-DR.md` (no row expected; any goes in handoff §9), any `application.yml`, `CLAUDE.md`.

**Mutation proofs:** drop the SCAN check · follow redirects · map a non-2xx to NOT_FOUND · pass the payload string to `-l` · always pass `-l eng` · treat AMBIGUOUS as NOT_GOVERNED · treat UNREADABLE as NOT_GOVERNED · treat INVALID as NOT_GOVERNED (part A) · lift the 4 KB cap · read the body after `send` returns (slow-body mode) · drop the per-document budget · move a pair into `defaults()` · seed a pair active.

**Proposed CLAUDE.md text:** one bullet after "Every stored document is scanned and checked; only a quarantine changes anything":

> **OCR languages are governed, and a UDIN leaves only to an approved relay** (U2c). Tesseract gets `-l` only from an ACTIVE `OCR_LANGUAGES/DEFAULT` (helix-common `OcrLanguages`, a closed code table). The argument is built from the table's values, never the payload. An unreadable, invalid or jurisdiction-scoped record runs no OCR and says why; with no active record, the command is today's. The Indic glossary pairs ship inactive in `IndicGlossarySeeds`, never in `defaults()`. `helix.dms.udin.provider=http` posts only `{udin, membershipNumber}`, and only to a host on the SCAN channel (`UDIN_EGRESS_REFUSED`), within one time budget per document. Redirects are never followed, and an unclear answer is NOT_VERIFIED. Suites: `e2e_indic_documents`, `e2e_scanned_ocr`, `e2e_udin_verification`.
