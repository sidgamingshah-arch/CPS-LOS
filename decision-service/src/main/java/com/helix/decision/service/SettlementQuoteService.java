package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.ServicingClient;
import com.helix.decision.entity.RepaymentSchedule;
import com.helix.decision.entity.RepaymentScheduleRow;
import com.helix.decision.entity.SettlementQuote;
import com.helix.decision.repo.SettlementQuoteRepository;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme Q A3: the SETTLEMENT QUOTE — what paying a facility off on one date costs, stated deterministically and pinned.
 *
 * <ul>
 *   <li><b>Needs</b> an ACTIVE schedule of record (409 {@code SCHEDULE_OF_RECORD_REQUIRED}). The settlement date
 *       defaults to today, may not be past (400) or more than {@code quote.maxSettlementDays} ahead (400), and must be
 *       before the next due date (409 {@code SETTLEMENT_DATE_PAST_DUE_DATE}).</li>
 *   <li><b>Figures</b>, one currency: principal = the outstanding principal; accrued interest = principal × the
 *       schedule's rate × days / {@code quote.dayCountBasis}, days from the later of the last due date on or before the
 *       settlement date and the schedule's start; prepayment fee = principal × {@code quote.prepaymentFeeRate}; total =
 *       their sum. Each HALF_UP to the currency's minor units.</li>
 *   <li><b>Arrears</b>: a quote is stated only on a CURRENT ledger — the outstanding principal no higher than the
 *       schedule's balance after the rows due by the settlement date, and the confirmed interest at least the interest
 *       those rows scheduled. Otherwise 409 {@code SETTLEMENT_ARREARS_NOT_STATED} (allocation and penal interest are
 *       not built).</li>
 *   <li><b>Pins</b> the schedule version, the policy version, the price of record, a ledger fingerprint and
 *       {@code settlement-quote/1}; {@link #replay} recomputes on today's inputs and states {@code inputsMoved}, writing
 *       nothing.</li>
 * </ul>
 *
 * A quote moves no figure: it is not a closure and not a repayment.
 */
@Service
public class SettlementQuoteService {

    public static final String ENGINE = "settlement-quote/1";
    public static final String LABEL = "DETERMINISTIC · SETTLEMENT QUOTE — not a closure";

    private final SettlementQuoteRepository quotes;
    private final ServicingScheduleService schedules;
    private final ServicingInputs inputs;
    private final ServicingLedger ledger;
    private final ServicingClient client;
    private final FacilityServicingState state;
    private final PersonGate persons;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final PrintService print;
    private final TransactionTemplate tx;

    public SettlementQuoteService(SettlementQuoteRepository quotes, ServicingScheduleService schedules,
                                  ServicingInputs inputs, ServicingLedger ledger, ServicingClient client,
                                  FacilityServicingState state, PersonGate persons, ActorDirectory roles,
                                  AuditService audit, PrintService print, PlatformTransactionManager txm) {
        this.quotes = quotes;
        this.schedules = schedules;
        this.inputs = inputs;
        this.ledger = ledger;
        this.client = client;
        this.state = state;
        this.persons = persons;
        this.roles = roles;
        this.audit = audit;
        this.print = print;
        this.tx = new TransactionTemplate(txm);
    }

    public record QuoteRequest(String settlementDate) {
    }

    /** The computed figures of one quote (nothing stored). */
    public record Figures(LocalDate settlementDate, LocalDate accrualFrom, int accrualDays, int dayCountBasis,
                          BigDecimal annualRate, BigDecimal prepaymentFeeRate, BigDecimal principal,
                          BigDecimal accruedInterest, BigDecimal prepaymentFee, BigDecimal total, String currency,
                          int minorUnits, RepaymentSchedule schedule, String ledgerFingerprint, String fingerprint,
                          ServicingClient.PolicyOfRecord policy) {
    }

    static LocalDate today() {
        return LocalDate.now(ZoneOffset.UTC);
    }

    // ============================================================ quote

    public Map<String, Object> quote(String ref, String fac, QuoteRequest req, String actor) {
        ServicingScheduleService.requireActor(actor, "quoting a settlement");
        persons.requirePerson(actor, "quoting a settlement");
        roles.require(actor, ProtectedAction.SETTLEMENT_QUOTE);
        ServicingInputs.FacilityOfRecord f = inputs.facility(ref, fac);
        inputs.refuseIslamic(f, "a settlement quote");
        ServicingClient.PolicyOfRecord policy = client.policy();
        LocalDate today = today();
        LocalDate date = ServicingScheduleService.date(req == null ? null : req.settlementDate(), "settlementDate");
        if (date == null) date = today;
        if (date.isBefore(today)) {
            throw ApiException.badRequest("The settlement date (" + date + ") is in the past; a quote is for today or a"
                    + " later date");
        }
        int max = policy.policy().maxSettlementDays();
        if (date.isAfter(today.plusDays(max))) {
            throw ApiException.badRequest("The settlement date (" + date + ") is more than " + max + " days ahead ("
                    + policy.label() + " quote.maxSettlementDays)");
        }
        LocalDate settle = date;
        return tx.execute(st -> {
            state.requireOpen(ref, fac, "quoting a settlement");
            Figures fig = compute(ref, fac, f.currency(), policy, settle, today, true);
            SettlementQuote q = new SettlementQuote();
            q.setApplicationReference(ref);
            q.setFacilityRef(fac);
            q.setCurrency(fig.currency());
            q.setSettlementDate(fig.settlementDate());
            q.setAccrualFrom(fig.accrualFrom());
            q.setAccrualDays(fig.accrualDays());
            q.setDayCountBasis(fig.dayCountBasis());
            q.setAnnualRate(fig.annualRate().stripTrailingZeros().toPlainString());
            q.setPrepaymentFeeRate(fig.prepaymentFeeRate().stripTrailingZeros().toPlainString());
            q.setPrincipal(fig.principal());
            q.setAccruedInterest(fig.accruedInterest());
            q.setPrepaymentFee(fig.prepaymentFee());
            q.setTotal(fig.total());
            q.setScheduleId(fig.schedule().getId());
            q.setScheduleVersionNo(fig.schedule().getVersionNo());
            q.setPolicyRecordId(policy.recordId());
            q.setPolicyVersion(policy.version());
            q.setPricingId(fig.schedule().getPricingId());
            q.setRateSource(fig.schedule().getRateSource());
            q.setEngineVersion(ENGINE);
            q.setLedgerFingerprint(fig.ledgerFingerprint());
            q.setFingerprint(fig.fingerprint());
            q.setQuotedBy(actor);
            q.setQuotedAt(Instant.now());
            q = quotes.saveAndFlush(q);
            q.setQuoteRef("SQ-" + q.getId());
            q = quotes.save(q);
            audit.human(actor, "SETTLEMENT_QUOTED", "SettlementQuote", String.valueOf(q.getId()),
                    ("Settlement quote %s for %s on %s: %s %s on %s (principal %s, accrued interest %s over %d days,"
                            + " prepayment fee %s)").formatted(q.getQuoteRef(), fac, ref, q.getTotal().toPlainString(),
                            q.getCurrency(), q.getSettlementDate(), fig.principal().toPlainString(),
                            fig.accruedInterest().toPlainString(), fig.accrualDays(), fig.prepaymentFee().toPlainString()),
                    Map.of("applicationReference", ref, "facilityRef", fac, "quoteRef", q.getQuoteRef(),
                            "scheduleVersionNo", q.getScheduleVersionNo(), "fingerprint", q.getFingerprint()));
            return view(q);
        });
    }

    /**
     * The figures on today's inputs (local reads: the ACTIVE schedule and the ledger; call inside a transaction for a
     * write, under the facility lock). {@code checkDates} applies the next-due-date rule (a replay skips it: the date
     * was checked when the quote was given).
     */
    Figures compute(String ref, String fac, String currency, ServicingClient.PolicyOfRecord policy,
                    LocalDate settlementDate, LocalDate today, boolean checkDates) {
        RepaymentSchedule s = schedules.activeOrNull(ref, fac);
        if (s == null) {
            throw ApiException.conflict("SCHEDULE_OF_RECORD_REQUIRED: facility " + fac + " on " + ref + " has no ACTIVE"
                    + " schedule of record; a settlement is quoted only against one — propose and confirm it first");
        }
        ServicingLedger.State l = ledger.read(ref, fac);
        ServicingLedger.requireOneCurrency(l, currency, fac);
        if (!ServicingLedger.norm(s.getCurrency()).equals(ServicingLedger.norm(currency))) {
            throw ApiException.conflict("SERVICING_CURRENCY_MIXED: the schedule of record is in " + s.getCurrency()
                    + " but facility " + fac + " is in " + currency + "; nothing is converted");
        }
        if (l.outstanding().signum() <= 0) {
            throw ApiException.conflict("NOTHING_OUTSTANDING: nothing is outstanding on " + fac + "; there is nothing to"
                    + " settle — close the facility as REPAID");
        }
        int minor = RepaymentScheduleEngine.minorUnits(currency);
        List<RepaymentScheduleRow> rows = schedules.rowsOf(s.getId());
        LocalDate lastDue = null;
        LocalDate nextDue = null;
        BigDecimal dueP = BigDecimal.ZERO;
        BigDecimal dueI = BigDecimal.ZERO;
        BigDecimal balanceAfter = s.getPrincipal();
        for (RepaymentScheduleRow r : rows) {
            if (!r.getDueDate().isAfter(settlementDate)) {
                lastDue = r.getDueDate();
                dueP = dueP.add(r.getPrincipal());
                dueI = dueI.add(r.getInterest());
                balanceAfter = r.getClosing();
            }
            if (r.getDueDate().isAfter(today) && (nextDue == null || r.getDueDate().isBefore(nextDue))) {
                nextDue = r.getDueDate();
            }
        }
        if (checkDates && nextDue != null && !settlementDate.isBefore(nextDue)) {
            throw ApiException.conflict("SETTLEMENT_DATE_PAST_DUE_DATE: the settlement date (" + settlementDate + ") is"
                    + " not before the next due date (" + nextDue + ") of schedule v" + s.getVersionNo() + "; quote a"
                    + " date before it, or after that instalment is paid");
        }
        List<String> arrears = new ArrayList<>();
        if (l.outstanding().compareTo(balanceAfter) > 0) {
            arrears.add("the outstanding principal " + RepaymentScheduleEngine.round(l.outstanding(), minor).toPlainString()
                    + " is above the scheduled balance " + RepaymentScheduleEngine.round(balanceAfter, minor).toPlainString());
        }
        // Like with like: the interest due is this schedule's, from its interestFrom, so only interest CONFIRMED on a
        // repayment value-dated after interestFrom counts against it. Interest paid before the schedule of record, or
        // under a superseded version, never masks an unpaid instalment.
        BigDecimal paidI = BigDecimal.ZERO;
        for (com.helix.decision.entity.Repayment r : l.repayments()) {
            if ("CONFIRMED".equals(r.getStatus()) && r.getValueDate() != null
                    && r.getValueDate().isAfter(s.getInterestFrom())) {
                paidI = paidI.add(r.getInterestComponent() == null ? BigDecimal.ZERO : r.getInterestComponent());
            }
        }
        if (paidI.compareTo(dueI) < 0) {
            arrears.add("the interest confirmed since " + s.getInterestFrom() + " ("
                    + RepaymentScheduleEngine.round(paidI, minor).toPlainString() + ") is below the scheduled interest due "
                    + RepaymentScheduleEngine.round(dueI, minor).toPlainString());
        }
        if (!arrears.isEmpty()) {
            throw ApiException.conflict("SETTLEMENT_ARREARS_NOT_STATED: facility " + fac + " is behind schedule v"
                    + s.getVersionNo() + " by " + settlementDate + " (" + HumanText.list(arrears) + "); a quote is stated"
                    + " only on a current ledger — arrears allocation and penal interest are not built");
        }
        LocalDate from = s.getInterestFrom();
        if (lastDue != null && lastDue.isAfter(from)) from = lastDue;
        int days = (int) Math.max(0, ChronoUnit.DAYS.between(from, settlementDate));
        int basis = policy.policy().dayCountBasis();
        BigDecimal rate = new BigDecimal(s.getAnnualRate());
        BigDecimal feeRate = policy.policy().prepaymentFeeRate();
        BigDecimal principal = RepaymentScheduleEngine.round(l.outstanding(), minor);
        BigDecimal accrued = RepaymentScheduleEngine.round(principal.multiply(rate, RepaymentScheduleEngine.MC)
                .multiply(BigDecimal.valueOf(days), RepaymentScheduleEngine.MC)
                .divide(BigDecimal.valueOf(basis), RepaymentScheduleEngine.MC), minor);
        BigDecimal fee = RepaymentScheduleEngine.round(principal.multiply(feeRate, RepaymentScheduleEngine.MC), minor);
        BigDecimal total = principal.add(accrued).add(fee);
        String ledgerFp = ServicingScheduleService.sha256(l.rowsKey());
        String fp = ServicingScheduleService.sha256(String.join("|",
                "schedule=" + s.getId() + ":" + s.getFingerprint(), "policy=" + policy.recordId() + "v" + policy.version(),
                "pricingId=" + s.getPricingId(), "ledger=" + ledgerFp, "settlementDate=" + settlementDate,
                "from=" + from, "days=" + days, "basis=" + basis, "rate=" + rate.stripTrailingZeros().toPlainString(),
                "feeRate=" + feeRate.stripTrailingZeros().toPlainString(), "principal=" + principal.toPlainString(),
                "accrued=" + accrued.toPlainString(), "fee=" + fee.toPlainString(), "total=" + total.toPlainString(),
                "engine=" + ENGINE));
        return new Figures(settlementDate, from, days, basis, rate, feeRate, principal, accrued, fee, total,
                ServicingLedger.norm(currency), minor, s, ledgerFp, fp, policy);
    }

    // ============================================================ replay (writes nothing)

    /** The outcome of recomputing a quote on today's inputs. */
    public record Replay(boolean inputsMoved, String reason, Figures now) {
    }

    /** Recomputes the quote on today's inputs; reads only (the remote part first, then the local rows). */
    public Replay replayOf(SettlementQuote q) {
        ServicingInputs.FacilityOfRecord f = inputs.facility(q.getApplicationReference(), q.getFacilityRef());
        ServicingClient.PolicyOfRecord policy = client.policy();
        return replayLocal(q, f.currency(), policy);
    }

    /** The local half of {@link #replayOf} (inside the caller's transaction when it is about to act on the answer). */
    Replay replayLocal(SettlementQuote q, String currency, ServicingClient.PolicyOfRecord policy) {
        try {
            Figures now = compute(q.getApplicationReference(), q.getFacilityRef(), currency, policy,
                    q.getSettlementDate(), today(), false);
            boolean moved = !now.fingerprint().equals(q.getFingerprint());
            return new Replay(moved, moved ? "an input of the quote (the schedule of record, the ledger, the policy or"
                    + " a figure) moved since " + q.getQuoteRef() + " was given" : null, now);
        } catch (ApiException e) {
            return new Replay(true, "the quote no longer computes: " + e.getMessage(), null);
        }
    }

    public Map<String, Object> replay(Long id) {
        SettlementQuote q = get(id);
        Replay r = replayOf(q);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("quote", view(q));
        out.put("inputsMoved", r.inputsMoved());
        out.put("reason", r.reason());
        out.put("recomputed", r.now() == null ? null : figuresView(r.now()));
        out.put("writesNothing", true);
        return out;
    }

    public static boolean expired(SettlementQuote q) {
        return today().isAfter(q.getSettlementDate());
    }

    // ============================================================ reads

    public SettlementQuote get(Long id) {
        return quotes.findById(id).orElseThrow(() -> ApiException.notFound("No settlement quote: " + id));
    }

    public Map<String, Object> read(Long id) {
        return view(get(id));
    }

    public List<Map<String, Object>> list(String ref, String fac) {
        return quotes.findByApplicationReferenceAndFacilityRefOrderByIdDesc(ref, fac).stream()
                .map(SettlementQuoteService::view).toList();
    }

    public ResponseEntity<String> printPage(Long id, String actor) {
        ServicingScheduleService.requireActor(actor, "rendering a settlement quote");
        // The print stamps audit.human, so only a person renders it (a SERVICE / AI principal is 403).
        persons.requirePerson(actor, "rendering a settlement quote");
        SettlementQuote q = get(id);
        int minor = RepaymentScheduleEngine.minorUnits(q.getCurrency());
        Map<String, String> figures = new LinkedHashMap<>();
        figures.put("Outstanding principal", money(q.getPrincipal(), minor, q.getCurrency()));
        figures.put("Accrued interest", money(q.getAccruedInterest(), minor, q.getCurrency()) + " (" + q.getAccrualDays()
                + " days from " + q.getAccrualFrom() + ", " + q.getAnnualRate() + " a year, actual/" + q.getDayCountBasis()
                + ")");
        figures.put("Prepayment fee", money(q.getPrepaymentFee(), minor, q.getCurrency()) + " (rate "
                + q.getPrepaymentFeeRate() + ")");
        figures.put("Total to settle", money(q.getTotal(), minor, q.getCurrency()));
        Map<String, String> pins = new LinkedHashMap<>();
        pins.put("Application", q.getApplicationReference());
        pins.put("Facility", q.getFacilityRef());
        pins.put("Schedule of record", "v" + q.getScheduleVersionNo() + " (#" + q.getScheduleId() + ")");
        pins.put("Policy", "SERVICING_POLICY/DEFAULT v" + q.getPolicyVersion());
        pins.put("Rate source", String.valueOf(q.getRateSource()));
        pins.put("Engine", q.getEngineVersion());
        pins.put("Fingerprint", q.getFingerprint());
        return print.settlementQuote(q.getQuoteRef(), String.valueOf(q.getSettlementDate()), figures, pins,
                q.getQuotedBy(), String.valueOf(q.getQuotedAt()), actor);
    }

    // ============================================================ views

    static String money(BigDecimal v, int minor, String ccy) {
        return RepaymentScheduleEngine.round(v, minor).toPlainString() + " " + ccy;
    }

    static Map<String, Object> view(SettlementQuote q) {
        int minor = RepaymentScheduleEngine.minorUnits(q.getCurrency());
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", q.getId());
        v.put("quoteRef", q.getQuoteRef());
        v.put("label", LABEL);
        v.put("applicationReference", q.getApplicationReference());
        v.put("facilityRef", q.getFacilityRef());
        v.put("currency", q.getCurrency());
        v.put("settlementDate", String.valueOf(q.getSettlementDate()));
        v.put("validUntil", String.valueOf(q.getSettlementDate()));
        v.put("expired", expired(q));
        v.put("accrualFrom", String.valueOf(q.getAccrualFrom()));
        v.put("accrualDays", q.getAccrualDays());
        v.put("dayCountBasis", q.getDayCountBasis());
        v.put("annualRate", new BigDecimal(q.getAnnualRate()));
        v.put("prepaymentFeeRate", new BigDecimal(q.getPrepaymentFeeRate()));
        v.put("principal", RepaymentScheduleEngine.round(q.getPrincipal(), minor));
        v.put("accruedInterest", RepaymentScheduleEngine.round(q.getAccruedInterest(), minor));
        v.put("prepaymentFee", RepaymentScheduleEngine.round(q.getPrepaymentFee(), minor));
        v.put("total", RepaymentScheduleEngine.round(q.getTotal(), minor));
        v.put("scheduleId", q.getScheduleId());
        v.put("scheduleVersionNo", q.getScheduleVersionNo());
        v.put("policyRecordId", q.getPolicyRecordId());
        v.put("policyVersion", q.getPolicyVersion());
        v.put("pricingId", q.getPricingId());
        v.put("rateSource", q.getRateSource());
        v.put("engineVersion", q.getEngineVersion());
        v.put("ledgerFingerprint", q.getLedgerFingerprint());
        v.put("fingerprint", q.getFingerprint());
        v.put("quotedBy", q.getQuotedBy());
        v.put("quotedAt", String.valueOf(q.getQuotedAt()));
        return v;
    }

    static Map<String, Object> figuresView(Figures f) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("settlementDate", String.valueOf(f.settlementDate()));
        v.put("accrualFrom", String.valueOf(f.accrualFrom()));
        v.put("accrualDays", f.accrualDays());
        v.put("principal", f.principal());
        v.put("accruedInterest", f.accruedInterest());
        v.put("prepaymentFee", f.prepaymentFee());
        v.put("total", f.total());
        v.put("scheduleVersionNo", f.schedule().getVersionNo());
        v.put("fingerprint", f.fingerprint());
        return v;
    }
}
