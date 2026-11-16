package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.web.ApiException;
import com.helix.risk.client.BorrowerHistoryClient;
import com.helix.risk.client.BorrowerHistoryClient.PriorApplication;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.QuestionnaireDtos.AutofillResult;
import com.helix.risk.entity.CapitalResult;
import com.helix.risk.entity.ModelInstance;
import com.helix.risk.entity.QuestionnaireSuggestion;
import com.helix.risk.entity.Rating;
import com.helix.risk.model.AnswerSnapshot;
import com.helix.risk.model.InstanceDefinition;
import com.helix.risk.model.ModelDefs;
import com.helix.risk.model.ModuleSourceResolver;
import com.helix.risk.model.OptionResolver;
import com.helix.risk.model.Scorer;
import com.helix.risk.model.VisibilityEvaluator;
import com.helix.risk.repo.CapitalResultRepository;
import com.helix.risk.repo.ModelInstanceRepository;
import com.helix.risk.repo.QuestionnaireSuggestionRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.List;
import java.util.Map;

/**
 * ADVISORY AUTO-FILL of the guided questionnaire for an EXISTING-TO-BANK (ETB) borrower.
 *
 * <p>For a borrower the platform already knows, this proposes answers it can EVIDENCE from
 * records that already exist — a prior CONFIRMED questionnaire on the same model, the prior
 * authoritative rating, the prior booked capital/exposure, the current deal's analyst-confirmed
 * financial spread, and the deal / borrower profile. Each proposal carries a confidence and
 * the PROVENANCE of the record it came from.</p>
 *
 * <h2>Governance (the part that matters)</h2>
 * <ul>
 *   <li>Suggestions are written to their own advisory table ({@link QuestionnaireSuggestion},
 *       {@code advisory = true}). <b>Nothing reads that table when scoring</b>, so an
 *       unconfirmed suggestion cannot reach the composite — and the authoritative grade / PD
 *       are byte-identical before and after a run (the result echoes both, and the e2e asserts
 *       it).</li>
 *   <li>Every suggestion is stamped {@code audit.engine(...)}, plus one run-level event, and each
 *       carries {@code engine = "questionnaire-autofill"} in its detail. It is {@code audit.engine}
 *       and NOT {@code audit.ai} because nothing on this path calls a model: the evidence ladder
 *       copies the borrower's prior CONFIRMED answers, reads live datapoints the owning modules
 *       published, and derives a clearly-labelled inference from a prior grade — all deterministic
 *       Java over records already on file. A suggestion is still ADVISORY and still requires the
 *       human gate below; advisory and AI-generated are not the same claim, and the trail must
 *       only ever make the one that is true.</li>
 *   <li>A named human confirms (or rejects) each one via {@link QuestionnaireService} —
 *       {@code audit.human}. That confirmation is the only path from suggestion to figure.</li>
 *   <li>The capability is gated by the existing {@code MODEL_SCORING} AI off-switch. Turning AI
 *       off removes ONLY the auto-fill: the questionnaire itself stays fully answerable by hand
 *       (the manual answer / step / confirm paths carry no AI gate at all).</li>
 * </ul>
 */
@Service
public class QuestionnaireAutofillService {

    /**
     * The deterministic engine name recorded in the detail of every advisory suggestion. Named
     * for the capability, not for a model — no model is called anywhere on this path.
     */
    private static final String CAPABILITY = "questionnaire-autofill";

    /** Confidence by evidence class — highest for a copied confirmed answer / a live datapoint. */
    private static final double CONF_PRIOR_ANSWER = 0.90;
    /** A prior answer standing in for a MODULE datapoint this deal has not produced yet. */
    private static final double CONF_PRIOR_ANSWER_STALE = 0.60;
    private static final double CONF_PRIOR_ITEM = 0.85;
    private static final double CONF_SPREAD = 0.95;
    private static final double CONF_DEAL = 0.95;
    private static final double CONF_RATING_DATAPOINT = 0.90;
    private static final double CONF_PRIOR_EXPOSURE = 0.75;
    /** A qualitative band INFERRED from a prior grade is weak evidence and says so. */
    private static final double CONF_GRADE_INFERENCE = 0.50;

