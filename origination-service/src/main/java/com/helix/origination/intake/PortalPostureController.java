package com.helix.origination.intake;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * U3a Tier 2: the bank's view of its application page. Deliberately NOT under {@code /api/intake/*}{@code /*} (a
 * channel's grantable receipt scope): {@code /api/channel-intake/**} is internal-only ({@code ApiClientScopes}).
 */
@RestController
public class PortalPostureController {

    private final PortalApplicationService portal;

    public PortalPostureController(PortalApplicationService portal) {
        this.portal = portal;
    }

    @GetMapping("/api/channel-intake/portal-posture")
    public Map<String, Object> posture(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return portal.postureFor(actor);
    }
}
