package com.helix.origination.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.fieldpolicy.FieldPolicyService;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.model.Enums.ApplicationStatus;
import com.helix.common.model.Enums.DocumentType;
import com.helix.common.util.References;
import com.helix.common.web.ApiException;
import com.helix.common.workflow.WorkflowClient;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import com.helix.origination.dto.Dtos.AddCollateralRequest;
import com.helix.origination.dto.Dtos.AddFacilityRequest;
import com.helix.origination.dto.Dtos.AddSublimitRequest;
import com.helix.origination.dto.Dtos.CellView;
import com.helix.origination.dto.Dtos.CollateralView;
import com.helix.origination.dto.Dtos.CreateApplicationRequest;
import com.helix.origination.dto.Dtos.CreditCollateral;
import com.helix.origination.dto.Dtos.CreditFacility;
import com.helix.origination.dto.Dtos.CreditInputs;
import com.helix.origination.dto.Dtos.DealEnvelope;
import com.helix.origination.dto.Dtos.FacilityView;
import com.helix.origination.dto.Dtos.InterchangeabilityGroupView;
import com.helix.origination.dto.Dtos.OverrideRequest;
import com.helix.origination.dto.Dtos.PeriodFinancials;
import com.helix.origination.dto.Dtos.SublimitView;
import com.helix.origination.dto.Dtos.PeriodAnalysis;
import com.helix.origination.dto.Dtos.SpreadAnalysis;
import com.helix.origination.dto.Dtos.SpreadFromExtractionRequest;
import com.helix.origination.dto.Dtos.SpreadRequest;
import com.helix.origination.dto.Dtos.SpreadVersionDetail;
import com.helix.origination.dto.Dtos.SpreadVersionView;
import com.helix.origination.dto.Dtos.UpdateCollateralRequest;
import com.helix.origination.dto.Dtos.UpdateFacilityRequest;
import com.helix.origination.dto.Dtos.UpdateSublimitRequest;
import com.helix.origination.dto.Dtos.UploadDocumentRequest;
import com.helix.origination.dto.LockVerdict;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.DocExtraction;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.FinancialPeriod;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.ProposedFacility;
import com.helix.origination.entity.SpreadCell;
import com.helix.origination.entity.SpreadVersion;
import com.helix.origination.entity.Sublimit;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.DocExtractionRepository;
import com.helix.origination.repo.DocumentRepository;
import com.helix.origination.repo.FinancialPeriodRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.repo.ProposedFacilityRepository;
import com.helix.origination.repo.SpreadCellRepository;
import com.helix.origination.repo.SpreadVersionRepository;
import com.helix.origination.repo.SublimitRepository;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.stream.Collectors;

import java.time.Instant;
import java.time.LocalDate;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

@Service
public class OriginationService {

    private static final Logger log = LoggerFactory.getLogger(OriginationService.class);

    /** Override beyond this fraction of the extracted value is "material" (PRD §4, US-4.1). */
    private static final double MATERIAL_THRESHOLD = 0.10;

    /** Allowed origin markers on the spread version timeline. */
    private static final Set<String> SPREAD_VERSION_SOURCES = Set.of("MANUAL", "DOC_INTEL", "RESUBMISSION", "FINEXTRACT");

    /**
     * Sentinel written into {@code spread_cells.confidence} for a cell that has NO extraction
     * confidence at all. It exists because the column is {@code float NOT NULL} (V1 baseline) and
     * SQLite cannot relax a NOT NULL without a table rebuild, so absence has to be encoded inside
     * the column's own domain.
     *
     * <p>A confidence is a probability in {@code [0, 1]}; {@code -1} is outside that domain and can
     * therefore never collide with a stated one. In particular {@code 0.0} stays available and keeps
     * its own meaning — "scored, and all but certainly wrong" — which is NOT the same statement as
     * "nobody scored this". An absent figure must never read as a zero one, nor a zero as absent.
     *
     * <p>Read it through {@link #statedConfidence(SpreadCell)}, never directly: every read boundary
     * (the {@link CellView} display DTO and the CSV export) must publish {@code null} / an empty
     * cell for an unscored line rather than a number.
     */
    private static final double CONFIDENCE_ABSENT = -1.0;

    /**
     * The confidence a human or an extractor actually STATED for this cell, or {@code null} when
     * none was ever stated (see {@link #CONFIDENCE_ABSENT}).
     *
     * <p>This is the single reader of the raw column. It exists so that "no confidence" travels to
     * every consumer as absence instead of being rendered as a plausible-looking measurement.
     */
    private static Double statedConfidence(SpreadCell c) {
        double raw = c.getConfidence();
        return raw < 0 ? null : raw;
    }

    /**
     * The deal STRUCTURE (facilities / collaterals / sublimits) may be freely edited or deleted only
     * during the pre-sanction structuring phase. Once the proposal is submitted for approval or
     * sanctioned, the structure of record is frozen and any change must go through the governed
     * post-sanction amendment path ({@link #applyAmendment}) — so edits are rejected past these
     * statuses with a 409. (PENDING_APPROVAL and everything after is out of bounds; RETURNED, a send-back,
     * is back in.) This is only the STATUS half. Since the lifecycle round a routed / decided deal's status
     * is DERIVED from the decision of record (basis LIFECYCLE, {@code ApplicationLifecycleService}); for
     * that basis the decision read in {@link #assertStructureLockOpen} runs FIRST and this half is the
     * in-transaction race guard behind it, worded from the decision (LIFECYCLE-PLAN §3.5).
     */
    private static final Set<String> STRUCTURE_EDITABLE_STATUSES = Set.of(
            ApplicationStatus.DRAFT.name(), ApplicationStatus.INTAKE.name(),
            ApplicationStatus.SPREADING.name(), ApplicationStatus.RATING.name(),
            ApplicationStatus.CAPITAL.name(), ApplicationStatus.PRICING.name(),
            // A deal sent back (DECIDED REFER, LIFECYCLE-PLAN §3.5 / Correction #3) is reworked: its
            // structure and financials are editable again until the re-route.
            ApplicationStatus.RETURNED.name());

    /** {@code status_basis}: the status was derived from decision-service's history (LIFECYCLE-PLAN §2.1). */
    public static final String BASIS_LIFECYCLE = "LIFECYCLE";
    /** {@code status_basis}: origination's own act (create / spread / a human WITHDRAWN). */
    public static final String BASIS_ORIGINATION = "ORIGINATION";
    /** {@code status_basis}: the fenced test-stack ADMIN PATCH fixture. */
    public static final String BASIS_ADMIN_PATCH = "ADMIN_PATCH";

    /** The statuses before a route, from which a ROUTED / DECIDED event may move the deal. */
    public static boolean isEditableStatus(String status) {
        return STRUCTURE_EDITABLE_STATUSES.contains(status);
    }

    private static boolean lifecycleBasis(LoanApplication app) {
        return app != null && BASIS_LIFECYCLE.equals(app.getStatusBasis()) && app.getStatusDecisionId() != null;
    }

    /** "PENDING_APPROVAL" / "DECIDED, APPROVE" / … — the decision label a LIFECYCLE status stands for. */
    private static String lifecycleLabel(String status) {
        if (status == null) return "not stated";
        return switch (status) {
            case "APPROVED" -> "DECIDED, APPROVE";
            case "CONDITIONALLY_APPROVED" -> "DECIDED, CONDITIONAL_APPROVE";
            case "DECLINED" -> "DECIDED, DECLINE";
            case "RETURNED" -> "DECIDED, REFER";
            default -> status;
        };
    }

    private final LoanApplicationRepository applications;
    private final DocumentRepository documents;
    private final FinancialPeriodRepository periods;
    private final SpreadCellRepository cells;
    private final ProposedFacilityRepository facilities;
    private final CollateralRepository collaterals;
    private final SublimitRepository sublimits;
    private final SpreadVersionRepository spreadVersions;
    private final DocExtractionRepository extractions;
    private final DocumentClassifier classifier;
    /** Governed DMS lane (helix-common) — stores the raw uploaded bytes + sha256/metadata. */
    private final DocumentStoreService documentStore;
    /** Real text extraction (PDFBox / UTF-8 / config-gated OCR) from the uploaded bytes. */
    private final TextExtractionService textExtraction;
    private final AuditService audit;
    /** The app's Jackson mapper — serialises the append-only spread version snapshots. */
    private final ObjectMapper json;
    /** Optional best-effort hook into workflow-service; bean is absent when the URL isn't configured. */
    private final WorkflowClient workflow;
    /** Level-1 financial-analysis currency normalisation source (shared FX table with limit-service). */
    private final com.helix.origination.client.FxRatesClient fx;
    /** Configurable chart-of-accounts augmentation (extra input/derived lines + ratios). */
    private final com.helix.origination.client.FinancialTemplateClient financialTemplates;
    /** Borrower sector lookup (counterparty-service) — pinned on the application at create. */
    private final com.helix.origination.client.CounterpartyClient counterparties;
    /** Governed LLM SPI (default {@code none} → deterministic fallback everywhere). */
    private final LlmClient llm;
    /** Config-driven dynamic screen behaviour (FIELD_POLICY). Conditional bean — present only
     *  when helix.config-service.base-url is set — so it is read via ObjectProvider and is a
     *  no-op when absent / on a config outage (fail-open; default byte-identical to today). */
    private final ObjectProvider<FieldPolicyService> fieldPolicy;
    /** AI-governance off-switch for the FINANCIAL_EXTRACTION capability (AI-drafted spread). */
    private final com.helix.common.governance.AiGovernanceClient governance;
    /**
     * Programmatic transactions for the financials-mutating entry points ({@link #spread},
     * {@link #spreadFromExtraction}, {@link #overrideCell}). Their decision-service read must run
     * BEFORE the write transaction opens: the pool holds one SQLite connection, and an HTTP round
     * trip inside the transaction would hold it — and every other writer — for the call's duration.
     */
    private final TransactionTemplate tx;
    /** decision-service, read for the financials lock (is this deal routed or decided?). */
    private final RestClient decisionService;

