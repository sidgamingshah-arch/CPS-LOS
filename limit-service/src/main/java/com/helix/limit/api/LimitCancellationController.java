package com.helix.limit.api;

import com.helix.limit.service.LimitCancellationService;
import com.helix.limit.service.LimitCancellationService.CancelRequest;
import com.helix.limit.service.LimitCancellationService.DecideRequest;
import com.helix.limit.service.LimitCancellationService.FacilityClosureRequest;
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
 * Theme Q A2: limit cancellation. A person requests, a different person approves or rejects; decision-service's
 * facility closure uses the SERVICE-only {@code /facility-closure} door. X-Actor has no default: a missing one is 400.
 */
@RestController
@RequestMapping("/api/limits/cancellations")
public class LimitCancellationController {

    private final LimitCancellationService service;

    public LimitCancellationController(LimitCancellationService service) {
        this.service = service;
    }

    @PostMapping
    public Map<String, Object> request(@RequestBody(required = false) CancelRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.request(req, actor);
    }

    @GetMapping
    public List<Map<String, Object>> list(@RequestParam(required = false) String applicationRef) {
        return service.list(applicationRef);
    }

    @GetMapping("/{id}")
    public Map<String, Object> get(@PathVariable Long id) {
        return service.get(id);
    }

    @PostMapping("/{id}/approve")
    public Map<String, Object> approve(@PathVariable Long id, @RequestBody(required = false) DecideRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.approve(id, req, actor);
    }

    @PostMapping("/{id}/reject")
    public Map<String, Object> reject(@PathVariable Long id, @RequestBody(required = false) DecideRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.reject(id, req, actor);
    }

    /** SERVICE-only: decision-service's approved facility closure (callers on {@code helix.limit.closure.writers}). */
    @PostMapping("/facility-closure")
    public Map<String, Object> facilityClosure(@RequestBody(required = false) FacilityClosureRequest req,
                                               @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.facilityClosure(req, actor);
    }
}
