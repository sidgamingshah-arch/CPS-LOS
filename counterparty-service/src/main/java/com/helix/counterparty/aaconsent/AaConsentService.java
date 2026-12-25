package com.helix.counterparty.aaconsent;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.ingest.AaConsentPolicy;
import com.helix.common.ingest.ExternalData;
import com.helix.common.privacy.ConfigMasters;
import com.helix.common.privacy.DataProtection;
import com.helix.common.privacy.DataProtectionSeeds;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.util.BlindIndex;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.extdata.ExternalDataHub;
import com.helix.counterparty.extdata.ExternalDataRegistry;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Week U3 (lane d): the Account Aggregator consent register — registration within the governed
 * {@code AA_CONSENT_POLICY}, resting on an approved G3 {@code CONSENT_RECORD}; pause / resume / revoke by a named person
 * with a reason; the derived EXPIRED and the revocation a withdrawn {@code CONSENT_RECORD} causes, recorded once by the
 * system. Every transition is an append-only {@link AaConsentEvent}. Every remote read runs OUTSIDE the write
 * transaction and before it; every write transaction takes its {@code aa-consent} key FIRST.
 *
 * <p>The customer's AA handle is encrypted at rest, indexed by a keyed blind index and shown masked: it is never a lock
 * key, never logged, audited, returned or sent. Nothing here writes a figure, the counterparty master or a status of
 * record.</p>
 */
@Service
public class AaConsentService {

    /** The lock namespace: {@code handle/<provider>|<handle>} (registration) and {@code ref/<AAC-n>} (every move). */
    public static final String LOCK = KeyedLock.register("aa-consent");
    public static final String SYSTEM = "system.counterparty-service";
    static final BlindIndex CUSTOMER_INDEX = BlindIndex.forPurpose("aa-consent.customer-handle");
    static final Set<String> NOT_LIVE = Set.of("CLOSED", "DROPPED", "DISCARDED");

    private final AaConsentRepository consents;
    private final AaConsentEventRepository events;
    private final AaConsentCallRepository calls;
    private final AaConsentConfig config;
    private final CounterpartyRepository counterparties;
    private final ExternalDataRegistry registry;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;

    public AaConsentService(AaConsentRepository consents, AaConsentEventRepository events, AaConsentCallRepository calls,
                            AaConsentConfig config, CounterpartyRepository counterparties, ExternalDataRegistry registry,
                            ActorDirectory directory, AuditService audit, KeyedLock keyedLock,
                            PlatformTransactionManager txm) {
        this.consents = consents;
        this.events = events;
        this.calls = calls;
        this.config = config;
        this.counterparties = counterparties;
        this.registry = registry;
        this.directory = directory;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
    }

    /** {unit, value} of a PERIODIC consent; ONETIME takes none, or exactly {value: 1}. */
    public record Frequency(String unit, Integer value) {
    }

    /** The registration body. Dates are ISO {@code YYYY-MM-DD} (UTC days; the expiry day is inclusive). */
    public record RegisterRequest(String counterpartyRef, String aaProviderCode, String consentHandle,
                                  String customerHandle, String purposeCode, List<String> fiTypes, String dataFrom,
                                  String dataTo, String consentStart, String consentExpiry, String fetchType,
                                  Frequency frequency, String consentRecordKey) {
    }

    /** {reason}: an operational reason, never personal details. */
    public record ReasonRequest(String reason) {
    }

    // ============================================================================================ register

