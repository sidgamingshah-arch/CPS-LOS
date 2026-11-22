package com.helix.origination.service;

/**
 * Matching of the source markers a spread cell's {@code sourceDocument} can carry, so one rule decides
 * what counts as the marker wherever it is checked.
 *
 * <p>The SIMULATED marker used to be matched with {@code String.trim()}, which strips only code points up
 * to U+0020. {@code "SIMULATED "} (a trailing no-break space) or {@code "SIMULATED​"} (a
 * trailing zero-width space) therefore escaped it, and a spread holding demo data could be confirmed
 * as a spread of record. A marker is now compared after {@link #normalise}: every zero-width / format
 * character is removed wherever it sits (it is invisible, so it cannot be what a reader sees), and
 * leading and trailing Unicode whitespace, including the no-break spaces {@code Character.isWhitespace}
 * leaves out, is stripped. Interior visible spacing is kept: {@code "SIMU LATED"} is not the marker.
 * The frontend applies the same rule ({@code frontend/src/pages/spread-confirm.ts},
 * {@code isSimulatedSource}).</p>
 */
public final class SourceMarkers {

    /** The demo-data marker the demo build writes on every sample line. */
    public static final String SIMULATED = "SIMULATED";

    private SourceMarkers() {
    }

    /** True when {@code sourceDocument} is the SIMULATED marker, ignoring case, invisible characters and edge whitespace. */
    public static boolean isSimulated(String sourceDocument) {
        return sourceDocument != null && SIMULATED.equalsIgnoreCase(normalise(sourceDocument));
    }

    /**
     * The value with every invisible character removed and Unicode whitespace stripped from both ends.
     * Invisible: U+200B..U+200D (zero-width space / non-joiner / joiner), U+2060 (word joiner), U+FEFF
     * (byte-order mark / zero-width no-break space), U+180E (Mongolian vowel separator) and U+00AD (soft
     * hyphen). Whitespace: {@link Character#isWhitespace} plus {@link Character#isSpaceChar}, which adds
     * U+00A0, U+2007 and U+202F.
     */
    public static String normalise(String value) {
        if (value == null) return null;
        StringBuilder kept = new StringBuilder(value.length());
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (!isInvisible(c)) kept.append(c);
        }
        int start = 0;
        int end = kept.length();
        while (start < end && isSpace(kept.charAt(start))) start++;
        while (end > start && isSpace(kept.charAt(end - 1))) end--;
        return kept.substring(start, end);
    }

    private static boolean isInvisible(char c) {
        return (c >= '​' && c <= '‍') || c == '⁠' || c == '﻿' || c == '᠎' || c == '­';
    }

    private static boolean isSpace(char c) {
        return Character.isWhitespace(c) || Character.isSpaceChar(c);
    }
}
