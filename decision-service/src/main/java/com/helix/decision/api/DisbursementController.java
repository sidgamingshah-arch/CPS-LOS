package com.helix.decision.api;

import com.helix.decision.dto.DisbursementDtos.AmendRequest;
import com.helix.decision.dto.DisbursementDtos.AuthoriseRequest;
import com.helix.decision.dto.DisbursementDtos.CancelRequest;
import com.helix.decision.dto.DisbursementDtos.RejectRequest;
import com.helix.decision.dto.DisbursementDtos.RequestDrawdownRequest;
import com.helix.decision.dto.DisbursementDtos.ReverseRequest;
import com.helix.decision.entity.Disbursement;
import com.helix.decision.service.DisbursementService;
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
 * Pre-disbursement workflow API. The {@code POST /{reference}/request → /{id}/authorize
 * → /{id}/release} sequence implements the CP gate + maker-checker SoD around
 * drawdowns; release books a UTILISE on limit-service so the limit ledger stays
 * the single source of truth for exposure.
 */
@RestController
@RequestMapping("/api/disbursement")
public class DisbursementController {

    /** FIELD_POLICY for this controller's create forms (absent with no config-service URL: no-op). */
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy;

    private void enforceForm(String formKey, Object request) {
        com.helix.common.fieldpolicy.FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp != null) fp.enforceRecord(formKey, request);
    }


    private final DisbursementService disb;

    public DisbursementController(DisbursementService disb) {
        this.disb = disb;
    }

    @PostMapping("/{reference}/request")
    public Disbursement request(@PathVariable String reference,
                                @Valid @RequestBody RequestDrawdownRequest req,
                                @RequestHeader("X-Actor") String actor) {
        enforceForm("DRAWDOWN_REQUEST", req);   // the form's FIELD_POLICY, before anything is written
        return disb.request(reference, req.facilityRef(), req.amount(), req.currency(),
                req.purpose(), req.narrative(), req.milestoneSequence(), actor);
    }

    @PostMapping("/{id}/authorize")
    public Disbursement authorize(@PathVariable Long id,
                                  @RequestBody(required = false) AuthoriseRequest req,
                                  @RequestHeader("X-Actor") String actor) {
        return disb.authorize(id, req == null ? null : req.note(), actor);
    }

    @PostMapping("/{id}/release")
    public Disbursement release(@PathVariable Long id,
                                @RequestHeader("X-Actor") String actor) {
        return disb.release(id, actor);
    }

    @PostMapping("/{id}/reject")
    public Disbursement reject(@PathVariable Long id, @Valid @RequestBody RejectRequest req,
                               @RequestHeader("X-Actor") String actor) {
        return disb.reject(id, req.reason(), actor);
    }

    /** Edit a DRAFT drawdown — requester-only. */
    @PostMapping("/{id}/amend")
    public Disbursement amend(@PathVariable Long id, @RequestBody(required = false) AmendRequest req,
                              @RequestHeader("X-Actor") String actor) {
        return disb.amend(id,
                req == null ? null : req.amount(),
                req == null ? null : req.currency(),
                req == null ? null : req.purpose(),
                req == null ? null : req.narrative(),
                req == null ? null : req.milestoneSequence(),
                actor);
    }

    /** Voluntary cancellation by the requester. */
    @PostMapping("/{id}/cancel")
    public Disbursement cancel(@PathVariable Long id, @RequestBody(required = false) CancelRequest req,
                               @RequestHeader("X-Actor") String actor) {
        return disb.cancel(id, req == null ? null : req.reason(), actor);
    }

    /** Post-release correction: undoes the limit booking. SoD: reverser ≠ releaser. */
    @PostMapping("/{id}/reverse")
    public Disbursement reverse(@PathVariable Long id, @Valid @RequestBody ReverseRequest req,
                                @RequestHeader("X-Actor") String actor) {
        return disb.reverse(id, req.reason(), actor);
    }

    @GetMapping("/{reference}")
    public List<Disbursement> history(@PathVariable String reference,
                                      @RequestParam(required = false) String facilityRef) {
        if (facilityRef == null || facilityRef.isBlank()) {
            return disb.historyFor(reference);
        }
        return disb.historyForFacility(reference, facilityRef);
    }
}
