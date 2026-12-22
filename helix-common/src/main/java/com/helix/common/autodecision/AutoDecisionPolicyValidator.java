package com.helix.common.autodecision;

import com.helix.common.policy.DealSelector;
import com.helix.common.policy.PolicyCondition;
import com.helix.common.taxonomy.StandardRatios;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The AUTO_DECISION_POLICY rule pack (BDB H.2): dual-signed like every rule pack (policy approver
 * + model-risk, neither the author, both persons). One validator, run by config-service at draft
 * (400) and sign-off (409) and by decision-service before it acts on a pack.
 *
 * <pre>{
 *   "mode": "OFF" | "SHADOW" | "DECLINE_ONLY",      // APPROVE_AND_DECLINE is refused (owner, week 1)
 *   "qaSampleRate": 0.10,  "appealWindowDays": 15,
 *   "overrideWindowDays": 15,                          // H.4, optional (absent = 15): how long a person may override
 *   "illustrative": true,
 *   "schemes": [{
 *     "code": "SME_FAST_TRACK", "label": "…",
 *     "scope": { "segments": ["SME"], "facilityTypes": ["TERM_LOAN"] },     // DealSelector
 *     "currency": "INR", "maxAmount": 5000000,                              // the scheme's cap, one currency
 *     "requiredEvidence": ["spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear"],
 *     "declineWhen":  [{ "id": "PD", "label": "…", "fact": "rating.pd", "op": "GT", "value": 0.05,
 *                        "reasonCode": "DR_PD_ABOVE_APPETITE" }],
 *     "approveWhen":  [ …conditions… ]   // SHADOW reports a would-be approval; never acted on this week
 *   }]
 * }</pre>
 *
 * <p>The inputs are a CLOSED vocabulary of figures and facts of record (a confirmed rating, the
 * price of record, a confirmed spread's ratios, KYC / screening state, EWS, exposure norms,
 * eligibility). Every advisory source — RAG, macro overlays, AI CAM, commentary, Credit Intel,
 * Auto-scoring suggestions, unconfirmed extractions, bureau-only data — is refused by name.</p>
 */
public final class AutoDecisionPolicyValidator {

    public static final String TYPE = "AUTO_DECISION_POLICY";
    /**
     * RETIRED (BDB H.5): the week-1 maker-checker suspension register. Absorbed into {@link #CONTROL_TYPE} — its ACTIVE
     * records were copied into AUTO_DECISION_CONTROL by config-service migration V2.160 and the type is refused at submit.
     * Kept only so the refusal can name it.
     */
    public static final String SUSPENSION_TYPE = "AUTO_DECISION_SUSPENSION";
    /**
     * The automated-decision kill switch (BDB H.5): ONE record per scope ({@code ALL}, {@code PACK:<code>},
     * {@code SCHEME:<scheme>} or {@code SCHEME:<scheme>@<pack>}), payload
     * {@code {scope: ALL|PACK|SCHEME, packCode?, schemeCode?, suspended: true|false, reason}}. Written only through
     * decision-service's kill-switch endpoints: suspension is one person (CRO / Head of Credit), resumption is
     * maker-checker. The ONE source of truth for "is this automated lane suspended".
     */
    public static final String CONTROL_TYPE = "AUTO_DECISION_CONTROL";
    public static final Set<String> CONTROL_SCOPES = Set.of("ALL", "PACK", "SCHEME");

    /** The automated outcomes QA may sample (H.5). AUTO_APPROVE is accepted now so the field is ready for approvals. */
    public static final Set<String> QA_OUTCOMES = Set.of("AUTO_DECLINE", "AUTO_APPROVE");
    /** The sampled outcome set when a pack states none: the only automated outcome that exists this week. */
    public static final List<String> DEFAULT_QA_OUTCOMES = List.of("AUTO_DECLINE");

    /** The drift-threshold keys (H.5), each optional: ratios in [0, 1] and positive whole counts. */
    public static final Set<String> DRIFT_RATIO_KEYS = Set.of("expectedDeclineRate", "maxDeclineRateDeviation",
            "maxReferRate", "maxQaFlagRate");
    public static final Set<String> DRIFT_COUNT_KEYS = Set.of("windowDays", "minVolume", "minQaReviews");

    public static final Set<String> MODES = Set.of("OFF", "SHADOW", "DECLINE_ONLY");
    public static final String REFUSED_MODE = "APPROVE_AND_DECLINE";

    /** Evidence a scheme may require; spreadConfirmed is mandatory (no bureau-only decisions). */
    public static final List<String> EVIDENCE = List.of(
            "spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear", "pricingOfRecord",
            "eligibilityPassed", "noOpenEws", "noNormBreach");
    public static final String MANDATORY_EVIDENCE = "spreadConfirmed";

