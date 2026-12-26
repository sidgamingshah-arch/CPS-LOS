package com.helix.config.service;

import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The payload gate for the roadmap D1 / D2 masters (seeded by {@code RatingSystemAndConductSeeder}). Each refuses
 * 400 naming the record and the field, at maker submit and again at approval; a no-op for every other type.
 *
 * <ul>
 *   <li>{@code RATING_SYSTEM_OF_RECORD}: {@code mode} is INTERNAL_OF_RECORD or EXTERNAL_OF_RECORD; EXTERNAL needs a
 *       {@code systemCode} naming an ACTIVE {@code INTERNAL_RATING_SYSTEM} with an authored grade equivalence — a
 *       jurisdiction cannot be switched onto a system whose grades cannot be read onto the master ladder.</li>
 *   <li>{@code INTERNAL_RATING_SYSTEM}: every {@code gradeEquivalence} value is a master-ladder grade (and every key on
 *       the declared {@code scale}); a non-blank {@code endpoint} is an http(s) URL; the reason lists are text.</li>
 *   <li>{@code INTERNAL_RATING_FIELD_MAP}: a non-empty field list, each field a unique target with a source in one of
 *       the three CPS namespaces (counterparty. / application. / envelope.).</li>
 *   <li>{@code ACCOUNT_CONDUCT_METRIC}: a known unit, period basis and aggregation; a CODE unit lists its values.</li>
 *   <li>{@code EWS_TRIGGER} naming a {@code conductMetric}: the metric is an ACTIVE ACCOUNT_CONDUCT_METRIC; a numeric
 *       metric has amber / red thresholds of the form {@code >=7}, a CODE metric amber / red code lists drawn from its
 *       allowed values. An EWS_TRIGGER without {@code conductMetric} is not touched.</li>
 * </ul>
 */
@Component
public class RatingSystemMasterValidator {

    public static final List<String> LADDER = List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");
    static final Set<String> MODES = Set.of("INTERNAL_OF_RECORD", "EXTERNAL_OF_RECORD");
    static final Set<String> UNITS = Set.of("PERCENT", "DAYS", "COUNT", "AMOUNT", "CODE");
    static final Set<String> PERIOD_BASES = Set.of("MONTHLY", "QUARTERLY", "HALF_YEARLY", "ANNUAL", "POINT_IN_TIME");
    static final Set<String> AGGREGATIONS = Set.of("AVERAGE", "PEAK", "MAX", "SUM", "LATEST");
    static final List<String> SOURCE_PREFIXES = List.of("counterparty.", "application.", "envelope.");
    private static final Pattern THRESHOLD = Pattern.compile("^\\s*(>=|<=|>|<)\\s*-?\\d+(\\.\\d+)?\\s*$");

    private final MasterDataService masters;

    public RatingSystemMasterValidator(MasterDataService masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        switch (masterType.toUpperCase(Locale.ROOT)) {
            case "RATING_SYSTEM_OF_RECORD" -> systemOfRecord(recordKey, p);
            case "INTERNAL_RATING_SYSTEM" -> system(recordKey, p);
            case "INTERNAL_RATING_FIELD_MAP" -> fieldMap(recordKey, p);
            case "ACCOUNT_CONDUCT_METRIC" -> metric(recordKey, p);
            case "EWS_TRIGGER" -> ewsTrigger(recordKey, p);
            case "INDUSTRY_OUTLOOK" -> ExternalIntelligenceRules.industryOutlook(recordKey, p, masters);
            default -> { }
        }
    }

