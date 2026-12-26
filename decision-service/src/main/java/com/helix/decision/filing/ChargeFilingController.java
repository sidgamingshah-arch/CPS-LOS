package com.helix.decision.filing;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * U4 lane a: the charge filing outbox's doors. Every act is a named person's (X-Actor required, no default); the
 * outbox's posts are the sweep's ({@code charge-filing-sweep}), never a door here.
 */
@RestController
@RequestMapping("/api/charge-filings")
public class ChargeFilingController {

    private final ChargeFilingService service;

    public ChargeFilingController(ChargeFilingService service) {
        this.service = service;
    }

    @PostMapping
    public Map<String, Object> prepare(@RequestBody(required = false) ChargeFilingService.PrepareRequest body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.prepare(body, actor);
    }

    @GetMapping
    public List<Map<String, Object>> list(@RequestParam(required = false) String applicationRef,
                                          @RequestParam(required = false) String status,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.list(actor, applicationRef, status);
    }

    @GetMapping("/coverage")
    public Map<String, Object> coverage(@RequestParam(required = false) String applicationRef,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.coverage(actor, applicationRef);
    }

    @GetMapping("/required/{applicationRef}")
    public Map<String, Object> required(@PathVariable String applicationRef,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.required(actor, applicationRef);
    }

    @GetMapping("/{reference}")
    public Map<String, Object> get(@PathVariable String reference,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.get(reference, actor);
    }

    @PostMapping("/{reference}/approve")
    public Map<String, Object> approve(@PathVariable String reference,
                                       @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.approve(reference, actor, reason(body));
    }

    @PostMapping("/{reference}/reject")
    public Map<String, Object> reject(@PathVariable String reference,
                                      @RequestBody(required = false) Map<String, Object> body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.reject(reference, actor, reason(body));
    }

    @PostMapping("/{reference}/withdraw")
    public Map<String, Object> withdraw(@PathVariable String reference,
                                        @RequestBody(required = false) Map<String, Object> body,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.withdraw(reference, actor, reason(body));
    }

    @PostMapping("/{reference}/requeue")
    public Map<String, Object> requeue(@PathVariable String reference,
                                       @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.requeue(reference, actor, reason(body));
    }

    private static String reason(Map<String, Object> body) {
        Object r = body == null ? null : body.get("reason");
        return r == null ? null : String.valueOf(r);
    }
}
