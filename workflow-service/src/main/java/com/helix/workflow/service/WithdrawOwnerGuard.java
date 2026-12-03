package com.helix.workflow.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.workflow.client.CounterpartyEvidenceClient;
import com.helix.workflow.client.SpreadMakerClient;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Locale;
import java.util.Set;
import java.util.TreeSet;

/**
 * Who may WITHDRAW a deal's workflow (the Workflow Tracker's process-level "Withdraw case",
 * {@code POST /api/workflow/instances/{ref}/withdraw}) — the owner decision of 2026-12-03: the same owner-only rule
 * as the deal withdrawal (origination {@code ApplicationLifecycleService.requireOwner}, decided 2026-12-02).
 *
 * <p>{@code helix.workflow.withdraw.owner-only} (default TRUE): the withdrawer must be the deal's owning RM, or hold
 * one of {@code helix.workflow.withdraw.override-roles} (default none). A workflow instance carries no RM of its own,
 * and neither does the application: the owner is counterparty-service's RM of record ({@code rmId}) for the
 * application's counterparty ({@code counterpartyId} on origination's {@code GET /api/applications/{ref}}). It moves
 * only on an accepted ownership transfer, so when the owner is unavailable or has left, an RM head REASSIGNS the
 * counterparty and the new owner withdraws — the rule is never widened instead.</p>
 *
 * <p><b>No HTTP call inside a transaction.</b> {@link #require} reads origination and counterparty-service and must
 * be called OUTSIDE the engine's write transaction (the single SQLite connection is never held across it); the
 * engine calls it after its own cheap checks and before it opens the transaction.</p>
 *
 * <p>Failure directions, as origination's: origination or counterparty-service unreadable is a 502 (fail CLOSED,
 * nothing is written); a deal origination does not hold, or a counterparty counterparty-service does not hold, is a
 * 404; a counterparty that records no owning RM is a 403 saying an RM head assigns one first; anyone else than the
 * owner is a 403 ({@code forbiddenAutonomy}) naming the owner and the REASSIGN remedy.</p>
 */
@Component
public class WithdrawOwnerGuard {

    /** How the withdrawer was admitted, recorded on the trail ({@code withdrawAuthority}). */
    public enum Basis {
        /** The withdrawer is the counterparty's RM of record. */
        OWNER,
        /** The withdrawer holds one of {@code helix.workflow.withdraw.override-roles}. */
        OVERRIDE_ROLE,
        /** {@code helix.workflow.withdraw.owner-only} is off: any WORKFLOW_ADVANCE holder (the rule before 2026-12-03). */
        WORKFLOW_ADVANCE
    }

    /** The guard's answer: the basis and, when the owner was read, the owning RM at the time of the withdrawal. */
    public record Verdict(Basis basis, String owner) {
    }

    private final boolean ownerOnly;
    /** Upper-cased, sorted; empty is the owner decision (nobody withdraws a deal they do not own). */
    private final Set<String> overrideRoles;
    private final SpreadMakerClient origination;
    private final CounterpartyEvidenceClient counterparties;
    private final ActorDirectory directory;

    public WithdrawOwnerGuard(@Value("${helix.workflow.withdraw.owner-only:true}") boolean ownerOnly,
                              @Value("${helix.workflow.withdraw.override-roles:}") String overrideRoles,
                              SpreadMakerClient origination, CounterpartyEvidenceClient counterparties,
                              @Autowired(required = false) ActorDirectory directory) {
        this.ownerOnly = ownerOnly;
        Set<String> wo = new TreeSet<>();
        for (String s : (overrideRoles == null ? "" : overrideRoles).split(",")) {
            if (!s.isBlank()) wo.add(s.strip().toUpperCase(Locale.ROOT));
        }
        this.overrideRoles = Set.copyOf(wo);
        this.origination = origination;
        this.counterparties = counterparties;
        this.directory = directory;
    }

    public boolean ownerOnly() {
        return ownerOnly;
    }

    /**
     * The owner rule for {@code actor}'s withdrawal of deal {@code ref}'s workflow. Call it OUTSIDE any transaction,
     * after the named-actor, principal-kind, role and ACTIVE checks (so a refusal those already decide never costs a
     * read). Returns how the actor was admitted; throws the refusal otherwise.
     */
    public Verdict require(String ref, String actor) {
        if (!ownerOnly) return new Verdict(Basis.WORKFLOW_ADVANCE, null);
        if (!overrideRoles.isEmpty()) {
            Set<String> held = rolesOf(actor);   // a fail-closed outage throws its 403 here
            if (held == null) {
                throw ApiException.forbiddenAutonomy(("the roles of '%s' cannot be read (the actor directory cannot "
                        + "answer), so whether it may withdraw deal %s's workflow (owner-only) cannot be established")
                        .formatted(actor, ref));
            }
            if (held.stream().anyMatch(overrideRoles::contains)) return new Verdict(Basis.OVERRIDE_ROLE, null);
        }
        String refused = ", so the owning RM of deal %s cannot be established — the workflow withdrawal is refused "
                + "(owner-only)";
        JsonNode app = origination.application(ref, refused.formatted(ref));
        if (app == null) {
            throw ApiException.notFound(("origination-service holds no application %s, so its owning RM cannot be "
                    + "established — the workflow withdrawal is refused (owner-only)").formatted(ref));
        }
        Long counterpartyId = idOf(app.path("counterpartyId"));
        if (counterpartyId == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, ("origination-service answered application %s with no "
                    + "counterpartyId" + refused).formatted(ref, ref));
        }
        JsonNode cp = counterparties.counterparty(counterpartyId, refused.formatted(ref));
        if (cp == null) {
            throw ApiException.notFound(("counterparty-service holds no counterparty #%s (deal %s), so its owning RM "
                    + "cannot be established — the workflow withdrawal is refused (owner-only)")
                    .formatted(counterpartyId, ref));
        }
        JsonNode rm = cp.path("rmId");
        String owner = rm.isMissingNode() || rm.isNull() ? null : rm.asText().strip();
        String others = overrideRoles.isEmpty() ? ""
                : ", or a holder of " + HumanText.list(new ArrayList<>(overrideRoles));
        if (owner == null || owner.isEmpty()) {
            throw ApiException.forbiddenAutonomy(("deal %s's counterparty records no owning RM, so nobody may withdraw "
                    + "its workflow as its owner (owner-only)%s; an RM head assigns the counterparty an owner first "
                    + "(ownership REASSIGN)").formatted(ref, others.isEmpty() ? "" : " — only" + others.substring(4)));
        }
        if (!owner.equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy(("deal %s is owned by RM '%s': only its owning RM%s may withdraw its "
                    + "workflow (owner-only), and '%s' is not; if %s is unavailable or has left, an RM head reassigns "
                    + "the counterparty (ownership REASSIGN) and the new owner withdraws").formatted(ref, owner, others,
                    actor, owner));
        }
        return new Verdict(Basis.OWNER, owner);
    }

    /** An integral id (a JSON number, or a number in a string), else null. */
    private static Long idOf(JsonNode n) {
        if (n == null) return null;
        if (n.isIntegralNumber()) return n.asLong();
        if (n.isTextual()) {
            try {
                return Long.parseLong(n.asText().strip());
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return null;
    }

    /** The actor's roles: the engine's pin when one is in force (read before any transaction), else the directory. */
    private Set<String> rolesOf(String actor) {
        DirectoryPin.Pin pin = DirectoryPin.forActor(actor);
        if (pin != null && pin.roles() != null) return pin.roles().get();
        return directory == null ? null : directory.rolesFor(actor);
    }
}
