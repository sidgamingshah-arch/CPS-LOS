package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.decision.client.LimitClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.MasterRecordDto;
import com.helix.decision.dto.CadDtos.CadCaseView;
import com.helix.decision.dto.CadDtos.InitiateCadRequest;
import com.helix.decision.dto.CadDtos.LimitReleaseRequest;
import com.helix.decision.dto.CadDtos.RaiseDeviationRequest;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.ChecklistItem;
import com.helix.decision.entity.Deviation;
import com.helix.decision.repo.CadCaseRepository;
import com.helix.decision.repo.ChecklistItemRepository;
import com.helix.decision.repo.DeviationRepository;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.notify.NotificationService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Credit Administration (CAD) — post-CP documentation perfection (PRD CAD module):
 * checklist suggested from the CHECKLIST_MASTER, per-item status, a sequential
 * two-level waiver/deviation workflow (with SoD), and a limit-release checklist
 * that triggers the feed to limit management.
 */
@Service
public class CadService {

    private static final List<String> RESOLVED = List.of("COMPLIED", "WAIVED");

    private final CadCaseRepository cases;
    private final ChecklistItemRepository items;
    private final DeviationRepository deviations;
    private final UpstreamClient upstream;
    private final LimitClient limits;
    private final AuditService audit;

    /**
     * OPTIONAL, DEFAULT-OFF MOE-perfection gate on limit release. Inert unless the DOA_MATRIX
     * config carries {@code perfectionRequired=true} for the flow — see
     * {@link PerfectionService#limitReleaseBlocked(String)}.
     */
    private final PerfectionService perfection;

    /**
     * Optional best-effort case-management mirror; bean absent when the workflow-service
     * URL isn't configured. The CAD case / deviation workflow (checklist, two-level SoD
     * waiver, limit-release) is authoritative and completely unaffected — a mirror
     * failure is swallowed by the client and never reaches this transaction.
     */
    private final com.helix.common.workflow.TaskClient taskClient;
    private final NotificationService notifications;

    /** LITERAL_THEN_CANONICAL facility-type resolution for the CHECKLIST_MASTER lookup (as CP_MASTER uses). */
    private final FacilityTypeResolver facilityTypes;

    /**
     * Short transaction for {@link #initiate}'s persistence, opened only AFTER the upstream reads
     * (envelope, CHECKLIST_MASTER) — so the single-connection SQLite pool is never held across HTTP.
     */
    private final TransactionTemplate txTemplate;

    private static final Logger log = LoggerFactory.getLogger(CadService.class);

    public CadService(CadCaseRepository cases, ChecklistItemRepository items, DeviationRepository deviations,
                      UpstreamClient upstream, LimitClient limits, AuditService audit,
                      PerfectionService perfection, NotificationService notifications,
                      FacilityTypeResolver facilityTypes, PlatformTransactionManager txManager,
                      @org.springframework.beans.factory.annotation.Autowired(required = false)
                      com.helix.common.workflow.TaskClient taskClient) {
        this.cases = cases;
        this.items = items;
        this.deviations = deviations;
        this.upstream = upstream;
        this.limits = limits;
        this.audit = audit;
        this.perfection = perfection;
        this.notifications = notifications;
        this.facilityTypes = facilityTypes;
        this.txTemplate = new TransactionTemplate(txManager);
        this.taskClient = taskClient;
    }

    /**
     * Fail-soft enqueue for the failure that actually happens in production: the transport cannot
     * deliver. That never reaches this catch — the row is persisted FAILED and the caller's
     * transaction still commits.
     *
     * <p><b>Not a blanket guarantee.</b> {@code enqueue} runs in the CALLER's transaction
     * (propagation REQUIRED; {@code REQUIRES_NEW} deadlocks the one-connection SQLite pool), so a
     * PERSISTENCE-layer failure has already marked the transaction rollback-only and this catch
     * cannot save the CAD transition — it absorbs template/routing faults, not that.
     */
    private void safeNotify(NotificationService.Enqueue cmd, String actor) {
        try {
            notifications.enqueue(cmd, actor);
        } catch (Exception e) {
            log.warn("notification enqueue failed for {} ({})", cmd.eventType(), e.getMessage());
        }
    }

