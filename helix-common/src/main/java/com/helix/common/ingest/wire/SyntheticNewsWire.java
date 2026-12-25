package com.helix.common.ingest.wire;

import java.math.BigDecimal;
import java.net.URI;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * {@code SYNTH_NEWS_WIRE_1}: a SYNTHETIC media wire shape for the NEWS domain (U4 lane e). Invented field names — no
 * licensed schema. Envelope: {@link SyntheticWire}. Sends and requires {@code legalName}.
 *
 * <pre>
 * body.sntScale ("-1..1"; required whenever an item states a sentiment — a scale is never assumed or converted)
 * body.it[] {hl (headline), pb (publisher), pd (published, dd-MM-yyyy), u (url, http / https only), snt (sentiment),
 *            cat (category code)}
 * cat: ADV ADVERSE · BUS BUSINESS · REG REGULATORY · GEN GENERAL   (required, a closed-table code)
 * </pre>
 * The canonical {@code data} is {@code {items[]}}: the NEWS connector's fields. The connector computes {@code adverse};
 * the mapping never states it. Headlines and publishers are data: landed as text, never interpreted.
 */
final class SyntheticNewsWire extends SyntheticWire {

    static final Map<String, String> CATEGORY = Map.of("ADV", "ADVERSE", "BUS", "BUSINESS", "REG", "REGULATORY",
            "GEN", "GENERAL");
    static final String SCALE = "-1..1";

    @Override
    public String code() {
        return "SYNTH_NEWS_WIRE_1";
    }

    @Override
    public String domain() {
        return "NEWS";
    }

    @Override
    public List<String> sends() {
        return keys("legalName");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("legalName");
    }

    @Override
    Map<String, Object> data(Map<String, Object> body) {
        if (!(body.get("it") instanceof List<?>)) throw f.bad("body.it", "must be stated as a list (empty when there is no item)");
        String scale = f.text(body, "body", "sntScale", false);
        if (scale != null && !SCALE.equals(scale)) {
            throw f.bad("body.sntScale", "states a sentiment scale other than " + SCALE + "; a scale is never converted");
        }
        List<Map<String, Object>> items = new ArrayList<>();
        List<Map<String, Object>> it = f.list(body, "body", "it");
        for (int i = 0; i < it.size(); i++) {
            Map<String, Object> n = it.get(i);
            String w = "body.it[" + i + "]";
            BigDecimal snt = signed(n, w, "snt");
            if (snt != null && scale == null) {
                throw f.bad("body.sntScale", "is required when an item states a sentiment; a scale is never assumed");
            }
            items.add(compact("headline", f.text(n, w, "hl", true), "publisher", f.text(n, w, "pb", false),
                    "publishedOn", f.date(n, w, "pd", DATE, false), "url", url(n, w), "sentiment", snt,
                    "category", f.code(n, w, "cat", CATEGORY, true)));
        }
        return compact("items", items);
    }

    /** An http / https address, as stated; any other scheme (or an unreadable address) is unusable. */
    private String url(Map<String, Object> n, String w) {
        String u = f.text(n, w, "u", false);
        if (u == null) return null;
        String scheme;
        try {
            scheme = URI.create(u).getScheme();
        } catch (IllegalArgumentException e) {
            throw f.bad(w + ".u", "is not a readable web address");
        }
        String s = scheme == null ? "" : scheme.toLowerCase(Locale.ROOT);
        if (!s.equals("http") && !s.equals("https")) throw f.bad(w + ".u", "must be an http or https address");
        return u;
    }

    /** A signed JSON number, read verbatim (the connector checks the -1..1 range); a text or non-finite is unusable. */
    private BigDecimal signed(Map<String, Object> m, String where, String key) {
        Object v = m.get(key);
        if (v == null) return null;
        if (v instanceof BigDecimal b) return b;
        if (v instanceof java.math.BigInteger b) return new BigDecimal(b);
        if (v instanceof Long || v instanceof Integer || v instanceof Short || v instanceof Byte) {
            return BigDecimal.valueOf(((Number) v).longValue());
        }
        if (v instanceof Double || v instanceof Float) {
            double x = ((Number) v).doubleValue();
            if (Double.isNaN(x) || Double.isInfinite(x)) throw f.bad(where + "." + key, "must be a finite number");
            return BigDecimal.valueOf(x);
        }
        throw f.bad(where + "." + key, "must be a JSON number");
    }
}
