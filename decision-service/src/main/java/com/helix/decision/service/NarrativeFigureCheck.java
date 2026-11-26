package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic number check over a narrative ("cps-figure-check/1"): every figure printed in the text
 * must be in CPS's figures package, either verbatim in the package text or as a package value rounded
 * half-up to the narrative's printed precision in the narrative's own unit (%, x, bn/mn/crore/lakh/k).
 * Unmatched figures are FLAGGED for the reviewer; nothing is blocked silently and nothing is rewritten.
 * A match means "present in the package"; attribution to the right metric is not verified.
 *
 * <p>The tokeniser mirrors AI CAM's own figure rule (modules/ai-cam/src/cam/common/numbers.py): two or
 * more digits, or a decimal point, or a percent sign; standalone (not glued to an identifier). A figure's
 * leading minus sign is part of it: a sign-less narrative figure matches only a package value of the same
 * sign, so a negative figure printed without its sign (or a positive one printed negative) is flagged.</p>
 */
public final class NarrativeFigureCheck {

    public static final String RULE = "cps-figure-check/1";

    /** A figure, with its leading minus sign ('-' or the Unicode minus '−') when it carries one. */
    private static final Pattern NUMBER = Pattern.compile("[-\u2212]?\\d[\\d,]*(?:\\.\\d+)?%?");
    private static final Pattern ISO_DATE = Pattern.compile("\\b(19|20)\\d{2}-\\d{2}-\\d{2}(T[\\d:.]+Z?)?");
    private static final Pattern DAY_MONTH = Pattern.compile("\\b([1-9]|[12]\\d|3[01])\\s+(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\\b(\\s+(19|20)\\d{2})?");
    private static final Pattern LIST_MARKER = Pattern.compile("(?m)^\\s{0,3}\\d+\\.\\s");
    private static final Pattern GRADE = Pattern.compile("\\b(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|CCC[+-]?|CC|D)(?![A-Za-z0-9])");
    private static final Map<String, BigDecimal> MULT = new LinkedHashMap<>();

    static {
        MULT.put("billion", BigDecimal.valueOf(1_000_000_000L));
        MULT.put("bn", BigDecimal.valueOf(1_000_000_000L));
        MULT.put("million", BigDecimal.valueOf(1_000_000L));
        MULT.put("mn", BigDecimal.valueOf(1_000_000L));
        MULT.put("crores", BigDecimal.valueOf(10_000_000L));
        MULT.put("crore", BigDecimal.valueOf(10_000_000L));
        MULT.put("cr", BigDecimal.valueOf(10_000_000L));
        MULT.put("lakhs", BigDecimal.valueOf(100_000L));
        MULT.put("lakh", BigDecimal.valueOf(100_000L));
        MULT.put("lac", BigDecimal.valueOf(100_000L));
        MULT.put("thousand", BigDecimal.valueOf(1_000L));
        MULT.put("k", BigDecimal.valueOf(1_000L));
    }

    private NarrativeFigureCheck() {
    }

    public record Typed(BigDecimal value, String unit) { }

    public record Index(List<Typed> typed, Set<String> exact, Set<String> grades) {
        public static Index of(JsonNode packageBody, String packageText) {
            List<Typed> typed = new ArrayList<>();
            Set<String> grades = new HashSet<>();
            if (packageBody != null) {
                for (JsonNode f : packageBody.path("figures")) {
                    JsonNode v = f.get("value");
                    String unit = f.path("unit").asText();
                    if (v != null && v.isNumber()) typed.add(new Typed(new BigDecimal(v.asText()), unit));
                    if ("GRADE".equals(unit) && v != null) grades.add(v.asText());
                }
                collectCells(packageBody.path("tables"), typed);
            }
            Set<String> exact = new HashSet<>();
            for (Tok t : tokens(packageText == null ? "" : packageText)) exact.add(t.norm);
            return new Index(typed, exact, grades);
        }