    private void systemOfRecord(String key, Map<String, Object> p) {
        String mode = text(p.get("mode"));
        if (mode == null || !MODES.contains(mode)) {
            throw bad("RATING_SYSTEM_OF_RECORD", key, "mode must be INTERNAL_OF_RECORD or EXTERNAL_OF_RECORD");
        }
        String system = text(p.get("systemCode"));
        if ("EXTERNAL_OF_RECORD".equals(mode)) {
            if (system == null) {
                throw bad("RATING_SYSTEM_OF_RECORD", key, "EXTERNAL_OF_RECORD needs the systemCode of an"
                        + " INTERNAL_RATING_SYSTEM record");
            }
            MasterRecord sys;
            try {
                sys = masters.active("INTERNAL_RATING_SYSTEM", system);
            } catch (ApiException e) {
                throw bad("RATING_SYSTEM_OF_RECORD", key, "systemCode " + system + " names no active"
                        + " INTERNAL_RATING_SYSTEM record");
            }
            Object eq = sys.getPayload() == null ? null : sys.getPayload().get("gradeEquivalence");
            if (!(eq instanceof Map<?, ?> m) || m.isEmpty()) {
                throw bad("RATING_SYSTEM_OF_RECORD", key, "INTERNAL_RATING_SYSTEM " + system + " has no authored"
                        + " gradeEquivalence, so none of its grades could be a rating of record");
            }
        }
    }

    private void system(String key, Map<String, Object> p) {
        if (text(p.get("name")) == null) throw bad("INTERNAL_RATING_SYSTEM", key, "name is required");
        String endpoint = text(p.get("endpoint"));
        if (endpoint != null) {
            try {
                URI u = URI.create(endpoint);
                if (u.getHost() == null || !("http".equalsIgnoreCase(u.getScheme())
                        || "https".equalsIgnoreCase(u.getScheme()))) {
                    throw new IllegalArgumentException();
                }
            } catch (IllegalArgumentException e) {
                throw bad("INTERNAL_RATING_SYSTEM", key, "endpoint must be an http(s) URL or blank (not connected)");
            }
        }
        Set<String> scale = new HashSet<>();
        if (p.get("scale") instanceof List<?> l) {
            for (Object o : l) scale.add(String.valueOf(o));
        }
        if (!(p.get("gradeEquivalence") instanceof Map<?, ?> eq) || eq.isEmpty()) {
            throw bad("INTERNAL_RATING_SYSTEM", key, "gradeEquivalence (system grade -> master-ladder grade) is"
                    + " required");
        }
        for (Map.Entry<?, ?> e : eq.entrySet()) {
            String g = String.valueOf(e.getValue());
            if (!LADDER.contains(g)) {
                throw bad("INTERNAL_RATING_SYSTEM", key, "gradeEquivalence maps " + e.getKey() + " to " + g
                        + ", which is not a master-ladder grade (" + String.join(", ", LADDER) + ")");
            }
            if (!scale.isEmpty() && !scale.contains(String.valueOf(e.getKey()))) {
                throw bad("INTERNAL_RATING_SYSTEM", key, "gradeEquivalence names " + e.getKey()
                        + ", which is not on the declared scale");
            }
        }
        for (String list : List.of("overrideReasons", "fallbackReasons")) {
            Object v = p.get(list);
            if (v == null) continue;
            if (!(v instanceof List<?> l) || l.isEmpty() || l.stream().anyMatch(o -> text(o) == null)) {
                throw bad("INTERNAL_RATING_SYSTEM", key, list + " must be a non-empty list of reason codes");
            }
        }
        Object t = p.get("timeoutMs");
        if (t != null && !(t instanceof Number n && n.intValue() > 0 && n.intValue() <= 60_000)) {
            throw bad("INTERNAL_RATING_SYSTEM", key, "timeoutMs must be a number between 1 and 60000");
        }
    }

    private void fieldMap(String key, Map<String, Object> p) {
        if (!(p.get("fields") instanceof List<?> fields) || fields.isEmpty()) {
            throw bad("INTERNAL_RATING_FIELD_MAP", key, "fields must be a non-empty list");
        }
        Set<String> targets = new HashSet<>();
        for (Object o : fields) {
            if (!(o instanceof Map<?, ?> f)) throw bad("INTERNAL_RATING_FIELD_MAP", key, "each field is an object");
            String target = text(f.get("target"));
            String source = text(f.get("source"));
            if (target == null || source == null) {
                throw bad("INTERNAL_RATING_FIELD_MAP", key, "each field needs a target and a source");
            }
            if (!targets.add(target)) {
                throw bad("INTERNAL_RATING_FIELD_MAP", key, "target " + target + " is mapped twice");
            }
            if (SOURCE_PREFIXES.stream().noneMatch(source::startsWith)) {
                throw bad("INTERNAL_RATING_FIELD_MAP", key, "source " + source + " must start with one of "
                        + String.join(", ", SOURCE_PREFIXES));
            }
            Object m = f.get("mandatory");
            if (m != null && !(m instanceof Boolean)) {
                throw bad("INTERNAL_RATING_FIELD_MAP", key, "mandatory on " + target + " must be true or false");
            }
        }
    }

