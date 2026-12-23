package com.helix.decision.api;

import com.helix.decision.service.FacilityClosureService;
import com.helix.decision.service.PrintService;
import com.helix.decision.service.RepaymentScheduleEngine;
import com.helix.decision.service.RepaymentSimulatorService;
import com.helix.decision.service.ServicingScheduleService;
import com.helix.decision.service.ServicingStatusService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme Q servicing: the repayment schedule of record, the stateless simulator and the per-facility servicing status.
 * Every write takes a named person in X-Actor (400 when absent); reads and the simulator write nothing.
 */
@RestController
@RequestMapping("/api/servicing")
public class ServicingController {

    private final ServicingScheduleService schedules;
    private final RepaymentSimulatorService simulator;
    private final ServicingStatusService status;
    private final PrintService print;
    private final FacilityClosureService closures;
    private final com.helix.decision.service.SettlementQuoteService quotes;
    private final com.helix.decision.service.ServicingAmendmentService amendments;
    private final com.helix.decision.service.ReasonCodeGuard reasonCodes;

    public ServicingController(ServicingScheduleService schedules, RepaymentSimulatorService simulator,
                               ServicingStatusService status, PrintService print, FacilityClosureService closures,
                               com.helix.decision.service.SettlementQuoteService quotes,
                               com.helix.decision.service.ServicingAmendmentService amendments,
                               com.helix.decision.service.ReasonCodeGuard reasonCodes) {
        this.quotes = quotes;
        this.amendments = amendments;
        this.reasonCodes = reasonCodes;
        this.closures = closures;
        this.schedules = schedules;
        this.simulator = simulator;
        this.status = status;
        this.print = print;
    }

    public record ReasonRequest(String reason) {
    }

    // ------------------------------------------------------------------ simulator (stateless)

    @GetMapping("/simulate")
    public Map<String, Object> simulate(@RequestParam Map<String, String> params) {
        return simulationView(simulator.simulate(params));
    }

    @GetMapping("/simulate/print")
    public ResponseEntity<String> simulatePrint(@RequestParam Map<String, String> params) {
        RepaymentSimulatorService.Simulation s = simulator.simulate(params);
        Map<String, String> inputs = new LinkedHashMap<>();
        s.inputs().forEach((k, v) -> inputs.put(k, String.valueOf(v.value()) + " · " + v.source()
                + (v.note() == null ? "" : " (" + v.note() + ")")));
        RepaymentScheduleEngine.Schedule sc = s.schedule();
        Map<String, String> totals = new LinkedHashMap<>();
        totals.put("Total principal", sc.totalPrincipal().toPlainString() + " " + sc.currency());
        totals.put("Total interest", sc.totalInterest().toPlainString() + " " + sc.currency());
        totals.put("Total payment", sc.totalPayment().toPlainString() + " " + sc.currency());
        totals.put("Engine", sc.engineVersion());
        List<List<String>> rows = new ArrayList<>();
        rows.add(List.of("#", "Due date", "Opening", "Principal", "Interest", "Payment", "Closing"));
        for (RepaymentScheduleEngine.Row r : sc.rows()) {
            rows.add(List.of(String.valueOf(r.n()), r.dueDate().toString(), r.opening().toPlainString(),
                    r.principal().toPlainString(), r.interest().toPlainString(), r.payment().toPlainString(),
                    r.closing().toPlainString()));
        }
        return print.repaymentSimulation(inputs, totals, rows);
    }

    // ------------------------------------------------------------------ schedule of record

    @PostMapping("/{reference}/facilities/{facilityRef}/schedules")
    public Map<String, Object> propose(@PathVariable String reference, @PathVariable String facilityRef,
                                       @RequestBody(required = false) ServicingScheduleService.ProposeRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return schedules.propose(reference, facilityRef, req, actor);
    }

    @GetMapping("/{reference}/facilities/{facilityRef}/schedules")
    public List<Map<String, Object>> versions(@PathVariable String reference, @PathVariable String facilityRef) {
        return schedules.versions(reference, facilityRef);
    }

    @GetMapping("/{reference}/facilities/{facilityRef}/schedule-of-record")
    public Map<String, Object> ofRecord(@PathVariable String reference, @PathVariable String facilityRef) {
        return schedules.ofRecord(reference, facilityRef);
    }

    @PostMapping("/schedules/{id}/confirm")
    public Map<String, Object> confirm(@PathVariable Long id,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return schedules.confirm(id, actor);
    }

    @PostMapping("/schedules/{id}/reject")
    public Map<String, Object> reject(@PathVariable Long id, @RequestBody(required = false) ReasonRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return schedules.reject(id, req == null ? null : req.reason(), actor);
    }

    // ------------------------------------------------------------------ facility closure (A2)

    @GetMapping("/{reference}/facilities/{facilityRef}/closure-readiness")
    public Map<String, Object> closureReadiness(@PathVariable String reference, @PathVariable String facilityRef) {
        return closures.readiness(reference, facilityRef);
    }

    @PostMapping("/{reference}/facilities/{facilityRef}/closure")
    public Map<String, Object> requestClosure(@PathVariable String reference, @PathVariable String facilityRef,
                                              @RequestBody(required = false) FacilityClosureService.CloseRequest req,
                                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        return closures.request(reference, facilityRef, req, actor);
    }

    @GetMapping("/{reference}/closures")
    public List<Map<String, Object>> closuresOf(@PathVariable String reference,
                                                @RequestParam(required = false) String facilityRef) {
        return closures.list(reference, facilityRef);
    }

