package com.helix.counterparty.api;

import com.helix.counterparty.service.DataProtectionHubService;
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
 * The data-protection hub (G3): overview, masking, consents, retention sweeps (preview → approve / reject) and the
 * data-subject request register (register, assign, export, erasure assessment / propose / approve, complete). Every
 * write needs a named person in X-Actor (400 otherwise); the checker of a sweep or an erasure is never its maker (403).
 */
@RestController
@RequestMapping("/api/privacy")
public class DataProtectionHubController {

    private final DataProtectionHubService hub;

    public DataProtectionHubController(DataProtectionHubService hub) {
        this.hub = hub;
    }

    public record SweepRequest(String asOf, String note, String subjectRef) {
    }

    public record NoteRequest(String note) {
    }

    public record AssignRequest(String handler) {
    }

    public record CompleteRequest(String outcome, String note) {
    }

    @GetMapping("/overview")
    public Map<String, Object> overview() {
        return hub.overview();
    }

    @GetMapping("/masking")
    public Map<String, Object> masking(@RequestParam(required = false) String actor,
                                       @RequestHeader(value = "X-Actor", required = false) String header) {
        return hub.masking(actor == null || actor.isBlank() ? header : actor);
    }

    @GetMapping("/consents")
    public List<Map<String, Object>> consents(@RequestParam(required = false) String subjectRef) {
        return hub.consents(subjectRef);
    }

    @GetMapping("/sweeps")
    public List<Map<String, Object>> sweeps() {
        return hub.listSweeps();
    }

    @GetMapping("/sweeps/{id}")
    public Map<String, Object> sweep(@PathVariable Long id) {
        return hub.sweep(id);
    }

    @PostMapping("/sweeps")
    public Map<String, Object> requestSweep(@RequestBody(required = false) SweepRequest req,
                                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.requestSweep(req == null ? null : req.asOf(), req == null ? null : req.note(),
                req == null ? null : req.subjectRef(), actor);
    }

    @PostMapping("/sweeps/{id}/approve")
    public Map<String, Object> approveSweep(@PathVariable Long id, @RequestBody(required = false) NoteRequest req,
                                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.decideSweep(id, true, req == null ? null : req.note(), actor);
    }

    @PostMapping("/sweeps/{id}/reject")
    public Map<String, Object> rejectSweep(@PathVariable Long id, @RequestBody(required = false) NoteRequest req,
                                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.decideSweep(id, false, req == null ? null : req.note(), actor);
    }

    @GetMapping("/requests")
    public List<Map<String, Object>> requests() {
        return hub.listRequests();
    }

    @GetMapping("/requests/{id}")
    public Map<String, Object> request(@PathVariable Long id) {
        return hub.request(id);
    }

    @PostMapping("/requests")
    public Map<String, Object> register(@RequestBody(required = false) DataProtectionHubService.RegisterRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.register(req, actor);
    }

    @PostMapping("/requests/{id}/assign")
    public Map<String, Object> assign(@PathVariable Long id, @RequestBody(required = false) AssignRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.assign(id, req == null ? null : req.handler(), actor);
    }

    @GetMapping("/requests/{id}/export")
    public Map<String, Object> export(@PathVariable Long id, @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.export(id, actor);
    }

    @GetMapping("/requests/{id}/erasure-assessment")
    public Map<String, Object> erasureAssessment(@PathVariable Long id) {
        return hub.erasureAssessment(id);
    }

    @PostMapping("/requests/{id}/erasure")
    public Map<String, Object> proposeErasure(@PathVariable Long id,
                                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.proposeErasure(id, actor);
    }

    @PostMapping("/requests/{id}/erasure/approve")
    public Map<String, Object> approveErasure(@PathVariable Long id, @RequestBody(required = false) NoteRequest req,
                                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.approveErasure(id, req == null ? null : req.note(), actor);
    }

    @PostMapping("/requests/{id}/complete")
    public Map<String, Object> complete(@PathVariable Long id, @RequestBody(required = false) CompleteRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return hub.complete(id, req == null ? null : req.outcome(), req == null ? null : req.note(), actor);
    }
}
