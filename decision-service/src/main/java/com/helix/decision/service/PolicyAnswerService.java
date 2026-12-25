package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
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
import com.helix.decision.entity.PolicyAnswer;
import com.helix.decision.entity.PolicyDocument;
import com.helix.decision.entity.PolicyPassage;
import com.helix.decision.repo.PolicyAnswerRepository;
import com.helix.decision.repo.PolicyDocumentRepository;
import com.helix.decision.repo.PolicyPassageRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;

/**
 * Questions answered from the policy library, with citations (F1). ADVISORY: an answer changes no rule pack, figure,
 * status or permission, and is stamped through {@code audit.advisory} (AI when a model drafted it, SYSTEM when the
 * deterministic retrieval alone answered).
 *
 * <ol>
 *   <li><b>Retrieve</b> — BM25 over the passages of documents PUBLISHED through maker-checker and IN FORCE on the
 *       as-of date, behind a coverage gate ({@link PolicyRetrieval}). Nothing over the gate: the answer ABSTAINS
 *       (MISSING_INFORMATION) with no model call.</li>
 *   <li><b>Draft</b> — only when a provider is configured and the {@code policy-answer} capability is on: the model
 *       sees the question (one plain line) and the numbered passages, each fenced as a document
 *       ({@link PromptFence#document}); the one boundary adds the standing rules, checks egress and screens the
 *       answer. An answer the screen withholds (a passage's planted instruction echoed, an override) is never shown:
 *       the passages are.</li>
 *   <li><b>Enforce citations</b> — every sentence of the draft must end with a marker naming a retrieved passage,
 *       and every figure it states must appear in a passage it cites; otherwise the answer ABSTAINS and the draft is
 *       not shown. The model's own {@code ABSTAIN(…)} is recorded as its abstention.</li>
 *   <li>With {@code provider: none} (or the capability off) the answer is the ranked passages with their citations
 *       and NO drafted prose, labelled so.</li>
 * </ol>
 */
@Service
public class PolicyAnswerService {

    public static final String CAPABILITY = "policy-answer";

    private final PolicyDocumentRepository docs;
    private final PolicyPassageRepository passages;
    private final PolicyAnswerRepository answers;
    private final LlmClient llm;
    private final AiGovernanceClient governance;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final com.helix.decision.retrieval.HybridRetrieval hybrid;

