package com.helix.common.facility;

import com.helix.common.http.HelixRestClients;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;

/**
 * Applies the facility-type resolution rule {@code LITERAL_THEN_CANONICAL} for every consumer that
 * resolves config keyed by a facility type.
 *
 * <h3>Why this exists</h3>
 * config-service's {@code FacilityTypeRegistry} publishes the ONE canonical facility-type
 * vocabulary — the canonical list, the alias map ({@code PROJECT_FINANCE}→{@code PROJECT_LOAN},
 * {@code LC}→{@code LETTER_OF_CREDIT}, {@code BG}→{@code BANK_GUARANTEE}), the values that are
 * explicitly NOT facility types, and the resolution rule itself. It <em>declared</em> the rule and
 * nothing applied it: every consumer did a bare map lookup, so a deal authored {@code LC} silently
 * missed config authored under {@code LETTER_OF_CREDIT} — a different fund/non-fund classification,
 * a different CCF, a different CP template — and the failure surfaced as a wrong default rather
 * than as an error. This component is where the declared rule becomes behaviour.
 *
 * <h3>The rule</h3>
 * <b>An alias NEVER shadows an authored literal key.</b> Look up the value the caller was GIVEN
 * first; fall back to the canonical code only when the literal has no entry. That ordering is what
 * makes alias declaration safe: {@code FTP_CURVE.behavioural} authors a distinct behavioural life
 * for {@code PROJECT_FINANCE}, for {@code OVERDRAFT} and for {@code LC}/{@code BG}, and collapsing
 * those literals onto a canonical code BEFORE the lookup would silently change a pricing input.
 * Aliases exist so an unrecognised name resolves to SOMETHING instead of UNKNOWN — never to
 * override something already authored.
 *
 * <p>Resolution is deliberately ONE-DIRECTIONAL (alias → canonical, never the reverse).
 * A canonical code is the primary name, so it is not "unrecognised" and must not inherit config
 * that happens to be authored under one of its aliases — that would be an alias supplying a
 * canonical type's figure, which is the shadowing the rule forbids. A master keyed by an alias
 * where the canonical name has no row is an AUTHORING drift, and the registry's own reconciliation
 * reports it as one.</p>
 *
 * <p>Consequently {@link #resolve} can only ever ADD a hit where there was none. A lookup that
 * succeeds today succeeds identically, with the identical value, because the literal attempt runs
 * first and returns immediately.</p>
 *
 * <h3>Values that are not facility types</h3>
 * The eight {@code CAM_*} CAM (credit-appraisal-memo) formats, the same category error without the
 * {@code CAM_} prefix ({@code IBPC}, {@code SCF_VENDOR}, …), and anything matching a declared
 * excluded prefix are NOT facility types. A CAM format is a document layout; it has no
 * fund/non-fund nature. For those values the canonical fallback is <b>suppressed</b> — they resolve
 * as unknown rather than falling through to some canonical value, and {@link #canonicalFor} refuses
 * them too, so no caller can reach a product's config through one even if a vocabulary edit
 * wrongly declares it an alias.
 *
 * <p>The literal attempt is still made for them, deliberately: the registry records that a CAM
 * format <em>legitimately</em> keys {@code CP_MASTER} / {@code CHECKLIST_MASTER} /
 * {@code MODEL_DEFINITION} records for that memo format. Suppressing the literal would delete
 * working behaviour; suppressing only the fallback is what "not a facility type" actually means.</p>
 *
 * <h3>Authority, caching and outage behaviour</h3>
 * The vocabulary is <b>CONFIG</b> and is never duplicated as a Java constant here — that is the
 * point of the registry. It is read from the {@code FACILITY_TYPE_REGISTRY} master (record key
 * {@code default}, the maker-checker authoring surface), and when that record is absent or
 * unreadable from the published registry endpoint {@code /api/facility-types}, which serves
 * config-service's own built-in fallback. Reading both, independently, is what keeps a consumer's
 * behaviour and the registry's published answer from disagreeing about one config record.
 *
 * <p>Fetched once per TTL window and cached — there is no network hop per lookup — guarded by a
 * lock so concurrent expiry cannot stampede config-service. Three outage-shaped states are kept
 * distinct, and each logs differently so "no vocabulary authored" is never indistinguishable from
 * "config-service is down":</p>
 * <ul>
 *   <li><b>refresh failed, snapshot exists</b> — the last-known-good vocabulary is served STALE, so
 *       an outage never silently withdraws an alias;</li>
 *   <li><b>refresh failed, never fetched</b> — resolution degrades to <b>literal-only</b>, exactly
 *       the pre-existing behaviour: conservative, and never a wrong alias;</li>
 *   <li><b>reachable but nothing authored</b> — also literal-only, but said out loud as an
 *       authoring gap rather than an outage.</li>
 * </ul>
 *
 * <p>A failed refresh is negative-cached for a short backoff window. Without that, a resolver with
 * no snapshot would re-attempt both HTTP calls on EVERY lookup while holding the refresh lock, and
 * a caller that resolves once per facility and once per sublimit (the limit-tree build) would turn
 * one config outage into dozens of serialized blocking round trips. The client carries explicit
 * connect/read timeouts for the same reason. {@link #invalidate()} EXPIRES the snapshot rather than
 * dropping it, so an approved vocabulary edit takes effect on the next lookup without giving up the
 * stale-serving guarantee if that refresh happens to fail.</p>
 *
 * <p>Nothing here is advisory and nothing here mutates: the component answers "which key should I
 * look under?" and the consumer's own config supplies every figure.</p>
 */
