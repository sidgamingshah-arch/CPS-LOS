package com.helix.decision.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Pulls authoritative figures from upstream services so approval routing uses
 * system-of-record data, never client-supplied values (PRD §8/§13 traceability).
 */
@Component
public class UpstreamClient {

    private static final Logger log = LoggerFactory.getLogger(UpstreamClient.class);

    private final RestClient config;
    private final RestClient counterparty;
    private final RestClient origination;
    private final RestClient risk;
    /**
     * BOUNDED origination client for the WITHDRAWN guard on route / decide ({@link #applicationStrict}):
     * connect 3 s / read 5 s by default. The route guard runs while the route lock is held, so an unbounded read
     * of a hung origination stalled every other route and committee vote until they failed ROUTING_BUSY.
     */
    private final RestClient originationStrict;
    /**
     * Tighter still for the withdrawn callback's re-read ({@link #applicationStrictForCallback}): connect 1 s /
     * read 3 s by default, so the callback answers inside origination's own wait with the mirror close included.
     */
    private final RestClient originationCallback;
    private final int guardConnectMs;
    private final int guardReadMs;
    private final int callbackConnectMs;
    private final int callbackReadMs;
    private final AuditService audit;

    public UpstreamClient(@Value("${helix.config-service.base-url}") String configUrl,
                          @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                          @Value("${helix.origination-service.base-url}") String originationUrl,
                          @Value("${helix.risk-service.base-url}") String riskUrl,
                          @Value("${helix.decision.lifecycle-sync.guard-connect-timeout-ms:3000}") int guardConnectMs,
                          @Value("${helix.decision.lifecycle-sync.guard-read-timeout-ms:5000}") int guardReadMs,
                          @Value("${helix.decision.lifecycle-sync.withdrawn-reread-connect-timeout-ms:1000}")
                          int callbackConnectMs,
                          @Value("${helix.decision.lifecycle-sync.withdrawn-reread-read-timeout-ms:3000}")
                          int callbackReadMs,
                          AuditService audit) {
        this.config = HelixRestClients.build("decision.config", configUrl);
        this.counterparty = HelixRestClients.build("decision.counterparty", counterpartyUrl);
        this.origination = HelixRestClients.build("decision.origination", originationUrl);
        HelixRestClients.Spec guard = HelixRestClients.named("decision.origination-guard")
                .legacyConnectMs("helix.decision.lifecycle-sync.guard-connect-timeout-ms", guardConnectMs)
                .legacyReadMs("helix.decision.lifecycle-sync.guard-read-timeout-ms", guardReadMs);
        HelixRestClients.Spec callback = HelixRestClients.named("decision.origination-withdrawn-reread")
                .legacyConnectMs("helix.decision.lifecycle-sync.withdrawn-reread-connect-timeout-ms", callbackConnectMs)
                .legacyReadMs("helix.decision.lifecycle-sync.withdrawn-reread-read-timeout-ms", callbackReadMs);
        HelixRestClients.Timeouts gt = guard.timeouts();
        HelixRestClients.Timeouts ct = callback.timeouts();
        this.originationStrict = guard.build(originationUrl);
        this.originationCallback = callback.build(originationUrl);
        this.guardConnectMs = (int) gt.connect().millis();
        this.guardReadMs = (int) gt.read().millis();
        this.callbackConnectMs = (int) ct.connect().millis();
        this.callbackReadMs = (int) ct.read().millis();
        this.risk = HelixRestClients.build("decision.risk", riskUrl);
        this.audit = audit;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RulePackDto(String code, int version, Map<String, Object> payload) {
    }

    /**
     * Origination's credit inputs. {@code spreadConfirmed} is origination's own flag (true only while the
     * latest spread version is maker-checker confirmed — a re-spread clears it, and a spread holding a
     * SIMULATED cell can never set it); {@code Boolean} so an upstream that omits it reads as NOT
     * confirmed rather than as a default {@code false} indistinguishable from a real answer.
     * {@code counterpartyRef} identifies the obligor for the DoA obligor aggregate.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CreditInputsDto(String applicationReference, String counterpartyName, String jurisdiction,
                                  String segment, String facilityType, double requestedAmount, String currency,
                                  int tenorMonths, Map<String, Double> ratios, Boolean spreadConfirmed,
                                  String counterpartyRef, String sector, String scheme) {
    }

    /** {@code createdAt} is when the rating was computed (ISO-8601), compared with the spread chain. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RatingDto(String finalGrade, String modelGrade, double pd, boolean overridden,
                            boolean escalated, boolean confirmed, String createdAt) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CapitalDto(double rwa, double capitalRequired, String exposureClass) {
    }

    /**
     * The pricing row risk-service's summary states. {@code id} / {@code createdAt} identify the row the figures came
     * from and {@code acceptedBy} / {@code acceptedAt} say whether a named person accepted it as the price of record
     * (D-L2); each is null when the upstream does not state it (an older risk-service), never invented.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PricingDto(double recommendedRate, double raroc, double hurdleRaroc, boolean belowHurdle,
                             Long id, String createdAt, String acceptedBy, String acceptedAt,
                             Map<String, Object> detail) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RiskSummaryDto(String applicationReference, RatingDto rating, CapitalDto capital, PricingDto pricing,
                                 Map<String, Object> ratingOfRecord) {
        /**
         * True when the rating of record is the bank's own rating system's grade (roadmap D1, EXTERNAL_OF_RECORD):
         * risk-service states the lane; an absent block (an older risk-service) reads as Helix's own lane.
         */
        public boolean externalLane() {
            return ratingOfRecord != null && "EXTERNAL".equals(String.valueOf(ratingOfRecord.get("lane")));
        }

        /** INTERNAL · EXTERNAL · EXTERNAL_OVERRIDE · FALLBACK_INTERNAL, as risk-service states it (null when absent). */
        public String ratingFlag() {
            return ratingOfRecord == null || ratingOfRecord.get("flag") == null ? null
                    : String.valueOf(ratingOfRecord.get("flag"));
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record FacilityViewDto(Long id, String reference, int ordinal, boolean primary, String facilityType,
                                  double amount, String currency, int tenorMonths, String purpose, Double indicativeRate,
                                  String rateType, String benchmarkCode, Double spreadBps,
                                  Integer resetFrequencyMonths,
                                  List<SublimitViewDto> sublimits, List<InterchangeabilityGroupViewDto> interchangeabilityGroups,
                                  double sublimitTotal, double sublimitHeadroom) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record SublimitViewDto(Long id, Long facilityId, int ordinal, String code, String productType,
                                  double amount, String currency, Integer tenorMonths, String purpose,
                                  String interchangeableGroup, boolean fungible) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record InterchangeabilityGroupViewDto(String groupKey, double combinedCap, String currency,
                                                 List<String> memberCodes, int memberCount) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CollateralViewDto(Long id, Long facilityId, String collateralType, String description,
                                    double marketValue, double haircut, double effectiveValue,
                                    String perfectionStatus, String valuationDate, String owner) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record DealEnvelopeDto(String applicationReference, String counterpartyName, String jurisdiction,
                                  String segment, Double totalProposedAmount, String currency, int tenorMonths,
                                  List<FacilityViewDto> facilities, List<CollateralViewDto> collaterals,
                                  double totalCollateralCover, Map<String, Double> latestFinancials,
                                  Map<String, Double> ratios,
                                  /** Multi-period spread financials (latest first) for the MULTI-YEAR trend
                                   *  section. Null/empty when the upstream is older or the spread has no
                                   *  periods — the section degrades gracefully. */
                                  List<PeriodFinancialsDto> periodFinancials,
                                  /** How origination computed totalProposedAmount (SINGLE_CURRENCY / FX_CONVERTED /
                                   *  FX_UNAVAILABLE) and, when it is null, why — the total is never a raw
                                   *  cross-currency sum and never a fabricated 0. */
                                  String totalProposedBasis, String totalProposedReason) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PeriodFinancialsDto(String label, String currency, Map<String, Double> values) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String jurisdiction,
                                  Map<String, Object> payload) {
    }

    /**
     * Looks up the current benchmark rate from the BENCHMARK master. Decimal (e.g.
     * 0.087 for EBLR), null when the benchmark is not present.
     */
    public Double benchmarkRate(String code) {
        if (code == null || code.isBlank()) return null;
        try {
            MasterRecordDto[] arr = config.get().uri("/api/masters/BENCHMARK").retrieve().body(MasterRecordDto[].class);
            if (arr == null) return null;
            for (MasterRecordDto m : arr) {
                if (!code.equalsIgnoreCase(m.recordKey())) continue;
                Object v = m.payload().get("currentRate");
                if (v instanceof Number n) return n.doubleValue();
                if (v instanceof String s) try { return Double.parseDouble(s); } catch (Exception ignored) { }
                return null;
            }
            return null;
        } catch (Exception e) {
            log.warn("BENCHMARK lookup failed for {} ({})", code, e.getMessage());
            return null;
        }
    }

    /**
     * Active master records of a type (e.g. CHECKLIST_MASTER) from config-service. FAIL-SOFT: any
     * failure logs and answers an empty list, so a caller cannot tell "config-service is down" from
     * "no record of this type exists". Callers for which that difference changes the outcome — an
     * empty template list that would be recorded as a finding about the configuration — use
     * {@link #mastersStrict(String)} instead.
     */
    public List<MasterRecordDto> masters(String type) {
        try {
            MasterRecordDto[] arr = config.get().uri("/api/masters/{t}", type).retrieve().body(MasterRecordDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            log.warn("config masters {} unavailable ({})", type, e.getMessage());
            return List.of();
        }
    }

    /**
     * Active master records of a type, FAIL-CLOSED: an unreachable or failing config-service is a
     * {@code 502 BAD_GATEWAY} naming config-service, never an empty list. An empty list from this
     * method therefore always means config-service answered and holds no record of the type.
     *
     * <p>Why both exist: {@link #masters(String)}'s empty answer during an outage reads, to a caller
     * that records what it found, as a statement about the configuration. CP seeding did exactly that
     * — it stamped CP_NO_TEMPLATE ("No CP_MASTER template declares a condition") for every facility
     * of a deal while config-service was merely down, a false finding in an append-only trail.</p>
     */
    public List<MasterRecordDto> mastersStrict(String type) {
        MasterRecordDto[] arr;
        try {
            arr = config.get().uri("/api/masters/{t}", type).retrieve().body(MasterRecordDto[].class);
        } catch (Exception e) {
            log.warn("config masters {} unavailable ({}) — failing closed", type, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "config-service unavailable for " + type + " masters: " + UpstreamErrors.reason(e));
        }
        return arr == null ? List.of() : List.of(arr);
    }

    /** A single active master record carrying its version (for pinning). */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterVersionDto(Long id, String masterType, String recordKey, int version,
                                   Map<String, Object> payload) {
    }

    /**
     * The active (jurisdiction-agnostic default) master record for a (type, key), including its
     * version so a consumer can pin it. Null when absent / config-service unreachable — the
     * caller falls back to a conservative built-in.
     */
    public MasterVersionDto masterActive(String type, String key) {
        try {
            return config.get().uri("/api/masters/{t}/{k}", type, key).retrieve().body(MasterVersionDto.class);
        } catch (Exception e) {
            log.warn("config master {}/{} unavailable ({})", type, key, e.getMessage());
            return null;
        }
    }

    /**
     * OPTIONAL, DEFAULT-OFF governance switch: whether MOE-security perfection must be COMPLETED
     * before a limit release for a flow. Read from the DOA_MATRIX pack's {@code perfectionRequired}
     * key. ABSENT (every seeded pack today) ⇒ {@code false} ⇒ behaviour byte-identical to before.
     * Never throws (doaMatrix already falls back to a built-in pack with no such key).
     */
    public boolean perfectionRequired(String jurisdiction) {
        if (jurisdiction == null || jurisdiction.isBlank()) return false;
        try {
            RulePackDto doa = doaMatrix(jurisdiction);
            Object v = doa == null ? null : doa.payload().get("perfectionRequired");
            return Boolean.TRUE.equals(v) || "true".equalsIgnoreCase(String.valueOf(v));
        } catch (Exception e) {
            log.warn("perfectionRequired lookup failed for {} ({}) — treating as OFF", jurisdiction, e.getMessage());
            return false;
        }
    }

    /**
     * The effective DOA_MATRIX for a jurisdiction, LENIENT: any failure answers the built-in
     * {@link #fallbackDoa() conservative fallback}. Kept for the callers that read the matrix for
     * something other than a credit decision or a facility amendment (the ICR country review, notings,
     * collections write-offs, the read-only ladder view, the perfection switch). Credit-decision
     * routing and amendments use {@link #doaMatrixStrict}: a missing pack is a governance gap, not an
     * outage, and neither may be decided under a matrix nobody signed.
     */
    public RulePackDto doaMatrix(String jurisdiction) {
        try {
            return config.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction)
                            .queryParam("type", "DOA_MATRIX").build())
                    .retrieve().body(RulePackDto.class);
        } catch (Exception e) {
            log.warn("config-service unreachable for DOA_MATRIX/{}; using the conservative FALLBACK ({})",
                    jurisdiction, e.getMessage());
            return fallbackDoa();
        }
    }

