package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.web.ApiException;
import com.helix.decision.dto.RationaleDtos.Precedent;
import com.helix.decision.dto.RationaleDtos.PrecedentSet;
import com.helix.decision.dto.RationaleDtos.RationaleQuote;
import com.helix.decision.entity.RationaleSynthesis;
import com.helix.decision.repo.RationaleSynthesisRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * The ADVISORY synthesis over a retrieved precedent set — the single AI surface in
 * historical-rationale retrieval.
 *
 * <h2>Governance shape</h2>
 * <p>Retrieval is deterministic and ungoverned-by-design (no model is reachable from
 * {@link PrecedentRetrievalService}). Only putting the retrieved material into prose may involve a
 * model, so only that is gated, persisted as its own advisory entity, stamped, and human-gated.</p>
 *
 * <h2>Why the gate is {@link AiCapability#COMMENTARY} and not a new capability key</h2>
 * <p>This is a narrative drafter over grounded facts, which is exactly what the {@code commentary}
 * capability governs, and it lives in the same service as the other one. The alternative — a new
 * {@code AiCapability} constant — sits in {@code helix-common}, which this unit deliberately does
 * not touch, and would in any case have split the governance record for "may a model write prose on
 * a credit file here" across two keys. The {@code capability} on the audit stamp is therefore
 * {@code commentary}, the key an auditor can join back to the {@code AI_GOVERNANCE} master that
 * permitted the call; the {@code eventType} names which prose was written. Capability answers "what
 * was authorised", event type answers "what happened" — conflating them is how a SYSTEM-stamped
 * advisory event becomes unjoinable to the record that allowed it.</p>
 *
 * <h2>Quote, never summarise into a new claim</h2>
 * <p>The deterministic composer states only counts it can count (outcome tally, how many precedents
 * carried a given condition) and then QUOTES recorded rationale verbatim with its citation. It draws
 * no inference about the subject deal, recommends nothing, and predicts nothing. When a provider is
 * configured the model is handed that same composed body and instructed to re-word nothing factual
 * and to invent nothing; if it returns nothing usable the deterministic body stands, which is the
 * shipped default.</p>
 *
 * <p>That instruction is ENFORCED, not merely given: model output is discarded unless every quote
 * that fitted the body budget survives it with BOTH its citation and its recorded rationale
 * byte-identical. Checking only the citation would accept prose that keeps the provenance string
 * while paraphrasing the named human's words underneath it — a new claim wearing a citation, which
 * is precisely what "quote, never summarise" forbids.</p>
 */
@Service
public class RationaleSynthesisService {

    private static final Logger log = LoggerFactory.getLogger(RationaleSynthesisService.class);

    /** Body budget, under the entity's 8000-char column. Over-budget quotes are cited, not truncated. */
    private static final int SYNTHESIS_BUDGET = 7200;

    private final RationaleSynthesisRepository repo;
    private final PrecedentRetrievalService retrieval;
    private final AuditService audit;
    private final AiGovernanceClient governance;
    private final LlmClient llm;

    public RationaleSynthesisService(RationaleSynthesisRepository repo, PrecedentRetrievalService retrieval,
                                     AuditService audit, AiGovernanceClient governance, LlmClient llm) {
        this.repo = repo;
        this.retrieval = retrieval;
        this.audit = audit;
        this.governance = governance;
        this.llm = llm;
    }

    // ------------------------------------------------------------------ draft

    @Transactional
    public RationaleSynthesis draft(String reference, String hint, String actor) {
        PrecedentSet set = retrieval.retrieve(reference);
        governance.enforce(AiCapability.COMMENTARY, set.subject().jurisdiction());

        if (set.precedents().isEmpty()) {
            // Refusing is the honest answer. A "synthesis" over zero precedents could only be prose
            // about nothing, and prose about nothing on a credit file reads as a finding.
            throw ApiException.conflict("No comparable precedent to synthesise: 0 of "
                    + set.candidatesConsidered() + " decision record(s) satisfied the published "
                    + "criteria. Read the exclusion list to see which criterion removed what.");
        }

        String deterministic = compose(set);
        String llmProse = llmDraft(set, deterministic, hint, reference);
        boolean llmDrafted = llmProse != null;
        String body = llmDrafted ? llmProse : deterministic;

        List<String> cited = new ArrayList<>();
        for (Precedent p : set.precedents()) {
            cited.add(p.applicationReference());
        }

        RationaleSynthesis s = new RationaleSynthesis();
        s.setApplicationReference(reference);
        s.setPrecedentCount(set.precedents().size());
        s.setCandidatesConsidered(set.candidatesConsidered());
        s.setSufficiency(set.sufficiency());
        s.setCitedReferences(cited);
        s.setSynthesis(body);
        s.setThemes(themes(set));
        s.setSources(sources(set));
        s.setAdvisory(true);
        s.setLlmDrafted(llmDrafted);
        s.setStatus("DRAFT");
        s.setDraftedBy(actor);
        RationaleSynthesis saved = repo.save(s);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("advisory", true);
        detail.put("precedentCount", saved.getPrecedentCount());
        detail.put("candidatesConsidered", saved.getCandidatesConsidered());
        detail.put("sufficiency", saved.getSufficiency());
        detail.put("citedReferences", cited);
        detail.put("selectionMethod", set.selectionMethod());
        detail.put("llmDrafted", llmDrafted);
        // ATTRIBUTION: audit.advisory follows the branch that actually ran and keeps `capability` and
        // `modelCall` on BOTH. On the shipped default (provider 'none') the body is the deterministic
        // composer's, so the trail records SYSTEM/'engine' with modelCall=false rather than claiming a
        // model wrote a credit-file narrative that no model was asked to write. audit.ai would be
        // wrong here in exactly the way the platform's own promise says it must not be: this event
        // EXISTS on both branches, so it cannot prove a model answered.
        audit.advisory(llmDrafted, AiCapability.COMMENTARY.key(), "PRECEDENT_SYNTHESIS_DRAFTED",
                "Application", reference,
                "Drafted advisory precedent synthesis over %d precedent(s) (%s, advisory, DRAFT)"
                        .formatted(saved.getPrecedentCount(), saved.getSufficiency()), detail);
        return saved;
    }

    // ------------------------------------------------------------------ human gate

    /**
     * The human gate. Maker must differ from checker — a drafter confirming their own advisory
     * narrative is the autonomy failure this platform exists to prevent, so it is a 403
     * ({@code forbiddenAutonomy}), not a 400.
     */
    @Transactional
    public RationaleSynthesis review(Long id, boolean approve, String note, String actor) {
        RationaleSynthesis s = get(id);
        if (!"DRAFT".equals(s.getStatus())) {
            throw ApiException.conflict("Synthesis " + id + " is " + s.getStatus());
        }
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to review a synthesis");
        }
        if (actor.equalsIgnoreCase(s.getDraftedBy())) {
            throw ApiException.forbiddenAutonomy("Reviewer '" + actor + "' cannot review the precedent "
                    + "synthesis they drafted — maker must differ from checker");
        }
        s.setStatus(approve ? "CONFIRMED" : "REJECTED");
        s.setReviewedBy(actor);
        s.setReviewedAt(Instant.now());
        s.setReviewNote(note);
        RationaleSynthesis saved = repo.save(s);
        audit.human(actor, approve ? "PRECEDENT_SYNTHESIS_CONFIRMED" : "PRECEDENT_SYNTHESIS_REJECTED",
                "RationaleSynthesis", String.valueOf(id),
                (approve ? "Confirmed" : "Rejected") + " advisory precedent synthesis for "
                        + s.getApplicationReference(),
                Map.of("applicationReference", s.getApplicationReference(),
                        "precedentCount", s.getPrecedentCount(),
                        "sufficiency", s.getSufficiency(),
                        "llmDrafted", s.isLlmDrafted()));
        return saved;
    }

    @Transactional(readOnly = true)
    public RationaleSynthesis get(Long id) {
        return repo.findById(id)
                .orElseThrow(() -> ApiException.notFound("No precedent synthesis " + id));
    }

    @Transactional(readOnly = true)
    public List<RationaleSynthesis> list(String reference) {
        return repo.findByApplicationReferenceOrderByIdDesc(reference);
    }

    // ------------------------------------------------------------------ composition

    /**
     * The deterministic body: counts that can be counted, then recorded rationale quoted verbatim
     * with its citation. No inference about the subject deal, no recommendation, no prediction.
     */
    private static String compose(PrecedentSet set) {
        StringBuilder b = new StringBuilder();
        b.append("ADVISORY PRECEDENT SYNTHESIS (DRAFT - requires review by a named human)\n");
        b.append("Subject: ").append(set.applicationReference())
                .append("  ").append(nz(set.subject().segment()))
                .append(" / ").append(nz(set.subject().sector()))
                .append(" / ").append(nz(set.subject().facilityType()))
                .append(" / ").append(nz(set.subject().jurisdiction()))
                .append(" / ").append(nz(set.subject().gradeBand()))
                .append('\n');
        b.append("Evidence base: ").append(set.matched()).append(" comparable precedent(s) selected from ")
                .append(set.candidatesConsidered()).append(" decision record(s) under ")
                .append(set.selectionRule().size()).append(" published criteria. Sufficiency: ")
                .append(set.sufficiency()).append(".\n");
        b.append("Selection: ").append(set.selectionMethod())
                .append(" - attribute match only; recorded rationale is quoted verbatim, never ranked "
                        + "by meaning.\n");
        if ("SINGLE_COMPARABLE".equals(set.sufficiency())) {
            b.append("CAVEAT: this synthesis rests on ONE precedent. One decision is not a line of "
                    + "authority and must not be read as one.\n");
        } else if ("THIN".equals(set.sufficiency())) {
            b.append("CAVEAT: the evidence base is THIN (").append(set.matched())
                    .append(" precedent(s)). No criterion was relaxed to enlarge it.\n");
        }

        // Counted observations -- tallies, not conclusions.
        b.append('\n').append("RECORDED OUTCOMES\n");
        for (Map.Entry<String, Integer> e : outcomeTally(set).entrySet()) {
            b.append("  ").append(e.getKey()).append(": ").append(e.getValue()).append('\n');
        }
        Map<String, Integer> conds = conditionTally(set);
        if (!conds.isEmpty()) {
            b.append("CONDITIONS RECORDED ON MORE THAN ONE PRECEDENT\n");
            for (Map.Entry<String, Integer> e : conds.entrySet()) {
                if (e.getValue() < 2) continue;
                b.append("  \"").append(e.getKey()).append("\" - on ").append(e.getValue())
                        .append(" precedent(s)\n");
            }
        }

        // Verbatim quotes with citations, within the column budget. Anything that does not fit is
        // CITED, never paraphrased to make it fit -- a paraphrase would be a new claim.
        b.append('\n').append("RECORDED RATIONALE (verbatim)\n");
        int quoted = 0;
        int omitted = 0;
        for (Precedent p : set.precedents()) {
            for (RationaleQuote q : p.quotes()) {
                String block = "  [%s] %s\n    \"%s\"\n    Cited: %s  (%s)\n".formatted(
                        q.source(), q.applicationReference(), q.rationale(), q.citation(),
                        q.citationPath() == null ? "no followable row" : q.citationPath());
                if (b.length() + block.length() > SYNTHESIS_BUDGET) {
                    omitted++;
                    continue;
                }
                b.append(block);
                quoted++;
            }
        }
        if (omitted > 0) {
            b.append("  ").append(omitted).append(" further quote(s) are cited by reference only "
                    + "(see citedReferences and the precedent set) and are not paraphrased here.\n");
        }
        if (quoted == 0) {
            // Unreachable while NO_RECORDED_RATIONALE excludes quote-less decisions, but stated
            // rather than silently emitting a quotes section with nothing under it.
            b.append("  (no quote fitted the body budget; every precedent is cited by reference)\n");
        }
        return b.toString();
    }

    /** Outcome counts across the set, ordered by outcome name so the body is reproducible. */
    private static Map<String, Integer> outcomeTally(PrecedentSet set) {
        Map<String, Integer> out = new TreeMap<>();
        for (Precedent p : set.precedents()) {
            out.merge(p.outcome() == null ? "(unstated)" : p.outcome(), 1, Integer::sum);
        }
        return out;
    }

    /** How many precedents carried each condition of sanction, ordered by condition text. */
    private static Map<String, Integer> conditionTally(PrecedentSet set) {
        Map<String, Integer> out = new TreeMap<>();
        for (Precedent p : set.precedents()) {
            Set<String> onThisDeal = new LinkedHashSet<>();
            for (String c : p.conditions()) {
                if (c != null && !c.isBlank()) onThisDeal.add(c.trim());
            }
            for (String c : onThisDeal) {
                out.merge(c, 1, Integer::sum);
            }
        }
        out.values().removeIf(v -> v < 2);
        return out;
    }

    /** Counted observations carried on the entity — each one is a tally, not an inference. */
    private static List<String> themes(PrecedentSet set) {
        List<String> out = new ArrayList<>();
        out.add("precedents=" + set.matched() + " of " + set.candidatesConsidered()
                + " decision record(s) considered");
        out.add("sufficiency=" + set.sufficiency());
        for (Map.Entry<String, Integer> e : outcomeTally(set).entrySet()) {
            out.add("outcome " + e.getKey() + "=" + e.getValue());
        }
        for (Map.Entry<String, Integer> e : conditionTally(set).entrySet()) {
            out.add("condition on " + e.getValue() + " precedent(s): " + e.getKey());
        }
        return out;
    }

    /**
     * The traceability payload: the subject attributes the selection used, the published rule, and a
     * quote index of row ids + the gateway path that returns each row. A reviewer can follow any
     * sentence back to a decision a named human took.
     */
    private static Map<String, Object> sources(PrecedentSet set) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("selectionMethod", set.selectionMethod());
        out.put("selectionBasis", set.selectionBasis());
        out.put("ordering", set.ordering());
        out.put("criteriaRelaxed", set.criteriaRelaxed());
        Map<String, Object> subject = new LinkedHashMap<>();
        subject.put("jurisdiction", set.subject().jurisdiction());
        subject.put("segment", set.subject().segment());
        subject.put("sector", set.subject().sector());
        subject.put("facilityType", set.subject().facilityType());
        // The canonical form the facility-type criterion actually compared under, and whether the
        // published vocabulary was genuinely read — carried so a reviewer following a sentence back
        // can see which comparison selected the evidence base, not just the authored name.
        subject.put("facilityTypeCanonical", set.subject().facilityTypeCanonical());
        subject.put("facilityTypeMatchBasis", set.subject().facilityTypeMatchBasis());
        subject.put("currency", set.subject().currency());
        subject.put("finalGrade", set.subject().finalGrade());
        subject.put("gradeBand", set.subject().gradeBand());
        subject.put("exposureFloor", set.subject().exposureFloor());
        subject.put("exposureCeiling", set.subject().exposureCeiling());
        // SWEEP of the SAME mislabel the CriterionView carried: this key was `ownApplicationsExcluded`
        // while the value is ownApplicationCount — every application of the client, the subject deal
        // included, which was never a candidate and so was never excluded. Same defect, a different
        // file, and here it is stamped onto the advisory entity's own traceability payload, where a
        // reviewer following a sentence back reads it as the number of precedents the obligor filter
        // removed. The count is what it is; the name now says so.
        subject.put("ownApplicationsInScope", set.subject().ownApplicationCount());
        out.put("subject", subject);
        List<Map<String, Object>> quoteIndex = new ArrayList<>();
        for (Precedent p : set.precedents()) {
            for (RationaleQuote q : p.quotes()) {
                Map<String, Object> e = new LinkedHashMap<>();
                e.put("applicationReference", q.applicationReference());
                e.put("source", q.source());
                e.put("rowId", q.rowId());
                e.put("citationPath", q.citationPath());
                quoteIndex.add(e);
            }
        }
        out.put("quoteIndex", quoteIndex);
        return out;
    }

    // ------------------------------------------------------------------ optional model boundary

    /**
     * Optional advisory model draft, grounded in the deterministically composed body. The model may
     * only re-word connective prose: every figure, count, quote and citation must survive verbatim,
     * and it is told it may not add a claim the body does not contain. Returns {@code null} when not
     * configured, failed or empty, so the caller keeps the deterministic body — which is the shipped
     * default ({@code provider: none}).
     */
    private String llmDraft(PrecedentSet set, String deterministic, String hint, String subjectRef) {
        if (!llm.enabled()) return null;
        String system = "You are presenting an ADVISORY summary of HISTORICAL CREDIT DECISIONS to a "
                + "credit officer. You may improve only the connective prose. Every quoted rationale, "
                + "citation, count, outcome tally and caveat in the material MUST appear unchanged and "
                + "verbatim. Do not add any claim, inference, recommendation or prediction that the "
                + "material does not already contain, and do not express a view on the deal under "
                + "consideration. Do not describe the precedents as 'similar' in meaning: they were "
                + "selected by attribute match, not by semantic similarity. If the material carries a "
                + "thinness caveat, keep it prominent.";
        StringBuilder user = new StringBuilder();
        user.append("Material (source of truth, reproduce every quote and citation verbatim):\n")
                .append(deterministic);
        if (hint != null && !hint.isBlank()) {
            user.append("\nReviewer steer (presentation only, not a fact source): ").append(hint);
        }
        try {
            LlmResult r = llm.complete(LlmRequest.of(AiCapability.COMMENTARY.key(), system,
                    user.toString(), subjectRef));
            if (!r.usable()) return null;
            String text = r.text().strip();
            if (text.isEmpty() || text.length() > SYNTHESIS_BUDGET) return null;
            // A model that dropped a citation has dropped the thing that makes this quotable at all —
            // and a model that KEPT every citation while re-wording the rationale under it is worse,
            // because the credit file then carries a paraphrase presented under a citation to a named
            // human's words. "Quote, never summarise into a new claim" is about the QUOTE, so the
            // quote is checked too and not left to the system prompt's instruction. Both are required
            // under the same condition: `compose` emits each quote's rationale and its citation in ONE
            // block, so "the citation is in the deterministic body" means "this quote fitted the
            // budget" for both halves, and an over-budget quote is skipped for both.
            for (Precedent p : set.precedents()) {
                for (RationaleQuote q : p.quotes()) {
                    if (!deterministic.contains(q.citation())) continue;   // was over budget anyway
                    if (!text.contains(q.citation())) {
                        log.warn("precedent synthesis: model output dropped citation '{}' for {} - "
                                + "keeping the deterministic body", q.citation(), subjectRef);
                        return null;
                    }
                    if (!text.contains(q.rationale())) {
                        log.warn("precedent synthesis: model output did not reproduce the recorded "
                                + "rationale verbatim for {} ({} row {}) - keeping the deterministic "
                                + "body", subjectRef, q.source(), q.rowId());
                        return null;
                    }
                }
            }
            return text;
        } catch (Exception e) {
            log.warn("precedent synthesis: model draft unavailable for {} ({})", subjectRef, e.getMessage());
            return null;
        }
    }

    private static String nz(String s) {
        return s == null || s.isBlank() ? "(unstated)" : s.toUpperCase(Locale.ROOT);
    }
}
