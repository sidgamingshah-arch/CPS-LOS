package com.helix.portfolio.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.portfolio.dto.RarocRollupDtos.RarocRollup;
import com.helix.portfolio.service.RarocRollupService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * RAROC roll-up API — the deterministic {@code FACILITY → TRANSACTION → CIF → GROUP} ladder with
 * projected vs existing side by side at every level.
 *
 * <p>Read-only, and it QUOTES rather than recomputes: every figure comes from the service that owns
 * it (risk-service for the pricing / capital / rating of record, this book for the booked exposure
 * and the tracked actual RAROC, limit-service for the utilisation ledger), and the roll-up only
 * sums those quoted numbers and takes stated weighted means of the ratios. There is deliberately no
 * RAROC formula behind this endpoint.</p>
 *
 * <p>Because it quotes, an unreadable upstream is a correctness failure and surfaces as <b>502</b>,
 * never as an empty roll-up — a zero would be indistinguishable from a book that genuinely carries
 * no RAROC. See {@code RarocSourceClient} for the reasoning.</p>
 *
 * <p>Governance mirrors the sibling report surfaces ({@code /api/reports},
 * {@code /api/rating-transitions}): a NAMED actor is required — the run is stamped into the
 * append-only audit trail, so there is no default principal to fabricate — and that actor must hold
 * a role permitted to run a report. The role check is skipped when no {@link ActorDirectory} bean is
 * present, matching {@code ReportsController} and {@code RatingTransitionController}.</p>
 */
@RestController
@RequestMapping("/api/raroc-rollup")
public class RarocRollupController {

    private final RarocRollupService rollups;
    /** Optional — when absent we skip the role check (matches the sibling report controllers). */
    private final ActorDirectory roles;

    public RarocRollupController(RarocRollupService rollups,
                                 @Autowired(required = false) ActorDirectory roles) {
        this.rollups = rollups;
        this.roles = roles;
    }

    /**
     * The roll-up, optionally scoped. All three filters are optional exact matches
     * (case-insensitive) and narrow cumulatively; omitting them all rolls up the whole booked book.
     *
     * @param groupRef        borrower-group key as snapshotted on the booked exposure row
     *                        ({@code GRP-<id>}, or the obligor's own reference when untagged)
     * @param counterpartyRef obligor (CIF) reference
     * @param reference       one deal (application) reference
     * @param output          {@code DETAILED} (default) for the node tree, {@code SUMMARY} for the
     *                        per-level totals only
     */
    @GetMapping
    public RarocRollup rollup(@RequestParam(required = false) String groupRef,
                              @RequestParam(required = false) String counterpartyRef,
                              @RequestParam(required = false) String reference,
                              @RequestParam(required = false) String output,
                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to run the RAROC roll-up");
        }
        if (roles != null) roles.require(actor, ProtectedAction.REPORT_RUN);
        return rollups.rollup(groupRef, counterpartyRef, reference, output, actor);
    }
}
