package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

/**
 * Generic master-data engine with maker-checker governance. Backs every "X Master"
 * in the platform; the entity-specific masters are just different {@code masterType}
 * values over the same lifecycle: create (maker) → approve/reject (checker) →
 * ACTIVE, versioned. Bulk upsert is supported for spreadsheet-style maintenance.
 *
 * <p>Every maker and checker is a NAMED actor: a write with no {@code X-Actor} (or one made only of
 * invisible characters) is 400, never attributed to a placeholder name. The governance-control types
 * ({@link GovernanceControlAuthority#GOVERNED_TYPES} — the RBAC posture, actor roles, the action-role
 * catalogue and the assignment pools) additionally require a named human holding a governance role on
 * BOTH sides; see {@link GovernanceControlAuthority}.</p>
 */
@Service
public class MasterDataService {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    /** U1f: ORG_STRUCTURE / ORG_UNIT / ACTOR_ROLE.orgUnit rules read other records; re-run under the approval lock. */
    private org.springframework.beans.factory.ObjectProvider<OrgStructureValidator> orgStructure;

    @org.springframework.beans.factory.annotation.Autowired
    void setOrgStructure(org.springframework.beans.factory.ObjectProvider<OrgStructureValidator> orgStructure) {
        this.orgStructure = orgStructure;
    }

    private static final String PENDING = "PENDING_APPROVAL";
    private static final String ACTIVE = "ACTIVE";
    private static final String REJECTED = "REJECTED";
    private static final String INACTIVE = "INACTIVE";

    private final MasterRecordRepository repo;
    private final AuditService audit;
    private final GovernanceControlAuthority governance;

    public MasterDataService(MasterRecordRepository repo, AuditService audit,
                             GovernanceControlAuthority governance) {
        this.repo = repo;
        this.audit = audit;
        this.governance = governance;
    }

    /**
     * The MAKER's identity gate, callable before any payload work: 400 for an absent actor, and for a
     * governance-control type the {@link GovernanceControlAuthority#requireMaker} refusals (403).
     */
    public void requireMaker(String masterType, String recordKey, String maker) {
        if (ActorIdentity.isAbsent(maker)) {
            throw ApiException.badRequest("X-Actor (a named maker) is required to submit a master record");
        }
        governance.requireMaker(masterType, recordKey, maker);
    }

    /** The CHECKER's identity gate for {@code decision} ("approve" / "reject"): 400 for an absent actor. */
    private static void requireNamedChecker(String checker, String decision) {
        if (ActorIdentity.isAbsent(checker)) {
            throw ApiException.badRequest("X-Actor (a named checker) is required to " + decision
                    + " a master record");
        }
    }

    /** Maker submits a new/updated record; it enters the approval queue. */
    @Transactional
    public MasterRecord submit(String masterType, String recordKey, String jurisdiction,
                               Map<String, Object> payload, String maker) {
        return submit(masterType, recordKey, jurisdiction, payload, maker, null);
    }

