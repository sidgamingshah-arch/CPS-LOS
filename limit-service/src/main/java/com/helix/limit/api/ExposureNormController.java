package com.helix.limit.api;

import com.helix.limit.dto.NormDtos.NormEvaluateRequest;
import com.helix.limit.service.ExposureNormService;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Exposure-norm evaluation (B4): sector, unsecured, geography and large-exposure (single-name, connected group)
 * checks of a proposed deal against the jurisdiction's governed EXPOSURE_LIMITS pack and limit-service's book.
 * READ-ONLY and deterministic — a POST only because the deal is the request body; it writes nothing and needs no
 * X-Actor. decision-service calls it at routing time ({@code DecisionService.initiate}, facility amendments) and
 * lifts the DoA authority on a breach.
 */
@RestController
@RequestMapping("/api/limits/norms")
public class ExposureNormController {

    private final ExposureNormService norms;

    public ExposureNormController(ExposureNormService norms) {
        this.norms = norms;
    }

    /**
     * 200 with every norm's limit, exposure after the deal, headroom and breach; 400 for a malformed deal; 409 when
     * the jurisdiction has no governed EXPOSURE_LIMITS pack, the pack is incomplete / malformed, or a currency
     * cannot be quoted; 502 when config-service or counterparty-service cannot be read.
     */
    @PostMapping("/evaluate")
    public Map<String, Object> evaluate(@RequestBody NormEvaluateRequest req) {
        return norms.evaluate(req);
    }
}
