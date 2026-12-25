package com.helix.common.ingest;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;
import java.util.regex.PatternSyntaxException;

/**
 * Week U3 (lane d): the ONE schema of the governed {@code AA_CONSENT_POLICY} master — what an Account Aggregator consent
 * registered in Helix may state. Run by config-service's master gate at submit, bulk and approval (400), by the config
 * seeder before it seeds, and again by counterparty-service every time it reads the record (409, so an invalid stored
 * record is never used). One GLOBAL record, key {@code DEFAULT}.
 *
 * <pre>
 * {"purposes": [{"code", "label", "processingPurpose"}], "fiTypes": [{"code", "label", "landable"}],
 *  "accountTypes": {accountType: fiTypeCode}, "fetchTypes": [ONETIME | PERIODIC], "frequencyUnits": [DAY | MONTH | YEAR],
 *  "maxFrequencyValue": 1..31, "maxValidityMonths": 1..60, "maxRangeMonths": 1..120,
 *  "customerHandlePattern": "^…$", "active": true | false, "illustrative": true | false}
 * </pre>
 *
 * The payload is closed: an unknown key is refused, naming it. {@code landable: true} is allowed only for an FI type the
 * shipped Account Aggregator connector can land ({@link #LANDABLE}: a deposit-account statement). Whether each
 * {@code processingPurpose} is an ACTIVE {@code PROCESSING_PURPOSE} is checked where the policy is used (registration),
 * not here: this validator is static. {@code active: false} turns the whole AA lane off (registration and fetch); it
 * never turns the consent gate off.
 */
public final class AaConsentPolicy {

    public static final String TYPE = "AA_CONSENT_POLICY";
    public static final String RECORD_KEY = "DEFAULT";
    /** The FI types the shipped {@code Aa} connector lands: a deposit-account (savings / current) statement only. */
    public static final Set<String> LANDABLE = Set.of("DEPOSIT");
    /** The longest customer's AA handle a registration may carry (checked before the policy's pattern). */
    public static final int MAX_HANDLE_LENGTH = 120;
    public static final Set<String> FETCH_TYPES = Set.of("ONETIME", "PERIODIC");
    public static final Set<String> FREQUENCY_UNITS = Set.of("DAY", "MONTH", "YEAR");

    private static final Pattern CODE = Pattern.compile("^[A-Z][A-Z0-9_]{1,39}$");
    private static final Set<String> TOP = Set.of("purposes", "fiTypes", "accountTypes", "fetchTypes", "frequencyUnits",
            "maxFrequencyValue", "maxValidityMonths", "maxRangeMonths", "customerHandlePattern", "active", "illustrative");
    private static final Set<String> PURPOSE_KEYS = Set.of("code", "label", "processingPurpose");
    private static final Set<String> FI_KEYS = Set.of("code", "label", "landable");

    /** One purpose an AA consent may state, and the G3 processing purpose it serves. */
    public record Purpose(String code, String label, String processingPurpose) {
    }

    /** One FI type; {@code landable} only for a type the shipped connector lands. */
    public record FiType(String code, String label, boolean landable) {
    }

    /** The typed policy (only after {@link #problems} answered empty). {@code version} is the master record's. */
    public record Policy(List<Purpose> purposes, List<FiType> fiTypes, Map<String, String> accountTypes,
                         List<String> fetchTypes, List<String> frequencyUnits, int maxFrequencyValue,
                         int maxValidityMonths, int maxRangeMonths, String customerHandlePattern, boolean active,
                         boolean illustrative, Integer version) {

        public Purpose purpose(String code) {
            if (code == null) return null;
            for (Purpose p : purposes) if (p.code().equals(code.strip())) return p;
            return null;
        }

        public FiType fiType(String code) {
            if (code == null) return null;
            for (FiType f : fiTypes) if (f.code().equals(code.strip())) return f;
            return null;
        }

        public boolean landable(String code) {
            FiType f = fiType(code);
            return f != null && f.landable();
        }

        public boolean handleMatches(String handle) {
            // the length is capped before the governed pattern runs, so a long entry never reaches the matcher
            return handle != null && handle.length() <= MAX_HANDLE_LENGTH
                    && Pattern.compile(customerHandlePattern).matcher(handle).matches();
        }
    }

