package com.helix.risk.service;

import com.helix.common.policy.ProjectionValidationPolicy;
import com.helix.common.web.HumanText;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.OriginationClient.SpreadOfRecordDto;
import com.helix.risk.client.OriginationClient.SpreadOfRecordDto.PeriodDto;
import com.helix.risk.client.RiskMasterClient;
import com.helix.risk.dto.ProjectionDtos.ProjectionVersionChain;
import com.helix.risk.dto.ProjectionDtos.ProjectionVersionView;
import com.helix.risk.dto.ProjectionDtos.ProjectionYear;
import com.helix.risk.dto.ProjectionValidationDtos.ActualBasis;
import com.helix.risk.dto.ProjectionValidationDtos.Basis;
import com.helix.risk.dto.ProjectionValidationDtos.LineView;
import com.helix.risk.dto.ProjectionValidationDtos.PolicyRef;
import com.helix.risk.dto.ProjectionValidationDtos.ProjectionBasis;
import com.helix.risk.dto.ProjectionValidationDtos.ProjectionValidationView;
import com.helix.risk.entity.ProjectionVersion;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.MathContext;
import java.math.RoundingMode;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Objects;
import java.util.TreeSet;

import static com.helix.risk.dto.ProjectionValidationDtos.EVALUATED;
import static com.helix.risk.dto.ProjectionValidationDtos.LINE_NOT_STATED;
import static com.helix.risk.dto.ProjectionValidationDtos.NOT_COMPARABLE;
import static com.helix.risk.dto.ProjectionValidationDtos.NOT_EVALUATED;
import static com.helix.risk.dto.ProjectionValidationDtos.NOT_STATED;
import static com.helix.risk.dto.ProjectionValidationDtos.OUTSIDE_TOLERANCE;
import static com.helix.risk.dto.ProjectionValidationDtos.WITHIN_TOLERANCE;

/**
 * Projection validation (week U1, lane c): what a renewed deal's PRIOR deal projected, against what this deal's
 * confirmed spread of record now shows, line by line, under the governed {@code PROJECTION_VALIDATION_POLICY}.
 *
 * <p><b>Read-only and deterministic.</b> No row, no audit event, no model call; it is not {@code @Transactional} (it
 * calls origination and config between its reads). Nothing reads it into a rating, price, capital figure,
 * assessment, routing or status.</p>
 *
 * <p><b>What {@code ProjectionYear.year} denotes.</b> {@link ProjectionService#compute} numbers the projected years
 * 1..horizon from the BASE YEAR, which is the deal's latest spread period (ordinal 0) as credit-inputs served it when
 * the projection was confirmed ({@code baseActuals} reads {@code latestFinancials}). It is an index, not a calendar
 * year. This read dates it only when that base is still the prior deal's confirmed spread of record: the prior spread
 * is confirmed, was confirmed no later than the projection version, and its ordinal-0 period is a 12-month period with
 * an ISO {@code periodEnd}. Projection year {@code n} is then the calendar year {@code year(periodEnd) + n}; anything
 * else is {@code NOT_STATED}, never a guess.</p>
 *
 * <p><b>Answers.</b> 200 with what it can state; 404 only for an unknown reference; 502 only for an outage (config or
 * origination unreadable — never a pass).</p>
 */
@Service
public class ProjectionValidationService {

    private final OriginationClient origination;
    private final RiskMasterClient masters;
    private final ProjectionService projections;

    public ProjectionValidationService(OriginationClient origination, RiskMasterClient masters,
                                       ProjectionService projections) {
        this.origination = origination;
        this.masters = masters;
        this.projections = projections;
    }

