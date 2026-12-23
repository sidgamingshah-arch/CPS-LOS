package com.helix.common.autodecision;

import com.helix.common.eligibility.EligibilityEvaluator;
import com.helix.common.policy.DealSelector;
import com.helix.common.policy.PolicyCondition;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * Pure, deterministic evaluation of one AUTO_DECISION_POLICY pack over a deal's facts of record
 * (BDB H.3). No I/O, no clock, no model: the same pack payload, facts and evidence give the same result
 * and fingerprint, which is what {@code /replay} relies on.
 *
 * <p>Order: the pack must validate; the deal must carry a scheme tag equal to a scheme's {@code code}
 * AND fall inside that scheme's {@code scope}; the deal amount must be in the scheme's currency (nothing
 * is converted) and within its cap; every required evidence item must hold. Any of these failing is a
 * REFER naming why. Then the decline rules: one that HOLDS is an AUTO_DECLINE with its reason code; a
 * rule that cannot be evaluated (its fact unstated) with none holding is a REFER. With no decline rule
 * holding, the result is AUTO_APPROVE only when every approveWhen condition passes (reported, never
 * acted on this week), else REFER.</p>
 *
 * <p>A fact the caller leaves out is NOT_EVALUATED, so the caller states a fact only when it is final (a KYC
 * still in progress or a screening hit still open is left out, never passed as false). The evaluator checks
 * a decline rule's reason code for shape only; that the code is still an ACTIVE DECLINE_REASON is the
 * caller's check at decision time (decision-service {@code AutoDecisionService}), since the list can change
 * after the pack was signed and this class reads nothing.</p>
 */
public final class AutoDecisionEvaluator {

    public enum Outcome { AUTO_DECLINE, AUTO_APPROVE, REFER }

    public record Result(Outcome outcome, String schemeCode, List<String> ruleIds, List<String> reasonCodes,
                         List<String> referReasons, List<Map<String, Object>> ruleResults,
                         Map<String, Object> inputs, String fingerprint) {
    }

    /** Refer-reason prefix of an approval cap that does not hold (BDB week 3). */
    public static final String APPROVAL_CAP = "APPROVAL_CAP:";

    /**
     * BDB H.7: an INDICATIVE evaluation over entered facts — the same scope, cap, decline, approve and approval-cap rules
     * as {@link #evaluate}, but the scheme's required evidence is not evaluated: every item is reported
     * {@code TO_BE_EVIDENCED} (never true), because nothing of record was read.
     */
    public record QuoteResult(Result result, List<Map<String, Object>> evidence) {
    }

    private AutoDecisionEvaluator() {
    }

    public static Result evaluate(String packCode, int packVersion, Map<String, Object> payload,
                                  DealSelector.Facts deal, Map<String, Boolean> evidence,
                                  Map<String, Object> facts) {
        return core(packCode, packVersion, payload, deal, evidence, facts, null);
    }

    /** BDB H.7: see {@link QuoteResult}. The facts are the entered ones; no evidence flag is taken. */
    public static QuoteResult quote(String packCode, int packVersion, Map<String, Object> payload,
                                    DealSelector.Facts deal, Map<String, Object> facts) {
        List<Map<String, Object>> ev = new ArrayList<>();
        Result r = core(packCode, packVersion, payload, deal, Map.of(), facts, ev);
        return new QuoteResult(r, ev);
    }

