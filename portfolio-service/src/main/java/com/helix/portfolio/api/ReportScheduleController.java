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

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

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
    public List<Map<String, Object>> list(@RequestParam(value = "schedule", required = false) String schedule,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        if (roles == null) throw ApiException.forbiddenAutonomy("Schedule runs are refused: no role directory");
        roles.require(actor, ProtectedAction.REPORT_RUN);
        // The run's row count is of the BANK-WIDE run the sweep made; only a bank-wide reader is shown it (an own-book
        // reader would otherwise learn the size of a book outside their scope). A LOGIN_POLICY step-up on the bank-wide
        // read (Theme R) applies to that figure too: without a recent re-authentication it is left out, not refused.
        java.util.Set<String> held = roles.rolesFor(actor);
        java.util.Set<String> wide = roles.allowedRolesFor(ProtectedAction.REPORT_DATASET_BANKWIDE);
        boolean bankwide = held != null && wide != null && held.stream().anyMatch(wide::contains)
                && roles.stepUpSatisfied(actor, ProtectedAction.REPORT_DATASET_BANKWIDE);
        List<ReportScheduleRun> rows = schedule == null || schedule.isBlank() ? runs.findAllByOrderByIdDesc()
                : runs.findByScheduleKeyOrderByIdDesc(schedule.strip());
        List<Map<String, Object>> out = new ArrayList<>();
        for (ReportScheduleRun r : rows) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", r.getId());
            m.put("scheduleKey", r.getScheduleKey());
            m.put("scheduleVersion", r.getScheduleVersion());
            m.put("reportKey", r.getReportKey());
            m.put("dataset", r.getDataset());
            m.put("cadence", r.getCadence());
            m.put("period", r.getPeriod());
            m.put("status", r.getStatus());
            if (bankwide) m.put("rowCount", r.getRowCount());
            m.put("recipientRoles", r.getRecipientRoles());
            m.put("noticeId", r.getNoticeId());
            m.put("ranBy", r.getRanBy());
            m.put("createdAt", r.getCreatedAt());
            out.add(m);
        }
        return out;
    }
}
