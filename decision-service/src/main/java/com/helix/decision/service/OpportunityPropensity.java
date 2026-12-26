package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.policy.OpportunityScoringPolicy;
import com.helix.common.web.HumanText;
import com.helix.decision.client.IntelReadClient.Read;
import com.helix.decision.entity.OpportunityAction;

import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * The optional {@code PROPENSITY} factor of {@code OPPORTUNITY_SCORING} (U5 lane f), as a pure function of the
 * policy's factor record, origination's applications read and decision's own opportunity actions. Deterministic, no
 * Spring, no model, no write.
 *
 * <ul>
 *   <li><b>REPEAT_BORROWING</b>: sanctioned applications (APPROVED, CONDITIONALLY_APPROVED, DISBURSED) created in the
 *       lookback; signal {@code min(1, sanctioned ÷ fullAtApplications)}. An unreadable origination is NOT_STATED with
 *       its reason, never a 0.</li>
 *   <li><b>APPROACH_RESPONSE</b>: verified conversions ÷ approaches (TAKEN actions in the lookback; a DISMISSED row is
 *       not an approach). Fewer than {@code minApproaches} is NOT_STATED.</li>
 * </ul>
 * <p>The factor's signal is {@code Σ share × signal} over the STATED components: an unstated one contributes 0 and the
 * shares are never renormalised, so a missing read can only lower the signal. Nothing here learns: the shares and
 * thresholds are the policy's, re-read on every call.</p>
 */
final class OpportunityPropensity {

    static final String READ = "READ";
    static final String NOT_STATED = "NOT_STATED";
    static final List<String> COUNTED_STATUSES = List.of("APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED");
    static final String ACTIONS_SOURCE = "/decision/api/opportunities/actions";

    private OpportunityPropensity() {
    }

    /** The evaluated factor: its signal over the stated components, status, source, facts and reason. */
    record Result(String label, double signal, String status, String source, Map<String, Object> facts, String reason) {
    }

