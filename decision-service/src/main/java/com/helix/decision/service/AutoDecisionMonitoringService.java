package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.http.HelixRestClients;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.entity.AutoDecision;
import com.helix.decision.entity.AutoDecisionDriftAlert;
import com.helix.decision.entity.AutoDecisionQaReview;
import com.helix.decision.entity.AutoDecisionShadow;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.AutoDecisionDriftAlertRepository;
import com.helix.decision.repo.AutoDecisionMonitoringReads;
import com.helix.decision.repo.AutoDecisionQaReviewRepository;
import com.helix.decision.repo.AutoDecisionReads;
import com.helix.decision.repo.AutoDecisionShadowReads;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;

/**
 * BDB H.5 — automated-decision monitoring and drift. A pure, deterministic READ over the rows of record:
 * {@code auto_decisions} (every evaluation the policy made), {@code auto_decision_shadows}, the QA reviews, the credit
 * decisions and portfolio-service's exposures. Every rate states its numerator and denominator; a rate whose
 * denominator is zero, or whose source cannot be read, is NOT_STATED with the reason — never 0.
 *
 * <p>Drift ({@link #assessDrift}): for each pack + scheme the policy has evaluated, the pack's {@code driftThresholds}
 * (a scheme's own over the pack's) are compared with the last {@code windowDays}: the decline rate against
 * {@code expectedDeclineRate} ± {@code maxDeclineRateDeviation}, the refer rate against {@code maxReferRate}, the QA flag
 * rate against {@code maxQaFlagRate}. Below {@code minVolume} evaluations (or {@code minQaReviews} reviews) a metric is
 * INSUFFICIENT_VOLUME; with no threshold it is NOT_ASSESSED. A breach raised by the sweep ({@link #raiseAlerts}) is one
 * {@link AutoDecisionDriftAlert} per pack, scheme, metric and window end (idempotent), one lifecycle notice and one
 * audit event. Nothing here decides, suspends or moves anything: pulling the kill switch stays a person's act.</p>
 */
@Service
public class AutoDecisionMonitoringService {

    private static final Logger log = LoggerFactory.getLogger(AutoDecisionMonitoringService.class);

    static final String PRINCIPAL = "system.auto-decision-monitor";
    static final String NO_SCHEME = "(out of scope)";
    static final int DELINQUENCY_DPD = 30;
    static final int DELINQUENCY_MONTHS = 6;

    private final AutoDecisionReads evaluations;
    private final AutoDecisionShadowReads shadows;
    private final AutoDecisionQaReviewRepository reviews;
    private final AutoDecisionMonitoringReads decisions;
    private final AutoDecisionDriftAlertRepository alerts;
    private final AuditService audit;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final RestClient portfolio;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.db.KeyedLock keyedLock;

