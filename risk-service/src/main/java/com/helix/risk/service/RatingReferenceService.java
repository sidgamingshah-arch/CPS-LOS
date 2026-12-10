package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.risk.client.RiskMasterClient;
import com.helix.risk.client.RiskMasterClient.MasterRecordDto;
import com.helix.risk.dto.RatingExplainDtos.RecordReferenceRequest;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingReference;
import com.helix.risk.repo.RatingReferenceRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * RISK-ENTITY MANUAL REFERENCE — a named human records an external reference or committee
 * note against a rating as FIRST-CLASS, TYPED, AUDITED data.
 *
 * <p>Before this existed the only homes for such a note were {@code Rating.overrideNote}
 * (which only exists when the grade was overridden, and is a single opaque string) or the
 * narrative of a risk note. Neither is queryable, neither carries the reference's own type /
 * source / as-of date, and neither can be withdrawn without rewriting the record it lives in.</p>
 *
 * <p><b>Invariant.</b> A reference is a record ABOUT the rating: it quotes a read-only
 * snapshot of the grade / PD / model score at record time and writes nothing back. The
 * authoritative {@link Rating} is byte-identical before and after.</p>
 */
@Service
public class RatingReferenceService {

    /**
     * The canonical reference taxonomy. Admin-overridable as DATA: when a
     * {@code RATING_REFERENCE_TYPE} master exists, its ACTIVE record keys are the allowed
     * set; otherwise this built-in list applies (the same conservative-fallback pattern the
     * override-notch limits use, so an unreachable config-service never blocks a human).
     */
    static final Set<String> BUILT_IN_TYPES = new LinkedHashSet<>(List.of(
            "EXTERNAL_RATING", "COMMITTEE_NOTE", "REGULATORY_REFERENCE",
            "INTERNAL_MEMO", "PEER_REFERENCE", "BUREAU_REPORT"));

    private static final String TYPE_MASTER = "RATING_REFERENCE_TYPE";

    private final RatingReferenceRepository references;
    private final RatingRepository ratings;
    private final RiskMasterClient masters;
    private final AuditService audit;

    public RatingReferenceService(RatingReferenceRepository references, RatingRepository ratings,
                                  RiskMasterClient masters, AuditService audit) {
        this.references = references;
        this.ratings = ratings;
        this.masters = masters;
        this.audit = audit;
    }

    @Transactional
    public RatingReference record(String reference, RecordReferenceRequest req, String actor) {
        requireActor(actor);
        if (req == null) {
            throw ApiException.badRequest("A reference body is required");
        }
        if (req.justification() == null || req.justification().isBlank()) {
            throw ApiException.badRequest("A justification is mandatory — a reference without a "
                    + "stated relevance is not a record, it is a note");
        }
        if (req.referenceValue() == null || req.referenceValue().isBlank()) {
            throw ApiException.badRequest("referenceValue is mandatory (the reference's own "
                    + "identifier, grade or citation)");
        }
        String type = resolveType(req.referenceType());
        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElseThrow(() -> ApiException.notFound("No rating for " + reference
                        + " — a reference is recorded AGAINST a rating; score the deal first"));

        RatingReference ref = new RatingReference();
        ref.setApplicationReference(reference);
        ref.setRatingId(rating.getId());
        ref.setReferenceType(type);
        ref.setReferenceLabel(trim(req.referenceLabel()));
        ref.setReferenceValue(trim(req.referenceValue()));
        ref.setReferenceSource(trim(req.referenceSource()));
        ref.setReferenceAsOf(parseDate(req.referenceAsOf()));
        ref.setJustification(req.justification().trim());
        ref.setStatus(RatingReference.RECORDED);
        ref.setRecordedBy(actor);
        ref.setAdvisory(true);
        ref.setGradeSnapshot(rating.getFinalGrade());
        ref.setPdSnapshot(rating.getPd());
        ref.setModelScoreSnapshot(rating.getModelScore());
        RatingReference saved = references.save(ref);

        audit.human(actor, "RATING_REFERENCE_RECORDED", "Application", reference,
                ("%s reference '%s' recorded against rating %d (grade %s, PD %.2f%%) by %s "
                        + "— the rating of record is unchanged")
                        .formatted(type, String.valueOf(saved.getReferenceValue()), rating.getId(),
                                rating.getFinalGrade(), rating.getPd() * 100, actor),
                Map.of("referenceId", saved.getId(), "referenceType", type,
                        "referenceValue", String.valueOf(saved.getReferenceValue()),
                        "referenceSource", String.valueOf(saved.getReferenceSource()),
                        "ratingId", rating.getId(), "gradeSnapshot", rating.getFinalGrade(),
                        "advisory", true));
        return saved;
    }

    @Transactional(readOnly = true)
    public List<RatingReference> list(String reference) {
        return references.findByApplicationReferenceOrderByIdDesc(reference);
    }

    /** The allowed reference taxonomy for the UI (master-driven, built-in fallback). */
    @Transactional(readOnly = true)
    public List<String> types() {
        return List.copyOf(allowedTypes());
    }

    /** Withdraw a reference with a mandatory reason. Still a record — never a deletion. */
    @Transactional
    public RatingReference withdraw(Long id, String reason, String actor) {
        requireActor(actor);
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A reason is mandatory to withdraw a reference");
        }
        RatingReference ref = references.findById(id)
                .orElseThrow(() -> ApiException.notFound("No rating reference " + id));
        if (!RatingReference.RECORDED.equals(ref.getStatus())) {
            throw ApiException.conflict("Reference " + id + " is already " + ref.getStatus());
        }
        ref.setStatus(RatingReference.WITHDRAWN);
        ref.setWithdrawnBy(actor);
        ref.setWithdrawnAt(Instant.now());
        ref.setWithdrawalReason(reason.trim());
        RatingReference saved = references.save(ref);
        audit.human(actor, "RATING_REFERENCE_WITHDRAWN", "Application", ref.getApplicationReference(),
                "%s reference %d withdrawn by %s: %s".formatted(ref.getReferenceType(), id, actor, reason),
                Map.of("referenceId", id, "referenceType", ref.getReferenceType(), "reason", reason));
        return saved;
    }

    // ---- helpers ----

    private String resolveType(String raw) {
        if (raw == null || raw.isBlank()) {
            throw ApiException.badRequest("referenceType is mandatory (one of " + HumanText.list(allowedTypes()) + ")");
        }
        String type = raw.trim().toUpperCase(Locale.ROOT);
        Set<String> allowed = allowedTypes();
        if (!allowed.contains(type)) {
            throw ApiException.badRequest("Unknown referenceType '" + raw + "' — expected one of " + HumanText.list(allowed));
        }
        return type;
    }

    private Set<String> allowedTypes() {
        Set<String> fromMaster = new LinkedHashSet<>();
        for (MasterRecordDto m : masters.listActive(TYPE_MASTER)) {
            if (m.recordKey() != null && !m.recordKey().isBlank()) {
                fromMaster.add(m.recordKey().trim().toUpperCase(Locale.ROOT));
            }
        }
        return fromMaster.isEmpty() ? BUILT_IN_TYPES : fromMaster;
    }

    private static LocalDate parseDate(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        try {
            return LocalDate.parse(raw.trim());
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest("referenceAsOf must be an ISO date (yyyy-MM-dd): " + raw);
        }
    }

    private static String trim(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }

    private static void requireActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named human actor is required to record or withdraw a rating reference");
        }
    }
}
