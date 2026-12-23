package com.helix.counterparty.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.dto.Dtos.BorrowerProfileData;
import com.helix.counterparty.dto.Dtos.BorrowerProfileView;
import com.helix.counterparty.dto.Dtos.CloseRequest;
import com.helix.counterparty.dto.Dtos.CreateCounterpartyRequest;
import com.helix.counterparty.dto.Dtos.DispositionRequest;
import com.helix.counterparty.dto.Dtos.DocFieldSuggestion;
import com.helix.counterparty.dto.Dtos.ExtractDocRequest;
import com.helix.counterparty.dto.Dtos.HumanRationaleRequest;
import com.helix.counterparty.dto.Dtos.HygieneResult;
import com.helix.counterparty.dto.Dtos.ProfilePrefillRequest;
import com.helix.counterparty.dto.Dtos.UboGraph;
import com.helix.counterparty.dto.Dtos.UboStructureRequest;
import com.helix.counterparty.dto.IngestDtos.RawScreeningPayload;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.ProfileFieldSuggestion;
import com.helix.counterparty.entity.ScreeningHit;
import com.helix.counterparty.entity.UboNode;
import com.helix.counterparty.service.BorrowerProfileService;
import com.helix.counterparty.service.CounterpartyService;
import com.helix.counterparty.service.DocFieldExtractionService;
import com.helix.counterparty.service.ProfileSuggestionService;
import com.helix.counterparty.service.ScreeningIngestionService;
import com.helix.counterparty.service.ScreeningService;
import com.helix.counterparty.service.UboService;
import jakarta.validation.Valid;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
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
@RequestMapping("/api/counterparties")
public class CounterpartyController {

    /** FIELD_POLICY for this controller's create forms (absent with no config-service URL: no-op). */
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy;

