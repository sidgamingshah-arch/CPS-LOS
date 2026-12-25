package com.helix.portfolio.dashboard;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.report.DashboardDefinitionPolicy;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.portfolio.reports.DatasetRegistry;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

/**
 * Week U5 (lane e): personal dashboards, the owner's alone. A row is found by the owner's canonical, lower-cased key
 * and ALSO checked with {@link ActorIdentity#same} against the reader, so anyone else gets 404 (never 403: a key's
 * existence does not leak). A save is validated as a shared dashboard is (the structural policy, then the reference
 * check; 400, nothing stored), creates only an absent key (409 {@code PERSONAL_DASHBOARD_EXISTS}), updates only the
 * current version (409 {@code PERSONAL_DASHBOARD_MOVED}) and respects the per-owner cap (409
 * {@code PERSONAL_DASHBOARD_LIMIT}). The per-owner {@link KeyedLock} is the FIRST statement of every write transaction
 * (the cap is a check-then-act), and the unique index on (owner_key, dashboard_key) answers a loser 409.
 */
@Service
public class PersonalDashboardService {

    public static final String LOCK = KeyedLock.register("personal-dashboard");

    private final PersonalDashboardRepository repo;
    private final DatasetRegistry datasets;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final int maxPerOwner;

    public PersonalDashboardService(PersonalDashboardRepository repo, DatasetRegistry datasets, AuditService audit,
                                    KeyedLock keyedLock,
                                    @Value("${helix.dashboards.personal.max-per-owner:20}") int maxPerOwner) {
        this.repo = repo;
        this.datasets = datasets;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.maxPerOwner = Math.max(1, maxPerOwner);
    }

    public static String ownerKey(String owner) {
        String c = ActorIdentity.canonicalise(owner);
        return c == null ? "" : c.toLowerCase(Locale.ROOT);
    }

    /** The reader's own dashboards, in key order. */
    public List<PersonalDashboard> list(String reader) {
        return repo.findByOwnerKeyOrderByDashboardKeyAsc(ownerKey(reader)).stream()
                .filter(r -> ActorIdentity.same(r.getOwner(), reader)).toList();
    }

    /** The reader's dashboard by key, or 404 (also when it is someone else's). */
    public PersonalDashboard require(String reader, String key) {
        return find(reader, key).orElseThrow(() -> ApiException.notFound("No personal dashboard '" + key + "' of yours"));
    }

    private Optional<PersonalDashboard> find(String reader, String key) {
        if (key == null) return Optional.empty();
        return repo.findByOwnerKeyAndDashboardKey(ownerKey(reader), key)
                .filter(r -> ActorIdentity.same(r.getOwner(), reader));
    }

    /** The problems of a stored definition (empty = it runs). */
    public List<String> problems(PersonalDashboard d) {
        return DashboardReferences.check(d.getDashboardKey(), d.getDefinition(), datasets);
    }

    /**
     * Save. With a baseVersion, an optional baseSha256 also names the definition the change was made against: a
     * delete and a fresh save restart the version at 1, so a stated sha256 that differs is refused as MOVED.
     */
    @Transactional
    public PersonalDashboard save(String reader, String key, Map<String, Object> definition, Integer baseVersion,
                                  String baseSha256) {
        String ok = ownerKey(reader);
        keyedLock.lock(LOCK, ok);                                    // FIRST statement: the cap is a check-then-act
        List<String> problems = DashboardReferences.check(key, definition, datasets);
        if (!problems.isEmpty()) {
            throw ApiException.badRequest(DashboardRegistry.INVALID + ": personal dashboard '" + key + "': "
                    + HumanText.list(problems) + ". Nothing was saved.");
        }
        if (DashboardDefinitionPolicy.retired(definition)) {
            throw ApiException.badRequest(DashboardRegistry.INVALID + ": a personal dashboard is deleted, not "
                    + "switched off; leave 'active' out. Nothing was saved.");
        }
        Optional<PersonalDashboard> held = repo.findByOwnerKeyAndDashboardKey(ok, key);
        Instant now = Instant.now();
        PersonalDashboard row;
        if (baseVersion == null) {
            if (held.isPresent()) {
                throw ApiException.conflict("PERSONAL_DASHBOARD_EXISTS: you already hold a personal dashboard '"
                        + key + "' (version " + held.get().getVersion() + "); send its version as baseVersion to "
                        + "change it");
            }
            if (repo.countByOwnerKey(ok) >= maxPerOwner) {
                throw ApiException.conflict("PERSONAL_DASHBOARD_LIMIT: you hold " + maxPerOwner + " personal "
                        + "dashboards, the most one person may keep; delete one first");
            }
            row = new PersonalDashboard();
            row.setOwner(reader);
            row.setOwnerKey(ok);
            row.setDashboardKey(key);
            row.setVersion(1);
            row.setCreatedAt(now);
        } else {
            row = held.filter(r -> ActorIdentity.same(r.getOwner(), reader))
                    .orElseThrow(() -> ApiException.notFound("No personal dashboard '" + key + "' of yours"));
            if (row.getVersion() != baseVersion) {
                throw ApiException.conflict("PERSONAL_DASHBOARD_MOVED: '" + key + "' is at version "
                        + row.getVersion() + ", not " + baseVersion + "; reload it and save again");
            }
            if (baseSha256 != null && !baseSha256.equals(row.getDefinitionSha256())) {
                throw ApiException.conflict("PERSONAL_DASHBOARD_MOVED: '" + key + "' was replaced since you opened "
                        + "it (another definition at version " + row.getVersion() + "); reload it and save again");
            }
            row.setVersion(row.getVersion() + 1);
        }
        row.setTitle(String.valueOf(definition.get("title")));
        row.setDefinition(definition);
        row.setDefinitionSha256(sha256(DashboardDefinitionPolicy.canonicalJson(definition)));
        row.setUpdatedAt(now);
        row = repo.save(row);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("dashboardKey", key);
        detail.put("version", row.getVersion());
        detail.put("definitionSha256", row.getDefinitionSha256());
        audit.human(reader, "PERSONAL_DASHBOARD_SAVED", "PersonalDashboard", row.getOwner() + "/" + key,
                reader + " saved the personal dashboard '" + key + "' (version " + row.getVersion() + ")", detail);
        return row;
    }

    /** Delete at a version; an optional sha256 also names the definition (see save). */
    @Transactional
    public void delete(String reader, String key, Integer version, String sha) {
        keyedLock.lock(LOCK, ownerKey(reader));                      // FIRST statement, as for a save
        PersonalDashboard row = require(reader, key);
        if (version == null) {
            throw ApiException.badRequest("version is required to delete a personal dashboard");
        }
        if (row.getVersion() != version) {
            throw ApiException.conflict("PERSONAL_DASHBOARD_MOVED: '" + key + "' is at version " + row.getVersion()
                    + ", not " + version + "; reload it before deleting");
        }
        if (sha != null && !sha.equals(row.getDefinitionSha256())) {
            throw ApiException.conflict("PERSONAL_DASHBOARD_MOVED: '" + key + "' was replaced since you opened it "
                    + "(another definition at version " + row.getVersion() + "); reload it before deleting");
        }
        repo.delete(row);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("dashboardKey", key);
        detail.put("version", row.getVersion());
        detail.put("definitionSha256", row.getDefinitionSha256());
        audit.human(reader, "PERSONAL_DASHBOARD_DELETED", "PersonalDashboard", row.getOwner() + "/" + key,
                reader + " deleted the personal dashboard '" + key + "' (version " + row.getVersion() + ")", detail);
    }

    static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
