package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.AuditEventDto;
import com.helix.decision.client.UpstreamClient.CounterpartyDto;
import com.helix.decision.client.UpstreamClient.CounterpartyGroupDto;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.LoanApplicationRefDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.entity.ClientPlanningTemplate;
import com.helix.decision.repo.ClientPlanningTemplateRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Client Planning Template (CPT) generator — PRD §1 / §2:
 * "automated CPT generation", "relationship summary generation", "peer analysis
 * generation", "wallet sizing using financial projections", "region-specific
 * industry insights", "automated nudges and triggers for CPT completeness".
 *
 * <p>The CPT is an advisory, grounded summary an RM uses to plan the
 * relationship. Every figure is quoted verbatim from upstream services; the
 * three-scenario wallet sizing is a transparent heuristic projection over the
 * latest spread, not a trained model. AI generates, an RM confirms — and the
 * deterministic figure path (grade / capital / pricing) is never mutated.
 */
@Service
public class ClientPlanningTemplateService {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    /** Helix's product catalogue surface used for cross-sell signal. */
    private static final List<String> PRODUCT_CATALOGUE = List.of(
            "TERM_LOAN", "REVOLVING_CREDIT", "WORKING_CAPITAL", "TRADE_FINANCE",
            "LETTER_OF_CREDIT", "BANK_GUARANTEE", "CASH_MANAGEMENT", "FX_HEDGE",
            "SUPPLY_CHAIN_FINANCE", "SYNDICATED_LOAN", "PROJECT_FINANCE");

    private static final int CALL_REPORT_FRESH_DAYS = 90;
    private static final int EXTERNAL_RATING_FRESH_DAYS = 180;

    private final ClientPlanningTemplateRepository templates;
    private final UpstreamClient upstream;
    private final AuditService audit;
    private final com.helix.common.governance.AiGovernanceClient governance;
    private final LlmClient llm;
    private final com.helix.common.rbac.ActorDirectory roles;

    public ClientPlanningTemplateService(ClientPlanningTemplateRepository templates,
                                         UpstreamClient upstream, AuditService audit,
                                         com.helix.common.governance.AiGovernanceClient governance,
                                         LlmClient llm, com.helix.common.rbac.ActorDirectory roles) {
        this.templates = templates;
        this.upstream = upstream;
        this.audit = audit;
        this.governance = governance;
        this.llm = llm;
        this.roles = roles;
    }

