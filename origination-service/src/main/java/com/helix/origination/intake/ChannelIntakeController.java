package com.helix.origination.intake;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme I (W3 lane a): the channel intake's doors.
 * <ul>
 *   <li>{@code POST /api/intake/applications} — the channel's intake (an API client's scope);</li>
 *   <li>{@code GET /api/intake/{channel}/{externalRef}} — the channel's receipt (an API client's scope);</li>
 *   <li>{@code GET /api/intake} — the bank's register (person-only, {@code channel-intake-review}; INTERNAL_ONLY);</li>
 *   <li>{@code GET /api/applications/{ref}/intake} — the bank's documents verdict (person-only; deliberately NOT under
 *       {@code /api/intake/*}/*, which the channel's receipt scope reaches);</li>
 *   <li>{@code GET /api/applications/{ref}/channel-duplicates} — the cross-channel duplicates (person-only);</li>
 *   <li>{@code POST /api/applications/{ref}/intake/documents/{id}/type} — a bank person corrects a channel document's
 *       type with a reason (person-only, {@code channel-intake-review}; INTERNAL_ONLY).</li>
 * </ul>
 */
@RestController
public class ChannelIntakeController {

    private final ChannelIntakeService intake;

    public ChannelIntakeController(ChannelIntakeService intake) {
        this.intake = intake;
    }

    @PostMapping("/api/intake/applications")
    public Map<String, Object> submit(@RequestBody(required = false) JsonNode body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        ChannelIntakeService.IntakeAnswer a = intake.intake(body, actor);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("result", a.result());
        out.put("channelView", a.channelView());
        out.put("duplicate", a.result().duplicate());
        out.put("payloadDiffers", a.payloadDiffers());
        return out;
    }

    @GetMapping("/api/intake/{channel}/{externalRef}")
    public Map<String, Object> receipt(@PathVariable String channel, @PathVariable String externalRef,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intake.receipt(channel, externalRef, actor);
    }

    @GetMapping("/api/intake")
    public List<Map<String, Object>> register(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return intake.register(actor);
    }

    @GetMapping("/api/applications/{reference}/intake")
    public Map<String, Object> verdict(@PathVariable String reference,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intake.verdict(reference, actor);
    }

    /** A bank person corrects a channel document's type, with a reason (body {@code documentType}, {@code reason}). */
    @PostMapping("/api/applications/{reference}/intake/documents/{documentId}/type")
    public Map<String, Object> correctDocumentType(@PathVariable String reference, @PathVariable Long documentId,
                                                   @RequestBody(required = false) Map<String, Object> body,
                                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        Map<String, Object> b = body == null ? Map.of() : body;
        return intake.correctDocumentType(reference, documentId,
                b.get("documentType") == null ? null : String.valueOf(b.get("documentType")),
                b.get("reason") == null ? null : String.valueOf(b.get("reason")), actor);
    }

    @GetMapping("/api/applications/{reference}/channel-duplicates")
    public Map<String, Object> duplicates(@PathVariable String reference,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return intake.duplicates(reference, actor);
    }
}
