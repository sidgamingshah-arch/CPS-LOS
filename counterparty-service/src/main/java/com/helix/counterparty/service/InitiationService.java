package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.notify.NotificationService;
import com.helix.common.util.References;
import com.helix.common.validate.ConfigValidator;
import com.helix.common.web.ApiException;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.client.ConfigMasterClient.MasterRecordDto;
import com.helix.counterparty.dto.InitiationDtos.CreateProspectRequest;
import com.helix.counterparty.dto.InitiationDtos.CreationSummary;
import com.helix.counterparty.dto.InitiationDtos.DedupMatch;
import com.helix.counterparty.dto.InitiationDtos.DedupResult;
import com.helix.counterparty.dto.InitiationDtos.NegativeHit;
import com.helix.counterparty.dto.InitiationDtos.NegativeResult;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.ExternalCheck;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.ExternalCheckRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;

/**
 * Credit-initiation lifecycle (PRD Stage 1-3): create a prospect, run the
 * configurable deduplication check and negative check, assemble the obligor
 * creation summary, capture the RM decision (proceed/drop), and approve a prospect
 * into an obligor. Auto-cleanup discards stale drafts per the configurable master.
 */
@Service
public class InitiationService {

    private static final Set<String> NAME_STOPWORDS = Set.of(
            "ltd", "limited", "pvt", "private", "llc", "llp", "inc", "co", "company", "corp",
            "plc", "the", "and", "spv", "holdings", "holding", "group");

    /**
     * Identifier accessors keyed by the field names DEDUP_RULES.identifierFields may list.
     * A configured field with no accessor is ignored (not an error).
     */
    private static final Map<String, Function<Counterparty, String>> ID_ACCESSORS = Map.of(
            "registrationNo", Counterparty::getRegistrationNo,
            "pan", Counterparty::getPan,
            "gstin", Counterparty::getGstin,
            "lei", Counterparty::getLei,
            "cin", Counterparty::getCin);

    private final CounterpartyRepository repository;
    private final ExternalCheckRepository checks;
    private final ConfigMasterClient config;
    private final AuditService audit;
    private final ConfigValidator validator;
    private final com.helix.common.rbac.ActorDirectory roles;
    private final NotificationService notifications;

    private static final Logger log = LoggerFactory.getLogger(InitiationService.class);

    public InitiationService(CounterpartyRepository repository, ExternalCheckRepository checks,
                             ConfigMasterClient config, AuditService audit, ConfigValidator validator,
                             com.helix.common.rbac.ActorDirectory roles,
                             NotificationService notifications) {
        this.repository = repository;
        this.checks = checks;
        this.config = config;
        this.audit = audit;
        this.validator = validator;
        this.roles = roles;
        this.notifications = notifications;
    }

    /**
     * Fail-soft enqueue for the failure that actually happens in production: the transport cannot
     * deliver. That never reaches this catch — the row is persisted FAILED and the caller's
     * transaction still commits.
     *
     * <p><b>Not a blanket guarantee.</b> {@code enqueue} runs in the CALLER's transaction
     * (propagation REQUIRED; {@code REQUIRES_NEW} deadlocks the one-connection SQLite pool), so a
     * PERSISTENCE-layer failure has already marked the transaction rollback-only and this catch
     * cannot save the approval — it absorbs template/routing faults, not that.
     */
    private void safeNotify(NotificationService.Enqueue cmd, String actor) {
        try {
            notifications.enqueue(cmd, actor);
        } catch (Exception e) {
            log.warn("notification enqueue failed for {} ({})", cmd.eventType(), e.getMessage());
        }
    }

    @Transactional
    public Counterparty createProspect(CreateProspectRequest req, String actor) {
        // First-line gate: sourcing a borrower is coverage work. A second/third-line actor
        // (e.g. COMPLIANCE) may not create a prospect; unroled/system connectors stay permissive.
        roles.requireRecognised(actor, com.helix.common.rbac.ProtectedAction.ORIGINATE);
        Counterparty cp = prospectFrom(req);
        cp.setRmId(actor);                       // default RM = creator (automated ownership resolution)
        cp.setCreatedBy(actor);                  // maker — anchors maker≠checker on obligor approval
        Counterparty saved = repository.save(cp);
        audit.human(actor, "PROSPECT_CREATED", "Counterparty", saved.getReference(),
                "Initiated prospect %s (%s, %s)".formatted(saved.getLegalName(), saved.getBorrowerType(), saved.getSegment()),
                Map.of("borrowerType", saved.getBorrowerType(), "defaultRm", actor));
        return saved;
    }

