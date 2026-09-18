package com.helix.config.api;

import com.helix.config.service.ModelDefinitionValidator;
import com.helix.config.service.ModelRepositoryService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The MODEL REPOSITORY read surface + the Model Builder's pre-submit gates. Read-only and
 * derived — authoring stays on the governed master engine
 * ({@code POST /api/masters/MODEL_DEFINITION} → a DIFFERENT checker approves), and resolution
 * stays in {@code ModelResolveService}; nothing here duplicates either.
 *
 * <ul>
 *   <li>{@code GET  /api/models/repository} — every authored definition with its selector,
 *       version, maker-checker state and, derived, WHERE it actually resolves (including
 *       "authored but shadowed", which the generic master list cannot show).</li>
 *   <li>{@code POST /api/models/validate} — dry-run the {@code MODEL_DEFINITION} payload gate,
 *       returning the findings instead of a 400, so the builder shows a maker exactly what
 *       would be refused BEFORE they submit. Writes nothing.</li>
 *   <li>{@code GET  /api/models/selector-preview} — what the resolver does with a selector
 *       today and what a new record on it would do: win, supersede on version alone, be
 *       shadowed, TIE, or — when the incumbent is the record being EDITED — republish itself
 *       with its coverage preserved or narrowed. The tie case is the resolver's own WARN,
 *       surfaced to the author rather than buried in a service log.</li>
 *   <li>{@code GET  /api/models/scales} — the governed ladders the builder's pickers need
 *       (the master GRADE_SCALE and every ACTIVE external rating agency's published scale),
 *       so a scale mapping is authored against the masters, not typed free-hand.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/models")
public class ModelRepositoryController {

    private final ModelRepositoryService repository;
    private final ModelDefinitionValidator validator;

    public ModelRepositoryController(ModelRepositoryService repository,
                                     ModelDefinitionValidator validator) {
        this.repository = repository;
        this.validator = validator;
    }

    @GetMapping("/repository")
    public List<ModelRepositoryService.ModelRow> repository() {
        return repository.repository();
    }

    /**
     * Dry-run the authoring gate. Body: {@code {recordKey?, payload}} (the same shape the
     * master submit takes), so the builder can post exactly what it is about to submit.
     */
    @PostMapping("/validate")
    public ModelDefinitionValidator.Report validate(@RequestBody Map<String, Object> body) {
        @SuppressWarnings("unchecked")
        Map<String, Object> payload = body.get("payload") instanceof Map<?, ?> p
                ? (Map<String, Object>) p : Map.of();
        Object key = body.get("recordKey");
        return validator.inspect(key == null ? null : String.valueOf(key), payload);
    }

    @GetMapping("/selector-preview")
    public ModelRepositoryService.SelectorPreview selectorPreview(
            @RequestParam(required = false) String jurisdiction,
            @RequestParam(required = false) String sector,
            @RequestParam(required = false) String segment,
            @RequestParam(required = false) String recordKey,
            @RequestParam(required = false) String recordJurisdiction) {
        return repository.selectorPreview(jurisdiction, sector, segment, recordKey, recordJurisdiction);
    }

    /**
     * The governed scale ladders a model's scale block must be authored against — the master
     * rating scale from {@code CODE_VALUE / GRADE_SCALE} and each ACTIVE
     * {@code EXTERNAL_RATING_AGENCY} record's own published scale.
     */
    @GetMapping("/scales")
    public Map<String, Object> scales() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("masterScale", repository.masterScale());
        List<Map<String, Object>> agencies = new ArrayList<>();
        repository.agencies().forEach((key, agency) -> {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("key", key);
            row.put("name", agency.name());
            row.put("scale", agency.scale());
            agencies.add(row);
        });
        out.put("agencies", agencies);
        return out;
    }
}
