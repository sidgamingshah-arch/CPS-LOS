package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.CreditInputsDto;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/** Fetches the credit-inputs snapshot (terms + confirmed spread) from origination-service. */
@Component
public class OriginationClient {

    private final RestClient client;

    /**
     * A SECOND, timeout-bounded client used only by the R2-A reads below.
     *
     * <p>Why not simply put the timeouts on {@link #client}: that one serves the rating, capital
     * and pricing path, and changing its failure behaviour is a change to those. The new reads,
     * however, fan out PER GROUP MEMBER inside a {@code @Transactional} method holding the ONLY
     * connection of a {@code maximum-pool-size: 1} SQLite pool, so a black-holed origination-service
     * (SYN dropped rather than refused) must fail fast rather than park that connection and queue
     * every other risk-service request behind it. Same reasoning, and the same numbers, as
     * {@code PortfolioReadClient}.</p>
     */
    private final RestClient boundedClient;

    public OriginationClient(@Value("${helix.origination-service.base-url}") String baseUrl) {
        this.client = HelixRestClients.build("risk.origination", baseUrl);
        this.boundedClient = HelixRestClients.named("risk.origination-bounded").urlConnection()
                .defaults(java.time.Duration.ofSeconds(2), java.time.Duration.ofSeconds(5))
                .build(baseUrl);
    }

    public CreditInputsDto creditInputs(String applicationReference) {
        try {
            CreditInputsDto inputs = client.get()
                    .uri("/api/applications/{ref}/credit-inputs", applicationReference)
                    .retrieve()
                    .body(CreditInputsDto.class);
            if (inputs == null) {
                throw ApiException.notFound("No credit inputs for " + applicationReference);
            }
            return inputs;
        } catch (ApiException e) {
            throw e;
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            // A 404 from origination means THE DEAL DOES NOT EXIST — it is not an outage, and
            // reporting it as BAD_GATEWAY told the caller the opposite: that the reference was fine
            // and the upstream was down. A typo and a service failure then look identical, and the
            // caller retries a request that can never succeed. Distinguishing them is the same rule
            // `PortfolioReadClient` already follows (404 -> NOT_APPLICABLE, anything else ->
            // UNAVAILABLE).
            throw ApiException.notFound("No application " + applicationReference
                    + " in origination-service");
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable: " + UpstreamErrors.reason(e));
        }
    }

    // ================================================================ R2-A reads

    /**
     * One spread period as the rolling-TTM window reads it. {@code annualisedValues} is
     * origination-service's OWN annualised map — the one the ratios that feed rating and pricing
     * were computed on — and the TTM scales it rather than re-deriving annualisation of its own.
     * Every numeric field is boxed: {@code periodMonths} is genuinely null on a spread recorded
     * before period length was captured, and reading that as 12 would turn "the spread does not
     * say" into "it was a full year", which is a stronger claim than the data supports.
     */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record SpreadPeriodDto(String label, String currency, String periodStart, String periodEnd,
                                  Integer periodMonths, Boolean stub,
                                  Double annualisationFactor, String annualisationBasis,
                                  java.util.Map<String, Double> annualisedValues) {
    }

    /** origination-service's {@code SpreadAnalysis}, narrowed to the fields the TTM window needs. */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record SpreadAnalysisDto(String applicationReference, boolean spreadConfirmed,
                                    java.util.List<SpreadPeriodDto> periods,
                                    String presentationCurrency, boolean currencyConsistent) {
    }

    /**
     * The deal's spread analysis, periods newest-first as origination orders them (ordinal 0 is the
     * latest). A 404 means the deal does not exist — distinguished from an outage for the same
     * reason {@link #creditInputs(String)} distinguishes them: a typo and a service failure must
     * not look identical to the caller.
     */
    public SpreadAnalysisDto spreadAnalysis(String applicationReference) {
        try {
            SpreadAnalysisDto dto = boundedClient.get()
                    .uri("/api/applications/{ref}/analysis", applicationReference)
                    .retrieve()
                    .body(SpreadAnalysisDto.class);
            if (dto == null) {
                throw ApiException.notFound("No spread analysis for " + applicationReference);
            }
            return dto;
        } catch (ApiException e) {
            throw e;
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No application " + applicationReference + " in origination-service");
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable: " + UpstreamErrors.reason(e));
        }
    }