    /**
     * Opens a CAD case and suggests its checklist from the CHECKLIST_MASTER, BY PRODUCT × SECURITY.
     *
     * <p>Every deal used to get the first ACTIVE record whose key contained "SECURED" — one
     * mortgage-shaped list for a term loan on property, a cash-credit line on receivables, a bank
     * guarantee and an unsecured line alike. The checklist is now resolved per facility of the deal
     * (see {@link CadChecklistResolution}): the upstream inputs (the deal envelope from origination
     * and the CHECKLIST_MASTER from config) are read BEFORE the transaction opens, so the
     * single-connection SQLite pool is never held across those HTTP calls and nothing is saved when
     * the resolution refuses.</p>
     *
     * <p>Not transactional itself: the persistence runs in one short transaction
     * ({@link #txTemplate}) after resolution. Default REQUIRED propagation, as everywhere here.</p>
     */
    public CadCaseView initiate(InitiateCadRequest req, String actor) {
        CadChecklistResolution res = resolveChecklist(req.applicationRef());
        if (res.items().isEmpty()) {
            // Never reachable with the shipped base documents (CAD_BASE, or the built-in base list when
            // that record is absent) — but a case with nothing on its checklist would COMPLETE at once
            // and open the limit-release trigger with nothing perfected, so it is refused, not opened.
            throw ApiException.conflict("CAD checklist for " + req.applicationRef() + " resolved to NO items ("
                    + res.checklistKey() + ") — a CAD case cannot open with nothing to perfect; author the"
                    + " CHECKLIST_MASTER records it names");
        }
        return txTemplate.execute(status -> persistInitiated(req, actor, res));
    }

