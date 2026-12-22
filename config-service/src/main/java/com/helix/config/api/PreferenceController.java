package com.helix.config.api;

import com.helix.config.service.PreferenceService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** Theme O: the caller's own UI language ({@code GET} / {@code PUT /api/preferences/me}); no path names another actor. */
@RestController
@RequestMapping("/api/preferences")
public class PreferenceController {

    private final PreferenceService preferences;

    public PreferenceController(PreferenceService preferences) {
        this.preferences = preferences;
    }

    @GetMapping("/me")
    public Map<String, Object> me(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return preferences.me(actor);
    }

    @PutMapping("/me")
    public Map<String, Object> set(@RequestHeader(value = "X-Actor", required = false) String actor,
                                   @RequestBody(required = false) Map<String, Object> body) {
        return preferences.set(actor, body);
    }
}
