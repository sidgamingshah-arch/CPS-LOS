package com.helix.decision.api;

import com.helix.decision.service.OpportunityService;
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
 * Book-level RM next-best-action (F4): the deterministic opportunity score of every obligor in an RM's book on the
 * governed OPPORTUNITY_SCORING policy, with each factor's weight and the facts it was read from; what a named RM did
 * with an opportunity (TAKEN / DISMISSED with a reason) and the application it converted into; and the value-chain
 * leads the policy allows, approved by a second person. Never contacts anyone; every suggestion is advisory.
 */
@RestController
@RequestMapping("/api/opportunities")
public class OpportunityController {

    private final OpportunityService opportunities;

    public OpportunityController(OpportunityService opportunities) {
        this.opportunities = opportunities;
    }

    @GetMapping("/policy")
    public Map<String, Object> policy() {
        return opportunities.policy().view();
    }

    @GetMapping("/book")
    public Map<String, Object> book(@RequestParam(required = false) String rm,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return opportunities.book(rm, actor);
    }

    @PostMapping("/actions")
    public Map<String, Object> act(@RequestBody OpportunityService.ActRequest req,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return opportunities.act(req == null ? new OpportunityService.ActRequest(null, null, null, null) : req, actor);
    }

    @GetMapping("/actions")
    public List<Map<String, Object>> actions(@RequestParam(required = false) String rm,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        return opportunities.actions(rm, actor);
    }

    public record ConvertRequest(String applicationReference, String note) {
    }

    @PostMapping("/actions/{id}/convert")
    public Map<String, Object> convert(@PathVariable Long id, @RequestBody ConvertRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return opportunities.convert(id, req == null ? null : req.applicationReference(), req == null ? null : req.note(), actor);
    }

    @GetMapping("/leads")
    public Map<String, Object> leads(@RequestParam(required = false) String rm,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return opportunities.leads(rm, actor);
    }

    @PostMapping("/leads")
    public Map<String, Object> proposeLead(@RequestBody OpportunityService.LeadRequest req,
                                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        return opportunities.proposeLead(req == null ? new OpportunityService.LeadRequest(null, null, null, null) : req, actor);
    }

    public record LeadDecision(Boolean approve, String note) {
    }

    @PostMapping("/leads/{id}/decision")
    public Map<String, Object> decideLead(@PathVariable Long id, @RequestBody LeadDecision req,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return opportunities.decideLead(id, req != null && Boolean.TRUE.equals(req.approve()), req == null ? null : req.note(), actor);
    }
}
