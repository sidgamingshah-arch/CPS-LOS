package com.helix.decision.service;

import com.helix.common.lang.ShippedLanguage;
import com.helix.decision.client.UpstreamClient.MasterRecordDto;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Theme O (week 4, lane c): the governed clause text of a customer-facing document ({@code DOC_CLAUSE_TEXT}, record
 * key {@code <lang>:<clauseKey>}), read once per generation and rendered with the deal's values.
 *
 * <p>A record's payload is {@code {language, clauseKey, title?, variants: [{requires: [<var>...], body}], labels?}}. The
 * first variant whose {@code requires} are all present wins; "present" is the test the Java renderer applied before the
 * text moved into the master (a non-null value; a non-empty {@code facilities} / {@code conditions} list). The body is
 * then processed in a fixed order: {@code &}, {@code <} and {@code >} are escaped (apostrophes stay raw, as before);
 * {@code **x**} becomes {@code <b>x</b>}; the placeholders are substituted in ONE pass, so a value is never expanded
 * again. Each placeholder is the helper expression the Java renderer used ({@code fmt}, {@code percent}, {@code h}) with
 * its absent-value default, unchanged.</p>
 *
 * <p>In a non-shipped language column every figure sits in {@code <bdi dir="ltr">} (Western digits) and every data value
 * in {@code <bdi>}: the legal name, codes and condition titles are quoted verbatim, never translated.</p>
 *
 * <p>No model reads or writes any of this: generation stays SYSTEM / engine.</p>
 */
final class ClauseTexts {

    static final String MASTER = "DOC_CLAUSE_TEXT";

    /** The variables a variant may require (the Java renderer's presence tests). */
    static final Set<String> REQUIRABLE = Set.of("borrower", "currency", "amount", "tenorMonths", "grade", "rate",
            "raroc", "jurisdiction", "facilities", "conditions", "charges");

    /** The placeholders a body may name: the closed set. */
    static final Set<String> PLACEHOLDERS = Set.of("borrower", "currency", "amount", "tenorMonths", "grade", "rate",
            "raroc", "jurisdiction", "facilitiesTable", "conditionsList", "chargesTable");

    /** Placeholders whose value is a figure (wrapped {@code <bdi dir="ltr">} in a right-to-left column). */
    private static final Set<String> FIGURES = Set.of("amount", "tenorMonths", "rate", "raroc");

    static final Pattern PLACEHOLDER = Pattern.compile("\\{\\{\\s*([A-Za-z0-9_]+)\\s*}}");
    private static final Pattern BOLD = Pattern.compile("\\*\\*(.+?)\\*\\*");
    /** A figure written into a non-shipped body (a day count, a percentage): Western digits, kept left to right. */
    private static final Pattern LITERAL_FIGURE = Pattern.compile("\\d+(?:[.,]\\d+)*%?");

    /** The English table headers of {@code approved_facilities}, the Java renderer's own. */
    static final Map<String, String> EN_TABLE_LABELS = labels("Facility", "Type", "Amount", "Tenor (months)",
            "Indicative rate");

    private final Map<String, Map<String, Object>> records;

    private ClauseTexts(Map<String, Map<String, Object>> records) {
        this.records = records;
    }