    @SuppressWarnings("unchecked")
    static Result evaluate(Map<String, Object> cfg, Read apps, List<OpportunityAction> rows, Instant now) {
        int months = (int) num(cfg.get("lookbackMonths"), 24);
        Instant from = now.atZone(ZoneOffset.UTC).minusMonths(months).toInstant();
        Map<String, Object> comps = cfg.get("components") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        List<Map<String, Object>> out = new ArrayList<>();
        List<String> names = new ArrayList<>();
        List<String> sources = new ArrayList<>();
        List<String> reasons = new ArrayList<>();
        double signal = 0;
        boolean anyStated = false;
        for (String c : OpportunityScoringPolicy.PROPENSITY_COMPONENTS) {
            if (!(comps.get(c) instanceof Map<?, ?> raw)) continue;
            Map<String, Object> one = (Map<String, Object>) raw;
            double share = num(one.get("share"), 0);
            Map<String, Object> r = OpportunityScoringPolicy.REPEAT_BORROWING.equals(c)
                    ? repeatBorrowing(apps, (int) num(one.get("fullAtApplications"), 1), from)
                    : approachResponse(rows, (int) num(one.get("minApproaches"), 1), months, from);
            Map<String, Object> view = new LinkedHashMap<>();
            view.put("component", c);
            view.put("share", share);
            view.putAll(r);
            out.add(view);
            names.add(c.equals(OpportunityScoringPolicy.REPEAT_BORROWING) ? "repeat borrowing" : "approach response");
            sources.add(String.valueOf(r.get("source")));
            if (READ.equals(r.get("status"))) {
                anyStated = true;
                signal += share * (Double) r.get("signal");
            } else {
                reasons.add(c + ": " + r.get("reason"));
            }
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("components", out);
        facts.put("lookbackMonths", months);
        String label = "Propensity (" + String.join(", ", names) + "; last " + months + " months)";
        return new Result(label, anyStated ? signal : 0, anyStated ? READ : NOT_STATED, String.join("; ", sources), facts,
                anyStated ? null : HumanText.list(reasons));
    }

    /** Sanctioned applications origination holds for the obligor in the lookback. */
    private static Map<String, Object> repeatBorrowing(Read apps, int full, Instant from) {
        Map<String, Object> r = new LinkedHashMap<>();
        if (apps == null || !apps.ok() || apps.body() == null || !apps.body().isArray()) {
            r.put("status", NOT_STATED);
            r.put("signal", 0.0);
            r.put("facts", Map.of());
            String why = apps == null ? "origination's applications were not read"
                    : !apps.ok() ? (apps.reason() == null ? "origination's applications could not be read" : apps.reason())
                    : "origination answered something other than a list of applications";
            r.put("reason", why);
            r.put("source", apps == null ? "/origination/api/applications/by-counterparty" : apps.source());
            return r;
        }
        int inLookback = 0, sanctioned = 0, undated = 0;
        Map<String, Integer> byStatus = new TreeMap<>();
        for (JsonNode a : apps.body()) {
            Instant created = parse(a.hasNonNull("createdAt") ? a.get("createdAt").asText() : null);
            if (created == null) {
                undated++;
                continue;
            }
            if (created.isBefore(from)) continue;
            inLookback++;
            String st = a.hasNonNull("status") ? a.get("status").asText().toUpperCase(Locale.ROOT) : "NOT_STATED";
            byStatus.merge(st, 1, Integer::sum);
            if (COUNTED_STATUSES.contains(st)) sanctioned++;
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("applicationsInLookback", inLookback);
        facts.put("sanctionedInLookback", sanctioned);
        facts.put("byStatus", byStatus);
        facts.put("undated", undated);
        facts.put("countedStatuses", COUNTED_STATUSES);
        facts.put("lookbackFrom", from.toString());
        r.put("status", READ);
        r.put("signal", round3(Math.min(1.0, sanctioned / (double) full)));
        r.put("facts", facts);
        r.put("source", apps.source());
        return r;
    }

    /** Verified conversions ÷ approaches (TAKEN) recorded on decision's own opportunity actions in the lookback. */
    private static Map<String, Object> approachResponse(List<OpportunityAction> rows, int min, int months, Instant from) {
        int approaches = 0, converted = 0, dismissed = 0;
        for (OpportunityAction a : rows == null ? List.<OpportunityAction>of() : rows) {
            if (a.getActedAt() == null || a.getActedAt().isBefore(from)) continue;
            if ("TAKEN".equals(a.getAction())) {
                approaches++;
                if ("CONVERTED".equals(a.getStatus())) converted++;
            } else if ("DISMISSED".equals(a.getAction())) {
                dismissed++;
            }
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("approaches", approaches);
        facts.put("converted", converted);
        facts.put("dismissedNotCounted", dismissed);
        facts.put("minApproaches", min);
        facts.put("lookbackFrom", from.toString());
        Map<String, Object> r = new LinkedHashMap<>();
        if (approaches < min) {
            r.put("status", NOT_STATED);
            r.put("signal", 0.0);
            r.put("facts", facts);
            r.put("reason", "fewer than " + min + " approaches recorded in the last " + months + " months (" + approaches + ")");
        } else {
            r.put("status", READ);
            r.put("signal", round3(converted / (double) approaches));
            r.put("facts", facts);
        }
        r.put("source", ACTIONS_SOURCE);
        return r;
    }

    /**
     * An application's {@code createdAt}: the same rule as {@code OpportunityService.parse} (which stays private) —
     * {@code Instant.parse}, else a {@code LocalDateTime} at UTC, else null.
     */
    static Instant parse(String s) {
        if (s == null) return null;
        try {
            return Instant.parse(s);
        } catch (Exception e) {
            try {
                return java.time.LocalDateTime.parse(s).toInstant(ZoneOffset.UTC);
            } catch (Exception e2) {
                return null;
            }
        }
    }

    private static double num(Object v, double dflt) {
        Double d = OpportunityScoringPolicy.number(v);
        return d == null ? dflt : d;
    }

    private static double round3(double d) {
        return Math.round(d * 1000.0) / 1000.0;
    }
}
