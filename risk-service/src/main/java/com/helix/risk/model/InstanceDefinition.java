package com.helix.risk.model;

import com.helix.risk.client.ModelDefinitionClient;
import com.helix.risk.client.ModelDefinitionClient.ResolvedModel;
import com.helix.risk.entity.ModelInstance;
import org.springframework.stereotype.Component;

/**
 * Resolves + parses the currently-ACTIVE {@code MODEL_DEFINITION} for a
 * {@link ModelInstance}'s pinned selector (jurisdiction / sector / segment).
 *
 * <p>The definition is resolved LIVE on every operation, which is what makes the guided
 * questionnaire genuinely master-driven: re-authoring the definition (a maker-checker
 * master edit that mints a new version) changes the questions asked on the very next
 * read, with no code change and no re-resolve of the instance. Captured answers survive
 * — only an explicit re-resolve clears them.</p>
 */
@Component
public class InstanceDefinition {

    private final ModelDefinitionClient definitions;

    public InstanceDefinition(ModelDefinitionClient definitions) {
        this.definitions = definitions;
    }

    public record Resolved(String recordKey, int version, ModelDefs.Def def) {
    }

    public Resolved of(ModelInstance wf) {
        ResolvedModel rm = definitions.resolve(wf.getJurisdiction(), wf.getSector(), wf.getSegment());
        return new Resolved(rm.recordKey(), rm.version(), ModelDefs.parse(rm.payload()));
    }
}
