package com.helix.risk.api;

import com.helix.risk.dto.RatingReportDtos.RatingBookRow;
import com.helix.risk.dto.RatingReportDtos.RatingTrail;
import com.helix.risk.service.RatingTrailService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Read-only rating history endpoints. Both are pure reads — no write, no audit event of their own,
 * and no rating is mutated (the trail is the evidence that the authoritative grade path is
 * append-only in the audit trail even where the rating ROW is updated in place).
 */
@RestController
@RequestMapping("/api/risk")
public class RatingTrailController {

    private final RatingTrailService trails;

    public RatingTrailController(RatingTrailService trails) {
        this.trails = trails;
    }

    /**
     * Time-ordered rating trail for one application: every scoring run merged with the append-only
     * grade movements (proposed / overridden / confirmed) and their named actors.
     */
    @GetMapping("/{reference}/rating/trail")
    public RatingTrail trail(@PathVariable String reference) {
        return trails.trail(reference);
    }

    /**
     * Book-wide LATEST rating per deal — the source of the portfolio reporting engine's
     * {@code RATING_BOOK} dataset (model-grade vs final-grade override analysis). Deliberately one
     * row per application so a distribution counts each deal once; per-deal history lives on
     * {@link #trail(String)}.
     *
     * <p>Un-gated on purpose, like the other book-wide risk reads ({@code /override-stats},
     * {@code /pricing/below-hurdle}): this is the SERVICE-TO-SERVICE feed portfolio-service reads
     * to materialise the dataset, and that read carries no {@code X-Actor}. The user-facing surface
     * over this data is {@code /portfolio/api/reports/**}, which IS gated
     * ({@code ProtectedAction.REPORT_RUN} to run, {@code REPORT_DEFINE} to author).</p>
     */
    @GetMapping("/ratings/book")
    public List<RatingBookRow> book() {
        return trails.book();
    }
}
