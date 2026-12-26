package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.risk.client.ConfigClient;
import com.helix.risk.client.ModelDefinitionClient;
import com.helix.risk.client.ModelDefinitionClient.ResolvedModel;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.RiskMasterClient;
import com.helix.risk.client.ScoringApprovalPolicyClient;
import com.helix.risk.client.ScoringApprovalPolicyClient.Params;
import com.helix.risk.client.ScoringApprovalPolicyClient.Resolution;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.RatingModifierDtos.ModifierWithdrawal;
import com.helix.risk.dto.RiskDtos;
import com.helix.risk.dto.RiskDtos.OverrideStats;
import com.helix.risk.dto.RiskDtos.RiskSummary;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.CapitalResult;
import com.helix.risk.entity.ModelAnswer;
import com.helix.risk.entity.ModelInstance;
import com.helix.risk.entity.PricingResult;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingModifier;
import com.helix.risk.model.AnswerSnapshot;
import com.helix.risk.model.ModelDefs;
import com.helix.risk.repo.CapitalResultRepository;
import com.helix.risk.repo.ModelAnswerRepository;
import com.helix.risk.repo.ModelInstanceRepository;
import com.helix.risk.repo.PricingResultRepository;
import com.helix.risk.repo.RatingRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
public class RiskService {

    /**
     * Conservative built-in FALLBACK for the per-role override-notch limits (PRD §5, US-5.2).
     * The authoritative limits are now admin-configurable in the {@code OVERRIDE_ROLE} CODE_VALUE
     * master (config-service; the notch is the per-role {@code score}). These constants are used
     * ONLY when config-service is unreachable / the domain is unscored, and are kept byte-identical
     * to the seeded master values so notch behaviour is preserved during a config outage.
     */
    private static final Map<String, Integer> NOTCH_LIMITS = Map.of(
            "ANALYST", 1, "CREDIT_OFFICER", 2, "CREDIT_COMMITTEE", 99, "CRO", 99);

    /** The CODE_VALUE domain whose per-role {@code score} is the admin-configurable notch limit. */
    private static final String OVERRIDE_ROLE_DOMAIN = "OVERRIDE_ROLE";

    /**
     * Rating-confirm authority ladder (ANALYST &lt; CREDIT_OFFICER &lt; CREDIT_COMMITTEE / CRO).
     * Maps both the required-authority string resolved from the SCORING_APPROVAL_POLICY and the
     * roles an actor holds (ACTOR_ROLE master) onto one rank. CREDIT_OFFICER is the behaviour-
     * preserving baseline: a confirmer must always hold at least CREDIT_OFFICER, exactly the
     * pre-existing flat gate. Higher-tier scores route to CREDIT_COMMITTEE / CRO.
     */
    private static final Map<String, Integer> AUTHORITY_RANK = Map.of(
            "ANALYST", 1, "CREDIT_OFFICER", 2, "CREDIT_COMMITTEE", 3, "CRO", 3, "BOARD_COMMITTEE", 4);

    /** The baseline confirm authority — the legacy mandatory gate every rating still clears. */
    private static final int BASELINE_AUTHORITY_RANK = AUTHORITY_RANK.get("CREDIT_OFFICER");

    /** Model-fit alert threshold (PRD §11): override rate above this warrants challenge. */
    private static final double OVERRIDE_ALERT_THRESHOLD = 0.25;

    /**
     * The withdrawal of CONFIRMED rating-modifier uplift by a movement that sets the grade of record
     * absolutely (a re-score or an override). Named in the same family as the modifier path's own
     * {@code RATING_MODIFIER_PROPOSED / _CONFIRMED / _REJECTED} events, so one audit filter finds
     * the whole life of a modifier.
     */
    private static final String EVT_MODIFIER_SUPERSEDED = "RATING_MODIFIER_SUPERSEDED";

    private final RatingEngine ratingEngine;
    private final CapitalEngine capitalEngine;
    private final PricingEngine pricingEngine;
    private final FtpService ftpService;
    private final PeerPricingService peerPricing;
    private final ConfigClient config;
    private final RiskMasterClient masters;
    private final OriginationClient origination;
    private final RatingRepository ratings;
    private final CapitalResultRepository capitalResults;
    private final PricingResultRepository pricingResults;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final ModelInstanceRepository modelInstances;
    /**
     * The model instance's answer rows. Held for ONE purpose: {@link #modelOfRecordInstance} must
     * be able to see whether an AI-sourced answer is still on an instance before its composite is
     * allowed to become the authoritative grade. Read-only from here.
     */
    private final ModelAnswerRepository modelAnswers;
    private final ModelDefinitionClient modelDefinitions;

    /**
     * Writer of the append-only {@code rating_history} rows. Joins THIS service's transaction, so a
     * grade movement and its history row commit together (see {@link RatingHistoryService}).
     */
    private final RatingHistoryService ratingHistory;

    /**
     * Confirmed rating-MODIFIER rows (R10-A). Held here for ONE reason: an override sets the grade
     * of record absolutely, so it subsumes every modifier that preceded it — the rows have to be
     * marked SUPERSEDED and {@code Rating.modifierNotches} reset, or the cumulative modifier
     * accounting keeps reserving headroom for uplifts that no longer affect any figure. The
     * repository, not RatingModifierService, is injected deliberately: the service depends on THIS
     * bean, and injecting it back would be a cycle.
     */
    private final com.helix.risk.repo.RatingModifierRepository ratingModifiers;

    /**
     * Configurable, parameter-routed scoring-approval policy engine. Optional (fails open to the
     * flat CREDIT_OFFICER gate when the bean/property is absent) so the deterministic figure path
     * never depends on it.
     */
    private final ScoringApprovalPolicyClient scoringApprovalPolicy;

    /**
     * Optional best-effort case-management mirror; bean absent when the workflow-service URL isn't
     * configured. The RATING_APPROVAL work-item mirrors the authoritative approval routing — a
     * mirror failure is swallowed by the client and never reaches this transaction (never blocks
     * a rating on a workflow outage).
     */
    private final com.helix.common.workflow.TaskClient taskClient;

    /**
     * The RATING_PD_MAP a MOVEMENT remaps PD through: the pack the rating was rated under, never the
     * one active now (owner decision 16). Its config-service read is prefetched by the controller
     * BEFORE the transaction opens; inside it, {@link PinnedPdPackResolver#resolveInTx} makes no call.
     */
    private final PinnedPdPackResolver pinnedPdPacks;

    private static final Logger log = LoggerFactory.getLogger(RiskService.class);

    /**
     * The rating OF RECORD resolver (roadmap D1): the jurisdiction's governed mode decides at read time whether the
     * Helix row (INTERNAL_OF_RECORD) or the bank system's grade (EXTERNAL_OF_RECORD) feeds capital and pricing. Absent
     * in a slice without it, which keeps every path on the Helix row.
     */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private RatingOfRecordService ratingOfRecord;

    /** G1: the database lock behind the rating confirm / approval's check-then-act on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    public RiskService(RatingEngine ratingEngine, CapitalEngine capitalEngine, PricingEngine pricingEngine,
                       FtpService ftpService, PeerPricingService peerPricing, ConfigClient config,
                       RiskMasterClient masters,
                       OriginationClient origination,
                       RatingRepository ratings, CapitalResultRepository capitalResults,
                       PricingResultRepository pricingResults, ActorDirectory roles, AuditService audit,
                       ModelInstanceRepository modelInstances, ModelAnswerRepository modelAnswers,
                       ModelDefinitionClient modelDefinitions,
                       RatingHistoryService ratingHistory,
                       com.helix.risk.repo.RatingModifierRepository ratingModifiers,
                       PinnedPdPackResolver pinnedPdPacks,
                       @org.springframework.beans.factory.annotation.Autowired(required = false)
                       ScoringApprovalPolicyClient scoringApprovalPolicy,
                       @org.springframework.beans.factory.annotation.Autowired(required = false)
                       com.helix.common.workflow.TaskClient taskClient) {
        this.ratingEngine = ratingEngine;
        this.capitalEngine = capitalEngine;
        this.pricingEngine = pricingEngine;
        this.ftpService = ftpService;
        this.peerPricing = peerPricing;
        this.config = config;
        this.masters = masters;
        this.origination = origination;
        this.ratings = ratings;
        this.capitalResults = capitalResults;
        this.pricingResults = pricingResults;
        this.roles = roles;
        this.audit = audit;
        this.modelInstances = modelInstances;
        this.modelAnswers = modelAnswers;
        this.modelDefinitions = modelDefinitions;
        this.ratingHistory = ratingHistory;
        this.ratingModifiers = ratingModifiers;
        this.pinnedPdPacks = pinnedPdPacks;
        this.scoringApprovalPolicy = scoringApprovalPolicy;
        this.taskClient = taskClient;
    }

    /** Theme U: the BUREAU scorecard inputs (facts of record through the hub). */
    private BureauScorecardInputs bureauInputs;

    @org.springframework.beans.factory.annotation.Autowired
    void setBureauInputs(BureauScorecardInputs bureauInputs) {
        this.bureauInputs = bureauInputs;
    }

    // ------------------------------------------------------------------- rating