    public PolicyAnswerService(PolicyDocumentRepository docs, PolicyPassageRepository passages,
                               PolicyAnswerRepository answers, LlmClient llm, AiGovernanceClient governance,
                               ActorDirectory roles, AuditService audit, PlatformTransactionManager txm,
                               com.helix.decision.retrieval.HybridRetrieval hybrid) {
        this.hybrid = hybrid;
        this.docs = docs;
        this.passages = passages;
        this.answers = answers;
        this.llm = llm;
        this.governance = governance;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    /** One retrieved passage with the document it belongs to. */
    private record Retrieved(int marker, PolicyPassage passage, PolicyDocument doc, PolicyRetrieval.Hit hit) {
    }

    public Map<String, Object> ask(String question, String asOfText, String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a question is asked by a named person");
        }
        String actor = actorHeader.strip();
        roles.requireRecognised(actor, ProtectedAction.POLICY_LIBRARY_ASK);
        if (question == null || question.isBlank()) throw ApiException.badRequest("question is required");
        String q = question.strip();
        if (q.length() > 1000) throw ApiException.badRequest("question is longer than 1000 characters");
        LocalDate asOf = PolicyLibraryService.date(asOfText, "asOf");
        if (asOf == null) asOf = PolicyLibraryService.today();

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("question", q);
        out.put("asOf", asOf.toString());
        out.put("advisory", true);
        out.put("statement", "Advisory: answered only from published, in-force library documents. It changes no rule "
                + "pack, figure, status or permission; the cited document is the authority.");

        // C1 / C3 POLICY_BLOCK: a question that carries an override / role-change / exfiltration directive or a fence
        // tag is not put to the retrieval or a model at all.
        List<String> qSignals = PromptSafety.scan(q);
        List<String> blocking = qSignals.stream().filter(s -> s.equals("INSTRUCTION_OVERRIDE") || s.equals("ROLE_CHANGE")
                || s.equals("EXFILTRATION_DIRECTIVE") || s.equals(PromptSafety.FENCE_BREAKOUT)).toList();
        if (!blocking.isEmpty()) {
            Abstention a = Abstention.policy("The question carries an instruction (" + String.join(", ", blocking)
                    + "); the library answers questions about what its documents say and takes no instruction",
                    List.of("question"));
            return finish(out, "ABSTAINED", "Not answered: the question carries an instruction", List.of(), null,
                    a, null, false, retrievalInfo(0, 0), actor, asOf);
        }

        // ---- retrieve (published, in force on asOf)
        LocalDate on = asOf;
        List<PolicyDocument> inForce = docs.findByStatusInOrderByLibraryKeyAscVersionNoDesc(
                        List.of(PolicyDocument.PUBLISHED, PolicyDocument.SUPERSEDED)).stream()
                .filter(d -> PolicyLibraryService.inForce(d, on)).toList();
        Map<Long, PolicyDocument> byId = inForce.stream().collect(Collectors.toMap(PolicyDocument::getId, Function.identity()));
        List<PolicyPassage> pool = byId.isEmpty() ? List.of() : passages.findByDocumentIdIn(byId.keySet());
        Map<Long, PolicyPassage> passageById = pool.stream().collect(Collectors.toMap(PolicyPassage::getId, Function.identity()));
        com.helix.decision.retrieval.HybridRetrieval.Result hr = hybrid.retrieve(
                com.helix.decision.retrieval.HybridRetrieval.POLICY_LIBRARY, q,
                pool.stream().map(p -> new PolicyRetrieval.Doc(p.getId(), (p.getSection() == null ? "" : p.getSection() + " ") + p.getText())).toList(),
                PolicyRetrieval.TOP_K, PolicyRetrieval::terms, () -> {
                    try {
                        return governance.isEnabled(AiCapability.RETRIEVAL_EMBEDDING, null);
                    } catch (Exception e) {
                        return false;
                    }
                }, id -> id);
        List<PolicyRetrieval.Hit> hits = hr.hits();
        List<Retrieved> got = new ArrayList<>();
        int n = 0;
        for (PolicyRetrieval.Hit h : hits) {
            PolicyPassage p = passageById.get(h.id());
            got.add(new Retrieved(++n, p, byId.get(p.getDocumentId()), h));
        }
        Map<String, Object> retrieval = retrievalInfo(inForce.size(), pool.size());
        retrieval.put("questionTerms", PolicyRetrieval.queryTerms(q));
        if (hr.hybrid() != null) {
            retrieval.put("method", com.helix.decision.retrieval.HybridRetrieval.method((String) retrieval.get("method"), hr.hybrid()));
            retrieval.put("hybrid", hr.hybrid());
        }
        if (got.isEmpty()) {
            Abstention a = Abstention.missing("No published, in-force document in the library answers this: no passage "
                    + "holds at least half of the question's terms (" + String.join(", ", PolicyRetrieval.queryTerms(q))
                    + ") as of " + asOf, List.of("policy library"));
            return finish(out, "ABSTAINED", "Not answered: nothing in force in the library addresses this question",
                    List.of(), null, a, null, false, retrieval, actor, asOf);
        }
        List<Map<String, Object>> passageViews = got.stream().map(rp -> {
            Map<String, Object> v = passageView(rp);
            Map<String, Object> ph = hr.perPassage().get(rp.passage().getId());
            if (ph != null) v.put("hybrid", ph);
            return v;
        }).toList();

        // ---- draft (only with a provider and the capability on)
        boolean capabilityOn;
        try {
            capabilityOn = governance.isEnabled(AiCapability.POLICY_ANSWER, null);
        } catch (Exception e) {
            capabilityOn = false;
        }
        boolean providerOn = llm.enabled();
        out.put("aiCapabilityEnabled", capabilityOn);
        out.put("providerConfigured", providerOn);
        if (!capabilityOn || !providerOn) {
            String label = !capabilityOn
                    ? "AI suggestions are off for policy-answer: the ranked passages with their citations, no drafted answer"
                    : "No model is configured (provider none): the ranked passages with their citations, no drafted answer";
            return finish(out, "PASSAGES_ONLY", label, passageViews, null, null, null, false, retrieval, actor, asOf);
        }
        LlmResult r = draft(q, got);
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
            return finish(out, "PASSAGES_ONLY", label, passageViews, null, null, safety, called, retrieval, actor, asOf);
        }
        Abstention modelAbst = r.safetyOrNone().abstention();
        if (modelAbst != null) {
            return finish(out, "ABSTAINED", "The model abstained: " + modelAbst.reason(), passageViews, null, modelAbst,
                    safety, true, retrieval, actor, asOf);
        }

