package com.helix.origination.api;

import com.helix.origination.dto.Dtos.AddCollateralRequest;
import com.helix.origination.dto.Dtos.AddFacilityRequest;
import com.helix.origination.dto.Dtos.AddSublimitRequest;
import com.helix.origination.dto.Dtos.CellView;
import com.helix.origination.dto.Dtos.CreateApplicationRequest;
import com.helix.origination.dto.Dtos.CreditInputs;
import com.helix.origination.dto.Dtos.DealEnvelope;
import com.helix.origination.dto.Dtos.FacilityView;
import com.helix.origination.dto.Dtos.OverrideRequest;
import com.helix.origination.dto.Dtos.SpreadAnalysis;
import com.helix.origination.dto.Dtos.SpreadFromExtractionRequest;
import com.helix.origination.dto.Dtos.SpreadRequest;
import com.helix.origination.dto.Dtos.SpreadVersionDetail;
import com.helix.origination.dto.Dtos.SpreadVersionView;
import com.helix.origination.dto.Dtos.StatusUpdateRequest;
import com.helix.origination.dto.Dtos.UpdateCollateralRequest;
import com.helix.origination.dto.Dtos.UpdateFacilityRequest;
import com.helix.origination.dto.Dtos.UpdateSublimitRequest;
import com.helix.origination.dto.Dtos.UploadDocumentRequest;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.ProposedFacility;
import com.helix.origination.entity.Sublimit;
import com.helix.origination.service.DocIntelligenceService;
import com.helix.origination.service.OriginationService;
import jakarta.validation.Valid;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/applications")
public class OriginationController {

    /** FIELD_POLICY for this controller's create forms (absent with no config-service URL: no-op). */
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy;

