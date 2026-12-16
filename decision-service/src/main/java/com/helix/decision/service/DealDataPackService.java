package com.helix.decision.service;

import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.CollateralViewDto;
import com.helix.decision.client.UpstreamClient.CounterpartyDto;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.client.UpstreamClient.SublimitViewDto;
import com.helix.decision.entity.ConditionPrecedent;
import com.helix.decision.entity.Covenant;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.ConditionPrecedentRepository;
import com.helix.decision.repo.CovenantRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Deterministic pre-population of a generated document from the deal's own sources of record
 * (R9-G). This is the answer to "a document that arrives blank": obligor identity and profile,
 * every facility and sublimit with its amount / tenor / pricing, the collateral and its perfection
 * state, the covenants of record, the conditions precedent, the approved DoA authority and the
 * NAMED approver, and the authoritative rating / pricing / capital figures — all read straight
 * from origination, risk, counterparty and the credit decision.
 *
 * <p><b>No figure is computed, rounded or restated here.</b> Each value lands in the field ledger
 * exactly as its owner holds it (a {@code double} stays that {@code double}), with a companion
 * source path saying where it came from, so a rendered document reconciles field-by-field back to
 * the system of record. The visible schedules render a grouped/percent PRESENTATION of the same
 * value; the figure-provenance appendix renders the exact plain value, which is the artefact an
 * examiner reconciles against.</p>
 *
 * <p>There is no AI anywhere in this class — pre-population is deterministic assembly. Advisory
 * prose stays where it already lives (the clause drafter / commentary), badged and human-gated, and
 * can never supply or alter one of these figures.</p>
 *
 * <p>Every upstream read is best-effort: a missing rating, an unpriced deal or an unreachable
 * counterparty-service degrades that section to "not on record" rather than failing the
 * generation. A blank section is honest; a fabricated one is not.</p>
 */
@Service
public class DealDataPackService {

    private final UpstreamClient upstream;
    private final CreditDecisionRepository decisions;
    private final CovenantRepository covenants;
    private final ConditionPrecedentRepository conditionsPrecedent;

    public DealDataPackService(UpstreamClient upstream, CreditDecisionRepository decisions,
                               CovenantRepository covenants,
                               ConditionPrecedentRepository conditionsPrecedent) {
        this.upstream = upstream;
        this.decisions = decisions;
        this.covenants = covenants;
        this.conditionsPrecedent = conditionsPrecedent;
    }

    /**
     * The assembled pre-population pack.
     *
     * @param vars             render variables merged into the document's variable map
     * @param fields           {@code field -> value}, each value byte-equal to the source of record
     * @param sources          {@code field -> source-of-record path} (provenance, never a figure)
     * @param scheduleTitles   {@code clauseRef -> clause title} for the appended schedules
     * @param scheduleClauses  {@code clauseRef -> system-authored trusted HTML body}
     */
    public record DataPack(Map<String, Object> vars, Map<String, Object> fields,
                           Map<String, Object> sources, Map<String, String> scheduleTitles,
                           Map<String, String> scheduleClauses) {
    }

    private static final String SRC_ENVELOPE = "origination-service:/api/applications/{ref}/envelope";
    private static final String SRC_RISK = "risk-service:/api/risk/{ref}";
    private static final String SRC_CP = "counterparty-service:/api/counterparties/by-reference/{ref}";
    private static final String SRC_PROFILE = "counterparty-service:/api/counterparties/by-reference/{ref}/profile";
    private static final String SRC_DECISION = "decision-service:CreditDecision";
    private static final String SRC_COVENANT = "decision-service:Covenant";
    private static final String SRC_CP_REGISTER = "decision-service:ConditionPrecedent";