    private static final int MAX_NOTES = 25;

    private final ModelEngine engine;
    private final InstanceDefinition definitions;
    private final AnswerSnapshot snapshots;
    private final OptionResolver options;
    private final ModuleSourceResolver moduleSource;
    private final OriginationClient origination;
    private final BorrowerHistoryClient history;
    private final ModelInstanceRepository instances;
    private final QuestionnaireSuggestionRepository suggestions;
    private final RatingRepository ratings;
    private final CapitalResultRepository capitalResults;
    private final AiGovernanceClient governance;
    private final AuditService audit;

    public QuestionnaireAutofillService(ModelEngine engine, InstanceDefinition definitions,
                                        AnswerSnapshot snapshots, OptionResolver options,
                                        ModuleSourceResolver moduleSource, OriginationClient origination,
                                        BorrowerHistoryClient history, ModelInstanceRepository instances,
                                        QuestionnaireSuggestionRepository suggestions,
                                        RatingRepository ratings, CapitalResultRepository capitalResults,
                                        AiGovernanceClient governance, AuditService audit) {
        this.engine = engine;
        this.definitions = definitions;
        this.snapshots = snapshots;
        this.options = options;
        this.moduleSource = moduleSource;
        this.origination = origination;
        this.history = history;
        this.instances = instances;
        this.suggestions = suggestions;
        this.ratings = ratings;
        this.capitalResults = capitalResults;
        this.governance = governance;
        this.audit = audit;
    }

    /** The evidence base assembled once per run (all reads, no writes). */
    private record Evidence(boolean etb, int priorApplications,
                            Map<String, String> priorScalar, Map<String, List<PriorItem>> priorItems,
                            String priorQuestionnaireRef, Rating priorRating, String priorRatingRef,
                            Double priorExposure, String priorExposureRef, List<String> summary) {
    }

    private record PriorItem(int itemIndex, String fieldKey, String value) {
    }

