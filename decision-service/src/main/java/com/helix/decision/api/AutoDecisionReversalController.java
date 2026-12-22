package com.helix.decision.api;

import com.helix.decision.service.AutoDecisionReversalService;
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
 * BDB H.4 — a person's override / appeal of an AUTOMATED decline, and the release of the applicant's held notice. Each
 * is a human gate: X-Actor is required (400, no default), a non-person is 403, and every refusal comes before anything
 * is written. The override routes and decides through the ordinary route and decide (there is no second decide path).
 */
@RestController
@RequestMapping("/api")
public class AutoDecisionReversalController {

    private final AutoDecisionReversalService reversals;

    public AutoDecisionReversalController(AutoDecisionReversalService reversals) {
        this.reversals = reversals;
    }

    public record ReasonRequest(String reason) {
    }

    @PostMapping("/decisions/{reference}/auto/override")
    public Map<String, Object> override(@PathVariable String reference,
                                        @RequestBody(required = false) AutoDecisionReversalService.OverrideRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return reversals.override(reference, req == null
                ? new AutoDecisionReversalService.OverrideRequest(null, null, null, null, null) : req, actor);
    }

    @PostMapping("/decisions/{reference}/auto/appeal")
    public Map<String, Object> appeal(@PathVariable String reference, @RequestBody(required = false) ReasonRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return reversals.appeal(reference, req == null ? null : req.reason(), actor);
    }

    @PostMapping("/decisions/{reference}/auto/release-notice")
    public Map<String, Object> releaseNotice(@PathVariable String reference,
                                             @RequestBody(required = false) ReasonRequest req,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        return reversals.releaseNotice(reference, req == null ? null : req.reason(), actor);
    }

    @GetMapping("/decisions/{reference}/auto/reversals")
    public Map<String, Object> forDeal(@PathVariable String reference) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("reversals", reversals.forDeal(reference));
        out.put("noticeReleases", reversals.releasesFor(reference));
        return out;
    }

    /** What the gates would answer for {@code actor} now (read-only; the Deal Workspace shows the reason before a click). */
    @GetMapping("/decisions/{reference}/auto/gates")
    public Map<String, Object> gates(@PathVariable String reference, @RequestParam(required = false) String actor,
                                     @RequestHeader(value = "X-Actor", required = false) String header) {
        return reversals.readiness(reference, actor != null && !actor.isBlank() ? actor : header);
    }

    /** One reversal, as workflow-service re-fetches it for its AUTO_DECISION_REVERSED evidence. */
    @GetMapping("/auto-decision/reversals/{id}")
    public Map<String, Object> one(@PathVariable Long id) {
        return reversals.one(id);
    }

    @GetMapping("/auto-decision/reversals")
    public List<Map<String, Object>> list(@RequestParam String applicationReference) {
        return reversals.forDeal(applicationReference);
    }
}
