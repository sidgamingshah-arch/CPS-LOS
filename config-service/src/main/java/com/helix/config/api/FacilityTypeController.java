package com.helix.config.api;

import com.helix.config.service.FacilityTypeRegistry;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Read-only view of the ONE canonical facility-type vocabulary — the answer to "is this a facility
 * type, and if so which one?" for every consumer that keys config off a facility type.
 *
 * <p>Authoring stays on the generic master engine ({@code /api/masters/FACILITY_TYPE_REGISTRY},
 * with maker-checker), exactly like every other master; this controller only resolves and reports.
 * Nothing here writes, and no read stamps an audit event.</p>
 *
 * @see FacilityTypeRegistry for the vocabulary, the alias reasoning and the
 *      {@code LITERAL_THEN_CANONICAL} resolution rule
 */
@RestController
@RequestMapping("/api/facility-types")
public class FacilityTypeController {

    private final FacilityTypeRegistry registry;

    public FacilityTypeController(FacilityTypeRegistry registry) {
        this.registry = registry;
    }

    /** The whole vocabulary joined to FACILITY_MASTER / CP_MASTER / CODE_VALUE, plus reconciliation. */
    @GetMapping
    public FacilityTypeRegistry.Registry all() {
        return registry.registry();
    }

    /** Masters-vs-vocabulary reconciliation on its own — {@code ok:false} names every issue. */
    @GetMapping("/reconciliation")
    public FacilityTypeRegistry.Reconciliation reconciliation() {
        return registry.registry().reconciliation();
    }

    /**
     * Resolves ONE value found in a facilityType position: CANONICAL, ALIAS (with its canonical
     * code), NOT_A_FACILITY_TYPE (a CAM format), or UNKNOWN. Never 404s — an unrecognised value
     * still has an answer.
     */
    @GetMapping("/resolve/{value}")
    public FacilityTypeRegistry.Resolution resolve(@PathVariable String value) {
        return registry.resolve(value);
    }
}