    /** One application of a counterparty — enough to pick which deal carries its confirmed spread. */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record ApplicationRefDto(String reference, String counterpartyRef, String counterpartyName,
                                    String status, boolean spreadConfirmed) {
    }

    /**
     * Every application booked against a counterparty reference.
     *
     * <p>A 404 is an empty list (that counterparty simply has no deals — not an outage). Anything
     * else THROWS: a group consolidation that quietly treated an upstream failure as "this member
     * has no financials" would exclude a healthy sibling and still label the result CONSOLIDATED,
     * which is the precise failure mode the consolidation path refuses.</p>
     */
    public java.util.List<ApplicationRefDto> applicationsForCounterparty(String counterpartyRef) {
        try {
            ApplicationRefDto[] arr = boundedClient.get()
                    .uri("/api/applications/by-counterparty/{r}", counterpartyRef)
                    .retrieve()
                    .body(ApplicationRefDto[].class);
            return arr == null ? java.util.List.of() : java.util.List.of(arr);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return java.util.List.of();
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for counterparty " + counterpartyRef + ": " + UpstreamErrors.reason(e));
        }
    }

    /**
     * One of the deal's documents as origination holds it — enough for risk-service to decide whether
     * to send its text to the Auto-scoring module (module step 3a). {@code extractedText} is
     * origination's own extraction (at most 40,000 characters; no page breaks today).
     */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record DealDocumentDto(Long id, String fileName, String classifiedType, String extractedText,
                                  Boolean ocrUsed, Integer pageCount, String sha256, Long storedDocId,
                                  Boolean verified, Boolean needsReview) {
    }

