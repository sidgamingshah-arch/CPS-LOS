package com.helix.counterparty.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.counterparty.dto.AutoPopulateDtos.AutoPopulateRun;
import com.helix.counterparty.dto.AutoPopulateDtos.FieldReviewRequest;
import com.helix.counterparty.dto.AutoPopulateDtos.NewsReviewRequest;
import com.helix.counterparty.dto.AutoPopulateDtos.RawGstPayload;
import com.helix.counterparty.dto.AutoPopulateDtos.RawNewsPayload;
import com.helix.counterparty.dto.AutoPopulateDtos.RawRegistryPayload;
import com.helix.counterparty.dto.AutoPopulateDtos.RawSourceDocumentPayload;
import com.helix.counterparty.entity.NewsSignal;
import com.helix.counterparty.entity.SourceDocumentLink;
import com.helix.counterparty.entity.SourcedProfileField;
import com.helix.counterparty.service.NewsFeedService;
import com.helix.counterparty.service.ProfileAutoPopulateService;
import com.helix.counterparty.service.SourceDocumentIngestionService;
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
 * Source-system AUTO-POPULATE, inbound DMS and NEWS endpoints for a counterparty (PRD §8), all on
 * the canonical ingestion contract with PUSH (an external caller POSTs a raw vendor payload) and
 * PULL (Helix fetches out — SIMULATED by default so every feed is demoable with no external
 * system, live via {@code helix.<feed>.base-url}).
 *
 * <p>Every ingest is ADVISORY input carrying provenance. Nothing on this controller writes an
 * authoritative figure or state; the only authoritative write in the whole surface is
 * {@code POST /autopopulate/fields/{id}/accept} — a named human accepting one sourced value into
 * the borrower profile.</p>
 */
@RestController
@RequestMapping("/api/counterparties")
public class AutoPopulateController {

    private final ProfileAutoPopulateService autoPopulate;
    private final SourceDocumentIngestionService sourceDocuments;
    private final NewsFeedService news;

    public AutoPopulateController(ProfileAutoPopulateService autoPopulate,
                                  SourceDocumentIngestionService sourceDocuments, NewsFeedService news) {
        this.autoPopulate = autoPopulate;
        this.sourceDocuments = sourceDocuments;
        this.news = news;
    }

    // ---- auto-populate: corporate registry ----

    /** PUSH: ingest a raw corporate-registry payload (idempotent, provenance-stamped). */
    @PostMapping("/{id}/ingest/registry")
    public Result ingestRegistry(@PathVariable Long id, @RequestBody Envelope<RawRegistryPayload> envelope,
                                 @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.ingestRegistry(id, envelope, actor);
    }

    /** PULL: fetch a registry record via the config-gated feed (simulated default), then ingest. */
    @PostMapping("/{id}/ingest/registry/pull")
    public Result pullRegistry(@PathVariable Long id,
                               @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.pullRegistry(id, actor);
    }

    // ---- auto-populate: GST / tax ----

    /** PUSH: ingest a raw GST / tax-registration payload (idempotent, provenance-stamped). */
    @PostMapping("/{id}/ingest/gst")
    public Result ingestGst(@PathVariable Long id, @RequestBody Envelope<RawGstPayload> envelope,
                            @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.ingestGst(id, envelope, actor);
    }

    /** PULL: fetch a tax registration via the config-gated feed (simulated default), then ingest. */
    @PostMapping("/{id}/ingest/gst/pull")
    public Result pullGst(@PathVariable Long id,
                          @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.pullGst(id, actor);
    }

    // ---- auto-populate: run + review ----

    /**
     * The headline action: pull registry + tax + bureau and derive every advisory profile field in
     * one call. Writes ZERO authoritative profile fields — {@code profileFieldsWritten} is 0 by
     * construction and every sourced field lands PENDING for a human.
     */
    @PostMapping("/{id}/autopopulate")
    public AutoPopulateRun run(@PathVariable Long id,
                               @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.autoPopulate(id, actor);
    }

