package com.helix.risk.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.risk.entity.PricingException;
import com.helix.risk.entity.PricingResult;
import com.helix.risk.repo.PricingExceptionRepository;
import com.helix.risk.repo.PricingResultRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * PRICING ACCEPTED — a named person accepts the deal's price of record (owner decision D-L2 (d), 2026-12-03).
 *
 * <p>The price of record is the deterministic engine's latest {@link PricingResult} for the deal (the row
 * {@code GET /api/risk/{ref}} serves as {@code pricing}). Nothing a human does can move it; what was missing was a
 * recorded person's act that the workflow's PRICING stage could close on. This is that act, and it is ONLY a
 * record: {@code acceptedBy} / {@code acceptedAt} are written on the row, every figure stays byte-identical.</p>
 *
 * <h2>Rules, in order</h2>
 * <ol>
 *   <li>A named X-Actor (400 otherwise; the controller enforces it — no default name stands in for a person).</li>
 *   <li>Person-only: a SERVICE principal ({@code system.*} / {@code engine.*} or a declared service) or an AI agent is
 *       403 {@code forbiddenAutonomy} naming its kind, whatever roles it holds.</li>
 *   <li>Role gate {@link ProtectedAction#PRICING_ACCEPT} (RM or CREDIT_OFFICER; an ACTION_ROLE record may remap it),
 *       HARD and fail-closed by default.</li>
 *   <li>Inside one short transaction: no pricing is 409 {@code NO_PRICING_OF_RECORD}; a stated {@code pricingId} that
 *       is no longer the price of record is 409 {@code PRICING_SUPERSEDED}; an already-accepted row is 409
 *       {@code PRICING_ALREADY_ACCEPTED}; a concession still PENDING_L1 / PENDING_L2 on the deal is 409
 *       {@code PRICING_EXCEPTION_PENDING} (a concession records no pricing row, so the guard is per deal — the
 *       conservative reading).</li>
 * </ol>
 *
 * <p>The directory reads (kind, roles) can reach config-service, so they run BEFORE the transaction: the single
 * SQLite connection is never held across an HTTP call. The act is stamped {@code audit.human("PRICING_ACCEPTED")}
 * on the deal's Application subject.</p>
 */
@Service
public class PricingAcceptanceService {

    static final Set<String> PENDING = Set.of("PENDING_L1", "PENDING_L2");

    private final PricingResultRepository pricingResults;
    private final PricingExceptionRepository exceptions;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public PricingAcceptanceService(PricingResultRepository pricingResults, PricingExceptionRepository exceptions,
                                    ActorDirectory directory, AuditService audit, PlatformTransactionManager txManager) {
        this.pricingResults = pricingResults;
        this.exceptions = exceptions;
        this.directory = directory;
        this.audit = audit;
        this.tx = new TransactionTemplate(txManager);
    }

    /**
     * Accept the current price of record of {@code reference} as {@code actor}.
     *
     * @param pricingId the pricing row the person was shown (optional): when stated, it must still be the price of
     *                  record, so nobody accepts a figure a re-price replaced while they were reading it
     */
    public PricingResult accept(String reference, Long pricingId, String actor) {
        requirePerson(actor);
        directory.require(actor, ProtectedAction.PRICING_ACCEPT);
        PricingResult saved = tx.execute(status -> acceptInTx(reference, pricingId, actor));
        return saved;
    }

    private void requirePerson(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        PrincipalKind kind = byName != null ? byName : directory.principalKind(actor);   // fail-closed outage: 403
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: accepting the price of record is a"
                    + " named person's act (ACTOR_ROLE principal kind / AI_AGENT role / system name rule), whatever"
                    + " roles it holds").formatted(actor, kind));
        }
    }

    private PricingResult acceptInTx(String reference, Long pricingId, String actor) {
        PricingResult p = pricingResults.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElseThrow(() -> ApiException.conflict("NO_PRICING_OF_RECORD: " + reference + " has no price of"
                        + " record to accept — price the deal first (POST /api/risk/" + reference + "/pricing)"));
        if (pricingId != null && !pricingId.equals(p.getId())) {
            throw ApiException.conflict("PRICING_SUPERSEDED: pricing #" + pricingId + " is no longer the price of"
                    + " record of " + reference + "; #" + p.getId() + " (struck " + p.getCreatedAt() + ") is. Review"
                    + " the current price before accepting it");
        }
        if (p.isAccepted()) {
            throw ApiException.conflict("PRICING_ALREADY_ACCEPTED: pricing #" + p.getId() + " of " + reference
                    + " was accepted by " + p.getAcceptedBy() + " at " + p.getAcceptedAt() + "; an acceptance is"
                    + " recorded once per price of record (a re-price strikes a new, unaccepted one)");
        }
        List<PricingException> pending = exceptions.findByApplicationReferenceOrderByIdDesc(reference).stream()
                .filter(e -> PENDING.contains(e.getStatus())).toList();
        if (!pending.isEmpty()) {
            List<String> named = pending.stream().map(e -> "#" + e.getId() + " (" + e.getStatus() + ", "
                    + Math.round(e.getConcessionBps()) + " bps, proposed by " + e.getProposedBy() + ")").toList();
            throw ApiException.conflict("PRICING_EXCEPTION_PENDING: " + reference + " has a concession still awaiting"
                    + " its approvers — " + HumanText.list(named) + ". The price of record is accepted once every"
                    + " concession on the deal is approved or rejected");
        }
        // Only the two acceptance columns are written (a targeted UPDATE guarded on accepted_by IS NULL): no figure
        // column — nor the breakdown / detail JSON — is rewritten, so the price of record stays byte-identical.
        Long id = p.getId();
        if (pricingResults.markAccepted(id, actor, Instant.now()) != 1) {
            PricingResult now = pricingResults.findById(id).orElse(p);
            throw ApiException.conflict("PRICING_ALREADY_ACCEPTED: pricing #" + id + " of " + reference
                    + " was accepted by " + now.getAcceptedBy() + " at " + now.getAcceptedAt() + " while this"
                    + " acceptance was being recorded");
        }
        PricingResult saved = pricingResults.findById(id).orElseThrow();
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("pricingId", saved.getId());
        detail.put("recommendedRate", saved.getRecommendedRate());
        detail.put("raroc", saved.getRaroc());
        detail.put("hurdleRaroc", saved.getHurdleRaroc());
        detail.put("belowHurdle", saved.isBelowHurdle());
        detail.put("pricedAt", String.valueOf(saved.getCreatedAt()));
        audit.human(actor, "PRICING_ACCEPTED", "Application", reference,
                "Accepted pricing #%d as the price of record: rate %.2f%%, RAROC %.1f%% vs hurdle %.1f%%%s (no figure changed)"
                        .formatted(saved.getId(), saved.getRecommendedRate() * 100, saved.getRaroc() * 100,
                                saved.getHurdleRaroc() * 100, saved.isBelowHurdle() ? ", below hurdle" : ""),
                detail);
        return saved;
    }
}
