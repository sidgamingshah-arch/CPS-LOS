package com.helix.origination.dto;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/** The application-lifecycle endpoints' shapes (LIFECYCLE-PLAN §3). */
public final class LifecycleDtos {

    private LifecycleDtos() {
    }

    /**
     * {@code POST /api/applications/{ref}/lifecycle}'s answer.
     *
     * @param outcome         {@code MOVED} (status changed), {@code REBASED} (same status, new decision of record)
     *                        or {@code NO_CHANGE} (nothing written, no audit row)
     * @param from            the status before
     * @param to              the status after (the DERIVED status; the body never chooses it)
     * @param statusBasis     the basis after ({@code LIFECYCLE} once moved)
     * @param basisDecisionId the credit decision of record the status was derived from
     * @param event           the event the caller named (ROUTED / DECIDED)
     * @param ignoredFields   every body key other than {@code event} / {@code decisionId}, echoed, never read
     */
    public record LifecycleResult(String applicationRef, String outcome, String from, String to, String statusBasis,
                                  Long basisDecisionId, String event, List<String> ignoredFields) {
    }

    /**
     * {@code GET /api/applications/{ref}/lifecycle}: the stored status beside the status the decision of record
     * derives, computed by the same {@code StatusOfRecord.derive}. Writes nothing.
     *
     * @param derivation       {@code DERIVED}, {@code NO_DECISION} (empty history: the status is origination's
     *                         own), or the refusal code when the history cannot give one
     *                         ({@code UNRECOGNISED_DECISION} / {@code DECIDER_NOT_HUMAN})
     * @param derivationReason the refusal's text when {@code derivation} is a refusal code, else null
     * @param expectedEvent    the event the decision of record supports (ROUTED / DECIDED), or null
     * @param inSync           the stored status is the one the evidence gives (or not lifecycle-owned when there is
     *                         no decision of record)
     */
    public record LifecycleVerdict(String applicationRef, String status, String statusBasis, Long statusDecisionId,
                                   Instant statusChangedAt, String statusAttributedTo, String derivedStatus,
                                   Long derivedBasisDecisionId, String expectedEvent, String derivation,
                                   String derivationReason, boolean inSync, String rule) {
    }

    /** {@code POST /api/applications/lifecycle/reconcile}'s report. Drift is reported, never invented. */
    public record ReconcileReport(String requestedBy, int examined, List<Map<String, Object>> moved, int unchanged,
                                  List<Map<String, Object>> drift, List<Map<String, Object>> failures, String rule) {
    }
}
