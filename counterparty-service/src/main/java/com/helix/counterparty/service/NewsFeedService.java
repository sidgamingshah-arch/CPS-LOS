package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.dto.AutoPopulateDtos.RawNewsPayload;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.NewsSignal;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.NewsSignalRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * News / adverse-media feed ({@link SourceSystem#NEWS_MEDIA}) over the canonical ingestion
 * contract. Each ingested story becomes a {@link NewsSignal} — an ADVISORY item raised for a named
 * human to review.
 *
 * <p><b>Why this is a separate lane from screening.</b> Screening hits carry real dispositions and
 * HARD-GATE CDD sign-off (an open hit at/above MEDIUM blocks {@code verifyKyc}). A news aggregator
 * is a far noisier source, so letting it into that lane would either flood the gate or — worse —
 * let an outside feed clear it. Therefore a news signal:</p>
 * <ul>
 *   <li>NEVER creates, clears, reopens or re-dispositions a {@code ScreeningHit} — this service
 *       does not even have the screening repository injected, so it structurally cannot;</li>
 *   <li>NEVER moves a rating, a grade, a PD or a KYC state — it writes only its own row;</li>
 *   <li>is dispositioned by a NAMED HUMAN, audited. {@code REFERRED_TO_COMPLIANCE} is a referral
 *       NOTE: a compliance officer still has to raise a screening hit through the screening path,
 *       which keeps the accountable act inside the lane that owns it.</li>
 * </ul>
 *
 * <p>The relevance score is the vendor's own (clamped); the categorisation is the vendor's label
 * or, absent one, a fixed keyword list in {@link NewsConnector} — no model anywhere, so the ingest
 * is an INPUT event. The judgement of what a story MEANS is left entirely to the human review.</p>
 */
@Service
public class NewsFeedService {

    static final String PENDING_REVIEW = "PENDING_REVIEW";

    /** The closed set of named-human dispositions. None of them touches anything but this row. */
    static final Set<String> DISPOSITIONS = Set.of("NOTED", "NOT_RELEVANT", "REFERRED_TO_COMPLIANCE");

    private final NewsConnector connector;
    private final SourceFeedFetcher fetcher;
    private final CounterpartyRepository counterparties;
    private final NewsSignalRepository signals;
    private final IngestionGuard guard;
    private final AuditService audit;

    public NewsFeedService(NewsConnector connector, SourceFeedFetcher fetcher,
                           CounterpartyRepository counterparties, NewsSignalRepository signals,
                           IngestionGuard guard, AuditService audit) {
        this.connector = connector;
        this.fetcher = fetcher;
        this.counterparties = counterparties;
        this.signals = signals;
        this.guard = guard;
        this.audit = audit;
    }

    /** PUSH: an external caller POSTs a raw news / adverse-media payload. */
    @Transactional
    public Result ingest(Long counterpartyId, Envelope<RawNewsPayload> envelope, String actor) {
        Counterparty cp = counterparties.findById(counterpartyId)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyId));
        String key = envelope == null ? null : envelope.idempotencyKey();
        if (key == null || key.isBlank()) {
            throw ApiException.badRequest("idempotencyKey is required");
        }
        var prior = guard.priorIngestion(SourceSystem.NEWS_MEDIA, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.NEWS_MEDIA, key, prior.get().getCanonicalRef());
        }

        List<String> warnings = new ArrayList<>(connector.validate(envelope.payload()));
        Provenance prov = Provenance.of(SourceSystem.NEWS_MEDIA, envelope.vendor(), key,
                envelope.payloadVersion());
        Canonical.NewsFeed canonical = connector.map(envelope.payload(), prov);

        boolean simulated = SourceFeedFetcher.isSimulated(envelope.vendor());
        int persisted = 0;
        for (Canonical.NewsFeed.Item item : canonical.items()) {
            NewsSignal s = new NewsSignal();
            s.setCounterpartyId(cp.getId());
            s.setCounterpartyReference(cp.getReference());
            s.setHeadline(item.headline());
            s.setSummaryText(item.summary());
            s.setUrl(item.url());
            s.setPublisher(item.publisher());
            s.setPublishedOn(item.publishedOn());
            s.setCategory(item.category());
            s.setSentiment(item.sentiment());
            s.setRelevance(item.relevance());
            s.setAdvisory(true);
            s.setReviewStatus(PENDING_REVIEW);
            s.setSourceSystem(prov.sourceSystem().name());
            s.setSourceVendor(prov.vendor());
            s.setSourceReference(prov.sourceReference());
            s.setPayloadVersion(prov.payloadVersion());
            s.setRetrievedAt(prov.retrievedAt());
            s.setSimulated(simulated);
            s.setIngestedBy(actor);
            signals.save(s);
            persisted++;
        }

        // Consume the idempotency key only when a signal was actually raised. A payload whose
        // stories all lack a headline persists nothing, so burning the key here would swallow the
        // corrected re-send as a replay and lose the stories permanently.
        if (persisted > 0) {
            guard.record(SourceSystem.NEWS_MEDIA, key, cp.getReference(),
                    "ingested %d advisory news signal(s) from %s".formatted(persisted, envelope.vendor()));
        } else {
            warnings.add("no news signal was raised from this payload — the idempotency key was NOT "
                    + "consumed, so a corrected payload can be re-sent under the same key");
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("vendor", String.valueOf(envelope.vendor()));
        detail.put("idempotencyKey", key);
        detail.put("simulated", simulated);
        detail.put("signals", persisted);
        detail.put("advisory", true);
        detail.put("screeningHitsCreated", 0);
        detail.put("warnings", warnings);
        audit.human(actor, "NEWS_INGESTED", "Counterparty", cp.getReference(),
                ("Ingested %d advisory news / adverse-media signal(s) from vendor %s — raised for human "
                        + "review; no screening hit, rating, grade or KYC state created or changed")
                        .formatted(persisted, envelope.vendor()), detail);
        return Result.accepted(SourceSystem.NEWS_MEDIA, key, cp.getReference(),
                "ingested %d advisory news signal(s) — human review required".formatted(persisted), warnings);
    }

    /** PULL: fetch news via the config-gated feed (simulated default, no egress), then ingest. */
    @Transactional
    public Result pull(Long counterpartyId, String actor) {
        Counterparty cp = counterparties.findById(counterpartyId)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyId));
        return ingest(counterpartyId, fetcher.fetchNews(cp.getLegalName(), cp.getReference()), actor);
    }

    @Transactional(readOnly = true)
    public List<NewsSignal> list(Long counterpartyId, boolean pendingOnly) {
        return pendingOnly
                ? signals.findByCounterpartyIdAndReviewStatusOrderByIdDesc(counterpartyId, PENDING_REVIEW)
                : signals.findByCounterpartyIdOrderByIdDesc(counterpartyId);
    }

    /**
     * HUMAN GATE — a named human dispositions one news signal. Writes only this row: no screening
     * hit is created, cleared or reopened, and no rating / grade / KYC state moves.
     */
    @Transactional
    public NewsSignal review(Long signalId, String disposition, String note, String actor) {
        NewsSignal s = signals.findById(signalId)
                .orElseThrow(() -> ApiException.notFound("No news signal: " + signalId));
        String d = SourceValues.upper(disposition);
        if (d == null || !DISPOSITIONS.contains(d)) {
            throw ApiException.badRequest("disposition must be one of " + HumanText.sorted(DISPOSITIONS));
        }
        if (!PENDING_REVIEW.equals(s.getReviewStatus())) {
            throw ApiException.conflict("News signal already reviewed (" + s.getReviewStatus() + ")");
        }
        s.setReviewStatus(d);
        s.setReviewedBy(actor);
        s.setReviewedAt(Instant.now());
        s.setReviewNote(SourceValues.clip(SourceValues.text(note), 1000));
        NewsSignal saved = signals.save(s);
        audit.human(actor, "NEWS_SIGNAL_REVIEWED", "Counterparty", s.getCounterpartyReference(),
                ("News signal #%d dispositioned %s%s")
                        .formatted(signalId, d, "REFERRED_TO_COMPLIANCE".equals(d)
                                ? " — a referral note only; a screening hit, if warranted, is still raised "
                                + "through the screening path by a named human"
                                : " — advisory only; no screening, rating or KYC state changed"),
                Map.of("signalId", signalId, "disposition", d, "category", String.valueOf(s.getCategory()),
                        "screeningHitsCreated", 0, "screeningHitsResolved", 0, "advisory", true));
        return saved;
    }
}
