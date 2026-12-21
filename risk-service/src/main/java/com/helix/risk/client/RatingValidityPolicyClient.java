package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.helix.risk.service.MasterScale;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Reads the {@code RATING_VALIDITY_POLICY} config master — how long a confirmed rating stays
 * valid before it must be reviewed, how much grace it gets before the review is overdue, when an
 * overdue review escalates, and the cap on a single deferral.
 *
 * <p><b>No month count lives in this service.</b> When config-service is unreachable, no record
 * exists for the requested key/jurisdiction, or no rule matches the rating, this client returns
 * an EMPTY optional and the caller <b>skips</b> the rating. It never invents a validity period:
 * a defaulted one would either raise review work nobody's policy asked for, or (worse) silently
 * declare a rating valid for a period the bank never approved.</p>
 *
 * <p>Record selection: the ACTIVE records of the type, filtered to the requested {@code recordKey},
 * preferring an exact jurisdiction match and falling back to the jurisdiction-agnostic default
 * record. Rules are ordered and first-match-wins; a rule matches when ALL of its present
 * conditions hold. Condition keys: {@code segmentIn}, {@code gradeIn}, {@code gradeWorseThan}
 * (the shared {@link MasterScale} ladder), {@code pdGte}, {@code pdLte}. An UNKNOWN condition key
 * makes the rule NOT match (and logs a warning) — a config typo then falls through to the
 * catch-all rule instead of silently broadening a narrow one.</p>
 *
 * <p>Deliberately un-cached: a sweep runs at most a couple of reads per run, and a stale snapshot
 * here would defer real reviews (or keep raising ones a re-authored policy has retired) without
 * anyone being able to see why.</p>
 */
@Component
public class RatingValidityPolicyClient {

    private static final Logger log = LoggerFactory.getLogger(RatingValidityPolicyClient.class);

    public static final String MASTER_TYPE = "RATING_VALIDITY_POLICY";
    public static final String DEFAULT_KEY = "default";

    private final RestClient client;

