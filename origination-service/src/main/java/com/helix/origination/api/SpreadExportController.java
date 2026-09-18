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

    /**
     * {@code produces} lists JSON alongside {@code text/csv} so the FAILURE path can answer
     * properly. It is not cosmetic, and it is not the same as widening the success contract:
     *
     * <ul>
     *   <li>On SUCCESS nothing negotiates. {@code writeWithMessageConverters} short-circuits the
     *       whole content-negotiation step when the response already carries a concrete
     *       Content-Type, and {@code .contentType(text/csv; charset=utf-8)} below sets one. The
     *       response is byte-identical with or without this list.</li>
     *   <li>On FAILURE — an unknown deal (404) or a deal with no spread (400) — helix-common's
     *       {@code GlobalExceptionHandler} returns an {@code ApiError} and declares no
     *       {@code produces} of its own, so Spring leaves THIS mapping's producible types on the
     *       request and negotiates the error body against them. With {@code text/csv} alone no
     *       converter can write an {@code ApiError}, and the caller gets a bare
     *       <b>406 Not Acceptable</b> instead of the 404/400 and the message explaining what to
     *       fix. Naming JSON here is what makes the platform's error contract reachable.</li>
     * </ul>
     *
     * <p>The same latent 406 exists on {@code CollateralIntelController#chargeExcel}, whose error
     * path no suite exercises; the fix there is this one-line change.
     */
    @GetMapping(value = "/{reference}/spread/export",
            produces = {"text/csv", MediaType.APPLICATION_JSON_VALUE})
    public ResponseEntity<String> spreadCsv(@PathVariable String reference) {
        String csv = export.csv(reference);
        return ResponseEntity.ok()
                .header("Content-Disposition",
                        "attachment; filename=\"" + export.filename(reference) + "\"")
                .contentType(MediaType.parseMediaType("text/csv; charset=utf-8"))
                .body(csv);
    }
}
