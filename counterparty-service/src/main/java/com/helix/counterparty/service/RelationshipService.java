package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.notify.NotificationService;
import com.helix.common.util.References;
import com.helix.common.web.ApiException;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.HumanText;
import com.helix.counterparty.dto.InitiationDtos.AssignOwnershipRequest;
import com.helix.counterparty.dto.InitiationDtos.BatchDecisionResult;
import com.helix.counterparty.dto.InitiationDtos.BookReassignResult;
import com.helix.counterparty.dto.InitiationDtos.PendingTransferView;
import com.helix.counterparty.dto.InitiationDtos.ReassignBookRequest;
import com.helix.counterparty.dto.InitiationDtos.CreateGroupRequest;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.CounterpartyGroup;
import com.helix.counterparty.entity.OwnershipAssignment;
import com.helix.counterparty.repo.CounterpartyGroupRepository;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.OwnershipAssignmentRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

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
    private final ActorDirectory directory;
    /**
     * G1: serialises every ownership transfer (request, decide, book reassignment, batch decide) in the database on
     * PostgreSQL, as SQLite's single connection did — "one PENDING transfer per counterparty" and "rmId moves only on
     * an ACCEPTED transfer" are check-then-act. A no-op on SQLite. The partial unique index
     * uq_ownership_one_pending is the database backstop.
     */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private void lockOwnership() {
        if (keyedLock != null) keyedLock.lock("counterparty-ownership", "all");
    }

    /** {@code helix.counterparty.ownership.reassign-roles} (default RM_HEAD): who may reassign ownership and decide
     *  a claim in place of the owning RM. */
    private final Set<String> reassignRoles;

    public RelationshipService(CounterpartyRepository counterparties, CounterpartyGroupRepository groups,
                               OwnershipAssignmentRepository assignments, AuditService audit,
                               NotificationService notifications, ActorDirectory directory,
                               @Value("${helix.counterparty.ownership.reassign-roles:RM_HEAD}") String reassignRoles) {
        this.counterparties = counterparties;
        this.groups = groups;
        this.assignments = assignments;
        this.audit = audit;
        this.notifications = notifications;
        this.directory = directory;
        java.util.TreeSet<String> r = new java.util.TreeSet<>();
        for (String x : reassignRoles.split(",")) if (!x.isBlank()) r.add(x.strip().toUpperCase(java.util.Locale.ROOT));
        this.reassignRoles = java.util.Collections.unmodifiableSet(r);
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
    //
    // RM ownership of a counterparty is who the platform treats as the deal's own RM — today, the only person who may
    // withdraw its applications (origination's owner-only withdrawal). It moves only on an ACCEPTED transfer, and no
    // transfer is decided by the person who asked for it:
    //   ASSIGN   — the owning RM hands it over; the receiving RM accepts.
    //   CLAIM    — an RM asks to take it over; the owning RM, or an RM head, accepts — never the claimer.
    //   REASSIGN — an RM head moves it because the owner is unavailable or has left (a reason is required); the
    //              receiving RM accepts, so the head may not name themself. It supersedes any pending transfer.
    // A book reassignment is REASSIGN for every counterparty an RM owns, as one batch the receiving RM can accept at
    // once. Each mode refuses a non-person principal (system, service, AI agent) on either side.

    public static final String MODE_ASSIGN = "ASSIGN";
    public static final String MODE_CLAIM = "CLAIM";
    public static final String MODE_REASSIGN = "REASSIGN";
    public static final List<String> REASSIGN_REASONS =
            List.of("RM_UNAVAILABLE", "RM_LEFT_ORGANISATION", "PORTFOLIO_REBALANCE");
    static final String PENDING = "PENDING";
    static final String SUPERSEDED = "SUPERSEDED";

    /** Assign, claim or reassign one counterparty — pending until the person the mode names accepts it. */
    @Transactional
    public OwnershipAssignment requestOwnership(Long counterpartyId, AssignOwnershipRequest req, String rawActor) {
        lockOwnership();
        String actor = requireActor(rawActor);
        String mode = mode(req.mode());
        Counterparty cp = cp(counterpartyId);
        String owner = blankToNull(cp.getRmId());
        String toRm = req.toRm() == null ? "" : req.toRm().strip();
        requirePerson(actor, "request an ownership transfer");
        requirePerson(toRm, "receive ownership of a counterparty");
        if (owner != null && owner.equalsIgnoreCase(toRm)) {
            throw ApiException.conflict("ALREADY_OWNER: %s already owns %s".formatted(owner, cp.getReference()));
        }
        String reason = null;
        switch (mode) {
            case MODE_ASSIGN -> {
                if (owner == null) {
                    throw ApiException.conflict(("OWNER_NOT_RECORDED: %s records no owning RM, so nobody can hand it "
                            + "over — an RM head reassigns it (REASSIGN)").formatted(cp.getReference()));
                }
                if (!owner.equalsIgnoreCase(actor)) {
                    throw ApiException.forbiddenAutonomy(("only the owning RM (%s) may hand %s over; '%s' may claim it "
                            + "(CLAIM), or an RM head may reassign it (REASSIGN)").formatted(owner, cp.getReference(), actor));
                }
            }
            case MODE_CLAIM -> {
                if (!toRm.equalsIgnoreCase(actor)) {
                    throw ApiException.badRequest(("a claim names its claimer as the receiving RM: '%s' cannot claim %s "
                            + "for '%s'").formatted(actor, cp.getReference(), toRm));
                }
            }
            default -> {   // REASSIGN
                requireReassigner(actor);
                reason = reason(req.reason());
                requireNotSelf(actor, toRm);
                requireRm(toRm);
            }
        }
        List<OwnershipAssignment> open = assignments.findByCounterpartyIdAndStatus(counterpartyId, PENDING);
        if (!open.isEmpty() && !MODE_REASSIGN.equals(mode)) {
            OwnershipAssignment p = open.get(0);
            throw ApiException.conflict(("OWNERSHIP_TRANSFER_PENDING: %s already has a pending %s (%s → %s, #%d); it "
                    + "must be decided first, or an RM head's reassignment replaces it").formatted(cp.getReference(),
                    p.getMode(), nz(p.getFromRm()), p.getToRm(), p.getId()));
        }
        for (OwnershipAssignment p : open) supersede(p, cp, actor, null);
        OwnershipAssignment saved = newTransfer(cp, mode, toRm, actor, req.note(), reason, null);
        notifyPending(cp, saved, actor);
        return saved;
    }

    /** Accept or reject one pending transfer. Who may decide depends on the mode (see the section comment). */
    @Transactional
    public OwnershipAssignment decideOwnership(Long assignmentId, boolean accept, String rawActor) {
        lockOwnership();
        String actor = requireActor(rawActor);
        OwnershipAssignment a = assignments.findById(assignmentId)
                .orElseThrow(() -> ApiException.notFound("No assignment: " + assignmentId));
        if (!PENDING.equals(a.getStatus())) {
            throw ApiException.conflict("Assignment already decided (%s)".formatted(a.getStatus()));
        }
        Counterparty cp = cp(a.getCounterpartyId());
        requireDecider(a, cp, actor);
        return decide(a, cp, accept, actor);
    }

    @Transactional(readOnly = true)
    public List<OwnershipAssignment> ownershipHistory(Long counterpartyId) {
        return assignments.findByCounterpartyIdOrderByRequestedAtDesc(counterpartyId);
    }

    /**
     * Book reassignment: an RM head moves every counterparty {@code fromRm} owns (or the listed ones, each of which
     * must be owned by {@code fromRm}) to {@code toRm}, as one batch of REASSIGN transfers. Pending transfers on those
     * counterparties are superseded, and so are pending transfers addressed TO {@code fromRm}, which an absent RM
     * cannot accept (their counterparty stays with its owner).
     */
    @Transactional
    public BookReassignResult reassignBook(ReassignBookRequest req, String rawActor) {
        lockOwnership();
        String actor = requireActor(rawActor);
        String fromRm = req.fromRm() == null ? "" : req.fromRm().strip();
        String toRm = req.toRm() == null ? "" : req.toRm().strip();
        requirePerson(actor, "reassign an RM's book");
        requireReassigner(actor);
        String reason = reason(req.reason());
        if (fromRm.isEmpty()) throw ApiException.badRequest("fromRm is required: whose book moves");
        if (fromRm.equalsIgnoreCase(toRm)) {
            throw ApiException.badRequest("fromRm and toRm are the same RM (%s)".formatted(fromRm));
        }
        requirePerson(toRm, "receive ownership of a counterparty");
        requireNotSelf(actor, toRm);
        requireRm(toRm);
        List<Counterparty> book = counterparties.findByRmIdIgnoreCaseOrderByIdAsc(fromRm);
        if (req.counterpartyIds() != null && !req.counterpartyIds().isEmpty()) {
            java.util.Set<Long> owned = new java.util.HashSet<>();
            for (Counterparty c : book) owned.add(c.getId());
            List<Long> foreign = req.counterpartyIds().stream().filter(id -> !owned.contains(id)).distinct().toList();
            if (!foreign.isEmpty()) {
                throw ApiException.conflict(("NOT_IN_BOOK: %s does not own counterparty %s — a book reassignment moves "
                        + "only the named RM's counterparties").formatted(fromRm, HumanText.list(
                        foreign.stream().map(id -> "#" + id).toList())));
            }
            java.util.Set<Long> wanted = new java.util.HashSet<>(req.counterpartyIds());
            book = book.stream().filter(c -> wanted.contains(c.getId())).toList();
        }
        if (book.isEmpty()) {
            throw ApiException.notFound("%s owns no counterparty, so there is no book to reassign".formatted(fromRm));
        }
        String batchRef = "OWB-" + java.util.UUID.randomUUID().toString().replace("-", "").substring(0, 10).toUpperCase();
        List<Long> superseded = new ArrayList<>();
        List<OwnershipAssignment> created = new ArrayList<>();
        for (Counterparty c : book) {
            for (OwnershipAssignment p : assignments.findByCounterpartyIdAndStatus(c.getId(), PENDING)) {
                supersede(p, c, actor, batchRef);
                superseded.add(p.getId());
            }
            created.add(newTransfer(c, MODE_REASSIGN, toRm, actor, req.note(), reason, batchRef));
        }
        for (OwnershipAssignment p : assignments.findByToRmIgnoreCaseAndStatus(fromRm, PENDING)) {
            supersede(p, cp(p.getCounterpartyId()), actor, batchRef);
            superseded.add(p.getId());
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("batchRef", batchRef);
        detail.put("fromRm", fromRm);
        detail.put("toRm", toRm);
        detail.put("reason", reason);
        detail.put("count", created.size());
        detail.put("superseded", superseded.size());
        audit.human(actor, "OWNERSHIP_BOOK_REASSIGN_REQUESTED", "RmBook", fromRm,
                "Book reassignment %s: %d counterpart%s of %s → %s (%s), each pending %s's acceptance".formatted(
                        batchRef, created.size(), created.size() == 1 ? "y" : "ies", fromRm, toRm, reasonText(reason),
                        toRm), detail);
        Counterparty first = book.get(0);
        safeNotify(new NotificationService.Enqueue("OWNERSHIP_CLAIM", "OWNERSHIP_CLAIM", "RmBook", fromRm,
                "ownership-book:" + batchRef, first.getJurisdiction(),
                Map.of("borrower", "%d counterpart%s (book reassignment %s)".formatted(created.size(),
                                created.size() == 1 ? "y" : "ies", batchRef),
                        "reference", batchRef, "newRm", toRm, "oldRm", fromRm, "mode", MODE_REASSIGN,
                        "decider", toRm, "reason", reasonText(reason)), null), actor);
        return new BookReassignResult(batchRef, fromRm, toRm, reason, created.size(), created, superseded);
    }

    /** The receiving RM accepts or rejects every still-pending transfer of a book reassignment at once. */
    @Transactional
    public BatchDecisionResult decideBatch(String batchRef, boolean accept, String rawActor) {
        lockOwnership();
        String actor = requireActor(rawActor);
        List<OwnershipAssignment> pending = assignments.findByBatchRefOrderByIdAsc(batchRef).stream()
                .filter(a -> PENDING.equals(a.getStatus()) && MODE_REASSIGN.equals(a.getMode())).toList();
        if (pending.isEmpty()) {
            throw ApiException.notFound("Book reassignment %s holds no pending transfer".formatted(batchRef));
        }
        List<OwnershipAssignment> decided = new ArrayList<>();
        for (OwnershipAssignment a : pending) {
            Counterparty c = cp(a.getCounterpartyId());
            requireDecider(a, c, actor);
            decided.add(decide(a, c, accept, actor));
        }
        audit.human(actor, accept ? "OWNERSHIP_BOOK_ACCEPTED" : "OWNERSHIP_BOOK_REJECTED", "RmBook",
                nz(pending.get(0).getFromRm()), "%s %s book reassignment %s (%d counterpart%s)".formatted(actor,
                        accept ? "accepted" : "rejected", batchRef, decided.size(), decided.size() == 1 ? "y" : "ies"),
                Map.of("batchRef", batchRef, "count", decided.size()));
        return new BatchDecisionResult(batchRef, accept, decided.size(), decided);
    }

    /** Every pending transfer, or only those {@code rm} may decide, with who may decide each. */
    @Transactional(readOnly = true)
    public List<PendingTransferView> pendingTransfers(String rm) {
        String who = blankToNull(rm);
        Set<String> heldByWho = who == null ? Set.of() : heldRoles(who);
        boolean whoReassigns = heldByWho.stream().anyMatch(reassignRoles::contains);
        List<PendingTransferView> out = new ArrayList<>();
        for (OwnershipAssignment a : assignments.findByStatusOrderByRequestedAtDesc(PENDING)) {
            Counterparty c = counterparties.findById(a.getCounterpartyId()).orElse(null);
            String owner = c == null ? null : blankToNull(c.getRmId());
            boolean claim = MODE_CLAIM.equals(a.getMode());
            List<String> actors = claim ? (owner == null ? List.of() : List.of(owner)) : List.of(a.getToRm());
            List<String> rolesThatDecide = claim ? List.copyOf(reassignRoles) : List.of();
            List<String> barred = claim ? List.of(a.getToRm()) : List.of();
            if (who != null) {
                boolean mine = actors.stream().anyMatch(who::equalsIgnoreCase) || (claim && whoReassigns);
                if (!mine || barred.stream().anyMatch(who::equalsIgnoreCase)) continue;
            }
            String decider = claim
                    ? (owner == null ? "an RM head (%s)" .formatted(HumanText.list(rolesThatDecide))
                       : "the owning RM %s, or an RM head (%s)".formatted(owner, HumanText.list(rolesThatDecide)))
                      + "; never the claimer " + a.getToRm()
                    : "the receiving RM " + a.getToRm();
            out.add(new PendingTransferView(a.getId(), a.getCounterpartyId(), c == null ? null : c.getReference(),
                    c == null ? null : c.getLegalName(), a.getMode(), a.getFromRm(), a.getToRm(), a.getReason(),
                    a.getBatchRef(), a.getRequestedBy(), a.getRequestedAt(), a.getNote(), actors, rolesThatDecide,
                    barred, decider));
        }
        return out;
    }

    /** The reassignment rule as data, for the screen: who may reassign, and the reasons. */
    public Map<String, Object> ownershipPolicy() {
        return Map.of("reassignRoles", List.copyOf(reassignRoles), "reasons", REASSIGN_REASONS,
                "modes", List.of(MODE_ASSIGN, MODE_CLAIM, MODE_REASSIGN));
    }

    // ---- ownership internals

    private OwnershipAssignment newTransfer(Counterparty cp, String mode, String toRm, String actor, String note,
                                            String reason, String batchRef) {
        OwnershipAssignment a = new OwnershipAssignment();
        a.setCounterpartyId(cp.getId());
        a.setFromRm(blankToNull(cp.getRmId()));
        a.setToRm(toRm);
        a.setMode(mode);
        a.setStatus(PENDING);
        a.setRequestedBy(actor);
        a.setNote(note == null || note.isBlank() ? null : note.strip());
        a.setReason(reason);
        a.setBatchRef(batchRef);
        OwnershipAssignment saved = assignments.save(a);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("mode", mode);
        detail.put("fromRm", nz(saved.getFromRm()));
        detail.put("toRm", toRm);
        if (reason != null) detail.put("reason", reason);
        if (batchRef != null) detail.put("batchRef", batchRef);
        audit.human(actor, "OWNERSHIP_REQUESTED", "Counterparty", cp.getReference(),
                "%s ownership %s -> %s%s (pending acceptance by %s)".formatted(mode, nz(saved.getFromRm()).isEmpty() ? "—"
                        : saved.getFromRm(), toRm, reason == null ? "" : ", " + reasonText(reason),
                        deciderText(saved, cp)), detail);
        return saved;
    }

    private void notifyPending(Counterparty cp, OwnershipAssignment saved, String actor) {
        // A REAL notification through the governed path: EMAIL_TEMPLATE for the content, NOTIFICATION_ROUTE for the
        // recipients, the transport router for delivery. The person who decides is the only thing that moves the
        // transfer out of PENDING, so they must be told.
        Map<String, Object> vars = new LinkedHashMap<>();
        vars.put("borrower", nz(cp.getLegalName()));
        vars.put("reference", cp.getReference());
        vars.put("newRm", nz(saved.getToRm()));
        vars.put("oldRm", nz(saved.getFromRm()));
        vars.put("mode", saved.getMode());
        vars.put("decider", deciderText(saved, cp));
        vars.put("reason", saved.getReason() == null ? "" : reasonText(saved.getReason()));
        safeNotify(new NotificationService.Enqueue("OWNERSHIP_CLAIM", "OWNERSHIP_CLAIM",
                "Counterparty", cp.getReference(),
                "ownership-claim:" + cp.getReference() + ":" + saved.getId(), cp.getJurisdiction(), vars, null), actor);
    }

    private OwnershipAssignment decide(OwnershipAssignment a, Counterparty cp, boolean accept, String actor) {
        a.setDecidedAt(Instant.now());
        a.setDecidedBy(actor);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("mode", a.getMode());
        detail.put("fromRm", nz(a.getFromRm()));
        detail.put("newRm", a.getToRm());
        if (a.getReason() != null) detail.put("reason", a.getReason());
        if (a.getBatchRef() != null) detail.put("batchRef", a.getBatchRef());
        if (accept) {
            a.setStatus("ACCEPTED");
            String before = cp.getRmId();
            cp.setRmId(a.getToRm());
            counterparties.save(cp);
            audit.human(actor, "OWNERSHIP_ACCEPTED", "Counterparty", cp.getReference(),
                    "Ownership reassigned to %s (was %s; %s%s)".formatted(a.getToRm(), before == null ? "—" : before,
                            a.getMode(), a.getReason() == null ? "" : ", " + reasonText(a.getReason())), detail);
            safeNotify(new NotificationService.Enqueue("OWNERSHIP_CHANGE", "OWNERSHIP_CHANGE",
                    "Counterparty", cp.getReference(),
                    "ownership-change:" + cp.getReference() + ":" + a.getId(), cp.getJurisdiction(),
                    Map.of("borrower", nz(cp.getLegalName()), "reference", cp.getReference(),
                            "newRm", nz(a.getToRm()), "oldRm", nz(before)), null), actor);
        } else {
            a.setStatus("REJECTED");
            audit.human(actor, "OWNERSHIP_REJECTED", "Counterparty", cp.getReference(),
                    "%s ownership transfer to %s rejected; %s stays the owning RM".formatted(a.getMode(), a.getToRm(),
                            cp.getRmId() == null ? "no RM" : cp.getRmId()), detail);
        }
        return assignments.save(a);
    }

    private void supersede(OwnershipAssignment p, Counterparty cp, String actor, String batchRef) {
        p.setStatus(SUPERSEDED);
        p.setDecidedAt(Instant.now());
        p.setDecidedBy(actor);
        // Flushed now, not at commit: the replacing PENDING transfer is inserted next (an IDENTITY insert runs at
        // once), and the partial unique index uq_ownership_one_pending must already see this one SUPERSEDED.
        assignments.saveAndFlush(p);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("assignmentId", p.getId());
        detail.put("mode", p.getMode());
        detail.put("toRm", p.getToRm());
        if (batchRef != null) detail.put("batchRef", batchRef);
        audit.human(actor, "OWNERSHIP_SUPERSEDED", "Counterparty", cp.getReference(),
                "Pending %s (%s → %s, #%d) superseded by %s's reassignment".formatted(p.getMode(),
                        p.getFromRm() == null ? "—" : p.getFromRm(), p.getToRm(), p.getId(), actor), detail);
    }

    /** Who may decide: the receiving RM (ASSIGN / REASSIGN), or the owning RM / an RM head but not the claimer. */
    private void requireDecider(OwnershipAssignment a, Counterparty cp, String actor) {
        requirePerson(actor, "decide an ownership transfer");
        if (!MODE_CLAIM.equals(a.getMode())) {
            if (!a.getToRm().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("Only the receiving RM (%s) can accept/reject".formatted(a.getToRm()));
            }
            if (a.getRequestedBy() != null && a.getRequestedBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy(("'%s' requested this transfer and cannot also accept it")
                        .formatted(actor));
            }
            return;
        }
        if (a.getToRm().equalsIgnoreCase(actor)
                || (a.getRequestedBy() != null && a.getRequestedBy().equalsIgnoreCase(actor))) {
            throw ApiException.forbiddenAutonomy(("'%s' claimed %s and cannot approve their own claim: the owning RM "
                    + "or an RM head (%s) decides it").formatted(actor, cp.getReference(),
                    HumanText.list(List.copyOf(reassignRoles))));
        }
        String owner = blankToNull(cp.getRmId());
        if (owner != null && owner.equalsIgnoreCase(actor)) return;
        if (heldRoles(actor).stream().anyMatch(reassignRoles::contains)) return;
        throw ApiException.forbiddenAutonomy(("only %s may decide the claim on %s; '%s' is neither").formatted(
                owner == null ? "an RM head (" + HumanText.list(List.copyOf(reassignRoles)) + ")"
                        : "the owning RM (" + owner + ") or an RM head (" + HumanText.list(List.copyOf(reassignRoles)) + ")",
                cp.getReference(), actor));
    }

    /** Who decides, in words: "rm.bob" (ASSIGN / REASSIGN), "rm.alice or an RM head" / "an RM head" (CLAIM). */
    private String deciderText(OwnershipAssignment a, Counterparty cp) {
        if (!MODE_CLAIM.equals(a.getMode())) return a.getToRm();
        String owner = blankToNull(cp.getRmId());
        return owner == null ? "an RM head" : owner + " or an RM head";
    }

    private void requireReassigner(String actor) {
        Set<String> held = heldRoles(actor);
        if (held.stream().noneMatch(reassignRoles::contains)) {
            throw ApiException.forbiddenAutonomy(("reassigning ownership needs one of %s; '%s' holds %s")
                    .formatted(HumanText.list(List.copyOf(reassignRoles)), actor,
                            held.isEmpty() ? "no role" : HumanText.list(List.copyOf(held))));
        }
    }

    /** The receiving RM of a reassignment accepts it, so the head who reassigns may not name themself. */
    private static void requireNotSelf(String actor, String toRm) {
        if (actor.equalsIgnoreCase(toRm)) {
            throw ApiException.forbiddenAutonomy(("'%s' cannot reassign ownership to themself: the receiving RM accepts "
                    + "a reassignment, so the requester and the acceptor would be one person").formatted(actor));
        }
    }

    /** A reassignment names a real RM: the receiving actor must hold an RM role (RM, RM_HEAD, …_RM). */
    private void requireRm(String toRm) {
        Set<String> held = heldRoles(toRm);
        if (held.stream().noneMatch(r -> RM_ROLE.matcher(r).find())) {
            throw ApiException.badRequest(("'%s' holds no RM role (%s), so it cannot own a counterparty by "
                    + "reassignment").formatted(toRm, held.isEmpty() ? "no role at all" : HumanText.list(List.copyOf(held))));
        }
    }

    private static final java.util.regex.Pattern RM_ROLE = java.util.regex.Pattern.compile("^RM(_|$)|_RM$");

    /** The actor's roles; a fail-closed directory outage is the directory's 403, a fail-open one reads as none. */
    private Set<String> heldRoles(String actor) {
        Set<String> held = directory.rolesFor(actor);
        return held == null ? Set.of() : held;
    }

    /** Person-only: a system / service / AI-agent principal neither moves nor receives ownership. */
    private void requirePerson(String who, String what) {
        if (who == null || who.isBlank()) throw ApiException.badRequest("an RM is required to " + what);
        PrincipalKind kind = directory.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy(("'%s' is %s, and only a person may %s").formatted(who,
                    kind == null ? "of unknown kind (the actor directory cannot answer)" : "a " + kind.name()
                            + " principal", what));
        }
    }

    private static String requireActor(String raw) {
        if (raw == null || raw.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: an ownership transfer is a named person's act");
        }
        return raw.strip();
    }

    private static String mode(String raw) {
        String m = raw == null || raw.isBlank() ? MODE_ASSIGN : raw.strip().toUpperCase(java.util.Locale.ROOT);
        if (!List.of(MODE_ASSIGN, MODE_CLAIM, MODE_REASSIGN).contains(m)) {
            throw ApiException.badRequest("mode must be ASSIGN, CLAIM or REASSIGN, not '%s'".formatted(raw));
        }
        return m;
    }

    private static String reason(String raw) {
        String r = raw == null ? "" : raw.strip().toUpperCase(java.util.Locale.ROOT);
        if (!REASSIGN_REASONS.contains(r)) {
            throw ApiException.badRequest("a reassignment needs a reason: %s".formatted(HumanText.list(REASSIGN_REASONS)));
        }
        return r;
    }

    static String reasonText(String reason) {
        return switch (reason == null ? "" : reason) {
            case "RM_UNAVAILABLE" -> "the RM is unavailable";
            case "RM_LEFT_ORGANISATION" -> "the RM has left the organisation";
            case "PORTFOLIO_REBALANCE" -> "portfolio rebalance";
            default -> "no reason recorded";
        };
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.strip();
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