    public Map<String, Object> register(RegisterRequest req, String actor) {
        String who = requirePerson(actor, "registering an Account Aggregator consent");
        directory.require(who, ProtectedAction.AA_CONSENT_MANAGE);
        if (req == null) throw ApiException.badRequest("AA_CONSENT_TERMS: a body is required");
        if (blank(req.counterpartyRef())) throw ApiException.badRequest("AA_CONSENT_TERMS: counterpartyRef is required");
        // ---- the policy (strict: off / invalid / not global 409, outage 502)
        AaConsentPolicy.Policy policy = config.policyInForce();
        // ---- the counterparty
        Counterparty cp = counterparties.findByReference(req.counterpartyRef().strip())
                .orElseThrow(() -> ApiException.notFound("No counterparty " + cut(req.counterpartyRef().strip(), 60)));
        requireLive(cp);
        // ---- the provider (strict read; approval is checked at fetch, by the hub)
        String providerCode = blank(req.aaProviderCode()) ? null : req.aaProviderCode().strip();
        ExternalDataRegistry.Provider provider = providerCode == null ? null : registry.providers().stream()
                .filter(p -> p.code().equals(providerCode)).findFirst().orElse(null);
        if (provider == null || !ExternalData.Domain.AA.name().equals(provider.domain())) {
            throw ApiException.conflict("AA_CONSENT_PROVIDER_NOT_AA: " + (providerCode == null ? "no aaProviderCode was given"
                    : "'" + cut(providerCode, 60) + "' is not an active " + ExternalData.PROVIDER_MASTER + " record of the "
                    + "Account Aggregator domain") + "; nothing was stored");
        }
        // ---- the terms, against the policy
        Terms t = terms(req, policy);
        // ---- the G3 link (strict reads)
        ConfigMasters.Rec record = consentRecordForRegistration(req.consentRecordKey(), cp, policy, t);
        Map<String, Object> ev = record.payload().get("evidence") instanceof Map<?, ?> m ? cast(m) : Map.of();
        String evidenceKind = ev.get("kind") == null ? null : cut(String.valueOf(ev.get("kind")), 40);
        String evidenceRef = ev.get("reference") == null ? null : cut(String.valueOf(ev.get("reference")), 200);
        // ---- the write: the handle key FIRST
        String handleKey = "handle/" + provider.code() + "|" + t.consentHandle();
        AaConsent saved;
        try {
            saved = tx.execute(s -> {
                keyedLock.lock(LOCK, handleKey);
                if (consents.findByAaProviderCodeAndConsentHandle(provider.code(), t.consentHandle()).isPresent()) {
                    throw ApiException.conflict("AA_CONSENT_HANDLE_TAKEN: that consent handle of " + provider.code()
                            + " is already registered; new terms are a new consent with its own handle; nothing was stored");
                }
                Instant now = Instant.now();
                AaConsent c = new AaConsent();
                // a placeholder only until the id is known (replaced by AAC-<id> below, in this transaction); never a reference
                // a reader or a prompt sees, so it is not a governed "<PFX>-" generator
                c.setReference("pending/" + java.util.UUID.randomUUID().toString().substring(0, 8));
                c.setCounterpartyRef(cp.getReference());
                c.setAaProviderCode(provider.code());
                c.setConsentHandle(t.consentHandle());
                c.setCustomerHandle(t.customerHandle());
                c.setCustomerHandleIndex(CUSTOMER_INDEX.index(t.customerHandle().toLowerCase(Locale.ROOT)));
                c.setCustomerHandleMasked(ExternalDataHub.mask(t.customerHandle()));
                c.setPurposeCode(t.purpose().code());
                c.setProcessingPurpose(t.purpose().processingPurpose());
                c.setFiTypes(new ArrayList<>(t.fiTypes()));
                c.setDataFrom(t.dataFrom());
                c.setDataTo(t.dataTo());
                c.setConsentStart(t.consentStart());
                c.setConsentExpiry(t.consentExpiry());
                c.setFetchType(t.fetchType());
                c.setFrequencyUnit(t.frequencyUnit());
                c.setFrequencyValue(t.frequencyValue());
                c.setConsentRecordKey(record.recordKey());
                c.setConsentRecordVersion(record.version());
                c.setEvidenceKind(evidenceKind);
                c.setEvidenceReference(evidenceRef);
                c.setPolicyVersion(policy.version());
                c.setStatus(AaConsentState.ACTIVE);
                c.setStatusChangedAt(now);
                c.setRegisteredBy(who);
                c.setRegisteredAt(now);
                c.setCreatedAt(now);
                AaConsent first = consents.saveAndFlush(c);
                first.setReference(String.format("AAC-%d", first.getId()));
                AaConsent done = consents.save(first);
                appendEvent(done, null, AaConsentState.ACTIVE, who, "HUMAN", "REGISTERED",
                        "registered on " + DataProtection.CONSENT + " " + record.recordKey() + " v" + record.version()
                                + ", evidence " + evidenceKind + " " + evidenceRef);
                audit.human(who, "AA_CONSENT_REGISTERED", "AaConsent", done.getReference(),
                        "Account Aggregator consent " + done.getReference() + " registered for " + cp.getReference()
                                + " with " + provider.code() + " (" + t.purpose().code() + ", " + HumanText.list(t.fiTypes())
                                + ", " + t.dataFrom() + " to " + t.dataTo() + ")",
                        ExternalData.Fields.compact("counterpartyRef", cp.getReference(), "aaProviderCode", provider.code(),
                                "customerHandleMasked", done.getCustomerHandleMasked(), "purposeCode", t.purpose().code(),
                                "fiTypes", t.fiTypes(), "dataFrom", t.dataFrom().toString(), "dataTo", t.dataTo().toString(),
                                "consentStart", t.consentStart().toString(), "consentExpiry", t.consentExpiry().toString(),
                                "fetchType", t.fetchType(), "frequencyUnit", t.frequencyUnit(),
                                "frequencyValue", t.frequencyValue(), "consentRecordKey", record.recordKey(),
                                "consentRecordVersion", record.version(), "policyVersion", policy.version()));
                return done;
            });
        } catch (DataIntegrityViolationException e) {
            throw ApiException.conflict("AA_CONSENT_HANDLE_TAKEN: that consent handle of " + provider.code()
                    + " is already registered; nothing was stored");
        }
        return view(saved, AaConsentState.today(), true);
    }

