package com.helix.common.ingest.wire;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalDataDomains;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * The CLOSED catalogue of provider wire mappings (U3 lane e, docs/INTEGRATIONS.md §2d-W).
 *
 * <p>A provider's wire format — its field names, code tables, date format, error and no-hit signals, envelope and request
 * shape — is parsing logic, and Helix keeps parsing logic in code, as it keeps the domain connectors. The governed
 * {@code EXTERNAL_DATA_PROVIDER} record SELECTS a mapping by code ({@code payload.wireMapping}); it never defines one.
 * With no {@code wireMapping} a provider speaks the canonical {@code helix.external-data.request/1} /
 * {@code helix.external-data.response/1} contract, byte for byte as before.</p>
 *
 * <p>Base ships four SYNTHETIC reference mappings, one per domain MCA, CIBIL, CRILC and GSTN: invented shapes, no
 * licensed schema, host or credential. No mapping exists for AA (an Account Aggregator request is always canonical).</p>
 *
 * <p>The catalogue refuses to load — loudly, at startup: config-service's {@code ExternalDataMasterValidator} and
 * counterparty-service's {@code ExternalDataHub} both build it in their constructors, so the start fails — when a mapping's code is malformed or repeated, its domain is
 * not a D3 domain or is AA, a {@code sends} key is not one of the domain's identifiers, or {@code requiresOneOf} is empty
 * or not a subset of {@code sends}.</p>
 *
 * <p>U4 lane e adds litigation, news and sanctions mappings, a consumer-bureau mapping and a person-screening mapping.
 * The last three sit on CONFIGURED domains ({@code EXTERNAL_DATA_DOMAIN} records landing through {@code SCREENING} or
 * {@code FACTS}, e.g. {@code SCREENING_RT}), which the static check cannot see; there it checks the mapping's own
 * declaration (its connector kind, camelCase keys, {@code requiresOneOf ⊆ sends}, a FACTS mapping's {@code emits}) and
 * {@link #problem(String, ExternalDataDomains.Spec)} checks it against the domain's ACTIVE record at submit, approval,
 * registry read and call time. For EVERY mapping, no sent key may name a date of birth.</p>
 */
public final class ExternalDataWires {

    private ExternalDataWires() {
    }

    private static final Pattern CODE = Pattern.compile("^[A-Z][A-Z0-9_]{2,47}$");
    /** U4 lane e: a configured domain's code (the EXTERNAL_DATA_DOMAIN record key rule). */
    private static final Pattern DOMAIN_CODE = Pattern.compile("^[A-Z][A-Z0-9_]{1,39}$");
    /** U4 lane e: a configured domain's subject key (the declared identifier type rule). */
    private static final Pattern SUBJECT_KEY = Pattern.compile("^[a-z][A-Za-z0-9]{1,39}$");

    /** The catalogue: static, ordered, immutable. */
    private static final Map<String, WireMapping> CATALOGUE = build(List.of(new SyntheticRegistryWire(),
            new SyntheticCommercialBureauWire(), new SyntheticCrilcWire(), new SyntheticGstReturnsWire(),
            // U4 lane e
            new SyntheticLitigationWire(), new SyntheticNewsWire(), new SyntheticSanctionsWire(),
            new SyntheticConsumerBureauWire(), new SyntheticPersonSanctionsWire()));


    /** U4 lane e: true when a key names a date of birth ({@code dob}, or containing {@code birth}, any case). */
    public static boolean namesDateOfBirth(String key) {
        if (key == null) return false;
        String k = key.toLowerCase(java.util.Locale.ROOT);
        return k.equals("dob") || k.contains("birth");
    }

    static Map<String, WireMapping> build(List<WireMapping> mappings) {
        Map<String, WireMapping> out = new LinkedHashMap<>();
        for (WireMapping m : mappings) {
            String code = m.code();
            if (code == null || !CODE.matcher(code).matches()) {
                throw new IllegalStateException("wire mapping code '" + code + "' is not [A-Z][A-Z0-9_]{2,47}");
            }
            if (out.containsKey(code)) throw new IllegalStateException("wire mapping " + code + " is listed twice");
            if (m.sends() == null || m.sends().isEmpty() || new LinkedHashSet<>(m.sends()).size() != m.sends().size()) {
                throw new IllegalStateException("wire mapping " + code + " must declare the subject keys it sends, each once");
            }
            // U4 lane e: no mapping, on any domain, may send a date of birth
            for (String k : m.sends()) {
                if (namesDateOfBirth(k)) {
                    throw new IllegalStateException("wire mapping " + code + " sends '" + k + "', which names a date of "
                            + "birth: no wire mapping sends one");
                }
            }
            ExternalData.Domain d = ExternalData.Domain.parse(m.domain());
            boolean builtIn = d != null && d.name().equals(m.domain());
            if (builtIn) {
                // a built-in (D3) domain: U3 lane e's rule, unchanged
                if (d == ExternalData.Domain.AA) {
                    throw new IllegalStateException("wire mapping " + code + " names AA: an Account Aggregator request is always canonical");
                }
                if (!d.name().equals(m.connector())) {
                    throw new IllegalStateException("wire mapping " + code + " reads " + d.name() + " answers, so it lands "
                            + "through the " + d.name() + " connector, not " + m.connector());
                }
                for (String k : m.sends()) {
                    if (!d.identifiers().contains(k)) {
                        throw new IllegalStateException("wire mapping " + code + " sends '" + k + "', which is not one of "
                                + d.name() + "'s identifiers " + d.identifiers());
                    }
                }
                if (!m.emits().isEmpty()) {
                    throw new IllegalStateException("wire mapping " + code + " states emits(): only a FACTS mapping does");
                }
            } else {
                // U4 lane e: a CONFIGURED domain — checked against its ACTIVE record by problem(code, Spec)
                if (m.domain() == null || !DOMAIN_CODE.matcher(m.domain()).matches()) {
                    throw new IllegalStateException("wire mapping " + code + " names domain " + m.domain()
                            + ", neither a D3 domain nor a configured domain code");
                }
                String kind = m.connector();
                if (!ExternalDataDomains.SCREENING.equals(kind) && !ExternalDataDomains.FACTS.equals(kind)) {
                    throw new IllegalStateException("wire mapping " + code + " reads the configured domain " + m.domain()
                            + ", so it must declare its connector kind SCREENING or FACTS, not " + kind);
                }
                for (String k : m.sends()) {
                    if (k == null || !SUBJECT_KEY.matcher(k).matches()) {
                        throw new IllegalStateException("wire mapping " + code + " sends '" + k
                                + "', which is not a camelCase subject key");
                    }
                }
                if (ExternalDataDomains.FACTS.equals(kind)) {
                    if (m.emits() == null || m.emits().isEmpty()) {
                        throw new IllegalStateException("wire mapping " + code + " is a FACTS mapping and declares no emits()");
                    }
                } else if (!m.emits().isEmpty()) {
                    throw new IllegalStateException("wire mapping " + code + " states emits(): only a FACTS mapping does");
                }
            }
            if (m.requiresOneOf() == null || m.requiresOneOf().isEmpty()) {
                throw new IllegalStateException("wire mapping " + code + " must require at least one subject key");
            }
            for (String k : m.requiresOneOf()) {
                if (!m.sends().contains(k)) {
                    throw new IllegalStateException("wire mapping " + code + " requires '" + k + "', which it does not send");
                }
            }
            if (m.adapterVersion() < 1) throw new IllegalStateException("wire mapping " + code + " has no adapter version");
            if (m.wireVersion() == null || m.wireVersion().isBlank()) {
                throw new IllegalStateException("wire mapping " + code + " states no wire version");
            }
            out.put(code, m);
        }
        return Collections.unmodifiableMap(out);
    }

    /** The mapping of this code, or null. */
    public static WireMapping find(String code) {
        return code == null ? null : CATALOGUE.get(code);
    }

    /** The codes of the mappings that read this domain's answers, in catalogue order. */
    public static List<String> codesFor(String domainCode) {
        List<String> out = new ArrayList<>();
        for (WireMapping m : CATALOGUE.values()) if (m.domain().equals(domainCode)) out.add(m.code());
        return out;
    }

    /**
     * Null when a provider of {@code domainCode} may speak the mapping {@code code}; else ONE sentence: the code is not
     * one this release ships, or it reads another domain's answers. The config validator (submit and approval), the
     * counterparty registry views and the hub (on every call, before any byte leaves) all ask this.
     */
    public static String problem(String code, String domainCode) {
        WireMapping m = find(code);
        if (m == null) return "wire mapping '" + code + "' is not one this release ships";
        if (!m.domain().equals(domainCode)) {
            return "wire mapping " + code + " reads " + m.domain() + " answers, not " + domainCode;
        }
        return null;
    }

    /**
     * U4 lane e: null when a provider of the governed domain {@code domain} (its ACTIVE record, parsed) may speak the
     * mapping {@code code}; else ONE sentence naming the code, never a value: the code is not shipped or reads another
     * domain's answers; its connector kind is not the domain's; a key it requires or sends is not one of the domain's
     * identifiers; or (FACTS) it does not state the path of a REQUIRED governed fact. An optional fact it does not state
     * is allowed (absent, never 0). The config validator (submit and approval), the registry view and the hub (every
     * call, before any byte leaves) ask this, so a domain record edited after a provider was approved can only refuse
     * a call, never reshape one.
     */
    public static String problem(String code, ExternalDataDomains.Spec domain) {
        if (domain == null) return problem(code, (String) null);
        String basic = problem(code, domain.code());
        if (basic != null) return basic;
        WireMapping m = find(code);
        if (!m.connector().equals(domain.connector())) {
            return "wire mapping " + code + " lands through the " + m.connector() + " connector, but the " + domain.code()
                    + " domain's record lands through " + domain.connector();
        }
        for (String k : m.requiresOneOf()) {
            if (!domain.identifiers().contains(k)) {
                return "wire mapping " + code + " requires '" + k + "', which is not one of the " + domain.code()
                        + " domain's identifiers";
            }
        }
        for (String k : m.sends()) {
            // a key the domain's subject can carry: one of its identifiers, or a declared identifier type (a person
            // screening domain asks on personName and also carries nationality)
            if (!domain.identifiers().contains(k) && domain.identifierType(k) == null) {
                return "wire mapping " + code + " sends '" + k + "', which is neither one of the " + domain.code()
                        + " domain's identifiers nor an identifier type it declares";
            }
        }
        if (ExternalDataDomains.FACTS.equals(m.connector())) {
            for (ExternalDataDomains.Fact f : domain.facts()) {
                if (f.required() && !m.emits().contains(f.path())) {
                    return "wire mapping " + code + " does not state " + f.path() + ", which the " + domain.code()
                            + " domain requires (fact " + f.key() + ")";
                }
            }
        }
        return null;
    }

    /** The provenance stamp of a provider's mapping: {@code <code>@<adapterVersion>}, the bare code when unknown. */
    public static String stamp(String code) {
        WireMapping m = find(code);
        return m == null ? code : m.code() + "@" + m.adapterVersion();
    }

    /**
     * The canonical answer of one parsed wire answer. An {@link ExternalData.InvalidResponse} passes through; any other
     * failure inside an adapter is an unusable answer naming the mapping (an adapter defect is never read as "not JSON").
     */
    public static Map<String, Object> translate(WireMapping mapping, Map<String, Object> wire, WireAnswerContext ctx) {
        if (mapping == null) throw new ExternalData.InvalidResponse("no wire mapping could read the answer");
        try {
            Map<String, Object> out = mapping.toCanonical(wire, ctx);
            if (out == null) throw new ExternalData.InvalidResponse("the " + mapping.code() + " wire mapping could not read the answer");
            return out;
        } catch (ExternalData.InvalidResponse e) {
            throw e;
        } catch (RuntimeException e) {
            throw new ExternalData.InvalidResponse("the " + mapping.code() + " wire mapping could not read the answer");
        }
    }

    /** The catalogue as a screen shows it: code, domain, versions, synthetic, the keys sent and required. */
    public static List<Map<String, Object>> describe() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (WireMapping m : CATALOGUE.values()) {
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("code", m.code());
            v.put("domain", m.domain());
            v.put("adapterVersion", m.adapterVersion());
            v.put("wireVersion", m.wireVersion());
            v.put("synthetic", m.synthetic());
            v.put("sends", m.sends());
            v.put("requiresOneOf", m.requiresOneOf());
            // U4 lane e: the connector kind; and, for a FACTS mapping only, the paths it states
            v.put("connector", m.connector());
            if (ExternalDataDomains.FACTS.equals(m.connector())) v.put("emits", m.emits());
            out.add(v);
        }
        return out;
    }
}
