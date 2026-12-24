package com.helix.common.deployment;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The deployment-wide defaults ({@code helix.deployment.*}, Theme M7): the values a deployment states once for every
 * service, where the code used to carry an India literal. Each key's UNSET value is exactly the literal it replaced, so
 * a deployment that sets nothing answers byte for byte as before.
 *
 * <p>A static holder. {@link DeploymentDefaultsEnvironmentPostProcessor} adds the shipped values at the lowest
 * precedence, validates every effective value (an invalid one refuses to boot {@code DEPLOYMENT_DEFAULT_INVALID}, an
 * unknown {@code helix.deployment.*} name {@code DEPLOYMENT_DEFAULT_UNKNOWN}) and then binds this holder. Unbound (no
 * post-processor ran, e.g. a plain unit test) it answers the shipped values.</p>
 *
 * <p>An explicit request value always wins over a default, and an existing service property (for example
 * {@code helix.portfolio.reporting-currency}) keeps its precedence: this holder fills only the places that had a literal.
 * Every service of one deployment must carry the same values ({@code docs/DEPLOYMENT-DEFAULTS.md}).</p>
 */
public final class DeploymentDefaults {

    /** The namespace every key lives in. */
    public static final String PREFIX = "helix.deployment.";

    public static final String KEY_JURISDICTION = "helix.deployment.jurisdiction";
    public static final String KEY_BASE_CURRENCY = "helix.deployment.base-currency";
    public static final String KEY_CURRENCY_BY_JURISDICTION = "helix.deployment.currency-by-jurisdiction";
    public static final String KEY_CURRENCY_BY_COUNTRY = "helix.deployment.currency-by-country";
    public static final String KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS = "helix.deployment.capital-due-diligence-jurisdictions";

    /** The shipped values: each is the literal the converted sites carried before this holder existed. */
    public static final String SHIPPED_JURISDICTION = "IN-RBI";
    public static final String SHIPPED_BASE_CURRENCY = "INR";
    public static final String SHIPPED_CURRENCY_BY_JURISDICTION = "IN=INR,AE=AED";
    public static final String SHIPPED_CURRENCY_BY_COUNTRY = "IN=INR,AE=AED,US=USD,GB=GBP,UK=GBP,SG=SGD";
    public static final String SHIPPED_CAPITAL_DUE_DILIGENCE_JURISDICTIONS = "IN-RBI";

    /** The explicit empty list of the due-diligence key. */
    public static final String NONE = "NONE";

    /** Every known key with its shipped value, in a stable order (the read and the refusal text list them so). */
    public static final Map<String, String> SHIPPED;

    static {
        Map<String, String> m = new LinkedHashMap<>();
        m.put(KEY_JURISDICTION, SHIPPED_JURISDICTION);
        m.put(KEY_BASE_CURRENCY, SHIPPED_BASE_CURRENCY);
        m.put(KEY_CURRENCY_BY_JURISDICTION, SHIPPED_CURRENCY_BY_JURISDICTION);
        m.put(KEY_CURRENCY_BY_COUNTRY, SHIPPED_CURRENCY_BY_COUNTRY);
        m.put(KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS, SHIPPED_CAPITAL_DUE_DILIGENCE_JURISDICTIONS);
        SHIPPED = Collections.unmodifiableMap(m);
    }

    private static final Pattern JURISDICTION = Pattern.compile("[A-Z]{2}-[A-Z0-9]+");
    private static final Pattern CURRENCY = Pattern.compile("[A-Z]{3}");
    private static final Pattern JURISDICTION_PREFIX = Pattern.compile("[A-Z]{2}[A-Z0-9-]*");
    private static final Pattern COUNTRY = Pattern.compile("[A-Z]{2}");

    /** Where an effective value came from, as the read states it. */
    public enum Source { SHIPPED_DEFAULT, SET }

    /** One parsed, validated set of values. */
    public record Values(String jurisdiction, String baseCurrency, Map<String, String> currencyByJurisdiction,
                         Map<String, String> currencyByCountry, Set<String> capitalDueDiligenceJurisdictions,
                         Map<String, String> raw, Map<String, Source> sources) {
    }

    /** One key of the read-only statement. */
    public record Entry(String key, String value, String shipped, Source source) {
    }

    private static volatile Values current = parse(SHIPPED, Map.of());

    private DeploymentDefaults() {
    }

    // ---- reads ---------------------------------------------------------------------------------------------

    /** The default jurisdiction: what a read with no jurisdiction parameter answers for. */
    public static String jurisdiction() {
        return current.jurisdiction();
    }

    /** The FX base currency limit-service converts into (fixed per store, limit {@code fx_store_base}). */
    public static String baseCurrency() {
        return current.baseCurrency();
    }

    /**
     * The default presentation currency of a counterparty: the jurisdiction map first (prefix match on the upper-cased
     * jurisdiction, in the map's order), then the country map (exact match on the upper-cased country), else null.
     */
    public static String presentationCurrencyFor(String jurisdiction, String country) {
        Values v = current;
        String j = jurisdiction == null ? "" : jurisdiction.toUpperCase();
        for (Map.Entry<String, String> e : v.currencyByJurisdiction().entrySet()) {
            if (j.startsWith(e.getKey())) return e.getValue();
        }
        String c = country == null ? "" : country.toUpperCase();
        return v.currencyByCountry().get(c);
    }

    /**
     * Whether the capital engine's due-diligence uplift rule applies to this jurisdiction (exact match). The deployment
     * FALLBACK only: a CAPITAL_SA pack in force that states {@code due_diligence_required} decides instead
     * ({@link CapitalDueDiligenceRule#resolve}).
     */
    public static boolean capitalDueDiligenceRequired(String jurisdiction) {
        return jurisdiction != null && current.capitalDueDiligenceJurisdictions().contains(jurisdiction);
    }

