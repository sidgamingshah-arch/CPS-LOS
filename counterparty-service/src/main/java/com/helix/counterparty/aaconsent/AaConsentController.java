package com.helix.counterparty.aaconsent;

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
 * Week U3 (lane d): the Account Aggregator consent register, through the gateway's existing {@code /counterparty} route.
 * <ul>
 *   <li>{@code POST /api/aa-consents} — register (a person holding aa-consent-manage).</li>
 *   <li>{@code POST /api/aa-consents/{ref}/pause|resume|revoke} — {reason}; append-only events.</li>
 *   <li>{@code GET /api/aa-consents?counterpartyRef=&status=} and {@code GET /api/aa-consents/{ref}} — a person holding
 *       external-data-fetch or aa-consent-manage; never the clear customer handle.</li>
 * </ul>
 * X-Actor is required on every call (400), with no default.
 */
@RestController
@RequestMapping("/api/aa-consents")
public class AaConsentController {

    private final AaConsentService service;

    public AaConsentController(AaConsentService service) {
        this.service = service;
    }

    @PostMapping
    public Map<String, Object> register(@RequestBody(required = false) AaConsentService.RegisterRequest body,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.register(body, actor);
    }

    @PostMapping("/{ref}/pause")
    public Map<String, Object> pause(@PathVariable String ref,
                                     @RequestBody(required = false) AaConsentService.ReasonRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.pause(ref, body, actor);
    }

    @PostMapping("/{ref}/resume")
    public Map<String, Object> resume(@PathVariable String ref,
                                      @RequestBody(required = false) AaConsentService.ReasonRequest body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.resume(ref, body, actor);
    }

    @PostMapping("/{ref}/revoke")
    public Map<String, Object> revoke(@PathVariable String ref,
                                      @RequestBody(required = false) AaConsentService.ReasonRequest body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.revoke(ref, body, actor);
    }

    @GetMapping
    public List<Map<String, Object>> list(@RequestParam(required = false) String counterpartyRef,
                                          @RequestParam(required = false) String status,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.list(counterpartyRef, status, actor);
    }

    @GetMapping("/{ref}")
    public Map<String, Object> read(@PathVariable String ref,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.read(ref, actor);
    }
}
