package com.helix.origination.api;

import com.helix.origination.service.SpreadExportService;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * The downloadable financial spread (CSV; Excel-compatible). Same contract as the collateral
 * charge-Excel download: {@code text/csv} with an attachment disposition, and the figures are the
 * analysis API's own — printed, never recomputed.
 */
@RestController
@RequestMapping("/api/applications")
public class SpreadExportController {

    private final SpreadExportService export;

    public SpreadExportController(SpreadExportService export) {
        this.export = export;
    }

    @GetMapping(value = "/{reference}/spread/export", produces = "text/csv")
    public ResponseEntity<String> spreadCsv(@PathVariable String reference) {
        String csv = export.csv(reference);
        return ResponseEntity.ok()
                .header("Content-Disposition",
                        "attachment; filename=\"" + export.filename(reference) + "\"")
                .contentType(MediaType.parseMediaType("text/csv; charset=utf-8"))
                .body(csv);
    }
}
