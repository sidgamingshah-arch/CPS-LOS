package com.helix.decision.api;

import com.helix.decision.service.ShariaOpinionTestPause;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * TEST-ONLY (Theme T): arms, reads and releases {@link ShariaOpinionTestPause}. The endpoint does not exist unless
 * {@code helix.sharia.opinion-test-pause-enabled} is true (default false). A path segment starting with {@code _} is
 * closed to every API client at the gateway (helix-auth {@code ApiClientScopes}).
 */
@RestController
@RequestMapping("/api/sharia/_test/opinion-pause")
@ConditionalOnProperty(name = "helix.sharia.opinion-test-pause-enabled", havingValue = "true")
public class ShariaOpinionTestPauseController {

    private final ShariaOpinionTestPause pause;

    public ShariaOpinionTestPauseController(ShariaOpinionTestPause pause) {
        this.pause = pause;
    }

    @PostMapping
    public Map<String, Object> arm(@RequestParam String reference) {
        return pause.arm(reference);
    }

    @GetMapping
    public Map<String, Object> state(@RequestParam String reference) {
        return pause.state(reference);
    }

    @PostMapping("/release")
    public Map<String, Object> release(@RequestParam String reference) {
        return pause.release(reference);
    }
}
