package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.formula.FormulaEvaluator;
import com.helix.common.web.ApiException;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.ProjectionTemplateClient;
import com.helix.risk.client.ProjectionTemplateClient.Template;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.ProjectionDtos.DriverView;
import com.helix.risk.dto.ProjectionDtos.LineStat;
import com.helix.risk.dto.ProjectionDtos.MonteCarloDriver;
import com.helix.risk.dto.ProjectionDtos.MonteCarloView;
import com.helix.risk.dto.ProjectionDtos.ProjectionVersionChain;
import com.helix.risk.dto.ProjectionDtos.ProjectionVersionView;
import com.helix.risk.dto.ProjectionDtos.ProjectionView;
import com.helix.risk.dto.ProjectionDtos.ProjectionYear;
import com.helix.risk.dto.ProjectionDtos.SensitivityView;
import com.helix.risk.entity.Projection;
import com.helix.risk.entity.ProjectionVersion;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.ProjectionRepository;
import com.helix.risk.repo.ProjectionVersionRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Multi-year financial projection engine. Seeds from the deal's base-year actuals
 * (the spread's latest period), applies the analyst's driver assumptions to the
 * resolved PROJECTION_TEMPLATE, and computes a deterministic year-by-year proforma
 * (revenue, EBITDA, debt, debt-service, projected DSCR, …). Includes single-driver
 * sensitivity. Advisory throughout — projections never move the authoritative
 * rating/capital/pricing (asserted by the e2e).
 */
@Service
public class ProjectionService {

    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(ProjectionService.class);

    private final ProjectionRepository repo;
    private final ProjectionVersionRepository versions;
    private final ProjectionTemplateClient templates;
    private final OriginationClient origination;
    private final RatingRepository ratings;
    private final AuditService audit;
    private final com.helix.common.governance.AiGovernanceClient governance;

    public ProjectionService(ProjectionRepository repo, ProjectionVersionRepository versions,
                             ProjectionTemplateClient templates,
                             OriginationClient origination, RatingRepository ratings, AuditService audit,
                             com.helix.common.governance.AiGovernanceClient governance) {
        this.repo = repo;
        this.versions = versions;
        this.templates = templates;
        this.origination = origination;
        this.ratings = ratings;
        this.audit = audit;
        this.governance = governance;
    }

    /** The three calibration inputs the driver distributions are drawn from (Stage-2/3 projection norms). */
    private static final List<String> MC_SOURCES = List.of("INDUSTRY_FEED", "PEER_STATS", "HISTORICAL_TREND");

    // ============================================================ view / compute

    @Transactional
    public ProjectionView view(String reference) {
        CreditInputsDto in = origination.creditInputs(reference);
        if (in == null) throw ApiException.notFound("No credit inputs for " + reference);
        Template t = templates.resolve(in.jurisdiction(), in.sector(), in.segment());
        Projection proj = repo.findByApplicationReference(reference).orElseGet(() -> {
            Projection p = new Projection();
            p.setApplicationReference(reference);
            p.setTemplateKey(t.templateKey());
            p.setTemplateVersion(t.version());
            p.setHorizonYears(t.horizonYears());
            p.setDrivers(new LinkedHashMap<>());   // empty -> all template defaults
            p.setStatus("DRAFT");
            return repo.save(p);
        });
        return build(reference, proj, t, in);
    }

    /**
     * Applies the analyst's driver overrides.
     *
     * <h4>Two governance properties this method is responsible for</h4>
     * <ol>
     *   <li><b>A no-op edit is a no-op.</b> This used to set {@code status = "DRAFT"}
     *       UNCONDITIONALLY — including for {@code {"drivers":{}}}, which changes nothing, and for
     *       a POST naming only keys the template does not declare, which is filtered out below. So
     *       an empty POST reset a CONFIRMED projection to DRAFT, wrote a
     *       {@code PROJECTION_DRIVERS_SET} event claiming an update that did not happen, and —
     *       worst — CLEARED the supersede lock. A lock with a no-op key is not a lock.</li>
     *   <li><b>A real edit cannot clear the lock either.</b> Changing a driver on a CONFIRMED
     *       projection is refused (409). This endpoint has neither a reason requirement nor
     *       segregation of duties, and it must not be a side door around an act — superseding a
     *       confirmed projection — that demands both. The lock is read from
     *       {@link #confirmedLock(String, Projection)}, which consults the DURABLE version chain
     *       as well as the working-set status, so the two cannot disagree.</li>
     * </ol>
     */
    @Transactional
    public ProjectionView setDrivers(String reference, Map<String, Double> overrides) {
        CreditInputsDto in = origination.creditInputs(reference);
        Template t = templates.resolve(in.jurisdiction(), in.sector(), in.segment());
        Projection proj = repo.findByApplicationReference(reference).orElseGet(() -> {
            Projection p = new Projection();
            p.setApplicationReference(reference);
            p.setTemplateKey(t.templateKey());
            p.setTemplateVersion(t.version());
            p.setHorizonYears(t.horizonYears());
            return repo.save(p);
        });
        Map<String, Object> existing = proj.getDrivers() == null ? new LinkedHashMap<>()
                : new LinkedHashMap<>(proj.getDrivers());
        Map<String, Object> drivers = new LinkedHashMap<>(existing);
        if (overrides != null) {
            // Only accept driver keys the template declares.
            for (var d : t.drivers()) {
                if (overrides.containsKey(d.key())) drivers.put(d.key(), overrides.get(d.key()));
            }
        }
        if (sameDrivers(existing, drivers)) {
            // Nothing changed: no status transition, no save, no audit event. Returning the view is
            // still correct and keeps the endpoint's 200 contract for an unknown-key POST.
            return build(reference, proj, t, in);
        }
        ProjectionVersion lock = confirmedLock(reference, proj);
        if (lock != null) {
            throw ApiException.conflict(("Projection for %s is CONFIRMED%s — drivers cannot be changed "
                    + "under a confirmed projection. Supersede it first (POST /api/risk/%s/projection/versions "
                    + "with a written reason, by a human other than the one who confirmed it).")
                    .formatted(reference,
                            lock.getVersionNo() > 0 ? " at version " + lock.getVersionNo() : "",
                            reference));
        }
        proj.setDrivers(drivers);
        proj.setStatus("DRAFT");
        repo.save(proj);
        audit.engine("PROJECTION_DRIVERS_SET", "Application", reference,
                "Projection drivers updated for " + reference + " (advisory)",
                Map.of("drivers", drivers));
        return build(reference, proj, t, in);
    }

    /**
     * Whether two driver maps say the same thing. Compared NUMERICALLY, with the same coercion
     * {@link #effectiveDrivers} applies, because the stored side has been through JSON (a value
     * written as {@code 0.2} comes back as a {@code Double}, one written as {@code "0.2"} as a
     * {@code String}) and an identity comparison would then report a re-POST of an unchanged value
     * as a change — re-opening exactly the lock this check exists to protect.
     */
    private static boolean sameDrivers(Map<String, Object> a, Map<String, Object> b) {
        if (!a.keySet().equals(b.keySet())) return false;
        for (var e : a.entrySet()) {
            Double x = numeric(e.getValue());
            Double y = numeric(b.get(e.getKey()));
            if (x == null || y == null) {
                if (!java.util.Objects.equals(x, y)) return false;
                // Both unparseable: fall back to the raw values, so a changed non-numeric value
                // still counts as a change rather than silently comparing null to null.
                if (!java.util.Objects.equals(String.valueOf(e.getValue()), String.valueOf(b.get(e.getKey())))) {
                    return false;
                }
            } else if (x.doubleValue() != y.doubleValue()) {
                return false;
            }
        }
        return true;
    }

    private static Double numeric(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        if (v == null) return null;
        try {
            return Double.valueOf(String.valueOf(v));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    @Transactional
    public SensitivityView sensitivity(String reference, String driverKey, double delta) {
        CreditInputsDto in = origination.creditInputs(reference);
        Template t = templates.resolve(in.jurisdiction(), in.sector(), in.segment());
        if (t.drivers().stream().noneMatch(d -> d.key().equals(driverKey))) {
            throw ApiException.badRequest("Unknown driver '" + driverKey + "'");
        }
        Projection proj = repo.findByApplicationReference(reference)
                .orElseThrow(() -> ApiException.notFound("No projection for " + reference + " — open it first"));
        Map<String, Double> baseDrivers = effectiveDrivers(t, proj);
        Map<String, Double> flexed = new LinkedHashMap<>(baseDrivers);
        flexed.put(driverKey, baseDrivers.getOrDefault(driverKey, 0.0) + delta);

        Map<String, Double> base = baseActuals(t, in);
        List<ProjectionYear> baseGrid = compute(t, baseDrivers, base);
        List<ProjectionYear> flexedGrid = compute(t, flexed, base);
        double baseDscr = finalDscr(baseGrid);
        double flexedDscr = finalDscr(flexedGrid);
        return new SensitivityView(driverKey, delta,
                baseDrivers.getOrDefault(driverKey, 0.0), flexed.get(driverKey),
                baseGrid, flexedGrid, baseDscr, flexedDscr);
    }

    @Transactional
    public ProjectionView confirm(String reference, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to confirm a projection");
        }
        Projection proj = repo.findByApplicationReference(reference)
                .orElseThrow(() -> ApiException.notFound("No projection for " + reference));
        ProjectionVersion lock = confirmedLock(reference, proj);
        if (lock != null) {
            // Re-confirming an already-confirmed projection would overwrite who signed what. The
            // only route onward is the governed one. versionNo 0 is the synthetic row standing for
            // a projection confirmed before the chain existed; captureVersion materialises it as a
            // real version before superseding it, so the governed route works for it too.
            throw ApiException.conflict(("Projection %s is already CONFIRMED%s by %s — supersede it "
                    + "(POST /api/risk/%s/projection/versions with a written reason, by a different "
                    + "named human) before confirming another")
                    .formatted(reference,
                            lock.getVersionNo() > 0 ? " at version " + lock.getVersionNo() : "",
                            lock.getConfirmedBy(), reference));
        }
        CreditInputsDto in = origination.creditInputs(reference);
        Template t = templates.resolve(in.jurisdiction(), in.sector(), in.segment());
        proj.setStatus("CONFIRMED");
        proj.setConfirmedBy(actor);
        proj.setConfirmedAt(Instant.now());
        repo.save(proj);

        // Materialise (or confirm the already-open draft of) the durable version snapshot. This is
        // what later makes the supersede lock un-clearable by a driver edit: the lock is a row, not
        // a mutable status field on the working set.
        ProjectionVersion v = currentVersion(reference);
        if (v == null) {
            v = openVersion(reference, proj, t, in, actor);
        }
        Map<String, Double> drivers = effectiveDrivers(t, proj);
        v.setDrivers(new LinkedHashMap<>(drivers));
        v.setSnapshot(snapshotOf(baseActuals(t, in), compute(t, drivers, baseActuals(t, in))));
        v.setStatus(ProjectionVersion.CONFIRMED);
        v.setConfirmedBy(actor);
        v.setConfirmedAt(Instant.now());
        versions.save(v);

        audit.human(actor, "PROJECTION_CONFIRMED", "Projection", String.valueOf(proj.getId()),
                "Confirmed %d-year projection %s for %s at version %d (advisory; authoritative figures unchanged)"
                        .formatted(t.horizonYears(), t.templateKey(), reference, v.getVersionNo()),
                Map.of("templateKey", t.templateKey(), "horizonYears", t.horizonYears(),
                        "versionNo", v.getVersionNo(), "basis", v.getBasis()));
        return build(reference, proj, t, in);
    }

    // ============================================================ version control

    /** The whole append-only chain for a deal, oldest first, with the current version named. */
    @Transactional(readOnly = true)
    public ProjectionVersionChain versionChain(String reference) {
        List<ProjectionVersion> rows = versions.findByApplicationReferenceOrderByVersionNoAsc(reference);
        List<ProjectionVersionView> out = new ArrayList<>();
        for (ProjectionVersion v : rows) out.add(toView(v));
        ProjectionVersion current = currentVersion(reference);
        return new ProjectionVersionChain(reference, rows.size(),
                current == null ? null : current.getVersionNo(),
                current == null ? null : current.getStatus(), out);
    }

    /**
     * Captures the deal's current projection as the NEXT version, superseding its predecessor BY
     * POINTER rather than overwriting it.
     *
     * <h4>The governed part</h4>
     * <p>Superseding a {@code DRAFT} predecessor is ordinary housekeeping — a draft is the
     * analyst's own working snapshot, so it is superseded silently and stamped SYSTEM. Superseding
     * a {@code CONFIRMED} predecessor is a governed act, because a named human put their name to
     * that grid:</p>
     * <ul>
     *   <li>a WRITTEN REASON is required — {@code 409} without one. Of everything about the change,
     *       "why" is the only part a later reader cannot reconstruct by diffing the two grids;</li>
     *   <li>the actor must be a DIFFERENT named human from the confirmer — {@code 403}
     *       {@code forbiddenAutonomy}, not a generic 400, because this is an autonomy boundary;</li>
     *   <li>the transition stamps {@code audit.human} against the named actor.</li>
     * </ul>
     *
     * <p>The working-set status returns to {@code DRAFT} here and nowhere else. That is the point:
     * this is the ONLY path that unlocks a confirmed projection, and it is the only one that asks
     * for a reason and a second human.</p>
     */
    @Transactional
    public ProjectionVersionChain captureVersion(String reference, String reason, String actor) {
        CreditInputsDto in = origination.creditInputs(reference);
        Template t = templates.resolve(in.jurisdiction(), in.sector(), in.segment());
        Projection proj = repo.findByApplicationReference(reference)
                .orElseThrow(() -> ApiException.notFound("No projection for " + reference + " — open it first"));
        ProjectionVersion current = currentVersion(reference);
        String trimmedReason = reason == null ? null : reason.trim();

        if (current == null && "CONFIRMED".equals(proj.getStatus())) {
            // A projection confirmed BEFORE the version chain existed (an upgraded deployment).
            // Materialise that confirmation as version 1 so the governed gate below has a real row
            // to act on. Without this step the gate would see "no chain", take the DRAFT branch, and
            // let a pre-chain confirmation be set aside with neither a reason nor a second human —
            // precisely the hole the chain exists to close, arriving by the upgrade path.
            current = openVersion(reference, proj, t, in, proj.getConfirmedBy());
            Map<String, Double> signed = effectiveDrivers(t, proj);
            Map<String, Double> signedBase = baseActuals(t, in);
            current.setDrivers(new LinkedHashMap<>(signed));
            current.setSnapshot(snapshotOf(signedBase, compute(t, signed, signedBase)));
            current.setStatus(ProjectionVersion.CONFIRMED);
            current.setConfirmedBy(proj.getConfirmedBy());
            current.setConfirmedAt(proj.getConfirmedAt());
            versions.save(current);
        }

        if (current != null && ProjectionVersion.CONFIRMED.equals(current.getStatus())) {
            if (actor == null || actor.isBlank()) {
                throw ApiException.forbiddenAutonomy(
                        "A named human actor is required to supersede a confirmed projection");
            }
            if (trimmedReason == null || trimmedReason.isEmpty()) {
                throw ApiException.conflict(("Projection version %d for %s is CONFIRMED — superseding it "
                        + "requires a written reason")
                        .formatted(current.getVersionNo(), reference));
            }
            // A confirmation with no recorded confirmer cannot be checked against — that is a
            // property of the record, not a licence, so the WRITTEN REASON above is still required
            // and only the maker-checker half is unenforceable for it.
            if (current.getConfirmedBy() != null
                    && current.getConfirmedBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy(("%s confirmed projection version %d and may not also "
                        + "supersede it — a second named human is required")
                        .formatted(actor, current.getVersionNo()));
            }
            current.setStatus(ProjectionVersion.SUPERSEDED);
            current.setSupersedeReason(trimmedReason);
            current.setSupersededBy(actor);
            current.setSupersededAt(Instant.now());
            // The working set reopens ONLY here. confirmedBy/confirmedAt are cleared with it: the
            // chain row keeps who confirmed what, so leaving a stale confirmer on a DRAFT working
            // set would be a second, weaker copy of that fact — and the one a screen would show.
            proj.setStatus("DRAFT");
            proj.setConfirmedBy(null);
            proj.setConfirmedAt(null);
            repo.save(proj);
        } else if (current != null) {
            current.setStatus(ProjectionVersion.SUPERSEDED);
            current.setSupersededAt(Instant.now());
            if (trimmedReason != null && !trimmedReason.isEmpty()) current.setSupersedeReason(trimmedReason);
        }

        ProjectionVersion next = openVersion(reference, proj, t, in, actor);
        Map<String, Double> drivers = effectiveDrivers(t, proj);
        Map<String, Double> base = baseActuals(t, in);
        next.setDrivers(new LinkedHashMap<>(drivers));
        next.setSnapshot(snapshotOf(base, compute(t, drivers, base)));
        versions.save(next);
        if (current != null) {
            current.setSupersededByVersionNo(next.getVersionNo());
            versions.save(current);
        }

        if (current != null && ProjectionVersion.SUPERSEDED.equals(current.getStatus())
                && current.getSupersededBy() != null) {
            audit.human(actor, "PROJECTION_VERSION_SUPERSEDED", "ProjectionVersion",
                    String.valueOf(current.getId()),
                    ("Superseded CONFIRMED projection version %d of %s with version %d — reason: %s "
                            + "(advisory; authoritative figures unchanged)")
                            .formatted(current.getVersionNo(), reference, next.getVersionNo(), trimmedReason),
                    Map.of("supersededVersionNo", current.getVersionNo(),
                            "newVersionNo", next.getVersionNo(),
                            "confirmedBy", String.valueOf(current.getConfirmedBy()),
                            "reason", trimmedReason));
        } else {
            // ATTRIBUTION: capturing a draft snapshot is a deterministic record-keeping step. No
            // model is called anywhere on this path and no human decision is being recorded, so the
            // trail says SYSTEM/engine. modelCall is stated explicitly rather than left to be
            // inferred from the absence of an AI stamp.
            audit.engine("PROJECTION_VERSION_CAPTURED", "ProjectionVersion", String.valueOf(next.getId()),
                    "Captured projection version %d of %s (advisory snapshot, no model call)"
                            .formatted(next.getVersionNo(), reference),
                    Map.of("newVersionNo", next.getVersionNo(), "modelCall", false,
                            "supersededVersionNo",
                            current == null ? -1 : current.getVersionNo()));
        }
        return versionChain(reference);
    }

    /**
     * The CONFIRMED lock, or {@code null} when the projection is open.
     *
     * <p>Reads BOTH signals and locks on either: the durable {@link ProjectionVersion} chain, which
     * nothing but {@link #captureVersion} can move, and the working-set status. Reading only the
     * working set is what let a no-op driver edit unlock a confirmed projection; reading only the
     * chain would miss a projection confirmed before the chain existed. A synthetic row with
     * {@code versionNo == 0} represents the second case, so callers can tell the two apart.</p>
     */
    private ProjectionVersion confirmedLock(String reference, Projection proj) {
        ProjectionVersion current = currentVersion(reference);
        if (current != null && ProjectionVersion.CONFIRMED.equals(current.getStatus())) return current;
        if ("CONFIRMED".equals(proj.getStatus())) {
            ProjectionVersion legacy = new ProjectionVersion();
            legacy.setApplicationReference(reference);
            legacy.setVersionNo(0);
            legacy.setStatus(ProjectionVersion.CONFIRMED);
            legacy.setConfirmedBy(proj.getConfirmedBy());
            legacy.setConfirmedAt(proj.getConfirmedAt());
            return legacy;
        }
        return null;
    }

    /** The current (not-yet-superseded) version of the chain, or null when there is no chain. */
    private ProjectionVersion currentVersion(String reference) {
        return versions.findFirstByApplicationReferenceAndStatusNotOrderByVersionNoDesc(
                reference, ProjectionVersion.SUPERSEDED).orElse(null);
    }

    /** Opens the next DRAFT version row (unsaved snapshot/drivers — the caller fills those). */
    private ProjectionVersion openVersion(String reference, Projection proj, Template t,
                                          CreditInputsDto in, String actor) {
        int next = versions.findFirstByApplicationReferenceOrderByVersionNoDesc(reference)
                .map(v -> v.getVersionNo() + 1).orElse(1);
        ProjectionVersion v = new ProjectionVersion();
        v.setApplicationReference(reference);
        v.setVersionNo(next);
        v.setTemplateKey(t.templateKey());
        v.setTemplateVersion(t.version());
        v.setHorizonYears(t.horizonYears());
        v.setBasis(ProjectionVersion.BASIS_SOLO);
        v.setStatus(ProjectionVersion.DRAFT);
        v.setCreatedBy(actor == null || actor.isBlank() ? null : actor);
        v.setDrivers(new LinkedHashMap<>(effectiveDrivers(t, proj)));
        v.setSnapshot(snapshotOf(baseActuals(t, in), List.of()));
        return versions.save(v);
    }

    private static Map<String, Object> snapshotOf(Map<String, Double> base, List<ProjectionYear> years) {
        List<Map<String, Object>> rows = new ArrayList<>();
        for (ProjectionYear y : years) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("year", y.year());
            row.put("values", y.values());
            rows.add(row);
        }
        Map<String, Object> snap = new LinkedHashMap<>();
        snap.put("baseYear", base);
        snap.put("years", rows);
        return snap;
    }

    @SuppressWarnings("unchecked")
    private static List<ProjectionYear> yearsFromSnapshot(Map<String, Object> snapshot) {
        List<ProjectionYear> out = new ArrayList<>();
        if (snapshot == null || !(snapshot.get("years") instanceof List<?> rows)) return out;
        for (Object o : rows) {
            if (!(o instanceof Map<?, ?> m)) continue;
            int year = m.get("year") instanceof Number n ? n.intValue() : out.size() + 1;
            Map<String, Double> values = new LinkedHashMap<>();
            if (m.get("values") instanceof Map<?, ?> vm) {
                for (var e : vm.entrySet()) {
                    if (e.getValue() instanceof Number n) values.put(String.valueOf(e.getKey()), n.doubleValue());
                }
            }
            out.add(new ProjectionYear(year, values));
        }
        return out;
    }

    private static ProjectionVersionView toView(ProjectionVersion v) {
        Map<String, Double> drivers = new LinkedHashMap<>();
        if (v.getDrivers() != null) {
            for (var e : v.getDrivers().entrySet()) {
                Double d = numeric(e.getValue());
                if (d != null) drivers.put(e.getKey(), d);
            }
        }
        return new ProjectionVersionView(v.getVersionNo(), v.getStatus(), v.getBasis(),
                v.getTemplateKey(), v.getTemplateVersion(), v.getHorizonYears(), v.isAdvisory(),
                drivers, yearsFromSnapshot(v.getSnapshot()),
                v.getSupersededByVersionNo(), v.getSupersedeReason(), v.getSupersededBy(),
                v.getSupersededAt(), v.getConfirmedBy(), v.getConfirmedAt(),
                v.getCreatedBy(), v.getCreatedAt());
    }

    // ============================================================ Monte-Carlo simulation

    /**
     * Monte-Carlo projection: run N stochastic iterations of the SAME deterministic per-line proforma
     * with each driver sampled from a Normal(mean, |mean|×volatility) distribution whose volatility is
     * calibrated (in the PROJECTION_TEMPLATE) from industry / peer / historical inputs. Reports the
     * final-year DSCR band (P10/P50/P90 + mean), the covenant-breach probability P(DSCR&lt;1), and the
     * final-year distribution of every line. The RNG is seeded deterministically from the deal
     * reference, so the same deal reproduces the same bands (auditable). ADVISORY — the authoritative
     * rating/capital/pricing are never read into or mutated by this path; only the confirmed spread's
     * base actuals + the template drive it. Governed by the MONTE_CARLO capability off-switch.
     */
    @Transactional
    public MonteCarloView simulate(String reference, Integer iterations, String actor) {
        CreditInputsDto in = origination.creditInputs(reference);
        if (in == null) throw ApiException.notFound("No credit inputs for " + reference);
        governance.enforce(com.helix.common.governance.AiCapability.MONTE_CARLO, in.jurisdiction());
        Template t = templates.resolve(in.jurisdiction(), in.sector(), in.segment());
        Projection proj = repo.findByApplicationReference(reference).orElse(null);
        Map<String, Double> meanDrivers = proj != null ? effectiveDrivers(t, proj)
                : ProjectionTemplateClient.defaults(t);
        Map<String, Double> base = baseActuals(t, in);

        int iters = iterations == null ? 2000 : Math.max(200, Math.min(iterations, 20000));
        long seed = 0x9E3779B97F4A7C15L ^ (long) reference.hashCode();   // deterministic per deal
        java.util.Random rng = new java.util.Random(seed);

        double[] dscr = new double[iters];
        Map<String, double[]> lineSamples = new LinkedHashMap<>();
        for (var l : t.lines()) lineSamples.put(l.key(), new double[iters]);

        for (int i = 0; i < iters; i++) {
            Map<String, Double> sampled = new LinkedHashMap<>();
            for (var d : t.drivers()) {
                double mean = meanDrivers.getOrDefault(d.key(), d.defaultValue());
                double sd = Math.abs(mean) * d.volatility();
                sampled.put(d.key(), mean + rng.nextGaussian() * sd);
            }
            List<ProjectionYear> grid = compute(t, sampled, base);
            Map<String, Double> last = grid.isEmpty() ? Map.of() : grid.get(grid.size() - 1).values();
            dscr[i] = last.getOrDefault("DSCR", 0.0);
            for (var l : t.lines()) lineSamples.get(l.key())[i] = last.getOrDefault(l.key(), 0.0);
        }

        int breaches = 0;
        for (double v : dscr) if (v < 1.0) breaches++;
        double breachProb = iters == 0 ? 0.0 : round4((double) breaches / iters);

        List<MonteCarloDriver> driverViews = new ArrayList<>();
        for (var d : t.drivers()) {
            driverViews.add(new MonteCarloDriver(d.key(), d.label(),
                    round4(meanDrivers.getOrDefault(d.key(), d.defaultValue())), d.volatility(), MC_SOURCES));
        }
        List<LineStat> lineStats = new ArrayList<>();
        for (var l : t.lines()) {
            double[] s = lineSamples.get(l.key());
            lineStats.add(new LineStat(l.key(), l.label(),
                    percentile(s, 0.10), percentile(s, 0.50), percentile(s, 0.90), mean(s)));
        }

        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        List<String> notes = List.of(
                "Per-line driver distributions Normal(mean, |mean|×volatility); volatility calibrated from "
                        + "industry feed / peer statistics / historical trend (PROJECTION_TEMPLATE).",
                "Deterministic RNG seeded from the deal reference — the same deal reproduces the same bands.",
                "Advisory only: the authoritative rating / capital / pricing are not read into or moved by this simulation.");
        // ATTRIBUTION: a seeded Monte-Carlo simulation is a DETERMINISTIC computation — the notes
        // above say so ("the same deal reproduces the same bands") and the suite asserts it. No
        // model is called anywhere in this method, so the trail records SYSTEM/engine, not AI.
        audit.engine("MONTE_CARLO_SIMULATED", "Application", reference,
                ("Ran %d Monte-Carlo iterations (%s v%d): final-year DSCR P50 %.2f, P(DSCR<1) %.1f%% "
                        + "— deterministic seeded simulation, no model call")
                        .formatted(iters, t.templateKey(), t.version(), percentile(dscr, 0.50), breachProb * 100),
                Map.of("engine", "monte-carlo-projection", "modelCall", false,
                        "iterations", iters, "seed", seed, "dscrP50", percentile(dscr, 0.50),
                        "breachProbability", breachProb, "templateKey", t.templateKey()));

        return new MonteCarloView(reference, t.templateKey(), t.version(), t.horizonYears(), iters, seed, true,
                driverViews, percentile(dscr, 0.10), percentile(dscr, 0.50), percentile(dscr, 0.90), mean(dscr),
                breachProb, lineStats, rating == null ? null : rating.getFinalGrade(), true, notes);
    }

    /** Nearest-rank percentile over a sample (q in [0,1]); returns 0 for an empty sample. */
    private static double percentile(double[] xs, double q) {
        if (xs.length == 0) return 0.0;
        double[] c = xs.clone();
        java.util.Arrays.sort(c);
        int idx = (int) Math.round(q * (c.length - 1));
        idx = Math.max(0, Math.min(c.length - 1, idx));
        return round4(c[idx]);
    }

    private static double mean(double[] xs) {
        if (xs.length == 0) return 0.0;
        double s = 0;
        for (double v : xs) s += v;
        return round4(s / xs.length);
    }

    private static double round4(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return 0.0;
        return Math.round(v * 10000.0) / 10000.0;
    }

    // ============================================================ internals

    private ProjectionView build(String reference, Projection proj, Template t, CreditInputsDto in) {
        Map<String, Double> drivers = effectiveDrivers(t, proj);
        Map<String, Double> base = baseActuals(t, in);
        List<ProjectionYear> years = compute(t, drivers, base);

        List<DriverView> driverViews = new ArrayList<>();
        for (var d : t.drivers()) {
            driverViews.add(new DriverView(d.key(), d.label(),
                    drivers.getOrDefault(d.key(), d.defaultValue()), d.defaultValue()));
        }
        List<String> lineKeys = new ArrayList<>();
        List<String> lineLabels = new ArrayList<>();
        for (var l : t.lines()) { lineKeys.add(l.key()); lineLabels.add(l.label()); }

        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        return new ProjectionView(reference, t.templateKey(), t.version(), t.horizonYears(),
                proj.getStatus(), true, driverViews, lineKeys, lineLabels, base, years,
                rating == null ? null : rating.getFinalGrade(), true, proj.getConfirmedBy());
    }

    /** The deal's live projection row, or {@code null} when no analyst has opened one yet. */
    Projection projectionOrNull(String reference) {
        return repo.findByApplicationReference(reference).orElse(null);
    }

    /**
     * The analyst's EFFECTIVE drivers for a deal — template defaults merged with their own
     * overrides — falling back to the bare template defaults when no projection has been opened.
     *
     * <p>Every derived view (scenarios, consolidation, the version snapshot) resolves its drivers
     * through this one method, so a scenario flexes what the analyst actually assumed rather than
     * what the template ships. Flexing the template default instead would quietly discard the
     * analyst's own case the moment they overrode anything.</p>
     */
    Map<String, Double> effectiveDriversFor(Template t, String reference) {
        Projection proj = projectionOrNull(reference);
        return proj == null ? ProjectionTemplateClient.defaults(t) : effectiveDrivers(t, proj);
    }

    Map<String, Double> effectiveDrivers(Template t, Projection proj) {
        Map<String, Double> m = ProjectionTemplateClient.defaults(t);
        if (proj.getDrivers() != null) {
            for (var e : proj.getDrivers().entrySet()) {
                if (e.getValue() instanceof Number n) m.put(e.getKey(), n.doubleValue());
                else if (e.getValue() != null) {
                    try { m.put(e.getKey(), Double.parseDouble(String.valueOf(e.getValue()))); }
                    catch (Exception coercionFailed) {
                        // Not reachable through the API — the endpoint binds Map<String, Double>, so
                        // Jackson rejects a non-numeric override with a 400 before it is stored — but
                        // a legacy row could hold one, and falling through SILENTLY would show the
                        // template default on the analyst's screen as if they had never overridden
                        // the driver. Dropping it is still the right answer (coercing a word to a
                        // number would be worse); dropping it without a word is not.
                        log.warn("Projection driver '{}' on {} holds a non-numeric value ({}) and was "
                                        + "ignored — the template default applies instead",
                                e.getKey(), proj.getApplicationReference(), e.getValue());
                    }
                }
            }
        }
        return m;
    }

    /** Base-year actuals keyed by LINE key (seedFrom resolves to the spread actual; default 0). */
    Map<String, Double> baseActuals(Template t, CreditInputsDto in) {
        Map<String, Double> latest = in.latestFinancials() == null ? Map.of() : in.latestFinancials();
        Map<String, Double> base = new LinkedHashMap<>();
        for (var l : t.lines()) {
            String src = l.seedFrom() == null ? l.key() : l.seedFrom();
            base.put(l.key(), latest.getOrDefault(src, 0.0));
        }
        return base;
    }

    /** The deterministic year-by-year compute. */
    List<ProjectionYear> compute(Template t, Map<String, Double> drivers, Map<String, Double> base) {
        List<ProjectionYear> years = new ArrayList<>();
        Map<String, Double> prev = new LinkedHashMap<>(base);   // year-1 prev == base
        for (int y = 1; y <= t.horizonYears(); y++) {
            Map<String, Double> vars = new LinkedHashMap<>(drivers);
            for (var e : base.entrySet()) vars.put("base_" + e.getKey(), e.getValue());
            for (var e : prev.entrySet()) vars.put("prev_" + e.getKey(), e.getValue());
            Map<String, Double> yv = new LinkedHashMap<>();
            for (var l : t.lines()) {
                double v = FormulaEvaluator.eval(l.formula(), vars);
                v = round2(v);
                vars.put(l.key(), v);   // available to later lines this year
                yv.put(l.key(), v);
            }
            years.add(new ProjectionYear(y, yv));
            prev = yv;
        }
        return years;
    }

    double finalDscr(List<ProjectionYear> grid) {
        if (grid.isEmpty()) return 0.0;
        Double d = grid.get(grid.size() - 1).values().get("DSCR");
        return d == null ? 0.0 : d;
    }

    static double round2(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return 0.0;
        return Math.round(v * 100.0) / 100.0;
    }
}
