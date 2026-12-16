package com.helix.decision.api;

import com.helix.decision.dto.CaseViewDtos.CaseView;
import com.helix.decision.service.CaseViewService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * The case view: ONE read of what the case-led navigator needs about a deal (docs/CASE-NAV-PLAN.md §5.2,
 * §13) — deal, proposed total, spread, rating + pins, pricing of record, decision (latest + approving
 * decision of record), CAD, limit release posture, drawdowns, covenants, MER and open work items; and the
 * rest of §5.2's reads: documents, spread analysis (SIMULATED lines), proposal versions, commentary,
 * pricing exceptions, covenant schedules, collections and rating reviews.
 *
 * <p>Through the gateway: {@code GET /decision/api/case/{ref}}. A pure aggregation of existing reads, each
 * section naming its sources and stating a failed read as NOT_STATED with the reason (never a 5xx for one
 * missing section, never a 0 / false in its place). Read-only: no X-Actor, no write, no audit event.</p>
 */
@RestController
@RequestMapping("/api/case")
public class CaseViewController {

    private final CaseViewService cases;

    public CaseViewController(CaseViewService cases) {
        this.cases = cases;
    }

    @GetMapping("/{reference}")
    public CaseView view(@PathVariable String reference) {
        return cases.view(reference);
    }
}
