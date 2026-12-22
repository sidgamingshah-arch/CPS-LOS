package com.helix.decision.api;

import com.helix.decision.service.AutoDecisionService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * BDB H.3 — the automated decision path's READS. There is deliberately no write here: an automated decision
 * happens only inside routing ({@code POST /api/decisions/{ref}/route}), under a dual-signed policy, and the
 * human decide endpoint is untouched. Replay re-evaluates a stored evaluation under its pinned pack version
 * and writes nothing.
 */
@RestController
@RequestMapping("/api")
public class AutoDecisionController {

    private final AutoDecisionService auto;
    private final com.helix.decision.service.AutoDecisionPreviewService preview;

    public AutoDecisionController(AutoDecisionService auto, com.helix.decision.service.AutoDecisionPreviewService preview) {
        this.auto = auto;
        this.preview = preview;
    }

    /**
     * BDB H.6: the impact preview of a candidate AUTO_DECISION_POLICY version over the decision memory's past cases
     * (bank-wide). READ-ONLY. The model-risk signer records it ({@code POST /config/api/rulepacks/{id}/preview-ack})
     * before any version that decides anything can activate. The run is bounded by a time budget; a run it cut short
     * answers {@code truncated: true} with {@code casesEvaluated} / {@code casesNotEvaluated}, and config-service
     * refuses to record that one. The gateway serves this path on its long decision-service route.
     */
    @org.springframework.web.bind.annotation.GetMapping("/auto-decision/preview")
    public Map<String, Object> preview(@org.springframework.web.bind.annotation.RequestParam String packCode,
                                       @org.springframework.web.bind.annotation.RequestParam Integer version,
                                       @org.springframework.web.bind.annotation.RequestHeader(value = "X-Actor",
                                               required = false) String actor) {
        return preview.preview(packCode, version, actor);
    }

    @GetMapping("/decisions/{reference}/auto-decisions")
    public Map<String, Object> forDeal(@PathVariable String reference) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("evaluations", auto.history(reference));
        out.put("shadows", auto.shadows(reference));
        out.put("provenance", "DETERMINISTIC");
        return out;
    }

    @GetMapping("/auto-decisions/{id}/replay")
    public Map<String, Object> replay(@PathVariable Long id) {
        return auto.replay(id);
    }
}
