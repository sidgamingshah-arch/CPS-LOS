package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.MasterRecordDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.client.UpstreamClient.PeriodFinancialsDto;
import com.helix.decision.dto.GroupDtos.GroupInsights;
import com.helix.decision.dto.GroupDtos.GroupMemberInsight;
import com.helix.decision.entity.Annexure;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.ChecklistItem;
import com.helix.decision.entity.ConditionPrecedent;
import com.helix.decision.entity.Covenant;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.CreditProposal;
import com.helix.decision.entity.Deviation;
import com.helix.decision.entity.PerfectionCase;
import com.helix.decision.entity.PerfectionStep;
import com.helix.decision.repo.AnnexureRepository;
import com.helix.decision.repo.CadCaseRepository;
import com.helix.decision.repo.ChecklistItemRepository;
import com.helix.decision.repo.ConditionPrecedentRepository;
import com.helix.decision.repo.CovenantRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.repo.CreditProposalRepository;
import com.helix.decision.repo.DeviationRepository;
import com.helix.decision.repo.PerfectionCaseRepository;
import com.helix.decision.repo.PerfectionStepRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * Generates a formal credit proposal / committee memo (PRD §8 US-8.3). Strictly
 * grounded: every figure is quoted from the engines/services, with the source
 * endpoint stored in {@code citations}. No invention; AI never produces a
 * decision or a pricing figure — it merely composes a report that the named
 * approver edits and signs.
 */
@Service
public class CreditProposalService {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private final CreditProposalRepository proposals;
    private final CovenantRepository covenants;
    private final CreditDecisionRepository decisions;
    private final UpstreamClient upstream;
    private final GroupInsightsService groupInsights;
    private final AuditService audit;
    private final LlmClient llm;
    /** 5.8-c: inline model prose on the proposal path is OFF (narrative is human-gated elsewhere). */
    private static final boolean INLINE_MODEL_PROSE = false;
    // Local grounding sources for the richer bank-CAM sections (all read-only here).
    private final DeviationRepository deviations;
    private final CadCaseRepository cadCases;
    private final ChecklistItemRepository checklistItems;
    private final ConditionPrecedentRepository conditionPrecedents;
    private final AnnexureRepository annexures;
    private final PerfectionCaseRepository perfectionCases;
    private final PerfectionStepRepository perfectionSteps;
    /** Read-only source of human-CONFIRMED AI commentary, woven into the proposal (never a figure). */
    private final com.helix.decision.repo.ProposalCommentaryRepository commentary;
    /** U1 lane b: the renewal pack's reads (core-banking conduct, assessment, prior conditions, projections). */
    @org.springframework.beans.factory.annotation.Autowired
    private RenewalPackReads renewalReads;

    public CreditProposalService(CreditProposalRepository proposals, CovenantRepository covenants,
                                 CreditDecisionRepository decisions, UpstreamClient upstream,
                                 GroupInsightsService groupInsights, AuditService audit,
                                 LlmClient llm,
                                 DeviationRepository deviations, CadCaseRepository cadCases,
                                 ChecklistItemRepository checklistItems,
                                 ConditionPrecedentRepository conditionPrecedents,
                                 AnnexureRepository annexures, PerfectionCaseRepository perfectionCases,
                                 PerfectionStepRepository perfectionSteps,
                                 com.helix.decision.repo.ProposalCommentaryRepository commentary) {
        this.proposals = proposals;
        this.covenants = covenants;
        this.decisions = decisions;
        this.upstream = upstream;
        this.groupInsights = groupInsights;
        this.audit = audit;
        this.llm = llm;
        this.deviations = deviations;
        this.cadCases = cadCases;
        this.checklistItems = checklistItems;
        this.conditionPrecedents = conditionPrecedents;
        this.annexures = annexures;
        this.perfectionCases = perfectionCases;
        this.perfectionSteps = perfectionSteps;
        this.commentary = commentary;
    }

    /** No-format entry point — resolves the deal-segment default (else STANDARD). Byte-identical to
     *  the pre-format behaviour for a standard corporate deal. */
    @Transactional
    public CreditProposal generate(String reference, String actor) {
        return generate(reference, null, actor);
    }

    /**
     * Generate the credit proposal under a chosen CAM {@code format}. The format's section SET,
     * ORDER and human titles come from a resolved {@code PROPOSAL_FORMAT} master; each section is
     * produced by a stable-key builder. Resolution: explicit {@code format} arg → else the deal
     * segment's default (ModelResolve-style most-specific pick) → else STANDARD. With no format the
     * resolved STANDARD layout is byte-identical to the pre-format universal proposal.
     *
     * <p>A format only reshapes the RENDERING — it is never a figure source. Every figure is quoted
     * from the same upstream services; the segment-specific builders render already-computed values
     * only (no new authoritative computation).</p>
     */
    @Transactional
    public CreditProposal generate(String reference, String format, String actor) {
        return generate(reference, format, actor, com.helix.decision.service.AiCamMemoService.AiCamWeave.empty());
    }

    /**
     * Generate with the AI CAM weave computed by the caller OUTSIDE this transaction (module step 4):
     * only human-approved, still-fresh AI CAM narrative is woven; the weave's freshness reads are HTTP
     * and must never run while this method holds the single SQLite connection.
     */
    @Transactional
    public CreditProposal generate(String reference, String format, String actor, com.helix.decision.service.AiCamMemoService.AiCamWeave weave) {
        return generate(reference, format, actor, weave, null);
    }

    /**
     * Generate with the AI CAM weave AND the renewal pack's reads ({@link RenewalPackReads#pack}) both taken by the
     * caller outside this transaction. A null {@code pack} reads them here, as each section renders (the older
     * entry points).
     */
    @Transactional
    public CreditProposal generate(String reference, String format, String actor,
                                   com.helix.decision.service.AiCamMemoService.AiCamWeave weave, RenewalPackReads.Pack pack) {
        keyedLock.lock("credit-proposal", reference);   // G1: the version line of a deal's proposals
        DealEnvelopeDto env = upstream.envelope(reference);
        RiskSummaryDto rs = upstream.riskSummary(reference);
        if (rs == null || rs.rating() == null) {
            throw ApiException.conflict("Cannot generate proposal — the deal must be rated first");
        }
        List<Covenant> covs = covenants.findByApplicationReference(reference);
        CreditDecision dec = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference).orElse(null);
        // Descriptive borrower master data (extended profile) — best-effort, may be null (group /
        // ad-hoc proposal, or counterparty-service unreachable). NEVER a figure source: it enriches the
        // qualitative sections only, beneath the deterministic figures and the advisory narrative.
        Map<String, Object> profile = upstream.borrowerProfileForApplication(reference);

        ResolvedFormat fmt = resolveFormat(format, env.segment());

        // Optional advisory LLM narrative, grounded in the SAME figures rendered below (every figure
        // quoted verbatim in the prompt). When a provider is configured it adds ONE extra executive-
        // narrative prose section; the deterministic sections, structured citations, versioning and
        // the confirm gate are unchanged. Provider 'none' (default) → no section, markdown/html
        // byte-identical to today.
        LlmResult proposalDraft = llmNarrative(env, rs, covs, dec);
        // The executive narrative is only ONE of the model calls this method can make: the
        // qualitative section builders (borrower background, industry outlook, key risks, ESG) each
        // call advisoryNarrative while rendering BELOW. The run's own observation of "did a model
        // contribute to this document" is therefore collected across all of them, not read off the
        // executive call alone — otherwise a run whose executive call failed while a section call
        // succeeded would record model-drafted prose as if no model had run.
        ModelUse modelUse = new ModelUse();
        if (proposalDraft.usable()) modelUse.mark(proposalDraft.model());

        Md md = new Md();
        md.h1("Credit proposal · " + env.applicationReference());
        md.muted("Prepared by Helix · grounded in platform data · awaiting named human review and sign-off");
        md.spacer();
        if (proposalDraft.usable()) {
            md.h2("Executive narrative (AI-drafted, advisory)");
            md.line(proposalDraft.text().strip());
        }

        // Assemble ONLY the resolved format's sections, in that order, via the keyed builders.
        // When the format does not list a standalone `sublimits` section, the sublimits block is
        // rendered inline right after the facilities table — exactly as the universal layout did.
        // BEFORE the Ctx is built, so the provenance section and CreditProposal.llmDrafted both see
        // the commentary that renderConfirmedCommentary folds in after the section loop.
        markCommentaryModelUse(reference, modelUse, weave);
        Ctx ctx = new Ctx(env, rs, covs, dec, profile, modelUse, pack);
        Set<String> keys = new LinkedHashSet<>();
        for (Section s : fmt.sections()) keys.add(s.key());
        boolean inlineSublimits = !keys.contains("sublimits");
        for (Section s : fmt.sections()) {
            renderSection(s.key(), md, ctx, inlineSublimits);
        }
        // Fold human-CONFIRMED AI commentary INTO the proposal (no separate module).
        renderConfirmedCommentary(md, reference, weave);
        if (weave.active()) renderAiCamNarrative(md, weave);

        Map<String, Object> citations = new LinkedHashMap<>();
        citations.put("envelope", "origination-service GET /api/applications/" + reference + "/envelope");
        citations.put("rating",   "risk-service GET /api/risk/" + reference + "/rating");
        citations.put("capital",  "risk-service GET /api/risk/" + reference + "/capital");
        citations.put("pricing",  "risk-service GET /api/risk/" + reference);
        citations.put("covenants","decision-service GET /api/decisions/" + reference + "/covenants");
        citations.put("decision", "decision-service GET /api/decisions/" + reference);
        if (!weave.woven().isEmpty()) citations.put("aicamNarrative", aiCamCitation(weave));

        int version = proposals.findFirstByApplicationReferenceOrderByVersionDesc(reference)
                .map(p -> p.getVersion() + 1).orElse(1);

