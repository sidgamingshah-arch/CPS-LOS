package com.helix.common.dms.esign;

import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.net.URI;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * U4 lane b: one e-sign / e-stamp provider, the {@code ESIGN_PROVIDER/<CODE>} master (maker-checker). ONE schema, run by
 * config-service's master gate at submit, bulk and approval, and again by decision-service's {@code EsignRegistry} on
 * every read: a record failing it is not approved, never called. CLOSED: an unknown key is refused.
 *
 * <ul>
 *   <li>the record key: {@code [A-Z][A-Z0-9_]{2,31}};</li>
 *   <li>an UNAPPROVED record may carry {@code baseUrl ""} and {@code host ""};</li>
 *   <li>an APPROVED record needs {@code contract == helix.esign/1}; {@code baseUrl} https, or http only to a loopback
 *       host, with no user information, query or fragment; {@code host} exactly the baseUrl's host, lower case; a
 *       {@code licenceReference} (1-120 characters) and a {@code licenceExpiry} (ISO date); at least one capability
 *       ({@link EsignContract#CAPABILITIES}) and one method ({@link EsignContract#METHODS});</li>
 *   <li>a key that looks like a secret is refused anywhere: a credential is never a master field.</li>
 * </ul>
 * A licence past its expiry is not refused here (so an expired record can still be authored and switched off): the
 * registry reads it as NOT approved ({@code ESIGN_PROVIDER_LICENCE_EXPIRED}). A provider is called only when its
 * record is approved AND its exact host is on the {@link LlmEgressPolicy.Channel#ESIGN} egress channel.
 */
public final class EsignProviderPolicy {

    private EsignProviderPolicy() {
    }

    public static final String TYPE = "ESIGN_PROVIDER";

    public static final Set<String> KEYS = Set.of("active", "approved", "label", "contract", "baseUrl", "host",
            "licenceReference", "licenceExpiry", "capabilities", "methods", "illustrative", "note");

    public static final Pattern CODE = Pattern.compile("[A-Z][A-Z0-9_]{2,31}");

    static final Set<String> LOOPBACK = Set.of("localhost", "127.0.0.1", "::1");

    /** A payload key that looks like it carries a secret. */
    static final Pattern SECRET_KEY = Pattern.compile(
            "(?i).*(secret|password|passwd|token|api[-_]?key|credential|private[-_]?key|authori[sz]ation|bearer).*");

    /** The master gate: a no-op for every other type; a 400 naming the record and every problem otherwise. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) {
            throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + String.join("; ", p) + ". Nothing was saved.");
        }
    }

    /**
     * An e-sign provider is ONE global record (the adapter reads one line per code). Proposed for
     * {@code MasterDataService} submit and approval (the integrator's lines); until then the decision registry refuses
     * a jurisdiction-carrying ACTIVE record when it reads it. A no-op for every other type.
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': an e-sign provider is the same in every "
                + "jurisdiction, so a record for jurisdiction '" + jurisdiction.strip() + "' would open a second line "
                + "beside the default one — submit it with no jurisdiction.");
    }

    /** Every problem of one record, for people; empty when it is valid. */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (recordKey == null || !CODE.matcher(recordKey).matches()) {
            out.add("the record key must be 3 to 32 capital letters, digits or underscores, starting with a letter");
        }
        Set<String> unknown = new TreeSet<>(p.keySet());
        unknown.removeAll(KEYS);
        List<String> secrets = new ArrayList<>();
        secretKeys(p, "", secrets);
        if (!secrets.isEmpty()) {
            out.add("a credential is never a master field: key" + (secrets.size() == 1 ? " " : "s ")
                    + HumanText.list(secrets) + " refused");
        }
        unknown.removeIf(k -> SECRET_KEY.matcher(k).matches());
        if (!unknown.isEmpty()) {
            out.add("unknown key" + (unknown.size() == 1 ? " " : "s ") + HumanText.list(new ArrayList<>(unknown))
                    + " (an ESIGN_PROVIDER record holds only " + HumanText.sorted(KEYS) + ")");
        }
        for (String b : List.of("active", "approved", "illustrative")) {
            if (p.containsKey(b) && !(p.get(b) instanceof Boolean)) out.add(b + " must be true or false");
        }
        boolean approved = Boolean.TRUE.equals(p.get("approved"));
        if (!(p.get("approved") instanceof Boolean)) out.add("approved is required: true or false");
        String label = text(p.get("label"));
        if (label == null) out.add("label is required: the provider's name as the bank knows it");
        else if (label.length() > 120) out.add("label must be at most 120 characters");
        if (p.containsKey("note") && !(p.get("note") instanceof String)) out.add("note must be text");
        Object contract = p.get("contract");
        if (contract != null && !EsignContract.CONTRACT.equals(contract)) {
            out.add("contract must be " + EsignContract.CONTRACT);
        } else if (approved && contract == null) {
            out.add("contract is required on an approved record: " + EsignContract.CONTRACT);
        }
        String baseUrl = p.get("baseUrl") == null ? null : String.valueOf(p.get("baseUrl"));
        String host = p.get("host") == null ? null : String.valueOf(p.get("host"));
        boolean urlBlank = baseUrl == null || baseUrl.isBlank();
        boolean hostBlank = host == null || host.isBlank();
        String urlHost = null;
        if (urlBlank) {
            if (approved) out.add("baseUrl is required on an approved record");
        } else {
            try {
                URI u = new URI(baseUrl.strip());
                String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
                urlHost = u.getHost() == null ? null : LlmEgressPolicy.normalise(u.getHost());
                if (urlHost == null || urlHost.isBlank()) {
                    out.add("baseUrl names no host");
                } else if (u.getHost().endsWith(".")) {
                    out.add("baseUrl host must not end with a dot");
                } else if (scheme.equals("http")) {
                    if (!LOOPBACK.contains(urlHost)) out.add("baseUrl must use https; plain http is allowed only to a loopback host");
                } else if (!scheme.equals("https")) {
                    out.add("baseUrl must use https (scheme '" + scheme + "' is not allowed)");
                }
                if (u.getRawUserInfo() != null) out.add("baseUrl must not carry a user name or password");
                if (u.getRawQuery() != null) out.add("baseUrl must not carry a query string");
                if (u.getRawFragment() != null) out.add("baseUrl must not carry a fragment");
            } catch (Exception e) {
                out.add("baseUrl is not a valid web address");
            }
        }
        if (hostBlank) {
            if (approved || !urlBlank) out.add("host is required: exactly the baseUrl's host, in lower case");
        } else if (!host.equals(host.toLowerCase(Locale.ROOT)) || !host.equals(host.strip())) {
            out.add("host '" + host + "' must be lower case with no surrounding spaces");
        } else if (urlBlank) {
            out.add("host is set but baseUrl is not");
        } else if (urlHost != null && !host.equals(urlHost)) {
            out.add("host '" + host + "' is not the baseUrl's host ('" + urlHost + "')");
        }
        String licence = text(p.get("licenceReference"));
        if (p.containsKey("licenceReference") && !(p.get("licenceReference") instanceof String)) {
            out.add("licenceReference must be text");
        } else if (licence != null && licence.length() > 120) {
            out.add("licenceReference must be at most 120 characters");
        } else if (approved && licence == null) {
            out.add("licenceReference is required on an approved record: the provider's licence under which it signs");
        }
        Object expiry = p.get("licenceExpiry");
        if (expiry != null && !(expiry instanceof String && !((String) expiry).isBlank())) {
            out.add("licenceExpiry must be a date (YYYY-MM-DD)");
        } else if (expiry != null) {
            try {
                LocalDate.parse((String) expiry);
            } catch (Exception e) {
                out.add("licenceExpiry '" + expiry + "' is not a date (YYYY-MM-DD)");
            }
        } else if (approved) {
            out.add("licenceExpiry is required on an approved record (YYYY-MM-DD)");
        }
        subset(out, p, "capabilities", EsignContract.CAPABILITIES, approved);
        subset(out, p, "methods", EsignContract.METHODS, approved);
        return out;
    }

    /** The licence expiry of a valid record, or null. */
    public static LocalDate licenceExpiry(Map<String, Object> payload) {
        Object v = payload == null ? null : payload.get("licenceExpiry");
        if (!(v instanceof String s)) return null;
        try {
            return LocalDate.parse(s);
        } catch (Exception e) {
            return null;
        }
    }

    private static void subset(List<String> out, Map<String, Object> p, String key, List<String> allowed,
                               boolean required) {
        Object v = p.get(key);
        if (v == null) {
            if (required) out.add(key + " is required on an approved record: one or more of " + HumanText.list(allowed));
            return;
        }
        if (!(v instanceof Collection<?> c)) {
            out.add(key + " must be a list of " + HumanText.list(allowed));
            return;
        }
        if (required && c.isEmpty()) out.add(key + " must name at least one of " + HumanText.list(allowed));
        Set<String> seen = new LinkedHashSet<>();
        for (Object x : c) {
            String s = x == null ? "" : String.valueOf(x);
            if (!allowed.contains(s)) out.add(key + " value '" + s + "' is not one of " + HumanText.list(allowed));
            else if (!seen.add(s)) out.add(key + " value '" + s + "' is listed twice");
        }
    }

    static void secretKeys(Object node, String path, List<String> out) {
        if (node instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : m.entrySet()) {
                String k = String.valueOf(e.getKey());
                String at = path.isEmpty() ? k : path + "." + k;
                if (SECRET_KEY.matcher(k).matches()) out.add(at);
                secretKeys(e.getValue(), at, out);
            }
        } else if (node instanceof Collection<?> c) {
            int i = 0;
            for (Object x : c) secretKeys(x, path + "[" + (i++) + "]", out);
        }
    }

    static String text(Object o) {
        if (!(o instanceof String s)) return null;
        String t = s.strip();
        return t.isEmpty() ? null : t;
    }
}
