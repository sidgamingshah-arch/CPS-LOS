package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.risk.client.ConfigClient;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.RarocCaseDtos.AttachRarocCaseRequest;
import com.helix.risk.dto.RarocCaseDtos.OpenRarocCaseRequest;
import com.helix.risk.dto.RarocCaseDtos.RarocCaseInputs;
import com.helix.risk.dto.RarocCaseDtos.UpdateRarocInputsRequest;
import com.helix.risk.dto.RarocCaseDtos.WithdrawRarocCaseRequest;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.CapitalResult;
import com.helix.risk.entity.PricingResult;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RarocCase;
import com.helix.risk.entity.RarocCase.InputSource;
import com.helix.risk.entity.RarocCase.RatingSource;
import com.helix.risk.entity.RarocCase.Status;
import com.helix.risk.repo.RarocCaseRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.function.Consumer;

/**
 * The <b>standalone RAROC workflow</b> (R10-E). Everything RAROC used to be reachable only through
 * a booked {@code LoanApplication}; this service prices a prospective transaction that has no deal
 * yet — initiated from scratch, or seeded from an existing application ("from CP").
 *
 * <h2>No forked arithmetic</h2>
 * A case is priced by calling the EXISTING engines, read-only:
 * {@link CapitalEngine#compute} for exposure class / risk weight / CRM / RWA / capital,
 * {@link FtpService#computeFtp} for the term-structured funding rate,
 * {@link PricingEngine#price} for the RAROC price, {@link PricingEngine#hurdleView} for the
 * resolved hurdle's provenance and {@link PeerPricingService#resolve} for the benchmark price.
 * PD comes from the same {@code RATING_PD_MAP} pack and LGD from the same {@code LGD_MAP} pack —
 * via {@link RatingEngine#lgd} — that the deal's rating path uses. A second implementation of a
 * deterministic figure is precisely the defect the platform's conventions exist to prevent, so
 * for identical inputs a standalone case and a booked deal produce byte-identical figures (the
 * e2e asserts that directly).
 *
 * <h2>Isolation from the deal of record</h2>
 * This service does not hold a {@code PricingResultRepository} or {@code CapitalResultRepository}
 * — by construction it CANNOT create or mutate a booked application's authoritative figures. The
 * only application-owned data it touches at all is a {@link RatingRepository} READ, which quotes a
 * seed deal's grade of record (and checks a {@code DEAL_RATING} claim against it — see
 * {@link #holdDealRatingClaim}); nothing is ever written back to it. The
 * {@link PricingResult} / {@link CapitalResult} objects the engines return are transient value
 * carriers: they are read for their numbers and thrown away, never saved. Their
 * {@code applicationReference} is deliberately left NULL so that even an accidental future save
 * could not masquerade as a real deal's figure.
 *
 * <h2>Governance</h2>
 * Opening, re-quoting, attaching and withdrawing are named-human transitions
 * ({@code audit.human}); pricing is deterministic ({@code audit.engine}). No generative AI takes
 * part in any figure here.
 *
 * <h2>Provenance has to be TRUE</h2>
 * {@code ratingSource} is a factual claim about where the grade came from, not a free-text tag,
 * and {@link #holdDealRatingClaim} makes {@code DEAL_RATING} earn itself on every write and again
 * at pricing time: a claim nothing could support is refused, and one the grade contradicts is
 * corrected to {@code ASSUMED} and stamped. A case row that LIES about the origin of its grade is
 * a governance failure even when no booked figure moves, because the provenance block is read as
 * evidence. The label is outside the figure path — nothing downstream of it reads
 * {@code ratingSource} — so a correction can never move a number.
 */
@Service
public class RarocCaseService {

    /** Repayment profiles a case may declare. Captured for the record — see {@link #price}. */
    private static final List<String> REPAYMENT_PROFILES =
            List.of("BULLET", "AMORTISING", "STRUCTURED", "REVOLVING", "MORATORIUM_THEN_AMORTISING");

    private final RarocCaseRepository cases;
    /** READ-ONLY: the deal's rating of record, quoted when a case is seeded from an application. */
    private final RatingRepository ratings;
    private final CapitalEngine capitalEngine;
    private final PricingEngine pricingEngine;
    private final FtpService ftpService;
    private final PeerPricingService peerPricing;
    private final ConfigClient config;
    private final OriginationClient origination;
    private final AuditService audit;

    public RarocCaseService(RarocCaseRepository cases, RatingRepository ratings, CapitalEngine capitalEngine,
                            PricingEngine pricingEngine, FtpService ftpService, PeerPricingService peerPricing,
                            ConfigClient config, OriginationClient origination, AuditService audit) {
        this.cases = cases;
        this.ratings = ratings;
        this.capitalEngine = capitalEngine;
        this.pricingEngine = pricingEngine;
        this.ftpService = ftpService;
        this.peerPricing = peerPricing;
        this.config = config;
        this.origination = origination;
        this.audit = audit;
    }

    // ------------------------------------------------------------------ open / re-quote

