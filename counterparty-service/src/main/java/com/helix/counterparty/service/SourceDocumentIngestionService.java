package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.AutoPopulateDtos.RawSourceDocumentPayload;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.SourceDocumentLink;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.SourceDocumentLinkRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * DMS integration on the INBOUND side: a document fetched from a source system
 * ({@link SourceSystem#DOCUMENT_STORE}) lands in the platform's EXISTING governed DMS lane with its
 * provenance attached, linked to the counterparty.
 *
 * <p><b>One store, not two.</b> The bytes are handed to {@link DocumentStoreService}, so they end
 * up in the same {@code stored_document} index and the same active {@code DocumentStore} backend
 * (filesystem or S3) as every human upload, with the same SHA-256 integrity hash and the same
 * {@code DOCUMENT_STORED} audit event. This service adds only a {@link SourceDocumentLink} row
 * recording WHICH source system the stored document came from — vendor, source reference, payload
 * version, retrieved-at and the simulated-mode marker — so the provenance is queryable beside the
 * obligor without duplicating the document.</p>
 *
 * <p>A fetched document is EVIDENCE: it moves no figure, satisfies no gate and changes no state.</p>
 */
@Service
public class SourceDocumentIngestionService {

    /** Subject type the DMS row is tagged with, so {@code GET /api/documents?subjectRef=} finds it. */
    static final String SUBJECT_TYPE = "Counterparty";

    private final SourceDocumentConnector connector;
    private final SourceFeedFetcher fetcher;
    private final CounterpartyRepository counterparties;
    private final SourceDocumentLinkRepository links;
    private final DocumentStoreService documents;
    private final IngestionGuard guard;
    private final AuditService audit;

    public SourceDocumentIngestionService(SourceDocumentConnector connector, SourceFeedFetcher fetcher,
                                         CounterpartyRepository counterparties,
                                         SourceDocumentLinkRepository links,
                                         DocumentStoreService documents, IngestionGuard guard,
                                         AuditService audit) {
        this.connector = connector;
        this.fetcher = fetcher;
        this.counterparties = counterparties;
        this.links = links;
        this.documents = documents;
        this.guard = guard;
        this.audit = audit;
    }

    /** PUSH: an external system POSTs a document (base64 bytes) against a counterparty. */
    @Transactional
    public Result ingest(Long counterpartyId, Envelope<RawSourceDocumentPayload> envelope, String actor) {
        Counterparty cp = counterparties.findById(counterpartyId)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyId));
        String key = envelope == null ? null : envelope.idempotencyKey();
        if (key == null || key.isBlank()) {
            throw ApiException.badRequest("idempotencyKey is required");
        }
        var prior = guard.priorIngestion(SourceSystem.DOCUMENT_STORE, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.DOCUMENT_STORE, key, prior.get().getCanonicalRef());
        }

        List<String> warnings = new ArrayList<>(connector.validate(envelope.payload()));
        Provenance prov = Provenance.of(SourceSystem.DOCUMENT_STORE, envelope.vendor(), key,
                envelope.payloadVersion());
        Canonical.FetchedDocument canonical = connector.map(envelope.payload(), prov);

        // The one governed DMS lane — same store, same index, same integrity hash as a human upload.
        StoredDocument stored = documents.store(SUBJECT_TYPE, cp.getReference(), canonical.filename(),
                canonical.contentType(), canonical.content(), actor);

        boolean simulated = SourceFeedFetcher.isSimulated(envelope.vendor());
        SourceDocumentLink link = new SourceDocumentLink();
        link.setCounterpartyId(cp.getId());
        link.setCounterpartyReference(cp.getReference());
        link.setStoredDocumentId(stored.getId());
        link.setDocType(canonical.docType());
        link.setFilename(stored.getFilename());
        link.setContentType(stored.getContentType());
        link.setSizeBytes(stored.getSizeBytes());
        link.setSha256(stored.getSha256());
        link.setAdvisory(true);
        link.setSourceSystem(prov.sourceSystem().name());
        link.setSourceVendor(prov.vendor());
        link.setSourceReference(prov.sourceReference());
        link.setPayloadVersion(prov.payloadVersion());
        link.setRetrievedAt(prov.retrievedAt());
        link.setSimulated(simulated);
        link.setIngestedBy(actor);
        links.save(link);

        guard.record(SourceSystem.DOCUMENT_STORE, key, cp.getReference(),
                "stored source document '%s' (%s) in the DMS as #%d"
                        .formatted(stored.getFilename(), canonical.docType(), stored.getId()));
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("vendor", String.valueOf(envelope.vendor()));
        detail.put("idempotencyKey", key);
        detail.put("simulated", simulated);
        detail.put("docType", canonical.docType());
        detail.put("storedDocumentId", stored.getId());
        detail.put("sha256", stored.getSha256());
        detail.put("sizeBytes", stored.getSizeBytes());
        detail.put("dmsBackend", stored.getStorageBackend());
        detail.put("advisory", true);
        detail.put("warnings", warnings);
        audit.human(actor, "SOURCE_DOCUMENT_INGESTED", "Counterparty", cp.getReference(),
                ("Fetched '%s' (%s) from %s and stored it in the governed DMS as document #%d with its "
                        + "provenance — evidence only, no figure or gate moved")
                        .formatted(stored.getFilename(), canonical.docType(), envelope.vendor(),
                                stored.getId()), detail);
        return Result.accepted(SourceSystem.DOCUMENT_STORE, key, cp.getReference(),
                "stored source document in the DMS as #%d".formatted(stored.getId()), warnings);
    }

    /** PULL: fetch a document from the source feed (simulated default, no egress), then ingest. */
    @Transactional
    public Result pull(Long counterpartyId, String docType, String actor) {
        Counterparty cp = counterparties.findById(counterpartyId)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyId));
        return ingest(counterpartyId,
                fetcher.fetchDocument(cp.getLegalName(), cp.getReference(), docType), actor);
    }

    @Transactional(readOnly = true)
    public List<SourceDocumentLink> list(Long counterpartyId) {
        return links.findByCounterpartyIdOrderByIdDesc(counterpartyId);
    }
}