    @GetMapping("/closures/{id}")
    public Map<String, Object> closure(@PathVariable Long id) {
        return closures.get(id);
    }

    @PostMapping("/closures/{id}/approve")
    public Map<String, Object> approveClosure(@PathVariable Long id,
                                              @RequestBody(required = false) FacilityClosureService.DecideRequest req,
                                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        return closures.approve(id, req, actor);
    }

    @PostMapping("/closures/{id}/reject")
    public Map<String, Object> rejectClosure(@PathVariable Long id,
                                             @RequestBody(required = false) FacilityClosureService.DecideRequest req,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        return closures.reject(id, req, actor);
    }

    // ------------------------------------------------------------------ settlement quote (A3)

    @PostMapping("/{reference}/facilities/{facilityRef}/settlement-quotes")
    public Map<String, Object> quote(@PathVariable String reference, @PathVariable String facilityRef,
                                     @RequestBody(required = false)
                                     com.helix.decision.service.SettlementQuoteService.QuoteRequest req,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return quotes.quote(reference, facilityRef, req, actor);
    }

    @GetMapping("/{reference}/facilities/{facilityRef}/settlement-quotes")
    public List<Map<String, Object>> quotesOf(@PathVariable String reference, @PathVariable String facilityRef) {
        return quotes.list(reference, facilityRef);
    }

    @GetMapping("/settlement-quotes/{id}")
    public Map<String, Object> quoteById(@PathVariable Long id) {
        return quotes.read(id);
    }

    @GetMapping("/settlement-quotes/{id}/replay")
    public Map<String, Object> replayQuote(@PathVariable Long id) {
        return quotes.replay(id);
    }

    @GetMapping("/settlement-quotes/{id}/print")
    public ResponseEntity<String> printQuote(@PathVariable Long id,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        return quotes.printPage(id, actor);
    }

    // ------------------------------------------------------------------ servicing amendments (A3 / A4)

    /**
     * A servicing amendment (DEFERRAL / POSTPONEMENT / SETTLEMENT) with a governed AMENDMENT_REASON code — required
     * (400 REASON_CODE_REQUIRED) and validated before anything is written, outside the proposal's transaction.
     * Decided through the existing {@code POST /api/amendments/{id}/approve | reject}.
     */
    @PostMapping("/{reference}/facilities/{facilityRef}/amendments")
    public com.helix.decision.entity.FacilityAmendment proposeAmendment(
            @PathVariable String reference, @PathVariable String facilityRef,
            @RequestBody(required = false) com.helix.decision.service.ServicingAmendmentService.ProposeRequest req,
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        ServicingScheduleService.requireActorPublic(actor, "proposing a servicing amendment");
        if (req == null || req.reasonCode() == null || req.reasonCode().isBlank()) {
            throw com.helix.common.web.ApiException.badRequest("REASON_CODE_REQUIRED: a servicing amendment names a"
                    + " governed AMENDMENT_REASON code (reasonCode)");
        }
        List<String> code = reasonCodes.require(com.helix.common.policy.ReasonCodes.AMENDMENT,
                List.of(req.reasonCode().strip()), "the servicing amendment");
        return amendments.propose(reference, facilityRef, req, code.get(0), actor);
    }

    @GetMapping("/{reference}/facilities/{facilityRef}/amendments")
    public List<com.helix.decision.entity.FacilityAmendment> servicingAmendments(@PathVariable String reference,
                                                                                @PathVariable String facilityRef) {
        return amendments.servicingOf(reference, facilityRef);
    }

    // ------------------------------------------------------------------ status

    @GetMapping("/{reference}")
    public Map<String, Object> servicing(@PathVariable String reference) {
        return status.status(reference);
    }

    static Map<String, Object> simulationView(RepaymentSimulatorService.Simulation s) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("label", s.label());
        Map<String, Object> in = new LinkedHashMap<>();
        s.inputs().forEach((k, v) -> {
            Map<String, Object> i = new LinkedHashMap<>();
            i.put("value", v.value());
            i.put("source", v.source());
            if (v.note() != null) i.put("note", v.note());
            in.put(k, i);
        });
        out.put("inputs", in);
        RepaymentScheduleEngine.Schedule sc = s.schedule();
        out.put("engineVersion", sc.engineVersion());
        out.put("method", sc.method());
        out.put("frequency", sc.frequency());
        out.put("periodMonths", sc.periodMonths());
        out.put("principal", sc.principal());
        out.put("currency", sc.currency());
        out.put("minorUnits", sc.minorUnits());
        out.put("annualRate", sc.annualRate());
        out.put("tenorMonths", sc.tenorMonths());
        out.put("moratoriumMonths", sc.moratoriumMonths());
        out.put("firstDueDate", sc.firstDueDate().toString());
        List<Map<String, Object>> rows = new ArrayList<>();
        for (RepaymentScheduleEngine.Row r : sc.rows()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("n", r.n());
            m.put("dueDate", r.dueDate().toString());
            m.put("opening", r.opening());
            m.put("principal", r.principal());
            m.put("interest", r.interest());
            m.put("payment", r.payment());
            m.put("closing", r.closing());
            rows.add(m);
        }
        out.put("rows", rows);
        out.put("totalPrincipal", sc.totalPrincipal());
        out.put("totalInterest", sc.totalInterest());
        out.put("totalPayment", sc.totalPayment());
        return out;
    }
}