    /** The validated terms of a registration. */
    record Terms(AaConsentPolicy.Purpose purpose, List<String> fiTypes, LocalDate dataFrom, LocalDate dataTo,
                 LocalDate consentStart, LocalDate consentExpiry, String fetchType, String frequencyUnit,
                 Integer frequencyValue, String consentHandle, String customerHandle) {
    }

    private Terms terms(RegisterRequest req, AaConsentPolicy.Policy policy) {
        List<String> problems = new ArrayList<>();
        String handle = blank(req.consentHandle()) ? null : req.consentHandle().strip();
        if (handle == null) problems.add("consentHandle is required (the handle the Account Aggregator issued)");
        else if (handle.length() > 120) problems.add("consentHandle is longer than 120 characters");
        else if (!handle.chars().allMatch(ch -> ch > 32 && ch < 127)) {
            problems.add("consentHandle may hold printable characters only, with no spaces");
        }
        String customer = blank(req.customerHandle()) ? null : req.customerHandle().strip();
        // the customer's handle is NEVER echoed: the problem names the field only
        if (customer == null) problems.add("customerHandle is required (the customer's Account Aggregator handle)");
        else if (!policy.handleMatches(customer)) {
            problems.add("customerHandle does not have the shape the policy states for a customer's Account Aggregator handle");
        }
        AaConsentPolicy.Purpose purpose = policy.purpose(req.purposeCode());
        if (purpose == null) {
            problems.add("purposeCode must be one of the policy's purposes (" + HumanText.list(
                    policy.purposes().stream().map(AaConsentPolicy.Purpose::code).toList()) + ")");
        }
        List<String> fis = new ArrayList<>(new LinkedHashSet<>(req.fiTypes() == null ? List.of()
                : req.fiTypes().stream().map(s -> s == null ? "" : s.strip()).toList()));
        if (fis.isEmpty()) problems.add("fiTypes is required: the FI types the consent covers");
        for (String f : fis) {
            if (policy.fiType(f) == null) problems.add("fiTypes lists '" + cut(f, 40) + "', which the policy does not list");
        }
        LocalDate from = date(req.dataFrom(), "dataFrom", problems);
        LocalDate to = date(req.dataTo(), "dataTo", problems);
        LocalDate start = date(req.consentStart(), "consentStart", problems);
        LocalDate expiry = date(req.consentExpiry(), "consentExpiry", problems);
        LocalDate today = AaConsentState.today();
        if (from != null && to != null) {
            if (from.isAfter(to)) problems.add("dataFrom is after dataTo");
            else if (from.plusMonths(policy.maxRangeMonths()).isBefore(to)) {
                problems.add("the data range is longer than the policy's " + policy.maxRangeMonths() + " months");
            }
        }
        if (to != null && expiry != null && to.isAfter(expiry)) problems.add("dataTo is after consentExpiry");
        if (start != null && expiry != null) {
            if (start.isAfter(expiry)) problems.add("consentStart is after consentExpiry");
            else if (start.plusMonths(policy.maxValidityMonths()).isBefore(expiry)) {
                problems.add("the consent is valid for longer than the policy's " + policy.maxValidityMonths() + " months");
            }
        }
        if (expiry != null && expiry.isBefore(today)) problems.add("consentExpiry is in the past");
        String fetchType = blank(req.fetchType()) ? null : req.fetchType().strip().toUpperCase(Locale.ROOT);
        String unit = null;
        Integer value = null;
        if (fetchType == null || !policy.fetchTypes().contains(fetchType)) {
            problems.add("fetchType must be one of " + HumanText.list(policy.fetchTypes()));
        } else if ("ONETIME".equals(fetchType)) {
            Frequency f = req.frequency();
            if (f != null && (f.unit() != null || (f.value() != null && f.value() != 1))) {
                problems.add("a ONETIME consent takes no frequency (or exactly {value: 1})");
            }
        } else {
            Frequency f = req.frequency();
            unit = f == null || blank(f.unit()) ? null : f.unit().strip().toUpperCase(Locale.ROOT);
            value = f == null ? null : f.value();
            if (unit == null || !policy.frequencyUnits().contains(unit)) {
                problems.add("a PERIODIC consent needs frequency.unit, one of " + HumanText.list(policy.frequencyUnits()));
            }
            if (value == null || value < 1 || value > policy.maxFrequencyValue()) {
                problems.add("a PERIODIC consent needs frequency.value from 1 to " + policy.maxFrequencyValue());
            }
        }
        if (!problems.isEmpty()) {
            throw ApiException.badRequest("AA_CONSENT_TERMS: " + HumanText.list(problems) + "; nothing was stored");
        }
        return new Terms(purpose, List.copyOf(fis), from, to, start, expiry, fetchType, unit, value, handle, customer);
    }