    private void enforceForm(String formKey, Object request) {
        com.helix.common.fieldpolicy.FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp != null) fp.enforceRecord(formKey, request);
    }

    /**
     * A child form (FACILITY / COLLATERAL) under its application: conditions may name the parent's
     * values as {@code ORIGINATION_APPLICATION.<field>} (Theme K). An unknown application leaves
     * the facts empty — the create itself 404s next.
     */
    private void enforceChildForm(String formKey, String reference, Object request) {
        com.helix.common.fieldpolicy.FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp == null) return;
        Map<String, Object> facts = new java.util.LinkedHashMap<>();
        try {
            com.helix.origination.entity.LoanApplication a = origination.get(reference);
            String p = "ORIGINATION_APPLICATION.";
            facts.put(p + "jurisdiction", a.getJurisdiction());
            facts.put(p + "segment", a.getSegment());
            facts.put(p + "sector", a.getSector());
            facts.put(p + "facilityType", a.getFacilityType());
            facts.put(p + "requestedAmount", a.getRequestedAmount());
            facts.put(p + "currency", a.getCurrency());
            facts.put(p + "tenorMonths", a.getTenorMonths());
            facts.put(p + "scheme", a.getScheme());
        } catch (com.helix.common.web.ApiException e) {
            // not found: the create 404s itself
        }
        fp.enforceRecord(formKey, request, facts);
    }


    private static final Logger log = LoggerFactory.getLogger(OriginationController.class);

    private final OriginationService origination;
    private final DocIntelligenceService docIntel;
    private final com.helix.common.rbac.ActorDirectory roles;
    private final com.helix.origination.service.ApplicationLifecycleService lifecycle;

    public OriginationController(OriginationService origination, DocIntelligenceService docIntel,
                                 com.helix.common.rbac.ActorDirectory roles,
                                 com.helix.origination.service.ApplicationLifecycleService lifecycle) {
        this.origination = origination;
        this.docIntel = docIntel;
        this.roles = roles;
        this.lifecycle = lifecycle;
    }

    /**
     * Chain classify → extract on upload so the analyst does not need a separate "Extract" click.
     * The extraction is an advisory SUGGESTED row (human confirm still required); it is fail-soft —
     * a governance-off jurisdiction or any extraction error must never fail the upload itself.
     */
    private Document autoExtract(Document doc, String actor) {
        if (doc != null && doc.getId() != null) {
            try {
                docIntel.extract(doc.getId(), actor);
            } catch (Exception e) {
                log.warn("Auto-extract on upload skipped for document #{} (non-fatal): {}",
                        doc.getId(), e.getMessage());
            }
        }
        return doc;
    }

    @PostMapping
    public LoanApplication create(@Valid @RequestBody CreateApplicationRequest req,
                                  @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        // First-line gate: a second/third-line actor (e.g. COMPLIANCE) may not originate a deal.
        roles.requireRecognised(actor, com.helix.common.rbac.ProtectedAction.ORIGINATE);
        // Org hierarchy I (U1): a stated branch must be an ACTIVE BRANCH-level ORG_UNIT (400; 502 when config is down).
        branches.requireBranch(req.branchCode());
        return origination.create(req, actor);
    }

    @org.springframework.beans.factory.annotation.Autowired
    private com.helix.origination.service.ApplicationBranchService branches;

    /** Org hierarchy I (U1): reassign the deal's branch — a person holding org-branch-reassign, with a reason. */
    @PostMapping("/{ref}/branch")
    public Map<String, Object> reassignBranch(@PathVariable String ref, @RequestBody(required = false) Map<String, Object> body,
                                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        return branches.reassign(ref, body, actor);
    }

    @GetMapping
    public List<LoanApplication> list(@RequestParam(value = "sourceChannel", required = false) String sourceChannel) {
        List<LoanApplication> all = origination.list();
        if (sourceChannel == null || sourceChannel.isBlank()) return all;
        // Theme I (additive): one channel's applications; NOT_STATED = the rows that state no channel.
        String want = sourceChannel.strip();
        return all.stream().filter(a -> "NOT_STATED".equalsIgnoreCase(want) ? a.getSourceChannel() == null
                : want.equalsIgnoreCase(a.getSourceChannel() == null ? "" : a.getSourceChannel())).toList();
    }

    @GetMapping("/by-counterparty/{counterpartyRef}")
    public List<LoanApplication> listByCounterparty(@PathVariable String counterpartyRef) {
        return origination.listByCounterparty(counterpartyRef);
    }

    @GetMapping("/{reference}")
    public LoanApplication get(@PathVariable String reference) {
        return origination.get(reference);
    }

    /**
     * Origination's own verdict of the deal's STRUCTURE and FINANCIALS locks — whether a structure / financials
     * write would be refused now, and the guards' own reasons — computed by the code the write guards run
     * (one owner of the rule). Read-only; no X-Actor. 404 for an unknown deal; 502 when the status alone
     * does not lock and decision-service's history cannot be read (the guards fail closed the same way).
     */
    @GetMapping("/{reference}/locks")
    public com.helix.origination.dto.LockVerdict locks(@PathVariable String reference) {
        return origination.locks(reference);
    }

    /**
     * The narrowed status PATCH (LIFECYCLE-PLAN §2.4, §3.4). Mode {@code WITHDRAW_ONLY} (default): only WITHDRAWN,
     * by a HUMAN holding {@code application-withdraw}; a same-status PATCH is a 200 no-op; any other value is 409
     * {@code STATUS_IS_DERIVED}; a binding decision is 409 {@code DECIDED_CANNOT_WITHDRAW}. Mode {@code ADMIN}
     * (test-stack fixture, fenced at boot unless {@code helix.security.mode=none}): today's typed write for the
     * statuses the lifecycle does not own, audited by the caller's REAL kind; never over a LIFECYCLE basis.
     * After a WITHDRAWN commit the engine and decision-service are told, and the outcome is stated in the
     * {@code X-Helix-Lifecycle} response header.
     */
    @PatchMapping("/{reference}/status")
    public org.springframework.http.ResponseEntity<LoanApplication> updateStatus(
            @PathVariable String reference, @Valid @RequestBody StatusUpdateRequest req,
            @RequestHeader(value = "X-Actor", defaultValue = "system") String actor) {
        com.helix.origination.service.ApplicationLifecycleService.PatchResult r =
                lifecycle.patchStatus(reference, req.status(), actor);
        org.springframework.http.ResponseEntity.BodyBuilder ok = org.springframework.http.ResponseEntity.ok();
        if (r.lifecycleHeader() != null) {
            ok.header(com.helix.origination.service.ApplicationLifecycleService.HEADER, com.helix.common.workflow.WorkflowClient.printableAscii(r.lifecycleHeader()));
        }
        return ok.body(r.application());
    }

    // ---- documents ----

    @PostMapping("/{reference}/documents")
    public Document upload(@PathVariable String reference, @Valid @RequestBody UploadDocumentRequest req,
                           @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return autoExtract(origination.uploadDocument(reference, req, actor), actor);
    }

    /**
     * REAL multipart file upload for document capture. Accepts the actual file bytes, stores them
     * in the governed DMS, extracts the document's real text (PDFBox / UTF-8 / config-gated OCR),
     * classifies from filename AND content, and persists the Document row. Additive to the legacy
     * filename-only {@code POST /{reference}/documents} path, which is unchanged.
     */
    @PostMapping(value = "/{reference}/documents/upload", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public Document uploadFile(@PathVariable String reference,
                               @RequestParam("file") MultipartFile file,
                               @RequestParam(value = "declaredType", required = false) String declaredType,
                               @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        // U2c review fix U2C-6: the governed OCR language list is read here, BEFORE the upload's write transaction
        // (502 when it cannot be read, nothing written), and handed in. Round 3: an unknown deal is its own 404 first
        // (a read-only lookup), never hidden behind an unreadable list.
        origination.get(reference);
        com.helix.origination.service.TextExtractionService.OcrLanguagesRead ocr = file == null || file.isEmpty() ? null
                : origination.ocrLanguagesBeforeUpload(java.util.List.of(new com.helix.origination.service
                        .TextExtractionService.FileRef(file.getOriginalFilename(), file.getContentType())));
        return autoExtract(origination.uploadDocumentFile(reference, file, declaredType, actor, ocr), actor);
    }

    @GetMapping("/{reference}/documents")
    public List<Document> documents(@PathVariable String reference) {
        return origination.documents(reference);
    }

    @PostMapping("/documents/{docId}/verify")
    public Document verifyDocument(@PathVariable Long docId,
                                   @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.verifyDocument(docId, actor);
    }

    // ---- spreading ----

    @PostMapping("/{reference}/spread")
    public SpreadAnalysis spread(@PathVariable String reference, @Valid @RequestBody SpreadRequest req,
                                 @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.spread(reference, req, actor);
    }

    @PatchMapping("/spread/cells/{cellId}/override")
    public CellView override(@PathVariable Long cellId, @Valid @RequestBody OverrideRequest req,
                             @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.overrideCell(cellId, req, actor);
    }

    @PostMapping("/{reference}/spread/confirm")
    public LoanApplication confirmSpread(@PathVariable String reference,
                                         @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.confirmSpread(reference, actor);
    }

    /**
     * AI-EXTRACT → GRID → HUMAN-CONFIRM: pre-fill a DRAFT spread from a CONFIRMED document
     * extraction. The result is advisory (unconfirmed); the authoritative figure is only set
     * when the analyst separately confirms the spread. Never auto-confirms.
     */
    @PostMapping("/{reference}/spread/from-extraction")
    public SpreadAnalysis spreadFromExtraction(@PathVariable String reference,
                                               @RequestBody(required = false) SpreadFromExtractionRequest req,
                                               @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.spreadFromExtraction(reference, req, actor);
    }

    @GetMapping("/{reference}/analysis")
    public SpreadAnalysis analysis(@PathVariable String reference) {
        return origination.analysis(reference);
    }

    /** Append-only spread version timeline — metadata only, oldest first (no snapshots). */
    @GetMapping("/{reference}/spread/versions")
    public List<SpreadVersionView> spreadVersions(@PathVariable String reference) {
        return origination.spreadVersionsFor(reference);
    }

    /** A single archived spread version including its full analysis snapshot. */
    @GetMapping("/{reference}/spread/versions/{versionNo}")
    public SpreadVersionDetail spreadVersion(@PathVariable String reference, @PathVariable int versionNo) {
        return origination.spreadVersionDetail(reference, versionNo);
    }

    @GetMapping("/{reference}/credit-inputs")
    public CreditInputs creditInputs(@PathVariable String reference) {
        return origination.creditInputs(reference);
    }

    /** The spread of record + proposed facilities as risk-service's facility assessment engine reads them (read-only). */
    @GetMapping("/{reference}/spread-of-record")
    public com.helix.origination.dto.Dtos.SpreadOfRecord spreadOfRecord(@PathVariable String reference) {
        return origination.spreadOfRecord(reference);
    }

    // ---- proposed facilities (multi) ----

    @PostMapping("/{reference}/facilities")
    public ProposedFacility addFacility(@PathVariable String reference, @Valid @RequestBody AddFacilityRequest req,
                                        @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        enforceChildForm("FACILITY", reference, req);   // the form's FIELD_POLICY, before anything is written
        return origination.addFacility(reference, req, actor);
    }

    @GetMapping("/{reference}/facilities")
    public List<ProposedFacility> facilities(@PathVariable String reference) {
        return origination.facilitiesFor(reference);
    }

    @DeleteMapping("/facilities/{id}")
    public void removeFacility(@PathVariable Long id,
                               @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        origination.removeFacility(id, actor);
    }

    /** Edit a proposed facility in place (pre-sanction only; the primary facility is not editable). */
    @PatchMapping("/facilities/{id}")
    public ProposedFacility updateFacility(@PathVariable Long id, @Valid @RequestBody UpdateFacilityRequest req,
                                           @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return origination.updateFacility(id, req, actor);
    }

    /** Set the facility's rate type (FIXED / FLOATING with benchmark + spread + reset frequency). */
    @PostMapping("/{reference}/facilities/{facilityRef}/rate-type")
    public ProposedFacility setRateType(@PathVariable String reference, @PathVariable String facilityRef,
                                        @RequestBody Map<String, Object> req,
                                        @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        String rateType = req.get("rateType") == null ? "FIXED" : String.valueOf(req.get("rateType"));
        String benchmark = req.get("benchmarkCode") == null ? null : String.valueOf(req.get("benchmarkCode"));
        Double spread = req.get("spreadBps") == null ? null : ((Number) req.get("spreadBps")).doubleValue();
        Integer reset = req.get("resetFrequencyMonths") == null ? null : ((Number) req.get("resetFrequencyMonths")).intValue();
        return origination.setRateType(reference, facilityRef, rateType, benchmark, spread, reset, actor);
    }

    /** Apply an APPROVED post-sanction amendment (called by decision-service; retry-safe). */
    @PostMapping("/{reference}/facilities/{facilityRef}/amend")
    public ProposedFacility applyAmendment(@PathVariable String reference, @PathVariable String facilityRef,
                                           @RequestBody Map<String, Object> req,
                                           @RequestHeader("X-Actor") String actor) {
        Double newAmount = req.get("newAmount") == null ? null : ((Number) req.get("newAmount")).doubleValue();
        Integer newTenor = req.get("newTenorMonths") == null ? null : ((Number) req.get("newTenorMonths")).intValue();
        String amendmentRef = req.get("amendmentRef") == null ? null : String.valueOf(req.get("amendmentRef"));
        return origination.applyAmendment(reference, facilityRef, newAmount, newTenor, amendmentRef, actor);
    }

    // ---- collaterals (multi) ----

    @PostMapping("/{reference}/collaterals")
    public Collateral addCollateral(@PathVariable String reference, @Valid @RequestBody AddCollateralRequest req,
                                    @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        enforceChildForm("COLLATERAL", reference, req);   // the form's FIELD_POLICY, before anything is written
        return origination.addCollateral(reference, req, actor);
    }

    @GetMapping("/{reference}/collaterals")
    public List<Collateral> collaterals(@PathVariable String reference) {
        return origination.collateralsFor(reference);
    }

    @PostMapping("/collaterals/{id}/perfect")
    public Collateral perfect(@PathVariable Long id,
                              @RequestHeader(value = "X-Actor", defaultValue = "legal.officer") String actor) {
        return origination.perfect(id, actor);
    }

    /**
     * Edit a collateral's descriptive fields in place (pre-sanction only). Market value is NOT
     * editable here — route a valuation change through the collateral-intel revalue → review gate.
     */
    @PatchMapping("/collaterals/{id}")
    public Collateral updateCollateral(@PathVariable Long id, @Valid @RequestBody UpdateCollateralRequest req,
                                       @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.updateCollateral(id, req, actor);
    }

    /** Delete a collateral (pre-sanction only) — parity with facility / sublimit delete. */
    @DeleteMapping("/collaterals/{id}")
    public void removeCollateral(@PathVariable Long id,
                                 @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        origination.removeCollateral(id, actor);
    }

    @GetMapping("/{reference}/envelope")
    public DealEnvelope envelope(@PathVariable String reference) {
        return origination.envelope(reference);
    }

    /** Enriched facility list: each facility includes its sublimits + interchangeability groups. */
    @GetMapping("/{reference}/facilities/view")
    public List<FacilityView> facilityViews(@PathVariable String reference) {
        return origination.facilityViewsFor(reference);
    }

    // ---- sublimits ----

    @PostMapping("/facilities/{facilityId}/sublimits")
    public Sublimit addSublimit(@PathVariable Long facilityId, @Valid @RequestBody AddSublimitRequest req,
                                @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.addSublimit(facilityId, req, actor);
    }

    @GetMapping("/facilities/{facilityId}/sublimits")
    public List<Sublimit> sublimits(@PathVariable Long facilityId) {
        return origination.sublimitsFor(facilityId);
    }

    @DeleteMapping("/sublimits/{id}")
    public void removeSublimit(@PathVariable Long id,
                               @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        origination.removeSublimit(id, actor);
    }

    /** Edit a sublimit in place (pre-sanction only); the parent facility cap is re-checked. */
    @PatchMapping("/sublimits/{id}")
    public Sublimit updateSublimit(@PathVariable Long id, @Valid @RequestBody UpdateSublimitRequest req,
                                   @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return origination.updateSublimit(id, req, actor);
    }
}
