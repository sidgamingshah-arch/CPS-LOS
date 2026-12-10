package com.helix.risk.dto;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * Wire shapes of the rating-calibration reads: the strict config-service rule-pack view, the
 * read-only RATING_PD_MAP impact preview and the coverage status. Nothing here is AI — every number
 * is arithmetic over governed packs and the stored book.
 */
public final class CalibrationDtos {

    private CalibrationDtos() {
    }

    /** config-service's RulePack as risk-service reads it strictly (no silent fallback). */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RulePackView(Long id, String code, String type, String jurisdiction, int version,
                               boolean active, Boolean fullySignedOff, String effectiveFrom,
                               String createdBy, String policySignedOffBy, String modelRiskSignedOffBy,
                               Map<String, Object> payload) {
        public RulePackDto toDto() {
            return new RulePackDto(id, code, type, jurisdiction, version, payload);
        }
    }

    /** One side (candidate or active) of the preview. {@code pds} is in ladder order, null = missing. */
    public record PackSide(Long id, String code, int version, String jurisdiction, boolean active,
                           boolean fullySignedOff, String status, String createdBy,
                           String calibrationSource, String calibrationRef, String coverage,
                           List<String> missingGrades, Map<String, Double> pds, Map<String, Object> calibration) {
    }

    /**
     * One master-scale grade: the CURRENT book at that grade of record ({@code finalGrade}) and what
     * the candidate would do to a rating at it.
     *
     * @param activePd        what a NEW rating at this grade gets today (the per-grade built-in PD
     *                        when the active pack lacks the grade — {@code activePdServedBy})
     * @param elOfRecord      Σ rating.pd × lgd × ead over the book at this grade (the pinned PDs)
     * @param byPinnedPack    count of those ratings by the PD pack they are pinned to
     */
    public record GradeImpact(String grade, int ratings, double ead, Double activePd, String activePdServedBy,
                              Double candidatePd, Double pdDelta, Double pdDeltaBps,
                              double elOfRecord, Double elActive, Double elCandidate, Double elDelta,
                              Map<String, Integer> byPinnedPack) {
    }

    public record Totals(int ratings, double ead, double elOfRecord, Double elActive, Double elCandidate,
                         Double elDelta, List<String> gradesWithPdChange, List<String> gradesNotInCandidate,
                         String amountBasis) {
    }

    public record BelowHurdleIndicative(boolean computed, String basis, int pricedRatings, int notComputable,
                                        int newlyBelowHurdle, int newlyAboveHurdle,
                                        Boolean deviationEscalatesOneLevel, Integer indicativeRoutingChanges,
                                        String note) {
    }

    public record Routing(int tierChanges, String tierBasis, BelowHurdleIndicative belowHurdleIndicative) {
    }

    public record Evidence(boolean outcomeBasedDiscriminatoryEvidence, String statement) {
    }

    public record BookAsOf(int ratingsConsidered, Long maxRatingId, int excludedNoJurisdiction,
                           int excludedOtherJurisdiction) {
    }

    /**
     * The read-only Calibration Impact Preview. {@code packId} / {@code packCode} / {@code version}
     * echo the CANDIDATE at the top level so a server-to-server caller can check what was previewed.
     * {@code previewHash} is a SHA-256 over the canonical JSON of this record with
     * {@code previewHash} and {@code generatedAt} null: the same book and packs give the same hash.
     */
    public record CalibrationPreview(String jurisdiction, String packType, Long packId, String packCode,
                                     Integer version, PackSide candidate, PackSide active, String activeBasis,
                                     List<GradeImpact> perGrade, Totals totals, Routing routing,
                                     String noRetroactiveMovement, Evidence evidence, BookAsOf bookAsOf,
                                     String previewHash, Instant generatedAt) {
        public CalibrationPreview withHash(String hash, Instant at) {
            return new CalibrationPreview(jurisdiction, packType, packId, packCode, version, candidate, active,
                    activeBasis, perGrade, totals, routing, noRetroactiveMovement, evidence, bookAsOf, hash, at);
        }
    }

    /** One jurisdiction's ACTIVE RATING_PD_MAP and how the rating path treats it. */
    public record CoverageRow(String jurisdiction, Long packId, String packCode, Integer packVersion,
                              String coverage, List<String> missingGrades, String calibrationSource,
                              String calibrationRef, String behaviour) {
    }

    /** VERIFIED (every jurisdiction read) | UNVERIFIED (config unreachable) | PENDING (not yet run). */
    public record CoverageScan(String result, Instant scannedAt, List<CoverageRow> rows, String message) {
    }

    public record CalibrationStatus(CoverageScan startup, CoverageScan live) {
    }
}
