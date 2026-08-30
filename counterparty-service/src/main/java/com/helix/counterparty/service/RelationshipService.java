package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.notify.NotificationService;
import com.helix.common.util.References;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.InitiationDtos.AssignOwnershipRequest;
import com.helix.counterparty.dto.InitiationDtos.CreateGroupRequest;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.CounterpartyGroup;
import com.helix.counterparty.entity.OwnershipAssignment;
import com.helix.counterparty.repo.CounterpartyGroupRepository;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.OwnershipAssignmentRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * RM ownership (assign/claim subject to acceptance) and borrower groups
 * (creation, tagging, exposure summary) — PRD §1 configurable RM management,
 * automated ownership resolution, group fetching, group exposure summary.
 */
@Service
public class RelationshipService {

    private static final Logger log = LoggerFactory.getLogger(RelationshipService.class);

    private final CounterpartyRepository counterparties;
    private final CounterpartyGroupRepository groups;
    private final OwnershipAssignmentRepository assignments;
    private final AuditService audit;
    private final NotificationService notifications;

    public RelationshipService(CounterpartyRepository counterparties, CounterpartyGroupRepository groups,
                               OwnershipAssignmentRepository assignments, AuditService audit,
                               NotificationService notifications) {
        this.counterparties = counterparties;
        this.groups = groups;
        this.assignments = assignments;
        this.audit = audit;
        this.notifications = notifications;
    }

    /**
     * Fail-soft enqueue for the failure that actually happens in production: the transport cannot
     * deliver. That never reaches this catch — the row is persisted FAILED and the caller's
     * transaction still commits.
     *
     * <p><b>What this does NOT guarantee.</b> {@code enqueue} runs in the CALLER's transaction
     * (propagation REQUIRED — {@code REQUIRES_NEW} is unusable here, it deadlocks the one-connection
     * SQLite pool). So if the enqueue fails at the PERSISTENCE layer, the shared transaction is
     * already marked rollback-only and swallowing the exception here does not save the business
     * operation: the caller still fails at commit. Catching is therefore worth doing — it absorbs
     * template/routing/serialisation faults, which are the plausible ones — but it is not the
     * blanket "a notification can never fail the business op" this comment used to claim.
     */
    private void safeNotify(NotificationService.Enqueue cmd, String actor) {
        try {
            notifications.enqueue(cmd, actor);
        } catch (Exception e) {
            log.warn("notification enqueue failed for {} ({})", cmd.eventType(), e.getMessage());
        }
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }

    // ----------------------------------------------------------- ownership

    /** Assign (push) or claim (pull) ownership — pending until the receiving RM accepts. */
    @Transactional
    public OwnershipAssignment requestOwnership(Long counterpartyId, AssignOwnershipRequest req, String actor) {
        Counterparty cp = cp(counterpartyId);
        OwnershipAssignment a = new OwnershipAssignment();
        a.setCounterpartyId(counterpartyId);
        a.setFromRm(cp.getRmId());
        a.setToRm(req.toRm());
        a.setMode(req.mode() == null ? "ASSIGN" : req.mode().toUpperCase());
        a.setStatus("PENDING");
        a.setRequestedBy(actor);
        a.setNote(req.note());
        OwnershipAssignment saved = assignments.save(a);
        audit.human(actor, "OWNERSHIP_REQUESTED", "Counterparty", cp.getReference(),
                "%s ownership %s -> %s (pending acceptance)".formatted(a.getMode(), a.getFromRm(), a.getToRm()),
                Map.of("mode", a.getMode(), "toRm", a.getToRm()));
        // A REAL notification through the governed path: EMAIL_TEMPLATE for the content,
        // NOTIFICATION_ROUTE for the recipients, the transport router for delivery. This previously
        // stamped an audit line merely NAMING the template and enqueued nothing, so the receiving RM
        // was never actually told a transfer was waiting on their acceptance — which is the only
        // thing that moves this assignment out of PENDING.
        safeNotify(new NotificationService.Enqueue("OWNERSHIP_CLAIM", "OWNERSHIP_CLAIM",
                "Counterparty", cp.getReference(),
                "ownership-claim:" + cp.getReference() + ":" + saved.getId(), cp.getJurisdiction(),
                Map.of("borrower", nz(cp.getLegalName()), "reference", cp.getReference(),
                        "newRm", nz(a.getToRm()), "oldRm", nz(a.getFromRm()), "mode", a.getMode()),
                null), actor);
        return saved;
    }

