package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.origination.entity.FacilityRestructureLink;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.ProposedFacility;
import com.helix.origination.repo.FacilityRestructureLinkRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.repo.ProposedFacilityRepository;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Theme Q A5: restructure linkage. A facility of a restructuring deal names the facility of record it takes out
 * ({@link ProtectedAction#RESTRUCTURE_LINK}, a person). The facility taken out then closes only as RESTRUCTURED, once the
 * restructuring deal is decided (decision-service's closure reads {@link #closing}); its balance is repaid by an
 * ordinary repayment, and nothing is transferred.
 *
 * <ul>
 *   <li>The restructuring deal's structure must be open ({@code assertStructureLockOpen}, 409 {@code STRUCTURE_LOCKED}
 *       past PRICING), for a link and for its withdrawal.</li>
 *   <li>409 {@code RESTRUCTURE_SELF} (the deal's own facility), {@code RESTRUCTURE_COUNTERPARTY_MISMATCH},
 *       {@code RESTRUCTURE_SOURCE_NOT_SANCTIONED} (the facility taken out is not on an APPROVED / CONDITIONALLY_APPROVED
 *       / DISBURSED deal) and {@code RESTRUCTURE_ALREADY_LINKED}; an unknown application or facility is 404.</li>
 *   <li>{@code KeyedLock("restructure-link", "<closesRef>/<closesFacilityRef>")} is the first statement of the write;
 *       the partial unique {@code ux_restructure_link_active} backs it on both lines.</li>
 * </ul>
 */
@Service
public class RestructureLinkService {

    public static final String LOCK = KeyedLock.register("restructure-link");
    public static final String ACTIVE = "ACTIVE";
    public static final String WITHDRAWN = "WITHDRAWN";
    /** The statuses of a deal whose facilities are of record (sanctioned). */
    public static final Set<String> SANCTIONED = Set.of("APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED");

    private final FacilityRestructureLinkRepository links;
    private final LoanApplicationRepository applications;
    private final ProposedFacilityRepository facilities;
    private final OriginationService origination;
    private final ActorDirectory roles;
    private final KeyedLock keyedLock;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public RestructureLinkService(FacilityRestructureLinkRepository links, LoanApplicationRepository applications,
                                  ProposedFacilityRepository facilities, OriginationService origination,
                                  ActorDirectory roles, KeyedLock keyedLock, AuditService audit,
                                  PlatformTransactionManager txm) {
        this.links = links;
        this.applications = applications;
        this.facilities = facilities;
        this.origination = origination;
        this.roles = roles;
        this.keyedLock = keyedLock;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    public record LinkRequest(String closesApplicationReference, String closesFacilityRef, String reason) {
    }

    public record WithdrawRequest(String reason) {
    }

    // ============================================================ create

    public Map<String, Object> create(String ref, String facilityRef, LinkRequest req, String actorHeader) {
        String actor = requirePerson(actorHeader, "linking a restructure");
        roles.require(actor, ProtectedAction.RESTRUCTURE_LINK);
        if (req == null || blank(req.closesApplicationReference()) || blank(req.closesFacilityRef())) {
            throw ApiException.badRequest("closesApplicationReference and closesFacilityRef (the facility of record taken"
                    + " out) are required");
        }
        if (blank(req.reason())) throw ApiException.badRequest("A reason is required to link a restructure");
        String closesRef = req.closesApplicationReference().strip();
        String closesFac = req.closesFacilityRef().strip();
        String reason = req.reason().strip();
        LoanApplication app = application(ref);
        // Integration review a-r2-5: every stored value and lock key is the resolved record's own reference, never the
        // path's spelling of it (a facility removal keys the take-out lock on the facility's own reference).
        String appRef = app.getReference();
        String takeOutFac = requireFacility(app, facilityRef).getReference();
        LoanApplication src = application(closesRef);
        String srcRef = src.getReference();
        String srcFac = requireFacility(src, closesFac).getReference();
        if (app.getReference().equals(src.getReference())) {
            throw ApiException.conflict("RESTRUCTURE_SELF: facility " + closesFac + " is on " + ref + " itself; a"
                    + " restructure takes out a facility of another, sanctioned deal");
        }
        if (!Objects.equals(app.getCounterpartyRef(), src.getCounterpartyRef())) {
            throw ApiException.conflict("RESTRUCTURE_COUNTERPARTY_MISMATCH: " + ref + " is for counterparty "
                    + app.getCounterpartyRef() + ", but " + closesRef + " is for " + src.getCounterpartyRef()
                    + "; a restructure takes out the same counterparty's facility");
        }
        if (!SANCTIONED.contains(src.getStatus())) {
            throw ApiException.conflict("RESTRUCTURE_SOURCE_NOT_SANCTIONED: " + closesRef + " is " + src.getStatus()
                    + "; only a facility of an APPROVED, CONDITIONALLY_APPROVED or DISBURSED deal can be taken out");
        }
        origination.assertStructureLockOpen(appRef);
        Map<String, Object> out;
        try {
            out = tx.execute(st -> {
                // The taken-out facility's key, and the take-out facility's (a facility removal takes it too), in one call.
                keyedLock.lockAll(LOCK, List.of(srcRef + "/" + srcFac, takeOutKey(appRef, takeOutFac)));
                FacilityRestructureLink held = links.findFirstByClosesApplicationReferenceAndClosesFacilityRefAndStatus(
                        srcRef, srcFac, ACTIVE).orElse(null);
                if (held != null) throw alreadyLinked(srcRef, srcFac, held);
                requireFacility(app, takeOutFac);
                FacilityRestructureLink l = new FacilityRestructureLink();
                l.setApplicationReference(appRef);
                l.setFacilityRef(takeOutFac);
                l.setClosesApplicationReference(srcRef);
                l.setClosesFacilityRef(srcFac);
                l.setCounterpartyRef(app.getCounterpartyRef());
                l.setStatus(ACTIVE);
                l.setReason(reason);
                l.setCreatedBy(actor);
                l.setCreatedAt(Instant.now());
                FacilityRestructureLink saved = links.saveAndFlush(l);
                audit.human(actor, "RESTRUCTURE_LINKED", "FacilityRestructureLink", String.valueOf(saved.getId()),
                        "Facility %s on %s takes out facility %s on %s — %s".formatted(takeOutFac, appRef, srcFac,
                                srcRef, reason),
                        Map.of("applicationReference", appRef, "facilityRef", takeOutFac,
                                "closesApplicationReference", srcRef, "closesFacilityRef", srcFac));
                return view(saved);
            });
        } catch (DataIntegrityViolationException e) {
            throw ApiException.conflict("RESTRUCTURE_ALREADY_LINKED: facility " + srcFac + " on " + srcRef
                    + " is already taken out by another ACTIVE restructure link");
        }
        return out;
    }

    // ============================================================ withdraw

    public Map<String, Object> withdraw(Long id, WithdrawRequest req, String actorHeader) {
        String actor = requirePerson(actorHeader, "withdrawing a restructure link");
        roles.require(actor, ProtectedAction.RESTRUCTURE_LINK);
        if (req == null || blank(req.reason())) throw ApiException.badRequest("A reason is required to withdraw a link");
        FacilityRestructureLink l0 = links.findById(id).orElseThrow(() -> notFound(id));
        origination.assertStructureLockOpen(l0.getApplicationReference());
        return tx.execute(st -> {
            keyedLock.lock(LOCK, l0.getClosesApplicationReference() + "/" + l0.getClosesFacilityRef());
            String status = links.statusOf(id).orElse(null);
            if (!ACTIVE.equals(status)) {
                throw ApiException.conflict("Restructure link #" + id + " is " + status + "; only an ACTIVE link can be"
                        + " withdrawn");
            }
            FacilityRestructureLink l = links.findById(id).orElseThrow(() -> notFound(id));
            l.setStatus(WITHDRAWN);
            l.setWithdrawnBy(actor);
            l.setWithdrawnAt(Instant.now());
            l.setWithdrawReason(req.reason().strip());
            FacilityRestructureLink saved = links.save(l);
            audit.human(actor, "RESTRUCTURE_LINK_WITHDRAWN", "FacilityRestructureLink", String.valueOf(id),
                    "Restructure link #%d (%s on %s taking out %s on %s) withdrawn — %s".formatted(id, l.getFacilityRef(),
                            l.getApplicationReference(), l.getClosesFacilityRef(), l.getClosesApplicationReference(),
                            req.reason().strip()),
                    Map.of("closesFacilityRef", l.getClosesFacilityRef(), "reason", req.reason().strip()));
            return view(saved);
        });
    }

    // ============================================================ reads (never write)

    public List<Map<String, Object>> list(String ref) {
        return links.involving(ref).stream().map(RestructureLinkService::view).toList();
    }

    /** The ACTIVE link taking out (ref, facilityRef), or 404 naming what it does not hold. */
    public Map<String, Object> closing(String ref, String facilityRef) {
        if (blank(ref) || blank(facilityRef)) {
            throw ApiException.badRequest("applicationReference and facilityRef are required");
        }
        return links.findFirstByClosesApplicationReferenceAndClosesFacilityRefAndStatus(ref.strip(), facilityRef.strip(),
                        ACTIVE).map(RestructureLinkService::view)
                .orElseThrow(() -> ApiException.notFound("No ACTIVE restructure link takes out facility " + facilityRef
                        + " on " + ref));
    }

    static Map<String, Object> view(FacilityRestructureLink l) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", l.getId());
        v.put("applicationReference", l.getApplicationReference());
        v.put("facilityRef", l.getFacilityRef());
        v.put("closesApplicationReference", l.getClosesApplicationReference());
        v.put("closesFacilityRef", l.getClosesFacilityRef());
        v.put("counterpartyRef", l.getCounterpartyRef());
        v.put("status", l.getStatus());
        v.put("reason", l.getReason());
        v.put("createdBy", l.getCreatedBy());
        v.put("createdAt", String.valueOf(l.getCreatedAt()));
        v.put("withdrawnBy", l.getWithdrawnBy());
        v.put("withdrawnAt", l.getWithdrawnAt() == null ? null : l.getWithdrawnAt().toString());
        v.put("withdrawReason", l.getWithdrawReason());
        return v;
    }

    // ============================================================ helpers

    private LoanApplication application(String ref) {
        return applications.findByReference(ref == null ? "" : ref.strip())
                .orElseThrow(() -> ApiException.notFound("No application: " + ref));
    }

    /** The lock key of a take-out facility: a link create and that facility's removal serialise on it. */
    public static String takeOutKey(String applicationReference, String facilityRef) {
        return "takeout/" + applicationReference + "/" + (facilityRef == null ? null : facilityRef.strip());
    }

    private ProposedFacility requireFacility(LoanApplication app, String facilityRef) {
        List<ProposedFacility> fs = facilities.findByApplicationIdOrderByOrdinalAsc(app.getId());
        return fs.stream().filter(f -> Objects.equals(f.getReference(), facilityRef == null ? null : facilityRef.strip()))
                .findFirst().orElseThrow(() -> ApiException.notFound("No facility " + facilityRef + " on "
                        + app.getReference()));
    }

    private static ApiException alreadyLinked(String closesRef, String closesFac, FacilityRestructureLink held) {
        return ApiException.conflict("RESTRUCTURE_ALREADY_LINKED: facility " + closesFac + " on " + closesRef + " is"
                + " already taken out by facility " + held.getFacilityRef() + " on " + held.getApplicationReference()
                + " (link #" + held.getId() + "); withdraw that link first");
    }

    private String requirePerson(String actorHeader, String act) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        String actor = actorHeader.strip();
        PrincipalKind byName = PrincipalKind.byName(actor);
        PrincipalKind kind = byName != null ? byName : roles.principalKind(actor);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' resolves as a " + kind + " principal: " + act
                    + " is a named person's act");
        }
        return actor;
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    private static ApiException notFound(Long id) {
        return ApiException.notFound("No restructure link: " + id);
    }
}
