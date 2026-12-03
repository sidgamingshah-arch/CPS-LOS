package com.helix.decision.dto;

import java.util.List;
import java.util.Map;

/**
 * The case view ({@code GET /api/case/{ref}}): ONE read of the facts the case-led navigator's case state
 * needs, replacing its ~24-read client fan-out (docs/CASE-NAV-PLAN.md §5.2 / §13). A pure aggregation of
 * existing reads: every fact is QUOTED from the endpoint named in its section's {@code sources}, never
 * computed here, and nothing is written (no audit event, no X-Actor needed).
 */
public final class CaseViewDtos {

    private CaseViewDtos() {
    }

    /** The section's read answered and holds a record (or, for a list, the list — possibly empty). */
    public static final String OK = "OK";
    /** The read answered and holds no record yet (e.g. no decision routed, no rating computed). */
    public static final String NONE = "NONE";
    /** The read failed — or answered something unusable — so the facts are a STATED GAP; {@code reason} says why. */
    public static final String NOT_STATED = "NOT_STATED";

    /**
     * One section of the case view.
     *
     * @param state     {@link #OK} / {@link #NONE} / {@link #NOT_STATED}
     * @param sources   the existing reads (gateway paths, {@code GET /<svc>/api/...}) every fact here is quoted
     *                  from — re-reading any of them returns the same values
     * @param reason    why the section is NOT_STATED (or NONE), in the upstream's own words; null when OK
     * @param facts     the quoted facts; null when NOT_STATED (a gap is never filled with 0 / false)
     * @param notStated facts this section names but its source did not state (a field the upstream did not
     *                  return, or a fact no existing read carries) — each as {@code "field: why"}
     */
    public record CaseSection(String state, List<String> sources, String reason, Map<String, Object> facts,
                              List<String> notStated) {
    }

    /**
     * The whole case view. Each section is independently fail-soft: an upstream that is down, or that does
     * not know the deal, makes ITS section NOT_STATED with the reason, and every other section still reads.
     *
     * <p>Sections: the deal, its borrower and its proposed structure ({@code deal}, {@code counterparty},
     * {@code proposal}, {@code structure});
     * appraisal ({@code documents}, {@code spread}, {@code analysis}, {@code rating}, {@code scoringApproval},
     * {@code validity}, {@code pricing}, {@code pricingExceptions}); review and sanction ({@code proposals},
     * {@code commentary}, {@code decision}, the committee {@code round}); documentation and release
     * ({@code cad}, {@code perfection}, {@code cpGates}, {@code limits}, {@code disbursement}); monitoring ({@code covenants}, {@code schedules}, {@code mer},
     * {@code collections}, {@code ratingReviews}); the open {@code workItems}; and the risk summary's
     * {@code capital} row (appended last, additively: an older reader that does not know it ignores it); then
     * (LIFECYCLE-PLAN §6.1, appended after it, additively) origination's lifecycle verdict ({@code lifecycle},
     * quoting {@code GET /origination/api/applications/{ref}/lifecycle}) and the workflow tracker
     * ({@code tracker}, quoting {@code GET /workflow/api/workflow/instances/{ref}}: the instance, its
     * {@code tracking} verdict — owner and stage SLA, computed by workflow-service — and its stages' evidence
     * fields); then (Theme B1–B3, appended last, additively) the facility {@code assessment} of record, quoting
     * {@code GET /risk/api/assessments/{ref}/of-record} (NONE until a named person confirms one).</p>
     *
     * @param notStatedSections the names of the sections that read NOT_STATED (empty when every read answered)
     */
    public record CaseView(String applicationRef, String asOf, boolean readOnly, String basis,
                           CaseSection deal, CaseSection proposal, CaseSection spread, CaseSection rating,
                           CaseSection pricing, CaseSection decision, CaseSection cad, CaseSection limits,
                           CaseSection disbursement, CaseSection covenants, CaseSection mer,
                           CaseSection workItems, CaseSection documents, CaseSection analysis,
                           CaseSection proposals, CaseSection commentary, CaseSection pricingExceptions,
                           CaseSection schedules, CaseSection collections, CaseSection ratingReviews,
                           CaseSection structure, CaseSection validity, CaseSection scoringApproval,
                           CaseSection perfection, CaseSection cpGates, CaseSection round,
                           CaseSection counterparty, CaseSection capital, CaseSection lifecycle,
                           CaseSection tracker, CaseSection assessment, List<String> notStatedSections) {
    }
}
