package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.model.Enums.CddTier;
import com.helix.common.model.Enums.KycStatus;
import com.helix.common.notify.NotificationService;
import com.helix.common.validate.ConfigValidator;
import com.helix.common.web.ApiException;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.dto.Dtos.CreateCounterpartyRequest;
import com.helix.counterparty.dto.Dtos.HygieneCheck;
import com.helix.counterparty.dto.Dtos.HygieneResult;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.CounterpartyGroup;
import com.helix.counterparty.entity.ScreeningHit;
import com.helix.counterparty.repo.CounterpartyGroupRepository;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.ScreeningHitRepository;
import com.helix.common.util.References;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

@Service
public class CounterpartyService {

    /** Theme J: the lifecycle notice outbox (helix-common); absent only in a slice without it. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.notify.LifecycleNoticeService lifecycleNotices;

    private static final Logger log = LoggerFactory.getLogger(CounterpartyService.class);

    /** VALIDATION_PARAMETER domain for statutory identifier formats (PAN/GSTIN/LEI/CIN). */
    static final String IDENTIFIER_VALIDATION_DOMAIN = "COUNTERPARTY_IDENTIFIERS";

    private final CounterpartyRepository repository;
    private final ScreeningHitRepository hits;
    private final CounterpartyGroupRepository groups;
    private final AuditService audit;
    private final ConfigMasterClient config;
    private final NotificationService notifications;
    private final ConfigValidator validator;
    private final BorrowerProfileService profileService;

    public CounterpartyService(CounterpartyRepository repository, ScreeningHitRepository hits,
                               CounterpartyGroupRepository groups, AuditService audit,
                               ConfigMasterClient config, NotificationService notifications,
                               ConfigValidator validator, BorrowerProfileService profileService) {
        this.repository = repository;
        this.hits = hits;
        this.groups = groups;
        this.audit = audit;
        this.config = config;
        this.notifications = notifications;
        this.validator = validator;
        this.profileService = profileService;
    }

    @Transactional
    public Counterparty create(CreateCounterpartyRequest req, String actor) {
        Counterparty cp = new Counterparty();
        cp.setReference(References.forCounterparty());
        cp.setLegalName(req.legalName());
        cp.setLegalForm(req.legalForm());
        cp.setRegistrationNo(req.registrationNo());
        cp.setPan(normalizeIdentifier(req.pan()));
        cp.setGstin(normalizeIdentifier(req.gstin()));
        cp.setLei(normalizeIdentifier(req.lei()));
        cp.setCin(normalizeIdentifier(req.cin()));
        validateIdentifiers(cp, validator);
        cp.setJurisdiction(req.jurisdiction());
        cp.setSegment(req.segment());
        cp.setSector(req.sector());
        cp.setCountry(req.country());
        // Presentation (analysis) currency: explicit, else inferred from the
        // jurisdiction/country, else left null (spreading then defaults to the
        // latest period's native currency).
        cp.setPresentationCurrency(
                req.presentationCurrency() != null && !req.presentationCurrency().isBlank()
                        ? req.presentationCurrency().toUpperCase()
                        : defaultCurrencyFor(req.jurisdiction(), req.country()));
        cp.setListedEntity(req.listedEntity());
        cp.setRegulatedFi(req.regulatedFi());
        cp.setPep(req.pep());
        cp.setAdverseMedia(req.adverseMedia());
        cp.setHighRiskJurisdiction(req.highRiskJurisdiction());
        cp.setComplexOwnership(req.complexOwnership());
        // Config-defined flags beyond the six typed booleans (RISK_FLAG master keys).
        if (req.extraRiskFlags() != null && !req.extraRiskFlags().isEmpty()) {
            cp.getExtraRiskFlags().putAll(req.extraRiskFlags());
        }
        cp.setCreatedBy(actor);   // maker — anchors the maker≠checker KYC sign-off gate
        // Owning RM: explicit if supplied, else the creating actor owns coverage by default.
        cp.setRmId(req.rmId() != null && !req.rmId().isBlank() ? req.rmId().trim() : actor);
        // Org hierarchy I (U1): checked against ORG_UNIT by the create endpoint, outside this transaction.
        cp.setHomeBranchCode(com.helix.common.org.OrgStructurePolicy.normaliseCode(req.homeBranchCode()));
        // Optional borrower-group tag: find-or-create the group and link it for combined exposure.
        Long groupId = resolveGroupTag(req.groupTag(), actor);
        if (groupId != null) {
            cp.setGroupId(groupId);
        }

        CddTier tier = deriveCddTier(cp);
        cp.setCddTier(tier.name());
        cp.setKycStatus(KycStatus.IN_PROGRESS.name());
        cp.setReKycDueDate(LocalDate.now().plusMonths(config.reKycMonths(cp.getJurisdiction(), tier.name())));

        Counterparty saved = repository.save(cp);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("jurisdiction", saved.getJurisdiction());
        detail.put("cddTier", tier.name());
        detail.put("rmId", saved.getRmId());
        if (saved.getGroupId() != null) {
            detail.put("groupId", saved.getGroupId());
        }
        audit.human(actor, "COUNTERPARTY_CREATED", "Counterparty", saved.getReference(),
                "Onboarded %s with CDD tier %s (RM %s)".formatted(saved.getLegalName(), tier, saved.getRmId()),
                detail);
        return saved;
    }

