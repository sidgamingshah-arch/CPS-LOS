package com.helix.origination.reports;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * U4 lane c: third-party report requests assigned to an agency empanelled on the request date. X-Actor is required
 * (400) on every write, never defaulted. The paths are distinct from every E2 route ({@code /third-party-reports/**}).
 */
@RestController
public class ReportRequestController {

    private final ReportRequestService requests;

    public ReportRequestController(ReportRequestService requests) {
        this.requests = requests;
    }

    @PostMapping("/api/applications/{ref}/report-requests")
    public Map<String, Object> request(@PathVariable String ref, @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return requests.request(ref, body, actor);
    }

    @GetMapping("/api/applications/{ref}/report-requests")
    public Map<String, Object> list(@PathVariable String ref) {
        return requests.list(ref);
    }

    /** A deterministic, read-only proposal of the next agency (never applied: a person still requests). */
    @GetMapping("/api/applications/{ref}/report-requests/next-agency")
    public Map<String, Object> nextAgency(@PathVariable String ref, @RequestParam(required = false) String reportKind,
                                          @RequestParam(required = false) Long collateralId) {
        return requests.nextAgency(ref, reportKind, collateralId);
    }

    @GetMapping("/api/report-requests/{id}")
    public Map<String, Object> get(@PathVariable Long id) {
        return requests.get(id);
    }

    @PostMapping("/api/report-requests/{id}/cancel")
    public Map<String, Object> cancel(@PathVariable Long id, @RequestBody(required = false) Map<String, Object> body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return requests.cancel(id, body, actor);
    }
}
