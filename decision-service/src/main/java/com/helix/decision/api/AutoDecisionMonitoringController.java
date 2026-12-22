package com.helix.decision.api;

import com.helix.decision.entity.AutoDecisionQaReview;
import com.helix.decision.service.AutoDecisionControlService;
import com.helix.decision.service.AutoDecisionMonitoringService;
import com.helix.decision.service.AutoDecisionQaService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * BDB H.5 — automated-decision monitoring, QA sampling and the kill switch. Reads are deterministic and write nothing;
 * every write is a named person's act (X-Actor required, 400; a non-HUMAN principal 403).
 */
@RestController
@RequestMapping("/api/auto-decision")
public class AutoDecisionMonitoringController {

    private final AutoDecisionMonitoringService monitoring;
    private final AutoDecisionQaService qa;
    private final AutoDecisionControlService control;

    public AutoDecisionMonitoringController(AutoDecisionMonitoringService monitoring, AutoDecisionQaService qa,
                                            AutoDecisionControlService control) {
        this.monitoring = monitoring;
        this.qa = qa;
        this.control = control;
    }

    // ---- monitoring ----

    @GetMapping("/monitoring")
    public Map<String, Object> monitoring(@RequestParam(required = false) String from,
                                          @RequestParam(required = false) String to,
                                          @RequestParam(required = false) String scheme) {
        return monitoring.monitoring(from, to, scheme);
    }

    // ---- QA ----

    @GetMapping("/qa")
    public List<AutoDecisionQaReview> qaQueue(@RequestParam(required = false) String status,
                                              @RequestParam(required = false) String reference) {
        return reference != null && !reference.isBlank() ? qa.forDeal(reference.trim()) : qa.queue(status);
    }

    @PostMapping("/qa/{id}/confirm")
    public AutoDecisionQaReview confirm(@PathVariable Long id, @RequestBody(required = false) Map<String, Object> body,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return qa.review(id, actor, "CONFIRM", reason(body));
    }

    @PostMapping("/qa/{id}/flag")
    public AutoDecisionQaReview flag(@PathVariable Long id, @RequestBody(required = false) Map<String, Object> body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return qa.review(id, actor, "FLAG", reason(body));
    }

    // ---- the kill switch ----

    @GetMapping("/control")
    public Map<String, Object> controlState() {
        return control.state();
    }

    @PostMapping("/control/suspend")
    public Map<String, Object> suspend(@RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        Map<String, Object> b = body == null ? Map.of() : body;
        return control.suspend(actor, str(b.get("scope")), str(b.get("packCode")), str(b.get("schemeCode")), str(b.get("reason")));
    }

    @PostMapping("/control/resume-requests")
    public Map<String, Object> requestResume(@RequestBody(required = false) Map<String, Object> body,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        Map<String, Object> b = body == null ? Map.of() : body;
        return control.requestResume(actor, str(b.get("recordKey")), str(b.get("reason")));
    }

    @PostMapping("/control/resume-requests/{id}/approve")
    public Map<String, Object> approveResume(@PathVariable Long id, @RequestBody(required = false) Map<String, Object> body,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        return control.decideResume(actor, id, true, reason(body));
    }

    @PostMapping("/control/resume-requests/{id}/reject")
    public Map<String, Object> rejectResume(@PathVariable Long id, @RequestBody(required = false) Map<String, Object> body,
                                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return control.decideResume(actor, id, false, reason(body));
    }

    private static String reason(Map<String, Object> body) {
        if (body == null) return null;
        Object r = body.get("reason") != null ? body.get("reason") : body.get("comment");
        return r == null ? null : String.valueOf(r);
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    static Map<String, Object> of(String k, Object v) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put(k, v);
        return m;
    }
}