    /** The effective due-diligence list as stated ({@code IN-RBI} shipped, {@code NONE} for none), for the trace. */
    public static String capitalDueDiligenceJurisdictionsText() {
        return current.raw().get(KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS);
    }

    /** The effective values with their shipped values and sources, in {@link #SHIPPED}'s order. No origin text. */
    public static List<Entry> statement() {
        Values v = current;
        List<Entry> out = new ArrayList<>();
        SHIPPED.forEach((k, shipped) -> out.add(new Entry(k, v.raw().get(k), shipped,
                v.sources().getOrDefault(k, Source.SHIPPED_DEFAULT))));
        return out;
    }

    // ---- binding -------------------------------------------------------------------------------------------

    /** Binds the holder. Called by the post-processor with values it already validated through {@link #parse}. */
    static void bind(Values values) {
        current = values;
    }

    /** Back to the shipped values (tests). */
    static void reset() {
        current = parse(SHIPPED, Map.of());
    }

    /**
     * Parses and validates the effective raw values (every known key present). Throws {@link InvalidValue} naming the
     * key on the first value that is not valid.
     */
    static Values parse(Map<String, String> raw, Map<String, Source> sources) {
        String jurisdiction = raw.get(KEY_JURISDICTION);
        requireNotBlank(KEY_JURISDICTION, jurisdiction);
        if (!JURISDICTION.matcher(jurisdiction).matches()) {
            throw new InvalidValue(KEY_JURISDICTION, "'" + jurisdiction + "' is not a jurisdiction code such as "
                    + SHIPPED_JURISDICTION + " (two upper-case letters, a hyphen, then upper-case letters or digits)");
        }
        String base = raw.get(KEY_BASE_CURRENCY);
        requireNotBlank(KEY_BASE_CURRENCY, base);
        requireCurrency(KEY_BASE_CURRENCY, base);
        Map<String, String> byJurisdiction = parseMap(KEY_CURRENCY_BY_JURISDICTION, raw.get(KEY_CURRENCY_BY_JURISDICTION),
                JURISDICTION_PREFIX, "a jurisdiction prefix such as IN or AE (two upper-case letters, then upper-case"
                        + " letters, digits or hyphens)");
        Map<String, String> byCountry = parseMap(KEY_CURRENCY_BY_COUNTRY, raw.get(KEY_CURRENCY_BY_COUNTRY),
                COUNTRY, "a two-letter upper-case country code such as IN");
        String dd = raw.get(KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS);
        requireNotBlank(KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS, dd);
        Set<String> ddSet = new LinkedHashSet<>();
        if (!NONE.equals(dd)) {
            for (String part : dd.split(",", -1)) {
                if (part.isEmpty()) {
                    throw new InvalidValue(KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS, "'" + dd + "' has an empty entry;"
                            + " give a comma list of jurisdiction codes, or " + NONE + " for none");
                }
                if (!JURISDICTION.matcher(part).matches()) {
                    throw new InvalidValue(KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS, "'" + part + "' is not a"
                            + " jurisdiction code such as " + SHIPPED_JURISDICTION + "; give a comma list of"
                            + " jurisdiction codes, or " + NONE + " for none");
                }
                if (!ddSet.add(part)) {
                    throw new InvalidValue(KEY_CAPITAL_DUE_DILIGENCE_JURISDICTIONS, "'" + part + "' is listed twice");
                }
            }
        }
        Map<String, String> rawCopy = new LinkedHashMap<>();
        SHIPPED.keySet().forEach(k -> rawCopy.put(k, raw.get(k)));
        return new Values(jurisdiction, base, Collections.unmodifiableMap(byJurisdiction),
                Collections.unmodifiableMap(byCountry), Collections.unmodifiableSet(ddSet),
                Collections.unmodifiableMap(rawCopy), Map.copyOf(sources));
    }

    private static Map<String, String> parseMap(String key, String value, Pattern keyShape, String keyText) {
        requireNotBlank(key, value);
        Map<String, String> out = new LinkedHashMap<>();
        for (String part : value.split(",", -1)) {
            int eq = part.indexOf('=');
            if (eq < 0) {
                throw new InvalidValue(key, "the entry '" + part + "' has no '=' (write KEY=CURRENCY, comma separated)");
            }
            String k = part.substring(0, eq);
            String ccy = part.substring(eq + 1);
            if (!keyShape.matcher(k).matches()) {
                throw new InvalidValue(key, "the entry '" + part + "' does not start with " + keyText);
            }
            if (!CURRENCY.matcher(ccy).matches()) {
                throw new InvalidValue(key, "the entry '" + part + "' does not map to a currency of three upper-case"
                        + " letters");
            }
            if (out.putIfAbsent(k, ccy) != null) {
                throw new InvalidValue(key, "'" + k + "' is listed twice");
            }
        }
        return out;
    }

    private static void requireNotBlank(String key, String value) {
        if (value == null || value.isBlank()) {
            throw new InvalidValue(key, "is set but blank; leave it unset for the shipped value '" + SHIPPED.get(key)
                    + "', or give a value");
        }
    }

    private static void requireCurrency(String key, String value) {
        if (!CURRENCY.matcher(value).matches()) {
            throw new InvalidValue(key, "'" + value + "' is not a currency code of three upper-case letters such as "
                    + SHIPPED_BASE_CURRENCY);
        }
    }

    /** A value that is not valid, naming its key. */
    static final class InvalidValue extends RuntimeException {
        final String key;
        final String why;

        InvalidValue(String key, String why) {
            super(key + " " + why);
            this.key = key;
            this.why = why;
        }
    }
}
