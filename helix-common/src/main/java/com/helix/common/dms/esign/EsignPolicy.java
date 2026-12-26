package com.helix.common.dms.esign;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * U4 lane b: {@code ESIGN_POLICY/DEFAULT}, the e-sign / e-stamp switch (maker-checker; one global record). ONE schema,
 * run by config-service's master gate at submit, bulk and approval, and again by decision-service's registry on every
 * read (an invalid policy is 409 {@code ESIGN_POLICY_INVALID}, nothing sent). CLOSED at every depth.
 *
 * <ul>
 *   <li>{@code enabled} (boolean, required); {@code enabled: true} needs at least one template and one method;</li>
 *   <li>{@code templates}: the {@code DOC_TEMPLATE} codes eligible to be sent;</li>
 *   <li>{@code methods}: a subset of {@link EsignContract#METHODS};</li>
 *   <li>{@code maxSigners} 1-10, {@code maxAttempts} 1-10, {@code maxAnswerBytes} 1 KB-256 KB,
 *       {@code maxArtefactBytes} 1 KB-20 MB (the ceiling is {@link EsignContract#ARTEFACT_CEILING_BYTES});</li>
 *   <li>{@code stamp}: {@code {enabled, articles: [{code, label}], stampBeforeSign: [template codes]}}. While e-stamp is
 *       not built ({@link #STAMP_BUILT} false), {@code stamp.enabled: true} and any {@code stampBeforeSign} template are
 *       refused, so no policy can demand a stamp the code cannot take.</li>
 * </ul>
 * Shipped {@code enabled: false} and {@code illustrative: true}: enabling e-sign waits for the bank's legal review.
 */
public final class EsignPolicy {

    private EsignPolicy() {
    }

    public static final String TYPE = "ESIGN_POLICY";
    public static final String KEY = "DEFAULT";

    /** Whether e-stamp (U4 lane b Tier 2, item 13) is built in this release. */
    public static final boolean STAMP_BUILT = false;

    public static final Set<String> KEYS = Set.of("enabled", "illustrative", "templates", "methods", "maxSigners",
            "maxAttempts", "maxAnswerBytes", "maxArtefactBytes", "stamp", "note");
    public static final Set<String> STAMP_KEYS = Set.of("enabled", "articles", "stampBeforeSign");
    public static final Set<String> ARTICLE_KEYS = Set.of("code", "label");

    static final Pattern TEMPLATE = Pattern.compile("[A-Za-z0-9_.-]{1,80}");
    static final Pattern ARTICLE = Pattern.compile("[A-Z0-9][A-Z0-9_.-]{0,39}");

    /** The master gate: a no-op for every other type; a 400 naming every problem otherwise. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) {
            throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + String.join("; ", p) + ". Nothing was saved.");
        }
    }

    /** One global record: proposed for {@code MasterDataService} (the integrator's); the registry refuses it on read. */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': the e-sign policy is the same in every "
                + "jurisdiction, so a record for jurisdiction '" + jurisdiction.strip() + "' would open a second line "
                + "beside the default one — submit it with no jurisdiction.");
    }

    /** Every problem of the record, for people; empty when it is valid. */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (!KEY.equals(recordKey)) out.add("the only record key is " + KEY);
        unknown(out, p, KEYS, "an ESIGN_POLICY record", "");
        if (!(p.get("enabled") instanceof Boolean)) out.add("enabled is required: true or false");
        if (p.containsKey("illustrative") && !(p.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        if (p.containsKey("note") && !(p.get("note") instanceof String)) out.add("note must be text");
        boolean enabled = Boolean.TRUE.equals(p.get("enabled"));
        List<String> templates = codes(out, p.get("templates"), "templates", TEMPLATE, "a DOC_TEMPLATE code");
        Object m = p.get("methods");
        int methods = 0;
        if (!(m instanceof Collection<?> c)) {
            out.add("methods is required: a list of " + HumanText.list(EsignContract.METHODS));
        } else {
            Set<String> seen = new LinkedHashSet<>();
            for (Object x : c) {
                String s = x == null ? "" : String.valueOf(x);
                if (!EsignContract.METHODS.contains(s)) {
                    out.add("method '" + s + "' is not one of " + HumanText.list(EsignContract.METHODS));
                } else if (!seen.add(s)) {
                    out.add("method '" + s + "' is listed twice");
                }
            }
            methods = seen.size();
        }
        if (enabled && templates.isEmpty()) out.add("enabled: true needs at least one template");
        if (enabled && methods == 0) out.add("enabled: true needs at least one method");
        range(out, p, "maxSigners", 1, 10);
        range(out, p, "maxAttempts", 1, 10);
        range(out, p, "maxAnswerBytes", 1024, 256 * 1024);
        range(out, p, "maxArtefactBytes", 1024, EsignContract.ARTEFACT_CEILING_BYTES);
        Object st = p.get("stamp");
        if (!(st instanceof Map<?, ?> sm)) {
            out.add("stamp is required: {enabled, articles, stampBeforeSign}");
        } else {
            @SuppressWarnings("unchecked") Map<String, Object> s = (Map<String, Object>) sm;
            unknown(out, s, STAMP_KEYS, "stamp", "stamp.");
            if (!(s.get("enabled") instanceof Boolean)) out.add("stamp.enabled is required: true or false");
            Object arts = s.get("articles");
            if (!(arts instanceof Collection<?> ac)) {
                out.add("stamp.articles is required: a list of {code, label}");
            } else {
                Set<String> seen = new LinkedHashSet<>();
                int i = 0;
                for (Object a : ac) {
                    String at = "stamp.articles[" + (i++) + "]";
                    if (!(a instanceof Map<?, ?> am)) {
                        out.add(at + " must be {code, label}");
                        continue;
                    }
                    @SuppressWarnings("unchecked") Map<String, Object> amm = (Map<String, Object>) am;
                    unknown(out, amm, ARTICLE_KEYS, at, at + ".");
                    String code = EsignProviderPolicy.text(amm.get("code"));
                    if (code == null || !ARTICLE.matcher(code).matches()) {
                        out.add(at + ".code must be an upper-case code");
                    } else if (!seen.add(code)) {
                        out.add(at + ".code '" + code + "' is listed twice");
                    }
                    String label = EsignProviderPolicy.text(amm.get("label"));
                    if (label == null || label.length() > 200) out.add(at + ".label is required (at most 200 characters)");
                }
            }
            List<String> before = codes(out, s.get("stampBeforeSign"), "stamp.stampBeforeSign", TEMPLATE,
                    "a DOC_TEMPLATE code");
            if (!STAMP_BUILT) {
                if (Boolean.TRUE.equals(s.get("enabled"))) {
                    out.add("stamp.enabled: true is refused — e-stamp is not built in this release");
                }
                if (!before.isEmpty()) {
                    out.add("stamp.stampBeforeSign must be empty — e-stamp is not built in this release");
                }
            }
        }
        return out;
    }

    private static List<String> codes(List<String> out, Object v, String key, Pattern shape, String what) {
        List<String> codes = new ArrayList<>();
        if (!(v instanceof Collection<?> c)) {
            out.add(key + " is required: a list (empty allowed) of " + what + "s");
            return codes;
        }
        for (Object x : c) {
            String s = x == null ? "" : String.valueOf(x);
            if (!(x instanceof String) || !shape.matcher(s).matches()) {
                out.add(key + " value '" + s + "' is not " + what);
            } else if (codes.contains(s)) {
                out.add(key + " value '" + s + "' is listed twice");
            } else {
                codes.add(s);
            }
        }
        return codes;
    }

    private static void unknown(List<String> out, Map<String, Object> p, Set<String> keys, String what, String prefix) {
        Set<String> u = new TreeSet<>(p.keySet());
        u.removeAll(keys);
        if (!u.isEmpty()) {
            List<String> named = new ArrayList<>();
            for (String k : u) named.add(prefix + k);
            out.add("unknown key" + (named.size() == 1 ? " " : "s ") + HumanText.list(named) + " (" + what
                    + " holds only " + HumanText.sorted(keys) + ")");
        }
    }

    private static void range(List<String> out, Map<String, Object> p, String key, long lo, long hi) {
        Object v = p.get(key);
        Long n = null;
        if (v instanceof Integer || v instanceof Long || v instanceof Short) n = ((Number) v).longValue();
        else if (v instanceof Number num && num.doubleValue() == Math.rint(num.doubleValue())) n = num.longValue();
        if (n == null || n < lo || n > hi) out.add(key + " is required: a whole number from " + lo + " to " + hi);
    }

    /** A whole-number setting of a valid policy. */
    public static long number(Map<String, Object> p, String key) {
        return ((Number) p.get(key)).longValue();
    }
}