    /**
     * Open a RAROC case. With no {@code seedFromApplicationReference} the case is fully
     * standalone: {@code applicationReference} stays NULL. With one, the inputs are seeded from
     * that application's credit-inputs snapshot (a fail-loud cross-service read) and the case
     * records where they came from — the seed reference is provenance, NOT ownership, so
     * {@code applicationReference} still stays NULL until a human attaches the case.
     */
    @Transactional
    public RarocCase open(OpenRarocCaseRequest req, String actor) {
        requireActor(actor, "open a RAROC case");
        RarocCase c = new RarocCase();
        c.setCaseRef(generateRef());
        c.setStatus(Status.DRAFT);
        c.setInputSource(InputSource.MANUAL);
        c.setRatingSource(RatingSource.ASSUMED);
        c.setCreatedBy(actor);
        // A standalone case has NO deal. Never invent one — not even from the seed reference.
        c.setApplicationReference(null);

        String seedRef = trim(req == null ? null : req.seedFromApplicationReference());
        if (seedRef != null) {
            // Fail-loud read: OriginationClient raises 404 for an unknown deal and 502 when
            // origination-service is down, so a silently-empty seed can never be mistaken for a
            // deal with no inputs.
            CreditInputsDto in = origination.creditInputs(seedRef);
            applySeed(c, in);
            c.setSeededFromReference(seedRef);
            c.setInputSource(InputSource.APPLICATION);
            // The credit-inputs snapshot carries no grade, so quote the deal's rating OF RECORD
            // (read-only, never written back). Absent a rating the pricer must state an assumption,
            // and the source stays ASSUMED rather than claiming a deal rating that does not exist.
            String ofRecord = dealGradeOfRecord(seedRef);
            if (ofRecord != null) {
                c.setAssumedGrade(ofRecord);
                c.setRatingSource(RatingSource.DEAL_RATING);
            }
        }
        applyInputs(c, req == null ? null : req.inputs());
        validate(c);
        // The supplied inputs may have asserted DEAL_RATING outright, or moved the grade away from
        // the one the seed deal's rating of record actually carries. Either way the label has to
        // earn itself BEFORE the OPENED event quotes it.
        RatingClaim claim = holdDealRatingClaim(c, true);

        RarocCase saved = cases.save(c);
        audit.human(actor, "RAROC_CASE_OPENED", "RarocCase", saved.getCaseRef(),
                ("Standalone RAROC case %s opened for %s %s %s (%s), %s — inputs %s%s; no deal attached")
                        .formatted(saved.getCaseRef(), saved.getCurrency(),
                                fmtAmount(saved.getRequestedAmount()), saved.getFacilityType(),
                                saved.getSegment(), saved.getJurisdiction(),
                                saved.getInputSource(),
                                seedRef == null ? "" : " seeded from " + seedRef),
                Map.of("caseRef", saved.getCaseRef(),
                        "inputSource", saved.getInputSource().name(),
                        "seededFromReference", seedRef == null ? "" : seedRef,
                        "applicationReference", "",
                        "standalone", true,
                        "assumedGrade", saved.getAssumedGrade(),
                        "ratingSource", saved.getRatingSource().name(),
                        "dealRatingOfRecord", claim.dealGradeOrBlank()));
        // Stamped AFTER the OPENED event so the trail reads in the order things happened.
        stampRatingSourceCorrection(saved, actor, claim);
        return saved;
    }

    /** Re-quote: apply changed inputs to an open case (human transition), then re-price. */
    @Transactional
    public RarocCase updateInputs(String caseRef, UpdateRarocInputsRequest req, String actor) {
        requireActor(actor, "change a RAROC case's inputs");
        RarocCase c = require(caseRef);
        // An ATTACHED case is a record of the quote that was carried into a deal — re-quoting it
        // would silently rewrite what a named human attached. Open a fresh case instead.
        if (c.getStatus() != Status.DRAFT && c.getStatus() != Status.PRICED) {
            throw ApiException.conflict("RAROC case " + caseRef + " is " + c.getStatus()
                    + " — its inputs are final; open a new case to re-quote");
        }
        // Captured BEFORE the merge so an impossible claim is only ever held against the caller who
        // actually introduced it — see the `humanIsAsserting` note on holdDealRatingClaim.
        RatingSource priorSource = c.getRatingSource();
        applyInputs(c, req == null ? null : req.inputs());
        validate(c);
        // A re-quote RE-OPENS the provenance question: changing the grade is exactly how a case ends
        // up carrying a DEAL_RATING label the seed deal's rating of record does not support. Run
        // BEFORE clearFigures so a refused claim cannot cost the caller its existing price.
        RatingClaim claim = holdDealRatingClaim(c, priorSource != RatingSource.DEAL_RATING);
        // The stored price was struck on the OLD inputs. Leaving it in place would let a reader
        // (or the attach gate) treat a stale figure as this quote's price, so the case drops back
        // to DRAFT with its derived figures cleared until it is deliberately re-priced.
        clearFigures(c);
        c.setStatus(Status.DRAFT);
        RarocCase saved = cases.save(c);
        audit.human(actor, "RAROC_CASE_INPUTS_UPDATED", "RarocCase", saved.getCaseRef(),
                ("Inputs re-captured on RAROC case %s (%s %s %s, grade %s / %s) — re-price to refresh "
                        + "the figures")
                        .formatted(saved.getCaseRef(), saved.getCurrency(),
                                fmtAmount(saved.getRequestedAmount()), saved.getFacilityType(),
                                saved.getAssumedGrade(), saved.getRatingSource()),
                Map.of("caseRef", saved.getCaseRef(), "assumedGrade", saved.getAssumedGrade(),
                        "ratingSource", saved.getRatingSource().name(),
                        "dealRatingOfRecord", claim.dealGradeOrBlank(),
                        "requestedAmount", saved.getRequestedAmount(), "status", saved.getStatus().name()));
        stampRatingSourceCorrection(saved, actor, claim);
        return saved;
    }

    // ------------------------------------------------------------------ deterministic pricing