    /** The CONSENT_RECORD a registration rests on, checked in the fixed order; each failure a 409, an outage 502. */
    private ConfigMasters.Rec consentRecordForRegistration(String key, Counterparty cp, AaConsentPolicy.Policy policy,
                                                           Terms t) {
        if (blank(key)) {
            throw ApiException.conflict("AA_CONSENT_RECORD_NOT_FOUND: consentRecordKey is required (the approved "
                    + DataProtection.CONSENT + " the consent rests on); nothing was stored");
        }
        List<ConfigMasters.Rec> recs = config.consentRecords(key);
        Set<String> activePurposes = config.activePurposes();
        String k = cut(key.strip(), 120);
        if (recs.isEmpty()) {
            throw ApiException.conflict("AA_CONSENT_RECORD_NOT_FOUND: no ACTIVE " + DataProtection.CONSENT + " '" + k
                    + "' is held; nothing was stored");
        }
        if (recs.size() > 1) {
            throw ApiException.conflict("AA_CONSENT_RECORD_AMBIGUOUS: " + recs.size() + " ACTIVE " + DataProtection.CONSENT
                    + " lines are held under '" + k + "'; nothing was stored");
        }
        ConfigMasters.Rec r = recs.get(0);
        Map<String, Object> p = r.payload();
        if ("WITHDRAWN".equals(DataProtection.consentStatus(p))) {
            throw ApiException.conflict("AA_CONSENT_RECORD_WITHDRAWN: " + DataProtection.CONSENT + " '" + k
                    + "' was withdrawn; nothing was stored");
        }
        if (!AaConsentConfig.names(p, cp.getReference())) {
            throw ApiException.conflict("AA_CONSENT_RECORD_SUBJECT: " + DataProtection.CONSENT + " '" + k
                    + "' is not a consent of " + cp.getReference() + "; nothing was stored");
        }
        String purpose = p.get("purpose") == null ? null : String.valueOf(p.get("purpose")).strip();
        if (!t.purpose().processingPurpose().equals(purpose)) {
            throw ApiException.conflict("AA_CONSENT_RECORD_PURPOSE: " + DataProtection.CONSENT + " '" + k + "' is for "
                    + "purpose " + purpose + ", while " + t.purpose().code() + " serves "
                    + t.purpose().processingPurpose() + "; nothing was stored");
        }
        if (!activePurposes.contains(purpose)) {
            throw ApiException.conflict("AA_PURPOSE_NOT_ACTIVE: " + DataProtection.PURPOSE + " " + purpose
                    + " is not ACTIVE; nothing was stored");
        }
        if (p.get("dataCategories") instanceof List<?> cats && !cats.isEmpty()
                && cats.stream().noneMatch(c -> DataProtectionSeeds.AA_STATEMENTS.equals(String.valueOf(c)))) {
            throw ApiException.conflict("AA_CONSENT_RECORD_SCOPE: " + DataProtection.CONSENT + " '" + k + "' states its "
                    + "data categories and they do not include " + DataProtectionSeeds.AA_STATEMENTS + "; nothing was stored");
        }
        Instant given = DataProtection.instant(p.get("givenAt"));
        if (given != null && t.consentStart().isBefore(given.atZone(ZoneOffset.UTC).toLocalDate())) {
            throw ApiException.conflict("AA_CONSENT_BEFORE_RECORD: consentStart " + t.consentStart() + " is before "
                    + DataProtection.CONSENT + " '" + k + "' was given (" + given.atZone(ZoneOffset.UTC).toLocalDate()
                    + "); nothing was stored");
        }
        return r;
    }