    /**
     * Resolve a free-text borrower-group tag to a group id, find-or-creating the group by name
     * (case-insensitive) so re-using the same tag re-uses the same group. Returns {@code null} for a
     * blank tag (ungrouped). A newly-created group is stamped GROUP_CREATED against the actor.
     */
    private Long resolveGroupTag(String groupTag, String actor) {
        if (groupTag == null || groupTag.isBlank()) {
            return null;
        }
        String name = groupTag.trim();
        return groups.findByNameIgnoreCase(name)
                .map(CounterpartyGroup::getId)
                .orElseGet(() -> {
                    CounterpartyGroup g = new CounterpartyGroup();
                    g.setReference("GRP-" + References.forCounterparty());
                    g.setName(name);
                    g.setGroupRmId(actor);
                    CounterpartyGroup savedGroup = groups.save(g);
                    audit.human(actor, "GROUP_CREATED", "Group", savedGroup.getReference(),
                            "Auto-created group %s from borrower onboarding".formatted(name),
                            Map.of("source", "COUNTERPARTY_CREATE", "groupRm", actor));
                    return savedGroup.getId();
                });
    }

    /**
     * CDD intensity tiering — now DRIVEN BY the active jurisdiction's CDD_TIERS rule pack (E3):
     * any of the pack's {@code enhanced_triggers} present on the counterparty forces ENHANCED;
     * else any {@code simplified_eligible} flag yields SIMPLIFIED; else the pack's
     * {@code default_tier}. The seeded pack's trigger/eligible lists match the historical
     * hardcoded logic, so this is behaviour-preserving — but the tiering now moves when the pack
     * is re-authored (maker-checker), instead of being a code branch.
     */
    CddTier deriveCddTier(Counterparty cp) {
        Map<String, Object> tiers = config.cddTiers(cp.getJurisdiction());
        Set<String> flags = activeCddFlags(cp);
        if (asStrings(tiers.get("enhanced_triggers")).stream()
                .anyMatch(t -> flags.contains(t.toUpperCase()))) {
            return CddTier.ENHANCED;
        }
        if (asStrings(tiers.get("simplified_eligible")).stream()
                .anyMatch(t -> flags.contains(t.toUpperCase()))) {
            return CddTier.SIMPLIFIED;
        }
        String def = String.valueOf(tiers.getOrDefault("default_tier", "STANDARD"));
        try {
            return CddTier.valueOf(def.toUpperCase());
        } catch (IllegalArgumentException e) {
            return CddTier.STANDARD;
        }
    }

