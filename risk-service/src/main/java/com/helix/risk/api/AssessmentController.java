package com.helix.risk.api;

import com.helix.risk.entity.FacilityAssessment;
import com.helix.risk.service.AssessmentService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Facility assessments (roadmap Theme B1–B3). Runs are deterministic engine acts ({@code audit.engine}); the
 * confirm is a named person's act ({@code audit.human}, maker ≠ checker). X-Actor carries no default on either.
 * Everything here is advisory to the credit decision: no rating, capital, pricing or routing figure reads it.
 */
@RestController
@RequestMapping("/api/assessments")
public class AssessmentController {

    private final AssessmentService assessments;

    public AssessmentController(AssessmentService assessments) {
        this.assessments = assessments;
    }

    /** Run the engine under the active ASSESSMENT_METHOD pack (or, with {@code rerunOf}, a version's pinned pack). */
    @PostMapping("/{reference}/run")
    public FacilityAssessment run(@PathVariable String reference,
                                  @RequestBody(required = false) AssessmentService.RunRequest req,
                                  @RequestHeader(value = "X-Actor", required = false) String actor) {
        return assessments.run(reference, req, actor);
    }

    /** Confirm a version as the assessment of record (the latest DRAFT; a person other than its runner). */
    @PostMapping("/{reference}/versions/{versionNo}/confirm")
    public FacilityAssessment confirm(@PathVariable String reference, @PathVariable int versionNo,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return assessments.confirm(reference, versionNo, actor);
    }

    /** The active pack's method per facility, why, the parameters each reads, and why a run would be refused now. */
    @GetMapping("/{reference}/preview")
    public java.util.Map<String, Object> preview(@PathVariable String reference) {
        return assessments.preview(reference);
    }

    /** The version chain, oldest first. */
    @GetMapping("/{reference}")
    public List<FacilityAssessment> history(@PathVariable String reference) {
        return assessments.history(reference);
    }

    @GetMapping("/{reference}/versions/{versionNo}")
    public FacilityAssessment version(@PathVariable String reference, @PathVariable int versionNo) {
        return assessments.version(reference, versionNo);
    }

    /** The assessment of record (the latest CONFIRMED version); 404 when none is confirmed. */
    @GetMapping("/{reference}/of-record")
    public FacilityAssessment ofRecord(@PathVariable String reference) {
        return assessments.ofRecord(reference);
    }
}
