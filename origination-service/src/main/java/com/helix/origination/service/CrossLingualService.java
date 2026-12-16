package com.helix.origination.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentLayout;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.lang.LanguageDetector;
import com.helix.common.lang.TranslationGlossary;
import com.helix.common.llm.Abstention;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptFence;
import com.helix.common.privacy.ConfigMasters;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.DocumentTranslation;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.DocumentRepository;
import com.helix.origination.repo.DocumentTranslationRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Cross-lingual document AI (E3), on a deal document of record. ADVISORY throughout: nothing here is read into a
 * figure, a rating, a price or a status, and the original stays the document of record.
 *
 * <ul>
 *   <li><b>Pages</b> ({@link #pages}) — the document page by page with its structure ({@link DocumentLayout}:
 *       paragraphs and tables kept as rows and cells where the PDF / OCR layer gives them), each page and block with
 *       its deterministic language ({@link LanguageDetector}).</li>
 *   <li><b>Translation</b> ({@link #translate}) — block by block beside the original. The governed
 *       {@code TRANSLATION_GLOSSARY} pair is applied before (the terms the block holds are required renderings) and
 *       after (a rendering the model missed is put in where the source term was left; one still absent is reported
 *       and lowers the confidence). Each block goes through the one LLM boundary ({@code GovernedLlmClient}: fenced,
 *       egress-checked, screened) under capability {@code doc-translation}, gated by the AI capability control. The
 *       confidence is DETERMINISTIC — detection × glossary × figures-preserved × length × table structure — never the
 *       model's own number. Every translated block is labelled "machine translation — verify". With provider
 *       {@code none} (or the capability off) the block is "original only, not translated": never a fabricated
 *       translation.</li>
 *   <li><b>Verify / reject</b> — a named person other than the requester (person-only; soft gate
 *       {@code translation-verify}).</li>
 *   <li><b>Corpus</b> ({@link #corpus}) — the read decision-service's cross-document Q&amp;A retrieves over: every
 *       block of every servable document of a deal with its page, block id and, where one exists, its latest
 *       un-rejected translation.</li>
 * </ul>
 * <p>No autonomous learning: nothing a model answers or a reviewer accepts is written back into the glossary or any
 * model; the glossary changes only through a maker-checker master edit.</p>
 */
@Service
public class CrossLingualService {

    private static final Logger log = LoggerFactory.getLogger(CrossLingualService.class);
    public static final String CAPABILITY = "doc-translation";
    public static final String MT_LABEL = "Machine translation — verify against the original before relying on it";
    static final int MAX_TRANSLATED_BLOCKS = 80;
    static final int MAX_BLOCK_CHARS = 4000;
    static final long GLOSSARY_TTL_MS = 5_000;

    private final DocumentRepository documents;
    private final LoanApplicationRepository applications;
    private final DocumentTranslationRepository translations;
    private final ObjectProvider<DocumentStoreService> store;
    private final ObjectProvider<com.helix.common.dms.integrity.DocumentIntegrityService> integrity;
    private final LlmClient llm;
    private final AiGovernanceClient governance;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final ConfigMasters config;
    private final ObjectProvider<KeyedLock> keyedLock;
    private final Map<String, CachedGlossary> glossaryCache = new ConcurrentHashMap<>();

    public CrossLingualService(DocumentRepository documents, LoanApplicationRepository applications,
                               DocumentTranslationRepository translations, ObjectProvider<DocumentStoreService> store,
                               ObjectProvider<com.helix.common.dms.integrity.DocumentIntegrityService> integrity,
                               LlmClient llm, AiGovernanceClient governance, ActorDirectory roles, AuditService audit,
                               PlatformTransactionManager txm,
                               @Value("${helix.config-service.base-url:}") String configUrl,
                               ObjectProvider<KeyedLock> keyedLock) {
        this.documents = documents;
        this.applications = applications;
        this.translations = translations;
        this.store = store;
        this.integrity = integrity;
        this.llm = llm;
        this.governance = governance;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.config = new ConfigMasters(configUrl);
        this.keyedLock = keyedLock;
    }

    // ------------------------------------------------------------------ pages

    /** The document's layout as read, with the source it was read from. */
    record Read(Document doc, LoanApplication app, DocumentLayout.Layout layout, String sourceStatus, String refusal) {
    }

    Read read(Long docId) {
        Document doc = documents.findById(docId).orElseThrow(() -> ApiException.notFound("No document: " + docId));
        LoanApplication app = doc.getApplicationId() == null ? null : applications.findById(doc.getApplicationId()).orElse(null);
        com.helix.common.dms.integrity.DocumentIntegrityService checks = integrity.getIfAvailable();
        String refusal = checks == null || doc.getStoredDocId() == null ? null : checks.refusalFor(doc.getStoredDocId());
        if (refusal != null) return new Read(doc, app, new DocumentLayout.Layout(List.of(), "QUARANTINED", refusal), "REFUSED", refusal);
        DocumentLayout.Layout layout = null;
        DocumentStoreService dms = store.getIfAvailable();
        if (doc.getStoredDocId() != null && dms != null) {
            try {
                DocumentStoreService.Download d = dms.retrieveInternal(doc.getStoredDocId());
                layout = DocumentLayout.of(d.document().getFilename(), d.document().getContentType(), d.content());
            } catch (Exception e) {
                log.warn("stored bytes of document {} could not be read for layout: {}", docId, e.getMessage());
            }
        }
        if ((layout == null || !layout.hasText()) && doc.getExtractedText() != null && !doc.getExtractedText().isBlank()) {
            // the text stored at upload (OCR or a text decode): cells from tabs / pipes / runs of spaces, pages on form feeds
            layout = DocumentLayout.fromText(doc.getExtractedText(),
                    doc.getExtractionMethod() == null ? "STORED_TEXT" : doc.getExtractionMethod(),
                    doc.isOcrUsed() ? "OCR_LAYOUT" : "TEXT_DELIMITED");
        }
        if (layout == null) layout = new DocumentLayout.Layout(List.of(), "NONE", "No stored text or bytes for this document");
        return new Read(doc, app, layout, layout.hasText() ? "SOURCE_TEXT" : "NO_SOURCE_TEXT", null);
    }

    public Map<String, Object> pages(Long docId) {
        Read r = read(docId);
        Map<String, Object> out = header(r);
        List<Map<String, Object>> pages = new ArrayList<>();
        Map<String, Integer> letters = new LinkedHashMap<>();
        for (DocumentLayout.Page p : r.layout().pages()) {
            LanguageDetector.Detection pd = LanguageDetector.detect(p.text());
            if (pd.determined()) letters.merge(pd.language(), pd.letters(), Integer::sum);
            List<Map<String, Object>> blocks = new ArrayList<>();
            for (DocumentLayout.Block b : p.blocks()) {
                Map<String, Object> bm = b.toMap();
                bm.put("language", LanguageDetector.detect(b.text()).toMap());
                blocks.add(bm);
            }
            Map<String, Object> pm = new LinkedHashMap<>();
            pm.put("page", p.page());
            pm.put("language", pd.toMap());
            pm.put("blocks", blocks);
            pm.put("tables", p.blocks().stream().filter(DocumentLayout.Block::isTable).count());
            pages.add(pm);
        }
        out.put("pages", pages);
        out.put("languages", languageShares(letters));
        out.put("tableCount", r.layout().tableCount());
        out.put("detectionMethod", LanguageDetector.METHOD);
        out.put("statement", "Read from the document itself, page by page. Tables are kept as rows and cells where the "
                + "PDF or OCR layer gives the structure; a scan the layer could not segment stays a paragraph. Language "
                + "detection is deterministic (script ranges and a small stop-word model).");
        return out;
    }

    private Map<String, Object> header(Read r) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("documentId", r.doc().getId());
        out.put("fileName", r.doc().getFileName());
        out.put("classifiedType", r.doc().getClassifiedType());
        out.put("applicationRef", r.app() == null ? null : r.app().getReference());
        out.put("sourceStatus", r.sourceStatus());
        out.put("method", r.layout().method());
        out.put("note", r.layout().note());
        out.put("refusedBecause", r.refusal());
        out.put("pageCount", r.layout().pages().size());
        return out;
    }

    private static List<Map<String, Object>> languageShares(Map<String, Integer> letters) {
        int total = letters.values().stream().mapToInt(Integer::intValue).sum();
        List<Map<String, Object>> out = new ArrayList<>();
        letters.entrySet().stream().sorted((a, b) -> Integer.compare(b.getValue(), a.getValue())).forEach(e -> {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("language", e.getKey());
            m.put("languageName", LanguageDetector.nameOf(e.getKey()));
            m.put("share", total == 0 ? 0.0 : Math.round(100.0 * e.getValue() / total) / 100.0);
            out.add(m);
        });
        return out;
    }

    // ------------------------------------------------------------------ the glossary (governed, strict read + fallback)

    public record GlossaryRead(List<TranslationGlossary.Term> terms, String source, Integer version) {
    }

    private record CachedGlossary(long at, GlossaryRead read) {
    }

    public GlossaryRead glossary(String src, String tgt) {
        String key = TranslationGlossary.key(src, tgt);
        CachedGlossary c = glossaryCache.get(key);
        if (c != null && System.currentTimeMillis() - c.at() < GLOSSARY_TTL_MS) return c.read();
        GlossaryRead read;
        ConfigMasters.Read r = config.listActive(TranslationGlossary.MASTER_TYPE);
        if (r.ok()) {
            ConfigMasters.Rec rec = r.records().stream().filter(x -> key.equalsIgnoreCase(x.recordKey())).findFirst().orElse(null);
            read = rec == null || Boolean.FALSE.equals(rec.payload().get("active"))
                    ? new GlossaryRead(List.of(), "NONE", null)
                    : new GlossaryRead(TranslationGlossary.termsOf(rec.payload()), "MASTER", rec.version());
        } else {
            Map<String, Object> def = TranslationGlossary.defaults().get(key);
            read = def == null ? new GlossaryRead(List.of(), "NONE", null)
                    : new GlossaryRead(TranslationGlossary.termsOf(def), "BUILT_IN_DEFAULT", null);
        }
        glossaryCache.put(key, new CachedGlossary(System.currentTimeMillis(), read));
        return read;
    }

    public void invalidateGlossary() {
        glossaryCache.clear();
    }

    // ------------------------------------------------------------------ translation

    public Map<String, Object> translate(Long docId, String targetLanguage, List<Integer> onlyPages, String actorHeader) {
        String actor = requirePerson(actorHeader, "a translation is requested by a named person");
        roles.requireRecognised(actor, ProtectedAction.TRANSLATION_VERIFY);
        String tgt = targetLanguage == null || targetLanguage.isBlank() ? "en" : targetLanguage.strip().toLowerCase(Locale.ROOT);
        if (!LanguageDetector.supported().contains(tgt)) {
            throw ApiException.badRequest("targetLanguage must be one of " + String.join(", ", LanguageDetector.supported()));
        }
        Read r = read(docId);
        if (r.refusal() != null) throw ApiException.conflict(r.refusal() + " — it is not translated");
        String jurisdiction = r.app() == null ? null : r.app().getJurisdiction();
        boolean capabilityOn;
        try {
            capabilityOn = governance.isEnabled(AiCapability.DOC_TRANSLATION, jurisdiction);
        } catch (Exception e) {
            capabilityOn = false;
        }
        boolean providerOn = llm.enabled();
        String offReason = !capabilityOn ? "AI suggestions are off for doc-translation"
                : !providerOn ? "no model is configured (provider none)" : null;
        String subjectRef = r.app() == null ? null : r.app().getReference();

        List<Map<String, Object>> blocks = new ArrayList<>();
        Set<String> sourceLangs = new LinkedHashSet<>();
        List<LlmSafety> safeties = new ArrayList<>();
        Set<String> glossarySources = new LinkedHashSet<>();
        int calls = 0;
        int translated = 0;
        int needing = 0;
        Double minConf = null;
        for (DocumentLayout.Page p : r.layout().pages()) {
            if (onlyPages != null && !onlyPages.isEmpty() && !onlyPages.contains(p.page())) continue;
            for (DocumentLayout.Block b : p.blocks()) {
                LanguageDetector.Detection det = LanguageDetector.detect(b.text());
                Map<String, Object> bm = new LinkedHashMap<>();
                bm.put("id", b.id());
                bm.put("page", b.page());
                bm.put("index", b.index());
                bm.put("kind", b.kind());
                bm.put("original", b.text());
                if (b.rows() != null) bm.put("originalRows", b.rows());
                bm.put("language", det.toMap());
                bm.put("modelDrafted", false);
                if (!det.determined()) {
                    status(bm, "NO_LANGUAGE", "Figures or codes only: nothing to translate; the original stands");
                    blocks.add(bm);
                    continue;
                }
                if (det.language().equals(tgt)) {
                    status(bm, "SAME_LANGUAGE", "Already in " + LanguageDetector.nameOf(tgt));
                    blocks.add(bm);
                    continue;
                }
                needing++;
                sourceLangs.add(det.language());
                GlossaryRead g = glossary(det.language(), tgt);
                glossarySources.add(g.source());
                List<TranslationGlossary.Term> required = TranslationGlossary.termsIn(b.text(), g.terms());
                bm.put("glossarySource", g.source());
                if (offReason != null) {
                    status(bm, "NOT_TRANSLATED", "Original only — not translated: " + offReason);
                    bm.put("glossary", required.stream().map(t -> new TranslationGlossary.Applied(t.source(), t.target(),
                            "FOUND").toMap()).toList());
                    blocks.add(bm);
                    continue;
                }
                if (calls >= MAX_TRANSLATED_BLOCKS) {
                    status(bm, "NOT_TRANSLATED", "Original only — over the " + MAX_TRANSLATED_BLOCKS
                            + "-block limit of one run; translate the remaining pages in another run");
                    blocks.add(bm);
                    continue;
                }
                calls++;
                LlmResult res = call(b, det.language(), tgt, required, subjectRef);
                LlmSafety safety = res.configured() || res.error() != null ? res.safetyOrNone() : null;
                if (safety != null) safeties.add(safety);
                if (!res.usable()) {
                    String why = safety != null && safety.quarantined()
                            ? "the model's answer was withheld by the AI-safety screen (" + safety.quarantineReason() + ")"
                            : safety != null && safety.egressRefused() ? "the model call was refused by the egress allow-list"
                            : "the model did not answer (" + (res.error() == null ? "no answer" : cut(res.error(), 160)) + ")";
                    status(bm, safety != null && safety.quarantined() ? "WITHHELD" : "NOT_TRANSLATED",
                            "Original only — not translated: " + why);
                    blocks.add(bm);
                    continue;
                }
                Abstention abst = res.safetyOrNone().abstention();
                if (abst != null) {
                    status(bm, "ABSTAINED", "The model abstained: " + abst.reason());
                    bm.put("abstention", abst.toMap());
                    blocks.add(bm);
                    continue;
                }
                Map<String, Object> outcome = finishTranslation(b, det, res.text().strip(), required);
                bm.putAll(outcome);
                bm.put("modelDrafted", true);
                double conf = ((Number) outcome.get("confidence")).doubleValue();
                llm.reportConfidence(CAPABILITY, conf);
                minConf = minConf == null ? conf : Math.min(minConf, conf);
                translated++;
                blocks.add(bm);
            }
        }
        String status = translated > 0 ? (translated == needing ? DocumentTranslation.TRANSLATED : DocumentTranslation.PARTIAL)
                : needing == 0 ? DocumentTranslation.SAME_LANGUAGE : DocumentTranslation.NOT_TRANSLATED;
        String label = switch (status) {
            case DocumentTranslation.TRANSLATED, DocumentTranslation.PARTIAL -> MT_LABEL;
            case DocumentTranslation.SAME_LANGUAGE -> "Already in " + LanguageDetector.nameOf(tgt) + ": nothing to translate";
            default -> "Original only — not translated" + (offReason == null ? "" : ": " + offReason);
        };
        boolean modelDrafted = translated > 0;
        int total = blocks.size();
        int done = translated;
        int modelCalls = calls;
        Double confidence = minConf;
        String glossarySource = glossarySources.isEmpty() ? "NONE" : String.join("+", glossarySources);
        LlmSafety merged = safeties.isEmpty() ? null : LlmSafety.merge(safeties);
        Map<String, Object> ps = LlmSafety.block(merged, List.of());
        Map<String, Object> structure = new LinkedHashMap<>();
        structure.put("method", r.layout().method());
        structure.put("tableCount", r.layout().tableCount());
        structure.put("pageCount", r.layout().pages().size());
        return tx.execute(st -> {
            DocumentTranslation t = new DocumentTranslation();
            t.setDocumentId(r.doc().getId());
            t.setApplicationRef(subjectRef);
            t.setFileName(r.doc().getFileName());
            t.setSourceLanguages(new ArrayList<>(sourceLangs));
            t.setTargetLanguage(tgt);
            t.setStatus(status);
            t.setModelDrafted(modelDrafted);
            t.setLabel(cut(label, 400));
            t.setConfidence(confidence);
            t.setBlocksTranslated(done);
            t.setBlocksTotal(total);
            t.setGlossarySource(cut(glossarySource, 30));
            Map<String, Object> content = new LinkedHashMap<>();
            content.put("blocks", blocks);
            content.put("structure", structure);
            content.put("pages", onlyPages == null ? List.of() : onlyPages);
            t.setContent(content);
            t.setPromptSafety(ps);
            t.setRequestedBy(actor);
            t.setRequestedAt(Instant.now());
            DocumentTranslation saved = translations.save(t);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("documentId", r.doc().getId());
            detail.put("targetLanguage", tgt);
            detail.put("sourceLanguages", new ArrayList<>(sourceLangs));
            detail.put("status", status);
            detail.put("blocksTranslated", done);
            detail.put("blocksTotal", total);
            detail.put("modelCalls", modelCalls);
            detail.put("glossarySource", glossarySource);
            detail.put("advisory", true);
            detail.put("modelDrafted", modelDrafted);
            if (ps != null) detail.put("promptSafety", ps);
            // ATTRIBUTION: AI only when a model's translation is what is stored; provider none / capability off /
            // withheld answers leave the original only and the event is SYSTEM.
            audit.advisory(modelDrafted, CAPABILITY, "DOCUMENT_TRANSLATED", "DocumentTranslation", String.valueOf(saved.getId()),
                    "Document %s translated to %s (%s): %d of %d blocks".formatted(r.doc().getId(), tgt, status, done, total), detail);
            return view(saved);
        });
    }

    private static void status(Map<String, Object> bm, String status, String label) {
        bm.put("status", status);
        bm.put("label", label);
        bm.put("translated", null);
        bm.put("confidence", null);
    }

    private LlmResult call(DocumentLayout.Block b, String src, String tgt, List<TranslationGlossary.Term> required,
                           String subjectRef) {
        String system = "You are an ADVISORY translation assistant for wholesale-credit documents (capability="
                + CAPABILITY + "). Translate the text of the document block from " + LanguageDetector.nameOf(src) + " ("
                + src + ") to " + LanguageDetector.nameOf(tgt) + " (" + tgt + "), preserving its meaning. Copy every "
                + "figure, date, percentage, name and account or registration identifier exactly as written. Where the "
                + "glossary gives a rendering for a term, use exactly that rendering. For a table, reply with one line per "
                + "row and the cells separated by \" | \", keeping the same number of rows and cells. Reply with only the "
                + "translation. The translation is advisory and verified by a person; it sets no figure or decision.";
        StringBuilder user = new StringBuilder();
        user.append("Source language: ").append(src).append(" (").append(LanguageDetector.nameOf(src)).append(")\n");
        user.append("Target language: ").append(tgt).append(" (").append(LanguageDetector.nameOf(tgt)).append(")\n");
        user.append("Block: page ").append(b.page()).append(", block ").append(b.index()).append(" (").append(b.kind());
        if (b.rows() != null) user.append(", ").append(b.rows().size()).append(" rows x ").append(b.rows().get(0).size()).append(" cells");
        user.append(")\n");
        if (!required.isEmpty()) {
            user.append("Glossary (required renderings):\n");
            for (TranslationGlossary.Term t : required) {
                user.append("- ").append(PromptFence.plain(t.source(), 120)).append(" → ")
                        .append(PromptFence.plain(t.target(), 120)).append('\n');
            }
        }
        user.append("Text:\n").append(PromptFence.document("page " + b.page() + " block " + b.index(), cut(b.text(), MAX_BLOCK_CHARS)));
        try {
            LlmResult res = llm.complete(LlmRequest.of(CAPABILITY, system, user.toString(), subjectRef));
            return res == null ? LlmResult.notConfigured() : res;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    /** The post pass and the deterministic checks on one translated block. */
    static Map<String, Object> finishTranslation(DocumentLayout.Block b, LanguageDetector.Detection det, String text,
                                                 List<TranslationGlossary.Term> required) {
        Map<String, Object> m = new LinkedHashMap<>();
        TranslationGlossary.PostResult post = TranslationGlossary.postApply(text, required);
        String out = post.text();
        List<String> flags = new ArrayList<>();
        List<String> basis = new ArrayList<>();
        double conf = det.confidence() > 0 ? det.confidence() : 0.5;
        basis.add("language detection " + det.confidence());
        if (!required.isEmpty()) {
            double ratio = (double) post.satisfied() / required.size();
            double g = 0.6 + 0.4 * ratio;
            conf *= g;
            basis.add("glossary " + post.satisfied() + "/" + required.size() + " renderings met (× " + round(g) + ")");
            if (post.satisfied() < required.size()) flags.add("GLOSSARY_UNSATISFIED");
        }
        List<String> missing = missingFigures(b.text(), out);
        int figs = figures(b.text()).size();
        if (!missing.isEmpty()) {
            conf *= 0.5;
            flags.add("FIGURE_NOT_PRESERVED");
            basis.add("figures: " + missing.size() + " of " + figs + " not in the translation (× 0.5)");
        } else if (figs > 0) {
            basis.add("figures: all " + figs + " preserved");
        }
        int ol = b.text() == null ? 0 : b.text().length();
        double lr = ol == 0 ? 1.0 : (double) out.length() / ol;
        if (lr < 0.25 || lr > 4.0) {
            conf *= 0.7;
            flags.add("LENGTH_OUT_OF_RANGE");
            basis.add("length ratio " + round(lr) + " outside 0.25–4 (× 0.7)");
        }
        List<List<String>> rows = null;
        if (b.isTable()) {
            rows = new ArrayList<>();
            for (String line : out.split("\n")) {
                String l = line.strip();
                if (l.isEmpty()) continue;
                List<String> cells = new ArrayList<>();
                for (String c : l.replaceAll("^\\|", "").replaceAll("\\|$", "").split("\\s*\\|\\s*")) cells.add(c.strip());
                rows.add(cells);
            }
            boolean same = rows.size() == b.rows().size();
            for (int i = 0; same && i < rows.size(); i++) same = rows.get(i).size() == b.rows().get(i).size();
            if (!same) {
                conf *= 0.6;
                flags.add("STRUCTURE_NOT_PRESERVED");
                basis.add("table shape not preserved (" + rows.size() + " rows vs " + b.rows().size() + ") (× 0.6)");
                rows = null;
            } else {
                basis.add("table shape preserved (" + rows.size() + " rows)");
            }
        }
        m.put("status", "TRANSLATED");
        m.put("label", MT_LABEL);
        m.put("translated", out);
        if (rows != null) m.put("translatedRows", rows);
        m.put("confidence", round(conf));
        m.put("confidenceBasis", basis);
        m.put("glossary", post.applied().stream().map(TranslationGlossary.Applied::toMap).toList());
        Map<String, Object> f = new LinkedHashMap<>();
        f.put("checked", figs);
        f.put("missing", missing);
        m.put("figures", f);
        m.put("flags", flags);
        return m;
    }

    private static final Pattern FIGURE = Pattern.compile("(?<![\\p{L}\\d])\\d[\\d,]*(?:\\.\\d+)?");

    /** The figures a text states (ASCII digits, commas dropped), in order, without repeats. */
    public static List<String> figures(String text) {
        Set<String> out = new LinkedHashSet<>();
        if (text == null) return new ArrayList<>(out);
        Matcher m = FIGURE.matcher(LanguageDetector.asciiDigits(text));
        while (m.find()) {
            String f = m.group().replace(",", "").replaceAll("\\.$", "");
            if (!f.isEmpty()) out.add(f);
        }
        return new ArrayList<>(out);
    }

    /** The figures of {@code original} that {@code translation} does not state. */
    public static List<String> missingFigures(String original, String translation) {
        Set<String> have = new LinkedHashSet<>(figures(translation));
        List<String> out = new ArrayList<>();
        for (String f : figures(original)) if (!have.contains(f)) out.add(f);
        return out;
    }

    // ------------------------------------------------------------------ reads and the human gate

    public List<Map<String, Object>> list(Long docId) {
        documents.findById(docId).orElseThrow(() -> ApiException.notFound("No document: " + docId));
        return translations.findByDocumentIdOrderByIdDesc(docId).stream().map(CrossLingualService::view).toList();
    }

    public Map<String, Object> get(Long id) {
        return view(translations.findById(id).orElseThrow(() -> ApiException.notFound("No translation: " + id)));
    }

    public Map<String, Object> review(Long id, boolean verify, String note, String actorHeader) {
        String actor = requirePerson(actorHeader, "a translation is " + (verify ? "verified" : "rejected") + " by a named person");
        roles.requireRecognised(actor, ProtectedAction.TRANSLATION_VERIFY);
        if (!verify && (note == null || note.isBlank())) throw ApiException.badRequest("a reason is required to reject a translation");
        return tx.execute(st -> {
            KeyedLock lock = keyedLock.getIfAvailable();
            if (lock != null) lock.lock("doc-translation-review", id);
            DocumentTranslation t = translations.findById(id).orElseThrow(() -> ApiException.notFound("No translation: " + id));
            if (!DocumentTranslation.UNVERIFIED.equals(t.getReviewStatus())) {
                throw ApiException.conflict("Translation " + id + " is already " + t.getReviewStatus() + " by " + t.getReviewedBy());
            }
            if (!DocumentTranslation.TRANSLATED.equals(t.getStatus()) && !DocumentTranslation.PARTIAL.equals(t.getStatus())) {
                throw ApiException.conflict("Translation " + id + " holds no machine translation (" + t.getStatus()
                        + "): there is nothing to " + (verify ? "verify" : "reject"));
            }
            if (actor.equalsIgnoreCase(t.getRequestedBy())) {
                throw ApiException.forbiddenAutonomy("The person who requested translation " + id + " (" + t.getRequestedBy()
                        + ") cannot " + (verify ? "verify" : "reject") + " it: a second person compares it with the original");
            }
            t.setReviewStatus(verify ? DocumentTranslation.VERIFIED : DocumentTranslation.REJECTED);
            t.setReviewedBy(actor);
            t.setReviewedAt(Instant.now());
            t.setReviewNote(note == null ? null : cut(note.strip(), 1000));
            translations.save(t);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("documentId", t.getDocumentId());
            detail.put("targetLanguage", t.getTargetLanguage());
            detail.put("modelDrafted", t.isModelDrafted());
            detail.put("requestedBy", t.getRequestedBy());
            detail.put("note", t.getReviewNote());
            audit.human(actor, verify ? "TRANSLATION_VERIFIED" : "TRANSLATION_REJECTED", "DocumentTranslation",
                    String.valueOf(t.getId()), "Translation %d of document %d %s by %s".formatted(t.getId(), t.getDocumentId(),
                            verify ? "verified against the original" : "rejected", actor), detail);
            return view(t);
        });
    }

    static Map<String, Object> view(DocumentTranslation t) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", t.getId());
        m.put("documentId", t.getDocumentId());
        m.put("applicationRef", t.getApplicationRef());
        m.put("fileName", t.getFileName());
        m.put("sourceLanguages", t.getSourceLanguages());
        m.put("targetLanguage", t.getTargetLanguage());
        m.put("targetLanguageName", LanguageDetector.nameOf(t.getTargetLanguage()));
        m.put("status", t.getStatus());
        m.put("reviewStatus", t.getReviewStatus());
        m.put("modelDrafted", t.isModelDrafted());
        m.put("advisory", t.isAdvisory());
        m.put("label", t.getLabel());
        m.put("confidence", t.getConfidence());
        m.put("blocksTranslated", t.getBlocksTranslated());
        m.put("blocksTotal", t.getBlocksTotal());
        m.put("glossarySource", t.getGlossarySource());
        m.put("promptSafety", t.getPromptSafety());
        m.put("requestedBy", t.getRequestedBy());
        m.put("requestedAt", t.getRequestedAt());
        m.put("reviewedBy", t.getReviewedBy());
        m.put("reviewedAt", t.getReviewedAt());
        m.put("reviewNote", t.getReviewNote());
        Map<String, Object> c = t.getContent() == null ? Map.of() : t.getContent();
        m.put("blocks", c.getOrDefault("blocks", List.of()));
        m.put("structure", c.get("structure"));
        m.put("statement", "Advisory. The original is the document of record; a machine translation is checked by a "
                + "person before anyone relies on it, and it never moves a figure.");
        return m;
    }

    // ------------------------------------------------------------------ the corpus (decision-service Q&A reads it)

    @SuppressWarnings("unchecked")
    public Map<String, Object> corpus(String applicationRef) {
        LoanApplication app = applications.findByReference(applicationRef)
                .orElseThrow(() -> ApiException.notFound("No application " + applicationRef));
        List<Document> docs = documents.findByApplicationId(app.getId());
        List<Map<String, Object>> out = new ArrayList<>();
        for (Document d : docs) {
            Read r = read(d.getId());
            Map<String, Object> dm = header(r);
            DocumentTranslation tr = translations.findByDocumentIdOrderByIdDesc(d.getId()).stream()
                    .filter(t -> !DocumentTranslation.REJECTED.equals(t.getReviewStatus()))
                    .filter(t -> DocumentTranslation.TRANSLATED.equals(t.getStatus()) || DocumentTranslation.PARTIAL.equals(t.getStatus()))
                    .findFirst().orElse(null);
            Map<String, Map<String, Object>> trBlocks = new LinkedHashMap<>();
            if (tr != null && tr.getContent() != null && tr.getContent().get("blocks") instanceof List<?> l) {
                for (Object o : l) {
                    if (o instanceof Map<?, ?> bm && "TRANSLATED".equals(bm.get("status"))) {
                        trBlocks.put(String.valueOf(bm.get("id")), (Map<String, Object>) bm);
                    }
                }
            }
            List<Map<String, Object>> blocks = new ArrayList<>();
            for (DocumentLayout.Page p : r.layout().pages()) {
                for (DocumentLayout.Block b : p.blocks()) {
                    Map<String, Object> bm = b.toMap();
                    LanguageDetector.Detection det = LanguageDetector.detect(b.text());
                    bm.put("language", det.language());
                    Map<String, Object> t = trBlocks.get(b.id());
                    if (t != null && b.text().equals(t.get("original"))) {
                        Map<String, Object> tv = new LinkedHashMap<>();
                        tv.put("translationId", tr.getId());
                        tv.put("targetLanguage", tr.getTargetLanguage());
                        tv.put("text", t.get("translated"));
                        tv.put("confidence", t.get("confidence"));
                        tv.put("reviewStatus", tr.getReviewStatus());
                        tv.put("label", MT_LABEL);
                        bm.put("translation", tv);
                    }
                    blocks.add(bm);
                }
            }
            dm.put("blocks", blocks);
            out.add(dm);
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("applicationRef", app.getReference());
        m.put("documents", out);
        m.put("generatedAt", Instant.now().toString());
        return m;
    }

    // ------------------------------------------------------------------ helpers

    private String requirePerson(String actorHeader, String why) {
        if (actorHeader == null || actorHeader.isBlank()) throw ApiException.badRequest("X-Actor is required: " + why);
        String actor = actorHeader.strip();
        PrincipalKind kind = roles.principalKind(actor);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is a " + kind + " principal: " + why);
        }
        return actor;
    }

    private static double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }
}
