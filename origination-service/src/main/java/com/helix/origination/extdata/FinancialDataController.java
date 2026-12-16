package com.helix.origination.extdata;

import com.helix.common.web.ApiException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.Map;

/** GSTN returns and Account Aggregator statements beside the spread (D3), fetched through the hub. */
@RestController
@RequestMapping("/api/external-data")
public class FinancialDataController {

    private final FinancialDataService service;

    public FinancialDataController(FinancialDataService service) {
        this.service = service;
    }

    @PostMapping("/counterparties/{counterpartyRef}/{domain}/fetch")
    public Map<String, Object> fetch(@PathVariable String counterpartyRef, @PathVariable String domain,
                                     @RequestBody(required = false) FinancialDataService.FetchRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.fetch(counterpartyRef, domain, body, actor);
    }

    @GetMapping("/counterparties/{counterpartyRef}")
    public Map<String, Object> forCounterparty(@PathVariable String counterpartyRef,
                                               @RequestParam(required = false) String asOf) {
        return service.forCounterparty(counterpartyRef, day(asOf));
    }

    @GetMapping("/freshness")
    public Map<String, Object> freshness(@RequestParam(required = false) String asOf) {
        return service.freshness(day(asOf));
    }

    @GetMapping("/records/{id}")
    public Map<String, Object> record(@PathVariable Long id) {
        return service.record(id);
    }

    private static LocalDate day(String raw) {
        if (raw == null || raw.isBlank()) return null;
        try {
            return LocalDate.parse(raw.trim());
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest("asOf must be an ISO date (yyyy-MM-dd)");
        }
    }
}
