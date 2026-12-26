package com.helix.limit.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.limit.dto.Dtos.UtilisationAction;
import com.helix.limit.dto.Dtos.UtilisationRequest;
import com.helix.limit.dto.Dtos.UtilisationResponse;
import com.helix.limit.entity.LimitCancellation;
import com.helix.limit.entity.LimitNode;
import com.helix.limit.repo.LimitCancellationRepository;
import com.helix.limit.repo.LimitNodeRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Theme Q A2: the cancellation of a facility's limit line.
 *
 * <p>A person requests ({@link ProtectedAction#LIMIT_CANCEL_REQUEST}) and a DIFFERENT person approves or rejects
 * ({@link ProtectedAction#LIMIT_CANCEL_APPROVE}); decision-service's facility closure reaches the same execution
 * through the SERVICE-only door {@link #facilityClosure}, naming both persons, idempotent on the closure's reference.
 *
 * <p>The execution, in one transaction: every node of the facility's subtree has its {@code reserved} released through
 * {@link UtilisationService#apply} (RELEASE_RESERVE, the ordinary ledger row and roll-up; txnRef
 * {@code LCN-<id>/<node ref>}), then each node becomes CLOSED with who / when / which cancellation, then the facility's
 * {@code baseAmount} (and its sanctioned amount, in the ancestor's currency) comes off every ancestor. Nothing is
 * written when any refusal applies: a line still utilised, an interchangeable line, an ancestor in a third currency.
 *
 * <p>ENG-04: every write takes ONE {@code lockAll} as its first statement (the facility's tree, its obligor, the
 * cancellation's own reference and, on execution, every key the RELEASE_RESERVE bookings take), so the utilisation
 * re-takes only keys it already holds.
 */
@Service
public class LimitCancellationService {

    public static final String REQUESTED = "REQUESTED";
    public static final String CANCELLED = "CANCELLED";
    public static final String REJECTED = "REJECTED";
    public static final String SOURCE_PERSON = "PERSON";
    public static final String SOURCE_FACILITY_CLOSURE = "FACILITY_CLOSURE";

    private final LimitCancellationRepository cancellations;
    private final LimitNodeRepository nodes;
    private final LimitLedgerLocks locks;
    private final UtilisationService utilisation;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final Set<String> closureWriters;
    private final TransactionTemplate tx;

    public LimitCancellationService(LimitCancellationRepository cancellations, LimitNodeRepository nodes,
                                    LimitLedgerLocks locks, UtilisationService utilisation, ActorDirectory roles,
                                    AuditService audit, PlatformTransactionManager txm,
                                    @Value("${helix.limit.closure.writers:system.decision-service}") String writers) {
        this.cancellations = cancellations;
        this.nodes = nodes;
        this.locks = locks;
        this.utilisation = utilisation;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.closureWriters = Arrays.stream(writers.split(","))
                .map(String::trim).filter(s -> !s.isEmpty()).map(s -> s.toLowerCase(Locale.ROOT))
                .collect(Collectors.toCollection(LinkedHashSet::new));
    }

    public record CancelRequest(String applicationRef, String facilityRef, String reason) {
    }

    public record DecideRequest(String reason) {
    }

    public record FacilityClosureRequest(String applicationRef, String facilityRef, String closureRef,
                                         String requestedBy, String approvedBy, String reason) {
    }

    // ============================================================ person path

    public Map<String, Object> request(CancelRequest req, String actor) {
        requireActor(actor, "requesting a limit cancellation");
        requirePerson(actor, "requesting a limit cancellation");
        roles.require(actor, ProtectedAction.LIMIT_CANCEL_REQUEST);
        if (req == null || blank(req.applicationRef()) || blank(req.facilityRef())) {
            throw ApiException.badRequest("applicationRef and facilityRef are required");
        }
        if (blank(req.reason())) throw ApiException.badRequest("A reason is required to request a limit cancellation");
        return tx.execute(st -> requestTx(req.applicationRef().strip(), req.facilityRef().strip(), req.reason().strip(), actor));
    }

    private Map<String, Object> requestTx(String app, String fac, String reason, String actor) {
        lockFacility(app, fac, null, false);
        LimitNode n = facilityNode(app, fac);
        locks.requireTree(n);
        locks.requireObligor(n.getCif());
        refuseUncancellable(n, subtree(n));
        if (cancellations.findFirstByLimitNodeIdAndStatus(n.getId(), REQUESTED).isPresent()) {
            throw ApiException.conflict("LIMIT_CANCEL_PENDING: a cancellation of limit line " + n.getReference()
                    + " already awaits a decision");
        }
        LimitCancellation c = newRow(n, app, fac, SOURCE_PERSON, null, reason, actor);
        c.setStatus(REQUESTED);
        c = saveUnique(c, "LIMIT_CANCEL_PENDING: a cancellation of limit line " + n.getReference()
                + " already awaits a decision");
        audit.human(actor, "LIMIT_CANCEL_REQUESTED", "Limit", n.getReference(),
                "Cancellation " + c.getCancellationRef() + " of facility " + fac + " requested: " + reason,
                Map.of("cancellationRef", c.getCancellationRef(), "applicationRef", app, "facilityRef", fac));
        return view(c, false);
    }

    public Map<String, Object> approve(Long id, DecideRequest req, String actor) {
        requireActor(actor, "approving a limit cancellation");
        requirePerson(actor, "approving a limit cancellation");
        roles.require(actor, ProtectedAction.LIMIT_CANCEL_APPROVE);
        Object[] idn = identity(id);
        return tx.execute(st -> approveTx(id, (String) idn[0], (String) idn[1], req == null ? null : req.reason(), actor));
    }

    private Map<String, Object> approveTx(Long id, String app, String fac, String note, String actor) {
        lockFacility(app, fac, "LCN-" + id, true);
        LimitCancellation c = cancellations.findById(id).orElseThrow(() -> notFound(id));
        if (!REQUESTED.equals(c.getStatus())) {
            throw ApiException.conflict("LIMIT_CANCEL_DECIDED: cancellation " + c.getCancellationRef() + " is "
                    + c.getStatus() + ", not REQUESTED");
        }
        if (sameActor(c.getRequestedBy(), actor)) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor + " requested cancellation "
                    + c.getCancellationRef() + " and cannot approve it — another person approves");
        }
        LimitNode n = facilityNode(app, fac);
        locks.requireTree(n);
        locks.requireObligor(n.getCif());
        execute(c, n, "LCN-" + c.getId(), actor);
        c.setStatus(CANCELLED);
        c.setDecidedBy(actor);
        c.setDecidedAt(Instant.now());
        c.setDecisionNote(blank(note) ? null : note.strip());
        c = cancellations.save(c);
        audit.human(actor, "LIMIT_CANCELLED", "Limit", n.getReference(),
                "Limit line " + n.getReference() + " (facility " + fac + ") cancelled under " + c.getCancellationRef()
                        + ", requested by " + c.getRequestedBy(),
                Map.of("cancellationRef", c.getCancellationRef(), "applicationRef", app, "facilityRef", fac,
                        "source", SOURCE_PERSON, "closedNodes", c.getClosedNodes()));
        return view(c, false);
    }

    public Map<String, Object> reject(Long id, DecideRequest req, String actor) {
        requireActor(actor, "rejecting a limit cancellation");
        requirePerson(actor, "rejecting a limit cancellation");
        roles.require(actor, ProtectedAction.LIMIT_CANCEL_APPROVE);
        if (req == null || blank(req.reason())) throw ApiException.badRequest("A reason is required to reject a cancellation");
        Object[] idn = identity(id);
        return tx.execute(st -> rejectTx(id, (String) idn[0], (String) idn[1], req.reason().strip(), actor));
    }

    private Map<String, Object> rejectTx(Long id, String app, String fac, String reason, String actor) {
        lockFacility(app, fac, "LCN-" + id, false);
        LimitCancellation c = cancellations.findById(id).orElseThrow(() -> notFound(id));
        if (!REQUESTED.equals(c.getStatus())) {
            throw ApiException.conflict("LIMIT_CANCEL_DECIDED: cancellation " + c.getCancellationRef() + " is "
                    + c.getStatus() + ", not REQUESTED");
        }
        if (sameActor(c.getRequestedBy(), actor)) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor + " requested cancellation "
                    + c.getCancellationRef() + " and cannot decide it — another person decides");
        }
        c.setStatus(REJECTED);
        c.setDecidedBy(actor);
        c.setDecidedAt(Instant.now());
        c.setDecisionNote(reason);
        c = cancellations.save(c);
        audit.human(actor, "LIMIT_CANCEL_REJECTED", "Limit", c.getNodeReference(),
                "Cancellation " + c.getCancellationRef() + " rejected: " + reason,
                Map.of("cancellationRef", c.getCancellationRef(), "reason", reason));
        return view(c, false);
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> list(String applicationRef) {
        if (blank(applicationRef)) throw ApiException.badRequest("applicationRef is required");
        List<Map<String, Object>> out = new ArrayList<>();
        for (LimitCancellation c : cancellations.findByApplicationRefOrderByIdDesc(applicationRef.strip())) {
            out.add(view(c, false));
        }
        return out;
    }

    @Transactional(readOnly = true)
    public Map<String, Object> get(Long id) {
        return view(cancellations.findById(id).orElseThrow(() -> notFound(id)), false);
    }

    // ============================================================ the SERVICE door

    /**
     * decision-service's approved facility closure: the same execution and refusals, in one call, as a service
     * principal on {@code helix.limit.closure.writers} only, naming both persons. Idempotent on {@code closureRef}: a
     * replay answers the row it wrote. A line already CLOSED by a person's cancellation answers that row with
     * {@code alreadyClosed: true}.
     */
    public Map<String, Object> facilityClosure(FacilityClosureRequest req, String actor) {
        if (blank(actor) || !closureWriters.contains(actor.strip().toLowerCase(Locale.ROOT))) {
            throw ApiException.forbiddenAutonomy("Only the facility-closure service (" + HumanText.list(closureWriters)
                    + ") may close a facility's limit through this door; '" + actor + "' may not — a person cancels a"
                    + " limit through POST /api/limits/cancellations and its approval");
        }
        if (req == null || blank(req.applicationRef()) || blank(req.facilityRef()) || blank(req.closureRef())
                || blank(req.requestedBy()) || blank(req.approvedBy()) || blank(req.reason())) {
            throw ApiException.badRequest("applicationRef, facilityRef, closureRef, requestedBy, approvedBy and reason"
                    + " are required");
        }
        return tx.execute(st -> closureTx(req.applicationRef().strip(), req.facilityRef().strip(), req.closureRef().strip(),
                req.requestedBy().strip(), req.approvedBy().strip(), req.reason().strip(), actor.strip()));
    }

    private Map<String, Object> closureTx(String app, String fac, String closureRef, String requestedBy,
                                            String approvedBy, String reason, String actor) {
        lockFacility(app, fac, closureRef, true);
        LimitCancellation prior = cancellations.findFirstBySourceRef(closureRef).orElse(null);
        if (prior != null) {
            if (!prior.getApplicationRef().equals(app) || !prior.getFacilityRef().equals(fac)) {
                throw ApiException.conflict("LIMIT_CANCEL_SOURCE_MISMATCH: " + closureRef + " already closed facility "
                        + prior.getFacilityRef() + " on " + prior.getApplicationRef());
            }
            return view(prior, false);
        }
        LimitNode n = facilityNode(app, fac);
        locks.requireTree(n);
        locks.requireObligor(n.getCif());
        if (LimitService.STATUS_CLOSED.equals(n.getStatus())) {
            LimitCancellation by = n.getClosureRef() == null ? null : byRef(n.getClosureRef());
            if (by != null) return view(by, true);
            throw ApiException.conflict("LIMIT_CLOSED: limit line " + n.getReference() + " is CLOSED, and no"
                    + " cancellation of record states why");
        }
        LimitCancellation open = cancellations.findFirstByLimitNodeIdAndStatus(n.getId(), REQUESTED).orElse(null);
        if (open != null) {
            throw ApiException.conflict("LIMIT_CANCEL_PENDING: cancellation " + open.getCancellationRef() + " of limit"
                    + " line " + n.getReference() + " awaits a person's decision — decide it first");
        }
        LimitCancellation c = newRow(n, app, fac, SOURCE_FACILITY_CLOSURE, closureRef, reason, requestedBy);
        c.setStatus(CANCELLED);
        c.setDecidedBy(approvedBy);
        c.setDecidedAt(Instant.now());
        c = saveUnique(c, "LIMIT_CANCEL_PENDING: limit line " + n.getReference() + " has an open cancellation");
        execute(c, n, closureRef, approvedBy);
        c = cancellations.save(c);
        audit.human(approvedBy, "LIMIT_CANCELLED", "Limit", n.getReference(),
                "Limit line " + n.getReference() + " (facility " + fac + ") cancelled by facility closure " + closureRef
                        + ", requested by " + requestedBy + ", recorded by " + actor,
                Map.of("cancellationRef", c.getCancellationRef(), "applicationRef", app, "facilityRef", fac,
                        "source", SOURCE_FACILITY_CLOSURE, "sourceRef", closureRef, "recordedBy", actor,
                        "closedNodes", c.getClosedNodes()));
        return view(c, false);
    }

    // ============================================================ execution

    /** The subtree's nodes (the facility node first, then its descendants), read under the lock. */
    private List<LimitNode> subtree(LimitNode root) {
        List<LimitNode> out = new ArrayList<>();
        List<LimitNode> frontier = new ArrayList<>(List.of(root));
        while (!frontier.isEmpty()) {
            List<LimitNode> next = new ArrayList<>();
            for (LimitNode x : frontier) {
                out.add(x);
                next.addAll(nodes.findByParentId(x.getId()));
            }
            frontier = next;
        }
        return out;
    }

    private void refuseUncancellable(LimitNode n, List<LimitNode> sub) {
        if (LimitService.STATUS_CLOSED.equals(n.getStatus())) {
            throw ApiException.conflict("LIMIT_CLOSED: limit line " + n.getReference() + " is already CLOSED"
                    + (n.getClosureRef() == null ? "" : " (" + n.getClosureRef() + ")"));
        }
        if (!blank(n.getInterchangeableGroup())) {
            throw ApiException.conflict("LIMIT_CANCEL_INTERCHANGEABLE: limit line " + n.getReference() + " is in"
                    + " interchangeable group " + n.getInterchangeableGroup() + ", whose roll-up counts once — its"
                    + " cancellation is not built");
        }
        List<String> used = new ArrayList<>();
        for (LimitNode x : sub) {
            if (x.getOutstanding() != null && x.getOutstanding().signum() > 0) {
                used.add(x.getReference() + " " + x.getOutstanding().toPlainString() + " " + FxService.base());
            }
        }
        if (!used.isEmpty()) {
            throw ApiException.conflict("LIMIT_UTILISED: the facility's limit is still utilised — outstanding "
                    + HumanText.list(used) + "; it is cancelled only once nothing is outstanding");
        }
    }

    /** Every ancestor's adjustment, decided before anything is written (409 LIMIT_CANCEL_CURRENCY otherwise). */
    private List<Object[]> ancestorAdjustments(LimitNode n) {
        List<Object[]> out = new ArrayList<>();
        Long pid = n.getParentId();
        BigDecimal base = n.getBaseAmount() == null ? BigDecimal.ZERO : n.getBaseAmount();
        while (pid != null) {
            LimitNode p = nodes.findById(pid).orElse(null);
            if (p == null) break;
            BigDecimal sanctionedDelta;
            if (Objects.equals(p.getCurrency(), n.getCurrency())) {
                sanctionedDelta = n.getSanctionedAmount();
            } else if (FxService.base().equals(p.getCurrency())) {
                sanctionedDelta = base;
            } else {
                throw ApiException.conflict("LIMIT_CANCEL_CURRENCY: limit line " + p.getReference() + " is in "
                        + p.getCurrency() + ", neither the facility's currency (" + n.getCurrency() + ") nor the base"
                        + " currency (" + FxService.base() + "), so its sanctioned amount cannot be reduced in one"
                        + " currency — nothing was written");
            }
            out.add(new Object[]{p, sanctionedDelta, base});
            pid = p.getParentId();
        }
        return out;
    }

    /** {@code txnBase}: the reference every RELEASE_RESERVE booking is keyed under ({@code <txnBase>/<node ref>}), locked up front. */
    private void execute(LimitCancellation c, LimitNode n, String txnBase, String closedBy) {
        List<LimitNode> sub = subtree(n);
        refuseUncancellable(n, sub);
        List<Object[]> ancestors = ancestorAdjustments(n);
        String ref = txnBase;
        // 1. Release every reservation BEFORE any node is CLOSED (the utilisation refuses every action on a CLOSED line).
        // A reservation rolls up the parent chain (UtilisationService.adjust), so a node's `reserved` already holds its
        // children's. Release only each node's OWN share (its reserved less its direct children's, taken before any
        // release) — releasing every node's whole figure would take a sublimit's reservation off the ancestors twice.
        Map<Long, BigDecimal> childReserved = new HashMap<>();
        for (LimitNode x : sub) {
            if (x != n && x.getParentId() != null && x.getReserved() != null) {
                childReserved.merge(x.getParentId(), x.getReserved(), BigDecimal::add);
            }
        }
        Map<Long, BigDecimal> own = new HashMap<>();
        for (LimitNode x : sub) {
            BigDecimal total = x.getReserved() == null ? BigDecimal.ZERO : x.getReserved();
            own.put(x.getId(), nonNegative(total.subtract(childReserved.getOrDefault(x.getId(), BigDecimal.ZERO))));
        }
        BigDecimal released = BigDecimal.ZERO;
        for (LimitNode x : sub) {
            BigDecimal r = own.get(x.getId());
            if (r == null || r.signum() <= 0) continue;
            UtilisationResponse res = utilisation.apply(new UtilisationRequest(x.getCif(), List.of(new UtilisationAction(
                    x.getReference(), "RELEASE_RESERVE", r.doubleValue(), FxService.base(), ref + "/" + x.getReference())),
                    "LIMIT_CANCELLATION", false), closedBy);
            if (!res.success()) {
                throw ApiException.conflict("LIMIT_CANCEL_RELEASE_REFUSED: the reservation on " + x.getReference()
                        + " could not be released — " + res.results().get(0).message());
            }
            released = released.add(r);
        }
        // 2. CLOSE the subtree.
        Instant now = Instant.now();
        List<String> closed = new ArrayList<>();
        for (LimitNode x : sub) {
            x.setStatus(LimitService.STATUS_CLOSED);
            x.setClosedAt(now);
            x.setClosedBy(closedBy);
            x.setClosureRef(c.getCancellationRef());
            nodes.save(x);
            closed.add(x.getReference());
        }
        // 3. Take the facility off every ancestor.
        for (Object[] a : ancestors) {
            LimitNode p = (LimitNode) a[0];
            p.setSanctionedAmount(nonNegative(p.getSanctionedAmount().subtract((BigDecimal) a[1])));
            p.setBaseAmount(nonNegative((p.getBaseAmount() == null ? BigDecimal.ZERO : p.getBaseAmount())
                    .subtract((BigDecimal) a[2])));
            nodes.save(p);
        }
        c.setReleasedReserved(released);
        c.setClosedNodes(String.join(",", closed));
    }

    private static BigDecimal nonNegative(BigDecimal v) {
        return v.signum() < 0 ? BigDecimal.ZERO : v;
    }

    // ============================================================ locks and reads

    /**
     * ONE lockAll, the transaction's first statement: the facility's tree and obligor, the cancellation's own reference
     * and — when {@code execution} — each subtree node's RELEASE_RESERVE reference and line keys.
     */
    private void lockFacility(String app, String fac, String ownRef, boolean execution) {
        if (!locks.enforcing()) return;
        List<KeyedLock.Key> keys = new ArrayList<>();
        Long root = nodes.rootIdOfFacility(app, fac).orElse(null);
        if (root != null) {
            keys.add(LimitLedgerLocks.tree(root));
            nodes.cifOfNode(root).map(LimitLedgerLocks::obligor).ifPresent(keys::add);
        }
        if (ownRef != null) keys.add(LimitLedgerLocks.transactionRef(ownRef));
        if (execution && root != null) {
            // A scalar, never the entity: an entity read here would sit in the persistence context and be handed back
            // by facilityNode() after the lock with the balances it had BEFORE it (a concurrent UTILISE lost).
            Long facId = nodes.idOfFacility(app, fac).orElse(null);
            if (facId != null) {
                Map<Long, List<Object[]>> byParent = new HashMap<>();
                Map<Long, String> refOf = new HashMap<>();
                for (Object[] row : nodes.shapeOfTree(root)) {
                    refOf.put((Long) row[0], (String) row[2]);
                    byParent.computeIfAbsent((Long) row[1], k -> new ArrayList<>()).add(row);
                }
                List<Long> frontier = new ArrayList<>(List.of(facId));
                while (!frontier.isEmpty()) {
                    List<Long> next = new ArrayList<>();
                    for (Long id : frontier) {
                        String r = refOf.get(id);
                        if (r != null) {
                            keys.addAll(locks.lineKeys(r));
                            if (ownRef != null) keys.add(LimitLedgerLocks.transactionRef(ownRef + "/" + r));
                        }
                        for (Object[] ch : byParent.getOrDefault(id, List.of())) next.add((Long) ch[0]);
                    }
                    frontier = next;
                }
            }
        }
        locks.lockAll(keys);
    }

    private LimitNode facilityNode(String app, String fac) {
        return nodes.findByApplicationRefAndFacilityRef(app, fac).orElseThrow(() -> ApiException.notFound(
                "No limit node for facility " + fac + " on " + app));
    }

    private Object[] identity(Long id) {
        List<Object[]> rows = cancellations.identityOf(id);
        if (rows.isEmpty()) throw notFound(id);
        return rows.get(0);
    }

    private LimitCancellation byRef(String ref) {
        if (ref.startsWith("LCN-")) {
            try {
                return cancellations.findById(Long.parseLong(ref.substring(4))).orElse(null);
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return cancellations.findFirstBySourceRef(ref).orElse(null);
    }

    private LimitCancellation newRow(LimitNode n, String app, String fac, String source, String sourceRef,
                                     String reason, String requestedBy) {
        LimitCancellation c = new LimitCancellation();
        c.setApplicationRef(app);
        c.setFacilityRef(fac);
        c.setLimitNodeId(n.getId());
        c.setNodeReference(n.getReference());
        c.setCif(n.getCif());
        c.setSource(source);
        c.setSourceRef(sourceRef);
        c.setReason(reason.length() > 400 ? reason.substring(0, 400) : reason);
        c.setRequestedBy(requestedBy);
        c.setRequestedAt(Instant.now());
        c.setCurrency(n.getCurrency());
        c.setSanctionedAmount(n.getSanctionedAmount());
        c.setBaseAmount(n.getBaseAmount());
        return c;
    }

    /** Inserts the row and stamps its LCN reference; a unique-index loser is 409 with {@code conflict}. */
    private LimitCancellation saveUnique(LimitCancellation c, String conflict) {
        try {
            c = cancellations.saveAndFlush(c);
        } catch (DataIntegrityViolationException e) {
            throw ApiException.conflict(conflict);
        }
        c.setCancellationRef("LCN-" + c.getId());
        return cancellations.save(c);
    }

    private Map<String, Object> view(LimitCancellation c, boolean alreadyClosed) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", c.getId());
        v.put("ref", c.getCancellationRef());
        v.put("applicationRef", c.getApplicationRef());
        v.put("facilityRef", c.getFacilityRef());
        v.put("limitNodeId", c.getLimitNodeId());
        v.put("nodeReference", c.getNodeReference());
        v.put("status", c.getStatus());
        v.put("source", c.getSource());
        v.put("sourceRef", c.getSourceRef());
        v.put("reason", c.getReason());
        v.put("requestedBy", c.getRequestedBy());
        v.put("requestedAt", String.valueOf(c.getRequestedAt()));
        v.put("decidedBy", c.getDecidedBy());
        v.put("decidedAt", c.getDecidedAt() == null ? null : c.getDecidedAt().toString());
        v.put("decisionNote", c.getDecisionNote());
        v.put("currency", c.getCurrency());
        v.put("sanctionedAmount", c.getSanctionedAmount());
        v.put("baseAmount", c.getBaseAmount());
        v.put("baseCurrency", FxService.base());
        v.put("releasedReserved", c.getReleasedReserved());
        v.put("closedNodes", c.getClosedNodes() == null || c.getClosedNodes().isBlank()
                ? List.of() : List.of(c.getClosedNodes().split(",")));
        v.put("alreadyClosed", alreadyClosed);
        return v;
    }

    // ============================================================ actor checks

    private static void requireActor(String actor, String act) {
        if (blank(actor)) throw ApiException.badRequest("X-Actor is required for " + act);
    }

    private void requirePerson(String actor, String act) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        PrincipalKind kind = byName != null ? byName : roles.principalKind(actor);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: %s is a named person's act")
                    .formatted(actor, kind, act));
        }
    }

    private static boolean sameActor(String a, String b) {
        return a != null && b != null && a.strip().equalsIgnoreCase(b.strip());
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    private static ApiException notFound(Long id) {
        return ApiException.notFound("No limit cancellation " + id);
    }
}
