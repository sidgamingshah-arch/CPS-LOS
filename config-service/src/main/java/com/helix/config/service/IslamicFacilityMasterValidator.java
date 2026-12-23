package com.helix.config.service;

import com.helix.common.facility.IslamicContract;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme T: a {@code FACILITY_MASTER} record whose key resolves to an Islamic contract (helix-common
 * {@link IslamicContract}: MURABAHA, IJARA, MUSHARAKA) must classify it {@code FUND_BASED}. A Murabaha is a sale the bank
 * funds, an Ijara a lease of an asset the bank owns, a Musharaka a partnership the bank invests in: none is a contingent
 * (non-funded) obligation, and a record saying otherwise would make every fund / non-fund consumer (the limit tree,
 * drawing power, the exposure norms) misread the deal.
 *
 * <p>The key resolves IN-PROCESS through {@link FacilityTypeRegistry} (literal first, then the canonical code a declared
 * alias names), so a bank alias of MURABAHA is held to the same rule. Called by {@code MasterController.gate()} at the
 * maker's submit AND again at the checker's approve, so a record refused here never becomes ACTIVE: 400 on both paths.
 * A no-op for every other master type and for a conventional key.</p>
 */
@Component
public class IslamicFacilityMasterValidator {

    static final String FACILITY_MASTER = "FACILITY_MASTER";
    static final String FACILITY_TYPE_REGISTRY = "FACILITY_TYPE_REGISTRY";
    static final String CODE_VALUE = "CODE_VALUE";
    static final String COMMODITY_BROKER = "COMMODITY_BROKER";
    static final String SHARIA_REVIEW_POLICY = "SHARIA_REVIEW_POLICY";

    private final FacilityTypeRegistry registry;

    /** The jurisdiction profiles a CODE_VALUE value may be scoped to (T1c); optional so a slice boots without it. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.repo.JurisdictionProfileRepository jurisdictions;

    public IslamicFacilityMasterValidator(FacilityTypeRegistry registry) {
        this.registry = registry;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        String type = masterType.trim().toUpperCase(Locale.ROOT);
        switch (type) {
            case FACILITY_TYPE_REGISTRY -> validateRegistry(recordKey, payload);
            case CODE_VALUE -> validateCodeValue(recordKey, payload);
            case COMMODITY_BROKER -> validateBroker(recordKey, payload);
            case SHARIA_REVIEW_POLICY -> validateReviewPolicy(recordKey, payload);
            default -> { }
        }
        if (!FACILITY_MASTER.equals(type)) return;
        IslamicContract contract = contractOf(recordKey);
        if (contract == null) return;
        Object classification = payload == null ? null : payload.get("classification");
        String c = classification == null ? null : String.valueOf(classification).trim().toUpperCase(Locale.ROOT);
        if (!"FUND_BASED".equals(c)) {
            throw ApiException.badRequest(("FACILITY_MASTER '%s' is the Islamic contract %s (a %s), which is funded by "
                    + "definition: its classification must be FUND_BASED, not %s. Nothing was saved.")
                    .formatted(recordKey, contract.name(), contract.nature().toLowerCase(Locale.ROOT),
                            c == null || c.isBlank() ? "empty" : c));
        }
    }

    /** The contract a record key is: its literal name, else the canonical code a declared alias resolves to. */
    IslamicContract contractOf(String recordKey) {
        if (recordKey == null || recordKey.isBlank()) return null;
        IslamicContract literal = IslamicContract.literal(recordKey);
        if (literal != null) return literal;
        FacilityTypeRegistry.Resolution r = registry.resolve(recordKey);
        return r == null || r.canonicalCode() == null ? null : IslamicContract.literal(r.canonicalCode());
    }

    // ------------------------------------------------------------ T1b: the alias guard

