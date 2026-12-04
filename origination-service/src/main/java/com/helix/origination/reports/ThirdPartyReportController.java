package com.helix.origination.reports;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Third-party report intelligence (E2). Every write takes a named person in X-Actor (never defaulted). Advisory: a
 * finding moves nothing until a different person confirms it; comparisons are a read.
 */
@RestController
public class ThirdPartyReportController {

    private final ReportIntelligenceService intel;
    private final ReportComparisonService comparisons;

    public ThirdPartyReportController(ReportIntelligenceService intel, ReportComparisonService comparisons) {
        this.intel = intel;
        this.comparisons = comparisons;
    }

    @PostMapping("/api/applications/{ref}/third-party-reports")
    public Map<String, Object> analyse(@PathVariable String ref,
                                       @RequestBody(required = false) ReportIntelligenceService.AnalyseRequest body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.analyse(ref, body, actor);
    }

    @GetMapping("/api/applications/{ref}/third-party-reports")
    public List<Map<String, Object>> list(@PathVariable String ref) {
        return intel.list(ref);
    }

    @GetMapping("/api/applications/{ref}/third-party-reports/candidates")
    public Map<String, Object> candidates(@PathVariable String ref) {
        return intel.candidates(ref);
    }

    @GetMapping("/api/applications/{ref}/third-party-reports/comparisons")
    public Map<String, Object> comparisons(@PathVariable String ref, @RequestParam(required = false) Long collateralId) {
        return comparisons.compare(ref, collateralId);
    }

    @GetMapping("/api/applications/{ref}/third-party-reports/observations")
    public List<Map<String, Object>> observations(@PathVariable String ref, @RequestParam(required = false) Long collateralId) {
        return intel.observations(ref, collateralId);
    }

    @PostMapping("/api/applications/{ref}/third-party-reports/observations")
    public Map<String, Object> raise(@PathVariable String ref, @RequestBody ReportIntelligenceService.ObservationRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.raise(ref, body, actor);
    }

    @GetMapping("/api/applications/{ref}/other-lender-exposures")
    public List<Map<String, Object>> exposures(@PathVariable String ref) {
        return intel.exposures(ref);
    }

    @GetMapping("/api/third-party-reports/by-collateral/{collateralId}")
    public Map<String, Object> forCollateral(@PathVariable Long collateralId) {
        Map<String, Object> out = new java.util.LinkedHashMap<>(intel.forCollateral(collateralId));
        List<Map<String, Object>> cmp = new java.util.ArrayList<>();
        Object refs = out.get("applicationRefs");
        if (refs instanceof List<?> l) {
            for (Object ref : l) cmp.add(comparisons.compare(String.valueOf(ref), collateralId));
        }
        out.put("comparisons", cmp);
        return out;
    }

    @GetMapping("/api/third-party-reports/{id}")
    public Map<String, Object> get(@PathVariable Long id) {
        return intel.get(id);
    }

    @PostMapping("/api/third-party-reports/findings/{id}/confirm")
    public Map<String, Object> confirm(@PathVariable Long id,
                                       @RequestBody(required = false) ReportIntelligenceService.ReviewRequest body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.confirm(id, body, actor);
    }

    @PostMapping("/api/third-party-reports/findings/{id}/reject")
    public Map<String, Object> reject(@PathVariable Long id,
                                      @RequestBody(required = false) ReportIntelligenceService.ReviewRequest body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.reject(id, body, actor);
    }

    @PostMapping("/api/third-party-reports/observations/{id}/respond")
    public Map<String, Object> respond(@PathVariable Long id, @RequestBody(required = false) ReportIntelligenceService.ObservationAct body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.respond(id, body, actor);
    }

    @PostMapping("/api/third-party-reports/observations/{id}/close")
    public Map<String, Object> close(@PathVariable Long id, @RequestBody(required = false) ReportIntelligenceService.ObservationAct body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.close(id, body, actor);
    }

    @PostMapping("/api/third-party-reports/observations/{id}/send-back")
    public Map<String, Object> sendBack(@PathVariable Long id, @RequestBody(required = false) ReportIntelligenceService.ObservationAct body,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.sendBack(id, body, actor);
    }
}
