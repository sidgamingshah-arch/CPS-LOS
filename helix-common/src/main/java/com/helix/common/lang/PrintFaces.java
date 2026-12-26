package com.helix.common.lang;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.SortedMap;
import java.util.TreeMap;

/**
 * Week U3, lane f: the ONE table of print faces a bilingual customer document may set its second column in. A second
 * language prints only when its script has a face here AND the LANGUAGE record's direction is the face's: config's
 * document-language validator reads {@link #refusal}, decision-service's renderer and print page read
 * {@link #forScript}. No other Java class holds a family, a file name or a unicode range.
 *
 * <p>The files are the frontend's ONE vendored copy under {@code frontend/src/assets/fonts}, listed with their sha256 in
 * {@code fonts-manifest.json} and put on decision-service's classpath by its pom. A face is added here, in the pom's
 * includes and in the manifest together.
 *
 * <p>LATIN is deliberately absent: a Latin-script second language would print in no bundled face, so it is refused like
 * every other script with no face (owner question Q-f2).
 */
public final class PrintFaces {

    /** One bundled face: its script (a {@link LanguageDetector#scripts()} name), weights → files, and range. */
    public record Face(String script, String label, String family, String direction,
                       SortedMap<Integer, String> files, String unicodeRange) {
    }

    private static final List<Face> FACES = List.of(
            new Face("ARABIC", "Arabic", "IBM Plex Sans Arabic", "rtl",
                    files("ibm-plex-sans-arabic-arabic-400-normal.woff2",
                            "ibm-plex-sans-arabic-arabic-700-normal.woff2"),
                    "U+0600-06FF, U+0750-077F, U+0870-088E, U+0890-0891, U+0897-08E1, U+08E3-08FF,"
                            + " U+FB50-FDFF, U+FE70-FE74, U+FE76-FEFC"),
            new Face("DEVANAGARI", "Devanagari", "IBM Plex Sans Devanagari", "ltr",
                    files("ibm-plex-sans-devanagari-devanagari-400-normal.woff2",
                            "ibm-plex-sans-devanagari-devanagari-700-normal.woff2"),
                    "U+0900-097F, U+1CD0-1CF9, U+200C-200D, U+20A8, U+20B9, U+20F0, U+25CC, U+A830-A839,"
                            + " U+A8E0-A8FF, U+11B00-11B09"));

    private PrintFaces() {
    }

    private static SortedMap<Integer, String> files(String regular, String bold) {
        TreeMap<Integer, String> m = new TreeMap<>(Map.of(400, regular, 700, bold));
        return Collections.unmodifiableSortedMap(m);
    }

    /** The bundled face for {@code script} (case-insensitive), or empty when the platform ships none. */
    public static Optional<Face> forScript(String script) {
        if (script == null) return Optional.empty();
        String s = script.strip().toUpperCase(Locale.ROOT);
        for (Face f : FACES) if (f.script().equals(s)) return Optional.of(f);
        return Optional.empty();
    }

    /** The scripts with a bundled face, in table order. */
    public static List<String> scripts() {
        List<String> out = new ArrayList<>();
        for (Face f : FACES) out.add(f.script());
        return List.copyOf(out);
    }

    /**
     * Null when a second column in language {@code code}, written in {@code script} and laid out {@code direction}
     * (the LANGUAGE record's values), may print; otherwise ONE sentence saying why not.
     */
    public static String refusal(String code, String script, String direction) {
        Optional<Face> face = forScript(script);
        if (face.isEmpty()) {
            return "'" + code + "' is written in the " + script + " script, which has no bundled print face (bundled: "
                    + String.join(", ", scripts()) + "): a bilingual document prints its second column only in a face"
                    + " the platform ships";
        }
        if (direction == null || !face.get().direction().equalsIgnoreCase(direction.strip())) {
            return "'" + code + "' is recorded as " + direction + ", but the " + face.get().script()
                    + " print face is laid out " + face.get().direction();
        }
        return null;
    }
}
