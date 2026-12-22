package com.helix.decision.api;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.decision.service.ChannelDecisionService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * BDB H.7: a channel's instant decision.
 * <ul>
 *   <li>{@code POST /api/channel-decisions/{ref}} and {@code GET /api/channel-decisions/{ref}} — the channel's (an API
 *       client's scope);</li>
 *   <li>{@code GET /api/channel-decisions/{ref}/readiness} and {@code .../record} — a bank person's (channel-intake-review),
 *       on helix-auth {@code ApiClientScopes.INTERNAL_ONLY}.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/channel-decisions")
public class ChannelDecisionController {

    /** Test-only (honoured only with helix.decision.channel.test-budget-override-enabled): a budget to measure against. */
    public static final String TEST_BUDGET_HEADER = "X-Helix-Test-Budget-Ms";
    /**
     * Test-only, under the same switch: hold the request this many ms (capped) before its readiness is read, so a suite
     * puts it deterministically in the window between its first decision-of-record read and the readiness read.
     */
    public static final String TEST_HOLD_HEADER = "X-Helix-Test-Hold-Ms";
    /**
     * Test-only, under the same switch: hold the request this many ms (capped) right after it got its application's
     * gate, so a suite keeps the gate held while a second request arrives (review fix a-r3-3).
     */
    public static final String TEST_GATE_HOLD_HEADER = "X-Helix-Test-Gate-Hold-Ms";

    private final ChannelDecisionService channel;

    public ChannelDecisionController(ChannelDecisionService channel) {
        this.channel = channel;
    }

    @PostMapping("/{reference}")
    public ResponseEntity<Map<String, Object>> request(@PathVariable String reference,
                                                       @RequestBody(required = false) JsonNode body,
                                                       @RequestHeader(value = "X-Actor", required = false) String actor,
                                                       @RequestHeader(value = TEST_BUDGET_HEADER, required = false)
                                                       Long testBudgetMs,
                                                       @RequestHeader(value = TEST_HOLD_HEADER, required = false)
                                                       Long testHoldMs,
                                                       @RequestHeader(value = TEST_GATE_HOLD_HEADER, required = false)
                                                       Long testGateHoldMs) {
        ChannelDecisionService.Answer a = channel.request(reference, body, actor, testBudgetMs, testHoldMs,
                testGateHoldMs);
        return ResponseEntity.status(a.status()).body(a.body());
    }

    @GetMapping("/{reference}")
    public Map<String, Object> status(@PathVariable String reference,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return channel.status(reference, actor);
    }

    @GetMapping("/{reference}/readiness")
    public Map<String, Object> readiness(@PathVariable String reference,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return channel.readinessView(reference, actor);
    }

    @GetMapping("/{reference}/record")
    public Map<String, Object> record(@PathVariable String reference,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return channel.recordView(reference, actor);
    }
}
