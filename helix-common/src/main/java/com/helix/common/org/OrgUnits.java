package com.helix.common.org;

import com.helix.common.http.HelixRestClients;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Week U2, lane a: the ONE reader of the org masters for routing and rollups — {@code ORG_STRUCTURE/DEFAULT} and the
 * ACTIVE {@code ORG_UNIT} records (U1 lane f's), read LIVE from config-service with no cache, so there is nothing to
 * invalidate and no per-instance state. A deal is placed by its application's {@code branchCode} through
 * {@link OrgPlacement#placementOf}; an actor's unit is its ACTOR_ROLE {@code orgUnit} ({@link #actorUnit}).
 *
 * <p>{@link #snapshotStrict()} is STRICT everywhere: an unreadable master is 502 {@code ORG_UNITS_UNAVAILABLE: <reason>},
 * never an empty tree and never null. A caller reads it only when what it evaluates names an org key, so a pack or a
 * dataset that names none makes no read and meets no new outage.</p>
 *
 * <p>A retired unit is still an ACTIVE master record whose payload's {@code active} is not {@code true}; it is kept in the
 * snapshot (as config's {@code OrgStructureValidator.activeUnits()} keeps it) and {@link OrgPlacement} reads it as not
 * active. When a code has several ACTIVE lines the default (no-jurisdiction) line wins.</p>
 */
@Component
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class OrgUnits {

    /** The code every refusal of an unreadable org master carries. */
    public static final String UNAVAILABLE = "ORG_UNITS_UNAVAILABLE";

    /** One read of the org masters: the ordered levels and every ACTIVE unit record's payload by code. */
    public record Snapshot(List<OrgStructurePolicy.Level> levels, Map<String, Map<String, Object>> units) {
        public Snapshot {
            levels = levels == null ? List.of() : List.copyOf(levels);
            units = units == null ? Map.of() : java.util.Collections.unmodifiableMap(new LinkedHashMap<>(units));
        }
    }

    private final RestClient client;
    private final ObjectProvider<ActorDirectory> directory;

    public OrgUnits(@Value("${helix.org-units.base-url:${helix.config-service.base-url}}") String baseUrl,
                    ObjectProvider<ActorDirectory> directory) {
        this.client = HelixRestClients.build("common.org-units", baseUrl);
        this.directory = directory;
    }

    /** The org masters as they stand now; 502 {@value #UNAVAILABLE} when either cannot be read. */
    public Snapshot snapshotStrict() {
        List<Map<String, Object>> structures = records(OrgStructurePolicy.STRUCTURE_TYPE);
        List<Map<String, Object>> unitRecords = records(OrgStructurePolicy.UNIT_TYPE);
        Map<String, Object> structure = null;
        for (Map<String, Object> r : structures) {
            if (!OrgStructurePolicy.STRUCTURE_KEY.equals(r.get("recordKey"))) continue;
            if (structure == null || r.get("jurisdiction") == null) structure = payload(r);
        }
        Map<String, Map<String, Object>> units = new LinkedHashMap<>();
        for (Map<String, Object> r : unitRecords) {
            if (!(r.get("recordKey") instanceof String key)) continue;
            if (r.get("jurisdiction") == null || !units.containsKey(key)) units.put(key, payload(r));
        }
        return new Snapshot(OrgStructurePolicy.levels(structure), units);
    }

    /** The deal's placement by its branch, on a fresh strict read. */
    public OrgPlacement placementStrict(String branchCode) {
        return OrgPlacement.placementOf(branchCode, snapshotStrict());
    }

    /**
     * The actor's org unit (its ACTOR_ROLE {@code orgUnit}), with the directory's posture: fail-closed throws, fail-open
     * is null. Null too when no directory is wired.
     */
    public String actorUnit(String actor) {
        ActorDirectory d = directory.getIfAvailable();
        return d == null ? null : d.orgUnit(actor);
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> records(String type) {
        try {
            List<Map<String, Object>> recs = client.get().uri("/api/masters/{t}", type).retrieve().body(List.class);
            return recs == null ? List.of() : recs;
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UNAVAILABLE + ": the " + type + " master could not be read"
                    + " from config-service (" + UpstreamErrors.reason("config-service", e) + ")" + NOTHING_DECIDED);
        }
    }

    private static final String NOTHING_DECIDED = "; nothing was decided on the org hierarchy";

    /**
     * The plain reason of a failed org read, for a caller that states its own refusal around it: the bare "the X master
     * could not be read from config-service (...)" of this class's {@value #UNAVAILABLE}, else the upstream's reason.
     */
    public static String reasonOf(Throwable e) {
        String m = e == null ? null : e.getMessage();
        if (e instanceof ApiException && m != null && m.startsWith(UNAVAILABLE + ": ")) {
            String r = m.substring(UNAVAILABLE.length() + 2);
            return r.endsWith(NOTHING_DECIDED) ? r.substring(0, r.length() - NOTHING_DECIDED.length()) : r;
        }
        return UpstreamErrors.reason("config-service", e);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> payload(Map<String, Object> rec) {
        return rec.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
    }
}
