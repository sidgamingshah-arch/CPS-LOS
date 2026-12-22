package com.helix.origination.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.web.ApiException;
import org.springframework.http.HttpStatus;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;

/**
 * The application status OF RECORD, derived from decision-service's credit-decision history (LIFECYCLE-PLAN
 * §2.2). One pure function, {@link #derive}: the caller supplies the WHOLE history (newest first, as
 * {@code GET /api/decisions/{ref}/history} answers) and a principal-kind resolver; nothing here reads or writes.
 *
 * <p>It reads the whole history for the reason the lock reader does ({@code OriginationService#lockingDecision}):
 * read alone, the latest row lets "re-route, then REFER" talk a standing APPROVE out of existence.</p>
 *
 * <pre>
 * empty                                         -> NO_DECISION (the status is not lifecycle-owned)
 * newest DECIDED APPROVE | CONDITIONAL_APPROVE | DECLINE (binding) anywhere
 *                                               -> APPROVED | CONDITIONALLY_APPROVED | DECLINED; event DECIDED
 *    (a later PENDING re-route or REFER never lifts a binding decision)
 * else latest row PENDING_APPROVAL              -> PENDING_APPROVAL; event ROUTED
 * else latest row DECIDED REFER                 -> RETURNED; event DECIDED
 * a row whose status / outcome is not known     -> 409 UNRECOGNISED_DECISION (fail closed)
 * binding basis: decidedBy must resolve HUMAN, or be COMMITTEE on a committee row (the marker on any other row
 *    is not a person), or be policy:<code>@<version> on an AUTOMATED DECLINE row (BDB H.3) -> else 409
 *    DECIDER_NOT_HUMAN;
 *    a directory that cannot answer -> 502 LIFECYCLE_UNVERIFIABLE
 * an AUTOMATED DECLINE a later row names in supersedesDecisionId (BDB H.4 override / appeal) -> skipped: it is
 *    no longer binding, and the human route above it is the decision of record
 * </pre>
 */
public final class StatusOfRecord {

    private StatusOfRecord() {
    }

    /** The statuses the lifecycle owns: no caller may type them (LIFECYCLE-PLAN §1 goal 1). */
    public static final Set<String> LIFECYCLE_OWNED = Set.of("PENDING_APPROVAL", "APPROVED",
            "CONDITIONALLY_APPROVED", "DECLINED", "RETURNED");

    /** The binding statuses (a named human's decision of record). */
    public static final Set<String> BINDING = Set.of("APPROVED", "CONDITIONALLY_APPROVED", "DECLINED");

    /** The rule {@link #derive} applies, stated once for the read endpoints. */
    public static final String RULE = "The application status of record is derived from decision-service's whole "
            + "credit-decision history: the newest DECIDED APPROVE / CONDITIONAL_APPROVE / DECLINE anywhere in it "
            + "(a later re-route or REFER never lifts it) gives APPROVED / CONDITIONALLY_APPROVED / DECLINED; else "
            + "the latest row PENDING_APPROVAL gives PENDING_APPROVAL; else the latest DECIDED REFER gives RETURNED. "
            + "A binding decision must be decided by a person (or a convened committee). An empty history leaves "
            + "the status to origination's own acts. No caller types a lifecycle-owned status.";

    public enum Kind { NO_DECISION, DERIVED }

    /** One history row, as much of it as the derivation reads. */
    public record Row(Long id, String status, String outcome, String routedBy, String decidedBy,
                      String decisionMode, boolean committeeMode, Object createdAt, Object decidedAt,
                      String decidedByPolicy, String authorisedBy, Long supersedesDecisionId) {

        /** "PENDING_APPROVAL" / "DECIDED, APPROVE" — the label the lock texts use. */
        public String label() {
            return status + (outcome == null ? "" : ", " + outcome);
        }

        static Row of(Map<?, ?> d) {
            Object rawId = d.get("id");
            Long id = rawId instanceof Number n ? n.longValue() : parseLong(rawId);
            return new Row(id, str(d.get("status")), upper(d.get("outcome")), str(d.get("routedBy")),
                    str(d.get("decidedBy")), str(d.get("decisionMode")), Boolean.TRUE.equals(d.get("committeeMode")),
                    d.get("createdAt"), d.get("decidedAt"), str(d.get("decidedByPolicy")), str(d.get("authorisedBy")),
                    d.get("supersedesDecisionId") instanceof Number s ? s.longValue() : parseLong(d.get("supersedesDecisionId")));
        }
    }

