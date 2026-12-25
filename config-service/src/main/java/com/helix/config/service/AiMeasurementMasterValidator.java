package com.helix.config.service;

import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * The payload gate for the two Theme C measurement masters. Both enter ACTIVE only through the generic engine's
 * maker-checker (maker != checker, both named); this gate refuses, 400 naming the record, at maker submit and at
 * approval. A no-op for every other master type.
 *
 * <h2>{@code LLM_PRICE} (C4 — the cost of a model call)</h2>
 * One record per provider + model LABEL (the operator's label, never the provider's model identifier):
 * {@code {provider, modelLabel, inputPer1k, outputPer1k, currency, note?}}, record key {@code <provider>:<modelLabel>}.
 * Prices are per 1,000 tokens, non-negative, in one ISO-4217 currency. A call whose provider + label has no record
 * has no governed price: its cost reads "Not stated", never 0.
 *
 * <h2>{@code EVAL_ACCEPTANCE} (C5 — the evaluation harness's acceptance thresholds)</h2>
 * One record per metric, record key = the metric: {@code {metric, comparator, threshold, unit, label, perStratum?,
 * minStratumSize?, illustrative?}}. {@code comparator} is one of {@code >= > <= < ==} or {@code REPORT} (measured
 * and reported, no pass / fail: abstention). {@code threshold} is a ratio in [0, 1] ({@code unit RATIO}); absent only
 * for REPORT. {@code perStratum} (default true): the threshold applies to every stratum, so a pooled score cannot
 * hide an unsafe subgroup.
 */
@Component
public class AiMeasurementMasterValidator {

    public static final String PRICE = "LLM_PRICE";
    public static final String EVAL = "EVAL_ACCEPTANCE";

    private static final Pattern PROVIDER = Pattern.compile("^[a-z][a-z0-9-]{0,31}$");
    private static final Pattern LABEL = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$");
    private static final Pattern CCY = Pattern.compile("^[A-Z]{3}$");
    private static final Pattern METRIC = Pattern.compile("^[a-z][a-z0-9_]{1,63}$");
    static final List<String> COMPARATORS = List.of(">=", ">", "<=", "<", "==", "REPORT");

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        String t = masterType.trim().toUpperCase(Locale.ROOT);
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (PRICE.equals(t)) {
            price(recordKey, p);
        } else if (EVAL.equals(t)) {
            eval(recordKey, p);
        } else if (com.helix.common.retrieval.HybridRetrievalPolicy.TYPE.equals(t)) {
            // U5 lane d: the HYBRID_RETRIEVAL grammar, one schema shared with decision-service's read.
            com.helix.common.retrieval.HybridRetrievalPolicy.validate(t, recordKey, p);
        }
    }

    private static void price(String key, Map<String, Object> p) {
        String provider = str(p.get("provider"));
        String label = str(p.get("modelLabel"));
        if (provider == null || !PROVIDER.matcher(provider).matches()) {
            throw bad(PRICE, key, "payload.provider is required: the provider as the ledger records it, lower case "
                    + "(for example openai, anthropic, azure-openai)");
        }
        if (label == null || !LABEL.matcher(label).matches()) {
            throw bad(PRICE, key, "payload.modelLabel is required: your label for the model (letters, digits, . _ -), "
                    + "the same label the LLM configuration declares");
        }
        if (key == null || !key.equals(provider + ":" + label)) {
            throw bad(PRICE, key, "the record key must be '" + provider + ":" + label + "' (provider:modelLabel)");
        }
        for (String f : List.of("inputPer1k", "outputPer1k")) {
            Object v = p.get(f);
            if (!(v instanceof Number n) || Double.isNaN(n.doubleValue()) || n.doubleValue() < 0) {
                throw bad(PRICE, key, "payload." + f + " is required: the price per 1,000 tokens, a number >= 0");
            }
        }
        String ccy = str(p.get("currency"));
        if (ccy == null || !CCY.matcher(ccy).matches()) {
            throw bad(PRICE, key, "payload.currency is required: one ISO-4217 code in upper case (for example INR)");
        }
    }

    private static void eval(String key, Map<String, Object> p) {
        String metric = str(p.get("metric"));
        if (metric == null || !METRIC.matcher(metric).matches()) {
            throw bad(EVAL, key, "payload.metric is required: a lower-case metric key (for example extraction_accuracy)");
        }
        if (key == null || !key.equals(metric)) {
            throw bad(EVAL, key, "the record key must be the metric itself ('" + metric + "')");
        }
        String cmp = str(p.get("comparator"));
        if (cmp == null || !COMPARATORS.contains(cmp)) {
            throw bad(EVAL, key, "payload.comparator must be one of " + String.join(", ", COMPARATORS));
        }
        Object th = p.get("threshold");
        if ("REPORT".equals(cmp)) {
            if (th != null) {
                throw bad(EVAL, key, "a REPORT metric is measured and reported with no threshold; remove payload.threshold");
            }
        } else if (!(th instanceof Number n) || n.doubleValue() < 0 || n.doubleValue() > 1) {
            throw bad(EVAL, key, "payload.threshold is required: a ratio between 0 and 1 (98% is 0.98)");
        }
        String unit = str(p.get("unit"));
        if (unit != null && !"RATIO".equals(unit)) {
            throw bad(EVAL, key, "payload.unit must be RATIO (thresholds are ratios between 0 and 1)");
        }
        Object min = p.get("minStratumSize");
        if (min != null && (!(min instanceof Number m) || m.intValue() < 1)) {
            throw bad(EVAL, key, "payload.minStratumSize must be a whole number >= 1");
        }
        Object per = p.get("perStratum");
        if (per != null && !(per instanceof Boolean)) {
            throw bad(EVAL, key, "payload.perStratum must be true or false");
        }
        if (str(p.get("label")) == null) {
            throw bad(EVAL, key, "payload.label is required: the metric's name for a person");
        }
    }

    private static String str(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    private static ApiException bad(String type, String key, String why) {
        return ApiException.badRequest(type + " '" + key + "': " + why);
    }
}