    private CadCaseView persistInitiated(InitiateCadRequest req, String actor, CadChecklistResolution res) {
        CadCase c = new CadCase();
        c.setApplicationRef(req.applicationRef());
        c.setCounterpartyName(req.counterpartyName());
        c.setCpType(req.cpType() == null ? "NEW" : req.cpType().toUpperCase());
        c.setStatus("CHECKLIST");
        c.setCreatedBy(actor);
        c.setChecklistKey(res.checklistKey());
        CadCase saved = cases.save(c);

        List<String> itemList = res.items();
        int i = 0;
        for (String desc : itemList) {
            ChecklistItem item = new ChecklistItem();
            item.setCadCaseId(saved.getId());
            item.setCode("DOC_" + (++i));
            item.setDescription(desc);
            item.setMandatory(true);
            item.setStatus("PENDING");
            items.save(item);
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("checklistKey", c.getChecklistKey());
        detail.put("items", itemList.size());
        detail.put("basis", res.basis());
        if (res.reason() != null) detail.put("reason", res.reason());
        detail.put("baseKey", res.baseKey());
        detail.put("facilities", res.facilities());
        audit.human(actor, "CAD_INITIATED", "Application", req.applicationRef(),
                "Opened CAD case (%s) with %d checklist items from %s (basis %s)".formatted(
                        c.getCpType(), itemList.size(), c.getChecklistKey(), res.basis()),
                detail);
        return view(saved.getId());
    }

    // ============================================================ checklist by product × security

    /** Record key of the product-agnostic base documents every CAD case carries. */
    static final String BASE_KEY = "CAD_BASE";
    /** The pre-product×security record — kept unchanged; the LEGACY / FALLBACK rule names it EXACTLY. */
    static final String LEGACY_KEY = "CORP_TERM_LOAN_SECURED";
    /** Security token for a facility with no collateral at all (deliberately not "UNSECURED": no 'SECURED' substring). */
    static final String NO_SECURITY = "NONE";
    /** Conservative built-in base documents, used only when the CAD_BASE record is absent. */
    private static final List<String> BUILT_IN_BASE = List.of("Sanction letter", "Facility agreement", "Board resolution");

    /**
     * The resolved checklist: the items (base documents first, then each matched record's items in
     * facility order, de-duplicated by description), the {@code checklistKey} persisted on the case
     * (the matched keys joined), the overall {@code basis} and the per-facility basis for the audit.
     *
     * <p>{@code basis} is one of {@code PRODUCT_SECURITY} (every facility matched a product×security
     * record), {@code MIXED} (some facilities fell back to LEGACY), {@code LEGACY} (none matched),
     * {@code FALLBACK} (the deal envelope could not be read — origination unreachable, or no such
     * application — so the pre-product×security rule applied, labelled), or
     * {@code CONFIG_UNAVAILABLE} (the CHECKLIST_MASTER read returned nothing).</p>
     */
    record CadChecklistResolution(List<String> items, String checklistKey, String basis, String reason,
                                  String baseKey, List<Map<String, Object>> facilities) {
    }

    /**
     * Resolve the checklist for a deal. For each facility of the deal envelope, its security types are
     * the collaterals LINKED to it; when none is linked, the deal-level (unlinked) collaterals; and
     * {@value #NO_SECURITY} when there is none at all. For each (facility type, security type) the most
     * specific ACTIVE CHECKLIST_MASTER record wins — {@code <FT>:<SEC>} over {@code <FT>:*} over
     * {@code *:<SEC>} — with the facility type resolved {@code LITERAL_THEN_CANONICAL} through
     * {@link FacilityTypeResolver} (so a deal typed {@code LC} reaches {@code LETTER_OF_CREDIT:*}, and
     * the resolution is recorded); with no match, the LEGACY record {@value #LEGACY_KEY}, labelled. A
     * jurisdiction override of a key beats its default. Reads only; never throws for an upstream
     * outage — it labels it.
     */
    CadChecklistResolution resolveChecklist(String applicationRef) {
        List<MasterRecordDto> masters = upstream.masters("CHECKLIST_MASTER");
        if (masters == null || masters.isEmpty()) {
            // UpstreamClient.masters returns an EMPTY list on a config-service outage, which is
            // indistinguishable here from a store with no CHECKLIST_MASTER at all (the shipped seed
            // always has one). Either way nothing was resolved, so the case is LABELLED rather than
            // silently opened on a 'default' list as it used to be.
            log.warn("CAD checklist for {}: CHECKLIST_MASTER read returned no records — config-service"
                    + " unreachable or the master empty; opening on the built-in base documents, labelled"
                    + " CONFIG_UNAVAILABLE", applicationRef);
            return new CadChecklistResolution(dedupe(BUILT_IN_BASE), "CONFIG_UNAVAILABLE", "CONFIG_UNAVAILABLE",
                    "CHECKLIST_MASTER read returned no records (config-service unreachable or the master empty)",
                    "BUILT_IN_BASE", List.of());
        }

        com.fasterxml.jackson.databind.JsonNode env;
        String fallbackReason = null;
        try {
            env = upstream.envelopeJson(applicationRef);
        } catch (ApiException e) {
            env = null;
            fallbackReason = e.getStatus() == org.springframework.http.HttpStatus.NOT_FOUND
                    ? "APPLICATION_NOT_FOUND: origination holds no application " + applicationRef
                    : "ORIGINATION_UNAVAILABLE: " + e.getMessage();
        }
        String jurisdiction = env == null ? null : text(env, "jurisdiction");

        List<String> base = new ArrayList<>();
        MasterRecordDto baseRec = pick(masters, BASE_KEY, jurisdiction);
        String baseKey = baseRec == null ? "BUILT_IN_BASE" : BASE_KEY;
        base.addAll(baseRec == null ? BUILT_IN_BASE : itemsOf(baseRec));
        MasterRecordDto legacy = pick(masters, LEGACY_KEY, jurisdiction);

        if (env == null) {
            log.warn("CAD checklist for {}: deal envelope unreadable ({}) — the pre-product×security rule"
                    + " applies, labelled FALLBACK", applicationRef, fallbackReason);
            List<String> union = new ArrayList<>(base);
            if (legacy != null) union.addAll(itemsOf(legacy));
            return new CadChecklistResolution(dedupe(union),
                    "FALLBACK:" + (legacy == null ? "default" : LEGACY_KEY), "FALLBACK", fallbackReason, baseKey,
                    List.of());
        }

        List<Map<String, Object>> perFacility = new ArrayList<>();
        java.util.LinkedHashSet<String> keys = new java.util.LinkedHashSet<>();
        List<String> union = new ArrayList<>(base);
        boolean anyLegacy = false;
        boolean anyMatched = false;
        com.fasterxml.jackson.databind.JsonNode facilities = env.path("facilities");
        com.fasterxml.jackson.databind.JsonNode collaterals = env.path("collaterals");
        List<com.fasterxml.jackson.databind.JsonNode> facs = new ArrayList<>();
        facilities.forEach(facs::add);
        facs.sort(java.util.Comparator.comparingInt(f -> f.path("ordinal").asInt(0)));
        if (facs.isEmpty()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("facilityRef", "");
            row.put("note", "the deal envelope lists no facility");
            row.put("matchedKey", "LEGACY:" + (legacy == null ? "default" : LEGACY_KEY));
            row.put("tier", "LEGACY");
            perFacility.add(row);
            anyLegacy = true;
            keys.add("LEGACY:" + (legacy == null ? "default" : LEGACY_KEY));
            if (legacy != null) union.addAll(itemsOf(legacy));
        }
        for (com.fasterxml.jackson.databind.JsonNode f : facs) {
            String ft = upper(text(f, "facilityType"));
            Long facId = f.hasNonNull("id") ? f.get("id").asLong() : null;
            List<String> linked = new ArrayList<>();
            List<String> dealLevel = new ArrayList<>();
            for (com.fasterxml.jackson.databind.JsonNode col : collaterals) {
                String type = upper(text(col, "collateralType"));
                if (type == null) continue;
                boolean hasFac = col.hasNonNull("facilityId");
                if (hasFac && facId != null && col.get("facilityId").asLong() == facId) linked.add(type);
                else if (!hasFac) dealLevel.add(type);
            }
            String source;
            List<String> secs;
            if (!linked.isEmpty()) { secs = distinct(linked); source = "LINKED"; }
            else if (!dealLevel.isEmpty()) { secs = distinct(dealLevel); source = "DEAL_LEVEL"; }
            else { secs = List.of(NO_SECURITY); source = "NONE"; }

            List<Map<String, Object>> matches = new ArrayList<>();
            for (String sec : secs) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("security", sec);
                MasterRecordDto hit = null;
                String tier = null;
                if (ft != null) {
                    final String s = sec;
                    hit = facilityTypes.resolve(ft, k -> {
                        MasterRecordDto exact = pick(masters, k + ":" + s, jurisdiction);
                        return exact != null ? exact : pick(masters, k + ":*", jurisdiction);
                    });
                    if (hit != null) {
                        tier = hit.recordKey().endsWith(":*") ? "FACILITY_ANY_SECURITY" : "FACILITY_SECURITY";
                        String matchedFt = hit.recordKey().substring(0, hit.recordKey().lastIndexOf(':'));
                        if (!matchedFt.equalsIgnoreCase(ft)) {
                            m.put("facilityTypeResolvedTo", matchedFt);   // alias -> canonical, recorded
                        }
                    }
                }
                if (hit == null) {
                    hit = pick(masters, "*:" + sec, jurisdiction);
                    if (hit != null) tier = "ANY_FACILITY_SECURITY";
                }
                String matchedKey;
                if (hit != null) {
                    matchedKey = hit.recordKey();
                    anyMatched = true;
                    union.addAll(itemsOf(hit));
                } else {
                    tier = "LEGACY";
                    matchedKey = "LEGACY:" + (legacy == null ? "default" : LEGACY_KEY);
                    anyLegacy = true;
                    if (legacy != null) union.addAll(itemsOf(legacy));
                }
                m.put("matchedKey", matchedKey);
                m.put("tier", tier);
                keys.add(matchedKey);
                matches.add(m);
            }
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("facilityRef", text(f, "reference") == null ? "" : text(f, "reference"));
            row.put("facilityType", ft == null ? "" : ft);
            row.put("securitySource", source);
            row.put("securityTypes", secs);
            row.put("matches", matches);
            perFacility.add(row);
        }
        String basis = anyMatched ? (anyLegacy ? "MIXED" : "PRODUCT_SECURITY") : "LEGACY";
        return new CadChecklistResolution(dedupe(union), joinKeys(keys), basis, null, baseKey, perFacility);
    }

