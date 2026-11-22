package com.helix.origination.service;

/**
 * Matching of the source markers a spread cell's {@code sourceDocument} can carry, so one rule decides
 * what counts as the marker wherever it is checked.
 *
 * <p>The SIMULATED marker used to be matched with {@code String.trim()}, which strips only code points up
 * to U+0020. "SIMULATED" followed by a no-break space (U+00A0) or a zero-width space (U+200B) therefore
 * escaped it, and a spread holding demo data could be confirmed as a spread of record. A marker is now
 * compared after {@link #normalise}: every invisible format character (Unicode category Cf — the zero-width
 * space / non-joiner / joiner, the word joiner, the byte-order mark, the soft hyphen, the bidi controls) is
 * removed wherever it sits, because it cannot be what a reader sees, and leading and trailing Unicode
 * whitespace, including the no-break spaces {@code Character.isWhitespace} leaves out, is stripped.
 * Interior visible spacing is kept: "SIMU LATED" is not the marker. The frontend applies the same rule
 * ({@code frontend/src/pages/spread-confirm.ts}, {@code isSimulatedSource}).</p>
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
     * The value with every format (Cf) character removed and Unicode whitespace stripped from both ends.
     * Whitespace is {@link Character#isWhitespace} or {@link Character#isSpaceChar}; the latter adds the
     * no-break spaces U+00A0, U+2007 and U+202F.
     */
    public static String normalise(String value) {
        if (value == null) return null;
        StringBuilder kept = new StringBuilder(value.length());
        value.codePoints()
                .filter(cp -> Character.getType(cp) != Character.FORMAT)
                .forEach(kept::appendCodePoint);
        int start = 0;
        int end = kept.length();
        while (start < end && isSpace(kept.charAt(start))) start++;
        while (end > start && isSpace(kept.charAt(end - 1))) end--;
        return kept.substring(start, end);
    }

    private static boolean isSpace(char c) {
        return Character.isWhitespace(c) || Character.isSpaceChar(c);
    }
}
