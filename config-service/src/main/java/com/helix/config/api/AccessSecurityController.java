package com.helix.config.api;

import com.helix.config.security.AccessReportService;
import com.helix.config.security.ApiClientService;
import com.helix.config.security.ClientOrigin;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Theme R: the API client registry's acts and the user access and activity report.
 *
 * <ul>
 *   <li>{@code GET /api/api-clients} — every registered client, its state (AWAITING_SECRET / ACTIVE / EXPIRED /
 *       REVOKED), scopes, tier, owner, last token; never a secret or its hash (access-report-read).</li>
 *   <li>{@code POST /api/api-clients/{clientId}/secret} — the named OWNER receives the secret, once.</li>
 *   <li>{@code POST /api/api-clients/{clientId}/revoke {reason}} — api-client-revoke or the owner; at once.</li>
 *   <li>{@code GET /api/access-report?sinceDays=} — who holds which roles, last sign-in, lock, acts per service.</li>
 * </ul>
 * <p>Registration itself is the {@code API_CLIENT} master ({@code POST /api/masters/API_CLIENT}).</p>
 */
@RestController
public class AccessSecurityController {

    private final ApiClientService clients;
    private final AccessReportService report;

    public AccessSecurityController(ApiClientService clients, AccessReportService report) {
        this.clients = clients;
        this.report = report;
    }

    @GetMapping("/api/api-clients")
    public Map<String, Object> list(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return clients.list(actor);
    }

    @PostMapping("/api/api-clients/{clientId}/secret")
    public ResponseEntity<Map<String, Object>> issueSecret(@PathVariable String clientId,
                                                           @RequestHeader(value = "X-Actor", required = false) String actor,
                                                           HttpServletRequest http) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(clients.issueSecret(clientId, actor, ClientOrigin.of(http)));
    }

    public record RevokeClientRequest(String reason) {
    }

    @PostMapping("/api/api-clients/{clientId}/revoke")
    public Map<String, Object> revoke(@PathVariable String clientId, @RequestBody(required = false) RevokeClientRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor,
                                      HttpServletRequest http) {
        return clients.revoke(clientId, actor, req == null ? null : req.reason(), ClientOrigin.of(http));
    }

    @GetMapping("/api/access-report")
    public Map<String, Object> accessReport(@RequestHeader(value = "X-Actor", required = false) String actor,
                                            @RequestParam(required = false) Integer sinceDays) {
        return report.report(actor, sinceDays);
    }
}
