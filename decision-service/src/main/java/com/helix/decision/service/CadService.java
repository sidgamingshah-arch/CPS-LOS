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
import com.helix.common.web.HumanText;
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

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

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

    /** The lifecycle kill switch shared with {@link DecisionService}: false drops the WITHDRAWN guard. */
    @org.springframework.beans.factory.annotation.Value("${helix.decision.lifecycle-sync.enabled:true}")
    private boolean lifecycleSyncEnabled = true;

    /**
     * The roles that may COMPLETE a CAD case and RELEASE its limits — the credit-administration checker.
     * The same set as {@link NotingService}'s CAD authority. (A {@code ProtectedAction} entry in
     * helix-common's catalogue is the eventual home; until then the set is held here and resolved through
     * the same ACTOR_ROLE directory, under the same governed outage posture as {@code ActorDirectory.require}.)
     */
    static final java.util.Set<String> CAD_CHECKER_ROLES = java.util.Set.of("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN");

    /** The ACTOR_ROLE directory (fail-closed posture by default). */
    private final com.helix.common.rbac.ActorDirectory roles;
    /** The credit decisions of record — a limit release needs an APPROVED one. */
    private final com.helix.decision.repo.CreditDecisionRepository decisions;

    /**
     * The lifecycle OUTBOX (LIFECYCLE-PLAN §12.2): a CAD completion / limit release writes its workflow evidence row
     * IN ITS OWN transaction ({@link LifecycleNotifier} delivers it after the commit; the sweep retries).
     */
    @org.springframework.beans.factory.annotation.Autowired
    private LifecycleOutbox lifecycleOutbox;

    /**
     * BDB week 3 (review b-correctness-3): the credit-route lock, taken around {@link #initiate}'s persist. An override
     * of an automated approval holds it from its "no CAD case yet" check to its route, so a case is either written
     * before that check (the override is then 409 AUTO_APPROVAL_IN_CAD) or after the override's act (and is opened for
     * the decision that act left). Lazy: DecisionService is not a construction-time dependency of this service.
     */
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<DecisionService> decisionService;

    public CadService(CadCaseRepository cases, ChecklistItemRepository items, DeviationRepository deviations,
                      UpstreamClient upstream, LimitClient limits, AuditService audit,
                      PerfectionService perfection, NotificationService notifications,
                      FacilityTypeResolver facilityTypes, PlatformTransactionManager txManager,
                      com.helix.common.rbac.ActorDirectory roles,
                      com.helix.decision.repo.CreditDecisionRepository decisions,
                      @org.springframework.beans.factory.annotation.Autowired(required = false)
                      com.helix.common.workflow.TaskClient taskClient) {
        this.roles = roles;
        this.decisions = decisions;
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
        requireNamedActor(actor, "open a CAD case");
        CadChecklistResolution res = resolveChecklist(req.applicationRef());
        if (res.items().isEmpty()) {
            // Never reachable with the shipped base documents (CAD_BASE, or the built-in base list when
            // that record is absent) — but a case with nothing on its checklist would COMPLETE at once
            // and open the limit-release trigger with nothing perfected, so it is refused, not opened.
            throw ApiException.conflict("CAD checklist for " + req.applicationRef() + " resolved to NO items ("
                    + res.checklistKey() + ") — a CAD case cannot open with nothing to perfect; author the"
                    + " CHECKLIST_MASTER records it names");
        }
        // The upstream reads above run outside the lock; the lock is taken before the one short transaction (never
        // while a connection is held), as the override takes it before its own.
        DecisionService routes = decisionService == null ? null : decisionService.getIfAvailable();
        try (com.helix.common.db.ClusterLock.Held held = routes == null ? null
                : routes.acquireRouteLock(req.applicationRef())) {
            return txTemplate.execute(status -> persistInitiated(req, actor, res));
        }
    }

    private CadCaseView persistInitiated(InitiateCadRequest req, String actor, CadChecklistResolution res) {
        CadCase c = new CadCase();
        c.setApplicationRef(req.applicationRef());
        c.setCounterpartyName(req.counterpartyName());
        c.setCpType(req.cpType() == null ? "NEW" : req.cpType().toUpperCase());
        c.setStatus("CHECKLIST");
        c.setCreatedBy(actor);
        c.setChecklistKey(res.checklistKey());
        // The decision this case is opened for: the application's LATEST credit decision — the very row
        // limitRelease gates on — when that row is itself a sanction (DECIDED APPROVE / CONDITIONAL_APPROVE).
        // Local rows only, no HTTP inside this transaction. Null otherwise: a case opened while a re-route is
        // PENDING (or after a REFER / DECLINE) is tied to no decision, so workflow binds it by time as before,
        // never to the approval that re-route is superseding.
        com.helix.decision.entity.CreditDecision latest = decisions
                .findFirstByApplicationReferenceOrderByCreatedAtDesc(req.applicationRef()).orElse(null);
        c.setDecisionId(isSanction(latest) ? latest.getId() : null);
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
        detail.put("caseId", saved.getId());
        detail.put("decisionId", saved.getDecisionId());
        detail.put("checklistKey", c.getChecklistKey());
        detail.put("items", itemList.size());
        detail.put("basis", res.basis());
        if (res.reason() != null) detail.put("reason", res.reason());
        detail.put("baseKey", res.baseKey());
        detail.put("facilities", res.facilities());
        // Every collateral of the envelope and how it was attached — none goes unaccounted for.
        detail.put("collaterals", res.collaterals());
        audit.human(actor, "CAD_INITIATED", "Application", req.applicationRef(),
                "Opened CAD case (%s) with %d checklist items from %s (basis %s)".formatted(
                        c.getCpType(), itemList.size(), c.getChecklistKey(), res.basis()),
                detail);
        return view(saved.getId());
    }

    /** The outcomes that make a DECIDED credit decision a sanction. */
    private static final java.util.Set<String> APPROVING = java.util.Set.of("APPROVE", "CONDITIONAL_APPROVE");

    /**
     * Whether {@code d} is a sanction: DECIDED with APPROVE / CONDITIONAL_APPROVE. The one predicate behind both
     * the decision a CAD case is opened for ({@link #persistInitiated}: the application's latest decision, when it
     * is a sanction, else NULL) and the limit-release gate ({@link #limitRelease}: the latest decision must be
     * one, and must be the case's own). V99.7.48 backfills pre-existing cases by the same rule, against the
     * application's newest decision created at or before the case.
     */
    static boolean isSanction(com.helix.decision.entity.CreditDecision d) {
        return d != null && d.getId() != null && "DECIDED".equals(d.getStatus())
                && d.getOutcome() != null && APPROVING.contains(d.getOutcome());
    }

    /**
     * The detail of a CAD act's audit line: the case and the decision it was opened for, verbatim (decisionId
     * null on a case tied to no decision), then the act's own facts.
     */
    private static Map<String, Object> actDetail(CadCase c, String key, Object value) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("caseId", c.getId());
        detail.put("decisionId", c.getDecisionId());
        detail.put(key, value);
        return detail;
    }

    // ============================================================ checklist by product × security

    /** Record key of the product-agnostic base documents every CAD case carries. */
    static final String BASE_KEY = "CAD_BASE";
    /** The pre-product×security record — kept unchanged; the LEGACY rule names it EXACTLY. */
    static final String LEGACY_KEY = "CORP_TERM_LOAN_SECURED";
    /** Security token for a facility with no collateral at all (deliberately not "UNSECURED": no 'SECURED' substring). */
    static final String NO_SECURITY = "NONE";
    /** Conservative built-in base documents, used only when the CAD_BASE record is absent. */
    private static final List<String> BUILT_IN_BASE = List.of("Sanction letter", "Facility agreement", "Board resolution");

    /**
     * The resolved checklist: the items (base documents first, then each facility's product and security
     * documents in facility order, de-duplicated by description), the {@code checklistKey} persisted on
     * the case (the matched keys joined), the overall {@code basis}, the per-facility basis and every
     * collateral of the envelope with how it was attached, for the audit.
     *
     * <p>{@code basis} names what actually resolved the list:</p>
     * <ul>
     *   <li>{@code PRODUCT_SECURITY} — every security of every facility found a security-specific record,
     *       and every facility's PRODUCT is named by a record that resolved ({@code <FT>:*} or a
     *       {@code <FT>:<SEC>});</li>
     *   <li>{@code WILDCARD} — no security fell back to LEGACY, but at least one facility's product is
     *       named by no record that resolved: its documents came only from the product-agnostic
     *       {@code *:<SEC>} records (an unknown product whose security hits {@code *:CASH} / {@code *:NONE}).
     *       This value is new: such a deal used to be reported {@code PRODUCT_SECURITY}, which claimed a
     *       product resolution that never happened;</li>
     *   <li>{@code MIXED} — something matched, but at least one security fell back to LEGACY;</li>
     *   <li>{@code LEGACY} — nothing matched.</li>
     * </ul>
     * <p>Each facility row carries its own {@code basis} by the same rule. There is no FALLBACK any more:
     * a deal origination does not hold is a 404, and an unreadable envelope or CHECKLIST_MASTER is a 502 —
     * nothing is opened on a labelled guess (see {@link #isLabelledFallback} for cases opened that way
     * before).</p>
     */
    record CadChecklistResolution(List<String> items, String checklistKey, String basis, String reason,
                                  String baseKey, List<Map<String, Object>> facilities,
                                  List<Map<String, Object>> collaterals) {
    }

    /** The pre-fix labelled fallbacks a case may still carry as its key; such a case cannot complete or release. */
    static boolean isLabelledFallback(String checklistKey) {
        return checklistKey != null
                && (checklistKey.startsWith("FALLBACK:") || checklistKey.startsWith("CONFIG_UNAVAILABLE"));
    }

    /**
     * Resolve the checklist for a deal, in TWO dimensions per facility, and take their UNION:
     * <ul>
     *   <li><b>product</b> documents — the facility type's own list {@code <FT>:*} (alias-resolved
     *       {@code LITERAL_THEN_CANONICAL} through {@link FacilityTypeResolver}, so {@code LC} reaches
     *       {@code LETTER_OF_CREDIT:*}, and the resolution is recorded);</li>
     *   <li><b>security</b> documents, for EACH security type attached — {@code <FT>:<SEC>} (alias-resolved),
     *       else {@code *:<SEC>}, else the LEGACY record {@value #LEGACY_KEY}, labelled.</li>
     * </ul>
     * Resolution used to pick ONE record per (facility, security), and a product-only {@code <FT>:*}
     * outranked {@code *:<SEC>} and LEGACY — so a guarantee secured by property got only its
     * counter-indemnity (no mortgage, title or valuation) and one secured by a deposit no lien letter,
     * reported as fully resolved.
     *
     * <p>A facility's security types are every collateral LINKED to it, PLUS every deal-level (unlinked)
     * collateral, PLUS every ORPHANED collateral (one whose {@code facilityId} is not a facility of the
     * envelope — its facility was removed, or the id was never valid). Deal-level collateral used to count
     * only for a facility with nothing linked, and an orphan for nothing at all, so a cash margin beside a
     * linked mortgage, or the property behind a removed facility, vanished from the checklist. Every
     * collateral of the envelope is listed in the result with how it was attached; {@value #NO_SECURITY}
     * when a facility has none at all. A jurisdiction override of a key beats its default.</p>
     *
     * <p>STRICT reads, before anything is saved: the CHECKLIST_MASTER through
     * {@link UpstreamClient#mastersStrict} (502 on an outage; 409 when config holds no record at all — a
     * case cannot be perfected against built-in documents alone), the envelope 404 when origination holds
     * no such application and 502 on any other failure.</p>
     */
    CadChecklistResolution resolveChecklist(String applicationRef) {
        List<MasterRecordDto> masters = upstream.mastersStrict("CHECKLIST_MASTER");
        if (masters == null || masters.isEmpty()) {
            throw ApiException.conflict("CHECKLIST_MASTER holds no ACTIVE record — no CAD case is opened for "
                    + applicationRef + ": its documentation could only be the built-in base documents, with no"
                    + " security document at all (author the CHECKLIST_MASTER records)");
        }
        com.fasterxml.jackson.databind.JsonNode env;
        try {
            env = upstream.envelopeJson(applicationRef);
        } catch (ApiException e) {
            if (e.getStatus() == org.springframework.http.HttpStatus.NOT_FOUND) {
                throw ApiException.notFound("No application " + applicationRef + " in origination — no CAD case is"
                        + " opened for a deal that does not exist");
            }
            throw e;   // 502 — origination unavailable; nothing opened on a guess
        }
        if (env == null || env.isNull()) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service returned no deal envelope for " + applicationRef + " — no CAD case opened");
        }
        String jurisdiction = text(env, "jurisdiction");

        List<String> base = new ArrayList<>();
        MasterRecordDto baseRec = pick(masters, BASE_KEY, jurisdiction);
        String baseKey = baseRec == null ? "BUILT_IN_BASE" : BASE_KEY;
        base.addAll(baseRec == null ? BUILT_IN_BASE : itemsOf(baseRec));
        MasterRecordDto legacy = pick(masters, LEGACY_KEY, jurisdiction);
        String legacyKey = "LEGACY:" + (legacy == null ? "default" : LEGACY_KEY);

        List<Map<String, Object>> perFacility = new ArrayList<>();
        java.util.LinkedHashSet<String> keys = new java.util.LinkedHashSet<>();
        List<String> union = new ArrayList<>(base);
        boolean anyLegacy = false;
        boolean anyMatched = false;
        // A facility whose product no resolved record names (no <FT>:* and no <FT>:<SEC>): whatever it
        // carries came from the product-agnostic *:<SEC> records (or LEGACY), never from its product.
        boolean anyProductUnnamed = false;
        List<com.fasterxml.jackson.databind.JsonNode> facs = new ArrayList<>();
        env.path("facilities").forEach(facs::add);
        facs.sort(java.util.Comparator.comparingInt(f -> f.path("ordinal").asInt(0)));
        java.util.Set<Long> facilityIds = new java.util.HashSet<>();
        for (com.fasterxml.jackson.databind.JsonNode f : facs) {
            if (f.hasNonNull("id")) facilityIds.add(f.get("id").asLong());
        }

        // Every collateral of the envelope, and how it attaches: LINKED (to one facility of the deal),
        // DEAL_LEVEL (no facility) or ORPHANED (a facility id the deal does not have) — the latter two
        // apply to EVERY facility.
        List<Map<String, Object>> collateralLedger = new ArrayList<>();
        List<String> dealWide = new ArrayList<>();
        boolean anyDealLevel = false;
        boolean anyOrphan = false;
        for (com.fasterxml.jackson.databind.JsonNode col : env.path("collaterals")) {
            String type = upper(text(col, "collateralType"));
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("id", col.hasNonNull("id") ? col.get("id").asLong() : null);
            row.put("facilityId", col.hasNonNull("facilityId") ? col.get("facilityId").asLong() : null);
            row.put("collateralType", type);
            String attachment;
            if (!col.hasNonNull("facilityId")) {
                attachment = "DEAL_LEVEL";
                anyDealLevel = true;
            } else if (facilityIds.contains(col.get("facilityId").asLong())) {
                attachment = "LINKED";
            } else {
                attachment = "ORPHANED";
                anyOrphan = true;
            }
            row.put("attachment", attachment);
            collateralLedger.add(row);
            if (type != null && !"LINKED".equals(attachment)) dealWide.add(type);
        }

        if (facs.isEmpty()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("facilityRef", "");
            row.put("note", "the deal envelope lists no facility");
            row.put("securityTypes", distinct(dealWide));
            row.put("matchedKey", legacyKey);
            row.put("tier", "LEGACY");
            row.put("basis", "LEGACY");
            perFacility.add(row);
            anyLegacy = true;
            keys.add(legacyKey);
            if (legacy != null) union.addAll(itemsOf(legacy));
        }
        for (com.fasterxml.jackson.databind.JsonNode f : facs) {
            String ft = upper(text(f, "facilityType"));
            Long facId = f.hasNonNull("id") ? f.get("id").asLong() : null;
            List<String> linked = new ArrayList<>();
            for (com.fasterxml.jackson.databind.JsonNode col : env.path("collaterals")) {
                String type = upper(text(col, "collateralType"));
                if (type != null && facId != null && col.hasNonNull("facilityId")
                        && col.get("facilityId").asLong() == facId) {
                    linked.add(type);
                }
            }
            List<String> all = new ArrayList<>(linked);
            all.addAll(dealWide);
            List<String> secs = all.isEmpty() ? List.of(NO_SECURITY) : distinct(all);
            List<String> sources = new ArrayList<>();
            if (!linked.isEmpty()) sources.add("LINKED");
            if (anyDealLevel) sources.add("DEAL_LEVEL");
            if (anyOrphan) sources.add("ORPHANED");
            String source = all.isEmpty() ? "NONE" : String.join("+", sources);

            // ---- the PRODUCT dimension: <FT>:* ----
            Map<String, Object> product = new LinkedHashMap<>();
            MasterRecordDto productHit = ft == null ? null : facilityTypes.resolve(ft, k -> pick(masters, k + ":*", jurisdiction));
            boolean productNamed = productHit != null;
            boolean facLegacy = false;
            boolean facMatched = productHit != null;
            if (productHit != null) {
                product.put("matchedKey", productHit.recordKey());
                product.put("tier", "FACILITY_PRODUCT");
                String matchedFt = productHit.recordKey().substring(0, productHit.recordKey().lastIndexOf(':'));
                if (!matchedFt.equalsIgnoreCase(ft)) product.put("facilityTypeResolvedTo", matchedFt);
                keys.add(productHit.recordKey());
                union.addAll(itemsOf(productHit));
                anyMatched = true;
            } else {
                product.put("matchedKey", null);
                product.put("tier", "NONE");
            }

            // ---- the SECURITY dimension: <FT>:<SEC> > *:<SEC> > LEGACY, for EACH security ----
            List<Map<String, Object>> matches = new ArrayList<>();
            for (String sec : secs) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("security", sec);
                MasterRecordDto hit = null;
                String tier = null;
                if (ft != null) {
                    hit = facilityTypes.resolve(ft, k -> pick(masters, k + ":" + sec, jurisdiction));
                    if (hit != null) {
                        tier = "FACILITY_SECURITY";
                        productNamed = true;
                        String matchedFt = hit.recordKey().substring(0, hit.recordKey().lastIndexOf(':'));
                        if (!matchedFt.equalsIgnoreCase(ft)) m.put("facilityTypeResolvedTo", matchedFt);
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
                    facMatched = true;
                    union.addAll(itemsOf(hit));
                } else {
                    tier = "LEGACY";
                    matchedKey = legacyKey;
                    anyLegacy = true;
                    facLegacy = true;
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
            row.put("product", product);
            row.put("matches", matches);
            if (!productNamed) anyProductUnnamed = true;
            row.put("productNamed", productNamed);
            row.put("basis", basisOf(facMatched, facLegacy, !productNamed));
            perFacility.add(row);
        }
        String basis = basisOf(anyMatched, anyLegacy, anyProductUnnamed);
        String reason = anyOrphan
                ? "ORPHANED_COLLATERAL: collateral references a facility the deal does not have — applied to every"
                        + " facility as deal-level"
                : null;
        return new CadChecklistResolution(dedupe(union), joinKeys(keys), basis, reason, baseKey, perFacility,
                collateralLedger);
    }

    /**
     * The basis vocabulary of {@link CadChecklistResolution#basis()}: LEGACY when nothing matched, MIXED
     * when something matched and a security fell back to LEGACY, WILDCARD when nothing fell back but a
     * facility's product is named by no resolved record (only {@code *:<SEC>} spoke for it), else
     * PRODUCT_SECURITY.
     */
    static String basisOf(boolean matched, boolean legacy, boolean productUnnamed) {
        if (!matched) return "LEGACY";
        if (legacy) return "MIXED";
        return productUnnamed ? "WILDCARD" : "PRODUCT_SECURITY";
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

    /**
     * The CAD cases of ONE deal (oldest first), optionally narrowed to a status. A blank
     * {@code applicationRef} is the book-wide {@link #inbox(String)}, byte-identical. A deal with no case
     * answers an empty list — "none opened yet", never a 404. Read-only.
     */
    @Transactional(readOnly = true)
    public List<CadCase> inbox(String status, String applicationRef) {
        if (applicationRef == null || applicationRef.isBlank()) {
            return inbox(status);
        }
        List<CadCase> rows = cases.findByApplicationRefOrderByIdAsc(applicationRef.trim());
        if (status == null) {
            return rows;
        }
        String wanted = status.toUpperCase();
        return rows.stream().filter(c -> wanted.equals(c.getStatus())).toList();
    }

    @Transactional(readOnly = true)
    public CadCaseView view(Long caseId) {
        CadCase c = getCase(caseId);
        return new CadCaseView(c, items.findByCadCaseIdOrderByIdAsc(caseId), deviations.findByCadCaseIdOrderByCreatedAtDesc(caseId));
    }

    /** 400 when no named actor: every CAD write is attributed — there is no default principal any more. */
    private static void requireNamedActor(String actor, String what) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to " + what + " — a CAD write is never attributed to"
                    + " a default principal");
        }
    }

    /**
     * The CAD CHECKER gate on complete and limit release: the actor must hold one of
     * {@link #CAD_CHECKER_ROLES} in the ACTOR_ROLE directory. Under the default FAIL-CLOSED posture an
     * unreachable directory is a 403 ({@code rolesFor} throws); under the governed fail-open posture the
     * act is allowed loudly, exactly as {@code ActorDirectory.require} does — the SoD rule still applies.
     */
    private void requireCadChecker(String actor, String what) {
        requireNamedActor(actor, what);
        java.util.Set<String> held = roles.rolesFor(actor);
        if (held == null) {
            log.warn("ACTOR_ROLE directory unavailable under the governed fail-open posture — allowing '{}' to {}",
                    actor, what);
            return;
        }
        if (held.stream().noneMatch(CAD_CHECKER_ROLES::contains)) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' may not " + what + ": it needs one of "
                    + HumanText.sorted(CAD_CHECKER_ROLES) + " (holds " + HumanText.sorted(held) + ") — see the ACTOR_ROLE master");
        }
    }

    /**
     * MAKER ≠ CHECKER: whoever made a checklist item resolved — complied it, or raised the deviation that
     * waived it — cannot also complete the case or release its limits. 403 naming the item.
     */
    private void requireNotAMaker(String actor, Long caseId, List<ChecklistItem> all, String what) {
        for (ChecklistItem i : all) {
            if ("COMPLIED".equals(i.getStatus()) && i.getUpdatedBy() != null && i.getUpdatedBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' complied checklist item '" + i.getDescription()
                        + "' and cannot also " + what + " (maker-checker)");
            }
        }
        for (Deviation d : deviations.findByCadCaseIdOrderByCreatedAtDesc(caseId)) {
            if ("APPROVED".equals(d.getStatus()) && d.getRaisedBy() != null && d.getRaisedBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' raised the " + d.getType() + " that waived"
                        + " checklist item #" + d.getChecklistItemId() + " and cannot also " + what + " (maker-checker)");
            }
        }
    }

    /**
     * A case opened for a decision the application's CURRENT credit decision has superseded (a re-route, pending or
     * decided, after the sanction the case was opened for) belongs to a closed cycle: workflow treats its acts as
     * STALE, and its limits cannot be released ({@link #limitRelease}). Every state-moving CAD write on it — an item
     * update, a deviation raised or decided, the completion — is therefore refused too: 409 {@code CAD_CASE_SUPERSEDED}
     * naming the case's decision and the current one, before anything is written. Reads stay open. A case tied to no
     * decision (NULL: legacy, or opened while a re-route was pending) keeps today's behaviour (bound by time).
     * Local rows only: no HTTP, so it is safe inside the caller's transaction.
     */
    private void refuseSuperseded(CadCase c, String what) {
        if (c == null || c.getDecisionId() == null) return;
        com.helix.decision.entity.CreditDecision current = decisions
                .findFirstByApplicationReferenceOrderByCreatedAtDesc(c.getApplicationRef()).orElse(null);
        if (current != null && c.getDecisionId().equals(current.getId())) return;
        String now = current == null ? "none (the application holds no credit decision)"
                : "#" + current.getId() + " (" + current.getStatus()
                + (current.getOutcome() == null || current.getOutcome().isBlank() ? "" : " " + current.getOutcome()) + ")";
        throw ApiException.conflict("CAD_CASE_SUPERSEDED: CAD case #" + c.getId() + " was opened for decision #"
                + c.getDecisionId() + "; the application's current credit decision is " + now + " — the case belongs to"
                + " a superseded cycle, so it cannot " + what + " and nothing was recorded; open a new CAD case for "
                + c.getApplicationRef() + " (the case stays readable)");
    }

    /** 409 {@code CAD_CASE_CLOSED} when the case is already COMPLETED or LIMIT_RELEASED. Local only. */
    private static void refuseClosedCase(CadCase c, String what) {
        if ("COMPLETED".equals(c.getStatus()) || "LIMIT_RELEASED".equals(c.getStatus())) {
            throw ApiException.conflict("CAD_CASE_CLOSED: CAD case #" + c.getId() + " is already " + c.getStatus()
                    + ", so it cannot be " + what + " again; nothing was recorded");
        }
    }

    /**
     * 409 {@code APPLICATION_WITHDRAWN} when origination's status of record is WITHDRAWN; 502 (or origination's own
     * 404) when it cannot be read. HTTP — called outside any transaction. A no-op with the lifecycle sync switched
     * off, as decision-service's route / decide guard is.
     */
    private void refuseWithdrawnApplication(String reference, String act) {
        if (!lifecycleSyncEnabled) return;
        UpstreamClient.LoanApplicationRefDto app = upstream.applicationStrict(reference);
        if ("WITHDRAWN".equals(app.status())) {
            throw ApiException.conflict(("APPLICATION_WITHDRAWN: %s is WITHDRAWN in origination-service%s, so it"
                    + " cannot %s; nothing was recorded").formatted(reference,
                    app.statusAttributedTo() == null || app.statusAttributedTo().isBlank() ? ""
                            : " (withdrawn by " + app.statusAttributedTo() + ")", act));
        }
    }

    /** A case opened on the pre-fix labelled fallback (FALLBACK / CONFIG_UNAVAILABLE) perfects nothing real. */
    private static void refuseLabelledFallback(CadCase c, String what) {
        if (isLabelledFallback(c.getChecklistKey())) {
            throw ApiException.conflict("CAD case #" + c.getId() + " was opened on a labelled fallback ("
                    + c.getChecklistKey() + ") — its checklist was never resolved against the deal and the"
                    + " CHECKLIST_MASTER, so it cannot " + what + "; open a fresh case for " + c.getApplicationRef());
        }
    }

    /**
     * The statuses a direct item update may write. WAIVED is deliberately absent — a waiver is the outcome of
     * the two-level deviation flow ({@link #raiseDeviation} → L1 → L2, raiser ≠ approver, L1 ≠ L2), and
     * accepting it here let ANY named actor waive a mandatory document in one call. DEVIATION is absent too:
     * it is the state {@link #raiseDeviation} puts an item in, alongside the Deviation record explaining it.
     */
    static final java.util.Set<String> DIRECT_ITEM_STATUSES = java.util.Set.of("PENDING", "COMPLIED");

    @Transactional
    public ChecklistItem updateItem(Long itemId, String status, String docRef, String comment, String actor) {
        requireNamedActor(actor, "update a CAD checklist item");
        String target = status == null ? "" : status.trim().toUpperCase(java.util.Locale.ROOT);
        if ("WAIVED".equals(target)) {
            throw ApiException.forbiddenAutonomy("A CAD checklist item cannot be set to WAIVED directly — a waiver"
                    + " goes through the two-level deviation flow (POST /api/cad/items/" + itemId + "/deviation,"
                    + " then an L1 and a different L2 approver, neither of them the raiser)");
        }
        if (!DIRECT_ITEM_STATUSES.contains(target)) {
            throw ApiException.badRequest("Checklist item status '" + status + "' is not one a direct update may"
                    + " write (allowed: " + HumanText.sorted(DIRECT_ITEM_STATUSES) + "; a deviation or a"
                    + " waiver goes through POST /api/cad/items/" + itemId + "/deviation)");
        }
        // The CAD maker lane (soft gate, see ProtectedAction.CAD_ITEM_UPDATE): a positively-recognised actor
        // whose roles are ALL outside it (RM, ANALYST, COMPLIANCE, a sanctioning authority) is a 403.
        // Same rule as ActorDirectory.requireRecognised, with a CAD-specific refusal (its shared message speaks
        // of origination). Outage: fail-closed is rolesFor's 403; fail-open (null) and an unroled actor pass.
        java.util.Set<String> held = roles.rolesFor(actor);
        if (held != null && !held.isEmpty()) {
            java.util.Set<String> permitted = roles.allowedRolesFor(com.helix.common.rbac.ProtectedAction.CAD_ITEM_UPDATE);
            if (held.stream().noneMatch(permitted::contains)) {
                throw ApiException.forbiddenAutonomy("Actor '" + actor + "' holds only roles outside the CAD maker"
                        + " lane and may not perform " + com.helix.common.rbac.ProtectedAction.CAD_ITEM_UPDATE.key()
                        + " (needs one of " + HumanText.sorted(permitted) + "; has " + HumanText.sorted(held) + ") — see the ACTOR_ROLE + ACTION_ROLE"
                        + " masters");
            }
        }
        // Theme R: a LOGIN_POLICY step-up on cad-item-update needs the person's recent re-authentication (OFF as shipped).
        roles.requireStepUp(actor, com.helix.common.rbac.ProtectedAction.CAD_ITEM_UPDATE);
        ChecklistItem item = items.findById(itemId).orElseThrow(() -> ApiException.notFound("No item: " + itemId));
        refuseSuperseded(cases.findById(item.getCadCaseId()).orElse(null), "update checklist item #" + itemId);
        if ("WAIVED".equals(item.getStatus())) {
            throw ApiException.conflict("Checklist item #" + itemId + " was WAIVED through an approved deviation —"
                    + " a direct update cannot re-open or overwrite a two-level waiver");
        }
        status = target;
        item.setStatus(target);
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
        requireNamedActor(actor, "raise a CAD deviation");
        ChecklistItem item = items.findById(itemId).orElseThrow(() -> ApiException.notFound("No item: " + itemId));
        refuseSuperseded(cases.findById(item.getCadCaseId()).orElse(null),
                "raise a deviation on checklist item #" + itemId);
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

    /** The deviation statuses still awaiting a decision at their level — the only ones a rejection may dispose of. */
    static final java.util.Set<String> PENDING_DEVIATION_STATUSES = java.util.Set.of("PENDING_L1", "PENDING_L2");

    @Transactional
    public Deviation decideDeviation(Long devId, boolean approve, String comment, String actor) {
        requireNamedActor(actor, "decide a CAD deviation");
        // G1: two eligible approvers deciding one deviation at once are serialised BEFORE the first read,
        // so the second re-reads the first one's decision (its level moved, or it is decided -> 409).
        keyedLock.lock("cad-deviation", devId);
        Deviation d = deviations.findById(devId).orElseThrow(() -> ApiException.notFound("No deviation: " + devId));
        if (actor.equalsIgnoreCase(d.getRaisedBy())) {
            throw ApiException.forbiddenAutonomy("Approver cannot be the raiser (segregation of duties)");
        }
        refuseSuperseded(cases.findById(d.getCadCaseId()).orElse(null), "decide CAD deviation #" + devId);
        if (!approve) {
            // A rejection disposes of a deviation that is still PENDING its level (L1 or L2) — nothing else.
            // There used to be no status guard here: an L2-APPROVED deviation (its item already WAIVED) could
            // be "rejected" afterwards, leaving a REJECTED deviation beside a WAIVED item and re-closing its
            // mirror; a REJECTED one could be rejected again, overwriting the first rejection's comment.
            if (!PENDING_DEVIATION_STATUSES.contains(d.getStatus())) {
                throw ApiException.conflict("CAD deviation #" + devId + " is " + d.getStatus() + " — only a deviation"
                        + " still pending its level-1 or level-2 decision can be rejected"
                        + ("APPROVED".equals(d.getStatus())
                        ? " (it was approved at both levels and its checklist item is WAIVED)" : ""));
            }
            d.setDecisionComment(comment);
            d.setStatus("REJECTED");
            audit.human(actor, "CAD_DEVIATION_REJECTED", "CadDeviation", String.valueOf(devId), "Rejected", Map.of());
            Deviation rejected = deviations.save(d);
            closeDeviationMirror(rejected, actor);
            return rejected;
        }
        d.setDecisionComment(comment);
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
        Deviation saved = deviations.save(d);
        if ("APPROVED".equals(saved.getStatus())) {
            closeDeviationMirror(saved, actor);
        }
        return saved;
    }

    /**
     * The deviation is disposed of (L2-approved or rejected): its CAD_DEVIATION_APPROVAL mirror closes as THIS
     * service on behalf of the decider — it used to stay open forever (nothing ever completed a {@code DEV:} row).
     * Best-effort: {@link com.helix.common.workflow.TaskClient#closeMirrorAfterCommit} closes only once this transaction commits, never throws, and a refusal is logged
     * and stamped QUEUE_MIRROR_CLOSE_FAILED on this service's trail.
     */
    private void closeDeviationMirror(Deviation d, String actor) {
        if (taskClient == null || d == null || d.getId() == null) return;
        CadCase c = cases.findById(d.getCadCaseId()).orElse(null);
        if (c == null || c.getApplicationRef() == null) return;
        taskClient.closeMirrorAfterCommit(DecisionQueueMirror.deviationClose(d, c.getApplicationRef(), actor));
    }

    // ---- completion + limit release ----

    /**
     * Completes a CAD case: every mandatory item complied or waived, by a checker who complied none of them.
     *
     * <p>Refused (409, nothing written) when the case is no longer open — {@code COMPLETED} or
     * {@code LIMIT_RELEASED}: completing a released case again used to move it back to COMPLETED, which re-opened
     * {@link #limitRelease}, and a second release then lifted a freeze ops had put on the tree since. Refused too
     * when origination's status of record is WITHDRAWN ({@link #refuseWithdrawnApplication}), read before the
     * write transaction opens.</p>
     */
    public CadCaseView complete(Long caseId, String actor) {
        requireCadChecker(actor, "complete a CAD case");
        CadCase open = getCase(caseId);
        refuseClosedCase(open, "completed");
        refuseWithdrawnApplication(open.getApplicationRef(), "have its CAD case completed");
        return txTemplate.execute(status -> completeInTx(caseId, actor));
    }

    private CadCaseView completeInTx(Long caseId, String actor) {
        keyedLock.lock("cad-case", caseId);   // G1: complete / release of one case never interleave
        CadCase c = getCase(caseId);
        refuseClosedCase(c, "completed");
        refuseLabelledFallback(c, "complete");
        refuseSuperseded(c, "be completed");
        List<ChecklistItem> all = items.findByCadCaseIdOrderByIdAsc(caseId);
        requireNotAMaker(actor, caseId, all, "complete the case");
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
                "All mandatory documentation complied/waived", actDetail(c, "items", all.size()));
        lifecycleOutbox.enqueueCad(c.getId(), c.getApplicationRef(), "CAD_COMPLETED");
        return view(caseId);
    }

    /**
     * Theme T2: an Islamic deal's limits are released only on an APPROVED Sharia verdict and, for a Murabaha facility,
     * after the commodity was sold to the customer ({@link com.helix.decision.commodity.ShariaMoneyGate}). A
     * conventional deal is unchanged.
     */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.commodity.ShariaMoneyGate shariaMoneyGate;

    /**
     * CAD limit release: the checker's act that lets a sanctioned deal's limits be drawn.
     *
     * <h3>It calls limit-service's REAL release</h3>
     * It used to call limit-service's application {@code /unfreeze}, which never moves a SANCTIONED node
     * (an unfreeze is not a release, P0-1d) — so with {@code release_required_for_utilisation} on, a CAD
     * limit release left every node SANCTIONED, the deal undrawable, while the case read LIMIT_RELEASED
     * and the trail said the limits were released. Now, in this order:
     * <ol>
     *   <li>Every CAD guard — checker role, COMPLETED, maker ≠ checker, the APPROVED sanction of record,
     *       the release checklist, the optional perfection gate — exactly as before.</li>
     *   <li>The tree's release posture is read ({@code GET /by-application/{ref}/release-status}):
     *     <ul>
     *       <li><b>Built SANCTIONED</b> → {@code POST /by-application/{ref}/release} AS THE CAD ACTOR.
     *           limit-service applies its own authority (a named human, not a system principal, holding a
     *           release role, never an AI_AGENT holder; the sanction re-read now). A refusal (4xx)
     *           SURFACES to the CAD caller with the same status and limit-service's own reason, and nothing
     *           is recorded here: the case stays COMPLETED. A replay is idempotent on limit-service's side.</li>
     *       <li><b>Built ACTIVE</b> (the flag off — every seeded pack) → there is nothing to release, so the
     *           release is an idempotent no-op recorded on the trail as {@code outcome = NOT_REQUIRED}.
     *           limit-service's release would 409 NOT_SANCTIONED on such a tree, so it is not called.</li>
     *       <li><b>No tree yet</b> → {@code outcome = NO_TREE}, a no-op as it always was.</li>
     *     </ul></li>
     *   <li>The application UNFREEZE, explicitly: the behaviour the old call had (a FROZEN node goes back
     *       to ACTIVE; one still awaiting its release goes back to SANCTIONED, never ACTIVE). It runs AFTER
     *       the release, so a refused release lifts no freeze.</li>
     *   <li>One short transaction records the case LIMIT_RELEASED, the human act and the engine outcome —
     *       re-checking that the case is still COMPLETED (a concurrent release is a 409).</li>
     * </ol>
     *
     * <p><b>No transaction is held across the HTTP calls.</b> limit-service's release re-reads the credit
     * decision of record FROM THIS SERVICE; holding this service's single-connection SQLite pool across
     * that call (as the old {@code @Transactional} did around its unfreeze) would starve that read until
     * the pool timed out.</p>
     *
     * <p>An OUTAGE (limit-service unreachable, or a 5xx) keeps the established behaviour: the CAD release
     * stands, the trail says LIMIT_RELEASE_SKIPPED with the reason, and a retry notification goes out.</p>
     */
    public CadCaseView limitRelease(Long caseId, LimitReleaseRequest req, String actor) {
        requireCadChecker(actor, "release limits");
        // Theme R: this IS the limit-release act, so a LOGIN_POLICY step-up on limit-release is asked here, before any
        // write, whether or not the tree needs limit-service's release (which re-checks it on the proof forwarded).
        roles.requireStepUp(actor, com.helix.common.rbac.ProtectedAction.LIMIT_RELEASE);
        CadCase c = getCase(caseId);
        refuseLabelledFallback(c, "release limits");
        if (!"COMPLETED".equals(c.getStatus())) {
            throw ApiException.conflict("Complete the documentation checklist before limit release");
        }
        requireNotAMaker(actor, caseId, items.findByCadCaseIdOrderByIdAsc(caseId), "release its limits");
        // A WITHDRAWN application releases nothing, whatever its decision of record says: a withdrawal and an
        // approval racing each other across the two services can both commit (each read the other's state
        // before the other's write), and the APPROVE then stands here while origination holds WITHDRAWN.
        refuseWithdrawnApplication(c.getApplicationRef(), "have its limits released");
        // Limits are activated for disbursement only under a SANCTION: the deal's credit decision of
        // record must be DECIDED with APPROVE / CONDITIONAL_APPROVE. A completed checklist is
        // documentation, not a sanction — a never-rated deal used to have its limits released here.
        com.helix.decision.entity.CreditDecision sanction = decisions
                .findFirstByApplicationReferenceOrderByCreatedAtDesc(c.getApplicationRef()).orElse(null);
        String outcome = sanction == null || sanction.getOutcome() == null ? "" : sanction.getOutcome();
        if (!isSanction(sanction)) {
            throw ApiException.conflict("NO_APPROVED_DECISION: " + c.getApplicationRef() + " has "
                    + (sanction == null ? "no credit decision"
                    : "credit decision #" + sanction.getId() + " " + sanction.getStatus()
                    + (outcome.isEmpty() ? "" : " " + outcome))
                    + " — limits are released for disbursement only under an APPROVED sanction");
        }
        // A case opened for an EARLIER sanction is not this sanction's documentation: a re-route superseded it.
        // workflow's id rule treats that case as STALE for the current approval cycle, so its limits are never
        // released here either, and CAD_LIMIT_RELEASE never names a decision other than the one authorising it.
        // A case tied to no decision (NULL: legacy, or opened while a re-route was pending) is bound by time.
        if (c.getDecisionId() != null && !c.getDecisionId().equals(sanction.getId())) {
            throw ApiException.conflict("CAD_CASE_SUPERSEDED: CAD case #" + c.getId() + " was opened for decision #"
                    + c.getDecisionId() + "; the sanction of record is #" + sanction.getId()
                    + " — open a new CAD case for it");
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
        if (shariaMoneyGate != null) shariaMoneyGate.require(c.getApplicationRef(), null, "limit release");
        // The limit-service side FIRST, outside any transaction (see the javadoc). A refusal throws from
        // here, before anything is recorded.
        LimitReleaseOutcome released = releaseLimits(c.getApplicationRef(), actor);
        return txTemplate.execute(status -> recordLimitRelease(caseId, req, actor, released));
    }

    /**
     * What the limit-service side of a CAD limit release did. {@code outcome} is RELEASED (the tree was built
     * SANCTIONED and limit-service's release ran), NOT_REQUIRED (built ACTIVE: nothing to release, a recorded
     * no-op), NO_TREE (no tree built yet) or SKIPPED (limit-service unavailable). {@code unfrozenCount} is -1
     * when the explicit unfreeze could not reach limit-service; {@code awaitingRelease} is -1 when the
     * posture after the release could not be re-read.
     */
    record LimitReleaseOutcome(String outcome, int releasedCount, int unfrozenCount, int totalNodes,
                               long releaseRequiredNodes, long awaitingRelease, List<String> stillAwaiting,
                               String skipReason) {

        static LimitReleaseOutcome skipped(String reason) {
            return new LimitReleaseOutcome("SKIPPED", 0, 0, 0, 0, -1, List.of(), reason);
        }

        boolean limitsActive() {
            return !"SKIPPED".equals(outcome);
        }
    }

    /** The limit-service side of {@link #limitRelease}: release-status → release (when SANCTIONED) → unfreeze. */
    private LimitReleaseOutcome releaseLimits(String applicationRef, String actor) {
        LimitClient.ReleaseStatusDto before;
        try {
            before = limits.releaseStatus(applicationRef);
        } catch (LimitClient.LimitServiceUnavailable e) {
            return LimitReleaseOutcome.skipped(e.getMessage());
        }
        if (before.totalNodes() == 0) {
            return new LimitReleaseOutcome("NO_TREE", 0, 0, 0, 0, 0, List.of(), null);
        }
        String outcome;
        int releasedCount = 0;
        if (before.releaseRequiredNodes() > 0) {
            try {
                // THROWS a 4xx refusal (ApiException, same status, limit-service's reason): never swallowed.
                releasedCount = limits.releaseSanctioned(applicationRef, "CAD limit release", actor).affectedCount();
            } catch (LimitClient.LimitServiceUnavailable e) {
                return LimitReleaseOutcome.skipped(e.getMessage());
            }
            outcome = "RELEASED";
        } else {
            outcome = "NOT_REQUIRED";
        }
        // Kept explicitly: a CAD limit release has always lifted an application freeze. After the release,
        // so a node FROZEN while it awaited its release goes back to SANCTIONED (never straight to ACTIVE).
        int unfrozen = limits.unfreezeApplication(applicationRef, "CAD limit release", actor).affectedCount();
        long awaiting = Math.max(0, before.awaitingRelease() - releasedCount);
        List<String> stillAwaiting = List.of();
        try {
            LimitClient.ReleaseStatusDto after = limits.releaseStatus(applicationRef);
            awaiting = after.awaitingRelease();
            if (after.nodes() != null) {
                stillAwaiting = after.nodes().stream()
                        .filter(n -> Boolean.TRUE.equals(n.releaseRequired()) && n.releasedAt() == null)
                        .map(n -> n.reference() + ":" + n.status())
                        .toList();
            }
        } catch (LimitClient.LimitServiceUnavailable e) {
            awaiting = -1;
        }
        return new LimitReleaseOutcome(outcome, releasedCount, unfrozen, before.totalNodes(),
                before.releaseRequiredNodes(), awaiting, stillAwaiting, null);
    }

    /** The CAD side of {@link #limitRelease}, in one short transaction once limit-service has answered. */
    private CadCaseView recordLimitRelease(Long caseId, LimitReleaseRequest req, String actor,
                                           LimitReleaseOutcome released) {
        // G1: the re-check below is what makes a concurrent second release a 409; on PostgreSQL it needs the case
        // serialised (the single SQLite connection did that). No-op on SQLite.
        keyedLock.lock("cad-case", caseId);
        CadCase c = getCase(caseId);
        if (!"COMPLETED".equals(c.getStatus())) {
            throw ApiException.conflict("CAD case #" + caseId + " is " + c.getStatus() + " — it moved while its"
                    + " limits were being released (a concurrent limit release?); nothing further was recorded");
        }
        c.setStatus("LIMIT_RELEASED");
        cases.save(c);
        audit.human(actor, "CAD_LIMIT_RELEASE", "Application", c.getApplicationRef(),
                "Limit-release checklist complete", actDetail(c, "lienMarked", req.lienMarked()));
        lifecycleOutbox.enqueueCad(c.getId(), c.getApplicationRef(), "CAD_LIMIT_RELEASED");
        // THE NOTIFICATION SAYS WHAT ACTUALLY HAPPENED.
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
        if (!released.limitsActive()) {
            audit.engine("LIMIT_RELEASE_SKIPPED", "Application", c.getApplicationRef(),
                    "limit-service unavailable (%s); limits NOT released for %s (CAD stands, retry release)"
                            .formatted(released.skipReason(), c.getApplicationRef()),
                    Map.of("applicationRef", c.getApplicationRef(), "outcome", "SKIPPED"));
            safeNotify(new NotificationService.Enqueue(
                    "CAD_LIMIT_RELEASE_RETRY", "CAD_LIMIT_RELEASE_RETRY",
                    "Application", c.getApplicationRef(),
                    "cad-limit-release-retry:" + caseId, null,
                    Map.of("borrower", c.getCounterpartyName() == null ? "" : c.getCounterpartyName(),
                            "reference", c.getApplicationRef() == null ? "" : c.getApplicationRef(),
                            "caseId", String.valueOf(caseId)),
                    null), actor);
            return view(caseId);
        }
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
        String ref = c.getApplicationRef();
        String unfroze = released.unfrozenCount() < 0 ? "the unfreeze could not reach limit-service"
                : "unfroze " + released.unfrozenCount();
        String text = switch (released.outcome()) {
            case "RELEASED" -> "CAD released %d SANCTIONED limit node(s) of %d for %s to ACTIVE through limit-service's release; %s%s"
                    .formatted(released.releasedCount(), released.totalNodes(), ref, unfroze,
                            released.awaitingRelease() > 0
                                    ? "; %d still awaiting release (%s)".formatted(released.awaitingRelease(),
                                    String.join(", ", released.stillAwaiting()))
                                    : "");
            case "NOT_REQUIRED" -> ("The limit tree for %s was built ACTIVE (release_required_for_utilisation off): "
                    + "nothing to release, recorded as a no-op; %s of %d node(s)")
                    .formatted(ref, unfroze, released.totalNodes());
            default -> "No limit tree is built for %s yet — nothing to release (0/0)".formatted(ref);
        };
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("applicationRef", ref);
        detail.put("outcome", released.outcome());
        detail.put("releasedCount", released.releasedCount());
        detail.put("unfrozenCount", released.unfrozenCount());
        detail.put("totalNodes", released.totalNodes());
        detail.put("releaseRequiredNodes", released.releaseRequiredNodes());
        detail.put("awaitingRelease", released.awaitingRelease());
        if (!released.stillAwaiting().isEmpty()) detail.put("stillAwaiting", released.stillAwaiting());
        audit.engine("LIMIT_RELEASE_TRIGGER", "Application", ref, text, detail);
        return view(caseId);
    }

    private CadCase getCase(Long id) {
        return cases.findById(id).orElseThrow(() -> ApiException.notFound("No CAD case: " + id));
    }
}
