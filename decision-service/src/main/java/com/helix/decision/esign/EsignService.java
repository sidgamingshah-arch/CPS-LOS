package com.helix.decision.esign;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.dms.esign.EsignContract;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.IngestionRecord;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.entity.DocumentExecution;
import com.helix.decision.entity.EsignRequest;
import com.helix.decision.entity.EsignStep;
import com.helix.decision.entity.GeneratedDocument;
import com.helix.decision.entity.Signatory;
import com.helix.decision.repo.DocumentExecutionRepository;
import com.helix.decision.repo.EsignRequestRepository;
import com.helix.decision.repo.EsignStepRepository;
import com.helix.decision.repo.GeneratedDocumentRepository;
import com.helix.decision.repo.SignatoryRepository;
import com.helix.decision.service.PersonGate;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * U4 lane b: the e-sign adapter. A signing request is a named person's act ({@code esign-request}) on a CONFIRMED or
 * ISSUED generated document, through an approved {@code ESIGN_PROVIDER} whose exact host is on the ESIGN egress channel
 * (two keys; each refusal is a 409 and an audit event, before a byte leaves). Shipped OFF: {@code ESIGN_POLICY/DEFAULT}
 * is disabled until the bank's legal review.
 *
 * <h2>What is signed</h2>
 * The confirmed document's stored html as UTF-8 bytes, pinned by sha256 and stored as the DMS signing copy
 * ({@code EsignSource}). The signed artefact is a NEW stored document ({@code EsignSigned}) with its own sha256; the
 * {@code GeneratedDocument}, the signing copy, the execution row and its signatories never change.
 *
 * <h2>No national identifier</h2>
 * Helix never sends, receives, stores, logs or audits a signer's national ID number. A signatory name holding a run of
 * 12 or more digits is not sent; a provider answer holding one is refused BEFORE a byte of it is kept (the ONE read of
 * an answer before it is stored — a byte scan that keeps and parses nothing, a deliberate deviation from E1's "store,
 * then parse", because storing the identifier would itself breach the rule). Every other answer is stored as DMS
 * evidence ({@code EsignEvidence}) and checked for quarantine before it is parsed against a closed schema.
 *
 * <h2>Transactions</h2>
 * No HTTP call is made with a transaction open. Every write transaction takes ONE {@link KeyedLock#lockAll} of an
 * e-sign key with the document's {@code generated-document} key as its first statement, so a request, a landing and
 * {@code DocGenService.withdraw} serialise on the document.
 */
@Service
public class EsignService {

    private static final Logger log = LoggerFactory.getLogger(EsignService.class);

    public static final String DOCUMENT_LOCK = KeyedLock.register("esign-document");
    public static final String REQUEST_LOCK = KeyedLock.register("esign-request");
    /** DocGenService's namespace: registering again is idempotent; this class never reaches into DocGenService. */
    static final String GENERATED_LOCK = KeyedLock.register("generated-document");

    public static final String PRINCIPAL = "system.esign-adapter";
    static final String SUBJECT = "EsignRequest";
    static final String KIND = "ESIGN";

    // request states
    public static final String PENDING_SEND = "PENDING_SEND";
    public static final String SEND_FAILED = "SEND_FAILED";
    public static final String ACCEPTED = "ACCEPTED";
    public static final String ARTEFACT_QUARANTINED = "ARTEFACT_QUARANTINED";
    public static final String COMPLETED = "COMPLETED";
    public static final String REJECTED = "REJECTED";
    public static final String FAILED = "FAILED";
    public static final String DECLINED = "DECLINED";
    public static final String EXPIRED = "EXPIRED";
    public static final String FROZEN = "FROZEN";
    public static final String SOURCE_WITHDRAWN = "SOURCE_WITHDRAWN";
    public static final String CANCELLED = "CANCELLED";

    /** A request in one of these states holds its document's open slot. */
    public static final Set<String> OPEN = Set.of(PENDING_SEND, SEND_FAILED, ACCEPTED, ARTEFACT_QUARANTINED);

    private final EsignRegistry registry;
    private final EsignProviderHttp http;
    private final EsignRequestRepository requests;
    private final EsignStepRepository steps;
    private final GeneratedDocumentRepository docs;
    private final DocumentExecutionRepository executions;
    private final SignatoryRepository signatories;
    private final DocumentStoreService dms;
    private final IngestionGuard guard;
    private final LlmEgressPolicy egress;
    private final ActorDirectory roles;
    private final PersonGate persons;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final ObjectMapper json;
    private final ObjectMapper strict;
    private final long sendInDoubtSeconds;

    public EsignService(EsignRegistry registry, EsignProviderHttp http, EsignRequestRepository requests,
                        EsignStepRepository steps, GeneratedDocumentRepository docs,
                        DocumentExecutionRepository executions, SignatoryRepository signatories,
                        DocumentStoreService dms, IngestionGuard guard, LlmEgressPolicy egress, ActorDirectory roles,
                        PersonGate persons, AuditService audit, KeyedLock keyedLock, PlatformTransactionManager txm,
                        ObjectMapper json,
                        @Value("${helix.esign.send-in-doubt-seconds:120}") long sendInDoubtSeconds) {
        this.registry = registry;
        this.http = http;
        this.requests = requests;
        this.steps = steps;
        this.docs = docs;
        this.executions = executions;
        this.signatories = signatories;
        this.dms = dms;
        this.guard = guard;
        this.egress = egress;
        this.roles = roles;
        this.persons = persons;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
        this.json = json;
        this.strict = json.copy().enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION);
        this.sendInDoubtSeconds = sendInDoubtSeconds;
    }

    // ================================================================ the request

    /** The closed request body. */
    public record RequestBody(String executionRef, Long executionDocumentId, String providerCode, String method) {
    }

    public Map<String, Object> request(RequestBody body, String actor) {
        String who = person(actor, "sending a document for e-sign");
        if (body == null || blank(body.executionRef()) || body.executionDocumentId() == null
                || blank(body.providerCode()) || blank(body.method())) {
            throw ApiException.badRequest("executionRef, executionDocumentId, providerCode and method are required");
        }
        // the two typed values are checked against their closed shapes BEFORE anything is audited or quoted, so a
        // value the caller typed (an identifier, a name) never reaches the trail or a refusal
        String code = body.providerCode().strip();
        if (!com.helix.common.dms.esign.EsignProviderPolicy.CODE.matcher(code).matches() || EsignContract.identifierRun(code)) {
            throw ApiException.badRequest("providerCode is not a provider code (3 to 32 upper-case letters, digits and "
                    + "underscores, starting with a letter); nothing was sent");
        }
        String method = body.method().strip();
        if (!in(EsignContract.METHODS, method)) {
            throw ApiException.badRequest("method is not one of " + EsignContract.METHODS + "; nothing was sent");
        }
        EsignRegistry.Policy policy = enabledPolicy(null, who);
        EsignRegistry.Provider provider = callableProvider(code, null, who);
        if (!policy.list("methods").contains(method) || !provider.list("methods").contains(method)) {
            throw refused(null, "ESIGN_METHOD_NOT_ALLOWED", "ESIGN_METHOD_NOT_ALLOWED: method '" + method + "' is not allowed by both the "
                    + "e-sign policy (" + policy.list("methods") + ") and provider " + provider.code() + " ("
                    + provider.list("methods") + "); nothing was sent", who, provider.code(), HttpStatus.CONFLICT);
        }
        // the source, as a scalar, before the transaction: the lock below is keyed by the generated document id
        String execRef = body.executionRef().strip();
        DocumentExecution ex = execution(execRef, body.executionDocumentId());
        final String docRef = ex.getDocRef();
        final Long genId = generatedId(docRef);
        final long maxSigners = policy.number("maxSigners");
        final List<String> templates = policy.list("templates");

        record Created(EsignRequest row, byte[] bytes, String quarantine) { }
        Created c;
        try {
            c = tx.execute(s -> {
                keyedLock.lockAll(List.of(new KeyedLock.Key(DOCUMENT_LOCK, genId), new KeyedLock.Key(GENERATED_LOCK, genId)));
                DocumentExecution again = executions.findById(ex.getId()).orElse(null);
                if (again == null || !Objects.equals(again.getDocRef(), docRef) || !execRef.equals(again.getExecRef())) {
                    throw ApiException.conflict("ESIGN_SOURCE_MOVED: execution document " + ex.getId() + " no longer "
                            + "names generated document " + genId + "; nothing was written and nothing was sent");
                }
                GeneratedDocument d = docs.findById(genId).orElseThrow(() -> notGenerated(docRef));
                if (!"CONFIRMED".equals(d.getStatus()) && !"ISSUED".equals(d.getStatus())) {
                    throw ApiException.conflict("ESIGN_SOURCE_NOT_CONFIRMED: generated document " + genId + " is "
                            + d.getStatus() + "; only a CONFIRMED or ISSUED document is sent for e-sign");
                }
                if (!in(templates, d.getTemplateKey())) {
                    throw ApiException.conflict("ESIGN_TEMPLATE_NOT_ELIGIBLE: template " + d.getTemplateKey()
                            + " is not listed by the e-sign policy; nothing was sent");
                }
                List<Signatory> signers = signatories.findByDocumentIdOrderByIdAsc(ex.getId());
                if (signers.isEmpty()) {
                    throw ApiException.conflict("ESIGN_NO_SIGNATORIES: execution document " + ex.getId() + " names no "
                            + "signatory; add them on the execution package first");
                }
                if (signers.size() > maxSigners) {
                    throw ApiException.conflict("ESIGN_TOO_MANY_SIGNATORIES: execution document " + ex.getId()
                            + " names " + signers.size() + " signatories; the e-sign policy allows at most " + maxSigners);
                }
                for (Signatory sg : signers) {
                    if (!"PENDING".equals(sg.getStatus())) {
                        throw ApiException.conflict("ESIGN_SIGNATORY_ALREADY_SIGNED: signatory " + sg.getId() + " is "
                                + sg.getStatus() + "; only an unsigned set of signatories is sent");
                    }
                    if (EsignContract.identifierRun(sg.getSignatoryName())) {
                        throw ApiException.conflict("ESIGN_SIGNATORY_NAME_NOT_SENDABLE: the name of signatory "
                                + sg.getId() + " holds a run of 12 or more digits, which is never sent to a provider; "
                                + "correct the signatory and try again");
                    }
                    if (!in(EsignContract.SIDES, sg.getSide())) {
                        throw ApiException.conflict("ESIGN_SIGNATORY_SIDE_UNKNOWN: signatory " + sg.getId()
                                + " has no INTERNAL / CUSTOMER side");
                    }
                }
                EsignRequest open = requests.findByOpenDocumentKey(String.valueOf(genId)).orElse(null);
                if (open != null) throw requestOpen(genId, open);
                for (EsignRequest prior : requests.findByGeneratedDocumentIdOrderByIdAsc(genId)) {
                    if (COMPLETED.equals(prior.getStatus())) {
                        throw ApiException.conflict("ESIGN_ALREADY_SIGNED: generated document " + genId + " was "
                                + "signed under request " + prior.getRequestRef() + "; it is not sent again");
                    }
                }
                byte[] bytes = d.getHtml().getBytes(StandardCharsets.UTF_8);
                List<Long> ids = new ArrayList<>();
                for (Signatory sg : signers) ids.add(sg.getId());
                EsignRequest r = new EsignRequest();
                r.setGeneratedDocumentId(genId);
                r.setExecutionDocumentId(ex.getId());
                r.setExecutionRef(execRef);
                r.setTemplateCode(d.getTemplateKey());
                r.setSourceSha256(sha256Hex(bytes));
                r.setSignerIds(write(ids));
                r.setSignersSha256(signersSha(canonical(signers, method)));
                r.setMethod(method);
                r.setProviderCode(provider.code());
                r.setProviderVersion(provider.version());
                r.setPolicyVersion(policy.version());
                r.setStatus(PENDING_SEND);
                r.setOpenDocumentKey(String.valueOf(genId));
                r.setAttempts(1);
                r.setRequestedBy(who);
                r.setRequestedAt(Instant.now());
                r.setClaimedAt(Instant.now());
                EsignRequest saved = requests.saveAndFlush(r);
                saved.setRequestRef(String.valueOf(saved.getId()));
                StoredDocument copy = dms.store("EsignSource", saved.getRequestRef(),
                        safeName(docRef) + "-signing-copy.html", "text/html; charset=utf-8", bytes, who);
                saved.setSourceDocumentId(copy.getId());
                String q = dms.notServedBecause(copy.getId());
                if (q != null) {
                    saved.setStatus(FROZEN);
                    saved.setOpenDocumentKey(null);
                    saved.setStatusReason("ESIGN_SOURCE_QUARANTINED: the signing copy (document " + copy.getId()
                            + ") was quarantined by the document integrity check; nothing was sent");
                    step(saved, "SEND", "ESIGN_SOURCE_QUARANTINED", null, null, copy.getId(), who,
                            saved.getStatusReason());
                } else {
                    step(saved, "SEND", "CLAIMED", null, null, copy.getId(), who, "the request was recorded and "
                            + "its signing copy stored; the send follows");
                }
                requests.saveAndFlush(saved);
                audit.human(who, "ESIGN_REQUESTED", SUBJECT, saved.getRequestRef(), "Requested e-sign of generated "
                        + "document " + genId + " through provider " + provider.code(), detail(saved));
                return new Created(saved, bytes, q == null ? null : saved.getStatusReason());
            });
        } catch (DataIntegrityViolationException e) {
            throw ApiException.conflict("ESIGN_REQUEST_OPEN: generated document " + genId + " already has an open "
                    + "e-sign request; nothing was sent");
        }
        if (c.quarantine() != null) {
            throw ApiException.conflict(c.quarantine() + " (request " + c.row().getRequestRef() + ", FROZEN)");
        }
        return send(c.row(), provider, c.bytes(), policy, who);
    }

    /** Re-send a SEND_FAILED request, or a PENDING_SEND one whose send is in doubt, under the same Idempotency-Key. */
    public Map<String, Object> resend(String ref, String actor) {
        String who = person(actor, "re-sending an e-sign request");
        EsignRequest r = request(ref);
        boolean inDoubt = PENDING_SEND.equals(r.getStatus()) && r.getClaimedAt() != null
                && r.getClaimedAt().isBefore(Instant.now().minusSeconds(sendInDoubtSeconds));
        if (!SEND_FAILED.equals(r.getStatus()) && !inDoubt) {
            throw ApiException.conflict((PENDING_SEND.equals(r.getStatus()) ? "ESIGN_SEND_IN_PROGRESS" : "ESIGN_NOT_RESENDABLE")
                    + ": request " + ref + " is " + r.getStatus() + "; only a SEND_FAILED request (or a send in "
                    + "doubt for " + sendInDoubtSeconds + " s) is re-sent; nothing was sent");
        }
        EsignRegistry.Policy policy;
        EsignRegistry.Provider provider;
        try {
            policy = enabledPolicy(ref, who);
            provider = callableProvider(r.getProviderCode(), ref, who);
            if (!policy.list("methods").contains(r.getMethod()) || !provider.list("methods").contains(r.getMethod())) {
                throw ApiException.conflict("ESIGN_METHOD_NOT_ALLOWED: method " + r.getMethod() + " is no longer "
                        + "allowed by both the policy and the provider");
            }
            if (!in(policy.list("templates"), r.getTemplateCode())) {
                throw ApiException.conflict("ESIGN_TEMPLATE_NOT_ELIGIBLE: template " + r.getTemplateCode()
                        + " is no longer listed by the e-sign policy");
            }
            // the signatory reads of the request, again: every pinned signatory still unsigned and still the pinned one
            List<Signatory> now = pinnedSigners(r);
            for (Signatory sg : now) {
                if (!"PENDING".equals(sg.getStatus())) {
                    throw ApiException.conflict("ESIGN_SIGNATORY_ALREADY_SIGNED: signatory " + sg.getId() + " is "
                            + sg.getStatus() + "; only an unsigned set of signatories is sent");
                }
                if (EsignContract.identifierRun(sg.getSignatoryName())) {
                    throw ApiException.conflict("ESIGN_SIGNATORY_NAME_NOT_SENDABLE: the name of signatory " + sg.getId()
                            + " holds a run of 12 or more digits, which is never sent to a provider");
                }
            }
            if (!signersSha(canonical(now, r.getMethod())).equals(r.getSignersSha256())) {
                throw ApiException.conflict("ESIGN_SIGNERS_MOVED: a pinned signatory's name or side is not the one "
                        + "the request pinned; cancel this request and request e-sign again");
            }
        } catch (ApiException e) {
            if (!e.getStatus().is4xxClientError()) throw e;
            String m = e.getMessage() + ". Request " + ref + " was not re-sent and nothing was sent";
            audit.human(who, "ESIGN_RESEND_REFUSED", SUBJECT, ref, cut(m, 1000), detail(r));
            throw new ApiException(e.getStatus(), m);
        }
        final Long genId = r.getGeneratedDocumentId();
        final long maxAttempts = policy.number("maxAttempts");
        // the stored signing copy, read before the claim with no transaction open
        byte[] copyBytes = null;
        String copyProblem;
        try {
            copyBytes = dms.retrieveInternal(r.getSourceDocumentId()).content();
            copyProblem = sha256Hex(copyBytes).equals(r.getSourceSha256()) ? null
                    : "the stored signing copy (document " + r.getSourceDocumentId() + ") no longer matches its pin";
        } catch (ApiException e) {
            if (!e.getStatus().is4xxClientError()) throw e;
            copyProblem = "the stored signing copy (document " + r.getSourceDocumentId() + ") is not served: "
                    + e.getMessage();
        }
        final String copyRefusal = copyProblem;
        record Claim(EsignRequest row, String refusal, HttpStatus status) { }
        Claim claim = tx.execute(s -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, ref), new KeyedLock.Key(GENERATED_LOCK, genId)));
            EsignRequest live = requests.findById(r.getId()).orElseThrow();
            boolean doubt = PENDING_SEND.equals(live.getStatus()) && live.getClaimedAt() != null
                    && live.getClaimedAt().isBefore(Instant.now().minusSeconds(sendInDoubtSeconds));
            if (!SEND_FAILED.equals(live.getStatus()) && !doubt) {
                return new Claim(live, "ESIGN_SEND_IN_PROGRESS: request " + ref + " is " + live.getStatus()
                        + " (another send claimed it); nothing was sent", HttpStatus.CONFLICT);
            }
            if (live.getAttempts() >= maxAttempts) {
                terminal(live, FAILED, "ESIGN_ATTEMPTS_EXHAUSTED: " + live.getAttempts() + " attempts were made, the "
                        + "policy's maximum; the provider's outcome is not known", "RESEND", who);
                return new Claim(live, live.getStatusReason() + "; nothing was sent", HttpStatus.CONFLICT);
            }
            GeneratedDocument d = docs.findById(genId).orElse(null);
            String moved = sourceMoved(live, d);
            if (moved != null) {
                audit.human(who, "ESIGN_RESEND_REFUSED", SUBJECT, ref, cut(moved, 1000), detail(live));
                return new Claim(live, live.getStatusReason() + "; nothing was sent", HttpStatus.CONFLICT);
            }
            if (copyRefusal != null) {
                terminal(live, FROZEN, "ESIGN_SOURCE_MOVED: " + copyRefusal + "; nothing lands", "SOURCE", who);
                audit.human(who, "ESIGN_RESEND_REFUSED", SUBJECT, ref, cut(live.getStatusReason(), 1000), detail(live));
                return new Claim(live, live.getStatusReason() + "; nothing was sent", HttpStatus.CONFLICT);
            }
            live.setStatus(PENDING_SEND);
            live.setClaimedAt(Instant.now());
            live.setAttempts(live.getAttempts() + 1);
            requests.save(live);
            step(live, "RESEND", "CLAIMED", null, null, null, who, "re-send claimed (attempt " + live.getAttempts() + ")");
            audit.human(who, "ESIGN_RESENT", SUBJECT, ref, "Re-sent e-sign request " + ref + " (attempt "
                    + live.getAttempts() + ")", detail(live));
            return new Claim(live, null, null);
        });
        if (claim.refusal() != null) throw new ApiException(claim.status(), claim.refusal());
        return send(claim.row(), provider, copyBytes, policy, who);
    }

    /** Post the signing request outside any transaction, then mark the answer. */
    private Map<String, Object> send(EsignRequest r, EsignRegistry.Provider provider, byte[] bytes,
                                     EsignRegistry.Policy policy, String who) {
        List<Signatory> signers = pinnedSigners(r);
        List<Map<String, Object>> sl = new ArrayList<>();
        int seq = 1;
        for (Signatory sg : signers) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("seq", seq++);
            m.put("name", sg.getSignatoryName().strip());
            m.put("side", sg.getSide());
            m.put("method", r.getMethod());
            sl.add(m);
        }
        Map<String, Object> doc = new LinkedHashMap<>();
        doc.put("filename", "document-" + r.getGeneratedDocumentId() + ".html");
        doc.put("contentType", "text/html; charset=utf-8");
        doc.put("sha256", EsignContract.base64(sha256(bytes)));
        doc.put("bytesBase64", Base64.getEncoder().encodeToString(bytes));
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("contract", EsignContract.CONTRACT);
        body.put("requestRef", r.getRequestRef());
        body.put("document", doc);
        body.put("signers", sl);
        body.put("licenceReference", provider.licenceReference());
        Exchange ex = exchange(() -> http.post(trimSlash(provider.baseUrl()) + "/envelopes", json.writeValueAsBytes(body),
                r.getRequestRef(), policy.number("maxAnswerBytes")), r, "SEND", true);
        final long maxAttempts = policy.number("maxAttempts");
        return tx.execute(s -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, r.getRequestRef()),
                    new KeyedLock.Key(GENERATED_LOCK, r.getGeneratedDocumentId())));
            EsignRequest live = requests.findById(r.getId()).orElseThrow();
            if (!PENDING_SEND.equals(live.getStatus())) {
                String env = ex.answer() == null ? null : text(ex.answer().get("envelopeRef"));
                step(live, "SEND", "ALREADY_DECIDED", ex.status(), ex.answerSha(), ex.evidenceId(), PRINCIPAL,
                        "the request became " + live.getStatus() + " while the send was in flight; the answer was "
                                + "recorded and not applied" + (EsignContract.reference(env)
                                ? "; it named provider envelope " + env : ""));
                return view(live);
            }
            if (ex.evidenceId() != null) live.setLastEvidenceDocumentId(ex.evidenceId());
            String failure = ex.failure();
            JsonNode a = ex.answer();
            if (ex.status() != null && ex.status() >= 400 && ex.status() < 500
                    && !in(Set.of("ANSWER_REFUSED", "ANSWER_QUARANTINED", "ANSWER_OVER_CAP"), ex.outcome())) {
                terminal(live, REJECTED, "ESIGN_REJECTED: the provider refused the request (HTTP " + ex.status() + ")",
                        "SEND", PRINCIPAL);
                lastStep(live, ex);
                audit.system(PRINCIPAL, "ESIGN_REJECTED", SUBJECT, live.getRequestRef(), live.getStatusReason(), detail(live));
                return view(live);
            }
            if (failure == null && (ex.status() < 200 || ex.status() >= 300)) {
                failure = "ESIGN_SEND_UNANSWERED: the provider answered HTTP " + ex.status();
            }
            if (failure == null) failure = sendAnswerProblem(a, live);
            if (failure != null) {
                if (live.getAttempts() >= maxAttempts) {
                    terminal(live, FAILED, "ESIGN_ATTEMPTS_EXHAUSTED: " + failure + "; " + live.getAttempts()
                            + " attempts were made, the policy's maximum; the provider's outcome is not known",
                            "SEND", PRINCIPAL);
                } else {
                    live.setStatus(SEND_FAILED);
                    live.setStatusReason(cut(failure, 2000));
                }
                requests.save(live);
                step(live, "SEND", ex.outcome() == null ? "SEND_FAILED" : ex.outcome(), ex.status(), ex.answerSha(),
                        ex.evidenceId(), PRINCIPAL, failure);
                audit.system(PRINCIPAL, "ESIGN_SEND_FAILED", SUBJECT, live.getRequestRef(), cut(failure, 1000), detail(live));
                return view(live);
            }
            String status = a.get("status").asText();
            if ("REJECTED".equals(status)) {
                terminal(live, REJECTED, "ESIGN_REJECTED: the provider rejected the request", "SEND", PRINCIPAL);
                lastStep(live, ex);
                audit.system(PRINCIPAL, "ESIGN_REJECTED", SUBJECT, live.getRequestRef(), live.getStatusReason(), detail(live));
                return view(live);
            }
            live.setStatus(ACCEPTED);
            live.setStatusReason(null);
            live.setEnvelopeRef(a.get("envelopeRef").asText());
            live.setSentAt(Instant.now());
            requests.save(live);
            step(live, "SEND", "ACCEPTED", ex.status(), ex.answerSha(), ex.evidenceId(), PRINCIPAL,
                    "the provider accepted the request as envelope " + live.getEnvelopeRef());
            audit.system(PRINCIPAL, "ESIGN_SENT", SUBJECT, live.getRequestRef(), "The provider accepted e-sign request "
                    + live.getRequestRef(), detail(live));
            return view(live);
        });
    }

    private void lastStep(EsignRequest live, Exchange ex) {
        step(live, "SEND", live.getStatus(), ex.status(), ex.answerSha(), ex.evidenceId(), PRINCIPAL, live.getStatusReason());
    }

    private String sendAnswerProblem(JsonNode a, EsignRequest r) {
        String p = closed(a, EsignContract.SEND_ANSWER_KEYS, Set.of("contract", "requestRef", "status"));
        if (p != null) return "ESIGN_ANSWER_INVALID: " + p;
        if (!EsignContract.CONTRACT.equals(a.get("contract").asText(null))) return "ESIGN_ANSWER_INVALID: another contract";
        if (!r.getRequestRef().equals(text(a.get("requestRef")))) return "ESIGN_ANSWER_INVALID: the answer names another request";
        String st = text(a.get("status"));
        if (!"ACCEPTED".equals(st) && !"REJECTED".equals(st)) return "ESIGN_ANSWER_INVALID: status is not ACCEPTED or REJECTED";
        if ("ACCEPTED".equals(st) && !EsignContract.reference(text(a.get("envelopeRef")))) {
            return "ESIGN_ANSWER_INVALID: the provider accepted the request without a usable envelope reference";
        }
        if (a.has("reason") && !a.get("reason").isTextual()) return "ESIGN_ANSWER_INVALID: reason is not text";
        return null;
    }

    /**
     * The cancel's mark: PROVIDER_TOLD only for a 2xx answer of the closed cancel shape; a 4xx is PROVIDER_REFUSED, a
     * failed exchange keeps its outcome, a 5xx is PROVIDER_NOT_TOLD, another 2xx shape ANSWER_INVALID. A note is a code
     * and a sentence, never the answer body.
     */
    private String[] cancelOutcome(Exchange ex, EsignRequest r) {
        Integer st = ex.status();
        if (st != null && st >= 400 && st < 500
                && !in(Set.of("ANSWER_REFUSED", "ANSWER_QUARANTINED", "ANSWER_OVER_CAP"), ex.outcome())) {
            return new String[]{"PROVIDER_REFUSED", "the provider refused the cancel (HTTP " + st + "); the envelope may "
                    + "still be open at the provider"};
        }
        if (ex.failure() != null) {
            return new String[]{ex.outcome() != null ? ex.outcome() : "PROVIDER_NOT_TOLD", ex.failure()};
        }
        if (st == null || st < 200 || st >= 300) {
            return new String[]{"PROVIDER_NOT_TOLD", "the provider answered HTTP " + st + "; the envelope may still be "
                    + "open at the provider"};
        }
        String problem = cancelAnswerProblem(ex.answer(), r);
        if (problem != null) return new String[]{"ANSWER_INVALID", problem};
        return new String[]{"PROVIDER_TOLD", "the provider was told of the cancel"};
    }

    private String cancelAnswerProblem(JsonNode a, EsignRequest r) {
        String p = closed(a, EsignContract.CANCEL_ANSWER_KEYS, EsignContract.CANCEL_ANSWER_KEYS);
        if (p != null) return "ESIGN_ANSWER_INVALID: the cancel answer " + p;
        if (!EsignContract.CONTRACT.equals(a.get("contract").asText(null))) return "ESIGN_ANSWER_INVALID: another contract";
        if (!r.getRequestRef().equals(text(a.get("requestRef")))) return "ESIGN_ANSWER_INVALID: the answer names another request";
        if (!Objects.equals(r.getEnvelopeRef(), text(a.get("envelopeRef")))) {
            return "ESIGN_ANSWER_INVALID: the answer names another envelope";
        }
        if (!"CANCELLED".equals(text(a.get("status")))) return "ESIGN_ANSWER_INVALID: the cancel answer's status is not CANCELLED";
        return null;
    }

    private boolean providerTold(EsignRequest r) {
        for (EsignStep st : steps.findByRequestKindAndRequestIdOrderBySeqAsc(KIND, r.getId())) {
            if ("CANCEL".equals(st.getKind()) && "PROVIDER_TOLD".equals(st.getOutcome())) return true;
        }
        return false;
    }

    // ================================================================ refresh and landing

    /** A person's refresh of an ACCEPTED, ARTEFACT_QUARANTINED or COMPLETED request. */
    public Map<String, Object> refresh(String ref, String actor) {
        String who = person(actor, "refreshing an e-sign request");
        return refreshAs(ref, who);
    }

    /** The refresh body, for a person or the sweep ({@link #PRINCIPAL}). */
    Map<String, Object> refreshAs(String ref, String who) {
        EsignRequest r = request(ref);
        if (!ACCEPTED.equals(r.getStatus()) && !ARTEFACT_QUARANTINED.equals(r.getStatus())
                && !COMPLETED.equals(r.getStatus())) {
            throw ApiException.conflict("ESIGN_NOT_REFRESHABLE: request " + ref + " is " + r.getStatus() + "; only an "
                    + "ACCEPTED, ARTEFACT_QUARANTINED or COMPLETED request is refreshed; nothing was sent");
        }
        EsignRegistry.Policy policy = enabledPolicy(ref, who);
        EsignRegistry.Provider provider = callableProvider(r.getProviderCode(), ref, who);
        if (ARTEFACT_QUARANTINED.equals(r.getStatus())) {
            Long held = heldArtefact(r);
            if (held != null) return land(r, held, who);
        }
        // R1: the status GET, outside any transaction
        Exchange ex = exchange(() -> http.get(trimSlash(provider.baseUrl()) + "/envelopes/" + r.getEnvelopeRef(),
                policy.number("maxAnswerBytes")), r, "REFRESH", false);
        String failure = ex.failure();
        if (failure == null && ex.status() != 200) failure = "ESIGN_REFRESH_UNANSWERED: the provider answered HTTP " + ex.status();
        if (failure == null) failure = statusAnswerProblem(ex.answer(), r);
        if (failure != null) {
            final String why = failure;
            return tx.execute(s -> {
                keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, ref),
                        new KeyedLock.Key(GENERATED_LOCK, r.getGeneratedDocumentId())));
                EsignRequest live = requests.findById(r.getId()).orElseThrow();
                if (ex.evidenceId() != null) {
                    live.setLastEvidenceDocumentId(ex.evidenceId());
                    requests.save(live);
                }
                String outcome = ex.outcome() != null ? ex.outcome()
                        : why.startsWith("ESIGN_ANSWER_INVALID") ? "ANSWER_INVALID" : "REFRESH_FAILED";
                step(live, "REFRESH", outcome, ex.status(), ex.answerSha(), ex.evidenceId(), who, why);
                return view(live);
            });
        }
        JsonNode a = ex.answer();
        String status = text(a.get("status"));
        // D1: the decision on the answer
        record D1(Map<String, Object> done, byte[] artefactDigest) { }
        D1 d1 = tx.execute(s -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, ref),
                    new KeyedLock.Key(GENERATED_LOCK, r.getGeneratedDocumentId())));
            EsignRequest live = requests.findById(r.getId()).orElseThrow();
            live.setLastEvidenceDocumentId(ex.evidenceId());
            if (COMPLETED.equals(live.getStatus())) {
                return new D1(redelivery(live, a, ex, who), null);
            }
            if (!ACCEPTED.equals(live.getStatus()) && !ARTEFACT_QUARANTINED.equals(live.getStatus())) {
                requests.save(live);
                step(live, "REFRESH", "ANSWER_NOT_APPLIED", ex.status(), ex.answerSha(), ex.evidenceId(), who,
                        "the request is " + live.getStatus() + "; the provider's answer was recorded and not applied");
                return new D1(view(live), null);
            }
            GeneratedDocument d = docs.findById(live.getGeneratedDocumentId()).orElse(null);
            if (sourceMoved(live, d) != null) return new D1(view(live), null);
            switch (status) {
                case "PENDING" -> {
                    requests.save(live);
                    step(live, "REFRESH", "REFRESHED", ex.status(), ex.answerSha(), ex.evidenceId(), who,
                            "the provider states the ceremony is pending");
                    return new D1(view(live), null);
                }
                case "DECLINED", "EXPIRED" -> {
                    terminal(live, status, "ESIGN_" + status + ": the provider states the ceremony was "
                            + status.toLowerCase(java.util.Locale.ROOT), "REFRESH", who);
                    audit.system(PRINCIPAL, "ESIGN_" + status, SUBJECT, ref, live.getStatusReason(), detail(live));
                    return new D1(view(live), null);
                }
                default -> { }
            }
            // COMPLETED
            byte[] docDigest = EsignContract.digest(text(a.get("documentSha256")));
            if (!HexFormat.of().formatHex(docDigest).equals(live.getSourceSha256())) {
                terminal(live, FROZEN, "ESIGN_DOCUMENT_HASH_MISMATCH: the provider states a signed document whose "
                        + "hash is not the signing copy's; nothing lands", "REFRESH", who);
                audit.system(PRINCIPAL, "ESIGN_FROZEN", SUBJECT, ref, live.getStatusReason(), detail(live));
                return new D1(view(live), null);
            }
            String mismatch = signerMismatch(live, a.get("signers"));
            if (mismatch != null) {
                terminal(live, FROZEN, "ESIGN_SIGNER_MISMATCH: " + mismatch + "; nothing lands", "REFRESH", who);
                audit.system(PRINCIPAL, "ESIGN_FROZEN", SUBJECT, ref, live.getStatusReason(), detail(live));
                return new D1(view(live), null);
            }
            byte[] art = EsignContract.digest(text(a.get("artefactSha256")));
            if (art == null) {
                requests.save(live);
                step(live, "REFRESH", "ANSWER_INVALID", ex.status(), ex.answerSha(), ex.evidenceId(), who,
                        "ESIGN_ANSWER_INVALID: a COMPLETED answer states no artefact digest");
                return new D1(view(live), null);
            }
            requests.save(live);
            step(live, "REFRESH", "ARTEFACT_DUE", ex.status(), ex.answerSha(), ex.evidenceId(), who,
                    "the provider states the ceremony is complete and the signers match; the artefact is fetched");
            return new D1(null, art);
        });
        if (d1.done() != null) return d1.done();
        // R2: the artefact GET, outside any transaction, after the egress check runs again
        EsignRegistry.Provider again = callableProvider(r.getProviderCode(), ref, who);
        long cap = Math.min(policy.number("maxArtefactBytes"), EsignContract.ARTEFACT_CEILING_BYTES);
        String artefactFailure = null;
        byte[] bytes = null;
        Integer httpStatus = null;
        try {
            EsignProviderHttp.Answer ans = http.get(trimSlash(again.baseUrl()) + "/envelopes/" + r.getEnvelopeRef()
                    + "/artefact", cap);
            httpStatus = ans.status();
            if (ans.overCap()) artefactFailure = "ARTEFACT_UNUSABLE: the artefact is longer than " + cap + " bytes";
            else if (ans.status() != 200) artefactFailure = "ARTEFACT_UNUSABLE: the provider answered HTTP " + ans.status()
                    + (ans.status() >= 300 && ans.status() < 400 ? " (a redirect is never followed)" : "");
            else if (ans.body().length < 5 || !new String(ans.body(), 0, 5, StandardCharsets.US_ASCII).equals("%PDF-")) {
                artefactFailure = "ARTEFACT_UNUSABLE: the artefact is not a PDF";
            } else if (!java.security.MessageDigest.isEqual(sha256(ans.body()), d1.artefactDigest())) {
                artefactFailure = "ARTEFACT_HASH_MISMATCH: the artefact's recomputed sha256 is not the one the provider "
                        + "stated; nothing lands";
            } else {
                bytes = ans.body();
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            artefactFailure = "ARTEFACT_UNUSABLE: interrupted while fetching the artefact";
        } catch (Exception e) {
            artefactFailure = "ARTEFACT_UNUSABLE: the artefact could not be fetched: " + UpstreamErrors.reason(e);
        }
        if (artefactFailure != null) {
            final String why = artefactFailure;
            final Integer hs = httpStatus;
            return tx.execute(s -> {
                keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, ref),
                        new KeyedLock.Key(GENERATED_LOCK, r.getGeneratedDocumentId())));
                EsignRequest live = requests.findById(r.getId()).orElseThrow();
                step(live, "ARTEFACT", why.substring(0, why.indexOf(':')), hs, null, null, who, why);
                return view(live);
            });
        }
        // S: the artefact, a NEW stored document (E1 runs), in its own short transaction
        StoredDocument signed = dms.storeAsService("EsignSigned", ref, safeName("document-" + r.getGeneratedDocumentId())
                + "-signed.pdf", "application/pdf", bytes, PRINCIPAL);
        return land(r, signed.getId(), who);
    }

    /** D2: land a stored artefact, or hold it while it is quarantined. */
    private Map<String, Object> land(EsignRequest r, Long signedId, String who) {
        String quarantine = dms.notServedBecause(signedId);
        StoredDocument signed = dms.metadata(signedId);
        return tx.execute(s -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, r.getRequestRef()),
                    new KeyedLock.Key(GENERATED_LOCK, r.getGeneratedDocumentId())));
            EsignRequest live = requests.findById(r.getId()).orElseThrow();
            if (!ACCEPTED.equals(live.getStatus()) && !ARTEFACT_QUARANTINED.equals(live.getStatus())) {
                step(live, "ARTEFACT", "ANSWER_NOT_APPLIED", null, null, signedId, who, "the request is "
                        + live.getStatus() + "; the stored artefact is kept as evidence and nothing lands");
                return view(live);
            }
            GeneratedDocument d = docs.findById(live.getGeneratedDocumentId()).orElse(null);
            if (sourceMoved(live, d) != null) {
                step(live, "ARTEFACT", "NOT_LANDED", null, null, signedId, who, "the source moved; the stored "
                        + "artefact is kept as evidence and nothing lands");
                return view(live);
            }
            if (quarantine != null) {
                boolean already = ARTEFACT_QUARANTINED.equals(live.getStatus());
                live.setStatus(ARTEFACT_QUARANTINED);
                live.setStatusReason("ARTEFACT_QUARANTINED: the signed artefact (document " + signedId + ") is held by "
                        + "the document integrity check; it lands once a person's disposition releases it");
                requests.save(live);
                step(live, "ARTEFACT", "ARTEFACT_QUARANTINED", null, null, signedId, who, live.getStatusReason());
                if (!already) audit.system(PRINCIPAL, "ESIGN_ARTEFACT_QUARANTINED", SUBJECT, live.getRequestRef(),
                        live.getStatusReason(), detail(live));
                return view(live);
            }
            String key = "ESIGN/" + live.getProviderCode() + "/" + live.getEnvelopeRef() + "/" + signed.getSha256();
            java.util.Optional<IngestionRecord> prior = guard.priorIngestion(SourceSystem.ESIGN_PROVIDER, key);
            if (prior.isPresent()) {
                step(live, "ARTEFACT", "DUPLICATE", null, null, signedId, who, "the artefact was landed before; "
                        + "nothing new lands");
                return view(live);
            }
            guard.record(SourceSystem.ESIGN_PROVIDER, key, live.getRequestRef(), "e-sign request "
                    + live.getRequestRef() + " completed");
            live.setStatus(COMPLETED);
            live.setStatusReason(null);
            live.setOpenDocumentKey(null);
            live.setSignedDocumentId(signedId);
            live.setSignedSha256(signed.getSha256());
            live.setCompletedAt(Instant.now());
            requests.save(live);
            step(live, "ARTEFACT", "COMPLETED", null, null, signedId, who, "the signed artefact landed as a new "
                    + "document");
            audit.engine("ESIGN_COMPLETED", SUBJECT, live.getRequestRef(), "E-sign request " + live.getRequestRef()
                    + " completed; the signed artefact is document " + signedId, detail(live));
            return view(live);
        });
    }

    /** After COMPLETED: an identical answer is a replay; a differing one is recorded, never relabelled. */
    private Map<String, Object> redelivery(EsignRequest live, JsonNode a, Exchange ex, String who) {
        String key = "ESIGN/" + live.getProviderCode() + "/" + live.getEnvelopeRef() + "/" + live.getSignedSha256();
        byte[] art = EsignContract.digest(text(a.get("artefactSha256")));
        byte[] doc = EsignContract.digest(text(a.get("documentSha256")));
        String mismatch = signerMismatch(live, a.get("signers"));
        boolean same = "COMPLETED".equals(text(a.get("status"))) && art != null
                && HexFormat.of().formatHex(art).equals(live.getSignedSha256())
                && HexFormat.of().formatHex(doc).equals(live.getSourceSha256()) && mismatch == null;
        if (same) {
            boolean dup = guard.priorIngestion(SourceSystem.ESIGN_PROVIDER, key).isPresent();
            requests.save(live);
            step(live, "REFRESH", dup ? "DUPLICATE" : "REFRESHED", ex.status(), ex.answerSha(), ex.evidenceId(), who,
                    "a replay of the completed request; nothing new lands");
            Map<String, Object> v = view(live);
            v.put("duplicate", dup);
            return v;
        }
        live.setRedeliveryDiffers(true);
        requests.save(live);
        step(live, "REFRESH", "REDELIVERY_DIFFERS", ex.status(), ex.answerSha(), ex.evidenceId(), who,
                "the provider now states a different outcome for a completed request; recorded, never relabelled, "
                        + "and nothing lands");
        audit.system(PRINCIPAL, "ESIGN_REDELIVERY_DIFFERS", SUBJECT, live.getRequestRef(), "A re-delivery of completed "
                + "e-sign request " + live.getRequestRef() + " differs; nothing was applied", detail(live));
        return view(live);
    }

    private String statusAnswerProblem(JsonNode a, EsignRequest r) {
        String p = closed(a, EsignContract.STATUS_ANSWER_KEYS, EsignContract.STATUS_ANSWER_REQUIRED);
        if (p != null) return "ESIGN_ANSWER_INVALID: " + p;
        if (!EsignContract.CONTRACT.equals(text(a.get("contract")))) return "ESIGN_ANSWER_INVALID: another contract";
        if (!r.getRequestRef().equals(text(a.get("requestRef")))) return "ESIGN_ANSWER_INVALID: the answer names another request";
        if (!Objects.equals(r.getEnvelopeRef(), text(a.get("envelopeRef")))) return "ESIGN_ANSWER_INVALID: the answer names another envelope";
        String st = text(a.get("status"));
        if (!in(EsignContract.STATUS_VALUES, st)) return "ESIGN_ANSWER_INVALID: status is not one of " + EsignContract.STATUS_VALUES;
        if (EsignContract.digest(text(a.get("documentSha256"))) == null) return "ESIGN_ANSWER_INVALID: documentSha256 is not a base64 sha256";
        if (a.has("artefactSha256") && EsignContract.digest(text(a.get("artefactSha256"))) == null) {
            return "ESIGN_ANSWER_INVALID: artefactSha256 is not a base64 sha256";
        }
        if (a.has("completedAt") && !iso(a.get("completedAt"))) return "ESIGN_ANSWER_INVALID: completedAt is not an ISO time";
        JsonNode signers = a.get("signers");
        if (!signers.isArray()) return "ESIGN_ANSWER_INVALID: signers is not a list";
        for (JsonNode sg : signers) {
            String sp = closed(sg, EsignContract.SIGNER_KEYS, EsignContract.SIGNER_KEYS);
            if (sp != null) return "ESIGN_ANSWER_INVALID: a signer " + sp;
            if (!sg.get("seq").isInt()) return "ESIGN_ANSWER_INVALID: a signer's seq is not a whole number";
            if (!sg.get("name").isTextual() || !sg.get("side").isTextual() || !sg.get("method").isTextual()) {
                return "ESIGN_ANSWER_INVALID: a signer's name, side or method is not text";
            }
            if (!iso(sg.get("signedAt"))) return "ESIGN_ANSWER_INVALID: a signer's signedAt is not an ISO time";
            if (!EsignContract.reference(text(sg.get("providerSignerRef")))) {
                return "ESIGN_ANSWER_INVALID: a signer's providerSignerRef is not a reference the contract accepts";
            }
        }
        return null;
    }

    /** Why the answer's signers are not the pinned ones, or null. */
    private String signerMismatch(EsignRequest live, JsonNode signers) {
        List<Signatory> pinned = pinnedSigners(live);
        if (signers == null || !signers.isArray() || signers.size() != pinned.size()) {
            return "the provider states " + (signers == null || !signers.isArray() ? "no" : signers.size())
                    + " signers where the request pinned " + pinned.size();
        }
        List<List<Object>> stated = new ArrayList<>();
        for (int i = 0; i < pinned.size(); i++) {
            JsonNode sg = signers.get(i);
            Signatory p = pinned.get(i);
            if (sg.get("seq").asInt() != i + 1) return "signer " + (i + 1) + " is out of order";
            if (!EsignContract.foldName(sg.get("name").asText()).equals(EsignContract.foldName(p.getSignatoryName()))) {
                return "signer " + (i + 1) + "'s name is not the pinned signatory's";
            }
            if (!Objects.equals(sg.get("side").asText(), p.getSide())) return "signer " + (i + 1) + "'s side differs";
            if (!Objects.equals(sg.get("method").asText(), live.getMethod())) return "signer " + (i + 1) + "'s method differs";
            stated.add(List.of(i + 1, EsignContract.foldName(sg.get("name").asText()), sg.get("side").asText(),
                    sg.get("method").asText()));
        }
        if (!signersSha(stated).equals(live.getSignersSha256())) return "the stated signer list's hash is not the pinned one";
        return null;
    }

    private Long heldArtefact(EsignRequest r) {
        List<EsignStep> all = steps.findByRequestKindAndRequestIdOrderBySeqAsc(KIND, r.getId());
        for (int i = all.size() - 1; i >= 0; i--) {
            EsignStep st = all.get(i);
            if ("ARTEFACT".equals(st.getKind()) && "ARTEFACT_QUARANTINED".equals(st.getOutcome())) return st.getEvidenceDocumentId();
        }
        return null;
    }

    // ================================================================ cancel

    /** Cancel an open request (a reason of at least 10 characters); frees the document's open slot. */
    public Map<String, Object> cancel(String ref, String reason, String actor) {
        String who = person(actor, "cancelling an e-sign request");
        String why = reason == null ? null : reason.strip();
        if (why == null || why.length() < 10) {
            throw ApiException.badRequest("a reason of at least 10 characters is required to cancel an e-sign request");
        }
        if (EsignContract.identifierRun(why)) {
            throw ApiException.badRequest("a cancel reason must not carry a run of 12 or more digits; nothing was cancelled");
        }
        EsignRequest r = request(ref);
        Map<String, Object> out = tx.execute(s -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, ref),
                    new KeyedLock.Key(GENERATED_LOCK, r.getGeneratedDocumentId())));
            EsignRequest live = requests.findById(r.getId()).orElseThrow();
            if (CANCELLED.equals(live.getStatus()) && live.getEnvelopeRef() != null && !providerTold(live)) {
                // the provider was not told yet: a person asks to tell it again; the local cancel is never rewritten,
                // and the CANCEL step that follows states what the provider answered
                Map<String, Object> d = detail(live);
                d.put("retryReason", cut(why, 1000));
                audit.human(who, "ESIGN_CANCEL_RETRIED", SUBJECT, ref, "Asked to tell the provider again of the cancel "
                        + "of e-sign request " + ref, d);
                return view(live);
            }
            if (!OPEN.contains(live.getStatus())) {
                throw ApiException.conflict("ESIGN_NOT_CANCELLABLE: request " + ref + " is " + live.getStatus()
                        + (CANCELLED.equals(live.getStatus())
                        ? (live.getEnvelopeRef() == null
                        ? "; no provider envelope is recorded for it, so an envelope, if any, must be cancelled at the provider"
                        : "; the provider was already told of the cancel")
                        : "; only an open request is cancelled"));
            }
            if (PENDING_SEND.equals(live.getStatus()) && live.getClaimedAt() != null
                    && !live.getClaimedAt().isBefore(Instant.now().minusSeconds(sendInDoubtSeconds))) {
                // the provider may be opening an envelope right now; its answer must be marked first, so that the
                // cancel can tell the provider of the envelope it names
                throw ApiException.conflict("ESIGN_SEND_IN_PROGRESS: request " + ref + " is being sent; it can be "
                        + "cancelled once the send is answered, or after " + sendInDoubtSeconds + " s unanswered; "
                        + "nothing was cancelled");
            }
            boolean sentBefore = PENDING_SEND.equals(live.getStatus()) || SEND_FAILED.equals(live.getStatus());
            live.setCancelledBy(who);
            live.setCancelReason(cut(why, 1000));
            live.setCancelledAt(Instant.now());
            terminal(live, CANCELLED, "ESIGN_CANCELLED: cancelled by a person", "CANCEL", who);
            audit.human(who, "ESIGN_CANCELLED", SUBJECT, ref, "Cancelled e-sign request " + ref, detail(live));
            if (sentBefore && live.getEnvelopeRef() == null) {
                step(live, "CANCEL", "PROVIDER_NOT_TOLD", null, null, null, who, "no provider envelope is recorded "
                        + "for this request; a send whose answer was not recorded may have opened one at the provider, "
                        + "which must be cancelled there");
            }
            return view(live);
        });
        EsignRequest done = request(ref);
        if (done.getEnvelopeRef() != null) {
            // the provider is told after the cancel is recorded; its answer never reopens the request
            try {
                enabledPolicy(ref, who);   // a switched-off lane calls no provider, a cancel included
                EsignRegistry.Provider p = callableProvider(done.getProviderCode(), ref, who);
                Exchange ex = exchange(() -> http.post(trimSlash(p.baseUrl()) + "/envelopes/" + done.getEnvelopeRef()
                        + "/cancel", json.writeValueAsBytes(Map.of("contract", EsignContract.CONTRACT, "requestRef", ref,
                        "envelopeRef", done.getEnvelopeRef())), ref, 64 * 1024), done, "CANCEL", false);
                tx.executeWithoutResult(s -> {
                    keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, ref),
                            new KeyedLock.Key(GENERATED_LOCK, done.getGeneratedDocumentId())));
                    EsignRequest live = requests.findById(done.getId()).orElseThrow();
                    String[] mark = cancelOutcome(ex, live);
                    step(live, "CANCEL", mark[0], ex.status(), ex.answerSha(), ex.evidenceId(), who, cut(mark[1], 1000));
                });
            } catch (ApiException e) {
                // refused before a byte left (the provider is no longer approved or its host left the channel)
                log.warn("e-sign request {} was cancelled; the provider was not told: {}", ref, e.getMessage());
                tx.executeWithoutResult(s -> {
                    keyedLock.lockAll(List.of(new KeyedLock.Key(REQUEST_LOCK, ref),
                            new KeyedLock.Key(GENERATED_LOCK, done.getGeneratedDocumentId())));
                    EsignRequest live = requests.findById(done.getId()).orElseThrow();
                    step(live, "CANCEL", "PROVIDER_NOT_TOLD", null, null, null, who,
                            cut("the provider was not called: " + e.getMessage(), 1000));
                });
            }
        }
        return view(request(ref));
    }

    // ================================================================ reads

    public Map<String, Object> get(String ref) {
        return view(request(ref));
    }

    public List<Map<String, Object>> list(Long generatedDocumentId) {
        if (generatedDocumentId == null) throw ApiException.badRequest("generatedDocumentId is required");
        List<Map<String, Object>> out = new ArrayList<>();
        for (EsignRequest r : requests.findByGeneratedDocumentIdOrderByIdAsc(generatedDocumentId)) out.add(view(r));
        return out;
    }

    /** Every blocker to sending this document, with its source. Writes nothing. */
    public Map<String, Object> readiness(Long genId) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("generatedDocumentId", genId);
        List<Map<String, Object>> blockers = new ArrayList<>();
        EsignRegistry.Policy policy = registry.policy();
        GeneratedDocument d = docs.findById(genId).orElseThrow(() -> ApiException.notFound("No generated document " + genId));
        if (policy.refusal() != null) {
            blockers.add(blocker(policy.refusal().startsWith("ESIGN_DISABLED") ? "POLICY_DISABLED" : "POLICY_NOT_READABLE",
                    policy.refusal(), "config ESIGN_POLICY/DEFAULT"));
        } else if (!policy.enabled()) {
            blockers.add(blocker("POLICY_DISABLED", "ESIGN_POLICY/DEFAULT is disabled", "config ESIGN_POLICY/DEFAULT"));
        }
        boolean disabled = !policy.enabled();
        out.put("policyEnabled", !disabled);
        out.put("policyIllustrative", policy.illustrative());
        if (disabled) {
            out.put("legalReviewRequired", true);
            out.put("legalReview", "Enabling e-sign waits for the bank's legal review.");
        }
        if (policy.refusal() == null && !in(policy.list("templates"), d.getTemplateKey())) {
            blockers.add(blocker("TEMPLATE_NOT_ELIGIBLE", "template " + d.getTemplateKey() + " is not listed by the "
                    + "e-sign policy", "config ESIGN_POLICY/DEFAULT templates"));
        }
        List<Map<String, Object>> provs = new ArrayList<>();
        boolean anyCallable = false;
        for (EsignRegistry.Provider p : registry.providers()) {
            Map<String, Object> pm = new LinkedHashMap<>();
            pm.put("code", p.code());
            pm.put("label", p.label());
            pm.put("approved", p.approved());
            if (p.refusal() != null) pm.put("refusal", p.refusalCode());
            boolean eg = p.approved() && egress.check(LlmEgressPolicy.Channel.ESIGN, p.baseUrl()).allowed()
                    && !blank(p.baseUrl());
            pm.put("egressAllowed", eg);
            pm.put("esign", p.list("capabilities").contains("ESIGN"));
            pm.put("methods", p.list("methods"));
            provs.add(pm);
            if (p.approved() && eg && p.list("capabilities").contains("ESIGN")) anyCallable = true;
            else if (p.approved() && !eg) {
                blockers.add(blocker("PROVIDER_HOST_NOT_ON_ESIGN_CHANNEL", "provider " + p.code() + "'s host is not "
                        + "on the ESIGN egress channel", "boot helix.llm.egress.esign-allowed-hosts or an approved "
                        + "LLM_EGRESS_ALLOWLIST record"));
            }
        }
        out.put("providers", provs);
        if (!anyCallable) {
            blockers.add(blocker("NO_APPROVED_PROVIDER", "no approved ESIGN_PROVIDER holding ESIGN is reachable on the "
                    + "ESIGN egress channel", "config ESIGN_PROVIDER"));
        }
        if (!"CONFIRMED".equals(d.getStatus()) && !"ISSUED".equals(d.getStatus())) {
            blockers.add(blocker("DOCUMENT_NOT_CONFIRMED", "generated document " + genId + " is " + d.getStatus(),
                    "decision generated_documents"));
        }
        List<Map<String, Object>> rows = new ArrayList<>();
        for (DocumentExecution ex : executions.findAll()) {
            if (String.valueOf(genId).equals(ex.getDocRef() == null ? null : ex.getDocRef().strip())) {
                Map<String, Object> e = new LinkedHashMap<>();
                e.put("executionRef", ex.getExecRef());
                e.put("executionDocumentId", ex.getId());
                e.put("signatories", signatories.findByDocumentIdOrderByIdAsc(ex.getId()).size());
                rows.add(e);
            }
        }
        out.put("executionRows", rows);
        if (rows.stream().noneMatch(e -> ((Integer) e.get("signatories")) > 0)) {
            blockers.add(blocker("NO_SIGNATORIES", "no execution package row of this document names a signatory",
                    "decision /api/execution"));
        }
        requests.findByOpenDocumentKey(String.valueOf(genId)).ifPresent(o -> blockers.add(blocker("REQUEST_OPEN",
                "request " + o.getRequestRef() + " is " + o.getStatus(), "decision /api/esign/requests")));
        out.put("blockers", blockers);
        out.put("ready", blockers.isEmpty());
        return out;
    }

    private static Map<String, Object> blocker(String code, String reason, String source) {
        Map<String, Object> b = new LinkedHashMap<>();
        b.put("code", code);
        b.put("reason", reason);
        b.put("source", source);
        return b;
    }

    /** The open request of a document, for DocGenService.withdraw's guard (read only, under its lock). */
    public EsignRequest openRequest(Long genId) {
        return requests.findByOpenDocumentKey(String.valueOf(genId)).orElse(null);
    }

    Map<String, Object> view(EsignRequest r) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("requestRef", r.getRequestRef());
        v.put("generatedDocumentId", r.getGeneratedDocumentId());
        v.put("executionRef", r.getExecutionRef());
        v.put("executionDocumentId", r.getExecutionDocumentId());
        v.put("templateCode", r.getTemplateCode());
        v.put("providerCode", r.getProviderCode());
        v.put("providerVersion", r.getProviderVersion());
        v.put("policyVersion", r.getPolicyVersion());
        v.put("method", r.getMethod());
        v.put("status", r.getStatus());
        v.put("statusReason", r.getStatusReason());
        v.put("open", OPEN.contains(r.getStatus()));
        v.put("envelopeRef", r.getEnvelopeRef());
        v.put("attempts", r.getAttempts());
        v.put("sourceSha256", r.getSourceSha256());
        v.put("sourceDocumentId", r.getSourceDocumentId());
        v.put("signerIds", readIds(r.getSignerIds()));
        v.put("signersSha256", r.getSignersSha256());
        v.put("signedDocumentId", r.getSignedDocumentId());
        v.put("signedSha256", r.getSignedSha256());
        v.put("lastEvidenceDocumentId", r.getLastEvidenceDocumentId());
        v.put("redeliveryDiffers", r.isRedeliveryDiffers());
        v.put("requestedBy", r.getRequestedBy());
        v.put("requestedAt", r.getRequestedAt());
        v.put("sentAt", r.getSentAt());
        v.put("completedAt", r.getCompletedAt());
        v.put("cancelledBy", r.getCancelledBy());
        v.put("cancelReason", r.getCancelReason());
        v.put("appliedBy", r.getAppliedBy());
        v.put("appliedAt", r.getAppliedAt());
        Map<String, Object> dmsIds = new LinkedHashMap<>();
        dmsIds.put("signingCopy", integrity(r.getSourceDocumentId()));
        dmsIds.put("signed", integrity(r.getSignedDocumentId()));
        dmsIds.put("lastEvidence", integrity(r.getLastEvidenceDocumentId()));
        v.put("documents", dmsIds);
        List<Map<String, Object>> sv = new ArrayList<>();
        if (r.getId() != null) {
            for (EsignStep s : steps.findByRequestKindAndRequestIdOrderBySeqAsc(KIND, r.getId())) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("seq", s.getSeq());
                m.put("kind", s.getKind());
                m.put("outcome", s.getOutcome());
                m.put("httpStatus", s.getHttpStatus());
                m.put("answerSha256", s.getAnswerSha256());
                m.put("evidenceDocumentId", s.getEvidenceDocumentId());
                m.put("actor", s.getActor());
                m.put("at", s.getAt());
                m.put("note", s.getNote());
                sv.add(m);
            }
        }
        v.put("steps", sv);
        return v;
    }

    private Map<String, Object> integrity(Long id) {
        if (id == null) return null;
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("documentId", id);
        String why = dms.notServedBecause(id);
        m.put("served", why == null);
        if (why != null) m.put("notServedBecause", why);
        return m;
    }

    // ================================================================ the exchange

    @FunctionalInterface
    private interface Call {
        EsignProviderHttp.Answer call() throws Exception;
    }

    /**
     * One answer as it was processed: (a) status and cap, (b) the identifier screen over the raw bytes (refused before
     * a byte is kept), (c) stored as DMS evidence, (d) checked for quarantine, then parsed. {@code failure} is set when
     * nothing usable came back; {@code outcome} names the step outcome of a refused / quarantined answer.
     */
    private record Exchange(Integer status, String answerSha, Long evidenceId, JsonNode answer, String failure,
                            String outcome) {
    }

    private Exchange exchange(Call call, EsignRequest r, String kind, boolean send) {
        EsignProviderHttp.Answer a;
        try {
            a = call.call();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Exchange(null, null, null, null, "ESIGN_PROVIDER_UNREACHABLE: interrupted", null);
        } catch (Exception e) {
            return new Exchange(null, null, null, null, "ESIGN_PROVIDER_UNREACHABLE: " + UpstreamErrors.reason(e), null);
        }
        // (a) status and cap: over cap, or a 3xx, keeps nothing
        if (a.overCap()) {
            return new Exchange(a.status(), null, null, null, "ESIGN_ANSWER_OVER_CAP: the answer is longer than the "
                    + "policy's maxAnswerBytes; nothing of it was kept", "ANSWER_OVER_CAP");
        }
        if (a.status() >= 300 && a.status() < 400) {
            return new Exchange(a.status(), null, null, null, "ESIGN_PROVIDER_REDIRECT: the provider answered HTTP "
                    + a.status() + "; a redirect is never followed", "ANSWER_REDIRECT");
        }
        String sha = sha256Hex(a.body());
        // (b) the identifier screen, over the raw bytes, BEFORE anything is kept
        if (EsignContract.identifierRun(a.body())) {
            audit.system(PRINCIPAL, "ESIGN_ANSWER_REFUSED", SUBJECT, r.getRequestRef(), "ESIGN_ANSWER_CARRIES_IDENTIFIER: "
                    + "the answer carries a run of 12 or more digits; nothing of it was kept",
                    Map.of("requestRef", r.getRequestRef(), "answerSha256Base64", b64(sha), "httpStatus", a.status(),
                            "step", kind));
            return new Exchange(a.status(), sha, null, null, "ESIGN_ANSWER_CARRIES_IDENTIFIER: the answer carries a run "
                    + "of 12 or more digits; nothing of it was kept", "ANSWER_REFUSED");
        }
        if (a.body().length == 0) {
            return new Exchange(a.status(), sha, null, null, "ESIGN_ANSWER_EMPTY: the provider answered an empty body",
                    null);
        }
        // (c) stored as evidence (E1 runs), under the adapter's service principal
        StoredDocument ev;
        try {
            ev = dms.storeAsService("EsignEvidence", r.getRequestRef(), "esign-" + kind.toLowerCase(java.util.Locale.ROOT)
                    + "-answer-r" + r.getRequestRef() + "-s" + (steps.countByRequestKindAndRequestId(KIND, r.getId()) + 1)
                    + ".json", "application/json",
                    a.body(), PRINCIPAL);
        } catch (Exception e) {
            return new Exchange(a.status(), sha, null, null, "ESIGN_EVIDENCE_NOT_STORED: "
                    + UpstreamErrors.reason(e), null);
        }
        // (d) quarantine
        String q = dms.notServedBecause(ev.getId());
        if (q != null) {
            return new Exchange(a.status(), sha, ev.getId(), null, "ESIGN_ANSWER_QUARANTINED: the answer (document "
                    + ev.getId() + ") was quarantined by the document integrity check; nothing of it was read",
                    "ANSWER_QUARANTINED");
        }
        // (e) parse
        JsonNode n;
        try {
            n = strict.readTree(a.body());
        } catch (Exception e) {
            return new Exchange(a.status(), sha, ev.getId(), null, "ESIGN_ANSWER_INVALID: the answer is not readable "
                    + "JSON (kept as document " + ev.getId() + ")", "ANSWER_INVALID");
        }
        if (n == null || !n.isObject()) {
            boolean ok4xx = send && a.status() >= 400 && a.status() < 500;
            return new Exchange(a.status(), sha, ev.getId(), null, ok4xx ? null : "ESIGN_ANSWER_INVALID: the answer is "
                    + "not a JSON object", ok4xx ? null : "ANSWER_INVALID");
        }
        return new Exchange(a.status(), sha, ev.getId(), n, null, null);
    }

    /** A closed-schema check: every key known, every required key present. Null when it passes. */
    static String closed(JsonNode n, Set<String> keys, Set<String> required) {
        if (n == null || !n.isObject()) return "is not an object";
        for (Iterator<String> it = n.fieldNames(); it.hasNext(); ) {
            String k = it.next();
            if (!keys.contains(k)) return "carries an unknown key";
        }
        for (String k : required) if (!n.has(k) || n.get(k).isNull()) return "misses a required key (" + k + ")";
        return null;
    }

    private static boolean iso(JsonNode n) {
        if (n == null || !n.isTextual()) return false;
        try {
            OffsetDateTime.parse(n.asText());
            return true;
        } catch (Exception e) {
            try {
                Instant.parse(n.asText());
                return true;
            } catch (Exception e2) {
                return false;
            }
        }
    }

    // ================================================================ gates and helpers

    private String person(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        String who = actor.strip();
        persons.requirePerson(who, act);
        roles.require(who, ProtectedAction.ESIGN_REQUEST);
        return who;
    }

    /** The policy, enabled, or the 409 naming why not. */
    private EsignRegistry.Policy enabledPolicy(String ref, String who) {
        EsignRegistry.Policy p = registry.policy();
        if (p.refusal() != null) {
            String code = p.refusal().substring(0, p.refusal().indexOf(':'));
            throw refused(ref, code, p.refusal(), who, null, HttpStatus.CONFLICT);
        }
        if (!p.enabled()) {
            throw refused(ref, "ESIGN_DISABLED", "ESIGN_DISABLED: e-sign is switched off (ESIGN_POLICY/DEFAULT is "
                    + "disabled); enabling it waits for the bank's legal review. Nothing was sent", who, null,
                    HttpStatus.CONFLICT);
        }
        return p;
    }

    /** The provider, approved, holding ESIGN and reachable on the ESIGN channel, or the 409 / 404 naming why not. */
    private EsignRegistry.Provider callableProvider(String code, String ref, String who) {
        EsignRegistry.Provider p = registry.provider(code);
        if (p == null) {
            throw refused(ref, "ESIGN_PROVIDER_UNKNOWN", "ESIGN_PROVIDER_UNKNOWN: provider '" + code + "' has no "
                    + "ACTIVE ESIGN_PROVIDER record; nothing was sent", who, code, HttpStatus.NOT_FOUND);
        }
        if (!p.approved()) {
            throw refused(ref, p.refusalCode(), p.refusalCode() + ": " + p.refusal() + "; nothing was sent", who, code,
                    HttpStatus.CONFLICT);
        }
        if (!p.list("capabilities").contains("ESIGN")) {
            throw refused(ref, "ESIGN_PROVIDER_NOT_CAPABLE", "ESIGN_PROVIDER_NOT_CAPABLE: provider '" + code + "' does "
                    + "not offer ESIGN; nothing was sent", who, code, HttpStatus.CONFLICT);
        }
        LlmEgressPolicy.Decision d = egress.check(LlmEgressPolicy.Channel.ESIGN, p.baseUrl());
        if (!d.allowed() || blank(p.baseUrl())) {
            String msg = "ESIGN_PROVIDER_EGRESS_REFUSED: provider " + code + " — "
                    + (d.reason() == null ? "no base URL is configured" : d.reason());
            Map<String, Object> det = new LinkedHashMap<>();
            det.put("providerCode", code);
            if (ref != null) det.put("requestRef", ref);
            det.put("requestedBy", who);
            audit.system(PRINCIPAL, "ESIGN_EGRESS_REFUSED", "EsignProvider", code, cut(msg, 1000), det);
            throw ApiException.conflict(msg);
        }
        return p;
    }

    private ApiException refused(String ref, String code, String msg, String who, String provider, HttpStatus status) {
        Map<String, Object> det = new LinkedHashMap<>();
        det.put("code", code);
        if (provider != null) det.put("providerCode", provider);
        if (ref != null) det.put("requestRef", ref);
        det.put("requestedBy", who);
        audit.system(PRINCIPAL, "ESIGN_REFUSED", ref == null ? "EsignProvider" : SUBJECT,
                ref != null ? ref : provider == null ? "ESIGN_POLICY" : provider, cut(msg, 1000), det);
        return new ApiException(status, msg);
    }

    private DocumentExecution execution(String execRef, Long id) {
        DocumentExecution ex = executions.findById(id).orElse(null);
        if (ex == null || !execRef.equals(ex.getExecRef())) {
            throw ApiException.notFound("No execution document " + id + " in package " + execRef);
        }
        return ex;
    }

    private Long generatedId(String docRef) {
        String s = docRef == null ? "" : docRef.strip();
        if (!s.matches("[0-9]{1,18}")) throw notGenerated(docRef);
        Long id = Long.valueOf(s);
        if (!docs.existsById(id)) throw notGenerated(docRef);
        return id;
    }

    private static ApiException notGenerated(String docRef) {
        return ApiException.conflict("ESIGN_SOURCE_NOT_GENERATED: only a document Helix generated and confirmed can "
                + "be sent for e-sign; this execution row's document reference names no generated document");
    }

    private static ApiException requestOpen(Long genId, EsignRequest open) {
        return ApiException.conflict("ESIGN_REQUEST_OPEN: generated document " + genId + " already has e-sign request "
                + open.getRequestRef() + " (" + open.getStatus() + "); one open request per document");
    }

    /** A withdrawn or moved source ends the request; returns the reason, or null when the source stands. */
    private String sourceMoved(EsignRequest live, GeneratedDocument d) {
        if (d == null || "WITHDRAWN".equals(d.getStatus())) {
            terminal(live, SOURCE_WITHDRAWN, "SOURCE_WITHDRAWN: generated document " + live.getGeneratedDocumentId()
                    + " was withdrawn; nothing lands", "SOURCE", PRINCIPAL);
            audit.system(PRINCIPAL, "ESIGN_SOURCE_WITHDRAWN", SUBJECT, live.getRequestRef(), live.getStatusReason(), detail(live));
            return live.getStatusReason();
        }
        if (!sha256Hex(d.getHtml().getBytes(StandardCharsets.UTF_8)).equals(live.getSourceSha256())) {
            terminal(live, FROZEN, "ESIGN_SOURCE_MOVED: generated document " + live.getGeneratedDocumentId()
                    + "'s content is not the pinned signing copy's; nothing lands", "SOURCE", PRINCIPAL);
            audit.system(PRINCIPAL, "ESIGN_FROZEN", SUBJECT, live.getRequestRef(), live.getStatusReason(), detail(live));
            return live.getStatusReason();
        }
        return null;
    }

    /** Membership that answers false for a null value (an immutable collection's contains(null) throws). */
    private static boolean in(java.util.Collection<?> c, Object v) {
        return v != null && c != null && c.contains(v);
    }

    private void terminal(EsignRequest live, String status, String reason, String kind, String actor) {
        live.setStatus(status);
        live.setStatusReason(cut(reason, 2000));
        live.setOpenDocumentKey(null);
        requests.save(live);
        step(live, kind, status, null, null, null, actor, reason);
    }

    private List<Signatory> pinnedSigners(EsignRequest r) {
        List<Signatory> out = new ArrayList<>();
        for (Long id : readIds(r.getSignerIds())) {
            out.add(signatories.findById(id).orElseThrow(() -> ApiException.conflict("ESIGN_SIGNER_MISSING: a pinned "
                    + "signatory of request " + r.getRequestRef() + " no longer exists")));
        }
        return out;
    }

    private static List<List<Object>> canonical(List<Signatory> signers, String method) {
        List<List<Object>> out = new ArrayList<>();
        int seq = 1;
        for (Signatory s : signers) out.add(List.of(seq++, EsignContract.foldName(s.getSignatoryName()), s.getSide(), method));
        return out;
    }

    private String signersSha(List<List<Object>> canon) {
        try {
            return sha256Hex(json.writeValueAsBytes(canon));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private EsignStep step(EsignRequest r, String kind, String outcome, Integer status, String answerSha, Long evidence,
                           String actor, String note) {
        EsignStep s = new EsignStep();
        s.setRequestKind(KIND);
        s.setRequestId(r.getId());
        s.setSeq((int) steps.countByRequestKindAndRequestId(KIND, r.getId()) + 1);
        s.setKind(kind);
        s.setOutcome(cut(outcome, 60));
        s.setHttpStatus(status);
        s.setAnswerSha256(answerSha);
        s.setEvidenceDocumentId(evidence);
        s.setActor(actor);
        s.setAt(Instant.now());
        s.setNote(note == null ? null : cut(note, 2000));
        return steps.saveAndFlush(s);
    }

    /** Ids, refs, codes and hashes only: never a name, a body or a digit run. */
    private static Map<String, Object> detail(EsignRequest r) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("requestRef", r.getRequestRef());
        d.put("generatedDocumentId", r.getGeneratedDocumentId());
        d.put("executionDocumentId", r.getExecutionDocumentId());
        d.put("providerCode", r.getProviderCode());
        d.put("status", r.getStatus());
        if (r.getEnvelopeRef() != null) d.put("envelopeRef", r.getEnvelopeRef());
        // a hash in base64 (a hex digest holds a run of 12 digits about one time in five)
        if (r.getSourceSha256() != null) d.put("sourceSha256Base64", b64(r.getSourceSha256()));
        if (r.getSignedDocumentId() != null) d.put("signedDocumentId", r.getSignedDocumentId());
        return d;
    }

    private EsignRequest request(String ref) {
        if (ref == null || !ref.matches("[0-9]{1,18}")) throw ApiException.notFound("No e-sign request " + ref);
        return requests.findByRequestRef(ref).orElseThrow(() -> ApiException.notFound("No e-sign request " + ref));
    }

    private String write(List<Long> ids) {
        try {
            return json.writeValueAsString(ids);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private List<Long> readIds(String s) {
        List<Long> out = new ArrayList<>();
        if (s == null || s.isBlank()) return out;
        try {
            for (JsonNode n : json.readTree(s)) out.add(n.asLong());
        } catch (Exception e) {
            throw new IllegalStateException("unreadable signer ids", e);
        }
        return out;
    }

    private static String b64(String hex) {
        return Base64.getEncoder().encodeToString(HexFormat.of().parseHex(hex));
    }

    static byte[] sha256(byte[] b) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(b);
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static String sha256Hex(byte[] b) {
        return HexFormat.of().formatHex(sha256(b));
    }

    private static String text(JsonNode n) {
        return n == null || n.isNull() || !n.isValueNode() ? null : n.asText();
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    private static String trimSlash(String u) {
        String s = u.strip();
        return s.endsWith("/") ? s.substring(0, s.length() - 1) : s;
    }

    private static String safeName(String s) {
        String t = s == null ? "document" : s.replaceAll("[^A-Za-z0-9._-]", "_");
        return t.length() > 60 ? t.substring(0, 60) : t;
    }

    private static String cut(String s, int n) {
        return s == null || s.length() <= n ? s : s.substring(0, n);
    }
}