    /** The ACTIVE record for one exact key: the deal jurisdiction's override over the default. Null when absent or item-less. */
    private static MasterRecordDto pick(List<MasterRecordDto> masters, String key, String jurisdiction) {
        MasterRecordDto override = null;
        MasterRecordDto def = null;
        for (MasterRecordDto m : masters) {
            if (m.recordKey() == null || !m.recordKey().equalsIgnoreCase(key)) continue;
            // A record that carries no items LIST is not an authored checklist (an empty list IS one:
            // '*:NONE' — an unsecured facility needs no security documents).
            if (m.payload() == null || !(m.payload().get("items") instanceof List<?>)) continue;
            String j = m.jurisdiction();
            if (jurisdiction != null && jurisdiction.equalsIgnoreCase(j)) override = m;
            else if (j == null || j.isBlank()) def = m;
        }
        return override != null ? override : def;
    }

    private static List<String> itemsOf(MasterRecordDto m) {
        List<String> out = new ArrayList<>();
        if (m != null && m.payload() != null && m.payload().get("items") instanceof List<?> list) {
            for (Object o : list) {
                if (o != null && !String.valueOf(o).isBlank()) out.add(String.valueOf(o).trim());
            }
        }
        return out;
    }

    /** Order-preserving de-duplication by description (trimmed, case-insensitive). */
    private static List<String> dedupe(List<String> in) {
        java.util.LinkedHashMap<String, String> seen = new java.util.LinkedHashMap<>();
        for (String s : in) {
            if (s == null || s.isBlank()) continue;
            seen.putIfAbsent(s.trim().toLowerCase(java.util.Locale.ROOT), s.trim());
        }
        return new ArrayList<>(seen.values());
    }

