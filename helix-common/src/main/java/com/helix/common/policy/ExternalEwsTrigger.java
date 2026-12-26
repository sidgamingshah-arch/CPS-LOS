package com.helix.common.policy;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * An EXTERNAL early-warning trigger (U3 lane c): an {@code EWS_TRIGGER} record that turns a record the external data
 * hub has landed for the obligor (D3: adverse NEWS, pending LITIGATION) into an early-warning signal. One grammar for
 * two readers: config-service's payload gate ({@link #problems}, at submit, bulk and approval) and portfolio-service's
 * scan ({@link #parse}, on every read — a record that fails it is HELD, never evaluated).
 *
 * <p>A record is external when its key starts with {@value #KEY_PREFIX} or its payload names {@code externalDomain};
 * each requires the other. The key is the signal type. The payload is CLOSED:</p>
 * <pre>
 * { enabled: true | false,
 *   externalDomain: NEWS | LITIGATION,
 *   measure: ADVERSE_ITEMS (NEWS) | PENDING_AS_RESPONDENT | PENDING_CASES (LITIGATION),
 *   thresholds: {amber?: "&gt;=1", red?: "&gt;=3"},   // at least one band; an operator and a whole-number count
 *   lookbackDays?: 1..3650,                            // ADVERSE_ITEMS only: count items published within it
 *   criticality?: LOW | MEDIUM | HIGH, nature?: CODE, description?: text, illustrative?: boolean }
 * </pre>
 * <p>No severity or score key: an external signal is red HIGH (0.8) or amber MEDIUM (0.6), never SEVERE, so the
 * monitoring sweep never opens a collections case on it. Nothing here reads provider text: a signal states counts,
 * bands and the record's provenance only.</p>
 */
public final class ExternalEwsTrigger {

    public static final String MASTER_TYPE = "EWS_TRIGGER";
    public static final String KEY_PREFIX = "EXTERNAL_";
    public static final Pattern KEY = Pattern.compile("^EXTERNAL_[A-Z0-9_]{1,51}$");
    /** An operator and a whole, non-negative count: {@code >=2}, {@code >0}. */
    static final Pattern BAND = Pattern.compile("^\\s*(>=|<=|>|<)\\s*(\\d{1,9})\\s*$");
    static final Pattern CODE = Pattern.compile("^[A-Z][A-Z0-9_]{0,39}$");

    /** The refusal code for a domain an external trigger cannot read. */
    public static final String UNSUPPORTED = "EWS_EXTERNAL_DOMAIN_UNSUPPORTED";
    public static final String NEWS = "NEWS";
    public static final String LITIGATION = "LITIGATION";
    public static final List<String> DOMAINS = List.of(NEWS, LITIGATION);
    public static final String ADVERSE_ITEMS = "ADVERSE_ITEMS";
    public static final String PENDING_AS_RESPONDENT = "PENDING_AS_RESPONDENT";
    public static final String PENDING_CASES = "PENDING_CASES";

    static final Set<String> KEYS = Set.of("enabled", "externalDomain", "measure", "thresholds", "lookbackDays",
            "criticality", "nature", "description", "illustrative");
    static final List<String> CRITICALITY = List.of("LOW", "MEDIUM", "HIGH");

    private ExternalEwsTrigger() {
    }

    /** The measures a domain's landed summary states, in display order. */
    public static List<String> measures(String domain) {
        if (NEWS.equals(domain)) return List.of(ADVERSE_ITEMS);
        if (LITIGATION.equals(domain)) return List.of(PENDING_AS_RESPONDENT, PENDING_CASES);
        return List.of();
    }

    /** True when this record is this lane's to judge at the GATE: an {@code EXTERNAL_} key or an {@code externalDomain}. */
    public static boolean claims(String recordKey, Map<String, Object> payload) {
        return (recordKey != null && recordKey.trim().toUpperCase(Locale.ROOT).startsWith(KEY_PREFIX))
                || namesDomain(payload);
    }

    /**
     * True when the payload names {@code externalDomain}: the scan reads a record as external only then (a record whose
     * key merely starts with {@code EXTERNAL_} may be a plain trigger a bank authored before this grammar existed, which
     * no reader evaluates; it is ignored on read, as before).
     */
    public static boolean namesDomain(Map<String, Object> payload) {
        return payload != null && payload.containsKey("externalDomain");
    }

    /** A band: the operator and the whole-number bound. */
    public record Band(String operator, long bound) {
        public boolean breachedBy(long value) {
            return switch (operator) {
                case ">" -> value > bound;
                case "<" -> value < bound;
                case "<=" -> value <= bound;
                default -> value >= bound;
            };
        }

        @Override
        public String toString() {
            return operator + bound;
        }
    }

    /** A parsed external trigger. {@code amber} / {@code red} may be null (not both); {@code lookbackDays} may be null. */
    public record Trigger(String key, boolean enabled, String domain, String measure, Band amber, Band red,
                          Integer lookbackDays, String criticality) {
    }

    /** The parse of one record: the trigger, or the problems that HOLD it. */
    public record Parsed(Trigger trigger, List<String> problems) {
        public boolean held() {
            return trigger == null;
        }
    }

    /** The record read: a {@link Trigger} when it passes the grammar, else the problems that hold it. */
    public static Parsed parse(String recordKey, Map<String, Object> payload) {
        List<String> problems = problems(recordKey, payload);
        if (!problems.isEmpty()) return new Parsed(null, problems);
        Map<String, Object> p = payload;
        Map<?, ?> th = (Map<?, ?>) p.get("thresholds");
        Number lb = p.get("lookbackDays") instanceof Number n ? n : null;
        return new Parsed(new Trigger(recordKey.trim(), Boolean.TRUE.equals(p.get("enabled")),
                text(p.get("externalDomain")), text(p.get("measure")), band(th.get("amber")), band(th.get("red")),
                lb == null ? null : lb.intValue(), text(p.get("criticality"))), List.of());
    }

    /**
     * Every reason the record cannot be an external trigger, each naming its field, in a stable order; empty when it
     * can — and empty for a record this grammar does not claim (neither an {@code EXTERNAL_} key nor an
     * {@code externalDomain}). The domain's registry record is config's to check (an ACTIVE, counterparty-owned
     * domain landing through its own connector); this grammar knows the two supported codes.
     */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (!claims(recordKey, p)) return out;
        String key = recordKey == null ? "" : recordKey.trim();
        boolean prefixed = key.toUpperCase(Locale.ROOT).startsWith(KEY_PREFIX);
        if (!namesDomain(p)) {
            out.add("an " + KEY_PREFIX + " trigger names its externalDomain (" + String.join(" or ", DOMAINS)
                    + "); a plain trigger takes a key without the " + KEY_PREFIX + " prefix");
            return out;
        }
        if (!prefixed) {
            out.add("a trigger naming externalDomain needs a record key starting " + KEY_PREFIX
                    + " (the key is the signal type)");
            return out;
        }
        if (!KEY.matcher(key).matches()) {
            out.add("the record key must be " + KEY_PREFIX + " followed by 1 to 51 capital letters, digits or underscores");
        }
        if (p.containsKey("conductMetric") || p.containsKey("codes")) {
            out.add("externalDomain cannot stand beside conductMetric or codes: an external trigger reads the hub's"
                    + " landed record, a conduct trigger the core-banking feed");
        }
        for (String k : new java.util.TreeSet<>(p.keySet())) {
            String lower = k.toLowerCase(Locale.ROOT);
            if (lower.contains("severity") || lower.contains("score")) {
                out.add(k + " is not allowed: an external signal's severity is fixed (red HIGH, amber MEDIUM, never"
                        + " SEVERE)");
            } else if (!KEYS.contains(k) && !"conductMetric".equals(k) && !"codes".equals(k)) {
                out.add(k + " is not a key of an external trigger (one of " + String.join(", ", new java.util.TreeSet<>(KEYS)) + ")");
            }
        }
        if (!(p.get("enabled") instanceof Boolean)) out.add("enabled must be true or false");
        String domain = text(p.get("externalDomain"));
        if (domain == null || !DOMAINS.contains(domain)) {
            out.add(UNSUPPORTED + ": externalDomain " + (domain == null ? "(blank)" : domain) + " is not supported; it"
                    + " must be " + String.join(" or ", DOMAINS) + " (the two counterparty domains whose landed summary an"
                    + " early-warning measure reads)");
        } else {
            String measure = text(p.get("measure"));
            if (measure == null || !measures(domain).contains(measure)) {
                out.add("measure must be " + String.join(" or ", measures(domain)) + " for externalDomain " + domain);
            }
        }
        if (!(p.get("thresholds") instanceof Map<?, ?> th)) {
            out.add("thresholds {amber, red} is required: at least one band, such as '>=1'");
        } else {
            boolean any = false;
            for (Object b : th.keySet()) {
                if (!"amber".equals(b) && !"red".equals(b)) out.add("thresholds." + b + " is not a band (amber or red)");
            }
            for (String b : List.of("amber", "red")) {
                Object v = th.get(b);
                if (v == null) continue;
                any = true;
                if (!(v instanceof String) || band(v) == null) {
                    out.add("thresholds." + b + " must read like '>=1': an operator (>=, >, <=, <) and a whole,"
                            + " non-negative count");
                }
            }
            if (!any) out.add("thresholds needs an amber or a red band");
        }
        if (p.containsKey("lookbackDays")) {
            Object lb = p.get("lookbackDays");
            boolean whole = lb instanceof Number n && n.doubleValue() == Math.rint(n.doubleValue())
                    && n.doubleValue() >= 1 && n.doubleValue() <= 3650;
            if (!whole) out.add("lookbackDays must be a whole number of days from 1 to 3650");
            else if (!ADVERSE_ITEMS.equals(text(p.get("measure")))) {
                out.add("lookbackDays applies only to the measure " + ADVERSE_ITEMS);
            }
        }
        if (p.containsKey("criticality") && !CRITICALITY.contains(text(p.get("criticality")))) {
            out.add("criticality must be one of " + String.join(", ", CRITICALITY));
        }
        if (p.containsKey("nature") && (text(p.get("nature")) == null || !CODE.matcher(text(p.get("nature"))).matches())) {
            out.add("nature must be a code such as LAGGING or REAL_TIME");
        }
        if (p.containsKey("description")) {
            String d = p.get("description") instanceof String s ? s : null;
            if (d == null || d.isBlank() || d.length() > 1000 || IndustryOutlookNotes.hasMarkup(d)) {
                out.add("description must be plain text of 1 to 1000 characters, no markup");
            }
        }
        if (p.containsKey("illustrative") && !(p.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        return out;
    }

    /** A band read from its text ({@code ">=3"}), or null when it is not one. */
    public static Band band(Object v) {
        if (!(v instanceof String s)) return null;
        Matcher m = BAND.matcher(s);
        if (!m.matches()) return null;
        return new Band(m.group(1), Long.parseLong(m.group(2)));
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }
}