    /**
     * Maker submits a new/updated record with an optional change rationale. The rationale
     * is persisted on the record's {@code comment} column (the maker's justification for
     * the change) and stamped into the audit trail — it never becomes part of the payload,
     * so the governed figure/config is untouched.
     */
    @Transactional
    public MasterRecord submit(String masterType, String recordKey, String jurisdiction,
                               Map<String, Object> payload, String maker, String rationale) {
        keyedLock.lock("master-records", "all");   // G1: version line + one ACTIVE per line are check-then-act
        // Identity first: a named maker always, and a governed one for the governance-control types.
        requireMaker(masterType, recordKey, maker);
        // Theme O week 4: clause text and the document-language opt-in are global (400 for a jurisdiction).
        LanguageMasterValidator.requireGlobal(masterType, recordKey, jurisdiction);
        // Theme Q: a CBS_ENDPOINT is one global record (400 for a jurisdiction; the outbox reads one line per code).
        com.helix.common.export.CbsEndpointPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // U1a: JURISDICTION_AVAILABILITY is one global record per jurisdiction profile (400 for a jurisdiction).
        JurisdictionAvailabilityValidator.requireGlobal(masterType, recordKey, jurisdiction);
        // U1d: NARRATIVE_METRIC_TERMS is one global term list (400 for a jurisdiction; the reader takes only the global).
        com.helix.common.llm.NarrativeMetricTerms.requireGlobal(masterType, recordKey, jurisdiction);
        // U2c: OCR_LANGUAGES is one global list (400 for a jurisdiction; the reader would refuse it as AMBIGUOUS).
        com.helix.common.lang.OcrLanguages.requireGlobal(masterType, recordKey, jurisdiction);
        // U2f: COMMITTEE_MEETING_POLICY is one global record (400 for a jurisdiction; decision reads only the global).
        com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // U3d: AA_CONSENT_POLICY is one global record (400 for a jurisdiction; the reader refuses a scoped one as NOT_GLOBAL).
        com.helix.common.ingest.AaConsentPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // U4a: a FILING_ENDPOINT / CHARGE_FILING_RULE is one global record naming its jurisdictions (400 for a jurisdiction).
        com.helix.common.filing.FilingEndpointPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        com.helix.common.filing.ChargeFilingRulePolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // U4b: an ESIGN_PROVIDER and the ESIGN_POLICY are the same in every jurisdiction (400 for a jurisdiction).
        com.helix.common.dms.esign.EsignProviderPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        com.helix.common.dms.esign.EsignPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // U5d: HYBRID_RETRIEVAL is one global record (400 for a jurisdiction; the reader would label it NOT_GLOBAL).
        com.helix.common.retrieval.HybridRetrievalPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // U5e: a DASHBOARD_DEFINITION is one global record (400 for a jurisdiction; the registry would hold it NOT_GLOBAL).
        com.helix.common.report.DashboardDefinitionPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        // Normalise blank → null so a record's stored jurisdiction matches the scope it
        // was versioned under (the IsNull helpers treat blank as the default line).
        String jur = normaliseJurisdiction(jurisdiction);
        // Version within the (type, key, jurisdiction) scope — a jurisdiction override
        // has its own version line, independent of the default record for the key.
        int version = versionsFor(masterType.toUpperCase(), recordKey, jur)
                .stream().mapToInt(MasterRecord::getVersion).max().orElse(0) + 1;
        MasterRecord m = new MasterRecord();
        m.setMasterType(masterType.toUpperCase());
        m.setRecordKey(recordKey);
        m.setJurisdiction(jur);
        m.setPayload(payload == null ? Map.of() : payload);
        m.setStatus(PENDING);
        m.setVersion(version);
        m.setMaker(maker);
        m.setMakerAt(Instant.now());
        String rat = (rationale == null || rationale.isBlank()) ? null : rationale.trim();
        if (rat != null) m.setComment(rat);
        MasterRecord saved = repo.save(m);
        audit.human(maker, "MASTER_SUBMITTED", "Master:" + masterType, recordKey,
                "Submitted %s/%s v%d for approval%s".formatted(masterType, recordKey, version,
                        rat == null ? "" : " — " + rat),
                Map.of("masterType", masterType, "recordKey", recordKey, "version", version,
                        "rationale", rat == null ? "" : rat));
        return saved;
    }

    /** Bulk submit (spreadsheet-style). Each item: {recordKey, payload, jurisdiction?, comment?}. */
    @Transactional
    public List<MasterRecord> bulkSubmit(String masterType, List<Map<String, Object>> rows, String maker) {
        // Every row's identity gate up-front, so a refused row fails the bulk before any row is written
        // (submit re-checks each row inside this transaction as well).
        for (Map<String, Object> row : rows) requireMaker(masterType, String.valueOf(row.get("recordKey")), maker);
        return rows.stream().map(row -> {
            String key = String.valueOf(row.get("recordKey"));
            String jur = row.get("jurisdiction") == null ? null : String.valueOf(row.get("jurisdiction"));
            String comment = row.get("comment") == null ? null : String.valueOf(row.get("comment"));
            @SuppressWarnings("unchecked")
            Map<String, Object> payload = row.get("payload") instanceof Map<?, ?> p
                    ? (Map<String, Object>) p : Map.of();
            return submit(masterType, key, jur, payload, maker, comment);
        }).toList();
    }

