package com.helix.risk.dto;

import java.util.List;
import java.util.Map;

/**
 * DTOs for the rating-validity review workflow (project convention: entities are Lombok
 * beans, DTOs are records). The acting identity is never a field — it always comes from the
 * {@code X-Actor} header and is persisted on the item plus the audit trail.
 */
public final class RatingReviewDtos {

    private RatingReviewDtos() {
    }

    /**
     * Grant a time-boxed review exception. {@code reason} is mandatory. Either {@code deferDays}
     * or {@code deferUntil} (an ISO date, which wins when both are present) sets the deferral end;
     * the policy's {@code maxExceptionDays} caps the length. {@code asOf} is the operational date
     * the deferral runs from — the same point-in-time affordance the sweep has, so an operator (or
     * an e2e) can defer a review evaluated at a date other than today; it defaults to today.
     */
    public record ExceptionRequest(String reason, Integer deferDays, String deferUntil, String asOf) {
    }

    /** Record that the review actually happened; the note is optional but audited. */
    public record CompleteRequest(String note) {
    }

    /**
     * Read-only view of what the {@code RATING_VALIDITY_POLICY} master resolves to right now.
     * {@code configured == false} is the SKIP case: no period is invented in code.
     */
    public record PolicyView(boolean configured, String masterType, String policyKey, String jurisdiction,
                             Integer version, Integer maxExceptionDays, Integer maxExceptions,
                             List<Map<String, Object>> rules, String note) {
    }

    /**
     * Read-only "until when is this rating valid" view for one application — derived on the fly
     * from the rating's own timestamps plus the policy, persisting nothing and stamping no audit
     * event. This is what a rating screen shows next to the grade. Every figure in it
     * ({@code grade}, {@code pd}) is a read-only copy of the confirmed rating.
     *
     * @param dueDate      null when nothing is configured / no rule matches / no confirmed rating
     * @param daysToExpiry negative once the validity period has expired
     * @param rung         where the ageing ladder stands at {@code asOf} (null while still valid)
     */
    public record ValidityView(String reference, Long ratingId, boolean confirmed, String grade, Double pd,
                               java.time.Instant anchorAt, Integer validityMonths, java.time.LocalDate dueDate,
                               Integer graceDays, Integer escalationDays, Long daysToExpiry, boolean expired,
                               String rung, String masterType, String policyKey, String policyJurisdiction,
                               Integer policyVersion, String policyRuleId, Integer maxExceptionDays,
                               Long reviewItemId, String reviewStatus, boolean configured, String note) {
    }
}
