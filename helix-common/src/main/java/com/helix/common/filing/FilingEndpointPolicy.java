package com.helix.common.filing;

import com.helix.common.llm.LlmEgressPolicy;

import java.net.URI;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import static com.helix.common.filing.FilingRules.intOf;
import static com.helix.common.filing.FilingRules.text;

/**
 * U4 lane a: one charge registry endpoint, the {@code FILING_ENDPOINT/<CODE>} master (maker-checker). ONE schema, run
 * by config-service's master gate at submit, bulk and approval, and again by decision-service's charge filing outbox on
 * every read: a record that fails it HOLDS every filing it would carry, never sends one. CLOSED: an unknown key is
 * refused. ONE global record per code, scoped by {@code jurisdictions}: a record carrying a jurisdiction is refused by
 * the reader ({@code RECORD_AMBIGUOUS}) and by {@link #requireGlobal}.
 *
 * <ul>
 *   <li>the record key: {@code [A-Z0-9_]{1,40}};</li>
 *   <li>{@code endpoint}: https, or http only to a loopback host; no user name, password, query, fragment or trailing
 *       dot; {@code host}: exactly the endpoint's host, in lower case (the FILING egress channel is checked on it);</li>
 *   <li>{@code registryKind}: {@code SECURITY_INTEREST_REGISTRY} | {@code COMPANIES_REGISTRY};</li>
 *   <li>{@code jurisdictions}: a non-empty list of jurisdiction codes the endpoint files for, no duplicates;</li>
 *   <li>{@code filingKinds}: a non-empty subset of {@link FilingRules#BUILT_KINDS} ({@code CREATION}); a modification or
 *       satisfaction filing is {@code FILING_KIND_NOT_BUILT};</li>
 *   <li>{@code enabled} (boolean); {@code ackMode} {@code SYNC} only ({@code ASYNC} is
 *       {@code FILING_ACK_MODE_NOT_BUILT} until an acknowledgement door exists);</li>
 *   <li>{@code timeoutMs} (500-30000), {@code maxAttempts} (1-50), {@code backoffBaseSeconds} (5-3600; doubling per
 *       attempt, capped at {@link #MAX_BACKOFF_SECONDS});</li>
 *   <li>{@code filerReference} (optional, at most 80 plain characters: the bank's own filer identifier at that
 *       registry, not a secret); {@code purpose} and {@code owner}: non-blank text.</li>
 * </ul>
 * No credential, certificate, signature or key is ever a field: the endpoint is the registry's API, or the bank's
 * internal filing relay that holds the bank's signing credentials.
 */
