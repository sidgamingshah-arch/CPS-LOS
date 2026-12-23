package com.helix.config.api;

import com.helix.config.service.LanguageDefaultSwitchService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Theme O week 4: the default-language switch ({@code /api/languages/default-switch}) — request, approve, reject, list.
 * Every write is a named person holding {@code language-default-switch}; the approver and rejecter are never the
 * requester. See {@link LanguageDefaultSwitchService}.
 */
@RestController
@RequestMapping("/api/languages/default-switch")
public class LanguageDefaultSwitchController {

    private final LanguageDefaultSwitchService switches;

    public LanguageDefaultSwitchController(LanguageDefaultSwitchService switches) {
        this.switches = switches;
    }

    @GetMapping
    public Map<String, Object> list() {
        return switches.list();
    }

    @PostMapping
    public Map<String, Object> request(@RequestHeader(value = "X-Actor", required = false) String actor,
                                       @RequestBody(required = false) Map<String, Object> body) {
        return switches.request(actor, body);
    }

    @PostMapping("/{id}/approve")
    public Map<String, Object> approve(@PathVariable long id,
                                       @RequestHeader(value = "X-Actor", required = false) String actor,
                                       @RequestBody(required = false) Map<String, Object> body) {
        return switches.approve(id, actor, body);
    }

    @PostMapping("/{id}/reject")
    public Map<String, Object> reject(@PathVariable long id,
                                      @RequestHeader(value = "X-Actor", required = false) String actor,
                                      @RequestBody(required = false) Map<String, Object> body) {
        return switches.reject(id, actor, body);
    }
}
