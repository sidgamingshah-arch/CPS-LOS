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
import com.helix.common.web.ApiException;
import com.helix.decision.entity.DecisionMemoryAnswer;
import com.helix.decision.entity.DecisionMemoryEntry;
import com.helix.decision.entity.DecisionMemoryPassage;
import com.helix.decision.repo.DecisionMemoryAnswerRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Natural-language questions over the decision memory, and the advisory narrative over its analytics (F2). The same
 * machinery as the policy library (F1): deterministic BM25 retrieval behind a coverage gate ({@link PolicyRetrieval}),
 * the passages fenced as documents ({@link PromptFence#document}) for the one model boundary, and the citation rule
 * ({@link CitedAnswerCheck}) — every sentence cites a retrieved passage that states its figures, else the answer
 * ABSTAINS and the draft is not shown. Retrieval runs ONLY over the entries the reader's scope may read. Nothing in
 * scope answers = ABSTAINED with no model call; {@code provider: none} or the capability off = the ranked passages
 * with their citations and no prose. ADVISORY: stamped {@code audit.advisory}; nothing changes a decision, a figure
 * or a status.
 */
@Service
public class DecisionMemoryAnswerService {

    public static final String CAPABILITY = "decision-memory-answer";
    static final int TOP_K = 6;

    private final DecisionMemoryService memory;
    private final DecisionMemoryAnswerRepository answers;
    private final LlmClient llm;
    private final AiGovernanceClient governance;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final com.helix.decision.retrieval.HybridRetrieval hybrid;

    public DecisionMemoryAnswerService(DecisionMemoryService memory, DecisionMemoryAnswerRepository answers, LlmClient llm,
                                       AiGovernanceClient governance, AuditService audit, PlatformTransactionManager txm,
                                       com.helix.decision.retrieval.HybridRetrieval hybrid) {
        this.hybrid = hybrid;
        this.memory = memory;
        this.answers = answers;
        this.llm = llm;
        this.governance = governance;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    /** A retrieved passage, numbered as the model sees it. */
    private record Cited(int marker, String label, String text, Map<String, Object> citation) {
    }

    // ------------------------------------------------------------------ ask

    public Map<String, Object> ask(String question, DecisionMemoryService.Filters filters, String actorHeader) {
        if (question == null || question.isBlank()) throw ApiException.badRequest("question is required");
        String q = question.strip();
        if (q.length() > 1000) throw ApiException.badRequest("question is longer than 1000 characters");
        DecisionMemoryService.Filters f = filters == null ? DecisionMemoryService.Filters.none() : filters;
        DecisionMemoryService.Pool pool = memory.pool(f, actorHeader);
        String actor = pool.scope().actor();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("question", q);
        out.put("filters", f.view());
        out.put("scope", pool.scope().view());
        out.put("advisory", true);
        out.put("statement", "Advisory: answered only from the decisions, proposal versions, conditions, deviations, "
                + "covenants and memo narratives your scope may read. It changes no decision, figure or status; the cited "
                + "decision and proposal version are the record.");

        List<String> blocking = PromptSafety.scan(q).stream().filter(s -> s.equals("INSTRUCTION_OVERRIDE")
                || s.equals("ROLE_CHANGE") || s.equals("EXFILTRATION_DIRECTIVE") || s.equals(PromptSafety.FENCE_BREAKOUT)).toList();
        if (!blocking.isEmpty()) {
            Abstention a = Abstention.policy("The question carries an instruction (" + String.join(", ", blocking)
                    + "); the decision memory answers questions about what past decisions recorded and takes no instruction",
                    List.of("question"));
            return finish(out, "QUESTION", "ABSTAINED", "Not answered: the question carries an instruction", List.of(), null,
                    a, null, false, retrievalInfo(pool.rows().size(), 0), actor, pool.scope().level());
        }

        // ---- retrieve: passage-level BM25 over the scoped pool
        Map<Long, List<DecisionMemoryPassage>> ps = memory.passagesOf(pool.rows());
        Map<Long, DecisionMemoryEntry> entryById = new HashMap<>();
        for (DecisionMemoryEntry e : pool.rows()) entryById.put(e.getId(), e);
        Map<Long, DecisionMemoryPassage> passageById = new HashMap<>();
        List<PolicyRetrieval.Doc> docs = new ArrayList<>();
        for (List<DecisionMemoryPassage> l : ps.values()) {
            for (DecisionMemoryPassage p : l) {
                passageById.put(p.getId(), p);
                DecisionMemoryEntry e = entryById.get(p.getEntryId());
                docs.add(new PolicyRetrieval.Doc(p.getId(), header(e) + " " + p.getLabel() + " " + p.getText()));
            }
        }
        com.helix.decision.retrieval.HybridRetrieval.Result hr = hybrid.retrieve(
                com.helix.decision.retrieval.HybridRetrieval.DECISION_MEMORY, q, docs, TOP_K, PolicyRetrieval::terms, () -> {
                    try {
                        return governance.isEnabled(AiCapability.DECISION_MEMORY_ANSWER, null);
                    } catch (Exception e) {
                        return false;
                    }
                }, id -> id);
        List<PolicyRetrieval.Hit> hits = hr.hits();
        List<Cited> got = new ArrayList<>();
        int n = 0;
        for (PolicyRetrieval.Hit h : hits) {
            DecisionMemoryPassage p = passageById.get(h.id());
            DecisionMemoryEntry e = entryById.get(p.getEntryId());
            Map<String, Object> c = DecisionMemoryService.passageView(e, p, null);
            c.put("marker", "P" + (n + 1));
            c.put("score", h.score());
            c.put("coverage", h.coverage());
            c.put("matchedTerms", h.matched());
            c.put("outcome", e.getOutcome());
            c.put("decidedAt", e.getDecidedAt() == null ? null : e.getDecidedAt().toString());
            Map<String, Object> ph = hr.perPassage().get(p.getId());
            if (ph != null) c.put("hybrid", ph);
            got.add(new Cited(++n, citeLabel(e, p), p.getText(), c));
        }
        Map<String, Object> retrieval = retrievalInfo(pool.rows().size(), docs.size());
        retrieval.put("questionTerms", PolicyRetrieval.queryTerms(q));
        if (hr.hybrid() != null) {
            retrieval.put("method", com.helix.decision.retrieval.HybridRetrieval.method((String) retrieval.get("method"), hr.hybrid()));
            retrieval.put("hybrid", hr.hybrid());
        }
        if (got.isEmpty()) {
            Abstention a = Abstention.missing("Nothing in the decision memory within your scope answers this: no passage "
                    + "holds at least half of the question's terms (" + String.join(", ", PolicyRetrieval.queryTerms(q)) + ")",
                    List.of("decision memory"));
            return finish(out, "QUESTION", "ABSTAINED", "Not answered: no recorded decision in your scope addresses this "
                    + "question", List.of(), null, a, null, false, retrieval, actor, pool.scope().level());
        }
        return draftAndCheck(out, "QUESTION", q, got, retrieval, actor, pool.scope().level(),
                "You answer a credit officer's question about the bank's PAST credit decisions (capability="
                        + CAPABILITY + "). Use ONLY the numbered passages supplied — each quotes a decision, a credit "
                        + "proposal version, a condition, a deviation, a covenant or a memo narrative of record. Never use "
                        + "outside knowledge and never recommend a decision on a live case. End EVERY sentence with the "
                        + "marker of each passage it rests on, written exactly as numbered, for example [P1] or [P1][P2]. "
                        + "State figures exactly as the passage states them. If the passages do not answer the question, "
                        + "reply with one line: ABSTAIN(MISSING_INFORMATION): what is missing. At most five sentences.",
                "Question: " + PromptFence.plain(q, 1000));
    }

    private static String header(DecisionMemoryEntry e) {
        if (e == null) return "";
        return String.join(" ", nn(e.getCounterpartyName()), nn(e.getApplicationReference()), nn(e.getSector()),
                nn(e.getSegment()), nn(e.getOutcome()), nn(e.getAuthority()), nn(e.getRequestType())).replace('_', ' ');
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }

    private static String citeLabel(DecisionMemoryEntry e, DecisionMemoryPassage p) {
        return (e.getApplicationReference() != null ? e.getApplicationReference() : e.getCounterpartyRef())
                + " · " + p.getLabel();
    }

    // ------------------------------------------------------------------ analytics narrative

    public Map<String, Object> analyticsNarrative(LocalDate from, LocalDate to, String period, String segment,
                                                  String authority, String actorHeader) {
        Map<String, Object> a = memory.analytics(from, to, period, segment, authority, actorHeader);
        @SuppressWarnings("unchecked") Map<String, Object> scope = (Map<String, Object>) a.get("scope");
        String actor = String.valueOf(scope.get("actor"));
        List<Cited> facts = new ArrayList<>();
        int n = 0;
        facts.add(fact(++n, "Decisions in scope", "Decisions in scope: " + a.get("decisions") + "; outcomes "
                + pairs(a.get("outcomes")) + ".", "outcomes"));
        @SuppressWarnings("unchecked") Map<String, Object> p2d = (Map<String, Object>) a.get("proposalToDecision");
        facts.add(fact(++n, "Proposal to decision", "Decisions with a credit proposal of record: " + p2d.get("withProposalOfRecord")
                + " of " + p2d.get("decisions") + "; sanctioned " + p2d.get("sanctioned")
                + (p2d.get("sanctionedSharePct") == null ? "" : " (" + p2d.get("sanctionedSharePct") + " percent)") + ".",
                "proposalToDecision"));
        @SuppressWarnings("unchecked") Map<String, Object> tat = (Map<String, Object>) a.get("turnaround");
        @SuppressWarnings("unchecked") Map<String, Object> r2d = (Map<String, Object>) tat.get("routeToDecisionHours");
        facts.add(fact(++n, "Turnaround", "Route to decision: median " + r2d.get("medianHours") + " hours, 90th percentile "
                + r2d.get("p90Hours") + " hours, over " + r2d.get("count") + " decisions.", "turnaround"));
        for (Object o : (List<?>) a.get("recurringConditions")) {
            if (n >= 10) break;
            Map<?, ?> m = (Map<?, ?>) o;
            facts.add(fact(++n, "Recurring condition", "Condition recorded on " + m.get("decisions") + " decisions ("
                    + pairs(m.get("byAuthority")) + "): " + m.get("text"), "recurringConditions"));
        }
        for (Object o : (List<?>) a.get("recurringDeviations")) {
            if (n >= 14) break;
            Map<?, ?> m = (Map<?, ?>) o;
            facts.add(fact(++n, "Recurring deviation", "Deviation recorded on " + m.get("decisions") + " decisions ("
                    + pairs(m.get("byAuthority")) + "): " + m.get("text"), "recurringDeviations"));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("question", "Analytics narrative");
        out.put("analytics", a);
        out.put("scope", scope);
        out.put("advisory", true);
        out.put("statement", "Advisory: drafted only from the deterministic counts shown, each sentence citing the count "
                + "it rests on. The counts are the record; nothing here changes a decision, figure or status.");
        Map<String, Object> retrieval = new LinkedHashMap<>();
        retrieval.put("method", "The deterministic analytics counts, numbered as facts");
        retrieval.put("facts", facts.size());
        if (((Number) a.get("decisions")).intValue() == 0) {
            Abstention ab = Abstention.missing("No decision in your scope falls in the window: there is nothing to narrate",
                    List.of("decisions"));
            return finish(out, "ANALYTICS_NARRATIVE", "ABSTAINED", "Not drafted: no decision in scope", facts.stream()
                    .map(Cited::citation).toList(), null, ab, null, false, retrieval, actor, String.valueOf(scope.get("level")));
        }
        return draftAndCheck(out, "ANALYTICS_NARRATIVE", "Analytics narrative", facts, retrieval, actor,
                String.valueOf(scope.get("level")),
                "You write a short, neutral narrative over the bank's credit-decision analytics (capability=" + CAPABILITY
                        + "). Use ONLY the numbered facts supplied; they are deterministic counts. Do not infer causes, do "
                        + "not recommend anything. End EVERY sentence with the marker of each fact it rests on, for example "
                        + "[P1] or [P2][P3]. State every figure exactly as the fact states it. If the facts say nothing "
                        + "worth narrating, reply: ABSTAIN(MISSING_INFORMATION): why. At most five sentences.",
                "Narrate these decision analytics.");
    }

    private static Cited fact(int n, String label, String text, String section) {
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("marker", "P" + n);
        c.put("label", label);
        c.put("section", section);
        c.put("quote", text);
        return new Cited(n, "P" + n + " · " + label, text, c);
    }

    private static String pairs(Object m) {
        if (!(m instanceof Map<?, ?> map) || map.isEmpty()) return "none";
        List<String> parts = new ArrayList<>();
        for (Map.Entry<?, ?> e : map.entrySet()) parts.add(String.valueOf(e.getKey()).replace('_', ' ') + " " + e.getValue());
        return String.join(", ", parts);
    }

    // ------------------------------------------------------------------ the shared draft path

    private Map<String, Object> draftAndCheck(Map<String, Object> out, String kind, String question, List<Cited> got,
                                              Map<String, Object> retrieval, String actor, String scopeLevel,
                                              String system, String lead) {
        List<Map<String, Object>> passageViews = got.stream().map(Cited::citation).toList();
        boolean capabilityOn;
        try {
            capabilityOn = governance.isEnabled(AiCapability.DECISION_MEMORY_ANSWER, null);
        } catch (Exception e) {
            capabilityOn = false;
        }
        boolean providerOn = llm.enabled();
        out.put("aiCapabilityEnabled", capabilityOn);
        out.put("providerConfigured", providerOn);
        if (!capabilityOn || !providerOn) {
            String label = !capabilityOn
                    ? "AI suggestions are off for decision-memory-answer: the ranked passages with their citations, no drafted answer"
                    : "No model is configured (provider none): the ranked passages with their citations, no drafted answer";
            return finish(out, kind, "PASSAGES_ONLY", label, passageViews, null, null, null, false, retrieval, actor, scopeLevel);
        }
        StringBuilder user = new StringBuilder(lead).append("\n\nPassages:\n");
        for (Cited c : got) {
            user.append("[P").append(c.marker()).append("]\n")
                    .append(PromptFence.document("P" + c.marker() + " · " + c.label(), c.text())).append("\n");
        }
        LlmResult r;
        try {
            r = llm.complete(LlmRequest.of(CAPABILITY, system, user.toString(), "decision-memory"));
            if (r == null) r = LlmResult.notConfigured();
        } catch (Exception e) {
            r = LlmResult.failed(e.getMessage());
        }
        LlmSafety safety = r.configured() || r.error() != null ? r.safetyOrNone() : null;
        if (!r.usable()) {
            String label = safety != null && safety.quarantined()
                    ? "The model's answer was withheld by the AI-safety screen (" + safety.quarantineReason()
                    + "): the ranked passages with their citations are shown instead"
                    : safety != null && safety.egressRefused()
                    ? "The model call was refused by the egress allow-list: the ranked passages are shown"
                    : "The model did not answer (" + (r.error() == null ? "no answer" : MemoryText.cut(r.error(), 160))
                    + "): the ranked passages with their citations are shown";
            boolean called = safety != null && !safety.egressRefused();
            return finish(out, kind, "PASSAGES_ONLY", label, passageViews, null, null, safety, called, retrieval, actor, scopeLevel);
        }
        Abstention modelAbst = r.safetyOrNone().abstention();
        if (modelAbst != null) {
            return finish(out, kind, "ABSTAINED", "The model abstained: " + modelAbst.reason(), passageViews, null, modelAbst,
                    safety, true, retrieval, actor, scopeLevel);
        }
        CitedAnswerCheck.Outcome verdict = CitedAnswerCheck.check(r.text(), got.size(), m -> got.get(m - 1).text());
        if (!verdict.ok()) {
            Abstention a = Abstention.missing("The drafted answer is not shown: " + verdict.failure()
                    + ". Every sentence must cite a retrieved passage that states it", List.of("drafted answer"));
            return finish(out, kind, "ABSTAINED", "Not answered: the draft did not cite what it said; the ranked passages "
                    + "are shown", passageViews, null, a, safety, true, retrieval, actor, scopeLevel);
        }
        List<Map<String, Object>> drafted = new ArrayList<>();
        for (CitedAnswerCheck.Sentence s : verdict.sentences()) {
            List<Map<String, Object>> cites = new ArrayList<>();
            for (int m : s.markers()) {
                Cited c = got.get(m - 1);
                Map<String, Object> cv = new LinkedHashMap<>(c.citation());
                cv.put("quote", PolicyRetrieval.bestQuote(c.text(), s.drafted()));
                cites.add(cv);
            }
            Map<String, Object> sv = new LinkedHashMap<>();
            sv.put("text", s.text());
            sv.put("citations", cites);
            drafted.add(sv);
        }
        return finish(out, kind, "DRAFTED", "Drafted by a model from the cited passages only; every sentence cites its passage",
                passageViews, drafted, null, safety, true, retrieval, actor, scopeLevel);
    }

    private Map<String, Object> finish(Map<String, Object> out, String kind, String mode, String label,
                                       List<Map<String, Object>> passageViews, List<Map<String, Object>> drafted,
                                       Abstention abstention, LlmSafety safety, boolean modelCalled,
                                       Map<String, Object> retrieval, String actor, String scopeLevel) {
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
        return tx.execute(st -> {
            DecisionMemoryAnswer a = new DecisionMemoryAnswer();
            a.setKind(kind);
            a.setQuestion(MemoryText.cut(String.valueOf(out.get("question")), 1000));
            a.setAskedBy(actor);
            a.setScope(scopeLevel);
            a.setMode(mode);
            a.setLlmDrafted(llmDrafted);
            a.setAdvisory(true);
            Map<String, Object> kept = new LinkedHashMap<>(out);
            kept.remove("analytics");
            a.setResult(kept);
            DecisionMemoryAnswer row = answers.save(a);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("kind", kind);
            detail.put("mode", mode);
            detail.put("advisory", true);
            detail.put("scope", scopeLevel);
            detail.put("passages", passageViews.size());
            detail.put("cited", passageViews.stream().map(p -> String.valueOf(p.getOrDefault("entryKey", p.get("label"))))
                    .distinct().toList());
            if (abstention != null) detail.put("abstention", abstention.toMap());
            if (ps != null) detail.put("promptSafety", ps);
            if (retrieval.get("hybrid") instanceof Map<?, ?> hb) {
                @SuppressWarnings("unchecked") Map<String, Object> hm = (Map<String, Object>) hb;
                detail.put("hybrid", com.helix.decision.retrieval.HybridRetrieval.auditOf(hm));
            }
            // ATTRIBUTION: AI only when a model's draft is what is shown (DRAFTED); otherwise the deterministic retrieval's.
            audit.advisory(llmDrafted, CAPABILITY, "QUESTION".equals(kind) ? "DECISION_MEMORY_QUESTION_ANSWERED"
                            : "DECISION_MEMORY_NARRATIVE_DRAFTED", "DecisionMemory", "answer-" + row.getId(),
                    "Decision memory " + ("QUESTION".equals(kind) ? "question" : "analytics narrative") + " (" + mode + "): "
                            + MemoryText.cut(String.valueOf(out.get("question")), 160), detail);
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", row.getId());
            m.putAll(out);
            m.put("askedBy", actor);
            m.put("askedAt", row.getAskedAt());
            return m;
        });
    }

    private static Map<String, Object> retrievalInfo(int entriesInScope, int passagesSearched) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("method", "BM25 (k1 " + PolicyRetrieval.K1 + ", b " + PolicyRetrieval.B + ") over the passages of the "
                + "decisions in your scope");
        m.put("minCoverage", PolicyRetrieval.MIN_COVERAGE);
        m.put("topK", TOP_K);
        m.put("entriesInScope", entriesInScope);
        m.put("passagesSearched", passagesSearched);
        return m;
    }

    public List<Map<String, Object>> recent(String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        List<Map<String, Object>> out = new ArrayList<>();
        for (DecisionMemoryAnswer a : answers.findTop50ByAskedByOrderByIdDesc(actor.strip())) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", a.getId());
            m.put("kind", a.getKind());
            m.put("askedBy", a.getAskedBy());
            m.put("askedAt", a.getAskedAt());
            m.putAll(a.getResult() == null ? Map.of() : a.getResult());
            out.add(m);
        }
        return out;
    }
}