    @Transactional
    public ClientPlanningTemplate generate(String counterpartyReference,
                                           Double trendOverride, String actor) {
        keyedLock.lock("client-planning-template", counterpartyReference);   // G1: the CPT version line
        CounterpartyDto cp = upstream.counterpartyByReference(counterpartyReference);
        // CPT works on the counterparty, not a specific deal. The country acts as a
        // reasonable jurisdiction proxy for per-jurisdiction governance overrides;
        // when absent we fall through to the default AI_GOVERNANCE record.
        governance.enforce(com.helix.common.governance.AiCapability.CPT, cp == null ? null : cp.country());
        List<LoanApplicationRefDto> apps = upstream.applicationsForCounterparty(counterpartyReference);

        // ---------- aggregate live applications: exposure / facilities / weighted figures ----------
        Map<String, Double> exposureByCcy = new LinkedHashMap<>();
        Map<String, Double> latestRatios = null;
        Map<String, Double> latestFinancials = null;
        // The currency the wallet-sizing base is denominated in: the latest spread period's own
        // currency, read from the SAME envelope latestFinancials is taken from (origination builds
        // latestFinancials as periodFinancials[0].values, so the two cannot disagree). Null when that
        // envelope states no period — an older upstream, or a spread with no periods. Never the
        // facility or application currency: a deal can be booked in INR against a USD spread.
        String spreadCurrency = null;
        Set<String> facilityTypes = new HashSet<>();
        double wPdNum = 0.0, wRarocNum = 0.0, wDen = 0.0;
        int facCount = 0;
        String latestGrade = null;
        int withApp = 0;

        for (LoanApplicationRefDto a : apps) {
            DealEnvelopeDto env = upstream.envelopeOrNull(a.reference());
            RiskSummaryDto rs = upstream.riskSummaryOrNull(a.reference());
            if (env == null) continue;
            withApp++;
            // An envelope total origination could not state (FX_UNAVAILABLE) is left out of the rollup and
            // the exposure weights rather than counted as 0.
            Double envTotal = env.totalProposedAmount();
            if (envTotal != null) exposureByCcy.merge(env.currency(), envTotal, Double::sum);
            facCount += env.facilities() == null ? 0 : env.facilities().size();
            if (env.facilities() != null) {
                env.facilities().forEach(f -> facilityTypes.add(f.facilityType()));
            }
            if (latestRatios == null && env.ratios() != null && !env.ratios().isEmpty()) {
                latestRatios = env.ratios();
            }
            if (latestFinancials == null && env.latestFinancials() != null
                    && !env.latestFinancials().isEmpty()) {
                latestFinancials = env.latestFinancials();
                spreadCurrency = latestSpreadCurrency(env);
            }
            if (rs != null && rs.rating() != null && envTotal != null) {
                wPdNum += rs.rating().pd() * envTotal;
                if (rs.pricing() != null) wRarocNum += rs.pricing().raroc() * envTotal;
                wDen += envTotal;
                if (latestGrade == null) latestGrade = rs.rating().finalGrade();
            }
        }
        Double weightedPd = wDen == 0 ? null : wPdNum / wDen;
        Double weightedRaroc = wDen == 0 ? null : wRarocNum / wDen;

        // ---------- group context (resolved from counterparty-service when tagged) ----------
        String groupRef = null;
        String groupName = null;
        if (cp.groupId() != null) {
            CounterpartyGroupDto g = upstream.groupByIdOrNull(cp.groupId());
            if (g != null) {
                groupRef = g.reference();
                groupName = g.name();
            }
        }

        // ---------- cross-sell heuristic ----------
        List<String> currentFacilityTypes = new ArrayList<>(facilityTypes);
        List<String> potentialCrossSell = PRODUCT_CATALOGUE.stream()
                .filter(p -> !facilityTypes.contains(p))
                .toList();

        // ---------- wallet sizing: 3 scenarios on latest revenue ----------
        Double baseRevenue = approxRevenue(latestFinancials, latestRatios);
        Map<String, Object> walletSizing = composeWalletSizing(baseRevenue, trendOverride, spreadCurrency);

        // ---------- macro / industry signals (heuristic — sector + region tagging) ----------
        Map<String, Object> industryInsights = composeIndustryInsights(cp);

        // ---------- peer / whitespace ----------
        List<String> peerInsights = composePeerInsights(cp, weightedRaroc, weightedPd, exposureByCcy);

        // ---------- completeness nudges ----------
        List<String> nudges = composeNudges(cp, apps, withApp, exposureByCcy);

        // ---------- optional advisory LLM narrative ----------
        // Grounded in the SAME structured figures assembled above — every figure stays in its own
        // structured field and is quoted verbatim in the prompt. When a provider is configured the
        // model drafts an executive narrative (client overview · cross-sell whitespace · industry
        // headwinds/tailwinds · wallet commentary) that is woven in as ONE extra prose section; the
        // deterministic sections, all structured fields, and the RM-confirm gate are unchanged.
        // Provider 'none' (default) → no section is added and the markdown/html are byte-identical.
        LlmResult cptDraft = llmNarrative(cp, exposureByCcy, weightedPd, weightedRaroc, latestGrade,
                facCount, currentFacilityTypes, potentialCrossSell, walletSizing, industryInsights, peerInsights);
        boolean llmDrafted = cptDraft.usable();
        String llmNarrative = llmDrafted ? cptDraft.text().strip() : null;

        // ---------- render markdown + html ----------
        Md md = new Md();
        renderCpt(md, cp, apps.size(), withApp, exposureByCcy, weightedPd, weightedRaroc,
                latestGrade, facCount, currentFacilityTypes, potentialCrossSell,
                walletSizing, industryInsights, peerInsights, nudges, groupRef, groupName, llmNarrative);

        Map<String, Object> citations = new LinkedHashMap<>();
        citations.put("counterparty",
                "counterparty-service GET /api/counterparties/by-reference/" + counterpartyReference);
        citations.put("applications",
                "origination-service GET /api/applications/by-counterparty/" + counterpartyReference);
        citations.put("riskPerApp",
                "risk-service GET /api/risk/{ref} for each application");
        citations.put("audit",
                "counterparty-service GET /api/audit/subject?type=Counterparty&id=" + counterpartyReference);

        int version = templates.findFirstByCounterpartyReferenceOrderByVersionDesc(counterpartyReference)
                .map(t -> t.getVersion() + 1).orElse(1);

        ClientPlanningTemplate t = new ClientPlanningTemplate();
        t.setCounterpartyReference(counterpartyReference);
        t.setVersion(version);
        t.setCounterpartyName(cp.legalName());
        t.setRmId(cp.rmId());
        t.setGroupReference(groupRef);
        t.setBorrowerType(cp.borrowerType());
        t.setSegment(cp.segment());
        t.setSector(cp.sector());
        t.setCountry(cp.country());
        t.setExposureByCurrency(toObjMap(exposureByCcy));
        t.setWeightedAveragePd(weightedPd);
        t.setWeightedAverageRaroc(weightedRaroc);
        t.setLatestGrade(latestGrade);
        t.setFacilityCount(facCount);
        t.setApplicationCount(apps.size());
        t.setCurrentFacilityTypes(currentFacilityTypes);
        t.setPotentialCrossSell(potentialCrossSell);
        t.setWalletSizing(walletSizing);
        t.setIndustryInsights(industryInsights);
        t.setPeerInsights(peerInsights);
        t.setCompletenessNudges(nudges);
        t.setCitations(citations);
        t.setMarkdown(md.markdown());
        t.setHtml(md.html());
        // PROVENANCE follows the run's own observation, the same `llmDrafted` the audit stamp and
        // the rendered "Generated by" bullet already use. This was the literal "ai:cpt-generator"
        // unconditionally, persisted onto the column and rendered verbatim by Cpt.tsx under the
        // "Full CPT" card — so on the shipped provider=none default the COLUMN told an RM a model
        // generated the plan while the artefact's own provenance section, nine hundred lines below
        // and already corrected, told them no model was called. One act, two contradictory records,
        // and the one on the screen held the false one.
        t.setGeneratedBy(llmDrafted ? "ai:cpt-generator" : "engine:cpt-generator");
        ClientPlanningTemplate saved = templates.save(t);
        Map<String, Object> cptDetail = new LinkedHashMap<>();
        cptDetail.put("version", version);
        cptDetail.put("applicationCount", apps.size());
        cptDetail.put("nudgeCount", nudges.size());
        cptDetail.put("advisory", true);
        if (llmDrafted) {
            cptDetail.put("llmDrafted", true);
            cptDetail.put("llmModel", cptDraft.model());
        }
        // ATTRIBUTION: AI only when a model actually drafted the executive narrative on THIS run.
        // Every structured field (exposure, weighted PD/RAROC, wallet sizing, nudges) is assembled
        // deterministically in both branches; on the shipped default (provider 'none') no narrative
        // section is added at all, so the trail records SYSTEM/engine with the capability retained.
        audit.advisory(llmDrafted, "cpt-generator", "CPT_GENERATED", "Counterparty", counterpartyReference,
                "Generated CPT v%d for %s — %d application(s), %d nudge(s)"
                        .formatted(version, cp.legalName(), apps.size(), nudges.size()),
                cptDetail);
        return saved;
    }

