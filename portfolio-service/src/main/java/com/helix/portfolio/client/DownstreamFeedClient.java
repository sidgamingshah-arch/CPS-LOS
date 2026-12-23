package com.helix.portfolio.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.math.BigDecimal;
import java.time.Duration;
import java.util.List;

/**
 * Reads the two sources of truth the outbound CREDIT PROPOSAL and LIMITS feeds QUOTE:
 * decision-service (the credit proposal of record and the named-human decision taken on it) and
 * limit-service (the sanctioned limit tree with its live ledger balances). The rating / capital /
 * pricing side of the same job is already served by
 * {@link PortfolioUpstreamClient#riskSummary(String)} and is deliberately NOT duplicated here.
 *
 * <p>portfolio-service owns only the BOOKED EXPOSURE, so it must never recompute any of these
 * figures; the feeds copy what these reads return, verbatim and unrounded.</p>
 *
 * <p><b>Fails LOUD, never soft.</b> An unreachable or erroring upstream raises
 * {@code 502 BAD_GATEWAY} and the caller refuses to emit the batch at all — the same rule, and for
 * the same reason, as {@link RatingHistoryClient}: a downstream consumer <i>cannot tell a
 * genuinely empty reporting day from a Helix outage</i>, so an export that silently ships a SHORT
 * file is a credit-consequential lie, while one that fails is simply retried. This is the opposite
 * of the fail-soft {@code getList}/{@code getMap} reads the analytics screens use, where an empty
 * panel is merely a gap on a screen a human is looking at.</p>
 *
 * <p>A {@code 404} is the one answer that is NOT an outage: it means the artefact genuinely does
 * not exist for that deal (no proposal generated, no decision routed) and is reported as
 * {@code null} so the caller skips that deal knowingly. Every client carries explicit connect and
 * read timeouts, so an upstream that accepts the connection and then hangs still turns into the
 * documented 502 instead of pinning a request thread forever.</p>
 */
@Component
public class DownstreamFeedClient {

    private static final Logger log = LoggerFactory.getLogger(DownstreamFeedClient.class);

    /** Fail fast on a dead port, and give a slow-but-alive upstream a bounded chance to answer. */
    private static final Duration CONNECT_TIMEOUT = Duration.ofSeconds(5);
    private static final Duration READ_TIMEOUT = Duration.ofSeconds(30);

    private final RestClient decision;
    private final RestClient limit;
    private final RestClient origination;

    public DownstreamFeedClient(@Value("${helix.decision-service.base-url}") String decisionUrl,
                                @Value("${helix.limit-service.base-url}") String limitUrl,
                                @Value("${helix.origination-service.base-url}") String originationUrl) {
        this.decision = timed("portfolio.feed.decision", decisionUrl);
        this.limit = timed("portfolio.feed.limit", limitUrl);
        this.origination = timed("portfolio.feed.origination", originationUrl);
    }

    private static RestClient timed(String name, String baseUrl) {
        return HelixRestClients.named(name).urlConnection()
                .defaults(CONNECT_TIMEOUT, READ_TIMEOUT)
                .build(baseUrl);
    }

    // ------------------------------------------------------------------ quoted shapes

    /** decision-service {@code CreditProposal} — the versioned CAM / committee memo of record. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record ProposalOfRecord(Long id, int version, String format, String generatedBy, String generatedAt) {
    }

    /** decision-service {@code CreditDecision} — routing inputs + the named-human outcome. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record DecisionOfRecord(String requiredAuthority, String status, String outcome, String decidedBy,
                                   String deciderRole, String decidedAt, double amount, String currency,
                                   String finalGrade, double raroc) {
    }

    /**
     * limit-service {@code LimitNode} — one node of the sanctioned limit tree. The money fields are
     * {@link BigDecimal} to match limit-service's own {@code BigDecimal(22,2)} ledger exactly: a
     * double would silently re-scale the value this feed exists to quote verbatim.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record LimitLine(Long id, String reference, String cif, String applicationRef, String facilityRef,
                            Long parentId, int level, String code, String productType, String classification,
                            boolean revolving, boolean fungible, String interchangeableGroup,
                            BigDecimal sanctionedAmount, BigDecimal baseAmount, BigDecimal outstanding,
                            BigDecimal cumulativeDrawn, BigDecimal reserved, String currency, String status,
                            String expiryDate) {
    }

    /**
     * origination-service {@code Collateral} — the fields the COLLATERAL feed quotes, in origination's own types. The
     * free-text fields (description, owner, location, insurer, counterparty name) are deliberately not bound here at
     * all, so they can never reach a batch. Dates stay origination's ISO text.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CollateralOfRecord(Long id, Long facilityId, String collateralType, String currency,
                                     double marketValue, String valuationDate, String valuationSource, double haircut,
                                     String perfectionStatus, String perfectionDate, Integer chargeRanking,
                                     String priorChargeStatus, String registryAssetId, String instrumentRef,
                                     Double instrumentQuantity, String insurancePolicyRef, String insuranceExpiry) {
    }

    /** origination-service {@code ProposedFacility} — only its id and reference (the facility lookup). */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record FacilityRef(Long id, String reference) {
    }