    public ProjectionValidationView validate(String reference) {
        // The deal's own spread of record first: a 404 here is the deal not existing (the only 404 this read gives),
        // an outage a 502; it also names the jurisdiction the policy is resolved for.
        SpreadOfRecordDto sor = origination.spreadOfRecord(reference);
        String ref = sor.applicationReference() == null ? reference : sor.applicationReference();
        String type = ProjectionValidationPolicy.TYPE;
        String key = ProjectionValidationPolicy.RECORD_KEY;

        // ---- the policy
        String jurisdiction = sor.jurisdiction();
        if (jurisdiction == null || jurisdiction.isBlank()) {
            return outcome(ref, NOT_EVALUATED, ref + " states no jurisdiction, so no " + type
                    + " can be resolved for it", null, null, null);
        }
        var record = masters.resolveStrict(type, key, jurisdiction.strip()).orElse(null);
        if (record == null) {
            return outcome(ref, NOT_EVALUATED, "no " + type + " is in force for " + jurisdiction.strip()
                    + ": config-service holds no active " + type + "/" + key + " for it", null, null, null);
        }
        PolicyRef policyRef = new PolicyRef(record.recordKey(), record.version());
        List<String> problems = ProjectionValidationPolicy.problems(record.recordKey(), record.payload());
        if (!problems.isEmpty()) {
            return outcome(ref, NOT_EVALUATED, "the " + type + " record served for " + jurisdiction.strip()
                    + " (version " + record.version() + ") is not valid, so nothing was computed: "
                    + HumanText.list(problems), policyRef, null, null);
        }
        if (!ProjectionValidationPolicy.inForce(record.status(), record.payload())) {
            return outcome(ref, NOT_EVALUATED, "no " + type + " is in force for " + jurisdiction.strip() + ": "
                    + type + "/" + key + " version " + record.version()
                    + (Boolean.FALSE.equals(record.payload().get("active"))
                    ? " says active: false (a bank brings a policy into force with a maker-checker version saying active: true)"
                    : " is " + record.status()), policyRef, null, null);
        }
        ProjectionValidationPolicy.Policy policy = ProjectionValidationPolicy.parse(record.payload());

        // ---- the prior deal
        OriginationClient.StructureViewDto st = origination.structure(ref);
        String prior = st == null || st.structure() == null ? null : st.structure().copiedFromReference();
        if (prior == null || prior.isBlank()) {
            return outcome(ref, NOT_EVALUATED, "not a renewal: " + ref
                    + " is not copied from a prior deal in CPS (its structure names no source)", policyRef, null, null);
        }
        prior = prior.strip();
        // A copy-from source is a renewal's prior deal only when it is the SAME obligor's: origination copies a structure
        // from any deal, and pairing one borrower's projection with another's actuals would be a guess, not a statement.
        com.helix.risk.dto.CreditInputsDto own = origination.creditInputs(ref);
        com.helix.risk.dto.CreditInputsDto priorInputs = origination.creditInputsOrNull(prior);
        if (priorInputs == null) {
            return outcome(ref, NOT_STATED, "the prior deal " + prior + " is not held by origination-service",
                    policyRef, null, null);
        }
        String ownCp = own.counterpartyRef() == null ? null : own.counterpartyRef().strip();
        String priorCp = priorInputs.counterpartyRef() == null ? null : priorInputs.counterpartyRef().strip();
        if (ownCp == null || ownCp.isEmpty() || priorCp == null || priorCp.isEmpty()) {
            return outcome(ref, NOT_EVALUATED, "not a renewal that can be stated: " + ref + " or its source " + prior
                    + " names no counterparty", policyRef, null, null);
        }
        if (!ownCp.equalsIgnoreCase(priorCp)) {
            return outcome(ref, NOT_EVALUATED, "not a renewal of this counterparty: " + ref + " (" + ownCp
                    + ") is copied from " + prior + ", a deal of " + priorCp
                    + "; another obligor's projection is never compared", policyRef, null, null);
        }

        // ---- projected: the prior deal's latest CONFIRMED projection version
        ProjectionVersionChain chain = projections.versionChain(prior);
        ProjectionVersionView projected = chain.versions() == null ? null : chain.versions().stream()
                .filter(v -> ProjectionVersion.CONFIRMED.equals(v.status()))
                .max(Comparator.comparingInt(ProjectionVersionView::versionNo)).orElse(null);
        ActualBasis actualBasis = new ActualBasis(ref, sor.spreadConfirmed() ? sor.confirmedVersionNo() : null);
        if (projected == null) {
            return outcome(ref, NOT_STATED, "the prior deal has no confirmed projection (" + prior
                    + " holds no CONFIRMED projection version)", policyRef,
                    new Basis(new ProjectionBasis(prior, null, null), actualBasis), null);
        }
        Basis basis = new Basis(new ProjectionBasis(prior, projected.versionNo(), projected.confirmedBy()), actualBasis);

        // ---- actual: this deal's spread of record (the assessment engine's refusal codes)
        if (sor.simulatedCellCount() > 0) {
            return outcome(ref, NOT_STATED, "SIMULATED_SPREAD: " + sor.simulatedCellCount() + " cell(s) of " + ref
                    + "'s spread carry the SIMULATED demo marker ("
                    + HumanText.list(sor.simulatedLines() == null ? List.of() : sor.simulatedLines())
                    + "); demo data is never compared with a projection", policyRef, basis, null);
        }
        if (!sor.spreadConfirmed() || sor.confirmedVersionNo() == null) {
            return outcome(ref, NOT_STATED, "SPREAD_NOT_CONFIRMED: " + ref + "'s spread "
                    + (sor.latestVersionNo() == null ? "(none entered)" : "version " + sor.latestVersionNo())
                    + " is not confirmed; only the spread of record is compared", policyRef, basis, null);
        }

        // ---- dating the projection: its base year is the prior deal's ordinal-0 period of record
        if (!ProjectionVersion.BASIS_SOLO.equals(projected.basis())) {
            return outcome(ref, NOT_STATED, "the prior projection version " + projected.versionNo() + " is on a "
                    + projected.basis() + " basis; only a SOLO projection is compared with this deal's own spread",
                    policyRef, basis, null);
        }
        SpreadOfRecordDto priorSor;
        try {
            priorSor = origination.spreadOfRecord(prior);
        } catch (ApiException e) {
            if (e.getStatus() != org.springframework.http.HttpStatus.NOT_FOUND) throw e;
            return outcome(ref, NOT_STATED, "the prior deal " + prior + " is not held by origination-service, so "
                    + "its projection's base year cannot be dated", policyRef, basis, null);
        }
        String undated = undatedReason(prior, priorSor, projected);
        if (undated != null) {
            return outcome(ref, NOT_STATED, "the prior projection's base year cannot be dated: " + undated,
                    policyRef, basis, null);
        }
        PeriodDto base = priorSor.periods().stream().filter(p -> p.ordinal() == 0).findFirst().orElseThrow();
        int baseYear = isoDate(base.periodEnd()).getYear();
        String currency = base.currency().strip();

        // ---- the lines
        List<LineView> lines = new ArrayList<>();
        TreeSet<Integer> evaluatedPeriods = new TreeSet<>();
        List<ProjectionYear> years = projected.years() == null ? List.of() : projected.years().stream()
                .sorted(Comparator.comparingInt(ProjectionYear::year)).toList();
        for (ProjectionYear y : years) {
            int calendarYear = baseYear + y.year();
            List<PeriodDto> candidates = (sor.periods() == null ? List.<PeriodDto>of() : sor.periods()).stream()
                    .filter(p -> Objects.equals(p.periodMonths(), 12))
                    .filter(p -> {
                        LocalDate end = isoDate(p.periodEnd());
                        return end != null && end.getYear() == calendarYear;
                    }).toList();
            for (ProjectionValidationPolicy.Line l : policy.lines()) {
                LineView v = line(l, y, calendarYear, candidates, currency, policy);
                lines.add(v);
                if (WITHIN_TOLERANCE.equals(v.status()) || OUTSIDE_TOLERANCE.equals(v.status())) {
                    evaluatedPeriods.add(calendarYear);
                }
            }
        }
        if (evaluatedPeriods.size() >= policy.minimumPeriods()) {
            return new ProjectionValidationView(ref, EVALUATED, evaluatedPeriods.size() + " period(s) evaluated ("
                    + HumanText.list(evaluatedPeriods) + "); the policy asks for at least " + policy.minimumPeriods(),
                    policyRef, basis, currency, lines);
        }
        return new ProjectionValidationView(ref, NOT_EVALUATED, evaluatedPeriods.size()
                + " period(s) have an evaluated line; the policy asks for at least " + policy.minimumPeriods(),
                policyRef, basis, currency, lines);
    }

