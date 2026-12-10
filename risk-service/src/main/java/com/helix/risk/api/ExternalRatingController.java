package com.helix.risk.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.risk.dto.ExternalRatingDtos.DecideAuthorisation;
import com.helix.risk.dto.ExternalRatingDtos.ProposeAuthorisation;
import com.helix.risk.dto.ExternalRatingDtos.RawExternalGrade;
import com.helix.risk.service.ExternalRatingService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * The internal-rating-system adapter (roadmap D1; contract in docs/INTEGRATIONS.md). Every write takes a REQUIRED
 * X-Actor (400 when absent — no default name stands in for a person or a system); the person-only gates refuse a
 * SERVICE / AI_AGENT principal 403.
 */
@RestController
@RequestMapping("/api/risk")
public class ExternalRatingController {

    private final ExternalRatingService service;

    public ExternalRatingController(ExternalRatingService service) {
        this.service = service;
    }

    /** The jurisdiction's governed mode: INTERNAL_OF_RECORD or EXTERNAL_OF_RECORD, with its basis. */
    @GetMapping("/rating-system/mode")
    public Map<String, Object> mode(@RequestParam String jurisdiction) {
        return service.mode(jurisdiction);
    }

    /** The system's mandatory inputs against CPS's records (read-only); {@code ready} gates the request. */
    @GetMapping("/{reference}/external-rating/readiness")
    public Map<String, Object> readiness(@PathVariable String reference) {
        return service.readiness(reference);
    }

    /** Send the mapped request to the bank's rating system (person-only, EXTERNAL_RATING_REQUEST). */
    @PostMapping("/{reference}/external-rating/request")
    public Map<String, Object> request(@PathVariable String reference,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.request(reference, actor);
    }

    /** The request / response log: who, when, the payload and response with their sha256. */
    @GetMapping("/{reference}/external-rating/requests")
    public List<Map<String, Object>> requests(@PathVariable String reference) {
        return service.requests(reference);
    }

    /** Every grade ingested for the deal, newest first (verbatim system grade, mapping, PD source, status). */
    @GetMapping("/{reference}/external-ratings")
    public List<Map<String, Object>> externalRatings(@PathVariable String reference) {
        return service.externalRatings(reference);
    }

    /** The rating of record: lane, flag, the figures of record, Helix's challenger and the external grade. */
    @GetMapping("/{reference}/rating-of-record")
    public Map<String, Object> ratingOfRecord(@PathVariable String reference) {
        return service.ratingOfRecord(reference);
    }

    /** The system's inbound push (an asynchronous answer), idempotent on (INTERNAL_RATING_SYSTEM, idempotencyKey). */
    @PostMapping("/external-rating/ingest")
    public Result ingest(@RequestBody Envelope<RawExternalGrade> envelope,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.ingestPush(envelope, actor);
    }

    /** The MAKER proposes an OVERRIDE or a FALLBACK with a documented reason (EXTERNAL_RATING_PROPOSE). */
    @PostMapping("/{reference}/external-rating/authorisations")
    public Map<String, Object> propose(@PathVariable String reference, @RequestBody(required = false) ProposeAuthorisation body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.propose(reference, body, actor);
    }

    /** The CHECKER (never the proposer) authorises or rejects it (EXTERNAL_RATING_AUTHORISE). */
    @PostMapping("/external-rating/authorisations/{id}/decision")
    public Map<String, Object> decide(@PathVariable Long id, @RequestBody(required = false) DecideAuthorisation body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.decide(id, body, actor);
    }

    /** Grade migration: previous vs current external grade per obligor (book-wide without a counterparty). */
    @GetMapping("/external-ratings/migration")
    public Map<String, Object> migration(@RequestParam(required = false) String counterpartyRef) {
        return service.migration(counterpartyRef);
    }
}
