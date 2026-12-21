package com.helix.workflow.dto;

import java.util.List;
import java.util.Map;

/**
 * Resolved view of a WORKFLOW_DEFINITION pack — code+version pinned per instance. {@code excludedStages} (Theme K) are
 * the pack's stages whose {@code when} predicate did not hold for the deal, with the reason; empty otherwise.
 */
public record WorkflowDefinitionDto(String code, int version, String segment,
                                     List<Map<String, Object>> stages, List<Map<String, Object>> excludedStages) {

    public WorkflowDefinitionDto(String code, int version, String segment, List<Map<String, Object>> stages) {
        this(code, version, segment, stages, List.of());
    }
}
