package com.helix.portfolio.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.portfolio.service.PortfolioDashboardService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Theme M: the portfolio dashboard read ({@code GET /portfolio/api/portfolio/dashboard}) — DPD buckets, related-party
 * exposure, average yield, top-N ECL and top defaulters, in one currency with its basis. Read-only and book-wide, so
 * it needs REPORT_DATASET_BANKWIDE (an RM reads their own book through the scoped datasets instead).
 */
@RestController
@RequestMapping("/api/portfolio/dashboard")
public class PortfolioDashboardController {

    private final PortfolioDashboardService dashboard;
    private final ActorDirectory roles;

    public PortfolioDashboardController(PortfolioDashboardService dashboard,
                                        @Autowired(required = false) ActorDirectory roles) {
        this.dashboard = dashboard;
        this.roles = roles;
    }

    @GetMapping
    public Map<String, Object> view(@RequestParam(value = "reportingCurrency", required = false) String reportingCurrency,
                                    @RequestParam(value = "topN", required = false) Integer topN,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required to read the dashboard");
        if (roles == null) throw ApiException.forbiddenAutonomy("The dashboard is refused: no role directory");
        roles.require(actor, ProtectedAction.REPORT_DATASET_BANKWIDE);
        return dashboard.dashboard(reportingCurrency, topN);
    }
}