    /** Why the prior projection's year index cannot be turned into calendar years (null = it can). */
    private static String undatedReason(String prior, SpreadOfRecordDto priorSor, ProjectionVersionView projected) {
        if (!priorSor.spreadConfirmed() || priorSor.confirmedVersionNo() == null) {
            return prior + "'s spread is not confirmed now, so the period its projection was built on is not known";
        }
        Instant spreadConfirmedAt = instant(priorSor.confirmedAt());
        if (spreadConfirmedAt == null || projected.confirmedAt() == null) {
            return "the confirmation time of " + prior + "'s spread or of its projection version is not stated";
        }
        if (spreadConfirmedAt.isAfter(projected.confirmedAt())) {
            return prior + "'s spread version " + priorSor.confirmedVersionNo() + " was confirmed after its projection "
                    + "version " + projected.versionNo() + ", so the period that projection was built on may differ";
        }
        PeriodDto base = priorSor.periods() == null ? null
                : priorSor.periods().stream().filter(p -> p.ordinal() == 0).findFirst().orElse(null);
        if (base == null) return prior + "'s spread has no latest period";
        if (!Objects.equals(base.periodMonths(), 12)) {
            return prior + "'s latest period " + base.label() + " is not a 12-month period ("
                    + (base.periodMonths() == null ? "its length is not stated" : base.periodMonths() + " months") + ")";
        }
        if (isoDate(base.periodEnd()) == null) {
            return prior + "'s latest period " + base.label() + " states no ISO period-end date";
        }
        if (base.currency() == null || base.currency().isBlank()) {
            return prior + "'s latest period " + base.label() + " states no currency";
        }
        return null;
    }

