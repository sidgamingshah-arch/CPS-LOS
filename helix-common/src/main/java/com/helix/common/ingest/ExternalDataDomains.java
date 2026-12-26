package com.helix.common.ingest;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.regex.PatternSyntaxException;

/**
 * The governed list of data domains the external data hub serves (Theme U): the {@code EXTERNAL_DATA_DOMAIN} master,
 * one maker-checker record per domain, replaces the code enum as the thing the hub reads. A country's registry, an
 * eKYC check, a bureau or a real-time screening source is therefore a domain record + a provider record + a routing
 * record — configuration, not a release.
 *
 * <p>Record key = the domain code ({@code ^[A-Z][A-Z0-9_]{1,39}$}). Payload:</p>
 * <pre>
 * { label, sourceSystem (a {@link SourceSystem} name), owner (COUNTERPARTY | ORIGINATION),
 *   landingConnector  — the built-in connector of the SAME code (MCA, CIBIL, CRILC, GSTN, AA, LITIGATION, RATING,
 *                       NEWS), or FACTS (a governed field mapping) or SCREENING (lands through the existing sanctions
 *                       screening connector),
 *   identifiers       — the subject keys, any ONE of which is enough to ask (built-in keys or declared types),
 *   identifierTypes?  — [{key, label, pattern, source: COUNTERPARTY | REQUEST, field? (COUNTERPARTY)}],
 *   path?             — the default request path on a provider's base URL (/v1/&lt;code&gt; when absent),
 *   evidence          — {store: DMS, retain: EXACT_BYTES, scan: true}: the D3 rule stated, never weakened,
 *   freshness?        — {servedFromRecord (default true; SCREENING false), maxRefreshDays? (caps the provider's)},
 *   facts?            — FACTS only: [{key, path, type: NUMBER | TEXT | DATE | BOOLEAN, required, label?}],
 *   jurisdictions?    — the jurisdiction codes the domain serves (absent = every jurisdiction),
 *   personScreening?  — SCREENING only, every identifier entered with the request: the domain screens a registered
 *                       PERSON and is asked only through the individuals screening door, never the hub's generic
 *                       counterparty doors (Theme P; absent = false, so every other domain reads as before),
 *   personFacts?      — FACTS + CREDIT_BUREAU only, REQUEST identifiers only, never served from record: a consumer bureau asked only through the individuals bureau door (U4 lane e; absent = false),
 *   illustrative?, note? }
 * </pre>
 *
 * <p>The eight D3 domains are seeded from {@link #builtInPayload} so their behaviour is byte-identical to the enum
 * they replace: same label, source, owner, identifiers and default path, their own connector, records served while
 * fresh. {@link #validate} is the ONE payload gate — config-service runs it at submit and approval, and the hub
 * parses with it on every read (a record that no longer passes is not served).</p>
 */
public final class ExternalDataDomains {

    private ExternalDataDomains() {
    }

    public static final String MASTER = "EXTERNAL_DATA_DOMAIN";

    public static final String FACTS = "FACTS";
    public static final String SCREENING = "SCREENING";

    /** The subject keys the hub builds from the counterparty and the request (D3), in request order. */
    public static final List<String> BUILT_IN_SUBJECT_KEYS = List.of("cpsReference", "legalName", "registrationNo", "cin",
            "pan", "gstin", "consentHandle", "country");

    /** The counterparty fields an identifier type may be read from. */
    public static final List<String> COUNTERPARTY_FIELDS = List.of("registrationNo", "cin", "pan", "gstin", "lei",
            "legalName", "country", "externalId");

    public static final List<String> FACT_TYPES = List.of("NUMBER", "TEXT", "DATE", "BOOLEAN");

    private static final Pattern CODE = Pattern.compile("^[A-Z][A-Z0-9_]{1,39}$");
    private static final Pattern KEY = Pattern.compile("^[a-z][A-Za-z0-9]{1,39}$");
    private static final Pattern FACT_KEY = Pattern.compile("^[A-Za-z][A-Za-z0-9_]{0,39}$");
    private static final Pattern FACT_PATH = Pattern.compile("^[A-Za-z][A-Za-z0-9_]{0,39}(\\.[A-Za-z][A-Za-z0-9_]{0,39}){0,5}$");
    private static final Pattern JUR = Pattern.compile("^[A-Z]{2}(-[A-Z0-9]{2,12})?$");

