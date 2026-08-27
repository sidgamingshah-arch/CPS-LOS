package com.helix.decision.api;

import com.helix.decision.dto.IcrDtos.CreateReviewRequest;
import com.helix.decision.dto.IcrDtos.DecideRenewalRequest;
import com.helix.decision.dto.IcrDtos.ProposeRenewalRequest;
import com.helix.decision.dto.IcrDtos.ReviewView;
import com.helix.decision.entity.IcrCountryReview;
import com.helix.decision.service.IcrCountryReviewService;
import com.helix.decision.service.IcrCountryReviewService.CountryTagCount;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Country ICR review + simultaneous FI renewal.
 *
 * <p>The review gathers every {@code FI_ICR}-tagged FI whose counterparty country matches, quotes
 * each one's line / utilisation / rating / expiry from its source of record, and is the single
 * governed vehicle through which those FI lines are renewed together. Reads move nothing; the
 * renewal is proposed by one named human and sanctioned by another (maker-checker, 403 otherwise)
 * at the authority the DOA_MATRIX pack resolves for the COMBINED exposure — floored at the highest
 * single-FI band so a bulk action can never bypass a line's own authority.</p>
 */
@RestController
@RequestMapping("/api/icr")
public class IcrCountryReviewController {

    private final IcrCountryReviewService icr;

    public IcrCountryReviewController(IcrCountryReviewService icr) {
        this.icr = icr;
    }

    /** Countries with at least one FI_ICR-tagged FI, and how many — the country picker. */
    @GetMapping("/countries")
    public List<CountryTagCount> countries() {
        return icr.taggedCountries();
    }

    /** Runs a country ICR review (pure read over the sources of record + this review's own rows). */
    @PostMapping("/reviews")
    public ReviewView create(@RequestBody CreateReviewRequest req,
                             @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return icr.create(req, actor);
    }

    @GetMapping("/reviews")
    public List<IcrCountryReview> list(@RequestParam(required = false) String country) {
        return icr.list(country);
    }

    @GetMapping("/reviews/{reviewRef}")
    public ReviewView get(@PathVariable String reviewRef) {
        return icr.view(reviewRef);
    }

    /** ADVISORY country narrative, grounded in the quoted figures. Moves nothing. */
    @PostMapping("/reviews/{reviewRef}/commentary")
    public ReviewView draftCommentary(@PathVariable String reviewRef,
                                      @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return icr.draftCommentary(reviewRef, actor);
    }

    @PostMapping("/reviews/{reviewRef}/commentary/confirm")
    public ReviewView confirmCommentary(@PathVariable String reviewRef,
                                        @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return icr.confirmCommentary(reviewRef, actor);
    }

    /** Proposes the simultaneous renewal — one explicit outcome per reviewed FI. */
    @PostMapping("/reviews/{reviewRef}/renewal/propose")
    public ReviewView propose(@PathVariable String reviewRef, @RequestBody ProposeRenewalRequest req,
                              @RequestHeader(value = "X-Actor", defaultValue = "rm.head") String actor) {
        return icr.propose(reviewRef, req, actor);
    }

    /** Sanctions the simultaneous renewal — one action, a named human decision per FI. */
    @PostMapping("/reviews/{reviewRef}/renewal/decide")
    public ReviewView decide(@PathVariable String reviewRef,
                             @RequestBody(required = false) DecideRenewalRequest req,
                             @RequestHeader(value = "X-Actor", defaultValue = "credit.committee") String actor) {
        return icr.decide(reviewRef, req, actor);
    }
}
