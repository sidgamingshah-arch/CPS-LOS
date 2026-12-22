package com.helix.common.privacy;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Data protection inside ONE service (G3), over the categories its {@link PersonalDataCatalog} declares and no other
 * table. Every service carries it (helix-common); a service that declares nothing reports that it holds no
 * borrower-side personal data.
 *
 * <ul>
 *   <li>{@link #inventory} / {@link #subject} — READ-ONLY: row counts per category; a data subject's rows (the
 *       data-subject access export).</li>
 *   <li>{@link #preview} — the retention DRY RUN: per category, the rows whose RETENTION_RULE period has passed, the
 *       action the rule names, and the rows a LEGAL_HOLD blocks. Writes nothing.</li>
 *   <li>{@link #erasureAssessment} — per row of a subject: ERASABLE, or REFUSED with the reason (a legal hold, the
 *       retention obligation's basis and the date it ends, the purpose still being served).</li>
 *   <li>{@link #execute} — only for a SERVICE principal acting on a named person's approval (the counterparty-service
 *       data-protection hub): every row is re-evaluated against the rules and holds READ AGAIN from config-service
 *       (strict: unreadable is 502 and nothing is touched), then archived (listed in the archive register), anonymised
 *       (the declared columns replaced) or deleted (only a category declared deletable; otherwise anonymised, and
 *       said so). Each row's act — or its refusal — is an append-only {@link DataProtectionAction}; the run is
 *       idempotent per (run, row).</li>
 * </ul>
 * <p>The audit trail and every other append-only trail are never in scope ({@link DataProtection#NEVER_IN_SCOPE}).
 * Nothing here computes or changes a figure of record.</p>
 */
@Service
public class DataProtectionService {

    private static final Logger log = LoggerFactory.getLogger(DataProtectionService.class);
    static final int MAX_ROWS = 10_000;
    private static final com.helix.common.util.EncryptedStringConverter DECRYPT = new com.helix.common.util.EncryptedStringConverter();
    static final int MAX_IDS_REPORTED = 500;
    public static final String RETENTION = "RETENTION";
    public static final String ERASURE = "ERASURE";

    private final ObjectProvider<PersonalDataCatalog> catalogs;
    private final ObjectProvider<JdbcTemplate> jdbc;
    private final DataProtectionActionRepository actions;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final ConfigMasters config;
    private final String serviceName;
    private final ObjectProvider<KeyedLock> keyedLock;

    public DataProtectionService(ObjectProvider<PersonalDataCatalog> catalogs, ObjectProvider<JdbcTemplate> jdbc,
                                 DataProtectionActionRepository actions, AuditService audit, PlatformTransactionManager txm,
                                 @Value("${helix.config-service.base-url:}") String configUrl,
                                 @Value("${spring.application.name:service}") String serviceName,
                                 ObjectProvider<KeyedLock> keyedLock) {
        this.catalogs = catalogs;
        this.jdbc = jdbc;
        this.actions = actions;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.config = new ConfigMasters(configUrl);
        this.serviceName = serviceName;
        this.keyedLock = keyedLock;
    }

    public String service() {
        return serviceName;
    }

    public List<PersonalDataCatalog.Category> categories() {
        List<PersonalDataCatalog.Category> out = new ArrayList<>();
        catalogs.orderedStream().forEach(c -> {
            for (PersonalDataCatalog.Category cat : c.categories()) {
                if (cat.table() != null && !DataProtection.NEVER_IN_SCOPE.contains(cat.table().toLowerCase(java.util.Locale.ROOT))) {
                    out.add(cat);
                }
            }
        });
        return out;
    }

    // ------------------------------------------------------------------ read-only

    public Map<String, Object> inventory() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", serviceName);
        List<Map<String, Object>> cats = new ArrayList<>();
        for (PersonalDataCatalog.Category c : categories()) {
            Map<String, Object> m = describe(c);
            try {
                Long n = db().queryForObject("SELECT COUNT(*) FROM " + c.table() + where(c.baseWhere(), null), Long.class);
                m.put("rows", n);
            } catch (Exception e) {
                m.put("rows", null);
                m.put("rowsNotStated", "the count could not be read (" + e.getClass().getSimpleName() + ")");
            }
            cats.add(m);
        }
        out.put("categories", cats);
        out.put("holdsPersonalData", !cats.isEmpty());
        out.put("statement", cats.isEmpty()
                ? "This service declares no borrower-side personal-data category."
                : "Read-only inventory of the personal-data categories this service declares; the audit trail is never in scope.");
        return out;
    }

    /** A data subject's rows in this service (read-only), matched on one identifier kind. */
    public Map<String, Object> subject(String kind, String value) {
        if (kind == null || kind.isBlank() || value == null || value.isBlank()) {
            throw ApiException.badRequest("kind and value are required (e.g. kind=COUNTERPARTY_REF&value=CP-…)");
        }
        String k = kind.strip().toUpperCase(java.util.Locale.ROOT);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", serviceName);
        out.put("kind", k);
        List<Map<String, Object>> cats = new ArrayList<>();
        int total = 0;
        for (PersonalDataCatalog.Category c : categories()) {
            String match = c.subjectMatch() == null ? null : c.subjectMatch().get(k);
            if (match == null) continue;
            String cols = String.join(", ", c.exportColumns());
            String sql = "SELECT " + c.idColumn() + " AS dp_id" + (cols.isEmpty() ? "" : ", " + cols) + " FROM " + c.table()
                    + where(c.baseWhere(), match) + " ORDER BY " + c.idColumn() + " LIMIT 200";
            List<Map<String, Object>> rows = new ArrayList<>();
            for (Map<String, Object> r : db().queryForList(sql, value.strip())) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("id", String.valueOf(r.get("dp_id")));
                for (String col : c.exportColumns()) row.put(col, plain(r.get(col)));
                rows.add(row);
            }
            Map<String, Object> m = describe(c);
            m.put("rows", rows);
            m.put("count", rows.size());
            total += rows.size();
            cats.add(m);
        }
        out.put("categories", cats);
        out.put("rowCount", total);
        return out;
    }

    // ------------------------------------------------------------------ the governed rules, read strictly

    /** The retention rules by category and the holds in force — or 502 when config-service cannot be read. */
    public record Policy(Map<String, DataProtection.Rule> rules, List<DataProtection.Hold> holds) {
    }

    public Policy policy(LocalDate today) {
        ConfigMasters.Read r = config.listActive(DataProtection.RETENTION);
        ConfigMasters.Read h = config.listActive(DataProtection.LEGAL_HOLD);
        if (!r.ok() || !h.ok()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The governed retention rules / legal holds could not be read ("
                    + (r.ok() ? h.reason() : r.reason()) + "); no retention act is assessed or taken without them");
        }
        Map<String, DataProtection.Rule> rules = new LinkedHashMap<>();
        for (ConfigMasters.Rec rec : r.records()) {
            DataProtection.Rule rule = DataProtection.rule(rec.recordKey(), rec.payload(), rec.version());
            if (rule != null) rules.put(rule.dataCategory(), rule);
        }
        List<DataProtection.Hold> holds = new ArrayList<>();
        for (ConfigMasters.Rec rec : h.records()) {
            DataProtection.Hold hold = DataProtection.hold(rec.recordKey(), rec.payload(), today);
            if (hold != null) holds.add(hold);
        }
        return new Policy(rules, holds);
    }

    // ------------------------------------------------------------------ the dry run

    /**
     * One row as the retention / erasure rule sees it. {@code relatedRefs}: the further subject references the row is held
     * under (the category's {@code relatedRefsSql}); a SUBJECT hold on any of them covers it.
     */
    record Row(String id, Instant clock, String subjectRef, boolean eligible, Set<String> relatedRefs) {
    }

    public Map<String, Object> preview(LocalDate asOf) {
        return preview(asOf, null);
    }

    /** The dry run, optionally SCOPED to one counterparty reference (a targeted sweep acts on that subject's rows only). */
    public Map<String, Object> preview(LocalDate asOf, String subjectRef) {
        String scope = subjectRef == null || subjectRef.isBlank() ? null : subjectRef.strip();
        LocalDate on = asOf == null ? LocalDate.now(ZoneOffset.UTC) : asOf;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", serviceName);
        out.put("asOf", on.toString());
        out.put("dryRun", true);
        if (categories().isEmpty()) {
            out.put("categories", List.of());
            out.put("statement", "This service declares no borrower-side personal-data category; nothing to assess.");
            return out;
        }
        Policy policy = policy(on);
        List<Map<String, Object>> cats = new ArrayList<>();
        for (PersonalDataCatalog.Category c : categories()) {
            cats.add(previewCategory(c, policy, on, scope));
        }
        out.put("categories", cats);
        out.put("holdsInForce", policy.holds().stream().map(DataProtection.Hold::toMap).toList());
        out.put("statement", "Dry run: nothing was archived, anonymised or deleted. Execution needs a named person's "
                + "approval, re-checks every row against the rules and holds, and never touches an audit trail.");
        return out;
    }

    private Map<String, Object> previewCategory(PersonalDataCatalog.Category c, Policy policy, LocalDate on, String scope) {
        Map<String, Object> m = describe(c);
        DataProtection.Rule rule = policy.rules().get(c.code());
        if (rule == null) {
            m.put("rule", null);
            m.put("status", "NO_RULE");
            m.put("statusReason", "No ACTIVE " + DataProtection.RETENTION + " record for " + c.code() + ": nothing is due");
            return m;
        }
        m.put("rule", rule.toMap());
        String action = effectiveAction(c, rule.action());
        m.put("action", action);
        if (!action.equals(rule.action())) {
            m.put("actionNote", "The rule says DELETE, but rows of " + c.code() + " are referenced by records of record; "
                    + "they are anonymised instead");
        }
        List<String> due = new ArrayList<>();
        List<String> held = new ArrayList<>();
        int notDue = 0;
        int notEligible = 0;
        int noClock = 0;
        Instant cut = on.plusDays(1).atStartOfDay().toInstant(ZoneOffset.UTC);   // the end of the as-of day
        for (Row r : rows(c)) {
            if (scope != null && (r.subjectRef() == null || !r.subjectRef().equalsIgnoreCase(scope))) continue;
            if (!r.eligible()) {
                notEligible++;
                continue;
            }
            if (r.clock() == null) {
                noClock++;
                continue;
            }
            if (r.clock().plus(rule.retainForDays(), ChronoUnit.DAYS).isAfter(cut)) {
                notDue++;
                continue;
            }
            if (heldBy(policy.holds(), c.code(), r) != null) {
                held.add(r.id());
                continue;
            }
            due.add(r.id());
        }
        m.put("status", due.isEmpty() ? "NOTHING_DUE" : "DUE");
        m.put("dueRows", due.size());
        m.put("dueIds", due.size() > MAX_IDS_REPORTED ? due.subList(0, MAX_IDS_REPORTED) : due);
        m.put("blockedByLegalHold", held.size());
        m.put("heldIds", held.size() > MAX_IDS_REPORTED ? held.subList(0, MAX_IDS_REPORTED) : held);
        m.put("notYetDue", notDue);
        m.put("notEligible", notEligible);
        m.put("noRetentionClock", noClock);
        return m;
    }

    // ------------------------------------------------------------------ erasure assessment

    public Map<String, Object> erasureAssessment(String subjectRef, LocalDate asOf) {
        if (subjectRef == null || subjectRef.isBlank()) throw ApiException.badRequest("subjectRef is required");
        LocalDate on = asOf == null ? LocalDate.now(ZoneOffset.UTC) : asOf;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", serviceName);
        out.put("subjectRef", subjectRef);
        out.put("asOf", on.toString());
        if (categories().isEmpty()) {
            out.put("categories", List.of());
            return out;
        }
        Policy policy = policy(on);
        List<Map<String, Object>> cats = new ArrayList<>();
        for (PersonalDataCatalog.Category c : categories()) {
            Map<String, Object> m = describe(c);
            List<Map<String, Object>> verdicts = new ArrayList<>();
            for (Row r : rows(c)) {
                if (r.subjectRef() == null || !r.subjectRef().equalsIgnoreCase(subjectRef.strip())) continue;
                Map<String, Object> v = new LinkedHashMap<>();
                v.put("id", r.id());
                String[] verdict = erasureVerdict(c, policy, r, on);
                v.put("verdict", verdict[0]);
                v.put("reason", verdict[1]);
                verdicts.add(v);
            }
            m.put("rows", verdicts);
            m.put("erasable", verdicts.stream().filter(v -> "ERASABLE".equals(v.get("verdict"))).count());
            m.put("refused", verdicts.stream().filter(v -> !"ERASABLE".equals(v.get("verdict"))).count());
            cats.add(m);
        }
        out.put("categories", cats);
        return out;
    }

    /** {verdict, reason} for erasing one row of a subject. */
    String[] erasureVerdict(PersonalDataCatalog.Category c, Policy policy, Row r, LocalDate on) {
        DataProtection.Hold hold = heldBy(policy.holds(), c.code(), r);
        if (hold != null) {
            return new String[]{"REFUSED_LEGAL_HOLD", "Under legal hold " + hold.id() + " (" + hold.matter() + "): " + hold.reason()};
        }
        if (!r.eligible()) {
            return new String[]{"REFUSED_PURPOSE_ACTIVE", "The purpose it is processed for is still being served (the "
                    + "relationship or application is live); it is erased only once that ends"};
        }
        DataProtection.Rule rule = policy.rules().get(c.code());
        if (rule != null && rule.minimumRetentionDays() != null) {
            if (r.clock() == null) {
                return new String[]{"REFUSED_OBLIGATION", "Retention obligation (" + rule.obligationBasis() + "): when the "
                        + "retention period started is not stated, so it cannot be shown to have ended"};
            }
            LocalDate until = r.clock().plus(rule.minimumRetentionDays(), ChronoUnit.DAYS).atZone(ZoneOffset.UTC).toLocalDate();
            if (until.isAfter(on)) {
                return new String[]{"REFUSED_OBLIGATION", "Retention obligation (" + rule.obligationBasis() + "): kept for "
                        + rule.minimumRetentionDays() + " days after " + (rule.clockStartsAt() == null || rule.clockStartsAt().isBlank()
                        ? "the retention clock starts" : rule.clockStartsAt()) + ", until " + until};
            }
        }
        return new String[]{"ERASABLE", rule == null ? "No retention obligation is recorded for " + c.code()
                : "The retention obligation has ended; the row can be anonymised"};
    }

    // ------------------------------------------------------------------ execution (a SERVICE principal, on approval)

    /** One item of an approved plan: a category and the row ids the preview / assessment found. */
    public record PlanItem(String dataCategory, List<String> ids) {
    }

    public Map<String, Object> execute(String runRef, String mode, String onBehalfOf, String subjectRef,
                                       List<PlanItem> plan, String actor, LocalDate asOf) {
        if (runRef == null || !runRef.matches("(RSW|DSR)-[A-Z0-9-]{1,30}")) {
            throw ApiException.badRequest("runRef names the sweep or data-subject request (RSW-… / DSR-…)");
        }
        if (!RETENTION.equals(mode) && !ERASURE.equals(mode)) throw ApiException.badRequest("mode is RETENTION or ERASURE");
        if (onBehalfOf == null || onBehalfOf.isBlank()) throw ApiException.badRequest("onBehalfOf names the approver");
        if (ERASURE.equals(mode) && (subjectRef == null || subjectRef.isBlank())) {
            throw ApiException.badRequest("an ERASURE names its subjectRef");
        }
        LocalDate on = asOf == null ? LocalDate.now(ZoneOffset.UTC) : asOf;
        Policy policy = policy(on);    // read again: a hold placed since the preview blocks now
        Map<String, PersonalDataCatalog.Category> byCode = new LinkedHashMap<>();
        for (PersonalDataCatalog.Category c : categories()) byCode.put(c.code(), c);
        List<Map<String, Object>> results = new ArrayList<>();
        int applied = 0;
        int refused = 0;
        for (PlanItem item : plan == null ? List.<PlanItem>of() : plan) {
            PersonalDataCatalog.Category c = byCode.get(item.dataCategory());
            if (c == null) continue;   // a category this service does not hold
            Set<String> want = new HashSet<>(item.ids() == null ? List.of() : item.ids());
            Map<String, Object> res = tx.execute(st -> {
                KeyedLock lock = keyedLock.getIfAvailable();
                if (lock != null) lock.lock("dp-execute", runRef + "/" + c.code());
                Set<String> done = new HashSet<>();
                for (DataProtectionAction a : actions.findByRunRefOrderByIdAsc(runRef)) {
                    if (a.getDataCategory().equals(c.code())) done.add(a.getRowId());
                }
                DataProtection.Rule rule = policy.rules().get(c.code());
                String action = ERASURE.equals(mode) ? (c.deletable() ? "DELETE" : "ANONYMISE")
                        : rule == null ? null : effectiveAction(c, rule.action());
                int ok = 0;
                int no = 0;
                List<Map<String, Object>> refusedRows = new ArrayList<>();
                Instant cut = on.plusDays(1).atStartOfDay().toInstant(ZoneOffset.UTC);
                for (Row r : rows(c)) {
                    if (!want.contains(r.id()) || done.contains(r.id())) continue;
                    String why = null;
                    if (RETENTION.equals(mode)) {
                        if (subjectRef != null && !subjectRef.isBlank()
                                && (r.subjectRef() == null || !r.subjectRef().equalsIgnoreCase(subjectRef.strip()))) {
                            why = "outside the sweep's scope (" + subjectRef.strip() + ")";
                        } else if (rule == null) why = "no ACTIVE retention rule for " + c.code() + " any more";
                        else if (!r.eligible()) why = "the row is no longer eligible (the relationship or application is live)";
                        else if (r.clock() == null) why = "the retention clock is not stated";
                        else if (r.clock().plus(rule.retainForDays(), ChronoUnit.DAYS).isAfter(cut)) why = "the retention period has not passed";
                        else {
                            DataProtection.Hold hold = heldBy(policy.holds(), c.code(), r);
                            if (hold != null) why = "under legal hold " + hold.id() + " (" + hold.matter() + ")";
                        }
                    } else {
                        if (r.subjectRef() == null || !r.subjectRef().equalsIgnoreCase(subjectRef.strip())) {
                            why = "the row does not belong to " + subjectRef;
                        } else {
                            String[] v = erasureVerdict(c, policy, r, on);
                            if (!"ERASABLE".equals(v[0])) why = v[0] + ": " + v[1];
                        }
                    }
                    DataProtectionAction a = new DataProtectionAction();
                    a.setRunRef(runRef);
                    a.setMode(mode);
                    a.setDataCategory(c.code());
                    a.setTableName(c.table());
                    a.setRowId(r.id());
                    a.setAction(action == null ? "NONE" : action);
                    a.setExecutedBy(actor);
                    a.setOnBehalfOf(onBehalfOf.strip());
                    a.setExecutedAt(Instant.now());
                    if (why != null) {
                        a.setOutcome("REFUSED");
                        a.setReason(cut(why, 600));
                        no++;
                        Map<String, Object> rr = new LinkedHashMap<>();
                        rr.put("id", r.id());
                        rr.put("reason", why);
                        refusedRows.add(rr);
                    } else {
                        apply(c, action, r.id());
                        a.setOutcome("APPLIED");
                        a.setReason("ARCHIVE".equals(action) ? "listed in the archive register; the row stays in place"
                                : "ANONYMISE".equals(action) ? "columns " + String.join(", ", c.anonymise().keySet()) + " replaced"
                                : "row deleted");
                        ok++;
                    }
                    actions.save(a);
                }
                Map<String, Object> detail = new LinkedHashMap<>();
                detail.put("mode", mode);
                detail.put("dataCategory", c.code());
                detail.put("table", c.table());
                detail.put("action", action);
                detail.put("applied", ok);
                detail.put("refused", no);
                detail.put("onBehalfOf", onBehalfOf.strip());
                detail.put("executedBy", actor);
                if (rule != null) detail.put("rule", rule.toMap());
                audit.engine(ERASURE.equals(mode) ? "ERASURE_ACTIONS_APPLIED" : "RETENTION_ACTIONS_APPLIED",
                        "DataProtection", runRef, "%s %s on %s: %d applied, %d refused (approved by %s)"
                                .formatted(mode, action, c.code(), ok, no, onBehalfOf.strip()), detail);
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("dataCategory", c.code());
                m.put("table", c.table());
                m.put("action", action);
                m.put("applied", ok);
                m.put("refused", no);
                m.put("refusedRows", refusedRows.size() > MAX_IDS_REPORTED ? refusedRows.subList(0, MAX_IDS_REPORTED) : refusedRows);
                return m;
            });
            applied += ((Number) res.get("applied")).intValue();
            refused += ((Number) res.get("refused")).intValue();
            results.add(res);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", serviceName);
        out.put("runRef", runRef);
        out.put("mode", mode);
        out.put("applied", applied);
        out.put("refused", refused);
        out.put("categories", results);
        return out;
    }

    public List<DataProtectionAction> actionsFor(String runRef) {
        return runRef == null || runRef.isBlank() ? actions.findTop200ByOrderByIdDesc() : actions.findByRunRefOrderByIdAsc(runRef);
    }

    // ------------------------------------------------------------------ internals

    private void apply(PersonalDataCatalog.Category c, String action, String id) {
        Object key = idValue(id);
        switch (action) {
            case "ARCHIVE" -> {
                // the archive register is the DataProtectionAction row itself; the data stays in place
            }
            case "ANONYMISE" -> {
                List<String> cols = new ArrayList<>(c.anonymise().keySet());
                if (cols.isEmpty()) return;
                StringBuilder set = new StringBuilder();
                List<Object> args = new ArrayList<>();
                for (String col : cols) {
                    if (set.length() > 0) set.append(", ");
                    set.append(col).append(" = ?");
                    args.add(c.anonymise().get(col));
                }
                args.add(key);
                db().update("UPDATE " + c.table() + " SET " + set + " WHERE " + c.idColumn() + " = ?", args.toArray());
            }
            case "DELETE" -> db().update("DELETE FROM " + c.table() + " WHERE " + c.idColumn() + " = ?", key);
            default -> throw new IllegalStateException("unknown action " + action);
        }
    }

    /** DELETE only where the category allows it; otherwise the row is anonymised (it is referenced by records of record). */
    static String effectiveAction(PersonalDataCatalog.Category c, String ruleAction) {
        if ("DELETE".equals(ruleAction) && !c.deletable()) return "ANONYMISE";
        return ruleAction;
    }

    List<Row> rows(PersonalDataCatalog.Category c) {
        String clock = c.clockSql() == null ? "NULL" : c.clockSql();
        String subject = c.subjectRefSql() == null ? "NULL" : c.subjectRefSql();
        String eligible = c.eligibleWhere() == null ? "1" : "CASE WHEN " + c.eligibleWhere() + " THEN 1 ELSE 0 END";
        String sql = "SELECT " + c.idColumn() + " AS dp_id, (" + clock + ") AS dp_clock, (" + subject + ") AS dp_subject, ("
                + eligible + ") AS dp_eligible FROM " + c.table() + where(c.baseWhere(), null) + " ORDER BY " + c.idColumn()
                + " LIMIT " + MAX_ROWS;
        Map<String, Set<String>> related = new LinkedHashMap<>();
        if (c.relatedRefsSql() != null && !c.relatedRefsSql().isBlank()) {
            for (Map<String, Object> r : db().queryForList(c.relatedRefsSql())) {
                Object ref = r.get("dp_ref");
                if (ref == null || String.valueOf(ref).isBlank()) continue;
                related.computeIfAbsent(String.valueOf(r.get("dp_id")), k -> new HashSet<>()).add(String.valueOf(ref).strip());
            }
        }
        List<Row> out = new ArrayList<>();
        for (Map<String, Object> r : db().queryForList(sql)) {
            Object el = r.get("dp_eligible");
            boolean eligibleRow = el instanceof Number n ? n.intValue() == 1 : "1".equals(String.valueOf(el))
                    || Boolean.TRUE.equals(el);
            String id = String.valueOf(r.get("dp_id"));
            out.add(new Row(id, DataProtection.instant(r.get("dp_clock")),
                    r.get("dp_subject") == null ? null : String.valueOf(r.get("dp_subject")), eligibleRow,
                    related.getOrDefault(id, Set.of())));
        }
        return out;
    }

    static DataProtection.Hold heldBy(Collection<DataProtection.Hold> holds, String category, String subjectRef) {
        for (DataProtection.Hold h : holds) if (h.covers(category, subjectRef)) return h;
        return null;
    }

    /** The hold covering a row: one on its category, its own subject, or any subject it is also held under. */
    static DataProtection.Hold heldBy(Collection<DataProtection.Hold> holds, String category, Row r) {
        DataProtection.Hold own = heldBy(holds, category, r.subjectRef());
        if (own != null) return own;
        for (String ref : r.relatedRefs()) {
            DataProtection.Hold h = heldBy(holds, category, ref);
            if (h != null) return h;
        }
        return null;
    }

    private static String where(String base, String match) {
        List<String> parts = new ArrayList<>();
        if (base != null && !base.isBlank()) parts.add("(" + base + ")");
        if (match != null && !match.isBlank()) parts.add("(" + match + ")");
        return parts.isEmpty() ? "" : " WHERE " + String.join(" AND ", parts);
    }

    private static Map<String, Object> describe(PersonalDataCatalog.Category c) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("dataCategory", c.code());
        m.put("label", c.label());
        m.put("table", c.table());
        m.put("exportColumns", c.exportColumns());
        m.put("anonymisedColumns", new ArrayList<>(c.anonymise().keySet()));
        m.put("deletable", c.deletable());
        m.put("identifierKinds", c.subjectMatch() == null ? List.of() : new ArrayList<>(c.subjectMatch().keySet()));
        m.put("note", c.note());
        return m;
    }

    private static Object idValue(String id) {
        try {
            return Long.parseLong(id);
        } catch (NumberFormatException e) {
            return id;
        }
    }

    private static Object plain(Object v) {
        if (v == null || v instanceof Number || v instanceof Boolean) return v;
        if (v instanceof java.sql.Timestamp t) return t.toInstant().toString();
        // a column the owning entity encrypts at rest (UBO names, screening text) is shown decrypted; the converter passes
        // any value that is not one of its blobs through unchanged, so a plaintext column reads as stored
        return DECRYPT.convertToEntityAttribute(String.valueOf(v));
    }

    private JdbcTemplate db() {
        JdbcTemplate t = jdbc.getIfAvailable();
        if (t == null) throw new IllegalStateException("no JdbcTemplate in this service");
        return t;
    }

    private static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }

    static {
        log.debug("data protection engine loaded");
    }
}
