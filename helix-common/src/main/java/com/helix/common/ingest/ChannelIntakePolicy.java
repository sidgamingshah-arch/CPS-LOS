package com.helix.common.ingest;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.model.Enums;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme I: one channel's intake policy, the {@code CHANNEL_INTAKE_POLICY/<CHANNEL>} master (maker-checker). ONE schema,
 * run by config-service's master gate at submit and at approval and again by every reader (origination's intake,
 * decision's channel decisions) on every read. CLOSED: an unknown key is refused.
 *
 * <ul>
 *   <li>{@code intakeEnabled} / {@code instantDecision}: plain true / false (absent = false);</li>
 *   <li>{@code principals[]}: the API clients that may act for the channel, each {@code apiclient.<clientId>} — a person,
 *       a {@code system.*} / {@code engine.*} name or a blank is refused (a {@code system.*} name can be claimed by any
 *       token-less caller on a PERMISSIVE gateway, so it is never a channel);</li>
 *   <li>{@code jurisdictions[]}: the jurisdictions an intake may name (empty = none);</li>
 *   <li>{@code requiredDocuments[]}: values of {@link Enums.DocumentType};</li>
 *   <li>{@code schemes[]}: the product scheme tags an intake may set (each 2-80 letters, digits, '_' or '-'). The scheme
 *       selects the governed automated scheme, the SCHEME-scoped kill switch, scoped DOA levels, eligibility and
 *       workflow / template variants, so an outside channel sets one only when the bank listed it here; absent or empty,
 *       the intake may not set a scheme and the bank tags it (review fix a-channelsecurity-5);</li>
 *   <li>{@code decisionLatencyBudgetMs}: an integer from 100 to 60000. Measured and stated on every channel decision,
 *       and a route is never interrupted to meet it; it also caps how long a ready request waits for its application's
 *       per-instance gate (the shorter of it and decision-service's {@code helix.decision.channel.gate-wait-ms}) before
 *       it is answered from the record or IN_REVIEW, recorded {@code BUSY} (H.7 review fixes);</li>
 *   <li>{@code maxDocuments}, {@code maxDocumentBytes}: positive integers;</li>
 *   <li>{@code illustrative}: true / false.</li>
 * </ul>
 * There is no owner key: a channel prospect's ownership moves only through the transfer handshake.
 */
public record ChannelIntakePolicy(String channel, boolean intakeEnabled, boolean instantDecision,
                                  List<String> principals, List<String> jurisdictions, List<String> requiredDocuments,
                                  List<String> schemes, int decisionLatencyBudgetMs, int maxDocuments,
                                  long maxDocumentBytes, boolean illustrative) {

    public static final String TYPE = "CHANNEL_INTAKE_POLICY";

    /** U3a: the bank's own application page, the FIRST-PARTY channel (a platform constant, not a regime value). */
    public static final String PORTAL = "PORTAL";

    /**
     * U3a: the portal's own principal. A SERVICE principal by name that no API client can ever hold (a client id has no
     * dot), so no token carries it; the validator pins it to {@link #PORTAL} and {@link #PORTAL} to it.
     */
    public static final String FIRST_PARTY_PRINCIPAL = "apiclient.portal.first-party";

    /**
     * U3a: true for the first-party channel code, after strip and case-insensitive, as {@link #admits} compares, so
     * no spelling of PORTAL ({@code portal}, {@code Portal}, {@code " portal "}) escapes a first-party guard.
     */
    public static boolean isFirstParty(String channel) {
        return channel != null && PORTAL.equalsIgnoreCase(channel.strip());
    }

    public static final Set<String> KEYS = Set.of("intakeEnabled", "instantDecision", "principals", "jurisdictions",
            "requiredDocuments", "schemes", "decisionLatencyBudgetMs", "maxDocuments", "maxDocumentBytes", "illustrative");

    /** A scheme tag's shape: the rule origination applies to every application's scheme. */
    public static final java.util.regex.Pattern SCHEME = java.util.regex.Pattern.compile("[A-Z0-9_\\-]{2,80}");

    public static final int MIN_BUDGET_MS = 100;
    public static final int MAX_BUDGET_MS = 60000;

    /** True when this principal may act for the channel (exact, case-insensitive). */
    public boolean admits(String principal) {
        if (principal == null) return false;
        String p = principal.strip().toLowerCase(Locale.ROOT);
        return principals.stream().anyMatch(x -> x.toLowerCase(Locale.ROOT).equals(p));
    }

    /** True when an intake may set this scheme tag: none at all, or one the policy lists (case-insensitive). */
    public boolean admitsScheme(String scheme) {
        if (scheme == null || scheme.isBlank()) return true;
        String s = scheme.strip().toUpperCase(Locale.ROOT);
        return schemes.contains(s);
    }

    /** True when an intake may name this jurisdiction. */
    public boolean inScope(String jurisdiction) {
        return canonicalJurisdiction(jurisdiction) != null;
    }

    /**
     * The policy's OWN spelling of this jurisdiction (matched case-insensitively), or null when the policy does not
     * admit it. Review fix (a-correctness-7): everything the intake writes (the prospect, the application) carries this
     * spelling, never the channel's, so the exact-match pack, master and workflow lookups find it.
     */
    public String canonicalJurisdiction(String jurisdiction) {
        if (jurisdiction == null || jurisdiction.isBlank()) return null;
        String j = jurisdiction.strip();
        return jurisdictions.stream().filter(x -> x.equalsIgnoreCase(j)).findFirst().orElse(null);
    }

    /**
     * The master gate's one line (config-service {@code MasterController.gate()}, at submit and at approval): a no-op for
     * any other master type, 400 naming every problem for an invalid {@code CHANNEL_INTAKE_POLICY}.
     */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) {
            throw com.helix.common.web.ApiException.badRequest(TYPE + " '" + recordKey + "': "
                    + com.helix.common.web.HumanText.list(p));
        }
    }

    /** The plain-language problems with a payload (empty = valid). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !recordKey.strip().matches("[A-Z0-9_]{2,40}")) {
            out.add("the record key must be the channel code (2-40 capital letters, digits or '_')");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : payload.keySet()) {
            if (!KEYS.contains(k)) {
                out.add("'" + k + "' is not a channel intake policy field (allowed: "
                        + String.join(", ", KEYS.stream().sorted().toList()) + ")");
            }
        }
        bool(payload, "intakeEnabled", out);
        bool(payload, "instantDecision", out);
        bool(payload, "illustrative", out);
        List<String> principals = strings(payload, "principals", out);
        boolean firstParty = recordKey != null && isFirstParty(recordKey);
        for (String p : principals) {
            String v = p == null ? "" : p.strip();
            if (v.isEmpty()) {
                out.add("a principal may not be blank");
            } else if (firstParty) {
                if (!FIRST_PARTY_PRINCIPAL.equals(v)) {
                    out.add("principal '" + v + "' may not act for PORTAL: the bank's own page acts only as "
                            + FIRST_PARTY_PRINCIPAL);
                }
            } else if (FIRST_PARTY_PRINCIPAL.equalsIgnoreCase(v)) {
                out.add("principal '" + v + "' is the portal's own principal; a channel's API client names its"
                        + " registered id");
            } else if (!v.toLowerCase(Locale.ROOT).startsWith("apiclient.") || v.length() <= "apiclient.".length()
                    || !v.matches("[A-Za-z0-9._~-]+")) {
                out.add("principal '" + v + "' is not a registered API client (apiclient.<clientId>): a channel acts only"
                        + " as an API client presenting its own token, never as a person or a system.* / engine.* name");
            } else if (PrincipalKind.byName(v) != PrincipalKind.SERVICE) {
                out.add("principal '" + v + "' is not a service principal");
            }
        }
        // Review fix (a-correctness-4): a null or blank element is refused here, never left for of() to trip over.
        for (String j : strings(payload, "jurisdictions", out)) {
            if (j == null || j.isBlank()) out.add("a jurisdiction may not be blank");
        }
        Set<String> types = new LinkedHashSet<>(Arrays.stream(Enums.DocumentType.values()).map(Enum::name).toList());
        for (String d : strings(payload, "requiredDocuments", out)) {
            if (d == null || !types.contains(d.strip().toUpperCase(Locale.ROOT))) {
                out.add("required document '" + d + "' is not a document type (one of " + String.join(", ", types) + ")");
            }
        }
        for (String sc : strings(payload, "schemes", out)) {
            if (sc == null || sc.isBlank()) {
                out.add("a scheme may not be blank");
            } else if (!SCHEME.matcher(sc.strip().toUpperCase(Locale.ROOT)).matches()) {
                out.add("scheme '" + sc + "' must be 2-80 letters, digits, '_' or '-'");
            }
        }
        if (firstParty) {
            // U3a: the first-party rules. Run at submit, at approval and on every read, like every other rule here.
            if (Boolean.TRUE.equals(payload.get("instantDecision"))) {
                out.add("PORTAL is the bank's own page: an instant decision is not offered");
            }
            if (principals.size() > 1) {
                out.add("PORTAL names at most one principal, " + FIRST_PARTY_PRINCIPAL);
            }
            if (Boolean.TRUE.equals(payload.get("intakeEnabled"))
                    && principals.stream().noneMatch(x -> x != null && FIRST_PARTY_PRINCIPAL.equals(x.strip()))) {
                out.add("PORTAL may be enabled only when it names its own principal, " + FIRST_PARTY_PRINCIPAL);
            }
            if (!strings(payload, "schemes", new ArrayList<>()).isEmpty()) {
                out.add("PORTAL is the bank's own page: no scheme tag is taken");
            }
        }
        Long budget = integer(payload, "decisionLatencyBudgetMs", out);
        if (budget != null && (budget < MIN_BUDGET_MS || budget > MAX_BUDGET_MS)) {
            out.add("decisionLatencyBudgetMs must be from " + MIN_BUDGET_MS + " to " + MAX_BUDGET_MS + " (is " + budget + ")");
        }
        Long docs = integer(payload, "maxDocuments", out);
        if (docs != null && docs <= 0) out.add("maxDocuments must be positive");
        if (docs != null && docs > 50) out.add("maxDocuments must be at most 50");
        Long bytes = integer(payload, "maxDocumentBytes", out);
        if (bytes != null && bytes <= 0) out.add("maxDocumentBytes must be positive");
        for (String required : List.of("decisionLatencyBudgetMs", "maxDocuments", "maxDocumentBytes")) {
            if (payload.get(required) == null) out.add(required + " is required");   // absent or null alike
        }
        return out;
    }

    /** Parses a payload that {@link #problems} found valid; {@link IllegalArgumentException} otherwise. */
    public static ChannelIntakePolicy of(String recordKey, Map<String, Object> payload) {
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) throw new IllegalArgumentException(String.join("; ", p));
        List<String> ignored = new ArrayList<>();
        return new ChannelIntakePolicy(recordKey.strip(),
                Boolean.TRUE.equals(payload.get("intakeEnabled")),
                Boolean.TRUE.equals(payload.get("instantDecision")),
                strings(payload, "principals", ignored).stream().map(String::strip).toList(),
                strings(payload, "jurisdictions", ignored).stream().map(String::strip).toList(),
                strings(payload, "requiredDocuments", ignored).stream().map(s -> s.strip().toUpperCase(Locale.ROOT)).toList(),
                strings(payload, "schemes", ignored).stream().map(s -> s.strip().toUpperCase(Locale.ROOT)).toList(),
                integer(payload, "decisionLatencyBudgetMs", ignored).intValue(),
                integer(payload, "maxDocuments", ignored).intValue(),
                integer(payload, "maxDocumentBytes", ignored),
                Boolean.TRUE.equals(payload.get("illustrative")));
    }

    private static void bool(Map<String, Object> p, String key, List<String> out) {
        Object v = p.get(key);
        if (v != null && !(v instanceof Boolean)) out.add(key + " must be true or false");
    }

    private static List<String> strings(Map<String, Object> p, String key, List<String> out) {
        Object v = p.get(key);
        if (v == null) return List.of();
        if (!(v instanceof List<?> l)) {
            out.add(key + " must be a list");
            return List.of();
        }
        List<String> r = new ArrayList<>();
        for (Object o : l) {
            if (o != null && !(o instanceof String)) {
                out.add(key + " must hold only text values");
                continue;
            }
            r.add((String) o);
        }
        return r;
    }

    private static Long integer(Map<String, Object> p, String key, List<String> out) {
        Object v = p.get(key);
        if (v == null) return null;
        if (v instanceof Integer || v instanceof Long || v instanceof Short) return ((Number) v).longValue();
        if (v instanceof Number n && n.doubleValue() == Math.rint(n.doubleValue()) && !Double.isInfinite(n.doubleValue())) {
            return n.longValue();
        }
        out.add(key + " must be a whole number");
        return null;
    }
}
