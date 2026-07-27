package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.ProfileFieldSuggestion;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.ProfileFieldSuggestionRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Advisory borrower-profile prefill suggestions. A confirmed document-intelligence extraction in
 * origination (KYC / constitution / UBO / banking / bureau) routes its parsed borrower-profile
 * fields here as a PENDING {@link ProfileFieldSuggestion}. The profile tab reads these and a human
 * reviews, edits and APPLIES them through the existing audited profile write ({@code PUT /profile}) —
 * which this service never performs.
 *
 * <p><b>Advisory invariant:</b> {@link #suggest} persists a separate advisory entity
 * ({@code advisory = true}) and stamps {@code audit.ai(...)}; it mutates no {@link Counterparty}
 * field and writes no figure of record. {@link #apply} / {@link #dismiss} are human gates that only
 * close the suggestion (the real profile write remains the human submit on the profile screen).</p>
 */
@Service
public class ProfileSuggestionService {

    private final ProfileFieldSuggestionRepository suggestions;
    private final CounterpartyRepository counterparties;
    private final AuditService audit;

    public ProfileSuggestionService(ProfileFieldSuggestionRepository suggestions,
                                    CounterpartyRepository counterparties, AuditService audit) {
        this.suggestions = suggestions;
        this.counterparties = counterparties;
        this.audit = audit;
    }

    /** Persist an advisory prefill suggestion for the counterparty (PENDING). Stamps an AI audit event. */
    @Transactional
    public ProfileFieldSuggestion suggest(String reference, String sourceType, String sourceRef,
                                          Map<String, Object> fields, String actor) {
        Counterparty cp = counterparties.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + reference));
        if (fields == null || fields.isEmpty()) {
            throw ApiException.badRequest("fields are required for a profile prefill suggestion");
        }
        ProfileFieldSuggestion s = new ProfileFieldSuggestion();
        s.setCounterpartyReference(cp.getReference());
        s.setSourceType(sourceType == null || sourceType.isBlank() ? "DOC_INTEL" : sourceType);
        s.setSourceRef(sourceRef);
        s.setStatus("PENDING");
        s.setAdvisory(true);
        s.setFields(new LinkedHashMap<>(fields));
        s.setSuggestedBy(actor);
        ProfileFieldSuggestion saved = suggestions.save(s);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("sourceType", saved.getSourceType());
        detail.put("sourceRef", sourceRef);
        detail.put("fields", saved.getFields().size());
        detail.put("advisory", true);
        detail.put("persistedProfile", false);
        audit.ai("borrower-profile-prefill", "PROFILE_PREFILL_SUGGESTED", "Counterparty", cp.getReference(),
                "Advisory borrower-profile prefill from %s — %d field(s), human apply required (profile write unchanged)"
                        .formatted(saved.getSourceType(), saved.getFields().size()), detail);
        return saved;
    }

    @Transactional(readOnly = true)
    public List<ProfileFieldSuggestion> list(String reference, boolean pendingOnly) {
        return pendingOnly
                ? suggestions.findByCounterpartyReferenceAndStatusOrderByIdDesc(reference, "PENDING")
                : suggestions.findByCounterpartyReferenceOrderByIdDesc(reference);
    }

    /**
     * Human gate: mark a suggestion APPLIED (the profile itself is written by the separate audited
     * {@code PUT /profile} submit). Records the human who accepted the suggestion.
     */
    @Transactional
    public ProfileFieldSuggestion apply(Long id, String actor) {
        ProfileFieldSuggestion s = get(id);
        if (!"PENDING".equals(s.getStatus())) {
            throw ApiException.conflict("Suggestion already " + s.getStatus());
        }
        s.setStatus("APPLIED");
        s.setReviewedBy(actor);
        s.setReviewedAt(Instant.now());
        ProfileFieldSuggestion saved = suggestions.save(s);
        audit.human(actor, "PROFILE_PREFILL_APPLIED", "Counterparty", s.getCounterpartyReference(),
                "Accepted advisory profile prefill #%d (profile written via the human submit)".formatted(id),
                Map.of("suggestionId", id));
        return saved;
    }

    @Transactional
    public ProfileFieldSuggestion dismiss(Long id, String actor) {
        ProfileFieldSuggestion s = get(id);
        if (!"PENDING".equals(s.getStatus())) {
            throw ApiException.conflict("Suggestion already " + s.getStatus());
        }
        s.setStatus("DISMISSED");
        s.setReviewedBy(actor);
        s.setReviewedAt(Instant.now());
        ProfileFieldSuggestion saved = suggestions.save(s);
        audit.human(actor, "PROFILE_PREFILL_DISMISSED", "Counterparty", s.getCounterpartyReference(),
                "Dismissed advisory profile prefill #%d".formatted(id), Map.of("suggestionId", id));
        return saved;
    }

    private ProfileFieldSuggestion get(Long id) {
        return suggestions.findById(id).orElseThrow(() -> ApiException.notFound("No suggestion: " + id));
    }
}