    /**
     * The derivation: {@code status} is the status of record (null for {@link Kind#NO_DECISION}), {@code basis}
     * the row it rests on, {@code expectedEvent} the event that row supports (ROUTED / DECIDED), {@code rows}
     * the whole history parsed.
     */
    public record Derivation(Kind kind, String status, Row basis, String expectedEvent, List<Row> rows,
                             Set<Long> superseded) {

        /** BDB H.4: whether {@code decisionId} is an AUTOMATED decline a person's override / appeal superseded. */
        public boolean isSuperseded(Long decisionId) {
            return decisionId != null && superseded != null && superseded.contains(decisionId);
        }

        public Row find(Long id) {
            if (id == null) return null;
            for (Row r : rows) {
                if (id.equals(r.id())) return r;
            }
            return null;
        }

        /** "#12 (PENDING_APPROVAL), whose event is ROUTED" — for refusal texts. */
        public String describe() {
            return kind == Kind.NO_DECISION ? "no credit decision of record"
                    : "#" + basis.id() + " (" + basis.label() + "), whose event is " + expectedEvent;
        }

        /** The named actor the derived status is attributed to: routedBy for a route, decidedBy otherwise. */
        public String attributedTo() {
            if (basis == null) return null;
            return "PENDING_APPROVAL".equals(status) ? basis.routedBy() : basis.decidedBy();
        }
    }

    /**
     * Derive the status of record.
     *
     * @param history the whole history, newest first (the elements are the JSON objects decision-service answers)
     * @param kindOf  resolves a decider's {@link PrincipalKind}; it may return null or throw when the directory
     *                cannot answer — both are a 502 LIFECYCLE_UNVERIFIABLE (never read as HUMAN)
     */
    public static Derivation derive(List<?> history, Function<String, PrincipalKind> kindOf) {
        List<Row> rows = new ArrayList<>();
        for (int i = 0; i < history.size(); i++) {
            if (!(history.get(i) instanceof Map<?, ?> d)) {
                throw unverifiable("decision history row " + i + " is not an object");
            }
            Row r = Row.of(d);
            if (r.id() == null) {
                throw unverifiable("decision history row " + i + " carries no id");
            }
            rows.add(r);
        }
        // BDB H.4: an AUTOMATED decline a later row supersedes (a person's override / appeal of it, routed through
        // the ordinary path) is no longer binding — the human route above it is the decision of record. Only an
        // automated decline can be superseded; a person's binding decision is never lifted this way.
        java.util.Set<Long> superseded = new java.util.HashSet<>();
        for (Row r : rows) {
            if (r.supersedesDecisionId() == null) continue;
            for (Row x : rows) {
                // BDB week 3: an AUTOMATED approval a person's override superseded is lifted the same way.
                if (r.supersedesDecisionId().equals(x.id()) && "AUTOMATED".equalsIgnoreCase(x.decisionMode())
                        && ("DECLINE".equals(x.outcome()) || "APPROVE".equals(x.outcome())
                        || "CONDITIONAL_APPROVE".equals(x.outcome()))) {
                    superseded.add(x.id());
                }
            }
        }
        superseded = java.util.Set.copyOf(superseded);
        if (rows.isEmpty()) {
            return new Derivation(Kind.NO_DECISION, null, null, null, List.copyOf(rows), superseded);
        }
        for (Row r : rows) {
            if ("PENDING_APPROVAL".equals(r.status())) {
                continue;   // the latest, or orphaned beneath a re-route: never binding
            }
            if (superseded.contains(r.id())) {
                continue;   // an automated decline a person's override / appeal superseded
            }
            if (!"DECIDED".equals(r.status())) {
                throw unrecognised(r);
            }
            String o = r.outcome() == null ? "" : r.outcome();
            switch (o) {
                case "REFER":
                    continue;   // a send-back: look beneath it for a binding decision it cannot lift
                case "APPROVE", "CONDITIONAL_APPROVE", "DECLINE": {
                    assertDecidedByAPerson(r, kindOf);
                    String status = switch (o) {
                        case "APPROVE" -> "APPROVED";
                        case "CONDITIONAL_APPROVE" -> "CONDITIONALLY_APPROVED";
                        default -> "DECLINED";
                    };
                    return new Derivation(Kind.DERIVED, status, r, "DECIDED", List.copyOf(rows), superseded);
                }
                default:
                    throw unrecognised(r);
            }
        }
        Row latest = rows.get(0);
        if ("PENDING_APPROVAL".equals(latest.status())) {
            return new Derivation(Kind.DERIVED, "PENDING_APPROVAL", latest, "ROUTED", List.copyOf(rows), superseded);
        }
        // Only REFER rows (and orphaned PENDING rows beneath them) remain, and the latest is a REFER.
        return new Derivation(Kind.DERIVED, "RETURNED", latest, "DECIDED", List.copyOf(rows), superseded);
    }

    /** The number of distinct names in a comma-separated {@code authorisedBy} (case-insensitive). */
    static int distinctPeople(String authorisedBy) {
        if (authorisedBy == null) return 0;
        java.util.Set<String> s = new java.util.HashSet<>();
        for (String p : authorisedBy.split(",")) {
            String t = p.strip().toLowerCase(java.util.Locale.ROOT);
            if (!t.isEmpty()) s.add(t);
        }
        return s.size();
    }

