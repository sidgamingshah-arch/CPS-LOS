package com.helix.risk.api;

import com.helix.risk.dto.RatingModifierDtos.DecisionRequest;
import com.helix.risk.dto.RatingModifierDtos.ModifierBoard;
import com.helix.risk.dto.RatingModifierDtos.PolicyView;
import com.helix.risk.dto.RatingModifierDtos.ProposeRequest;
import com.helix.risk.entity.RatingModifier;
import com.helix.risk.service.PinnedPdPackResolver;
import com.helix.risk.service.RatingModifierService;
import jakarta.validation.Valid;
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
 * Rating modifiers — deterministic, policy-bounded, human-confirmed notch adjustments to the grade
 * of record (parent / government / guarantee support, credit-policy notch up/down).
 *
 * <p>Propose computes and persists; it moves nothing. Confirm is the single transition that moves
 * {@code finalGrade} + PD, and it demands a different named human (maker ≠ checker) holding the same
 * notch authority an override of that size would require.</p>
 */
@RestController
@RequestMapping("/api/rating-modifiers")
public class RatingModifierController {

    private final RatingModifierService service;
    private final PinnedPdPackResolver pinnedPdPacks;

    public RatingModifierController(RatingModifierService service, PinnedPdPackResolver pinnedPdPacks) {
        this.service = service;
        this.pinnedPdPacks = pinnedPdPacks;
    }

    /** Compute + persist a PROPOSED modifier. The grade of record is untouched. */
    @PostMapping("/{reference}/propose")
    public RatingModifier propose(@PathVariable String reference, @Valid @RequestBody ProposeRequest req,
                                  @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return service.propose(reference, req, actor);
    }

    /** The deal's modifier board: grade of record, the policy in force, every modifier row. */
    @GetMapping("/{reference}")
    public ModifierBoard board(@PathVariable String reference) {
        return service.board(reference);
    }

    /** Confirm a proposed modifier — the only transition that moves the grade of record. */
    @PostMapping("/{id}/confirm")
    public RatingModifier confirm(@PathVariable Long id,
                                  @RequestBody(required = false) DecisionRequest req,
                                  @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        // The rating's PINNED RATING_PD_MAP is read before the confirm's transaction opens.
        PinnedPdPackResolver.Prefetched pinned = pinnedPdPacks.prefetchForModifier(id);
        return service.confirm(id, req == null ? null : req.note(), actor, pinned);
    }

    /** Reject a proposed modifier. Nothing moves. */
    @PostMapping("/{id}/reject")
    public RatingModifier reject(@PathVariable Long id,
                                 @RequestBody(required = false) DecisionRequest req,
                                 @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        return service.reject(id, req == null ? null : req.note(), actor);
    }

    /** The RATING_MODIFIER_POLICY in force for a jurisdiction/segment, with its version provenance. */
    @GetMapping("/policy/resolve")
    public PolicyView policy(@RequestParam(required = false) String jurisdiction,
                             @RequestParam(required = false) String segment) {
        return service.policy(jurisdiction, segment);
    }

    /** Every modifier awaiting a human decision (the confirm queue). */
    @GetMapping("/queue/pending")
    public List<RatingModifier> pending() {
        return service.pending();
    }
}
