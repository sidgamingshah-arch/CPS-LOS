package com.helix.portfolio.api;

import com.helix.portfolio.dto.PeerDtos.PeerBenchmarkView;
import com.helix.portfolio.service.PeerCohortService;
import com.helix.portfolio.service.PeerCohortService.SubjectMetrics;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Cross-cutting peer-cohort benchmarking API. One engine, surfaced on many screens (Risk Lab,
 * Pricing Lab, Credit Proposal): benchmark a subject against comparable booked exposures.
 * Deterministic + advisory — never an authoritative figure.
 */
@RestController
@RequestMapping("/api/peers")
public class PeerController {

    private final PeerCohortService peers;

    public PeerController(PeerCohortService peers) {
        this.peers = peers;
    }

    /**
     * Benchmark a subject described by cohort keys + (optional) metrics — for a deal still being
     * assessed (pre-booking), where Risk/Pricing Lab already know its segment/sector/grade + PD/
     * RWA/RAROC. {@code excludeRef} keeps the subject out of its own cohort.
     */
    @GetMapping
    public PeerBenchmarkView adhoc(@RequestParam String segment,
                                   @RequestParam(required = false) String sector,
                                   @RequestParam(required = false) String grade,
                                   @RequestParam(required = false) Double pd,
                                   @RequestParam(required = false) Double lgd,
                                   @RequestParam(required = false) Double ead,
                                   @RequestParam(required = false) Double rwa,
                                   @RequestParam(required = false) Double raroc,
                                   @RequestParam(required = false) Double rate,
                                   @RequestParam(required = false) String excludeRef,
                                   @RequestParam(required = false) String currency,
                                   @RequestHeader(value = "X-Actor", defaultValue = "portfolio.analyst") String actor) {
        return peers.benchmark(excludeRef, segment, sector, grade,
                new SubjectMetrics(pd, lgd, ead, rwa, raroc, rate), currency, actor);
    }

    /** Benchmark a BOOKED subject — cohort keys + metrics auto-filled from the book + RAROC tracking. */
    @GetMapping("/{reference}")
    public PeerBenchmarkView booked(@PathVariable String reference,
                                    @RequestHeader(value = "X-Actor", defaultValue = "portfolio.analyst") String actor) {
        return peers.benchmarkBooked(reference, actor);
    }
}
