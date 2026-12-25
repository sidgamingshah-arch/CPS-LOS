package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.ExposureNormClient;
import com.helix.decision.client.UpstreamClient.CollateralViewDto;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * EXPOSURE-NORM ESCALATION (B4): a deal that breaches an exposure norm is not refused — its DoA routing is LIFTED to
 * the authority the norm names for a breach.
 *
 * <ul>
 *   <li><b>The rule and the figures are limit-service's</b> ({@link ExposureNormClient}): sector, unsecured,
 *       geography and the single-name / connected-group large-exposure limits, against the jurisdiction's governed
 *       EXPOSURE_LIMITS pack and limit-service's book, every figure in the pack's one currency with its basis. This
 *       class sends the deal as routing formed it — the main-line facilities DoaExposure counted, the deal's
 *       collateral and the obligor's other live decisions — and quotes the answer verbatim.</li>
 *   <li><b>The escalation is the routing's</b> ({@link #apply}): each breached norm names its breach authority
 *       ({@code breach_escalation} in the pack); the required authority becomes the highest of the DoA tier and every
 *       breached norm's authority, re-resolved through {@link DoaRouter#liftTo} so the committee rules apply. An
 *       authority off the DoA ladder is a 409 naming the pack — nothing is routed on it. No breach: the routing is
 *       returned UNCHANGED (the same object), so a deal inside every norm routes exactly as before.</li>
 *   <li><b>Recorded</b>: the evaluation and the escalation go into {@code routingBasis.exposureNorms} (a facility
 *       amendment: {@code exposureNorms}), and the rule text carries a one-line note whenever a norm is breached.</li>
 * </ul>
 */
@Component
public class ExposureNormEscalation {

    /** Read-side wording of where collateral currencies came from (origination's collateral view carries none). */
    static final String COLLATERAL_CCY_BASIS = "APPLICATION_CURRENCY";

    private final ExposureNormClient client;
    private final DoaRouter router;

    public ExposureNormEscalation(ExposureNormClient client, DoaRouter router) {
        this.client = client;
        this.router = router;
    }

    /** The routing after the norms, and the {@code exposureNorms} section that records why. */
    public record Outcome(DoaRouter.Routing routing, Map<String, Object> section, List<String> breached,
                          boolean lifted) {
    }