    @Transactional(readOnly = true)
    public DataPack build(String reference) {
        Map<String, Object> vars = new LinkedHashMap<>();
        Map<String, Object> fields = new LinkedHashMap<>();
        Map<String, Object> sources = new LinkedHashMap<>();
        Map<String, String> titles = new LinkedHashMap<>();
        Map<String, String> clauses = new LinkedHashMap<>();

        DealEnvelopeDto env = upstream.envelope(reference);
        RiskSummaryDto risk = upstream.riskSummaryOrNull(reference);
        CreditDecision decision = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .orElse(null);

        obligor(reference, env, fields, sources, vars);
        deal(reference, env, fields, sources, vars);
        facilities(env, fields, sources, vars, titles, clauses);
        collateral(env, fields, sources, titles, clauses);
        ratingAndPricing(risk, fields, sources, vars);
        covenants(reference, fields, sources, vars, titles, clauses);
        conditions(reference, decision, fields, sources, vars, titles, clauses);
        approval(decision, fields, sources, vars, titles, clauses);

        // The reconciliation appendix goes last: every pre-populated field with its exact value and
        // the system that owns it. This is what makes "the document quotes the source of record"
        // checkable rather than a claim.
        titles.put("figure_provenance", "Deterministic figure provenance");
        clauses.put("figure_provenance", provenanceTable(fields, sources));
        return new DataPack(vars, fields, sources, titles, clauses);
    }

    // ------------------------------------------------------------------ obligor

    private void obligor(String reference, DealEnvelopeDto env, Map<String, Object> fields,
                         Map<String, Object> sources, Map<String, Object> vars) {
        put(fields, sources, "obligor.name", env.counterpartyName(), SRC_ENVELOPE + "#counterpartyName");
        put(fields, sources, "obligor.jurisdiction", env.jurisdiction(), SRC_ENVELOPE + "#jurisdiction");
        put(fields, sources, "obligor.segment", env.segment(), SRC_ENVELOPE + "#segment");

        String cpRef = upstream.counterpartyRefForApplication(reference);
        if (cpRef != null) {
            put(fields, sources, "obligor.reference", cpRef,
                    "origination-service:/api/applications/{ref}#counterpartyRef");
            CounterpartyDto cp = counterpartyOrNull(cpRef);
            if (cp != null) {
                put(fields, sources, "obligor.sector", cp.sector(), SRC_CP + "#sector");
                put(fields, sources, "obligor.country", cp.country(), SRC_CP + "#country");
                put(fields, sources, "obligor.borrowerType", cp.borrowerType(), SRC_CP + "#borrowerType");
                put(fields, sources, "obligor.rmId", cp.rmId(), SRC_CP + "#rmId");
                vars.put("obligorReference", cp.reference());
                vars.put("sector", cp.sector());
                vars.put("rmId", cp.rmId());
            }
            Map<String, Object> profile = upstream.borrowerProfileByCounterpartyRef(cpRef);
            if (profile != null) {
                for (String key : List.of("incorporationDate", "ownershipType", "customerRiskCategory",
                        "registeredAddress", "constitution")) {
                    Object v = profile.get(key);
                    if (v != null && !String.valueOf(v).isBlank()) {
                        put(fields, sources, "obligor.profile." + key, v, SRC_PROFILE + "#" + key);
                    }
                }
            }
        }
        vars.put("borrower", env.counterpartyName());
    }

    private CounterpartyDto counterpartyOrNull(String cpRef) {
        try {
            return upstream.counterpartyByReference(cpRef);
        } catch (Exception e) {
            return null;   // counterparty-service unreachable / unknown ref — section degrades
        }
    }

    // ------------------------------------------------------------------ deal

