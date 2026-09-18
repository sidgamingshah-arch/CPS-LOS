package com.helix.risk.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.CompanyRatingDtos.CompanyRatingReport;
import com.helix.risk.service.CompanyRatingService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * The COMPANY RATING report — the per-obligor rating document.
 *
 * <p>Read-only: it assembles already-persisted authoritative figures and mutates nothing. Gated
 * exactly like the sibling report surfaces ({@code portfolio-service}'s {@code /api/reports/**} and
 * {@code /api/rating-transitions}): a NAMED actor is mandatory (the run is stamped into the audit
 * trail, so an anonymous run would be an unattributable read of a credit document) and that actor
 * must hold {@link ProtectedAction#REPORT_RUN}.</p>
 *
 * <p>Contrast with the book-wide {@code /ratings/book} feed on {@code RatingTrailController}, which
 * is deliberately un-gated because it is a service-to-service read carrying no {@code X-Actor}.
 * This endpoint is a USER-facing document, so it is gated.</p>
 */
@RestController
@RequestMapping("/api/risk")
public class CompanyRatingController {

    private final CompanyRatingService reports;

    /** Optional — when absent the role check is skipped, matching ReportsController's pattern. */
    private final ActorDirectory roles;

    public CompanyRatingController(CompanyRatingService reports,
                                   @Autowired(required = false) ActorDirectory roles) {
        this.reports = reports;
        this.roles = roles;
    }

    /**
     * Assemble the company rating document for one application.
     *
     * @return 200 with the document; 403 with no/blank {@code X-Actor} or an actor lacking
     *         {@code report-run}; 404 when the deal has never been rated
     */
    @GetMapping("/{reference}/company-rating")
    public CompanyRatingReport companyRating(
            @PathVariable String reference,
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to run the company rating report");
        }
        if (roles != null) {
            roles.require(actor, ProtectedAction.REPORT_RUN);
        }
        return reports.report(reference, actor);
    }
}
