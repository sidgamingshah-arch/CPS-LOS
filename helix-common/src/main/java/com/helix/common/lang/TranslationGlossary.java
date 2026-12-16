package com.helix.common.lang;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The governed financial-terms glossary for machine translation (E3): the {@code TRANSLATION_GLOSSARY} master in
 * config-service, one record per language PAIR (record key {@code <source>-<target>}, e.g. {@code hi-en}),
 * maker-checker like every master. One source of truth for three readers: config-service's payload gate
 * ({@link #validate}), its seed ({@link #defaults}) and origination's translator, which falls back to the same defaults
 * — labelled {@code BUILT_IN_DEFAULT} — when the master cannot be read.
 *
 * <p>Payload: {@code {sourceLanguage, targetLanguage, terms: [{source, target, note?}], illustrative?, active?}}.</p>
 *
 * <p>Applied twice around every translation:</p>
 * <ol>
 *   <li><b>before</b> — the terms the original contains ({@link #termsIn}) are put to the model as required
 *       renderings;</li>
 *   <li><b>after</b> — each required rendering is checked in the translation ({@link #postApply}); a source term the
 *       model left untranslated is replaced by its rendering (applied {@code POST}); a rendering still absent is
 *       reported {@code UNSATISFIED} and lowers the translation's confidence. Nothing else in the text is changed.</li>
 * </ol>
 * <p>No autonomous learning: the glossary changes only through a maker-checker master edit; nothing a model answers or
 * a reviewer accepts is written back into it.</p>
 */
public final class TranslationGlossary {

    public static final String MASTER_TYPE = "TRANSLATION_GLOSSARY";

    private TranslationGlossary() {
    }

    /** One glossary entry. */
    public record Term(String source, String target, String note) {
    }

    /** One term's outcome on one translation: found in the original, then PRE (asked for), POST (replaced) or not met. */
    public record Applied(String source, String target, String outcome) {
        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("source", source);
            m.put("target", target);
            m.put("outcome", outcome);
            return m;
        }
    }

    /** The result of {@link #postApply}: the translation after the post pass, and each term's outcome. */
    public record PostResult(String text, List<Applied> applied) {
        public int satisfied() {
            return (int) applied.stream().filter(a -> !"UNSATISFIED".equals(a.outcome())).count();
        }
    }

    public static String key(String source, String target) {
        return norm(source) + "-" + norm(target);
    }

    // ------------------------------------------------------------------ the shipped glossary (seed + fallback)

    /** Every shipped pair, keyed {@code <source>-<target>}. A fresh copy each call. ILLUSTRATIVE until a linguist and
     *  the bank's credit policy review it. */
    public static Map<String, Map<String, Object>> defaults() {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        String[][] hiEn = {
                {"सावधि ऋण", "term loan"}, {"कार्यशील पूंजी", "working capital"}, {"ऋण", "loan"},
                {"उधारकर्ता", "borrower"}, {"ऋणदाता", "lender"}, {"संपार्श्विक", "collateral"},
                {"प्रतिभूति", "security"}, {"गारंटी", "guarantee"}, {"ब्याज दर", "interest rate"},
                {"तुलन पत्र", "balance sheet"}, {"लाभ और हानि", "profit and loss"}, {"राजस्व", "revenue"},
                {"निवल मूल्य", "net worth"}, {"चालू परिसंपत्तियां", "current assets"},
                {"चालू देयताएं", "current liabilities"}, {"मूलधन", "principal"}, {"किस्त", "instalment"},
                {"स्वीकृति पत्र", "sanction letter"}, {"बंधक", "mortgage"}, {"अनुबंध", "covenant"}};
        out.put("hi-en", pair("hi", "en", hiEn, false));
        out.put("en-hi", pair("en", "hi", hiEn, true));
        String[][] mrEn = {
                {"कर्ज", "loan"}, {"कर्जदार", "borrower"}, {"तारण", "collateral"}, {"व्याज दर", "interest rate"},
                {"ताळेबंद", "balance sheet"}, {"खेळते भांडवल", "working capital"}, {"हमी", "guarantee"}};
        out.put("mr-en", pair("mr", "en", mrEn, false));
        String[][] arEn = {
                {"قرض لأجل", "term loan"}, {"رأس المال العامل", "working capital"}, {"قرض", "loan"},
                {"المقترض", "borrower"}, {"المقرض", "lender"}, {"ضمان", "collateral"}, {"كفالة", "guarantee"},
                {"سعر الفائدة", "interest rate"}, {"الميزانية العمومية", "balance sheet"},
                {"الإيرادات", "revenue"}, {"صافي القيمة", "net worth"}, {"الأصول المتداولة", "current assets"},
                {"الخصوم المتداولة", "current liabilities"}, {"أصل الدين", "principal"}, {"قسط", "instalment"},
                {"خطاب الموافقة", "sanction letter"}, {"رهن", "mortgage"}, {"تعهد", "covenant"}};
        out.put("ar-en", pair("ar", "en", arEn, false));
        out.put("en-ar", pair("en", "ar", arEn, true));
        return out;
    }

    private static Map<String, Object> pair(String src, String tgt, String[][] rows, boolean reverse) {
        List<Object> terms = new ArrayList<>();
        for (String[] r : rows) {
            Map<String, Object> t = new LinkedHashMap<>();
            t.put("source", reverse ? r[1] : r[0]);
            t.put("target", reverse ? r[0] : r[1]);
            terms.add(t);
        }
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("sourceLanguage", src);
        p.put("targetLanguage", tgt);
        p.put("label", LanguageDetector.nameOf(src) + " → " + LanguageDetector.nameOf(tgt) + " financial terms");
        p.put("terms", terms);
        p.put("illustrative", true);
        p.put("active", true);
        p.put("note", "Illustrative seed: to be reviewed by a qualified translator and the bank's credit policy before use");
        return p;
    }

    // ------------------------------------------------------------------ payload gate

    /** {@code null} when the payload is valid, else the reason (config-service turns it into a 400). */
    public static String validate(String recordKey, Map<String, Object> payload) {
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (Boolean.FALSE.equals(p.get("active"))) return null;
        String src = norm(str(p.get("sourceLanguage")));
        String tgt = norm(str(p.get("targetLanguage")));
        if (src.isEmpty() || tgt.isEmpty()) return "sourceLanguage and targetLanguage are required (ISO 639-1 codes)";
        if (!src.matches("[a-z]{2,3}") || !tgt.matches("[a-z]{2,3}")) return "a language is a two- or three-letter ISO 639 code";
        if (src.equals(tgt)) return "sourceLanguage and targetLanguage must differ";
        if (recordKey != null && !key(src, tgt).equals(norm(recordKey))) {
            return "the record key must be '" + key(src, tgt) + "' (source-target)";
        }
        if (!(p.get("terms") instanceof Collection<?> c) || c.isEmpty()) return "terms must be a non-empty list";
        java.util.Set<String> seen = new java.util.HashSet<>();
        int i = 0;
        for (Object o : c) {
            i++;
            if (!(o instanceof Map<?, ?> m)) return "term " + i + " is not an object {source, target}";
            String s = str(m.get("source")).strip();
            String t = str(m.get("target")).strip();
            if (s.isEmpty() || t.isEmpty()) return "term " + i + " needs both source and target";
            if (s.length() > 120 || t.length() > 120) return "term " + i + " is longer than 120 characters";
            if (s.matches(".*[<>{}].*") || t.matches(".*[<>{}].*")) return "term " + i + " carries markup characters";
            if (!seen.add(s.toLowerCase(Locale.ROOT))) return "the source term '" + s + "' is listed twice";
        }
        return null;
    }

    // ------------------------------------------------------------------ apply

    @SuppressWarnings("unchecked")
    public static List<Term> termsOf(Map<String, Object> payload) {
        List<Term> out = new ArrayList<>();
        if (payload == null || !(payload.get("terms") instanceof Collection<?> c)) return out;
        for (Object o : c) {
            if (o instanceof Map<?, ?> m) {
                String s = str(m.get("source")).strip();
                String t = str(m.get("target")).strip();
                if (!s.isEmpty() && !t.isEmpty()) out.add(new Term(s, t, m.get("note") == null ? null : str(m.get("note"))));
            }
        }
        // longest source first, so "term loan" wins over "loan"
        out.sort((a, b) -> Integer.compare(b.source().length(), a.source().length()));
        return out;
    }

    /** The glossary terms the original contains (longest first; a term inside a longer matched term is not repeated). */
    public static List<Term> termsIn(String text, List<Term> terms) {
        List<Term> out = new ArrayList<>();
        if (text == null || terms == null) return out;
        String masked = text;
        for (Term t : terms) {
            Matcher m = pattern(t.source()).matcher(masked);
            if (m.find()) {
                out.add(t);
                masked = m.replaceAll(" ");
            }
        }
        return out;
    }

    /**
     * The post pass over a translation: each required term's rendering present → {@code PRE}; else, when the source
     * term itself is still in the translation, it is replaced by the rendering → {@code POST}; else {@code UNSATISFIED}.
     */
    public static PostResult postApply(String translation, List<Term> required) {
        String out = translation == null ? "" : translation;
        List<Applied> applied = new ArrayList<>();
        for (Term t : required) {
            if (pattern(t.target()).matcher(out).find()) {
                applied.add(new Applied(t.source(), t.target(), "PRE"));
                continue;
            }
            Matcher m = pattern(t.source()).matcher(out);
            if (m.find()) {
                out = m.replaceAll(Matcher.quoteReplacement(t.target()));
                applied.add(new Applied(t.source(), t.target(), "POST"));
            } else {
                applied.add(new Applied(t.source(), t.target(), "UNSATISFIED"));
            }
        }
        return new PostResult(out, applied);
    }

    /** A term as a pattern: case-insensitive; word-bounded for Latin, a plain substring for any other script. */
    static Pattern pattern(String term) {
        boolean latin = term.chars().allMatch(ch -> ch < 0x0250);
        String q = Pattern.quote(term);
        return latin
                ? Pattern.compile("(?<![\\p{L}\\p{N}])" + q + "(?![\\p{L}\\p{N}])", Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE)
                : Pattern.compile(q);
    }

    private static String norm(String s) {
        return s == null ? "" : s.strip().toLowerCase(Locale.ROOT);
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o);
    }
}
