package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.web.ApiException;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.RiskNoteDtos.CreateRiskNoteRequest;
import com.helix.risk.dto.RiskNoteDtos.UpdateSectionsRequest;
import com.helix.risk.entity.PricingResult;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RiskNote;
import com.helix.risk.entity.RiskNote.RecommendedAction;
import com.helix.risk.entity.RiskNote.Status;
import com.helix.risk.repo.RatingRepository;
import com.helix.risk.repo.RiskNoteRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * The Independent Risk Note engine (CLoM R1-13). The risk function authors its own
 * qualitative opinion on a credit, then drives it through a governed lifecycle:
 * DRAFT → SUBMITTED → REVIEWED → APPROVED, with REJECTED / REVERSED terminals and a
 * reassign action for the work-item owner.
 *
 * <p><b>Advisory invariant.</b> A risk note is an OPINION record. It reads the
 * authoritative {@link Rating} to snapshot the grade/PD it forms an opinion about, but
 * it makes no write to the rating (or any other authoritative figure). Every gate is a
 * named-human action ({@code audit.human}); an optional AI section draft is stamped
 * {@code audit.ai} and is fail-soft (no external model → the human authors verbatim).
 * Segregation of duties: the reviewer/approver must differ from the author.</p>
 */
@Service
public class RiskNoteService {

    /**
     * Canonical narrative sections of an independent risk note — the risk officer's critique of the
     * CAM. The QUALITATIVE sections are the officer's opinion (optionally AI-drafted); the DETAIL
     * sections (exposure / collateral / RAROC) are grounded verbatim from the deterministic record.
     */
    static final List<String> SECTION_KEYS = List.of(
            "RISK_OPINION", "WAYS_OUT", "KEY_RISKS", "MITIGANTS",
            "EXPOSURE_DETAILS", "COLLATERAL_DETAILS", "RAROC_DETAILS", "RECOMMENDATION");

    /** Qualitative opinion sections the AI may draft (prose) — never the grounded detail sections. */
    private static final List<String> AI_DRAFTABLE = List.of(
            "RISK_OPINION", "WAYS_OUT", "KEY_RISKS", "MITIGANTS", "RECOMMENDATION");

    /** Detail sections assembled DETERMINISTICALLY from upstream figures (never AI-drafted). */
    private static final List<String> DETAIL_SECTIONS = List.of(
            "EXPOSURE_DETAILS", "COLLATERAL_DETAILS", "RAROC_DETAILS");

    private static final Map<String, String> SECTION_BRIEF = Map.of(
            "RISK_OPINION", "the independent risk view on this credit overall, critically appraising the CAM",
            "WAYS_OUT", "a ways-out / SWOT analysis — strengths, weaknesses, opportunities, threats, "
                    + "and the primary + secondary exit routes if the credit deteriorates",
            "KEY_RISKS", "the principal risks (financial, business, structural, ESG)",
            "MITIGANTS", "the mitigants and structural protections that offset those risks",
            "RECOMMENDATION", "the risk function's recommendation and any conditions");

    private final RiskNoteRepository notes;
    private final RatingRepository ratings;
    private final OriginationClient origination;
    private final AuditService audit;
    private final AiGovernanceClient governance;
    private final LlmClient llm;
    private final com.helix.risk.repo.PricingResultRepository pricing;

    public RiskNoteService(RiskNoteRepository notes, RatingRepository ratings, OriginationClient origination,
                           AuditService audit, AiGovernanceClient governance, LlmClient llm,
                           com.helix.risk.repo.PricingResultRepository pricing) {
        this.notes = notes;
        this.ratings = ratings;
        this.origination = origination;
        this.audit = audit;
        this.governance = governance;
        this.llm = llm;
        this.pricing = pricing;
    }

    // ---- create / read ----