    private static List<String> distinct(List<String> in) {
        return new ArrayList<>(new java.util.LinkedHashSet<>(in));
    }

    /** The matched keys joined; cad_cases.checklist_key is varchar(255), so an over-long join is cut and says so. */
    private static String joinKeys(java.util.Collection<String> keys) {
        String joined = String.join(" + ", keys);
        if (joined.length() <= 255) return joined;
        String cut = joined.substring(0, 225);
        int at = cut.lastIndexOf(" + ");
        return (at > 0 ? cut.substring(0, at) : cut) + " + …(" + keys.size() + " keys, see audit)";
    }

    private static String text(com.fasterxml.jackson.databind.JsonNode n, String field) {
        com.fasterxml.jackson.databind.JsonNode v = n == null ? null : n.get(field);
        return v == null || v.isNull() ? null : v.asText();
    }

    private static String upper(String s) {
        return s == null || s.isBlank() ? null : s.trim().toUpperCase(java.util.Locale.ROOT);
    }

    @Transactional(readOnly = true)
    public List<CadCase> inbox(String status) {
        return status == null ? cases.findAll() : cases.findByStatusOrderByCreatedAtAsc(status.toUpperCase());
    }

    @Transactional(readOnly = true)
    public CadCaseView view(Long caseId) {
        CadCase c = getCase(caseId);
        return new CadCaseView(c, items.findByCadCaseIdOrderByIdAsc(caseId), deviations.findByCadCaseIdOrderByCreatedAtDesc(caseId));
    }

    @Transactional
    public ChecklistItem updateItem(Long itemId, String status, String docRef, String comment, String actor) {
        ChecklistItem item = items.findById(itemId).orElseThrow(() -> ApiException.notFound("No item: " + itemId));
        item.setStatus(status.toUpperCase());
        item.setDocRef(docRef);
        item.setComment(comment);
        item.setUpdatedBy(actor);
        ChecklistItem saved = items.save(item);
        audit.human(actor, "CAD_ITEM_UPDATED", "CadItem", String.valueOf(itemId),
                "%s -> %s".formatted(item.getDescription(), status), Map.of("status", status));
        return saved;
    }

    // ---- sequential two-level waiver/deviation ----

    @Transactional
    public Deviation raiseDeviation(Long itemId, RaiseDeviationRequest req, String actor) {
        ChecklistItem item = items.findById(itemId).orElseThrow(() -> ApiException.notFound("No item: " + itemId));
        Deviation d = new Deviation();
        d.setCadCaseId(item.getCadCaseId());
        d.setChecklistItemId(itemId);
        d.setType(req.type().toUpperCase());
        d.setReason(req.reason());
        d.setStatus("PENDING_L1");
        d.setRaisedBy(actor);
        Deviation saved = deviations.save(d);
        item.setStatus("DEVIATION");
        items.save(item);
        CadCase c = getCase(item.getCadCaseId());
        c.setStatus("DEVIATION");
        cases.save(c);
        audit.human(actor, "CAD_DEVIATION_RAISED", "CadCase", String.valueOf(item.getCadCaseId()),
                "%s on '%s': %s".formatted(d.getType(), item.getDescription(), req.reason()),
                Map.of("type", d.getType()));
        // A raised deviation cannot clear itself: it needs two approvals, and neither may be the
        // raiser. Telling the approvers is therefore part of the control, not a courtesy — an audit
        // line alone leaves the case sitting in DEVIATION until somebody happens to look.
        safeNotify(new NotificationService.Enqueue("CAD_DEVIATION_RAISED", "CAD_DEVIATION_RAISED",
                "CadCase", String.valueOf(item.getCadCaseId()),
                "cad-deviation:" + saved.getId(), null,
                Map.of("borrower", c.getCounterpartyName() == null ? "" : c.getCounterpartyName(),
                        "reference", c.getApplicationRef() == null ? "" : c.getApplicationRef(),
                        "item", item.getDescription() == null ? "" : item.getDescription(),
                        "type", d.getType(),
                        "reason", req.reason() == null ? "" : req.reason(),
                        "raisedBy", actor == null ? "" : actor),
                null), actor);
        // Best-effort case-management mirror: a deviation/waiver approval task on the CAD
        // deviations queue. Advisory task tracking only — the CadCase / Deviation above is
        // authoritative and unchanged by this call.
        if (taskClient != null) {
            taskClient.createTask("CadCase", c.getApplicationRef(), "CAD_DEVIATION_APPROVAL",
                    "CAD_DEVIATIONS", null, "DEV:" + saved.getId(), null, actor,
                    Map.of("deviationId", saved.getId(), "cadCaseId", item.getCadCaseId(),
                            "checklistItemId", itemId, "type", d.getType()));
        }
        return saved;
    }

