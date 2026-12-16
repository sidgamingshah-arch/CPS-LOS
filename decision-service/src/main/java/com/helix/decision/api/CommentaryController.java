package com.helix.decision.api;

import com.helix.decision.dto.CommentaryDtos.DraftRequest;
import com.helix.decision.dto.CommentaryDtos.EditRequest;
import com.helix.decision.dto.CommentaryDtos.ReviewRequest;
import com.helix.decision.entity.ProposalCommentary;
import com.helix.decision.service.CommentaryService;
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
 * AI narrative commentary for credit-proposal sections. Each draft is advisory,
 * grounded, with provenance to the underlying facts; confirmation records human
 * accountability and never touches the figure path.
 */
@RestController
@RequestMapping("/api/commentary")
public class CommentaryController {

    private final CommentaryService commentary;

    private final com.helix.decision.service.PersonGate personGate;

    public CommentaryController(CommentaryService commentary, com.helix.decision.service.PersonGate personGate) {
        this.commentary = commentary;
        this.personGate = personGate;
    }

    /**
     * The review and the edit are a PERSON's acts (stamped audit.human): a named X-Actor (400 when missing — no
     * default name stands in) that resolves as a human principal (403 otherwise). Checked here, before the
     * service's transaction opens, because the principal-kind read can reach config-service.
     */
    private String person(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw com.helix.common.web.ApiException.badRequest("X-Actor is required: " + act
                    + " is a named person's act, and no default name stands in for one");
        }
        String who = actor.strip();
        personGate.requirePerson(who, act);
        return who;
    }

    @PostMapping("/applications/{reference}/draft")
    public ProposalCommentary draft(@PathVariable String reference, @RequestBody DraftRequest req,
                                    @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return commentary.draft(reference, req.section(), req.hint(), actor);
    }

    @GetMapping("/applications/{reference}")
    public List<ProposalCommentary> list(@PathVariable String reference,
                                         @RequestParam(required = false) String section) {
        return commentary.list(reference, section);
    }

    @GetMapping("/{id}")
    public ProposalCommentary get(@PathVariable Long id) {
        return commentary.get(id);
    }

    @PostMapping("/{id}/review")
    public ProposalCommentary review(@PathVariable Long id, @RequestBody ReviewRequest req,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return commentary.review(id, req.approve(), req.note(), person(actor, "reviewing proposal commentary"));
    }

    @PostMapping("/{id}/edit")
    public ProposalCommentary edit(@PathVariable Long id, @RequestBody EditRequest req,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return commentary.edit(id, req.narrative(), person(actor, "editing proposal commentary"));
    }
}