    private void deal(String reference, DealEnvelopeDto env, Map<String, Object> fields,
                      Map<String, Object> sources, Map<String, Object> vars) {
        put(fields, sources, "deal.reference", reference, SRC_ENVELOPE + "#applicationReference");
        put(fields, sources, "deal.currency", env.currency(), SRC_ENVELOPE + "#currency");
        put(fields, sources, "deal.sanctionedAmount", env.totalProposedAmount(),
                SRC_ENVELOPE + "#totalProposedAmount");
        put(fields, sources, "deal.tenorMonths", env.tenorMonths(), SRC_ENVELOPE + "#tenorMonths");
        put(fields, sources, "deal.collateralCover", env.totalCollateralCover(),
                SRC_ENVELOPE + "#totalCollateralCover");
        int facilityCount = env.facilities() == null ? 0 : env.facilities().size();
        put(fields, sources, "deal.facilityCount", facilityCount, SRC_ENVELOPE + "#facilities[]");
        vars.put("amount", env.totalProposedAmount());
        vars.put("currency", env.currency());
        vars.put("tenorMonths", env.tenorMonths());
        vars.put("jurisdiction", env.jurisdiction());
        vars.put("collateralCover", env.totalCollateralCover());
        vars.put("facilityCount", facilityCount);
    }

    // ------------------------------------------------------------------ facilities + sublimits

    private void facilities(DealEnvelopeDto env, Map<String, Object> fields, Map<String, Object> sources,
                            Map<String, Object> vars, Map<String, String> titles,
                            Map<String, String> clauses) {
        List<FacilityViewDto> facs = env.facilities() == null ? List.of() : env.facilities();
        List<Map<String, Object>> varRows = new ArrayList<>();
        StringBuilder table = new StringBuilder("<table class=\"facilities\"><thead><tr>")
                .append("<th>Facility</th><th>Type</th><th>Sanctioned amount</th><th>Tenor (months)</th>")
                .append("<th>Rate</th><th>Rate basis</th></tr></thead><tbody>");
        for (FacilityViewDto f : facs) {
            String key = "facility." + f.reference();
            put(fields, sources, key + ".type", f.facilityType(), SRC_ENVELOPE + "#facilities[].facilityType");
            put(fields, sources, key + ".amount", f.amount(), SRC_ENVELOPE + "#facilities[].amount");
            put(fields, sources, key + ".currency", f.currency(), SRC_ENVELOPE + "#facilities[].currency");
            put(fields, sources, key + ".tenorMonths", f.tenorMonths(), SRC_ENVELOPE + "#facilities[].tenorMonths");
            put(fields, sources, key + ".indicativeRate", f.indicativeRate(),
                    SRC_ENVELOPE + "#facilities[].indicativeRate");
            put(fields, sources, key + ".rateType", f.rateType(), SRC_ENVELOPE + "#facilities[].rateType");
            put(fields, sources, key + ".benchmarkCode", f.benchmarkCode(),
                    SRC_ENVELOPE + "#facilities[].benchmarkCode");
            put(fields, sources, key + ".spreadBps", f.spreadBps(), SRC_ENVELOPE + "#facilities[].spreadBps");

            String basis = f.rateType() == null ? "—" : Fmt.escape(f.rateType())
                    + (f.benchmarkCode() == null ? "" : " · " + Fmt.escape(f.benchmarkCode()))
                    + (f.spreadBps() == null ? "" : " + " + Fmt.plain(f.spreadBps()) + "bps");
            table.append("<tr><td>").append(Fmt.escape(f.reference()))
                    .append("</td><td>").append(Fmt.escape(f.facilityType()))
                    .append("</td><td>").append(Fmt.money(f.currency() == null ? env.currency() : f.currency(),
                            f.amount()))
                    .append("</td><td>").append(f.tenorMonths())
                    .append("</td><td>").append(Fmt.percent(f.indicativeRate()))
                    .append("</td><td>").append(basis)
                    .append("</td></tr>");

            Map<String, Object> row = new LinkedHashMap<>();
            row.put("reference", f.reference());
            row.put("facilityType", f.facilityType());
            row.put("amount", f.amount());
            row.put("currency", f.currency());
            row.put("tenorMonths", f.tenorMonths());
            row.put("indicativeRate", f.indicativeRate());
            varRows.add(row);

            List<SublimitViewDto> subs = f.sublimits() == null ? List.of() : f.sublimits();
            put(fields, sources, key + ".sublimitCount", subs.size(),
                    SRC_ENVELOPE + "#facilities[].sublimits[]");
            for (SublimitViewDto s : subs) {
                String sk = "sublimit." + f.reference() + "." + s.code();
                put(fields, sources, sk + ".productType", s.productType(),
                        SRC_ENVELOPE + "#facilities[].sublimits[].productType");
                put(fields, sources, sk + ".amount", s.amount(),
                        SRC_ENVELOPE + "#facilities[].sublimits[].amount");
                put(fields, sources, sk + ".tenorMonths", s.tenorMonths(),
                        SRC_ENVELOPE + "#facilities[].sublimits[].tenorMonths");
                put(fields, sources, sk + ".fungible", s.fungible(),
                        SRC_ENVELOPE + "#facilities[].sublimits[].fungible");
                table.append("<tr class=\"sublimit\"><td>&nbsp;&nbsp;↳ ").append(Fmt.escape(s.code()))
                        .append("</td><td>").append(Fmt.escape(s.productType()))
                        .append("</td><td>").append(Fmt.money(s.currency() == null ? env.currency()
                                : s.currency(), s.amount()))
                        .append("</td><td>").append(s.tenorMonths() == null ? "—" : s.tenorMonths())
                        .append("</td><td>—</td><td>sublimit")
                        .append(s.fungible() ? " · fungible" : "")
                        .append("</td></tr>");
            }
        }
        table.append("</tbody></table>");
        vars.put("facilities", varRows);
        if (facs.isEmpty()) {
            titles.put("facility_schedule", "Schedule 1 — Facilities");
            clauses.put("facility_schedule",
                    "No proposed facility is on record for this deal at the time of generation.");
            return;
        }
        titles.put("facility_schedule", "Schedule 1 — Facilities and sublimits");
        clauses.put("facility_schedule", "The facilities sanctioned, with their sublimits, are as "
                + "set out below. Every amount, tenor and rate is quoted from the deal of record.<br/>"
                + table);
    }

