package com.helix.common.policy;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The governed book-opportunity scoring policy (F4): the {@code OPPORTUNITY_SCORING} master in config-service,
 * record key {@value #RECORD_KEY}, maker-checker like every master. One source of truth for three readers:
 * config-service's payload gate ({@link #validate}), its seed ({@link #defaults}) and decision-service's scorer,
 * which falls back to the same defaults — labelled {@code BUILT_IN_DEFAULT} — when the master cannot be read.
 *
 * <p>Payload:</p>
 * <pre>
 * { factors: {
 *     RENEWAL_DUE:           {weight, windowDays},          // a limit expires within windowDays
 *     UTILISATION_HEADROOM:  {weight, minHeadroomPct},      // undrawn share of a sanctioned limit
 *     CROSS_SELL_WHITESPACE: {weight, fullAtProducts},      // products the client planning template lists unheld
 *     WALLET_SHARE:          {weight},                      // exposure against the indicative wallet, one currency
 *     CONDUCT_EWS:           {penalty, severeSeverities[]}  // open early-warning signals SUBTRACT
 *     PROPENSITY? {weight, lookbackMonths, components {REPEAT_BORROWING? {share, fullAtApplications}, APPROACH_RESPONSE? {share, minApproaches}}}  // optional positive factor (absent as shipped)
 *   },
 *   bands: {HIGH, MEDIUM},                                  // score thresholds (0..100)
 *   valueChainLeads: {enabled, approverRole,                // supplier / customer leads: off unless enabled
 *                     sources?, gstnMinSharePct?}            // U3 lane c: BORROWER_PROFILE / SCF_PROGRAMME / GSTN
 * }
 * </pre>
 * <p>The positive weights sum to 100, so a score is out of 100 before the conduct / EWS penalty. Every score is
 * {@code Σ weight × signal − penalty × signal}, each signal in [0, 1] computed deterministically from a named read.
 * Nothing here contacts anyone or moves a figure.</p>
 */
public final class OpportunityScoringPolicy {

    public static final String MASTER_TYPE = "OPPORTUNITY_SCORING";
    public static final String RECORD_KEY = "DEFAULT";

    public static final String RENEWAL_DUE = "RENEWAL_DUE";
    public static final String UTILISATION_HEADROOM = "UTILISATION_HEADROOM";
    public static final String CROSS_SELL_WHITESPACE = "CROSS_SELL_WHITESPACE";
    public static final String WALLET_SHARE = "WALLET_SHARE";
    public static final String CONDUCT_EWS = "CONDUCT_EWS";
    /** U5 lane f: an OPTIONAL positive factor, absent from {@link #defaults()}; never an opportunity type. */
    public static final String PROPENSITY = "PROPENSITY";

    /** U3 lane c: the value-chain lead sources a policy may list ({@code valueChainLeads.sources}). */
    public static final String BORROWER_PROFILE = "BORROWER_PROFILE";
    public static final String SCF_PROGRAMME = "SCF_PROGRAMME";
    public static final String GSTN = "GSTN";
    public static final List<String> LEAD_SOURCES = List.of(BORROWER_PROFILE, SCF_PROGRAMME, GSTN);
    /** The sources when the policy states none: today's behaviour. */
    public static final List<String> DEFAULT_LEAD_SOURCES = List.of(BORROWER_PROFILE, SCF_PROGRAMME);

    /** The positive factors, in display order. */
    public static final List<String> POSITIVE_FACTORS = List.of(RENEWAL_DUE, UTILISATION_HEADROOM,
            CROSS_SELL_WHITESPACE, WALLET_SHARE);
    public static final List<String> ALL_FACTORS = List.of(RENEWAL_DUE, UTILISATION_HEADROOM, CROSS_SELL_WHITESPACE,
            WALLET_SHARE, CONDUCT_EWS);
    /** Factors a policy MAY add; when present, a positive factor's weight counts in the 100. */
    public static final List<String> OPTIONAL_FACTORS = List.of(PROPENSITY);
    public static final List<String> KNOWN_FACTORS = List.of(RENEWAL_DUE, UTILISATION_HEADROOM, CROSS_SELL_WHITESPACE,
            WALLET_SHARE, CONDUCT_EWS, PROPENSITY);
    /** PROPENSITY's components: repeat borrowing (origination) and approach response (decision's own actions). */
    public static final String REPEAT_BORROWING = "REPEAT_BORROWING";
    public static final String APPROACH_RESPONSE = "APPROACH_RESPONSE";
    public static final List<String> PROPENSITY_COMPONENTS = List.of(REPEAT_BORROWING, APPROACH_RESPONSE);
    private static final List<String> PROPENSITY_KEYS = List.of("weight", "lookbackMonths", "components");

    private OpportunityScoringPolicy() {
    }

    /** The shipped policy (the seed, and the fallback when the master cannot be read). A fresh copy each call. */
    public static Map<String, Object> defaults() {
        Map<String, Object> factors = new LinkedHashMap<>();
        factors.put(RENEWAL_DUE, map("weight", 30, "windowDays", 90));
        factors.put(UTILISATION_HEADROOM, map("weight", 25, "minHeadroomPct", 25));
        factors.put(CROSS_SELL_WHITESPACE, map("weight", 25, "fullAtProducts", 4));
        factors.put(WALLET_SHARE, map("weight", 20));
        factors.put(CONDUCT_EWS, map("penalty", 40, "severeSeverities", new ArrayList<>(List.of("HIGH", "SEVERE"))));
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "Book opportunity scoring");
        p.put("factors", factors);
        p.put("bands", map("HIGH", 60, "MEDIUM", 30));
        p.put("valueChainLeads", map("enabled", false, "approverRole", "RM_HEAD"));
        return p;
    }

    /**
     * Every reason the payload cannot be used, in a stable order; empty when it can. Every number must be finite: a
     * numeric string is read as its number, so "NaN" / "Infinity" are refused by the check that reads them.
     */
    public static List<String> validate(Map<String, Object> payload) {
        List<String> errors = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (!(p.get("factors") instanceof Map<?, ?> f)) {
            errors.add("factors is required: " + String.join(", ", ALL_FACTORS));
            return errors;
        }
        for (Object k : f.keySet()) {
            if (!KNOWN_FACTORS.contains(String.valueOf(k))) {
                errors.add("factors." + k + " is not a known factor (one of " + String.join(", ", KNOWN_FACTORS) + ")");
            }
        }
        double sum = 0;
        for (String name : POSITIVE_FACTORS) {
            Map<?, ?> one = f.get(name) instanceof Map<?, ?> m ? m : null;
            if (one == null) {
                errors.add("factors." + name + " is required");
                continue;
            }
            Double w = number(one.get("weight"));
            if (w == null || !Double.isFinite(w) || w < 0 || w > 100) {
                errors.add("factors." + name + ".weight must be a number from 0 to 100");
            } else {
                sum += w;
            }
        }
        sum += propensityWeight(f, errors);
        // A non-finite total is refused before the 100 test: NaN compares false with any bound, so it would pass it.
        if (errors.isEmpty() && !Double.isFinite(sum)) {
            errors.add("the positive factor weights must be finite numbers that sum to 100");
        } else if (errors.isEmpty() && Math.abs(sum - 100.0) > 0.0001) {
            errors.add("the positive factor weights must sum to 100 (they sum to " + trim(sum) + ")");
        }
        Map<?, ?> renewal = f.get(RENEWAL_DUE) instanceof Map<?, ?> m ? m : Map.of();
        Double window = number(renewal.get("windowDays"));
        if (window == null || !Double.isFinite(window) || window < 1 || window > 730 || window != Math.floor(window)) {
            errors.add("factors.RENEWAL_DUE.windowDays must be a whole number of days from 1 to 730");
        }
        Map<?, ?> head = f.get(UTILISATION_HEADROOM) instanceof Map<?, ?> m ? m : Map.of();
        Double minHead = number(head.get("minHeadroomPct"));
        if (minHead == null || !Double.isFinite(minHead) || minHead < 0 || minHead >= 100) {
            errors.add("factors.UTILISATION_HEADROOM.minHeadroomPct must be a number from 0 to below 100");
        }
        Map<?, ?> cross = f.get(CROSS_SELL_WHITESPACE) instanceof Map<?, ?> m ? m : Map.of();
        Double full = number(cross.get("fullAtProducts"));
        if (full == null || !Double.isFinite(full) || full < 1 || full > 50 || full != Math.floor(full)) {
            errors.add("factors.CROSS_SELL_WHITESPACE.fullAtProducts must be a whole number from 1 to 50");
        }
        Map<?, ?> ews = f.get(CONDUCT_EWS) instanceof Map<?, ?> m ? m : null;
        if (ews == null) {
            errors.add("factors.CONDUCT_EWS is required (an open early-warning signal must weigh against an approach)");
        } else {
            Double pen = number(ews.get("penalty"));
            if (pen == null || !Double.isFinite(pen) || pen < 0 || pen > 100) {
                errors.add("factors.CONDUCT_EWS.penalty must be a number from 0 to 100");
            }
            if (!(ews.get("severeSeverities") instanceof List<?> sev) || sev.isEmpty()) {
                errors.add("factors.CONDUCT_EWS.severeSeverities must name at least one EWS severity");
            }
        }
        if (f.get(PROPENSITY) instanceof Map<?, ?> prop) validatePropensity(prop, errors);
        Map<?, ?> bands = p.get("bands") instanceof Map<?, ?> m ? m : null;
        Double high = bands == null ? null : number(bands.get("HIGH"));
        Double medium = bands == null ? null : number(bands.get("MEDIUM"));
        if (high == null || medium == null || !Double.isFinite(high) || !Double.isFinite(medium) || medium < 0 || high > 100 || high <= medium) {
            errors.add("bands needs HIGH and MEDIUM with 0 <= MEDIUM < HIGH <= 100");
        }
        Map<?, ?> leads = p.get("valueChainLeads") instanceof Map<?, ?> m ? m : null;
        if (leads == null || !(leads.get("enabled") instanceof Boolean)) {
            errors.add("valueChainLeads.enabled must be true or false (supplier / customer leads are a policy choice)");
        } else if (leads.get("approverRole") == null || String.valueOf(leads.get("approverRole")).isBlank()) {
            errors.add("valueChainLeads.approverRole must name the role that approves a lead");
        }
        if (leads != null && leads.containsKey("sources")) {
            // U3 lane c: the governed sources of value-chain lead candidates; absent = BORROWER_PROFILE + SCF_PROGRAMME.
            if (!(leads.get("sources") instanceof List<?> src) || src.isEmpty()) {
                errors.add("valueChainLeads.sources, when stated, must list at least one of " + String.join(", ", LEAD_SOURCES));
            } else {
                java.util.Set<String> seen = new java.util.HashSet<>();
                for (Object o : src) {
                    String v = String.valueOf(o);
                    if (!LEAD_SOURCES.contains(v)) {
                        errors.add("valueChainLeads.sources names " + v + ", which is not a lead source (one of "
                                + String.join(", ", LEAD_SOURCES) + ")");
                    } else if (!seen.add(v)) {
                        errors.add("valueChainLeads.sources lists " + v + " twice");
                    }
                }
            }
        }
        if (leads != null && leads.containsKey("gstnMinSharePct")) {
            Double share = number(leads.get("gstnMinSharePct"));
            boolean gstnListed = leads.get("sources") instanceof List<?> src && src.stream().anyMatch(o -> GSTN.equals(String.valueOf(o)));
            if (!(leads.get("gstnMinSharePct") instanceof Number) || share == null || !Double.isFinite(share) || share <= 0 || share > 100) {
                errors.add("valueChainLeads.gstnMinSharePct must be a number above 0 and at most 100");
            } else if (!gstnListed) {
                errors.add("valueChainLeads.gstnMinSharePct applies only when valueChainLeads.sources lists GSTN");
            }
        }
        return errors;
    }

    /** A number from a payload value (a Number or a numeric string), else null. */
    public static Double number(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        if (v == null) return null;
        try {
            return Double.parseDouble(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static String trim(double d) {
        return d == Math.floor(d) ? String.valueOf((long) d) : String.valueOf(d);
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }

    // ------------------------------------------------------------------ PROPENSITY (U5 lane f)

    /**
     * PROPENSITY's weight for the 100 rule: 0 when the factor is absent; when present and not an object, or with a
     * weight that is not 0..100, the error is recorded (before the sum check, so the refusal names it alone) and
     * nothing joins the sum.
     */
    private static double propensityWeight(Map<?, ?> f, List<String> errors) {
        if (!f.containsKey(PROPENSITY)) return 0;
        if (!(f.get(PROPENSITY) instanceof Map<?, ?> prop)) {
            errors.add("factors.PROPENSITY must be an object {weight, lookbackMonths, components}");
            return 0;
        }
        Double w = number(prop.get("weight"));
        if (w == null || !Double.isFinite(w) || w < 0 || w > 100) {
            errors.add("factors.PROPENSITY.weight must be a number from 0 to 100");
            return 0;
        }
        return w;
    }

    /** PROPENSITY's closed grammar (the weight is checked with the sum). */
    private static void validatePropensity(Map<?, ?> prop, List<String> errors) {
        for (Object k : prop.keySet()) {
            if (!PROPENSITY_KEYS.contains(String.valueOf(k))) {
                errors.add("factors.PROPENSITY." + k + " is not a known key (one of " + String.join(", ", PROPENSITY_KEYS) + ")");
            }
        }
        Double months = number(prop.get("lookbackMonths"));
        if (months == null || !Double.isFinite(months) || months < 1 || months > 120 || months != Math.floor(months)) {
            errors.add("factors.PROPENSITY.lookbackMonths must be a whole number of months from 1 to 120");
        }
        Map<?, ?> comps = prop.get("components") instanceof Map<?, ?> m ? m : null;
        if (comps == null || comps.isEmpty()) {
            errors.add("factors.PROPENSITY.components must name at least one of " + String.join(", ", PROPENSITY_COMPONENTS));
            return;
        }
        double shares = 0;
        boolean sharesOk = true;
        for (Map.Entry<?, ?> e : comps.entrySet()) {
            String c = String.valueOf(e.getKey());
            if (!PROPENSITY_COMPONENTS.contains(c)) {
                errors.add("factors.PROPENSITY.components." + c + " is not a known component (one of "
                        + String.join(", ", PROPENSITY_COMPONENTS) + ")");
                sharesOk = false;
                continue;
            }
            String limitKey = REPEAT_BORROWING.equals(c) ? "fullAtApplications" : "minApproaches";
            List<String> keys = List.of("share", limitKey);
            if (!(e.getValue() instanceof Map<?, ?> one)) {
                errors.add("factors.PROPENSITY.components." + c + " must be an object {" + String.join(", ", keys) + "}");
                sharesOk = false;
                continue;
            }
            for (Object k : one.keySet()) {
                if (!keys.contains(String.valueOf(k))) {
                    errors.add("factors.PROPENSITY.components." + c + "." + k + " is not a known key (one of "
                            + String.join(", ", keys) + ")");
                }
            }
            Double share = number(one.get("share"));
            if (share == null || !Double.isFinite(share) || share <= 0 || share > 1) {
                errors.add("factors.PROPENSITY.components." + c + ".share must be a number above 0 and at most 1");
                sharesOk = false;
            } else {
                shares += share;
            }
            Double lim = number(one.get(limitKey));
            if (lim == null || !Double.isFinite(lim) || lim < 1 || lim > 50 || lim != Math.floor(lim)) {
                errors.add("factors.PROPENSITY.components." + c + "." + limitKey + " must be a whole number from 1 to 50");
            }
        }
        if (sharesOk && Math.abs(shares - 1.0) > 0.0001) {
            errors.add("the PROPENSITY component shares must sum to 1 (they sum to " + trim(shares) + ")");
        }
    }
}