    public RatingValidityPolicyClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        this.client = HelixRestClients.build("risk.config", baseUrl);
    }

    /** The rating attributes the policy rules select on (all read-only copies of the rating). */
    public record Params(String segment, String grade, double pd) {
    }

    /**
     * The resolved policy record: which master version decided, and its ordered rules.
     *
     * @param maxExceptionDays cap on the length of ONE deferral; null = the policy caps neither
     * @param maxExceptions    cap on HOW MANY deferrals a single review may take; null = no limit
     */
    public record Policy(String recordKey, String jurisdiction, int version, Integer maxExceptionDays,
                         Integer maxExceptions, int defaultGraceDays, int defaultEscalationDays,
                         List<Map<String, Object>> rules) {
    }

    /** One rating's resolved review terms, and the id of the rule that set them. */
    public record Term(int validityMonths, int graceDays, int escalationDays, String ruleId) {
    }

    /**
     * The ACTIVE policy record for {@code recordKey} (blank → {@code default}) and, when supplied,
     * {@code jurisdiction}. Empty when nothing is configured or config-service is unreachable —
     * the caller must then SKIP, never default.
     */
    public Optional<Policy> policy(String recordKey, String jurisdiction) {
        String key = (recordKey == null || recordKey.isBlank()) ? DEFAULT_KEY : recordKey.trim();
        List<Map<String, Object>> records = records();
        if (records.isEmpty()) {
            return Optional.empty();
        }
        Map<String, Object> chosen = choose(records, key, jurisdiction);
        if (chosen == null) {
            return Optional.empty();
        }
        if (!(chosen.get("payload") instanceof Map<?, ?> raw)) {
            log.warn("{}/{} has no payload — rating validity SKIPPED", MASTER_TYPE, key);
            return Optional.empty();
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> payload = (Map<String, Object>) raw;
        List<Map<String, Object>> rules = rules(payload.get("rules"));
        if (rules.isEmpty()) {
            log.warn("{}/{} carries no rules — rating validity SKIPPED", MASTER_TYPE, key);
            return Optional.empty();
        }
        String jur = str(chosen.get("jurisdiction"));
        return Optional.of(new Policy(
                str(chosen.get("recordKey")).isBlank() ? key : str(chosen.get("recordKey")),
                jur.isBlank() ? null : jur,
                (int) intOr(chosen.get("version"), 0),
                payload.get("maxExceptionDays") == null ? null : (int) intOr(payload.get("maxExceptionDays"), 0),
                payload.get("maxExceptions") == null ? null : (int) intOr(payload.get("maxExceptions"), 0),
                (int) intOr(payload.get("graceDays"), 0),
                (int) intOr(payload.get("escalationDays"), 0),
                rules));
    }

    /**
     * The first matching rule's review terms for one rating. Empty when no rule matches — the
     * caller skips that rating rather than inventing a period for it.
     */
    public Optional<Term> term(Policy policy, Params p) {
        for (Map<String, Object> rule : policy.rules()) {
            String ruleId = str(rule.get("id"));
            if (!matches(rule.get("when"), p, ruleId)) {
                continue;
            }
            int months = (int) intOr(rule.get("validityMonths"), 0);
            if (months <= 0) {
                // A malformed rule (missing / zero / mistyped validityMonths) must not disable
                // review for everything it matches — least of all when it is the catch-all. Fall
                // through to the next rule, exactly as an unknown `when` key does.
                log.warn("{}/{} rule '{}' has no positive validityMonths — rule skipped, next rule tried",
                        MASTER_TYPE, policy.recordKey(), ruleId);
                continue;
            }
            int grace = rule.get("graceDays") == null
                    ? policy.defaultGraceDays() : (int) intOr(rule.get("graceDays"), 0);
            int escalation = rule.get("escalationDays") == null
                    ? policy.defaultEscalationDays() : (int) intOr(rule.get("escalationDays"), 0);
            return Optional.of(new Term(months, Math.max(0, grace), Math.max(0, escalation),
                    ruleId.isBlank() ? "?" : ruleId));
        }
        return Optional.empty();
    }

    // ---- rule matching -----------------------------------------------------------------------

    private boolean matches(Object when, Params p, String ruleId) {
        if (when == null) {
            return true;                       // no conditions at all — the catch-all rule
        }
        if (!(when instanceof Map<?, ?> conds)) {
            log.warn("{} rule '{}' has a non-object 'when' — rule ignored", MASTER_TYPE, ruleId);
            return false;
        }
        for (Map.Entry<?, ?> c : conds.entrySet()) {
            if (!conditionHolds(String.valueOf(c.getKey()), c.getValue(), p, ruleId)) {
                return false;
            }
        }
        return true;                           // all present conditions held ({} always matches)
    }

    private boolean conditionHolds(String key, Object val, Params p, String ruleId) {
        switch (key) {
            case "segmentIn": return inList(val, p.segment());
            case "gradeIn": return inList(val, p.grade());
            case "gradeWorseThan": return gradeWorseThan(p.grade(), str(val));
            case "pdGte": return p.pd() >= num(val);
            case "pdLte": return p.pd() <= num(val);
            default:
                // Unknown key => the rule does NOT match: a typo falls through to the catch-all
                // rule (visible via the recorded policyRuleId) rather than widening this rule.
                log.warn("Unknown {} condition '{}' in rule '{}' — rule skipped", MASTER_TYPE, key, ruleId);
                return false;
        }
    }

    /** True when {@code grade} is strictly worse (higher ladder index) than {@code threshold}. */
    private boolean gradeWorseThan(String grade, String threshold) {
        try {
            return MasterScale.index(grade) > MasterScale.index(threshold);
        } catch (RuntimeException e) {
            return false;   // an unknown grade never spuriously shortens a validity period
        }
    }

    private boolean inList(Object val, String candidate) {
        if (candidate == null || !(val instanceof List<?> list)) {
            return false;
        }
        for (Object o : list) {
            if (candidate.equalsIgnoreCase(str(o))) {
                return true;
            }
        }
        return false;
    }

    /** Prefer the exact jurisdiction record for the key, else the jurisdiction-agnostic default. */
    private Map<String, Object> choose(List<Map<String, Object>> records, String key, String jurisdiction) {
        Map<String, Object> fallback = null;
        for (Map<String, Object> rec : records) {
            if (!key.equalsIgnoreCase(str(rec.get("recordKey")))) {
                continue;
            }
            String jur = str(rec.get("jurisdiction")).trim();
            if (jurisdiction != null && !jurisdiction.isBlank() && jurisdiction.equalsIgnoreCase(jur)) {
                return rec;                                  // most specific
            }
            if (jur.isEmpty() && fallback == null) {
                fallback = rec;                              // the default line
            }
        }
        return fallback;
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> records() {
        try {
            List<Map<String, Object>> recs = client.get()
                    .uri("/api/masters/{t}", MASTER_TYPE)
                    .retrieve()
                    .body(List.class);
            return recs == null ? List.of() : recs;
        } catch (Exception e) {
            log.warn("{} unavailable ({}) — rating-validity review SKIPPED, nothing defaulted",
                    MASTER_TYPE, e.getMessage());
            return List.of();
        }
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> rules(Object raw) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (raw instanceof List<?> list) {
            for (Object o : list) {
                if (o instanceof Map<?, ?> m) {
                    out.add((Map<String, Object>) m);
                }
            }
        }
        return out;
    }

    private static double num(Object o) {
        if (o instanceof Number n) {
            return n.doubleValue();
        }
        try {
            return Double.parseDouble(String.valueOf(o).trim());
        } catch (RuntimeException e) {
            return Double.NaN;   // an unparseable bound never matches
        }
    }

    private static long intOr(Object o, long fallback) {
        if (o instanceof Number n) {
            return Math.round(n.doubleValue());
        }
        try {
            return Math.round(Double.parseDouble(String.valueOf(o).trim()));
        } catch (RuntimeException e) {
            return fallback;
        }
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o);
    }
}
