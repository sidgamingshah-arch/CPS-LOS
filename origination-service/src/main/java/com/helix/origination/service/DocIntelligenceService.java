package com.helix.origination.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.llm.Abstention;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptFence;
import com.helix.common.llm.PromptSafety;
import com.helix.common.web.ApiException;
import com.helix.origination.dto.DocIntelDtos.DocCheckFinding;
import com.helix.origination.dto.DocIntelDtos.DocCheckResponse;
import com.helix.origination.dto.DocIntelDtos.NormaliseResponse;
import com.helix.origination.dto.DocIntelDtos.TranslateResponse;
import com.helix.origination.dto.Dtos.AddFacilityRequest;
import com.helix.origination.dto.Dtos.SpreadFromExtractionRequest;
import com.helix.origination.entity.DocExtraction;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.DocExtractionRepository;
import com.helix.origination.repo.DocumentRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * GenAI document intelligence (PRD: multilingual extraction, casual→legal language,
 * document checks). All outputs are <b>AI suggestions</b> — audited as AI events,
 * gated by a human confirm, and never auto-applied to the deterministic figure path.
 * The heuristics here stand in for the LLM/extraction service at the platform boundary.
 */
@Service
public class DocIntelligenceService {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Logger log = LoggerFactory.getLogger(DocIntelligenceService.class);

    private final DocumentRepository documents;
    private final DocExtractionRepository extractions;
    private final LoanApplicationRepository applications;
    private final AuditService audit;
    private final com.helix.common.governance.AiGovernanceClient governance;
    private final LlmClient llm;
    /** Spread engine — used to AUTO-draft a spread from a confirmed FS extraction. {@code @Lazy}
     *  keeps the wiring cycle-free and the draft is advisory (never confirms the spread). */
    private final OriginationService origination;
    /** Collateral intelligence — a confirmed collateral-document extraction routes here to produce a
     *  SUGGESTED {@code CollateralExtraction} (which materialises a real {@code Collateral} only on a
     *  further human confirm). {@code @Lazy} keeps the wiring cycle-free. */
    private final CollateralIntelligenceService collateralIntel;
    /** Cross-service link to counterparty-service for advisory borrower-profile prefill suggestions. */
    private final com.helix.origination.client.CounterpartyClient counterparties;

    /** E1: a document the integrity gate quarantined or a person rejected is never read for an extraction. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.dms.integrity.DocumentIntegrityService integrity;

    /** E3: the governed TRANSLATION_GLOSSARY read (strict, with the labelled built-in fallback) for the snippet translator. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    @Lazy
    private CrossLingualService crossLingual;

    public DocIntelligenceService(DocumentRepository documents, DocExtractionRepository extractions,
                                  LoanApplicationRepository applications, AuditService audit,
                                  com.helix.common.governance.AiGovernanceClient governance, LlmClient llm,
                                  @Lazy OriginationService origination,
                                  @Lazy CollateralIntelligenceService collateralIntel,
                                  com.helix.origination.client.CounterpartyClient counterparties) {
        this.documents = documents;
        this.extractions = extractions;
        this.applications = applications;
        this.audit = audit;
        this.governance = governance;
        this.llm = llm;
        this.origination = origination;
        this.collateralIntel = collateralIntel;
        this.counterparties = counterparties;
    }

    // --------------------------------------------------- extraction (suggest → confirm)

    @Transactional
    public DocExtraction extract(Long docId, String actor) {
        Document doc = documents.findById(docId).orElseThrow(() -> ApiException.notFound("No document: " + docId));
        if (integrity != null && doc.getStoredDocId() != null) {
            String refused = integrity.refusalFor(doc.getStoredDocId());
            if (refused != null) throw ApiException.conflict(refused + " — no extraction is drawn from it");
        }
        LoanApplication app = applications.findById(doc.getApplicationId()).orElse(null);
        String ref = app == null ? "?" : app.getReference();
        // Gate: doc-intel is a governed AI capability. The jurisdiction-scoped check
        // means a bank can switch AI off for, say, CBUAE while keeping it on for RBI.
        governance.enforce(com.helix.common.governance.AiCapability.DOC_INTEL,
                app == null ? null : app.getJurisdiction());
        String type = doc.getClassifiedType() == null ? "OTHER" : doc.getClassifiedType();
        String lang = detectLanguage(doc.getFileName());
        String docText = doc.getExtractedText();
        boolean hasText = docText != null && !docText.isBlank();
        String sourceStatus = hasText ? DocExtraction.SOURCE_TEXT : DocExtraction.SOURCE_NO_TEXT;

        Map<String, Object> fields = new LinkedHashMap<>();
        double conf;
        String model;
        boolean contentDerived = false;
        // HONEST EXTRACTION: when the document's REAL text is present (uploaded via the multipart
        // /documents/upload path → PDFBox / UTF-8 / OCR), derive the fields FROM that text with a
        // deterministic content parser. The values then come from the document itself, each citing
        // the line it was read from.
        if (hasText && parseFieldsFromText(type, docText, fields) > 0) {
            contentDerived = true;
            conf = 0.90;                                   // overall confidence of the content parse
            model = DocExtraction.MODEL_CONTENT_PARSER;    // document-derived (for the UI)
        } else {
            // NO_SOURCE_TEXT / nothing recognised (5.3.10). This branch used to fill the per-type
            // template with per-deal values at 0.86-0.97 confidence "so a demo is never empty": a
            // borrower's revenue, a CIN and an incorporation date, none read off any document,
            // published as measured readings. The keys are kept, so the reviewer still sees what this
            // document type is expected to hold, but every field is a labelled PLACEHOLDER with no
            // confidence and no citation, and the row as a whole states no confidence. Governance
            // keys on the persisted model: such a row can never pre-fill a spread
            // (SYNTHETIC_EXTRACTION) and routes nowhere a figure could land.
            fields.clear();
            placeholderFields(type, fields, app);
            conf = DocExtraction.CONFIDENCE_ABSENT;
            model = DocExtraction.MODEL_SYNTHETIC;
        }

        // Optional LLM extraction: when a bank has configured an external model, it drafts the
        // extracted fields GROUNDED in the document's real text (passed as the user prompt).
        // CRITICAL GOVERNANCE: the output remains an advisory SUGGESTED DocExtraction requiring
        // human confirm — it is NEVER auto-applied to the deterministic spread (confirm() records
        // review accountability only, see below). Provider 'none' (default) → the content parser
        // above (or the synthetic placeholders).
        //
        // NO TEXT, NO MODEL CALL. Without source text the prompt would carry only a file name and a
        // list of expected keys, and a model "extracting" from that invents values exactly as the
        // template did. So a text-less document is never sent; a text-bearing one is, even when the
        // parser recognised nothing (the model may read what the regexes could not).
        LlmExtractOutcome lo = hasText
                ? llmExtract(type, doc.getFileName(), lang, fields, conf, docText, ref)
                : null;
        boolean llmDrafted = lo != null && lo.extraction() != null;
        if (llmDrafted) {
            fields = lo.extraction().fields();
            model = lo.extraction().model();
            // C4: the confidence the model's extraction states — the mean of its cells' own confidences — on the
            // ledger row of the call that drafted it (none reported when no cell states one).
            double sum = 0;
            int nConf = 0;
            for (Object cell : fields.values()) {
                if (cell instanceof Map<?, ?> m && m.get("confidence") instanceof Number c && c.doubleValue() >= 0) {
                    sum += c.doubleValue();
                    nConf++;
                }
            }
            if (nConf > 0) {
                llm.reportConfidence("doc-extract", sum / nConf);
            }
        }
        boolean synthetic = DocExtraction.MODEL_SYNTHETIC.equals(model);
        // Backward-compatible ADVISORY signal for the UI so a silent LLM degrade is VISIBLE. The
        // deterministic fields above are already computed and are NEVER changed by this: APPLIED when
        // the LLM text was used, DISABLED when no provider is configured (provider=none), UNAVAILABLE
        // when a provider IS configured but the call failed (e.g. TLS not trusted / timeout / down)
        // or was deliberately not made because the document has no source text.
        boolean aiEnabled = safeEnabled();
        String aiStatus;
        String aiNote;
        LlmSafety modelSafety = lo == null || lo.result() == null ? null
                : (lo.result().configured() || lo.result().error() != null ? lo.result().safetyOrNone() : null);
        if (!aiEnabled) {
            aiStatus = "DISABLED";
            aiNote = "LLM not configured";
        } else if (llmDrafted) {
            aiStatus = "APPLIED";
            aiNote = null;
        } else if (!hasText) {
            aiStatus = "UNAVAILABLE";
            aiNote = "No source text — the model is not asked to draft from a file name";
        } else if (modelSafety != null && modelSafety.quarantined()) {
            // C1: the model's answer carried instruction-like content and was withheld at the boundary.
            aiStatus = "WITHHELD";
            aiNote = "Model answer withheld — it carried instruction-like content; the document's own reading is shown";
        } else if (modelSafety != null && modelSafety.egressRefused()) {
            // C2: the endpoint's host is not on the governed egress allow-list; nothing was sent.
            aiStatus = "UNAVAILABLE";
            aiNote = "LLM endpoint not on the egress allow-list — nothing was sent";
        } else if (modelSafety != null && modelSafety.abstention() != null) {
            // C3: the model abstained; it is reported, never read as a value.
            aiStatus = "ABSTAINED";
            aiNote = "The model abstained: " + modelSafety.abstention().statement();
        } else {
            aiStatus = "UNAVAILABLE";
            aiNote = aiUnavailableNote(lo.result());
        }
        // C3: the platform's own abstentions on this run — fields the content parser found stated with
        // conflicting values, and model values withheld as ungrounded — reported with the model's observation.
        List<Abstention> own = new ArrayList<>();
        for (Map.Entry<String, Object> en : fields.entrySet()) {
            if (en.getValue() instanceof Map<?, ?> cell && Boolean.TRUE.equals(cell.get("abstained"))) {
                Abstention a = Abstention.fromMap(cell.get("abstention"));
                if (a != null && !own.contains(a)) own.add(a);
            }
        }
        if (lo != null && lo.withheld() != null) {
            for (Abstention a : lo.withheld()) {
                if (!own.contains(a)) own.add(a);
            }
        }
        Map<String, Object> promptSafety = LlmSafety.block(modelSafety, own);

        DocExtraction e = new DocExtraction();
        e.setDocumentId(docId);
        e.setApplicationReference(ref);
        e.setClassifiedType(type);
        e.setDetectedLanguage(lang);
        e.setModel(model);
        e.setOverallConfidence(conf);
        e.setStatus("SUGGESTED");
        e.setFields(fields);
        e.setPromptSafety(promptSafety);
        DocExtraction saved = extractions.save(e);
        // Advisory-only, not persisted (@Transient) — carried on the extract RESPONSE so the UI can
        // surface a degrade non-blockingly. Never affects the deterministic fields or the 200 response.
        saved.setAiStatus(aiStatus);
        saved.setAiNote(aiNote);
        saved.setResolvedSourceStatus(sourceStatus);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("documentId", docId);
        detail.put("language", lang);
        // E3: the deterministic detection over the document's own text, beside the file-name hint above (which the
        // extraction prompt keeps, so a recorded cassette still matches).
        if (hasText) detail.put("languageDetected", com.helix.common.lang.LanguageDetector.detect(docText).toMap());
        detail.put("fields", fields.size());
        detail.put("advisory", true);
        detail.put("contentDerived", contentDerived);
        detail.put("synthetic", synthetic);
        detail.put("sourceStatus", sourceStatus);
        detail.put("aiStatus", aiStatus);
        if (aiNote != null) {
            detail.put("aiNote", aiNote);
        }
        if (contentDerived) {
            detail.put("extractionMethod", doc.getExtractionMethod());
        }
        if (llmDrafted) {
            detail.put("llmDrafted", true);
        }
        if (promptSafety != null) {
            detail.put("promptSafety", promptSafety);
        }
        // ATTRIBUTION: llmDrafted above is this run's OWN observation — it is set from
        // lo.extraction() != null AFTER llmExtract returned, so a provider that is absent, errored or
        // replied unusably leaves it false and the fields are the content parser's / the placeholders.
        // On the shipped default (provider=none) that is every run, so audit.ai here recorded a model
        // decision that never happened. advisory() routes to AI only when a model actually answered
        // and keeps the capability on the detail of both branches.
        String summary = synthetic
                ? ("Recorded %d synthetic placeholder field(s) for %s (%s) — %s; nothing was read from the "
                        + "document, no confidence is stated, and it cannot pre-fill a spread")
                        .formatted(fields.size(), doc.getFileName(), lang,
                                hasText ? "its text yielded no recognisable field" : "the document has no source text")
                : "Extracted %d field(s) from %s (%s, %s) — suggestion, human confirm required"
                        .formatted(fields.size(), doc.getFileName(), lang,
                                conf < 0 ? "no confidence stated" : "conf %.2f".formatted(conf));
        audit.advisory(llmDrafted, "document-intelligence", "DOC_EXTRACTED", "Application", ref, summary, detail);
        return saved;
    }

    /**
     * Advisory LLM extraction of document fields. Returns a flat map of field ->
     * {@code {value, confidence, sourcePage, sourceLine}}, parsing a JSON object from the model when
     * possible, else storing the raw text under {@code ai_extraction}. Returns {@code null}
     * when not configured / failed / empty so the caller keeps the deterministic fields.
     * The result is only ever persisted as a SUGGESTED extraction (never auto-applied). The caller
     * invokes it ONLY for a document that carries source text.
     */
    private LlmExtractOutcome llmExtract(String type, String fileName, String lang,
                                         Map<String, Object> deterministic, double conf, String extractedText,
                                         String subjectRef) {
        String system = "You are an ADVISORY document-intelligence extractor for wholesale-credit "
                + "documents. Extract the key fields from the document as a flat JSON object of "
                + "field -> value. This is a SUGGESTION only: a named human will review and confirm it, and "
                + "it is NEVER written directly into any financial figure. Extract only what the text "
                + "actually states; do not invent values. Return ONLY a JSON object.";
        // C1: the file name is the uploader's words (one plain line); the document's text is untrusted and is
        // fenced so nothing in it can close the fence or pass for an instruction.
        String user = "Document type: " + type + "\nFile name: " + PromptFence.plain(fileName, 200)
                + "\nDetected language: " + lang + "\nExpected fields (hint): " + deterministic.keySet();
        // Ground the model in the document's REAL text so a configured external model actually reads
        // the document instead of guessing from the file name. Truncated to a sane slice.
        String slice = null;
        if (extractedText != null && !extractedText.isBlank()) {
            slice = extractedText.length() > 6000 ? extractedText.substring(0, 6000) : extractedText;
            user = user + "\n\nDocument text follows:\n" + PromptFence.document(PromptFence.plain(fileName, 120), slice);
        }
        LlmResult r = safeComplete(LlmRequest.of("doc-extract", system, user, subjectRef));
        if (!r.usable()) {
            // Carry the (non-usable) result back so the caller can distinguish DISABLED from UNAVAILABLE.
            return new LlmExtractOutcome(null, r, List.of());
        }
        if (r.safetyOrNone().abstention() != null) {
            // C3: the model abstained as a whole — no model field; the deterministic fields stand and the
            // abstention is reported beside them, never read as a value.
            return new LlmExtractOutcome(null, r, List.of());
        }
        Map<String, Object> parsed = parseJsonObject(r.text());
        Map<String, Object> out = new LinkedHashMap<>();
        List<Abstention> withheld = new ArrayList<>();
        String source = slice == null ? "" : slice;
        if (parsed != null && !parsed.isEmpty()) {
            for (Map.Entry<String, Object> en : parsed.entrySet()) {
                Object v = en.getValue();
                Object raw = v instanceof Map<?, ?> m ? m.get("value") : v;
                // C3, never a value or a guess: a field the model says the text does not state, or a NUMBER the
                // document's text does not state anywhere, is an abstention cell (value null). A reading the
                // deterministic parser cited for the same key is kept instead, since it was read off the text.
                Abstention a = null;
                Object detCell = deterministic.get(en.getKey());
                if (detCell instanceof Map<?, ?> dc && Boolean.TRUE.equals(dc.get("abstained"))) {
                    // The text itself states this field with conflicting values: the model's pick of one is
                    // a guess between sources, so the platform's abstention stands.
                    out.put(en.getKey(), detCell);
                    continue;
                }
                if (PromptSafety.isNotProvided(raw)) {
                    a = Abstention.missing("The model states the document does not give " + en.getKey(), List.of(en.getKey()));
                } else if (!PromptSafety.numberGrounded(raw, source)) {
                    // The guessed number itself is deliberately NOT repeated in the reason: a reviewer reading
                    // the abstention must not be shown the guess as if it were a reading.
                    a = Abstention.missing("The model gave a figure for " + en.getKey()
                            + " that the document's text does not state — withheld as a guess", List.of(en.getKey()));
                }
                if (a != null) {
                    withheld.add(a);
                    Object det = deterministic.get(en.getKey());
                    out.put(en.getKey(), det instanceof Map<?, ?> dm && !Boolean.TRUE.equals(dm.get("synthetic"))
                            && dm.get("value") != null ? det : abstentionCell(a));
                } else if (v instanceof Map) {
                    out.put(en.getKey(), v);
                } else {
                    out.put(en.getKey(), modelCell(v == null ? "" : v, conf));
                }
            }
        } else {
            out.put("ai_extraction", modelCell(r.text().strip(), conf));
        }
        // A platform abstention the model's answer did not mention stays on the record.
        for (Map.Entry<String, Object> en : deterministic.entrySet()) {
            if (!out.containsKey(en.getKey()) && en.getValue() instanceof Map<?, ?> dc
                    && Boolean.TRUE.equals(dc.get("abstained"))) {
                out.put(en.getKey(), en.getValue());
            }
        }
        return new LlmExtractOutcome(new LlmExtraction(out, r.model()), r, withheld);
    }