    @Transactional
    public AutofillResult autofill(String reference, String actor) {
        ModelInstance wf = engine.instance(reference);
        CreditInputsDto in = origination.creditInputs(reference);
        if (in == null) {
            throw ApiException.notFound("No credit inputs for " + reference);
        }
        // The off-switch. A disabled capability is a 403 here and ONLY here — the manual
        // questionnaire paths are untouched by it.
        governance.enforce(AiCapability.MODEL_SCORING, in.jurisdiction());

        InstanceDefinition.Resolved r = definitions.of(wf);
        ModelDefs.Def def = r.def();
        AnswerSnapshot.State st = snapshots.of(wf.getId());
        Rating current = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        double compositeBefore = Scorer.score(def, st.scalar(), options::resolve).composite();

        Evidence ev = gather(reference, wf, in);

        // A re-run recomputes the outstanding proposals; CONFIRMED / REJECTED rows are history
        // and are never touched.
        suggestions.deleteAll(suggestions.findByInstanceIdAndStatusOrderByIdAsc(
                wf.getId(), QuestionnaireSuggestion.SUGGESTED));

        List<QuestionnaireSuggestion> made = new ArrayList<>();
        List<String> notes = new ArrayList<>();
        int skipped = 0;
        for (ModelDefs.Section section : def.sections()) {
            for (ModelDefs.Question q : section.questions()) {
                if (!VisibilityEvaluator.visible(q.visibleWhen(), st.scalar())) {
                    continue;                                   // the rules hide it — never suggest it
                }
                if (answered(q, st)) {
                    continue;                                   // a human answer is never overwritten
                }
                if (q.iterative()) {
                    List<PriorItem> items = ev.priorItems().get(q.key());
                    if (items == null || items.isEmpty()) {
                        skipped++;
                        note(notes, q.key() + ": no prior repeating-group rows to copy");
                        continue;
                    }
                    for (PriorItem item : items) {
                        made.add(persist(wf, section.key(), q.key(), item.itemIndex(), item.fieldKey(),
                                item.value(), CONF_PRIOR_ITEM, "PRIOR_QUESTIONNAIRE",
                                ev.priorQuestionnaireRef(),
                                "Copied from the confirmed questionnaire on " + ev.priorQuestionnaireRef()
                                        + " (row " + item.itemIndex() + ", field " + item.fieldKey() + ")",
                                current));
                    }
                    continue;
                }
                Proposal p = propose(q, in, current, ev);
                if (p == null) {
                    skipped++;
                    note(notes, q.key() + ": no evidence on file — answer it manually");
                    continue;
                }
                made.add(persist(wf, section.key(), q.key(), null, null, p.value(), p.confidence(),
                        p.kind(), p.ref(), p.detail(), current));
            }
        }

        // Proof, recomputed rather than asserted: no answer was written, so the deterministic
        // composite and the authoritative grade/PD cannot have moved.
        AnswerSnapshot.State after = snapshots.of(wf.getId());
        double compositeAfter = Scorer.score(def, after.scalar(), options::resolve).composite();
        Rating post = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        boolean gradeUnchanged = grade(current) == null
                ? grade(post) == null
                : grade(current).equals(grade(post));

        audit.engine("QUESTIONNAIRE_AUTOFILLED", "Application", reference,
                ("Auto-fill over %s v%d: %d advisory suggestion(s), %d question(s) without evidence "
                        + "(borrower %s, %d prior application(s)) — ADVISORY, authoritative grade %s "
                        + "and composite %.1f unchanged until a human confirms")
                        .formatted(wf.getModelKey(), r.version(), made.size(), skipped,
                                ev.etb() ? "EXISTING-TO-BANK" : "NEW-TO-BANK", ev.priorApplications(),
                                grade(post) == null ? "n/a" : grade(post), compositeAfter),
                Map.ofEntries(Map.entry("engine", CAPABILITY), Map.entry("modelCall", false),
                        Map.entry("modelKey", wf.getModelKey()), Map.entry("existingToBank", ev.etb()),
                        Map.entry("priorApplications", ev.priorApplications()),
                        Map.entry("suggested", made.size()), Map.entry("skipped", skipped),
                        Map.entry("evidence", ev.summary()), Map.entry("advisory", true),
                        Map.entry("compositeBefore", compositeBefore),
                        Map.entry("compositeAfter", compositeAfter)));

        return new AutofillResult(reference, ev.etb(), ev.priorApplications(), made.size(), skipped,
                ev.summary(), notes, made.stream().map(QuestionnaireService::toView).toList(),
                grade(post), post == null ? null : post.getPd(), gradeUnchanged, true,
                compositeBefore, compositeAfter);
    }

    // ------------------------------------------------------------------ evidence

