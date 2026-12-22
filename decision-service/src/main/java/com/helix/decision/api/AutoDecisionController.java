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

    public AutoDecisionController(AutoDecisionService auto) {
        this.auto = auto;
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