    // ------------------------------------------------------------------ reads

    /**
     * The deal's collaterals, origination's own read. Unlike the proposal / decision reads a 404 is NOT a skip: a
     * booked exposure whose application origination cannot find is a book / origination divergence, so the COLLATERAL
     * feed fails loud (502 naming the path) rather than ship a register missing that deal's security.
     */
    public List<CollateralOfRecord> collaterals(String applicationRef) {
        try {
            CollateralOfRecord[] arr = origination.get().uri("/api/applications/{ref}/collaterals", applicationRef)
                    .retrieve().body(CollateralOfRecord[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            throw unavailable("origination-service", "/api/applications/" + applicationRef + "/collaterals", e);
        }
    }

    /** The deal's proposed facilities (id and reference only), origination's own read; fails loud like collaterals. */
    public List<FacilityRef> facilities(String applicationRef) {
        try {
            FacilityRef[] arr = origination.get().uri("/api/applications/{ref}/facilities", applicationRef)
                    .retrieve().body(FacilityRef[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            throw unavailable("origination-service", "/api/applications/" + applicationRef + "/facilities", e);
        }
    }

    /** The latest credit proposal of record, or {@code null} when none has been generated (404). */
    public ProposalOfRecord proposal(String applicationRef) {
        try {
            return decision.get().uri("/api/decisions/{ref}/credit-proposal", applicationRef)
                    .retrieve().body(ProposalOfRecord.class);
        } catch (HttpClientErrorException.NotFound absent) {
            return null;
        } catch (Exception e) {
            throw unavailable("decision-service",
                    "/api/decisions/" + applicationRef + "/credit-proposal", e);
        }
    }

    /** The latest routed credit decision, or {@code null} when none has been routed yet (404). */
    public DecisionOfRecord decisionOfRecord(String applicationRef) {
        try {
            return decision.get().uri("/api/decisions/{ref}", applicationRef)
                    .retrieve().body(DecisionOfRecord.class);
        } catch (HttpClientErrorException.NotFound absent) {
            return null;
        } catch (Exception e) {
            throw unavailable("decision-service", "/api/decisions/" + applicationRef, e);
        }
    }

    /**
     * The sanctioned limit tree for one deal, already ordered by level then ordinal by
     * limit-service. An empty list is a legitimate answer (no tree built for that deal); an
     * exception is an outage and fails loud.
     */
    public List<LimitLine> limitTree(String applicationRef) {
        try {
            LimitLine[] arr = limit.get()
                    .uri(uri -> uri.path("/api/limits/by-application")
                            .queryParam("applicationRef", applicationRef).build())
                    .retrieve().body(LimitLine[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            throw unavailable("limit-service",
                    "/api/limits/by-application?applicationRef=" + applicationRef, e);
        }
    }

    /**
     * Fail-loud translation: log at WARN (so the outage is discoverable in the service log) and
     * raise {@code 502 BAD_GATEWAY} naming the upstream and the path, so the operator retrying the
     * feed knows exactly which source of truth was unreadable. An {@link ApiException} raised
     * further in (already carrying a status) passes through unchanged.
     */
    private ApiException unavailable(String service, String path, Exception cause) {
        if (cause instanceof ApiException api) {
            return api;
        }
        log.warn("export feed source {} {} unavailable ({}) — refusing to emit a partial batch",
                service, path, cause.getMessage());
        return new ApiException(HttpStatus.BAD_GATEWAY,
                "%s unavailable reading %s: %s — export refused rather than shipping a short feed"
                        .formatted(service, path, UpstreamErrors.reason(service, cause)));
    }
}