    /**
     * A field the extraction ABSTAINS on (Theme C3): no value, no confidence, no citation, the stated reason.
     * Routing and the spread pre-fill read {@code value}, so an abstention cell can never seed a figure.
     */
    static Map<String, Object> abstentionCell(Abstention a) {
        Map<String, Object> cell = new LinkedHashMap<>();
        cell.put("value", null);
        cell.put("confidence", null);
        cell.put("sourcePage", null);
        cell.put("sourceLine", null);
        cell.put("abstained", true);
        cell.put("abstention", a.toMap());
        return cell;
    }

    /**
     * A model-drafted field cell. The model cites no page and no line, so both are null — the
     * fixed {@code sourcePage: 0} this used to write was a citation of a page that does not exist,
     * and it travelled onto any spread cell drafted from the field as page "0". A sentinel
     * (unscored) confidence is published as absent, never as a negative number. Built on a
     * LinkedHashMap because {@code Map.of} refuses null values.
     */
    private static Map<String, Object> modelCell(Object value, double conf) {
        Map<String, Object> cell = new LinkedHashMap<>();
        cell.put("value", value);
        cell.put("confidence", conf < 0 ? null : conf);
        cell.put("sourcePage", null);
        cell.put("sourceLine", null);
        return cell;
    }

    /** True when an external LLM provider is configured (provider != none). Fail-soft. */
    private boolean safeEnabled() {
        try {
            return llm.enabled();
        } catch (Exception e) {
            return false;
        }
    }

    /** A short, human-readable reason for an UNAVAILABLE LLM enhancement, derived from the failure. */
    private static String aiUnavailableNote(LlmResult r) {
        String err = r == null ? null : r.error();
        if (err == null || err.isBlank()) {
            return "LLM unreachable";
        }
        String low = err.toLowerCase(java.util.Locale.ROOT);
        if (low.contains("certificate") || low.contains("pkix") || low.contains("ssl")
                || low.contains("handshake") || low.contains("trust anchor") || low.contains("unable to find valid certification")) {
            return "LLM endpoint TLS certificate not trusted";
        }
        if (low.contains("timeout") || low.contains("timed out")) {
            return "LLM timed out";
        }
        if (low.contains("connect") || low.contains("unreachable") || low.contains("refused")) {
            return "LLM unreachable";
        }
        return "LLM unavailable";
    }

