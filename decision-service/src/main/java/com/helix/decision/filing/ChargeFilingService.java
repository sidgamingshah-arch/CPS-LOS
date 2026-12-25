package com.helix.decision.filing;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.HumanText;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.filing.FilingEndpointPolicy;
import com.helix.common.filing.FilingRules;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.common.workflow.TaskClient;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.EsignRequest;
import com.helix.decision.entity.ExecutionPackage;
import com.helix.decision.entity.GeneratedDocument;
import com.helix.decision.esign.EsignService;
import com.helix.decision.repo.CadCaseRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.repo.EsignRequestRepository;
import com.helix.decision.repo.ExecutionPackageRepository;
import com.helix.decision.repo.GeneratedDocumentRepository;
import com.helix.decision.service.PersonGate;
import com.helix.decision.service.RepaymentScheduleEngine;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import static com.helix.decision.filing.ChargeFilings.*;

/**
 * U4 lane a: a person's acts on a charge filing — prepare, approve, reject, withdraw, requeue — and the reads. A
 * filing is prepared by a credit-administration person for one collateral of a decided deal and one registry kind,
 * naming the executed security instrument already in the DMS, and approved by a DIFFERENT person; only then is it
 * QUEUED for the outbox ({@link ChargeFilingOutbox}). Every remote read and every DMS store runs OUTSIDE the write
 * transaction; the write transaction's first statement is the charge's lock ({@code live/<ref>/<collateral>/<kind>/
 * <filing kind>}), built from the row's scalar columns, never from the nullable live key. The deadline is the governed
 * {@code CHARGE_FILING_RULE} (exactly one rule decides; none is DEADLINE_NOT_GOVERNED; two or more is RULE_AMBIGUOUS,
 * never the shorter). Nothing here writes a collateral, a perfection step, a decision or a figure of record.
 */
@Service
public class ChargeFilingService {

    private final ChargeFilingRepository filings;
    private final ChargeFilingAttemptRepository attempts;
    private final ChargeFilingReads reads;
    private final FilingEndpointRegistry registry;
    private final ChargeFilingRuleReader rules;
    private final ChargeFilingOutbox outbox;
    private final CreditDecisionRepository decisions;
    private final CadCaseRepository cadCases;
    private final DocumentStoreService dms;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final ObjectMapper mapper;
    private final ActorDirectory directory;
    private final PersonGate personGate;
    private final ObjectProvider<TaskClient> tasks;
    private final TransactionTemplate tx;
    private final EsignRequestRepository esignRequests;
    private final GeneratedDocumentRepository generatedDocs;
    private final ExecutionPackageRepository executionPackages;

    /** The DMS subject type of an e-signed artefact: {@code EsignService} stores it under its e-sign request's ref. */
    static final String ESIGN_SIGNED_SUBJECT = "EsignSigned";

    public ChargeFilingService(ChargeFilingRepository filings, ChargeFilingAttemptRepository attempts,
                               ChargeFilingReads reads, FilingEndpointRegistry registry, ChargeFilingRuleReader rules,
                               ChargeFilingOutbox outbox, CreditDecisionRepository decisions,
                               CadCaseRepository cadCases, DocumentStoreService dms, AuditService audit,
                               KeyedLock keyedLock, ObjectMapper mapper, ActorDirectory directory,
                               PersonGate personGate, ObjectProvider<TaskClient> tasks,
                               PlatformTransactionManager txm, EsignRequestRepository esignRequests,
                               GeneratedDocumentRepository generatedDocs,
                               ExecutionPackageRepository executionPackages) {
        this.filings = filings;
        this.attempts = attempts;
        this.reads = reads;
        this.registry = registry;
        this.rules = rules;
        this.outbox = outbox;
        this.decisions = decisions;
        this.cadCases = cadCases;
        this.dms = dms;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.mapper = mapper;
        this.directory = directory;
        this.personGate = personGate;
        this.tasks = tasks;
        this.tx = new TransactionTemplate(txm);
        this.esignRequests = esignRequests;
        this.generatedDocs = generatedDocs;
        this.executionPackages = executionPackages;
    }

    /** What the person states when preparing a filing. */
    public record PrepareRequest(String applicationRef, Long collateralId, String registryKind,
                                 String chargeCreatedOn, BigDecimal securedAmount, String currency,
                                 Long instrumentDocumentId) {
    }

    /** Every fact a filing quotes, gathered outside any transaction, with its fingerprint. */
    private record Facts(ChargeFilingReads.ApplicationDto app, ChargeFilingReads.CollateralDto collateral,
                         ChargeFilingReads.ChargorDto chargor, String instrumentSha256,
                         ChargeFilingRuleReader.Deadline deadline, String fingerprint) {
    }

    // ================================================================== prepare

