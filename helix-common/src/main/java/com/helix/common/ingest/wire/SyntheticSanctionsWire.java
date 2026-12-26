package com.helix.common.ingest.wire;

import java.util.List;

/**
 * {@code SYNTH_SANCTIONS_WIRE_1}: a SYNTHETIC real-time sanctions wire shape for the configured {@code SCREENING_RT}
 * domain (U4 lane e). Invented field names — no licensed schema. Envelope: {@link SyntheticWire}; answer:
 * {@link SyntheticScreeningWire}. Sends and requires {@code legalName}.
 */
final class SyntheticSanctionsWire extends SyntheticScreeningWire {

    @Override
    public String code() {
        return "SYNTH_SANCTIONS_WIRE_1";
    }

    @Override
    public String domain() {
        return "SCREENING_RT";
    }

    @Override
    public List<String> sends() {
        return keys("legalName");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("legalName");
    }
}