    /**
     * Price the case through the shared deterministic engines. Writes ONLY this case row —
     * no {@code PricingResult} / {@code CapitalResult} is created or touched.
     */
    @Transactional
    public RarocCase price(String caseRef, String actor) {
        // The FIGURE is deterministic (stamped audit.engine below), but running the engine is still
        // a WRITE to the case row, and every write in this platform carries a named actor. Mirrors
        // RiskService.price(reference, actor), which likewise takes an actor and stamps engine.
        requireActor(actor, "price a RAROC case");
        RarocCase c = require(caseRef);
        // Only an open quote is priceable. An ATTACHED case's figures are the ones a named human
        // carried into a deal, and a WITHDRAWN case is closed — neither may be silently re-struck.
        if (c.getStatus() != Status.DRAFT && c.getStatus() != Status.PRICED) {
            throw ApiException.conflict("RAROC case " + caseRef + " is " + c.getStatus()
                    + " — it cannot be re-priced");
        }
        validate(c);
        // The provenance is stamped ONTO the figure here, so it has to be true HERE — not merely
        // true when the case was opened. The seed deal's rating of record can have moved since (a
        // confirmed override), and a row written before this rule existed can carry a label it never
        // earned. Nobody is ASSERTING anything on a price call, so an unearned label is corrected
        // and stamped rather than refused: refusing a deterministic figure over a provenance tag
        // would be the wrong trade, and it would brick any pre-rule row permanently.
        RatingClaim claim = holdDealRatingClaim(c, false);

        RulePackDto pdPack = config.activePack(c.getJurisdiction(), "RATING_PD_MAP");
        RulePackDto lgdPack = config.activePack(c.getJurisdiction(), "LGD_MAP");
        RulePackDto capPack = config.activePack(c.getJurisdiction(), "CAPITAL_SA");
        RulePackDto ecraPack = config.activePack(c.getJurisdiction(), "ECRA_MAPPING");
        RulePackDto pricingPack = config.activePack(c.getJurisdiction(), "PRICING");

        CreditInputsDto in = inputsOf(c);

        // ---- PD / LGD / EAD: the same pack lookups the deal's rating path performs. The grade is
        // the case's assumed / quoted grade instead of a scorecard output (a prospect has no
        // confirmed financial spread to score), but everything derived FROM the grade is identical.
        double pd = pdPack.number(c.getAssumedGrade(), RatingEngine.defaultPd(c.getAssumedGrade()));
        double lgd = RatingEngine.lgd(in, lgdPack);
        double nominalEad = c.getRequestedAmount();   // RatingEngine.ead(in) is the requested amount

        // ---- capital. Mirrors RiskService.computeCapital's inputs exactly: the same
        // due-diligence-uplift rule (so a standalone quote can never understate capital relative
        // to the booked deal it becomes) and the single-facility path — a case is a one-facility
        // quote by construction, so computeAggregate has nothing to aggregate.
        com.helix.common.deployment.CapitalDueDiligenceRule.Resolution ddRule =
                CapitalEngine.dueDiligenceRule(capPack, c.getJurisdiction());
        boolean ddDone = c.isDueDiligenceDone();
        CapitalResult capital = capitalEngine.compute(in, c.getAssumedGrade(), nominalEad,
                ddRule, ddDone, capPack, ecraPack);

        // ---- funding + price.
        FtpService.FtpResult ftp = ftpService.computeFtp(c.getCurrency(), c.getJurisdiction(),
                c.getFacilityType(), c.getTenorMonths(), pricingPack.number("cost_of_funds", 0.075));
        // NOTE: applicationReference is passed NULL on purpose. This PricingResult is a transient
        // value carrier — read for its figures, never persisted — and a null reference means a
        // stray future save could not be mistaken for a booked deal's price.
        PricingResult priced = pricingEngine.price(null, pd, lgd, capital.getRwa(), nominalEad,
                pricingPack, ftp, c.getSegment());

        c.setPd(pd);
        c.setLgd(lgd);
        c.setPricingEad(priced.getEad());
        c.setCapitalEad(capital.getEad());
        c.setExposureClass(capital.getExposureClass());
        c.setAppliedRiskWeight(capital.getAppliedRiskWeight());
        c.setRwa(capital.getRwa());
        c.setCapitalRequired(capital.getCapitalRequired());
        c.setCapitalRatio(capital.getCapitalRatio());
        c.setExpectedLoss(priced.getExpectedLoss());
        c.setCapitalCharge(priced.getCapitalCharge());
        c.setCostOfFundsAmount(priced.getCostOfFundsAmount());
        c.setOpexAmount(priced.getOpexAmount());
        c.setRecommendedRate(priced.getRecommendedRate());
        c.setRaroc(priced.getRaroc());
        c.setHurdleRaroc(priced.getHurdleRaroc());
        c.setBelowHurdle(priced.isBelowHurdle());
        c.setCapitalTrace(capital.getTrace());
        c.setPricingBreakdown(priced.getBreakdown());
        c.setPricingDetail(detailOf(c, capital, priced, ftp, pricingPack, pdPack, lgdPack, capPack,
                ecraPack, claim));
        c.setPricedBy(actor);
        c.setPricedAt(Instant.now());
        if (c.getStatus() == Status.DRAFT) {
            c.setStatus(Status.PRICED);
        }
        RarocCase saved = cases.save(c);

        // Deterministic figure → SYSTEM actor, exactly like the deal path's PRICING_RECOMMENDED.
        audit.engine("RAROC_CASE_PRICED", "RarocCase", saved.getCaseRef(),
                ("Standalone RAROC case %s: rate %.2f%%, RAROC %.1f%% vs hurdle %.1f%%%s; RWA %.0f, "
                        + "capital %.0f (%s, RW %.0f%%) — deterministic, no deal figure touched")
                        .formatted(saved.getCaseRef(), saved.getRecommendedRate() * 100,
                                saved.getRaroc() * 100, saved.getHurdleRaroc() * 100,
                                saved.isBelowHurdle() ? " — BELOW HURDLE" : "",
                                saved.getRwa(), saved.getCapitalRequired(), saved.getExposureClass(),
                                saved.getAppliedRiskWeight() * 100),
                Map.of("caseRef", saved.getCaseRef(),
                        "applicationReference", saved.getApplicationReference() == null
                                ? "" : saved.getApplicationReference(),
                        "standalone", saved.getApplicationReference() == null,
                        "recommendedRate", saved.getRecommendedRate(),
                        "raroc", saved.getRaroc(),
                        "hurdleRaroc", saved.getHurdleRaroc(),
                        "belowHurdle", saved.isBelowHurdle(),
                        "rwa", saved.getRwa(),
                        "capitalRequired", saved.getCapitalRequired(),
                        "engines", "CapitalEngine.compute + FtpService.computeFtp + PricingEngine.price"));
        stampRatingSourceCorrection(saved, actor, claim);
        return saved;
    }

    // ------------------------------------------------------------------ human transitions