    // ------------------------------------------------------------------ collateral

    private void collateral(DealEnvelopeDto env, Map<String, Object> fields, Map<String, Object> sources,
                            Map<String, String> titles, Map<String, String> clauses) {
        List<CollateralViewDto> cols = env.collaterals() == null ? List.of() : env.collaterals();
        titles.put("collateral_schedule", "Schedule 2 — Security and perfection status");
        if (cols.isEmpty()) {
            clauses.put("collateral_schedule",
                    "No collateral is on record for this deal; the facilities are unsecured unless the "
                            + "security documentation provides otherwise.");
            return;
        }
        StringBuilder table = new StringBuilder("<table class=\"collateral\"><thead><tr>")
                .append("<th>#</th><th>Type</th><th>Description</th><th>Market value</th><th>Haircut</th>")
                .append("<th>Effective value</th><th>Perfection</th></tr></thead><tbody>");
        int i = 1;
        for (CollateralViewDto c : cols) {
            // Ledger keys are the SOURCE-OF-RECORD identity, never the display position: a deleted
            // or reordered holding must not shift every later key and make the version diff report
            // changes that did not happen (or mask one that did).
            String key = "collateral." + identity(c.id(), i);
            put(fields, sources, key + ".id", c.id(), SRC_ENVELOPE + "#collaterals[].id");
            put(fields, sources, key + ".type", c.collateralType(),
                    SRC_ENVELOPE + "#collaterals[].collateralType");
            put(fields, sources, key + ".marketValue", c.marketValue(),
                    SRC_ENVELOPE + "#collaterals[].marketValue");
            put(fields, sources, key + ".haircut", c.haircut(), SRC_ENVELOPE + "#collaterals[].haircut");
            put(fields, sources, key + ".effectiveValue", c.effectiveValue(),
                    SRC_ENVELOPE + "#collaterals[].effectiveValue");
            put(fields, sources, key + ".perfectionStatus", c.perfectionStatus(),
                    SRC_ENVELOPE + "#collaterals[].perfectionStatus");
            table.append("<tr><td>").append(i)
                    .append("</td><td>").append(Fmt.escape(c.collateralType()))
                    .append("</td><td>").append(Fmt.escape(c.description()))
                    .append("</td><td>").append(Fmt.money(env.currency(), c.marketValue()))
                    .append("</td><td>").append(Fmt.percent(c.haircut()))
                    .append("</td><td>").append(Fmt.money(env.currency(), c.effectiveValue()))
                    .append("</td><td>").append(Fmt.escape(c.perfectionStatus()))
                    .append("</td></tr>");
            i++;
        }
        table.append("</tbody></table>");
        clauses.put("collateral_schedule", "The security offered, its deterministic effective value "
                + "after the applicable haircut, and its perfection status of record:<br/>" + table);
    }

