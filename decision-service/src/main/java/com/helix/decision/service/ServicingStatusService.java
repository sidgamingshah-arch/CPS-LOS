package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.decision.client.ServicingClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.RepaymentSchedule;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme Q: the per-facility servicing status of a deal — {@code GET /decision/api/servicing/{ref}}. A pure read: the
 * facility of record, the ledger's outstanding principal, the schedule of record, the closure of record and the
 * facility's limit line. Writes nothing.
 *
 * <p>{@code servicingStatus}: CLOSURE_REQUESTED / CLOSED from the closure of record; with none, LIMIT_CANCELLED when the
 * facility's limit line is CLOSED (a person's limit cancellation, or a parent line's), else OPEN. The limit line is read
 * fail-soft: a deal with no limit node yet states {@code limitStatus} NO_LIMIT_NODE, an outage NOT_STATED with the
 * reason — never a guess.
 */
@Service
public class ServicingStatusService {

    private final ServicingInputs inputs;
    private final ServicingLedger ledger;
    private final ServicingScheduleService schedules;
    private final UpstreamClient upstream;
    private final com.helix.decision.repo.FacilityClosureRepository closures;
    private final ServicingClient client;

    public ServicingStatusService(ServicingInputs inputs, ServicingLedger ledger, ServicingScheduleService schedules,
                                  UpstreamClient upstream, com.helix.decision.repo.FacilityClosureRepository closures,
                                  ServicingClient client) {
        this.closures = closures;
        this.client = client;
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
                ServicingClient.LimitNodeDto node = null;
                String limitStatus;
                String limitStatusReason = null;
                try {
                    node = client.limitNode(ref, f.reference());
                    limitStatus = node == null || node.status() == null ? "NOT_STATED" : node.status();
                    if (node == null || node.status() == null) limitStatusReason = "limit-service answered no status";
                } catch (ApiException e) {
                    boolean none = e.getMessage() != null && e.getMessage().startsWith("LIMIT_NODE_NOT_FOUND");
                    limitStatus = none ? "NO_LIMIT_NODE" : "NOT_STATED";
                    limitStatusReason = e.getMessage();
                }
                boolean limitClosed = node != null && "CLOSED".equals(node.status());
                m.put("servicingStatus", c != null ? ("APPROVED".equals(c.getStatus()) ? "CLOSED" : "CLOSURE_REQUESTED")
                        : limitClosed ? "LIMIT_CANCELLED" : "OPEN");
                m.put("closureRef", c == null ? null : c.getClosureRef());
                m.put("closureReason", c == null ? null : c.getReason());
                m.put("limitStatus", limitStatus);
                m.put("limitStatusReason", limitStatusReason);
                m.put("limitCancellationRef", limitClosed ? node.closureRef() : null);
                facs.add(m);
            }
        }
        out.put("facilities", facs);
        return out;
    }
}
