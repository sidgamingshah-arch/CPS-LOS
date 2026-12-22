package com.helix.decision.service;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * TEST-ONLY (BDB H.5): makes the kill-switch read fail as an outage, so a suite can prove an unreadable
 * AUTO_DECISION_CONTROL REFERs; and (week 3) refuses one override / appeal route after its workflow reopen. The endpoint does not exist unless {@code helix.auto-decision.control.test-fault-enabled}
 * is true (default false; scripts/run-all.sh enables it for the local stack only).
 */
@RestController
@RequestMapping("/api/auto-decision/control/_test")
@ConditionalOnProperty(name = "helix.auto-decision.control.test-fault-enabled", havingValue = "true")
public class AutoDecisionControlTestController {

    private final AutoDecisionControlService control;
    private final AutoDecisionReversalService reversals;

    public AutoDecisionControlTestController(AutoDecisionControlService control, AutoDecisionReversalService reversals) {
        this.control = control;
        this.reversals = reversals;
    }

    @PostMapping("/simulate-unreadable")
    public Map<String, Object> simulate(@RequestParam boolean on) {
        control.setSimulateUnreadable(on);
        return Map.of("simulateUnreadable", control.isSimulateUnreadable(), "testOnly", true);
    }

    /**
     * Review b-correctness-2: the NEXT override / appeal route of {@code reference} is refused after the workflow reopen
     * (once), so a suite can prove a failed reversal leaves the lifecycle where the automated decision left it.
     */
    @PostMapping("/reversal-route-fault")
    public Map<String, Object> reversalRouteFault(@RequestParam String reference) {
        return Map.of("armed", reversals.armTestRouteFault(reference), "reference", reference, "testOnly", true);
    }
}