    /**
     * Attach / convert a priced case to a real deal — a named-human transition. The deal is
     * verified through a fail-loud read (404 unknown deal / 502 origination down) and only the
     * CASE row changes: the deal's own rating, capital and pricing of record are untouched.
     *
     * <p><b>No maker-checker here, deliberately.</b> Segregation of duties exists in this platform
     * where one human's action becomes authoritative for the bank. Attaching writes nothing
     * authoritative — it links a quote to a deal for context — and a pricer carrying their own
     * quote into the deal they are working is the normal, accountable case. The named attacher and
     * the input-vs-deal comparison are both recorded so the judgement is reviewable.
     *
     * <p><b>The rating comparison is RECORDED, not enforced, and the label is not rewritten.</b>
     * Whether the deal being attached to actually carries the grade this quote was struck on is
     * decision-relevant, so it goes into the trail beside the amount / shape comparison. But a
     * priced case's {@code ratingSource} earned itself at pricing time against its SEED deal
     * ({@link #holdDealRatingClaim}), and the priced provenance block is a snapshot AS OF that
     * price. Silently re-pointing the label at the attach target would rewrite the provenance of a
     * figure a named human already struck.
     */
    @Transactional
    public RarocCase attach(String caseRef, AttachRarocCaseRequest req, String actor) {
        requireActor(actor, "attach a RAROC case to a deal");
        RarocCase c = require(caseRef);
        String appRef = trim(req == null ? null : req.applicationReference());
        if (appRef == null) {
            throw ApiException.badRequest("An application reference is required to attach a RAROC case");
        }
        if (c.getStatus() == Status.ATTACHED) {
            throw ApiException.conflict("RAROC case " + caseRef + " is already attached to "
                    + c.getApplicationReference());
        }
        if (c.getStatus() == Status.WITHDRAWN) {
            throw ApiException.conflict("RAROC case " + caseRef + " is WITHDRAWN and cannot be attached");
        }
        if (c.getStatus() == Status.DRAFT) {
            throw ApiException.conflict("Price RAROC case " + caseRef + " before attaching it to " + appRef);
        }

        CreditInputsDto deal = origination.creditInputs(appRef);
        // Whether the quote still describes the deal is decision-relevant, so it is recorded
        // rather than enforced — the human attaching the case is accountable for the judgement.
        boolean amountMatches = Math.abs(deal.requestedAmount() - c.getRequestedAmount()) < 0.01;
        boolean shapeMatches = eq(deal.facilityType(), c.getFacilityType())
                && eq(deal.currency(), c.getCurrency())
                && eq(deal.jurisdiction(), c.getJurisdiction())
                && eq(deal.segment(), c.getSegment());
        // Deliberately kept OUT of inputsMatchDeal: the grade is not one of the quote's terms, and
        // folding it in would change the meaning of a flag the trail already records.
        String targetGrade = dealGradeOfRecord(appRef);
        boolean gradeMatchesTarget = targetGrade != null && targetGrade.equals(c.getAssumedGrade());

        c.setApplicationReference(appRef);
        c.setStatus(Status.ATTACHED);
        c.setAttachedBy(actor);
        c.setAttachedAt(Instant.now());
        // The attaching human's note lands in its OWN column — never over the pricer's `notes`.
        c.setAttachNote(req == null ? null : trim(req.note()));
        RarocCase saved = cases.save(c);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("caseRef", saved.getCaseRef());
        detail.put("applicationReference", appRef);
        detail.put("caseAmount", saved.getRequestedAmount());
        detail.put("dealRequestedAmount", deal.requestedAmount());
        detail.put("inputsMatchDeal", amountMatches && shapeMatches);
        detail.put("amountMatches", amountMatches);
        detail.put("shapeMatches", shapeMatches);
        // The quote's rating provenance, carried into the trail so a reviewer can see what the grade
        // the price was struck on actually rests on — and whether the deal now agrees.
        detail.put("ratingSource", saved.getRatingSource().name());
        detail.put("assumedGrade", saved.getAssumedGrade());
        detail.put("seededFromReference",
                saved.getSeededFromReference() == null ? "" : saved.getSeededFromReference());
        detail.put("attachTargetRatingOfRecord", targetGrade == null ? "" : targetGrade);
        detail.put("gradeMatchesAttachTargetRating", gradeMatchesTarget);
        detail.put("authoritativeFiguresTouched", false);
        audit.human(actor, "RAROC_CASE_ATTACHED", "RarocCase", saved.getCaseRef(),
                ("RAROC case %s attached to %s by a named human — quote rate %.2f%% / RAROC %.1f%% carried "
                        + "as context only; the deal's rating, capital and pricing of record are UNCHANGED%s%s")
                        .formatted(saved.getCaseRef(), appRef, saved.getRecommendedRate() * 100,
                                saved.getRaroc() * 100,
                                amountMatches && shapeMatches ? "" : " (inputs differ from the deal — see detail)",
                                gradeMatchesTarget ? ""
                                        : " (quote grade %s (%s) is not %s's rating of record %s)".formatted(
                                                saved.getAssumedGrade(), saved.getRatingSource(), appRef,
                                                targetGrade == null ? "<none>" : targetGrade)),
                detail);
        return saved;
    }

    /** Withdraw a case (quote lost / abandoned) — a named-human transition; the row is kept. */
    @Transactional
    public RarocCase withdraw(String caseRef, WithdrawRarocCaseRequest req, String actor) {
        requireActor(actor, "withdraw a RAROC case");
        RarocCase c = require(caseRef);
        if (c.getStatus() == Status.WITHDRAWN) {
            throw ApiException.conflict("RAROC case " + caseRef + " is already WITHDRAWN");
        }
        // Same reasoning as price / updateInputs: an ATTACHED case is the record of what a named
        // human carried into a deal. Withdrawing it would leave applicationReference / attachedBy /
        // attachedAt populated on a "withdrawn" row and destroy that record.
        if (c.getStatus() == Status.ATTACHED) {
            throw ApiException.conflict("RAROC case " + caseRef + " is attached to "
                    + c.getApplicationReference() + " — an attached quote is a record and cannot be withdrawn");
        }
        String reason = trim(req == null ? null : req.reason());
        if (reason == null) {
            throw ApiException.badRequest("A reason is required to withdraw a RAROC case");
        }
        c.setStatus(Status.WITHDRAWN);
        // Its own column — the pricer's `notes` survives the withdrawal.
        c.setWithdrawReason(reason);
        RarocCase saved = cases.save(c);
        audit.human(actor, "RAROC_CASE_WITHDRAWN", "RarocCase", saved.getCaseRef(),
                "RAROC case %s withdrawn: %s".formatted(saved.getCaseRef(), reason),
                Map.of("caseRef", saved.getCaseRef(), "reason", reason));
        return saved;
    }

    // ------------------------------------------------------------------ queries

    @Transactional(readOnly = true)
    public RarocCase get(String caseRef) {
        return require(caseRef);
    }

    /**
     * List cases. {@code applicationReference} filters to cases a human ATTACHED to that deal;
     * {@code seededFrom} filters to cases whose inputs were copied from it.
     */
    @Transactional(readOnly = true)
    public List<RarocCase> list(String applicationReference, String seededFrom) {
        String app = trim(applicationReference);
        String seed = trim(seededFrom);
        if (app != null) {
            return cases.findByApplicationReferenceOrderByIdDesc(app);
        }
        if (seed != null) {
            return cases.findBySeededFromReferenceOrderByIdDesc(seed);
        }
        return cases.findAllByOrderByIdDesc();
    }

    // ------------------------------------------------------------------ input assembly

