package com.helix.common.schema;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Read-only startup-schema health for THIS service — automatically present in every service that
 * includes helix-common (same pattern as {@code AuditController} / {@code LlmUsageController}).
 *
 * <p>Exists so a rejected {@code ddl-auto=update} migration cannot masquerade as a healthy boot:
 * {@code /actuator/health} says the process is up, this says the process can actually read every
 * table it maps. See {@link SchemaSelfCheck} for the failure mode and the probe design.</p>
 *
 * <p>No {@code X-Actor}, no audit event, no state change: the probes are read-only bounded
 * {@code LIMIT 1} selects run once at startup, and this endpoint replays the memoised result, so
 * repeated calls are stable (identical {@code checkedAt}).</p>
 */
@RestController
@RequestMapping("/api/schema")
public class SchemaHealthController {

    private final SchemaSelfCheck selfCheck;

    public SchemaHealthController(SchemaSelfCheck selfCheck) {
        this.selfCheck = selfCheck;
    }

    /**
     * The startup self-check outcome: {@code ok}, {@code status}, the probed-entity counts and the
     * per-entity failures. Always 200 — an unhealthy schema is reported in the payload, not as an
     * HTTP error, so a monitor can distinguish "service unreachable" from "service up, schema
     * broken".
     */
    @GetMapping("/health")
    public SchemaHealth health() {
        return selfCheck.current();
    }
}