    public Map<String, Object> prepare(PrepareRequest req, String actor) {
        String who = requirePerson(actor, "prepare a charge filing");
        directory.require(who, ProtectedAction.CHARGE_FILING_PREPARE);
        if (req == null) throw ApiException.badRequest("A body is required to prepare a charge filing");
        String ref = text(req.applicationRef(), "applicationRef");
        if (req.collateralId() == null) throw ApiException.badRequest("collateralId is required");
        String kind = text(req.registryKind(), "registryKind").toUpperCase(Locale.ROOT);
        if (!FilingRules.REGISTRY_KINDS.contains(kind)) {
            throw ApiException.badRequest("registryKind must be one of " + String.join(", ", FilingRules.REGISTRY_KINDS)
                    + "; '" + req.registryKind() + "' is not");
        }
        String filingKind = "CREATION";   // the only kind built (D4)
        LocalDate createdOn;
        try {
            createdOn = LocalDate.parse(text(req.chargeCreatedOn(), "chargeCreatedOn"));
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            throw ApiException.badRequest("chargeCreatedOn must be a date (YYYY-MM-DD)");
        }
        if (createdOn.isAfter(LocalDate.now())) {
            throw ApiException.badRequest("chargeCreatedOn " + createdOn + " is in the future; a charge is filed once "
                    + "it has been created");
        }
        String currency = text(req.currency(), "currency").toUpperCase(Locale.ROOT);
        if (!currency.matches("[A-Z]{3}")) throw ApiException.badRequest("currency must be three letters");
        BigDecimal amount = req.securedAmount();
        if (amount == null || amount.signum() <= 0) {
            throw ApiException.badRequest("securedAmount must be a positive amount");
        }
        int minor;
        try {
            minor = RepaymentScheduleEngine.minorUnits(currency);
        } catch (ApiException e) {
            throw ApiException.badRequest("currency '" + currency + "' has no stated minor units");
        }
        if (amount.stripTrailingZeros().scale() > minor) {
            throw ApiException.badRequest("securedAmount " + amount.toPlainString() + " has more decimals than "
                    + currency + "'s " + minor + " minor unit(s)");
        }
        amount = amount.setScale(minor);
        if (req.instrumentDocumentId() == null) throw ApiException.badRequest("instrumentDocumentId is required");
        String liveKey = liveKey(ref, req.collateralId(), kind, filingKind);

        // 2. decision-local pre-checks, read only
        tx.executeWithoutResult(st -> localChecks(ref, liveKey));

        // 3-5. remote reads, the instrument and the rule, outside any transaction
        Facts facts = gather(ref, req.collateralId(), kind, filingKind, createdOn, amount, currency,
                req.instrumentDocumentId());

        // 6. the payload, stored outside the write transaction (E1 runs its own)
        Map<String, FilingEndpointRegistry.Entry> reg = readRegistry();
        String filerReference = filerReference(reg, kind, facts.app().jurisdiction(), filingKind);
        String reference = UUID.randomUUID().toString();
        byte[] payload = payloadBytes(reference, kind, filingKind, filerReference, facts, createdOn, amount, currency,
                req.instrumentDocumentId());
        StoredDocument doc = dms.storeAsService(SUBJECT, ref, "charge-filing-" + reference + ".json",
                "application/json", payload, PRINCIPAL);
        String notServed = dms.notServedBecause(doc.getId());
        if (notServed != null) {
            payloadUnused(doc.getId(), reference, ref, "it is not served (" + notServed + ")");
            throw ApiException.conflict("CHARGE_FILING_PAYLOAD_NOT_SERVED: the filing's payload document "
                    + doc.getId() + " is not served (" + notServed + "); nothing was prepared");
        }
        String payloadSha = sha256(payload);

        // 7. the write transaction, the charge's lock first, the step-2 checks again
        final BigDecimal fAmount = amount;
        try {
            tx.executeWithoutResult(st -> {
                keyedLock.lock(LOCK, liveKey);
                localChecks(ref, liveKey);
                Instant now = Instant.now();
                ChargeFiling f = new ChargeFiling();
                f.setReference(reference);
                f.setApplicationRef(ref);
                f.setCollateralId(req.collateralId());
                f.setCounterpartyRef(facts.app().counterpartyRef());
                f.setJurisdiction(facts.app().jurisdiction());
                f.setRegistryKind(kind);
                f.setFilingKind(filingKind);
                f.setChargeCreatedOn(createdOn.toString());
                f.setSecuredAmount(fAmount);
                f.setCurrency(currency);
                f.setInstrumentDocId(req.instrumentDocumentId());
                f.setInstrumentSha256(facts.instrumentSha256());
                f.setPayloadDocId(doc.getId());
                f.setPayloadSha256(payloadSha);
                f.setFactsFingerprint(facts.fingerprint());
                ChargeFilingRuleReader.Deadline d = facts.deadline();
                f.setRuleKey(d.ruleKey());
                f.setRuleVersion(d.ruleVersion());
                f.setDueDate(d.dueDate() == null ? null : d.dueDate().toString());
                f.setDeadlineBasis(d.basis());
                f.setStatus(PREPARED);
                f.setLiveKey(liveKey);
                f.setAttempts(0);
                f.setLastReason(cut("prepared: " + d.reason(), 2000));
                f.setPreparedBy(who);
                f.setPreparedAt(now);
                f.setCreatedAt(now);
                f.setUpdatedAt(now);
                supersede(ref, req.collateralId(), kind, filingKind, who, reference, now);
                filings.save(f);
                Map<String, Object> detail = new LinkedHashMap<>();
                detail.put("reference", reference);
                detail.put("applicationRef", ref);
                detail.put("collateralId", req.collateralId());
                detail.put("registryKind", kind);
                detail.put("filingKind", filingKind);
                detail.put("chargeCreatedOn", createdOn.toString());
                detail.put("instrumentDocumentId", req.instrumentDocumentId());
                detail.put("payloadDocumentId", doc.getId());
                detail.put("payloadSha256", payloadSha);
                detail.put("deadlineBasis", d.basis());
                if (d.dueDate() != null) detail.put("dueDate", d.dueDate().toString());
                if (d.ruleKey() != null) detail.put("ruleKey", d.ruleKey() + " v" + d.ruleVersion());
                audit.human(who, "CHARGE_FILING_PREPARED", SUBJECT, reference, "Charge filing " + reference
                        + " prepared for collateral " + req.collateralId() + " of " + ref + " with the " + kind
                        + " (deadline " + d.basis() + (d.dueDate() == null ? "" : ", due " + d.dueDate()) + ")",
                        detail);
            });
        } catch (RuntimeException e) {
            // a race loser (or any refusal under the lock): the stored payload is named, never silently left
            payloadUnused(doc.getId(), reference, ref, "the prepare was refused under the charge's lock ("
                    + (e instanceof ApiException a ? a.getMessage() : UpstreamErrors.reason(e)) + ")");
            throw e;
        }

        // 8. after commit: the due-date work item, when the deadline is stated
        ChargeFiling saved = filings.findByReference(reference).orElseThrow();
        if (saved.getDueDate() != null) outbox.mirrorTask(saved.getId());
        return view(filings.findByReference(reference).orElseThrow(), true);
    }

