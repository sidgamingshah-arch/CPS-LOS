package com.helix.decision.api;

import com.helix.decision.service.AiTelemetryService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Theme C4 — the AI telemetry dashboard's read (screen: LLM Usage / AI telemetry). One period across every
 * service's usage ledger, priced against {@code LLM_PRICE}, joined to the human gates and to AI CAM's untraceable
 * figures. Read-only; writes nothing, calls no model.
 */
@RestController
@RequestMapping("/api/ai/telemetry")
public class AiTelemetryController {

    private final AiTelemetryService telemetry;

    public AiTelemetryController(AiTelemetryService telemetry) {
        this.telemetry = telemetry;
    }

    /** {@code from} / {@code to}: ISO instants (default the last 30 days); {@code bucket}: HOUR | DAY | WEEK. */
    @GetMapping
    public Map<String, Object> telemetry(@RequestParam(required = false) String from,
                                         @RequestParam(required = false) String to,
                                         @RequestParam(required = false) String bucket) {
        return telemetry.telemetry(from, to, bucket);
    }
}