    /**
     * The deal's documents (GET /api/applications/{ref}/documents), on the bounded client. An outage is
     * a 502 the caller records as the built-in fallback's reason; it is never read as "no documents".
     */
    public java.util.List<DealDocumentDto> documents(String applicationReference) {
        try {
            DealDocumentDto[] arr = boundedClient.get()
                    .uri("/api/applications/{ref}/documents", applicationReference)
                    .retrieve()
                    .body(DealDocumentDto[].class);
            return arr == null ? java.util.List.of() : java.util.List.of(arr);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No application " + applicationReference + " in origination-service");
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for the documents of " + applicationReference + ": "
                            + UpstreamErrors.reason(e));
        }
    }

    /** origination-service's {@code SpreadOfRecord} (GET /api/applications/{ref}/spread-of-record). */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record SpreadOfRecordDto(String applicationReference, String jurisdiction, String segment, String sector,
                                    String currency, String status, boolean spreadConfirmed,
                                    Integer latestVersionNo, String latestVersionCreatedBy, Integer confirmedVersionNo,
                                    String confirmedBy, String confirmedAt, int simulatedCellCount,
                                    java.util.List<String> simulatedLines, java.util.List<PeriodDto> periods,
                                    java.util.List<FacilityDto> facilities) {
        @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
        public record PeriodDto(String label, int ordinal, String currency, String periodEnd, Integer periodMonths,
                                Double annualisationFactor, java.util.Map<String, Double> values) {
        }

        @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
        public record FacilityDto(Long id, String reference, int ordinal, String facilityType, double amount,
                                  String currency, int tenorMonths, boolean primary, Double indicativeRate,
                                  String purpose) {
        }
    }

    /**
     * The deal's spread of record and proposed facilities, on the bounded client (the facility assessment engine
     * reads it OUTSIDE any transaction). A 404 is the deal not existing; anything else is a 502 — never read as
     * "no spread".
     */
    public SpreadOfRecordDto spreadOfRecord(String applicationReference) {
        try {
            SpreadOfRecordDto dto = boundedClient.get()
                    .uri("/api/applications/{ref}/spread-of-record", applicationReference)
                    .retrieve()
                    .body(SpreadOfRecordDto.class);
            if (dto == null) {
                throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                        "origination-service returned no spread of record for " + applicationReference);
            }
            return dto;
        } catch (ApiException e) {
            throw e;
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No application " + applicationReference + " in origination-service");
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for the spread of record of " + applicationReference + ": "
                            + UpstreamErrors.reason(e));
        }
    }

    /** origination-service's deal structure, narrowed to the one field projection validation reads. */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record StructureViewDto(StructureDto structure) {
        @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
        public record StructureDto(String applicationReference, String structureType, String copiedFromReference) {
        }
    }

    /**
     * The deal's structure ({@code GET /api/applications/{ref}/structure}), on the bounded client. origination answers
     * 404 both for a deal with no structure set and for an unknown deal, so a 404 is {@code null} here: the caller
     * establishes that the deal exists first (projection validation reads the spread of record before this). Anything
     * else is a 502, never read as "not a renewal".
     */
    public StructureViewDto structure(String applicationReference) {
        try {
            return boundedClient.get()
                    .uri("/api/applications/{ref}/structure", applicationReference)
                    .retrieve()
                    .body(StructureViewDto.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return null;
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for the structure of " + applicationReference + ": "
                            + UpstreamErrors.reason(e));
        }
    }

    /**
     * {@link #creditInputs(String)} that returns {@code null} for a deal that does not exist,
     * while still THROWING on an outage. The consolidation path needs that distinction per member:
     * "this sibling's deal is gone" is an exclusion bucket, "origination is down" is a 502 for the
     * whole request.
     */
    /** Theme T6: one confirmed Islamic contract term of record (today a Musharaka's profit-sharing ratio). */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record IslamicTermDto(Long id, Long facilityId, String facilityRef, String contract, String termKey,
                                 java.math.BigDecimal bankShare, java.math.BigDecimal customerShare,
                                 Long sourceDocumentId, String sourceSha256, String enteredBy, String confirmedBy,
                                 String confirmedAt) {
    }

    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record IslamicTermsDto(String applicationReference, java.util.List<IslamicTermDto> termsOfRecord) {
    }

    /**
     * Theme T6: the deal's confirmed Islamic contract terms of record, read STRICTLY: an outage is 502 and nothing is
     * priced (a Musharaka's ratio is never read as Not stated because origination could not answer).
     */
    public java.util.List<IslamicTermDto> islamicTerms(String applicationReference) {
        try {
            IslamicTermsDto out = client.get().uri("/api/applications/{ref}/islamic-terms", applicationReference)
                    .retrieve().body(IslamicTermsDto.class);
            return out == null || out.termsOfRecord() == null ? java.util.List.of() : out.termsOfRecord();
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable: the Musharaka profit-sharing terms of " + applicationReference
                            + " cannot be read (" + UpstreamErrors.reason(e) + "); nothing was priced");
        }
    }

    /** U4 lane c: one guarantee cover of record, as origination's deal-of-record read states it. */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record GuaranteeCoverDto(Long id, Long facilityId, String facilityRef, String schemeCode,
                                    Integer schemeVersion, java.math.BigDecimal amount, String currency) {
    }

    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record GuaranteeCoversDto(String applicationReference, java.util.List<GuaranteeCoverDto> coversOfRecord,
                                     java.util.List<java.util.Map<String, Object>> excluded) {
    }

    /**
     * U4 lane c: the deal's guarantee covers of record, read STRICTLY and only when the LGD_MAP in force declares
     * {@code guarantee_cover}: an outage is 502 and nothing is rated (a cover is never read as absent because
     * origination could not answer).
     */
    public GuaranteeCoversDto guaranteeCovers(String applicationReference) {
        try {
            GuaranteeCoversDto out = client.get().uri("/api/applications/{ref}/guarantee-covers", applicationReference)
                    .retrieve().body(GuaranteeCoversDto.class);
            if (out == null) throw new IllegalStateException("an empty answer");
            return out;
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable: the guarantee covers of " + applicationReference
                            + " cannot be read (" + UpstreamErrors.reason(e) + "); nothing was rated");
        }
    }

    public CreditInputsDto creditInputsOrNull(String applicationReference) {
        try {
            return creditInputs(applicationReference);
        } catch (ApiException e) {
            if (e.getStatus() == org.springframework.http.HttpStatus.NOT_FOUND) return null;
            throw e;
        }
    }
}
