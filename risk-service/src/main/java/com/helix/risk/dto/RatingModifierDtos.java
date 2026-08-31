package com.helix.risk.dto;

import com.helix.risk.entity.RatingModifier;
import jakarta.validation.constraints.NotBlank;

import java.util.List;
import java.util.Map;

/** Request / view records for the deterministic, human-confirmed rating-modifier path. */
public final class RatingModifierDtos {

    private RatingModifierDtos() {
    }

    /**
     * Propose a modifier. The caller supplies only the KIND, the parent it anchors on (for
     * PARENT_SUPPORT) and — for CREDIT_POLICY — which catalogued reason applies. Every notch figure
     * comes from the RATING_MODIFIER_POLICY master and the deal's own data; a caller can never dial
     * in a movement of their own choosing.
     */
    public record ProposeRequest(@NotBlank String kind,
                                 String reasonCode,
                                 String parentApplicationReference,
                                 String note) {
    }

    /** Confirm / reject a proposed modifier. */
    public record DecisionRequest(String note) {
    }

    /** The authoritative rating snapshot a modifier attaches to (read verbatim, never recomputed). */
    public record RatingSnapshot(Long ratingId, String segment, double modelScore, String modelGrade,
                                 String finalGrade, double pd, double lgd, double ead,
                                 boolean overridden, int overrideNotches, boolean confirmed,
                                 Integer modifierNotches) {
    }

    /** Which policy record (and version) is in force for this deal — the provenance the screen shows. */
    public record PolicyView(String masterType, String recordKey, String jurisdiction, int version,
                             Map<String, Object> payload) {
    }

    /** One deal's modifier board: the grade of record, the policy in force, and every modifier row. */
    public record ModifierBoard(String applicationReference, String jurisdiction, String segment,
                                RatingSnapshot rating, PolicyView policy,
                                List<RatingModifier> modifiers) {
    }
}
