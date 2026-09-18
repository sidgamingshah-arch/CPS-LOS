package com.helix.counterparty.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.AutoPopulateDtos.RawSourceDocumentPayload;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Base64;
import java.util.List;

/**
 * Maps a raw source-system document payload (base64 bytes, exactly the DMS upload contract) onto
 * the canonical {@link Canonical.FetchedDocument}, wiring up {@link SourceSystem#DOCUMENT_STORE}.
 *
 * <p>The bytes go on to the platform's single governed DMS lane; this connector only validates and
 * decodes. Undecodable content is a hard {@code 400} rather than a warning: unlike a missing
 * optional attribute, there is no partial document to ingest.</p>
 */
@Component
public class SourceDocumentConnector
        implements Connector<RawSourceDocumentPayload, Canonical.FetchedDocument> {

    /** Guard against an unbounded inbound document (the DMS multipart limit is 25MB). */
    static final int MAX_BYTES = 25 * 1024 * 1024;

    @Override
    public SourceSystem source() {
        return SourceSystem.DOCUMENT_STORE;
    }

    @Override
    public List<String> validate(RawSourceDocumentPayload raw) {
        if (raw == null) {
            return List.of("payload is empty");
        }
        List<String> warnings = new ArrayList<>();
        if (SourceValues.blank(raw.docType())) {
            warnings.add("payload missing docType — stored as UNCLASSIFIED");
        }
        if (SourceValues.blank(raw.contentType())) {
            warnings.add("payload missing contentType — stored as application/octet-stream");
        }
        return warnings;
    }

    @Override
    public Canonical.FetchedDocument map(RawSourceDocumentPayload raw, Provenance provenance) {
        if (raw == null || SourceValues.blank(raw.contentBase64())) {
            throw ApiException.badRequest("contentBase64 is required for a source-system document");
        }
        byte[] content;
        try {
            content = Base64.getDecoder().decode(raw.contentBase64().trim());
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("contentBase64 is not valid base64: " + e.getMessage());
        }
        if (content.length == 0) {
            throw ApiException.badRequest("contentBase64 decoded to zero bytes");
        }
        if (content.length > MAX_BYTES) {
            throw ApiException.badRequest("source document is %d bytes, over the %d-byte limit"
                    .formatted(content.length, MAX_BYTES));
        }
        String docType = SourceValues.blank(raw.docType()) ? "UNCLASSIFIED" : SourceValues.upper(raw.docType());
        String filename = SourceValues.blank(raw.filename())
                ? docType.toLowerCase(java.util.Locale.ROOT) + ".txt"
                : SourceValues.clip(raw.filename().trim(), 260);
        String contentType = SourceValues.blank(raw.contentType())
                ? "application/octet-stream"
                : SourceValues.clip(raw.contentType().trim(), 160);
        return new Canonical.FetchedDocument(provenance.sourceReference(), docType, filename,
                contentType, content, provenance);
    }
}
