package com.helix.workflow.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.report.ReportSourceGate;
import com.helix.workflow.entity.WorkItem;
import com.helix.workflow.repo.WorkItemRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.domain.Sort;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme M: the book-wide, READ-ONLY WorkItem rows (with the derived {@code slaState}) portfolio-service's report
 * builder builds its TASKS_SLA and USERS_SLA datasets from. A verbatim projection; nothing is written, no task moves.
 * Gated by {@link ReportSourceGate} (REPORT_DATASET_BANKWIDE).
 */
@RestController
@RequestMapping("/api/report-sources")
public class ReportSourceController {

    private final WorkItemRepository items;
    private final ActorDirectory directory;

    public ReportSourceController(WorkItemRepository items, @Autowired(required = false) ActorDirectory directory) {
        this.items = items;
        this.directory = directory;
    }

    @GetMapping("/tasks")
    @Transactional(readOnly = true)
    public List<Map<String, Object>> tasks(@RequestHeader(value = "X-Actor", required = false) String actor) {
        ReportSourceGate.require(directory, actor);
        List<Map<String, Object>> out = new ArrayList<>();
        for (WorkItem w : items.findAll(Sort.by("id"))) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("taskRef", w.getTaskRef());
            m.put("subjectType", w.getSubjectType());
            m.put("subjectRef", w.getSubjectRef());
            m.put("taskType", w.getTaskType());
            m.put("queueKey", w.getQueueKey());
            m.put("assignee", w.getAssignee());
            m.put("status", w.getStatus());
            m.put("priority", w.getPriority());
            m.put("slaHours", w.getSlaHours());
            m.put("dueAt", w.getDueAt() == null ? null : w.getDueAt().toString());
            m.put("slaBreached", w.isSlaBreached());
            m.put("slaState", w.getSlaState());
            m.put("createdAt", w.getCreatedAt() == null ? null : w.getCreatedAt().toString());
            m.put("updatedAt", w.getUpdatedAt() == null ? null : w.getUpdatedAt().toString());
            out.add(m);
        }
        return out;
    }
}