    public AutoDecisionMonitoringService(AutoDecisionReads evaluations, AutoDecisionShadowReads shadows,
                                         AutoDecisionQaReviewRepository reviews, AutoDecisionMonitoringReads decisions,
                                         AutoDecisionDriftAlertRepository alerts, AuditService audit,
                                         ObjectProvider<LifecycleNoticeService> notices, PlatformTransactionManager txm,
                                         @Value("${helix.config-service.base-url}") String configUrl,
                                         @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolioUrl) {
        this.evaluations = evaluations;
        this.shadows = shadows;
        this.reviews = reviews;
        this.decisions = decisions;
        this.alerts = alerts;
        this.audit = audit;
        this.notices = notices;
        this.tx = new TransactionTemplate(txm);
        this.config = HelixRestClients.named("decision.auto-decision.monitoring.config")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(configUrl);
        this.portfolio = HelixRestClients.named("decision.auto-decision.monitoring.portfolio")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(15))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(portfolioUrl);
    }

    // ================================================================ the monitoring read

    /** {@code from} / {@code to}: ISO dates (UTC days, both inclusive), either optional; {@code scheme} optional. */
    public Map<String, Object> monitoring(String from, String to, String scheme) {
        Instant start = day(from, "from", false);
        Instant end = day(to, "to", true);
        if (start != null && end != null && !start.isBefore(end)) {
            throw ApiException.badRequest("from (" + from + ") must not be after to (" + to + ")");
        }
        String sc = scheme == null || scheme.isBlank() ? null : scheme.trim();
        List<AutoDecision> evals = tx.execute(s -> evaluations.findAllByOrderByIdAsc());
        List<AutoDecisionShadow> shadowRows = tx.execute(s -> shadows.findAllByOrderByIdAsc());
        List<AutoDecisionQaReview> qa = tx.execute(s -> reviews.findAllByOrderByIdAsc());
        List<CreditDecision> decided = tx.execute(s -> decisions.findByStatusOrderByIdAsc("DECIDED"));

        List<AutoDecision> inEvals = new ArrayList<>();
        for (AutoDecision a : evals) {
            if (!within(a.getCreatedAt(), start, end)) continue;
            if (sc != null && !sc.equals(a.getSchemeCode())) continue;
            inEvals.add(a);
        }
        List<AutoDecisionShadow> inShadows = new ArrayList<>();
        for (AutoDecisionShadow a : shadowRows) {
            if (!within(a.getCreatedAt(), start, end)) continue;
            if (sc != null && !sc.equals(a.getSchemeCode())) continue;
            inShadows.add(a);
        }
        List<AutoDecisionQaReview> inQa = new ArrayList<>();
        for (AutoDecisionQaReview r : qa) {
            if (!within(r.getDecidedAt(), start, end)) continue;
            if (sc != null && !sc.equals(r.getSchemeCode())) continue;
            inQa.add(r);
        }

        // Volumes and rates per scheme, and per scheme and month.
        Map<String, List<AutoDecision>> byScheme = new TreeMap<>();
        Map<String, Map<String, List<AutoDecision>>> bySchemePeriod = new TreeMap<>();
        for (AutoDecision a : inEvals) {
            String k = a.getSchemeCode() == null ? NO_SCHEME : a.getSchemeCode();
            byScheme.computeIfAbsent(k, x -> new ArrayList<>()).add(a);
            bySchemePeriod.computeIfAbsent(k, x -> new TreeMap<>()).computeIfAbsent(month(a.getCreatedAt()), x -> new ArrayList<>()).add(a);
        }
        List<Map<String, Object>> schemes = new ArrayList<>();
        for (Map.Entry<String, List<AutoDecision>> e : byScheme.entrySet()) {
            Map<String, Object> row = outcomeBlock(e.getValue());
            row.put("scheme", e.getKey());
            row.put("packCodes", new TreeSet<>(e.getValue().stream().map(AutoDecision::getPackCode).toList()));
            List<Map<String, Object>> periods = new ArrayList<>();
            for (Map.Entry<String, List<AutoDecision>> p : bySchemePeriod.get(e.getKey()).entrySet()) {
                Map<String, Object> pr = outcomeBlock(p.getValue());
                pr.put("period", p.getKey());
                periods.add(pr);
            }
            row.put("periods", periods);
            row.put("qa", qaBlock(inQa.stream().filter(r -> e.getKey().equals(r.getSchemeCode() == null ? NO_SCHEME : r.getSchemeCode())).toList()));
            schemes.add(row);
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("from", from);
        out.put("to", to);
        out.put("scheme", sc);
        out.put("provenance", "DETERMINISTIC · POLICY");
        out.put("basis", "auto_decisions rows (one per evaluation the policy made at routing), by created time (UTC);"
                + " QA reviews by the decision's decided time; periods are UTC calendar months");
        out.put("totals", outcomeBlock(inEvals));
        out.put("schemes", schemes);
        out.put("shadow", shadowBlock(inShadows));
        out.put("qa", qaBlock(inQa));
        out.put("overrides", notStated("no override record exists on this build: the override of an automated decision"
                + " (BDB H.4) is built in another lane and is not integrated here, so an override rate has no rows to count"));
        out.put("appeals", notStated("no appeal record exists on this build: the appeal of an automated decline (BDB H.4)"
                + " is built in another lane and is not integrated here, so an appeal rate has no rows to count"));
        out.put("earlyDelinquency", earlyDelinquency(inEvals, decided, start, end));
        out.put("drift", assessDrift(Instant.now(), sc));
        out.put("alerts", recentAlerts(sc));
        return out;
    }

    /** Volume and the approve / decline / refer rates of a set of evaluations, each with numerator + denominator. */
    static Map<String, Object> outcomeBlock(List<AutoDecision> rows) {
        int n = rows.size();
        int declines = 0, approves = 0, refers = 0;
        for (AutoDecision a : rows) {
            switch (String.valueOf(a.getOutcome())) {
                case "AUTO_DECLINE" -> declines++;
                case "AUTO_APPROVE" -> approves++;
                default -> refers++;
            }
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("volume", n);
        m.put("autoDeclines", declines);
        m.put("autoApproves", approves);
        m.put("refers", refers);
        m.put("declineRate", rate(declines, n, "AUTO_DECLINE evaluations / evaluations"));
        m.put("approveRate", rate(approves, n, "AUTO_APPROVE evaluations / evaluations (automated approvals are not"
                + " enabled: APPROVE_AND_DECLINE is refused)"));
        m.put("referRate", rate(refers, n, "REFER evaluations / evaluations"));
        return m;
    }

    static Map<String, Object> qaBlock(List<AutoDecisionQaReview> rows) {
        int considered = rows.size();
        int sampled = 0, open = 0, confirmed = 0, flagged = 0;
        for (AutoDecisionQaReview r : rows) {
            if (r.isSampled()) sampled++;
            switch (String.valueOf(r.getStatus())) {
                case "OPEN" -> open++;
                case "CONFIRMED" -> confirmed++;
                case "FLAGGED" -> flagged++;
                default -> { }
            }
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("considered", considered);
        m.put("sampled", sampled);
        m.put("open", open);
        m.put("confirmed", confirmed);
        m.put("flagged", flagged);
        m.put("sampledShare", rate(sampled, considered, "sampled automated decisions / automated decisions considered"));
        m.put("flagRate", rate(flagged, confirmed + flagged, "FLAGGED reviews / completed reviews (CONFIRMED + FLAGGED)"));
        return m;
    }

    static Map<String, Object> shadowBlock(List<AutoDecisionShadow> rows) {
        int n = rows.size();
        Map<String, Integer> by = new TreeMap<>();
        for (AutoDecisionShadow s : rows) by.merge(String.valueOf(s.getWouldBeOutcome()), 1, Integer::sum);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("volume", n);
        m.put("wouldBe", by);
        m.put("wouldDeclineRate", rate(by.getOrDefault("AUTO_DECLINE", 0), n, "would-be AUTO_DECLINE / SHADOW records"));
        m.put("wouldApproveRate", rate(by.getOrDefault("AUTO_APPROVE", 0), n, "would-be AUTO_APPROVE / SHADOW records"));
        m.put("basis", "SHADOW records: what the policy would have decided beside the human route; it decided nothing");
        return m;
    }

    /**
     * Early delinquency (DPD &gt; 30 within 6 months of the decision), automated vs human, from portfolio-service's
     * exposures. Automated: the automated approvals in the period (none exist: APPROVE_AND_DECLINE is refused), so it is
     * NOT_STATED. Human: the person-decided approvals of the deals the automated lane evaluated and referred to people
     * in the period — an exposure counts only when its DPD reading was taken within 6 months of the decision (a later
     * reading cannot say what the DPD was inside the window); a deal with no exposure is not booked and not counted.
     */
    Map<String, Object> earlyDelinquency(List<AutoDecision> inEvals, List<CreditDecision> decided, Instant start, Instant end) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("definition", "days past due > " + DELINQUENCY_DPD + " within " + DELINQUENCY_MONTHS + " months of the decision");
        List<CreditDecision> autoApprovals = new ArrayList<>();
        for (CreditDecision d : decided) {
            if (AutoDecisionService.MODE_AUTOMATED.equals(d.getDecisionMode()) && approve(d.getOutcome())
                    && within(d.getDecidedAt(), start, end)) autoApprovals.add(d);
        }
        Set<String> referred = new HashSet<>();
        for (AutoDecision a : inEvals) if ("REFER".equals(a.getOutcome())) referred.add(a.getApplicationReference());
        List<CreditDecision> humanApprovals = new ArrayList<>();
        for (CreditDecision d : decided) {
            if (AutoDecisionService.MODE_AUTOMATED.equals(d.getDecisionMode()) || !approve(d.getOutcome())) continue;
            if (!referred.contains(d.getApplicationReference())) continue;
            humanApprovals.add(d);
        }
        if (autoApprovals.isEmpty() && humanApprovals.isEmpty()) {
            out.put("automated", notStated("no automated approval in the period: automated approvals are not enabled"
                    + " (APPROVE_AND_DECLINE is refused), so there is no denominator"));
            out.put("human", notStated("no person-decided approval of a deal the automated lane referred in the period"));
            return out;
        }
        Map<String, Map<String, Object>> exposures;
        try {
            exposures = exposures();
        } catch (RuntimeException e) {
            String why = UpstreamErrors.reason("portfolio-service", e) + " — the exposures cannot be read";
            out.put("automated", notStated(why));
            out.put("human", notStated(why));
            return out;
        }
        out.put("automated", autoApprovals.isEmpty()
                ? notStated("no automated approval in the period: automated approvals are not enabled"
                + " (APPROVE_AND_DECLINE is refused), so there is no denominator")
                : delinquency(autoApprovals, exposures, "automated approvals"));
        out.put("human", humanApprovals.isEmpty()
                ? notStated("no person-decided approval of a deal the automated lane referred in the period")
                : delinquency(humanApprovals, exposures, "person-decided approvals of deals the automated lane referred"));
        return out;
    }

    private static Map<String, Object> delinquency(List<CreditDecision> approvals, Map<String, Map<String, Object>> exposures,
                                                   String cohort) {
        int notBooked = 0, unobservable = 0, observed = 0, delinquent = 0;
        for (CreditDecision d : approvals) {
            Map<String, Object> x = exposures.get(d.getApplicationReference());
            if (x == null) {
                notBooked++;
                continue;
            }
            Instant reading = instant(x.get("updatedAt"));
            if (reading == null) reading = instant(x.get("createdAt"));
            Instant windowEnd = d.getDecidedAt() == null ? null
                    : d.getDecidedAt().atZone(ZoneOffset.UTC).plusMonths(DELINQUENCY_MONTHS).toInstant();
            if (reading == null || windowEnd == null || reading.isAfter(windowEnd)) {
                unobservable++;
                continue;
            }
            observed++;
            if (x.get("daysPastDue") instanceof Number n && n.intValue() > DELINQUENCY_DPD) delinquent++;
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("cohort", cohort);
        m.put("approvals", approvals.size());
        m.put("notBooked", notBooked);
        m.put("readingAfterWindow", unobservable);
        m.put("observed", observed);
        m.put("delinquent", delinquent);
        m.put("rate", rate(delinquent, observed, "exposures with DPD > " + DELINQUENCY_DPD + " read within "
                + DELINQUENCY_MONTHS + " months of the decision / booked exposures read within that window"
                + " (portfolio-service exposures: daysPastDue at its last update)"));
        return m;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Map<String, Object>> exposures() {
        List<Map<String, Object>> rows = portfolio.get().uri("/api/portfolio/exposures").retrieve().body(List.class);
        if (rows == null) throw new IllegalStateException("portfolio-service answered no exposure list");
        Map<String, Map<String, Object>> out = new HashMap<>();
        for (Map<String, Object> r : rows) {
            Object ref = r.get("applicationReference");
            if (ref != null) out.put(String.valueOf(ref), r);
        }
        return out;
    }

    // ================================================================ drift

    /** The drift status of every pack + scheme the policy has evaluated (optionally one scheme), at {@code asOf}. */
    public List<Map<String, Object>> assessDrift(Instant asOf, String schemeFilter) {
        List<AutoDecision> evals = tx.execute(s -> evaluations.findAllByOrderByIdAsc());
        List<AutoDecisionQaReview> qa = tx.execute(s -> reviews.findAllByOrderByIdAsc());
        Map<String, Integer> latestVersion = new TreeMap<>();
        for (AutoDecision a : evals) {
            if (a.getSchemeCode() == null) continue;
            if (schemeFilter != null && !schemeFilter.equals(a.getSchemeCode())) continue;
            latestVersion.merge(a.getPackCode() + "|" + a.getSchemeCode(), a.getPackVersion(), Math::max);
        }
        List<Map<String, Object>> out = new ArrayList<>();
        Map<String, Map<String, Object>> packCache = new HashMap<>();
        for (Map.Entry<String, Integer> e : latestVersion.entrySet()) {
            String[] k = e.getKey().split("\\|", 2);
            out.add(assessOne(k[0], e.getValue(), k[1], asOf, evals, qa, packCache));
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> assessOne(String packCode, int version, String scheme, Instant asOf,
                                          List<AutoDecision> evals, List<AutoDecisionQaReview> qa,
                                          Map<String, Map<String, Object>> packCache) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("packCode", packCode);
        row.put("packVersion", version);
        row.put("scheme", scheme);
        Map<String, Object> pack;
        try {
            pack = packCache.computeIfAbsent(packCode + "@" + version, x -> lookup(packCode, version));
        } catch (RuntimeException e) {
            row.put("status", "NOT_STATED");
            row.put("reason", UpstreamErrors.reason("config-service", e) + " — the thresholds of " + packCode + " v"
                    + version + " cannot be read");
            row.put("metrics", List.of());
            return row;
        }
        Map<String, Object> payload = pack.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
        Map<String, Object> th = new LinkedHashMap<>();
        if (payload.get("driftThresholds") instanceof Map<?, ?> m) m.forEach((a, b) -> th.put(String.valueOf(a), b));
        if (payload.get("schemes") instanceof List<?> list) {
            for (Object o : list) {
                if (o instanceof Map<?, ?> s && scheme.equals(String.valueOf(s.get("code")))
                        && s.get("driftThresholds") instanceof Map<?, ?> m) {
                    m.forEach((a, b) -> th.put(String.valueOf(a), b));
                }
            }
        }
        row.put("thresholds", th);
        row.put("thresholdSource", packCode + " v" + version + " driftThresholds (the scheme's own over the pack's)");
        if (th.isEmpty() || !(th.get("windowDays") instanceof Number wd)) {
            row.put("status", "NOT_ASSESSED");
            row.put("reason", "the pack states no driftThresholds with a windowDays for this scheme");
            row.put("metrics", List.of());
            return row;
        }
        int windowDays = wd.intValue();
        Instant windowStart = asOf.minus(Duration.ofDays(windowDays));
        row.put("windowStart", windowStart.toString());
        row.put("windowEnd", asOf.toString());
        row.put("windowDays", windowDays);
        // No minimum in code: a ceiling whose pack states no minimum is NOT_ASSESSED (one deal never raises an alert).
        Integer minVolume = th.get("minVolume") instanceof Number mv ? mv.intValue() : null;
        Integer minQa = th.get("minQaReviews") instanceof Number mq ? mq.intValue() : null;
        List<AutoDecision> win = new ArrayList<>();
        for (AutoDecision a : evals) {
            // Only the evaluations of THIS pack version are judged against its thresholds (a new version starts afresh).
            if (!packCode.equals(a.getPackCode()) || !scheme.equals(a.getSchemeCode())
                    || a.getPackVersion() == null || a.getPackVersion() != version) continue;
            if (a.getCreatedAt() == null || a.getCreatedAt().isBefore(windowStart) || a.getCreatedAt().isAfter(asOf)) continue;
            win.add(a);
        }
        int n = win.size();
        int declines = (int) win.stream().filter(a -> "AUTO_DECLINE".equals(a.getOutcome())).count();
        int refers = (int) win.stream().filter(a -> "REFER".equals(a.getOutcome())).count();
        List<Map<String, Object>> metrics = new ArrayList<>();
        if (th.get("expectedDeclineRate") instanceof Number exp && th.get("maxDeclineRateDeviation") instanceof Number dev) {
            Map<String, Object> m = metric("declineRate", declines, n, minVolume, "evaluations");
            if ("ASSESSED".equals(m.get("status"))) {
                double observed = (double) declines / n;
                double deviation = Math.abs(observed - exp.doubleValue());
                m.put("expected", exp.doubleValue());
                m.put("deviation", deviation);
                m.put("threshold", dev.doubleValue());
                m.put("status", deviation > dev.doubleValue() + 1e-12 ? "BREACHED" : "WITHIN");
                m.put("thresholdText", String.format(Locale.ROOT, "%.2f%% ± %.2f%%", exp.doubleValue() * 100, dev.doubleValue() * 100));
            }
            metrics.add(m);
        }
        if (th.get("maxReferRate") instanceof Number max) {
            Map<String, Object> m = metric("referRate", refers, n, minVolume, "evaluations");
            ceiling(m, max.doubleValue());
            metrics.add(m);
        }
        if (th.get("maxQaFlagRate") instanceof Number max) {
            int flagged = 0, done = 0;
            for (AutoDecisionQaReview r : qa) {
                if (!packCode.equals(r.getPackCode()) || !scheme.equals(r.getSchemeCode())
                        || r.getPackVersion() == null || r.getPackVersion() != version) continue;
                if (r.getDecidedAt() == null || r.getDecidedAt().isBefore(windowStart) || r.getDecidedAt().isAfter(asOf)) continue;
                if ("FLAGGED".equals(r.getStatus())) { flagged++; done++; }
                else if ("CONFIRMED".equals(r.getStatus())) done++;
            }
            Map<String, Object> m = metric("qaFlagRate", flagged, done, minQa, "completed QA reviews");
            ceiling(m, max.doubleValue());
            metrics.add(m);
        }
        row.put("metrics", metrics);
        row.put("volume", n);
        row.put("status", metrics.isEmpty() ? "NOT_ASSESSED"
                : metrics.stream().anyMatch(m -> "BREACHED".equals(m.get("status"))) ? "BREACHED"
                : metrics.stream().allMatch(m -> "WITHIN".equals(m.get("status"))) ? "WITHIN" : "PARTIAL");
        return row;
    }

    private static Map<String, Object> metric(String name, int num, int den, Integer min, String unit) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("metric", name);
        m.put("numerator", num);
        m.put("denominator", den);
        m.put("minimum", min);
        if (min == null) {
            m.put("status", "NOT_ASSESSED");
            m.put("reason", "the pack states no minimum (" + ("completed QA reviews".equals(unit) ? "minQaReviews" : "minVolume")
                    + ") for this metric, so it is not assessed");
            m.put("value", den == 0 ? null : (double) num / den);
        } else if (den == 0 || den < min) {
            m.put("status", "INSUFFICIENT_VOLUME");
            m.put("reason", den + " " + unit + " in the window, below the pack's minimum of " + min);
            m.put("value", null);
        } else {
            m.put("status", "ASSESSED");
            m.put("value", (double) num / den);
        }
        return m;
    }

    private static void ceiling(Map<String, Object> m, double max) {
        if (!"ASSESSED".equals(m.get("status"))) return;
        double v = ((Number) m.get("value")).doubleValue();
        m.put("threshold", max);
        m.put("status", v > max + 1e-12 ? "BREACHED" : "WITHIN");
        m.put("thresholdText", String.format(Locale.ROOT, "at most %.2f%%", max * 100));
    }

    /** The sweep's act: one alert per breached metric per window end (idempotent), with a notice and an audit event. */
    public Map<String, Object> raiseAlerts(Instant asOf, String actor) {
        List<Map<String, Object>> assessed = assessDrift(asOf, null);
        int raised = 0, already = 0;
        List<String> keys = new ArrayList<>();
        String windowEndDay = asOf.atZone(ZoneOffset.UTC).toLocalDate().toString();
        for (Map<String, Object> row : assessed) {
            if (!(row.get("metrics") instanceof List<?> metrics)) continue;
            for (Object o : metrics) {
                if (!(o instanceof Map<?, ?> m) || !"BREACHED".equals(m.get("status"))) continue;
                String key = "drift:" + row.get("packCode") + "@" + row.get("packVersion") + ":" + row.get("scheme") + ":" + m.get("metric") + ":" + windowEndDay;
                Boolean created = tx.execute(s -> {
                    if (keyedLock != null) keyedLock.lock("auto-decision-drift", key);
                    if (alerts.findByDedupeKey(key).isPresent()) return false;
                    AutoDecisionDriftAlert a = new AutoDecisionDriftAlert();
                    a.setDedupeKey(key);
                    a.setPackCode(String.valueOf(row.get("packCode")));
                    a.setPackVersion(((Number) row.get("packVersion")).intValue());
                    a.setSchemeCode(String.valueOf(row.get("scheme")));
                    a.setMetric(String.valueOf(m.get("metric")));
                    a.setObserved(m.get("value") instanceof Number v ? v.doubleValue() : null);
                    a.setThreshold(m.get("threshold") instanceof Number t ? t.doubleValue() : null);
                    a.setWindowStart(String.valueOf(row.get("windowStart")));
                    a.setWindowEnd(String.valueOf(row.get("windowEnd")));
                    Map<String, Object> detail = new LinkedHashMap<>();
                    m.forEach((x, y) -> detail.put(String.valueOf(x), y));
                    detail.put("thresholdSource", row.get("thresholdSource"));
                    a.setDetail(detail);
                    a.setRaisedBy(actor);
                    AutoDecisionDriftAlert saved = alerts.save(a);
                    Map<String, Object> ad = new LinkedHashMap<>(detail);
                    ad.put("alertId", saved.getId());
                    ad.put("dedupeKey", key);
                    ad.put("movesNothing", true);
                    audit.system(PRINCIPAL, "AUTO_DECISION_DRIFT_ALERT", "AutoDecisionPolicy", a.getPackCode(),
                            "%s scheme %s: %s %s outside its threshold (%s) over %s day(s)".formatted(a.getPackCode(),
                                    a.getSchemeCode(), a.getMetric(), pct(a.getObserved()), m.get("thresholdText"),
                                    row.get("windowDays")), ad);
                    LifecycleNoticeService ns = notices.getIfAvailable();
                    if (ns != null) {
                        Map<String, Object> v = new LinkedHashMap<>();
                        v.put("packCode", a.getPackCode());
                        v.put("packVersion", String.valueOf(a.getPackVersion()));
                        v.put("schemeCode", a.getSchemeCode());
                        v.put("metric", a.getMetric());
                        v.put("observedText", pct(a.getObserved()));
                        v.put("thresholdText", String.valueOf(m.get("thresholdText")));
                        v.put("windowDays", String.valueOf(row.get("windowDays")));
                        v.put("windowEnd", windowEndDay);
                        v.put("basisText", m.get("numerator") + " of " + m.get("denominator"));
                        ns.record(new LifecycleNoticeService.Notice("AUTO_DECISION_DRIFT", "AutoDecisionPolicy",
                                a.getPackCode(), key, null, null, List.of(), v, PRINCIPAL));
                    }
                    return true;
                });
                if (Boolean.TRUE.equals(created)) {
                    raised++;
                    keys.add(key);
                } else {
                    already++;
                }
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("assessed", assessed.size());
        out.put("alertsRaised", raised);
        out.put("alreadyRaised", already);
        out.put("alertKeys", keys);
        return out;
    }

    public List<AutoDecisionDriftAlert> recentAlerts(String scheme) {
        List<AutoDecisionDriftAlert> all = tx.execute(s -> alerts.findAllByOrderByIdDesc());
        List<AutoDecisionDriftAlert> out = new ArrayList<>();
        for (AutoDecisionDriftAlert a : all == null ? List.<AutoDecisionDriftAlert>of() : all) {
            if (scheme != null && !scheme.equals(a.getSchemeCode())) continue;
            out.add(a);
            if (out.size() >= 200) break;
        }
        return out;
    }

    // ================================================================ helpers

    @SuppressWarnings("unchecked")
    private Map<String, Object> lookup(String code, int version) {
        Map<String, Object> p = config.get().uri(u -> u.path("/api/rulepacks/lookup").queryParam("code", code)
                .queryParam("version", version).build()).retrieve().body(Map.class);
        if (p == null) throw new IllegalStateException("config-service answered no pack");
        return p;
    }

    static Map<String, Object> rate(int num, int den, String basis) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("numerator", num);
        m.put("denominator", den);
        m.put("basis", basis);
        if (den == 0) {
            m.put("status", "NOT_STATED");
            m.put("value", null);
            m.put("reason", "no denominator: nothing to divide by in the period");
        } else {
            m.put("status", "STATED");
            m.put("value", (double) num / den);
        }
        return m;
    }

    static Map<String, Object> notStated(String reason) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("status", "NOT_STATED");
        m.put("reason", reason);
        return m;
    }

    private static boolean approve(String outcome) {
        String o = outcome == null ? "" : outcome.toUpperCase(Locale.ROOT);
        return o.equals("APPROVE") || o.equals("CONDITIONAL_APPROVE");
    }

    private static boolean within(Instant t, Instant start, Instant end) {
        if (t == null) return start == null && end == null;
        return (start == null || !t.isBefore(start)) && (end == null || t.isBefore(end));
    }

    private static String month(Instant t) {
        return t == null ? "Not stated" : t.atZone(ZoneOffset.UTC).toLocalDate().toString().substring(0, 7);
    }

    private static Instant day(String s, String name, boolean endOfDay) {
        if (s == null || s.isBlank()) return null;
        try {
            LocalDate d = LocalDate.parse(s.trim());
            return (endOfDay ? d.plusDays(1) : d).atStartOfDay(ZoneOffset.UTC).toInstant();
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest(name + " must be an ISO date (YYYY-MM-DD), not '" + s + "'");
        }
    }

    private static Instant instant(Object o) {
        if (o == null) return null;
        try {
            return Instant.parse(String.valueOf(o));
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static String pct(Double v) {
        return v == null ? "Not stated" : String.format(Locale.ROOT, "%.2f%%", v * 100);
    }
}