    private Map<String, Object> parseJsonObject(String text) {
        if (text == null) {
            return null;
        }
        String t = text.strip();
        if (t.startsWith("```")) {
            int nl = t.indexOf('\n');
            if (nl > 0) {
                t = t.substring(nl + 1);
            }
            if (t.endsWith("```")) {
                t = t.substring(0, t.length() - 3);
            }
            t = t.strip();
        }
        if (!t.startsWith("{")) {
            return null;
        }
        try {
            return JSON.readValue(t, new TypeReference<LinkedHashMap<String, Object>>() { });
        } catch (Exception ex) {
            return null;
        }
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    /**
     * Whether a MODEL actually drafted this extraction's fields. The deterministic branches of
     * {@link #extract} set {@code doc-intel-ocr-v1} / {@code doc-intel-synthetic} (legacy rows
     * {@code doc-intel-v1}); the drafted branch sets the LLM's own model id. ({@code aiStatus} is {@code @Transient} and so is null on any row
     * loaded later.) Errs toward "not a model" — under-claiming on a human review note is a
     * smaller harm than asserting a model decision that did not happen.
     */
    static boolean wasModelDrafted(DocExtraction e) {
        String m = e == null ? null : e.getModel();
        return m != null && !m.isBlank() && !m.startsWith("doc-intel");
    }

    /** LLM-drafted extraction fields + the model that produced them. */
    private record LlmExtraction(Map<String, Object> fields, String model) {
    }

    /**
     * The result of an optional LLM extraction attempt: the drafted {@link LlmExtraction} (null when
     * the model was not configured / failed / returned nothing usable) plus the underlying
     * {@link LlmResult}, so the caller can distinguish "not configured" (DISABLED) from "configured
     * but the call failed" (UNAVAILABLE) and surface a short reason.
     */
    private record LlmExtractOutcome(LlmExtraction extraction, LlmResult result, List<Abstention> withheld) {
    }

    // ---------------------------------------- advisory LLM hooks (normalise / translate / checks)

    /**
     * Advisory LLM rewrite into the target register. Prose (never a JSON object). Reuses the
     * deterministic rewrite as a reference; the model quotes figures verbatim. Fail-soft via
     * {@link #safeComplete} — a non-usable result leaves the caller on its deterministic path.
     */
    private LlmResult llmNormalise(String original, String target, String deterministic) {
        String register = "LEGAL".equals(target) ? "formal legal contract" : "plain business";
        String system = "You are an ADVISORY language-normalisation assistant for wholesale-credit staff. "
                + "Rewrite the user's text into " + register + " register, preserving its meaning. Reuse any "
                + "figures, dates, names and defined terms verbatim and never invent facts. The rewrite is "
                + "advisory and human-reviewed; it sets no figure or decision. Reply with only the rewritten "
                + "text. capability=language-normalise";
        // C1: the user's text is untrusted data — fenced; only the system prompt instructs.
        String user = "Target register: " + target + "\nOriginal text:\n" + PromptFence.document("text to rewrite", original)
                + "\n\nDeterministic reference rewrite (improve the wording, keep the meaning):\n" + deterministic;
        return safeComplete(LlmRequest.of("language-normalise", system, user));
    }

    /** Advisory LLM translation — only invoked when the source and target languages differ. */
    private LlmResult llmTranslate(String original, String src, String tgt,
                                   List<com.helix.common.lang.TranslationGlossary.Term> glossary) {
        String system = "You are an ADVISORY translation assistant for wholesale-credit documents. Translate "
                + "the user's text from " + src + " to " + tgt + ", preserving meaning. Reuse all figures, "
                + "dates, names and account identifiers verbatim and never invent facts. The translation is "
                + "advisory and human-reviewed; it sets no figure or decision. Reply with only the translated "
                + "text. capability=translation";
        // C1: the text to translate is untrusted data — fenced; only the system prompt instructs. E3: the governed
        // glossary's required renderings follow the text ONLY when the text holds one of its terms, so a prompt with no
        // glossary term is byte-identical to before (the recorded lane's cassettes still match).
        StringBuilder user = new StringBuilder("Source language: " + src + "\nTarget language: " + tgt + "\nText:\n"
                + PromptFence.document("text to translate", original));
        if (glossary != null && !glossary.isEmpty()) {
            user.append("\n\nGlossary (required renderings):\n");
            for (com.helix.common.lang.TranslationGlossary.Term t : glossary) {
                user.append("- ").append(PromptFence.plain(t.source(), 120)).append(" → ")
                        .append(PromptFence.plain(t.target(), 120)).append('\n');
            }
        }
        return safeComplete(LlmRequest.of("translation", system, user.toString()));
    }

    /** Advisory LLM redraft of one document-check finding's explanation MESSAGE (severity/code fixed). */
    private LlmResult llmExplainCheck(String fileName, String classifiedType, String level,
                                      String code, String message, String subjectRef) {
        String system = "You are an ADVISORY document-check explainer for wholesale-credit staff. Rewrite the "
                + "given finding into one clear sentence for a reviewer. Do NOT change the finding's severity "
                + "or code, and reuse any figures and type names verbatim; invent nothing. The explanation is "
                + "advisory and sets no figure or decision. Reply with only the sentence. capability=doc-checks";
        String user = "Document: " + PromptFence.plain(nz(fileName), 200) + "\nClassified type: " + nz(classifiedType)
                + "\nSeverity: " + level + "\nCode: " + code + "\nDeterministic finding: " + message;
        return safeComplete(LlmRequest.of("doc-checks", system, user, subjectRef));
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }

    @Transactional
    public DocExtraction confirm(Long extractionId, String note, String actor) {
        DocExtraction e = get(extractionId);
        if (!"SUGGESTED".equals(e.getStatus())) {
            throw ApiException.conflict("Extraction is " + e.getStatus());
        }
        e.setStatus("CONFIRMED");
        e.setReviewedBy(actor);
        e.setReviewedAt(Instant.now());
        e.setReviewNote(note);
        DocExtraction saved = extractions.save(e);
        resolveSourceStatus(saved);
        // Human accountability for the AI suggestion — the confirm records review, it does NOT set
        // an authoritative figure. A SYNTHETIC extraction may be confirmed too (it records that a
        // human reviewed the placeholder set); what it can never do is seed a figure — routing skips
        // it and the spread pre-fill refuses it.
        audit.human(actor, "DOC_EXTRACTION_CONFIRMED", "Application", e.getApplicationReference(),
                // "AI extraction" was unconditional, so on the shipped no-model default the trail
                // carried a SYSTEM-stamped producer event sitting beside a HUMAN event attributing
                // the same output to a model. The human's review is the fact this event exists to
                // record; what produced the extraction is the producer event's business, and it is
                // named here only when it is true.
                "Confirmed %s extraction #%d (review — figures stay a human-confirmed spread)"
                        .formatted(producerLabel(saved), extractionId),
                reviewDetail(saved, extractionId));
        // NOTE: the advisory auto-draft is intentionally NOT done here (inside confirm()'s transaction).
        // It runs top-level from the controller AFTER this transaction commits — see
        // autoDraftAfterConfirm() — because spreadFromExtraction is itself @Transactional and the
        // SQLite pool is size 1: nesting it (or an afterCommit hook, which still holds the connection
        // until afterCompletion) would deadlock / fail to acquire a connection, and a rollback-only
        // inner tx would 500 the confirm and lose the CONFIRMED status + audit.
        return saved;
    }

    /**
     * AI LARGER ROLE (advisory): after a FINANCIAL_STATEMENT extraction is CONFIRMED, auto-draft the
     * spread from it so the analyst need not click "populate grid" separately. Strictly advisory —
     * spreadFromExtraction rebuilds an UNCONFIRMED DRAFT (spreadConfirmed=false); the authoritative
     * confirmSpread gate is untouched. Called TOP-LEVEL by the controller AFTER confirm() has
     * committed (so it opens its own transaction on a free connection — no pool-1 deadlock). Fail-soft
     * (never surfaces an error to the confirm). GUARD: only populates an EMPTY grid — never replaces
     * an analyst's existing manual draft (hasSpread) or a confirmed authoritative spread.
     * <p>Two further guards SKIP rather than fail, each with a log line and a SYSTEM audit event
     * ({@code SPREAD_AUTODRAFT_SKIPPED}) so the trail says why no draft appeared: a SYNTHETIC
     * extraction (no figure was read off the document), and a deal whose financials are LOCKED
     * (status past PRICING, a routed / decided credit decision, or a lock that cannot be verified).
     */
    public void autoDraftAfterConfirm(Long extractionId, String actor) {
        DocExtraction ext = extractions.findById(extractionId).orElse(null);
        if (ext == null || !"CONFIRMED".equals(ext.getStatus())
                || !"FINANCIAL_STATEMENT".equals(ext.getClassifiedType())) {
            return;
        }
        String ref = ext.getApplicationReference();
        if (ref == null) {
            return;
        }
        if (ext.isSynthetic()) {
            skipAutoDraft(ext, "SYNTHETIC_EXTRACTION",
                    "extraction #" + extractionId + " is a synthetic placeholder — no figure was read from the document");
            return;
        }
        String lock = origination.financialsLockReason(ref);
        if (lock != null) {
            skipAutoDraft(ext, lock.startsWith("LOCK_UNVERIFIABLE") ? "LOCK_UNVERIFIABLE" : "FINANCIALS_LOCKED", lock);
            return;
        }
        try {
            if (origination.hasSpread(ref)) {
                return;   // an existing manual/confirmed spread must never be clobbered by a review
            }
            origination.spreadFromExtraction(ref,
                    new SpreadFromExtractionRequest(extractionId, null, null, null,
                            "Auto-drafted from confirmed extraction #" + extractionId),
                    actor);
        } catch (Exception e) {
            log.warn("Auto-draft from confirmed extraction #{} skipped (non-fatal): {}",
                    extractionId, e.getMessage());
        }
    }

    /**
     * Records why the confirm-time auto-draft did NOT run. SYSTEM/engine: no model is involved in
     * deciding to skip, and the confirm it follows already carries the human's own event.
     */
    private void skipAutoDraft(DocExtraction ext, String reason, String why) {
        log.info("Auto-draft from confirmed extraction #{} on {} skipped ({}): {}",
                ext.getId(), ext.getApplicationReference(), reason, why);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("extractionId", ext.getId());
        detail.put("reason", reason);
        detail.put("advisory", true);
        detail.put("capability", "financial-spreading");
        detail.put("modelCall", false);
        audit.engine("SPREAD_AUTODRAFT_SKIPPED", "Application", ext.getApplicationReference(),
                "No draft spread from confirmed extraction #%d: %s".formatted(ext.getId(), why), detail);
    }

    /**
     * TYPED ROUTING (advisory): after an extraction is CONFIRMED, route it to the correct target
     * entity as an advisory prefill/suggestion — via the SAME service path a human uses, behind that
     * target's own human gate, and NEVER writing a figure of record. Called TOP-LEVEL by the
     * controller AFTER {@link #confirm} has committed (own transactions on free connections — no
     * pool-1 deadlock). Fail-soft (never surfaces an error to the confirm) and idempotent
     * ({@code routedTarget} is stamped once; a re-run is a no-op).
     *
     * <ul>
     *   <li>FINANCIAL_STATEMENT → DRAFT spread ({@code spreadConfirmed=false}, unchanged).</li>
     *   <li>KYC_ID / MOA_AOA / CONSTITUTION / UBO / BANK_STATEMENT / BUREAU_REPORT / TAX_GST →
     *       an advisory borrower-profile prefill suggestion on the Counterparty (the profile WRITE
     *       stays counterparty-service's own audited human submit).</li>
     *   <li>FACILITY_DOC / SECURITY_DOC → a draft {@code ProposedFacility} via the facility-add path.</li>
     *   <li>VALUATION_REPORT / TITLE_DEED / INSURANCE_POLICY / VEHICLE_RC / BOND_CERT / PG_DEED →
     *       a SUGGESTED {@code CollateralExtraction} (which materialises a real {@code Collateral}
     *       only on a further human confirm in CollateralIntelligenceService).</li>
     * </ul>
     */
    public void routeAfterConfirm(Long extractionId, String actor) {
        DocExtraction ext = extractions.findById(extractionId).orElse(null);
        if (ext == null || !"CONFIRMED".equals(ext.getStatus()) || ext.getRoutedTarget() != null) {
            return;   // not confirmed, or already routed (idempotent)
        }
        String type = ext.getClassifiedType() == null ? "OTHER" : ext.getClassifiedType();
        // A SYNTHETIC extraction carries placeholders, not readings — a hash-built CIN, a sample
        // address, a template revenue. Routing them would hand invented values to a spread draft, a
        // borrower-profile prefill or a draft facility as "extracted". So every route is skipped
        // (keyed on the persisted model), EXCEPT the collateral route: it never reads these fields —
        // it re-extracts from the uploaded document's own text through CollateralIntelligenceService.
        if (ext.isSynthetic() && !COLLATERAL_ROUTED_TYPES.contains(type)) {
            skipRouting(ext, type);
            return;
        }
        try {
            switch (type) {
                case "FINANCIAL_STATEMENT" -> routeSpread(ext, actor);
                case "KYC_ID", "MOA_AOA", "CONSTITUTION", "UBO",
                     "BANK_STATEMENT", "BUREAU_REPORT", "TAX_GST" -> routeProfile(ext, actor);
                case "FACILITY_DOC", "SECURITY_DOC" -> routeFacility(ext, actor);
                case "VALUATION_REPORT", "TITLE_DEED", "INSURANCE_POLICY",
                     "VEHICLE_RC", "BOND_CERT", "PG_DEED" -> routeCollateral(ext, actor);
                default -> markRouted(extractionId, "NONE", null);
            }
        } catch (Exception e) {
            log.warn("Typed routing for confirmed extraction #{} ({}) skipped (non-fatal): {}",
                    extractionId, type, e.getMessage());
        }
    }

    /** The collateral document types; their route re-reads the document itself (see routeCollateral). */
    private static final java.util.Set<String> COLLATERAL_ROUTED_TYPES = java.util.Set.of(
            "VALUATION_REPORT", "TITLE_DEED", "INSURANCE_POLICY", "VEHICLE_RC", "BOND_CERT", "PG_DEED");

    /**
     * Marks a synthetic extraction routed NONE (so routing stays idempotent) with the skip reason in
     * {@code routedRef}, and records the skip as a SYSTEM event — the confirm itself already carries
     * the human's review.
     */
    private void skipRouting(DocExtraction ext, String type) {
        markRouted(ext.getId(), "NONE", "skipped:SYNTHETIC");
        // The row routing reloaded by id carries no resolved source status; read it from the document so
        // the reason names WHY nothing was read (no text, or text the parser could not read a field from).
        resolveSourceStatus(ext);
        String cause = syntheticCause(ext);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("extractionId", ext.getId());
        detail.put("classifiedType", type);
        detail.put("reason", "SYNTHETIC");
        detail.put("syntheticCause", cause);
        detail.put("sourceStatus", ext.getSourceStatus());
        detail.put("advisory", true);
        detail.put("capability", "document-intelligence");
        detail.put("modelCall", false);
        String why = switch (cause == null ? CAUSE_NOT_STATED : cause) {
            case CAUSE_NO_SOURCE_TEXT -> "the document has no source text and nothing was read from it";
            case CAUSE_UNREADABLE_SOURCE_TEXT ->
                    "the document has text, but the parser could not read any field from it";
            case CAUSE_LEGACY_TEMPLATE ->
                    "its values are legacy doc-intel-v1 template output, never read from the document";
            default -> "nothing was read from the document (whether it had text is not stated)";
        };
        audit.engine("DOC_ROUTING_SKIPPED", "Application", ext.getApplicationReference(),
                "Confirmed extraction #%d (%s) not routed: %s — %s, so nothing is suggested"
                        .formatted(ext.getId(), type, producerLabel(ext), why),
                detail);
    }

    /**
     * Marks a confirmed facility document routed NONE because the deal's STRUCTURE is locked (a routed
     * or decided credit decision, a status past PRICING, or a lock that cannot be verified), with the
     * reason in {@code routedRef}, and records the skip as a SYSTEM event — the confirm itself already
     * carries the human's review. No facility is added: the DoA tier was chosen on the structure as it
     * stands, and a document cannot widen it underneath the decision any more than an analyst can.
     */
    private void skipFacilityRouting(DocExtraction ext, String reason, String why, Double amount) {
        log.info("Facility routing for confirmed extraction #{} on {} skipped ({}): {}",
                ext.getId(), ext.getApplicationReference(), reason, why);
        markRouted(ext.getId(), "NONE", "skipped:" + reason);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("extractionId", ext.getId());
        detail.put("classifiedType", ext.getClassifiedType());
        detail.put("reason", reason);
        detail.put("draftAmount", amount);   // what the draft would have carried (extracted, else the headline)
        detail.put("advisory", true);
        detail.put("capability", "document-intelligence");
        detail.put("modelCall", false);
        audit.engine("DOC_ROUTING_SKIPPED", "Application", ext.getApplicationReference(),
                "Confirmed extraction #%d (%s) not routed to a draft facility: %s"
                        .formatted(ext.getId(), ext.getClassifiedType(), why),
                detail);
    }

    /** FINANCIAL_STATEMENT → DRAFT spread (delegates to the existing auto-draft; only fills an empty grid). */
    private void routeSpread(DocExtraction ext, String actor) {
        String ref = ext.getApplicationReference();
        boolean had = ref != null && origination.hasSpread(ref);
        autoDraftAfterConfirm(ext.getId(), actor);
        boolean has = ref != null && origination.hasSpread(ref);
        markRouted(ext.getId(), (!had && has) ? "SPREAD_DRAFT" : "NONE", ref);
    }

    /**
     * Borrower-profile prefill → routed to counterparty-service as an ADVISORY, PENDING suggestion.
     * The counterparty profile write stays counterparty-service's own audited human submit; this only
     * carries the parsed fields across so the profile tab can pre-fill.
     */
    private void routeProfile(DocExtraction ext, String actor) {
        String cpRef = applications.findByReference(ext.getApplicationReference())
                .map(LoanApplication::getCounterpartyRef).orElse(null);
        Map<String, Object> fields = ext.getFields();
        if (cpRef == null || cpRef.isBlank() || fields == null || fields.isEmpty()) {
            markRouted(ext.getId(), "NONE", null);
            return;
        }
        var res = counterparties.suggestProfilePrefill(cpRef, ext.getClassifiedType(),
                ext.getApplicationReference() + "#" + ext.getId(), fields, actor);
        if (res == null) {
            // Fail-soft: counterparty-service was unreachable / declined the suggestion. Do NOT mark
            // routed — leaving routedTarget unset keeps routeAfterConfirm retryable (it is idempotent
            // on routedTarget != null) and avoids recording a false PROFILE_PREFILL target.
            log.warn("Profile-prefill routing for confirmed extraction #{} deferred: no suggestion "
                    + "returned by counterparty-service (left un-routed for retry)", ext.getId());
            return;
        }
        markRouted(ext.getId(), "PROFILE_PREFILL", cpRef + ":sug#" + res.id());
    }

    /**
     * FACILITY_DOC / SECURITY_DOC → a draft {@link com.helix.origination.entity.ProposedFacility} via
     * the SAME facility-add path an analyst uses. A proposed facility is deal structure the analyst is
     * building, not a figure of record; extracted values fall back to the application's headline
     * request when a field is missing so the draft is always valid.
     */
    private void routeFacility(DocExtraction ext, String actor) {
        String ref = ext.getApplicationReference();
        LoanApplication app = applications.findByReference(ref).orElse(null);
        Map<String, Object> f = ext.getFields();
        if (app == null || f == null) {
            markRouted(ext.getId(), "NONE", null);
            return;
        }
        Double amount = numField(f, "amount");
        if (amount == null || amount <= 0) {
            amount = app.getRequestedAmount() > 0 ? app.getRequestedAmount() : null;
        }
        if (amount == null || amount <= 0) {
            markRouted(ext.getId(), "NONE", null);   // nothing safe to place
            return;
        }
        // STRUCTURE LOCK: a routed or decided deal takes no new facility — not from an analyst and not
        // from a document. Skipped (fail-soft, as the spread auto-draft is) rather than failing the
        // confirm the human already made; the trail says why no draft facility appeared. An unreadable
        // decision-service is a skip too (fail-closed), never an add on an unverified lock.
        String lock = origination.structureLockReason(ref);
        if (lock != null) {
            skipFacilityRouting(ext, lock.startsWith("LOCK_UNVERIFIABLE") ? "LOCK_UNVERIFIABLE" : "STRUCTURE_LOCKED",
                    lock, amount);
            return;
        }
        String facilityType = normaliseFacilityType(strField(f, "facilityType"), app);
        String currency = firstNonBlank(strField(f, "currency"), app.getCurrency(), "INR");
        Integer tenor = intField(f, "tenorMonths");
        if (tenor == null || tenor <= 0) {
            tenor = app.getTenorMonths() > 0 ? app.getTenorMonths() : 12;
        }
        String purpose = firstNonBlank(strField(f, "purpose"), app.getPurpose(),
                "Drafted from confirmed extraction #" + ext.getId());
        Double rate = numField(f, "indicativeRate");
        AddFacilityRequest req = new AddFacilityRequest(facilityType, amount, currency, tenor, purpose, rate);
        // The SAME lock and write as the analyst's facility-add, attributed truthfully: the reviewer
        // confirmed the EXTRACTION; the facility is created by this routing, so FACILITY_ADDED is stamped
        // SYSTEM/engine (reviewer named in the detail), not a HUMAN add under the reviewer's name.
        com.helix.origination.entity.ProposedFacility created =
                origination.addFacilityRoutedFromDocument(ref, req, ext.getId(), actor);
        // Provenance: tie the confirmed extraction (documentId / extractionId) to the new facility.
        // Additive provenance, not a figure of record.
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("advisory", true);
        detail.put("documentId", ext.getDocumentId());
        detail.put("extractionId", ext.getId());
        detail.put("facilityReference", created.getReference());
        detail.put("facilityType", facilityType);
        detail.put("amount", amount);
        // ATTRIBUTION: this event describes the ROUTING, not the extraction. routeFacility calls no
        // model on any path — it reads the already-CONFIRMED extraction's STORED fields and maps them
        // onto a ProposedFacility via numField / strField / normaliseFacilityType plus the
        // application's own fallbacks. Whether a model drafted those FIELDS is recorded on the
        // extraction's own DOC_EXTRACTED event, where it is true; claiming it again here would
        // attribute a SECOND, separate model act that never happened. So SYSTEM/engine — with the
        // governed capability kept on the detail so the event still joins back to the AI_GOVERNANCE
        // master that permitted the run (audit.engine stamps the actor as the literal "engine").
        detail.put("capability", "document-intelligence");
        detail.put("modelCall", false);
        audit.engine("FACILITY_ROUTED_FROM_DOC", "Application", ref,
                "Draft facility %s suggested from confirmed extraction #%d (document %s)"
                        .formatted(created.getReference(), ext.getId(), ext.getDocumentId()), detail);
        markRouted(ext.getId(), "FACILITY_DRAFT", created.getReference());
    }

    /**
     * Collateral document → routed into {@link CollateralIntelligenceService} using the SAME uploaded
     * document's real text, producing a SUGGESTED {@code CollateralExtraction}. A real {@code Collateral}
     * is materialised only on a further human confirm there — a double human gate, more conservative.
     */
    private void routeCollateral(DocExtraction ext, String actor) {
        if (ext.getDocumentId() == null) {
            markRouted(ext.getId(), "NONE", null);
            return;
        }
        com.helix.origination.entity.CollateralExtraction ce = collateralIntel.extract(
                ext.getApplicationReference(), ext.getClassifiedType(), null, ext.getDocumentId(), actor);
        markRouted(ext.getId(), "COLLATERAL_EXTRACTION", "colext#" + ce.getId());
    }

    /** Stamp where a confirmed extraction was routed (idempotency + audit trace). */
    private void markRouted(Long extractionId, String target, String ref) {
        DocExtraction e = extractions.findById(extractionId).orElse(null);
        if (e == null) {
            return;
        }
        e.setRoutedTarget(target);
        e.setRoutedRef(ref);
        extractions.save(e);
    }

    // ---- routing field helpers (read the {value,…} cell shape of an extraction field) ----

    private static Object cellValue(Object cell) {
        return cell instanceof Map<?, ?> m ? m.get("value") : cell;
    }

    private static String strField(Map<String, Object> f, String key) {
        Object v = cellValue(f.get(key));
        return v == null ? null : String.valueOf(v);
    }

    private static Double numField(Map<String, Object> f, String key) {
        Object v = cellValue(f.get(key));
        if (v instanceof Number n) {
            return n.doubleValue();
        }
        if (v == null) {
            return null;
        }
        try {
            return Double.parseDouble(String.valueOf(v).replaceAll("[,\\s]", ""));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static Integer intField(Map<String, Object> f, String key) {
        Double d = numField(f, key);
        return d == null ? null : (int) Math.round(d);
    }

    private static String firstNonBlank(String... vals) {
        for (String v : vals) {
            if (v != null && !v.isBlank()) {
                return v;
            }
        }
        return null;
    }

    /** Map free-text facility type onto a valid {@code Enums.FacilityType} name (fallback: the app's). */
    private static String normaliseFacilityType(String raw, LoanApplication app) {
        String base = app != null && app.getFacilityType() != null && !app.getFacilityType().isBlank()
                ? app.getFacilityType() : "TERM_LOAN";
        if (raw == null || raw.isBlank()) {
            return base;
        }
        String u = raw.toUpperCase(java.util.Locale.ROOT).replaceAll("[^A-Z]", "_");
        for (com.helix.common.model.Enums.FacilityType ft : com.helix.common.model.Enums.FacilityType.values()) {
            if (u.contains(ft.name())) {
                return ft.name();
            }
        }
        String lc = raw.toLowerCase(java.util.Locale.ROOT);
        if (lc.contains("working capital")) return "WORKING_CAPITAL";
        if (lc.contains("revolv")) return "REVOLVING_CREDIT";
        if (lc.contains("trade")) return "TRADE_LINE";
        if (lc.contains("project")) return "PROJECT_LOAN";
        if (lc.contains("guarantee")) return "GUARANTEE";
        if (lc.contains("term")) return "TERM_LOAN";
        return base;
    }

    @Transactional
    public DocExtraction reject(Long extractionId, String reason, String actor) {
        DocExtraction e = get(extractionId);
        e.setStatus("REJECTED");
        e.setReviewedBy(actor);
        e.setReviewedAt(Instant.now());
        e.setReviewNote(reason);
        DocExtraction saved = extractions.save(e);
        resolveSourceStatus(saved);
        audit.human(actor, "DOC_EXTRACTION_REJECTED", "Application", e.getApplicationReference(),
                "Rejected %s extraction #%d: %s"
                        .formatted(producerLabel(saved), extractionId, reason),
                reviewDetail(saved, extractionId));
        return saved;
    }

    @Transactional(readOnly = true)
    public List<DocExtraction> extractionsFor(Long docId) {
        List<DocExtraction> list = extractions.findByDocumentIdOrderByIdDesc(docId);
        // One document, one source status: read its row once and stamp every extraction of it.
        String status = documents.findById(docId).map(DocIntelligenceService::sourceStatusOf).orElse(null);
        list.forEach(x -> x.setResolvedSourceStatus(status));
        return list;
    }

    /**
     * What produced an extraction, for a human review event — named only as far as it is true. A
     * synthetic row is named by WHY it is synthetic ({@link #syntheticCause}): it used to say "(no source
     * text)" for every one, including a document that DID carry text the parser could read no field from.
     * The extraction's {@code sourceStatus} must already be resolved ({@link #resolveSourceStatus}).
     */
    private static String producerLabel(DocExtraction e) {
        if (e.isSynthetic()) {
            return switch (syntheticCause(e)) {
                case CAUSE_NO_SOURCE_TEXT -> "synthetic placeholder (no source text)";
                case CAUSE_UNREADABLE_SOURCE_TEXT ->
                        "synthetic placeholder (the document has text, but no field could be read from it)";
                case CAUSE_LEGACY_TEMPLATE ->
                        "legacy doc-intel-v1 template output (per-deal template values, never read from the document)";
                default -> "synthetic placeholder (whether the document had text is not stated)";
            };
        }
        return wasModelDrafted(e) ? "model-drafted" : "deterministic";
    }

    /** {@link #syntheticCause}: the document carries no text at all. */
    static final String CAUSE_NO_SOURCE_TEXT = DocExtraction.SOURCE_NO_TEXT;
    /** {@link #syntheticCause}: the document carries text, and none of it was read as a field. */
    static final String CAUSE_UNREADABLE_SOURCE_TEXT = "UNREADABLE_SOURCE_TEXT";
    /** {@link #syntheticCause}: a pre-5.3.10 {@code doc-intel-v1} row — template values, whatever the document held. */
    static final String CAUSE_LEGACY_TEMPLATE = "LEGACY_TEMPLATE";
    /** {@link #syntheticCause}: the source document can no longer be read, so its text cannot be stated. */
    static final String CAUSE_NOT_STATED = "SOURCE_NOT_STATED";

    /**
     * Why a synthetic extraction is synthetic, from the persisted model and the source document's own
     * row (its resolved {@code sourceStatus}): {@value #CAUSE_NO_SOURCE_TEXT} when the document has no
     * text, {@value #CAUSE_UNREADABLE_SOURCE_TEXT} when it has text the content parser read no field
     * from, {@value #CAUSE_LEGACY_TEMPLATE} for a legacy {@code doc-intel-v1} row, and
     * {@value #CAUSE_NOT_STATED} when the document row is gone. Null for a non-synthetic row.
     */
    static String syntheticCause(DocExtraction e) {
        if (e == null || !e.isSynthetic()) return null;
        if (DocExtraction.MODEL_LEGACY_TEMPLATE.equals(e.getModel())) return CAUSE_LEGACY_TEMPLATE;
        String status = e.getSourceStatus();
        if (DocExtraction.SOURCE_NO_TEXT.equals(status)) return CAUSE_NO_SOURCE_TEXT;
        if (DocExtraction.SOURCE_TEXT.equals(status)) return CAUSE_UNREADABLE_SOURCE_TEXT;
        return CAUSE_NOT_STATED;
    }

    /** The confirm / reject event detail: the id, the synthetic flag and, for a synthetic row, why. */
    private static Map<String, Object> reviewDetail(DocExtraction e, Long extractionId) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("extractionId", extractionId);
        // Theme C4: the extraction's own provenance, stated at the gate (the AI telemetry's rejection rate reads it).
        d.put("modelDrafted", wasModelDrafted(e));
        d.put("synthetic", e.isSynthetic());
        if (e.isSynthetic()) d.put("syntheticCause", syntheticCause(e));
        return d;
    }

    /** NO_SOURCE_TEXT / TEXT for a document row (its text is written once, at upload). */
    private static String sourceStatusOf(Document doc) {
        String t = doc.getExtractedText();
        return t != null && !t.isBlank() ? DocExtraction.SOURCE_TEXT : DocExtraction.SOURCE_NO_TEXT;
    }

    /**
     * Stamps {@code sourceStatus} on an extraction about to be returned, from its source document's
     * persisted row — the one fact about the source the extraction row itself does not store.
     */
    private void resolveSourceStatus(DocExtraction e) {
        if (e != null && e.getDocumentId() != null) {
            e.setResolvedSourceStatus(documents.findById(e.getDocumentId())
                    .map(DocIntelligenceService::sourceStatusOf).orElse(null));
        }
    }

    // --------------------------------------------------- language normalisation + translation

    @Transactional
    public NormaliseResponse normalise(String text, String target, String actor) {
        if (text == null || text.isBlank()) throw ApiException.badRequest("text required");
        String tgt = target == null ? "LEGAL" : target.toUpperCase();
        List<String> notes = new ArrayList<>();
        String out = "LEGAL".equals(tgt) ? toLegal(text, notes) : toPlain(text, notes);
        // Optional advisory LLM rewrite: when an external model is configured it produces the
        // normalised text grounded in the SAME original + target register. The output is advisory
        // (no figure or decision). Provider 'none' (default) or an unusable reply → the deterministic
        // rewrite, byte-identical to today.
        boolean llmDrafted = false;
        String llmModel = null;
        LlmResult r = llmNormalise(text, tgt, out);
        if (r.usable()) {
            out = r.text().strip();
            notes = new ArrayList<>(List.of("Normalised by the configured external model (advisory)"));
            llmDrafted = true;
            llmModel = r.model();
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("target", tgt);
        detail.put("advisory", true);
        if (llmDrafted) {
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
        }
        // ATTRIBUTION: llmDrafted is set from r.usable() AFTER llmNormalise returned, so it is this
        // run's own observation; provider=none (the shipped default) leaves the deterministic
        // toLegal/toPlain rewrite in place and the event is SYSTEM/engine, not AI.
        audit.advisory(llmDrafted, "language-normalisation", "TEXT_NORMALISED", "Text", "n/a",
                "Rewrote %d chars → %s register (advisory)".formatted(text.length(), tgt), detail);
        return new NormaliseResponse(tgt, text, out, notes, true, llmDrafted);
    }

    @Transactional
    public TranslateResponse translate(String text, String targetLanguage, String actor) {
        if (text == null || text.isBlank()) throw ApiException.badRequest("text required");
        // E3: the deterministic detector (script ranges + a small stop-word model) names the source; its confidence is
        // the response's `confidence` — from the input only, so it is the same on every provider lane.
        com.helix.common.lang.LanguageDetector.Detection det = com.helix.common.lang.LanguageDetector.detect(text);
        String tgt = targetLanguage == null ? "en" : targetLanguage.toLowerCase();
        String src = det.determined() ? det.language() : tgt;
        double conf = det.determined() ? det.confidence() : 1.0;
        List<com.helix.common.lang.TranslationGlossary.Term> terms = List.of();
        String glossarySource = "NONE";
        if (!src.equals(tgt) && crossLingual != null) {
            CrossLingualService.GlossaryRead g = crossLingual.glossary(src, tgt);
            terms = com.helix.common.lang.TranslationGlossary.termsIn(text, g.terms());
            glossarySource = g.source();
        }
        // Same language (or figures only): the text is returned as it is, no call is attempted. Otherwise the advisory
        // model translation, and with provider 'none' (default) or an unusable reply the ORIGINAL ONLY — translated is
        // null and the status says so; a translation is never fabricated.
        String translated;
        String status;
        String label;
        Double translationConfidence = null;
        List<Map<String, Object>> glossary = new ArrayList<>();
        boolean llmDrafted = false;
        String llmModel = null;
        if (src.equals(tgt)) {
            translated = text;
            status = det.determined() ? "SAME_LANGUAGE" : "NO_LANGUAGE";
            label = det.determined() ? "Already in " + com.helix.common.lang.LanguageDetector.nameOf(tgt)
                    : "Figures or codes only: nothing to translate";
        } else {
            LlmResult r = llmTranslate(text, src, tgt, terms);
            if (r.usable() && r.safetyOrNone().abstention() == null) {
                com.helix.common.dms.DocumentLayout.Block b = new com.helix.common.dms.DocumentLayout.Block("p1.b1", 1, 1,
                        "PARAGRAPH", text, null, "TEXT");
                Map<String, Object> fin = CrossLingualService.finishTranslation(b, det, r.text().strip(), terms);
                translated = String.valueOf(fin.get("translated"));
                translationConfidence = ((Number) fin.get("confidence")).doubleValue();
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> applied = (List<Map<String, Object>>) fin.get("glossary");
                glossary.addAll(applied);
                status = "TRANSLATED";
                label = CrossLingualService.MT_LABEL;
                llmDrafted = true;
                llmModel = r.model();
                llm.reportConfidence("translation", translationConfidence);
            } else {
                translated = null;
                boolean withheld = r.safetyOrNone().quarantined();
                status = withheld ? "WITHHELD" : r.safetyOrNone().abstention() != null ? "ABSTAINED" : "NOT_TRANSLATED";
                label = "Original only — not translated: " + (withheld ? "the model's answer was withheld by the AI-safety screen"
                        : r.safetyOrNone().abstention() != null ? "the model abstained"
                        : r.configured() || r.error() != null ? "the model did not answer" : "no model is configured (provider none)");
                for (com.helix.common.lang.TranslationGlossary.Term t : terms) {
                    glossary.add(new com.helix.common.lang.TranslationGlossary.Applied(t.source(), t.target(), "FOUND").toMap());
                }
            }
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("source", src);
        detail.put("target", tgt);
        detail.put("advisory", true);
        detail.put("status", status);
        detail.put("glossarySource", glossarySource);
        if (llmDrafted) {
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
        }
        // ATTRIBUTION: llmDrafted is this run's own observation (r.usable() after llmTranslate), and
        // it is additionally false whenever src.equals(tgt) — that path never even attempts a call and
        // returns the text verbatim, so it could not have been a model act.
        audit.advisory(llmDrafted, "translation", "TEXT_TRANSLATED", "Text", "n/a",
                "Translated %s→%s (advisory, %s, detection %.2f)".formatted(src, tgt, status, conf), detail);
        return new TranslateResponse(src, tgt, text, translated, conf, true, llmDrafted, status, label,
                translationConfidence, glossary, det.toMap());
    }

    // --------------------------------------------------- document checks

    @Transactional
    public DocCheckResponse checks(Long docId, String actor) {
        Document doc = documents.findById(docId).orElseThrow(() -> ApiException.notFound("No document: " + docId));
        String ref = applications.findById(doc.getApplicationId()).map(LoanApplication::getReference).orElse("?");
        List<DocCheckFinding> findings = new ArrayList<>();

        if (doc.getClassificationConfidence() < 0.85) {
            findings.add(new DocCheckFinding("WARN", "LOW_CLASSIFICATION_CONFIDENCE",
                    "Classification confidence %.2f below 0.85 — verify the document type".formatted(doc.getClassificationConfidence())));
        }
        if (doc.getDeclaredType() != null && doc.getClassifiedType() != null
                && !doc.getDeclaredType().equalsIgnoreCase(doc.getClassifiedType())) {
            findings.add(new DocCheckFinding("WARN", "TYPE_MISMATCH",
                    "Declared '%s' but classified '%s'".formatted(doc.getDeclaredType(), doc.getClassifiedType())));
        }
        boolean hasExtraction = !extractions.findByDocumentIdOrderByIdDesc(docId).isEmpty();
        if (!hasExtraction) {
            findings.add(new DocCheckFinding("INFO", "NO_EXTRACTION",
                    "No extraction run yet — run document-intelligence extraction"));
        }
        if (("FACILITY_DOC".equals(doc.getClassifiedType()) || "SECURITY_DOC".equals(doc.getClassifiedType()))
                && !doc.isVerified()) {
            findings.add(new DocCheckFinding("WARN", "SIGNATURE_UNVERIFIED",
                    "Legal/security document not yet verified — execution/signature check pending"));
        }
        if (findings.isEmpty()) {
            findings.add(new DocCheckFinding("OK", "CLEAN", "No issues detected"));
        }
        // The passed verdict is derived from the DETERMINISTIC finding levels — computed here,
        // before any advisory redraft, so it can never move.
        boolean passed = findings.stream().noneMatch(x -> "ERROR".equals(x.level()) || "WARN".equals(x.level()));

        // Optional advisory LLM redraft of each finding's explanation MESSAGE only. The detection
        // (which findings exist, their level + code) and the passed verdict stay deterministic; the
        // model may only reword the human-readable explanation, quoting the figures verbatim.
        // Provider 'none' (default) or an unusable reply → the deterministic messages, byte-identical.
        boolean llmDrafted = false;
        String llmModel = null;
        List<DocCheckFinding> drafted = new ArrayList<>(findings.size());
        for (DocCheckFinding f : findings) {
            LlmResult r = llmExplainCheck(doc.getFileName(), doc.getClassifiedType(), f.level(), f.code(), f.message(), ref);
            if (r.usable()) {
                drafted.add(new DocCheckFinding(f.level(), f.code(), r.text().strip()));
                llmDrafted = true;
                llmModel = r.model();
            } else {
                drafted.add(f);
            }
        }
        findings = drafted;

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("documentId", docId);
        detail.put("passed", passed);
        detail.put("advisory", true);
        if (llmDrafted) {
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
        }
        // ATTRIBUTION: llmDrafted is set inside the redraft loop, from r.usable() per finding, so it
        // is true only if the model actually reworded at least one message on THIS run. The detection
        // (which findings exist, their level + code) and the passed verdict are deterministic either
        // way, so with provider=none nothing about this event is a model output.
        audit.advisory(llmDrafted, "document-checks", "DOC_CHECKED", "Application", ref,
                "%d finding(s) on %s — advisory".formatted(findings.size(), doc.getFileName()), detail);
        return new DocCheckResponse(docId, doc.getClassifiedType(), passed, findings, true, llmDrafted);
    }

    // --------------------------------------------------- heuristics (stand-ins for the LLM)

    /**
     * The per-type PLACEHOLDER set recorded when the document yields nothing to read (no source
     * text, or text the parser recognises nothing in). Each field is
     * {@code {value, confidence:null, sourcePage:null, sourceLine:null, synthetic:true}}: the keys say
     * what this document type is expected to hold, and the values are placeholders derived from a
     * stable per-deal hash so they are not mistaken for one canned constant — but nothing here was
     * read off a document, so no field states a confidence or a citation and the extraction states
     * no overall confidence ({@link DocExtraction#CONFIDENCE_ABSENT}). These values used to be
     * published at 0.84-0.97 confidence as if measured; now the row is {@code synthetic}, routes
     * nowhere a figure could land and can never pre-fill a spread.
     */
    private void placeholderFields(String type, Map<String, Object> fields, LoanApplication app) {
        long seed = seedOf(app);
        String name = app == null || app.getCounterpartyName() == null || app.getCounterpartyName().isBlank()
                ? "ACME Industries Ltd" : app.getCounterpartyName();
        double base = app == null || app.getRequestedAmount() <= 0 ? 500_000_000.0 : app.getRequestedAmount();
        switch (type) {
            case "FINANCIAL_STATEMENT" -> {
                double revMult = 1.6 + (seed % 22) / 10.0;              // 1.6 .. 3.7x the requested amount
                double margin = 0.12 + ((seed / 7) % 17) / 100.0;       // 12% .. 28% EBITDA margin
                double debtMult = 0.7 + ((seed / 13) % 13) / 10.0;      // 0.7 .. 1.9x
                long revenue = roundMillion(base * revMult);
                placeholder(fields, "reporting_period", "FY" + (2024 + (int) (seed % 2)));
                placeholder(fields, "revenue", revenue);
                placeholder(fields, "ebitda", roundMillion(revenue * margin));
                placeholder(fields, "total_debt", roundMillion(base * debtMult));
                placeholder(fields, "auditor", AUDITORS[(int) (seed % AUDITORS.length)]);
            }
            case "KYC_ID" -> {
                String cin = "U%05dMH%04dPLC%06d".formatted(seed % 100000L, 2005 + (seed % 18L), seed % 1000000L);
                int y = 2004 + (int) (seed % 20), mo = 1 + (int) ((seed / 3) % 12), day = 1 + (int) ((seed / 11) % 28);
                placeholder(fields, "legal_name", name);
                placeholder(fields, "registration_number", cin);
                placeholder(fields, "incorporation_date", "%04d-%02d-%02d".formatted(y, mo, day));
                placeholder(fields, "registered_address", ADDRESSES[(int) (seed % ADDRESSES.length)]);
            }
            case "FACILITY_DOC", "SECURITY_DOC" -> {
                placeholder(fields, "borrower", name);
                placeholder(fields, "facility_amount", roundMillion(base));
                placeholder(fields, "tenor_months", app == null || app.getTenorMonths() <= 0 ? 60 : app.getTenorMonths());
                placeholder(fields, "governing_law", governingLaw(app));
                placeholder(fields, "security", "First pari-passu charge on fixed assets");
            }
            case "BANK_STATEMENT" -> {
                placeholder(fields, "account_number", "•••• %04d".formatted(seed % 10000L));
                placeholder(fields, "average_balance", roundMillion(base * (0.02 + (seed % 8) / 100.0)));
                placeholder(fields, "inward_returns", (int) (seed % 3));
            }
            case "TAX_GST" -> {
                placeholder(fields, "gstin", "%02dABCDE%04dF1Z%d".formatted(1 + (seed % 37L), seed % 10000L, seed % 10L));
                placeholder(fields, "annual_turnover", roundMillion(base * (1.6 + (seed % 20) / 10.0)));
            }
            default -> {
                placeholder(fields, "document_title", "Unstructured document");
            }
        }
    }

    /** Sample auditor names for the deterministic FS extraction (generic, not real firms). */
    private static final String[] AUDITORS = {
            "BigFour LLP", "Sterling Audit LLP", "Meridian Assurance", "Anchor Chartered Accountants",
            "Crestview Auditors LLP", "Pinnacle & Partners"};
    /** Sample registered addresses for the deterministic KYC extraction. */
    private static final String[] ADDRESSES = {
            "Plot 42, MIDC, Mumbai", "Sector 18, Gurugram", "Whitefield, Bengaluru",
            "GIFT City, Gandhinagar", "Guindy, Chennai", "Salt Lake, Kolkata"};

    /** Stable, sign-safe per-deal hash so sample values vary by borrower/segment but stay deterministic. */
    private static long seedOf(LoanApplication app) {
        String basis = app == null ? ""
                : (nz(app.getCounterpartyRef()) + "|" + nz(app.getReference()) + "|" + nz(app.getSegment()));
        if (basis.isBlank()) basis = "ACME";
        long h = 1125899906842597L;
        for (int i = 0; i < basis.length(); i++) {
            h = 31 * h + basis.charAt(i);
        }
        return h & Long.MAX_VALUE;
    }

    /** Rounds to the nearest million so the sample figures read like reported financials. */
    private static long roundMillion(double v) {
        return Math.round(v / 1_000_000.0) * 1_000_000L;
    }

    private static String governingLaw(LoanApplication app) {
        String j = app == null || app.getJurisdiction() == null ? "" : app.getJurisdiction().toUpperCase();
        return j.contains("CBUAE") || j.contains("AE") ? "Laws of the UAE (DIFC)" : "Laws of India";
    }

    /**
     * A synthetic placeholder field (see {@link #placeholderFields}). A LinkedHashMap, because
     * {@code Map.of} refuses the null confidence and citations this shape exists to carry.
     */
    private static void placeholder(Map<String, Object> fields, String key, Object value) {
        Map<String, Object> cell = new LinkedHashMap<>();
        cell.put("value", value);
        cell.put("confidence", null);
        cell.put("sourcePage", null);
        cell.put("sourceLine", null);
        cell.put("synthetic", true);
        fields.put(key, cell);
    }

    /**
     * A field the content parser READ from the document's text, citing the 1-based LINE it was read
     * from as {@code sourceLine}. {@code sourcePage} is null: the extracted text records no page
     * breaks, so there is no page to cite (5.3.2 — the line number used to be stored as the page).
     */
    private static void cited(Map<String, Object> fields, String key, Object value, double confidence, int line) {
        Map<String, Object> cell = new LinkedHashMap<>();
        cell.put("value", value);
        cell.put("confidence", confidence);
        cell.put("sourcePage", null);
        cell.put("sourceLine", line);
        fields.put(key, cell);
    }

    // --------------------------------------------- deterministic content parser (from real text)

    /**
     * Derives extraction fields FROM the document's real text using case-insensitive regex, keyed
     * to the document {@code type}. Each hit is stored via {@link #cited} with the 1-based LINE
     * NUMBER where it was found as its {@code sourceLine}, so the UI can point at the evidence. This
     * is deterministic PARSING (not generation): every value is copied verbatim from the text.
     * Returns the number of fields recognised — 0 means the caller records the SYNTHETIC
     * placeholder set instead. The result is still a governed SUGGESTED advisory extraction.
     */
    int parseFieldsFromText(String type, String text, Map<String, Object> fields) {
        if (text == null || text.isBlank()) {
            return 0;
        }
        int before = fields.size();
        switch (type == null ? "OTHER" : type) {
            case "FINANCIAL_STATEMENT" -> parseFinancialStatement(text, fields);
            case "TAX_GST" -> {
                gstin(fields, text);
                money(fields, text, "annual_turnover",
                        "(?:aggregate\\s+turnover|annual\\s+turnover|turnover)", 0.87);
            }
            case "BANK_STATEMENT" -> parseBankStatement(text, fields);
            case "BUREAU_REPORT" -> parseBureauReport(text, fields);
            // The identity types share the full borrower-profile key set from the shared parser.
            case "KYC_ID", "MOA_AOA", "CONSTITUTION", "UBO" ->
                    com.helix.common.docintel.IdentityFieldParser.parseIdentityFields(text, fields);
            case "FACILITY_DOC", "SECURITY_DOC" -> parseFacility(text, fields);
            default -> {
                // Unknown type: still attempt the common financial signals + identifiers.
                money(fields, text, "revenue", "(?:total\\s+revenue|revenue|turnover)", 0.85);
                gstin(fields, text);
                cin(fields, text);
                period(fields, text);
            }
        }
        return fields.size() - before;
    }

    /**
     * FINANCIAL_STATEMENT — emit as many canonical INPUT_LINES keys as the text supports (the router's
     * {@code spreadFromExtraction} maps each lower-cased key onto a taxonomy line, so more lines here
     * means a fuller DRAFT spread). Every value is copied verbatim; derived lines (EBITDA, total_debt)
     * are surfaced too but the spread engine recomputes derived lines — they never seed the grid.
     */
    private void parseFinancialStatement(String text, Map<String, Object> fields) {
        money(fields, text, "revenue",
                "(?:total\\s+revenue|revenue\\s+from\\s+operations|revenue|turnover|net\\s+sales|sales)", 0.90);
        money(fields, text, "cogs",
                "(?:cost\\s+of\\s+goods\\s+sold|cost\\s+of\\s+sales|cost\\s+of\\s+materials\\s+consumed|cogs)", 0.86);
        money(fields, text, "operating_expenses",
                "(?:operating\\s+expenses|other\\s+expenses|opex)", 0.84);
        money(fields, text, "depreciation",
                "(?:depreciation(?:\\s+(?:and|&|and\\s+amortisation|amortisation))?|depreciation\\s+amortisation)", 0.84);
        money(fields, text, "interest_expense",
                "(?:interest\\s+expense|finance\\s+cost[s]?|interest)", 0.84);
        // "Profit before tax" precedes the tax line on every statement, and the bare "tax" alternative
        // took its figure (PBT) as the tax expense. The lookbehind keeps "before tax" out.
        money(fields, text, "tax", "(?:tax\\s+expense|income\\s+tax|current\\s+tax|(?<!before\\s)tax)", 0.82);
        money(fields, text, "ebitda", "ebitda", 0.88);
        money(fields, text, "total_assets", "(?:total\\s+assets)", 0.86);
        // "Total non-current assets" and "Other current assets" both precede "Total current assets" on a
        // Schedule III balance sheet, and "current assets" matched inside each. Same for liabilities below.
        money(fields, text, "current_assets", "(?:(?<!non[- ])(?<!other\\s)current\\s+assets)", 0.84);
        money(fields, text, "cash",
                "(?:cash\\s+and\\s+cash\\s+equivalents|cash\\s+&\\s+cash\\s+equivalents|cash)", 0.84);
        money(fields, text, "current_liabilities", "(?:(?<!non[- ])(?<!other\\s)current\\s+liabilities)", 0.84);
        money(fields, text, "short_term_debt",
                "(?:short[- ]term\\s+debt|short[- ]term\\s+borrowings)", 0.84);
        money(fields, text, "long_term_debt",
                "(?:long[- ]term\\s+debt|long[- ]term\\s+borrowings)", 0.84);
        money(fields, text, "total_debt",
                "(?:total\\s+debt|total\\s+borrowings|gross\\s+debt)", 0.86);
        money(fields, text, "net_worth",
                "(?:net\\s+worth|shareholders'?\\s+equity|total\\s+equity)", 0.85);
        money(fields, text, "cfo",
                "(?:cash\\s+flow\\s+from\\s+operations|net\\s+cash\\s+from\\s+operating\\s+activities"
                        + "|operating\\s+cash\\s+flow)", 0.83);
        period(fields, text);
        lineTail(fields, text, "auditor", "(?:statutory\\s+auditor|auditor)s?", 0.90);
    }

    /** BANK_STATEMENT — banking-relationship borrower-profile fields (+ the legacy account signals). */
    private void parseBankStatement(String text, Map<String, Object> fields) {
        lineTail(fields, text, "leadBank",
                "(?:lead\\s+bank|name\\s+of\\s+bank|banker|bank\\s+name)", 0.84);
        lineTail(fields, text, "bankingArrangement",
                "(?:banking\\s+arrangement|type\\s+of\\s+banking|consortium|multiple\\s+banking)", 0.80);
        lineTail(fields, text, "accountConductSummary",
                "(?:account\\s+conduct|conduct\\s+of\\s+(?:the\\s+)?account|account\\s+summary|remarks)", 0.78);
        lineTail(fields, text, "account_number",
                "(?:account\\s*(?:no|number)|a/c\\s*no)\\.?\\s*[:\\-]?", 0.90);
        money(fields, text, "average_balance", "(?:average\\s+balance|avg\\s+balance)", 0.82);
    }

    /** BUREAU_REPORT — credit-bureau borrower-profile fields. */
    private void parseBureauReport(String text, Map<String, Object> fields) {
        lineTail(fields, text, "bureauName",
                "(?:name\\s+of\\s+bureau|credit\\s+bureau|bureau\\s+name|bureau)", 0.82);
        money(fields, text, "bureauScore",
                "(?:bureau\\s+score|credit\\s+score|cibil\\s+score|commercial\\s+cibil\\s+rank|score)", 0.85);
        lineTail(fields, text, "bureauReportDate",
                "(?:bureau\\s+report\\s+date|report\\s+date|as\\s+on|dated)", 0.80);
        lineTail(fields, text, "defaulterStatus",
                "(?:defaulter\\s+status|default\\s+status)", 0.80);
        lineTail(fields, text, "willfulDefaulter",
                "(?:wil?l?ful\\s+defaulter)", 0.80);
        lineTail(fields, text, "crilcReported",
                "(?:crilc\\s+reported|reported\\s+to\\s+crilc|crilc\\s+status|crilc)", 0.78);
    }

    /** FACILITY_DOC / SECURITY_DOC — facility fields (+ any sublimit hint) for a draft ProposedFacility. */
    private void parseFacility(String text, Map<String, Object> fields) {
        lineTail(fields, text, "facilityType",
                "(?:facility\\s+type|type\\s+of\\s+facility|nature\\s+of\\s+facility)", 0.85);
        money(fields, text, "amount",
                "(?:facility\\s+amount|sanctioned\\s+amount|loan\\s+amount|sanctioned\\s+limit|limit)", 0.88);
        lineTail(fields, text, "currency", "(?:currency|denominated\\s+in|ccy)", 0.82);
        money(fields, text, "tenorMonths",
                "(?:tenor|tenure|repayment\\s+period)(?:\\s*\\(months\\))?", 0.82);
        lineTail(fields, text, "purpose", "(?:purpose|end[- ]use|end\\s+use\\s+of\\s+funds)", 0.80);
        money(fields, text, "indicativeRate",
                "(?:indicative\\s+rate|rate\\s+of\\s+interest|interest\\s+rate|roi)", 0.80);
        lineTail(fields, text, "rateType", "(?:rate\\s+type)", 0.80);
        lineTail(fields, text, "benchmarkCode",
                "(?:benchmark(?:\\s+code)?|reference\\s+rate)", 0.78);
        money(fields, text, "spreadBps", "(?:spread|margin)(?:\\s*\\(bps\\))?", 0.78);
        lineTail(fields, text, "sublimit_hint", "(?:sub[- ]?limit)", 0.75);
        lineTail(fields, text, "borrower", "(?:name\\s+of\\s+borrower|borrower|obligor)", 0.85);
    }

    /**
     * Matches {@code <label> [:-] [currency] <number>}; stores the number (long when integral). The first
     * match is the reading — unless the SAME label, as written, states a DIFFERENT value on another line of
     * the text (Theme C3, CONFLICTING_EVIDENCE): then the field is an abstention cell naming both lines, never
     * one of the two picked silently.
     */
    private void money(Map<String, Object> fields, String text, String key, String labelRegex, double conf) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile(
                "(?i)(" + labelRegex + ")\\s*[:\\-]?\\s*(?:(?:rs|inr|usd|\\$|₹|aed)\\.?\\s*)?([0-9][0-9,]*(?:\\.[0-9]+)?)")
                .matcher(text);
        String firstLabel = null;
        Object firstVal = null;
        int firstLine = -1;
        List<String> conflicting = new ArrayList<>();
        while (m.find()) {
            String cleaned = m.group(m.groupCount()).replace(",", "");
            Object val;
            try {
                double d = Double.parseDouble(cleaned);
                val = (d == Math.floor(d) && !Double.isInfinite(d)
                        && Math.abs(d) < 9.0e18) ? (Object) (long) d : (Object) d;
            } catch (NumberFormatException ignored) {
                continue;   // not a parseable number — skip it rather than invent one
            }
            int line = lineOf(text, m.start());
            String label = m.group(1).toLowerCase(java.util.Locale.ROOT).replaceAll("\\s+", " ").trim();
            if (firstLabel == null) {
                firstLabel = label;
                firstVal = val;
                firstLine = line;
            } else if (label.equals(firstLabel) && line != firstLine && !String.valueOf(val).equals(String.valueOf(firstVal))) {
                conflicting.add("line " + line + ": " + m.group().trim());
            }
        }
        if (firstLabel == null) {
            return;
        }
        if (conflicting.isEmpty()) {
            cited(fields, key, firstVal, conf, firstLine);
            return;
        }
        List<String> sources = new ArrayList<>();
        sources.add("line " + firstLine + ": " + firstLabel + " " + firstVal);
        sources.addAll(conflicting);
        fields.put(key, abstentionCell(Abstention.conflict(key + " is stated with different values under the same label '"
                + firstLabel + "' (" + String.join("; ", sources) + ") — no value is taken; a reviewer decides", sources)));
    }

    /** Reporting period like {@code FY2025} / {@code FY 2024-25}. */
    private void period(Map<String, Object> fields, String text) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile(
                "(?i)\\bFY\\s?(20\\d\\d(?:\\s?[-/]\\s?\\d{2,4})?)").matcher(text);
        if (m.find()) {
            cited(fields, "reporting_period", "FY" + m.group(1).replaceAll("\\s", ""), 0.94, lineOf(text, m.start()));
        }
    }

    /** GSTIN — 2-digit state + 10-char PAN + entity/Z/check (15 chars). */
    private void gstin(Map<String, Object> fields, String text) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile(
                "\\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z])\\b").matcher(text);
        if (m.find()) {
            cited(fields, "gstin", m.group(1), 0.96, lineOf(text, m.start()));
        }
    }

    /** CIN — 21-char corporate identity number (e.g. U74999MH2015PLC123456). */
    private void cin(Map<String, Object> fields, String text) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile(
                "\\b([LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6})\\b").matcher(text);
        if (m.find()) {
            cited(fields, "cin", m.group(1), 0.95, lineOf(text, m.start()));
        }
    }

