package com.helix.counterparty.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.counterparty.dto.ExternalRatingDtos.AcceptanceRequest;
import com.helix.counterparty.dto.ExternalRatingDtos.EcraResolution;
import com.helix.counterparty.dto.ExternalRatingDtos.EquivalenceView;
import com.helix.counterparty.dto.ExternalRatingDtos.RawExternalRatingPayload;
import com.helix.counterparty.dto.ExternalRatingDtos.RegisterView;
import com.helix.counterparty.entity.ExternalRating;
import com.helix.counterparty.service.ExternalRatingIngestionService;
import com.helix.counterparty.service.ExternalRatingService;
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
 * External-rating management for an obligor (R10-I): several concurrent issuer ratings, a provider
 * feed on the canonical inbound contract (PUSH + PULL, simulated provider by default), the
 * config-authored notch equivalence onto the internal master ladder, the human-acceptance gate, and
 * the deterministic ECRA resolution over the existing {@code ECRA_MAPPING} pack.
 *
 * <p>Rows are addressed by COUNTERPARTY REFERENCE, so the register needs no column on the obligor.
 *
 * <p><b>Nothing here moves an authoritative figure.</b> Every write is either an advisory ingest
 * (SYSTEM-stamped) or a human acceptance gate (HUMAN-stamped); the ECRA endpoint is a read-only
 * projection. An obligor with no accepted external rating resolves to nothing, so its capital risk
 * weight is byte-identical to what it was before this register existed.
 */
@RestController
@RequestMapping("/api/external-ratings")
public class ExternalRatingController {

    private final ExternalRatingService service;
    private final ExternalRatingIngestionService ingestion;

    public ExternalRatingController(ExternalRatingService service, ExternalRatingIngestionService ingestion) {
        this.service = service;
        this.ingestion = ingestion;
    }

    // ---- register reads ----

    /** Whole register for an obligor — LIVE plus retained SUPERSEDED rows, newest first. */
    @GetMapping("/{reference}")
    public List<ExternalRating> register(@PathVariable String reference) {
        return service.register(reference);
    }

    /** Only the concurrently LIVE ratings — several agencies coexist here. */
    @GetMapping("/{reference}/live")
    public List<ExternalRating> live(@PathVariable String reference) {
        return service.live(reference);
    }

    /** Counts of live vs retained rows, plus every agency value that stayed UNMAPPED. */
    @GetMapping("/{reference}/summary")
    public RegisterView summary(@PathVariable String reference) {
        return service.summary(reference);
    }

    /** Each LIVE rating re-resolved against the CURRENT equivalence master. */
    @GetMapping("/{reference}/equivalence")
    public List<EquivalenceView> equivalence(@PathVariable String reference) {
        return service.equivalences(reference);
    }

    /**
     * What the {@code ECRA_MAPPING} pack would consume for this obligor: the selected external
     * rating, its internal-ladder equivalent, and the bucket + risk weight the pack states.
     * Read-only — {@code authoritativeCapitalUnchanged} is always true.
     */
    @GetMapping("/{reference}/ecra")
    public EcraResolution ecra(@PathVariable String reference,
                               @RequestParam(required = false, defaultValue = "CORPORATE") String exposureClass) {
        return service.ecra(reference, exposureClass);
    }

    // ---- provider feed (canonical inbound contract) ----

    /** PUSH: ingest a raw rating-agency vendor payload (idempotent, provenance-stamped). */
    @PostMapping("/{reference}/ingest")
    public Result ingest(@PathVariable String reference,
                         @RequestBody Envelope<RawExternalRatingPayload> envelope,
                         @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return ingestion.ingest(reference, envelope, actor);
    }

    /**
     * PULL: fetch one agency's rating through the config-gated source (simulated by default — no
     * egress), then ingest it on the same idempotent path.
     */
    @PostMapping("/{reference}/ingest/pull")
    public Result pull(@PathVariable String reference,
                       @RequestParam(required = false) String agency,
                       @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return ingestion.pull(reference, agency, actor);
    }

    // ---- human gate + config re-resolution ----

    /** Human ACCEPTS a fed rating — the only thing that makes it eligible for the ECRA path. */
    @PostMapping("/records/{id}/accept")
    public ExternalRating accept(@PathVariable Long id,
                                 @RequestBody(required = false) AcceptanceRequest body,
                                 @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        return service.accept(id, actor, body == null ? null : body.note());
    }

    /** Human REJECTS a fed rating — retained as history, never fed to the ECRA path. */
    @PostMapping("/records/{id}/reject")
    public ExternalRating reject(@PathVariable Long id,
                                 @RequestBody(required = false) AcceptanceRequest body,
                                 @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        return service.reject(id, actor, body == null ? null : body.note());
    }

    /**
     * Re-applies the CURRENT equivalence master to every LIVE row's stored snapshot, so an approved
     * re-authoring of the mapping reaches the register without re-fetching from the provider. The
     * re-resolution is deterministic, but it is a WRITE, so the {@code X-Actor} who applied it is
     * persisted on the trail. No authoritative figure moves.
     */
    @PostMapping("/{reference}/equivalence/refresh")
    public List<ExternalRating> refreshEquivalence(
            @PathVariable String reference,
            @RequestHeader(value = "X-Actor", defaultValue = "config.ops") String actor) {
        return service.refreshEquivalence(reference, actor);
    }
}