    private void metric(String key, Map<String, Object> p) {
        if (text(p.get("label")) == null) throw bad("ACCOUNT_CONDUCT_METRIC", key, "label is required");
        String unit = text(p.get("unit"));
        if (unit == null || !UNITS.contains(unit)) {
            throw bad("ACCOUNT_CONDUCT_METRIC", key, "unit must be one of " + String.join(", ", sorted(UNITS)));
        }
        String basis = text(p.get("periodBasis"));
        if (basis == null || !PERIOD_BASES.contains(basis)) {
            throw bad("ACCOUNT_CONDUCT_METRIC", key, "periodBasis must be one of "
                    + String.join(", ", sorted(PERIOD_BASES)));
        }
        String agg = text(p.get("aggregation"));
        if (agg == null || !AGGREGATIONS.contains(agg)) {
            throw bad("ACCOUNT_CONDUCT_METRIC", key, "aggregation must be one of "
                    + String.join(", ", sorted(AGGREGATIONS)));
        }
        if ("CODE".equals(unit) && !(p.get("allowedValues") instanceof List<?> l && !l.isEmpty())) {
            throw bad("ACCOUNT_CONDUCT_METRIC", key, "a CODE metric lists its allowedValues");
        }
    }

    private void ewsTrigger(String key, Map<String, Object> p) {
        ExternalIntelligenceRules.check(key, p, masters);
        String metric = text(p.get("conductMetric"));
        if (metric == null) return;
        MasterRecord m;
        try {
            m = masters.active("ACCOUNT_CONDUCT_METRIC", metric);
        } catch (ApiException e) {
            throw bad("EWS_TRIGGER", key, "conductMetric " + metric + " names no active ACCOUNT_CONDUCT_METRIC");
        }
        Map<String, Object> mp = m.getPayload() == null ? Map.of() : m.getPayload();
        if ("CODE".equals(text(mp.get("unit")))) {
            Set<String> allowed = new HashSet<>();
            if (mp.get("allowedValues") instanceof List<?> l) l.forEach(o -> allowed.add(String.valueOf(o)));
            if (!(p.get("codes") instanceof Map<?, ?> codes)) {
                throw bad("EWS_TRIGGER", key, "a trigger on the CODE metric " + metric + " lists amber / red codes");
            }
            boolean any = false;
            for (String band : List.of("amber", "red")) {
                Object v = codes.get(band);
                if (v == null) continue;
                if (!(v instanceof List<?> l)) throw bad("EWS_TRIGGER", key, "codes." + band + " must be a list");
                for (Object c : l) {
                    if (!allowed.contains(String.valueOf(c))) {
                        throw bad("EWS_TRIGGER", key, "codes." + band + " names " + c + ", which is not an allowed"
                                + " value of " + metric);
                    }
                    any = true;
                }
            }
            if (!any) throw bad("EWS_TRIGGER", key, "a CODE trigger needs at least one amber or red code");
        } else {
            if (!(p.get("thresholds") instanceof Map<?, ?> th)) {
                throw bad("EWS_TRIGGER", key, "a trigger on " + metric + " needs thresholds {amber, red}");
            }
            boolean any = false;
            for (String band : List.of("amber", "red")) {
                Object v = th.get(band);
                if (v == null) continue;
                if (!THRESHOLD.matcher(String.valueOf(v)).matches()) {
                    throw bad("EWS_TRIGGER", key, "thresholds." + band + " must read like '>=7' or '<1.5'");
                }
                any = true;
            }
            if (!any) throw bad("EWS_TRIGGER", key, "a conduct trigger needs an amber or a red threshold");
        }
    }

    private static List<String> sorted(Set<String> s) {
        return s.stream().sorted().toList();
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    private static ApiException bad(String type, String key, String why) {
        return ApiException.badRequest(type + " '" + key + "': " + why);
    }
}
