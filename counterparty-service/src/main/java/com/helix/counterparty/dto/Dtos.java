package com.helix.counterparty.dto;

import com.helix.counterparty.entity.UboNode;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/** Request/response payloads for the counterparty service. */
public final class Dtos {

    private Dtos() {
    }

    public record CreateCounterpartyRequest(
            @NotBlank String legalName,
            String legalForm,
            String registrationNo,
            String pan,
            String gstin,
            String lei,
            String cin,
            @NotBlank String jurisdiction,
            @NotBlank String segment,
            String sector,
            String country,
            String presentationCurrency,
            boolean listedEntity,
            boolean regulatedFi,
            boolean pep,
            boolean adverseMedia,
            boolean highRiskJurisdiction,
            boolean complexOwnership,
            // Owning Relationship Manager. Drives coverage + segregation-of-duties. Optional on the
            // wire — the service defaults it to the creating actor when blank (the maker still owns).
            String rmId,
            // Free-text borrower-GROUP tag (e.g. "MERIDIAN_GROUP"). Optional; when present the service
            // find-or-creates a CounterpartyGroup by name and tags this obligor to it for combined
            // exposure / group decisioning. Empty = ungrouped.
            String groupTag,
            // Config-defined risk flags BEYOND the six typed booleans above (RISK_FLAG master keys
            // -> boolean). Optional/nullable; lets a newly-authored catalogue flag be captured
            // without a schema change. The six known keys still ride the typed booleans.
            Map<String, Object> extraRiskFlags,
            // Org hierarchy I (U1): the counterparty's home branch, an ACTIVE BRANCH-level ORG_UNIT code (optional;
            // else 400). Governed through FIELD_POLICY COUNTERPARTY_ONBOARDING; nothing reads it in U1.
            String homeBranchCode) {
    }

    /** A named-human rationale recorded against a screening hit when no LLM drafted one. */
    public record HumanRationaleRequest(@NotBlank String rationale) {
    }

    // ---- create-screen document autofill (advisory extraction; nothing persisted) --------------

    /** JSON body for the extract-doc endpoint when the caller pastes raw document text. */
    public record ExtractDocRequest(String text, String declaredType) {
    }

    /**
     * Advisory borrower-profile prefill suggestion routed from origination's confirmed
     * document-intelligence extraction. {@code fields} carries the parsed
     * {@code profileFieldKey -> {value, confidence, sourceLine}} cells. Persisting a suggestion
     * writes no counterparty field — the human applies it through the audited profile submit.
     */
    public record ProfilePrefillRequest(String sourceType, String sourceRef, Map<String, Object> fields) {
    }

    /**
     * Advisory field suggestions parsed FROM an uploaded document (trade licence / MOA / AOA) or
     * pasted text, for pre-filling the counterparty create form. Every value is copied verbatim
     * from the document — a named human still reviews, edits and submits. NOTHING is persisted by
     * the extract call; this is a pure read/parse. {@code fields} carries the raw
     * {@code key -> {value, confidence, sourceLine}} map (with a 1-based line citation), keyed by
     * the EXACT borrower-profile field name (camelCase) so the create screen can pre-fill the
     * profile tabs directly — e.g. {@code pan}, {@code lei}, {@code tan}, {@code iec},
     * {@code udyamRegistration}, {@code dunsNumber}, {@code cin}, {@code gstin},
     * {@code incorporationDate}, {@code commencementDate}, {@code registrationAuthority},
     * {@code placeOfIncorporation}, {@code ownershipType}, {@code listingStatus},
     * {@code employeeCount}, {@code phone}, {@code email}, {@code website},
     * {@code registeredAddress}, {@code natureOfBusiness}, {@code industryCode}, {@code directors},
     * {@code keyPersons} ({@code [{personType,name,designation,din}]}), {@code statutoryAuditorName}
     * and {@code auditorFirm}. The top-level typed fields remain the convenience prefill values.
     */
    public record DocFieldSuggestion(
            String detectedType,
            boolean contentDerived,
            String extractionMethod,   // TEXT | PDFBOX | EMPTY | UNSUPPORTED
            int pageCount,
            double overallConfidence,
            String legalName,
            String registrationNo,
            String cin,
            String gstin,
            String incorporationDate,
            String registeredAddress,
            List<String> directors,
            Map<String, Object> fields,
            boolean advisory,
            List<String> notes) {
    }

