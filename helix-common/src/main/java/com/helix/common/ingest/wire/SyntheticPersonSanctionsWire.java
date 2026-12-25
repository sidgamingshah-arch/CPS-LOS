package com.helix.common.ingest.wire;

import java.util.List;

/**
 * {@code SYNTH_PERSON_SANCTIONS_WIRE_1}: a SYNTHETIC person-screening wire shape for the configured
 * {@code SCREENING_RT_PERSON} domain (U4 lane e). Invented field names — no licensed schema. Envelope:
 * {@link SyntheticWire}; answer: {@link SyntheticScreeningWire}. Sends {@code personName} and {@code nationality},
 * requires {@code personName}; never a date of birth (the catalogue refuses to load a mapping that would send one). It is
 * reached only through the individuals screening door (the hub's person-screening fence is unchanged).
 */
final class SyntheticPersonSanctionsWire extends SyntheticScreeningWire {

    @Override
    public String code() {
        return "SYNTH_PERSON_SANCTIONS_WIRE_1";
    }

    @Override
    public String domain() {
        return "SCREENING_RT_PERSON";
    }

    @Override
    public List<String> sends() {
        return keys("personName", "nationality");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("personName");
    }
}
