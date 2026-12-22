package com.helix.portfolio.reports;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.http.HelixRestClients;
import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import com.helix.common.report.ReportSourceGate;
import com.helix.common.web.UpstreamErrors;
import com.helix.portfolio.entity.ReportScheduleRun;
import com.helix.portfolio.repo.ReportScheduleRunRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.IsoFields;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Theme M: scheduled report sends. Each ACTIVE {@code REPORT_SCHEDULE} (maker-checker, config-service) names a saved
 * {@code REPORT_DEFINITION}, a cadence and recipient ROLES. One pass sends each schedule at most ONCE per period (the
 * UTC day, ISO week or month): the saved report is run as the declared reader ({@value ReportSourceGate#READER}) so a
 * report that cannot run is never announced, then a {@code report_schedule_runs} row (unique per schedule and period)
 * and a lifecycle notice ({@code REPORT_SCHEDULED_SEND}, dedupe {@code report-schedule:<key>:<period>}) are written in
 * ONE transaction under {@code KeyedLock("report-schedule", <key>|<period>)}. Delivery is the existing notification
 * outbox (no new transport); the notice carries the report's name and period, never its rows or a count — each
 * recipient opens the report under their own scope.
 *
 * <p>The schedule list is read STRICTLY: an unreadable config-service ends the pass with nothing sent (recorded on the
 * result), never a silent "no schedules". A report that fails to run is audited {@code REPORT_SCHEDULE_FAILED} and
 * retried on the next tick. Runs through {@link ScheduledSweepRunner} (ClusterLock.runIfFree): one instance per tick;
 * {@code POST /api/sweeps/report-schedule-sweep/run-now} is a named person's act. Nothing here writes a figure.</p>
 */
@Component
public class ReportScheduleSweep implements ScheduledSweep {

    private static final Logger log = LoggerFactory.getLogger(ReportScheduleSweep.class);

    public static final String NAME = "report-schedule-sweep";
    public static final String PRINCIPAL = "system.report-scheduler";
    public static final String EVENT = "REPORT_SCHEDULED_SEND";
    static final String LOCK = KeyedLock.register("report-schedule");

    private final RestClient config;
    private final ReportEngine engine;
    private final ReportDefinitionClient definitions;
    private final ReportScheduleRunRepository runs;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final KeyedLock keyedLock;
    private final ScheduledSweepRunner runner;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final boolean enabled;

    public ReportScheduleSweep(@Value("${helix.config-service.base-url}") String configUrl, ReportEngine engine,
                               ReportDefinitionClient definitions, ReportScheduleRunRepository runs,
                               ObjectProvider<LifecycleNoticeService> notices, KeyedLock keyedLock,
                               ScheduledSweepRunner runner, AuditService audit, PlatformTransactionManager txm,
                               @Value("${helix.reports.schedule-sweep.enabled:true}") boolean enabled) {
        this.config = HelixRestClients.build("portfolio.reports.schedules", configUrl);
        this.engine = engine;
        this.definitions = definitions;
        this.runs = runs;
        this.notices = notices;
        this.keyedLock = keyedLock;
        this.runner = runner;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.enabled = enabled;
    }

    @Override
    public String name() {
        return NAME;
    }

    /** Hourly by default: a schedule is sent on the first tick of its period; later ticks find the run and skip. */
    @Scheduled(cron = "${helix.reports.schedule-sweep.cron:0 41 * * * *}")
    public void tick() {
        if (enabled) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(PRINCIPAL));
    }

    /** The period a cadence is idempotent over, for a UTC date. */
    public static String periodFor(String cadence, LocalDate d) {
        return switch (cadence == null ? "" : cadence.toUpperCase(Locale.ROOT)) {
            case "DAILY" -> d.toString();
            case "WEEKLY" -> String.format("%d-W%02d", d.get(IsoFields.WEEK_BASED_YEAR), d.get(IsoFields.WEEK_OF_WEEK_BASED_YEAR));
            case "MONTHLY" -> d.toString().substring(0, 7);
            default -> null;
        };
    }

    @Override
    @SuppressWarnings("unchecked")
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("triggeredBy", actor);
        List<Map<String, Object>> schedules;
        try {
            List<?> raw = config.get().uri("/api/masters/REPORT_SCHEDULE").retrieve().body(List.class);
            schedules = raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            String why = UpstreamErrors.reason("config-service", e);
            log.warn("report schedules unreadable ({}); nothing sent this pass", why);
            out.put("schedulesRead", false);
            out.put("reason", "REPORT_SCHEDULE could not be read: " + why + ". Nothing was sent.");
            return out;
        }
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        List<String> sent = new ArrayList<>();
        List<String> already = new ArrayList<>();
        List<String> failed = new ArrayList<>();
        List<String> inactive = new ArrayList<>();
        for (Map<String, Object> s : schedules) {
            if (!"ACTIVE".equals(s.get("status"))) continue;
            String key = String.valueOf(s.get("recordKey"));
            Map<String, Object> p = s.get("payload") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
            if (Boolean.FALSE.equals(p.get("active"))) {
                inactive.add(key);
                continue;
            }
            String cadence = String.valueOf(p.get("cadence")).toUpperCase(Locale.ROOT);
            String period = periodFor(cadence, today);
            if (period == null) {
                failed.add(key + " (cadence " + cadence + " is not DAILY, WEEKLY or MONTHLY)");
                continue;
            }
            if (runs.findByScheduleKeyAndPeriod(key, period).isPresent()) {
                already.add(key + "@" + period);
                continue;
            }
            String reportKey = String.valueOf(p.get("reportKey"));
            ReportResult result;
            String title;
            String dataset;
            try {
                ReportDefinition def = definitions.load(reportKey);
                title = p.get("title") instanceof String t && !t.isBlank() ? t
                        : def.title() == null ? reportKey : def.title();
                dataset = def.dataset();
                result = engine.run(def, ReportSourceGate.READER);
            } catch (RuntimeException e) {
                String why = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
                failed.add(key + "@" + period + " (" + why + ")");
                audit.engine("REPORT_SCHEDULE_FAILED", "ReportSchedule", key,
                        "Scheduled report " + key + " could not run for " + period + ": " + why
                                + ". Nothing was sent; the next tick retries.",
                        Map.of("schedule", key, "reportKey", reportKey, "period", period, "reason", why));
                continue;
            }
            List<String> roles = new ArrayList<>();
            if (p.get("recipientRoles") instanceof List<?> l) for (Object o : l) roles.add(String.valueOf(o));
            Integer version = s.get("version") instanceof Number n ? n.intValue() : null;
            final String ttl = title;
            final String ds = dataset;
            final int rowCount = result.returnedRows();
            Boolean wrote = tx.execute(st -> {
                keyedLock.lock(LOCK, key + "|" + period);   // first statement: the second instance waits, then reads
                if (runs.findByScheduleKeyAndPeriod(key, period).isPresent()) return false;
                ReportScheduleRun r = new ReportScheduleRun();
                r.setScheduleKey(key);
                r.setScheduleVersion(version);
                r.setReportKey(reportKey);
                r.setDataset(ds);
                r.setCadence(cadence);
                r.setPeriod(period);
                r.setStatus("SENT");
                r.setRowCount(rowCount);
                r.setRecipientRoles(String.join(",", roles));
                r.setRanBy(PRINCIPAL);
                r.setCreatedAt(Instant.now());
                runs.save(r);
                LifecycleNoticeService ns = notices.getIfAvailable();
                if (ns != null) {
                    Map<String, Object> vars = new LinkedHashMap<>();
                    vars.put("reportTitle", ttl);
                    vars.put("reportKey", reportKey);
                    vars.put("dataset", ds);
                    vars.put("period", period);
                    vars.put("cadence", cadence);
                    vars.put("addressedRoles", roles);
                    LifecycleNotice n = ns.record(new LifecycleNoticeService.Notice(EVENT, "ReportSchedule", key,
                            "report-schedule:" + key + ":" + period, null, null, List.of(), vars, PRINCIPAL));
                    if (n != null) r.setNoticeId(n.getId());
                }
                audit.engine("REPORT_SCHEDULE_SENT", "ReportSchedule", key,
                        "Scheduled report " + key + " (" + reportKey + ") sent for " + period + " to "
                                + String.join(", ", roles),
                        Map.of("schedule", key, "reportKey", reportKey, "period", period, "cadence", cadence,
                                "recipientRoles", roles, "triggeredBy", actor == null ? PRINCIPAL : actor));
                return true;
            });
            if (Boolean.TRUE.equals(wrote)) sent.add(key + "@" + period);
            else already.add(key + "@" + period);
        }
        out.put("schedulesRead", true);
        out.put("sent", sent);
        out.put("alreadySent", already);
        out.put("failed", failed);
        out.put("inactive", inactive);
        return out;
    }
}
