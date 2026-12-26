package com.helix.counterparty.extdata;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalDataDomains;
import com.helix.common.ingest.ExternalDataDomains.Spec;
import com.helix.common.ingest.ExternalData.Landing;
import com.helix.common.ingest.Ingestion;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.IngestionRecord;
import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import java.util.function.Function;
import java.util.stream.Collectors;

/**
 * The external data connector hub (roadmap D3): every call to an external data provider goes through here.
 *
 * <h2>Before any byte leaves</h2>
 * <ol>
 *   <li>A named PERSON holding {@code external-data-fetch} asks (X-Actor 400; a SYSTEM / SERVICE / AI principal 403).</li>
 *   <li>The subject carries an identifier the domain needs (CIN, PAN, GSTIN, consent handle, legal name) — else 409
 *       {@code EXTERNAL_DATA_SUBJECT_INCOMPLETE}.</li>
 *   <li>The registry is read fresh from config-service (unreachable = 502, nothing sent). The domain's providers are
 *       tried in the governed {@code EXTERNAL_DATA_ROUTING} order (or the one provider asked for). Each attempt is
 *       refused, logged and audited — and the next provider tried — when the provider is not listed, not APPROVED,
 *       not connected, its licence has expired, its endpoint's host differs from its approved host, or that host is
 *       not on the {@code DATA} egress allow-list.</li>
 *   <li>Quota: a provider whose metered calls this period have reached its quota (plus any extra calls a named person
 *       granted, with a reason) is refused 409 {@code EXTERNAL_DATA_QUOTA_EXHAUSTED} — the chain stops; the remedy is
 *       the override, never a silent switch to a dearer provider.</li>
 * </ol>
 *
 * <h2>The call and what lands</h2>
 * <p>The request is POSTed (exact bytes hashed) with the provider's own timeout; a 5xx, a timeout, a refused
 * connection or an unusable 200 is UNAVAILABLE / INVALID_RESPONSE and the next provider in the governed order is
 * tried (FALLBACK, audited). A 4xx is the provider refusing the request: the chain stops (another provider would be
 * asked the same wrong question). A usable 200 is metered (unit cost and currency recorded on the call), its exact
 * bytes are stored as evidence in the DMS (E1 scans them; a quarantined answer never lands), and the domain's
 * connector maps it onto the canonical Envelope → Connector → IngestionGuard path, idempotent on
 * {@code (source, XDATA/<domain>/<provider>/<providerReference>)}. Counterparty-owned domains land here
 * ({@link ExternalDataRecord}); GSTN and Account Aggregator answers are handed to origination-service, which lands
 * them beside the spread. When nothing could be read the domain reads NOT_STATED — never an empty "clean" list.</p>
 *
 * <p>Nothing here writes the counterparty master, a KYC state, a rating or any figure of record.</p>
 */
@Service
public class ExternalDataHub {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private static final Logger log = LoggerFactory.getLogger(ExternalDataHub.class);
    private static final TypeReference<Map<String, Object>> MAP = new TypeReference<>() { };

    public static final String CURRENT = "CURRENT";
    public static final String SUPERSEDED = "SUPERSEDED";

    private final ExternalDataRegistry registry;
    private final ExternalDataHttp http;
    private final ExternalDataCallRepository calls;
    private final ExternalDataRecordRepository records;
    private final ExternalDataQuotaOverrideRepository overrides;
    private final CounterpartyRepository counterparties;
    private final IngestionGuard guard;
    private final DocumentStoreService dms;
    private final AuditService audit;
    private final ActorDirectory directory;
    private final LlmEgressPolicy egress;
    private final TransactionTemplate tx;
    private final ObjectMapper json = new ObjectMapper();

    /** Theme U: a SCREENING domain's hits land through the EXISTING screening connector. */
    private com.helix.counterparty.service.ScreeningIngestionService screening;

    @org.springframework.beans.factory.annotation.Autowired
    void setScreening(com.helix.counterparty.service.ScreeningIngestionService screening) {
        this.screening = screening;
    }

    public ExternalDataHub(ExternalDataRegistry registry, ExternalDataHttp http, ExternalDataCallRepository calls,
                           ExternalDataRecordRepository records, ExternalDataQuotaOverrideRepository overrides,
                           CounterpartyRepository counterparties, IngestionGuard guard, DocumentStoreService dms,
                           AuditService audit, ActorDirectory directory, LlmEgressPolicy egress,
                           PlatformTransactionManager txm) {
        this.registry = registry;
        this.http = http;
        this.calls = calls;
        this.records = records;
        this.overrides = overrides;
        this.counterparties = counterparties;
        this.guard = guard;
        this.dms = dms;
        this.audit = audit;
        this.directory = directory;
        this.egress = egress;
        this.tx = new TransactionTemplate(txm);
        // U3e: build the closed wire-mapping catalogue at boot, so a broken shipped mapping fails the start, not a call
        com.helix.common.ingest.wire.ExternalDataWires.describe();
    }

    /** What a person asks for. Every field optional. */
    public record FetchRequest(String providerCode, Boolean force, String applicationRef, String consentHandle,
                               String gstin, Map<String, String> identifiers) {
    }

    /** origination-service's retrieve request for a domain it keeps (GSTN, AA). */
    public record RetrieveRequest(String counterpartyRef, String domain, String providerCode, String applicationRef,
                                  String consentHandle, String gstin, String consentRef, List<String> fiTypes,
                                  String dataFrom, String dataTo) {
    }

    /** Week U3 (lane d): the Account Aggregator consent gate (AA is fetched only inside a registered live consent). */
    private com.helix.counterparty.aaconsent.AaConsentGate aaConsentGate;

    @org.springframework.beans.factory.annotation.Autowired
    void setAaConsentGate(com.helix.counterparty.aaconsent.AaConsentGate aaConsentGate) {
        this.aaConsentGate = aaConsentGate;
    }

    /** U4 lane e: the DMS subject a person's bureau answer is kept under (IndividualReportEvidenceGuard guards it). */
    public static final String PERSON_EVIDENCE_SUBJECT = "ExternalDataPerson";

    // ============================================================================================ entry points

    /** Fetch and LAND a counterparty-owned domain (MCA, CIBIL, CRILC, LITIGATION, RATING, NEWS). */
    public Map<String, Object> fetch(Long counterpartyId, String domainRaw, FetchRequest req, String actor) {
        return fetch(counterpartyId, domainRaw, req, actor, false);
    }

    private Map<String, Object> fetch(Long counterpartyId, String domainRaw, FetchRequest req, String actor,
                                      boolean personDoor) {
        String who = requirePerson(actor, "fetching external data");
        directory.require(who, ProtectedAction.EXTERNAL_DATA_FETCH);
        Spec domain = domain(domainRaw);
        personScreeningFence(domain, personDoor);
        // Week U3 (lane d, round 2): an Account Aggregator domain is fetched only through retrieve, under its consent
        // gate; it never reaches run(..., null) from here, whatever its record says
        if (ExternalData.Domain.AA.name().equals(domain.code()) || domain.source() == com.helix.common.ingest.SourceSystem.ACCOUNT_AGGREGATOR) {
            throw ApiException.badRequest("AA_CONSENT_REQUIRED: Account Aggregator data is fetched only under a registered "
                    + "consent, through POST /origination/api/external-data/counterparties/{ref}/AA/fetch; nothing was sent");
        }
        if (domain.owner() != ExternalData.Owner.COUNTERPARTY) {
            throw ApiException.badRequest("EXTERNAL_DATA_OWNED_ELSEWHERE: " + domain.label() + " lands in origination-service"
                    + " beside the spread — fetch it with POST /origination/api/external-data/counterparties/{ref}/"
                    + domain.code() + "/fetch");
        }
        Counterparty cp = counterparties.findById(counterpartyId)
                .orElseThrow(() -> ApiException.notFound("No counterparty " + counterpartyId));
        inScope(domain, cp);
        FetchRequest r = req == null ? new FetchRequest(null, null, null, null, null, null) : req;
        // Theme U (F4): the identifiers are validated BEFORE anything else is decided — an undeclared or mis-shaped one
        // is refused before a stored record could be served. A request that carries a REQUEST-sourced identifier (a
        // value the person typed, e.g. a CPR) is always a fresh, governed call: a stored record landed on some other
        // value is never served in its place.
        Map<String, Object> subject = subject(cp, r.consentHandle(), r.gstin(), domain, r.identifiers());
        SubjectTrace entered = requestSubject(domain, subject);
        if (entered == null && domain.servedFromRecord() && !Boolean.TRUE.equals(r.force()) && r.providerCode() == null) {
            Map<String, Object> served = servedFromRecord(cp, domain);
            if (served != null) return served;
        }
        return run(cp, domain, r.providerCode(), r.applicationRef(), subject, entered, who, "counterparty-service", true,
                null);
    }

    /** Retrieve (without landing) a domain origination-service keeps (GSTN, AA); origination lands it. */
    public Map<String, Object> retrieve(RetrieveRequest req, String actor, String callerService) {
        String who = requirePerson(actor, "fetching external data");
        directory.require(who, ProtectedAction.EXTERNAL_DATA_FETCH);
        if (req == null || req.counterpartyRef() == null || req.counterpartyRef().isBlank()) {
            throw ApiException.badRequest("counterpartyRef is required");
        }
        Spec domain = domain(req.domain());
        if (domain.personFacts()) throw personBureauDoor(domain); // U4 lane e: never through the generic retrieve
        if (domain.owner() != ExternalData.Owner.ORIGINATION) {
            throw ApiException.badRequest("EXTERNAL_DATA_OWNED_ELSEWHERE: " + domain.label() + " lands in counterparty-service;"
                    + " fetch it with POST /counterparty/api/external-data/counterparties/{id}/" + domain.code() + "/fetch");
        }
        Counterparty cp = counterparties.findByReference(req.counterpartyRef().trim())
                .orElseThrow(() -> ApiException.notFound("No counterparty " + req.counterpartyRef()));
        inScope(domain, cp);
        // Week U3 (lane d): AA only inside a registered live consent of THIS counterparty (every refusal before any byte
        // leaves); the request then carries the consent's registered handle and goes to the consent's own AA only.
        com.helix.counterparty.aaconsent.AaConsentGate.Ticket aa =
                com.helix.counterparty.aaconsent.AaConsentGate.isAa(domain.builtIn())
                ? aaConsentGate.admit(cp, req.consentRef(), req.consentHandle(), req.providerCode(), req.fiTypes(),
                        req.dataFrom(), req.dataTo(), who) : null;
        Map<String, Object> subject = aa != null ? aa.subject(cp)
                : subject(cp, req.consentHandle(), req.gstin(), domain, null);
        return run(cp, domain, aa != null ? aa.providerCode() : req.providerCode(), req.applicationRef(), subject,
                requestSubject(domain, subject), who,
                callerService == null || callerService.isBlank() ? "origination-service" : callerService, false, aa);
    }

