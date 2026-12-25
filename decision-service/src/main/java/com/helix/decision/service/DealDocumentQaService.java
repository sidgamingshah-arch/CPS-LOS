package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.lang.LanguageDetector;
import com.helix.common.llm.Abstention;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptFence;
import com.helix.common.llm.PromptSafety;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.entity.DealDocumentAnswer;
import com.helix.decision.repo.DealDocumentAnswerRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Questions across ONE deal's documents, with page traceability (E3), on F1's cited-answer machinery. ADVISORY: an
 * answer changes no figure, status or permission and is stamped through {@code audit.advisory}.
 *
 * <ol>
 *   <li><b>Corpus</b> — origination's {@code GET /api/applications/{ref}/documents/corpus}: every block (paragraph or
 *       table) of every servable document of the deal, with its page and block id, its language and, where one exists,
 *       its latest un-rejected machine translation. A quarantined document and one with no source text are listed as
 *       not searched, never read. Origination unreachable is a 502: nothing is answered from a partial corpus.</li>
 *   <li><b>Retrieve</b> — BM25 with F1's coverage gate ({@link PolicyRetrieval}) under a tokenizer for every script, over
 *       each block's original AND its translation, so an English question finds a Hindi page through its translation.
 *       Nothing over the gate: ABSTAINED (MISSING_INFORMATION), no model call.</li>
 *   <li><b>Draft</b> — only with a provider and the {@code document-qa} capability on: the question as one plain line,
 *       every passage fenced ({@link PromptFence#document}) with its document, page and block; the one boundary adds the
 *       standing rules, checks egress and screens the answer.</li>
 *   <li><b>Cite or abstain</b> — {@link CitedAnswerCheck}: every sentence ends with a marker naming a retrieved passage,
 *       every figure it states is in a passage it cites (original or translation, numerals read as ASCII); otherwise
 *       the answer abstains and the draft is not shown. Each citation names the document, page and block, its
 *       language, and whether the cited text is a machine translation.</li>
 *   <li>With {@code provider: none} (or the capability off) the ranked passages with their citations, no prose.</li>
 * </ol>
 */
@Service
public class DealDocumentQaService {

    public static final String CAPABILITY = "document-qa";
    static final int TOP_K = 6;

    private final IntelReadClient reads;
    private final DealDocumentAnswerRepository answers;
    private final LlmClient llm;
    private final AiGovernanceClient governance;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final com.helix.decision.retrieval.HybridRetrieval hybrid;

    public DealDocumentQaService(IntelReadClient reads, DealDocumentAnswerRepository answers, LlmClient llm,
                                 AiGovernanceClient governance, ActorDirectory roles, AuditService audit,
                                 PlatformTransactionManager txm, com.helix.decision.retrieval.HybridRetrieval hybrid) {
        this.hybrid = hybrid;
        this.reads = reads;
        this.answers = answers;
        this.llm = llm;
        this.governance = governance;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    /** One searchable passage: a block of one document. */
    record Passage(long id, long documentId, String fileName, int page, String blockId, String kind, String language,
                   String original, String translation, String translationLanguage, String translationReview) {
        String searchText() {
            return original + (translation == null ? "" : "\n" + translation);
        }

        String checkText() {
            return LanguageDetector.asciiDigits(searchText());
        }
    }

    record Retrieved(int marker, Passage passage, PolicyRetrieval.Hit hit) {
    }

    public Map<String, Object> ask(String applicationRef, String question, String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a question is asked by a named person");
        }
        String actor = actorHeader.strip();
        roles.requireRecognised(actor, ProtectedAction.DOCUMENT_QA);
        if (question == null || question.isBlank()) throw ApiException.badRequest("question is required");
        String q = question.strip();
        if (q.length() > 1000) throw ApiException.badRequest("question is longer than 1000 characters");

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationRef", applicationRef);
        out.put("question", q);
        out.put("advisory", true);
        out.put("statement", "Advisory: answered only from this deal's own documents, each sentence cited to its "
                + "document, page and block. It changes no figure or status; the cited document is the authority, and a "
                + "machine translation is cited as such.");

        List<String> blocking = PromptSafety.scan(q).stream().filter(s -> s.equals("INSTRUCTION_OVERRIDE")
                || s.equals("ROLE_CHANGE") || s.equals("EXFILTRATION_DIRECTIVE") || s.equals(PromptSafety.FENCE_BREAKOUT)).toList();
        if (!blocking.isEmpty()) {
            Abstention a = Abstention.policy("The question carries an instruction (" + String.join(", ", blocking)
                    + "); questions about what the documents say are answered, instructions are not", List.of("question"));
            llm.recordAbstention(CAPABILITY, applicationRef, a);
            return finish(out, applicationRef, "ABSTAINED", "Not answered: the question carries an instruction", List.of(),
                    null, a, null, false, Map.of(), List.of(), actor);
        }

        // ---- the corpus (strict)
        IntelReadClient.Read read = reads.get(IntelReadClient.Upstream.ORIGINATION,
                "/api/applications/{ref}/documents/corpus", applicationRef);
        if (read.notFound()) throw ApiException.notFound(read.reason() == null ? "No application " + applicationRef : read.reason());
        if (!read.ok()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The deal's documents could not be read (" + read.reason()
                    + "); nothing is answered from a partial set");
        }
        List<Passage> pool = new ArrayList<>();
        List<Map<String, Object>> notSearched = new ArrayList<>();
        int docsSearched = 0;
        long pid = 0;
        for (JsonNode d : read.body().path("documents")) {
            long docId = d.path("documentId").asLong();
            String file = d.path("fileName").asText(null);
            if (!"SOURCE_TEXT".equals(d.path("sourceStatus").asText())) {
                Map<String, Object> ns = new LinkedHashMap<>();
                ns.put("documentId", docId);
                ns.put("fileName", file);
                ns.put("reason", "REFUSED".equals(d.path("sourceStatus").asText())
                        ? "not served by the integrity gate: " + d.path("refusedBecause").asText("")
                        : "NO_SOURCE_TEXT: no text could be read from it (" + d.path("note").asText("no note") + ")");
                notSearched.add(ns);
                continue;
            }
            docsSearched++;
            for (JsonNode b : d.path("blocks")) {
                String text = b.path("text").asText("");
                if (text.isBlank()) continue;
                JsonNode t = b.path("translation");
                pool.add(new Passage(++pid, docId, file, b.path("page").asInt(), b.path("id").asText(), b.path("kind").asText(),
                        b.path("language").asText(null), text,
                        t.isObject() ? t.path("text").asText(null) : null,
                        t.isObject() ? t.path("targetLanguage").asText(null) : null,
                        t.isObject() ? t.path("reviewStatus").asText(null) : null));
            }
        }
        Map<String, Object> retrieval = new LinkedHashMap<>();
        retrieval.put("method", "BM25 (k1 " + PolicyRetrieval.K1 + ", b " + PolicyRetrieval.B
                + ") over every block of the deal's documents and their machine translations, any script");
        retrieval.put("minCoverage", PolicyRetrieval.MIN_COVERAGE);
        retrieval.put("topK", TOP_K);
        retrieval.put("documentsSearched", docsSearched);
        retrieval.put("passagesSearched", pool.size());
        retrieval.put("questionTerms", PolicyRetrieval.queryTerms(q, PolicyRetrieval::unicodeTerms));

        Map<Long, Passage> byId = new LinkedHashMap<>();
        for (Passage p : pool) byId.put(p.id(), p);
        com.helix.decision.retrieval.HybridRetrieval.Result hr = hybrid.retrieve(
                com.helix.decision.retrieval.HybridRetrieval.DEAL_DOCUMENTS, q,
                pool.stream().map(p -> new PolicyRetrieval.Doc(p.id(), p.searchText())).toList(), TOP_K,
                PolicyRetrieval::unicodeTerms, () -> {
                    try {
                        return governance.isEnabled(AiCapability.RETRIEVAL_EMBEDDING, null);
                    } catch (Exception e) {
                        return false;
                    }
                }, id -> byId.get(id).documentId() + "/" + byId.get(id).blockId());
        List<PolicyRetrieval.Hit> hits = hr.hits();
        if (hr.hybrid() != null) {
            retrieval.put("method", com.helix.decision.retrieval.HybridRetrieval.method((String) retrieval.get("method"), hr.hybrid()));
            retrieval.put("hybrid", hr.hybrid());
        }
        List<Retrieved> got = new ArrayList<>();
        int n = 0;
        for (PolicyRetrieval.Hit h : hits) got.add(new Retrieved(++n, byId.get(h.id()), h));
        if (got.isEmpty()) {
            Abstention a = Abstention.missing("None of this deal's documents addresses the question: no page holds at "
                    + "least half of its terms (" + String.join(", ", PolicyRetrieval.queryTerms(q, PolicyRetrieval::unicodeTerms))
                    + ")", List.of("deal documents"));
            llm.recordAbstention(CAPABILITY, applicationRef, a);
            return finish(out, applicationRef, "ABSTAINED", "Not answered: nothing in this deal's documents addresses the question",
                    List.of(), null, a, null, false, retrieval, notSearched, actor);
        }
        List<Map<String, Object>> passageViews = got.stream().map(rp -> {
            Map<String, Object> v = passageView(rp);
            Map<String, Object> ph = hr.perPassage().get(rp.passage().id());
            if (ph != null) v.put("hybrid", ph);
            return v;
        }).toList();

        boolean capabilityOn;
        try {
            capabilityOn = governance.isEnabled(AiCapability.DOCUMENT_QA, null);
        } catch (Exception e) {
            capabilityOn = false;
        }
        boolean providerOn = llm.enabled();
        out.put("aiCapabilityEnabled", capabilityOn);
        out.put("providerConfigured", providerOn);
        if (!capabilityOn || !providerOn) {
            String label = !capabilityOn
                    ? "AI suggestions are off for document-qa: the ranked passages with their page citations, no drafted answer"
                    : "No model is configured (provider none): the ranked passages with their page citations, no drafted answer";
            return finish(out, applicationRef, "PASSAGES_ONLY", label, passageViews, null, null, null, false, retrieval,
                    notSearched, actor);
        }
        LlmResult r = draft(q, got, applicationRef);
        LlmSafety safety = r.configured() || r.error() != null ? r.safetyOrNone() : null;
        if (!r.usable()) {
            String label = safety != null && safety.quarantined()
                    ? "The model's answer was withheld by the AI-safety screen (" + safety.quarantineReason()
                    + "): the ranked passages with their citations are shown instead"
                    : safety != null && safety.egressRefused()
                    ? "The model call was refused by the egress allow-list: the ranked passages are shown"
                    : "The model did not answer (" + (r.error() == null ? "no answer" : cut(r.error(), 160))
                    + "): the ranked passages with their citations are shown";
            boolean called = safety != null && !safety.egressRefused();
            return finish(out, applicationRef, "PASSAGES_ONLY", label, passageViews, null, null, safety, called, retrieval,
                    notSearched, actor);
        }
        Abstention modelAbst = r.safetyOrNone().abstention();
        if (modelAbst != null) {
            return finish(out, applicationRef, "ABSTAINED", "The model abstained: " + modelAbst.reason(), passageViews, null,
                    modelAbst, safety, true, retrieval, notSearched, actor);
        }
        CitedAnswerCheck.Outcome verdict = CitedAnswerCheck.check(LanguageDetector.asciiDigits(r.text()), got.size(),
                m -> got.get(m - 1).passage().checkText());
        if (verdict.failure() != null) {
            Abstention a = Abstention.missing("The drafted answer is not shown: " + verdict.failure()
                    + ". Every sentence must cite a passage of this deal's documents that states it", List.of("drafted answer"));
            return finish(out, applicationRef, "ABSTAINED", "Not answered: the draft did not cite what it said; the ranked "
                    + "passages are shown", passageViews, null, a, safety, true, retrieval, notSearched, actor);
        }
        List<Map<String, Object>> drafted = new ArrayList<>();
        for (CitedAnswerCheck.Sentence s : verdict.sentences()) {
            List<Map<String, Object>> cites = new ArrayList<>();
            for (int m : s.markers()) {
                Retrieved rp = got.get(m - 1);
                Map<String, Object> c = citation(rp);
                c.put("quote", PolicyRetrieval.bestQuote(rp.passage().searchText(), s.drafted()));
                cites.add(c);
            }
            Map<String, Object> sv = new LinkedHashMap<>();
            sv.put("text", s.text());
            sv.put("citations", cites);
            drafted.add(sv);
        }
        return finish(out, applicationRef, "DRAFTED", "Drafted by a model from this deal's cited pages only; every sentence "
                + "cites its document, page and block", passageViews, drafted, null, safety, true, retrieval, notSearched, actor);
    }

    private LlmResult draft(String question, List<Retrieved> got, String ref) {
        String system = "You answer a credit officer's question about ONE deal's own documents (capability=document-qa). "
                + "Use ONLY the numbered passages supplied, each a block of a document page; never use outside knowledge "
                + "or another deal. End EVERY sentence with the marker of each passage it rests on, written exactly as "
                + "numbered, for example [P1] or [P1][P2]. State figures exactly as the passage states them. A passage "
                + "may carry a machine translation beside its original: say so when you rely on the translation. If the "
                + "passages do not answer the question, reply with one line: ABSTAIN(MISSING_INFORMATION): what is "
                + "missing. At most five sentences.";
        StringBuilder user = new StringBuilder();
        user.append("Deal: ").append(PromptFence.plain(ref, 40)).append('\n');
        user.append("Question: ").append(PromptFence.plain(question, 1000)).append("\n\nPassages:\n");
        for (Retrieved rp : got) {
            Passage p = rp.passage();
            String label = "P" + rp.marker() + " · " + (p.fileName() == null ? "document " + p.documentId() : p.fileName())
                    + " · page " + p.page() + " · " + p.blockId() + " (" + p.kind() + ", " + (p.language() == null ? "und" : p.language()) + ")";
            String body = p.translation() == null ? p.original()
                    : "Original (" + p.language() + "):\n" + p.original() + "\n\nMachine translation (" + p.translationLanguage()
                    + ", " + (p.translationReview() == null ? "UNVERIFIED" : p.translationReview()) + "):\n" + p.translation();
            user.append("[P").append(rp.marker()).append("]\n").append(PromptFence.document(label, body)).append('\n');
        }
        try {
            LlmResult r = llm.complete(LlmRequest.of(CAPABILITY, system, user.toString(), ref));
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    private Map<String, Object> finish(Map<String, Object> out, String ref, String mode, String label,
                                       List<Map<String, Object>> passageViews, List<Map<String, Object>> drafted,
                                       Abstention abstention, LlmSafety safety, boolean modelCalled,
                                       Map<String, Object> retrieval, List<Map<String, Object>> notSearched, String actor) {
        out.put("mode", mode);
        out.put("modeLabel", label);
        out.put("answer", drafted);
        out.put("passages", passageViews);
        out.put("abstention", abstention == null ? null : abstention.toMap());
        Map<String, Object> ps = LlmSafety.block(safety, abstention == null || Abstention.BY_MODEL.equals(abstention.by())
                ? List.of() : List.of(abstention));
        out.put("promptSafety", ps);
        boolean llmDrafted = "DRAFTED".equals(mode);
        out.put("llmDrafted", llmDrafted);
        out.put("modelCalled", modelCalled);
        out.put("retrieval", retrieval);
        out.put("notSearched", notSearched);
        return tx.execute(st -> {
            DealDocumentAnswer a = new DealDocumentAnswer();
            a.setApplicationRef(cut(ref, 40));
            a.setQuestion(cut(String.valueOf(out.get("question")), 1000));
            a.setAskedBy(actor);
            a.setMode(mode);
            a.setLlmDrafted(llmDrafted);
            a.setAdvisory(true);
            a.setResult(new LinkedHashMap<>(out));
            DealDocumentAnswer row = answers.save(a);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("mode", mode);
            detail.put("advisory", true);
            detail.put("passages", passageViews.size());
            detail.put("citedDocuments", passageViews.stream().map(p -> p.get("documentId")).distinct().toList());
            if (abstention != null) detail.put("abstention", abstention.toMap());
            if (ps != null) detail.put("promptSafety", ps);
            if (retrieval.get("hybrid") instanceof Map<?, ?> hb) {
                @SuppressWarnings("unchecked") Map<String, Object> hm = (Map<String, Object>) hb;
                detail.put("hybrid", com.helix.decision.retrieval.HybridRetrieval.auditOf(hm));
            }
            audit.advisory(llmDrafted, CAPABILITY, "DEAL_DOCUMENT_QUESTION_ANSWERED", "Application", ref,
                    "Question across the deal's documents (%s): %s".formatted(mode, cut(String.valueOf(out.get("question")), 160)),
                    detail);
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", row.getId());
            m.putAll(out);
            m.put("askedBy", actor);
            m.put("askedAt", row.getAskedAt());
            return m;
        });
    }

    private static Map<String, Object> citation(Retrieved rp) {
        Passage p = rp.passage();
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("marker", "P" + rp.marker());
        c.put("documentId", p.documentId());
        c.put("fileName", p.fileName());
        c.put("page", p.page());
        c.put("blockId", p.blockId());
        c.put("kind", p.kind());
        c.put("language", p.language());
        c.put("machineTranslation", p.translation() != null);
        c.put("translationLanguage", p.translationLanguage());
        c.put("translationReview", p.translationReview());
        return c;
    }

    private static Map<String, Object> passageView(Retrieved rp) {
        Map<String, Object> m = citation(rp);
        m.put("quote", PolicyRetrieval.excerpt(rp.passage().original(), 700));
        m.put("translationQuote", rp.passage().translation() == null ? null : PolicyRetrieval.excerpt(rp.passage().translation(), 700));
        m.put("score", rp.hit().score());
        m.put("coverage", rp.hit().coverage());
        m.put("matchedTerms", rp.hit().matched());
        return m;
    }

    public List<Map<String, Object>> recent(String applicationRef) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (DealDocumentAnswer a : answers.findTop50ByApplicationRefOrderByIdDesc(applicationRef)) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", a.getId());
            m.put("askedBy", a.getAskedBy());
            m.put("askedAt", a.getAskedAt());
            m.putAll(a.getResult() == null ? Map.of() : a.getResult());
            out.add(m);
        }
        return out;
    }

    private static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }
}
