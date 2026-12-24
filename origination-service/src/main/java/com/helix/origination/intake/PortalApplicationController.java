package com.helix.origination.intake;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * U3a: the bank's own application page's anonymous doors (the first-party channel PORTAL). Every path is LITERAL, so it
 * outranks helix-common {@code PortalController}'s {@code /api/portal/{token}} patterns, and none ends in a GET
 * {@code /captcha}, {@code /respond} or {@code /documents}. The tracking code travels only in the body; the check
 * answer in {@code X-Captcha-Token}. No door reads X-Actor or a bearer.
 * <ul>
 *   <li>{@code GET /api/portal/applications/form} — the form's facts;</li>
 *   <li>{@code POST /api/portal/applications/captcha} {@code {token}} — a check question for the tracking code;</li>
 *   <li>{@code POST /api/portal/applications} — the application (closed body);</li>
 *   <li>{@code POST /api/portal/applications/status} {@code {token}} — the applicant's view;</li>
 *   <li>{@code POST /api/portal/applications/more-documents} {@code {token, documents}} — a missing document, later.</li>
 * </ul>
 */
@RestController
public class PortalApplicationController {

    private final PortalApplicationService portal;

    public PortalApplicationController(PortalApplicationService portal) {
        this.portal = portal;
    }

    @GetMapping("/api/portal/applications/form")
    public Map<String, Object> form() {
        return portal.form();
    }

    @PostMapping("/api/portal/applications/captcha")
    public Map<String, Object> captcha(@RequestBody(required = false) JsonNode body) {
        return portal.captcha(body);
    }

    @PostMapping("/api/portal/applications")
    public Map<String, Object> submit(@RequestBody(required = false) JsonNode body,
                                      @RequestHeader(value = "X-Captcha-Token", required = false) String captcha) {
        return portal.submit(body, captcha);
    }

    @PostMapping("/api/portal/applications/more-documents")
    public Map<String, Object> moreDocuments(@RequestBody(required = false) JsonNode body,
                                             @RequestHeader(value = "X-Captcha-Token", required = false) String captcha) {
        return portal.moreDocuments(body, captcha);
    }

    @PostMapping("/api/portal/applications/status")
    public Map<String, Object> status(@RequestBody(required = false) JsonNode body) {
        return portal.status(body);
    }
}