    @Transactional
    public Rating rate(String reference, String actor) {
        CreditInputsDto in = origination.creditInputs(reference);
        if (!in.spreadConfirmed()) {
            throw ApiException.conflict("Spread must be analyst-confirmed before rating (PRD §4 gate)");
        }
        RulePackDto pdPack = config.activePack(in.jurisdiction(), "RATING_PD_MAP");
        RulePackDto lgdPack = config.activePack(in.jurisdiction(), "LGD_MAP");
        // Scorecard weights/bands/cut-points are pack-driven (versioned, dual-signed);
        // ConfigClient + RatingEngine degrade to the identical built-in constants.
        RulePackDto scorecardPack = config.activePack(in.jurisdiction(), "SCORECARD");
        // Theme U: a scorecard that declares BUREAU factors reads bureau FACTS OF RECORD (strict; INPUTS_MISSING 409,
        // nothing saved, when one cannot be read). Every shipped scorecard declares none: nothing is read, nothing moves.
        List<String> bureauFactors = ratingEngine.bureauFactorKeys(scorecardPack, in.jurisdiction());
        BureauScorecardInputs.Resolved bureau = bureauFactors.isEmpty() ? null
                : bureauInputs.resolve(in.counterpartyRef(), in.jurisdiction(), bureauFactors);
        RatingEngine.Computation c = ratingEngine.rate(in, pdPack, lgdPack, scorecardPack,
                bureau == null ? Map.of() : bureau.values());

        // Default: the deterministic scorecard is authoritative (behaviour-preserving).
        double score = c.score();
        String grade = c.grade();
        double pd = c.pd();
        String gradeSource = "SCORECARD";
        Map<String, Object> breakdown = new LinkedHashMap<>(c.breakdown());

        // OPT-IN (P1 item 10): when the resolved MODEL_DEFINITION is the rating model of record AND a
        // CONFIRMED model instance exists, the model-engine composite becomes the authoritative grade —
        // mapped through the SAME MasterScale ladder the scorecard uses. Any failure -> scorecard.
        ModelOfRecord mor = modelOfRecordInstance(reference, in);
        ModelInstance moi = mor == null ? null : mor.instance();
        if (moi != null) {
            score = moi.getCompositeScore();                 // 0-100, same scale as the scorecard score
            grade = MasterScale.fromScore(score);            // SAME score->grade ladder
            pd = pdPack.number(grade, c.pd());               // PD flows from the resulting grade via the pack
            gradeSource = "MODEL_OF_RECORD";
            breakdown.put("modelOfRecord", Map.of(
                    "modelKey", moi.getModelKey(), "modelVersion", moi.getModelVersion(),
                    "compositeScore", score,
                    "compositeBand", moi.getCompositeBand() == null ? "" : moi.getCompositeBand(),
                    "instanceId", moi.getId(),
                    "confirmedBy", moi.getConfirmedBy() == null ? "" : moi.getConfirmedBy()));
        }
        breakdown.put("gradeSource", gradeSource);           // provenance: SCORECARD | MODEL_OF_RECORD
        if (bureau != null) breakdown.put("bureauInputs", bureau.pin());   // Theme U: the bureau snapshot, pinned

        // ---- calibration pins (risk V109.15): the packs ACTUALLY used above, never re-read ----
        // The scorecard pin names the pack only when it scored the deal; RatingEngine's built-in
        // constants (config down / pack malformed) pin as ('BUILT_IN', 0).
        RulePackDto scorecardUsed = RatingEngine.BUILT_IN_SOURCE.equals(c.breakdown().get("scorecardSource"))
                ? null : scorecardPack;
        CalibrationPin pin = CalibrationPin.atRating(in.jurisdiction(), pdPack, lgdPack, scorecardUsed, moi);
        breakdown.put("pdCalibration", CalibrationPin.breakdownBlock(pdPack, grade, in.jurisdiction(),
                CalibrationPin.BASIS_STAMPED));
        // LGD provenance at the same grain: did the LGD_MAP itself carry the resolved key, or did the
        // engine's in-code default supply it? (The pin names the pack either way.)
        String lgdKey = RatingEngine.lgdKey(in);
        Map<String, Object> lgdCalibration = new LinkedHashMap<>();
        lgdCalibration.put("packCode", lgdPack.code());
        lgdCalibration.put("packVersion", lgdPack.version());
        lgdCalibration.put("key", lgdKey);
        lgdCalibration.put("servedByPack", lgdPack.payload() != null && lgdPack.payload().get(lgdKey) instanceof Number);
        breakdown.put("lgdCalibration", lgdCalibration);
        // U4 lane c: a guarantee cover moves LGD ONLY under an LGD_MAP in force that declares `guarantee_cover`, and only
        // here, on a fresh rating. No block (every shipped pack): no read, no key, the LGD byte-identical.
        GuaranteeCoverLgd.Result cover = null;
        if (!lgdPack.map(com.helix.common.facility.GuaranteeCoverLgdSchema.BLOCK).isEmpty()) {
            List<String> coverProblems = com.helix.common.facility.GuaranteeCoverLgdSchema.problems(lgdPack.payload());
            if (!coverProblems.isEmpty()) {
                throw ApiException.conflict("LGD_COVER_INVALID: the LGD_MAP in force (" + lgdPack.code() + " v"
                        + lgdPack.version() + ") declares a guarantee_cover block that does not pass its schema ("
                        + String.join("; ", coverProblems) + "); nothing was rated");
            }
            com.helix.risk.client.OriginationClient.GuaranteeCoversDto read = origination.guaranteeCovers(reference);
            List<GuaranteeCoverLgd.Cover> covers = new java.util.ArrayList<>();
            if (read.coversOfRecord() != null) {
                for (var g : read.coversOfRecord()) {
                    covers.add(new GuaranteeCoverLgd.Cover(g.id(), g.facilityRef(), g.schemeCode(), g.schemeVersion(),
                            g.amount(), g.currency()));
                }
            }
            // EAD is the requested amount, which is the primary facility's: only a cover on a facility inside EAD
            // counts (COVER_FACILITY_NOT_IN_EAD otherwise). No facility list: nothing counts.
            java.util.Set<String> inEad = new java.util.HashSet<>();
            if (in.facilities() != null) {
                for (var f : in.facilities()) {
                    if (f != null && f.primary() && f.reference() != null) inEad.add(f.reference());
                }
            }
            cover = GuaranteeCoverLgd.apply(lgdPack.map(com.helix.common.facility.GuaranteeCoverLgdSchema.BLOCK),
                    c.lgd(), c.ead(), in.currency(), inEad, covers);
            Map<String, Object> coverPin = new LinkedHashMap<>();
            coverPin.put("packCode", lgdPack.code());
            coverPin.put("packVersion", lgdPack.version());
            coverPin.putAll(cover.pin());
            coverPin.put("excluded", read.excluded() == null ? List.of() : read.excluded());
            breakdown.put("guaranteeCover", coverPin);
        }
        if (mor != null) {
            // Owner decision 17: the MODEL_DEFINITION version FLOATS. The pin records the instance's
            // resolved version; the definition version that authorised this grade-of-record decision
            // is recorded beside it. Neither proves which version last computed the composite.
            Map<String, Object> morPin = new LinkedHashMap<>();
            morPin.put("modelKey", moi.getModelKey());
            morPin.put("instanceModelVersion", moi.getModelVersion());
            morPin.put("resolvedDefinitionKey", mor.definition().recordKey());
            morPin.put("resolvedDefinitionVersion", mor.definition().version());
            morPin.put("versionsAgree", moi.getModelVersion() == mor.definition().version());
            morPin.put("note", "MODEL_DEFINITION versions float (owner decision 17): the composite was last "
                    + "recomputed under the instance's version; no recorded version pins that computation");
            breakdown.put("modelOfRecordPin", morPin);
        }
        if (PdCalibrationInspector.claimsUnevidencedImport(pdPack)) {
            log.warn("RATING_PD_MAP {} carries a calibration block without the full import evidence {} — "
                    + "rating {} is pinned RULE_PACK, not attributed to the module",
                    pin.pdLabel(), PdCalibrationInspector.IMPORT_EVIDENCE, reference);
        }
        boolean pdGradeServedByPack = PdCalibrationInspector.servesGrade(pdPack, grade);
        PdCalibrationInspector.Coverage pdCoverage = PdCalibrationInspector.coverage(pdPack);
        if (pdCoverage.partial()) {
            // Correction (i)#14: an already-active PARTIAL pack keeps its per-grade behaviour and is
            // stamped PARTIAL_PACK — never swapped whole to BUILT_IN at rating time.
            log.warn("rating {} at grade {} under PARTIAL RATING_PD_MAP {} (missing {}): PD {} served {}",
                    reference, grade, pin.pdLabel(), pdCoverage.missingGrades(), pd,
                    pdGradeServedByPack ? "by the pack" : "by the per-grade built-in fallback");
        }

        // The grade of record BEFORE this run — read before the new row is inserted, so a re-score
        // records a real movement rather than a null. Ordered (createdAt desc, id desc): the
        // creation timestamp is stored truncated, so the identity id is the only remaining sequence
        // between two runs inside the same second (the same currency rule RatingTrailService uses).
        Rating priorRow = ratings
                .findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        String priorGradeOfRecord = priorRow == null ? null : priorRow.getFinalGrade();
        // R10-A: a re-score sets the grade of record from the model again, so every modifier
        // CONFIRMED against the PREVIOUS row is subsumed by it — exactly as an override subsumes
        // them. Without this the old rows keep reading CONFIRMED on the deal's modifier board while
        // the grade they moved no longer exists. Nothing is deleted; the rows go SUPERSEDED with the
        // reason recorded, and the movement each made stays on the append-only rating history.
        ModifierWithdrawal withdrawn = priorRow == null ? ModifierWithdrawal.NONE
                : supersedeConfirmedModifiers(priorRow, actor, reference,
                        "Re-score by %s produced a new rating of record for %s".formatted(actor, reference));
        if (withdrawn.any()) {
            ratings.save(priorRow);
        }
        // The withdrawal is stamped onto the FRESH row's provenance as well as onto its own audit
        // event: this is why the new grade of record sits on the model grade even though two named
        // humans had signed off an uplift, so the row that carries the grade must carry the reason.
        // Always written, count 0 included, so that an absent block (a row scored before this
        // provenance existed) can never be mistaken for a withdrawal-free scoring run.
        breakdown.put("supersededModifiers", withdrawn.detail());
        // The FOOTING the ratios behind this grade were computed on. Origination publishes the
        // ratio set on an ANNUALISED basis -- a six-month stub's flows scaled x2.0 -- because those
        // are the ratios the grade and the covenant norms are set against. A grade derived that way
        // is a materially different statement from one derived from a full audited year, and
        // nothing on the rating said which it was: risk-service received latestPeriodMonths and
        // latestAnnualisationFactor and then read neither, so the provenance stopped at the service
        // boundary and the credit paper could not explain its own figures.
        //
        // Always written, unknown included, under the same discipline as the block above: an absent
        // key must never be mistakable for "this grade came off a clean full year". `known` false is
        // a deal whose spread predates the provenance, which is a different fact from a factor of
        // 1.0, and conflating the two is exactly the absent-is-not-zero error this codebase keeps
        // paying for elsewhere.
        Map<String, Object> footing = new LinkedHashMap<>();
        footing.put("known", in.annualisationKnown());
        footing.put("periodMonths", in.latestPeriodMonths());
        footing.put("annualisationFactor", in.latestAnnualisationFactor());
        footing.put("annualised", in.annualised());
        breakdown.put("ratioFooting", footing);

        Rating rating = new Rating();
        rating.setApplicationReference(reference);
        // The obligor is already in hand on the credit-inputs snapshot — stamping it here is what
        // makes rating history obligor-keyed without a fan-out through origination-service.
        rating.setCounterpartyRef(in.counterpartyRef());
        rating.setSegment(in.segment());
        rating.setModelScore(score);
        rating.setModelGrade(grade);
        rating.setFinalGrade(grade);
        rating.setPd(pd);
        rating.setLgd(cover == null ? c.lgd() : cover.lgd());   // LGD/EAD are grade-independent — unchanged
        rating.setEad(c.ead());
        rating.setJurisdiction(in.jurisdiction());
        pin.applyTo(rating, CalibrationPin.BASIS_STAMPED);
        rating.setScoreBreakdown(breakdown);
        // Route the scoring (score) approval per the configurable SCORING_APPROVAL_POLICY. This is a
        // GATE, never a figure change: the grade/PD/LGD/EAD above are untouched by the routing.
        applyScoringApproval(rating, new Params(rating.getEad(), grade, scoreBand(score),
                0, false, in.segment(), in.jurisdiction()));
        Rating saved = ratings.save(rating);

        // Deterministic figure path → SYSTEM actor; a human analyst proposes and an approver confirms.
        // `supersededModifierCount` is ALWAYS on the detail map, 0 included: this event is the one a
        // reader of the deal's trail cannot miss, so it must never be silent about a re-score having
        // withdrawn confirmed uplift (the withdrawal itself carries its own HUMAN-stamped event).
        // The keys are FLAT scalars in the `supersededModifier*` family, like every other key on this
        // event — deliberately NOT the nested `supersededModifiers` block the score breakdown carries,
        // so no consumer can meet one name holding two shapes.
        // The sentence is APPENDED to the already-formatted summary, never concatenated into the
        // format string: it carries counterparty-supplied names, and a '%' in one would otherwise
        // throw out of the middle of a rating run.
        String proposedSummary =
                "%s computed grade %s (score %.1f, PD %.2f%%) — analyst proposes, approver confirms"
                        .formatted(gradeSource.equals("MODEL_OF_RECORD") ? "Rating model of record" : "Scorecard",
                                grade, score, pd * 100);
        if (withdrawn.any()) {
            proposedSummary = proposedSummary + "; " + withdrawn.sentence();
        }
        // A LinkedHashMap, not Map.of: the detail carries 12 pairs (Map.of stops at 10), and the
        // original eight keys keep their order ahead of the calibration pin.
        Map<String, Object> proposedDetail = new LinkedHashMap<>();
        proposedDetail.put("grade", grade);
        proposedDetail.put("score", score);
        proposedDetail.put("pd", pd);
        proposedDetail.put("gradeSource", gradeSource);
        proposedDetail.put("supersededModifierCount", withdrawn.count());
        proposedDetail.put("supersededModifierNotches", withdrawn.notches());
        proposedDetail.put("supersededModifierUpliftNotches", withdrawn.upliftNotches());
        proposedDetail.put("supersededModifierParties", withdrawn.parties());
        proposedDetail.put("pdPack", pin.pdLabel());
        proposedDetail.put("calibrationSource", pin.calibrationSource());
        proposedDetail.put("calibrationRef", pin.calibrationRef() == null ? "" : pin.calibrationRef());
        proposedDetail.put("pdGradeServedByPack", pdGradeServedByPack);
        audit.engine("RATING_PROPOSED", "Application", reference, proposedSummary, proposedDetail);
        // Append-only history row for the movement (same transaction as the rating row above).
        ratingHistory.recordProposed(saved, priorGradeOfRecord, in.jurisdiction());
        raiseRatingApprovalTask(saved, "Score proposed: grade " + grade, actor);
        return saved;
    }

