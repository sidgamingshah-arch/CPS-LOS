package com.helix.common.dms.integrity;

import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The validity / expiry gap report (E1), driven by the governed {@link ValidityRules}: which kind of document this is
 * (a valuation report, an insurance policy, a sanction letter), the date its validity runs from or to — read beside
 * one of the rule's labels, never guessed — and, as of a date, whether it is stale, expired or lapsed.
 *
 * <p>Two steps, so the gap report moves with time without re-reading a document: {@link #read} (at store time)
 * records the kind and the governing date with the line it was quoted from; {@link #evaluate} (at store time and
 * again whenever the gap report is asked for) applies the rule in force as of a date. A document of a known kind
 * whose date is not stated beside a recognised label is reported as NOT ASSESSABLE — never as valid.</p>
 */
@Component
public class ValidityCheck {

    /** Dates as Indian credit documents write them; day before month throughout (the assumption is recorded). */
    private static final String MONTHS = "jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?";
    private static final Pattern DATE = Pattern.compile("(?i)\\b(?:"
            + "(\\d{1,2})[\\-/.](\\d{1,2})[\\-/.](\\d{4})"                       // 31-03-2026 / 31/03/2026 / 31.03.2026
            + "|(\\d{4})-(\\d{2})-(\\d{2})"                                       // 2026-03-31
            + "|(\\d{1,2})(?:st|nd|rd|th)?[\\s\\-]+(" + MONTHS + ")[\\s\\-,]+(\\d{4})"   // 31 March 2026 / 31-Mar-2026
            + "|(" + MONTHS + ")\\s+(\\d{1,2})(?:st|nd|rd|th)?,?\\s+(\\d{4})"     // March 31, 2026
            + ")\\b");

    private final ValidityRules rules;

    public ValidityCheck(ValidityRules rules) {
        this.rules = rules;
    }

    /** The governed rules this check applies. */
    public ValidityRules rules() {
        return rules;
    }

    /** What was read from one document: its kind and the governing date(s), with the quoted line. Null kind = none. */
    public Map<String, Object> read(String filename, String text) {
        Map<String, Object> out = new LinkedHashMap<>();
        ValidityRules.Rule best = null;
        int bestScore = 0;
        String name = filename == null ? "" : filename.toLowerCase(Locale.ROOT);
        String head = text == null ? "" : text.substring(0, Math.min(text.length(), 6000)).toLowerCase(Locale.ROOT);
        for (ValidityRules.Rule r : rules.rules()) {
            int score = 0;
            for (String k : r.list("filenameKeywords")) if (name.contains(k.toLowerCase(Locale.ROOT))) score += 2;
            for (String k : r.list("textKeywords")) if (head.contains(k.toLowerCase(Locale.ROOT))) score += 1;
            if (score > bestScore) {
                bestScore = score;
                best = r;
            }
        }
        if (best == null) {
            return out;
        }
        out.put("kind", best.kind());
        out.put("label", best.label());
        out.put("basis", best.basis());
        out.put("ruleSource", best.source());
        if (text == null || text.isBlank()) {
            out.put("dateStated", false);
            out.put("note", "The document holds no readable text, so its " + basisWords(best.basis()) + " could not be read");
            return out;
        }
        Dated d = dateBeside(text, best.list("dateLabels"), "EXPIRY_DATE".equals(best.basis()));
        if (d != null) {
            out.put("dateStated", true);
            out.put("governingDate", d.date().toString());
            out.put("dateLabel", d.label());
            out.put("quote", d.quote());
        } else {
            out.put("dateStated", false);
        }
        if ("VALID_UNTIL".equals(best.basis())) {
            Dated issued = dateBeside(text, best.list("issueDateLabels"), false);
            if (issued != null) {
                out.put("issueDate", issued.date().toString());
                out.put("issueDateLabel", issued.label());
                out.put("issueQuote", issued.quote());
            }
        }
        out.put("dateFormat", "day before month (dd-mm-yyyy) where the order is numeric");
        return out;
    }

    /** The gap finding for what {@link #read} recorded, as of {@code asOf}; null when there is nothing to report. */
    public IntegrityFindingDraft evaluate(Map<String, Object> read, LocalDate asOf) {
        if (read == null || read.get("kind") == null) return null;
        String kind = String.valueOf(read.get("kind"));
        ValidityRules.Rule rule = rules.rule(kind);
        if (rule == null) return null;   // the kind's rule was retired: no gap is asserted
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("kind", kind);
        ev.put("rule", rule.source());
        ev.put("asOf", asOf.toString());
        String label = rule.label();
        LocalDate date = parseIso(read.get("governingDate"));
        if (read.get("quote") != null) ev.put("quote", read.get("quote"));
        switch (rule.basis()) {
            case "REPORT_DATE" -> {
                Integer max = rule.intOf("maxAgeDays");
                ev.put("maxAgeDays", max);
                if (date == null || max == null) return notStated(label, rule, ev);
                ev.put("reportDate", date.toString());
                long age = ChronoUnit.DAYS.between(date, asOf);
                ev.put("ageDays", age);
                LocalDate staleOn = date.plusDays(max);
                ev.put("staleFrom", staleOn.toString());
                if (asOf.isAfter(staleOn)) {
                    return IntegrityFindingDraft.of("VALIDITY", "VALUATION_REPORT_STALE", "WARN",
                            label + " dated " + date + " is " + age + " days old — older than the governed maximum of " + max + " days", ev);
                }
                Integer warn = rule.intOf("warnWithinDays");
                if (warn != null && !asOf.isBefore(staleOn.minusDays(warn))) {
                    return IntegrityFindingDraft.of("VALIDITY", "VALUATION_REPORT_NEARING_MAX_AGE", "INFO",
                            label + " dated " + date + " reaches the governed maximum age on " + staleOn, ev);
                }
                return null;
            }
            case "EXPIRY_DATE" -> {
                if (date == null) return notStated(label, rule, ev);
                ev.put("expiryDate", date.toString());
                if (asOf.isAfter(date)) {
                    ev.put("daysPastExpiry", ChronoUnit.DAYS.between(date, asOf));
                    return IntegrityFindingDraft.of("VALIDITY", "INSURANCE_EXPIRED", "WARN",
                            label + " expired on " + date, ev);
                }
                Integer warn = rule.intOf("warnWithinDays");
                if (warn != null && !asOf.isBefore(date.minusDays(warn))) {
                    return IntegrityFindingDraft.of("VALIDITY", "INSURANCE_EXPIRING", "INFO",
                            label + " expires on " + date + " (within " + warn + " days)", ev);
                }
                return null;
            }
            case "VALID_UNTIL" -> {
                LocalDate until = date;
                if (until == null) {
                    LocalDate issued = parseIso(read.get("issueDate"));
                    Integer days = rule.intOf("validityDays");
                    if (issued != null && days != null) {
                        until = issued.plusDays(days);
                        ev.put("issueDate", issued.toString());
                        ev.put("validityDays", days);
                        if (read.get("issueQuote") != null) ev.put("quote", read.get("issueQuote"));
                        ev.put("validUntilDerivedFrom", "issue date + governed validity days");
                    }
                }
                if (until == null) return notStated(label, rule, ev);
                ev.put("validUntil", until.toString());
                if (asOf.isAfter(until)) {
                    ev.put("daysLapsed", ChronoUnit.DAYS.between(until, asOf));
                    return IntegrityFindingDraft.of("VALIDITY", "SANCTION_LETTER_LAPSED", "WARN",
                            label + " was valid until " + until + " and has lapsed", ev);
                }
                Integer warn = rule.intOf("warnWithinDays");
                if (warn != null && !asOf.isBefore(until.minusDays(warn))) {
                    return IntegrityFindingDraft.of("VALIDITY", "SANCTION_LETTER_EXPIRING", "INFO",
                            label + " is valid until " + until, ev);
                }
                return null;
            }
            default -> {
                return null;
            }
        }
    }

    private static IntegrityFindingDraft notStated(String label, ValidityRules.Rule rule, Map<String, Object> ev) {
        ev.put("dateLabelsLookedFor", rule.list("dateLabels"));
        return IntegrityFindingDraft.of("VALIDITY", "VALIDITY_DATE_NOT_STATED", "INFO",
                "The document reads as a " + label.toLowerCase(Locale.ROOT) + ", but its " + basisWords(rule.basis())
                        + " is not stated beside a recognised label — its validity is NOT ASSESSABLE (not assumed valid)", ev);
    }

    private static String basisWords(String basis) {
        return switch (basis) {
            case "EXPIRY_DATE" -> "expiry date";
            case "VALID_UNTIL" -> "validity date";
            default -> "report date";
        };
    }

    private record Dated(LocalDate date, String label, String quote) {
    }

    /**
     * The first date that follows one of the labels (within the same line or the next one). With {@code lastOfRange}
     * a "from X to Y" range on that line yields Y (an insurance period ends on its second date).
     */
    private static Dated dateBeside(String text, List<String> labels, boolean lastOfRange) {
        String low = text.toLowerCase(Locale.ROOT);
        Dated best = null;
        int bestAt = Integer.MAX_VALUE;
        for (String label : labels) {
            String l = label.toLowerCase(Locale.ROOT);
            int from = 0;
            while (true) {
                int at = indexOfWord(low, l, from);
                if (at < 0) break;
                from = at + l.length();
                int lineEnd = low.indexOf('\n', from);
                int nextEnd = lineEnd < 0 ? low.length() : low.indexOf('\n', lineEnd + 1);
                if (nextEnd < 0) nextEnd = low.length();
                int windowEnd = Math.min(nextEnd, from + 160);
                String window = text.substring(from, windowEnd);
                Matcher m = DATE.matcher(window);
                LocalDate found = null;
                while (m.find()) {
                    LocalDate d = toDate(m);
                    if (d == null) continue;
                    found = d;
                    if (!lastOfRange) break;
                }
                if (found != null && at < bestAt) {
                    bestAt = at;
                    int ls = text.lastIndexOf('\n', at);
                    int le = text.indexOf('\n', from);
                    String quote = text.substring(ls < 0 ? 0 : ls + 1, le < 0 ? text.length() : le).strip();
                    best = new Dated(found, label, quote.length() > 200 ? quote.substring(0, 200) : quote);
                    break;
                }
            }
        }
        return best;
    }

    private static int indexOfWord(String hay, String needle, int from) {
        int at = hay.indexOf(needle, from);
        while (at >= 0) {
            boolean startOk = at == 0 || !Character.isLetterOrDigit(hay.charAt(at - 1));
            int end = at + needle.length();
            boolean endOk = end >= hay.length() || !Character.isLetter(hay.charAt(end));
            if (startOk && endOk) return at;
            at = hay.indexOf(needle, at + 1);
        }
        return -1;
    }

    private static LocalDate toDate(Matcher m) {
        try {
            if (m.group(1) != null) {
                return LocalDate.of(Integer.parseInt(m.group(3)), Integer.parseInt(m.group(2)), Integer.parseInt(m.group(1)));
            }
            if (m.group(4) != null) {
                return LocalDate.of(Integer.parseInt(m.group(4)), Integer.parseInt(m.group(5)), Integer.parseInt(m.group(6)));
            }
            if (m.group(7) != null) {
                return LocalDate.of(Integer.parseInt(m.group(9)), month(m.group(8)), Integer.parseInt(m.group(7)));
            }
            if (m.group(10) != null) {
                return LocalDate.of(Integer.parseInt(m.group(12)), month(m.group(10)), Integer.parseInt(m.group(11)));
            }
        } catch (Exception e) {
            return null;
        }
        return null;
    }

    private static int month(String s) {
        String m = s.toLowerCase(Locale.ROOT).substring(0, 3);
        return List.of("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec").indexOf(m) + 1;
    }

    static LocalDate parseIso(Object v) {
        if (v == null) return null;
        try {
            return LocalDate.parse(String.valueOf(v), DateTimeFormatter.ISO_LOCAL_DATE);
        } catch (Exception e) {
            return null;
        }
    }

    /** Every finding for the list a gap report shows (a convenience for callers holding several reads). */
    public List<IntegrityFindingDraft> evaluateAll(List<Map<String, Object>> reads, LocalDate asOf) {
        List<IntegrityFindingDraft> out = new ArrayList<>();
        for (Map<String, Object> r : reads) {
            IntegrityFindingDraft f = evaluate(r, asOf);
            if (f != null) out.add(f);
        }
        return out;
    }
}