    /** The ACTIVE records of the master (a record whose payload says {@code active: false} is retired). */
    static ClauseTexts of(List<MasterRecordDto> recs) {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        for (MasterRecordDto r : recs == null ? List.<MasterRecordDto>of() : recs) {
            if (r == null || r.recordKey() == null || r.payload() == null) continue;
            if (Boolean.FALSE.equals(r.payload().get("active"))) continue;
            // Clause text is global (week-4 decision 8): a jurisdiction-scoped row is ignored, never let to replace
            // the global text for every deal (the list holds every jurisdiction's rows, ordered by key only).
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) continue;
            out.put(r.recordKey().strip().toLowerCase(Locale.ROOT), r.payload());
        }
        return new ClauseTexts(out);
    }

    /** The ACTIVE record of {@code clauseKey} in {@code lang}, or null. The clause key is matched in lower case. */
    Map<String, Object> record(String lang, String clauseKey) {
        if (lang == null || clauseKey == null) return null;
        return records.get(lang.toLowerCase(Locale.ROOT) + ":" + clauseKey.toLowerCase(Locale.ROOT));
    }

    /** The record's title in {@code lang}, or null when it states none. */
    String title(String lang, String clauseKey) {
        Map<String, Object> r = record(lang, clauseKey);
        return r != null && r.get("title") instanceof String t && !t.isBlank() ? t : null;
    }

    /**
     * The rendered body of {@code clauseKey} in {@code lang}, or null when no ACTIVE record holds it (or no variant
     * applies). The caller renders the shipped "populate from template" text for a missing English clause.
     */
    @SuppressWarnings("unchecked")
    String render(String lang, String clauseKey, Map<String, Object> vars, Values v) {
        Map<String, Object> rec = record(lang, clauseKey);
        if (rec == null || !(rec.get("variants") instanceof List<?> variants)) return null;
        String body = null;
        for (Object o : variants) {
            if (!(o instanceof Map<?, ?> m) || !(m.get("body") instanceof String b)) continue;
            List<?> req = m.get("requires") instanceof List<?> l ? l : List.of();
            boolean ok = true;
            for (Object need : req) {
                if (!present(vars, String.valueOf(need))) { ok = false; break; }
            }
            if (ok) { body = b; break; }
        }
        if (body == null) return null;
        // Every second column, whatever its direction (U3 lane f: ltr too), isolates figures and values in <bdi>.
        boolean rtlColumn = !ShippedLanguage.is(lang);
        String s = body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
        if (rtlColumn) s = LITERAL_FIGURE.matcher(s).replaceAll(mr -> Matcher.quoteReplacement(
                "<bdi dir=\"ltr\">" + mr.group() + "</bdi>"));
        s = BOLD.matcher(s).replaceAll("<b>$1</b>");
        Map<String, String> tableLabels = rec.get("labels") instanceof Map<?, ?> lm
                ? (Map<String, String>) (Map<?, ?>) lm : null;
        Function<String, String> value = name -> {
            String raw = switch (name) {
                case "borrower" -> v.h(vars.getOrDefault("borrower", "the Borrower"));
                case "currency" -> v.h(vars.getOrDefault("currency", "INR"));
                case "amount" -> v.fmt(vars.getOrDefault("amount", 0));
                case "tenorMonths" -> v.h(vars.getOrDefault("tenorMonths", 0));
                case "grade" -> v.h(vars.getOrDefault("grade", "—"));
                case "rate" -> v.percent(vars.getOrDefault("rate", null));
                case "raroc" -> v.percent(vars.getOrDefault("raroc", null));
                case "jurisdiction" -> v.h(vars.getOrDefault("jurisdiction", "India"));
                case "facilitiesTable" -> v.facilitiesTable(vars, tableLabels == null ? EN_TABLE_LABELS : tableLabels,
                        rtlColumn);
                case "conditionsList" -> v.conditionsList(vars, rtlColumn);
                case "chargesTable" -> com.helix.decision.charges.ChargesClauseTable.render(vars, v::h);
                default -> null;
            };
            if (raw == null) return null;
            if (!rtlColumn || "facilitiesTable".equals(name) || "conditionsList".equals(name)) return raw;
            return FIGURES.contains(name) ? "<bdi dir=\"ltr\">" + raw + "</bdi>" : "<bdi>" + raw + "</bdi>";
        };
        Matcher m = PLACEHOLDER.matcher(s);
        StringBuilder out = new StringBuilder();
        while (m.find()) {
            String val = value.apply(m.group(1));
            m.appendReplacement(out, Matcher.quoteReplacement(val == null ? m.group() : val));
        }
        m.appendTail(out);
        return out.toString();
    }

    /** The clause keys of {@code keys} with no ACTIVE text in {@code lang}, in order. */
    List<String> missing(String lang, List<String> keys) {
        List<String> out = new ArrayList<>();
        for (String k : keys) if (record(lang, k) == null) out.add(k);
        return out;
    }

    /** The Java renderer's presence test: a non-null value; a non-empty facilities / conditions list. */
    static boolean present(Map<String, Object> vars, String name) {
        Object o = vars.get(name);
        if ("facilities".equals(name) || "conditions".equals(name) || "charges".equals(name)) {
            return o instanceof List<?> l && !l.isEmpty();
        }
        return o != null;
    }

    static Map<String, String> labels(String facility, String type, String amount, String tenor, String rate) {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("facility", facility);
        m.put("type", type);
        m.put("amount", amount);
        m.put("tenor", tenor);
        m.put("rate", rate);
        return m;
    }

    /** The helper expressions a placeholder is rendered with (DocGenService's own). */
    interface Values {
        String h(Object v);

        String fmt(Object amount);

        String percent(Object rate);

        String facilitiesTable(Map<String, Object> vars, Map<String, String> labels, boolean rtlColumn);

        String conditionsList(Map<String, Object> vars, boolean rtlColumn);
    }
}