    // ------------------------------------------------------------------ rating / pricing / capital

    private void ratingAndPricing(RiskSummaryDto risk, Map<String, Object> fields,
                                  Map<String, Object> sources, Map<String, Object> vars) {
        if (risk == null) return;
        if (risk.rating() != null) {
            put(fields, sources, "rating.finalGrade", risk.rating().finalGrade(), SRC_RISK + "#rating.finalGrade");
            put(fields, sources, "rating.modelGrade", risk.rating().modelGrade(), SRC_RISK + "#rating.modelGrade");
            put(fields, sources, "rating.pd", risk.rating().pd(), SRC_RISK + "#rating.pd");
            vars.put("grade", risk.rating().finalGrade());
            vars.put("pd", risk.rating().pd());
        }
        if (risk.pricing() != null) {
            put(fields, sources, "pricing.recommendedRate", risk.pricing().recommendedRate(),
                    SRC_RISK + "#pricing.recommendedRate");
            put(fields, sources, "pricing.raroc", risk.pricing().raroc(), SRC_RISK + "#pricing.raroc");
            put(fields, sources, "pricing.hurdleRaroc", risk.pricing().hurdleRaroc(),
                    SRC_RISK + "#pricing.hurdleRaroc");
            vars.put("rate", risk.pricing().recommendedRate());
            vars.put("raroc", risk.pricing().raroc());
            vars.put("hurdleRaroc", risk.pricing().hurdleRaroc());
        }
        if (risk.capital() != null) {
            put(fields, sources, "capital.rwa", risk.capital().rwa(), SRC_RISK + "#capital.rwa");
            put(fields, sources, "capital.capitalRequired", risk.capital().capitalRequired(),
                    SRC_RISK + "#capital.capitalRequired");
            put(fields, sources, "capital.exposureClass", risk.capital().exposureClass(),
                    SRC_RISK + "#capital.exposureClass");
            vars.put("rwa", risk.capital().rwa());
        }
    }

    // ------------------------------------------------------------------ covenants