    /**
     * Theme I: a PROSPECT created by a channel's application intake (counterparty-service's SERVICE-only
     * {@code /api/initiation/intake/resolve}, called by origination as {@code system.origination-service}). The same
     * field mapping as {@link #createProspect} (one builder), with three differences: {@code createdBy} is the channel's
     * API client (so obligor approval needs a named person's ADOPTION first — {@link #approveObligor}); there is NO RM of
     * record ({@code rmId} null — ownership moves only through a CLAIM or a REASSIGN that is accepted); and
     * {@code PROSPECT_CREATED} is stamped SYSTEM under the channel's principal. Joins the caller's transaction.
     */
    @Transactional
    public Counterparty createProspectFromIntake(CreateProspectRequest req, String channel, String customerExternalRef,
                                                 String channelPrincipal) {
        Counterparty cp = prospectFrom(req);
        cp.setRmId(null);
        cp.setCreatedBy(channelPrincipal);
        cp.setSourceChannel(channel);
        cp.setSourceExternalRef(customerExternalRef == null || customerExternalRef.isBlank() ? null
                : customerExternalRef.strip());
        Counterparty saved = repository.save(cp);
        Map<String, Object> detail = new java.util.LinkedHashMap<>();
        detail.put("borrowerType", saved.getBorrowerType());
        detail.put("sourceChannel", channel);
        detail.put("rmOfRecord", "none (unowned until a CLAIM or REASSIGN is accepted)");
        audit.system(channelPrincipal, "PROSPECT_CREATED", "Counterparty", saved.getReference(),
                "Prospect %s created by the %s channel's intake (no RM of record; needs a named person's adoption)"
                        .formatted(saved.getReference(), channel), detail);
        return saved;
    }

    /** The prospect's fields from a create request (shared by {@link #createProspect} and the channel intake). */
    private Counterparty prospectFrom(CreateProspectRequest req) {
        Counterparty cp = new Counterparty();
        cp.setReference(References.forCounterparty());
        cp.setLegalName(req.legalName());
        cp.setLegalForm(req.legalForm());
        cp.setRegistrationNo(req.registrationNo());
        cp.setPan(CounterpartyService.normalizeIdentifier(req.pan()));
        cp.setGstin(CounterpartyService.normalizeIdentifier(req.gstin()));
        cp.setLei(CounterpartyService.normalizeIdentifier(req.lei()));
        cp.setCin(CounterpartyService.normalizeIdentifier(req.cin()));
        CounterpartyService.validateIdentifiers(cp, validator);
        cp.setJurisdiction(req.jurisdiction());
        cp.setSegment(req.segment());
        cp.setSector(req.sector());
        cp.setCountry(req.country());
        cp.setIndustry(req.industry());
        cp.setSubIndustry(req.subIndustry());
        cp.setBusinessSegment(req.businessSegment());
        cp.setSubSegment(req.subSegment());
        cp.setPep(req.pep());
        cp.setAdverseMedia(req.adverseMedia());
        cp.setHighRiskJurisdiction(req.highRiskJurisdiction());
        cp.setComplexOwnership(req.complexOwnership());
        cp.setRecordType("PROSPECT");
        cp.setLifecycleStatus("DRAFT");
        cp.setBorrowerType(req.borrowerType() == null ? "NTB" : req.borrowerType().toUpperCase());
        cp.setKycStatus("NOT_STARTED");
        cp.setCddTier("STANDARD");
        cp.setLastActivityAt(Instant.now());
        return cp;
    }

    // ---------------------------------------------------------- deduplication

    @Transactional(readOnly = true)
    public DedupResult dedupCheck(Long prospectId) {
        return dedupAgainst(get(prospectId), prospectId, prospectId);
    }

    /**
     * Dedup a NOT-YET-PERSISTED candidate (e.g. a borrower pulled from CRM before creation)
     * against the existing book using the same DEDUP_RULES logic as {@link #dedupCheck(Long)}.
     * Nothing is created — this only reports matches so the caller can link/enrich instead of
     * creating a duplicate obligor.
     */
    @Transactional(readOnly = true)
    public DedupResult dedupCandidate(Counterparty candidate) {
        return dedupAgainst(candidate, null, null);
    }

