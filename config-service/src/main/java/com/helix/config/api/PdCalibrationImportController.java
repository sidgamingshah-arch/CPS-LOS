package com.helix.config.api;

import com.helix.config.service.AutoscoringCalibrationImportService;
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
 * Governed import of an Auto-scoring PD calibration (step 3b, config half). The module is read
 * server-to-server; the result is an INACTIVE, UNSIGNED RATING_PD_MAP draft. With the module down
 * every read answers 502 naming the hand-authored path; the status read never fails.
 */
@RestController
@RequestMapping("/api/rulepacks/import/autoscoring")
public class PdCalibrationImportController {

    private final AutoscoringCalibrationImportService importService;

    public PdCalibrationImportController(AutoscoringCalibrationImportService importService) {
        this.importService = importService;
    }

    @GetMapping("/status")
    public Map<String, Object> status() {
        return importService.status();
    }

    @GetMapping("/models")
    public List<Map<String, Object>> models(@RequestHeader("X-Actor") String actor) {
        return importService.models(actor);
    }

    @GetMapping("/models/{modelCode}/revisions")
    public List<Map<String, Object>> revisions(@PathVariable String modelCode, @RequestHeader("X-Actor") String actor) {
        return importService.revisions(modelCode, actor);
    }

    @GetMapping("/models/{modelCode}/revisions/{revisionId}")
    public Map<String, Object> pkg(@PathVariable String modelCode, @PathVariable String revisionId,
                                   @RequestHeader("X-Actor") String actor) {
        return importService.pkg(modelCode, revisionId, actor);
    }

    /** Import a published revision with the importer's explicit CPS-grade → source-grade map. */
    @PostMapping
    public AutoscoringCalibrationImportService.ImportResult importDraft(
            @RequestBody AutoscoringCalibrationImportService.ImportRequest req,
            @RequestHeader("X-Actor") String actor) {
        return importService.importDraft(req, actor);
    }
}