    /**
     * Theme T (T1b): the facility-type vocabulary may never let an Islamic contract be read as something else, nor a
     * conventional name as an Islamic contract by a detour. 400 at submit and at approve:
     * <ul>
     *   <li>an Islamic contract name is never an alias key ({@code ISLAMIC_NAME_ALIASED}: MURABAHA can never route as
     *       TERM_LOAN);</li>
     *   <li>an alias of an Islamic type targets that canonical code, listed as canonical in the same record
     *       ({@code ISLAMIC_ALIAS_TARGET_NOT_CANONICAL}; an alias of an alias is refused the same way);</li>
     *   <li>a canonical code is never also an alias key ({@code CANONICAL_ALIASED});</li>
     *   <li>an alias of an Islamic contract never names an ACTIVE {@code CODE_VALUE FACILITY_TYPE} value that carries
     *       no jurisdictions ({@code ISLAMIC_TYPE_UNSCOPED}, as {@link #validateCodeValue} refuses that value itself).</li>
     * </ul>
     */
    void validateRegistry(String recordKey, Map<String, Object> payload) {
        if (payload == null) return;
        Set<String> canonical = new LinkedHashSet<>();
        if (payload.get("canonical") instanceof List<?> l) {
            for (Object o : l) {
                Object code = o instanceof Map<?, ?> m ? m.get("code") : o;
                String n = norm(code);
                if (n != null) canonical.add(n);
            }
        }
        Map<String, String> aliases = new LinkedHashMap<>();
        if (payload.get("aliases") instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : m.entrySet()) {
                String a = norm(e.getKey());
                if (a != null) aliases.put(a, norm(e.getValue()));
            }
        }
        List<String> problems = new ArrayList<>();
        Set<String> unscoped = null;
        for (Map.Entry<String, String> e : aliases.entrySet()) {
            String a = e.getKey();
            String target = e.getValue();
            IslamicContract named = IslamicContract.literal(a);
            if (named != null) {
                problems.add("ISLAMIC_NAME_ALIASED: " + a + " is the Islamic contract " + named.name()
                        + " and can never be an alias (of " + target + ")");
                continue;
            }
            if (canonical.contains(a)) {
                problems.add("CANONICAL_ALIASED: " + a + " is a canonical facility type and cannot also be an alias (of "
                        + target + ")");
                continue;
            }
            // Follow the target one step: an alias of an alias that ends on an Islamic contract is refused too.
            String end = target != null && aliases.containsKey(target) ? aliases.get(target) : target;
            IslamicContract islamic = IslamicContract.literal(end);
            if (islamic != null && (!islamic.name().equals(target) || !canonical.contains(islamic.name()))) {
                problems.add("ISLAMIC_ALIAS_TARGET_NOT_CANONICAL: the alias " + a + " is of the Islamic contract "
                        + islamic.name() + ", so it must target " + islamic.name() + " itself, listed as canonical in "
                        + "this record (it targets " + target + ")");
            }
            // Review e-governance-4: the alias would make an offered FACILITY_TYPE value that carries no jurisdictions
            // an Islamic contract, offered in every jurisdiction and to a channel. The value is scoped first (T1c).
            if (islamic != null) {
                if (unscoped == null) unscoped = registry.unscopedOfferedFacilityTypes();
                if (unscoped.contains(a)) {
                    problems.add("ISLAMIC_TYPE_UNSCOPED: the alias " + a + " makes the CODE_VALUE FACILITY_TYPE value "
                            + a + " the Islamic contract " + islamic.name() + ", and that value carries no "
                            + "jurisdictions; scope it (jurisdictions: [..]) before the alias is declared");
                }
            }
        }
        if (!problems.isEmpty()) {
            throw ApiException.badRequest("FACILITY_TYPE_REGISTRY '" + recordKey + "' is refused: "
                    + String.join("; ", problems) + ". Nothing was saved.");
        }
    }

    // ------------------------------------------------------------ T1c: jurisdiction-scoped code values

    /**
     * Theme T (T1c): a CODE_VALUE value may carry {@code jurisdictions: [..]}, a non-empty list of known jurisdiction
     * profile codes; {@code GET /api/code-values/{domain}?jurisdiction=X} offers it only in X. A malformed list is
     * 400 on any domain, and a {@code FACILITY_TYPE} value that classifies (in-process) as an Islamic contract must be
     * scoped ({@code ISLAMIC_TYPE_UNSCOPED}): an Islamic type is offered only where a jurisdiction enables it.
     */
    @SuppressWarnings("unchecked")
    void validateCodeValue(String recordKey, Map<String, Object> payload) {
        if (payload == null || !(payload.get("values") instanceof List<?> values)) return;
        Set<String> known = null;
        List<String> problems = new ArrayList<>();
        for (Object o : values) {
            if (!(o instanceof Map<?, ?> raw)) continue;
            Map<String, Object> v = (Map<String, Object>) raw;
            String code = v.get("code") == null ? null : String.valueOf(v.get("code")).trim();
            boolean declared = v.containsKey("jurisdictions");
            Object j = v.get("jurisdictions");
            if (declared) {
                if (!(j instanceof List<?> js) || js.isEmpty()) {
                    problems.add("value " + code + ": jurisdictions must be a non-empty list of jurisdiction codes");
                    continue;
                }
                if (known == null) known = knownJurisdictions();
                for (Object x : js) {
                    String jc = x instanceof String str ? str.trim() : null;
                    if (jc == null || jc.isEmpty()) {
                        problems.add("value " + code + ": a jurisdiction must be a code, not " + x);
                    } else if (known != null && !known.contains(jc.toUpperCase(Locale.ROOT))) {
                        problems.add("value " + code + ": " + jc + " is not a known jurisdiction profile");
                    }
                }
            }
            if ("FACILITY_TYPE".equalsIgnoreCase(recordKey == null ? "" : recordKey.trim()) && code != null) {
                IslamicContract c = contractOf(code);
                if (c != null && !declared) {
                    problems.add("ISLAMIC_TYPE_UNSCOPED: value " + code + " is the Islamic contract " + c.name()
                            + "; it is offered only in the jurisdictions that enable it, so it must carry "
                            + "jurisdictions: [..]");
                }
            }
        }
        if (!problems.isEmpty()) {
            throw ApiException.badRequest("CODE_VALUE '" + recordKey + "' is refused: " + String.join("; ", problems)
                    + ". Nothing was saved.");
        }
    }

    /** The loopback hosts a broker may be reached on over plain http (a test stub); every other host needs https. */
    private static final Set<String> LOOPBACK = Set.of("localhost", "127.0.0.1", "::1");
    /** A payload key that looks like it carries a secret: a broker's credential is never configuration. */
    private static final java.util.regex.Pattern SECRET_KEY = java.util.regex.Pattern.compile(
            "(?i).*(secret|password|passwd|token|api[-_]?key|credential|private[-_]?key|authori[sz]ation|bearer).*");
    private static final java.util.regex.Pattern BROKER_CODE = java.util.regex.Pattern.compile("^[A-Z0-9_]{2,40}$");

    /**
     * Theme T2: a {@code COMMODITY_BROKER} record — {@code {name, approved, baseUrl, host, buyerId, jurisdictions[],
     * commodities[], currencies[], contract, licence, illustrative}}. Refused (400, every problem named, nothing saved) at
     * maker submit and again at approval: a record key that is not an upper-case code; no name, buyer id or licence; a
     * contract other than {@code helix.commodity-broker/1}; a base URL that does not parse, carries a credential, a query
     * or a fragment, is not https (plain http only for a loopback host), or whose host is not exactly {@code host}; an
     * empty jurisdiction / commodity / currency list, or a jurisdiction that is not a known profile; a non-boolean
     * {@code approved}; a key that looks like a secret anywhere in the payload. A broker is called only when the record
     * is approved AND its host is on the BROKER egress channel.
     */
    private void validateBroker(String recordKey, Map<String, Object> payload) {
        Map<String, Object> p = payload == null ? Map.of() : payload;
        java.util.List<String> problems = new java.util.ArrayList<>();
        if (recordKey == null || !BROKER_CODE.matcher(recordKey).matches()) {
            problems.add("the record key must be an upper-case broker code (letters, digits, underscore)");
        }
        for (String k : java.util.List.of("name", "buyerId", "licence")) {
            if (p.get(k) == null || String.valueOf(p.get(k)).isBlank()) problems.add(k + " is required");
        }
        if (!"helix.commodity-broker/1".equals(p.get("contract"))) {
            problems.add("contract must be helix.commodity-broker/1");
        }
        if (p.containsKey("approved") && !(p.get("approved") instanceof Boolean)) {
            problems.add("approved must be true or false");
        }
        Object rawUrl = p.get("baseUrl");
        Object rawHost = p.get("host");
        String host = rawHost == null ? null : String.valueOf(rawHost).trim();
        if (host == null || host.isEmpty() || !host.equals(host.toLowerCase(Locale.ROOT))) {
            problems.add("host is required: the exact, lower-case host of baseUrl");
        }
        if (rawUrl == null || String.valueOf(rawUrl).isBlank()) {
            problems.add("baseUrl is required");
        } else {
            try {
                java.net.URI u = java.net.URI.create(String.valueOf(rawUrl).trim());
                String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
                String uh = u.getHost() == null ? null : u.getHost().toLowerCase(Locale.ROOT).replace("[", "").replace("]", "");
                if (u.getRawUserInfo() != null) problems.add("baseUrl must carry no credential (user information)");
                if (u.getRawQuery() != null || u.getRawFragment() != null) problems.add("baseUrl must carry no query or fragment");
                if (uh == null || uh.isEmpty()) {
                    problems.add("baseUrl names no host");
                } else {
                    if (host != null && !uh.equals(host)) problems.add("host '" + host + "' is not baseUrl's host '" + uh + "'");
                    if (!scheme.equals("https") && !(scheme.equals("http") && LOOPBACK.contains(uh))) {
                        problems.add("baseUrl must be https (plain http only on a loopback host)");
                    }
                }
            } catch (IllegalArgumentException e) {
                problems.add("baseUrl is not a valid web address");
            }
        }
        Set<String> known = knownJurisdictions();
        for (String k : java.util.List.of("jurisdictions", "commodities", "currencies")) {
            Object v = p.get(k);
            if (!(v instanceof java.util.Collection<?> c) || c.isEmpty()
                    || c.stream().anyMatch(x -> x == null || String.valueOf(x).isBlank())) {
                problems.add(k + " must be a non-empty list");
            } else if (k.equals("jurisdictions") && known != null) {
                for (Object x : c) {
                    if (!known.contains(String.valueOf(x).trim().toUpperCase(Locale.ROOT))) {
                        problems.add("jurisdiction " + x + " is not a known jurisdiction profile");
                    }
                }
            }
        }
        secretKeys(p, "", problems);
        if (!problems.isEmpty()) {
            throw ApiException.badRequest("COMMODITY_BROKER '" + recordKey + "': "
                    + com.helix.common.web.HumanText.list(problems) + ". Nothing was saved.");
        }
    }

    /**
     * Theme T3: {@code SHARIA_REVIEW_POLICY/<jurisdiction>} {rereviewScholarsMustDiffer: boolean, illustrative?:
     * boolean}, checked at maker submit and again at approval. The key is a known jurisdiction profile; the switch is a
     * real boolean (never a string read as one); no other key is accepted, so a misspelt switch is never read as false.
     */
    private void validateReviewPolicy(String recordKey, Map<String, Object> payload) {
        java.util.List<String> problems = new java.util.ArrayList<>();
        String key = norm(recordKey);
        Set<String> known = knownJurisdictions();
        if (key == null) {
            problems.add("the record key must be a jurisdiction code");
        } else if (known != null && !known.contains(key)) {
            problems.add("the record key " + recordKey + " is not a known jurisdiction profile");
        }
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (!(p.get("rereviewScholarsMustDiffer") instanceof Boolean)) {
            problems.add("rereviewScholarsMustDiffer must be true or false");
        }
        if (p.containsKey("illustrative") && !(p.get("illustrative") instanceof Boolean)) {
            problems.add("illustrative must be true or false");
        }
        java.util.List<String> unknown = new java.util.ArrayList<>();
        for (String k : p.keySet()) {
            if (!k.equals("rereviewScholarsMustDiffer") && !k.equals("illustrative")) unknown.add(k);
        }
        if (!unknown.isEmpty()) {
            problems.add("unknown key(s) " + com.helix.common.web.HumanText.list(unknown)
                    + " (only rereviewScholarsMustDiffer and illustrative are read)");
        }
        if (!problems.isEmpty()) {
            throw ApiException.badRequest("SHARIA_REVIEW_POLICY '" + recordKey + "': "
                    + com.helix.common.web.HumanText.list(problems) + ". Nothing was saved.");
        }
    }

    private static void secretKeys(Object o, String path, java.util.List<String> problems) {
        if (o instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : m.entrySet()) {
                String k = String.valueOf(e.getKey());
                String at = path.isEmpty() ? k : path + "." + k;
                if (SECRET_KEY.matcher(k).matches()) {
                    problems.add("'" + at + "' looks like a secret; a broker credential is never configuration");
                }
                secretKeys(e.getValue(), at, problems);
            }
        } else if (o instanceof java.util.Collection<?> c) {
            for (Object x : c) secretKeys(x, path, problems);
        }
    }

    /** Every jurisdiction profile code, upper-cased; null when no repository is wired (then only the shape is checked). */
    private Set<String> knownJurisdictions() {
        if (jurisdictions == null) return null;
        Set<String> out = new LinkedHashSet<>();
        for (var p : jurisdictions.findAll()) {
            if (p.getCode() != null) out.add(p.getCode().trim().toUpperCase(Locale.ROOT));
        }
        return out;
    }

    private static String norm(Object v) {
        if (v == null) return null;
        String s = String.valueOf(v).trim();
        return s.isEmpty() ? null : s.toUpperCase(Locale.ROOT);
    }
}