@Component
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class FacilityTypeResolver {

    private static final Logger log = LoggerFactory.getLogger(FacilityTypeResolver.class);

    /** Master type carrying the vocabulary — the maker-checker authoring surface. */
    public static final String MASTER_TYPE = "FACILITY_TYPE_REGISTRY";
    /** The single, jurisdiction-agnostic vocabulary record. */
    public static final String RECORD_KEY = "default";
    /** The rule this component implements, when config declares no other. */
    public static final String DEFAULT_RESOLUTION_RULE = "LITERAL_THEN_CANONICAL";

    private final RestClient config;
    private final long ttlSeconds;
    private final long retryBackoffSeconds;
    private final Object refreshLock = new Object();
    private volatile Snapshot snapshot;     // null until the first refresh attempt

    public FacilityTypeResolver(@Value("${helix.config-service.base-url}") String baseUrl,
                                @Value("${helix.facility-types.cache-ttl-seconds:60}") long ttlSeconds,
                                @Value("${helix.facility-types.retry-backoff-seconds:10}") long retryBackoffSeconds,
                                @Value("${helix.facility-types.connect-timeout-ms:3000}") int connectTimeoutMs,
                                @Value("${helix.facility-types.read-timeout-ms:5000}") int readTimeoutMs) {
        this.config = HelixRestClients.named("common.facility-type-resolver").urlConnection()
                .legacyConnectMs("helix.facility-types.connect-timeout-ms", connectTimeoutMs)
                .legacyReadMs("helix.facility-types.read-timeout-ms", readTimeoutMs)
                .build(baseUrl);
        this.ttlSeconds = ttlSeconds;
        this.retryBackoffSeconds = retryBackoffSeconds;
    }

    // ============================================================ resolution

    /**
     * {@code LITERAL_THEN_CANONICAL} over a map keyed by facility type: the value as given, then
     * its normalised form, then — unless the value is declared NOT a facility type — the canonical
     * code. Returns null when nothing matches.
     */
    public <V> V resolve(String value, Map<String, V> byType) {
        if (byType == null || byType.isEmpty()) return null;
        return resolve(value, byType::get);
    }

    /**
     * {@code LITERAL_THEN_CANONICAL} over an arbitrary lookup — for consumers whose config is not
     * a map (a CP_MASTER record list picked by {@code recordKey}, a rule-pack sub-map). The lookup
     * must return null for "no entry"; it is called at most three times and never with null.
     */
    public <V> V resolve(String value, Function<String, V> lookup) {
        if (lookup == null) return null;
        String given = value == null ? null : value.trim();
        if (given == null || given.isEmpty()) return null;

        // 1. The authored literal, exactly as the caller was given it. An alias must never shadow
        //    it, so this returns immediately — which is why a lookup that works today cannot move.
        V literal = lookup.apply(given);
        if (literal != null) return literal;

        // 2. Still the literal, case-normalised. A deal carrying 'lc' should find an authored 'LC'
        //    row before anything canonical is considered.
        String norm = norm(given);
        if (norm == null) return null;
        if (!norm.equals(given)) {
            V normalised = lookup.apply(norm);
            if (normalised != null) return normalised;
        }

        // 3. Only now the canonical code. canonicalFor() itself refuses a declared non-product, so
        //    a CAM format cannot reach a product's config here.
        String canonical = canonicalFor(norm);
        if (canonical == null) return null;
        return lookup.apply(canonical);
    }

    /**
     * The canonical code for a declared alias, or null when the value is already canonical, is not
     * a facility type, or is unknown to the vocabulary. Never returns the input, and never resolves
     * a {@code CAM_*} / segment code — so every caller inherits the "no fall-through" guarantee,
     * even one that only asks for the canonical name.
     */
    public String canonicalFor(String value) {
        String v = norm(value);
        if (v == null) return null;
        Vocabulary vocab = vocabulary();
        if (vocab == null || vocab.canonical().contains(v)) return null;
        // Checked BEFORE the alias map: a vocabulary that wrongly declares a memo format an alias
        // must not turn it into a product.
        if (vocab.isNotFacilityType(v)) return null;
        String canonical = vocab.aliases().get(v);
        return canonical == null || canonical.equals(v) ? null : canonical;
    }

    /**
     * True when the value is declared NOT a facility type — a {@code CAM_*} memo format, an
     * appraisal-format / segment code, or a match on a declared excluded prefix. Such a value has
     * no fund/non-fund nature, so a classification consumer must treat it as unknown rather than
     * classify it.
     */
    public boolean isNotFacilityType(String value) {
        String v = norm(value);
        if (v == null) return false;
        Vocabulary vocab = vocabulary();
        return vocab != null && vocab.isNotFacilityType(v);
    }

    /** True when the value is a canonical facility type in the published vocabulary. */
    public boolean isCanonical(String value) {
        String v = norm(value);
        if (v == null) return false;
        Vocabulary vocab = vocabulary();
        return vocab != null && vocab.canonical().contains(v);
    }

    /** The resolution rule as CONFIG declares it — never asserted from the constant alone. */
    public String resolutionRule() {
        Vocabulary vocab = vocabulary();
        return vocab == null ? DEFAULT_RESOLUTION_RULE : vocab.resolutionRule();
    }

    /**
     * What this service's resolver actually HOLDS — the rule, the vocabulary sizes, and whether a
     * vocabulary was genuinely read from config.
     *
     * <p>Diagnostic, and deliberately more than the rule alone: {@link Vocabulary#empty()} also
     * reports {@link #DEFAULT_RESOLUTION_RULE}, so "the rule is LITERAL_THEN_CANONICAL" is TRUE
     * even when config-service could not be reached and resolution has degraded to literal-only.
     * {@code loaded=false} with zero counts is how an operator (and the facility-type e2e) tells a
     * consumer that is really applying the published vocabulary from one that is merely defaulting.
     */
    public Map<String, Object> vocabularyStatus() {
        Vocabulary vocab = vocabulary();
        Snapshot s = snapshot;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("resolutionRule", vocab == null ? DEFAULT_RESOLUTION_RULE : vocab.resolutionRule());
        out.put("loaded", s != null && s.fetched());
        out.put("canonicalCount", vocab == null ? 0 : vocab.canonical().size());
        out.put("aliasCount", vocab == null ? 0 : vocab.aliases().size());
        out.put("notFacilityTypeCount", vocab == null ? 0 : vocab.notFacilityTypes().size());
        return out;
    }

    /**
     * Expire the cached vocabulary so the next lookup re-fetches. Deliberately does NOT drop the
     * snapshot: if that refresh fails, the last-known-good vocabulary is still there to serve
     * stale, so invalidating right before a config-service restart cannot silently withdraw an
     * alias for live traffic.
     */
    public void invalidate() {
        Snapshot s = snapshot;
        if (s != null) {
            snapshot = new Snapshot(s.vocabulary(), Instant.EPOCH, s.fetched());
        }
    }

    // ============================================================ strict classification (Theme T, T1b)

    /** The refusal code of a strict read that could not be made. */
    public static final String VOCABULARY_UNAVAILABLE = "FACILITY_VOCABULARY_UNAVAILABLE";

    /**
     * The canonical code of a facility type, read STRICTLY (Theme T, T1b): the value itself when it is canonical, the
     * canonical code an alias declares, else null (unknown, or declared not a facility type). An Islamic contract
     * literal ({@code MURABAHA} / {@code IJARA} / {@code MUSHARAKA}) is itself, with no read: an alias never shadows a
     * canonical literal. A canonical code of a vocabulary loaded within the TTL needs no read either. Anything else
     * costs ONE fresh read of the vocabulary (which refreshes the cache); an outage is 502
     * {@link #VOCABULARY_UNAVAILABLE}, never the stale snapshot and never literal-only.
     */
    public String canonicalForStrict(String value) {
        String v = norm(value);
        if (v == null) return null;
        return canonicalIn(strictVocabulary(List.of(v)), v);
    }

    /**
     * The canonical code of every given value ({@link #canonicalForStrict}), with at most ONE fresh read for the whole
     * set. The map is keyed by the normalised value; a value with no canonical code maps to null.
     */
    public Map<String, String> canonicalForStrict(java.util.Collection<String> values) {
        List<String> vs = new ArrayList<>();
        if (values != null) for (String x : values) {
            String n = norm(x);
            if (n != null && !vs.contains(n)) vs.add(n);
        }
        Vocabulary vocab = strictVocabulary(vs);
        Map<String, String> out = new LinkedHashMap<>();
        for (String v : vs) out.put(v, canonicalIn(vocab, v));
        return out;
    }

    private static String canonicalIn(Vocabulary vocab, String v) {
        if (IslamicContract.literal(v) != null) return v;
        if (vocab == null) return null;
        if (vocab.canonical().contains(v)) return v;
        if (vocab.isNotFacilityType(v)) return null;
        String canonical = vocab.aliases().get(v);
        return canonical == null || canonical.equals(v) ? null : canonical;
    }

    /**
     * The vocabulary a strict classification of {@code values} reads: none (null) when every value is an Islamic
     * literal; the warm snapshot when every other value is canonical in a vocabulary read within the TTL; otherwise one
     * fresh read, or the 502.
     */
    private Vocabulary strictVocabulary(List<String> values) {
        Snapshot s = snapshot;
        boolean warm = s != null && s.fetched() && s.until().isAfter(Instant.now());
        boolean needRead = false;
        for (String v : values) {
            if (IslamicContract.literal(v) != null) continue;
            if (warm && s.vocabulary().canonical().contains(v)) continue;
            needRead = true;
            break;
        }
        if (!needRead) return warm ? s.vocabulary() : null;
        synchronized (refreshLock) {
            Vocabulary fresh = fetch();
            if (fresh == null) {
                throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                        VOCABULARY_UNAVAILABLE + ": the facility-type vocabulary (config-service " + MASTER_TYPE
                        + " / /api/facility-types) could not be read, so " + com.helix.common.web.HumanText.list(values)
                        + " cannot be classified as Islamic or conventional. An Islamic gate never falls back to a "
                        + "cached or literal-only reading; nothing was done. Try again once config-service answers.");
            }
            snapshot = new Snapshot(fresh, Instant.now().plusSeconds(ttlSeconds), true);
            return fresh;
        }
    }

    /**
     * The refusal a strict classification raises when no resolver is wired: a value that is not an Islamic literal
     * cannot be classified without the vocabulary.
     */
    public static com.helix.common.web.ApiException unavailableWithoutResolver(java.util.Collection<String> values) {
        return new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                VOCABULARY_UNAVAILABLE + ": no facility-type vocabulary is wired in this service, so "
                + com.helix.common.web.HumanText.list(values == null ? List.of() : new ArrayList<>(values))
                + " cannot be classified as Islamic or conventional; nothing was done.");
    }

    // ============================================================ vocabulary fetch + cache

    /** Fresh snapshot, else refresh, else the stale snapshot (outage), else literal-only. */
    private Vocabulary vocabulary() {
        Snapshot s = snapshot;
        if (s != null && s.until().isAfter(Instant.now())) return s.vocabulary();
        synchronized (refreshLock) {
            s = snapshot;                       // double-check under the lock
            if (s != null && s.until().isAfter(Instant.now())) return s.vocabulary();

            Vocabulary fresh = fetch();         // never throws; null means "could not read"
            if (fresh != null) {
                snapshot = new Snapshot(fresh, Instant.now().plusSeconds(ttlSeconds), true);
                return fresh;
            }
            if (s != null && s.fetched()) {
                // Serve stale rather than withdraw the vocabulary: an outage must not turn an alias
                // back into a silent wrong default. Backed off so we do not retry per lookup.
                log.warn("{} refresh failed; serving the last-known-good vocabulary stale and "
                        + "retrying in {}s", MASTER_TYPE, retryBackoffSeconds);
                snapshot = new Snapshot(s.vocabulary(),
                        Instant.now().plusSeconds(retryBackoffSeconds), true);
                return s.vocabulary();
            }
            // Never read successfully. Negative-cache an EMPTY vocabulary for the backoff window:
            // without it, a limit-tree build (one resolve per facility AND per sublimit) would fire
            // two blocking HTTP calls per node while holding this lock.
            log.warn("{} unreadable and no vocabulary cached — facility-type resolution degrades to "
                    + "LITERAL-ONLY (the pre-existing behaviour) for the next {}s; an aliased "
                    + "facility type will read as unknown, never as a wrong canonical value",
                    MASTER_TYPE, retryBackoffSeconds);
            snapshot = new Snapshot(Vocabulary.empty(),
                    Instant.now().plusSeconds(retryBackoffSeconds), false);
            return Vocabulary.empty();
        }
    }

    /**
     * The master record first (the authoring surface, which alone carries
     * {@code notFacilityTypePrefixes}), then the published registry endpoint — which serves
     * config-service's built-in fallback on a deployment that has not reseeded since the release,
     * and so keeps consumer behaviour and the registry's published answer in agreement.
     *
     * <p>The two reads are INDEPENDENT: a failure of the masters call must not skip the published
     * endpoint, or a readable vocabulary would be discarded because a different endpoint blipped.
     * Returns null only when neither source could be read — which is what earns the stale-serving
     * branch. A reachable-but-unauthored config answers {@link Vocabulary#empty()}, a distinct
     * state that must not be mistaken for an outage.</p>
     */
    private Vocabulary fetch() {
        boolean readFailed = false;
        try {
            Map<String, Object> payload = registryMasterPayload();
            if (payload != null) {
                Vocabulary v = parsePayload(payload);
                if (v != null) return v;
                log.warn("{}/{} master record carries no usable vocabulary (no 'canonical' list and "
                        + "no 'aliases' map) — falling back to the published registry endpoint",
                        MASTER_TYPE, RECORD_KEY);
            }
        } catch (Exception e) {
            readFailed = true;
            log.warn("{} master read failed ({}) — trying the published registry endpoint",
                    MASTER_TYPE, e.getMessage());
        }
        try {
            Vocabulary published = parsePublishedRegistry();
            if (published != null) {
                log.info("{} master record unavailable; using the vocabulary published by "
                        + "/api/facility-types ({} canonical, {} aliases)", MASTER_TYPE,
                        published.canonical().size(), published.aliases().size());
                return published;
            }
        } catch (Exception e) {
            readFailed = true;
            log.warn("/api/facility-types read failed ({})", e.getMessage());
        }
        if (readFailed) return null;
        // Reachable and genuinely empty — distinct from an outage, and said so out loud: literal-only
        // resolution is correct here, but it must not look like a working alias map.
        log.warn("no facility-type vocabulary is authored ({} master absent and /api/facility-types "
                + "published none) — resolution is LITERAL-ONLY, so an aliased facility type "
                + "resolves as unknown", MASTER_TYPE);
        return Vocabulary.empty();
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> registryMasterPayload() {
        List<Map<String, Object>> records = config.get()
                .uri("/api/masters/{t}", MASTER_TYPE)
                .retrieve()
                .body(List.class);
        if (records == null) return null;
        Map<String, Object> chosen = null;
        boolean chosenScoped = true;
        for (Map<String, Object> r : records) {
            if (r == null) continue;
            if (!RECORD_KEY.equalsIgnoreCase(str(r.get("recordKey")))) continue;
            if (!(r.get("payload") instanceof Map<?, ?> p) || p.isEmpty()) continue;
            String jur = str(r.get("jurisdiction"));
            boolean scoped = jur != null && !jur.isBlank();
            // The vocabulary is jurisdiction-agnostic; prefer the shared record if both exist.
            if (chosen == null || (chosenScoped && !scoped)) {
                chosen = (Map<String, Object>) p;
                chosenScoped = scoped;
            }
        }
        return chosen;
    }

    /** Parse the master payload — the same shape the registry authors and seeds. */
    private static Vocabulary parsePayload(Map<String, Object> payload) {
        Set<String> canonical = names(payload.get("canonical"));
        Map<String, String> aliases = new LinkedHashMap<>();
        if (payload.get("aliases") instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : m.entrySet()) {
                String a = norm(e.getKey());
                String target = norm(e.getValue());
                // A self-alias, or an alias with no target, would make the fallback a no-op loop.
                if (a != null && target != null && !a.equals(target)) aliases.put(a, target);
            }
        }
        if (canonical.isEmpty() && aliases.isEmpty()) return null;
        return new Vocabulary(rule(payload.get("resolutionRule")), Set.copyOf(canonical),
                Map.copyOf(aliases), names(payload.get("notFacilityTypes")),
                List.copyOf(names(payload.get("notFacilityTypePrefixes"))));
    }

    /**
     * Parse {@code GET /api/facility-types}, whose {@code canonical} / {@code aliases} /
     * {@code notFacilityTypes} arrays each carry {@code code} and (for an alias)
     * {@code canonicalCode}.
     */
    private Vocabulary parsePublishedRegistry() {
        Map<String, Object> body = config.get()
                .uri("/api/facility-types")
                .retrieve()
                .body(Map.class);
        if (body == null) return null;
        Set<String> canonical = new LinkedHashSet<>();
        for (Map<String, Object> e : entries(body.get("canonical"))) {
            String c = norm(e.get("code"));
            if (c != null) canonical.add(c);
        }
        Map<String, String> aliases = new LinkedHashMap<>();
        for (Map<String, Object> e : entries(body.get("aliases"))) {
            String a = norm(e.get("code"));
            String target = norm(e.get("canonicalCode"));
            if (a != null && target != null && !a.equals(target)) aliases.put(a, target);
        }
        if (canonical.isEmpty() && aliases.isEmpty()) return null;
        Set<String> notTypes = new LinkedHashSet<>();
        for (Map<String, Object> e : entries(body.get("notFacilityTypes"))) {
            String c = norm(e.get("code"));
            if (c != null) notTypes.add(c);
        }
        // Not published today; read it if it ever is, so the prefix rule is never silently lost.
        return new Vocabulary(rule(body.get("resolutionRule")), Set.copyOf(canonical),
                Map.copyOf(aliases), notTypes,
                List.copyOf(names(body.get("notFacilityTypePrefixes"))));
    }

    /**
     * Normalised names from either shape config may carry them in: a LIST (of plain names, or of
     * {@code {code: …}} objects) or a MAP whose KEYS are the names (the shape
     * {@code notFacilityTypes} uses, where the value is the reason). Accepting both matters because
     * an author who mirrors the {@code canonical} list form would otherwise silently lose every
     * exclusion and make the "never falls through" guard inert.
     */
    @SuppressWarnings("unchecked")
    private static Set<String> names(Object raw) {
        Set<String> out = new LinkedHashSet<>();
        if (raw instanceof Map<?, ?> m) {
            for (Object k : m.keySet()) {
                String n = norm(k);
                if (n != null) out.add(n);
            }
        } else if (raw instanceof List<?> list) {
            for (Object o : list) {
                String n = o instanceof Map<?, ?> m2
                        ? norm(((Map<String, Object>) m2).get("code"))
                        : norm(o);
                if (n != null) out.add(n);
            }
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> entries(Object raw) {
        if (!(raw instanceof List<?> list)) return List.of();
        List<Map<String, Object>> out = new ArrayList<>();
        for (Object o : list) {
            if (o instanceof Map<?, ?> m) out.add((Map<String, Object>) m);
        }
        return out;
    }

    private static String rule(Object declared) {
        String r = norm(declared);
        return r == null ? DEFAULT_RESOLUTION_RULE : r;
    }

    private static String str(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    private static String norm(Object value) {
        if (value == null) return null;
        String s = String.valueOf(value).trim();
        return s.isEmpty() ? null : s.toUpperCase(Locale.ROOT);
    }

    /** The published vocabulary, normalised. Immutable; rebuilt wholesale on refresh. */
    private record Vocabulary(String resolutionRule, Set<String> canonical,
                              Map<String, String> aliases, Set<String> notFacilityTypes,
                              List<String> notFacilityTypePrefixes) {

        static Vocabulary empty() {
            return new Vocabulary(DEFAULT_RESOLUTION_RULE, Set.of(), Map.of(), Set.of(), List.of());
        }

        /** Declared by name, or matching a declared excluded prefix (a ninth CAM_* format). */
        boolean isNotFacilityType(String normalised) {
            if (notFacilityTypes.contains(normalised)) return true;
            for (String prefix : notFacilityTypePrefixes) {
                if (!prefix.isEmpty() && normalised.startsWith(prefix)) return true;
            }
            return false;
        }
    }

    /**
     * A cached vocabulary. {@code fetched} distinguishes a genuinely read vocabulary — which earns
     * the right to be served stale through an outage — from the negative-cache placeholder that
     * merely stops a retry storm.
     */
    private record Snapshot(Vocabulary vocabulary, Instant until, boolean fetched) { }
}