    private static LineView line(ProjectionValidationPolicy.Line l, ProjectionYear y, int calendarYear,
                                 List<PeriodDto> candidates, String currency, ProjectionValidationPolicy.Policy policy) {
        String period = String.valueOf(calendarYear);
        BigDecimal tol = policy.toleranceOf(l.lineClass());
        if (tol == null) {   // unreachable after the validator; never a comparison with nothing
            return new LineView(l.line(), period, null, null, null, null, null, null, LINE_NOT_STATED,
                    "the policy states no tolerance for line class " + l.lineClass());
        }
        Double pv = y.values() == null ? null : y.values().get(l.projectionKey());
        BigDecimal projected = pv == null || !Double.isFinite(pv) ? null : BigDecimal.valueOf(pv);
        if (candidates.isEmpty()) {
            return stated(l, period, projected, null, tol, "no actual period for " + calendarYear
                    + ": the spread of record holds no 12-month period ending in " + calendarYear);
        }
        if (candidates.size() > 1) {
            return stated(l, period, projected, null, tol, "ambiguous: " + candidates.size()
                    + " 12-month spread periods end in " + calendarYear + " ("
                    + HumanText.list(candidates.stream().map(PeriodDto::label).toList()) + ")");
        }
        PeriodDto p = candidates.get(0);
        String pc = p.currency() == null ? null : p.currency().strip();
        if (pc == null || pc.isEmpty() || !pc.equalsIgnoreCase(currency)) {
            return new LineView(l.line(), period, null, null, null, null, tol, null, NOT_COMPARABLE,
                    "the projection is in " + currency + " and period " + p.label() + " is in "
                            + (pc == null || pc.isEmpty() ? "no stated currency" : pc) + "; nothing is converted");
        }
        Double av = p.values() == null ? null : p.values().get(l.spreadLine());
        BigDecimal actual = av == null || !Double.isFinite(av) ? null : BigDecimal.valueOf(av);
        if (projected == null) {
            return stated(l, period, null, actual, tol, "the projection does not state " + l.projectionKey()
                    + " for projection year " + y.year());
        }
        if (actual == null) {
            return stated(l, period, projected, null, tol, "period " + p.label() + " of the spread of record does not "
                    + "state " + l.spreadLine());
        }
        BigDecimal varianceRaw = actual.subtract(projected);
        BigDecimal variance = varianceRaw.setScale(policy.scale(), RoundingMode.HALF_UP);
        if (projected.signum() == 0) {
            return new LineView(l.line(), period, projected, actual, variance, null, tol, null, LINE_NOT_STATED,
                    "the projected " + l.projectionKey() + " is 0, so no variance percentage can be stated");
        }
        // The tolerance is compared with the EXACT percentage (owner decision): the shown figure is rounded to the
        // policy's scale, the flag is not, so 4.99% against a 4.9% tolerance is outside even when shown as 0.05 at
        // scale 2.
        BigDecimal exact = varianceRaw.divide(projected.abs(), MathContext.DECIMAL128);
        BigDecimal pct = exact.setScale(policy.scale(), RoundingMode.HALF_UP);
        boolean within = exact.abs().compareTo(tol) <= 0;
        return new LineView(l.line(), period, projected, actual, variance, pct, tol, within,
                within ? WITHIN_TOLERANCE : OUTSIDE_TOLERANCE,
                "period " + p.label() + " against projection year " + y.year() + " (" + l.lineClass() + " tolerance)");
    }

    private static LineView stated(ProjectionValidationPolicy.Line l, String period, BigDecimal projected,
                                   BigDecimal actual, BigDecimal tol, String reason) {
        return new LineView(l.line(), period, projected, actual, null, null, tol, null, LINE_NOT_STATED, reason);
    }

    private static ProjectionValidationView outcome(String ref, String status, String reason, PolicyRef policy,
                                                    Basis basis, String currency) {
        return new ProjectionValidationView(ref, status, reason, policy, basis, currency, List.of());
    }

    /** An ISO date at the start of a string ({@code 2024-03-31}); null when it is not one. */
    private static LocalDate isoDate(String s) {
        if (s == null || s.strip().length() < 10) return null;
        try {
            return LocalDate.parse(s.strip().substring(0, 10));
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static Instant instant(String s) {
        if (s == null || s.isBlank()) return null;
        try {
            return Instant.parse(s.strip());
        } catch (RuntimeException e) {
            return null;
        }
    }
}