    /** The CDD_TIERS trigger keys that are TRUE for this counterparty. */
    private static Set<String> activeCddFlags(Counterparty cp) {
        Set<String> f = new java.util.HashSet<>();
        if (cp.isPep()) f.add("PEP");
        if (cp.isHighRiskJurisdiction()) f.add("HIGH_RISK_JURISDICTION");
        if (cp.isAdverseMedia()) f.add("ADVERSE_MEDIA");
        if (cp.isComplexOwnership()) f.add("COMPLEX_OWNERSHIP");
        if (cp.isListedEntity()) f.add("LISTED_ENTITY");
        if (cp.isRegulatedFi()) f.add("REGULATED_FI");
        return f;
    }

    @SuppressWarnings("unchecked")
    private static List<String> asStrings(Object o) {
        if (o instanceof List<?> l) {
            return l.stream().map(String::valueOf).toList();
        }
        return List.of();
    }

    // ---- lifecycle: close (makes the declared-but-unreachable CLOSED terminal reachable, D9) ----

    /**
     * Closes (exits) an ACTIVE counterparty relationship — a governed, audited transition to the
     * terminal CLOSED lifecycle state that nothing previously set. Idempotency: a re-close conflicts.
     */
    @Transactional
    public Counterparty close(Long id, String reason, String actor) {
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A close reason is required");
        }
        Counterparty cp = get(id);
        if ("CLOSED".equals(cp.getLifecycleStatus())) {
            throw ApiException.conflict("Counterparty " + cp.getReference() + " is already CLOSED");
        }
        if (!"ACTIVE".equals(cp.getLifecycleStatus())) {
            throw ApiException.conflict("Only an ACTIVE counterparty can be closed (is "
                    + cp.getLifecycleStatus() + ")");
        }
        cp.setLifecycleStatus("CLOSED");
        Counterparty saved = repository.save(cp);
        com.helix.common.audit.AuditEvent closedEvent = audit.human(actor, "COUNTERPARTY_CLOSED", "Counterparty",
                cp.getReference(), "Relationship closed: " + reason, Map.of("reason", reason));
        // Theme J: the CLOSED notice, recorded in this transaction; delivered after the commit, never blocking it.
        if (lifecycleNotices != null) {
            Map<String, Object> v = new java.util.LinkedHashMap<>();
            v.put("counterpartyRef", saved.getReference());
            v.put("counterpartyName", saved.getLegalName() == null ? "Not stated" : saved.getLegalName());
            v.put("closedBy", actor == null ? "Not stated" : actor);
            v.put("reason", reason);
            java.util.List<String> people = new java.util.ArrayList<>();
            if (saved.getRmId() != null && !saved.getRmId().isBlank()) people.add(saved.getRmId().strip());
            if (actor != null && !actor.isBlank() && people.stream().noneMatch(actor.strip()::equalsIgnoreCase)) {
                people.add(actor.strip());
            }
            lifecycleNotices.record(new com.helix.common.notify.LifecycleNoticeService.Notice("LIFECYCLE_CLOSED",
                    "Counterparty", saved.getReference(), "closed:" + saved.getReference() + ":" + (closedEvent != null && closedEvent.getId() != null
                            ? "event-" + closedEvent.getId() : "cp-" + saved.getId()), null, saved.getReference(), people, v,
                    "system.counterparty-service"));
        }
        return saved;
    }

    // ---- re-KYC sweep (makes the declared-but-unreachable RE_KYC_DUE state reachable, D9) ----

    /**
     * Deterministic re-KYC sweep: flags every VERIFIED counterparty whose KYC is older than its
     * CDD tier's re-KYC interval (from the CDD_TIERS pack) as {@code RE_KYC_DUE}. The {@code asOf}
     * date lets an operator (or an e2e) evaluate due-ness at a point in time without waiting real
     * months; defaults to today. Idempotent (already-due rows are skipped), SYSTEM-audited, and
     * emits an advisory REKYC_DUE notification per flagged obligor.
     */
    @Transactional
    public Map<String, Object> reKycSweep(String asOfStr, String actor) {
        LocalDate asOf = asOfStr == null || asOfStr.isBlank() ? LocalDate.now() : LocalDate.parse(asOfStr);
        int scanned = 0, flagged = 0;
        List<String> flaggedRefs = new ArrayList<>();
        for (Counterparty cp : repository.findByKycStatus(KycStatus.VERIFIED.name())) {
            scanned++;
            if (cp.getVerifiedAt() == null) continue;
            int interval = config.reKycMonths(cp.getJurisdiction(), cp.getCddTier());
            LocalDate dueOn = LocalDate.ofInstant(cp.getVerifiedAt(), ZoneOffset.UTC).plusMonths(interval);
            if (asOf.isBefore(dueOn)) continue;   // not yet due at the evaluation date
            cp.setKycStatus(KycStatus.RE_KYC_DUE.name());
            cp.setReKycDueDate(dueOn);
            repository.save(cp);
            flagged++;
            flaggedRefs.add(cp.getReference());
            audit.engine("REKYC_DUE", "Counterparty", cp.getReference(),
                    "Re-KYC due (tier %s, verified %s, interval %dmo, due %s)".formatted(
                            cp.getCddTier(), cp.getVerifiedAt(), interval, dueOn),
                    Map.of("cddTier", nz(cp.getCddTier()), "intervalMonths", interval, "dueOn", dueOn.toString()));
            safeNotify(new NotificationService.Enqueue("REKYC_DUE", "REKYC_DUE", "Counterparty",
                    cp.getReference(), "rekyc:" + cp.getReference() + ":" + dueOn, cp.getJurisdiction(),
                    Map.of("borrower", nz(cp.getLegalName()), "reference", cp.getReference(),
                            "cddTier", nz(cp.getCddTier()), "dueDate", dueOn.toString(),
                            "rm", nz(cp.getRmId())), null), actor);
        }
        audit.engine("REKYC_SWEEP", "Counterparty", "batch",
                "Re-KYC sweep as of %s — flagged %d of %d verified".formatted(asOf, flagged, scanned),
                Map.of("asOf", asOf.toString(), "flagged", flagged, "scanned", scanned));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", asOf.toString());
        out.put("scanned", scanned);
        out.put("flagged", flagged);
        out.put("flaggedRefs", flaggedRefs);
        return out;
    }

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

    /** Best-effort default analysis currency from the jurisdiction, then the country ISO. */
    private String defaultCurrencyFor(String jurisdiction, String country) {
        String j = jurisdiction == null ? "" : jurisdiction.toUpperCase();
        if (j.startsWith("IN")) return "INR";
        if (j.startsWith("AE")) return "AED";
        String c = country == null ? "" : country.toUpperCase();
        return switch (c) {
            case "IN" -> "INR";
            case "AE" -> "AED";
            case "US" -> "USD";
            case "GB", "UK" -> "GBP";
            case "SG" -> "SGD";
            default -> null;
        };
    }

    @Transactional(readOnly = true)
    public List<Counterparty> list() {
        return repository.findAll();
    }

    /** At most this many references per query: SQLite binds one parameter per reference. */
    private static final int CLASSIFICATION_CHUNK = 500;

    /**
     * The exposure-norm classification of each named counterparty (B4): {@code reference}, {@code sector},
     * {@code country}, {@code groupId}, {@code groupReference}, exactly as stored (null where the record states
     * none). A reference this service does not hold is listed under {@code missing}, never invented. Read-only;
     * limit-service classifies its limit book with it.
     */
    @Transactional(readOnly = true)
    public Map<String, Object> classification(List<String> references) {
        java.util.LinkedHashSet<String> refs = new java.util.LinkedHashSet<>();
        for (String r : references == null ? List.<String>of() : references) {
            if (r != null && !r.isBlank()) refs.add(r.trim());
        }
        List<String> all = new java.util.ArrayList<>(refs);
        Map<String, Map<String, Object>> found = new java.util.LinkedHashMap<>();
        for (int i = 0; i < all.size(); i += CLASSIFICATION_CHUNK) {
            for (Object[] row : repository.classificationOf(all.subList(i, Math.min(all.size(), i + CLASSIFICATION_CHUNK)))) {
                Map<String, Object> m = new java.util.LinkedHashMap<>();
                m.put("reference", row[0]);
                m.put("sector", row[1]);
                m.put("country", row[2]);
                m.put("groupId", row[3]);
                m.put("groupReference", row[4]);
                found.put(String.valueOf(row[0]), m);
            }
        }
        List<String> missing = all.stream().filter(r -> !found.containsKey(r)).toList();
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("counterparties", new java.util.ArrayList<>(found.values()));
        out.put("missing", missing);
        out.put("requested", all.size());
        return out;
    }

    @Transactional(readOnly = true)
    public Counterparty get(Long id) {
        return repository.findById(id).orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
    }

    @Transactional(readOnly = true)
    public Counterparty getByReference(String reference) {
        return repository.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + reference));
    }

    /** Theme P (week 4): the KYC sign-off gate on people; optional, so a slice without the register signs off as before. */
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<com.helix.counterparty.individual.IndividualKycGate> peopleGateProvider;

    /**
     * Final CDD risk-tier sign-off (PRD §1 HITL gate). Two conditions, both enforced here:
     * (1) maker≠checker — the named human who signs off must differ from the counterparty's
     *     creator (SoD; skipped only for legacy rows with no recorded creator);
     * (2) no open hits ≥ MEDIUM — KYC cannot be verified while any screening hit at/above
     *     MEDIUM severity remains OPEN or ESCALATED.
     */
    @Transactional
    public Counterparty verifyKyc(Long id, String actor) {
        Counterparty cp = get(id);
        // Authorization (maker≠checker) is checked BEFORE the business-rule block below: an
        // actor who may not sign off learns nothing about the screening state. Fail-CLOSED on an
        // unknown creator — a record with no recorded creator (should not occur after the
        // audit-trail backfill) is refused rather than silently bypassing SoD.
        String creator = cp.getCreatedBy();
        // Theme I: a channel prospect was created by the channel's API client, which no person can ever equal; its
        // maker is the bank person who ADOPTED it, and it is not signed off before that adoption.
        if (cp.getSourceChannel() != null && creator != null && creator.toLowerCase(java.util.Locale.ROOT).startsWith("apiclient.")) {
            if (cp.getIntakeAdoptedBy() == null || cp.getIntakeAdoptedBy().isBlank()) {
                throw ApiException.forbiddenAutonomy("This counterparty came in through the " + cp.getSourceChannel()
                        + " channel: a bank person adopts it before its CDD sign-off");
            }
            creator = cp.getIntakeAdoptedBy();
        }
        if (creator == null || creator.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "Segregation of duties cannot be verified: this counterparty has no recorded creator; "
                            + "a named creator must be established before CDD sign-off");
        }
        if (creator.equals(actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Segregation of duties: the CDD risk-tier sign-off must be a different named human "
                            + "than the counterparty's creator or adopter (" + creator + ")");
        }
        List<ScreeningHit> open = hits.findByCounterpartyIdOrderBySeverityDesc(id).stream()
                .filter(h -> isBlockingDisposition(h.getDisposition()))
                .filter(h -> severityRank(h.getSeverity()) >= severityRank("MEDIUM"))
                .toList();
        if (!open.isEmpty()) {
            throw ApiException.conflict(
                    "Cannot verify KYC: %d unresolved screening hit(s) at/above MEDIUM severity".formatted(open.size()));
        }
        // Data-quality precondition: every MANDATORY borrower-profile tab (per the jurisdiction+
        // segment BORROWER_PROFILE_POLICY) must be complete before CDD sign-off. Config-driven — an
        // empty/relaxed policy blocks nothing; a strict one lists the outstanding tabs.
        var completeness = profileService.completenessFor(cp);
        if (completeness.signOffBlocked()) {
            throw ApiException.conflict(
                    "Cannot sign off CDD: mandatory borrower-profile tab(s) incomplete — "
                            + String.join(", ", completeness.blockingTabs()));
        }
        // Theme P (week 4): the people gate of INDIVIDUAL_IDENTITY_POLICY (shipped OFF); null unless in force and passed.
        com.helix.counterparty.individual.IndividualKycGate peopleGate = peopleGateProvider == null ? null : peopleGateProvider.getIfAvailable();
        Map<String, Object> peopleGateDetail = peopleGate == null ? null : peopleGate.requireReady(cp, actor);
        cp.setKycStatus(KycStatus.VERIFIED.name());
        cp.setVerifiedBy(actor);
        Instant verifiedAt = Instant.now();
        cp.setVerifiedAt(verifiedAt);
        // Anchor the next re-KYC due date to verification (was anchored to creation), per the
        // CDD tier's interval — so the sweep and the displayed due date agree.
        cp.setReKycDueDate(LocalDate.ofInstant(verifiedAt, ZoneOffset.UTC)
                .plusMonths(config.reKycMonths(cp.getJurisdiction(), cp.getCddTier())));
        audit.human(actor, "KYC_VERIFIED", "Counterparty", cp.getReference(),
                "CDD risk tier %s signed off; KYC verified".formatted(cp.getCddTier()),
                peopleGateDetail == null ? Map.of("cddTier", cp.getCddTier()) : Map.of("cddTier", cp.getCddTier(), "peopleGate", peopleGateDetail));
        return repository.save(cp);
    }

    // ---- statutory identifiers + hygiene RAG ----------------------------------------------------

    /** Trim + uppercase an identifier; blank collapses to null (identifiers are optional). */
    static String normalizeIdentifier(String value) {
        return value == null || value.isBlank() ? null : value.trim().toUpperCase();
    }

    /**
     * CORE statutory identifiers — the ones whose ABSENCE is itself a hygiene gap (AMBER).
     * Keyed by COUNTERPARTY_IDENTIFIERS rule field name.
     */
    static Map<String, Object> identifierValues(Counterparty cp) {
        Map<String, Object> ids = new LinkedHashMap<>();
        ids.put("pan", cp.getPan());
        ids.put("gstin", cp.getGstin());
        ids.put("lei", cp.getLei());
        ids.put("cin", cp.getCin());
        return ids;
    }

    /**
     * CONDITIONALLY-APPLICABLE India-Stack identifiers. These are format-validated whenever
     * they are captured, but their absence is NOT a hygiene gap: Udyam applies only to MSMEs,
     * IEC only to importers/exporters, TAN only to tax deductors. Keeping them out of
     * {@link #identifierValues} is deliberate — folding them in would mark every ordinary
     * corporate AMBER for "missing" identifiers it is not required to hold.
     */
    static Map<String, Object> conditionalIdentifierValues(Counterparty cp) {
        Map<String, Object> ids = new LinkedHashMap<>();
        ids.put("udyamRegistration", cp.getUdyamRegistration());
        ids.put("tan", cp.getTan());
        ids.put("iec", cp.getIec());
        return ids;
    }

    /** Every identifier the validation domain covers — core + conditionally applicable. */
    static Map<String, Object> allIdentifierValues(Counterparty cp) {
        Map<String, Object> ids = identifierValues(cp);
        ids.putAll(conditionalIdentifierValues(cp));
        return ids;
    }

    /**
     * Format-validate the supplied identifiers against the VALIDATION_PARAMETER master
     * (400 aggregating every failure). Absent identifiers skip; WARN-severity findings
     * are logged, never blocking. Shared by counterparty create and prospect create.
     */
    static void validateIdentifiers(Counterparty cp, ConfigValidator validator) {
        List<String> warnings = validator.validate(IDENTIFIER_VALIDATION_DOMAIN, allIdentifierValues(cp));
        if (!warnings.isEmpty()) {
            log.warn("Identifier validation warnings for {}: {}", cp.getLegalName(), warnings);
        }
    }

    /**
     * Deterministic data-hygiene RAG — a read-only aggregation of identifier formats,
     * screening state, and KYC state. RED: any malformed identifier or an unresolved
     * screening hit at/above HIGH severity. AMBER: missing identifiers, lower-severity
     * unresolved hits, or KYC not verified. GREEN: identifiers present + valid AND
     * screening clear AND KYC verified. No authoritative figure is touched.
     */
    @Transactional
    public HygieneResult hygiene(Long id) {
        Counterparty cp = get(id);
        List<HygieneCheck> checkList = new ArrayList<>();
        boolean red = false, amber = false;

        // 1) statutory identifiers — format/checksum per the VALIDATION_PARAMETER master.
        Map<String, Object> ids = identifierValues(cp);
        // Malformed-ness is evaluated over EVERY identifier (core + India-Stack) so a captured
        // but malformed Udyam/TAN/IEC still drives RED.
        Set<String> malformed = validator.evaluate(IDENTIFIER_VALIDATION_DOMAIN, allIdentifierValues(cp))
                .stream()
                .map(ConfigValidator.RuleFailure::field)
                .collect(Collectors.toSet());
        for (Map.Entry<String, Object> e : ids.entrySet()) {
            String value = e.getValue() == null ? "" : String.valueOf(e.getValue());
            if (value.isBlank()) {
                checkList.add(new HygieneCheck("identifier." + e.getKey(), "MISSING", "not captured"));
                amber = true;
            } else if (malformed.contains(e.getKey())) {
                checkList.add(new HygieneCheck("identifier." + e.getKey(), "MALFORMED",
                        value + " fails format/checksum validation"));
                red = true;
            } else {
                checkList.add(new HygieneCheck("identifier." + e.getKey(), "VALID", value));
            }
        }
        // Conditionally-applicable identifiers: reported only when CAPTURED. Absence is not a
        // hygiene gap (an ordinary corporate holds no Udyam), so these never drive AMBER —
        // but a captured malformed value is still RED.
        for (Map.Entry<String, Object> e : conditionalIdentifierValues(cp).entrySet()) {
            String value = e.getValue() == null ? "" : String.valueOf(e.getValue());
            if (value.isBlank()) {
                continue;
            }
            if (malformed.contains(e.getKey())) {
                checkList.add(new HygieneCheck("identifier." + e.getKey(), "MALFORMED",
                        value + " fails format/checksum validation"));
                red = true;
            } else {
                checkList.add(new HygieneCheck("identifier." + e.getKey(), "VALID", value));
            }
        }

        // 2) screening — unresolved severe hits drive RED; any other unresolved hit AMBER.
        List<ScreeningHit> unresolved = hits.findByCounterpartyIdOrderBySeverityDesc(id).stream()
                .filter(h -> isBlockingDisposition(h.getDisposition()))
                .toList();
        long severe = unresolved.stream()
                .filter(h -> severityRank(h.getSeverity()) >= severityRank("HIGH"))
                .count();
        if (severe > 0) {
            checkList.add(new HygieneCheck("screening", "SEVERE_OPEN",
                    severe + " unresolved screening hit(s) at/above HIGH severity"));
            red = true;
        } else if (!unresolved.isEmpty()) {
            checkList.add(new HygieneCheck("screening", "OPEN",
                    unresolved.size() + " unresolved lower-severity screening hit(s)"));
            amber = true;
        } else {
            checkList.add(new HygieneCheck("screening", "CLEAR", "no unresolved screening hits"));
        }

        // 3) KYC — verified or not.
        if (KycStatus.VERIFIED.name().equals(cp.getKycStatus())) {
            checkList.add(new HygieneCheck("kyc", "VERIFIED", "verified by " + cp.getVerifiedBy()));
        } else {
            checkList.add(new HygieneCheck("kyc", "NOT_VERIFIED", "KYC status " + cp.getKycStatus()));
            amber = true;
        }

        String status = red ? "RED" : amber ? "AMBER" : "GREEN";
        audit.engine("HYGIENE_ASSESSED", "Counterparty", cp.getReference(),
                "Data-hygiene RAG %s across %d check(s)".formatted(status, checkList.size()),
                Map.of("status", status, "checks", checkList.size()));
        return new HygieneResult(cp.getId(), cp.getReference(), status, checkList);
    }

    private boolean isBlockingDisposition(String disposition) {
        return "OPEN".equals(disposition) || "ESCALATED".equals(disposition);
    }

    static int severityRank(String severity) {
        return switch (severity) {
            case "SEVERE" -> 4;
            case "HIGH" -> 3;
            case "MEDIUM" -> 2;
            default -> 1;
        };
    }
}
