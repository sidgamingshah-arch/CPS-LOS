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

    public static String label(String key) {
        return CanonicalChart.label(key);
    }

    public static boolean isDerived(String key) {
        return CanonicalChart.isDerived(key);
    }

    /** Computes the full set of derived lines from a map of canonical values. */
    public static Map<String, Double> deriveAll(Map<String, Double> v) {
        return CanonicalChart.deriveAll(v);
    }
}