    @Transactional
    public RiskNote create(CreateRiskNoteRequest req, String actor) {
        requireActor(actor);
        RiskNote n = new RiskNote();
        n.setRiskNoteRef(generateRef());
        n.setSubjectRef(req.subjectRef().trim());
        n.setStatus(Status.DRAFT);
        n.setAuthor(actor);
        n.setAssignedTo(actor);
        n.setAdvisory(true);
        n.setSections(normaliseSections(req.sections()));
        n.setRecommendedAction(parseAction(req.recommendedAction()));

        // Snapshot the authoritative rating the opinion is formed against (READ-ONLY — never written back).
        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(n.getSubjectRef()).orElse(null);
        if (rating != null) {
            n.setGradeSnapshot(rating.getFinalGrade());
            n.setPdSnapshot(rating.getPd());
        }
        RiskNote saved = notes.save(n);

        audit.human(actor, "RISK_NOTE_CREATED", "Application", saved.getSubjectRef(),
                "Independent risk note %s raised for %s".formatted(saved.getRiskNoteRef(), saved.getSubjectRef()),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "subjectRef", saved.getSubjectRef(),
                        "advisory", true, "gradeSnapshot", String.valueOf(saved.getGradeSnapshot())));
        return saved;
    }

    @Transactional(readOnly = true)
    public RiskNote get(String ref) {
        return notes.findByRiskNoteRef(ref)
                .orElseThrow(() -> ApiException.notFound("No risk note: " + ref));
    }

    @Transactional(readOnly = true)
    public List<RiskNote> list(String subjectRef) {
        if (subjectRef != null && !subjectRef.isBlank()) {
            return notes.findBySubjectRefOrderByIdDesc(subjectRef.trim());
        }
        return notes.findAllByOrderByIdDesc();
    }

    // ---- authoring ----

    /**
     * Author / update the narrative sections while the note is a DRAFT. When
     * {@code aiDraft} is requested and a governed external model is configured, any
     * blank section is drafted by the LLM (advisory, grounded on the authoritative
     * grade/PD, stamped {@code audit.ai}); the human-supplied sections always stand.
     */
    @Transactional
    public RiskNote updateSections(String ref, UpdateSectionsRequest req, String actor) {
        requireActor(actor);
        RiskNote n = get(ref);
        if (n.getStatus() != Status.DRAFT) {
            throw ApiException.conflict("Only a DRAFT risk note can be edited (is " + n.getStatus() + ")");
        }
        Map<String, Object> merged = new LinkedHashMap<>(n.getSections() == null ? Map.of() : n.getSections());
        if (req.sections() != null) {
            req.sections().forEach((k, v) -> {
                if (SECTION_KEYS.contains(k)) merged.put(k, v);
            });
        }
        if (req.recommendedAction() != null && !req.recommendedAction().isBlank()) {
            n.setRecommendedAction(parseAction(req.recommendedAction()));
        }

        List<String> aiDrafted = new ArrayList<>();
        if (Boolean.TRUE.equals(req.aiDraft())) {
            aiDrafted = aiDraftBlankSections(n, merged);
        }
        n.setSections(merged);
        RiskNote saved = notes.save(n);

        audit.human(actor, "RISK_NOTE_SECTIONS_UPDATED", "Application", saved.getSubjectRef(),
                "Sections authored on risk note %s".formatted(saved.getRiskNoteRef()),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "sections", new ArrayList<>(merged.keySet()),
                        "aiDrafted", aiDrafted));
        return saved;
    }

    /**
     * Ground the DETAIL sections (exposure / collateral / RAROC) of a DRAFT note VERBATIM from the
     * deterministic record — the deal envelope (facilities / collateral) and the authoritative
     * pricing. These are quoted figures, not opinion or AI: the officer's critique (RISK_OPINION /
     * WAYS_OUT / KEY_RISKS / MITIGANTS) sits alongside them. Fail-soft when an upstream is unreachable.
     */
    @Transactional
    public RiskNote groundFromDeal(String ref, String actor) {
        requireActor(actor);
        RiskNote n = get(ref);
        if (n.getStatus() != Status.DRAFT) {
            throw ApiException.conflict("Only a DRAFT risk note can be grounded (is " + n.getStatus() + ")");
        }
        Map<String, Object> merged = new LinkedHashMap<>(n.getSections() == null ? Map.of() : n.getSections());
        CreditInputsDto in = null;
        try { in = origination.creditInputs(n.getSubjectRef()); } catch (Exception ignored) { }
        merged.put("EXPOSURE_DETAILS", exposureDetail(in));
        merged.put("COLLATERAL_DETAILS", collateralDetail(in));
        merged.put("RAROC_DETAILS", rarocDetail(n.getSubjectRef()));
        n.setSections(merged);
        RiskNote saved = notes.save(n);
        audit.human(actor, "RISK_NOTE_GROUNDED", "Application", saved.getSubjectRef(),
                "Grounded exposure / collateral / RAROC detail on risk note %s (quoted from the record)"
                        .formatted(saved.getRiskNoteRef()),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "sections", DETAIL_SECTIONS));
        return saved;
    }

    private String exposureDetail(CreditInputsDto in) {
        if (in == null) return "Exposure details unavailable (deal envelope unreachable).";
        StringBuilder sb = new StringBuilder();
        sb.append("Requested exposure ").append(fmtMoney(in.requestedAmount())).append(" ").append(in.currency())
          .append(" (").append(in.facilityType()).append("). ");
        if (in.facilities() != null && !in.facilities().isEmpty()) {
            sb.append(in.facilities().size()).append(" facilit(y/ies): ");
            for (var f : in.facilities()) sb.append(f.facilityType()).append(" ").append(fmtMoney(f.amount())).append("; ");
        }
        return sb.toString().trim();
    }

    private String collateralDetail(CreditInputsDto in) {
        if (in == null) return "Collateral details unavailable.";
        StringBuilder sb = new StringBuilder();
        sb.append("Primary security: ").append(in.collateralType() == null ? "UNSECURED" : in.collateralType())
          .append(" valued ").append(fmtMoney(in.collateralValue())).append(". ");
        if (in.collaterals() != null && !in.collaterals().isEmpty()) {
            sb.append(in.collaterals().size()).append(" collateral item(s): ");
            for (var c : in.collaterals()) sb.append(c.collateralType()).append(" ").append(fmtMoney(c.marketValue())).append("; ");
        }
        if (in.collateralValue() > 0 && in.requestedAmount() > 0) {
            sb.append("Indicative cover ").append(Math.round(in.collateralValue() / in.requestedAmount() * 100.0))
              .append("% of exposure.");
        }
        return sb.toString().trim();
    }

    private String rarocDetail(String ref) {
        PricingResult p = pricing.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(ref).orElse(null);
        if (p == null) return "RAROC not yet computed (pricing pending).";
        return ("RAROC %.1f%% vs hurdle %.1f%% (%s); recommended all-in rate %.2f%%; "
                + "EAD %s, expected loss %s, capital charge %s.")
                .formatted(p.getRaroc() * 100, p.getHurdleRaroc() * 100,
                        p.isBelowHurdle() ? "BELOW hurdle — escalate" : "meets hurdle",
                        p.getRecommendedRate() * 100, fmtMoney(p.getEad()),
                        fmtMoney(p.getExpectedLoss()), fmtMoney(p.getCapitalCharge()));
    }

    private static String fmtMoney(double v) {
        return String.format("%,.0f", v);
    }

    // ---- workflow transitions ----

    /** DRAFT → SUBMITTED. The author submits their note for independent review. */
    @Transactional
    public RiskNote submit(String ref, String actor) {
        requireActor(actor);
        RiskNote n = get(ref);
        if (n.getStatus() != Status.DRAFT) {
            throw ApiException.conflict("Only a DRAFT risk note can be submitted (is " + n.getStatus() + ")");
        }
        n.setStatus(Status.SUBMITTED);
        n.setSubmittedAt(Instant.now());
        RiskNote saved = notes.save(n);
        audit.human(actor, "RISK_NOTE_SUBMITTED", "Application", saved.getSubjectRef(),
                "Risk note %s submitted for review".formatted(saved.getRiskNoteRef()),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "status", saved.getStatus().name()));
        return saved;
    }

    /** SUBMITTED → REVIEWED. SoD: the reviewer must differ from the author. */
    @Transactional
    public RiskNote review(String ref, String actor) {
        requireActor(actor);
        RiskNote n = get(ref);
        if (n.getStatus() != Status.SUBMITTED) {
            throw ApiException.conflict("Only a SUBMITTED risk note can be reviewed (is " + n.getStatus() + ")");
        }
        requireDifferentFromAuthor(n, actor, "review");
        n.setReviewer(actor);
        n.setReviewedAt(Instant.now());
        n.setStatus(Status.REVIEWED);
        RiskNote saved = notes.save(n);
        audit.human(actor, "RISK_NOTE_REVIEWED", "Application", saved.getSubjectRef(),
                "Risk note %s reviewed by %s".formatted(saved.getRiskNoteRef(), actor),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "reviewer", actor));
        return saved;
    }

    /** REVIEWED → APPROVED. SoD: the approver must differ from the author. */
    @Transactional
    public RiskNote approve(String ref, String note, String actor) {
        requireActor(actor);
        RiskNote n = get(ref);
        if (n.getStatus() != Status.REVIEWED) {
            throw ApiException.conflict("Only a REVIEWED risk note can be approved (is " + n.getStatus() + ")");
        }
        requireDifferentFromAuthor(n, actor, "approve");
        if (n.getReviewer() == null || n.getReviewer().isBlank()) {
            n.setReviewer(actor);
        }
        n.setStatus(Status.APPROVED);
        n.setDecidedAt(Instant.now());
        n.setDecisionNote(note);
        RiskNote saved = notes.save(n);
        audit.human(actor, "RISK_NOTE_APPROVED", "Application", saved.getSubjectRef(),
                "Risk note %s approved by %s".formatted(saved.getRiskNoteRef(), actor),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "approver", actor,
                        "recommendedAction", String.valueOf(saved.getRecommendedAction())));
        return saved;
    }

    /** SUBMITTED | REVIEWED → REJECTED. SoD (approver != author) + mandatory reason. */
    @Transactional
    public RiskNote reject(String ref, String reason, String actor) {
        requireActor(actor);
        RiskNote n = get(ref);
        if (n.getStatus() != Status.SUBMITTED && n.getStatus() != Status.REVIEWED) {
            throw ApiException.conflict("Only a SUBMITTED or REVIEWED risk note can be rejected (is " + n.getStatus() + ")");
        }
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A rejection reason is mandatory");
        }
        requireDifferentFromAuthor(n, actor, "reject");
        n.setStatus(Status.REJECTED);
        n.setReviewer(actor);
        n.setDecidedAt(Instant.now());
        n.setDecisionNote(reason);
        RiskNote saved = notes.save(n);
        audit.human(actor, "RISK_NOTE_REJECTED", "Application", saved.getSubjectRef(),
                "Risk note %s rejected by %s: %s".formatted(saved.getRiskNoteRef(), actor, reason),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "reason", reason));
        return saved;
    }

    /** Reassign the work-item owner (non-terminal states only). */
    @Transactional
    public RiskNote reassign(String ref, String toActor, String actor) {
        requireActor(actor);
        if (toActor == null || toActor.isBlank()) {
            throw ApiException.badRequest("A target actor (toActor) is mandatory to reassign");
        }
        RiskNote n = get(ref);
        if (n.getStatus() == Status.APPROVED || n.getStatus() == Status.REJECTED || n.getStatus() == Status.REVERSED) {
            throw ApiException.conflict("A " + n.getStatus() + " risk note cannot be reassigned");
        }
        String from = n.getAssignedTo();
        n.setAssignedTo(toActor.trim());
        RiskNote saved = notes.save(n);
        audit.human(actor, "RISK_NOTE_REASSIGNED", "Application", saved.getSubjectRef(),
                "Risk note %s reassigned %s → %s by %s".formatted(saved.getRiskNoteRef(), from, saved.getAssignedTo(), actor),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "from", String.valueOf(from), "to", saved.getAssignedTo()));
        return saved;
    }

    /** APPROVED → REVERSED. Mandatory reason. A reversal is a record, never a figure change. */
    @Transactional
    public RiskNote reverse(String ref, String reason, String actor) {
        requireActor(actor);
        RiskNote n = get(ref);
        if (n.getStatus() != Status.APPROVED) {
            throw ApiException.conflict("Only an APPROVED risk note can be reversed (is " + n.getStatus() + ")");
        }
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A reversal reason is mandatory");
        }
        n.setStatus(Status.REVERSED);
        n.setReversedAt(Instant.now());
        n.setDecisionNote(reason);
        RiskNote saved = notes.save(n);
        audit.human(actor, "RISK_NOTE_REVERSED", "Application", saved.getSubjectRef(),
                "Risk note %s reversed by %s: %s".formatted(saved.getRiskNoteRef(), actor, reason),
                Map.of("riskNoteRef", saved.getRiskNoteRef(), "reason", reason, "reversedBy", actor));
        return saved;
    }

    // ---- helpers ----

    private void requireActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to act on a risk note");
        }
    }

    private void requireDifferentFromAuthor(RiskNote n, String actor, String action) {
        if (actor != null && actor.equalsIgnoreCase(n.getAuthor())) {
            throw ApiException.forbiddenAutonomy(
                    "The " + action + "er cannot be the author ('" + n.getAuthor()
                    + "') — segregation of duties on an independent risk note");
        }
    }

    private Map<String, Object> normaliseSections(Map<String, Object> in) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (in != null) {
            in.forEach((k, v) -> {
                if (SECTION_KEYS.contains(k)) out.put(k, v);
            });
        }
        return out;
    }

    private RecommendedAction parseAction(String value) {
        if (value == null || value.isBlank()) return null;
        try {
            return RecommendedAction.valueOf(value.trim().toUpperCase());
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Unknown recommendedAction: " + value
                    + " (expected SUPPORT | SUPPORT_WITH_CONDITIONS | DECLINE)");
        }
    }

    private String generateRef() {
        for (int i = 0; i < 8; i++) {
            String ref = "RN-" + UUID.randomUUID().toString().replace("-", "").substring(0, 6).toUpperCase();
            if (!notes.existsByRiskNoteRef(ref)) {
                return ref;
            }
        }
        return "RN-" + UUID.randomUUID().toString().replace("-", "").substring(0, 10).toUpperCase();
    }

    // ---- optional advisory AI section draft (governed LlmClient boundary, fail-soft) ----

    /**
     * Drafts any blank canonical section via the governed LLM boundary, grounded on the
     * authoritative grade/PD snapshot. Prose only — it never invents or changes a figure,
     * and never touches the authoritative rating. Fail-soft: provider {@code none}
     * (default) / an outage leaves the sections exactly as the human left them. Returns
     * the list of section keys the model drafted (empty when nothing was drafted).
     */
    private List<String> aiDraftBlankSections(RiskNote n, Map<String, Object> sections) {
        governance.enforce(AiCapability.COMMENTARY, resolveJurisdiction(n.getSubjectRef()));
        List<String> drafted = new ArrayList<>();
        String model = null;
        String grade = n.getGradeSnapshot();
        double pd = n.getPdSnapshot();
        for (String key : AI_DRAFTABLE) {
            Object existing = sections.get(key);
            if (existing != null && !String.valueOf(existing).isBlank()) {
                continue;   // human-authored — never overwritten
            }
            LlmResult r = safeComplete(LlmRequest.of("risk-note",
                    "You are drafting one ADVISORY section of an INDEPENDENT RISK NOTE for a wholesale credit. "
                    + "capability=risk-note. Draft " + SECTION_BRIEF.getOrDefault(key, key.toLowerCase())
                    + ". Use ONLY the authoritative figures provided; never invent, estimate or change any value, "
                    + "and state that this note is advisory and does NOT change the authoritative rating. "
                    + "Reply with 2-4 sentences of plain prose.",
                    "Section: " + key + "\nAuthoritative grade: " + (grade == null ? "n/a" : grade)
                    + "\nAuthoritative PD: " + pd
                    + "\nRecommended action: " + (n.getRecommendedAction() == null ? "n/a" : n.getRecommendedAction()),
                    n.getSubjectRef()));
            if (r.usable()) {
                sections.put(key, r.text().strip());
                drafted.add(key);
                model = r.model();
            }
        }
        // ATTRIBUTION: audit.ai is correct here and must NOT be rewritten to audit.advisory(..).
        // This event cannot be reached without a model having answered: `drafted` is only ever added
        // to inside `if (r.usable())` above, and `r.usable()` is false for every non-model outcome
        // (LlmResult.notConfigured() on provider 'none', LlmResult.failed(..) on an outage, and an
        // empty/blank completion). So on the shipped default NOTHING is drafted, `drafted` stays
        // empty, and this guard suppresses the event entirely rather than stamping a false AI act.
        // There is no fallback branch to attribute: the deterministic path here is "leave the
        // section as the human left it", which is not an output and is not audited.
        if (!drafted.isEmpty()) {
            audit.ai("risk-note", "RISK_NOTE_AI_DRAFTED", "Application", n.getSubjectRef(),
                    "AI drafted %d advisory section(s) of risk note %s — non-binding, rating unchanged"
                            .formatted(drafted.size(), n.getRiskNoteRef()),
                    Map.of("riskNoteRef", n.getRiskNoteRef(), "drafted", drafted,
                            "llmModel", String.valueOf(model), "advisory", true));
        }
        return drafted;
    }

    /** Best-effort jurisdiction lookup for the governance gate; null → default policy. */
    private String resolveJurisdiction(String subjectRef) {
        try {
            return origination.creditInputs(subjectRef).jurisdiction();
        } catch (Exception e) {
            return null;
        }
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }
}
