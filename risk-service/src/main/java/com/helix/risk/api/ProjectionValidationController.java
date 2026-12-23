package com.helix.risk.api;

import com.helix.risk.dto.ProjectionValidationDtos.ProjectionValidationView;
import com.helix.risk.service.ProjectionValidationService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Projection validation (week U1, lane c): a renewed deal's PRIOR confirmed projection against this deal's spread of
 * record, line by line, under the governed {@code PROJECTION_VALIDATION_POLICY}. Read-only and deterministic: it
 * writes nothing, stamps no audit event and calls no model.
 */
@RestController
@RequestMapping("/api/risk")
public class ProjectionValidationController {

    private final ProjectionValidationService validation;

    public ProjectionValidationController(ProjectionValidationService validation) {
        this.validation = validation;
    }

    @GetMapping("/{reference}/projection-validation")
    public ProjectionValidationView validate(@PathVariable String reference) {
        return validation.validate(reference);
    }
}
