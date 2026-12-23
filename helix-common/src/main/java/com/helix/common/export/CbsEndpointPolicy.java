package com.helix.common.export;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.llm.LlmEgressPolicy;

import java.net.URI;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Theme Q: one core banking system (CBS) endpoint, the {@code CBS_ENDPOINT/<CODE>} master (maker-checker). ONE schema,
 * run by config-service's master gate at submit, bulk and approval, and again by portfolio-service's delivery outbox on
 * every read: a record that fails it is HELD, never sent. CLOSED: an unknown key is refused.
 *
 * <ul>
 *   <li>the record key: {@code [A-Z0-9_]{1,40}};</li>
 *   <li>{@code endpoint}: https, or http only to a loopback host; no credentials, query or fragment;</li>
 *   <li>{@code host}: exactly the endpoint's host, in lower case (the CBS egress channel is checked on this name);</li>
 *   <li>{@code feeds}: a non-empty subset, without duplicates, of {@link #FEEDS};</li>
 *   <li>{@code enabled} (boolean) and {@code deliverFromAsOf} (an ISO date), both required: enabling an endpoint
 *       never floods it with history;</li>
 *   <li>{@code ackMode} {@code SYNC} | {@code ASYNC}; {@code ackPrincipal} (an {@code apiclient.<id>}) and
 *       {@code ackTimeoutHours} (1-168) are required for ASYNC and refused for SYNC;</li>
 *   <li>{@code timeoutMs} (500-30000), {@code maxAttempts} (1-50), {@code backoffBaseSeconds} (5-3600; the backoff
 *       doubles per attempt, capped at {@link #MAX_BACKOFF_SECONDS});</li>
 *   <li>{@code purpose} and {@code owner}: non-blank text.</li>
 * </ul>
 * No credential, signature or key is ever a field: the CBS authenticates Helix at the deployment's network layer.
 */
public record CbsEndpointPolicy(String code, String endpoint, String host, List<String> feeds, boolean enabled,
                                LocalDate deliverFromAsOf, String ackMode, String ackPrincipal, Integer ackTimeoutHours,
                                int timeoutMs, int maxAttempts, int backoffBaseSeconds, String purpose, String owner) {

    public static final String TYPE = "CBS_ENDPOINT";

    /** The ceiling of a record's {@code timeoutMs}: the longest a single post may wait for the CBS's answer. */
    public static final int MAX_TIMEOUT_MS = 30000;

    /** The feeds a CBS may subscribe to: {@code <destination>:<feedType>} of an existing export batch. */
    public static final List<String> FEEDS = List.of("CORE_BANKING:LIMIT_SANCTION", "CORE_BANKING:COLLATERAL_REGISTER",
            "FINANCE_GL:PROVISION_ENTRY");

    public static final Set<String> KEYS = Set.of("endpoint", "host", "feeds", "enabled", "deliverFromAsOf", "ackMode",
            "ackPrincipal", "ackTimeoutHours", "timeoutMs", "maxAttempts", "backoffBaseSeconds", "purpose", "owner");

    public static final Pattern CODE = Pattern.compile("[A-Z0-9_]{1,40}");
    public static final long MAX_BACKOFF_SECONDS = 6 * 3600L;

    public boolean async() {
        return "ASYNC".equals(ackMode);
    }

    public boolean subscribes(String feed) {
        return feeds.contains(feed);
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
     * A CBS endpoint is one global record (the outbox reads one line per code): a record for a jurisdiction would open
     * a second ACTIVE line beside the default one, so it is refused 400 at submit, bulk and approval. A no-op for every
     * other type.
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw com.helix.common.web.ApiException.badRequest(TYPE + " '" + recordKey + "': a CBS endpoint is the same "
                + "in every jurisdiction, so a record for jurisdiction '" + jurisdiction.strip() + "' would open a "
                + "second line beside the default one — submit it with no jurisdiction.");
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
                    + " (a CBS_ENDPOINT record holds only "
                    + com.helix.common.web.HumanText.sorted(KEYS) + ")");
        }
        // endpoint + host
        String endpoint = text(p.get("endpoint"));
        String endpointHost = null;
        if (endpoint == null) {
            out.add("endpoint is required: the https address the batches are posted to");
        } else {
            try {
                URI u = new URI(endpoint);
                String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
                endpointHost = u.getHost() == null ? null : LlmEgressPolicy.normalise(u.getHost());
                if (endpointHost == null || endpointHost.isBlank()) {
                    out.add("endpoint '" + endpoint + "' names no host");
                } else if (u.getHost().endsWith(".")) {
                    // a trailing dot is stripped by the egress normaliser but not by the resolver, so the name that
                    // was checked ("localhost") would not be the name that is called ("localhost.", looked up in DNS)
                    out.add("endpoint host '" + u.getHost() + "' must not end with a dot");
                } else if (scheme.equals("http")) {
                    if (!isLoopback(endpointHost)) {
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
        // feeds
        Object rawFeeds = p.get("feeds");
        if (!(rawFeeds instanceof Collection<?> fs) || fs.isEmpty()) {
            out.add("feeds is required: a non-empty list of " + com.helix.common.web.HumanText.list(FEEDS));
        } else {
            Set<String> seen = new LinkedHashSet<>();
            for (Object f : fs) {
                String s = f == null ? "" : String.valueOf(f);
                if (!FEEDS.contains(s)) {
                    out.add("feed '" + s + "' is not one of " + com.helix.common.web.HumanText.list(FEEDS));
                } else if (!seen.add(s)) {
                    out.add("feed '" + s + "' is listed twice");
                }
            }
        }
        // enabled + deliverFromAsOf
        if (!(p.get("enabled") instanceof Boolean)) out.add("enabled is required: true or false");
        Object from = p.get("deliverFromAsOf");
        if (from == null) {
            out.add("deliverFromAsOf is required: the first as-of day (YYYY-MM-DD) this endpoint receives");
        } else {
            try {
                LocalDate.parse(String.valueOf(from));
            } catch (Exception e) {
                out.add("deliverFromAsOf '" + from + "' is not a date (YYYY-MM-DD)");
            }
        }
        // ack
        String mode = text(p.get("ackMode"));
        boolean async = "ASYNC".equals(mode);
        if (mode == null || !(mode.equals("SYNC") || async)) {
            out.add("ackMode is required: SYNC or ASYNC");
        }
        Object principal = p.get("ackPrincipal");
        Object timeoutHours = p.get("ackTimeoutHours");
        if (async) {
            String pr = principal == null ? null : String.valueOf(principal).strip();
            if (pr == null || pr.isEmpty() || !PrincipalKind.isApiClient(pr)) {
                out.add("ackPrincipal is required for ASYNC: the CBS's API client, apiclient.<id>");
            }
            Integer h = intOf(timeoutHours);
            if (h == null || h < 1 || h > 168) out.add("ackTimeoutHours is required for ASYNC: a whole number from 1 to 168");
        } else if (mode != null && mode.equals("SYNC")) {
            if (principal != null) out.add("ackPrincipal is only for ASYNC; a SYNC endpoint answers on the post");
            if (timeoutHours != null) out.add("ackTimeoutHours is only for ASYNC; a SYNC endpoint answers on the post");
        }
        range(out, p, "timeoutMs", 500, MAX_TIMEOUT_MS);
        range(out, p, "maxAttempts", 1, 50);
        range(out, p, "backoffBaseSeconds", 5, 3600);
        if (text(p.get("purpose")) == null) out.add("purpose is required: why Helix sends batches to this endpoint");
        if (text(p.get("owner")) == null) out.add("owner is required: who in the bank owns this endpoint");
        return out;
    }

    /** Parses a record {@link #problems} found valid; {@link IllegalArgumentException} (the problems) otherwise. */
    public static CbsEndpointPolicy of(String recordKey, Map<String, Object> payload) {
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) throw new IllegalArgumentException(String.join("; ", p));
        List<String> feeds = new ArrayList<>();
        for (Object f : (Collection<?>) payload.get("feeds")) feeds.add(String.valueOf(f));
        boolean async = "ASYNC".equals(payload.get("ackMode"));
        return new CbsEndpointPolicy(recordKey, text(payload.get("endpoint")), String.valueOf(payload.get("host")),
                List.copyOf(feeds), (Boolean) payload.get("enabled"),
                LocalDate.parse(String.valueOf(payload.get("deliverFromAsOf"))), String.valueOf(payload.get("ackMode")),
                async ? String.valueOf(payload.get("ackPrincipal")).strip() : null,
                async ? intOf(payload.get("ackTimeoutHours")) : null,
                intOf(payload.get("timeoutMs")), intOf(payload.get("maxAttempts")),
                intOf(payload.get("backoffBaseSeconds")), text(payload.get("purpose")), text(payload.get("owner")));
    }

    private static void range(List<String> out, Map<String, Object> p, String key, int min, int max) {
        Integer v = intOf(p.get(key));
        if (v == null || v < min || v > max) {
            out.add(key + " is required: a whole number from " + min + " to " + max);
        }
    }

    /** A whole number given as a JSON integer (never a string, never a fraction), or null. */
    static Integer intOf(Object o) {
        if (o instanceof Integer i) return i;
        if (o instanceof Long l && l >= Integer.MIN_VALUE && l <= Integer.MAX_VALUE) return l.intValue();
        if (o instanceof Number n) {
            double d = n.doubleValue();
            if (d == Math.rint(d) && !Double.isInfinite(d) && Math.abs(d) <= Integer.MAX_VALUE) return (int) d;
        }
        return null;
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).strip();
        return s.isEmpty() ? null : s;
    }

    private static boolean isLoopback(String host) {
        if (host.equals("localhost") || host.equals("::1") || host.equals("[::1]")) return true;
        // an IPv4 literal in 127.0.0.0/8 only: four decimal octets, each 0-255 (a name such as 127.x.example is not)
        String[] o = host.split("\\.", -1);
        if (o.length != 4 || !o[0].equals("127")) return false;
        for (String part : o) {
            if (part.isEmpty() || part.length() > 3 || !part.chars().allMatch(Character::isDigit)
                    || Integer.parseInt(part) > 255) return false;
        }
        return true;
    }
}
