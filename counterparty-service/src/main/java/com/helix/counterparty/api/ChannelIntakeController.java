package com.helix.counterparty.api;

import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.service.ChannelIntakeService;
import com.helix.counterparty.service.ChannelIntakeService.Resolution;
import com.helix.counterparty.service.ChannelIntakeService.ResolveRequest;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Theme I (W3 lane a): the counterparty side of a channel's application intake. Both doors are on helix-auth
 * {@code ApiClientScopes.INTERNAL_ONLY} ({@code * /counterparty/api/initiation/intake/**}): no API client reaches them.
 * {@code resolve} is SERVICE-only (origination's intake); {@code adopt} is a named person's act.
 */
@RestController
@RequestMapping("/api/initiation/intake")
public class ChannelIntakeController {

    private final ChannelIntakeService intake;

    public ChannelIntakeController(ChannelIntakeService intake) {
        this.intake = intake;
    }

    @PostMapping("/resolve")
    public Resolution resolve(@RequestBody ResolveRequest req,
                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intake.resolve(req, actor);
    }

    public record AdoptRequest(String reason) {
    }

    @PostMapping("/{counterpartyId}/adopt")
    public Counterparty adopt(@PathVariable Long counterpartyId, @RequestBody(required = false) AdoptRequest req,
                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intake.adopt(counterpartyId, req == null ? null : req.reason(), actor);
    }

    /** What a person needs to know before adopting (read-only). */
    @org.springframework.web.bind.annotation.GetMapping("/{counterpartyId}/adoption")
    public Map<String, Object> adoption(@PathVariable Long counterpartyId) {
        return intake.adoption(counterpartyId);
    }
}