    /**
     * The credit-inputs snapshot the engines consume, built from the CASE — with a NULL
     * application reference, because there is no application. Everything the engines read
     * (segment, facility type, amount, currency, tenor, security, collateral, DSCR) is present, so
     * the figures are the same ones the deal path would produce for the same inputs.
     */
    private CreditInputsDto inputsOf(RarocCase c) {
        List<CreditInputsDto.FacilityInput> facilities = List.of(new CreditInputsDto.FacilityInput(
                null, c.getCaseRef(), c.getFacilityType(), c.getRequestedAmount(),
                c.getCurrency(), c.getTenorMonths(), true));
        List<CreditInputsDto.CollateralInput> collaterals =
                c.getCollateralType() != null && c.getCollateralValue() > 0
                        ? List.of(new CreditInputsDto.CollateralInput(null, c.getCollateralType(),
                                c.getCollateralValue()))
                        : List.of();
        return new CreditInputsDto(
                null,                              // NO application — a standalone case has no deal
                null, c.getCounterpartyRef(), c.getCounterpartyName(),
                c.getJurisdiction(), c.getSegment(), c.getSector(), c.getFacilityType(),
                c.getRequestedAmount(), c.getCurrency(), c.getTenorMonths(),
                c.getCollateralType(), c.getCollateralValue(), c.isSecured(),
                c.isDueDiligenceDone(),            // the DD-evidence flag stands in for spreadConfirmed
                Map.of(),
                // DSCR is the only ratio the capital engine reads (supervisory slotting for
                // specialised lending); a prospect has no spread, so the case declares it.
                Map.of("DSCR", c.getAssumedDscr()),
                Map.of(),
                facilities, collaterals,
                // Annualisation footing: a standalone case has NO spread and no reporting period, so
                // nothing states one. Null, not 12 / 1.0 — the case is not asserting that its
                // declared DSCR was measured over a full year.
                null, null);
    }

    /** Seed from an application's credit-inputs snapshot (read-only; the deal is never written). */
    private void applySeed(RarocCase c, CreditInputsDto in) {
        c.setCounterpartyRef(in.counterpartyRef());
        c.setCounterpartyName(in.counterpartyName());
        c.setJurisdiction(in.jurisdiction());
        c.setSegment(in.segment());
        c.setSector(in.sector());
        c.setFacilityType(in.facilityType());
        c.setRequestedAmount(in.requestedAmount());
        c.setCurrency(in.currency());
        c.setTenorMonths(in.tenorMonths());
        c.setCollateralType(in.collateralType());
        c.setCollateralValue(in.collateralValue());
        c.setSecured(in.secured());
        c.setDueDiligenceDone(in.spreadConfirmed());
        c.setAssumedDscr(in.ratio("DSCR"));
    }

    /**
     * Merge the supplied inputs onto the case.
     *
     * <p>The rule distinguishes ABSENT from BLANK, because "keep what is there" and "this no longer
     * applies" are different intentions and collapsing them makes the case row misdescribe the
     * quote. A {@code null} field is ABSENT — the seeded / existing value stands (this is what makes
     * the from-CP path work with a partial override). A field that IS present but blank is a
     * deliberate CLEAR: re-quoting a secured case as unsecured must be able to drop the collateral
     * type, or the "captured for the record" panel keeps showing cover that no longer exists.
     * Clearing a MANDATORY field is allowed here and then rejected by {@link #validate} with a 400 —
     * an explicit refusal, never a silently-retained stale value.
     *
     * <p>{@code ratingSource} is the one exception: the column cannot be null, so a blank means keep.
     * Whatever lands here — supplied, seeded or kept — is then held to {@link #holdDealRatingClaim}:
     * merging a label is not the same as earning it.
     */
    private void applyInputs(RarocCase c, RarocCaseInputs in) {
        if (in == null) {
            return;
        }
        apply(in.counterpartyRef(), c::setCounterpartyRef, false);
        apply(in.counterpartyName(), c::setCounterpartyName, false);
        apply(in.jurisdiction(), c::setJurisdiction, false);
        apply(in.segment(), c::setSegment, true);
        apply(in.sector(), c::setSector, true);
        apply(in.facilityType(), c::setFacilityType, true);
        if (in.requestedAmount() != null) c.setRequestedAmount(in.requestedAmount());
        apply(in.currency(), c::setCurrency, true);
        if (in.tenorMonths() != null) c.setTenorMonths(in.tenorMonths());
        apply(in.collateralType(), c::setCollateralType, true);
        if (in.collateralValue() != null) c.setCollateralValue(in.collateralValue());
        if (in.secured() != null) c.setSecured(in.secured());
        apply(in.repaymentProfile(), c::setRepaymentProfile, true);
        if (in.moratoriumMonths() != null) c.setMoratoriumMonths(in.moratoriumMonths());
        apply(in.limitReference(), c::setLimitReference, false);
        if (in.limitHeadroom() != null) c.setLimitHeadroom(in.limitHeadroom());
        apply(in.guarantorName(), c::setGuarantorName, false);
        if (in.guaranteeAmount() != null) c.setGuaranteeAmount(in.guaranteeAmount());
        apply(in.groupReference(), c::setGroupReference, false);
        apply(in.groupName(), c::setGroupName, false);
        apply(in.assumedGrade(), c::setAssumedGrade, true);
        // Enum column, not nullable: a blank keeps the current source rather than clearing it.
        if (trim(in.ratingSource()) != null) c.setRatingSource(parseRatingSource(in.ratingSource()));
        if (in.assumedDscr() != null) c.setAssumedDscr(in.assumedDscr());
        if (in.dueDiligenceDone() != null) c.setDueDiligenceDone(in.dueDiligenceDone());
        apply(in.notes(), c::setNotes, false);
    }

    /** null → absent (keep); present → set the trimmed value, which may be null (clear). */
    private static void apply(String raw, Consumer<String> setter, boolean toUpper) {
        if (raw == null) {
            return;
        }
        setter.accept(toUpper ? upper(raw) : trim(raw));
    }

    /**
     * Drop every engine-derived figure back to its unpriced zero. Called when the inputs change:
     * a figure that no longer corresponds to the inputs beside it is worse than no figure.
     */
    private void clearFigures(RarocCase c) {
        c.setPd(0);
        c.setLgd(0);
        c.setPricingEad(0);
        c.setCapitalEad(0);
        c.setExposureClass(null);
        c.setAppliedRiskWeight(0);
        c.setRwa(0);
        c.setCapitalRequired(0);
        c.setCapitalRatio(0);
        c.setExpectedLoss(0);
        c.setCapitalCharge(0);
        c.setCostOfFundsAmount(0);
        c.setOpexAmount(0);
        c.setRecommendedRate(0);
        c.setRaroc(0);
        c.setHurdleRaroc(0);
        c.setBelowHurdle(false);
        c.setCapitalTrace(null);
        c.setPricingBreakdown(null);
        c.setPricingDetail(null);
        c.setPricedBy(null);
        c.setPricedAt(null);
    }

