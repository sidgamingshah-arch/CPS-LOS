package com.helix.decision.api;

import com.helix.decision.service.AiCamStudioService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Theme A1 — the memo template studio: AI CAM's memo formats (templates, section prompts, code lists) through
 * decision-service, server to server with the named {@code X-Actor}. Reads take X-Actor optionally (a named
 * format administrator also sees drafts in review); every write needs it with no default (400), a HUMAN
 * principal holding memo-template-govern (403), and maker-checker (approver != maker / submitter, 403).
 */
@RestController
@RequestMapping("/api/aicam/studio")
public class AiCamStudioController {

    private final AiCamStudioService studio;

    public AiCamStudioController(AiCamStudioService studio) {
        this.studio = studio;
    }

    @GetMapping("/catalog")
    public Map<String, Object> catalog(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.catalog(actor);
    }

    @GetMapping("/request-types")
    public List<Map<String, Object>> requestTypes(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.requestTypes(actor);
    }

    @GetMapping("/masters/{type}")
    public Object list(@PathVariable String type, @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.list(type, actor);
    }

    @PostMapping("/masters/{type}")
    public Object create(@PathVariable String type, @RequestBody(required = false) Map<String, Object> body,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.createItem(type, body, actor);
    }

    @GetMapping("/masters/{type}/{key}")
    public Object item(@PathVariable String type, @PathVariable String key,
                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.item(type, key, actor);
    }

    @GetMapping("/masters/{type}/{key}/versions/{no}")
    public Object version(@PathVariable String type, @PathVariable String key, @PathVariable int no,
                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.version(type, key, no, actor);
    }

    @GetMapping("/masters/{type}/{key}/diff")
    public Object diff(@PathVariable String type, @PathVariable String key, @RequestParam("from") int from,
                       @RequestParam("to") int to, @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.diff(type, key, from, to, actor);
    }

    @GetMapping("/masters/{type}/{key}/impact")
    public Object impact(@PathVariable String type, @PathVariable String key,
                         @RequestParam(value = "version", required = false) Integer version,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.impact(type, key, version, actor);
    }

    @PostMapping("/masters/{type}/{key}/versions")
    public Object draft(@PathVariable String type, @PathVariable String key,
                        @RequestBody(required = false) Map<String, Object> body,
                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.createVersion(type, key, body, actor);
    }

    @PostMapping("/masters/{type}/{key}/versions/{no}/submit")
    public Object submit(@PathVariable String type, @PathVariable String key, @PathVariable int no,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.submit(type, key, no, actor);
    }

    @PostMapping("/masters/{type}/{key}/versions/{no}/approve")
    public Object approve(@PathVariable String type, @PathVariable String key, @PathVariable int no,
                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.approve(type, key, no, actor);
    }

    @PostMapping("/masters/{type}/{key}/versions/{no}/reject")
    public Object reject(@PathVariable String type, @PathVariable String key, @PathVariable int no,
                         @RequestBody(required = false) Map<String, Object> body,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.reject(type, key, no, body, actor);
    }

    @PostMapping("/masters/{type}/{key}/versions/{no}/rollback")
    public Object rollback(@PathVariable String type, @PathVariable String key, @PathVariable int no,
                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.rollback(type, key, no, actor);
    }

    @PostMapping("/masters/{type}/{key}/retire")
    public Object retire(@PathVariable String type, @PathVariable String key,
                         @RequestBody(required = false) Map<String, Object> body,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.retire(type, key, body, actor);
    }

    @PostMapping("/masters/{type}/{key}/retire/approve")
    public Object approveRetire(@PathVariable String type, @PathVariable String key,
                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.approveRetire(type, key, actor);
    }

    @PostMapping("/masters/{type}/{key}/retire/cancel")
    public Object cancelRetire(@PathVariable String type, @PathVariable String key,
                               @RequestHeader(value = "X-Actor", required = false) String actor) {
        return studio.cancelRetire(type, key, actor);
    }
}