    /** The closed input vocabulary. */
    public static final Map<String, PolicyCondition.Kind> FACTS;

    /** Prefixes / names of advisory sources, refused with a named reason. */
    public static final List<String> ADVISORY_PREFIXES = List.of(
            "rag", "macro", "aicam", "ai_cam", "commentary", "creditintel", "credit_intel", "copilot",
            "autoscoring", "auto_scoring", "suggestion", "extraction", "docintel", "doc_intel", "finextract",
            "bureau", "llm", "ai");

    static {
        Map<String, PolicyCondition.Kind> f = new LinkedHashMap<>();
        f.put("rating.grade", PolicyCondition.Kind.TEXT);
        f.put("rating.pd", PolicyCondition.Kind.NUMBER);
        f.put("rating.confirmed", PolicyCondition.Kind.BOOLEAN);
        f.put("rating.overridden", PolicyCondition.Kind.BOOLEAN);
        f.put("pricing.raroc", PolicyCondition.Kind.NUMBER);
        f.put("pricing.belowHurdle", PolicyCondition.Kind.BOOLEAN);
        f.put("deal.amount", PolicyCondition.Kind.NUMBER);
        f.put("deal.tenorMonths", PolicyCondition.Kind.NUMBER);
        f.put("deal.segment", PolicyCondition.Kind.TEXT);
        f.put("deal.sector", PolicyCondition.Kind.TEXT);
        f.put("deal.facilityType", PolicyCondition.Kind.TEXT);
        f.put("deal.collateralCover", PolicyCondition.Kind.NUMBER);
        f.put("deal.deviationCount", PolicyCondition.Kind.NUMBER);
        f.put("spreadConfirmed", PolicyCondition.Kind.BOOLEAN);
        f.put("kycVerified", PolicyCondition.Kind.BOOLEAN);
        f.put("screeningClear", PolicyCondition.Kind.BOOLEAN);
        f.put("ews.openSignals", PolicyCondition.Kind.NUMBER);
        f.put("norms.breached", PolicyCondition.Kind.BOOLEAN);
        f.put("eligibility.outcome", PolicyCondition.Kind.TEXT);
        for (String k : StandardRatios.KEYS) f.put("ratio." + k, PolicyCondition.Kind.NUMBER);
        FACTS = Collections.unmodifiableMap(f);
    }

    private AutoDecisionPolicyValidator() {
    }

    /** BDB H.4: the window (days) a pack field states for an override / appeal when it states none. */
    public static final int DEFAULT_WINDOW_DAYS = 15;

    /**
     * BDB H.4: a window field of a pack payload ({@code appealWindowDays} / {@code overrideWindowDays}) in whole days,
     * {@link #DEFAULT_WINDOW_DAYS} when the payload states none or a value that is not a whole positive number.
     */
    public static int windowDays(Map<String, Object> payload, String key) {
        Object v = payload == null ? null : payload.get(key);
        if (v instanceof Number n && n.doubleValue() >= 1 && n.doubleValue() == Math.rint(n.doubleValue())) {
            return n.intValue();
        }
        return DEFAULT_WINDOW_DAYS;
    }

    /**
     * BDB H.6: true when the payload's mode decides anything (above SHADOW: DECLINE_ONLY, or the refused
     * APPROVE_AND_DECLINE). Such a version needs the model-risk signer's impact-preview acknowledgement before it can
     * activate.
     */
    public static boolean decidesAnything(Map<String, Object> payload) {
        String mode = payload == null || payload.get("mode") == null ? ""
                : String.valueOf(payload.get("mode")).trim().toUpperCase(Locale.ROOT);
        return "DECLINE_ONLY".equals(mode) || REFUSED_MODE.equals(mode);
    }

    public static boolean isAutoDecisionPolicy(String type) {
        return TYPE.equals(type);
    }

