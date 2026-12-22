package com.helix.portfolio.reports;

import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.entity.EwsSignal;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.entity.RarocTracking;
import com.helix.portfolio.repo.EwsSignalRepository;
import com.helix.portfolio.repo.ExposureRecordRepository;
import com.helix.portfolio.repo.RarocTrackingRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The whitelist. Every queryable dataset is declared here in code with a typed
 * field list and a deterministic projection from its source repository. Nothing
 * outside this registry is reachable from the reporting engine — this is the
 * SQL-injection / data-exposure boundary.
 */
@Component
public class DatasetRegistry {

    /**
     * The ONE sentinel a null dimension value maps to, across every dataset. Grouping on a raw null
     * works in the engine but renders as a blank cell and cannot be selected with EQ/IN, so a null
     * is always surfaced as this explicit bucket — and it is a single constant so a filter written
     * against it behaves identically on every dataset.
     */
    private static final String UNSPECIFIED = "(unknown)";

    private final ExposureRecordRepository exposures;
    private final RarocTrackingRepository raroc;
    private final EwsSignalRepository signals;
    /** Upstream reader for the one cross-service dataset (RATING_BOOK, from risk-service). */
    private final PortfolioUpstreamClient risk;
    private final Map<String, DatasetSpec> specs = new LinkedHashMap<>();
    /** Theme M: the owners' strict reads the scoped datasets ({@link ThemeMDatasets}) are built from. */
    private final ReportSourceClient sources;

    public DatasetRegistry(ExposureRecordRepository exposures, RarocTrackingRepository raroc,
                           EwsSignalRepository signals, PortfolioUpstreamClient risk, ReportSourceClient sources) {
        this.exposures = exposures;
        this.raroc = raroc;
        this.signals = signals;
        this.risk = risk;
        this.sources = sources;
        register();
        ThemeMDatasets.register(specs, sources);
    }

    public Set<String> keys() { return new LinkedHashSet<>(specs.keySet()); }

    public List<DatasetSpec> all() { return List.copyOf(specs.values()); }

    public DatasetSpec require(String key) {
        DatasetSpec s = specs.get(key);
        if (s == null) {
            throw ApiException.badRequest("Unknown dataset '" + key + "' — allowed: " + String.join(", ", keys()));
        }
        return s;
    }