    private DedupResult dedupAgainst(Counterparty subject, Long excludeId, Long reportProspectId) {
        Map<String, Object> rules = config.dedupRules();
        double threshold = ((Number) rules.getOrDefault("nameMatchThreshold", 0.82)).doubleValue();
        String strategy = String.valueOf(rules.getOrDefault("strategy", "NAME_AND_IDENTIFIER"));
        List<String> idFields = ((List<?>) rules.getOrDefault("identifierFields", List.of("registrationNo")))
                .stream().map(String::valueOf).toList();
        boolean andCombine = "AND".equalsIgnoreCase(String.valueOf(rules.getOrDefault("combineWith", "OR")));
        Set<String> subjectTokens = nameTokens(subject.getLegalName());

        List<DedupMatch> matches = new ArrayList<>();
        for (Counterparty c : repository.findAll()) {
            if ((excludeId != null && c.getId().equals(excludeId)) || "DISCARDED".equals(c.getLifecycleStatus())) {
                continue;
            }
            boolean idMatch = identifierMatch(subject, c, idFields, andCombine);
            double nameScore = jaccard(subjectTokens, nameTokens(c.getLegalName()));
            boolean nameMatch = nameScore >= threshold;
            if (!idMatch && !nameMatch) {
                continue;
            }
            String matchType = idMatch && nameMatch ? "NAME_AND_IDENTIFIER" : idMatch ? "IDENTIFIER" : "NAME";
            double score = idMatch ? Math.max(1.0, nameScore) : nameScore;
            matches.add(new DedupMatch(c.getId(), c.getReference(), c.getLegalName(), c.getRmId(),
                    c.getSegment(), c.getKycStatus(), c.getLifecycleStatus(), matchType,
                    Math.round(score * 1000.0) / 1000.0,
                    c.getUpdatedAt() == null ? null : c.getUpdatedAt().toString()));
        }
        matches.sort((a, b) -> Double.compare(b.score(), a.score()));
        return new DedupResult(reportProspectId, strategy, idFields, matches.size(), matches);
    }

    /**
     * Match on the identifiers DEDUP_RULES configures (identifierFields + combineWith) —
     * registrationNo plus the statutory pan/gstin/lei/cin columns. The blank guard is
     * load-bearing: two prospects that both lack an identifier must never match on it.
     */
    private boolean identifierMatch(Counterparty a, Counterparty b, List<String> fields, boolean andCombine) {
        boolean any = false, all = true, sawField = false;
        for (String f : fields) {
            Function<Counterparty, String> acc = ID_ACCESSORS.get(f);
            if (acc == null) {
                continue;   // configured identifier the entity does not (yet) carry — ignore
            }
            String av = acc.apply(a);
            if (!notBlank(av)) {
                all = false;
                continue;   // blank on the subject side cannot match
            }
            sawField = true;
            boolean eq = av.equalsIgnoreCase(acc.apply(b));
            any |= eq;
            all &= eq;
        }
        return sawField && (andCombine ? all : any);
    }

    private Set<String> nameTokens(String name) {
        if (name == null) return Set.of();
        return Arrays.stream(name.toLowerCase().replaceAll("[^a-z0-9 ]", " ").split("\\s+"))
                .filter(t -> t.length() > 1 && !NAME_STOPWORDS.contains(t))
                .collect(Collectors.toCollection(HashSet::new));
    }

    private double jaccard(Set<String> a, Set<String> b) {
        if (a.isEmpty() || b.isEmpty()) return 0.0;
        Set<String> inter = new HashSet<>(a);
        inter.retainAll(b);
        Set<String> union = new HashSet<>(a);
        union.addAll(b);
        return (double) inter.size() / union.size();
    }

    // ------------------------------------------------------------ negative check

    @Transactional(readOnly = true)
    public NegativeResult negativeCheck(Long prospectId) {
        Counterparty cp = get(prospectId);
        return negativeCheck(cp.getLegalName(), cp.getCountry());
    }

    @Transactional(readOnly = true)
    public NegativeResult negativeCheck(String name, String country) {
        return negativeCheck(name, country, config.negativeList());
    }

    /**
     * Theme I (review fix a-correctness-3): the same check over the NEGATIVE_LIST read STRICTLY — a 502 when the list
     * cannot be read, so a check that never ran is never recorded as clean. The channel intake's door uses it.
     */
    public NegativeResult negativeCheckStrict(String name, String country) {
        return negativeCheck(name, country, config.negativeListStrict());
    }

