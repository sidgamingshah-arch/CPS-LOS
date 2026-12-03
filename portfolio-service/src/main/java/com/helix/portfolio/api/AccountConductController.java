package com.helix.portfolio.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.portfolio.dto.IngestDtos.RawAccountConductFeed;
import com.helix.portfolio.service.AccountConductService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/** The core-banking account-conduct feed and its per-obligor read (roadmap D2). */
@RestController
@RequestMapping("/api/portfolio/conduct")
public class AccountConductController {

    private final AccountConductService conduct;

    public AccountConductController(AccountConductService conduct) {
        this.conduct = conduct;
    }

    /** Canonical Envelope from the core-banking system, idempotent on (CORE_BANKING, ACCOUNT_CONDUCT/key). */
    @PostMapping("/ingest/core-banking")
    public Result ingest(@RequestBody Envelope<RawAccountConductFeed> envelope,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return conduct.ingest(envelope, actor);
    }

    /** Every account and period of the obligor, verbatim; {@code stated:false} with the reason when none. */
    @GetMapping("/obligors/{counterpartyRef}")
    public Map<String, Object> obligor(@PathVariable String counterpartyRef) {
        return conduct.obligor(counterpartyRef);
    }

    /** The governed metric definitions (ACCOUNT_CONDUCT_METRIC): code, label, unit, period basis, aggregation. */
    @GetMapping("/metrics")
    public List<Map<String, Object>> metrics() {
        return conduct.definitions();
    }
}
