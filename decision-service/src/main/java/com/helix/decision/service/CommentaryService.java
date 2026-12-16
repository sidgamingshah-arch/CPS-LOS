package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.llm.Abstention;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptFence;
import com.helix.common.llm.PromptSafety;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.CollateralViewDto;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.entity.ProposalCommentary;
import com.helix.decision.repo.ProposalCommentaryRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * AI narrative commentary for credit-proposal sections (PRD AI commentary).
 * Grounded narrative drafted from the deal envelope, the authoritative rating, the
 * spread ratios, and the deal structure. Always advisory and never auto-applied —
 * the figure path remains untouched and the proposal is generated separately. The
 * reviewer can tie any line in the narrative back to a source via {@code sources}.
 */
@Service
public class CommentaryService {

    private static final Set<String> SECTIONS = Set.of(
            "industry_outlook", "management_quality", "financial_commentary",
            "structure_commentary", "risk_commentary");

    /** G1: the row lock behind this service's human decision gates on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private final ProposalCommentaryRepository repo;
    private final UpstreamClient upstream;
    private final AuditService audit;
    private final com.helix.common.governance.AiGovernanceClient governance;
    private final LlmClient llm;

    private final org.springframework.transaction.support.TransactionTemplate tx;

    public CommentaryService(ProposalCommentaryRepository repo, UpstreamClient upstream, AuditService audit,
                             com.helix.common.governance.AiGovernanceClient governance, LlmClient llm,
                             org.springframework.transaction.PlatformTransactionManager txm) {
        this.repo = repo;
        this.upstream = upstream;
        this.audit = audit;
        this.governance = governance;
        this.llm = llm;
        this.tx = new org.springframework.transaction.support.TransactionTemplate(txm);
    }

    /**
     * The built-in drafter as the labelled OFFLINE FALLBACK for AI CAM (module step 4): the deterministic
     * composers only, never the optional model reword, so this path never calls a model. Rows carry
     * source BUILT_IN_FALLBACK and the trail records SYSTEM/engine with modelCall=false. Not
     * transactional: the upstream reads and the governance check happen first, then one short write.
     */
    public ProposalCommentary draftFallback(String reference, String section, String hint, String actor,
                                            String fallbackReason) {
        if (section == null || !SECTIONS.contains(section.toLowerCase())) {
            throw ApiException.badRequest("section must be one of " + HumanText.list(SECTIONS));
        }
        String s = section.toLowerCase();
        DealEnvelopeDto env = upstream.envelope(reference);
        governance.enforce(com.helix.common.governance.AiCapability.COMMENTARY,
                env == null ? null : env.jurisdiction());
        RiskSummaryDto rs;
        try { rs = upstream.riskSummary(reference); } catch (Exception e) { rs = null; }
        Map<String, Object> sources = new LinkedHashMap<>();
        List<String> bullets = new ArrayList<>();
        String narrative = compose(s, env, rs, sources, bullets);
        if (hint != null && !hint.isBlank()) {
            narrative = narrative + " Reviewer hint: " + hint + ".";
            sources.put("reviewer_hint", hint);
        }
        sources.put("fallback", true);
        sources.put("fallbackFor", "ai-cam");
        sources.put("fallbackReason", fallbackReason);
        final String text = narrative;
        final double confidence = rs == null ? 0.65 : 0.78;
        return tx.execute(st -> {
            ProposalCommentary c = new ProposalCommentary();
            c.setApplicationReference(reference);
            c.setSection(s);
            c.setNarrative(text);
            c.setBulletPoints(bullets);
            c.setSources(sources);
            c.setConfidence(confidence);
            c.setAdvisory(true);
            c.setLlmDrafted(false);
            c.setStatus("DRAFT");
            c.setDraftedBy(actor);
            c.setSource("BUILT_IN_FALLBACK");
            ProposalCommentary saved = repo.save(c);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("section", s);
            detail.put("advisory", true);
            detail.put("confidence", confidence);
            detail.put("fallback", true);
            detail.put("fallbackFor", "ai-cam");
            detail.put("fallbackReason", fallbackReason);
            detail.put("requestedBy", actor);
            detail.put("commentaryId", saved.getId());
            audit.advisory(false, "proposal-commentary", "COMMENTARY_DRAFTED", "Application", reference,
                    "Drafted '%s' commentary with the built-in drafter (offline fallback for AI CAM: %s)"
                            .formatted(s, fallbackReason), detail);
            return saved;
        });
    }