    /**
     * Theme U — a REAL-TIME screening request: the request goes out through the hub's rules (approved provider,
     * approved host, quota, evidence stored and scanned before it is read) to a governed SCREENING domain, never served
     * from a stored record; the answer's hits land through the EXISTING screening connector as OPEN hits a named person
     * disposes. Idempotent (an answer repeating the CURRENT screening record is a DUPLICATE: no second set of hits; one
     * repeating an EARLIER, superseded result is a new result and lands). A refusal, an outage or an
     * unusable answer is a STATED failure — {@code screening.state NOT_PERFORMED}, audited — never a clean result.
     */
    public Map<String, Object> realtimeScreening(Long counterpartyId, String domainRaw, String providerCode,
                                                 String applicationRef, Map<String, String> identifiers, String actor) {
        return realtimeScreening(counterpartyId, domainRaw, providerCode, applicationRef, identifiers, actor, false);
    }

    /**
     * Theme P: the individuals screening door's own entry (IndividualScreeningService ONLY — no controller maps it). The
     * same real-time screening, for a {@code personScreening} domain; every hub rule applies unchanged. Any other domain
     * is refused here, so a person is never screened through a domain the generic doors could also reach.
     */
    public Map<String, Object> realtimeScreeningOfPerson(Long counterpartyId, String domainRaw, String providerCode,
                                                         Map<String, String> identifiers, String actor) {
        return realtimeScreening(counterpartyId, domainRaw, providerCode, null, identifiers, actor, true);
    }

    /**
     * U4 lane e: the individuals bureau door's own entry (IndividualBureauService ONLY — no controller maps it). A
     * {@code personFacts} domain (a consumer bureau) asked for a registered person on the identifiers entered with the
     * request, and ONLY those: the request carries none of the counterparty's own identifiers. Every hub rule applies
     * unchanged (approved provider, DATA-channel host, quota, evidence stored and scanned before it is read); the answer
     * lands as a record stamped INDIVIDUAL whose facts no hub view shows. Any other domain is refused here.
     */
    public Map<String, Object> fetchOfPerson(Long counterpartyId, String domainRaw, String providerCode,
                                             Map<String, String> identifiers, String actor) {
        String who = requirePerson(actor, "fetching a person's bureau report");
        directory.require(who, ProtectedAction.EXTERNAL_DATA_FETCH);
        Spec domain = domain(domainRaw);
        if (!domain.personFacts()) {
            throw ApiException.conflict("EXTERNAL_DATA_NOT_PERSON_BUREAU: " + domain.label() + " is not a person bureau "
                    + "domain (personFacts), so the hub's generic doors can reach it too; a person's bureau report is asked "
                    + "only through a domain they cannot. Nothing was sent");
        }
        if (domain.owner() != ExternalData.Owner.COUNTERPARTY) {
            throw ApiException.badRequest("EXTERNAL_DATA_OWNED_ELSEWHERE: " + domain.label() + " lands in origination-service");
        }
        Counterparty cp = counterparties.findById(counterpartyId)
                .orElseThrow(() -> ApiException.notFound("No counterparty " + counterpartyId));
        inScope(domain, cp);
        Map<String, Object> full = subject(cp, null, null, domain, identifiers);
        // the person's identifiers only: never the counterparty's name, registration or tax numbers
        Map<String, Object> subject = new LinkedHashMap<>();
        for (String k : domain.identifiers()) if (full.get(k) != null) subject.put(k, full.get(k));
        return run(cp, domain, providerCode, null, subject, requestSubject(domain, subject), who, "counterparty-service",
                true, null);
    }

