package com.helix.counterparty.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.web.HumanText;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.counterparty.dto.ExternalRatingDtos.RawExternalRatingPayload;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

/**
 * Maps a raw rating-agency vendor payload onto the canonical {@link Canonical.IssuerRating}
 * (PRD §8), on the same contract as the bureau / screening / registry / news adapters.
 *
 * <p><b>Governance.</b> The connector deliberately does NOT translate the agency's scale value into
 * an internal grade. That translation is the authored {@code EXTERNAL_RATING_EQUIVALENCE} master's
 * job (see {@link ExternalRatingService}) — putting it here would bury a regime parameter in
 * connector code and would let an unknown value be guessed onto a nearby grade.
 *
 * <p><b>Nothing is silently defaulted or reclassified.</b> The rating SCOPE is carried through
 * verbatim (upper-cased) rather than being coerced to {@code ISSUER}: coercing an unrecognised scope
 * would move an instrument-level rating onto the obligor's entity-level version line, where it would
 * supersede the real issuer rating and become the ECRA input of record for the whole obligor. The
 * ingestion service rejects an unsupported scope outright (400). Every dropped or unparseable field
 * surfaces as a warning on the {@code Ingestion.Result}.
 */
@Component
public class ExternalRatingConnector implements Connector<RawExternalRatingPayload, Canonical.IssuerRating> {

    /** Rating scopes this platform models. Anything else is rejected, never reclassified. */
    static final List<String> RATING_TYPES = List.of("ISSUER", "ISSUE");

    /** Scope used when the vendor states none — an unscoped agency rating is entity-level. */
    static final String DEFAULT_RATING_TYPE = "ISSUER";

    @Override
    public SourceSystem source() {
        return SourceSystem.RATING_AGENCY;
    }

    @Override
    public List<String> validate(RawExternalRatingPayload raw) {
        List<String> warnings = new ArrayList<>();
        if (SourceValues.blank(raw.agency())) {
            warnings.add("payload missing agency code");
        }
        if (SourceValues.blank(raw.rating())) {
            warnings.add("payload missing rating value");
        }
        String scope = SourceValues.upper(raw.ratingScope());
        if (scope != null && !RATING_TYPES.contains(scope)) {
            warnings.add("unsupported ratingScope '%s' — must be one of %s".formatted(scope, HumanText.list(RATING_TYPES)));
        }
        if (SourceValues.blank(raw.ratingDate())) {
            warnings.add("payload missing ratingDate");
        } else if (SourceValues.date(raw.ratingDate()) == null) {
            warnings.add("unparseable ratingDate '%s' (expected ISO yyyy-MM-dd)".formatted(raw.ratingDate()));
        }
        if (!SourceValues.blank(raw.observedAt()) && observationAsOf(raw) == null) {
            warnings.add(("unparseable observedAt '%s' (expected an ISO instant) — the source's own "
                    + "observation timestamp is NOT stored").formatted(raw.observedAt()));
        }
        if (DEFAULT_RATING_TYPE.equals(ratingType(raw)) && !SourceValues.blank(raw.instrument())) {
            warnings.add(("instrument '%s' is ignored on an ISSUER-scope rating — an issuer rating is "
                    + "entity-level").formatted(raw.instrument()));
        }
        if (raw.solicited() == null) {
            warnings.add("payload does not state whether the rating is solicited");
        }
        if (SourceValues.blank(raw.outlook())) {
            warnings.add("payload missing outlook");
        }
        return warnings;
    }

    @Override
    public Canonical.IssuerRating map(RawExternalRatingPayload raw, Provenance provenance) {
        String ratingType = ratingType(raw);
        return new Canonical.IssuerRating(
                SourceValues.upper(raw.agency()),
                SourceValues.text(raw.agencyName()),
                SourceValues.text(raw.subject()),
                SourceValues.text(raw.subjectId()),
                SourceValues.text(raw.rating()),
                ratingType,
                // The instrument is carried whenever the vendor sent one; the store drops it for an
                // ISSUER-scope rating so an entity-level rating can never sit on an issue line.
                SourceValues.text(raw.instrument()),
                SourceValues.upper(raw.outlook()),
                SourceValues.upper(raw.action()),
                SourceValues.date(raw.ratingDate()),
                raw.solicited(),
                SourceValues.upper(raw.watch()),
                provenance);
    }

    /** The vendor's scope, verbatim and upper-cased; ISSUER only when the vendor states none. */
    static String ratingType(RawExternalRatingPayload raw) {
        String scope = SourceValues.upper(raw.ratingScope());
        return scope == null ? DEFAULT_RATING_TYPE : scope;
    }

    /** The vendor's own observation instant, or null when absent/unparseable (never invented). */
    static Instant observationAsOf(RawExternalRatingPayload raw) {
        if (raw == null || SourceValues.blank(raw.observedAt())) {
            return null;
        }
        try {
            return Instant.parse(raw.observedAt().trim());
        } catch (RuntimeException e) {
            return null;
        }
    }
}
