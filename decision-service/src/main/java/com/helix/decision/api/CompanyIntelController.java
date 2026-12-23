package com.helix.decision.api;

import com.helix.decision.service.CompanyIntelService;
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
 * Company and industry intelligence (F3): the company profile per counterparty and the industry view per sector,
 * assembled from what Helix holds (each figure quoted from its owning read; NOT_STATED where Helix holds nothing), and
 * the advisory narrative drafted only from those facts, reviewed by a named person who did not request it. X-Actor
 * required (400 without). Nothing here moves a figure, a rating or a status.
 */
@RestController
@RequestMapping("/api/company-intel")
public class CompanyIntelController {

    private final CompanyIntelService intel;

    public CompanyIntelController(CompanyIntelService intel) {
        this.intel = intel;
    }

    @GetMapping("/industry/{sector}")
    public Map<String, Object> industry(@PathVariable String sector,
                                        @RequestParam(required = false) String jurisdiction,
                                        @RequestParam(required = false) String segment,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.industry(sector, jurisdiction, segment, actor);
    }

    @GetMapping("/{counterpartyRef}")
    public Map<String, Object> profile(@PathVariable String counterpartyRef,
                                       @RequestParam(required = false) String asOf,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.profile(counterpartyRef, actor, asOf);
    }

    @PostMapping("/{counterpartyRef}/narrative")
    public Map<String, Object> narrative(@PathVariable String counterpartyRef,
                                         @RequestParam(defaultValue = "true") boolean includeIndustry,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.narrative(counterpartyRef, includeIndustry, actor);
    }

    @GetMapping("/{counterpartyRef}/narratives")
    public List<Map<String, Object>> narratives(@PathVariable String counterpartyRef,
                                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.narratives(counterpartyRef, actor);
    }

    public record ReviewRequest(String decision, String note) {
    }

    @PostMapping("/narratives/{id}/review")
    public Map<String, Object> review(@PathVariable Long id, @RequestBody ReviewRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intel.review(id, req == null ? null : req.decision(), req == null ? null : req.note(), actor);
    }
}
