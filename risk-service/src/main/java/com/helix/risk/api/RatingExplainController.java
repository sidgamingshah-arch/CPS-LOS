package com.helix.risk.api;

import com.helix.risk.dto.RatingExplainDtos.RatingExplanation;
import com.helix.risk.dto.RatingExplainDtos.RatingNarrative;
import com.helix.risk.dto.RatingExplainDtos.RecordReferenceRequest;
import com.helix.risk.dto.RatingExplainDtos.WithdrawReferenceRequest;
import com.helix.risk.entity.RatingReference;
import com.helix.risk.service.RatingExplainService;
import com.helix.risk.service.RatingReferenceService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Rating explainability + the risk-entity manual reference.
 *
 * <p>{@code GET /rating/explain} is a pure READ: it recomputes every figure from the
 * rating's persisted score breakdown and the ladder that graded it, mutates nothing and
 * stamps no audit event. {@code POST /rating/explain/narrative} adds ADVISORY prose over
 * those unchanged figures (governed, {@code audit.ai}, fail-soft). The reference endpoints
 * capture a named human's external reference / committee note as audited data.</p>
 */
@RestController
@RequestMapping("/api/risk")
public class RatingExplainController {

    private final RatingExplainService explain;
    private final RatingReferenceService references;

    public RatingExplainController(RatingExplainService explain, RatingReferenceService references) {
        this.explain = explain;
        this.references = references;
    }

    // ---- deterministic explainability ----

    @GetMapping("/{reference}/rating/explain")
    public RatingExplanation explain(@PathVariable String reference) {
        return explain.explain(reference);
    }

    @PostMapping("/{reference}/rating/explain/narrative")
    public RatingNarrative narrate(@PathVariable String reference,
                                   @RequestHeader(value = "X-Actor", defaultValue = "risk.analyst")
                                   String actor) {
        return explain.narrate(reference, actor);
    }

    // ---- risk-entity manual reference ----

    @GetMapping("/{reference}/rating/references")
    public List<RatingReference> list(@PathVariable String reference) {
        return references.list(reference);
    }

    @PostMapping("/{reference}/rating/references")
    public RatingReference record(@PathVariable String reference,
                                  @Valid @RequestBody RecordReferenceRequest req,
                                  @RequestHeader("X-Actor") String actor) {
        return references.record(reference, req, actor);
    }

    /** The allowed reference taxonomy (RATING_REFERENCE_TYPE master, built-in fallback). */
    @GetMapping("/rating/references/types")
    public List<String> types() {
        return references.types();
    }

    @PostMapping("/rating/references/{id}/withdraw")
    public RatingReference withdraw(@PathVariable Long id,
                                    @RequestBody(required = false) WithdrawReferenceRequest req,
                                    @RequestHeader("X-Actor") String actor) {
        return references.withdraw(id, req == null ? null : req.reason(), actor);
    }
}