    private String compose(String s, DealEnvelopeDto env, RiskSummaryDto rs, Map<String, Object> sources,
                           List<String> bullets) {
        return switch (s) {
            case "industry_outlook" -> draftIndustry(env, sources, bullets);
            case "management_quality" -> draftManagement(env, sources, bullets);
            case "financial_commentary" -> draftFinancials(env, rs, sources, bullets);
            case "structure_commentary" -> draftStructure(env, sources, bullets);
            case "risk_commentary" -> draftRisk(env, rs, sources, bullets);
            default -> "";
        };
    }

    private static void refuseModuleRows(ProposalCommentary c) {
        if ("AICAM".equals(c.getSource()) || "BUILT_IN_FALLBACK".equals(c.getSource())) {
            throw ApiException.conflict(("AICAM".equals(c.getSource()) ? "AI CAM narrative" : "A built-in fallback draft")
                    + " is reviewed at /api/aicam/narratives/" + c.getId() + "/review (a named X-Actor is required)");
        }
    }

    @Transactional
    public ProposalCommentary draft(String reference, String section, String hint, String actor) {
        if (section == null || !SECTIONS.contains(section.toLowerCase())) {
            throw ApiException.badRequest("section must be one of " + HumanText.list(SECTIONS));
        }
        String s = section.toLowerCase();
        DealEnvelopeDto env = upstream.envelope(reference);
        governance.enforce(com.helix.common.governance.AiCapability.COMMENTARY,
                env == null ? null : env.jurisdiction());
        RiskSummaryDto rs;
        try { rs = upstream.riskSummary(reference); } catch (Exception e) { rs = null; }

        Map<String, Object> sources = new LinkedHashMap<>();
        List<String> bullets = new ArrayList<>();
        List<Abstention> abstentions = new ArrayList<>();
        // C1 / C3 POLICY_BLOCK: a reviewer hint that carries an instruction (approve this, set the grade, change
        // a role, send a file somewhere) is not applied — not to the deterministic draft and not to the model —
        // and the draft says so. The hint is still the reviewer's own text; it is simply not obeyed.
        String usableHint = hint;
        if (hint != null && !hint.isBlank() && PromptSafety.suspicious(hint)) {
            List<String> sig = PromptSafety.scan(hint).stream()
                    .filter(x -> PromptSafety.DIRECTIVES.contains(x) || PromptSafety.FENCE_BREAKOUT.equals(x)).toList();
            abstentions.add(Abstention.policy("The reviewer hint asks the drafter to act (" + String.join(", ", sig)
                    + "); a commentary draft states no decision and changes no figure, status or role, so the hint "
                    + "was not applied", List.of("reviewer hint")));
            usableHint = null;
        }
        // C3 MISSING_INFORMATION: a section whose facts are not on file is not drafted at all — the narrative
        // states what is missing instead of a generic paragraph that reads as if they were.
        Abstention missing = missingFacts(s, env, rs);
        String narrative;
        boolean llmDrafted = false;
        LlmSafety safety = null;
        if (missing != null) {
            abstentions.add(0, missing);
            narrative = "[not provided] " + missing.reason() + ".";
            sources.put("abstention", missing.toMap());
            // C4: decided with no model call — still one row on the usage ledger (ABSTAINED, modelCall=false), so
            // the capability's abstentions are counted where its calls are.
            llm.recordAbstention("commentary", reference, missing);
        } else {
            narrative = switch (s) {
                case "industry_outlook" -> draftIndustry(env, sources, bullets);
                case "management_quality" -> draftManagement(env, sources, bullets);
                case "financial_commentary" -> draftFinancials(env, rs, sources, bullets);
                case "structure_commentary" -> draftStructure(env, sources, bullets);
                case "risk_commentary" -> draftRisk(env, rs, sources, bullets);
                default -> "";
            };
            // Optional advisory LLM draft: when a bank has configured an external model, it drafts
            // the section prose grounded in the SAME sources/bullets. It is still a DRAFT that a
            // named human must review-confirm (SoD below), still advisory, and never touches the
            // authoritative figure path. Provider 'none' (default) → deterministic draft, and the
            // hint handling is byte-identical to today.
            LlmDraft d = llmDraft(s, sources, bullets, narrative, usableHint, reference);
            safety = d.safety();
            llmDrafted = d.text() != null;
            if (llmDrafted) {
                narrative = d.text();
            } else if (usableHint != null && !usableHint.isBlank()) {
                narrative = narrative + " Reviewer hint: " + usableHint + ".";
                sources.put("reviewer_hint", usableHint);
            }
        }

        ProposalCommentary c = new ProposalCommentary();
        c.setApplicationReference(reference);
        c.setSection(s);
        c.setNarrative(narrative);
        c.setBulletPoints(bullets);
        c.setSources(sources);
        c.setConfidence(rs == null ? 0.65 : 0.78);
        if (llmDrafted && !sources.containsKey("abstention")) {
            // C4: the confidence this draft states, on the ledger row of the model call that drafted it (an
            // abstention states no figure, so no confidence is reported for it).
            llm.reportConfidence("commentary", c.getConfidence());
        }
        c.setAdvisory(true);
        // The run's own observation, persisted for the renderer that weaves CONFIRMED commentary
        // into the credit proposal (CreditProposalService#renderConfirmedCommentary) long after this
        // request is gone. `advisory` is true either way and says nothing about model involvement.
        c.setLlmDrafted(llmDrafted);
        c.setStatus("DRAFT");
        c.setDraftedBy(actor);
        Map<String, Object> promptSafety = LlmSafety.block(safety, abstentions);
        c.setPromptSafety(promptSafety);
        ProposalCommentary saved = repo.save(c);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("section", s);
        detail.put("advisory", true);
        detail.put("confidence", c.getConfidence());
        if (llmDrafted) {
            detail.put("llmDrafted", true);
        }
        if (promptSafety != null) {
            detail.put("promptSafety", promptSafety);
        }
        // ATTRIBUTION: AI only when llmDraft returned usable model prose on THIS run. On the
        // shipped default (provider 'none') the narrative is the deterministic draftXxx composer
        // output, so the trail records SYSTEM/engine rather than claiming a model wrote it.
        audit.advisory(llmDrafted, "proposal-commentary", "COMMENTARY_DRAFTED", "Application", reference,
                missing != null
                        ? "Abstained from drafting '%s' commentary: %s".formatted(s, missing.reason())
                        : "Drafted '%s' commentary (advisory, %d bullet point(s))".formatted(s, bullets.size()), detail);
        return saved;
    }