    @SuppressWarnings("unchecked")
    private static Result core(String packCode, int packVersion, Map<String, Object> payload,
                               DealSelector.Facts deal, Map<String, Boolean> evidence,
                               Map<String, Object> facts, List<Map<String, Object>> quoteEvidence) {
        Map<String, Object> inputs = new TreeMap<>();
        if (facts != null) facts.forEach((k, v) -> { if (v != null) inputs.put(k, v); });
        Map<String, Object> ev = new TreeMap<>();
        if (evidence != null) evidence.forEach((k, v) -> ev.put(k, Boolean.TRUE.equals(v)));
        Map<String, Object> all = new TreeMap<>();
        all.put("facts", inputs);
        all.put("evidence", ev);
        all.put("deal", dealMap(deal));
        List<String> refer = new ArrayList<>();

        List<String> problems = AutoDecisionPolicyValidator.problems(payload, null);
        if (!problems.isEmpty()) {
            refer.add("POLICY_INVALID: " + String.join("; ", problems));
            return result(Outcome.REFER, null, refer, List.of(), all, packCode, packVersion);
        }
        Map<String, Object> scheme = null;
        String dealScheme = deal == null || deal.scheme() == null ? null : deal.scheme().trim().toUpperCase(Locale.ROOT);
        for (Object o : (List<?>) payload.get("schemes")) {
            Map<String, Object> s = (Map<String, Object>) o;
            if (String.valueOf(s.get("code")).equals(dealScheme)) {
                scheme = s;
                break;
            }
        }
        if (scheme == null) {
            refer.add("OUT_OF_SCOPE: the deal " + (dealScheme == null ? "carries no scheme tag"
                    : "is tagged " + dealScheme + ", which no scheme of this policy names"));
            return result(Outcome.REFER, null, refer, List.of(), all, packCode, packVersion);
        }
        String code = String.valueOf(scheme.get("code"));
        Map<String, Object> scope = scheme.get("scope") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        String why = DealSelector.mismatch(scope, deal);
        if (why != null) refer.add("OUT_OF_SCOPE: " + why);
        String ccy = String.valueOf(scheme.get("currency"));
        double cap = ((Number) scheme.get("maxAmount")).doubleValue();
        if (deal == null || deal.amount() == null) {
            refer.add("OUT_OF_SCOPE: the deal amount is not stated");
        } else if (deal.currency() == null || !ccy.equalsIgnoreCase(deal.currency())) {
            refer.add("OUT_OF_SCOPE: the scheme cap is in " + ccy + ", the deal amount is in "
                    + (deal.currency() == null ? "no stated currency" : deal.currency()) + " (nothing is converted)");
        } else if (deal.amount() > cap) {
            refer.add("OUT_OF_SCOPE: the deal amount " + plain(deal.amount()) + " " + ccy + " is above the scheme cap "
                    + plain(cap) + " " + ccy);
        }
        for (Object e : (List<?>) scheme.get("requiredEvidence")) {
            String k = String.valueOf(e);
            if (quoteEvidence != null) {
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("item", k);
                item.put("status", "TO_BE_EVIDENCED");
                quoteEvidence.add(item);
            } else if (!Boolean.TRUE.equals(ev.get(k))) {
                refer.add("MISSING_EVIDENCE: " + k);
            }
        }
        if (!refer.isEmpty()) return result(Outcome.REFER, code, refer, List.of(), all, packCode, packVersion);

        List<Map<String, Object>> results = new ArrayList<>();
        List<String> hitIds = new ArrayList<>();
        List<String> codes = new ArrayList<>();
        boolean unevaluated = false;
        for (Object o : (List<?>) scheme.get("declineWhen")) {
            Map<?, ?> r = (Map<?, ?>) o;
            PolicyCondition.Outcome oc = PolicyCondition.evaluate(r, inputs);
            results.add(row("declineWhen", r, oc));
            if (oc.status() == PolicyCondition.Status.PASS) {
                hitIds.add(String.valueOf(r.get("id")));
                String rc = String.valueOf(r.get("reasonCode")).trim().toUpperCase(Locale.ROOT);
                if (!codes.contains(rc)) codes.add(rc);
            } else if (oc.status() == PolicyCondition.Status.NOT_EVALUATED) {
                unevaluated = true;
                refer.add("NOT_EVALUATED: decline rule " + r.get("id") + " — " + oc.detail());
            }
        }
        if (!hitIds.isEmpty()) {
            return new Result(Outcome.AUTO_DECLINE, code, hitIds, codes, List.of(), results, all,
                    fingerprint(packCode, packVersion, code, all));
        }
        if (unevaluated) return new Result(Outcome.REFER, code, List.of(), List.of(), refer, results, all,
                fingerprint(packCode, packVersion, code, all));
        boolean approve = scheme.get("approveWhen") instanceof List<?> aw && !aw.isEmpty();
        if (approve) {
            for (Object o : (List<?>) scheme.get("approveWhen")) {
                Map<?, ?> r = (Map<?, ?>) o;
                PolicyCondition.Outcome oc = PolicyCondition.evaluate(r, inputs);
                results.add(row("approveWhen", r, oc));
                if (oc.status() != PolicyCondition.Status.PASS) {
                    approve = false;
                    refer.add("APPROVE_CONDITION_NOT_MET: " + r.get("id") + " — " + oc.detail());
                }
            }
        } else {
            refer.add("NO_DECLINE_RULE_HELD: no decline rule held and the scheme states no approval conditions");
        }
        if (approve && scheme.get("approveCaps") instanceof Map<?, ?> caps) {
            // BDB week 3: after approveWhen passes, the approval caps. Over a cap is APPROVAL_CAP, an unstated fact
            // NOT_EVALUATED — both REFER. maxAuthority is the caller's check (the DoA tier, run dry). The caps add rule
            // rows only; the fingerprint is over the inputs, so a pack without caps keeps every fingerprint.
            approve = capHolds(results, refer, "maxAmount", "deal.amount",
                    deal == null ? null : deal.amount(), caps.get("maxAmount"), ccy) & approve;
            approve = capHolds(results, refer, "maxTenorMonths", "deal.tenorMonths",
                    inputs.get("deal.tenorMonths"), caps.get("maxTenorMonths"), "months") & approve;
            approve = capHolds(results, refer, "maxPd", "rating.pd", inputs.get("rating.pd"), caps.get("maxPd"), null)
                    & approve;
        }
        return new Result(approve ? Outcome.AUTO_APPROVE : Outcome.REFER, code, List.of(), List.of(),
                approve ? List.of() : refer, results, all, fingerprint(packCode, packVersion, code, all));
    }

