package com.helix.counterparty.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.AutoPopulateDtos.RawRegistryPayload;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

/**
 * Maps a raw corporate-registry payload onto the already-declared canonical
 * {@link Canonical.RegistryRecord} (PRD §8), wiring up {@link SourceSystem#CORPORATE_REGISTRY}.
 *
 * <p>Registry data is ingested as INPUT/provenance only. The mapping is deterministic — no model
 * sits in this path — and it creates no rating, no grade and no authoritative profile value:
 * downstream, every mapped attribute becomes an ADVISORY {@code SourcedProfileField} awaiting a
 * named human's accept. Missing / unusable optional fields surface as warnings, never a silent drop.</p>
 */
@Component
public class RegistryConnector implements Connector<RawRegistryPayload, Canonical.RegistryRecord> {

    @Override
    public SourceSystem source() {
        return SourceSystem.CORPORATE_REGISTRY;
    }

    @Override
    public List<String> validate(RawRegistryPayload raw) {
        if (raw == null) {
            return List.of("payload is empty");
        }
        List<String> warnings = new ArrayList<>();
        if (SourceValues.blank(raw.companyName())) {
            warnings.add("payload missing companyName");
        }
        if (SourceValues.blank(raw.cin())) {
            warnings.add("payload missing cin (registration number)");
        }
        LocalDate incorporated = SourceValues.date(raw.dateOfIncorporation());
        if (SourceValues.blank(raw.dateOfIncorporation())) {
            warnings.add("payload missing dateOfIncorporation");
        } else if (incorporated == null) {
            warnings.add("dateOfIncorporation '%s' is not an ISO date — dropped".formatted(raw.dateOfIncorporation()));
        } else if (incorporated.isAfter(LocalDate.now())) {
            warnings.add("dateOfIncorporation '%s' is in the future".formatted(raw.dateOfIncorporation()));
        }
        if (SourceValues.blank(raw.registrationAuthority())) {
            warnings.add("payload missing registrationAuthority (issuing registry office)");
        }
        if (SourceValues.blank(raw.placeOfIncorporation())) {
            warnings.add("payload missing placeOfIncorporation");
        }
        if (SourceValues.blank(raw.registeredAddress())) {
            warnings.add("payload missing registeredAddress");
        }
        if (SourceValues.blank(raw.companyStatus())) {
            warnings.add("payload missing companyStatus");
        }
        return warnings;
    }

    @Override
    public Canonical.RegistryRecord map(RawRegistryPayload raw, Provenance provenance) {
        if (raw == null) {
            throw ApiException.badRequest("payload is required for a corporate-registry ingest");
        }
        List<Canonical.RegistryRecord.Director> directors = new ArrayList<>();
        if (raw.directors() != null) {
            for (RawRegistryPayload.RawDirector d : raw.directors()) {
                if (d == null || SourceValues.blank(d.name())) continue;
                directors.add(new Canonical.RegistryRecord.Director(SourceValues.text(d.name()),
                        SourceValues.text(d.designation())));
            }
        }
        return new Canonical.RegistryRecord(
                SourceValues.text(raw.companyName()),
                SourceValues.upper(raw.cin()),
                SourceValues.text(raw.companyClass()),
                SourceValues.date(raw.dateOfIncorporation()),
                SourceValues.text(raw.companyStatus()),
                SourceValues.text(raw.registrationAuthority()),
                SourceValues.text(raw.placeOfIncorporation()),
                SourceValues.text(raw.registeredAddress()),
                SourceValues.upper(raw.country()),
                directors,
                // Registries publish shareholding separately from the company master; this feed
                // carries none, so the declared-ownership edge list stays empty rather than guessed.
                List.of(),
                provenance);
    }
}
