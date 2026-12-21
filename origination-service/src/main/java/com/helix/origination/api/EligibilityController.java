package com.helix.origination.api;

import com.helix.origination.entity.EligibilityAssessment;
import com.helix.origination.service.EligibilityService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * BDB H.1 — the eligibility rule engine. Evaluate (append-only, deterministic), read (history + the
 * current verdict), the routing verdict (read-only, nothing written) and a person's override of SOFT
 * exceptions. No X-Actor default: a missing actor is 400.
 */
@RestController
@RequestMapping("/api/applications")
public class EligibilityController {

    private final EligibilityService eligibility;

    public EligibilityController(EligibilityService eligibility) {
        this.eligibility = eligibility;
    }

    public record OverrideRequest(String reason) {
    }

    @PostMapping("/{reference}/eligibility/evaluate")
    public EligibilityAssessment evaluate(@PathVariable String reference,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return eligibility.evaluate(reference, actor);
    }

    @GetMapping("/{reference}/eligibility")
    public Map<String, Object> read(@PathVariable String reference) {
        return eligibility.read(reference);
    }

    @GetMapping("/{reference}/eligibility/verdict")
    public EligibilityService.Verdict verdict(@PathVariable String reference) {
        return eligibility.verdict(reference);
    }

    @PostMapping("/{reference}/eligibility/{id}/override")
    public EligibilityAssessment override(@PathVariable String reference, @PathVariable Long id,
                                          @RequestBody(required = false) OverrideRequest body,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return eligibility.override(reference, id, actor, body == null ? null : body.reason());
    }
}
