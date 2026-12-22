package com.helix.limit.service;

import java.util.Locale;

/**
 * THE country key of limit-service (ENG-04): the one normaliser every country-limit read, write, comparison and lock
 * goes through, so a cap stored as {@code "IN"}, a root carrying the deal jurisdiction {@code "IN-RBI"}, a request
 * typed {@code " in "} and the {@code limit-cap} lock key all name the same country.
 *
 * <p>Rule: trim; drop a jurisdiction suffix after the first {@code '-'} ({@code "IN-RBI"} → {@code "IN"}); trim again;
 * upper-case (ISO 3166 alpha codes, {@link Locale#ROOT}). Blank or absent is {@code null} — "no country", never a key.</p>
 */
public final class CountryKeys {

    private CountryKeys() {
    }

    public static String normalise(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        int dash = s.indexOf('-');
        if (dash > 0) s = s.substring(0, dash);
        s = s.trim().toUpperCase(Locale.ROOT);
        return s.isEmpty() ? null : s;
    }

    /** The department code under a country cap: trimmed, upper-cased ({@code null} when blank). */
    public static String department(String raw) {
        if (raw == null) return null;
        String s = raw.trim().toUpperCase(Locale.ROOT);
        return s.isEmpty() ? null : s;
    }
}