    /** Problems of a pack payload (empty = valid). {@code declineCodes} null = codes not checked. */
    public static List<String> problems(Map<String, Object> payload, Collection<String> declineCodes) {
        List<String> out = new ArrayList<>();
        if (payload == null) {
            out.add("payload is required");
            return out;
        }
        String mode = payload.get("mode") == null ? "" : String.valueOf(payload.get("mode")).trim().toUpperCase(Locale.ROOT);
        if (REFUSED_MODE.equals(mode)) {
            out.add("mode APPROVE_AND_DECLINE is refused: automated approvals are not enabled (owner decision); "
                    + "use OFF, SHADOW or DECLINE_ONLY");
        } else if (!MODES.contains(mode)) {
            out.add("mode must be one of OFF, SHADOW, DECLINE_ONLY");
        }
        Object qa = payload.get("qaSampleRate");
        if (!(qa instanceof Number n) || n.doubleValue() < 0 || n.doubleValue() > 1) {
            out.add("qaSampleRate must be a ratio between 0 and 1");
        }
        Object aw = payload.get("appealWindowDays");
        if (!(aw instanceof Number n2) || n2.doubleValue() < 1 || n2.doubleValue() != Math.rint(n2.doubleValue())) {
            out.add("appealWindowDays must be a whole number of days, at least 1");
        }
        // BDB H.4: the override window is optional (absent = DEFAULT_WINDOW_DAYS); when stated, whole days, at least 1.
        Object ow = payload.get("overrideWindowDays");
        if (ow != null && (!(ow instanceof Number n3) || n3.doubleValue() < 1
                || n3.doubleValue() != Math.rint(n3.doubleValue()) || n3.doubleValue() > 3650)) {
            out.add("overrideWindowDays must be a whole number of days, at least 1 (absent = "
                    + DEFAULT_WINDOW_DAYS + ")");
        }
        qaOutcomeProblems(payload.get("qaSampleOutcomes"), "qaSampleOutcomes", out);
        out.addAll(driftProblems(payload.get("driftThresholds"), "driftThresholds"));
        if (!(payload.get("schemes") instanceof List<?> schemes) || schemes.isEmpty()) {
            out.add("schemes must be a non-empty list");
            return out;
        }
        Set<String> codes = declineCodes == null ? null : upper(declineCodes);
        Set<String> seen = new HashSet<>();
        for (int i = 0; i < schemes.size(); i++) {
            String path = "schemes[" + i + "]";
            if (!(schemes.get(i) instanceof Map<?, ?> s)) {
                out.add(path + " must be an object");
                continue;
            }
            String code = s.get("code") == null ? "" : String.valueOf(s.get("code")).trim();
            if (!code.matches("[A-Z0-9_\\-]{2,80}")) out.add(path + ".code is required (A-Z, 0-9, _ or -)");
            else if (!seen.add(code)) out.add(path + ".code '" + code + "' is repeated");
            if (s.get("label") == null || String.valueOf(s.get("label")).isBlank()) out.add(path + ".label is required");
            out.addAll(DealSelector.problems(s.get("scope"), path + ".scope"));
            Object ccy = s.get("currency");
            if (ccy == null || !String.valueOf(ccy).trim().matches("[A-Z]{3}")) {
                out.add(path + ".currency is required (ISO code; the cap is never converted)");
            }
            if (!(s.get("maxAmount") instanceof Number m) || m.doubleValue() <= 0) {
                out.add(path + ".maxAmount must be a positive number (the scheme's cap)");
            }
            Set<String> evidence = new HashSet<>();
            if (s.get("requiredEvidence") instanceof List<?> ev) {
                for (Object e : ev) {
                    String k = String.valueOf(e).trim();
                    advisory(k).ifPresent(a -> out.add(path + ".requiredEvidence '" + k + "' is an advisory source (" + a + ") and cannot decide"));
                    if (!EVIDENCE.contains(k)) out.add(path + ".requiredEvidence '" + k + "' is not one of " + String.join(", ", EVIDENCE));
                    evidence.add(k);
                }
            } else {
                out.add(path + ".requiredEvidence must be a list");
            }
            if (!evidence.contains(MANDATORY_EVIDENCE)) {
                out.add(path + ".requiredEvidence must include spreadConfirmed (no bureau-only decisions)");
            }
            if (s.containsKey("bureauOnlyCap")) {
                out.add(path + ".bureauOnlyCap is refused: bureau-only decisions are not allowed (owner decision)");
            }
            out.addAll(driftProblems(s.get("driftThresholds"), path + ".driftThresholds"));
            conditions(s.get("declineWhen"), path + ".declineWhen", true, codes, out);
            if (s.containsKey("approveWhen")) conditions(s.get("approveWhen"), path + ".approveWhen", false, codes, out);
        }
        return out;
    }