public record FilingEndpointPolicy(String code, String endpoint, String host, String registryKind,
                                   List<String> jurisdictions, List<String> filingKinds, boolean enabled,
                                   String ackMode, int timeoutMs, int maxAttempts, int backoffBaseSeconds,
                                   String filerReference, String purpose, String owner) {

    public static final String TYPE = "FILING_ENDPOINT";

    /** The ceiling of a record's {@code timeoutMs}: the longest a single post may wait for the registry's answer. */
    public static final int MAX_TIMEOUT_MS = 30000;

    public static final Set<String> KEYS = Set.of("endpoint", "host", "registryKind", "jurisdictions", "filingKinds",
            "enabled", "ackMode", "timeoutMs", "maxAttempts", "backoffBaseSeconds", "filerReference", "purpose",
            "owner");

    public static final Pattern CODE = Pattern.compile("[A-Z0-9_]{1,40}");
    public static final Pattern FILER_REFERENCE = Pattern.compile("[A-Za-z0-9 ._/-]{1,80}");
    public static final long MAX_BACKOFF_SECONDS = 6 * 3600L;

    /** Does this endpoint file {@code filingKind} for {@code jurisdiction} at a registry of {@code kind}? */
    public boolean covers(String kind, String jurisdiction, String filingKind) {
        return registryKind.equals(kind) && jurisdiction != null && jurisdictions.contains(jurisdiction)
                && filingKinds.contains(filingKind);
    }

    /** Does this endpoint file for {@code jurisdiction} at a registry of {@code kind} (any filing kind)? */
    public boolean coversRegistry(String kind, String jurisdiction) {
        return registryKind.equals(kind) && jurisdiction != null && jurisdictions.contains(jurisdiction);
    }

    /** The wait before the attempt after {@code attemptsMade} failed ones: base × 2^(n-1), capped at 6 h. */
    public long backoffSeconds(int attemptsMade) {
        int n = Math.max(1, attemptsMade);
        long s = backoffBaseSeconds;
        for (int i = 1; i < n && s < MAX_BACKOFF_SECONDS; i++) s *= 2;
        return Math.min(s, MAX_BACKOFF_SECONDS);
    }

    /** The master gate: a no-op for every other type; a 400 naming the record and every problem otherwise. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) {
            throw com.helix.common.web.ApiException.badRequest(TYPE + " '" + recordKey + "': "
                    + String.join("; ", p) + ".");
        }
    }

    /**
     * A filing endpoint is one global record scoped by its {@code jurisdictions}: a record for a jurisdiction would open
     * a second line beside the default one, so it is refused 400 at submit, bulk and approval. A no-op for every other
     * type. (Called by {@code MasterDataService}; the reader refuses such a record on read in any case.)
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw com.helix.common.web.ApiException.badRequest(TYPE + " '" + recordKey + "': a filing endpoint is one "
                + "global record that names the jurisdictions it files for, so a record for jurisdiction '"
                + jurisdiction.strip() + "' would open a second line beside the default one — submit it with no "
                + "jurisdiction.");
    }

    /** Every problem of one record, for people; empty when it is valid. */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (recordKey == null || !CODE.matcher(recordKey).matches()) {
            out.add("the record key must be 1 to 40 capital letters, digits or underscores");
        }
        Set<String> unknown = new java.util.TreeSet<>(p.keySet());
        unknown.removeAll(KEYS);
        if (!unknown.isEmpty()) {
            out.add("unknown key" + (unknown.size() == 1 ? " " : "s ")
                    + com.helix.common.web.HumanText.list(new ArrayList<>(unknown))
                    + " (a FILING_ENDPOINT record holds only " + com.helix.common.web.HumanText.sorted(KEYS)
                    + "; no credential, certificate or key is ever a field)");
        }
        String endpoint = text(p.get("endpoint"));
        String endpointHost = null;
        if (endpoint == null) {
            out.add("endpoint is required: the https address the filings are posted to");
        } else {
            try {
                URI u = new URI(endpoint);
                String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
                endpointHost = u.getHost() == null ? null : LlmEgressPolicy.normalise(u.getHost());
                if (endpointHost == null || endpointHost.isBlank()) {
                    out.add("endpoint '" + endpoint + "' names no host");
                } else if (u.getHost().endsWith(".")) {
                    out.add("endpoint host '" + u.getHost() + "' must not end with a dot");
                } else if (scheme.equals("http")) {
                    if (!FilingRules.isLoopback(endpointHost)) {
                        out.add("endpoint must use https; plain http is allowed only to a loopback host");
                    }
                } else if (!scheme.equals("https")) {
                    out.add("endpoint must use https (scheme '" + scheme + "' is not allowed)");
                }
                if (u.getRawUserInfo() != null) out.add("endpoint must not carry a user name or password");
                if (u.getRawQuery() != null) out.add("endpoint must not carry a query string");
                if (u.getRawFragment() != null) out.add("endpoint must not carry a fragment");
            } catch (Exception e) {
                out.add("endpoint '" + endpoint + "' is not a valid web address");
            }
        }
        Object rawHost = p.get("host");
        String host = rawHost == null ? null : String.valueOf(rawHost);
        if (host == null || host.isBlank()) {
            out.add("host is required: exactly the endpoint's host, in lower case");
        } else if (!host.equals(host.toLowerCase(Locale.ROOT)) || !host.equals(host.strip())) {
            out.add("host '" + host + "' must be lower case with no surrounding spaces");
        } else if (endpointHost != null && !host.equals(endpointHost)) {
            out.add("host '" + host + "' is not the endpoint's host ('" + endpointHost + "')");
        }
        Object kind = p.get("registryKind");
        if (!(kind instanceof String k) || !FilingRules.REGISTRY_KINDS.contains(k)) {
            out.add("registryKind is required: one of " + com.helix.common.web.HumanText.list(FilingRules.REGISTRY_KINDS));
        }
        FilingRules.codes(out, "jurisdictions", p.get("jurisdictions"), FilingRules.JURISDICTION,
                "jurisdiction codes such as IN-RBI");
        Object kinds = p.get("filingKinds");
        if (!(kinds instanceof java.util.Collection<?> ks) || ks.isEmpty()) {
            out.add("filingKinds is required: a non-empty list of " + com.helix.common.web.HumanText.sorted(
                    FilingRules.BUILT_KINDS));
        } else {
            java.util.Set<String> seen = new java.util.HashSet<>();
            for (Object x : ks) {
                FilingRules.kind(out, "filingKinds entry", x);
                if (x != null && !seen.add(String.valueOf(x))) out.add("filingKinds entry '" + x + "' is listed twice");
            }
        }
        if (!(p.get("enabled") instanceof Boolean)) out.add("enabled is required: true or false");
        Object mode = p.get("ackMode");
        if ("ASYNC".equals(mode)) {
            out.add("FILING_ACK_MODE_NOT_BUILT: an ASYNC endpoint needs an acknowledgement door that is not built yet; "
                    + "ackMode must be SYNC");
        } else if (!"SYNC".equals(mode)) {
            out.add("ackMode is required: SYNC");
        }
        FilingRules.range(out, p.get("timeoutMs"), "timeoutMs", 500, MAX_TIMEOUT_MS);
        FilingRules.range(out, p.get("maxAttempts"), "maxAttempts", 1, 50);
        FilingRules.range(out, p.get("backoffBaseSeconds"), "backoffBaseSeconds", 5, 3600);
        Object filer = p.get("filerReference");
        if (filer != null && (!(filer instanceof String f) || !FILER_REFERENCE.matcher(f).matches()
                || !f.equals(f.strip()))) {
            out.add("filerReference, when given, is 1 to 80 letters, digits, spaces or . _ / - (the bank's filer "
                    + "identifier at the registry; never a secret)");
        }
        if (text(p.get("purpose")) == null) out.add("purpose is required: why Helix files charges at this endpoint");
        if (text(p.get("owner")) == null) out.add("owner is required: who in the bank owns this endpoint");
        return out;
    }

    /** Parses a record {@link #problems} found valid; {@link IllegalArgumentException} (the problems) otherwise. */
    public static FilingEndpointPolicy of(String recordKey, Map<String, Object> payload) {
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) throw new IllegalArgumentException(String.join("; ", p));
        List<String> jur = new ArrayList<>();
        for (Object x : (java.util.Collection<?>) payload.get("jurisdictions")) jur.add(String.valueOf(x));
        List<String> kinds = new ArrayList<>();
        for (Object x : (java.util.Collection<?>) payload.get("filingKinds")) kinds.add(String.valueOf(x));
        return new FilingEndpointPolicy(recordKey, text(payload.get("endpoint")), String.valueOf(payload.get("host")),
                String.valueOf(payload.get("registryKind")), List.copyOf(jur), List.copyOf(kinds),
                (Boolean) payload.get("enabled"), "SYNC", intOf(payload.get("timeoutMs")),
                intOf(payload.get("maxAttempts")), intOf(payload.get("backoffBaseSeconds")),
                text(payload.get("filerReference")), text(payload.get("purpose")), text(payload.get("owner")));
    }
}
