package com.helix.counterparty.api;

import com.helix.counterparty.dto.LifecycleDtos.ClearFlagRequest;
import com.helix.counterparty.dto.LifecycleDtos.DecisionRequest;
import com.helix.counterparty.dto.LifecycleDtos.LifecycleHistoryView;
import com.helix.counterparty.dto.LifecycleDtos.NewBusinessEligibility;
import com.helix.counterparty.dto.LifecycleDtos.ReclassificationView;
import com.helix.counterparty.dto.LifecycleDtos.ReclassifyRequest;
import com.helix.counterparty.dto.LifecycleDtos.RelendRequest;
import com.helix.counterparty.dto.LifecycleDtos.RerateFlagView;
import com.helix.counterparty.service.CounterpartyLifecycleService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Counterparty lifecycle governance API (R10-F): segment reclassification under maker-checker,
 * relending to a closed obligor, the deal re-rate flags a reclassification raises, and the
 * lifecycle-history / new-business-eligibility reads.
 *
 * <p>Every write takes {@code X-Actor} and is stamped on the append-only audit trail.</p>
 */
@RestController
@RequestMapping("/api")
public class CounterpartyLifecycleController {

    private final CounterpartyLifecycleService lifecycle;

    public CounterpartyLifecycleController(CounterpartyLifecycleService lifecycle) {
        this.lifecycle = lifecycle;
    }

    // ---- lifecycle history + new-business gate (reads) ----

    /** The counterparty's lifecycle trail: segment changes, closures, reopenings, open flags. */
    @GetMapping("/counterparties/{id}/lifecycle")
    public LifecycleHistoryView history(@PathVariable Long id) {
        return lifecycle.history(id);
    }

    /**
     * Deterministic new-business gate — published for the deal-booking services to consult before
     * booking a new deal against a counterparty. A CLOSED obligor reports {@code eligible=false}
     * until it has been relent to through the governed reopen below, and every new-business act
     * counterparty-service itself owns is refused meanwhile. Wiring this read into
     * origination-service's application-create path is NOT part of this unit (that file is owned
     * elsewhere), so treat this as the authority, not yet as the enforcement point.
     */
    @GetMapping("/counterparties/{id}/lifecycle/new-business")
    public NewBusinessEligibility newBusiness(@PathVariable Long id) {
        return lifecycle.eligibility(id);
    }

    // ---- segment reclassification (maker-checker) ----

    /** Maker: propose a new segment with a reason. Refused (409) per SEGMENT_RECLASS_POLICY. */
    @PostMapping("/counterparties/{id}/lifecycle/segment/reclassify")
    public ReclassificationView propose(@PathVariable Long id, @Valid @RequestBody ReclassifyRequest req,
                                       @RequestHeader(value = "X-Actor",
                                               defaultValue = "rm.user") String actor) {
        return lifecycle.propose(id, req, actor);
    }

    /**
     * Checker: a DIFFERENT named human approves. The segment moves and every affected deal is
     * flagged for re-rating / re-spreading / review — no authoritative rating, capital number or
     * price is touched.
     */
    @PostMapping("/counterparties/{id}/lifecycle/segment/reclassify/{reclassId}/approve")
    public ReclassificationView approve(@PathVariable Long id, @PathVariable Long reclassId,
                                        @RequestBody(required = false) DecisionRequest req,
                                        @RequestHeader(value = "X-Actor",
                                                defaultValue = "credit.officer") String actor) {
        return lifecycle.approve(id, reclassId, req, actor);
    }

    /** Checker: reject the proposal. Same maker != checker gate as approve. */
    @PostMapping("/counterparties/{id}/lifecycle/segment/reclassify/{reclassId}/reject")
    public ReclassificationView reject(@PathVariable Long id, @PathVariable Long reclassId,
                                       @RequestBody(required = false) DecisionRequest req,
                                       @RequestHeader(value = "X-Actor",
                                               defaultValue = "credit.officer") String actor) {
        return lifecycle.reject(id, reclassId, req, actor);
    }

    @GetMapping("/counterparties/{id}/lifecycle/segment/reclassifications")
    public List<ReclassificationView> reclassifications(@PathVariable Long id) {
        return lifecycle.reclassifications(id);
    }

    // ---- relending to a closed obligor ----

    /**
     * Relend: reopen a CLOSED obligor for new business. Gated on the closure CATEGORY (read from the
     * RELEND_POLICY master — a fraud / negative-list / sanctions closure is refused), maker-checker
     * against the human who closed it, the approver's role, and the existing KYC / borrower-profile
     * freshness rules.
     */
    @PostMapping("/counterparties/{id}/lifecycle/relend")
    public LifecycleHistoryView relend(@PathVariable Long id, @Valid @RequestBody RelendRequest req,
                                       @RequestHeader(value = "X-Actor",
                                               defaultValue = "credit.officer") String actor) {
        return lifecycle.relend(id, req, actor);
    }

    // ---- deal re-rate flags ----

    @GetMapping("/counterparties/{id}/lifecycle/rerate-flags")
    public List<RerateFlagView> flagsFor(@PathVariable Long id) {
        return lifecycle.flagsForCounterparty(id);
    }

    /**
     * Cross-counterparty flag read — the surface risk-service / origination-service consult to learn
     * that a deal's segment basis is stale. Published as a READ rather than written into their
     * tables: the segment is counterparty data, so counterparty-service owns the record of the
     * staleness and the consumer decides what to do about it.
     */
    @GetMapping("/rerate-flags")
    public List<RerateFlagView> flags(@RequestParam(required = false) String applicationRef,
                                      @RequestParam(required = false) String status,
                                      @RequestParam(required = false) Integer limit,
                                      @RequestParam(required = false) Integer page) {
        // A read with no applicationRef spans every obligor in the book, so it is PAGED (newest
        // first, `limit` default 500 / ceiling 2000, 0-based `page`) rather than materialising the
        // whole register on this service's single SQLite connection — the same bound helix-common's
        // audit reads apply. PAGED and not merely capped on purpose: this is the surface
        // risk/origination consult to learn a deal's basis is stale, and a consumer handed a
        // silently clipped first page would conclude the deals it never saw are NOT stale. Walk it
        // (page 0, 1, 2 … until a short page) to sweep the whole register. A read scoped to one
        // application is naturally bounded and is returned whole.
        return lifecycle.searchFlags(applicationRef, status, limit, page);
    }

    /** Human clears a flag once the deal has actually been re-rated / re-spread / reviewed. */
    @PostMapping("/rerate-flags/{flagId}/clear")
    public RerateFlagView clearFlag(@PathVariable Long flagId, @Valid @RequestBody ClearFlagRequest req,
                                    @RequestHeader(value = "X-Actor",
                                            defaultValue = "credit.officer") String actor) {
        return lifecycle.clearFlag(flagId, req, actor);
    }
}