    /** Declared ownership structure for UBO resolution (PRD §1, US-1.1). */
    public record UboStructureRequest(
            @NotNull List<NodeInput> nodes,
            @NotNull List<EdgeInput> edges) {

        public record NodeInput(@NotBlank String key, @NotBlank String name,
                                @NotBlank String type, String country, Double confidence) {
        }

        public record EdgeInput(@NotBlank String parent, @NotBlank String child, double ownershipPct) {
        }
    }

    /**
     * Combined UBO read model returned by {@code GET /{id}/ubo/graph}: the resolved
     * {@link UboNode}s AND the persisted ownership {@link UboEdgeView}s, so the frontend can
     * render the ownership tree on load. Pure read model — the {@code GET /{id}/ubo} endpoint
     * that returns only the node list is preserved unchanged for back-compat.
     *
     * <p>It also states the threshold the {@code ubo} flags are classified against, for the
     * counterparty's own jurisdiction, so a reader never has to assume it: {@code uboThreshold} is
     * the FRACTION the maths compares effective ownership with (0.10), {@code uboThresholdPct} the
     * same value as the CDD pack states it (10.0), {@code uboThresholdSource} {@code CDD_TIERS}
     * (read from the active CDD_TIERS pack's {@code ubo_threshold_pct}) or {@code BUILT_IN} (config
     * unreachable or no usable value — 10% applied, and logged), and {@code jurisdiction} the
     * jurisdiction whose pack was asked. It is the threshold in force NOW.</p>
     *
     * <p>The stored {@code ubo} flags were classified when the structure was last resolved, which may
     * predate a change of the pack, so the graph ALSO states the threshold THOSE flags were classified
     * at, read back from the last {@code UBO_RESOLVED} event (which records it): {@code classifiedThreshold}
     * / {@code classifiedThresholdPct} / {@code classifiedThresholdSource} / {@code classifiedJurisdiction}
     * and {@code classifiedAt} (that resolve's time). {@code classificationBasis} says where they come from:
     * {@code RESOLVE_EVENT} (the last resolve recorded its threshold — a resolve stamped before the
     * pack-driven threshold recorded only the fraction, which is restated as the percentage with the source
     * left null), {@code RESOLVE_EVENT_NO_THRESHOLD} (the resolve recorded no threshold at all — the flags
     * may predate a threshold change; only the resolve time is stated), {@code NO_RESOLVE_EVENT} (nodes
     * exist but no resolve is on the trail) or
     * {@code NOT_RESOLVED} (no nodes). {@code thresholdChangedSinceResolve} is true when the percentage or
     * the jurisdiction in force now differs from the one the flags were classified at, false when they
     * agree, and null when the classification threshold is not stated; {@code classificationNote} says the
     * same in words. The flags themselves are never re-classified by a read.</p>
     *
     * <p>It also carries the resolution NARRATIVE of the last resolve and that narrative's own
     * provenance, read back from the {@code UBO_RESOLVED} event the resolve stamped (no column holds
     * them): {@code narrative} is the event's summary — the deterministic resolution template, or a
     * configured model's explanation of the same facts; {@code narrativeLlmDrafted} is that run's own
     * observation ({@code modelCall} on the event detail): {@code true} only when a model actually
     * drafted the text, {@code false} for the deterministic template, and {@code null} when the event
     * states no such flag (a resolve stamped before the flag was recorded) or there has been no
     * resolve — never inferred from configuration. {@code narrativeAt} is when it was stamped. The
     * ownership maths, UBO flags and the graph itself are authoritative and never model-touched.</p>
     */
    public record UboGraph(List<UboNode> nodes, List<UboEdgeView> edges,
                           double uboThreshold, double uboThresholdPct, String uboThresholdSource,
                           String jurisdiction,
                           String narrative, Boolean narrativeLlmDrafted, String narrativeAt,
                           Double classifiedThreshold, Double classifiedThresholdPct,
                           String classifiedThresholdSource, String classifiedJurisdiction,
                           String classifiedAt, String classificationBasis,
                           Boolean thresholdChangedSinceResolve, String classificationNote) {
    }

