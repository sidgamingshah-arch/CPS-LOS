package com.helix.portfolio.api;

import com.helix.portfolio.service.StagingPreviewService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** Theme Q (Q5): the Staging Impact Preview of a candidate NPA_STAGING version. Read-only. */
@RestController
@RequestMapping("/api/provisioning/staging")
public class StagingPreviewController {

    private final StagingPreviewService preview;

    public StagingPreviewController(StagingPreviewService preview) {
        this.preview = preview;
    }

    @GetMapping("/preview")
    public Map<String, Object> preview(@RequestParam(required = false) String packCode,
                                       @RequestParam(required = false) Integer version,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return preview.preview(packCode, version, actor);
    }
}