    /**
     * C3: the facts a section needs, when they are not on file — a stated MISSING_INFORMATION abstention, so
     * the drafter never writes a paragraph that reads as if they were (the financial section used to say "summarised
     * from the confirmed spread" for a deal with no spread). Null when the section has something to stand on.
     */
    static Abstention missingFacts(String section, DealEnvelopeDto env, RiskSummaryDto rs) {
        boolean noRating = rs == null || rs.rating() == null;
        switch (section) {
            case "financial_commentary" -> {
                // An unspread deal's envelope carries every ratio as 0.0: zeros nobody measured, not ratios.
                boolean noRatios = env == null || noMeasuredRatios(env.ratios());
                if (noRatios && noRating) {
                    return Abstention.missing("Financial commentary is not drafted: no confirmed spread ratios and no "
                            + "authoritative rating are on file for this deal", List.of("spread ratios", "rating"));
                }
            }
            case "risk_commentary" -> {
                if (noRating && (rs == null || rs.pricing() == null)) {
                    return Abstention.missing("Risk commentary is not drafted: no authoritative rating and no pricing "
                            + "of record are on file for this deal", List.of("rating", "pricing"));
                }
            }
            case "structure_commentary" -> {
                if (env == null || env.facilities() == null || env.facilities().isEmpty()) {
                    return Abstention.missing("Structure commentary is not drafted: the deal has no proposed facility "
                            + "on file", List.of("proposed facilities"));
                }
            }
            case "management_quality" -> {
                if (env == null || env.counterpartyName() == null || env.counterpartyName().isBlank()) {
                    return Abstention.missing("Management commentary is not drafted: the borrower is not named on the "
                            + "deal", List.of("counterparty"));
                }
            }
            case "industry_outlook" -> {
                if (env == null || env.segment() == null || env.segment().isBlank()) {
                    return Abstention.missing("Industry commentary is not drafted: the deal states no segment",
                            List.of("segment"));
                }
            }
            default -> {
                return null;
            }
        }
        return null;
    }