    private Map<String, Object> realtimeScreening(Long counterpartyId, String domainRaw, String providerCode,
                                                  String applicationRef, Map<String, String> identifiers, String actor,
                                                  boolean personDoor) {
        String who = requirePerson(actor, "requesting real-time screening");
        directory.require(who, ProtectedAction.EXTERNAL_DATA_FETCH);
        Spec d = domain(domainRaw == null || domainRaw.isBlank() ? "SCREENING_RT" : domainRaw);
        if (!d.isScreening()) {
            throw ApiException.badRequest("EXTERNAL_DATA_NOT_SCREENING: " + d.label() + " does not land through the screening"
                    + " connector; real-time screening asks a domain whose landingConnector is SCREENING");
        }
        personScreeningFence(d, personDoor);
        if (personDoor && !d.personScreening()) {
            throw ApiException.conflict("EXTERNAL_DATA_NOT_PERSON_SCREENING: " + d.label() + " is not a person-screening "
                    + "domain (personScreening), so the hub's generic doors can reach it too; a person is screened only "
                    + "through a domain they cannot. Nothing was sent");
        }
        Counterparty cp = counterparties.findById(counterpartyId)
                .orElseThrow(() -> ApiException.notFound("No counterparty " + counterpartyId));
        Map<String, Object> out;
        try {
            out = fetch(counterpartyId, d.code(), new FetchRequest(providerCode, true, applicationRef, null, null, identifiers),
                    who, personDoor);
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.CONFLICT || e.getStatus() == HttpStatus.BAD_GATEWAY) {
                screeningNotPerformed(cp, d, who, e.getMessage());
            }
            throw e;
        }
        Map<String, Object> sc = new LinkedHashMap<>();
        if ("STATED".equals(out.get("state"))) {
            Object rec = out.get("record");
            Object summary = rec instanceof Map<?, ?> rm ? rm.get("summary") : null;
            sc.put("state", "SCREENED");
            sc.put("result", summary instanceof Map<?, ?> sm ? sm.get("result") : null);
            sc.put("matches", summary instanceof Map<?, ?> sm ? sm.get("matches") : null);
            sc.put("duplicate", "DUPLICATE".equals(out.get("outcome")));
            sc.put("note", "hits land OPEN through the screening connector; a named person disposes of each");
        } else {
            String reason = String.valueOf(out.get("reason"));
            screeningNotPerformed(cp, d, who, reason);
            sc.put("state", "NOT_PERFORMED");
            sc.put("clear", false);
            sc.put("reason", reason);
            sc.put("note", "no screening result was obtained: this is not a clean result");
        }
        out.put("screening", sc);
        return out;
    }

    /**
     * Theme P (review d-privacy-2): a person-screening domain sends a name typed for a registered person, so the generic
     * counterparty doors (fetch, real-time screening) never ask it — only the individuals screening door, which checks the
     * person, their active role on the counterparty, the lock and the attribution. Refused 409 before anything is sent or
     * written; every other domain passes unchanged.
     */
    private static void personScreeningFence(Spec d, boolean personDoor) {
        if (d.personScreening() && !personDoor) {
            throw ApiException.conflict("EXTERNAL_DATA_PERSON_SCREENING_DOOR: " + d.label() + " screens a registered person; "
                    + "ask it through POST /counterparty/api/individuals/{ref}/screening (a person linked to the "
                    + "counterparty), never the counterparty's external-data doors. Nothing was sent");
        }
        // U4 lane e: a consumer bureau (personFacts) is asked only through the individuals bureau door, which calls
        // fetchOfPerson and never this fence — so the test reads the domain alone, never personDoor
        if (d.personFacts()) {
            throw personBureauDoor(d);
        }
    }

    private static ApiException personBureauDoor(Spec d) {
        return ApiException.conflict("EXTERNAL_DATA_PERSON_BUREAU_DOOR: " + d.label() + " reports on a registered person; "
                + "ask it through POST /counterparty/api/individuals/{ref}/bureau (a person linked to the counterparty, "
                + "with their consent), never the counterparty's external-data doors. Nothing was sent");
    }

    private void screeningNotPerformed(Counterparty cp, Spec d, String who, String reason) {
        tx.executeWithoutResult(s -> audit.engine("SCREENING_REALTIME_NOT_PERFORMED", "Counterparty", cp.getReference(),
                "Real-time screening (" + d.label() + ") was NOT performed — not a clean result: " + cut(reason, 600),
                ExternalData.Fields.compact("domain", d.code(), "requestedBy", who, "reason", cut(reason, 600))));
    }

    /**
     * The CURRENT landed record of a domain for a counterparty, as a fact of record for a deterministic consumer (Theme U:
     * risk-service's BUREAU scorecard inputs). Read-only. The domain is read strictly (502 on an outage, 400 not
     * governed); a counterparty that is not held is a 404; no record is {@code NOT_STATED}, never an empty value.
     */
    public Map<String, Object> factsOfRecord(String counterpartyRef, String domainRaw) {
        if (counterpartyRef == null || counterpartyRef.isBlank()) throw ApiException.badRequest("counterpartyRef is required");
        Spec d = domain(domainRaw);
        if (d.personFacts()) throw personBureauDoor(d); // U4 lane e: a person's report is never a fact of the counterparty
        if (d.owner() != ExternalData.Owner.COUNTERPARTY) {
            throw ApiException.badRequest("EXTERNAL_DATA_OWNED_ELSEWHERE: " + d.label() + " is kept by origination-service");
        }
        Counterparty cp = counterparties.findByReference(counterpartyRef.trim())
                .orElseThrow(() -> ApiException.notFound("No counterparty " + counterpartyRef));
        ExternalDataRecord cur = records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(cp.getReference(),
                d.code(), CURRENT).stream().findFirst().orElse(null);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyRef", cp.getReference());
        out.put("domain", d.code());
        out.put("domainLabel", d.label());
        out.put("sourceSystem", d.source().name());
        out.put("domainVersion", d.version());
        if (cur == null) {
            out.put("state", "NOT_STATED");
            out.put("reason", "no " + d.label() + " has landed for " + cp.getReference());
            return out;
        }
        out.put("state", "STATED");
        Map<String, Object> view = recordView(cur, d.effectiveRefreshDays(currentRefreshDays(cur)), null, d.label());
        if (cur.getSubjectIdentifierType() != null) {
            // F4: a record landed on a request-entered identifier says so, by the governed label, so a consumer (the
            // BUREAU scorecard inputs) can refuse it as a fact of the counterparty — the value stays masked.
            List<String> labels = new ArrayList<>();
            for (String k : cur.getSubjectIdentifierType().split(",")) {
                ExternalDataDomains.IdentifierType t = d.identifierType(k.trim());
                labels.add(t == null ? k.trim() : t.label());
            }
            view.put("subjectIdentifierLabel", String.join(", ", labels));
        }
        out.put("record", view);
        return out;
    }

    // ============================================================================================ the chain

    private Map<String, Object> run(Counterparty cp, Spec domain, String providerCode, String applicationRef,
                                    Map<String, Object> subject, SubjectTrace entered, String who, String caller,
                                    boolean land, com.helix.counterparty.aaconsent.AaConsentGate.Ticket aa) {
        List<String> missing = new ArrayList<>();
        boolean hasOne = false;
        for (String id : domain.identifiers()) {
            if (subject.get(id) != null) hasOne = true;
            else missing.add(id);
        }
        if (!hasOne) {
            throw ApiException.conflict("EXTERNAL_DATA_SUBJECT_INCOMPLETE: " + domain.label() + " needs one of "
                    + HumanText.list(domain.identifiers()) + " for " + cp.getReference()
                    + ("AA".equals(domain.connector()) ? " (the customer's Account Aggregator consent handle)"
                    : domain.identifierTypes().stream().anyMatch(t -> "REQUEST".equals(t.source()))
                    ? " (on the counterparty master, or entered with the request)" : " on the counterparty master")
                    + "; nothing was sent");
        }
        List<ExternalDataRegistry.Provider> all = registry.providers();
        Map<String, ExternalDataRegistry.Provider> byCode = all.stream()
                .collect(Collectors.toMap(ExternalDataRegistry.Provider::code, Function.identity(), (a, b) -> a, LinkedHashMap::new));
        List<String> order;
        boolean explicit = providerCode != null && !providerCode.isBlank();
        if (explicit) {
            order = List.of(providerCode.trim());
        } else {
            order = registry.routing().get(domain.code());
            if (order == null || order.isEmpty()) {
                throw ApiException.conflict("EXTERNAL_DATA_ROUTING_NOT_GOVERNED: no " + ExternalData.ROUTING_MASTER
                        + " record states the order " + domain.label() + " providers are tried in; nothing was sent");
            }
        }

        String chain = UUID.randomUUID().toString();
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        List<Map<String, Object>> attempts = new ArrayList<>();
        int n = 0;
        boolean anyReached = false;
        String lastRefusalCode = null;
        for (String code : order) {
            n++;
            ExternalDataRegistry.Provider p = byCode.get(code);
            Attempt a = new Attempt(chain, n, cp, domain, applicationRef, who, caller, p, code, entered);
            a.aa = aa;
            // ---- refusals before any byte leaves
            if (p == null) {
                refuse(a, "NOT_LISTED", "provider " + code + " is not an active " + ExternalData.PROVIDER_MASTER + " record");
                lastRefusalCode = "EXTERNAL_DATA_PROVIDER_NOT_LISTED";
                attempts.add(a.view());
                continue;
            }
            if (!domain.code().equals(p.domain())) {
                refuse(a, "NOT_LISTED", "provider " + code + " serves " + p.domainLabel() + ", not " + domain.label());
                lastRefusalCode = "EXTERNAL_DATA_PROVIDER_NOT_LISTED";
                attempts.add(a.view());
                continue;
            }
            if (!p.approved()) {
                refuse(a, "NOT_APPROVED", "provider " + code + " is not approved in the governed registry");
                lastRefusalCode = "EXTERNAL_DATA_PROVIDER_NOT_APPROVED";
                attempts.add(a.view());
                continue;
            }
            if (!p.connected()) {
                refuse(a, "NOT_APPROVED", "provider " + code + " states no endpoint (not connected)");
                lastRefusalCode = "EXTERNAL_DATA_PROVIDER_NOT_APPROVED";
                attempts.add(a.view());
                continue;
            }
            if (p.licenceExpired(today)) {
                refuse(a, "LICENCE_EXPIRED", "provider " + code + "'s licence " + p.licenceReference() + " expired on "
                        + p.licenceValidUntil());
                lastRefusalCode = "EXTERNAL_DATA_LICENCE_EXPIRED";
                attempts.add(a.view());
                continue;
            }
            // ---- U3 lane e: a provider that names a wire mapping — re-checked on every read, so a release that drops
            // a mapping refuses here — and the mapping's own identifiers (keys named, never values); nothing is sent
            if (p.wireMapping() != null) {
                String wireProblem = com.helix.common.ingest.wire.ExternalDataWires.problem(p.wireMapping(), domain);
                if (wireProblem != null) {
                    refuse(a, "NOT_APPROVED", "provider " + code + "'s " + wireProblem + "; nothing was sent");
                    lastRefusalCode = "EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN";
                    attempts.add(a.view());
                    continue;
                }
                List<String> needs = com.helix.common.ingest.wire.ExternalDataWires.find(p.wireMapping()).requiresOneOf();
                if (needs.stream().noneMatch(k -> subject.get(k) != null)) {
                    refuse(a, "SUBJECT_INCOMPLETE", "provider " + code + "'s wire mapping needs one of " + HumanText.list(needs)
                            + ", and " + cp.getReference() + " states none");
                    lastRefusalCode = "EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE";
                    attempts.add(a.view());
                    continue;
                }
            }
            String endpoint = p.endpoint(domain);
            String urlHost = hostOf(endpoint);
            if (urlHost == null || p.host() == null || !urlHost.equals(p.host())) {
                refuse(a, "NOT_APPROVED", "provider " + code + "'s endpoint host '" + urlHost + "' differs from its approved host '"
                        + p.host() + "'");
                lastRefusalCode = "EXTERNAL_DATA_PROVIDER_NOT_APPROVED";
                attempts.add(a.view());
                continue;
            }
            LlmEgressPolicy.Decision d = egress.check(LlmEgressPolicy.Channel.DATA, endpoint);
            if (!d.allowed()) {
                a.row.setProviderHost(d.host());
                refuse(a, "EGRESS_REFUSED", d.reason());
                tx.executeWithoutResult(s -> audit.engine("DATA_EGRESS_REFUSED", "AiSafety", String.valueOf(d.host()),
                        "External data call to '" + d.host() + "' refused: not on the governed DATA egress allow-list",
                        ExternalData.Fields.compact("channel", "DATA", "host", d.host(), "providerCode", code,
                                "domain", domain.code(), "counterpartyRef", cp.getReference(), "requestedBy", who,
                                "reason", d.reason())));
                lastRefusalCode = "EXTERNAL_DATA_EGRESS_REFUSED";
                attempts.add(a.view());
                continue;
            }
            // ---- quota: past it, the chain stops (the remedy is a named person's override). The call is RESERVED
            // before any byte leaves: in ONE short transaction the quota lock first (G1; a no-op on SQLite, where the
            // single writer serialises it), then the count of metered + in-flight calls, then either the refusal row
            // or this call's IN_FLIGHT row. N concurrent calls at the limit therefore cannot overshoot it. The provider
            // is called outside any transaction and the same row is then updated with the outcome; an outcome that is
            // not metered (unavailable, rejected, invalid) stops counting, exactly as before.
            String period = ExternalData.periodKey(p.quotaPeriod(), Instant.now());
            String requestId = UUID.randomUUID().toString();
            byte[] body = com.helix.counterparty.aaconsent.AaConsentGate.withFiRequest(json, requestBody(requestId, domain, p, subject), aa);
            String quotaRefusal = tx.execute(s -> reserve(a, p, code, period, body));
            if (quotaRefusal != null) {
                attempts.add(a.view());
                throw ApiException.conflict(com.helix.counterparty.aaconsent.AaConsentGate.refusalCode(a.row) + ": "
                        + quotaRefusal + "; nothing was sent");
            }
            Map<String, Object> finished;
            try {
                finished = callReserved(a, p, cp, domain, code, endpoint, requestId, body, land, n, chain, attempts, subject);
            } catch (RuntimeException | Error e) {
                releaseIfUnfinished(a);
                throw e;
            }
            anyReached = true;
            if (finished == CONTINUE_CHAIN) continue;
            return finished;
        }
        // ---- nothing answered
        if (!anyReached) {
            String code = lastRefusalCode == null ? "EXTERNAL_DATA_PROVIDER_NOT_APPROVED" : lastRefusalCode;
            throw ApiException.conflict(code + ": no provider of " + domain.label() + " may be called — "
                    + attempts.stream().map(x -> x.get("providerCode") + " " + x.get("outcome") + " (" + x.get("message") + ")")
                    .collect(Collectors.joining("; ")) + "; nothing was sent");
        }
        String reason = "every provider in the governed order was unavailable: "
                + attempts.stream().map(x -> x.get("providerCode") + " " + x.get("outcome")).collect(Collectors.joining(", "));
        tx.executeWithoutResult(s -> audit.engine("EXTERNAL_DATA_SOURCE_UNAVAILABLE", "Counterparty", cp.getReference(),
                domain.label() + " NOT STATED: " + reason, ExternalData.Fields.compact("domain", domain.code(),
                        "chainUid", chain, "requestedBy", who, "attempts", attempts.size())));
        return notStated(chain, cp, domain, "SOURCE_UNAVAILABLE", reason, attempts);
    }

    /** Sentinel from {@link #callReserved}: the attempt ended un-metered and the chain tries the next provider. */
    private static final Map<String, Object> CONTINUE_CHAIN = java.util.Collections.unmodifiableMap(new LinkedHashMap<>());

    /**
     * The reservation (runs inside ONE transaction): the quota lock as its first statement, the count of metered +
     * in-flight calls, then the QUOTA_EXHAUSTED refusal row + its audit (returns the message) or this call's IN_FLIGHT
     * row (returns null).
     */
    private String reserve(Attempt a, ExternalDataRegistry.Provider p, String code, String period, byte[] body) {
        if (a.aa != null) {
            // Week U3 (lane d): the consent's key and the quota's, in ONE ordered lockAll; then the consent re-read (a
            // revoke committed first wins) and its frequency counted on this call log, before the quota as today
            keyedLock.lockAll(List.of(new com.helix.common.db.KeyedLock.Key(com.helix.counterparty.aaconsent.AaConsentGate.LOCK,
                            "ref/" + a.aa.consentRef()),
                    new com.helix.common.db.KeyedLock.Key(com.helix.counterparty.aaconsent.AaConsentGate.QUOTA_NS, code + "|" + period)));
            a.row.setAaConsentRef(a.aa.consentRef());
            String[] aaRefusal = aaConsentGate.reserveRefusal(a.aa);
            if (aaRefusal != null) {
                refuse(a, aaRefusal[0], aaRefusal[1]);
                return aaRefusal[1];
            }
        } else {
        keyedLock.lock("external-data-quota", code + "|" + period);
        }
        long used = calls.reservedOrMeteredCalls(code, period);
        int extra = overrides.findByProviderCodeAndPeriodKey(code, period).stream()
                .mapToInt(ExternalDataQuotaOverride::getExtraCalls).sum();
        int base = p.quotaCalls() == null ? 0 : p.quotaCalls();
        int limit = base + extra;
        a.row.setPeriodKey(period);
        a.row.setQuotaLimit(limit);
        a.row.setQuotaUsedBefore((int) used);
        if (used >= limit) {
            String msg = "provider " + code + " has used " + used + " of its " + limit + " call(s) for " + period
                    + (extra > 0 ? " (" + base + " governed + " + extra + " granted)" : "")
                    + "; a person holding external-data-quota-override may grant more, with a reason";
            refuse(a, "QUOTA_EXHAUSTED", msg);
            return msg;
        }
        a.row.setOverBaseQuota(used >= base);
        a.row.setRequestSha256(sha256(body));
        a.row.setProviderHost(p.host());
        a.row.setOutcome("IN_FLIGHT");
        a.row.setId(calls.save(a.row).getId());
        return null;
    }

    /**
     * An attempt that failed unexpectedly (an exception before its outcome was recorded) gives its reservation back, so
     * the call log and the quota stand as they did before reservations existed: such an attempt left no row then.
     */
    private void releaseIfUnfinished(Attempt a) {
        Long id = a.row.getId();
        if (id == null) return;
        try {
            tx.executeWithoutResult(s -> calls.findById(id).ifPresent(r -> {
                if (!"IN_FLIGHT".equals(r.getOutcome())) return;
                if (r.getAaConsentRef() != null) {
                    // Week U3 (lane d): a request made under an AA consent may have left the bank, so it still counts
                    // against the consent's frequency: kept ABANDONED (not metered), never deleted
                    r.setOutcome("ABANDONED");
                    r.setMessage("the attempt ended unexpectedly after its request was reserved; kept, as it may have "
                            + "reached the Account Aggregator");
                    calls.save(r);
                } else {
                    calls.delete(r);
                }
            }));
        } catch (RuntimeException e) {
            log.warn("external data call {} could not release its IN_FLIGHT reservation: {}", a.row.getCallUid(),
                    e.toString());
        }
    }

    /**
     * The provider call of a reserved attempt, OUTSIDE any transaction; the reserved row is then updated with the
     * outcome. Returns {@link #CONTINUE_CHAIN} when the next provider in the governed order should be tried.
     */
    private Map<String, Object> callReserved(Attempt a, ExternalDataRegistry.Provider p, Counterparty cp, Spec domain,
                                             String code, String endpoint, String requestId, byte[] body, boolean land,
                                             int n, String chain, List<Map<String, Object>> attempts,
                                             Map<String, Object> subject) {
        long t0 = System.nanoTime();
        ExternalDataHttp.Answer ans;
        try {
            ans = http.post(endpoint, body, p.timeoutMs(), requestId);
        } catch (Exception e) {
            if (e instanceof InterruptedException) Thread.currentThread().interrupt();
            a.row.setDurationMs((System.nanoTime() - t0) / 1_000_000);
            unavailable(a, "provider " + code + " did not answer: " + UpstreamErrors.reason(e));
            attempts.add(a.view());
            return CONTINUE_CHAIN;
        }
        a.row.setDurationMs((System.nanoTime() - t0) / 1_000_000);
        a.row.setHttpStatus(ans.status());
        a.row.setResponseBytes(ans.body().length);
        a.row.setResponseSha256(sha256(ans.body()));
        if (ans.status() >= 500) {
            unavailable(a, "provider " + code + " answered " + ans.status() + reasonOf(ans, subject));
            attempts.add(a.view());
            return CONTINUE_CHAIN;
        }
        if (ans.status() != 200) {
            a.row.setOutcome("REJECTED");
            a.row.setMessage(cut("provider " + code + " refused the request: " + ans.status() + reasonOf(ans, subject), 1000));
            save(a);
            attempts.add(a.view());
            return notStated(chain, cp, domain, "REJECTED_BY_PROVIDER", a.row.getMessage(), attempts);
        }
        // ---- a 200: metered whatever it carries, and its exact bytes kept as evidence (E1 scans them) BEFORE
        // anything reads them — a quarantined answer is never parsed, mapped or landed
        a.row.setMetered(true);
        a.row.setUnitCost(p.unitCost());
        a.row.setCurrency(p.currency());
        String quarantined = tx.execute(s -> storeEvidence(a, p, cp, domain, ans.body()));
        if (quarantined != null) {
            attempts.add(a.view());
            return notStated(chain, cp, domain, "EVIDENCE_QUARANTINED", a.row.getMessage(), attempts);
        }
        Map<String, Object> raw;
        Landing landing;
        GovernedConnectors.LandingConnector connector = land ? GovernedConnectors.forSpec(domain) : null;
        try {
            raw = json.readValue(ans.body(), MAP);
            if (p.wireMapping() != null) raw = com.helix.common.ingest.wire.ExternalDataWires.translate(com.helix.common.ingest.wire.ExternalDataWires.find(p.wireMapping()), raw, new com.helix.common.ingest.wire.WireAnswerContext(requestId, code, domain.code()));
            if (connector != null) {
                landing = connector.map(raw, Ingestion.Provenance.of(domain.source(), code,
                        String.valueOf(raw.get("providerReference")), p.contractVersion()));
            } else {
                // origination-service lands it; the same shared connector runs here first, so an answer it could
                // not use falls back to the next provider instead of being handed over
                landing = null;
                Landing handed = com.helix.common.ingest.FinancialDataConnectors.forDomain(domain.builtIn()).map(raw, Ingestion.Provenance.of(
                        domain.source(), code, String.valueOf(raw.get("providerReference")), p.contractVersion()));
                // Week U3 (lane d): an AA answer is handed over only if it is within the consent it was asked under
                String outside = com.helix.counterparty.aaconsent.AaConsentGate.outside(a.aa, handed, raw);
                if (outside != null) {
                    a.row.setOutcome("OUTSIDE_CONSENT");
                    a.row.setMessage(cut("the Account Aggregator's answer is outside consent " + a.aa.consentRef() + ": "
                            + outside + "; it was not handed over", 1000));
                    tx.executeWithoutResult(s -> {
                        calls.save(a.row);
                        aaConsentGate.auditOutside(a.aa, outside);
                    });
                    attempts.add(a.view());
                    return notStated(chain, cp, domain, "AA_ANSWER_OUTSIDE_CONSENT", a.row.getMessage(), attempts);
                }
            }
        } catch (ExternalData.InvalidResponse e) {
            invalid(a, "provider " + code + " answered a response the " + domain.code() + " connector cannot use: "
                    + e.getMessage());
            attempts.add(a.view());
            return CONTINUE_CHAIN;
        } catch (Exception e) {
            invalid(a, "provider " + code + " answered a body that is not readable JSON");
            attempts.add(a.view());
            return CONTINUE_CHAIN;
        }
        final Map<String, Object> rawFinal = raw;
        final Landing landingFinal = landing;
        final int attemptNo = n;
        Map<String, Object> out = tx.execute(s -> landOrHandOver(a, p, cp, domain, rawFinal, landingFinal, land,
                attemptNo > 1));
        attempts.add(a.view());
        out.put("attempts", attempts);
        out.put("chainUid", chain);
        return out;
    }

    /**
     * Keep the provider's exact answer as evidence in the DMS (E1 scans and checks it in the same transaction). Returns
     * why it is quarantined (the attempt is then recorded EVIDENCE_QUARANTINED and nothing of it is read), else null.
     */
    private String storeEvidence(Attempt a, ExternalDataRegistry.Provider p, Counterparty cp, Spec domain, byte[] bytes) {
        // U4 lane e: a person's bureau report is kept under its own DMS subject, read only as an identity document is
        StoredDocument ev = dms.store(domain.personFacts() ? PERSON_EVIDENCE_SUBJECT : "ExternalData",
                cp.getReference(),
                "external-data-" + domain.code().toLowerCase(Locale.ROOT) + "-" + p.code().toLowerCase(Locale.ROOT) + "-"
                        + a.row.getCallUid().substring(0, 8) + ".json", "application/json", bytes, a.row.getRequestedBy());
        a.row.setEvidenceStoredDocId(ev.getId());
        String quarantined = dms.notServedBecause(ev.getId());
        if (quarantined == null) return null;
        a.row.setOutcome("EVIDENCE_QUARANTINED");
        a.row.setMessage(cut("the provider's answer was stored as evidence and quarantined by the document integrity "
                + "check (" + quarantined + "); nothing of it was read or lands", 1000));
        save(a);
        audit.engine("EXTERNAL_DATA_EVIDENCE_QUARANTINED", "Counterparty", cp.getReference(), a.row.getMessage(),
                ExternalData.Fields.compact("domain", domain.code(), "providerCode", p.code(),
                        "evidenceStoredDocumentId", ev.getId(), "callUid", a.row.getCallUid()));
        return quarantined;
    }

    /** Land (counterparty domains) or hand the answer over (origination domains); the evidence is already stored. */
    private Map<String, Object> landOrHandOver(Attempt a, ExternalDataRegistry.Provider p, Counterparty cp, Spec domain,
                                               Map<String, Object> raw, Landing landing, boolean land, boolean fallback) {
        String providerRef = raw.get("providerReference") == null ? null : String.valueOf(raw.get("providerReference"));
        // F3: the governed domain's cap (freshness.maxRefreshDays) applies to the record views this landing returns, as
        // it does to the served-from-record and facts-of-record reads. A domain with no cap (the eight D3) is unchanged.
        Integer refresh = domain.effectiveRefreshDays(p.refreshDays());
        if (land) {
            // G1: one CURRENT record per (counterparty, domain) — supersede-then-insert below — serialised on PostgreSQL
            // as the single SQLite connection serialised it (this runs inside one transaction). No-op on SQLite. Taken
            // BEFORE the key is decided: a screening key depends on the CURRENT record (below).
            keyedLock.lock("external-data-current", cp.getReference() + "|" + domain.code());
        }
        String key;
        ExternalDataRecord replayOfCurrent = null;
        if (land && (domain.isScreening() || takesRequestIdentifier(domain))) {
            // The CURRENT rule. A screening answer is a point-in-time result; a domain that takes an identifier ENTERED
            // WITH THE REQUEST (a CPR) can be answered under ONE provider reference whoever it was asked on. Either is a
            // replay ONLY when it repeats the CURRENT record of (counterparty, domain) — the same key family AND the
            // same request-entered subject (both none for a request on the counterparty master's identifiers). An
            // answer equal to an EARLIER, now superseded one (match, no match, then the same match again; CPR A, CPR B,
            // then the counterparty's own CR number) is a new result: it lands and, for screening, its hits open. The
            // base key K is the provider reference (hashed when longer than 64 characters — F1 — so the whole key always
            // fits) plus, for screening, the answer's result hash; the CURRENT record landed under K (or K@<id>) with
            // the same subject makes it a DUPLICATE; else, when the guard already holds K from an earlier landing, this
            // transition lands under K@<the id it supersedes>. The eight D3 domains take no request identifier: their
            // key below is unchanged.
            String base = domain.isScreening()
                    ? screeningKey(domain, p, providerRef, landing, a.row.getResponseSha256())
                    : ExternalData.idempotencyKey(domain.code(), p.code(), boundedReference(providerRef),
                            a.row.getResponseSha256());
            ExternalDataRecord current = records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(
                    cp.getReference(), domain.code(), CURRENT).stream().findFirst().orElse(null);
            String ck = current == null ? null : current.getIdempotencyKey();
            if (ck != null && (ck.equals(base) || ck.startsWith(base + "@"))
                    && Objects.equals(current.getProviderReference(), cut(landing.providerReference(), 120))
                    && Objects.equals(current.getSubjectIdentifierType(), a.row.getSubjectIdentifierType())
                    && Objects.equals(current.getSubjectMasked(), a.row.getSubjectMasked())) {
                replayOfCurrent = current;
                key = ck;
            } else if (guard.priorIngestion(domain.source(), base).isPresent()) {
                // unique per transition: a record id supersedes once. With no CURRENT record the guard's K came from
                // ANOTHER counterparty (the guard is not per counterparty), so "superseding nothing" is per counterparty
                // too — a bare @0 would make a third counterparty's answer a DUPLICATE quoting the second's record.
                key = base + "@" + (current == null ? "0-" + cp.getId() : String.valueOf(current.getId()));
            } else {
                key = base;
            }
        } else if (domain.isScreening()) {
            key = screeningKey(domain, p, providerRef, landing, a.row.getResponseSha256());
        } else {
            // every other domain — the eight D3 among them — and every hand-over to origination keeps the D3 key exactly
            // (a re-delivery under one reference restates nothing)
            key = ExternalData.idempotencyKey(domain.code(), p.code(), providerRef, a.row.getResponseSha256());
        }
        a.row.setIdempotencyKey(key);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("domain", domain.code());
        out.put("domainLabel", domain.label());
        out.put("counterpartyRef", cp.getReference());
        out.put("providerCode", p.code());
        out.put("providerName", p.name());
        out.put("licenceReference", p.licenceReference());
        out.put("fallbackUsed", fallback);
        out.put("state", "STATED");
        if (fallback) {
            audit.engine("EXTERNAL_DATA_FALLBACK_USED", "Counterparty", cp.getReference(),
                    domain.label() + " answered by " + p.code() + " after the governed order's earlier provider(s) failed",
                    ExternalData.Fields.compact("domain", domain.code(), "providerCode", p.code(), "chainUid", a.row.getChainUid(),
                            "attemptNo", a.row.getAttemptNo()));
        }
        if (!land) {
            a.row.setOutcome(ExternalData.NO_RECORD.equals(String.valueOf(raw.get("status"))) ? "NO_RECORD" : "OK");
            a.row.setLandedIn("ORIGINATION");
            a.row.setMessage("handed to " + a.row.getCallerService() + " to land");
            save(a);
            audit.human(a.row.getRequestedBy(), "EXTERNAL_DATA_FETCHED", "Counterparty", cp.getReference(),
                    domain.label() + " fetched from " + p.code() + " for " + a.row.getCallerService() + " to land",
                    ExternalData.Fields.compact("domain", domain.code(), "providerCode", p.code(),
                            "licenceReference", p.licenceReference(), "evidenceSha256", a.row.getResponseSha256(),
                            "callUid", a.row.getCallUid(), "landedIn", "ORIGINATION", "metered", true,
                            "subjectIdentifierType", a.row.getSubjectIdentifierType(),
                            "subjectMasked", a.row.getSubjectMasked(), "wireMapping", a.row.getWireMapping()));
            out.put("outcome", "RETRIEVED");
            out.put("payload", raw);
            out.put("idempotencyKey", key);
            out.put("provenance", provenance(a, p));
            out.put("refreshDays", p.refreshDays());
            out.put("contractVersion", p.contractVersion());
            if (a.aa != null) out.put("aaConsent", a.aa.handover());
            return out;
        }
        // (the external-data-current lock was taken above, before the key was decided)
        if (replayOfCurrent != null) {
            // a screening answer that repeats the CURRENT record: the CURRENT record, exactly as a replay below
            Optional<IngestionRecord> prior = guard.priorIngestion(domain.source(), key);
            a.row.setOutcome("DUPLICATE");
            a.row.setDuplicate(true);
            a.row.setLandedIn("COUNTERPARTY");
            a.row.setRecordId(replayOfCurrent.getId());
            a.row.setMessage("the provider answered the same record (" + key + "); it was not applied a second time");
            save(a);
            out.put("outcome", "DUPLICATE");
            out.put("ingestion", Ingestion.Result.duplicate(domain.source(), key,
                    prior.map(IngestionRecord::getCanonicalRef).orElse(cp.getReference())));
            out.put("record", recordView(replayOfCurrent, refresh, null, domain.label()));
            return out;
        }
        Optional<IngestionRecord> prior = guard.priorIngestion(domain.source(), key);
        if (prior.isPresent()) {
            ExternalDataRecord existing = records.findByIdempotencyKey(key).stream().findFirst().orElse(null);
            a.row.setOutcome("DUPLICATE");
            a.row.setDuplicate(true);
            a.row.setLandedIn("COUNTERPARTY");
            a.row.setRecordId(existing == null ? null : existing.getId());
            a.row.setMessage("the provider answered the same record (" + key + "); it was not applied a second time");
            save(a);
            out.put("outcome", "DUPLICATE");
            out.put("ingestion", Ingestion.Result.duplicate(domain.source(), key, prior.get().getCanonicalRef()));
            out.put("record", existing == null ? null : recordView(existing, refresh, null, domain.label()));
            return out;
        }
        for (ExternalDataRecord cur : records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(cp.getReference(),
                domain.code(), CURRENT)) {
            cur.setRecordState(SUPERSEDED);
            records.save(cur);
        }
        ExternalDataRecord rec = new ExternalDataRecord();
        rec.setCounterpartyId(cp.getId());
        rec.setCounterpartyRef(cp.getReference());
        rec.setDomain(domain.code());
        rec.setProviderCode(p.code());
        rec.setProviderName(p.name());
        rec.setLicenceReference(p.licenceReference());
        rec.setResultStatus(landing.status());
        rec.setRecordState(CURRENT);
        rec.setProviderReference(cut(landing.providerReference(), 120));
        rec.setAsOf(landing.asOf());
        rec.setFetchedAt(Instant.now());
        rec.setFetchedBy(a.row.getRequestedBy());
        // F4: the subject this record was asked on when it was entered with the request — masked, never the clear value
        rec.setSubjectIdentifierType(a.row.getSubjectIdentifierType());
        rec.setSubjectMasked(a.row.getSubjectMasked());
        rec.setSubjectKind(domain.personFacts() ? "INDIVIDUAL" : null); // U4 lane e: a person's report, never the counterparty's
        rec.setWireMapping(a.row.getWireMapping());
        rec.setEvidenceSha256(a.row.getResponseSha256());
        rec.setEvidenceStoredDocId(a.row.getEvidenceStoredDocId());
        rec.setCallUid(a.row.getCallUid());
        rec.setIdempotencyKey(key);
        rec.setRefreshDays(p.refreshDays());
        rec.setData(new LinkedHashMap<>(landing.data()));
        rec.setSummary(new LinkedHashMap<>(landing.summary()));
        List<String> warnings = new ArrayList<>(landing.warnings());
        warnings.addAll(masterDifferences(domain, landing, cp));
        rec.setWarnings(warnings);
        ExternalDataRecord saved = records.save(rec);
        for (ExternalDataRecord prev : records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(cp.getReference(),
                domain.code(), SUPERSEDED)) {
            if (prev.getSupersededById() == null) {
                prev.setSupersededById(saved.getId());
                records.save(prev);
            }
        }
        Ingestion.Result screened = null;
        if (domain.isScreening()) {
            // Theme U: the hits land through the EXISTING screening connector (OPEN hits a named person disposes); it
            // records the ingestion guard row for this same (SANCTIONS_SCREENING, key), so a replay is a DUPLICATE here.
            screened = screening.ingest(cp.getId(), new Ingestion.Envelope<>(com.helix.common.ingest.SourceSystem.SANCTIONS_SCREENING,
                    p.code(), key, p.contractVersion(), rawScreening(landing)), a.row.getRequestedBy(), saved.getId());
        } else {
            guard.record(domain.source(), key, "ExternalDataRecord/" + saved.getId(),
                    cut(domain.label() + " for " + cp.getReference() + " from " + p.code(), 500));
        }
        a.row.setOutcome(ExternalData.NO_RECORD.equals(landing.status()) ? "NO_RECORD" : "OK");
        a.row.setLandedIn("COUNTERPARTY");
        a.row.setRecordId(saved.getId());
        a.row.setMessage(warnings.isEmpty() ? "landed" : "landed with " + warnings.size() + " warning(s)");
        save(a);
        audit.human(a.row.getRequestedBy(), "EXTERNAL_DATA_FETCHED", "Counterparty", cp.getReference(),
                domain.label() + " fetched from " + p.code() + " (" + landing.status() + "), licence "
                        + p.licenceReference(),
                ExternalData.Fields.compact("domain", domain.code(), "providerCode", p.code(),
                        "licenceReference", p.licenceReference(), "evidenceSha256", a.row.getResponseSha256(),
                        "evidenceStoredDocumentId", a.row.getEvidenceStoredDocId(), "recordId", saved.getId(),
                        "callUid", a.row.getCallUid(), "idempotencyKey", key, "warnings", warnings.size(),
                        "advisory", true, "subjectIdentifierType", a.row.getSubjectIdentifierType(),
                        "subjectMasked", a.row.getSubjectMasked(), "wireMapping", a.row.getWireMapping()));
        out.put("outcome", "LANDED");
        out.put("ingestion", Ingestion.Result.accepted(domain.source(), key, "ExternalDataRecord/" + saved.getId(),
                domain.label() + " landed", warnings));
        out.put("record", recordView(saved, refresh, null, domain.label()));
        if (screened != null) out.put("screeningIngestion", screened);
        return out;
    }

    /** A SCREENING landing as the existing screening connector's raw payload (the vendor-shaped names). */
    @SuppressWarnings("unchecked")
    private static com.helix.counterparty.dto.IngestDtos.RawScreeningPayload rawScreening(Landing landing) {
        List<com.helix.counterparty.dto.IngestDtos.RawScreeningPayload.RawMatch> out = new ArrayList<>();
        Object ms = landing.data().get("matches");
        if (ms instanceof List<?> l) {
            for (Object o : l) {
                Map<String, Object> m = (Map<String, Object>) o;
                out.add(new com.helix.counterparty.dto.IngestDtos.RawScreeningPayload.RawMatch(
                        String.valueOf(m.get("list")), String.valueOf(m.get("name")),
                        ((Number) m.get("score")).doubleValue(), m.get("risk") == null ? null : String.valueOf(m.get("risk")),
                        (List<String>) m.get("fields")));
            }
        }
        return new com.helix.counterparty.dto.IngestDtos.RawScreeningPayload(String.valueOf(landing.data().get("screenedName")), out);
    }

    /** CPS master facts the provider states differently — flagged, never applied. */
    private static List<String> masterDifferences(Spec domain, Landing landing, Counterparty cp) {
        List<String> out = new ArrayList<>();
        if ("MCA".equals(domain.connector()) && ExternalData.FOUND.equals(landing.status())) {
            Object name = landing.summary().get("legalName");
            if (name != null && cp.getLegalName() != null && !norm(String.valueOf(name)).equals(norm(cp.getLegalName()))) {
                out.add("MCA states the legal name '" + name + "'; the counterparty master holds '" + cp.getLegalName()
                        + "' — not applied");
            }
            Object cin = landing.summary().get("cin");
            String masterCin = cp.getCin() != null ? cp.getCin() : cp.getRegistrationNo();
            if (cin != null && masterCin != null && !String.valueOf(cin).equalsIgnoreCase(masterCin.trim())) {
                out.add("MCA states the CIN " + cin + "; the counterparty master holds " + masterCin + " — not applied");
            }
        }
        return out;
    }

    // ============================================================================================ attempts

    /** One attempt's mutable call row. */
    private final class Attempt {
        final ExternalDataCall row = new ExternalDataCall();
        com.helix.counterparty.aaconsent.AaConsentGate.Ticket aa;

        Attempt(String chain, int n, Counterparty cp, Spec domain, String applicationRef, String who, String caller,
                ExternalDataRegistry.Provider p, String code, SubjectTrace entered) {
            row.setCallUid(UUID.randomUUID().toString());
            if (entered != null) {
                row.setSubjectIdentifierType(entered.identifierType());
                row.setSubjectMasked(entered.masked());
            }
            row.setChainUid(chain);
            row.setAttemptNo(n);
            row.setCounterpartyId(cp.getId());
            row.setCounterpartyRef(cp.getReference());
            row.setApplicationRef(applicationRef == null || applicationRef.isBlank() ? null : cut(applicationRef.trim(), 60));
            row.setDomain(domain.code());
            row.setProviderCode(code);
            row.setProviderHost(p == null ? null : p.host());
            row.setLicenceReference(p == null ? null : cut(p.licenceReference(), 200));
            row.setWireMapping(p == null || p.wireMapping() == null ? null : cut(com.helix.common.ingest.wire.ExternalDataWires.stamp(p.wireMapping()), 80));
            row.setRequestedBy(who);
            row.setCallerService(caller);
            row.setStartedAt(Instant.now());
            row.setOutcome("PENDING");
        }

        Map<String, Object> view() {
            return callView(row);
        }
    }

    private void refuse(Attempt a, String outcome, String message) {
        a.row.setOutcome(outcome);
        a.row.setMessage(cut(message, 1000));
        tx.executeWithoutResult(s -> {
            calls.save(a.row);
            audit.engine("EXTERNAL_DATA_PROVIDER_REFUSED", "Counterparty", a.row.getCounterpartyRef(),
                    "External data call refused before any byte left (" + outcome + "): " + message,
                    ExternalData.Fields.compact("domain", a.row.getDomain(), "providerCode", a.row.getProviderCode(),
                            "outcome", outcome, "callUid", a.row.getCallUid(), "requestedBy", a.row.getRequestedBy()));
        });
    }

    private void unavailable(Attempt a, String message) {
        a.row.setOutcome("UNAVAILABLE");
        a.row.setMessage(cut(message, 1000));
        tx.executeWithoutResult(s -> {
            calls.save(a.row);
            audit.engine("EXTERNAL_DATA_PROVIDER_UNAVAILABLE", "Counterparty", a.row.getCounterpartyRef(), message,
                    ExternalData.Fields.compact("domain", a.row.getDomain(), "providerCode", a.row.getProviderCode(),
                            "httpStatus", a.row.getHttpStatus(), "callUid", a.row.getCallUid()));
        });
    }

    private void invalid(Attempt a, String message) {
        a.row.setOutcome("INVALID_RESPONSE");
        a.row.setMessage(cut(message, 1000));
        tx.executeWithoutResult(s -> {
            calls.save(a.row);
            audit.engine("EXTERNAL_DATA_RESPONSE_INVALID", "Counterparty", a.row.getCounterpartyRef(), message,
                    ExternalData.Fields.compact("domain", a.row.getDomain(), "providerCode", a.row.getProviderCode(),
                            "callUid", a.row.getCallUid(), "metered", true));
        });
    }

    private void save(Attempt a) {
        if (org.springframework.transaction.support.TransactionSynchronizationManager.isActualTransactionActive()) {
            calls.save(a.row);
        } else {
            tx.executeWithoutResult(s -> calls.save(a.row));
        }
    }

    private Map<String, Object> notStated(String chain, Counterparty cp, Spec domain, String outcome, String reason,
                                          List<Map<String, Object>> attempts) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("chainUid", chain);
        out.put("domain", domain.code());
        out.put("domainLabel", domain.label());
        out.put("counterpartyRef", cp.getReference());
        out.put("outcome", outcome);
        out.put("state", "NOT_STATED");
        out.put("reason", reason);
        out.put("attempts", attempts);
        return out;
    }

    private Map<String, Object> servedFromRecord(Counterparty cp, Spec domain) {
        ExternalDataRecord cur = records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(cp.getReference(),
                domain.code(), CURRENT).stream().findFirst().orElse(null);
        if (cur == null) return null;
        // Theme U (F4): a record asked on an identifier ENTERED WITH THE REQUEST (a CPR someone typed) is not shown to be
        // the counterparty's — it is never served in place of a fresh, governed call, whoever asks next on whatever
        // identifier (the conservative mirror of the rule that such a request is never served from a record). A
        // record asked on the master's own identifiers (no subject; the eight D3 always) is served as before.
        if (cur.getSubjectIdentifierType() != null) return null;
        Integer refresh = domain.effectiveRefreshDays(currentRefreshDays(cur));
        ExternalData.Freshness f = ExternalData.freshness(cur.getFetchedAt(), refresh, null);
        if (!"FRESH".equals(f.status())) return null;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("domain", domain.code());
        out.put("domainLabel", domain.label());
        out.put("counterpartyRef", cp.getReference());
        out.put("outcome", "SERVED_FROM_RECORD");
        out.put("state", "STATED");
        out.put("reason", "the current record is within its refresh policy (" + refresh + " days); no provider was called"
                + " — ask with force to refresh it");
        out.put("record", recordView(cur, refresh, null, domain.label()));
        out.put("attempts", List.of());
        return out;
    }

    private Integer currentRefreshDays(ExternalDataRecord r) {
        try {
            for (ExternalDataRegistry.Provider p : registry.providers()) {
                if (p.code().equals(r.getProviderCode()) && p.refreshDays() != null) return p.refreshDays();
            }
        } catch (ApiException e) {
            log.debug("registry unreadable for the refresh policy of {}; using the snapshot", r.getProviderCode());
        }
        return r.getRefreshDays();
    }

    // ============================================================================================ quota override

    public Map<String, Object> grantOverride(String providerCode, Integer extraCalls, String reason, String actor) {
        String who = requirePerson(actor, "granting extra external-data calls");
        directory.require(who, ProtectedAction.EXTERNAL_DATA_QUOTA_OVERRIDE);
        if (providerCode == null || providerCode.isBlank()) throw ApiException.badRequest("providerCode is required");
        if (extraCalls == null || extraCalls < 1 || extraCalls > 10_000) {
            throw ApiException.badRequest("extraCalls must be between 1 and 10000");
        }
        if (reason == null || reason.strip().length() < 15) {
            throw ApiException.badRequest("a reason of at least 15 characters is required: the person granting the spend "
                    + "says why");
        }
        ExternalDataRegistry.Provider p = registry.providers().stream().filter(x -> x.code().equals(providerCode.trim()))
                .findFirst().orElseThrow(() -> ApiException.notFound("No active provider " + providerCode));
        String period = ExternalData.periodKey(p.quotaPeriod(), Instant.now());
        ExternalDataQuotaOverride o = new ExternalDataQuotaOverride();
        o.setProviderCode(p.code());
        o.setPeriodKey(period);
        o.setExtraCalls(extraCalls);
        o.setReason(cut(reason.strip(), 1000));
        o.setGrantedBy(who);
        o.setGrantedAt(Instant.now());
        ExternalDataQuotaOverride saved = tx.execute(s -> {
            ExternalDataQuotaOverride x = overrides.save(o);
            audit.human(who, "EXTERNAL_DATA_QUOTA_OVERRIDE_GRANTED", "ExternalDataProvider", p.code(),
                    who + " granted " + extraCalls + " extra call(s) to " + p.code() + " for " + period + ": " + o.getReason(),
                    ExternalData.Fields.compact("providerCode", p.code(), "periodKey", period, "extraCalls", extraCalls,
                            "reason", o.getReason(), "baseQuota", p.quotaCalls()));
            return x;
        });
        return overrideView(saved);
    }

    public List<Map<String, Object>> overrideViews() {
        return overrides.findTop200ByOrderByIdDesc().stream().map(ExternalDataHub::overrideView).toList();
    }

    static Map<String, Object> overrideView(ExternalDataQuotaOverride o) {
        return ExternalData.Fields.compact("id", o.getId(), "providerCode", o.getProviderCode(), "periodKey", o.getPeriodKey(),
                "extraCalls", o.getExtraCalls(), "reason", o.getReason(), "grantedBy", o.getGrantedBy(),
                "grantedAt", o.getGrantedAt() == null ? null : o.getGrantedAt().toString());
    }

    // ============================================================================================ views

    public Map<String, Object> recordView(ExternalDataRecord r, Integer refreshDays, LocalDate asOf) {
        return recordView(r, refreshDays, asOf, labelOf(r.getDomain()));
    }

    /** As above with the label already in hand — the landing path uses this, so it never reads the registry inside
     *  its write transaction. */
    private Map<String, Object> recordView(ExternalDataRecord r, Integer refreshDays, LocalDate asOf, String label) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("counterpartyRef", r.getCounterpartyRef());
        m.put("domain", r.getDomain());
        m.put("domainLabel", label);
        m.put("providerCode", r.getProviderCode());
        m.put("providerName", r.getProviderName());
        m.put("licenceReference", r.getLicenceReference());
        m.put("resultStatus", r.getResultStatus());
        m.put("recordState", r.getRecordState());
        m.put("supersededById", r.getSupersededById());
        m.put("providerReference", r.getProviderReference());
        m.put("asOf", r.getAsOf() == null ? null : r.getAsOf().toString());
        m.put("fetchedAt", r.getFetchedAt() == null ? null : r.getFetchedAt().toString());
        m.put("fetchedBy", r.getFetchedBy());
        if (r.getSubjectIdentifierType() != null) {
            // F4: asked on an identifier ENTERED WITH THE REQUEST (masked); absent when asked on the master's own
            m.put("subjectIdentifierType", r.getSubjectIdentifierType());
            m.put("subjectMasked", r.getSubjectMasked());
            m.put("subjectSource", "REQUEST");
        }
        if (r.getWireMapping() != null) m.put("wireMapping", r.getWireMapping());
        m.put("evidenceSha256", r.getEvidenceSha256());
        m.put("evidenceStoredDocumentId", r.getEvidenceStoredDocId());
        m.put("evidenceService", "counterparty-service");
        m.put("callUid", r.getCallUid());
        m.put("idempotencyKey", r.getIdempotencyKey());
        ExternalData.Freshness f = ExternalData.freshness(r.getFetchedAt(), refreshDays, asOf);
        m.put("freshness", ExternalData.Fields.compact("status", f.status(), "refreshDays", f.refreshDays(),
                "ageDays", f.ageDays(), "dueBy", f.dueBy()));
        if ("INDIVIDUAL".equals(r.getSubjectKind())) {
            // U4 lane e: a person's bureau facts are read only through the individuals bureau door
            m.put("withheld", "PERSON_FACTS");
        } else {
            m.put("summary", r.getSummary());
            m.put("warnings", r.getWarnings());
            m.put("data", r.getData());
        }
        m.put("advisory", true);
        return m;
    }

    static Map<String, Object> callView(ExternalDataCall c) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", c.getId());
        m.put("callUid", c.getCallUid());
        m.put("chainUid", c.getChainUid());
        m.put("attemptNo", c.getAttemptNo());
        m.put("counterpartyRef", c.getCounterpartyRef());
        m.put("applicationRef", c.getApplicationRef());
        m.put("domain", c.getDomain());
        m.put("providerCode", c.getProviderCode());
        m.put("providerHost", c.getProviderHost());
        m.put("licenceReference", c.getLicenceReference());
        m.put("outcome", c.getOutcome());
        m.put("httpStatus", c.getHttpStatus());
        m.put("metered", c.isMetered());
        m.put("periodKey", c.getPeriodKey());
        m.put("quotaLimit", c.getQuotaLimit());
        m.put("quotaUsedBefore", c.getQuotaUsedBefore());
        m.put("overBaseQuota", c.isOverBaseQuota());
        m.put("unitCost", c.isMetered() ? c.getUnitCost() : null);
        m.put("currency", c.isMetered() ? c.getCurrency() : null);
        m.put("requestSha256", c.getRequestSha256());
        m.put("responseSha256", c.getResponseSha256());
        m.put("responseBytes", c.getResponseBytes());
        m.put("evidenceStoredDocumentId", c.getEvidenceStoredDocId());
        m.put("idempotencyKey", c.getIdempotencyKey());
        m.put("landedIn", c.getLandedIn());
        m.put("recordId", c.getRecordId());
        m.put("duplicate", c.isDuplicate());
        m.put("requestedBy", c.getRequestedBy());
        // U3 lane d: an AA call names the registered consent it ran under (absent on every other row, so unchanged)
        if (c.getAaConsentRef() != null) m.put("aaConsentRef", c.getAaConsentRef());
        if (c.getSubjectIdentifierType() != null) {
            m.put("subjectIdentifierType", c.getSubjectIdentifierType());
            m.put("subjectMasked", c.getSubjectMasked());
            m.put("subjectSource", "REQUEST");
        }
        if (c.getWireMapping() != null) m.put("wireMapping", c.getWireMapping());
        m.put("callerService", c.getCallerService());
        m.put("message", c.getMessage());
        m.put("startedAt", c.getStartedAt() == null ? null : c.getStartedAt().toString());
        m.put("durationMs", c.getDurationMs());
        return m;
    }

    private static Map<String, Object> provenance(Attempt a, ExternalDataRegistry.Provider p) {
        return ExternalData.Fields.compact("providerCode", p.code(), "providerName", p.name(),
                "licenceReference", p.licenceReference(), "fetchedAt", Instant.now().toString(),
                "evidenceSha256", a.row.getResponseSha256(), "evidenceStoredDocumentId", a.row.getEvidenceStoredDocId(),
                "evidenceService", "counterparty-service", "callUid", a.row.getCallUid(),
                "wireMapping", a.row.getWireMapping());
    }

    // ============================================================================================ helpers

    private Map<String, Object> subject(Counterparty cp, String consentHandle, String gstin, Spec domain,
                                        Map<String, String> given) {
        Map<String, Object> s = new LinkedHashMap<>();
        s.put("cpsReference", cp.getReference());
        s.put("legalName", blankToNull(cp.getLegalName()));
        s.put("registrationNo", blankToNull(cp.getRegistrationNo()));
        s.put("cin", blankToNull(cp.getCin()));
        s.put("pan", blankToNull(cp.getPan()));
        s.put("gstin", blankToNull(gstin) != null ? gstin.trim().toUpperCase(Locale.ROOT) : blankToNull(cp.getGstin()));
        // Week U3 (lane d): a consent handle is sent only to the Account Aggregator that issued it, under its consent
        // (retrieve builds the AA subject from the registered consent); typed for any other domain it is refused.
        if (blankToNull(consentHandle) != null) {
            throw ApiException.badRequest("AA_CONSENT_HANDLE_NOT_FOR_DOMAIN: a consent handle is sent only to the Account "
                    + "Aggregator that issued it, under its registered consent, never with " + domain.label()
                    + "; nothing was sent");
        }
        s.put("country", blankToNull(cp.getCountry()));
        // Theme U: the domain's declared identifier types (a CPR, a CR number, …). The eight D3 domains declare none,
        // so their subject — and the request bytes — are exactly as before.
        if (given != null) {
            for (String k : given.keySet()) {
                if (domain.identifierType(k) == null || !"REQUEST".equals(domain.identifierType(k).source())) {
                    throw ApiException.badRequest("EXTERNAL_DATA_IDENTIFIER_UNKNOWN: identifiers." + k + " is not an identifier "
                            + domain.label() + " takes with the request");
                }
            }
        }
        for (ExternalDataDomains.IdentifierType t : domain.identifierTypes()) {
            String v = "COUNTERPARTY".equals(t.source()) ? blankToNull(counterpartyField(cp, t.field()))
                    : given == null ? null : blankToNull(given.get(t.key()));
            if (v == null) continue;
            if (!t.matches(v)) {
                if ("REQUEST".equals(t.source())) {
                    throw ApiException.badRequest("EXTERNAL_DATA_IDENTIFIER_INVALID: the " + t.label() + " entered does not "
                            + "have the governed shape of a " + t.label() + "; nothing was sent");
                }
                throw ApiException.conflict("EXTERNAL_DATA_IDENTIFIER_INVALID: the counterparty master's " + t.field()
                        + " does not have the governed shape of a " + t.label() + " for " + cp.getReference()
                        + "; nothing was sent");
            }
            s.put(t.key(), v);
        }
        return s;
    }

    /**
     * Theme U (F4): who a request asks ON when that came from identifiers ENTERED WITH THE REQUEST — the identifier
     * type key(s) and the value(s) masked ({@link #mask}). Never the clear value.
     */
    record SubjectTrace(String identifierType, String masked) {
    }

    /**
     * The request-entered part of a validated subject: every {@code REQUEST}-sourced identifier type of the domain with a
     * value, in the domain's declared order; null when there is none (the counterparty master's identifiers only — the
     * eight D3 domains always).
     */
    static SubjectTrace requestSubject(Spec domain, Map<String, Object> subject) {
        List<String> types = new ArrayList<>();
        List<String> masked = new ArrayList<>();
        for (ExternalDataDomains.IdentifierType t : domain.identifierTypes()) {
            if (!"REQUEST".equals(t.source())) continue;
            Object v = subject.get(t.key());
            if (v == null) continue;
            types.add(t.key());
            masked.add(mask(String.valueOf(v)));
        }
        if (types.isEmpty()) return null;
        return new SubjectTrace(cut(String.join(",", types), 120), cut(String.join(", ", masked), 120));
    }

    /**
     * A value masked to its last 3 characters ({@code 870512789} reads {@code ******789}). A value of fewer than 7
     * characters is masked whole: showing 3 of them would show most of it.
     */
    public static String mask(String v) {
        int n = v.length();
        if (n < 7) return "*".repeat(n);
        return "*".repeat(Math.min(n - 3, 20)) + v.substring(n - 3);
    }

    /**
     * The base idempotency key of a SCREENING answer: the D3 key on the provider's reference plus the parsed RESULT's
     * hash (the screened name and its matches, canonical JSON — not the raw bytes, so a re-asked identical result whose
     * envelope echoes a new request id is still the same answer). F1: {@link ExternalData#idempotencyKey} cuts a key at
     * 200 characters, so a reference longer than 64 characters is keyed by its own hash ({@code sha256:<32 hex>}) — the
     * whole key, with an {@code @<record id>} transition suffix, always fits. The raw reference stays on the record.
     */
    private String screeningKey(Spec domain, ExternalDataRegistry.Provider p, String providerRef, Landing landing,
                                String responseSha256) {
        String keyRef = boundedReference(providerRef);
        if (keyRef != null && !keyRef.isBlank()) {
            keyRef = keyRef + "#" + resultHash(landing == null ? null : landing.data()).substring(0, 16);
        }
        return ExternalData.idempotencyKey(domain.code(), p.code(), keyRef, responseSha256);
    }

    /**
     * A provider reference as the CURRENT rule keys it: trimmed, and one longer than 64 characters replaced by its own
     * hash ({@code sha256:<32 hex>}) so that {@code XDATA/<domain>/<provider>/<ref>} plus a result hash and an
     * {@code @<record id>} transition suffix stays within 200 characters. Blank stays as given (the D3 key then falls
     * back to the evidence hash).
     */
    private static String boundedReference(String providerRef) {
        if (providerRef == null || providerRef.isBlank()) return providerRef;
        String ref = providerRef.trim();
        return ref.length() > 64 ? "sha256:" + sha256(ref.getBytes(StandardCharsets.UTF_8)).substring(0, 32) : ref;
    }

    /**
     * Whether the domain takes an identifier ENTERED WITH THE REQUEST ({@code identifierTypes[].source REQUEST}, e.g. a
     * Bahrain CPR). Its landings follow the CURRENT rule with the subject in it, and a record asked on such an
     * identifier is never served in place of a fresh call. The eight D3 domains declare no identifier types: false.
     */
    static boolean takesRequestIdentifier(Spec domain) {
        for (ExternalDataDomains.IdentifierType t : domain.identifierTypes()) {
            if ("REQUEST".equals(t.source())) return true;
        }
        return false;
    }

    private static String counterpartyField(Counterparty cp, String field) {
        return switch (field == null ? "" : field) {
            case "registrationNo" -> cp.getRegistrationNo();
            case "cin" -> cp.getCin();
            case "pan" -> cp.getPan();
            case "gstin" -> cp.getGstin();
            case "lei" -> cp.getLei();
            case "legalName" -> cp.getLegalName();
            case "country" -> cp.getCountry();
            case "externalId" -> cp.getExternalId();
            default -> null;
        };
    }

    /** A jurisdiction-scoped domain serves only counterparties of its jurisdictions (409, nothing sent). */
    private static void inScope(Spec domain, Counterparty cp) {
        if (!domain.serves(cp.getJurisdiction())) {
            throw ApiException.conflict("EXTERNAL_DATA_DOMAIN_OUT_OF_SCOPE: " + domain.label() + " is governed for "
                    + HumanText.list(domain.jurisdictions()) + ", and " + cp.getReference() + " is booked under "
                    + (cp.getJurisdiction() == null ? "no jurisdiction" : cp.getJurisdiction()) + "; nothing was sent");
        }
    }

    private byte[] requestBody(String requestId, Spec domain, ExternalDataRegistry.Provider p, Map<String, Object> subject) {
        if (p.wireMapping() != null) {
            // U3 lane e: the mapping builds the request from the identifiers it declares, and only those (the refusal
            // above already re-checked the mapping against this release's catalogue)
            com.helix.common.ingest.wire.WireMapping wire = com.helix.common.ingest.wire.ExternalDataWires.find(p.wireMapping());
            if (wire == null || com.helix.common.ingest.wire.ExternalDataWires.problem(p.wireMapping(), domain.code()) != null) {
                throw new ApiException(HttpStatus.INTERNAL_SERVER_ERROR, "provider " + p.code() + "'s wire mapping is not one this release ships; nothing was sent");
            }
            Map<String, Object> sent = new LinkedHashMap<>();
            for (String k : wire.sends()) if (subject.get(k) != null) sent.put(k, subject.get(k));
            return wire.request(new com.helix.common.ingest.wire.WireRequest(requestId, domain.code(), p.code(),
                    p.licenceReference(), Instant.now(), sent));
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("contract", ExternalData.REQUEST_CONTRACT);
        body.put("requestId", requestId);
        body.put("domain", domain.code());
        body.put("providerCode", p.code());
        body.put("licenceReference", p.licenceReference());
        body.put("requestedAt", Instant.now().toString());
        Map<String, Object> subj = new LinkedHashMap<>();
        subject.forEach((k, v) -> { if (v != null) subj.put(k, v); });
        body.put("subject", subj);
        try {
            return json.writeValueAsBytes(body);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.INTERNAL_SERVER_ERROR, "could not build the provider request");
        }
    }

    private String requirePerson(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act, and no default name "
                    + "stands in for one");
        }
        String who = actor.strip();
        PrincipalKind byName = PrincipalKind.byName(who);
        PrincipalKind kind = byName != null ? byName : directory.principalKind(who);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: %s is a named person's act, whatever "
                    + "roles it holds").formatted(who, kind, act));
        }
        return who;
    }

    /**
     * The governed domain named by {@code raw} (Theme U: the {@code EXTERNAL_DATA_DOMAIN} master, read strictly — a 502
     * when config-service cannot serve it, nothing sent). Not governed (unknown, retired or failing its payload gate) is
     * a 400.
     */
    Spec domain(String raw) {
        String code = raw == null ? "" : raw.trim().toUpperCase(Locale.ROOT);
        Map<String, Spec> specs = registry.domainsByCode();
        Spec d = specs.get(code);
        if (d == null) {
            throw ApiException.badRequest("EXTERNAL_DATA_DOMAIN_UNKNOWN: '" + (raw == null ? "" : cut(raw.trim(), 60))
                    + "' is not an active " + ExternalData.DOMAIN_MASTER + " record; domain must be one of "
                    + HumanText.list(new ArrayList<>(specs.keySet())));
        }
        return d;
    }

    /** A record's domain label: the built-in's (no config read), else the governed record's, else the code itself. */
    private String labelOf(String code) {
        if (code == null) return null;
        ExternalData.Domain builtIn = ExternalData.Domain.parse(code);
        if (builtIn != null) return builtIn.label();
        try {
            Spec s = registry.domainsByCode().get(code);
            if (s != null) return s.label();
        } catch (ApiException e) {
            log.debug("domain master unreadable for the label of {}", code);
        }
        return code;
    }

    /**
     * The provider's own diagnosis of a refusal or an outage, kept for the call row, the audit summary and the reason,
     * with every subject value it echoes (four characters or more, case-insensitively) masked BEFORE any cut — so a
     * provider that repeats the identifier it was sent never puts its clear value into the store or the trail. A
     * plain-text body is masked before {@link UpstreamErrors#messageOf} reads it, since that read cuts plain text and a
     * value straddling its cut would no longer match whole; a JSON / XML body reaches the parser unaltered (a value
     * echoed as a bare JSON number must not turn it into invalid JSON) and is masked once parsed. Both passes run.
     */
    static String reasonOf(ExternalDataHttp.Answer ans, Map<String, Object> subject) {
        String raw = new String(ans.body(), StandardCharsets.UTF_8);
        String head = raw.strip();
        boolean structured = head.startsWith("{") || head.startsWith("[") || head.startsWith("<");
        String m = UpstreamErrors.messageOf(structured ? raw : maskEchoes(raw, subject));
        return m == null ? "" : " — " + cut(maskEchoes(m, subject), 300);
    }

    /**
     * {@code text} with each subject value of four or more characters replaced, case-insensitively, by its mask — the
     * longest value first, so a value held inside a longer one (a PAN inside a GSTIN) never leaves the longer one's
     * remainder in clear.
     */
    static String maskEchoes(String text, Map<String, Object> subject) {
        if (text == null || subject == null) return text;
        String out = text;
        List<String> values = new java.util.ArrayList<>();
        for (Object v : subject.values()) if (v != null) values.add(String.valueOf(v).strip());
        values.sort(java.util.Comparator.comparingInt(String::length).reversed());
        for (String s : values) {
            if (s.length() < 4) continue;
            out = java.util.regex.Pattern.compile(java.util.regex.Pattern.quote(s),
                    java.util.regex.Pattern.CASE_INSENSITIVE | java.util.regex.Pattern.UNICODE_CASE)
                    .matcher(out).replaceAll(java.util.regex.Matcher.quoteReplacement(mask(s)));
        }
        return out;
    }

    static String hostOf(String url) {
        try {
            String h = URI.create(url).getHost();
            return h == null ? null : LlmEgressPolicy.normalise(h);
        } catch (Exception e) {
            return null;
        }
    }

    /** sha256 of a parsed result as canonical JSON (keys sorted), for a content-keyed screening answer. */
    private String resultHash(Map<String, Object> data) {
        try {
            ObjectMapper canon = json.copy().configure(com.fasterxml.jackson.databind.SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS, true);
            return sha256(canon.writeValueAsBytes(data == null ? Map.of() : data));
        } catch (Exception e) {
            throw new IllegalStateException("could not hash the screening result", e);
        }
    }

    static String sha256(byte[] b) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static String norm(String s) {
        return s.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]", "")
                .replace("private", "pvt").replace("limited", "ltd");
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }

    static String cut(String s, int n) {
        return s == null ? null : (s.length() > n ? s.substring(0, n) : s);
    }
}
