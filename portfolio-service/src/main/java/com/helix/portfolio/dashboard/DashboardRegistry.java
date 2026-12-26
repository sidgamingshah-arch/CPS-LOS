package com.helix.portfolio.dashboard;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.report.DashboardDefinitionPolicy;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.reports.DatasetRegistry;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Week U5 (lane e): the shared dashboards — the ACTIVE {@code DASHBOARD_DEFINITION} records, read STRICTLY from
 * config-service on every use (no cache: a retired or re-approved record takes effect on the next read). Every record is
 * re-checked here: the helix-common structural policy and the reference check against the dataset catalogue. A record
 * that fails is HELD whole (no widget of it is drawn), with its code:
 *
 * <ul>
 *   <li>{@code DASHBOARD_RECORD_AMBIGUOUS}: two or more ACTIVE lines of one key, whatever their jurisdictions (wins);</li>
 *   <li>{@code DASHBOARD_NOT_GLOBAL}: the one ACTIVE line carries a jurisdiction (a dashboard is one global record);</li>
 *   <li>{@code DASHBOARD_NOT_PERSON_APPROVED}: its maker or checker is not a person (the directory's principal kind,
 *       an unreadable kind included), or they are the same person under {@link ActorIdentity#same};</li>
 *   <li>{@code DASHBOARD_DEFINITION_INVALID}: a structural or reference problem.</li>
 * </ul>
 *
 * An outage is 502 {@code DASHBOARD_REGISTRY_UNAVAILABLE}, never an empty list. A record with {@code active: false}
 * is left out: it is listed nowhere and never runs.
 */
@Component
public class DashboardRegistry {

    public static final String AMBIGUOUS = "DASHBOARD_RECORD_AMBIGUOUS";
    public static final String NOT_GLOBAL = "DASHBOARD_NOT_GLOBAL";
    public static final String NOT_PERSON = "DASHBOARD_NOT_PERSON_APPROVED";
    public static final String INVALID = "DASHBOARD_DEFINITION_INVALID";
    public static final String UNAVAILABLE = "DASHBOARD_REGISTRY_UNAVAILABLE";

    /** One shared dashboard: usable when {@code heldCode} is null. */
    public record Entry(String key, Integer version, String title, Map<String, Object> payload, String maker,
                        String checker, String heldCode, String heldReason) {
        public boolean held() {
            return heldCode != null;
        }

        /** The refusal a held record answers with on GET and on every widget run. */
        public ApiException refusal() {
            return ApiException.conflict(heldCode + ": the shared dashboard '" + key + "' is held, so none of its "
                    + "widgets is drawn: " + heldReason);
        }
    }

    private final PortfolioUpstreamClient upstream;
    private final DatasetRegistry datasets;
    private final ObjectProvider<ActorDirectory> directory;

    public DashboardRegistry(PortfolioUpstreamClient upstream, DatasetRegistry datasets,
                             ObjectProvider<ActorDirectory> directory) {
        this.upstream = upstream;
        this.datasets = datasets;
        this.directory = directory;
    }

    /** Every ACTIVE, not retired, record by key in key order. Throws 502 on an outage. */
    @SuppressWarnings("unchecked")
    public Map<String, Entry> readStrict() {
        List<Map<String, Object>> raw;
        try {
            raw = upstream.getListOrThrow("config", "/api/masters/" + DashboardDefinitionPolicy.TYPE);
        } catch (PortfolioUpstreamClient.UpstreamUnavailable e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UNAVAILABLE + ": config-service " + e.reason()
                    + "; the shared dashboards cannot be read, so none is shown");
        }
        Map<String, List<Map<String, Object>>> byKey = new TreeMap<>();
        for (Map<String, Object> r : raw) {
            if (r == null) continue;
            if (r.get("status") != null && !"ACTIVE".equals(String.valueOf(r.get("status")))) continue;
            Map<String, Object> payload = r.get("payload") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
            if (DashboardDefinitionPolicy.retired(payload)) continue;
            byKey.computeIfAbsent(String.valueOf(r.get("recordKey")), k -> new ArrayList<>()).add(r);
        }
        Map<String, Entry> out = new LinkedHashMap<>();
        for (Map.Entry<String, List<Map<String, Object>>> e : byKey.entrySet()) {
            out.put(e.getKey(), entry(e.getKey(), e.getValue()));
        }
        return out;
    }

    /** One record by key: 404 when no ACTIVE record has it (a held one is returned, held). */
    public Entry require(String key) {
        Entry e = readStrict().get(key);
        if (e == null) {
            throw ApiException.notFound("No active shared dashboard '" + key + "'");
        }
        return e;
    }

    @SuppressWarnings("unchecked")
    private Entry entry(String key, List<Map<String, Object>> lines) {
        Map<String, Object> first = lines.get(0);
        Map<String, Object> payload = first.get("payload") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        Integer version = first.get("version") instanceof Number n ? n.intValue() : null;
        String title = payload.get("title") instanceof String s ? s : key;
        String maker = first.get("maker") == null ? null : String.valueOf(first.get("maker"));
        String checker = first.get("checker") == null ? null : String.valueOf(first.get("checker"));
        if (lines.size() > 1) {
            List<String> on = new ArrayList<>();
            for (Map<String, Object> l : lines) on.add(lineName(l));
            return new Entry(key, version, title, payload, maker, checker, AMBIGUOUS, lines.size()
                    + " ACTIVE DASHBOARD_DEFINITION records share the key '" + key + "' (" + HumanText.list(on)
                    + "); a shared dashboard is one global record, so none of them is drawn");
        }
        Object jur = first.get("jurisdiction");
        if (jur != null && !String.valueOf(jur).isBlank()) {
            return new Entry(key, version, title, payload, maker, checker, NOT_GLOBAL, "the ACTIVE record is on "
                    + "jurisdiction " + jur + "; a shared dashboard is one global record, submitted with no "
                    + "jurisdiction");
        }
        String person = personProblem(maker, checker);
        if (person != null) return new Entry(key, version, title, payload, maker, checker, NOT_PERSON, person);
        List<String> problems = DashboardReferences.check(key, payload, datasets);
        if (!problems.isEmpty()) {
            return new Entry(key, version, title, payload, maker, checker, INVALID, HumanText.list(problems));
        }
        return new Entry(key, version, title, payload, maker, checker, null, null);
    }

    private static String lineName(Map<String, Object> r) {
        Object jur = r.get("jurisdiction");
        return jur == null || String.valueOf(jur).isBlank() ? "the default line" : "jurisdiction " + jur;
    }

    /** Null when a person made the record and a DIFFERENT person approved it; else why not. */
    private String personProblem(String maker, String checker) {
        if (ActorIdentity.isAbsent(maker) || ActorIdentity.isAbsent(checker)) {
            return "the record does not name both its maker and its checker";
        }
        if (ActorIdentity.same(maker, checker)) {
            return "its maker and its checker are the same person (" + maker + ")";
        }
        ActorDirectory d = directory.getIfAvailable();
        if (d == null) return "the role directory is not available, so the maker and checker cannot be read as people";
        for (String[] who : new String[][]{{"maker", maker}, {"checker", checker}}) {
            PrincipalKind kind;
            try {
                kind = d.principalKind(who[1]);
            } catch (RuntimeException unreadable) {
                kind = null;
            }
            if (kind != PrincipalKind.HUMAN) {
                return "its " + who[0] + " '" + who[1] + "' is " + (kind == null
                        ? "an identity the directory could not resolve" : "a " + kind + " principal")
                        + "; a shared dashboard is drawn only when a person made it and a different person approved it";
            }
        }
        return null;
    }
}