    @Transactional(readOnly = true)
    public ClientPlanningTemplate latest(String counterpartyReference) {
        return templates.findFirstByCounterpartyReferenceOrderByVersionDesc(counterpartyReference)
                .orElseThrow(() -> ApiException.notFound("No CPT for " + counterpartyReference));
    }

    @Transactional(readOnly = true)
    public List<ClientPlanningTemplate> versions(String counterpartyReference) {
        return templates.findByCounterpartyReferenceOrderByVersionDesc(counterpartyReference);
    }

    @Transactional
    public ClientPlanningTemplate review(Long id, boolean approve, String note, String actor) {
        ClientPlanningTemplate t = templates.findById(id)
                .orElseThrow(() -> ApiException.notFound("No CPT: " + id));
        // The relationship owner (or the credit officer over them) signs off the plan — never an
        // analyst. Hard role gate; 403 (forbiddenAutonomy) when the actor lacks a permitted role.
        roles.require(actor, com.helix.common.rbac.ProtectedAction.CPT_REVIEW);
        if (!"DRAFT".equals(t.getStatus())) {
            throw ApiException.conflict("CPT already " + t.getStatus());
        }
        t.setStatus(approve ? "CONFIRMED" : "REJECTED");
        t.setReviewedBy(actor);
        t.setReviewedAt(Instant.now());
        t.setReviewNote(note);
        ClientPlanningTemplate saved = templates.save(t);
        audit.human(actor, approve ? "CPT_CONFIRMED" : "CPT_REJECTED",
                "Counterparty", t.getCounterpartyReference(),
                "%s CPT v%d for %s".formatted(approve ? "Confirmed" : "Rejected", t.getVersion(),
                        t.getCounterpartyName()),
                Map.of("cptId", id, "version", t.getVersion()));
        return saved;
    }

