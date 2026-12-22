package com.helix.decision.api;

import com.helix.decision.service.ShariaReviewService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Theme T: the Sharia-board review of an Islamic deal. {@code GET /{ref}} is the one verdict the UI renders and routing
 * shares (NOT_APPLICABLE · NOT_CONVENED · IN_REVIEW · APPROVED · REJECTED · STALE); {@code convene} and
 * {@code opinions} are named people's acts (X-Actor required, 400). Each act answers with the verdict read afterwards,
 * or, when that read fails, NOT_STATED with the act as recorded (never a refusal of a recorded act). Nothing here moves
 * a figure or a decision.
 */
@RestController
@RequestMapping("/api/sharia")
public class ShariaController {

    private final ShariaReviewService sharia;

    public ShariaController(ShariaReviewService sharia) {
        this.sharia = sharia;
    }

    public record ConveneRequest(String note) {
    }

    public record OpinionRequest(String outcome, String rationale, List<String> conditions) {
    }

    @GetMapping("/{reference}")
    public Map<String, Object> verdict(@PathVariable String reference) {
        return sharia.verdict(reference);
    }

    @PostMapping("/{reference}/convene")
    public Map<String, Object> convene(@PathVariable String reference,
                                       @RequestBody(required = false) ConveneRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return sharia.convene(reference, req == null ? null : req.note(), actor);
    }

    @PostMapping("/{reference}/opinions")
    public Map<String, Object> opinion(@PathVariable String reference,
                                       @RequestBody(required = false) OpinionRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return sharia.opinion(reference, req == null ? null : req.outcome(), req == null ? null : req.rationale(),
                req == null ? null : req.conditions(), actor);
    }
}
