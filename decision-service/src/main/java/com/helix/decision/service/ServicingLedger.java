package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.entity.Disbursement;
import com.helix.decision.entity.Repayment;
import com.helix.decision.repo.DisbursementRepository;
import com.helix.decision.repo.RepaymentRepository;
import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.TreeSet;

/**
 * Theme Q: a facility's money ledger as the servicing lane reads it — RELEASED drawdowns less CONFIRMED principal (the
 * same rule as {@code RepaymentService.outstandingPrincipal}, in BigDecimal), the ledger's row ids + statuses (the
 * part of every servicing fingerprint that a repayment or drawdown moves), and the one-currency check. Local reads
 * only; call it inside the act's transaction, under the facility-servicing lock, so the figure is the one acted on.
 */
@Component
public class ServicingLedger {

    private final DisbursementRepository disbursements;
    private final RepaymentRepository repayments;

    public ServicingLedger(DisbursementRepository disbursements, RepaymentRepository repayments) {
        this.disbursements = disbursements;
        this.repayments = repayments;
    }

    /** The ledger as read: outstanding principal, the confirmed principal / interest, the state string, the rows. */
    public record State(BigDecimal outstanding, BigDecimal released, BigDecimal confirmedPrincipal,
                        BigDecimal confirmedInterest, List<String> currencies, String rowsKey,
                        List<Disbursement> drawdowns, List<Repayment> repayments) {
    }

    public State read(String applicationReference, String facilityRef) {
        List<Disbursement> ds = disbursements
                .findByApplicationReferenceAndFacilityRefOrderByDrawdownNoAsc(applicationReference, facilityRef);
        List<Repayment> rs = new ArrayList<>(repayments
                .findByApplicationReferenceAndFacilityRefOrderByIdDesc(applicationReference, facilityRef));
        rs.sort(java.util.Comparator.comparing(Repayment::getId));
        BigDecimal released = BigDecimal.ZERO;
        TreeSet<String> ccys = new TreeSet<>();
        StringBuilder key = new StringBuilder("D[");
        List<Disbursement> sorted = new ArrayList<>(ds);
        sorted.sort(java.util.Comparator.comparing(Disbursement::getId));
        for (Disbursement d : sorted) {
            key.append(d.getId()).append(':').append(d.getStatus()).append(',');
            if ("RELEASED".equals(d.getStatus())) {
                released = released.add(d.getAmount() == null ? BigDecimal.ZERO : d.getAmount());
                ccys.add(norm(d.getCurrency()));
            }
        }
        key.append("]R[");
        BigDecimal principal = BigDecimal.ZERO;
        BigDecimal interest = BigDecimal.ZERO;
        for (Repayment r : rs) {
            key.append(r.getId()).append(':').append(r.getStatus()).append(',');
            if ("CONFIRMED".equals(r.getStatus())) {
                principal = principal.add(r.getPrincipalComponent() == null ? BigDecimal.ZERO : r.getPrincipalComponent());
                interest = interest.add(r.getInterestComponent() == null ? BigDecimal.ZERO : r.getInterestComponent());
                ccys.add(norm(r.getCurrency()));
            }
        }
        key.append(']');
        BigDecimal outstanding = released.subtract(principal);
        if (outstanding.signum() < 0) outstanding = BigDecimal.ZERO;
        return new State(outstanding, released, principal, interest, List.copyOf(ccys), key.toString(), ds, rs);
    }

    /** 409 {@code SERVICING_CURRENCY_MIXED} unless every released drawdown and confirmed repayment is in {@code ccy}. */
    public static void requireOneCurrency(State s, String ccy, String facilityRef) {
        String want = norm(ccy);
        List<String> other = s.currencies().stream().filter(c -> !c.equals(want)).toList();
        if (!other.isEmpty()) {
            throw ApiException.conflict("SERVICING_CURRENCY_MIXED: facility " + facilityRef + " is in " + want
                    + " but its ledger holds " + HumanText.list(other) + " rows; nothing is converted, so no schedule or"
                    + " quote can be stated");
        }
    }

    static String norm(String c) {
        return c == null ? "" : c.strip().toUpperCase(Locale.ROOT);
    }
}
