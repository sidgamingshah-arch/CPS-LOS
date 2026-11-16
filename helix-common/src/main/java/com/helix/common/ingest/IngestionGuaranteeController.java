package com.helix.common.ingest;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Read-only attestation of the INBOUND idempotency guarantee for THIS service — automatically
 * present in every service that includes helix-common (same pattern as {@code AuditController} /
 * {@code SchemaHealthController}).
 *
 * <p>The canonical connector contract tells every source system that a replay of the same
 * {@code (source, idempotencyKey)} is safe. That promise used to rest on a JPA
 * {@code @UniqueConstraint} Flyway had never created, i.e. on application code alone. This endpoint
 * answers the only question that distinguishes the two: does the physical database refuse the
 * second row? It reports the index it actually found, with its columns, read from the database's
 * own catalogue — see {@link IngestionGuaranteeCheck}.
 *
 * <p>No {@code X-Actor}, no audit event, no state change. Always 200: an unenforced guarantee is
 * reported in the payload, not as an HTTP error, so a monitor can tell "service unreachable" from
 * "service up, guarantee missing".
 */
@RestController
@RequestMapping("/api/ingest")
public class IngestionGuaranteeController {

    private final IngestionGuaranteeCheck check;

    public IngestionGuaranteeController(IngestionGuaranteeCheck check) {
        this.check = check;
    }

    /** The memoised probe outcome; repeated reads are byte-identical (same {@code checkedAt}). */
    @GetMapping("/guarantee")
    public IngestionGuarantee guarantee() {
        return check.current();
    }
}