    private static void conditions(Object raw, String path, boolean decline, Set<String> codes, List<String> out) {
        if (!(raw instanceof List<?> list) || (decline && list.isEmpty())) {
            out.add(path + " must be a " + (decline ? "non-empty " : "") + "list");
            return;
        }
        Set<String> ids = new HashSet<>();
        for (int i = 0; i < list.size(); i++) {
            String p = path + "[" + i + "]";
            if (!(list.get(i) instanceof Map<?, ?> r)) {
                out.add(p + " must be an object");
                continue;
            }
            String id = r.get("id") == null ? "" : String.valueOf(r.get("id")).trim();
            if (!id.matches("[A-Za-z0-9_\\-]{1,60}")) out.add(p + ".id is required");
            else if (!ids.add(id.toUpperCase(Locale.ROOT))) out.add(p + ".id '" + id + "' is repeated");
            String fact = r.get("fact") == null ? "" : String.valueOf(r.get("fact")).trim();
            var adv = advisory(fact);
            if (adv.isPresent()) {
                out.add(p + ".fact '" + fact + "' is an advisory source (" + adv.get() + ") and can never decide");
                continue;
            }
            out.addAll(PolicyCondition.problems(r, p, FACTS));
            if (decline) {
                Object rc = r.get("reasonCode");
                if (rc == null || String.valueOf(rc).isBlank()) {
                    out.add(p + ".reasonCode is required (a DECLINE_REASON code)");
                } else if (codes != null && !codes.contains(String.valueOf(rc).trim().toUpperCase(Locale.ROOT))) {
                    out.add(p + ".reasonCode '" + rc + "' is not an active DECLINE_REASON");
                }
            }
        }
    }

    /** The advisory-source name a fact matches, if any (case-insensitive on its first segment). */
    public static java.util.Optional<String> advisory(String fact) {
        if (fact == null || fact.isBlank()) return java.util.Optional.empty();
        String head = fact.trim().toLowerCase(Locale.ROOT).split("[.\\[]", 2)[0];
        for (String a : ADVISORY_PREFIXES) {
            if (head.equals(a) || head.startsWith(a + "_") || (a.length() > 3 && head.startsWith(a))) {
                return java.util.Optional.of(a);
            }
        }
        return java.util.Optional.empty();
    }

    /** Problems of an AUTO_DECISION_SUSPENSION master payload. */
    public static List<String> suspensionProblems(Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (payload == null) {
            out.add("payload is required");
            return out;
        }
        if (!(payload.get("suspended") instanceof Boolean)) out.add("suspended must be true or false");
        Object reason = payload.get("reason");
        if (reason == null || String.valueOf(reason).trim().length() < 5) out.add("reason is required");
        Object pack = payload.get("packCode");
        if (pack == null || String.valueOf(pack).isBlank()) out.add("packCode is required");
        return out;
    }

    /**
     * Problems of a pack's (or a scheme's) optional {@code driftThresholds} (H.5): an object whose keys are the known
     * ones, ratios in [0, 1], counts whole and at least 1. Absent = no drift is assessed for it (NOT_ASSESSED), never
     * a built-in threshold.
     */
    public static List<String> driftProblems(Object raw, String path) {
        List<String> out = new ArrayList<>();
        if (raw == null) return out;
        if (!(raw instanceof Map<?, ?> m)) {
            out.add(path + " must be an object");
            return out;
        }
        for (Map.Entry<?, ?> e : m.entrySet()) {
            String k = String.valueOf(e.getKey());
            Object v = e.getValue();
            if (DRIFT_RATIO_KEYS.contains(k)) {
                if (!(v instanceof Number n) || !Double.isFinite(n.doubleValue()) || n.doubleValue() < 0
                        || n.doubleValue() > 1) {
                    out.add(path + "." + k + " must be a ratio between 0 and 1");
                }
            } else if (DRIFT_COUNT_KEYS.contains(k)) {
                if (!(v instanceof Number n) || n.doubleValue() < 1 || n.doubleValue() != Math.rint(n.doubleValue())) {
                    out.add(path + "." + k + " must be a whole number, at least 1");
                }
            } else if (!"description".equals(k)) {
                out.add(path + "." + k + " is not a drift threshold (known: "
                        + String.join(", ", new java.util.TreeSet<>(union(DRIFT_RATIO_KEYS, DRIFT_COUNT_KEYS))) + ")");
            }
        }
        if (m.containsKey("expectedDeclineRate") != m.containsKey("maxDeclineRateDeviation")) {
            out.add(path + ": expectedDeclineRate and maxDeclineRateDeviation are stated together or not at all");
        }
        return out;
    }

    private static void qaOutcomeProblems(Object raw, String path, List<String> out) {
        if (raw == null) return;
        if (!(raw instanceof List<?> list) || list.isEmpty()) {
            out.add(path + " must be a non-empty list of " + String.join(", ", new java.util.TreeSet<>(QA_OUTCOMES)));
            return;
        }
        for (Object o : list) {
            String v = String.valueOf(o).trim().toUpperCase(Locale.ROOT);
            if (!QA_OUTCOMES.contains(v)) {
                out.add(path + " '" + o + "' is not one of " + String.join(", ", new java.util.TreeSet<>(QA_OUTCOMES)));
            }
        }
    }