        private static void collectCells(JsonNode n, List<Typed> typed) {
            if (n == null) return;
            if (n.isNumber()) {
                typed.add(new Typed(new BigDecimal(n.asText()), "NUMBER"));
            } else if (n.isContainerNode()) {
                n.forEach(x -> collectCells(x, typed));
            }
        }
    }

    public record Flag(String token, String value, int places, String unit, int offset, String context) { }

    public record FigureCheckResult(String rule, String packageSha256, int checked, int matched,
                                    List<Flag> flagged, List<String> dates, List<String> years) {
        public Map<String, Object> asMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("rule", rule);
            m.put("packageSha256", packageSha256);
            m.put("checked", checked);
            m.put("matched", matched);
            List<Map<String, Object>> fl = new ArrayList<>();
            // Bounded for the 20,000-character figure_check column; the count is always exact.
            m.put("flaggedTotal", flagged.size());
            for (Flag f : flagged.subList(0, Math.min(flagged.size(), 60))) {
                Map<String, Object> x = new LinkedHashMap<>();
                x.put("token", f.token());
                x.put("value", f.value());
                x.put("places", f.places());
                x.put("unit", f.unit());
                x.put("offset", f.offset());
                x.put("context", f.context());
                fl.add(x);
            }
            m.put("flagged", fl);
            m.put("dates", dates);
            m.put("years", years);
            return m;
        }

