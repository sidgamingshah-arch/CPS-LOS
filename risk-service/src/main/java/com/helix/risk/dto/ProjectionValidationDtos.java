package com.helix.risk.dto;

import java.math.BigDecimal;
import java.util.List;

/**
 * Projection validation (week U1, lane c): the FIXED response contract of
 * {@code GET /risk/api/risk/{ref}/projection-validation}. The renewal pack (decision-service) reads exactly these
 * fields; a field the read cannot state is null, never 0.
 */
public final class ProjectionValidationDtos {

    private ProjectionValidationDtos() {
    }

    /** Overall statuses. */
    public static final String EVALUATED = "EVALUATED";
    public static final String NOT_EVALUATED = "NOT_EVALUATED";
    public static final String NOT_STATED = "NOT_STATED";

    /** Line statuses. */
    public static final String WITHIN_TOLERANCE = "WITHIN_TOLERANCE";
    public static final String OUTSIDE_TOLERANCE = "OUTSIDE_TOLERANCE";
    public static final String LINE_NOT_STATED = "NOT_STATED";
    public static final String NOT_COMPARABLE = "NOT_COMPARABLE";

    public record ProjectionValidationView(String reference, String status, String reason, PolicyRef policy,
                                           Basis basis, String currency, List<LineView> lines) {
    }

    /** The governed record the read ran under (null when none was found). */
    public record PolicyRef(String recordKey, Integer version) {
    }

    public record Basis(ProjectionBasis projection, ActualBasis actual) {
    }

    /** The prior deal's latest CONFIRMED projection version (null fields when there is none). */
    public record ProjectionBasis(String reference, Integer versionNo, String confirmedBy) {
    }

    /** This deal's spread of record: the confirmed spread version (null when the spread is not confirmed). */
    public record ActualBasis(String reference, Integer spreadVersionNo) {
    }

    /**
     * One governed line for one projected year. {@code period} is the calendar year the projection year falls in
     * (the prior deal's base period's year-end year plus the projection year index). {@code variance = actual −
     * projected}; {@code variancePct = variance / |projected|} as a FRACTION (0.10 = ten per cent), both rounded
     * HALF_UP to the policy's scale; {@code withinTolerance} compares the EXACT {@code |variancePct|} (before rounding;
     * owner decision 2026-12-25) with {@code tolerancePct} (at or below = within).
     */
    public record LineView(String line, String period, BigDecimal projected, BigDecimal actual, BigDecimal variance,
                           BigDecimal variancePct, BigDecimal tolerancePct, Boolean withinTolerance, String status,
                           String reason) {
    }
}