    private static void assertDecidedByAPerson(Row r, Function<String, PrincipalKind> kindOf) {
        String by = r.decidedBy();
        // BDB H.3: an AUTOMATED row is decided by a dual-signed policy, named "policy:<code>@<version>" — its
        // signers are the persons it is attributed to. Accepted for a DECLINE only (automated approvals are not
        // enabled); the "policy:" marker on any other row names no person and is refused.
        boolean automatedRow = "AUTOMATED".equalsIgnoreCase(r.decisionMode());
        boolean policyMarker = by != null && by.startsWith("policy:") && by.length() > "policy:".length();
        if (automatedRow || policyMarker) {
            // ...and only with the policy it names and the persons who signed it stated on the row itself.
            if (automatedRow && policyMarker && "DECLINE".equals(r.outcome())
                    && r.decidedByPolicy() != null && !r.decidedByPolicy().isBlank()
                    && r.authorisedBy() != null && !r.authorisedBy().isBlank()) return;
            // BDB week 3: an AUTOMATED APPROVE / CONDITIONAL_APPROVE only with all three — the policy marker, the policy
            // it names and authorisedBy naming TWO DISTINCT people (the pack's signers).
            if (automatedRow && policyMarker
                    && ("APPROVE".equals(r.outcome()) || "CONDITIONAL_APPROVE".equals(r.outcome()))
                    && r.decidedByPolicy() != null && !r.decidedByPolicy().isBlank()
                    && distinctPeople(r.authorisedBy()) >= 2) return;
            throw ApiException.conflict(("DECIDER_NOT_HUMAN: credit decision #%s (%s) is %s by '%s' — only an "
                    + "AUTOMATED decision decided by a signed policy ('policy:<code>@<version>', with the policy and"
                    + " its signers stated; an approval needs two distinct signers) is accepted without a "
                    + "person, so the status is not moved").formatted(r.id(), r.label(),
                    automatedRow ? "AUTOMATED" : "not automated", by));
        }
        boolean committeeRow = "COMMITTEE".equalsIgnoreCase(r.decisionMode()) || r.committeeMode();
        if ("COMMITTEE".equals(by)) {
            if (committeeRow) {
                return;   // the convened committee's finalisation marker; its members' votes are the human acts
            }
            // The marker names no person: on a row that is not a committee decision it attributes the binding
            // status to nobody (never resolved through the directory, which would read an unknown name HUMAN).
            throw ApiException.conflict(("DECIDER_NOT_HUMAN: credit decision #%s (%s) records the committee "
                    + "finalisation marker 'COMMITTEE' as its decider, but it is not a committee decision "
                    + "(decisionMode %s) — the binding status it would give cannot be attributed to a person, so "
                    + "the status is not moved").formatted(r.id(), r.label(),
                    r.decisionMode() == null ? "not stated" : r.decisionMode()));
        }
        if (by == null || by.isBlank()) {
            throw ApiException.conflict(("DECIDER_NOT_HUMAN: credit decision #%s (%s) records no decider, so the "
                    + "binding status it would give cannot be attributed to a person — the status is not moved")
                    .formatted(r.id(), r.label()));
        }
        PrincipalKind kind;
        try {
            kind = kindOf.apply(by);
        } catch (RuntimeException e) {
            throw unverifiable("the principal kind of decider '" + by + "' cannot be resolved ("
                    + com.helix.common.web.UpstreamErrors.reason(e) + ")");
        }
        if (kind == null) {
            throw unverifiable("the actor directory cannot say whether decider '" + by + "' is a person");
        }
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.conflict(("DECIDER_NOT_HUMAN: credit decision #%s (%s) was decided by '%s', a %s "
                    + "principal — a binding credit decision is a person's act, so the status it would give is not "
                    + "derived from it").formatted(r.id(), r.label(), by, kind));
        }
    }

    private static ApiException unrecognised(Row r) {
        return ApiException.conflict(("UNRECOGNISED_DECISION: credit decision #%s has status %s%s, which the "
                + "lifecycle derivation does not recognise — the status is not moved (fail closed)")
                .formatted(r.id(), r.status(), r.outcome() == null ? "" : " and outcome " + r.outcome()));
    }

    static ApiException unverifiable(String why) {
        return new ApiException(HttpStatus.BAD_GATEWAY,
                "LIFECYCLE_UNVERIFIABLE: the decision of record cannot be established (" + why
                        + ") — the status is not moved");
    }

    static Long parseLong(Object o) {
        if (o == null) return null;
        if (o instanceof Number n) {
            double v = n.doubleValue();
            return v == Math.rint(v) ? n.longValue() : null;
        }
        String s = String.valueOf(o).strip();
        if (!s.matches("-?\\d{1,18}")) return null;
        return Long.parseLong(s);
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    private static String upper(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).strip();
        return s.isEmpty() || "null".equals(s) ? null : s.toUpperCase(Locale.ROOT);
    }
}
