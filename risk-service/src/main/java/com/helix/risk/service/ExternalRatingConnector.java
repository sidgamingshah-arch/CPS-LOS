package com.helix.risk.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.ExternalRatingDtos.RawExternalGrade;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Maps the bank rating system's own grade payload onto {@link Canonical.ExternalGrade} (roadmap D1), against the
 * governed {@code INTERNAL_RATING_SYSTEM} record of the system that sent it.
 *
 * <p>The system's scale value is carried VERBATIM; its master-ladder equivalent comes only from the record's
 * authored {@code gradeEquivalence} — a value with no equivalence stays UNMAPPED (null), never a guessed neighbour,
 * and is surfaced as a warning. A PD is taken only when the record says the system publishes one
 * ({@code publishesPd}); one sent anyway is reported and ignored. A hard contract breach (no grade, no external
 * reference, a PD outside (0, 1)) is refused 400 and nothing is stored.</p>
 */
@Component
public class ExternalRatingConnector {

    /** A connector bound to one system's governed definition. */
    public Connector<RawExternalGrade, Canonical.ExternalGrade> forSystem(String systemCode,
                                                                          Map<String, Object> system) {
        Map<String, Object> sys = system == null ? Map.of() : system;
        Map<?, ?> equivalence = sys.get("gradeEquivalence") instanceof Map<?, ?> m ? m : Map.of();
        List<?> scale = sys.get("scale") instanceof List<?> l ? l : List.of();
        boolean publishesPd = !Boolean.FALSE.equals(sys.get("publishesPd"));
        return new Connector<>() {
            @Override
            public SourceSystem source() {
                return SourceSystem.INTERNAL_RATING_SYSTEM;
            }

            @Override
            public List<String> validate(RawExternalGrade raw) {
                if (raw == null) throw ApiException.badRequest("the rating system's payload is empty");
                if (blank(raw.grade())) {
                    throw ApiException.badRequest("the rating system's payload carries no grade");
                }
                if (blank(raw.externalRef())) {
                    throw ApiException.badRequest("the rating system's payload carries no externalRef (its own"
                            + " reference for this rating)");
                }
                if (raw.pd() != null && !(raw.pd() > 0 && raw.pd() < 1)) {
                    throw ApiException.badRequest("the rating system's PD " + raw.pd() + " is not a probability"
                            + " strictly between 0 and 1");
                }
                if (raw.lgd() != null && !(raw.lgd() >= 0 && raw.lgd() <= 1)) {
                    throw ApiException.badRequest("the rating system's LGD " + raw.lgd() + " is not between 0 and 1");
                }
                List<String> w = new ArrayList<>();
                String g = raw.grade().trim();
                if (!scale.isEmpty() && scale.stream().noneMatch(s -> g.equals(String.valueOf(s)))) {
                    w.add("grade " + g + " is not on " + systemCode + "'s declared scale");
                }
                if (equivalence.get(g) == null) {
                    w.add("grade " + g + " has no authored equivalence in INTERNAL_RATING_SYSTEM " + systemCode
                            + ": it is kept UNMAPPED and cannot be a rating of record");
                }
                if (raw.pd() != null && !publishesPd) {
                    w.add(systemCode + " is not declared to publish a PD (publishesPd false): the PD it sent ("
                            + raw.pd() + ") is ignored");
                }
                if (raw.approvalStatus() == null || raw.approvalStatus().isBlank()) {
                    w.add("the system states no approval status for the grade: it is recorded NOT_STATED and does not"
                            + " count as a confirmed rating");
                } else if (!"APPROVED".equalsIgnoreCase(raw.approvalStatus().trim())) {
                    w.add("the system states the grade " + raw.approvalStatus().trim().toUpperCase()
                            + ", not APPROVED: it does not count as a confirmed rating");
                }
                if (raw.ratedAt() != null && parseInstant(raw.ratedAt()) == null) {
                    w.add("ratedAt '" + raw.ratedAt() + "' is not an ISO-8601 instant; the receipt time is used");
                }
                return w;
            }

            @Override
            public Canonical.ExternalGrade map(RawExternalGrade raw, Provenance provenance) {
                String g = raw.grade().trim();
                Object mapped = equivalence.get(g);
                Instant ratedAt = raw.ratedAt() == null ? null : parseInstant(raw.ratedAt());
                return new Canonical.ExternalGrade(systemCode, raw.applicationReference(), raw.counterpartyRef(),
                        raw.requestId(), raw.externalRef().trim(), g, mapped == null ? null : String.valueOf(mapped),
                        publishesPd ? raw.pd() : null, raw.lgd(), raw.rationale(),
                        blank(raw.approvalStatus()) ? null : raw.approvalStatus().trim().toUpperCase(),
                        raw.approvedBy(), ratedAt, raw.modelVersion(), provenance);
            }
        };
    }

    static Instant parseInstant(String s) {
        try {
            return Instant.parse(s.trim());
        } catch (DateTimeParseException e) {
            try {
                return OffsetDateTime.parse(s.trim()).toInstant();
            } catch (DateTimeParseException e2) {
                return null;
            }
        }
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }
}
