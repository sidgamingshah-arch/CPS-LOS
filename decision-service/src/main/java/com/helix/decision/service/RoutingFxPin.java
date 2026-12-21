package com.helix.decision.service;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * PINS THE FX SNAPSHOT A CREDIT DECISION WAS ROUTED ON (the refute round's deferred decision half).
 *
 * <p>Routing converts every facility into the DoA matrix's currency at limit-service's FX table. The decision
 * used to record only that the table was the source ({@code fxSource}); limit-service's table moves (an in-band
 * refresh, an approved maker-checker proposal), so a routed decision could not say WHICH rates it was routed
 * at. This reads the FX view ({@code GET /api/limits/eod/fx}: {@code snapshotVersion} plus each currency's
 * provenance — method, version, who wrote it, who approved it) once, after the routing quotes, and:</p>
 * <ul>
 *   <li><b>refuses (409 {@code FX_RATE_UNGOVERNED})</b> a conversion leg whose rate carries no provenance or
 *       a method other than {@code SEED}, {@code IN_BAND_REFRESH} (a role-gated refresh inside the day band)
 *       or {@code MAKER_CHECKER} (an approved proposal) — the authority tier must not rest on a rate nobody
 *       authorised;</li>
 *   <li><b>refuses (409 {@code FX_MOVED_DURING_ROUTING})</b> when a rate cited on a facility line is not the
 *       rate the pinned snapshot gives — the table moved between the quote and the pin, so the pin would not
 *       describe the figure the matrix was evaluated on; re-routing reads one consistent table;</li>
 *   <li>otherwise returns the pin for {@code routingBasis.fxSnapshot}: source, base, {@code snapshotVersion},
 *       and per leg {rate, method, version, refreshedBy, approvedBy, proposalId, refreshedAt}.</li>
 * </ul>
 * The view is unreadable → 409, as the routing quote itself is (no route without its evidence). Nothing here
 * writes; it is called before the decision row exists.
 */
@Component
public class RoutingFxPin {

    private static final Logger log = LoggerFactory.getLogger(RoutingFxPin.class);

    /** The provenance methods limit-service writes for a governed rate; anything else is refused. */
    static final Set<String> AUTHORISED_METHODS = Set.of("SEED", "IN_BAND_REFRESH", "MAKER_CHECKER");

    private final RestClient client;

    public RoutingFxPin(@Value("${helix.limit-service.base-url}") String baseUrl) {
        this.client = HelixRestClients.build("decision.limit", baseUrl);
    }

    /**
     * @param reference      the deal being routed (for the refusal message)
     * @param legs           every currency that took part in a conversion (both sides of each pair)
     * @param matrixCurrency the currency the facilities were converted INTO
     * @param lines          the deal's facility evidence lines ({@code currency}, {@code fxRate}) to cross-check
     */
    public Map<String, Object> pin(String reference, Set<String> legs, String matrixCurrency,
                                   List<Map<String, Object>> lines) {
        JsonNode view;
        try {
            view = client.get().uri("/api/limits/eod/fx").retrieve().body(JsonNode.class);
        } catch (Exception e) {
            log.warn("limit-service /eod/fx unavailable while pinning the routing FX snapshot for {} ({})",
                    reference, e.getMessage());
            throw ApiException.conflict("Cannot route " + reference + ": limit-service's FX view could not be read"
                    + " to pin the snapshot the exposure was converted at (" + UpstreamErrors.reason("limit-service", e) + ")");
        }
        if (view == null || view.path("rates").isMissingNode() || !view.path("snapshotVersion").canConvertToLong()) {
            throw ApiException.conflict("Cannot route " + reference + ": limit-service's FX view carries no"
                    + " snapshotVersion / rates, so the FX snapshot the deal was routed at cannot be pinned");
        }
        JsonNode rates = view.path("rates");
        JsonNode provenance = view.path("provenance");
        Map<String, Object> pinnedLegs = new LinkedHashMap<>();
        for (String ccy : new TreeSet<>(legs)) {
            JsonNode p = provenance.path(ccy);
            String method = p.path("method").isTextual() ? p.path("method").asText() : null;
            if (method == null || !AUTHORISED_METHODS.contains(method.toUpperCase(Locale.ROOT))) {
                throw ApiException.conflict("FX_RATE_UNGOVERNED: cannot route " + reference + " — limit-service's "
                        + ccy + " rate " + (method == null ? "carries no provenance" : "was written by method " + method)
                        + "; a deal is routed only on a rate that is the SEED or an authorised write"
                        + " (" + HumanText.sorted(AUTHORISED_METHODS) + ")");
            }
            Map<String, Object> leg = new LinkedHashMap<>();
            leg.put("rate", rates.path(ccy).isNumber() ? rates.path(ccy).asDouble() : null);
            leg.put("method", method);
            leg.put("version", p.path("version").canConvertToLong() ? p.path("version").asLong() : null);
            leg.put("refreshedBy", text(p, "refreshedBy"));
            leg.put("approvedBy", text(p, "approvedBy"));
            leg.put("proposalId", text(p, "proposalId"));
            leg.put("refreshedAt", text(p, "refreshedAt"));
            pinnedLegs.put(ccy, leg);
        }
        // The quotes and this view are two reads: prove they saw the same table, line by line.
        double toRate = rates.path(matrixCurrency).asDouble(0.0);
        for (Map<String, Object> line : lines == null ? List.<Map<String, Object>>of() : lines) {
            Object c = line.get("currency");
            Object r = line.get("fxRate");
            if (!(c instanceof String ccy) || !(r instanceof Number cited)) continue;
            String norm = ccy.trim().toUpperCase(Locale.ROOT);
            if (norm.equals(matrixCurrency)) continue;
            double fromRate = rates.path(norm).asDouble(0.0);
            double pinned = toRate == 0.0 ? Double.NaN : fromRate / toRate;
            if (!(Math.abs(pinned - cited.doubleValue()) <= 1e-12 * Math.max(1.0, Math.abs(pinned)))) {
                throw ApiException.conflict("FX_MOVED_DURING_ROUTING: cannot route " + reference + " — facility "
                        + line.get("reference") + " was converted at " + cited + " but limit-service's FX snapshot v"
                        + view.path("snapshotVersion").asLong() + " gives " + pinned + " for " + norm + ">"
                        + matrixCurrency + "; the table moved while routing — route again");
            }
        }
        Map<String, Object> pin = new LinkedHashMap<>();
        pin.put("source", DoaExposure.FX_SOURCE);
        pin.put("base", text(view, "base"));
        pin.put("snapshotVersion", view.path("snapshotVersion").asLong());
        pin.put("lastRefreshedAt", text(view, "lastRefreshedAt"));
        pin.put("lastRefreshedBy", text(view, "lastRefreshedBy"));
        pin.put("legs", pinnedLegs);
        pin.put("rule", "every conversion leg is SEED or an authorised write (" + HumanText.sorted(AUTHORISED_METHODS) + ")"
                + "; the cited facility rates equal this snapshot's");
        return pin;
    }

    private static String text(JsonNode n, String field) {
        JsonNode v = n.path(field);
        return v.isMissingNode() || v.isNull() ? null : v.asText();
    }
}