    /**
     * The earlier filings of this charge whose due-date item a successor now carries: closed on behalf of the
     * successor's preparer (CHARGE_FILING_SUPERSEDED), and an item not yet mirrored is no longer owed. Runs inside the
     * successor's prepare transaction, under the charge's lock.
     */
    private void supersede(String ref, Long collateralId, String kind, String filingKind, String who, String successor,
                           Instant now) {
        TaskClient tc = tasks.getIfAvailable();
        for (ChargeFiling prev : filings.findByApplicationRefAndCollateralIdAndRegistryKindAndFilingKindOrderByIdAsc(
                ref, collateralId, kind, filingKind)) {
            if (prev.getDueDate() == null || REGISTERED.equals(prev.getStatus())) continue;
            if (prev.getTaskMirroredAt() != null && tc != null) {
                tc.closeMirrorAfterCommit(TaskClient.MirrorClose.of(SUBJECT, prev.getReference(), TASK_TYPE,
                        taskDedupe(prev.getReference()), who, "CHARGE_FILING_SUPERSEDED",
                        "Superseded by charge filing " + successor));
            } else if (prev.getTaskMirroredAt() == null) {
                prev.setTaskMirroredAt(now);
                filings.save(prev);
            }
        }
    }

    /** Step 2: the decision of record, the CAD case and the live key, read-only (inside a transaction). */
    private void localChecks(String ref, String liveKey) {
        decisionAndCadChecks(ref);
        filings.findByLiveKey(liveKey).ifPresent(f -> {
            throw ApiException.conflict("CHARGE_FILING_EXISTS: filing " + f.getReference() + " (" + f.getStatus()
                    + ") is already live for this collateral and registry; a second one is not prepared");
        });
    }

    /** The binding approval of record and an open CAD case (prepare's step 2, and approve under the charge lock). */
    private void decisionAndCadChecks(String ref) {
        CreditDecision d = bindingDecision(ref);
        if (d == null) {
            throw ApiException.conflict("CHARGE_FILING_DECISION_NOT_APPROVED: deal " + ref + " has no binding "
                    + "approval of record (APPROVE or CONDITIONAL_APPROVE); a charge is filed for an approved deal");
        }
        if (cadCases.findFirstByApplicationRefOrderByIdDesc(ref).isEmpty()) {
            throw ApiException.conflict("CHARGE_FILING_CAD_NOT_OPEN: deal " + ref + " has no CAD case; a charge "
                    + "filing is a credit-administration act on an open (or completed) CAD case");
        }
    }

    /**
     * The binding decision of record, by AutoDecisionService's {@code standingApproval} rule (copied, never called):
     * newest first, only DECIDED rows, a superseded AUTOMATED decision skipped, a REFER (send-back) lifts nothing
     * beneath it; the first left is binding when it approves, else null.
     */
    private CreditDecision bindingDecision(String ref) {
        for (CreditDecision d : decisions.findByApplicationReferenceOrderByCreatedAtDesc(ref)) {
            if (!"DECIDED".equals(d.getStatus())) continue;
            if ("AUTOMATED".equals(d.getDecisionMode())
                    && decisions.findFirstByApplicationReferenceAndSupersedesDecisionIdOrderByIdAsc(ref, d.getId())
                    .isPresent()) {
                continue;
            }
            if ("REFER".equals(d.getOutcome())) continue;
            boolean approval = "APPROVE".equals(d.getOutcome()) || "CONDITIONAL_APPROVE".equals(d.getOutcome());
            return approval ? d : null;
        }
        return null;
    }

    /**
     * An e-signed instrument is stored under its e-sign request ({@code EsignSigned} / the request's ref), not under the
     * deal. It is the deal's only when that request, read in-process, is COMPLETED and recorded THIS document (id and
     * sha256) as its signed artefact, and both its generated document and its execution package name the deal. An
     * unknown request, another deal's request or any other document under the request is false (the caller's 409).
     * A request whose provider has since re-delivered a DIFFERENT outcome ({@code redeliveryDiffers}: the status stays
     * COMPLETED, the dispute is only recorded) no longer backs a filing: 409 CHARGE_FILING_INSTRUMENT_SIGNATURE_DISPUTED
     * naming the request, at prepare and again at approval (both run {@link #gather}).
     */
    private boolean esignedInstrumentOfDeal(StoredDocument meta, Long instrumentId, String ref) {
        if (!ESIGN_SIGNED_SUBJECT.equals(meta.getSubjectType()) || meta.getSubjectRef() == null) return false;
        EsignRequest r = esignRequests.findByRequestRef(meta.getSubjectRef()).orElse(null);
        if (r == null || !EsignService.COMPLETED.equals(r.getStatus()) || !instrumentId.equals(r.getSignedDocumentId())
                || r.getSignedSha256() == null || !r.getSignedSha256().equalsIgnoreCase(meta.getSha256())) {
            return false;
        }
        GeneratedDocument g = generatedDocs.findById(r.getGeneratedDocumentId()).orElse(null);
        if (g == null || !ref.equals(g.getApplicationReference())) return false;
        ExecutionPackage p = r.getExecutionRef() == null ? null
                : executionPackages.findByExecRef(r.getExecutionRef()).orElse(null);
        if (p == null || !ref.equals(p.getSubjectRef())) return false;
        if (r.isRedeliveryDiffers()) {
            throw ApiException.conflict("CHARGE_FILING_INSTRUMENT_SIGNATURE_DISPUTED: document " + instrumentId
                    + " is the signed artefact of e-sign request " + r.getRequestRef() + ", whose provider has since "
                    + "stated a different outcome; resolve the e-sign dispute before a charge is filed on it");
        }
        return true;
    }