    /** The outcomes a pack samples for QA (its {@code qaSampleOutcomes}, else {@link #DEFAULT_QA_OUTCOMES}). */
    public static List<String> qaOutcomes(Map<String, Object> payload) {
        if (payload != null && payload.get("qaSampleOutcomes") instanceof List<?> list && !list.isEmpty()) {
            List<String> out = new ArrayList<>();
            for (Object o : list) out.add(String.valueOf(o).trim().toUpperCase(Locale.ROOT));
            return out;
        }
        return DEFAULT_QA_OUTCOMES;
    }

    /**
     * Problems of an AUTO_DECISION_CONTROL payload (H.5). {@code recordKey} must be the scope's own key, so one scope
     * has exactly one version line.
     */
    public static List<String> controlProblems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (payload == null) {
            out.add("payload is required");
            return out;
        }
        String scope = payload.get("scope") == null ? "" : String.valueOf(payload.get("scope")).trim().toUpperCase(Locale.ROOT);
        if (!CONTROL_SCOPES.contains(scope)) out.add("scope must be one of ALL, PACK, SCHEME");
        if (!(payload.get("suspended") instanceof Boolean)) out.add("suspended must be true or false");
        Object reason = payload.get("reason");
        if (reason == null || String.valueOf(reason).trim().length() < 10) {
            out.add("reason is required (at least 10 characters)");
        }
        String pack = blankToNull(payload.get("packCode"));
        String scheme = blankToNull(payload.get("schemeCode"));
        if ("PACK".equals(scope) && pack == null) out.add("packCode is required for scope PACK");
        if ("SCHEME".equals(scope) && scheme == null) out.add("schemeCode is required for scope SCHEME");
        if ("ALL".equals(scope) && (pack != null || scheme != null)) {
            out.add("scope ALL names no pack and no scheme");
        }
        if ("PACK".equals(scope) && scheme != null) out.add("scope PACK names no scheme (use scope SCHEME)");
        if (out.isEmpty()) {
            String expected = controlKey(scope, pack, scheme);
            if (recordKey != null && !expected.equals(recordKey)) {
                out.add("the record key for this scope is '" + expected + "', not '" + recordKey + "'");
            }
        }
        return out;
    }

    /** The one record key of a control scope: ALL, PACK:&lt;code&gt;, SCHEME:&lt;scheme&gt; or SCHEME:&lt;scheme&gt;@&lt;pack&gt;. */
    public static String controlKey(String scope, String packCode, String schemeCode) {
        String sc = scope == null ? "" : scope.trim().toUpperCase(Locale.ROOT);
        return switch (sc) {
            case "ALL" -> "ALL";
            case "PACK" -> "PACK:" + packCode.trim();
            case "SCHEME" -> "SCHEME:" + schemeCode.trim() + (packCode == null || packCode.isBlank() ? "" : "@" + packCode.trim());
            default -> throw new IllegalArgumentException("scope must be one of ALL, PACK, SCHEME");
        };
    }

    /**
     * Whether an ACTIVE control payload suspends the evaluation of {@code packCode} / {@code schemeCode}: suspended
     * true and the scope covers it (ALL; PACK naming the pack; SCHEME naming the scheme, and the pack when it names one).
     */
    public static boolean controlCovers(Map<String, Object> payload, String packCode, String schemeCode) {
        if (payload == null || !Boolean.TRUE.equals(payload.get("suspended"))) return false;
        String scope = payload.get("scope") == null ? "" : String.valueOf(payload.get("scope")).trim().toUpperCase(Locale.ROOT);
        String pack = blankToNull(payload.get("packCode"));
        String scheme = blankToNull(payload.get("schemeCode"));
        return switch (scope) {
            case "ALL" -> true;
            case "PACK" -> pack != null && pack.equals(packCode);
            case "SCHEME" -> scheme != null && scheme.equals(schemeCode) && (pack == null || pack.equals(packCode));
            default -> true;   // an unreadable scope is read as suspending (fail safe)
        };
    }

    private static String blankToNull(Object o) {
        return o == null || String.valueOf(o).isBlank() ? null : String.valueOf(o).trim();
    }

    private static Set<String> union(Set<String> a, Set<String> b) {
        Set<String> out = new HashSet<>(a);
        out.addAll(b);
        return out;
    }

    private static Set<String> upper(Collection<String> in) {
        Set<String> out = new HashSet<>();
        for (String s : in) if (s != null) out.add(s.trim().toUpperCase(Locale.ROOT));
        return out;
    }
}
