package com.helix.portfolio.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Source-of-record reader for the RAROC roll-up ({@code /api/raroc-rollup}).
 *
 * <p><b>Fails LOUD, never soft</b> — the same contract, and for the same reason, as
 * {@link RatingHistoryClient}. The roll-up QUOTES deterministic figures that live in other services
 * (the rating / capital / pricing in risk-service, the per-facility utilisation ledger in
 * limit-service) and never re-derives them, because two implementations of one figure is exactly the
 * defect the deterministic-figure rule exists to prevent. That makes readability of the upstream a
 * correctness precondition: a fail-soft read returning an empty list would produce a roll-up of
 * zero — <i>indistinguishable from a book that genuinely carries no RAROC</i> — and a reader would
 * take "0% RAROC across the group" as a figure rather than as an outage. So every read here either
 * returns the real payload or raises {@link HttpStatus#BAD_GATEWAY}.</p>
 *
 * <p>The one deliberate exception is <i>absence</i> rather than unreadability: a deal with no
 * pricing yet, and a facility with no limit node, are legitimate and distinguishable states. They
 * are returned as empty/absent and the service counts them in a labelled excluded bucket — an empty
 * ANSWER is fine, an unreadable SOURCE is not.</p>
 *
 * <p>Both clients carry explicit connect + read timeouts, following {@code risk-service}'s
 * {@code PortfolioReadClient}: a plain {@code RestClient.builder()} bypasses Boot's configured
 * builder and so would have NO read timeout at all, and a HUNG (as opposed to refused) upstream would
 * then block the roll-up indefinitely instead of converging on the 502 this class exists to raise.</p>
 *
 * <p>The limit ledger is decoded from raw JSON maps rather than bound to a typed body, so a future
 * additive field on the producer cannot break the read — the same choice, for the same reason, as
 * {@link RatingHistoryClient}.</p>
 */
@Component
public class RarocSourceClient {

    private static final Logger log = LoggerFactory.getLogger(RarocSourceClient.class);

    private final RestClient risk;
    private final RestClient limit;

    public RarocSourceClient(@Value("${helix.risk-service.base-url}") String riskUrl,
                             @Value("${helix.limit-service.base-url}") String limitUrl,
                             @Value("${helix.raroc-rollup.connect-timeout-ms:3000}") long connectMs,
                             @Value("${helix.raroc-rollup.read-timeout-ms:20000}") long readMs) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofMillis(connectMs));
        factory.setReadTimeout(Duration.ofMillis(readMs));
        this.risk = RestClient.builder().baseUrl(riskUrl).requestFactory(factory).build();
        this.limit = RestClient.builder().baseUrl(limitUrl).requestFactory(factory).build();
    }

    // ------------------------------------------------------------------ risk-service

    /** The rating of record, quoted verbatim. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RatingQuote(Long id, String finalGrade, double pd, double lgd, double ead,
                              boolean confirmed, String createdAt) {
    }

    /** The capital result of record, quoted verbatim (with its rule-pack provenance). */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CapitalQuote(Long id, double ead, double rwa, double capitalRequired,
                               String exposureClass, String capitalPackCode, Integer capitalPackVersion,
                               String ecraPackCode, Integer ecraPackVersion, String createdAt) {
    }

    /**
     * The authoritative deal-level pricing result, quoted verbatim. {@code detail} carries
     * risk-service's own additive per-facility breakdown ({@code detail.perFacility}) — the roll-up
     * reads it, it does not compute it.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PricingQuote(Long id, double ead, double expectedLoss, double capitalCharge,
                               double costOfFundsAmount, double opexAmount, double recommendedRate,
                               double raroc, double hurdleRaroc, boolean belowHurdle,
                               Map<String, Object> detail, String createdAt) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RiskQuote(String applicationReference, RatingQuote rating, CapitalQuote capital,
                            PricingQuote pricing) {

        /**
         * True when risk-service holds NO artifact at all for the reference. It answers 200 with all
         * three members null for an unknown or entirely unrated deal (it never 404s), so "nothing
         * exists" has to be recognised from the payload rather than from the status code.
         */
        public boolean empty() {
            return rating == null && capital == null && pricing == null;
        }
    }

    /**
     * One facility's deterministic price as risk-service computed it — its published
     * {@code PricingResult.detail.perFacility} row. Quoted, never recomputed; the roll-up only sums
     * these and takes weighted means of the ratios. NOTE: risk-service documents this as additive
     * DETAIL whose sum need not equal the authoritative deal aggregate.
     */
    public record FacilityQuote(String facilityReference, String facilityType, boolean primary,
                                double nominalAmount, double ead, double rwa, double expectedLoss,
                                double capitalCharge, double recommendedRate, double raroc,
                                double hurdleRaroc, boolean belowHurdle) {
    }

    /**
     * The risk figures for one deal.
     *
     * <p>Returns {@code null} only when risk-service answers 404. Any OTHER failure (connection
     * refused, timeout, 5xx, malformed body) raises 502: the roll-up must never present an outage as
     * a zero. A 200 whose members are all null is a real, distinguishable "nothing rated yet" — see
     * {@link RiskQuote#empty()}.</p>
     */
    public RiskQuote riskQuote(String applicationReference) {
        try {
            return risk.get().uri("/api/risk/{ref}", applicationReference)
                    .retrieve().body(RiskQuote.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return null;
        } catch (Exception e) {
            log.warn("risk-service unreadable for RAROC roll-up of {} ({})",
                    applicationReference, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "risk-service is unavailable — the RAROC roll-up refuses to report an outage as a "
                            + "zero RAROC (" + e.getMessage() + ")");
        }
    }

    /**
     * risk-service's own per-facility pricing breakdown for a quoted pricing result, in the order
     * risk-service emitted it. Empty when the deal carries no facility list (the deal was priced on
     * its headline requested amount only) — the caller counts that in a labelled bucket.
     */
    public List<FacilityQuote> perFacility(PricingQuote pricing) {
        if (pricing == null || pricing.detail() == null) {
            return List.of();
        }
        Object raw = pricing.detail().get("perFacility");
        if (!(raw instanceof List<?> list)) {
            return List.of();
        }
        List<FacilityQuote> out = new ArrayList<>(list.size());
        for (Object o : list) {
            if (!(o instanceof Map<?, ?> m)) continue;
            @SuppressWarnings("unchecked")
            Map<String, Object> f = (Map<String, Object>) m;
            String ref = str(f.get("facilityReference"));
            if (ref == null || ref.isBlank()) continue;
            out.add(new FacilityQuote(ref, str(f.get("facilityType")),
                    Boolean.TRUE.equals(f.get("primary")),
                    num(f.get("nominalAmount")), num(f.get("ead")), num(f.get("rwa")),
                    num(f.get("expectedLoss")), num(f.get("capitalCharge")),
                    num(f.get("recommendedRate")), num(f.get("raroc")), num(f.get("hurdleRaroc")),
                    Boolean.TRUE.equals(f.get("belowHurdle"))));
        }
        return out;
    }

    // ----------------------------------------------------------------- limit-service

    /**
     * A facility's live limit ledger position, in the platform BASE currency so the roll-up can add
     * across currencies exactly as the exposure book does.
     *
     * @param baseCurrencyAmounts false when the node carries no {@code baseAmount} — its sanctioned
     *                            figure exists only in the deal currency, which cannot be added into
     *                            a cross-currency total. The caller then treats the whole position
     *                            as uncovered and raises a labelled bucket; it never mixes
     *                            currencies into one sum.
     */
    public record LedgerPosition(String facilityRef, double sanctioned, double utilised,
                                 double available, String status, boolean active,
                                 String lineReference, String currency,
                                 boolean baseCurrencyAmounts) {
    }

    /**
     * The limit-ledger positions for a deal's facility nodes, keyed by {@code facilityRef}.
     *
     * <p>An EMPTY map means the deal has no limit tree yet — a real state (nothing has been
     * sanctioned into the ledger), reported as a labelled bucket. An unreadable limit-service raises
     * 502 for the same reason as risk-service: a silent zero would read as "nothing utilised" when
     * the truth is "we could not look".</p>
     */
    public Map<String, LedgerPosition> ledgerByFacility(String applicationReference) {
        List<?> raw;
        try {
            raw = limit.get()
                    .uri("/api/limits/by-application?applicationRef={ref}", applicationReference)
                    .retrieve().body(List.class);
        } catch (Exception e) {
            log.warn("limit-service unreadable for RAROC roll-up of {} ({})",
                    applicationReference, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "limit-service is unavailable — the RAROC roll-up refuses to report an outage as "
                            + "zero utilisation (" + e.getMessage() + ")");
        }
        Map<String, LedgerPosition> out = new LinkedHashMap<>();
        if (raw == null) return out;
        for (Object o : raw) {
            if (!(o instanceof Map<?, ?> m)) continue;
            @SuppressWarnings("unchecked")
            Map<String, Object> n = (Map<String, Object>) m;
            String facilityRef = str(n.get("facilityRef"));
            if (facilityRef == null || facilityRef.isBlank()) continue;   // root / sub-limit node
            // Balances (outstanding / cumulativeDrawn / reserved) and `baseAmount` are held in the
            // platform BASE currency precisely so a cross-currency roll-up can add them.
            // `sanctionedAmount` is the DEAL currency, so it is NOT a substitute: adding a USD
            // sanctioned amount into an INR-base total would silently misstate the group. A node
            // with no baseAmount is therefore flagged, not patched.
            //
            // The test is PRESENCE of the field, not its value. `baseAmount` is a nullable column, so
            // absent means "no base-currency figure exists" — while a base amount of ZERO is a real,
            // usable figure (a fully-drawn or nil-sanctioned line that still carries outstanding).
            // Testing `> 0` instead would silently discard the WHOLE position of such a node —
            // including its drawn balance — and mislabel it as a currency problem, understating the
            // group's utilised figure. That is exactly the "an empty answer must not be
            // indistinguishable from an outage" failure, one level down.
            boolean inBase = n.get("baseAmount") != null;
            double sanctioned = inBase ? num(n.get("baseAmount")) : 0.0;
            boolean revolving = Boolean.TRUE.equals(n.get("revolving"));
            double utilised = revolving ? num(n.get("outstanding")) : num(n.get("cumulativeDrawn"));
            String status = str(n.get("status"));
            boolean active = status == null || "ACTIVE".equalsIgnoreCase(status.trim());
            // AVAILABLE is DRAWABLE HEADROOM, and a node that is not ACTIVE has none: limit-service's
            // UtilisationService refuses a utilisation against a FROZEN line even with an override, so
            // publishing its arithmetic headroom would advertise money the ledger would not release.
            // The sanctioned limit and the drawn balance are still quoted — the limit stands on paper
            // and the money that is out is out — and the service raises a labelled bucket naming the
            // node, so the zero is visibly a status, never an absence.
            double available = !active ? 0.0
                    : n.get("available") != null
                    ? num(n.get("available"))
                    : Math.max(0.0, sanctioned - utilised - num(n.get("reserved")));
            // Several nodes per facilityRef only happens in malformed data; keep the FIRST
            // (limit-service returns level-ascending, ordinal-ascending) so the result is stable.
            out.putIfAbsent(facilityRef, new LedgerPosition(facilityRef, sanctioned, utilised,
                    available, status, active, str(n.get("reference")),
                    str(n.get("currency")), inBase));
        }
        return out;
    }

    // ------------------------------------------------------------------------ helpers

    private static String str(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    private static double num(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        if (v == null) return 0.0;
        try {
            return Double.parseDouble(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            return 0.0;
        }
    }
}
