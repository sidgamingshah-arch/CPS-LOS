package com.helix.counterparty.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.AutoPopulateDtos.RawGstPayload;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

/**
 * Maps a raw GST / tax-registration payload onto the already-declared canonical
 * {@link Canonical.GstRecord} (PRD §8), wiring up {@link SourceSystem#GST_TAX}.
 *
 * <p>Deterministic mapping, no model in the path. The turnover and filing hygiene are ingested as
 * INPUT/provenance and are NEVER turned into a credit figure, a segment or an MSME classification
 * here — those are regime thresholds that belong in a rule pack, not in a connector. What a tax
 * registration legitimately evidences for the borrower profile becomes an ADVISORY sourced field
 * awaiting a named human's accept.</p>
 */
@Component
public class GstConnector implements Connector<RawGstPayload, Canonical.GstRecord> {

    /** A GSTIN is exactly 15 characters; anything else is retained as provenance only. */
    static final int GSTIN_LENGTH = 15;

    @Override
    public SourceSystem source() {
        return SourceSystem.GST_TAX;
    }

    @Override
    public List<String> validate(RawGstPayload raw) {
        if (raw == null) {
            return List.of("payload is empty");
        }
        List<String> warnings = new ArrayList<>();
        String gstin = SourceValues.text(raw.gstin());
        if (gstin == null) {
            warnings.add("payload missing gstin");
        } else if (gstin.length() != GSTIN_LENGTH) {
            warnings.add("gstin '%s' is not %d characters — retained as provenance only"
                    .formatted(gstin, GSTIN_LENGTH));
        }
        if (raw.turnover() == null) {
            warnings.add("payload missing turnover");
        } else if (raw.turnover() < 0) {
            warnings.add("turnover %.2f is negative".formatted(raw.turnover()));
        }
        if (SourceValues.blank(raw.filingStatus())) {
            warnings.add("payload missing filingStatus");
        }
        if (SourceValues.blank(raw.registrationDate())) {
            warnings.add("payload missing registrationDate");
        } else if (SourceValues.date(raw.registrationDate()) == null) {
            warnings.add("registrationDate '%s' is not an ISO date — dropped".formatted(raw.registrationDate()));
        }
        return warnings;
    }

    @Override
    public Canonical.GstRecord map(RawGstPayload raw, Provenance provenance) {
        if (raw == null) {
            throw ApiException.badRequest("payload is required for a GST / tax-registration ingest");
        }
        return new Canonical.GstRecord(
                SourceValues.upper(raw.gstin()),
                SourceValues.text(raw.tradeName()),
                raw.turnover() == null ? 0.0 : raw.turnover(),
                SourceValues.text(raw.filingStatus()),
                SourceValues.text(raw.taxPeriod()),
                SourceValues.date(raw.registrationDate()),
                provenance);
    }
}