    private static boolean capHolds(List<Map<String, Object>> results, List<String> refer, String cap, String fact,
                                    Object actual, Object limit, String unit) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("list", "approveCaps");
        m.put("id", cap);
        m.put("label", "Approval cap " + cap);
        m.put("fact", fact);
        String u = unit == null ? "" : " " + unit;
        boolean holds;
        if (!(limit instanceof Number lim)) {
            m.put("status", "NOT_EVALUATED");
            m.put("actual", null);
            m.put("detail", "the cap " + cap + " is not stated");
            refer.add("NOT_EVALUATED: approval cap " + cap + " is not stated");
            holds = false;
        } else if (!(actual instanceof Number a) || !Double.isFinite(a.doubleValue())) {
            m.put("status", "NOT_EVALUATED");
            m.put("actual", null);
            m.put("detail", fact + " is not stated, so the cap " + cap + " (" + plain(lim.doubleValue()) + u
                    + ") cannot be checked");
            refer.add("NOT_EVALUATED: approval cap " + cap + " — " + fact + " is not stated");
            holds = false;
        } else {
            holds = a.doubleValue() <= lim.doubleValue();
            m.put("status", holds ? "PASS" : "FAIL");
            m.put("actual", a);
            m.put("detail", fact + " " + plain(a.doubleValue()) + u + (holds ? " is within" : " is above")
                    + " the cap " + cap + " " + plain(lim.doubleValue()) + u);
            if (!holds) {
                refer.add(APPROVAL_CAP + " " + fact + " " + plain(a.doubleValue()) + u + " is above the approval cap "
                        + cap + " " + plain(lim.doubleValue()) + u + " — a person decides");
            }
        }
        results.add(m);
        return holds;
    }

    private static Result result(Outcome o, String scheme, List<String> refer, List<Map<String, Object>> results,
                                 Map<String, Object> all, String packCode, int packVersion) {
        return new Result(o, scheme, List.of(), List.of(), refer, results, all,
                fingerprint(packCode, packVersion, scheme, all));
    }

    private static Map<String, Object> row(String list, Map<?, ?> r, PolicyCondition.Outcome oc) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("list", list);
        m.put("id", String.valueOf(r.get("id")));
        m.put("label", r.get("label") == null ? null : String.valueOf(r.get("label")));
        m.put("fact", String.valueOf(r.get("fact")));
        m.put("status", oc.status().name());
        m.put("actual", oc.actual());
        m.put("detail", oc.detail());
        if (r.get("reasonCode") != null) m.put("reasonCode", String.valueOf(r.get("reasonCode")).trim().toUpperCase(Locale.ROOT));
        return m;
    }

    private static Map<String, Object> dealMap(DealSelector.Facts d) {
        Map<String, Object> m = new TreeMap<>();
        if (d == null) return m;
        if (d.jurisdiction() != null) m.put("jurisdiction", d.jurisdiction());
        if (d.segment() != null) m.put("segment", d.segment());
        if (d.scheme() != null) m.put("scheme", d.scheme());
        if (d.sector() != null) m.put("sector", d.sector());
        if (d.amount() != null) m.put("amount", d.amount());
        if (d.currency() != null) m.put("currency", d.currency());
        if (d.facilityTypes() != null && !d.facilityTypes().isEmpty()) {
            m.put("facilityTypes", d.facilityTypes().stream().sorted().toList());
        }
        return m;
    }

    @SuppressWarnings("unchecked")
    static String fingerprint(String packCode, int packVersion, String scheme, Map<String, Object> all) {
        Map<String, Object> flat = new TreeMap<>();
        flatten("", all, flat);
        flat.put("~scheme", scheme == null ? "-" : scheme);
        return EligibilityEvaluator.fingerprint(new EligibilityEvaluator.PolicyRecord(packCode, packVersion, null), flat);
    }

    @SuppressWarnings("unchecked")
    private static void flatten(String prefix, Object v, Map<String, Object> out) {
        if (v instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : new TreeMap<>((Map<String, Object>) m).entrySet()) {
                flatten(prefix.isEmpty() ? String.valueOf(e.getKey()) : prefix + "." + e.getKey(), e.getValue(), out);
            }
        } else {
            out.put(prefix, v instanceof List<?> l ? String.join(",", l.stream().map(String::valueOf).toList()) : v);
        }
    }

    private static String plain(double d) {
        return d == Math.rint(d) && Math.abs(d) < 1e15 ? String.valueOf((long) d) : String.valueOf(d);
    }
}
