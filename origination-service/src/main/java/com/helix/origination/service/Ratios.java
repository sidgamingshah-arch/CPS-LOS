package com.helix.origination.service;

import com.helix.common.taxonomy.StandardRatios;

import java.util.Map;

/**
 * Standard credit ratio set computed from canonical financials (PRD §4, US-4.3).
 *
 * <p>The definition — the nine ratio keys and their arithmetic — now lives ONCE in
 * {@link StandardRatios} (helix-common), alongside the canonical chart it is computed from, so
 * config-service's template-authoring gate can reject a ratio key that collides with the standard
 * set without keeping a copy of the key list. This type is a pure delegate kept as the in-module
 * name every origination call site already uses; the figures are unchanged.
 */
public final class Ratios {

    private Ratios() {
    }

    public static Map<String, Double> compute(Map<String, Double> f) {
        return StandardRatios.compute(f);
    }
}