    @Transactional
    public Deviation decideDeviation(Long devId, boolean approve, String comment, String actor) {
        Deviation d = deviations.findById(devId).orElseThrow(() -> ApiException.notFound("No deviation: " + devId));
        if (actor.equalsIgnoreCase(d.getRaisedBy())) {
            throw ApiException.forbiddenAutonomy("Approver cannot be the raiser (segregation of duties)");
        }
        d.setDecisionComment(comment);
        if (!approve) {
            d.setStatus("REJECTED");
            audit.human(actor, "CAD_DEVIATION_REJECTED", "CadDeviation", String.valueOf(devId), "Rejected", Map.of());
            return deviations.save(d);
        }
        switch (d.getStatus()) {
            case "PENDING_L1" -> {
                d.setApproverL1(actor);
                d.setStatus("PENDING_L2");
                audit.human(actor, "CAD_DEVIATION_L1_APPROVED", "CadDeviation", String.valueOf(devId),
                        "Level-1 approved; pending level-2", Map.of());
            }
            case "PENDING_L2" -> {
                if (actor.equalsIgnoreCase(d.getApproverL1())) {
                    throw ApiException.forbiddenAutonomy("Level-2 approver must differ from level-1");
                }
                d.setApproverL2(actor);
                d.setStatus("APPROVED");
                ChecklistItem item = items.findById(d.getChecklistItemId()).orElseThrow();
                item.setStatus("WAIVED");
                items.save(item);
                audit.human(actor, "CAD_DEVIATION_APPROVED", "CadDeviation", String.valueOf(devId),
                        "Level-2 approved; item waived", Map.of());
            }
            default -> throw ApiException.conflict("Deviation already decided");
        }
        return deviations.save(d);
    }

    // ---- completion + limit release ----

    @Transactional
    public CadCaseView complete(Long caseId, String actor) {
        CadCase c = getCase(caseId);
        List<ChecklistItem> all = items.findByCadCaseIdOrderByIdAsc(caseId);
        List<ChecklistItem> unresolved = all.stream()
                .filter(ChecklistItem::isMandatory)
                .filter(i -> !RESOLVED.contains(i.getStatus()))
                .toList();
        if (!unresolved.isEmpty()) {
            throw ApiException.conflict("%d mandatory item(s) not complied/waived".formatted(unresolved.size()));
        }
        c.setStatus("COMPLETED");
        cases.save(c);
        audit.human(actor, "CAD_COMPLETED", "Application", c.getApplicationRef(),
                "All mandatory documentation complied/waived", Map.of("items", all.size()));
        return view(caseId);
    }