        CreditProposal p = new CreditProposal();
        p.setApplicationReference(reference);
        p.setVersion(version);
        p.setMarkdown(md.markdown());
        p.setHtml(md.html());
        p.setCitations(citations);
        p.setSections(fmt.sections().stream().map(Section::title).toList());
        p.setFormat(fmt.code());
        p.setGeneratedBy(actor);
        // Every section (and therefore every model call this document can make) has rendered by now,
        // so ModelUse is final: persist the observation the audit stamp below follows, for the print
        // / PDF renderer that reads this row later and cannot otherwise know.
        p.setLlmDrafted(modelUse.used());
        CreditProposal saved = proposals.save(p);
        Map<String, Object> propDetail = new LinkedHashMap<>();
        propDetail.put("version", version);
        propDetail.put("format", fmt.code());
        propDetail.put("facilities", env.facilities() == null ? 0 : env.facilities().size());
        propDetail.put("collaterals", env.collaterals() == null ? 0 : env.collaterals().size());
        boolean llmDrafted = modelUse.used();
        if (llmDrafted) {
            propDetail.put("llmDrafted", true);
            propDetail.put("llmModel", modelUse.model());
        }
        // ATTRIBUTION: AI only when a model actually drafted prose into THIS document — the executive
        // narrative or one of the qualitative sections. Every figure, table and citation is rendered
        // deterministically in both branches, and on the shipped default (provider 'none') not one
        // model call succeeds, so the trail records SYSTEM/engine with the capability retained.
        audit.advisory(llmDrafted, "proposal-generator", "CREDIT_PROPOSAL_GENERATED", "Application", reference,
                "Generated credit proposal v%d (%s format, %d sections, grounded)"
                        .formatted(version, fmt.code(), p.getSections().size()),
                propDetail);
        return saved;
    }

    /** A rendered-only proposal — the same body {@link #generate} produces, but NOT persisted. */
    public record ProposalPreview(String applicationReference, String format, String label,
                                  List<String> sections, String markdown, String html,
                                  Map<String, Object> citations, boolean llmDrafted) {
    }

    /**
     * Render the credit proposal under a chosen CAM {@code format} WITHOUT persisting a
     * {@link CreditProposal} version — no DB write, no {@code CREDIT_PROPOSAL_GENERATED} audit.
     * It reuses the exact format-aware assembly of {@link #generate(String, String, String)} (the
     * same {@link #resolveFormat}, keyed section builders, inline-sublimits rule, grounding LLM
     * narrative and citations), so the rendered body matches what a real generate would produce —
     * only the persistence + version bump + audit stamp are skipped. Powers the Credit-Proposal
     * screen's side-by-side format compare so comparing formats never spams proposal versions.
     */
    @Transactional
    public ProposalPreview preview(String reference, String format, String actor) {
        return preview(reference, format, actor, com.helix.decision.service.AiCamMemoService.AiCamWeave.empty());
    }

    @Transactional
    public ProposalPreview preview(String reference, String format, String actor, com.helix.decision.service.AiCamMemoService.AiCamWeave weave) {
        return preview(reference, format, actor, weave, null);
    }

    /** {@link #preview} with the renewal pack's reads taken by the caller outside this transaction (null: read here). */
    @Transactional
    public ProposalPreview preview(String reference, String format, String actor,
                                   com.helix.decision.service.AiCamMemoService.AiCamWeave weave, RenewalPackReads.Pack pack) {
        DealEnvelopeDto env = upstream.envelope(reference);
        RiskSummaryDto rs = upstream.riskSummary(reference);
        if (rs == null || rs.rating() == null) {
            throw ApiException.conflict("Cannot preview proposal — the deal must be rated first");
        }
        List<Covenant> covs = covenants.findByApplicationReference(reference);
        CreditDecision dec = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference).orElse(null);
        // Descriptive borrower master data (extended profile) — best-effort, may be null (group /
        // ad-hoc proposal, or counterparty-service unreachable). NEVER a figure source: it enriches the
        // qualitative sections only, beneath the deterministic figures and the advisory narrative.
        Map<String, Object> profile = upstream.borrowerProfileForApplication(reference);

        ResolvedFormat fmt = resolveFormat(format, env.segment());

        LlmResult proposalDraft = llmNarrative(env, rs, covs, dec);
        // Same accounting as generate(): the preview's llmDrafted must cover the section builders'
        // model calls too, not just the executive narrative.
        ModelUse modelUse = new ModelUse();
        if (proposalDraft.usable()) modelUse.mark(proposalDraft.model());

        Md md = new Md();
        md.h1("Credit proposal · " + env.applicationReference());
        md.muted("Prepared by Helix · grounded in platform data · awaiting named human review and sign-off");
        md.spacer();
        if (proposalDraft.usable()) {
            md.h2("Executive narrative (AI-drafted, advisory)");
            md.line(proposalDraft.text().strip());
        }

        // BEFORE the Ctx is built, so the provenance section and CreditProposal.llmDrafted both see
        // the commentary that renderConfirmedCommentary folds in after the section loop.
        markCommentaryModelUse(reference, modelUse, weave);
        Ctx ctx = new Ctx(env, rs, covs, dec, profile, modelUse, pack);
        Set<String> keys = new LinkedHashSet<>();
        for (Section s : fmt.sections()) keys.add(s.key());
        boolean inlineSublimits = !keys.contains("sublimits");
        for (Section s : fmt.sections()) {
            renderSection(s.key(), md, ctx, inlineSublimits);
        }
        // Fold human-CONFIRMED AI commentary INTO the proposal (no separate module).
        renderConfirmedCommentary(md, reference, weave);
        if (weave.active()) renderAiCamNarrative(md, weave);

        Map<String, Object> citations = new LinkedHashMap<>();
        citations.put("envelope", "origination-service GET /api/applications/" + reference + "/envelope");
        citations.put("rating",   "risk-service GET /api/risk/" + reference + "/rating");
        citations.put("capital",  "risk-service GET /api/risk/" + reference + "/capital");
        citations.put("pricing",  "risk-service GET /api/risk/" + reference);
        citations.put("covenants","decision-service GET /api/decisions/" + reference + "/covenants");
        citations.put("decision", "decision-service GET /api/decisions/" + reference);
        if (!weave.woven().isEmpty()) citations.put("aicamNarrative", aiCamCitation(weave));

        // NO proposals.save(...) and NO CREDIT_PROPOSAL_GENERATED stamp — this persists no
        // proposal version, which is the whole point of a preview.
        //
        // But it is NOT unaudited. This path makes up to five real model calls against a NAMED
        // deal's data, and it previously wrote nothing at all — an advisory path with no stamp is
        // worse than one with a wrong stamp, because a wrong stamp is at least discoverable. The
        // trail could not answer "was a model ever run against this borrower?", only "was a
        // proposal generated?", and those are different questions.
        //
        // Stamped under its OWN event type so it can never be mistaken for a generate: a reader
        // counting CREDIT_PROPOSAL_GENERATED events still gets the count of persisted versions.
        // audit.advisory follows the branch that actually ran, exactly as generate() does, so a
        // preview on the shipped provider=none default reads SYSTEM/engine with modelCall false.
        // The method was readOnly; it is now writable solely so this row can commit (AuditService
        // joins the caller's transaction by design and must not use REQUIRES_NEW on a one-
        // connection SQLite pool). It still writes no domain row.
        //
        // The actor is optional and not defaulted: the frontend deliberately sends no X-Actor when
        // there is no identity rather than fabricating a principal, and inventing one here to fill
        // the column would be the same class of lie this round exists to remove.
        audit.advisory(modelUse.used(), "proposal-generator", "CREDIT_PROPOSAL_PREVIEWED",
                "Application", reference,
                ("Previewed the %s credit proposal (render-only — no version persisted)%s")
                        .formatted(fmt.code(), modelUse.used() ? ", narrative model-drafted" : ""),
                Map.of("format", fmt.code(), "persisted", false, "advisory", true,
                        "requestedBy", actor == null || actor.isBlank() ? "unattributed" : actor));
        return new ProposalPreview(reference, fmt.code(), fmt.label(),
                fmt.sections().stream().map(Section::title).toList(),
                md.markdown(), md.html(), citations, modelUse.used());
    }

    @Transactional(readOnly = true)
    public CreditProposal latest(String reference) {
        return proposals.findFirstByApplicationReferenceOrderByVersionDesc(reference)
                .orElseThrow(() -> ApiException.notFound("No credit proposal for " + reference));
    }

    @Transactional(readOnly = true)
    public List<CreditProposal> versions(String reference) {
        return proposals.findByApplicationReferenceOrderByVersionDesc(reference);
    }

    /**
     * CREDIT PROPOSAL SIGNED OFF — a named person signs off the deal's credit proposal of record, its LATEST version
     * (owner decision D-L2 (d), 2026-12-03): the act the workflow's CREDIT_PROPOSAL stage closes on. The caller has
     * already required a named X-Actor and run the person gate OUTSIDE this transaction (the directory is an HTTP read).
     *
     * <ul>
     *   <li>No proposal: 409 {@code NO_CREDIT_PROPOSAL}.</li>
     *   <li>A stated {@code version} that is not the latest: 409 {@code PROPOSAL_SUPERSEDED} (a re-generate wrote a
     *       newer one; nobody signs a document that is no longer the proposal of record).</li>
     *   <li>The latest version already signed: 409 {@code PROPOSAL_ALREADY_SIGNED_OFF}.</li>
     *   <li>The signer generated that version: 403 {@code forbiddenAutonomy} (maker ≠ checker).</li>
     * </ul>
     *
     * <p>Writes only {@code signedOffBy} / {@code signedOffAt} (a targeted UPDATE); the document is byte-identical.
     * Stamps {@code audit.human("CREDIT_PROPOSAL_SIGNED_OFF")} on the deal's Application subject.</p>
     */
    @Transactional
    public CreditProposal signOff(String reference, Integer version, String actor) {
        CreditProposal latest = proposals.findFirstByApplicationReferenceOrderByVersionDesc(reference)
                .orElseThrow(() -> ApiException.conflict("NO_CREDIT_PROPOSAL: " + reference + " has no credit proposal"
                        + " to sign off — generate it first (POST /api/decisions/" + reference
                        + "/credit-proposal/generate)"));
        if (version != null && version != latest.getVersion()) {
            throw ApiException.conflict("PROPOSAL_SUPERSEDED: v" + version + " is not the credit proposal of record of "
                    + reference + "; v" + latest.getVersion() + " (generated " + latest.getGeneratedAt() + " by "
                    + latest.getGeneratedBy() + ") is. Read the latest version before signing it off");
        }
        if (latest.isSignedOff()) {
            throw ApiException.conflict("PROPOSAL_ALREADY_SIGNED_OFF: v" + latest.getVersion() + " of " + reference
                    + " was signed off by " + latest.getSignedOffBy() + " at " + latest.getSignedOffAt()
                    + "; a version is signed once (a re-generate writes a new, unsigned version)");
        }
        if (latest.getGeneratedBy() != null && actor.equalsIgnoreCase(latest.getGeneratedBy().strip())) {
            throw ApiException.forbiddenAutonomy("Signer '" + actor + "' generated v" + latest.getVersion()
                    + " of this credit proposal — the person who generated a proposal cannot sign it off (maker ≠"
                    + " checker); a different person signs it");
        }
        Long id = latest.getId();
        if (proposals.markSignedOff(id, actor, java.time.Instant.now()) != 1) {
            CreditProposal now = proposals.findById(id).orElse(latest);
            throw ApiException.conflict("PROPOSAL_ALREADY_SIGNED_OFF: v" + latest.getVersion() + " of " + reference
                    + " was signed off by " + now.getSignedOffBy() + " while this sign-off was being recorded");
        }
        CreditProposal saved = proposals.findById(id).orElseThrow();
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("proposalId", saved.getId());
        detail.put("version", saved.getVersion());
        detail.put("format", saved.getFormat() == null ? "" : saved.getFormat());
        detail.put("generatedBy", saved.getGeneratedBy() == null ? "" : saved.getGeneratedBy());
        detail.put("generatedAt", String.valueOf(saved.getGeneratedAt()));
        detail.put("llmDrafted", saved.isLlmDrafted());
        audit.human(actor, "CREDIT_PROPOSAL_SIGNED_OFF", "Application", reference,
                "Signed off credit proposal v%d (%s format), generated by %s".formatted(saved.getVersion(),
                        saved.getFormat() == null ? "STANDARD" : saved.getFormat(), saved.getGeneratedBy()),
                detail);
        return saved;
    }

    /**
     * Combined credit proposal across every member of a borrower group (PRD §8,
     * "combining credit proposal of group companies"). Stored as a normal
     * {@link CreditProposal} with {@code applicationReference = "GRP:" + groupRef}
     * so versioning/history reuse the existing repository, and the figures are
     * <em>quoted</em> from each member's upstream services — never invented and
     * never mutated.
     *
     * <h2>Attribution</h2>
     * <p>The markdown assembly here calls no model, but the method's FIRST statement does: it
     * invokes {@code GroupInsightsService.insights(..)} synchronously and then embeds
     * {@code insights.narrative()} — which that service may have had a model draft — verbatim into
     * the document this event records. A hard-coded {@code modelCall: false} was therefore a false
     * NEGATIVE whenever a provider is configured: the artefact carried model prose while its own
     * generation event denied a model was involved, which hides a real model decision exactly as an
     * {@code audit.ai} stamp on a no-model run invents one. So the stamp follows
     * {@code insights.narrativeLlmDrafted()} — that run's own observation — and the provenance block
     * above follows the same flag, so the trail and the artefact can no longer disagree. The sibling
     * {@code GROUP_INSIGHTS_GENERATED} event still attributes the drafting itself.</p>
     */
    @Transactional
    public CreditProposal generateForGroup(String groupReference, String actor) {
        keyedLock.lock("credit-proposal", "group:" + groupReference);
        // The insights service already fetches group + exposure + per-member envelope/risk
        // and stamps GROUP_INSIGHTS_GENERATED itself. Re-fetching them here doubles
        // the cross-service round-trips AND double-stamps the audit trail, so we read
        // everything we need off the insights record.
        GroupInsights insights = groupInsights.insights(groupReference, actor);

        Md md = new Md();
        md.h1("Combined credit proposal · " + nv(insights.groupName())
                + " (" + insights.groupReference() + ")");
        md.muted("Group-level rollup of every tagged member's authoritative figures. Advisory, grounded, "
                + "human-gated. No figure below is computed by the model — they are quoted verbatim from the "
                + "rating / capital / pricing / origination services.");
        md.spacer();

        // 1) Group summary
        md.h2("1. Group summary");
        md.bullets(
                bullet("Group reference", insights.groupReference()),
                bullet("Group RM", nv(insights.groupRm())),
                bullet("Country", nv(insights.country())),
                bullet("Multi-country", String.valueOf(insights.multiCountry())),
                bullet("Members tagged", String.valueOf(insights.memberCount())),
                bullet("Active obligors", String.valueOf(insights.obligorCount())),
                bullet("Members with live application", String.valueOf(insights.membersWithApplication())),
                bullet("Members below RAROC hurdle (advisory)", String.valueOf(insights.membersBelowHurdle())),
                bullet("Members with rating override", String.valueOf(insights.membersOverridden())));

        // 2) Group-level aggregates
        md.h2("2. Group-level aggregates (deterministic, unchanged)");
        Map<String, String> rollup = new LinkedHashMap<>();
        insights.totalExposureByCurrency().forEach((ccy, amt) ->
                rollup.put("Proposed exposure · " + ccy, String.format(Locale.UK, "%,.0f", amt)));
        if (insights.weightedAveragePd() != null) {
            rollup.put("Weighted-average PD", pct(insights.weightedAveragePd()));
        }
        if (insights.weightedAverageRaroc() != null) {
            rollup.put("Weighted-average RAROC", pct(insights.weightedAverageRaroc()));
        }
        if (insights.lowestGrade() != null) {
            rollup.put("Grade band (best → weakest)",
                    insights.highestGrade() + " → " + insights.lowestGrade());
        }
        if (insights.groupGrade() != null) {
            rollup.put("Group grade (advisory, derived)", insights.groupGrade());
            rollup.put("Group grade method", insights.groupGradeMethod());
        }
        md.kvBlock(rollup);

        // Section numbering is dynamic so we don't skip an integer when concentrations
        // or callouts are empty (a single-currency / single-segment book had been
        // rendering "2. → 4. → 5." with no "3.").
        int section = 3;
        if (!insights.concentrations().isEmpty()) {
            md.h2(section++ + ". Concentrations (advisory)");
            for (String c : insights.concentrations()) {
                md.line("- " + c);
            }
        }
        if (!insights.riskCallouts().isEmpty()) {
            md.h2(section++ + ". Risk callouts (advisory)");
            for (String c : insights.riskCallouts()) {
                md.line("- " + c);
            }
        }

        // Per-member sections — each pulls the member's deterministic figures verbatim.
        md.h2(section++ + ". Per-member breakdown");
        for (GroupMemberInsight m : insights.members()) {
            md.line("**" + m.counterpartyName() + "** · " + m.counterpartyRef()
                    + " · " + nv(m.segment()) + " · " + nv(m.recordType())
                    + " · RM " + nv(m.rm()));
            if (m.latestApplicationReference() == null) {
                md.line("_No live application on file._");
                continue;
            }
            Map<String, String> mv = new LinkedHashMap<>();
            mv.put("Latest application", m.latestApplicationReference()
                    + " · " + nv(m.applicationStatus()));
            if (m.finalGrade() != null) {
                mv.put("Rating (model → final)",
                        nv(m.modelGrade()) + " → " + m.finalGrade()
                                + (m.ratingConfirmed() ? " ✓" : " · unconfirmed")
                                + (m.ratingOverridden() ? " · OVERRIDDEN" : ""));
            }
            if (m.pd() != null) mv.put("PD", pct(m.pd()));
            if (m.exposure() != null) mv.put("Proposed exposure",
                    String.format(Locale.UK, "%,.0f", m.exposure()) + " " + nv(m.currency()));
            mv.put("Facilities", String.valueOf(m.facilityCount()));
            mv.put("Covenants", String.valueOf(m.covenantCount()));
            if (m.recommendedRate() != null) {
                mv.put("Pricing (advisory)",
                        "rate " + pct(m.recommendedRate())
                                + " · RAROC " + (m.raroc() == null ? "—" : pct(m.raroc()))
                                + " vs hurdle " + (m.hurdleRaroc() == null ? "—" : pct(m.hurdleRaroc()))
                                + (m.belowHurdle() ? " · BELOW HURDLE" : ""));
            }
            md.kvBlock(mv);
        }

        // Narrative
        md.h2(section++ + ". Advisory narrative");
        md.line(insights.narrative());

        // Provenance
        md.h2(section + ". Provenance and governance");
        md.bullets(
                // Follows the SAME observation as the stamp below: the rollup narrative is the one
                // string here a model may have written, and GroupInsights carries whether it did.
                // Claiming "AI-assisted" on every run described deterministic prose as model-written
                // on the shipped provider=none default; denying it on every run would hide a real
                // model decision when a provider IS configured. Both are the same defect.
                bullet("Generated by", insights.narrativeLlmDrafted()
                        ? "Helix · proposal-generator (deterministic rollup; advisory narrative model-drafted"
                          + (insights.narrativeLlmModel() == null || insights.narrativeLlmModel().isBlank()
                                ? "" : " by " + insights.narrativeLlmModel())
                          + "; human signs)"
                        : "Helix · proposal-generator (deterministic rollup — no model was called; human signs)"),
                bullet("Grounding",
                        "Every figure above is quoted verbatim from a platform service — none are invented or "
                                + "recomputed by this report"),
                bullet("Approval",
                        "AI cannot approve. A named human at the required group-level authority must sign each "
                                + "member proposal AND this combined rollup."),
                bullet("Member proposals",
                        "Linkages to per-member credit proposals remain authoritative; this rollup never "
                                + "supersedes them."));

        // Citations: one upstream lookup per member + the group endpoints.
        Map<String, Object> citations = new LinkedHashMap<>();
        citations.put("group",
                "counterparty-service GET /api/initiation/groups/by-reference/" + groupReference);
        citations.put("groupExposure",
                "counterparty-service GET /api/initiation/groups/by-reference/" + groupReference + "/exposure");
        Map<String, Object> memberCitations = new LinkedHashMap<>();
        for (GroupMemberInsight m : insights.members()) {
            memberCitations.put(m.counterpartyRef(),
                    "origination-service GET /api/applications/by-counterparty/" + m.counterpartyRef());
        }
        citations.put("members", memberCitations);

        String groupKey = "GRP:" + groupReference;
        int version = proposals.findFirstByApplicationReferenceOrderByVersionDesc(groupKey)
                .map(p -> p.getVersion() + 1).orElse(1);

        CreditProposal p = new CreditProposal();
        p.setApplicationReference(groupKey);
        p.setVersion(version);
        p.setMarkdown(md.markdown());
        p.setHtml(md.html());
        p.setCitations(citations);
        p.setSections(List.of(
                "Group summary", "Group-level aggregates", "Concentrations", "Risk callouts",
                "Per-member breakdown", "Advisory narrative", "Provenance"));
        // The combined group rollup has its own bespoke section set (not the per-deal CAM layout);
        // it is stamped STANDARD so the format column is populated without changing that layout.
        p.setFormat("STANDARD");
        p.setGeneratedBy(actor);
        // Same observation on the row itself, for the print / PDF renderer that reads it later: the
        // embedded rollup narrative is model-written exactly when the insights run said it was.
        p.setLlmDrafted(insights.narrativeLlmDrafted());
        CreditProposal saved = proposals.save(p);
        // ATTRIBUTION: the markdown/html assembly is deterministic, but this method's own run
        // causes a model call when one is configured — insights(..) above, whose narrative is then
        // embedded verbatim in the document saved here. So the stamp follows that run's observation
        // rather than a constant: AI/modelCall=true when the embedded prose is model-written,
        // SYSTEM/engine with modelCall=false on the shipped provider=none default, where every
        // string in this document is deterministic Java. The llm keys appear only on the branch that
        // earned them, and narrativeSource still points at the sibling GROUP_INSIGHTS_GENERATED
        // event that attributes the drafting act itself.
        Map<String, Object> groupDetail = new LinkedHashMap<>();
        groupDetail.put("version", version);
        groupDetail.put("memberCount", insights.memberCount());
        groupDetail.put("membersWithApplication", insights.membersWithApplication());
        groupDetail.put("membersBelowHurdle", insights.membersBelowHurdle());
        groupDetail.put("advisory", true);
        groupDetail.put("narrativeSource", "GROUP_INSIGHTS_GENERATED");
        if (insights.narrativeLlmDrafted()) {
            groupDetail.put("llmDrafted", true);
            groupDetail.put("llmModel", insights.narrativeLlmModel());
        }
        audit.advisory(insights.narrativeLlmDrafted(), "proposal-generator",
                "GROUP_CREDIT_PROPOSAL_GENERATED", "Group", insights.groupReference(),
                "Generated combined group proposal v%d for %s — %d member(s), %d with application"
                        .formatted(version, nv(insights.groupName()), insights.memberCount(), insights.membersWithApplication()),
                groupDetail);
        return saved;
    }

    // ----------------------------------------------------------- section builders (keyed)

    /** Immutable bundle of the deal figures every section builder renders from. The {@code profile}
     *  is DESCRIPTIVE borrower master data (extended profile) — best-effort and may be null; it is
     *  never a figure source and never alters an authoritative value. */
    private record Ctx(DealEnvelopeDto env, RiskSummaryDto rs, List<Covenant> covs, CreditDecision dec,
                       Map<String, Object> profile, ModelUse modelUse, RenewalPackReads.Pack pack) {
    }

    /**
     * One run's own observation of whether a model actually drafted prose into the document being
     * assembled. The section builders run AFTER the caller has made the executive-narrative call, so
     * the caller cannot know the answer up front — it collects it here as each advisory narrative
     * lands. Deliberately mutable and deliberately not a figure: it carries the attribution the
     * {@code CREDIT_PROPOSAL_GENERATED} stamp needs and nothing else.
     */
    private static final class ModelUse {
        private boolean used;
        private String model;

        void mark(String m) {
            used = true;
            if (model == null && m != null && !m.isBlank()) model = m;
        }

        boolean used() {
            return used;
        }

        String model() {
            return model;
        }
    }

    /** Dispatch a stable section key to its builder. Unknown keys are skipped (forward-compatible). */
    /** Human-CONFIRMED AI commentary section labels (parallel to CommentaryService.SECTIONS). */
    private static final Map<String, String> COMMENTARY_TITLES = new LinkedHashMap<>() {{
        put("industry_outlook", "Industry outlook");
        put("management_quality", "Management quality");
        put("financial_commentary", "Financial commentary");
        put("structure_commentary", "Structure commentary");
        put("risk_commentary", "Risk commentary");
    }};

    /**
     * Weave any human-CONFIRMED advisory commentary for this deal INTO the proposal document, so
     * commentary is part of the proposal itself (not a separate module). Only CONFIRMED rows flow in
     * (DRAFT / REJECTED ignored); the newest confirmed row per section wins. No figures are produced
     * — the narrative is advisory prose. When there is no confirmed commentary this appends nothing,
     * so the proposal is byte-identical to today.
     *
     * <h2>Attribution</h2>
     * <p>Each block follows {@code ProposalCommentary.llmDrafted} — the drafting run's OWN observation
     * of whether a model answered, the same flag its {@code COMMENTARY_DRAFTED} stamp follows. It used
     * to print "Advisory narrative drafted by AI and confirmed by a named human" for every confirmed
     * row, which on the shipped provider=none default describes deterministically-composed prose as
     * model-written, inside the document a client and an examiner read. The human-confirmation half
     * of the claim was always true and is kept verbatim; only the authorship half now follows the
     * evidence, per row, because a proposal can weave BOTH kinds at once.</p>
     */
    /**
     * Folds the CONFIRMED commentary's own drafting fact into this run's {@link ModelUse}.
     *
     * <p>Called BEFORE the section loop, because {@code provenance} is itself a section and
     * {@link #renderConfirmedCommentary} runs after the loop — so without this the provenance
     * bullet and {@code CreditProposal.llmDrafted} would both be computed from a {@code modelUse}
     * that has never seen the commentary woven into the same document. That is the under-claiming
     * half of the same defect: the artefact's own chip could read "no model call" over a body whose
     * commentary block says "model-drafted, confirmed by &lt;name&gt;".</p>
     *
     * <p>{@code mark(null)} on purpose — the commentary rows record THAT a model drafted them, not
     * which, and inventing a model id to fill the field would be the kind of detail this round
     * exists to remove.</p>
     */
    /** Legacy (built-in, source null) and BUILT_IN_FALLBACK rows: what the "human-confirmed" block weaves. */
    private static boolean builtInRow(com.helix.decision.entity.ProposalCommentary c) {
        return c.getSource() == null || "BUILT_IN_FALLBACK".equals(c.getSource());
    }

    private void markCommentaryModelUse(String reference, ModelUse modelUse, com.helix.decision.service.AiCamMemoService.AiCamWeave weave) {
        List<com.helix.decision.entity.ProposalCommentary> all =
                commentary.findByApplicationReferenceOrderByIdDesc(reference);
        if (all == null) return;
        boolean drafted = all.stream()
                .filter(c -> "CONFIRMED".equals(c.getStatus()))
                .filter(CreditProposalService::builtInRow)
                .filter(c -> !weave.coveredSlots().contains(c.getSection()))
                .anyMatch(com.helix.decision.entity.ProposalCommentary::isLlmDrafted);
        boolean aicam = weave.woven().stream().anyMatch(com.helix.decision.entity.ProposalCommentary::isLlmDrafted);
        if (drafted || aicam) modelUse.mark(null);
    }

    private void renderConfirmedCommentary(Md md, String reference, com.helix.decision.service.AiCamMemoService.AiCamWeave weave) {
        List<com.helix.decision.entity.ProposalCommentary> all =
                commentary.findByApplicationReferenceOrderByIdDesc(reference);
        if (all == null || all.isEmpty()) return;
        Map<String, com.helix.decision.entity.ProposalCommentary> bySection = new LinkedHashMap<>();
        List<String> superseded = new java.util.ArrayList<>();
        for (com.helix.decision.entity.ProposalCommentary c : all) {
            if (!"CONFIRMED".equals(c.getStatus()) || !builtInRow(c)) continue;
            if (weave.coveredSlots().contains(c.getSection())) {
                String t = COMMENTARY_TITLES.getOrDefault(c.getSection(), c.getSection());
                if (!superseded.contains(t)) superseded.add(t);
                continue;
            }
            bySection.putIfAbsent(c.getSection(), c);
        }
        if (bySection.isEmpty() && superseded.isEmpty()) return;
        boolean anyModelDrafted = bySection.values().stream()
                .anyMatch(com.helix.decision.entity.ProposalCommentary::isLlmDrafted);
        md.spacer();
        md.h2("Advisory commentary — human-confirmed");
        md.muted((anyModelDrafted
                        ? "Advisory narrative, model-drafted where marked below, confirmed by a named human "
                        : "Advisory narrative, composed deterministically — no model was called — confirmed by a named human ")
                + "(maker ≠ checker). "
                + "Figures are quoted from the deterministic record; this commentary introduces none.");
        if (!superseded.isEmpty()) {
            md.muted("Superseded by human-approved AI CAM narrative: " + String.join(", ", superseded) + ".");
        }
        for (String key : COMMENTARY_TITLES.keySet()) {
            var c = bySection.remove(key);
            if (c != null) appendCommentary(md, key, c, weave.anyMemo());
        }
        for (var e : bySection.entrySet()) appendCommentary(md, e.getKey(), e.getValue(), weave.anyMemo());
    }

    private void appendCommentary(Md md, String key, com.helix.decision.entity.ProposalCommentary c,
                                  boolean aiCamMemoExists) {
        String how;
        if ("BUILT_IN_FALLBACK".equals(c.getSource())) {
            Object reason = c.getSources() == null ? null : c.getSources().get("fallbackReason");
            how = "deterministically composed (built-in fallback: "
                    + ("MODULE_UNREACHABLE".equals(reason) ? "AI CAM was unreachable"
                    : "MODULE_FAILED".equals(reason) ? "the AI CAM run failed"
                    : "no AI CAM section covers it") + ")";
        } else {
            how = (c.isLlmDrafted() ? "AI-drafted" : "deterministically composed")
                    + (aiCamMemoExists ? " (built-in drafter, not AI CAM)" : "");
        }
        md.line("**" + COMMENTARY_TITLES.getOrDefault(key, key) + "** — " + how + ", confirmed by "
                + (c.getReviewedBy() == null ? "reviewer" : c.getReviewedBy()));
        if (c.getNarrative() != null && !c.getNarrative().isBlank()) md.line(c.getNarrative().strip());
        List<String> bp = c.getBulletPoints();
        if (bp != null) {
            for (String b : bp) md.line("• " + b);
        }
    }

    /** Human-approved AI CAM narrative (module step 4): fresh rows woven, stale rows withheld with a note. */
    private void renderAiCamNarrative(Md md, com.helix.decision.service.AiCamMemoService.AiCamWeave weave) {
        md.spacer();
        md.h2("AI CAM narrative — human-approved");
        boolean anyLlm = weave.woven().stream().anyMatch(com.helix.decision.entity.ProposalCommentary::isLlmDrafted);
        java.util.Set<String> memoIds = new java.util.LinkedHashSet<>();
        java.util.Set<String> pkgs = new java.util.LinkedHashSet<>();
        for (var c : weave.woven()) {
            memoIds.add("#" + c.getMemoId());
            pkgs.add(c.getPackageSha256() == null ? "?" : c.getPackageSha256().substring(0, 12));
        }
        if (!weave.woven().isEmpty()) {
            md.muted("Narrative drafted by AI CAM around CPS's figures of record (package " + String.join(", ", pkgs)
                    + ", memo " + String.join(", ", memoIds) + ")"
                    + (anyLlm ? ", model-drafted where marked below"
                    : ", composed by AI CAM's offline composer — no model was called")
                    + ". Each section was approved by a named person who did not request it. Every figure in the "
                    + "sections above is CPS's own deterministic render; a figure in this narrative that is not in "
                    + "the package is listed beneath its section.");
        }
        for (var c : weave.woven()) {
            md.line("**" + c.getModuleSectionName() + "** — AI CAM narrative ("
                    + (c.isLlmDrafted() ? "model-drafted" : "offline composer, no model called") + "), requested by "
                    + c.getDraftedBy() + ", approved by " + c.getReviewedBy()
                    + (c.getEditedBy() != null ? ", edited by " + c.getEditedBy() : ""));
            if (c.getNarrative() != null) md.line(c.getNarrative().strip());
            if (c.getFlaggedCount() != null && c.getFlaggedCount() > 0) {
                List<String> tokens = new java.util.ArrayList<>();
                Object fl = c.getFigureCheck() == null ? null : c.getFigureCheck().get("flagged");
                if (fl instanceof List<?> l) {
                    for (Object o : l) if (o instanceof Map<?, ?> m) tokens.add(String.valueOf(m.get("token")));
                }
                md.muted("Figures not in the CPS figures package (CPS figure check): " + String.join(", ", tokens));
            }
        }
        for (var w : weave.withheld()) {
            String old12 = w.draftedFiguresSha() == null ? "?" : w.draftedFiguresSha().substring(0, 12);
            String new12 = w.currentFiguresSha() == null ? "?" : w.currentFiguresSha().substring(0, 12);
            md.muted("AI CAM narrative for " + w.row().getModuleSectionName() + " withheld from this version: drafted "
                    + "against figures " + old12 + "; the figures of record are now " + new12
                    + (w.error() != null ? " (freshness could not be verified: " + w.error() + ")" : "")
                    + ". Request a new memo and approve it again.");
        }
    }

    private static Map<String, Object> aiCamCitation(com.helix.decision.service.AiCamMemoService.AiCamWeave weave) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("narrativeIds", weave.woven().stream().map(com.helix.decision.entity.ProposalCommentary::getId).toList());
        m.put("memoIds", weave.woven().stream().map(com.helix.decision.entity.ProposalCommentary::getMemoId).distinct().toList());
        m.put("packageSha256s", weave.woven().stream().map(com.helix.decision.entity.ProposalCommentary::getPackageSha256).distinct().toList());
        return m;
    }

    private void renderSection(String key, Md md, Ctx ctx, boolean inlineSublimits) {
        switch (key) {
            case "executive_summary" -> secExecutiveSummary(md, ctx);
            case "facilities" -> secFacilities(md, ctx, inlineSublimits);
            case "sublimits" -> secSublimits(md, ctx);
            case "collateral" -> secCollateral(md, ctx);
            case "financials" -> secFinancials(md, ctx);
            case "ratios" -> secRatios(md, ctx);
            case "rating" -> secRating(md, ctx);
            case "capital" -> secCapital(md, ctx);
            case "pricing" -> secPricing(md, ctx);
            case "covenants" -> secCovenants(md, ctx);
            case "routing" -> secRouting(md, ctx);
            case "provenance" -> secProvenance(md, ctx);
            case "charges" -> secCharges(md, ctx);
            // segment-specific — render already-computed figures only (no new authoritative math)
            case "dscr_waterfall" -> secDscrWaterfall(md, ctx);
            case "rent_roll" -> secRentRoll(md, ctx);
            case "scf_program" -> secScfProgram(md, ctx);
            // richer bank-CAM sections — grounded where data exists, else advisory prose / graceful note.
            // None of these produce or mutate an authoritative figure; every figure is quoted verbatim.
            case "borrower_background" -> secBorrowerBackground(md, ctx);
            case "management" -> secBorrowerBackground(md, ctx);   // alias — company & management overview
            case "industry_outlook" -> secIndustryOutlook(md, ctx);
            case "financial_trend" -> secFinancialTrend(md, ctx);
            case "key_risks_mitigants" -> secKeyRisksMitigants(md, ctx);
            case "security_perfection" -> secSecurityPerfection(md, ctx);
            case "account_conduct" -> secAccountConduct(md, ctx);
            case "deviations" -> secDeviations(md, ctx);
            case "raroc_profitability" -> secRarocProfitability(md, ctx);
            case "esg" -> secEsg(md, ctx);
            case "conditions" -> secConditions(md, ctx);
            case "recommendation" -> secRecommendation(md, ctx);
            case "regulatory_compliance" -> secRegulatoryCompliance(md, ctx);
            // U1 lane b (RENEWAL_CAM): quoted reads, each "Not stated" with the reason when the source holds nothing
            case "assessment" -> secAssessment(md, ctx);
            case "prior_condition_compliance" -> secPriorConditionCompliance(md, ctx);
            case "projection_validation" -> secProjectionValidation(md, ctx);
            default -> { /* unknown key — skip */ }
        }
    }

    private void secExecutiveSummary(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        RiskSummaryDto rs = ctx.rs();
        md.h2("1. Executive summary");
        md.bullets(
                bullet("Borrower", env.counterpartyName()),
                bullet("Jurisdiction · segment", env.jurisdiction() + " · " + env.segment()),
                bullet("Proposed total exposure", money(env.totalProposedAmount(), env.currency())),
                bullet("Number of proposed facilities", String.valueOf(env.facilities() == null ? 0 : env.facilities().size())),
                bullet("Indicative tenor", env.tenorMonths() + " months"),
                bullet("Final grade (analyst proposed / approver confirmed)", rs.rating().finalGrade()
                        + (Boolean.TRUE.equals(rs.rating().confirmed()) ? " ✓" : " · unconfirmed")),
                bullet("RAROC (advisory)", rs.pricing() == null ? "—" :
                        pct(rs.pricing().raroc()) + " vs hurdle " + pct(rs.pricing().hurdleRaroc())
                                + (rs.pricing().belowHurdle() ? " · BELOW HURDLE" : "")));
    }

    private void secFacilities(Md md, Ctx ctx, boolean inlineSublimits) {
        DealEnvelopeDto env = ctx.env();
        md.h2("2. Facilities proposed");
        if (env.facilities() == null || env.facilities().isEmpty()) {
            md.line("_No facilities recorded._");
        } else {
            md.table(new String[]{"Ord", "Type", "Amount", "Tenor", "Purpose", "Indicative rate"});
            for (var f : env.facilities()) {
                md.row(String.valueOf(f.ordinal() + (f.primary() ? "★" : "")),
                        f.facilityType(), money(f.amount(), f.currency()),
                        f.tenorMonths() + "m", nv(f.purpose()),
                        f.indicativeRate() == null ? "—" : pct(f.indicativeRate()));
            }
        }
        if (inlineSublimits) secSublimits(md, ctx);
    }

    private void secSublimits(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        // 2b) Sublimits and interchangeability per facility
        boolean anySublimits = env.facilities() != null && env.facilities().stream()
                .anyMatch(f -> f.sublimits() != null && !f.sublimits().isEmpty());
        if (anySublimits) {
            md.h2("2b. Sublimits and interchangeability");
            for (var f : env.facilities()) {
                if (f.sublimits() == null || f.sublimits().isEmpty()) continue;
                md.line("**" + f.facilityType() + " · " + money(f.amount(), f.currency()) + "** — sublimit total "
                        + money(f.sublimitTotal(), f.currency()) + " · headroom " + money(f.sublimitHeadroom(), f.currency()));
                md.table(new String[]{"Code", "Product", "Amount", "Tenor", "Interchangeable group", "Purpose"});
                for (var s : f.sublimits()) {
                    md.row(s.code(), s.productType(), money(s.amount(), s.currency()),
                            s.tenorMonths() == null ? "—" : s.tenorMonths() + "m",
                            s.interchangeableGroup() == null ? "fixed (hard cap)" : s.interchangeableGroup(),
                            nv(s.purpose()));
                }
                if (f.interchangeabilityGroups() != null && !f.interchangeabilityGroups().isEmpty()) {
                    md.line("Fungibility pools (utilisation may move freely within each):");
                    for (var g : f.interchangeabilityGroups()) {
                        md.line("- **" + g.groupKey() + "** · combined cap "
                                + money(g.combinedCap(), g.currency()) + " · members: "
                                + String.join(", ", g.memberCodes()));
                    }
                }
            }
        }
    }

    private void secCollateral(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("3. Collateral and security");
        if (env.collaterals() == null || env.collaterals().isEmpty()) {
            md.line("_Unsecured / no collateral recorded._");
        } else {
            md.table(new String[]{"Type", "Description", "Market value", "Haircut", "Effective", "Perfection"});
            for (var c : env.collaterals()) {
                md.row(c.collateralType(), nv(c.description()), money(c.marketValue(), env.currency()),
                        pct(c.haircut()), money(c.effectiveValue(), env.currency()), c.perfectionStatus());
            }
            md.line("**Total effective coverage:** " + money(env.totalCollateralCover(), env.currency()));
        }
    }

    private void secFinancials(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("4. Financial position (latest period)");
        md.kvBlock(format(env.latestFinancials(), Map.of(
                "REVENUE", "Revenue", "EBITDA", "EBITDA", "PAT", "PAT", "TOTAL_DEBT", "Total debt",
                "CASH", "Cash", "NET_WORTH", "Net worth", "CFO", "Cash flow from ops")));
    }

    private void secRatios(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("Ratios");
        md.kvBlock(formatRatios(env.ratios(), Map.of(
                "NET_LEVERAGE", "Net leverage", "INTEREST_COVERAGE", "Interest coverage",
                "DSCR", "DSCR", "EBITDA_MARGIN", "EBITDA margin", "CURRENT_RATIO", "Current ratio",
                "GEARING", "Gearing", "RETURN_ON_EQUITY", "Return on equity")));
    }

    private void secRating(Md md, Ctx ctx) {
        RiskSummaryDto rs = ctx.rs();
        md.h2("5. Risk rating");
        md.line("Model proposed **" + rs.rating().modelGrade() + "** · final **" + rs.rating().finalGrade()
                + "** · PD " + pct(rs.rating().pd()));
        if (rs.rating().overridden()) {
            md.line("> **Override applied** — escalation: " + rs.rating().escalated());
        }
    }

    private void secCapital(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        RiskSummaryDto rs = ctx.rs();
        md.h2("6. Capital projection (for RAROC)");
        md.line("_Note: the bank's capital engine remains the system of record. This figure is an internal projection used by the pricing engine only._");
        if (rs.capital() != null) {
            md.kvBlock(Map.of(
                    "Exposure class", rs.capital().exposureClass(),
                    "RWA (projected)", money(rs.capital().rwa(), env.currency()),
                    "Capital projection", money(rs.capital().capitalRequired(), env.currency())));
        }
    }

    private void secPricing(Md md, Ctx ctx) {
        RiskSummaryDto rs = ctx.rs();
        md.h2("7. Risk-adjusted pricing (advisory)");
        if (rs.pricing() != null) {
            md.kvBlock(Map.of(
                    "Recommended rate", pct(rs.pricing().recommendedRate()),
                    "RAROC", pct(rs.pricing().raroc()),
                    "Hurdle", pct(rs.pricing().hurdleRaroc()),
                    "Status", rs.pricing().belowHurdle() ? "Below hurdle — escalate" : "Clears hurdle"));
        }
    }

    private void secCovenants(Md md, Ctx ctx) {
        List<Covenant> covs = ctx.covs();
        md.h2("8. Covenants");
        if (covs.isEmpty()) {
            md.line("_No covenants set._");
        } else {
            md.table(new String[]{"Type", "Metric", "Test", "Frequency", "Severity"});
            for (Covenant c : covs) {
                md.row(c.getCovenantType(), c.getMetric(), c.getOperator() + " " + c.getThreshold(),
                        c.getTestFrequency(), c.getBreachSeverity());
            }
        }
    }

    private void secRouting(Md md, Ctx ctx) {
        CreditDecision dec = ctx.dec();
        md.h2("9. Routing & decision");
        if (dec != null) {
            md.line("Routed to **" + dec.getRequiredAuthority() + "** authority. Status: " + dec.getStatus()
                    + (dec.getOutcome() == null ? "" : " · " + dec.getOutcome() + " by " + dec.getDecidedBy()));
            if (dec.getDeviations() != null && !dec.getDeviations().isEmpty()) {
                md.line("Deviations:");
                dec.getDeviations().forEach(d -> md.line("- " + d));
            }
            if (dec.getConditions() != null && !dec.getConditions().isEmpty()) {
                md.line("Conditions:");
                dec.getConditions().forEach(d -> md.line("- " + d));
            }
        } else {
            md.line("_Not yet routed for approval._");
        }
    }

    private void secProvenance(Md md, Ctx ctx) {
        md.h2("10. Provenance and governance");
        md.bullets(
                // Follows the run's OWN observation. "(AI-assisted, human signs)" was printed on
                // every proposal in every format, including the shipped no-model default — in the
                // most-read artefact this service produces, and on the same page as a print chip
                // that now says no model was called. One of the two had to be lying, and it was
                // this one. ctx.modelUse() covers the executive narrative, the section builders AND
                // the confirmed commentary woven in below (see markCommentaryModelUse), so the
                // whole document is described by one fact rather than by whichever part a reader
                // happens to look at.
                bullet("Generated by", ctx.modelUse().used()
                        ? "Helix · proposal-generator (AI-assisted narrative, human signs)"
                        : "Helix · proposal-generator (deterministic — no model was called; human signs)"),
                bullet("Grounding", "Every figure above is quoted from a platform service; no figure is invented by the model"),
                bullet("Approval", "AI cannot approve. A named human at the required authority must sign."));
    }

    // ---- segment-specific builders — render EXISTING figures only, graceful when absent ----

    private void secDscrWaterfall(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("DSCR & cashflow waterfall (advisory)");
        md.line("_Coverage figures quoted from the deal's spread — no figure is recomputed here._");
        Map<String, Double> ratios = env.ratios();
        Map<String, Double> fin = env.latestFinancials();
        Map<String, String> kv = new LinkedHashMap<>();
        putRatio(kv, ratios, "DSCR", "DSCR (x)");
        putRatio(kv, ratios, "INTEREST_COVERAGE", "Interest coverage (x)");
        putMoney(kv, fin, "CFO", "Cash flow from ops", env.currency());
        putMoney(kv, fin, "TOTAL_DEBT", "Total debt", env.currency());
        if (kv.isEmpty()) md.line("_No DSCR / cashflow data captured for this deal — not applicable._");
        else md.kvBlock(kv);
    }

    private void secRentRoll(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("Rent roll & lease profile (advisory)");
        md.line("_Lease-rental figures quoted from the deal's spread — no figure is recomputed here._");
        Map<String, Double> ratios = env.ratios();
        Map<String, String> kv = new LinkedHashMap<>();
        putRatio(kv, ratios, "CAM_RENTAL_DSCR", "Rental cover (x of debt service)");
        putRatio(kv, ratios, "CAM_LTV", "Loan-to-value (x)");
        putRatio(kv, ratios, "DSCR", "DSCR (x)");
        if (kv.isEmpty()) md.line("_No lease-rental data captured for this deal — not applicable._");
        else md.kvBlock(kv);
    }

    private void secScfProgram(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("Supply-chain-finance programme (advisory)");
        md.line("_Programme figures quoted from the deal's spread — no figure is recomputed here._");
        Map<String, Double> ratios = env.ratios();
        Map<String, String> kv = new LinkedHashMap<>();
        putRatio(kv, ratios, "ANCHOR_DEPENDENCE", "Anchor dependence (x)");
        putRatio(kv, ratios, "DILUTION_RATE", "Invoice dilution rate (x)");
        putRatio(kv, ratios, "RECEIVABLE_DAYS", "Anchor receivable days");
        if (kv.isEmpty()) md.line("_No supply-chain-finance programme data captured for this deal — not applicable._");
        else md.kvBlock(kv);
    }

    private static void putRatio(Map<String, String> kv, Map<String, Double> ratios, String key, String label) {
        Double v = ratios == null ? null : ratios.get(key);
        if (v != null) kv.put(label, String.format(Locale.UK, "%.2f", v));
    }

    private static void putMoney(Map<String, String> kv, Map<String, Double> vals, String key, String label, String ccy) {
        Double v = vals == null ? null : vals.get(key);
        if (v != null) kv.put(label, money(v, ccy));
    }

    // ---- richer bank-CAM section builders -------------------------------------------------------
    // Each is GROUNDED where the data exists (envelope / risk summary / local CAD·CP·perfection·
    // annexure records) and degrades to an ADVISORY prose narrative or a short "not available" line
    // otherwise. NONE mutates or produces an authoritative figure — every figure is quoted verbatim,
    // and the advisory narrative is prose-only and fail-soft (no provider ⇒ deterministic content).

    /** Company & management overview. Also aliased from the {@code management} key. */
    private void secBorrowerBackground(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("Borrower background & management (advisory)");
        md.bullets(
                bullet("Borrower", nv(env.counterpartyName())),
                bullet("Jurisdiction · segment", nv(env.jurisdiction()) + " · " + nv(env.segment())),
                bullet("Proposed total exposure", money(env.totalProposedAmount(), env.currency())),
                bullet("Facility lines", String.valueOf(env.facilities() == null ? 0 : env.facilities().size())),
                bullet("Indicative tenor", env.tenorMonths() + " months"));
        // DETERMINISTIC borrower-master facts (constitution / address / directors / auditor / external
        // ratings) rendered above the advisory narrative. Fail-soft: renders nothing when no profile is
        // captured, so the section degrades to today's behaviour. Descriptive only — never a figure.
        renderBorrowerProfileFacts(md, ctx.profile());
        LlmResult n = advisoryNarrative("proposal-borrower-background",
                "Summarise the borrower's business profile and management standing at a high level.",
                "Borrower: " + nv(env.counterpartyName()) + "; jurisdiction/segment: " + nv(env.jurisdiction())
                        + " / " + nv(env.segment()) + "; proposed exposure "
                        + money(env.totalProposedAmount(), env.currency()) + " over " + env.tenorMonths() + " months.",
                env.applicationReference());
        if (n.usable()) { ctx.modelUse().mark(n.model()); md.line(n.text().strip()); }
        else md.muted("Company & management narrative to be completed by the RM (no AI narrative provider configured).");
    }

    /** Sector view — grounded from a SECTOR_OUTLOOK master when seeded, else advisory prose. */
    private void secIndustryOutlook(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("Industry outlook (advisory)");
        Map<String, Object> outlook = sectorOutlook(env.segment());
        if (outlook != null && !outlook.isEmpty()) {
            md.muted("Sourced from the SECTOR_OUTLOOK master (config-as-data) for segment " + nv(env.segment()) + ".");
            Map<String, String> kv = new LinkedHashMap<>();
            for (String k : List.of("stance", "outlook", "summary", "headwinds", "tailwinds", "view")) {
                Object v = outlook.get(k);
                if (v != null && !String.valueOf(v).isBlank()) kv.put(cap(k), String.valueOf(v));
            }
            if (!kv.isEmpty()) { md.kvBlock(kv); return; }
        }
        LlmResult n = advisoryNarrative("proposal-industry-outlook",
                "Give a brief, balanced sector view (demand-supply, regulation, key headwinds/tailwinds) for the borrower's segment.",
                "Segment: " + nv(env.segment()) + "; jurisdiction: " + nv(env.jurisdiction()) + ".",
                env.applicationReference());
        if (n.usable()) { ctx.modelUse().mark(n.model()); md.line(n.text().strip()); }
        else md.muted("Sector outlook not available — no SECTOR_OUTLOOK master seeded and no AI narrative provider configured. Attach the industry-scenario annexure manually.");
    }

    /** MULTI-YEAR spread trend. Renders a period-over-period table when the spread has &gt;1 period. */
    private void secFinancialTrend(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("Financial trend (multi-year)");
        md.line("_Figures quoted verbatim from the deal's confirmed spread — no figure is recomputed here._");
        List<PeriodFinancialsDto> ps = env.periodFinancials();
        if (ps == null || ps.isEmpty()) {
            Map<String, String> latest = format(env.latestFinancials(), TREND_LINES);
            if (latest.isEmpty()) md.line("_No spread on record — financial trend not available._");
            else { md.muted("Single-period snapshot only (no multi-period spread captured)."); md.kvBlock(latest); }
            return;
        }
        List<String> metrics = new ArrayList<>();
        for (var e : TREND_LINES.entrySet()) {
            boolean any = ps.stream().anyMatch(p -> p.values() != null && p.values().get(e.getKey()) != null);
            if (any) metrics.add(e.getKey());
        }
        if (metrics.isEmpty()) { md.line("_Spread present but no comparable line items across periods._"); return; }
        String[] header = new String[ps.size() + 1];
        header[0] = "Metric";
        for (int i = 0; i < ps.size(); i++) {
            PeriodFinancialsDto p = ps.get(i);
            header[i + 1] = (p.label() == null ? "P" + i : p.label())
                    + (p.currency() == null ? "" : " (" + p.currency() + ")");
        }
        md.table(header);
        for (String key : metrics) {
            String[] cells = new String[ps.size() + 1];
            cells[0] = TREND_LINES.get(key);
            for (int i = 0; i < ps.size(); i++) {
                Double v = ps.get(i).values() == null ? null : ps.get(i).values().get(key);
                cells[i + 1] = v == null ? "—" : String.format(Locale.UK, "%,.0f", v);
            }
            md.row(cells);
        }
        if (ps.size() == 1) md.muted("Only one period on record — add prior-year comparatives to the spread for a fuller trend.");
    }

    /** Key risks (derived from the authoritative figures — quoted, never recomputed) + advisory mitigants. */
    private void secKeyRisksMitigants(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        RiskSummaryDto rs = ctx.rs();
        md.h2("Key risks & mitigants (advisory)");
        List<String> risks = new ArrayList<>();
        if (rs.pricing() != null && rs.pricing().belowHurdle()) {
            risks.add("Return below hurdle — RAROC " + pct(rs.pricing().raroc()) + " vs hurdle "
                    + pct(rs.pricing().hurdleRaroc()) + " (escalation required).");
        }
        if (rs.rating() != null && rs.rating().overridden()) {
            risks.add("Rating override applied — model " + nv(rs.rating().modelGrade()) + " → final "
                    + nv(rs.rating().finalGrade()) + "; ensure the override rationale is on file.");
        }
        Map<String, Double> ratios = env.ratios();
        Double dscr = ratios == null ? null : ratios.get("DSCR");
        if (dscr != null && dscr < 1.25) risks.add("Thin debt-service cover — DSCR " + String.format(Locale.UK, "%.2f", dscr) + "x (< 1.25x).");
        Double lev = ratios == null ? null : ratios.get("NET_LEVERAGE");
        if (lev != null && lev > 4.0) risks.add("Elevated leverage — net leverage " + String.format(Locale.UK, "%.2f", lev) + "x (> 4.0x).");
        Double icr = ratios == null ? null : ratios.get("INTEREST_COVERAGE");
        if (icr != null && icr < 2.0) risks.add("Weak interest cover — " + String.format(Locale.UK, "%.2f", icr) + "x (< 2.0x).");
        if (env.collaterals() == null || env.collaterals().isEmpty()) risks.add("Unsecured — no collateral recorded against the exposure.");
        if (risks.isEmpty()) {
            md.line("_No material risk flags derived from the deterministic figures. Complete the qualitative risk assessment manually._");
        } else {
            md.line("Risk flags derived from the authoritative figures (advisory — quoted, not recomputed):");
            for (String r : risks) md.line("- " + r);
        }
        LlmResult n = advisoryNarrative("proposal-key-risks",
                "Given the derived risk flags, suggest standard mitigants (covenants, security, monitoring). Do not add new risks or figures.",
                "Risk flags: " + (risks.isEmpty() ? "none material" : String.join("; ", risks)) + ".",
                env.applicationReference());
        if (n.usable()) {
            ctx.modelUse().mark(n.model());
            md.line("**Mitigants (advisory):**");
            md.line(n.text().strip());
        }
    }

    /** Perfection / CERSAI detail — envelope collateral perfection status + local perfection cases/steps. */
    private void secSecurityPerfection(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("Security & perfection status");
        boolean any = false;
        if (env.collaterals() != null && !env.collaterals().isEmpty()) {
            any = true;
            md.table(new String[]{"Type", "Description", "Effective value", "Perfection"});
            for (var c : env.collaterals()) {
                md.row(c.collateralType(), nv(c.description()), money(c.effectiveValue(), env.currency()),
                        nv(c.perfectionStatus()));
            }
        }
        for (PerfectionCase pc : perfectionCases.findByApplicationRefOrderByIdDesc(env.applicationReference())) {
            any = true;
            md.line("**Perfection case " + pc.getPerfRef() + "** · " + nv(pc.getSubjectType()) + " "
                    + nv(pc.getSubjectRef()) + " · status " + nv(pc.getStatus()));
            List<PerfectionStep> steps = perfectionSteps.findByCaseRefOrderByStepOrderAsc(pc.getPerfRef());
            if (!steps.isEmpty()) {
                md.table(new String[]{"Step", "Owner role", "Status"});
                for (PerfectionStep s : steps) md.row(nv(s.getTitle()), nv(s.getOwnerRole()), nv(s.getStatus()));
            }
        }
        if (!any) md.line("_Unsecured / no collateral or perfection case on record._");
    }

    /**
     * Banking account-conduct summary — rendered from the DETERMINISTIC borrower master (banking
     * arrangement, lead bank, dealing-since, credit bureau, defaulter / wilful / CRILC flags, the
     * existing-facilities-with-other-lenders table and the free-text conduct summary). Every value is
     * quoted as declared in the master — descriptive data, never an authoritative figure. Fail-soft:
     * when no profile / no banking detail is captured it keeps a graceful muted note.
     */
    private void secAccountConduct(Md md, Ctx ctx) {
        md.h2("Account conduct (banking summary)");
        Map<String, Object> profile = ctx.profile();
        if (profile == null || profile.isEmpty()) {
            md.muted("Account-conduct: no borrower banking data captured in the borrower master. Attach the "
                    + "banking-conduct summary manually — no figure is asserted here.");
        } else {
            secAccountConductProfile(md, profile);
        }
        secCoreBankingConduct(md, ctx);
    }

    /**
     * U1 lane b: the obligor's core-banking account conduct, portfolio-service's per-obligor read (the read the
     * figures package's cps.account_conduct section makes), each account's latest delivered period quoted verbatim.
     * A metric the core-banking system did not deliver is absent, never 0; nothing delivered, or an outage, is
     * "Not stated" with the reason.
     */
    private void secCoreBankingConduct(Md md, Ctx ctx) {
        RenewalPackReads.Conduct c = ctx.pack() != null ? ctx.pack().conduct()
                : renewalReads.accountConduct(ctx.env().applicationReference());
        if (c.body() == null) {
            md.muted("Core-banking account conduct: not stated — " + c.note() + ".");
            return;
        }
        md.line("**Core-banking account conduct** (each account's latest delivered period, quoted verbatim):");
        md.table(new String[]{"Metric", "Account", "Period", "Value", "Unit", "Currency"});
        for (com.fasterxml.jackson.databind.JsonNode v : c.body().path("latest")) {
            String value = jt(v, "codeValue").isBlank() ? jt(v, "value") : jt(v, "codeValue");
            md.row(nv(jt(v, "label")), nv(jt(v, "accountRef")), jt(v, "periodStart") + ".." + jt(v, "periodEnd"),
                    value.isBlank() ? "Not stated" : value, nv(jt(v, "unit")), nv(jt(v, "currency")));
        }
        md.muted("Source: portfolio-service GET /portfolio" + com.helix.decision.client.MemoSourcesClient.CONDUCT_PATH
                .replace("{r}", c.counterpartyRef()) + (jt(c.body(), "asOf").isBlank() ? "" : ", as of "
                + jt(c.body(), "asOf")) + ". A metric the core-banking system did not deliver is absent, never 0; "
                + "these values move no grade, capital figure or price.");
    }

    /** A JSON value as plain text: a number without exponent or trailing zeros, "" for null / missing. */
    private static String jt(com.fasterxml.jackson.databind.JsonNode n, String k) {
        com.fasterxml.jackson.databind.JsonNode v = n == null ? null : n.get(k);
        if (v == null || v.isNull() || v.isMissingNode()) return "";
        if (v.isNumber()) {
            java.math.BigDecimal bd = new java.math.BigDecimal(v.asText()).stripTrailingZeros();
            return (bd.scale() < 0 ? bd.setScale(0) : bd).toPlainString();
        }
        return v.isTextual() ? v.asText() : v.toString();
    }

    private void secAccountConductProfile(Md md, Map<String, Object> profile) {
        boolean any = false;

        Map<String, String> kv = new LinkedHashMap<>();
        putIf(kv, "Banking arrangement", ps(profile, "bankingArrangement"));
        putIf(kv, "Lead bank", ps(profile, "leadBank"));
        putIf(kv, "Dealing since", ps(profile, "dealingSince"));
        String bureau = ps(profile, "bureauName");
        String bureauScore = pnum(profile, "bureauScore");
        if (bureau != null || bureauScore != null) {
            String asOf = ps(profile, "bureauReportDate");
            kv.put("Credit bureau", coalesce(bureau, "—")
                    + (bureauScore == null ? "" : " · score " + bureauScore)
                    + (asOf == null ? "" : " · as of " + asOf));
        }
        String defaulter = ps(profile, "defaulterStatus");
        List<String> flags = new ArrayList<>();
        if (pb(profile, "willfulDefaulter")) flags.add("WILFUL DEFAULTER");
        if (pb(profile, "crilcReported")) flags.add("CRILC-reported");
        if (pb(profile, "statutoryDuesDefault")) flags.add("statutory-dues default");
        if (defaulter != null || !flags.isEmpty()) {
            kv.put("Default / watchlist status", coalesce(defaulter, "None reported")
                    + (flags.isEmpty() ? "" : " · " + String.join(" · ", flags)));
        }
        if (!kv.isEmpty()) { md.kvBlock(kv); any = true; }

        List<Map<String, Object>> facs = asList(profile.get("existingFacilities"));
        if (!facs.isEmpty()) {
            any = true;
            md.line("**Existing facilities with other lenders** (as declared — descriptive, not recomputed):");
            md.table(new String[]{"Lender", "Type", "Sanctioned", "Outstanding", "Security", "Conduct", "As of"});
            for (Map<String, Object> f : facs) {
                md.row(nv(ps(f, "lenderName")), nv(ps(f, "facilityType")),
                        nv(pnum(f, "sanctionedLimit")), nv(pnum(f, "outstanding")),
                        nv(ps(f, "security")), nv(ps(f, "conduct")), nv(ps(f, "asOfDate")));
            }
        }

        String summary = ps(profile, "accountConductSummary");
        if (summary != null) { md.line("**Account conduct summary:** " + summary); any = true; }

        if (!any) {
            md.muted("Account-conduct: borrower master carries no banking detail yet. Attach the banking-conduct "
                    + "summary manually — no figure is asserted here.");
        } else {
            md.muted("Banking & conduct facts above are descriptive borrower-master data, quoted as declared; they are "
                    + "not authoritative figures and the credit grade / capital / pricing are unchanged by them.");
        }
    }

    /**
     * Render the DETERMINISTIC stored borrower-profile facts (descriptive master data — NEVER a
     * figure): constitution & registration, registered address, directors & promoters, statutory
     * auditor, and external credit ratings. Fail-soft: renders nothing when the profile is null/empty
     * or carries no populated fields, so the proposal is byte-identical to before in that case.
     */
    private void renderBorrowerProfileFacts(Md md, Map<String, Object> profile) {
        if (profile == null || profile.isEmpty()) return;

        // Constitution & registration
        Map<String, String> constitution = new LinkedHashMap<>();
        putIf(constitution, "Date of incorporation", ps(profile, "incorporationDate"));
        putIf(constitution, "Commenced business", ps(profile, "commencementDate"));
        putIf(constitution, "Registration authority", ps(profile, "registrationAuthority"));
        putIf(constitution, "Place of incorporation", ps(profile, "placeOfIncorporation"));
        putIf(constitution, "Ownership type", ps(profile, "ownershipType"));
        String listing = ps(profile, "listingStatus");
        if (listing != null) {
            String exch = ps(profile, "stockExchange");
            String ticker = ps(profile, "stockTicker");
            constitution.put("Listing status", listing
                    + (exch == null ? "" : " · " + exch)
                    + (ticker == null ? "" : " (" + ticker + ")"));
        }
        putIf(constitution, "Employees", pnum(profile, "employeeCount"));
        putIf(constitution, "Years in business", pnum(profile, "yearsInBusiness"));
        if (!constitution.isEmpty()) {
            md.line("**Constitution & registration** (borrower master — descriptive, not a credit figure):");
            md.kvBlock(constitution);
        }

        // Registered / primary address
        String addr = primaryAddress(profile);
        if (addr != null) md.line("**Registered address:** " + addr);

        // Directors & promoters
        List<Map<String, Object>> persons = asList(profile.get("keyPersons"));
        if (!persons.isEmpty()) {
            md.line("**Directors & promoters:**");
            md.table(new String[]{"Name", "Designation / role", "DIN", "Experience"});
            for (Map<String, Object> p : persons) {
                String exp = pnum(p, "experienceYears");
                md.row(nv(ps(p, "name")),
                        nv(coalesce(ps(p, "designation"), ps(p, "personType"))),
                        nv(ps(p, "din")),
                        exp == null ? "—" : exp + " yrs");
            }
        }

        // Statutory auditor
        String auditorName = coalesce(ps(profile, "statutoryAuditorName"), ps(profile, "auditorFirm"));
        if (auditorName != null) {
            String since = ps(profile, "auditorSince");
            boolean qualified = pb(profile, "lastAuditQualified");
            String note = ps(profile, "auditQualificationNote");
            md.line("**Statutory auditor:** " + auditorName
                    + (since == null ? "" : " · since " + since)
                    + " · " + (qualified ? "last audit QUALIFIED" : "last audit unqualified")
                    + (qualified && note != null ? " (" + note + ")" : ""));
        }

        // External credit ratings (external agencies — descriptive, NOT the internal grade)
        List<Map<String, Object>> ratings = asList(profile.get("externalRatings"));
        if (!ratings.isEmpty()) {
            md.line("**External credit ratings** (as reported — descriptive, not the internal grade):");
            md.table(new String[]{"Agency", "Rating", "Outlook", "Instrument", "As of"});
            for (Map<String, Object> r : ratings) {
                md.row(nv(ps(r, "agency")), nv(ps(r, "rating")), nv(ps(r, "outlook")),
                        nv(ps(r, "ratedInstrument")), nv(ps(r, "ratingDate")));
            }
        }
    }

    // ---- U1 lane b: RENEWAL_CAM sections — every value quoted from its owner's read, never recomputed ----

    /** The facility assessment of record (risk-service), quoted; "Not stated" with the reason when none is confirmed. */
    private void secAssessment(Md md, Ctx ctx) {
        md.h2("Facility assessment of record");
        RenewalPackReads.Quoted q = ctx.pack() != null ? ctx.pack().assessment()
                : renewalReads.assessment(ctx.env().applicationReference());
        if (!q.stated()) {
            md.muted("Not stated — " + q.reason() + ".");
            return;
        }
        com.fasterxml.jackson.databind.JsonNode a = q.body();
        String ccy = jt(a, "currency");
        Map<String, String> kv = new LinkedHashMap<>();
        for (String k : CaseViewService.ASSESSMENT_FACTS) {
            String v = "totalAssessed".equals(k) || "totalRequested".equals(k)
                    ? (a.hasNonNull(k) ? FiguresPackageService.display(a.get(k), "AMOUNT", ccy) : "")
                    : jt(a, k);
            kv.put(k, v.isBlank() ? "Not stated" : v);
        }
        md.kvBlock(kv);
        com.fasterxml.jackson.databind.JsonNode lines = a.path("result").path("facilities");
        if (lines.size() > 0) {
            md.table(new String[]{"Facility", "Type", "Method", "Status", "Requested", "Assessed limit", "Variance"});
            for (com.fasterxml.jackson.databind.JsonNode l : lines) {
                String lc = jt(l, "currency");
                md.row(nv(jt(l, "facilityRef")), nv(jt(l, "facilityType")), nv(jt(l, "method")), nv(jt(l, "status")),
                        money(l, "requestedAmount", lc), money(l, "assessedLimit", lc), money(l, "variance", lc));
            }
        }
        md.muted("Source: risk-service GET " + q.endpoint() + ". The assessment is advisory to the credit decision; "
                + "a facility with no method or a missing input carries no assessed limit (never 0).");
    }

    private static String money(com.fasterxml.jackson.databind.JsonNode n, String k, String ccy) {
        return n.hasNonNull(k) ? FiguresPackageService.display(n.get(k), "AMOUNT", ccy) : "Not stated";
    }

    /** The prior deal's conditions, covenants and CAD deviations with their register status; "Not stated" otherwise. */
    @SuppressWarnings("unchecked")
    private void secPriorConditionCompliance(Md md, Ctx ctx) {
        md.h2("Prior deal — condition and covenant compliance");
        RenewalPackReads.Prior p = ctx.pack() != null ? ctx.pack().prior()
                : renewalReads.priorConditions(ctx.env().applicationReference());
        if (!p.stated()) {
            md.muted("Not stated — " + p.reason() + ".");
            return;
        }
        md.line("**Prior deal:** " + p.priorReference());
        if (p.rows().isEmpty()) {
            md.muted("The prior deal holds no conditions precedent, covenants or CAD deviations in decision-service's "
                    + "registers.");
            return;
        }
        md.table(new String[]{"Kind", "Reference", "Facility", "Text", "Status", "Register status", "Source"});
        for (Map<String, Object> r : p.rows()) {
            Map<String, Object> c = (Map<String, Object>) r.get("cells");
            md.row(nv(cell(c, "kind")), nv(cell(c, "reference")), nv(cell(c, "facilityRef")), nv(cell(c, "text")),
                    nv(cell(c, "status")), cell(c, "registerStatus").isBlank() ? "Not stated" : cell(c, "registerStatus"),
                    r.get("endpoint") + "" + r.get("pointer"));
        }
        md.muted("Status reads each register's own state: MET, BREACHED, WAIVED or OPEN; any other state is NOT_STATED.");
    }

    private static String cell(Map<String, Object> c, String k) {
        Object v = c.get(k);
        if (v instanceof com.fasterxml.jackson.databind.JsonNode n) {
            return n.isNull() || n.isMissingNode() ? "" : n.isTextual() ? n.asText() : n.toString();
        }
        return v == null ? "" : String.valueOf(v);
    }

    /** risk-service's projection validation, quoted; "Not stated" with the reason when it does not answer. */
    private void secProjectionValidation(Md md, Ctx ctx) {
        md.h2("Projection validation");
        RenewalPackReads.Quoted q = ctx.pack() != null ? ctx.pack().projectionValidation()
                : renewalReads.projectionValidation(ctx.env().applicationReference());
        if (!q.stated()) {
            md.muted("Not stated — " + q.reason() + ".");
            return;
        }
        com.fasterxml.jackson.databind.JsonNode v = q.body();
        Map<String, String> kv = new LinkedHashMap<>();
        kv.put("Status", jt(v, "status").isBlank() ? "Not stated" : jt(v, "status"));
        if (!jt(v, "reason").isBlank()) kv.put("Reason", jt(v, "reason"));
        if (!jt(v.path("policy"), "recordKey").isBlank()) {
            kv.put("Policy", jt(v.path("policy"), "recordKey") + " v" + jt(v.path("policy"), "version"));
        }
        if (!jt(v, "currency").isBlank()) kv.put("Currency", jt(v, "currency"));
        md.kvBlock(kv);
        com.fasterxml.jackson.databind.JsonNode lines = v.path("lines");
        if (lines.size() > 0) {
            md.table(new String[]{"Line", "Period", "Projected", "Actual", "Variance", "Variance %", "Tolerance %",
                    "Within tolerance", "Status"});
            for (com.fasterxml.jackson.databind.JsonNode l : lines) {
                md.row(nv(jt(l, "line")), nv(jt(l, "period")), ns(jt(l, "projected")), ns(jt(l, "actual")),
                        ns(jt(l, "variance")), percentOfFraction(l, "variancePct"), percentOfFraction(l, "tolerancePct"),
                        ns(jt(l, "withinTolerance")), ns(jt(l, "status")));
            }
        }
        md.muted("Source: risk-service GET " + q.endpoint() + ". Quoted verbatim"
                + (lines.size() > 0 ? ", except that Variance % and Tolerance % show risk-service's fractions "
                + "(variancePct of the projected figure, tolerancePct the policy's tolerance) multiplied by 100 and rounded HALF_UP to two places "
                + "(0.10 = 10.00%); Within tolerance is risk-service's own verdict on the EXACT fraction (variancePct before it is rounded to the policy's scale)" : "")
                + "; nothing here moves a rating, price or assessment.");
    }

    private static String ns(String s) {
        return s == null || s.isBlank() ? "Not stated" : s;
    }

    /**
     * A value risk-service states as a FRACTION ({@code 0.10} = ten per cent; ProjectionValidationDtos.LineView) shown
     * as a percentage: multiplied by 100, rounded HALF_UP to two places, with "%". A missing value is "Not stated",
     * never 0; a value that is not a number is quoted as it is.
     */
    static String percentOfFraction(com.fasterxml.jackson.databind.JsonNode n, String k) {
        com.fasterxml.jackson.databind.JsonNode v = n == null ? null : n.get(k);
        if (v == null || v.isNull() || v.isMissingNode()) return "Not stated";
        if (!v.isNumber()) return ns(jt(n, k));
        return new java.math.BigDecimal(v.asText()).movePointRight(2)
                .setScale(2, java.math.RoundingMode.HALF_UP).toPlainString() + "%";
    }

    /** Deviations & justifications — CAD waivers/deviations + any routing deviations. */
    private void secDeviations(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        CreditDecision dec = ctx.dec();
        md.h2("Deviations & justifications");
        boolean any = false;
        Optional<CadCase> cad = cadCases.findFirstByApplicationRefOrderByIdDesc(env.applicationReference());
        if (cad.isPresent()) {
            List<Deviation> devs = deviations.findByCadCaseIdOrderByCreatedAtDesc(cad.get().getId());
            if (!devs.isEmpty()) {
                any = true;
                md.table(new String[]{"Type", "Checklist item", "Justification", "Status", "L1", "L2"});
                for (Deviation d : devs) {
                    String item = checklistItems.findById(d.getChecklistItemId())
                            .map(ChecklistItem::getDescription).orElse("#" + d.getChecklistItemId());
                    md.row(nv(d.getType()), item, nv(d.getReason()), nv(d.getStatus()),
                            nv(d.getApproverL1()), nv(d.getApproverL2()));
                }
            }
        }
        if (dec != null && dec.getDeviations() != null && !dec.getDeviations().isEmpty()) {
            any = true;
            md.line("Routing deviations recorded at decision:");
            for (String s : dec.getDeviations()) md.line("- " + s);
        }
        if (!any) md.line("_No deviations or waivers recorded._");
    }

    /** RAROC + profitability posture, quoted verbatim from the pricing engine. */
    private void secRarocProfitability(Md md, Ctx ctx) {
        RiskSummaryDto rs = ctx.rs();
        md.h2("RAROC & profitability (advisory)");
        if (rs.pricing() == null) { md.line("_Pricing not yet run — RAROC unavailable._"); return; }
        Map<String, String> kv = new LinkedHashMap<>();
        kv.put("Recommended rate", pct(rs.pricing().recommendedRate()));
        kv.put("RAROC", pct(rs.pricing().raroc()));
        kv.put("Hurdle RAROC", pct(rs.pricing().hurdleRaroc()));
        kv.put("Status", rs.pricing().belowHurdle() ? "Below hurdle — escalate" : "Clears hurdle");
        md.kvBlock(kv);
        md.muted("Ancillary / fee income is not separately captured in the pricing-engine feed; the RAROC above is the "
                + "risk-adjusted return on the funded exposure, quoted verbatim from risk-service.");
    }

    /** ESG assessment — reuses an attached ESG annexure if present, else advisory prose. */
    private void secEsg(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        md.h2("ESG assessment (advisory)");
        Annexure esg = null;
        for (Annexure a : annexures.findBySubjectRefOrderByIdDesc(env.applicationReference())) {
            if ("ESG_ASSESSMENT".equalsIgnoreCase(a.getAnnexureType())) { esg = a; break; }
        }
        if (esg != null) {
            md.muted("Sourced from ESG annexure " + esg.getAnnexureRef() + " · status " + esg.getStatus()
                    + (esg.isAdvisory() ? " · advisory" : "") + ".");
            Map<String, Object> sections = esg.getSections();
            if (sections != null && !sections.isEmpty()) {
                Map<String, String> kv = new LinkedHashMap<>();
                sections.forEach((k, v) -> {
                    if (v != null && !String.valueOf(v).isBlank()) kv.put(cap(k), String.valueOf(v));
                });
                if (!kv.isEmpty()) { md.kvBlock(kv); return; }
            }
            md.line("_ESG annexure attached but not yet authored._");
            return;
        }
        LlmResult n = advisoryNarrative("proposal-esg",
                "Give a brief environmental / social / governance risk view for the borrower's segment.",
                "Borrower: " + nv(env.counterpartyName()) + "; segment: " + nv(env.segment())
                        + "; jurisdiction: " + nv(env.jurisdiction()) + ".",
                env.applicationReference());
        if (n.usable()) { ctx.modelUse().mark(n.model()); md.line(n.text().strip()); }
        else md.muted("ESG assessment not available — no ESG annexure attached and no AI narrative provider configured.");
    }

    /** Conditions precedent / subsequent — the CP register + any conditions attached at decision. */
    private void secConditions(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        CreditDecision dec = ctx.dec();
        md.h2("Conditions precedent & subsequent");
        boolean any = false;
        List<ConditionPrecedent> cps = conditionPrecedents.findByApplicationReferenceOrderByIdAsc(env.applicationReference());
        if (!cps.isEmpty()) {
            any = true;
            md.table(new String[]{"Code", "Condition", "Facility", "Mandatory", "Status"});
            for (ConditionPrecedent cp : cps) {
                md.row(nv(cp.getCode()), nv(cp.getTitle()), nv(cp.getFacilityRef()),
                        cp.isMandatory() ? "Yes" : "No", nv(cp.getStatus()));
            }
        }
        if (dec != null && dec.getConditions() != null && !dec.getConditions().isEmpty()) {
            any = true;
            md.line("Conditions attached at decision:");
            for (String s : dec.getConditions()) md.line("- " + s);
        }
        if (!any) md.line("_No conditions precedent or subsequent registered._");
    }

    /** RM recommendation — reports the named-human decision (never substitutes an AI decision). */
    private void secRecommendation(Md md, Ctx ctx) {
        CreditDecision dec = ctx.dec();
        md.h2("Recommendation");
        if (dec == null) { md.line("_Pending routing and the named-human recommendation._"); return; }
        if (dec.getOutcome() != null) {
            md.line("Decision: **" + dec.getOutcome() + "** by " + nv(dec.getDecidedBy())
                    + (dec.getDeciderRole() == null ? "" : " (" + dec.getDeciderRole() + ")") + ".");
            if (dec.getRationale() != null && !dec.getRationale().isBlank()) md.line("Rationale: " + dec.getRationale());
        } else {
            md.line("Routed to **" + nv(dec.getRequiredAuthority()) + "** — awaiting the named-human decision.");
        }
        md.muted("The recommendation and sign-off are a named-human action; this section reports it and never substitutes for it.");
    }

    /** Exposure-norm / limit compliance posture (deterministically enforced in limit-service). */
    private void secRegulatoryCompliance(Md md, Ctx ctx) {
        DealEnvelopeDto env = ctx.env();
        RiskSummaryDto rs = ctx.rs();
        md.h2("Regulatory & exposure-norm compliance");
        Map<String, String> kv = new LinkedHashMap<>();
        kv.put("Jurisdiction", nv(env.jurisdiction()));
        kv.put("Proposed exposure", money(env.totalProposedAmount(), env.currency()));
        kv.put("Tenor", env.tenorMonths() + " months");
        if (rs.rating() != null) kv.put("Rating escalation", rs.rating().escalated() ? "Escalated" : "None");
        if (rs.pricing() != null) kv.put("Below-hurdle escalation", rs.pricing().belowHurdle() ? "Required" : "Not triggered");
        md.kvBlock(kv);
        md.muted("Single / group-borrower exposure norms and country / department limits are enforced deterministically in "
                + "limit-service at booking. This section summarises the governance posture; it does not recompute any limit.");
    }

    // ---- helpers for the richer sections --------------------------------------------------------

    /** Canonical trend lines rendered in the multi-year table, in display order. */
    private static final Map<String, String> TREND_LINES = trendLines();

    private static Map<String, String> trendLines() {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("REVENUE", "Revenue");
        m.put("EBITDA", "EBITDA");
        m.put("PAT", "PAT");
        m.put("TOTAL_DEBT", "Total debt");
        m.put("NET_WORTH", "Net worth");
        m.put("CASH", "Cash");
        m.put("CFO", "Cash flow from ops");
        return m;
    }

    /**
     * Advisory, prose-only narrative helper for the qualitative sections. Never produces or mutates a
     * figure and never recommends a credit decision. Fail-soft: {@code none}/error/empty returns an
     * unusable {@link LlmResult}, so the caller falls back to grounded facts or a graceful note.
     */
    private LlmResult advisoryNarrative(String capability, String guidance, String facts, String subjectRef) {
        // Review item 5.8-c (module step 4): NO inline model call on the proposal path. Model prose used to
        // reach a persisted proposal version here with no confirm step; narrative now reaches a proposal
        // only as human-confirmed commentary or human-approved AI CAM narrative. Always unusable, so every
        // caller keeps the deterministic render it already produced on provider 'none' (byte-identical).
        return LlmResult.notConfigured();
    }

    /** The SECTOR_OUTLOOK master matching the deal segment (by record key or payload segment), or null. */
    private Map<String, Object> sectorOutlook(String segment) {
        if (segment == null || segment.isBlank()) return null;
        for (MasterRecordDto r : upstream.masters("SECTOR_OUTLOOK")) {
            Map<String, Object> p = payload(r);
            Object seg = p.get("segment");
            if (segment.equalsIgnoreCase(r.recordKey())
                    || (seg != null && segment.equalsIgnoreCase(String.valueOf(seg)))) {
                return p;
            }
        }
        return null;
    }

    private static String cap(String key) {
        if (key == null || key.isBlank()) return key;
        String s = key.replace('_', ' ').trim().toLowerCase(Locale.UK);
        return Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    // ---- U2 lane e: the charges schedule section (fail-soft: an outage reads NOT_STATED, the proposal is never refused) ----

    private com.helix.decision.charges.ChargesProposalSection chargesSection;

    @org.springframework.beans.factory.annotation.Autowired
    void setChargesSection(com.helix.decision.charges.ChargesProposalSection chargesSection) {
        this.chargesSection = chargesSection;
    }

    private void secCharges(Md md, Ctx ctx) {
        md.h2("Charges schedule");
        com.helix.decision.charges.ChargesProposalSection.View v =
                chargesSection.view(ctx.env().applicationReference());
        if (!v.stated()) {
            md.muted("Charges: " + v.reason());
        } else if (v.rows().isEmpty()) {
            md.muted("No charge schedule in force applies to this deal's facilities.");
        } else {
            md.table(com.helix.decision.charges.ChargesProposalSection.COLUMNS);
            for (String[] r : v.rows()) md.row(r);
            Map<String, String> kv = new LinkedHashMap<>();
            for (String t : v.totals()) {
                int i = t.indexOf(": ");
                kv.put("Total in " + t.substring(0, i), t.substring(i + 2));
            }
            if (v.dealTotal() != null) kv.put("Deal total", v.dealTotal());
            md.kvBlock(kv);
        }
        md.muted("Read from " + v.source() + " (deterministic; charges are not part of the price of record).");
    }

    // ----------------------------------------------------------- format resolution

    /** A section in a resolved CAM format: a stable builder {@code key} + its human {@code title}. */
    public record Section(String key, String title) {
    }

    /** A resolved CAM proposal format: code, label, defaulting segment, and its ordered sections. */
    public record ResolvedFormat(String code, String label, String segment, List<Section> sections) {
    }

    /** A listing row for the format picker (adds {@code recommended} for a given segment). */
    public record ProposalFormatView(String code, String label, String segment,
                                     List<Section> sections, boolean recommended) {
    }

    /**
     * Resolve the format to assemble under. Precedence: explicit {@code code} (matched against a
     * PROPOSAL_FORMAT master, else STANDARD) → the deal {@code segment}'s default (most-specific
     * PROPOSAL_FORMAT whose {@code segment} matches) → STANDARD. Never throws — a config-service
     * outage falls back to the built-in STANDARD layout (byte-identical to the universal proposal).
     */
    private ResolvedFormat resolveFormat(String code, String segment) {
        List<MasterRecordDto> recs = upstream.masters("PROPOSAL_FORMAT");
        if (code != null && !code.isBlank()) {
            for (MasterRecordDto r : recs) {
                if (code.equalsIgnoreCase(r.recordKey())) return toResolved(r);
            }
            // Explicit-but-unknown code (or explicit STANDARD without a seed): fall back to STANDARD.
            return standardOrBuiltin(recs);
        }
        if (segment != null && !segment.isBlank()) {
            MasterRecordDto best = null;
            for (MasterRecordDto r : recs) {
                Object seg = payload(r).get("segment");
                if (seg != null && segment.equalsIgnoreCase(String.valueOf(seg))) {
                    best = r;   // unique per segment in the seed; last-wins is deterministic on a stable list
                }
            }
            if (best != null) return toResolved(best);
        }
        return standardOrBuiltin(recs);
    }

    private ResolvedFormat standardOrBuiltin(List<MasterRecordDto> recs) {
        for (MasterRecordDto r : recs) {
            if ("STANDARD".equalsIgnoreCase(r.recordKey())) {
                ResolvedFormat f = toResolved(r);
                if (!f.sections().isEmpty()) return f;
            }
        }
        return builtinStandard();
    }

    /**
     * The built-in STANDARD layout — the universal proposal's sections, in the universal order,
     * with the exact human titles previously persisted. Used only when config-service is unreachable
     * or has no STANDARD record; the seeded STANDARD master mirrors it, so the output is identical
     * either way.
     */
    private static ResolvedFormat builtinStandard() {
        return new ResolvedFormat("STANDARD", "Standard universal CAM", null, List.of(
                new Section("executive_summary", "Executive summary"),
                new Section("facilities", "Facilities proposed"),
                new Section("collateral", "Collateral and security"),
                new Section("financials", "Financials"),
                new Section("ratios", "Ratios"),
                new Section("rating", "Rating"),
                new Section("capital", "Capital projection"),
                new Section("pricing", "Pricing"),
                new Section("covenants", "Covenants"),
                new Section("routing", "Routing & decision"),
                new Section("provenance", "Provenance")));
    }

    @SuppressWarnings("unchecked")
    private ResolvedFormat toResolved(MasterRecordDto r) {
        Map<String, Object> p = payload(r);
        String label = str(p.get("label"), r.recordKey());
        String segment = str(p.get("segment"), null);
        List<Section> secs = new ArrayList<>();
        Object raw = p.get("sections");
        if (raw instanceof List<?> list) {
            for (Object o : list) {
                if (o instanceof Map<?, ?> m) {
                    Object k = m.get("key");
                    if (k == null || String.valueOf(k).isBlank()) continue;
                    String key = String.valueOf(k);
                    String title = m.get("title") == null ? key : String.valueOf(m.get("title"));
                    secs.add(new Section(key, title));
                }
            }
        }
        if (secs.isEmpty()) secs = builtinStandard().sections();
        return new ResolvedFormat(r.recordKey(), label, segment, secs);
    }

    /**
     * The available proposal formats for the picker (read-only). Always includes STANDARD; when a
     * {@code segment} is supplied the segment default is flagged {@code recommended} and sorted first.
     */
    @Transactional(readOnly = true)
    public List<ProposalFormatView> proposalFormats(String segment) {
        List<MasterRecordDto> recs = upstream.masters("PROPOSAL_FORMAT");
        List<ResolvedFormat> formats = new ArrayList<>();
        boolean hasStandard = false;
        for (MasterRecordDto r : recs) {
            formats.add(toResolved(r));
            if ("STANDARD".equalsIgnoreCase(r.recordKey())) hasStandard = true;
        }
        if (!hasStandard) formats.add(0, builtinStandard());
        String recommended = resolveFormat(null, segment).code();
        List<ProposalFormatView> views = new ArrayList<>();
        for (ResolvedFormat f : formats) {
            views.add(new ProposalFormatView(f.code(), f.label(), f.segment(), f.sections(),
                    f.code().equalsIgnoreCase(recommended)));
        }
        // Recommended first (when a segment was given), then STANDARD, then alphabetical by code.
        views.sort((a, b) -> {
            if (a.recommended() != b.recommended()) return a.recommended() ? -1 : 1;
            boolean as = "STANDARD".equalsIgnoreCase(a.code());
            boolean bs = "STANDARD".equalsIgnoreCase(b.code());
            if (as != bs) return as ? -1 : 1;
            return a.code().compareToIgnoreCase(b.code());
        });
        return views;
    }

    private static Map<String, Object> payload(MasterRecordDto r) {
        return r.payload() == null ? Map.of() : r.payload();
    }

    private static String str(Object o, String dflt) {
        if (o == null) return dflt;
        String s = String.valueOf(o);
        return s.isBlank() ? dflt : s;
    }

    // ----------------------------------------------------------- advisory LLM narrative

    /**
     * Advisory LLM narrative for the per-deal proposal, grounded strictly in the deterministic
     * figures the report renders (amount, grade, PD, pricing, ratios, routing). The model is told
     * to quote every figure verbatim and invent nothing, and never to recommend a decision. Returns
     * the {@link LlmResult} so the caller keeps the deterministic render on {@code none}/failure/empty.
     */
    private LlmResult llmNarrative(DealEnvelopeDto env, RiskSummaryDto rs, List<Covenant> covs, CreditDecision dec) {
        // Review item 5.8-c (module step 4): the executive narrative is no longer model-drafted inline into
        // a persisted proposal (no confirm step existed). Narrative reaches a proposal only as human-
        // confirmed commentary or human-approved AI CAM narrative. The prompt below is kept only until the
        // dead path is deleted; on provider 'none' this was already unusable, so output is byte-identical.
        if (!INLINE_MODEL_PROSE) return LlmResult.notConfigured();
        String system = "You are drafting an ADVISORY executive narrative for a wholesale-credit proposal "
                + "(capability=proposal-draft). Write grounded, professional prose using ONLY the facts supplied. "
                + "Quote every figure (amount, grade, PD, rate, RAROC, hurdle, ratios) exactly as given and never "
                + "invent, estimate or change a value. Do not approve, reject or recommend a decision; a named human "
                + "at the required authority signs. Reply with 3-5 sentences of plain prose.";
        StringBuilder user = new StringBuilder();
        user.append("Borrower: ").append(nv(env.counterpartyName())).append("; jurisdiction/segment: ")
                .append(nv(env.jurisdiction())).append(" / ").append(nv(env.segment())).append(".\n");
        user.append("Proposed total exposure: ").append(money(env.totalProposedAmount(), env.currency()))
                .append(" over ").append(env.tenorMonths()).append(" months across ")
                .append(env.facilities() == null ? 0 : env.facilities().size()).append(" facility line(s).\n");
        if (rs.rating() != null) {
            user.append("Rating: model ").append(nv(rs.rating().modelGrade())).append(", final ")
                    .append(nv(rs.rating().finalGrade())).append(", PD ").append(pct(rs.rating().pd()))
                    .append(rs.rating().overridden() ? " (override applied)" : "").append(".\n");
        }
        if (rs.capital() != null) {
            user.append("Capital projection: exposure class ").append(nv(rs.capital().exposureClass()))
                    .append(", RWA ").append(money(rs.capital().rwa(), env.currency())).append(".\n");
        }
        if (rs.pricing() != null) {
            user.append("Pricing (advisory): rate ").append(pct(rs.pricing().recommendedRate()))
                    .append(", RAROC ").append(pct(rs.pricing().raroc())).append(" vs hurdle ")
                    .append(pct(rs.pricing().hurdleRaroc()))
                    .append(rs.pricing().belowHurdle() ? " (below hurdle)" : "").append(".\n");
        }
        if (env.ratios() != null && !env.ratios().isEmpty()) {
            user.append("Key ratios: ").append(env.ratios()).append(".\n");
        }
        user.append("Covenants set: ").append(covs.size()).append(".\n");
        if (dec != null) {
            user.append("Routing: required authority ").append(nv(dec.getRequiredAuthority()))
                    .append(", status ").append(nv(dec.getStatus()))
                    .append(dec.getOutcome() == null ? "" : (", outcome " + dec.getOutcome())).append(".\n");
        }
        return safeComplete(LlmRequest.of("proposal-draft", system, user.toString(), env.applicationReference()));
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    // ----------------------------------------------------------- helpers

    private static String[] bullet(String k, String v) {
        return new String[]{k, v};
    }

    /** A total the envelope could not state (FX_UNAVAILABLE) renders as not stated — never as 0. */
    private static String money(Double v, String ccy) {
        return v == null ? "not stated (FX rate unavailable)" : money(v.doubleValue(), ccy);
    }

    private static String money(double v, String ccy) {
        return String.format(Locale.UK, "%,.0f", v) + (ccy == null ? "" : " " + ccy);
    }

    private static String pct(double v) {
        return String.format(Locale.UK, "%.2f%%", v * 100);
    }

    private static String nv(String s) {
        return s == null || s.isBlank() ? "—" : s;
    }

    // ---- borrower-profile (extended master) accessors — descriptive data only, never a figure ----

    /** A profile field as a trimmed string, or null when absent / blank. */
    private static String ps(Map<String, Object> m, String key) {
        if (m == null) return null;
        Object v = m.get(key);
        if (v == null) return null;
        String s = String.valueOf(v).trim();
        return s.isEmpty() ? null : s;
    }

    /** A boolean-ish profile flag (true / "true"), false otherwise. */
    private static boolean pb(Map<String, Object> m, String key) {
        if (m == null) return false;
        Object v = m.get(key);
        return Boolean.TRUE.equals(v) || "true".equalsIgnoreCase(String.valueOf(v));
    }

    /** A numeric profile field rendered with thousands separators (whole numbers), or the raw string
     *  when non-numeric, or null when absent / blank. Quotes the value as declared — no computation. */
    private static String pnum(Map<String, Object> m, String key) {
        if (m == null) return null;
        Object v = m.get(key);
        if (v == null) return null;
        if (v instanceof Number n) return String.format(Locale.UK, "%,.0f", n.doubleValue());
        String s = String.valueOf(v).trim();
        if (s.isEmpty()) return null;
        try {
            return String.format(Locale.UK, "%,.0f", Double.parseDouble(s));
        } catch (NumberFormatException e) {
            return s;
        }
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> asList(Object o) {
        if (!(o instanceof List<?> l)) return List.of();
        List<Map<String, Object>> out = new ArrayList<>();
        for (Object e : l) {
            if (e instanceof Map<?, ?> m) out.add((Map<String, Object>) m);
        }
        return out;
    }

    /** The primary / REGISTERED address (else the first), assembled into one line, or null. */
    private static String primaryAddress(Map<String, Object> profile) {
        List<Map<String, Object>> addresses = asList(profile.get("addresses"));
        if (addresses.isEmpty()) return null;
        Map<String, Object> chosen = null;
        for (Map<String, Object> a : addresses) {
            if (pb(a, "primary") || "REGISTERED".equalsIgnoreCase(ps(a, "addressType"))) {
                chosen = a;
                break;
            }
        }
        if (chosen == null) chosen = addresses.get(0);
        List<String> parts = new ArrayList<>();
        for (String k : List.of("line1", "line2", "city", "state", "country", "postalCode")) {
            String v = ps(chosen, k);
            if (v != null) parts.add(v);
        }
        return parts.isEmpty() ? null : String.join(", ", parts);
    }

    private static void putIf(Map<String, String> kv, String label, String value) {
        if (value != null && !value.isBlank()) kv.put(label, value);
    }

    private static String coalesce(String a, String b) {
        return a != null ? a : b;
    }

    private static Map<String, String> format(Map<String, Double> values, Map<String, String> labels) {
        if (values == null) return Map.of();
        Map<String, String> out = new LinkedHashMap<>();
        labels.forEach((k, label) -> {
            Double v = values.get(k);
            if (v != null) out.put(label, String.format(Locale.UK, "%,.0f", v));
        });
        return out;
    }

    private static Map<String, String> formatRatios(Map<String, Double> ratios, Map<String, String> labels) {
        if (ratios == null) return Map.of();
        Map<String, String> out = new LinkedHashMap<>();
        labels.forEach((k, label) -> {
            Double v = ratios.get(k);
            if (v == null) return;
            out.put(label, k.endsWith("MARGIN") || k.endsWith("EQUITY") || k.endsWith("ROE")
                    ? pct(v) : String.format(Locale.UK, "%.2f", v));
        });
        return out;
    }

    /**
     * Minimal Markdown + HTML accumulator (no external templating engine). Tracks an
     * {@code inTable} flag so non-table blocks emitted between tables close the previous
     * tbody/table cleanly, and {@code html()} doesn't emit a dangling
     * {@code </tbody></table>} when no table was ever opened.
     */
    private static class Md {
        private final StringBuilder mdBuf = new StringBuilder();
        private final StringBuilder htmlBuf = new StringBuilder("<article class='credit-proposal'>");
        private boolean inTable = false;

        private void closeTableIfOpen() {
            if (inTable) {
                htmlBuf.append("</tbody></table>");
                inTable = false;
            }
        }

        void h1(String t) { closeTableIfOpen(); mdBuf.append("# ").append(t).append("\n\n"); htmlBuf.append("<h1>").append(esc(t)).append("</h1>"); }
        void h2(String t) { closeTableIfOpen(); mdBuf.append("## ").append(t).append("\n\n"); htmlBuf.append("<h2>").append(esc(t)).append("</h2>"); }
        void line(String s) { closeTableIfOpen(); mdBuf.append(s).append("\n\n"); htmlBuf.append("<p>").append(mdToHtml(s)).append("</p>"); }
        void spacer() { closeTableIfOpen(); mdBuf.append("\n"); htmlBuf.append("<div class='spacer'></div>"); }
        void muted(String s) { closeTableIfOpen(); mdBuf.append("_").append(s).append("_\n\n"); htmlBuf.append("<p class='muted'>").append(esc(s)).append("</p>"); }
        void bullets(String[]... pairs) {
            closeTableIfOpen();
            htmlBuf.append("<ul>");
            for (String[] p : pairs) {
                mdBuf.append("- **").append(p[0]).append(":** ").append(p[1]).append("\n");
                htmlBuf.append("<li><b>").append(esc(p[0])).append(":</b> ").append(esc(p[1])).append("</li>");
            }
            mdBuf.append("\n");
            htmlBuf.append("</ul>");
        }
        void kvBlock(Map<String, String> kv) {
            closeTableIfOpen();
            htmlBuf.append("<table class='kv'>");
            kv.forEach((k, v) -> {
                mdBuf.append("- **").append(k).append(":** ").append(v).append("\n");
                htmlBuf.append("<tr><td>").append(esc(k)).append("</td><td>").append(esc(v)).append("</td></tr>");
            });
            mdBuf.append("\n");
            htmlBuf.append("</table>");
        }
        void table(String[] cols) {
            closeTableIfOpen();
            mdBuf.append("| ").append(String.join(" | ", cols)).append(" |\n");
            mdBuf.append("|").append("---|".repeat(cols.length)).append("\n");
            htmlBuf.append("<table><thead><tr>");
            for (String c : cols) htmlBuf.append("<th>").append(esc(c)).append("</th>");
            htmlBuf.append("</tr></thead><tbody>");
            inTable = true;
        }
        void row(String... cells) {
            mdBuf.append("| ").append(String.join(" | ", cells)).append(" |\n");
            htmlBuf.append("<tr>");
            for (String c : cells) htmlBuf.append("<td>").append(esc(c)).append("</td>");
            htmlBuf.append("</tr>");
        }
        String markdown() { return mdBuf.toString(); }
        String html() { closeTableIfOpen(); return htmlBuf.append("</article>").toString(); }

        private String esc(String s) {
            return s == null ? "" : s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
        }
        private String mdToHtml(String s) {
            return esc(s).replaceAll("\\*\\*(.+?)\\*\\*", "<b>$1</b>").replaceAll("_(.+?)_", "<i>$1</i>");
        }
    }
}