    private Evidence gather(String reference, ModelInstance wf, CreditInputsDto in) {
        List<String> summary = new ArrayList<>();
        List<PriorApplication> prior = history.priorApplications(in.counterpartyRef(), reference);
        if (prior.isEmpty()) {
            summary.add("No prior application on file for this borrower — treated as New-To-Bank");
            return new Evidence(false, 0, Map.of(), Map.of(), null, null, null, null, null, summary);
        }
        summary.add("%d prior application(s) on file for %s".formatted(prior.size(),
                in.counterpartyName() == null ? in.counterpartyRef() : in.counterpartyName()));

        Map<String, String> priorScalar = Map.of();
        Map<String, List<PriorItem>> priorItems = Map.of();
        String priorQuestionnaireRef = null;
        Rating priorRating = null;
        String priorRatingRef = null;
        Double priorExposure = null;
        String priorExposureRef = null;

        for (PriorApplication a : prior) {
            if (priorQuestionnaireRef == null) {
                ModelInstance pi = instances.findByApplicationReference(a.reference()).orElse(null);
                if (pi != null && "CONFIRMED".equals(pi.getStatus())) {
                    if (!wf.getModelKey().equals(pi.getModelKey())) {
                        // A different model's question keys do not mean the same thing — refuse
                        // to copy across models rather than quietly mixing taxonomies.
                        summary.add("%s answered a different model (%s) — its answers are not reusable"
                                .formatted(a.reference(), pi.getModelKey()));
                    } else {
                        AnswerSnapshot.State ps = snapshots.of(pi.getId());
                        priorScalar = ps.scalar();
                        priorItems = items(ps);
                        priorQuestionnaireRef = "%s · model instance %d".formatted(a.reference(), pi.getId());
                        summary.add("%s · confirmed questionnaire on %s%s".formatted(a.reference(),
                                pi.getModelKey(),
                                pi.getConfirmedBy() == null ? "" : " (confirmed by " + pi.getConfirmedBy() + ")"));
                    }
                }
            }
            if (priorRating == null) {
                Rating pr = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(a.reference())
                        .orElse(null);
                if (pr != null) {
                    priorRating = pr;
                    priorRatingRef = a.reference();
                    summary.add("%s · authoritative rating %s (PD %.2f%%)"
                            .formatted(a.reference(), pr.getFinalGrade(), pr.getPd() * 100));
                }
            }
            if (priorExposure == null) {
                CapitalResult cr = capitalResults
                        .findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(a.reference()).orElse(null);
                if (cr != null && cr.getEad() > 0) {
                    priorExposure = cr.getEad();
                    priorExposureRef = a.reference();
                    summary.add("%s · booked exposure EAD %,.0f".formatted(a.reference(), cr.getEad()));
                } else if (a.requestedAmount() > 0) {
                    priorExposure = a.requestedAmount();
                    priorExposureRef = a.reference();
                    summary.add("%s · prior sanctioned exposure %,.0f %s".formatted(a.reference(),
                            a.requestedAmount(), String.valueOf(a.currency())));
                }
            }
        }
        if (in.spreadConfirmed()) {
            summary.add("this deal · analyst-confirmed financial spread (ratios + trends)");
        }
        return new Evidence(true, prior.size(), priorScalar, priorItems, priorQuestionnaireRef,
                priorRating, priorRatingRef, priorExposure, priorExposureRef, summary);
    }

    private static Map<String, List<PriorItem>> items(AnswerSnapshot.State ps) {
        Map<String, List<PriorItem>> out = new LinkedHashMap<>();
        for (var e : ps.iterItems().entrySet()) {
            List<PriorItem> rows = new ArrayList<>();
            for (Map<String, Object> item : e.getValue()) {
                Object idx = item.get("_index");
                int index = idx instanceof Number n ? n.intValue() : 0;
                for (var f : item.entrySet()) {
                    if ("_index".equals(f.getKey()) || f.getValue() == null) {
                        continue;
                    }
                    rows.add(new PriorItem(index, f.getKey(), String.valueOf(f.getValue())));
                }
            }
            if (!rows.isEmpty()) {
                out.put(e.getKey(), rows);
            }
        }
        return out;
    }

    // ------------------------------------------------------------------ proposal

    private record Proposal(String value, double confidence, String kind, String ref, String detail) {
    }

    /**
     * The evidence ladder for one scalar question. Which ladder applies depends on WHO OWNS the
     * parameter:
     * <ul>
     *   <li>a {@code MODULE}-sourced parameter names a datapoint another module owns, so THIS
     *       deal's live datapoint always outranks anything historic — the borrower's prior answer
     *       for a ratio is only a stale copy of a figure the confirmed spread already states;</li>
     *   <li>a {@code STANDALONE} qualitative parameter has no upstream owner, so the borrower's
     *       last confirmed answer is the strongest thing on file.</li>
     * </ul>
     * Returns null when nothing on file evidences a value — the question is then simply left for
     * a human, which is always the safe degradation.
     */
    private Proposal propose(ModelDefs.Question q, CreditInputsDto in, Rating current, Evidence ev) {
        ModelDefs.Source src = q.source();
        if (src != null && src.isModule() && src.ref() != null) {
            return fromModule(q, src, in, current, ev);
        }
        return fromHistory(q, ev);
    }