    @Transactional
    public OwnershipAssignment decideOwnership(Long assignmentId, boolean accept, String actor) {
        OwnershipAssignment a = assignments.findById(assignmentId)
                .orElseThrow(() -> ApiException.notFound("No assignment: " + assignmentId));
        if (!"PENDING".equals(a.getStatus())) {
            throw ApiException.conflict("Assignment already decided");
        }
        if (!a.getToRm().equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy("Only the receiving RM (%s) can accept/reject".formatted(a.getToRm()));
        }
        a.setDecidedAt(Instant.now());
        if (accept) {
            a.setStatus("ACCEPTED");
            Counterparty cp = cp(a.getCounterpartyId());
            cp.setRmId(a.getToRm());
            counterparties.save(cp);
            audit.human(actor, "OWNERSHIP_ACCEPTED", "Counterparty", cp.getReference(),
                    "Ownership reassigned to %s".formatted(a.getToRm()), Map.of("newRm", a.getToRm()));
            safeNotify(new NotificationService.Enqueue("OWNERSHIP_CHANGE", "OWNERSHIP_CHANGE",
                    "Counterparty", cp.getReference(),
                    "ownership-change:" + cp.getReference() + ":" + a.getId(), cp.getJurisdiction(),
                    Map.of("borrower", nz(cp.getLegalName()), "reference", cp.getReference(),
                            "newRm", nz(a.getToRm()), "oldRm", nz(a.getFromRm())), null), actor);
        } else {
            a.setStatus("REJECTED");
            audit.human(actor, "OWNERSHIP_REJECTED", "Counterparty", String.valueOf(a.getCounterpartyId()),
                    "Ownership transfer rejected", Map.of());
        }
        return assignments.save(a);
    }

    @Transactional(readOnly = true)
    public List<OwnershipAssignment> ownershipHistory(Long counterpartyId) {
        return assignments.findByCounterpartyIdOrderByRequestedAtDesc(counterpartyId);
    }

    // --------------------------------------------------------------- groups

    @Transactional
    public CounterpartyGroup createGroup(CreateGroupRequest req, String actor) {
        CounterpartyGroup g = new CounterpartyGroup();
        g.setReference("GRP-" + References.forCounterparty());
        g.setName(req.name());
        g.setGroupRmId(req.groupRmId() == null ? actor : req.groupRmId());
        g.setCountry(req.country());
        g.setMultiCountry(req.multiCountry());
        CounterpartyGroup saved = groups.save(g);
        audit.human(actor, "GROUP_CREATED", "Group", saved.getReference(),
                "Created group %s%s".formatted(saved.getName(), saved.isMultiCountry() ? " (multi-country)" : ""),
                Map.of("groupRm", saved.getGroupRmId()));
        return saved;
    }

    @Transactional
    public Counterparty tagToGroup(Long counterpartyId, Long groupId, String actor) {
        CounterpartyGroup g = groups.findById(groupId).orElseThrow(() -> ApiException.notFound("No group: " + groupId));
        Counterparty cp = cp(counterpartyId);
        cp.setGroupId(groupId);
        Counterparty saved = counterparties.save(cp);
        // Use a mutable map — Map.of rejects null values, but groupRmId is nullable, and
        // String.valueOf(null) writes the literal string "null" into the audit detail.
        java.util.Map<String, Object> taggedDetail = new java.util.LinkedHashMap<>();
        taggedDetail.put("groupId", groupId);
        taggedDetail.put("groupRm", g.getGroupRmId());
        audit.human(actor, "GROUP_TAGGED", "Counterparty", cp.getReference(),
                "Tagged to group %s; group RM %s".formatted(g.getName(), g.getGroupRmId()),
                taggedDetail);
        return saved;
    }

    @Transactional(readOnly = true)
    public Map<String, Object> groupExposureSummary(Long groupId) {
        CounterpartyGroup g = groups.findById(groupId).orElseThrow(() -> ApiException.notFound("No group: " + groupId));
        List<Counterparty> members = counterparties.findByGroupId(groupId);
        long withAdverse = members.stream().filter(Counterparty::isAdverseMedia).count();
        long obligors = members.stream().filter(m -> "OBLIGOR".equals(m.getRecordType())).count();
        // The nested "group" payload must match the wire shape that downstream services
        // deserialise into CounterpartyGroupDto(id, reference, name, groupRmId, country,
        // multiCountry) — see decision-service UpstreamClient. Use a LinkedHashMap so we
        // can carry null values (Map.of rejects nulls) when an optional field isn't set.
        java.util.Map<String, Object> groupPayload = new java.util.LinkedHashMap<>();
        groupPayload.put("id", g.getId());
        groupPayload.put("reference", g.getReference());
        groupPayload.put("name", g.getName());
        groupPayload.put("groupRmId", g.getGroupRmId());
        groupPayload.put("country", g.getCountry());
        groupPayload.put("multiCountry", g.isMultiCountry());

        java.util.List<java.util.Map<String, Object>> memberList = members.stream()
                .map(m -> {
                    java.util.Map<String, Object> mm = new java.util.LinkedHashMap<>();
                    mm.put("reference", m.getReference());
                    mm.put("name", m.getLegalName());
                    mm.put("recordType", m.getRecordType());
                    mm.put("segment", m.getSegment());
                    mm.put("rm", m.getRmId());
                    return mm;
                }).toList();

        java.util.Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("group", groupPayload);
        out.put("memberCount", members.size());
        out.put("obligorCount", obligors);
        out.put("members", memberList);
        out.put("riskFlags", Map.of("adverseMediaMembers", withAdverse));
        return out;
    }

    private Counterparty cp(Long id) {
        return counterparties.findById(id).orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
    }
}