    /** One declared identifier type (e.g. a Bahrain CPR or CR number). */
    public record IdentifierType(String key, String label, String pattern, String source, String field) {
        public boolean matches(String value) {
            return value != null && Pattern.compile(pattern).matcher(value).matches();
        }

        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("key", key);
            m.put("label", label);
            m.put("pattern", pattern);
            m.put("source", source);
            if (field != null) m.put("field", field);
            return m;
        }
    }

    /** One fact a FACTS domain reads from a provider's {@code data}. */
    public record Fact(String key, String path, String type, boolean required, String label) {
        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("key", key);
            m.put("path", path);
            m.put("type", type);
            m.put("required", required);
            if (label != null) m.put("label", label);
            return m;
        }
    }

    /** A governed domain as its ACTIVE record states it. */
    public record Spec(String code, String label, SourceSystem source, ExternalData.Owner owner, String connector,
                       List<String> identifiers, List<IdentifierType> identifierTypes, String path,
                       boolean servedFromRecord, Integer maxRefreshDays, List<Fact> facts, List<String> jurisdictions,
                       boolean illustrative, int version, String maker, String checker, boolean personScreening,
                       boolean personFacts) {

        /** The default request path on a provider's base URL. */
        public String defaultPath() {
            return path != null ? path : "/v1/" + code.toLowerCase(Locale.ROOT);
        }

        /** The built-in connector this domain lands through, or null for FACTS / SCREENING. */
        public ExternalData.Domain builtIn() {
            return FACTS.equals(connector) || SCREENING.equals(connector) ? null : ExternalData.Domain.parse(connector);
        }

        public boolean isScreening() {
            return SCREENING.equals(connector);
        }

        /** Whether the domain serves a counterparty of this jurisdiction (an unscoped domain serves all). */
        public boolean serves(String jurisdiction) {
            if (jurisdictions == null || jurisdictions.isEmpty()) return true;
            return jurisdiction != null && jurisdictions.contains(jurisdiction.trim().toUpperCase(Locale.ROOT));
        }

        /** The provider's refresh policy, capped by the domain's (null stays null). */
        public Integer effectiveRefreshDays(Integer providerDays) {
            if (providerDays == null) return null;
            return maxRefreshDays == null ? providerDays : Math.min(providerDays, maxRefreshDays);
        }

        public IdentifierType identifierType(String key) {
            for (IdentifierType t : identifierTypes) if (t.key().equals(key)) return t;
            return null;
        }

        /** The read a screen shows; the eight D3 keys first, in their D3 order. */
        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("domain", code);
            m.put("label", label);
            m.put("source", source.name());
            m.put("owner", owner.name());
            m.put("identifiers", identifiers);
            m.put("defaultPath", defaultPath());
            m.put("landingConnector", connector);
            m.put("identifierTypes", identifierTypes.stream().map(IdentifierType::view).toList());
            m.put("servedFromRecord", servedFromRecord);
            m.put("maxRefreshDays", maxRefreshDays);
            m.put("facts", facts.stream().map(Fact::view).toList());
            m.put("jurisdictions", jurisdictions);
            m.put("evidence", evidenceRule());
            m.put("illustrative", illustrative);
            m.put("version", version);
            m.put("maker", maker);
            m.put("checker", checker);
            // Theme P: stated only when set, so every other domain's view is byte-identical
            if (personScreening) m.put("personScreening", true);
            if (personFacts) m.put("personFacts", true);
            return m;
        }
    }

    /** The evidence rule every domain states: the D3 rule, which no record may weaken. */
    public static Map<String, Object> evidenceRule() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("store", "DMS");
        m.put("retain", "EXACT_BYTES");
        m.put("scan", true);
        return m;
    }

    /** The payload a built-in D3 domain is seeded with: byte-identical to the enum it replaces. */
    public static Map<String, Object> builtInPayload(ExternalData.Domain d) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", d.label());
        p.put("sourceSystem", d.source().name());
        p.put("owner", d.owner().name());
        p.put("landingConnector", d.name());
        p.put("identifiers", new ArrayList<>(d.identifiers()));
        p.put("path", d.defaultPath());
        p.put("evidence", evidenceRule());
        Map<String, Object> f = new LinkedHashMap<>();
        f.put("servedFromRecord", true);
        p.put("freshness", f);
        p.put("illustrative", false);
        p.put("note", "D3 domain (" + d.label() + "): seeded byte-identical to the former code list.");
        return p;
    }

    // ------------------------------------------------------------------ the payload gate

    /** {@code null} when the record is valid, else the reason (plain text, naming the field). */
    public static String validate(String recordKey, Map<String, Object> payload) {
        try {
            parse(recordKey, payload, 0, null, null);
            return null;
        } catch (IllegalArgumentException e) {
            return e.getMessage();
        }
    }

    /** Parses a record (throws {@link IllegalArgumentException} with the reason when it is not valid). */
    public static Spec parse(String key, Map<String, Object> payload, int version, String maker, String checker) {
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (key == null || !CODE.matcher(key).matches()) {
            throw bad("the record key is the domain code: an upper-case letter, then 1-39 upper-case letters, digits or _");
        }
        String label = str(p.get("label"));
        if (label == null) throw bad("payload.label is required");
        if (label.length() > 120) throw bad("payload.label must be at most 120 characters");
        SourceSystem source;
        try {
            source = SourceSystem.valueOf(String.valueOf(p.get("sourceSystem")).trim().toUpperCase(Locale.ROOT));
        } catch (Exception e) {
            throw bad("payload.sourceSystem must be one of " + names(SourceSystem.values()));
        }
        ExternalData.Owner owner;
        try {
            owner = ExternalData.Owner.valueOf(String.valueOf(p.get("owner")).trim().toUpperCase(Locale.ROOT));
        } catch (Exception e) {
            throw bad("payload.owner must be COUNTERPARTY or ORIGINATION");
        }
        String connector = str(p.get("landingConnector"));
        if (connector == null) throw bad("payload.landingConnector is required (the domain's own built-in connector, FACTS or SCREENING)");
        connector = connector.toUpperCase(Locale.ROOT);
        ExternalData.Domain builtIn = FACTS.equals(connector) || SCREENING.equals(connector) ? null : ExternalData.Domain.parse(connector);
        if (builtIn == null && !FACTS.equals(connector) && !SCREENING.equals(connector)) {
            throw bad("payload.landingConnector must be one of " + names(ExternalData.Domain.values()) + ", FACTS or SCREENING");
        }
        // Week U3 (lane d, round 2): Account Aggregator data leaves the bank only under a registered consent, through the
        // AA connector the consent gate guards. The AA key cannot be re-pointed at another connector, and no other
        // record may declare Account Aggregator as its source.
        if (ExternalData.Domain.AA.name().equals(key) && builtIn != ExternalData.Domain.AA) {
            throw bad("the record key AA is the Account Aggregator domain: it lands only through its own AA connector, "
                    + "under a registered consent");
        }
        if (source == SourceSystem.ACCOUNT_AGGREGATOR && builtIn != ExternalData.Domain.AA) {
            throw bad("Account Aggregator data lands only through the AA connector, under a registered consent; "
                    + "a " + connector + " domain cannot declare sourceSystem ACCOUNT_AGGREGATOR");
        }
        if (builtIn != null) {
            if (!builtIn.name().equals(key)) {
                throw bad("the built-in " + builtIn.name() + " connector lands only the " + builtIn.name()
                        + " domain; a new domain lands through FACTS (a governed field mapping) or SCREENING");
            }
            if (builtIn.source() != source || builtIn.owner() != owner) {
                throw bad("the " + builtIn.name() + " connector lands " + builtIn.source() + " data in "
                        + builtIn.owner() + "; sourceSystem and owner must say so");
            }
        } else {
            if (owner != ExternalData.Owner.COUNTERPARTY) {
                throw bad("a " + connector + " domain lands in COUNTERPARTY: origination-service lands only the GSTN and AA connectors");
            }
            if (SCREENING.equals(connector) && source != SourceSystem.SANCTIONS_SCREENING) {
                throw bad("a SCREENING domain's sourceSystem is SANCTIONS_SCREENING (it lands through the screening connector)");
            }
            if (FACTS.equals(connector) && source == SourceSystem.SANCTIONS_SCREENING) {
                throw bad("sanctions screening lands through the SCREENING connector, never as FACTS (a hit carries a disposition)");
            }
        }
        // ---- identifier types
        List<IdentifierType> types = new ArrayList<>();
        Set<String> typeKeys = new LinkedHashSet<>();
        if (p.get("identifierTypes") != null) {
            if (!(p.get("identifierTypes") instanceof Collection<?> raw)) throw bad("payload.identifierTypes must be a list");
            int i = 0;
            for (Object o : raw) {
                String where = "payload.identifierTypes[" + i++ + "]";
                if (!(o instanceof Map<?, ?> m)) throw bad(where + " must be an object {key, label, pattern, source}");
                String k = str(m.get("key"));
                if (k == null || !KEY.matcher(k).matches()) {
                    throw bad(where + ".key must be a camelCase name of 2-40 letters / digits");
                }
                if (BUILT_IN_SUBJECT_KEYS.contains(k)) throw bad(where + ".key '" + k + "' is a built-in subject key; declare a new one");
                if (!typeKeys.add(k)) throw bad(where + ".key '" + k + "' is declared twice");
                String lbl = str(m.get("label"));
                if (lbl == null) throw bad(where + ".label is required");
                String pat = str(m.get("pattern"));
                if (pat == null || !pat.startsWith("^") || !pat.endsWith("$") || pat.length() > 200) {
                    throw bad(where + ".pattern is required: an anchored regular expression (^...$) of at most 200 characters");
                }
                try {
                    Pattern.compile(pat);
                } catch (PatternSyntaxException e) {
                    throw bad(where + ".pattern is not a valid regular expression");
                }
                String src = str(m.get("source"));
                src = src == null ? null : src.toUpperCase(Locale.ROOT);
                if (!"COUNTERPARTY".equals(src) && !"REQUEST".equals(src)) {
                    throw bad(where + ".source must be COUNTERPARTY (read from the counterparty master) or REQUEST (entered by the person asking)");
                }
                String field = str(m.get("field"));
                if ("COUNTERPARTY".equals(src)) {
                    if (field == null || !COUNTERPARTY_FIELDS.contains(field)) {
                        throw bad(where + ".field must be one of " + COUNTERPARTY_FIELDS + " for a COUNTERPARTY identifier");
                    }
                } else if (field != null) {
                    throw bad(where + ".field applies only to a COUNTERPARTY identifier");
                }
                types.add(new IdentifierType(k, lbl, pat, src, field));
            }
        }
        // ---- identifiers (any one suffices)
        if (!(p.get("identifiers") instanceof Collection<?> ids) || ids.isEmpty()) {
            throw bad("payload.identifiers must list at least one subject key — any one of them is enough to ask a provider");
        }
        List<String> identifiers = new ArrayList<>();
        for (Object o : ids) {
            String k = o == null ? null : String.valueOf(o).trim();
            if (k == null || k.isEmpty()) throw bad("payload.identifiers holds a blank key");
            if (!BUILT_IN_SUBJECT_KEYS.contains(k) && !typeKeys.contains(k)) {
                throw bad("payload.identifiers names '" + k + "', which is neither a built-in subject key "
                        + BUILT_IN_SUBJECT_KEYS + " nor a declared identifier type");
            }
            if (k.equals("cpsReference")) throw bad("payload.identifiers cannot rely on cpsReference: a provider does not know it");
            if (identifiers.contains(k)) throw bad("payload.identifiers lists '" + k + "' twice");
            // U3 lane d: a consent handle belongs to the Account Aggregator that issued it, under its consent
            if ("consentHandle".equals(k) && !ExternalData.Domain.AA.name().equals(connector)) {
                throw bad("payload.identifiers cannot name consentHandle: a consent handle is sent only to the "
                        + "Account Aggregator that issued it, under its consent");
            }
            identifiers.add(k);
        }
        // ---- path
        String path = str(p.get("path"));
        if (path != null && (!path.startsWith("/") || path.contains("..") || path.contains("://") || path.contains("?")
                || path.contains("#") || path.length() > 120)) {
            throw bad("payload.path must be a plain path starting with / (no query, fragment or ..)");
        }
        // ---- evidence: stated, never weakened
        if (!(p.get("evidence") instanceof Map<?, ?> ev)) {
            throw bad("payload.evidence is required: {store: DMS, retain: EXACT_BYTES, scan: true} — every answer is kept as evidence before it is read");
        }
        if (!"DMS".equals(str(ev.get("store"))) || !"EXACT_BYTES".equals(str(ev.get("retain"))) || !Boolean.TRUE.equals(ev.get("scan"))) {
            throw bad("payload.evidence must be {store: DMS, retain: EXACT_BYTES, scan: true}: the provider's exact answer is stored and scanned before anything reads it, for every domain");
        }
        // ---- freshness
        boolean served = !SCREENING.equals(connector);
        Integer maxRefresh = null;
        if (p.get("freshness") != null) {
            if (!(p.get("freshness") instanceof Map<?, ?> f)) throw bad("payload.freshness must be an object");
            if (f.get("servedFromRecord") != null) {
                if (!(f.get("servedFromRecord") instanceof Boolean b)) throw bad("payload.freshness.servedFromRecord is true or false");
                served = b;
            }
            if (f.get("maxRefreshDays") != null) {
                maxRefresh = whole(f.get("maxRefreshDays"));
                if (maxRefresh == null || maxRefresh < 1 || maxRefresh > 3660) {
                    throw bad("payload.freshness.maxRefreshDays must be a whole number of days between 1 and 3660");
                }
            }
        }
        if (SCREENING.equals(connector) && served) {
            throw bad("a SCREENING domain is real time: payload.freshness.servedFromRecord must be false");
        }
        // ---- facts
        List<Fact> facts = new ArrayList<>();
        if (FACTS.equals(connector)) {
            if (!(p.get("facts") instanceof Collection<?> raw) || raw.isEmpty()) {
                throw bad("a FACTS domain lists payload.facts: [{key, path, type, required}] — what is read from the provider's data");
            }
            Set<String> seen = new LinkedHashSet<>();
            int i = 0;
            boolean anyRequired = false;
            for (Object o : raw) {
                String where = "payload.facts[" + i++ + "]";
                if (!(o instanceof Map<?, ?> m)) throw bad(where + " must be an object {key, path, type, required}");
                String k = str(m.get("key"));
                if (k == null || !FACT_KEY.matcher(k).matches()) throw bad(where + ".key must be a name of letters, digits or _");
                if (!seen.add(k)) throw bad(where + ".key '" + k + "' is declared twice");
                String fp = str(m.get("path"));
                if (fp == null || !FACT_PATH.matcher(fp).matches()) {
                    throw bad(where + ".path must be a dotted path into the answer's data (e.g. report.score)");
                }
                String type = str(m.get("type"));
                type = type == null ? null : type.toUpperCase(Locale.ROOT);
                if (!FACT_TYPES.contains(type)) throw bad(where + ".type must be one of " + FACT_TYPES);
                if (!(m.get("required") instanceof Boolean req)) throw bad(where + ".required is true or false");
                anyRequired |= req;
                facts.add(new Fact(k, fp, type, req, str(m.get("label"))));
            }
            if (!anyRequired) throw bad("a FACTS domain needs at least one required fact: an answer stating none of them is not usable");
        } else if (p.get("facts") != null) {
            throw bad("payload.facts applies only to a FACTS domain (the " + connector + " connector maps its own fields)");
        }
        // ---- jurisdictions
        List<String> jurisdictions = new ArrayList<>();
        if (p.get("jurisdictions") != null) {
            if (!(p.get("jurisdictions") instanceof Collection<?> js)) throw bad("payload.jurisdictions must be a list of jurisdiction codes");
            for (Object o : js) {
                String j = o == null ? "" : String.valueOf(o).trim().toUpperCase(Locale.ROOT);
                if (!JUR.matcher(j).matches()) throw bad("payload.jurisdictions holds '" + o + "', which is not a jurisdiction code (e.g. BH-CBB)");
                if (!jurisdictions.contains(j)) jurisdictions.add(j);
            }
        }
        if (p.get("illustrative") != null && !(p.get("illustrative") instanceof Boolean)) {
            throw bad("payload.illustrative is true or false");
        }
        // ---- person screening (Theme P): a domain only the individuals screening door may ask
        if (p.get("personScreening") != null && !(p.get("personScreening") instanceof Boolean)) {
            throw bad("payload.personScreening is true or false");
        }
        boolean personScreening = Boolean.TRUE.equals(p.get("personScreening"));
        if (personScreening) {
            if (!SCREENING.equals(connector)) {
                throw bad("payload.personScreening applies only to a SCREENING domain (it screens a registered person)");
            }
            for (String k : identifiers) {
                IdentifierType t = types.stream().filter(x -> x.key().equals(k)).findFirst().orElse(null);
                if (t == null || !"REQUEST".equals(t.source())) {
                    throw bad("a personScreening domain names the person only by identifiers entered with the request: '"
                            + k + "' is not a declared identifier type with source REQUEST");
                }
            }
        }
        // ---- person facts (U4 lane e): a consumer bureau only the individuals bureau door may ask
        if (p.get("personFacts") != null && !(p.get("personFacts") instanceof Boolean)) {
            throw bad("payload.personFacts is true or false");
        }
        boolean personFacts = Boolean.TRUE.equals(p.get("personFacts"));
        if (personFacts) {
            if (!FACTS.equals(connector) || source != SourceSystem.CREDIT_BUREAU) {
                throw bad("payload.personFacts applies only to a FACTS domain whose sourceSystem is CREDIT_BUREAU (a consumer bureau)");
            }
            if (served) {
                throw bad("a personFacts domain is asked afresh for each person: payload.freshness.servedFromRecord must be false");
            }
            if (owner != ExternalData.Owner.COUNTERPARTY) {
                throw bad("a personFacts domain is asked only through counterparty-service's individuals bureau door:"
                        + " payload.owner must be COUNTERPARTY");
            }
            for (String k : identifiers) {
                IdentifierType t = types.stream().filter(x -> x.key().equals(k)).findFirst().orElse(null);
                if (t == null || !"REQUEST".equals(t.source())) {
                    throw bad("a personFacts domain names the person only by identifiers entered with the request: '"
                            + k + "' is not a declared identifier type with source REQUEST");
                }
            }
            for (IdentifierType t : types) {
                String lk = t.key().toLowerCase(Locale.ROOT);
                if (lk.equals("dob") || lk.contains("birth")) {
                    throw bad("a personFacts domain never sends a date of birth: identifier type '" + t.key() + "' is refused");
                }
            }
        }
        return new Spec(key, label, source, owner, connector, List.copyOf(identifiers), List.copyOf(types), path, served,
                maxRefresh, List.copyOf(facts), List.copyOf(jurisdictions), Boolean.TRUE.equals(p.get("illustrative")),
                version, maker, checker, personScreening, personFacts);
    }

    // ------------------------------------------------------------------ helpers

    private static IllegalArgumentException bad(String why) {
        return new IllegalArgumentException(why);
    }

    private static String str(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    private static Integer whole(Object o) {
        if (!(o instanceof Number n)) return null;
        double d = n.doubleValue();
        return d == Math.floor(d) ? (int) d : null;
    }

    private static String names(Enum<?>[] values) {
        List<String> out = new ArrayList<>();
        for (Enum<?> e : values) out.add(e.name());
        return String.join(", ", out);
    }
}
