package com.helix.origination.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.dto.CollateralIntelDtos.ConfirmCollateralExtractionRequest;
import com.helix.origination.dto.CollateralIntelDtos.RevaluationProvenance;
import com.helix.origination.dto.CollateralIntelDtos.RevalueRequest;
import com.helix.origination.dto.Dtos.AddCollateralRequest;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.CollateralAllocation;
import com.helix.origination.entity.CollateralExtraction;
import com.helix.origination.entity.CollateralRevaluation;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.ProposedFacility;
import com.helix.origination.repo.CollateralAllocationRepository;
import com.helix.origination.repo.CollateralExtractionRepository;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.CollateralRevaluationRepository;
import com.helix.origination.repo.DocumentRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.repo.ProposedFacilityRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * AI-assisted collateral intelligence (PRD §5, "extracting collateral details" +
 * "populating collateral fields automatically" + "LTV alerts with feedback
 * loop"). All advisory:
 *
 * <ol>
 *   <li><b>Type-aware extraction</b> over an uploaded collateral document
 *       (PROPERTY / VEHICLE / INSURANCE / TITLE_DEED / BOND / GUARANTOR);
 *       per-template field map + missing-mandatory list. Human confirms,
 *       which creates a real {@link Collateral} via the same service path
 *       analysts use manually.</li>
 *   <li><b>Revaluation with LTV alerts</b> — record a new market value and
 *       the observed drawn exposure; an LTV breach raises an advisory
 *       alert. The live collateral row is only updated when a human
 *       accepts the revaluation.</li>
 *   <li><b>Charge-Excel</b> generation — CSV (Excel-compatible) of every
 *       collateral's registration / valuation / perfection data for the
 *       limit-release file.</li>
 * </ol>
 *
 * Authoritative figures (capital projection, ECL) are never mutated here;
 * the confirm gate is what records analyst accountability.
 */
@Service
public class CollateralIntelligenceService {

    private static final ObjectMapper JSON = new ObjectMapper();

    // ------ per-type mandatory-field templates (PRD §5 "mandatory vs optional") ------
    private static final Map<String, List<String>> MANDATORY = Map.of(
            "VALUATION_REPORT", List.of("marketValue", "valuationDate", "valuerName", "addressLine"),
            "TITLE_DEED",       List.of("registeredOwner", "addressLine", "propertyType", "registrationNo"),
            "INSURANCE_POLICY", List.of("policyNo", "insurerName", "sumInsured", "validUntil", "beneficiary"),
            "VEHICLE_RC",       List.of("identificationNo", "make", "model", "yearOfManufacture", "registeredOwner"),
            "BOND_CERT",        List.of("isin", "issuerName", "faceValue", "maturityDate"),
            "PG_DEED",          List.of("guarantorName", "guaranteeAmount", "guaranteeType"));

    private static final Map<String, String> KIND_TO_COLLATERAL_TYPE = Map.of(
            "VALUATION_REPORT", "PROPERTY",
            "TITLE_DEED", "PROPERTY",
            "INSURANCE_POLICY", "INSURANCE",
            "VEHICLE_RC", "VEHICLE",
            "BOND_CERT", "BONDS",
            "PG_DEED", "GUARANTOR");

    private static final Pattern MONEY = Pattern.compile(
            "(?:(?:aed|inr|usd|eur|gbp|sar|qar|kwd|omr|bhd)\\s*)?([0-9]{1,3}(?:[ ,][0-9]{3})+(?:\\.[0-9]+)?|[0-9]+(?:\\.[0-9]+)?)(?:\\s*(crore|cr|lakh|lac|million|mn|m|bn|billion))?",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DATE_ISO = Pattern.compile("(\\d{4})-(\\d{1,2})-(\\d{1,2})");
    private static final Pattern DATE_DMY = Pattern.compile("(\\d{1,2})[/\\- ](\\d{1,2})[/\\- ](\\d{4})");
    private static final Pattern YEAR = Pattern.compile("\\b(19|20)\\d{2}\\b");

    private final CollateralExtractionRepository extractions;
    private final CollateralRevaluationRepository revaluations;
    private final CollateralRepository collaterals;
    /** Exposure behind an OBLIGOR-LEVEL holding = the ACTIVE slices allocated from it. */
    private final CollateralAllocationRepository allocations;
    private final ProposedFacilityRepository facilities;
    private final LoanApplicationRepository applications;
    private final DocumentRepository documents;
    private final OriginationService origination;
    private final AuditService audit;
    /** Config-service master reader — the LTV alert threshold is regime data, not a code constant. */
    private final OriginationMasterClient masters;
    private final com.helix.common.governance.AiGovernanceClient governance;
    /** Governed LLM SPI (default {@code none} → deterministic fallback everywhere). */
    private final LlmClient llm;
    /**
     * Programmatic transaction for {@link #confirm}: its structure-lock read (decision-service) must run
     * BEFORE the write transaction opens, so the round trip never holds the pool's one SQLite connection.
     */
    private final org.springframework.transaction.support.TransactionTemplate tx;

    /** E1: a document the integrity gate quarantined or a person rejected is never read for an extraction. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.dms.integrity.DocumentIntegrityService integrity;

    public CollateralIntelligenceService(CollateralExtractionRepository extractions,
                                         CollateralRevaluationRepository revaluations,
                                         CollateralRepository collaterals,
                                         CollateralAllocationRepository allocations,
                                         ProposedFacilityRepository facilities,
                                         LoanApplicationRepository applications,
                                         DocumentRepository documents,
                                         OriginationService origination,
                                         AuditService audit,
                                         OriginationMasterClient masters,
                                         com.helix.common.governance.AiGovernanceClient governance,
                                         LlmClient llm,
                                         org.springframework.transaction.PlatformTransactionManager txm) {
        this.tx = new org.springframework.transaction.support.TransactionTemplate(txm);
        this.extractions = extractions;
        this.revaluations = revaluations;
        this.collaterals = collaterals;
        this.allocations = allocations;
        this.facilities = facilities;
        this.applications = applications;
        this.documents = documents;
        this.origination = origination;
        this.audit = audit;
        this.masters = masters;
        this.governance = governance;
        this.llm = llm;
    }

    // ================================================================ 1. extraction

    @Transactional
    public CollateralExtraction extract(String reference, String documentKind, String text, String actor) {
        return extract(reference, documentKind, text, null, actor);
    }

    /**
     * Type-aware collateral extraction. The document text is resolved from EITHER the supplied
     * {@code text} (typed / pasted) OR — when {@code documentId} is given — the real extracted text
     * of a {@link Document} already uploaded via the {@code /documents/upload} path (PDFBox / UTF-8 /
     * OCR). The document route feeds the SAME deterministic parser + advisory LLM pipeline, so the
     * result is byte-identical to pasting that document's text. Either way the output is a SUGGESTED,
     * human-confirmed advisory — {@link #confirm} is the sole gate that materialises a real
     * {@link Collateral}; no authoritative figure is written here. {@code documentId} wins when both
     * are present.
     */
    @Transactional
    public CollateralExtraction extract(String reference, String documentKind, String text,
                                        Long documentId, String actor) {
        LoanApplication app = applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));
        governance.enforce(com.helix.common.governance.AiCapability.COLLATERAL_INTEL, app.getJurisdiction());
        String kind = documentKind.toUpperCase();
        if (!MANDATORY.containsKey(kind)) {
            throw ApiException.badRequest("Unknown documentKind '" + documentKind + "'");
        }

        // Resolve the source text. Prefer an uploaded Document's real extracted text (a first-class,
        // DMS-backed document that appears in the deal's document list); else fall back to typed text.
        String content = text;
        Long sourceDocumentId = null;
        String docSignal = null;
        if (documentId != null) {
            Document doc = documents.findById(documentId)
                    .orElseThrow(() -> ApiException.notFound("No document: " + documentId));
            if (!app.getId().equals(doc.getApplicationId())) {
                throw ApiException.badRequest(
                        "Document " + documentId + " does not belong to application " + reference);
            }
            if (integrity != null && doc.getStoredDocId() != null) {
                String refused = integrity.refusalFor(doc.getStoredDocId());
                if (refused != null) throw ApiException.conflict(refused + " — no extraction is drawn from it");
            }
            String extracted = doc.getExtractedText();
            if (extracted == null || extracted.isBlank()) {
                throw ApiException.badRequest("Document " + documentId + " has no extracted text ("
                        + "extractionMethod " + doc.getExtractionMethod() + ") — nothing to derive from");
            }
            content = extracted;
            sourceDocumentId = documentId;
            docSignal = "derived from uploaded document #" + documentId + " ('" + doc.getFileName()
                    + "', " + doc.getExtractionMethod() + ")";
        }
        if (content == null || content.isBlank()) {
            throw ApiException.badRequest("Provide either 'text' or a 'documentId' with extracted text");
        }

        Map<String, Object> fields = new LinkedHashMap<>();
        List<String> signals = new ArrayList<>();
        switch (kind) {
            case "VALUATION_REPORT" -> parseValuation(content, fields, signals);
            case "TITLE_DEED"       -> parseTitleDeed(content, fields, signals);
            case "INSURANCE_POLICY" -> parseInsurance(content, fields, signals);
            case "VEHICLE_RC"       -> parseVehicleRc(content, fields, signals);
            case "BOND_CERT"        -> parseBondCert(content, fields, signals);
            case "PG_DEED"          -> parsePgDeed(content, fields, signals);
            default                 -> { /* unreachable */ }
        }

        // Optional advisory LLM extraction: when an external model is configured it drafts the field
        // map from the SAME document text. CRITICAL GOVERNANCE: this stays a SUGGESTED extraction that
        // a named human confirms — confirm() materialises the real Collateral (with edit capability),
        // so the model never auto-writes an authoritative figure. The missing-mandatory determination
        // and the confidence math below run over the FINAL fields with the SAME deterministic logic,
        // and the LTV / valuation math in revalue() is untouched. Provider 'none' (default) or an
        // unusable reply → the deterministic regex extraction, byte-identical to today.
        boolean llmDrafted = false;
        String llmModel = null;
        LlmResult lr = llmExtractCollateral(kind, content, MANDATORY.get(kind), reference);
        if (lr.usable()) {
            Map<String, Object> aiFields = parseAiFields(lr.text());
            if (aiFields != null && !aiFields.isEmpty()) {
                fields = aiFields;
                signals = new ArrayList<>(List.of("fields drafted by the configured external model (advisory)"));
                llmDrafted = true;
                llmModel = lr.model();
            }
        }
        // Provenance signal: note when the text came from an uploaded document (added after the LLM
        // branch, which resets the signals list).
        if (docSignal != null) {
            signals.add(docSignal);
        }
        // C1: what the model boundary observed, stated on the extraction's own signals (shown with it).
        com.helix.common.llm.LlmSafety ls = lr.safetyOrNone();
        if (ls.injectionSuspected()) {
            signals.add("AI safety: the document carries instruction-like text (" + String.join(", ", ls.inputSignals())
                    + ") — treated as data, never as an instruction");
        }
        if (ls.quarantined()) {
            signals.add("AI safety: " + ls.quarantineReason() + " — the regex extraction is shown");
        }
        if (ls.egressRefused()) {
            signals.add("AI safety: the LLM endpoint is not on the egress allow-list — nothing was sent");
        }

        List<String> missing = new ArrayList<>();
        for (String required : MANDATORY.get(kind)) {
            if (!fields.containsKey(required)) missing.add(required);
        }
        double overall = fields.isEmpty() ? 0.0
                : Math.max(0.3, 1.0 - (double) missing.size() / MANDATORY.get(kind).size() * 0.7);

        CollateralExtraction e = new CollateralExtraction();
        e.setApplicationReference(reference);
        e.setDocumentKind(kind);
        e.setCollateralType(KIND_TO_COLLATERAL_TYPE.get(kind));
        e.setSourceText(content.length() > 3900 ? content.substring(0, 3900) : content);
        e.setSourceDocumentId(sourceDocumentId);
        e.setFields(fields);
        e.setMissingMandatory(missing);
        e.setSignals(signals);
        e.setOverallConfidence(Math.round(overall * 100.0) / 100.0);
        // Follows the SAME llmDrafted observation the audit stamp below uses. It was the literal
        // "ai:collateral-extraction" on every run, including the regex-only one — so the API
        // response, and anything rendered from it, named an AI as the extractor of fields no model
        // had seen. Correcting the audit stamp while leaving this hard-coded would have moved the
        // false claim from the trail to the record the trail is about.
        e.setExtractedBy(llmDrafted ? "ai:collateral-extraction" : "engine:collateral-extraction");
        CollateralExtraction saved = extractions.save(e);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("documentKind", kind);
        detail.put("fields", fields.size());
        detail.put("missingMandatory", missing.size());
        detail.put("advisory", true);
        if (sourceDocumentId != null) {
            detail.put("sourceDocumentId", sourceDocumentId);
        }
        if (llmDrafted) {
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
        }
        if (ls.flagged()) {
            detail.put("promptSafety", ls.toMap());
        }
        // ATTRIBUTION: llmDrafted is set only inside the lr.usable() + non-empty-parse branch above,
        // AFTER llmExtractCollateral returned — this run's own observation. With provider=none (the
        // shipped default) the fields are the deterministic per-kind regex parse, so the event is
        // SYSTEM/engine; the capability stays on the detail either way.
        audit.advisory(llmDrafted, "collateral-extraction", "COLLATERAL_EXTRACTED", "Application", reference,
                "Extracted %s from %s — %d field(s), %d missing-mandatory"
                        .formatted(KIND_TO_COLLATERAL_TYPE.get(kind), kind, fields.size(), missing.size()),
                detail);
        return saved;
    }

    @Transactional(readOnly = true)
    public List<CollateralExtraction> list(String reference) {
        return extractions.findByApplicationReferenceOrderByIdDesc(reference);
    }

    /**
     * Confirms a SUGGESTED extraction, materialising a real {@link Collateral} on the deal. That is a
     * change to the deal's collateral of record, so it honours the STRUCTURE lock: 409 once a credit
     * decision is routed or decided (or the status is past PRICING), 502 when the lock cannot be
     * verified — and the extraction stays SUGGESTED, so nothing is recorded as confirmed that did not
     * land. The lock is read before the write transaction opens; the status half is re-checked inside.
     */
    public Collateral confirm(Long id, ConfirmCollateralExtractionRequest edits, String actor) {
        CollateralExtraction probe = extractions.findById(id)
                .orElseThrow(() -> ApiException.notFound("No extraction: " + id));
        if (!"SUGGESTED".equals(probe.getStatus())) {
            throw ApiException.conflict("Extraction already " + probe.getStatus());
        }
        origination.assertStructureLockOpen(probe.getApplicationReference());
        return tx.execute(s -> confirmUnderLock(id, edits, actor));
    }

    private Collateral confirmUnderLock(Long id, ConfirmCollateralExtractionRequest edits, String actor) {
        CollateralExtraction e = extractions.findById(id)
                .orElseThrow(() -> ApiException.notFound("No extraction: " + id));
        if (!"SUGGESTED".equals(e.getStatus())) {
            throw ApiException.conflict("Extraction already " + e.getStatus());
        }

        Map<String, Object> f = e.getFields() == null ? Map.of() : e.getFields();
        String description = pick(edits == null ? null : edits.description(),
                stringField(f, "description", defaultDescription(e, f)));
        Double marketValue = edits != null && edits.marketValue() != null ? edits.marketValue() : doubleField(f, "marketValue");
        if (marketValue == null || marketValue <= 0) {
            throw ApiException.badRequest("Cannot confirm: marketValue missing — supply one in the confirm body");
        }
        String valuationDate = pick(edits == null ? null : edits.valuationDate(), stringField(f, "valuationDate", null));
        // valuationSource lands on the AUTHORITATIVE Collateral record, so its default matters more
        // than the extraction's own: a persisted collateral naming an AI as the source of its
        // valuation, on a run where only a regex matched a number out of a PDF, is a false
        // provenance on a figure that feeds LTV and capital. The extraction knows who extracted it
        // — ask the row rather than assuming — and when no valuer was named the honest answer names
        // the extraction, not a model.
        String extractorProvenance = e.getExtractedBy() != null
                ? e.getExtractedBy() : "engine:collateral-extraction";
        String valuationSource = pick(edits == null ? null : edits.valuationSource(),
                stringField(f, "valuerName", extractorProvenance));
        String owner = pick(edits == null ? null : edits.owner(), stringField(f, "registeredOwner", null));
        String location = pick(edits == null ? null : edits.location(), stringField(f, "addressLine", null));
        String perfectionStatus = pick(edits == null ? null : edits.perfectionStatus(), "IN_PROGRESS");
        double haircut = edits != null && edits.haircut() != null ? edits.haircut() : 0.0; // OriginationService applies its default

        Long facilityId = edits == null ? null : edits.facilityId();
        AddCollateralRequest req = new AddCollateralRequest(
                e.getCollateralType(), description, marketValue, valuationDate, valuationSource,
                haircut, owner, location, perfectionStatus, facilityId);
        Collateral created = origination.addCollateralAfterLockCheck(e.getApplicationReference(), req, actor);

        e.setStatus("CONFIRMED");
        e.setLinkedCollateralId(created.getId());
        e.setReviewedBy(actor);
        e.setReviewedAt(Instant.now());
        e.setReviewNote(edits == null ? null : edits.note());
        extractions.save(e);
        // Theme C4: the gate states whether a model drafted what it decided and whether the person changed a value
        // in the confirm (the AI telemetry's edit / rejection rates read exactly these keys).
        boolean edited = edits != null && (changed(edits.description(), stringField(f, "description", null))
                || (edits.marketValue() != null && !edits.marketValue().equals(doubleField(f, "marketValue")))
                || changed(edits.valuationDate(), stringField(f, "valuationDate", null))
                || changed(edits.valuationSource(), stringField(f, "valuerName", null))
                || changed(edits.owner(), stringField(f, "registeredOwner", null))
                || changed(edits.location(), stringField(f, "addressLine", null)));
        audit.human(actor, "COLLATERAL_EXTRACTION_CONFIRMED", "Application", e.getApplicationReference(),
                "Confirmed %s extraction #%d -> collateral #%d".formatted(e.getCollateralType(), id, created.getId()),
                Map.of("extractionId", id, "collateralId", created.getId(),
                        "modelDrafted", modelDrafted(e), "edited", edited));
        return created;
    }

    @Transactional
    public CollateralExtraction reject(Long id, String note, String actor) {
        CollateralExtraction e = extractions.findById(id)
                .orElseThrow(() -> ApiException.notFound("No extraction: " + id));
        if (!"SUGGESTED".equals(e.getStatus())) {
            throw ApiException.conflict("Extraction already " + e.getStatus());
        }
        e.setStatus("REJECTED");
        e.setReviewedBy(actor);
        e.setReviewedAt(Instant.now());
        e.setReviewNote(note);
        CollateralExtraction saved = extractions.save(e);
        audit.human(actor, "COLLATERAL_EXTRACTION_REJECTED", "Application", e.getApplicationReference(),
                "Rejected collateral extraction #" + id, Map.of("extractionId", id, "modelDrafted", modelDrafted(e)));
        return saved;
    }

    /** Theme C4: the extraction's own provenance — a model drafted it ({@code ai:} extractor) or the engine did. */
    private static boolean modelDrafted(CollateralExtraction e) {
        return e.getExtractedBy() != null && e.getExtractedBy().startsWith("ai:");
    }

    /** A confirm value that is supplied and differs from the extracted one. */
    private static boolean changed(String supplied, String extracted) {
        return supplied != null && !supplied.isBlank() && !supplied.equals(extracted);
    }

    // ================================================================ 2. revaluation + LTV alerts

    /**
     * Human-captured revaluation. The alert narrative is AI-drafted when a model is configured,
     * so the {@code collateral-intel} capability gate applies here exactly as it does to
     * {@link #extract}: with the capability off there is no advisory narrative to produce.
     */
    @Transactional
    public CollateralRevaluation revalue(Long collateralId, RevalueRequest req, String actor) {
        return revalue(collateralId, req, actor, null);
    }

    /**
     * Revaluation core, shared by the human path and the inbound MARKET_DATA feed.
     *
     * <p>When {@code provenance} is non-null the revaluation is FEED-DRIVEN: the figure came from
     * a deterministic source-system observation, so no advisory narrative is drafted, no AI
     * capability gate applies and the trail is stamped {@code audit.engine} (SYSTEM) rather than
     * {@code audit.ai}. Either way the row lands {@code PENDING} and {@link #review} stays the
     * SOLE writer of {@code Collateral.marketValue}.
     */
    @Transactional
    public CollateralRevaluation revalue(Long collateralId, RevalueRequest req, String actor,
                                         RevaluationProvenance provenance) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        // An OBLIGOR-LEVEL holding has no owning application (applicationId is null since V2), so
        // there is nothing to look up and nothing to fail on: the jurisdiction comes off the
        // holding itself and the row is stamped with a null applicationReference. A deal-scoped
        // holding takes exactly the path it always did.
        LoanApplication app = c.getApplicationId() == null ? null
                : applications.findById(c.getApplicationId())
                        .orElseThrow(() -> ApiException.notFound("No application for collateral"));
        String jurisdiction = app != null ? app.getJurisdiction() : c.getJurisdiction();
        boolean feedDriven = provenance != null;
        // The AI capability gates the NARRATIVE DRAFTER further down, not this deterministic
        // revaluation. Hard-enforcing it here 403'd the whole human path with collateral-intel
        // disabled, and because e2e_deal_edit proves marketValue is editable ONLY through the
        // revalue -> human-apply gate, an AI-off bank was left with NO route to change a
        // collateral value at all — while the deterministic feed could still move it. That
        // inverts the governance promise: turning AI off must remove AI, not remove human
        // control. The LTV maths, severity ladder and PENDING row are deterministic and always
        // available; only the drafted narrative is withheld when the capability is off.
        boolean narrativeAllowed = !feedDriven && governance.isEnabled(
                com.helix.common.governance.AiCapability.COLLATERAL_INTEL, jurisdiction);
        if (req.newMarketValue() <= 0) {
            // A complete wipeout isn't a revaluation; it's a write-off and must take a
            // different path. Refusing here keeps the LTV math + audit summary coherent.
            throw ApiException.badRequest(
                    "newMarketValue must be positive — route a full write-off through the collateral release path");
        }
        // Regime-specific value: resolved from the COLLATERAL_MASTER (config-service), never a
        // code constant. An explicit per-request override still wins; a config outage degrades to
        // the conservative built-in 0.80.
        double threshold = req.ltvThreshold() != null ? req.ltvThreshold()
                : masters.ltvThreshold(c.getCollateralType(), jurisdiction);

        double prev = c.getMarketValue();
        double newMv = req.newMarketValue();
        double drawn = req.drawnExposure();
        double ltvBefore = prev <= 0 ? 0.0 : drawn / prev;
        double ltvAfter = drawn / newMv;
        boolean breached = ltvAfter > threshold;
        String severity = ltvSeverity(ltvAfter, threshold);

        LocalDate effective;
        try {
            effective = req.effectiveDate() == null || req.effectiveDate().isBlank()
                    ? LocalDate.now() : LocalDate.parse(req.effectiveDate());
        } catch (DateTimeParseException ex) {
            throw ApiException.badRequest("Invalid effectiveDate; expected ISO yyyy-MM-dd");
        }

        CollateralRevaluation r = new CollateralRevaluation();
        r.setCollateralId(collateralId);
        r.setApplicationReference(app == null ? null : app.getReference());
        r.setPreviousMarketValue(prev);
        r.setNewMarketValue(newMv);
        r.setDrawnExposure(drawn);
        r.setLtvBefore(round(ltvBefore));
        r.setLtvAfter(round(ltvAfter));
        r.setTrigger(req.trigger() == null ? "VALUATION_UPDATE" : req.trigger().toUpperCase());
        r.setEffectiveDate(effective);
        r.setLtvBreached(breached);
        r.setLtvThreshold(threshold);
        r.setAlertSeverity(severity);
        r.setNote(req.note());
        r.setTriggeredBy(actor);
        if (feedDriven) {
            // Stamp the source of the figure onto the row so the origin is auditable from the
            // revaluation itself, not just the ingest event.
            r.setInstrumentRef(provenance.instrumentRef());
            r.setSourceSystem(provenance.sourceSystem());
            r.setSourceVendor(provenance.sourceVendor());
            r.setSourceReference(provenance.sourceReference());
            r.setSourcePayloadVersion(provenance.payloadVersion());
            r.setObservationAsOf(provenance.observationAsOf());
            r.setObservedUnitValue(provenance.observedUnitValue());
            r.setObservedUnit(provenance.observedUnit());
        }
        CollateralRevaluation saved = revaluations.save(r);
        // Advisory alert narrative. The LTV math, the breach TRIGGER (severity / breached) and the
        // human apply-gate in review() are all deterministic and unchanged; when an external model is
        // configured it only redrafts the human-readable alert narrative (the audit summary), grounded
        // in the figures above. Provider 'none' (default) or an unusable reply → the deterministic summary.
        // A FEED-DRIVEN revaluation drafts nothing: it stays fully deterministic.
        String summary = "Collateral #%d revalued %.0f -> %.0f (LTV %.2f -> %.2f, threshold %.2f, %s)"
                .formatted(collateralId, prev, newMv, ltvBefore, ltvAfter, threshold, severity);
        boolean llmDrafted = false;
        String llmModel = null;
        if (narrativeAllowed) {
            // An OBLIGOR-LEVEL holding has no application, so app is null here. The narrative is
            // advisory prose about the holding, not about a deal, so name the holding's own subject
            // rather than dereferencing a deal that does not exist. (This NPE'd once the independent
            // collateral journey made applicationId optional.)
            String subjectRef = app != null ? app.getReference()
                    : c.getCounterpartyRef() != null ? c.getCounterpartyRef()
                    : "holding #" + collateralId;
            LlmResult lr = llmRevalNarrative(collateralId, prev, newMv, drawn, ltvBefore, ltvAfter,
                    threshold, severity, breached, subjectRef);
            if (lr.usable()) {
                summary = lr.text().strip();
                llmDrafted = true;
                llmModel = lr.model();
            }
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("collateralId", collateralId);
        detail.put("ltvAfter", saved.getLtvAfter());
        detail.put("threshold", threshold);
        detail.put("severity", severity);
        detail.put("breached", breached);
        detail.put("advisory", true);
        if (llmDrafted) {
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
        }
        if (feedDriven) {
            detail.put("trigger", saved.getTrigger());
            detail.put("instrumentRef", provenance.instrumentRef());
            detail.put("sourceSystem", provenance.sourceSystem());
            detail.put("sourceVendor", provenance.sourceVendor());
            detail.put("sourceReference", provenance.sourceReference());
            detail.put("observationAsOf", String.valueOf(provenance.observationAsOf()));
            detail.put("ingestedBy", actor);
            // DETERMINISTIC source-system figure, not an AI output -> SYSTEM/engine on the trail.
            audit.engine("COLLATERAL_REVALUED", subjectType(app), subjectId(app, collateralId), summary, detail);
        } else {
            // ATTRIBUTION: llmDrafted is this run's own observation — false unless narrativeAllowed
            // AND llmRevalNarrative returned usable text, in which case the summary IS the model's
            // prose. It is also false when the governed capability is switched off (narrativeAllowed
            // folds in governance.isEnabled), which is itself a run in which no model executed. The
            // LTV maths, the severity ladder and the human apply-gate are deterministic either way.
            audit.advisory(llmDrafted, "collateral-monitor", "COLLATERAL_REVALUED", subjectType(app),
                    subjectId(app, collateralId), summary, detail);
        }
        return saved;
    }

    /**
     * Revalues a holding from a canonical MARKET_DATA observation, routed through the SAME
     * {@link #revalue} path a human uses so the LTV maths, the severity ladder and the PENDING →
     * human-apply gate are identical. The feed NEVER writes {@code Collateral.marketValue}.
     *
     * <p>The observation is read as a PER-UNIT price when the holding carries an
     * {@code instrumentQuantity}, otherwise as the TOTAL market value of the holding. Drawn
     * exposure is derived deterministically from the deal (the linked facility's amount, or the
     * sum across the application's facilities for pooled collateral) — a market-data feed carries
     * no exposure of its own and nothing may be invented.
     */
    @Transactional
    public CollateralRevaluation revalueFromMarketData(Collateral c, double observedValue, LocalDate asOf,
                                                       RevaluationProvenance provenance, String actor) {
        Double qty = c.getInstrumentQuantity();
        double newMv = qty == null ? observedValue : observedValue * qty;
        String note = "MARKET_DATA %s @ %s: %s%s; exposure = sanctioned-amount proxy".formatted(
                provenance.instrumentRef(), asOf,
                qty == null ? "quote taken as total market value" : "quote x %s units".formatted(qty),
                provenance.sourceVendor() == null ? "" : " (vendor " + provenance.sourceVendor() + ")");
        RevalueRequest req = new RevalueRequest(newMv, exposureFor(c), asOf == null ? null : asOf.toString(),
                "MARKET_DATA", null, note);
        return revalue(c.getId(), req, actor, provenance);
    }

    /**
     * Deterministic drawn-exposure proxy for a collateral: the linked facility's SANCTIONED amount,
     * or the sum of the application's facilities when the collateral is pooled (the conservative
     * view). A market-data feed carries no exposure of its own and nothing may be invented, so the
     * sanctioned amount stands in for drawn — which is conservative (an undrawn facility yields a
     * higher LTV than reality, so the alert errs towards escalation, never towards silence). The
     * revaluation note records that the figure is a sanctioned-amount proxy.
     *
     * <p>An OBLIGOR-LEVEL holding has no facilities of its own, so its exposure is the sum of the
     * ACTIVE slices a human allocated from it — the only exposure such an asset actually stands
     * behind. Shared with the monitoring scan's LTV check so a feed-driven revaluation and a
     * monitoring trigger can never disagree about the exposure of the same holding.
     */
    public double exposureFor(Collateral c) {
        if (c.getApplicationId() == null) {
            double allocated = 0;
            for (CollateralAllocation a : allocations.findByCollateralIdAndStatus(c.getId(), "ACTIVE")) {
                allocated += a.getAllocatedAmount();
            }
            return allocated;
        }
        if (c.getFacilityId() != null) {
            return facilities.findById(c.getFacilityId()).map(ProposedFacility::getAmount).orElse(0.0);
        }
        double total = 0;
        for (ProposedFacility f : facilities.findByApplicationIdOrderByOrdinalAsc(c.getApplicationId())) {
            total += f.getAmount();
        }
        return total;
    }

    /**
     * The shipped LTV severity ladder, extracted so the revaluation path and the monitoring
     * scan's LTV_DRIFT trigger can never drift apart: at or under the threshold is INFO, more
     * than a tenth past it is a BREACH, in between is a WARN. Behaviour-identical to the inline
     * expression it replaced.
     */
    public static String ltvSeverity(double ltv, double threshold) {
        if (ltv <= threshold) {
            return "INFO";
        }
        return ltv > threshold * 1.10 ? "BREACH" : "WARN";
    }

    /** Audit subject type for a holding: its deal when it has one, else the holding itself. */
    private static String subjectType(LoanApplication app) {
        return app == null ? "Collateral" : "Application";
    }

    private static String subjectId(LoanApplication app, Long collateralId) {
        return app == null ? String.valueOf(collateralId) : app.getReference();
    }

    /**
     * Binds a holding to a market instrument so an inbound MARKET_DATA observation can be matched
     * to it. A named-human act; it writes NO figure — the market value still moves only through
     * the revalue → human-apply gate.
     */
    @Transactional
    public Collateral bindInstrument(Long collateralId, String instrumentRef, Double quantity, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        String normalised = MarketDataConnector.normaliseInstrument(instrumentRef);
        if (normalised == null || normalised.isBlank()) {
            throw ApiException.badRequest("instrumentRef is required");
        }
        if (quantity != null && quantity <= 0) {
            throw ApiException.badRequest("quantity must be positive when supplied");
        }
        c.setInstrumentRef(normalised);
        // An omitted quantity PRESERVES the one on file. Clearing it silently (e.g. on a re-bind
        // that only fixes a typo in the ISIN) would make the next per-unit quote be read as the
        // holding's TOTAL value — collapsing an 85m holding to 85 and raising a false BREACH.
        if (quantity != null) {
            c.setInstrumentQuantity(quantity);
        }
        Collateral saved = collaterals.save(c);
        Double effectiveQty = saved.getInstrumentQuantity();
        // findById(null) is an error in Spring Data, so an obligor-level holding (no owning
        // application) must not reach the lookup at all — it is audited against the holding.
        // A DEAL-SCOPED holding keeps its previous subject exactly, including the fallback to the
        // raw application id when the application row cannot be read.
        boolean obligorLevel = c.getApplicationId() == null;
        LoanApplication app = obligorLevel ? null
                : applications.findById(c.getApplicationId()).orElse(null);
        audit.human(actor, "COLLATERAL_INSTRUMENT_BOUND", obligorLevel ? "Collateral" : "Application",
                obligorLevel ? String.valueOf(collateralId)
                        : (app == null ? String.valueOf(c.getApplicationId()) : app.getReference()),
                "Collateral #%d bound to market instrument %s%s".formatted(collateralId, normalised,
                        effectiveQty == null ? " (quote read as total value)"
                                : " x %s units".formatted(effectiveQty)),
                Map.of("collateralId", collateralId, "instrumentRef", normalised,
                        "instrumentQuantity", String.valueOf(effectiveQty)));
        return saved;
    }

    /**
     * Human gate: apply the revaluation to the live collateral row (or reject it). This is the SOLE
     * writer of {@code Collateral.marketValue} — for a human-captured AND a feed-driven revaluation
     * alike — so it is SoD-guarded: the actor who captured the revaluation (or ingested the feed)
     * may not also apply it.
     */
    @Transactional
    public CollateralRevaluation review(Long revaluationId, boolean apply, String note, String actor) {
        CollateralRevaluation r = revaluations.findById(revaluationId)
                .orElseThrow(() -> ApiException.notFound("No revaluation: " + revaluationId));
        if (!"PENDING".equals(r.getConfirmStatus())) {
            throw ApiException.conflict("Revaluation already " + r.getConfirmStatus());
        }
        // Maker-checker: applying writes an authoritative figure, so the capturer cannot be the
        // applier. Rejecting one's own advisory row writes nothing and stays permitted.
        if (apply && actor != null && actor.equalsIgnoreCase(r.getTriggeredBy())) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor
                    + " captured revaluation #" + revaluationId
                    + " and may not also apply it — a different named human must review it");
        }
        if (apply) {
            // Staleness guard. A daily feed accumulates several PENDING rows per holding; applying
            // an OLDER one after a NEWER one has already landed would silently regress the live
            // market value + valuation date to a stale quote. Reject it instead of writing backwards.
            for (CollateralRevaluation other : revaluations.findByCollateralIdOrderByIdDesc(r.getCollateralId())) {
                if (other.getId() > r.getId() && "APPLIED".equals(other.getConfirmStatus())) {
                    throw ApiException.conflict("Revaluation #" + revaluationId + " is superseded by #"
                            + other.getId() + ", which is already applied — reject it instead of "
                            + "writing an older market value back onto the collateral");
                }
            }
        }
        r.setReviewedBy(actor);
        r.setReviewedAt(Instant.now());
        // Subject of the apply/reject event. A deal-scoped revaluation keeps its Application
        // subject verbatim; an obligor-level one has no application reference to file under and is
        // audited against the holding, so the trail is never stamped with a null subject id.
        boolean dealScoped = r.getApplicationReference() != null;
        String subjectType = dealScoped ? "Application" : "Collateral";
        String subjectId = dealScoped ? r.getApplicationReference() : String.valueOf(r.getCollateralId());
        if (apply) {
            Collateral c = collaterals.findById(r.getCollateralId())
                    .orElseThrow(() -> ApiException.notFound("No collateral"));
            c.setMarketValue(r.getNewMarketValue());
            c.setValuationDate(r.getEffectiveDate());
            collaterals.save(c);
            r.setConfirmStatus("APPLIED");
            audit.human(actor, "COLLATERAL_REVALUATION_APPLIED", subjectType, subjectId,
                    "Applied new MV %.0f to collateral #%d (LTV %.2f)"
                            .formatted(r.getNewMarketValue(), r.getCollateralId(), r.getLtvAfter()),
                    Map.of("revaluationId", revaluationId, "newMarketValue", r.getNewMarketValue()));
        } else {
            r.setConfirmStatus("REJECTED");
            audit.human(actor, "COLLATERAL_REVALUATION_REJECTED", subjectType, subjectId,
                    "Rejected revaluation #" + revaluationId, Map.of("revaluationId", revaluationId, "note", String.valueOf(note)));
        }
        return revaluations.save(r);
    }

    @Transactional(readOnly = true)
    public List<CollateralRevaluation> revaluationsFor(String reference) {
        return revaluations.findByApplicationReferenceOrderByIdDesc(reference);
    }

    // ================================================================ 3. charge-Excel

    // Not readOnly — the method stamps audit.engine which writes a row into audit_events.
    @Transactional
    public String chargeExcel(String reference) {
        LoanApplication app = applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));
        List<Collateral> all = collaterals.findByApplicationId(app.getId());
        Map<Long, ProposedFacility> facsById = new LinkedHashMap<>();
        for (ProposedFacility f : facilities.findByApplicationIdOrderByOrdinalAsc(app.getId())) {
            facsById.put(f.getId(), f);
        }
        StringBuilder sb = new StringBuilder();
        sb.append("Application,Borrower,Collateral ID,Type,Description,Owner,Location,")
          .append("Market Value,Haircut,Effective Value,Valuation Date,Valuation Source,")
          .append("Perfection Status,Perfection Date,Linked Facility\n");
        for (Collateral c : all) {
            String facRef = c.getFacilityId() == null ? "POOLED"
                    : facsById.containsKey(c.getFacilityId()) ? facsById.get(c.getFacilityId()).getReference()
                    : "FAC-" + c.getFacilityId();
            sb.append(csv(reference)).append(",")
              .append(csv(app.getCounterpartyName())).append(",")
              .append(c.getId()).append(",")
              .append(csv(c.getCollateralType())).append(",")
              .append(csv(c.getDescription())).append(",")
              .append(csv(c.getOwner())).append(",")
              .append(csv(c.getLocation())).append(",")
              .append(String.format(Locale.UK, "%.2f", c.getMarketValue())).append(",")
              .append(String.format(Locale.UK, "%.4f", c.getHaircut())).append(",")
              .append(String.format(Locale.UK, "%.2f", c.effectiveValue())).append(",")
              .append(c.getValuationDate() == null ? "" : c.getValuationDate()).append(",")
              .append(csv(c.getValuationSource())).append(",")
              .append(csv(c.getPerfectionStatus())).append(",")
              .append(c.getPerfectionDate() == null ? "" : c.getPerfectionDate()).append(",")
              .append(csv(facRef)).append("\n");
        }
        audit.engine("CHARGE_EXCEL_GENERATED", "Application", reference,
                "Generated charge-Excel for %d collateral row(s)".formatted(all.size()),
                Map.of("rows", all.size()));
        return sb.toString();
    }

    // ================================================================ parsers

    private static void parseValuation(String text, Map<String, Object> fields, List<String> signals) {
        labelled(text, "market value", fields, "marketValue", signals);
        labelled(text, "distressed sale value", fields, "distressedValue", signals);
        labelled(text, "valuation date", fields, "valuationDate", signals);
        labelled(text, "valuer", fields, "valuerName", signals);
        labelled(text, "address", fields, "addressLine", signals);
        labelled(text, "area", fields, "areaSqft", signals);
        if (!fields.containsKey("marketValue")) {
            // fall back: largest money mention
            Double biggest = largestMoney(text);
            if (biggest != null) {
                fields.put("marketValue", money(biggest, 0.7));
                signals.add("marketValue inferred as largest money figure");
            }
        }
    }

    private static void parseTitleDeed(String text, Map<String, Object> fields, List<String> signals) {
        labelled(text, "registered owner", fields, "registeredOwner", signals);
        labelled(text, "owner", fields, "registeredOwner", signals);
        labelled(text, "address", fields, "addressLine", signals);
        labelled(text, "registration no", fields, "registrationNo", signals);
        labelled(text, "registration number", fields, "registrationNo", signals);
        labelled(text, "property type", fields, "propertyType", signals);
        labelled(text, "purchase date", fields, "purchaseDate", signals);
        labelled(text, "area", fields, "areaSqft", signals);
    }

    private static void parseInsurance(String text, Map<String, Object> fields, List<String> signals) {
        labelled(text, "policy no", fields, "policyNo", signals);
        labelled(text, "policy number", fields, "policyNo", signals);
        labelled(text, "type of policy", fields, "policyType", signals);
        labelled(text, "insurer", fields, "insurerName", signals);
        labelled(text, "beneficiary", fields, "beneficiary", signals);
        labelled(text, "sum insured", fields, "sumInsured", signals);
        labelled(text, "premium", fields, "premium", signals);
        labelled(text, "valid until", fields, "validUntil", signals);
        labelled(text, "validity", fields, "validUntil", signals);
    }

    private static void parseVehicleRc(String text, Map<String, Object> fields, List<String> signals) {
        labelled(text, "identification no", fields, "identificationNo", signals);
        labelled(text, "vin", fields, "identificationNo", signals);
        labelled(text, "chassis", fields, "identificationNo", signals);
        labelled(text, "make", fields, "make", signals);
        labelled(text, "model", fields, "model", signals);
        labelled(text, "year", fields, "yearOfManufacture", signals);
        labelled(text, "registration no", fields, "registrationNo", signals);
        labelled(text, "registration date", fields, "registrationDate", signals);
        labelled(text, "registered owner", fields, "registeredOwner", signals);
        labelled(text, "owner", fields, "registeredOwner", signals);
        labelled(text, "invoice value", fields, "invoiceValue", signals);
        if (!fields.containsKey("yearOfManufacture")) {
            Matcher m = YEAR.matcher(text);
            if (m.find()) {
                fields.put("yearOfManufacture", scalar(m.group(), 0.6));
                signals.add("year inferred from 4-digit year token");
            }
        }
    }

    private static void parseBondCert(String text, Map<String, Object> fields, List<String> signals) {
        labelled(text, "isin", fields, "isin", signals);
        labelled(text, "issuer", fields, "issuerName", signals);
        labelled(text, "face value", fields, "faceValue", signals);
        labelled(text, "coupon", fields, "couponRate", signals);
        labelled(text, "maturity", fields, "maturityDate", signals);
    }

    private static void parsePgDeed(String text, Map<String, Object> fields, List<String> signals) {
        labelled(text, "guarantor", fields, "guarantorName", signals);
        labelled(text, "guarantee amount", fields, "guaranteeAmount", signals);
        labelled(text, "amount of guarantee", fields, "guaranteeAmount", signals);
        labelled(text, "type of guarantee", fields, "guaranteeType", signals);
        labelled(text, "personal guarantee", fields, "guaranteeType", signals);
        labelled(text, "passport", fields, "passportNo", signals);
    }

    /** Find a labelled field in the document text — "Label: value" / "Label = value" / "Label - value". */
    private static void labelled(String text, String label, Map<String, Object> fields,
                                 String key, List<String> signals) {
        if (fields.containsKey(key)) return;       // first hit wins
        Pattern p = Pattern.compile(
                "(?i)\\b" + Pattern.quote(label) + "\\b\\s*[:=\\-]\\s*([^\\n\\r]+?)(?=\\s{2,}|[\\n\\r;|]|$)");
        Matcher m = p.matcher(text);
        if (!m.find()) return;
        String raw = m.group(1).trim().replaceAll("[\\s,]+$", "");
        Object value = coerce(raw);
        fields.put(key, valueWithConfidence(value, 0.85));
        signals.add(label + " → " + raw);
    }

    private static Object coerce(String raw) {
        // Dates first — they share digit tokens with money but must not be misread as numbers.
        Matcher iso = DATE_ISO.matcher(raw);
        if (iso.matches()) {
            return "%04d-%02d-%02d".formatted(Integer.parseInt(iso.group(1)),
                    Integer.parseInt(iso.group(2)), Integer.parseInt(iso.group(3)));
        }
        Matcher dmy = DATE_DMY.matcher(raw);
        if (dmy.matches()) {
            return "%04d-%02d-%02d".formatted(Integer.parseInt(dmy.group(3)),
                    Integer.parseInt(dmy.group(2)), Integer.parseInt(dmy.group(1)));
        }
        // Then money — require a full match so partial digit prefixes don't sneak through.
        Double parsed = parseMoney(raw);
        if (parsed != null) return parsed;
        return raw;
    }

    /**
     * Parse a money expression that may use US/UK grouping ("4,800,000"), Indian grouping
     * ("4,80,00,000" = 4 crore 80 lakh), bare numbers, or a magnitude unit (crore / lakh /
     * million / billion). Returns null when the string isn't a money expression.
     */
    private static Double parseMoney(String raw) {
        Matcher mn = MONEY.matcher(raw);
        if (!mn.matches()) {
            // Indian groupings (1-2 digit head + repeated 2-digit groups + 3-digit tail) don't
            // satisfy the (?:[ ,][0-9]{3})+ pattern. Re-attempt by stripping group separators
            // and re-matching the digits-and-unit shape.
            String stripped = raw.replaceAll("[\\s,]", "");
            Matcher loose = MONEY.matcher(stripped);
            if (!loose.matches()) return null;
            mn = loose;
        }
        try {
            double v = Double.parseDouble(mn.group(1).replace(",", "").replace(" ", ""));
            String unit = mn.group(2);
            if (unit != null) {
                String u = unit.toLowerCase();
                if (u.startsWith("cr") || u.startsWith("crore")) v *= 10_000_000;
                else if (u.startsWith("lak") || u.startsWith("lac")) v *= 100_000;
                else if (u.startsWith("mn") || u.startsWith("million") || u.equals("m")) v *= 1_000_000;
                else if (u.startsWith("bn") || u.startsWith("billion")) v *= 1_000_000_000;
            }
            return v;
        } catch (NumberFormatException ignored) {
            return null;
        }
    }

    /**
     * Finds the largest money expression in the text. Scans every digit-run together with
     * an optional trailing unit (crore / lakh / million / billion) via the same MONEY
     * regex used by {@link #parseMoney}, and keeps the maximum. Robust to single-spaced
     * sentences (a previous token-split approach missed those) and to Indian groupings.
     */
    private static Double largestMoney(String text) {
        double best = 0.0;
        boolean any = false;
        Matcher m = MONEY.matcher(text);
        while (m.find()) {
            try {
                double v = Double.parseDouble(m.group(1).replace(",", "").replace(" ", ""));
                String unit = m.group(2);
                if (unit != null) {
                    String u = unit.toLowerCase();
                    if (u.startsWith("cr") || u.startsWith("crore")) v *= 10_000_000;
                    else if (u.startsWith("lak") || u.startsWith("lac")) v *= 100_000;
                    else if (u.startsWith("mn") || u.startsWith("million") || u.equals("m")) v *= 1_000_000;
                    else if (u.startsWith("bn") || u.startsWith("billion")) v *= 1_000_000_000;
                }
                if (v > best) { best = v; any = true; }
            } catch (NumberFormatException ignored) { /* skip */ }
        }
        return any ? best : null;
    }

    // ================================================================ helpers

    private static Map<String, Object> valueWithConfidence(Object value, double confidence) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("value", value);
        m.put("confidence", confidence);
        return m;
    }

    private static Map<String, Object> money(double v, double confidence) {
        return valueWithConfidence(v, confidence);
    }

    private static Map<String, Object> scalar(Object v, double confidence) {
        return valueWithConfidence(v, confidence);
    }

    @SuppressWarnings("unchecked")
    private static String stringField(Map<String, Object> fields, String key, String fallback) {
        Object o = fields.get(key);
        if (o == null) return fallback;
        if (o instanceof Map<?, ?> m) {
            Object v = ((Map<String, Object>) m).get("value");
            return v == null ? fallback : v.toString();
        }
        return o.toString();
    }

    @SuppressWarnings("unchecked")
    private static Double doubleField(Map<String, Object> fields, String key) {
        Object o = fields.get(key);
        if (o == null) return null;
        if (o instanceof Map<?, ?> m) {
            Object v = ((Map<String, Object>) m).get("value");
            if (v instanceof Number n) return n.doubleValue();
            try { return v == null ? null : Double.parseDouble(v.toString()); }
            catch (NumberFormatException e) { return null; }
        }
        if (o instanceof Number n) return n.doubleValue();
        try { return Double.parseDouble(o.toString()); }
        catch (NumberFormatException e) { return null; }
    }

    private static String defaultDescription(CollateralExtraction e, Map<String, Object> f) {
        String addr = stringField(f, "addressLine", null);
        if (addr != null) return e.getCollateralType() + " · " + addr;
        String issuer = stringField(f, "issuerName", null);
        if (issuer != null) return e.getCollateralType() + " · " + issuer;
        String policy = stringField(f, "policyNo", null);
        if (policy != null) return "Policy " + policy;
        String make = stringField(f, "make", null);
        if (make != null) return make + " " + stringField(f, "model", "");
        return e.getCollateralType();
    }

    private static String pick(String override, String fallback) {
        return override == null || override.isBlank() ? fallback : override;
    }

    private static String csv(String s) {
        if (s == null) return "";
        // Defang spreadsheet-formula triggers (OWASP CSV-injection): prefix with apostrophe
        // when the cell would otherwise begin with =, +, -, @, TAB, or CR — Excel / Sheets /
        // LibreOffice evaluate these even inside quoted CSV fields.
        String safe = s;
        if (!safe.isEmpty()) {
            char first = safe.charAt(0);
            if (first == '=' || first == '+' || first == '-' || first == '@'
                    || first == '\t' || first == '\r') {
                safe = "'" + safe;
            }
        }
        boolean needs = safe.contains(",") || safe.contains("\"") || safe.contains("\n");
        String escaped = safe.replace("\"", "\"\"");
        return needs ? "\"" + escaped + "\"" : escaped;
    }

    private static double round(double v) {
        return Math.round(v * 10000.0) / 10000.0;
    }

    // ================================================================ advisory LLM hooks

    /**
     * Advisory LLM extraction of collateral fields. Extraction capability: the prompt asks for a
     * JSON object; the reply is parsed leniently. Fail-soft via {@link #safeComplete} — a non-usable
     * result leaves the caller on its deterministic regex extraction.
     */
    private LlmResult llmExtractCollateral(String kind, String text, List<String> expected, String subjectRef) {
        String system = "You are an ADVISORY collateral-document extractor for wholesale credit. Extract the "
                + "key fields from the collateral document as a flat JSON object of field -> value. This is a "
                + "SUGGESTION only: a named human reviews and confirms it before any collateral value is "
                + "recorded, and it never sets an authoritative figure. Reuse figures from the document "
                + "verbatim and never invent values. Return ONLY a JSON object. capability=collateral-extract";
        // Grounding slice sized for REAL uploaded documents (multi-page valuation reports / title
        // deeds), not just short pastes — matches the doc-intelligence precedent (6000 chars) so a
        // configured model can see fields that appear past the first page. The deterministic regex
        // parser always runs over the full untruncated text, so no field is missed either way.
        // C1: the collateral document is untrusted — fenced so nothing in it can close the fence or pass for
        // an instruction.
        String user = "Document kind: " + kind + "\nExpected fields: " + expected + "\nDocument text:\n"
                + com.helix.common.llm.PromptFence.document("collateral document (" + kind + ")",
                        text.length() > 6000 ? text.substring(0, 6000) : text);
        return safeComplete(LlmRequest.of("collateral-extract", system, user, subjectRef));
    }

    /** Map a parsed JSON object into the {@code field -> {value, confidence}} shape; null when empty. */
    private Map<String, Object> parseAiFields(String text) {
        Map<String, Object> parsed = parseJsonObject(text);
        if (parsed == null || parsed.isEmpty()) {
            return null;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        for (Map.Entry<String, Object> en : parsed.entrySet()) {
            Object v = en.getValue();
            if (v instanceof Map) {
                out.put(en.getKey(), v);
            } else {
                out.put(en.getKey(), valueWithConfidence(v == null ? "" : v, 0.7));
            }
        }
        return out;
    }

    /** Advisory LTV alert narrative. Prose (never a JSON object); reuses the deterministic figures verbatim. */
    private LlmResult llmRevalNarrative(Long collateralId, double prev, double newMv, double drawn,
                                        double ltvBefore, double ltvAfter, double threshold,
                                        String severity, boolean breached, String subjectRef) {
        String system = "You are an ADVISORY collateral-monitoring assistant. Write a one- to two-sentence "
                + "alert narrative describing this collateral revaluation and its loan-to-value impact. Reuse "
                + "the supplied figures verbatim and never invent values; do not change the threshold, "
                + "severity or any decision. The narrative is advisory and the human apply-gate is unchanged. "
                + "capability=collateral-monitor";
        String user = "Collateral id: " + collateralId + "\nPrevious market value: " + fmt(prev)
                + "\nNew market value: " + fmt(newMv) + "\nDrawn exposure: " + fmt(drawn)
                + "\nLTV before: " + ltvBefore + "\nLTV after: " + ltvAfter
                + "\nLTV threshold: " + threshold + "\nSeverity: " + severity + "\nBreached: " + breached;
        return safeComplete(LlmRequest.of("collateral-monitor", system, user, subjectRef));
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
            return JSON.readValue(t, new TypeReference<LinkedHashMap<String, Object>>() { });
        } catch (Exception ex) {
            return null;
        }
    }

    private static String fmt(double v) {
        return String.format(Locale.UK, "%.2f", v);
    }
}