    /**
     * Reject a case that cannot be priced honestly. Every check guards a figure: an unknown grade
     * would silently take the PD fallback, a zero amount would give a meaningless zero-EAD RAROC,
     * and a missing jurisdiction would resolve the wrong rule packs.
     */
    private void validate(RarocCase c) {
        requireField(c.getJurisdiction(), "jurisdiction");
        requireField(c.getSegment(), "segment");
        requireField(c.getFacilityType(), "facilityType");
        requireField(c.getCurrency(), "currency");
        requireField(c.getAssumedGrade(), "assumedGrade");
        if (!MasterScale.GRADES.contains(c.getAssumedGrade())) {
            throw ApiException.badRequest("assumedGrade must be one of " + MasterScale.GRADES
                    + " (got '" + c.getAssumedGrade() + "')");
        }
        if (c.getRequestedAmount() <= 0) {
            throw ApiException.badRequest("requestedAmount must be positive to price a RAROC case");
        }
        if (c.getTenorMonths() <= 0) {
            throw ApiException.badRequest("tenorMonths must be positive to price a RAROC case");
        }
        if (c.getCollateralValue() < 0 || c.getGuaranteeAmount() < 0 || c.getLimitHeadroom() < 0
                || c.getAssumedDscr() < 0 || c.getMoratoriumMonths() < 0) {
            throw ApiException.badRequest("collateralValue / guaranteeAmount / limitHeadroom / "
                    + "assumedDscr / moratoriumMonths cannot be negative");
        }
        if (c.getMoratoriumMonths() > c.getTenorMonths()) {
            throw ApiException.badRequest("moratoriumMonths cannot exceed tenorMonths");
        }
        if (c.getRepaymentProfile() != null && !REPAYMENT_PROFILES.contains(c.getRepaymentProfile())) {
            throw ApiException.badRequest("repaymentProfile must be one of " + HumanText.list(REPAYMENT_PROFILES));
        }
        if (c.isSecured() && (c.getCollateralType() == null || c.getCollateralValue() <= 0)) {
            throw ApiException.badRequest("A secured case needs a collateralType and a positive "
                    + "collateralValue — otherwise LGD and CRM would be recognised on nothing");
        }
    }

    // -------------------------------------------------------- rating-source provenance (R10-E)

    /**
     * What the case's grade actually rests on, plus whether a {@code DEAL_RATING} claim had to be
     * corrected on this write.
     *
     * <p>{@code dealGradeOfRecord} is NULL in exactly the two ways {@code DEAL_RATING} can have
     * nothing behind it: there is no seed application, or the seed application has no rating of
     * record. {@code correction} is the reason text when the label was downgraded, else NULL.
     */
    private record RatingClaim(String seedReference, String dealGradeOfRecord, boolean agrees,
                               String correction) {

        /** DEAL_RATING is earned only when a deal rating exists AND the case's grade IS that grade. */
        boolean earnsDealRating() {
            return dealGradeOfRecord != null && agrees;
        }

        String dealGradeOrBlank() {
            return dealGradeOfRecord == null ? "" : dealGradeOfRecord;
        }

        String seedOrBlank() {
            return seedReference == null ? "" : seedReference;
        }

        RatingClaim corrected(String reason) {
            return new RatingClaim(seedReference, dealGradeOfRecord, agrees, reason);
        }
    }

    /**
     * An application's grade OF RECORD, read through the canonical tie-broken accessor — the single
     * "which rating row is current" rule every path in this service uses, ordered on
     * {@code (createdAt DESC, id DESC)} because {@code @CreationTimestamp} is stored truncated by
     * SQLite and two scoring runs inside one second tie. Read-only: the deal's rating of record is
     * never written back.
     *
     * @return the current final grade, or {@code null} when that application has no rating
     */
    private String dealGradeOfRecord(String applicationReference) {
        String ref = trim(applicationReference);
        return ref == null ? null
                : ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(ref)
                        .map(Rating::getFinalGrade).orElse(null);
    }

    /**
     * Make the {@code DEAL_RATING} label EARN ITSELF, and report what it rests on either way.
     *
     * <p>The enum says {@code DEAL_RATING} means "copied from the seed application's rating of
     * record". Nothing used to hold it to that: the label and the grade were set independently, so a
     * case could claim a deal rating with no seed deal at all, or keep the claim after the grade was
     * overridden to something the seed deal's rating of record does not say. A case row that LIES
     * about where its grade came from is a governance failure even when no booked figure moves —
     * the provenance block is read as evidence.
     *
     * <p>Two unearned shapes, deliberately treated differently:
     * <ul>
     *   <li><b>Impossible</b> — no seed deal, or the seed deal has no rating of record. NO grade
     *       would make the claim true, so on a human write ({@code humanIsAsserting}) it is REFUSED
     *       with a 400 naming which of the two it is. Refusing is honest and breaks nothing
     *       legitimate: the only way to reach it is to assert {@code DEAL_RATING} by hand on a case
     *       that has no deal rating to copy, and the pricer can fix it in the same request.</li>
     *   <li><b>Contradicted</b> — a deal rating exists, but the case's grade is not it. Here the
     *       human's intent was to change the GRADE, and seed-then-override is the whole point of the
     *       from-CP path, so refusing would break the primary caller. The GRADE wins and the LABEL is
     *       corrected to {@code ASSUMED} — which is exactly what it now is, the pricer's own
     *       assumption. A silent correction would just move the dishonesty, so
     *       {@link #stampRatingSourceCorrection} puts the before/after in the audit trail.</li>
     * </ul>
     *
     * <p>The label is never auto-PROMOTED. A pricer whose grade happens to equal the deal's is still
     * assuming it; claiming the deal's rating is a deliberate act, so it takes an explicit
     * {@code ratingSource=DEAL_RATING} (which this rule then checks). And the question RE-OPENS on
     * every later write: a grade change on a re-quote is re-checked, and pricing re-checks too, so a
     * seed deal whose own rating moved after the case was opened cannot leave a stale claim standing
     * on the figure.
     *
     * <p><b>What the claim is true AS OF.</b> The check runs on every write and at every price, so a
     * DRAFT / PRICED row's label is true as of its last write. An {@code ATTACHED} / {@code WITHDRAWN}
     * row is a frozen record — {@code price} and {@code updateInputs} both refuse it — so its label
     * and its pricing-detail provenance block stay the snapshot they were when the named human
     * struck and carried that quote. Re-pointing a frozen record at a seed deal that has since been
     * re-rated would rewrite history, which is why {@code attach} RECORDS the comparison against its
     * target instead of rewriting the label.
     *
     * @param humanIsAsserting true when THIS write introduced the {@code DEAL_RATING} label, so an
     *                         impossible claim is the caller's to fix and is refused; false at
     *                         pricing time and on a re-quote that merely carried an existing label
     *                         through (the UI round-trips {@code ratingSource} back unchanged), where
     *                         nobody is asserting anything new and the label is corrected + stamped
     *                         instead. Refusing a caller for a claim they did not make would turn a
     *                         platform-side correction into their error.
     */
    private RatingClaim holdDealRatingClaim(RarocCase c, boolean humanIsAsserting) {
        String seedRef = trim(c.getSeededFromReference());
        String ofRecord = dealGradeOfRecord(seedRef);
        RatingClaim claim = new RatingClaim(seedRef, ofRecord,
                ofRecord != null && ofRecord.equals(c.getAssumedGrade()), null);
        if (c.getRatingSource() != RatingSource.DEAL_RATING || claim.earnsDealRating()) {
            return claim;
        }
        if (ofRecord == null) {
            if (humanIsAsserting) {
                throw ApiException.badRequest(seedRef == null
                        ? "ratingSource=DEAL_RATING claims the grade was copied from a seed "
                                + "application's rating of record, but this case has no seed "
                                + "(seedFromApplicationReference) — use ASSUMED or QUOTED"
                        : "ratingSource=DEAL_RATING cannot be asserted: seed application " + seedRef
                                + " has no rating of record to copy — use ASSUMED or QUOTED");
            }
            c.setRatingSource(RatingSource.ASSUMED);
            return claim.corrected(seedRef == null
                    ? "no seed application, so there is no deal rating to have been copied"
                    : "seed application " + seedRef + " has no rating of record");
        }
        c.setRatingSource(RatingSource.ASSUMED);
        return claim.corrected(("grade %s is not %s's rating of record (%s), so the grade is the "
                + "pricer's own").formatted(c.getAssumedGrade(), seedRef, ofRecord));
    }

