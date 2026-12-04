package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Small deterministic text helpers for the knowledge features (F2–F4): name keys for related-entity matching, the
 * normal form analytics groups a recorded condition / deviation under, markdown → passage splitting and hashing.
 * Same input, same output, every run.
 */
public final class MemoryText {

    private MemoryText() {
    }

    private static final Set<String> CORPORATE_WORDS = Set.of("ltd", "limited", "pvt", "private", "llp", "inc", "plc",
            "co", "company", "corp", "corporation", "the", "and", "mr", "mrs", "ms", "dr", "shri", "smt");

    /** A person / company name as a matching key: lower case, punctuation and corporate suffixes dropped. */
    public static String nameKey(String name) {
        if (name == null) return null;
        List<String> out = new ArrayList<>();
        for (String t : name.toLowerCase(Locale.ROOT).split("[^a-z0-9]+")) {
            if (t.isEmpty() || CORPORATE_WORDS.contains(t)) continue;
            out.add(t);
        }
        return out.isEmpty() ? null : String.join(" ", out);
    }

    /**
     * The normal form a recorded condition or deviation is counted under in analytics: lower case, whitespace
     * collapsed, trailing punctuation dropped, and every figure replaced by {@code #} so "DSCR above 1.25x" and "DSCR
     * above 1.30x" count as one recurring condition (the figures themselves stay on each row).
     */
    public static String recurringKey(String text) {
        if (text == null) return null;
        String t = text.toLowerCase(Locale.ROOT).replaceAll("\\d+(?:[.,]\\d+)*", "#").replaceAll("\\s+", " ").strip();
        t = t.replaceAll("[.;:,]+$", "");
        return t.isEmpty() ? null : (t.length() > 160 ? t.substring(0, 160) : t);
    }

    /** A markdown document split into (section, text) passages of about {@code max} characters, never across a heading. */
    public static List<String[]> markdownPassages(String md, int max) {
        List<String[]> out = new ArrayList<>();
        if (md == null || md.isBlank()) return out;
        String section = null;
        StringBuilder cur = new StringBuilder();
        for (String raw : md.replace("\r", "").split("\n")) {
            String line = raw.strip();
            if (line.startsWith("#")) {
                flush(out, section, cur);
                section = line.replaceFirst("^#+\\s*", "").strip();
                if (section.length() > 200) section = section.substring(0, 200);
                continue;
            }
            if (line.isEmpty()) {
                if (cur.length() > max / 2) flush(out, section, cur);
                continue;
            }
            String plainLine = line.replace("**", "").replaceAll("^[-*]\\s+", "").replaceAll("\\s*\\|\\s*", " | ")
                    .replaceAll("^\\|\\s*|\\s*\\|$", "");
            if (plainLine.matches("[-| :]+")) continue; // a markdown table rule
            if (cur.length() + plainLine.length() + 1 > max && cur.length() > 0) flush(out, section, cur);
            if (cur.length() > 0) cur.append(' ');
            cur.append(plainLine);
        }
        flush(out, section, cur);
        return out;
    }

    private static void flush(List<String[]> out, String section, StringBuilder cur) {
        String t = cur.toString().strip();
        if (!t.isEmpty()) out.add(new String[]{section, t});
        cur.setLength(0);
    }

    public static String sha256(String s) {
        try {
            MessageDigest d = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(d.digest((s == null ? "" : s).getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    public static String text(JsonNode n, String f) {
        if (n == null) return null;
        JsonNode v = n.get(f);
        return v == null || v.isNull() || v.isMissingNode() ? null : v.asText();
    }

    public static Double number(JsonNode n, String f) {
        if (n == null) return null;
        JsonNode v = n.get(f);
        return v == null || v.isNull() || !v.isNumber() ? null : v.asDouble();
    }

    public static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }

    /** A figure in plain digits (no exponent), as a person writes it. */
    public static String plain(double v) {
        if (v == Math.rint(v) && Math.abs(v) < 1e15) return String.valueOf((long) v);
        return new java.math.BigDecimal(String.valueOf(v)).stripTrailingZeros().toPlainString();
    }
}
