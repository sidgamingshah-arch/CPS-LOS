package com.helix.config.service;

import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme M: the payload gate for {@code REPORT_SCHEDULE} (refused 400 at maker submit and again at approval; a no-op
 * for every other master type). One record per scheduled send, record key = the schedule's own key:
 *
 * <ul>
 *   <li>{@code reportKey}: an ACTIVE {@code REPORT_DEFINITION} record key (the report that is run);</li>
 *   <li>{@code cadence}: {@code DAILY} | {@code WEEKLY} | {@code MONTHLY} — the period the send is idempotent over;</li>
 *   <li>{@code recipientRoles}: 1–20 role names ({@code A-Z}, digits, {@code _}); roles only, never a person or an
 *       address — the notification route resolves people from the roles;</li>
 *   <li>{@code active} (optional, default true) and {@code title} / {@code description} (optional plain text).</li>
 * </ul>
 * The key set is CLOSED: anything else (an e-mail list, a transport, a cron) is refused by name.
 */
@Component
public class ReportScheduleValidator {

    public static final String TYPE = "REPORT_SCHEDULE";
    public static final Set<String> CADENCES = Set.of("DAILY", "WEEKLY", "MONTHLY");
    private static final Set<String> KEYS = Set.of("reportKey", "cadence", "recipientRoles", "active", "title",
            "description");

    private final ObjectProvider<MasterDataService> masters;

    public ReportScheduleValidator(ObjectProvider<MasterDataService> masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        for (String k : p.keySet()) {
            if (!KEYS.contains(k)) {
                throw bad(recordKey, "'" + k + "' is not a REPORT_SCHEDULE field (allowed: "
                        + String.join(", ", KEYS.stream().sorted().toList()) + ")");
            }
        }
        if (recordKey == null || !recordKey.matches("[A-Za-z0-9_.-]{1,80}")) {
            throw bad(recordKey, "the record key must be 1-80 letters, digits, '_', '.' or '-'");
        }
        Object active = p.get("active");
        if (active != null && !(active instanceof Boolean)) throw bad(recordKey, "active must be true or false");
        String report = p.get("reportKey") == null ? "" : String.valueOf(p.get("reportKey")).strip();
        if (report.isEmpty()) throw bad(recordKey, "reportKey is required: the REPORT_DEFINITION to run");
        String cadence = p.get("cadence") == null ? "" : String.valueOf(p.get("cadence")).strip().toUpperCase(Locale.ROOT);
        if (!CADENCES.contains(cadence)) throw bad(recordKey, "cadence must be DAILY, WEEKLY or MONTHLY");
        if (!(p.get("recipientRoles") instanceof List<?> roles) || roles.isEmpty() || roles.size() > 20) {
            throw bad(recordKey, "recipientRoles is required: 1 to 20 role names");
        }
        List<String> seen = new ArrayList<>();
        for (Object o : roles) {
            String r = o == null ? "" : String.valueOf(o).strip();
            if (!r.matches("[A-Z][A-Z0-9_]{1,39}")) {
                throw bad(recordKey, "recipient role '" + o + "' is not a role name (capitals, digits and '_'); "
                        + "a schedule addresses roles, never a person or an address");
            }
            if (seen.contains(r)) throw bad(recordKey, "recipient role " + r + " is listed twice");
            seen.add(r);
        }
        for (String t : List.of("title", "description")) {
            Object v = p.get(t);
            if (v != null && (!(v instanceof String s) || s.length() > 200 || s.matches("(?s).*[<>].*"))) {
                throw bad(recordKey, t + " must be plain text of at most 200 characters");
            }
        }
        MasterDataService m = masters.getIfAvailable();
        if (m != null) {
            boolean found = false;
            for (MasterRecord r : m.listActive("REPORT_DEFINITION")) {
                if (report.equalsIgnoreCase(r.getRecordKey())) {
                    found = true;
                    break;
                }
            }
            if (!found) throw bad(recordKey, "reportKey '" + report + "' is not an ACTIVE REPORT_DEFINITION");
        }
    }

    private static ApiException bad(String key, String why) {
        return ApiException.badRequest("REPORT_SCHEDULE " + key + ": " + why);
    }
}