    /**
     * Record a corrected provenance claim — a no-op when nothing was corrected.
     *
     * <p>Stamped {@code SYSTEM}: the PLATFORM made this correction, not the human who triggered the
     * write, and attributing it to them would misrecord who said what. The triggering actor is named
     * in the detail instead, so the trail still answers "whose write was this". No AI is involved.
     */
    private void stampRatingSourceCorrection(RarocCase c, String actor, RatingClaim claim) {
        if (claim.correction() == null) {
            return;
        }
        // The summary states the REASON rather than asserting a fixed cause: the two unearned shapes
        // ("nothing to copy" and "the grade contradicts what was copied") are different facts, and
        // on the normal seed-and-override path the label was set by the SEED, not claimed by the
        // pricer — so the wording attributes nothing to them beyond triggering the write.
        audit.engine("RAROC_CASE_RATING_SOURCE_CORRECTED", "RarocCase", c.getCaseRef(),
                ("RAROC case %s could not keep ratingSource=DEAL_RATING — corrected to %s because %s. "
                        + "The grade (%s) and every figure are UNCHANGED; only the provenance label "
                        + "moved.")
                        .formatted(c.getCaseRef(), c.getRatingSource(), claim.correction(),
                                c.getAssumedGrade()),
                Map.of("caseRef", c.getCaseRef(),
                        // The claim the ROW was carrying — deliberately not "what the actor said",
                        // since the seed path sets this label itself.
                        "claimedRatingSource", RatingSource.DEAL_RATING.name(),
                        "correctedRatingSource", c.getRatingSource().name(),
                        "reason", claim.correction(),
                        "assumedGrade", c.getAssumedGrade(),
                        "seededFromReference", claim.seedOrBlank(),
                        "dealRatingOfRecord", claim.dealGradeOrBlank(),
                        "triggeredBy", actor,
                        "figuresTouched", false));
    }

    /** One sentence naming exactly what the case's grade rests on. Never self-contradictory. */
    private static String ratingSourceBasisNote(RarocCase c, RatingClaim claim) {
        if (c.getRatingSource() == RatingSource.DEAL_RATING) {
            // Unreachable unless the claim is earned: holdDealRatingClaim runs first.
            return ("Copied from seed application %s's rating of record (%s), read through the "
                    + "canonical rating accessor; the case's grade IS that grade.")
                    .formatted(claim.seedReference(), claim.dealGradeOfRecord());
        }
        String own = c.getRatingSource() == RatingSource.QUOTED
                ? "A grade quoted by the client / an external agency mapping"
                : "The pricer's own assumption";
        if (claim.seedReference() == null) {
            return own + " — there is no seed application, so no deal rating stands behind it.";
        }
        if (claim.dealGradeOfRecord() == null) {
            return own + " — seed application " + claim.seedReference() + " has no rating of record.";
        }
        return own + " — seed application " + claim.seedReference() + "'s rating of record says "
                + claim.dealGradeOfRecord()
                + (claim.agrees() ? " (the same grade, but not claimed as its source)."
                                  : ", which is NOT this grade.");
    }

    // ------------------------------------------------------------------ provenance

    /**
     * The case's additive detail block: the resolved hurdle's provenance, the deterministic peer
     * benchmark shown ALONGSIDE the RAROC price (never blended into it), the input provenance and
     * the exact engines + rule-pack versions that produced every figure. This is what the screen's
     * "provenance" panel reads.
     */
    private Map<String, Object> detailOf(RarocCase c, CapitalResult capital, PricingResult priced,
                                         FtpService.FtpResult ftp, RulePackDto pricingPack,
                                         RulePackDto pdPack, RulePackDto lgdPack,
                                         RulePackDto capPack, RulePackDto ecraPack,
                                         RatingClaim claim) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("hurdle", pricingEngine.hurdleView(pricingPack, c.getSegment()));

        Map<String, Object> peer = peerPricing.resolve(c.getSegment(), c.getAssumedGrade(),
                c.getFacilityType(), ftp.ftp());
        if (Boolean.TRUE.equals(peer.get("available")) && peer.get("peerRate") instanceof Number pr) {
            peer.put("rarocRecommendedRate", round6(priced.getRecommendedRate()));
            peer.put("rarocMinusPeerBps",
                    Math.round((priced.getRecommendedRate() - pr.doubleValue()) * 10_000.0));
        }
        detail.put("peer", peer);
        detail.put("ftp", ftp.breakdown());

