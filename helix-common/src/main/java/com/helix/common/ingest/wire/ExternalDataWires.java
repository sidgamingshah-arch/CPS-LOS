package com.helix.common.ingest.wire;

import com.helix.common.ingest.ExternalData;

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
 */
public final class ExternalDataWires {

    private ExternalDataWires() {
    }

    private static final Pattern CODE = Pattern.compile("^[A-Z][A-Z0-9_]{2,47}$");

    /** The catalogue: static, ordered, immutable. */
    private static final Map<String, WireMapping> CATALOGUE = build(List.of(new SyntheticRegistryWire(),
            new SyntheticCommercialBureauWire(), new SyntheticCrilcWire(), new SyntheticGstReturnsWire()));

    static Map<String, WireMapping> build(List<WireMapping> mappings) {
        Map<String, WireMapping> out = new LinkedHashMap<>();
        for (WireMapping m : mappings) {
            String code = m.code();
            if (code == null || !CODE.matcher(code).matches()) {
                throw new IllegalStateException("wire mapping code '" + code + "' is not [A-Z][A-Z0-9_]{2,47}");
            }
            if (out.containsKey(code)) throw new IllegalStateException("wire mapping " + code + " is listed twice");
            ExternalData.Domain d = ExternalData.Domain.parse(m.domain());
            if (d == null || !d.name().equals(m.domain())) {
                throw new IllegalStateException("wire mapping " + code + " names domain " + m.domain() + ", not a D3 domain code");
            }
            if (d == ExternalData.Domain.AA) {
                throw new IllegalStateException("wire mapping " + code + " names AA: an Account Aggregator request is always canonical");
            }
            if (m.sends() == null || m.sends().isEmpty() || new LinkedHashSet<>(m.sends()).size() != m.sends().size()) {
                throw new IllegalStateException("wire mapping " + code + " must declare the subject keys it sends, each once");
            }
            for (String k : m.sends()) {
                if (!d.identifiers().contains(k)) {
                    throw new IllegalStateException("wire mapping " + code + " sends '" + k + "', which is not one of "
                            + d.name() + "'s identifiers " + d.identifiers());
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
            out.add(v);
        }
        return out;
    }
}