    private AaConsentPolicy() {
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + HumanText.list(p));
    }

    /**
     * The AA consent policy is one global record (counterparty-service reads it with no jurisdiction and refuses a
     * scoped one 409 AA_CONSENT_POLICY_NOT_GLOBAL): a record for a jurisdiction is refused 400. A no-op for every other
     * type. Meant for config-service's MasterDataService at submit and approval (the integrator's lines).
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': the Account Aggregator consent policy is one global "
                + "record, so a record for jurisdiction '" + jurisdiction.strip() + "' is refused; submit it with no "
                + "jurisdiction.");
    }

    /** The plain-language problems with a record (empty = usable). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.equals(recordKey.strip())) {
            out.add("the record key must be " + RECORD_KEY + " (one Account Aggregator consent policy for every jurisdiction)");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : new TreeSet<>(payload.keySet())) {
            if (!TOP.contains(k)) out.add("'" + k + "' is not an Account Aggregator consent policy field (allowed: "
                    + sorted(TOP) + ")");
        }
        if (!(payload.get("active") instanceof Boolean)) out.add("active is required, true or false");
        if (payload.containsKey("illustrative") && !(payload.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        // purposes
        Object ps = payload.get("purposes");
        if (!(ps instanceof List<?> pl) || pl.isEmpty()) {
            out.add("purposes is required: a non-empty list of {code, label, processingPurpose}");
        } else {
            Set<String> seen = new HashSet<>();
            int i = 0;
            for (Object o : pl) {
                String where = "purposes[" + i++ + "]";
                if (!(o instanceof Map<?, ?> m)) {
                    out.add(where + " must be an object {code, label, processingPurpose}");
                    continue;
                }
                unknownKeys(out, where, m, PURPOSE_KEYS);
                String code = str(m.get("code"));
                if (code == null || !CODE.matcher(code).matches()) {
                    out.add(where + ".code must match " + CODE.pattern());
                } else if (!seen.add(code)) {
                    out.add(where + ".code '" + code + "' is listed twice");
                }
                if (str(m.get("label")) == null) out.add(where + ".label is required");
                String pp = str(m.get("processingPurpose"));
                if (pp == null || !CODE.matcher(pp).matches()) {
                    out.add(where + ".processingPurpose must name a PROCESSING_PURPOSE code (" + CODE.pattern() + ")");
                }
            }
        }
        // FI types
        Set<String> fiCodes = new HashSet<>();
        Object fs = payload.get("fiTypes");
        if (!(fs instanceof List<?> fl) || fl.isEmpty()) {
            out.add("fiTypes is required: a non-empty list of {code, label, landable}");
        } else {
            boolean anyLandable = false;
            int i = 0;
            for (Object o : fl) {
                String where = "fiTypes[" + i++ + "]";
                if (!(o instanceof Map<?, ?> m)) {
                    out.add(where + " must be an object {code, label, landable}");
                    continue;
                }
                unknownKeys(out, where, m, FI_KEYS);
                String code = str(m.get("code"));
                if (code == null || !CODE.matcher(code).matches()) {
                    out.add(where + ".code must match " + CODE.pattern());
                } else if (!fiCodes.add(code)) {
                    out.add(where + ".code '" + code + "' is listed twice");
                }
                if (str(m.get("label")) == null) out.add(where + ".label is required");
                Object land = m.get("landable");
                if (!(land instanceof Boolean b)) {
                    out.add(where + ".landable must be true or false");
                } else if (b) {
                    if (code != null && !LANDABLE.contains(code)) {
                        out.add(where + ".landable may be true only for " + sorted(LANDABLE)
                                + " (the shipped Account Aggregator connector lands a deposit-account statement and nothing else)");
                    } else {
                        anyLandable = true;
                    }
                }
            }
            if (!anyLandable) out.add("at least one FI type must be landable");
        }
        // account types → FI types
        Object at = payload.get("accountTypes");
        if (at != null) {
            if (!(at instanceof Map<?, ?> am)) {
                out.add("accountTypes must be an object {accountType: FI type code}");
            } else {
                for (Object k : new TreeSet<>(am.keySet().stream().map(String::valueOf).toList())) {
                    String v = str(am.get(k));
                    if (String.valueOf(k).isBlank()) out.add("accountTypes has a blank account type");
                    if (v == null || !fiCodes.contains(v)) {
                        out.add("accountTypes." + k + " must name a listed FI type (was '" + v + "')");
                    }
                }
            }
        }
        subset(out, "fetchTypes", payload.get("fetchTypes"), FETCH_TYPES);
        subset(out, "frequencyUnits", payload.get("frequencyUnits"), FREQUENCY_UNITS);
        range(out, "maxFrequencyValue", payload.get("maxFrequencyValue"), 1, 31);
        range(out, "maxValidityMonths", payload.get("maxValidityMonths"), 1, 60);
        range(out, "maxRangeMonths", payload.get("maxRangeMonths"), 1, 120);
        String pat = payload.get("customerHandlePattern") instanceof String s ? s : null;
        if (pat == null || pat.isBlank()) {
            out.add("customerHandlePattern is required (an anchored regular expression ^…$)");
        } else if (pat.length() > 200) {
            out.add("customerHandlePattern is longer than 200 characters");
        } else if (!pat.startsWith("^") || !pat.endsWith("$")) {
            out.add("customerHandlePattern must be anchored (start with ^ and end with $)");
        } else {
            try {
                Pattern.compile(pat);
            } catch (PatternSyntaxException e) {
                out.add("customerHandlePattern is not a valid regular expression");
            }
        }
        return out;
    }

    /** The typed policy; call only after {@link #problems} answered empty. */
    public static AaConsentPolicy.Policy of(Map<String, Object> payload, Integer version) {
        List<Purpose> purposes = new ArrayList<>();
        for (Object o : (List<?>) payload.get("purposes")) {
            Map<?, ?> m = (Map<?, ?>) o;
            purposes.add(new Purpose(str(m.get("code")), str(m.get("label")), str(m.get("processingPurpose"))));
        }
        List<FiType> fis = new ArrayList<>();
        for (Object o : (List<?>) payload.get("fiTypes")) {
            Map<?, ?> m = (Map<?, ?>) o;
            fis.add(new FiType(str(m.get("code")), str(m.get("label")), Boolean.TRUE.equals(m.get("landable"))));
        }
        Map<String, String> acc = new LinkedHashMap<>();
        if (payload.get("accountTypes") instanceof Map<?, ?> am) {
            am.forEach((k, v) -> acc.put(String.valueOf(k), str(v)));
        }
        return new Policy(List.copyOf(purposes), List.copyOf(fis), java.util.Collections.unmodifiableMap(acc),
                strings(payload.get("fetchTypes")), strings(payload.get("frequencyUnits")),
                ((Number) payload.get("maxFrequencyValue")).intValue(), ((Number) payload.get("maxValidityMonths")).intValue(),
                ((Number) payload.get("maxRangeMonths")).intValue(), (String) payload.get("customerHandlePattern"),
                Boolean.TRUE.equals(payload.get("active")), Boolean.TRUE.equals(payload.get("illustrative")), version);
    }

    /**
     * The shipped, ILLUSTRATIVE record — OFF. The purpose codes are placeholders the bank replaces with the ones its AA
     * uses (configuration, never code); no specification's code list is asserted here.
     */
    public static Map<String, Object> seed() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("purposes", List.of(
                purposeSeed("AA_CREDIT_APPRAISAL", "Credit appraisal of a borrower's request (illustrative)", "CREDIT_APPRAISAL"),
                purposeSeed("AA_LOAN_MONITORING", "Monitoring a sanctioned facility (illustrative)", "LOAN_MONITORING")));
        Map<String, Object> fi = new LinkedHashMap<>();
        fi.put("code", "DEPOSIT");
        fi.put("label", "Deposit account statement (savings or current)");
        fi.put("landable", true);
        m.put("fiTypes", List.of(fi));
        Map<String, Object> acc = new LinkedHashMap<>();
        acc.put("CURRENT", "DEPOSIT");
        acc.put("SAVINGS", "DEPOSIT");
        m.put("accountTypes", acc);
        m.put("fetchTypes", List.of("ONETIME", "PERIODIC"));
        m.put("frequencyUnits", List.of("DAY", "MONTH", "YEAR"));
        m.put("maxFrequencyValue", 4);
        m.put("maxValidityMonths", 12);
        m.put("maxRangeMonths", 24);
        m.put("customerHandlePattern", "^[A-Za-z0-9._-]{1,64}@[A-Za-z0-9.-]{1,40}$");
        m.put("active", false);
        m.put("illustrative", true);
        return m;
    }

    private static Map<String, Object> purposeSeed(String code, String label, String processingPurpose) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("code", code);
        p.put("label", label);
        p.put("processingPurpose", processingPurpose);
        return p;
    }

    // ---------------------------------------------------------------- helpers

    private static void unknownKeys(List<String> out, String where, Map<?, ?> m, Set<String> allowed) {
        for (String k : new TreeSet<>(m.keySet().stream().map(String::valueOf).toList())) {
            if (!allowed.contains(k)) out.add(where + "." + k + " is not a field (allowed: " + sorted(allowed) + ")");
        }
    }

    private static void subset(List<String> out, String key, Object v, Set<String> allowed) {
        if (!(v instanceof List<?> l) || l.isEmpty()) {
            out.add(key + " is required: a non-empty list from " + sorted(allowed));
            return;
        }
        Set<String> seen = new HashSet<>();
        for (Object o : l) {
            String s = str(o);
            if (s == null || !allowed.contains(s)) out.add(key + " may list only " + sorted(allowed) + " (was '" + o + "')");
            else if (!seen.add(s)) out.add(key + " lists '" + s + "' twice");
        }
    }

    private static void range(List<String> out, String key, Object v, int lo, int hi) {
        if (!(v instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue()) || Double.isInfinite(n.doubleValue())) {
            out.add(key + " must be a whole number from " + lo + " to " + hi);
        } else if (n.doubleValue() < lo || n.doubleValue() > hi) {
            out.add(key + " must be from " + lo + " to " + hi + " (was " + n + ")");
        }
    }

    private static List<String> strings(Object v) {
        List<String> out = new ArrayList<>();
        if (v instanceof List<?> l) for (Object o : l) out.add(String.valueOf(o).strip());
        return List.copyOf(out);
    }

    private static String str(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).strip();
        return s.isEmpty() ? null : s;
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }
}
