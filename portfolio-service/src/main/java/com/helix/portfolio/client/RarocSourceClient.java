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
import org.springframework.web.client.RestClient;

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
        this.risk = HelixRestClients.named("portfolio.raroc.risk").urlConnection()
                .legacyConnectMs("helix.raroc-rollup.connect-timeout-ms", connectMs)
                .legacyReadMs("helix.raroc-rollup.read-timeout-ms", readMs)
                .build(riskUrl);
        this.limit = HelixRestClients.named("portfolio.raroc.limit").urlConnection()
                .legacyConnectMs("helix.raroc-rollup.connect-timeout-ms", connectMs)
                .legacyReadMs("helix.raroc-rollup.read-timeout-ms", readMs)
                .build(limitUrl);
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
                            + "zero RAROC (" + UpstreamErrors.reason("risk-service", e) + ")");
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
     * <p><b>Three separate hazards, three separate flags, and none of them is allowed to look like a
     * legitimate zero.</b> A ledger position is only usable when the base figure EXISTS
     * ({@code baseCurrencyAmounts}) and the caller knows WHICH balance is the utilisation
     * ({@code revolving}); a fourth property — whether the base figures are numerically in the same
     * unit as the facility's own-currency EAD ({@code balancesInFacilityCurrency}) — does not make
     * the position unusable but does decide whether one derived ratio can be stated at all.</p>
     *
     * @param utilised            the drawn figure, chosen by {@code revolving}: the CURRENT balance
     *                            for a revolving line, GROSS LIFETIME draws for a non-revolving one.
     *                            {@code 0.0} when {@code revolving} is absent — there is then no
     *                            justifiable figure, and the caller must exclude the position rather
     *                            than read this zero as "nothing drawn".
     * @param available           drawable headroom; {@code 0.0} when the line is not ACTIVE, and
     *                            {@code 0.0} when {@code revolving} is absent (the arithmetic
     *                            headroom depends on which balance is the utilisation, so it cannot
     *                            be stated either).
     * @param baseCurrencyAmounts false when the node carries no {@code baseAmount} — its sanctioned
     *                            figure exists only in the deal currency, which cannot be added into
     *                            a cross-currency total. The caller then treats the whole position
     *                            as uncovered and raises a labelled bucket; it never mixes
     *                            currencies into one sum.
     * @param balancesInFacilityCurrency true only when the node's base-currency balances are
     *                            PROVABLY in the same unit as the facility's own-currency amounts —
     *                            see {@link #balancesInFacilityCurrency(Map, boolean)}. It is the
     *                            precondition for dividing a ledger balance by risk-service's
     *                            per-facility EAD; when false those are different units and the
     *                            quotient is wrong by the FX rate, not approximately right.
     * @param revolving           the node's revolving flag as published, or {@code NULL} when the
     *                            producer did not publish a boolean one. Nullable on purpose: this
     *                            flag chooses between two genuinely different numbers (the current
     *                            balance and the gross lifetime draws), so "absent" must not collapse
     *                            into "non-revolving" — see the presence test in
     *                            {@link #ledgerByFacility(String)}.
     */
    public record LedgerPosition(String facilityRef, double sanctioned, double utilised,
                                 double available, String status, boolean active,
                                 String lineReference, String currency,
                                 boolean baseCurrencyAmounts, boolean balancesInFacilityCurrency,
                                 Boolean revolving) {

        /**
         * True when the producer told us which balance is the utilisation. False means the caller
         * cannot justify ANY utilisation figure for this node and must exclude the position behind a
         * labelled bucket.
         */
        public boolean utilisationBasisKnown() {
            return revolving != null;
        }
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
                            + "zero utilisation (" + UpstreamErrors.reason("limit-service", e) + ")");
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
            // The revolving flag CHOOSES between two different figures — `outstanding` is the
            // CURRENT balance, `cumulativeDrawn` is the GROSS LIFETIME of every draw ever posted
            // (limit-service's UtilisationService bumps both on a UTILISE and reduces only
            // `outstanding` on a RELEASE). On a working-capital line drawn and repaid ten times
            // those differ by an order of magnitude, and the wrong one inflates utilised /
            // utilisationRate / drawdownRate all the way up FACILITY -> TRANSACTION -> CIF -> GROUP.
            //
            // WHY THIS READS A DEDICATED SIGNAL AND NOT THE FLAG'S PRESENCE. `revolving` is a
            // PRIMITIVE boolean NOT NULL on LimitNode and /by-application serialises the raw
            // entity, so it is ALWAYS present: a presence test here is dead code. That was tried
            // first and an adversarial reviewer proved it — reverting the whole test left the suite
            // at an identical 219 passed / 0 failed, because the hazard is unreachable from this
            // side. The false negative is MANUFACTURED at the producer, where the flag is resolved
            // ONCE at tree-build time through a fail-soft read of the facility-type master with a
            // hardcoded Java set behind it, and persisted forever.
            //
            // So limit-service now states its own confidence: `revolvingSource` records HOW the flag
            // was decided and `revolvingDetermined` collapses that to the one predicate a reader
            // needs. Test the PREDICATE, never the string — the vocabulary may grow, and an
            // unrecognised source answers false by design. An absent field (a producer older than
            // that change) also reads as undetermined, which is the fail-safe direction.
            Boolean revolvingRaw = bool(n.get("revolving"));
            boolean determined = Boolean.TRUE.equals(bool(n.get("revolvingDetermined")))
                    && revolvingRaw != null;
            // The producer's OWN choice of figure is published even when undetermined. Substituting
            // a different number here — or zeroing it — would make consumer and producer disagree
            // about one node, and moving an authoritative figure on the strength of a provenance
            // flag is the opposite of the house rule. The position is instead EXCLUDED from the
            // ratio behind a labelled bucket, so the caveat is visible rather than arithmetic.
            double utilised = Boolean.TRUE.equals(revolvingRaw)
                    ? num(n.get("outstanding")) : num(n.get("cumulativeDrawn"));
            // Nulled for the downstream bucket logic, which keys on "no justifiable basis".
            Boolean revolving = determined ? revolvingRaw : null;
            String status = str(n.get("status"));
            boolean active = status == null || "ACTIVE".equalsIgnoreCase(status.trim());
            // AVAILABLE is DRAWABLE HEADROOM, and a node that is not ACTIVE has none: limit-service's
            // UtilisationService refuses a utilisation against a FROZEN line even with an override, so
            // publishing its arithmetic headroom would advertise money the ledger would not release.
            // The sanctioned limit and the drawn balance are still quoted — the limit stands on paper
            // and the money that is out is out — and the service raises a labelled bucket naming the
            // node, so the zero is visibly a status, never an absence.
            //
            // It is zero for an unknown revolving basis too. The fallback arithmetic subtracts
            // `utilised`, which is precisely the figure that cannot be justified in that case, so a
            // computed headroom would be the sanctioned limit less nothing — the most optimistic
            // reading available. The caller excludes the position anyway; this keeps the record from
            // carrying an overstated number even momentarily.
            double available = !active || revolving == null ? 0.0
                    : n.get("available") != null
                    ? num(n.get("available"))
                    : Math.max(0.0, sanctioned - utilised - num(n.get("reserved")));
            // Several nodes per facilityRef only happens in malformed data; keep the FIRST
            // (limit-service returns level-ascending, ordinal-ascending) so the result is stable.
            out.putIfAbsent(facilityRef, new LedgerPosition(facilityRef, sanctioned, utilised,
                    available, status, active, str(n.get("reference")),
                    str(n.get("currency")), inBase,
                    balancesInFacilityCurrency(n, inBase), revolving));
        }
        return out;
    }

    /**
     * Are this node's base-currency balances numerically in the SAME UNIT as the facility's own
     * currency amounts?
     *
     * <p>Not cosmetic, and not a currency-code comparison. limit-service converts on the way in —
     * {@code LimitService.child()} stores {@code baseAmount = fx.toBase(amount, currency)} and
     * {@code UtilisationService} posts the CONVERTED amount onto {@code outstanding} /
     * {@code cumulativeDrawn} — so every balance this record carries is platform-base currency,
     * while risk-service's per-facility EAD is the facility's own currency, unconverted (its
     * {@code CapitalEngine.perFacilityBreakdown} multiplies the facility amount by a CCF and never
     * touches FX). Those two are the same unit only when the conversion that built the ledger was
     * the identity; otherwise a ratio across them is wrong BY THE FX RATE — 83x on a USD deal at the
     * seeded rate, a 30% drawdown published as 2,490%. The roll-up refuses such a ratio rather than
     * publishing it, and needs this flag to know when to refuse.</p>
     *
     * <p>The test is the node's OWN published pair: {@code baseAmount == sanctionedAmount} can only
     * hold when the rate applied was 1.0, i.e. the balances are in the node's own currency. Asking
     * it this way rather than comparing currency CODES is deliberate on both counts:</p>
     * <ul>
     *   <li>it needs no base-currency constant here. The base is limit-service's
     *       {@code FxService.base()} ({@code helix.deployment.base-currency}, INR as shipped, fixed
     *       per store); restating it as a portfolio-service literal would be a second
     *       definition of a platform-wide value and would drift the moment the platform's base
     *       changed — while reading it over HTTP would put a fail-SOFT dependency inside a client
     *       whose whole contract is to fail loud;</li>
     *   <li>it answers the question that actually matters. A currency pegged at 1.0 to the base has
     *       the identity conversion, so its ratio is sound and this flag correctly says so, where a
     *       code comparison would refuse a perfectly computable figure.</li>
     * </ul>
     *
     * <p>Nor does this class invert the implied rate to convert the balances back into the facility
     * currency, which was the other implementable option: {@code baseAmount} is re-marked at TODAY's
     * rate by limit-service's EOD revaluation pass, while the balances are the sum of postings each
     * converted at the rate in force on its own posting day, so dividing one by the other would
     * produce a plausible figure that is not the drawn amount in any currency. An explicit
     * not-computable bucket beats a plausible wrong number.</p>
     *
     * <p>A node whose native sanctioned amount is ZERO carries no observable rate at all (0 times
     * anything is 0), so parity cannot be established and this returns FALSE. That is the
     * conservative direction on purpose: it costs a zero-sanctioned base-currency line its drawdown
     * ratio — which the labelled bucket then explains — rather than risking a cross-currency ratio
     * stated as a figure. The known residual is the mirror case: a non-base currency whose rate was
     * moved TO exactly 1.0 mid-life would show parity while its older postings were converted at the
     * old rate. That needs a deliberate re-peg to unity and is visible in limit-service's own FX
     * history; it is not reachable by the ordinary multi-currency book this flag exists for.</p>
     */
    private static boolean balancesInFacilityCurrency(Map<String, Object> n, boolean inBase) {
        if (!inBase) {
            return false;       // no base figure at all — the position is excluded upstream anyway
        }
        double nativeAmount = num(n.get("sanctionedAmount"));
        if (nativeAmount == 0.0) {
            return false;       // no observable rate; refuse rather than assume
        }
        // Both sides are the ledger's scale-2 money and toBase() rounds to 2dp, so equality at rate
        // 1.0 is exact; the sub-cent window only absorbs JSON decimal round-tripping.
        return Math.abs(num(n.get("baseAmount")) - nativeAmount) < 0.005;
    }

    // ------------------------------------------------------------------------ helpers

    private static String str(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    /**
     * A JSON boolean, or {@code null} when the producer published no boolean at all — used wherever
     * ABSENT must stay distinguishable from FALSE. The string forms are accepted because a producer
     * may render a flag as text; anything else (a number, an empty string, "yes", a nested object)
     * is NOT guessed at but reported as unknown, which is the answer that makes the caller refuse
     * instead of assume.
     */
    private static Boolean bool(Object v) {
        if (v instanceof Boolean b) return b;
        if (v == null) return null;
        String s = String.valueOf(v).trim();
        if ("true".equalsIgnoreCase(s)) return Boolean.TRUE;
        if ("false".equalsIgnoreCase(s)) return Boolean.FALSE;
        return null;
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