    /** Captures the remainder of the line after {@code <label>[:-]} (trimmed + capped). */
    private void lineTail(Map<String, Object> fields, String text, String key, String labelRegex, double conf) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile(
                "(?i)" + labelRegex + "\\s*[:\\-]?\\s*([^\\r\\n]+)").matcher(text);
        if (m.find()) {
            String v = m.group(1).trim();
            if (v.length() > 120) {
                v = v.substring(0, 120).trim();
            }
            if (!v.isBlank()) {
                cited(fields, key, v, conf, lineOf(text, m.start()));
            }
        }
    }

    /** 1-based line number of a char offset in {@code text}. */
    private static int lineOf(String text, int offset) {
        int line = 1;
        int end = Math.min(offset, text.length());
        for (int i = 0; i < end; i++) {
            if (text.charAt(i) == '\n') {
                line++;
            }
        }
        return line;
    }

    private String detectLanguage(String fileName) {
        if (fileName == null) return "en";
        String f = fileName.toLowerCase();
        if (f.contains("_ar") || f.contains("arabic")) return "ar";
        if (f.contains("_hi") || f.contains("hindi")) return "hi";
        if (f.contains("_fr")) return "fr";
        return "en";
    }

    private String toLegal(String text, List<String> notes) {
        String out = text.trim();
        out = replaceWord(out, "we'll", "the Lender shall", notes, "expanded contraction → obligation");
        out = replaceWord(out, "you'll", "the Borrower shall", notes, "expanded contraction → obligation");
        out = replaceWord(out, "asap", "without undue delay", notes, "informal → legal phrasing");
        out = replaceWord(out, "ok", "acceptable", notes, "informal → formal");
        out = replaceWord(out, "deal", "facility", notes, "colloquial → defined term");
        out = replaceWord(out, "must", "shall", notes, "imperative → covenant register");
        if (!out.endsWith(".")) out = out + ".";
        if (notes.isEmpty()) notes.add("No informal phrasing detected; minor formatting applied");
        return capitalise(out);
    }

    private String toPlain(String text, List<String> notes) {
        String out = text.trim();
        out = replaceWord(out, "shall", "must", notes, "legal → plain");
        out = replaceWord(out, "heretofore", "until now", notes, "archaic → plain");
        out = replaceWord(out, "notwithstanding", "despite", notes, "legalese → plain");
        out = replaceWord(out, "pursuant to", "under", notes, "legalese → plain");
        if (notes.isEmpty()) notes.add("Already plain; no changes needed");
        return capitalise(out);
    }

    private String replaceWord(String s, String from, String to, List<String> notes, String note) {
        String replaced = s.replaceAll("(?i)\\b" + java.util.regex.Pattern.quote(from) + "\\b", to);
        if (!replaced.equals(s)) notes.add("'" + from + "' → '" + to + "' (" + note + ")");
        return replaced;
    }

    private String capitalise(String s) {
        return s.isEmpty() ? s : Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    private DocExtraction get(Long id) {
        return extractions.findById(id).orElseThrow(() -> ApiException.notFound("No extraction: " + id));
    }
}