    // ============================================================================================ transitions

    public Map<String, Object> pause(String ref, ReasonRequest body, String actor) {
        return move(ref, body, actor, "pausing", AaConsentState.PAUSED);
    }

    public Map<String, Object> resume(String ref, ReasonRequest body, String actor) {
        return move(ref, body, actor, "resuming", AaConsentState.ACTIVE);
    }

    public Map<String, Object> revoke(String ref, ReasonRequest body, String actor) {
        return move(ref, body, actor, "revoking", AaConsentState.REVOKED);
    }

    private Map<String, Object> move(String ref, ReasonRequest body, String actor, String verb, String to) {
        String who = requirePerson(actor, verb + " an Account Aggregator consent");
        directory.require(who, ProtectedAction.AA_CONSENT_MANAGE);
        String reason = body == null || blank(body.reason()) ? null : cut(body.reason().strip(), 2000);
        if (reason == null) throw ApiException.badRequest("a reason is required for " + verb + " an Account Aggregator consent");
        AaConsent known = consents.findByReference(ref == null ? "" : ref.strip())
                .orElseThrow(() -> ApiException.notFound("No Account Aggregator consent " + cut(String.valueOf(ref), 40)));
        String cref = known.getReference();
        // a derived EXPIRED is recorded first (own transaction), so the move below meets a terminal consent
        recordDerivedExpiry(cref);
        if (AaConsentState.ACTIVE.equals(to)) {
            // a resume re-reads the CONSENT_RECORD strictly, outside the transaction
            List<ConfigMasters.Rec> recs = config.consentRecords(known.getConsentRecordKey());
            if (recs.size() == 1 && "WITHDRAWN".equals(DataProtection.consentStatus(recs.get(0).payload()))) {
                recordSystem(cref, AaConsentState.REVOKED, "CONSENT_RECORD_WITHDRAWN", DataProtection.CONSENT + " "
                        + known.getConsentRecordKey() + " was withdrawn");
                throw ApiException.conflict("AA_CONSENT_RECORD_WITHDRAWN: " + DataProtection.CONSENT + " "
                        + known.getConsentRecordKey() + " was withdrawn, so " + cref + " is revoked and cannot be resumed");
            }
        }
        AaConsent moved = tx.execute(s -> {
            keyedLock.lock(LOCK, "ref/" + cref);
            AaConsent c = consents.findByReference(cref).orElseThrow();
            AaConsentState.Effective eff = AaConsentState.effective(c, AaConsentState.today());
            String from = c.getStatus();
            boolean ok = switch (to) {
                case AaConsentState.PAUSED -> AaConsentState.ACTIVE.equals(from);
                case AaConsentState.ACTIVE -> AaConsentState.PAUSED.equals(from);
                case AaConsentState.REVOKED -> AaConsentState.ACTIVE.equals(from) || AaConsentState.PAUSED.equals(from);
                default -> false;
            };
            if (!ok || AaConsentState.TERMINAL.contains(eff.status())) {
                throw ApiException.conflict("AA_CONSENT_TRANSITION_REFUSED: " + cref + " is " + eff.status() + "; a move from "
                        + eff.status() + " to " + to + " is not allowed (ACTIVE to PAUSED, PAUSED to ACTIVE, ACTIVE or PAUSED "
                        + "to REVOKED; REVOKED and EXPIRED are terminal)");
            }
            appendEvent(c, from, to, who, "HUMAN", "MANUAL", reason);
            c.setStatus(to);
            c.setStatusChangedAt(Instant.now());
            AaConsent saved = consents.save(c);
            String event = switch (to) {
                case AaConsentState.PAUSED -> "AA_CONSENT_PAUSED";
                case AaConsentState.ACTIVE -> "AA_CONSENT_RESUMED";
                default -> "AA_CONSENT_REVOKED";
            };
            audit.human(who, event, "AaConsent", cref, "Account Aggregator consent " + cref + " moved " + from + " to " + to
                    + " by " + who + ": " + reason, ExternalData.Fields.compact("from", from, "to", to, "reason", reason,
                    "counterpartyRef", c.getCounterpartyRef()));
            return saved;
        });
        return view(moved, AaConsentState.today(), true);
    }

