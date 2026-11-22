package com.helix.risk.dto;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * Read-only projections behind the COMPANY RATING report — the per-obligor rating DOCUMENT
 * (the last of the five rating reports in {@code docs/FEATURE-COVERAGE.md}).
 *
 * <p>It is an ASSEMBLY, not a computation: every figure here is quoted verbatim from an
 * already-persisted authoritative row ({@code ratings}, {@code capital_results},
 * {@code pricing_results}) or from an upstream read. Nothing in this file is a new figure and
 * nothing is recomputed — the one derived number, {@link ScorecardFactor#recomputedContribution},
 * exists purely to PROVE the stored contribution is internally consistent and is reported beside
 * the stored value rather than replacing it.</p>
 *
 * <h2>Why sections carry an explicit status</h2>
 * <p>A rating document that silently omits its peer section still LOOKS like a complete document.
 * So every section of the report publishes a {@link SectionStatus}: {@link #AVAILABLE},
 * {@link #NOT_APPLICABLE} (the source genuinely has nothing for this subject — e.g. the deal is
 * not booked yet, so there is no Customer-360) or {@link #UNAVAILABLE} (the source could not be
 * read — an outage). A degraded section is therefore VISIBLE on the page and in the payload; it
 * never renders as absent data. The payload field of a non-AVAILABLE section is ALWAYS {@code null}
 * — never an empty object/list that would read as "nothing to report" — so a consumer can rely on
 * {@code payload != null} being exactly equivalent to {@code status == AVAILABLE}.</p>
 */
public final class CompanyRatingDtos {

    private CompanyRatingDtos() {
    }

    /** The section was read and is present. */
    public static final String AVAILABLE = "AVAILABLE";
    /** The source is healthy but holds nothing for this subject (e.g. the deal is not booked). */
    public static final String NOT_APPLICABLE = "NOT_APPLICABLE";
    /** The source could not be read (outage / unexpected error) — NOT the same as "no data". */
    public static final String UNAVAILABLE = "UNAVAILABLE";

    /**
     * One section of the document and whether it could be assembled.
     *
     * @param key    stable section key ({@code obligor}, {@code rating}, {@code scorecard},
     *               {@code provenance}, {@code capital}, {@code pricing}, {@code peers},
     *               {@code obligorRollup}, {@code history})
     * @param label  human label for the report header
     * @param status {@link #AVAILABLE} | {@link #NOT_APPLICABLE} | {@link #UNAVAILABLE}
     * @param source which system the section came from ({@code risk-service} /
     *               {@code origination-service} / {@code portfolio-service}), so a reader can see
     *               WHICH system degraded
     * @param detail why, when the status is not AVAILABLE (always non-blank in that case)
     */
    public record SectionStatus(String key, String label, String status, String source, String detail) {
    }

    /** Obligor identity + deal envelope, quoted from origination-service's credit-inputs snapshot. */
    public record ObligorIdentity(String counterpartyRef, String counterpartyName, String jurisdiction,
                                  String segment, String sector, String facilityType,
                                  double requestedAmount, String currency, int tenorMonths,
                                  boolean secured, String collateralType, double collateralValue,
                                  boolean spreadConfirmed) {
    }

    /**
     * The AUTHORITATIVE rating, quoted verbatim from the same {@code ratings} row that
     * {@code GET /api/risk/{ref}/rating} publishes. {@code totalScore} on
     * {@link ScorecardBreakdown} is the scorecard's own factor total from the stored breakdown,
     * which differs from {@code modelScore} when the grade came from a confirmed MODEL_OF_RECORD
     * instance — both are reported so neither is implied to be the other.
     */
    public record RatingOfRecord(String modelGrade, String finalGrade, double modelScore, double pd,
                                 double lgd, double ead, String gradeSource, String pdSource,
                                 String lgdSource, String scorecardSource, String philosophy,
                                 boolean investmentGrade, Instant ratedAt, int scoringRuns) {
    }

    /**
     * One scorecard factor. {@code contribution} is the STORED contribution;
     * {@code recomputedContribution} is {@code score × weight} recomputed here only to evidence
     * internal consistency (it never replaces the stored value).
     */
    public record ScorecardFactor(String factor, double value, double score, double weight,
                                  double contribution, double recomputedContribution,
                                  double contributionShare) {
    }

    /**
     * The scorecard factor breakdown with its own consistency evidence: the factor weights should
     * sum to 1, and the factor contributions should sum to the stored {@code totalScore}.
     */
    public record ScorecardBreakdown(List<ScorecardFactor> factors, double weightTotal,
                                     double contributionTotal, double totalScore,
                                     double contributionVariance, boolean internallyConsistent,
                                     Map<String, Object> quantitativeSource) {
    }

    /** Override + approval provenance: who moved the grade, by how many notches, why, and who signed. */
    public record RatingProvenance(boolean overridden, int overrideNotches, String reasonCode,
                                   String overrideNote, String overriddenBy, boolean escalated,
                                   Boolean approvalRequired, String requiredAuthority,
                                   String approvalStatus, boolean confirmed, String confirmedBy,
                                   Instant confirmedAt) {
    }

    /** Deterministic capital figures, quoted from the latest {@code capital_results} row. */
    public record CapitalOfRecord(String jurisdiction, String exposureClass, double ead,
                                  double baseRiskWeight, double appliedRiskWeight, double rwa,
                                  double capitalRequired, double capitalRatio, double rwaDensity,
                                  double collateralHaircut, double securedPortion, double unsecuredPortion,
                                  String capitalPack, String ecraPack, Instant computedAt) {
    }

    /** RAROC pricing of record, quoted from the latest {@code pricing_results} row. */
    public record PricingOfRecord(double recommendedRate, double raroc, double hurdleRaroc,
                                  boolean belowHurdle, double expectedLoss, double capitalCharge,
                                  double costOfFundsAmount, double opexAmount, double ead,
                                  Instant computedAt) {
    }

    /** One benchmarked metric from the peer cohort (portfolio-service {@code /api/peers}). */
    public record PeerMetric(String metric, String label, double p25, double p50, double p75,
                             double mean, int count, Double subjectValue, Double subjectPercentile) {
    }

    /**
     * Where this obligor sits against comparable booked exposures. Advisory statistics, never a figure of record.
     * {@code eadCurrency} is the one currency the peers' EADs were converted into (the deal's own currency when
     * the credit inputs state it — the unit the rating's EAD is in); {@code warnings} is portfolio-service's own
     * account of what the conversion left out, or of why the subject is not positioned on EAD.
     */
    public record PeerPositioning(String basis, String segment, String sector, int cohortSize,
                                  List<PeerMetric> metrics, String note, String eadCurrency,
                                  List<String> warnings) {
    }

    /**
     * One grade movement in the deal's history. {@code source} is {@code RATING_ROW} (an accumulated
     * scoring run) or {@code AUDIT_EVENT} (the append-only grade trail, which is the only place an
     * in-place override/confirm is preserved).
     */
    public record GradeMovement(Instant at, String event, String source, String fromGrade, String toGrade,
                                Integer notches, String reasonCode, String actor, String actorType,
                                Double pd, Double score, String note) {
    }

    /**
     * The assembled Company Rating document.
     *
     * <p>{@code deterministic} is always true and {@code aiInvolved} always false: no generative
     * step contributes to this document. Any non-AVAILABLE section has a {@code null} payload —
     * {@code history} included, which is null rather than an empty list when it could not be read —
     * plus a matching entry in {@link #sections()} naming which upstream degraded and why.</p>
     */
    public record CompanyRatingReport(String applicationReference, Instant generatedAt, String generatedBy,
                                      boolean deterministic, boolean aiInvolved, String basis,
                                      ObligorIdentity obligor, RatingOfRecord rating,
                                      ScorecardBreakdown scorecard, RatingProvenance provenance,
                                      CapitalOfRecord capital, PricingOfRecord pricing,
                                      PeerPositioning peers, Map<String, Object> obligorRollup,
                                      List<GradeMovement> history, List<SectionStatus> sections) {
    }
}