    private void enforceForm(String formKey, Object request) {
        com.helix.common.fieldpolicy.FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp != null) fp.enforceRecord(formKey, request);
    }


    private final CounterpartyService counterparties;
    private final UboService ubo;
    private final ScreeningService screening;
    private final ScreeningIngestionService screeningIngestion;
    private final DocFieldExtractionService docExtraction;
    private final BorrowerProfileService borrowerProfile;
    private final ProfileSuggestionService profileSuggestions;
    private final ConfigMasterClient configMasters;

    public CounterpartyController(CounterpartyService counterparties, UboService ubo, ScreeningService screening,
                                  ScreeningIngestionService screeningIngestion,
                                  DocFieldExtractionService docExtraction, BorrowerProfileService borrowerProfile,
                                  ProfileSuggestionService profileSuggestions, ConfigMasterClient configMasters) {
        this.counterparties = counterparties;
        this.ubo = ubo;
        this.screening = screening;
        this.screeningIngestion = screeningIngestion;
        this.docExtraction = docExtraction;
        this.borrowerProfile = borrowerProfile;
        this.profileSuggestions = profileSuggestions;
        this.configMasters = configMasters;
    }

    /** Extended borrower profile (R4-D) — the seven config-governed tabs + completeness rollup. */
    @GetMapping("/{id}/profile")
    public BorrowerProfileView getProfile(@PathVariable Long id) {
        return borrowerProfile.getProfile(id);
    }

    /** Same profile view resolved by counterparty REFERENCE — used by decision-service to enrich the CAM. */
    @GetMapping("/by-reference/{reference}/profile")
    public BorrowerProfileView getProfileByReference(@PathVariable String reference) {
        return borrowerProfile.getProfile(counterparties.getByReference(reference).getId());
    }

    /** Full-object save of the borrower profile; returns the refreshed data + completeness/gate. */
    @org.springframework.web.bind.annotation.PutMapping("/{id}/profile")
    public BorrowerProfileView updateProfile(@PathVariable Long id, @RequestBody BorrowerProfileData body,
                                             @RequestHeader(value = "X-Actor", defaultValue = "system") String actor) {
        return borrowerProfile.updateProfile(id, body, actor);
    }

    // ---- advisory borrower-profile prefill suggestions (routed from origination doc-intel) ----

    /**
     * Record an ADVISORY borrower-profile prefill suggestion (called by origination when a
     * KYC / constitution / UBO / banking / bureau extraction is confirmed). Persists a PENDING
     * suggestion the profile tab reads; it writes NO profile field — a human applies it via the
     * audited {@code PUT /profile} submit.
     */
    @PostMapping("/by-reference/{reference}/profile/suggestions")
    public ProfileFieldSuggestion suggestProfilePrefill(@PathVariable String reference,
                                                        @RequestBody ProfilePrefillRequest req,
                                                        @RequestHeader(value = "X-Actor", defaultValue = "doc.intel") String actor) {
        return profileSuggestions.suggest(reference, req.sourceType(), req.sourceRef(), req.fields(), actor);
    }

    /** Advisory prefill suggestions for the counterparty (PENDING only unless {@code all=true}). */
    @GetMapping("/by-reference/{reference}/profile/suggestions")
    public List<ProfileFieldSuggestion> profileSuggestions(@PathVariable String reference,
                                                           @RequestParam(value = "all", defaultValue = "false") boolean all) {
        return profileSuggestions.list(reference, !all);
    }

    /** Human gate: accept a prefill suggestion (the profile itself is written by the separate submit). */
    @PostMapping("/profile/suggestions/{id}/apply")
    public ProfileFieldSuggestion applyProfileSuggestion(@PathVariable Long id,
                                                        @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return profileSuggestions.apply(id, actor);
    }

    /** Human gate: dismiss a prefill suggestion. */
    @PostMapping("/profile/suggestions/{id}/dismiss")
    public ProfileFieldSuggestion dismissProfileSuggestion(@PathVariable Long id,
                                                          @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return profileSuggestions.dismiss(id, actor);
    }

    @PostMapping
    public Counterparty create(@Valid @RequestBody CreateCounterpartyRequest req,
                               @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        enforceForm("COUNTERPARTY_ONBOARDING", req);   // the form's FIELD_POLICY, before anything is written
        // Org hierarchy I (U1): a stated home branch must be an ACTIVE BRANCH-level ORG_UNIT (400; 502 when config is down).
        homeBranches.requireBranch(req.homeBranchCode());
        return counterparties.create(req, actor);
    }

    @org.springframework.beans.factory.annotation.Autowired
    private com.helix.counterparty.service.HomeBranchService homeBranches;

    /** Org hierarchy I (U1): reassign the home branch — a person holding org-branch-reassign, with a reason. */
    @PostMapping("/{id}/home-branch")
    public Map<String, Object> reassignHomeBranch(@PathVariable Long id,
                                                  @RequestBody(required = false) Map<String, Object> body,
                                                  @RequestHeader(value = "X-Actor", required = false) String actor) {
        return homeBranches.reassign(id, body, actor);
    }

    /**
     * Create-screen document autofill (advisory, extraction-only). Upload a trade licence / MOA /
     * AOA (multipart {@code file}) OR POST JSON {@code {text}} — the deterministic parser returns
     * the entity's identity fields as SUGGESTIONS to pre-fill the create form. Nothing is persisted;
     * the human edits and submits the form (the real, audited write). Two content types share the
     * path: multipart for a real upload, JSON for a pasted-text / API caller.
     */
    @PostMapping(value = "/extract-doc", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public DocFieldSuggestion extractDocFile(@RequestParam("file") MultipartFile file,
                                             @RequestParam(value = "declaredType", required = false) String declaredType,
                                             @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return docExtraction.extractFromFile(file, declaredType, actor);
    }

    @PostMapping(value = "/extract-doc", consumes = MediaType.APPLICATION_JSON_VALUE)
    public DocFieldSuggestion extractDocText(@RequestBody ExtractDocRequest req,
                                             @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return docExtraction.extractFromText(req.text(), req.declaredType(), actor);
    }

    @GetMapping
    public List<Counterparty> list() {
        return counterparties.list();
    }

    /**
     * READ-ONLY exposure-norm classification of a batch of counterparties (B4): {@code {references: [..]}} →
     * {@code {counterparties: [{reference, sector, country, groupId, groupReference}], missing: [..]}}. A POST only
     * because a limit book's reference list does not fit a URL; it writes nothing and needs no X-Actor.
     */
    @PostMapping("/classification")
    public Map<String, Object> classification(@RequestBody Map<String, List<String>> req) {
        return counterparties.classification(req == null ? List.of() : req.get("references"));
    }

    @GetMapping("/{id}")
    public Counterparty get(@PathVariable Long id) {
        return counterparties.get(id);
    }

    @GetMapping("/by-reference/{reference}")
    public Counterparty getByReference(@PathVariable String reference) {
        return counterparties.getByReference(reference);
    }

    /** Deterministic data-hygiene RAG (identifiers + screening + KYC). Read-only; no figures touched. */
    @GetMapping("/{id}/hygiene")
    public HygieneResult hygiene(@PathVariable Long id) {
        return counterparties.hygiene(id);
    }

    @PostMapping("/{id}/kyc/verify")
    public Counterparty verifyKyc(@PathVariable Long id,
                                  @RequestHeader(value = "X-Actor", defaultValue = "compliance.officer") String actor) {
        return counterparties.verifyKyc(id, actor);
    }

    /** Close (exit) an ACTIVE relationship — reachable CLOSED terminal state (D9). */
    @PostMapping("/{id}/close")
    public Counterparty close(@PathVariable Long id, @Valid @RequestBody CloseRequest req,
                              @RequestHeader(value = "X-Actor", defaultValue = "relationship.manager") String actor) {
        return counterparties.close(id, req.reason(), actor);
    }

    /** Re-KYC sweep — flags VERIFIED counterparties past their CDD-tier interval as RE_KYC_DUE (D9). */
    @PostMapping("/rekyc/sweep")
    public Map<String, Object> reKycSweep(@RequestParam(required = false) String asOf,
                                          @RequestHeader(value = "X-Actor", defaultValue = "system") String actor) {
        return counterparties.reKycSweep(asOf, actor);
    }

    // ---- UBO graph ----

    /**
     * Resolves a declared ownership structure. The UBO threshold is read from the counterparty's
     * jurisdiction's CDD_TIERS pack HERE, before {@link UboService#resolve} opens its transaction,
     * so the config round trip never holds the single SQLite connection.
     */
    @PostMapping("/{id}/ubo")
    public List<UboNode> resolveUbo(@PathVariable Long id, @Valid @RequestBody UboStructureRequest req,
                                    @RequestHeader(value = "X-Actor", defaultValue = "compliance.officer") String actor) {
        Counterparty cp = counterparties.get(id);
        ConfigMasterClient.UboThreshold threshold = configMasters.uboThreshold(cp.getJurisdiction());
        return ubo.resolve(id, cp.getReference(), req, actor, threshold);
    }

    @GetMapping("/{id}/ubo")
    public List<UboNode> uboGraph(@PathVariable Long id) {
        return ubo.graph(id);
    }

    /**
     * Combined UBO read model — nodes AND the persisted ownership edges — so the frontend can
     * render the ownership tree on load. The node-only {@code GET /{id}/ubo} above is preserved
     * unchanged for back-compat. Pure read; no audit stamp (matches the node-only GET).
     *
     * <p>Also states the UBO threshold in force for the counterparty's jurisdiction and its source
     * ({@code CDD_TIERS} or {@code BUILT_IN}), resolved here — outside the read transaction — from
     * the active CDD_TIERS pack. An unknown counterparty is a 404, as on every other {@code /{id}}
     * read: there is no jurisdiction to state a threshold for.</p>
     *
     * <p>And it carries the last resolve's narrative with that narrative's own provenance
     * ({@code narrativeLlmDrafted}, from the {@code UBO_RESOLVED} event's {@code modelCall}).</p>
     */
    @GetMapping("/{id}/ubo/graph")
    public UboGraph uboGraphDetail(@PathVariable Long id) {
        Counterparty cp = counterparties.get(id);
        return ubo.graphDetail(id, cp.getReference(), configMasters.uboThreshold(cp.getJurisdiction()));
    }

    // ---- screening ----

    @PostMapping("/{id}/screening/run")
    public List<ScreeningHit> runScreening(@PathVariable Long id,
                                           @RequestHeader(value = "X-Actor", defaultValue = "compliance.officer") String actor) {
        return screening.run(id, actor);
    }

    @GetMapping("/{id}/screening")
    public List<ScreeningHit> screeningHits(@PathVariable Long id) {
        return screening.forCounterparty(id);
    }

    @PostMapping("/screening/{hitId}/disposition")
    public ScreeningHit disposition(@PathVariable Long hitId, @Valid @RequestBody DispositionRequest req,
                                    @RequestHeader(value = "X-Actor", defaultValue = "compliance.officer") String actor) {
        return screening.disposition(hitId, req.disposition(), req.note(), actor);
    }

    /** Record a named-human rationale on a hit (used when no model drafted one — no simulated text). */
    @PostMapping("/screening/{hitId}/rationale")
    public ScreeningHit recordRationale(@PathVariable Long hitId, @Valid @RequestBody HumanRationaleRequest req,
                                        @RequestHeader(value = "X-Actor", defaultValue = "compliance.officer") String actor) {
        return screening.setHumanRationale(hitId, req.rationale(), actor);
    }

    /** Ingest a sanctions/screening vendor feed via the canonical connector (idempotent). */
    @PostMapping("/{id}/ingest/screening")
    public Result ingestScreening(@PathVariable Long id, @RequestBody Envelope<RawScreeningPayload> envelope,
                                  @RequestHeader(value = "X-Actor", defaultValue = "compliance.officer") String actor) {
        return screeningIngestion.ingest(id, envelope, actor);
    }
}
