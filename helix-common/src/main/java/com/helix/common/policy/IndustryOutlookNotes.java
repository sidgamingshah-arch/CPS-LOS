package com.helix.common.policy;

import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Industry outlook notes (U3 lane c): the {@code INDUSTRY_OUTLOOK} master in config-service, one record per note,
 * maker-checker like every master. A bank authors each note with its source and source date; none ships. One grammar
 * for config-service's gate ({@link #problems}) and decision-service's read ({@link #parse}, where a record that fails
 * is HELD and listed, never quoted). The record's jurisdiction is the note's scope (none = every jurisdiction).
 *
 * <p>Record key: the note code, {@code ^[A-Z][A-Z0-9_]{1,39}$}. Payload, CLOSED:</p>
 * <pre>
 * { sector: CODE (matched exactly against the industry view's sector),
 *   headline: plain text 1..200, text: plain text 1..4000, source: who published it 1..300,
 *   sourceDate: ISO date not after today (UTC), reviewBy?: ISO date on or after sourceDate,
 *   outlook?: a value of the CODE_VALUE SECTOR_OUTLOOK list, illustrative?: boolean, active?: boolean }
 * </pre>
 * <p>{@code active: false} is a note not in force anywhere. Every value is quoted verbatim; nothing summarises, ranks or
 * scores a note.</p>
 */
public final class IndustryOutlookNotes {

    public static final String MASTER_TYPE = "INDUSTRY_OUTLOOK";
    /** The governed CODE_VALUE list a note's outlook is drawn from. */
    public static final String OUTLOOK_LIST = "SECTOR_OUTLOOK";
    public static final Pattern NOTE_CODE = Pattern.compile("^[A-Z][A-Z0-9_]{1,39}$");
    public static final Pattern SECTOR = Pattern.compile("^[A-Z][A-Z0-9_]{1,59}$");
    static final Pattern MARKUP = Pattern.compile("<\\s*/?\\s*[A-Za-z!?]");
    static final Set<String> KEYS = Set.of("sector", "headline", "text", "source", "sourceDate", "outlook", "reviewBy",
            "illustrative", "active");

    private IndustryOutlookNotes() {
    }

    /** True when a text carries markup: {@code <} followed by a letter (or {@code /}, {@code !}, {@code ?}). */
    public static boolean hasMarkup(String s) {
        return s != null && MARKUP.matcher(s).find();
    }

    /** One note as read: every value verbatim. {@code outlook} and {@code reviewBy} may be null. */
    public record Note(String code, String sector, String headline, String text, String source, LocalDate sourceDate,
                       String outlook, LocalDate reviewBy, boolean illustrative, boolean active) {
        public boolean reviewOverdue(LocalDate today) {
            return reviewBy != null && reviewBy.isBefore(today);
        }
    }

    /** A read: the note, or the problems that hold it. */
    public record Parsed(Note note, List<String> problems) {
        public boolean held() {
            return note == null;
        }
    }

    /**
     * The record read. The outlook vocabulary is NOT re-checked here (a reader has no in-process code list): the gate
     * checked it at submit and approval; an outlook is quoted as stored.
     */
    public static Parsed parse(String recordKey, Map<String, Object> payload, LocalDate today) {
        List<String> problems = check(recordKey, payload, null, false, today);
        if (!problems.isEmpty()) return new Parsed(null, problems);
        Map<String, Object> p = payload;
        return new Parsed(new Note(recordKey.trim(), text(p.get("sector")), (String) p.get("headline"),
                (String) p.get("text"), (String) p.get("source"), LocalDate.parse(text(p.get("sourceDate"))),
                text(p.get("outlook")), p.get("reviewBy") == null ? null : LocalDate.parse(text(p.get("reviewBy"))),
                Boolean.TRUE.equals(p.get("illustrative")), !Boolean.FALSE.equals(p.get("active"))), List.of());
    }

    /** Today in UTC, the day a source date is judged against. */
    public static LocalDate todayUtc() {
        return LocalDate.now(ZoneOffset.UTC);
    }

    /**
     * Every reason the record cannot be a note, each naming its field, in a stable order; empty when it can.
     *
     * @param outlooks the ACTIVE {@code SECTOR_OUTLOOK} values; {@code null} when the list is not active (a stated
     *                 outlook is then refused, never accepted unchecked)
     */
    public static List<String> problems(String recordKey, Map<String, Object> payload, Collection<String> outlooks,
                                        LocalDate today) {
        return check(recordKey, payload, outlooks, true, today);
    }

    private static List<String> check(String recordKey, Map<String, Object> payload, Collection<String> outlooks,
                                      boolean checkOutlook, LocalDate today) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        String key = recordKey == null ? "" : recordKey.trim();
        if (!NOTE_CODE.matcher(key).matches()) {
            out.add("the record key is the note code: a capital letter, then 1 to 39 capital letters, digits or underscores");
        }
        for (String k : new java.util.TreeSet<>(p.keySet())) {
            if (!KEYS.contains(k)) {
                out.add(k + " is not a key of an industry outlook note (one of " + String.join(", ", new java.util.TreeSet<>(KEYS)) + ")");
            }
        }
        String sector = p.get("sector") instanceof String s ? s.trim() : null;
        if (sector == null || !SECTOR.matcher(sector).matches()) {
            out.add("sector is required: a code such as STEEL (a capital letter, then 1 to 59 capital letters, digits or"
                    + " underscores), matched exactly against the industry view's sector");
        }
        plain(out, p, "headline", 200);
        plain(out, p, "text", 4000);
        plain(out, p, "source", 300);
        LocalDate source = date(out, p, "sourceDate", true);
        if (source != null && today != null && source.isAfter(today)) {
            out.add("sourceDate " + source + " is after today (" + today + "): a note quotes what was already published");
        }
        LocalDate review = date(out, p, "reviewBy", false);
        if (review != null && source != null && review.isBefore(source)) {
            out.add("reviewBy " + review + " is before sourceDate " + source);
        }
        if (p.containsKey("outlook")) {
            String o = p.get("outlook") instanceof String s ? s.trim() : null;
            if (o == null || o.isEmpty()) {
                out.add("outlook, when stated, is a value of the CODE_VALUE " + OUTLOOK_LIST + " list");
            } else if (checkOutlook) {
                if (outlooks == null) {
                    out.add("outlook " + o + " cannot be checked: the CODE_VALUE " + OUTLOOK_LIST + " list is not active");
                } else if (!outlooks.contains(o)) {
                    out.add("outlook " + o + " is not a value of the CODE_VALUE " + OUTLOOK_LIST + " list ("
                            + String.join(", ", outlooks) + ")");
                }
            }
        }
        for (String b : List.of("illustrative", "active")) {
            if (p.containsKey(b) && !(p.get(b) instanceof Boolean)) out.add(b + " must be true or false");
        }
        return out;
    }

    private static void plain(List<String> out, Map<String, Object> p, String field, int max) {
        Object v = p.get(field);
        if (!(v instanceof String s) || s.isBlank()) {
            out.add(field + " is required: plain text of 1 to " + max + " characters");
        } else if (s.length() > max) {
            out.add(field + " is " + s.length() + " characters long; at most " + max);
        } else if (hasMarkup(s)) {
            out.add(field + " carries markup; a note is plain text");
        }
    }

    private static LocalDate date(List<String> out, Map<String, Object> p, String field, boolean required) {
        Object v = p.get(field);
        if (v == null) {
            if (required) out.add(field + " is required: an ISO date (yyyy-MM-dd)");
            return null;
        }
        if (!(v instanceof String s)) {
            out.add(field + " must be an ISO date (yyyy-MM-dd)");
            return null;
        }
        try {
            return LocalDate.parse(s.trim());
        } catch (DateTimeParseException e) {
            out.add(field + " " + s + " is not an ISO date (yyyy-MM-dd)");
            return null;
        }
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }
}
