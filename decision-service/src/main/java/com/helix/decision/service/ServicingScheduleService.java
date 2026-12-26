package com.helix.decision.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.ServicingClient;
import com.helix.decision.entity.RepaymentSchedule;
import com.helix.decision.entity.RepaymentScheduleRow;
import com.helix.decision.repo.FacilityAmendmentRepository;
import com.helix.decision.repo.RepaymentScheduleRepository;
import com.helix.decision.repo.RepaymentScheduleRowRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme Q: the repayment SCHEDULE OF RECORD — a version line per facility, each version computed by the one
 * {@link RepaymentScheduleEngine}, proposed by a person (DRAFT) and confirmed by ANOTHER (ACTIVE; the prior ACTIVE
 * version becomes SUPERSEDED). Nothing edits or deletes a version: a change is a new version.
 *
 * <ul>
 *   <li><b>Principal</b>: RELEASED drawdowns less CONFIRMED principal ({@link ServicingLedger}); nothing outstanding is
 *       409 {@code NOTHING_OUTSTANDING}; a ledger row in another currency is 409 {@code SERVICING_CURRENCY_MIXED}.</li>
 *   <li><b>Rate</b>: {@link ServicingInputs#rateOfRecord} — the ACCEPTED price of record (its id pinned) or the
 *       benchmark + spread; never an indicative or default rate (409 {@code SCHEDULE_RATE_NOT_STATED}).</li>
 *   <li><b>Tenor</b>: the facility of record's, or shorter (409 {@code SCHEDULE_TENOR_EXCEEDS_FACILITY}); the
 *       {@code SERVICING_POLICY} caps apply (400).</li>
 *   <li><b>Dates</b> ({@link #requireBounds}, at propose and again at confirm): the first instalment no later than one
 *       period after today (409 {@code SCHEDULE_FIRST_DUE_TOO_LATE}), the last no later than the facility's maturity
 *       (409 {@code SCHEDULE_PAST_MATURITY}), and over an ACTIVE version nothing moved later (409
 *       {@code SCHEDULE_RECUT_DEFERS}) — a deferral or postponement is a servicing amendment routed by DoA.</li>
 *   <li><b>Confirm</b> re-reads every input and recomputes the fingerprint: a moved input is 409
 *       {@code SCHEDULE_INPUTS_MOVED}. Only the latest DRAFT can be confirmed, never while a servicing amendment on the
 *       facility is PROPOSED (409 {@code AMENDMENT_PENDING}).</li>
 * </ul>
 *
 * Every gate is a named person's act: X-Actor 400, a SERVICE / AI principal 403, the role checked outside the
 * transaction; the confirmer / rejecter is never the proposer (403). The existing computed view
 * ({@code GET /api/repayments/{ref}/schedule}) is untouched.
 */
@Service
public class ServicingScheduleService {

    public static final String LABEL = "DETERMINISTIC · SCHEDULE OF RECORD";
    /** The amendment types that override a schedule of record (a PROPOSED one blocks a confirm). */
    public static final Set<String> SERVICING_TYPES = Set.of("DEFERRAL", "POSTPONEMENT", "SETTLEMENT");

    private final RepaymentScheduleRepository schedules;
    private final RepaymentScheduleRowRepository rows;
    private final FacilityAmendmentRepository amendments;
    private final ServicingInputs inputs;
    private final ServicingLedger ledger;
    private final ServicingClient client;
    private final FacilityServicingState state;
    private final PersonGate persons;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public ServicingScheduleService(RepaymentScheduleRepository schedules, RepaymentScheduleRowRepository rows,
                                    FacilityAmendmentRepository amendments, ServicingInputs inputs,
                                    ServicingLedger ledger, ServicingClient client, FacilityServicingState state,
                                    PersonGate persons, ActorDirectory roles, AuditService audit,
                                    PlatformTransactionManager txm) {
        this.schedules = schedules;
        this.rows = rows;
        this.amendments = amendments;
        this.inputs = inputs;
        this.ledger = ledger;
        this.client = client;
        this.state = state;
        this.persons = persons;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    public record ProposeRequest(String method, String frequency, String firstDueDate, Integer tenorMonths,
                                 Integer moratoriumMonths) {
    }

    /** The remote facts of one schedule computation, read outside any transaction. */
    record Remote(ServicingInputs.FacilityOfRecord facility, ServicingInputs.Rate rate,
                  ServicingClient.PolicyOfRecord policy) {
    }

    // ============================================================ propose

    public Map<String, Object> propose(String ref, String facilityRef, ProposeRequest req, String actor) {
        requireActor(actor, "proposing a schedule of record");
        persons.requirePerson(actor, "proposing a repayment schedule of record");
        roles.require(actor, ProtectedAction.SERVICING_SCHEDULE_PROPOSE);
        state.requireOpen(ref, facilityRef, "proposing a schedule of record");
        if (req == null) throw ApiException.badRequest("A body {method, frequency, firstDueDate} is required");
        String method = upper(req.method());
        String frequency = upper(req.frequency());
        if (method == null || frequency == null) throw ApiException.badRequest("method and frequency are required");
        LocalDate first = date(req.firstDueDate(), "firstDueDate");
        if (first == null) throw ApiException.badRequest("firstDueDate (yyyy-mm-dd) is required");
        Remote remote = remote(ref, facilityRef, "a schedule of record");
        int facilityTenor = remote.facility().facility().tenorMonths();
        int tenor = req.tenorMonths() == null ? facilityTenor : req.tenorMonths();
        int mor = req.moratoriumMonths() == null ? 0 : req.moratoriumMonths();
        if (tenor > facilityTenor) {
            throw ApiException.conflict("SCHEDULE_TENOR_EXCEEDS_FACILITY: the tenor asked (" + tenor + " months) is longer"
                    + " than facility " + facilityRef + "'s tenor of record (" + facilityTenor + " months); a schedule may"
                    + " be shorter, never longer — a longer tenor is a facility amendment");
        }
        requireCaps(remote.policy(), method, frequency, tenor, mor);
        return tx.execute(st -> {
            // The lock and the closure re-read inside the act's transaction (the call above is a lock-free fast path).
            state.requireOpen(ref, facilityRef, "proposing a schedule of record");
            ServicingLedger.State l = ledger.read(ref, facilityRef);
            RepaymentScheduleEngine.Schedule s = compute(remote, l, facilityRef, method, frequency, tenor, mor, first);
            requireBounds(remote, l, s, ref, facilityRef, activeOrNull(ref, facilityRef));
            RepaymentSchedule v = new RepaymentSchedule();
            v.setApplicationReference(ref);
            v.setFacilityRef(facilityRef);
            v.setVersionNo(schedules.maxVersion(ref, facilityRef) + 1);
            v.setBasis("ORIGINAL");
            v.setStatus("DRAFT");
            fill(v, s, remote, first.minusMonths(s.periodMonths()), fingerprint(s, remote, l));
            v.setProposedBy(actor);
            v.setProposedAt(Instant.now());
            RepaymentSchedule saved = schedules.save(v);
            saveRows(saved.getId(), s.rows());
            audit.human(actor, "SERVICING_SCHEDULE_PROPOSED", "RepaymentSchedule", String.valueOf(saved.getId()),
                    "Proposed schedule of record v%d for %s on %s: %s %s over %d months, %s %s at %s (%s)".formatted(
                            saved.getVersionNo(), facilityRef, ref, method, frequency, tenor,
                            s.principal().toPlainString(), s.currency(), s.annualRate().toPlainString(),
                            remote.rate().source()),
                    Map.of("applicationReference", ref, "facilityRef", facilityRef, "versionNo", saved.getVersionNo(),
                            "fingerprint", saved.getFingerprint(), "policyVersion", remote.policy().version()));
            return view(saved);
        });
    }

    // ============================================================ confirm / reject

    public Map<String, Object> confirm(Long id, String actor) {
        requireActor(actor, "confirming a schedule of record");
        persons.requirePerson(actor, "confirming a repayment schedule of record");
        roles.require(actor, ProtectedAction.SERVICING_SCHEDULE_CONFIRM);
        RepaymentSchedule v = get(id);
        if (!"ORIGINAL".equals(v.getBasis())) {
            throw ApiException.conflict("SCHEDULE_DECIDED_BY_AMENDMENT: schedule v" + v.getVersionNo() + " is a "
                    + v.getBasis() + " version; it is decided through its servicing amendment #" + v.getAmendmentId());
        }
        if (ActorIdentity.same(actor, v.getProposedBy())) {
            throw ApiException.forbiddenAutonomy("The schedule's proposer (" + actor + ") cannot confirm it: a schedule of"
                    + " record is confirmed by a second person");
        }
        Remote remote = remote(v.getApplicationReference(), v.getFacilityRef(), "a schedule of record");
        return tx.execute(st -> {
            // A DRAFT cut before a closure request is never activated on a closing or closed facility.
            state.requireOpen(v.getApplicationReference(), v.getFacilityRef(), "confirming a schedule of record");
            String status = schedules.statusOf(id).orElse(null);
            if (!"DRAFT".equals(status)) {
                throw ApiException.conflict("Schedule v" + v.getVersionNo() + " is " + status + "; only a DRAFT can be"
                        + " confirmed");
            }
            List<RepaymentSchedule> line = schedules.findByApplicationReferenceAndFacilityRefOrderByVersionNoDesc(
                    v.getApplicationReference(), v.getFacilityRef());
            for (RepaymentSchedule o : line) {
                if ("DRAFT".equals(o.getStatus()) && "ORIGINAL".equals(o.getBasis()) && o.getVersionNo() > v.getVersionNo()) {
                    throw ApiException.conflict("SCHEDULE_NOT_LATEST_DRAFT: v" + o.getVersionNo() + " is a later DRAFT;"
                            + " only the latest DRAFT can be confirmed");
                }
            }
            requireNoServicingAmendment(v.getApplicationReference(), v.getFacilityRef());
            // A version activated after this draft was proposed (a DEFERRAL / POSTPONEMENT approved meanwhile) is not
            // silently undone by confirming a draft cut before it.
            RepaymentSchedule active = activeOrNull(v.getApplicationReference(), v.getFacilityRef());
            if (active != null && active.getDecidedAt() != null && active.getDecidedAt().isAfter(v.getProposedAt())) {
                throw ApiException.conflict("SCHEDULE_MOVED: schedule v" + active.getVersionNo() + " (" + active.getBasis()
                        + ") became the schedule of record after v" + v.getVersionNo() + " was proposed; propose a new"
                        + " version over it");
            }
            ServicingLedger.State l = ledger.read(v.getApplicationReference(), v.getFacilityRef());
            String now;
            RepaymentScheduleEngine.Schedule s;
            try {
                s = compute(remote, l, v.getFacilityRef(), v.getMethod(),
                        v.getFrequency(), v.getTenorMonths(), v.getMoratoriumMonths(), v.getFirstDueDate());
                now = fingerprint(s, remote, l);
            } catch (ApiException e) {
                throw ApiException.conflict("SCHEDULE_INPUTS_MOVED: the inputs of schedule v" + v.getVersionNo()
                        + " no longer compute (" + e.getMessage() + "); propose a new version");
            }
            if (!now.equals(v.getFingerprint())) {
                throw ApiException.conflict("SCHEDULE_INPUTS_MOVED: an input of schedule v" + v.getVersionNo()
                        + " (the outstanding principal, the ledger, the rate of record or the policy) moved since it was"
                        + " proposed; nothing was confirmed — propose a new version");
            }
            // The date bounds again, on today's facts: the facility's tenor of record, or the schedule of record's
            // balance against an instalment fallen due since, may have moved without moving the fingerprint.
            requireBounds(remote, l, s, v.getApplicationReference(), v.getFacilityRef(), active);
            RepaymentSchedule prior = activate(v, actor, null);
            audit.human(actor, "SERVICING_SCHEDULE_CONFIRMED", "RepaymentSchedule", String.valueOf(id),
                    "Confirmed schedule of record v%d for %s on %s%s".formatted(v.getVersionNo(), v.getFacilityRef(),
                            v.getApplicationReference(), prior == null ? "" : " (v" + prior.getVersionNo() + " superseded)"),
                    Map.of("applicationReference", v.getApplicationReference(), "facilityRef", v.getFacilityRef(),
                            "versionNo", v.getVersionNo(), "supersededVersion", prior == null ? 0 : prior.getVersionNo()));
            return view(schedules.findById(id).orElseThrow());
        });
    }

    public Map<String, Object> reject(Long id, String reason, String actor) {
        requireActor(actor, "rejecting a schedule of record");
        if (reason == null || reason.isBlank()) throw ApiException.badRequest("A reason is required to reject a schedule");
        persons.requirePerson(actor, "rejecting a repayment schedule of record");
        roles.require(actor, ProtectedAction.SERVICING_SCHEDULE_CONFIRM);
        RepaymentSchedule v = get(id);
        if (!"ORIGINAL".equals(v.getBasis())) {
            throw ApiException.conflict("SCHEDULE_DECIDED_BY_AMENDMENT: schedule v" + v.getVersionNo() + " is a "
                    + v.getBasis() + " version; reject its servicing amendment #" + v.getAmendmentId() + " instead");
        }
        if (ActorIdentity.same(actor, v.getProposedBy())) {
            throw ApiException.forbiddenAutonomy("The schedule's proposer (" + actor + ") cannot reject it");
        }
        return tx.execute(st -> {
            state.lock(v.getApplicationReference(), v.getFacilityRef());
            String status = schedules.statusOf(id).orElse(null);
            if (!"DRAFT".equals(status)) {
                throw ApiException.conflict("Schedule v" + v.getVersionNo() + " is " + status + "; only a DRAFT can be"
                        + " rejected");
            }
            RepaymentSchedule s = schedules.findById(id).orElseThrow();
            s.setStatus("REJECTED");
            s.setDecidedBy(actor);
            s.setDecidedAt(Instant.now());
            s.setDecisionNote(reason.strip());
            schedules.save(s);
            audit.human(actor, "SERVICING_SCHEDULE_REJECTED", "RepaymentSchedule", String.valueOf(id),
                    "Rejected schedule v%d for %s on %s — %s".formatted(s.getVersionNo(), s.getFacilityRef(),
                            s.getApplicationReference(), reason.strip()),
                    Map.of("facilityRef", s.getFacilityRef(), "reason", reason.strip()));
            return view(s);
        });
    }

    // ============================================================ package-level (servicing amendments)

    /**
     * Makes {@code v} the ACTIVE version, superseding the prior ACTIVE one (saved and FLUSHED first: PostgreSQL checks
     * {@code ux_repayment_schedule_active} per statement). Call inside a transaction, under the facility lock.
     */
    RepaymentSchedule activate(RepaymentSchedule v, String actor, String note) {
        RepaymentSchedule prior = schedules.findFirstByApplicationReferenceAndFacilityRefAndStatus(
                v.getApplicationReference(), v.getFacilityRef(), "ACTIVE").orElse(null);
        Instant now = Instant.now();
        if (prior != null && !prior.getId().equals(v.getId())) {
            prior.setStatus("SUPERSEDED");
            schedules.saveAndFlush(prior);
        }
        RepaymentSchedule cur = schedules.findById(v.getId()).orElseThrow();
        cur.setStatus("ACTIVE");
        cur.setDecidedBy(actor);
        cur.setDecidedAt(now);
        if (note != null) cur.setDecisionNote(note);
        schedules.saveAndFlush(cur);
        return prior;
    }

    void requireNoServicingAmendment(String ref, String facilityRef) {
        boolean pending = amendments.findByApplicationReferenceAndFacilityRefAndStatus(ref, facilityRef, "PROPOSED")
                .stream().anyMatch(a -> SERVICING_TYPES.contains(a.getAmendmentType()));
        if (pending) {
            throw ApiException.conflict("AMENDMENT_PENDING: a servicing amendment on " + facilityRef + " is PROPOSED;"
                    + " decide it before confirming a schedule");
        }
    }

    Remote remote(String ref, String facilityRef, String what) {
        ServicingInputs.FacilityOfRecord f = inputs.facility(ref, facilityRef);
        inputs.refuseIslamic(f, what);
        ServicingClient.PolicyOfRecord policy = client.policy();
        ServicingInputs.Rate rate = inputs.rateOfRecord(ref, f.facility());
        return new Remote(f, rate, policy);
    }

    RepaymentScheduleEngine.Schedule compute(Remote remote, ServicingLedger.State l, String facilityRef, String method,
                                             String frequency, int tenor, int mor, LocalDate first) {
        if (l.outstanding().signum() <= 0) {
            throw ApiException.conflict("NOTHING_OUTSTANDING: nothing is outstanding on " + facilityRef + " (released"
                    + " drawdowns less confirmed principal is 0); release a drawdown before stating a schedule");
        }
        ServicingLedger.requireOneCurrency(l, remote.facility().currency(), facilityRef);
        return RepaymentScheduleEngine.compute(new RepaymentScheduleEngine.Inputs(l.outstanding(),
                remote.facility().currency(), remote.rate().annualRate(), method, frequency, tenor, mor, first));
    }

    /**
     * An ORIGINAL version states a schedule; it never defers one (that is a DEFERRAL / POSTPONEMENT, a servicing
     * amendment routed by DoA). 409 when:
     * <ol>
     *   <li>{@code SCHEDULE_FIRST_DUE_TOO_LATE}: the first instalment falls more than one period after today (UTC);</li>
     *   <li>{@code SCHEDULE_PAST_MATURITY}: the last instalment falls after the facility's maturity — the first RELEASED
     *       drawdown's date plus the facility of record's tenor;</li>
     *   <li>{@code SCHEDULE_RECUT_DEFERS}, over the ACTIVE version {@code active}: a longer period; a first instalment
     *       after the record's next instalment due on or after today; or, on today or any due date of either schedule
     *       from today, a scheduled principal balance above the record's (the record's balance plus the principal
     *       released since it was computed) by more than the engine's {@link #roundingAllowance} for the rows of each
     *       schedule due by that date. When the rate of
     *       record has moved since the record (the re-cut's rate, always the server's, differs from the record's), the
     *       re-cut's terms are tested at the record's rate.</li>
     * </ol>
     * Reads only; call inside the act's transaction, under the facility lock.
     */
    void requireBounds(Remote remote, ServicingLedger.State l, RepaymentScheduleEngine.Schedule s, String ref,
                       String facilityRef, RepaymentSchedule active) {
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        LocalDate latestFirst = today.plusMonths(s.periodMonths());
        if (s.firstDueDate().isAfter(latestFirst)) {
            throw ApiException.conflict("SCHEDULE_FIRST_DUE_TOO_LATE: the first instalment (" + s.firstDueDate() + ") falls"
                    + " more than one " + s.frequency().toLowerCase(Locale.ROOT) + " period after today (" + today
                    + ", so " + latestFirst + " at the latest); a later first instalment is a deferral — a servicing"
                    + " amendment routed by DoA");
        }
        Instant firstRelease = null;
        for (com.helix.decision.entity.Disbursement d : l.drawdowns()) {
            if ("RELEASED".equals(d.getStatus()) && d.getReleasedAt() != null
                    && (firstRelease == null || d.getReleasedAt().isBefore(firstRelease))) {
                firstRelease = d.getReleasedAt();
            }
        }
        if (firstRelease == null) {
            throw ApiException.conflict("SCHEDULE_MATURITY_NOT_STATED: no released drawdown of " + facilityRef
                    + " states its release date, so the facility's maturity is not stated and no schedule is bounded");
        }
        int facilityTenor = remote.facility().facility().tenorMonths();
        LocalDate maturity = firstRelease.atZone(ZoneOffset.UTC).toLocalDate().plusMonths(facilityTenor);
        LocalDate lastDue = s.rows().get(s.rows().size() - 1).dueDate();
        if (lastDue.isAfter(maturity)) {
            throw ApiException.conflict("SCHEDULE_PAST_MATURITY: the last instalment (" + lastDue + ") falls after facility "
                    + facilityRef + "'s maturity (" + maturity + ": first released " + firstRelease.atZone(ZoneOffset.UTC)
                    .toLocalDate() + " plus its " + facilityTenor + "-month tenor of record); a later maturity is a"
                    + " facility amendment");
        }
        if (active == null) return;
        String recut = "over schedule of record v" + active.getVersionNo() + " (" + active.getBasis() + "); a re-cut that"
                + " moves an instalment later is a DEFERRAL or POSTPONEMENT — a servicing amendment routed by DoA";
        if (s.periodMonths() > RepaymentScheduleEngine.periodMonths(active.getFrequency())) {
            throw ApiException.conflict("SCHEDULE_RECUT_DEFERS: a " + s.frequency() + " schedule pays less often than the "
                    + active.getFrequency() + " " + recut);
        }
        List<RepaymentScheduleRow> rec = rowsOf(active.getId());
        for (RepaymentScheduleRow r : rec) {
            if (r.getDueDate().isBefore(today)) continue;
            if (s.firstDueDate().isAfter(r.getDueDate())) {
                throw ApiException.conflict("SCHEDULE_RECUT_DEFERS: the first instalment (" + s.firstDueDate() + ") falls"
                        + " after the record's next instalment (" + r.getDueDate() + ") " + recut);
            }
            break;
        }
        BigDecimal releasedSince = l.released().subtract(releasedBy(l, origin(active).getProposedAt()));
        // The rate of record moves on its own (a floating facility's benchmark, a newly accepted price of record), and
        // a level payment at a higher rate repays principal more slowly on the same dates. Only when the re-cut's rate
        // IS the rate of record as the server derives it now (no request carries a rate) and differs from the record's
        // own rate are the re-cut's TERMS tested at the record's rate: the rate move is not a deferral, a later
        // principal plan still is.
        BigDecimal recordRate = new BigDecimal(active.getAnnualRate());
        boolean rateMoved = s.annualRate().compareTo(remote.rate().annualRate()) == 0
                && s.annualRate().compareTo(recordRate) != 0;
        RepaymentScheduleEngine.Schedule terms = !rateMoved ? s : RepaymentScheduleEngine.compute(
                new RepaymentScheduleEngine.Inputs(s.principal(), s.currency(), recordRate, s.method(), s.frequency(),
                        s.tenorMonths(), s.moratoriumMonths(), s.firstDueDate()));
        int recordPeriod = RepaymentScheduleEngine.periodMonths(active.getFrequency());
        java.util.TreeSet<LocalDate> dates = new java.util.TreeSet<>();
        dates.add(today);
        for (RepaymentScheduleRow r : rec) if (!r.getDueDate().isBefore(today)) dates.add(r.getDueDate());
        for (RepaymentScheduleEngine.Row r : terms.rows()) if (!r.dueDate().isBefore(today)) dates.add(r.dueDate());
        for (LocalDate t : dates) {
            BigDecimal proposed = terms.principal();
            int proposedRows = 0;
            for (RepaymentScheduleEngine.Row r : terms.rows()) {
                if (!r.dueDate().isAfter(t)) { proposed = r.closing(); proposedRows++; }
            }
            BigDecimal record = active.getPrincipal();
            int recordRows = 0;
            for (RepaymentScheduleRow r : rec) {
                if (!r.getDueDate().isAfter(t)) { record = r.getClosing(); recordRows++; }
            }
            BigDecimal allowed = record.add(releasedSince);
            // The allowance on t is what the rounding of the rows due BY t can carry (the record's counted from its
            // first row, the re-cut's from its own), never the whole schedules': a flat allowance sized by every row
            // would let an interest-only month (a deferral of that month's principal) through on a small balance.
            BigDecimal allowance = roundingAllowance(recordRate, recordRows, recordPeriod, proposedRows,
                    terms.periodMonths(), terms.minorUnits());
            if (proposed.compareTo(allowed.add(allowance)) > 0) {
                throw ApiException.conflict("SCHEDULE_RECUT_DEFERS: on " + t + " the proposed schedule leaves "
                        + proposed.toPlainString() + " " + s.currency() + " of principal scheduled, above the "
                        + allowed.toPlainString() + " the record leaves (" + record.toPlainString()
                        + (releasedSince.signum() == 0 ? "" : " plus " + releasedSince.toPlainString() + " released since")
                        + ") by more than the engine's rounding allowance on that date of " + allowance.toPlainString()
                        + " (" + recordRows + " record and " + proposedRows + " re-cut instalments due by then)"
                        + (!rateMoved ? "" : "; the proposed terms are tested at the record's rate of "
                        + recordRate.toPlainString() + ", the rate of record having moved to "
                        + s.annualRate().stripTrailingZeros().toPlainString())
                        + ", " + recut);
            }
        }
    }

    /**
     * What the engine's rounding alone can move, by one date, between two level-payment schedules of one balance at
     * one rate: one minor unit per row of each due by that date (the record's counted from its first row, the
     * re-cut's from its own), carried at the periodic rate (a rounded level payment's half unit, and each row's rounded
     * interest, compound until the last row absorbs them). A same-terms re-level of a record paid on schedule stays
     * within about half of it on every date; a plan that leaves more principal than that on any date is a deferral —
     * an interest-only month included, since its first date's allowance is two minor units.
     */
    static BigDecimal roundingAllowance(BigDecimal annualRate, int recordRows, int recordPeriod, int proposedRows,
                                        int proposedPeriod, int minor) {
        BigDecimal unit = BigDecimal.ONE.movePointLeft(minor);
        BigDecimal carried = accumulation(annualRate, recordPeriod, recordRows)
                .add(accumulation(annualRate, proposedPeriod, proposedRows));
        return unit.multiply(carried, RepaymentScheduleEngine.MC).setScale(minor, java.math.RoundingMode.CEILING);
    }

    /** {@code Σ (1 + r)^i, i = 0 .. n−1} at the periodic rate r ({@code n} at a zero rate). */
    private static BigDecimal accumulation(BigDecimal annualRate, int periodMonths, int n) {
        BigDecimal r = annualRate.multiply(BigDecimal.valueOf(periodMonths), RepaymentScheduleEngine.MC)
                .divide(BigDecimal.valueOf(12), RepaymentScheduleEngine.MC);
        if (r.signum() == 0) return BigDecimal.valueOf(n);
        return BigDecimal.ONE.add(r).pow(n, RepaymentScheduleEngine.MC).subtract(BigDecimal.ONE)
                .divide(r, RepaymentScheduleEngine.MC);
    }

    /** The ORIGINAL version a derived (DEFERRAL / POSTPONEMENT) line descends from: its principal's basis. */
    private RepaymentSchedule origin(RepaymentSchedule v) {
        RepaymentSchedule cur = v;
        for (int hops = 0; cur.getBaseVersionId() != null && !"ORIGINAL".equals(cur.getBasis()) && hops < 1000; hops++) {
            RepaymentSchedule base = schedules.findById(cur.getBaseVersionId()).orElse(null);
            if (base == null) break;
            cur = base;
        }
        return cur;
    }

    /** RELEASED drawdowns released by {@code at} (one with no release date counts as released then). */
    private static BigDecimal releasedBy(ServicingLedger.State l, Instant at) {
        BigDecimal sum = BigDecimal.ZERO;
        for (com.helix.decision.entity.Disbursement d : l.drawdowns()) {
            if (!"RELEASED".equals(d.getStatus())) continue;
            if (d.getReleasedAt() == null || at == null || !d.getReleasedAt().isAfter(at)) {
                sum = sum.add(d.getAmount() == null ? BigDecimal.ZERO : d.getAmount());
            }
        }
        return sum;
    }

    static void requireCaps(ServicingClient.PolicyOfRecord p, String method, String frequency, int tenor, int mor) {
        if (!p.policy().methods().contains(method)) {
            throw ApiException.badRequest("Method " + method + " is not allowed by " + p.label() + " (allowed: "
                    + String.join(", ", new java.util.TreeSet<>(p.policy().methods())) + ")");
        }
        if (!p.policy().frequencies().contains(frequency)) {
            throw ApiException.badRequest("Frequency " + frequency + " is not allowed by " + p.label() + " (allowed: "
                    + String.join(", ", new java.util.TreeSet<>(p.policy().frequencies())) + ")");
        }
        if (tenor < 1 || tenor > p.policy().maxTenorMonths()) {
            throw ApiException.badRequest("The tenor (" + tenor + " months) must be from 1 to " + p.policy().maxTenorMonths()
                    + " months (" + p.label() + ")");
        }
        if (mor < 0 || mor > p.policy().maxMoratoriumMonths()) {
            throw ApiException.badRequest("The moratorium (" + mor + " months) must be from 0 to "
                    + p.policy().maxMoratoriumMonths() + " months (" + p.label() + ")");
        }
    }

    static String fingerprint(RepaymentScheduleEngine.Schedule s, Remote r, ServicingLedger.State l) {
        String canon = String.join("|",
                "principal=" + s.principal().toPlainString(), "currency=" + s.currency(),
                "rate=" + s.annualRate().stripTrailingZeros().toPlainString(), "rateSource=" + r.rate().source(),
                "pricingId=" + r.rate().pricingId(), "method=" + s.method(), "frequency=" + s.frequency(),
                "tenor=" + s.tenorMonths(), "moratorium=" + s.moratoriumMonths(), "firstDue=" + s.firstDueDate(),
                "policy=" + r.policy().recordId() + "v" + r.policy().version(), "engine=" + s.engineVersion(),
                "ledger=" + l.rowsKey());
        return sha256(canon);
    }

    static void fill(RepaymentSchedule v, RepaymentScheduleEngine.Schedule s, Remote r, LocalDate interestFrom,
                     String fingerprint) {
        v.setMethod(s.method());
        v.setFrequency(s.frequency());
        v.setPrincipal(s.principal());
        v.setCurrency(s.currency());
        v.setAnnualRate(s.annualRate().stripTrailingZeros().toPlainString());
        v.setRateSource(r.rate().source());
        v.setPricingId(r.rate().pricingId());
        v.setTenorMonths(s.tenorMonths());
        v.setMoratoriumMonths(s.moratoriumMonths());
        v.setFirstDueDate(s.firstDueDate());
        v.setInterestFrom(interestFrom);
        v.setPolicyRecordId(r.policy().recordId());
        v.setPolicyVersion(r.policy().version());
        v.setEngineVersion(s.engineVersion());
        v.setFingerprint(fingerprint);
    }

    void saveRows(Long scheduleId, List<RepaymentScheduleEngine.Row> rs) {
        for (RepaymentScheduleEngine.Row r : rs) {
            RepaymentScheduleRow row = new RepaymentScheduleRow();
            row.setScheduleId(scheduleId);
            row.setN(r.n());
            row.setDueDate(r.dueDate());
            row.setOpening(r.opening());
            row.setPrincipal(r.principal());
            row.setInterest(r.interest());
            row.setPayment(r.payment());
            row.setClosing(r.closing());
            rows.save(row);
        }
    }

    // ============================================================ reads (never write)

    public RepaymentSchedule get(Long id) {
        return schedules.findById(id).orElseThrow(() -> ApiException.notFound("No repayment schedule: " + id));
    }

    public List<Map<String, Object>> versions(String ref, String facilityRef) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (RepaymentSchedule s : schedules.findByApplicationReferenceAndFacilityRefOrderByVersionNoDesc(ref, facilityRef)) {
            out.add(view(s));
        }
        return out;
    }

    public RepaymentSchedule activeOrNull(String ref, String facilityRef) {
        return schedules.findFirstByApplicationReferenceAndFacilityRefAndStatus(ref, facilityRef, "ACTIVE").orElse(null);
    }

    public Map<String, Object> ofRecord(String ref, String facilityRef) {
        RepaymentSchedule s = activeOrNull(ref, facilityRef);
        if (s == null) {
            throw ApiException.notFound("Facility " + facilityRef + " on " + ref + " has no ACTIVE schedule of record");
        }
        return view(s);
    }

    public List<RepaymentScheduleRow> rowsOf(Long scheduleId) {
        return rows.findByScheduleIdOrderByNAsc(scheduleId);
    }

    public Map<String, Object> view(RepaymentSchedule s) {
        int minor = RepaymentScheduleEngine.minorUnits(s.getCurrency());
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", s.getId());
        v.put("label", LABEL);
        v.put("applicationReference", s.getApplicationReference());
        v.put("facilityRef", s.getFacilityRef());
        v.put("versionNo", s.getVersionNo());
        v.put("basis", s.getBasis());
        v.put("status", s.getStatus());
        v.put("method", s.getMethod());
        v.put("frequency", s.getFrequency());
        v.put("principal", RepaymentScheduleEngine.round(s.getPrincipal(), minor));
        v.put("currency", s.getCurrency());
        v.put("annualRate", new BigDecimal(s.getAnnualRate()));
        v.put("rateSource", s.getRateSource());
        v.put("pricingId", s.getPricingId());
        v.put("tenorMonths", s.getTenorMonths());
        v.put("moratoriumMonths", s.getMoratoriumMonths());
        v.put("firstDueDate", String.valueOf(s.getFirstDueDate()));
        v.put("interestFrom", String.valueOf(s.getInterestFrom()));
        v.put("policyRecordId", s.getPolicyRecordId());
        v.put("policyVersion", s.getPolicyVersion());
        v.put("engineVersion", s.getEngineVersion());
        v.put("fingerprint", s.getFingerprint());
        v.put("baseVersionId", s.getBaseVersionId());
        v.put("amendmentId", s.getAmendmentId());
        v.put("proposedBy", s.getProposedBy());
        v.put("proposedAt", String.valueOf(s.getProposedAt()));
        v.put("decidedBy", s.getDecidedBy());
        v.put("decidedAt", s.getDecidedAt() == null ? null : s.getDecidedAt().toString());
        v.put("decisionNote", s.getDecisionNote());
        List<Map<String, Object>> rs = new ArrayList<>();
        BigDecimal tp = BigDecimal.ZERO, ti = BigDecimal.ZERO;
        for (RepaymentScheduleRow r : rowsOf(s.getId())) {
            rs.add(rowView(r.getN(), r.getDueDate(), r.getOpening(), r.getPrincipal(), r.getInterest(), r.getPayment(),
                    r.getClosing(), minor));
            tp = tp.add(r.getPrincipal());
            ti = ti.add(r.getInterest());
        }
        v.put("rows", rs);
        v.put("totalPrincipal", RepaymentScheduleEngine.round(tp, minor));
        v.put("totalInterest", RepaymentScheduleEngine.round(ti, minor));
        v.put("totalPayment", RepaymentScheduleEngine.round(tp.add(ti), minor));
        return v;
    }

    static Map<String, Object> rowView(int n, LocalDate due, BigDecimal opening, BigDecimal principal,
                                       BigDecimal interest, BigDecimal payment, BigDecimal closing, int minor) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("n", n);
        r.put("dueDate", String.valueOf(due));
        r.put("opening", RepaymentScheduleEngine.round(opening, minor));
        r.put("principal", RepaymentScheduleEngine.round(principal, minor));
        r.put("interest", RepaymentScheduleEngine.round(interest, minor));
        r.put("payment", RepaymentScheduleEngine.round(payment, minor));
        r.put("closing", RepaymentScheduleEngine.round(closing, minor));
        return r;
    }

    // ============================================================ helpers

    static void requireActor(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
    }

    /** {@link #requireActor} for the controller (400 before anything is read). */
    public static void requireActorPublic(String actor, String act) {
        requireActor(actor, act);
    }

    static String upper(String s) {
        return s == null || s.isBlank() ? null : s.strip().toUpperCase(Locale.ROOT);
    }

    static LocalDate date(String s, String name) {
        if (s == null || s.isBlank()) return null;
        try {
            return LocalDate.parse(s.strip());
        } catch (java.time.format.DateTimeParseException e) {
            throw ApiException.badRequest(name + " must be a date (yyyy-mm-dd), was '" + s + "'");
        }
    }

    static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