        public List<String> flaggedTokens() {
            return flagged.stream().map(Flag::token).toList();
        }
    }

    private record Tok(String raw, String norm, int start, int end) { }

    private static List<Tok> tokens(String text) {
        List<Tok> out = new ArrayList<>();
        Matcher m = NUMBER.matcher(text);
        while (m.find()) {
            String raw = m.group();
            // strip a trailing comma that is punctuation, not a separator
            while (raw.endsWith(",")) raw = raw.substring(0, raw.length() - 1);
            int start = m.start();
            // A leading '-' is a MINUS SIGN only where it starts a word; after a letter or a digit it is a hyphen
            // ("FY24-25", "2024-2025", "Q1-2026"), so it is not part of the figure.
            if (raw.charAt(0) == '-' || raw.charAt(0) == '\u2212') {
                char b = start > 0 ? text.charAt(start - 1) : ' ';
                if (Character.isLetterOrDigit(b) || b == '_' || b == '.') {
                    raw = raw.substring(1);
                    start++;
                }
            }
            int end = start + raw.length();
            if (start > 0) {
                char b = text.charAt(start - 1);
                if (Character.isLetter(b) || b == '_') continue;
            }
            if (end < text.length() && text.charAt(end) == '_') continue;
            long digits = raw.chars().filter(Character::isDigit).count();
            if (digits < 2 && !raw.contains(".") && !raw.contains("%")) continue;
            // The sign is KEPT (normalised to '-'): it used to be dropped on both sides, so a narrative printing
            // 12.5% matched a package figure of -12.5% — an inverted figure the reviewer was never shown.
            String norm = raw.replace(",", "").replace('\u2212', '-');
            out.add(new Tok(raw, norm, start, end));
        }
        return out;
    }

    public static FigureCheckResult check(String narrative, JsonNode packageBody, String packageText,
                                          String packageSha256) {
        Index idx = Index.of(packageBody, packageText);
        String text = narrative == null ? "" : narrative;
        List<String> dates = new ArrayList<>();
        StringBuilder masked = new StringBuilder(text);
        for (Pattern p : List.of(ISO_DATE, DAY_MONTH)) {
            Matcher m = p.matcher(masked.toString());
            List<int[]> spans = new ArrayList<>();
            while (m.find()) {
                dates.add(m.group());
                spans.add(new int[]{m.start(), m.end()});
            }
            for (int[] s : spans) for (int i = s[0]; i < s[1]; i++) masked.setCharAt(i, ' ');
        }
        Matcher lm = LIST_MARKER.matcher(masked.toString());
        List<int[]> markers = new ArrayList<>();
        while (lm.find()) markers.add(new int[]{lm.start(), lm.end()});
        for (int[] s : markers) for (int i = s[0]; i < s[1]; i++) masked.setCharAt(i, ' ');
        String scan = masked.toString();

        int checked = 0;
        int matched = 0;
        List<Flag> flagged = new ArrayList<>();
        List<String> years = new ArrayList<>();
        for (Tok t : tokens(scan)) {
            checked++;
            String numText = t.norm.endsWith("%") ? t.norm.substring(0, t.norm.length() - 1) : t.norm;
            BigDecimal val;
            try {
                val = new BigDecimal(numText);
            } catch (NumberFormatException e) {
                continue;
            }
            int dot = numText.indexOf('.');
            int places = dot < 0 ? 0 : numText.length() - dot - 1;
            String after = scan.substring(t.end).toLowerCase(Locale.ROOT);
            String unit = null;
            BigDecimal mult = null;
            if (t.raw.endsWith("%") || after.startsWith(" per cent") || after.startsWith(" percent")) {
                unit = "%";
            } else {
                String a = after.startsWith(" ") ? after.substring(1) : after;
                for (Map.Entry<String, BigDecimal> e : MULT.entrySet()) {
                    if (a.startsWith(e.getKey()) && (a.length() == e.getKey().length()
                            || !Character.isLetter(a.charAt(e.getKey().length())))) {
                        unit = e.getKey();
                        mult = e.getValue();
                        break;
                    }
                }
                if (unit == null && after.startsWith("x")
                        && (after.length() == 1 || !Character.isLetter(after.charAt(1)))) {
                    unit = "x";
                }
            }
            boolean ok = idx.exact().contains(t.norm) || idx.exact().contains(numText);
            if (!ok && "%".equals(unit)) {
                for (Typed ty : idx.typed()) {
                    if ("FRACTION".equals(ty.unit())
                            && ty.value().movePointRight(2).setScale(places, RoundingMode.HALF_UP).compareTo(val) == 0) {
                        ok = true;
                        break;
                    }
                }
            } else if (!ok && mult != null) {
                for (Typed ty : idx.typed()) {
                    if (ty.value().divide(mult).setScale(places, RoundingMode.HALF_UP).compareTo(val) == 0) {
                        ok = true;
                        break;
                    }
                }
            } else if (!ok) {
                for (Typed ty : idx.typed()) {
                    if (ty.value().setScale(places, RoundingMode.HALF_UP).compareTo(val) == 0) {
                        ok = true;
                        break;
                    }
                }
            }
            if (ok) {
                matched++;
                continue;
            }
            boolean yearLike = unit == null && !t.raw.contains(",") && !t.raw.contains(".")
                    && numText.length() == 4 && val.intValue() >= 1900 && val.intValue() <= 2100;
            if (yearLike) {
                years.add(t.raw);
                continue;
            }
            int cs = Math.max(0, t.start - 40);
            int ce = Math.min(text.length(), t.end + 40);
            flagged.add(new Flag(t.raw.endsWith("%") ? t.raw.substring(0, t.raw.length() - 1) : t.raw,
                    val.toPlainString(), places, unit, t.start, text.substring(cs, ce)));
        }
        // Grade-ladder check: a rating-scale token other than the grades of record is flagged.
        if (!idx.grades().isEmpty()) {
            Matcher g = GRADE.matcher(scan);
            while (g.find()) {
                String tok = g.group(1);
                if (tok.length() < 2 && !"D".equals(tok)) continue; // a bare "A"/"B" is ordinary prose
                if ("D".equals(tok)) continue;
                checked++;
                if (idx.grades().contains(tok)) {
                    matched++;
                } else {
                    int cs = Math.max(0, g.start() - 40);
                    int ce = Math.min(text.length(), g.end() + 40);
                    flagged.add(new Flag(tok, tok, 0, "grade", g.start(), text.substring(cs, ce)));
                }
            }
        }
        return new FigureCheckResult(RULE, packageSha256, checked, matched, flagged, dates, years);
    }
}
