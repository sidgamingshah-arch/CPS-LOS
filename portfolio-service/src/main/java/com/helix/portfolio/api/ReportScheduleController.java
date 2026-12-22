package com.helix.portfolio.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.portfolio.entity.ReportScheduleRun;
import com.helix.portfolio.repo.ReportScheduleRunRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Theme M: the scheduled-send log (read-only). A schedule is configured as a {@code REPORT_SCHEDULE} master and sent
 * by {@code ReportScheduleSweep}; this lists what was sent, per schedule and period.
 */
@RestController
@RequestMapping("/api/reports/schedule-runs")
public class ReportScheduleController {

    private final ReportScheduleRunRepository runs;
    private final ActorDirectory roles;

    public ReportScheduleController(ReportScheduleRunRepository runs, @Autowired(required = false) ActorDirectory roles) {
        this.runs = runs;
        this.roles = roles;
    }

    @GetMapping
    public List<ReportScheduleRun> list(@RequestParam(value = "schedule", required = false) String schedule,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        if (roles != null) roles.require(actor, ProtectedAction.REPORT_RUN);
        return schedule == null || schedule.isBlank() ? runs.findAllByOrderByIdDesc()
                : runs.findByScheduleKeyOrderByIdDesc(schedule.strip());
    }
}
