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

/**
 * Rating-transition matrix API — a fixed, deterministic report over the booked book.
 *
 * <p>Read-only. The matrix is <b>origination → current</b>: the exposure row persists only the
 * grade snapshotted at first booking plus the current grade of record, so there are no intermediate
 * steps and no as-of dates to slice by. The response states that population and caveat explicitly —
 * do not quote it as a period-over-period migration matrix.</p>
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
     * The matrix, optionally scoped. Both filters are optional exact matches (case-insensitive);
     * omitting them reports the whole booked book.
     */
    @GetMapping
    public RatingTransitionMatrix matrix(@RequestParam(required = false) String jurisdiction,
                                         @RequestParam(required = false) String segment,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to run the rating-transition matrix");
        }
        if (roles != null) roles.require(actor, ProtectedAction.REPORT_RUN);
        return transitions.matrix(jurisdiction, segment, actor);
    }
}