    // ============================================================ advisory LLM narrative

    /**
     * Advisory LLM narrative for the CPT, grounded strictly in the deterministic figures already
     * assembled (exposure, PD, RAROC, grade, wallet, cross-sell, industry signals). The model is
     * told to quote every figure verbatim and invent nothing; the result is woven in as one extra
     * prose section and never changes a structured field or the RM-confirm gate. Returns the
     * {@link LlmResult} so the caller keeps the deterministic render on {@code none}/failure/empty.
     */
    private LlmResult llmNarrative(CounterpartyDto cp, Map<String, Double> exposureByCcy,
                                   Double weightedPd, Double weightedRaroc, String latestGrade,
                                   int facCount, List<String> currentFacilityTypes, List<String> crossSell,
                                   Map<String, Object> walletSizing, Map<String, Object> industryInsights,
                                   List<String> peerInsights) {
        String system = "You are drafting an ADVISORY relationship-planning narrative for a wholesale-credit "
                + "Client Planning Template (capability=cpt-draft). Write a short executive narrative covering the "
                + "client overview, cross-sell whitespace, industry headwinds/tailwinds and wallet commentary, using "
                + "ONLY the facts supplied. Quote every figure (exposure, PD, RAROC, grade, revenue, wallet) exactly "
                + "as given and never invent, estimate or change a value. This draft is advisory and a named RM must "
                + "review and confirm it before use. Reply with 3-5 sentences of plain prose.";
        StringBuilder user = new StringBuilder();
        user.append("Client: ").append(nv(cp.legalName())).append(" (").append(cp.reference()).append(").\n");
        user.append("Segment: ").append(nv(cp.segment())).append("; sector/industry: ").append(nv(cp.sector()))
                .append(" / ").append(nv(cp.industry())).append("; country: ").append(nv(cp.country()))
                .append("; borrower type: ").append(nv(cp.borrowerType())).append("; RM: ").append(nv(cp.rmId())).append(".\n");
        if (!exposureByCcy.isEmpty()) {
            user.append("Proposed exposure by currency: ").append(exposureByCcy.entrySet().stream()
                    .map(e -> String.format(Locale.UK, "%,.0f", e.getValue()) + " " + e.getKey())
                    .reduce((a, b) -> a + ", " + b).orElse("—")).append(".\n");
        }
        if (latestGrade != null) user.append("Latest grade: ").append(latestGrade).append(".\n");
        if (weightedPd != null) user.append("Weighted-average PD: ").append(pct3(weightedPd)).append(".\n");
        if (weightedRaroc != null) user.append("Weighted-average RAROC: ").append(pct(weightedRaroc)).append(".\n");
        user.append("Facilities on the relationship: ").append(facCount).append("; current facility types: ")
                .append(currentFacilityTypes.isEmpty() ? "none" : String.join(", ", currentFacilityTypes)).append(".\n");
        if (crossSell != null && !crossSell.isEmpty()) {
            user.append("Cross-sell whitespace (products not yet held): ").append(String.join(", ", crossSell)).append(".\n");
        }
        Object headwinds = industryInsights.get("headwinds");
        Object tailwinds = industryInsights.get("tailwinds");
        if (headwinds != null) user.append("Industry headwinds: ").append(headwinds).append(".\n");
        if (tailwinds != null) user.append("Industry tailwinds: ").append(tailwinds).append(".\n");
        Object baseRevenue = walletSizing.get("baseRevenue");
        Object indicativeWallet = walletSizing.get("indicativeWallet");
        if (baseRevenue != null) user.append("Wallet-sizing base revenue: ").append(baseRevenue).append(".\n");
        if (indicativeWallet != null) user.append("Indicative wallet: ").append(indicativeWallet).append(".\n");
        if (peerInsights != null && !peerInsights.isEmpty()) {
            user.append("Peer observations: ").append(String.join("; ", peerInsights)).append(".\n");
        }
        return safeComplete(LlmRequest.of("cpt-draft", system, user.toString(), cp.reference()));
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    // ============================================================ enrichment

    /**
     * Best revenue proxy from the deal envelope. Raw REVENUE lives on the financials map;
     * the ratios map only carries derived ratios (EBITDA_MARGIN, DSCR, ...). Prefer the
     * direct value; fall back to EBITDA / EBITDA_MARGIN when revenue isn't on file.
     */
    private static Double approxRevenue(Map<String, Double> financials, Map<String, Double> ratios) {
        if (financials != null) {
            Double rev = financials.get("REVENUE");
            if (rev != null && rev > 0) return rev;
            Double ebitda = financials.get("EBITDA");
            Double margin = ratios == null ? null : ratios.get("EBITDA_MARGIN");
            if (ebitda != null && margin != null && margin > 0) return ebitda / margin;
        }
        return null;
    }

    /**
     * The latest spread period's currency on an envelope ({@code periodFinancials} is latest first),
     * or null when the envelope carries no period or the period states none.
     */
    private static String latestSpreadCurrency(DealEnvelopeDto env) {
        if (env.periodFinancials() == null || env.periodFinancials().isEmpty()) return null;
        UpstreamClient.PeriodFinancialsDto latest = env.periodFinancials().get(0);
        if (latest == null || latest.currency() == null || latest.currency().isBlank()) return null;
        return latest.currency().trim();
    }

    /**
     * Three-scenario wallet sizing over the base revenue. {@code currency} / {@code currencySource}
     * say what the amounts are denominated in and where that was read: the latest spread period
     * ({@code LATEST_SPREAD_PERIOD}), or both null when no period stated one. Stating it changes no
     * amount — every figure below is computed exactly as before.
     */
    private static Map<String, Object> composeWalletSizing(Double baseRevenue, Double trendOverride,
                                                           String spreadCurrency) {
        double trend = trendOverride != null ? trendOverride : 0.10;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("baseRevenue", baseRevenue);
        out.put("currency", spreadCurrency);
        out.put("currencySource", spreadCurrency == null ? null : "LATEST_SPREAD_PERIOD");
        out.put("trendFactor", trend);
        out.put("horizonYears", 3);
        List<Map<String, Object>> scenarios = new ArrayList<>();
        scenarios.add(scenario("BEST_CASE", trend + 0.08, baseRevenue,
                "Sector outperforms; competitive pricing wins share"));
        scenarios.add(scenario("MOST_LIKELY", trend, baseRevenue,
                "Continuation of trailing-twelve-month trajectory"));
        scenarios.add(scenario("WORST_CASE", trend - 0.15, baseRevenue,
                "Headwinds compound; share erosion or input-cost stress"));
        out.put("scenarios", scenarios);
        if (baseRevenue != null) {
            // Indicative wallet ≈ 25% of the most-likely 3-year cumulative revenue
            double mostLikelyDelta = trend;
            double cumul = 0.0;
            double r = baseRevenue;
            for (int i = 0; i < 3; i++) { r = r * (1 + mostLikelyDelta); cumul += r; }
            Map<String, Object> indicative = new LinkedHashMap<>();
            indicative.put("amount", Math.round(cumul * 0.25));
            indicative.put("basis", "25% of most-likely 3-year cumulative revenue");
            out.put("indicativeWallet", indicative);
        }
        return out;
    }

    private static Map<String, Object> scenario(String label, double delta, Double base, String commentary) {
        Map<String, Object> s = new LinkedHashMap<>();
        s.put("label", label);
        s.put("deltaPct", round4(delta));
        s.put("commentary", commentary);
        if (base != null) {
            List<Double> path = new ArrayList<>();
            double r = base;
            for (int i = 0; i < 3; i++) {
                r = r * (1 + delta);
                path.add(round4(r));
            }
            s.put("projectedRevenue", path);
        }
        return s;
    }

    private static Map<String, Object> composeIndustryInsights(CounterpartyDto cp) {
        Map<String, Object> ins = new LinkedHashMap<>();
        ins.put("sector", cp.sector());
        ins.put("country", cp.country());
        List<String> headwinds = new ArrayList<>();
        List<String> tailwinds = new ArrayList<>();
        String sec = safeUpper(cp.sector());
        switch (sec) {
            case "MANUFACTURING" -> {
                headwinds.addAll(List.of("Input-cost inflation",
                        "Working-capital pressure from extended payable cycles"));
                tailwinds.addAll(List.of("PLI tailwinds in steel / autos",
                        "Capex commitment from anchor investors"));
            }
            case "ENERGY", "OIL_AND_GAS" -> {
                headwinds.addAll(List.of("Crude price volatility",
                        "Transition-finance pressure on legacy assets"));
                tailwinds.add("Strong sovereign demand in MENA");
            }
            case "REAL_ESTATE" -> {
                headwinds.add("Rate-cycle drag on absorption");
                tailwinds.add("Residential demand recovery in tier-1 metros");
            }
            case "TRADING" -> {
                headwinds.add("Margin compression on commodity flows");
                tailwinds.add("Trade-corridor diversification post-2024");
            }
            default -> headwinds.add("Refer to risk-service macro-impact overlay for current scenarios");
        }
        ins.put("headwinds", headwinds);
        ins.put("tailwinds", tailwinds);
        ins.put("note", "Heuristic — refer to /api/risk/{ref}/macro-impact for application-specific scenarios.");
        return ins;
    }

    private List<String> composePeerInsights(CounterpartyDto cp, Double wAvgRaroc, Double wAvgPd,
                                             Map<String, Double> exposureByCcy) {
        List<String> out = new ArrayList<>();
        if (wAvgRaroc == null) {
            out.add("No live RAROC observation across the relationship — peer benchmark requires a confirmed rating + pricing.");
            return out;
        }
        out.add("Exposure-weighted RAROC of "
                + pct(wAvgRaroc) + " vs peer median ~13.5% — "
                + (wAvgRaroc > 0.135 ? "above" : "below") + " segment benchmark.");
        if (wAvgPd != null) {
            out.add("PD-weighted profile " + pct3(wAvgPd) + " — "
                    + (wAvgPd < 0.02 ? "investment-grade tier" : "sub-IG; tighter monitoring warranted") + ".");
        }
        out.add("Sector " + cp.sector() + " · segment " + cp.segment()
                + " — compare exposure-mix vs portfolio (see /portfolio/api/mis/concentration).");
        return out;
    }

    private List<String> composeNudges(CounterpartyDto cp, List<LoanApplicationRefDto> apps,
                                       int withApp, Map<String, Double> exposureByCcy) {
        List<String> out = new ArrayList<>();
        // CRM completeness
        if (cp.rmId() == null || cp.rmId().isBlank()) {
            out.add("RM ownership not assigned — request an RM via /api/initiation/counterparties/{id}/ownership/request.");
        }
        if (cp.industry() == null || cp.industry().isBlank()) {
            out.add("Industry not captured on the counterparty record — refine for accurate peer benchmarking.");
        }
        if (apps.isEmpty()) {
            out.add("No live applications on file — initiate a credit application to set wallet baseline.");
        }
        if (withApp == 0 && !apps.isEmpty()) {
            out.add("Applications exist but no envelope is available — confirm spreads + facilities to enable rollup.");
        }
        if (exposureByCcy.size() > 1) {
            out.add(exposureByCcy.size() + "-currency exposure — confirm FX-hedge facility coverage with treasury.");
        }

        // Recent activity scan via audit
        List<AuditEventDto> hist = upstream.counterpartyAudit("Counterparty", cp.reference());
        boolean hasRecentCallReport = hist.stream().anyMatch(e ->
                e.eventType() != null
                && (e.eventType().contains("CALL_REPORT") || e.eventType().contains("RELATIONSHIP_NOTE"))
                && withinDays(e.occurredAt(), CALL_REPORT_FRESH_DAYS));
        if (!hasRecentCallReport) {
            out.add("No call-report / relationship note in the last "
                    + CALL_REPORT_FRESH_DAYS + " days — schedule an RM visit.");
        }
        boolean hasRecentExternalRating = hist.stream().anyMatch(e ->
                e.eventType() != null && e.eventType().contains("EXTERNAL_RATING")
                && withinDays(e.occurredAt(), EXTERNAL_RATING_FRESH_DAYS));
        if (!hasRecentExternalRating) {
            out.add("No external rating fetched in the last "
                    + EXTERNAL_RATING_FRESH_DAYS + " days — refresh via /api/initiation/prospects/{id}/checks/fetch.");
        }
        return out;
    }

    private static boolean withinDays(String iso, int days) {
        if (iso == null) return false;
        try {
            Instant t = Instant.parse(iso);
            return t.isAfter(Instant.now().minus(days, ChronoUnit.DAYS));
        } catch (Exception e) {
            return false;
        }
    }

    // ============================================================ rendering

    private static void renderCpt(Md md, CounterpartyDto cp, int appCount, int withApp,
                                  Map<String, Double> exposureByCcy, Double weightedPd, Double weightedRaroc,
                                  String latestGrade, int facCount, List<String> currentFacTypes,
                                  List<String> crossSell, Map<String, Object> wallet,
                                  Map<String, Object> industry, List<String> peer, List<String> nudges,
                                  String groupRef, String groupName, String llmNarrative) {
        md.h1("Client planning template · " + cp.legalName() + " (" + cp.reference() + ")");
        md.muted("Grounded in counterparty + applications + risk data. Advisory; "
                + "deterministic figures (grade / capital / pricing) are quoted verbatim, never recomputed.");
        md.spacer();

        // 0. Executive narrative (AI-drafted, advisory) — present only when an LLM provider is
        // configured; the numbered deterministic sections below are unaffected either way.
        if (llmNarrative != null && !llmNarrative.isBlank()) {
            md.h2("Executive narrative (AI-drafted, advisory)");
            md.line(llmNarrative);
        }

        // 1. Client overview
        md.h2("1. Client overview");
        md.bullets(
                bullet("Legal name", cp.legalName()),
                bullet("Reference", cp.reference()),
                bullet("Segment", nv(cp.segment())),
                bullet("Sector / industry", nv(cp.sector()) + " · " + nv(cp.industry())),
                bullet("Country", nv(cp.country())),
                bullet("Borrower type", nv(cp.borrowerType())),
                bullet("Relationship manager", nv(cp.rmId())),
                bullet("Group", groupRef == null ? "Not tagged"
                        : (groupName == null ? groupRef : groupName + " (" + groupRef + ")")));

        // 2. Exposure snapshot
        md.h2("2. Exposure snapshot (deterministic, unchanged)");
        Map<String, String> stats = new LinkedHashMap<>();
        stats.put("Applications", String.valueOf(appCount));
        stats.put("Applications with live envelope", String.valueOf(withApp));
        stats.put("Facilities", String.valueOf(facCount));
        if (latestGrade != null) stats.put("Latest grade", latestGrade);
        if (weightedPd != null) stats.put("Weighted-average PD", pct3(weightedPd));
        if (weightedRaroc != null) stats.put("Weighted-average RAROC", pct(weightedRaroc));
        exposureByCcy.forEach((c, v) -> stats.put("Exposure · " + c, String.format(Locale.UK, "%,.0f", v)));
        md.kvBlock(stats);

        // 3. Relationship surface + cross-sell
        md.h2("3. Relationship surface");
        md.line("Current facility types: " + (currentFacTypes.isEmpty() ? "_none yet_"
                : String.join(", ", currentFacTypes)));
        if (!crossSell.isEmpty()) {
            md.line("**Cross-sell whitespace** — products in the catalogue not yet on the relationship:");
            for (String p : crossSell) md.line("- " + p);
        }

        // 4. Wallet sizing
        md.h2("4. Wallet sizing (3 scenarios, heuristic projection)");
        Double base = (Double) wallet.get("baseRevenue");
        Double trend = (Double) wallet.get("trendFactor");
        md.line("Base revenue: " + (base == null ? "—" : String.format(Locale.UK, "%,.0f", base))
                + " · Trend (MOST_LIKELY): " + (trend == null ? "—" : pct(trend))
                + " · Horizon: 3 years");
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> scenarios = (List<Map<String, Object>>) wallet.get("scenarios");
        if (scenarios != null) {
            md.table(new String[]{"Scenario", "Δ%", "Y1", "Y2", "Y3", "Commentary"});
            for (Map<String, Object> s : scenarios) {
                @SuppressWarnings("unchecked")
                List<Double> path = (List<Double>) s.get("projectedRevenue");
                md.row((String) s.get("label"),
                        pct((Double) s.get("deltaPct")),
                        path == null ? "—" : String.format(Locale.UK, "%,.0f", path.get(0)),
                        path == null ? "—" : String.format(Locale.UK, "%,.0f", path.get(1)),
                        path == null ? "—" : String.format(Locale.UK, "%,.0f", path.get(2)),
                        (String) s.get("commentary"));
            }
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> indic = (Map<String, Object>) wallet.get("indicativeWallet");
        if (indic != null) {
            md.line("**Indicative wallet:** " + indic.get("amount") + " · _"
                    + indic.get("basis") + "_");
        }

        // 5. Industry / region insights
        md.h2("5. Industry & region insights");
        @SuppressWarnings("unchecked")
        List<String> headwinds = (List<String>) industry.get("headwinds");
        @SuppressWarnings("unchecked")
        List<String> tailwinds = (List<String>) industry.get("tailwinds");
        if (headwinds != null && !headwinds.isEmpty()) {
            md.line("**Headwinds**");
            for (String h : headwinds) md.line("- " + h);
        }
        if (tailwinds != null && !tailwinds.isEmpty()) {
            md.line("**Tailwinds**");
            for (String t : tailwinds) md.line("- " + t);
        }

        // 6. Peer / whitespace
        md.h2("6. Peer & whitespace");
        if (peer.isEmpty()) md.line("_No observations yet._");
        for (String p : peer) md.line("- " + p);

        // 7. Completeness nudges
        md.h2("7. Completeness nudges");
        if (nudges.isEmpty()) {
            md.line("✓ All standard completeness checks passed.");
        } else {
            for (String n : nudges) md.line("- " + n);
        }

        // 8. Provenance
        md.h2("8. Provenance & governance");
        md.bullets(
                // Truthful on BOTH branches, instead of claiming AI unconditionally. The CPT is
                // drafted by a model only when one is configured and answered; on the shipped
                // provider=none default every section here is deterministic Java, and a
                // consumer-facing artefact that says "AI-assisted" regardless is the same false
                // claim as an audit.ai stamp on a run no model touched -- in the place a client
                // actually reads.
                // `llmNarrative != null` IS the llmDrafted branch: the caller sets it to
                // `llmDrafted ? cptDraft.text().strip() : null`, so no extra parameter is needed
                // and the artefact cannot drift from the audit stamp that used the same flag.
                bullet("Generated by", llmNarrative != null
                        ? "Helix · cpt-generator (AI-assisted narrative; RM signs)"
                        : "Helix · cpt-generator (deterministic — no model was called; RM signs)"),
                bullet("Grounding",
                        "Every figure is quoted from counterparty + origination + risk + audit endpoints"),
                bullet("Wallet sizing", "Transparent heuristic projection over the spread; no trained ML"),
                bullet("Approval", "AI cannot approve the plan. A named RM must confirm."));
    }

    // ============================================================ helpers

    private static String[] bullet(String k, String v) { return new String[]{k, v}; }

    private static String nv(String s) { return s == null || s.isBlank() ? "—" : s; }

    private static String safeUpper(String s) { return s == null ? "" : s.toUpperCase(); }

    private static String pct(Double v) {
        return v == null ? "—" : String.format(Locale.UK, "%.1f%%", v * 100);
    }

    private static String pct3(Double v) {
        return v == null ? "—" : String.format(Locale.UK, "%.2f%%", v * 100);
    }

    private static double round4(double v) {
        return Math.round(v * 10000.0) / 10000.0;
    }

    private static Map<String, Object> toObjMap(Map<String, Double> in) {
        Map<String, Object> out = new LinkedHashMap<>();
        in.forEach(out::put);
        return out;
    }

    /**
     * Minimal Markdown + HTML accumulator (no external templating engine). Tracks an
     * {@code inTable} flag so non-table blocks close the previous tbody/table cleanly,
     * and {@code html()} doesn't emit a dangling {@code </tbody></table>} when no table
     * was ever opened.
     */
    private static class Md {
        private final StringBuilder mdBuf = new StringBuilder();
        private final StringBuilder htmlBuf = new StringBuilder("<article class='cpt'>");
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
