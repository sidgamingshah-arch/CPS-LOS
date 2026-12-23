package com.helix.decision.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.notify.LifecycleNoticeService.Notice;
import com.helix.decision.entity.CollectionsCase;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.Disbursement;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * decision-service's lifecycle notices (Theme J): what each act owes, built from the act's own row and recorded IN
 * THE ACT'S TRANSACTION through helix-common {@link LifecycleNoticeService} — routed and decided from the lifecycle
 * outbox's own enqueue ({@link LifecycleOutbox#enqueueRouted} / {@link LifecycleOutbox#enqueueDecided}, so a person's
 * decision, a committee's and an automated one all notify through the one path), a released disbursement and an
 * approved write-off from their acts.
 *
 * <p>The decided notice states {@code decisionMode} (NULL on a legacy row reads LEGACY_SINGLE_SIGNATORY) and, when the
 * decision carries them, its reason codes — read GENERICALLY (a {@code reasonCodes} property on the decision, or a
 * {@code reasonCodes} entry in its routing basis), so an automated decision that records reasons is stated without
 * this class depending on how it records them. Nothing here reads or writes a figure; a failure to record is logged
 * and never propagated beyond the write itself (the row write is the act's, the delivery is not).</p>
 */
@Component
public class LifecycleNotices {

    private static final Logger log = LoggerFactory.getLogger(LifecycleNotices.class);

    private final ObjectProvider<LifecycleNoticeService> notices;

    public LifecycleNotices(ObjectProvider<LifecycleNoticeService> notices) {
        this.notices = notices;
    }

    /** The event a decided outcome notifies (an AUTO_ prefix, if a mode spells it into the outcome, is read through). */
    static String decidedEvent(String outcome) {
        String o = outcome == null ? "" : outcome.strip().toUpperCase(Locale.ROOT);
        if (o.startsWith("AUTO_")) o = o.substring(5);
        return switch (o) {
            case "APPROVE", "APPROVED" -> "LIFECYCLE_APPROVED";
            case "CONDITIONAL_APPROVE", "CONDITIONALLY_APPROVED", "CONDITIONAL" -> "LIFECYCLE_CONDITIONALLY_APPROVED";
            case "DECLINE", "DECLINED" -> "LIFECYCLE_DECLINED";
            case "REFER", "RETURNED", "RETURN" -> "LIFECYCLE_RETURNED";
            default -> "LIFECYCLE_DECIDED";
        };
    }

    public void routed(CreditDecision d) {
        if (d == null || d.getId() == null) return;
        Map<String, Object> v = base(d);
        v.put("routedBy", text(d.getRoutedBy()));
        v.put("requiredAuthority", text(d.getRequiredAuthority()));
        v.put("addressedRoles", d.getRequiredAuthority() == null ? List.of() : List.of(d.getRequiredAuthority()));
        record(new Notice("LIFECYCLE_ROUTED", "Application", d.getApplicationReference(), "decision:" + d.getId(),
                null, null, people(d.getRoutedBy()), v, "system.decision-service"));
    }

    public void decided(CreditDecision d) {
        if (d == null || d.getId() == null) return;
        Map<String, Object> v = base(d);
        v.put("outcome", text(d.getOutcome()));
        v.put("decidedBy", text(d.getDecidedBy()));
        v.put("deciderRole", text(d.getDeciderRole()));
        v.put("rationale", text(d.getRationale()));
        List<String> conditions = d.getConditions() == null ? List.of() : d.getConditions();
        v.put("conditions", conditions);
        v.put("conditionsText", conditions.isEmpty() ? "none recorded" : String.join("; ", conditions));
        List<String> codes = reasonCodes(d);
        v.put("reasonCodes", codes);
        v.put("reasonCodesText", codes.isEmpty() ? "none recorded" : String.join(", ", codes));
        record(new Notice(decidedEvent(d.getOutcome()), "Application", d.getApplicationReference(),
                "decision:" + d.getId(), null, null, people(d.getRoutedBy(), d.getDecidedBy()), v,
                "system.decision-service"));
    }

    public void disbursed(Disbursement d) {
        if (d == null || d.getId() == null || d.getApplicationReference() == null) return;
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("reference", d.getApplicationReference());
        v.put("disbursementId", String.valueOf(d.getId()));
        v.put("facilityRef", text(d.getFacilityRef()));
        v.put("drawdownNo", String.valueOf(d.getDrawdownNo()));
        v.put("amount", d.getAmount() == null ? "Not stated" : d.getAmount().toPlainString());
        v.put("currency", text(d.getCurrency()));
        v.put("releasedBy", text(d.getReleasedBy()));
        v.put("utilisationRef", text(d.getUtilisationRef()));
        record(new Notice("LIFECYCLE_DISBURSED", "Application", d.getApplicationReference(),
                "disbursement:" + d.getId(), null, null, people(d.getRequestedBy(), d.getReleasedBy()), v,
                "system.decision-service"));
    }

    public void writtenOff(CollectionsCase c) {
        if (c == null || c.getId() == null || c.getApplicationReference() == null) return;
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("reference", c.getApplicationReference());
        v.put("caseId", String.valueOf(c.getId()));
        v.put("facilityRef", text(c.getFacilityRef()));
        v.put("amount", c.getWriteOffAmount() == null ? "Not stated"
                : String.format(Locale.ROOT, "%.2f %s", c.getWriteOffAmount(), text(c.getCurrency())));
        v.put("authority", text(c.getWriteOffAuthority()));
        v.put("decidedBy", text(c.getWriteOffDecidedBy()));
        v.put("proposedBy", text(c.getWriteOffProposedBy()));
        record(new Notice("LIFECYCLE_WRITTEN_OFF", "Application", c.getApplicationReference(),
                "writeoff:" + c.getId(), null, null, people(c.getWriteOffProposedBy(), c.getWriteOffDecidedBy()), v,
                "system.decision-service"));
    }

    /**
     * Theme Q A3: an approved REPAID or SETTLED facility closure (dedupe {@code closure:<id>}). The vars carry no amount,
     * currency or concession figure, so the applicant leg states nothing internal: {@code settlementText} is the
     * customer-safe sentence.
     */
    public void settled(com.helix.decision.entity.FacilityClosure c) {
        if (c == null || c.getId() == null || c.getApplicationReference() == null) return;
        String on = c.getDecidedAt() == null ? "today"
                : c.getDecidedAt().atZone(java.time.ZoneOffset.UTC).toLocalDate().toString();
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("reference", c.getApplicationReference());
        v.put("facilityRef", text(c.getFacilityRef()));
        v.put("closureRef", text(c.getClosureRef()));
        v.put("reason", text(c.getReason()));
        v.put("settlementText", "SETTLED".equals(c.getReason()) ? "settled and closed on " + on
                : "repaid in full and closed on " + on);
        record(new Notice("LIFECYCLE_SETTLED", "Application", c.getApplicationReference(), "closure:" + c.getId(),
                null, null, people(c.getRequestedBy(), c.getDecidedBy()), v, "system.decision-service"));
    }

    private void record(Notice n) {
        LifecycleNoticeService s = notices.getIfAvailable();
        if (s == null) return;
        s.record(n);
    }

    private static Map<String, Object> base(CreditDecision d) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("reference", d.getApplicationReference());
        v.put("decisionId", String.valueOf(d.getId()));
        v.put("counterpartyName", text(d.getCounterpartyName()));
        v.put("amount", String.format(Locale.ROOT, "%.2f", d.getAmount()));
        v.put("currency", text(d.getCurrency()));
        String mode = d.getDecisionMode() == null || d.getDecisionMode().isBlank() ? "LEGACY_SINGLE_SIGNATORY"
                : d.getDecisionMode();
        v.put("decisionMode", mode);
        v.put("decisionModeText", modeText(mode));
        return v;
    }

    static String modeText(String mode) {
        String m = mode.toUpperCase(Locale.ROOT);
        if (m.contains("AUTO")) return "automated decision under a signed policy";
        if (m.contains("COMMITTEE")) return "committee decision";
        if (m.contains("LEGACY")) return "single signatory (legacy record)";
        return "decision by a named person, mode " + mode;
    }

    /**
     * The decision's reason codes, if it carries any: a {@code getReasonCodes()} / {@code getDeclineReasonCodes()}
     * property, or a {@code reasonCodes} entry in the routing basis. Read reflectively so the notice states an
     * automated decision's reasons without depending on the shape another change gives them. Never throws.
     */
    static List<String> reasonCodes(CreditDecision d) {
        LinkedHashSet<String> out = new LinkedHashSet<>();
        for (String getter : List.of("getReasonCodes", "getDeclineReasonCodes")) {
            try {
                Method m = d.getClass().getMethod(getter);
                add(out, m.invoke(d));
            } catch (NoSuchMethodException ignored) {
                // not carried by this build's decision row
            } catch (Exception e) {
                log.debug("reason codes via {} unreadable ({})", getter, e.getMessage());
            }
        }
        Map<String, Object> basis = d.getRoutingBasis();
        if (basis != null) add(out, basis.get("reasonCodes"));
        return new ArrayList<>(out);
    }

    private static void add(LinkedHashSet<String> out, Object v) {
        if (v == null) return;
        if (v instanceof Iterable<?> it) {
            for (Object o : it) {
                if (o instanceof Map<?, ?> m && m.get("code") != null) out.add(String.valueOf(m.get("code")).strip());
                else if (o != null && !String.valueOf(o).isBlank()) out.add(String.valueOf(o).strip());
            }
        } else if (v instanceof String s) {
            for (String p : s.split(",")) if (!p.isBlank()) out.add(p.strip());
        }
    }

    /**
     * The named people of an act, never a marker (COMMITTEE, {@code policy:<code>@<v>}) and never a principal that is a
     * service by its name ({@code apiclient.*} — a channel's API client asking for an instant decision is the automated
     * decision's {@code routedBy} — {@code system.*}, {@code engine.*}): an internal notice is a bank person's. The RM of
     * record is added at delivery ({@link DecisionNoticeEnricher}).
     */
    private static List<String> people(String... names) {
        List<String> out = new ArrayList<>();
        for (String n : names) {
            if (n == null || n.isBlank() || "COMMITTEE".equalsIgnoreCase(n.strip()) || n.strip().startsWith("policy:")) continue;
            if (PrincipalKind.byName(n) == PrincipalKind.SERVICE) continue;
            if (out.stream().noneMatch(x -> x.equalsIgnoreCase(n.strip()))) out.add(n.strip());
        }
        return out;
    }

    private static String text(String s) {
        return s == null || s.isBlank() ? "Not stated" : s;
    }
}
