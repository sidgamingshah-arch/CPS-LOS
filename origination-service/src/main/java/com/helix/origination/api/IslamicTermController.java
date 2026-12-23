package com.helix.origination.api;

import com.helix.origination.service.IslamicTermService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Theme T6: a Musharaka facility's profit-sharing ratio, entered from a served document and confirmed by a second
 * person. X-Actor is required (400) on both writes, never defaulted.
 */
@RestController
@RequestMapping("/api/applications/{reference}")
public class IslamicTermController {

    private final IslamicTermService terms;

    public IslamicTermController(IslamicTermService terms) {
        this.terms = terms;
    }

    @PostMapping("/facilities/{facilityId}/islamic-terms")
    public Map<String, Object> enter(@PathVariable String reference, @PathVariable Long facilityId,
                                     @RequestBody(required = false) Map<String, Object> body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return terms.enter(reference, facilityId, body, actor);
    }

    @PostMapping("/facilities/{facilityId}/islamic-terms/{termId}/confirm")
    public Map<String, Object> confirm(@PathVariable String reference, @PathVariable Long facilityId,
                                       @PathVariable Long termId,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return terms.confirm(reference, facilityId, termId, actor);
    }

    @GetMapping("/facilities/{facilityId}/islamic-terms")
    public Map<String, Object> facility(@PathVariable String reference, @PathVariable Long facilityId) {
        return terms.forFacility(reference, facilityId);
    }

    /** The deal's confirmed terms of record (risk's Musharaka pricing and decision's Sharia fingerprint read this). */
    @GetMapping("/islamic-terms")
    public Map<String, Object> deal(@PathVariable String reference) {
        return terms.forDeal(reference);
    }
}