    /** Records a derived EXPIRED once (SYSTEM, source EXPIRY); true when an event was appended. */
    public boolean recordDerivedExpiry(String ref) {
        AaConsent c = consents.findByReference(ref).orElse(null);
        if (c == null) return false;
        if (!AaConsentState.effective(c, AaConsentState.today()).derivedExpiry(c)) return false;
        return recordSystem(ref, AaConsentState.EXPIRED, "EXPIRY", "the consent expired on " + c.getConsentExpiry());
    }

    /**
     * The system's transition (a derived EXPIRED, or REVOKED by a withdrawn CONSENT_RECORD), under the consent's key, in
     * its own transaction. Idempotent: a terminal consent gets no second event; returns whether one was appended.
     */
    public boolean recordSystem(String ref, String to, String source, String reason) {
        Boolean done = tx.execute(s -> {
            keyedLock.lock(LOCK, "ref/" + ref);
            AaConsent c = consents.findByReference(ref).orElse(null);
            if (c == null || AaConsentState.TERMINAL.contains(c.getStatus())) return false;
            if (AaConsentState.EXPIRED.equals(to)
                    && !AaConsentState.EXPIRED.equals(AaConsentState.effective(c, AaConsentState.today()).status())) {
                return false;
            }
            String from = c.getStatus();
            appendEvent(c, from, to, SYSTEM, "SYSTEM", source, reason);
            c.setStatus(to);
            c.setStatusChangedAt(Instant.now());
            consents.save(c);
            audit.system(SYSTEM, AaConsentState.EXPIRED.equals(to) ? "AA_CONSENT_EXPIRED" : "AA_CONSENT_REVOKED",
                    "AaConsent", ref, "Account Aggregator consent " + ref + " moved " + from + " to " + to + " (" + source
                            + "): " + reason, ExternalData.Fields.compact("from", from, "to", to, "source", source,
                            "reason", reason, "counterpartyRef", c.getCounterpartyRef()));
            return true;
        });
        return Boolean.TRUE.equals(done);
    }

    private void appendEvent(AaConsent c, String from, String to, String actor, String actorType, String source,
                             String reason) {
        AaConsentEvent e = new AaConsentEvent();
        e.setConsentId(c.getId());
        e.setConsentRef(c.getReference());
        e.setSeq(events.maxSeq(c.getId()) + 1);
        e.setFromStatus(from);
        e.setToStatus(to);
        e.setActor(actor);
        e.setActorType(actorType);
        e.setSource(source);
        e.setReason(reason);
        e.setOccurredAt(Instant.now());
        events.save(e);
    }

