package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.org.OrgBranches;
import com.helix.common.org.OrgStructurePolicy;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.client.OriginationMasterClient.MasterRecordDto;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;

/**
 * Org hierarchy I (week U1, lane f): a deal's branch. On create the stated {@code branchCode} must be an ACTIVE
 * BRANCH-level {@code ORG_UNIT}, read STRICTLY from config-service (an outage is 502, nothing written; null is allowed).
 * {@code POST /api/applications/{ref}/branch {branchCode, reason}} moves it to another active branch: a named PERSON
 * holding {@code org-branch-reassign}, with a reason, under {@code KeyedLock("org-branch", ref)} as the first statement
 * of its transaction, audited HUMAN with both codes. The RM of record and the deal's status are untouched, and nothing
 * reads a branch for routing, pools, lists or scope in U1.
 */
@Service
public class ApplicationBranchService {

    private final OriginationMasterClient masters;
    private final LoanApplicationRepository applications;
    private final ActorDirectory directory;
    private final KeyedLock keyedLock;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public ApplicationBranchService(OriginationMasterClient masters, LoanApplicationRepository applications,
                                    ActorDirectory directory, KeyedLock keyedLock, AuditService audit,
                                    PlatformTransactionManager txm) {
        this.masters = masters;
        this.applications = applications;
        this.directory = directory;
        this.keyedLock = keyedLock;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    /** The branch code a create may record (null when none is stated); 400 / 502 as {@link OrgBranches#requireBranch}. */
    public String requireBranch(String raw) {
        return OrgBranches.requireBranch("branchCode", raw, this::activeUnit);
    }

    public Map<String, Object> reassign(String reference, Map<String, Object> body, String actor) {
        String who = OrgBranches.person(directory, actor);
        Map<String, Object> b = body == null ? Map.of() : body;
        String reason = OrgBranches.reason(b.get("reason"));
        String target = requireBranch(OrgBranches.target(b.get("branchCode")));   // the config read, outside the transaction
        return tx.execute(s -> {
            keyedLock.lock(OrgBranches.LOCK, reference);   // first statement of the transaction
            LoanApplication app = applications.findByReference(reference)
                    .orElseThrow(() -> ApiException.notFound("No application: " + reference));
            String previous = app.getBranchCode();
            if (Objects.equals(previous, target)) {
                throw ApiException.conflict("BRANCH_UNCHANGED: " + reference + " is already recorded at branch " + target
                        + "; nothing was written");
            }
            app.setBranchCode(target);
            applications.save(app);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("previousBranchCode", previous == null ? "" : previous);
            d.put("branchCode", target);
            d.put("reason", reason);
            audit.human(who, "APPLICATION_BRANCH_REASSIGNED", "Application", reference,
                    "Branch of " + reference + " reassigned from " + (previous == null ? "none stated" : previous)
                            + " to " + target + " — " + reason, d);
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("reference", reference);
            out.put("previousBranchCode", previous);
            out.put("branchCode", target);
            out.put("reason", reason);
            out.put("reassignedBy", who);
            return out;
        });
    }

    /** The ACTIVE ORG_UNIT payload for a code (the default line first), or null; 502 when config cannot be read. */
    private Map<String, Object> activeUnit(String code) {
        Map<String, Object> scoped = null;
        for (MasterRecordDto r : masters.listActiveStrict(OrgStructurePolicy.UNIT_TYPE)) {
            if (!code.equals(r.recordKey())) continue;
            if (r.jurisdiction() == null) return r.payload();
            if (scoped == null) scoped = r.payload();
        }
        return scoped;
    }
}
