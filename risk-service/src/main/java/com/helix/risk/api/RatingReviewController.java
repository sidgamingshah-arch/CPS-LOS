package com.helix.risk.api;

import com.helix.risk.dto.RatingReviewDtos.CompleteRequest;
import com.helix.risk.dto.RatingReviewDtos.ExceptionRequest;
import com.helix.risk.dto.RatingReviewDtos.PolicyView;
import com.helix.risk.dto.RatingReviewDtos.ValidityView;
import com.helix.risk.entity.RatingReviewItem;
import com.helix.risk.service.RatingReviewService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Rating validity / auto-review-on-expiry / exception handling (PRD §5) — the work-item
 * surface. Every endpoint here is about VISIBILITY of an expired rating; none of them can move
 * a grade, a PD, a capital number or a price, and none of them is an AI path.
 */
@RestController
@RequestMapping("/api/rating-review")
public class RatingReviewController {

    private final RatingReviewService reviews;

    public RatingReviewController(RatingReviewService reviews) {
        this.reviews = reviews;
    }

    /** Review items: all, or filtered by {@code reference}, or by {@code status} ({@code OPEN} = any live rung). */
    @GetMapping
    public List<RatingReviewItem> list(@RequestParam(required = false) String reference,
                                       @RequestParam(required = false) String status) {
        return reviews.list(reference, status);
    }

    @GetMapping("/{id}")
    public RatingReviewItem get(@PathVariable Long id) {
        return reviews.get(id);
    }

    /**
     * How long one application's confirmed rating is valid, and where its review stands — derived
     * read-only from the rating's own timestamps + the policy. Persists nothing, audits nothing.
     */
    @GetMapping("/validity")
    public ValidityView validity(@RequestParam String reference,
                                 @RequestParam(required = false) String policyKey,
                                 @RequestParam(required = false) String jurisdiction,
                                 @RequestParam(required = false) String asOf) {
        return reviews.validity(reference, policyKey, jurisdiction, asOf);
    }

    /** What the validity policy resolves to right now — {@code configured=false} means SKIPPED. */
    @GetMapping("/policy")
    public PolicyView policy(@RequestParam(required = false) String policyKey,
                             @RequestParam(required = false) String jurisdiction) {
        return reviews.policyView(policyKey, jurisdiction);
    }

    /**
     * Idempotent sweep: raise / refresh / age the review items. A re-run refreshes the same rows.
     * {@code asOf} evaluates validity at a point in time (default today).
     */
    @PostMapping("/sweep")
    public Map<String, Object> sweep(@RequestParam(required = false) String asOf,
                                     @RequestParam(required = false) String policyKey,
                                     @RequestParam(required = false) String jurisdiction,
                                     @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return reviews.sweep(asOf, policyKey, jurisdiction, actor);
    }

    /** A named human defers the review, time-boxed, with a mandatory reason (SoD enforced). */
    @PostMapping("/{id}/exception")
    public RatingReviewItem grantException(@PathVariable Long id, @RequestBody ExceptionRequest req,
                                           @RequestHeader(value = "X-Actor", defaultValue = "credit.head") String actor) {
        return reviews.grantException(id, req, actor);
    }

    /** A named human records that the review happened. */
    @PostMapping("/{id}/complete")
    public RatingReviewItem complete(@PathVariable Long id,
                                     @RequestBody(required = false) CompleteRequest req,
                                     @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        return reviews.complete(id, req == null ? null : req.note(), actor);
    }
}