    /**
     * Asks limit-service to evaluate the deal. Strict (see {@link ExposureNormClient}); {@code what} names the act
     * refused when it cannot be evaluated ("cannot route HLX-1").
     *
     * @param facilityLines the main-line facility lines routing counted ({@code reference}, {@code facilityType},
     *                      {@code amount}, {@code currency}) — DoaExposure's evidence rows
     * @param pipeline      the obligor aggregate's counted members ({@code applicationReference}, {@code exposure})
     * @param pipelineCcy   the currency the pipeline exposures are stated in (the DoA matrix's)
     */
    public Map<String, Object> evaluate(String what, String applicationRef, String counterpartyRef,
                                        String jurisdiction, List<Map<String, Object>> facilityLines,
                                        DealEnvelopeDto env, List<Map<String, Object>> pipeline, String pipelineCcy) {
        if (counterpartyRef == null || counterpartyRef.isBlank()) {
            throw ApiException.conflict("EXPOSURE_NORMS_NOT_EVALUABLE: " + what + " — origination names no counterparty"
                    + " reference, so the single-name and group exposure norms cannot be evaluated; nothing was recorded");
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("applicationRef", applicationRef);
        body.put("counterpartyRef", counterpartyRef);
        body.put("jurisdiction", jurisdiction);
        List<Map<String, Object>> facilities = new ArrayList<>();
        for (Map<String, Object> line : facilityLines == null ? List.<Map<String, Object>>of() : facilityLines) {
            if (Boolean.FALSE.equals(line.get("counted"))) continue;
            Map<String, Object> f = new LinkedHashMap<>();
            f.put("reference", line.get("reference"));
            f.put("facilityType", line.get("facilityType"));
            f.put("amount", line.get("amount"));
            f.put("currency", line.get("currency"));
            facilities.add(f);
        }
        body.put("facilities", facilities);
        String collateralCcy = env == null || env.currency() == null || env.currency().isBlank() ? null
                : env.currency().trim().toUpperCase(Locale.ROOT);
        List<Map<String, Object>> collaterals = new ArrayList<>();
        if (collateralCcy != null && env.collaterals() != null) {
            for (CollateralViewDto c : env.collaterals()) {
                if (c == null) continue;
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("reference", c.id() == null ? null : "COLLATERAL-" + c.id());
                m.put("collateralType", c.collateralType());
                m.put("effectiveValue", Math.max(0.0, c.effectiveValue()));
                m.put("currency", collateralCcy);
                collaterals.add(m);
            }
        }
        body.put("collaterals", collaterals);
        List<Map<String, Object>> pipe = new ArrayList<>();
        for (Map<String, Object> m : pipeline == null ? List.<Map<String, Object>>of() : pipeline) {
            if (!(m.get("exposure") instanceof Number n)) continue;
            Map<String, Object> p = new LinkedHashMap<>();
            p.put("applicationRef", m.get("applicationReference"));
            p.put("amount", n.doubleValue());
            p.put("currency", pipelineCcy);
            p.put("basis", m.get("basis"));
            pipe.add(p);
        }
        body.put("pipeline", pipe);
        Map<String, Object> evaluation = client.evaluate(body, what);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("evaluation", evaluation);
        out.put("collateralCurrencyBasis", collateralCcy == null
                ? "NOT_COUNTED: the application states no currency, so its collateral could not be converted and is not"
                        + " counted as cover"
                : COLLATERAL_CCY_BASIS + ": origination states no currency per collateral; each collateral's effective"
                        + " value is counted in the application's currency (" + collateralCcy + ")");
        return out;
    }

    /**
     * The FX the norms were converted at must be the table the routing's own FX snapshot pinned: both are
     * limit-service reads, and a table that moved between them would leave the decision citing two snapshots. 409
     * {@code FX_MOVED_DURING_ROUTING} — nothing is routed; route again. Only checked when both name a version.
     */
    @SuppressWarnings("unchecked")
    public void requireSameFx(String what, Object routingFxSnapshot, Map<String, Object> normsSection) {
        Object pinned = routingFxSnapshot instanceof Map<?, ?> m ? ((Map<String, Object>) m).get("snapshotVersion") : null;
        Object evaluation = normsSection == null ? null : normsSection.get("evaluation");
        Object fx = evaluation instanceof Map<?, ?> e ? ((Map<String, Object>) e).get("fx") : null;
        Object normed = fx instanceof Map<?, ?> f ? ((Map<String, Object>) f).get("snapshotVersion") : null;
        if (pinned instanceof Number a && normed instanceof Number b && a.longValue() != b.longValue()) {
            throw ApiException.conflict("FX_MOVED_DURING_ROUTING: " + what + " — the DoA exposure was converted at"
                    + " limit-service's FX snapshot v" + a.longValue() + " and the exposure norms at v" + b.longValue()
                    + "; the table moved while routing — nothing was recorded, route again");
        }
    }

    /**
     * What the breached norms require, before any DoA tier is known: {@code breached}, {@code byNorm} (each breached
     * norm's authority, limit, exposure after and headroom) and {@code requiredByNorms} (the highest-ranked breach
     * authority, null with no breach). An authority off the DoA ladder is a 409 naming the pack.
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> breachSummary(Map<String, Object> normsSection) {
        Map<String, Object> evaluation = (Map<String, Object>) normsSection.get("evaluation");
        Map<String, Object> pack = evaluation.get("pack") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
        String packLabel = "EXPOSURE_LIMITS " + pack.get("code") + " v" + pack.get("version");
        List<Map<String, Object>> norms = (List<Map<String, Object>>) evaluation.get("norms");

        List<String> breached = new ArrayList<>();
        List<Map<String, Object>> byNorm = new ArrayList<>();
        String required = null;
        for (Map<String, Object> n : norms) {
            if (!Boolean.TRUE.equals(n.get("breached"))) continue;
            String norm = String.valueOf(n.get("norm"));
            String authority = n.get("breachAuthority") == null ? null
                    : String.valueOf(n.get("breachAuthority")).trim().toUpperCase(Locale.ROOT);
            if (authority == null || !Authorities.isKnown(authority)) {
                throw ApiException.conflict("UNKNOWN_AUTHORITY: the " + packLabel + " names "
                        + (authority == null ? "no authority" : "'" + authority + "'") + " for a breach of the " + norm
                        + " exposure norm, which is not an authority of the delegated-authority ladder ("
                        + HumanText.sorted(Authorities.known()) + ") — the escalation cannot be resolved, so nothing is"
                        + " routed. Correct breach_escalation in the pack and route again");
            }
            breached.add(norm);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("norm", norm);
            row.put("authority", authority);
            row.put("authoritySource", n.get("breachAuthoritySource"));
            row.put("limit", n.get("limit"));
            row.put("exposureAfter", n.get("exposureAfter"));
            row.put("headroom", n.get("headroom"));
            byNorm.add(row);
            if (required == null || Authorities.rank(authority) > Authorities.rank(required)) required = authority;
        }
        Map<String, Object> esc = new LinkedHashMap<>();
        esc.put("breached", breached);
        esc.put("byNorm", byNorm);
        esc.put("requiredByNorms", required);
        return esc;
    }

    /**
     * Applies the norms to a resolved routing. With no breached norm the routing is returned as given (identical),
     * with the section stating there was nothing to escalate.
     */
    @SuppressWarnings("unchecked")
    public Outcome apply(DoaRouter.Routing base, Map<String, Object> normsSection, RulePackDto doaPack) {
        return apply(base, normsSection, doaPack, null);
    }

    /** {@link #apply} lifting only onto DOA levels that apply to the deal ({@code facts} null: unscoped levels only). */
    public Outcome apply(DoaRouter.Routing base, Map<String, Object> normsSection, RulePackDto doaPack,
                         com.helix.common.policy.DealSelector.Facts facts) {
        return apply(base, normsSection, doaPack, facts, null);
    }

    /**
     * U2a (a-routing-2): {@link #apply} where the lifted authority's committee terms come from a scoped level only
     * when the deal is in its scope and in its band (the facts' amount, and {@code grade}); otherwise from the first
     * unscoped level naming it ({@link DoaRouter#termsLevel}). A pack with no scoped level lifts exactly as before.
     */
    public Outcome apply(DoaRouter.Routing base, Map<String, Object> normsSection, RulePackDto doaPack,
                         com.helix.common.policy.DealSelector.Facts facts, String grade) {
        Map<String, Object> esc = breachSummary(normsSection);
        List<String> breached = (List<String>) esc.get("breached");
        String required = (String) esc.get("requiredByNorms");
        esc.put("baseAuthority", base.requiredAuthority());
        DoaRouter.Routing out = base;
        boolean lifted = false;
        String note = null;
        if (required != null) {
            lifted = Authorities.rank(required) > Authorities.rank(base.requiredAuthority());
            if (lifted) {
                note = "; exposure-norm breach (" + HumanText.list(breached) + ") -> escalated to " + required;
                out = router.liftTo(base, required, note, doaPack, facts, facts == null ? null : facts.amount(), grade);
            } else {
                note = "; exposure-norm breach (" + HumanText.list(breached) + ") requires " + required + ", met by "
                        + base.requiredAuthority();
                out = router.annotate(base, note);
            }
        }
        esc.put("requiredAuthority", out.requiredAuthority());
        esc.put("lifted", lifted);
        esc.put("note", note == null ? "No exposure norm breached: the DoA routing is unchanged" : note.substring(2));
        esc.put("rule", "the required authority is the highest of the DoA tier's and each breached norm's"
                + " breach authority (breach_escalation); a committee-class authority is decided by a committee");

        Map<String, Object> section = new LinkedHashMap<>();
        section.put("source", ExposureNormClient.SOURCE);
        section.putAll(normsSection);
        section.put("escalation", esc);
        return new Outcome(out, section, breached, lifted);
    }
}