    private void covenants(String reference, Map<String, Object> fields, Map<String, Object> sources,
                           Map<String, Object> vars, Map<String, String> titles,
                           Map<String, String> clauses) {
        List<Covenant> list = new ArrayList<>(covenants.findByApplicationReference(reference));
        list.sort(Comparator.comparing(Covenant::getId, Comparator.nullsLast(Comparator.naturalOrder())));
        put(fields, sources, "covenant.count", list.size(), SRC_COVENANT + "[]");
        vars.put("covenantCount", list.size());
        titles.put("covenant_schedule", "Schedule 3 — Covenants of record");
        if (list.isEmpty()) {
            clauses.put("covenant_schedule",
                    "No financial or information covenant is on record for this deal.");
            return;
        }
        StringBuilder table = new StringBuilder("<table class=\"covenants\"><thead><tr>")
                .append("<th>#</th><th>Type</th><th>Metric</th><th>Test</th><th>Frequency</th>")
                .append("<th>Cure (days)</th></tr></thead><tbody>");
        int i = 1;
        for (Covenant c : list) {
            // Keyed on the covenant's own id (see the collateral note above), not its position.
            String key = "covenant." + identity(c.getId(), i);
            put(fields, sources, key + ".id", c.getId(), SRC_COVENANT + "#id");
            put(fields, sources, key + ".type", c.getCovenantType(), SRC_COVENANT + "#covenantType");
            put(fields, sources, key + ".metric", c.getMetric(), SRC_COVENANT + "#metric");
            put(fields, sources, key + ".operator", c.getOperator(), SRC_COVENANT + "#operator");
            put(fields, sources, key + ".threshold", c.getThreshold(), SRC_COVENANT + "#threshold");
            put(fields, sources, key + ".testFrequency", c.getTestFrequency(), SRC_COVENANT + "#testFrequency");
            table.append("<tr><td>").append(i)
                    .append("</td><td>").append(Fmt.escape(c.getCovenantType()))
                    .append("</td><td>").append(Fmt.escape(c.getMetric()))
                    .append("</td><td>").append(Fmt.escape(c.getOperator())).append(' ')
                    .append(Fmt.plain(c.getThreshold()))
                    .append("</td><td>").append(Fmt.escape(c.getTestFrequency()))
                    .append("</td><td>").append(c.getCurePeriodDays())
                    .append("</td></tr>");
            i++;
        }
        table.append("</tbody></table>");
        clauses.put("covenant_schedule", "The Borrower shall observe the covenants of record set out "
                + "below, tested at the stated frequency. The thresholds are quoted from the credit "
                + "decision of record.<br/>" + table);
    }

    // ------------------------------------------------------------------ conditions precedent

    private void conditions(String reference, CreditDecision decision, Map<String, Object> fields,
                            Map<String, Object> sources, Map<String, Object> vars,
                            Map<String, String> titles, Map<String, String> clauses) {
        // A WITHDRAWN condition is not a condition precedent to drawdown, so it does not belong in
        // a schedule TITLED "Conditions precedent to drawdown". WITHDRAWN is a status this round
        // introduced, and the register's other readers were not swept for it: the HTML row showed
        // the status, but the plain `conditions` list that document templates render carries none,
        // so a facility agreement could print a withdrawn condition as a live one — a false
        // statement in a contractual schedule, and the cpCount beside it counted it too.
        // Withdrawal is audited on the register itself (CP_WITHDRAWN, with its reason), which is
        // where a reader looking for it will find it.
        List<ConditionPrecedent> cps = conditionsPrecedent.findByApplicationReferenceOrderByIdAsc(reference)
                .stream().filter(cp -> !"WITHDRAWN".equals(cp.getStatus())).toList();
        List<String> lines = new ArrayList<>();
        if (decision != null && decision.getConditions() != null) {
            lines.addAll(decision.getConditions());
        }
        int i = 1;
        StringBuilder rows = new StringBuilder();
        for (ConditionPrecedent cp : cps) {
            // Keyed on the CP register row's own id (see the collateral note above), not its position.
            String key = "cp." + identity(cp.getId(), i);
            put(fields, sources, key + ".id", cp.getId(), SRC_CP_REGISTER + "#id");
            put(fields, sources, key + ".code", cp.getCode(), SRC_CP_REGISTER + "#code");
            put(fields, sources, key + ".title", cp.getTitle(), SRC_CP_REGISTER + "#title");
            put(fields, sources, key + ".status", cp.getStatus(), SRC_CP_REGISTER + "#status");
            put(fields, sources, key + ".mandatory", cp.isMandatory(), SRC_CP_REGISTER + "#mandatory");
            rows.append("<tr><td>").append(Fmt.escape(cp.getCode()))
                    .append("</td><td>").append(Fmt.escape(cp.getTitle()))
                    .append("</td><td>").append(cp.isMandatory() ? "Mandatory" : "Advisory")
                    .append("</td><td>").append(Fmt.escape(cp.getStatus()))
                    .append("</td></tr>");
            lines.add(cp.getCode() + ": " + cp.getTitle());
            i++;
        }
        put(fields, sources, "cp.count", cps.size(), SRC_CP_REGISTER + "[]");
        vars.put("cpCount", cps.size());
        vars.put("conditions", lines);
        titles.put("conditions_schedule", "Schedule 4 — Conditions precedent to drawdown");
        if (rows.isEmpty() && lines.isEmpty()) {
            clauses.put("conditions_schedule", "No condition precedent is on record; the Lender's "
                    + "standard conditions precedent to drawdown apply.");
            return;
        }
        StringBuilder body = new StringBuilder();
        if (!rows.isEmpty()) {
            body.append("<table class=\"cps\"><thead><tr><th>Code</th><th>Condition</th>")
                    .append("<th>Basis</th><th>Status</th></tr></thead><tbody>")
                    .append(rows).append("</tbody></table>");
        }
        if (!lines.isEmpty()) {
            body.append("<p>Conditions of sanction recorded on the credit decision:</p><ol>");
            for (String line : lines) body.append("<li>").append(Fmt.escape(line)).append("</li>");
            body.append("</ol>");
        }
        clauses.put("conditions_schedule", body.toString());
    }

