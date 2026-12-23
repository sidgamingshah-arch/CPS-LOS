package com.helix.decision.service;

import com.helix.common.db.ClusterLock;
import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.ServicingClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.ChecklistItem;
import com.helix.decision.entity.CollectionsCase;
import com.helix.decision.entity.Deviation;
import com.helix.decision.entity.Disbursement;
import com.helix.decision.entity.FacilityAmendment;
import com.helix.decision.entity.FacilityClosure;
import com.helix.decision.entity.MerItem;
import com.helix.decision.entity.Repayment;
import com.helix.decision.repo.CadCaseRepository;
import com.helix.decision.repo.ChecklistItemRepository;
import com.helix.decision.repo.CollectionsCaseRepository;
import com.helix.decision.repo.DeviationRepository;
import com.helix.decision.repo.FacilityAmendmentRepository;
import com.helix.decision.repo.FacilityClosureRepository;
import com.helix.decision.repo.MerItemRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme Q A2: the closure of one facility.
 *
 * <p>Readiness ({@link #readiness}) lists every check with its value and source, read-only. A request
 * ({@link ProtectedAction#FACILITY_CLOSURE_REQUEST}) runs every read outside the transaction and refuses every blocker in
 * one sentence; an approval ({@link ProtectedAction#FACILITY_CLOSURE_APPROVE}, a person other than the requester)
 * re-runs every check fresh, then cancels the facility's limit through limit-service's SERVICE-only facility-closure door
 * (idempotent on the closure's reference, so a retry after a failed local step finds the same cancellation), then stores
 * APPROVED under the facility's servicing lock. After APPROVED the facility refuses amendments, drawdowns and
 * repayments (409 FACILITY_CLOSED); while REQUESTED they are 409 FACILITY_CLOSURE_PENDING
 * ({@link FacilityServicingState#requireOpen}). Origination's facility amount is untouched.
 *
 * <p>Helix holds no interest receivable, so a closure states {@code interestReceivable: NOT_STATED}, never 0.
 *
 * <p>An approval whose door call fails without an answer (502: an outage, a timeout, a 5xx) marks the closure
 * {@code limitInDoubtAt}: limit-service may still cancel the limit under it. A reject is refused (409
 * CLOSURE_LIMIT_IN_DOUBT) until {@code helix.servicing.closure.limit-in-doubt-seconds} have passed, and then only if
 * limit-service's cancellations, read strictly, hold none under the closure; a completed approval clears the mark.
 */
@Service
public class FacilityClosureService {

    private static final Logger log = LoggerFactory.getLogger(FacilityClosureService.class);

    public static final String REQUESTED = "REQUESTED";
    public static final String APPROVED = "APPROVED";
    public static final String REJECTED = "REJECTED";
    /** The reasons built: REPAID (A2), SETTLED (A3) and RESTRUCTURED (A5). */
    public static final Set<String> REASONS_BUILT = Set.of("REPAID", "SETTLED", "RESTRUCTURED");
    /** The statuses of a decided restructuring deal (its facility of record exists). */
    public static final Set<String> RESTRUCTURE_DECIDED = Set.of("APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED");

    private static final Set<String> CAD_OPEN = Set.of("PENDING", "SUBMITTED", "NON_COMPLIED");
    private static final Set<String> MER_OPEN = Set.of("OPEN", "SUBMITTED", "OVERDUE", "ESCALATED");
    private static final Set<String> MER_BLOCKING_CATEGORIES = Set.of("DOCUMENT", "CONDITION");

    private final FacilityClosureRepository closures;
    /** Serialises approve and reject of one facility's closure across the remote limit call (not one transaction). */
    private final ClusterLock decideLock;
    private final ServicingInputs inputs;
    private final ServicingLedger ledger;
    private final ServicingClient client;
    private final CadCaseRepository cadCases;
    private final ChecklistItemRepository checklist;
    private final DeviationRepository deviations;
    private final MerItemRepository mer;
    private final FacilityAmendmentRepository amendments;
    private final CollectionsCaseRepository collections;
    private final FacilityServicingState state;
    private final PersonGate persons;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    /** Theme Q A3: the LIFECYCLE_SETTLED notice of an approved REPAID / SETTLED closure (recorded in the act). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private LifecycleNotices notices;
    /** Theme Q A5: the restructuring deal's status, read strictly (an outage is 502). */
    @org.springframework.beans.factory.annotation.Autowired
    private com.helix.decision.client.UpstreamClient upstream;
    /**
     * Integration review a-r2-3: how long after an approval's door call failed without an answer a reject waits before
     * it reads limit-service's outcome (well past the door's 45 s read and limit-service's 30 s KeyedLock wait).
     */
    @org.springframework.beans.factory.annotation.Value("${helix.servicing.closure.limit-in-doubt-seconds:120}")
    private long limitInDoubtSeconds = 120;

    public FacilityClosureService(FacilityClosureRepository closures, ServicingInputs inputs, ServicingLedger ledger,
                                  ServicingClient client, CadCaseRepository cadCases, ChecklistItemRepository checklist,
                                  DeviationRepository deviations, MerItemRepository mer,
                                  FacilityAmendmentRepository amendments, CollectionsCaseRepository collections,
                                  FacilityServicingState state, PersonGate persons, ActorDirectory roles,
                                  AuditService audit, PlatformTransactionManager txm, ClusterLock decideLock) {
        this.decideLock = decideLock;
        this.closures = closures;
        this.inputs = inputs;
        this.ledger = ledger;
        this.client = client;
        this.cadCases = cadCases;
        this.checklist = checklist;
        this.deviations = deviations;
        this.mer = mer;
        this.amendments = amendments;
        this.collections = collections;
        this.state = state;
        this.persons = persons;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    public record CloseRequest(String reason, Long settlementAmendmentId, String note) {
    }

    public record DecideRequest(String reason) {
    }

    /** One readiness check: its code, whether it blocks, its value in words and the read it came from. */
    public record Check(String code, String label, boolean blocking, Object value, String source) {
        Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("code", code);
            m.put("label", label);
            m.put("blocking", blocking);
            m.put("value", value);
            m.put("source", source);
            return m;
        }
    }

    // ============================================================ readiness

    public Map<String, Object> readiness(String ref, String facilityRef) {
        ServicingInputs.FacilityOfRecord f = inputs.facility(ref, facilityRef);
        ServicingClient.RestructureLinkDto link = client.restructureLinkClosing(ref, facilityRef);
        // A facility a restructure takes out is ready when it can close as RESTRUCTURED; any other as REPAID.
        List<Check> checks = checks(ref, facilityRef, f, link == null ? null : "RESTRUCTURED", link);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", ref);
        out.put("facilityRef", facilityRef);
        out.put("currency", f.currency());
        out.put("ready", checks.stream().noneMatch(Check::blocking));
        out.put("blockers", checks.stream().filter(Check::blocking).map(Check::code).toList());
        out.put("checks", checks.stream().map(Check::view).toList());
        out.put("closesAs", link == null ? "REPAID" : "RESTRUCTURED");
        out.put("restructureLink", link == null ? null : Map.of("id", link.id(), "applicationReference",
                link.applicationReference(), "facilityRef", link.facilityRef()));
        out.put("interestReceivable", "NOT_STATED");
        out.put("interestReceivableNote", "Helix holds no interest receivable; the core-banking system states it");
        FacilityClosure open = closures.openOf(ref, facilityRef).orElse(null);
        out.put("openClosure", open == null ? null : view(open));
        return out;
    }

    /**
     * Every check, read now. The limit node is read STRICTLY (404 → 409 LIMIT_NODE_NOT_FOUND, outage 502), and so are the
     * restructure link and the restructuring deal's status (A5). {@code reason} is the closure asked for (null: none).
     */
    private List<Check> checks(String ref, String fac, ServicingInputs.FacilityOfRecord f, String reason,
                               ServicingClient.RestructureLinkDto link) {
        List<Check> out = new ArrayList<>();
        ServicingLedger.State l = ledger.read(ref, fac);
        String ccy = f.currency();
        out.add(new Check("FACILITY_OUTSTANDING", "Outstanding principal", l.outstanding().signum() > 0,
                l.outstanding().toPlainString() + " " + ccy,
                "released drawdowns less confirmed principal repayments (decision-service ledger)"));

        List<String> pending = new ArrayList<>();
        for (Repayment r : l.repayments()) if ("RECORDED".equals(r.getStatus())) pending.add("repayment #" + r.getId());
        out.add(new Check("REPAYMENT_PENDING", "Repayments awaiting confirmation", !pending.isEmpty(),
                pending.isEmpty() ? "none" : HumanText.list(pending), "decision-service repayments"));

        List<String> inFlight = new ArrayList<>();
        for (Disbursement d : l.drawdowns()) {
            if ("DRAFT".equals(d.getStatus()) || "AUTHORIZED".equals(d.getStatus())) {
                inFlight.add("drawdown #" + d.getDrawdownNo() + " (" + d.getStatus() + ")");
            }
        }
        out.add(new Check("DRAWDOWN_IN_FLIGHT", "Drawdowns in flight", !inFlight.isEmpty(),
                inFlight.isEmpty() ? "none" : HumanText.list(inFlight), "decision-service drawdowns"));

        ServicingClient.LimitNodeDto node = client.limitNode(ref, fac);
        BigDecimal used = node.outstanding() == null ? BigDecimal.ZERO : node.outstanding();
        out.add(new Check("LIMIT_UTILISED", "Limit utilisation", used.signum() > 0,
                used.toPlainString() + " outstanding on limit line " + node.reference() + " (" + node.status() + ")",
                "limit-service GET /api/limits/by-facility"));

        List<String> cadOpen = new ArrayList<>();
        CadCase cad = cadCases.findFirstByApplicationRefOrderByIdDesc(ref).orElse(null);
        if (cad != null) {
            List<Deviation> devs = deviations.findByCadCaseIdOrderByCreatedAtDesc(cad.getId());
            for (ChecklistItem i : checklist.findByCadCaseIdOrderByIdAsc(cad.getId())) {
                String s = i.getStatus() == null ? "" : i.getStatus().toUpperCase(Locale.ROOT);
                if (CAD_OPEN.contains(s)) {
                    cadOpen.add(i.getCode() + " (" + s + ")");
                } else if ("DEVIATION".equals(s) && devs.stream().noneMatch(d -> i.getId().equals(d.getChecklistItemId())
                        && "APPROVED".equals(d.getStatus()))) {
                    cadOpen.add(i.getCode() + " (DEVIATION not approved)");
                }
            }
        }
        out.add(new Check("CAD_ITEMS_OPEN", "CAD checklist items open (deal-level)", !cadOpen.isEmpty(),
                cad == null ? "no CAD case" : cadOpen.isEmpty() ? "none" : HumanText.list(cadOpen),
                "decision-service CAD case " + (cad == null ? "(none)" : "#" + cad.getId())));

        List<String> merOpen = new ArrayList<>();
        List<String> renewals = new ArrayList<>();
        for (MerItem m : mer.findByApplicationReferenceOrderByDueDateAsc(ref)) {
            String s = m.getStatus() == null ? "" : m.getStatus().toUpperCase(Locale.ROOT);
            if (!MER_OPEN.contains(s)) continue;
            String cat = m.getCategory() == null ? "" : m.getCategory().toUpperCase(Locale.ROOT);
            String label = m.getItemType() + " #" + m.getId() + " (" + s + ")";
            if (MER_BLOCKING_CATEGORIES.contains(cat)) merOpen.add(label);
            else renewals.add(label);
        }
        out.add(new Check("MER_ITEMS_OPEN", "MER documents and conditions open", !merOpen.isEmpty(),
                merOpen.isEmpty() ? "none" : HumanText.list(merOpen), "decision-service MER register"));
        if (!renewals.isEmpty()) {
            out.add(new Check("MER_RENEWALS_LISTED", "MER recurring renewals (listed, not blocking)", false,
                    HumanText.list(renewals), "decision-service MER register"));
        }

        List<FacilityAmendment> proposed = amendments.findByApplicationReferenceAndFacilityRefAndStatus(ref, fac, "PROPOSED");
        out.add(new Check("AMENDMENT_PENDING", "Amendments awaiting a decision", !proposed.isEmpty(),
                proposed.isEmpty() ? "none" : HumanText.list(proposed.stream()
                        .map(a -> a.getAmendmentType() + " #" + a.getId()).toList()),
                "decision-service facility amendments"));

        CollectionsCase cc = collections.findFirstByApplicationReferenceAndFacilityRefAndStatusIn(ref, fac,
                List.of("OPEN", "LEGAL")).orElse(null);
        out.add(new Check("COLLECTIONS_OPEN", "Collections case open", cc != null,
                cc == null ? "none" : "case #" + cc.getId() + " (" + cc.getStatus() + ")",
                "decision-service collections"));

        // Theme Q A5: a facility a restructure takes out closes only as RESTRUCTURED, once that deal is decided.
        String linkSource = "origination-service GET /api/restructure-links/closing";
        if (link == null) {
            out.add(new Check("RESTRUCTURE_LINKED", "Taken out by a restructure", false, "none", linkSource));
        } else {
            out.add(new Check("RESTRUCTURE_LINKED", "Taken out by a restructure", !"RESTRUCTURED".equals(reason),
                    "taken out by facility " + link.facilityRef() + " on " + link.applicationReference() + " (link #"
                            + link.id() + "); it closes only as RESTRUCTURED", linkSource));
            String status = upstream.applicationStrict(link.applicationReference()).status();
            out.add(new Check("RESTRUCTURE_NOT_DECIDED", "Restructuring deal decided",
                    !RESTRUCTURE_DECIDED.contains(status), link.applicationReference() + " is " + status,
                    "origination-service GET /api/applications/" + link.applicationReference()));
            // The take-out facility the link names must still be on that deal: a facility removed after it was linked
            // takes nothing out.
            UpstreamClient.DealEnvelopeDto takeOut = upstream.envelope(link.applicationReference());
            boolean held = takeOut != null && takeOut.facilities() != null && takeOut.facilities().stream()
                    .anyMatch(x -> link.facilityRef().equals(x.reference()));
            out.add(new Check("RESTRUCTURE_TAKEOUT_MISSING", "Take-out facility on the restructuring deal", !held,
                    held ? link.facilityRef() + " is on " + link.applicationReference()
                            : link.applicationReference() + " holds no facility " + link.facilityRef(),
                    "origination-service GET /api/applications/" + link.applicationReference() + "/envelope"));
        }
        return out;
    }

    /** A RESTRUCTURED closure needs an ACTIVE link taking the facility out (409 RESTRUCTURE_LINK_REQUIRED). */
    private static void requireLink(ServicingClient.RestructureLinkDto link, String ref, String fac, Long cited) {
        if (link == null) {
            throw ApiException.conflict("RESTRUCTURE_LINK_REQUIRED: no ACTIVE restructure link takes out facility " + fac
                    + " on " + ref + "; a RESTRUCTURED closure cites the restructuring facility's link");
        }
        if (cited != null && !cited.equals(link.id())) {
            throw ApiException.conflict("RESTRUCTURE_LINK_REQUIRED: the closure cited restructure link #" + cited
                    + ", but the ACTIVE link taking out " + fac + " is #" + link.id() + "; reject it and request again");
        }
    }

    private static void refuseBlockers(List<Check> checks, String fac, String act) {
        List<Check> b = checks.stream().filter(Check::blocking).toList();
        if (b.isEmpty()) return;
        throw ApiException.conflict(b.get(0).code() + ": facility " + fac + " cannot be " + act + " — " + describe(b));
    }

    private static String describe(List<Check> blocking) {
        return HumanText.list(blocking.stream().map(c -> c.code() + " (" + c.label().toLowerCase(Locale.ROOT) + ": "
                + c.value() + ")").toList());
    }

    // ============================================================ request

    public Map<String, Object> request(String ref, String fac, CloseRequest req, String actor) {
        ServicingScheduleService.requireActor(actor, "requesting a facility closure");
        persons.requirePerson(actor, "requesting a facility closure");
        roles.require(actor, ProtectedAction.FACILITY_CLOSURE_REQUEST);
        if (req == null || req.reason() == null || req.reason().isBlank()) {
            throw ApiException.badRequest("A closure reason is required (" + HumanText.sorted(REASONS_BUILT) + ")");
        }
        String reason = req.reason().strip().toUpperCase(Locale.ROOT);
        if (!REASONS_BUILT.contains(reason)) {
            throw ApiException.badRequest("CLOSURE_REASON_NOT_BUILT: a closure for reason '" + reason + "' is not built;"
                    + " the reasons built are " + HumanText.sorted(REASONS_BUILT));
        }
        if (!"SETTLED".equals(reason) && req.settlementAmendmentId() != null) {
            throw ApiException.badRequest("settlementAmendmentId applies to a SETTLED closure only");
        }
        if ("SETTLED".equals(reason)) requireSettlementApproved(ref, fac, req.settlementAmendmentId());
        ServicingClient.RestructureLinkDto link = client.restructureLinkClosing(ref, fac);
        if ("RESTRUCTURED".equals(reason)) requireLink(link, ref, fac, null);
        ServicingInputs.FacilityOfRecord f = inputs.facility(ref, fac);
        List<Check> checks = checks(ref, fac, f, reason, link);
        refuseBlockers(checks, fac, "closed");
        String note = req.note() == null || req.note().isBlank() ? null : req.note().strip();
        return tx.execute(st -> {
            state.lock(ref, fac);
            FacilityClosure open = closures.openOf(ref, fac).orElse(null);
            if (open != null) {
                throw ApiException.conflict((APPROVED.equals(open.getStatus()) ? "FACILITY_CLOSED" : "FACILITY_CLOSURE_PENDING")
                        + ": facility " + fac + " already has closure " + open.getClosureRef() + " (" + open.getStatus() + ")");
            }
            // The local facts, re-checked under the lock (a repayment / drawdown / amendment written since the read).
            List<Check> local = localChecks(ref, fac);
            refuseBlockers(local, fac, "closed");
            FacilityClosure c = new FacilityClosure();
            c.setApplicationReference(ref);
            c.setFacilityRef(fac);
            c.setReason(reason);
            if ("SETTLED".equals(reason)) {
                requireSettlementApproved(ref, fac, req.settlementAmendmentId());
                c.setSettlementAmendmentId(req.settlementAmendmentId());
            }
            if ("RESTRUCTURED".equals(reason)) {
                c.setRestructureLinkId(link.id());
                c.setRestructuringApplicationReference(link.applicationReference());
            }
            c.setStatus(REQUESTED);
            c.setNote(note);
            c.setCurrency(f.currency());
            c.setRequestedBy(actor);
            c.setRequestedAt(Instant.now());
            c.setChecks(Map.of("atRequest", checks.stream().map(Check::view).toList()));
            try {
                c = closures.saveAndFlush(c);
            } catch (DataIntegrityViolationException e) {
                throw ApiException.conflict("FACILITY_CLOSURE_PENDING: facility " + fac + " already has an open closure");
            }
            c.setClosureRef("FCL-" + c.getId());
            c = closures.save(c);
            audit.human(actor, "FACILITY_CLOSURE_REQUESTED", "Facility", ref + "/" + fac,
                    "Closure " + c.getClosureRef() + " of facility " + fac + " requested (" + reason + ")",
                    Map.of("closureRef", c.getClosureRef(), "reason", reason));
            return view(c);
        });
    }

    /** The checks that read only decision-service's own rows (re-run under the lock). */
    private List<Check> localChecks(String ref, String fac) {
        List<Check> out = new ArrayList<>();
        ServicingLedger.State l = ledger.read(ref, fac);
        out.add(new Check("FACILITY_OUTSTANDING", "Outstanding principal", l.outstanding().signum() > 0,
                l.outstanding().toPlainString(), "decision-service ledger"));
        boolean pending = l.repayments().stream().anyMatch(r -> "RECORDED".equals(r.getStatus()));
        out.add(new Check("REPAYMENT_PENDING", "Repayments awaiting confirmation", pending, pending ? "some" : "none",
                "decision-service repayments"));
        boolean inFlight = l.drawdowns().stream().anyMatch(d -> "DRAFT".equals(d.getStatus()) || "AUTHORIZED".equals(d.getStatus()));
        out.add(new Check("DRAWDOWN_IN_FLIGHT", "Drawdowns in flight", inFlight, inFlight ? "some" : "none",
                "decision-service drawdowns"));
        boolean amd = !amendments.findByApplicationReferenceAndFacilityRefAndStatus(ref, fac, "PROPOSED").isEmpty();
        out.add(new Check("AMENDMENT_PENDING", "Amendments awaiting a decision", amd, amd ? "some" : "none",
                "decision-service facility amendments"));
        return out;
    }

    // ============================================================ approve / reject

    public Map<String, Object> approve(Long id, DecideRequest req, String actor) {
        ServicingScheduleService.requireActor(actor, "approving a facility closure");
        persons.requirePerson(actor, "approving a facility closure");
        roles.require(actor, ProtectedAction.FACILITY_CLOSURE_APPROVE);
        FacilityClosure c = closures.findById(id).orElseThrow(() -> notFound(id));
        requireRequested(c);
        requireOther(c, actor, "approve");
        String ref = c.getApplicationReference();
        String fac = c.getFacilityRef();
        // The limit cancellation below is irreversible and outside the write transaction, so approve and reject of
        // this facility's closure run one at a time: a reject cannot commit while an approval's cancellation is in
        // flight, and the approval re-reads the closure as REQUESTED under the lock before it calls limit-service.
        return underDecideLock(ref, fac, () -> approveLocked(id, req, actor, ref, fac));
    }

    private Map<String, Object> approveLocked(Long id, DecideRequest req, String actor, String ref, String fac) {
        FacilityClosure c = closures.findById(id).orElseThrow(() -> notFound(id));
        requireRequested(c);
        // 1. Every check fresh, outside the transaction. A retry after a cancelled limit reads the line CLOSED with
        // nothing outstanding, which passes; the door below then answers the same cancellation.
        ServicingInputs.FacilityOfRecord f = inputs.facility(ref, fac);
        ServicingClient.RestructureLinkDto link = client.restructureLinkClosing(ref, fac);
        if ("RESTRUCTURED".equals(c.getReason())) requireLink(link, ref, fac, c.getRestructureLinkId());
        List<Check> checks = checks(ref, fac, f, c.getReason(), link);
        try {
            refuseBlockers(checks, fac, "closed");
        } catch (ApiException blocked) {
            throw withCancelledNote(c, blocked);
        }
        if ("SETTLED".equals(c.getReason())) requireSettlementApproved(ref, fac, c.getSettlementAmendmentId());
        // 2. The limit, through limit-service's SERVICE-only door, naming both persons (idempotent on the closure ref).
        // A 502 is in doubt (limit-service may still cancel), so the closure is marked before the failure is answered.
        ServicingClient.CancellationDto lcn;
        try {
            lcn = client.closeFacilityLimit(ref, fac, c.getClosureRef(), c.getRequestedBy(),
                    actor, c.getReason() + (c.getNote() == null ? "" : ": " + c.getNote()));
        } catch (ApiException failed) {
            if (failed.getStatus() != HttpStatus.BAD_GATEWAY) throw failed;
            throw markInDoubt(id, actor, ref, fac, failed);
        }
        String note = req == null || req.reason() == null || req.reason().isBlank() ? null : req.reason().strip();
        // 3. Under the lock, re-check REQUESTED, then store APPROVED with the cancellation and the checks.
        return tx.execute(st -> {
            state.lock(ref, fac);
            FacilityClosure x = closures.findById(id).orElseThrow(() -> notFound(id));
            requireRequested(x);
            x.setStatus(APPROVED);
            x.setDecidedBy(actor);
            x.setDecidedAt(Instant.now());
            x.setDecisionNote(note);
            x.setLimitCancellationRef(lcn == null ? null : lcn.ref());
            if (x.getLimitInDoubtAt() != null) x.setLimitInDoubtAt(null);
            Map<String, Object> ch = new LinkedHashMap<>(x.getChecks() == null ? Map.of() : x.getChecks());
            ch.put("atApproval", checks.stream().map(Check::view).toList());
            x.setChecks(ch);
            x = closures.save(x);
            // Theme Q A3: the LIFECYCLE_SETTLED notice of a REPAID / SETTLED closure, in the act's transaction (dedupe
            // closure:<id>); a RESTRUCTURED closure sends none.
            if (notices != null && ("REPAID".equals(x.getReason()) || "SETTLED".equals(x.getReason()))) {
                notices.settled(x);
            }
            audit.human(actor, "FACILITY_CLOSED", "Facility", ref + "/" + fac,
                    "Facility " + fac + " closed (" + x.getReason() + ") under " + x.getClosureRef() + ", requested by "
                            + x.getRequestedBy() + "; limit cancellation " + x.getLimitCancellationRef(),
                    Map.of("closureRef", x.getClosureRef(), "reason", x.getReason(),
                            "limitCancellationRef", String.valueOf(x.getLimitCancellationRef()),
                            "requestedBy", x.getRequestedBy()));
            return view(x);
        });
    }

    public Map<String, Object> reject(Long id, DecideRequest req, String actor) {
        ServicingScheduleService.requireActor(actor, "rejecting a facility closure");
        persons.requirePerson(actor, "rejecting a facility closure");
        roles.require(actor, ProtectedAction.FACILITY_CLOSURE_APPROVE);
        if (req == null || req.reason() == null || req.reason().isBlank()) {
            throw ApiException.badRequest("A reason is required to reject a facility closure");
        }
        FacilityClosure c0 = closures.findById(id).orElseThrow(() -> notFound(id));
        String ref = c0.getApplicationReference();
        String fac = c0.getFacilityRef();
        return underDecideLock(ref, fac, () -> {
            FacilityClosure current = closures.findById(id).orElseThrow(() -> notFound(id));
            requireRequested(current);
            requireOther(c0, actor, "reject");
            refuseInDoubt(current);
            refuseLimitCancelled(c0);
            return tx.execute(st -> rejectLocked(id, req, actor, ref, fac));
        });
    }

    /**
     * Integration review a-r2-3: an approval's door call that failed without an answer leaves the cancellation in
     * doubt — limit-service may still be waiting for its ledger lock, or a 5xx may have come from a hop that delivers
     * the request later. Marked in its own transaction (a failure to mark is logged; the 502 is answered either way).
     */
    private ApiException markInDoubt(Long id, String actor, String ref, String fac, ApiException failed) {
        Instant at = Instant.now();
        String closureRef;
        try {
            closureRef = tx.execute(st -> {
                state.lock(ref, fac);
                FacilityClosure x = closures.findById(id).orElseThrow(() -> notFound(id));
                if (!REQUESTED.equals(x.getStatus())) return null;
                x.setLimitInDoubtAt(at);
                closures.save(x);
                audit.engine("FACILITY_CLOSURE_LIMIT_IN_DOUBT", "Facility", ref + "/" + fac,
                        "limit-service did not answer the cancellation of facility " + fac + "'s limit under "
                                + x.getClosureRef() + " approved by " + actor + "; a reject waits until "
                                + at.plusSeconds(limitInDoubtSeconds),
                        Map.of("closureRef", x.getClosureRef(), "approvedBy", actor, "inDoubtAt", at.toString()));
                return x.getClosureRef();
            });
        } catch (RuntimeException e) {
            log.warn("Facility closure {} could not be marked in doubt after the limit door failed ({})", id,
                    e.getMessage());
            return failed;
        }
        if (closureRef == null) return failed;
        return new ApiException(HttpStatus.BAD_GATEWAY, failed.getMessage() + "; limit-service may still cancel the"
                + " limit under " + closureRef + ", so the closure is marked in doubt — approve it again (the"
                + " cancellation is idempotent on the closure), or reject it no earlier than "
                + at.plusSeconds(limitInDoubtSeconds) + ", once limit-service's outcome can be read");
    }

    /** A reject inside the in-doubt window is refused (409 CLOSURE_LIMIT_IN_DOUBT); after it, the strict read decides. */
    private void refuseInDoubt(FacilityClosure c) {
        Instant at = c.getLimitInDoubtAt();
        if (at == null) return;
        Instant until = at.plusSeconds(limitInDoubtSeconds);
        if (Instant.now().isBefore(until)) {
            throw ApiException.conflict("CLOSURE_LIMIT_IN_DOUBT: limit-service did not answer the cancellation of"
                    + " facility " + c.getFacilityRef() + "'s limit under " + c.getClosureRef() + " at " + at
                    + " and may still cancel it, so the closure cannot be rejected before " + until + " — approve it"
                    + " again to complete it, or reject it then, once limit-service's outcome can be read");
        }
    }

    /** The CANCELLED cancellation limit-service holds under this closure, read STRICTLY (an outage is 502); else null. */
    private ServicingClient.CancellationDto cancelledUnder(FacilityClosure c) {
        for (ServicingClient.CancellationDto x : client.cancellations(c.getApplicationReference())) {
            if (c.getClosureRef().equals(x.sourceRef()) && "CANCELLED".equals(x.status())) return x;
        }
        return null;
    }

    /**
     * Integration review a-r2-4: an approval refused on a blocker after the door already cancelled the limit says so —
     * the closure can no longer be rejected, so clearing the blockers and approving again is the way out. Read
     * fail-soft: an unreadable cancellation list leaves the blocker refusal as it was.
     */
    private ApiException withCancelledNote(FacilityClosure c, ApiException blocked) {
        ServicingClient.CancellationDto x;
        try {
            x = cancelledUnder(c);
        } catch (RuntimeException e) {
            return blocked;
        }
        if (x == null) return blocked;
        return ApiException.conflict(blocked.getMessage() + "; limit-service has already cancelled the limit under "
                + c.getClosureRef() + " (" + x.ref() + "), so the closure can no longer be rejected — approve it again"
                + " once these clear");
    }

    /**
     * Integration review a-r2-4: the blockers an approval would meet now, named for the reject's refusal ("" when there
     * are none, or they cannot be read now — the approval itself then says why).
     */
    private String blockersNote(FacilityClosure c) {
        String ref = c.getApplicationReference();
        String fac = c.getFacilityRef();
        List<Check> b;
        try {
            ServicingClient.RestructureLinkDto link = client.restructureLinkClosing(ref, fac);
            b = checks(ref, fac, inputs.facility(ref, fac), c.getReason(), link).stream().filter(Check::blocking).toList();
        } catch (RuntimeException e) {
            return "";
        }
        return b.isEmpty() ? "" : "; it is approved once its blockers clear: " + describe(b);
    }

    /**
     * An approval whose limit cancellation committed in limit-service but whose APPROVED never did (a lost answer, a
     * failed commit) leaves the line CLOSED under this closure's ref for good. Rejecting the closure then would show the
     * facility OPEN over a cancelled limit, so the reject is refused and the approval is re-run (the door is
     * idempotent on the closure ref). Read STRICTLY, outside the transaction: an outage is 502. The refusal names the
     * blockers an approval would meet now, since only an approval completes the closure (a-r2-4).
     */
    private void refuseLimitCancelled(FacilityClosure c) {
        ServicingClient.CancellationDto x = cancelledUnder(c);
        if (x != null) {
            throw ApiException.conflict("CLOSURE_LIMIT_ALREADY_CANCELLED: limit-service cancelled facility "
                    + c.getFacilityRef() + "'s limit under " + c.getClosureRef() + " (" + x.ref() + "), so the"
                    + " closure cannot be rejected — approve it again to complete it" + blockersNote(c));
        }
    }

    private Map<String, Object> rejectLocked(Long id, DecideRequest req, String actor, String ref, String fac) {
        state.lock(ref, fac);
        FacilityClosure c = closures.findById(id).orElseThrow(() -> notFound(id));
        requireRequested(c);
        requireOther(c, actor, "reject");
        c.setStatus(REJECTED);
        c.setDecidedBy(actor);
        c.setDecidedAt(Instant.now());
        c.setDecisionNote(req.reason().strip());
        if (c.getLimitInDoubtAt() != null) c.setLimitInDoubtAt(null);
        c = closures.save(c);
        audit.human(actor, "FACILITY_CLOSURE_REJECTED", "Facility", ref + "/" + fac,
                "Closure " + c.getClosureRef() + " rejected: " + c.getDecisionNote(),
                Map.of("closureRef", c.getClosureRef(), "reason", c.getDecisionNote()));
        return view(c);
    }

    public List<Map<String, Object>> list(String ref, String fac) {
        List<FacilityClosure> cs = fac == null ? closures.findByApplicationReferenceOrderByIdDesc(ref)
                : closures.findByApplicationReferenceAndFacilityRefOrderByIdDesc(ref, fac);
        return cs.stream().map(FacilityClosureService::view).toList();
    }

    public Map<String, Object> get(Long id) {
        return view(closures.findById(id).orElseThrow(() -> notFound(id)));
    }

    // ============================================================ helpers

    /**
     * Theme Q A3: a SETTLED closure cites the APPROVED SETTLEMENT amendment of this facility (409
     * {@code SETTLEMENT_NOT_APPROVED} otherwise). Local read.
     */
    private void requireSettlementApproved(String ref, String fac, Long amendmentId) {
        if (amendmentId == null) {
            throw ApiException.conflict("SETTLEMENT_NOT_APPROVED: a SETTLED closure names its approved SETTLEMENT"
                    + " amendment (settlementAmendmentId); none was named");
        }
        FacilityAmendment a = amendments.findById(amendmentId).orElse(null);
        if (a == null || !"SETTLEMENT".equals(a.getAmendmentType()) || !ref.equals(a.getApplicationReference())
                || !fac.equals(a.getFacilityRef())) {
            throw ApiException.conflict("SETTLEMENT_NOT_APPROVED: amendment #" + amendmentId + " is not a SETTLEMENT"
                    + " amendment of facility " + fac + " on " + ref);
        }
        if (!"APPROVED".equals(a.getStatus())) {
            throw ApiException.conflict("SETTLEMENT_NOT_APPROVED: settlement amendment #" + amendmentId + " is "
                    + a.getStatus() + "; a SETTLED closure needs it APPROVED");
        }
    }

    private <T> T underDecideLock(String ref, String fac, java.util.function.Supplier<T> body) {
        String name = "decision.facility-closure-decide/" + ref + "/" + fac;
        ClusterLock.Held held;
        try {
            held = decideLock.acquire(name, Duration.ofSeconds(60));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("FACILITY_CLOSURE_BUSY: interrupted while another decision on this closure was"
                    + " in flight; nothing was written — try again");
        }
        if (held == null) {
            throw ApiException.conflict("FACILITY_CLOSURE_BUSY: another decision on facility " + fac + "'s closure"
                    + " is in flight; nothing was written — try again");
        }
        try (held) {
            return body.get();
        }
    }

    private static void requireRequested(FacilityClosure c) {
        if (!REQUESTED.equals(c.getStatus())) {
            throw ApiException.conflict("FACILITY_CLOSURE_DECIDED: closure " + c.getClosureRef() + " is " + c.getStatus()
                    + ", not REQUESTED");
        }
    }

    private static void requireOther(FacilityClosure c, String actor, String act) {
        if (c.getRequestedBy() != null && c.getRequestedBy().strip().equalsIgnoreCase(actor.strip())) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor + " requested closure "
                    + c.getClosureRef() + " and cannot " + act + " it — another person decides");
        }
    }

    private static ApiException notFound(Long id) {
        return ApiException.notFound("No facility closure " + id);
    }

    static Map<String, Object> view(FacilityClosure c) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", c.getId());
        v.put("closureRef", c.getClosureRef());
        v.put("applicationReference", c.getApplicationReference());
        v.put("facilityRef", c.getFacilityRef());
        v.put("reason", c.getReason());
        v.put("status", c.getStatus());
        v.put("settlementAmendmentId", c.getSettlementAmendmentId());
        v.put("restructureLinkId", c.getRestructureLinkId());
        v.put("restructuringApplicationReference", c.getRestructuringApplicationReference());
        v.put("note", c.getNote());
        v.put("currency", c.getCurrency());
        v.put("requestedBy", c.getRequestedBy());
        v.put("requestedAt", String.valueOf(c.getRequestedAt()));
        v.put("decidedBy", c.getDecidedBy());
        v.put("decidedAt", c.getDecidedAt() == null ? null : c.getDecidedAt().toString());
        v.put("decisionNote", c.getDecisionNote());
        v.put("limitCancellationRef", c.getLimitCancellationRef());
        if (c.getLimitInDoubtAt() != null) v.put("limitInDoubtAt", c.getLimitInDoubtAt().toString());
        v.put("interestReceivable", "NOT_STATED");
        v.put("checks", c.getChecks());
        return v;
    }
}