    /** Checker approves: supersedes the prior ACTIVE record for the same key. SoD enforced. */
    @Transactional
    public MasterRecord approve(Long id, String checker, String comment) {
        keyedLock.lock("master-records", "all");   // G1: version line + one ACTIVE per line are check-then-act
        requireNamedChecker(checker, "approve");
        MasterRecord m = get(id);
        if (!PENDING.equals(m.getStatus())) {
            throw ApiException.conflict("Record is not pending approval");
        }
        if (checker != null && checker.equalsIgnoreCase(m.getMaker())) {
            throw ApiException.forbiddenAutonomy("Maker and checker must differ (segregation of duties)");
        }
        // Governance-control types: the checker must be a governed human (403), and the record's
        // maker is re-verified — a pending record whose maker was never (or is no longer) governed
        // cannot go ACTIVE (409; a governed checker can still reject it).
        governance.requireChecker(m, checker, "approve");
        governance.requireApprovableMaker(m);
        // Theme O (G1): LANGUAGE's one active default and UI_TRANSLATION's one translation per source text are
        // check-then-act across records. The controller's gate read them before this lock, so two approvals at the same
        // moment could both pass it; they are read again here, under the lock (a no-op for every other type).
        new LanguageMasterValidator(this).validate(m.getMasterType(), m.getRecordKey(), m.getPayload());
        LanguageMasterValidator.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.export.CbsEndpointPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        JurisdictionAvailabilityValidator.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.llm.NarrativeMetricTerms.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.lang.OcrLanguages.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.ingest.AaConsentPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.filing.FilingEndpointPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.filing.ChargeFilingRulePolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.dms.esign.EsignProviderPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.dms.esign.EsignPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.retrieval.HybridRetrievalPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.report.DashboardDefinitionPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        // U1f (G1): the org rules (one ACTIVE root, a parent exactly one level up, no retiring a unit with ACTIVE children
        // or one an ACTIVE ACTOR_ROLE names) are check-then-act across records, like LANGUAGE's above: the controller's gate
        // read them before this lock, so two approvals at once (retire a zone, approve a region under it) could both pass.
        OrgStructureValidator org = orgStructure == null ? null : orgStructure.getIfAvailable();
        if (org != null) org.validate(m.getMasterType(), m.getRecordKey(), m.getPayload());
        // Supersede ONLY the prior ACTIVE record of the same (type, key, jurisdiction) scope.
        // A jurisdiction override and the null-jurisdiction default are independent lines:
        // approving an override must not deactivate the default (and vice-versa).
        activeFor(m.getMasterType(), m.getRecordKey(), m.getJurisdiction())
                .ifPresent(prev -> {
                    prev.setStatus(INACTIVE);
                    repo.save(prev);
                });
        m.setStatus(ACTIVE);
        m.setChecker(checker);
        m.setCheckerAt(Instant.now());
        // Only overwrite the comment when the checker supplies a decision note; otherwise
        // preserve the maker's change rationale captured at submit time.
        if (comment != null && !comment.isBlank()) m.setComment(comment);
        audit.human(checker, "MASTER_APPROVED", "Master:" + m.getMasterType(), m.getRecordKey(),
                "Approved %s/%s v%d".formatted(m.getMasterType(), m.getRecordKey(), m.getVersion()),
                Map.of("masterType", m.getMasterType(), "recordKey", m.getRecordKey()));
        return repo.save(m);
    }