    // ============================================================================================ reads

    public List<Map<String, Object>> list(String counterpartyRef, String status, String actor) {
        requireReader(actor);
        LocalDate today = AaConsentState.today();
        // the register is read one counterparty at a time: never a bank-wide list of consent handles
        if (blank(counterpartyRef)) {
            throw ApiException.badRequest("counterpartyRef is required: the consents are listed one counterparty at a time");
        }
        List<AaConsent> rows = consents.findByCounterpartyRefOrderByIdDesc(counterpartyRef.strip());
        List<Map<String, Object>> out = new ArrayList<>();
        String want = blank(status) ? null : status.strip().toUpperCase(Locale.ROOT);
        for (AaConsent c : rows) {
            if (want != null && !want.equals(AaConsentState.effective(c, today).status())) continue;
            out.add(view(c, today, false));
        }
        return out;
    }

    public Map<String, Object> read(String ref, String actor) {
        requireReader(actor);
        AaConsent c = consents.findByReference(ref == null ? "" : ref.strip())
                .orElseThrow(() -> ApiException.notFound("No Account Aggregator consent " + cut(String.valueOf(ref), 40)));
        return view(c, AaConsentState.today(), true);
    }

    /** The view every read returns: never the clear customer handle or its index. */
    Map<String, Object> view(AaConsent c, LocalDate today, boolean detail) {
        AaConsentState.Effective eff = AaConsentState.effective(c, today);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("reference", c.getReference());
        m.put("counterpartyRef", c.getCounterpartyRef());
        m.put("aaProviderCode", c.getAaProviderCode());
        m.put("consentHandle", c.getConsentHandle());
        m.put("customerHandleMasked", c.getCustomerHandleMasked());
        m.put("status", c.getStatus());
        m.put("effectiveStatus", eff.status());
        m.put("live", eff.live());
        if (eff.notBefore() != null) m.put("notBefore", eff.notBefore().toString());
        m.put("purposeCode", c.getPurposeCode());
        m.put("processingPurpose", c.getProcessingPurpose());
        m.put("fiTypes", c.getFiTypes());
        m.put("dataFrom", str(c.getDataFrom()));
        m.put("dataTo", str(c.getDataTo()));
        m.put("consentStart", str(c.getConsentStart()));
        m.put("consentExpiry", str(c.getConsentExpiry()));
        m.put("fetchType", c.getFetchType());
        m.put("frequencyUnit", c.getFrequencyUnit());
        m.put("frequencyValue", c.getFrequencyValue());
        m.put("consentRecordKey", c.getConsentRecordKey());
        m.put("consentRecordVersion", c.getConsentRecordVersion());
        m.put("evidenceKind", c.getEvidenceKind());
        m.put("evidenceReference", c.getEvidenceReference());
        m.put("policyVersion", c.getPolicyVersion());
        m.put("registeredBy", c.getRegisteredBy());
        m.put("registeredAt", str(c.getRegisteredAt()));
        m.put("statusChangedAt", str(c.getStatusChangedAt()));
        if (detail) {
            List<Map<String, Object>> trail = new ArrayList<>();
            for (AaConsentEvent e : events.findByConsentIdOrderBySeqAsc(c.getId())) {
                Map<String, Object> ev = new LinkedHashMap<>();
                ev.put("seq", e.getSeq());
                ev.put("fromStatus", e.getFromStatus());
                ev.put("toStatus", e.getToStatus());
                ev.put("actor", e.getActor());
                ev.put("actorType", e.getActorType());
                ev.put("source", e.getSource());
                ev.put("reason", e.getReason());
                ev.put("occurredAt", str(e.getOccurredAt()));
                trail.add(ev);
            }
            m.put("events", trail);
            m.put("consentRecord", consentRecordState(c));
            m.put("fetches", fetches(c, Instant.now()));
        }
        return m;
    }

