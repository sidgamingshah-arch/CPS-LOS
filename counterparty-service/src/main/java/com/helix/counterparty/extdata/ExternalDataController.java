package com.helix.counterparty.extdata;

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
import java.util.List;
import java.util.Map;

/**
 * The external data connector hub (roadmap D3). Writes need a named person in X-Actor (never defaulted).
 *
 * <ul>
 *   <li>{@code POST /api/external-data/counterparties/{id}/{domain}/fetch} — fetch and land MCA / CIBIL / CRILC /
 *       LITIGATION / RATING / NEWS ({@code {providerCode?, force?, applicationRef?}}).</li>
 *   <li>{@code POST /api/external-data/retrieve} — origination-service's call for GSTN / AA (it lands them).</li>
 *   <li>{@code POST /api/external-data/quota/overrides} — extra calls for a provider's current period, with a reason.</li>
 *   <li>Reads: providers, routing, usage, freshness, calls, records, the counterparty panel and its history.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/external-data")
public class ExternalDataController {

    private final ExternalDataHub hub;
    private final ExternalDataViews views;

    public ExternalDataController(ExternalDataHub hub, ExternalDataViews views) {
        this.hub = hub;
        this.views = views;
    }

    public record OverrideRequest(String providerCode, Integer extraCalls, String reason) {
    }

    @PostMapping("/counterparties/{id}/{domain}/fetch")
    public Map<String, Object> fetch(@PathVariable Long id, @PathVariable String domain,
                                     @RequestBody(required = false) ExternalDataHub.FetchRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.fetch(id, domain, body, actor);
    }

    public record RealtimeScreeningRequest(String domain, String providerCode, String applicationRef,
                                           Map<String, String> identifiers) {
    }

    /** Theme U: a real-time screening request through the hub (a named person; never served from a stored record). */
    @PostMapping("/counterparties/{id}/screening/realtime")
    public Map<String, Object> realtimeScreening(@PathVariable Long id,
                                                 @RequestBody(required = false) RealtimeScreeningRequest body,
                                                 @RequestHeader(value = "X-Actor", required = false) String actor) {
        RealtimeScreeningRequest r = body == null ? new RealtimeScreeningRequest(null, null, null, null) : body;
        return hub.realtimeScreening(id, r.domain(), r.providerCode(), r.applicationRef(), r.identifiers(), actor);
    }

    /** Theme U: the current landed record of a domain as a fact of record (risk-service's BUREAU scorecard inputs). */
    @GetMapping("/facts")
    public Map<String, Object> facts(@RequestParam String counterpartyRef, @RequestParam String domain) {
        return hub.factsOfRecord(counterpartyRef, domain);
    }

    @PostMapping("/retrieve")
    public Map<String, Object> retrieve(@RequestBody ExternalDataHub.RetrieveRequest body,
                                        @RequestHeader(value = "X-Actor", required = false) String actor,
                                        @RequestHeader(value = "X-Caller-Service", required = false) String caller) {
        return hub.retrieve(body, actor, caller);
    }

    @PostMapping("/quota/overrides")
    public Map<String, Object> grant(@RequestBody OverrideRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (body == null) throw ApiException.badRequest("a body {providerCode, extraCalls, reason} is required");
        return hub.grantOverride(body.providerCode(), body.extraCalls(), body.reason(), actor);
    }

    @GetMapping("/quota/overrides")
    public List<Map<String, Object>> overrides() {
        return hub.overrideViews();
    }

    @GetMapping("/domains")
    public List<Map<String, Object>> domains() {
        return views.domains();
    }

    /** U3 lane e: the closed catalogue of provider wire mappings (read-only; a provider record selects one by code). */
    @GetMapping("/wire-mappings")
    public List<Map<String, Object>> wireMappings() {
        return com.helix.common.ingest.wire.ExternalDataWires.describe();
    }

    @GetMapping("/providers")
    public List<Map<String, Object>> providers() {
        return views.providers();
    }

    @GetMapping("/routing")
    public List<Map<String, Object>> routing() {
        return views.routing();
    }

    @GetMapping("/usage")
    public Map<String, Object> usage() {
        return views.usage();
    }

    @GetMapping("/freshness")
    public Map<String, Object> freshness(@RequestParam(required = false) String asOf) {
        return views.freshness(day(asOf));
    }

    @GetMapping("/calls")
    public List<Map<String, Object>> calls(@RequestParam(required = false) String providerCode,
                                           @RequestParam(required = false) String counterpartyRef) {
        return views.calls(providerCode, counterpartyRef);
    }

    @GetMapping("/records/{id}")
    public Map<String, Object> record(@PathVariable Long id) {
        return views.record(id);
    }

    @GetMapping("/counterparties/{id}")
    public Map<String, Object> counterparty(@PathVariable Long id, @RequestParam(required = false) String asOf) {
        return views.counterparty(id, day(asOf));
    }

    @GetMapping("/counterparties/{id}/history")
    public List<Map<String, Object>> history(@PathVariable Long id, @RequestParam(required = false) String domain) {
        return views.history(id, domain);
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