    @Transactional
    public MasterRecord reject(Long id, String checker, String comment) {
        keyedLock.lock("master-records", "all");   // G1: version line + one ACTIVE per line are check-then-act
        requireNamedChecker(checker, "reject");
        MasterRecord m = get(id);
        if (!PENDING.equals(m.getStatus())) {
            throw ApiException.conflict("Record is not pending approval");
        }
        if (checker != null && checker.equalsIgnoreCase(m.getMaker())) {
            throw ApiException.forbiddenAutonomy("Maker and checker must differ (segregation of duties)");
        }
        governance.requireChecker(m, checker, "reject");
        m.setStatus(REJECTED);
        m.setChecker(checker);
        m.setCheckerAt(Instant.now());
        if (comment != null && !comment.isBlank()) m.setComment(comment);
        audit.human(checker, "MASTER_REJECTED", "Master:" + m.getMasterType(), m.getRecordKey(),
                "Rejected %s/%s v%d".formatted(m.getMasterType(), m.getRecordKey(), m.getVersion()), Map.of());
        return repo.save(m);
    }

    /**
     * Theme O week 4: applies an APPROVED default-language switch — the ONLY path that moves LANGUAGE's {@code default}
     * flag (a single-record flip is refused by {@link LanguageMasterValidator}). Called by
     * {@link LanguageDefaultSwitchService#approve} inside its transaction, after it took the {@code master-records} lock
     * and re-checked the pins. Each record's next version is its prior payload verbatim with {@code default} flipped
     * (maker = the requester, checker = the approver); the prior versions go INACTIVE; each gets a
     * {@code MASTER_APPROVED} naming {@code switchId}; then the pair's end state is validated (exactly one active
     * default, the target). Returns {from, to} as now ACTIVE.
     */
    List<MasterRecord> applyLanguageDefaultSwitch(MasterRecord from, MasterRecord to, String requester, String approver,
                                                  long switchId, String comment) {
        List<MasterRecord> out = new java.util.ArrayList<>();
        for (MasterRecord prior : List.of(from, to)) {
            boolean becomesDefault = prior == to;
            Map<String, Object> payload = new java.util.LinkedHashMap<>(prior.getPayload() == null ? Map.of() : prior.getPayload());
            payload.put("default", becomesDefault);
            int version = versionsFor(prior.getMasterType(), prior.getRecordKey(), prior.getJurisdiction())
                    .stream().mapToInt(MasterRecord::getVersion).max().orElse(0) + 1;
            prior.setStatus(INACTIVE);
            repo.save(prior);
            MasterRecord m = new MasterRecord();
            m.setMasterType(prior.getMasterType());
            m.setRecordKey(prior.getRecordKey());
            m.setJurisdiction(prior.getJurisdiction());
            m.setPayload(payload);
            m.setStatus(ACTIVE);
            m.setVersion(version);
            m.setMaker(requester);
            m.setMakerAt(Instant.now());
            m.setChecker(approver);
            m.setCheckerAt(Instant.now());
            m.setComment("default-language switch " + switchId + (comment == null || comment.isBlank() ? "" : " — " + comment.strip()));
            MasterRecord saved = repo.save(m);
            audit.human(approver, "MASTER_APPROVED", "Master:" + m.getMasterType(), m.getRecordKey(),
                    "Approved %s/%s v%d (default-language switch %d)".formatted(m.getMasterType(), m.getRecordKey(),
                            m.getVersion(), switchId),
                    Map.of("masterType", m.getMasterType(), "recordKey", m.getRecordKey(), "switchId", switchId,
                            "default", becomesDefault));
            out.add(saved);
        }
        List<String> defaults = new java.util.ArrayList<>();
        for (MasterRecord r : listActive(LanguageMasterValidator.LANGUAGE)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.TRUE.equals(p.get("default")) && !Boolean.FALSE.equals(p.get("active"))) defaults.add(r.getRecordKey());
        }
        if (!defaults.equals(List.of(to.getRecordKey()))) {
            throw new IllegalStateException("default-language switch " + switchId + " would leave the active defaults "
                    + defaults + ", not exactly [" + to.getRecordKey() + "]");
        }
        LanguageMasterValidator v = new LanguageMasterValidator(this);
        for (MasterRecord r : out) v.validate(r.getMasterType(), r.getRecordKey(), r.getPayload());
        return out;
    }

    /**
     * U4 lane d: applies an APPROVED user change (joiner / mover / leaver) — called by
     * {@code UserAdminService#approve} inside its transaction, after it took {@code master-records} / {@code user-admin}
     * / {@code login} in one {@code lockAll} and re-checked the pins. For each of ACTOR_ROLE and USER_HIERARCHY with a
     * non-null next payload, the next version of the record's DEFAULT (no-jurisdiction) line is written ACTIVE with
     * maker = the proposer and checker = the approver, the prior version goes INACTIVE, and a {@code MASTER_APPROVED}
     * names {@code changeRef}. Then the org rules run on the written ACTOR_ROLE (its {@code orgUnit} must be ACTIVE).
     * Returns the records written, ACTOR_ROLE first.
     */
    List<MasterRecord> applyUserChange(String recordKey, Map<String, Object> rolePayload,
                                       Map<String, Object> hierarchyPayload, String proposer, String approver,
                                       String changeRef, String comment) {
        List<MasterRecord> out = new java.util.ArrayList<>();
        java.util.LinkedHashMap<String, Map<String, Object>> next = new java.util.LinkedHashMap<>();
        if (rolePayload != null) next.put("ACTOR_ROLE", rolePayload);
        if (hierarchyPayload != null) next.put("USER_HIERARCHY", hierarchyPayload);
        for (Map.Entry<String, Map<String, Object>> e : next.entrySet()) {
            String type = e.getKey();
            int version = versionsFor(type, recordKey, null).stream().mapToInt(MasterRecord::getVersion).max().orElse(0) + 1;
            activeFor(type, recordKey, null).ifPresent(prior -> {
                prior.setStatus(INACTIVE);
                repo.save(prior);
            });
            MasterRecord m = new MasterRecord();
            m.setMasterType(type);
            m.setRecordKey(recordKey);
            m.setJurisdiction(null);
            m.setPayload(new java.util.LinkedHashMap<>(e.getValue()));
            m.setStatus(ACTIVE);
            m.setVersion(version);
            m.setMaker(proposer);
            m.setMakerAt(Instant.now());
            m.setChecker(approver);
            m.setCheckerAt(Instant.now());
            m.setComment("user change " + changeRef + (comment == null || comment.isBlank() ? "" : " — " + comment.strip()));
            MasterRecord saved = repo.save(m);
            audit.human(approver, "MASTER_APPROVED", "Master:" + type, recordKey,
                    "Approved %s/%s v%d (user change %s)".formatted(type, recordKey, version, changeRef),
                    Map.of("masterType", type, "recordKey", recordKey, "changeRef", changeRef, "proposedBy", proposer));
            out.add(saved);
        }
        OrgStructureValidator org = orgStructure == null ? null : orgStructure.getIfAvailable();
        if (org != null) {
            for (MasterRecord r : out) org.validate(r.getMasterType(), r.getRecordKey(), r.getPayload());
        }
        return out;
    }

    /**
     * Theme O week 4: whether {@link #seedIfAbsent} would leave (type, key, jurisdiction) alone — a version of it
     * reached ACTIVE at some point (ACTIVE now, or INACTIVE), the same presence rule. A seeder asks this first and
     * validates only what it is about to insert: a delivered record is governed now, and its shipped payload need not
     * pass the gate any more (LANGUAGE/en {@code default: true} once a default-language switch moved the default).
     */
    public boolean delivered(String masterType, String recordKey, String jurisdiction) {
        return versionsFor(masterType.toUpperCase(), recordKey, normaliseJurisdiction(jurisdiction)).stream()
                .anyMatch(m -> ACTIVE.equals(m.getStatus()) || INACTIVE.equals(m.getStatus()));
    }

    /** Seeds an already-approved record (used by the platform seeder). */
    @Transactional
    public MasterRecord seedActive(String masterType, String recordKey, String jurisdiction, Map<String, Object> payload) {
        String type = masterType.toUpperCase();
        String jur = normaliseJurisdiction(jurisdiction);
        // Version + supersede within the (type, key, jurisdiction) scope so a re-seed
        // against a populated DB never leaves two ACTIVE rows on the same line.
        int version = versionsFor(type, recordKey, jur)
                .stream().mapToInt(MasterRecord::getVersion).max().orElse(0) + 1;
        activeFor(type, recordKey, jur).ifPresent(prev -> {
            prev.setStatus(INACTIVE);
            repo.save(prev);
        });
        MasterRecord m = new MasterRecord();
        m.setMasterType(type);
        m.setRecordKey(recordKey);
        m.setJurisdiction(jur);
        m.setPayload(payload);
        m.setStatus(ACTIVE);
        m.setVersion(version);
        m.setMaker("seed.maker");
        m.setMakerAt(Instant.now());
        m.setChecker("seed.checker");
        m.setCheckerAt(Instant.now());
        return repo.save(m);
    }

    /**
     * Seeds a shipped record ONLY when nothing exists yet on its (type, key, jurisdiction)
     * line. This is how a release delivers NEW config to an ALREADY-RUNNING deployment: the
     * platform seeder calls this for every record it ships on every startup, so a record added
     * in a later release appears on the next restart while everything already in the database
     * is left exactly as the bank left it.
     *
     * <p><b>Why absent-only and not overwrite.</b> {@link #seedActive} unconditionally creates a
     * new ACTIVE version, so calling it on every startup would silently clobber a bank's own
     * maker-checker-approved edits on every restart — the config would revert to shipped defaults
     * behind the operator's back. Absent-only also correctly respects a DELIBERATE deactivation:
     * an INACTIVE record still HAS a version on that line, so it is skipped rather than
     * resurrected. Rewriting an existing record is the governed path's job (submit → approve, or
     * a rule-pack version bump), never the seeder's.</p>
     *
     * <p><b>What counts as "already delivered".</b> A version that reached ACTIVE at some point —
     * i.e. an ACTIVE or a superseded/deactivated INACTIVE row. A line holding only PENDING or
     * REJECTED rows is NOT delivered: those are an operator's own draft or a rejected proposal for
     * a key the vendor had not shipped yet, and treating them as delivered would permanently block
     * the shipped record (every later restart would skip it and consumers would 404 forever). The
     * shipped record is therefore seeded as the next version on that line, leaving the operator's
     * pending/rejected rows untouched in the history. Consequence, accepted deliberately: if that
     * still-PENDING draft is approved later, {@link #approve} supersedes the delivered version and
     * the operator's payload becomes ACTIVE at a LOWER version number. That is the right way round
     * — a named checker's approval of that key outranks a shipped default — and the alternative
     * (PENDING counts as delivered) would let one forgotten draft block a shipped record for
     * good.</p>
     *
     * <p><b>Known limitation (deliberate).</b> Absent-only adds missing RECORDS; it does not
     * reconcile an existing record's PAYLOAD. A new key added to an already-seeded record's
     * payload therefore still does not reach an existing deployment — consumers must keep a
     * conservative built-in fallback for such keys (and the regression asserts fallback ==
     * seeded value). Silently rewriting a bank's authored payload on restart would be the wrong
     * fix; that is what the governed version-bump path is for.</p>
     *
     * @return the newest already-delivered version on that line when the record is already present
     *         (the caller ignores it), otherwise the freshly seeded ACTIVE record.
     */
    @Transactional
    public MasterRecord seedIfAbsent(String masterType, String recordKey, String jurisdiction,
                                     Map<String, Object> payload) {
        return seedIfAbsent(masterType, recordKey, jurisdiction, payload, false);
    }

    /**
     * As {@link #seedIfAbsent(String, String, String, Map)}, with control over whether the
     * delivery is stamped on the audit trail.
     *
     * @param auditDelivery when true and the record is actually created, stamp a SYSTEM
     *        {@code MASTER_SEEDED} event. The platform seeder passes true only when the store was
     *        ALREADY populated before the run — i.e. this record is being delivered into a LIVE
     *        installation, where approved config appearing out of nowhere would otherwise be
     *        unexplainable (every other write on this entity is audited). A first-install
     *        bootstrap passes false, so a fresh install's audit trail is unchanged: hundreds of
     *        bootstrap rows would only dilute the trail without telling anyone anything.
     */
    @Transactional
    public MasterRecord seedIfAbsent(String masterType, String recordKey, String jurisdiction,
                                     Map<String, Object> payload, boolean auditDelivery) {
        String type = masterType.toUpperCase();
        String jur = normaliseJurisdiction(jurisdiction);
        // versionsFor is the presence check; "delivered" = a row that reached ACTIVE at some point
        // (ACTIVE now, or INACTIVE because a later version superseded it / an operator deactivated
        // it). PENDING / REJECTED rows are deliberately NOT presence — see the javadoc.
        List<MasterRecord> delivered = versionsFor(type, recordKey, jur).stream()
                .filter(m -> ACTIVE.equals(m.getStatus()) || INACTIVE.equals(m.getStatus()))
                .toList();
        if (!delivered.isEmpty()) {
            return delivered.stream().max(Comparator.comparingInt(MasterRecord::getVersion)).orElse(null);
        }
        MasterRecord seeded = seedActive(type, recordKey, jur, payload);
        if (auditDelivery) {
            // Delivered into a live installation: the row is ACTIVE config that no human
            // submitted, so the append-only trail must say where it came from. SYSTEM actor
            // (audit.engine) — a shipped record is not a human maker-checker action.
            audit.engine("MASTER_SEEDED", "Master:" + type, recordKey,
                    "Seeded shipped master %s/%s v%d%s".formatted(type, recordKey, seeded.getVersion(),
                            jur == null ? "" : " for " + jur),
                    Map.of("masterType", type, "recordKey", recordKey,
                            "jurisdiction", jur == null ? "" : jur, "version", seeded.getVersion()));
        }
        return seeded;
    }

    @Transactional(readOnly = true)
    public List<MasterRecord> listActive(String masterType) {
        return repo.findByMasterTypeAndStatusOrderByRecordKeyAsc(masterType.toUpperCase(), ACTIVE);
    }

    /**
     * {@link #active} without the 404: empty when no record is ACTIVE. For callers inside their own transaction, where
     * a thrown 404 from this read-only one would mark theirs rollback-only (Theme R).
     */
    @Transactional(readOnly = true)
    public java.util.Optional<MasterRecord> findActive(String masterType, String recordKey) {
        String type = masterType.toUpperCase();
        return repo.findFirstByMasterTypeAndRecordKeyAndJurisdictionIsNullAndStatusOrderByVersionDesc(type, recordKey, ACTIVE)
                .or(() -> repo.findFirstByMasterTypeAndRecordKeyAndStatusOrderByVersionDesc(type, recordKey, ACTIVE));
    }

    /**
     * Resolve the active record for a key, jurisdiction-agnostic. Prefers the
     * null-jurisdiction default; if absent, falls back to any active record for the
     * key. Used by callers that don't carry a jurisdiction (e.g. ACTOR_ROLE).
     */
    @Transactional(readOnly = true)
    public MasterRecord active(String masterType, String recordKey) {
        String type = masterType.toUpperCase();
        return repo.findFirstByMasterTypeAndRecordKeyAndJurisdictionIsNullAndStatusOrderByVersionDesc(type, recordKey, ACTIVE)
                .or(() -> repo.findFirstByMasterTypeAndRecordKeyAndStatusOrderByVersionDesc(type, recordKey, ACTIVE))
                .orElseThrow(() -> ApiException.notFound("No active %s/%s".formatted(masterType, recordKey)));
    }

    /**
     * Jurisdiction-aware resolution: a jurisdiction-specific override wins, otherwise
     * the null-jurisdiction default applies. This is the resolution contract every
     * regime-overlay consumer relies on — overrides and defaults coexist, the override
     * shadows the default only for its own jurisdiction.
     */
    @Transactional(readOnly = true)
    public MasterRecord resolve(String masterType, String recordKey, String jurisdiction) {
        String type = masterType.toUpperCase();
        if (jurisdiction != null && !jurisdiction.isBlank()) {
            var override = repo.findFirstByMasterTypeAndRecordKeyAndJurisdictionAndStatusOrderByVersionDesc(
                    type, recordKey, jurisdiction, ACTIVE);
            if (override.isPresent()) {
                return override.get();
            }
        }
        // No override for this jurisdiction → the null-jurisdiction default applies.
        // Deliberately NOT a cross-jurisdiction fallback: returning another regime's
        // override here would silently apply the wrong overlay.
        return repo.findFirstByMasterTypeAndRecordKeyAndJurisdictionIsNullAndStatusOrderByVersionDesc(type, recordKey, ACTIVE)
                .orElseThrow(() -> ApiException.notFound(
                        "No active %s/%s for jurisdiction %s".formatted(masterType, recordKey, jurisdiction)));
    }

    @Transactional(readOnly = true)
    public List<MasterRecord> pendingQueue() {
        return repo.findByStatusOrderByMakerAtAsc(PENDING);
    }

    @Transactional(readOnly = true)
    public List<MasterRecord> history(String masterType, String recordKey) {
        return repo.findByMasterTypeAndRecordKeyOrderByVersionDesc(masterType.toUpperCase(), recordKey);
    }

    @Transactional(readOnly = true)
    public MasterRecord get(Long id) {
        return repo.findById(id).orElseThrow(() -> ApiException.notFound("No master record: " + id));
    }

    /**
     * True when the store holds ANY master record at all — i.e. "this is not a first install".
     * Deliberately NOT a seeding gate: gating the platform seeder on this made every shipped
     * record fresh-install-only, so a master added in a later release never reached a running
     * deployment. Seeding is per-record and absent-only via {@link #seedIfAbsent} — do not
     * reintroduce a global bail-out here. The seeder now reads this once, purely to decide
     * whether a delivered record is stamped on the audit trail as a release roll-out.
     */
    @Transactional(readOnly = true)
    public boolean hasAny() {
        return repo.count() > 0;
    }

    // ---- jurisdiction-scoped helpers: a (type, key, jurisdiction) triple is the unit
    // of versioning and supersession; a null jurisdiction = the default line. ----

    /** Blank jurisdiction collapses to null so the stored value matches the default line. */
    private static String normaliseJurisdiction(String jurisdiction) {
        return (jurisdiction == null || jurisdiction.isBlank()) ? null : jurisdiction;
    }

    /** All versions for the (type, key, jurisdiction) scope — the version line that submit increments. */
    private List<MasterRecord> versionsFor(String masterType, String recordKey, String jurisdiction) {
        return (jurisdiction == null || jurisdiction.isBlank())
                ? repo.findByMasterTypeAndRecordKeyAndJurisdictionIsNull(masterType, recordKey)
                : repo.findByMasterTypeAndRecordKeyAndJurisdiction(masterType, recordKey, jurisdiction);
    }

    /** The current ACTIVE record for the exact (type, key, jurisdiction) scope, if any. */
    private java.util.Optional<MasterRecord> activeFor(String masterType, String recordKey, String jurisdiction) {
        return (jurisdiction == null || jurisdiction.isBlank())
                ? repo.findFirstByMasterTypeAndRecordKeyAndJurisdictionIsNullAndStatusOrderByVersionDesc(masterType, recordKey, ACTIVE)
                : repo.findFirstByMasterTypeAndRecordKeyAndJurisdictionAndStatusOrderByVersionDesc(masterType, recordKey, jurisdiction, ACTIVE);
    }
}