    /** Derive advisory profile fields from the latest ALREADY-ingested bureau report. */
    @PostMapping("/{id}/autopopulate/bureau")
    public Result deriveBureau(@PathVariable Long id,
                               @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.deriveBureauFields(id, actor);
    }

    /** Sourced profile fields with per-field provenance. {@code all=true} includes closed rows. */
    @GetMapping("/{id}/autopopulate/fields")
    public List<SourcedProfileField> fields(@PathVariable Long id,
                                            @RequestParam(defaultValue = "false") boolean all) {
        return autoPopulate.list(id, !all);
    }

    /** The closed whitelist of borrower-profile fields any source feed may ever propose. */
    @GetMapping("/autopopulate/populatable-fields")
    public List<String> populatableFields() {
        return autoPopulate.populatableFields();
    }

    /** HUMAN GATE: accept one sourced value into the authoritative borrower profile. */
    @PostMapping("/autopopulate/fields/{fieldId}/accept")
    public SourcedProfileField accept(@PathVariable Long fieldId,
                                      @RequestBody(required = false) FieldReviewRequest req,
                                      @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.accept(fieldId, req == null ? null : req.note(), actor);
    }

    /** HUMAN GATE: reject one sourced value — no profile field is written. */
    @PostMapping("/autopopulate/fields/{fieldId}/reject")
    public SourcedProfileField reject(@PathVariable Long fieldId,
                                      @RequestBody(required = false) FieldReviewRequest req,
                                      @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return autoPopulate.reject(fieldId, req == null ? null : req.note(), actor);
    }

    // ---- inbound DMS ----

    /** PUSH: an external system POSTs a document (base64) — stored in the governed DMS with provenance. */
    @PostMapping("/{id}/ingest/document")
    public Result ingestDocument(@PathVariable Long id,
                                 @RequestBody Envelope<RawSourceDocumentPayload> envelope,
                                 @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return sourceDocuments.ingest(id, envelope, actor);
    }

    /** PULL: fetch a document from the source feed (simulated default), then store it in the DMS. */
    @PostMapping("/{id}/ingest/document/pull")
    public Result pullDocument(@PathVariable Long id,
                               @RequestParam(required = false) String docType,
                               @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return sourceDocuments.pull(id, docType, actor);
    }

    /** Documents fetched from source systems for this counterparty, with their provenance. */
    @GetMapping("/{id}/source-documents")
    public List<SourceDocumentLink> listSourceDocuments(@PathVariable Long id) {
        return sourceDocuments.list(id);
    }

    // ---- news / adverse media ----

    /** PUSH: ingest a raw news / adverse-media payload (idempotent, provenance-stamped). */
    @PostMapping("/{id}/ingest/news")
    public Result ingestNews(@PathVariable Long id, @RequestBody Envelope<RawNewsPayload> envelope,
                             @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return news.ingest(id, envelope, actor);
    }

    /** PULL: fetch news via the config-gated feed (simulated default, no egress), then ingest. */
    @PostMapping("/{id}/ingest/news/pull")
    public Result pullNews(@PathVariable Long id,
                           @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return news.pull(id, actor);
    }

    /** Advisory news signals for a counterparty. {@code all=true} includes reviewed items. */
    @GetMapping("/{id}/news")
    public List<NewsSignal> newsSignals(@PathVariable Long id,
                                       @RequestParam(defaultValue = "false") boolean all) {
        return news.list(id, !all);
    }

    /**
     * HUMAN GATE: disposition one news signal (NOTED / NOT_RELEVANT / REFERRED_TO_COMPLIANCE).
     * Touches nothing but the signal — no screening hit, rating, grade or KYC state moves.
     */
    @PostMapping("/news/{signalId}/review")
    public NewsSignal reviewNews(@PathVariable Long signalId, @RequestBody NewsReviewRequest req,
                                 @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return news.review(signalId, req == null ? null : req.disposition(),
                req == null ? null : req.note(), actor);
    }
}