    public OriginationService(LoanApplicationRepository applications, DocumentRepository documents,
                              FinancialPeriodRepository periods, SpreadCellRepository cells,
                              ProposedFacilityRepository facilities, CollateralRepository collaterals,
                              SublimitRepository sublimits, SpreadVersionRepository spreadVersions,
                              DocExtractionRepository extractions,
                              DocumentClassifier classifier,
                              DocumentStoreService documentStore, TextExtractionService textExtraction,
                              AuditService audit, ObjectMapper json,
                              com.helix.origination.client.FxRatesClient fx,
                              com.helix.origination.client.FinancialTemplateClient financialTemplates,
                              com.helix.origination.client.CounterpartyClient counterparties,
                              LlmClient llm,
                              ObjectProvider<FieldPolicyService> fieldPolicy,
                              com.helix.common.governance.AiGovernanceClient governance,
                              PlatformTransactionManager txm,
                              @Value("${helix.decision-service.base-url:${DECISION_SERVICE_URL:http://localhost:8085}}")
                              String decisionBaseUrl,
                              @Autowired(required = false) WorkflowClient workflow) {
        this.tx = new TransactionTemplate(txm);
        // Explicit timeouts: the lock read is fail-CLOSED, so an unresponsive decision-service must
        // fail one request quickly (502) rather than stall it on the JDK's effectively-infinite default.
        this.decisionService = HelixRestClients.named("origination.decision-locks")
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1))
                .defaults(java.time.Duration.ofSeconds(3), java.time.Duration.ofSeconds(5))
                .build(decisionBaseUrl);
        this.counterparties = counterparties;
        this.llm = llm;
        this.fieldPolicy = fieldPolicy;
        this.governance = governance;
        this.applications = applications;
        this.documents = documents;
        this.periods = periods;
        this.cells = cells;
        this.facilities = facilities;
        this.collaterals = collaterals;
        this.sublimits = sublimits;
        this.spreadVersions = spreadVersions;
        this.extractions = extractions;
        this.classifier = classifier;
        this.documentStore = documentStore;
        this.textExtraction = textExtraction;
        this.financialTemplates = financialTemplates;
        this.audit = audit;
        this.json = json;
        this.fx = fx;
        this.workflow = workflow;
    }

    // ---------------------------------------------------------------- application

    /** Theme I: the source-channel checks and the cross-channel duplicate notice (absent in a slice test). */
    @Autowired(required = false)
    private com.helix.origination.intake.ChannelSupport channelSupport;

    @Transactional
    public LoanApplication create(CreateApplicationRequest req, String actor) {
        return createApplication(req, actor, null, false);
    }

    /**
     * Theme I: an application delivered by a channel's intake ({@code ChannelIntakeService}), in the intake's own
     * transaction. {@link #create}'s body (one helper), with the channel's external reference set and
     * {@code APPLICATION_CREATED} stamped SYSTEM under the channel's API client — no person in the bank created it.
     */
    @Transactional
    public LoanApplication createFromIntake(CreateApplicationRequest req, String externalRef, String channelPrincipal) {
        return createApplication(req, channelPrincipal, externalRef, true);
    }

    private LoanApplication createApplication(CreateApplicationRequest req, String actor, String externalRef,
                                              boolean fromIntake) {
        // Config-driven dynamic screen behaviour: enforce the ORIGINATION_APPLICATION field
        // policy (conditional-required + static-required) server-side BEFORE persisting. This is
        // the authoritative gate — client-side visibility is convenience only and cannot bypass
        // it. Fail-open: no bean / no FIELD_POLICY master / config outage ⇒ no-op (today's behaviour).
        FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp != null) {
            Map<String, Object> submitted = new LinkedHashMap<>();
            submitted.put("facilityType", req.facilityType());
            submitted.put("requestedAmount", req.requestedAmount());
            submitted.put("currency", req.currency());
            submitted.put("tenorMonths", req.tenorMonths());
            submitted.put("purpose", req.purpose());
            submitted.put("collateralType", req.collateralType());
            submitted.put("collateralValue", req.collateralValue());
            submitted.put("secured", req.secured());
            // Org hierarchy I (U1): the branch, so a FIELD_POLICY version can govern it (the shipped list names no rule).
            submitted.put("branchCode", req.branchCode());
            fp.enforce("ORIGINATION_APPLICATION", submitted);
        }

        LoanApplication app = new LoanApplication();
        app.setReference(References.forDeal());
        app.setCounterpartyId(req.counterpartyId());
        app.setCounterpartyRef(req.counterpartyRef());
        app.setCounterpartyName(req.counterpartyName());
        app.setJurisdiction(req.jurisdiction());
        app.setSegment(req.segment());
        // Pin the borrower's sector so sector-specific templates resolve downstream.
        app.setSector(counterparties.sectorFor(req.counterpartyRef()));
        app.setFacilityType(req.facilityType());
        app.setRequestedAmount(req.requestedAmount());
        app.setCurrency(req.currency());
        app.setTenorMonths(req.tenorMonths());
        app.setPurpose(req.purpose());
        app.setCollateralType(req.collateralType());
        app.setCollateralValue(req.collateralValue() == null ? 0.0 : req.collateralValue());
        app.setSecured(req.secured());
        if (req.scheme() != null && !req.scheme().isBlank()) {
            String scheme = req.scheme().trim().toUpperCase(java.util.Locale.ROOT);
            if (!scheme.matches("[A-Z0-9_\\-]{2,80}")) {
                throw ApiException.badRequest("scheme must be 2-80 letters, digits, '_' or '-'");
            }
            app.setScheme(scheme);
        }
        if (req.sourceChannel() != null && !req.sourceChannel().isBlank()) {
            // U3a: the first-party channel is set only by the bank's own page (through the intake); a person's create
            // never labels a deal PORTAL. The intake's own write runs this helper too, hence !fromIntake.
            if (!fromIntake && com.helix.common.ingest.ChannelIntakePolicy.isFirstParty(req.sourceChannel())) {
                throw ApiException.badRequest("PORTAL_CHANNEL_RESERVED: the source channel '" + req.sourceChannel().strip()
                        + "' is set only by the bank's application page");
            }
            if (channelSupport == null) {
                throw ApiException.badRequest("sourceChannel cannot be checked against the CHANNEL code list here");
            }
            app.setSourceChannel(channelSupport.requireActiveChannel(req.sourceChannel()));
        }
        if (fromIntake) {
            app.setSourceExternalRef(externalRef);
        }
        // Org hierarchy I (U1): checked against ORG_UNIT by the create endpoint, outside this transaction.
        app.setBranchCode(com.helix.common.org.OrgStructurePolicy.normaliseCode(req.branchCode()));
        app.setStatus(ApplicationStatus.INTAKE.name());
        app.setStatusBasis(BASIS_ORIGINATION);
        app.setStatusChangedAt(java.time.Instant.now());
        app.setStatusAttributedTo(actor);
        LoanApplication saved = applications.save(app);

        // The application carries a "primary" proposed facility for backward compatibility.
        // Additional facilities (term + working capital + LC line …) are added via /facilities.
        ProposedFacility primary = new ProposedFacility();
        primary.setApplicationId(saved.getId());
        primary.setReference(References.forFacility());
        primary.setOrdinal(0);
        primary.setPrimary(true);
        primary.setFacilityType(req.facilityType());
        primary.setAmount(req.requestedAmount());
        primary.setCurrency(req.currency());
        primary.setTenorMonths(req.tenorMonths());
        primary.setPurpose(req.purpose());
        facilities.save(primary);

        if (req.collateralType() != null && !req.collateralType().isBlank()
                && req.collateralValue() != null && req.collateralValue() > 0) {
            Collateral c = new Collateral();
            c.setApplicationId(saved.getId());
            c.setFacilityId(primary.getId());
            // Obligor anchor: purely derived from the deal (never invented) so obligor-scoped
            // collateral reads — the 360 and the obligor monitoring scan — see deal-scoped assets
            // as well as independently-held ones. Writes no figure.
            c.setCounterpartyRef(saved.getCounterpartyRef());
            c.setCounterpartyName(saved.getCounterpartyName());
            c.setCollateralType(req.collateralType().toUpperCase());
            c.setDescription("Primary collateral · " + req.collateralType());
            c.setMarketValue(req.collateralValue());
            c.setHaircut(defaultHaircut(req.collateralType()));
            c.setPerfectionStatus("IN_PROGRESS");
            collaterals.save(c);
        }

        if (fromIntake) {
            Map<String, Object> created = new LinkedHashMap<>();
            created.put("segment", req.segment());
            created.put("jurisdiction", req.jurisdiction());
            created.put("sourceChannel", saved.getSourceChannel());
            created.put("sourceExternalRef", saved.getSourceExternalRef());
            audit.system(actor, "APPLICATION_CREATED", "Application", saved.getReference(),
                    "Received %s facility of %.0f %s through the %s channel's intake".formatted(
                            req.facilityType(), req.requestedAmount(), req.currency(), saved.getSourceChannel()),
                    created);
        } else {
            audit.human(actor, "APPLICATION_CREATED", "Application", saved.getReference(),
                    "Created %s facility of %.0f %s for %s".formatted(
                            req.facilityType(), req.requestedAmount(), req.currency(), req.counterpartyName()),
                    Map.of("segment", req.segment(), "jurisdiction", req.jurisdiction()));
        }
        // Best-effort lifecycle materialisation in workflow-service. Outage / mismatched
        // pack must never break origination — the WorkflowClient swallows + logs.
        // Review fix (a-correctness-6): only once the application has COMMITTED. Writes follow this in the caller's
        // transaction (the intake's documents, its row and guard, the duplicate notice below); materialising inside it
        // left an ACTIVE workflow instance for a deal reference that a later failure rolled back.
        if (workflow != null) {
            Map<String, Object> facts = new java.util.LinkedHashMap<>();
            facts.put("facilityType", saved.getFacilityType());
            facts.put("requestedAmount", saved.getRequestedAmount());
            facts.put("currency", saved.getCurrency());
            if (saved.getSector() != null) facts.put("sector", saved.getSector());
            if (saved.getScheme() != null) facts.put("scheme", saved.getScheme());
            String reference = saved.getReference();
            Runnable materialise = () -> workflow.materialise(reference, req.jurisdiction(), req.segment(), actor, facts,
                    "system.origination-service");
            if (TransactionSynchronizationManager.isSynchronizationActive()) {
                TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                    @Override
                    public void afterCommit() {
                        materialise.run();
                    }
                });
            } else {
                materialise.run();
            }
        }
        // Theme I: the same counterparty already has an open application under another (or an unstated) channel — one
        // internal notice per pair to the RM of record (the channel is never told). Recorded in this transaction.
        if (channelSupport != null) {
            channelSupport.noticeCrossChannelDuplicates(saved);
        }
        return saved;
    }

    private double defaultHaircut(String type) {
        return switch (type == null ? "" : type.toUpperCase()) {
            case "CASH" -> 0.0;
            case "GOVT_SECURITIES" -> 0.02;
            case "EQUITY_LISTED" -> 0.25;
            case "PROPERTY" -> 0.40;
            case "RECEIVABLES" -> 0.50;
            default -> 0.30;
        };
    }

    @Transactional(readOnly = true)
    public List<LoanApplication> list() {
        return applications.findAll();
    }

    @Transactional(readOnly = true)
    public List<LoanApplication> listByCounterparty(String counterpartyRef) {
        return applications.findByCounterpartyRef(counterpartyRef);
    }

    @Transactional(readOnly = true)
    public LoanApplication get(String reference) {
        return applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));
    }

    // The status PATCH (WITHDRAW_ONLY / ADMIN modes) and every derived status write live in
    // ApplicationLifecycleService (LIFECYCLE-PLAN §2.4, §3): no caller types a lifecycle-owned status.

    // ---------------------------------------------------------------- documents

    @Transactional
    public Document uploadDocument(String reference, UploadDocumentRequest req, String actor) {
        LoanApplication app = get(reference);
        DocumentClassifier.Classification c = classifier.classify(req.fileName(), req.declaredType());
        // The type LABEL and confidence come from the deterministic keyword classifier. When the
        // classifier is UNSURE (confidence below the auto-route threshold — i.e. the document is
        // already routed to human review) and an external model is configured, the model may
        // suggest a better label from the EXISTING DocumentType set. The confidence and the
        // needs-review routing stay 100% deterministic; the model only ever picks an allowed
        // label. Provider 'none' (default) or an invalid/unusable reply → the keyword label,
        // byte-identical to today.
        String classifiedType = c.type().name();
        boolean llmDrafted = false;
        String llmModel = null;
        if (c.confidence() < DocumentClassifier.AUTO_ROUTE_THRESHOLD) {
            LlmResult r = llmClassify(req.fileName(), req.declaredType(), c.type(), reference);
            if (r.usable()) {
                DocumentType picked = parseDocumentType(r.text());
                if (picked != null) {
                    classifiedType = picked.name();
                    llmDrafted = true;
                    llmModel = r.model();
                }
            }
        }
        Document doc = new Document();
        doc.setApplicationId(app.getId());
        doc.setFileName(req.fileName());
        doc.setDeclaredType(req.declaredType());
        doc.setClassifiedType(classifiedType);
        doc.setClassificationConfidence(c.confidence());
        doc.setNeedsReview(c.confidence() < DocumentClassifier.AUTO_ROUTE_THRESHOLD);
        Document saved = documents.save(doc);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("type", classifiedType);
        detail.put("confidence", c.confidence());
        detail.put("needsReview", saved.isNeedsReview());
        if (llmDrafted) {
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
        }
        // ATTRIBUTION: llmDrafted is set only inside the r.usable() + parseDocumentType != null
        // branch, which is itself reached only when the keyword classifier was UNSURE. So it is false
        // for every auto-routed document even with a provider configured, and false for all of them
        // with provider=none — the label is then the deterministic keyword classifier's.
        audit.advisory(llmDrafted, "document-intelligence", "DOCUMENT_CLASSIFIED", "Application", reference,
                "Classified %s as %s (%.2f)%s".formatted(req.fileName(), classifiedType, c.confidence(),
                        saved.isNeedsReview() ? " — routed to review" : " — auto-routed"),
                detail);
        return saved;
    }

    /**
     * U2c review fix U2C-6: the governed OCR language list for documents about to be uploaded, read BEFORE the upload's
     * write transaction (this method is not transactional; the strict read is 502 when the list cannot be read, before
     * anything is written). Hand the answer to {@link #uploadDocumentFile} / {@link #uploadDocumentFromIntake}.
     */
    public TextExtractionService.OcrLanguagesRead ocrLanguagesBeforeUpload(
            java.util.Collection<TextExtractionService.FileRef> files) {
        return textExtraction.ocrLanguagesBeforeStore(files, TextExtractionService.StoreAct.UPLOAD);
    }

    /**
     * REAL file upload for document capture. Unlike {@link #uploadDocument} (a filename-only
     * record kept for the seed + e2e_smoke), this accepts the actual file bytes:
     * <ol>
     *   <li>stores the bytes in the governed DMS ({@link DocumentStoreService#store}) — captures
     *       the DMS id + content sha256 (the DMS itself stamps {@code DOCUMENT_STORED});</li>
     *   <li>extracts the document's real text via {@link TextExtractionService} (PDFBox / UTF-8 /
     *       config-gated OCR) — fail-soft, never throws;</li>
     *   <li>classifies from BOTH the filename AND the extracted text (content wins when the name
     *       is unhelpful);</li>
     *   <li>persists the {@link Document} row (classification exactly as the legacy path, plus the
     *       real-capture columns) and stamps TWO events for the two acts that happened: a
     *       two-branch {@code DOCUMENT_CLASSIFIED} for the classification decision (AI when
     *       {@code llmClassify} actually relabelled it, SYSTEM/engine otherwise — same shape as the
     *       sibling {@link #uploadDocument}) and a HUMAN {@code DOCUMENT_UPLOADED} for the upload.</li>
     * </ol>
     * The extracted text is later used by doc-intelligence to derive fields FROM the document; the
     * governance invariant is untouched — extraction stays a SUGGESTED, human-confirmed advisory
     * that never writes an authoritative figure.
     *
     * <p>U2c review fix U2C-6: {@code ocr} is the OCR language list read before this transaction ({@link
     * #ocrLanguagesBeforeUpload}); it is never read here. A null is the "not read" value: a document that would need
     * tesseract is stored with no OCR run and a note saying why.
     */
    @Transactional
    public Document uploadDocumentFile(String reference, org.springframework.web.multipart.MultipartFile file,
                                       String declaredType, String actor, TextExtractionService.OcrLanguagesRead ocr) {
        get(reference);
        if (file == null || file.isEmpty()) {
            throw ApiException.badRequest("file part is required");
        }
        byte[] bytes;
        try {
            bytes = file.getBytes();
        } catch (java.io.IOException e) {
            throw ApiException.badRequest("could not read uploaded file: " + e.getMessage());
        }
        String fileName = file.getOriginalFilename() == null || file.getOriginalFilename().isBlank()
                ? "upload.bin" : file.getOriginalFilename();
        return uploadDocumentBytes(reference, fileName, file.getContentType(), bytes, declaredType, actor, false, ocr);
    }

    /**
     * Theme I: a document a channel delivered with its intake (base64 in the envelope), in the intake's transaction.
     * {@link #uploadDocumentFile}'s body (one helper); the DMS store and {@code DOCUMENT_UPLOADED} are stamped SYSTEM
     * under the channel's API client. U2c review fix U2C-6: {@code ocr} is the OCR language list read before the
     * intake's write transaction ({@link #ocrLanguagesBeforeUpload}); it is never read here (a null is "not read").
     */
    @Transactional
    public Document uploadDocumentFromIntake(String reference, String fileName, String contentType, byte[] bytes,
                                             String declaredType, String channelPrincipal,
                                             TextExtractionService.OcrLanguagesRead ocr) {
        if (bytes == null || bytes.length == 0) throw ApiException.badRequest("a document's content is empty");
        return uploadDocumentBytes(reference, fileName == null || fileName.isBlank() ? "upload.bin" : fileName,
                contentType, bytes, declaredType, channelPrincipal, true, ocr);
    }

    private Document uploadDocumentBytes(String reference, String fileName, String contentType, byte[] bytes,
                                         String declaredType, String actor, boolean fromIntake,
                                         TextExtractionService.OcrLanguagesRead ocr) {
        LoanApplication app = get(reference);

        // 1) Store the raw bytes in the governed DMS (sha256 + backend + opaque key). This is
        //    deterministic byte storage; it stamps its own DOCUMENT_STORED audit event (HUMAN for a person's upload,
        //    SYSTEM for a channel's intake).
        StoredDocument stored = fromIntake
                ? documentStore.storeAsService("Application", reference, fileName, contentType, bytes, actor)
                : documentStore.store("Application", reference, fileName, contentType, bytes, actor);

        // 2) Extract the document's REAL text (fail-soft: any error -> empty text + a note).
        //    E1: a document the integrity gate quarantined (a matched malware signature, or unscanned under the
        //    fail-closed setting) is not read for its content: no text, so doc-intel yields NO_SOURCE_TEXT for it.
        String quarantined = documentStore.notServedBecause(stored.getId());
        TextExtractionService.ExtractedText extracted = quarantined != null
                ? new TextExtractionService.ExtractedText("", 0, "QUARANTINED", false, quarantined)
                : textExtraction.extract(fileName, contentType, bytes, ocr);

        // 3) Classify from BOTH the filename AND the extracted content.
        DocumentClassifier.Classification c = classifier.classify(fileName, declaredType, extracted.text());
        String classifiedType = c.type().name();
        boolean llmDrafted = false;
        String llmModel = null;
        if (c.confidence() < DocumentClassifier.AUTO_ROUTE_THRESHOLD) {
            LlmResult r = llmClassify(fileName, declaredType, c.type(), reference);
            if (r.usable()) {
                DocumentType picked = parseDocumentType(r.text());
                if (picked != null) {
                    classifiedType = picked.name();
                    llmDrafted = true;
                    llmModel = r.model();
                }
            }
        }

        // 4) Persist the Document row (classification as the legacy path + the real-capture columns).
        Document doc = new Document();
        doc.setApplicationId(app.getId());
        doc.setFileName(fileName);
        doc.setDeclaredType(declaredType);
        doc.setClassifiedType(classifiedType);
        doc.setClassificationConfidence(c.confidence());
        doc.setNeedsReview(c.confidence() < DocumentClassifier.AUTO_ROUTE_THRESHOLD);
        doc.setStoredDocId(stored.getId());
        doc.setExtractedText(extracted.text() == null || extracted.text().isBlank() ? null : extracted.text());
        doc.setExtractionMethod(extracted.method());
        doc.setOcrUsed(extracted.ocrUsed());
        doc.setPageCount(extracted.pageCount());
        doc.setSha256(stored.getSha256());
        doc.setSizeBytes((long) bytes.length);
        doc.setContentType(stored.getContentType());
        Document saved = documents.save(doc);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("storedDocId", stored.getId());
        detail.put("sha256", stored.getSha256());
        detail.put("sizeBytes", bytes.length);
        detail.put("extractionMethod", extracted.method());
        detail.put("pageCount", extracted.pageCount());
        detail.put("ocrUsed", extracted.ocrUsed());
        if (extracted.ocrLanguages() != null) detail.put("ocrLanguages", extracted.ocrLanguages());
        detail.put("classifiedType", classifiedType);
        detail.put("confidence", c.confidence());
        detail.put("needsReview", saved.isNeedsReview());
        if (extracted.note() != null) {
            detail.put("extractionNote", extracted.note());
        }
        // The classification DECISION is attributed on its own DOCUMENT_CLASSIFIED event below —
        // not as an llmDrafted key buried in this human act's detail. This points a reader of the
        // upload act at the event that carries that attribution.
        detail.put("classificationEvent", "DOCUMENT_CLASSIFIED");

        // ---- TWO ACTS, TWO EVENTS -------------------------------------------------------------
        // (a) The CLASSIFICATION. When the keyword classifier was unsure, llmClassify may have
        //     replaced `classifiedType` above — a routing-consequential value: the classified type
        //     decides which doc-intel extractor runs (DocIntelligenceService#extract switches on
        //     doc.getClassifiedType()) and which checks apply. Recording that only as an
        //     `llmDrafted` key inside the HUMAN upload event UNDER-CLAIMED a real model decision:
        //     the trail carried no AI attribution for it anywhere. The sibling filename-only path
        //     (#uploadDocument) already stamps a two-branch DOCUMENT_CLASSIFIED; this path now
        //     stamps the same one.
        //
        //     ATTRIBUTION: llmDrafted is this method's OWN observation — set only inside the
        //     r.usable() + parseDocumentType != null branch, itself reached only when the keyword
        //     classifier scored below AUTO_ROUTE_THRESHOLD. So it is false for every auto-routed
        //     document even with a provider configured, and false for all of them on the shipped
        //     provider=none default, where the label is the deterministic classifier's.
        Map<String, Object> classDetail = new LinkedHashMap<>();
        classDetail.put("documentId", saved.getId());
        classDetail.put("fileName", fileName);
        classDetail.put("storedDocId", stored.getId());
        if (declaredType != null && !declaredType.isBlank()) {
            classDetail.put("declaredType", declaredType);
        }
        classDetail.put("type", classifiedType);
        classDetail.put("deterministicType", c.type().name());
        classDetail.put("confidence", c.confidence());
        classDetail.put("needsReview", saved.isNeedsReview());
        classDetail.put("classifiedFrom", "FILENAME_AND_CONTENT");
        if (llmDrafted) {
            classDetail.put("llmDrafted", true);
            classDetail.put("llmModel", llmModel);
        }
        audit.advisory(llmDrafted, "document-intelligence", "DOCUMENT_CLASSIFIED", "Application", reference,
                "Classified %s as %s (%.2f)%s".formatted(fileName, classifiedType, c.confidence(),
                        saved.isNeedsReview() ? " — routed to review" : " — auto-routed"),
                classDetail);

        // (b) HUMAN accountability for the upload action itself (the DMS store already stamped
        //     DOCUMENT_STORED). The human really did upload this file, whoever classified it. A channel's intake is
        //     the channel's act (SYSTEM, its API client), never a person's.
        String uploadedSummary = "Uploaded '%s' (%d bytes, %s%s) classified %s (%.2f)%s".formatted(
                fileName, bytes.length, extracted.method(),
                extracted.pageCount() > 0 ? ", " + extracted.pageCount() + "p" : "",
                classifiedType, c.confidence(),
                saved.isNeedsReview() ? " — routed to review" : " — auto-routed");
        if (fromIntake) {
            audit.system(actor, "DOCUMENT_UPLOADED", "Application", reference, uploadedSummary, detail);
        } else {
            audit.human(actor, "DOCUMENT_UPLOADED", "Application", reference, uploadedSummary, detail);
        }
        return saved;
    }

    @Transactional(readOnly = true)
    public List<Document> documents(String reference) {
        return documents.findByApplicationId(get(reference).getId());
    }

    @Transactional
    public Document verifyDocument(Long docId, String actor) {
        Document doc = documents.findById(docId)
                .orElseThrow(() -> ApiException.notFound("No document: " + docId));
        doc.setVerified(true);
        doc.setVerifiedBy(actor);
        doc.setNeedsReview(false);
        return documents.save(doc);
    }

    // ---------------------------------------------------------------- financials lock (5.3.8)

    /**
     * Why this deal's status forbids rewriting its financials, or {@code null} when it does not.
     *
     * <p>The editable set is the structuring set ({@link #STRUCTURE_EDITABLE_STATUSES}, DRAFT ..
     * PRICING). Past it, the spread is the one rating, capital and pricing were computed from and the
     * approver saw; a re-spread replaced every period and cell and reset the deal to SPREADING, so one
     * click on an approved deal wiped its confirmed spread. RETURNED joins the set only once
     * helix-common carries it (P0-1a).
     *
     * <p>CAVEAT, stated rather than hidden: nothing in the product yet MOVES a deal's status past
     * PRICING (decision route/decide do not write origination, and the status PATCH is an unguarded
     * administrative write until P0-1a). So this half of the lock engages only on PATCH-typed
     * statuses; {@link #decisionLockReason} is the half that engages on a real routed deal.
     */
    private static String statusLockReason(LoanApplication app) {
        if (STRUCTURE_EDITABLE_STATUSES.contains(app.getStatus())) {
            return null;
        }
        if (lifecycleBasis(app)) {
            // A status DERIVED from the decision of record (LIFECYCLE-PLAN §3.5): worded from that decision,
            // as the decision half words it — this is the in-transaction race guard behind it.
            return ("FINANCIALS_LOCKED: deal %s has credit decision #%s (%s) — financials are locked once a "
                    + "deal is routed for approval: the approver is deciding on the spread of record, and it "
                    + "cannot be replaced, overridden or re-drafted underneath that decision.")
                    .formatted(app.getReference(), app.getStatusDecisionId(), lifecycleLabel(app.getStatus()));
        }
        return ("FINANCIALS_LOCKED: deal %s is %s — financials are locked past PRICING. The spread of "
                + "record that rating, capital and pricing were computed from cannot be replaced, "
                + "overridden or re-drafted once the deal is submitted for approval or decided.")
                .formatted(app.getReference(), app.getStatus());
    }

    /** 409 unless the deal's status still admits a financials edit (see {@link #statusLockReason}). */
    private static void assertFinancialsEditable(LoanApplication app) {
        String reason = statusLockReason(app);
        if (reason != null) {
            throw ApiException.conflict(reason);
        }
    }

    /**
     * The credit decision that locks this deal — its financials AND its structure — or {@code null}
     * when none does. FAIL-CLOSED: when decision-service cannot be read, the lock cannot be verified
     * and the read throws 502 rather than letting a write through on an unknown state.
     *
     * <p>It reads the WHOLE history ({@code GET /api/decisions/{ref}/history}, newest first), not the
     * latest row. Reading only the latest let a sanction be talked out of existence: decision-service
     * re-routes a deal that is already DECIDED APPROVE, so re-route + REFER put a DECIDED REFER on top
     * and the lock read "send-back — editable" over an approval that still stood underneath it. The
     * approved spread could then be replaced and the approved structure rewritten.
     *
     * <p>Locks:
     * <ul>
     *   <li>the LATEST decision PENDING_APPROVAL — routed, the approver is looking at THESE figures and
     *       THIS structure;</li>
     *   <li>a DECIDED APPROVE / CONDITIONAL_APPROVE / DECLINE ANYWHERE in the history. A sanction (or a
     *       decline) of record is not lifted by a later route or REFER; nothing in decision-service
     *       withdraws or supersedes one today, so none is skipped. A post-sanction change goes through
     *       the governed amendment path ({@link #applyAmendment}), not a re-route;</li>
     *   <li>any row whose status, or any DECIDED row whose outcome, this reader does not recognise.</li>
     * </ul>
     * Does NOT lock: an empty history (nothing routed); a DECIDED REFER with no binding decision beneath
     * it — today's stand-in for a send-back, which the adopted plan maps to RETURNED, the status that
     * rejoins the editable set (REVIEW-ASSESSMENT P0-1a, (h) 3 "a returned deal needs a rework path");
     * and a PENDING_APPROVAL row that is NOT the latest. {@code decide} acts on the latest row only, so
     * a re-route has orphaned the older one: nobody can decide it, and locking on it would leave a
     * referred deal locked with no way to rework it.
     *
     * <p>Must be called OUTSIDE the write transaction (see {@link #tx}).
     */
    private LockingDecision lockingDecision(String reference, String what) {
        List<?> rows;
        try {
            rows = decisionHistory(reference);
        } catch (DecisionHistoryUnreadable e) {
            throw lockUnverifiable(reference, what, e.getMessage());
        }
        Object latestId = null;
        for (int i = 0; i < rows.size(); i++) {
            if (!(rows.get(i) instanceof Map<?, ?> d)) {
                throw lockUnverifiable(reference, what, "decision history row " + i + " is not an object");
            }
            Object id = d.get("id");
            if (i == 0) {
                latestId = id;
            }
            String status = d.get("status") == null ? null : String.valueOf(d.get("status"));
            String outcome = d.get("outcome") == null ? null : String.valueOf(d.get("outcome"));
            LockingDecision row = new LockingDecision(id, status, outcome, d.get("routedExposure"), latestId);
            if ("PENDING_APPROVAL".equals(status)) {
                if (i == 0) {
                    return row;
                }
                continue;   // orphaned beneath a re-route: decide() can no longer reach it
            }
            if (!"DECIDED".equals(status)) {
                return row;   // a status this reader does not know: fail closed
            }
            String o = outcome == null ? "" : outcome.toUpperCase(Locale.ROOT);
            if ("REFER".equals(o)) {
                continue;     // a send-back: look beneath it for a sanction it cannot lift
            }
            return row;       // APPROVE / CONDITIONAL_APPROVE / DECLINE, or an outcome not known: locks
        }
        return null;
    }

    /**
     * decision-service's WHOLE credit-decision history for the deal ({@code GET /api/decisions/{ref}/history},
     * newest first) — the one read both the lock guards and the lifecycle derivation
     * ({@code ApplicationLifecycleService}) make. FAIL-CLOSED: any failure, a 404 included (the endpoint
     * answers an un-routed deal with an EMPTY list, so a 404 there is a mis-pointed base URL), and a null
     * body are {@link DecisionHistoryUnreadable} carrying the upstream's reason in human words. HTTP: call it
     * outside any transaction.
     */
    public List<?> decisionHistory(String reference) {
        List<?> rows;
        try {
            rows = decisionService.get().uri("/api/decisions/{ref}/history", reference).retrieve().body(List.class);
        } catch (Exception e) {
            throw new DecisionHistoryUnreadable(UpstreamErrors.reason("decision-service", e));
        }
        if (rows == null) {
            throw new DecisionHistoryUnreadable("empty response");
        }
        return rows;
    }

    /** decision-service's history could not be read; the message is the reason, in human words. */
    public static final class DecisionHistoryUnreadable extends RuntimeException {
        public DecisionHistoryUnreadable(String reason) {
            super(reason);
        }
    }

    /** One row of decision-service's history that locks the deal, and the id of the latest row. */
    private record LockingDecision(Object id, String status, String outcome, Object routedExposure,
                                   Object latestId) {
        String label() {
            return status + (outcome == null || "null".equals(outcome) ? "" : ", " + outcome);
        }

        /** Names the later row that does NOT lift this one, when the locking row is not the latest. */
        String supersededNote() {
            return latestId == null || String.valueOf(latestId).equals(String.valueOf(id)) ? ""
                    : " A later decision (#" + latestId + ") does not lift it — a sanction of record is changed "
                    + "through the approved amendment path, not by a re-route and send-back.";
        }
    }

    private static String financialsLockMessage(String reference, LockingDecision d) {
        return ("FINANCIALS_LOCKED: deal %s has credit decision #%s (%s) — financials are locked once a "
                + "deal is routed for approval: the approver is deciding on the spread of record, and it "
                + "cannot be replaced, overridden or re-drafted underneath that decision.%s")
                .formatted(reference, d.id(), d.label(), d.supersededNote());
    }

    private static String structureLockMessage(String reference, LockingDecision d) {
        return ("STRUCTURE_LOCKED: deal %s has credit decision #%s (%s, routed exposure %s) — the facility / "
                + "collateral / sublimit structure is locked once a deal is routed for approval: the DoA tier "
                + "was chosen on this structure, so it cannot be added to, edited or removed underneath that "
                + "decision. Before sanction a change goes back through a send-back (REFER) and a re-route; "
                + "after sanction, through the approved amendment path.%s")
                .formatted(reference, d.id(), d.label(),
                        d.routedExposure() instanceof Number n ? String.format(Locale.ROOT, "%.0f", n.doubleValue())
                                : d.routedExposure() == null ? "not recorded" : String.valueOf(d.routedExposure()),
                        d.supersededNote());
    }

    private static ApiException lockUnverifiable(String reference, String what, String why) {
        log.warn("The {} lock for {} cannot be verified — decision-service unreadable ({}); refusing the "
                + "write (fail-closed)", what, reference, why);
        return new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                ("decision-service is unreachable, so whether deal %s is routed or decided cannot be "
                + "established — the %s write is refused rather than allowed on an unverified "
                + "lock (%s)").formatted(reference, what, why));
    }

    /** Why decision-service's record forbids rewriting this deal's financials, or {@code null}. */
    private String decisionLockReason(String reference) {
        LockingDecision d = lockingDecision(reference, "financials");
        return d == null ? null : financialsLockMessage(reference, d);
    }

    /** 409 when decision-service records a locking decision; 502 when it cannot be read. */
    private void assertNoLockingDecision(String reference) {
        String reason = decisionLockReason(reference);
        if (reason != null) {
            throw ApiException.conflict(reason);
        }
    }

    /**
     * The financials lock as a PROBE, for a fail-soft caller that must skip rather than fail (the
     * confirm-time auto-draft): the reason the deal's financials may not be rewritten now, or
     * {@code null} when they may. An unreadable decision-service is reported as a reason (fail-closed),
     * never as "editable". Not transactional — call it outside any write transaction.
     */
    public String financialsLockReason(String reference) {
        LoanApplication app = applications.findByReference(reference).orElse(null);
        if (app == null) {
            return "No application: " + reference;
        }
        String reason = statusLockReason(app);
        if (lifecycleBasis(app)) {
            // LIFECYCLE basis (LIFECYCLE-PLAN §3.5): the decision half first, so its text is today's; the
            // status half answers only when the history cannot be read (or contradicts the status).
            try {
                String byDecision = decisionLockReason(reference);
                return byDecision != null ? byDecision : reason;
            } catch (ApiException e) {
                return reason != null ? reason : "LOCK_UNVERIFIABLE: " + e.getMessage();
            }
        }
        if (reason != null) {
            return reason;
        }
        try {
            return decisionLockReason(reference);
        } catch (ApiException e) {
            return "LOCK_UNVERIFIABLE: " + e.getMessage();
        }
    }

    // ---------------------------------------------------------------- the lock verdict (read)

    /** The rule {@link #locks} states, once — the write guards' own. */
    private static final String LOCK_RULE = "A structure write (facility / collateral / sublimit) and a financials "
            + "write (spread, override, doc-intel population) are refused 409 when the deal's status is past "
            + "PRICING, or when decision-service's history holds a locking credit decision: the latest row "
            + "PENDING_APPROVAL, or a DECIDED APPROVE / CONDITIONAL_APPROVE / DECLINE anywhere beneath later rows "
            + "(a DECIDED REFER does not lock; a row whose status or outcome is not recognised does). A history "
            + "that cannot be read refuses the write 502 — the lock is never assumed open.";

    /**
     * Origination's OWN verdict of this deal's structure and financials locks — the rules the write guards
     * enforce, evaluated by the SAME code ({@link #statusLockReason} / {@link #structureStatusLockReason} for
     * the status half, {@link #lockingDecision} with {@link #financialsLockMessage} /
     * {@link #structureLockMessage} for the decision half), so there is one owner of the rule and a reader
     * (the case view) never re-derives it. Read-only; writes nothing.
     *
     * <p>Fail-closed exactly as the guards are: when the status alone does not lock and decision-service's
     * history cannot be read, the verdict cannot be stated and the read is the guards' 502 — never "open".
     * When the status alone locks, the verdict does not depend on the history: it is still read for its
     * reason, and {@code decisionRecordRead} is false if it could not be. 404 for an unknown deal. Must be
     * called outside any transaction (the decision read is HTTP).</p>
     */
    public LockVerdict locks(String reference) {
        LoanApplication app = get(reference);
        String financialsByStatus = statusLockReason(app);
        String structureByStatus = structureStatusLockReason(app);
        boolean statusLocks = financialsByStatus != null || structureByStatus != null;
        LockingDecision d = null;
        boolean decisionRead = true;
        try {
            d = lockingDecision(reference, "structure / financials");
        } catch (ApiException e) {
            if (!statusLocks || e.getStatus() != org.springframework.http.HttpStatus.BAD_GATEWAY) {
                throw e;   // the guards' own fail-closed 502 (or a non-upstream failure): no verdict
            }
            decisionRead = false;
        }
        List<String> reasons = new ArrayList<>();
        // A LIFECYCLE status IS the decision of record (LIFECYCLE-PLAN §3.5): when the decision half locks,
        // the status half adds no second reason and the verdict's basis is DECISION. With no locking row
        // (a contradiction) or an unreadable history, the status half stands alone as STATUS, worded from
        // the decision the status was derived from, with decisionRecordRead stated.
        boolean statusHalfShown = statusLocks && !(lifecycleBasis(app) && d != null);
        if (statusHalfShown && structureByStatus != null) reasons.add(structureByStatus);
        if (statusHalfShown && financialsByStatus != null) reasons.add(financialsByStatus);
        if (d != null) {
            reasons.add(structureLockMessage(reference, d));
            reasons.add(financialsLockMessage(reference, d));
        }
        String basis = statusHalfShown && d != null ? "STATUS_AND_DECISION"
                : statusHalfShown ? "STATUS" : d != null ? "DECISION" : "OPEN";
        return new LockVerdict(app.getReference(), app.getStatus(),
                structureByStatus != null || d != null, financialsByStatus != null || d != null,
                List.copyOf(reasons), basis, d == null ? null : d.id(), d == null ? null : d.status(),
                d == null || d.outcome() == null || "null".equals(d.outcome()) ? null : d.outcome(),
                decisionRead, LOCK_RULE);
    }

    // ---------------------------------------------------------------- spreading

    /**
     * Builds (replaces) the deal's working spread. Refused with 409 once the financials are locked
     * (status past PRICING, or a routed / decided credit decision — see {@link #statusLockReason} and
     * {@link #decisionLockReason}), and with 502 when the decision-side lock cannot be verified.
     *
     * <p>The decision read runs BEFORE the write transaction; the status check runs first thing
     * INSIDE it, before a single period is deleted. A caller that writes the spread inside its OWN
     * transaction (FinExtract adoption) must not call this from inside it — the decision read would run
     * with the single SQLite connection held — but {@link #assertFinancialsLockOpenBeforeWrite} first,
     * outside it, then {@link #spreadAfterLockRead} inside it.
     */
    public SpreadAnalysis spread(String reference, SpreadRequest req, String actor) {
        assertFinancialsLockOpen(reference);
        return tx.execute(s -> spreadUnderLock(reference, req, actor));
    }

    /**
     * The pre-transaction half of the financials lock for a caller that writes the spread in its own
     * transaction (FinExtract adoption): the status check, then the decision-service history read —
     * an HTTP round trip, so it must run with NO transaction open, or the pool's single SQLite connection
     * stays checked out for the whole call and every other origination request queues behind it
     * (refute minor 8: adoption used to call {@link #spread} from inside its write transaction).
     * 409 / 502 exactly as {@link #spread}.
     *
     * @return true when the read ran outside any transaction — MEASURED at the call
     *         ({@link TransactionSynchronizationManager#isActualTransactionActive}), so a caller's audit
     *         states it rather than assumes it. A read made inside one still runs (and is logged).
     */
    public boolean assertFinancialsLockOpenBeforeWrite(String reference) {
        boolean inTransaction = TransactionSynchronizationManager.isActualTransactionActive();
        if (inTransaction) {
            log.warn("The financials lock read for {} is running INSIDE a transaction — the single SQLite "
                    + "connection is held for the decision-service round trip", reference);
        }
        assertFinancialsLockOpen(reference);
        return !inTransaction;
    }

    /**
     * The spread write, joining the caller's transaction, for a caller that has already made the
     * decision-side read with {@link #assertFinancialsLockOpenBeforeWrite} OUTSIDE it. The status lock is
     * re-checked inside, before a single period is deleted, so a PATCH racing in between cannot slip past.
     */
    public SpreadAnalysis spreadAfterLockRead(String reference, SpreadRequest req, String actor) {
        return tx.execute(s -> spreadUnderLock(reference, req, actor));
    }

    /**
     * The pre-transaction half of the lock: the cheap status check first (so a status-locked deal is
     * a 409 even while decision-service is down), then the decision-service read. The status is
     * checked AGAIN inside the write transaction, so a PATCH racing in between cannot slip past.
     */
    private void assertFinancialsLockOpen(String reference) {
        LoanApplication app = applications.findByReference(reference).orElse(null);
        if (lifecycleBasis(app)) {
            // LIFECYCLE basis (LIFECYCLE-PLAN §3.5): the decision half FIRST, so the refusal is today's
            // decision-worded text byte for byte; on a 502 the status half answers (a status-frozen deal is
            // still a 409 during a decision-service outage), worded from the decision of record.
            try {
                assertNoLockingDecision(reference);
            } catch (ApiException e) {
                String byStatus = statusLockReason(app);
                if (e.getStatus() == org.springframework.http.HttpStatus.BAD_GATEWAY && byStatus != null) {
                    throw ApiException.conflict(byStatus);
                }
                throw e;
            }
            assertFinancialsEditable(app);   // the history no longer locks but the status does: still 409
            return;
        }
        if (app != null) {
            assertFinancialsEditable(app);
        }
        assertNoLockingDecision(reference);
    }

    /** The spread builder proper. The caller has already checked the decision-side lock. */
    private SpreadAnalysis spreadUnderLock(String reference, SpreadRequest req, String actor) {
        LoanApplication app = get(reference);
        assertFinancialsEditable(app);
        // Replace any prior spread.
        List<FinancialPeriod> existing = periods.findByApplicationIdOrderByOrdinalAsc(app.getId());
        existing.forEach(p -> cells.deleteAll(cells.findByPeriodId(p.getId())));
        periods.deleteAll(existing);

        // ---- Level-1 currency: resolve the presentation currency every period is
        // normalised into. Explicit on the request, else the latest period's
        // native currency (request order: index 0 = latest).
        String presentationCurrency = req.presentationCurrency() != null && !req.presentationCurrency().isBlank()
                ? req.presentationCurrency().toUpperCase()
                : (req.periods().isEmpty() ? null
                        : req.periods().get(0).currency() == null ? null
                        : req.periods().get(0).currency().toUpperCase());

        // Resolve the configurable chart-of-accounts augmentation for this deal (extra
        // lines/ratios on top of the canonical chart). EMPTY when none/unreachable.
        com.helix.origination.client.FinancialTemplateClient.FinancialTemplate tmpl =
                financialTemplates.resolve(app.getJurisdiction(), app.getSector(), app.getSegment());

        // Request order is MOST-RECENT-FIRST (index 0 = latest); it always was, and it drove the
        // presentation-currency default and the trend direction. The cash-flow statement now makes
        // it load-bearing for a deterministic credit figure: it differences period i's balance sheet
        // against period i+1's, so an oldest-first submission would persist a fully SIGN-INVERTED
        // statement — and because the balance-sheet identity holds in either direction, the built-in
        // CF_UNEXPLAINED tie check would report the inverted statement as perfectly clean. So where
        // the periods state their dates, the order is CHECKED rather than trusted.
        //
        // Only a STRICTLY inverted pair is rejected. Two periods carrying the SAME period-end say
        // nothing about their order, so refusing them would be a false positive on a real, already
        // accepted shape (a restated comparative filed against the same balance-sheet date); and a
        // caller that states no date at all is not second-guessed either. The guard exists to catch
        // the one thing the dates CAN prove: an oldest-first list.
        for (int i = 0; i + 1 < req.periods().size(); i++) {
            java.time.LocalDate newer = parsePeriodEnd(req.periods().get(i).periodEnd());
            java.time.LocalDate older = parsePeriodEnd(req.periods().get(i + 1).periodEnd());
            if (newer != null && older != null && older.isAfter(newer)) {
                throw ApiException.badRequest(
                        ("Periods must be supplied MOST RECENT FIRST, but %s (period-end %s) is "
                        + "EARLIER than %s (period-end %s). Reverse the list — the order decides "
                        + "which period is the latest for rating and which balance sheet the "
                        + "cash-flow statement differences against.")
                        .formatted(req.periods().get(i).label(), newer,
                                req.periods().get(i + 1).label(), older));
            }
        }

        // The period LABEL is an identifier, not decoration: it keys the deal-level annualisation
        // map and the SPREAD_GENERATED audit detail (where a duplicate silently collapses two
        // periods into one factor), and it is the join column of the CSV export and the trend table
        // (where a duplicate makes two different periods' rows indistinguishable). Two periods
        // called the same thing is a data-entry error with no correct interpretation, so it is
        // refused rather than resolved arbitrarily.
        Set<String> seenLabels = new java.util.LinkedHashSet<>();
        for (var p : req.periods()) {
            String label = p.label() == null ? "" : p.label().trim();
            if (label.isEmpty()) {
                throw ApiException.badRequest(
                        "Every period must carry a label — it identifies the period in the ratio "
                        + "set, the trend table, the CSV export and the audit trail");
            }
            if (!seenLabels.add(label.toUpperCase(Locale.ROOT))) {
                throw ApiException.badRequest(
                        ("Two periods are labelled '%s'. A period label identifies the period in the "
                        + "annualisation record, the CSV export and the audit trail, so duplicates "
                        + "have no correct reading — label them distinctly (e.g. FY2024 / H1FY2025).")
                                .formatted(label));
            }
        }

        // An UPLOADED line may not claim a key the engine COMPUTES. The write loop below persists a
        // cell per entered key and then a cell per derived key, so a period that entered "EBITDA"
        // (or, now, "CAPEX") would carry TWO cells on that taxonomy key: the read paths take
        // whichever the repository happens to return first, so the grid, the ratio set and the
        // rating feed could each be reading a different one of the two. That hazard predates this
        // change; the cash-flow statement widens it by eight keys, which is reason enough to close
        // it rather than document it. Rejected BEFORE anything is written, and the message names
        // the key so the fix is obvious (enter the INPUTS; the engine computes the rest).
        for (var p : req.periods()) {
            for (String key : p.lines().keySet()) {
                if (CanonicalTaxonomy.isDerived(key)) {
                    throw ApiException.badRequest(
                            ("Period %s supplies '%s', which the engine COMPUTES from the entered "
                            + "lines — an uploaded value for it would create a second, competing "
                            + "cell on the same taxonomy key. Remove it and supply the inputs it is "
                            + "derived from.").formatted(p.label(), key));
                }
            }
        }

        // The raw entered line values of EVERY period, in request order (index 0 = latest), read
        // before the write loop: the indirect-method cash-flow statement of period i is a movement
        // against period i+1's balance sheet, which the loop has not reached yet.
        List<Map<String, Double>> enteredByIndex = new ArrayList<>();
        for (var p : req.periods()) {
            Map<String, Double> v = new LinkedHashMap<>();
            p.lines().forEach((k, in) -> v.put(k, in.value()));
            enteredByIndex.add(v);
        }

        int ordinal = 0;
        int lineCount = 0;
        int annualisedCount = 0;
        int cashFlowPeriods = 0;
        Map<String, Object> annualisationDetail = new LinkedHashMap<>();
        for (int idx = 0; idx < req.periods().size(); idx++) {
            var p = req.periods().get(idx);
            String nativeCcy = p.currency() == null ? null : p.currency().toUpperCase();
            // Resolve the native->presentation rate, in priority order:
            //   1. explicit analyst rate (SUPPLIED)
            //   2. 1.0 when currencies match (SAME_CURRENCY)
            //   3. the dated FX_RATE master as at the period-end (DATED_MASTER)
            //   4. the current spot table (CURRENT_SPOT)
            // If a foreign period has no resolvable rate we FAIL the spread rather
            // than silently treating it as 1.0 — the currency-consistency guard.
            //
            // BOTH dated rates (closing for stocks, period-average for the P&L) come from ONE read
            // of the FX_RATE master, and that read happens ONLY on the branch that needs it. This
            // whole method is a WRITE transaction holding the service's single SQLite connection,
            // so a cross-service round-trip per period whose result is then discarded — which is
            // what hoisting the lookup above the branches does for every SUPPLIED-rate period — is
            // exactly the thing CLAUDE.md warns against. datedFx therefore stays null until the
            // lookup path is actually taken, and the flow branch below reads it only on the one
            // branch that is reachable *after* that lookup has happened.
            java.time.LocalDate periodEndDate = parsePeriodEnd(p.periodEnd());
            boolean sameCurrency = nativeCcy != null && nativeCcy.equalsIgnoreCase(presentationCurrency);
            com.helix.origination.client.FxRatesClient.DatedRates datedFx = null;

            Double fxToPres;
            String fxSource;
            if (p.fxToPresentation() != null) {
                if (p.fxToPresentation() <= 0) {
                    throw ApiException.badRequest("fxToPresentation must be positive for period " + p.label());
                }
                fxToPres = p.fxToPresentation();
                fxSource = "SUPPLIED";
            } else if (sameCurrency) {
                fxToPres = 1.0;
                fxSource = "SAME_CURRENCY";
            } else {
                // THE one lookup: neither supplied nor same-currency, so a rate must be resolved.
                datedFx = (fx == null || periodEndDate == null)
                        ? new com.helix.origination.client.FxRatesClient.DatedRates(null, null)
                        : fx.datedRates(nativeCcy, presentationCurrency, periodEndDate);
                Double dated = datedFx.closing();
                if (dated != null) {
                    fxToPres = dated;
                    fxSource = "DATED_MASTER";
                } else {
                    Double spot = fx == null ? null : fx.crossRate(nativeCcy, presentationCurrency);
                    if (spot == null) {
                        throw ApiException.badRequest(
                                ("Period %s is in %s but the spread presentation currency is %s and no FX rate "
                                + "is available (supply fxToPresentation, add a dated FX_RATE master point on/before "
                                + "%s, or ensure %s->%s is in the spot FX table) — refusing to mix currencies silently")
                                .formatted(p.label(), nativeCcy, presentationCurrency,
                                        p.periodEnd() == null ? "the period-end" : p.periodEnd(),
                                        nativeCcy, presentationCurrency));
                    }
                    fxToPres = spot;
                    fxSource = "CURRENT_SPOT";
                }
            }

            // ---- the FLOW rate. A statement translation puts P&L lines at the PERIOD AVERAGE rate
            // and closing balances at the closing rate. Priority — deliberately in the SAME order
            // as the closing rate above, supplied-first:
            //   1. explicit analyst average (SUPPLIED)
            //   2. the analyst's own CLOSING rate, when they supplied one and no average
            //      (CLOSING_FALLBACK) — an analyst who overrides the rate is overriding the pair,
            //      and pairing their closing rate with the master's average would restate the P&L
            //      and the balance sheet on two unrelated bases. Their number wins for both legs.
            //      This test sits ABOVE the same-currency test to MIRROR the closing branch: the
            //      presentation currency defaults to period 0's own, so period 0 is almost always
            //      "same currency", and checking that first would translate its stocks at the
            //      supplied rate while quietly leaving its P&L at 1.0 — one statement on two bases,
            //      from a caller who asked for one rate. (It would also silently change the
            //      pre-split behaviour, where a supplied rate applied to every line.)
            //   3. 1.0 when currencies match and no rate was supplied (SAME_CURRENCY)
            //   4. the average the dated FX_RATE master states as at the period-end (AVERAGE_MASTER)
            //   5. the CLOSING rate resolved above, recorded as such (CLOSING_FALLBACK)
            // Neither fallback invents a rate — each is a rate that was actually resolved, applied
            // to flows and labelled honestly. The absent-rate case still fails loudly above: there
            // is no path by which a foreign period is translated at an assumed 1.0.
            Double fxFlow;
            String fxFlowSource;
            if (p.fxAverageRate() != null) {
                if (p.fxAverageRate() <= 0) {
                    throw ApiException.badRequest("fxAverageRate must be positive for period " + p.label());
                }
                fxFlow = p.fxAverageRate();
                fxFlowSource = "SUPPLIED";
            } else if (p.fxToPresentation() != null) {
                // CLOSING_FALLBACK even when the currencies match: the provenance must name the
                // rate that was actually APPLIED to the flows, and that is the analyst's closing
                // rate, not 1.0. Calling it SAME_CURRENCY here would read as "untranslated".
                fxFlow = fxToPres;
                fxFlowSource = "CLOSING_FALLBACK";
            } else if (sameCurrency) {
                fxFlow = 1.0;
                fxFlowSource = "SAME_CURRENCY";
            } else {
                // Reachable ONLY after the closing branch above took its lookup path (not supplied,
                // not same-currency), so datedFx is populated. Guarded anyway: a future edit that
                // reorders these branches must fail into CLOSING_FALLBACK, never into an NPE or an
                // invented average.
                Double avg = datedFx == null ? null : datedFx.average();
                if (avg != null) {
                    fxFlow = avg;
                    fxFlowSource = "AVERAGE_MASTER";
                } else {
                    fxFlow = fxToPres;
                    fxFlowSource = "CLOSING_FALLBACK";
                }
            }

            // ---- period length -> annualisation factor. DERIVED from the period wherever the
            // period says what it is: an explicit month count wins, else the start..end span, else
            // a full year (which is what every period spread before this was implicitly assumed
            // to be). The factor scales FLOW lines only; balance-sheet stocks are period-end
            // balances and are already annual.
            //
            // A SUPPLIED-BUT-UNUSABLE span is rejected, never quietly defaulted. A caller who typed
            // "01/04/2024" for a six-month stub would otherwise get a spread that affirmatively
            // records FULL_YEAR / factor 1.0, un-annualised flows, and leverage roughly twice as
            // bad as reality reaching the grade — with nothing anywhere saying the date was unread.
            Integer months = p.periodMonths();
            String annBasis;
            if (months != null) {
                annBasis = "SUPPLIED_MONTHS";
            } else if (p.periodStart() != null && !p.periodStart().isBlank()) {
                months = monthsBetween(p.periodStart(), p.periodEnd());
                if (months == null) {
                    throw ApiException.badRequest(
                            ("Period %s supplies periodStart '%s' with periodEnd '%s', but the span "
                            + "cannot be read as whole months (both must be ISO dates, e.g. "
                            + "2024-04-01, and the end must fall after the start). Supply "
                            + "periodMonths instead, or fix the dates — the period length drives "
                            + "annualisation, so guessing at it would move a credit ratio.")
                            .formatted(p.label(), p.periodStart(),
                                    p.periodEnd() == null ? "" : p.periodEnd()));
                }
                annBasis = "DERIVED_FROM_DATES";
            } else {
                months = 12;
                annBasis = "FULL_YEAR";
            }
            if (months < 1 || months > 36) {
                throw ApiException.badRequest(
                        ("Period %s spans %d month(s) — a reporting period must be 1..36 months "
                        + "(check periodStart/periodEnd or periodMonths)").formatted(p.label(), months));
            }
            double annFactor = CanonicalTaxonomy.annualisationFactor(months);
            if (annFactor != 1.0) {
                annualisedCount++;
                annualisationDetail.put(p.label(), annFactor);
            }

            FinancialPeriod period = new FinancialPeriod();
            period.setApplicationId(app.getId());
            period.setLabel(p.label());
            period.setGaap(p.gaap());
            period.setCurrency(p.currency());
            period.setPresentationCurrency(presentationCurrency);
            period.setFxToPresentation(fxToPres);
            period.setFxRateSource(fxSource);
            period.setFxFlowRate(fxFlow);
            period.setFxFlowRateSource(fxFlowSource);
            period.setPeriodEnd(p.periodEnd());
            period.setPeriodStart(p.periodStart());
            period.setPeriodMonths(months);
            period.setStubPeriod(months < 12);
            period.setAnnualisationFactor(annFactor);
            period.setAnnualisationBasis(annBasis);
            period.setOrdinal(ordinal++);
            FinancialPeriod savedPeriod = periods.save(period);

            Map<String, Double> values = new LinkedHashMap<>();
            for (var line : p.lines().entrySet()) {
                String key = line.getKey();
                var in = line.getValue();
                values.put(key, in.value());
                SpreadCell cell = new SpreadCell();
                cell.setPeriodId(savedPeriod.getId());
                cell.setApplicationId(app.getId());
                cell.setTaxonomyKey(key);
                cell.setLabel(CanonicalTaxonomy.label(key));
                cell.setDerived(false);
                cell.setExtractedValue(in.value());
                cell.setValue(in.value());
                // ABSENT STAYS ABSENT. LineInput.confidence is a boxed Double precisely so a caller
                // can decline to state one; substituting 0.9 turned that silence into a
                // high-looking measurement that nobody made, and printed it in the export's
                // "Confidence" column beside genuinely measured ones. Nothing gates on confidence,
                // so this changes no figure — it stops the platform asserting a measurement it does
                // not have.
                //
                // The domain is checked rather than assumed, so CONFIDENCE_ABSENT's "outside [0,1]"
                // guarantee is STRUCTURAL: without this, a caller-stated -0.5 (or a NaN) would land
                // in the sentinel's range and a SCORED cell would publish as unscored. Rejected,
                // never clamped — silently moving a stated confidence is the same class of lie.
                Double stated = in.confidence();
                if (stated != null && !(stated >= 0.0 && stated <= 1.0)) {
                    throw ApiException.badRequest(
                            ("Line %s on period %s states confidence %s — a confidence is a "
                            + "probability in 0..1. Omit the field entirely to state none; it is "
                            + "recorded as absent rather than guessed at.")
                                    .formatted(key, p.label(), stated));
                }
                cell.setConfidence(stated == null ? CONFIDENCE_ABSENT : stated);
                cell.setSourceDocument(in.sourceDocument());
                cell.setSourcePage(in.sourcePage());
                cell.setSourceCoordinates(in.coordinates());
                cells.save(cell);
                lineCount++;
            }
            // Derived lines are computed deterministically and itemised, never silently merged.
            Map<String, Double> derived = new LinkedHashMap<>(CanonicalTaxonomy.deriveAll(values));
            // ...then the indirect-method cash-flow statement, which is a MOVEMENT against the
            // prior period's balance sheet. Two things stop it being derived, and in both cases the
            // period simply carries no cash-flow lines rather than a fabricated movement:
            //   * no prior period in this spread (nothing to difference), and
            //   * the prior period is in a DIFFERENT native currency — differencing two balance
            //     sheets denominated in different units produces a number that means nothing.
            String priorCcy = idx + 1 < req.periods().size()
                    ? req.periods().get(idx + 1).currency() : null;
            boolean comparableCcy = priorCcy != null && nativeCcy != null
                    && nativeCcy.equalsIgnoreCase(priorCcy.toUpperCase(Locale.ROOT));
            if (comparableCcy) {
                Map<String, Double> current = new LinkedHashMap<>(values);
                current.putAll(derived);          // PAT is needed by the derivation
                Map<String, Double> cashFlow =
                        CanonicalTaxonomy.deriveCashFlow(current, enteredByIndex.get(idx + 1));
                if (!cashFlow.isEmpty()) {
                    derived.putAll(cashFlow);
                    cashFlowPeriods++;
                }
            } else if (priorCcy != null) {
                log.info("Period {} on {} has a prior period in {} (this period is {}) — no cash-flow "
                        + "statement is derived: a movement across two currencies is meaningless",
                        p.label(), reference, priorCcy, nativeCcy);
            }
            for (var d : derived.entrySet()) {
                SpreadCell cell = new SpreadCell();
                cell.setPeriodId(savedPeriod.getId());
                cell.setApplicationId(app.getId());
                cell.setTaxonomyKey(d.getKey());
                cell.setLabel(CanonicalTaxonomy.label(d.getKey()));
                cell.setDerived(true);
                // NO CONFIDENCE ON A DERIVED LINE. A derived line is a deterministic computation,
                // not a measurement, so an extraction confidence is not an attribute it has: EBITDA
                // built out of a 0.31-confidence revenue used to export as CERTAIN (1.0) in the same
                // column as measured cells. The alternative — propagating the inputs' confidences
                // through an invented formula — would still be published as if it were measured, so
                // absence is the only honest answer. What the engine CAN state about a derived line
                // (that it is deterministic and reproducible) is already carried by derived = true.
                cell.setConfidence(CONFIDENCE_ABSENT);
                cell.setExtractedValue(d.getValue());
                cell.setValue(d.getValue());
                cells.save(cell);
            }
            // Template extra derived lines — formulas over the canonical inputs + derived
            // (+ any template extra input lines that arrived in this period's data). Evaluated in
            // DEPENDENCY order (not declaration order) so a derived line that references another
            // derived line declared below it still sees a real value instead of silently 0.
            Map<String, Double> all = new LinkedHashMap<>(values);
            all.putAll(derived);
            Map<String, Double> extra = evaluateTemplateDerived(tmpl, all, reference, true);
            // Cells are persisted in DECLARATION order (the analyst's chart layout); values come
            // from the dependency-ordered evaluation above. Taking each key out of the map as it
            // is written means one cell per taxonomy key even if the template declares a key
            // twice or collides with a canonical line — a mis-authored template can no longer
            // put two cells on one key. (config-service now rejects such a template at submit;
            // this is the belt-and-braces for one seeded before that gate existed.)
            for (var d : tmpl.extraDerived()) {
                if (d.key() == null || d.formula() == null) continue;
                Double computed = extra.remove(d.key());
                if (computed == null) continue;
                double v = computed;
                SpreadCell cell = new SpreadCell();
                cell.setPeriodId(savedPeriod.getId());
                cell.setApplicationId(app.getId());
                cell.setTaxonomyKey(d.key());
                cell.setLabel(d.label() == null ? d.key() : d.label());
                cell.setDerived(true);
                cell.setExtractedValue(v);
                cell.setValue(v);
                // Same rule as the canonical derived lines above: a template-authored formula is a
                // deterministic computation over other cells, so it has no measured confidence.
                cell.setConfidence(CONFIDENCE_ABSENT);
                cells.save(cell);
            }
        }
        app.setSpreadConfirmed(false);
        // Reached only inside the editable set (assertFinancialsEditable above), so this can no longer
        // knock an approved deal back to SPREADING. A RETURNED deal (sent back, LIFECYCLE basis) stays
        // RETURNED: a re-spread is part of its rework, and only the re-route moves it on.
        if (!ApplicationStatus.RETURNED.name().equals(app.getStatus())) {
            if (!ApplicationStatus.SPREADING.name().equals(app.getStatus())
                    || app.getStatusBasis() == null) {
                app.setStatusChangedAt(java.time.Instant.now());
                app.setStatusAttributedTo(actor);
            }
            app.setStatus(ApplicationStatus.SPREADING.name());
            app.setStatusBasis(BASIS_ORIGINATION);
            app.setStatusDecisionId(null);
        }
        applications.save(app);

        boolean multiCurrency = req.periods().stream()
                .map(pp -> pp.currency() == null ? "" : pp.currency().toUpperCase())
                .distinct().count() > 1;
        // Advisory pre-confirm LLM suggestion of candidate line items. When an external model is
        // configured it drafts a candidate extraction from the SAME analyst-supplied source lines.
        // This is advisory ONLY: it is never written into the persisted cells, the deterministic
        // ratios, or the returned SpreadAnalysis, and the analyst's confirm gate is unchanged — the
        // suggestion is recorded on the audit trail. Provider 'none' (default) → no call, byte-identical.
        boolean llmDrafted = false;
        String llmModel = null;
        Integer aiCandidateLines = null;
        if (!req.periods().isEmpty()) {
            LlmResult r = llmSpreadingSuggest(reference, req);
            if (r.usable()) {
                llmDrafted = true;
                llmModel = r.model();
                Map<String, Object> parsed = parseJsonObject(r.text());
                aiCandidateLines = parsed == null ? null : parsed.size();
            }
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("periods", req.periods().size());
        detail.put("sourceLines", lineCount);
        detail.put("presentationCurrency", presentationCurrency == null ? "" : presentationCurrency);
        detail.put("multiCurrency", multiCurrency);
        detail.put("cashFlowPeriods", cashFlowPeriods);
        detail.put("annualisedPeriods", annualisedCount);
        if (!annualisationDetail.isEmpty()) {
            detail.put("annualisation", annualisationDetail);
        }
        if (llmDrafted) {
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
            if (aiCandidateLines != null) {
                detail.put("aiCandidateLines", aiCandidateLines);
            }
        }
        // ATTRIBUTION: llmDrafted is set from r.usable() AFTER llmSpreadingSuggest returned. The
        // persisted cells and the returned SpreadAnalysis are deterministic on BOTH branches — the
        // model only ever contributes the advisory candidate-line count carried on this event's own
        // detail. With provider=none there is no candidate draft at all, so nothing on this event is
        // a model output and it must not read AI.
        audit.advisory(llmDrafted, "financial-spreading", "SPREAD_GENERATED", "Application", reference,
                "Spread %d period(s), %d source lines into the canonical chart%s%s%s".formatted(
                        req.periods().size(), lineCount,
                        multiCurrency ? " (normalised to " + presentationCurrency + ")" : "",
                        cashFlowPeriods > 0
                                ? "; cash-flow statement derived for " + cashFlowPeriods + " period(s)" : "",
                        annualisedCount > 0
                                ? "; " + annualisedCount + " part-year period(s) annualised ("
                                        + annualisationSentence(annualisationDetail) + ")"
                                : ""),
                detail);
        SpreadAnalysis result = analysis(reference);
        recordSpreadVersion(app, reference, req, result, actor);
        return result;
    }

    /**
     * The part-year annualisation for a human reader: {@code "H1-2025 × 2, 9M-2025 × 1.3333"}. The audit
     * summary used to concatenate the map itself, which printed Java's {@code {H1-2025=2.0}} on the
     * Audit screen; the structured map is still carried on the event's detail.
     */
    static String annualisationSentence(Map<String, ?> annualisationDetail) {
        StringBuilder sb = new StringBuilder();
        for (Map.Entry<String, ?> e : annualisationDetail.entrySet()) {
            if (!sb.isEmpty()) sb.append(", ");
            Object f = e.getValue();
            String factor = f instanceof Number n
                    ? java.math.BigDecimal.valueOf(n.doubleValue())
                            .setScale(4, java.math.RoundingMode.HALF_UP).stripTrailingZeros().toPlainString()
                    : String.valueOf(f);
            sb.append(e.getKey()).append(" × ").append(factor);
        }
        return sb.toString();
    }

    /**
     * True if the deal already carries ANY financial-spread periods (confirmed OR a work-in-progress
     * draft). The confirm-time auto-draft uses this to only ever populate an EMPTY grid — it must
     * never replace an analyst's existing manual draft or a confirmed spread.
     */
    @Transactional(readOnly = true)
    public boolean hasSpread(String reference) {
        LoanApplication app = applications.findByReference(reference).orElse(null);
        return app != null && !periods.findByApplicationIdOrderByOrdinalAsc(app.getId()).isEmpty();
    }

    // ------------------------------------------------- AI-extract -> grid -> human-confirm

    /**
     * Pre-fills a DRAFT spread from a CONFIRMED {@link DocExtraction} — the AI-EXTRACT → GRID →
     * HUMAN-CONFIRM link made real and honest. It maps the extraction's recognised figure fields
     * onto canonical INPUT taxonomy keys and rebuilds the working spread as an unconfirmed DRAFT
     * (source DOC_INTEL on the version timeline).
     * <p>CRITICAL GOVERNANCE: this NEVER confirms the spread — {@link #spread} resets the
     * confirm-gate to {@code false}, so the authoritative figure path (rating / capital / pricing
     * read the CONFIRMED spread) is untouched until the analyst separately calls
     * {@link #confirmSpread}. Derived lines (EBITDA, TOTAL_DEBT, …) are computed by the engine,
     * never seeded here; fields with no taxonomy match are reported as {@code unmappedFields},
     * not invented. The extraction row itself is left byte-identical.
     * <p>Refused with 409 once the financials are locked (as {@link #spread}), and with 409
     * {@code SYNTHETIC_EXTRACTION} for a synthetic placeholder extraction (no source text, or none
     * recognised): its values were never read off a document, so they cannot seed a figure.
     */
    public SpreadAnalysis spreadFromExtraction(String reference, SpreadFromExtractionRequest req, String actor) {
        assertFinancialsLockOpen(reference);
        return tx.execute(s -> spreadFromExtractionUnderLock(reference, req, actor));
    }

    private SpreadAnalysis spreadFromExtractionUnderLock(String reference, SpreadFromExtractionRequest req,
                                                         String actor) {
        LoanApplication app = get(reference);
        assertFinancialsEditable(app);
        // Governed AI capability: AI-drafting the spread from an extraction is FINANCIAL_EXTRACTION.
        // When disabled for the jurisdiction, this returns 403 and the analyst must enter figures
        // manually — the authoritative confirmSpread gate is unaffected either way.
        governance.enforce(com.helix.common.governance.AiCapability.FINANCIAL_EXTRACTION, app.getJurisdiction());
        Long extractionId = req == null ? null : req.extractionId();
        DocExtraction ext;
        if (extractionId != null) {
            ext = extractions.findById(extractionId)
                    .orElseThrow(() -> ApiException.notFound("No extraction: " + extractionId));
            if (!reference.equals(ext.getApplicationReference())) {
                throw ApiException.badRequest("Extraction #" + extractionId + " does not belong to " + reference);
            }
        } else {
            ext = extractions.findByApplicationReferenceAndStatusOrderByIdDesc(reference, "CONFIRMED").stream()
                    .findFirst().orElse(null);
        }
        if (ext == null) {
            throw ApiException.badRequest(
                    "No confirmed extraction to populate from — extract a document and confirm it first");
        }
        // Keyed on the PERSISTED model (DocExtraction.isSynthetic), so it holds on a row reloaded by id
        // or picked as "latest CONFIRMED" — never on a transient flag that is null on re-read. Checked
        // ahead of the status: a placeholder may not seed a figure whatever its review state.
        if (ext.isSynthetic()) {
            throw ApiException.conflict(("SYNTHETIC_EXTRACTION: extraction #%d (model %s) is a synthetic "
                    + "placeholder — the document carried no source text, or none the parser recognised, so "
                    + "none of its values was read off a document and none may pre-fill a spread. Upload the "
                    + "statement itself (POST /documents/upload) and extract again, or enter the figures.")
                    .formatted(ext.getId(), ext.getModel()));
        }
        if (!"CONFIRMED".equals(ext.getStatus())) {
            throw ApiException.badRequest("Extraction #" + ext.getId() + " is " + ext.getStatus()
                    + " — only a CONFIRMED extraction may pre-fill the spread");
        }

        // Resolve the extraction field → canonical taxonomy MAPPING from the deal's FINANCIAL_TEMPLATE
        // master (so "extraction happens against the template master"). Template entries OVERRIDE /
        // AUGMENT the built-in default; when the template omits the map the built-in applies verbatim,
        // so behaviour is byte-identical for existing seeds.
        com.helix.origination.client.FinancialTemplateClient.FinancialTemplate tmpl =
                financialTemplates.resolve(app.getJurisdiction(), app.getSector(), app.getSegment());
        Map<String, String> mapping = new LinkedHashMap<>(EXTRACTION_TO_TAXONOMY);
        mapping.putAll(tmpl.extractionMap());   // keys already lower-cased by the client
        boolean templateMapped = !tmpl.extractionMap().isEmpty();

        Map<String, Object> exFields = ext.getFields() == null ? Map.of() : ext.getFields();
        Map<String, SpreadRequest.LineInput> lines = new LinkedHashMap<>();
        List<String> unmapped = new ArrayList<>();
        String periodLabel = req != null && req.periodLabel() != null && !req.periodLabel().isBlank()
                ? req.periodLabel() : null;
        // total_debt seeds LONG_TERM_DEBT only as a stand-in for a statement that gives no split. When
        // the statement ALSO states short- or long-term borrowings, seeding it would overwrite the real
        // long-term figure with the total and count the short-term debt twice (TOTAL_DEBT = ST + total).
        boolean debtSplitStated = false;
        for (var e : exFields.entrySet()) {
            String k = e.getKey().toLowerCase(Locale.ROOT);
            String c = mapping.get(k);
            if (!"total_debt".equals(k) && ("SHORT_TERM_DEBT".equals(c) || "LONG_TERM_DEBT".equals(c))
                    && extractNumber(e.getValue()) != null) {
                debtSplitStated = true;
            }
        }
        for (var e : exFields.entrySet()) {
            if (debtSplitStated && "total_debt".equalsIgnoreCase(e.getKey())) {
                unmapped.add(e.getKey());   // the engine derives TOTAL_DEBT from the stated split
                continue;
            }
            // reporting_period seeds the DRAFT period label (it is not a figure line).
            if (periodLabel == null && "reporting_period".equalsIgnoreCase(e.getKey())) {
                Object pv = unwrap(e.getValue());
                if (pv != null && !String.valueOf(pv).isBlank()) {
                    periodLabel = String.valueOf(pv);
                }
                continue;
            }
            String canonical = mapping.get(e.getKey().toLowerCase(Locale.ROOT));
            Double value = extractNumber(e.getValue());
            if (canonical == null || value == null) {
                if (value != null || isFigureLike(e.getKey())) {
                    unmapped.add(e.getKey());   // a figure we can't safely place (e.g. derived EBITDA)
                }
                continue;
            }
            // The field's OWN confidence, passed through exactly as the extractor stated it —
            // including not at all. Substituting the extraction's document-level overallConfidence
            // for a field the extractor never scored attributes a measurement to a figure that does
            // not have one (and, since overallConfidence is a primitive, would write a bare 0.0 for
            // an extraction that states none). The document-level number is already recorded on the
            // DocExtraction row and on this method's audit detail, where it is true.
            Double conf = extractConfidence(e.getValue());
            // SOURCE CITATION (5.3.2). The deterministic parser cites the 1-based LINE of the text it
            // read the value from; no page breaks are recorded, so there is no page to cite. The line
            // travels in the existing source_coordinates column as "line <n>" with sourcePage null —
            // it used to be stored under sourcePage, so a line number was published as a page.
            Integer citedLine = extractLine(e.getValue(), ext);
            boolean modelDrafted = extractionWasModelDrafted(ext);
            // Cell-level provenance follows what actually produced the value. It was the literal
            // "ai-extraction" on every cell, on the very method whose own comment declares it "calls
            // NO model on any path" — so every drafted spread cell claimed an AI origin for a
            // deterministic mapping out of a confirmed extraction. The extraction row records who
            // extracted it; this reads that rather than asserting. A line-cited cell is the
            // deterministic parser's by construction, so "line <n>" is its whole provenance.
            String coordinates = citedLine != null
                    ? "line " + citedLine + (modelDrafted ? " · ai-extraction" : "")
                    : (modelDrafted ? "ai-extraction" : "engine-extraction");
            lines.put(canonical, new SpreadRequest.LineInput(
                    value, "extraction#" + ext.getId(),
                    citedLine != null ? null : extractPage(e.getValue()),
                    coordinates, conf));
        }
        if (lines.isEmpty()) {
            throw ApiException.badRequest(
                    "The confirmed extraction has no figure fields that map to the spread taxonomy "
                            + "(populate from a financial-statement extraction)");
        }

        // The default period label follows the same flag the cell provenance nine lines above uses.
        // "AI-DRAFT" was unconditional, on a method whose own comment states it calls no model on
        // any path — so an analyst opening the spread grid saw a period captioned AI-DRAFT whose
        // every cell was a deterministic mapping out of a confirmed extraction. The caption is the
        // first thing read on that screen and was the last thing telling the truth about it.
        String label = periodLabel != null ? periodLabel
                : (extractionWasModelDrafted(ext) ? "AI-DRAFT" : "DRAFT-FROM-DOC");
        String gaap = req != null && req.gaap() != null && !req.gaap().isBlank() ? req.gaap() : "IND_AS";
        String ccy = req != null && req.currency() != null && !req.currency().isBlank()
                ? req.currency()
                : (app.getCurrency() == null || app.getCurrency().isBlank() ? "INR" : app.getCurrency());
        String note = req != null && req.note() != null ? req.note()
                : "Draft pre-filled from confirmed extraction #" + ext.getId();

        // No FX average, no period span and no month count: the extraction states none of them, and
        // asserting a period length nobody read off the document would be a fabricated figure. The
        // DRAFT therefore spreads as a full year, and the analyst sets the real span (which
        // re-annualises the flows) before confirming.
        SpreadRequest.PeriodInput period = new SpreadRequest.PeriodInput(
                label, gaap, ccy, null, null, null, null, null, lines);
        SpreadRequest spreadReq = new SpreadRequest(List.of(period), null, "DOC_INTEL", note);

        // Reuse the authoritative spread builder: it persists the cells, records the version
        // (source DOC_INTEL) and — critically — leaves the deal UNCONFIRMED (spreadConfirmed=false).
        // The UNDER-LOCK body: the decision-side lock was read before this transaction opened.
        SpreadAnalysis result = spreadUnderLock(reference, spreadReq, actor);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("extractionId", ext.getId());
        detail.put("mappedLines", lines.size());
        detail.put("unmappedFields", unmapped);
        detail.put("advisory", true);
        detail.put("financialTemplate", tmpl.templateKey());
        detail.put("mappingSource", templateMapped ? "TEMPLATE_MASTER" : "BUILT_IN");
        detail.put("spreadConfirmed", result.spreadConfirmed());   // false — human confirm still required
        // ATTRIBUTION: spreadFromExtraction calls NO model on any path. It reads a CONFIRMED
        // DocExtraction's stored fields and maps them onto canonical taxonomy keys through
        // EXTRACTION_TO_TAXONOMY overlaid with the FINANCIAL_TEMPLATE master's extractionMap — a
        // governed lookup table, not a model — then delegates to spread(), which stamps its own
        // SPREAD_GENERATED carrying that run's model attribution. Whether a model drafted the source
        // FIELDS is already on the extraction's DOC_EXTRACTED event. So SYSTEM/engine, with the
        // capability kept on the detail (audit.engine stamps the actor as the literal "engine", which
        // would otherwise drop the link back to the AI_GOVERNANCE master that permitted the run).
        detail.put("capability", "financial-spreading");
        detail.put("modelCall", false);
        audit.engine("SPREAD_DRAFTED_FROM_EXTRACTION", "Application", reference,
                "Pre-filled a DRAFT spread from confirmed extraction #%d (%d line(s) mapped) — analyst confirm still required"
                        .formatted(ext.getId(), lines.size()), detail);
        return result;
    }

    /** BUILT-IN default extraction field names -> canonical INPUT taxonomy keys — the fallback used
     *  when the resolved FINANCIAL_TEMPLATE master omits (or does not override) a mapping entry, so
     *  spreading stays byte-identical for existing seeds. The authoritative, governed mapping lives in
     *  the FINANCIAL_TEMPLATE master payload ({@code extractionMap}); see {@link #spreadFromExtraction}.
     *  Derived lines (EBITDA, TOTAL_DEBT, …) are intentionally absent — the engine computes them. */
    private static final Map<String, String> EXTRACTION_TO_TAXONOMY = extractionMap();

    private static Map<String, String> extractionMap() {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("revenue", "REVENUE"); m.put("sales", "REVENUE"); m.put("turnover", "REVENUE");
        m.put("total_revenue", "REVENUE"); m.put("annual_turnover", "REVENUE");
        m.put("cogs", "COGS"); m.put("cost_of_goods_sold", "COGS"); m.put("cost_of_sales", "COGS");
        m.put("operating_expenses", "OPERATING_EXPENSES"); m.put("opex", "OPERATING_EXPENSES");
        m.put("depreciation", "DEPRECIATION"); m.put("depreciation_amortisation", "DEPRECIATION");
        m.put("interest_expense", "INTEREST_EXPENSE"); m.put("finance_cost", "INTEREST_EXPENSE");
        m.put("interest", "INTEREST_EXPENSE");
        m.put("tax", "TAX"); m.put("tax_expense", "TAX");
        m.put("total_assets", "TOTAL_ASSETS");
        m.put("current_assets", "CURRENT_ASSETS");
        m.put("cash", "CASH"); m.put("cash_equivalents", "CASH");
        m.put("current_liabilities", "CURRENT_LIABILITIES");
        m.put("short_term_debt", "SHORT_TERM_DEBT"); m.put("st_debt", "SHORT_TERM_DEBT");
        m.put("long_term_debt", "LONG_TERM_DEBT"); m.put("lt_debt", "LONG_TERM_DEBT");
        m.put("term_debt", "LONG_TERM_DEBT");
        // total_debt is a DERIVED line; seed it as long-term debt so the DRAFT is useful and the
        // analyst splits short/long in the grid before confirming.
        m.put("total_debt", "LONG_TERM_DEBT");
        m.put("current_portion_ltd", "CURRENT_PORTION_LTD");
        m.put("net_worth", "NET_WORTH"); m.put("networth", "NET_WORTH"); m.put("equity", "NET_WORTH");
        m.put("shareholders_equity", "NET_WORTH");
        m.put("cfo", "CFO"); m.put("cash_flow_operations", "CFO"); m.put("operating_cash_flow", "CFO");
        return m;
    }

    private static boolean isFigureLike(String key) {
        String k = key.toLowerCase(Locale.ROOT);
        return k.contains("revenue") || k.contains("ebitda") || k.contains("debt") || k.contains("asset")
                || k.contains("turnover") || k.contains("profit") || k.contains("income")
                || k.contains("liabilit") || k.contains("cash") || k.contains("worth");
    }

    /** Unwraps the {@code {value,confidence,sourcePage,sourceLine}} extraction cell (or a bare value). */
    private static Object unwrap(Object cell) {
        if (cell instanceof Map<?, ?> m && m.containsKey("value")) {
            return m.get("value");
        }
        return cell;
    }

    private static Double extractNumber(Object cell) {
        Object v = unwrap(cell);
        if (v instanceof Number n) {
            return n.doubleValue();
        }
        if (v instanceof String s) {
            String cleaned = s.replaceAll("[^0-9.\\-]", "");
            if (cleaned.isBlank() || "-".equals(cleaned) || ".".equals(cleaned)) {
                return null;
            }
            try {
                return Double.parseDouble(cleaned);
            } catch (NumberFormatException ex) {
                return null;
            }
        }
        return null;
    }

    private static Double extractConfidence(Object cell) {
        if (cell instanceof Map<?, ?> m && m.get("confidence") instanceof Number n) {
            return n.doubleValue();
        }
        return null;
    }

    private static String extractPage(Object cell) {
        if (cell instanceof Map<?, ?> m && m.get("sourcePage") != null) {
            return String.valueOf(m.get("sourcePage"));
        }
        return null;
    }

    /**
     * The 1-based source LINE an extraction field cites, or {@code null}. Reads {@code sourceLine};
     * for a content-parser row written before the field existed ({@code doc-intel-ocr-v1}), whose
     * parser stored the line number under {@code sourcePage}, that number IS the line and is read
     * as one — it was never a page.
     */
    private static Integer extractLine(Object cell, DocExtraction ext) {
        if (!(cell instanceof Map<?, ?> m)) {
            return null;
        }
        if (m.get("sourceLine") instanceof Number n) {
            return n.intValue();
        }
        if (DocExtraction.MODEL_CONTENT_PARSER.equals(ext.getModel()) && m.get("sourcePage") instanceof Number n) {
            return n.intValue();
        }
        return null;
    }

    // ------------------------------------------------- spread version timeline

    /**
     * Appends an immutable {@link SpreadVersion} carrying the freshly built analysis
     * snapshot. Pure history: the live spread tables, the confirm-gate and the rating
     * read path never read these rows, so the authoritative figure path is untouched.
     */
    private void recordSpreadVersion(LoanApplication app, String reference, SpreadRequest req,
                                     SpreadAnalysis result, String actor) {
        // Version history is STRICTLY auxiliary. Nothing here — an unrecognised source
        // marker, a snapshot serialisation error, or a persistence failure — may fail the
        // authoritative spread that already committed above. So the source is tolerant
        // (unknown falls back rather than throwing) and the whole body is non-fatal.
        try {
            int versionNo = spreadVersions.findTopByApplicationIdOrderByVersionNoDesc(app.getId())
                    .map(v -> v.getVersionNo() + 1).orElse(1);
            String source;
            if (req.source() != null && !req.source().isBlank()) {
                String s = req.source().trim().toUpperCase();
                source = SPREAD_VERSION_SOURCES.contains(s) ? s
                        : (versionNo == 1 ? "MANUAL" : "RESUBMISSION");
            } else {
                source = versionNo == 1 ? "MANUAL" : "RESUBMISSION";
            }

            // A resubmission supersedes any prior confirmation (spread() already reset the
            // gate to false) — clear stale confirmed stamps so the timeline stays truthful.
            if (versionNo > 1) {
                for (SpreadVersion prev : spreadVersions.findByApplicationIdOrderByVersionNoAsc(app.getId())) {
                    if (prev.isConfirmed()) {
                        prev.setConfirmed(false); prev.setConfirmedBy(null); prev.setConfirmedAt(null);
                        spreadVersions.save(prev);
                    }
                }
            }
            SpreadVersion version = new SpreadVersion();
            version.setApplicationId(app.getId());
            version.setVersionNo(versionNo);
            version.setCreatedBy(actor);
            version.setSource(source);
            version.setNote(req.note());
            version.setSnapshot(json.writeValueAsString(result));
            spreadVersions.save(version);

            audit.human(actor, "SPREAD_VERSION_RECORDED", "Application", reference,
                    "Spread version %d recorded (%s, %d period(s))".formatted(
                            versionNo, source, result.periods().size()),
                    Map.of("versionNo", versionNo, "source", source, "periods", result.periods().size()));
        } catch (Exception e) {
            // Never propagate: the spread is committed; the timeline is best-effort.
            log.warn("Spread version timeline write failed for {} (non-fatal): {}", reference, e.getMessage());
        }
    }

    /**
     * Whether a MODEL actually drafted this extraction's fields, read from the row rather than
     * assumed.
     *
     * <p>{@code DocExtraction.model} is the only persisted signal: the deterministic branches of
     * {@code DocIntelligenceService.extract} set {@code doc-intel-ocr-v1} / {@code doc-intel-synthetic}
     * (legacy rows {@code doc-intel-v1}), and the drafted branch sets the LLM's own model id. {@code aiStatus} would be the obvious
     * field to read and cannot be: it is {@code @Transient}, carried on the response only, so it is
     * null by the time any other service loads the row.</p>
     *
     * <p>A prefix test is admittedly a weak contract for a governance-relevant fact, and it is
     * recorded here as such: the robust fix is a persisted boolean on the extraction, which belongs
     * to whoever next touches that entity and its migration. Until then this errs toward
     * {@code engine}, which under-claims rather than over-claims — the safer direction for a
     * provenance stamp, and the one that cannot invent a model decision.</p>
     */
    private static boolean extractionWasModelDrafted(DocExtraction ext) {
        String m = ext == null ? null : ext.getModel();
        return m != null && !m.isBlank() && !m.startsWith("doc-intel");
    }

    @Transactional(readOnly = true)
    public List<SpreadVersionView> spreadVersionsFor(String reference) {
        LoanApplication app = get(reference);
        return spreadVersions.findByApplicationIdOrderByVersionNoAsc(app.getId()).stream()
                .map(v -> new SpreadVersionView(v.getVersionNo(), v.getCreatedBy(), v.getCreatedAt(),
                        v.getSource(), v.isConfirmed(), v.getConfirmedBy(), v.getConfirmedAt(), v.getNote()))
                .toList();
    }

    @Transactional(readOnly = true)
    public SpreadVersionDetail spreadVersionDetail(String reference, int versionNo) {
        LoanApplication app = get(reference);
        SpreadVersion v = spreadVersions.findByApplicationIdAndVersionNo(app.getId(), versionNo)
                .orElseThrow(() -> ApiException.notFound(
                        "No spread version %d for %s".formatted(versionNo, reference)));
        JsonNode snapshot;
        try {
            snapshot = json.readTree(v.getSnapshot() == null ? "null" : v.getSnapshot());
        } catch (JsonProcessingException e) {
            throw new IllegalStateException(
                    "Corrupt spread-version snapshot for %s v%d".formatted(reference, versionNo), e);
        }
        return new SpreadVersionDetail(v.getVersionNo(), v.getCreatedBy(), v.getCreatedAt(), v.getSource(),
                v.isConfirmed(), v.getConfirmedBy(), v.getConfirmedAt(), v.getNote(), snapshot);
    }

    /**
     * Overrides one input cell. An override rewrites the effective value of a (possibly confirmed)
     * spread of record and clears its confirmation — the same harm 5.3.8 describes for a re-spread —
     * so it honours the same financials lock: 409 past PRICING or on a routed / decided deal, 502
     * when the decision-side lock cannot be verified. The deal is resolved from the cell first (a
     * short read, outside any write transaction) so the decision read can precede the transaction.
     */
    public CellView overrideCell(Long cellId, OverrideRequest req, String actor) {
        SpreadCell probe = cells.findById(cellId)
                .orElseThrow(() -> ApiException.notFound("No spread cell: " + cellId));
        LoanApplication owner = applications.findById(probe.getApplicationId())
                .orElseThrow(() -> ApiException.notFound("No application for spread cell: " + cellId));
        assertFinancialsLockOpen(owner.getReference());
        return tx.execute(s -> overrideCellUnderLock(cellId, req, actor));
    }

    private CellView overrideCellUnderLock(Long cellId, OverrideRequest req, String actor) {
        SpreadCell cell = cells.findById(cellId)
                .orElseThrow(() -> ApiException.notFound("No spread cell: " + cellId));
        LoanApplication app = applications.findById(cell.getApplicationId()).orElseThrow();
        // Checked before the cell is touched: a locked deal's figures are not rewritten, even briefly.
        assertFinancialsEditable(app);
        if (cell.isDerived()) {
            throw ApiException.badRequest("Derived lines cannot be overridden directly; override their inputs");
        }
        double extracted = cell.getExtractedValue();
        boolean material = extracted == 0.0
                ? req.value() != 0.0
                : Math.abs(req.value() - extracted) / Math.abs(extracted) > MATERIAL_THRESHOLD;
        if (material && (req.reason() == null || req.reason().isBlank())) {
            throw ApiException.badRequest("A material override (> %.0f%%) requires a reason".formatted(MATERIAL_THRESHOLD * 100));
        }
        cell.setOverridden(true);
        cell.setOverrideValue(req.value());
        cell.setOverrideReason(req.reason());
        cell.setMaterialOverride(material);
        cell.setOverriddenBy(actor);
        cell.setValue(req.value());        // effective value used downstream
        cells.save(cell);

        // True when a derived cell could not be re-derived (template gone / unresolvable /
        // broken formula): the grid can no longer be proven consistent with its inputs, so the
        // confirm gate is cleared exactly as a material change clears it.
        boolean derivedIncomplete = recomputeDerived(cell.getPeriodId(), app);
        // The overridden period is ALSO the prior period of the one above it, whose cash-flow
        // statement is a movement against these balances. Refresh that period too, or its
        // CFO/CFI/CFF would keep differencing the pre-override balance sheet — the same stale
        // deterministic figure the template-line refresh above exists to prevent.
        derivedIncomplete |= recomputeSucceedingPeriod(cell.getPeriodId(), app);

        // ANY override of a confirmed spread clears the confirmation — not only a material one.
        //
        // Materiality decides whether a REASON is required. It cannot decide whether a SECOND
        // HUMAN is required, for two independent reasons:
        //   * The confirmation on file was given against different numbers. Whoever confirmed
        //     released THESE figures, and they are no longer these figures. The person overriding
        //     is by definition a maker, so leaving the flag set hands one actor both halves of the
        //     pair that confirmSpread's own SoD check exists to keep apart.
        //   * Materiality cannot see the effect it is supposed to bound. It is measured per-cell
        //     against that cell's ORIGINAL extracted value, so it is blind to compounding: several
        //     individually sub-threshold overrides of the INPUTS to a derived line move the derived
        //     figure — and the ratios and the grade computed from it — without any single edit
        //     reading as material. A threshold on the input is not a threshold on the output.
        //
        // This is the difference between a CHECK and a GUARANTEE. confirmSpread asks "is this
        // confirmer also a maker?" at confirm time, which a call order walks straight past by
        // confirming first and overriding second. Clearing the flag here means there is no order
        // in which a changed figure reaches rating, capital or pricing while still carrying a
        // confirmation: every downstream read gates on spreadConfirmed, and the only way back to
        // true runs through confirmSpread, whose maker-set now includes this override's author.
        boolean wasConfirmed = app.isSpreadConfirmed();
        if (wasConfirmed) {
            app.setSpreadConfirmed(false);
            applications.save(app);
        }
        audit.human(actor, "SPREAD_CELL_OVERRIDDEN", "SpreadCell", String.valueOf(cellId),
                "%s overridden %.2f -> %.2f%s".formatted(cell.getTaxonomyKey(), extracted, req.value(),
                        wasConfirmed ? (material ? " (MATERIAL — re-confirmation required)"
                                : derivedIncomplete ? " (derived refresh incomplete — re-confirmation required)"
                                : " (spread was confirmed — re-confirmation required)")
                                : ""),
                Map.of("taxonomyKey", cell.getTaxonomyKey(), "material", material, "from", extracted,
                        "to", req.value(), "derivedRefreshIncomplete", derivedIncomplete,
                        "confirmationCleared", wasConfirmed));
        return toView(cell);
    }

    /**
     * Re-derives EVERY computed cell of a period after an input cell was overridden — the
     * canonical derived lines AND the resolved FINANCIAL_TEMPLATE's extra derived lines.
     * <p>The template lines used to be skipped entirely (only {@code CanonicalTaxonomy.deriveAll}
     * was recomputed), so after an analyst overrode {@code COGS} a persisted
     * {@code INVENTORY_DAYS} kept its pre-override value and that STALE deterministic figure
     * went on flowing into {@link #creditInputs} → rating → pricing. It is recomputed here in
     * dependency order, exactly as {@link #spread} computes it.
     * <p>The template is resolved ONLY when the period actually carries a non-canonical derived
     * cell — a canonical-chart deal (the common case) makes no cross-service call at all from
     * inside this write transaction, so overriding a cell on such a deal stays exactly as cheap
     * as it was.
     * <p>Not every derived cell can always be refreshed: the resolved template may no longer
     * declare the line (a governed template edit landed after the spread), no template may
     * resolve at all (config-service unreachable), or the template's formula may itself be
     * broken. None of those may block the analyst's correction — and none may leave a figure
     * that quietly no longer matches its inputs and still counts as CONFIRMED. So the cell is
     * left exactly as it was (nothing is deleted: no computed line disappears from a live,
     * possibly already-rated grid) and the method returns {@code true}, on which the caller
     * clears the spread's confirmation. Since rating/capital/pricing are hard-gated on a
     * confirmed spread, an unverifiable figure cannot reach them until a human re-confirms.
     * <p>Deliberately NOT done here: materialising a derived line the template has newly
     * GAINED since the spread. Adding a line is a chart-shape change, which is the spread's
     * job ({@link #spread} builds the grid); an override only keeps the existing grid honest.
     *
     * @return true when at least one derived cell could not be refreshed (confirmation must be
     *         invalidated), false on a clean full refresh
     */
    private boolean recomputeDerived(Long periodId, LoanApplication app) {
        List<SpreadCell> periodCells = cells.findByPeriodId(periodId);
        Map<String, Double> values = new LinkedHashMap<>();
        for (SpreadCell c : periodCells) {
            if (!c.isDerived()) {
                values.put(c.getTaxonomyKey(), c.getValue());
            }
        }
        Map<String, Double> recomputed = new LinkedHashMap<>(CanonicalTaxonomy.deriveAll(values));
        // The cash-flow statement re-derives against the prior period's (unchanged) balance sheet.
        // Its lines are only refreshed when they are actually on this grid; a period that never had
        // a cash-flow statement does not gain one from an override (adding a line is the spread's
        // job, not an override's), and the prior period is re-read so a currency change or a
        // deletion is noticed instead of assumed.
        boolean hasCashFlowCells = periodCells.stream()
                .anyMatch(c -> c.isDerived() && CanonicalTaxonomy.isCashFlow(c.getTaxonomyKey()));
        if (hasCashFlowCells) {
            Map<String, Double> current = new LinkedHashMap<>(values);
            current.putAll(recomputed);
            recomputed.putAll(CanonicalTaxonomy.deriveCashFlow(current, priorPeriodInputs(periodId, app)));
        }
        // A derived cell that is neither a canonical line nor a cash-flow line must be a template
        // line. Excluding the cash-flow keys explicitly matters: when the prior period is gone or
        // has changed currency, deriveCashFlow returns nothing, and treating those cells as
        // template lines would make a needless cross-service template call from inside this write
        // transaction and then log each of them as a FINANCIAL_TEMPLATE defect it has nothing to do
        // with. The confirmation still gets cleared below — with an accurate reason.
        boolean hasTemplateDerived = periodCells.stream()
                .anyMatch(c -> c.isDerived() && !recomputed.containsKey(c.getTaxonomyKey())
                        && !CanonicalTaxonomy.isCashFlow(c.getTaxonomyKey()));
        String templateKey = null;
        if (hasTemplateDerived) {
            var tmpl = financialTemplates.resolve(app.getJurisdiction(), app.getSector(), app.getSegment());
            templateKey = tmpl.templateKey();
            Map<String, Double> base = new LinkedHashMap<>(values);
            base.putAll(recomputed);
            recomputed.putAll(evaluateTemplateDerived(tmpl, base, app.getReference(), false));
        }

        boolean unrefreshed = false;
        for (SpreadCell c : periodCells) {
            if (!c.isDerived()) continue;
            Double v = recomputed.get(c.getTaxonomyKey());
            if (v != null) {
                c.setValue(v);
                cells.save(c);
                continue;
            }
            unrefreshed = true;
            if (CanonicalTaxonomy.isCashFlow(c.getTaxonomyKey())) {
                log.warn("Cash-flow line '{}' on {} could not be recomputed — the prior period it is "
                                + "a movement against is gone or no longer shares this period's "
                                + "currency. The value is left untouched and the spread's "
                                + "confirmation is cleared, so it cannot reach rating/pricing "
                                + "unverified; re-spreading rebuilds the statement.",
                        c.getTaxonomyKey(), app.getReference());
                continue;
            }
            log.warn("Derived line '{}' on {} could not be recomputed against FINANCIAL_TEMPLATE {} "
                            + "(line no longer declared, template unresolvable, or its formula is "
                            + "invalid) — the value is left untouched and the spread's confirmation is "
                            + "cleared, so it cannot reach rating/pricing unverified",
                    c.getTaxonomyKey(), app.getReference(),
                    templateKey == null ? "(not resolved)" : templateKey);
        }
        return unrefreshed;
    }

    /**
     * The ENTERED (non-derived) lines of the period immediately OLDER than {@code periodId} — the
     * prior balance sheet the indirect-method cash-flow statement differences against. Returns an
     * empty map when there is no older period, or when it is denominated in a different currency
     * (a movement across two currencies is meaningless), which makes
     * {@link CanonicalTaxonomy#deriveCashFlow} return nothing rather than a fabricated movement.
     */
    private Map<String, Double> priorPeriodInputs(Long periodId, LoanApplication app) {
        FinancialPeriod self = periods.findById(periodId).orElse(null);
        if (self == null) return Map.of();
        FinancialPeriod prior = null;
        for (FinancialPeriod p : periods.findByApplicationIdOrderByOrdinalAsc(app.getId())) {
            if (p.getOrdinal() == self.getOrdinal() + 1) { prior = p; break; }
        }
        if (prior == null || !sameCurrency(self, prior)) return Map.of();
        Map<String, Double> v = new LinkedHashMap<>();
        for (SpreadCell c : cells.findByPeriodId(prior.getId())) {
            if (!c.isDerived()) v.put(c.getTaxonomyKey(), c.getValue());
        }
        return v;
    }

    /**
     * Re-derives the period immediately NEWER than {@code periodId} (ordinal - 1), whose cash-flow
     * statement is a movement against {@code periodId}'s balance sheet. No-op when there is no
     * newer period. Returns whatever {@link #recomputeDerived} reports so an unrefreshable line
     * there clears the confirmation just the same.
     */
    private boolean recomputeSucceedingPeriod(Long periodId, LoanApplication app) {
        FinancialPeriod self = periods.findById(periodId).orElse(null);
        if (self == null || self.getOrdinal() == 0) return false;
        for (FinancialPeriod p : periods.findByApplicationIdOrderByOrdinalAsc(app.getId())) {
            if (p.getOrdinal() == self.getOrdinal() - 1) {
                return recomputeDerived(p.getId(), app);
            }
        }
        return false;
    }

    private static boolean sameCurrency(FinancialPeriod a, FinancialPeriod b) {
        return a.getCurrency() != null && b.getCurrency() != null
                && a.getCurrency().equalsIgnoreCase(b.getCurrency());
    }

    /**
     * Whole months spanned by {@code [start, end]} INCLUSIVE of both ends, so 2024-04-01..2024-09-30
     * is 6 and 2023-04-01..2024-03-31 is 12. Null when either date is missing or unparseable, or
     * when the span is not positive.
     *
     * <p>A null is NOT a licence to assume a full year, and the caller must not treat it as one:
     * it is only reached once a {@code periodStart} HAS been supplied, so it means "the caller
     * stated a span and it could not be read". Defaulting there is the exact defect the spread
     * path is hardened against — a mistyped stub date would record FULL_YEAR / factor 1.0, leave
     * the flows un-annualised, and send leverage roughly twice as bad as reality to the grade with
     * nothing anywhere saying the date was unread. {@link #spread} therefore rejects it (400).
     * A period that states NO span at all never gets here and IS treated as a full year, which is
     * what every period spread before the length was captured was implicitly assumed to be.
     */
    private static Integer monthsBetween(String startIso, String endIso) {
        java.time.LocalDate start = parsePeriodEnd(startIso);
        java.time.LocalDate end = parsePeriodEnd(endIso);
        if (start == null || end == null || !end.isAfter(start)) return null;
        // The span is inclusive of both ends, so the exclusive upper bound is end + 1 day.
        java.time.LocalDate bound = end.plusDays(1);
        // NEAREST whole month, not the truncated count. Truncating is not a rounding nicety here:
        // a 52/53-week financial year ending 2024-03-30 spans 11 months and 30 days, which
        // truncates to 11 and annualises every flow line by 12/11 = 1.0909 — a ~9% inflation of
        // revenue, EBITDA and cash flow going into the grade, on a period that is a full year.
        // So the span is compared against the two adjacent month boundaries and the closer one
        // wins; a genuine half-month tie settles DOWN, which annualises upward and is the
        // conservative direction for leverage.
        long lower = java.time.temporal.ChronoUnit.MONTHS.between(start, bound);
        if (lower < 0) return null;
        long toLower = java.time.temporal.ChronoUnit.DAYS.between(start.plusMonths(lower), bound);
        long toUpper = java.time.temporal.ChronoUnit.DAYS.between(bound, start.plusMonths(lower + 1));
        long months = toUpper < toLower ? lower + 1 : lower;
        // 0 is possible for a span shorter than half a month; the caller's 1..36 range check
        // rejects it by name rather than dividing by it.
        if (months < 0 || months > Integer.MAX_VALUE) return null;
        return (int) months;
    }

    /**
     * Evaluates a resolved FINANCIAL_TEMPLATE's extra derived lines over {@code base} and returns
     * {key → value}. {@code base} is never mutated.
     * <p>Evaluation follows DEPENDENCY order ({@code FormulaGraph}), not declaration order: a
     * derived line may reference another derived line of the same template, and under declaration
     * order a forward reference resolved to 0 silently (the evaluator's unknown-identifier
     * convention) — a wrong deterministic figure with no error anywhere. A template that is
     * already hand-ordered correctly gets the identical order, so its figures are unchanged.
     * <p>A key that collides with an entered/canonical line is skipped (never overwrites the
     * authoritative value). {@code failOnBadFormula} decides what a formula the evaluator
     * refuses does: the SPREAD path passes true so building a grid against a broken template
     * fails loudly, naming the template and the line, instead of the anonymous "Missing ')'"
     * the raw evaluator throws; the OVERRIDE path passes false so a defect in the master can
     * never block an analyst's correction — the line is skipped, and the caller clears the
     * spread's confirmation because it could not be proven fresh.
     */
    private Map<String, Double> evaluateTemplateDerived(
            com.helix.origination.client.FinancialTemplateClient.FinancialTemplate tmpl,
            Map<String, Double> base, String reference, boolean failOnBadFormula) {
        Map<String, String> formulas = new LinkedHashMap<>();
        for (var d : tmpl.extraDerived()) {
            if (d.key() == null || d.formula() == null) continue;
            // A template line is ignored when its key is ALREADY TAKEN — either because this
            // period carries a value for it, or because the key belongs to the canonical chart at
            // all. The second test is what makes the answer a property of the KEY rather than of
            // the period: a CASH-FLOW key is absent on the oldest period of every spread, so
            // `base.containsKey` alone would ignore a colliding template CAPEX on the periods that
            // have a statement and COMPUTE it on the one that does not — one declared line meaning
            // two different things down one grid, with only a log line to say so. config-service
            // rejects such a template at submit; this is the belt-and-braces for one that was
            // seeded before the gate existed, and it now behaves identically on every period.
            if (base.containsKey(d.key()) || CanonicalTaxonomy.isCanonicalLine(d.key())) {
                log.warn("Template {} derived line '{}' collides with a canonical/entered line on {} — "
                                + "keeping the authoritative value, ignoring the template line",
                        tmpl.templateKey(), d.key(), reference);
                continue;
            }
            formulas.putIfAbsent(d.key(), d.formula());
        }
        if (formulas.isEmpty()) return new LinkedHashMap<>();

        // Dependency edges come from the parse-only pass. If ANY formula does not analyse
        // cleanly, its identifier set is incomplete, so an ordering derived from it could be
        // wrong in a way that silently resolves a reference to 0 — the exact defect being fixed.
        // In that case fall back to declaration order (today's behaviour) and let the eval below
        // report the real problem. Such a template is rejected at authoring time anyway.
        Map<String, Set<String>> deps = new LinkedHashMap<>();
        boolean analysable = true;
        for (var e : formulas.entrySet()) {
            var analysis = com.helix.common.formula.FormulaEvaluator.analyse(e.getValue());
            if (!analysis.ok()) {
                log.warn("Template {} derived line '{}' does not parse ({}) on {} — falling back to "
                        + "declaration order", tmpl.templateKey(), e.getKey(), analysis.error(), reference);
                analysable = false;
                break;
            }
            Set<String> refs = new java.util.LinkedHashSet<>(analysis.identifiers());
            refs.retainAll(formulas.keySet());
            deps.put(e.getKey(), refs);
        }
        List<String> evaluationOrder;
        if (!analysable) {
            evaluationOrder = new ArrayList<>(formulas.keySet());
        } else {
            var order = com.helix.common.formula.FormulaGraph.order(deps);
            evaluationOrder = new ArrayList<>(order.ordered());
            if (!order.acyclic()) {
                // Rejected at authoring time; a legacy/seeded template could still carry a cycle.
                // Fall back to declaration order for the cyclic subset — deterministic, and no
                // worse than the pre-topological behaviour.
                log.warn("Template {} derived lines {} form a dependency cycle — evaluating them in "
                        + "declaration order on {}", tmpl.templateKey(), order.cyclic(), reference);
                evaluationOrder.addAll(order.cyclic());
            }
        }

        Map<String, Double> vars = new LinkedHashMap<>(base);
        Map<String, Double> out = new LinkedHashMap<>();
        for (String key : evaluationOrder) {
            String formula = formulas.get(key);
            double v;
            try {
                v = com.helix.common.formula.FormulaEvaluator.eval(formula, vars);
            } catch (RuntimeException ex) {
                if (failOnBadFormula) {
                    throw ApiException.badRequest(
                            ("FINANCIAL_TEMPLATE '%s' derived line '%s' has an invalid formula \"%s\" (%s) — "
                            + "fix the template master; %s cannot be spread against it")
                                    .formatted(tmpl.templateKey(), key, formula, ex.getMessage(), reference));
                }
                log.warn("Template {} derived line '{}' has an invalid formula \"{}\" ({}) — skipped on {}",
                        tmpl.templateKey(), key, formula, ex.getMessage(), reference);
                continue;
            }
            vars.put(key, v);
            out.put(key, v);
        }
        return out;
    }

    /**
     * Merges the resolved template's extra ratios into the standard ratio set. The standard set
     * always wins (a template can augment, never redefine, the credit ratio language) — a
     * collision is logged rather than left invisible, and config-service now rejects one at
     * authoring time. An unparseable formula fails naming the template and the ratio key.
     *
     * <h2>An authored ratio whose denominator is ~0 is ABSENT, not zero</h2>
     * <p>{@code StandardRatios.undefinedKeys} gave the STANDARD set an undefined-vs-zero story:
     * a consumer can tell {@code safeDiv}'s fallback from a figure, so a borrower with real debt
     * and zero EBITDA no longer answers a leverage parameter in the BEST band. An authored ratio
     * had no such story — {@code FormulaEvaluator} applies the same {@code safeDiv} convention
     * inside the formula, so {@code "PROMOTER_NET_WORTH / TOTAL_DEBT"} published {@code 0.0} for a
     * borrower with no debt (cover that is infinite, the strongest case) exactly as it did for one
     * whose promoter net worth is genuinely nil (no cover at all, the weakest). Indistinguishable,
     * and in the same direction that made the standard-set defect consequential.
     *
     * <p>So {@link com.helix.common.formula.FormulaEvaluator#evalRoundedFigure} is asked whether
     * the figure it just produced rests on a substitution, and an undefined ratio is simply NOT
     * PUBLISHED. That lands on the same consumer behaviour as the standard set's {@code null},
     * through the presence test every consumer already applies — {@code ModuleSourceResolver}
     * key-tests {@code in.ratios()} and leaves the parameter unanswered, which for a MANDATORY
     * parameter means a human must answer it before the scorecard can be confirmed. No contract
     * changed and no configuration was invented to get there.
     *
     * <p>Why OMIT here where {@code StandardRatios} keeps publishing: the standard set's key list
     * is an enforced invariant ({@code StandardRatios.KEYS} is self-checked against what
     * {@code compute} emits), so dropping a key there would break consumers that rely on the set
     * being complete — which is the whole reason the answer had to be a separate method. The
     * authored set has no such invariant: a template's ratios are whatever it declares, already
     * vary by resolved template, and are already absent for any deal whose template does not
     * declare them. Absence is therefore already a state every consumer handles.
     *
     * <h2>What this does NOT close</h2>
     * <p>The authored DERIVED LINES evaluated by {@code evaluateTemplateDerived} have the same
     * exposure and are deliberately left: a derived line goes into the CHART, and every chart
     * consumer reads it with {@code getOrDefault(key, 0.0)}, so for a derived line "absent" and
     * "zero" are already the same value downstream by construction. Giving those the distinction
     * needs an {@code undefinedKeys}-shaped side channel on the chart itself and is a larger,
     * separate change — not something omission here can buy.
     *
     * <p>Nor does it let a template DECLARE its own convention (an authored ratio that wants to
     * publish, say, 99.0 for an uncapped coverage the way {@code StandardRatios.coverage} does).
     * That would need a new field on the {@code FINANCIAL_TEMPLATE} payload and so a governed
     * master change with maker-checker behind it; it is not invented here. An author who wants a
     * specific value for the zero-denominator case can already write it today, explicitly and
     * visibly, as {@code IF(TOTAL_DEBT > 0, PROMOTER_NET_WORTH / TOTAL_DEBT, 99)} — which the
     * evaluator correctly reports as DEFINED, because it discounts the untaken branch.
     */
    private void mergeTemplateRatios(com.helix.origination.client.FinancialTemplateClient.FinancialTemplate tmpl,
                                     Map<String, Double> values, Map<String, Double> ratios, String reference) {
        for (var r : tmpl.extraRatios()) {
            if (r.key() == null || r.formula() == null) continue;
            if (ratios.containsKey(r.key())) {
                // Documented precedence, not an anomaly, and this runs per period on every
                // analysis/credit-inputs read — debug level keeps a legacy colliding template
                // from flooding the log. The authoring gate is where a collision gets loud.
                log.debug("Template {} ratio '{}' collides with the standard ratio set on {} — the "
                        + "standard ratio stands, the template formula is ignored",
                        tmpl.templateKey(), r.key(), reference);
                continue;
            }
            try {
                var figure = com.helix.common.formula.FormulaEvaluator
                        .evalRoundedFigure(r.formula(), values);
                if (figure.undefined()) {
                    // Not an anomaly — a sparse early period legitimately has no denominator — so
                    // debug, for the same reason the collision above is debug: this runs per period
                    // on every /analysis and /credit-inputs read. The OMISSION is the signal, and
                    // it is visible in the response itself rather than only in a log.
                    log.debug("Template {} ratio '{}' is undefined on {} — its formula \"{}\" rests "
                                    + "on a ~0 denominator for this period, so it is OMITTED rather "
                                    + "than published as 0.0 (absent, not zero)",
                            tmpl.templateKey(), r.key(), reference, r.formula());
                    continue;
                }
                ratios.put(r.key(), figure.value());
            } catch (RuntimeException ex) {
                throw ApiException.badRequest(
                        ("FINANCIAL_TEMPLATE '%s' ratio '%s' has an invalid formula \"%s\" (%s) — fix the "
                        + "template master; %s cannot be analysed against it")
                                .formatted(tmpl.templateKey(), r.key(), r.formula(), ex.getMessage(), reference));
            }
        }
    }

    /**
     * The analyst confirm-gate: the single transition that RELEASES a spread's figures to rating,
     * capital and pricing.
     *
     * <p><b>Segregation of duties.</b> The checker must not be a MAKER of any figure standing on
     * this spread. Until this gate carried that rule, one person could type a revenue and, in the
     * next request, make it the figure the grade is computed from; the platform guarded a GENERATED
     * DOCUMENT more strictly than the figures that drive the grade (compare
     * {@code DocGenService.confirm}, which has always refused maker == checker).
     *
     * <p>Two kinds of actor author a figure here, and both count:
     * <ul>
     *   <li>the author of the LATEST {@link SpreadVersion} — the version this call stamps as
     *       confirmed. So re-spreading under a second analyst legitimately lets the first one check
     *       it, and a resubmission by the checker needs a different checker again.</li>
     *   <li>every actor who has OVERRIDDEN a cell that is still standing. An override rewrites the
     *       effective value a ratio is computed from, which is exactly as consequential as typing
     *       it in the first place, and {@link #overrideCell} records no version row — so keying on
     *       the version alone would have let an overrider confirm their own figure change. The set
     *       resets naturally per version: {@link #spread} deletes every period and cell before
     *       rebuilding, so only overrides made against the CURRENT grid are in it.</li>
     * </ul>
     *
     * <p>A spread with NO version row at all cannot demonstrate segregation (the maker is unknown),
     * so it is refused rather than waved through: the version timeline is written best-effort inside
     * {@link #spread}, and treating its absence as "no maker, therefore no conflict" would turn a
     * failed history write into a way past the gate. Re-posting the spread writes a fresh version
     * row, so a transient history-write failure is recoverable; a deterministic one leaves the deal
     * unconfirmable until it is fixed, which the WARN logged below exists to make diagnosable.
     *
     * <p><b>Completeness is NOT checked here.</b> The only completeness rule this method could
     * enforce today is "at least one period exists", which it does. A real one ("the latest period carries the lines this regime requires
     * before a grade may be computed") needs a governed list of mandatory taxonomy keys, and the
     * resolved {@code FINANCIAL_TEMPLATE} master has no such entry — it carries extra input lines,
     * derived formulas, ratio formulas and the extraction map, none of which says what is
     * mandatory. Hard-coding a list of required keys in Java would put a regime-specific value in
     * code, which this codebase forbids, and would reject legitimate partial spreads (the doc-intel
     * DRAFT starts with whatever a statement actually yielded). The honest fix is a
     * {@code mandatoryLines} entry on the FINANCIAL_TEMPLATE payload plus a reader on
     * {@code FinancialTemplateClient}; it is proposed, not implemented, because both of those live
     * outside this change.
     */
    @Transactional
    public LoanApplication confirmSpread(String reference, String actor) {
        LoanApplication app = get(reference);
        if (periods.findByApplicationIdOrderByOrdinalAsc(app.getId()).isEmpty()) {
            throw ApiException.badRequest("Nothing to confirm — no spread exists for this application");
        }
        // DEMO DATA NEVER BECOMES A FIGURE OF RECORD. The demo build's "Load demo financials" writes
        // every sample line with sourceDocument SIMULATED (DealWorkspace); the UI disables Confirm
        // while any cell says so, and this is the server half of that promise (UI-REDESIGN-PLAN §25
        // deferred backend item). Checked before segregation of duties: no actor may confirm it.
        // The marker is matched through SourceMarkers.isSimulated, not trim(): a trailing U+00A0 or
        // U+200B escaped trim(), so such demo lines could be confirmed as a spread of record.
        List<SpreadCell> simulated = cells.findByApplicationId(app.getId()).stream()
                .filter(c -> SourceMarkers.isSimulated(c.getSourceDocument()))
                .toList();
        if (!simulated.isEmpty()) {
            throw ApiException.conflict(("SIMULATED_SPREAD: Demo data cannot become a spread of record — %d "
                    + "cell(s) of %s's spread carry sourceDocument SIMULATED (e.g. %s). Replace the demo "
                    + "periods with the borrower's own figures, then confirm.")
                    .formatted(simulated.size(), reference, simulated.get(0).getTaxonomyKey()));
        }
        List<SpreadVersion> all = spreadVersions.findByApplicationIdOrderByVersionNoAsc(app.getId());
        SpreadVersion latest = all.isEmpty() ? null : all.get(all.size() - 1);
        String maker = latest == null ? null : latest.getCreatedBy();
        if (maker == null || maker.isBlank()) {
            // Not externally triggerable: spread() records the version for every path that creates
            // periods, and spread_versions has existed since the V1 baseline. It is reachable only
            // if that best-effort write was swallowed, which is worth seeing in the log.
            log.warn("Spread confirm refused for {}: periods exist but no spread version records "
                    + "their author, so segregation of duties cannot be established", reference);
            throw ApiException.forbiddenAutonomy(
                    ("Cannot confirm the spread for %s: no spread version records who entered it, so "
                    + "this confirmation cannot be shown to come from a second human. Re-post the "
                    + "spread to restore the version timeline, then confirm it.").formatted(reference));
        }
        if (maker.equalsIgnoreCase(actor) && "FINEXTRACT".equals(latest.getSource())) {
            // D-A1: adopting a FinExtract batch makes the adopter this version's maker. Bulk adoption
            // changes the granularity of the act, not its segregation of duties.
            throw ApiException.forbiddenAutonomy(
                    ("Confirmer '%s' adopted the FinExtract batch that drafted spread version %d for %s — "
                    + "the human who accepted a batch of extracted figures cannot be the human who releases "
                    + "them to rating, capital and pricing; maker must differ from checker")
                            .formatted(actor, latest.getVersionNo(), reference));
        }
        if (maker.equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy(
                    ("Confirmer '%s' entered spread version %d for %s — the confirmation that "
                    + "releases these figures to rating, capital and pricing must come from a "
                    + "second human; maker must differ from checker")
                            .formatted(actor, latest.getVersionNo(), reference));
        }
        // An override rewrites the effective value downstream reads, so its author is a maker too.
        for (SpreadCell c : cells.findByApplicationId(app.getId())) {
            if (c.isOverridden() && c.getOverriddenBy() != null
                    && c.getOverriddenBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy(
                        ("Confirmer '%s' overrode %s on this spread of %s — the human who changed a "
                        + "figure cannot be the human who releases it to rating, capital and "
                        + "pricing; maker must differ from checker")
                                .formatted(actor, c.getTaxonomyKey(), reference));
            }
        }

        app.setSpreadConfirmed(true);
        applications.save(app);
        // Confirmation is a SINGLE authoritative pointer: clear it on every prior version,
        // then stamp only the latest — so the timeline never shows two "confirmed" versions
        // after a re-confirm. History only; the gate itself is the spreadConfirmed flag above.
        for (SpreadVersion v : all) {
            if (v.isConfirmed()) { v.setConfirmed(false); v.setConfirmedBy(null); v.setConfirmedAt(null); }
        }
        latest.setConfirmed(true);
        latest.setConfirmedBy(actor);
        latest.setConfirmedAt(Instant.now());
        spreadVersions.saveAll(all);
        audit.human(actor, "SPREAD_CONFIRMED", "Application", reference,
                "Checker confirmed the spread entered by '%s' (version %d); it may now feed rating, "
                        .formatted(maker, latest.getVersionNo()) + "capital and pricing",
                Map.of("maker", maker, "checker", actor, "versionNo", latest.getVersionNo()));
        return app;
    }

    // ---------------------------------------------------------------- analysis

    @Transactional(readOnly = true)
    public SpreadAnalysis analysis(String reference) {
        LoanApplication app = get(reference);
        List<FinancialPeriod> ps = periods.findByApplicationIdOrderByOrdinalAsc(app.getId());
        List<PeriodAnalysis> periodViews = new ArrayList<>();
        // Native values per period feed the (unit-free) ratios; presentation-normalised
        // values feed cross-period trends so currency switches don't corrupt growth.
        Map<Integer, Map<String, Double>> normalisedByOrdinal = new LinkedHashMap<>();
        String presentationCurrency = null;

        var tmpl = financialTemplates.resolve(app.getJurisdiction(), app.getSector(), app.getSegment());

        Map<String, Double> annualisation = new LinkedHashMap<>();
        // The LATEST period's native, annualised figures — what the benchmark flags are judged on.
        Map<String, Double> latestAnnualised = null;
        for (FinancialPeriod p : ps) {
            List<SpreadCell> periodCells = cells.findByPeriodId(p.getId());
            Map<String, Double> values = new LinkedHashMap<>();
            Map<String, Double> entered = new LinkedHashMap<>();
            List<CellView> views = new ArrayList<>();
            // Order: canonical input, canonical derived, the cash-flow statement, then any template
            // extra input/derived lines. A cash-flow line is absent on a period with no prior
            // period, and the ordered read simply skips a key that has no cell.
            // A SET, not a list: the read below emits one row per entry, so a key appearing twice
            // emits the SAME cell twice — a duplicated grid row, a duplicated CSV row, and a
            // ratio-set input map that looks fine because the second put overwrites the first. A
            // template APPROVED BEFORE a key became canonical is exactly how that happens (the
            // authoring gate now rejects the collision, but it cannot un-approve a live master),
            // and so is a template that declares one key twice. First position wins, which keeps
            // the canonical chart order for every canonical key.
            java.util.Set<String> ordered = new java.util.LinkedHashSet<>(CanonicalTaxonomy.INPUT_LINES);
            ordered.addAll(CanonicalTaxonomy.DERIVED_LINES);
            ordered.addAll(CanonicalTaxonomy.CASH_FLOW_LINES);
            for (var l : tmpl.extraInputs()) ordered.add(l.key());
            for (var d : tmpl.extraDerived()) ordered.add(d.key());
            for (String key : ordered) {
                periodCells.stream().filter(c -> c.getTaxonomyKey().equals(key)).findFirst()
                        .ifPresent(c -> {
                            values.put(c.getTaxonomyKey(), c.getValue());
                            if (!c.isDerived()) entered.put(c.getTaxonomyKey(), c.getValue());
                            views.add(toView(c));
                        });
            }
            // ANNUALISE BEFORE RATIOS. On a full-year period this is the identity and `values`
            // itself comes back, so every existing spread's ratio set is byte-identical.
            Map<String, Double> annualised = annualise(values, entered, p, tmpl, reference);
            // Ratios: the standard set (unchanged) MERGED with the template's extra ratios
            // (formula-driven over this period's ANNUALISED values). Standard keys are never
            // overwritten.
            Map<String, Double> ratios = Ratios.compute(annualised);
            mergeTemplateRatios(tmpl, annualised, ratios, reference);
            // Trends compare periods, so they read the ANNUALISED + currency-normalised figures:
            // a 6-month stub against a full year would otherwise read as a 50% collapse in revenue.
            normalisedByOrdinal.put(p.getOrdinal(), normalise(annualised, p));
            if (p.getOrdinal() == 0) latestAnnualised = annualised;
            if (p.getPresentationCurrency() != null) presentationCurrency = p.getPresentationCurrency();
            double factor = p.effectiveAnnualisationFactor();
            if (factor != 1.0) annualisation.put(p.getLabel(), factor);
            periodViews.add(new PeriodAnalysis(p.getId(), p.getLabel(), p.getGaap(), p.getCurrency(),
                    views, ratios,
                    // presentationValues restate the statement AS REPORTED (not annualised), so the
                    // grid a reader compares against the source document stays the document's own
                    // figures, just in the presentation currency.
                    p.getPresentationCurrency(), p.getFxToPresentation(), normalise(values, p),
                    p.getPeriodEnd(), p.getFxRateSource(),
                    p.getFxFlowRate(), p.getFxFlowRateSource(),
                    p.getPeriodStart(), p.getPeriodMonths(), p.isStubPeriod(),
                    p.getAnnualisationFactor(), p.getAnnualisationBasis(), annualised));
        }

        // Trends on presentation-normalised values (the currency-consistency fix).
        Map<String, Double> trends = trends(normalisedByOrdinal);
        // Benchmark flags recompute ratios, so they must read a map in ONE unit. That used to be
        // true of the normalised map because a single FX rate was applied to every line; now that
        // the P&L takes the period-average rate and the balance sheet the closing rate, a mixed
        // ratio like debt/EBITDA computed over the normalised map is out by closing/average. They
        // read the LATEST period's native annualised figures instead — one currency, and the same
        // figures the reported ratios and the rating feed are computed from.
        List<String> flags = benchmarkFlags(latestAnnualised);
        boolean currencyConsistent = ps.stream()
                .map(FinancialPeriod::getCurrency).filter(java.util.Objects::nonNull)
                .distinct().count() <= 1;
        return new SpreadAnalysis(reference, app.isSpreadConfirmed(), periodViews, trends, flags,
                presentationCurrency, currencyConsistent, tmpl.templateKey(), annualisation);
    }

    /**
     * The spread of record as the facility assessment engine reads it ({@code GET /api/applications/{ref}/spread-of-record},
     * roadmap Theme B1–B3). States facts only — confirmed or not, the confirmed version, how many cells carry the
     * SIMULATED demo marker — and every period's values on the same annual footing {@link #creditInputs} hands
     * the rating path (flows of a part-year period restated, stocks as reported). The consumer refuses what it
     * must; this read refuses nothing and writes nothing.
     */
    @Transactional(readOnly = true)
    public com.helix.origination.dto.Dtos.SpreadOfRecord spreadOfRecord(String reference) {
        LoanApplication app = get(reference);
        var tmpl = financialTemplates.resolve(app.getJurisdiction(), app.getSector(), app.getSegment());
        List<com.helix.origination.dto.Dtos.SpreadOfRecordPeriod> out = new ArrayList<>();
        for (FinancialPeriod p : periods.findByApplicationIdOrderByOrdinalAsc(app.getId())) {
            Map<String, Double> values = new LinkedHashMap<>();
            Map<String, Double> entered = new LinkedHashMap<>();
            for (SpreadCell c : cells.findByPeriodId(p.getId())) {
                values.put(c.getTaxonomyKey(), c.getValue());
                if (!c.isDerived()) entered.put(c.getTaxonomyKey(), c.getValue());
            }
            out.add(new com.helix.origination.dto.Dtos.SpreadOfRecordPeriod(p.getLabel(), p.getOrdinal(),
                    p.getCurrency(), p.getPeriodEnd(), p.getPeriodMonths(), p.getAnnualisationFactor(),
                    annualise(values, entered, p, tmpl, reference)));
        }
        List<String> simulated = cells.findByApplicationId(app.getId()).stream()
                .filter(c -> SourceMarkers.isSimulated(c.getSourceDocument()))
                .map(SpreadCell::getTaxonomyKey).distinct().sorted().toList();
        int simulatedCount = (int) cells.findByApplicationId(app.getId()).stream()
                .filter(c -> SourceMarkers.isSimulated(c.getSourceDocument())).count();
        List<SpreadVersion> versions = spreadVersions.findByApplicationIdOrderByVersionNoAsc(app.getId());
        SpreadVersion latest = versions.isEmpty() ? null : versions.get(versions.size() - 1);
        SpreadVersion confirmed = app.isSpreadConfirmed() && latest != null && latest.isConfirmed() ? latest : null;
        List<com.helix.origination.dto.Dtos.SpreadOfRecordFacility> fac = facilities
                .findByApplicationIdOrderByOrdinalAsc(app.getId()).stream()
                .map(f -> new com.helix.origination.dto.Dtos.SpreadOfRecordFacility(f.getId(), f.getReference(),
                        f.getOrdinal(), f.getFacilityType(), f.getAmount(), f.getCurrency(), f.getTenorMonths(),
                        f.isPrimary(), f.getIndicativeRate(), f.getPurpose()))
                .toList();
        return new com.helix.origination.dto.Dtos.SpreadOfRecord(app.getReference(), app.getJurisdiction(),
                app.getSegment(), app.getSector(), app.getCurrency(), app.getStatus(), app.isSpreadConfirmed(),
                latest == null ? null : latest.getVersionNo(), latest == null ? null : latest.getCreatedBy(),
                confirmed == null ? null : confirmed.getVersionNo(),
                confirmed == null ? null : confirmed.getConfirmedBy(),
                confirmed == null ? null : confirmed.getConfirmedAt(),
                simulatedCount, simulated, out, fac,
                "Periods newest first (ordinal 0 = latest); values are the annual footing the rating path reads "
                        + "(a part-year period's flows restated by its annualisation factor, stocks as reported); "
                        + "confirmedVersionNo is the spread version confirmed now, null when the spread is not confirmed");
    }

    @Transactional(readOnly = true)
    public CreditInputs creditInputs(String reference) {
        LoanApplication app = get(reference);
        List<FinancialPeriod> ps = periods.findByApplicationIdOrderByOrdinalAsc(app.getId());
        Map<String, Double> latest = new LinkedHashMap<>();
        // Normalised per period so cross-period trends are currency-consistent.
        Map<Integer, Map<String, Double>> normalisedByOrdinal = new LinkedHashMap<>();
        var tmpl = financialTemplates.resolve(app.getJurisdiction(), app.getSector(), app.getSegment());
        FinancialPeriod latestPeriod = null;
        for (FinancialPeriod p : ps) {
            Map<String, Double> values = new LinkedHashMap<>();
            Map<String, Double> entered = new LinkedHashMap<>();
            for (SpreadCell c : cells.findByPeriodId(p.getId())) {
                values.put(c.getTaxonomyKey(), c.getValue());
                if (!c.isDerived()) entered.put(c.getTaxonomyKey(), c.getValue());
            }
            // THE figure path. A part-year period's flows are put on an annual footing BEFORE the
            // ratios that feed rating, capital and pricing are computed — raw stub flows would make
            // leverage and coverage lie by exactly the fraction of the year missing. Balance-sheet
            // stocks are period-end balances and are passed through untouched. Full-year period →
            // the identity, so every existing deal's grade and price are unchanged.
            Map<String, Double> annualised = annualise(values, entered, p, tmpl, reference);
            normalisedByOrdinal.put(p.getOrdinal(), normalise(annualised, p));
            if (p.getOrdinal() == 0) {
                latest = annualised;   // native currency for the authoritative path, annual footing
                latestPeriod = p;
            }
        }
        // Standard ratios + the resolved template's extra ratios, so downstream consumers
        // (e.g. the scoring-model engine's RATIO:* parameter source) can reference them too.
        Map<String, Double> ratios = Ratios.compute(latest);
        mergeTemplateRatios(tmpl, latest, ratios, reference);
        // Additive: the full facility list + collateral cover (the deal envelope's building blocks)
        // so risk-service can capitalise & price PER FACILITY. Ordered by facility ordinal so index 0
        // is the primary; every existing consumer that reads only the scalar fields is unaffected.
        List<CreditFacility> facilityInputs = facilities.findByApplicationIdOrderByOrdinalAsc(app.getId())
                .stream()
                .map(f -> new CreditFacility(f.getId(), f.getReference(), f.getFacilityType(),
                        f.getAmount(), f.getCurrency(), f.getTenorMonths(), f.isPrimary()))
                .toList();
        List<CreditCollateral> collateralInputs = collaterals.findByApplicationId(app.getId())
                .stream()
                .map(c -> new CreditCollateral(c.getFacilityId(), c.getCollateralType(), c.getMarketValue()))
                .toList();

        return new CreditInputs(app.getReference(), app.getCounterpartyId(), app.getCounterpartyRef(),
                app.getCounterpartyName(), app.getJurisdiction(), app.getSegment(), app.getSector(),
                app.getFacilityType(),
                app.getRequestedAmount(), app.getCurrency(), app.getTenorMonths(), app.getCollateralType(),
                app.getCollateralValue(), app.isSecured(), app.isSpreadConfirmed(),
                latest, ratios, trends(normalisedByOrdinal),
                facilityInputs, collateralInputs,
                latestPeriod == null ? null : latestPeriod.getPeriodMonths(),
                latestPeriod == null ? null : latestPeriod.getAnnualisationFactor(), app.getScheme());
    }

    private static java.time.LocalDate parsePeriodEnd(String iso) {
        if (iso == null || iso.isBlank()) return null;
        try { return java.time.LocalDate.parse(iso.trim()); } catch (Exception e) { return null; }
    }

    /**
     * Restates a period's lines onto an ANNUAL footing, in the same order and with exactly the
     * same key set as {@code values}, so no consumer sees a line appear or disappear.
     *
     * <p>The order matters and is not the same as "multiply the grid by the factor":
     * <ol>
     *   <li>ENTERED flow lines are scaled ({@code REVENUE} of a 6-month period doubles); entered
     *       balance-sheet stocks are not (a closing debt balance is already an annual figure).</li>
     *   <li>The single-period derived lines are RE-DERIVED from those annualised inputs rather than
     *       scaled. {@code DEBT_SERVICE = INTEREST_EXPENSE + CURRENT_PORTION_LTD} mixes a flow with
     *       a stock, so scaling the total would double-count the stock leg and understate DSCR.</li>
     *   <li>The cash-flow-statement lines ARE scaled: every one of them is a movement over the
     *       period, and re-deriving them here is impossible (the prior balance sheet is not in
     *       this map).</li>
     *   <li>Template extra derived lines are re-evaluated over the annualised base, so a governed
     *       chart's own computed lines are as annual as the canonical ones. A broken template
     *       formula is tolerated here (this is a read path) and the reported figure stands.</li>
     *   <li>Anything left — a template extra INPUT line, whose flow/stock nature is declared
     *       nowhere — is copied verbatim. Guessing would fabricate a figure.</li>
     * </ol>
     *
     * <p>Factor 1.0 returns {@code values} itself, which is what makes every full-year spread in
     * the platform byte-identical to before annualisation existed.
     */
    private Map<String, Double> annualise(Map<String, Double> values, Map<String, Double> entered,
                                          FinancialPeriod p,
                                          com.helix.origination.client.FinancialTemplateClient.FinancialTemplate tmpl,
                                          String reference) {
        double factor = p.effectiveAnnualisationFactor();
        if (factor == 1.0) return values;

        Map<String, Double> base = new LinkedHashMap<>(CanonicalTaxonomy.annualiseFlows(entered, factor));
        base.putAll(CanonicalTaxonomy.deriveAll(base));
        // Cash-flow lines: scale the persisted (as-reported) movement.
        for (String key : CanonicalTaxonomy.CASH_FLOW_LINES) {
            Double v = values.get(key);
            if (v != null) base.put(key, Math.round(v * factor * 100.0) / 100.0);
        }
        base.putAll(evaluateTemplateDerived(tmpl, base, reference, false));

        Map<String, Double> out = new LinkedHashMap<>();
        for (var e : values.entrySet()) {
            Double annual = base.get(e.getKey());
            // 2 dp on a restated figure: it is money, it is printed in the CSV export, and it must
            // round-trip identically between the API, the export and any recomputation of it.
            out.put(e.getKey(), annual == null ? e.getValue() : Math.round(annual * 100.0) / 100.0);
        }
        return out;
    }

    /**
     * Restates every monetary line into the presentation currency, applying the period's FLOW rate
     * to P&amp;L / cash-flow lines and its CLOSING rate to balance-sheet stocks — the statement
     * translation convention. The two rates are equal unless the FX_RATE master states a period
     * average (or the analyst supplied one), in which case {@code fxFlowRateSource} says so.
     * A line the canonical chart does not classify takes the closing rate, the conservative choice
     * for an unknown line, and one that is byte-identical whenever the rates agree.
     *
     * <p>A two-rate translation cannot make every COMPOSITE line equal the sum of its translated
     * parts, and pretending otherwise is what puts a plug line into a real statement. The two
     * composites are handled explicitly rather than left to chance:
     * <ul>
     *   <li>{@code DEBT_SERVICE} = interest (a flow) + current portion of LTD (a stock) is
     *       RE-DERIVED from the two translated components, so the coverage denominator on the
     *       presentation grid is the sum of the rows above it. Same treatment annualisation gives
     *       it, for the same reason.</li>
     *   <li>The cash-flow statement is translated WHOLE at the closing rate, deliberately NOT
     *       re-derived from its translated components. That is what keeps {@code CFO + CFI + CFF}
     *       still equal to the movement in the translated {@code CASH} balance. Re-deriving
     *       {@code CFO_INDIRECT} from an average-rate PAT would break that tie and require an
     *       "effect of exchange rate changes on cash" plug — a figure nobody reported.</li>
     * </ul>
     */
    private Map<String, Double> normalise(Map<String, Double> values, FinancialPeriod p) {
        return normalise(values, p.effectiveStockRate(), p.effectiveFlowRate());
    }

    private Map<String, Double> normalise(Map<String, Double> values, double stockRate, double flowRate) {
        if (stockRate == 1.0 && flowRate == 1.0) return values;
        Map<String, Double> out = new LinkedHashMap<>();
        for (var e : values.entrySet()) {
            // Only the P&L takes the average rate. Everything else — balance-sheet stocks, the
            // cash-flow statement and any unclassified template line — takes the closing rate,
            // which is what keeps the translated cash-flow statement reconciling to the movement in
            // the translated CASH balance instead of needing a plug.
            double rate = CanonicalTaxonomy.isAverageRateTranslated(e.getKey()) ? flowRate : stockRate;
            out.put(e.getKey(), Math.round(e.getValue() * rate * 100.0) / 100.0);
        }
        // DEBT_SERVICE re-derived from the translated components, so the presentation grid's
        // coverage denominator adds up. Only when both legs are on the grid: with one of them
        // absent the reported total is the better answer, and a partial re-derivation would
        // silently drop the missing leg.
        Double interest = out.get("INTEREST_EXPENSE");
        Double cpltd = out.get("CURRENT_PORTION_LTD");
        if (out.containsKey("DEBT_SERVICE") && interest != null && cpltd != null) {
            out.put("DEBT_SERVICE", Math.round((interest + cpltd) * 100.0) / 100.0);
        }
        return out;
    }

    private Map<String, Double> trends(Map<Integer, Map<String, Double>> byOrdinal) {
        Map<String, Double> trends = new LinkedHashMap<>();
        Map<String, Double> latest = byOrdinal.get(0);
        Map<String, Double> prior = byOrdinal.get(1);
        if (latest != null && prior != null) {
            trends.put("REVENUE_GROWTH", growth(latest.get("REVENUE"), prior.get("REVENUE")));
            trends.put("EBITDA_GROWTH", growth(latest.get("EBITDA"), prior.get("EBITDA")));
            trends.put("DEBT_GROWTH", growth(latest.get("TOTAL_DEBT"), prior.get("TOTAL_DEBT")));
        }
        return trends;
    }

    private double growth(Double now, Double before) {
        if (now == null || before == null || Math.abs(before) < 0.0001) {
            return 0.0;
        }
        return Math.round((now - before) / Math.abs(before) * 1000.0) / 1000.0;
    }

    /** Lightweight peer/policy benchmarking, flagging outliers (PRD §4, US-4.3). */
    private List<String> benchmarkFlags(Map<String, Double> latest) {
        List<String> flags = new ArrayList<>();
        if (latest == null) {
            return flags;
        }
        Map<String, Double> ratios = Ratios.compute(latest);
        if (ratios.getOrDefault("NET_LEVERAGE", 0.0) > 3.5) {
            flags.add("Net leverage %.1fx exceeds 3.5x benchmark".formatted(ratios.get("NET_LEVERAGE")));
        }
        if (ratios.getOrDefault("DSCR", 99.0) < 1.25) {
            flags.add("DSCR %.2f below the 1.25x covenant norm".formatted(ratios.get("DSCR")));
        }
        if (ratios.getOrDefault("INTEREST_COVERAGE", 99.0) < 2.0) {
            flags.add("Interest coverage %.2f below 2.0x".formatted(ratios.get("INTEREST_COVERAGE")));
        }
        if (ratios.getOrDefault("CURRENT_RATIO", 0.0) < 1.0) {
            flags.add("Current ratio %.2f below 1.0 — liquidity pressure".formatted(ratios.get("CURRENT_RATIO")));
        }
        if (ratios.getOrDefault("EBITDA_MARGIN", 0.0) < 0.10) {
            flags.add("EBITDA margin %.1f%% below peer median".formatted(ratios.get("EBITDA_MARGIN") * 100));
        }
        return flags;
    }

    private CellView toView(SpreadCell c) {
        return new CellView(c.getId(), c.getTaxonomyKey(), c.getLabel(), c.isDerived(), c.getValue(),
                c.getExtractedValue(), statedConfidence(c), c.getSourceDocument(), c.getSourcePage(),
                c.getSourceCoordinates(), c.isOverridden(), c.getOverrideValue(), c.getOverrideReason(),
                c.isMaterialOverride(), c.getOverriddenBy());
    }

    // ------------------------------------------------------- facilities (multi)

    /**
     * Guards a pre-sanction structure edit: throws 409 CONFLICT unless the owning application is
     * still in the structuring phase (see {@link #STRUCTURE_EDITABLE_STATUSES}). Post-sanction the
     * facility/collateral/sublimit of record is frozen and changes must go through the amendment path.
     */
    private LoanApplication assertStructureEditable(LoanApplication app) {
        String reason = structureStatusLockReason(app);
        if (reason != null) {
            throw ApiException.conflict(reason);
        }
        return app;
    }

    /**
     * Why this deal's STATUS freezes its structure, or {@code null} when it does not — the status half of the
     * structure lock, as {@link #assertStructureEditable} refuses it and {@link #locks} reports it.
     */
    private static String structureStatusLockReason(LoanApplication app) {
        if (STRUCTURE_EDITABLE_STATUSES.contains(app.getStatus())) {
            return null;
        }
        if (lifecycleBasis(app)) {
            // A status DERIVED from the decision of record (LIFECYCLE-PLAN §3.5): worded from that decision.
            return ("STRUCTURE_LOCKED: deal %s has credit decision #%s (%s) — the facility / collateral / "
                    + "sublimit structure is locked once a deal is routed for approval: the DoA tier was chosen "
                    + "on this structure, so it cannot be added to, edited or removed underneath that decision. "
                    + "Before sanction a change goes back through a send-back (REFER) and a re-route; after "
                    + "sanction, through the approved amendment path.")
                    .formatted(app.getReference(), app.getStatusDecisionId(), lifecycleLabel(app.getStatus()));
        }
        return ("Deal %s is %s — the facility / collateral / sublimit structure is frozen after "
                + "the structuring phase; a post-sanction change must go through the approved "
                + "amendment path (applyAmendment), not a direct edit")
                .formatted(app.getReference(), app.getStatus());
    }

    private LoanApplication assertStructureEditable(Long applicationId) {
        LoanApplication app = applications.findById(applicationId)
                .orElseThrow(() -> ApiException.notFound("No application: " + applicationId));
        return assertStructureEditable(app);
    }

    // ---------------------------------------------------- structure lock (decision half)

    /**
     * The pre-transaction half of the STRUCTURE lock, for every write that adds to, edits or removes
     * a deal's facilities, collaterals or sublimits: the cheap status check first (so a status-frozen
     * deal is a 409 even while decision-service is down), then the decision-service read — 409
     * {@code STRUCTURE_LOCKED} when a credit decision is routed or decided (see {@link #lockingDecision}),
     * 502 when that cannot be verified.
     *
     * <p>The status half alone never engaged on a real deal: nothing in the product moves a deal's
     * status past PRICING (decision route/decide do not write origination), so a deal routed to one
     * signatory on 40M took a 900M facility while PENDING and another 500M after the APPROVE, and the
     * limit tree was built on 1.44bn against a routed exposure of 40M. The tier the matrix chose has to
     * bind the structure that gets sanctioned and booked, so the structure is frozen on the same
     * decision record the financials lock reads.
     *
     * <p>The status is checked AGAIN inside each write transaction, so a PATCH racing in between cannot
     * slip past. Must be called OUTSIDE the write transaction (see {@link #tx}).
     */
    void assertStructureLockOpen(String reference) {
        LoanApplication app = applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));
        if (lifecycleBasis(app)) {
            // LIFECYCLE basis (LIFECYCLE-PLAN §3.5): the decision half FIRST (today's text); on a 502 the
            // status half answers 409, worded from the decision of record.
            LockingDecision d;
            try {
                d = lockingDecision(reference, "structure");
            } catch (ApiException e) {
                String byStatus = structureStatusLockReason(app);
                if (e.getStatus() == org.springframework.http.HttpStatus.BAD_GATEWAY && byStatus != null) {
                    throw ApiException.conflict(byStatus);
                }
                throw e;
            }
            if (d != null) {
                throw ApiException.conflict(structureLockMessage(reference, d));
            }
            assertStructureEditable(app);
            return;
        }
        assertStructureEditable(app);
        LockingDecision d = lockingDecision(reference, "structure");
        if (d != null) {
            throw ApiException.conflict(structureLockMessage(reference, d));
        }
    }

    /** {@link #assertStructureLockOpen} for a write addressed by its application id. */
    private void assertStructureLockOpen(Long applicationId) {
        LoanApplication app = applications.findById(applicationId)
                .orElseThrow(() -> ApiException.notFound("No application: " + applicationId));
        assertStructureLockOpen(app.getReference());
    }

    /**
     * The structure lock as a PROBE, for a fail-soft caller that must skip rather than fail (the
     * confirm-time document routing): the reason the deal's structure may not be changed now, or
     * {@code null} when it may. An unreadable decision-service is reported as a reason prefixed
     * {@code LOCK_UNVERIFIABLE} (fail-closed), never as "editable". Call it outside any transaction.
     */
    public String structureLockReason(String reference) {
        try {
            assertStructureLockOpen(reference);
            return null;
        } catch (ApiException e) {
            return e.getStatus() == org.springframework.http.HttpStatus.BAD_GATEWAY
                    ? "LOCK_UNVERIFIABLE: " + e.getMessage() : e.getMessage();
        }
    }

    /**
     * Adds a proposed facility. Refused with 409 once the structure is locked (status past PRICING, or
     * a routed / decided credit decision) and with 502 when the decision-side lock cannot be verified.
     */
    public ProposedFacility addFacility(String reference, AddFacilityRequest req, String actor) {
        assertStructureLockOpen(reference);
        return tx.execute(s -> addFacilityUnderLock(reference, req, actor, null));
    }

    /**
     * The facility a CONFIRMED facility document routes to ({@code DocIntelligenceService.routeFacility}).
     * Same lock and same write as {@link #addFacility}; only the attribution differs. The reviewer
     * confirmed the EXTRACTION — the facility is created by the routing, so FACILITY_ADDED is stamped
     * SYSTEM/engine with the reviewer and the extraction named in the detail, never as a HUMAN add the
     * reviewer did not make.
     */
    ProposedFacility addFacilityRoutedFromDocument(String reference, AddFacilityRequest req, Long extractionId,
                                                   String reviewer) {
        assertStructureLockOpen(reference);
        return tx.execute(s -> addFacilityUnderLock(reference, req, reviewer, extractionId));
    }

    private ProposedFacility addFacilityUnderLock(String reference, AddFacilityRequest req, String actor,
                                                  Long routedFromExtraction) {
        LoanApplication app = assertStructureEditable(get(reference));
        List<ProposedFacility> existing = facilities.findByApplicationIdOrderByOrdinalAsc(app.getId());
        ProposedFacility f = new ProposedFacility();
        f.setApplicationId(app.getId());
        f.setReference(References.forFacility());
        f.setOrdinal(existing.size());
        f.setPrimary(existing.isEmpty());
        f.setFacilityType(req.facilityType());
        f.setAmount(req.amount());
        f.setCurrency(req.currency());
        f.setTenorMonths(req.tenorMonths());
        f.setPurpose(req.purpose());
        f.setIndicativeRate(req.indicativeRate());
        ProposedFacility saved = facilities.save(f);
        String summary = "Added %s facility %.0f %s, tenor %dm".formatted(req.facilityType(), req.amount(),
                req.currency(), req.tenorMonths());
        if (routedFromExtraction == null) {
            audit.human(actor, "FACILITY_ADDED", "Application", reference, summary,
                    Map.of("facilityType", req.facilityType(), "amount", req.amount()));
        } else {
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("facilityType", req.facilityType());
            detail.put("amount", req.amount());
            detail.put("facilityReference", saved.getReference());
            detail.put("routedFromExtraction", routedFromExtraction);
            detail.put("extractionConfirmedBy", actor == null ? "" : actor);
            audit.engine("FACILITY_ADDED", "Application", reference,
                    summary + " — routed from confirmed extraction #" + routedFromExtraction
                            + " (the extraction was confirmed by " + actor + "; the facility was created by the routing)",
                    detail);
        }
        return saved;
    }

    @Transactional(readOnly = true)
    public List<ProposedFacility> facilitiesFor(String reference) {
        return facilities.findByApplicationIdOrderByOrdinalAsc(get(reference).getId());
    }

    /** Enriched view including sublimits and interchangeability groups. */
    @Transactional(readOnly = true)
    public List<FacilityView> facilityViewsFor(String reference) {
        return facilities.findByApplicationIdOrderByOrdinalAsc(get(reference).getId())
                .stream().map(this::toFacilityView).toList();
    }

    /**
     * Applies an APPROVED post-sanction amendment to the facility record. Called by
     * decision-service once the DoA-routed approval completes — origination never
     * decides the amendment itself, it just owns the facility of record. Setting
     * absolute target values makes the call retry-safe (a replay is a no-op).
     */
    @Transactional
    public ProposedFacility applyAmendment(String reference, String facilityRef, Double newAmount,
                                           Integer newTenorMonths, String amendmentRef, String actor) {
        ProposedFacility f = facilities.findByApplicationIdOrderByOrdinalAsc(get(reference).getId()).stream()
                .filter(x -> facilityRef.equals(x.getReference())).findFirst()
                .orElseThrow(() -> ApiException.notFound("No facility " + facilityRef + " on " + reference));
        double oldAmount = f.getAmount();
        int oldTenor = f.getTenorMonths();
        if (newAmount != null && newAmount > 0) f.setAmount(newAmount);
        if (newTenorMonths != null && newTenorMonths > 0) f.setTenorMonths(newTenorMonths);
        ProposedFacility saved = facilities.save(f);
        audit.human(actor, "FACILITY_AMENDED", "ProposedFacility", String.valueOf(f.getId()),
                "Amended %s: amount %.2f -> %.2f, tenor %d -> %d (amendment %s)".formatted(
                        facilityRef, oldAmount, saved.getAmount(), oldTenor, saved.getTenorMonths(),
                        amendmentRef == null ? "-" : amendmentRef),
                Map.of("facilityRef", facilityRef, "oldAmount", oldAmount, "newAmount", saved.getAmount(),
                        "oldTenor", oldTenor, "newTenor", saved.getTenorMonths(),
                        "amendmentRef", amendmentRef == null ? "" : amendmentRef));
        return saved;
    }

    /**
     * Sets the facility's rate type. FIXED carries no benchmark; FLOATING needs
     * benchmark code + spread + reset frequency. The actual rate at each reset is
     * resolved at schedule-time against the BENCHMARK master, so a benchmark move
     * (EBLR/SOFR update) flows through to the next period automatically.
     * <p>The rate terms are terms of the facility the approver saw, so this honours the structure lock
     * ({@link #assertStructureLockOpen}): 409 once the deal is routed or decided, 502 when unverifiable.
     */
    public ProposedFacility setRateType(String reference, String facilityRef, String rateType,
                                        String benchmarkCode, Double spreadBps,
                                        Integer resetFrequencyMonths, String actor) {
        assertStructureLockOpen(reference);
        return tx.execute(s -> setRateTypeUnderLock(reference, facilityRef, rateType, benchmarkCode, spreadBps,
                resetFrequencyMonths, actor));
    }

    private ProposedFacility setRateTypeUnderLock(String reference, String facilityRef, String rateType,
                                                  String benchmarkCode, Double spreadBps,
                                                  Integer resetFrequencyMonths, String actor) {
        assertStructureEditable(get(reference));
        ProposedFacility f = facilities.findByApplicationIdOrderByOrdinalAsc(get(reference).getId()).stream()
                .filter(x -> facilityRef.equals(x.getReference())).findFirst()
                .orElseThrow(() -> ApiException.notFound("No facility " + facilityRef + " on " + reference));
        String rt = rateType == null ? "FIXED" : rateType.toUpperCase();
        if (!"FIXED".equals(rt) && !"FLOATING".equals(rt)) {
            throw ApiException.badRequest("rateType must be FIXED or FLOATING");
        }
        if ("FLOATING".equals(rt)) {
            if (benchmarkCode == null || benchmarkCode.isBlank()) {
                throw ApiException.badRequest("FLOATING requires benchmarkCode");
            }
            if (spreadBps == null) {
                throw ApiException.badRequest("FLOATING requires spreadBps");
            }
        }
        f.setRateType(rt);
        f.setBenchmarkCode("FLOATING".equals(rt) ? benchmarkCode.toUpperCase() : null);
        f.setSpreadBps("FLOATING".equals(rt) ? spreadBps : null);
        f.setResetFrequencyMonths("FLOATING".equals(rt)
                ? (resetFrequencyMonths == null ? 3 : resetFrequencyMonths) : null);
        ProposedFacility saved = facilities.save(f);
        audit.human(actor, "FACILITY_RATE_TYPE_SET", "ProposedFacility", String.valueOf(f.getId()),
                "Rate type %s on %s%s".formatted(rt, facilityRef,
                        "FLOATING".equals(rt)
                                ? " — " + benchmarkCode + " + " + spreadBps + "bps, reset " + saved.getResetFrequencyMonths() + "m"
                                : ""),
                Map.of("facilityRef", facilityRef, "rateType", rt,
                        "benchmarkCode", saved.getBenchmarkCode() == null ? "" : saved.getBenchmarkCode(),
                        "spreadBps", saved.getSpreadBps() == null ? 0.0 : saved.getSpreadBps()));
        return saved;
    }

    /** Removes a non-primary facility. Honours the structure lock ({@link #assertStructureLockOpen}). */
    public void removeFacility(Long facilityId, String actor) {
        assertStructureLockOpen(facilityApplicationId(facilityId));
        // Theme Q A5: the take-out key, read OUTSIDE the write transaction (the entity is re-read under the lock).
        ProposedFacility probe = facilities.findById(facilityId)
                .orElseThrow(() -> ApiException.notFound("No facility: " + facilityId));
        String appRef = applications.findById(probe.getApplicationId()).map(LoanApplication::getReference).orElse(null);
        String facRef = probe.getReference();
        tx.executeWithoutResult(s -> {
            if (appRef != null && facRef != null) {
                restructureLocks.lock(RestructureLinkService.LOCK, RestructureLinkService.takeOutKey(appRef, facRef));
            }
            removeFacilityUnderLock(facilityId, appRef, actor);
        });
    }

    /** Theme Q A5: restructure links (a facility an ACTIVE link names is never removed). */
    @Autowired
    private com.helix.origination.repo.FacilityRestructureLinkRepository restructureLinks;
    @Autowired
    private com.helix.common.db.KeyedLock restructureLocks;

    /** The owning application of a facility — a short read OUTSIDE any write transaction. */
    private Long facilityApplicationId(Long facilityId) {
        return facilities.findById(facilityId)
                .orElseThrow(() -> ApiException.notFound("No facility: " + facilityId)).getApplicationId();
    }

    private void removeFacilityUnderLock(Long facilityId, String appRef, String actor) {
        ProposedFacility f = facilities.findById(facilityId)
                .orElseThrow(() -> ApiException.notFound("No facility: " + facilityId));
        assertStructureEditable(f.getApplicationId());
        if (f.isPrimary()) {
            throw ApiException.badRequest("Cannot remove the primary facility");
        }
        List<Long> linked = appRef == null || f.getReference() == null ? List.of()
                : restructureLinks.activeNaming(appRef, f.getReference());
        if (!linked.isEmpty()) {
            throw ApiException.conflict("RESTRUCTURE_LINKED_FACILITY: facility " + f.getReference() + " on " + appRef
                    + " is named by ACTIVE restructure link #" + linked.get(0) + "; withdraw the link first");
        }
        facilities.delete(f);
        audit.human(actor, "FACILITY_REMOVED", "ProposedFacility", String.valueOf(facilityId),
                "Removed " + f.getFacilityType(), Map.of("facilityType", f.getFacilityType()));
    }

    /**
     * Edit a proposed facility in place (pre-sanction only). Partial update — only non-null fields
     * are applied. The auto-created PRIMARY facility is not editable here (it mirrors the
     * application's headline request); post-sanction changes route through {@link #applyAmendment}.
     * A downward amount change may not fall below what the sublimits already allocate (counting each
     * interchangeable group once at its shared cap), so the structuring cap invariant is preserved.
     * Honours the structure lock ({@link #assertStructureLockOpen}): an amount raised under a routed
     * decision would otherwise sanction more than the tier the matrix chose.
     */
    public ProposedFacility updateFacility(Long facilityId, UpdateFacilityRequest req, String actor) {
        assertStructureLockOpen(facilityApplicationId(facilityId));
        return tx.execute(s -> updateFacilityUnderLock(facilityId, req, actor));
    }

    private ProposedFacility updateFacilityUnderLock(Long facilityId, UpdateFacilityRequest req, String actor) {
        ProposedFacility f = facilities.findById(facilityId)
                .orElseThrow(() -> ApiException.notFound("No facility: " + facilityId));
        assertStructureEditable(f.getApplicationId());
        if (f.isPrimary()) {
            throw ApiException.badRequest(
                    "Cannot edit the primary facility — it mirrors the application's headline request");
        }
        String oldType = f.getFacilityType();
        double oldAmount = f.getAmount();
        if (req.facilityType() != null && !req.facilityType().isBlank()) f.setFacilityType(req.facilityType());
        if (req.currency() != null && !req.currency().isBlank()) f.setCurrency(req.currency());
        if (req.tenorMonths() != null) f.setTenorMonths(req.tenorMonths());
        if (req.purpose() != null) f.setPurpose(req.purpose());
        if (req.indicativeRate() != null) f.setIndicativeRate(req.indicativeRate());
        if (req.amount() != null) {
            double allocated = effectiveSublimitAllocation(sublimits.findByFacilityIdOrderByOrdinalAsc(facilityId));
            if (req.amount() + 1e-6 < allocated) {
                throw ApiException.badRequest(
                        ("New facility amount %.0f is below the %.0f already allocated to its sublimits "
                         + "(interchangeable groups counted once at their shared cap) — reduce the sublimits first")
                                .formatted(req.amount(), allocated));
            }
            f.setAmount(req.amount());
        }
        ProposedFacility saved = facilities.save(f);
        audit.human(actor, "FACILITY_UPDATED", "ProposedFacility", String.valueOf(facilityId),
                "Updated %s: type %s -> %s, amount %.0f -> %.0f".formatted(saved.getReference(),
                        oldType, saved.getFacilityType(), oldAmount, saved.getAmount()),
                Map.of("facilityType", saved.getFacilityType(), "amount", saved.getAmount(),
                        "oldAmount", oldAmount));
        return saved;
    }

    // ----------------------------------------------------------- collaterals

    /**
     * Adds a deal-scoped collateral. Collateral cover feeds capital (CRM), LTV and the security the
     * approver sanctioned, so this honours the structure lock ({@link #assertStructureLockOpen}).
     */
    public Collateral addCollateral(String reference, AddCollateralRequest req, String actor) {
        assertStructureLockOpen(reference);
        return tx.execute(s -> addCollateralUnderLock(reference, req, actor));
    }

    /**
     * For a caller in this package that ran {@link #assertStructureLockOpen} itself BEFORE opening its
     * own write transaction (the collateral-intelligence confirm), so the decision read is not made
     * while that transaction holds the pool's one connection. The status half is re-checked here,
     * inside the caller's transaction.
     */
    Collateral addCollateralAfterLockCheck(String reference, AddCollateralRequest req, String actor) {
        return tx.execute(s -> addCollateralUnderLock(reference, req, actor));
    }

    private Collateral addCollateralUnderLock(String reference, AddCollateralRequest req, String actor) {
        LoanApplication app = assertStructureEditable(get(reference));
        Collateral c = new Collateral();
        c.setApplicationId(app.getId());
        c.setFacilityId(req.facilityId());
        // Derived from the deal, as above: the obligor anchor makes deal-scoped collateral visible
        // to the obligor-scoped collateral reads. Not a figure, and not part of the deal structure.
        c.setCounterpartyRef(app.getCounterpartyRef());
        c.setCounterpartyName(app.getCounterpartyName());
        c.setCollateralType(req.collateralType().toUpperCase());
        c.setDescription(req.description());
        c.setMarketValue(req.marketValue());
        if (req.valuationDate() != null && !req.valuationDate().isBlank()) {
            c.setValuationDate(LocalDate.parse(req.valuationDate()));
        }
        c.setValuationSource(req.valuationSource());
        c.setHaircut(req.haircut() > 0 ? req.haircut() : defaultHaircut(req.collateralType()));
        c.setOwner(req.owner());
        c.setLocation(req.location());
        c.setPerfectionStatus(req.perfectionStatus());
        Collateral saved = collaterals.save(c);
        audit.human(actor, "COLLATERAL_ADDED", "Application", reference,
                "Added %s collateral %.0f (haircut %.0f%%, %s)".formatted(c.getCollateralType(),
                        c.getMarketValue(), c.getHaircut() * 100, c.getPerfectionStatus()),
                Map.of("type", c.getCollateralType(), "marketValue", c.getMarketValue()));
        return saved;
    }

    @Transactional(readOnly = true)
    public List<Collateral> collateralsFor(String reference) {
        return collaterals.findByApplicationId(get(reference).getId());
    }

    @Transactional
    public Collateral perfect(Long collateralId, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        c.setPerfectionStatus("PERFECTED");
        c.setPerfectionDate(LocalDate.now());
        audit.human(actor, "COLLATERAL_PERFECTED", "Collateral", String.valueOf(collateralId),
                "Charge perfected on %s".formatted(c.getCollateralType()), Map.of());
        return collaterals.save(c);
    }

    /**
     * Edit a collateral's DESCRIPTIVE fields in place (pre-sanction only). Partial update — only
     * non-null fields are applied. CRITICAL GOVERNANCE: {@code marketValue} is NOT editable here
     * (the request record has no such field), so a valuation can never be silently overwritten from
     * this path — a market-value change must route through the collateral-intel revalue → human
     * apply gate ({@code CollateralIntelligenceService.revalue/review}), which is where the LTV
     * assessment and accountability audit are stamped.
     * <p>A DEAL-scoped collateral honours the structure lock ({@link #assertStructureLockOpen}); an
     * obligor-level holding belongs to no deal and is governed by the collateral-journey paths.
     */
    public Collateral updateCollateral(Long collateralId, UpdateCollateralRequest req, String actor) {
        assertCollateralLockOpen(collateralId);
        return tx.execute(s -> updateCollateralUnderLock(collateralId, req, actor));
    }

    /** The structure lock for a collateral write: its deal's lock, or none for an obligor-level holding. */
    private void assertCollateralLockOpen(Long collateralId) {
        Long applicationId = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId)).getApplicationId();
        if (applicationId != null) {
            assertStructureLockOpen(applicationId);
        }
    }

    private Collateral updateCollateralUnderLock(Long collateralId, UpdateCollateralRequest req, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        assertCollateralStructureEditable(c);
        if (c.getApplicationId() == null) {
            // An obligor-level holding has no deal to gate this edit, so the two fields that are
            // not merely descriptive for such a holding are refused here rather than silently
            // applied. HAIRCUT sets the allocation cap (effectiveValue = market x (1 - haircut));
            // raising it from this ungated path would retroactively push live allocations past the
            // cover with no re-check. FACILITY is meaningless on a holding that belongs to no deal
            // — a facility earmark lives on the allocation, which knows which deal it is for.
            if (req.haircut() != null && Math.abs(req.haircut() - c.getHaircut()) > 1e-9) {
                throw ApiException.badRequest("Collateral #" + collateralId + " is an obligor-level "
                        + "holding: its haircut sets the allocation cap, so change it via "
                        + "PATCH /api/collateral-journey/holdings/" + collateralId
                        + "/haircut, which re-checks the live allocations first");
            }
            if (req.facilityId() != null && req.facilityId() > 0) {
                throw ApiException.badRequest("Collateral #" + collateralId + " is an obligor-level "
                        + "holding and belongs to no deal, so it cannot be earmarked to a facility. "
                        + "Allocate it to a facility via POST /api/collateral-journey/holdings/"
                        + collateralId + "/allocations with a facilityId instead");
            }
        }
        if (req.collateralType() != null && !req.collateralType().isBlank()) {
            c.setCollateralType(req.collateralType().toUpperCase());
        }
        if (req.description() != null && !req.description().isBlank()) c.setDescription(req.description());
        if (req.valuationDate() != null && !req.valuationDate().isBlank()) {
            c.setValuationDate(LocalDate.parse(req.valuationDate()));
        }
        if (req.valuationSource() != null) c.setValuationSource(req.valuationSource());
        if (req.haircut() != null) {
            if (req.haircut() < 0 || req.haircut() > 1) {
                throw ApiException.badRequest("haircut must be a fraction between 0 and 1");
            }
            c.setHaircut(req.haircut());
        }
        if (req.owner() != null) c.setOwner(req.owner());
        if (req.location() != null) c.setLocation(req.location());
        if (req.perfectionStatus() != null && !req.perfectionStatus().isBlank()) {
            c.setPerfectionStatus(req.perfectionStatus());
        }
        if (req.facilityId() != null) c.setFacilityId(req.facilityId() <= 0 ? null : req.facilityId());
        Collateral saved = collaterals.save(c);
        audit.human(actor, "COLLATERAL_UPDATED", "Collateral", String.valueOf(collateralId),
                "Updated %s collateral (haircut %.0f%%, %s) — market value unchanged (route revaluation via collateral-intel)"
                        .formatted(saved.getCollateralType(), saved.getHaircut() * 100, saved.getPerfectionStatus()),
                Map.of("type", saved.getCollateralType(), "haircut", saved.getHaircut(),
                        "marketValue", saved.getMarketValue()));
        return saved;
    }

    /**
     * The structure-frozen gate as it applies to a COLLATERAL. A deal-scoped holding is gated on
     * its deal's status exactly as before. An OBLIGOR-LEVEL holding is not part of any deal's
     * structure of record, so there is no deal to freeze it — and {@code findById(null)} would
     * throw before the gate could even be evaluated. Editing such a holding is governed by the
     * collateral-journey paths (and its market value still only by the revaluation apply-gate).
     */
    private void assertCollateralStructureEditable(Collateral c) {
        if (c.getApplicationId() != null) {
            assertStructureEditable(c.getApplicationId());
        }
    }

    /**
     * Delete a collateral (pre-sanction only) — parity with facility / sublimit delete. A deal-scoped
     * collateral honours the structure lock ({@link #assertStructureLockOpen}).
     */
    public void removeCollateral(Long collateralId, String actor) {
        assertCollateralLockOpen(collateralId);
        tx.executeWithoutResult(s -> removeCollateralUnderLock(collateralId, actor));
    }

    private void removeCollateralUnderLock(Long collateralId, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        if (c.getApplicationId() == null) {
            // An obligor-level holding may be allocated to several deals; deleting it from the
            // deal-structure path would orphan those slices silently. The journey delete checks
            // them first, so route there rather than widening this path's responsibility.
            throw ApiException.badRequest("Collateral #" + collateralId + " is an obligor-level holding "
                    + "— delete it via DELETE /api/collateral-journey/holdings/" + collateralId
                    + ", which refuses while allocations are still live");
        }
        assertCollateralStructureEditable(c);
        collaterals.delete(c);
        audit.human(actor, "COLLATERAL_REMOVED", "Collateral", String.valueOf(collateralId),
                "Removed %s collateral".formatted(c.getCollateralType()),
                Map.of("type", c.getCollateralType(), "marketValue", c.getMarketValue()));
    }

    // --------------------------------------------------- aggregated deal view

    @Transactional(readOnly = true)
    public DealEnvelope envelope(String reference) {
        LoanApplication app = get(reference);
        List<ProposedFacility> fac = facilities.findByApplicationIdOrderByOrdinalAsc(app.getId());
        List<Collateral> cols = collaterals.findByApplicationId(app.getId());

        // The proposed total in the DEAL currency. Facility amounts used to be summed raw across
        // currencies (USD 2M counted as INR 2M). A single-currency deal is byte-identical (plain sum, no
        // FX read); a mixed deal is converted at limit-service FX, and an unknown rate makes the total
        // null with a reason instead of a figure — never an assumed 1.0. Per-currency totals are always
        // published so a reader can see the native amounts the total came from.
        ProposedTotal pt = proposedTotal(fac, app.getCurrency());
        double totalCover = cols.stream().mapToDouble(Collateral::effectiveValue).sum();

        List<FacilityView> facViews = fac.stream().map(this::toFacilityView).toList();

        List<CollateralView> colViews = cols.stream().map(c -> new CollateralView(
                c.getId(), c.getFacilityId(), c.getCollateralType(), c.getDescription(),
                c.getMarketValue(), c.getHaircut(), c.effectiveValue(), c.getPerfectionStatus(),
                c.getValuationDate() == null ? null : c.getValuationDate().toString(), c.getOwner())).toList();

        // Multi-period trend feed (latest first, ordinal-ascending == most-recent-first, matching the
        // authoritative latest-period selection). Native line values quoted verbatim — no recomputation;
        // a CAM's financial-trend section renders these, the figure path is untouched.
        List<PeriodFinancials> periodFin = new ArrayList<>();
        for (FinancialPeriod p : periods.findByApplicationIdOrderByOrdinalAsc(app.getId())) {
            Map<String, Double> values = new LinkedHashMap<>();
            for (SpreadCell c : cells.findByPeriodId(p.getId())) {
                values.put(c.getTaxonomyKey(), c.getValue());
            }
            periodFin.add(new PeriodFinancials(p.getLabel(), p.getCurrency(), values,
                    p.getPeriodMonths(), p.getAnnualisationFactor()));
        }

        // This envelope mirrors the SPREAD GRID contract that /analysis already ships, rather than
        // the rating feed: LINES are quoted AS REPORTED and RATIOS are the ratio set of record.
        //   * latestFinancials is the latest period's reported figures — the same map as
        //     periodFinancials[0], so a CAM's summary block and its multi-year trend table cannot
        //     print two different revenues under one "quoted verbatim" caption. Every consumer of
        //     this field renders narrative under exactly that caption; none of them computes a
        //     figure from it (the figure path is /credit-inputs, which IS annualised).
        //   * ratios stay the authoritative set, computed on the ANNUALISED footing, because they
        //     are the ratios the grade and the covenant norms were set against — quoting a stub
        //     period's un-annualised leverage beside a grade computed on the annualised one would
        //     be the worse inconsistency.
        // latestPeriodMonths / latestAnnualisationFactor are what let a renderer explain the two:
        // "6m stub, flows annualised ×2.0 for the ratios".
        //
        // ONE credit-inputs read, for the ratios and that provenance. It was called TWICE before
        // (once per field), and it re-reads every period, annualises it and re-evaluates the
        // resolved template each time — two halves of one snapshot taken from two separate reads.
        CreditInputs ci = creditInputs(reference);
        Map<String, Double> latest = periodFin.isEmpty()
                ? Map.of() : periodFin.get(0).values();
        Map<String, Double> ratios = ci.ratios();

        return new DealEnvelope(reference, app.getCounterpartyName(), app.getJurisdiction(), app.getSegment(),
                pt.amount(), app.getCurrency(), app.getTenorMonths(),
                facViews, colViews, totalCover, latest, ratios, periodFin,
                ci.latestPeriodMonths(), ci.latestAnnualisationFactor(),
                pt.byCurrency(), pt.basis(), pt.reason(), pt.fxRates());
    }

    /** The envelope's proposed total: the amount in the deal currency (null when it cannot be stated). */
    record ProposedTotal(Double amount, Map<String, Double> byCurrency, String basis, String reason,
                         Map<String, Double> fxRates) {
    }

    static final String TOTAL_SINGLE_CURRENCY = "SINGLE_CURRENCY";
    static final String TOTAL_FX_CONVERTED = "FX_CONVERTED";
    static final String TOTAL_FX_UNAVAILABLE = "FX_UNAVAILABLE";

    /**
     * Sums the main-line facilities (sublimits are a separate entity and never in this list) in the
     * deal currency. A facility with no currency is taken in the deal's own currency, as it is created.
     * <ul>
     *   <li>every facility in the deal currency → {@code SINGLE_CURRENCY}, the plain sum (no FX read);</li>
     *   <li>otherwise each foreign facility amount × the limit-service cross-rate into the deal currency
     *       (one read of the rate table), rounded to 2 dp per facility as DoaExposure rounds the routed
     *       exposure → {@code FX_CONVERTED}, with the rates used;</li>
     *   <li>any rate unknown (or the table unreachable, or the deal has no currency) → {@code FX_UNAVAILABLE}:
     *       the amount is {@code null} and {@code reason} names what is missing.</li>
     * </ul>
     */
    ProposedTotal proposedTotal(List<ProposedFacility> fac, String dealCurrency) {
        String deal = dealCurrency == null || dealCurrency.isBlank() ? null : dealCurrency.trim().toUpperCase(Locale.ROOT);
        Map<String, Double> byCcy = new LinkedHashMap<>();
        for (ProposedFacility f : fac) {
            String c = f.getCurrency() == null || f.getCurrency().isBlank()
                    ? deal : f.getCurrency().trim().toUpperCase(Locale.ROOT);
            byCcy.merge(c == null ? "UNSTATED" : c, f.getAmount(), Double::sum);
        }
        // One currency throughout (or none at all, on both sides) is a plain sum — byte-identical to before.
        boolean single = byCcy.size() <= 1 && (deal == null || byCcy.isEmpty() || byCcy.containsKey(deal));
        if (single) {
            double sum = fac.stream().mapToDouble(ProposedFacility::getAmount).sum();
            return new ProposedTotal(sum, byCcy, TOTAL_SINGLE_CURRENCY, null, Map.of());
        }
        if (deal == null) {
            return new ProposedTotal(null, byCcy, TOTAL_FX_UNAVAILABLE,
                    "the application carries no currency, so its facilities in " + HumanText.list(byCcy.keySet())
                            + " cannot be totalled into one", Map.of());
        }
        com.helix.origination.client.FxRatesClient.FxView view = fx.fxView();
        Map<String, Double> rates = new LinkedHashMap<>();
        List<String> missing = new ArrayList<>();
        for (String c : byCcy.keySet()) {
            if (c.equals(deal)) continue;
            Double rate = crossRate(view, c, deal);
            if (rate == null) missing.add(c);
            else rates.put(c, rate);
        }
        // Converted per FACILITY and rounded to 2 dp per line, exactly as decision-service's DoaExposure
        // converts the same facilities for routing — so the envelope total and the routed exposure of a
        // mixed deal are one figure, not two roundings of it.
        double total = 0.0;
        for (ProposedFacility f : fac) {
            String c = f.getCurrency() == null || f.getCurrency().isBlank()
                    ? deal : f.getCurrency().trim().toUpperCase(Locale.ROOT);
            if (c.equals(deal)) {
                total += f.getAmount();
            } else if (rates.containsKey(c)) {
                total += Math.round(f.getAmount() * rates.get(c) * 100.0) / 100.0;
            }
        }
        if (!missing.isEmpty()) {
            return new ProposedTotal(null, byCcy, TOTAL_FX_UNAVAILABLE,
                    (view == null ? "the limit-service FX table is unreachable" : "limit-service FX states no rate")
                            + " for " + String.join(", ", missing) + " → " + deal
                            + ", so the proposed total is not stated rather than summed across currencies",
                    rates);
        }
        return new ProposedTotal(Math.round(total * 100.0) / 100.0, byCcy, TOTAL_FX_CONVERTED, null, rates);
    }

    /** from → to through the INR-base table; null when either leg is unknown or the table is absent. */
    private static Double crossRate(com.helix.origination.client.FxRatesClient.FxView view, String from, String to) {
        if (from.equals(to)) return 1.0;
        if (view == null || view.rates() == null) return null;
        String base = view.base() == null ? null : view.base().toUpperCase(Locale.ROOT);
        Double rFrom = from.equals(base) ? Double.valueOf(1.0) : view.rates().get(from);
        Double rTo = to.equals(base) ? Double.valueOf(1.0) : view.rates().get(to);
        if (rFrom == null || rTo == null || rTo == 0.0) return null;
        return rFrom / rTo;
    }

    // ----------------------------------------------------- sublimits (multi)

    /**
     * Adds a sublimit to a facility. Enforces that the sublimits cannot exceed the parent facility
     * amount — protects the structuring cap. The cap is computed with each interchangeable
     * (fungible) group counted ONCE at its shared cap (see {@link #effectiveSublimitAllocation});
     * members of a fungible pool share one cap, so summing them would double-count the same headroom.
     */
    public Sublimit addSublimit(Long facilityId, AddSublimitRequest req, String actor) {
        assertStructureLockOpen(facilityApplicationId(facilityId));
        return tx.execute(s -> addSublimitUnderLock(facilityId, req, actor));
    }

    private Sublimit addSublimitUnderLock(Long facilityId, AddSublimitRequest req, String actor) {
        ProposedFacility f = facilities.findById(facilityId)
                .orElseThrow(() -> ApiException.notFound("No facility: " + facilityId));
        // The ADD is gated like every other structure write. It used to stay permissive at any status so
        // the lifecycle could "bolt on a sublimit post-sanction" — a carve-out the limit tree is built
        // from, added under a decision that never saw it. A post-sanction change is an amendment.
        assertStructureEditable(f.getApplicationId());
        if (req.currency() != null && !req.currency().equalsIgnoreCase(f.getCurrency())) {
            // We could support multi-currency sublimits in future; flag rather than allow silent drift.
            throw ApiException.badRequest("Sublimit currency must match the parent facility (" + f.getCurrency() + ")");
        }
        List<Sublimit> existing = sublimits.findByFacilityIdOrderByOrdinalAsc(facilityId);
        Sublimit s = new Sublimit();
        s.setFacilityId(facilityId);
        s.setOrdinal(existing.size());
        s.setCode(req.code().toUpperCase());
        s.setProductType(req.productType().toUpperCase());
        s.setAmount(req.amount());
        s.setCurrency(req.currency());
        s.setTenorMonths(req.tenorMonths());
        s.setPurpose(req.purpose());
        s.setInterchangeableGroup(normaliseGroup(req.interchangeableGroup()));
        // Cap check on (existing + candidate) with fungible groups counted once at their shared cap.
        List<Sublimit> combined = new ArrayList<>(existing);
        combined.add(s);
        double allocated = effectiveSublimitAllocation(combined);
        if (allocated > f.getAmount() + 1e-6) {
            throw ApiException.badRequest(
                    ("Sublimit would breach facility cap: effective allocation %.0f > facility cap %.0f "
                     + "(interchangeable groups counted once at their shared cap, not summed)")
                            .formatted(allocated, f.getAmount()));
        }
        Sublimit saved = sublimits.save(s);
        audit.human(actor, "SUBLIMIT_ADDED", "ProposedFacility", String.valueOf(facilityId),
                "Added %s sublimit %.0f%s".formatted(s.getCode(), s.getAmount(),
                        s.isFungible() ? " (group " + s.getInterchangeableGroup() + ")" : ""),
                Map.of("code", s.getCode(), "amount", s.getAmount(),
                        "interchangeableGroup", String.valueOf(s.getInterchangeableGroup())));
        return saved;
    }

    /** Normalise an interchangeable-group key: blank → null (hard cap), else trimmed upper-case. */
    private static String normaliseGroup(String g) {
        return g == null || g.isBlank() ? null : g.trim().toUpperCase(Locale.ROOT);
    }

    /**
     * Effective allocation of a facility's cap by its sublimits, counting each interchangeable
     * (fungible) group ONCE at its shared cap — NOT summing the members. Members of a fungible group
     * share a single pool (utilisation moves freely within it), so summing their {@code amount}s
     * double-counts the same headroom. The model carries no explicit group-cap field, so the shared
     * cap is taken as the MAX member amount (members of one pool are set to the pool size). Hard
     * (non-fungible) sublimits are summed individually. This is the ORIGINATION cap/display view; the
     * limit-service UtilisationService owns the authoritative runtime pooled-headroom enforcement.
     */
    private double effectiveSublimitAllocation(List<Sublimit> subs) {
        double hard = subs.stream().filter(s -> !s.isFungible())
                .mapToDouble(Sublimit::getAmount).sum();
        Map<String, Double> groupCap = new LinkedHashMap<>();
        for (Sublimit s : subs) {
            if (s.isFungible()) {
                groupCap.merge(s.getInterchangeableGroup(), s.getAmount(), Math::max);
            }
        }
        double pooled = groupCap.values().stream().mapToDouble(Double::doubleValue).sum();
        return hard + pooled;
    }

    @Transactional(readOnly = true)
    public List<Sublimit> sublimitsFor(Long facilityId) {
        return sublimits.findByFacilityIdOrderByOrdinalAsc(facilityId);
    }

    /** Removes a sublimit. Honours the structure lock ({@link #assertStructureLockOpen}). */
    public void removeSublimit(Long id, String actor) {
        assertStructureLockOpen(sublimitApplicationId(id));
        tx.executeWithoutResult(s -> removeSublimitUnderLock(id, actor));
    }

    /** The owning application of a sublimit (via its facility) — a short read OUTSIDE any write tx. */
    private Long sublimitApplicationId(Long sublimitId) {
        Sublimit s = sublimits.findById(sublimitId)
                .orElseThrow(() -> ApiException.notFound("No sublimit: " + sublimitId));
        return facilities.findById(s.getFacilityId())
                .orElseThrow(() -> ApiException.notFound("No facility for sublimit " + sublimitId))
                .getApplicationId();
    }

    private void removeSublimitUnderLock(Long id, String actor) {
        Sublimit s = sublimits.findById(id)
                .orElseThrow(() -> ApiException.notFound("No sublimit: " + id));
        ProposedFacility f = facilities.findById(s.getFacilityId())
                .orElseThrow(() -> ApiException.notFound("No facility for sublimit " + id));
        assertStructureEditable(f.getApplicationId());
        sublimits.delete(s);
        audit.human(actor, "SUBLIMIT_REMOVED", "Sublimit", String.valueOf(id),
                "Removed " + s.getCode(), Map.of());
    }

    /**
     * Edit a sublimit in place (pre-sanction only). Partial update — only non-null fields are applied.
     * After the edit the parent facility cap is re-checked with each interchangeable group counted
     * ONCE at its shared cap (fungible members are not summed). Pass a blank {@code interchangeableGroup}
     * to convert a fungible sublimit back to a hard-cap sublimit. Honours the structure lock
     * ({@link #assertStructureLockOpen}).
     */
    public Sublimit updateSublimit(Long id, UpdateSublimitRequest req, String actor) {
        assertStructureLockOpen(sublimitApplicationId(id));
        return tx.execute(s -> updateSublimitUnderLock(id, req, actor));
    }

    private Sublimit updateSublimitUnderLock(Long id, UpdateSublimitRequest req, String actor) {
        Sublimit s = sublimits.findById(id)
                .orElseThrow(() -> ApiException.notFound("No sublimit: " + id));
        ProposedFacility f = facilities.findById(s.getFacilityId())
                .orElseThrow(() -> ApiException.notFound("No facility for sublimit " + id));
        assertStructureEditable(f.getApplicationId());
        if (req.code() != null && !req.code().isBlank()) s.setCode(req.code().toUpperCase());
        if (req.productType() != null && !req.productType().isBlank()) s.setProductType(req.productType().toUpperCase());
        if (req.amount() != null) s.setAmount(req.amount());
        if (req.currency() != null && !req.currency().isBlank()) s.setCurrency(req.currency());
        if (req.tenorMonths() != null) s.setTenorMonths(req.tenorMonths());
        if (req.purpose() != null) s.setPurpose(req.purpose());
        // interchangeableGroup is a tri-state edit: null = leave as-is, blank = clear to hard cap,
        // else set the pool key. Only touch it when the caller actually supplied the field.
        if (req.interchangeableGroup() != null) s.setInterchangeableGroup(normaliseGroup(req.interchangeableGroup()));
        if (s.getCurrency() != null && !s.getCurrency().equalsIgnoreCase(f.getCurrency())) {
            throw ApiException.badRequest("Sublimit currency must match the parent facility (" + f.getCurrency() + ")");
        }
        // Cap check on (siblings + this edited sublimit) with fungible groups counted once.
        List<Sublimit> combined = sublimits.findByFacilityIdOrderByOrdinalAsc(f.getId()).stream()
                .filter(x -> !x.getId().equals(s.getId()))
                .collect(Collectors.toCollection(ArrayList::new));
        combined.add(s);
        double allocated = effectiveSublimitAllocation(combined);
        if (allocated > f.getAmount() + 1e-6) {
            throw ApiException.badRequest(
                    ("Sublimit edit would breach facility cap: effective allocation %.0f > facility cap %.0f "
                     + "(interchangeable groups counted once at their shared cap, not summed)")
                            .formatted(allocated, f.getAmount()));
        }
        Sublimit saved = sublimits.save(s);
        audit.human(actor, "SUBLIMIT_UPDATED", "Sublimit", String.valueOf(id),
                "Updated %s sublimit %.0f%s".formatted(saved.getCode(), saved.getAmount(),
                        saved.isFungible() ? " (group " + saved.getInterchangeableGroup() + ")" : " (hard cap)"),
                Map.of("code", saved.getCode(), "amount", saved.getAmount(),
                        "interchangeableGroup", String.valueOf(saved.getInterchangeableGroup())));
        return saved;
    }

    /** Maps a facility entity to its view, embedding sublimits and interchangeability groups. */
    private FacilityView toFacilityView(ProposedFacility f) {
        List<Sublimit> ss = sublimits.findByFacilityIdOrderByOrdinalAsc(f.getId());
        List<SublimitView> subViews = ss.stream().map(s -> new SublimitView(
                s.getId(), s.getFacilityId(), s.getOrdinal(), s.getCode(), s.getProductType(),
                s.getAmount(), s.getCurrency(), s.getTenorMonths(), s.getPurpose(),
                s.getInterchangeableGroup(), s.isFungible())).toList();

        // Group fungible sublimits by group key. Members of an interchangeable group SHARE one cap
        // (utilisation moves freely within the pool), so the group's combined cap is its shared cap —
        // the MAX member amount — NOT the sum of member amounts. Summing would double-count the same
        // shared headroom (the bug this fixes). The model carries no explicit group-cap field; members
        // of a pool are set to the pool size, so max() is the shared cap.
        Map<String, List<Sublimit>> byGroup = ss.stream()
                .filter(Sublimit::isFungible)
                .collect(Collectors.groupingBy(Sublimit::getInterchangeableGroup, java.util.LinkedHashMap::new,
                        Collectors.toList()));
        List<InterchangeabilityGroupView> groupViews = byGroup.entrySet().stream()
                .map(e -> new InterchangeabilityGroupView(
                        e.getKey(),
                        e.getValue().stream().mapToDouble(Sublimit::getAmount).max().orElse(0.0),
                        f.getCurrency(),
                        e.getValue().stream().map(Sublimit::getCode).toList(),
                        e.getValue().size()))
                .toList();

        // Effective allocation counts each interchangeable group once at its shared cap (not summed),
        // consistent with the addSublimit / updateFacility cap checks, so headroom is truthful.
        double sublimitTotal = effectiveSublimitAllocation(ss);
        double headroom = Math.max(0.0, f.getAmount() - sublimitTotal);
        return new FacilityView(f.getId(), f.getReference(), f.getOrdinal(), f.isPrimary(),
                f.getFacilityType(), f.getAmount(), f.getCurrency(), f.getTenorMonths(),
                f.getPurpose(), f.getIndicativeRate(),
                f.getRateType(), f.getBenchmarkCode(), f.getSpreadBps(), f.getResetFrequencyMonths(),
                subViews, groupViews, sublimitTotal, headroom);
    }

    // ---------------------------------------------------- advisory LLM hooks

    /**
     * Advisory document-classification. Label capability: the reply is validated STRICTLY against
     * the {@link DocumentType} set (see {@link #parseDocumentType}); anything else falls back to the
     * keyword classifier. The prompt lists the allowed labels and is prose (never a JSON object).
     */
    private LlmResult llmClassify(String fileName, String declaredType, DocumentType deterministic,
                                  String subjectRef) {
        String system = "You are an ADVISORY document classifier for wholesale-credit intake. Classify the "
                + "described document into EXACTLY ONE of these allowed types: " + allowedDocTypeLabels() + ". "
                + "This is an advisory suggestion for a human reviewer and never sets a figure, score or "
                + "decision. Reply with ONLY the single type label from the allowed list, nothing else. "
                + "capability=doc-classify";
        // C1: the file name and the declared type are the uploader's words — one plain line each, fence-neutral.
        String user = "File name: " + com.helix.common.llm.PromptFence.plain(nz(fileName), 200)
                + (declaredType == null || declaredType.isBlank() ? ""
                        : "\nDeclared type hint: " + com.helix.common.llm.PromptFence.plain(declaredType, 80))
                + "\nDeterministic keyword guess: " + deterministic.name();
        return safeComplete(LlmRequest.of("doc-classify", system, user, subjectRef));
    }

    private static String allowedDocTypeLabels() {
        return java.util.Arrays.stream(DocumentType.values()).map(Enum::name).collect(Collectors.joining(", "));
    }

    /** Strictly validate a model reply against the {@link DocumentType} set (trim/uppercase-normalise). */
    private static DocumentType parseDocumentType(String reply) {
        if (reply == null) {
            return null;
        }
        String t = reply.strip()
                .replaceAll("^[`'\"\\s]+", "")
                .replaceAll("[`'\".\\s]+$", "")
                .toUpperCase(Locale.ROOT);
        for (DocumentType dt : DocumentType.values()) {
            if (dt.name().equals(t)) {
                return dt;
            }
        }
        // Tolerate a label wrapped in a short phrase ("Type: FACILITY_DOC") — accept only when
        // exactly one allowed label appears as a whole token; ambiguous / none → deterministic fallback.
        Set<DocumentType> found = new java.util.LinkedHashSet<>();
        for (String tok : t.split("[^A-Z_]+")) {
            for (DocumentType dt : DocumentType.values()) {
                if (dt.name().equals(tok)) {
                    found.add(dt);
                }
            }
        }
        return found.size() == 1 ? found.iterator().next() : null;
    }

    /**
     * Advisory pre-confirm suggestion of candidate line items, grounded in the analyst-supplied
     * source lines. Extraction capability: the prompt asks for a JSON object. The reply is only ever
     * parsed to count candidate lines for the audit trail — never written into the spread.
     */
    private LlmResult llmSpreadingSuggest(String reference, SpreadRequest req) {
        SpreadRequest.PeriodInput latest = req.periods().get(0);
        StringBuilder lines = new StringBuilder();
        for (var e : latest.lines().entrySet()) {
            lines.append(e.getKey()).append('=').append(e.getValue().value()).append('\n');
        }
        String system = "You are an ADVISORY financial-spreading assistant. From the described source "
                + "financial lines, suggest the candidate canonical line items and their values as a flat "
                + "JSON object of lineKey -> value. This is a SUGGESTION only: the analyst-entered spread and "
                + "every deterministic ratio remain authoritative and are never replaced by your output. "
                + "Reuse the supplied figures verbatim and never invent values. Return ONLY a JSON object. "
                + "capability=spreading-extract";
        String user = "Application: " + reference + "\nPeriod: " + nz(latest.label())
                + "\nCurrency: " + nz(latest.currency()) + "\nSource lines:\n" + lines;
        return safeComplete(LlmRequest.of("spreading-extract", system, user, reference));
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    /** Lenient JSON-object parse: strips code fences / prose wrapping; returns null on any failure. */
    private Map<String, Object> parseJsonObject(String text) {
        if (text == null) {
            return null;
        }
        String t = text.strip();
        if (t.startsWith("```")) {
            int nl = t.indexOf('\n');
            if (nl > 0) {
                t = t.substring(nl + 1);
            }
            if (t.endsWith("```")) {
                t = t.substring(0, t.length() - 3);
            }
            t = t.strip();
        }
        if (!t.startsWith("{")) {
            return null;
        }
        try {
            return json.readValue(t, new TypeReference<LinkedHashMap<String, Object>>() { });
        } catch (Exception ex) {
            return null;
        }
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }
}