    /** Steps 3-5: the remote reads (strict, 502), the instrument (DMS) and the deadline (strict rule read). */
    private Facts gather(String ref, Long collateralId, String kind, String filingKind, LocalDate createdOn,
                         BigDecimal amount, String currency, Long instrumentId) {
        ChargeFilingReads.ApplicationDto app;
        List<ChargeFilingReads.CollateralDto> collaterals;
        try {
            app = reads.application(ref);
        } catch (ChargeFilingReads.Unavailable u) {
            throw ChargeFilingReads.badGateway(u, "the application");
        }
        if ("WITHDRAWN".equals(app.status())) {
            throw ApiException.conflict("APPLICATION_WITHDRAWN: application " + ref + " is withdrawn; no charge is "
                    + "filed for it");
        }
        if (app.jurisdiction() == null || app.jurisdiction().isBlank() || app.counterpartyRef() == null) {
            throw ApiException.conflict("CHARGE_FILING_DEAL_NOT_STATED: application " + ref + " does not state its "
                    + "jurisdiction and counterparty; nothing was prepared");
        }
        try {
            collaterals = reads.collaterals(ref);
        } catch (ChargeFilingReads.Unavailable u) {
            throw ChargeFilingReads.badGateway(u, "the deal's collaterals");
        }
        ChargeFilingReads.CollateralDto col = null;
        for (ChargeFilingReads.CollateralDto c : collaterals) if (collateralId.equals(c.id())) col = c;
        if (col == null) {
            throw ApiException.notFound("CHARGE_FILING_COLLATERAL_NOT_ON_DEAL: collateral " + collateralId
                    + " is not a collateral of " + ref);
        }
        ChargeFilingReads.ChargorDto chargor;
        try {
            chargor = reads.chargor(app.counterpartyRef());
        } catch (ChargeFilingReads.Unavailable u) {
            throw ChargeFilingReads.badGateway(u, "the chargor");
        }
        // 4. the instrument, in decision's own DMS
        String notServed = dms.notServedBecause(instrumentId);
        if (notServed != null) {
            throw ApiException.conflict("CHARGE_FILING_INSTRUMENT_NOT_SERVED: document " + instrumentId
                    + " is not served (" + notServed + ")");
        }
        StoredDocument meta = dms.metadata(instrumentId);
        if (meta == null || SUBJECT.equals(meta.getSubjectType())
                || !(ref.equals(meta.getSubjectRef()) || esignedInstrumentOfDeal(meta, instrumentId, ref))) {
            throw ApiException.conflict("CHARGE_FILING_INSTRUMENT_NOT_THE_DEALS: document " + instrumentId
                    + " is not an instrument of deal " + ref + " (a filing's own payload or answer is never one)");
        }
        String sha = sha256(dms.retrieveInternal(instrumentId).content());
        if (meta.getSha256() != null && !meta.getSha256().equalsIgnoreCase(sha)) {
            throw ApiException.conflict("CHARGE_FILING_INSTRUMENT_NOT_SERVED: document " + instrumentId
                    + "'s bytes no longer match its stored sha256");
        }
        // 5. the deadline, strictly
        List<ChargeFilingRuleReader.Rule> rs;
        List<ChargeFilingRuleReader.Skipped> skipped = new ArrayList<>();
        try {
            rs = rules.readStrict(skipped);
        } catch (ChargeFilingReads.Unavailable u) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "CHARGE_FILING_RULES_UNAVAILABLE: the CHARGE_FILING_RULE "
                    + "records could not be read (" + u.reason() + "); nothing was prepared");
        }
        // a record that decides nothing but says it covers this filing refuses it: never "not governed"
        List<String> covering = new ArrayList<>();
        for (ChargeFilingRuleReader.Skipped sk : skipped) {
            if (sk.mayCover(kind, app.jurisdiction(), filingKind, chargor.legalForm(), col.collateralType())) {
                covering.add(sk.text());
            }
        }
        if (!covering.isEmpty()) {
            throw ApiException.conflict("CHARGE_FILING_RULE_NOT_USABLE: " + HumanText.list(covering) + " "
                    + (covering.size() == 1 ? "says it covers" : "say they cover") + " this filing but "
                    + (covering.size() == 1 ? "is" : "are") + " not usable; fix or retire the record; nothing was "
                    + "prepared");
        }
        ChargeFilingRuleReader.Deadline deadline = ChargeFilingRuleReader.resolve(rs, kind, app.jurisdiction(),
                filingKind, chargor.legalForm(), col.collateralType(), createdOn);
        Map<String, Object> fp = new LinkedHashMap<>();
        fp.put("applicationRef", ref);
        fp.put("jurisdiction", app.jurisdiction());
        fp.put("counterpartyRef", app.counterpartyRef());
        fp.put("chargor", chargorMap(app, chargor));
        fp.put("asset", assetMap(col));
        fp.put("registryKind", kind);
        fp.put("filingKind", filingKind);
        fp.put("createdOn", createdOn.toString());
        // numeric value only: the stored column comes back at its own scale (25000000 for 25000000.00)
        fp.put("securedAmount", amount.signum() == 0 ? "0" : amount.stripTrailingZeros().toPlainString());
        fp.put("currency", currency);
        fp.put("instrumentDocumentId", instrumentId);
        fp.put("instrumentSha256", sha);
        fp.put("deadlineBasis", deadline.basis());
        fp.put("dueDate", deadline.dueDate() == null ? null : deadline.dueDate().toString());
        fp.put("ruleKey", deadline.ruleKey());
        fp.put("ruleVersion", deadline.ruleVersion());
        String fingerprint;
        try {
            fingerprint = sha256(mapper.writeValueAsBytes(fp));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
        return new Facts(app, col, chargor, sha, deadline, fingerprint);
    }

    private static Map<String, Object> chargorMap(ChargeFilingReads.ApplicationDto app,
                                                  ChargeFilingReads.ChargorDto c) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("counterpartyRef", app.counterpartyRef());
        if (c.legalName() != null) m.put("legalName", c.legalName());
        if (c.legalForm() != null) m.put("legalForm", c.legalForm());
        if (c.registrationIdentifier() != null) m.put("registrationIdentifier", c.registrationIdentifier());
        return m;
    }

    /** The asset quoted verbatim from origination: a field origination does not state is absent, never invented. */
    private static Map<String, Object> assetMap(ChargeFilingReads.CollateralDto c) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("collateralId", c.id());
        if (c.collateralType() != null) m.put("collateralType", c.collateralType());
        if (c.description() != null) m.put("description", c.description());
        if (c.location() != null) m.put("location", c.location());
        if (c.registryAssetId() != null) m.put("registryAssetId", c.registryAssetId());
        if (c.chargeRanking() != null) m.put("chargeRanking", c.chargeRanking());
        return m;
    }

    /** {@code helix.charge-filing/1}, in a fixed key order. */
    private byte[] payloadBytes(String reference, String kind, String filingKind, String filerReference, Facts f,
                                LocalDate createdOn, BigDecimal amount, String currency, Long instrumentId) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("contract", CONTRACT);
        p.put("filingKey", reference);
        p.put("registryKind", kind);
        p.put("filingKind", filingKind);
        p.put("jurisdiction", f.app().jurisdiction());
        if (filerReference != null) p.put("filerReference", filerReference);
        p.put("chargor", chargorMap(f.app(), f.chargor()));
        p.put("asset", assetMap(f.collateral()));
        Map<String, Object> charge = new LinkedHashMap<>();
        charge.put("createdOn", createdOn.toString());
        charge.put("securedAmount", amount.toPlainString());
        charge.put("currency", currency);
        Map<String, Object> instrument = new LinkedHashMap<>();
        instrument.put("documentId", instrumentId);
        instrument.put("sha256", f.instrumentSha256());
        charge.put("instrument", instrument);
        p.put("charge", charge);
        p.put("applicationRef", f.app().reference() == null ? null : f.app().reference());
        try {
            return mapper.writeValueAsString(p).getBytes(StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    /** The filer reference of the ONE valid record covering this filing, else none (the payload omits it). */
    private static String filerReference(Map<String, FilingEndpointRegistry.Entry> reg, String kind, String jur,
                                         String filingKind) {
        FilingEndpointPolicy hit = null;
        int n = 0;
        for (FilingEndpointRegistry.Entry e : reg.values()) {
            if (e.mayCover(kind, jur)) {
                n++;
                if (e.valid() && e.policy().covers(kind, jur, filingKind)) hit = e.policy();
            }
        }
        return n == 1 && hit != null ? hit.filerReference() : null;
    }

    private Map<String, FilingEndpointRegistry.Entry> readRegistry() {
        try {
            return registry.readStrict();
        } catch (ChargeFilingReads.Unavailable u) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "CHARGE_FILING_REGISTRY_UNAVAILABLE: the FILING_ENDPOINT "
                    + "records could not be read (" + u.reason() + "); nothing was done");
        }
    }

    private void payloadUnused(Long docId, String reference, String ref, String why) {
        try {
            audit.system(PRINCIPAL, "CHARGE_FILING_PAYLOAD_UNUSED", SUBJECT, reference, "The payload document "
                    + docId + " stored for a filing of " + ref + " is not used: " + why,
                    Map.of("payloadDocumentId", docId, "applicationRef", ref, "reason", cut(why, 500)));
        } catch (RuntimeException e) {
            org.slf4j.LoggerFactory.getLogger(ChargeFilingService.class).warn(
                    "the unused payload document {} of {} could not be audited ({})", docId, ref, e.toString());
        }
    }

    // ================================================================== approve, reject, withdraw

    public Map<String, Object> approve(String reference, String actor, String reason) {
        String who = requirePerson(actor, "approve a charge filing");
        directory.require(who, ProtectedAction.CHARGE_FILING_APPROVE);
        ChargeFilingRow r = row(reference);
        ChargeFiling pre = r.filing();
        if (ActorIdentity.same(who, pre.getPreparedBy())) {
            throw ApiException.forbiddenAutonomy("You prepared charge filing " + reference
                    + " — another person approves it");
        }
        if (!PREPARED.equals(pre.getStatus())) {
            throw ApiException.conflict("CHARGE_FILING_NOT_PREPARED: filing " + reference + " is " + pre.getStatus()
                    + "; only a PREPARED filing is approved");
        }
        // the decision of record and every quoted fact again, outside the transaction
        tx.executeWithoutResult(st -> {
            if (bindingDecision(pre.getApplicationRef()) == null) {
                throw ApiException.conflict("CHARGE_FILING_DECISION_NOT_APPROVED: deal " + pre.getApplicationRef()
                        + " no longer has a binding approval of record; the filing is not approved");
            }
        });
        Facts now = gather(pre.getApplicationRef(), pre.getCollateralId(), pre.getRegistryKind(), pre.getFilingKind(),
                LocalDate.parse(pre.getChargeCreatedOn()), pre.getSecuredAmount(), pre.getCurrency(),
                pre.getInstrumentDocId());
        String notServed = dms.notServedBecause(pre.getPayloadDocId());
        if (notServed != null) {
            throw ApiException.conflict("CHARGE_FILING_PAYLOAD_NOT_SERVED: the filing's payload document "
                    + pre.getPayloadDocId() + " is not served (" + notServed + ")");
        }
        String payloadSha = sha256(dms.retrieveInternal(pre.getPayloadDocId()).content());
        String why = reason == null || reason.isBlank() ? null : cut(reason.strip(), 2000);
        tx.executeWithoutResult(st -> {
            keyedLock.lock(LOCK, r.lockKey());
            ChargeFiling f = filings.findById(r.id()).orElseThrow();
            if (!PREPARED.equals(f.getStatus())) {
                throw ApiException.conflict("CHARGE_FILING_NOT_PREPARED: filing " + reference + " is "
                        + f.getStatus() + "; only a PREPARED filing is approved");
            }
            // round 2 (u4a-outbox-4): a decision written while the remote reads ran is seen under the charge's lock
            decisionAndCadChecks(f.getApplicationRef());
            if (!now.fingerprint().equals(f.getFactsFingerprint())) {
                throw ApiException.conflict("CHARGE_FILING_INPUTS_MOVED: a fact the filing quotes (the deal, the "
                        + "collateral, the chargor, the instrument or the deadline rule) has changed since it was "
                        + "prepared; reject it and prepare a new one");
            }
            if (!payloadSha.equals(f.getPayloadSha256())) {
                throw ApiException.conflict("CHARGE_FILING_PAYLOAD_CHANGED: the payload document no longer matches "
                        + "the pinned sha256 " + f.getPayloadSha256());
            }
            Instant at = Instant.now();
            f.setStatus(QUEUED);
            f.setNextAttemptAt(at);
            f.setDecidedBy(who);
            f.setDecidedAt(at);
            f.setDecideReason(why);
            f.setLastReason(cut("approved by " + who + (why == null ? "" : ": " + why), 2000));
            f.setUpdatedAt(at);
            filings.save(f);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("reference", reference);
            detail.put("preparedBy", f.getPreparedBy());
            detail.put("payloadSha256", f.getPayloadSha256());
            if (why != null) detail.put("reason", why);
            audit.human(who, "CHARGE_FILING_APPROVED", SUBJECT, reference, "Charge filing " + reference
                    + " approved and queued for the " + f.getRegistryKind(), detail);
        });
        return view(filings.findById(r.id()).orElseThrow(), true);
    }

    public Map<String, Object> reject(String reference, String actor, String reason) {
        String who = requirePerson(actor, "reject a charge filing");
        String why = requireReason(reason, "reject a charge filing");
        directory.require(who, ProtectedAction.CHARGE_FILING_APPROVE);
        ChargeFilingRow r = row(reference);
        if (ActorIdentity.same(who, r.filing().getPreparedBy())) {
            throw ApiException.forbiddenAutonomy("You prepared charge filing " + reference
                    + " — another person rejects it (the preparer withdraws it)");
        }
        return end(r, who, why, REJECTED, "CHARGE_FILING_REJECTED", "rejected");
    }

    public Map<String, Object> withdraw(String reference, String actor, String reason) {
        String who = requirePerson(actor, "withdraw a charge filing");
        String why = requireReason(reason, "withdraw a charge filing");
        directory.require(who, ProtectedAction.CHARGE_FILING_PREPARE);
        ChargeFilingRow r = row(reference);
        if (!ActorIdentity.same(who, r.filing().getPreparedBy())) {
            throw ApiException.forbiddenAutonomy("Only the preparer of charge filing " + reference + " ("
                    + r.filing().getPreparedBy() + ") withdraws it; another person rejects it");
        }
        return end(r, who, why, WITHDRAWN, "CHARGE_FILING_WITHDRAWN", "withdrawn");
    }

    /** REJECTED / WITHDRAWN under the charge's lock: the live key is released, the due-date item stays OPEN (D15). */
    private Map<String, Object> end(ChargeFilingRow r, String who, String why, String target, String event,
                                    String verb) {
        tx.executeWithoutResult(st -> {
            keyedLock.lock(LOCK, r.lockKey());
            ChargeFiling f = filings.findById(r.id()).orElseThrow();
            if (!PREPARED.equals(f.getStatus())) {
                if (QUEUED.equals(f.getStatus()) || CLAIMABLE.contains(f.getStatus())
                        || TERMINAL.contains(f.getStatus())) {
                    throw ApiException.conflict("CHARGE_FILING_ALREADY_QUEUED: filing " + f.getReference() + " is "
                            + f.getStatus() + "; once approved it is decided by the registry, not " + verb);
                }
                throw ApiException.conflict("CHARGE_FILING_NOT_PREPARED: filing " + f.getReference() + " is "
                        + f.getStatus() + "; only a PREPARED filing is " + verb);
            }
            Instant at = Instant.now();
            f.setStatus(target);
            f.setLiveKey(null);
            f.setDecidedBy(who);
            f.setDecidedAt(at);
            f.setDecideReason(why);
            f.setLastReason(cut(verb + " by " + who + ": " + why, 2000));
            f.setUpdatedAt(at);
            filings.save(f);
            audit.human(who, event, SUBJECT, f.getReference(), "Charge filing " + f.getReference() + " " + verb
                    + ": " + why + (f.getDueDate() == null ? "" : " (the charge is still unfiled; its due date "
                    + f.getDueDate() + " still runs)"), Map.of("reference", f.getReference(), "reason", why));
        });
        return view(filings.findById(r.id()).orElseThrow(), true);
    }

    // ================================================================== requeue

    public Map<String, Object> requeue(String reference, String actor, String reason) {
        String who = requirePerson(actor, "requeue a charge filing");
        String why = requireReason(reason, "requeue a charge filing");
        directory.require(who, ProtectedAction.CHARGE_FILING_OPERATE);
        ChargeFilingRow r = row(reference);
        tx.executeWithoutResult(st -> {
            keyedLock.lock(LOCK, r.lockKey());
            ChargeFiling f = filings.findById(r.id()).orElseThrow();
            if (!REQUEUEABLE.contains(f.getStatus())) {
                throw ApiException.conflict("CHARGE_FILING_NOT_REQUEUEABLE: filing " + reference + " is "
                        + f.getStatus() + "; only a " + String.join(", ", REQUEUEABLE) + " filing can be requeued");
            }
            String prior = f.getStatus();
            int priorAttempts = f.getAttempts();
            Instant at = Instant.now();
            f.setStatus(PENDING);
            f.setAttempts(0);
            f.setNextAttemptAt(null);
            f.setRequeuedBy(who);
            f.setRequeueReason(why);
            f.setLastReason(cut("requeued by " + who + " from " + prior + ": " + why, 2000));
            f.setUpdatedAt(at);
            filings.save(f);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("reference", reference);
            detail.put("endpoint", f.getEndpointCode() == null ? "not pinned" : f.getEndpointCode());
            detail.put("priorStatus", prior);
            detail.put("priorAttempts", priorAttempts);
            detail.put("reason", why);
            audit.human(who, "CHARGE_FILING_REQUEUED", SUBJECT, reference, "Charge filing " + reference
                    + " requeued from " + prior + " (the same key and bytes): " + why, detail);
        });
        return view(filings.findById(r.id()).orElseThrow(), true);
    }

    // ================================================================== reads

    public List<Map<String, Object>> list(String actor, String applicationRef, String status) {
        requireReader(actor);
        List<ChargeFiling> rows = applicationRef == null || applicationRef.isBlank() ? filings.findAllByOrderByIdDesc()
                : filings.findByApplicationRefOrderByIdAsc(applicationRef.strip());
        List<Map<String, Object>> out = new ArrayList<>();
        for (ChargeFiling f : rows) {
            if (status != null && !status.isBlank() && !status.strip().equalsIgnoreCase(f.getStatus())) continue;
            out.add(view(f, false));
        }
        return out;
    }

    public Map<String, Object> get(String reference, String actor) {
        requireReader(actor);
        return view(row(reference).filing(), true);
    }

    /**
     * Every filing of the deal with ONE delivery state and ONE deadline state (the endpoint register read strictly,
     * 502 on an outage). Never an empty list where a filing exists.
     */
    public Map<String, Object> coverage(String actor, String applicationRef) {
        requireReader(actor);
        String ref = text(applicationRef, "applicationRef");
        Map<String, FilingEndpointRegistry.Entry> reg = readRegistry();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationRef", ref);
        out.put("endpointsInForce", new ArrayList<>(reg.keySet()));
        List<Map<String, Object>> lines = new ArrayList<>();
        LocalDate today = LocalDate.now();
        for (ChargeFiling f : filings.findByApplicationRefOrderByIdAsc(ref)) {
            Map<String, Object> l = new LinkedHashMap<>();
            l.put("reference", f.getReference());
            l.put("collateralId", f.getCollateralId());
            l.put("registryKind", f.getRegistryKind());
            l.put("filingKind", f.getFilingKind());
            l.put("deliveryState", f.getStatus());
            l.put("deliveryReason", f.getLastReason());
            l.put("endpoint", f.getEndpointCode());
            Map<String, Object> d = deadline(f, today);
            l.put("deadlineState", d.get("state"));
            l.put("deadline", d);
            lines.add(l);
        }
        out.put("filings", lines);
        out.put("state", lines.isEmpty() ? "NO_FILING" : "STATED");
        return out;
    }

    /**
     * Tier 2: for every collateral of the deal × every ACTIVE rule that covers the deal's jurisdiction, the chargor's
     * legal form and the collateral type, the live or last filing of record, else NOT_PREPARED. Read only; rules,
     * origination and counterparty unreadable are 502.
     */
    public Map<String, Object> required(String actor, String applicationRef) {
        requireReader(actor);
        String ref = text(applicationRef, "applicationRef");
        ChargeFilingReads.ApplicationDto app;
        List<ChargeFilingReads.CollateralDto> cols;
        ChargeFilingReads.ChargorDto chargor;
        List<ChargeFilingRuleReader.Skipped> skipped = new ArrayList<>();
        List<ChargeFilingRuleReader.Rule> rs;
        try {
            app = reads.application(ref);
            cols = reads.collaterals(ref);
            chargor = app.counterpartyRef() == null ? null : reads.chargor(app.counterpartyRef());
        } catch (ChargeFilingReads.Unavailable u) {
            throw ChargeFilingReads.badGateway(u, "the deal");
        }
        try {
            rs = rules.readStrict(skipped);
        } catch (ChargeFilingReads.Unavailable u) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "CHARGE_FILING_RULES_UNAVAILABLE: the CHARGE_FILING_RULE "
                    + "records could not be read (" + u.reason() + ")");
        }
        String legalForm = chargor == null ? null : chargor.legalForm();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationRef", ref);
        out.put("jurisdiction", app.jurisdiction());
        out.put("chargorLegalForm", legalForm == null ? "NOT_STATED" : legalForm);
        if (!skipped.isEmpty()) {
            List<String> notUsed = new ArrayList<>();
            for (ChargeFilingRuleReader.Skipped sk : skipped) if (!notUsed.contains(sk.text())) notUsed.add(sk.text());
            out.put("rulesNotUsed", notUsed);
        }
        List<Map<String, Object>> lines = new ArrayList<>();
        for (ChargeFilingReads.CollateralDto c : cols) {
            Set<String> seen = new HashSet<>();
            for (ChargeFilingRuleReader.Rule r : rs) {
                if (legalForm == null || !r.policy().covers(r.policy().registryKind(), app.jurisdiction(),
                        r.policy().filingKind(), legalForm, c.collateralType())) {
                    continue;
                }
                Map<String, Object> l = new LinkedHashMap<>();
                l.put("collateralId", c.id());
                l.put("collateralType", c.collateralType());
                l.put("registryKind", r.policy().registryKind());
                l.put("filingKind", r.policy().filingKind());
                l.put("ruleKey", r.policy().key());
                l.put("ruleVersion", r.version());
                l.put("daysFromCreation", r.policy().daysFromCreation());
                List<ChargeFiling> of = filings
                        .findByApplicationRefAndCollateralIdAndRegistryKindAndFilingKindOrderByIdAsc(ref, c.id(),
                                r.policy().registryKind(), r.policy().filingKind());
                ChargeFiling live = null;
                for (ChargeFiling f : of) if (f.getLiveKey() != null) live = f;
                ChargeFiling last = live != null ? live : (of.isEmpty() ? null : of.get(of.size() - 1));
                if (last == null) {
                    l.put("state", "NOT_PREPARED");
                    l.put("reason", "no filing has been prepared; the due date is stated once a person states the "
                            + "charge's creation date");
                } else {
                    l.put("state", last.getStatus());
                    l.put("filingReference", last.getReference());
                    l.put("deadline", deadline(last, LocalDate.now()));
                }
                if (seen.add(r.policy().registryKind() + "/" + r.policy().filingKind() + "/" + r.policy().key())) {
                    lines.add(l);
                }
            }
        }
        out.put("required", lines);
        return out;
    }

    /** The deadline block of one filing: {@code dueDate, basis, ruleKey, ruleVersion, state}. */
    private Map<String, Object> deadline(ChargeFiling f, LocalDate today) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("dueDate", f.getDueDate());
        d.put("basis", f.getDeadlineBasis());
        d.put("ruleKey", f.getRuleKey());
        d.put("ruleVersion", f.getRuleVersion());
        String state;
        if (f.getDueDate() == null) {
            state = ChargeFilingRuleReader.BASIS_AMBIGUOUS.equals(f.getDeadlineBasis()) ? "RULE_AMBIGUOUS"
                    : "DEADLINE_NOT_GOVERNED";
        } else {
            LocalDate due = LocalDate.parse(f.getDueDate());
            if (REGISTERED.equals(f.getStatus())) {
                LocalDate on = f.getRegisteredOn() == null ? null : LocalDate.parse(f.getRegisteredOn());
                state = on != null && !on.isAfter(due) ? "REGISTERED_ON_TIME" : "REGISTERED_LATE";
            } else if (!latestOfKey(f)) {
                state = "SUPERSEDED";
                d.put("reason", "a later filing of the same charge carries its deadline");
            } else if (today.isAfter(due)) {
                state = "OVERDUE";
                d.put("daysOverdue", ChronoUnit.DAYS.between(due, today));
            } else {
                state = "ON_TIME";
                d.put("daysLeft", ChronoUnit.DAYS.between(today, due));
            }
        }
        d.put("state", state);
        return d;
    }

    private boolean latestOfKey(ChargeFiling f) {
        List<ChargeFiling> all = filings.findByApplicationRefAndCollateralIdAndRegistryKindAndFilingKindOrderByIdAsc(
                f.getApplicationRef(), f.getCollateralId(), f.getRegistryKind(), f.getFilingKind());
        return !all.isEmpty() && all.get(all.size() - 1).getId().equals(f.getId());
    }

    Map<String, Object> view(ChargeFiling f, boolean withAttempts) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("reference", f.getReference());
        m.put("applicationRef", f.getApplicationRef());
        m.put("collateralId", f.getCollateralId());
        m.put("counterpartyRef", f.getCounterpartyRef());
        m.put("jurisdiction", f.getJurisdiction());
        m.put("registryKind", f.getRegistryKind());
        m.put("filingKind", f.getFilingKind());
        m.put("chargeCreatedOn", f.getChargeCreatedOn());
        m.put("securedAmount", f.getSecuredAmount() == null ? null : f.getSecuredAmount().toPlainString());
        m.put("currency", f.getCurrency());
        m.put("instrumentDocumentId", f.getInstrumentDocId());
        m.put("instrumentSha256", f.getInstrumentSha256());
        m.put("payloadDocumentId", f.getPayloadDocId());
        m.put("payloadSha256", f.getPayloadSha256());
        m.put("status", f.getStatus());
        m.put("live", f.getLiveKey() != null);
        m.put("endpointCode", f.getEndpointCode());
        m.put("attempts", f.getAttempts());
        m.put("nextAttemptAt", f.getNextAttemptAt() == null ? null : f.getNextAttemptAt().toString());
        m.put("lastReason", f.getLastReason());
        m.put("registryReference", f.getRegistryReference());
        m.put("registeredOn", f.getRegisteredOn());
        m.put("errorCodes", f.getErrorCodes() == null ? List.of() : List.of(f.getErrorCodes().split(",")));
        m.put("preparedBy", f.getPreparedBy());
        m.put("preparedAt", f.getPreparedAt() == null ? null : f.getPreparedAt().toString());
        m.put("decidedBy", f.getDecidedBy());
        m.put("decidedAt", f.getDecidedAt() == null ? null : f.getDecidedAt().toString());
        m.put("decideReason", f.getDecideReason());
        m.put("requeuedBy", f.getRequeuedBy());
        m.put("requeueReason", f.getRequeueReason());
        m.put("taskMirrored", f.getTaskMirroredAt() != null);
        m.put("overdueNoticedAt", f.getOverdueNoticedAt() == null ? null : f.getOverdueNoticedAt().toString());
        m.put("deadline", deadline(f, LocalDate.now()));
        m.put("createdAt", f.getCreatedAt() == null ? null : f.getCreatedAt().toString());
        m.put("updatedAt", f.getUpdatedAt() == null ? null : f.getUpdatedAt().toString());
        if (withAttempts) {
            List<Map<String, Object>> as = new ArrayList<>();
            List<Long> evidence = new ArrayList<>();
            List<Map<String, Object>> lateAnswers = new ArrayList<>();
            for (ChargeFilingAttempt a : attempts.findByFilingIdOrderByIdAsc(f.getId())) {
                String late = lateAnswerOf(a);
                if (late != null) {
                    Map<String, Object> l = new LinkedHashMap<>();
                    l.put("attemptNo", a.getAttemptNo());
                    l.put("answer", late);
                    l.put("decisive", DECISIVE_ANSWERS.contains(late));
                    l.put("httpStatus", a.getHttpStatus());
                    l.put("responseSha256", a.getResponseSha256());
                    l.put("evidenceDocId", a.getEvidenceDocId());
                    lateAnswers.add(l);
                }
                Map<String, Object> x = new LinkedHashMap<>();
                x.put("attemptNo", a.getAttemptNo());
                x.put("startedAt", a.getStartedAt() == null ? null : a.getStartedAt().toString());
                x.put("finishedAt", a.getFinishedAt() == null ? null : a.getFinishedAt().toString());
                x.put("endpointHost", a.getEndpointHost());
                x.put("httpStatus", a.getHttpStatus());
                x.put("outcome", a.getOutcome());
                x.put("reason", a.getReason());
                x.put("responseSha256", a.getResponseSha256());
                x.put("evidenceDocId", a.getEvidenceDocId());
                if (a.getEvidenceDocId() != null) evidence.add(a.getEvidenceDocId());
                as.add(x);
            }
            m.put("attemptHistory", as);
            m.put("evidenceDocumentIds", evidence);
            m.put("lateAnswers", lateAnswers);
        }
        return m;
    }

    // ================================================================== gates + helpers

    private record ChargeFilingRow(long id, String lockKey, ChargeFiling filing) {
    }

    /** The row's id and lock key as scalar projections, then the row (read again under the lock by each act). */
    private ChargeFilingRow row(String reference) {
        String r = reference == null ? "" : reference.strip();
        Long id = filings.idOf(r).orElseThrow(() -> ApiException.notFound("No charge filing " + r));
        String lockKey = filings.lockKeyOf(id).orElseThrow(() -> ApiException.notFound("No charge filing " + r));
        return new ChargeFilingRow(id, lockKey, filings.findById(id).orElseThrow());
    }

    private String requirePerson(String actor, String act) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required to " + act);
        String a = actor.strip();
        personGate.requirePerson(a, act);
        return a;
    }

    private static String requireReason(String reason, String act) {
        if (reason == null || reason.isBlank()) throw ApiException.badRequest("A reason is required to " + act);
        return cut(reason.strip(), 2000);
    }

    /** A person holding any of the three charge-filing authorities. */
    private void requireReader(String actor) {
        String a = requirePerson(actor, "read charge filings");
        Set<String> roles = directory.rolesFor(a);
        if (roles == null) return;   // fail-open posture with no snapshot: allowed, as ActorDirectory.require allows
        Set<String> permitted = new HashSet<>();
        for (ProtectedAction p : List.of(ProtectedAction.CHARGE_FILING_PREPARE, ProtectedAction.CHARGE_FILING_APPROVE,
                ProtectedAction.CHARGE_FILING_OPERATE)) {
            permitted.addAll(directory.allowedRolesFor(p));
        }
        if (roles.stream().noneMatch(permitted::contains)) {
            throw ApiException.forbiddenAutonomy("Actor '" + a + "' holds no charge-filing authority (needs one of "
                    + com.helix.common.web.HumanText.sorted(permitted) + ")");
        }
    }

    private static String text(String v, String name) {
        if (v == null || v.isBlank()) throw ApiException.badRequest(name + " is required");
        return v.strip();
    }
}
