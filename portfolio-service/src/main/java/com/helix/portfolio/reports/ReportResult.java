package com.helix.portfolio.reports;

import java.util.List;
import java.util.Map;

/**
 * Tabular result. {@code columns} carries display labels + types so the UI knows how to render each cell.
 *
 * <p>Theme M additions (absent from a legacy dataset's answer only in that {@code currencies} is empty and
 * {@code scope} is null): {@code currencies} names the one currency of each money column (or {@code PER_ROW} when
 * {@code currency} is a row of the report, or {@code MIXED} when a cell was not stated for holding two),
 * {@code warnings} says why a cell is Not stated, {@code scope} is the reader's scope and {@code sources} the owners'
 * reads the rows came from.</p>
 */
public record ReportResult(
        String datasetKey,
        List<Column> columns,
        List<List<Object>> rows,
        Map<String, Object> totals,
        int scannedRows,
        int returnedRows,
        Map<String, String> currencies,
        List<String> warnings,
        String scope,
        List<String> sources
) {
    public record Column(String key, String label, String type, String role) {
        // role ∈ DIMENSION | MEASURE
    }
}