    // ------------------------------------------------------------------ approval / DoA

    private void approval(CreditDecision decision, Map<String, Object> fields, Map<String, Object> sources,
                          Map<String, Object> vars, Map<String, String> titles,
                          Map<String, String> clauses) {
        titles.put("approval_authority", "Approval authority and named approver");
        if (decision == null) {
            clauses.put("approval_authority", "No credit decision is on record for this deal; this "
                    + "document is a working draft and carries no sanction.");
            return;
        }
        put(fields, sources, "approval.status", decision.getStatus(), SRC_DECISION + "#status");
        put(fields, sources, "approval.requiredAuthority", decision.getRequiredAuthority(),
                SRC_DECISION + "#requiredAuthority");
        put(fields, sources, "approval.outcome", decision.getOutcome(), SRC_DECISION + "#outcome");
        put(fields, sources, "approval.approver", decision.getDecidedBy(), SRC_DECISION + "#decidedBy");
        put(fields, sources, "approval.approverRole", decision.getDeciderRole(), SRC_DECISION + "#deciderRole");
        put(fields, sources, "approval.decidedAt",
                decision.getDecidedAt() == null ? null : decision.getDecidedAt().toString(),
                SRC_DECISION + "#decidedAt");
        vars.put("requiredAuthority", decision.getRequiredAuthority());
        vars.put("outcome", decision.getOutcome());
        vars.put("approver", decision.getDecidedBy());
        vars.put("approverRole", decision.getDeciderRole());

        String approver = decision.getDecidedBy() == null ? "(not yet decided)" : decision.getDecidedBy();
        clauses.put("approval_authority",
                "Delegated authority required: <b>" + Fmt.escape(decision.getRequiredAuthority())
                        + "</b>. Decision of record: <b>" + Fmt.escape(decision.getOutcome())
                        + "</b>, taken by <b>" + Fmt.escape(approver) + "</b>"
                        + (decision.getDeciderRole() == null ? ""
                                : " acting as " + Fmt.escape(decision.getDeciderRole()))
                        + (decision.getDecidedAt() == null ? ""
                                : " on " + Fmt.escape(decision.getDecidedAt().toString()))
                        + ". The named human above is accountable for the sanction; this document "
                        + "records that decision and does not create it.");
    }

    // ------------------------------------------------------------------ provenance appendix

