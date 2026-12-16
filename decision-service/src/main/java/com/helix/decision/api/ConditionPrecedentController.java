package com.helix.decision.api;

import com.helix.decision.dto.CpDtos.AddCpRequest;
import com.helix.decision.dto.CpDtos.AmendCpRequest;
import com.helix.decision.dto.CpDtos.ClearRequest;
import com.helix.decision.dto.CpDtos.CpConfigResolution;
import com.helix.decision.dto.CpDtos.CpGateResult;
import com.helix.decision.dto.CpDtos.RejectRequest;
import com.helix.decision.dto.CpDtos.WaiveRequest;
import com.helix.decision.dto.CpDtos.WithdrawRequest;
import com.helix.decision.entity.ConditionPrecedent;
import com.helix.decision.service.ConditionPrecedentService;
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
 * Pre-disbursement Condition Precedent (CP) register API. Seeded at sanction-time
 * from {@code CP_MASTER}; mutations flow with named-human SoD. The
 * {@code /gate/{reference}/{facilityRef}} read is the pre-disbursement gate's
 * status — both the disbursement workflow and the UI consume it.
 */
@RestController
@RequestMapping("/api/cps")
public class ConditionPrecedentController {

    private final ConditionPrecedentService cps;

    public ConditionPrecedentController(ConditionPrecedentService cps) {
        this.cps = cps;
    }

    @PostMapping("/{reference}/seed")
    public List<ConditionPrecedent> seed(@PathVariable String reference,
                                         @RequestHeader("X-Actor") String actor) {
        return cps.seedFromMaster(reference, actor);
    }

    /** Nudge the desk about still-open mandatory CPs — one notification per facility. */
    @PostMapping("/{reference}/nudge")
    public java.util.Map<String, Object> nudge(@PathVariable String reference,
                                               @RequestHeader(value = "X-Actor", defaultValue = "cad.ops") String actor) {
        return java.util.Map.of("nudged", cps.nudgeOpen(reference, actor));
    }

    @PostMapping("/{reference}")
    public ConditionPrecedent addCustom(@PathVariable String reference,
                                        @Valid @RequestBody AddCpRequest req,
                                        @RequestHeader("X-Actor") String actor) {
        return cps.addCustom(reference, req.facilityRef(), req.code(), req.title(), req.description(),
                req.mandatory() == null ? true : req.mandatory(), req.targetDays(), actor);
    }

    /**
     * The CP configuration this facility's register was seeded from — the declared screens,
     * sections and per-condition axes, plus the resolution trace (which CP_MASTER record won, as
     * the authored literal or through the canonical fallback, under which jurisdiction, narrowed by
     * which counterparty type). The read a reviewer uses to see why a register holds what it holds.
     */
    @GetMapping("/{reference}/config")
    public CpConfigResolution config(@PathVariable String reference,
                                     @RequestParam String facilityRef) {
        return cps.configFor(reference, facilityRef);
    }

    @GetMapping("/{reference}")
    public List<ConditionPrecedent> register(@PathVariable String reference,
                                             @RequestParam(required = false) String facilityRef) {
        if (facilityRef == null || facilityRef.isBlank()) {
            return cps.register(reference);
        }
        return cps.registerForFacility(reference, facilityRef);
    }

    @GetMapping("/gate/{reference}/{facilityRef}")
    public CpGateResult gate(@PathVariable String reference, @PathVariable String facilityRef) {
        return cps.gate(reference, facilityRef);
    }

    @PostMapping("/{id}/clear")
    public ConditionPrecedent clear(@PathVariable Long id, @RequestBody(required = false) ClearRequest req,
                                    @RequestHeader("X-Actor") String actor) {
        return cps.clear(id, req == null ? null : req.evidenceRef(),
                req == null ? null : req.note(), actor);
    }

    @PostMapping("/{id}/waive")
    public ConditionPrecedent waive(@PathVariable Long id, @Valid @RequestBody WaiveRequest req,
                                    @RequestHeader("X-Actor") String actor) {
        return cps.waive(id, req.reason(), actor);
    }

    @PostMapping("/{id}/reject")
    public ConditionPrecedent reject(@PathVariable Long id, @Valid @RequestBody RejectRequest req,
                                     @RequestHeader("X-Actor") String actor) {
        return cps.reject(id, req.reason(), actor);
    }

    /**
     * Amends an OPEN condition's wording or target. 403 when the CP_MASTER template declared
     * {@code editable=false} — the server-side half of "non-editable must not be amendable".
     */
    @PostMapping("/{id}/amend")
    public ConditionPrecedent amend(@PathVariable Long id, @RequestBody AmendCpRequest req,
                                    @RequestHeader("X-Actor") String actor) {
        return cps.amend(id, req.title(), req.description(), req.targetDays(), req.note(), actor);
    }

    /**
     * Removes an advisory, editable condition from the register. 403 for a mandatory one ("mandatory
     * must not be removable"), for a non-editable one, and for a withdrawer who is the condition's
     * own author or the requester of an in-flight drawdown on the facility.
     */
    @PostMapping("/{id}/withdraw")
    public ConditionPrecedent withdraw(@PathVariable Long id, @Valid @RequestBody WithdrawRequest req,
                                       @RequestHeader("X-Actor") String actor) {
        return cps.withdraw(id, req.reason(), actor);
    }
}