    /**
     * The effective DOA_MATRIX for a jurisdiction, STRICT — for credit-decision routing and facility
     * amendments, the two places a deal's sanctioned exposure is set.
     * <ul>
     *   <li>config-service's 404 ("No effective DOA_MATRIX rule pack for X") is a <b>409</b>: the
     *       jurisdiction has no governed delegated-authority matrix, so nothing can be routed under it.
     *       It used to be swallowed into the built-in fallback, which carried IN-RBI's thresholds — up to
     *       2.5x looser than AE-CBUAE's — and routed the deal as if a pack existed.</li>
     *   <li>any other failure (unreachable, 5xx, empty body) is a <b>502</b> naming config-service.</li>
     * </ul>
     */
    public RulePackDto doaMatrixStrict(String jurisdiction) {
        RulePackDto pack;
        try {
            pack = config.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction)
                            .queryParam("type", "DOA_MATRIX").build())
                    .retrieve().body(RulePackDto.class);
        } catch (HttpClientErrorException.NotFound nf) {
            throw ApiException.conflict("NO_GOVERNED_DOA: no effective DOA_MATRIX rule pack for jurisdiction '"
                    + jurisdiction + "' — there is no governed delegated-authority matrix to route under, so"
                    + " nothing is routed (author and dual-sign one in config-service)");
        } catch (Exception e) {
            log.warn("config-service unavailable for DOA_MATRIX/{} — failing closed ({})", jurisdiction, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service unavailable for the DOA_MATRIX of '"
                    + jurisdiction + "': " + UpstreamErrors.reason(e) + " — not routed under a fallback matrix");
        }
        if (pack == null || pack.payload() == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "config-service returned no DOA_MATRIX payload for '" + jurisdiction + "' — not routed");
        }
        return pack;
    }

    /** GROUP_GRADE method + params for a jurisdiction (D10). Fallback == the seeded default,
     *  so the derived group grade is deterministic even if config-service is unreachable. */
    public RulePackDto groupGradePolicy(String jurisdiction) {
        try {
            RulePackDto p = config.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction)
                            .queryParam("type", "GROUP_GRADE").build())
                    .retrieve().body(RulePackDto.class);
            return p != null ? p : fallbackGroupGrade();
        } catch (Exception e) {
            log.warn("config-service unreachable for GROUP_GRADE/{}; using fallback ({})", jurisdiction, e.getMessage());
            return fallbackGroupGrade();
        }
    }

    private RulePackDto fallbackGroupGrade() {
        return new RulePackDto("fallback_group_grade", 0, Map.of(
                "method", "EXPOSURE_WEIGHTED_NOTCH", "rounding", "HALF_UP_WORSE",
                "parent_support_notches", 0, "min_rated_members", 1));
    }

    public CreditInputsDto creditInputs(String reference) {
        try {
            return origination.get().uri("/api/applications/{ref}/credit-inputs", reference)
                    .retrieve().body(CreditInputsDto.class);
        } catch (Exception e) {
            throw readFailure("origination-service", "application " + reference, e);
        }
    }

    public DealEnvelopeDto envelope(String reference) {
        try {
            return origination.get().uri("/api/applications/{ref}/envelope", reference)
                    .retrieve().body(DealEnvelopeDto.class);
        } catch (Exception e) {
            throw readFailure("origination-service", "application " + reference, e);
        }
    }

    /** H.1: origination's eligibility verdict (read-only, evaluated afresh). 404 passes through, else 502. */
    @SuppressWarnings("unchecked")
    public Map<String, Object> eligibilityVerdict(String reference) {
        try {
            Map<String, Object> v = origination.get().uri("/api/applications/{ref}/eligibility/verdict", reference)
                    .retrieve().body(Map.class);
            if (v == null) throw new IllegalStateException("empty eligibility verdict");
            return v;
        } catch (Exception e) {
            throw readFailure("origination-service", "the eligibility verdict of " + reference, e);
        }
    }

    // ---- module step 4: verbatim JSON reads for the CPS figures package (values never retyped) ----

    /** The deal envelope as the upstream wrote it. 404 passes through; any other failure is a 502. */
    public com.fasterxml.jackson.databind.JsonNode envelopeJson(String reference) {
        try {
            return origination.get().uri("/api/applications/{ref}/envelope", reference)
                    .retrieve().body(com.fasterxml.jackson.databind.JsonNode.class);
        } catch (Exception e) {
            throw readFailure("origination-service", "application " + reference, e);
        }
    }

    /** The risk summary (rating / capital / pricing) as risk-service wrote it; 404 passes through, else 502. */
    public com.fasterxml.jackson.databind.JsonNode riskSummaryJson(String reference) {
        try {
            return risk.get().uri("/api/risk/{ref}", reference)
                    .retrieve().body(com.fasterxml.jackson.databind.JsonNode.class);
        } catch (Exception e) {
            throw readFailure("risk-service", "risk summary for " + reference, e);
        }
    }

    /** The spread version chain (versionNo, confirmed, confirmedBy, confirmedAt, source); 404 passes through, else 502. */
    public com.fasterxml.jackson.databind.JsonNode spreadVersionsJson(String reference) {
        try {
            return origination.get().uri("/api/applications/{ref}/spread/versions", reference)
                    .retrieve().body(com.fasterxml.jackson.databind.JsonNode.class);
        } catch (Exception e) {
            throw readFailure("origination-service", "application " + reference, e);
        }
    }

    /**
     * A risk-service read that keeps the HTTP status (U1 lane b, the renewal figures sections): {@code status} 200
     * with the body verbatim, the upstream's own status with its reason ({@link UpstreamErrors#reason}) for any other
     * answer, or -1 when risk-service did not answer. Never throws: each caller states the gap as NOT_STATED.
     */
    public record StatusRead(int status, com.fasterxml.jackson.databind.JsonNode body, String reason) {
        public boolean ok() {
            return status == 200 && body != null && !body.isNull();
        }
    }

    public StatusRead riskRead(String uri, Object... vars) {
        try {
            com.fasterxml.jackson.databind.JsonNode b = risk.get().uri(uri, vars).retrieve()
                    .body(com.fasterxml.jackson.databind.JsonNode.class);
            return new StatusRead(200, b, b == null || b.isNull() ? "risk-service answered with no body" : null);
        } catch (Exception e) {
            return new StatusRead(status(e), null, UpstreamErrors.reason("risk-service", e));
        }
    }

    public RiskSummaryDto riskSummary(String reference) {
        try {
            return risk.get().uri("/api/risk/{ref}", reference).retrieve().body(RiskSummaryDto.class);
        } catch (Exception e) {
            throw readFailure("risk-service", "risk summary for " + reference, e);
        }
    }

    /** Theme T3: one pricing concession (risk-service {@code PricingException}) as the Sharia pins read it. */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record ConcessionDto(Long id, String status, Double proposedRate, String decidedAt) {
    }

    /**
     * Theme T3: the deal's pricing concessions, read STRICTLY ({@code GET /api/risk/{ref}/pricing/exception}): an
     * outage is the 502 naming it, never "no concession" (a Sharia pin is never read as unmoved on doubt).
     */
    public List<ConcessionDto> pricingConcessions(String reference) {
        try {
            ConcessionDto[] out = risk.get().uri("/api/risk/{ref}/pricing/exception", reference).retrieve()
                    .body(ConcessionDto[].class);
            return out == null ? List.of() : List.of(out);
        } catch (Exception e) {
            throw readFailure("risk-service", "pricing concessions for " + reference, e);
        }
    }

    /** Theme T6: one confirmed Islamic contract term of record (today a Musharaka's profit-sharing ratio). */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record IslamicTermDto(Long id, Long facilityId, String facilityRef, String contract, String termKey,
                                 java.math.BigDecimal bankShare, java.math.BigDecimal customerShare,
                                 Long sourceDocumentId, String sourceSha256, String confirmedBy, String confirmedAt) {
    }

    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record IslamicTermsDto(String applicationReference, List<IslamicTermDto> termsOfRecord) {
    }

    /**
     * Theme T6: the deal's confirmed Islamic contract terms of record, read STRICTLY
     * ({@code GET /api/applications/{ref}/islamic-terms}): an outage is the 502 naming it, never "no term" (a Sharia pin
     * is never read as unmoved on doubt).
     */
    public List<IslamicTermDto> islamicTerms(String reference) {
        try {
            IslamicTermsDto out = origination.get().uri("/api/applications/{ref}/islamic-terms", reference).retrieve()
                    .body(IslamicTermsDto.class);
            return out == null || out.termsOfRecord() == null ? List.of() : out.termsOfRecord();
        } catch (Exception e) {
            throw readFailure("origination-service", "Islamic contract terms for " + reference, e);
        }
    }

    /** U4c: one guarantee cover of record (a CONFIRMED cover on a facility still on the deal, amount and currency as is). */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record GuaranteeCoverDto(Long id, Long facilityId, String facilityRef, String schemeCode, Integer schemeVersion,
                                    java.math.BigDecimal amount, String currency, String excludedReason) {
    }

    /** U4c: a confirmed cover origination no longer counts (its facility moved or was removed), with its reason. */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record ExcludedCoverDto(Long id, Long facilityId, String facilityRef, String schemeCode, Integer schemeVersion,
                                   String reason, String detail) {
    }

    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record GuaranteeCoversDto(String applicationReference, List<GuaranteeCoverDto> coversOfRecord,
                                     List<ExcludedCoverDto> excluded) {
    }

    /**
     * U4c: the deal's guarantee covers of record, read STRICTLY (an outage is 502, never "no cover"), only when a
     * PERCENT_OF_COVER charge schedule is in force.
     */
    public List<GuaranteeCoverDto> guaranteeCovers(String reference) {
        try {
            GuaranteeCoversDto out = origination.get().uri("/api/applications/{ref}/guarantee-covers", reference)
                    .retrieve().body(GuaranteeCoversDto.class);
            if (out == null) throw new IllegalStateException("an empty answer");
            // Covers of record first; an excluded cover is returned with no amount and its reason, so a fee schedule
            // naming its scheme shows a NOT_STATED line rather than silently dropping the fee.
            List<GuaranteeCoverDto> all = new java.util.ArrayList<>();
            if (out.coversOfRecord() != null) {
                for (GuaranteeCoverDto c : out.coversOfRecord()) {
                    all.add(new GuaranteeCoverDto(c.id(), c.facilityId(), c.facilityRef(), c.schemeCode(),
                            c.schemeVersion(), c.amount(), c.currency(), null));
                }
            }
            if (out.excluded() != null) {
                for (ExcludedCoverDto x : out.excluded()) {
                    all.add(new GuaranteeCoverDto(x.id(), x.facilityId(), x.facilityRef(), x.schemeCode(),
                            x.schemeVersion(), null, null,
                            (x.reason() == null ? "EXCLUDED" : x.reason()) + (x.detail() == null ? "" : ": " + x.detail())));
                }
            }
            return all;
        } catch (Exception e) {
            throw readFailure("origination-service", "guarantee covers for " + reference, e);
        }
    }

    public RiskSummaryDto riskSummaryOrNull(String reference) {
        try {
            return risk.get().uri("/api/risk/{ref}", reference).retrieve().body(RiskSummaryDto.class);
        } catch (Exception e) {
            log.warn("risk-service summary unavailable for {} ({})", reference, e.getMessage());
            return null;
        }
    }

    public DealEnvelopeDto envelopeOrNull(String reference) {
        try {
            return origination.get().uri("/api/applications/{ref}/envelope", reference)
                    .retrieve().body(DealEnvelopeDto.class);
        } catch (Exception e) {
            log.warn("origination-service envelope unavailable for {} ({})", reference, e.getMessage());
            return null;
        }
    }

    /**
     * Best-effort syndication agency allocation on drawdown release. If the deal is
     * a syndication, the agent allocates the funded draw pro-rata across lenders.
     * Idempotent on {@code drawdownRef}, so this never double-counts.
     *
     * <p>Outcomes:
     * <ul>
     *   <li>200 — allocated (or reused an existing allocation): silent success.</li>
     *   <li>400/404 — not a syndication deal: legitimate skip, logged at DEBUG, no audit.</li>
     *   <li>Anything else (5xx, network, 4xx other than the two above) — origination
     *       briefly broken on a deal that <em>is</em> a syndication: we log a WARN and
     *       stamp a {@code SYNDICATION_ALLOCATION_SKIPPED} audit event so the agency
     *       desk has a discoverable trail and can re-trigger via {@code /allocate}.</li>
     * </ul>
     * The release path itself is never blocked: the limit booking has already succeeded
     * and the agency reconciliation is a downstream concern, not a money-movement.</p>
     */
    public void allocateSyndicationOrSkip(String reference, String drawdownRef, double amount,
                                          String currency, String actor) {
        try {
            origination.post().uri("/api/syndication/{ref}/allocate", reference)
                    .header("X-Actor", actor == null ? "agency.desk" : actor)
                    .body(Map.of("drawdownRef", drawdownRef, "amount", amount,
                            "currency", currency == null ? "" : currency))
                    .retrieve().toBodilessEntity();
        } catch (HttpClientErrorException.BadRequest | HttpClientErrorException.NotFound expected) {
            // Not a syndication deal — the standalone /allocate endpoint rejects
            // with 400/404 in that case. Truly silent skip; no audit.
            log.debug("syndication allocate skipped for {} draw {} (not a syndication: {})",
                    reference, drawdownRef, expected.getMessage());
        } catch (Exception e) {
            // Origination is reachable-but-broken, or the deal IS a syndication and
            // something further down threw. Surface it.
            log.warn("syndication allocate FAILED for {} draw {} — agency desk must re-trigger ({})",
                    reference, drawdownRef, e.getMessage());
            String why = UpstreamErrors.reason("origination-service", e);
            Map<String, Object> details = new LinkedHashMap<>();
            details.put("drawdownRef", drawdownRef);
            details.put("amount", amount);
            details.put("currency", currency == null ? "" : currency);
            details.put("error", why);
            try {
                audit.engine("SYNDICATION_ALLOCATION_SKIPPED", "Application", reference,
                        "Syndication allocation failed on release of " + drawdownRef
                                + " — agency desk must re-trigger /allocate (" + why + ")",
                        details);
            } catch (Exception auditErr) {
                log.warn("could not stamp SYNDICATION_ALLOCATION_SKIPPED audit ({})", auditErr.getMessage());
            }
        }
    }

    /**
     * Best-effort syndication allocation reversal when a released drawdown is
     * reversed. Same outcome semantics as {@link #allocateSyndicationOrSkip}:
     * 400/404 (not a syndication) is a silent skip; any other failure is WARN +
     * audited so the agency desk can re-trigger.
     */
    public void reverseSyndicationOrSkip(String reference, String drawdownRef, String actor) {
        try {
            origination.post().uri("/api/syndication/{ref}/allocations/reverse", reference)
                    .header("X-Actor", actor == null ? "agency.desk" : actor)
                    .body(Map.of("drawdownRef", drawdownRef))
                    .retrieve().toBodilessEntity();
        } catch (HttpClientErrorException.BadRequest | HttpClientErrorException.NotFound expected) {
            log.debug("syndication reverse skipped for {} draw {} (not a syndication: {})",
                    reference, drawdownRef, expected.getMessage());
        } catch (Exception e) {
            log.warn("syndication reverse FAILED for {} draw {} — agency desk must re-trigger ({})",
                    reference, drawdownRef, e.getMessage());
            String why = UpstreamErrors.reason("origination-service", e);
            Map<String, Object> details = new LinkedHashMap<>();
            details.put("drawdownRef", drawdownRef);
            details.put("error", why);
            try {
                audit.engine("SYNDICATION_REVERSAL_SKIPPED", "Application", reference,
                        "Syndication allocation reversal failed for " + drawdownRef
                                + " — agency desk must re-trigger (" + why + ")",
                        details);
            } catch (Exception auditErr) {
                log.warn("could not stamp SYNDICATION_REVERSAL_SKIPPED audit ({})", auditErr.getMessage());
            }
        }
    }

    /**
     * Applies an APPROVED facility amendment on the origination record. Throws on
     * failure — the amendment approval must not complete half-applied. Absolute
     * target values make a retry a no-op upstream.
     */
    public void applyFacilityAmendment(String reference, String facilityRef, Double newAmount,
                                       Integer newTenorMonths, String amendmentRef, String actor) {
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            if (newAmount != null) body.put("newAmount", newAmount);
            if (newTenorMonths != null) body.put("newTenorMonths", newTenorMonths);
            body.put("amendmentRef", amendmentRef);
            origination.post().uri("/api/applications/{ref}/facilities/{fac}/amend", reference, facilityRef)
                    .header("X-Actor", actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
        } catch (Exception e) {
            if (status(e) == 404) throw readFailure("origination-service",
                    "facility " + facilityRef + " on application " + reference, e);
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "origination-service could not apply the amendment: " + UpstreamErrors.reason(e));
        }
    }

    /**
     * The refusal for a failed read of an application-scoped upstream. A plain 404 from a REACHABLE upstream
     * is a 404 naming what it does not hold — {@code "origination-service has no application HLX-…"} (with the
     * upstream's own message when it says more than that) — never "unavailable": the service answered. A 5xx,
     * any other status, a connection failure or an unreadable answer stays {@code 502 "<service> unavailable:
     * <reason>"}.
     */
    static ApiException readFailure(String service, String subject, Exception e) {
        if (status(e) == 404) {
            String said = UpstreamErrors.refusal(service, (RestClientResponseException) e).message();
            String plain = said == null ? "" : said.toLowerCase(java.util.Locale.ROOT).replaceAll("[^a-z0-9]", "");
            String what = subject.toLowerCase(java.util.Locale.ROOT).replaceAll("[^a-z0-9]", "");
            boolean restates = plain.isEmpty() || plain.equals("no" + what) || plain.equals(what + "notfound");
            return ApiException.notFound(service + " has no " + subject + (restates ? "" : " — " + said));
        }
        return new ApiException(HttpStatus.BAD_GATEWAY, service + " unavailable: " + UpstreamErrors.reason(service, e));
    }

    /** The HTTP status an upstream answered with, or -1 when it did not answer (unreachable, unreadable). */
    private static int status(Exception e) {
        return e instanceof RestClientResponseException r ? r.getStatusCode().value() : -1;
    }

    // ---- group / counterparty / per-counterparty applications lookup ----

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CounterpartyGroupDto(Long id, String reference, String name, String groupRmId,
                                       String country, boolean multiCountry) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record GroupMemberDto(String reference, String name, String recordType,
                                 String segment, String rm) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record GroupExposureDto(CounterpartyGroupDto group, int memberCount, int obligorCount,
                                   List<GroupMemberDto> members, Map<String, Object> riskFlags) {
    }

    /**
     * One loan application as origination answers it. {@code statusBasis} / {@code statusDecisionId} /
     * {@code statusAttributedTo} are origination's own record of who / what last moved the status
     * (LIFECYCLE-PLAN §2.1: ORIGINATION | LIFECYCLE | ADMIN_PATCH, null on a legacy row); the withdrawn
     * endpoint (§4.3) closes the approval row on behalf of {@code statusAttributedTo}.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record LoanApplicationRefDto(String reference, String counterpartyRef,
                                        String counterpartyName, String status,
                                        String createdAt, Double requestedAmount, String currency,
                                        String statusBasis, Long statusDecisionId, String statusAttributedTo,
                                        String branchCode) {
    }

    /**
     * STRICT read of one application ({@code GET /api/applications/{ref}}), for the lifecycle guards
     * (LIFECYCLE-PLAN §4.2 / §4.3): a 404 is a 404 naming the application, anything else that is not an
     * answer is a 502 — never a default status. Must be called outside any transaction. BOUNDED (connect 3 s /
     * read 5 s by default): a hung origination is a 502, never a hang under the route lock.
     */
    public LoanApplicationRefDto applicationStrict(String reference) {
        return applicationStrict(originationStrict, reference, guardConnectMs, guardReadMs);
    }

    /**
     * {@link #applicationStrict} for the withdrawn callback (LIFECYCLE-PLAN §4.3), on the tighter
     * {@link #originationCallback} bound (connect 1 s / read 3 s by default): origination waits on this callback,
     * so its re-read plus the approval-row close must answer inside that wait.
     */
    public LoanApplicationRefDto applicationStrictForCallback(String reference) {
        return applicationStrict(originationCallback, reference, callbackConnectMs, callbackReadMs);
    }

    private static LoanApplicationRefDto applicationStrict(RestClient client, String reference, int connectMs,
                                                           int readMs) {
        LoanApplicationRefDto app;
        try {
            app = client.get().uri("/api/applications/{ref}", reference)
                    .retrieve().body(LoanApplicationRefDto.class);
        } catch (Exception e) {
            String timedOut = ApplicationLifecycleClient.timeoutReason(e, connectMs, readMs);
            if (timedOut != null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service unavailable: it " + timedOut
                        + " reading application " + reference);
            }
            throw readFailure("origination-service", "application " + reference, e);
        }
        if (app == null || app.status() == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service unavailable: it answered application "
                    + reference + " with no status");
        }
        return app;
    }

    public CounterpartyGroupDto groupByReference(String groupReference) {
        try {
            return counterparty.get().uri("/api/initiation/groups/by-reference/{r}", groupReference)
                    .retrieve().body(CounterpartyGroupDto.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No group: " + groupReference);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "counterparty-service unavailable for group " + groupReference + ": " + UpstreamErrors.reason(e));
        }
    }

    public CounterpartyGroupDto groupByIdOrNull(Long groupId) {
        if (groupId == null) return null;
        try {
            return counterparty.get().uri("/api/initiation/groups/{id}", groupId)
                    .retrieve().body(CounterpartyGroupDto.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return null;       // 404 = group no longer exists; treat as untagged
        } catch (Exception e) {
            log.warn("counterparty-service group lookup unavailable for id={} ({})", groupId, e.getMessage());
            return null;
        }
    }

    public GroupExposureDto groupExposure(String groupReference) {
        try {
            return counterparty.get()
                    .uri("/api/initiation/groups/by-reference/{r}/exposure", groupReference)
                    .retrieve().body(GroupExposureDto.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No group: " + groupReference);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "counterparty-service group exposure unavailable: " + UpstreamErrors.reason(e));
        }
    }

    public List<LoanApplicationRefDto> applicationsForCounterparty(String counterpartyRef) {
        try {
            LoanApplicationRefDto[] arr = origination.get()
                    .uri("/api/applications/by-counterparty/{r}", counterpartyRef)
                    .retrieve().body(LoanApplicationRefDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return List.of();   // 404 = no apps for this counterparty; not an outage
        } catch (Exception e) {
            // Transient / upstream failure — surface to the caller so a 0-app rollup
            // can't be mistaken for a real "no applications" answer.
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for applications-by-counterparty "
                            + counterpartyRef + ": " + UpstreamErrors.reason(e));
        }
    }

    /**
     * The comparable attributes of one loan application, as origination-service's own
     * {@code LoanApplication} row carries them. This is the DEAL INDEX used by precedent
     * retrieval: {@code sector}, {@code facilityType}, {@code jurisdiction} and
     * {@code counterpartyRef} are not columns on decision-service's {@code credit_decisions}
     * table, and fetching them per candidate would be one HTTP round-trip per historical
     * decision in the book.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record ApplicationIndexDto(String reference, Long counterpartyId, String counterpartyRef,
                                      String counterpartyName, String jurisdiction, String segment,
                                      String sector, String facilityType, double requestedAmount,
                                      String currency, int tenorMonths, String status) {
    }

    /**
     * Every application origination-service holds, as a comparable-attribute index.
     *
     * <p>One call for the whole candidate pool — see {@link ApplicationIndexDto}. A failure is
     * surfaced as {@code BAD_GATEWAY} and never degraded to an empty index: an empty index would
     * make every historical decision unreadable, which precedent retrieval would then report as
     * "no comparable precedent" — an upstream outage dressed up as a finding about the book.
     */
    public List<ApplicationIndexDto> applicationIndex() {
        try {
            ApplicationIndexDto[] arr = origination.get().uri("/api/applications")
                    .retrieve().body(ApplicationIndexDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for the application index: " + UpstreamErrors.reason(e));
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CounterpartyDto(Long id, String reference, String legalName, String segment,
                                  String sector, String country, String industry, String subIndustry,
                                  String businessSegment, String borrowerType, String recordType,
                                  String lifecycleStatus, String rmId, Long groupId, String externalId,
                                  String createdAt) {
    }

    public CounterpartyDto counterpartyByReference(String reference) {
        try {
            return counterparty.get().uri("/api/counterparties/by-reference/{r}", reference)
                    .retrieve().body(CounterpartyDto.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No counterparty: " + reference);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "counterparty-service unavailable for " + reference + ": " + UpstreamErrors.reason(e));
        }
    }

    /**
     * Read model of the extended borrower profile (R4-D) as exposed by
     * {@code counterparty-service GET /api/counterparties/by-reference/{ref}/profile}. Only the
     * {@code profile} map is consumed here (descriptive master data); {@code completeness} is kept as an
     * opaque map so the shape stays forward-compatible.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record BorrowerProfileViewDto(Long counterpartyId, String reference,
                                         Map<String, Object> profile, Map<String, Object> completeness) {
    }

    /**
     * Best-effort resolution of a deal's counterparty reference from origination
     * ({@code GET /api/applications/{ref}} carries {@code counterpartyRef}). Returns null on any
     * failure or when the application has no single counterparty ref. NEVER throws.
     */
    public String counterpartyRefForApplication(String reference) {
        if (reference == null || reference.isBlank()) return null;
        try {
            LoanApplicationRefDto app = origination.get().uri("/api/applications/{ref}", reference)
                    .retrieve().body(LoanApplicationRefDto.class);
            return app == null ? null : app.counterpartyRef();
        } catch (Exception e) {
            log.warn("origination application lookup unavailable for {} ({})", reference, e.getMessage());
            return null;
        }
    }

    /**
     * Best-effort extended borrower profile for a counterparty reference. Returns the {@code profile}
     * map (descriptive master data), or null on any failure / when absent — NEVER throws. This data is
     * strictly DESCRIPTIVE: it must never become or alter an authoritative figure (grade / PD / pricing
     * / capital).
     */
    public Map<String, Object> borrowerProfileByCounterpartyRef(String counterpartyRef) {
        if (counterpartyRef == null || counterpartyRef.isBlank()) return null;
        try {
            BorrowerProfileViewDto v = counterparty.get()
                    .uri("/api/counterparties/by-reference/{r}/profile", counterpartyRef)
                    .retrieve().body(BorrowerProfileViewDto.class);
            return v == null ? null : v.profile();
        } catch (Exception e) {
            log.warn("counterparty-service borrower profile unavailable for {} ({})", counterpartyRef, e.getMessage());
            return null;
        }
    }

    /**
     * Convenience: resolve the deal's counterparty reference then fetch its extended borrower profile.
     * Fully fallback-safe — null when the reference can't be resolved (group / ad-hoc proposal), when
     * counterparty-service is unreachable, or when no profile is on file. NEVER throws.
     */
    public Map<String, Object> borrowerProfileForApplication(String reference) {
        String cpRef = counterpartyRefForApplication(reference);
        return cpRef == null ? null : borrowerProfileByCounterpartyRef(cpRef);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record AuditEventDto(Long id, String actor, String actorType, String eventType,
                                String subjectType, String subjectId, String summary,
                                String occurredAt) {
    }

    /** Audit history for any subject; used by CPT to detect missing call reports / RM changes. */
    public List<AuditEventDto> auditFor(RestClient client, String type, String id) {
        try {
            AuditEventDto[] arr = client.get()
                    .uri(uri -> uri.path("/api/audit/subject").queryParam("type", type).queryParam("id", id).build())
                    .retrieve().body(AuditEventDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            log.warn("audit lookup unavailable for {}/{} ({})", type, id, e.getMessage());
            return List.of();
        }
    }

    /** Counterparty-service audit (RM ownership history etc.). */
    public List<AuditEventDto> counterpartyAudit(String type, String id) {
        return auditFor(counterparty, type, id);
    }

    /**
     * The outage fallback of the LENIENT {@link #doaMatrix} (never of {@link #doaMatrixStrict}). It must be
     * at least as conservative as EVERY seeded pack, tier by tier: it used to carry IN-RBI's thresholds
     * (50M / 250M / 1bn), so during a config outage an AE-CBUAE matter of 200M — a committee under its
     * own pack (20M / 100M / 500M) — routed to one credit officer. The thresholds are now the MINIMUM per
     * tier across the seeded packs, and the payload says it is a fallback ({@code fallback: true}), so a
     * consumer can label what it routed under.
     */
    private RulePackDto fallbackDoa() {
        Map<String, Object> payload = Map.of(
                "levels", List.of(
                        Map.of("max_amount", 20_000_000d, "min_grade", "BBB", "authority", "RM_HEAD"),
                        Map.of("max_amount", 100_000_000d, "min_grade", "BB", "authority", "CREDIT_OFFICER"),
                        Map.of("max_amount", 500_000_000d, "min_grade", "B", "authority", "CREDIT_COMMITTEE"),
                        Map.of("max_amount", Double.MAX_VALUE, "min_grade", "D", "authority", "BOARD_COMMITTEE")),
                "deviation_escalates_one_level", true,
                "below_hurdle_requires_escalation", true,
                "fallback", true,
                "note", "FALLBACK: config-service unreachable — the minimum threshold per tier across the seeded"
                        + " DOA_MATRIX packs; not a governed pack");
        return new RulePackDto("fallback_doa_matrix", 0, payload);
    }

    /**
     * Theme T: whether origination's deal structure carries the "Islamic window" flag. Fail-soft (null when it cannot be
     * read or states none): the Sharia verdict quotes it as a NOTE only, it never triggers or satisfies the gate.
     */
    public Boolean dealStructureIslamicOrNull(String reference) {
        try {
            com.fasterxml.jackson.databind.JsonNode n = origination.get()
                    .uri("/api/applications/{ref}/structure", reference)
                    .retrieve().body(com.fasterxml.jackson.databind.JsonNode.class);
            if (n == null) return null;
            com.fasterxml.jackson.databind.JsonNode v = n.has("structure") ? n.path("structure").path("islamic")
                    : n.path("islamic");
            return v.isBoolean() ? v.asBoolean() : null;
        } catch (Exception e) {
            log.debug("deal structure unavailable for {} ({})", reference, e.getMessage());
            return null;
        }
    }
}