    /** A promoted model-of-record instance and the MODEL_DEFINITION resolution that authorised it. */
    private record ModelOfRecord(ModelInstance instance, ResolvedModel definition) {
    }

    /**
     * The confirmed model instance IFF the deal's resolved MODEL_DEFINITION is the rating model of
     * record and a CONFIRMED instance with a computed composite exists; else null (scorecard fallback).
     * Resilient: any resolve/parse/repo failure -> null (never blocks the deterministic figure path).
     *
     * <p>This is the ONE place a scoring-model composite becomes a credit-consequential figure, so
     * it is also where the AI boundary is closed for good. Three independent facts have to hold,
     * and the instance is refused unless all three do:</p>
     * <ol>
     *   <li>a named human CONFIRMED it — and {@code ModelEngine.confirm} refuses (403) while any
     *       AI recommendation is unadopted, and refuses the adopter as the confirmer;</li>
     *   <li>its composite is greater than zero — and the scorer WITHHOLDS the composite while any
     *       scored question carries an unadopted recommendation, so such an instance has no figure
     *       to promote;</li>
     *   <li><b>no AI-sourced answer row remains on it.</b> Read from the rows rather than inferred,
     *       because (1) and (2) were both evaluated when the instance was last written: an instance
     *       confirmed BEFORE AI answers were excluded from the scored set sits in the database
     *       already CONFIRMED and already carrying a non-zero composite computed from AI values,
     *       and only looking at the rows can see that. This is the check that makes "a machine
     *       never produces a credit-consequential figure" true of data already on disk, and not
     *       merely of data written from here on — so it tests the PREDICATE
     *       ({@link AnswerSnapshot#isRecommendation}) and not one source string, which is what
     *       keeps it honest across a change to what the machine sources are called.</li>
     * </ol>
     */
    private ModelOfRecord modelOfRecordInstance(String reference, CreditInputsDto in) {
        try {
            ResolvedModel rm = modelDefinitions.resolve(in.jurisdiction(), in.sector(), in.segment());
            if (rm == null || !ModelDefs.parse(rm.payload()).ratingModelOfRecord()) return null;
            ModelInstance mi = modelInstances.findByApplicationReference(reference).orElse(null);
            if (mi == null || !"CONFIRMED".equals(mi.getStatus()) || mi.getCompositeScore() <= 0) return null;
            // EVERY machine provenance, tested through AnswerSnapshot.isRecommendation rather than
            // by querying one source string. A query for "AI" alone would have gone quietly blind
            // the moment /suggest started writing HEURISTIC -- which is the truthful label for
            // StandaloneScorer, since it calls no model -- and this is the one layer that is
            // evaluated when the instance is READ rather than when it is written, so it is exactly
            // the layer that must still be right about rows some earlier version put on disk. A
            // value-less row is not a carrier: it holds provenance for a slot that is now empty.
            List<ModelAnswer> machineSourced = modelAnswers.findByInstanceIdOrderByIdAsc(mi.getId())
                    .stream()
                    .filter(a -> AnswerSnapshot.isRecommendation(a.getSource()))
                    .filter(a -> a.getValueText() != null && !a.getValueText().isBlank())
                    .toList();
            if (!machineSourced.isEmpty()) {
                log.warn("model instance {} for {} still carries {} machine-sourced answer(s) {} [{}]; "
                                + "refusing it as the grade of record — scorecard fallback",
                        mi.getId(), reference, machineSourced.size(),
                        machineSourced.stream().map(ModelAnswer::getQuestionKey).toList(),
                        machineSourced.stream().map(ModelAnswer::getSource).distinct().toList());
                return null;
            }
            return new ModelOfRecord(mi, rm);
        } catch (Exception e) {
            log.warn("model-of-record resolution failed for {} ({}); scorecard fallback", reference, e.getMessage());
            return null;
        }
    }