        // ---- enforce: every sentence cites a retrieved passage, every figure is in a passage it cites
        CitedAnswerCheck.Outcome verdict = CitedAnswerCheck.check(r.text(), got.size(),
                m -> got.get(m - 1).passage().getText());
        String failure = verdict.failure();
        List<Map<String, Object>> drafted = new ArrayList<>();
        for (CitedAnswerCheck.Sentence s : verdict.sentences()) {
            List<Map<String, Object>> cites = new ArrayList<>();
            for (int m : s.markers()) {
                Retrieved rp = got.get(m - 1);
                Map<String, Object> c = citation(rp);
                c.put("quote", PolicyRetrieval.bestQuote(rp.passage().getText(), s.drafted()));
                cites.add(c);
            }
            Map<String, Object> sv = new LinkedHashMap<>();
            sv.put("text", s.text());
            sv.put("citations", cites);
            drafted.add(sv);
        }
        if (failure != null) {
            Abstention a = Abstention.missing("The drafted answer is not shown: " + failure
                    + ". Every sentence must cite a retrieved passage that states it", List.of("drafted answer"));
            return finish(out, "ABSTAINED", "Not answered: the draft did not cite what it said; the ranked passages are shown",
                    passageViews, null, a, safety, true, retrieval, actor, asOf);
        }
        return finish(out, "DRAFTED", "Drafted by a model from the cited passages only; every sentence cites its passage",
                passageViews, drafted, null, safety, true, retrieval, actor, asOf);
    }

    private LlmResult draft(String question, List<Retrieved> got) {
        String system = "You answer a credit officer's question about the bank's credit policies and regulatory "
                + "circulars (capability=policy-answer). Use ONLY the numbered passages supplied; never use outside "
                + "knowledge. End EVERY sentence with the marker of each passage it rests on, written exactly as "
                + "numbered, for example [P1] or [P1][P2]. State figures exactly as the passage states them. Do not "
                + "give advice beyond what the passages say. If the passages do not answer the question, reply with "
                + "one line: ABSTAIN(MISSING_INFORMATION): what is missing. At most five sentences.";
        StringBuilder user = new StringBuilder();
        user.append("Question: ").append(PromptFence.plain(question, 1000)).append("\n\nPassages:\n");
        for (Retrieved rp : got) {
            PolicyDocument d = rp.doc();
            String label = "P" + rp.marker() + " · " + (d.getDocumentNumber() == null ? d.getLibraryKey() : d.getDocumentNumber())
                    + " v" + d.getVersionNo() + " · page " + rp.passage().getPage()
                    + (rp.passage().getSection() == null ? "" : " · " + rp.passage().getSection());
            user.append("[P").append(rp.marker()).append("]\n")
                    .append(PromptFence.document(label, rp.passage().getText())).append("\n");
        }
        try {
            LlmResult r = llm.complete(LlmRequest.of(CAPABILITY, system, user.toString(), "policy-library"));
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    private Map<String, Object> finish(Map<String, Object> out, String mode, String label, List<Map<String, Object>> passageViews,
                                       List<Map<String, Object>> drafted, Abstention abstention, LlmSafety safety,
                                       boolean modelCalled, Map<String, Object> retrieval, String actor, LocalDate asOf) {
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
        Map<String, Object> saved = tx.execute(st -> {
            PolicyAnswer a = new PolicyAnswer();
            a.setQuestion(cut(String.valueOf(out.get("question")), 1000));
            a.setAskedBy(actor);
            a.setAsOf(asOf);
            a.setMode(mode);
            a.setLlmDrafted(llmDrafted);
            a.setAdvisory(true);
            a.setResult(new LinkedHashMap<>(out));
            PolicyAnswer row = answers.save(a);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("mode", mode);
            detail.put("advisory", true);
            detail.put("asOf", asOf.toString());
            detail.put("passages", passageViews.size());
            detail.put("citedDocuments", passageViews.stream().map(p -> p.get("libraryKey") + " v" + p.get("versionNo"))
                    .distinct().toList());
            if (abstention != null) detail.put("abstention", abstention.toMap());
            if (ps != null) detail.put("promptSafety", ps);
            if (retrieval.get("hybrid") instanceof Map<?, ?> hb) {
                @SuppressWarnings("unchecked") Map<String, Object> hm = (Map<String, Object>) hb;
                detail.put("hybrid", com.helix.decision.retrieval.HybridRetrieval.auditOf(hm));
            }
            // ATTRIBUTION: AI only when a model's draft is what is shown (DRAFTED); a withheld / abstained / no-model
            // answer is the deterministic retrieval's, so the trail says SYSTEM rather than claiming a model wrote it.
            audit.advisory(llmDrafted, CAPABILITY, "POLICY_QUESTION_ANSWERED", "PolicyLibrary", "answer-" + row.getId(),
                    "Policy question answered (%s): %s".formatted(mode, cut(String.valueOf(out.get("question")), 160)), detail);
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", row.getId());
            m.putAll(out);
            m.put("askedBy", actor);
            m.put("askedAt", row.getAskedAt());
            return m;
        });
        return saved;
    }

    private static Map<String, Object> retrievalInfo(int docsInForce, int passagesSearched) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("method", "BM25 (k1 " + PolicyRetrieval.K1 + ", b " + PolicyRetrieval.B + ") over published, in-force passages");
        m.put("minCoverage", PolicyRetrieval.MIN_COVERAGE);
        m.put("topK", PolicyRetrieval.TOP_K);
        m.put("documentsInForce", docsInForce);
        m.put("passagesSearched", passagesSearched);
        return m;
    }

    private static Map<String, Object> citation(Retrieved rp) {
        PolicyDocument d = rp.doc();
        PolicyPassage p = rp.passage();
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("marker", "P" + rp.marker());
        c.put("passageId", p.getId());
        c.put("documentId", d.getId());
        c.put("libraryKey", d.getLibraryKey());
        c.put("versionNo", d.getVersionNo());
        c.put("title", d.getTitle());
        c.put("documentNumber", d.getDocumentNumber());
        c.put("issuer", d.getIssuer());
        c.put("docType", d.getDocType());
        c.put("status", d.getStatus());
        c.put("effectiveFrom", String.valueOf(d.getEffectiveFrom()));
        c.put("page", p.getPage());
        c.put("section", p.getSection());
        return c;
    }

    private static Map<String, Object> passageView(Retrieved rp) {
        Map<String, Object> m = citation(rp);
        m.put("quote", PolicyRetrieval.excerpt(rp.passage().getText(), 700));
        m.put("score", rp.hit().score());
        m.put("coverage", rp.hit().coverage());
        m.put("matchedTerms", rp.hit().matched());
        m.put("injectionSuspected", rp.passage().isInjectionSuspected());
        m.put("safetySignals", rp.passage().getSafetySignals());
        return m;
    }

    public List<Map<String, Object>> recent(String actor) {
        List<PolicyAnswer> rows = actor == null || actor.isBlank() ? answers.findTop50ByOrderByIdDesc()
                : answers.findTop50ByAskedByOrderByIdDesc(actor.strip());
        List<Map<String, Object>> out = new ArrayList<>();
        for (PolicyAnswer a : rows) {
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