    /** Live datapoint → prior rating → prior booked exposure → prior answer (stale, discounted). */
    private Proposal fromModule(ModelDefs.Question q, ModelDefs.Source src, CreditInputsDto in,
                                Rating current, Evidence ev) {
        String ns = src.ref().split(":", 2)[0].trim().toUpperCase(Locale.ROOT);
        boolean spreadDerived = ns.equals("RATIO") || ns.equals("TREND") || ns.equals("FINANCIAL");
        if (spreadDerived && !in.spreadConfirmed()) {
            // The spread this parameter is derived FROM is not analyst-confirmed, so the platform
            // has no figure it may quote. Critically it must not fall through to the borrower's
            // prior answer either: carrying a previous deal's ratio over as this deal's leverage
            // would put a stale financial figure one human click away from the composite. No
            // suggestion at all is the correct output — the analyst confirms the spread first.
            return null;
        }
        String live = moduleSource.resolve(src.ref(), in, current);
        if (live != null) {
            if (!acceptable(q, live)) {
                // The datapoint EXISTS but is not one of the question's resolved options — a model
                // configuration mismatch. Saying "no live datapoint yet" here would be a false
                // provenance statement, and a stale carry-over would paper over the mismatch, so
                // nothing is proposed.
                return null;
            }
            String kind = spreadDerived ? "SPREAD"
                    : (ns.equals("RATING") ? "PRIOR_RATING" : "BORROWER_PROFILE");
            double conf = spreadDerived ? CONF_SPREAD
                    : (ns.equals("RATING") ? CONF_RATING_DATAPOINT : CONF_DEAL);
            return new Proposal(live, conf, kind, src.ref(),
                    "Sourced from " + src.ref() + " on this deal ("
                            + (spreadDerived ? "analyst-confirmed spread" : "record of file") + ")");
        }
        if (ns.equals("RATING") && ev.priorRating() != null) {
            String fromPrior = moduleSource.resolve(src.ref(), in, ev.priorRating());
            if (fromPrior != null && acceptable(q, fromPrior)) {
                return new Proposal(fromPrior, CONF_RATING_DATAPOINT, "PRIOR_RATING",
                        ev.priorRatingRef(),
                        "Sourced from " + src.ref() + " on the borrower's prior rating ("
                                + ev.priorRatingRef() + ", grade " + ev.priorRating().getFinalGrade() + ")");
            }
        }
        if (src.ref().toUpperCase(Locale.ROOT).endsWith(":EAD")
                && ev.priorExposure() != null && q.number()) {
            return new Proposal(num(ev.priorExposure()), CONF_PRIOR_EXPOSURE, "PRIOR_EXPOSURE",
                    ev.priorExposureRef(),
                    "Taken from the borrower's prior booked exposure on " + ev.priorExposureRef());
        }
        // The owning module genuinely produced nothing for this parameter on this deal (and it is
        // not spread-derived, so no unconfirmed-figure hazard). The borrower's last confirmed
        // answer is the only thing on file — carried over discounted and labelled STALE.
        String prior = ev.priorScalar().get(q.key());
        if (prior != null && !prior.isBlank() && acceptable(q, prior)) {
            return new Proposal(prior, CONF_PRIOR_ANSWER_STALE, "PRIOR_QUESTIONNAIRE",
                    ev.priorQuestionnaireRef(),
                    "This deal produced no " + src.ref() + " datapoint, so the value is carried "
                            + "over from the borrower's last confirmed questionnaire ("
                            + ev.priorQuestionnaireRef() + ") — STALE, verify before confirming");
        }
        return null;
    }

    /** Prior confirmed answer → a weak, clearly-labelled inference from the borrower's prior grade. */
    private Proposal fromHistory(ModelDefs.Question q, Evidence ev) {
        String prior = ev.priorScalar().get(q.key());
        if (prior != null && !prior.isBlank() && acceptable(q, prior)) {
            return new Proposal(prior, CONF_PRIOR_ANSWER, "PRIOR_QUESTIONNAIRE",
                    ev.priorQuestionnaireRef(),
                    "Answered '" + prior + "' on the borrower's last confirmed questionnaire ("
                            + ev.priorQuestionnaireRef() + ")");
        }
        // Nothing recorded for this parameter: the only thing on file that speaks to it is the
        // borrower's prior grade. Deliberately LOW confidence and labelled an inference.
        if (q.dropdown() && q.scored() && ev.priorRating() != null) {
            String option = closestOption(q, gradeStrength(ev.priorRating().getFinalGrade()));
            if (option != null) {
                return new Proposal(option, CONF_GRADE_INFERENCE, "PRIOR_RATING", ev.priorRatingRef(),
                        "INFERRED from the borrower's prior grade " + ev.priorRating().getFinalGrade()
                                + " on " + ev.priorRatingRef() + " — a weak signal, not a recorded answer");
            }
        }
        return null;
    }

