package com.helix.origination.api;

import com.helix.origination.service.GuaranteeCoverService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * U4 lane c: a governed guarantee scheme's cover on a facility, proposed by one person from a served document and
 * confirmed by another, recorded beside collateral. X-Actor is required (400) on every write, never defaulted.
 */
@RestController
@RequestMapping("/api/applications/{reference}")
public class GuaranteeCoverController {

    private final GuaranteeCoverService covers;

    public GuaranteeCoverController(GuaranteeCoverService covers) {
        this.covers = covers;
    }

    @PostMapping("/facilities/{facilityId}/guarantee-covers")
    public Map<String, Object> propose(@PathVariable String reference, @PathVariable Long facilityId,
                                       @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return covers.propose(reference, facilityId, body, actor);
    }

    @PostMapping("/facilities/{facilityId}/guarantee-covers/{coverId}/confirm")
    public Map<String, Object> confirm(@PathVariable String reference, @PathVariable Long facilityId,
                                       @PathVariable Long coverId,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return covers.confirm(reference, facilityId, coverId, actor);
    }

    @PostMapping("/facilities/{facilityId}/guarantee-covers/{coverId}/withdraw")
    public Map<String, Object> withdraw(@PathVariable String reference, @PathVariable Long facilityId,
                                        @PathVariable Long coverId,
                                        @RequestBody(required = false) Map<String, Object> body,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return covers.withdraw(reference, facilityId, coverId, body, actor);
    }

    @GetMapping("/facilities/{facilityId}/guarantee-covers")
    public Map<String, Object> facility(@PathVariable String reference, @PathVariable Long facilityId) {
        return covers.forFacility(reference, facilityId);
    }

    /** The deal's covers of record (risk's LGD read under a pack that declares guarantee_cover, decision's charges). */
    @GetMapping("/guarantee-covers")
    public Map<String, Object> deal(@PathVariable String reference) {
        return covers.forDeal(reference);
    }
}
