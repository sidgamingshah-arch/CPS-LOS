package com.helix.portfolio.service;

import com.helix.common.provisioning.NpaStagingSchema;

/**
 * Theme Q (Q3): the staging input of one ECL computation. {@code rules} is non-null only on the {@code NPA_STAGING}
 * basis; every other basis stages on the PROVISIONING pack's flat keys exactly as the engine did before the pack
 * existed.
 *
 * <ul>
 *   <li>{@code PROVISIONING_KEYS}: no NPA_STAGING pack is in force for the jurisdiction (config answered 404);</li>
 *   <li>{@code NPA_STAGING}: the pack in force, which passed the schema;</li>
 *   <li>{@code NPA_STAGING_UNREADABLE}: config could not be read (fail-soft, labelled);</li>
 *   <li>{@code NPA_STAGING_INVALID}: a pack is in force but fails the schema (a saved run refuses it).</li>
 * </ul>
 */
public record StagingRules(String basis, String packCode, Integer packVersion,
                           NpaStagingSchema.Rules rules, String reason) {

    public static final String PROVISIONING_KEYS = "PROVISIONING_KEYS";
    public static final String NPA_STAGING = "NPA_STAGING";
    public static final String UNREADABLE = "NPA_STAGING_UNREADABLE";
    public static final String INVALID = "NPA_STAGING_INVALID";

    /** The legacy basis: the PROVISIONING keys, nothing pinned. */
    public static final StagingRules LEGACY = new StagingRules(PROVISIONING_KEYS, null, null, null, null);

    public boolean governed() {
        return rules != null;
    }

    /** "code vN" of the pack read, or null. */
    public String packLabel() {
        return packCode == null ? null : packCode + " v" + packVersion;
    }
}
