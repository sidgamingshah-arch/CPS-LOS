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
     *   <li>a canonical code is never also an alias key ({@code CANONICAL_ALIASED}).</li>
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
