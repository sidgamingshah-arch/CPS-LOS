package com.helix.risk.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.web.ApiException;
import com.helix.risk.client.ModelDefinitionClient;
import com.helix.risk.client.ModelDefinitionClient.ResolvedModel;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.ModelDtos.AnswerInput;
import com.helix.risk.dto.ModelDtos.ModelView;
import com.helix.risk.entity.AutoscoringRun;
import com.helix.risk.entity.ModelAnswer;
import com.helix.risk.entity.ModelInstance;
import com.helix.risk.entity.Rating;
import com.helix.risk.model.AnswerSnapshot;
import com.helix.risk.model.AutoscoringAnswers;
import com.helix.risk.model.ConstraintValidator;
import com.helix.risk.model.ModelDefs;
import com.helix.risk.model.ModuleSourceResolver;
import com.helix.risk.model.OptionResolver;
import com.helix.risk.model.Scorer;
import com.helix.risk.model.StandaloneScorer;
import com.helix.risk.model.VisibilityEvaluator;
import com.helix.risk.repo.AutoscoringRunRepository;
import com.helix.risk.repo.ModelAnswerRepository;
import com.helix.risk.repo.ModelInstanceRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * The configurable scoring-model engine. Resolves the right MODEL_DEFINITION for a
 * deal (jurisdiction/sector/segment), renders the typed questionnaire (with
 * visibility rules, master-driven options, iterative groups), captures answers,
 * validates min/max/mandatory constraints, and computes a deterministic weighted
 * composite -> band.
 *
 * <h2>Why the composite's provenance matters</h2>
 * <p>The composite is normally advisory. But a MODEL_DEFINITION flagged
 * {@code ratingModelOfRecord: true} promotes a CONFIRMED instance's composite to the
 * <b>authoritative grade</b> (see {@code RiskService.rate}). So on that path the composite
 * is credit-consequential, and the AI {@code /suggest} pre-fill must not be able to reach
 * it without a named human. Three mechanisms, in descending order of strength:</p>
 * <ol>
 *   <li><b>Structural.</b> {@code /suggest} writes an AI value as {@code source = "AI"}, and
 *       {@link AnswerSnapshot} routes such a row into its advisory {@code recommended}
 *       projection — never into the {@code scalar} map {@link Scorer},
 *       {@link VisibilityEvaluator} and {@link ConstraintValidator} read. An AI value
 *       therefore cannot score, cannot open or close a conditional question, and cannot
 *       satisfy a mandatory one. There is no call order that changes this, because there is
 *       no call that hands those evaluators the AI value.</li>
 *   <li><b>Structural.</b> While any scored, visible question still carries an unadopted
 *       recommendation the scorer <b>withholds the composite</b> ({@code 0} /
 *       {@link Scorer#BAND_HELD}). {@code RiskService.modelOfRecordInstance} requires a
 *       composite greater than zero, so such an instance cannot be the grade of record even
 *       if every check below were removed.</li>
 *   <li><b>Checks, at the human gate.</b> {@link #confirm} refuses with
 *       {@code forbiddenAutonomy} (403 — this is an autonomy boundary, not a bad request)
 *       while any recommendation is outstanding, and enforces segregation of duties: the
 *       human who ADOPTED a recommendation may not also sign the composite it feeds.</li>
 * </ol>
 * <p>The named human adopts via {@link #adopt} (or by answering the question), which
 * rewrites the row {@code HUMAN} with {@code adoptedBy} stamped — the one act by which a
 * recommendation ever reaches a figure — or rejects it via {@link #discard}.</p>
 */
@Service
public class ModelEngine {

    private static final List<String> GRADE_LADDER =
            List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    /** Max length of {@code model_answers.rationale} — an adoption note is truncated to fit. */
    private static final int RATIONALE_MAX = 600;

    private final ModelInstanceRepository instances;
    private final ModelAnswerRepository answers;
    private final ModelDefinitionClient definitions;
    private final OriginationClient origination;
    private final RatingRepository ratings;
    private final OptionResolver optionResolver;
    private final ModuleSourceResolver moduleSource;
    private final StandaloneScorer standaloneScorer;
    private final AnswerSnapshot snapshots;
    private final AiGovernanceClient governance;
    private final AuditService audit;
    private final AutoscoringRunRepository autoscoringRuns;
    private final ObjectMapper json;

    public ModelEngine(ModelInstanceRepository instances, ModelAnswerRepository answers,
                       ModelDefinitionClient definitions, OriginationClient origination,
                       RatingRepository ratings, OptionResolver optionResolver,
                       ModuleSourceResolver moduleSource, StandaloneScorer standaloneScorer,
                       AnswerSnapshot snapshots,
                       AiGovernanceClient governance, AuditService audit,
                       AutoscoringRunRepository autoscoringRuns, ObjectMapper json) {
        this.instances = instances;
        this.answers = answers;
        this.definitions = definitions;
        this.origination = origination;
        this.ratings = ratings;
        this.optionResolver = optionResolver;
        this.moduleSource = moduleSource;
        this.standaloneScorer = standaloneScorer;
        this.snapshots = snapshots;
        this.governance = governance;
        this.audit = audit;
        this.autoscoringRuns = autoscoringRuns;
        this.json = json;
    }

    // ============================================================ resolve / render

    /** Idempotent: returns the existing instance or resolves + creates one. */
    @Transactional
    public ModelInstance instance(String reference) {
        return instances.findByApplicationReference(reference).orElseGet(() -> resolveInternal(reference, null));
    }

    /**
     * Explicit (re)resolve — re-points the instance's pinned model + clears answers (in place).
     *
     * <p>REFUSED on a CONFIRMED instance (see {@link #refuseConfirmedUnwind}). Re-resolving deletes
     * every answer the confirmation was given against and returns the instance to DRAFT, which on a
     * {@code ratingModelOfRecord} definition drops the grade of record back to the scorecard — and
     * this endpoint takes no {@code X-Actor} at all, so there is no named human the unwind could be
     * recorded against. A sign-off is unwound by a named human or not at all.</p>
     */
    @Transactional
    public ModelView resolve(String reference, String sectorOverride) {
        refuseConfirmedUnwind(instances.findByApplicationReference(reference).orElse(null), reference,
                "re-resolving the model",
                "it deletes every answer the confirmation was given against, and this endpoint "
                        + "carries no X-Actor to record the unwind against");
        resolveInternal(reference, sectorOverride);
        return render(reference);
    }

    /**
     * Creates the instance, or re-resolves an existing one IN PLACE (updating the
     * pinned model + clearing answers). Updating in place avoids a delete+insert on
     * the same unique applicationReference within one transaction (SQLite would see
     * the old row at insert time and fail the unique constraint).
     */
    private ModelInstance resolveInternal(String reference, String sectorOverride) {
        CreditInputsDto in = origination.creditInputs(reference);
        if (in == null) throw ApiException.notFound("No credit inputs for " + reference);
        // The deal's own sector drives resolution; an explicit override (e.g. to preview a
        // sector-specific model) wins when supplied.
        String sector = sectorOverride != null && !sectorOverride.isBlank() ? sectorOverride : in.sector();
        ResolvedModel rm = definitions.resolve(in.jurisdiction(), sector, in.segment());
        ModelInstance wf = instances.findByApplicationReference(reference).orElseGet(ModelInstance::new);
        boolean reResolve = wf.getId() != null;
        if (reResolve) {
            answers.deleteAll(answers.findByInstanceIdOrderByIdAsc(wf.getId()));
        }
        wf.setApplicationReference(reference);
        wf.setModelKey(rm.recordKey());
        wf.setModelVersion(rm.version());
        wf.setJurisdiction(in.jurisdiction());
        wf.setSegment(in.segment());
        wf.setSector(sector);
        wf.setStatus("DRAFT");
        wf.setCompositeScore(0);
        wf.setCompositeBand(null);
        wf.setConfirmedBy(null);
        wf.setConfirmedAt(null);
        ModelInstance saved = instances.save(wf);
        audit.engine("MODEL_RESOLVED", "Application", reference,
                "Resolved scoring model " + rm.recordKey() + " v" + rm.version()
                        + " for " + in.jurisdiction() + "/" + in.segment(),
                Map.of("modelKey", rm.recordKey(), "version", rm.version(),
                        "jurisdiction", in.jurisdiction() == null ? "" : in.jurisdiction(),
                        "segment", in.segment() == null ? "" : in.segment()));
        return saved;
    }

    @Transactional
    public ModelView render(String reference) {
        ModelInstance wf = instance(reference);
        return build(wf, current(wf));
    }

    // ============================================================ answer (human or AI)

    @Transactional
    public ModelView answer(String reference, List<AnswerInput> inputs, String actorType, String actor) {
        ModelInstance wf = instance(reference);
        Resolved r = current(wf);
        ModelDefs.Def def = r.def();
        List<ModelAnswer> existing = answers.findByInstanceIdOrderByIdAsc(wf.getId());
        List<String> adoptedHere = new ArrayList<>();
        // A human value that DIFFERS from the Auto-scoring answer it replaces: still the disposer of
        // that recommendation for the SoD, but never presented as having adopted it.
        Map<String, Map<String, Object>> overridden = new LinkedHashMap<>();
        boolean changed = false;
        for (AnswerInput a : inputs == null ? List.<AnswerInput>of() : inputs) {
            if (a.questionKey() == null) continue;
            ModelDefs.Question q = def.question(a.questionKey());
            if (q == null) throw ApiException.badRequest("Unknown question '" + a.questionKey() + "'");
            // human entry — no system rationale; an adoption keeps the recommendation's own.
            Write w = upsert(wf, existing, def, q, a, actorType, actor, null, null, null, overridden);
            if (w == Write.ADOPTED) adoptedHere.add(q.key());
            if (w == Write.WRITTEN || w == Write.ADOPTED || w == Write.CLEARED) changed = true;
        }
        // ONLY when this call actually wrote something. The loop above can legitimately write
        // nothing — an empty or absent `answers` list, or every entry carrying a null questionKey —
        // and calling toDraft unconditionally made `POST /model/answer {"answers":[]}` on a
        // CONFIRMED instance clear the sign-off, drop the grade of record back to the scorecard,
        // and stamp a HUMAN MODEL_CONFIRMATION_WITHDRAWN whose summary says the actor "answered a
        // question on it" when they answered nothing. That is both halves of what this round exists
        // to prevent at once: a silent movement of the grade of record, and an append-only trail
        // asserting a named-human act that did not happen. A no-op request must be a no-op.
        if (changed) {
            // requireNamedHuman HERE as well as on the header, at the choke point rather than at
            // the door: withdrawing a sign-off is a named-human act, and this is the only mutating
            // path in the engine that could previously reach it with a defaulted actor. The
            // refuseConfirmedUnwind javadoc rejects /suggest for exactly this reason, so applying
            // the rule to one door and not the other was the diff contradicting itself.
            if ("CONFIRMED".equals(wf.getStatus())) {
                requireNamedHuman(actor, "withdraw the confirmation on " + reference
                        + " by answering a question on it");
            }
            // Before the recompute, so the withdrawal event can quote the composite that was SIGNED
            // rather than the one this answer just produced.
            toDraft(wf, reference, actor, "answered a question on it");
        }
        recompute(wf, def);
        instances.save(wf);
        // Answering OVER an outstanding recommendation IS an adoption, whichever endpoint was used.
        // Stamping it here as well as in adopt() is what stops the adoption — and so the
        // confirm-time segregation of duties that depends on it — being laundered by a caller who
        // prefers the plain answer endpoint. (The other direction, emptying such a slot, is refused
        // outright and has to go through discard() with a reason.)
        if (!adoptedHere.isEmpty()) {
            auditAdoption(actor, reference, wf, adoptedHere, "answered directly over the recommended value",
                    overridden);
        }
        return build(wf, r);
    }

    // ============================================================ suggest (AI advisory, governed)

    /** The refusal wording on a CONFIRMED instance — one text for every suggest path. */
    private static final String AUTO_SCORE = "auto-scoring the model";
    private static final String AUTO_SCORE_WHY = "it re-populates machine-sourced rows, which /confirm then "
            + "refuses until a named human has adopted or discarded each one";

    /**
     * What {@code /model/suggest} is about to act on, read in a short transaction BEFORE the
     * Auto-scoring module is asked anything (module step 3a): the instance (created if absent) and its
     * selector. A CONFIRMED instance is refused here (409), with the legacy path's exact message, so a
     * signed composite never costs a module call.
     */
    public record SuggestTarget(Long instanceId, String modelKey, int modelVersion, String jurisdiction,
                                String sector, String segment) { }

    @Transactional
    public SuggestTarget suggestTarget(String reference) {
        ModelInstance wf = instance(reference);
        refuseConfirmedUnwind(wf, reference, AUTO_SCORE, AUTO_SCORE_WHY);
        return new SuggestTarget(wf.getId(), wf.getModelKey(), wf.getModelVersion(), wf.getJurisdiction(),
                wf.getSector(), wf.getSegment());
    }

    /** The target's selector resolved to its active definition. HTTP: call it outside a transaction. */
    public ResolvedModel resolveDefinition(SuggestTarget target) {
        return definitions.resolve(target.jurisdiction(), target.sector(), target.segment());
    }

    /**
     * Produces the governed pre-fill with NO Auto-scoring map in play — the behaviour before module step
     * 3a, byte for byte. Module-sourced parameters are pulled from the deal's own live datapoints and
     * land as real {@code SYSTEM} answers (a deterministic copy of an authoritative figure). Standalone
     * judgmental parameters are RECOMMENDED: they land as {@code HEURISTIC} rows (a Java heuristic, not
     * a model call), which {@link AnswerSnapshot} keeps out of the answer set entirely, so this call
     * cannot move the composite on its own — it withholds it instead. The controller's path is
     * {@code AutoscoringAnswerService.suggest}, which asks Auto-scoring first and lands here through
     * {@link #suggest(String, String, CreditInputsDto, ResolvedModel, AutoscoringAnswers, SuggestTarget)}.
     */
    @Transactional
    public ModelView suggest(String reference, String actor) {
        ModelInstance wf = instance(reference);
        CreditInputsDto in = origination.creditInputs(reference);
        if (in == null) throw ApiException.notFound("No credit inputs for " + reference);
        // The off-switch: the AI pre-fill is a governed capability (jurisdiction-overridable).
        governance.enforce(AiCapability.MODEL_SCORING, in.jurisdiction());
        // ...and the one-way door on a signed composite. Auto-score used to set the instance back to
        // DRAFT unconditionally, so running it on a CONFIRMED ratingModelOfRecord instance unwound
        // the confirmation and the next /rate quietly dropped the authoritative grade from the model
        // of record to the scorecard — no warning, no refusal, and a screen that reported "auto-scored"
        // while the grade of record moved underneath it. See refuseConfirmedUnwind for why THIS call
        // refuses rather than recording the unwind: it is the one mutating path with no named human
        // behind it.
        refuseConfirmedUnwind(wf, reference, AUTO_SCORE, AUTO_SCORE_WHY);
        ResolvedModel rm = definitions.resolve(wf.getJurisdiction(), wf.getSector(), wf.getSegment());
        return doSuggest(wf, reference, actor, in, rm, AutoscoringAnswers.notMapped(rm.recordKey(), rm.version()));
    }

    /**
     * The step-3a pre-fill: {@code answers} are what Auto-scoring said about the mapped questions (or why
     * it was not asked), obtained BEFORE this transaction by {@code AutoscoringAnswerService}, so no
     * database connection is held while the module works. {@code in} and {@code rm} were read there too
     * and are not fetched again. Only database state is re-checked here: a confirmation that landed in
     * between is refused (409), and an instance re-resolved in between demotes every Auto-scoring answer
     * to the built-in fallback with reason MODEL_CHANGED — they were asked about a different question set.
     */
    @Transactional
    public ModelView suggest(String reference, String actor, CreditInputsDto in, ResolvedModel rm,
                             AutoscoringAnswers answersIn, SuggestTarget target) {
        ModelInstance wf = instance(reference);
        refuseConfirmedUnwind(wf, reference, AUTO_SCORE, AUTO_SCORE_WHY);
        AutoscoringAnswers as = answersIn;
        boolean selectorMoved = target != null && (!Objects.equals(wf.getId(), target.instanceId())
                || !Objects.equals(wf.getJurisdiction(), target.jurisdiction())
                || !Objects.equals(wf.getSector(), target.sector())
                || !Objects.equals(wf.getSegment(), target.segment()));
        if (selectorMoved) {
            // Rare: a /resolve landed while the module was answering. The definition is read again
            // (the legacy path's in-transaction read) and the answers are not used.
            rm = definitions.resolve(wf.getJurisdiction(), wf.getSector(), wf.getSegment());
        }
        if (selectorMoved || !Objects.equals(as.modelKey(), rm.recordKey()) || as.modelVersion() != rm.version()) {
            as = as.notConsulted(AutoscoringAnswers.reason(AutoscoringAnswers.Reason.MODEL_CHANGED,
                    "the scoring model changed while Auto-scoring was answering; run Auto-score again"));
        }
        return doSuggest(wf, reference, actor, in, rm, as);
    }

    private ModelView doSuggest(ModelInstance wf, String reference, String actor, CreditInputsDto in,
                                ResolvedModel rm, AutoscoringAnswers as) {
        Resolved r = new Resolved(rm.version(), ModelDefs.parse(rm.payload()));
        ModelDefs.Def def = r.def();
        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        double gradeStrength = gradeStrength(rating == null ? null : rating.getFinalGrade());

        // The run row first, so every recommendation it explains can point at it.
        AutoscoringRun run = as.recordable() ? autoscoringRuns.save(newRun(wf, reference, actor, rm, as)) : null;
        Long runId = run == null ? null : run.getId();

        List<ModelAnswer> existing = answers.findByInstanceIdOrderByIdAsc(wf.getId());
        int moduleFilled = 0, standaloneRecommended = 0, autoscoringRecommended = 0, humanPreserved = 0;
        int fromModel = 0;
        Map<String, Object> questionSnapshot = new LinkedHashMap<>();
        Map<String, String> fallbacks = new LinkedHashMap<>();
        List<String> answered = new ArrayList<>();
        for (ModelDefs.Section s : def.sections()) {
            for (ModelDefs.Question q : s.questions()) {
                if (q.iterative() || !q.scored()) continue;
                ModelDefs.Source src = q.source();
                if (src != null && src.isModule()) {
                    // Sourced from another CPS module/screen — pull the live datapoint.
                    String value = moduleSource.resolve(src.ref(), in, rating);
                    if (value == null) continue;
                    if (q.dropdown() && !matchesAnOption(q, value)) continue;   // categorical mismatch — skip
                    // A module refresh overwrites whatever sits in the slot, human value included:
                    // the datapoint's owner is the module that computes it (see refusesHumanOwned).
                    if (upsert(wf, existing, def, q, new AnswerInput(q.key(), null, null, value),
                            AnswerSnapshot.SOURCE_SYSTEM, null, "Sourced from " + src.ref())
                            == Write.WRITTEN) {
                        moduleFilled++;
                    }
                    continue;
                }
                // STANDALONE — not fed by another module. Auto-scoring answers it where the governed
                // AUTOSCORING_MAP maps it and the module gave an answer; the built-in heuristic is the
                // labelled fallback everywhere else (null outcome = no map in play: the legacy path).
                AutoscoringAnswers.Outcome o = as.outcome(q.key());
                if (o != null && o.autoscoring()) {
                    String label = q.dropdown() ? optionLabel(q, o.value()) : null;
                    if (label != null) {
                        // AUTOSCORING: a RECOMMENDATION (AnswerSnapshot.isRecommendation), held out of the
                        // composite until a named human adopts it. Whether a model produced it is the
                        // module run's own record, carried on the run row and on the answer.
                        Write w = upsert(wf, existing, def, q, new AnswerInput(q.key(), null, null, label),
                                AnswerSnapshot.SOURCE_AUTOSCORING, null, autoscoringRationale(as, o, label),
                                AnswerSnapshot.ORIGIN_AUTOSCORING, runId, null);
                        if (w == Write.WRITTEN) {
                            autoscoringRecommended++;
                            answered.add(q.key());
                            if (o.answer().modelCalled()) fromModel++;
                        } else if (w == Write.REFUSED_HUMAN_OWNED) {
                            humanPreserved++;
                        }
                        questionSnapshot.put(q.key(), autoscoringEntry(as, o, label, w));
                        continue;
                    }
                    o = o.asBuiltIn(AutoscoringAnswers.Reason.OPTION_UNMAPPED,
                            "'" + o.value() + "' is not among this question's options");
                }
                StandaloneScorer.Recommendation rec = standaloneScorer.recommend(q, in, gradeStrength);
                String value = q.dropdown() ? closestOption(q, rec.score()) : null;
                if (value != null) {
                    // HEURISTIC, not AI: StandaloneScorer is a deterministic Java function
                    // over the deal's own figures — no model is called — so neither the screen,
                    // the API nor the trail may call this an AI answer. It is still a
                    // RECOMMENDATION (AnswerSnapshot.isRecommendation covers every machine
                    // provenance), so it stays out of the scored set and withholds the
                    // composite until a named human adopts it: nobody proposed this value.
                    // Where a map is in play it is the LABELLED FALLBACK: the rationale opens with the
                    // reason code, and the full reason is on the run's frozen snapshot.
                    String rationale = o == null ? rec.rationale()
                            : prefixKeepingTail("Built-in fallback (" + o.reasonCode() + "): ", rec.rationale());
                    Write w = upsert(wf, existing, def, q, new AnswerInput(q.key(), null, null, value),
                            AnswerSnapshot.SOURCE_HEURISTIC, null, rationale,
                            AnswerSnapshot.ORIGIN_BUILT_IN, o == null ? null : runId, null);
                    if (w == Write.REFUSED_HUMAN_OWNED) humanPreserved++;
                    else if (w == Write.WRITTEN) standaloneRecommended++;
                    if (o != null) {
                        fallbacks.put(q.key(), o.reason());
                        questionSnapshot.put(q.key(), builtInEntry(o, value, w));
                    }
                }
            }
        }
        if (run != null) {
            freeze(run, as, rm, questionSnapshot, fromModel);
        }
        recompute(wf, def);
        // Already DRAFT: refuseConfirmedUnwind above guarantees this call never reaches a CONFIRMED
        // instance, so this is an assertion of the state rather than a transition out of one.
        wf.setStatus("DRAFT");
        instances.save(wf);
        ModelView view = build(wf, r);
        if (run != null) auditAutoscoringRun(reference, run, as, answered, fallbacks);
        // ATTRIBUTION: MODEL_SUGGESTED is CPS's OWN act — reading module datapoints verbatim, scoring
        // standalone parameters with StandaloneScorer, and writing the Auto-scoring module's answers
        // as recommendations. None of that calls a model, so it is SYSTEM/engine on every path,
        // including a live-model Auto-scoring run: that run's attribution is AUTOSCORING_ANSWERS_
        // RECEIVED's, stamped from the module's own record. Note what this does NOT soften: every
        // recommendation is still held out of the answer set and the composite is still WITHHELD
        // until a named human adopts each one.
        String composite = view.compositeHeld()
                ? "HELD pending human adoption of " + view.heldQuestions().size() + " recommendation(s)"
                : "%s (%.1f)".formatted(view.compositeBand(), view.compositeScore());
        String grade = rating == null ? "n/a" : rating.getFinalGrade();
        String summary = run == null
                ? ("Auto-scored deterministically: %d module-sourced answer(s) + %d heuristic "
                        + "recommendation(s), %d human answer(s) preserved; composite %s — "
                        + "authoritative grade %s unchanged. No model call.")
                        .formatted(moduleFilled, standaloneRecommended, humanPreserved, composite, grade)
                : ("Auto-scored: %d module-sourced answer(s) + %d Auto-scoring recommendation(s) + %d "
                        + "built-in heuristic recommendation(s), %d human answer(s) preserved; composite %s — "
                        + "authoritative grade %s unchanged. Auto-scoring run #%d %s. This step itself is "
                        + "deterministic.")
                        .formatted(moduleFilled, autoscoringRecommended, standaloneRecommended, humanPreserved,
                                composite, grade, run.getId(), runPhrase(run, as));
        Map<String, Object> detail = suggestDetail(view, moduleFilled, standaloneRecommended, humanPreserved);
        if (run != null) {
            detail.put("engine", autoscoringRecommended == 0 ? "standalone-heuristic-scoring"
                    : standaloneRecommended == 0 ? "autoscoring" : "autoscoring+standalone-heuristic-scoring");
            detail.put("autoscoringRecommended", autoscoringRecommended);
            Map<String, Object> a = new LinkedHashMap<>();
            a.put("consulted", as.status() == AutoscoringAnswers.Status.CONSULTED);
            a.put("status", as.status().name());
            a.put("runId", run.getId());
            a.put("moduleCaseId", nz(run.getModuleCaseId()));
            a.put("moduleAssessmentRunId", nz(run.getModuleAssessmentRunId()));
            a.put("modelCalled", run.isModelCalled());
            a.put("replayed", run.isReplayed());
            a.put("recommendationsFromModel", fromModel);
            a.put("assessmentClient", nz(run.getAssessmentClient()));
            a.put("mapRecordKey", nz(run.getMapRecordKey()));
            a.put("mapVersion", run.getMapVersion());
            a.put("snapshotSha256", nz(run.getSnapshotSha256()));
            detail.put("autoscoring", a);
            detail.put("builtInFallbacks", fallbacks);
        }
        audit.engine("MODEL_SUGGESTED", "Application", reference, summary, detail);
        return view;
    }

    /**
     * The MODEL_SUGGESTED detail. A LinkedHashMap rather than {@code Map.of}, which caps at ten
     * pairs — and silently so, by failing to compile only once the eleventh is added, which is a
     * poor place to discover that a governance field had to be dropped to fit.
     */
    private static Map<String, Object> suggestDetail(ModelView view, int moduleFilled,
                                                     int standaloneRecommended, int humanPreserved) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("engine", "standalone-heuristic-scoring");
        d.put("modelCall", false);
        // The governed capability that AUTHORISED this call, so the event can still be joined back
        // to the AI_GOVERNANCE master that permitted it. The call is gated on MODEL_SCORING, and
        // switching the stamp from audit.ai to audit.engine must not cost that link: "no model was
        // called" and "this ran under the capability that may call one" are both true, and both
        // needed — without the key, an auditor can no longer tell which governed capability a
        // SYSTEM-stamped event ran under.
        d.put("capability", AiCapability.MODEL_SCORING.name());
        d.put("moduleFilled", moduleFilled);
        d.put("standaloneRecommended", standaloneRecommended);
        d.put("humanAnswersPreserved", humanPreserved);
        d.put("composite", view.compositeScore());
        d.put("band", view.compositeBand());
        d.put("compositeHeld", view.compositeHeld());
        d.put("heldQuestions", view.heldQuestions());
        d.put("advisory", true);
        return d;
    }

    // ------------------------------------------------------------------ Auto-scoring (step 3a)

    /** A new run row, before any recommendation is written (so each can point at it). */
    private static AutoscoringRun newRun(ModelInstance wf, String reference, String actor, ResolvedModel rm,
                                         AutoscoringAnswers as) {
        AutoscoringRun run = new AutoscoringRun();
        run.setApplicationReference(reference);
        run.setInstanceId(wf.getId());
        run.setModelKey(rm.recordKey());
        run.setModelVersion(rm.version());
        if (as.map() != null) {
            run.setMapRecordKey(as.map().recordKey());
            run.setMapVersion(as.map().version());
            run.setMapJurisdiction(as.map().jurisdiction());
            run.setModuleModelCode(as.map().moduleModel());
        }
        AutoscoringAnswers.ModuleRun m = as.run();
        if (m != null) {
            run.setModuleCaseId(m.caseId());
            run.setModuleAssessmentRunId(m.assessmentRunId());
            run.setModuleExtractionRunId(m.extractionRunId());
            run.setAssessmentClient(m.assessmentClient());
            run.setModelCalled(m.modelCalled());
            run.setReplayed(m.replayed());
        }
        run.setStatus(as.status().name());
        run.setFallbackReason(as.runReason() == null ? null
                : as.runReason().length() <= 600 ? as.runReason() : as.runReason().substring(0, 599) + "…");
        run.setPackageSha256(as.packageSha256());
        run.setRequestedBy(actor);
        run.setAdvisory(true);
        return run;
    }

    /**
     * Freezes CPS's own copy of what the module said, hashed — the exact string the hash covers is the
     * string stored. Written once, in the same transaction as the rows it explains; nothing updates it.
     */
    private void freeze(AutoscoringRun run, AutoscoringAnswers as, ResolvedModel rm,
                        Map<String, Object> questions, int fromModel) {
        Map<String, Object> s = new LinkedHashMap<>();
        AutoscoringAnswers.ModuleRun m = as.run();
        s.put("status", as.status().name());
        s.put("runReason", as.runReason());
        s.put("modelKey", rm.recordKey());
        s.put("modelVersion", rm.version());
        s.put("mapRecordKey", as.map() == null ? null : as.map().recordKey());
        s.put("mapVersion", as.map() == null ? null : as.map().version());
        s.put("mapJurisdiction", as.map() == null ? null : as.map().jurisdiction());
        s.put("moduleModelCode", as.map() == null ? null : as.map().moduleModel());
        s.put("moduleCaseId", m == null ? null : m.caseId());
        s.put("moduleAssessmentRunId", m == null ? null : m.assessmentRunId());
        s.put("moduleExtractionRunId", m == null ? null : m.extractionRunId());
        s.put("moduleModelVersion", m == null ? null : m.moduleModelVersion());
        s.put("moduleConfigHash", m == null ? null : m.moduleConfigHash());
        s.put("assessmentClient", m == null ? null : m.assessmentClient());
        s.put("clientCallsAModel", m == null ? null : m.clientCallsAModel());
        s.put("modelCalled", m != null && m.modelCalled());
        s.put("replayed", m != null && m.replayed());
        s.put("packageSha256", as.packageSha256());
        s.put("extraction", m == null ? null : m.extraction());
        s.put("documentsSent", as.documentsSent());
        s.put("documentsWithheld", as.documentsWithheld());
        s.put("ineligibleMappings", as.ineligible());
        s.put("questions", questions);
        String body;
        try {
            body = json.writeValueAsString(s);
        } catch (Exception e) {
            throw new IllegalStateException("could not serialise the Auto-scoring snapshot", e);
        }
        int answered = 0, fallback = 0;
        for (Object v : questions.values()) {
            if (v instanceof Map<?, ?> q && "AUTOSCORING".equals(q.get("outcome"))) answered++;
            else fallback++;
        }
        run.setSnapshot(body);
        run.setSnapshotSha256(sha256(body));
        run.setAnsweredCount(answered);
        run.setFallbackCount(fallback);
        run.setRecommendationsFromModel(fromModel);
        autoscoringRuns.save(run);
    }

    private static Map<String, Object> autoscoringEntry(AutoscoringAnswers as, AutoscoringAnswers.Outcome o,
                                                        String label, Write w) {
        AutoscoringAnswers.ModuleAnswer a = o.answer();
        Map<String, Object> e = new LinkedHashMap<>();
        e.put("parameter", o.mapping().parameter());
        e.put("outcome", "AUTOSCORING");
        e.put("write", w.name());
        e.put("fallbackReason", null);
        e.put("moduleState", a.state());
        e.put("moduleOption", a.optionCode());
        e.put("moduleOptionDescription", a.optionDescription());
        e.put("mappedValue", label);
        e.put("confidence", a.confidence());
        e.put("modelCalled", a.modelCalled());
        e.put("rationale", a.rationale());
        e.put("citations", a.citations());
        e.put("failures", a.failures());
        e.put("reviewReasons", a.reviewReasons());
        return e;
    }

    private static Map<String, Object> builtInEntry(AutoscoringAnswers.Outcome o, String value, Write w) {
        AutoscoringAnswers.ModuleAnswer a = o.answer();
        Map<String, Object> e = new LinkedHashMap<>();
        e.put("parameter", o.mapping() == null ? null : o.mapping().parameter());
        e.put("outcome", "BUILT_IN");
        e.put("write", w.name());
        e.put("fallbackReason", o.reason());
        e.put("moduleState", a == null ? null : a.state());
        e.put("moduleOption", a == null ? null : a.optionCode());
        e.put("moduleOptionDescription", a == null ? null : a.optionDescription());
        e.put("mappedValue", null);
        e.put("recommendedValue", value);
        e.put("confidence", a == null ? null : a.confidence());
        e.put("modelCalled", false);
        e.put("rationale", a == null ? null : a.rationale());
        e.put("citations", a == null ? List.of() : a.citations());
        e.put("failures", a == null ? List.of() : a.failures());
        e.put("reviewReasons", a == null ? List.of() : a.reviewReasons());
        return e;
    }

    /** The AUTOSCORING row's rationale: what the module answered, from what, and whether a model did. */
    private static String autoscoringRationale(AutoscoringAnswers as, AutoscoringAnswers.Outcome o, String label) {
        AutoscoringAnswers.ModuleAnswer a = o.answer();
        AutoscoringAnswers.ModuleRun m = as.run();
        long verified = a.citations() == null ? 0
                : a.citations().stream().filter(c -> Boolean.TRUE.equals(c.get("quoteVerified"))).count();
        String who = a.modelCalled() ? "model-assessed"
                : "no model called by the module's " + (m == null ? "?" : m.assessmentClient()) + " client";
        return truncate("Auto-scoring " + (as.map() == null ? "" : as.map().moduleModel()) + " · "
                + o.mapping().parameter() + " -> " + a.optionCode()
                + (a.optionDescription() == null ? "" : " (" + a.optionDescription() + ")") + " -> '" + label
                + "' · confidence " + (a.confidence() == null ? "n/a" : a.confidence()) + " · " + verified
                + " verified citation(s) · module case " + (m == null ? "?" : m.caseId()) + " run "
                + (m == null ? "?" : m.assessmentRunId()) + " · " + who
                + (a.rationale() == null || a.rationale().isBlank() ? "" : " — " + a.rationale()));
    }

    private static String runPhrase(AutoscoringRun run, AutoscoringAnswers as) {
        if (as.status() != AutoscoringAnswers.Status.CONSULTED) {
            return "did not use the module (" + run.getFallbackReason() + ")";
        }
        String who = run.isModelCalled()
                ? (run.isReplayed() ? "a replay of a model-assessed module run" : "model-assessed by the module")
                : "the module's " + run.getAssessmentClient() + " client called no model";
        return "answered on module case " + run.getModuleCaseId() + " run " + run.getModuleAssessmentRunId()
                + " (" + who + ")";
    }

    /**
     * AUTOSCORING_ANSWERS_RECEIVED (the module answered) or AUTOSCORING_UNAVAILABLE (it could not). The
     * first is AI only when the module's OWN run called a model on THIS request — a replay acts on no
     * model now, so it is SYSTEM with {@code replayedFromModelRun} on the detail. The second is SYSTEM
     * always: nothing answered, and the built-in heuristic is the labelled fallback.
     */
    private void auditAutoscoringRun(String reference, AutoscoringRun run, AutoscoringAnswers as,
                                     List<String> answered, Map<String, String> fallbacks) {
        AutoscoringAnswers.Status st = as.status();
        if (st == AutoscoringAnswers.Status.CONSULTED) {
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("runId", run.getId());
            d.put("moduleCaseId", nz(run.getModuleCaseId()));
            d.put("moduleAssessmentRunId", nz(run.getModuleAssessmentRunId()));
            d.put("moduleExtractionRunId", nz(run.getModuleExtractionRunId()));
            d.put("assessmentClient", nz(run.getAssessmentClient()));
            d.put("moduleRunModelCalled", run.isModelCalled());
            d.put("replayed", run.isReplayed());
            d.put("replayedFromModelRun", run.isReplayed() && run.isModelCalled());
            d.put("answered", answered);
            d.put("recommendationsFromModel", run.getRecommendationsFromModel());
            d.put("fallbacks", fallbacks);
            d.put("snapshotSha256", nz(run.getSnapshotSha256()));
            d.put("packageSha256", nz(run.getPackageSha256()));
            d.put("mapRecordKey", nz(run.getMapRecordKey()));
            d.put("mapVersion", run.getMapVersion());
            d.put("documentsSent", as.documentsSent().size());
            d.put("documentsWithheld", as.documentsWithheld().size());
            d.put("advisory", true);
            boolean modelActedNow = run.isModelCalled() && !run.isReplayed();
            audit.advisory(modelActedNow, AiCapability.MODEL_SCORING.key(), "AUTOSCORING_ANSWERS_RECEIVED",
                    "Application", reference,
                    ("Auto-scoring answered %d of %d mapped question(s) on %s (module case %s, run %s%s); %d "
                            + "fall back to the built-in heuristic — advisory until a named human adopts each")
                            .formatted(run.getAnsweredCount(), as.questions().size(), run.getModelKey(),
                                    run.getModuleCaseId(), run.getModuleAssessmentRunId(),
                                    run.isReplayed() ? ", replayed" : "", fallbacks.size()),
                    d);
        } else if (st == AutoscoringAnswers.Status.UNREACHABLE || st == AutoscoringAnswers.Status.TIMEOUT
                || st == AutoscoringAnswers.Status.REFUSED) {
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("runId", run.getId());
            d.put("status", st.name());
            d.put("reason", nz(run.getFallbackReason()));
            d.put("fallback", "BUILT_IN");
            d.put("modelCall", false);
            d.put("capability", AiCapability.MODEL_SCORING.name());
            d.put("mapRecordKey", nz(run.getMapRecordKey()));
            d.put("fallbacks", fallbacks);
            audit.engine("AUTOSCORING_UNAVAILABLE", "Application", reference,
                    "Auto-scoring could not answer " + run.getModelKey() + " (" + st.name() + "): the built-in "
                            + "heuristic recommended every mapped question instead, labelled BUILT_IN — "
                            + run.getFallbackReason(), d);
        }
    }

    /** The question's own option label matching {@code value} (case-insensitive), or null. */
    private String optionLabel(ModelDefs.Question q, String value) {
        for (ModelDefs.Option o : optionResolver.resolve(q)) {
            if (o.label().equalsIgnoreCase(value)) return o.label();
        }
        return null;
    }

    /**
     * {@code prefix + text}, cut to fit WITHOUT losing the text's closing honesty clause ("deterministic
     * heuristic, no model was called; advisory only"): the middle is shortened, never the end.
     */
    private static String prefixKeepingTail(String prefix, String text) {
        String whole = prefix + text;
        if (whole.length() <= RATIONALE_MAX) return whole;
        int t = text.lastIndexOf("deterministic heuristic");
        String tail = t >= 0 ? text.substring(Math.max(0, t - 3)) : text.substring(Math.max(0, text.length() - 160));
        int room = RATIONALE_MAX - prefix.length() - tail.length() - 1;
        if (room <= 0) return truncate(whole);
        return prefix + text.substring(0, Math.min(room, text.length())) + "…" + tail;
    }

    private static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static Object nz(String s) {
        return s == null ? "" : s;
    }

    /** The option whose score is nearest the recommended 0-100 (for standalone dropdown scoring). */
    private String closestOption(ModelDefs.Question q, double recScore) {
        ModelDefs.Option best = null;
        double bestDist = Double.MAX_VALUE;
        for (ModelDefs.Option o : optionResolver.resolve(q)) {
            double d = Math.abs(o.score() - recScore);
            if (d < bestDist) { bestDist = d; best = o; }
        }
        return best == null ? null : best.label();
    }

    private boolean matchesAnOption(ModelDefs.Question q, String value) {
        for (ModelDefs.Option o : optionResolver.resolve(q)) {
            if (o.label().equalsIgnoreCase(value)) return true;
        }
        return false;
    }

    // ============================================ adopt / discard (the named-human gate)

    /**
     * THE HUMAN GATE on the AI pre-fill: a named human takes ownership of one or more
     * recommendations, which rewrites each row {@code HUMAN} with {@code adoptedBy} stamped and
     * lets it enter the answer set (and so the composite). An empty/absent {@code questionKeys}
     * adopts every outstanding recommendation. Reverts the instance to DRAFT via {@link #toDraft},
     * which — if that UNWINDS a confirmation — clears the sign-off and records
     * {@code MODEL_CONFIRMATION_WITHDRAWN} against this named human, exactly as any
     * other answer does, so a previously-signed composite is never silently moved.
     *
     * <p>A recommendation whose question the model no longer defines is SKIPPED and reported rather
     * than thrown on — the same shape the questionnaire's batch confirm uses, and for the same
     * reason: a caller adopting "everything outstanding" must not have its valid adoptions undone
     * by one stale key it can do nothing about. Such a key is cleared with {@link #discard}.</p>
     */
    @Transactional
    public ModelView adopt(String reference, List<String> questionKeys, String actor) {
        requireNamedHuman(actor, "adopt a model recommendation");
        ModelInstance wf = instance(reference);
        Resolved r = current(wf);
        ModelDefs.Def def = r.def();
        List<ModelAnswer> existing = answers.findByInstanceIdOrderByIdAsc(wf.getId());
        List<ModelAnswer> targets = recommendationTargets(reference, existing, questionKeys);
        List<String> adopted = new ArrayList<>();
        List<String> undefined = new ArrayList<>();
        for (ModelAnswer a : targets) {
            ModelDefs.Question q = def.question(a.getQuestionKey());
            if (q == null) {
                undefined.add(a.getQuestionKey());
                continue;
            }
            upsert(wf, existing, def, q,
                    new AnswerInput(q.key(), a.getItemIndex(), a.getItemFieldKey(), a.getValueText()),
                    AnswerSnapshot.SOURCE_HUMAN, actor, null);
            adopted.add(q.key());
        }
        if (adopted.isEmpty()) {
            // Every target was stale. Saying so beats reporting a successful adoption of nothing.
            throw ApiException.conflict("The model no longer defines " + String.join(", ", undefined)
                    + " — re-resolve the model, or discard the recommendation(s) with a reason");
        }
        toDraft(wf, reference, actor, "adopted a machine recommendation on it");
        recompute(wf, def);
        instances.save(wf);
        ModelView view = build(wf, r);
        auditAdoption(actor, reference, wf, adopted, "adopted the recommended value");
        if (!undefined.isEmpty()) {
            audit.human(actor, "MODEL_RECOMMENDATION_SKIPPED", "Application", reference,
                    ("%d recommendation(s) on %s were left outstanding because the model no longer "
                            + "defines them [%s] — discard them to clear the confirm gate")
                            .formatted(undefined.size(), wf.getModelKey(), String.join(", ", undefined)),
                    Map.of("modelKey", wf.getModelKey(), "questionKeys", undefined,
                            "instanceId", wf.getId()));
        }
        return view;
    }

    /**
     * Reject one or more recommendations with a mandatory reason. The VALUES are removed, so the
     * questions read UNANSWERED again — a discarded recommendation leaves no value behind, which
     * is the only honest outcome (a rejected machine value must not linger as an answer) — but the
     * ROWS are kept, value-less, stamped with {@code disposedBy}.
     *
     * <p>That is the difference between this gate working and merely appearing to. Deleting the
     * row erases the fact that a machine ever proposed a value for the question, and the actor who
     * rejected it can then re-type the machine's own number as their own answer and confirm the
     * composite alone: the grade of record moves on the machine's figure with no second human. The
     * surviving stamp is what {@link #confirm} reads to refuse that, and it binds the rejecter
     * exactly as {@code adoptedBy} binds the adopter — because taking a machine's number and
     * throwing it away in favour of your own are the same act for this purpose. Each makes you the
     * maker for a slot the machine spoke to first.</p>
     *
     * <p>Reaches LIVE recommendations only. An adopted row is not a target (deleting its stamp is
     * the same hole), and neither is a row already disposed of (re-disposing would move the stamp
     * onto a second actor and hand the first a clean confirm). A disposed row a re-suggest has
     * REFILLED holds a live recommendation again and is a target; its earlier discarder is retired
     * to {@code priorDisposers} rather than overwritten, for the same reason.</p>
     */
    @Transactional
    public ModelView discard(String reference, List<String> questionKeys, String reason, String actor) {
        requireNamedHuman(actor, "discard a model recommendation");
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A reason is mandatory to discard a model recommendation");
        }
        ModelInstance wf = instance(reference);
        Resolved r = current(wf);
        ModelDefs.Def def = r.def();
        List<ModelAnswer> existing = answers.findByInstanceIdOrderByIdAsc(wf.getId());
        List<ModelAnswer> targets = recommendationTargets(reference, existing, questionKeys);
        List<String> discarded = new ArrayList<>();
        for (ModelAnswer a : targets) {
            discarded.add(a.getQuestionKey());
            // The row SURVIVES its own rejection, value-less and stamped. It must: deleting it
            // would destroy the only record that a machine proposed a value here, and one actor
            // could then discard, re-type the machine's number as their own answer and confirm the
            // composite alone. AnswerSnapshot reads a value-less row as an ABSENT answer, so the
            // question reads unanswered to every deterministic evaluator exactly as a deleted row
            // did -- a rejected machine value leaves no value behind, which is the honest outcome
            // -- while the accountability for rejecting it stays on the row.
            //
            // A re-suggest can have refilled a row an EARLIER human already discarded, so the row
            // may carry a disposedBy that is not this actor's. It is retired to priorDisposers, not
            // overwritten: dropping it let the first discarder type the machine's own value and
            // confirm alone once a second human had discarded the refill.
            a.setValueText(null);
            a.setValueNum(null);
            retainDisposer(a, a.getDisposedBy(), actor);
            a.setDisposedBy(actor);
            a.setRationale(truncate("DISCARDED by " + actor + ": " + reason));
            answers.save(a);
        }
        toDraft(wf, reference, actor, "discarded a machine recommendation on it");
        recompute(wf, def);
        instances.save(wf);
        ModelView view = build(wf, r);
        auditDiscard(actor, reference, wf, discarded, reason);
        return view;
    }

    /**
     * The AI-provenance rows named by {@code questionKeys}, or all of them.
     *
     * <p>An ADOPTED row is never a target, for either gate. {@link #adopt} must not re-target one,
     * or a second actor could "adopt" the first actor's row, move {@code adoptedBy} onto themselves
     * and hand the original adopter a clean confirm; {@link #discard} must not, or deleting the row
     * would erase the stamp outright. Both are the same maker-checker pair the stamp exists to keep
     * apart.</p>
     *
     * <p>Collected into a NEW list before any caller mutates {@code existing}, and de-duplicated by
     * row identity: an ITERATIVE question legitimately has several rows under one key (so naming
     * that key must take all of them), while a key repeated in the request must not make one row
     * count twice in the audited total.</p>
     */
    private List<ModelAnswer> recommendationTargets(String reference, List<ModelAnswer> existing,
                                                    List<String> questionKeys) {
        java.util.function.Predicate<ModelAnswer> wanted = ModelEngine::holdsLiveRecommendation;
        java.util.Set<ModelAnswer> targets = new java.util.LinkedHashSet<>();
        if (questionKeys == null || questionKeys.isEmpty()) {
            for (ModelAnswer a : existing) {
                if (wanted.test(a)) targets.add(a);
            }
        } else {
            for (String key : questionKeys) {
                boolean found = false;
                for (ModelAnswer a : existing) {
                    if (a.getQuestionKey().equals(key) && wanted.test(a)) {
                        targets.add(a);
                        found = true;
                    }
                }
                if (!found) {
                    throw ApiException.notFound("No model recommendation for '" + key
                            + "' on " + reference);
                }
            }
        }
        if (targets.isEmpty()) {
            throw ApiException.conflict("No model recommendation on " + reference);
        }
        return new ArrayList<>(targets);
    }

    private void auditDiscard(String actor, String reference, ModelInstance wf,
                              List<String> keys, String reason) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("modelKey", wf.getModelKey());
        d.put("questionKeys", keys);
        d.put("reason", reason);
        d.put("instanceId", wf.getId());
        putOrigins(d, wf, keys);
        audit.human(actor, "MODEL_RECOMMENDATION_DISCARDED", "Application", reference,
                "Discarded %d model recommendation(s) on %s [%s]: %s — no answer written"
                        .formatted(keys.size(), wf.getModelKey(), String.join(", ", keys), reason), d);
    }

    private void auditAdoption(String actor, String reference, ModelInstance wf,
                               List<String> keys, String how) {
        auditAdoption(actor, reference, wf, keys, how, Map.of());
    }

    /**
     * {@code overridden}: the keys where the human's value DIFFERS from the Auto-scoring answer it
     * replaced — {key: {recommended, answered}}. Still an act of disposing of the recommendation (so
     * the SoD binds), but recorded as an override, never as having adopted what the module proposed.
     */
    private void auditAdoption(String actor, String reference, ModelInstance wf,
                               List<String> keys, String how, Map<String, Map<String, Object>> overridden) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("modelKey", wf.getModelKey());
        d.put("questionKeys", keys);
        d.put("instanceId", wf.getId());
        d.put("adoptedBy", actor);
        putOrigins(d, wf, keys);
        if (overridden != null && !overridden.isEmpty()) d.put("overridden", overridden);
        audit.human(actor, "MODEL_RECOMMENDATION_ADOPTED", "Application", reference,
                "%s %s %d model recommendation(s) on %s [%s] — now HUMAN-owned and scorable%s"
                        .formatted(actor, how, keys.size(), wf.getModelKey(), String.join(", ", keys),
                                overridden == null || overridden.isEmpty() ? ""
                                        : "; " + overridden.size() + " answered with a different value than "
                                                + "Auto-scoring proposed [" + String.join(", ", overridden.keySet())
                                                + "]"), d);
    }

    /** Which machine proposed each disposed recommendation, and the run carrying its evidence. */
    private void putOrigins(Map<String, Object> d, ModelInstance wf, List<String> keys) {
        Map<String, Object> origins = new LinkedHashMap<>();
        Map<String, Object> runIds = new LinkedHashMap<>();
        for (ModelAnswer a : answers.findByInstanceIdOrderByIdAsc(wf.getId())) {
            if (!keys.contains(a.getQuestionKey()) || a.getItemIndex() != null) continue;
            origins.put(a.getQuestionKey(), a.getRecommendationOrigin() == null
                    ? (AnswerSnapshot.SOURCE_HEURISTIC.equalsIgnoreCase(a.getSource())
                            ? AnswerSnapshot.ORIGIN_BUILT_IN : "UNSTATED")
                    : a.getRecommendationOrigin());
            if (a.getRecommendationRunId() != null) runIds.put(a.getQuestionKey(), a.getRecommendationRunId());
        }
        for (String k : keys) origins.putIfAbsent(k, "UNSTATED");
        d.put("origins", origins);
        d.put("autoscoringRunIds", runIds);
    }

    // ============================================================ confirm (human gate)

    @Transactional
    public ModelView confirm(String reference, String actor) {
        requireNamedHuman(actor, "confirm the model");
        ModelInstance wf = instance(reference);
        Resolved r = current(wf);
        ModelDefs.Def def = r.def();
        AnswerSnapshot.State st = snapshots.of(wf.getId());

        // ---- the autonomy boundary, checked BEFORE the constraints ----
        // An outstanding recommendation is not a malformed request, it is an AI output nobody has
        // taken responsibility for — 403, and reported ahead of the constraint errors it causes
        // (an un-adopted recommendation leaves its question UNANSWERED, so a bare 400 "required"
        // would send the analyst looking for the wrong thing).
        List<String> outstanding = outstandingRecommendations(st);
        if (!outstanding.isEmpty()) {
            throw ApiException.forbiddenAutonomy(
                    ("Model cannot be confirmed while %d AI recommendation(s) are unadopted: %s. "
                            + "A named human must POST /api/risk/%s/model/adopt or "
                            + "/api/risk/%s/model/discard for each one — an AI-sourced value is never "
                            + "scored, and the composite stays withheld until none remain.")
                            .formatted(outstanding.size(), String.join(", ", outstanding),
                                    reference, reference));
        }
        // ---- segregation of duties on the AI boundary ----
        // Disposing of a machine recommendation is where its value becomes credit-consequential;
        // confirmation is where the composite becomes capable of being the grade of record. One
        // human may not do both.
        //
        // Read from disposers(), the union of adoptedBy and disposedBy, because ADOPTING a
        // recommendation and REJECTING it to answer in its place are the same act for this purpose:
        // each makes that human the maker for a slot a machine spoke to first. Binding only the
        // adopter left the whole gate walkable in three calls — discard (or, before it was
        // refused, blank) the recommendation, re-type the machine's own number as your own answer,
        // confirm alone — which moved the grade of record on a machine's figure with no second
        // human. The stamps now survive every exit from the slot, so there is no order of calls
        // that empties one without leaving the actor on it.
        //
        // A SET per question, matched against EVERY member. The slot can be disposed of more than
        // once — discard, re-suggest into the same value-less row, then a second human adopts or
        // discards the fresh recommendation — and this used to read one actor per key, built so a
        // row holding both stamps kept only the discarder: the ADOPTER then confirmed the composite
        // their own adoption fed. A stamp a later write replaces is retired to priorDisposers
        // (retainDisposer) rather than lost, and the set carries it too.
        //
        // Scoped to EXACTLY the set that can reach the composite: a question this definition still
        // defines, that is currently VISIBLE, and that is SCORED with a positive weight — the same
        // three conditions Scorer uses to fold a question into the figure. An adopted value on a
        // question the model dropped, hid, or gives no weight influences no figure, so there is
        // nothing left to segregate, and barring that human for good (the stamp is sticky, and a
        // dropped question's row is reachable by no endpoint) would be a permanent lockout bought
        // for no governance at all.
        List<String> selfAdopted = new ArrayList<>();
        for (var e : st.disposers().entrySet()) {
            if (e.getValue().stream().noneMatch(actor::equalsIgnoreCase)) continue;
            ModelDefs.Question q = def.question(e.getKey());
            if (q == null || !q.scored() || q.weight() <= 0) continue;
            if (!VisibilityEvaluator.visible(q.visibleWhen(), st.scalar())) continue;
            selfAdopted.add(e.getKey());
        }
        if (!selfAdopted.isEmpty()) {
            throw ApiException.forbiddenAutonomy(
                    ("Actor '%s' disposed of the machine recommendation(s) on %s — adopting one or "
                            + "rejecting it and answering in its place are the same act here — and may "
                            + "not also confirm the composite they feed; a different named human must "
                            + "confirm this model")
                            .formatted(actor, String.join(", ", selfAdopted)));
        }

        ConstraintValidator.Result v = ConstraintValidator.validate(def, st.scalar(), st.iterCounts());
        if (!v.valid()) {
            throw ApiException.badRequest("Model cannot be confirmed — unmet constraints: "
                    + String.join("; ", v.errors()));
        }
        recompute(wf, def);
        wf.setStatus("CONFIRMED");
        wf.setConfirmedBy(actor);
        wf.setConfirmedAt(Instant.now());
        instances.save(wf);
        audit.human(actor, "MODEL_CONFIRMED", "ModelInstance", String.valueOf(wf.getId()),
                "Confirmed model %s — composite %s (%.1f); no AI-sourced answer in the scored set"
                        .formatted(wf.getModelKey(), wf.getCompositeBand(), wf.getCompositeScore()),
                Map.of("modelKey", wf.getModelKey(), "composite", wf.getCompositeScore(),
                        "band", wf.getCompositeBand()));
        return build(wf, r);
    }

    /**
     * EVERY question key still carrying an unadopted recommendation — visible or hidden, scored or
     * not, and including a key this definition no longer defines.
     *
     * <p>The scope is deliberately total, and deliberately the same scope
     * {@code RiskService.modelOfRecordInstance} refuses an instance on. Three gates guard this
     * boundary and they have to agree: if {@link #confirm} let a hidden or dropped recommendation
     * through, the instance would confirm cleanly and then have its grade-of-record promotion
     * refused on the rows with nothing but a log line to show for it — the feature silently dead
     * for a reason no screen states. Every key here is clearable: {@link #discard} removes any
     * recommendation row unconditionally, and {@link #adopt} takes any whose question the model
     * still defines.</p>
     */
    private List<String> outstandingRecommendations(AnswerSnapshot.State st) {
        return List.copyOf(st.recommendedKeys());
    }

    // =================================== unwinding a confirmation (the grade-of-record door)

    /**
     * Takes the instance back to DRAFT, and — when that UNWINDS a confirmation — clears the
     * sign-off and records it as a named-human act.
     *
     * <h2>The defect this closes</h2>
     * <p>Every mutating path here set {@code status = "DRAFT"} unconditionally and left
     * {@code confirmedBy} / {@code confirmedAt} standing. On a {@code ratingModelOfRecord}
     * definition that is not a status flag, it is the authoritative grade:
     * {@code RiskService.modelOfRecordInstance} promotes the composite only while the instance reads
     * CONFIRMED, so the next {@code /rate} silently fell back to the scorecard — while the instance
     * still reported the old confirmer, so the screen and the API both showed a DRAFT model signed by
     * a human who had signed something else.</p>
     *
     * <h2>Why these paths record it rather than refusing</h2>
     * <p>{@link #answer}, {@link #adopt} and {@link #discard} are named-human acts that already
     * stamp HUMAN events, and the revert itself is the SAFE direction: it stops a composite being
     * the grade of record after its inputs changed. The defect was the silence, not the revert. So
     * this follows the platform's own precedent for the same situation one layer down —
     * {@code OriginationService.overrideCell} clears {@code spreadConfirmed} on any override of a
     * confirmed spread and says so on the event ({@code confirmationCleared}) — one notch louder,
     * with its own event type, because what moves here is the grade of record itself. Re-confirming
     * runs the full gate again, including the segregation of duties on every adopter.</p>
     *
     * <p>{@link #suggest} and {@link #resolve} are refused instead, by
     * {@link #refuseConfirmedUnwind}; the comments there say why.</p>
     *
     * <p>Call this BEFORE {@code recompute(..)} so the event quotes the composite that was signed.</p>
     */
    private void toDraft(ModelInstance wf, String reference, String actor, String how) {
        boolean wasConfirmed = "CONFIRMED".equals(wf.getStatus());
        String confirmedBy = wf.getConfirmedBy();
        Instant confirmedAt = wf.getConfirmedAt();
        double signedComposite = wf.getCompositeScore();
        String signedBand = wf.getCompositeBand();
        wf.setStatus("DRAFT");
        if (!wasConfirmed) return;
        wf.setConfirmedBy(null);
        wf.setConfirmedAt(null);
        audit.human(actor, "MODEL_CONFIRMATION_WITHDRAWN", "ModelInstance", String.valueOf(wf.getId()),
                // The deal REFERENCE is in the summary, not only in the detail: the subject here is
                // the instance, and /api/audit's free-text `q` searches the summary, the subject id
                // and the actor — so without it this event cannot be found by the deal it moved.
                ("%s %s on %s — the confirmation %s gave to composite %s (%.1f) on model %s is "
                        + "WITHDRAWN and the instance is back to DRAFT. If this definition is the "
                        + "rating model of record, the authoritative grade falls back to the "
                        + "deterministic scorecard until a different named human confirms it again.")
                        .formatted(actor, how, reference, confirmedBy == null ? "(unknown)" : confirmedBy,
                                signedBand, signedComposite, wf.getModelKey()),
                withdrawalDetail(wf, reference, actor, how, confirmedBy, confirmedAt,
                        signedComposite, signedBand));
    }

    /**
     * The MODEL_CONFIRMATION_WITHDRAWN detail. A LinkedHashMap for the same reason
     * {@link #suggestDetail} is one: {@code Map.of} caps at ten pairs and this detail is already at
     * ten, so the eleventh governance field would fail to compile rather than fit — a poor place
     * to discover that one had to be dropped.
     */
    private static Map<String, Object> withdrawalDetail(ModelInstance wf, String reference,
                                                        String actor, String how,
                                                        String confirmedBy, Instant confirmedAt,
                                                        double signedComposite, String signedBand) {
        Map<String, Object> d = new LinkedHashMap<>();
        // The subject is the INSTANCE, so the deal reference is not otherwise on the event: an
        // examiner pulling /api/audit/subject for the application would not see this withdrawal
        // without it.
        d.put("applicationReference", reference);
        d.put("modelKey", wf.getModelKey());
        d.put("instanceId", wf.getId());
        d.put("withdrawnBy", actor);
        d.put("how", how);
        d.put("previousConfirmedBy", confirmedBy == null ? "" : confirmedBy);
        d.put("previousConfirmedAt", confirmedAt == null ? "" : confirmedAt.toString());
        d.put("signedComposite", signedComposite);
        d.put("signedBand", signedBand == null ? "" : signedBand);
        d.put("confirmationCleared", true);
        d.put("gradeOfRecordFallsBackToScorecard", true);
        return d;
    }

    /**
     * Refuses (409) a call that would unwind a CONFIRMED instance with nobody to hold responsible.
     *
     * <h2>Why {@link #suggest} and {@link #resolve} refuse where the human paths record</h2>
     * <ul>
     *   <li><b>{@code /suggest}</b> is deliberately NOT a named-human act. Its own event is
     *       {@code audit.engine} / {@code actorType = SYSTEM} — correctly, since no model is called
     *       and nothing but deterministic Java runs — and the actor on the request is a header
     *       DEFAULT ({@code risk.analyst}), not a signature. An engine-stamped refresh cannot carry
     *       accountability for destroying a human's sign-off, and the screen presents the button as
     *       "Auto-score", not "withdraw the grade of record". It would also unwind the confirmation
     *       and write fresh machine recommendations in ONE call, leaving the instance unconfirmable
     *       until a human disposes of each one — the deal would be worse off than before the click,
     *       for a click that reads as a refresh.</li>
     *   <li><b>{@code /resolve}</b> deletes every answer the confirmation was given against and
     *       takes no {@code X-Actor} at all — there is literally no name to record.</li>
     * </ul>
     *
     * <p>Neither refusal traps a deal. The route out of CONFIRMED is a named human's own act on the
     * instance ({@code /model/answer}, {@code /adopt}, {@code /discard}), which clears the
     * confirmation and stamps {@code MODEL_CONFIRMATION_WITHDRAWN} against them; after that both
     * calls work normally. {@code 409} rather than {@code 403}: the caller is not exceeding an
     * autonomy boundary, the target is in a state this call may not act on.</p>
     */
    private static void refuseConfirmedUnwind(ModelInstance wf, String reference, String what, String why) {
        if (wf == null || !"CONFIRMED".equals(wf.getStatus())) return;
        throw ApiException.conflict(
                ("The scoring model on %s is CONFIRMED by %s, and %s would set it back to DRAFT: %s. "
                        + "On a rating-model-of-record definition the confirmed composite IS the "
                        + "authoritative grade, so that would move the grade of record back to the "
                        + "scorecard without a named human withdrawing the sign-off. A named human "
                        + "must clear the confirmation first — POST /api/risk/%s/model/answer (or "
                        + "/adopt, /discard), which records MODEL_CONFIRMATION_WITHDRAWN against them "
                        + "— and then %s is allowed again.")
                        .formatted(reference,
                                wf.getConfirmedBy() == null ? "(unknown)" : wf.getConfirmedBy(),
                                what, why, reference, what));
    }

    private static void requireNamedHuman(String actor, String what) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to " + what);
        }
    }

    // ============================================================ internals

    private record Resolved(int version, ModelDefs.Def def) { }

    /** What one {@link #upsert} did — the caller needs to know an adoption happened. */
    private enum Write {
        /** The value was written (new row, or an overwrite of a non-human value). */
        WRITTEN,
        /** A HUMAN value replaced an outstanding AI recommendation: an adoption. */
        ADOPTED,
        /** The row was removed (blank value) — it held an answer, so there is nothing to report. */
        CLEARED,
        /** Refused: an AI recommendation may not overwrite a named human's answer. */
        REFUSED_HUMAN_OWNED,
        /** Refused: a blank may not silently empty a slot that holds machine provenance. */
        REFUSED_BLANK_OVER_PROVENANCE
    }

    /**
     * Resolves the currently-active definition for this instance's selector and
     * parses it once. The engine intentionally uses the live active definition
     * (definitions are versioned, maker-checker masters); {@link #build} refreshes
     * the instance's pinned {@code modelVersion} so it never goes stale. Resolved
     * once per public operation and threaded through, so one request sees one
     * consistent snapshot rather than re-resolving per helper call.
     */
    private Resolved current(ModelInstance wf) {
        ResolvedModel rm = definitions.resolve(wf.getJurisdiction(), wf.getSector(), wf.getSegment());
        return new Resolved(rm.version(), ModelDefs.parse(rm.payload()));
    }

    /**
     * The single choke point through which every {@code model_answers} write passes — answer,
     * suggest, adopt and the guided questionnaire alike. Three governance rules live here rather
     * than at the callers, so no new call order can route around them:
     * <ul>
     *   <li>an {@code AI} value never overwrites a named human's answer: a re-run of the pre-fill
     *       must not quietly replace a credit judgement someone signed for. A {@code SYSTEM}
     *       module refresh is NOT barred — see {@link #refusesHumanOwned}.</li>
     *   <li>a HUMAN value landing on an {@code AI} row is an ADOPTION: {@code adoptedBy} is
     *       stamped with the actor and the recommendation's own rationale is kept as provenance.
     *       {@code adoptedBy} is then STICKY — a later human edit of the same slot does not erase
     *       it, so the confirm-time segregation of duties cannot be shaken off by re-typing the
     *       value. Only a fresh recommendation overwriting the slot clears the stamp, and even
     *       then the adopter is retired to {@code priorDisposers}, so they stay barred at confirm.</li>
     *   <li>a BLANK may not empty a slot carrying AI provenance — see
     *       {@link #refuseBlankOverAiProvenance}. Deleting the row would delete the stamp with it,
     *       so that exit is routed through {@link #discard}, which demands a reason.</li>
     * </ul>
     */
    private Write upsert(ModelInstance wf, List<ModelAnswer> existing, ModelDefs.Def def,
                         ModelDefs.Question q, AnswerInput a, String source, String actor,
                         String rationale) {
        return upsert(wf, existing, def, q, a, source, actor, rationale, null, null, null);
    }

    /**
     * @param origin    for a RECOMMENDATION write, which machine proposed it (AUTOSCORING | BUILT_IN);
     *                  ignored for any other write
     * @param runId     the autoscoring_runs row carrying its evidence or fallback reason (may be null)
     * @param overrides when non-null, receives {key: {recommended, answered}} for a HUMAN value that
     *                  differs from the Auto-scoring recommendation it replaced
     */
    private Write upsert(ModelInstance wf, List<ModelAnswer> existing, ModelDefs.Def def,
                         ModelDefs.Question q, AnswerInput a, String source, String actor,
                         String rationale, String origin, Long runId,
                         Map<String, Map<String, Object>> overrides) {
        boolean blank = a.value() == null || a.value().isBlank();
        boolean human = AnswerSnapshot.SOURCE_HUMAN.equalsIgnoreCase(source);
        if (q.iterative()) {
            if (a.itemIndex() == null) {
                throw ApiException.badRequest("Iterative question '" + q.key()
                        + "' requires an itemIndex on each answer");
            }
            // Match on (questionKey, itemIndex, itemFieldKey).
            ModelAnswer row = existing.stream()
                    .filter(r -> r.getQuestionKey().equals(q.key())
                            && eq(r.getItemIndex(), a.itemIndex())
                            && java.util.Objects.equals(r.getItemFieldKey(), a.itemFieldKey()))
                    .findFirst().orElse(null);
            if (refusesHumanOwned(row, source)) return Write.REFUSED_HUMAN_OWNED;
            boolean heldRow = holdsLiveRecommendation(row);
            if (blank) {
                if (refuseBlankOverAiProvenance(row, q)) return Write.REFUSED_BLANK_OVER_PROVENANCE;
                clearRow(row, existing);
                return Write.CLEARED;
            }
            boolean adopting = human && heldRow;
            if (adopting) requireNamedHuman(actor, "adopt the model recommendation on '" + q.key() + "'");
            if (row == null) {
                row = new ModelAnswer();
                row.setInstanceId(wf.getId());
                row.setSectionKey(sectionKeyOf(def, q.key()));
                row.setQuestionKey(q.key());
                row.setItemIndex(a.itemIndex());
                row.setItemFieldKey(a.itemFieldKey());
                existing.add(row);
            }
            String priorValue = row.getValueText();
            row.setValueText(a.value());
            applyProvenance(row, source, actor, rationale, adopting, origin, runId, priorValue, overrides);
            answers.save(row);
            return adopting ? Write.ADOPTED : Write.WRITTEN;
        }
        // Scalar question: one row keyed by questionKey (itemIndex null).
        ModelAnswer row = existing.stream()
                .filter(r -> r.getQuestionKey().equals(q.key()) && r.getItemIndex() == null)
                .findFirst().orElse(null);
        if (refusesHumanOwned(row, source)) return Write.REFUSED_HUMAN_OWNED;
        boolean heldRow = holdsLiveRecommendation(row);
        if (blank) {
            if (refuseBlankOverAiProvenance(row, q)) return Write.REFUSED_BLANK_OVER_PROVENANCE;
            clearRow(row, existing);
            return Write.CLEARED;
        }
        boolean adopting = human && heldRow;
        if (adopting) requireNamedHuman(actor, "adopt the model recommendation on '" + q.key() + "'");
        if (row == null) {
            row = new ModelAnswer();
            row.setInstanceId(wf.getId());
            row.setSectionKey(sectionKeyOf(def, q.key()));
            row.setQuestionKey(q.key());
            existing.add(row);
        }
        String priorValue = row.getValueText();
        row.setValueText(a.value());
        try { row.setValueNum(Double.parseDouble(a.value())); } catch (Exception ignored) { row.setValueNum(null); }
        applyProvenance(row, source, actor, rationale, adopting, origin, runId, priorValue, overrides);
        answers.save(row);
        return adopting ? Write.ADOPTED : Write.WRITTEN;
    }

    /**
     * Whether this write must be refused because it would replace a named human's answer with an
     * AI RECOMMENDATION. Scoped to the AI source on purpose, and not to "every non-human source":
     * a {@code SYSTEM} write is a module refresh, a deterministic copy of a datapoint whose ONE
     * owner is the module that computes it (a spread ratio, the authoritative grade), and refusing
     * it would let one hand-typed value shadow that owner's figure on the slot for good. Only an
     * AI value is barred, because only an AI value has no owner but the model.
     */
    private static boolean refusesHumanOwned(ModelAnswer row, String source) {
        return row != null
                && AnswerSnapshot.isRecommendation(source)
                && AnswerSnapshot.SOURCE_HUMAN.equalsIgnoreCase(row.getSource());
    }

    /**
     * Empties a slot. The row is DELETED, except when it carries {@code adoptedBy} — then it is
     * kept with a null value, which {@link AnswerSnapshot} reads as an absent answer exactly like a
     * missing row.
     *
     * <p>That exception is the one thing standing between the segregation of duties and a trivial
     * round trip. {@code adoptedBy} lives on the row, so deleting the row deletes the stamp:
     * adopt, blank, type the same value again, and one actor would hold both halves of the
     * maker-checker pair with nothing on the trail to say the AI value had been laundered. Keeping
     * the empty row costs one dormant record and makes the stamp survive everything except a fresh
     * recommendation landing on the slot (which makes it unadopted again, so whoever adopts it next
     * is stamped in turn — the displaced adopter moves to {@code priorDisposers} and stays in the
     * confirm bar) or an explicit model re-resolve, which clears every answer on the
     * instance and starts the whole questionnaire over.</p>
     *
     * <p>Note what this deliberately does NOT do: refuse the blank. The guided questionnaire
     * legitimately writes a blank to retire a dependent answer its own visibility rule has just
     * closed, and a governance rule that 400s that write would break a flow it has no quarrel
     * with.</p>
     */
    /** True when this slot currently holds a machine recommendation nobody has disposed of yet. */
    private static boolean holdsLiveRecommendation(ModelAnswer row) {
        return row != null
                && AnswerSnapshot.isRecommendation(row.getSource())
                && row.getValueText() != null && !row.getValueText().isBlank();
    }

    /**
     * Whether a BLANK write must be refused because the slot holds machine provenance a deletion
     * would destroy. Named in {@link #upsert}'s contract, and now actually enforced.
     *
     * <p>A row holding a LIVE recommendation holds the only evidence that a machine proposed a
     * value for this question at all, and emptying the slot DELETED it — silently, and with no
     * audit event — which reopened the whole round trip: blank the recommendation, re-type the
     * machine's own number as your own answer, confirm the composite alone. The grade of record
     * then moved on a machine's figure with no second human and nothing on the trail to show a
     * machine had ever been involved, while the sanctioned route out demanded a written reason.</p>
     *
     * <p>A row already stamped {@code adoptedBy} or {@code disposedBy} is NOT refused, because
     * {@link #clearRow} already keeps it: the stamp survives the blanking, so there is nothing
     * left to protect it from. Emptying such a slot is a legitimate act — the questionnaire does
     * it when a question is retired — and refusing it would cost that for no governance.</p>
     *
     * <p>The exit is therefore {@link #discard}, which takes a mandatory reason, stamps
     * {@code disposedBy} and audits the rejection. This is a refusal, not a silent no-op: a caller
     * that meant to clear the slot gets told which call does it.</p>
     */
    private boolean refuseBlankOverAiProvenance(ModelAnswer row, ModelDefs.Question q) {
        // Scoped to a LIVE recommendation, and deliberately not to every row carrying machine
        // provenance. A row stamped adoptedBy / disposedBy is already SAFE to blank: clearRow
        // keeps it, value-less, and the stamp survives -- which is what lets the questionnaire
        // legitimately empty a slot whose question has been retired without that erasing the
        // maker-checker pair. Refusing those too would break a legitimate act for no governance:
        // the thing this guard exists to prevent is the DELETION of the only evidence that a
        // machine proposed a value, and only an undisposed recommendation's row is deleted.
        if (!holdsLiveRecommendation(row)) return false;
        throw ApiException.forbiddenAutonomy(
                ("Cannot clear '%s' by writing a blank: the slot carries machine provenance that a "
                        + "deletion would destroy, and a rejected recommendation must stay visible on "
                        + "the trail. POST /model/discard with a reason to reject it, or answer the "
                        + "question with a value.").formatted(q.key()));
    }

    private void clearRow(ModelAnswer row, List<ModelAnswer> existing) {
        if (row == null) return;
        if (row.getAdoptedBy() != null || row.getDisposedBy() != null
                || (row.getPriorDisposers() != null && !row.getPriorDisposers().isEmpty())) {
            row.setValueText(null);
            row.setValueNum(null);
            answers.save(row);
            return;
        }
        answers.delete(row);
        existing.remove(row);
    }

    /**
     * Stamps source / rationale / adoptedBy / recommendation origin on a row being written. Reads
     * before it writes.
     *
     * <p>An adoption of an AUTOSCORING recommendation keeps its origin and run, so the adopted value
     * still shows the module's evidence. A HUMAN value that DIFFERS from that recommendation is not an
     * adoption of it: the row is marked {@code AUTOSCORING_OVERRIDDEN} and its rationale says the human
     * answered over the recommendation — the module's evidence is never presented under a value the
     * module did not propose. Either way {@code adoptedBy} is stamped: both acts dispose of the
     * recommendation, and the confirm-time segregation of duties binds both.</p>
     */
    private void applyProvenance(ModelAnswer row, String source, String actor, String rationale,
                                 boolean adopting, String origin, Long runId, String priorValue,
                                 Map<String, Map<String, Object>> overrides) {
        String priorRationale = row.getRationale();
        String priorOrigin = row.getRecommendationOrigin();
        row.setSource(source);
        if (adopting) {
            String carried = rationale != null ? rationale : priorRationale;
            boolean fromAutoscoring = AnswerSnapshot.ORIGIN_AUTOSCORING.equals(priorOrigin);
            String answered = row.getValueText();
            if (fromAutoscoring && priorValue != null && answered != null && !priorValue.equalsIgnoreCase(answered)) {
                row.setRecommendationOrigin(AnswerSnapshot.ORIGIN_AUTOSCORING_OVERRIDDEN);
                row.setRationale(truncate("ANSWERED by " + actor + " over the Auto-scoring recommendation '"
                        + priorValue + "'" + (row.getRecommendationRunId() == null ? ""
                                : " (run #" + row.getRecommendationRunId() + ")")
                        + " — the module's evidence is kept as what it proposed, not as support for '"
                        + answered + "'"));
                if (overrides != null) {
                    Map<String, Object> o = new LinkedHashMap<>();
                    o.put("recommended", priorValue);
                    o.put("answered", answered);
                    overrides.put(row.getQuestionKey(), o);
                }
            } else if (fromAutoscoring) {
                row.setRationale(truncate("ADOPTED by " + actor + " from the Auto-scoring recommendation"
                        + (row.getRecommendationRunId() == null ? "" : " (run #" + row.getRecommendationRunId() + ")")
                        + (carried == null ? "" : ": " + carried)));
            } else {
                row.setRationale(truncate("ADOPTED by " + actor
                        + " from the model recommendation" + (carried == null ? "" : ": " + carried)));
            }
            retainDisposer(row, row.getAdoptedBy(), actor);
            row.setAdoptedBy(actor);
        } else {
            row.setRationale(rationale);
            if (AnswerSnapshot.isRecommendation(source)) {
                // A fresh recommendation is nobody's adoption, and it carries its own origin and run.
                // The adopter it displaces stays a disposer of this slot (priorDisposers): clearing
                // the stamp must not clear the bar.
                retainDisposer(row, row.getAdoptedBy(), null);
                row.setAdoptedBy(null);
                row.setRecommendationOrigin(origin);
                row.setRecommendationRunId(runId);
            } else if (AnswerSnapshot.SOURCE_SYSTEM.equalsIgnoreCase(source)) {
                // A module datapoint is no machine's recommendation.
                row.setRecommendationOrigin(null);
                row.setRecommendationRunId(null);
            } else if (AnswerSnapshot.ORIGIN_AUTOSCORING.equals(priorOrigin) && priorValue != null
                    && row.getValueText() != null && !priorValue.equalsIgnoreCase(row.getValueText())) {
                // A human editing an ADOPTED Auto-scoring answer to a different value: from here on the
                // value is theirs, and the module's evidence is what it proposed, not support for this.
                row.setRecommendationOrigin(AnswerSnapshot.ORIGIN_AUTOSCORING_OVERRIDDEN);
            }
            // Any other write leaves adoptedBy and the origin alone (sticky — see upsert's javadoc).
        }
    }

    private static String truncate(String s) {
        return s.length() <= RATIONALE_MAX ? s : s.substring(0, RATIONALE_MAX - 1) + "…";
    }

    /**
     * Retires {@code outgoing} — a stamp a write is about to replace or clear — into the row's
     * {@code priorDisposers}, so the human it names stays in the slot's disposer SET that
     * {@link #confirm} bars. A no-op for no one, for the actor taking the stamp over ({@code incoming},
     * who is on the row anyway), and for anyone already listed. Always writes a NEW list: the
     * converter hands back an immutable one for a NULL column.
     */
    private static void retainDisposer(ModelAnswer row, String outgoing, String incoming) {
        if (outgoing == null || outgoing.isBlank()) return;
        if (incoming != null && incoming.equalsIgnoreCase(outgoing)) return;
        List<String> prior = row.getPriorDisposers() == null ? new ArrayList<>() : new ArrayList<>(row.getPriorDisposers());
        for (String p : prior) {
            if (p.equalsIgnoreCase(outgoing)) return;
        }
        prior.add(outgoing);
        row.setPriorDisposers(prior);
    }

    private void recompute(ModelInstance wf, ModelDefs.Def def) {
        AnswerSnapshot.State st = snapshots.of(wf.getId());
        Scorer.Result r = Scorer.score(def, st, optionResolver::resolve);
        wf.setCompositeScore(r.composite());
        wf.setCompositeBand(r.band());
    }

    /** Builds the full render view for a model instance against an already-resolved definition. */
    private ModelView build(ModelInstance wf, Resolved r) {
        ModelDefs.Def def = r.def();
        // Refresh the pinned version so it reflects the definition actually used (never stale).
        if (wf.getModelVersion() != r.version()) wf.setModelVersion(r.version());
        AnswerSnapshot.State st = snapshots.of(wf.getId());
        Scorer.Result scored = Scorer.score(def, st, optionResolver::resolve);
        ConstraintValidator.Result valid = ConstraintValidator.validate(def, st.scalar(), st.iterCounts());

        Map<String, Scorer.SectionScore> bySection = new LinkedHashMap<>();
        for (Scorer.SectionScore ss : scored.sections()) bySection.put(ss.sectionKey(), ss);
        // Each Auto-scoring run's frozen snapshot, read once per render.
        Map<Long, RunSnapshot> runCache = new LinkedHashMap<>();

        List<Map<String, Object>> sections = new ArrayList<>();
        for (ModelDefs.Section s : def.sections()) {
            Scorer.SectionScore ss = bySection.get(s.key());
            Map<String, Scorer.QuestionScore> qScores = new LinkedHashMap<>();
            if (ss != null) for (Scorer.QuestionScore q : ss.questions()) qScores.put(q.questionKey(), q);

            List<Map<String, Object>> questions = new ArrayList<>();
            for (ModelDefs.Question q : s.questions()) {
                boolean visible = VisibilityEvaluator.visible(q.visibleWhen(), st.scalar());
                Map<String, Object> qv = new LinkedHashMap<>();
                qv.put("key", q.key());
                qv.put("type", q.type());
                qv.put("label", q.label());
                qv.put("weight", q.weight());
                qv.put("required", q.required());
                qv.put("visible", visible);
                if (q.visibleWhen() != null) qv.put("visibleWhen", q.visibleWhen());
                // Parameter provenance: a CPS-module datapoint, or standalone (model-scored / human).
                qv.put("source", q.source() != null && q.source().isModule() ? q.source().ref() : "STANDALONE");
                if (q.dropdown()) {
                    List<Map<String, Object>> opts = new ArrayList<>();
                    for (ModelDefs.Option o : optionResolver.resolve(q)) {
                        opts.add(Map.of("label", o.label(), "score", o.score()));
                    }
                    qv.put("options", opts);
                    if (q.optionsFromMaster() != null) qv.put("optionsFromMaster", q.optionsFromMaster());
                }
                if (q.number() && q.scoreBands() != null) {
                    List<Map<String, Object>> bands = new ArrayList<>();
                    for (ModelDefs.ScoreBand b : q.scoreBands()) bands.add(Map.of(b.edge(), b.threshold(), "score", b.score()));
                    qv.put("scoreBands", bands);
                }
                if (q.iterative()) {
                    qv.put("min", q.min());
                    qv.put("max", q.max());
                    List<Map<String, Object>> fields = new ArrayList<>();
                    for (ModelDefs.ItemField f : q.itemFields()) fields.add(Map.of("key", f.key(), "type", f.type(), "label", f.label()));
                    qv.put("itemFields", fields);
                    qv.put("items", st.iterItems().getOrDefault(q.key(), List.of()));
                } else {
                    boolean held = st.held(q.key());
                    // `answer` is the value sitting in the slot — which, while `held` is true, is a
                    // RECOMMENDATION and not an answer. `answerSource` has always said which; `held`
                    // now says it in one field, and `recommendedValue`/`recommendedScore` give a
                    // strict reader the AI side on its own. The strict answer is
                    // `held ? null : answer`, and `score` is null for a held slot because the
                    // scorer refuses it — never 0, which would read as a scored zero.
                    qv.put("answer", st.slotValue(q.key()));
                    qv.put("answerSource", st.source().get(q.key()));
                    qv.put("rationale", st.rationale().get(q.key()));
                    qv.put("held", held);
                    qv.put("recommendedValue", held ? st.recommended().get(q.key()) : null);
                    // What the composite WOULD see if a human adopted it — advisory preview only.
                    qv.put("recommendedScore", held
                            ? Scorer.questionScore(q, st.recommended().get(q.key()), optionResolver::resolve)
                            : null);
                    qv.put("adoptedBy", st.adoptedBy().get(q.key()));
                    // The named human who DISCARDED the recommendation that was in this slot. It is
                    // the other half of disposers(), the set confirm() bars from confirming: a
                    // reader who sees only adoptedBy cannot tell why a human with no adoption is
                    // refused the confirm, so the view publishes both stamps. Display only — read by
                    // nothing that scores.
                    qv.put("disposedBy", st.disposedBy().get(q.key()));
                    // ...and EVERY disposer of this slot as one list — the current two stamps plus
                    // any a re-suggest-and-dispose cycle retired (priorDisposers) — which is exactly
                    // the set confirm() matches the confirmer against. adoptedBy / disposedBy alone
                    // can no longer name everyone barred, so a pre-check must read this.
                    qv.put("disposers", List.copyOf(st.disposers().getOrDefault(q.key(), java.util.Set.of())));
                    // Module step 3a: whose recommendation the slot holds (or held, once disposed of),
                    // whether a MODEL produced it (the module run's own record; the built-in heuristic
                    // never), the module's evidence for an Auto-scoring answer — kept through adoption,
                    // shown as "what the module proposed" once overridden — and why the built-in
                    // heuristic answered instead, read from THAT row's own run.
                    String origin = reportedOrigin(st, q.key());
                    Long recRunId = st.recommendationRunId().get(q.key());
                    Map<String, Object> sq = recRunId == null ? null : snapshotQuestion(runCache, recRunId, q.key());
                    boolean autoscored = AnswerSnapshot.ORIGIN_AUTOSCORING.equals(origin)
                            || AnswerSnapshot.ORIGIN_AUTOSCORING_OVERRIDDEN.equals(origin);
                    qv.put("recommendationOrigin", origin);
                    qv.put("recommendationModelCalled", autoscored
                            ? (sq == null ? null : Boolean.TRUE.equals(sq.get("modelCalled")))
                            : AnswerSnapshot.ORIGIN_BUILT_IN.equals(origin) ? Boolean.FALSE : null);
                    qv.put("autoscoring", autoscored && sq != null && "AUTOSCORING".equals(sq.get("outcome"))
                            ? autoscoringView(runCache.get(recRunId), sq,
                                    AnswerSnapshot.ORIGIN_AUTOSCORING_OVERRIDDEN.equals(origin))
                            : null);
                    qv.put("fallbackReason", AnswerSnapshot.ORIGIN_BUILT_IN.equals(origin) && sq != null
                            && "BUILT_IN".equals(sq.get("outcome")) ? sq.get("fallbackReason") : null);
                }
                Scorer.QuestionScore qsc = qScores.get(q.key());
                qv.put("score", qsc == null ? null : qsc.score());
                questions.add(qv);
            }
            Map<String, Object> sv = new LinkedHashMap<>();
            sv.put("key", s.key());
            sv.put("kind", s.kind());
            sv.put("label", s.label());
            sv.put("weight", s.weight());
            sv.put("sectionScore", ss == null ? null : ss.score());
            sv.put("sectionBand", ss == null ? Scorer.BAND_NOT_SCORED : ss.band());
            sv.put("sectionHeld", ss != null && ss.held());
            sv.put("questions", questions);
            sections.add(sv);
        }

        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(wf.getApplicationReference()).orElse(null);
        String grade = rating == null ? null : rating.getFinalGrade();
        // The composite reported is the PERSISTED one — the figure every other consumer reads,
        // including the grade-of-record path. It is never written back from here: a render must not
        // move a figure a named human signed, which is what re-persisting a freshly computed
        // composite on a CONFIRMED instance would do the moment the MODEL_DEFINITION was edited.
        // Every mutating path recomputes before building, so on those paths the two agree; where
        // they cannot (a GET against a definition that moved under a confirmed instance) the held
        // flags below report the recomputation's verdict alongside the signed figure rather than
        // quietly replacing it, and `RiskService.modelOfRecordInstance` refuses such an instance on
        // its rows.
        return new ModelView(wf.getApplicationReference(), wf.getModelKey(), wf.getModelVersion(),
                def.displayName(), wf.getStatus(), wf.getCompositeScore(), wf.getCompositeBand(),
                true, valid.valid(), valid.answeredCount(), valid.errors(), sections, grade, true,
                wf.getConfirmedBy(), scored.held(), scored.heldQuestions(),
                outstandingRecommendations(st), def.ratingModelOfRecord(),
                latestRunSummary(wf, runCache));
    }

    // ------------------------------------------------------------------ Auto-scoring, read side

    /** One run and its parsed frozen snapshot. */
    private record RunSnapshot(AutoscoringRun run, Map<String, Object> snapshot) { }

    private RunSnapshot runSnapshot(Map<Long, RunSnapshot> cache, Long runId) {
        if (runId == null) return null;
        if (cache.containsKey(runId)) return cache.get(runId);
        RunSnapshot rs = autoscoringRuns.findById(runId).map(r -> new RunSnapshot(r, parse(r.getSnapshot()))).orElse(null);
        cache.put(runId, rs);
        return rs;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> snapshotQuestion(Map<Long, RunSnapshot> cache, Long runId, String key) {
        RunSnapshot rs = runSnapshot(cache, runId);
        if (rs == null || !(rs.snapshot().get("questions") instanceof Map<?, ?> qs)) return null;
        return qs.get(key) instanceof Map<?, ?> q ? (Map<String, Object>) q : null;
    }

    private Map<String, Object> parse(String snapshot) {
        if (snapshot == null || snapshot.isBlank()) return Map.of();
        try {
            return json.readValue(snapshot, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            return Map.of();
        }
    }

    /** A question's Auto-scoring evidence, from its run's frozen snapshot. */
    private static Map<String, Object> autoscoringView(RunSnapshot rs, Map<String, Object> sq, boolean overridden) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("runId", rs == null ? null : rs.run().getId());
        v.put("overridden", overridden);
        for (String k : List.of("parameter", "moduleState", "moduleOption", "moduleOptionDescription",
                "mappedValue", "confidence", "rationale", "modelCalled", "citations", "reviewReasons", "failures")) {
            v.put(k, sq.get(k));
        }
        if (rs != null) {
            v.put("moduleCaseId", rs.run().getModuleCaseId());
            v.put("moduleAssessmentRunId", rs.run().getModuleAssessmentRunId());
            v.put("assessmentClient", rs.run().getAssessmentClient());
            v.put("snapshotSha256", rs.run().getSnapshotSha256());
        }
        return v;
    }

    /** The slot's recommendation origin; a legacy HEURISTIC row with none is the built-in heuristic. */
    private static String reportedOrigin(AnswerSnapshot.State st, String key) {
        String origin = st.origin().get(key);
        if (origin != null) return origin;
        return AnswerSnapshot.SOURCE_HEURISTIC.equalsIgnoreCase(st.source().get(key))
                ? AnswerSnapshot.ORIGIN_BUILT_IN : null;
    }

    /** ModelView.autoscoring: the latest run on this instance, or null when none was ever recorded. */
    @SuppressWarnings("unchecked")
    private Map<String, Object> latestRunSummary(ModelInstance wf, Map<Long, RunSnapshot> cache) {
        AutoscoringRun run = autoscoringRuns.findFirstByInstanceIdOrderByIdDesc(wf.getId()).orElse(null);
        if (run == null) return null;
        RunSnapshot rs = cache.computeIfAbsent(run.getId(), id -> new RunSnapshot(run, parse(run.getSnapshot())));
        Map<String, Object> snap = rs == null ? Map.of() : rs.snapshot();
        List<String> answered = new ArrayList<>();
        Map<String, Object> fallbacks = new LinkedHashMap<>();
        if (snap.get("questions") instanceof Map<?, ?> qs) {
            qs.forEach((k, v) -> {
                if (!(v instanceof Map<?, ?> q)) return;
                if ("AUTOSCORING".equals(q.get("outcome"))) answered.add(String.valueOf(k));
                else fallbacks.put(String.valueOf(k), q.get("fallbackReason"));
            });
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("runId", run.getId());
        m.put("status", run.getStatus());
        m.put("fallbackReason", run.getFallbackReason());
        m.put("modelCalled", run.isModelCalled());
        m.put("replayed", run.isReplayed());
        m.put("assessmentClient", run.getAssessmentClient());
        m.put("clientCallsAModel", snap.get("clientCallsAModel"));
        m.put("moduleModelCode", run.getModuleModelCode());
        m.put("moduleCaseId", run.getModuleCaseId());
        m.put("moduleAssessmentRunId", run.getModuleAssessmentRunId());
        m.put("moduleExtractionRunId", run.getModuleExtractionRunId());
        m.put("mapRecordKey", run.getMapRecordKey());
        m.put("mapVersion", run.getMapVersion());
        m.put("documentsSent", snap.get("documentsSent") instanceof List<?> l ? l.size() : 0);
        m.put("documentsWithheld", snap.get("documentsWithheld") instanceof List<?> l ? l.size() : 0);
        m.put("textTruncated", snap.get("documentsSent") instanceof List<?> l
                && l.stream().anyMatch(d -> d instanceof Map<?, ?> dm && Boolean.TRUE.equals(dm.get("textTruncated"))));
        m.put("answered", answered);
        m.put("fallbacks", fallbacks);
        m.put("answeredCount", run.getAnsweredCount());
        m.put("fallbackCount", run.getFallbackCount());
        m.put("recommendationsFromModel", run.getRecommendationsFromModel());
        m.put("snapshotSha256", run.getSnapshotSha256());
        m.put("createdAt", run.getCreatedAt());
        m.put("requestedBy", run.getRequestedBy());
        return m;
    }

    private String sectionKeyOf(ModelDefs.Def def, String questionKey) {
        for (ModelDefs.Section s : def.sections())
            for (ModelDefs.Question q : s.questions())
                if (q.key().equals(questionKey)) return s.key();
        return "";
    }

    private double gradeStrength(String grade) {
        if (grade == null) return 50;
        int i = GRADE_LADDER.indexOf(grade.toUpperCase());
        if (i < 0) return 50;
        return Math.round((1.0 - (double) i / (GRADE_LADDER.size() - 1)) * 100);
    }

    private static boolean eq(Integer a, Integer b) { return java.util.Objects.equals(a, b); }
}
