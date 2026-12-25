package com.helix.origination.intake;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.ingest.Canonical.ApplicationIntake;
import com.helix.common.ingest.Canonical.ApplicationIntake.Customer;
import com.helix.common.ingest.Canonical.ApplicationIntake.IntakeDocument;
import com.helix.common.ingest.ChannelIntakePolicy;
import com.helix.common.ingest.Ingestion;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.model.Enums;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.client.OriginationMasterClient.MasterRecordDto;
import com.helix.origination.dto.Dtos.CreateApplicationRequest;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.DocumentRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.service.OriginationService;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Theme I (W3 lane a): the APPLICATION_INTAKE connector — {@code POST /api/intake/applications}, an
 * {@link Ingestion.Envelope} of a closed {@link ApplicationIntake} from a channel acting as a registered API client.
 *
 * <p><b>Refusals, in this order, before anything is written:</b> no X-Actor 400; a HUMAN or AI_AGENT principal 403
 * (people use the New-deal form); the channel's policy unreadable 502; no policy 409 {@code CHANNEL_INTAKE_NOT_CONFIGURED};
 * a principal not on the policy 403 ({@code system.*} included); intake off 409 {@code CHANNEL_INTAKE_DISABLED}; a
 * jurisdiction outside the policy 409 {@code OUT_OF_SCOPE}; then the payload, the code lists and the FIELD_POLICY forms
 * {@code ORIGINATION_APPLICATION} and {@code COUNTERPARTY_ONBOARDING} 400 naming the field.</p>
 *
 * <p><b>Idempotent on (channel, external ref)</b>, with at most ONE pooled connection per delivery at any time and none
 * held across the counterparty call (review fix a-correctness-2: a session-level lock connection held across the whole
 * delivery, beside each transaction's own, let ten parallel deliveries starve a pool of ten on PostgreSQL). The
 * counterparty door is idempotent on its own guard (per intake ref, with the customer's digest). The local write is ONE
 * transaction whose first statement is the guard key's {@code KeyedLock} ({@link IngestionGuard#priorIngestion},
 * {@code INTAKE/<CHANNEL>/<ref>}; {@code pg_advisory_xact_lock}); it then re-reads {@code channel_intakes}, so a
 * concurrent delivery of the same ref, on this instance or another, waits for the first and answers as its replay. The
 * unique indexes stay the last line. A replay answers the first intake ({@code duplicate: true}) and creates nothing; a
 * replay whose payload differs says {@code payloadDiffers} and applies nothing. A pooled connection not had in time is
 * 503 {@code INTAKE_BUSY}, never a 500.</p>
 *
 * <p><b>Channel-safe text.</b> Nothing the channel receives names a negative-list, screening, KYC, eligibility, rating,
 * spread or pricing state, a readiness item, another customer or an RM; an upstream refusal is mapped to neutral text.</p>
 */
@Service
public class ChannelIntakeService {

    public static final String DOC_TYPE_LOCK = com.helix.common.db.KeyedLock.register("channel-intake-doc-type");
    /** U3a Tier 2: one applicant's later documents, keyed by the PORTAL external ref (the code's digest). */
    public static final String PORTAL_DOCS_LOCK = com.helix.common.db.KeyedLock.register("portal-application-documents");
    public static final Pattern REF = Pattern.compile("[A-Za-z0-9._~-]{1,120}");
    public static final Set<String> ENVELOPE_KEYS = Set.of("source", "vendor", "idempotencyKey", "payloadVersion", "payload");

    public static final String RECEIVED = "RECEIVED";
    public static final String INFORMATION_REQUIRED = "INFORMATION_REQUIRED";
    public static final String WITHDRAWN = "WITHDRAWN";
    public static final String DOC_RECEIVED = "RECEIVED";
    public static final String DOC_NOT_ACCEPTED = "NOT_ACCEPTED";

    /** Same words for another channel's ref and an unknown one. */
    static final String NOT_FOUND = "No intake with that reference is held for this channel";

    private final ActorDirectory roles;
    private final OriginationMasterClient masters;
    private final ChannelCounterpartyClient counterparties;
    private final OriginationService origination;
    private final ChannelSupport channels;
    private final ChannelIntakeRepository intakes;
    private final LoanApplicationRepository applications;
    private final DocumentRepository documents;
    private final DocumentStoreService documentStore;
    private final IngestionGuard guard;
    private final com.helix.common.db.KeyedLock keyedLock;
    private final AuditService audit;
    private final ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy;
    private final TransactionTemplate tx;
    private final ObjectMapper strict;

    public ChannelIntakeService(ActorDirectory roles, OriginationMasterClient masters,
                                ChannelCounterpartyClient counterparties, OriginationService origination,
                                ChannelSupport channels, ChannelIntakeRepository intakes,
                                LoanApplicationRepository applications, DocumentRepository documents,
                                DocumentStoreService documentStore, IngestionGuard guard,
                                com.helix.common.db.KeyedLock keyedLock, AuditService audit,
                                ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy,
                                PlatformTransactionManager txm) {
        this.roles = roles;
        this.masters = masters;
        this.counterparties = counterparties;
        this.origination = origination;
        this.channels = channels;
        this.intakes = intakes;
        this.applications = applications;
        this.documents = documents;
        this.documentStore = documentStore;
        this.guard = guard;
        this.keyedLock = keyedLock;
        this.audit = audit;
        this.fieldPolicy = fieldPolicy;
        this.tx = new TransactionTemplate(txm);
        this.strict = JsonMapper.builder()
                .enable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
                .enable(DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES)
                .disable(DeserializationFeature.ACCEPT_SINGLE_VALUE_AS_ARRAY)
                .build();
    }

    // ================================================================ intake

    /** The intake's answer: the canonical result and what the channel may be told. */
    public record IntakeAnswer(Ingestion.Result result, Map<String, Object> channelView, boolean payloadDiffers) {
    }

    public IntakeAnswer intake(JsonNode body, String actor) {
        // 1-2. who is asking
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required");
        String principal = actor.strip();
        requireServiceCaller(principal, "submit an application");
        // 3-7. the channel's policy (the vendor is read first, leniently: nothing else can be checked without it)
        if (body == null || !body.isObject()) throw ApiException.badRequest("the body must be an intake envelope (a JSON object)");
        String channel = text(body.get("vendor"));
        if (channel == null || !channel.matches("[A-Z0-9_]{2,40}")) {
            throw ApiException.badRequest("vendor must be the channel code (2-40 capital letters, digits or '_')");
        }
        // U3a: the first-party channel is delivered only by the bank's own page, in-process. Refused before the policy
        // is read, so an API client learns nothing about PORTAL's state.
        if (ChannelIntakePolicy.isFirstParty(channel)) {
            throw ApiException.forbiddenAutonomy("PORTAL_FIRST_PARTY_ONLY: the " + channel + " channel is the bank's"
                    + " own application page; no API client delivers on it");
        }
        return admitted(body, channel, principal);
    }

    /**
     * U3a: the bank's own application page delivers here, in-process, as {@link ChannelIntakePolicy#FIRST_PARTY_PRINCIPAL}
     * (the portal door, never reachable from HTTP). Every intake step runs as for a channel's API client.
     */
    IntakeAnswer intakeFirstParty(JsonNode body) {
        String channel = body == null ? null : text(body.get("vendor"));
        if (!ChannelIntakePolicy.isFirstParty(channel)) {
            throw new IllegalStateException("the first-party intake takes only the PORTAL channel");
        }
        // The constant, never the spelling that reached here: the policy read and the stored channel stay PORTAL.
        return admitted(body, ChannelIntakePolicy.PORTAL, ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL);
    }

    private IntakeAnswer admitted(JsonNode body, String channel, String principal) {
        ChannelIntakePolicy policy = policy(channel);
        if (!policy.admits(principal)) {
            throw ApiException.forbiddenAutonomy("'" + principal + "' is not a principal of the " + channel
                    + " channel's intake policy");
        }
        if (!policy.intakeEnabled()) {
            throw ApiException.conflict("CHANNEL_INTAKE_DISABLED: the " + channel + " channel's intake is switched off");
        }
        JsonNode payloadNode = body.get("payload");
        String jurisdiction = payloadNode == null ? null : text(payloadNode.path("customer").get("jurisdiction"));
        // Review fix (a-correctness-7): the policy's own spelling is what the prospect and the application carry.
        String canonicalJurisdiction = policy.canonicalJurisdiction(jurisdiction);
        if (canonicalJurisdiction == null) {
            throw ApiException.conflict("OUT_OF_SCOPE: the " + channel + " channel's intake does not cover jurisdiction '"
                    + (jurisdiction == null ? "" : jurisdiction) + "'");
        }
        // 8. the payload, the code lists and the FIELD_POLICY forms — before anything is written
        Parsed p = parse(body, channel, policy);
        Customer c0 = p.intake().customer();
        Customer customer = new Customer(c0.legalName(), c0.legalForm(), c0.registrationNo(), c0.pan(), c0.gstin(),
                c0.lei(), c0.cin(), canonicalJurisdiction, c0.segment(), c0.sector(), c0.country(), c0.customerExternalRef());
        String sha = sha256(canonicalBytes(payloadNode));
        String guardKey = "INTAKE/" + channel + "/" + p.ref();
        try {
            return receive(channel, principal, policy, p, customer, sha, guardKey);
        } catch (CannotCreateTransactionException e) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "INTAKE_BUSY: the application could not be received"
                    + " just now — deliver it again (a redelivery of the same reference is idempotent)");
        }
    }

    private IntakeAnswer receive(String channel, String principal, ChannelIntakePolicy policy, Parsed p, Customer customer,
                                 String sha, String guardKey) {
        ChannelIntake prior = tx.execute(s -> intakes.findByChannelAndExternalRef(channel, p.ref()).orElse(null));
        if (prior != null) return replay(prior, sha, principal, policy);

        // U2c review fix U2C-6: the governed OCR language list is read BEFORE anything is written (here and on the
        // counterparty side), never inside the write transaction below; an outage refuses the delivery neutrally.
        com.helix.origination.service.TextExtractionService.OcrLanguagesRead ocr;
        try {
            List<com.helix.origination.service.TextExtractionService.FileRef> files = new ArrayList<>();
            for (IntakeDocument d : p.intake().documents() == null ? List.<IntakeDocument>of() : p.intake().documents()) {
                files.add(new com.helix.origination.service.TextExtractionService.FileRef(d.fileName().strip(),
                        d.contentType()));
            }
            ocr = origination.ocrLanguagesBeforeUpload(files);
        } catch (ApiException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The application could not be received just now; nothing"
                    + " was applied — deliver it again later");
        }

        ChannelCounterpartyClient.Resolution cp;
        try {
            // The door links nothing outside the policy's jurisdictions (review fix a-channelsecurity-3): a match it
            // may not link goes on as a new prospect, so no refusal here tells the channel the bank holds a customer.
            cp = counterparties.resolve(channel, p.ref(), principal, customer, policy.jurisdictions());
        } catch (ChannelCounterpartyClient.Refused r) {
            if (r.status() == 409 && r.getMessage() != null && r.getMessage().contains("INTAKE_PAYLOAD_DIFFERS")) {
                // The same ref was resolved before for another customer (review fix a-correctness-1). When that intake
                // was received, answer it as any changed replay; otherwise apply nothing.
                ChannelIntake raced = tx.execute(s -> intakes.findByChannelAndExternalRef(channel, p.ref()).orElse(null));
                if (raced != null) return replay(raced, sha, principal, policy);
                throw ApiException.conflict("INTAKE_PAYLOAD_DIFFERS: this application reference was delivered before"
                        + " with a different customer; nothing was applied — deliver it under a new reference");
            }
            throw neutral(r);
        }
        if (cp == null || cp.counterpartyRef() == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The application could not be received just now; nothing"
                    + " was applied — deliver it again later");
        }
        // The application is opened in the RESOLVED counterparty's jurisdiction. The door links only within the
        // policy's jurisdictions, so this holds by construction; if it ever did not, the refusal is the neutral one.
        if (policy.canonicalJurisdiction(cp.jurisdiction()) == null) {
            throw ApiException.conflict("INTAKE_NOT_RECEIVED: the application could not be received just now;"
                    + " nothing was applied — deliver it again");
        }
        Written w;
        try {
            w = tx.execute(s -> write(channel, principal, p, sha, guardKey, cp, policy, ocr));
        } catch (DataIntegrityViolationException e) {
            // A delivery that got past the transaction's lock is stopped by the index.
            throw ApiException.conflict("INTAKE_ALREADY_RECEIVED: this application reference was received by a"
                    + " concurrent delivery; nothing was applied twice — read its receipt");
        }
        // A concurrent delivery of the same ref committed first: this one is its replay (nothing was written).
        if (w.existing()) return replay(w.row(), sha, principal, policy);
        ChannelIntake row = w.row();
        LoanApplication app = tx.execute(s -> applications.findByReference(row.getApplicationRef()).orElseThrow());
        Map<String, Object> view = channelView(row, app, policy);
        Ingestion.Result result = Ingestion.Result.accepted(SourceSystem.APPLICATION_INTAKE, p.ref(),
                row.getApplicationRef(), "Application received", channelWarnings(row));
        return new IntakeAnswer(result, view, false);
    }

    /** The local write's outcome: the intake row, and whether a concurrent delivery had already written it. */
    private record Written(ChannelIntake row, boolean existing) {
    }

    private Written write(String channel, String principal, Parsed p, String sha, String guardKey,
                          ChannelCounterpartyClient.Resolution cp, ChannelIntakePolicy policy,
                          com.helix.origination.service.TextExtractionService.OcrLanguagesRead ocr) {
        // First statement: the guard key's KeyedLock (pg_advisory_xact_lock on PostgreSQL; SQLite's single writer). A
        // concurrent delivery of this ref waits here for the first to commit, then reads its row and replays it.
        guard.priorIngestion(SourceSystem.APPLICATION_INTAKE, guardKey);
        ChannelIntake raced = intakes.findByChannelAndExternalRef(channel, p.ref()).orElse(null);
        if (raced != null) return new Written(raced, true);
        ApplicationIntake in = p.intake();
        CreateApplicationRequest req = new CreateApplicationRequest(cp.counterpartyId(), cp.counterpartyRef(),
                cp.counterpartyName(), policy.canonicalJurisdiction(cp.jurisdiction()),
                cp.segment() == null ? in.customer().segment().strip() : cp.segment(),
                in.facilityType().strip(), in.requestedAmount(), in.currency().strip().toUpperCase(Locale.ROOT),
                in.tenorMonths(), in.purpose(), in.collateralType(), in.collateralValue(),
                Boolean.TRUE.equals(in.secured()), in.scheme(), channel, null);
        LoanApplication app = origination.createFromIntake(req, p.ref(), principal);
        List<Map<String, Object>> docs = new ArrayList<>();
        int i = 0;
        for (IntakeDocument d : in.documents() == null ? List.<IntakeDocument>of() : in.documents()) {
            Document doc = origination.uploadDocumentFromIntake(app.getReference(), d.fileName().strip(),
                    d.contentType(), p.bytes().get(i++), d.declaredType(), principal, ocr);
            boolean refused = refusalOf(doc.getStoredDocId()) != null;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("documentId", doc.getId());
            m.put("storedDocId", doc.getStoredDocId());
            m.put("declaredType", d.declaredType() == null ? null : d.declaredType().strip().toUpperCase(Locale.ROOT));
            m.put("classifiedType", doc.getClassifiedType());
            m.put("verdict", refused ? DOC_NOT_ACCEPTED : DOC_RECEIVED);
            docs.add(m);
        }
        List<String> warnings = new ArrayList<>();
        for (Map<String, Object> m : docs) {
            if (DOC_NOT_ACCEPTED.equals(m.get("verdict"))) {
                warnings.add("DOCUMENT_NOT_ACCEPTED: document #" + m.get("documentId") + " is quarantined by the"
                        + " integrity scan (kept, not read)");
            }
        }
        for (LoanApplication other : channels.crossChannelDuplicates(app)) {
            warnings.add("CHANNEL_DUPLICATE: counterparty " + app.getCounterpartyRef() + " already has open application "
                    + other.getReference() + " (" + ChannelSupport.channelText(other.getSourceChannel()) + ")");
        }
        List<String> notLinked = cp.notLinked() == null ? List.of() : cp.notLinked();
        List<String> nameOnly = new ArrayList<>(cp.possibleDuplicates() == null ? List.of() : cp.possibleDuplicates());
        nameOnly.removeIf(ref -> notLinked.stream().anyMatch(n -> n.startsWith(ref + " ")));
        if (!nameOnly.isEmpty()) {
            warnings.add("POSSIBLE_DUPLICATE_COUNTERPARTY: a name alone matched " + String.join(", ", nameOnly)
                    + "; a new prospect was created — check before adopting it");
        }
        for (String n : notLinked) {
            // Internal only (the register): the match the door would not link, and why. The channel is never told. An
            // out-of-scope match beside one in-scope match no longer stops that one being linked (review fix a-r2-1).
            warnings.add("MATCH_NOT_LINKED: " + n + " — the customer matched it and it was not linked; " + (cp.created()
                    ? "a new prospect was created — check before adopting it"
                    : "the application attaches to " + cp.counterpartyRef()));
        }
        if (cp.relationshipClosed()) {
            // Review fix a-r3-5 (pre-existing): the counterparty the intake attaches to is a relationship the bank CLOSED.
            // It is linked as before (owner decision 15 rules only on dropped / discarded prospects; an open owner
            // question); a bank user sees it here. Internal only: the channel's answer is unchanged.
            warnings.add("RELATIONSHIP_CLOSED: counterparty " + cp.counterpartyRef() + " is a relationship the bank"
                    + " closed; the application attaches to it — a bank user decides how to proceed");
        }
        ChannelIntake row = new ChannelIntake();
        row.setChannel(channel);
        row.setExternalRef(p.ref());
        row.setPrincipal(principal);
        row.setPayloadSha256(sha);
        row.setApplicationRef(app.getReference());
        row.setCounterpartyRef(cp.counterpartyRef());
        row.setCounterpartyId(cp.counterpartyId());
        row.setMatchKind(cp.matchKind() == null ? "NOT_STATED" : cp.matchKind());
        row.setPossibleDuplicates(new ArrayList<>(cp.possibleDuplicates() == null ? List.of() : cp.possibleDuplicates()));
        row.setNegativeCheckHit(cp.negativeCheckHit());
        row.setDocuments(docs);
        row.setWarnings(warnings);
        row.setReceivedAt(Instant.now());
        ChannelIntake saved = intakes.saveAndFlush(row);
        guard.record(SourceSystem.APPLICATION_INTAKE, guardKey, app.getReference(),
                "application=" + app.getReference() + ";counterparty=" + cp.counterpartyRef() + ";intake=" + saved.getId());
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("channel", channel);
        d.put("externalRef", p.ref());
        d.put("intakeId", saved.getId());
        d.put("counterpartyRef", cp.counterpartyRef());
        d.put("matchKind", saved.getMatchKind());
        if (cp.relationshipClosed()) d.put("relationshipClosed", true);
        d.put("documents", docs.size());
        d.put("payloadSha256", sha);
        audit.system(principal, "CHANNEL_INTAKE_ACCEPTED", "Application", app.getReference(),
                "Application %s received through the %s channel (ref %s)".formatted(app.getReference(), channel, p.ref()),
                d);
        return new Written(saved, false);
    }

    private IntakeAnswer replay(ChannelIntake prior, String sha, String principal, ChannelIntakePolicy policy) {
        boolean differs = !prior.getPayloadSha256().equals(sha);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("channel", prior.getChannel());
        d.put("externalRef", prior.getExternalRef());
        d.put("payloadDiffers", differs);
        d.put("appliedNothing", true);
        tx.executeWithoutResult(s -> audit.system(principal, "CHANNEL_INTAKE_REPLAYED", "Application",
                prior.getApplicationRef(), "Replay of %s intake %s%s — nothing applied".formatted(prior.getChannel(),
                        prior.getExternalRef(), differs ? " with a DIFFERENT payload" : ""), d));
        LoanApplication app = tx.execute(s -> applications.findByReference(prior.getApplicationRef()).orElse(null));
        Ingestion.Result dup = new Ingestion.Result(true, true, SourceSystem.APPLICATION_INTAKE, prior.getExternalRef(),
                prior.getApplicationRef(), differs
                ? "Idempotent replay — this reference was received before with a different payload; nothing was applied"
                : "Idempotent replay — payload already ingested", channelWarnings(prior));
        Map<String, Object> view = channelView(prior, app, policy);
        view.put("payloadDiffers", differs);
        return new IntakeAnswer(dup, view, differs);
    }

    // ================================================================ reads

    /** The channel's receipt: that channel's principals only; another channel's or an unknown ref is 404 (same words). */
    public Map<String, Object> receipt(String channel, String externalRef, String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required");
        String principal = actor.strip();
        requireServiceCaller(principal, "read an intake receipt");
        String ch = channel == null ? "" : channel.strip();
        if (!ch.matches("[A-Z0-9_]{2,40}") || externalRef == null || !REF.matcher(externalRef).matches()) {
            throw ApiException.notFound(NOT_FOUND);
        }
        // U3a: a first-party receipt is read only by the bank's own page: an API client gets the unknown-ref words.
        if (ChannelIntakePolicy.isFirstParty(ch)) throw ApiException.notFound(NOT_FOUND);
        ChannelIntakePolicy policy = policyOrNull(ch);
        if (policy == null || !policy.admits(principal)) throw ApiException.notFound(NOT_FOUND);
        return receiptView(ch, externalRef, policy);
    }

    /**
     * U3a: the bank's own page reads its applicant's receipt, as the channel receipt is read: the PORTAL policy must be
     * held (valid) and must name the first-party principal; {@code intakeEnabled} is not required. Otherwise, and for an
     * unknown ref, {@link #NOT_FOUND}.
     */
    Map<String, Object> receiptFirstParty(String externalRef) {
        if (externalRef == null || !REF.matcher(externalRef).matches()) throw ApiException.notFound(NOT_FOUND);
        ChannelIntakePolicy policy = policyOrNull(ChannelIntakePolicy.PORTAL);
        if (policy == null || !policy.admits(ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL)) {
            throw ApiException.notFound(NOT_FOUND);
        }
        return receiptView(ChannelIntakePolicy.PORTAL, externalRef, policy);
    }

    /**
     * U3a Tier 2: the applicant sends a missing document later. The governed OCR language list is read BEFORE the
     * transaction (U2C-6); the transaction's first statement takes {@code PORTAL_DOCS_LOCK/externalRef} and
     * {@code DOC_TYPE_LOCK/applicationRef} together ({@code lockAll}), so parallel sends are serialised, the cap holds,
     * and a bank person's type correction of the same row neither overwrites an append nor is overwritten by one. Accepted only while the application is still at INTAKE and
     * reads INFORMATION_REQUIRED; each declared type must be one still required; held plus new stay within
     * {@code maxDocuments}. Each document is stored through the intake's own E1 path and appended to the row with
     * {@code receivedLater: true}. Every refusal writes nothing.
     */
    Map<String, Object> moreDocumentsFirstParty(String externalRef, List<IntakeDocument> sent) {
        if (externalRef == null || !REF.matcher(externalRef).matches()) throw ApiException.notFound(NOT_FOUND);
        ChannelIntakePolicy policy = policyOrNull(ChannelIntakePolicy.PORTAL);
        if (policy == null || !policy.admits(ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL)) {
            throw ApiException.notFound(NOT_FOUND);
        }
        List<IntakeDocument> docs = sent == null ? List.of() : sent;
        if (docs.isEmpty()) throw ApiException.badRequest("PORTAL_DOCUMENTS_EMPTY: Choose at least one document to send");
        if (docs.size() > policy.maxDocuments()) {
            throw ApiException.conflict("PORTAL_DOCUMENT_CAP: At most " + policy.maxDocuments()
                    + " documents can be held for one application");
        }
        Set<String> types = new LinkedHashSet<>(Arrays.stream(Enums.DocumentType.values()).map(Enum::name).toList());
        List<byte[]> bytes = new ArrayList<>();
        List<com.helix.origination.service.TextExtractionService.FileRef> files = new ArrayList<>();
        for (int i = 0; i < docs.size(); i++) {
            IntakeDocument d = docs.get(i);
            String at = "documents[" + i + "]";
            if (d == null) throw ApiException.badRequest(at + " is empty");
            require(d.fileName(), at + ".fileName");
            if (d.fileName().strip().length() > 200) throw ApiException.badRequest(at + ".fileName must be at most 200 characters");
            require(d.declaredType(), at + ".declaredType");
            if (!types.contains(d.declaredType().strip().toUpperCase(Locale.ROOT))) {
                throw ApiException.badRequest(at + ".declaredType '" + d.declaredType() + "' is not a document type");
            }
            require(d.contentBase64(), at + ".contentBase64");
            byte[] b;
            try {
                b = Base64.getDecoder().decode(d.contentBase64().strip());
            } catch (IllegalArgumentException e) {
                throw ApiException.badRequest(at + ".contentBase64 is not base64");
            }
            if (b.length == 0) throw ApiException.badRequest(at + " is empty");
            if (b.length > policy.maxDocumentBytes()) {
                throw ApiException.badRequest(at + " is " + b.length + " bytes; the most this page takes is "
                        + policy.maxDocumentBytes());
            }
            bytes.add(b);
            files.add(new com.helix.origination.service.TextExtractionService.FileRef(d.fileName().strip(), d.contentType()));
        }
        com.helix.origination.service.TextExtractionService.OcrLanguagesRead ocr;
        try {
            ocr = origination.ocrLanguagesBeforeUpload(files);
        } catch (ApiException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The documents could not be received just now; nothing"
                    + " was applied — send them again later");
        }
        // The application ref is fixed once the row exists. It is read first, outside the write, so that the write can
        // take BOTH keys as its first statement: this applicant's later-documents key and the bank's type-correction
        // key on the application (correctDocumentType rewrites the same documents column under DOC_TYPE_LOCK).
        String appRef = tx.execute(s -> intakes.findByChannelAndExternalRef(ChannelIntakePolicy.PORTAL, externalRef)
                .map(ChannelIntake::getApplicationRef).orElse(null));
        if (appRef == null) throw ApiException.notFound(NOT_FOUND);
        ChannelIntake saved = tx.execute(s -> {
            keyedLock.lockAll(List.of(new com.helix.common.db.KeyedLock.Key(PORTAL_DOCS_LOCK, externalRef),
                    new com.helix.common.db.KeyedLock.Key(DOC_TYPE_LOCK, appRef)));   // first statement
            ChannelIntake row = intakes.findByChannelAndExternalRef(ChannelIntakePolicy.PORTAL, externalRef).orElse(null);
            if (row == null || !appRef.equals(row.getApplicationRef())) throw ApiException.notFound(NOT_FOUND);
            LoanApplication app = applications.findByReference(row.getApplicationRef()).orElse(null);
            Map<String, Object> view = channelView(row, app, policy);
            if (app == null || !Enums.ApplicationStatus.INTAKE.name().equals(app.getStatus())
                    || !INFORMATION_REQUIRED.equals(view.get("status"))) {
                throw ApiException.conflict("PORTAL_DOCUMENTS_NOT_EXPECTED: No further documents are expected for"
                        + " this application");
            }
            @SuppressWarnings("unchecked")
            List<String> missing = (List<String>) view.get("documentsRequired");
            for (int i = 0; i < docs.size(); i++) {
                String t = docs.get(i).declaredType().strip().toUpperCase(Locale.ROOT);
                if (missing == null || !missing.contains(t)) {
                    throw ApiException.badRequest("PORTAL_DOCUMENT_NOT_REQUIRED: documents[" + i + "] is a "
                            + t + "; only a document type still required can be sent");
                }
            }
            List<Map<String, Object>> held = new ArrayList<>(row.getDocuments() == null ? List.of() : row.getDocuments());
            if (held.size() + docs.size() > policy.maxDocuments()) {
                throw ApiException.conflict("PORTAL_DOCUMENT_CAP: At most " + policy.maxDocuments()
                        + " documents can be held for one application");
            }
            for (int i = 0; i < docs.size(); i++) {
                IntakeDocument d = docs.get(i);
                Document doc = origination.uploadDocumentFromIntake(app.getReference(), d.fileName().strip(),
                        d.contentType(), bytes.get(i), d.declaredType(), ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL, ocr);
                boolean refused = refusalOf(doc.getStoredDocId()) != null;
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("documentId", doc.getId());
                m.put("storedDocId", doc.getStoredDocId());
                m.put("declaredType", d.declaredType().strip().toUpperCase(Locale.ROOT));
                m.put("classifiedType", doc.getClassifiedType());
                m.put("verdict", refused ? DOC_NOT_ACCEPTED : DOC_RECEIVED);
                m.put("receivedLater", true);
                held.add(m);
            }
            row.setDocuments(held);
            return intakes.saveAndFlush(row);
        });
        LoanApplication app = tx.execute(s -> applications.findByReference(saved.getApplicationRef()).orElse(null));
        return channelView(saved, app, policy);
    }

    private Map<String, Object> receiptView(String ch, String externalRef, ChannelIntakePolicy policy) {
        ChannelIntake row = tx.execute(s -> intakes.findByChannelAndExternalRef(ch, externalRef).orElse(null));
        if (row == null) throw ApiException.notFound(NOT_FOUND);
        LoanApplication app = tx.execute(s -> applications.findByReference(row.getApplicationRef()).orElse(null));
        return channelView(row, app, policy);
    }

    /**
     * The bank's documents verdict for one application (a person holding channel-intake-review). Each document states
     * the verdict recorded at intake (what the channel was told) and its live state now ({@link #withLiveVerdict}).
     */
    public Map<String, Object> verdict(String reference, String actor) {
        requireBankPersonOrVerdictReader(actor);
        ChannelIntake row = tx.execute(s -> intakes.findFirstByApplicationRef(reference).orElse(null));
        LoanApplication app = tx.execute(s -> applications.findByReference(reference).orElse(null));
        if (app == null) throw ApiException.notFound("No application: " + reference);
        if (row == null) {
            throw ApiException.notFound("Application " + reference + " did not come through a channel's intake");
        }
        ChannelIntakePolicy policy = policy(row.getChannel());
        Map<Long, String> refusals = new LinkedHashMap<>();
        Map<String, Object> out = documentsVerdict(app, policy, refusals);
        out.put("applicationRef", reference);
        out.put("channel", row.getChannel());
        out.put("externalRef", row.getExternalRef());
        out.put("intakeId", row.getId());
        out.put("receivedAt", row.getReceivedAt() == null ? null : row.getReceivedAt().toString());
        out.put("documents", withLiveVerdict(row.getDocuments(), refusals));
        out.put("decisionLatencyBudgetMs", policy.decisionLatencyBudgetMs());
        out.put("instantDecision", policy.instantDecision());
        out.put("principals", policy.principals());
        out.put("applicationStatus", app.getStatus());
        out.put("crossChannelDuplicates", channels.crossChannelDuplicates(app).stream().map(this::dupView).toList());
        return out;
    }

    /**
     * A bank person corrects the document type a channel declared (owner decision 2026-12-22: no person is needed for a
     * channel document to count, but one may correct its type). A named PERSON holding channel-intake-review, with a
     * reason; the channel's declared type and the type the document was first classified as are kept beside the
     * correction, and the documents verdict follows the corrected type. It moves no figure, status or decision: the
     * channel's view recomputes RECEIVED / INFORMATION_REQUIRED from the verdict on its next read.
     */
    public Map<String, Object> correctDocumentType(String reference, Long documentId, String documentType, String reason,
                                                   String actor) {
        String person = requireBankPerson(actor);
        if (documentType == null || documentType.isBlank()) throw ApiException.badRequest("documentType is required");
        String type = documentType.strip().toUpperCase(Locale.ROOT);
        if (Arrays.stream(Enums.DocumentType.values()).noneMatch(t -> t.name().equals(type))) {
            throw ApiException.badRequest("documentType '" + documentType.strip() + "' is not a document type");
        }
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("reason is required: say why the document's type is corrected");
        }
        String why = reason.strip();
        if (why.length() > 1000) throw ApiException.badRequest("reason must be at most 1000 characters");
        // The channel's policy is read (strictly) BEFORE the write transaction: no transaction spans the master read, and
        // an outage refuses the correction with nothing written.
        ChannelIntake intake = tx.execute(s -> intakes.findFirstByApplicationRef(reference).orElse(null));
        if (intake == null) {
            if (tx.execute(s -> applications.findByReference(reference).isEmpty())) {
                throw ApiException.notFound("No application: " + reference);
            }
            throw ApiException.notFound("Application " + reference + " did not come through a channel's intake");
        }
        ChannelIntakePolicy policy = policy(intake.getChannel());
        Map<String, Object> out = tx.execute(s -> {
            keyedLock.lock(DOC_TYPE_LOCK, reference);                  // first statement of the transaction
            LoanApplication app = applications.findByReference(reference)
                    .orElseThrow(() -> ApiException.notFound("No application: " + reference));
            ChannelIntake row = intakes.findFirstByApplicationRef(reference).orElseThrow(() -> ApiException.notFound(
                    "Application " + reference + " did not come through a channel's intake"));
            Document doc = documents.findById(documentId).orElse(null);
            if (doc == null || !app.getId().equals(doc.getApplicationId())) {
                throw ApiException.notFound("Application " + reference + " holds no document #" + documentId);
            }
            List<Map<String, Object>> docs = new ArrayList<>();
            Map<String, Object> entry = null;
            for (Map<String, Object> d : row.getDocuments() == null ? List.<Map<String, Object>>of() : row.getDocuments()) {
                Map<String, Object> copy = new LinkedHashMap<>(d);
                if (String.valueOf(documentId).equals(String.valueOf(d.get("documentId")))) entry = copy;
                docs.add(copy);
            }
            if (entry == null) {
                throw ApiException.notFound("Document #" + documentId + " was not delivered by the channel's intake");
            }
            String from = doc.getClassifiedType();
            if (type.equals(from)) {
                throw ApiException.conflict("DOCUMENT_TYPE_UNCHANGED: document #" + documentId + " is already " + type);
            }
            // The FIRST classification is kept, even when it was null (review fix a-r3-4: putIfAbsent treats a key held
            // with a null value as absent, so a second correction overwrote it with the first correction's type). The
            // documents column keeps a null value on its JSON round trip, so containsKey holds across reloads.
            if (!entry.containsKey("originalClassifiedType")) {
                entry.put("originalClassifiedType", entry.get("classifiedType"));
            }
            entry.put("classifiedType", type);
            entry.put("correctedType", type);
            entry.put("correctedBy", person);
            entry.put("correctedAt", Instant.now().toString());
            entry.put("correctionReason", why);
            row.setDocuments(docs);
            intakes.save(row);
            doc.setClassifiedType(type);
            documents.save(doc);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("documentId", documentId);
            d.put("from", from);
            d.put("to", type);
            d.put("declaredType", entry.get("declaredType"));
            d.put("originalClassifiedType", entry.get("originalClassifiedType"));
            d.put("reason", why);
            d.put("sourceChannel", row.getChannel());
            audit.human(person, "INTAKE_DOCUMENT_TYPE_CORRECTED", "Application", reference,
                    "%s corrected document #%d's type from %s to %s".formatted(person, documentId, from, type), d);
            Map<String, Object> o = new LinkedHashMap<>(entry);
            o.put("applicationRef", reference);
            return o;
        });
        LoanApplication app = tx.execute(s -> applications.findByReference(reference).orElseThrow());
        out.put("documentsVerdict", documentsVerdict(app, policy));
        return out;
    }

    /** The internal register (a person holding channel-intake-review). Names are read live, never stored. */
    public List<Map<String, Object>> register(String actor) {
        requireBankPerson(actor);
        List<ChannelIntake> rows = tx.execute(s -> intakes.findAllByOrderByIdDesc());
        List<Map<String, Object>> out = new ArrayList<>();
        Map<String, Map<String, Object>> cpCache = new LinkedHashMap<>();
        for (ChannelIntake r : rows == null ? List.<ChannelIntake>of() : rows) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("intakeId", r.getId());
            m.put("channel", r.getChannel());
            m.put("externalRef", r.getExternalRef());
            m.put("principal", r.getPrincipal());
            m.put("applicationRef", r.getApplicationRef());
            m.put("counterpartyRef", r.getCounterpartyRef());
            m.put("counterpartyId", r.getCounterpartyId());
            m.put("matchKind", r.getMatchKind());
            m.put("possibleDuplicates", r.getPossibleDuplicates());
            m.put("negativeCheckHit", r.isNegativeCheckHit());
            m.put("warnings", r.getWarnings());
            m.put("receivedAt", r.getReceivedAt() == null ? null : r.getReceivedAt().toString());
            LoanApplication app = tx.execute(s -> applications.findByReference(r.getApplicationRef()).orElse(null));
            // Each document's intake-time verdict (what the channel was told) beside its live state, from the same
            // integrity read the documents verdict counts, so the register, the card and the verdict agree.
            m.put("documents", withLiveVerdict(r.getDocuments(), app == null ? Map.of() : liveRefusals(app)));
            m.put("applicationStatus", app == null ? null : app.getStatus());
            Map<String, Object> cp;
            String cpReadFailure = null;
            try {
                cp = cpCache.containsKey(r.getCounterpartyRef()) ? cpCache.get(r.getCounterpartyRef())
                        : counterparties.counterparty(r.getCounterpartyRef());
                cpCache.put(r.getCounterpartyRef(), cp);
            } catch (RuntimeException e) {
                cp = null;
                cpReadFailure = e.getMessage();
            }
            if (cp != null) {
                m.put("counterpartyName", cp.get("legalName"));
                m.put("recordType", cp.get("recordType"));
                m.put("lifecycleStatus", cp.get("lifecycleStatus"));
                m.put("rmOfRecord", cp.get("rmId"));
                m.put("adoptedBy", cp.get("intakeAdoptedBy"));
                m.put("adoptedAt", cp.get("intakeAdoptedAt"));
                boolean channelProspect = cp.get("sourceChannel") != null && "PROSPECT".equals(cp.get("recordType"));
                m.put("adoptionState", !channelProspect ? "NOT_APPLICABLE"
                        : cp.get("intakeAdoptedBy") == null ? "AWAITING_ADOPTION" : "ADOPTED");
            } else {
                m.put("counterpartyName", null);
                m.put("adoptionState", "NOT_STATED");
                m.put("notStated", cpReadFailure == null ? "counterparty-service holds no " + r.getCounterpartyRef()
                        : cpReadFailure);
            }
            out.add(m);
        }
        return out;
    }

    /** The cross-channel duplicates of one application (bank persons; the channel is never told). */
    public Map<String, Object> duplicates(String reference, String actor) {
        requireBankPerson(actor);
        LoanApplication app = tx.execute(s -> applications.findByReference(reference).orElse(null));
        if (app == null) throw ApiException.notFound("No application: " + reference);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationRef", reference);
        out.put("sourceChannel", app.getSourceChannel());
        out.put("counterpartyRef", app.getCounterpartyRef());
        List<Map<String, Object>> d = tx.execute(s -> channels.crossChannelDuplicates(app).stream().map(this::dupView).toList());
        out.put("duplicates", d);
        out.put("duplicateCount", d == null ? 0 : d.size());
        return out;
    }

    private Map<String, Object> dupView(LoanApplication o) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("applicationRef", o.getReference());
        m.put("sourceChannel", o.getSourceChannel());
        m.put("status", o.getStatus());
        m.put("createdAt", o.getCreatedAt() == null ? null : o.getCreatedAt().toString());
        return m;
    }

    // ================================================================ views

    /**
     * What the channel may be told: refs, each document RECEIVED / NOT_ACCEPTED, and RECEIVED or INFORMATION_REQUIRED
     * with {@code documentsRequired} (document types) — computed from this service's own documents verdict.
     */
    Map<String, Object> channelView(ChannelIntake row, LoanApplication app, ChannelIntakePolicy policy) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("channel", row.getChannel());
        v.put("externalRef", row.getExternalRef());
        v.put("applicationRef", row.getApplicationRef());
        List<Map<String, Object>> docs = new ArrayList<>();
        for (Map<String, Object> d : row.getDocuments() == null ? List.<Map<String, Object>>of() : row.getDocuments()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("documentId", d.get("documentId"));
            m.put("declaredType", d.get("declaredType"));
            m.put("status", DOC_NOT_ACCEPTED.equals(d.get("verdict")) ? DOC_NOT_ACCEPTED : DOC_RECEIVED);
            docs.add(m);
        }
        v.put("documents", docs);
        if (app != null && WITHDRAWN.equals(app.getStatus())) {
            v.put("status", WITHDRAWN);
            v.put("documentsRequired", List.of());
        } else {
            Map<String, Object> verdict = app == null ? Map.of("missing", List.of()) : documentsVerdict(app, policy);
            @SuppressWarnings("unchecked")
            List<String> missing = (List<String>) verdict.get("missing");
            v.put("status", missing.isEmpty() ? RECEIVED : INFORMATION_REQUIRED);
            v.put("documentsRequired", missing);
        }
        v.put("receivedAt", row.getReceivedAt() == null ? null : row.getReceivedAt().toString());
        return v;
    }

    /**
     * Origination's own documents verdict. Owner decision 2026-12-22 (reverses review fix a-governance-2): a channel
     * document counts WITHOUT a person. A required type is met by any document of that type of record that the
     * integrity gate does not refuse; the type of record is the one the document was classified as on receipt (from the
     * channel's declared type, its name and its content), or the type a bank person corrected it to
     * ({@link #correctDocumentType}). {@code missing} names the required types not yet met — what the channel is told
     * (INFORMATION_REQUIRED with {@code documentsRequired}); {@code complete} (the H.7 {@code DOCUMENTS_COMPLETE}
     * precondition) is true exactly when it is empty. A document refused by the integrity gate never meets a type.
     * {@code needsReview} lists, for the bank only, the held documents the classifier flagged for a person's review: it
     * is shown, and it never blocks.
     */
    public Map<String, Object> documentsVerdict(LoanApplication app, ChannelIntakePolicy policy) {
        return documentsVerdict(app, policy, new LinkedHashMap<>());
    }

    /**
     * {@link #documentsVerdict(LoanApplication, ChannelIntakePolicy)}, also handing back in {@code refusals} what the
     * integrity gate answered for each held document (document id → its refusal, null when it is served): the very read
     * this verdict counted, so a document's live state shown beside the verdict can never disagree with it (review fix
     * a-r4-4).
     */
    private Map<String, Object> documentsVerdict(LoanApplication app, ChannelIntakePolicy policy,
                                                 Map<Long, String> refusals) {
        List<Document> held = tx.execute(s -> documents.findByApplicationId(app.getId()));
        Set<String> accepted = new LinkedHashSet<>();
        List<Long> needsReview = new ArrayList<>();
        for (Document d : held == null ? List.<Document>of() : held) {
            String refusal = refusalOf(d.getStoredDocId());
            refusals.put(d.getId(), refusal);
            if (refusal != null) continue;
            if (d.getClassifiedType() == null) continue;
            accepted.add(d.getClassifiedType());
            if (d.isNeedsReview()) needsReview.add(d.getId());
        }
        List<String> missing = new ArrayList<>();
        for (String req : policy.requiredDocuments()) if (!accepted.contains(req)) missing.add(req);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("requiredDocuments", policy.requiredDocuments());
        out.put("acceptedTypes", List.copyOf(accepted));
        out.put("missing", missing);
        out.put("complete", missing.isEmpty());
        out.put("needsReview", needsReview);
        out.put("basis", "CHANNEL_INTAKE_POLICY/" + policy.channel() + " requiredDocuments. Owner decision 2026-12-22:"
                + " a channel document counts without a person; each required type is met by a document of that type of"
                + " record (as classified on receipt, or as a bank person corrected it) that the integrity gate does not"
                + " refuse. complete: no required type is missing. needsReview is shown to the bank and never blocks");
        return out;
    }

    /**
     * What the integrity gate answers NOW for each document the application holds (document id → its refusal, null
     * when it is served): the loop {@link #documentsVerdict(LoanApplication, ChannelIntakePolicy, Map)} counts, for a
     * read that needs only the live state (the internal register).
     */
    private Map<Long, String> liveRefusals(LoanApplication app) {
        List<Document> held = tx.execute(s -> documents.findByApplicationId(app.getId()));
        Map<Long, String> refusals = new LinkedHashMap<>();
        for (Document d : held == null ? List.<Document>of() : held) refusals.put(d.getId(), refusalOf(d.getStoredDocId()));
        return refusals;
    }

    /**
     * Why the integrity gate refuses to serve a stored document (quarantined or rejected), or null when it is served —
     * the ONE test behind the verdict recorded at intake, the documents verdict and a document's live state.
     */
    private String refusalOf(Long storedDocId) {
        return storedDocId == null ? null : documentStore.notServedBecause(storedDocId);
    }

    /**
     * The intake's documents for the bank's verdict read (review fix a-r4-4). Each keeps {@code verdict}, what origination
     * recorded at intake and the channel was told (its receipt and status reads still answer that, byte-identical), and
     * gains {@code liveVerdict}: RECEIVED or NOT_ACCEPTED as the integrity gate answers NOW, from the same read the
     * documents verdict counted ({@code refusals}), with {@code liveRefusal} the gate's reason when it refuses. A person's
     * disposition moves it (a NOT_SCANNED quarantine ACCEPTED is served again; a document REJECTED on review is not). A
     * document the application no longer holds has no live state (null: Not stated). Copies: the stored row is untouched.
     */
    private static List<Map<String, Object>> withLiveVerdict(List<Map<String, Object>> stored, Map<Long, String> refusals) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> d : stored == null ? List.<Map<String, Object>>of() : stored) {
            Map<String, Object> m = new LinkedHashMap<>(d);
            Long id = d.get("documentId") instanceof Number n ? n.longValue() : null;
            boolean held = id != null && refusals.containsKey(id);
            String refusal = held ? refusals.get(id) : null;
            m.put("liveVerdict", !held ? null : refusal == null ? DOC_RECEIVED : DOC_NOT_ACCEPTED);
            m.put("liveRefusal", refusal);
            out.add(m);
        }
        return out;
    }

    private List<String> channelWarnings(ChannelIntake row) {
        long notAccepted = row.getDocuments() == null ? 0
                : row.getDocuments().stream().filter(d -> DOC_NOT_ACCEPTED.equals(d.get("verdict"))).count();
        return notAccepted == 0 ? List.of() : List.of(notAccepted + " document(s) could not be accepted; send them again");
    }

    // ================================================================ policy + callers

    /** The channel's policy, read STRICTLY and validated again: 502 unreadable, 409 absent / invalid. */
    public ChannelIntakePolicy policy(String channel) {
        ChannelIntakePolicy p = policyOrNull(channel);
        if (p == null) {
            throw ApiException.conflict("CHANNEL_INTAKE_NOT_CONFIGURED: no channel intake policy is held for channel '"
                    + channel + "'");
        }
        return p;
    }

    ChannelIntakePolicy policyOrNull(String channel) {
        List<MasterRecordDto> recs = masters.listActiveStrict(ChannelIntakePolicy.TYPE);   // 502 on an outage
        for (MasterRecordDto r : recs) {
            if (r.recordKey() == null || !r.recordKey().equals(channel)) continue;
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) continue;
            List<String> problems = ChannelIntakePolicy.problems(r.recordKey(), r.payload());
            if (!problems.isEmpty()) {
                throw ApiException.conflict("CHANNEL_INTAKE_POLICY_INVALID: the " + channel + " channel's policy does"
                        + " not pass its schema (" + String.join("; ", problems) + "); nothing is accepted on it");
            }
            return ChannelIntakePolicy.of(r.recordKey(), r.payload());
        }
        return null;
    }

    /** A channel acts only as a SERVICE principal: a person or an AI agent is 403 (people use the New-deal form). */
    private void requireServiceCaller(String principal, String what) {
        PrincipalKind kind = roles.principalKind(principal);
        if (kind == PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + principal + "' is a person: a person creates a deal with the"
                    + " New-deal form; a channel's API client may " + what);
        }
        if (kind != PrincipalKind.SERVICE) {
            throw ApiException.forbiddenAutonomy("'" + principal + "' is "
                    + (kind == null ? "a principal whose kind cannot be read" : "a " + kind + " principal")
                    + "; only a channel's API client may " + what);
        }
    }

    /**
     * H.7: the SERVICE principals that may read the documents verdict for a channel decision's readiness
     * ({@code helix.origination.intake.verdict-readers}, shipped {@code system.decision-service}). Every other caller is a
     * bank person holding channel-intake-review. The door is on {@code ApiClientScopes.INTERNAL_ONLY}, so no API client
     * reaches it through the gateway.
     */
    @org.springframework.beans.factory.annotation.Value("${helix.origination.intake.verdict-readers:system.decision-service}")
    private String verdictReaders = "system.decision-service";

    private void requireBankPersonOrVerdictReader(String actor) {
        if (!ActorIdentity.isAbsent(actor)) {
            String a = actor.strip().toLowerCase(Locale.ROOT);
            for (String r : (verdictReaders == null ? "" : verdictReaders).split(",")) {
                if (!r.isBlank() && r.strip().toLowerCase(Locale.ROOT).equals(a)
                        && PrincipalKind.byName(a) == PrincipalKind.SERVICE) {
                    return;
                }
            }
        }
        requireBankPerson(actor);
    }

    /** A bank person holding channel-intake-review (a SERVICE or AI principal is 403 before the gate). */
    public String requireBankPerson(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required");
        String a = actor.strip();
        PrincipalKind kind = roles.principalKind(a);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + a + "' is " + (kind == null ? "a principal whose kind cannot be read"
                    : "a " + kind + " principal") + ": the channel intake's internal reads are a bank person's");
        }
        roles.requireRecognised(a, ProtectedAction.CHANNEL_INTAKE_REVIEW);
        return a;
    }

    /** An upstream refusal mapped to text a channel may read (no customer, list or check is named). */
    private ApiException neutral(ChannelCounterpartyClient.Refused r) {
        if (r.status() == 400) {
            return ApiException.badRequest("The customer record was refused: " + safeFieldMessage(r.getMessage()));
        }
        if (r.status() == 409) {
            String m = r.getMessage() == null ? "" : r.getMessage();
            if (m.contains("INTAKE_COUNTERPARTY_AMBIGUOUS")) {
                return ApiException.conflict("INTAKE_COUNTERPARTY_AMBIGUOUS: the application cannot be received"
                        + " automatically; nothing was applied — the bank will contact the customer");
            }
            if (m.contains("INTAKE_COUNTERPARTY_CLOSED")) {
                // Owner decision 2026-12-22: the code is kept; the words name no list, no reason and no counterparty.
                return ApiException.conflict("INTAKE_COUNTERPARTY_CLOSED: the application cannot be received"
                        + " automatically; nothing was applied — the bank will contact the customer");
            }
            return ApiException.conflict("INTAKE_NOT_RECEIVED: the application could not be received just now; nothing"
                    + " was applied — deliver it again");
        }
        return new ApiException(HttpStatus.BAD_GATEWAY, "The application could not be received just now; nothing was"
                + " applied — deliver it again later");
    }

    /** A 400 from the customer door names a field (identifier format, a FIELD_POLICY form): kept, everything else dropped. */
    private static String safeFieldMessage(String m) {
        if (m == null) return "a field is invalid";
        String s = m.replaceFirst("^counterparty-service[^:]*:\\s*", "");
        if (s.length() > 300) s = s.substring(0, 300);
        return s;
    }

    // ================================================================ parsing

    private record Parsed(String ref, ApplicationIntake intake, List<byte[]> bytes) {
    }

    private Parsed parse(JsonNode body, String channel, ChannelIntakePolicy policy) {
        List<String> unknown = new ArrayList<>();
        body.fieldNames().forEachRemaining(f -> {
            if (!ENVELOPE_KEYS.contains(f)) unknown.add(f);
        });
        if (!unknown.isEmpty()) {
            throw ApiException.badRequest("unknown envelope field(s): " + String.join(", ", unknown)
                    + " (allowed: source, vendor, idempotencyKey, payloadVersion, payload)");
        }
        if (!SourceSystem.APPLICATION_INTAKE.name().equals(text(body.get("source")))) {
            throw ApiException.badRequest("source must be APPLICATION_INTAKE");
        }
        if (!ApplicationIntake.PAYLOAD_VERSION.equals(text(body.get("payloadVersion")))) {
            throw ApiException.badRequest("payloadVersion must be " + ApplicationIntake.PAYLOAD_VERSION);
        }
        String ref = body.get("idempotencyKey") == null || !body.get("idempotencyKey").isTextual() ? null
                : body.get("idempotencyKey").asText();
        if (ref == null || !REF.matcher(ref).matches()) {
            throw ApiException.badRequest("idempotencyKey must be the channel's application reference: 1-120 letters,"
                    + " digits or . _ ~ - (never truncated)");
        }
        JsonNode payload = body.get("payload");
        if (payload == null || !payload.isObject()) throw ApiException.badRequest("payload is required");
        ApplicationIntake in;
        try {
            in = strict.treeToValue(payload, ApplicationIntake.class);
        } catch (com.fasterxml.jackson.databind.exc.UnrecognizedPropertyException e) {
            throw ApiException.badRequest("unknown payload field '" + e.getPropertyName() + "'"
                    + (e.getPath().size() > 1 ? " in " + e.getPath().get(0).getFieldName() : "")
                    + ": the intake takes business fields only");
        } catch (Exception e) {
            throw ApiException.badRequest("the payload is not a " + ApplicationIntake.PAYLOAD_VERSION + " application: "
                    + firstLine(e.getMessage()));
        }
        Customer c = in.customer();
        if (c == null) throw ApiException.badRequest("payload.customer is required");
        require(c.legalName(), "customer.legalName");
        require(c.jurisdiction(), "customer.jurisdiction");
        require(c.segment(), "customer.segment");
        if (c.customerExternalRef() != null && !c.customerExternalRef().isBlank()
                && !REF.matcher(c.customerExternalRef().strip()).matches()) {
            throw ApiException.badRequest("customer.customerExternalRef must be 1-120 letters, digits or . _ ~ -");
        }
        require(in.facilityType(), "facilityType");
        require(in.currency(), "currency");
        if (in.requestedAmount() == null || !(in.requestedAmount() > 0) || in.requestedAmount().isInfinite()) {
            throw ApiException.badRequest("requestedAmount must be a positive amount");
        }
        if (in.tenorMonths() == null || in.tenorMonths() <= 0) throw ApiException.badRequest("tenorMonths must be positive");
        if (!in.currency().strip().matches("[A-Za-z]{3}")) throw ApiException.badRequest("currency must be a 3-letter code");
        if (in.collateralValue() != null && (in.collateralValue() < 0 || in.collateralValue().isInfinite())) {
            throw ApiException.badRequest("collateralValue must not be negative");
        }
        // Review fix (a-channelsecurity-5): the scheme tag selects governed behaviour (the automated scheme, the SCHEME
        // kill switch, scoped DOA levels, eligibility, workflow and template variants), so a channel sets only one its
        // policy lists; with none listed the bank assigns it.
        if (!policy.admitsScheme(in.scheme())) {
            throw ApiException.badRequest("scheme '" + in.scheme().strip() + "' is not a scheme this channel may set;"
                    + " the bank assigns the scheme");
        }
        // Code lists: the channel itself, and the facility type when the bank authored a FACILITY_TYPE list.
        channels.requireActiveChannel(channel);
        OriginationMasterClient.UnscopedCodes facilityTypes = masters.codeValueUnscopedStrict("FACILITY_TYPE");
        if (!facilityTypes.codes().isEmpty()) {
            // The list holds no Islamic value (the read withheld every one), so a type in it is conventional.
            if (facilityTypes.codes().stream().noneMatch(f -> f.equalsIgnoreCase(in.facilityType().strip()))) {
                throw ApiException.badRequest("facilityType '" + in.facilityType().strip()
                        + "' is not in the FACILITY_TYPE list");
            }
        } else if (facilityTypes.withheld() > 0) {
            // Review e-r2-3: an authored list a channel may take nothing from is not "no list authored" (fail closed).
            throw ApiException.badRequest("facilityType '" + in.facilityType().strip() + "' is not in the FACILITY_TYPE"
                    + " list: every value the bank authored is scoped to jurisdictions or an Islamic contract, and a"
                    + " channel's intake takes none of them");
        } else {
            // Review e-r2-3: with no list authored, an Islamic type is still refused (classified strictly: 502 when the
            // vocabulary cannot be read). A channel's intake takes only unscoped values, and an Islamic one is always
            // scoped to its jurisdictions (ISLAMIC_TYPE_UNSCOPED), so no scope a channel reads admits it.
            com.helix.common.facility.IslamicContract islamic =
                    masters.islamicContractStrict(in.facilityType().strip());
            if (islamic != null) {
                throw ApiException.badRequest("facilityType '" + in.facilityType().strip() + "' is an Islamic contract ("
                        + islamic + "): a channel's intake takes only the unscoped FACILITY_TYPE values, and an Islamic"
                        + " value is always scoped to its jurisdictions");
            }
        }
        // Documents within the policy's caps.
        List<IntakeDocument> docs = in.documents() == null ? List.of() : in.documents();
        if (docs.size() > policy.maxDocuments()) {
            throw ApiException.badRequest("at most " + policy.maxDocuments() + " document(s) per intake (sent " + docs.size() + ")");
        }
        Set<String> types = new LinkedHashSet<>(Arrays.stream(Enums.DocumentType.values()).map(Enum::name).toList());
        List<byte[]> bytes = new ArrayList<>();
        for (int i = 0; i < docs.size(); i++) {
            IntakeDocument d = docs.get(i);
            String at = "documents[" + i + "]";
            if (d == null) throw ApiException.badRequest(at + " is empty");
            require(d.fileName(), at + ".fileName");
            if (d.fileName().strip().length() > 200) throw ApiException.badRequest(at + ".fileName must be at most 200 characters");
            if (d.declaredType() != null && !d.declaredType().isBlank()
                    && !types.contains(d.declaredType().strip().toUpperCase(Locale.ROOT))) {
                throw ApiException.badRequest(at + ".declaredType '" + d.declaredType() + "' is not a document type");
            }
            require(d.contentBase64(), at + ".contentBase64");
            byte[] b;
            try {
                b = Base64.getDecoder().decode(d.contentBase64().strip());
            } catch (IllegalArgumentException e) {
                throw ApiException.badRequest(at + ".contentBase64 is not base64");
            }
            if (b.length == 0) throw ApiException.badRequest(at + " is empty");
            if (b.length > policy.maxDocumentBytes()) {
                throw ApiException.badRequest(at + " is " + b.length + " bytes; the channel's cap is "
                        + policy.maxDocumentBytes());
            }
            bytes.add(b);
        }
        // FIELD_POLICY: the application form and the customer form, on EVERY intake, matched or not.
        com.helix.common.fieldpolicy.FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp != null) {
            Map<String, Object> submitted = new LinkedHashMap<>();
            submitted.put("facilityType", in.facilityType());
            submitted.put("requestedAmount", in.requestedAmount());
            submitted.put("currency", in.currency());
            submitted.put("tenorMonths", in.tenorMonths());
            submitted.put("purpose", in.purpose());
            submitted.put("collateralType", in.collateralType());
            submitted.put("collateralValue", in.collateralValue());
            submitted.put("secured", Boolean.TRUE.equals(in.secured()));
            fp.enforce("ORIGINATION_APPLICATION", submitted);
            fp.enforceRecord("COUNTERPARTY_ONBOARDING", c);
        }
        return new Parsed(ref, in, bytes);
    }

    private static void require(String v, String field) {
        if (v == null || v.isBlank()) throw ApiException.badRequest(field + " is required");
    }

    private static String text(JsonNode n) {
        return n == null || !n.isTextual() || n.asText().isBlank() ? null : n.asText().strip();
    }

    private static String firstLine(String m) {
        if (m == null) return "unreadable";
        String s = m.split("\\R", 2)[0];
        int at = s.indexOf(" at [Source");
        if (at > 0) s = s.substring(0, at);
        return s.length() > 200 ? s.substring(0, 200) : s;
    }

    /** A stable byte form of the payload (keys sorted), so a re-serialised identical payload hashes the same. */
    private byte[] canonicalBytes(JsonNode payload) {
        try {
            ObjectMapper sorted = JsonMapper.builder()
                    .enable(com.fasterxml.jackson.databind.SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS).build();
            Object tree = sorted.treeToValue(payload, Object.class);
            return sorted.writeValueAsBytes(tree);
        } catch (Exception e) {
            return String.valueOf(payload).getBytes(StandardCharsets.UTF_8);
        }
    }

    static String sha256(byte[] b) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
