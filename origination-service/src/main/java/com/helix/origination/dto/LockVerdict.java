package com.helix.origination.dto;

import java.util.List;

/**
 * Origination's OWN verdict of a deal's two write locks ({@code GET /api/applications/{ref}/locks}): whether a
 * structure write (facility / collateral / sublimit add, edit, delete) and a financials write (spread, override,
 * doc-intel population) would be refused NOW, and why. Computed by the same code the write guards run
 * ({@code OriginationService#locks}), so the read and the 409 cannot disagree.
 *
 * @param applicationRef     the deal
 * @param applicationStatus  its stored status (the status half of both locks)
 * @param structureLocked    a structure write would be refused 409 (status past PRICING, or STRUCTURE_LOCKED)
 * @param financialsLocked   a financials write would be refused 409 (status past PRICING, or FINANCIALS_LOCKED)
 * @param reasons            the write guards' own refusal texts, status half first; empty when nothing locks
 * @param basis              {@code OPEN} (nothing locks), {@code STATUS} (the status alone), {@code DECISION} (a
 *                           routed / decided credit decision alone) or {@code STATUS_AND_DECISION}
 * @param lockingDecisionId      the credit decision that locks the deal (decision-service's id), or null
 * @param lockingDecisionStatus  its status (PENDING_APPROVAL / DECIDED / …), or null
 * @param lockingDecisionOutcome its outcome when decided, or null
 * @param decisionRecordRead true when decision-service's history was read; false only when the STATUS alone
 *                           locks and the history could not be read (the verdict does not depend on it then —
 *                           otherwise an unreadable history is a 502, exactly as the write guards fail closed)
 * @param rule               the rule, stated once, as the write guards apply it
 */
public record LockVerdict(String applicationRef, String applicationStatus, boolean structureLocked,
                          boolean financialsLocked, List<String> reasons, String basis, Object lockingDecisionId,
                          String lockingDecisionStatus, String lockingDecisionOutcome, boolean decisionRecordRead,
                          String rule) {
}
