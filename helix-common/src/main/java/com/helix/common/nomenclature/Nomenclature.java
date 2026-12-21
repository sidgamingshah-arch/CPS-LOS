package com.helix.common.nomenclature;

import com.helix.common.http.HelixRestClients;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * NOMENCLATURE — the bank's own names for the platform's terms, kept in ONE place. A record
 * ({@code recordKey} = any stable id) carries {@code payload {term, label, termPlural?, labelPlural?, active?}}:
 * {@code term} is the shipped name ("Facility amount", "Counterparty"), {@code label} the bank's ("Limit amount",
 * "Customer"). Renaming a term once renames it wherever it is shown — the frontend applies the same rule in its
 * shared label points (form fields, table headers, figures, page titles, navigation), and this class applies it
 * to the server's own field-policy messages.
 *
 * <p>The rule (identical to {@code frontend/src/nomenclature.ts}): a term matches as a whole phrase,
 * case-insensitively, never inside a longer word; longer terms win over shorter ones that overlap them; each
 * occurrence is replaced once (a renamed label is never renamed again). The replacement takes the occurrence's
 * case: ALL CAPS stays all caps, a capitalised occurrence is capitalised, a lower-case one is lower-cased at its
 * first letter. A record with {@code active: false} is ignored, which is how a rename is undone.</p>
 *
 * <p>Fail-open, like {@code FieldPolicyService}: no master, or config-service never reachable, means every text
 * passes through unchanged. One snapshot per TTL window, stale-served on a failed refresh.</p>
 */
@Component
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class Nomenclature {

    private static final Logger log = LoggerFactory.getLogger(Nomenclature.class);
    public static final String MASTER_TYPE = "NOMENCLATURE";

    private final RestClient client;
    private final long ttlSeconds;
    private final Object refreshLock = new Object();
    private volatile Snapshot snapshot;

    public Nomenclature(@Value("${helix.config-service.base-url}") String baseUrl,
                        @Value("${helix.nomenclature.cache-ttl-seconds:5}") long ttlSeconds) {
        this.client = HelixRestClients.build("common.nomenclature", baseUrl);
        this.ttlSeconds = ttlSeconds;
    }

    /** {@code text} with every active term renamed; unchanged when there is no dictionary. */
    public String apply(String text) {
        if (text == null || text.isEmpty()) return text;
        Rules r = rules();
        return r == null ? text : r.apply(text);
    }

    // ------------------------------------------------------------------ the rule

    /** The compiled dictionary: one alternation, longest term first. Pure; usable without a bean. */
    public static final class Rules {
        private final Pattern pattern;
        private final Map<String, String> byTerm;

        private Rules(Pattern pattern, Map<String, String> byTerm) {
            this.pattern = pattern;
            this.byTerm = byTerm;
        }

        /** Compile from NOMENCLATURE records (their payloads); null when no active term remains. */
        public static Rules of(List<Map<String, Object>> records) {
            Map<String, String> byTerm = new LinkedHashMap<>();
            for (Map<String, Object> rec : records == null ? List.<Map<String, Object>>of() : records) {
                if (!(rec.get("payload") instanceof Map<?, ?> p)) continue;
                if (Boolean.FALSE.equals(p.get("active"))) continue;
                put(byTerm, p.get("term"), p.get("label"));
                put(byTerm, p.get("termPlural"), p.get("labelPlural"));
            }
            if (byTerm.isEmpty()) return null;
            List<String> terms = new ArrayList<>(byTerm.keySet());
            terms.sort(Comparator.comparingInt(String::length).reversed());
            StringBuilder alt = new StringBuilder();
            for (String t : terms) {
                if (!alt.isEmpty()) alt.append('|');
                alt.append(Pattern.quote(t));
            }
            Pattern p = Pattern.compile("(?<![\\p{L}\\p{N}])(?:" + alt + ")(?![\\p{L}\\p{N}])",
                    Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
            return new Rules(p, byTerm);
        }

        private static void put(Map<String, String> byTerm, Object term, Object label) {
            if (term == null || label == null) return;
            String t = String.valueOf(term).trim();
            String l = String.valueOf(label).trim();
            if (t.isEmpty() || l.isEmpty()) return;
            byTerm.putIfAbsent(t.toLowerCase(Locale.ROOT), l);
        }

        public String apply(String text) {
            Matcher m = pattern.matcher(text);
            StringBuilder out = new StringBuilder();
            while (m.find()) {
                String hit = m.group();
                String label = byTerm.get(hit.toLowerCase(Locale.ROOT));
                m.appendReplacement(out, Matcher.quoteReplacement(label == null ? hit : caseLike(hit, label)));
            }
            m.appendTail(out);
            return out.toString();
        }

        static String caseLike(String hit, String label) {
            boolean hasLetter = hit.chars().anyMatch(Character::isLetter);
            if (hasLetter && hit.equals(hit.toUpperCase(Locale.ROOT)) && hit.length() > 1) {
                return label.toUpperCase(Locale.ROOT);
            }
            int first = hit.codePointAt(0);
            if (!Character.isLetter(first)) return label;
            String head = label.substring(0, label.offsetByCodePoints(0, 1));
            String tail = label.substring(head.length());
            if (Character.isUpperCase(first)) return head.toUpperCase(Locale.ROOT) + tail;
            // A lower-case occurrence lower-cases the label's first letter — unless the label starts with an
            // acronym ("GSTIN", "KYC status"), which keeps its capitals.
            boolean acronym = label.length() > 1 && Character.isUpperCase(label.codePointAt(0))
                    && Character.isUpperCase(label.codePointAt(label.offsetByCodePoints(0, 1)));
            return acronym ? label : head.toLowerCase(Locale.ROOT) + tail;
        }
    }

    // ------------------------------------------------------------------ TTL snapshot

    private Rules rules() {
        Snapshot s = snapshot;
        if (s != null && s.until.isAfter(Instant.now())) return s.rules;
        synchronized (refreshLock) {
            s = snapshot;
            if (s != null && s.until.isAfter(Instant.now())) return s.rules;
            try {
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> recs = client.get().uri("/api/masters/" + MASTER_TYPE).retrieve()
                        .body(List.class);
                Snapshot fresh = new Snapshot(Rules.of(recs), Instant.now().plusSeconds(ttlSeconds));
                snapshot = fresh;
                return fresh.rules;
            } catch (Exception e) {
                if (s != null) {
                    log.warn("NOMENCLATURE refresh failed ({}); serving the stale dictionary", e.getMessage());
                    return s.rules;
                }
                log.warn("NOMENCLATURE fetch failed and no dictionary cached ({}) — names pass through unchanged",
                        e.getMessage());
                return null;
            }
        }
    }

    private record Snapshot(Rules rules, Instant until) { }
}