    private NegativeResult negativeCheck(String name, String country, List<MasterRecordDto> list) {
        List<NegativeHit> hits = new ArrayList<>();
        Set<String> nameTokens = nameTokens(name);
        for (MasterRecordDto r : list) {
            Map<String, Object> p = r.payload();
            String type = String.valueOf(p.getOrDefault("type", ""));
            String value = String.valueOf(p.getOrDefault("value", ""));
            String reason = String.valueOf(p.getOrDefault("reason", ""));
            if ("COUNTRY".equalsIgnoreCase(type) && value.equalsIgnoreCase(country)) {
                hits.add(new NegativeHit(type, value, reason, "country=" + country));
            } else if ("ENTITY".equalsIgnoreCase(type)) {
                double s = jaccard(nameTokens, nameTokens(value));
                if (s >= 0.6 || (name != null && name.toLowerCase().contains(value.toLowerCase()))) {
                    hits.add(new NegativeHit(type, value, reason, "name~" + value));
                }
            }
        }
        return new NegativeResult(!hits.isEmpty(), hits);
    }

    // -------------------------------------------------------- creation summary

    @Transactional(readOnly = true)
    public CreationSummary creationSummary(Long prospectId) {
        Counterparty cp = get(prospectId);
        DedupResult dedup = dedupCheck(prospectId);
        NegativeResult negative = negativeCheck(prospectId);
        List<Map<String, Object>> extView = checks.findByCounterpartyIdOrderByCheckTypeAsc(prospectId).stream()
                .map(this::checkView).toList();
        Map<String, Object> groupExposure = cp.getGroupId() == null ? Map.of("tagged", false)
                : Map.of("tagged", true, "groupId", cp.getGroupId(),
                "members", repository.findByGroupId(cp.getGroupId()).size());

        Map<String, Object> industry = config.listActive("INDUSTRY_BENCHMARK").stream()
                .filter(r -> r.recordKey().equalsIgnoreCase(cp.getSector()) || r.recordKey().equalsIgnoreCase(cp.getIndustry()))
                .findFirst().map(MasterRecordDto::payload).orElse(Map.of());

        List<String> blockers = new ArrayList<>();
        if (negative.hit()) blockers.add("On negative list: " + negative.matches().size() + " match(es)");
        long openHits = checks.findByCounterpartyIdOrderByCheckTypeAsc(prospectId).stream()
                .filter(c -> "HIT".equals(c.getStatus())).count();
        if (openHits > 0) blockers.add(openHits + " external check HIT(s) require disposition");
        if (dedup.matchCount() > 0) blockers.add(dedup.matchCount() + " possible duplicate(s) — confirm linkage");

        return new CreationSummary(prospectId, cp.getLegalName(), cp.getRecordType(), cp.getLifecycleStatus(),
                dedup, negative, extView, groupExposure, industry, blockers);
    }

    private Map<String, Object> checkView(ExternalCheck c) {
        return Map.of("checkType", c.getCheckType(), "status", c.getStatus(), "source", c.getSourceSystem(),
                "entityType", c.getEntityType(), "entityName", c.getEntityName(),
                "lastFetchedAt", String.valueOf(c.getLastFetchedAt()));
    }

    // -------------------------------------------------------------- decisions

    @Transactional
    public Counterparty decide(Long prospectId, boolean proceed, String reason, String actor) {
        Counterparty cp = get(prospectId);
        cp.setLastActivityAt(Instant.now());
        if (!proceed) {
            cp.setLifecycleStatus("DROPPED");
            cp.setDroppedReason(reason);
            audit.human(actor, "PROSPECT_DROPPED", "Counterparty", cp.getReference(),
                    "Lead dropped: " + reason, Map.of("reason", String.valueOf(reason)));
        } else {
            audit.human(actor, "PROSPECT_PROCEED", "Counterparty", cp.getReference(),
                    "RM decided to proceed with obligor creation", Map.of());
        }
        return repository.save(cp);
    }