    private String provenanceTable(Map<String, Object> fields, Map<String, Object> sources) {
        StringBuilder sb = new StringBuilder("<p>Every substituted figure below is quoted verbatim "
                + "from the system that owns it — no rounding, no restatement.</p>")
                .append("<table class=\"provenance\"><thead><tr><th>Field</th><th>Value</th>")
                .append("<th>Source of record</th></tr></thead><tbody>");
        for (Map.Entry<String, Object> e : fields.entrySet()) {
            sb.append("<tr><td class=\"mono\">").append(Fmt.escape(e.getKey()))
                    .append("</td><td class=\"mono\">").append(Fmt.plain(e.getValue()))
                    .append("</td><td>").append(Fmt.escape(String.valueOf(sources.get(e.getKey()))))
                    .append("</td></tr>");
        }
        sb.append("</tbody></table>");
        return sb.toString();
    }

    /**
     * The stable ledger-key segment for a child record: its own primary key where the source of
     * record has one, else an explicitly-marked ordinal fallback. Never a bare position — the
     * version-to-version field diff keys off these, so a positional key would rename every later
     * field when one row is deleted or reordered, reporting changes that never happened and
     * potentially masking one that did.
     */
    private static String identity(Long id, int ordinal) {
        return id != null ? String.valueOf(id) : "ord" + ordinal;
    }

    /** Records a field only when the source of record actually holds a value (never invents one). */
    private static void put(Map<String, Object> fields, Map<String, Object> sources,
                            String key, Object value, String source) {
        if (value == null) return;
        if (value instanceof String s && s.isBlank()) return;
        fields.put(key, value);
        sources.put(key, source);
    }

    /**
     * Rendering helpers. {@link #plain} is the lossless form used in the provenance appendix (the
     * artefact that must reconcile); {@link #money} / {@link #percent} are PRESENTATION of the same
     * value in the human-readable schedules and each carries the exact value in a
     * {@code data-value} attribute so the presentation can be checked against the figure.
     *
     * <p>Every format call pins {@link Locale#ROOT}. The snapshot's bytes are hashed into
     * {@code contentSha256} and the whole point of the chain is that those bytes are provable, so
     * grouping / decimal separators must not depend on the JVM's default locale — the same deal has
     * to render identically on a host started in any locale.</p>
     */
    static final class Fmt {

        private Fmt() {
        }

        /** Lossless plain text of a value — never exponent notation, never rounded. */
        static String plain(Object v) {
            if (v == null) return "";
            if (v instanceof Double d) {
                if (d.isNaN() || d.isInfinite()) return String.valueOf(d);
                return BigDecimal.valueOf(d).stripTrailingZeros().toPlainString();
            }
            if (v instanceof Float f) {
                return BigDecimal.valueOf(f.doubleValue()).stripTrailingZeros().toPlainString();
            }
            if (v instanceof BigDecimal b) return b.stripTrailingZeros().toPlainString();
            return escape(String.valueOf(v));
        }

        static String money(String currency, Object amount) {
            if (amount == null) return "—";
            String exact = plain(amount);
            String grouped = exact;
            try {
                BigDecimal b = new BigDecimal(exact);
                grouped = (b.scale() > 0
                        ? String.format(Locale.ROOT, "%,.2f", b)
                        : String.format(Locale.ROOT, "%,d", b.toBigIntegerExact()));
            } catch (Exception ignored) {
                // Non-numeric: fall back to the exact text (never fabricate a formatted figure).
            }
            return "<span data-value=\"" + exact + "\">" + escape(currency == null ? "" : currency)
                    + " " + grouped + "</span>";
        }

        static String percent(Object rate) {
            if (rate == null) return "—";
            String exact = plain(rate);
            String shown = exact;
            try {
                shown = new BigDecimal(exact).movePointRight(2).stripTrailingZeros().toPlainString() + "%";
            } catch (Exception ignored) {
                // Non-numeric: keep the exact text.
            }
            return "<span data-value=\"" + exact + "\">" + shown + "</span>";
        }

        static String escape(String s) {
            return s == null ? "" : s.replace("&", "&amp;").replace("<", "&lt;")
                    .replace(">", "&gt;").replace("\"", "&quot;");
        }
    }
}