    private void register() {
        specs.put("EXPOSURE_BOOK", DatasetSpec.of(
                "EXPOSURE_BOOK", "Booked exposures (the lending book)",
                List.of(
                        FieldSpec.dim("counterpartyName", FieldSpec.Type.STRING),
                        FieldSpec.dim("jurisdiction", FieldSpec.Type.STRING),
                        FieldSpec.dim("segment", FieldSpec.Type.STRING),
                        FieldSpec.dim("sector", FieldSpec.Type.STRING),
                        FieldSpec.dim("facilityType", FieldSpec.Type.STRING),
                        FieldSpec.dim("finalGrade", FieldSpec.Type.STRING),
                        FieldSpec.dim("originationGrade", FieldSpec.Type.STRING),
                        FieldSpec.dim("status", FieldSpec.Type.STRING),
                        FieldSpec.dim("currency", FieldSpec.Type.STRING),
                        FieldSpec.dim("tenorBucket", FieldSpec.Type.STRING),
                        FieldSpec.dimAndMetric("tenorMonths", FieldSpec.Type.INT),
                        FieldSpec.dimAndMetric("daysPastDue", FieldSpec.Type.INT),
                        FieldSpec.metric("ead", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("rwa", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("capitalRequired", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("pd", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("lgd", FieldSpec.Type.NUMBER)),
                () -> {
                    List<Map<String, Object>> out = new java.util.ArrayList<>();
                    for (ExposureRecord e : exposures.findAll()) {
                        Map<String, Object> row = new LinkedHashMap<>();
                        row.put("counterpartyName", e.getCounterpartyName());
                        row.put("jurisdiction", e.getJurisdiction());
                        row.put("segment", e.getSegment());
                        row.put("sector", e.getSector());
                        row.put("facilityType", e.getFacilityType());
                        row.put("finalGrade", e.getFinalGrade());
                        // originationGrade is the immutable grade at FIRST booking, so
                        // (originationGrade -> finalGrade) is a rating-migration view with no code
                        // change — a report definition is enough. It is nullable on rows booked
                        // before the column existed, so a null maps to the shared UNSPECIFIED bucket.
                        row.put("originationGrade", text(e.getOriginationGrade()));
                        row.put("status", e.getStatus());
                        row.put("currency", e.getCurrency());
                        row.put("tenorMonths", e.getTenorMonths());
                        row.put("tenorBucket", bucketTenor(e.getTenorMonths()));
                        row.put("daysPastDue", e.getDaysPastDue());
                        row.put("ead", e.getEad());
                        row.put("rwa", e.getRwa());
                        row.put("capitalRequired", e.getCapitalRequired());
                        row.put("pd", e.getPd());
                        row.put("lgd", e.getLgd());
                        out.add(row);
                    }
                    return out;
                }));

        specs.put("RAROC_TRACKING", DatasetSpec.of(
                "RAROC_TRACKING", "Projected-vs-actual RAROC tracking",
                List.of(
                        FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                        FieldSpec.dim("origination", FieldSpec.Type.STRING),
                        FieldSpec.metric("projectedRaroc", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("actualRaroc", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("variance", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("absVariancePct", FieldSpec.Type.NUMBER)),
                () -> {
                    List<Map<String, Object>> out = new java.util.ArrayList<>();
                    for (RarocTracking t : raroc.findAll()) {
                        Map<String, Object> row = new LinkedHashMap<>();
                        row.put("applicationReference", t.getApplicationReference());
                        row.put("origination", t.isOrigination() ? "PROJECTED" : "ACTUAL");
                        row.put("projectedRaroc", t.getProjectedRaroc());
                        row.put("actualRaroc", t.getActualRaroc());
                        row.put("variance", t.getVariance());
                        row.put("absVariancePct", t.getAbsVariancePct());
                        out.add(row);
                    }
                    return out;
                }));

        // RATING_BOOK is the only CROSS-SERVICE dataset: the model-grade vs final-grade override
        // analysis needs both grades, and only the risk-side Rating carries modelGrade (the booked
        // ExposureRecord keeps finalGrade + originationGrade). risk-service exposes the LATEST
        // rating per deal at /api/risk/ratings/book, so each deal is counted once.
        //
        // The fetch deliberately uses getListOrThrow, NOT the fail-soft getList: a figure-bearing
        // report must never render an empty table that is indistinguishable from "no ratings
        // exist". An upstream outage surfaces as 502 BAD_GATEWAY on the run.
        specs.put("RATING_BOOK", DatasetSpec.of(
                "RATING_BOOK", "Latest rating per deal (model grade vs final grade)",
                List.of(
                        FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                        FieldSpec.dim("segment", FieldSpec.Type.STRING),
                        FieldSpec.dim("modelGrade", FieldSpec.Type.STRING),
                        FieldSpec.dim("finalGrade", FieldSpec.Type.STRING),
                        FieldSpec.dim("overridden", FieldSpec.Type.STRING),
                        FieldSpec.dim("escalated", FieldSpec.Type.STRING),
                        FieldSpec.dim("confirmed", FieldSpec.Type.STRING),
                        FieldSpec.dim("reasonCode", FieldSpec.Type.STRING),
                        FieldSpec.dim("overriddenBy", FieldSpec.Type.STRING),
                        FieldSpec.dimAndMetric("overrideNotches", FieldSpec.Type.INT),
                        FieldSpec.metric("modelScore", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("pd", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("lgd", FieldSpec.Type.NUMBER),
                        FieldSpec.metric("ead", FieldSpec.Type.NUMBER)),
                () -> {
                    List<Map<String, Object>> upstream;
                    try {
                        upstream = risk.getListOrThrow("risk", "/api/risk/ratings/book");
                    } catch (RuntimeException e) {
                        throw new ApiException(HttpStatus.BAD_GATEWAY,
                                "RATING_BOOK is unavailable — risk-service could not be read ("
                                        + (e instanceof PortfolioUpstreamClient.UpstreamUnavailable u ? u.reason()
                                                : UpstreamErrors.reason(e))
                                        + "). Refusing to report zero ratings.");
                    }
                    List<Map<String, Object>> out = new java.util.ArrayList<>(upstream.size());
                    for (Map<String, Object> r : upstream) {
                        Map<String, Object> row = new LinkedHashMap<>();
                        row.put("applicationReference", text(r.get("applicationReference")));
                        row.put("segment", text(r.get("segment")));
                        row.put("modelGrade", text(r.get("modelGrade")));
                        row.put("finalGrade", text(r.get("finalGrade")));
                        row.put("overridden", text(r.get("overridden")));
                        row.put("escalated", text(r.get("escalated")));
                        row.put("confirmed", text(r.get("confirmed")));
                        // reasonCode / overriddenBy are null unless the grade was overridden — the
                        // shared UNSPECIFIED sentinel again, so the dimension groups and filters
                        // cleanly instead of yielding a blank cell.
                        row.put("reasonCode", text(r.get("reasonCode")));
                        row.put("overriddenBy", text(r.get("overriddenBy")));
                        row.put("overrideNotches", integer(r.get("overrideNotches")));
                        row.put("modelScore", number(r.get("modelScore")));
                        row.put("pd", number(r.get("pd")));
                        row.put("lgd", number(r.get("lgd")));
                        row.put("ead", number(r.get("ead")));
                        out.add(row);
                    }
                    return out;
                }));

        specs.put("EWS_SIGNALS", DatasetSpec.of(
                "EWS_SIGNALS", "Early-warning signals",
                List.of(
                        FieldSpec.dim("signalType", FieldSpec.Type.STRING),
                        FieldSpec.dim("severity", FieldSpec.Type.STRING),
                        FieldSpec.dim("counterpartyRef", FieldSpec.Type.STRING)),
                () -> {
                    List<Map<String, Object>> out = new java.util.ArrayList<>();
                    for (EwsSignal e : signals.findAll()) {
                        Map<String, Object> row = new LinkedHashMap<>();
                        row.put("signalType", e.getSignalType());
                        row.put("severity", e.getSeverity());
                        row.put("counterpartyRef", e.getCounterpartyRef());
                        out.add(row);
                    }
                    return out;
                }));
    }

    /** Dimension value: a null / blank becomes the shared grouping-safe {@link #UNSPECIFIED} bucket. */
    private static String text(Object v) {
        if (v == null) {
            return UNSPECIFIED;
        }
        String s = String.valueOf(v);
        return s.isBlank() ? UNSPECIFIED : s;
    }

    /** INT dimension/metric from an upstream JSON field — kept an Integer so it renders as "1", not "1.0". */
    private static Integer integer(Object v) {
        Double d = number(v);
        return d == null ? null : (int) Math.round(d);
    }

    /** Measure value from an upstream JSON field; a non-numeric / absent value contributes nothing. */
    private static Double number(Object v) {
        if (v instanceof Number n) {
            return n.doubleValue();
        }
        if (v == null) {
            return null;
        }
        try {
            return Double.valueOf(String.valueOf(v));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static String bucketTenor(Integer months) {
        if (months == null) return UNSPECIFIED;
        if (months <= 12) return "0-12";
        if (months <= 36) return "13-36";
        if (months <= 60) return "37-60";
        return "60+";
    }
}
