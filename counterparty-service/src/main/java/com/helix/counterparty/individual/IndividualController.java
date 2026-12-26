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

    private final IndividualKycGate kycGate;
    private final IndividualAbsorptionService absorption;
    private final IndividualScreeningService screening;
    private final IndividualExposureService exposure;
    private final IndividualBureauService bureau;
    private final org.springframework.beans.factory.ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy;

    public IndividualController(IndividualService register, IndividualIdvService idv, IndividualKycGate kycGate,
                                IndividualAbsorptionService absorption, IndividualScreeningService screening,
                                IndividualExposureService exposure, IndividualBureauService bureau,
                                org.springframework.beans.factory.ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy) {
        this.register = register;
        this.idv = idv;
        this.kycGate = kycGate;
        this.absorption = absorption;
        this.screening = screening;
        this.exposure = exposure;
        this.bureau = bureau;
        this.fieldPolicy = fieldPolicy;
    }

    @PostMapping("/api/individuals")
    public Map<String, Object> register(@RequestBody(required = false) IndividualService.PersonRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        // Theme P (week 4): the person form's FIELD_POLICY (INDIVIDUAL), after the caller is known to be a person who
        // may register and before anything is written (a correction carries only the changed fields: not enforced)
        register.requireRegistrant(actor);
        com.helix.common.fieldpolicy.FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp != null && req != null) fp.enforceRecord("INDIVIDUAL", req);
        return register.register(req, actor);
    }

    @GetMapping("/api/individuals/kyc-readiness")
    public Map<String, Object> kycReadiness(@RequestParam(required = false) Long counterpartyId,
                                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return kycGate.readiness(counterpartyId, actor);
    }

    @GetMapping("/api/individuals/candidates")
    public Map<String, Object> candidates(@RequestParam(required = false) Long counterpartyId,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return absorption.candidates(counterpartyId, actor);
    }

    @PostMapping("/api/individuals/candidates/absorb")
    public Map<String, Object> absorb(@RequestBody(required = false) IndividualAbsorptionService.AbsorbRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return absorption.absorb(req, actor);
    }

    @PostMapping("/api/individuals/candidates/dismiss")
    public Map<String, Object> dismiss(@RequestBody(required = false) IndividualAbsorptionService.DecisionRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return absorption.dismiss(req, actor);
    }

    @PostMapping("/api/individuals/candidates/reopen")
    public Map<String, Object> reopen(@RequestBody(required = false) IndividualAbsorptionService.DecisionRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return absorption.reopen(req, actor);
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

    // ---- Theme P week 4 (P2a): per-person screening through the policy's governed SCREENING domain

    @PostMapping("/api/individuals/{ref}/screening")
    public Map<String, Object> screen(@PathVariable String ref,
                                      @RequestBody(required = false) IndividualScreeningService.ScreenRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return screening.screen(ref, req, actor);
    }

    @GetMapping("/api/individuals/{ref}/screening")
    public Map<String, Object> screeningOf(@PathVariable String ref,
                                           @RequestParam(required = false) Long counterpartyId,
                                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        return screening.read(ref, counterpartyId, actor);
    }

    // ---- U4 lane e: a person's consumer-bureau report through the policy's governed personFacts domain

    @PostMapping("/api/individuals/{ref}/bureau")
    public Map<String, Object> askBureau(@PathVariable String ref,
                                         @RequestBody(required = false) IndividualBureauService.BureauRequest req,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return bureau.ask(ref, req, actor);
    }

    @GetMapping("/api/individuals/{ref}/bureau")
    public Map<String, Object> bureauOf(@PathVariable String ref,
                                        @RequestParam(required = false) Long counterpartyId,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return bureau.read(ref, counterpartyId, actor);
    }

    // ---- Theme P week 4 (P2c): what the person is connected to in the book of record (read-only)

    @GetMapping("/api/individuals/{ref}/exposure")
    public Map<String, Object> exposureOf(@PathVariable String ref,
                                          @RequestParam(required = false) String reportingCurrency,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return exposure.exposure(ref, reportingCurrency, actor);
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
