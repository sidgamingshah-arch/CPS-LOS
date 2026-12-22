package com.helix.config.service;

import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Theme M: the payload gate for {@code REPORT_SCHEDULE} (refused 400 at maker submit and again at approval; a no-op
 * for every other master type). One record per scheduled send, record key = the schedule's own key:
 *
 * <ul>
 *   <li>{@code reportKey}: an ACTIVE {@code REPORT_DEFINITION} record key (the report that is run);</li>
 *   <li>{@code cadence}: {@code DAILY} | {@code WEEKLY} | {@code MONTHLY} — the period the send is idempotent over;</li>
 *   <li>{@code recipientRoles}: 1–20 role names ({@code A-Z}, digits, {@code _}); roles only, never a person or an
 *       address — the notification route resolves people from the roles. Every role must hold
 *       {@link ProtectedAction#REPORT_RUN} ({@code report-run}): the notice tells its readers to open the saved report
 *       in Report Builder, and portfolio's {@code GET /api/reports/{key}/run} refuses anyone without it, so a role
 *       outside that set would be told about a report it can never open;</li>
 *   <li>{@code active} (optional, default true) and {@code title} / {@code description} (optional plain text).</li>
 * </ul>
 * The key set is CLOSED: anything else (an e-mail list, a transport, a cron) is refused by name.
 *
 * <p><b>The report-run role set</b> is resolved IN-PROCESS the way helix-common {@code ActorDirectory#allowedRolesFor}
 * resolves it for portfolio-service: the ACTIVE {@code ACTION_ROLE} record keyed {@code report-run} when its
 * {@code roles} list is non-empty, else the {@link ProtectedAction} enum's set. Where more than one ACTIVE record names
 * {@code report-run}, only a role EVERY one of them lists is accepted (the directory reads one of them, and either may
 * be the one it reads). Unlike rule-pack sign-off, the override is honoured here: it is what the report run itself
 * enforces. The check fails CLOSED: when the masters cannot be read the schedule is refused (503), never accepted
 * unchecked. It runs at maker submit and again at approval, so an override that narrowed report-run while the record
 * sat in the queue is caught by the checker's gate. A record with {@code active: false} sends nothing (the sweep skips
 * it), so only its shape is checked: neither its recipient roles nor its {@code reportKey} is looked up, and a schedule
 * can always be switched off, even one whose role has since lost report-run or whose report has since been retired.
 * Switching it back on (active absent or true) is checked in full.</p>
 */
@Component
public class ReportScheduleValidator {

    public static final String TYPE = "REPORT_SCHEDULE";
    public static final Set<String> CADENCES = Set.of("DAILY", "WEEKLY", "MONTHLY");
    private static final Set<String> KEYS = Set.of("reportKey", "cadence", "recipientRoles", "active", "title",
            "description");
    /** The action the notice's readers need: running the saved report it points them to. */
    private static final ProtectedAction RUN = ProtectedAction.REPORT_RUN;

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
        // A switched-off schedule sends nothing, so switching one off is never blocked by a role that has since lost
        // report-run or a report that has since been retired; switching it back on (active absent or true) is checked
        // in full below.
        if (Boolean.FALSE.equals(active)) return;
        MasterDataService m = masters.getIfAvailable();
        if (m == null) throw unreadable(recordKey, "the master data service is not available");
        boolean found = false;
        for (MasterRecord r : m.listActive("REPORT_DEFINITION")) {
            if (report.equalsIgnoreCase(r.getRecordKey())) {
                found = true;
                break;
            }
        }
        if (!found) throw bad(recordKey, "reportKey '" + report + "' is not an ACTIVE REPORT_DEFINITION");
        Set<String> runners = reportRunRoles(m, recordKey);
        for (String r : seen) {
            if (!runners.contains(r)) {
                throw bad(recordKey, "recipient role " + r + " cannot run saved reports (" + RUN.key()
                        + "), so its holders could never open the report the notice points them to; choose roles that "
                        + "hold " + RUN.key() + ": " + HumanText.sorted(runners));
            }
        }
    }

    /**
     * The roles that may run a saved report, as portfolio-service's directory resolves them: the ACTIVE
     * {@code ACTION_ROLE/report-run} override's non-empty {@code roles} (intersected when more than one ACTIVE record
     * names the key), else the enum's set. A read failure refuses the schedule (fail closed).
     */
    private static Set<String> reportRunRoles(MasterDataService m, String recordKey) {
        List<MasterRecord> recs;
        try {
            recs = m.listActive("ACTION_ROLE");
        } catch (RuntimeException e) {
            throw unreadable(recordKey, "the ACTION_ROLE records could not be read");
        }
        Set<String> effective = null;
        for (MasterRecord r : recs == null ? List.<MasterRecord>of() : recs) {
            if (!RUN.key().equals(r.getRecordKey())) continue;
            Map<String, Object> p = r.getPayload();
            if (p == null || !(p.get("roles") instanceof Collection<?> list) || list.isEmpty()) continue;
            Set<String> roles = new TreeSet<>();
            for (Object o : list) if (o != null) roles.add(String.valueOf(o));
            if (effective == null) effective = roles;
            else effective.retainAll(roles);
        }
        return effective != null ? effective : new TreeSet<>(RUN.allowedRoles());
    }

    private static ApiException unreadable(String key, String why) {
        return new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "REPORT_SCHEDULE " + key + ": " + why
                + ", so who may run saved reports (" + RUN.key() + ") cannot be checked; the schedule is refused until "
                + "it can be");
    }

    private static ApiException bad(String key, String why) {
        return ApiException.badRequest("REPORT_SCHEDULE " + key + ": " + why);
    }
}
