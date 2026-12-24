package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.org.OrgBranches;
import com.helix.common.org.OrgStructurePolicy;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;

/**
 * Org hierarchy I (week U1, lane f): a counterparty's home branch. On create the stated {@code homeBranchCode} must be
 * an ACTIVE BRANCH-level {@code ORG_UNIT}, read STRICTLY from config-service (an outage is 502, nothing written; null is
 * allowed). {@code POST /api/counterparties/{id}/home-branch {branchCode, reason}} moves it to another active branch: a
 * named PERSON holding {@code org-branch-reassign}, with a reason, under {@code KeyedLock("org-branch", <reference>)} as
 * the first statement of its transaction, audited HUMAN with both codes. The RM of record ({@code rmId}) is untouched,
 * and nothing reads a home branch for routing, pools, lists or scope in U1.
 */
@Service
public class HomeBranchService {

    private final ConfigMasterClient config;
    private final CounterpartyRepository counterparties;
    private final ActorDirectory directory;
    private final KeyedLock keyedLock;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public HomeBranchService(ConfigMasterClient config, CounterpartyRepository counterparties, ActorDirectory directory,
                             KeyedLock keyedLock, AuditService audit, PlatformTransactionManager txm) {
        this.config = config;
        this.counterparties = counterparties;
        this.directory = directory;
        this.keyedLock = keyedLock;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    /** The home branch a create may record (null when none is stated); 400 / 502 as {@link OrgBranches#requireBranch}. */
    public String requireBranch(String raw) {
        return OrgBranches.requireBranch("homeBranchCode", raw, this::activeUnit);
    }

    public Map<String, Object> reassign(Long id, Map<String, Object> body, String actor) {
        String who = OrgBranches.person(directory, actor);
        Map<String, Object> b = body == null ? Map.of() : body;
        String reason = OrgBranches.reason(b.get("reason"));
        String target = OrgBranches.requireBranch("branchCode", OrgBranches.target(b.get("branchCode")), this::activeUnit);
        // The lock key is the counterparty's reference, read as a scalar before the transaction (an id names one row).
        String reference = counterparties.findById(id).map(Counterparty::getReference)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
        return tx.execute(s -> {
            keyedLock.lock(OrgBranches.LOCK, reference);   // first statement of the transaction
            Counterparty cp = counterparties.findById(id)
                    .orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
            String previous = cp.getHomeBranchCode();
            if (Objects.equals(previous, target)) {
                throw ApiException.conflict("BRANCH_UNCHANGED: counterparty " + reference + " is already recorded at "
                        + "home branch " + target + "; nothing was written");
            }
            cp.setHomeBranchCode(target);
            counterparties.save(cp);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("previousBranchCode", previous == null ? "" : previous);
            d.put("branchCode", target);
            d.put("reason", reason);
            audit.human(who, "COUNTERPARTY_HOME_BRANCH_REASSIGNED", "Counterparty", reference,
                    "Home branch of " + reference + " reassigned from " + (previous == null ? "none stated" : previous)
                            + " to " + target + " — " + reason, d);
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("id", id);
            out.put("reference", reference);
            out.put("previousBranchCode", previous);
            out.put("branchCode", target);
            out.put("reason", reason);
            out.put("reassignedBy", who);
            return out;
        });
    }

    /** The ACTIVE ORG_UNIT payload for a code, or null; 502 when config cannot be read. */
    private Map<String, Object> activeUnit(String code) {
        ConfigMasterClient.MasterRecordDto r = config.activeStrict(OrgStructurePolicy.UNIT_TYPE, code);
        return r == null ? null : r.payload();
    }
}