    /** A DROPDOWN value is only acceptable if it is still one of the resolved options. */
    private boolean acceptable(ModelDefs.Question q, String value) {
        if (!q.dropdown()) {
            return true;
        }
        for (ModelDefs.Option o : options.resolve(q)) {
            if (o.label().equalsIgnoreCase(value)) {
                return true;
            }
        }
        return false;
    }

    /** The option whose score sits nearest a 0-100 strength (the same rule the engine uses). */
    private String closestOption(ModelDefs.Question q, double strength) {
        ModelDefs.Option best = null;
        double bestDist = Double.MAX_VALUE;
        for (ModelDefs.Option o : options.resolve(q)) {
            double d = Math.abs(o.score() - strength);
            if (d < bestDist) {
                bestDist = d;
                best = o;
            }
        }
        return best == null ? null : best.label();
    }

    /** A grade's position on the master ladder as a 0-100 strength (AAA = 100, D = 0). */
    private static double gradeStrength(String grade) {
        if (grade == null) {
            return 50;
        }
        int i = MasterScale.GRADES.indexOf(grade.toUpperCase(Locale.ROOT));
        if (i < 0) {
            return 50;
        }
        return Math.round((1.0 - (double) i / (MasterScale.GRADES.size() - 1)) * 100);
    }

    private QuestionnaireSuggestion persist(ModelInstance wf, String sectionKey, String questionKey,
                                            Integer itemIndex, String itemFieldKey, String value,
                                            double confidence, String kind, String ref, String detail,
                                            Rating current) {
        QuestionnaireSuggestion s = new QuestionnaireSuggestion();
        s.setApplicationReference(wf.getApplicationReference());
        s.setInstanceId(wf.getId());
        s.setSectionKey(sectionKey);
        s.setQuestionKey(questionKey);
        s.setItemIndex(itemIndex);
        s.setItemFieldKey(itemFieldKey);
        s.setSuggestedValue(value);
        s.setConfidence(confidence);
        s.setProvenanceKind(kind);
        s.setProvenanceRef(ref);
        s.setProvenanceDetail(detail);
        s.setStatus(QuestionnaireSuggestion.SUGGESTED);
        s.setAdvisory(true);
        if (current != null) {
            s.setGradeSnapshot(current.getFinalGrade());
            s.setPdSnapshot(current.getPd());
        }
        QuestionnaireSuggestion saved = suggestions.save(s);
        audit.engine("QUESTIONNAIRE_SUGGESTED", "Application", wf.getApplicationReference(),
                ("Advisory auto-fill for '%s' = '%s' (confidence %.2f, evidence %s: %s) — derived "
                        + "deterministically from records on file, no model call; not scored until "
                        + "a named human confirms")
                        .formatted(questionKey, String.valueOf(value), confidence, kind, String.valueOf(ref)),
                Map.of("engine", CAPABILITY, "modelCall", false,
                        "questionKey", questionKey, "value", String.valueOf(value),
                        "confidence", confidence, "provenanceKind", kind,
                        "provenanceRef", String.valueOf(ref), "advisory", true));
        return saved;
    }

    private static boolean answered(ModelDefs.Question q, AnswerSnapshot.State st) {
        if (q.iterative()) {
            return st.iterCounts().getOrDefault(q.key(), 0) > 0;
        }
        String v = st.scalar().get(q.key());
        return v != null && !v.isBlank();
    }

    private static void note(List<String> notes, String text) {
        if (notes.size() < MAX_NOTES) {
            notes.add(text);
        }
    }

    private static String grade(Rating r) {
        return r == null ? null : r.getFinalGrade();
    }

    private static String num(double v) {
        double rounded = Math.round(v * 10000.0) / 10000.0;
        return rounded == Math.floor(rounded) ? String.valueOf((long) rounded) : String.valueOf(rounded);
    }
}