    /** The live CONSENT_RECORD state, fail-soft (a read-only section). */
    private Map<String, Object> consentRecordState(AaConsent c) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", c.getConsentRecordKey());
        m.put("pinnedVersion", c.getConsentRecordVersion());
        try {
            List<ConfigMasters.Rec> recs = config.consentRecords(c.getConsentRecordKey());
            if (recs.size() != 1) {
                m.put("state", "NOT_STATED");
                m.put("reason", recs.isEmpty() ? "no ACTIVE " + DataProtection.CONSENT + " of that key is held"
                        : recs.size() + " ACTIVE lines of that key are held");
                return m;
            }
            m.put("state", "STATED");
            m.put("currentVersion", recs.get(0).version());
            m.put("status", DataProtection.consentStatus(recs.get(0).payload()));
        } catch (ApiException e) {
            m.put("state", "NOT_STATED");
            m.put("reason", e.getMessage());
        }
        return m;
    }

    /** The frequency window, counted exactly as the hub's reservation counts it. */
    public record Window(Instant windowFrom, long used, int allowed, Instant nextAllowedAt) {
        public boolean exhausted() {
            return used >= allowed;
        }
    }

    public Window window(AaConsent c, Instant now) {
        if (!"PERIODIC".equals(c.getFetchType())) {
            long used = calls.requestsEver(c.getReference());
            return new Window(null, used, 1, null);
        }
        ZonedDateTime z = now.atZone(ZoneOffset.UTC);
        Instant from = switch (c.getFrequencyUnit() == null ? "DAY" : c.getFrequencyUnit()) {
            case "MONTH" -> z.minusMonths(1).toInstant();
            case "YEAR" -> z.minusYears(1).toInstant();
            default -> z.minus(1, ChronoUnit.DAYS).toInstant();
        };
        long used = calls.requestsSince(c.getReference(), from);
        int allowed = c.getFrequencyValue() == null ? 0 : c.getFrequencyValue();
        Instant next = null;
        if (used >= allowed) {
            Instant oldest = calls.oldestSince(c.getReference(), from);
            if (oldest != null) {
                ZonedDateTime o = oldest.atZone(ZoneOffset.UTC);
                next = switch (c.getFrequencyUnit() == null ? "DAY" : c.getFrequencyUnit()) {
                    case "MONTH" -> o.plusMonths(1).toInstant();
                    case "YEAR" -> o.plusYears(1).toInstant();
                    default -> o.plus(1, ChronoUnit.DAYS).toInstant();
                };
            }
        }
        return new Window(from, used, allowed, next);
    }

    private Map<String, Object> fetches(AaConsent c, Instant now) {
        Window w = window(c, now);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("windowFrom", str(w.windowFrom()));
        m.put("used", w.used());
        m.put("allowed", w.allowed());
        m.put("nextAllowedAt", str(w.nextAllowedAt()));
        return m;
    }

    // ============================================================================================ helpers

    static void requireLive(Counterparty cp) {
        if (cp.getLifecycleStatus() != null && NOT_LIVE.contains(cp.getLifecycleStatus())) {
            throw ApiException.conflict("AA_COUNTERPARTY_NOT_LIVE: " + cp.getReference() + " is " + cp.getLifecycleStatus()
                    + ", so no Account Aggregator consent is registered or used for it; nothing was stored or sent");
        }
    }

    private void requireReader(String actor) {
        String who = requirePerson(actor, "reading Account Aggregator consents");
        try {
            directory.require(who, ProtectedAction.EXTERNAL_DATA_FETCH);
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.FORBIDDEN) throw e;
            directory.require(who, ProtectedAction.AA_CONSENT_MANAGE);
        }
    }

    String requirePerson(String actor, String act) {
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

    private static LocalDate date(String v, String field, List<String> problems) {
        if (blank(v)) {
            problems.add(field + " is required (YYYY-MM-DD)");
            return null;
        }
        try {
            return LocalDate.parse(v.strip());
        } catch (DateTimeParseException e) {
            problems.add(field + " is not a date (YYYY-MM-DD)");
            return null;
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> cast(Map<?, ?> m) {
        return (Map<String, Object>) m;
    }

    static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    static String cut(String s, int n) {
        return s == null ? null : s.length() <= n ? s : s.substring(0, n);
    }

    private static String str(Object o) {
        return o == null ? null : o.toString();
    }
}
