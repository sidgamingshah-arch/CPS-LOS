package com.helix.decision.charges;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * U2 lane e: a deal's charges schedule ({@code GET /{ref}}, deterministic, writes nothing) and the two-person waiver of
 * a charge. Every POST is a named person's act: X-Actor is required (400) and has no default.
 */
@RestController
@RequestMapping("/api/charges")
public class ChargesController {

    private final ChargesService service;

    public ChargesController(ChargesService service) {
        this.service = service;
    }

    @GetMapping("/{reference}")
    public Map<String, Object> read(@PathVariable String reference) {
        return service.read(reference);
    }

    @GetMapping("/{reference}/waivers")
    public List<Map<String, Object>> waivers(@PathVariable String reference) {
        return service.waiversOf(reference);
    }

    @PostMapping("/{reference}/waivers")
    public Map<String, Object> propose(@PathVariable String reference,
                                       @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.propose(reference, actor, body);
    }

    @PostMapping("/waivers/{id}/approve")
    public Map<String, Object> approve(@PathVariable Long id, @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.approve(id, actor, body);
    }

    @PostMapping("/waivers/{id}/reject")
    public Map<String, Object> reject(@PathVariable Long id, @RequestBody(required = false) Map<String, Object> body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.reject(id, actor, body);
    }
}
