package com.helix.portfolio.api;

import com.helix.portfolio.entity.ExportBatch;
import com.helix.portfolio.service.ExportService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Outbound canonical export feeds — ERM (obligor risk), Finance/GL (provision
 * entries), CPR (portfolio composition), CRILC (RBI large credits), plus the ready APIs that
 * push the RATING, CREDIT PROPOSAL, LIMITS and RAROC of record downstream. Idempotent per as-of
 * day; each batch holds the full canonical envelope and is examiner-retrievable.
 *
 * <p>The last four QUOTE a figure owned by another service (risk / decision / limit) and are
 * fail-loud: if a source of truth cannot be read the endpoint answers {@code 502} and NO batch is
 * persisted, because a downstream consumer cannot tell an empty reporting day from an outage.</p>
 */
@RestController
@RequestMapping("/api/exports")
public class ExportController {

    private final ExportService exports;

    public ExportController(ExportService exports) {
        this.exports = exports;
    }

    @PostMapping("/erm")
    public ExportBatch erm(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateErm(actor);
    }

    @PostMapping("/finance-gl")
    public ExportBatch financeGl(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateFinanceGl(actor);
    }

    @PostMapping("/cpr")
    public ExportBatch cpr(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateCpr(actor);
    }

    /**
     * RBI CRILC large-credit feed — borrowers in SMA/NPA at/above the reporting threshold. The feed
     * is deterministic: it recomputes the current-book snapshot for today and refreshes the day's
     * batch in place (see {@link com.helix.portfolio.service.ExportService#generateCrilc}).
     */
    @PostMapping("/crilc")
    public ExportBatch crilc(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateCrilc(actor);
    }

    // ---------------------------------------------------------------- ready APIs (rating / CP / limits / RAROC)

    /**
     * RATING feed — the authoritative grade / PD / LGD / EAD and the capital result computed from
     * it, quoted from risk-service for every booked exposure. 502 (no batch) if risk-service or a
     * rating of record cannot be read.
     */
    @PostMapping("/rating")
    public ExportBatch rating(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateRating(actor);
    }

    /**
     * CREDIT PROPOSAL feed — every credit proposal of record with the named-human decision taken
     * on it, quoted from decision-service and pushed back to the originating CRM. 502 (no batch)
     * if decision-service cannot be read.
     */
    @PostMapping("/credit-proposal")
    public ExportBatch creditProposal(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateCreditProposal(actor);
    }

    /**
     * LIMITS feed — the sanctioned limit tree of every booked deal, quoted from limit-service and
     * pushed to core banking / the product processors. 502 (no batch) if limit-service cannot be
     * read.
     */
    @PostMapping("/limits")
    public ExportBatch limits(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateLimits(actor);
    }

    /**
     * COLLATERAL feed (Theme Q) — every collateral of every booked deal, quoted from origination-service and pushed to
     * core banking's collateral register. X-Actor is required (400 when blank). 502 (no batch) if origination cannot
     * be read for any booked deal.
     */
    @PostMapping("/collateral")
    public ExportBatch collateral(@RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw com.helix.common.web.ApiException.badRequest("X-Actor is required to generate the COLLATERAL feed");
        }
        return exports.generateCollateral(actor.strip());
    }

    /**
     * RAROC feed — the risk-adjusted-return figures of record per booked deal, quoted from
     * risk-service's authoritative pricing. 502 (no batch) if risk-service cannot be read.
     */
    @PostMapping("/raroc")
    public ExportBatch raroc(@RequestHeader(value = "X-Actor", defaultValue = "export.batch") String actor) {
        return exports.generateRaroc(actor);
    }

    @GetMapping("/batches")
    public List<ExportBatch> batches(@RequestParam(required = false) String destination) {
        return exports.list(destination);
    }

    @GetMapping("/batches/{id}")
    public ExportBatch batch(@PathVariable Long id) {
        return exports.get(id);
    }
}
