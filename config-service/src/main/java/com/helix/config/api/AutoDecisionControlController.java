package com.helix.config.api;

import com.helix.config.service.AutoDecisionControlStore;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * BDB H.5 — the AUTO_DECISION_CONTROL store. Reads are open (the routing reads the ACTIVE records through the ordinary
 * {@code GET /api/masters/AUTO_DECISION_CONTROL}); every write is SERVICE-only, from decision-service's kill switch
 * ({@code /api/auto-decision/control}), naming the person in {@code onBehalfOf}.
 */
@RestController
@RequestMapping("/api/auto-decision-control")
public class AutoDecisionControlController {

    private final AutoDecisionControlStore store;

    public AutoDecisionControlController(AutoDecisionControlStore store) {
        this.store = store;
    }

    @GetMapping
    public Map<String, Object> state() {
        return store.state();
    }

    @GetMapping("/history")
    public List<Map<String, Object>> history(@RequestParam String recordKey) {
        return store.history(recordKey);
    }

    @PostMapping("/suspend")
    public Map<String, Object> suspend(@RequestBody Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        store.requireWriter(actor);
        return store.suspend(str(body.get("scope")), str(body.get("packCode")), str(body.get("schemeCode")),
                str(body.get("reason")), str(body.get("onBehalfOf")));
    }

    @PostMapping("/resume-requests")
    public Map<String, Object> requestResume(@RequestBody Map<String, Object> body,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        store.requireWriter(actor);
        return store.requestResume(str(body.get("recordKey")), str(body.get("reason")), str(body.get("onBehalfOf")));
    }

    @PostMapping("/resume-requests/{id}/approve")
    public Map<String, Object> approve(@PathVariable Long id, @RequestBody Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        store.requireWriter(actor);
        return store.decideResume(id, true, str(body.get("comment")), str(body.get("onBehalfOf")));
    }

    @PostMapping("/resume-requests/{id}/reject")
    public Map<String, Object> reject(@PathVariable Long id, @RequestBody Map<String, Object> body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        store.requireWriter(actor);
        return store.decideResume(id, false, str(body.get("comment")), str(body.get("onBehalfOf")));
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }
}
