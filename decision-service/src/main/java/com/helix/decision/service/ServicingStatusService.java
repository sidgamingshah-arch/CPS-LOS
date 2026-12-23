package com.helix.decision.service;

import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.RepaymentSchedule;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme Q: the per-facility servicing status of a deal — {@code GET /decision/api/servicing/{ref}}. A pure read: the
 * facility of record, the ledger's outstanding principal and the schedule of record. Writes nothing.
 */
@Service
public class ServicingStatusService {

    private final ServicingInputs inputs;
    private final ServicingLedger ledger;
    private final ServicingScheduleService schedules;
    private final UpstreamClient upstream;
    private final com.helix.decision.repo.FacilityClosureRepository closures;

    public ServicingStatusService(ServicingInputs inputs, ServicingLedger ledger, ServicingScheduleService schedules,
                                  UpstreamClient upstream, com.helix.decision.repo.FacilityClosureRepository closures) {
        this.closures = closures;
        this.inputs = inputs;
        this.ledger = ledger;
        this.schedules = schedules;
        this.upstream = upstream;
    }

    public Map<String, Object> status(String ref) {
        UpstreamClient.DealEnvelopeDto env = upstream.envelope(ref);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", ref);
        List<Map<String, Object>> facs = new ArrayList<>();
        if (env != null && env.facilities() != null) {
            for (UpstreamClient.FacilityViewDto f : env.facilities()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("facilityRef", f.reference());
                m.put("facilityType", f.facilityType());
                m.put("currency", f.currency());
                m.put("amount", f.amount());
                m.put("tenorMonths", f.tenorMonths());
                m.put("islamic", inputs.islamic(f) != null);
                ServicingLedger.State l = ledger.read(ref, f.reference());
                m.put("outstandingPrincipal", l.outstanding());
                RepaymentSchedule s = schedules.activeOrNull(ref, f.reference());
                m.put("scheduleOfRecordId", s == null ? null : s.getId());
                m.put("scheduleOfRecordVersion", s == null ? null : s.getVersionNo());
                com.helix.decision.entity.FacilityClosure c = closures.openOf(ref, f.reference()).orElse(null);
                m.put("servicingStatus", c == null ? "OPEN" : "APPROVED".equals(c.getStatus()) ? "CLOSED" : "CLOSURE_REQUESTED");
                m.put("closureRef", c == null ? null : c.getClosureRef());
                m.put("closureReason", c == null ? null : c.getReason());
                facs.add(m);
            }
        }
        out.put("facilities", facs);
        return out;
    }
}
