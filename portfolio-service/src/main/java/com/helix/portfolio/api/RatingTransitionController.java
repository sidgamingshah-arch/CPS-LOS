package com.helix.portfolio.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.portfolio.dto.TransitionDtos.RatingTransitionMatrix;
import com.helix.portfolio.service.RatingTransitionService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.DateTimeException;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZoneOffset;

/**
 * Rating-transition matrix API — fixed, deterministic reports over the book. TWO routes, one per
 * basis, deliberately NOT one route with a mode flag: the bases have different populations and
 * different exposure figures, and a route that silently changed meaning when a date appeared is
 * exactly the reinterpretation this API refuses.
 *
 * <ul>
 *   <li>{@code GET /api/rating-transitions} — <b>origination → current</b> over the BOOKED exposure
 *       rows. The exposure row persists only the grade snapshotted at first booking plus the current
 *       grade of record, so there are no intermediate steps and no as-of dates to slice by. Passing a
 *       date here is a 400 that points at the period route; it is never quietly ignored.</li>
 *   <li>{@code GET /api/rating-transitions/period?fromDate&toDate} — a genuine
 *       <b>period-over-period</b> migration matrix over risk-service's append-only rating history.</li>
 * </ul>
 *
 * <p>Both are read-only, and both state their population and caveat explicitly in the response
 * ({@code basis} / {@code basisLabel} / {@code population} / {@code note}).</p>
 *
 * <p>Governance mirrors the sibling report surface ({@code /api/reports}): a NAMED actor is
 * required (the run is stamped into the append-only audit trail, so there is no default principal
 * to fabricate) and the actor must hold a role permitted to run a report. The role check is skipped
 * when no {@link ActorDirectory} bean is present, matching {@code ReportsController}.</p>
 */
@RestController
@RequestMapping("/api/rating-transitions")
public class RatingTransitionController {

    private final RatingTransitionService transitions;
    /** Optional — when absent we skip the role check (matches ReportsController behaviour). */
    private final ActorDirectory roles;

    public RatingTransitionController(RatingTransitionService transitions,
                                      @Autowired(required = false) ActorDirectory roles) {
        this.transitions = transitions;
        this.roles = roles;
    }

    /**
     * ORIGINATION_TO_CURRENT, optionally scoped. Both filters are optional exact matches
     * (case-insensitive); omitting them reports the whole booked book.
     *
     * <p>{@code fromDate}/{@code toDate} are accepted ONLY to reject them: this basis has no as-of
     * dating, so honouring a window here would misrepresent an origination→current grid as a period
     * one. They are declared so the rejection is explicit rather than a silently dropped parameter.</p>
     */
    @GetMapping
    public RatingTransitionMatrix matrix(@RequestParam(required = false) String jurisdiction,
                                         @RequestParam(required = false) String segment,
                                         @RequestParam(required = false) String fromDate,
                                         @RequestParam(required = false) String toDate,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        requireReportActor(actor);
        if (notBlank(fromDate) || notBlank(toDate)) {
            throw ApiException.badRequest(
                    "The ORIGINATION_TO_CURRENT basis carries no as-of dating — the booked exposure "
                            + "row holds no intermediate rating steps. For a dated window call "
                            + "GET /api/rating-transitions/period?fromDate=&toDate= instead.");
        }
        return transitions.matrix(jurisdiction, segment, actor);
    }

    /**
     * PERIOD_OVER_PERIOD over the append-only rating history. {@code fromDate} and {@code toDate} are
     * both REQUIRED and the window is INCLUSIVE of both bounds.
     *
     * <p>Each accepts either a {@code yyyy-MM-dd} date — widened to that UTC day's start
     * ({@code fromDate}) or its very end ({@code toDate}), so a plain date window covers both whole
     * days — or a full ISO-8601 instant when a sub-day boundary is wanted (a same-day migration
     * window is only expressible that way). The response echoes the RESOLVED bounds it applied as
     * {@code windowOpen} / {@code windowClose}, so there is never any doubt which reading was used.</p>
     */
    @GetMapping("/period")
    public RatingTransitionMatrix periodMatrix(@RequestParam String fromDate,
                                               @RequestParam String toDate,
                                               @RequestParam(required = false) String jurisdiction,
                                               @RequestParam(required = false) String segment,
                                               @RequestHeader(value = "X-Actor", required = false) String actor) {
        requireReportActor(actor);
        return transitions.periodMatrix(bound(fromDate, "fromDate", false), bound(toDate, "toDate", true),
                jurisdiction, segment, actor);
    }

    private void requireReportActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to run the rating-transition matrix");
        }
        if (roles != null) roles.require(actor, ProtectedAction.REPORT_RUN);
    }

    /**
     * ISO-8601 instant, or a {@code yyyy-MM-dd} date widened to the start ({@code endOfDay=false}) or
     * the very end ({@code endOfDay=true}) of that UTC day. A malformed value is a 400 — a report
     * whose window silently defaulted would misstate its own population.
     */
    private static Instant bound(String raw, String field, boolean endOfDay) {
        String v = raw == null ? "" : raw.trim();
        if (v.isEmpty()) {
            throw ApiException.badRequest(field + " is required for the PERIOD_OVER_PERIOD basis");
        }
        try {
            return Instant.parse(v);
        } catch (DateTimeException ignored) {
            // fall through to the date form
        }
        try {
            LocalDate d = LocalDate.parse(v);
            return (endOfDay ? d.atTime(LocalTime.MAX) : d.atStartOfDay()).toInstant(ZoneOffset.UTC);
        } catch (DateTimeException e) {
            throw ApiException.badRequest(
                    field + " must be a yyyy-MM-dd date or an ISO-8601 instant, got: " + raw);
        }
    }

    private static boolean notBlank(String s) {
        return s != null && !s.isBlank();
    }
}
