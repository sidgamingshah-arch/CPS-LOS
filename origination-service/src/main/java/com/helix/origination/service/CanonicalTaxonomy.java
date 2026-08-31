package com.helix.origination.service;

import com.helix.common.taxonomy.CanonicalChart;

import java.util.List;
import java.util.Map;

/**
 * The canonical chart of accounts as origination-service sees it (PRD §4/§7).
 *
 * <p>The definition itself — the input/derived key lists, the labels and the derivation
 * arithmetic — now lives ONCE in {@link CanonicalChart} (helix-common), because config-service's
 * authoring gate for FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE needs the same chart as its legal
 * identifier namespace and, sitting upstream of every consumer, cannot depend on this module. It
 * used to hold a verbatim copy; a key removed here and left there would have kept a dead
 * reference authorable, and a dead reference evaluates to 0 on the deterministic figure path.
 *
 * <p>This type is kept as the in-module name every origination call site already uses; it is a
 * pure delegate and adds no behaviour of its own.
 */
public final class CanonicalTaxonomy {

    private CanonicalTaxonomy() {
    }

    public static final Map<String, String> LABELS = CanonicalChart.LABELS;

    /** Lines that come from source documents (extracted or entered). */
    public static final List<String> INPUT_LINES = CanonicalChart.INPUT_LINES;

    /** Lines computed from input lines. */
    public static final List<String> DERIVED_LINES = CanonicalChart.DERIVED_LINES;

    /**
     * The indirect-method cash-flow statement. Present only on a period that HAS a prior period in
     * the same spread, so these keys are read after {@link #DERIVED_LINES} and simply absent from a
     * period that cannot support them.
     */
    public static final List<String> CASH_FLOW_LINES = CanonicalChart.CASH_FLOW_LINES;

    public static String label(String key) {
        return CanonicalChart.label(key);
    }

    public static boolean isDerived(String key) {
        return CanonicalChart.isDerived(key);
    }

    /** True for a line of the indirect-method cash-flow statement. */
    public static boolean isCashFlow(String key) {
        return CanonicalChart.isCashFlow(key);
    }

    /**
     * True when the key belongs to the canonical chart at all — input, derived, OR a line of the
     * cash-flow statement. Note the difference from {@link #isDerived}: this is the RESERVED
     * NAMESPACE, so it answers "may a template or an uploaded line claim this key?", which must be
     * a property of the KEY alone and never of whether a particular period happens to carry a cell
     * for it (a cash-flow line is absent on the oldest period of every spread).
     */
    public static boolean isCanonicalLine(String key) {
        return CanonicalChart.isCanonicalLine(key);
    }

    /** True for a line that measures a RATE over the period (annualisation may scale it). */
    public static boolean isFlow(String key) {
        return CanonicalChart.isFlow(key);
    }

    /** True for a line translated at the period-AVERAGE FX rate rather than the closing rate. */
    public static boolean isAverageRateTranslated(String key) {
        return CanonicalChart.isAverageRateTranslated(key);
    }

    /** Computes the full set of derived lines from a map of canonical values. */
    public static Map<String, Double> deriveAll(Map<String, Double> v) {
        return CanonicalChart.deriveAll(v);
    }

    /** The indirect-method cash-flow statement of {@code current} against {@code prior}. */
    public static Map<String, Double> deriveCashFlow(Map<String, Double> current,
                                                     Map<String, Double> prior) {
        return CanonicalChart.deriveCashFlow(current, prior);
    }

    /** 12 / periodMonths — the factor that puts a part-year period's flows on an annual footing. */
    public static double annualisationFactor(int periodMonths) {
        return CanonicalChart.annualisationFactor(periodMonths);
    }

    /** Scales flow lines by {@code factor}; stocks and unclassified lines are copied verbatim. */
    public static Map<String, Double> annualiseFlows(Map<String, Double> values, double factor) {
        return CanonicalChart.annualiseFlows(values, factor);
    }
}