    /**
     * A named human moves the grade of record. PD is remapped through the rating's PINNED
     * RATING_PD_MAP ({@code pinned}, read by the controller before this transaction opened), not the
     * pack active now — so activating a new calibration never reaches an existing rating through an
     * override either.
     */
    @Transactional
    public Rating overrideRating(String reference, RiskDtos.OverrideRatingRequest req, String actor,
                                 PinnedPdPackResolver.Prefetched pinned) {
        Rating rating = latestRating(reference);
        String proposed = req.proposedGrade().toUpperCase();
        if (!MasterScale.GRADES.contains(proposed)) {
            throw ApiException.badRequest("Unknown grade: " + proposed);
        }
        if (!RiskDtos.REASON_CODES.contains(req.reasonCode())) {
            throw ApiException.badRequest("reasonCode must be one of " + RiskDtos.REASON_CODES);
        }
        // Notch authority is resolved from the ACTOR_ROLE master (G1), never req.role();
        // the request-body role remains only an advisory claim, not a grant.
        int limit = resolveNotchLimit(actor);

        // ---- two DIFFERENT notch figures, deliberately ----
        //
        // (1) The AUTHORITY figure is measured against the MODEL grade and stays that way. The
        //     per-role ceiling caps how far a human may pull the grade of record AWAY FROM THE
        //     MODEL, not the size of one step: otherwise an ANALYST capped at 1 notch could walk a
        //     deal five notches down in five requests. `deviationFromModel` is that magnitude.
        // (2) The MOVEMENT figure is measured against the grade of record immediately BEFORE this
        //     override, in the canonical convention (positive = DOWNGRADE — MasterScale
        //     .downgradeNotches, identical to portfolio-service GradeLadder). That is the honest
        //     answer to "how far did this human move the grade?" on a second override, where the
        //     legacy model-relative field cannot be.
        String priorGradeOfRecord = rating.getFinalGrade();
        @SuppressWarnings("deprecation")
        int legacySignedNotches = MasterScale.notches(rating.getModelGrade(), proposed); // + = UPGRADE (legacy sign)
        int deviationFromModel = Math.abs(legacySignedNotches);
        int notchMovement = MasterScale.downgradeNotches(priorGradeOfRecord, proposed); // + = DOWNGRADE
        if (deviationFromModel == 0) {
            throw ApiException.badRequest("Proposed grade equals the model grade — nothing to override");
        }
        if (deviationFromModel > limit) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '%s' may override at most %d notch(es) away from the model grade; a %d-notch %s override must be escalated to a higher authority"
                            .formatted(actor, limit, deviationFromModel,
                                    legacySignedNotches > 0 ? "upgrade" : "downgrade"));
        }

        String jurisdiction = jurisdictionOf(reference);
        // The PINNED pack, verified against the row the prefetch read. No call is made here.
        PinnedPdPackResolver.Resolution remap = pinnedPdPacks.resolveInTx(rating, pinned);
        RulePackDto pdPack = remap.pack();
        rating.setFinalGrade(proposed);
        rating.setOverridden(true);
        rating.setOverrideNotches(legacySignedNotches);
        rating.setOverrideNotchMovement(notchMovement);
        rating.setReasonCode(req.reasonCode());
        rating.setOverrideNote(req.note());
        rating.setOverriddenBy(actor);
        // R10-A: the last human to move the grade of record by ANY path (override or a confirmed
        // rating modifier). The rating-confirm maker-checker rule reads this, so a modifier cannot
        // be used to reach a grade its own mover then signs off.
        rating.setGradeMovedBy(actor);
        // Escalation flag is unchanged: a >= 2-notch DEVIATION from the model grade, the same
        // magnitude the authority gate uses.
        rating.setEscalated(deviationFromModel >= 2);
        rating.setPd(pdPack.number(proposed, rating.getPd()));
        // A PARTIAL pinned pack that lacks the new grade keeps the PRIOR PD (pre-existing behaviour,
        // correction (i)#14) — made visible on the event and the breakdown, not changed.
        boolean pdGradeServedByPack = PdCalibrationInspector.servesGrade(pdPack, proposed);
        stampLegacyPin(rating, remap, jurisdiction);
        rating.setConfirmed(false);   // override re-opens the confirmation gate
        // An override sets the grade of record ABSOLUTELY, so every modifier confirmed against the
        // previous grade is subsumed by it: the rows are marked SUPERSEDED and the cumulative
        // counter is cleared, or the modifier engine would keep reserving cumulative headroom for
        // an uplift that no longer affects any figure (and the screen would report notches the
        // grade does not carry).
        // The withdrawal stamps its own RATING_MODIFIER_SUPERSEDED event, attributed to this actor,
        // so the uplift two humans signed off is not set aside silently by the override below.
        ModifierWithdrawal overrideWithdrawal = supersedeConfirmedModifiers(rating, actor, reference,
                "Override to %s by %s set the grade of record absolutely".formatted(proposed, actor));
        // ...and the RESPONSE says so too, under the same key the re-score path uses. The audit
        // event alone was not enough: an event is something you find later if you think to look,
        // whereas the override's own answer is what the screen that issued it actually renders. This
        // path is the one the policy rationale is written about — a CRO override is precisely where
        // signed-off uplift gets set aside — and it was the half left without a receipt.
        //
        // Copied rather than mutated in place: scoreBreakdown is a JSON-converted Map, and
        // Hibernate's dirty check compares the CONVERTED value, so an in-place put on the loaded
        // instance is not reliably detected and the key can silently fail to persist.
        Map<String, Object> ovBreakdown = new LinkedHashMap<>(
                rating.getScoreBreakdown() == null ? Map.of() : rating.getScoreBreakdown());
        ovBreakdown.put("supersededModifiers", overrideWithdrawal.detail());
        ovBreakdown.put("pdCalibration", CalibrationPin.breakdownBlock(pdPack, proposed, jurisdiction, remap.basis()));
        rating.setScoreBreakdown(ovBreakdown);
        // Re-route the scoring approval against the OVERRIDDEN params (final grade + override
        // magnitude). Still a gate, never a figure change — finalGrade/PD above are authoritative.
        // Jurisdiction via jurisdictionOf(...); segment is the rating's own persisted value.
        // The policy's `overrideNotchesGte` predicate is |deviation from the model| — a "deep
        // override" is a deep DEVIATION, so the routing figure matches the authority figure above.
        applyScoringApproval(rating, new Params(rating.getEad(), proposed, scoreBand(rating.getModelScore()),
                legacySignedNotches, true, rating.getSegment(), jurisdiction));
        Rating saved = ratings.save(rating);

        Map<String, Object> overrideDetail = new LinkedHashMap<>();
        overrideDetail.put("model_grade", rating.getModelGrade());
        overrideDetail.put("final_grade", proposed);
        // LEGACY key, legacy sign (+ = upgrade), model-relative — kept so existing readers of the
        // audit trail are byte-compatible.
        overrideDetail.put("override_notches", legacySignedNotches);
        // CANONICAL movement: from the grade of record, + = DOWNGRADE.
        overrideDetail.put("prior_grade", priorGradeOfRecord);
        overrideDetail.put("notch_movement", notchMovement);
        overrideDetail.put("reason_code", req.reasonCode());
        overrideDetail.put("approver_id", actor);
        overrideDetail.put("escalated", saved.isEscalated());
        // Which calibration the PD was remapped through, and why that one (PINNED | PINNED_BUILT_IN |
        // PINNED_SCORING_PACK | UNPINNED_ACTIVE | UNPINNED_BUILT_IN_OUTAGE).
        overrideDetail.put("pd_remap_pack", remap.label());
        overrideDetail.put("pd_remap_basis", remap.basis());
        overrideDetail.put("pd_grade_served_by_pack", pdGradeServedByPack);
        audit.human(actor, "RATING_OVERRIDDEN", "Application", reference,
                "Override %s -> %s (%+d notch from the grade of record) reason %s".formatted(
                        priorGradeOfRecord, proposed, notchMovement, req.reasonCode()),
                overrideDetail);
        // Append-only history row: the first override stays recoverable after the second one
        // overwrites the mutable rating row.
        ratingHistory.recordOverridden(saved, priorGradeOfRecord, jurisdiction, actor,
                req.reasonCode(), req.note());
        raiseRatingApprovalTask(saved, "Override to " + proposed + " (" + notchMovement + " notch)", actor);
        return saved;
    }

    @Transactional
    public Rating confirmRating(String reference, String actor) {
        // G1: two approvers confirming the same deal's rating at once serialise on the deal — the second waits and
        // then reads the first one's confirm, as it would have in turn. FIRST statement, before the read.
        keyedLock.lock("rating-confirm", reference);
        Rating rating = latestRating(reference);
        // G1: confirm is authoritative (it unlocks DoA routing). The required authority is now
        // resolved from the configurable SCORING_APPROVAL_POLICY (persisted on the rating when it
        // was scored/overridden), floored at CREDIT_OFFICER — so ordinary scores keep the exact
        // pre-existing flat gate, while a large-exposure / deep-override / sub-investment score
        // routes to CREDIT_COMMITTEE / CRO. Authority is resolved from the ACTOR_ROLE master,
        // never a request-body role.
        int requiredRank = requiredConfirmRank(rating);
        if (actorAuthorityRank(actor) < requiredRank) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '" + actor + "' is not authorised to confirm this score — needs "
                            + requiredAuthorityLabel(rating) + " authority or higher");
        }
        // Phase C — maker != checker: a human maker exists only when a grade was overridden.
        // The overrider cannot rubber-stamp their own override; a pure engine rating (no human
        // overrider) may be confirmed by any authorised approver.
        if (rating.getOverriddenBy() != null && actor.equalsIgnoreCase(rating.getOverriddenBy())) {
            throw ApiException.forbiddenAutonomy(
                    "Confirmer '" + actor + "' cannot confirm a rating they themselves overrode — maker must differ from checker");
        }
        // R10-A: the same rule for a grade moved by a CONFIRMED RATING MODIFIER. A modifier is not
        // an override (it sets none of the override metadata), so `overriddenBy` above cannot see
        // it — but the accountability rule is identical: nobody signs off a grade of record they
        // themselves moved, whichever path moved it.
        if (rating.getGradeMovedBy() != null && actor.equalsIgnoreCase(rating.getGradeMovedBy())) {
            throw ApiException.forbiddenAutonomy(
                    "Confirmer '" + actor + "' last moved this grade of record themselves — maker must differ from checker");
        }
        rating.setConfirmed(true);
        rating.setConfirmedBy(actor);
        rating.setConfirmedAt(Instant.now());
        // A confirmation always means "approved" — its downstream contract (DecisionService checks
        // confirmed()) is unchanged. When approval was required, the approval status flips APPROVED.
        if (Boolean.TRUE.equals(rating.getApprovalRequired())) {
            rating.setApprovalStatus("APPROVED");
        }
        audit.human(actor, "RATING_CONFIRMED", "Application", reference,
                "Approver confirmed final grade %s (%s authority)".formatted(
                        rating.getFinalGrade(), requiredAuthorityLabel(rating)),
                Map.of("final_grade", rating.getFinalGrade(),
                        "required_authority", requiredAuthorityLabel(rating),
                        "approval_status", rating.getApprovalStatus() == null ? "NOT_REQUIRED" : rating.getApprovalStatus()));
        Rating saved = ratings.save(rating);
        // Append-only history row. A confirm moves no grade (notchMovement 0) but IS a transition of
        // the authoritative rating — recording it is what makes the gate visible in the history.
        ratingHistory.recordConfirmed(saved, actor);
        // Best-effort close of the mirrored RATING_APPROVAL work-item — as THIS service on behalf of the
        // confirmer. Completing it AS the confirmer was refused whenever the queue had assigned the row to
        // someone else, and the refusal was swallowed; the close runs after commit and a refusal is logged + audited instead.
        if (taskClient != null) {
            taskClient.closeMirrorAfterCommit(com.helix.common.workflow.TaskClient.MirrorClose.of("Rating", reference,
                    "RATING_APPROVAL", "RATING:" + reference, actor, "RATING_CONFIRMED",
                    "Score " + saved.getFinalGrade() + " approved by " + actor));
        }
        return saved;
    }

    /**
     * Read view of the configurable scoring-approval routing on the latest rating (requireApproval,
     * requiredAuthority, status). Additive — does not touch any authoritative figure.
     */
    @Transactional(readOnly = true)
    public Map<String, Object> scoringApproval(String reference) {
        Rating r = latestRating(reference);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("applicationReference", reference);
        m.put("finalGrade", r.getFinalGrade());
        m.put("approvalRequired", r.getApprovalRequired());
        m.put("requiredAuthority", requiredAuthorityLabel(r));
        m.put("approvalStatus", r.getApprovalStatus() == null ? "NOT_REQUIRED" : r.getApprovalStatus());
        m.put("confirmed", r.isConfirmed());
        m.put("overridden", r.isOverridden());
        // LEGACY (model-relative, + = upgrade) — kept for existing readers; see Rating.overrideNotches.
        m.put("overrideNotches", legacyOverrideNotches(r));
        // CANONICAL movement from the grade of record (+ = DOWNGRADE, GradeLadder convention).
        m.put("overrideNotchMovement", r.getOverrideNotchMovement());
        return m;
    }

    /** Reads the deprecated legacy notch field in one place, so the warning is suppressed once. */
    @SuppressWarnings("deprecation")
    private static int legacyOverrideNotches(Rating r) {
        return r.getOverrideNotches();
    }

    /**
     * Simulate the SCORING_APPROVAL_POLICY routing for hypothetical scored-rating parameters —
     * read-only, NON-persisting. Reuses the exact evaluation logic ({@link #resolveApproval}) that
     * the real rating path uses in {@link #applyScoringApproval}, so the simulated routing is
     * byte-identical to what a scored rating with the same params would receive. No rating is read,
     * written or mutated; nothing is persisted. Powers the Approval-Rules matrix "simulate routing"
     * panel. Returns {matchedRuleId, requireApproval, requiredAuthority}.
     */
    public Map<String, Object> simulateScoringApproval(Params params) {
        Resolution res = resolveApproval(params);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("matchedRuleId", res.ruleId());
        m.put("requireApproval", res.requireApproval());
        m.put("requiredAuthority", res.requiredAuthority());
        return m;
    }

    // ------------------------------------------------------ scoring-approval routing (gate only)

    /**
     * Resolve the routing via the optional policy client, failing open to the flat CREDIT_OFFICER
     * gate when the (optional) bean is absent — the single evaluation path shared by the persisting
     * rating gate ({@link #applyScoringApproval}) and the read-only simulate endpoint.
     */
    private Resolution resolveApproval(Params params) {
        return scoringApprovalPolicy == null
                ? ScoringApprovalPolicyClient.FLAT
                : scoringApprovalPolicy.resolve(params);
    }

    /** Resolve + persist the SCORING_APPROVAL_POLICY routing onto a scored/overridden rating. */
    private void applyScoringApproval(Rating rating, Params params) {
        Resolution res = resolveApproval(params);
        rating.setApprovalRequired(res.requireApproval());
        rating.setRequiredAuthority(res.requiredAuthority());
        rating.setApprovalStatus(res.requireApproval() ? "PENDING_APPROVAL" : "NOT_REQUIRED");
    }

    /** Best-effort RATING_APPROVAL work-item, routed to a queue derived from the required authority. */
    private void raiseRatingApprovalTask(Rating r, String reason, String actor) {
        if (taskClient == null) return;
        if (!Boolean.TRUE.equals(r.getApprovalRequired()) || !"PENDING_APPROVAL".equals(r.getApprovalStatus())) {
            return;
        }
        String authority = requiredAuthorityLabel(r);
        taskClient.createTask("Rating", r.getApplicationReference(), "RATING_APPROVAL",
                "RATING_APPROVAL_" + authority, null, "RATING:" + r.getApplicationReference(), null, actor,
                Map.of("ratingId", r.getId(),
                        "requiredAuthority", authority,
                        "finalGrade", r.getFinalGrade() == null ? "" : r.getFinalGrade(),
                        "reason", reason == null ? "" : reason));
    }

    /** The required confirm authority string, floored at CREDIT_OFFICER (the legacy baseline gate). */
    private String requiredAuthorityLabel(Rating r) {
        String a = r.getRequiredAuthority();
        return (a == null || a.isBlank()) ? "CREDIT_OFFICER" : a.toUpperCase();
    }

    /** Required confirm rank = max(baseline CREDIT_OFFICER, policy-resolved authority rank). */
    private int requiredConfirmRank(Rating r) {
        int resolved = AUTHORITY_RANK.getOrDefault(requiredAuthorityLabel(r), BASELINE_AUTHORITY_RANK);
        return Math.max(BASELINE_AUTHORITY_RANK, resolved);
    }

    /**
     * The actor's maximum authority rank on the rating-confirm ladder, resolved from the roles the
     * ACTOR_ROLE master grants them (never a request-body role). A cold-start directory outage
     * fails open (MAX_VALUE), consistent with {@link #resolveNotchLimit(String)} / ActorDirectory.
     */
    private int actorAuthorityRank(String actor) {
        Set<String> actorRoles = roles.rolesFor(actor);
        if (actorRoles == null) return Integer.MAX_VALUE;   // directory outage — fail open
        return actorRoles.stream()
                .mapToInt(role -> AUTHORITY_RANK.getOrDefault(role.toUpperCase(), 0))
                .max().orElse(0);
    }

    /** Coarse score band (STRONG / ADEQUATE / WEAK) — matches the model-scoring band cut-points. */
    private static String scoreBand(double score) {
        if (score >= 67) return "STRONG";
        if (score >= 45) return "ADEQUATE";
        return "WEAK";
    }

    /**
     * The actor's maximum override-notch authority, resolved from the roles the ACTOR_ROLE
     * master grants them (G1) — never a request-body role. A cold-start directory outage
     * fails open (99), consistent with ActorDirectory parity. The per-role notch ceilings
     * themselves come from the admin-configurable {@code OVERRIDE_ROLE} master (see
     * {@link #notchLimitsByRole()}); the built-in {@link #NOTCH_LIMITS} is the config-outage fallback.
     */
    private int resolveNotchLimit(String actor) {
        Set<String> actorRoles = roles.rolesFor(actor);
        if (actorRoles == null) return 99;   // directory outage — fail open
        Map<String, Integer> limits = notchLimitsByRole();
        return actorRoles.stream()
                .mapToInt(r -> limits.getOrDefault(r.toUpperCase(), 0))
                .max().orElse(0);
    }

    /**
     * Per-role override-notch ceilings, resolved from the admin-configurable {@code OVERRIDE_ROLE}
     * CODE_VALUE master (the notch is each role's {@code score}). Falls back to the conservative
     * built-in {@link #NOTCH_LIMITS} — byte-identical to the seeded values — when config-service is
     * unreachable or the domain carries no scored values, so notch enforcement never depends on a
     * config outage. Editing the master's scores changes the enforced limits with no code change.
     */
    private Map<String, Integer> notchLimitsByRole() {
        Map<String, Integer> configured = masters.codeValueScores(OVERRIDE_ROLE_DOMAIN);
        if (configured.isEmpty()) {
            return NOTCH_LIMITS;
        }
        // Merge PER-ROLE over the built-in floor: a partial/malformed OVERRIDE_ROLE master (one that
        // omits or fails to score a role) must NOT silently zero that role's ceiling — it falls back
        // to the conservative built-in for any canonical role the master doesn't cover.
        Map<String, Integer> merged = new java.util.HashMap<>(NOTCH_LIMITS);
        merged.putAll(configured);
        return merged;
    }

    // ------------------------------------------- rating-modifier hooks (R10-A)
    // Three narrow hooks so the rating-MODIFIER path REUSES the mechanics that already move a grade
    // of record, instead of growing a second, subtly-different copy of them.

    /**
     * The actor's maximum notch authority — the SAME ceiling {@link #overrideRating} enforces,
     * resolved from the OVERRIDE_ROLE master via the actor's ACTOR_ROLE roles. Exposed so a
     * confirmed rating MODIFIER cannot become a way around it. Note the unit the caller must
     * compare against: the ceiling caps the DEVIATION OF THE GRADE OF RECORD FROM THE MODEL GRADE,
     * not the size of one step — otherwise a series of 1-notch modifiers would walk a deal as far as
     * it liked past an authority nobody holds.
     */
    @Transactional(readOnly = true)
    public int notchAuthorityLimit(String actor) {
        return resolveNotchLimit(actor);
    }

    /**
     * The DEVIATION magnitude an actor's notch authority is measured against: |notches between the
     * rating's model grade and {@code candidateGrade}|, in the same model-relative magnitude
     * {@link #overrideRating} uses for its ceiling check. Exposed so the modifier path asks the
     * question in exactly the same unit rather than re-deriving it.
     */
    @SuppressWarnings("deprecation")
    public int deviationFromModelGrade(Rating rating, String candidateGrade) {
        return Math.abs(MasterScale.notches(rating.getModelGrade(), candidateGrade));
    }

    /**
     * Applies a NON-OVERRIDE movement of the grade of record — today: a CONFIRMED rating modifier —
     * with byte-identical mechanics to {@link #overrideRating}: the grade of record is set, the PD is
     * remapped through the rating's PINNED RATING_PD_MAP (the pack it was rated under, owner decision 16 —
     * never the one active now), the confirmation gate re-opens, the
     * SCORING_APPROVAL_POLICY is re-routed against the resulting MODEL-RELATIVE deviation (so the
     * shipped {@code deep-override -> CRO} tier fires for a deep modifier exactly as it does for a
     * deep override), the routed RATING_APPROVAL work-item is raised, and an append-only
     * {@link com.helix.risk.entity.RatingHistory} OVERRIDDEN row records the movement with its named
     * human — which is what puts it on the rating trail.
     *
     * <p>Deliberately does NOT touch {@code modelGrade}, {@code modelScore}, LGD, EAD, or any
     * override metadata ({@code overridden} / {@code overrideNotches} /
     * {@code overrideNotchMovement} / {@code reasonCode} / {@code overriddenBy}): a modifier is not
     * an override and must not be reported as one. {@code gradeMovedBy} IS stamped, because the
     * confirm-gate maker-checker rule is the same for both paths.</p>
     *
     * @return the saved rating
     */
    @Transactional
    public Rating applyGradeOfRecordMovement(Rating rating, String newGrade, String jurisdiction,
                                             String actor, String reasonCode, String note,
                                             String taskReason, PinnedPdPackResolver.Prefetched pinned) {
        String grade = newGrade == null ? "" : newGrade.toUpperCase();
        if (!MasterScale.GRADES.contains(grade)) {
            throw ApiException.badRequest("Unknown grade: " + newGrade);
        }
        String priorGradeOfRecord = rating.getFinalGrade();
        // The PINNED pack (owner decision 16), verified against the row the prefetch read.
        PinnedPdPackResolver.Resolution remap = pinnedPdPacks.resolveInTx(rating, pinned);
        RulePackDto pdPack = remap.pack();
        rating.setFinalGrade(grade);
        rating.setPd(pdPack.number(grade, rating.getPd()));
        stampLegacyPin(rating, remap, jurisdiction);
        // Copied, not mutated in place (Hibernate compares the CONVERTED JSON on its dirty check).
        Map<String, Object> mvBreakdown = new LinkedHashMap<>(
                rating.getScoreBreakdown() == null ? Map.of() : rating.getScoreBreakdown());
        mvBreakdown.put("pdCalibration", CalibrationPin.breakdownBlock(pdPack, grade, jurisdiction, remap.basis()));
        rating.setScoreBreakdown(mvBreakdown);
        rating.setGradeMovedBy(actor);
        rating.setConfirmed(false);   // a moved grade must be re-approved, exactly as after an override
        // Routing figure = the model-relative deviation in the LEGACY sign the policy predicate
        // speaks (+ = upgrade), identical to what overrideRating passes; `overridden` is true
        // because the grade of record no longer is the model's, which is what the predicate means.
        applyScoringApproval(rating, new Params(rating.getEad(), grade, scoreBand(rating.getModelScore()),
                legacyDeviationSigned(rating.getModelGrade(), grade), true,
                rating.getSegment(), jurisdiction));
        Rating saved = ratings.save(rating);
        // Append-only history row — the modifier movement is recoverable from the schema, not just
        // from a narrative audit event, and the rating trail is built over exactly this table.
        ratingHistory.recordOverridden(saved, priorGradeOfRecord, jurisdiction, actor, reasonCode, note);
        raiseRatingApprovalTask(saved, taskReason, actor);
        return saved;
    }

    /**
     * After a movement remapped PD through {@code remap}: a legacy row that carried no PD pin of its
     * own now truthfully does (STAMPED_ON_MOVE) — except after an outage-time built-in remap, which
     * is left unpinned so the row is not bound to the built-in table once config-service recovers.
     * Also fills a missing jurisdiction (a pre-V109.15 row whose history could not supply one).
     */
    private static void stampLegacyPin(Rating rating, PinnedPdPackResolver.Resolution remap, String jurisdiction) {
        if (remap.stampsPin()) {
            CalibrationPin.applyPdPinOnly(rating, remap.pack());
        }
        if (rating.getJurisdiction() == null && jurisdiction != null && !jurisdiction.isBlank()) {
            rating.setJurisdiction(jurisdiction);
        }
    }

    /** The legacy, model-relative signed deviation the SCORING_APPROVAL_POLICY predicate speaks. */
    @SuppressWarnings("deprecation")
    private static int legacyDeviationSigned(String modelGrade, String grade) {
        return MasterScale.notches(modelGrade, grade);
    }

    /**
     * Marks every CONFIRMED modifier on this rating row SUPERSEDED and clears the cumulative
     * counter, because the movement about to be applied sets the grade of record absolutely.
     *
     * <p><b>It also STAMPS THE WITHDRAWAL.</b> What this method sets aside is a maker-checker'd
     * decision — a guarantee or parent/sovereign support that one named human proposed and a
     * DIFFERENT named human confirmed — so "the rows are recoverable by querying
     * {@code rating_modifiers} for status SUPERSEDED" is not an audit trail. A single
     * {@code RATING_MODIFIER_SUPERSEDED} event is written per movement, naming the count, the signed
     * notches, the credit-enhancement parties whose support stops counting and the approvers whose
     * sign-off is being set aside. It is stamped to the NAMED HUMAN who asked for the movement
     * (audit.human, falling back to the engine only when there is no actor at all), not to the
     * engine by default: the re-score/override FIGURES are deterministic, but withdrawing someone
     * else's signed-off uplift is an act of authority and must be attributable. The detail map is
     * deliberately NOT keyed {@code grade}/{@code final_grade}/{@code to_grade} — the UI's
     * audit-fallback rating trail reads those keys off every {@code RATING_*} event, and a
     * withdrawal moves no grade of its own.</p>
     *
     * <p>Deliberately NOT wrapped in a "best-effort" catch. It runs INSIDE the caller's transaction
     * (SQLite, Hikari pool of 1 — a nested transaction deadlocks), so a failing
     * {@code ratingModifiers.save} has already marked that transaction rollback-only: swallowing the
     * exception would not keep the override alive, it would only replace a clear failure with an
     * {@code UnexpectedRollbackException} at commit. And a movement whose modifier accounting could
     * not be updated MUST fail — the alternative is a grade of record carrying cumulative uplift
     * notches that no longer describe it. The audit write joins that same transaction, so the event
     * and the SUPERSEDED rows commit together or not at all.</p>
     *
     * @param actor     the named human whose movement withdraws the uplift
     * @param reference the deal the event is filed against (the rating row is not the audit subject)
     * @return what was withdrawn — {@link ModifierWithdrawal#NONE} when nothing was
     */
    private ModifierWithdrawal supersedeConfirmedModifiers(Rating rating, String actor,
                                                           String reference, String reason) {
        if (rating.getId() == null) {
            return ModifierWithdrawal.NONE;   // a rating that was never persisted carries no modifiers
        }
        List<RatingModifier> confirmed = ratingModifiers
                .findByRatingIdAndStatusOrderByIdAsc(rating.getId(), RatingModifier.CONFIRMED);
        ModifierWithdrawal withdrawal = ModifierWithdrawal.of(confirmed);
        for (RatingModifier m : confirmed) {
            m.setStatus(RatingModifier.SUPERSEDED);
            m.setSupersededAt(Instant.now());
            m.setSupersededReason(reason);
            ratingModifiers.save(m);
        }
        if (withdrawal.any()) {
            // Only clear the counter when there was something to clear: a rating row that never
            // carried a modifier must not be rewritten by every subsequent scoring run.
            rating.setModifierNotches(null);
            Map<String, Object> detail = new LinkedHashMap<>(withdrawal.detail());
            detail.put("ratingId", rating.getId());
            detail.put("reason", reason);
            detail.put("rowsRetained", true);      // SUPERSEDED, never deleted
            // The banked-party set is read off the CONFIRMED rows of the CURRENT rating row, so once
            // these rows are SUPERSEDED the very same guarantee can pay for a new uplift. Said out
            // loud here (rather than left for a reader to infer) because it is the second-order
            // consequence of the withdrawal, and `parties` above names exactly which ones.
            detail.put("partiesReBankable", !withdrawal.parties().isEmpty());
            String summary = withdrawal.sentence() + " — " + reason;
            if (actor == null || actor.isBlank()) {
                // Reachable: `defaultValue` on X-Actor fills in only a MISSING header, so a present
                // but empty one arrives blank, as does any future internal caller. There is no name
                // to hold accountable, and inventing one is worse than saying SYSTEM. (A header that
                // is absent altogether resolves to the controller's default actor — the platform-wide
                // convention this path does not get to second-guess.)
                audit.engine(EVT_MODIFIER_SUPERSEDED, "Application", reference, summary, detail);
            } else {
                audit.human(actor, EVT_MODIFIER_SUPERSEDED, "Application", reference, summary, detail);
            }
        }
        return withdrawal;
    }

    /**
     * What a re-score or an override issued RIGHT NOW would withdraw from this rating row — the same
     * summary {@link #supersedeConfirmedModifiers} stamps after the fact, computed by the same code
     * so the warning and the event can never disagree. Read-only: nothing is marked, nothing moves.
     * Takes the rating ROW the caller already resolved (not a reference to re-resolve), so the
     * warning is about the row a movement would actually act on.
     */
    @Transactional(readOnly = true)
    public ModifierWithdrawal confirmedModifiersAtRisk(Long ratingId) {
        if (ratingId == null) {
            return ModifierWithdrawal.NONE;
        }
        return ModifierWithdrawal.of(ratingModifiers
                .findByRatingIdAndStatusOrderByIdAsc(ratingId, RatingModifier.CONFIRMED));
    }

    @Transactional(readOnly = true)
    public OverrideStats overrideStats(String segment) {
        List<Rating> all = ratings.findBySegment(segment);
        long overridden = all.stream().filter(Rating::isOverridden).count();
        double rate = all.isEmpty() ? 0.0 : (double) overridden / all.size();
        return new OverrideStats(segment, all.size(), overridden,
                Math.round(rate * 1000.0) / 1000.0, rate > OVERRIDE_ALERT_THRESHOLD);
    }

    /**
     * Book-wide, in-pipeline deals whose latest RAROC price sits below the resolved hurdle — the
     * concessions/escalations a portfolio view needs to surface. Read-only over the authoritative
     * {@link PricingResult} rows (latest per application); no figure is mutated. Sorted by the widest
     * gap first. Powers the copilot's "which deals are below hurdle?" answer.
     */
    @Transactional(readOnly = true)
    public List<Map<String, Object>> belowHurdle() {
        // Latest-per-application-below-hurdle is resolved in SQL (widest gap first); no full-table
        // load or in-memory dedup. The returned row shape is unchanged for its consumers (copilot +
        // /api/risk/pricing/below-hurdle).
        List<Map<String, Object>> out = new java.util.ArrayList<>();
        for (PricingResult p : pricingResults.findLatestBelowHurdle()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("applicationReference", p.getApplicationReference());
            row.put("recommendedRate", p.getRecommendedRate());
            row.put("raroc", p.getRaroc());
            row.put("hurdleRaroc", p.getHurdleRaroc());
            row.put("gap", Math.round((p.getHurdleRaroc() - p.getRaroc()) * 1_000_000.0) / 1_000_000.0);
            out.add(row);
        }
        return out;
    }

    // ------------------------------------------------------------------ capital

    /** Theme T5: the optional CAPITAL_SA islamic treatment (absent block = nothing changes). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private IslamicCapitalService islamicCapital;

    @Transactional
    public CapitalResult computeCapital(String reference, String actor) {
        CreditInputsDto in = origination.creditInputs(reference);
        Rating rating = figuresOfRecord(reference);
        RulePackDto capPack = config.activePack(in.jurisdiction(), "CAPITAL_SA");
        RulePackDto ecraPack = config.activePack(in.jurisdiction(), "ECRA_MAPPING");

        // U2 lane b (b-gov-1): the CAPITAL_SA pack in force decides when it states due_diligence_required, else the
        // deployment list (shipped IN-RBI); the trace names the source.
        com.helix.common.deployment.CapitalDueDiligenceRule.Resolution ddRule =
                CapitalEngine.dueDiligenceRule(capPack, in.jurisdiction());
        boolean ddDone = in.spreadConfirmed();   // DD evidence captured in-platform (proxy)

        // Multi-facility deals (2+ proposed facilities) capitalise PER FACILITY and aggregate — each
        // facility's CCF + its linked (and apportioned pooled) collateral move the authoritative RWA.
        // A single facility / no facility list stays on the single requestedAmount path, byte-identical
        // to the historical figure so existing seeds and e2e never move.
        List<CreditInputsDto.FacilityInput> facs = in.facilities();
        CapitalResult result = (facs != null && facs.size() >= 2)
                ? capitalEngine.computeAggregate(in, rating.getFinalGrade(), ddRule, ddDone, capPack, ecraPack)
                : capitalEngine.compute(in, rating.getFinalGrade(), rating.getEad(), ddRule, ddDone, capPack, ecraPack);
        if (islamicCapital != null) islamicCapital.apply(reference, in, capPack, result);   // Theme T5
        CapitalResult saved = capitalResults.save(result);

        audit.engine("CAPITAL_COMPUTED", "Application", reference,
                "RWA %.0f, capital %.0f (%s, RW %.0f%%) per %s v%d".formatted(
                        saved.getRwa(), saved.getCapitalRequired(), saved.getExposureClass(),
                        saved.getAppliedRiskWeight() * 100, capPack.code(), capPack.version()),
                Map.of("rwa", saved.getRwa(), "capital", saved.getCapitalRequired(),
                        "exposureClass", saved.getExposureClass(), "appliedRiskWeight", saved.getAppliedRiskWeight(),
                        "capitalPack", capPack.code() + " v" + capPack.version()));
        return saved;
    }

    /** AI [D] explanation grounded in and citing the engine's own trace values (PRD §6). */
    @Transactional(readOnly = true)
    public String explainCapital(String reference) {
        CapitalResult r = latestCapital(reference);
        return ("Under %s (rule pack %s v%d), this %s exposure of %.0f attracts a base risk weight of %.0f%%%s, "
                + "giving an applied weight of %.0f%%. After CRM (haircut %.0f%%, secured portion %.0f), "
                + "RWA is %.0f and the capital requirement at %.0f%% is %.0f. "
                + "Every figure above is quoted from the deterministic engine trace; this explanation computes nothing.")
                .formatted(r.getJurisdiction(), r.getCapitalPackCode(), r.getCapitalPackVersion(),
                        r.getExposureClass(), r.getEad(), r.getBaseRiskWeight() * 100,
                        r.isDueDiligenceUpliftApplied() ? " (plus a due-diligence uplift)" : "",
                        r.getAppliedRiskWeight() * 100, r.getCollateralHaircut() * 100, r.getSecuredPortion(),
                        r.getRwa(), r.getCapitalRatio() * 100, r.getCapitalRequired());
    }

    // ------------------------------------------------------------------ pricing

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private IslamicPricingService islamicPricing;

    @Transactional
    public PricingResult price(String reference, String actor) {
        RatingOfRecordService.OfRecord ofRecord = ratingOfRecord == null ? null : ratingOfRecord.resolve(reference);
        Rating rating = figuresOfRecord(reference, ofRecord);
        CapitalResult capital = latestCapital(reference);
        CreditInputsDto in = origination.creditInputs(reference);
        RulePackDto pricingPack = config.activePack(in.jurisdiction(), "PRICING");

        // Resolve the term-structured, behaviourally-adjusted FTP for this facility.
        // Falls back to the pack's flat cost_of_funds if no FTP_CURVE master exists.
        FtpService.FtpResult ftp = ftpService.computeFtp(in.currency(), in.jurisdiction(),
                in.facilityType(), in.tenorMonths(), pricingPack.number("cost_of_funds", 0.075));

        // Authoritative deal aggregate — computed on the deal's rating EAD + capital RWA exactly as
        // before (segment-aware hurdle; flat when no per-segment override, so byte-identical). The
        // per-facility prices + peer price below are ADDITIVE advisory detail and never move this.
        PricingResult result = pricingEngine.price(reference, rating.getPd(), rating.getLgd(),
                capital.getRwa(), rating.getEad(), pricingPack, ftp, in.segment());

        // ---- dual-approach detail: per-facility RAROC prices + peer benchmark + hurdle provenance ----
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("hurdle", pricingEngine.hurdleView(pricingPack, in.segment()));
        detail.put("perFacility", perFacilityPricing(in, rating, pricingPack));
        detail.put("peer", peerView(in, rating, ftp, result.getRecommendedRate()));
        Map<String, Object> aggregate = new LinkedHashMap<>();
        aggregate.put("recommendedRate", result.getRecommendedRate());
        aggregate.put("raroc", result.getRaroc());
        aggregate.put("hurdleRaroc", result.getHurdleRaroc());
        aggregate.put("ead", result.getEad());
        aggregate.put("rwa", capital.getRwa());
        aggregate.put("belowHurdle", result.isBelowHurdle());
        detail.put("aggregate", aggregate);
        if (ofRecord != null && ofRecord.externalLane()) {
            // Roadmap D1: priced on the bank system's grade of record. Stated only in the EXTERNAL lane, so a price
            // in INTERNAL_OF_RECORD keeps exactly the shape it always had.
            Map<String, Object> basis = new LinkedHashMap<>(ratingOfRecord.block(ofRecord));
            basis.put("pd", rating.getPd());
            basis.put("lgd", rating.getLgd());
            basis.put("ead", rating.getEad());
            detail.put("ratingOfRecord", basis);
        }
        // Theme T2: an Islamic deal's profit-rate workings (detail.islamic), deterministic and additive: no Islamic
        // facility adds nothing; a mixed deal or an unconfigured contract is a 409 before anything is saved.
        if (islamicPricing != null) {
            Map<String, Object> islamic = islamicPricing.block(reference, in, pricingPack, result.getRecommendedRate());
            if (islamic != null) detail.put("islamic", islamic);
        }
        result.setDetail(detail);

        PricingResult saved = pricingResults.save(result);

        // Deterministic RAROC pricing → SYSTEM actor. The AI goal-seek optimiser and
        // concession sub-workflow are separate, advisory, and stamped audit.ai elsewhere.
        audit.engine("PRICING_RECOMMENDED", "Application", reference,
                "Recommended rate %.2f%%, RAROC %.1f%% vs hurdle %.1f%%%s (deterministic)".formatted(
                        saved.getRecommendedRate() * 100, saved.getRaroc() * 100, saved.getHurdleRaroc() * 100,
                        saved.isBelowHurdle() ? " — BELOW HURDLE" : ""),
                Map.of("recommendedRate", saved.getRecommendedRate(), "raroc", saved.getRaroc(),
                        "belowHurdle", saved.isBelowHurdle()));
        return saved;
    }

    /**
     * Prices each proposed facility on its own deterministic EAD + RWA (from
     * {@link CapitalEngine#perFacilityBreakdown}) and its own term-structured FTP. Advisory detail:
     * the sum need not equal the authoritative aggregate (which prices the deal's requested EAD +
     * capital RWA of record) — it is the granular per-facility view for the pricing screen. Empty
     * when the deal carries no facility list.
     */
    private List<Map<String, Object>> perFacilityPricing(CreditInputsDto in, Rating rating,
                                                         RulePackDto pricingPack) {
        List<CreditInputsDto.FacilityInput> facs = in.facilities();
        if (facs == null || facs.isEmpty()) {
            return List.of();
        }
        RulePackDto capPack = config.activePack(in.jurisdiction(), "CAPITAL_SA");
        RulePackDto ecraPack = config.activePack(in.jurisdiction(), "ECRA_MAPPING");
        boolean ddRequired = CapitalEngine.dueDiligenceRule(capPack, in.jurisdiction()).required();
        boolean ddDone = in.spreadConfirmed();
        List<CapitalEngine.FacilityCapital> caps =
                capitalEngine.perFacilityBreakdown(in, rating.getFinalGrade(), ddRequired, ddDone, capPack, ecraPack);

        double cof = pricingPack.number("cost_of_funds", 0.075);
        List<Map<String, Object>> out = new java.util.ArrayList<>(facs.size());
        for (int i = 0; i < facs.size(); i++) {
            CreditInputsDto.FacilityInput f = facs.get(i);
            CapitalEngine.FacilityCapital fc = caps.get(i);
            String ccy = f.currency() == null || f.currency().isBlank() ? in.currency() : f.currency();
            FtpService.FtpResult ftp = ftpService.computeFtp(ccy, in.jurisdiction(),
                    f.facilityType(), f.tenorMonths(), cof);
            PricingResult pr = pricingEngine.price(f.reference(), rating.getPd(), rating.getLgd(),
                    fc.rwa(), fc.exposure(), pricingPack, ftp, in.segment());
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("facilityReference", f.reference());
            m.put("facilityType", f.facilityType());
            m.put("primary", f.primary());
            m.put("nominalAmount", f.amount());
            m.put("ead", pr.getEad());
            m.put("rwa", fc.rwa());
            m.put("expectedLoss", pr.getExpectedLoss());
            m.put("capitalCharge", pr.getCapitalCharge());
            m.put("recommendedRate", pr.getRecommendedRate());
            m.put("raroc", pr.getRaroc());
            m.put("hurdleRaroc", pr.getHurdleRaroc());
            m.put("belowHurdle", pr.isBelowHurdle());
            out.add(m);
        }
        return out;
    }

    /**
     * The peer / benchmark price (deterministic master lookup), presented ALONGSIDE the RAROC price
     * with the delta — never blended into the authoritative figure. Fail-soft: an absent
     * PEER_PRICING master yields {@code available=false} and the screen shows only the RAROC price.
     */
    private Map<String, Object> peerView(CreditInputsDto in, Rating rating, FtpService.FtpResult ftp,
                                          double rarocRecommendedRate) {
        Map<String, Object> peer = peerPricing.resolve(in.segment(), rating.getFinalGrade(),
                in.facilityType(), ftp.ftp());
        if (Boolean.TRUE.equals(peer.get("available")) && peer.get("peerRate") instanceof Number pr) {
            double delta = rarocRecommendedRate - pr.doubleValue();
            peer.put("rarocRecommendedRate", round6(rarocRecommendedRate));
            peer.put("rarocMinusPeerBps", Math.round(delta * 10_000.0));
        }
        return peer;
    }

    private static double round6(double v) {
        return Math.round(v * 1_000_000.0) / 1_000_000.0;
    }

    // ------------------------------------------------------------------ queries

    @Transactional(readOnly = true)
    /**
     * THE current rating row for an application — the single "which row is current" rule every path
     * in this service shares (rate / override / confirm / capital / pricing / rating modifiers).
     *
     * <p>Ordered {@code (createdAt DESC, id DESC)}: {@code @CreationTimestamp} is stored truncated by
     * SQLite, so two scoring runs inside one second share a timestamp and the identity id is the only
     * remaining sequence. Without the tie-break two callers could each pick a DIFFERENT row of the
     * same tie — and then a confirmed rating-modifier movement, or the maker-checker gate reading
     * {@code gradeMovedBy}, would act on a row nothing else reads. Same currency rule as
     * {@code RatingTrailService.ROW_ORDER}, which is what makes the trail's authoritative snapshot
     * and this method agree.</p>
     */
    public Rating latestRating(String reference) {
        return ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElseThrow(() -> ApiException.notFound("No rating for " + reference + " — rate the deal first"));
    }

    /**
     * The figures OF RECORD that capital, pricing, the optimiser and the concession flow compute on (roadmap D1). In
     * INTERNAL_OF_RECORD this IS {@link #latestRating} — the same row, so every existing figure is byte-identical. In
     * EXTERNAL_OF_RECORD it is a TRANSIENT rating carrying the bank system's grade / PD of record (or an authorised
     * override / fallback of it) and its pinned LGD / EAD: read-only, never saved. Only Helix's own paths (override,
     * confirm, modifiers, the trail) keep using {@link #latestRating}, where Helix's row is the challenger.
     */
    @Transactional(readOnly = true)
    public Rating figuresOfRecord(String reference) {
        return figuresOfRecord(reference, ratingOfRecord == null ? null : ratingOfRecord.resolve(reference));
    }

    private Rating figuresOfRecord(String reference, RatingOfRecordService.OfRecord o) {
        if (o == null || !o.externalLane()) {
            return latestRating(reference);
        }
        if (o.figures() == null) {
            throw ApiException.notFound(o.noneReason());
        }
        return o.figures();
    }

    @Transactional(readOnly = true)
    public CapitalResult latestCapital(String reference) {
        return capitalResults.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElseThrow(() -> ApiException.notFound("No capital result for " + reference));
    }

    @Transactional(readOnly = true)
    public RiskSummary summary(String reference) {
        Rating helix = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        RatingOfRecordService.OfRecord o = ratingOfRecord == null ? null : ratingOfRecord.resolve(reference);
        // INTERNAL_OF_RECORD: the Helix row itself, exactly as before. EXTERNAL_OF_RECORD: the bank system's grade of
        // record (or its authorised override / fallback) in the same field names; null when none is on record.
        Object ratingView = o == null || !o.externalLane() ? helix : ratingOfRecord.externalRatingView(o);
        return new RiskSummary(reference, ratingView,
                capitalResults.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null),
                pricingResults.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null),
                o == null ? null : ratingOfRecord.block(o));
    }

    private String jurisdictionOf(String reference) {
        return origination.creditInputs(reference).jurisdiction();
    }
}