    @Transactional
    public Counterparty approveObligor(Long prospectId, String actor) {
        Counterparty cp = get(prospectId);
        if ("DROPPED".equals(cp.getLifecycleStatus()) || "DISCARDED".equals(cp.getLifecycleStatus())) {
            throw ApiException.conflict("Cannot approve a dropped/discarded prospect");
        }
        NegativeResult neg = negativeCheck(prospectId);
        if (neg.hit()) {
            throw ApiException.conflict("Cannot create obligor: subject is on the negative list");
        }
        // SoD: the human who approves a prospect into an obligor must differ from its creator
        // (maker≠checker). Evaluated AFTER the hard negative-list block so a sanctioned prospect is
        // still refused (409) regardless of who approves it. Fail-CLOSED on an unknown creator — a
        // record with no recorded creator (should not occur after the audit-trail backfill) is
        // refused rather than silently bypassing SoD.
        String creator = cp.getCreatedBy();
        // Theme I: a channel prospect's creator is the channel's API client, so a single person would otherwise be
        // its only human — the maker is the named person who ADOPTED it (POST /api/initiation/intake/{id}/adopt).
        if (cp.getSourceChannel() != null && !cp.getSourceChannel().isBlank()) {
            String adopter = cp.getIntakeAdoptedBy();
            if (adopter == null || adopter.isBlank()) {
                throw ApiException.forbiddenAutonomy("Segregation of duties: this prospect came through the "
                        + cp.getSourceChannel() + " channel's intake and no named person has adopted it as its maker yet;"
                        + " a person holding originate adopts it (Channel intake register · Adopt as maker), then a"
                        + " different person approves it");
            }
            if (adopter.equalsIgnoreCase(actor == null ? "" : actor.strip())) {
                throw ApiException.forbiddenAutonomy("Segregation of duties: obligor approval must be a different named"
                        + " person than the one who adopted this channel prospect (" + adopter + ")");
            }
            creator = adopter;
        }
        if (creator == null || creator.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "Segregation of duties cannot be verified: this prospect has no recorded creator; "
                            + "a named creator must be established before obligor approval");
        }
        if (creator.equals(actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Segregation of duties: obligor approval must be a different named human than the "
                            + "prospect creator (" + creator + ")");
        }
        cp.setRecordType("OBLIGOR");
        cp.setLifecycleStatus("ACTIVE");
        cp.setExternalId("CRM-" + cp.getReference());     // mapping to CRM/core obligor id
        cp.setLastActivityAt(Instant.now());
        Counterparty saved = repository.save(cp);
        audit.human(actor, "OBLIGOR_CREATED", "Counterparty", saved.getReference(),
                "Prospect approved into obligor %s".formatted(saved.getLegalName()),
                Map.of("externalId", saved.getExternalId(), "rm", String.valueOf(saved.getRmId())));
        // A REAL notification through the governed path (EMAIL_TEMPLATE + NOTIFICATION_ROUTE +
        // transport router). This previously stamped an audit line merely NAMING the template and
        // enqueued nothing: the RM who now owns a live obligor was never told it went active.
        safeNotify(new NotificationService.Enqueue("OBLIGOR_APPROVED", "OBLIGOR_APPROVED",
                "Counterparty", saved.getReference(),
                "obligor-approved:" + saved.getReference(), saved.getJurisdiction(),
                Map.of("borrower", saved.getLegalName() == null ? "" : saved.getLegalName(),
                        "reference", saved.getReference(),
                        "rm", String.valueOf(saved.getRmId()),
                        "externalId", String.valueOf(saved.getExternalId())),
                null), actor);
        return saved;
    }

    /** Discards prospects left in DRAFT beyond the configurable cleanup window. */
    @Transactional
    public Map<String, Object> autoCleanup(String actor) {
        int months = config.draftCleanupMonths();
        Instant cutoff = Instant.now().minus((long) months * 30, ChronoUnit.DAYS);
        List<Counterparty> stale = repository.findByRecordTypeAndLifecycleStatus("PROSPECT", "DRAFT").stream()
                .filter(c -> c.getCreatedAt() != null && c.getCreatedAt().isBefore(cutoff))
                .toList();
        stale.forEach(c -> {
            c.setLifecycleStatus("DISCARDED");
            repository.save(c);
        });
        audit.engine("PROSPECT_AUTO_CLEANUP", "Counterparty", "batch",
                "Discarded %d draft prospect(s) older than %d months".formatted(stale.size(), months),
                Map.of("discarded", stale.size(), "months", months));
        return Map.of("cleanupMonths", months, "discarded", stale.size(),
                "discardedRefs", stale.stream().map(Counterparty::getReference).toList());
    }

    @Transactional(readOnly = true)
    public Counterparty get(Long id) {
        return repository.findById(id).orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
    }

    private boolean notBlank(String s) {
        return s != null && !s.isBlank();
    }
}
