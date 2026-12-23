package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.decision.entity.FacilityAmendment;
import org.springframework.stereotype.Service;

/**
 * Theme Q: the servicing side of a facility amendment — the closure guard on every proposal (A2) and, as their tiers
 * land, the SETTLEMENT / DEFERRAL / POSTPONEMENT amendments over the schedule of record. Called from
 * {@code FacilityAmendmentService} at its anchors; it never depends on that service.
 */
@Service
public class ServicingAmendmentService {

    private final FacilityServicingState state;

    public ServicingAmendmentService(FacilityServicingState state) {
        this.state = state;
    }

    /** 409 FACILITY_CLOSED / FACILITY_CLOSURE_PENDING before an amendment of a closed / closing facility is proposed. */
    public void guardPropose(String applicationReference, String facilityRef) {
        state.requireOpen(applicationReference, facilityRef, "proposing an amendment");
    }

    /** Whether the amendment is a servicing type this service decides. */
    public boolean handles(FacilityAmendment a) {
        return a != null && a.getAmendmentType() != null
                && ServicingScheduleService.SERVICING_TYPES.contains(a.getAmendmentType());
    }

    /** The approval of a servicing amendment: none is built yet, so none can have been proposed; refused if one is. */
    public FacilityAmendment approveServicing(FacilityAmendment a, String comment, String actor) {
        throw ApiException.conflict("SERVICING_TYPE_NOT_BUILT: amendment #" + a.getId() + " is a "
                + a.getAmendmentType() + " amendment, whose approval is not built");
    }

    /** A rejected amendment's servicing follow-up (a DRAFT schedule it carried is rejected with it, once built). */
    public void onRejected(FacilityAmendment a, String actor) {
        // Nothing yet: no servicing amendment carries a draft schedule until its tier lands.
    }
}