        Map<String, Object> provenance = new LinkedHashMap<>();
        provenance.put("inputSource", c.getInputSource().name());
        provenance.put("seededFromReference", c.getSeededFromReference() == null ? "" : c.getSeededFromReference());
        provenance.put("applicationReference", c.getApplicationReference() == null ? "" : c.getApplicationReference());
        provenance.put("standalone", c.getApplicationReference() == null);
        provenance.put("ratingSource", c.getRatingSource().name());
        provenance.put("assumedGrade", c.getAssumedGrade());
        // The three fields that make the rating claim CHECKABLE from the block itself, rather than a
        // bare label a reader has to take on trust. The invariant, enforced by holdDealRatingClaim
        // before this block is built: ratingSource == DEAL_RATING implies seededFromReference is
        // set, dealRatingOfRecord == assumedGrade, and dealRatingAgrees. An ABSENT deal rating is an
        // explicit blank — never a plausible-looking grade.
        provenance.put("dealRatingOfRecord", claim.dealGradeOrBlank());
        provenance.put("dealRatingAgrees", claim.agrees());
        provenance.put("ratingSourceBasis", ratingSourceBasisNote(c, claim));
        provenance.put("pdSource", packLabel(pdPack));
        provenance.put("lgdSource", packLabel(lgdPack));
        provenance.put("capitalPack", packLabel(capPack));
        provenance.put("ecraPack", packLabel(ecraPack));
        provenance.put("pricingPack", packLabel(pricingPack));
        provenance.put("engines", List.of(
                "CapitalEngine.compute (exposure class · risk weight · CRM · RWA · capital)",
                "FtpService.computeFtp (term-structured, behaviourally-adjusted funding rate)",
                "PricingEngine.price (RAROC price against the resolved hurdle)",
                "RatingEngine.lgd + RATING_PD_MAP pack (LGD / PD from the grade)"));
        provenance.put("note", "Deterministic: computed by the SAME engines a booked deal uses, with "
                + "no second implementation of the arithmetic and no generative AI in the figure path. "
                + "Nothing here writes to any application's pricing or capital of record.");
        detail.put("provenance", provenance);

        // Inputs the case captures for the record. The repayment profile and the limit / guarantor /
        // group context are DISCLOSED rather than priced: the deterministic RAROC engines take
        // exposure, tenor, security and grade, so letting these move the figure would fork the
        // maths and break parity with the booked-deal path. They are quoted here so a reviewer can
        // see the whole quote, and so a future pack-driven treatment has an auditable starting point.
        Map<String, Object> captured = new LinkedHashMap<>();
        captured.put("repaymentProfile", c.getRepaymentProfile() == null ? "" : c.getRepaymentProfile());
        captured.put("moratoriumMonths", c.getMoratoriumMonths());
        captured.put("limitReference", c.getLimitReference() == null ? "" : c.getLimitReference());
        captured.put("limitHeadroom", c.getLimitHeadroom());
        captured.put("limitHeadroomSufficient", c.getLimitHeadroom() >= c.getRequestedAmount());
        captured.put("guarantorName", c.getGuarantorName() == null ? "" : c.getGuarantorName());
        captured.put("guaranteeAmount", c.getGuaranteeAmount());
        captured.put("groupReference", c.getGroupReference() == null ? "" : c.getGroupReference());
        captured.put("groupName", c.getGroupName() == null ? "" : c.getGroupName());
        captured.put("assumedDscr", c.getAssumedDscr());
        captured.put("dueDiligenceDone", c.isDueDiligenceDone());
        captured.put("figureImpact", "DISCLOSED_NOT_PRICED — the repayment profile, limit, guarantor "
                + "and group context are captured for the record; the deterministic figures are driven "
                + "by exposure, tenor, security and grade exactly as on the deal path.");
        detail.put("capturedInputs", captured);

        Map<String, Object> aggregate = new LinkedHashMap<>();
        aggregate.put("pricingEad", priced.getEad());
        aggregate.put("capitalEad", capital.getEad());
        aggregate.put("rwa", capital.getRwa());
        aggregate.put("capitalRequired", capital.getCapitalRequired());
        aggregate.put("recommendedRate", priced.getRecommendedRate());
        aggregate.put("raroc", priced.getRaroc());
        aggregate.put("hurdleRaroc", priced.getHurdleRaroc());
        aggregate.put("belowHurdle", priced.isBelowHurdle());
        detail.put("aggregate", aggregate);
        return detail;
    }

    // ------------------------------------------------------------------ helpers

    private RarocCase require(String caseRef) {
        String ref = trim(caseRef);
        if (ref == null) {
            throw ApiException.badRequest("A RAROC case reference is required");
        }
        return cases.findByCaseRef(ref)
                .orElseThrow(() -> ApiException.notFound("No RAROC case " + ref));
    }

    private void requireActor(String actor, String action) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to " + action);
        }
    }

    private void requireField(String value, String name) {
        if (value == null || value.isBlank()) {
            throw ApiException.badRequest(name + " is required on a RAROC case");
        }
    }

    private RatingSource parseRatingSource(String raw) {
        try {
            return RatingSource.valueOf(upper(raw));
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("ratingSource must be one of ASSUMED / QUOTED / DEAL_RATING");
        }
    }

    private String generateRef() {
        for (int i = 0; i < 8; i++) {
            String ref = "RC-" + UUID.randomUUID().toString().replace("-", "").substring(0, 6).toUpperCase();
            if (!cases.existsByCaseRef(ref)) {
                return ref;
            }
        }
        return "RC-" + UUID.randomUUID().toString().replace("-", "").substring(0, 10).toUpperCase();
    }

    private static String packLabel(RulePackDto pack) {
        return pack == null ? "" : pack.code() + " v" + pack.version();
    }

    private static boolean eq(String a, String b) {
        return a == null ? b == null : a.equals(b);
    }

    private static String trim(String s) {
        if (s == null) {
            return null;
        }
        String t = s.trim();
        return t.isEmpty() ? null : t;
    }

    private static String upper(String s) {
        String t = trim(s);
        return t == null ? null : t.toUpperCase();
    }

    /** Locale-stable grouped amount for the audit summary (never the machine-readable figure). */
    private static String fmtAmount(double v) {
        return String.format(Locale.ROOT, "%,.0f", v);
    }

    private static double round6(double v) {
        return Math.round(v * 1_000_000.0) / 1_000_000.0;
    }
}
