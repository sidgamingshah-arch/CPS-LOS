package com.helix.common.committee;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Week U2 (lane f): the ONE schema of the governed {@code COMMITTEE_MEETING_POLICY} master — run by config-service's
 * master gate at submit, bulk and approval (400), and again by decision-service every time it reads the record (409,
 * so an invalid stored record is never used). One GLOBAL record, key {@code DEFAULT}.
 *
 * <pre>
 * {"maxAgendaItems": 25, "narrative": {"enabled": false}, "illustrative": true}
 * </pre>
 *
 * The payload is closed at every level: an unknown key, a non-integer cap, a cap outside 1..100 or a switch that is
 * not true / false is refused, naming the key. The quorum of a meeting's items is never here: it stays the DoA route's.
 */
public final class CommitteeMeetingPolicy {

    public static final String TYPE = "COMMITTEE_MEETING_POLICY";
    public static final String RECORD_KEY = "DEFAULT";
    public static final int MIN_AGENDA = 1;
    public static final int MAX_AGENDA = 100;

    private static final Set<String> TOP = Set.of("maxAgendaItems", "narrative", "illustrative");
    private static final Set<String> NARRATIVE_KEYS = Set.of("enabled");

    private CommitteeMeetingPolicy() {
    }

    /** The typed view decision-service works from (only after {@link #problems} is empty). */
    public record Policy(int maxAgendaItems, boolean narrativeEnabled) {
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + HumanText.list(p));
    }

    /**
     * The committee meeting policy is one global record (decision-service reads it with no jurisdiction and refuses a
     * scoped one 409 COMMITTEE_MEETING_POLICY_NOT_GLOBAL): a record for a jurisdiction is refused 400. A no-op for every
     * other type. Called by config-service's MasterDataService at submit and approval (the integrator's lines).
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw com.helix.common.web.ApiException.badRequest(TYPE + " '" + recordKey + "': the committee meeting policy "
                + "is one global record, so a record for jurisdiction '" + jurisdiction.strip() + "' is refused; "
                + "submit it with no jurisdiction.");
    }

    /** The plain-language problems with a record (empty = usable). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.equals(recordKey.strip())) {
            out.add("the record key must be " + RECORD_KEY + " (one committee meeting policy for every jurisdiction)");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : new TreeSet<>(payload.keySet())) {
            if (!TOP.contains(k)) {
                out.add("'" + k + "' is not a committee meeting policy field (allowed: " + sorted(TOP) + ")");
            }
        }
        Object cap = payload.get("maxAgendaItems");
        if (!(cap instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())
                || Double.isInfinite(n.doubleValue())) {
            out.add("maxAgendaItems must be a whole number from " + MIN_AGENDA + " to " + MAX_AGENDA);
        } else if (n.doubleValue() < MIN_AGENDA || n.doubleValue() > MAX_AGENDA) {
            out.add("maxAgendaItems must be from " + MIN_AGENDA + " to " + MAX_AGENDA + " (was " + n + ")");
        }
        Object narrative = payload.get("narrative");
        if (!(narrative instanceof Map<?, ?> m)) {
            out.add("narrative is required, as an object {enabled: true or false}");
        } else {
            for (Object k : new TreeSet<>(m.keySet().stream().map(String::valueOf).toList())) {
                if (!NARRATIVE_KEYS.contains(String.valueOf(k))) {
                    out.add("narrative." + k + " is not a field (allowed: " + sorted(NARRATIVE_KEYS) + ")");
                }
            }
            if (!(m.get("enabled") instanceof Boolean)) out.add("narrative.enabled must be true or false");
        }
        if (payload.containsKey("illustrative") && !(payload.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        return out;
    }

    /** The typed policy; call only after {@link #problems} answered empty. */
    public static Policy parse(Map<String, Object> payload) {
        Map<?, ?> n = (Map<?, ?>) payload.get("narrative");
        return new Policy(((Number) payload.get("maxAgendaItems")).intValue(), Boolean.TRUE.equals(n.get("enabled")));
    }

    /** The shipped, ILLUSTRATIVE record: an agenda of at most 25 items, the advisory narrative switched OFF. */
    public static Map<String, Object> seed() {
        Map<String, Object> narrative = new LinkedHashMap<>();
        narrative.put("enabled", false);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("maxAgendaItems", 25);
        m.put("narrative", narrative);
        m.put("illustrative", true);
        return m;
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }
}