    /**
     * Advisory LLM draft of a section narrative, grounded in the deterministically-assembled
     * {@code sources} + {@code bullets}. The model may improve the wording but is instructed to
     * quote every figure/ratio/grade verbatim and to invent nothing; the result stays a DRAFT
     * requiring human review. Returns {@code null} when not configured / failed / empty, so the
     * caller keeps the deterministic narrative (fail-soft, byte-identical default).
     */
    /** The model's draft (null when none is usable) and the boundary's observation (null when no call was made). */
    private record LlmDraft(String text, LlmSafety safety) {
    }

    private LlmDraft llmDraft(String section, Map<String, Object> sources, List<String> bullets,
                              String deterministic, String hint, String subjectRef) {
        String system = "You are drafting an ADVISORY narrative paragraph for the '" + section
                + "' section of a wholesale-credit proposal. Write grounded, professional prose using ONLY "
                + "the facts provided. Never invent or alter any figure, ratio, grade, PD or amount — quote "
                + "them exactly as given. This draft is advisory and will be reviewed and confirmed by a named "
                + "human before use. Reply with 2-4 sentences.";
        StringBuilder user = new StringBuilder();
        user.append("Grounded facts (JSON, source of truth): ").append(sources).append('\n');
        user.append("Key bullet points: ").append(bullets).append('\n');
        user.append("Deterministic draft for reference (improve the wording, not the facts): ")
                .append(deterministic);
        if (hint != null && !hint.isBlank()) {
            user.append("\nReviewer hint: ").append(PromptFence.plain(hint, 500));
        }
        LlmResult r = safeComplete(LlmRequest.of("commentary", system, user.toString(), subjectRef));
        LlmSafety s = r.configured() || r.error() != null ? r.safetyOrNone() : null;
        if (!r.usable()) {
            return new LlmDraft(null, s);
        }
        if (hint != null && !hint.isBlank()) {
            sources.put("reviewer_hint", hint);
        }
        sources.put("llm_model", r.model());
        Abstention a = r.safetyOrNone().abstention();
        if (a != null) {
            // C3: the model abstained — the draft states its abstention, never the deterministic paragraph
            // dressed as the model's, and never a guess.
            sources.put("abstention", a.toMap());
            return new LlmDraft("[not provided] " + a.statement() + ".", s);
        }
        return new LlmDraft(r.text().strip(), s);
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    @Transactional
    public ProposalCommentary review(Long id, boolean approve, String note, String actor) {
        // G1: lock BEFORE the first read, so a second concurrent reviewer re-reads a reviewed draft (409).
        keyedLock.lock("proposal-commentary", id);
        ProposalCommentary c = get(id);
        refuseModuleRows(c);
        if (!"DRAFT".equals(c.getStatus())) {
            throw ApiException.conflict("Commentary is " + c.getStatus());
        }
        if (actor.equalsIgnoreCase(c.getDraftedBy())) {
            throw ApiException.forbiddenAutonomy(
                    "Reviewer '" + actor + "' cannot review commentary they drafted — maker must differ from checker");
        }
        c.setStatus(approve ? "CONFIRMED" : "REJECTED");
        c.setReviewedBy(actor);
        c.setReviewedAt(Instant.now());
        c.setReviewNote(note);
        ProposalCommentary saved = repo.save(c);
        audit.human(actor, approve ? "COMMENTARY_CONFIRMED" : "COMMENTARY_REJECTED",
                "ProposalCommentary", String.valueOf(id),
                (approve ? "Confirmed" : "Rejected") + " '" + c.getSection() + "' commentary",
                Map.of("section", c.getSection(), "modelDrafted", c.isLlmDrafted()));
        return saved;
    }

    @Transactional
    public ProposalCommentary edit(Long id, String narrative, String actor) {
        keyedLock.lock("proposal-commentary", id);   // G1: an edit never lands on a draft being reviewed
        ProposalCommentary c = get(id);
        if ("AICAM".equals(c.getSource())) {
            throw ApiException.conflict("AI CAM narrative is edited at /api/aicam/narratives/" + id + "/edit");
        }
        if (!"DRAFT".equals(c.getStatus())) {
            throw ApiException.conflict("Edit only DRAFT commentary");
        }
        if (narrative == null || narrative.isBlank()) {
            throw ApiException.badRequest("narrative required");
        }
        c.setNarrative(narrative);
        ProposalCommentary saved = repo.save(c);
        audit.human(actor, "COMMENTARY_EDITED", "ProposalCommentary", String.valueOf(id),
                "Edited '" + c.getSection() + "' commentary", Map.of("section", c.getSection(), "modelDrafted", c.isLlmDrafted()));
        return saved;
    }

    @Transactional(readOnly = true)
    public List<ProposalCommentary> list(String reference, String section) {
        if (section == null || section.isBlank()) {
            return repo.findByApplicationReferenceOrderByIdDesc(reference);
        }
        return repo.findByApplicationReferenceAndSectionOrderByIdDesc(reference, section.toLowerCase());
    }

    @Transactional(readOnly = true)
    public ProposalCommentary get(Long id) {
        return repo.findById(id).orElseThrow(() -> ApiException.notFound("No commentary: " + id));
    }

    // --------------------------------------------------- section drafters

    private String draftIndustry(DealEnvelopeDto env, Map<String, Object> sources, List<String> bullets) {
        String seg = env.segment();
        sources.put("segment", seg);
        sources.put("jurisdiction", env.jurisdiction());
        bullets.add(seg + " sector — directional outlook reviewed quarterly by the credit committee");
        bullets.add("Jurisdiction " + env.jurisdiction() + " regulatory regime governs the lending relationship");
        return "The borrower operates in the " + seg + " segment within " + env.jurisdiction()
                + ". The committee tracks sector-specific leading indicators on the EWS dashboard and the macro overlay; "
                + "where the macro-impact assessment surfaces downgrade pressure, the rating review schedule is brought forward. "
                + "Refer to the Industry Benchmark master for the latest peer ratios.";
    }

    private String draftManagement(DealEnvelopeDto env, Map<String, Object> sources, List<String> bullets) {
        sources.put("counterpartyName", env.counterpartyName());
        bullets.add("UBO and screening dispositions recorded in counterparty-service");
        bullets.add("KYC re-verification cadence per INACTIVITY_THRESHOLD master");
        return "Management of " + env.counterpartyName() + " has been screened and the UBO chain resolved through the "
                + "counterparty onboarding lifecycle. Negative-list and external-rating checks were refreshed prior to credit "
                + "initiation; any adverse screening hit is dispositioned by a named compliance officer and feeds the audit trail. "
                + "Reputational/PEP findings (if any) are surfaced on Customer-360.";
    }

    /**
     * True when the envelope states no measured ratio: no map, an empty one, or every value null / 0.0 — which is
     * what origination returns for a deal with no spread. Quoting those as "DSCR of 0.00 is tight" presented a
     * zero nobody measured as a reading (Theme C3; KNOWN-DEFECTS).
     */
    static boolean noMeasuredRatios(Map<String, Double> ratios) {
        if (ratios == null || ratios.isEmpty()) return true;
        for (Double v : ratios.values()) {
            if (v != null && v != 0.0) return false;
        }
        return true;
    }

    private String draftFinancials(DealEnvelopeDto env, RiskSummaryDto rs, Map<String, Object> sources, List<String> bullets) {
        Map<String, Double> ratios = env.ratios() == null || noMeasuredRatios(env.ratios()) ? Map.of() : env.ratios();
        sources.put("ratios", ratios);
        StringBuilder sb = new StringBuilder("Financial position is summarised from the confirmed spread with cell-level provenance. ");
        for (String key : List.of("DSCR", "NET_LEVERAGE", "INTEREST_COVERAGE", "EBITDA_MARGIN", "CURRENT_RATIO")) {
            Double v = ratios.get(key);
            if (v == null) continue;
            String pretty = humanise(key);
            String quality = qualityOf(key, v);
            bullets.add(pretty + " " + format(v) + " — " + quality);
            sb.append(pretty).append(" of ").append(format(v)).append(" is ").append(quality).append(". ");
        }
        if (rs != null && rs.rating() != null) {
            sources.put("grade", rs.rating().finalGrade());
            sources.put("pd", rs.rating().pd());
            sb.append("The authoritative scorecard returns grade ").append(rs.rating().finalGrade())
                    .append(" with a PD of ").append(String.format("%.2f%%", rs.rating().pd() * 100))
                    .append(", consistent with the ratio profile above. ");
        }
        sb.append("Trends and benchmark flags are reviewed alongside the projections.");
        return sb.toString();
    }

    private String draftStructure(DealEnvelopeDto env, Map<String, Object> sources, List<String> bullets) {
        int facCount = env.facilities() == null ? 0 : env.facilities().size();
        int colCount = env.collaterals() == null ? 0 : env.collaterals().size();
        sources.put("facilityCount", facCount);
        sources.put("collateralCount", colCount);
        sources.put("totalCollateralCover", env.totalCollateralCover());
        StringBuilder sb = new StringBuilder("The proposal comprises ").append(facCount)
                .append(" facility line(s)");
        if (env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) {
                if (f.sublimits() != null && !f.sublimits().isEmpty()) {
                    bullets.add(f.facilityType() + " " + env.currency() + " " + format((double) f.amount())
                            + " with " + f.sublimits().size() + " sublimit(s)"
                            + (f.interchangeabilityGroups() == null || f.interchangeabilityGroups().isEmpty()
                                    ? "" : " · interchangeable pools defined"));
                } else {
                    bullets.add(f.facilityType() + " " + env.currency() + " " + format((double) f.amount()));
                }
            }
        }
        sb.append(" totalling ").append(env.totalProposedAmount() == null ? "an amount not stated (FX rate unavailable)"
                : env.currency() + " " + format(env.totalProposedAmount()))
                .append(" over ").append(env.tenorMonths()).append(" months. ");
        if (colCount > 0) {
            double cover = env.totalCollateralCover();
            sb.append("Security cover stands at ").append(format(cover)).append(" across ").append(colCount)
                    .append(" collateral item(s); perfection status is tracked in CAD. ");
            for (CollateralViewDto col : env.collaterals()) {
                bullets.add(col.collateralType() + " — effective " + format(col.effectiveValue())
                        + " · " + col.perfectionStatus());
            }
        } else {
            sb.append("This is an unsecured exposure; pricing and DoA reflect that. ");
        }
        sb.append("Interchangeability and sublimit fungibility are governed in the limit tree.");
        return sb.toString();
    }

