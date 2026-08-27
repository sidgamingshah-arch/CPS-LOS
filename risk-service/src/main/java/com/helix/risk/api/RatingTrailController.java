package com.helix.risk.api;

import com.helix.common.web.ApiException;
import com.helix.risk.dto.RatingReportDtos.ObligorRatingTrail;
import com.helix.risk.dto.RatingReportDtos.RatingBookRow;
import com.helix.risk.dto.RatingReportDtos.RatingHistoryRow;
import com.helix.risk.dto.RatingReportDtos.RatingTrail;
import com.helix.risk.service.RatingTrailService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.DateTimeException;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZoneOffset;
import java.util.List;

/**
 * Read-only rating history endpoints. Every one is a pure read — no write, no audit event of its
 * own, and no rating or history row is mutated (the append-only {@code rating_history} table is the
 * evidence that the authoritative grade path keeps every movement, not just the latest state).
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
     * grade transitions (proposed / overridden / confirmed) and their named actors. Backed by the
     * {@code rating_history} table; falls back to the audit events only for deals whose movements
     * predate it (the response's {@code basis} says which).
     */
    @GetMapping("/{reference}/rating/trail")
    public RatingTrail trail(@PathVariable String reference) {
        return trails.trail(reference);
    }

    /**
     * OBLIGOR-level rating trail: every recorded grade movement across every application of one
     * counterparty, in one time-ordered sequence. Keyed on the {@code counterpartyRef} stamped on the
     * rating at scoring time, so it needs no fan-out through origination-service.
     */
    @GetMapping("/counterparties/{counterpartyRef}/rating/trail")
    public ObligorRatingTrail obligorTrail(@PathVariable String counterpartyRef) {
        return trails.obligorTrail(counterpartyRef);
    }

    /**
     * Book-wide append-only rating history, oldest first — the deterministic SERVICE-TO-SERVICE feed
     * portfolio-service reads to build a genuine period-over-period transition matrix.
     *
     * <p>Un-gated on purpose, exactly like the sibling {@link #book()} feed and the other book-wide
     * risk reads ({@code /override-stats}, {@code /pricing/below-hurdle}): the cross-service read
     * carries no {@code X-Actor}. The user-facing surface over this data is
     * {@code /portfolio/api/rating-transitions/**}, which IS gated ({@code ProtectedAction.REPORT_RUN}).</p>
     *
     * <p>{@code from}/{@code to} accept an ISO-8601 instant or a plain {@code yyyy-MM-dd} date (which
     * is taken as the start of that UTC day for {@code from} and the END of it for {@code to}, so a
     * date window is inclusive of both days). A period matrix must pass ONLY {@code to}: it needs the
     * rows before the window to establish each deal's opening grade.</p>
     */
    @GetMapping("/ratings/history")
    public List<RatingHistoryRow> history(@RequestParam(required = false) String application,
                                          @RequestParam(required = false) String counterparty,
                                          @RequestParam(required = false) String from,
                                          @RequestParam(required = false) String to) {
        return trails.historyFeed(application, counterparty,
                parseBound(from, "from", false), parseBound(to, "to", true));
    }

    /**
     * Book-wide LATEST rating per deal — the source of the portfolio reporting engine's
     * {@code RATING_BOOK} dataset (model-grade vs final-grade override analysis). Deliberately one
     * row per application so a distribution counts each deal once; per-deal history lives on
     * {@link #trail(String)} and the full movement feed on {@link #history}.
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

    /**
     * ISO-8601 instant, or a {@code yyyy-MM-dd} date widened to the start ({@code endOfDay=false}) or
     * the very end ({@code endOfDay=true}) of that UTC day. A malformed value is a 400 — never a
     * silently ignored filter, which would report a different population than the caller asked for.
     */
    private static Instant parseBound(String raw, String field, boolean endOfDay) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        String v = raw.trim();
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
                    field + " must be an ISO-8601 instant or a yyyy-MM-dd date, got: " + raw);
        }
    }
}
