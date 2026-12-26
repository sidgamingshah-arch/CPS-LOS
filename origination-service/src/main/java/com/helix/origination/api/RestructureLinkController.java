package com.helix.origination.api;

import com.helix.origination.service.RestructureLinkService;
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

/** Theme Q A5: restructure links ({@link RestructureLinkService}). */
@RestController
@RequestMapping("/api")
public class RestructureLinkController {

    private final RestructureLinkService links;

    public RestructureLinkController(RestructureLinkService links) {
        this.links = links;
    }

    @PostMapping("/applications/{reference}/facilities/{facilityRef}/restructure-links")
    public Map<String, Object> create(@PathVariable String reference, @PathVariable String facilityRef,
                                      @RequestBody(required = false) RestructureLinkService.LinkRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return links.create(reference, facilityRef, req, actor);
    }

    @GetMapping("/applications/{reference}/restructure-links")
    public List<Map<String, Object>> list(@PathVariable String reference) {
        return links.list(reference);
    }

    @PostMapping("/restructure-links/{id}/withdraw")
    public Map<String, Object> withdraw(@PathVariable Long id,
                                        @RequestBody(required = false) RestructureLinkService.WithdrawRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return links.withdraw(id, req, actor);
    }

    @GetMapping("/restructure-links/closing")
    public Map<String, Object> closing(@RequestParam(required = false) String applicationReference,
                                       @RequestParam(required = false) String facilityRef) {
        return links.closing(applicationReference, facilityRef);
    }
}