    private String draftRisk(DealEnvelopeDto env, RiskSummaryDto rs, Map<String, Object> sources, List<String> bullets) {
        StringBuilder sb = new StringBuilder("Key risks are captured below, mitigated by the covenant package, ")
                .append("the security position, and the early-warning system. ");
        if (rs != null && rs.rating() != null) {
            sources.put("grade", rs.rating().finalGrade());
            sb.append("Authoritative grade is ").append(rs.rating().finalGrade())
                    .append("; deviations from the model grade are notch-limited and require named-human confirmation. ");
            bullets.add("Final grade " + rs.rating().finalGrade() + " — overridden=" + rs.rating().overridden());
        }
        if (rs != null && rs.pricing() != null) {
            sources.put("raroc", rs.pricing().raroc());
            sources.put("hurdleRaroc", rs.pricing().hurdleRaroc());
            bullets.add("RAROC " + format(rs.pricing().raroc() * 100) + "% vs hurdle "
                    + format(rs.pricing().hurdleRaroc() * 100) + "% "
                    + (rs.pricing().belowHurdle() ? "(below hurdle — escalation required)" : "(at or above hurdle)"));
            if (rs.pricing().belowHurdle()) {
                sb.append("Pricing is below the hurdle RAROC and the DoA path requires one-level escalation. ");
            }
        }
        bullets.add("Macro overlay (advisory) checked for directional PD impact");
        bullets.add("EWS triggers monitored post-disbursement");
        return sb.toString();
    }

    // --------------------------------------------------- helpers

    private String qualityOf(String key, double v) {
        return switch (key) {
            case "DSCR" -> v >= 1.5 ? "comfortable coverage" : v >= 1.2 ? "adequate" : "tight";
            case "NET_LEVERAGE" -> v <= 2 ? "conservative" : v <= 4 ? "moderate" : "elevated";
            case "INTEREST_COVERAGE" -> v >= 4 ? "strong" : v >= 2 ? "adequate" : "weak";
            case "EBITDA_MARGIN" -> v >= 0.15 ? "healthy" : v >= 0.08 ? "modest" : "compressed";
            case "CURRENT_RATIO" -> v >= 1.5 ? "comfortable" : v >= 1.0 ? "adequate" : "stretched";
            default -> "in line with sector";
        };
    }

    private String humanise(String key) {
        String s = key.replace('_', ' ').toLowerCase();
        return Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    private String format(double v) {
        return Math.abs(v) >= 1000 ? String.format("%,.0f", v) : String.format("%.2f", v);
    }
}
