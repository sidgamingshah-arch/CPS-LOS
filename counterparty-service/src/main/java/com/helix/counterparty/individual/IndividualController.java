package com.helix.counterparty.individual;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Theme P: the individuals register. Every route takes X-Actor with NO default (a missing one is 400): a person's
 * act or read, except {@code GET /api/individuals/eligibility-facts}, the SERVICE-only facts door. The whole
 * {@code /api/individuals} tree is on helix-auth {@code ApiClientScopes.INTERNAL_ONLY}: no API client reaches it.
 */
@RestController
public class IndividualController {

    private final IndividualService register;
    private final IndividualIdvService idv;

    public IndividualController(IndividualService register, IndividualIdvService idv) {
        this.register = register;
        this.idv = idv;
    }

    @PostMapping("/api/individuals")
    public Map<String, Object> register(@RequestBody(required = false) IndividualService.PersonRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return register.register(req, actor);
    }

    @GetMapping("/api/individuals/eligibility-facts")
    public Map<String, Object> eligibilityFacts(@RequestParam(required = false) Long counterpartyId,
                                                @RequestParam(required = false) String applicationRef,
                                                @RequestParam(required = false) String asOf,
                                                @RequestParam(required = false) Integer tenorMonths,
                                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        return register.eligibilityFacts(counterpartyId, applicationRef, asOf, tenorMonths, actor);
    }

    @GetMapping("/api/individuals/{ref}")
    public Map<String, Object> read(@PathVariable String ref,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return register.read(ref, actor);
    }

    @PutMapping("/api/individuals/{ref}")
    public Map<String, Object> correct(@PathVariable String ref,
                                       @RequestBody(required = false) IndividualService.PersonRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return register.correct(ref, req, actor);
    }

    @GetMapping("/api/individuals/{ref}/idv")
    public Map<String, Object> idvHistory(@PathVariable String ref,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return idv.history(ref, actor);
    }

    @PostMapping("/api/individuals/{ref}/idv/manual")
    public Map<String, Object> manual(@PathVariable String ref,
                                      @RequestBody(required = false) IndividualIdvService.ManualRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return idv.manual(ref, req, actor);
    }

    @PostMapping("/api/individuals/{ref}/idv/online")
    public Map<String, Object> online(@PathVariable String ref,
                                      @RequestBody(required = false) IndividualIdvService.OnlineRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return idv.online(ref, req, actor);
    }

    @PostMapping("/api/individuals/{ref}/idv/{checkId}/verify")
    public Map<String, Object> verify(@PathVariable String ref, @PathVariable Long checkId,
                                      @RequestBody(required = false) IndividualService.ReasonRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return idv.decide(ref, checkId, true, req, actor);
    }

    @PostMapping("/api/individuals/{ref}/idv/{checkId}/reject")
    public Map<String, Object> reject(@PathVariable String ref, @PathVariable Long checkId,
                                      @RequestBody(required = false) IndividualService.ReasonRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return idv.decide(ref, checkId, false, req, actor);
    }

    @GetMapping("/api/counterparties/{id}/individuals")
    public List<Map<String, Object>> forCounterparty(@PathVariable Long id,
                                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return register.forCounterparty(id, actor);
    }

    @PostMapping("/api/counterparties/{id}/individuals")
    public Map<String, Object> link(@PathVariable Long id, @RequestBody(required = false) IndividualService.LinkRequest req,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return register.link(id, req, actor);
    }

    @PostMapping("/api/counterparties/{id}/individuals/roles/{roleId}/end")
    public Map<String, Object> endRole(@PathVariable Long id, @PathVariable Long roleId,
                                       @RequestBody(required = false) IndividualService.ReasonRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return register.endRole(id, roleId, req, actor);
    }
}