    @Transactional
    public CadCaseView limitRelease(Long caseId, LimitReleaseRequest req, String actor) {
        CadCase c = getCase(caseId);
        if (!"COMPLETED".equals(c.getStatus())) {
            throw ApiException.conflict("Complete the documentation checklist before limit release");
        }
        if (!(req.processingFeeAmortised() && req.lienMarked())) {
            throw ApiException.badRequest("Limit-release checklist incomplete (processing fee / lien)");
        }
        // OPTIONAL, DEFAULT-OFF MOE-perfection gate. Returns false (no block) unless the flow's
        // DOA_MATRIX config carries perfectionRequired=true — with the key absent (every seeded
        // pack today) this is byte-identical to the prior behaviour.
        if (perfection.limitReleaseBlocked(c.getApplicationRef())) {
            throw ApiException.conflict("MOE security perfection required before limit release — "
                    + "no COMPLETED PerfectionCase for " + c.getApplicationRef());
        }
        c.setStatus("LIMIT_RELEASED");
        cases.save(c);
        audit.human(actor, "CAD_LIMIT_RELEASE", "Application", c.getApplicationRef(),
                "Limit-release checklist complete", Map.of("lienMarked", req.lienMarked()));
        // REAL feed to limit-service: release (activate) the application's limit nodes so
        // disbursement can proceed. Governance SIDE-EFFECT of the already-committed CAD
        // release — a limit-service outage or a not-yet-built tree must never roll it back.
        LimitClient.AppStatusResultDto released =
                limits.releaseApplication(c.getApplicationRef(), "CAD limit release", actor);
        // THE NOTIFICATION IS SENT AFTER THIS CALL, AND SAYS WHAT ACTUALLY HAPPENED.
        //
        // It used to be enqueued BEFORE the release, with the fixed text "the limit release trigger
        // has fired ... disbursement can proceed". On a limit-service outage that mail went out while
        // the very next branch stamped LIMIT_RELEASE_SKIPPED ("limits NOT released") — ops were told
        // the opposite of the trail, and because the case is already LIMIT_RELEASED the retry then
        // 409s on the COMPLETED guard above. That is the same defect class this notification work
        // set out to remove (an assertion of something that did not happen), just relocated from the
        // audit trail into the outbox, where a human actually acts on it.
        //
        // So: success notifies CAD_LIMIT_RELEASE with the real node count; failure notifies a
        // DISTINCT event asking for the retry. Neither can claim the other's outcome. The dedupe key
        // carries the CASE id, not just the application: cpType=RENEWAL means several CAD cases per
        // application are expected, and keying on the application alone silently suppressed the
        // second case's mail entirely.
        boolean limitsActive = released.affectedCount() >= 0;
        if (!limitsActive) {
            audit.engine("LIMIT_RELEASE_SKIPPED", "Application", c.getApplicationRef(),
                    "limit-service unavailable; limits NOT released for %s (CAD stands, retry release)"
                            .formatted(c.getApplicationRef()),
                    Map.of("applicationRef", c.getApplicationRef(), "outcome", "SKIPPED"));
            safeNotify(new NotificationService.Enqueue(
                    "CAD_LIMIT_RELEASE_RETRY", "CAD_LIMIT_RELEASE_RETRY",
                    "Application", c.getApplicationRef(),
                    "cad-limit-release-retry:" + caseId, null,
                    Map.of("borrower", c.getCounterpartyName() == null ? "" : c.getCounterpartyName(),
                            "reference", c.getApplicationRef() == null ? "" : c.getApplicationRef(),
                            "caseId", String.valueOf(caseId)),
                    null), actor);
        } else {
            safeNotify(new NotificationService.Enqueue("CAD_LIMIT_RELEASE", "CAD_LIMIT_RELEASE",
                    "Application", c.getApplicationRef(),
                    "cad-limit-release:" + caseId, null,
                    Map.of("borrower", c.getCounterpartyName() == null ? "" : c.getCounterpartyName(),
                            "reference", c.getApplicationRef() == null ? "" : c.getApplicationRef(),
                            "lienMarked", String.valueOf(req.lienMarked()),
                            // Supplied because the shipped template consumes it. A declared-but-absent
                            // token renders as empty text ("( facility/ies)") and no `{{` guard can
                            // catch it, because the token IS consumed — it just has nothing to say.
                            "facilityCount", String.valueOf(released.totalNodes())),
                    null), actor);
        }
        if (limitsActive) {
            audit.engine("LIMIT_RELEASE_TRIGGER", "Application", c.getApplicationRef(),
                    "CAD released %d/%d limit node(s) for %s -> limit-service".formatted(
                            released.affectedCount(), released.totalNodes(), c.getApplicationRef()),
                    Map.of("applicationRef", c.getApplicationRef(),
                            "releasedCount", released.affectedCount(),
                            "totalNodes", released.totalNodes()));
        }
        return view(caseId);
    }

    private CadCase getCase(Long id) {
        return cases.findById(id).orElseThrow(() -> ApiException.notFound("No CAD case: " + id));
    }
}