    /** A persisted directed ownership edge: {@code parentKey} owns {@code childKey} by {@code ownershipPct} (0..1). */
    public record UboEdgeView(String parentKey, String childKey, double ownershipPct) {
    }

    public record DispositionRequest(@NotBlank String disposition, String note) {
    }

    public record CloseRequest(@NotBlank String reason) {
    }

    // ---- hygiene RAG (deterministic read-only aggregation — no figures touched) ----

    public record HygieneCheck(String key, String state, String detail) {
    }

    public record HygieneResult(Long counterpartyId, String reference, String status,
                                List<HygieneCheck> checks) {
    }

    // ==================== Extended borrower profile (R4-D) ====================
    // One data record carries every profile field (read + write). Repeating child records are
    // List<Map<String,Object>> (the same shape the entity persists as JSON). Dates are ISO strings
    // (Jackson binds them to LocalDate). A full-object PUT: the frontend sends the loaded+edited
    // profile, the service overwrites all profile fields — so null/empty means intentionally empty.

    public record BorrowerProfileData(
            // constitution & registration
            LocalDate incorporationDate, LocalDate commencementDate, String registrationAuthority,
            String placeOfIncorporation, String ownershipType, String listingStatus, String stockExchange,
            String stockTicker, Double marketCap, Integer employeeCount, String tan, String iec,
            String udyamRegistration, String dunsNumber, String epfNumber, String esicNumber,
            String swiftBic, String regulatoryLicenceNo,
            // addresses & contact
            String phone, String email, String website, List<Map<String, Object>> addresses,
            // business profile
            String industryCodeType, String industryCode, String natureOfBusiness, String productsServices,
            Integer yearsInBusiness, String installedCapacity, Double capacityUtilisationPct, Double exportPct,
            List<String> keyCustomers, List<String> keySuppliers,
            // management & governance
            List<Map<String, Object>> keyPersons, String statutoryAuditorName, String auditorFirm,
            LocalDate auditorSince, boolean lastAuditQualified, String auditQualificationNote,
            // ownership & group
            List<Map<String, Object>> shareholding, List<Map<String, Object>> associates,
            // banking & credit
            String bankingArrangement, String leadBank, LocalDate dealingSince, String accountConductSummary,
            List<Map<String, Object>> existingFacilities, String bureauName, Integer bureauScore,
            LocalDate bureauReportDate, List<Map<String, Object>> externalRatings, String defaulterStatus,
            boolean willfulDefaulter, boolean crilcReported, String pendingLitigation, boolean statutoryDuesDefault,
            // compliance & regulatory
            String fatcaStatus, String crsStatus, String taxResidencyCountry, String msmeCategory,
            boolean prioritySector, String prioritySectorCategory, boolean relatedPartyLending,
            String customerRiskCategory) {
    }

    /** Per-tab completeness against the BORROWER_PROFILE_POLICY master. */
    public record TabCompleteness(String key, String label, boolean mandatory, boolean complete,
                                  int filled, int required, List<String> missing) {
    }

    /** Whole-profile completeness rollup + whether an incomplete MANDATORY tab blocks CDD sign-off. */
    public record ProfileCompleteness(double overallPct, boolean signOffBlocked, List<String> blockingTabs,
                                      String basis, List<TabCompleteness> tabs) {
    }

    /**
     * GET /profile read model — the data, the config-driven completeness view, and the RESOLVED
     * policy ({@code {tabs:[{key,label,fields:[{key,mandatory,hidden}]}]}}) so the screen can render
     * per policy: hide {@code hidden} fields and hard-require {@code mandatory} ones.
     */
    public record BorrowerProfileView(Long counterpartyId, String reference,
                                      BorrowerProfileData profile, ProfileCompleteness completeness,
                                      Map<String, Object> policy) {
    }
}
