package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.notify.NotificationService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.MasterRecordDto;
import com.helix.decision.dto.CpDtos.CpBlocker;
import com.helix.decision.dto.CpDtos.CpGateResult;
import com.helix.decision.entity.ConditionPrecedent;
import com.helix.decision.entity.Disbursement;
import com.helix.decision.repo.ConditionPrecedentRepository;
import com.helix.decision.repo.DisbursementRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Manages the per-facility CP register. The register is normally seeded at
 * sanction-time from {@code CP_MASTER} (templated items, jurisdiction-overridable);
 * custom items can be added on the deal. Items move through OPEN → CLEARED / WAIVED
 * / REJECTED with named-human SoD on clear vs. waive.
 *
 * <p>The pre-disbursement gate (see {@link DisbursementService#authorize}) reads
 * this register: any mandatory OPEN item blocks the drawdown authorisation.</p>
 */
@Service
public class ConditionPrecedentService {

    private final ConditionPrecedentRepository repo;
    private final DisbursementRepository disbursements;
    private final UpstreamClient upstream;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final NotificationService notifications;
    private final FacilityTypeResolver facilityTypes;

    public ConditionPrecedentService(ConditionPrecedentRepository repo, DisbursementRepository disbursements,
                                     UpstreamClient upstream, ActorDirectory roles, AuditService audit,
                                     NotificationService notifications,
                                     FacilityTypeResolver facilityTypes) {
        this.repo = repo;
        this.disbursements = disbursements;
        this.upstream = upstream;
        this.roles = roles;
        this.audit = audit;
        this.notifications = notifications;
        this.facilityTypes = facilityTypes;
    }

    /**
     * Nudges the desk about still-open mandatory CPs on every facility of a deal — one
     * notification per facility with open blockers. A pure read + enqueue (no CP mutation);
     * idempotent per (facility, open-count) so repeated sweeps don't spam.
     */
    @Transactional
    public int nudgeOpen(String applicationReference, String actor) {
        List<String> facilities = repo.findByApplicationReferenceOrderByIdAsc(applicationReference).stream()
                .map(ConditionPrecedent::getFacilityRef).distinct().toList();
        int nudged = 0;
        for (String facilityRef : facilities) {
            CpGateResult gate = gate(applicationReference, facilityRef);
            if (gate.blockers() == null || gate.blockers().isEmpty()) continue;
            String codes = gate.blockers().stream().map(CpBlocker::code).collect(java.util.stream.Collectors.joining(", "));
            try {
                notifications.enqueue(new NotificationService.Enqueue("CP_NUDGE", "CP_NUDGE",
                        "Application", applicationReference,
                        "cp:" + facilityRef + ":open:" + gate.mandatoryOpen(), null,
                        Map.of("borrower", applicationReference, "facilityRef", facilityRef,
                                "openCount", gate.mandatoryOpen(), "codes", codes), null), actor);
                nudged++;
            } catch (Exception e) {
                // notification failures never break the nudge sweep
            }
        }
        audit.engine("CP_NUDGE_SWEEP", "Application", applicationReference,
                "Nudged %d facility(ies) with open CPs".formatted(nudged), Map.of("nudged", nudged));
        return nudged;
    }

    // ============================================================ register seeding

    /**
     * Builds the CP register for every facility on the deal from {@code CP_MASTER}.
     * If the register already has rows for a facility, those are left alone (this
     * is idempotent — re-seeding after sanction won't duplicate).
     */
    @Transactional
    public List<ConditionPrecedent> seedFromMaster(String applicationReference, String actor) {
        DealEnvelopeDto env = upstream.envelope(applicationReference);
        if (env == null) {
            throw ApiException.notFound("No deal envelope for " + applicationReference);
        }
        String jurisdiction = env.jurisdiction();
        List<MasterRecordDto> cpMasters = upstream.masters("CP_MASTER");
        List<ConditionPrecedent> seeded = new ArrayList<>();
        for (FacilityViewDto f : env.facilities() == null ? List.<FacilityViewDto>of() : env.facilities()) {
            List<ConditionPrecedent> existing = repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(
                    applicationReference, f.reference());
            if (!existing.isEmpty()) continue;
            MasterRecordDto pack = pickPack(cpMasters, f.facilityType(), jurisdiction);
            if (pack == null) continue;
            Object items = pack.payload().get("items");
            if (!(items instanceof List<?> list)) continue;
            for (Object it : list) {
                if (!(it instanceof Map<?, ?> raw)) continue;
                @SuppressWarnings("unchecked")
                Map<String, Object> m = (Map<String, Object>) raw;
                ConditionPrecedent cp = new ConditionPrecedent();
                cp.setApplicationReference(applicationReference);
                cp.setFacilityRef(f.reference());
                Object code = m.get("code");
                cp.setCode(code == null ? ("CP-" + (seeded.size() + 1)) : String.valueOf(code));
                Object title = m.get("title");
                cp.setTitle(title == null ? "Condition" : String.valueOf(title));
                cp.setDescription(m.get("description") == null ? null : String.valueOf(m.get("description")));
                Object mandatoryFlag = m.get("mandatory");
                cp.setMandatory(mandatoryFlag == null || (mandatoryFlag instanceof Boolean b ? b : Boolean.parseBoolean(String.valueOf(mandatoryFlag))));
                cp.setSource("TEMPLATE");
                seeded.add(repo.save(cp));
            }
            audit.engine("CP_SEEDED", "Application", applicationReference,
                    "Seeded %d CP(s) for facility %s from CP_MASTER %s".formatted(
                            seeded.size(), f.reference(), pack.recordKey()),
                    Map.of("facilityRef", f.reference(), "items", seeded.size(),
                            "masterKey", pack.recordKey()));
        }
        return seeded;
    }

    /**
     * Picks the most-specific CP_MASTER record for the facility. Master rows are
     * keyed by {@code recordKey=<facilityType>} plus an optional {@code jurisdiction}
     * column; a row with a matching jurisdiction wins over the default (null
     * jurisdiction) row.
     */
    private MasterRecordDto pickPack(List<MasterRecordDto> masters, String facilityType, String jurisdiction) {
        if (facilityType == null || masters == null) return null;
        // LITERAL_THEN_CANONICAL (FacilityTypeResolver) over the recordKey. Template resolution used
        // to be an exact match only, so a facility typed LC found no CP_MASTER row keyed
        // LETTER_OF_CREDIT and seeded ZERO conditions precedent — and the pre-disbursement gate
        // fails closed on an empty register, so the miss surfaced as an unsatisfiable gate rather
        // than as an error. The jurisdiction override still resolves WITHIN a key, so an authored
        // literal row (even the jurisdiction-agnostic default) still beats the canonical fallback.
        // A CAM format keeps its own template and never falls through to a product's.
        return facilityTypes.resolve(facilityType, key -> pickForKey(masters, key, jurisdiction));
    }

    /** Most-specific CP_MASTER row for ONE exact recordKey: jurisdiction override over default. */
    private static MasterRecordDto pickForKey(List<MasterRecordDto> masters, String key,
                                              String jurisdiction) {
        MasterRecordDto override = null;
        MasterRecordDto def = null;
        for (MasterRecordDto m : masters) {
            if (!key.equals(m.recordKey())) continue;
            String j = m.jurisdiction();
            if (jurisdiction != null && jurisdiction.equals(j)) override = m;
            else if (j == null || j.isBlank()) def = m;
        }
        return override != null ? override : def;
    }

    // ============================================================ conditions of sanction

    /**
     * Materialises the structured conditions of sanction captured on an APPROVE /
     * CONDITIONAL_APPROVE decision into the CP register (source {@code SANCTION}) so the
     * existing pre-disbursement gate enforces them. Each spec pins to its {@code facilityRef};
     * a blank facilityRef fans the condition out across every facility on the deal.
     *
     * <p>Idempotent per (facilityRef, code, source=SANCTION) so a re-decide / retry never
     * duplicates. Resilient: if the deal envelope is unreachable AND a spec carries no
     * explicit facilityRef, the condition is NOT dropped silently — it is recorded on a
     * {@code SANCTION_CP_MATERIALIZATION_DEFERRED} audit event (with its code/title in the
     * payload) for manual re-add, and the decision itself is never failed.</p>
     */
    @Transactional
    public List<ConditionPrecedent> materializeFromDecision(String applicationReference,
                                                            List<com.helix.decision.dto.Dtos.ConditionSpec> specs,
                                                            String actor) {
        if (specs == null || specs.isEmpty()) return List.of();
        DealEnvelopeDto env = upstream.envelopeOrNull(applicationReference);
        List<String> dealFacilities = new ArrayList<>();
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) dealFacilities.add(f.reference());
        }
        List<ConditionPrecedent> created = new ArrayList<>();
        List<Map<String, Object>> deferred = new ArrayList<>();
        int n = 0;
        for (com.helix.decision.dto.Dtos.ConditionSpec spec : specs) {
            n++;
            String code = spec.code() == null || spec.code().isBlank() ? "COS-" + n : spec.code();
            String title = spec.title() == null || spec.title().isBlank() ? "Condition of sanction" : spec.title();
            boolean mandatory = spec.mandatory() == null || spec.mandatory();
            List<String> targets;
            if (spec.facilityRef() != null && !spec.facilityRef().isBlank()) {
                targets = List.of(spec.facilityRef());
            } else if (!dealFacilities.isEmpty()) {
                targets = dealFacilities;   // fan out to every facility
            } else {
                deferred.add(Map.of("code", code, "title", title, "mandatory", mandatory));
                continue;
            }
            for (String facRef : targets) {
                boolean exists = repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(applicationReference, facRef)
                        .stream().anyMatch(cp -> "SANCTION".equals(cp.getSource()) && code.equalsIgnoreCase(cp.getCode()));
                if (exists) continue;   // idempotent
                ConditionPrecedent cp = new ConditionPrecedent();
                cp.setApplicationReference(applicationReference);
                cp.setFacilityRef(facRef);
                cp.setCode(code);
                cp.setTitle(title);
                cp.setDescription(spec.description());
                cp.setMandatory(mandatory);
                cp.setSource("SANCTION");
                created.add(repo.save(cp));
            }
        }
        if (!created.isEmpty()) {
            audit.engine("SANCTION_CP_MATERIALIZED", "Application", applicationReference,
                    "Materialised %d condition(s) of sanction into the CP register".formatted(created.size()),
                    Map.of("count", created.size(),
                            "codes", created.stream().map(ConditionPrecedent::getCode).distinct().toList()));
        }
        if (!deferred.isEmpty()) {
            audit.engine("SANCTION_CP_MATERIALIZATION_DEFERRED", "Application", applicationReference,
                    "Deferred %d condition(s): deal envelope unavailable and no explicit facilityRef — re-add via /cps"
                            .formatted(deferred.size()),
                    Map.of("deferred", deferred));
        }
        return created;
    }

    // ============================================================ register operations

    @Transactional
    public ConditionPrecedent addCustom(String applicationReference, String facilityRef, String code,
                                        String title, String description, boolean mandatory, String actor) {
        ConditionPrecedent cp = new ConditionPrecedent();
        cp.setApplicationReference(applicationReference);
        cp.setFacilityRef(facilityRef);
        cp.setCode(code == null || code.isBlank() ? "CUSTOM-" + System.currentTimeMillis() : code);
        cp.setTitle(title);
        cp.setDescription(description);
        cp.setMandatory(mandatory);
        cp.setSource("CUSTOM");
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_ADDED", "ConditionPrecedent", String.valueOf(saved.getId()),
                "Added CP " + cp.getCode() + " on " + facilityRef,
                Map.of("facilityRef", facilityRef, "mandatory", mandatory));
        return saved;
    }

    @Transactional
    public ConditionPrecedent clear(Long id, String evidenceRef, String note, String actor) {
        roles.require(actor, ProtectedAction.CP_CLEAR);
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus());
        }
        cp.setStatus("CLEARED");
        cp.setClearedBy(actor);
        cp.setClearedAt(Instant.now());
        cp.setEvidenceRef(evidenceRef);
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_CLEARED", "ConditionPrecedent", String.valueOf(id),
                "Cleared CP " + cp.getCode() + (note == null ? "" : " — " + note),
                Map.of("facilityRef", cp.getFacilityRef(), "evidenceRef", evidenceRef == null ? "" : evidenceRef));
        return saved;
    }

    /**
     * Waives a mandatory-or-optional CP. SoD: the waiver must not be the requester
     * of any in-flight (DRAFT / AUTHORIZED) drawdown on this facility — otherwise
     * the person asking for the money could dissolve their own evidence gate.
     */
    @Transactional
    public ConditionPrecedent waive(Long id, String reason, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor (X-Actor header) is required to waive a CP");
        }
        roles.require(actor, ProtectedAction.CP_WAIVE);
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus());
        }
        for (Disbursement d : disbursements.findByApplicationReferenceAndFacilityRefOrderByDrawdownNoAsc(
                cp.getApplicationReference(), cp.getFacilityRef())) {
            boolean inFlight = "DRAFT".equals(d.getStatus()) || "AUTHORIZED".equals(d.getStatus());
            if (inFlight && actor.equals(d.getRequestedBy())) {
                throw ApiException.forbiddenAutonomy(
                        "CP waiver must differ from the requester of in-flight drawdown #"
                        + d.getDrawdownNo() + " on " + cp.getFacilityRef()
                        + " — a drawdown requester cannot waive their own conditions precedent");
            }
        }
        cp.setStatus("WAIVED");
        cp.setWaivedBy(actor);
        cp.setWaivedReason(reason);
        cp.setWaivedAt(Instant.now());
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_WAIVED", "ConditionPrecedent", String.valueOf(id),
                "Waived CP " + cp.getCode() + " — " + reason,
                Map.of("facilityRef", cp.getFacilityRef(), "reason", reason));
        return saved;
    }

    @Transactional
    public ConditionPrecedent reject(Long id, String reason, String actor) {
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus());
        }
        cp.setStatus("REJECTED");
        cp.setRejectedBy(actor);
        cp.setRejectedReason(reason);
        cp.setRejectedAt(Instant.now());
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_REJECTED", "ConditionPrecedent", String.valueOf(id),
                "Rejected CP " + cp.getCode() + " — " + reason,
                Map.of("facilityRef", cp.getFacilityRef(), "reason", reason));
        return saved;
    }

    @Transactional(readOnly = true)
    public ConditionPrecedent get(Long id) {
        return repo.findById(id).orElseThrow(() -> ApiException.notFound("No CP: " + id));
    }

    @Transactional(readOnly = true)
    public List<ConditionPrecedent> register(String applicationReference) {
        return repo.findByApplicationReferenceOrderByIdAsc(applicationReference);
    }

    @Transactional(readOnly = true)
    public List<ConditionPrecedent> registerForFacility(String applicationReference, String facilityRef) {
        return repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(applicationReference, facilityRef);
    }

    // ============================================================ pre-disbursement gate

    /**
     * Computes whether the facility can draw down: counts mandatory CPs and surfaces
     * the OPEN ones as a {@code blockers} list. Used by both the disbursement gate
     * and the UI to render a clear "X of N CPs cleared" status before the user even
     * tries to authorize.
     */
    @Transactional(readOnly = true)
    public CpGateResult gate(String applicationReference, String facilityRef) {
        List<ConditionPrecedent> all = repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(
                applicationReference, facilityRef);
        int mandatoryTotal = 0, mandatoryOpen = 0;
        List<CpBlocker> blockers = new ArrayList<>();
        for (ConditionPrecedent cp : all) {
            if (!cp.isMandatory()) continue;
            mandatoryTotal++;
            if ("OPEN".equals(cp.getStatus())) {
                mandatoryOpen++;
                blockers.add(new CpBlocker(cp.getCode(), cp.getTitle(), cp.getDescription()));
            }
            // CLEARED / WAIVED / REJECTED — REJECTED still blocks (it failed), but it's not
            // a "blocker that can be cleared by collecting evidence"; we treat REJECTED as a
            // hard stop on this facility's drawdown.
            if ("REJECTED".equals(cp.getStatus())) {
                mandatoryOpen++;
                blockers.add(new CpBlocker(cp.getCode(),
                        "REJECTED: " + cp.getTitle(),
                        cp.getRejectedReason() == null ? cp.getDescription() : cp.getRejectedReason()));
            }
        }
        // FAIL CLOSED on an UNSEEDED register. `mandatoryOpen == 0` is also trivially true when no
        // CP rows exist at all, which turned a missing CP_MASTER template into drawdown
        // authorisation: CP_MASTER is keyed LC / BG / OVERDRAFT / PROJECT_FINANCE / TERM_LOAN /
        // WORKING_CAPITAL, while the FACILITY_TYPE code list offers LETTER_OF_CREDIT /
        // BANK_GUARANTEE / CASH_CREDIT / REVOLVING_CREDIT / PROJECT_LOAN / GUARANTEE / TRADE_LINE.
        // Only 2 of the 9 offered types resolved a template, so the other 7 seeded ZERO conditions
        // and then passed this gate — a control bypass, not a cosmetic gap. An empty register now
        // blocks and says why; a register that WAS seeded and legitimately carries no mandatory
        // condition still authorises (mandatoryTotal == 0 with rows present is a real answer,
        // an empty register is the absence of one).
        boolean seeded = !all.isEmpty();
        boolean canDrawdown = seeded && mandatoryOpen == 0;
        if (!seeded) {
            blockers.add(new CpBlocker("CP_REGISTER_NOT_SEEDED",
                    "Condition-precedent register not seeded",
                    "No conditions precedent exist for this facility, so the pre-disbursement gate "
                    + "cannot be evidenced. Seed the register from the CP_MASTER template for this "
                    + "facility type before authorising drawdown."));
        }
        return new CpGateResult(facilityRef, canDrawdown, mandatoryOpen, mandatoryTotal, blockers);
    }
}
