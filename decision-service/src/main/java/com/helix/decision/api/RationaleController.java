package com.helix.decision.api;

import com.helix.decision.dto.RationaleDtos.CandidateVerdicts;
import com.helix.decision.dto.RationaleDtos.PrecedentSet;
import com.helix.decision.dto.RationaleDtos.SynthesisRequest;
import com.helix.decision.dto.RationaleDtos.SynthesisReviewRequest;
import com.helix.decision.entity.RationaleSynthesis;
import com.helix.decision.service.PrecedentRetrievalService;
import com.helix.decision.service.RationaleSynthesisService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Historical-rationale retrieval — precedent support for a deal being decided.
 *
 * <p>Two surfaces with deliberately different natures:</p>
 * <ul>
 *   <li>{@code GET .../precedents} and {@code .../precedents/candidates/{ref}} are DETERMINISTIC and
 *       read-only. No model is reachable from that path under any configuration, nothing is written,
 *       and the selection rule is published in the response itself.</li>
 *   <li>{@code POST .../synthesis} is ADVISORY: its own entity, governed, stamped by the branch that
 *       actually ran, and confirmed by a different named human.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/rationale")
public class RationaleController {

    private final PrecedentRetrievalService retrieval;
    private final RationaleSynthesisService synthesis;

    public RationaleController(PrecedentRetrievalService retrieval, RationaleSynthesisService synthesis) {
        this.retrieval = retrieval;
        this.synthesis = synthesis;
    }

    /** The retrieved precedent set, with the selection rule and the exclusion report in the response. */
    @GetMapping("/applications/{reference}/precedents")
    public PrecedentSet precedents(@PathVariable String reference) {
        return retrieval.retrieve(reference);
    }

    /**
     * Why a NAMED candidate application is, or is not, in the set — every published criterion with
     * both sides of its comparison, for each of that application's decision records.
     */
    @GetMapping("/applications/{reference}/precedents/candidates/{candidateReference}")
    public CandidateVerdicts candidate(@PathVariable String reference,
                                       @PathVariable String candidateReference) {
        return retrieval.explain(reference, candidateReference);
    }

    /** Draft the advisory synthesis over the retrieved set (DRAFT; a different human confirms). */
    @PostMapping("/applications/{reference}/synthesis")
    public RationaleSynthesis draft(@PathVariable String reference,
                                    @RequestBody(required = false) SynthesisRequest req,
                                    @RequestHeader(value = "X-Actor", defaultValue = "analyst.user")
                                    String actor) {
        return synthesis.draft(reference, req == null ? null : req.hint(), actor);
    }

    @GetMapping("/applications/{reference}/synthesis")
    public List<RationaleSynthesis> list(@PathVariable String reference) {
        return synthesis.list(reference);
    }

    @GetMapping("/synthesis/{id}")
    public RationaleSynthesis get(@PathVariable Long id) {
        return synthesis.get(id);
    }

    /** The human gate: confirm or reject. Maker must differ from checker (403 otherwise). */
    @PostMapping("/synthesis/{id}/review")
    public RationaleSynthesis review(@PathVariable Long id, @RequestBody SynthesisReviewRequest req,
                                     @RequestHeader(value = "X-Actor", defaultValue = "credit.officer")
                                     String actor) {
        return synthesis.review(id, req.approve(), req.note(), actor);
    }
}
