package com.helix.risk.client;

import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * STRICT read-only reads of portfolio-service, for the Company Rating document's cross-service
 * sections (peer positioning + the Customer-360 obligor rollup).
 *
 * <h2>Why "strict"</h2>
 * <p>portfolio-service's own {@code PortfolioUpstreamClient.getList/getMap} fail SOFT — they log a
 * warning and return an empty list/map — which makes an outage indistinguishable from "the source
 * genuinely has no data". That is tolerable for an aggregate; it is not tolerable for a rating
 * DOCUMENT, because a document that silently drops its peer section still looks complete. So every
 * read here returns a {@link Read} envelope that names its own outcome:</p>
 * <ul>
 *   <li>{@code AVAILABLE} — read succeeded, body present;</li>
 *   <li>{@code NOT_APPLICABLE} — a 404: the source is healthy and simply has nothing for this
 *       subject (e.g. the deal is not booked, so there is no Customer-360);</li>
 *   <li>{@code UNAVAILABLE} — anything else (transport failure, 5xx, other 4xx, empty body): the
 *       section could NOT be read and the report says so.</li>
 * </ul>
 *
 * <p>Nothing here writes to risk-service, and both endpoints read are themselves read-only over the
 * portfolio book (the peer endpoint stamps its own {@code PEER_COHORT_COMPUTED} SYSTEM audit event
 * on that side, exactly as it does for the Risk Lab / Pricing Lab panels).</p>
 *
 * <p><b>Deployment note.</b> risk-service's {@code application.yml} declares no
 * {@code helix.portfolio-service.base-url} (risk sits UPSTREAM of portfolio in the lifecycle, so it
 * never needed one), and relaxed binding would NOT map a bare {@code PORTFOLIO_SERVICE_URL} onto
 * that key. The resolution order is therefore spelled out in the placeholder itself:
 * {@code helix.portfolio-service.base-url} first, then the {@code PORTFOLIO_SERVICE_URL} environment
 * variable, then {@code http://localhost:8086} — so the local {@code scripts/run-all.sh} stack works
 * with no configuration at all, and a container deployment only has to set the env var (no
 * {@code depends_on} edge: portfolio-service already depends on risk-service, and this read happens
 * per-request, never at startup). If neither is set in a container, the two sections degrade to a
 * VISIBLE {@code UNAVAILABLE} — the designed failure mode, not a silent blank.</p>
 */
@Component
public class PortfolioReadClient {

    private static final Logger log = LoggerFactory.getLogger(PortfolioReadClient.class);

    /** Outcome of one strict upstream read: a body, or a named reason there is none. */
    public record Read<T>(T body, String status, String detail) {

        public static <T> Read<T> ok(T body) {
            return new Read<>(body, com.helix.risk.dto.CompanyRatingDtos.AVAILABLE, null);
        }

        public static <T> Read<T> notApplicable(String detail) {
            return new Read<>(null, com.helix.risk.dto.CompanyRatingDtos.NOT_APPLICABLE, detail);
        }

        public static <T> Read<T> unavailable(String detail) {
            return new Read<>(null, com.helix.risk.dto.CompanyRatingDtos.UNAVAILABLE, detail);
        }

        public boolean available() {
            return body != null && com.helix.risk.dto.CompanyRatingDtos.AVAILABLE.equals(status);
        }
    }

    /** One benchmarked metric of the peer cohort. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PeerMetricDto(String metric, String label, double p25, double p50, double p75,
                                double mean, int count, Double subjectValue, Double subjectPercentile) {
    }

    /**
     * portfolio-service's {@code PeerBenchmarkView} (only the fields this report renders). {@code eadCurrency}
     * is the ONE currency the cohort's EADs were converted into before any percentile was taken (the subject's
     * currency when this client passes one, else the book reporting currency); {@code warnings} names what the
     * conversion left out and, when no subject currency was passed, why the subject is not positioned on EAD.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PeerBenchmarkDto(String subjectRef, String basis, String segment, String sector,
                                   int cohortSize, List<PeerMetricDto> metrics, boolean advisory,
                                   String note, String eadCurrency, List<String> warnings) {
    }

    /**
     * Deliberately short. {@code CompanyRatingService.report()} is {@code @Transactional} and makes
     * these calls while holding the ONLY connection of a {@code maximum-pool-size: 1} SQLite pool,
     * so a black-holed portfolio-service (SYN dropped rather than refused) must fail fast into an
     * {@code UNAVAILABLE} section instead of parking that connection indefinitely and queueing every
     * other risk-service request behind it. A plain {@code RestClient.builder()} bypasses Boot's
     * configured builder, so the JDK client would otherwise have NO read timeout at all.
     */
    private static final Duration CONNECT_TIMEOUT = Duration.ofSeconds(2);
    private static final Duration READ_TIMEOUT = Duration.ofSeconds(5);

    private final RestClient client;

    public PortfolioReadClient(
            @Value("${helix.portfolio-service.base-url:${PORTFOLIO_SERVICE_URL:http://localhost:8086}}")
            String baseUrl) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(CONNECT_TIMEOUT);
        factory.setReadTimeout(READ_TIMEOUT);
        this.client = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
    }

    /**
     * Peer-cohort benchmark for a subject deal that may not be booked yet — the AD-HOC form
     * ({@code GET /api/peers?segment=…}), which is the same call Risk Lab and Pricing Lab make.
     * The booked form ({@code /api/peers/{ref}}) 404s for an in-pipeline deal, so it would report
     * NOT_APPLICABLE for exactly the deals a rating document is written about.
     *
     * @param excludeRef the subject's own application reference, kept out of its own cohort
     */
    public Read<PeerBenchmarkDto> peerBenchmark(String excludeRef, String segment, String sector,
                                                String grade, Double pd, Double lgd, Double ead,
                                                Double rwa, Double raroc, Double rate) {
        return peerBenchmark(excludeRef, segment, sector, grade, pd, lgd, ead, rwa, raroc, rate, null);
    }

    /**
     * As above, stating the currency the subject's {@code ead} is in ({@code currency=}). portfolio-service
     * converts the cohort's EADs into that currency at limit-service's governed FX and positions the subject
     * among them; WITHOUT it the subject's EAD has no unit, so portfolio leaves its EAD percentile null and says
     * so in {@code warnings} — the subject is benchmarked on every ratio but never on EAD. A blank currency is
     * not sent (the same honest "unknown" as passing none).
     *
     * @param currency the currency the subject's EAD is stated in (the deal's own currency); null when unknown
     */
    public Read<PeerBenchmarkDto> peerBenchmark(String excludeRef, String segment, String sector,
                                                String grade, Double pd, Double lgd, Double ead,
                                                Double rwa, Double raroc, Double rate, String currency) {
        if (segment == null || segment.isBlank()) {
            // The cohort is keyed on segment; without one there is nothing to benchmark against.
            return Read.notApplicable("The rating carries no segment — a peer cohort cannot be keyed");
        }
        return read("peer cohort", () -> client.get()
                .uri(uri -> {
                    uri.path("/api/peers").queryParam("segment", segment);
                    if (sector != null && !sector.isBlank()) uri.queryParam("sector", sector);
                    if (grade != null && !grade.isBlank()) uri.queryParam("grade", grade);
                    if (pd != null) uri.queryParam("pd", pd);
                    if (lgd != null) uri.queryParam("lgd", lgd);
                    if (ead != null) uri.queryParam("ead", ead);
                    if (rwa != null) uri.queryParam("rwa", rwa);
                    if (raroc != null) uri.queryParam("raroc", raroc);
                    if (rate != null) uri.queryParam("rate", rate);
                    if (excludeRef != null && !excludeRef.isBlank()) uri.queryParam("excludeRef", excludeRef);
                    if (currency != null && !currency.isBlank()) uri.queryParam("currency", currency.trim());
                    return uri.build();
                })
                .header("X-Actor", "risk-service:company-rating")
                .retrieve()
                .body(PeerBenchmarkDto.class));
    }

    /**
     * Customer-360 obligor rollup ({@code GET /api/mis/customer360/{ref}}). 404s until the deal is
     * booked, which is reported as NOT_APPLICABLE — a truthful "this obligor is not on the book
     * yet", not an outage and not an empty rollup.
     */
    @SuppressWarnings("unchecked")
    public Read<Map<String, Object>> customer360(String reference) {
        return read("customer-360 rollup", () -> (Map<String, Object>) client.get()
                .uri("/api/mis/customer360/{ref}", reference)
                .header("X-Actor", "risk-service:company-rating")
                .retrieve()
                .body(Map.class));
    }

    /** Shared strict-read wrapper: 404 → NOT_APPLICABLE, everything else that fails → UNAVAILABLE. */
    private <T> Read<T> read(String what, java.util.function.Supplier<T> call) {
        try {
            T body = call.get();
            if (body == null) {
                log.warn("portfolio-service returned an empty body for the {}", what);
                return Read.unavailable("portfolio-service returned an empty body for the " + what);
            }
            return Read.ok(body);
        } catch (HttpClientErrorException.NotFound nf) {
            return Read.notApplicable("portfolio-service has no " + what + " for this deal yet "
                    + "(it is reported here rather than shown as empty)");
        } catch (Exception e) {
            log.warn("portfolio-service {} unavailable ({})", what, e.getMessage());
            return Read.unavailable("portfolio-service could not be read for the " + what + ": "
                    + UpstreamErrors.reason(e));
        }
    }
}
